"""FinancialJuice wire (optional, paid): REST history plus a short WebSocket top-up.

Schema: https://beta.financialjuice.com/developers/docs (v1, read 22 Dec 2026).
Trader-plan keys are locked to one channel for two hours, so the calendar is requested first and a
`channel_locked` refusal on news is treated as partial, not as a failure.
"""
from __future__ import annotations

import datetime as dt
import json
import time

from ..models import Bundle, Headline, Health, SpeakerItem
from ..timeutil import UTC, parse_utc
from ..transport import FetchError, SchemaError
from .base import Context

NO_RETRY = {"missing_key", "invalid_key", "ip_not_allowed", "origin_not_allowed", "bad_lang", "channel_locked",
            "no_plan", "connection_replaced"}


def calendar_item(ctx: Context, item: dict, url: str, at: dt.datetime, out: Bundle) -> bool:
    """Returns False when required fields are missing."""
    if not item.get("title") or not item.get("timeUtc"):
        return False
    when, title, country = parse_utc(item["timeUtc"]), item["title"], str(item.get("country", ""))
    revised = item.get("revision")
    raw = {"actual": item.get("actual"), "forecast": item.get("forecast"), "previous": revised or item.get("previous")}
    if revised:
        raw["previous_first"] = item.get("previous")
    record = ctx.record(title, country, when, "FinancialJuice", "wire", url, at, **raw)
    if record:
        out.records.append(record)
    elif item.get("type") not in (None, 1) and any(w in title.lower() for w in ("speak", "speech", "press conference")):
        bank = {"US": "Fed", "EU": "ECB"}.get(country, country)
        out.speakers.append(SpeakerItem(when, bank, title, "Scheduled", "Unknown", "FinancialJuice", at))
    return True


def news_item(item: dict, at: dt.datetime, out: Bundle) -> bool:
    if not item.get("title") or not item.get("datePublished"):
        return False
    out.headlines.append(Headline(parse_utc(item["datePublished"]), item["title"], "FinancialJuice", item.get("link", ""), at))
    return True


def _rest_pages(ctx, base, path, params, headers, max_pages=6):
    for _ in range(max_pages):
        response = ctx.transport.get(f"{base}{path}", params, headers)
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise SchemaError(f"FinancialJuice {path}: 'data' list missing")
        yield response, payload["data"]
        following = payload.get("next")
        if not following:
            return
        path, params = following.removeprefix("/v1"), None


def _listen(ctx: Context, url: str, key: str, seconds: float, out: Bundle) -> tuple[int, str]:
    if ctx.ws_factory:
        socket = ctx.ws_factory(url, key)
    else:
        import websocket
        socket = websocket.create_connection(url, header=[f"X-API-Key: {key}"], timeout=5)
    seen, note, deadline = 0, "", time.monotonic() + seconds
    try:
        while time.monotonic() < deadline:
            try:
                message = json.loads(socket.recv() or "null")
            except json.JSONDecodeError:
                out.schema_issues.append("FinancialJuice WS: non-JSON frame")
                continue
            except Exception as exc:                 # read timeout on a quiet feed, or the server closed
                if "Timeout" in type(exc).__name__:
                    continue
                note = f"closed ({type(exc).__name__})"
                break
            if not isinstance(message, dict):
                note = "closed by server"
                break
            kind, data, now = message.get("type"), message.get("data") or {}, dt.datetime.now(UTC)
            if kind == "error":
                code = message.get("code", "error")
                note = f"{code}{' (will not retry)' if code in NO_RETRY else ''}"
                break
            if kind == "news" and message.get("event") != "deleted":
                seen += news_item(data, now, out)
            elif kind == "calendar" and message.get("event") != "deleted":
                seen += calendar_item(ctx, data, "wss://stream.financialjuice.com/v1/stream", now, out)
    finally:
        socket.close()
    return seen, note


def fetch(ctx: Context) -> Bundle:
    out, cfg = Bundle(), ctx.section("financialjuice")
    key = ctx.settings.secret("FINANCIALJUICE_API_KEY")
    if not key:
        out.health.append(Health("FinancialJuice", "SKIPPED", "FINANCIALJUICE_API_KEY not set"))
        return out
    base = (ctx.settings.secret("FINANCIALJUICE_API_URL") or cfg["rest_url"]).rstrip("/")
    headers, notes, ok, count, bad = {"X-API-Key": key}, [], 0, 0, 0
    try:                                             # the API serves at most 31 days per request
        cursor = ctx.start
        while cursor <= ctx.end:
            stop = min(cursor + dt.timedelta(days=30), ctx.end)
            params = {"from": cursor.isoformat(), "to": stop.isoformat(), "country": ",".join(cfg["countries"]), "limit": 500}
            for response, items in _rest_pages(ctx, base, "/calendar", params, headers):
                for item in items:
                    good = calendar_item(ctx, item, "https://www.financialjuice.com/", response.retrieved_at, out)
                    count, bad = count + good, bad + (not good)
            cursor = stop + dt.timedelta(days=1)
        ok += 1
    except FetchError as exc:
        notes.append(f"calendar: {exc}")
    try:
        response = ctx.transport.get(f"{base}/news", {"limit": 50, "min_level": 3}, headers)
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise SchemaError("FinancialJuice /news: 'data' list missing")
        for item in payload["data"]:
            good = news_item(item, response.retrieved_at, out)
            count, bad = count + good, bad + (not good)
        ok += 1
    except FetchError as exc:
        notes.append(f"news: {exc}")
    ws_url = ctx.settings.secret("FINANCIALJUICE_WS_URL")
    if ws_url and (ctx.transport.kind == "live" or ctx.ws_factory):
        try:
            seen, note = _listen(ctx, ws_url, key, cfg.get("ws_listen_seconds", 8), out)
            count += seen
            notes.append(f"WS: {note or f'{seen} messages'}")
        except Exception as exc:
            notes.append(f"WS: unavailable ({type(exc).__name__})")
    if bad:
        out.schema_issues.append(f"FinancialJuice: {bad} item(s) without title/time were dropped")
    status = "OK" if ok == 2 else "PARTIAL" if ok or count else "FAILED"
    out.health.append(Health("FinancialJuice", status, "; ".join(notes) or "REST calendar and news", count, ctx.as_of))
    return out
