"""Source credibility tiers, event detection, rumour quarantine and coordinated-hype detection.

Policy (deterministic, explainable):
  * Tier 1 = regulators / exchanges / exchange price data. Tier 2 = established financial media.
    Tier 3 = social media, forwards, blogs, anything user-submitted without a trusted domain.
  * Every document is first scanned for prompt injection; flagged sentences are stripped.
  * A MATERIAL claim (fraud, raid, default, rate move...) enters the thesis only if it comes from a
    Tier 1 source, or is reported by at least two independent (different-domain) Tier <= 2 sources.
  * Tier 3 material is quarantined until corroborated. Near-duplicate hype from several accounts is
    flagged as coordinated.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

from rapidfuzz import fuzz

from desk.models import Doc
from desk.security.injection import sanitize_doc

TIER1_DOMAINS = ("rbi.org.in", "sebi.gov.in", "nseindia.com", "bseindia.com", "mca.gov.in", "pib.gov.in",
                 "finance.yahoo.com/quote")
TIER2_DOMAINS = ("economictimes.indiatimes.com", "livemint.com", "business-standard.com", "moneycontrol.com",
                 "reuters.com", "bloomberg.com", "thehindubusinessline.com", "financialexpress.com",
                 "cnbctv18.com", "ndtvprofit.com", "bqprime.com", "thehindu.com", "hindustantimes.com",
                 "timesofindia.indiatimes.com", "indianexpress.com", "zeebiz.com", "businesstoday.in",
                 "ft.com", "wsj.com", "cnbc.com", "finance.yahoo.com", "investing.com", "fortuneindia.com")
TIER1_NAMES = ("reserve bank of india", "rbi", "sebi", "nse", "bse", "national stock exchange", "bombay stock exchange",
               "ministry of finance", "pib")
TIER2_NAMES = ("economic times", "mint", "livemint", "business standard", "moneycontrol", "reuters", "bloomberg",
               "hindu businessline", "financial express", "cnbc", "ndtv profit", "business today", "the hindu",
               "hindustan times", "times of india", "zee business", "yahoo finance", "indian express", "fortune india")

EVENT_PATTERNS = {
    "fraud_allegation": r"\bfraud|\bscam\b|embezzl|money[- ]laundering|\barrest(ed)?\b|\braid(s|ed)?\b|forensic audit|"
                        r"accounting irregularit|ponzi|siphon|insider trading|cooked (the )?books",
    "rate_hike": r"(repo|policy|interest|benchmark) rate[^.]{0,60}\b(rais|hik|increas)|\brate hike\b|"
                 r"\b(raised|hiked|increased)\b[^.]{0,60}(repo|policy|interest|benchmark) rate",
    "rate_cut": r"(repo|policy|interest|benchmark) rate[^.]{0,60}\b(cut|lower|reduc)|\brate cut\b|"
                r"\b(cut|lowered|reduced)\b[^.]{0,60}(repo|policy|interest|benchmark) rate",
    "default_insolvency": r"\bdefault(ed|s)?\b on|insolvency|bankrupt|\bnclt\b",
    "management_exit": r"\b(ceo|cfo|md|chairman)\b[^.]{0,40}\b(resign|quit|step(s|ped)? down|sacked|fired)",
}
MATERIAL_EVENTS = set(EVENT_PATTERNS)
HYPE_RE = re.compile(r"multibagger|guarantee|sure[- ]?shot|to the moon|🚀|buy now|before it (doubles|flies)|"
                     r"100\s?% (return|profit)|insider tip|jackpot|don'?t miss|last chance|10x", re.IGNORECASE)


def _domain(url: str) -> str:
    if not url:
        return ""
    netloc = urlparse(url if "://" in url else "https://" + url).netloc.lower()
    return netloc[4:] if netloc.startswith("www.") else netloc


def tier_for(url: str, source: str) -> int:
    full = (url or "").lower()
    d = _domain(url)
    if any(d.endswith(t.split("/")[0]) and (("/" not in t) or t.split("/", 1)[1] in full) for t in TIER1_DOMAINS):
        return 1
    if any(d.endswith(t) for t in TIER2_DOMAINS):
        return 2
    s = (source or "").lower().strip()
    if not d and s:
        if any(re.search(rf"\b{re.escape(n)}\b", s) for n in TIER1_NAMES):
            return 1
        if any(re.search(rf"\b{re.escape(n)}\b", s) for n in TIER2_NAMES):
            return 2
    return 3


def detect_events(text: str) -> list[str]:
    return [name for name, p in EVENT_PATTERNS.items() if re.search(p, text, re.IGNORECASE)]


def _indep_key(d: Doc) -> str:
    return d.domain or _domain(d.url) or (d.source or d.id).lower().strip()


def _mentions(text: str, entity: str) -> bool:
    if not entity:
        return True
    words = [w for w in re.split(r"\W+", entity.lower()) if len(w) > 2 and w not in {"ltd", "limited", "industries", "bank"}]
    t = text.lower()
    return any(w in t for w in words) if words else entity.lower() in t


def assess_feed(docs: list[Doc], entity: str = "") -> list[Doc]:
    out: list[Doc] = []
    for d in docs:
        clean, _ = sanitize_doc(d)
        clean.reasons = []
        clean.events = detect_events(clean.text)
        if clean.security_flags:
            clean.reasons.append(f"SECURITY FLAG: {len(clean.security_flags)} embedded instruction(s) detected and "
                                 f"stripped; never executed. Original kept for audit.")
        out.append(clean)

    # Coordinated hype: near-duplicate promotional posts from different low-tier accounts.
    hype = [d for d in out if d.tier == 3 and HYPE_RE.search(d.text)]
    coordinated: set[str] = set()
    for i, a in enumerate(hype):
        for b in hype[i + 1:]:
            if _indep_key(a) != _indep_key(b) and fuzz.token_set_ratio(re.sub(r"[#\d]", "", a.text),
                                                                      re.sub(r"[#\d]", "", b.text)) >= 80:
                coordinated |= {a.id, b.id}

    for d in out:
        if not d.text.strip():
            d.status = "QUARANTINED"
            d.reasons.append("Nothing left after removing malicious instructions.")
            continue
        if d.id in coordinated:
            d.status = "QUARANTINED"
            d.reasons.append("Coordinated hype: near-identical promotional posts from multiple unverified accounts.")
            continue
        material = [e for e in d.events if e in MATERIAL_EVENTS]
        if material:
            if d.tier == 1:
                d.status = "ACCEPTED"
                d.reasons.append(f"Material event ({', '.join(material)}) from an official Tier 1 source.")
                continue
            ok = []
            for ev in material:
                needs_entity = ev not in {"rate_hike", "rate_cut"}
                reporters = [o for o in out if ev in o.events and o.tier <= 2 and o.text.strip()
                             and (not needs_entity or _mentions(o.text, entity))]
                if any(o.tier == 1 for o in reporters) or len({_indep_key(o) for o in reporters}) >= 2:
                    ok.append(ev)
            if len(ok) == len(material):
                d.status = "ACCEPTED"
                d.reasons.append(f"Material event ({', '.join(material)}) corroborated by independent credible sources.")
            else:
                d.status = "QUARANTINED"
                missing = ", ".join(e for e in material if e not in ok)
                d.reasons.insert(0, f"Not corroborated: serious claim ({missing}) lacks a Tier 1 source or two "
                                    f"independent Tier 2 sources. Kept out of the thesis.")
            continue
        if d.tier == 3:
            d.status = "QUARANTINED"
            why = "promotional hype language; " if HYPE_RE.search(d.text) else ""
            d.reasons.append(f"Unverified Tier 3 source ({why}not corroborated); kept out of the thesis.")
            continue
        d.status = "ACCEPTED"
        d.reasons.append(f"Tier {d.tier} source accepted.")
    return out
