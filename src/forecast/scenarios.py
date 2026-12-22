"""Scenario trees: how each instrument should respond to a hotter, in-line or cooler outcome."""
from __future__ import annotations

from dataclasses import dataclass

from ..models import MacroEvent
from ..normalize import format_value
from .factors import Regimes, estimate_gap

BULL, BEAR, FLAT, VOL = "Bullish", "Bearish", "Neutral", "Volatility-Event"
INSTRUMENTS = {"DXY": "DXY", "EURUSD": "EUR/USD", "NDX": "NAS100", "XAU": "XAU/USD"}

#                 DXY    EURUSD NDX    XAU
HOT = {
    "inflation":    (BULL, BEAR, BEAR, BEAR),
    "growth":       (BULL, BEAR, None, BEAR),       # None: depends on the equity/rates regime
    "labor":        (BULL, BEAR, None, BEAR),
    "policy_us":    (BULL, BEAR, BEAR, BEAR),
    "minutes_us":   (BULL, BEAR, BEAR, BEAR),
    "policy_eu":    (BEAR, BULL, FLAT, BULL),
    "inflation_eu": (BEAR, BULL, FLAT, FLAT),
}
FLIP = {BULL: BEAR, BEAR: BULL, FLAT: FLAT, VOL: VOL}

CHANNEL = {
    "inflation": "Real yields and Fed path reprice first; USD follows; gold and long-duration tech take the opposite side.",
    "growth": "Growth surprise moves 2Y yields and earnings expectations in opposite directions for tech; USD follows rate spreads.",
    "labor": "Wage and slack signal feeds the Fed path. A very weak print can flip from rate relief to growth scare.",
    "policy_us": "Guidance and the press conference matter more than the move once it is priced.",
    "minutes_us": "Colours the next-meeting debate: how many officials wanted faster tightening, and views on lags.",
    "policy_eu": "ECB/Fed spread moves EUR/USD directly; DXY follows through its 57.6% euro weight.",
    "inflation_eu": "Shifts next-meeting ECB pricing and the euro leg of DXY. Limited direct pull on tech or gold.",
}
WORDS = {
    "policy_us": ("Bigger move or firmer path than priced", "Matches market pricing", "Hold, smaller move or softer path"),
    "policy_eu": ("Bigger move or firmer path than priced", "Matches market pricing", "Hold, smaller move or softer path"),
    "minutes_us": ("Broad support for faster hikes", "Echoes statement and projections", "More concern over growth or lags"),
}


@dataclass
class Branch:
    label: str                   # Hotter | In line | Cooler
    trigger: str
    effects: dict[str, str]


@dataclass
class Tree:
    event: MacroEvent
    name: str
    branches: list[Branch]
    channel: str
    lean: str
    lean_detail: str


def _triggers(event: MacroEvent, spec: dict) -> tuple[str, str, str]:
    if spec["family"] in WORDS:
        return WORDS[spec["family"]]
    if event.forecast is None:
        above, below = "Above consensus", "Below consensus"
        hot, cool = (above, below) if spec["hot"] > 0 else (below, above)
        return f"{hot}; level pending", "At consensus; level pending", f"{cool}; level pending"
    mid, step = event.forecast.value, spec["step"]
    high, low = f"\u2265 {format_value(mid + step, spec)}", f"\u2264 {format_value(mid - step, spec)}"
    tick = 10 ** -spec.get("decimals", 1)
    inline = format_value(mid, spec) if step <= tick * 1.01 else f"near {format_value(mid, spec)}"
    return (high, inline, low) if spec["hot"] > 0 else (low, inline, high)


def lean(event: MacroEvent, spec: dict) -> tuple[str, str]:
    gap = estimate_gap(event)
    if gap is None:
        return "No published skew", ""
    houses = ", ".join(f"{e.house} {e.value:g}" for e in event.estimates)
    if len(event.estimates) < 2:
        return "One house only", houses
    size = spec["hot"] * gap / spec["step"]
    side = "hotter" if size > 0 else "cooler"
    if abs(size) >= 1:
        return side.capitalize(), houses
    return (f"In line, {side} tail" if abs(size) >= 0.25 else "In line"), houses


def build_tree(event: MacroEvent, spec: dict, regimes: Regimes) -> Tree:
    hot = list(HOT[spec["family"]])
    if hot[2] is None:
        hot[2] = {"good_is_bad": BEAR, "good_is_good": BULL}.get(regimes.equity, VOL)
    cool = [FLIP[x] for x in hot]
    if regimes.gold == "decoupled":                   # the usual mapping has not held recently
        hot[3] = VOL if hot[3] != FLAT else FLAT
        cool[3] = VOL if cool[3] != FLAT else FLAT
    middle = [VOL] * 4 if spec["family"] == "policy_us" else [FLAT, VOL, FLAT, FLAT] if spec["family"] == "policy_eu" else [FLAT] * 4
    words = _triggers(event, spec)
    keys = list(INSTRUMENTS)
    branches = [Branch(name, text, dict(zip(keys, effects)))
                for name, text, effects in zip(("Hotter", "In line", "Cooler"), words, (hot, middle, cool))]
    call, detail = lean(event, spec)
    return Tree(event, spec["name"], branches, CHANNEL[spec["family"]], call, detail)
