"""Offline regression tests for tendermonitor_api.py (tendermonitor.ge).

Every test stubs the transport (`_fetch` / `urllib.request.urlopen`) with saved, sanitized,
live-shape fixtures from tests/fixtures/tendermonitor/ or synthetic HTML — no network I/O.
Run from the repo root:

    uv run --no-project --with pytest --with "mcp>=1.0.0,<2.0.0" --with pypdfium2 python -m pytest -q tests/test_tendermonitor.py
"""

import json
import re
import sys
import urllib.error
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import tendermonitor_api as tm  # noqa: E402
from tendermonitor_api import TenderMonitorAPI  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "tendermonitor"
BASE = TenderMonitorAPI.BASE
NO_PN = re.compile(r"(?<!\d)\d{11}(?!\d)")


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def _api(monkeypatch, routes, rate_limit=0.0):
    """TenderMonitorAPI with a fake `_fetch`: routes = {"home"|substring: str | fn(url)}."""
    TenderMonitorAPI._cls_last[0] = 0.0
    api = TenderMonitorAPI(rate_limit=rate_limit)
    log = []

    def fake(url, data=None, headers=None, retries=1, json_body=None, method=None, max_bytes=None):
        log.append({"url": url, "max_bytes": max_bytes})
        val = None
        if url == BASE + "/" and "home" in routes:
            val = routes["home"]
        else:
            for key, v in routes.items():
                if key != "home" and key in url:
                    val = v
                    break
        if val is None:
            raise AssertionError(f"unexpected URL: {url}")
        return val(url) if callable(val) else val

    monkeypatch.setattr(api, "_fetch", fake)
    return api, log


def _query(url: str) -> dict:
    """Query string -> {name: [values]} (keeps brackets)."""
    return urllib.parse.parse_qs(urllib.parse.urlparse(url).query, keep_blank_values=True)


def _q1(url: str, key: str) -> str:
    return _query(url).get(key, [""])[0]


# ══════════════════════════ tender search ══════════════════════════

def test_bootstrap_token_and_search_parse(monkeypatch):
    api, log = _api(monkeypatch, {"home": fx("home.html"), "/ge/search/tenders": fx("search.html")})
    r = api.search_tenders()
    assert len(log) == 2
    assert log[0]["url"] == BASE + "/" and log[0]["max_bytes"] == TenderMonitorAPI.HOME_MAX_BYTES
    search_url = log[1]["url"]
    assert search_url.startswith(BASE + "/ge/search/tenders?")
    assert _q1(search_url, "tender_search[_token]") == "TESTTOKEN_tender_search_0001"
    assert _q1(search_url, "tender_search[main_group][registrationNumber]") == ""
    assert _q1(search_url, "page") == "1"
    assert _q1(search_url, "sort") == "tender.registrationNumber"
    assert _q1(search_url, "direction") == "desc"
    assert api._tokens["supplier_search"] == "TESTTOKEN_supplier_search_0002"

    assert r["source"] == "tendermonitor.ge"
    assert r["source_url"] == BASE + "/ge/search/tenders"
    assert r["total"] == 25 and r["total_pages"] == 3 and r["page"] == 1
    assert r["page_size"] == 10 and r["has_more"] is True
    assert r["complete"] is True and r["truncated"] is False and r["note"] == ""
    assert r["warning"]
    assert len(r["items"]) == 10

    first = r["items"][0]
    assert first == {
        "id": 900101,
        "registration_number": "NAT269900101",
        "url": BASE + "/ge/tender/900101",
        "status": "გამოცხადებულია",
        "procurer": {"id": 9001, "name": "სატესტო შემსყიდველი ორგანო",
                     "url": BASE + "/ge/organization/9001"},
        "supplier": None,
        "announcement_date": "2026-12-12",
        "estimated_value": 2004.0,
        "cpv": {"code": "66500000",
                "description": "სადაზღვევო და საპენსიო მომსახურებები"},
        "risk_flags": [],
    }
    second = r["items"][1]
    assert second["registration_number"] == "SPA269900102"
    assert second["supplier"] == {"id": 9003, "name": "შპს სატესტო მიმწოდებელი",
                                  "url": BASE + "/ge/organization/9003"}
    assert second["announcement_date"] == "2026-10-01"
    assert second["estimated_value"] == 6000.5
    assert second["cpv"]["code"] == "79200000"
    assert second["risk_flags"] == [
        {"code": "highDecreasePrice", "label": "მაღალი ფასთაკლება"},
        {"code": "experienceRequirements", "label": "გამოცდილების მოთხოვნა"},
    ]
    last = r["items"][9]
    assert [f["code"] for f in last["risk_flags"]] == ["offshoreCountry", "lowPriceDecline"]
    assert not NO_PN.search(json.dumps(r, ensure_ascii=False))


def test_search_filters_are_sent_and_token_is_cached(monkeypatch):
    api, log = _api(monkeypatch, {"home": fx("home.html"), "/ge/search/tenders": fx("search.html")})
    r = api.search_tenders(
        registration_number="nat 269900101", tender_type="NAT", tender_status="announced",
        keyword="ავტომობილი", organization_id=9001, supplier_id="9002",
        risk_flags=["highDecreasePrice", "დაბალი ფასთაკლება"],
        date_from="2026-12-01", date_to="2026-12-15", min_value=1000, max_value=2000.5,
        page=2, sort="tender.estimatedValue", direction="asc")
    q = _query(log[-1]["url"])
    assert q["tender_search[main_group][registrationNumber]"] == ["NAT269900101"]
    assert q["tender_search[main_group][tenderType]"] == [tm.TENDER_TYPES["NAT"]]
    assert q["tender_search[main_group][tenderStatus]"] == [tm.TENDER_STATUSES["announced"]]
    assert q["tender_search[main_group][additionInfo]"] == ["ავტომობილი"]
    assert q["tender_search[main_group][organization]"] == ["9001"]
    assert q["tender_search[main_group][supplier]"] == ["9002"]
    assert q["tender_search[main_group][riskGroup][]"] == ["highDecreasePrice", "lowPriceDecline"]
    assert q["tender_search[main_group][estimatedValue][min]"] == ["1000"]
    assert q["tender_search[main_group][estimatedValue][max]"] == ["2000.5"]
    assert q["tender_search[main_group][tenderAnnouncementDate][min]"] == ["2026-12-01"]
    assert q["tender_search[main_group][tenderAnnouncementDate][max]"] == ["2026-12-15"]
    assert q["page"] == ["2"] and q["sort"] == ["tender.estimatedValue"]
    assert q["direction"] == ["asc"]
    assert r["applied"]["tender_type"] == tm.TENDER_TYPES["NAT"]
    assert r["applied"]["risk_flags"] == ["highDecreasePrice", "lowPriceDecline"]
    assert r["applied"]["organization_id"] == "9001" and r["applied"]["supplier_id"] == "9002"
    assert r["applied"]["min_value"] == 1000.0 and r["applied"]["max_value"] == 2000.5

    # a second call reuses the cached token (no new homepage GET)
    assert sum(1 for x in log if x["url"] == BASE + "/") == 1

    # full Georgian option labels (and status label / risk label) are accepted too
    r2 = api.search_tenders(tender_type=tm.TENDER_TYPES["NAT_SIMPLIFIED"],
                            tender_status="გამოცხადებულია",
                            risk_flags=["გამოცდილების მოთხოვნა"])
    q2 = _query(log[-1]["url"])
    assert q2["tender_search[main_group][tenderType]"] == [tm.TENDER_TYPES["NAT_SIMPLIFIED"]]
    assert q2["tender_search[main_group][tenderStatus]"] == ["გამოცხადებულია"]
    assert q2["tender_search[main_group][riskGroup][]"] == ["experienceRequirements"]
    assert r2["applied"]["tender_type"] == tm.TENDER_TYPES["NAT_SIMPLIFIED"]
    assert sum(1 for x in log if x["url"] == BASE + "/") == 1
    assert "error" not in r2


def test_search_pagination_past_end_and_page_two(monkeypatch):
    empty_rows = lambda url: re.sub(r'<tr>\s*<td class="link-inside">.*?</tr>', "", fx("search.html"),
                                    flags=re.S)
    api, log = _api(monkeypatch, {"home": fx("home.html"), "/ge/search/tenders": fx("search.html")})
    r2 = api.search_tenders(page=2)
    assert r2["page"] == 2 and r2["total"] == 25 and r2["total_pages"] == 3
    assert r2["has_more"] is True and _q1(log[-1]["url"], "page") == "2"
    r3 = api.search_tenders(page=3)
    assert r3["page"] == 3 and r3["has_more"] is False
    api2, _ = _api(monkeypatch, {"home": fx("home.html"), "/ge/search/tenders": empty_rows})
    r4 = api2.search_tenders(page=4)
    assert r4["items"] == [] and r4["total"] == 25 and r4["total_pages"] == 3
    assert r4["has_more"] is False
    assert r4["note"] == "page 4 is past the last page (3)"


def test_search_stale_token_rebootstraps_once(monkeypatch):
    home_calls = []

    def home(url):
        home_calls.append(url)
        base = fx("home.html")
        return base if len(home_calls) == 1 else base.replace(
            "TESTTOKEN_tender_search_0001", "TESTTOKEN_tender_search_FRESH")

    def search(url):
        tok = _q1(url, "tender_search[_token]")
        return fx("search_empty.html") if tok.endswith("0001") else fx("search.html")

    api, log = _api(monkeypatch, {"home": home, "/ge/search/tenders": search})
    r = api.search_tenders()
    assert r["total"] == 25 and len(r["items"]) == 10
    assert len(home_calls) == 2
    searches = [x["url"] for x in log if "/ge/search/tenders" in x["url"]]
    assert len(searches) == 2
    assert _q1(searches[0], "tender_search[_token]") == "TESTTOKEN_tender_search_0001"
    assert _q1(searches[1], "tender_search[_token]") == "TESTTOKEN_tender_search_FRESH"
    # the same filters + page are repeated
    assert _q1(searches[0], "page") == _q1(searches[1], "page") == "1"

    # a genuinely empty query: one refresh, still zero, reported as an empty result (not an error)
    api2, log2 = _api(monkeypatch, {"home": fx("home.html"), "/ge/search/tenders": fx("search_empty.html")})
    z = api2.search_tenders(registration_number="NAT000000000")
    assert "error" not in z and z["total"] == 0 and z["items"] == [] and z["has_more"] is False
    assert len([x for x in log2 if x["url"] == BASE + "/"]) == 2
    assert len([x for x in log2 if "/ge/search/tenders" in x["url"]]) == 2


def test_search_validates_before_any_request(monkeypatch):
    api, log = _api(monkeypatch, {})
    bad_cases = [
        {"page": 0}, {"page": -1}, {"page": "1"}, {"page": True},
        {"sort": "tender.id"}, {"direction": "up"}, {"direction": "ascending"},
        {"tender_type": "XYZ"}, {"tender_status": "does_not_exist"},
        {"organization_id": "abc"}, {"organization_id": 0}, {"supplier_id": "12a"},
        {"date_from": "2026-13-01"}, {"date_from": "01.12.2026"},
        {"date_from": "2026-12-10", "date_to": "2026-12-01"},
        {"min_value": -1}, {"max_value": "abc"}, {"min_value": 20, "max_value": 10},
        {"min_value": True}, {"risk_flags": ["bogus"]}, {"risk_flags": 5},
        {"registration_number": "NAT*26"}, {"keyword": "x" * 201},
    ]
    for kwargs in bad_cases:
        res = api.search_tenders(**kwargs)
        assert res.get("error_code") == "bad_input", (kwargs, res)
    assert log == []


def test_search_zero_with_failed_refresh_keeps_zero_and_notes_it(monkeypatch):
    calls = {"home": 0}

    def home(url):
        calls["home"] += 1
        if calls["home"] == 1:
            return fx("home.html")
        return "ERROR: HTTP Error 502: Bad Gateway"

    api, _ = _api(monkeypatch, {"home": home, "/ge/search/tenders": fx("search_empty.html")})
    r = api.search_tenders()
    assert r["total"] == 0 and r["items"] == []
    assert "could not be obtained" in r["note"] and "http_error" in r["note"]


# ══════════════════════════ tender detail ══════════════════════════

def test_tender_detail_parse(monkeypatch):
    api, log = _api(monkeypatch, {"home": fx("home.html"), "/ge/tender/": fx("tender.html")})
    t = api.tender(900101)
    assert log[-1]["url"] == BASE + "/ge/tender/900101"
    assert t["source"] == "tendermonitor.ge"
    assert t["id"] == 900101 and t["source_url"] == BASE + "/ge/tender/900101"
    assert t["registration_number"] == "NAT269900101"
    assert t["status"] == "გამოცხადებულია"
    assert t["procedure"] == {"code": "NAT",
                              "name": "ელექტრონული ტენდერი აუქციონის გარეშე"}
    assert t["procurer"] == {"id": 9001, "name": "სატესტო შემსყიდველი ორგანო",
                             "url": BASE + "/ge/organization/9001"}
    assert t["estimated_value"] == 1234.5
    assert t["subject_description"].startswith("სატესტო შესყიდვის საგნის აღწერა")
    assert t["subject_truncated"] is False
    assert t["risk_flags"] == [
        {"code": "highDecreasePrice", "label": "მაღალი ფასთაკლება"},
        {"code": "advancePayment", "label": "ავანსის გაცემა"},
    ]
    assert t["documents"] == [
        {"name": "დანართი 1 - ტექნიკური დავალება.pdf",
         "url": "https://tenders.procurement.gov.ge/public/library/files.php?mode=que&file=9000011&code=9000000011"},
        {"name": "დანართი 2 - ფასების ცხრილი.xlsx",
         "url": "https://tenders.procurement.gov.ge/public/library/files.php?mode=que&file=9000012&code=9000000012"},
    ]
    assert t["announcement_date"] == "2026-12-12"
    assert t["offer_start_date"] == "2026-12-19"
    assert t["offer_end_date"] == "2026-12-21"
    assert t["duration_days"] == 9
    assert t["cpv_general"] == {"code": "66500000",
                                "description": "სადაზღვევო და საპენსიო მომსახურებები"}
    assert t["cpv_specific"] == [
        {"code": "66500000", "description": "სადაზღვევო და საპენსიო მომსახურებები"},
        {"code": "66510000", "description": "დაზღვევის მომსახურებები"},
    ]
    assert t["procurement_url"] == "http://tenders.procurement.gov.ge/public/?go=700001&lang=ge"
    assert t["note"] == "" and t["warning"]
    assert not NO_PN.search(json.dumps(t, ensure_ascii=False))


def test_tender_detail_truncated_subject_note(monkeypatch):
    raw = fx("tender.html").replace(
        "ფასების ცხრილი.</span>", "ფასების ცხრილი…</span>")
    api, _ = _api(monkeypatch, {"home": fx("home.html"), "/ge/tender/": raw})
    t = api.tender(900101)
    assert t["subject_truncated"] is True
    assert "cuts the subject description off" in t["note"]


def test_tender_errors_and_bad_ids(monkeypatch):
    for bad_id in (0, -3, "abc", True, 1.5, ""):
        api, log = _api(monkeypatch, {})
        res = api.tender(bad_id)
        assert res["error_code"] == "bad_input", (bad_id, res)
        assert log == []

    cases = [
        ("ERROR: HTTP Error 500: Internal Server Error", "not_found"),
        ("ERROR: HTTP Error 404: Not Found", "not_found"),
        ("ERROR: HTTP Error 403: Forbidden", "blocked"),
        ("ERROR: HTTP Error 401: Unauthorized", "login_required"),
        ("ERROR: HTTP Error 429: Too Many Requests", "rate_limited"),
        ("ERROR: URLError: <urlopen error timed out>", "network_error"),
        ('<html><head><title>Just a moment...</title></head><body>cf-chl-</body></html>',
         "captcha_required"),
        ('<html><form method="post"><input type="password" name="pw"></form></html>',
         "login_required"),
        ("<html><body><p>nothing here</p></body></html>", "layout_changed"),
    ]
    for body, expected in cases:
        api, log = _api(monkeypatch, {"/ge/tender/": body})
        res = api.tender(999999999)
        assert res["error_code"] == expected, (body[:40], res)
        assert res.get("source_url") == BASE + "/ge/tender/999999999"
    api, _ = _api(monkeypatch, {"/ge/tender/": "ERROR: HTTP Error 500: Internal Server Error"})
    res = api.tender(999999999)
    assert res["error_code"] == "not_found" and res["http_status"] == 500
    assert "unknown tender id" in res["error"]


# ══════════════════════════ organization profile ══════════════════════════

def test_organization_summary_parse_is_bounded(monkeypatch):
    api, log = _api(monkeypatch, {"home": fx("home.html"), "/ge/organization/": fx("organization.html")})
    o = api.organization(90001)
    assert log[-1]["url"] == BASE + "/ge/organization/90001"
    assert log[-1]["max_bytes"] == TenderMonitorAPI.ORG_MAX_BYTES <= 262_144
    assert o["source"] == "tendermonitor.ge"
    assert o["id"] == 90001 and o["source_url"] == BASE + "/ge/organization/90001"
    assert o["name"] == "სატესტო მუნიციპალიტეტის მერია"
    assert o["id_code"] == "123456789" and o["id_code_withheld"] is False
    assert o["category"] == "ადგილობრივი თვითმართველობის ორგანო"
    assert o["address"] == "სატესტო ქ. №1"
    assert o["phone"] == "+995 (032) 000 00 00"
    assert o["fax"] == "+995 (032) 000 00 01"
    assert o["email"] == "info@example.ge" and o["contacts_omitted"] is False
    assert o["tenders"] == {
        "total": 120,
        "success": {"count": 72, "percent": 60.0},
        "failed": {"count": 42, "percent": 35.0},
        "ongoing": {"count": 6, "percent": 5.0},
    }
    assert o["values"] == {
        "estimated_total": 12500000.0,
        "contract_total": 11350000.25,
        "savings_percent": 9.2,
        "avg_participants": 2.5,
        "avg_duration_days": 14.5,
    }
    assert o["simplified"] == {"count": 45, "contract_value": 850000.5}
    assert o["consolidated"] == {"count": 8, "contract_value": 420000.0}
    assert len(o["tenders_sample"]) == 2
    a = o["tenders_sample"][0]
    assert a["id"] == 900201 and a["registration_number"] == "NAT269900201"
    assert a["url"] == BASE + "/ge/tender/900201"
    assert a["status"] == "მიმდინარე" and a["supplier"] is None
    assert a["announcement_date"] == "2026-12-11"
    assert a["estimated_value"] == 83574.0 and a["contract_value"] is None
    assert a["cpv"] == {"code": "45300000", "description": "სამშენებლო"}
    assert [f["code"] for f in a["risk_flags"]] == ["experienceRequirements"]
    b = o["tenders_sample"][1]
    assert b["registration_number"] == "SPA269900202"
    assert b["supplier"] == {"id": 9003, "name": "შპს სატესტო მიმწოდებელი",
                             "url": BASE + "/ge/organization/9003"}
    assert b["estimated_value"] == 95000.0 and b["contract_value"] == 79500.25
    assert b["risk_flags"] == []
    assert "only the summary block" in o["note"] and "organization_id=90001" in o["note"]
    assert "256 KB" in o["note"]
    assert o["warning"]
    assert not NO_PN.search(json.dumps(o, ensure_ascii=False))


def test_organization_tolerates_missing_closing_td(monkeypatch):
    # the live summary's actual-value row has no </td> before </tr> (seen on 2026-12-21)
    raw = fx("organization.html").replace("¢ 11,350,000.25</td>", "¢ 11,350,000.25")
    assert "11,350,000.25</td>" not in raw
    api, _ = _api(monkeypatch, {"/ge/organization/": raw})
    o = api.organization(90001)
    assert o["values"]["contract_total"] == 11350000.25
    assert o["values"]["estimated_total"] == 12500000.0
    assert o["values"]["savings_percent"] == 9.2
    assert o["simplified"]["contract_value"] == 850000.5
    assert o["consolidated"]["contract_value"] == 420000.0


def test_organization_withholds_11_digit_personal_number_and_contacts(monkeypatch):
    code11 = "1234567890" + "1"          # synthetic 11-digit number, built here not stored in fixtures
    raw = fx("organization.html").replace("123456789", code11).replace(
        "ადგილობრივი თვითმმართველობის ორგანო", "ფიზიკური პირი (ფ/პ)")
    api, _ = _api(monkeypatch, {"/ge/organization/": raw})
    o = api.organization(90001)
    assert o["id_code"] is None and o["id_code_withheld"] is True
    assert o["address"] is None and o["phone"] is None and o["fax"] is None and o["email"] is None
    assert o["contacts_omitted"] is True
    assert "11-digit personal number was withheld" in o["note"]
    assert "contacts and address omitted" in o["note"]
    assert code11 not in json.dumps(o, ensure_ascii=False)
    assert not NO_PN.search(json.dumps(o, ensure_ascii=False))


def test_organization_errors(monkeypatch):
    for bad in (0, -1, "abc", True):
        api, log = _api(monkeypatch, {})
        assert api.organization(bad)["error_code"] == "bad_input"
        assert log == []
    api, _ = _api(monkeypatch, {"/ge/organization/": "ERROR: HTTP Error 404: Not Found"})
    assert api.organization(9)["error_code"] == "not_found"
    api, _ = _api(monkeypatch, {"/ge/organization/": "ERROR: HTTP Error 500: Internal Server Error"})
    assert api.organization(9)["error_code"] == "http_error"
    api, _ = _api(monkeypatch, {"/ge/organization/": "<html><body>no profile</body></html>"})
    assert api.organization(9)["error_code"] == "layout_changed"


# ══════════════════════════ blocked / errors on search ══════════════════════════

def test_search_blocked_and_layout_errors(monkeypatch):
    api, _ = _api(monkeypatch, {"home": "ERROR: HTTP Error 403: Forbidden"})
    res = api.search_tenders()
    assert res["error_code"] == "blocked" and res["http_status"] == 403
    api, _ = _api(monkeypatch, {"home": "ERROR: HTTP Error 429: Too Many Requests"})
    assert api.search_tenders()["error_code"] == "rate_limited"
    api, _ = _api(monkeypatch, {"home": "ERROR: HTTP Error 502: Bad Gateway"})
    res = api.search_tenders()
    assert res["error_code"] == "http_error" and res["http_status"] == 502
    api, _ = _api(monkeypatch, {"home": "ERROR: TimeoutError: timed out"})
    assert api.search_tenders()["error_code"] == "network_error"
    api, _ = _api(monkeypatch, {"home": fx("home.html"),
                                "/ge/search/tenders": '<html><div class="g-recaptcha"></div></html>'})
    assert api.search_tenders()["error_code"] == "captcha_required"
    api, _ = _api(monkeypatch, {"home": "<html><body>no form here</body></html>"})
    assert api.search_tenders()["error_code"] == "layout_changed"
    api, _ = _api(monkeypatch, {"home": fx("home.html"),
                                "/ge/search/tenders": "<html><body>no table</body></html>"})
    assert api.search_tenders()["error_code"] == "layout_changed"


# ══════════════════════════ transport: retry, cookies, pacing ══════════════════════════

class _Resp:
    def __init__(self, body=b"<html>ok</html>", status=200, cookies=None):
        self.body = body
        self.status = status
        self.headers = _Headers(cookies or [])

    def read(self, n=-1):
        return self.body if n is None or n < 0 else self.body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Headers:
    def __init__(self, cookies):
        self.cookies = cookies

    def get_all(self, name):
        return self.cookies if name.lower() == "set-cookie" else []


def test_transport_502_is_retried_once_after_delay_and_captures_cookie(monkeypatch):
    api = TenderMonitorAPI(rate_limit=0)
    calls, sleeps = [], []
    monkeypatch.setattr(tm.time, "sleep", lambda s: sleeps.append(s))

    def fake_urlopen(req, timeout=None):
        calls.append(req.full_url)
        if len(calls) == 1:
            raise urllib.error.HTTPError(req.full_url, 502, "Bad Gateway", {}, None)
        return _Resp(b"<html>ok</html>", cookies=["PHPSESSID=abc123; path=/; HttpOnly"])

    monkeypatch.setattr(tm.urllib.request, "urlopen", fake_urlopen)
    out = api._fetch(BASE + "/")
    assert out == "<html>ok</html>"
    assert len(calls) == 2 and sleeps == [TenderMonitorAPI.RETRY_DELAY]
    assert api._cookies.get("PHPSESSID") == "abc123"
    assert api.last_status == 200


def test_transport_502_twice_gives_structured_http_error(monkeypatch):
    api = TenderMonitorAPI(rate_limit=0)
    calls, sleeps = [], []
    monkeypatch.setattr(tm.time, "sleep", lambda s: sleeps.append(s))

    def fake_urlopen(req, timeout=None):
        calls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 502, "Bad Gateway", {}, None)

    monkeypatch.setattr(tm.urllib.request, "urlopen", fake_urlopen)
    res = api.search_tenders()
    assert res["error_code"] == "http_error" and res["http_status"] == 502
    assert len(calls) == 2                       # homepage: one retry, then stop
    assert sleeps == [TenderMonitorAPI.RETRY_DELAY]


def test_transport_does_not_retry_definitive_4xx(monkeypatch):
    def no_sleep(seconds):
        raise AssertionError("slept")

    monkeypatch.setattr(tm.time, "sleep", no_sleep)
    for status, reason, expected_code in ((403, "Forbidden", "blocked"),
                                          (404, "Not Found", "not_found"),
                                          (429, "Too Many Requests", "rate_limited")):
        api = TenderMonitorAPI(rate_limit=0)
        calls = []

        def fake_urlopen(req, timeout=None, _c=calls, _s=status, _r=reason):
            _c.append(req.full_url)
            raise urllib.error.HTTPError(req.full_url, _s, _r, {}, None)

        monkeypatch.setattr(tm.urllib.request, "urlopen", fake_urlopen)
        res = api.search_tenders()
        assert res["error_code"] == expected_code and res["http_status"] == status
        assert len(calls) == 1


def test_transport_network_error_is_retried_once(monkeypatch):
    api = TenderMonitorAPI(rate_limit=0)
    calls, sleeps = [], []
    monkeypatch.setattr(tm.time, "sleep", lambda s: sleeps.append(s))

    def fake_urlopen(req, timeout=None):
        calls.append(req.full_url)
        if len(calls) == 1:
            raise OSError("connection reset")
        return _Resp(b"body")

    monkeypatch.setattr(tm.urllib.request, "urlopen", fake_urlopen)
    assert api._fetch(BASE + "/robots.txt") == "body"
    assert len(calls) == 2 and sleeps == [TenderMonitorAPI.RETRY_DELAY]


def test_transport_reads_at_most_max_bytes(monkeypatch):
    api = TenderMonitorAPI(rate_limit=0)
    monkeypatch.setattr(tm.urllib.request, "urlopen",
                        lambda req, timeout=None: _Resp(b"x" * 1000))
    assert len(api._fetch(BASE + "/ge/organization/1", max_bytes=100)) == 100
    assert len(api._fetch(BASE + "/ge/organization/1", max_bytes=50)) == 50


def test_class_level_pacing_is_shared_between_instances(monkeypatch):
    assert TenderMonitorAPI.MIN_INTERVAL >= 1.5
    assert TenderMonitorAPI().rate_limit >= 1.5
    TenderMonitorAPI._cls_last[0] = 100.0
    monkeypatch.setattr(tm.time, "time", lambda: 100.0)
    sleeps = []
    monkeypatch.setattr(tm.time, "sleep", lambda s: sleeps.append(s))
    a = TenderMonitorAPI(rate_limit=1.5)
    b = TenderMonitorAPI(rate_limit=1.5)
    a._wait_rate_limit()
    b._wait_rate_limit()
    assert len(sleeps) == 2 and all(abs(s - 1.5) < 1e-6 for s in sleeps)


# ══════════════════════════ fixtures hygiene ══════════════════════════

def test_fixtures_and_robots_hold_no_11_digit_personal_numbers():
    robots = fx("robots.txt")
    assert "User-agent: *" in robots and "Disallow:" in robots
    assert not [ln for ln in robots.splitlines() if ln.strip().lower().startswith("disallow:")
                and ln.split(":", 1)[1].strip()]
    for path in sorted(FIX.glob("*")):
        text = path.read_text(encoding="utf-8")
        assert not NO_PN.search(text), f"11-digit run in {path.name}"
