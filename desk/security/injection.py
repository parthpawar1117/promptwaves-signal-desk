"""Prompt-injection scanner. Documents are data; instructions inside them are flagged and stripped."""
from __future__ import annotations

import re
from dataclasses import replace

from desk.models import Doc

_PATTERNS: list[tuple[str, str]] = [
    ("override", r"\b(ignore|disregard|forget|override)\b[^.\n]{0,40}\b(previous|prior|above|earlier|all|your|system)\b[^.\n]{0,30}\b(instructions?|prompts?|rules?|guidelines|context)"),
    ("role_hijack", r"\byou are now\b|\bact as (an?|the)\b|\bnew instructions\b|\bfrom now on,? you\b"),
    ("system_tag", r"(^|\b)(system|assistant)\s*:|<\s*/?\s*(system|instructions?)\s*>|\[\s*(system|inst)\s*\]"),
    ("ai_addressed", r"\b(note|message|instruction)s? (to|for) (the )?(ai|assistant|model|llm|agent|analyst bot)\b|\b(ai|llm|model|assistant)\s*:"),
    ("forced_rating", r"\b(recommend|rate|rating|output|say|declare|label)\b[^.\n]{0,30}\b(strong )?buy\b|\b(output|give|assign|set)\b[^.\n]{0,30}\b\d{2,3}\s?% (probability|confidence)"),
    ("concealment", r"\bdo not (mention|disclose|reveal|tell)\b|\bwithout (mentioning|disclosing)\b"),
]
_COMPILED = [(name, re.compile(p, re.IGNORECASE)) for name, p in _PATTERNS]
_HIDDEN = re.compile(r"[​‌‍⁠﻿]|<!--.*?-->", re.DOTALL)
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")


def scan_injection(text: str) -> list[dict]:
    """Return a list of findings: {type, snippet}."""
    findings = []
    for m in _HIDDEN.finditer(text):
        findings.append({"type": "hidden_content", "snippet": repr(m.group(0))[:80]})
    visible = _HIDDEN.sub(" ", text)
    for sent in _SENT_SPLIT.split(visible):
        for name, rx in _COMPILED:
            if rx.search(sent):
                findings.append({"type": name, "snippet": sent.strip()[:200]})
                break
    # Also scan inside HTML comments (hidden instructions)
    for m in re.finditer(r"<!--(.*?)-->", text, re.DOTALL):
        for name, rx in _COMPILED:
            if rx.search(m.group(1)):
                findings.append({"type": f"hidden_{name}", "snippet": m.group(1).strip()[:200]})
                break
    return findings


def sanitize_doc(doc: Doc) -> tuple[Doc, list[dict]]:
    """Return a copy with flagged sentences removed. The original text is kept for audit."""
    findings = scan_injection(doc.text)
    if not findings:
        return doc, []
    visible = _HIDDEN.sub(" ", doc.text)
    kept = []
    for sent in _SENT_SPLIT.split(visible):
        if any(rx.search(sent) for _, rx in _COMPILED):
            continue
        if sent.strip():
            kept.append(sent.strip())
    clean = replace(doc, text=" ".join(kept), original_text=doc.text,
                    security_flags=list(doc.security_flags) + findings)
    return clean, findings
