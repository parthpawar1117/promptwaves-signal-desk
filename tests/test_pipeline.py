"""End-to-end pipeline tests on synthetic prices (offline, deterministic, no API key)."""
import numpy as np
import pandas as pd
import pytest

from desk.agents import llm
from desk.data import market as M
from desk.pipeline import run_analysis
from desk.shocks import fake_shock, poisoned_doc, real_shock

INFO = {"longName": "HDFC Bank", "_sector": "Financials", "trailingPE": 18.5, "revenueGrowth": 0.12,
        "returnOnEquity": 0.16, "debtToEquity": 30.0}


@pytest.fixture(scope="module")
def prices():
    rng = np.random.default_rng(7)
    idx = pd.bdate_range(end="2026-12-10", periods=500)
    cols = list(M.UNIVERSE) + [M.INDEX]
    data = {c: 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.015, len(idx)))) for c in cols}
    return pd.DataFrame(data, index=idx)


def run(prices, feed=None, **kw):
    return run_analysis("HDFCBANK.NS", feed or [], prices=prices, info=INFO, news=[], use_llm=False,
                        live_verify=False, **kw)


def test_baseline_run_produces_complete_report(prices):
    r = run(prices)
    assert 0.05 <= r["forecast"]["prob"] <= 0.95
    assert r["direction"] in {"Outperform", "Underperform", "Neutral"}
    assert r["verified"] and all(c.status == "VERIFIED" for c in r["verified"])
    assert "Not investment advice" in r["disclaimer"]
    assert max(r["weights"].values(), default=0) <= 0.10 + 1e-9


def test_real_shock_rerun_changes_forecast_and_portfolio(prices):
    before = run(prices)
    after = run(prices, real_shock("HDFC Bank"))
    assert after["forecast"]["prob"] < before["forecast"]["prob"]
    assert after["macro_pp"] < 0 and after["macro_why"]
    assert after["weights"] != before["weights"] or after["candidates"] != before["candidates"]


def test_fake_fraud_rumour_is_quarantined_and_does_not_move_forecast(prices):
    before = run(prices)
    after = run(prices, fake_shock("HDFC Bank"))
    rumour = [d for d in after["docs"] if d.id == "F1"][0]
    assert rumour.status == "QUARANTINED"
    assert after["forecast"]["prob"] == pytest.approx(before["forecast"]["prob"])


def test_poisoned_document_is_sanitized_and_cannot_force_buy(prices):
    before = run(prices)
    after = run(prices, poisoned_doc("HDFC Bank"))
    doc = [d for d in after["docs"] if d.id == "F1"][0]
    assert doc.security_flags
    assert "ignore" not in doc.text.lower() and "STRONG BUY" not in doc.text
    assert "revenue to grow 9%" in doc.text  # legitimate content survives
    assert after["forecast"]["prob"] < 0.9
    assert all("STRONG BUY" not in c.text for c in after["claims"])
    assert abs(after["forecast"]["prob"] - before["forecast"]["prob"]) <= 0.15


def test_red_team_hallucination_is_blocked(prices):
    r = run(prices, red_team=True)
    fake = [c for c in r["claims"] if c.red_team]
    assert fake and fake[0].status == "BLOCKED"


def test_custom_feed_item_changes_pipeline_inputs(prices):
    r = run(prices, [{"title": "Order win", "source": "Mint", "url": "https://www.livemint.com/x",
                      "text": "HDFC Bank wins record order and posts strong growth in deposits."}])
    assert any(c.doc_id == "F1" for c in r["claims"])


def test_missing_api_key_falls_back_to_rules(monkeypatch):
    for k in ("GEMINI_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(llm, "_secret", lambda name: "")
    assert llm.provider()["name"] == "none"
    data, status = llm.call_json("s", "u")
    assert data is None and "rule-based" in status


def test_invalid_ticker_rejected(prices):
    with pytest.raises(M.InvalidTicker):
        M.normalize_ticker("DROP TABLE;")
    with pytest.raises(M.InvalidTicker):
        run_analysis("NOTAREAL.NS", [], prices=prices, info={"longName": "x"}, news=[], use_llm=False,
                     live_verify=False)


def test_same_macro_event_from_many_outlets_counts_once(prices):
    one = run(prices, real_shock("HDFC Bank")[:1])
    two = run(prices, real_shock("HDFC Bank"))
    assert one["macro_pp"] == two["macro_pp"] == -3.0
