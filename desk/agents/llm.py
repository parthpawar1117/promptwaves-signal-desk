"""Minimal provider-agnostic LLM client. Returns parsed JSON or None (caller falls back to rules).

Configure via environment / Streamlit secrets:
  GEMINI_API_KEY (+ GEMINI_MODEL)                      -> Google Gemini (google-genai SDK)
  OPENAI_API_KEY (+ OPENAI_BASE_URL, OPENAI_MODEL)     -> any OpenAI-compatible API (OpenAI, Groq, OpenRouter)
"""
from __future__ import annotations

import json
import os
import re

import requests


def _load_dotenv() -> None:
    """Load a local, gitignored .env (KEY=VALUE lines) without overriding real env vars."""
    path = os.path.join(os.path.dirname(__file__), "..", "..", ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()


def _secret(name: str) -> str:
    v = os.environ.get(name, "")
    if v:
        return v
    try:
        import streamlit as st
        return str(st.secrets.get(name, ""))
    except Exception:
        return ""


def provider() -> dict:
    if _secret("GEMINI_API_KEY"):
        return {"name": "gemini", "model": _secret("GEMINI_MODEL") or "gemini-3.5-flash-lite"}
    if _secret("OPENAI_API_KEY"):
        return {"name": "openai-compatible", "model": _secret("OPENAI_MODEL") or "gpt-4o-mini",
                "base": _secret("OPENAI_BASE_URL") or "https://api.openai.com/v1"}
    return {"name": "none", "model": "rule-based"}


def _parse_json(text: str):
    if not text:
        return None
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


TRANSIENT_CODES = {408, 429, 500, 502, 503, 504, 529}


def _code(e: Exception):
    return getattr(e, "code", None) or getattr(getattr(e, "response", None), "status_code", None)


def classify_error(e: Exception) -> str:
    """'transient' = fast, retryable server/rate-limit errors (try Gemini again for the next agent).
    'permanent' = auth/config errors and timeouts (slow or will not fix itself): trip the circuit breaker."""
    if "timeout" in type(e).__name__.lower():
        return "permanent"
    code = _code(e)
    try:
        return "transient" if int(code) in TRANSIENT_CODES else "permanent"
    except (TypeError, ValueError):
        return "permanent"


def call_json(system: str, user: str, timeout: int = 30) -> tuple[dict | None, str]:
    """Returns (parsed_json_or_None, status_message)."""
    p = provider()
    try:
        if p["name"] == "gemini":
            from google import genai
            from google.genai import types
            # The SDK has no timeout by default; bound each call and let the SDK retry 429/5xx once.
            client = genai.Client(api_key=_secret("GEMINI_API_KEY"), http_options=types.HttpOptions(
                timeout=timeout * 1000, retry_options=types.HttpRetryOptions(attempts=2)))
            resp = client.models.generate_content(
                model=p["model"], contents=user,
                config=types.GenerateContentConfig(system_instruction=system, temperature=0.2,
                                                   response_mime_type="application/json"))
            data = _parse_json(resp.text or "")
        elif p["name"] == "openai-compatible":
            r = requests.post(f"{p['base'].rstrip('/')}/chat/completions", timeout=timeout,
                              headers={"Authorization": f"Bearer {_secret('OPENAI_API_KEY')}"},
                              json={"model": p["model"], "temperature": 0.2,
                                    "response_format": {"type": "json_object"},
                                    "messages": [{"role": "system", "content": system},
                                                 {"role": "user", "content": user}]})
            r.raise_for_status()
            data = _parse_json(r.json()["choices"][0]["message"]["content"])
        else:
            return None, "No LLM key configured: deterministic rule-based agents used."
    except Exception as e:  # never leak keys; report the error type, HTTP code and class only
        code = _code(e)
        return None, (f"LLM call failed ({type(e).__name__}{f' {code}' if code else ''}, {classify_error(e)}); "
                      "fell back to rule-based agent.")
    if data is None:
        return None, "LLM returned invalid JSON (transient); fell back to rule-based agent."
    return data, f"{p['name']}:{p['model']}"
