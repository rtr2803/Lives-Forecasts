"""Load config/pipeline.yaml plus environment secrets."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
# The packaged app unpacks itself into a temporary folder, so keys and reports live in the home folder instead.
HOME = Path.home() / "OphanimTrades" if getattr(sys, "frozen", False) else ROOT
SECRET_NAMES = ("LSE_API_KEY", "FINANCIALJUICE_API_KEY", "FRED_API_KEY", "FINNHUB_API_KEY", "FMP_API_KEY",
                "GEMINI_API_KEY", "GROQ_API_KEY", "AI_API_KEY")
OPTIONAL_NAMES = ("FINANCIALJUICE_WS_URL", "FINANCIALJUICE_API_URL", "AI_BASE_URL", "AI_MODEL")
DISABLED_KEY = "OPHANIM_DISABLED_KEYS"


@dataclass
class Settings:
    cfg: dict
    env: dict[str, str]
    disabled: frozenset[str] = frozenset()

    def secret(self, name: str) -> str | None:
        if name in self.disabled:
            return None
        return self.env.get(name) or None

    def has_key(self, name: str) -> bool:
        return bool(self.env.get(name))

    def is_enabled(self, name: str) -> bool:
        return name not in self.disabled

    @property
    def missing_keys(self) -> list[str]:
        return [n for n in SECRET_NAMES if not self.secret(n)]


def _read_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip("'\"")
    return values


def load_settings(path: Path | None = None, env: dict[str, str] | None = None) -> Settings:
    cfg = yaml.safe_load((path or ROOT / "config" / "pipeline.yaml").read_text(encoding="utf-8"))
    if env is None:
        env = {**_read_dotenv(HOME / ".env"), **{k: v for k, v in os.environ.items() if v}}
    names = SECRET_NAMES + OPTIONAL_NAMES
    raw_disabled = env.get(DISABLED_KEY, "")
    disabled = frozenset(k.strip() for k in raw_disabled.split(",") if k.strip() in SECRET_NAMES)
    return Settings(cfg, {k: env[k].strip() for k in names if env.get(k, "").strip()}, disabled)
