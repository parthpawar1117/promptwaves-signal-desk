"""Deterministic risk engine: sizing, caps, drawdown control and stress tests. No AI decides weights."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

# Approximate sector sensitivity to a +50bp RBI hike (percent move), used only for stress testing.
RATE_HIKE_SHOCK = {"Financials": -4.0, "Real Estate": -7.0, "Auto": -5.0, "Consumer Discretionary": -4.5,
                   "Utilities": -3.5, "Industrials": -3.0, "Energy": -2.0, "Materials": -3.0, "IT": -1.0,
                   "Consumer Staples": -1.5, "Healthcare": -1.0, "Telecom": -2.5}


@dataclass
class RiskLimits:
    max_position: float = 0.10
    max_sector: float = 0.30
    max_drawdown: float = 0.15
    min_prob: float = 0.50  # only hold names forecast more likely than not to beat the index
    capital: float = 1_000_000.0


def build_portfolio(cands: list[dict], limits: RiskLimits) -> dict[str, float]:
    """Edge/vol sizing, then iterative single-name and sector caps. Unallocated weight stays in cash."""
    eligible = [c for c in cands if c["prob"] > limits.min_prob]
    if not eligible:
        return {}
    raw = {c["ticker"]: (c["prob"] - 0.5) / max(c.get("vol", 0.25), 0.05) for c in eligible}
    tot = sum(raw.values())
    w = {k: v / tot for k, v in raw.items()}
    sector = {c["ticker"]: c.get("sector", "Unknown") for c in eligible}
    for _ in range(50):
        w = {k: min(v, limits.max_position) for k, v in w.items()}
        sec_tot: dict[str, float] = {}
        for k, v in w.items():
            sec_tot[sector[k]] = sec_tot.get(sector[k], 0) + v
        for s, t in sec_tot.items():
            if t > limits.max_sector:
                f = limits.max_sector / t
                for k in w:
                    if sector[k] == s:
                        w[k] *= f
        if all(v <= limits.max_position + 1e-12 for v in w.values()):
            break
    return {k: round(v, 6) for k, v in w.items() if v > 1e-6}


def max_drawdown(equity: pd.Series) -> float:
    if len(equity) < 2:
        return 0.0
    peak = equity.cummax()
    return float(((peak - equity) / peak).max())


def apply_drawdown_control(weights: dict[str, float], equity: pd.Series, limits: RiskLimits):
    """If the portfolio's current drawdown breaches the limit, halve gross exposure."""
    peak = float(equity.cummax().iloc[-1]) if len(equity) else 0.0
    current_dd = (peak - float(equity.iloc[-1])) / peak if peak else 0.0
    breached = current_dd > limits.max_drawdown
    info = {"current_drawdown": current_dd, "max_drawdown": max_drawdown(equity), "breached": breached,
            "limit": limits.max_drawdown}
    if breached:
        return {k: v * 0.5 for k, v in weights.items()}, info
    return dict(weights), info


def portfolio_equity(weights: dict[str, float], prices: pd.DataFrame, start: float = 1.0) -> pd.Series:
    """Backtest the current weights on history (buy-and-hold, cash earns 0). Illustrative only."""
    cols = [c for c in weights if c in prices.columns]
    if not cols:
        return pd.Series([start], dtype=float)
    rets = prices[cols].pct_change().fillna(0)
    port = sum(rets[c] * weights[c] for c in cols)
    return start * (1 + port).cumprod()


def stress_test(weights: dict[str, float], betas: dict[str, float], sectors: dict[str, str]) -> dict[str, float]:
    """Return estimated portfolio P&L (%, of total capital) under each scenario."""
    res = {}
    res["Market -10%"] = sum(w * betas.get(k, 1.0) * -10 for k, w in weights.items())
    res["Market -20% (crash)"] = sum(w * betas.get(k, 1.0) * -20 for k, w in weights.items())
    res["RBI +50bp rate hike"] = sum(w * RATE_HIKE_SHOCK.get(sectors.get(k, ""), -2.5) for k, w in weights.items())
    res["Sector shock (-15% largest sector)"] = 0.0
    sec_w: dict[str, float] = {}
    for k, w in weights.items():
        sec_w[sectors.get(k, "Unknown")] = sec_w.get(sectors.get(k, "Unknown"), 0) + w
    if sec_w:
        res["Sector shock (-15% largest sector)"] = max(sec_w.values()) * -15
    return {k: round(v, 3) for k, v in res.items()}


def risk_score(weights: dict[str, float], vols: dict[str, float], sectors: dict[str, str]) -> dict:
    """0 (low) - 100 (high). Combines gross exposure, weighted volatility and concentration (HHI)."""
    gross = sum(weights.values())
    if gross == 0:
        return {"score": 0, "gross": 0.0, "wvol": 0.0, "hhi": 0.0, "label": "Cash only"}
    wvol = sum(w * vols.get(k, 0.25) for k, w in weights.items()) / gross
    sec_w: dict[str, float] = {}
    for k, w in weights.items():
        sec_w[sectors.get(k, "Unknown")] = sec_w.get(sectors.get(k, "Unknown"), 0) + w / gross
    hhi = sum(v * v for v in sec_w.values())
    score = float(np.clip(40 * gross + 120 * wvol + 30 * hhi, 0, 100))
    label = "Low" if score < 35 else "Moderate" if score < 60 else "High"
    return {"score": round(score), "gross": gross, "wvol": wvol, "hhi": hhi, "label": label}
