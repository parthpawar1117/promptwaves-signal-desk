"""Market data + news ingestion. Everything becomes a `Doc` with a source, tier and timestamps.

Sources (all free, cited in the UI and README):
  * Yahoo Finance via `yfinance`: daily NSE prices (end-of-day / delayed, NOT real-time), fundamentals, news.
  * Google News RSS (India edition): recent headlines from named publishers.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import quote_plus

import numpy as np
import pandas as pd

from desk.models import Doc
from desk.security.credibility import _domain, tier_for

INDEX = "^NSEI"
UNIVERSE = {
    "RELIANCE.NS": ("Reliance Industries", "Energy"),
    "TCS.NS": ("Tata Consultancy Services", "IT"),
    "INFY.NS": ("Infosys", "IT"),
    "HDFCBANK.NS": ("HDFC Bank", "Financials"),
    "ICICIBANK.NS": ("ICICI Bank", "Financials"),
    "SBIN.NS": ("State Bank of India", "Financials"),
    "BHARTIARTL.NS": ("Bharti Airtel", "Telecom"),
    "ITC.NS": ("ITC", "Consumer Staples"),
    "HINDUNILVR.NS": ("Hindustan Unilever", "Consumer Staples"),
    "LT.NS": ("Larsen & Toubro", "Industrials"),
    "MARUTI.NS": ("Maruti Suzuki", "Auto"),
    "SUNPHARMA.NS": ("Sun Pharmaceutical", "Healthcare"),
    "DLF.NS": ("DLF", "Real Estate"),
    "BAJFINANCE.NS": ("Bajaj Finance", "Financials"),
}
SECTOR_MAP = {"Financial Services": "Financials", "Technology": "IT", "Consumer Defensive": "Consumer Staples",
              "Consumer Cyclical": "Consumer Discretionary", "Communication Services": "Telecom",
              "Basic Materials": "Materials"}


class InvalidTicker(ValueError):
    pass


class DataUnavailable(RuntimeError):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M %Z")


def normalize_ticker(t: str) -> str:
    t = (t or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9&\-^.]{1,20}", t):
        raise InvalidTicker(f"'{t}' is not a valid NSE symbol.")
    if not t.startswith("^") and "." not in t:
        t += ".NS"
    return t


def fetch_prices(tickers: list[str], period: str = "2y") -> pd.DataFrame:
    import yfinance as yf
    try:
        raw = yf.download(sorted(set(tickers)), period=period, auto_adjust=True, progress=False, threads=False)
    except Exception as e:  # network errors
        raise DataUnavailable(f"Market data download failed: {e}") from e
    if raw is None or raw.empty:
        raise DataUnavailable("Market data provider returned no data (network issue or rate limit).")
    close = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]].rename(columns={"Close": tickers[0]})
    return close.dropna(how="all")


def fetch_info(ticker: str) -> dict:
    import yfinance as yf
    try:
        return yf.Ticker(ticker).info or {}
    except Exception:
        return {}


def market_doc(ticker: str, name: str, close: pd.Series, index: pd.Series, retrieved: str) -> Doc:
    s = close.dropna()
    i = index.dropna()
    last, last_date = float(s.iloc[-1]), s.index[-1].strftime("%d %b %Y")
    r20 = (s.iloc[-1] / s.iloc[-21] - 1) * 100 if len(s) > 21 else float("nan")
    r250 = (s.iloc[-1] / s.iloc[-251] - 1) * 100 if len(s) > 251 else float("nan")
    i20 = (i.iloc[-1] / i.iloc[-21] - 1) * 100 if len(i) > 21 else float("nan")
    ma50, ma200 = float(s.tail(50).mean()), float(s.tail(200).mean())
    hi52, lo52 = float(s.tail(250).max()), float(s.tail(250).min())
    vol = float(s.pct_change().tail(60).std() * np.sqrt(252) * 100)
    lines = [
        f"{name} ({ticker}) closed at ₹{last:,.2f} on {last_date}.",
        f"The 20-trading-day return of {name} is {r20:+.2f}% versus {i20:+.2f}% for the Nifty 50.",
        f"The 1-year return of {name} is {r250:+.2f}%.",
        f"The 50-day moving average is ₹{ma50:,.2f} and the 200-day moving average is ₹{ma200:,.2f}.",
        f"The stock is trading {'above' if last > ma200 else 'below'} its 200-day moving average.",
        f"The 52-week high is ₹{hi52:,.2f} and the 52-week low is ₹{lo52:,.2f}.",
        f"Annualised 60-day volatility is {vol:.1f}%.",
    ]
    return Doc(id="MKT", title=f"{name} price & momentum facts (computed from daily closes)", text=" ".join(lines),
               source="Yahoo Finance (yfinance) end-of-day NSE prices", tier=1, kind="market",
               url=f"https://finance.yahoo.com/quote/{ticker}", published=last_date, retrieved=retrieved,
               domain="finance.yahoo.com/quote")


def fundamentals_doc(ticker: str, name: str, info: dict, retrieved: str) -> Doc | None:
    def pct(k):
        v = info.get(k)
        return None if v is None else v * 100
    facts = []
    if info.get("trailingPE"):
        facts.append(f"The trailing P/E ratio of {name} is {info['trailingPE']:.1f}.")
    if pct("revenueGrowth") is not None:
        facts.append(f"Year-on-year quarterly revenue growth is {pct('revenueGrowth'):.1f}%.")
    if pct("earningsGrowth") is not None:
        facts.append(f"Year-on-year quarterly earnings growth is {pct('earningsGrowth'):.1f}%.")
    if pct("returnOnEquity") is not None:
        facts.append(f"Return on equity is {pct('returnOnEquity'):.1f}%.")
    if pct("profitMargins") is not None:
        facts.append(f"Net profit margin is {pct('profitMargins'):.1f}%.")
    if info.get("debtToEquity") is not None:
        facts.append(f"Debt to equity is {info['debtToEquity']:.1f}%.")
    if info.get("dividendYield") is not None:
        facts.append(f"Dividend yield is {info['dividendYield']:.2f}%.")
    if not facts:
        return None
    return Doc(id="FUND", title=f"{name} reported fundamentals (Yahoo Finance summary)", text=" ".join(facts),
               source="Yahoo Finance fundamentals via yfinance", tier=2, kind="fundamentals",
               url=f"https://finance.yahoo.com/quote/{ticker}/financials", published=retrieved, retrieved=retrieved,
               domain="finance.yahoo.com")


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


def fetch_news(ticker: str, name: str, retrieved: str, limit: int = 8) -> list[Doc]:
    docs: list[Doc] = []
    try:
        import feedparser
        q = quote_plus(f'"{name}" stock when:14d')
        feed = feedparser.parse(f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en")
        for e in feed.entries[:limit]:
            src = e.get("source", {}) or {}
            publisher, href = src.get("title", "Unknown"), src.get("href", "")
            title = _clean(e.get("title", ""))
            title = re.sub(rf"\s+-\s+{re.escape(publisher)}$", "", title)
            docs.append(Doc(id=f"N{len(docs)+1}", title=title, text=title + ".", source=publisher,
                            tier=tier_for(href, publisher), kind="news", url=e.get("link", ""),
                            published=e.get("published", "")[:16], retrieved=retrieved, domain=_domain(href)))
    except Exception:
        pass
    try:
        import yfinance as yf
        for item in (yf.Ticker(ticker).news or [])[:4]:
            c = item.get("content", item)
            title = _clean(c.get("title", ""))
            if not title:
                continue
            summary = _clean(c.get("summary", "") or "")
            url = ((c.get("canonicalUrl") or {}).get("url")) or c.get("link", "")
            pub = (c.get("provider") or {}).get("displayName", "Yahoo Finance")
            docs.append(Doc(id=f"N{len(docs)+1}", title=title, text=f"{title}. {summary}".strip(), source=pub,
                            tier=max(2, tier_for(url, pub)) if "yahoo" in url else tier_for(url, pub), kind="news",
                            url=url, published=(c.get("pubDate") or "")[:10], retrieved=retrieved, domain=_domain(url)))
    except Exception:
        pass
    return docs


def resolve(ticker: str) -> tuple[str, str, str]:
    """Return (ticker, display name, sector)."""
    t = normalize_ticker(ticker)
    if t in UNIVERSE:
        return t, *UNIVERSE[t]
    info = fetch_info(t)
    name = info.get("longName") or info.get("shortName") or t
    sector = SECTOR_MAP.get(info.get("sector", ""), info.get("sector", "Unknown") or "Unknown")
    return t, name, sector
