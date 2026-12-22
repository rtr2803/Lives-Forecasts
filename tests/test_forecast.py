import datetime as dt

import pytest

from src.config import ROOT, load_settings
from src.forecast.bias import FLAT
from src.forecast.factors import correlation, surprise_units, trend
from src.forecast.scenarios import BEAR, BULL, VOL, build_tree
from src.models import Bundle, EventRecord, Series
from src.pipeline import build_report
from src.reconcile import reconcile, session_moves
from src.timeutil import UTC
from src.transport import ReplayTransport

from .helpers import AS_OF, SNAPSHOT, FakeTransport

CFG = load_settings(env={}).cfg
NFP = dt.datetime(2026, 12, 4, 13, 30, tzinfo=UTC)


def rec(source, cls, key="US_NFP", when=NFP, **fields):
    return EventRecord(key, when, source, cls, "https://x", AS_OF, fields)


def fred(sid, points):
    return Series(sid, points, f"FRED:{sid}", "https://x", AS_OF)


@pytest.fixture(scope="module")
def report():
    transport = ReplayTransport(SNAPSHOT)
    return build_report(load_settings(env={}), transport, transport.as_of, ROOT / transport.manifest["curated"])


def find(events, key, when=None):
    return next(e for e in events if e.key == key and (when is None or e.time.date() == when))


# Reconciliation
def test_official_actual_wins_and_disagreement_is_logged():
    events, conflicts = reconcile(Bundle(records=[rec("Blog", "press", actual=10, forecast=80), rec("BLS", "official", actual=-6)]), CFG, AS_OF)
    assert events[0].actual.value == -6 and events[0].actual.source == "BLS" and events[0].forecast.source == "Blog"
    assert [c.field for c in conflicts] == ["actual"]


def test_consensus_is_never_taken_from_an_official_source():
    events, _ = reconcile(Bundle(records=[rec("BLS", "official", actual=-6, forecast=50)]), CFG, AS_OF)
    assert events[0].forecast is None


def test_actual_before_release_is_dropped():
    events, _ = reconcile(Bundle(records=[rec("Vendor", "vendor", when=dt.datetime(2027, 1, 8, 13, 30, tzinfo=UTC), actual=5, forecast=50)]), CFG, AS_OF)
    assert events[0].actual is None and events[0].forecast.value == 50


def test_revision_is_kept_and_old_vintage_is_not_a_conflict():
    records = [rec("BLS", "official", actual=-6, previous=144, previous_first=165), rec("Old calendar", "aggregator", previous=165)]
    events, conflicts = reconcile(Bundle(records=records), CFG, AS_OF)
    assert (events[0].previous.value, events[0].previous_first.value) == (144, 165) and not conflicts


def test_fred_fills_and_revises():
    payems = fred("PAYEMS", [(dt.date(2026, 9, 1), 1000), (dt.date(2026, 10, 1), 1144), (dt.date(2026, 11, 1), 1138)])
    events, _ = reconcile(Bundle(records=[rec("Calendar", "aggregator", forecast=90, previous=165)], series={"PAYEMS": payems}), CFG, AS_OF)
    event = events[0]
    assert event.actual.value == -6 and event.actual.source == "FRED:PAYEMS" and event.actual.derived
    assert event.previous.value == 144 and event.previous_first.value == 165


def test_missing_month_gives_no_value():
    cpi = fred("CPIAUCSL", [(dt.date(2026, 9, 1), 100.0), (dt.date(2026, 11, 1), 101.0)])
    events, _ = reconcile(Bundle(records=[rec("Calendar", "aggregator", key="US_CPI_MM", when=AS_OF - dt.timedelta(days=12))], series={"CPIAUCSL": cpi}), CFG, AS_OF)
    assert events[0].actual is None


def test_release_date_conflict_uses_the_publisher(report):
    assert find(report.upcoming, "US_ISM_MFG").time.date() == dt.date(2027, 1, 5)
    assert any(c.field == "release time" and "04 Jan" in c.others for c in report.conflicts)


# Factors
def test_surprise_sign_follows_policy_meaning(report):
    specs = CFG["events"]
    assert surprise_units(find(report.prior, "US_NFP"), specs["US_NFP"]) == pytest.approx(-96 / 75)
    assert surprise_units(find(report.prior, "US_UNRATE"), specs["US_UNRATE"]) > 0         # lower jobless rate is hotter
    assert surprise_units(find(report.prior, "EZ_HICP_YY"), specs["EZ_HICP_YY"]) is None    # no consensus, so no surprise


def test_one_outlier_day_does_not_set_the_trend():
    days = [dt.date(2026, 1, 1) + dt.timedelta(days=i) for i in range(40)]
    flat = [100 + (i % 2) for i in range(40)]
    spike = flat.copy()
    spike[-20] = 80
    calm, shocked = (trend(fred("X", list(zip(days, v))), True, 20)[0] for v in (flat, spike))
    assert abs(calm) < 1 and abs(shocked) < 2


def test_correlation_needs_enough_shared_days():
    short = fred("A", [(dt.date(2026, 1, i), float(i)) for i in range(1, 15)])
    assert correlation(short, short, False, False, 40) is None


def test_no_fx_reaction_after_noon_new_york(report):
    moves = {m.label: m.value for m in session_moves(find(report.prior, "US_FOMC"), report.bundle.series)}
    assert moves["EUR/USD"] is None and moves["Nasdaq 100"] is not None


# Scenarios and bias
def tree(report, key, **regime):
    from dataclasses import replace
    return build_tree(find(report.upcoming, key), CFG["events"][key], replace(report.regimes, **regime))


def test_hot_inflation_mapping(report):
    hot, middle, cool = tree(report, "US_CORE_PCE_MM", gold="inverse").branches
    assert list(hot.effects.values()) == [BULL, BEAR, BEAR, BEAR] and list(cool.effects.values()) == [BEAR, BULL, BULL, BULL]
    assert set(middle.effects.values()) == {FLAT} and hot.trigger == "\u2265 0.3%" and cool.trigger == "\u2264 0.1%"


def test_lower_claims_are_the_hot_branch(report):
    hot, _, cool = tree(report, "US_CLAIMS").branches
    assert hot.trigger.startswith("\u2264") and cool.trigger.startswith("\u2265")


def test_regimes_change_the_tree(report):
    assert tree(report, "US_NFP", equity="good_is_bad").branches[0].effects["NDX"] == BEAR
    assert tree(report, "US_NFP", equity="good_is_good").branches[0].effects["NDX"] == BULL
    assert tree(report, "US_CORE_PCE_MM", gold="decoupled").branches[0].effects["XAU"] == VOL


def test_no_consensus_means_no_invented_threshold(report):
    assert all("pending" in b.trigger for b in tree(report, "US_NFP").branches)


def test_scores_add_up_and_weights_are_normalised(report):
    for bias in report.biases.values():
        assert bias.score == round(sum(c.points for c in bias.contributions)) and -100 <= bias.score <= 100
    for weights in CFG["bias"]["weights"].values():
        assert sum(map(abs, weights.values())) == pytest.approx(1)


def test_no_data_means_no_direction():
    empty = build_report(load_settings(env={}), FakeTransport({}), AS_OF, None)
    assert {b.label for b in empty.biases.values()} == {"Unavailable"} and empty.quality.score == 0
    assert all("nothing to invalidate" in p.invalidation[0] for p in empty.playbooks.values())


def test_unsourced_levels_stay_pending(report):
    assert all(level.pending for key in ("DXY", "XAU") for level in report.playbooks[key].levels)
    assert report.playbooks["NDX"].levels[0].pending and not report.playbooks["NDX"].levels[1].pending


def test_neutral_bias_has_exits_both_ways(report):
    assert report.biases["NDX"].label == FLAT
    text = " ".join(report.playbooks["NDX"].invalidation)
    assert "Turns bullish" in text and "Turns bearish" in text
