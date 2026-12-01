"""Offline tests for deadlines.py and state_fee.py.

Every norm text comes from tests/fixtures/deadlines/norms.json: the verbatim live bodies as
DeadlineCalculator sees them (CPC 39/49/60/61/259¹/369/426, CrPC 86/293, CC 121-127/1008, GAC 15,
APC 1/12/21¹⁰⁶/21¹⁰⁷, Tax Code 3/299/305, Law on Arbitration 7/42, Labour Code art. 30 of the versions
of 30/11/2023 and 17/09/2024). The article fetch and the version lookup are monkeypatched, so nothing
touches the network.

    uv run python tests/test_deadlines_fees.py
    uv run --no-project --with pytest python -m pytest -q tests/test_deadlines_fees.py
"""

import json
import math
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import deadlines  # noqa: E402
import state_fee  # noqa: E402
from deadlines import APC, ARB, CC, CPC, CRPC, LABOUR, PROCEDURES, TAX, DeadlineCalculator  # noqa: E402
from state_fee import FeeCalculator  # noqa: E402

FIX = json.loads((ROOT / "tests" / "fixtures" / "deadlines" / "norms.json").read_text(encoding="utf-8"))

# Labour Code versions (publication, matsne date) — a subset of the real list, enough for 2013-2026.
LABOUR_VERSIONS = [(5, "27/09/2013"), (6, "04/05/2017"), (26, "30/11/2023"), (27, "17/09/2024"),
                   (28, "16/04/2025"), (29, "16/09/2026")]
CAVEAT = "Version date = adoption date of the amending act, not its entry into force."
TODAY = date(2026, 11, 20)


def _d(ddmmyyyy: str) -> date:
    d, m, y = ddmmyyyy.split("/")
    return date(int(y), int(m), int(d))


def _labour_pub(as_of: str):
    """Publication in force on an ISO date ('' = current) or None when it precedes the first version."""
    if not as_of:
        return LABOUR_VERSIONS[-1]
    target = date.fromisoformat(as_of)
    eligible = [v for v in LABOUR_VERSIONS if _d(v[1]) <= target]
    return max(eligible) if eligible else None


def make_calc(monkeypatch, overrides=None, fail_versions=False):
    """DeadlineCalculator wired to the fixtures. `overrides`: {"doc|art|part": body} replaces a norm text."""
    dc = DeadlineCalculator()
    overrides = overrides or {}
    calls = []

    def fake_article(doc_id, article, part, as_of):
        calls.append((doc_id, article, part, as_of))
        if doc_id == LABOUR and article == "30" and part == 1:
            pub = _labour_pub(as_of)
            if pub is None:
                return {"error": "no version"}
            rec = dict(FIX["labour30|pub26" if pub[0] <= 26 else "labour30|pub27"])
            rec.update(publication=pub[0], version_date=pub[1], caveat=CAVEAT if as_of else "")
            return rec
        key = f"{doc_id}|{article}|{part}"
        rec = FIX.get(key)
        if rec is None:
            return {"error": f"fixture missing for {key}"}
        rec = dict(rec)
        if key in overrides:
            rec["body"] = overrides[key]
        return rec

    def fake_version_for_date(doc_id, as_of_date):
        if fail_versions:
            return {"error": "HTTP 503 from matsne"}
        pub = _labour_pub(as_of_date)
        if pub is None:
            return {"error": f"{as_of_date} precedes the first published version (27/09/2013)"}
        return {"publication": pub[0], "date": pub[1], "caveat": CAVEAT}

    def fake_list_versions(doc_id):
        return {"versions": [{"publication": p, "date": d} for p, d in LABOUR_VERSIONS], "amendments": []}

    def fake_holiday_article(as_of):
        ver = dc._resolve_version(as_of)
        return ("", ver) if "error" in ver else ("30", None)

    monkeypatch.setattr(dc, "_article", fake_article)
    monkeypatch.setattr(dc.api, "version_for_date", fake_version_for_date)
    monkeypatch.setattr(dc.api, "list_versions", fake_list_versions)
    monkeypatch.setattr(dc, "_holiday_article", fake_holiday_article)
    monkeypatch.setattr(deadlines, "_today", lambda: TODAY)
    dc.fake_calls = calls
    return dc


def make_fees(monkeypatch, overrides=None):
    dc = make_calc(monkeypatch, overrides)
    return FeeCalculator(deadlines=dc), dc


def has_warning(res) -> bool:
    return isinstance(res, dict) and isinstance(res.get("warning"), dict) and "en" in res["warning"]


# ── date input ──────────────────────────────────────────────────

def test_date_formats_day_first():
    p = deadlines._parse_input_date
    for text in ("2026-05-15", "15/05/2026", "15.05.2026", "15-05-2026", " 15/05/2026 "):
        assert p(text) == date(2026, 5, 15), text
    assert p(date(2026, 5, 15)) == date(2026, 5, 15)
    # 05/06/2026 is 5 June (day first), 03/27/2026 (US order) is not a date
    assert p("05/06/2026") == date(2026, 6, 5)
    for bad in ("03/27/2026", "2026/05/15", "2026-02-30", "30/02/2026", "garbage", "", None, 5, 20260515, ["2026-05-15"]):
        assert p(bad) is None, bad


def test_date_arg_errors_say_day_first_and_carry_warning():
    d, err = deadlines._date_arg("03/27/2026", "as_of_date")
    assert d is None and "day first" in err["error"] and "MM/DD/YYYY" in err["error"] and has_warning(err)
    d, err = deadlines._date_arg("1850-01-01", "start_date")
    assert d is None and "outside the supported years" in err["error"]
    assert deadlines._date_arg("", "as_of_date") == (None, None)
    assert deadlines._date_arg(None, "as_of_date") == (None, None)
    d, err = deadlines._date_arg("", "start_date", required=True)
    assert d is None and "required" in err["error"]


# ── extra_holidays ──────────────────────────────────────────────

def test_extra_holidays_bad_item_rejected_with_index_and_warning(monkeypatch):
    dc = make_calc(monkeypatch)
    for bad in ("2026/05/15", "garbage", "2026-02-30", 5, None, 1.5, {"d": 1}):
        for res in (dc.calculate_deadline("civil_appeal", "2026-05-01", extra_holidays=["2026-05-14", bad]),
                    dc.calculate_custom("2026-05-01", 14, "days", extra_holidays=["2026-05-14", bad])):
            assert "error" in res and "end_date" not in res, bad
            assert "extra_holidays[1]" in res["error"], res["error"]
            assert "day first" in res["error"]
            assert res["invalid_index"] == 1
            assert has_warning(res)
    # the offending text itself is named
    res = dc.calculate_deadline("civil_appeal", "2026-05-01", extra_holidays=["2026/05/15"])
    assert "'2026/05/15'" in res["error"] and res["invalid_item"] == "2026/05/15"
    # a bare string (iterated per character in the old code) and a non-list are rejected too
    for junk in ("2026-05-15", 20260515, {"2026-05-15": 1}):
        res = dc.calculate_deadline("civil_appeal", "2026-05-01", extra_holidays=junk)
        assert "must be a list" in res["error"] and has_warning(res)
    # out-of-range year
    res = dc.calculate_deadline("civil_appeal", "2026-05-01", extra_holidays=["1850-05-15"])
    assert "outside the supported years" in res["error"]


def test_extra_holidays_all_accepted_formats_move_the_deadline(monkeypatch):
    dc = make_calc(monkeypatch)
    base = dc.calculate_deadline("civil_appeal", "2026-05-01")
    assert base["end_date"] == "2026-05-15"
    for fmt in ("2026-05-15", "15/05/2026", "15.05.2026", "15-05-2026"):
        res = dc.calculate_deadline("civil_appeal", "2026-05-01", extra_holidays=[fmt])
        assert res["end_date"] == "2026-05-18", fmt  # Sat 16, Sun 17 (and 17 May holiday) -> Mon 18
        assert res["extra_holidays_applied"] == ["2026-05-15"]
    res = dc.calculate_deadline("civil_appeal", "2026-05-01", extra_holidays=[])
    assert res["end_date"] == "2026-05-15" and "extra_holidays_applied" not in res


# ── as_of_date ──────────────────────────────────────────────────

def test_as_of_date_junk_is_an_error_everywhere(monkeypatch):
    fc, dc = make_fees(monkeypatch)
    for junk in ("garbage", "2026-02-30", "03/27/2026", "2026/05/15"):
        results = [
            dc.get_deadline_rule("civil_appeal", junk),
            dc.calculate_deadline("civil_appeal", "2026-05-01", as_of_date=junk),
            dc.calculate_custom("2026-05-01", 14, "days", as_of_date=junk),
            dc.holidays(2026, junk),
            fc.get_fee_rule("claim_property", junk),
            fc.calculate_fee("claim_property", 1000, filing_date=junk),
        ]
        for res in results:
            assert "error" in res and "as_of_date" in res.get("error", "") + "as_of_date" or "filing_date" in res["error"]
            assert "end_date" not in res and "amount_gel" not in res and "dates" not in res
            assert "day first" in res["error"], res["error"]
            assert has_warning(res)
    # calculate_custom used to fall back to the start date silently
    ok = dc.calculate_custom("2026-05-01", 14, "days", as_of_date="2026-05-01")
    assert ok["status"] == "computed"


# ── calculate_custom bounds ─────────────────────────────────────

def test_custom_value_must_be_whole_number_at_least_one(monkeypatch):
    dc = make_calc(monkeypatch)
    for bad in (0, -5, True, False, 1.5, "abc", "1.5", None, [], float("nan"), float("inf")):
        res = dc.calculate_custom("2026-05-01", bad, "days")
        assert "error" in res and has_warning(res) and "end_date" not in res, bad
    # integral float / digit string stay accepted
    assert dc.calculate_custom("2026-05-01", 14.0, "days")["end_date"] == "2026-05-15"
    assert dc.calculate_custom("2026-05-01", "14", "days")["end_date"] == "2026-05-15"


def test_custom_per_unit_caps(monkeypatch):
    dc = make_calc(monkeypatch)
    assert deadlines.MAX_PERIOD == {"days": 36500, "weeks": 5200, "months": 1200, "years": 100,
                                    "working_days": 10000}
    for unit, cap in deadlines.MAX_PERIOD.items():
        too_big = dc.calculate_custom("2026-05-01", cap + 1, unit)
        assert "error" in too_big and "maximum" in too_big["error"] and has_warning(too_big), unit
        ok = dc.calculate_custom("2026-05-01", cap, unit)
        assert ok.get("status") in ("computed", "conservative"), (unit, ok)
    # the worst offenders from the audit
    for value, unit in ((10 ** 7, "months"), (10 ** 9, "days"), (9000, "years"), (100000, "working_days")):
        res = dc.calculate_custom("2026-05-01", value, unit)
        assert "error" in res and has_warning(res)


def test_date_arithmetic_overflow_becomes_error_dict(monkeypatch):
    dc = make_calc(monkeypatch)

    def boom(*args, **kwargs):
        raise OverflowError("date value out of range")

    monkeypatch.setattr(dc, "_compute", boom)
    res = dc.calculate_custom("2026-05-01", 14, "days")
    assert res["status"] == "not_computed" and "arithmetic failed" in res["error"] and has_warning(res)
    res = dc.calculate_deadline("civil_appeal", "2026-05-01")
    assert res["status"] == "not_computed" and "error" in res and has_warning(res)
    monkeypatch.setattr(dc, "_compute", lambda *a, **k: (_ for _ in ()).throw(ValueError("year 12000 is out of range")))
    res = dc.calculate_custom("2026-05-01", 14, "days")
    assert res["status"] == "not_computed" and "year 12000" in res["error"]


def test_custom_start_near_the_calendar_edge_never_raises(monkeypatch):
    dc = make_calc(monkeypatch)
    res = dc.calculate_custom("2099-12-31", 100, "years", regime="civil_code")
    assert res.get("status") in ("computed", "conservative") and has_warning(res)
    res = dc.calculate_custom("2099-12-31", 36500, "days")
    assert res.get("status") in ("computed", "conservative", "not_computed") and has_warning(res)
    assert "outside the supported years" in dc.calculate_custom("2100-01-01", 5, "days")["error"]


def test_custom_regime_unit_restrictions(monkeypatch):
    dc = make_calc(monkeypatch)
    for regime in ("tax_code", "arbitration_law"):
        res = dc.calculate_custom("2026-05-01", 2, "months", regime=regime)
        assert "error" in res and "days only" in res["error"] and has_warning(res)
        res = dc.calculate_custom("2026-05-01", 20, "days", regime=regime)
        assert res["status"] == "computed", (regime, res)
    assert "tax_code" in deadlines.REGIMES and "arbitration_law" in deadlines.REGIMES


# ── warning on every error path ─────────────────────────────────

def test_every_error_path_carries_the_warning(monkeypatch):
    fc, dc = make_fees(monkeypatch)
    calls = [
        lambda: dc.get_deadline_rule("nope"),
        lambda: dc.get_deadline_rule("civil_appeal", "xx"),
        lambda: dc.calculate_deadline("nope", "2026-05-01"),
        lambda: dc.calculate_deadline("civil_appeal", "03/27/2026"),
        lambda: dc.calculate_deadline("civil_appeal", ""),
        lambda: dc.calculate_deadline("civil_appeal", None),
        lambda: dc.calculate_deadline("civil_appeal", "2026-05-01", extra_holidays=["x"]),
        lambda: dc.calculate_custom("bad", 5, "days"),
        lambda: dc.calculate_custom("2026-05-01", 5, "fortnight"),
        lambda: dc.calculate_custom("2026-05-01", 5, "days", regime="nope"),
        lambda: dc.calculate_custom("2026-05-01", 0, "days"),
        lambda: dc.calculate_custom("2026-05-01", 5, "days", law="no such law xyz", article="1"),
        lambda: dc.holidays(0),
        lambda: dc.holidays(2100),
        lambda: dc.holidays(True),
        lambda: dc.holidays("abc"),
        lambda: dc.holidays(2026.5),
        lambda: dc.holidays(2026, "junk"),
        lambda: dc.holidays(2005),
        lambda: dc.holidays(2026, "2005-01-01"),
        lambda: fc.get_fee_rule("nope"),
        lambda: fc.get_fee_rule("claim_property", "junk"),
        lambda: fc.calculate_fee("nope", 5),
        lambda: fc.calculate_fee("claim_property", 5, filing_date="junk"),
        lambda: fc.calculate_fee("claim_property", 5, party_type="martian"),
        lambda: fc.calculate_fee("claim_property", 5, settlement="whenever"),
        lambda: fc.calculate_fee("claim_property", -5),
        lambda: fc.calculate_fee("claim_property", float("nan")),
    ]
    for i, call in enumerate(calls):
        res = call()
        assert "error" in res, (i, res)
        assert has_warning(res), (i, res)
    # a norm that cannot be fetched: get_deadline_rule keeps its warning
    monkeypatch.setattr(dc, "_article", lambda *a, **k: {"error": "down"})
    res = dc.get_deadline_rule("civil_appeal")
    assert res["status"] == "not_computed" and has_warning(res)


# ── holidays: year validation, version selection ────────────────

def test_orthodox_easter_known_dates_and_invariants():
    known = {1900: (4, 22), 2000: (4, 30), 2010: (4, 4), 2011: (4, 24), 2012: (4, 15), 2013: (5, 5),
             2014: (4, 20), 2015: (4, 12), 2016: (5, 1), 2017: (4, 16), 2018: (4, 8), 2019: (4, 28),
             2020: (4, 19), 2021: (5, 2), 2022: (4, 24), 2023: (4, 16), 2024: (5, 5), 2025: (4, 20),
             2026: (4, 12), 2027: (5, 2), 2028: (4, 16), 2029: (4, 8), 2030: (4, 28)}
    for y, (m, d) in known.items():
        assert deadlines.orthodox_easter(y) == date(y, m, d), y
    for y in range(1900, 2100):
        e = deadlines.orthodox_easter(y)
        assert e.weekday() == 6 and date(y, 4, 4) <= e <= date(y, 5, 8), y

    def independent(y):  # Julian computus converted through the Julian day number (no 13-day constant)
        a, b, c = y % 19, y % 4, y % 7
        d = (19 * a + 15) % 30
        e = (2 * b + 4 * c - d + 34) % 7
        m, dd = (d + e + 114) // 31, (d + e + 114) % 31 + 1
        k = (14 - m) // 12
        yy, mm = y + 4800 - k, m + 12 * k - 3
        jdn = dd + (153 * mm + 2) // 5 + 365 * yy + yy // 4 - 32083
        return date.fromordinal(jdn - 1721425)

    assert [y for y in range(1900, 2200) if independent(y) != deadlines.orthodox_easter(y)] == []


def test_holidays_year_validation(monkeypatch):
    dc = make_calc(monkeypatch)
    for bad in (0, -5, 99999, 1899, 2100, True, False, "abc", 2026.5, None, [2026]):
        res = dc.holidays(bad)
        assert "error" in res and has_warning(res), bad
    assert "1900-2099" in dc.holidays(2100)["error"]
    assert "dates" in dc.holidays("2026")  # digit strings still accepted


def test_holidays_current_year_uses_current_version(monkeypatch):
    dc = make_calc(monkeypatch)
    res = dc.holidays(2026)
    assert res["source"]["publication"] == 29 and "current" in res["basis"]
    assert len(res["dates"]) == 18 and has_warning(res)
    assert "2026-05-17" in {d["date"] for d in res["dates"]}
    assert dc.holidays(2027)["note_future_year"]


def test_holidays_2024_does_not_list_17_may_as_certain(monkeypatch):
    """Law of 30/11/2023 (no 17 May) was in force on 1 Jan 2024; the version of 17/09/2024 adds it."""
    dc = make_calc(monkeypatch)
    res = dc.holidays(2024)
    dates = {d["date"] for d in res["dates"]}
    assert "2024-05-17" not in dates and len(dates) == 17  # 13 fixed + 4 Easter days
    ch = res["changed_during_year"]
    assert ch["changed"] is True and ch["change_date"] == "17/09/2024"
    assert "ADOPTION" in ch["change_date_note"]
    assert ch["list_at_start_of_year"]["publication"] == 26 and ch["list_at_end_of_year"]["publication"] == 27
    assert "2024-05-17" not in ch["list_at_start_of_year"]["dates"]
    assert "2024-05-17" in ch["list_at_end_of_year"]["dates"]
    assert ch["dates_only_after_change"] == ["2024-05-17"] and ch["dates_only_before_change"] == []
    assert [u["date"] for u in res["uncertain_dates"]] == ["2024-05-17"]
    assert "END of the year" in res["uncertain_dates"][0]["in"]
    assert {"publication": 27, "date": "17/09/2024"} in ch["versions_in_year"]
    assert has_warning(res)


def test_holidays_unchanged_or_identical_years(monkeypatch):
    dc = make_calc(monkeypatch)
    res = dc.holidays(2025)  # Jan 1 -> pub 27, Dec 31 -> pub 28: amended, same list
    assert res["changed_during_year"]["changed"] is False and "identical" in res["changed_during_year"]["note"]
    assert "2025-05-17" in {d["date"] for d in res["dates"]} and "uncertain_dates" not in res
    res = dc.holidays(2022)  # pub 6 all year, 13 fixed on that list
    assert res["source"]["publication"] == 6 and res["changed_during_year"]["changed"] is False
    assert "2022-05-17" not in {d["date"] for d in res["dates"]}


def test_holidays_past_year_without_any_version_is_an_error(monkeypatch):
    dc = make_calc(monkeypatch)
    res = dc.holidays(2005)
    assert "cannot be determined" in res["error"] and "NOT applied" in res["error"] and has_warning(res)
    assert "dates" not in res
    # first version appears during the year: nothing is certain
    res = dc.holidays(2013)
    assert res["dates"] == [] and res["changed_during_year"]["list_at_start_of_year"] is None
    assert res["uncertain_dates"] and "No Labour Code version" in res["changed_during_year"]["note"]


def test_holidays_as_of_date_pins_the_version(monkeypatch):
    dc = make_calc(monkeypatch)
    before = dc.holidays(2024, "2024-06-01")
    after = dc.holidays(2024, "17/09/2024")
    assert "2024-05-17" not in {d["date"] for d in before["dates"]} and before["source"]["publication"] == 26
    assert "2024-05-17" in {d["date"] for d in after["dates"]} and after["source"]["publication"] == 27
    assert "adoption" in after["source"]["version_caveat"]
    assert "changed_during_year" not in after
    assert "not in 2024" in dc.holidays(2024, "2025-06-01")["note_as_of"]
    # as_of before the first version: explicit error, no silent fallback to today's law
    res = dc.holidays(2024, "2005-06-01")
    assert "error" in res and "dates" not in res and has_warning(res)


def test_holidays_transient_failure_is_never_papered_over(monkeypatch):
    dc = make_calc(monkeypatch, fail_versions=True)
    for res in (dc.holidays(2024), dc.holidays(2024, "2024-06-01")):
        assert "error" in res and "dates" not in res and has_warning(res)
    res = dc.calculate_deadline("civil_appeal", "2026-05-01")
    assert res["status"] == "not_computed" and "503" in res["reason"]


# ── calculate_deadline uses the version for the days being counted ──

def test_calculate_deadline_uses_start_version_then_end_version(monkeypatch):
    dc = make_calc(monkeypatch)
    # start 2024-09-10 is under the version of 30/11/2023, the end 2024-09-24 under 17/09/2024
    res = dc.calculate_deadline("civil_appeal", "2024-09-10")
    assert res["status"] == "computed" and res["end_date"] == "2024-09-24"
    assert res["holidays_source"]["publication"] == 27
    assert "END date" in res["holidays_basis"]
    assert any("changed between the start and the end" in n for n in res["interpretation_notes"])
    # no change inside the period: start version stays, no note
    res = dc.calculate_deadline("civil_appeal", "2024-05-01")
    assert res["holidays_source"]["publication"] == 26 and "start date" in res["holidays_basis"]
    assert "interpretation_notes" not in res
    # explicit as_of_date pins the version of that date, with no end-date re-check
    res = dc.calculate_deadline("civil_appeal", "2024-09-10", as_of_date="2024-09-10")
    assert res["holidays_source"]["publication"] == 26 and "as_of_date" in res["holidays_basis"]
    res = dc.calculate_custom("2024-09-10", 14, "days", as_of_date="2024-09-18")
    assert res["holidays_source"]["publication"] == 27


def test_17_may_is_a_holiday_only_under_the_version_that_has_it(monkeypatch):
    dc = make_calc(monkeypatch)
    # 14 days from 2025-05-03 = Sat 2025-05-17; pub 27/28 list 17 May, then Sunday 18 -> Mon 19
    assert dc.calculate_deadline("civil_appeal", "2025-05-03")["end_date"] == "2025-05-19"
    # same days in 2023 (pub 6, no 17 May but a Wed end): 2023-05-03 + 14 = Wed 2023-05-17 stays
    assert dc.calculate_deadline("civil_appeal", "2023-05-03")["end_date"] == "2023-05-17"


def test_holiday_fallback_is_flagged_and_failures_are_not_computed(monkeypatch):
    dc = make_calc(monkeypatch)
    res = dc.calculate_custom("2005-06-01", 3, "days")
    assert res["status"] == "conservative" and res["holidays_source"]["caveat"]
    assert any("NOT verified" in n for n in res["interpretation_notes"])
    dc = make_calc(monkeypatch, fail_versions=True)
    res = dc.calculate_custom("2005-06-01", 3, "days")
    assert res["status"] == "not_computed" and "end_date" not in res


# ── criminal procedure: no shift ────────────────────────────────

def test_criminal_last_day_on_non_working_day_gets_a_note(monkeypatch):
    dc = make_calc(monkeypatch)
    res = dc.calculate_deadline("criminal_appeal", "2026-03-26")  # 1 month -> Sunday 2026-04-26
    assert res["status"] == "computed" and res["end_date"] == "2026-04-26"
    notes = " ".join(res["interpretation_notes"])
    assert "non-working day" in notes and "CrPC art. 86" in notes and "intake" in notes and "e-filing" in notes
    assert "NOT move" in notes
    # public holiday (Good Friday 2026-04-10 is also a rest-day-free check): start 2026-03-10
    res = dc.calculate_deadline("criminal_appeal", "2026-03-10")
    assert res["end_date"] == "2026-04-10" and "interpretation_notes" in res  # Good Friday
    # working-day end: no note
    res = dc.calculate_deadline("criminal_appeal", "2026-02-10")
    assert res["end_date"] == "2026-03-10" and "interpretation_notes" not in res
    # shifting regimes never carry that note
    res = dc.calculate_deadline("civil_appeal", "2026-04-12")
    assert "interpretation_notes" not in res


# ── administrative procedures: special regime ───────────────────

def test_admin_procedures_carry_special_regime_warning(monkeypatch):
    dc = make_calc(monkeypatch)
    admin = [k for k in PROCEDURES if k.startswith("admin_")]
    assert len(admin) == 7 and all(PROCEDURES[k].get("special_regime") for k in admin)
    assert not any(PROCEDURES[k].get("special_regime") for k in PROCEDURES if not k.startswith("admin_"))
    listed = {p["procedure"]: p["special_regime_warning"] for p in dc.list_procedures()}
    assert all(listed[k] for k in admin) and not listed["civil_appeal"]

    for proc in ("admin_court_appeal", "admin_court_cassation", "admin_appeal_unexplained"):
        for res in (dc.get_deadline_rule(proc), dc.calculate_deadline(proc, "2026-03-26")):
            if proc == "admin_court_cassation" and "special_regime_warning" not in res:
                continue  # APC 34(1) is not in the fixture set; checked via the other two
            sw = res["special_regime_warning"]
            assert "SHORTER" in sw["text_en"] and sw["text_ka"]
            by = {i["term_for"]: i for i in sw["live_check"]}
            assert by["appeal"]["periods_in_text"] == ["10 days (calendar days)"]
            assert by["private complaint"]["periods_in_text"] == ["5 days (calendar days)"]
            assert "21¹⁰⁶" in by["appeal"]["citation"] and "21¹⁰⁷" in by["private complaint"]["citation"]
            assert by["appeal"]["url"].startswith("https://matsne.gov.ge/")
    assert "special_regime_warning" not in dc.calculate_deadline("civil_appeal", "2026-03-26")


def test_special_regime_warning_survives_a_failed_live_read(monkeypatch):
    dc = make_calc(monkeypatch)
    real = dc._article

    def partial(doc_id, article, part, as_of):
        if doc_id == APC and article.startswith("21^"):
            return {"error": "fixture: unavailable"}
        return real(doc_id, article, part, as_of)

    monkeypatch.setattr(dc, "_article", partial)
    sw = dc.get_deadline_rule("admin_court_appeal")["special_regime_warning"]
    assert "SHORTER" in sw["text_en"] and all("error" in i for i in sw["live_check"])


# ── mediation additional fee ────────────────────────────────────

def test_mediation_additional_fee_is_read_live(monkeypatch):
    fc, _ = make_fees(monkeypatch)
    res = fc.calculate_fee("court_mediation_claim", 10000)
    assert res["status"] == "computed" and res["amount_gel"] == 100.0
    add = res["additional_fee_if_mediation_fails"]
    assert add["percent"] == 2.0 and add["minimum_gel"] == 50.0
    assert add["amount_gel"] == 200.0 and add["total_if_mediation_fails_gel"] == 300.0
    assert any("NOT applied" in n for n in res["notes"])
    res = fc.calculate_fee("court_mediation_claim", 1000)  # 1% = 10 -> min 50; extra 2% = 20 -> min 50
    assert res["amount_gel"] == 50.0 and res["additional_fee_if_mediation_fails"]["amount_gel"] == 50.0
    assert res["additional_fee_if_mediation_fails"]["total_if_mediation_fails_gel"] == 100.0
    # ordinary claims have no such block
    assert "additional_fee_if_mediation_fails" not in fc.calculate_fee("claim_property", 10000)
    rule = fc.get_fee_rule("court_mediation_claim")
    assert rule["rule"]["additional_if_mediation_fails"] == {"percent": 2.0, "minimum": 50.0}


def test_mediation_additional_fee_not_computed_when_wording_changes(monkeypatch):
    body = FIX["29962|39|1"]["body"]
    marker = "თუ სასამართლო მედიაციის პროცესში"
    assert marker in body
    cut = body.index(marker)
    end = body.index(";", cut)
    changed = body[:cut] + "ახალი ფორმულირება." + body[end:]
    fc, _ = make_fees(monkeypatch, {"29962|39|1": changed})
    res = fc.calculate_fee("court_mediation_claim", 10000)
    assert res["status"] == "computed" and res["amount_gel"] == 100.0  # main fee unaffected
    add = res["additional_fee_if_mediation_fails"]
    assert add["status"] == "not_computed" and "reason" in add and "amount_gel" not in add
    # a sub-point with two candidate formulas is ambiguous -> None
    two = ("მედიაციის პროცესში დავა მხარეთა შეთანხმებით არ დასრულდა, დამატებით წარადგინოს დავის საგნის "
           "ღირებულების 2%-ის, მაგრამ არანაკლებ 50 ლარის; მედიაციის პროცესში დავა მხარეთა შეთანხმებით არ "
           "დასრულდა, დამატებით წარადგინოს დავის საგნის ღირებულების 3%-ის, მაგრამ არანაკლებ 80 ლარის")
    assert FeeCalculator._parse_mediation_extra(two) is None
    assert FeeCalculator._parse_mediation_extra("მედიაციის პროცესში") is None


# ── fees: numeric input ─────────────────────────────────────────

def test_fee_claim_value_must_be_a_finite_non_negative_number(monkeypatch):
    fc, _ = make_fees(monkeypatch)
    for bad in (float("nan"), float("inf"), float("-inf"), "nan", "inf", "-inf", "abc", "", [], {}, True, False, -1, "-5"):
        for fee_type in ("claim_property", "claim_non_property"):  # fixed amounts validate the input too
            res = fc.calculate_fee(fee_type, bad, "individual")
            assert "error" in res and "amount_gel" not in res and "status" not in res, (fee_type, bad)
            assert has_warning(res) and res["warning"]["en"] == state_fee.WARNING["en"]
    ok = fc.calculate_fee("claim_property", "20000")
    assert ok["status"] == "computed" and ok["amount_gel"] == 600.0
    assert fc.calculate_fee("claim_property", 0)["amount_gel"] == 100.0  # minimum
    assert fc.calculate_fee("claim_property")["status"] == "needs_input"
    # no overflow into a non-finite fee
    huge = fc.calculate_fee("claim_property", 1e308, "individual")
    assert huge["status"] == "computed" and math.isfinite(huge["amount_gel"]) and huge["amount_gel"] == 3000.0


def test_fee_known_amounts_and_administrative_flag(monkeypatch):
    fc, _ = make_fees(monkeypatch)
    assert fc.calculate_fee("claim_property", 50000)["amount_gel"] == 1500.0
    assert fc.calculate_fee("claim_property", 10_000_000, "legal_entity")["amount_gel"] == 5000.0
    assert fc.calculate_fee("appeal_non_property")["amount_gel"] == 150.0
    plain = fc.calculate_fee("claim_property", 1000)
    adm = fc.calculate_fee("claim_property", 1000, administrative=True)
    assert adm["amount_gel"] == plain["amount_gel"] == 100.0  # nothing from APC art. 9 is applied
    assert len(adm["related_norms"]) == len(plain["related_norms"]) + 1
    assert any("Administrative Procedure Code" in n["citation"] for n in adm["related_norms"])


# ── new procedures: extraction from the saved norm text ─────────

NEW_PROCEDURES = {
    # key: (value, unit, start 2026-03-26 -> expected last day)
    "civil_limitation_tort": (3, "years", "2029-03-26"),
    "civil_reopening_application": (1, "months", "2026-04-27"),            # 26 Apr is a Sunday
    "civil_reopening_echr_judgment": (3, "months", "2026-06-26"),
    "civil_reopening_un_committee_decision": (6, "months", "2026-09-28"),  # 26 Sep Sat, 27 Sun
    "arbitration_award_set_aside": (90, "days", "2026-06-24"),
    "tax_complaint_dispute_body": (30, "days", "2026-04-27"),               # 25 Apr Sat, 26 Sun
    "tax_appeal_revenue_service_decision": (20, "days", "2026-04-15"),
    "tax_appeal_disputes_council_decision": (20, "days", "2026-04-15"),
}


def test_new_procedures_extract_and_calculate(monkeypatch):
    dc = make_calc(monkeypatch)
    for key, (value, unit, end) in NEW_PROCEDURES.items():
        rule = dc.get_deadline_rule(key)
        assert rule["status"] == "extracted", (key, rule.get("reason"), rule.get("error"))
        assert rule["counting_rules_verified"] is True, key
        p = rule["period"]
        assert (p["value"], p["unit"]) == (value, unit), (key, p)
        assert p["quoted_sentence"] and rule["url"].startswith("https://matsne.gov.ge/")
        calc = dc.calculate_deadline(key, "2026-03-26")
        assert calc["status"] == "computed" and calc["end_date"] == end, (key, calc.get("end_date"), calc.get("reason"))
        assert has_warning(calc)


def test_new_procedures_are_listed_with_their_norm(monkeypatch):
    dc = make_calc(monkeypatch)
    listed = {p["procedure"]: p for p in dc.list_procedures()}
    assert listed["civil_limitation_tort"]["article"] == "1008" and listed["civil_limitation_tort"]["doc_id"] == CC
    assert listed["civil_reopening_application"]["article"] == "426" and listed["civil_reopening_application"]["part"] == 1
    assert listed["civil_reopening_echr_judgment"]["part"] == "2^1"
    assert listed["arbitration_award_set_aside"]["doc_id"] == ARB
    assert listed["tax_complaint_dispute_body"]["doc_id"] == TAX and listed["tax_complaint_dispute_body"]["part"] == 4
    assert listed["tax_appeal_revenue_service_decision"]["part"] == 1
    assert listed["tax_appeal_disputes_council_decision"]["part"] == 2
    assert not any(k in PROCEDURES and PROCEDURES[k].get("special_regime") for k in NEW_PROCEDURES)
    for p in PROCEDURES.values():  # no duration is stored anywhere
        assert not ({"value", "period", "days", "months", "years", "amount"} & set(p))


def test_near_selectors_pick_the_right_period_in_426_2_1(monkeypatch):
    dc = make_calc(monkeypatch)
    echr = dc.get_deadline_rule("civil_reopening_echr_judgment")["period"]
    un = dc.get_deadline_rule("civil_reopening_un_committee_decision")["period"]
    assert (echr["value"], un["value"]) == (3, 6)
    # without a selector the same part is ambiguous -> not extracted (never a guess)
    spec = dict(PROCEDURES["civil_reopening_echr_judgment"])
    spec.pop("near")
    text = dc._article(CPC, "426", "2^1", "")["body"]
    assert dc._extract(spec, text)["ok"] is False


def test_regime_tripwire_blocks_the_calculation(monkeypatch):
    # Tax Code art. 3(6) reworded -> the shift rule can no longer be verified
    fc, dc = make_fees(monkeypatch, {f"{TAX}|3|6": "ახალი წესი ვადების გადაადგილების შესახებ."})
    res = dc.calculate_deadline("tax_complaint_dispute_body", "2026-03-26")
    assert res["status"] == "not_computed" and "end_date" not in res
    assert any(not r["verified"] for r in res["counting_rules"])
    # CrPC 86(2) reworded -> criminal deadlines stop too
    _, dc = make_fees(monkeypatch, {f"{CRPC}|86|2": "სხვა ტექსტი."})
    assert dc.calculate_deadline("criminal_appeal", "2026-03-26")["status"] == "not_computed"


def test_period_extraction_ambiguity_is_not_guessed(monkeypatch):
    # two different periods in one part and no selector
    dc = make_calc(monkeypatch, {f"{TAX}|305|1": "1. გასაჩივრება 20 დღის ვადაში, ხოლო სასამართლოში 30 დღის ვადაში."})
    res = dc.calculate_deadline("tax_appeal_revenue_service_decision", "2026-03-26")
    assert res["status"] == "not_computed" and "ambiguous" in res["reason"] and "end_date" not in res


# ── caching ─────────────────────────────────────────────────────

def test_article_cache_never_stores_errors_and_expires_current_text(monkeypatch):
    dc = DeadlineCalculator()
    answers = [{"error": "HTTP 503"},
               {"text": "მუხლი 1. x\n14 დღე", "part_text": None, "url": "u", "version_date": "v", "publication": 1}]
    seen = []

    def fake_get_article(article, doc_id=0, part=None, as_of_date="", **kw):
        seen.append(as_of_date)
        return dict(answers[min(len(seen) - 1, 1)])

    monkeypatch.setattr(dc.api, "get_article", fake_get_article)
    assert "error" in dc._article(CPC, "1", None, "")
    ok = dc._article(CPC, "1", None, "")  # retried, not served from a cached failure
    assert "error" not in ok and ok["body"] == "14 დღე" and len(seen) == 2
    dc._article(CPC, "1", None, "")  # now cached
    assert len(seen) == 2
    monkeypatch.setattr(deadlines, "_CURRENT_TTL", -1.0)  # expired: current text is re-read
    dc._article(CPC, "1", None, "")
    assert len(seen) == 3
    dc._article(CPC, "1", None, "2020-01-01")  # a dated version never expires
    dc._article(CPC, "1", None, "2020-01-01")
    assert len(seen) == 4


# ── small guards ────────────────────────────────────────────────

def test_cite_renders_superscripts_in_articles_and_parts():
    assert "მუხლი 426, ნაწილი 2¹" in DeadlineCalculator._cite(CPC, "426", "2^1")
    assert "მუხლი 259¹" in DeadlineCalculator._cite(CPC, "259^1", 1)
    assert "ნაწილი" not in DeadlineCalculator._cite(CC, "1008", None)


def test_calculate_deadline_start_date_is_required_and_bounded(monkeypatch):
    dc = make_calc(monkeypatch)
    for bad in ("", None, "1850-01-01", "2150-01-01", "2026-13-01", "26"):
        res = dc.calculate_deadline("civil_appeal", bad)
        assert "error" in res and has_warning(res), bad


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _harness import run
    run(globals())
