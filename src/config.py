"""Load config/pipeline.yaml plus environment secrets."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SECRET_NAMES = ("FINANCIALJUICE_API_KEY", "FRED_API_KEY", "FINNHUB_API_KEY", "FMP_API_KEY")
OPTIONAL_NAMES = ("FINANCIALJUICE_WS_URL", "FINANCIALJUICE_API_URL")


@dataclass
class Settings:
    cfg: dict
    env: dict[str, str]

    def secret(self, name: str) -> str | None:
        return self.env.get(name) or None

    @property
    def missing_keys(self) -> list[str]:
        return [n for n in SECRET_NAMES if not self.env.get(n)]


def _read_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip("'\"")
    return values


def load_settings(path: Path | None = None, env: dict[str, str] | None = None) -> Settings:
    cfg = yaml.safe_load((path or ROOT / "config" / "pipeline.yaml").read_text(encoding="utf-8"))
    if env is None:
        env = {**_read_dotenv(ROOT / ".env"), **{k: v for k, v in os.environ.items() if v}}
    names = SECRET_NAMES + OPTIONAL_NAMES
    return Settings(cfg, {k: env[k].strip() for k in names if env.get(k, "").strip()})
