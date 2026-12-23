"""AI macro desk brief and Q&A using an OpenAI-compatible chat completions endpoint."""
from __future__ import annotations

import datetime as dt
import json

import requests

from .timeutil import UTC

DEFAULT_BASE_URL = "https://api.arena.ai/v1"
DEFAULT_MODEL = "arena-auto"
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
GEMINI_MODEL = "gemini-flash-latest"
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
GROQ_MODEL = "openai/gpt-oss-120b"


def _compact_context(report: dict) -> dict:
    books = {
        k: {
            "bias": b.get("label"),
            "score": b.get("score"),
            "quote": (b.get("quote") or {}).get("price"),
            "thesis": b.get("thesis"),
            "levels": [{"label": lv["label"], "value": lv["value"]} for lv in (b.get("levels") or [])[:5]],
        }
        for k, b in (report.get("books") or {}).items()
    }
    upcoming = [
        {"name": e["name"], "time": e["time"], "forecast": (e.get("forecast") or {}).get("text"),
         "previous": (e.get("previous") or {}).get("text"), "lean": e.get("lean")}
        for e in (report.get("upcoming") or [])[:8]
    ]
    prior = [
        {"name": e["name"], "actual": (e.get("actual") or {}).get("text"),
         "forecast": (e.get("forecast") or {}).get("text"), "units": e.get("units")}
        for e in (report.get("prior") or [])[:6]
    ]
    headlines = [h["title"] for h in (report.get("headlines") or [])[:6]]
    return {"as_of": report.get("as_of"), "regimes": report.get("regimes"), "books": books,
            "upcoming": upcoming, "prior": prior, "headlines": headlines}


def analyze_report(report: dict, api_key: str, question: str = "",
                   base_url: str = "", model: str = "", timeout: int = 35) -> dict:
    """Ask the configured AI model to summarize or answer a question grounded in `report`."""
    if not api_key or not api_key.strip():
        raise ValueError("AI_API_KEY is not set.")
    endpoint = (base_url or DEFAULT_BASE_URL).rstrip("/") + "/chat/completions"
    chosen_model = (model or DEFAULT_MODEL).strip()
    context = json.dumps(_compact_context(report), separators=(",", ":"))
    prompt = question.strip() or (
        "Give a concise institutional macro desk brief (max 6 bullet points): "
        "key bias across DXY, EUR/USD, Nasdaq 100 and XAU/USD, top upcoming catalysts, and key levels to watch."
    )
    try:
        response = requests.post(
            endpoint,
            headers={"Authorization": f"Bearer {api_key.strip()}", "Content-Type": "application/json"},
            json={
                "model": chosen_model,
                "temperature": 0.2,
                "messages": [
                    {"role": "system",
                     "content": ("You are a macro trading desk analyst. Use ONLY the numbers, levels, and events in the "
                                 "provided briefing JSON. Be concise and direct. Never invent prices or dates.")},
                    {"role": "user", "content": f"Briefing data:\n{context}\n\nRequest:\n{prompt}"},
                ],
            },
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise ValueError(f"AI request failed ({type(exc).__name__})") from exc
    if response.status_code >= 400:
        raise ValueError(f"AI provider returned HTTP {response.status_code}: {response.text[:160]}")
    payload = response.json()
    choices = payload.get("choices") or []
    text = ((choices[0].get("message") or {}).get("content") or "").strip() if choices else ""
    if not text:
        raise ValueError("AI provider returned an empty response")
    return {"summary": text, "model": payload.get("model") or chosen_model, "at": dt.datetime.now(UTC).isoformat()}


def analyze_with_fallback(report: dict, providers: list[tuple[str, str, str]],
                          question: str = "", timeout: int = 35) -> dict:
    """Try each (base_url, model, api_key) provider in order and fall back automatically on error."""
    active = [(u, m, k) for u, m, k in providers if k and k.strip()]
    if not active:
        raise ValueError("No AI key is active. Set GEMINI_API_KEY, GROQ_API_KEY, or AI_API_KEY under API keys.")
    errors = []
    for base_url, model, api_key in active:
        try:
            return analyze_report(report, api_key, question=question, base_url=base_url, model=model, timeout=timeout)
        except ValueError as exc:
            errors.append(f"{model}: {exc}")
    raise ValueError("All AI providers failed: " + " | ".join(errors))
