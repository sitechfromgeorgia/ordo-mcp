"""Offline tests for business_catalogs_more_api.py: ExpertClubSource, LariSource and MarketSource.

Fixtures under tests/fixtures/business/{expertclub,lari,market}/ mirror pages captured on
2026-12-21 with the project's own User-Agent, trimmed to a few entries and sanitized so every
business name, address, phone, e-mail and internal ID is synthetic (phones 555 00 00 NN / (+995
555) 00 00 NN, e-mails …@example.ge, internal catalogue IDs 90000N). No network I/O: every test
stubs _get (or urlopen for the HTTP-error tests). Run from the repo root:

    uv run python tests/test_business_catalogs_more.py
    uvx pytest -q tests/test_business_catalogs_more.py
"""

import json
import re
import sys
import urllib.error
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import business_common  # noqa: E402
from business_catalogs_more_api import (CHECKED, SOURCES, ExpertClubSource, LariSource,  # noqa: E402
                                        MarketSource)
from business_common import CATEGORIES, CITIES, ERROR_CODES, RECORD_FIELDS  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "business"
MINE = ("expertclub", "lari", "market")
PERSONAL_NO = re.compile(r"(?<![\d+.])\d{11}(?!\d)")
LARI_LANDING = "https://www.lari.ge/?page=menu&type=12"
LARI_HOTEL_QUERY = "სასტუმრო"
LARI_HOTEL_QUERY_ENC = urllib.parse.quote(LARI_HOTEL_QUERY, safe="")


def fx(rel: str) -> str:
    return (FIX / rel).read_text(encoding="utf-8")


def stub(api, routes):
    """routes: [(url substring, fixture path | "RAW:<body>" | error dict)] - first match wins; logs URLs."""
    calls = []

    def get(url, headers=None, data=None, json_body=None):
        calls.append(url)
        for key, val in routes:
            if key in url:
                if isinstance(val, dict):
                    return None, val
                return (val[4:] if val.startswith("RAW:") else fx(val)), None
        raise AssertionError(f"unexpected URL {url}")
    api._get = get
    return calls


def not_found(api):
    return api._err("HTTP 404 Not Found", "not_found", http_status=404)


# ── contract ────────────────────────────────────────────────────

def test_sources_contract():
    assert [c.KEY for c in SOURCES] == ["expertclub", "lari", "market"]
    assert len({c.HOST for c in SOURCES}) == len(SOURCES)                  # one class = one host
    assert CHECKED == "2026-12-21"
    for cls in SOURCES:
        info = cls().info()
        assert cls.KEY and cls.HOST and cls.LABEL and cls.COVERAGE and cls.LIMITS, cls
        assert cls.TIER in (1, 2) and isinstance(cls.DEFAULT, bool)
        assert cls.ACCESS in ("json_api", "html", "html+jsonld")
        assert cls.GIVES and set(cls.GIVES) <= set(RECORD_FIELDS), cls
        assert cls.FILTERS and set(cls.FILTERS) <= {"category", "city", "query"}
        assert "robots.txt" in cls.LIMITS and CHECKED in cls.LIMITS
        assert isinstance(cls.HEALTH_QUERY, dict) and info["source"] == cls.KEY
        assert info["pacing_seconds"] >= 1.3
        if hasattr(cls, "CATEGORY_MAP"):
            assert cls.CATEGORY_MAP and set(cls.CATEGORY_MAP) <= set(CATEGORIES), cls
    # expertclub: Tier 1 default; robots closes only the two redirect prefixes; JS-only search
    assert ExpertClubSource.HOST == "expertclub.ge"
    assert ExpertClubSource.TIER == 1 and ExpertClubSource.DEFAULT is True
    assert ExpertClubSource.ACCESS == "html+jsonld"
    assert ExpertClubSource.FILTERS == ("category", "city")
    assert "/x/na" in ExpertClubSource.LIMITS and "/x/no/" in ExpertClubSource.LIMITS
    assert "JavaScript-only" in ExpertClubSource.LIMITS and "Bulk copying" in ExpertClubSource.LIMITS
    assert ExpertClubSource.CATEGORY_MAP["restaurant"] == "restaurants"
    assert ExpertClubSource.CATEGORY_MAP["dental"] == "dental-clinics"
    assert ExpertClubSource.CATEGORY_MAP["pharmacy"] == "pharmacies"
    assert ExpertClubSource.CATEGORY_MAP["beauty"] == "beauty-salons"
    assert ExpertClubSource.CATEGORY_MAP["auto_service"] == "auto-repair-shops"
    assert ExpertClubSource.CATEGORY_MAP["hotel"] == "hotels"
    assert ExpertClubSource.CATEGORY_MAP["cafe_bar"] == "cafes"
    assert set(ExpertClubSource.CATEGORY_MAP.values()) <= set(ExpertClubSource.SITE_PARENT)
    assert set(ExpertClubSource.SITE_PARENT.values()) <= set(ExpertClubSource.PARENT_SLUGS)
    assert len(ExpertClubSource.SITE_CITIES) == 39
    assert set(ExpertClubSource.CITY_MAP) <= set(CITIES)
    assert {"tbilisi", "batumi", "kutaisi", "telavi"} <= set(ExpertClubSource.CITY_MAP)
    # lari: opt-in Tier 2, ToS republication clause quoted, no detail lookup
    assert LariSource.HOST == "www.lari.ge" and LariSource.BASE == "https://www.lari.ge"
    assert LariSource.TIER == 2 and LariSource.DEFAULT is False
    assert "Opt-in Tier 2" in LariSource.LIMITS and "written sanction" in LariSource.LIMITS
    assert "Republication" in LariSource.LIMITS and "stale" in LariSource.LIMITS.lower()
    assert "company" not in LariSource.__dict__                            # base adapter answers bad_input
    assert hasattr(LariSource, "categories") and hasattr(LariSource, "_pick_category")
    # market: opt-in Tier 2, robots 404 noted, legacy/staleness noted, no detail lookup
    assert MarketSource.HOST == "market.ge" and MarketSource.BASE == "https://market.ge"
    assert MarketSource.TIER == 2 and MarketSource.DEFAULT is False
    assert "Opt-in Tier 2" in MarketSource.LIMITS and "HTTP 404" in MarketSource.LIMITS
    assert "stale" in MarketSource.LIMITS.lower() and "low coverage" in MarketSource.LIMITS.lower()
    assert "no 9-digit ID codes" in MarketSource.LIMITS
    assert "company" not in MarketSource.__dict__
    assert hasattr(MarketSource, "categories") and hasattr(MarketSource, "_pick_category")


def test_bad_page_is_bad_input():
    for cls in SOURCES:
        api = cls()
        calls = stub(api, [])
        for bad in (0, -1, "x", None, True):
            r = api.search(**api.HEALTH_QUERY, page=bad)
            assert r["error_code"] == "bad_input" and r["source"] == cls.KEY, (cls, bad)
        assert calls == []


# ── expertclub.ge ───────────────────────────────────────────────

def expertclub():
    api = ExpertClubSource()
    calls = stub(api, [
        ("/georgia/tbilisi/restaurants/2", "expertclub/list_tbilisi_restaurants_p2.html"),
        ("/georgia/tbilisi/restaurants", "expertclub/list_tbilisi_restaurants.html"),
        ("/catalogue/health/dental-clinics", "expertclub/list_cat_dental.html"),
        ("/company/example-dental-tbilisi", "expertclub/detail_dental.html"),
        ("/company/example-bistro-tbilisi", "expertclub/detail_food.html"),
        ("/georgia/", "expertclub/list_tbilisi_restaurants.html"),
        ("/catalogue/", "expertclub/list_cat_dental.html"),
        ("/company/", not_found(api)),
    ])
    return api, calls


def test_expertclub_listing_and_pagination():
    api, calls = expertclub()
    r = api.search(category="restaurant", city="tbilisi")
    assert calls == ["https://expertclub.ge/georgia/tbilisi/restaurants"]
    assert r["source"] == "expertclub" and r["source_url"] == calls[0]
    assert r["total"] == 60 and r["page"] == 1 and r["has_more"] is True and len(r["items"]) == 2
    assert r["applied"] == {"category": "restaurants", "city": "Tbilisi", "query": ""}
    assert r["not_applied"] == []
    a, b = r["items"]
    assert set(RECORD_FIELDS) <= set(a)
    assert a["name"] == "Example Bistro" and a["categories"] == ["Restaurant"]
    assert a["address"] == "1 Example Street"
    assert a["city"] == "Tbilisi" and a["city_slug"] == "tbilisi" and a["region"] == "tbilisi"
    assert a["phones"] == [] and a["emails"] == [] and a["website"] == "" and a["id_code"] == ""
    assert a["source_id"] == "example-bistro-tbilisi" and a["source"] == "expertclub"
    assert a["source_url"] == "https://expertclub.ge/company/example-bistro-tbilisi"
    assert "Mon 09:00" in a["description"] and a["lat"] is None and a["lon"] is None
    assert b["name"] == "Sample Restaurant" and b["categories"] == ["Georgian restaurant"]
    r2 = api.search(category="restaurant", city="tbilisi", page=2)
    assert calls[-1] == "https://expertclub.ge/georgia/tbilisi/restaurants/2"
    assert r2["page"] == 2 and r2["has_more"] is False and r2["total"] == 60
    assert r2["items"][0]["name"] == "Second Page Bistro"
    assert all("/x/no/" not in u and "/x/na" not in u for u in calls)


def test_expertclub_category_mapping_and_raw_slugs():
    api, calls = expertclub()
    cases = {
        "restaurant": "restaurants", "რესტორნები": "restaurants", "restaurants": "restaurants",
        "dental": "dental-clinics", "pharmacy": "pharmacies", "beauty": "beauty-salons",
        "auto_service": "auto-repair-shops", "hotel": "hotels", "cafe_bar": "cafes",
        "georgian-restaurants": "georgian-restaurants",
    }
    for text, slug in cases.items():
        r = api.search(category=text, city="tbilisi")
        assert calls[-1] == f"https://expertclub.ge/georgia/tbilisi/{slug}", text
        assert r["applied"]["category"] == slug
    # category-only requests use the live group path /catalogue/{group}/{sub}
    r = api.search(category="dental")
    assert calls[-1] == "https://expertclub.ge/catalogue/health/dental-clinics"
    assert r["total"] == 45 and r["has_more"] is True and len(r["items"]) == 2
    assert r["applied"] == {"category": "dental-clinics", "city": "", "query": ""}
    assert r["items"][0]["name"] == "A1 Example Dental"
    assert r["items"][0]["address"] == "15 Example Street, Tbilisi"
    assert r["items"][0]["city"] == "Tbilisi" and r["items"][0]["city_slug"] == "tbilisi"
    assert r["items"][0]["categories"] == ["Dental clinic"]
    r = api.search(category="dental", page=2)
    assert calls[-1] == "https://expertclub.ge/catalogue/health/dental-clinics/2"
    r = api.search(category="dental-clinics")                              # raw site subcategory slug
    assert calls[-1] == "https://expertclub.ge/catalogue/health/dental-clinics"
    assert r["items"][0]["name"] == "A1 Example Dental"


def test_expertclub_city_mapping_and_region():
    api, calls = expertclub()
    for city, slug, name, region in (
            ("tbilisi", "tbilisi", "Tbilisi", "tbilisi"),
            ("Batumi", "batumi", "Batumi", "adjara"),
            ("ქუთაისი", "kutaisi", "Kutaisi", "imereti"),
            ("Sighnaghi", "sighnaghi", "Sighnaghi", "kakheti")):
        r = api.search(category="hotel", city=city)
        assert calls[-1] == f"https://expertclub.ge/georgia/{slug}/hotels", city
        assert r["applied"]["city"] == name
        assert r["items"][0]["city"] == name and r["items"][0]["region"] == region
    # site cities outside business_common.CITIES still resolve by their live slug/name
    r = api.search(category="hotel", city="sachkhere")
    assert calls[-1] == "https://expertclub.ge/georgia/sachkhere/hotels"
    assert r["applied"]["city"] == "Sachkhere" and r["items"][0]["city"] == "Sachkhere"
    assert r["items"][0]["region"] == "imereti"
    n = len(calls)
    for city in ("gonio", "ჩაქვი", "stepantsminda", "atlantis"):
        r = api.search(category="hotel", city=city)
        assert r.get("not_applicable") is True and "error" not in r and r["items"] == [], city
        assert "no city" in r["reason"] and r["source"] == "expertclub"
    assert len(calls) == n                                             # nothing requested for unknown city


def test_expertclub_not_applicable_and_bad_input():
    api, calls = expertclub()
    reason = "expertclub.ge name search is JavaScript-only; use category + city and company(slug)"
    r = api.search(query="dent")
    assert r["not_applicable"] is True and r["reason"] == reason and r["source"] == "expertclub"
    r = api.search(category="restaurant", city="tbilisi", query="dent")
    assert r["not_applicable"] is True and r["reason"] == reason
    r = api.search(city="tbilisi")
    assert r["not_applicable"] is True and "category" in r["reason"]
    assert api.search()["error_code"] == "bad_input"
    assert calls == []
    for cat in ("health", "food-drink"):
        r = api.search(category=cat)
        assert r["not_applicable"] is True and "group" in r["reason"] and calls == []
    r = api.search(category="zz zz")
    assert r["not_applicable"] is True and calls == []
    r = api.search(category="my-custom-slug")                           # raw slug without a known group
    assert r["not_applicable"] is True and calls == []


def test_expertclub_raw_category_with_city_and_past_end():
    api = ExpertClubSource()
    calls = stub(api, [("/georgia/tbilisi/my-custom-slug", not_found(api))])
    r = api.search(category="my-custom-slug", city="tbilisi")
    assert calls == ["https://expertclub.ge/georgia/tbilisi/my-custom-slug"]
    assert r["not_applicable"] is True and "no listing" in r["reason"]
    # deep page: the site answers HTTP 404 -> an empty page, not an error
    api = ExpertClubSource()
    calls = stub(api, [("/georgia/tbilisi/restaurants/3", not_found(api))])
    r = api.search(category="restaurant", city="tbilisi", page=3)
    assert calls == ["https://expertclub.ge/georgia/tbilisi/restaurants/3"]
    assert r["items"] == [] and r["has_more"] is False and "error" not in r and "404" in r["note"]


def test_expertclub_company_detail():
    api, calls = expertclub()
    d = api.company("example-dental-tbilisi")
    assert calls == ["https://expertclub.ge/company/example-dental-tbilisi"]
    assert d["found"] is True and d["source"] == "expertclub" and d["source_id"] == "example-dental-tbilisi"
    assert d["name"] == "Example Dental" and d["categories"] == ["Dental clinic", "Dentist"]
    assert d["address"] == "1 Example Street" and d["city"] == "Tbilisi"
    assert d["city_slug"] == "tbilisi" and d["region"] == "tbilisi"
    assert d["postal_code"] == "0100" and d["district"] == "Example District" and d["country"] == "GE"
    assert d["website"] == "https://example-dental.ge" and d["socials"] == []
    assert d["phones"] == [] and d["emails"] == [] and d["id_code"] == ""
    assert d["lat"] == 41.700001 and d["lon"] == 44.800002
    assert d["opening_hours"][0] == {"days": "Monday", "opens": "10:00", "closes": "19:00"}
    assert d["opening_hours"][-1] == {"days": "Saturday, Sunday", "opens": "10:00", "closes": "18:00"}
    assert d["description"].startswith("You will find Example Dental")
    assert d["source_url"] == calls[0]
    assert all("/x/no/" not in u and "/x/na" not in u for u in calls)
    # FoodEstablishment pages carry no openingHoursSpecification: the visible Working hours rows are used
    bistro = api.company("example-bistro-tbilisi")
    assert bistro["found"] is True and bistro["name"] == "Example Bistro"
    assert bistro["categories"] == ["Restaurant"] and bistro["city"] == "Tbilisi"
    assert bistro["website"] == "https://example-bistro.ge"
    assert bistro["lat"] == 41.70781 and bistro["lon"] == 44.78424
    assert bistro["opening_hours"] == [
        {"days": "Monday", "opens": "09:00", "closes": "23:30"},
        {"days": "Sunday", "opens": "09:00", "closes": "23:30"}]
    gone = api.company("missing-slug")
    assert gone["found"] is False and "error" not in gone and calls[-1].endswith("/company/missing-slug")
    n = len(calls)
    for bad in ("", "a/b", "x?y=1", "two words", "a" * 200):
        assert api.company(bad)["error_code"] == "bad_input"
    assert len(calls) == n


def test_expertclub_layout_changed():
    api = ExpertClubSource()
    stub(api, [("", "RAW:<html><body><h1>new design</h1></body></html>")])
    assert api.search(category="restaurant", city="tbilisi")["error_code"] == "layout_changed"
    assert api.company("example-dental-tbilisi")["error_code"] == "layout_changed"


# ── www.lari.ge ─────────────────────────────────────────────────

def lari_stub():
    api = LariSource()
    calls = stub(api, [
        (f"/search/12/{LARI_HOTEL_QUERY_ENC}/page/2", "lari/search_hotels_p2.html"),
        (f"/search/12/{LARI_HOTEL_QUERY_ENC}/page/1", "lari/search_hotels_p1.html"),
        ("/search/12/", "lari/search_empty.html"),
        ("/118-sastumroebi-dajavshna/page/2", "lari/category_hotels_p2.html"),
        ("/118-sastumroebi-dajavshna.html", "lari/category_hotels.html"),
        ("page=menu&type=12", "lari/categories.html"),
    ])
    return api, calls


def test_lari_categories_and_pick_category():
    api, calls = lari_stub()
    c = api.categories()
    assert calls == [LARI_LANDING]
    assert c["total"] == 6 and c["source"] == "lari" and c["source_url"] == LARI_LANDING
    by_id = {i["id"]: (i["slug"], i["name"], i["canonical"], i["url"]) for i in c["items"]}
    assert by_id["118"] == ("sastumroebi-dajavshna", "სასტუმროები, დაჯავშნა", "hotel",
                            "https://www.lari.ge/118-sastumroebi-dajavshna.html")
    assert set(by_id) == {"52", "62", "74", "83", "115", "118"}      # submenu links only, no footer/menu articles
    assert all("momsakhureba" not in i["url"] and "/menu/" not in i["url"] for i in c["items"])
    c2 = api.categories()                                             # cached per instance
    assert c2 == c and calls == [LARI_LANDING]
    assert api._pick_category("118")[0]["id"] == "118"                # exact id
    assert api._pick_category("sastumroebi-dajavshna")[0]["id"] == "118"
    assert api._pick_category("118-sastumroebi-dajavshna")[0]["id"] == "118"
    assert api._pick_category("სასტუმროები, დაჯავშნა")[0]["id"] == "118"     # exact name
    assert api._pick_category("hotel")[0]["id"] == "118"              # resolve_category -> name match
    assert api._pick_category("restaurant")[0]["id"] == "115"
    assert api._pick_category("dental")[0]["id"] == "74"
    assert api._pick_category("furniture")[0]["id"] == "52"
    assert api._pick_category("nonsense-xyz")[0] is None
    assert api._pick_category("")[0] is None
    assert calls == [LARI_LANDING]                                    # _pick_category reused the cache


def test_lari_category_listing_and_page2():
    api, calls = lari_stub()
    r = api.search(category="hotel")
    assert calls == [LARI_LANDING, "https://www.lari.ge/118-sastumroebi-dajavshna.html"]
    assert r["source"] == "lari" and r["source_url"] == calls[-1]
    assert r["page"] == 1 and r["has_more"] is True and r["total"] is None and len(r["items"]) == 2
    assert r["applied"] == {"category": "სასტუმროები, დაჯავშნა", "city": "", "query": ""}
    assert r["not_applied"] == []
    a, b = r["items"]
    assert set(RECORD_FIELDS) <= set(a)
    assert a["name"] == "მაგალითი სასტუმრო" and a["source_id"] == "900001"
    assert a["address"] == "მაგალითის ქ. 7" and a["city"] == "" and a["city_slug"] == ""
    assert a["phones"] == ["+995555000001", "+995555000002"]
    assert a["emails"] == ["info1@example.ge"]
    assert a["website"] == "http://www.example-hotel.ge"             # https://http://host repaired
    assert a["categories"] == ["სასტუმროები, დაჯავშნა", "რესტორნები, ბარები, კაფეები"]
    assert a["source_url"] == calls[-1] and a["id_code"] == "" and a["lat"] is None
    assert b["name"] == "თბილისი პალასი" and b["address"] == "თბილისი, მაგალითის გამზ. 2"
    assert b["city"] == "თბილისი" and b["city_slug"] == "tbilisi" and b["region"] == "tbilisi"
    assert b["phones"] == ["+995555000003", "+995555000004"]
    assert b["emails"] == ["info2@example.ge"] and b["website"] == ""   # malformed https://http:// dropped
    r2 = api.search(category="hotel", page=2)
    assert calls[-1] == "https://www.lari.ge/118-sastumroebi-dajavshna/page/2"
    assert r2["page"] == 2 and r2["has_more"] is False and r2["total"] is None
    assert r2["items"][0]["name"] == "მეორე გვერდის სასტუმრო"
    assert r2["items"][0]["source_id"] == "900003" and r2["items"][0]["phones"] == ["+995555000005"]


def test_lari_city_not_applied_and_query_search():
    api, calls = lari_stub()
    r = api.search(category="hotel", city="tbilisi")
    assert calls[-1] == "https://www.lari.ge/118-sastumroebi-dajavshna.html"
    assert r["applied"] == {"category": "სასტუმროები, დაჯავშნა", "city": "", "query": ""}
    assert r["not_applied"] == ["city"] and "filter locally" in r["note"]
    assert r["items"][1]["city_slug"] == "tbilisi"                   # records carry the address/city

    r = api.search(query=LARI_HOTEL_QUERY)
    assert calls[-1] == f"https://www.lari.ge/search/12/{LARI_HOTEL_QUERY_ENC}/page/1"
    assert r["applied"] == {"category": "", "city": "", "query": LARI_HOTEL_QUERY}
    assert r["not_applied"] == []
    assert r["page"] == 1 and r["has_more"] is True and len(r["items"]) == 2
    a, b = r["items"]
    assert a["name"] == "მაგალითი სასტუმრო თბილისში" and a["source_id"] == "900001"
    assert a["address"] == "თბილისი, მაგალითის ქ. 17"
    assert a["city"] == "თბილისი" and a["city_slug"] == "tbilisi"
    assert a["phones"] == ["+995555000006", "+995555000007"]
    assert a["emails"] == ["contact@example.ge"] and a["website"] == ""   # commented-out website ignored
    assert b["name"] == "მაგალითი სასტუმრო ბათუმში" and b["city"] == "ბათუმი"
    assert b["city_slug"] == "batumi" and b["region"] == "adjara"
    assert b["phones"] == ["+995555000008"] and b["emails"] == ["resort@example.ge"]
    r2 = api.search(query=LARI_HOTEL_QUERY, page=2)
    assert calls[-1] == f"https://www.lari.ge/search/12/{LARI_HOTEL_QUERY_ENC}/page/2"
    assert r2["page"] == 2 and r2["has_more"] is False and len(r2["items"]) == 1
    assert r2["items"][0]["name"] == "მაგალითი სასტუმრო მესამე"
    assert r2["items"][0]["source_id"] == "900005"
    assert r2["items"][0]["phones"] == ["+995555000011"]
    r3 = api.search(category="hotel", city="tbilisi", query=LARI_HOTEL_QUERY)
    assert calls[-1] == f"https://www.lari.ge/search/12/{LARI_HOTEL_QUERY_ENC}/page/1"
    assert r3["applied"] == {"category": "", "city": "", "query": LARI_HOTEL_QUERY}
    assert r3["not_applied"] == ["category", "city"] and "not applied" in r3["note"]


def test_lari_empty_unknown_no_detail_and_layout():
    api = LariSource()
    calls = stub(api, [
        ("/search/12/", "lari/search_empty.html"),
        ("/118-sastumroebi-dajavshna.html", "lari/category_hotels.html"),
        ("page=menu&type=12", "lari/categories.html"),
    ])
    r = api.search(query="zzqq")
    assert calls == ["https://www.lari.ge/search/12/zzqq/page/1"]
    assert r["items"] == [] and r["total"] == 0 and r["has_more"] is False and "error" not in r
    assert "not_applicable" not in r
    r = api.search(category="hotel")
    assert len(r["items"]) == 2 and "error" not in r
    assert api.search()["error_code"] == "bad_input"
    n = len(calls)
    assert api.search(city="tbilisi").get("not_applicable") is True and len(calls) == n

    api2 = LariSource()
    calls2 = stub(api2, [("page=menu&type=12", "lari/categories.html")])
    r = api2.search(category="nonsense-xyz")
    assert r.get("not_applicable") is True and "no category" in r["reason"]
    assert calls2 == [LARI_LANDING]                                  # no listing request for unknown category
    # no company detail pages: the base adapter answers bad_input without a request
    assert api2.company("900001")["error_code"] == "bad_input" and len(calls2) == 1

    bad = LariSource()
    stub(bad, [("", "RAW:<html><body>changed</body></html>")])
    assert bad.search(query="x")["error_code"] == "layout_changed"
    bad2 = LariSource()
    stub(bad2, [("page=menu&type=12", "lari/categories.html"),
                ("", "RAW:<html><body>changed</body></html>")])
    assert bad2.search(category="hotel")["error_code"] == "layout_changed"


# ── market.ge ───────────────────────────────────────────────────

def market():
    api = MarketSource()
    calls = stub(api, [
        ("directory/bars.html", "market/bars.html"),
        ("directory/dentistry.html", "market/dentistry.html"),
        ("directory/supermarkets.html", "market/bars.html"),
        ("https://market.ge/", "market/home.html"),
    ])
    return api, calls


def test_market_categories_and_pick_category():
    api, calls = market()
    c = api.categories()
    assert calls == ["https://market.ge/"]
    assert c["total"] == 57 and c["source"] == "market" and c["source_url"] == "https://market.ge/"
    items = {i["slug"]: i["name"] for i in c["items"]}
    assert len(items) == 57
    assert items["dentistry"] == "Dentistry" and items["bars"] == "Bars, Cafe & Restaurants"
    assert items["accounting"] == "Accounting, Finance & Banking"
    assert {"accounting", "bars", "dentistry", "realestate", "supermarkets", "telecom", "travel"} <= set(items)
    c2 = api.categories()                                            # cached per instance
    assert c2 == c and calls == ["https://market.ge/"]
    assert set(MarketSource.CATEGORY_MAP) <= set(CATEGORIES)
    assert MarketSource.CATEGORY_MAP["dental"] == "dentistry"
    assert MarketSource.CATEGORY_MAP["auto_service"] == "automotive"
    assert MarketSource.CATEGORY_MAP["real_estate"] == "realestate"
    assert api._pick_category("bars")[0] == "bars"
    assert api._pick_category("dental")[0] == "dentistry"
    assert api._pick_category("supermarkets")[0] == "supermarkets"    # raw live slug from the homepage list
    assert api._pick_category("zzzz")[0] is None
    assert api._pick_category("")[0] is None


def test_market_dentistry_listing():
    api, calls = market()
    r = api.search(category="dental")
    assert calls == ["https://market.ge/directory/dentistry.html"]
    assert r["source"] == "market" and r["source_url"] == calls[0]
    assert r["page"] == 1 and r["has_more"] is False and r["total"] == 2 and len(r["items"]) == 2
    assert r["applied"] == {"category": "Dentistry", "city": "", "query": ""}
    assert r["not_applied"] == []
    a, b = r["items"]
    assert set(RECORD_FIELDS) <= set(a)
    assert a["name"] == "Example Dental" and a["categories"] == ["Dentistry"]
    assert a["address"] == "1, Example str., Tbilisi, Georgia"
    assert a["city"] == "Tbilisi" and a["city_slug"] == "tbilisi" and a["region"] == "tbilisi"
    assert a["phones"] == ["+995555000001"] and a["emails"] == ["info@example.ge"]
    assert a["website"] == "" and a["id_code"] == "" and a["source_id"] == ""
    assert "Dental surgery" in a["description"] and "Monday-Saturday" in a["description"]
    assert a["source_url"] == "https://market.ge/directory/dentistry.html"
    assert b["name"] == "Sample Dent"
    assert b["phones"] == ["+995555000002", "+995555000003"]
    assert b["emails"] == ["info@example.ge"]                         # hex-obfuscated mailto decoded
    assert b["website"] == "http://www.example-dent.ge"
    assert "Dental Clinic" in b["description"] and "Monday-Friday" in b["description"]
    # raw site slug and canonical input both resolve without a homepage request
    for cat in ("dentistry", "Dentistry"):
        r = api.search(category=cat)
        assert calls[-1] == "https://market.ge/directory/dentistry.html", cat
        assert r["applied"]["category"] == "Dentistry" and len(r["items"]) == 2


def test_market_bars_listing_and_contacts():
    api, calls = market()
    for cat in ("bars", "restaurant", "cafe_bar"):
        r = api.search(category=cat)
        assert calls[-1] == "https://market.ge/directory/bars.html", cat
    assert len(r["items"]) == 3 and r["total"] == 3
    assert r["applied"] == {"category": "Bars, Cafe & Restaurants", "city": "", "query": ""}
    a, b, c = r["items"]
    assert [x["name"] for x in r["items"]] == ["Example Bar", "Example Pub", "Example Cafe"]
    assert a["address"] == "10, Sample str., Tbilisi 0105, Georgia"
    assert a["city_slug"] == "tbilisi" and a["phones"] == ["+995555000004"]
    assert a["emails"] == [] and a["website"] == "" and a["description"] == "Cafe"
    assert b["address"] == "11, Sample str., Batumi, Georgia"
    assert b["city"] == "Batumi" and b["city_slug"] == "batumi" and b["region"] == "adjara"
    assert b["phones"] == ["+995555000005"]
    assert b["website"] == "http://www.example-pub.ge"                # invalid http:// anchor ignored
    assert b["description"].startswith("Restaurant; ")
    assert b["description"].endswith("Every day / 11:00AM - 11:00PM")
    assert c["address"] == "12, Sample ave., Tbilisi, Georgia"
    assert c["phones"] == ["+995555000006", "+995555000007"]
    assert c["emails"] == ["hello@example.ge"] and c["website"] == "" # malformed Web never leaks
    assert "Cafe and Restaurant" in c["description"] and "Tel 1" not in c["description"]


def test_market_city_not_applied_raw_slug_and_not_applicable():
    api, calls = market()
    r = api.search(category="dentistry", city="tbilisi")
    assert calls == ["https://market.ge/directory/dentistry.html"]
    assert r["applied"] == {"category": "Dentistry", "city": "", "query": ""}
    assert r["not_applied"] == ["city"] and "filter locally" in r["note"]
    assert r["items"][0]["city_slug"] == "tbilisi"
    # a live slug not in CATEGORY_MAP is resolved through the homepage category list
    r = api.search(category="supermarkets")
    assert calls[-3:] == ["https://market.ge/directory/dentistry.html", "https://market.ge/",
                          "https://market.ge/directory/supermarkets.html"]
    assert len(r["items"]) == 3 and "error" not in r

    api2 = MarketSource()
    calls2 = stub(api2, [("https://market.ge/", "market/home.html")])
    r = api2.search(query="dent")
    assert r["not_applicable"] is True and "no site search" in r["reason"] and calls2 == []
    assert api2.search(category="dentistry", page=2).get("not_applicable") is True and calls2 == []
    assert api2.search(city="tbilisi").get("not_applicable") is True and calls2 == []
    assert api2.search()["error_code"] == "bad_input" and calls2 == []
    r = api2.search(category="zzzz")
    assert r["not_applicable"] is True and "no directory category" in r["reason"]
    assert calls2 == ["https://market.ge/"]
    # no company detail pages: the base adapter answers bad_input without a request
    assert api2.company("anything")["error_code"] == "bad_input" and len(calls2) == 1


def test_market_not_found_and_layout_changed():
    api = MarketSource()
    calls = stub(api, [("directory/dentistry.html", not_found(api))])
    r = api.search(category="dental")
    assert calls == ["https://market.ge/directory/dentistry.html"]
    assert r["items"] == [] and r["total"] == 0 and "error" not in r
    bad = MarketSource()
    stub(bad, [("", "RAW:<html><body>new site</body></html>")])
    assert bad.search(category="dental")["error_code"] == "layout_changed"
    bad2 = MarketSource()
    stub(bad2, [("https://market.ge/", "RAW:<html><body>no directory links</body></html>")])
    assert bad2.categories()["error_code"] == "layout_changed"


# ── health, errors, privacy & fixture hygiene ───────────────────

def test_health_with_stubs():
    api, _ = expertclub()
    h = api.health()
    assert h["ok"] is True and h["source"] == "expertclub" and h["records"] == 2 and h["total"] == 60
    assert h["sample"]["name"] == "Example Bistro"
    api, calls = lari_stub()
    h = api.health()
    assert h["ok"] is True and h["records"] == 2
    assert calls == [LARI_LANDING, "https://www.lari.ge/118-sastumroebi-dajavshna.html"]
    assert h["sample"]["name"] == "მაგალითი სასტუმრო"
    api, _ = market()
    h = api.health()
    assert h["ok"] is True and h["records"] == 2 and h["sample"]["name"] == "Example Dental"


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


def test_http_errors_structured(monkeypatch):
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
                       (500, "http_error")):
        state["mode"] = mode
        for cls in SOURCES:
            api = cls(rate_limit=0)
            n = len(seen)
            r = api.search(**api.HEALTH_QUERY)
            assert r.get("error_code") == code and code in ERROR_CODES, (cls, mode, r)
            assert len(seen) == n + 1


def test_no_personal_number_and_fixtures_are_synthetic():
    outs = []
    a, _ = expertclub()
    outs += [a.search(category="restaurant", city="tbilisi"), a.search(category="dental", page=2),
             a.company("example-dental-tbilisi")]
    a, _ = lari_stub()
    outs += [a.search(category="hotel"), a.search(query=LARI_HOTEL_QUERY), a.search(category="hotel", page=2)]
    a, _ = market()
    outs += [a.search(category="dental"), a.search(category="bars")]
    assert not PERSONAL_NO.findall(json.dumps(outs, ensure_ascii=False))

    email = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
    files = [p for d in MINE for p in sorted((FIX / d).glob("*")) if p.is_file()]
    assert len(files) == 14                                         # expertclub 5, lari 6, market 3
    for p in files:
        text = p.read_text(encoding="utf-8")
        assert p.stat().st_size < 150_000, p.name
        for e in email.findall(text):
            assert e.endswith("@example.ge"), (p.name, e)
        for run in re.findall(r"(?<![\w.%/-])\+?\d[\d ()-]{7,16}\d(?![\w.%-])", text):
            if re.match(r"20\d\d-\d\d-\d\d\b|\d\d-\d\d-20\d\d\b", run):
                continue
            d = re.sub(r"\D", "", run)
            if len(d) in (9, 10, 12) and (run.startswith("+") or " " in run or d[:3] in ("995", "555", "032", "042")):
                assert re.fullmatch(r"(995|0)?5550000\d\d", d), (p.name, run)
        for run in re.findall(r"(?<![\w.%-])\d{11}(?![\w.%-])", text):
            assert re.fullmatch(r"000000000\d\d", run), (p.name, run)
        # every captured business contact in the fixtures uses the synthetic ranges
        for mail in re.findall(r"mailto:([^\"'?>\s]+)", text):
            if not mail.startswith("%"):
                assert mail.endswith("@example.ge"), (p.name, mail)
            else:
                assert urllib.parse.unquote(mail).endswith("@example.ge"), (p.name, mail)


if __name__ == "__main__":
    from _harness import run
    run(globals())
