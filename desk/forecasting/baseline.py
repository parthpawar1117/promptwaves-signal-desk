"""Historical base rate + bounded judge adjustment. The AI can nudge, never invent, a probability."""
from __future__ import annotations

import numpy as np
import pandas as pd

MAX_ADJ_PP = 15.0


def base_rate(stock: pd.Series, index: pd.Series, horizon: int = 20) -> dict:
    """Share of historical `horizon`-day windows in which the stock beat the index (Laplace-smoothed)."""
    df = pd.concat([stock.rename("s"), index.rename("i")], axis=1).dropna()
    if len(df) <= horizon + 5:
        return {"prob": 0.5, "n": 0, "horizon": horizon, "note": "Insufficient history; neutral 50% prior."}
    rs = df["s"].pct_change(horizon).dropna()
    ri = df["i"].pct_change(horizon).dropna()
    beat = (rs > ri).astype(int)
    n, k = len(beat), int(beat.sum())
    prob = (k + 1) / (n + 2)
    return {"prob": float(prob), "n": n, "k": k, "horizon": horizon,
            "note": f"Beat the index in {k} of {n} overlapping {horizon}-trading-day windows."}


def backtest_brier(stock: pd.Series, index: pd.Series, horizon: int = 20, holdout: int = 120) -> dict:
    """Honest check: fit base rate on older data, score it on the most recent `holdout` days vs a 50% coin."""
    df = pd.concat([stock.rename("s"), index.rename("i")], axis=1).dropna()
    if len(df) < holdout + 3 * horizon:
        return {"available": False}
    train, test = df.iloc[:-holdout], df.iloc[-holdout - horizon:]
    p = base_rate(train["s"], train["i"], horizon)["prob"]
    outcome = ((test["s"].pct_change(horizon) > test["i"].pct_change(horizon)).astype(float)).dropna().iloc[horizon:]
    if outcome.empty:
        return {"available": False}
    brier = float(np.mean((p - outcome) ** 2))
    coin = float(np.mean((0.5 - outcome) ** 2))
    return {"available": True, "brier": brier, "coin_brier": coin, "n": int(len(outcome)), "p_train": p}


def bounded_forecast(base: float, adjustment_pp: float) -> dict:
    adj = float(np.clip(adjustment_pp, -MAX_ADJ_PP, MAX_ADJ_PP))
    prob = float(np.clip(base + adj / 100.0, 0.05, 0.95))
    return {"prob": prob, "base": base, "adjustment_pp": adj, "requested_pp": float(adjustment_pp),
            "clipped": abs(adjustment_pp) > MAX_ADJ_PP}


def confidence_label(n_windows: int, n_verified: int, n_quarantined: int) -> str:
    score = min(n_windows / 400, 1.0) * 0.5 + min(n_verified / 6, 1.0) * 0.5 - min(n_quarantined, 4) * 0.05
    return "High" if score > 0.75 else "Medium" if score > 0.45 else "Low"
