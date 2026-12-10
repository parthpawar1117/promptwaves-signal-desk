"""Deterministic citation verifier.

An agent may *propose* a claim; only this module decides whether it is supported.
Checks, in order:
  1. The claim carries a source id and a quoted passage.
  2. The source exists and was not quarantined.
  3. The quoted passage really occurs in the source text (exact, or near-exact >= 92% fuzzy).
  4. Every number in the claim appears in the quoted passage (within 1% relative tolerance).
"""
from __future__ import annotations

import re
from dataclasses import replace

from rapidfuzz import fuzz

from desk.models import Claim, Doc

FUZZY_THRESHOLD = 92.0
_PERIOD_RE = re.compile(r"(?<![\d.,])\d+(?:\.\d+)?\s*-?\s*(?:days?|weeks?|months?|years?)\b", re.IGNORECASE)
_NUM_RE = re.compile(r"(?<![A-Za-z])-?\d[\d,]*(?:\.\d+)?")


def _norm(s: str) -> str:
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", s).strip().lower()


def numbers_in(text: str) -> list[float]:
    out = []
    for m in _NUM_RE.findall(text):
        try:
            out.append(float(m.replace(",", "")))
        except ValueError:
            pass
    return out


def _num_supported(n: float, pool: list[float]) -> bool:
    for p in pool:
        if p == n or (p != 0 and abs(p - n) / abs(p) <= 0.01) or abs(p - n) <= 0.01:
            return True
    return False


def verify_claim(claim: Claim, docs: dict[str, Doc]) -> Claim:
    def blocked(reason: str, score: float = 0.0) -> Claim:
        return replace(claim, status="BLOCKED", reason=reason, match_score=score)

    if not claim.doc_id or not claim.quote.strip():
        return blocked("No citation: claim has no source id or quoted passage (unsourced = hallucination).")
    doc = docs.get(claim.doc_id)
    if doc is None:
        return blocked(f"Cited source '{claim.doc_id}' does not exist in the evidence set.")
    if doc.status == "QUARANTINED":
        return blocked(f"Cited source '{claim.doc_id}' is quarantined (unverified or manipulated) and cannot support claims.")

    q, body = _norm(claim.quote), _norm(doc.text)
    if q in body:
        score = 100.0
    else:
        score = float(fuzz.partial_ratio(q, body)) if len(q) <= len(body) else 0.0
        if score < FUZZY_THRESHOLD:
            return blocked(f"Quoted passage not found in source '{claim.doc_id}' (best match {score:.0f}%, "
                           f"need {FUZZY_THRESHOLD:.0f}%).", score)

    quote_nums = numbers_in(claim.quote)
    doc_nums = numbers_in(doc.text)
    altered = [n for n in quote_nums if not any(n == d or abs(n - d) <= 1e-9 for d in doc_nums)]
    if altered:
        shown = ", ".join(f"{a:g}" for a in altered)
        return blocked(f"Quoted passage was altered: number(s) {shown} do not occur in source '{claim.doc_id}'.", score)
    # Time-window phrases ("20-day", "1 year", "4 weeks") describe a period, not a reported figure, so they are
    # ignored in the CLAIM only. Numbers inside the quote are still checked strictly against the source above.
    claim_text = _PERIOD_RE.sub(" ", claim.text)
    missing = [n for n in numbers_in(claim_text) if not _num_supported(n, quote_nums)]
    if missing:
        shown = ", ".join(f"{m:g}" for m in missing)
        return blocked(f"Number(s) {shown} in the claim do not appear in the cited passage.", score)

    return replace(claim, status="VERIFIED", reason=f"Passage found in '{doc.title}' ({score:.0f}% match); numbers match.",
                   match_score=score)


def verify_claims(claims: list[Claim], docs: dict[str, Doc]) -> list[Claim]:
    return [verify_claim(c, docs) for c in claims]
