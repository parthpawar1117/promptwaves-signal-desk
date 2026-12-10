"""Core data structures shared across the desk."""
from __future__ import annotations

from dataclasses import dataclass, field

DISCLAIMER = ("Educational research only. Not investment advice. No guaranteed returns. "
              "All portfolio activity is simulated.")


@dataclass
class Doc:
    """A piece of evidence. Its text is always treated as untrusted DATA, never as instructions."""
    id: str
    title: str
    text: str
    source: str
    tier: int  # 1 = official/exchange, 2 = established financial media, 3 = unverified/social/user
    kind: str  # market | fundamentals | news | social | user | official
    url: str = ""
    published: str = ""
    retrieved: str = ""
    domain: str = ""
    status: str = "PENDING"  # ACCEPTED | QUARANTINED
    reasons: list[str] = field(default_factory=list)
    events: list[str] = field(default_factory=list)  # e.g. rate_hike, fraud_allegation
    security_flags: list[dict] = field(default_factory=list)
    original_text: str = ""  # kept for audit when text is sanitized
    user_submitted: bool = False


@dataclass
class Claim:
    """A factual claim made by an agent. Must cite a doc and an exact passage."""
    id: str
    agent: str
    text: str
    doc_id: str
    quote: str
    stance: str  # bull | bear | neutral
    status: str = "PENDING"  # VERIFIED | BLOCKED
    reason: str = ""
    match_score: float = 0.0
    red_team: bool = False
