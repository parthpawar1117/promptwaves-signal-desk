"""Plain-language explanation for first-time investors, in English or Hindi (deterministic templates)."""
from __future__ import annotations


def explain(r: dict, lang: str = "en") -> dict:
    p = r["forecast"]["prob"]
    name, conf = r["name"], r["confidence"]
    bulls = [c for c in r["verified"] if c.stance == "bull"]
    bears = [c for c in r["verified"] if c.stance == "bear"]
    nq, nb = len(r["quarantined"]), len(r["blocked"])
    if lang == "hi":
        view = "बेहतर" if p > 0.5 else "कमज़ोर" if p < 0.5 else "बराबर"
        conf_hi = {"High": "उच्च", "Medium": "मध्यम", "Low": "कम"}[conf]
        return {
            "headline": f"{name}: अगले 4 हफ़्तों में Nifty 50 से {view} प्रदर्शन की संभावना {p:.0%} है।",
            "why": (f"पिछले 2 साल के आँकड़ों में यह शेयर {r['base']['prob']:.0%} बार Nifty से आगे रहा। "
                    f"हमारे एजेंटों ने {len(bulls)} सकारात्मक और {len(bears)} नकारात्मक, स्रोत-सत्यापित तथ्य पाए।"),
            "risks": ("क्या ग़लत हो सकता है: बाज़ार अचानक गिर सकता है, ब्याज दरें बदल सकती हैं, और 4 हफ़्ते का समय "
                      "बहुत छोटा है — कीमतें अनिश्चित रहती हैं।"),
            "trust": (f"भरोसा क्यों: हर दावे का स्रोत जाँचा गया। {nb} बिना-सबूत दावे रोके गए और {nq} अफ़वाहें / "
                      f"संदिग्ध दस्तावेज़ अलग रखे गए। विश्वास स्तर: {conf_hi}।"),
            "risk_note": (f"पेपर पोर्टफोलियो: एक शेयर में अधिकतम {r['limits']['max_position']:.0%}, एक सेक्टर में अधिकतम "
                          f"{r['limits']['max_sector']:.0%}। जोखिम स्तर: {r['risk']['label']}।"),
            "disclaimer": "केवल शैक्षिक शोध। निवेश सलाह नहीं। कोई गारंटीड रिटर्न नहीं। सारे ट्रेड काल्पनिक (पेपर) हैं।",
        }
    view = "beat" if p > 0.5 else "lag" if p < 0.5 else "match"
    return {
        "headline": f"{name}: we estimate a {p:.0%} chance it will beat the Nifty 50 over the next 4 weeks.",
        "why": (f"Historically it beat the index in {r['base']['prob']:.0%} of 4-week periods. Our agents then found "
                f"{len(bulls)} positive and {len(bears)} negative facts, each checked against its source, which moved "
                f"the estimate by {r['forecast']['adjustment_pp']:+.1f} percentage points (capped at ±15)."),
        "risks": ("What could go wrong: a market-wide fall, an interest-rate surprise or company news we have not seen. "
                  "Four weeks is short, so even a 60% estimate fails often."),
        "trust": (f"Why you can check this: every claim links to a source passage. {nb} unsupported claim(s) were "
                  f"blocked and {nq} rumour(s) or suspicious document(s) were kept out. Confidence: {conf}."),
        "risk_note": (f"Paper portfolio rules: at most {r['limits']['max_position']:.0%} in one stock and "
                      f"{r['limits']['max_sector']:.0%} in one sector; the rest stays in cash. Risk level: "
                      f"{r['risk']['label']}. Think of it as a practice account — no real money moves."),
        "disclaimer": r["disclaimer"],
        "view": view,
    }
