"""Build the OPHANIM TRADES briefing.

  python -m src.pipeline                              live run, using whichever keys are set
  python -m src.pipeline --mode snapshot --data DIR   rebuild from captured real responses
  python -m src.pipeline --mode fixture               offline dry run on synthetic data (CI)
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path

from .config import ROOT, Settings, load_settings
from .connectors import collect
from .connectors.base import Context
from .forecast.bias import Bias, Playbook, Quality, build_playbooks, score_bias, score_quality
from .forecast.factors import Factor, Regimes, build_factors, build_regimes
from .forecast.scenarios import Tree, build_tree
from .models import Bundle, MacroEvent
from .pdf.render import render
from .reconcile import Conflict, merge_speakers, reconcile
from .timeutil import CASABLANCA, UTC, assert_current_tzdata
from .transport import LiveTransport, ReplayTransport

log = logging.getLogger("ophanim")
LEDGER = ROOT / "data" / "curated" / "releases.json"
FIXTURE = ROOT / "fixtures" / "synthetic"


@dataclass
class Report:
    settings: Settings
    kind: str                    # live | captured | synthetic
    label: str
    as_of: dt.datetime
    generated: dt.datetime
    run_id: str
    bundle: Bundle
    prior: list[MacroEvent]
    upcoming: list[MacroEvent]
    conflicts: list[Conflict]
    factors: dict[str, Factor]
    regimes: Regimes
    biases: dict[str, Bias]
    trees: list[Tree]
    playbooks: dict[str, Playbook]
    quality: Quality
    dataset_note: str = ""

    @property
    def cfg(self) -> dict:
        return self.settings.cfg


def build_report(settings: Settings, transport, as_of: dt.datetime, ledger: Path | None, label: str = "", generated: dt.datetime | None = None,
                 ws_factory=None) -> Report:
    cfg = settings.cfg
    bundle = collect(Context(settings, transport, as_of, ledger, ws_factory))
    bundle.speakers = merge_speakers(bundle.speakers)
    events, conflicts = reconcile(bundle, cfg, as_of)
    prior = [e for e in events if e.time <= as_of]
    upcoming = [e for e in events if e.time > as_of]
    factors = build_factors(events, bundle.series, cfg, as_of)
    regimes = build_regimes(bundle.series, cfg["bias"]["corr_obs"])
    trees = [build_tree(e, cfg["events"][e.key], regimes) for e in upcoming]
    biases = score_bias(factors, events, bundle, cfg, as_of)
    digest = hashlib.sha256(json.dumps([cfg, [repr(e) for e in events], sorted((k, s.last[0].isoformat(), s.last[1]) for k, s in bundle.series.items())],
                                       default=str, sort_keys=True).encode()).hexdigest()[:6].upper()
    return Report(settings, transport.kind, label, as_of, generated or dt.datetime.now(UTC), f"OT-{as_of:%Y%m%d-%H%M}-{digest}", bundle, prior,
                  upcoming, conflicts, factors, regimes, biases, trees, build_playbooks(biases, bundle, trees, regimes, cfg["events"]),
                  score_quality(prior, upcoming, bundle, cfg, as_of))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m src.pipeline", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=("live", "snapshot", "fixture"), default="live")
    parser.add_argument("--data", type=Path, help="snapshot directory (snapshot mode)")
    parser.add_argument("--out", type=Path, help="output directory; default reports/, or reports/fixture/ in fixture mode")
    parser.add_argument("--strict", action="store_true", help="exit 3 when a live run finds no usable market or calendar data")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    assert_current_tzdata()

    if args.mode == "live":
        settings = load_settings()
        transport, as_of, ledger, label = LiveTransport(**settings.cfg["http"]), dt.datetime.now(UTC), LEDGER, "LIVE RUN"
    else:
        # Replays ignore the caller's keys so that the output depends only on the files.
        directory = args.data or (FIXTURE if args.mode == "fixture" else None)
        if directory is None:
            parser.error("--mode snapshot needs --data DIR")
        transport = ReplayTransport(directory)
        if (transport.kind == "synthetic") != (args.mode == "fixture"):
            parser.error(f"{directory} holds {transport.kind} data and cannot be used in {args.mode} mode")
        settings = load_settings(env=transport.manifest.get("placeholder_keys", {}))
        as_of, label = transport.as_of, transport.manifest["label"]
        ledger = (directory if transport.kind == "synthetic" else ROOT) / transport.manifest["curated"]

    report = build_report(settings, transport, as_of, ledger, label)
    report.dataset_note = "" if args.mode == "live" else transport.manifest.get("note", "")
    out = args.out or ROOT / "reports" / ("fixture" if args.mode == "fixture" else "")
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"ophanim_trades_macro_{as_of.astimezone(CASABLANCA):%Y-%m-%d}.pdf"
    pages = render(report, path)

    for h in report.bundle.health:
        log.info("%-22s %-8s %s", h.connector, h.status, h.detail)
    for issue in report.bundle.schema_issues:
        log.warning("schema: %s", issue)
    if settings.missing_keys:
        log.info("missing keys: %s", ", ".join(settings.missing_keys))
    log.info("%s  %d pages, data quality %d/100, %s", path, pages, report.quality.score, report.run_id)
    if args.strict and not (report.bundle.series and report.upcoming):
        log.error("strict: market series or upcoming calendar is empty")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
