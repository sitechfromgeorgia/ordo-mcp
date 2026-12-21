"""Offline tests for fiscal_budget_api.py (fiscal.ge open budget data + MOF budget XLSX).

Every test feeds a synthetic fixture (tests/fixtures/budget/) or an inline stub through the
transport (`_http`) — no network I/O. Fixtures are synthetic: invented UUIDs and small made-up
amounts with the live JSON/CSV/HTML/XLSX structure kept; one synthetic 11-digit sequence
(12345678901) checks scrubbing. Run from the repo root:

    uv run python tests/test_fiscal_budget.py
    uvx pytest -q tests/test_fiscal_budget.py
"""

import json
import re
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fiscal_budget_api as fb  # noqa: E402
from fiscal_budget_api import (BudgetParseError, FISCAL_WARNING, MOF_WARNING,  # noqa: E402
                               FiscalBudgetAPI, MofBudgetAPI, parse_mof_file_list,
                               parse_mof_xlsx)

FX = Path(__file__).resolve().parent / "fixtures" / "budget"

CAT_URL = "https://fiscal.ge/downloads/data/catalogue.json"
NAT_URL = "https://fiscal.ge/downloads/data/national-expenditure.json"
MIN_URL = "https://fiscal.ge/downloads/data/ministries.json"
CSV_URL = "https://fiscal.ge/downloads/data/municipal-expenditure.csv"
LIST79 = "https://mof.ge/ka/FileList/List?page=1&id=79"
LIST82 = "https://mof.ge/ka/FileList/List?page=1&id=82"
URL1 = ("https://mof.ge/files/download/1.%20%E1%83%90%E1%83%A4%E1%83%AE%E1%83%90"
        "%E1%83%96%E1%83%94%E1%83%97%E1%83%98%E1%83%A1%20%E1%83%90.%E1%83%A0..xlsx/"
        "11111111-1111-1111-1111-111111111111")
URL2 = ("https://mof.ge/files/download/2.%20%E1%83%90%E1%83%AD%E1%83%90%E1%83%A0%E1%83%98"
        "%E1%83%A1.xlsx/22222222-2222-2222-2222-222222222222")
URL3 = ("https://mof.ge/files/download/3.%20%E1%83%97%E1%83%91%E1%83%98%E1%83%9A%E1%83%98"
        "%E1%83%A1%E1%83%98.xlsx/33333333-3333-3333-3333-333333333333")
URL4 = ("https://mof.ge/files/download/5.%20%E1%83%91%E1%83%90%E1%83%97%E1%83%A3%E1%83%9B"
        "%E1%83%98.xlsx/44444444-4444-4444-4444-444444444444")
FURL2025 = ("https://mof.ge/files/download/2025%20%E1%83%AC%E1%83%94%E1%83%9A%E1%83%98.xlsx/"
            "55555555-5555-5555-5555-555555555555")
FURL2024 = ("https://mof.ge/files/download/2024%20%E1%83%AC%E1%83%94%E1%83%9A%E1%83%98.xlsx/"
            "66666666-6666-6666-6666-666666666666")
FURL2020 = ("https://mof.ge/files/download/2020%20%E1%83%AC%E1%83%94%E1%83%9A%E1%83%98.xlsx/"
            "77777777-7777-7777-7777-777777777777")

_PN = re.compile(r"(?<!\d)\d{11}(?!\d)")


def _string_leaves(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _string_leaves(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _string_leaves(v)


def assert_no_pn_strings(obj):
    for s in _string_leaves(obj):
        assert not _PN.search(s), s


def fx(name: str) -> str:
    return (FX / name).read_text(encoding="utf-8")


def fxb(name: str) -> bytes:
    return (FX / name).read_bytes()


def ok_bytes(body, headers=None, status=200):
    return {"status": status, "headers": headers or {}, "body": body}


def ok_text(text, status=200):
    return {"status": status, "headers": {}, "body": text}


def err(code, status=None, message="stub failure"):
    return {"error": message, "error_code": code, "status": status}


def has(substr):
    return lambda url: substr in url


def has_suffix(suffix):
    return lambda url: url.endswith(suffix)


def api_with(monkeypatch, cls, routes):
    """Fresh API whose _http is a routed stub; returns (api, calls)."""
    api = cls(rate_limit=0)
    calls = []

    def fake(url, **kw):
        calls.append({"url": url, **kw})
        for pred, resp in routes:
            if pred(url):
                return resp(url, kw) if callable(resp) else resp
        raise AssertionError(f"unexpected request {url}")

    monkeypatch.setattr(api, "_http", fake)
    return api, calls


def fiscal_routes(overrides=None, include=None):
    overrides = overrides or {}
    specs = {
        "catalogue.json": "catalogue.json",
        "national-expenditure.json": "national_expenditure.json",
        "ministries.json": "ministries.json",
        "municipal-expenditure.csv": "municipal_expenditure.csv",
    }
    out = []
    for suffix, fname in specs.items():
        if include is not None and suffix not in include:
            continue
        resp = overrides.get(suffix)
        if resp is None:
            resp = ok_bytes(fxb(fname))
        out.append((has_suffix(suffix), resp))
    return out


def mof_list_routes():
    return [
        (has("id=79"), ok_text(fx("mof_municipal_list.html"))),
        (has("id=82"), ok_text(fx("mof_functional_list.html"))),
    ]


def mof_xlsx_route(body=None, ctype="application/vnd.openxmlformats-officedocument."
                   "spreadsheetml.sheet", headers=None, status=200):
    hdrs = {"Content-Type": ctype} if ctype else {}
    if headers:
        hdrs.update(headers)
    payload = body if body is not None else fxb("municipal_budget_synthetic.xlsx")

    def route(url, kw):
        return ok_bytes(payload, headers=hdrs, status=status)
    return route


def expire_cache(api):
    for k, v in list(api._cache.items()):
        api._cache[k] = (0.0, v[1])


# ── Fiscal.ge: dataset_info ─────────────────────────────────────

def test_fiscal_dataset_info_metadata_urls_exclusions(monkeypatch):
    api, calls = api_with(monkeypatch, FiscalBudgetAPI,
                          fiscal_routes(include=["catalogue.json"]))
    res = api.dataset_info()
    assert "error" not in res and res["warning"] == FISCAL_WARNING
    assert res["publisher"] == "Fiscal.ge"
    assert res["licence"] == "CC BY 4.0"
    assert res["licence_url"] == "https://creativecommons.org/licenses/by/4.0/"
    assert res["attribution"] == "Fiscal.ge, CC BY 4.0"
    assert res["generated_at"] == "2026-12-18T08:13:08.420Z"
    assert res["schema_version"] == "1.8.0"
    assert res["catalogue_url"] == CAT_URL
    assert res["downloads_url"] == "https://fiscal.ge/downloads/data/"
    assert res["missing_wrapped_datasets"] == []
    by_id = {d["dataset_id"]: d for d in res["datasets"]}
    assert list(by_id) == ["national-expenditure", "ministries", "municipal-expenditure"]
    assert by_id["national-expenditure"]["urls"] == {"json": NAT_URL}
    assert by_id["national-expenditure"]["series_count"] == 4
    assert by_id["ministries"]["urls"] == {"json": MIN_URL}
    assert by_id["municipal-expenditure"]["urls"]["csv"] == CSV_URL
    assert by_id["municipal-expenditure"]["urls"]["json"].endswith("municipal-expenditure.json")
    assert by_id["municipal-expenditure"]["entity_count"] == 5
    assert by_id["municipal-expenditure"]["series_count"] == 4
    assert by_id["municipal-expenditure"]["exclusions_codes"] == ["05", "42", "43", "46", "64"]
    assert [e["entity_id"] for e in res["exclusions"]] == ["05", "42", "43", "46", "64"]
    assert "not territorially attributable" in res["exclusions"][0]["reason_en"]
    assert "monthly/quarterly" in by_id["municipal-expenditure"]["coverage_note"]
    assert len(calls) == 1 and calls[0]["url"] == CAT_URL
    assert calls[0].get("binary") is True and calls[0].get("max_bytes") == 6 * 1024 * 1024
    assert_no_pn_strings(res)


def test_fiscal_dataset_info_cache_and_refresh(monkeypatch):
    api, calls = api_with(monkeypatch, FiscalBudgetAPI,
                          fiscal_routes(include=["catalogue.json"]))
    api.dataset_info()
    api.dataset_info()
    assert len(calls) == 1
    expire_cache(api)
    api.dataset_info()
    assert len(calls) == 2


def test_fiscal_dataset_info_malformed_and_errors(monkeypatch):
    for body in (b"{not json", b"[1,2,3]", b'{"x": 1}'):
        api, _ = api_with(monkeypatch, FiscalBudgetAPI,
                          [(lambda u: u == CAT_URL, ok_bytes(body))])
        res = api.dataset_info()
        assert "error" in res and res["error_code"] == "layout_changed"
        assert res["source_url"] == CAT_URL and res["warning"] == FISCAL_WARNING

    api, _ = api_with(monkeypatch, FiscalBudgetAPI,
                      [(lambda u: u == CAT_URL, err("network_error"))])
    res = api.dataset_info()
    assert res["error_code"] == "network_error" and res["source_url"] == CAT_URL

    api, _ = api_with(monkeypatch, FiscalBudgetAPI,
                      [(lambda u: u == CAT_URL, err("not_found", 404))])
    res = api.dataset_info()
    assert res["error_code"] == "not_found" and res["status"] == 404

    api, _ = api_with(monkeypatch, FiscalBudgetAPI,
                      [(lambda u: u == CAT_URL, err("too_large", 200))])
    res = api.dataset_info()
    assert res["error_code"] == "too_large"

    # valid JSON but none of the wrapped datasets
    cat = json.loads(fx("catalogue.json"))
    cat["datasets"] = [cat["datasets"][0]]
    api, _ = api_with(monkeypatch, FiscalBudgetAPI,
                      [(lambda u: u == CAT_URL,
                        ok_bytes(json.dumps(cat).encode("utf-8")))])
    res = api.dataset_info()
    assert res["error_code"] == "layout_changed"
    assert res["available_datasets"] == ["unrelated-topic"]


# ── Fiscal.ge: national_expenditure ─────────────────────────────

def test_fiscal_national_filters_totals_and_truncation(monkeypatch):
    api, calls = api_with(monkeypatch, FiscalBudgetAPI,
                          fiscal_routes(include=["national-expenditure.json"]))
    res = api.national_expenditure()
    assert "error" not in res and res["warning"] == FISCAL_WARNING
    assert res["dataset"] == "national-expenditure" and res["source_url"] == NAT_URL
    assert res["licence"] == "CC BY 4.0" and res["attribution"] == "Fiscal.ge, CC BY 4.0"
    assert res["generated_at"] == "2026-12-18T08:13:08.420Z"
    assert res["total"] == 12 and res["returned"] == 12 and res["limit"] == 200
    assert res["offset"] == 0 and res["has_more"] is False and res["next_offset"] is None
    assert res["applied"] == {"year": None, "category": None}
    assert res["available_years"] == [2024, 2025, 2026]
    assert res["unit"] == "GEL" and "GEL" in res["unit_note"]
    assert len(res["source_reviews"]) == 3
    assert res["source_reviews"][-1] == {"source_id": "source.test_2026",
                                        "last_reviewed_at": "2026-12-10"}
    assert res["notice_en"].startswith("This file contains totals")
    assert res["rows"][0]["value"] == 20000000000  # numeric 11-digit GEL amount not scrubbed
    assert res["rows"][0]["basis"] == "actual"
    assert calls[0]["url"] == NAT_URL and calls[0]["max_bytes"] == 2 * 1024 * 1024

    y = api.national_expenditure(year=2025)
    assert y["total"] == 4 and {r["year"] for r in y["rows"]} == {2025}
    assert y["applied"] == {"year": 2025, "category": None}

    for cat_filter in ("education", "Education", "განათლება", "spending.education"):
        c = api.national_expenditure(category=cat_filter)
        assert c["total"] == 3
        assert {r["seriesId"] for r in c["rows"]} == {"spending.education"}

    combo = api.national_expenditure(year="2025", category="Education")
    assert combo["total"] == 1 and combo["returned"] == 1
    assert combo["rows"][0]["value"] == 1600000000
    assert combo["rows"][0]["basis"] == "actual"

    planned = api.national_expenditure(year=2026, category="health")
    assert planned["total"] == 1 and planned["rows"][0]["basis"] == "planned"

    none_year = api.national_expenditure(year=2020)
    assert none_year["total"] == 0 and none_year["rows"] == []
    assert none_year["has_more"] is False and none_year["next_offset"] is None
    assert none_year["available_years"] == [2024, 2025, 2026]

    p1 = api.national_expenditure(limit=2)
    assert p1["total"] == 12 and p1["returned"] == 2 and p1["has_more"] is True
    assert p1["next_offset"] == 2
    p2 = api.national_expenditure(limit=2, offset=10)
    assert p2["returned"] == 2 and p2["has_more"] is False and p2["next_offset"] is None
    p3 = api.national_expenditure(offset=20)
    assert p3["returned"] == 0 and p3["total"] == 12 and p3["has_more"] is False

    # every call above came from the one cached download
    assert len(calls) == 1


def test_fiscal_national_bad_inputs_and_errors(monkeypatch):
    api, calls = api_with(monkeypatch, FiscalBudgetAPI,
                          fiscal_routes(include=["national-expenditure.json"]))
    for bad in (0, 2001, -1, True, "10"):
        r = api.national_expenditure(limit=bad)
        assert r["error_code"] == "bad_input" and "limit" in r["error"]
    for bad in (-1, "0", False, 1.5):
        r = api.national_expenditure(offset=bad)
        assert r["error_code"] == "bad_input" and "offset" in r["error"]
    for bad in ("abc", "99", 1899, 2101, True):
        r = api.national_expenditure(year=bad)
        assert r["error_code"] == "bad_input" and "year" in r["error"]
    r = api.national_expenditure(category=["education"])
    assert r["error_code"] == "bad_input" and "category" in r["error"]
    assert calls == []  # validation happens before any download

    for body in (b"{bad", b'{"observations": "nope"}',
                 b'{"observations": [{"year": 2025}]}'):
        api, _ = api_with(monkeypatch, FiscalBudgetAPI,
                          [(lambda u: u == NAT_URL, ok_bytes(body))])
        res = api.national_expenditure()
        assert res["error_code"] == "layout_changed" and res["source_url"] == NAT_URL

    for code, status in (("not_found", 404), ("http_error", 500), ("network_error", None)):
        api, _ = api_with(monkeypatch, FiscalBudgetAPI,
                          [(lambda u: u == NAT_URL, err(code, status))])
        res = api.national_expenditure()
        assert res["error_code"] == code and res["source_url"] == NAT_URL


def test_fiscal_national_scrubs_eleven_digit_strings_not_numbers(monkeypatch):
    data = json.loads(fx("national_expenditure.json"))
    data["observations"][0]["seriesLabelEn"] = "Synthetic label 12345678901"
    data["observations"][0]["value"] = 12345678901
    api, _ = api_with(monkeypatch, FiscalBudgetAPI,
                      [(lambda u: u == NAT_URL,
                        ok_bytes(json.dumps(data).encode("utf-8")))])
    res = api.national_expenditure(year=2024, limit=1)
    assert res["rows"][0]["seriesLabelEn"] == "Synthetic label [withheld]"
    assert res["rows"][0]["value"] == 12345678901
    assert_no_pn_strings(res)


def test_scrub_helper_handles_nested_containers():
    payload = {"label": "ID 12345678901 here", "number": 12345678901,
               "list": ["x 12 345 678 901 y", {"nested": "12345678901"}]}
    out = fb._scrub(payload)
    assert out["label"] == "ID [withheld] here"
    assert out["number"] == 12345678901
    assert out["list"][0] == "x [withheld] y"
    assert out["list"][1]["nested"] == "[withheld]"


# ── Fiscal.ge: ministries ───────────────────────────────────────

def test_fiscal_ministries_filters_summary_and_series_metadata(monkeypatch):
    api, calls = api_with(monkeypatch, FiscalBudgetAPI,
                          fiscal_routes(include=["ministries.json"]))
    res = api.ministries()
    assert "error" not in res and res["warning"] == FISCAL_WARNING
    assert res["source_url"] == MIN_URL and res["licence"] == "CC BY 4.0"
    assert res["total"] == 10 and res["returned"] == 10
    assert res["applied"] == {"year": None, "query": None, "programme": None}
    assert res["summary"]["matched_observations"] == 10
    assert res["summary"]["matched_series"] == 5
    assert res["summary"]["by_level"] == {"total": 2, "admin_category": 4,
                                         "major_program": 4}
    assert res["summary"]["years"] == [2025, 2026]
    assert res["available_years"] == [2025, 2026]
    by_id = {s["series_id"]: s for s in res["series"]}
    assert len(by_id) == 5
    assert by_id["admin_program.09_01.f5bec61a"]["level"] == "major_program"
    assert by_id["admin_program.09_01.f5bec61a"]["parent_series_id"] == \
        "admin_spending.other_costs"
    assert by_id["admin_spending.total"]["availability"] == "calculated_total"
    assert by_id["admin_program.57_04.0a3e2d38"]["label_en"] == \
        "Transfers to autonomous republics and municipalities"
    assert res["notice_en"].startswith("This file contains totals")
    assert len(res["caveats"]) == 2
    assert res["rows"][0]["value"] == 22000000000
    assert len(res["source_reviews"]) == 2

    y = api.ministries(year=2025)
    assert y["total"] == 5
    assert y["summary"]["by_level"] == {"total": 1, "admin_category": 2,
                                        "major_program": 2}
    assert y["summary"]["years"] == [2025]
    assert y["available_years"] == [2025, 2026]
    assert {r["year"] for r in y["rows"]} == {2025}

    q = api.ministries(query="education")
    assert q["total"] == 2 and q["summary"]["matched_series"] == 1
    assert {r["seriesId"] for r in q["rows"]} == {"admin_spending.education_science_youth"}
    q2 = api.ministries(query="განათლება")
    assert q2["total"] == 2
    q3 = api.ministries(query="courts")
    assert q3["total"] == 2
    assert {r["level"] for r in q3["rows"]} == {"major_program"}

    p = api.ministries(programme="09_01")
    assert p["total"] == 2 and p["summary"]["matched_series"] == 1
    assert {r["seriesId"] for r in p["rows"]} == {"admin_program.09_01.f5bec61a"}
    assert {r["level"] for r in p["rows"]} == {"major_program"}
    assert p["series"][0]["parent_series_id"] == "admin_spending.other_costs"
    p2 = api.ministries(programme="საერთო")
    assert p2["total"] == 2
    p3 = api.ministries(programme="transfers")
    assert p3["total"] == 2
    assert {r["seriesId"] for r in p3["rows"]} == {"admin_program.57_04.0a3e2d38"}
    p4 = api.ministries(programme="education")
    assert p4["total"] == 0 and p4["rows"] == []  # major_program rows only

    combo = api.ministries(year=2026, query="courts")
    assert combo["total"] == 1 and combo["rows"][0]["basis"] == "planned"

    page = api.ministries(limit=3, offset=2)
    assert page["total"] == 10 and page["returned"] == 3
    assert page["has_more"] is True and page["next_offset"] == 5
    assert len(calls) == 1


def test_fiscal_ministries_bad_inputs_and_errors(monkeypatch):
    api, calls = api_with(monkeypatch, FiscalBudgetAPI,
                          fiscal_routes(include=["ministries.json"]))
    assert api.ministries(limit=0)["error_code"] == "bad_input"
    assert api.ministries(offset=-1)["error_code"] == "bad_input"
    assert api.ministries(year="x")["error_code"] == "bad_input"
    assert api.ministries(query=["x"])["error_code"] == "bad_input"
    assert api.ministries(programme={"x": 1})["error_code"] == "bad_input"
    assert calls == []

    api, _ = api_with(monkeypatch, FiscalBudgetAPI,
                      [(lambda u: u == MIN_URL, ok_bytes(b"not-json"))])
    assert api.ministries()["error_code"] == "layout_changed"

    api, _ = api_with(monkeypatch, FiscalBudgetAPI,
                      [(lambda u: u == MIN_URL, err("network_error"))])
    res = api.ministries()
    assert res["error_code"] == "network_error" and res["source_url"] == MIN_URL


# ── Fiscal.ge: municipal_expenditure ───────────────────────────

def test_fiscal_municipal_filters_totals_and_coverage(monkeypatch):
    api, calls = api_with(monkeypatch, FiscalBudgetAPI,
                          fiscal_routes(include=["municipal-expenditure.csv",
                                                 "catalogue.json"]))
    res = api.municipal_expenditure()
    assert "error" not in res and res["warning"] == FISCAL_WARNING
    assert res["dataset"] == "municipal-expenditure"
    assert res["source_url"] == CSV_URL
    assert res["source_urls"]["csv"] == CSV_URL
    assert res["source_urls"]["json"].endswith("municipal-expenditure.json")
    assert res["licence"] == "CC BY 4.0" and res["generated_at"] == \
        "2026-12-18T08:13:08.420Z"
    assert res["applied"] == {"entity": None, "year": None, "category": None,
                              "functional_code": None, "basis": None}
    assert res["total"] == 13 and res["returned"] == 13
    assert res["available_years"] == [2015, 2024, 2025]
    assert res["coverage"]["entity_count"] == 4
    assert res["coverage"]["row_count"] == 13
    assert res["coverage"]["catalogue_entity_count"] == 5
    assert res["coverage"]["basis"] == ["actual"]
    assert res["coverage"]["row_types"] == ["function", "total"]
    assert res["totals"]["scope"] == "all matched rows before limit/offset"
    assert res["totals"]["matched_rows"] == 13
    assert res["totals"]["sum_amount_gel"] == 8651.5
    assert res["totals"]["by_row_type"] == {"function": 4075.75, "total": 4575.75}
    assert "do not add" in res["totals"]["note"].lower()
    assert [e["entity_id"] for e in res["exclusions"]] == ["05", "42", "43", "46", "64"]
    assert "05/42/43/46/64" in res["limitations"][2]
    assert "no monthly or quarterly" in res["limitations"][0]
    row = res["rows"][0]
    assert list(row.keys())[:8] == ["year", "entity_id", "row_type", "category_id",
                                    "functional_code", "amount_gel", "basis", "source_id"]
    assert row["year"] == 2025 and row["entity_id"] == "04"
    assert row["row_type"] == "function" and row["category_id"] == "municipal.education"
    assert row["functional_code"] == "7.9" and row["amount_gel"] == 900.5
    assert row["basis"] == "actual" and row["source_id"] == "source.municipal_test"
    assert row["entity_label_en"] == "Tbilisi" and row["entity_label_ka"] == "თბილისი"
    assert row["entity_slug"] == "tbilisi"
    assert row["category_label_en"] == "Education"
    assert row["category_label_ka"] == "განათლება"

    # entity name / Georgian name / id / numeric id / slug
    for selector in ("Tbilisi", "თბილისი", "04", 4, "tbil"):
        r = api.municipal_expenditure(entity=selector)
        assert r["total"] == 6, selector
        assert {x["entity_id"] for x in r["rows"]} == {"04"}
    b = api.municipal_expenditure(entity="Batumi")
    assert b["total"] == 3 and {x["entity_id"] for x in b["rows"]} == {"06"}
    assert b["totals"]["sum_amount_gel"] == 650.5
    assert api.municipal_expenditure(entity="ბათუმი")["total"] == 3
    assert api.municipal_expenditure(entity="Kobuleti")["total"] == 2
    c = api.municipal_expenditure(entity="Georgia")
    assert c["total"] == 2 and {x["entity_id"] for x in c["rows"]} == {"country.georgia"}
    z = api.municipal_expenditure(entity="nowhere")
    assert z["total"] == 0 and z["rows"] == [] and z["totals"]["sum_amount_gel"] == 0
    assert z["totals"]["by_row_type"] == {}

    # year, category text/id/label, functional code, basis
    assert api.municipal_expenditure(year="2025")["total"] == 9
    assert api.municipal_expenditure(year=2025)["total"] == 9
    for cf in ("education", "Education", "განათლება", "municipal.education"):
        r = api.municipal_expenditure(category=cf)
        assert r["total"] == 5, cf
        assert {x["category_id"] for x in r["rows"]} == {"municipal.education"}
    assert api.municipal_expenditure(category="health")["total"] == 2
    total_cat = api.municipal_expenditure(category="total")
    assert total_cat["total"] == 5
    assert {x["row_type"] for x in total_cat["rows"]} == {"total"}
    fc = api.municipal_expenditure(functional_code="7.9")
    assert fc["total"] == 5
    assert api.municipal_expenditure(basis="actual")["total"] == 13
    assert api.municipal_expenditure(basis="planned")["total"] == 0

    # combined filter and totals before pagination
    combo = api.municipal_expenditure(entity="Tbilisi", year=2025)
    assert combo["total"] == 4 and combo["returned"] == 4
    assert combo["totals"]["matched_rows"] == 4
    assert combo["totals"]["sum_amount_gel"] == 2801.0
    assert combo["totals"]["by_row_type"] == {"function": 1400.5, "total": 1400.5}
    assert combo["applied"] == {"entity": "Tbilisi", "year": 2025, "category": None,
                                "functional_code": None, "basis": None}
    combo2 = api.municipal_expenditure(entity="Tbilisi", year=2025, category="education")
    assert combo2["total"] == 1 and combo2["rows"][0]["amount_gel"] == 900.5

    # pagination
    p = api.municipal_expenditure(year=2025, limit=2)
    assert p["total"] == 9 and p["returned"] == 2 and p["has_more"] is True
    assert p["next_offset"] == 2
    assert [(r["entity_id"], r["category_id"]) for r in p["rows"]] == [
        ("04", "municipal.education"), ("04", "municipal.health")]
    # totals describe all matched rows, not just the page
    assert p["totals"]["matched_rows"] == 9
    p2 = api.municipal_expenditure(year=2025, limit=2, offset=8)
    assert p2["returned"] == 1 and p2["has_more"] is False and p2["next_offset"] is None

    # only two downloads (CSV + catalogue), all cached
    assert len(calls) == 2
    assert {c["url"] for c in calls} == {CSV_URL, CAT_URL}


def test_fiscal_municipal_errors_layout_bad_inputs(monkeypatch):
    api, calls = api_with(monkeypatch, FiscalBudgetAPI,
                          fiscal_routes(include=["municipal-expenditure.csv",
                                                 "catalogue.json"]))
    assert api.municipal_expenditure(limit=0)["error_code"] == "bad_input"
    assert api.municipal_expenditure(limit=2001)["error_code"] == "bad_input"
    assert api.municipal_expenditure(offset=-1)["error_code"] == "bad_input"
    assert api.municipal_expenditure(year="bad")["error_code"] == "bad_input"
    assert api.municipal_expenditure(entity=["Tbilisi"])["error_code"] == "bad_input"
    assert api.municipal_expenditure(category={"x": 1})["error_code"] == "bad_input"
    assert api.municipal_expenditure(functional_code=True)["error_code"] == "bad_input"
    assert api.municipal_expenditure(basis=[])["error_code"] == "bad_input"
    assert calls == []

    # CSV layout changes
    bad_csv = [
        "year,entity_id,row_type\n2025,04,function\n",
        "year,entity_id,row_type,category_id,functional_code,amount_gel,basis,source_id\n"
        "2025,04,function,municipal.education,7.9,not-a-number,actual,source.x\n",
        "year,entity_id,row_type,category_id,functional_code,amount_gel,basis,source_id\n"
        "2025,04,function,municipal.education,7.9,10.5,actual\n",
        "year,entity_id,row_type,category_id,functional_code,amount_gel,basis,source_id\n",
        b"\xff\xfe\x00bad",
    ]
    for raw in bad_csv:
        data = raw if isinstance(raw, bytes) else raw.encode("utf-8")
        api, _ = api_with(monkeypatch, FiscalBudgetAPI,
                          [(lambda u: u == CSV_URL, ok_bytes(data))])
        res = api.municipal_expenditure()
        assert res["error_code"] == "layout_changed", raw
        assert res["source_url"] == CSV_URL

    # malformed catalogue after a valid CSV
    api, _ = api_with(monkeypatch, FiscalBudgetAPI, [
        (lambda u: u == CSV_URL, ok_bytes(fxb("municipal_expenditure.csv"))),
        (lambda u: u == CAT_URL, ok_bytes(b"{bad json")),
    ])
    assert api.municipal_expenditure()["error_code"] == "layout_changed"

    # transport errors
    for code, status in (("not_found", 404), ("blocked", 403), ("http_error", 500),
                         ("network_error", None), ("too_large", 200)):
        api, _ = api_with(monkeypatch, FiscalBudgetAPI,
                          [(lambda u: u == CSV_URL, err(code, status))])
        res = api.municipal_expenditure()
        assert res["error_code"] == code and res["source_url"] == CSV_URL


# ── transport (_BudgetBase._http, not stubbed) ──────────────────

class FakeResp:
    def __init__(self, body, status=200, headers=None):
        self._body = body
        self.status = status
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        return self._body if n is None or n < 0 else self._body[:n]


def test_transport_http_status_retries_and_error_codes(monkeypatch):
    api = FiscalBudgetAPI(rate_limit=0)
    monkeypatch.setattr(fb.time, "sleep", lambda s: None)
    seen = []

    def fake_urlopen(req, timeout=0):
        seen.append(req.full_url)
        if "503-then-ok" in req.full_url:
            if seen.count(req.full_url) == 1:
                raise urllib.error.HTTPError(req.full_url, 503, "Unavailable", None, None)
            return FakeResp(b"ok", 200, {})
        if req.full_url.endswith("/ok"):
            return FakeResp(b"hello", 200, {"Content-Type": "text/plain"})
        if "404" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", None, None)
        if "403" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", None, None)
        if "500" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 500, "Error", None, None)
        if "neterr" in req.full_url:
            raise TimeoutError("timed out")
        raise AssertionError(req.full_url)

    monkeypatch.setattr(fb.urllib.request, "urlopen", fake_urlopen)
    ok = api._http("https://example.test/ok", retries=0)
    assert ok["status"] == 200 and ok["body"] == "hello" and ok["headers"]["Content-Type"]

    r404 = api._http("https://example.test/404", retries=2)
    assert r404["error_code"] == "not_found" and r404["status"] == 404
    assert len([u for u in seen if u.endswith("/404")]) == 1  # definitive 4xx not retried
    r403 = api._http("https://example.test/403", retries=2)
    assert r403["error_code"] == "blocked" and r403["status"] == 403
    r500 = api._http("https://example.test/500", retries=2)
    assert r500["error_code"] == "http_error" and r500["status"] == 500
    assert len([u for u in seen if u.endswith("/500")]) == 1

    r503 = api._http("https://example.test/503-then-ok", retries=1)
    assert r503["status"] == 200 and r503["body"] == "ok"
    assert len([u for u in seen if u.endswith("/503-then-ok")]) == 2
    rnet = api._http("https://example.test/neterr", retries=1)
    assert rnet["error_code"] == "network_error" and rnet["status"] is None
    assert len([u for u in seen if u.endswith("/neterr")]) == 2


def test_transport_binary_caps_head_and_text_limit(monkeypatch):
    api = FiscalBudgetAPI(rate_limit=0)

    def fake_urlopen(req, timeout=0):
        if "cl-big" in req.full_url:
            return FakeResp(b"x", 200, {"Content-Length": "999"})
        if "stream-big" in req.full_url:
            return FakeResp(b"0123456789", 200, {})
        if "small" in req.full_url:
            return FakeResp(b"1234", 200, {"Content-Length": "4"})
        if "text-big" in req.full_url:
            return FakeResp(b"0123456789", 200, {})
        return FakeResp(b"1234", 200, {})

    monkeypatch.setattr(fb.urllib.request, "urlopen", fake_urlopen)
    cap = api._http("https://example.test/cl-big", binary=True, max_bytes=5)
    assert cap["error_code"] == "too_large" and "too large" in cap["error"]
    cap2 = api._http("https://example.test/stream-big", binary=True, max_bytes=5, retries=0)
    assert cap2["error_code"] == "too_large" and "exceeded" in cap2["error"]
    small = api._http("https://example.test/small", binary=True, max_bytes=5)
    assert small["body"] == b"1234" and small["status"] == 200
    tcap = api._http("https://example.test/text-big", max_bytes=5)
    assert tcap["error_code"] == "too_large"
    head = api._http("https://example.test/small", method="HEAD")
    assert head["body"] == "" and head["status"] == 200
    headb = api._http("https://example.test/small", method="HEAD", binary=True)
    assert headb["body"] == b""


# ── Ministry of Finance: list pages ─────────────────────────────

def test_mof_municipal_budget_list_dedupe_no_downloads_and_cache(monkeypatch):
    api, calls = api_with(monkeypatch, MofBudgetAPI,
                          [(lambda u: u == LIST79, ok_text(fx("mof_municipal_list.html")))])
    res = api.municipal_budget_list()
    assert "error" not in res and res["warning"] == MOF_WARNING
    assert res["dataset"] == "municipal_budget_files"
    assert res["source_url"] == LIST79
    assert res["page_url"] == "https://mof.ge/ka/fl/avtonomiuri_respublikebis_da_munitsipalitetebis_biujeti"
    assert res["total"] == 4 and res["deduplicated"] is True
    assert res["downloads_performed"] == 0
    assert [i["index"] for i in res["items"]] == [1, 2, 3, 4]
    assert [i["name"] for i in res["items"]] == [
        "აფხაზეთის ავტონომიური რესპუბლიკა",
        "აჭარის ავტონომიური რესპუბლიკა",  # from img alt: no text in the first anchor
        "ქალაქ თბილისის მუნიციპალიტეტი",
        "ქალაქ ბათუმის მუნიციპალიტეტი",
    ]
    assert [i["file"] for i in res["items"]] == [
        "1. აფხაზეთის ა.რ..xlsx", "2. აჭარის.xlsx",
        "3. თბილისი.xlsx", "5. ბათუმი.xlsx",
    ]
    assert [i["url"] for i in res["items"]] == [URL1, URL2, URL3, URL4]
    assert "linked twice" in res["note"]
    assert res["source_note"] and "no explicit open licence" in res["source_note"]
    assert len(calls) == 1 and calls[0]["url"] == LIST79
    assert calls[0].get("binary") is False and calls[0].get("max_bytes") == 5 * 1024 * 1024
    assert not any("/files/download/" in c["url"] for c in calls)

    api.municipal_budget_list()
    assert len(calls) == 1  # cached list
    expire_cache(api)
    api.municipal_budget_list()
    assert len(calls) == 2


def test_mof_functional_budget_list(monkeypatch):
    api, calls = api_with(monkeypatch, MofBudgetAPI,
                          [(lambda u: u == LIST82, ok_text(fx("mof_functional_list.html")))])
    res = api.functional_budget_list()
    assert "error" not in res and res["warning"] == MOF_WARNING
    assert res["dataset"] == "functional_budget_files"
    assert res["source_url"] == LIST82 and res["total"] == 3
    assert [i["name"] for i in res["items"]] == ["2025", "2024", "2020"]
    assert [i["year"] for i in res["items"]] == [2025, 2024, 2020]
    assert [i["file"] for i in res["items"]] == [
        "2025 წელი.xlsx", "2024 წელი.xlsx", "2020 წელი.xlsx"]
    assert [i["url"] for i in res["items"]] == [FURL2025, FURL2024, FURL2020]
    assert len(calls) == 1 and calls[0]["url"] == LIST82
    api.functional_budget_list()
    assert len(calls) == 1


def test_mof_budget_list_errors(monkeypatch):
    cases = [
        ("<html><body>no files here</body></html>", "layout_changed"),
        ('{"error": "login"}', "layout_changed"),
        ("   ", "layout_changed"),
    ]
    for body, code in cases:
        api, _ = api_with(monkeypatch, MofBudgetAPI,
                          [(lambda u: u == LIST79, ok_text(body))])
        res = api.municipal_budget_list()
        assert res["error_code"] == code and res["source_url"] == LIST79
    for code, status in (("not_found", 404), ("blocked", 403), ("http_error", 500),
                         ("network_error", None), ("too_large", 200)):
        api, _ = api_with(monkeypatch, MofBudgetAPI,
                          [(lambda u: u == LIST82, err(code, status))])
        res = api.functional_budget_list()
        assert res["error_code"] == code and res["source_url"] == LIST82


def test_parse_mof_file_list_direct_and_malformed():
    html = (
        '<a href="/files/download/a%20b.xlsx/guid-1"><img alt="Alt Name" /></a>'
        '<a href="/files/download/a%20b.xlsx/guid-1"><svg></svg></a>'
        '<a href="/files/download/c.xlsx/guid-2">Name <b>Two</b></a>'
        '<a href="/files/download/notes.pdf/guid-3">not xlsx</a>'
    )
    items = parse_mof_file_list(html, base="https://mof.ge")
    assert len(items) == 2
    assert items[0] == {"index": 1, "name": "Alt Name", "file": "a b.xlsx",
                        "url": "https://mof.ge/files/download/a%20b.xlsx/guid-1"}
    assert items[1]["name"] == "Name Two" and items[1]["file"] == "c.xlsx"
    assert items[1]["index"] == 2


# ── Ministry of Finance: municipal_budget ───────────────────────

def test_mof_municipal_budget_selection_cache_and_url(monkeypatch):
    routes = mof_list_routes() + [(has("/files/download/"), mof_xlsx_route())]
    api, calls = api_with(monkeypatch, MofBudgetAPI, routes)

    # by index (list cached; one xlsx download)
    r = api.municipal_budget(municipality=2)
    assert "error" not in r and r["warning"] == MOF_WARNING
    assert r["index"] == 2 and r["name"] == "აჭარის ავტონომიური რესპუბლიკა"
    assert r["file"] == "2. აჭარის.xlsx" and r["source_url"] == URL2
    assert r["list_source_url"] == LIST79
    assert r["layout"] == "municipal_budget"
    xlsx_calls = [c for c in calls if "/files/download/" in c["url"]]
    assert len(xlsx_calls) == 1
    assert xlsx_calls[0]["url"] == URL2 and xlsx_calls[0]["binary"] is True
    assert xlsx_calls[0]["max_bytes"] == MofBudgetAPI.MAX_DOWNLOAD_BYTES
    assert xlsx_calls[0]["timeout"] == MofBudgetAPI.DOWNLOAD_TIMEOUT

    # by name substring → different file, one more download
    r2 = api.municipal_budget(municipality="თბილის")
    assert r2["index"] == 3 and r2["name"] == "ქალაქ თბილისის მუნიციპალიტეტი"
    assert r2["source_url"] == URL3 and r2["file"] == "3. თბილისი.xlsx"
    xlsx_calls = [c for c in calls if "/files/download/" in c["url"]]
    assert len(xlsx_calls) == 2

    # same file again (by index) is served from the parsed cache
    r3 = api.municipal_budget(municipality=3)
    assert r3["index"] == 3 and r3["source_url"] == URL3
    assert len([c for c in calls if "/files/download/" in c["url"]]) == 2

    # direct URL: no selector/list dependency and file derived from the URL
    r4 = api.municipal_budget(url=URL4)
    assert r4["index"] is None and r4["name"] is None
    assert r4["file"] == "5. ბათუმი.xlsx" and r4["source_url"] == URL4
    assert "list_source_url" not in r4
    assert len([c for c in calls if "/files/download/" in c["url"]]) == 3
    api.municipal_budget(url=URL4)
    assert len([c for c in calls if "/files/download/" in c["url"]]) == 3

    # cache expiry refetches list + xlsx
    expire_cache(api)
    api.municipal_budget(municipality=2)
    assert len([c for c in calls if "/files/download/" in c["url"]]) == 4
    assert len([c for c in calls if c["url"] == LIST79]) == 2


def test_mof_municipal_budget_parsed_structure_unit_and_missing(monkeypatch):
    routes = mof_list_routes() + [(has("/files/download/"), mof_xlsx_route())]
    api, _ = api_with(monkeypatch, MofBudgetAPI, routes)
    res = api.municipal_budget(municipality=1)
    assert "error" not in res and res["warning"] == MOF_WARNING
    assert res["layout"] == "municipal_budget"
    assert res["sheet"] == "აფხაზეთი"
    assert res["sheet_names"] == ["აფხაზეთი", "extra"]  # rels-selected first sheet
    assert res["title"] == "აფხაზეთის ავტონომიური რესპუბლიკა"
    assert res["header_row"] == 4
    assert res["header_rows"] == [4, 12]
    headers = res["headers"]
    assert headers[0] == {"column": "D", "label": "დასახელება", "role": "label"}
    years = [h for h in headers if h["role"] == "year"]
    assert [h["column"] for h in years] == ["E", "F", "G", "H"]
    assert [h["year"] for h in years] == [2016, 2025, 2026, 2026]
    assert [h["measure"] for h in years] == ["actual", "actual", "plan", "actual"]
    assert [h["period"] for h in years] == ["annual", "annual", "annual", "jan_sep"]
    assert years[3]["label"] == "2026 წლის იანვარ-სექტემბრის ფაქტი"

    items = res["line_items"]
    assert res["line_item_count"] == len(items) == 6
    by_label = {i["label"]: i for i in items}
    assert list(by_label) == ["შემოსავლები", "გადასახადები", "გრანტები", "ხარჯები",
                              "სუბსიდიები [withheld]", "ბალანსი"]
    rev = by_label["შემოსავლები"]  # inlineStr cell
    assert rev["row"] == 5
    assert rev["values"] == {
        "2016 წლის ფაქტი": 1000.5,
        "2025 წლის ფაქტი": 2000.25,
        "2026 წლის გეგმა": 2100.0,
        "2026 წლის იანვარ-სექტემბრის ფაქტი": 1500.75,
    }
    assert by_label["გრანტები"]["values"]["2016 წლის ფაქტი"] == 200.5  # trailing space stripped
    # missing cell → None
    assert by_label["ხარჯები"]["values"]["2025 წლის ფაქტი"] is None
    assert by_label["ხარჯები"]["values"]["2016 წლის ფაქტი"] == 900.0
    # numeric negatives / fractional values
    assert by_label["ბალანსი"]["values"]["2016 წლის ფაქტი"] == -10.25
    assert by_label["ბალანსი"]["values"]["2025 წლის ფაქტი"] == 300.125

    # second block separated automatically; label-only footnote row skipped
    assert res["section_count"] == 2
    other = res["other_sections"]
    assert len(other) == 1 and other[0]["header_row"] == 12
    assert [i["label"] for i in other[0]["line_items"]] == ["შემოსულობები", "გადასახდელები"]
    assert other[0]["headers"][2]["label"] == "2025 წლის იანვარ-დეკემბერი ფაქტი"

    # conservative unit (no explicit note on the municipal worksheet)
    assert res["unit"] is None and res["unit_verified"] is False
    assert res["worksheet_note"] is None
    assert "thousands of GEL" in res["unit_note"] and "verify" in res["unit_note"]
    # source / generated fields
    assert res["source_url"] == URL1 and res["index"] == 1
    assert res["source_note"] and "no explicit open licence" in res["source_note"]
    assert "Parse" in res["generated_note"] and "unit_verified" in res["generated_note"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", res["retrieved_at"])
    assert res["download_bytes"] == len(fxb("municipal_budget_synthetic.xlsx"))
    assert res["content_type"] == ("application/vnd.openxmlformats-officedocument."
                                   "spreadsheetml.sheet")
    assert_no_pn_strings(res)


def test_parse_mof_xlsx_direct_and_corrupt_files():
    parsed = parse_mof_xlsx(fxb("municipal_budget_synthetic.xlsx"))
    assert parsed["layout"] == "municipal_budget"
    assert [i["label"] for i in parsed["line_items"]][4] == "სუბსიდიები [withheld]"
    func = parse_mof_xlsx(fxb("functional_budget_synthetic.xlsx"))
    assert func["layout"] == "functional_budget" and func["unit_verified"] is True

    for data, code in (
        (b"not a zip", "zip_error"),
        (b"", "zip_error"),
        (b"\xd0\xcf\x11\xe0" + b"0" * 20, "zip_error"),
        (fxb("municipal_budget_synthetic.xlsx")[:80], "zip_error"),
        (fxb("wrong_layout.xlsx"), "layout_changed"),
    ):
        try:
            parse_mof_xlsx(data)
        except BudgetParseError as e:
            assert e.error_code == code, (data[:10], e.error_code)
        else:
            raise AssertionError(f"expected BudgetParseError for {data[:12]!r}")


def test_mof_municipal_budget_selection_and_url_validation(monkeypatch):
    routes = mof_list_routes() + [(has("/files/download/"), mof_xlsx_route())]
    api, calls = api_with(monkeypatch, MofBudgetAPI, routes)

    for selector in ("", "   "):
        r = api.municipal_budget(municipality=selector)
        assert r["error_code"] == "bad_input"
    assert api.municipal_budget(municipality=None)["error_code"] == "bad_input"
    assert api.municipal_budget(municipality=True)["error_code"] == "bad_input"
    assert calls == []

    # ambiguous name does not download anything
    amb = api.municipal_budget(municipality="ქალაქ")
    assert amb["error_code"] == "ambiguous" and amb["match_count"] == 2
    assert [c["index"] for c in amb["candidates"]] == [3, 4]
    assert len(calls) == 1 and calls[0]["url"] == LIST79

    notfound = api.municipal_budget(municipality="zzz")
    assert notfound["error_code"] == "not_found" and notfound["total"] == 4
    assert api.municipal_budget(municipality=99)["error_code"] == "not_found"
    assert api.municipal_budget(municipality="0")["error_code"] == "not_found"
    assert len([c for c in calls if "/files/download/" in c["url"]]) == 0

    # bad URLs / hosts are rejected before any network request
    bad_urls = [
        "", "   ",
        "http://mof.ge/files/download/x.xlsx/guid",
        "https://evil.example/files/download/x.xlsx/guid",
        "https://mof.ge.evil.example/files/download/x.xlsx/guid",
        "https://mof.ge@evil.example/files/download/x.xlsx/guid",
        "https://evil.example@mof.ge/files/download/x.xlsx/guid",
        "https://mof.ge/files/download/x.pdf/guid",
        "https://mof.ge/other/x.xlsx",
        "https://mof.ge/files/download/x.xlsx/guid",  # xlsx but no name? still https mof path; placeholder replaced below
    ]
    # the last entry is structurally valid; remove it from the bad list and test separately below
    bad_urls = bad_urls[:-1]
    before = len(calls)
    for u in bad_urls:
        r = api.municipal_budget(url=u)
        assert r["error_code"] == "bad_input", u
    assert len(calls) == before

    # non-str url is rejected too
    assert api.municipal_budget(url=123)["error_code"] == "bad_input"


def test_mof_municipal_budget_download_errors_and_caps(monkeypatch):
    html_bytes = b"<!DOCTYPE html><html><body>login required</body></html>"
    scenarios = [
        (err("not_found", 404), "not_found", None),
        (err("blocked", 403), "blocked", None),
        (ok_bytes(html_bytes, headers={"Content-Type": "text/html"}), "blocked", None),
        (ok_bytes(b"<html><body>blocked</body></html>"), "blocked", None),
        (ok_bytes(b"not a zip"), "zip_error", None),
        (ok_bytes(b"\xd0\xcf\x11\xe0" + b"0" * 20), "zip_error", None),
        (ok_bytes(b""), "zip_error", None),
        (ok_bytes(fxb("wrong_layout.xlsx")), "layout_changed", None),
        (ok_bytes(fxb("functional_budget_synthetic.xlsx")), "layout_changed",
         "functional_budget"),
        (err("too_large", 200), "too_large", None),
        (err("network_error", None), "network_error", None),
        (err("http_error", 500), "http_error", None),
    ]
    for resp, code, detected in scenarios:
        routes = [
            (lambda u: u == LIST79, ok_text(fx("mof_municipal_list.html"))),
            (lambda u: "/files/download/" in u, resp),
        ]
        api, calls = api_with(monkeypatch, MofBudgetAPI, routes)
        res = api.municipal_budget(municipality=1)
        assert res["error_code"] == code, (resp, res)
        assert res["source_url"] == URL1 and res["warning"] == MOF_WARNING
        if detected:
            assert res.get("detected_layout") == detected
        # download/parse failures are not cached (a second call retries); a successfully
        # parsed workbook with the other layout is cached and rejected locally next time
        api.municipal_budget(municipality=1)
        expected = 1 if detected else 2
        assert len([c for c in calls if "/files/download/" in c["url"]]) == expected


# ── Ministry of Finance: functional_budget ──────────────────────

def test_mof_functional_budget_parse_and_selection(monkeypatch):
    routes = mof_list_routes() + [
        (has("55555555"), mof_xlsx_route(fxb("functional_budget_synthetic.xlsx"))),
        (has("66666666"), mof_xlsx_route(fxb("functional_budget_synthetic.xlsx"))),
    ]
    api, calls = api_with(monkeypatch, MofBudgetAPI, routes)

    r = api.functional_budget(year=2025)
    assert "error" not in r and r["warning"] == MOF_WARNING
    assert r["index"] == 1 and r["name"] == "2025" and r["file"] == "2025 წელი.xlsx"
    assert r["source_url"] == FURL2025 and r["list_source_url"] == LIST82
    assert r["layout"] == "functional_budget" and r["sheet"] == "2025"
    assert r["year"] == 2025 and r["row_count"] == 2
    assert [(c["column"], c["code"], c["label"]) for c in r["columns"]] == [
        ("C", "7", "სულ ჯამი"),
        ("D", "7.1", "საერთო დანიშნულების სახელმწიფო მომსახურება"),
        ("E", "7.1.1", "აღმასრულებელი და წარმომადგენლობითი ორგანოები"),
        ("F", "7.1.2", "ფისკალური საქმიანობა"),
    ]
    rows = r["rows"]
    assert rows[0]["index"] == 1 and rows[0]["entity"] == "აფხაზეთის ავტონომიური რესპუბლიკა"
    assert rows[0]["values"] == {"7": 3000.5, "7.1": 2000.5, "7.1.1": 1500.25,
                                 "7.1.2": 500.25}
    assert rows[1]["index"] == 2 and rows[1]["values"]["7.1.1"] is None  # empty cell
    assert r["total_row"]["label"] == "ჯამი"
    assert r["total_row"]["values"]["7"] == 93000.5
    assert r["unit"] == "thousand GEL" and r["unit_verified"] is True
    assert r["worksheet_note"] == "თანხა ათას ლარში"
    assert "თანხა ათას ლარში" in r["unit_note"]
    assert r["header_rows"] == [3, 4]

    # 4-digit string year resolves the same file from list (parsed cached → no download)
    r_s = api.functional_budget(year="2025")
    assert r_s["index"] == 1 and r_s["source_url"] == FURL2025
    assert len([c for c in calls if "/files/download/" in c["url"]]) == 1

    # year 2024 resolves the second item and downloads its file
    r2 = api.functional_budget(year=2024)
    assert r2["index"] == 2 and r2["name"] == "2024"
    assert r2["file"] == "2024 წელი.xlsx" and r2["source_url"] == FURL2024
    assert len([c for c in calls if "/files/download/" in c["url"]]) == 2

    # direct URL: no list resolution, parsed cache used for FURL2025
    r_url = api.functional_budget(url=FURL2025)
    assert r_url["index"] is None and r_url["name"] is None
    assert r_url["file"] == "2025 წელი.xlsx" and r_url["source_url"] == FURL2025
    assert "list_source_url" not in r_url
    assert len([c for c in calls if "/files/download/" in c["url"]]) == 2

    # unknown year / bad year selector / bad index
    assert api.functional_budget(year=2022)["error_code"] == "not_found"
    assert api.functional_budget(year=99)["error_code"] == "not_found"
    assert api.functional_budget(year="")["error_code"] == "bad_input"
    assert api.functional_budget(year=None)["error_code"] == "bad_input"
    assert api.functional_budget(url="https://evil.example/x.xlsx")["error_code"] == \
        "bad_input"


def test_mof_functional_budget_same_shape_fallback_and_errors(monkeypatch):
    # A municipal-layout workbook selected via functional_budget is parsed as municipal
    routes = mof_list_routes() + [
        (has("55555555"), mof_xlsx_route(fxb("municipal_budget_synthetic.xlsx"))),
        (has("66666666"), mof_xlsx_route(b"not a zip")),
    ]
    api, _ = api_with(monkeypatch, MofBudgetAPI, routes)
    r = api.functional_budget(year=2025)
    assert "error" not in r
    assert r["layout"] == "municipal_budget"
    assert "municipal-budget sheet layout" in r["layout_note"]
    assert len(r["line_items"]) == 6
    assert r["index"] == 1 and r["source_url"] == FURL2025

    r2 = api.functional_budget(year=2024)
    assert r2["error_code"] == "zip_error" and r2["source_url"] == FURL2024

    # errors on functional list / wrong layout on direct URL
    for resp, code in (
        (ok_bytes(b"<html>not a workbook</html>"), "blocked"),
        (ok_bytes(fxb("wrong_layout.xlsx")), "layout_changed"),
        (err("not_found", 404), "not_found"),
        (err("blocked", 403), "blocked"),
        (err("network_error", None), "network_error"),
    ):
        api, _ = api_with(monkeypatch, MofBudgetAPI, [
            (lambda u: u == LIST82, ok_text(fx("mof_functional_list.html"))),
            (lambda u: "/files/download/" in u, resp),
        ])
        res = api.functional_budget(year=2025)
        assert res["error_code"] == code, (resp, res)
        assert res["source_url"] == FURL2025

    api, _ = api_with(monkeypatch, MofBudgetAPI, [
        (lambda u: u == LIST82, err("not_found", 404)),
    ])
    res = api.functional_budget(year=2025)
    assert res["error_code"] == "not_found" and res["source_url"] == LIST82


if __name__ == "__main__":
    from _harness import run
    run(globals())
