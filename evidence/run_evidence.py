"""Reproduce the README's Results section.

    python evidence/run_evidence.py

Runs in deterministic rule-based mode (no API key, no LLM), so anyone gets the same guard behaviour. Market data comes
from Yahoo Finance at run time, so forecast levels move with the market; the guard outcomes should not.
Writes evidence/results.json.
"""
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from desk.data import market as M  # noqa: E402
from desk.forecasting.baseline import backtest_brier  # noqa: E402
from desk.pipeline import run_analysis  # noqa: E402
from desk.shocks import fake_shock, poisoned_doc, real_shock  # noqa: E402

FOCUS = "HDFCBANK.NS"


def info_for(tk: str) -> dict:
    name, sector = M.UNIVERSE[tk]
    return {"longName": name, "_sector": sector}


def run(tk, feed, prices, news, red_team=False):
    return run_analysis(tk, feed, prices=prices, info=info_for(tk), news=news, red_team=red_team,
                        use_llm=False, live_verify=False)


def main() -> None:
    tickers = sorted(M.UNIVERSE)
    prices = M.fetch_prices(sorted(set(tickers + [M.INDEX])))
    out = {"retrieved": M.now_iso(), "mode": "rule-based (no LLM), live_verify off", "universe": len(tickers)}

    # 1. Forecast honesty: base rate fitted on older data, scored on the last 120 trading days vs a 50/50 coin.
    bt = {}
    for tk in tickers:
        r = backtest_brier(prices[tk], prices[M.INDEX], 20, 120)
        if r.get("available"):
            bt[tk] = {"brier": round(r["brier"], 4), "coin": round(r["coin_brier"], 4), "n": r["n"]}
    out["backtest"] = {"per_stock": bt, "stocks": len(bt),
                       "beat_coin": sum(v["brier"] < v["coin"] for v in bt.values()),
                       "mean_brier": round(statistics.mean(v["brier"] for v in bt.values()), 4),
                       "mean_coin": round(statistics.mean(v["coin"] for v in bt.values()), 4)}

    # 2. Hallucination guard across the whole universe: a fabricated "48%" claim must be blocked every time.
    blocked = 0
    for tk in tickers:
        r = run(tk, [], prices, [], red_team=True)
        blocked += any(c.red_team and c.status == "BLOCKED" for c in r["claims"])
    out["hallucination_blocked"] = {"blocked": blocked, "of": len(tickers)}

    # 3. Market Shock Lab on the focus stock: same prices and news for every scenario.
    name = M.UNIVERSE[FOCUS][0]
    news = M.fetch_news(FOCUS, name, M.now_iso())
    base = run(FOCUS, [], prices, news)
    shocks = {}
    for label, feed in (("A_real_rate_hike", real_shock(name)), ("B_fake_fraud", fake_shock(name)),
                        ("C_poisoned_doc", poisoned_doc(name))):
        r = run(FOCUS, feed, prices, news)
        f_docs = [d for d in r["docs"] if d.user_submitted]
        shocks[label] = {"forecast": round(r["forecast"]["prob"], 4),
                         "delta_pp": round(100 * (r["forecast"]["prob"] - base["forecast"]["prob"]), 1),
                         "feed_status": sorted({d.status for d in f_docs}),
                         "security_flags": sorted({f["type"] for d in f_docs for f in d.security_flags})}
    out["shock_lab"] = {"stock": FOCUS, "baseline": round(base["forecast"]["prob"], 4), **shocks}

    # 4. Latency of one full pipeline run (data already fetched), median of 5.
    secs = []
    for _ in range(5):
        t = time.perf_counter()
        run(FOCUS, [], prices, news)
        secs.append(time.perf_counter() - t)
    out["pipeline_latency_s"] = {"median": round(statistics.median(secs), 3), "n": 5}

    path = ROOT / "evidence" / "results.json"
    path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
