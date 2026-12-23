"""Discord OAuth2 authentication and signed session cookies for hosted web mode."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from http.cookies import SimpleCookie
from urllib.parse import urlencode

import requests

DISCORD_AUTH_URL = "https://discord.com/oauth2/authorize"
DISCORD_TOKEN_URL = "https://discord.com/api/v10/oauth2/token"
DISCORD_API = "https://discord.com/api/v10"
COOKIE_NAME = "ophanim_session"
STATE_COOKIE = "ophanim_oauth_state"
SESSION_TTL_S = 7 * 24 * 3600

_EPHEMERAL_SECRET = secrets.token_urlsafe(32)


def _secret() -> bytes:
    return (os.environ.get("SESSION_SECRET") or _EPHEMERAL_SECRET).encode("utf-8")


def discord_config() -> dict[str, str]:
    return {
        "client_id": os.environ.get("DISCORD_CLIENT_ID", "").strip(),
        "client_secret": os.environ.get("DISCORD_CLIENT_SECRET", "").strip(),
        "guild_id": os.environ.get("DISCORD_GUILD_ID", "").strip(),
        "role_id": os.environ.get("DISCORD_PREMIUM_ROLE_ID", "").strip(),
        "redirect_uri": os.environ.get("DISCORD_REDIRECT_URI", "").strip(),
    }


def auth_enabled() -> bool:
    cfg = discord_config()
    return bool(cfg["client_id"] and cfg["client_secret"] and cfg["guild_id"])


def sign_token(payload: dict, ttl_s: int = SESSION_TTL_S) -> str:
    data = {**payload, "exp": int(time.time()) + ttl_s}
    body = base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode("utf-8")).decode("ascii")
    sig = hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def verify_token(token: str) -> dict | None:
    if not token or "." not in token:
        return None
    body, sig = token.rsplit(".", 1)
    expected = hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(body.encode("ascii")).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if int(data.get("exp", 0)) < int(time.time()):
        return None
    return data


def read_cookie(header: str | None, name: str) -> str:
    if not header:
        return ""
    jar = SimpleCookie()
    try:
        jar.load(header)
    except Exception:
        return ""
    return jar[name].value if name in jar else ""


def login_url(redirect_uri: str, state: str) -> str:
    cfg = discord_config()
    params = {
        "client_id": cfg["client_id"],
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": "identify guilds.members.read",
        "state": state,
        "prompt": "none",
    }
    return f"{DISCORD_AUTH_URL}?{urlencode(params)}"


def exchange_code(code: str, redirect_uri: str, timeout: int = 15) -> dict:
    """Exchange an OAuth2 code for user info and verify Discord server + Premium role membership."""
    cfg = discord_config()
    token_res = requests.post(
        DISCORD_TOKEN_URL,
        data={
            "client_id": cfg["client_id"],
            "client_secret": cfg["client_secret"],
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=timeout,
    )
    if token_res.status_code >= 400:
        raise ValueError(f"Discord token exchange failed (HTTP {token_res.status_code})")
    access_token = token_res.json().get("access_token")
    if not access_token:
        raise ValueError("Discord did not return an access token")
    headers = {"Authorization": f"Bearer {access_token}"}
    user_res = requests.get(f"{DISCORD_API}/users/@me", headers=headers, timeout=timeout)
    if user_res.status_code >= 400:
        raise ValueError(f"Discord profile lookup failed (HTTP {user_res.status_code})")
    user = user_res.json()
    member_res = requests.get(f"{DISCORD_API}/users/@me/guilds/{cfg['guild_id']}/member", headers=headers, timeout=timeout)
    in_guild = member_res.status_code == 200
    roles = member_res.json().get("roles", []) if in_guild else []
    premium = in_guild and (not cfg["role_id"] or cfg["role_id"] in roles)
    return {
        "id": str(user.get("id", "")),
        "username": str(user.get("global_name") or user.get("username") or "Member"),
        "in_guild": in_guild,
        "premium": premium,
    }
