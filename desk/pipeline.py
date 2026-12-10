"""End-to-end research run. Every rerun recomputes everything from the evidence feed."""
from __future__ import annotations

import time
from dataclasses import asdict

import numpy as np
import pandas as pd

from desk.agents import desk_agents as A
from desk.agents.llm import provider
from desk.data import market as M
from desk.forecasting.baseline import backtest_brier, base_rate, bounded_forecast, confidence_label
from desk.models import DISCLAIMER, Claim, Doc
from desk.risk.engine import (RiskLimits, apply_drawdown_control, build_portfolio, portfolio_equity, risk_score,
                              stress_test)
from desk.security.credibility import _domain, _mentions, assess_feed, tier_for
from desk.verification.citations import verify_claims

HORIZON = 20  # trading days ≈ 4 weeks


def feed_item_to_doc(item: dict, idx: int, retrieved: str) -> Doc:
    url, source = item.get("url", ""), item.get("source", "User submitted")
    return Doc(id=f"F{idx}", title=item.get("title") or "User feed item", text=item.get("text", ""),
               source=source, tier=tier_for(url, source), kind=item.get("kind", "user"), url=url,
               published=item.get("published", retrieved), retrieved=retrieved,
               domain=_domain(url) or source.lower(), user_submitted=True)


def live_corroboration(name: str, retrieved: str) -> list[Doc]:
    """Search credible news for independent reports of a fraud allegation (verify before believing)."""
    try:
        import feedparser
        from urllib.parse import quote_plus
        q = quote_plus(f'"{name}" (fraud OR raid OR probe OR arrested) when:7d')
        feed = feedparser.parse(f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en")
    except Exception:
        return []
    out = []
    for e in feed.entries[:6]:
        src = e.get("source", {}) or {}
        href, pub = src.get("href", ""), src.get("title", "Unknown")
        t = tier_for(href, pub)
        if t <= 2 and _mentions(e.get("title", ""), name):
            out.append(Doc(id=f"V{len(out)+1}", title=e.get("title", ""), text=e.get("title", "") + ".", source=pub,
                           tier=t, kind="news", url=e.get("link", ""), published=e.get("published", "")[:16],
                           retrieved=retrieved, domain=_domain(href)))
    return out


def _beta_vol(s: pd.Series, i: pd.Series) -> tuple[float, float]:
    df = pd.concat([s, i], axis=1).dropna().pct_change().dropna().tail(250)
    if len(df) < 30:
        return 1.0, 0.25
    cov = np.cov(df.iloc[:, 0], df.iloc[:, 1])
    beta = float(cov[0, 1] / cov[1, 1]) if cov[1, 1] else 1.0
    return beta, float(df.iloc[:, 0].std() * np.sqrt(252))


def run_analysis(ticker: str, feed: list[dict] | None = None, *, prices: pd.DataFrame | None = None,
                 info: dict | None = None, news: list[Doc] | None = None, red_team: bool = False,
                 limits: RiskLimits | None = None, use_llm: bool | None = None, live_verify: bool = True) -> dict:
    t0 = time.time()
    limits = limits or RiskLimits()
    retrieved = M.now_iso()
    ticker, name, sector = M.resolve(ticker) if info is None else (M.normalize_ticker(ticker),
                                                                   info.get("longName", ticker), info.get("_sector", "Unknown"))
    if prices is None:
        prices = M.fetch_prices(list(M.UNIVERSE) + [ticker, M.INDEX])
    if ticker not in prices.columns or prices[ticker].dropna().empty:
        raise M.InvalidTicker(f"No market data for '{ticker}'. Check the NSE symbol (e.g. RELIANCE.NS).")
    if M.INDEX not in prices.columns or prices[M.INDEX].dropna().empty:
        raise M.DataUnavailable("Nifty 50 index data unavailable; cannot compute relative forecast.")
    use_llm = (provider()["name"] != "none") if use_llm is None else use_llm
    log = [f"Resolved {ticker} → {name} ({sector})."]

    # 1. RESEARCH: build the evidence set
    docs: list[Doc] = [M.market_doc(ticker, name, prices[ticker], prices[M.INDEX], retrieved)]
    if info is None:
        info = M.fetch_info(ticker)
    fd = M.fundamentals_doc(ticker, name, info, retrieved)
    if fd:
        docs.append(fd)
    docs += news if news is not None else M.fetch_news(ticker, name, retrieved)
    user_docs = [feed_item_to_doc(it, i + 1, retrieved) for i, it in enumerate(feed or [])]
    docs += user_docs
    log.append(f"Collected {len(docs)} documents ({len(user_docs)} from the live feed).")

    # 2. VERIFY-FIRST for serious allegations in the feed
    verification_searches = []
    from desk.security.credibility import detect_events
    if live_verify and any("fraud_allegation" in detect_events(d.text) for d in user_docs):
        found = live_corroboration(name, retrieved)
        verification_searches.append({"query": f"{name} fraud/raid/probe (last 7 days, credible outlets)",
                                      "credible_reports": len(found),
                                      "titles": [f"{d.source}: {d.title}" for d in found]})
        docs += found
        log.append(f"Fraud allegation detected → live search found {len(found)} credible report(s).")

    # 3. SECURITY + CREDIBILITY
    assessed = assess_feed(docs, entity=name)
    by_id = {d.id: d for d in assessed}
    # Fresh feed items first so agents always consider newly injected evidence.
    accepted = sorted([d for d in assessed if d.status == "ACCEPTED"], key=lambda d: not d.user_submitted)
    quarantined = [d for d in assessed if d.status == "QUARANTINED"]
    flagged = [d for d in assessed if d.security_flags]
    log.append(f"Security: {len(flagged)} doc(s) with injected instructions; {len(quarantined)} quarantined.")

    # 4. DEBATE: Bull opens; its claims are verified; Bear sees them (with status) and rebuts.
    llm_status = "rule-based (no LLM key)" if not use_llm else "ok"

    def llm_live(result: dict) -> bool:
        """Circuit breaker: only PERMANENT failures (auth/config/timeouts) stop later agents from trying the LLM.
        Transient 429/5xx or invalid JSON fail fast, so the next agent may still succeed."""
        nonlocal llm_status
        eng = result["engine"]
        if use_llm and not llm_status.startswith("LLM failed"):
            if "permanent" in eng:
                llm_status = (f"LLM failed on {result['agent']} → circuit breaker: remaining agents rule-based "
                              f"({eng})")
            elif "transient" in eng:
                llm_status = (llm_status if llm_status != "ok" else "") + \
                    f"{result['agent']}: transient LLM error, used rules for this agent. "
        return use_llm and not llm_status.startswith("LLM failed")

    bull = A.advocate("Bull", ticker, accepted, use_llm)
    bull["claims"] = verify_claims(bull["claims"], by_id)
    bear = A.advocate("Bear", ticker, accepted, llm_live(bull), opponent=bull)
    llm_live(bear)
    claims: list[Claim] = bull["claims"] + bear["claims"]
    if red_team:
        fake = Claim(id="", agent="Bull", stance="bull", red_team=True,
                     text=f"{name} revenue grew 48% year on year, the fastest in a decade",
                     doc_id="FUND" if "FUND" in by_id else "MKT",
                     quote="Year-on-year quarterly revenue growth is 48.0%")
        claims.append(fake)
    for i, c in enumerate(claims):
        c.id = f"C{i+1}"

    # 5. VERIFY every claim deterministically
    claims = verify_claims(claims, by_id)
    verified = [c for c in claims if c.status == "VERIFIED"]
    blocked = [c for c in claims if c.status == "BLOCKED"]
    log.append(f"Citations: {len(verified)} verified, {len(blocked)} blocked.")

    sk = A.skeptic(ticker, claims, by_id, quarantined, llm_live({"agent": "-", "engine": ""}))
    llm_live({"agent": "Skeptic", "engine": sk["engine"]})

    # 6. FORECAST: base rate + bounded judge adjustment
    base = base_rate(prices[ticker], prices[M.INDEX], HORIZON)
    macro_pp, macro_why = A.macro_adjustment(assessed, sector)
    debate = {"bull": bull["argument"], "bear": bear["argument"], "rebuttal": bear.get("rebuttal", ""),
              "skeptic": sk.get("summary", "")}
    jd = A.judge(ticker, name, base, verified, sk["challenges"], macro_pp, macro_why,
                 llm_live({"agent": "-", "engine": ""}), debate)
    llm_live({"agent": "Judge", "engine": jd["engine"]})
    # Evidence is squashed into ±12 pp so it can never saturate the ±15 cap and hide a macro shock.
    jd["evidence_raw_pp"] = jd["evidence_pp"]
    jd["evidence_pp"] = float(12 * np.tanh(jd["evidence_pp"] / 12))
    fc = bounded_forecast(base["prob"], jd["evidence_pp"] + macro_pp)
    direction = "Outperform" if fc["prob"] > 0.5 else "Underperform" if fc["prob"] < 0.5 else "Neutral"
    conf = confidence_label(base.get("n", 0), len(verified), len(quarantined))
    bt = backtest_brier(prices[ticker], prices[M.INDEX], HORIZON)

    # 7. PORTFOLIO + RISK across the universe (same macro evidence applies to every sector)
    cands, betas, vols, sectors = [], {}, {}, {}
    for t, (nm, sec) in {**M.UNIVERSE, ticker: (name, sector)}.items():
        if t not in prices.columns or prices[t].dropna().shape[0] < 60:
            continue
        b, v = _beta_vol(prices[t], prices[M.INDEX])
        if t == ticker:
            p = fc["prob"]
        else:
            mp, _ = A.macro_adjustment(assessed, sec)
            p = bounded_forecast(base_rate(prices[t], prices[M.INDEX], HORIZON)["prob"], mp)["prob"]
        cands.append({"ticker": t, "name": nm, "sector": sec, "prob": p, "vol": v, "beta": b})
        betas[t], vols[t], sectors[t] = b, v, sec
    weights = build_portfolio(cands, limits)
    equity = portfolio_equity(weights, prices.tail(250).ffill())
    weights, dd = apply_drawdown_control(weights, equity, limits)
    stress = stress_test(weights, betas, sectors)
    rs = risk_score(weights, vols, sectors)

    result = {
        "ticker": ticker, "name": name, "sector": sector, "retrieved": retrieved,
        "last_close": float(prices[ticker].dropna().iloc[-1]),
        "last_date": prices[ticker].dropna().index[-1].strftime("%d %b %Y"),
        "docs": assessed, "accepted": accepted, "quarantined": quarantined, "flagged": flagged,
        "claims": claims, "verified": verified, "blocked": blocked,
        "bull": bull, "bear": bear, "skeptic": sk, "judge": jd,
        "base": base, "forecast": fc, "direction": direction, "confidence": conf, "horizon_days": HORIZON,
        "macro_pp": macro_pp, "macro_why": macro_why, "backtest": bt,
        "candidates": cands, "weights": weights, "drawdown": dd, "stress": stress, "risk": rs,
        "equity": equity, "limits": asdict(limits), "verification_searches": verification_searches,
        "llm": provider() if use_llm else {"name": "none", "model": "rule-based"},
        "llm_status": llm_status, "log": log, "elapsed": round(time.time() - t0, 2), "disclaimer": DISCLAIMER,
        "feed_count": len(user_docs),
    }
    return result
