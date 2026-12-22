import datetime as dt

import pytest

from src.config import load_settings
from src.normalize import EventMatcher, clean_name, format_value, parse_number, period_label, reference_date
from src.timeutil import CASABLANCA, UTC, assert_current_tzdata, parse_utc

EVENTS = load_settings(env={}).cfg["events"]


@pytest.mark.parametrize("raw,unit,expected", [
    ("4.3%", "%", 4.3), ("-0.1%", "%", -.1), ("\u22120.1%", "%", -.1), (0.2, "%", .2), ("190K", "K", 190), ("0.19M", "K", 190), (175000, "K", 175),
    ("-6K", "K", -6), ("7.74M", "M", 7.74), ("7,740K", "M", 7.74), ("1,234.5", "", 1234.5), ("55.4", "", 55.4), (0, "%", 0.0)])
def test_parse_number(raw, unit, expected):
    assert parse_number(raw, unit) == pytest.approx(expected)


@pytest.mark.parametrize("raw,unit", [(None, ""), ("", "%"), ("-", "%"), ("N/A", ""), ("tentative", ""), ("3.5%", "K"), ("190K", "%"), ("5%", ""),
                                      (float("nan"), ""), (True, ""), ("1.2.3", "")])
def test_unreadable_values_become_missing_not_zero(raw, unit):
    assert parse_number(raw, unit) is None


@pytest.mark.parametrize("name,country,key", [
    ("Non-Farm Employment Change", "USD", "US_NFP"), ("Non Farm Payrolls", "US", "US_NFP"), ("Core CPI MoM (Nov)", "US", "US_CORE_CPI_MM"),
    ("US Core CPI MoM", "US", "US_CORE_CPI_MM"), ("CPI m/m", "USD", "US_CPI_MM"), ("Inflation Rate YoY", "US", "US_CPI_YY"),
    ("Core PCE Price Index MoM Nov", "US", "US_CORE_PCE_MM"), ("Final GDP q/q", "USD", "US_GDP_QQ"), ("Unemployment Claims", "USD", "US_CLAIMS"),
    ("Core CPI Flash Estimate y/y", "EUR", "EZ_CORE_HICP_YY"), ("Unemployment Rate", "EU", None), ("CPI m/m", "GBP", None), ("Fed Chair Speaks", "USD", None)])
def test_event_names_from_different_vendors(name, country, key):
    assert EventMatcher(EVENTS).match(name, country) == key


def test_clean_name():
    assert clean_name("US  Core CPI MoM (Nov)") == "core cpi mom"


def test_format_value():
    assert format_value(144, EVENTS["US_NFP"]) == "+144K"
    assert format_value(-0.04, EVENTS["US_CPI_MM"]) == "0.0%"
    assert format_value(None, EVENTS["US_NFP"]) is None


def test_reference_periods():
    assert period_label(EVENTS["US_NFP"], dt.datetime(2027, 1, 8, 13, 30, tzinfo=UTC)) == "Dec 2026"
    assert period_label(EVENTS["US_JOLTS"], dt.datetime(2027, 1, 5, 15, tzinfo=UTC)) == "Nov 2026"
    assert period_label(EVENTS["US_GDP_QQ"], dt.datetime(2026, 12, 23, tzinfo=UTC)) == "Q3 2026"
    assert reference_date(EVENTS["US_CLAIMS"], dt.datetime(2026, 12, 24, tzinfo=UTC)) == dt.date(2026, 12, 19)


def test_casablanca_offsets():
    assert_current_tzdata()
    assert parse_utc("2026-12-23T13:30:00Z").astimezone(CASABLANCA).strftime("%H:%M") == "13:30"        # permanent GMT since 20 Sep 2026
    assert parse_utc("2026-05-12T12:30:00Z").astimezone(CASABLANCA).strftime("%H:%M") == "13:30"        # GMT+1 before that


def test_parse_utc_converts_offsets():
    assert parse_utc("2026-12-23T08:30:00-05:00") == parse_utc("2026-12-23T13:30:00Z") == parse_utc("2026-12-23 13:30:00")
