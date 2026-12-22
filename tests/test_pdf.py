import json
import shutil

import pdfplumber
import pytest
from reportlab.pdfgen.canvas import Canvas

from scripts.check_pdf import problems
from src.config import load_settings
from src.models import NA, PressLevel
from src.pdf.render import render
from src.pipeline import build_report, main

from .helpers import AS_OF, FIXTURE, SNAPSHOT, FakeTransport


def text_of(path):
    with pdfplumber.open(path) as pdf:
        return " ".join(" ".join(p.extract_text() for p in pdf.pages).split())


def test_fixture_mode_builds_offline(tmp_path):
    assert main(["--mode", "fixture", "--out", str(tmp_path)]) == 0
    path = tmp_path / "ophanim_trades_macro_2026-05-12.pdf"
    assert problems(path) == []
    text = text_of(path)
    assert "SYNTHETIC FIXTURE" in text and "12:30 UTC 13:30 Casablanca" in text and NA in text and "Source Pending" in text


def test_snapshot_mode_layout_and_provenance(tmp_path):
    assert main(["--mode", "snapshot", "--data", str(SNAPSHOT), "--out", str(tmp_path)]) == 0
    path = tmp_path / "ophanim_trades_macro_2026-12-22.pdf"
    assert problems(path) == []
    text = text_of(path)
    assert "-6K" in text and "revised from +165K" in text and "BLS 22 Dec 21:38Z" in text


def test_report_with_no_data_at_all_still_renders(tmp_path):
    path = tmp_path / "empty.pdf"
    render(build_report(load_settings(env={}), FakeTransport({}), AS_OF, None, "LIVE RUN"), path)
    assert problems(path) == [] and "Unavailable" in text_of(path)


def test_full_quotes_and_long_text_do_not_overflow(tmp_path):
    quote = [{"price": 28123.45, "dayLow": 27000.5, "dayHigh": 28200.5, "priceAvg50": 27500.25, "priceAvg200": 26000, "yearLow": 21000, "yearHigh": 31225}]
    transport = FakeTransport({"/quote": (200, quote), "economic-calendar": (200, [])})
    report = build_report(load_settings(env={"FMP_API_KEY": "k"}), transport, AS_OF, None, "LIVE RUN")
    level = PressLevel("NDX", "A fairly long press label that has to wrap", "28,830.55", "A Rather Long Publication Name", "https://x", AS_OF)
    report.playbooks["NDX"].press = [level] * 4
    report.bundle.schema_issues = ["Vendor: a long description of an unexpected response shape that needs more than one line to print in full"] * 12
    path = tmp_path / "full.pdf"
    render(report, path)
    assert problems(path) == [] and "28,123" in text_of(path)


def test_synthetic_data_cannot_pass_as_a_snapshot(tmp_path):
    with pytest.raises(SystemExit):
        main(["--mode", "snapshot", "--data", str(FIXTURE), "--out", str(tmp_path)])
    copy = tmp_path / "copy"
    shutil.copytree(SNAPSHOT, copy)
    with pytest.raises(SystemExit):
        main(["--mode", "fixture", "--data", str(copy), "--out", str(tmp_path)])


def test_committed_fixture_matches_its_generator(tmp_path, monkeypatch):
    from scripts import make_fixture
    monkeypatch.setattr(make_fixture, "OUT", tmp_path)
    make_fixture.main()
    for path in FIXTURE.iterdir():
        assert (tmp_path / path.name).read_text() == path.read_text(), path.name


def test_layout_check_catches_bad_pages(tmp_path):
    path = tmp_path / "bad.pdf"
    c = Canvas(str(path), pagesize=(842, 595))
    c.drawString(100, 300, "First")
    c.drawString(105, 302, "Second")
    c.drawString(830, 200, "Outside")
    c.save()
    found = " ".join(problems(path))
    assert "overlaps" in found and "leaves the page" in found and "section missing" in found


def test_every_ledger_value_has_a_link_and_time():
    data = json.loads((SNAPSHOT.parent.parent / "data" / "curated" / "releases.json").read_text())
    for section in ("records", "estimates", "reactions", "speakers", "press_levels", "market_notes", "market_implied"):
        for row in data[section]:
            assert row["url"].startswith("https://") and row["retrieved_at"].endswith("Z") and row["source"]
