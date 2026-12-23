"""Lay out the briefing. Every number is drawn with its source tag and retrieval time."""
from __future__ import annotations

import datetime as dt
import itertools
import re
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.colors import HexColor

from ..forecast.bias import FLAT, Playbook
from ..forecast.factors import surprise_units
from ..forecast.scenarios import INSTRUMENTS, VOL, Tree
from ..models import NA, DataPoint, MacroEvent
from ..normalize import format_value
from ..reconcile import Move, session_moves
from ..roles import pick
from ..timeutil import CASABLANCA, NEW_YORK, UTC, tzdata_version
from .draw import (
    AMBER,
    BOLD,
    GREEN,
    GREY,
    LINE,
    MARGIN,
    MONO,
    MONO_B,
    MUTED,
    PAGE_H,
    PAGE_W,
    PANEL,
    RAISED,
    RED,
    SANS,
    SEMI,
    TAG,
    TEXT,
    TINT,
    VIOLET,
    WIDTH,
    Doc,
    Table,
    para,
    register_fonts,
    span,
)

COOL = "#6CB6E8"
FEED_HOME = {"FJ RSS": "https://www.financialjuice.com/feed.ashx?xy=rss", "ECB RSS": "https://www.ecb.europa.eu/rss/press.html",
             "Fed RSS": "https://www.federalreserve.gov/feeds/feeds.htm"}
SHORT = "Research briefing, not financial advice. Bias scores are model output, not predictions of profit."
DISCLAIMER = (
    "This briefing is macro research for information and education. It is not financial, investment, legal or tax advice, not a recommendation, and not an "
    "offer to buy or sell anything. FX, index and gold products are volatile and often leveraged; you can lose more than you deposit. Releases can be delayed, "
    "revised or misreported, and prices can gap through any level shown here. Bias labels come from a rules-based model with judgement-set weights that have not "
    "been fitted or back-tested. The data quality score measures how much of the report is sourced and fresh. It is not the probability that a view is right. "
    "Check every figure against its primary source before acting on it.")


def stamp(when: dt.datetime) -> str:
    return f"{when.astimezone(UTC):%d %b %H:%M}Z"


def money(points: float) -> str:
    return f"{points:+.0f}" if round(points) else "0"


class Tags:
    """Short source codes, plus the index printed on the audit page."""

    def __init__(self, table: dict[str, str]):
        self.table, self.used = table, {}                  # used: (source, url) -> (code, latest retrieval, type)

    def __call__(self, source: str, url: str = "", at: dt.datetime | None = None, kind: str = "") -> str:
        initials = re.sub(r"[^A-Z0-9]", "", source.title())
        code = self.table.get(source) or (source if len(source) <= 20 or len(initials) < 3 else initials[:6])
        old = self.used.get((source, url))
        if at and (old is None or at > old[1]):
            self.used[source, url] = (code, at, kind or (old[2] if old else ""))
        return code


class Renderer:
    def __init__(self, report, path: Path, total: int | None):
        self.r, self.total, self.tag = report, total, Tags(report.cfg["source_tags"])
        self.specs = report.cfg["events"]
        self.origin = {(r.key, r.source): r for r in report.bundle.records}
        self.d = Doc(path, self.header, self.footer, f"OPHANIM TRADES macro briefing {report.as_of:%Y-%m-%d}")

    # ------------------------------------------------------------------ page furniture
    def header(self, d: Doc):
        d.rect(0, PAGE_H - 42, PAGE_W, 42, PANEL)
        d.rect(0, PAGE_H - 43.2, PAGE_W, 1.2, AMBER)
        x = MARGIN + d.text(MARGIN, PAGE_H - 27, "OPHANIM TRADES", 15, AMBER, BOLD) + 18
        for key, name in INSTRUMENTS.items():
            bias = self.r.biases[key]
            d.rect(x, PAGE_H - 31, 116, 19, TINT[TAG[bias.label]], None, 3)
            d.mark(x + 7, PAGE_H - 24.4, bias.label, 5.6)
            d.text(x + 18, PAGE_H - 25, name, 8.6, TEXT, SEMI)
            d.text(x + 110, PAGE_H - 25, bias.label, 8, TAG[bias.label], SEMI, "r")
            x += 122
        right, g = PAGE_W - MARGIN, self.r.generated
        d.text(right, PAGE_H - 15, self.r.run_id, 7, TEXT, MONO, "r")
        d.text(right, PAGE_H - 25, f"{g.astimezone(CASABLANCA):%d %b %Y %H:%M} Casablanca", 7, MUTED, MONO, "r")
        d.text(right, PAGE_H - 35, f"{g.astimezone(UTC):%d %b %Y %H:%M} UTC", 7, MUTED, MONO, "r")

    def footer(self, d: Doc):
        d.line(MARGIN, 25, PAGE_W - MARGIN, 25)
        d.text(MARGIN, 14, SHORT, 7, MUTED)
        d.text(PAGE_W - MARGIN, 14, f"{d.page}" + (f" / {self.total}" if self.total else ""), 7.4, TEXT, MONO, "r")
        color = {"live": GREEN, "captured": AMBER}.get(self.r.kind, RED)
        d.text(PAGE_W - MARGIN - 40, 14, self.r.label, 7, color, SEMI, "r")

    # ------------------------------------------------------------------ cell helpers
    def value(self, point: DataPoint | None, spec: dict, was: DataPoint | None = None):
        if point is None:
            return para(NA, 7.4, MUTED, MONO)
        text = span(format_value(point.value, spec), TEXT, MONO_B, 9.2)
        if was:
            text += span(f"  revised from {format_value(was.value, spec)}", AMBER, SANS, 7.4)
        code = self.tag(point.source, point.url, point.retrieved_at, point.source_class)
        text += "<br/>" + span(f"{code} {stamp(point.retrieved_at)}", MUTED, MONO, 6.4)
        return para(text, 8, raw=True)

    def cite(self, source: str, url: str, at: dt.datetime, kind: str = "press") -> str:
        return span(f" [{self.tag(source, url, at, kind)} {stamp(at)}]", MUTED, MONO, 6.4)

    @staticmethod
    def when(event_time: dt.datetime) -> str:
        utc, cas, ny = (event_time.astimezone(z) for z in (UTC, CASABLANCA, NEW_YORK))
        return f"{utc:%a %d %b %Y}   {utc:%H:%M} UTC   {cas:%H:%M} Casablanca   {ny:%H:%M} New York"

    def groups(self, items, key):
        for when, chunk in itertools.groupby(items, key=key):
            chunk = list(chunk)
            events = [c.event if isinstance(c, Tree) else c for c in chunk]
            names = list(dict.fromkeys(self.specs[e.key]["group"] for e in events))
            yield when, chunk, " + ".join(names), max(self.specs[e.key]["weight"] for e in events)

    @staticmethod
    def impact(weight: int) -> tuple[str, str]:
        return ("High impact", RED) if weight >= 80 else ("Medium impact", AMBER) if weight >= 55 else ("Lower impact", GREY)

    def group_head(self, when, title, weight, vol=False):
        def draw(d, x, top, w):
            d.text(x, top - 9, self.when(when), 7.8, AMBER, MONO)
            d.text(x + 372, top - 9, title, 9, TEXT, SEMI, max_w=w - 372 - 170)
            label, color = self.impact(weight)
            left = x + w - 66
            d.tag(left, top - 12, label, color, w=66)
            if vol:
                d.tag(left - 84, top - 12, VOL, VIOLET, w=79)
        return 13, draw

    # ------------------------------------------------------------------ sections
    def cover(self):
        r, d = self.r, self.d
        window = r.cfg["window"]
        start, end = (r.as_of.date() + dt.timedelta(days=n) for n in (-window["lookback_days"], window["lookahead_days"]))
        d.y -= 24
        d.text(MARGIN, d.y, "OPHANIM TRADES", 27, TEXT, BOLD)
        d.text(MARGIN, d.y - 18, f"Macro catalyst briefing. Forecast window {start:%d %b %Y} to {end:%d %b %Y}.", 11, TEXT)
        g = r.generated
        d.text(MARGIN, d.y - 32, f"Generated {g.astimezone(CASABLANCA):%d %b %Y %H:%M} Africa/Casablanca, {g.astimezone(UTC):%d %b %Y %H:%M} UTC. "
               f"Data as of {r.as_of:%d %b %Y %H:%M} UTC.", 8.4, MUTED)
        box = PAGE_W - MARGIN - 214
        d.panel(box, d.y + 20, 214, 56)
        d.text(box + 12, d.y - 14, f"{r.quality.score}", 30, AMBER, MONO_B)
        d.text(box + 54, d.y - 14, "/100", 10, MUTED, MONO)
        d.text(box + 88, d.y + 4, "Data quality", 9.4, TEXT, SEMI)
        d.block(para("Source coverage and freshness. Not certainty about any view.", 7.4, MUTED), box + 88, d.y, 120)
        d.y -= 44
        if r.kind == "synthetic":
            d.rect(MARGIN, d.y - 18, WIDTH, 18, TINT[RED], RED, 2)
            d.text(PAGE_W / 2, d.y - 12.4, "SYNTHETIC FIXTURE. Every number in this file is invented for testing. Do not use it as market data.", 9, RED, SEMI, "c")
            d.y -= 22

    def headline(self) -> str:
        b = self.r.biases
        text = ", ".join(f"{name} {b[key].label.lower()}" for key, name in INSTRUMENTS.items())
        if all(x.score is None for x in b.values()):
            return "No direction published: the market inputs could not be sourced."
        ahead = [e for e in self.r.upcoming if self.specs[e.key]["weight"] >= self.r.cfg["bias"]["event_min_weight"]]
        if ahead:
            e = ahead[0]
            text += f" into {self.specs[e.key]['name']} on {e.time:%d %b} at {e.time:%H:%M} UTC"
        return text + "."

    def executive(self):
        r, d = self.r, self.d
        d.section("1", "Macro regime and cross-asset bias", "Score runs from -100 (bearish) to +100 (bullish). Labels need 20 points or more.")
        d.y -= d.block(para(self.headline(), 11.5, TEXT, SEMI), MARGIN, d.y, WIDTH) + 7
        gap, h = 8, 92 if any(b.vol_event for b in r.biases.values()) else 74
        w = (WIDTH - 3 * gap) / 4
        for i, (_key, bias) in enumerate(r.biases.items()):
            x, top, color = MARGIN + i * (w + gap), d.y, TAG[bias.label]
            d.panel(x, top, w, h)
            d.text(x + 10, top - 18, bias.name, 12, TEXT, BOLD)
            d.tag(x + w - 74, top - 21, bias.label, color, 8, h=14, w=64)
            d.text(x + 10, top - 45, "n/a" if bias.score is None else f"{bias.score:+d}", 22, color, MONO_B)
            left, width, y = x + 72, w - 84, top - 38
            d.rect(left, y, width, 5, RAISED)
            if bias.score:
                span_w = width / 2 * min(abs(bias.score), 100) / 100
                d.rect(left + width / 2 - (span_w if bias.score < 0 else 0), y, span_w, 5, color)
            d.line(left + width / 2, y - 2.5, left + width / 2, y + 7.5, MUTED)
            d.text(x + 10, top - 64, f"Input coverage {bias.coverage}/100", 7.6, MUTED)
            if bias.vol_event:
                d.mark(x + 10, top - 81.2, VOL, 6)
                d.text(x + 20, top - 80.6, f"{VOL}: {bias.vol_event} within {r.cfg['bias']['event_window_hours']}h", 7.6, VIOLET, SEMI, max_w=w - 28)
        d.y -= h + 10
        self.matrix()

    def matrix(self):
        r = self.r
        t = Table(self.d, [150, 196, 128, 80, 80, 80, 80], ["Driver", "Reading", "Source and date"] + [f"{n} pts" for n in INSTRUMENTS.values()], right=4)
        t.head()
        for key, factor in r.factors.items():
            cells = [para(factor.label, 8.2, TEXT, SEMI), para(factor.detail if factor.value is not None else NA, 7.8, TEXT if factor.value is not None else MUTED),
                     para(f"{factor.source} {factor.as_of:%d %b}" if factor.as_of else factor.source, 6.8, MUTED, MONO)]
            for bias in r.biases.values():
                points = next((c.points for c in bias.contributions if c.factor.key == key), None)
                color = MUTED if points is None or not round(points) else GREEN if points > 0 else RED
                cells.append(para("not used" if points is None and factor.value is not None else NA if points is None else money(points),
                                  7 if points is None else 9, color, SANS if points is None else MONO_B, align=2))
            t.row(cells)
        total = [para("Bias score", 8.6, TEXT, BOLD), para("Sum of the drivers above, rounded", 7.8, MUTED), para("")]
        for bias in r.biases.values():
            total.append(para("n/a" if bias.score is None else f"{bias.score:+d}", 10, TAG[bias.label], MONO_B, align=2))
        t.row(total, band=RAISED)
        self.d.y -= 8
        self.quality()

    def _arrows(self, sign_by_key):
        def draw(d, x, top, w):
            for i, (key, name) in enumerate(INSTRUMENTS.items()):
                kind = sign_by_key.get(key, FLAT)
                left = x + (i % 2) * w / 2
                y = top - 9 - 12 * (i // 2)
                d.mark(left, y, kind, 5.4)
                d.text(left + 9, y + .2, name, 7.6, TEXT, SEMI)
        return 24, draw

    def _pull(self, *keys):
        """Direction each instrument is being pulled by a set of factors, from the bias weights."""
        out = {}
        for ins, bias in self.r.biases.items():
            points = sum(c.points for c in bias.contributions if c.factor.key in keys)
            out[ins] = "Bullish" if points >= 1 else "Bearish" if points <= -1 else FLAT
        return out

    def channels(self):
        r, d, s = self.r, self.d, self.r.bundle.series
        d.section("1b", "Second-order channels", "Marks show which way each channel pulls the model score. A dash means little or no pull.", 200)

        def last(sid, fmt="{:.2f}%"):
            data = s.get(sid)
            if not data:
                return NA
            self.tag(data.source, data.url, data.retrieved_at, "official data")
            return fmt.format(data.last[1]) + f" ({data.last[0]:%d %b})"

        def tagged(*sids):
            got = [s[i] for i in sids if i in s]
            return para("<br/>".join(span(f"{x.source} {stamp(x.retrieved_at)}", MUTED, MONO, 6.4) for x in got) or span(NA, MUTED), 7, raw=True)

        ecb = next((e for e in reversed(r.prior) if e.key == "EZ_ECB_DFR" and e.actual), None)
        rates = f"Fed upper bound {last('DFEDTARU')}. ECB deposit rate {last('ECBDFR')}"
        if ecb and "ECBDFR" in s and ecb.actual.value != s["ECBDFR"].last[1]:
            rates += f"; the {ecb.time:%d %b} decision takes it to {ecb.actual.value:.2f}% but the series does not show that yet"
        rates += f". 2Y Treasury {last('DGS2')}, {r.factors['y2'].detail}."
        implied = [(self.specs[e.key]["name"], e.market_implied) for e in r.upcoming if e.market_implied]
        rate_text = span(rates) + "".join(" " + span(m.text) + self.cite(m.source, m.url, m.retrieved_at) for _, m in implied)
        if not implied:
            rate_text += " " + span(f"Market-implied path: {NA}.")
        real = f"10Y TIPS yield {last('DFII10')}, {r.factors['real'].detail}. 10Y nominal {last('DGS10')}."
        value = r.factors["real"].value
        if value is not None and abs(value) >= .1:
            real += (" Higher real yields support the dollar and raise the cost of holding gold and long-duration tech." if value > 0 else
                     " Lower real yields weaken the dollar's carry and ease pressure on gold and long-duration tech.")
        vix, ndx = pick(s, "vix")[0].id, pick(s, "ndx")[0].id
        risk = f"VIX {last(vix, '{:.2f}')}. High-yield spread {last('BAMLH0A0HYM2')}. Nasdaq 100 {last(ndx, '{:,.0f}')}, {r.factors['ndx'].detail}."
        risk_text = span(risk) + "".join(" " + span(n.text) + self.cite(n.source, n.url, n.retrieved_at) for _, n in r.bundle.market_notes)

        t = Table(d, [120, 452, 112, 110], ["Channel", "What it shows now", "Current pull", "Source and retrieval"])
        t.head()
        rows = [("Real yields", para(span(real), 8.2, raw=True), self._pull("real"), ("DFII10", "DGS10")),
                ("Fed and ECB rate expectations", para(rate_text, 8.2, raw=True), self._pull("y2", "skew"), ("DFEDTARU", "ECBDFR", "DGS2")),
                ("Liquidity and risk sentiment", para(risk_text, 8.2, raw=True), self._pull("risk"), (vix, "BAMLH0A0HYM2", ndx))]
        for name, body, pull, sids in rows:
            t.row([para(name, 8.6, TEXT, SEMI), body, self._arrows(pull), tagged(*sids)])
        d.y -= 10

    def correlations(self):
        r, d = self.r, self.d
        reg = r.regimes
        gold = {"inverse": "Scenario trees keep the usual inverse mapping for XAU/USD.",
                "usd_only": "Scenario trees keep the inverse mapping for XAU/USD through the dollar. Treat the yield leg as unconfirmed.",
                "yield_only": "Scenario trees keep the inverse mapping for XAU/USD through yields. Treat the dollar leg as unconfirmed.",
                "decoupled": "Scenario trees mark XAU/USD as Volatility-Event instead of assuming a direction."}.get(reg.gold, "")
        tech = {"good_is_good": "Strong growth and jobs data is mapped as bullish for NAS100; hot inflation is still bearish.",
                "good_is_bad": "Strong growth and jobs data is mapped as bearish for NAS100.",
                "mixed": "Growth and jobs data is marked Volatility-Event for NAS100."}.get(reg.equity, "")
        text = para(span("DXY and gold. ", AMBER, SEMI) + span(f"{reg.gold_text} {gold}") + "<br/><br/>" +
                    span("Rates and tech. ", AMBER, SEMI) + span(f"{reg.equity_text} {tech}"), 8, raw=True)
        d.need(150)
        d.panel(MARGIN, d.y, 482, 126, f"Correlation regime: daily changes, last {reg.obs} shared observations")
        x0, y = MARGIN + 150, d.y - 30
        for j, col in enumerate(reg.columns):
            d.text(x0 + j * 65 + 30, y, col, 7.4, MUTED, SEMI, "c")
        for i, (label, row) in enumerate(reg.matrix):
            y -= 17
            d.text(MARGIN + 9, y + 1, label, 8, TEXT, SEMI)
            for j, v in enumerate(row):
                strong = v is not None and abs(v) >= .2
                color = MUTED if not strong else GREEN if v > 0 else RED
                d.rect(x0 + j * 65 + 2, y - 4, 57, 14, TINT[color] if strong else RAISED, None, 1.5)
                d.text(x0 + j * 65 + 30, y, "same" if (i, j) in ((0, 0), (2, 4)) else "n/a" if v is None else f"{v:+.2f}",
                       7.8, color, MONO, "c")
        note = f" Stand-ins: {' and '.join(reg.proxies)}." if reg.proxies else ""
        d.text(MARGIN + 9, y - 16, "Tinted cells have a correlation of 0.20 or more." + note, 7, MUTED)
        x = MARGIN + 490
        d.panel(x, d.y, WIDTH - 490, 126, "What the regime means")
        d.block(text, x + 9, d.y - 22, WIDTH - 508)
        d.y -= 134

    def quality(self):
        d, parts = self.d, self.r.quality.parts
        rows = (len(parts) + 1) // 2
        h = 24 + 14 * rows
        d.need(h)
        d.panel(MARGIN, d.y, WIDTH, h, "Data quality score: how much of this report is sourced, fresh and cross-checked")
        for i, (label, pct, weight, detail) in enumerate(parts):
            x, y = MARGIN + 9 + (i // rows) * 396, d.y - 29 - 14 * (i % rows)
            d.text(x, y, label, 8, TEXT, SEMI)
            d.rect(x + 100, y - .5, 90, 6, RAISED)
            if pct:
                d.rect(x + 100, y - .5, 90 * pct / 100, 6, GREEN if pct >= 70 else AMBER if pct >= 40 else RED)
            d.text(x + 222, y, f"{pct}%", 8, TEXT, MONO, "r")
            d.text(x + 232, y, f"weight {weight}", 7.4, MUTED)
            d.text(x + 274, y, detail, 7.4, MUTED, max_w=112)
        d.y -= h + 8

    def scorecard(self):
        r, d = self.r, self.d
        d.new_page()
        d.section("2", "Prior releases scorecard", "Tags beside each value: source and retrieval time (Z = UTC). Full names are in section 5.")
        if not r.prior:
            d.y -= d.block(para(f"No prior releases in the window were returned by any source: {NA}.", 9, MUTED), MARGIN, d.y - 4, WIDTH)
            return
        t = Table(d, [226, 130, 130, 176, 132], ["Release", "Actual", "Forecast (consensus)", "Previous", "Surprise"])
        t.head()
        for when, events, title, weight in self.groups(r.prior, lambda e: e.time):
            rows = []
            for e in events:
                spec = self.specs[e.key]
                for source in e.verified_by:
                    if rec := self.origin.get((e.key, source)):
                        self.tag(source, rec.url, rec.retrieved_at, rec.source_class)
                name = span(spec["name"], TEXT, SEMI, 8.8) + span(f"  {e.period}", MUTED, None, 7.6)
                checked = ", ".join(s if s.startswith("FRED:") else self.tag(s) for s in e.verified_by)
                name += "<br/>" + span(f"Actual matches {checked}" if checked else "Single source" if e.actual else "No sourced actual", MUTED, None, 7)
                rows.append([para(name, 8, raw=True), self.value(e.actual, spec), self.value(e.forecast, spec),
                             self.value(e.previous, spec, e.previous_first), self.surprise(e, spec)])
            t.group(self.group_head(when, title, weight), rows, self.reaction(events))
        d.y -= 5
        d.y -= d.block(para("Surprise is actual minus consensus. One unit is a typical miss for that release (desk setting in config). Hotter means more hawkish or "
                            "stronger, so a lower jobless rate counts as hotter. Session moves are close to close, or noon to noon for the Fed FX series, "
                            "which are left out for releases after noon New York. They cover everything that happened that day, "
                            "not just the release.", 7.4, MUTED), MARGIN, d.y, WIDTH)

    def surprise(self, e: MacroEvent, spec):
        units = surprise_units(e, spec)
        if units is None:
            return para(NA, 7.4, MUTED, MONO)
        decimals = spec.get("decimals", 1)
        gap = round(e.actual.value - e.forecast.value, decimals) + 0.0
        if not gap:
            return para("In line", 8.6, TEXT, SEMI)
        unit = {"%": " pp"}.get(spec["unit"], spec["unit"])
        word, color = ("Hotter", AMBER) if units > 0 else ("Cooler", COOL)
        return para(span(f"{gap:+.{decimals}f}{unit}", TEXT, MONO_B, 9.2) + span(f"  {word}", color, SEMI, 8.4) + "<br/>" +
                    span(f"{abs(units):.1f} units", MUTED, None, 7), 8, raw=True)

    @staticmethod
    def move(m: Move) -> str:
        value = round(m.value, 0 if m.unit == "bp" else 2) + 0.0
        text = (f"{value:+.0f}bp" if m.unit == "bp" else f"{value:+.2f}%") if value else "0bp" if m.unit == "bp" else "0.00%"
        return span(text, GREEN if value > 0 else RED if value < 0 else MUTED, MONO, 7.4)

    def reaction(self, events):
        r, lead = self.r, events[0]
        moves = session_moves(lead, r.bundle.series)
        known = [m for m in moves if m.value is not None]
        text = span("Market reaction. ", AMBER, SEMI)
        if known:
            at = max(s.retrieved_at for s in r.bundle.series.values())
            still_open = r.as_of.astimezone(NEW_YORK) < lead.time.astimezone(NEW_YORK).replace(hour=17, minute=0)
            text += span("Session so far: " if still_open else "Session: ", MUTED)
            text += "  ".join(span(m.label + " ", TEXT) + self.move(m) for m in known)
            origin = "+".join(sorted({m.source for m in known}))
            missing = [m.label for m in moves if m.value is None]
            text += span(f"  ({', '.join(missing)} {NA})" if missing else "", MUTED, None, 7) + span(f" [{origin} {stamp(at)}]. ", MUTED, MONO, 6.4)
        else:
            text += span(f"Session moves {NA}. ", MUTED)
        for item in (e.reaction for e in events if e.reaction):
            text += span(item.text) + self.cite(item.source, item.url, item.retrieved_at) + " "
        for note in dict.fromkeys(n for e in events for n in e.notes):
            text += "<br/>" + span("Note. ", AMBER, SEMI) + span(note, MUTED)
        return para(text, 7.8, raw=True)

    def calendar(self):
        r, d = self.r, self.d
        d.section("3", "Upcoming catalysts and scenario trees", "Hotter means more hawkish or stronger. Consensus is never taken from a model forecast.", 200)
        x = MARGIN
        for kind, label in (("Bullish", "Bullish"), ("Bearish", "Bearish"), ("Neutral", "Neutral"), (VOL, VOL)):
            d.mark(x, d.y - 8, kind, 5.6)
            x += 10 + d.text(x + 9, d.y - 7.8, label, 8, TAG[kind], SEMI) + 14
        d.y -= 15
        if not r.trees:
            d.y -= d.block(para(f"No upcoming releases were returned by any source: {NA}.", 9, MUTED), MARGIN, d.y - 4, WIDTH)
            return
        t = Table(d, [164, 104, 118, 136, 136, 136], ["Release", "Consensus", "Previous", "If hotter", "If in line", "If cooler"])
        t.head()
        for when, trees, title, weight in self.groups(r.trees, lambda tree: tree.event.time):
            rows = []
            for tree in trees:
                e, spec = tree.event, self.specs[tree.event.key]
                name = span(tree.name, TEXT, SEMI, 8.6) + span(f"  {e.period}", MUTED, None, 7.4)
                if tree.lean_detail:
                    lean = tree.lean.lower()
                    name += "<br/>" + span(f"Estimates: {lean}", COOL if "cooler" in lean else AMBER if "hotter" in lean else MUTED, None, 7.2)
                    name += "<br/>" + span(tree.lean_detail, MUTED, None, 6.8)
                consensus = self.value(e.forecast, spec) if spec.get("numeric", True) else para("No number: text release", 7.4, MUTED)
                previous = self.value(e.previous, spec, e.previous_first) if spec.get("numeric", True) else para("")
                rows.append([para(name, 8, raw=True), consensus, previous] + [self.branch(b) for b in tree.branches])
            channel = list(dict.fromkeys(tree.channel for tree in trees))
            notes = list(dict.fromkeys(n for tree in trees for n in tree.event.notes))
            text = span("Channel. ", AMBER, SEMI) + span(" ".join(channel[:2]), MUTED)
            for item in (tree.event.market_implied for tree in trees if tree.event.market_implied):
                text += " " + span(item.text) + self.cite(item.source, item.url, item.retrieved_at)
            for note in notes:
                text += " " + span(note, MUTED)
            t.group(self.group_head(when, title, weight, weight >= r.cfg["bias"]["event_min_weight"]), rows, para(text, 7.4, raw=True))
        d.y -= 6

    def branch(self, b):
        color = {"Hotter": AMBER, "Cooler": COOL}.get(b.label, TEXT)
        p = para(b.trigger, 7.6, color, SEMI)
        h = p.wrap(126, 1000)[1]

        def draw(d, x, top, w):
            d.block(p, x, top + .5, w)
            for i, (key, short) in enumerate((("DXY", "DXY"), ("EURUSD", "EUR/USD"), ("NDX", "NAS100"), ("XAU", "XAU/USD"))):
                left, y = x + (i % 2) * 62, top - h - 8 - 10 * (i // 2)
                d.mark(left, y, b.effects[key], 5)
                d.text(left + 8, y + .1, short, 7, TEXT)
        return h + 19, draw

    def speakers(self):
        r, d = self.r, self.d
        d.section("3b", "Central bank speaker risk", "Kept apart from scheduled data: no consensus exists, and remarks can move rates at any time.", 110)
        rows = sorted(r.bundle.speakers, key=lambda s: s.time)
        ahead, past = [s for s in rows if s.time > r.as_of], [s for s in rows if s.time <= r.as_of][-8:][::-1]
        t = Table(d, [126, 44, 128, 356, 58, 82], ["Time (UTC)", "Bank", "Speaker", "What was said or is scheduled", "Tone", "Source"])
        t.head()
        for title, items in (("Ahead", ahead), ("Recent", past)):
            t.full(para(title if items else f"{title}: none returned by any source", 8, AMBER, SEMI), keep=22)
            for s in items:
                tone = {"Hawkish": AMBER, "Dovish": COOL}.get(s.stance, MUTED)
                midnight = s.time.hour == s.time.minute == 0
                t.row([para(f"{s.time:%a %d %b}" + ("" if midnight else f" {s.time:%H:%M}"), 7.6, TEXT, MONO), para(s.bank, 8), para(s.speaker, 8, TEXT, SEMI),
                       para(s.text, 8), para(s.stance, 7.8, tone), para(f"{self.tag(s.source, s.url, s.retrieved_at)} {stamp(s.retrieved_at)}", 6.4, MUTED, MONO)])
        d.y -= 8

    def readings(self):
        r, d = self.r, self.d
        if not r.bundle.readings:
            return
        d.section("1d", "Positioning, volatility and rate spreads", "Context from London Strategic Edge. Not part of the bias score.", 100)
        t = Table(d, [156, 72, 106, 232, 74, 154], ["Measure", "Latest", "Change", "What it means", "Date", "Source"])
        t.head()
        for group, items in itertools.groupby(r.bundle.readings, key=lambda x: x.group):
            t.full(para(group, 8, AMBER, SEMI), keep=22)
            for x in items:
                self.tag(x.source, x.url, x.retrieved_at, "vendor")
                t.row([para(x.label, 8, TEXT, SEMI), para(x.value, 8.4, TEXT, MONO_B), para(x.change or NA, 7.6, TEXT if x.change else MUTED),
                       para(x.meaning, 7.8), para(f"{x.as_of:%d %b %Y}", 7, MUTED, MONO), para(f"{x.source} {stamp(x.retrieved_at)}", 6.2, MUTED, MONO)])
        d.y -= 8

    def headlines(self):
        r, d = self.r, self.d
        items = sorted(r.bundle.headlines, key=lambda h: h.time, reverse=True)[:8]
        if not items:
            return
        d.section("1c", "Wire headlines", "Public feeds, newest first. Shown as published, not scored.", 80)
        t = Table(d, [96, 606, 92], ["Time (UTC)", "Headline", "Source"])
        t.head()
        for h in items:
            t.row([para(f"{h.time:%d %b %H:%M}", 7.4, MUTED, MONO), para(h.title, 8),
                   para(f"{self.tag(h.source, FEED_HOME.get(h.source, h.url), h.retrieved_at, 'feed')} {stamp(h.retrieved_at)}", 6.4, MUTED, MONO)])

    def playbooks(self):
        d = self.d
        for i, book in enumerate(self.r.playbooks.values()):
            if i % 2 == 0:
                d.new_page()
                d.section("4", "Instrument playbooks" + (" (continued)" if i else ""),
                          "Levels come from a data feed or stay Source Pending. Press levels are reference only.")
                d.y -= 2
            self.playbook(book)

    def playbook(self, b: Playbook):
        d, h, bias = self.d, 224, b.bias
        color, top = TAG[bias.label], d.y
        d.panel(MARGIN, top, WIDTH, h)
        d.rect(MARGIN, top - h, 3, h, color)
        x = MARGIN + 14
        tw = d.text(x, top - 21, bias.name, 15, TEXT, BOLD)
        tw += 10 + d.tag(x + tw + 10, top - 24, bias.label, color, 8.4, h=15)
        if bias.vol_event:
            d.tag(x + tw + 6, top - 24, VOL, VIOLET, 8.4, h=15)
        used = d.block(para(b.thesis, 8.4), x, top - 32, 268)
        self.chart(b, x, top - 38 - used, 268, h - 38 - used - 12)

        x = MARGIN + 300
        d.line(x - 9, top - 10, x - 9, top - h + 10)
        y = top - 18
        d.text(x, y, "Key levels", 8.8, AMBER, SEMI)
        for level in b.levels[:7]:
            y -= 13
            d.text(x, y, level.label, 7.8, TEXT)
            if level.pending:
                d.text(x + 212, y, level.value, 7.8, AMBER, SEMI, "r")
            else:
                d.text(x + 212, y, level.value, 8.2, TEXT, MONO_B, "r")
                d.text(x + 146, y, level.source.removeprefix("FRED:").removeprefix("LSE:"), 6.2, MUTED, MONO, "r")
        y -= 17
        d.text(x, y, "Press-reported levels (reference, not a feed)", 8.8, AMBER, SEMI)
        if not b.press:
            d.text(x, y - 13, "None in the last three days", 7.8, MUTED)
        for p in b.press:
            y -= 13
            left = para(span(p.label) + self.cite(p.source, p.url, p.retrieved_at), 7.4, raw=True)
            y2 = d.block(left, x, y + 7.4, 166)
            d.text(x + 212, y, p.value, 7.8, TEXT, MONO, "r")
            y -= max(0, y2 - 11)

        x = MARGIN + 532
        w = PAGE_W - MARGIN - x - 10
        d.line(x - 10, top - 10, x - 10, top - h + 10)
        y = top - 18
        d.text(x, y, "What would change the view" if bias.label == FLAT else "Invalidation triggers", 8.8, AMBER, SEMI)
        y -= 6
        for line in b.invalidation:
            d.rect(x, y - 7, 3, 3, AMBER)
            y -= d.block(para(line, 8), x + 8, y, w - 8) + 3
        y -= 12
        d.text(x, y, "Next catalysts for this instrument", 8.8, AMBER, SEMI)
        for tree in b.catalysts:
            y -= 13
            d.text(x, y, f"{tree.event.time:%d %b %H:%M}Z", 7, MUTED, MONO)
            d.text(x + 60, y, tree.name, 7.8, TEXT, max_w=w - 118)
            for j, branch in enumerate((tree.branches[0], tree.branches[2])):
                left = x + w - 50 + j * 27
                d.text(left, y, "hot" if j == 0 else "cool", 6.4, MUTED)
                d.mark(left + (11 if j == 0 else 14), y - .4, branch.effects[bias.instrument], 5)
        if y < top - h + 4:
            raise ValueError(f"playbook {bias.name} overflows its panel")
        d.y -= h + 10

    def chart(self, b, x, top, w, h):
        d, s = self.d, b.history
        if s is None or len(s.points) < 10:
            d.text(x, top - 14, f"Chart: {NA}", 8, MUTED)
            return
        self.tag(s.source, s.url, s.retrieved_at, "official data")
        points = s.points[-60:]
        values = [v for _, v in points]
        low, high = min(values), max(values)
        fmt = b.fmt
        d.text(x, top - 9, f"{b.history_label}, last {len(points)} observations", 7.4, MUTED)
        d.text(x + w, top - 9, f"{s.source} {stamp(s.retrieved_at)}", 6.2, MUTED, MONO, "r")
        base, height, width = top - h + 11, h - 30, w - 40
        for v in (low, high):
            y = base + (v - low) / ((high - low) or 1) * height
            d.line(x, y, x + width, y, LINE, .5)
            d.text(x + w, y - 2.4, fmt.format(v), 6.8, MUTED, MONO, "r")
        path = d.c.beginPath()
        for i, v in enumerate(values):
            px, py = x + width * i / (len(values) - 1), base + (v - low) / ((high - low) or 1) * height
            path.moveTo(px, py) if i == 0 else path.lineTo(px, py)
        d.c.setStrokeColor(HexColor(AMBER))
        d.c.setLineWidth(1.2)
        d.c.drawPath(path)
        d.c.setFillColor(HexColor(AMBER))
        d.c.circle(px, py, 2, fill=1, stroke=0)
        d.text(x, base - 10, f"{points[0][0]:%d %b}", 6.8, MUTED, MONO)
        d.text(x + width, base - 10, f"{points[-1][0]:%d %b}", 6.8, MUTED, MONO, "r")

    def audit(self):
        r, d = self.r, self.d
        d.new_page()
        d.section("5", "Source audit and API health", f"tzdata {tzdata_version()}. Every connector runs independently; one failing does not stop the rest.")
        t = Table(d, [130, 74, 412, 58, 120], ["Connector", "Status", "Detail", "Items", "Last retrieval"])
        t.head()
        colors = {"OK": GREEN, "PARTIAL": AMBER, "SKIPPED": GREY, "FAILED": RED}
        for h in r.bundle.health:
            word, color = h.status if h.status == "OK" else h.status.capitalize(), colors[h.status]
            t.row([para(h.connector, 8.2, TEXT, SEMI), (12, lambda d, x, top, w, word=word, color=color: d.tag(x, top - 10.5, word, color, w=52)),
                   para(h.detail, 8), para(str(h.records), 7.8, TEXT, MONO), para(stamp(h.retrieved_at) if h.retrieved_at else "none", 7.2, MUTED, MONO)])
        d.y -= 8
        unlocks = {"LSE_API_KEY": "live prices, sourced key levels, a consensus calendar, positioning and yields (free plan)",
                   "FINANCIALJUICE_API_KEY": "real-time wire calendar and news", "FRED_API_KEY": "the FRED JSON API (public CSV is used without it)",
                   "FINNHUB_API_KEY": "a vendor calendar cross-check (paid plan)", "FMP_API_KEY": "live quotes and sourced key levels",
                   "GEMINI_API_KEY": "AI macro desk brief (Gemini)", "GROQ_API_KEY": "AI macro desk brief (Groq fallback)",
                   "AI_API_KEY": "AI macro desk brief and Q&A"}
        missing = [f"{n}: would add {unlocks[n]}." for n in r.settings.missing_keys if n in unlocks]
        half = (WIDTH - 8) / 2
        left = [para(m, 8) for m in missing] or [para("None. All keys are set.", 8)]
        right = [para(m, 8) for m in r.bundle.schema_issues[:8]] or [para("None. Every response that arrived matched its expected shape.", 8)]
        if len(r.bundle.schema_issues) > 8:
            right.append(para(f"and {len(r.bundle.schema_issues) - 8} more; see the run log.", 8, MUTED))
        height = max(sum(p.wrap(half - 18, 999)[1] + 2 for p in col) for col in (left, right)) + 26
        d.need(height)
        for x, title, col in ((MARGIN, "API keys not set", left), (MARGIN + half + 8, "Schema mismatches", right)):
            d.panel(x, d.y, half, height, title)
            y = d.y - 20
            for p in col:
                y -= d.block(p, x + 9, y, half - 18) + 2
        d.y -= height + 6

        d.section("5b", "Where sources disagreed", "The first value is used. Priority: official, wire, vendor, aggregator, press.", 60)
        t = Table(d, [200, 86, 190, 318], ["Event", "Field", "Used", "Also reported"])
        t.head()
        for c in r.conflicts:
            t.row([para(c.event, 8, TEXT, SEMI), para(c.field, 8, MUTED), para(f"{c.used} ({c.used_source})", 7.8, TEXT), para(c.others, 7.8, TEXT)])
        if not r.conflicts:
            t.full(para("No disagreements between sources.", 8, MUTED))
        d.y -= 6
        self.series_table()
        self.source_index()
        self.method()

    def series_table(self):
        r, d = self.r, self.d
        d.section("5c", "Market inputs", "Daily series. Dates show how old each value is.", 80)
        t = Table(d, [230, 120, 120, 150, 174], ["Series", "Last value", "Observation date", "Source", "Retrieved"])
        t.head()
        for sid, label in r.cfg["fred_series"]["market"].items():
            s = r.bundle.series.get(sid)
            value = f"{s.last[1]:,.2f}" if s and s.last[1] >= 10 else f"{s.last[1]:.4f}" if s and sid == "DEXUSEU" else f"{s.last[1]:.2f}" if s else NA
            if s:
                self.tag(s.source, s.url, s.retrieved_at, "official data")
            t.row([para(label, 8, TEXT, SEMI), para(value, 8, TEXT if s else MUTED, MONO), para(f"{s.last[0]:%d %b %Y}" if s else "none", 7.4, MUTED, MONO),
                   para(f"FRED:{sid}", 7, MUTED, MONO), para(f"{s.retrieved_at:%d %b %Y %H:%M} UTC" if s else "none", 7.4, MUTED, MONO)])
        for s in (s for sid, s in r.bundle.series.items() if sid.startswith("LSE_")):
            self.tag(s.source, s.url, s.retrieved_at, "vendor")
            v = s.last[1]
            t.row([para(s.source.removeprefix("LSE:"), 8, TEXT, SEMI), para(f"{v:,.2f}" if v >= 10 else f"{v:.4f}", 8, TEXT, MONO),
                   para(f"{s.last[0]:%d %b %Y}", 7.4, MUTED, MONO), para(s.source, 7, MUTED, MONO), para(f"{s.retrieved_at:%d %b %Y %H:%M} UTC", 7.4, MUTED, MONO)])
        d.y -= 6

    def source_index(self):
        d = self.d
        d.section("5d", "Source index", "Tags used in this report, with every page a figure was taken from.", 60)
        t = Table(d, [74, 160, 92, 362, 106], ["Tag", "Source", "Type", "Link", "Retrieved"])
        t.head()
        rows = [(code, name, kind, url, at) for (name, url), (code, at, kind) in self.tag.used.items() if not name.startswith(("FRED:", "LSE:"))]
        for code, name, kind, url, at in sorted(rows, key=lambda x: (x[0].lower(), x[1], x[3])):
            shown = url.removeprefix("https://").removeprefix("www.")
            shown = shown if len(shown) <= 92 else shown[:89] + "..."
            link = f'<link href="{escape(url)}">{span(shown, MUTED, None, 7)}</link>'
            t.row([para(code, 7.2, AMBER, MONO), para(name, 7.8), para(kind.replace("_", " ").capitalize() or "Press", 7.6, MUTED), para(link, 7, raw=True),
                   para(f"{at:%d %b %H:%M} UTC", 7, MUTED, MONO)])
        d.y -= 6

    def price_note(self) -> str:
        series, notes = self.r.bundle.series, []
        if pick(series, "usd")[0].traded:
            notes.append("DXY is computed from six London Strategic Edge FX rates with the ICE index formula. It tracks the index closely but is not the ICE print.")
        else:
            notes.append("Without a price feed, DXY direction uses the Fed broad dollar index. It is not the traded price, so no DXY level is taken from it.")
        if pick(series, "gold")[0].traded:
            notes.append("Gold uses XAU/USD spot.")
        else:
            notes.append("Gold direction uses the Nasdaq QGLDI index. It is not the traded price, so no XAU/USD level is taken from it.")
        return " ".join(notes)

    def method(self):
        d, note = self.d, self.r.settings.cfg["bias"]
        d.section("5e", "Method and risk disclosure", "", 150)
        lines = [
            ("Bias model", f"Market drivers compare the last value with its {note['lookback_obs']}-day average, scaled by that series' own volatility. "
             "The surprise driver is a time-decayed average of the scorecard. Each is capped at 1, and fixed weights turn drivers into points. "
             "The weights are desk judgement in config/pipeline.yaml. They are not fitted or back-tested."),
            ("Event overlay", f"Volatility-Event appears when a release weighted {note['event_min_weight']} or more is due within "
             f"{note['event_window_hours']} hours. It says nothing about direction."),
            ("Prices", self.price_note()),
            ("Revisions", "Previous values use the latest vintage from the agency or FRED. The first print is shown next to it when they differ."),
        ]
        if self.r.kind != "live":
            lines.append(("This dataset", self.r.dataset_note))
        lines.append(("Risk disclosure", DISCLAIMER))
        for title, body in lines:
            if body:
                p = para(span(title + ". ", AMBER, SEMI) + span(body), 8, raw=True)
                d.need(p.wrap(WIDTH, 999)[1] + 5)
                d.y -= d.block(p, MARGIN, d.y, WIDTH) + 5

    def build(self) -> int:
        self.cover()
        self.executive()
        self.d.new_page()
        self.channels()
        self.correlations()
        self.headlines()
        self.readings()
        self.scorecard()
        self.calendar()
        self.speakers()
        self.playbooks()
        self.audit()
        return self.d.save()


def render(report, path: Path) -> int:
    """Two passes, so the footer can show the page total."""
    register_fonts()
    total = Renderer(report, path, None).build()
    Renderer(report, path, total).build()
    return total
