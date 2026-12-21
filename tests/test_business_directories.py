"""Offline tests for business_directories_api.py: YellSource, BiznesebiSource, City24Source and
MadlobaSource.

Fixtures under tests/fixtures/business/{yell,biznesebi,city24,madloba}/ are pages captured on
2026-12-16 with the project's own User-Agent, trimmed to a few entries, in which every phone,
e-mail, ID code and personal number is replaced by a synthetic value (phones +9955550000NN,
e-mails infoN@example.ge, ID codes 4000000NN, personal numbers 000000000NN). No network I/O:
every test stubs `_get` (or `urlopen` for HTTP-error tests). Run from the repo root:

    uv run python tests/test_business_directories.py
    uvx pytest -q tests/test_business_directories.py
"""

import json
import re
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import business_common  # noqa: E402
from business_common import CATEGORIES, ERROR_CODES, RECORD_FIELDS  # noqa: E402
from business_directories_api import (SOURCES, BiznesebiSource, City24Source, MadlobaSource,  # noqa: E402
                                      YellSource)

FIX = Path(__file__).resolve().parent / "fixtures" / "business"
MINE = ("yell", "biznesebi", "city24", "madloba")
PERSONAL_NO = re.compile(r"(?<![\d+.])\d{11}(?!\d)")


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
    assert [c.KEY for c in SOURCES] == ["yell", "biznesebi", "city24", "madloba"]
    assert len({c.HOST for c in SOURCES}) == len(SOURCES)
    for cls in SOURCES:
        info = cls().info()
        assert cls.KEY and cls.HOST and cls.LABEL and cls.COVERAGE and cls.LIMITS, cls
        assert cls.TIER in (1, 2) and isinstance(cls.DEFAULT, bool)
        assert cls.ACCESS in ("json_api", "html", "html+jsonld")
        assert cls.GIVES and set(cls.GIVES) <= set(RECORD_FIELDS), cls
        assert cls.FILTERS and set(cls.FILTERS) <= {"category", "city", "query"}
        assert "robots.txt" in cls.LIMITS and "2026-12-16" in cls.LIMITS
        assert isinstance(cls.HEALTH_QUERY, dict) and info["source"] == cls.KEY and info["pacing_seconds"] >= 1.3
        assert set(cls.CATEGORY_MAP) <= set(CATEGORIES)
    assert YellSource.TIER == 1 and BiznesebiSource.TIER == 1 and City24Source.TIER == 1
    assert MadlobaSource.TIER == 2 and MadlobaSource.DEFAULT is True
    assert "legal_name" not in BiznesebiSource.GIVES
    assert not {"borjomi", "mtskheta", "zestaponi"} & set(City24Source.CITY_MAP)
    assert "19 cities" in City24Source.COVERAGE and "georgia" in City24Source.COVERAGE


def test_bad_page_is_bad_input():
    for cls in SOURCES:
        api = cls()
        calls = stub(api, [])
        for bad in (0, -1, "x", None):
            r = api.search(category="hotel", city="batumi", page=bad)
            assert r["error_code"] == "bad_input" and r["source"] == cls.KEY, (cls, bad)
        assert calls == []


# ── yell.ge ─────────────────────────────────────────────────────

def yell():
    api = YellSource()
    calls = stub(api, [
        ("categories.php", "yell/categories.html"),
        ("city_id=50", "yell/list_zero.html"),
        ("SR_pg=7", "yell/list_past_end.html"),
        ("companies.php", "yell/list_hotels_batumi.html"),
        ("company.php?lan=geo&id=155885", "yell/detail_hotel.html"),
        ("company.php?lan=geo&id=117335", "yell/detail_hotel_multi.html"),
        ("company.php", not_found(api)),
    ])
    return api, calls


def test_yell_listing():
    api, calls = yell()
    r = api.search(category="hotel", city="batumi")
    assert calls == ["https://www.yell.ge/categories.php?lan=geo",
                     "https://www.yell.ge/companies.php?lan=geo&rub=367&city_id=10"]
    assert r["source"] == "yell" and r["source_url"] == calls[-1]
    assert r["page"] == 1 and r["has_more"] is True and r["total"] is None and r["total_pages"] == 6
    assert r["applied"] == {"category": "სასტუმროები (rub 367)", "city": "ბათუმი"} and r["not_applied"] == []
    assert [i["name"] for i in r["items"]] == ["სასტუმრო გარანტი", "სასტუმრო ვენტურა", "სქაი თაუერი", "სასტუმრო აურა"]
    first = r["items"][0]
    assert set(RECORD_FIELDS) <= set(first)
    assert first["source_id"] == "163203" and first["source_url"] == "https://www.yell.ge/company.php?lan=geo&id=163203"
    assert first["city"] == "ბათუმი" and first["city_slug"] == "batumi" and first["region"] == "adjara"
    assert first["phones"] == ["+995555000001"] and first["emails"] == ["info1@example.ge"]
    assert first["socials"] == ["https://www.facebook.com/HOTELGARANTI"]
    assert first["categories"] == ["სასტუმროები"]


def test_yell_category_city_and_paging():
    api, calls = yell()
    for cat in ("hotel", "სასტუმრო", "სასტუმროები", "hotels", "отель"):
        api.search(category=cat, city="ბათუმი")
        assert calls[-1] == "https://www.yell.ge/companies.php?lan=geo&rub=367&city_id=10", cat
    assert calls.count("https://www.yell.ge/categories.php?lan=geo") == 1
    for cat in ("3457", "აბაზანის ავეჯი - ვაჭრობა"):
        r = api.search(category=cat, city="tbilisi")
        assert calls[-1] == "https://www.yell.ge/companies.php?lan=geo&rub=3457&city_id=1", cat
        assert r["applied"]["category"] == "აბაზანის ავეჯი - ვაჭრობა (rub 3457)", cat
    r = api.search(category="restaurant", city="tbilisi")
    assert r.get("not_applicable") is True and "resto.php" in r["reason"]
    r = api.search(category="hotel", city="gonio", page=2, query="grand")
    assert calls[-1] == "https://www.yell.ge/companies.php?lan=geo&rub=367&city_id=10&SR_pg=2"
    assert "query" in r["not_applied"] and "city" in r["not_applied"]
    assert api.search(category="hotel", city="atlantis").get("not_applicable") is True
    assert api.search(category="ზღაპრული კატეგორია").get("not_applicable") is True
    assert api.search(query="grand").get("not_applicable") is True
    assert api.search()["error_code"] == "bad_input"


def test_yell_zero_categories_and_detail():
    api, calls = yell()
    z = api.search(category="hotel", city="rustavi")
    assert z["items"] == [] and z["total"] == 0 and z["has_more"] is False and "error" not in z
    c = api.categories()
    assert c["total"] == 65 and c["items"][0]["name"] == "აბაზანის ავეჯი - ვაჭრობა"
    d = api.company("155885")
    assert d["found"] is True and d["name"] == "ვიქტორია ინნ" and d["legal_name"] == "შპს ვიქტორია ჰოლდინგი"
    assert d["id_code"] == "400000001" and d["entity_kind"] == "legal_entity"
    assert d["phones"] == ["+995555000002"] and d["emails"] == ["info1@example.ge"]
    assert d["website"] == "https://www.victoriainn.ge" and d["lat"] == 41.678218
    m = api.company("117335")
    assert m["found"] is True and m["name"] == "სასტუმრო ტესტი"
    assert m["phones"] == ["+995555000002", "+995555000003"]
    assert m["categories"] == ["სასტუმროები", "სპორტული კლუბები", "სპორტული კომპლექსები"]
    assert api.company("999999")["found"] is False
    n = len(calls)
    for bad in ("", "abc", "123/4", "1234567890"):
        assert api.company(bad)["error_code"] == "bad_input", bad
    assert len(calls) == n


def test_yell_page_past_end_returns_no_duplicates():
    api, calls = yell()
    r = api.search(category="hotel", city="batumi", page=7)
    assert calls[-1] == "https://www.yell.ge/companies.php?lan=geo&rub=367&city_id=10&SR_pg=7"
    assert r["items"] == [] and r["page"] == 7 and r["total_pages"] == 6
    assert r["has_more"] is False and r["total"] is None
    assert "past the last page" in r["note"]


def test_yell_forbidden_paths_never_requested():
    api, calls = yell()
    api.search(category="hotel", city="batumi", query="test", page=2)
    api.search(query="hotel")
    api.search(category="hotel", city="rustavi")
    api.categories()
    api.company("155885")
    for u in calls:
        assert not re.search(r"search11?\.php|[?&](sort|filter|ubani)=", u), u


def test_yell_layout_changed():
    for body, call in (
        ("RAW:<html><body>maintenance</body></html>", lambda a: a.search(category="hotel", city="batumi")),
        ("RAW:<html><body>no jsonld</body></html>", lambda a: a.company("155885")),
        ("RAW:<html><body>no cats</body></html>", lambda a: a.categories()),
    ):
        api = YellSource()
        stub(api, [("", body)])
        r = call(api)
        assert r.get("error_code") == "layout_changed" and "items" not in r and "found" not in r


# ── biznesebi.ge ────────────────────────────────────────────────

def biznesebi():
    api = BiznesebiSource()
    calls = stub(api, [
        ("/kategoria", "biznesebi/categories.html"),
        ("q=zzzz", "biznesebi/list_zero.html"),
        ("/dzieba", "biznesebi/list_hotels_batumi.html"),
        ("/biznesi/ecocup", "biznesebi/detail_business.html"),
        ("/biznesi/test-sasursato", "biznesebi/detail_business_dup_categories.html"),
        ("/biznesi/", not_found(api)),
    ])
    return api, calls


def test_biznesebi_listing():
    api, calls = biznesebi()
    r = api.search(category="hotel", city="batumi")
    assert calls[0].startswith("https://biznesebi.ge/dzieba?type=businesses&kategoria=sastumroebi-da-gantavseba&qalaqi=")
    assert r["source"] == "biznesebi" and r["total"] == 197 and r["page"] == 1 and r["has_more"] is True
    assert r["applied"] == {"category": "სასტუმროები და განთავსება (sastumroebi-da-gantavseba)", "city": "ბათუმი"}
    assert r["not_applied"] == []
    assert [i["name"] for i in r["items"]] == [
        "სასტუმრო ბათომი", "სასტუმრო პორტ ალტუსი", "სასტუმრო და რესტორანი ბელა კოსტა", "სასტუმრო ადმირალი"
    ]
    first = r["items"][0]
    assert first["source_id"] == "sastumro-batomi" and first["source_url"] == "https://biznesebi.ge/biznesi/sastumro-batomi"
    assert first["city"] == "ბათუმი" and first["city_slug"] == "batumi" and first["address"] == "გ. გურიელის 24 ა"
    assert first["categories"] == ["სასტუმროები"] and first["phones"] == ["+995555000005"]
    assert first["lat"] is not None and first["lon"] is not None


def test_biznesebi_filters_zero_and_detail():
    api, calls = biznesebi()
    r = api.search(category="სასტუმრო", city="Batumi", query="port", page=2)
    assert "q=port" in calls[-1] and "page=2" in calls[-1] and r["applied"]["query"] == "port"
    z = api.search(query="zzzz")
    assert z["items"] == [] and z["total"] == 0 and z["has_more"] is False and "error" not in z
    assert api.search(category="hotel", city="gudauri").get("not_applicable") is True
    assert api.search(category="zzzz_unknown").get("not_applicable") is True
    assert api.search()["error_code"] == "bad_input"
    c = api.categories()
    assert c["total"] == 30 and c["items"][0]["id"] == "kveba-da-gartoba"
    d = api.company("ecocup")
    assert d["found"] is True and d["name"] == "შპს ეკო კაპი" and d["city_slug"] == "batumi"
    assert d["phones"] == ["+995555000002"] and d["emails"] == ["info1@example.ge"] and d["website"] == "https://ecocup.ge"
    dup = api.company("test-sasursato")
    assert dup["found"] is True and dup["categories"] == ["სასურსათო მაღაზიები"]
    assert api.company("missing-slug")["found"] is False
    n = len(calls)
    for bad in ("", "a/b", "bad?q=1"):
        assert api.company(bad)["error_code"] == "bad_input", bad
    assert len(calls) == n


def test_biznesebi_forbidden_and_layout():
    api, calls = biznesebi()
    api.search(category="hotel", city="batumi", query="a")
    api.categories()
    api.company("ecocup")
    for u in calls:
        assert not re.search(r"/(api|paneli)/|/motxovna", u), u
    for body, call in (
        ("RAW:<html><body>changed</body></html>", lambda a: a.search(category="hotel", city="batumi")),
        ("RAW:<html><body>no jsonld</body></html>", lambda a: a.company("ecocup")),
        ("RAW:<html><body>no cats</body></html>", lambda a: a.categories()),
    ):
        a = BiznesebiSource()
        stub(a, [("", body)])
        r = call(a)
        assert r.get("error_code") == "layout_changed" and "items" not in r and "found" not in r


# ── city24.ge ───────────────────────────────────────────────────

def city24():
    api = City24Source()
    calls = stub(api, [
        ("/ge/batumi/catalogue/tourism/hotels/page-8", "city24/list_zero.html"),
        ("/ge/batumi/catalogue/tourism/hotels", "city24/list_hotels_batumi.html"),
        ("/ge/tbilisi/catalogue/pets", "city24/list_hotels_batumi.html"),
        ("/ge/tbilisi/catalogue/religion", "city24/list_hotels_batumi.html"),
        ("/ge/tbilisi/catalogue/communications-media", "city24/list_hotels_batumi.html"),
        ("/ge/poti/catalogue/", "city24/list_zero.html"),
        ("/ge/batumi/catalogue/", "city24/categories_batumi.html"),
        ("/ge/tbilisi/catalogue/", "city24/categories_tbilisi.html"),
        ("/ge/batumi/organizations/11784/", "city24/detail_hotel.html"),
        ("/ge/batumi/organizations/", not_found(api)),
    ])
    return api, calls


def test_city24_listing():
    api, calls = city24()
    r = api.search(category="hotel", city="batumi")
    assert calls == ["https://city24.ge/ge/batumi/catalogue/tourism/hotels"]
    assert r["source"] == "city24" and r["total"] == 127 and r["page"] == 1 and r["has_more"] is True
    assert r["applied"] == {"category": "სასტუმროები (tourism/hotels)", "city": "ბათუმი"} and r["not_applied"] == []
    assert len(r["items"]) == 4
    first = r["items"][0]
    assert first["name"] == "Aparthotel Le Port • ლე პორტ აპარტჰოტელი"
    assert first["source_id"] == "batumi/11784/aparthotel-le-port"
    assert first["source_url"] == "https://city24.ge/ge/batumi/organizations/11784/aparthotel-le-port"
    assert first["city"] == "ბათუმი" and first["city_slug"] == "batumi" and first["address"]


def test_city24_filters_zero_and_detail():
    api, calls = city24()
    r = api.search(category="სასტუმროები", city="Batumi", query="leport", page=2)
    assert calls[-1] == "https://city24.ge/ge/batumi/catalogue/tourism/hotels/page-2"
    assert r["not_applied"] == ["query"]
    z = api.search(category="hotel", city="poti")
    assert z["items"] == [] and z["total"] == 0 and z["has_more"] is False and "error" not in z
    assert api.search(query="leport").get("not_applicable") is True
    assert api.search(category="hotel", city="zugdidi").get("not_applicable") is True
    for gone in ("borjomi", "mtskheta", "zestaponi"):
        assert api.search(category="hotel", city=gone).get("not_applicable") is True
        assert api.categories(gone).get("not_applicable") is True
    assert api.search(category="zzzz_unknown", city="batumi").get("not_applicable") is True
    assert api.search()["error_code"] == "bad_input"
    c = api.categories("batumi")
    assert c["total"] == 21 and c["items"][0]["id"] == "auto-moto"
    ct = api.categories("tbilisi")
    assert ct["total"] == 25 and {"pets", "religion", "communications-media"} <= {i["id"] for i in ct["items"]}
    for cat, slug in (("pets", "pets"), ("შინაური ცხოველები", "pets"), ("religion", "religion"),
                      ("კავშირგაბმულობა, მედია", "communications-media")):
        rp = api.search(category=cat, city="tbilisi")
        assert calls[-1] == f"https://city24.ge/ge/tbilisi/catalogue/{slug}", cat
        assert rp["items"]
    d = api.company("batumi/11784/aparthotel-le-port")
    assert d["found"] is True and d["name"] == "Aparthotel Le Port • ლე პორტ აპარტჰოტელი"
    assert d["phones"] == ["+995555000004", "+995555000005", "+995555000006"]
    assert d["emails"] == ["info1@example.ge"] and d["website"] == "http://leport.ge"
    assert d["socials"] == ["https://www.facebook.com/leportbatumi/"]
    assert api.company("batumi/99999/none")["found"] is False
    n = len(calls)
    for bad in ("", "batumi", "batumi/abc/x", "123"):
        assert api.company(bad)["error_code"] == "bad_input", bad
    assert len(calls) == n


def test_city24_page_past_end_is_empty_not_zero_orgs():
    api, calls = city24()
    r = api.search(category="hotel", city="batumi", page=8)
    assert calls[-1] == "https://city24.ge/ge/batumi/catalogue/tourism/hotels/page-8"
    assert r["items"] == [] and r["page"] == 8 and r["has_more"] is False and r["total"] is None
    assert "past the last page" in r["note"] and "no organization of this category" not in r["note"]


def test_city24_forbidden_and_layout():
    api, calls = city24()
    api.search(category="hotel", city="batumi", query="x")
    api.categories("batumi")
    api.company("batumi/11784/aparthotel-le-port")
    for u in calls:
        assert not re.search(r"/(search|signup|cms|adminka)/", u), u
    for body, call in (
        ("RAW:<html><body>changed</body></html>", lambda a: a.search(category="hotel", city="batumi")),
        ("RAW:<html><body>changed</body></html>", lambda a: a.company("batumi/11784/aparthotel-le-port")),
        ("RAW:<html><body>changed</body></html>", lambda a: a.categories("batumi")),
    ):
        a = City24Source()
        stub(a, [("", body)])
        r = call(a)
        assert r.get("error_code") == "layout_changed" and "items" not in r and "found" not in r


# ── madloba.info ────────────────────────────────────────────────

def madloba():
    api = MadlobaSource()
    calls = stub(api, [
        ("/ka/batumi/hotels/alliance/", "madloba/detail_hotel.html"),
        ("/ka/batumi/hotels/missing/", not_found(api)),
        ("/ka/batumi/hotels/", "madloba/list_hotels_batumi.html"),
        ("/ka/batumi/banquet-halls/test-hall/", "madloba/detail_banquet_hall.html"),
        ("/ka/batumi/banquet-halls/", "madloba/list_banquet_halls_batumi.html"),
        ("/ka/batumi/pastry-shops/", "madloba/list_zero.html"),
        ("/ka/batumi/bakery/", "madloba/list_hotels_batumi.html"),
        ("/ka/kutaisi/salony-krasoty/", "madloba/list_zero.html"),
        ("/ka/kutaisi/oteli/hotel-city-kutaisi/", "madloba/detail_hotel.html"),
        ("/ka/kutaisi/oteli/", "madloba/list_hotels_batumi.html"),
        ("/ka/tbilisi/dentistry-tbilisi/dream-dental/", "madloba/detail_hotel.html"),
        ("/ka/tbilisi/dentistry-tbilisi/", "madloba/list_hotels_batumi.html"),
        ("/ka/batumi/pharmacy/", "madloba/list_zero.html"),
        ("/ka/batumi/", "madloba/city_batumi.html"),
        ("/ka/kutaisi/", "madloba/city_kutaisi.html"),
        ("/ka/tbilisi/", "madloba/city_tbilisi.html"),
        ("/ka/", not_found(api)),
    ])
    return api, calls


def test_madloba_listing():
    api, calls = madloba()
    r = api.search(category="hotel", city="batumi")
    assert calls == ["https://madloba.info/ka/batumi/", "https://madloba.info/ka/batumi/hotels/"]
    assert r["source"] == "madloba" and r["total"] == 1054 and r["page"] == 1 and r["has_more"] is True
    assert r["applied"] == {"category": "სასტუმროები (hotels)", "city": "ბათუმი"} and r["not_applied"] == []
    assert [i["name"] for i in r["items"]] == [
        "La Quinta by Wyndham Batumi", "ალიანსის სასახლე", "სასტუმრო Grandeur", "ibis Styles Batumi"
    ]
    first = r["items"][0]
    assert first["source_id"] == "batumi/hotels/la-quinta-by-wyndham-batumi"
    assert first["source_url"] == "https://madloba.info/ka/batumi/hotels/la-quinta-by-wyndham-batumi/"
    assert first["phones"] == ["+995555000001", "+995555000002"] and first["city_slug"] == "batumi"


def test_madloba_city_slugs_limits_and_detail():
    api, calls = madloba()
    api.search(category="hotel", city="ქუთაისი")
    assert calls[-1] == "https://madloba.info/ka/kutaisi/oteli/"
    api.search(category="dental", city="tbilisi")
    assert calls[-1] == "https://madloba.info/ka/tbilisi/dentistry-tbilisi/"
    z = api.search(category="pharmacy", city="batumi")
    assert z["items"] == [] and z["total"] == 0 and z["has_more"] is False and "error" not in z
    n = len(calls)
    assert api.search(category="hotel", city="batumi", page=2).get("not_applicable") is True
    assert api.search(query="hilton", city="batumi").get("not_applicable") is True
    assert api.search(category="hotel").get("not_applicable") is True
    assert api.search(category="hotel", city="atlantis").get("not_applicable") is True
    assert len(calls) == n                                      # none of the disallowed / invalid cases sent HTTP
    c = api.categories("batumi")
    assert c["total"] == 30 and c["items"][0]["id"] == "restaurants"
    d = api.company("batumi/hotels/alliance")
    assert d["found"] is True and d["name"] == 'სასტუმრო "ალიანს პალასი"'
    assert d["categories"] == ["სასტუმროები"]
    assert d["phones"] == ["+995555000004", "+995555000005", "+995555000006"]
    assert d["website"] == "https://alliancepalace.ge" and d["lat"] == 41.64172105402811
    assert len(d["socials"]) == 2
    assert api.company("batumi/hotels/missing")["found"] is False
    n = len(calls)
    for bad in ("", "batumi/hotels", "a/b/c/d", "batumi/hotels/x?y=1"):
        assert api.company(bad)["error_code"] == "bad_input", bad
    assert len(calls) == n


def test_madloba_city_category_ids_and_names():
    api, calls = madloba()
    r = api.search(category="საკონდიტრო მაღაზიები და საბაჟო ნამცხვრები", city="batumi")
    assert calls[-1] == "https://madloba.info/ka/batumi/pastry-shops/"
    assert r["applied"]["category"] == "საკონდიტრო მაღაზიები და საბაჟო ნამცხვრები (pastry-shops)"
    r = api.search(category="banquet-halls", city="batumi")
    assert calls[-1] == "https://madloba.info/ka/batumi/banquet-halls/"
    assert r["applied"]["category"] == "საბანკეტო დარბაზები (banquet-halls)"
    r = api.search(category="oteli", city="kutaisi")
    assert calls[-1] == "https://madloba.info/ka/kutaisi/oteli/"
    assert r["applied"]["category"] == "სასტუმროები (oteli)"
    api.search(category="salony-krasoty", city="kutaisi")
    assert calls[-1] == "https://madloba.info/ka/kutaisi/salony-krasoty/"
    api.search(category="hotel", city="kutaisi")
    assert calls[-1] == "https://madloba.info/ka/kutaisi/oteli/"


def test_madloba_detail_city_specific_categories():
    api, calls = madloba()
    d = api.company("kutaisi/oteli/hotel-city-kutaisi")
    assert d["found"] is True and d["categories"] == ["სასტუმროები"]
    d2 = api.company("tbilisi/dentistry-tbilisi/dream-dental")
    assert d2["found"] is True and d2["categories"] == ["სტომატოლოგია"]
    d3 = api.company("batumi/banquet-halls/test-hall")
    assert d3["found"] is True and d3["categories"] == ["საბანკეტო დარბაზები"]
    listing = api.search(category="banquet-halls", city="batumi")
    first = listing["items"][0]
    assert first["source_id"] == "batumi/banquet-halls/test-hall"
    assert first["categories"] == ["საბანკეტო დარბაზები"]
    detail = api.company(first["source_id"])
    assert detail["categories"] == first["categories"]


def test_madloba_forbidden_paths_never_requested():
    api, calls = madloba()
    api.search(category="hotel", city="batumi", query="hilton")
    api.search(category="hotel", city="batumi", page=2)
    api.search(query="hilton")
    api.categories("batumi")
    api.company("batumi/hotels/alliance")
    for u in calls:
        assert not re.search(r"/search/|[?&](q|page|type|tag|address)=", u), u


def test_madloba_layout_changed():
    for body, call in (
        ("RAW:<html><body>changed</body></html>", lambda a: a.search(category="hotel", city="batumi")),
        ("RAW:<html><body>no jsonld</body></html>", lambda a: a.company("batumi/hotels/alliance")),
        ("RAW:<html><body>no cards</body></html>", lambda a: a.categories("batumi")),
    ):
        a = MadlobaSource()
        stub(a, [("", body)])
        r = call(a)
        assert r.get("error_code") == "layout_changed" and "items" not in r and "found" not in r


# ── HTTP errors (through real BusinessSource._get) ──────────────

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


def test_http_errors_and_captcha_structured(monkeypatch):
    seen = []
    state = {"mode": 403}

    def urlopen(req, timeout=None):
        seen.append(req.full_url)
        assert req.get_header("User-agent") == business_common.UA
        if state["mode"] == "challenge":
            return _Resp("<html><head><title>Just a moment...</title></head><body>cf-challenge</body></html>")
        raise urllib.error.HTTPError(req.full_url, state["mode"], "Blocked", {}, None)

    monkeypatch.setattr(business_common.urllib.request, "urlopen", urlopen)
    detail_ids = {
        "yell": "155885",
        "biznesebi": "ecocup",
        "city24": "batumi/11784/aparthotel-le-port",
        "madloba": "batumi/hotels/alliance",
    }
    for mode, code in ((403, "blocked"), (429, "rate_limited"), ("challenge", "captcha_required"), (500, "http_error")):
        state["mode"] = mode
        for cls in SOURCES:
            api = cls(rate_limit=0)
            for call in (lambda a=api: a.search(**a.HEALTH_QUERY),
                         lambda a=api: a.company(detail_ids[a.KEY])):
                n = len(seen)
                r = call()
                assert r.get("error_code") == code and code in ERROR_CODES, (cls.KEY, mode, r)
                assert r["source"] == cls.KEY and "items" not in r and "found" not in r
                assert len(seen) == n + 1
            h = api.health()
            assert h["ok"] is False and h["error_code"] == code and h["records"] == 0


# ── personal data & synthetic fixtures ──────────────────────────

def test_no_personal_number_in_any_output():
    outs = []
    api, _ = yell()
    outs += [api.search(category="hotel", city="batumi"), api.company("155885"), api.categories()]
    api, _ = biznesebi()
    outs += [api.search(category="hotel", city="batumi"), api.company("ecocup"), api.categories()]
    api, _ = city24()
    outs += [api.search(category="hotel", city="batumi"), api.company("batumi/11784/aparthotel-le-port"), api.categories("batumi")]
    api, _ = madloba()
    outs += [api.search(category="hotel", city="batumi"), api.company("batumi/hotels/alliance"), api.categories("batumi")]
    blob = json.dumps(outs, ensure_ascii=False)
    assert len(outs) == 12 and not PERSONAL_NO.findall(blob)


def test_fixtures_are_synthetic():
    """Every phone, e-mail, ID code and personal number in the directory fixtures is synthetic."""
    email = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
    files = [p for d in MINE for p in sorted((FIX / d).glob("*")) if p.is_file()]
    assert len(files) == 24
    for p in files:
        text = p.read_text(encoding="utf-8")
        assert p.stat().st_size < 150_000, p.name
        assert "csrf-token" not in text, p.name
        for e in email.findall(text):
            assert e.endswith("@example.ge"), (p.name, e)
        for href in re.findall(r'href="tel:([^"]+)"', text):
            assert re.fullmatch(r"(995)?5550000\d\d", re.sub(r"\D", "", href)), (p.name, href)
        for run in re.findall(r"(?<![\w.%/-])\+?\d[\d ()-]{7,16}\d(?![\w.%-])", text):
            if re.match(r"20\d\d-\d\d-\d\d\b", run) or run == "3 11 22 2 13 21 11":
                continue
            digits = re.sub(r"\D", "", run)
            if len(digits) in (9, 10, 12) and (run.startswith("+") or " " in run or digits[:3] in ("995", "555", "032", "042")):
                assert re.fullmatch(r"(995|0)?5550000\d\d", digits), (p.name, run)
        for run in re.findall(r"(?<![\w.%-])\d{9}(?![\w.%-])", text):
            assert re.fullmatch(r"4000000\d\d|5550000\d\d", run), (p.name, run)
        for run in re.findall(r"(?<![\w.%-])\d{11}(?![\w.%-])", text):
            assert re.fullmatch(r"000000000\d\d", run), (p.name, run)
        for run in re.findall(r"(?<![\w.%-])\d{12}(?![\w.%-])", text):
            assert re.fullmatch(r"9955550000\d\d", run), (p.name, run)


if __name__ == "__main__":
    from _harness import run
    run(globals())
