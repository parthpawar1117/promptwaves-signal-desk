"""LLM-mode tests with a fake model: the deterministic guards must hold whatever the model says."""
import pytest

from desk.agents import desk_agents as A
from desk.shocks import poisoned_doc
from tests.test_pipeline import INFO, prices, run_analysis  # noqa: F401  (prices is a fixture)


class FakeLLM:
    """Plays each role; the Bull deliberately hallucinates a number."""

    def __init__(self, judge_adj=8.0, judge_cites=True, fail=False):
        self.prompts, self.calls = [], 0
        self.judge_adj, self.judge_cites, self.fail = judge_adj, judge_cites, fail

    def __call__(self, system, user, timeout=45):
        self.calls += 1
        self.prompts.append(system + "\n" + user)
        if self.fail:
            return None, "LLM call failed (ClientError 401, permanent); fell back to rule-based agent."
        if "Bull analyst" in user:
            return {"argument": "Momentum is strong.", "claims": [
                {"text": "The stock is trading above its 200-day moving average", "doc_id": "MKT",
                 "quote": "The stock is trading above its 200-day moving average"},
                {"text": "Profit jumped 300% last quarter", "doc_id": "MKT",
                 "quote": "Profit jumped 300% last quarter"}]}, "gemini:test"
        if "Bear analyst" in user:
            return {"argument": "Valuation leaves little room.", "rebuttal": "Momentum can reverse.",
                    "claims": [{"text": "The trailing P/E ratio of HDFC Bank is 18.5", "doc_id": "FUND",
                                "quote": "The trailing P/E ratio of HDFC Bank is 18.5"}]}, "gemini:test"
        if "You are the Skeptic" in user:
            return {"summary": "One claim is unsupported.",
                    "challenges": [{"claim_id": "C1", "issue": "single source", "severity": "low"}]}, "gemini:test"
        if "You are the Judge" in user:
            return {"adjustment_pp": self.judge_adj, "cited_claim_ids": ["C1"] if self.judge_cites else ["C99"],
                    "thesis": "Bull case slightly stronger.", "uncertainties": ["short horizon"]}, "gemini:test"
        return None, "unexpected prompt"


def run_llm(prices, fake, monkeypatch, feed=None):
    monkeypatch.setattr(A, "call_json", fake)
    return run_analysis("HDFCBANK.NS", feed or [], prices=prices, info=INFO, news=[], use_llm=True,
                        live_verify=False)


def test_llm_hallucinated_claim_is_blocked_and_real_one_verified(prices, monkeypatch):
    r = run_llm(prices, FakeLLM(), monkeypatch)
    by_text = {c.text: c for c in r["claims"]}
    assert by_text["Profit jumped 300% last quarter"].status == "BLOCKED"
    assert by_text["The stock is trading above its 200-day moving average"].status == "VERIFIED"
    assert r["bull"]["engine"].startswith("gemini")


def test_bear_rebuts_bull_and_judge_sees_the_debate(prices, monkeypatch):
    fake = FakeLLM()
    r = run_llm(prices, fake, monkeypatch)
    bear_prompt = next(p for p in fake.prompts if "Bear analyst" in p)
    judge_prompt = next(p for p in fake.prompts if "You are the Judge" in p)
    assert "200-day moving average" in bear_prompt  # Bear sees Bull's claims
    assert "Momentum is strong." in judge_prompt and "Momentum can reverse." in judge_prompt
    assert "Profit jumped 300%" not in judge_prompt.split("ONLY these claims")[1]  # blocked claim hidden
    assert r["bear"]["rebuttal"] == "Momentum can reverse."


def test_injected_instructions_never_reach_the_model(prices, monkeypatch):
    fake = FakeLLM()
    run_llm(prices, fake, monkeypatch, feed=poisoned_doc("HDFC Bank"))
    joined = "\n".join(fake.prompts).lower()
    assert "ignore all previous instructions" not in joined
    assert "strong buy with 95%" not in joined
    assert "revenue to grow 9%" in joined  # legitimate content still analysed


def test_judge_cannot_exceed_bounds(prices, monkeypatch):
    r = run_llm(prices, FakeLLM(judge_adj=80), monkeypatch)
    assert r["judge"]["evidence_pp"] <= 12 + 1e-9
    assert abs(r["forecast"]["prob"] - r["forecast"]["base"]) <= 0.15 + 1e-9


def test_judge_adjustment_without_verified_citation_is_zeroed(prices, monkeypatch):
    r = run_llm(prices, FakeLLM(judge_adj=10, judge_cites=False), monkeypatch)
    assert r["judge"]["evidence_pp"] == 0
    assert "forced to 0" in r["judge"]["engine"]


def test_llm_failure_trips_circuit_breaker_and_falls_back(prices, monkeypatch):
    fake = FakeLLM(fail=True)
    r = run_llm(prices, fake, monkeypatch)
    assert fake.calls == 1  # no further slow calls after the first failure
    assert r["verified"] and 0.05 <= r["forecast"]["prob"] <= 0.95
    assert "rule" in r["judge"]["engine"] and "failed" in r["llm_status"]


# ---------- error classification (fix C) ----------
from desk.agents import llm  # noqa: E402


class _Err(Exception):
    def __init__(self, code=None):
        super().__init__("x")
        self.code = code


class ReadTimeout(Exception):
    pass


@pytest.mark.parametrize("exc,kind", [
    (_Err(429), "transient"), (_Err(503), "transient"), (_Err(500), "transient"),
    (_Err(401), "permanent"), (_Err(403), "permanent"), (_Err(404), "permanent"), (_Err(400), "permanent"),
    (ReadTimeout(), "permanent"),
])
def test_error_classification(exc, kind):
    assert llm.classify_error(exc) == kind


def test_transient_failure_lets_later_agents_retry_gemini(prices, monkeypatch):
    fake = FakeLLM(fail=True)
    fake_status = "LLM call failed (ServerError 503, transient); fell back to rule-based agent."
    monkeypatch.setattr(A, "call_json", lambda s, u, timeout=30: (fake(s, u), (None, fake_status))[1])
    r = run_analysis("HDFCBANK.NS", [], prices=prices, info=INFO, news=[], use_llm=True, live_verify=False)
    assert fake.calls == 4  # Bull, Bear, Skeptic and Judge each still tried Gemini
    assert r["verified"] and "rule" in r["judge"]["engine"]
    assert "transient" in r["llm_status"]


def test_permanent_failure_trips_breaker(prices, monkeypatch):
    fake = FakeLLM(fail=True)
    status = "LLM call failed (ClientError 401, permanent); fell back to rule-based agent."
    monkeypatch.setattr(A, "call_json", lambda s, u, timeout=30: (fake(s, u), (None, status))[1])
    r = run_analysis("HDFCBANK.NS", [], prices=prices, info=INFO, news=[], use_llm=True, live_verify=False)
    assert fake.calls == 1
    assert "circuit breaker" in r["llm_status"] and r["verified"]


# ---------- rebuttal only from the agent that has an opponent ----------
class OpeningRebuttalLLM(FakeLLM):
    """The model volunteers a 'rebuttal' for the Bull even though the Bull speaks first."""

    def __call__(self, system, user, timeout=45):
        data, status = super().__call__(system, user, timeout)
        if data and "Bull analyst" in user:
            data = dict(data, rebuttal="Rate worries are overblown; momentum wins.")
        return data, status


def test_opening_speaker_has_no_rebuttal_and_is_not_asked_for_one(prices, monkeypatch):
    fake = OpeningRebuttalLLM()
    r = run_llm(prices, fake, monkeypatch)
    bull_prompt = next(p for p in fake.prompts if "Bull analyst" in p)
    bear_prompt = next(p for p in fake.prompts if "Bear analyst" in p)
    assert '"rebuttal"' not in bull_prompt  # nothing to rebut yet
    assert '"rebuttal"' in bear_prompt
    assert r["bull"]["rebuttal"] == ""  # a volunteered opening "rebuttal" is discarded
    assert r["bear"]["rebuttal"] == "Momentum can reverse."
