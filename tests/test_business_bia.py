"""Offline tests for business_bia_api.py: BiaSource (bia.ge, Business Information Agency).

Fixtures under tests/fixtures/business/bia/ reproduce the live page structure captured on
2026-12-21 with the project's own User-Agent, trimmed and sanitized so every phone, e-mail,
ID code, personal number and company name is synthetic.  Run from the repo root:

    uv run --no-project --with pytest python -m pytest -q tests/test_business_bia.py
    uv run python tests/test_business_bia.py
"""

import email.message
import http.cookiejar
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import business_bia_api  # noqa: E402
import business_common  # noqa: E402
from business_bia_api import (BiaSource, CHECKED, SOURCES, TIER2_NOTE)  # noqa: E402
from business_common import CATEGORIES, ERROR_CODES, RECORD_FIELDS  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "business"
MINE = "bia"
PERSONAL_NO = re.compile(r"(?<![\d+])\d{11}(?!\d)")
ALLOWED_FORBIDDEN = (
    "/Admin", "/Login", "/Cart", "/Products", "/Orders", "/Checkout", "/GoogleMap", "/Contact",
    "/Account/Login", "/Shared/MailTo", "/WebStatistics", "/MyBia/", "/Company/RateCompany",
    "/Company/SearchForBusinessman", "/Shared/GetStakeholders", "/Shared/GetCompaniesForMainSearch",
    "/Shared/GetCompaniesForSearch", "/Shared/GetRegions", "/Shared/GetCities",
)


def fx(rel: str) -> str:
    return (FIX / rel).read_text(encoding="utf-8")


def _clean_urls(urls):
    for u in urls:
        bad = [x for x in ALLOWED_FORBIDDEN if x in u]
        assert not bad, (u, bad)


def stub_get(api, routes):
    """Stub the non-session GET/POST `_get`; route values: fixture path, 'RAW:...' or error dict."""
    calls = []

    def get(url, headers=None, data=None, json_body=None):
        calls.append({"url": url, "data": data, "method": "POST" if data is not None else "GET"})
        assert json_body is None, f"unexpected JSON POST to {url}"
        for key, val in routes:
            if key == url or (key.startswith("*") and key[1:] in url):
                if isinstance(val, dict):
                    return None, val
                if isinstance(val, str) and val.startswith("RAW:"):
                    return val[4:], None
                return fx(val), None
        raise AssertionError(f"unexpected URL {url} data={data!r}")

    api._get = get
    return calls


class _FakeResp:
    def __init__(self, html, final_url, cookies=(), status=200):
        self._body = html.encode("utf-8")
        self._url = final_url
        self.status = status
        self._msg = email.message.Message()
        for c in cookies:
            self._msg.add_header("Set-Cookie", c)

    def info(self):
        return self._msg

    def geturl(self):
        return self._url

    def read(self, n=-1):
        if n is None or n < 0:
            return self._body
        return self._body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FakeOpener:
    def __init__(self, jar, routes, records):
        self.jar = jar
        self.routes = routes
        self.records = records

    def open(self, req, timeout=None):
        self.jar.add_cookie_header(req)
        body = req.data.decode("utf-8") if req.data is not None else ""
        headers = {k.lower(): v for k, v in req.header_items()}
        self.records.append({
            "method": req.get_method(), "url": req.full_url, "body": body,
            "cookie": req.get_header("Cookie"), "headers": headers,
            "content_type": req.get_header("Content-type"),
            "user_agent": req.get_header("User-agent"),
            "referer": req.get_header("Referer"),
        })
        for method, needle, val in self.routes:
            if req.get_method() != method or needle not in req.full_url:
                continue
            if isinstance(val, dict) and "error" in val:
                code, reason, location = val["error"]
                hdrs = email.message.Message()
                if location:
                    hdrs["Location"] = location
                raise urllib.error.HTTPError(req.full_url, code, reason, hdrs, None)
            cookies, final, raw, status = [], req.full_url, None, 200
            if isinstance(val, str):
                raw = fx(val)
            else:
                if "fixture" in val:
                    raw = fx(val["fixture"])
                elif "raw" in val:
                    raw = val["raw"]
                cookies = val.get("cookies") or []
                final = val.get("final", final)
                status = val.get("status", status)
            resp = _FakeResp(raw or "", final, cookies, status=status)
            self.jar.extract_cookies(resp, req)
            return resp
        raise AssertionError(f"unexpected session request {req.get_method()} {req.full_url}")


def stub_session(monkeypatch, api, routes):
    records, jars, handlers_seen = [], [], []

    def fake_build_opener(*handlers):
        handlers_seen.extend(handlers)
        jar = None
        for h in handlers:
            if isinstance(h, http.cookiejar.CookieJar):
                jar = h
            elif hasattr(h, "cookiejar"):
                jar = h.cookiejar
        assert isinstance(jar, http.cookiejar.CookieJar)
        jars.append(jar)
        return _FakeOpener(jar, routes, records)

    monkeypatch.setattr(business_bia_api.urllib.request, "build_opener", fake_build_opener)
    return records, jars, handlers_seen


def _post_pairs(body):
    return urllib.parse.parse_qsl(body, keep_blank_values=True)


# ── contract & metadata ────────────────────────────────────────

def test_contract_metadata_and_limits():
    assert SOURCES == [BiaSource]
    assert BiaSource.KEY == "bia" and BiaSource.HOST == "www.bia.ge"
    assert BiaSource.LABEL == "BIA — Business Information Agency (business information agency)"
    assert BiaSource.TIER == 2 and BiaSource.DEFAULT is False and BiaSource.ACCESS == "html"
    assert "80,000" in BiaSource.COVERAGE and "28 top categories" in BiaSource.COVERAGE
    assert "1,463 subcategories" in BiaSource.COVERAGE
    assert set(BiaSource.GIVES) <= set(RECORD_FIELDS)
    assert {"name", "legal_form", "id_code", "categories", "nace", "city", "address", "phones",
            "emails", "website", "socials", "description"} <= set(BiaSource.GIVES)
    assert BiaSource.FILTERS == ("category", "query")
    assert set(BiaSource.FILTERS) <= {"category", "city", "query"}
    assert BiaSource.REGIONS == ()
    assert BiaSource.HEALTH_QUERY == {"category": "2322"}

    expected = {
        "auto_service": 56, "education": 57, "entertainment": 58, "food_production": 61, "it": 62,
        "construction": 64, "real_estate": 64, "building_materials": 64, "marketing": 65,
        "restaurant": 66, "cafe_bar": 66, "legal": 68, "accounting": 68,
        "clinic": 70, "dental": 70, "pharmacy": 70, "beauty": 70, "fitness": 70,
        "agriculture": 71, "winery": 71, "cleaning_services": 74,
        "hotel": 78, "travel_agency": 78, "finance": 80,
    }
    assert BiaSource.CATEGORY_MAP == expected
    assert set(BiaSource.CATEGORY_MAP) <= set(CATEGORIES)
    assert all(isinstance(v, int) and 56 <= v <= 89 for v in BiaSource.CATEGORY_MAP.values())

    src = BiaSource()
    assert src.rate_limit == 2.0
    info = src.info()
    assert info["source"] == "bia" and info["host"] == "www.bia.ge"
    assert info["tier"] == 2 and info["default"] is False and info["access"] == "html"
    assert info["pacing_seconds"] >= 2.0
    assert info["filters"] == ["category", "query"]

    limits = BiaSource.LIMITS
    assert "robots.txt" in limits and CHECKED in limits
    assert "Disallow:" in limits and "Crawl-delay: 60" in limits
    for path in ("/Admin", "/Login", "/Cart", "/Products", "/Orders", "/Checkout", "/GoogleMap", "/Contact"):
        assert path in limits, path
    for needle in ("§2.1", "automated browsing", "downloading", "database", "free", "Tier 2", "opt-in",
                   "DEFAULT=False", "sources=['bia']", "PageLimit", "500", "cookie jar", "login"):
        assert needle.lower() in limits.lower(), needle

    # the robots/terms fixtures back the LIMITS quotation and carry no personal data
    robots = fx("bia/robots.txt")
    assert "User-agent: *" in robots and "Crawl-delay: 60" in robots
    for line in robots.splitlines():
        if line.startswith("Disallow: /"):
            p = line.split("Disallow:", 1)[1].strip()
            assert p in limits, p
    terms = fx("bia/terms_ka.html")
    assert "ავტომატიზირებული დათვალიერების" in terms and "მონაცემთა ბაზა" in terms
    assert "Tier 2" in TIER2_NOTE and "§2.1" in TIER2_NOTE and "DEFAULT=False" in TIER2_NOTE


# ── categories & resolution ────────────────────────────────────

def _tax_routes():
    return [
        ("https://www.bia.ge/Company/IndustryCategories", "bia/cats.html"),
        ("https://www.bia.ge/", "bia/home.html"),
        ("https://www.bia.ge/EN/Company/IndustryCategories", "bia/cats_en.html"),
        ("https://www.bia.ge/EN", "bia/en_home.html"),
        ("https://www.bia.ge/Company/IndustryCategory/56", "bia/cat56.html"),
        ("https://www.bia.ge/Company/Industry?ServiceCategoryId=56", "bia/cat56_post_p1.html"),
    ]


def test_categories_and_subcategories_dynamic_and_cached():
    api = BiaSource(rate_limit=0)
    calls = stub_get(api, _tax_routes() + [
        ("https://www.bia.ge/Company/IndustryCategory/999999", "bia/notfound_category.html"),
    ])

    cats = api.bia_categories("ka")
    assert len(cats) == 15
    ids = [c["id"] for c in cats]
    assert ids == [56, 57, 58, 61, 62, 64, 65, 66, 68, 70, 71, 74, 78, 80, 89]
    assert set(BiaSource.CATEGORY_MAP.values()) <= set(ids)
    c56 = next(c for c in cats if c["id"] == 56)
    assert c56 == {"id": 56, "name": "ავტობიზნესი", "name_ka": "ავტობიზნესი", "name_en": "",
                   "count": 3142, "url": "https://www.bia.ge/Company/IndustryCategory/56"}
    c89 = cats[-1]
    assert c89["name"] == "არომატული სიროფების წარმოება" and c89["count"] == 0
    assert [c["url"] for c in calls] == ["https://www.bia.ge/Company/IndustryCategories", "https://www.bia.ge/"]

    c56["name"] = "MUTATED"
    cats_again = api.bia_categories("ka")
    assert len(calls) == 2                      # cached per instance
    assert next(c for c in cats_again if c["id"] == 56)["name"] == "ავტობიზნესი"

    cats_en = api.bia_categories("en")
    assert len(calls) == 4
    assert [c["url"] for c in calls[2:]] == ["https://www.bia.ge/EN/Company/IndustryCategories",
                                             "https://www.bia.ge/EN"]
    e56 = next(c for c in cats_en if c["id"] == 56)
    assert e56["name"] == "Auto Business" and e56["name_ka"] == "ავტობიზნესი"
    assert e56["name_en"] == "Auto Business" and e56["count"] == 3142
    assert e56["url"] == "https://www.bia.ge/EN/Company/IndustryCategory/56"
    assert any(c["id"] == 89 and c["name"] == "Aromatic Syrup Production" for c in cats_en)

    subs = api.bia_subcategories(56)
    assert len(calls) == 5                      # category landing fetched once
    assert [s["id"] for s in subs] == [3715, 4824, 2322, 2318, 3290, 2705]
    s0 = subs[0]
    assert s0 == {"id": 3715, "name": "ავტობაზრობა", "count": 7,
                  "url": "https://www.bia.ge/Company/Industry/3715?ServiceCategoryId=56"}
    assert next(s for s in subs if s["id"] == 2322)["count"] == 624
    assert len(api.bia_subcategories(56)) == 6 and len(calls) == 5      # landing cache
    assert api.bia_subcategories(999999)["error_code"] == "not_found"
    assert len(calls) == 6

    for bad in ("", "abc", 0, -1, True, None, "12/34"):
        r = api.bia_subcategories(bad)
        assert r["error_code"] == "bad_input" and r["source"] == "bia"
    assert api.bia_categories("fr")["error_code"] == "bad_input"
    assert len(calls) == 6                      # no request for invalid lang / bad subcategory ids
    _clean_urls([c["url"] for c in calls])

    # layout change on the category index -> structured error, no home request
    api2 = BiaSource(rate_limit=0)
    calls2 = stub_get(api2, [("https://www.bia.ge/Company/IndustryCategories", "bia/login.html")])
    r = api2.bia_categories("ka")
    assert r["error_code"] == "layout_changed" and len(calls2) == 1


def test_category_search_top_by_slug_numeric_name_and_cache():
    # canonical slug -> CATEGORY_MAP 56, no category index requests; landing + POST
    api = BiaSource(rate_limit=0)
    calls = stub_get(api, _tax_routes())
    r = api.search(category="auto_service")
    assert [c["url"] for c in calls] == [
        "https://www.bia.ge/Company/IndustryCategory/56",
        "https://www.bia.ge/Company/Industry?ServiceCategoryId=56",
    ]
    assert calls[1]["method"] == "POST"
    data = calls[1]["data"]
    ids = [v for k, v in data if re.fullmatch(r"Subcategories\[\d+\]\.Id", k)]
    assert ids == ["3715", "4824", "2322", "2318", "3290", "2705"]
    for i in range(6):
        assert (f"Subcategories[{i}].Checked", "true") in data
        assert (f"Subcategories[{i}].Checked", "false") in data
    assert ("Filter.PageNumber", "1") in data and ("Filter.PageLimit", "10") in data
    assert r["source"] == "bia" and r["source_url"] == "https://www.bia.ge/Company/Industry?ServiceCategoryId=56"
    assert r["page"] == 1 and r["pages"] == 2 and r["total"] == 13 and r["limit"] == 10
    assert r["has_more"] is True and r["not_applied"] == []
    assert r["applied"] == {"category": "ავტობიზნესი", "city": "", "query": ""}
    assert "Tier 2" in r["note"] and "§2.1" in r["note"]
    assert len(r["items"]) == 9                # duplicate company id in the response deduped
    assert [i["source_id"] for i in r["items"]][:4] == ["400000001", "400000002", "400000003", "400000004"]
    i0 = r["items"][0]
    assert i0["name"] == "მაგალითი მოტორსი"
    assert i0["categories"] == ["ავტოსერვისი"]
    assert i0["source_url"] == "https://www.bia.ge/Company/400000001"
    assert i0["phones"] == [] and i0["address"] == "" and i0["city"] == ""
    assert set(RECORD_FIELDS) <= set(i0)
    _clean_urls([c["url"] for c in calls])

    # same instance: landing is cached, page 2 only POSTs
    calls = stub_get(api, [("https://www.bia.ge/Company/Industry?ServiceCategoryId=56", "bia/cat56_post_p2.html")])
    r2 = api.search(category="auto_service", page=2)
    assert len(calls) == 1 and calls[0]["method"] == "POST"
    assert ("Filter.PageNumber", "2") in calls[0]["data"]
    assert r2["page"] == 2 and r2["pages"] == 2 and r2["total"] == 13 and r2["has_more"] is False
    assert len(r2["items"]) == 3

    # page beyond computed pages: bia.ge clamps server-side; adapter returns an empty page + note
    api3 = BiaSource(rate_limit=0)
    calls3 = stub_get(api3, _tax_routes())
    r3 = api3.search(category="auto_service", page=3)
    assert len(calls3) == 2 and calls3[1]["method"] == "POST"
    assert r3["items"] == [] and r3["page"] == 3 and r3["pages"] == 2 and r3["total"] == 13
    assert r3["has_more"] is False and "exceeds" in r3["note"] and "clamped" in r3["note"]

    # numeric top id 56: validates against dynamic category index first (cats + home) then landing + POST
    api4 = BiaSource(rate_limit=0)
    calls4 = stub_get(api4, _tax_routes())
    r4 = api4.search(category="56")
    assert [c["url"] for c in calls4] == [
        "https://www.bia.ge/Company/IndustryCategories",
        "https://www.bia.ge/",
        "https://www.bia.ge/Company/IndustryCategory/56",
        "https://www.bia.ge/Company/Industry?ServiceCategoryId=56",
    ]
    assert r4["applied"]["category"] == "ავტობიზნესი" and len(r4["items"]) == 9

    # exact Georgian top category name
    api5 = BiaSource(rate_limit=0)
    calls5 = stub_get(api5, _tax_routes())
    r5 = api5.search(category="ავტობიზნესი")
    assert [c["url"] for c in calls5][:2] == ["https://www.bia.ge/Company/IndustryCategories",
                                              "https://www.bia.ge/"]
    assert len(calls5) == 4 and r5["applied"]["category"] == "ავტობიზნესი" and r5["total"] == 13

    # exact English top category name: loads KA index then EN index and matches
    api6 = BiaSource(rate_limit=0)
    calls6 = stub_get(api6, _tax_routes())
    r6 = api6.search(category="Auto Business")
    assert [c["url"] for c in calls6][:4] == [
        "https://www.bia.ge/Company/IndustryCategories", "https://www.bia.ge/",
        "https://www.bia.ge/EN/Company/IndustryCategories", "https://www.bia.ge/EN",
    ]
    assert len(calls6) == 6 and r6["applied"]["category"] == "ავტობიზნესი" and r6["total"] == 13
    _clean_urls([c["url"] for c in calls6])


def test_category_unknown_invalid_and_empty():
    # unknown name: KA + EN index loaded, _na, no listing
    api = BiaSource(rate_limit=0)
    calls = stub_get(api, _tax_routes())
    r = api.search(category="spaceship")
    assert r["not_applicable"] is True and r["source"] == "bia" and r["items"] == [] and r["total"] == 0
    assert "no top-level category" in r["reason"]
    assert len(calls) == 4

    # numeric <= 89 but not a top id (73) -> tried as a subcategory; soft error page -> not_found
    api2 = BiaSource(rate_limit=0)
    calls2 = stub_get(api2, _tax_routes() + [
        ("https://www.bia.ge/Company/Industry/73?Filter.PageNumber=1&Filter.PageLimit=10",
         "bia/notfound_subcategory.html"),
    ])
    r2 = api2.search(category="73")
    assert r2["error_code"] == "not_found" and r2["source"] == "bia"
    assert len(calls2) == 3
    assert calls2[-1]["url"] == "https://www.bia.ge/Company/Industry/73?Filter.PageNumber=1&Filter.PageLimit=10"

    # invalid subcategory id > 89 -> soft error page (HTTP 200) -> not_found
    api3 = BiaSource(rate_limit=0)
    calls3 = stub_get(api3, [
        ("https://www.bia.ge/Company/Industry/999999?Filter.PageNumber=1&Filter.PageLimit=10",
         "bia/notfound_subcategory.html"),
    ])
    r3 = api3.search(category="999999")
    assert r3["error_code"] == "not_found" and len(calls3) == 1

    # valid zero-company top category 89: landing has a name, zero count and no subcategories
    api4 = BiaSource(rate_limit=0)
    calls4 = stub_get(api4, _tax_routes() + [
        ("https://www.bia.ge/Company/IndustryCategory/89", "bia/cat89.html"),
    ])
    r4 = api4.search(category="89")
    assert r4["items"] == [] and r4["total"] == 0 and r4["pages"] == 1 and r4["has_more"] is False
    assert r4["applied"]["category"] == "არომატული სიროფების წარმოება"
    assert r4["source_url"] == "https://www.bia.ge/Company/IndustryCategory/89"
    assert len(calls4) == 3                    # cats, home, landing; no category POST

    # invalid top category blank page (landing) and missing subcategory in a {cat:sub} pair
    api5 = BiaSource(rate_limit=0)
    calls5 = stub_get(api5, _tax_routes() + [
        ("https://www.bia.ge/Company/IndustryCategory/999999", "bia/notfound_category.html"),
        ("https://www.bia.ge/Company/Industry/999999?ServiceCategoryId=56&Filter.PageNumber=1&Filter.PageLimit=10",
         "bia/notfound_subcategory.html"),
    ])
    r5 = api5.search(category="56:999999")
    assert r5["error_code"] == "not_found" and r5["source"] == "bia"
    r5b = api5.bia_subcategories(999999)
    assert r5b["error_code"] == "not_found"
    _clean_urls([c["url"] for c in calls5])


# ── subcategory listing & filters ──────────────────────────────

def test_subcategory_listing_pagination_clamp_and_pair_syntax():
    api = BiaSource(rate_limit=0)
    calls = stub_get(api, [
        ("https://www.bia.ge/Company/Industry/2322?Filter.PageNumber=1&Filter.PageLimit=10",
         "bia/list_subcategory_p1.html"),
        ("https://www.bia.ge/Company/Industry/2322?Filter.PageNumber=2&Filter.PageLimit=10",
         "bia/list_subcategory_p2.html"),
        ("https://www.bia.ge/Company/Industry/2322?Filter.PageNumber=999&Filter.PageLimit=10",
         "bia/list_subcategory_clamped.html"),
        ("https://www.bia.ge/Company/Industry/2322?ServiceCategoryId=56&Filter.PageNumber=1&Filter.PageLimit=10",
         "bia/list_subcategory_p1.html"),
    ])
    r = api.search(category="2322")
    assert calls[0]["url"] == "https://www.bia.ge/Company/Industry/2322?Filter.PageNumber=1&Filter.PageLimit=10"
    assert r["source_url"] == calls[0]["url"]
    assert r["total"] == 13 and r["pages"] == 2 and r["page"] == 1 and r["limit"] == 10
    assert r["has_more"] is True and r["not_applied"] == []
    assert r["applied"] == {"category": "ავტოსერვისი", "city": "", "query": ""}
    assert "Tier 2" in r["note"] and "§2.1" in r["note"]
    assert len(r["items"]) == 10
    a, b = r["items"][0], r["items"][1]
    assert a["name"] == "მაგალითი მოტორსი" and a["source_id"] == "400000001"
    assert a["categories"] == ["ავტოსერვისი", "ავტომობილებით ვაჭრობა"]
    assert a["source_url"] == "https://www.bia.ge/Company/400000001"
    assert a["phones"] == [] and a["address"] == "" and a["city"] == ""
    assert b["name"] == "მაგალითი ავტო ცენტრი"
    assert b["source_id"] == "400000002" and b["categories"] == ["ავტოსერვისი"]
    assert [x["source_id"] for x in r["items"][2:]] == [f"4000000{i:02d}" for i in range(3, 11)]
    assert all(set(RECORD_FIELDS) <= set(x) for x in r["items"])

    r2 = api.search(category="2322", page=2)
    assert calls[1]["url"].endswith("Filter.PageNumber=2&Filter.PageLimit=10")
    assert r2["page"] == 2 and r2["pages"] == 2 and r2["total"] == 13 and r2["has_more"] is False
    assert [x["source_id"] for x in r2["items"]] == ["400000011", "400000012", "400000013"]

    r3 = api.search(category="2322", page=999)
    assert calls[2]["url"].endswith("Filter.PageNumber=999&Filter.PageLimit=10")
    assert r3["items"] == [] and r3["page"] == 999 and r3["pages"] == 2 and r3["total"] == 13
    assert r3["has_more"] is False and "exceeds" in r3["note"] and "clamped" in r3["note"]

    r4 = api.search(category="56:2322")
    assert calls[3]["url"] == ("https://www.bia.ge/Company/Industry/2322?"
                               "ServiceCategoryId=56&Filter.PageNumber=1&Filter.PageLimit=10")
    assert r4["applied"]["category"] == "ავტოსერვისი" and len(r4["items"]) == 10
    _clean_urls([c["url"] for c in calls])


def test_city_not_applicable_and_bad_inputs():
    api = BiaSource(rate_limit=0)
    calls = stub_get(api, [])
    for kw in ({"city": "batumi"}, {"category": "2322", "city": "batumi"},
               {"query": "EXAMPLE", "city": "თბილისი"},
               {"category": "restaurant", "query": "EXAMPLE", "city": "Tbilisi"}):
        r = api.search(**kw)
        assert r["not_applicable"] is True and r["source"] == "bia"
        assert r["items"] == [] and r["total"] == 0
        assert "login-gated advanced search" in r["reason"] and "anonymously" in r["reason"]
    assert calls == []

    for bad in (0, -1, "x", None, True, 1.5):
        r = api.search(category="2322", page=bad)
        assert r["error_code"] == "bad_input" and r["source"] == "bia"
    r = api.search()
    assert r["error_code"] == "bad_input" and "category or a query" in r["error"]
    r = api.search(category="   ", query="   ")
    assert r["error_code"] == "bad_input"
    r = api.search(query="00000000001")        # 11-digit personal number: refused, never sent
    assert r["error_code"] == "bad_input" and PERSONAL_NO.search(json.dumps(r, ensure_ascii=False)) is None
    r = api.search(category="00000000001")
    assert r["error_code"] == "bad_input" and PERSONAL_NO.search(json.dumps(r, ensure_ascii=False)) is None
    assert calls == []

    # query + subcategory: honest _na, no request
    r = api.search(category="2322", query="EXAMPLE")
    assert r["not_applicable"] is True and "top-level category only" in r["reason"]
    assert calls == []


# ── anonymous search POST session ──────────────────────────────

def test_search_post_session_cookies_token_pagination_and_idcode(monkeypatch):
    routes = [
        ("GET", "Company/Search?", {"fixture": "bia/search_seed.html", "cookies": [
            "ASP.NET_SessionId=sess-abc; path=/; HttpOnly",
            "__RequestVerificationToken=tok-cookie; path=/; HttpOnly",
        ]}),
        ("POST", "Company/Search", "bia/search_post_p1.html"),
    ]
    api = BiaSource(rate_limit=0)
    records, jars, handlers = stub_session(monkeypatch, api, routes)
    r = api.search(query="EXAMPLE MOTORS")
    assert r.get("error") is None
    assert r["source"] == "bia" and r["source_url"] == "https://www.bia.ge/Company/Search"
    assert r["total"] == 12 and r["pages"] == 2 and r["page"] == 1 and r["limit"] == 10
    assert r["has_more"] is True and r["not_applied"] == []
    assert r["applied"] == {"category": "", "city": "", "query": "EXAMPLE MOTORS"}
    assert "Tier 2" in r["note"] and "§2.1" in r["note"]
    assert len(r["items"]) == 10
    assert r["items"][0]["source_id"] == "400000001"
    assert r["items"][0]["source_url"] == "https://www.bia.ge/Company/400000001"
    assert r["items"][0]["categories"] == ["ავტოსერვისი"]
    assert r["items"][-1]["source_id"] == "400000010"

    assert len(records) == 2 and len(jars) == 1
    assert any(isinstance(h, http.cookiejar.CookieJar) or hasattr(h, "cookiejar") for h in handlers)
    assert any(isinstance(h, business_bia_api._BiaNoLoginRedirect) for h in handlers)
    seed, post = records
    assert seed["method"] == "GET"
    assert seed["url"] == "https://www.bia.ge/Company/Search?value=EXAMPLE%20MOTORS&entityId=1"
    assert seed["user_agent"] == business_common.UA and seed["cookie"] is None
    assert post["method"] == "POST" and post["url"] == "https://www.bia.ge/Company/Search"
    assert post["user_agent"] == business_common.UA
    assert post["content_type"].startswith("application/x-www-form-urlencoded")
    assert "ASP.NET_SessionId=sess-abc" in (post["cookie"] or "")
    assert "__RequestVerificationToken=tok-cookie" in (post["cookie"] or "")
    assert post["referer"] == seed["url"]

    pairs = _post_pairs(post["body"])
    pd = dict(pairs)
    assert pd["__RequestVerificationToken"] == "tok-seed-1"
    assert pd["Filter.Query"] == "EXAMPLE MOTORS" and pd["SearchText"] == "EXAMPLE MOTORS"
    assert pd["SearchEntityId"] == "1" and pd["Id"] == ""
    assert pd["Filter.PageNumber"] == "1" and pd["Filter.PageLimit"] == "10"
    cat_ids = [v for k, v in pairs if k.startswith("ServiceCategories[") and k.endswith(".Id")]
    assert cat_ids == ["56", "57", "58", "61", "62", "64", "65", "66", "68", "70", "71", "74", "78", "80"]
    assert not any("Checked" in k for k, _ in pairs)
    assert not any(k in ("UserName", "Password", "Email", "SenderMail", "Body") for k, _ in pairs)
    _clean_urls([x["url"] for x in records])

    # a new search uses a fresh ephemeral cookie jar; cookies never persist on the adapter
    r_again = api.search(query="EXAMPLE MOTORS")
    assert r_again["total"] == 12 and len(jars) == 2 and jars[0] is not jars[1]
    assert records[2]["cookie"] is None      # new jar, seed GET sends no Cookie
    assert "ASP.NET_SessionId=sess-abc" in (records[3]["cookie"] or "")
    assert "tok-cookie" in (records[3]["cookie"] or "")
    assert api._cookies == {}                # no session cookies kept on the adapter

    # page 2
    api2 = BiaSource(rate_limit=0)
    records2, _, _ = stub_session(monkeypatch, api2, [
        ("GET", "Company/Search?", {"fixture": "bia/search_seed.html",
                                    "cookies": ["ASP.NET_SessionId=sess-p2; path=/"]}),
        ("POST", "Company/Search", "bia/search_post_p2.html"),
    ])
    rp2 = api2.search(query="EXAMPLE MOTORS", page=2)
    assert rp2["page"] == 2 and rp2["pages"] == 2 and rp2["total"] == 12 and rp2["has_more"] is False
    assert [i["source_id"] for i in rp2["items"]] == ["400000011", "400000012"]
    pd2 = dict(_post_pairs(records2[1]["body"]))
    assert pd2["Filter.PageNumber"] == "2" and pd2["Filter.PageLimit"] == "10"

    # 9-digit company ID code query (travels as text through the same form)
    api3 = BiaSource(rate_limit=0)
    records3, _, _ = stub_session(monkeypatch, api3, routes)
    rid = api3.search(query="400000001")
    assert records3[0]["url"] == "https://www.bia.ge/Company/Search?value=400000001&entityId=1"
    pdi = dict(_post_pairs(records3[1]["body"]))
    assert pdi["Filter.Query"] == "400000001" and pdi["SearchText"] == "400000001"
    assert pdi["SearchEntityId"] == "1" and pdi["Filter.PageLimit"] == "10"
    assert rid["total"] == 12 and len(rid["items"]) == 10
    assert not PERSONAL_NO.findall(json.dumps(rid, ensure_ascii=False))

    # zero matches is an empty result, not an error
    api4 = BiaSource(rate_limit=0)
    stub_session(monkeypatch, api4, [
        ("GET", "Company/Search?", {"fixture": "bia/search_seed.html",
                                    "cookies": ["ASP.NET_SessionId=sess-e; path=/"]}),
        ("POST", "Company/Search", "bia/search_post_empty.html"),
    ])
    re_ = api4.search(query="NO SUCH COMPANY")
    assert re_.get("error") is None and re_["items"] == [] and re_["total"] == 0
    assert re_["pages"] == 1 and re_["has_more"] is False and re_["page"] == 1
    # search layout change (seed page has no CompaniesFormBox/token)
    api5 = BiaSource(rate_limit=0)
    records5, _, _ = stub_session(monkeypatch, api5, [("GET", "Company/Search?", "bia/cats.html")])
    rl = api5.search(query="EXAMPLE")
    assert rl["error_code"] == "layout_changed" and len(records5) == 1
    # login-only seed page: blocked / requires_login, POST never attempted
    api6 = BiaSource(rate_limit=0)
    records6, _, _ = stub_session(monkeypatch, api6, [("GET", "Company/Search?", "bia/login.html")])
    rl2 = api6.search(query="EXAMPLE")
    assert rl2["error_code"] == "blocked" and rl2.get("login_required") is True
    assert len(records6) == 1 and "Account/Login" not in records6[0]["url"]
    # 302 redirect to login: blocked, login URL never requested
    api7 = BiaSource(rate_limit=0)
    records7, _, _ = stub_session(monkeypatch, api7, [
        ("GET", "Company/Search?", {"fixture": "bia/search_seed.html",
                                    "cookies": ["ASP.NET_SessionId=sess-l; path=/"]}),
        ("POST", "Company/Search", {"error": (302, "Found", "/Account/Login?ReturnUrl=%2FCompany%2FSearch")}),
    ])
    rl3 = api7.search(query="EXAMPLE")
    assert rl3["error_code"] == "blocked" and rl3.get("login_required") is True
    assert len(records7) == 2
    assert [x["url"] for x in records7] == [
        "https://www.bia.ge/Company/Search?value=EXAMPLE&entityId=1",
        "https://www.bia.ge/Company/Search",
    ]


def test_search_category_filter_and_session_errors(monkeypatch):
    routes = [
        ("GET", "Company/Search?", {"fixture": "bia/search_seed.html",
                                    "cookies": ["ASP.NET_SessionId=sess-c; path=/"]}),
        ("POST", "Company/Search", "bia/search_post_cat.html"),
    ]
    api = BiaSource(rate_limit=0)
    records, _, _ = stub_session(monkeypatch, api, routes)
    r = api.search(query="EXAMPLE", category="auto_service")
    assert r.get("error") is None and r["total"] == 7 and r["pages"] == 1 and r["has_more"] is False
    assert r["page"] == 1 and len(r["items"]) == 3
    assert r["applied"] == {"category": "ავტობიზნესი", "city": "", "query": "EXAMPLE"}
    assert r["not_applied"] == []
    pairs = _post_pairs(records[1]["body"])
    assert ("ServiceCategories[0].Id", "56") in pairs
    assert ("ServiceCategories[0].Checked", "true") in pairs
    assert not any(k.endswith(".Checked") and v != "true" for k, v in pairs)
    assert sum(1 for k, _ in pairs if k.startswith("ServiceCategories[") and k.endswith(".Id")) == 14

    # a second canonical slug maps to another checked top category (66), one Checked=true only
    records.clear()
    r2 = api.search(query="EXAMPLE", category="cafe_bar")
    assert r2["applied"]["category"] == "რესტორნები, ბარები"
    pairs2 = _post_pairs(records[1]["body"])
    checked = [(k, v) for k, v in pairs2 if k.endswith(".Checked")]
    assert checked == [("ServiceCategories[7].Checked", "true")]
    _clean_urls([x["url"] for x in records])

    # session HTTP errors -> structured codes; challenge is never worked around
    for val, code in (
        ({"error": (403, "Forbidden", None)}, "blocked"),
        ({"error": (429, "Too Many Requests", None)}, "rate_limited"),
        ({"error": (500, "Internal Server Error", None)}, "http_error"),
        ({"raw": "<html><head><title>Just a moment...</title></head><body>cf-challenge</body></html>"},
         "captcha_required"),
    ):
        api2 = BiaSource(rate_limit=0)
        recs, _, _ = stub_session(monkeypatch, api2, [("GET", "Company/Search?", val)])
        rr = api2.search(query="EXAMPLE")
        assert rr.get("error_code") == code and code in ERROR_CODES and rr["source"] == "bia"
        assert len(recs) == 1


# ── company detail ─────────────────────────────────────────────

def test_detail_active_all_fields():
    api = BiaSource(rate_limit=0)
    calls = stub_get(api, [("https://www.bia.ge/Company/400000001", "bia/detail_active.html")])
    r = api.company("400000001")
    assert calls[0]["url"] == "https://www.bia.ge/Company/400000001"
    assert r.get("found") is True and r["source"] == "bia"
    assert r["source_id"] == "400000001" and r["source_url"] == "https://www.bia.ge/Company/400000001"
    assert set(RECORD_FIELDS) <= set(r)
    assert r["name"] == "EXAMPLE MOTORS"
    assert r["legal_form"] == "შ.პ.ს. (შეზღუდული პასუხისმგებლობის საზოგადოება)"
    assert r["id_code"] == "400000001" and r["entity_kind"] == "legal_entity"
    assert r["categories"] == ["ავტობიზნესი"]
    assert r["nace"] == "45.20.0, 45.32.0"
    assert r["city"] == "თბილისი" and r["city_slug"] == "tbilisi" and r["region"] == "tbilisi"
    assert r["address"].startswith("0172, თბილისი, გლდანი-ნაძალადევის რაიონი")
    assert r["phones"] == ["+995555000011", "+995555000012"]
    assert r["emails"] == ["info@example.ge", "sales@example.ge"]
    assert r["website"] == "https://example.ge"
    assert r["socials"] == ["https://www.facebook.com/examplemotors",
                            "https://www.linkedin.com/company/examplemotors",
                            "https://www.youtube.com/examplemotors"]
    assert "მაგალითი აღწერილობა" in r["description"]
    ex = r["extra"]
    expected_keys = {
        "trademarks", "brands", "registration_number", "registered", "registration_authority",
        "status", "working_hours", "products_services", "categories_ids", "subcategories",
        "nace_2004", "nace_2016", "branches", "branches_total", "branches_truncated",
        "service_centers", "service_centers_total", "service_centers_truncated",
        "tender_status", "tender_history", "tender_history_total", "tender_history_truncated",
        "tender_history_status", "last_updated", "logo", "suspended", "profile_fill",
        "contact_address", "websites",
    }
    assert expected_keys <= set(ex)
    assert ex["trademarks"] == ["Example Mark", "Example Motors"]
    assert ex["brands"] == ["Example Brand", "Second Brand"]
    assert ex["registration_number"] == "2/4-0001"
    assert ex["registered"] == "2012-11-15"
    assert ex["registration_authority"] == "სსიპ საჯარო რეესტრის ეროვნული სააგენტო"
    assert ex["status"] == "ფუნქციონირებადი"
    assert ex["working_hours"] == ["ორშაბათი - პარასკევი: 09:00 - 18:00", "შაბათი: 10:00 - 15:00"]
    assert ex["products_services"] == ["სერვისი - ავტოსერვისი", "პროდუქტი - სათადარიგო ნაწილები"]
    assert ex["categories_ids"] == [56]
    assert ex["subcategories"] == [{"id": 2322, "name": "ავტოსერვისი"}, {"id": 3715, "name": "ავტობაზრობა"}]
    assert ex["nace_2004"] == [
        {"name": "ავტომობილების ტექნიკური მომსახურება და რემონტი", "code": "50.2"},
        {"name": "ავტონაწილებით ვაჭრობა", "code": "50.3"},
    ]
    assert ex["nace_2016"] == [
        {"name": "ავტომობილების ტექნიკური მომსახურება და რემონტი", "code": "45.20.0"},
        {"name": "საავტომობილო ნაწილებით ვაჭრობა", "code": "45.32.0"},
    ]
    assert ex["branches_total"] == 2 and ex["branches_truncated"] is False and len(ex["branches"]) == 2
    br1, br2 = ex["branches"]
    assert br1["name"] == "EXAMPLE MOTORS თბილისი" and br1["address"].startswith("0172, თბილისი")
    assert br1["working_hours"] == ["ორშაბათი - პარასკევი: 09:00 - 18:00"]
    assert br1["contacts"] == {"phones": [], "emails": [], "websites": [], "socials": []}
    assert br2["contacts"]["phones"] == ["+995 555 000 012"]
    assert br2["contacts"]["emails"] == ["info@example.ge", "sales@example.ge"]
    assert br2["contacts"]["websites"] == ["https://example.ge"]
    assert br2["contacts"]["socials"] == ["https://www.facebook.com/examplemotorsbatumi"]
    assert ex["service_centers_total"] == 1 and len(ex["service_centers"]) == 1
    assert ex["service_centers"][0]["name"] == "EXAMPLE SERVICE CENTER"
    assert ex["tender_status"] == "აცხადებს ტენდერებს"
    assert ex["tender_history_total"] == 2 and ex["tender_history_truncated"] is False
    assert ex["tender_history"][0] == {
        "period": "12/03/2020 - 15/05/2020", "start": "2020-03-12", "end": "2020-05-15",
        "name": "T0001 - ტენდერი მაგალითისთვის", "categories": ["სატესტო კატეგორია - 31100000"],
    }
    assert ex["tender_history"][1]["name"].startswith("T0002")
    assert ex["tender_history_status"] == ""
    assert ex["last_updated"] == "2026-04-24"
    assert ex["logo"] == "https://www.bia.ge/CompanyMedia.ashx?Id=6702.png"
    assert ex["suspended"] is False and ex["profile_fill"] == "100%"
    assert ex["contact_address"].startswith("0120, თბილისი, ისანი-სამგორის რაიონი")
    assert ex["websites"] == ["https://example.ge", "https://example.ge/catalog"]

    text = json.dumps(r, ensure_ascii=False)
    assert not PERSONAL_NO.findall(text)
    for leaked in ("Shared/MailTo", "tok-contact-form", "sitekey-placeholder", "not-access-text",
                   "tpManagement", "tpMarketing", "tpFinance", "PrExchange", "LogCompanyVisit"):
        assert leaked not in text, leaked
    _clean_urls([c["url"] for c in calls])


def test_detail_minimal_suspended_and_english():
    api = BiaSource(rate_limit=0)
    stub_get(api, [("https://www.bia.ge/Company/400000002", "bia/detail_minimal.html")])
    r = api.company("400000002")
    assert r["found"] is True and r["name"] == "EXAMPLE MINIMAL"
    assert r["id_code"] == "400000002" and r["legal_form"] == "ი/მ (ინდივიდუალური მეწარმე)"
    assert r["city"] == "რუსთავი" and r["city_slug"] == "rustavi" and r["region"] == "kvemo_kartli"
    assert r["address"] == "3700, ქვემო ქართლი, რუსთავი, მაგალითის ქ. 7"
    assert r["phones"] == ["+995555000013"] and r["emails"] == [] and r["website"] == ""
    assert r["socials"] == [] and r["categories"] == ["ავტობიზნესი"] and r["nace"] == "45.20.0"
    assert r["description"] == ""
    ex = r["extra"]
    assert ex["brands"] == [] and ex["working_hours"] == [] and ex["branches"] == []
    assert ex["service_centers"] == [] and ex["tender_history"] == []
    assert ex["tender_status"] == "არ აცხადებს ტენდერებს"
    assert ex["tender_history_status"] == "არ აცხადებს ტენდერებს"
    assert ex["registration_number"] == "" and ex["registered"] == ""
    assert ex["logo"] == "" and ex["suspended"] is False and ex["profile_fill"] == "55.00%"
    assert ex["products_services"] == ["სერვისი - ავტოსერვისი"]
    assert ex["branches_total"] == 0 and ex["branches_truncated"] is False

    api2 = BiaSource(rate_limit=0)
    stub_get(api2, [("https://www.bia.ge/Company/400000005", "bia/detail_suspended.html")])
    rs = api2.company("400000005")
    assert rs["found"] is True and rs["name"] == "EXAMPLE SUSPENDED"
    assert rs["id_code"] == "400000005"
    exs = rs["extra"]
    assert exs["status"] == "შეჩერებული" and exs["suspended"] is True
    assert exs["working_hours"] == [] and rs["phones"] == [] and rs["website"] == ""
    assert rs["emails"] == [] and rs["socials"] == []
    assert rs["categories"] == ["ავტობიზნესი", "სამშენებლო პროდუქცია, მშენებლობა და უძრავი ქონება"]
    assert rs["city_slug"] == "tbilisi" and rs["address"].startswith("0179, თბილისი")
    assert exs["products_services"] == ["სერვისი - კომერციული ფართის იჯარა"]
    assert exs["tender_status"] == "უცნობია" and exs["tender_history"] == []
    assert exs["logo"] == "" and exs["profile_fill"] == "88.24%"

    api3 = BiaSource(rate_limit=0)
    stub_get(api3, [("https://www.bia.ge/Company/400000001", "bia/detail_en.html")])
    ren = api3.company("400000001")
    assert ren["found"] is True and ren["name"] == "EXAMPLE MOTORS"
    assert ren["id_code"] == "400000001"            # EN label is "VAT Number:" but value is the ID code
    assert ren["legal_form"] == "LLC (Limited Liability Company)"
    assert ren["city_slug"] == "tbilisi" and ren["address"].startswith("0172, Tbilisi")
    assert ren["phones"] == ["+995555000011"] and ren["website"] == "" and ren["emails"] == []
    assert ren["categories"] == ["Auto Business"] and ren["nace"] == "50.2"
    exen = ren["extra"]
    assert exen["status"] == "Operating" and exen["suspended"] is False
    assert exen["working_hours"] == ["Monday - Sunday: 10:00 - 19:00"]
    assert exen["subcategories"] == [{"id": 2322, "name": "Auto services"}]
    assert exen["trademarks"] == ["Example Mark"] and exen["brands"] == []
    assert exen["nace_2004"] == [{"name": "Maintenance and repair of motor vehicles", "code": "50.2"}]
    assert exen["nace_2016"] == []
    assert exen["branches"] == [] and exen["service_centers"] == []
    assert exen["tender_status"] == "Does not announcing tenders"
    assert exen["tender_history_status"] == "Does not announcing tenders"
    assert exen["last_updated"] == "2026-04-24"
    assert exen["registration_number"] == "2/4-0002" and exen["registered"] == "2012-11-15"


def test_detail_large_profile_is_bounded():
    api = BiaSource(rate_limit=0)
    calls = stub_get(api, [("https://www.bia.ge/Company/400000004", "bia/detail_large.html")])
    r = api.company("400000004")
    assert r["found"] is True and r["name"] == "EXAMPLE LARGE"
    ex = r["extra"]
    assert len(calls) == 1
    assert len(ex["branches"]) == BiaSource.MAX_BRANCHES == 20
    assert ex["branches_total"] == 25 and ex["branches_truncated"] is True
    assert ex["branches"][0]["name"] == "EXAMPLE BRANCH 01"
    assert ex["branches"][-1]["name"] == "EXAMPLE BRANCH 20"
    assert all("EXAMPLE BRANCH 25" not in b["label"] for b in ex["branches"])
    assert len(ex["service_centers"]) == BiaSource.MAX_SERVICE_CENTERS == 20
    assert ex["service_centers_total"] == 25 and ex["service_centers_truncated"] is True
    assert len(ex["tender_history"]) == BiaSource.MAX_TENDER_HISTORY == 10
    assert ex["tender_history_total"] == 12 and ex["tender_history_truncated"] is True
    assert ex["tender_history"][0]["name"] == "T0001 - მაგალითი 01"
    assert ex["tender_history"][-1]["name"] == "T0010 - მაგალითი 10"
    assert len(json.dumps(r, ensure_ascii=False)) < 30_000
    assert not PERSONAL_NO.findall(json.dumps(r, ensure_ascii=False))


def test_detail_soft_404_layout_bad_id_and_scrubbing():
    api = BiaSource(rate_limit=0)
    calls = stub_get(api, [("https://www.bia.ge/Company/999999999", "bia/notfound_company.html")])
    r = api.company("999999999")
    assert r == {"found": False, "source": "bia", "source_id": "999999999",
                 "source_url": "https://www.bia.ge/Company/999999999"}
    assert len(calls) == 1

    api2 = BiaSource(rate_limit=0)
    stub_get(api2, [("https://www.bia.ge/Company/400000001", "bia/layout_changed.html")])
    rl = api2.company("400000001")
    assert rl["error_code"] == "layout_changed" and rl["source"] == "bia"
    assert "Company/400000001" in rl["url"]

    api3 = BiaSource(rate_limit=0)
    calls3 = stub_get(api3, [("https://www.bia.ge/Company/400000001", "bia/detail_active.html")])
    for bad in ("", "abc", "12/34", "-1", None, True, "00000000001", "123456789012"):
        rr = api3.company(bad)
        assert rr["error_code"] == "bad_input" and rr["source"] == "bia"
        assert not PERSONAL_NO.findall(json.dumps(rr, ensure_ascii=False))
    assert calls3 == []
    ri = api3.company(400000001)                 # integer id is accepted as the numeric id
    assert ri["found"] is True and ri["source_id"] == "400000001"

    # synthetic 11-digit personal number in raw detail HTML is scrubbed everywhere in the output
    scrub_html = """<!DOCTYPE html><html lang="ka"><head>
      <meta property="og:url" content="https://www.bia.ge/Company/400000006" />
      <title>EXAMPLE SCRUB - BIA</title></head><body>
      <div id="CompanyNameBox">EXAMPLE SCRUB 00000000001</div>
      <div id="TabPanelBox"><ul id="TabPanel"><li id="tpAboutCompany" class="tab-panel">
        <table><tr><td><span class="data-title">საიდენტიფიკაციო კოდი:</span>
          <span class="data-list">00000000001</span></td>
          <td><span class="data-title">იურიდიული მისამართი:</span>
          <span class="data-list">0100, თბილისი, მაგალითის ქ. 00000000001</span></td></tr>
          <tr><td><span class="data-title">აღწერილობა:</span>
          <span class="data-list">დარეკეთ 00000000001 ნომერზე</span></td></tr>
          <tr><td><span class="data-title">პროდუქტები:</span>
          <ul class="data-list"><li>სერვისი - 00000000001</li></ul></td></tr>
        </table></li><li id="tpManagement"></li></ul></div>
      <div id="ContactsBox"><table class="body"><tr>
        <td class="data-icon"><img data-title="მისამართი" /></td>
        <td class="data-list">0100, თბილისი, მაგალითის ქ. 00000000001</td></tr></table></div>
      </body></html>"""
    api4 = BiaSource(rate_limit=0)
    stub_get(api4, [("https://www.bia.ge/Company/400000006", "RAW:" + scrub_html)])
    rs = api4.company("400000006")
    assert rs["found"] is True
    assert rs["id_code"] == "" and rs.get("id_code_withheld") is True
    assert "[number withheld]" in rs["name"] and "[number withheld]" in rs["description"]
    assert "[number withheld]" in rs["address"]
    out = json.dumps(rs, ensure_ascii=False)
    assert not PERSONAL_NO.findall(out)
    assert "00000000001" not in out


# ── HTTP errors, privacy & synthetic fixtures ──────────────────

class _Resp:
    status = 200

    def __init__(self, body):
        self._body = body.encode("utf-8")

    def read(self, n=-1):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_http_errors_structured_get(monkeypatch):
    seen = []
    state = {"mode": 403}

    def urlopen(req, timeout=None):
        seen.append(req.full_url)
        assert req.get_header("User-agent") == business_common.UA
        if state["mode"] == "challenge":
            return _Resp("<html><head><title>Just a moment...</title></head><body>cf-challenge</body></html>")
        raise urllib.error.HTTPError(req.full_url, state["mode"], "Blocked", {}, None)

    monkeypatch.setattr(business_common.urllib.request, "urlopen", urlopen)
    for mode, code in ((403, "blocked"), (429, "rate_limited"), ("challenge", "captcha_required"),
                       (500, "http_error"), (404, "not_found")):
        state["mode"] = mode
        api = BiaSource(rate_limit=0)
        n = len(seen)
        r = api.search(**api.HEALTH_QUERY)
        assert r.get("error_code") == code and code in ERROR_CODES
        assert r["source"] == "bia" and len(seen) == n + 1
        assert seen[-1].startswith("https://www.bia.ge/Company/Industry/2322?")
    _clean_urls(seen)


def test_fixtures_are_synthetic_and_outputs_have_no_personal_numbers():
    fdir = FIX / MINE
    files = sorted(fdir.glob("*"))
    names = {p.name for p in files}
    required = {
        "robots.txt", "terms_ka.html", "cats.html", "home.html", "cats_en.html", "en_home.html",
        "cat56.html", "cat89.html", "notfound_category.html", "notfound_subcategory.html",
        "notfound_company.html", "layout_changed.html", "login.html",
        "list_subcategory_p1.html", "list_subcategory_p2.html", "list_subcategory_clamped.html",
        "cat56_post_p1.html", "cat56_post_p2.html",
        "search_seed.html", "search_post_p1.html", "search_post_p2.html", "search_post_cat.html",
        "search_post_empty.html",
        "detail_active.html", "detail_minimal.html", "detail_suspended.html", "detail_large.html",
        "detail_en.html",
    }
    assert required <= names
    email_re = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
    for p in files:
        text = p.read_text(encoding="utf-8")
        assert p.stat().st_size < 150_000, p.name
        assert not PERSONAL_NO.findall(text), p.name
        for e in email_re.findall(text):
            assert e.endswith("@example.ge"), (p.name, e)
        for href in re.findall(r'href="tel:([^"]+)"', text):
            dnum = re.sub(r"\D", "", href)
            assert re.fullmatch(r"(995)?5550000\d\d", dnum), (p.name, href)
        for run in re.findall(r"(?<![\d+])\d{9}(?!\d)", text):
            assert re.fullmatch(r"4000000\d\d|999999999", run), (p.name, run)

    outs = []
    api = BiaSource(rate_limit=0)
    stub_get(api, [("https://www.bia.ge/Company/400000001", "bia/detail_active.html")])
    outs.append(api.company("400000001"))
    api = BiaSource(rate_limit=0)
    stub_get(api, [("https://www.bia.ge/Company/400000005", "bia/detail_suspended.html")])
    outs.append(api.company("400000005"))
    api = BiaSource(rate_limit=0)
    stub_get(api, [("https://www.bia.ge/Company/400000004", "bia/detail_large.html")])
    outs.append(api.company("400000004"))
    api = BiaSource(rate_limit=0)
    stub_get(api, [("https://www.bia.ge/Company/400000001", "bia/detail_en.html")])
    outs.append(api.company("400000001"))
    api = BiaSource(rate_limit=0)
    stub_get(api, [("https://www.bia.ge/Company/Industry/2322?Filter.PageNumber=1&Filter.PageLimit=10",
                    "bia/list_subcategory_p1.html")])
    outs.append(api.search(category="2322"))
    text = json.dumps(outs, ensure_ascii=False)
    assert not PERSONAL_NO.findall(text)
    assert "bia.ge@" not in text and "@bia.ge" not in text


if __name__ == "__main__":
    from _harness import run
    run(globals())
