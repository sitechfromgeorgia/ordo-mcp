"""Offline tests for business_catalogs_api.py: GoBatumiAPI, TradeWithGeorgiaAPI, CompaniaAPI and the
association member lists (BagAPI, IccaAPI, EugbcAPI, AmchamAPI).

Fixtures under tests/fixtures/business/{gobatumi,tradewithgeorgia,compania,associations}/ are pages / JSON
captured on 2026-12-16 with the project's own User-Agent, trimmed to a few entries, in which every phone,
e-mail, person name and ID code is replaced by a synthetic value (phones 555 00 00 NN, e-mails
…@example.ge, persons "გიორგი მაგალითაძე" / "Nino Example" / "Giorgi Example", ID codes 4000000NN,
personal numbers 000000000NN). `gobatumi/catalog_empty.json` is the captured paginator with its rows
removed. No network I/O: every test stubs `_get` (or `urlopen` for the HTTP-error tests). Run from the
repo root:

    uv run python tests/test_business_catalogs.py
    uvx pytest -q tests/test_business_catalogs.py
"""

import json
import re
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import business_common  # noqa: E402
from business_catalogs_api import (SOURCES, AmchamAPI, BagAPI, CompaniaAPI, EugbcAPI, GoBatumiAPI,  # noqa: E402
                                   IccaAPI, TradeWithGeorgiaAPI)
from business_common import CATEGORIES, ERROR_CODES, RECORD_FIELDS  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "business"
MINE = ("gobatumi", "tradewithgeorgia", "compania", "associations")
PERSONAL_NO = re.compile(r"(?<![\d+.])\d{11}(?!\d)")
HOTEL_KA = "%E1%83%A1%E1%83%90%E1%83%A1%E1%83%A2%E1%83%A3%E1%83%9B%E1%83%A0%E1%83%9D"      # სასტუმრო
GB_HOTELS = ("https://gobatumi.com/api/catalog?locale=ka&category[]=1&category[]=2&category[]=3&category[]=4"
             "&category[]=5&category[]=6&place[]=2&page=1")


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
    assert [c.KEY for c in SOURCES] == ["gobatumi", "tradewithgeorgia", "compania", "bag", "icca", "eugbc", "amcham"]
    assert len({c.HOST for c in SOURCES}) == len(SOURCES)                  # one class = one host
    for cls in SOURCES:
        info = cls().info()
        assert cls.KEY and cls.HOST and cls.LABEL and cls.COVERAGE and cls.LIMITS, cls
        assert cls.TIER in (1, 2) and isinstance(cls.DEFAULT, bool)
        assert cls.ACCESS in ("json_api", "html", "html+jsonld")
        assert cls.GIVES and set(cls.GIVES) <= set(RECORD_FIELDS), cls
        assert cls.FILTERS and set(cls.FILTERS) <= {"category", "city", "query"}
        assert "robots.txt" in cls.LIMITS and "2026-12-16" in cls.LIMITS
        assert isinstance(cls.HEALTH_QUERY, dict) and info["source"] == cls.KEY and info["pacing_seconds"] >= 1.3
    assert GoBatumiAPI.REGIONS == ("adjara",) and GoBatumiAPI.TIER == 1 and GoBatumiAPI.DEFAULT is True
    assert TradeWithGeorgiaAPI.TIER == 1 and TradeWithGeorgiaAPI.DEFAULT is True
    for cls in (BagAPI, IccaAPI, EugbcAPI, AmchamAPI):
        assert cls.TIER == 2 and cls.DEFAULT is False and cls.FILTERS == ("query",)
    # compania: the terms of service restrict automated use -> opt-in, and no lookup by ID code alone
    assert CompaniaAPI.DEFAULT is False and CompaniaAPI.TIER == 2 and CompaniaAPI.ID_LOOKUP is False
    assert "commercial" in CompaniaAPI.LIMITS and "ID_LOOKUP = False" in CompaniaAPI.LIMITS
    assert not hasattr(CompaniaAPI, "company_by_id_code")
    assert "NO Content-Signal" in AmchamAPI.LIMITS


def test_bad_page_is_bad_input():
    for cls in SOURCES:
        api = cls()
        calls = stub(api, [])
        for bad in (0, -1, "x", None):
            r = api.search(page=bad)
            assert r["error_code"] == "bad_input" and r["source"] == cls.KEY, (cls, bad)
        assert calls == []


# ── gobatumi ────────────────────────────────────────────────────

def gobatumi():
    api = GoBatumiAPI()
    calls = stub(api, [("category[]=1&category[]=2", "gobatumi/catalog_hotels_batumi.json"),
                       ("category[]=24", "gobatumi/catalog_wine.json"),
                       ("/api/catalog", "gobatumi/catalog_empty.json"),
                       ("q=rio", "gobatumi/search_rio.json"),
                       ("q=abc", 'RAW:{"data": {"catalog": {"byTitle": []}}}'),
                       ("/api/search", "gobatumi/search_hilton.json"),
                       ("/api/getCatalogData", "gobatumi/catalog_data.json"),
                       ("/ka/catalog/sastumro-blumi", "gobatumi/detail_blumi.html"),
                       ("/ka/catalog/", not_found(api))])
    return api, calls


def test_gobatumi_listing():
    api, calls = gobatumi()
    r = api.search(category="hotel", city="batumi")
    assert calls == [GB_HOTELS] and r["source_url"] == GB_HOTELS and r["source"] == "gobatumi"
    assert r["total"] == 117 and r["page"] == 1 and r["has_more"] is True and len(r["items"]) == 5
    assert r["applied"] == {"category": "sastumroebi, sasualobiujetiani-sastumroebi, dabalbiujetiani-sastumroebi, "
                                        "aparthotels, saojaxo-sastumroebi, hostelebi", "city": "ბათუმი", "query": ""}
    assert r["not_applied"] == [] and "OR" in r["note"]
    names = [i["name"] for i in r["items"]]
    assert names == ["მეგობრობა", "ბესთ უესთერნ პრემიერ", "სასტუმრო 19", "წერეთელი", "გრანდ გლორია"]
    first, rich = r["items"][0], r["items"][1]
    assert set(RECORD_FIELDS) <= set(first)
    assert first["phones"] == ["+995555000001"] and first["city"] == "ბათუმი" and first["city_slug"] == "batumi"
    assert first["region"] == "adjara" and first["id_code"] == "" and first["categories"] == []
    assert first["source_url"] == "https://gobatumi.com/ka/catalog/megobroba" and first["source_id"] == "megobroba"
    assert rich["emails"] == ["info1@example.ge"] and rich["website"] == "https://www.bestwestern.com/en_US.html"
    assert rich["socials"] == ["https://www.facebook.com/Best-Western-Premier-Batumi-1797760473648827/"]
    assert rich["lat"] == 41.641164 and rich["lon"] == 41.616651 and rich["description"].startswith("სამუშაო საათები")
    # every phone format of the source ("555 00 00 03", "995555000004", "555000005") is normalized
    assert [i["phones"] for i in r["items"][2:]] == [["+995555000003"], ["+995555000004"], ["+995555000005"]]
    # TripAdvisor links in the source rows are aggregator links, never returned as socials / website
    links = [link for i in r["items"] for link in (i["socials"] + [i["website"]])]
    assert all("tripadvisor" not in link for link in links)
    assert r["items"][3]["socials"] == [] and r["items"][3]["website"] == ""


def test_gobatumi_category_mapping():
    api, calls = gobatumi()
    for text in ("winery", "ღვინო", "wine cellar", "Wine cellars", "ღვინის მარნები", "rvinis-marnebi",
                 "ВИННЫЕ ПОГРЕБА", "винные погреба"):
        r = api.search(category=text)
        assert calls[-1] == "https://gobatumi.com/api/catalog?locale=ka&category[]=24&page=1", text
        assert r["applied"]["category"] == "rvinis-marnebi" and r["total"] == 6 and len(r["items"]) == 3
        assert all(i["categories"] == ["ღვინის მარნები"] for i in r["items"])
    hi = api.search(category="ВЫСОКОКЛАССНЫЕ ГОСТИНИЦЫ")
    assert calls[-1].endswith("category[]=1&page=1") and hi["applied"]["category"] == "sastumroebi"
    # an entry whose address field holds an e-mail: it becomes an e-mail, not an address
    odd = r["items"][0]
    assert odd["name"] == "ანა-თეო" and odd["address"] == "" and odd["emails"] == ["estate4@example.ge"]
    # an exact canonical synonym means the whole canonical group; the site's own names mean one category
    api.search(category="hostel")
    assert "category[]=1&category[]=2&category[]=3&category[]=4&category[]=5&category[]=6" in calls[-1]
    for text in ("hostelebi", "ჰოსტელები", "Hostels"):
        api.search(category=text)
        assert calls[-1].endswith("locale=ka&category[]=6&page=1"), text
    api.search(category="cafe")
    assert "category[]=25&category[]=26&category[]=27&category[]=32" in calls[-1]
    api.search(category="ღამის კლუბი")                      # word match against the site's "ღამის კლუბები"
    assert calls[-1].endswith("category[]=30&page=1")


def test_gobatumi_city_mapping_and_region():
    api, calls = gobatumi()
    for city, place in (("ბათუმი", 2), ("Batumi", 2), ("kobuleti", 10), ("Чакви", 17), ("sarpi", 16), ("მახინჯაური", 12),
                        ("Квариати", 11), ("Махинджаури", 12), ("Зеленый Мыс", 13), ("Сарпи", 16),
                        ("Аджарисцхали", 1)):
        r = api.search(city=city)
        assert calls[-1] == f"https://gobatumi.com/api/catalog?locale=ka&place[]={place}&page=1", city
        assert r["applied"]["city"] == api.PLACES[place][0] and r["items"] == [] and r["total"] == 0
    n = len(calls)
    for city in ("tbilisi", "ქუთაისი", "Telavi", "atlantis"):
        r = api.search(category="hotel", city=city)
        assert r.get("not_applicable") is True and r["items"] == [] and "error" not in r, city
        assert "Adjara" in r["reason"] and r["source"] == "gobatumi"
    assert len(calls) == n                                   # nothing is requested for a place outside the region
    assert "ignored" not in api.search(city="batumi", page=3)["note"] and calls[-1].endswith("place[]=2&page=3")
    assert "place_id" not in "".join(calls)                  # place_id[] is ignored by the server - never sent


def test_gobatumi_unmapped_category_and_empty():
    api, calls = gobatumi()
    for text in ("clinic", "აფთიაქი", "law firm", "zzzz"):
        r = api.search(category=text)
        assert r.get("not_applicable") is True and "error" not in r and "no category" in r["reason"], text
    assert calls == []
    r = api.search(category="camping", city="batumi")        # a real category with no entry: not an error
    assert r["items"] == [] and r["total"] == 0 and r["has_more"] is False and "error" not in r
    assert "not_applicable" not in r and r["applied"]["category"] == "camping"


def test_gobatumi_name_query():
    api, calls = gobatumi()
    r = api.search(query="hilton")
    assert calls == ["https://gobatumi.com/api/search?locale=ka&q=hilton"]
    assert r["applied"] == {"category": "", "city": "", "query": "hilton"}
    assert r["not_applied"] == [] and r["total"] == 2 and r["has_more"] is False
    a, b = r["items"]
    assert a["name"] == "Hilton Batumi" and a["source_id"] == "Hilton-Batumi" and a["city_slug"] == "batumi"
    assert a["phones"] == ["+995555000009"] and a["emails"] == ["info7@example.ge"]
    assert a["website"] == "http://www.placeshilton.com/batumi" and a["lat"] == 41.649084
    assert b["name"] == "Pelion - Hilton Batumi" and b["emails"] == ["info8@example.ge"]
    # a name query + city: the site search cannot apply the place, but the rows carry their place (local filter)
    city = api.search(query="hilton", city="batumi")
    assert calls[-1] == "https://gobatumi.com/api/search?locale=ka&q=hilton"
    assert city["not_applied"] == ["city"] and city["total"] == 2 and "filter locally" in city["note"]
    # a name query + category cannot be served: search rows carry no categories -> not_applicable, no request
    n = len(calls)
    combo = api.search(query="hilton", category="hotel")
    assert combo.get("not_applicable") is True and combo["items"] == [] and len(calls) == n
    assert "no categories" in combo["reason"] and "category" in combo["reason"]
    assert api.search(query="hilton", category="hotel", city="batumi").get("not_applicable") is True and len(calls) == n
    assert api.search(query="hilton", page=2)["items"] == []
    assert api.search(query="ჰილტონი ბათუმი")["applied"]["query"] == "ჰილტონი ბათუმი"
    assert "q=%E1%83%B0" in calls[-1]
    # a 3-character name is a real name ("Rio"): the API decides, there is no client-side minimum
    rio = api.search(query="rio")
    assert calls[-1] == "https://gobatumi.com/api/search?locale=ka&q=rio"
    assert [i["name"] for i in rio["items"]] == ["Rio"] and rio["total"] == 1 and rio["not_applied"] == []
    item = rio["items"][0]
    assert item["source_id"] == "Rio" and item["city"] == "ბათუმი" and item["phones"] == ["+995555000021"]
    assert item["emails"] == ["info10@example.ge"] and item["website"] == "https://rio.example.ge"
    assert item["socials"] == ["https://www.facebook.com/example-rio"]              # never the tripadvisor link
    abc = api.search(query="abc")                          # short query: the API is asked and may return nothing
    assert calls[-1] == "https://gobatumi.com/api/search?locale=ka&q=abc"
    assert abc["items"] == [] and abc["total"] == 0 and "not_applicable" not in abc and "error" not in abc
    n = len(calls)
    assert api.search(query="hilton", city="tbilisi").get("not_applicable") is True and len(calls) == n


def test_gobatumi_company():
    api, calls = gobatumi()
    d = api.company("sastumro-blumi")
    assert calls == ["https://gobatumi.com/ka/catalog/sastumro-blumi"]
    assert d["found"] is True and d["name"] == "სასტუმრო ბლუმი" and d["categories"] == ["სასტუმროები"]
    assert d["address"] == "გ. მაზნიაშვილის ქ. №43" and d["region"] == "adjara"
    assert d["phones"] == ["+995555000012"] and d["emails"] == ["info9@example.ge"]
    assert d["website"] == "https://www.hotelbloom.ge"
    assert d["socials"] == ["https://www.facebook.com/HOTELBLOOMBATUMI/?epa=SEARCH_BOX"]
    assert all("tripadvisor" not in s for s in d["socials"])
    assert d["description"] == ("სხვა სერვისები სამუშაო საათები: მიღება-14:00 / გასვლა-12:00 ზოგადი მომსახურება: "
                               "საკრედიტო ბარათებით გადახდა, უფასო Wi-Fi, პარკინგი. დამატებითი ინფორმაცია "
                               "სასტუმრო ბლუმი მდებარეობს ბათუმის ცენტრში, ზღვიდან 150 მეტრში.")
    assert "..." not in d["description"] and "საკრედიტო ბარა..." not in d["description"]
    assert d["source_url"] == calls[0] and d["source_id"] == "sastumro-blumi" and d["source"] == "gobatumi"
    gone = api.company('sastumro-"palma"')
    assert gone["found"] is False and "error" not in gone and calls[-1].endswith("/ka/catalog/sastumro-%22palma%22")
    n = len(calls)
    for bad in ("", "a/b", "x?y=1", "two words"):
        assert api.company(bad)["error_code"] == "bad_input"
    assert len(calls) == n


def test_gobatumi_categories_match_the_live_list():
    api, calls = gobatumi()
    c = api.categories()
    assert calls == ["https://gobatumi.com/api/getCatalogData?locale=ka"] and c["total"] == 24
    live = {i["id"]: (i["slug"], i["name"]) for i in c["items"]}
    assert live == {cid: (slug, ka) for cid, (slug, ka, _, _) in api.SITE_CATEGORIES.items()}      # tripwire
    assert {i["slug"]: i["canonical"] for i in c["items"]}["hostelebi"] == "hotel"
    assert all(cid in api.SITE_CATEGORIES for ids in api.CATEGORY_MAP.values() for cid in ids)
    data = json.loads(fx("gobatumi/catalog_data.json"))
    places = {p["id"]: {t["locale"]: t["title"] for t in p["translations"]} for p in data["places"]}
    assert places == {pid: {"ka": ka, "en": en, "ru": ru} for pid, (ka, en, ru) in api.PLACES.items()}
    live_ru = {cid: ru for cid, (_, _, _, ru) in api.SITE_CATEGORIES.items()}
    fixture_ru = {c["id"]: next((t["title"] for t in c["translations"] if t["locale"] == "ru"), "")
                  for c in data["categories"]}
    assert live_ru == fixture_ru
    assert set(api.CATEGORY_MAP) <= set(CATEGORIES)


def test_gobatumi_layout_changed():
    for body, call in (('RAW:{"facilities": []}', lambda a: a.search(category="hotel")),
                       ('RAW:{"data": []}', lambda a: a.search(category="hotel")),
                       ("RAW:<html><body>maintenance</body></html>", lambda a: a.search(city="batumi")),
                       ('RAW:{"facilities": {"data": [{"id": 1}], "total": 1}}', lambda a: a.search()),
                       ('RAW:{"data": {"news": {}}}', lambda a: a.search(query="hilton")),
                       ('RAW:{"regions": []}', lambda a: a.categories()),
                       ("RAW:<html><body><h1>new design</h1></body></html>", lambda a: a.company("x"))):
        api = GoBatumiAPI()
        stub(api, [("", body)])
        r = call(api)
        assert r.get("error_code") == "layout_changed" and "items" not in r, body


# ── tradewithgeorgia ────────────────────────────────────────────

def twg():
    api = TradeWithGeorgiaAPI()
    calls = stub(api, [("q=marani", "tradewithgeorgia/list_q_marani.html"),
                       ("q=zzqxjvkw", "tradewithgeorgia/list_empty.html"),
                       ("page=999", "tradewithgeorgia/list_pastend.html"),
                       ("/companies/0_22291774596075", "tradewithgeorgia/detail_marani.html"),
                       ("/companies/0_21821726663621", "tradewithgeorgia/detail_telavi.html"),
                       ("/companies/", not_found(api)),
                       ("/companies", "tradewithgeorgia/list_wine.html")])
    return api, calls


def test_twg_listing():
    api, calls = twg()
    r = api.search(category="winery")
    assert calls == ["https://tradewithgeorgia.com/companies?category=17"] and r["source_url"] == calls[0]
    assert r["total"] == 253 and r["page"] == 1 and r["has_more"] is True and r["source"] == "tradewithgeorgia"
    assert r["applied"] == {"category": "Wine", "city": "", "query": ""} and r["not_applied"] == []
    assert [i["name"] for i in r["items"]] == ["ORILO", "CES", "Khodeli Winery", "GK winery",
                                               "Individual entrepreneur Nino Example", "Chateau Manavi"]
    first = r["items"][0]
    assert first["source_url"] == "https://tradewithgeorgia.com/companies/0_37411789047938"
    assert first["source_id"] == "0_37411789047938" and first["categories"] == ["Food & Beverage"]
    # the cards carry nothing else - contacts come from company()
    assert all(not i["phones"] and not i["emails"] and not i["website"] and not i["city"] for i in r["items"])
    assert r["items"][4]["entity_kind"] == "individual_entrepreneur" and first["entity_kind"] == "unknown"
    assert "company(source_id)" in r["note"]


def test_twg_category_mapping():
    api, calls = twg()
    for text, option in (("winery", 17), ("ღვინო", 17), ("Wine", 17), ("wine", 17), ("Tea", 16), ("furniture", 51),
                         ("food production", 1), ("Food & Beverage", 1), ("it", 34), ("honey", 24),
                         ("construction materials", 55), ("სამშენებლო მასალები", 55)):
        r = api.search(category=text)
        assert calls[-1] == f"https://tradewithgeorgia.com/companies?category={option}", text
        assert r["applied"]["category"] == api.SITE_CATEGORIES[option][0]
    n = len(calls)
    for text in ("hotel", "სასტუმრო", "კლინიკა", "zzzz"):
        r = api.search(category=text)
        assert r.get("not_applicable") is True and "error" not in r and "no sector" in r["reason"], text
    assert len(calls) == n


def test_twg_query_city_and_paging():
    api, calls = twg()
    r = api.search(category="wine", query="marani")
    assert calls[-1] == "https://tradewithgeorgia.com/companies?q=marani&category=17"
    assert r["applied"] == {"category": "Wine", "city": "", "query": "marani"} and r["not_applied"] == []
    assert r["total"] == 33
    assert [i["name"] for i in r["items"]][:2] == ["Mandzula's Marani", "Tezi Winery"]
    assert any(i["name"] == "IE Giorgi Example" and i["entity_kind"] == "individual_entrepreneur" for i in r["items"])
    # the site has no city filter and the listing cards carry no city/address: not_applicable, no request
    n = len(calls)
    for kw in ({"category": "wine", "query": "marani", "city": "telavi"}, {"category": "winery", "city": "telavi"},
               {"query": "x", "city": "tbilisi"}):
        city = api.search(**kw)
        assert city.get("not_applicable") is True and city["items"] == [] and "error" not in city, kw
        assert "city" in city["reason"] and "company(source_id)" in city["reason"] and len(calls) == n
    api.search(query="ღვინის მარანი", page=2)
    assert calls[-1].startswith("https://tradewithgeorgia.com/companies?q=%E1%83%A6") and calls[-1].endswith("&page=2")
    api.search()
    assert calls[-1] == "https://tradewithgeorgia.com/companies"


def test_twg_empty_and_past_the_end_are_not_errors():
    api, _ = twg()
    r = api.search(query="zzqxjvkw")
    assert r["items"] == [] and r["total"] == 0 and r["has_more"] is False and "error" not in r
    assert "not_applicable" not in r
    r = api.search(page=999)
    assert r["items"] == [] and r["total"] == 1293 and r["has_more"] is False and "past the last page" in r["note"]


def test_twg_company_with_contact_person():
    api, calls = twg()
    d = api.company("0_22291774596075")
    assert calls == ["https://tradewithgeorgia.com/companies/0_22291774596075"] and d["source_url"] == calls[0]
    assert d["found"] is True and d["name"] == "Mandzula's Marani" and d["source_id"] == "0_22291774596075"
    assert d["contact_person"] == {"name": "Nino Example", "role": "Sales manager", "phone": "+995555000001",
                                   "email": "nino@example.ge"}
    assert "2 contact persons" in d["note"] and "Giorgi Example" not in json.dumps(d, ensure_ascii=False)
    assert d["categories"] == ["Food & Beverage", "Wine"] and d["region"] == "kakheti"
    assert d["regions_published"] == "Kakheti" and d["founded_year"] == "2019"
    assert d["address"] == "Kvareli, Example str. 1" and d["phones"] == ["+995555000001"]
    assert d["emails"] == ["info@example.ge"] and d["website"] == ""
    assert d["socials"] == ["https://www.facebook.com/MandzulasMarani"]
    assert d["description"].startswith("Mandzula’s Marani is a family-owned boutique winery")
    assert d["id_code"] == "" and d["director"] == ""


def test_twg_company_with_website_and_misses():
    api, calls = twg()
    d = api.company("0_21821726663621")
    assert d["name"] == "JSC Telavi Wine Cellar" and d["website"] == "https://marani.ge/ka"
    assert d["phones"] == ["+995555000003"] and d["emails"] == ["office@example.ge"] and d["contact_person"] is None
    assert d["city_slug"] == "telavi" and d["region"] == "kakheti" and d["founded_year"] == "1996"
    assert d["categories"] == ["Food & Beverage", "Wine", "Alcoholic beverages"] and "note" not in d
    assert d["socials"] == ["https://www.facebook.com/TelaviWineCellar"]
    gone = api.company("0_1")
    assert gone == {"found": False, "source": "tradewithgeorgia", "source_id": "0_1",
                    "source_url": "https://tradewithgeorgia.com/companies/0_1"}
    n = len(calls)
    for bad in ("", "abc", "12", "0_1/../x", "0_1?x"):
        assert api.company(bad)["error_code"] == "bad_input"
    assert len(calls) == n


def test_twg_categories_match_the_live_list():
    api, calls = twg()
    c = api.categories()
    assert calls == ["https://tradewithgeorgia.com/companies"] and c["total"] == 50
    assert {i["id"]: i["name"] for i in c["items"]} == {k: v[0] for k, v in api.SITE_CATEGORIES.items()}   # tripwire
    tops = {i["name"] for i in c["items"] if i["top_level"]}
    assert tops == {n for n, parent in api.SITE_CATEGORIES.values() if not parent} and len(tops) == 6
    assert {i["name"]: i["canonical"] for i in c["items"]}["Wine"] == "winery"
    assert set(api.CATEGORY_MAP) <= set(CATEGORIES) and set(api.CATEGORY_MAP.values()) <= set(api.SITE_CATEGORIES)


def test_twg_layout_changed():
    cards_gone = fx("tradewithgeorgia/list_wine.html").replace('<a class="wrap"', '<a class="card"')
    for body, call in (("RAW:<html><body>redesigned</body></html>", lambda a: a.search(category="winery")),
                       ("RAW:" + cards_gone, lambda a: a.search(category="winery")),
                       ("RAW:<html><body>redesigned</body></html>", lambda a: a.company("0_22291774596075")),
                       ("RAW:<html><body>redesigned</body></html>", lambda a: a.categories())):
        api = TradeWithGeorgiaAPI()
        stub(api, [("", body)])
        r = call(api)
        assert r.get("error_code") == "layout_changed" and "items" not in r and "found" not in r


# ── compania ────────────────────────────────────────────────────

def compania():
    api = CompaniaAPI()
    calls = stub(api, [("search=hotel&page=3", "compania/list_search_p3.html"),
                       ("search=", "compania/list_empty.html"),
                       ("/400000008/hotel-kruizi", "compania/detail_hotel.html"),
                       ("/companies", "compania/list_hotel.html"),
                       ("compania.ge/4", not_found(api))])
    return api, calls


def test_compania_listing():
    api, calls = compania()
    r = api.search(category="hotel")
    url = f"https://compania.ge/companies?category={HOTEL_KA}"
    assert calls == [url] and r["source_url"] == url and r["source"] == "compania"
    assert r["total"] == 287 and r["page"] == 1 and r["has_more"] is True and len(r["items"]) == 6
    assert r["applied"] == {"category": "სასტუმრო", "city": "", "query": ""} and r["not_applied"] == []
    assert [i["name"] for i in r["items"]] == ["21 (ოცდაერთი)", "აბასთუმანი", "აბრუ ჰოტელს", "აგავა",
                                               "აიეტის სასახლე", "ალტი ჰატი"]
    first = r["items"][0]
    assert first["id_code"] == "400000001" and first["entity_kind"] == "legal_entity"
    assert first["source_url"] == "https://compania.ge/400000001/21-otsdaerti"
    assert first["source_id"] == "400000001/21-otsdaerti" and first["categories"] == ["სასტუმრო"]
    assert first["city"] == "თბილისი" and first["city_slug"] == "tbilisi" and first["region"] == "tbilisi"
    assert first["address"].startswith("თბილისი / (ისანი)")
    kutaisi = r["items"][4]
    assert kutaisi["city"] == "ქუთაისი" and kutaisi["city_slug"] == "kutaisi" and kutaisi["region"] == "imereti"
    assert "commercial" in r["note"]


def test_compania_individual_entrepreneurs_are_masked():
    api, calls = compania()
    r = api.search(category="hotel")
    ies = [i for i in r["items"] if i.get("id_code_withheld")]
    assert [i["name"] for i in ies] == ["აბასთუმანი", "აგავა"]
    for i in ies:
        assert i["id_code"] == "" and i["entity_kind"] == "individual_entrepreneur"
        assert i["source_id"] == "" and i["source_url"] == r["source_url"]        # the page URL holds the number
        assert i["address"] == "" and i["city"] in ("ადიგენი", "თბილისი")          # city kept, street withheld
        assert i["categories"]
    assert "000000000" in fx("compania/list_hotel.html")                          # ...which the page does carry
    assert not PERSONAL_NO.search(json.dumps(r, ensure_ascii=False))
    assert "personal number" in r["note"]
    n = len(calls)
    refused = api.company("00000000002/abastumani")
    assert refused["error_code"] == "bad_input" and "not requested" in refused["error"] and len(calls) == n


def test_compania_category_mapping():
    api, calls = compania()
    enc = "https://compania.ge/companies?category="
    for text in ("hotel", "სასტუმრო", "სასტუმროები", "hotels", "отель"):
        assert api.search(category=text)["applied"]["category"] == "სასტუმრო" and calls[-1] == enc + HOTEL_KA, text
    for text, tag in (("ჰოსტელი", "ჰოსტელი"), ("საბავშვო ბაღი", "საბავშვო ბაღი"), ("dentist", "სტომატოლოგია"),
                      ("law firm", "იურიდიული მომსახურება"), ("gym", "სატრენაჟორო დარბაზი"),
                      ("ცემენტის საწარმო", "ცემენტის საწარმო")):          # the last one: a site tag outside the map
        r = api.search(category=text)
        assert r["applied"]["category"] == tag and "error" not in r and "not_applicable" not in r, text
    n = len(calls)
    r = api.search(category="manufacturing")                 # canonical, but the site has no single tag for it
    assert r.get("not_applicable") is True and "error" not in r and len(calls) == n
    r = api.search(category="ზღაპრული კატეგორია")             # free Georgian text: checked against the page's own list
    assert r.get("not_applicable") is True and "no category named" in r["reason"] and len(calls) == n + 1
    # tripwire: every mapped tag exists in the live category list (the fixture keeps the full <select>)
    live = set(api._options(fx("compania/list_hotel.html")))
    assert len(live) == 698 and set(api.CATEGORY_MAP) <= set(CATEGORIES)
    assert not [t for tags in api.CATEGORY_MAP.values() for t in tags if t not in live]


def test_compania_query_paging_city_and_empty():
    api, calls = compania()
    r = api.search(query="hotel", page=3, city="tbilisi")
    assert calls[-1] == "https://compania.ge/companies?search=hotel&page=3"
    assert r["total"] == 42 and r["page"] == 3 and r["has_more"] is False and len(r["items"]) == 2
    assert r["applied"] == {"category": "", "city": "", "query": "hotel"} and r["not_applied"] == ["city"]
    assert r["items"][1]["name"] == "ჰოტელ კრუიზი" and r["items"][1]["source_id"].endswith("/hotel-kruizi")
    r = api.search(category="hotel", query="ასტორია", page=2)
    assert calls[-1].startswith(f"https://compania.ge/companies?category={HOTEL_KA}&search=%E1%83%90") \
        and calls[-1].endswith("&page=2")
    r = api.search(query="400000001")                        # the site search does not match ID codes
    assert r["items"] == [] and r["total"] == 0 and r["has_more"] is False and "error" not in r
    assert "not_applicable" not in r


def test_compania_page_past_the_end_is_empty_not_an_error():
    api = CompaniaAPI()
    err = not_found(api)
    calls = stub(api, [("page=99", err), ("page=2", err)])
    r = api.search(category="hotel", page=99)
    assert calls == [f"https://compania.ge/companies?category={HOTEL_KA}&page=99"]
    assert r["items"] == [] and r["total"] is None and r["page"] == 99 and r["has_more"] is False
    assert "error" not in r and "not_applicable" not in r and "past the last page" in r["note"]
    assert r["applied"] == {"category": "სასტუმრო", "city": "", "query": ""}
    r2 = api.search(category="hotel", city="tbilisi", page=2)
    assert calls[-1] == f"https://compania.ge/companies?category={HOTEL_KA}&page=2"
    assert r2["items"] == [] and r2["total"] is None and r2["page"] == 2 and r2["has_more"] is False
    assert r2["not_applied"] == ["city"] and "city was NOT applied" in r2["note"]
    # page 1 is still a real failure: only a page past the first is treated as the end of the listing
    api2 = CompaniaAPI()
    stamp = stub(api2, [("", not_found(api2))])
    first = api2.search(category="hotel")
    assert first.get("error_code") == "not_found" and len(stamp) == 1


def test_compania_company():
    api, calls = compania()
    d = api.company("400000008/hotel-kruizi")
    assert calls == ["https://compania.ge/400000008/hotel-kruizi"] and d["source_url"] == calls[0]
    assert d["found"] is True and d["name"] == "ჰოტელ კრუიზი" and d["id_code"] == "400000008"
    assert d["director"] == "გიორგი მაგალითაძე" and d["legal_form"] == "შ.პ.ს" and d["entity_kind"] == "legal_entity"
    assert d["phones"] == ["+995555000001"] and d["emails"] == ["info@example.ge"]     # JSON-LD, not the masked HTML
    assert d["website"] == "https://www.cruise.ge" and d["socials"] == ["https://www.facebook.com/cruise.ge"]
    assert d["categories"] == ["სასტუმრო"] and d["lat"] == 41.761539 and d["lon"] == 44.779925
    assert d["address"].startswith("თბილისი / (დიდუბე)") and d["city"] == "თბილისი" and d["city_slug"] == "tbilisi"
    assert d["description"].startswith("Cruise Hotel & Restaurant") and d["source_id"] == "400000008/hotel-kruizi"
    gone = api.company("400000099/no-such-company")
    assert gone["found"] is False and "error" not in gone
    n = len(calls)
    for bad in ("", "400000001", "hotel-kruizi", "40000000/x", "400000001/a/b", "400000001/x?y"):
        assert api.company(bad)["error_code"] == "bad_input", bad
    assert len(calls) == n                                    # no lookup by ID code alone - nothing is requested


def test_compania_only_permitted_paths_are_requested():
    api, calls = compania()
    api.search()
    api.search(category="hotel", page=2)
    api.search(query="hotel", page=3)
    api.search(category="restaurant", query="x")
    api.categories()
    api.company("400000008/hotel-kruizi")
    api.company("00000000002/abastumani")
    api.health()
    assert len(calls) == 7
    for url in calls:
        path = url.split("compania.ge", 1)[1]
        assert re.fullmatch(r"/companies(\?.*)?|/\d{9}/[A-Za-z0-9\-]+", path), url
        assert not re.search(r"/(api|admin|dashboard|storage|vendor)/|/\d{11}", path), url


def test_compania_layout_changed():
    page = fx("compania/list_hotel.html")
    renamed = re.sub(r'<option value="სასტუმრო">სასტუმრო</option>', "", page)
    for body, call in (("RAW:<html><body>redesigned</body></html>", lambda a: a.search(category="hotel")),
                       ("RAW:" + page.replace("card-lift", "card-new"), lambda a: a.search(category="hotel")),
                       ("RAW:" + renamed, lambda a: a.search(category="hotel")),          # a mapped tag vanished
                       ("RAW:<html><body>redesigned</body></html>", lambda a: a.categories()),
                       ("RAW:<html><body>redesigned</body></html>", lambda a: a.company("400000001/x")),
                       ("RAW:" + fx("compania/detail_hotel.html").replace('"taxID": "400000008"', '"taxID": "400000002"'),
                        lambda a: a.company("400000008/hotel-kruizi"))):
        api = CompaniaAPI()
        stub(api, [("", body)])
        r = call(api)
        assert r.get("error_code") == "layout_changed" and "items" not in r and "found" not in r


# ── associations ────────────────────────────────────────────────

def test_association_bag_and_amcham():
    bag = BagAPI()
    calls = stub(bag, [("", "associations/bag_members.html")])
    r = bag.search()
    assert calls == ["https://www.bag.ge/en/members"] and r["source_url"] == calls[0] and r["total"] == 6
    assert [i["name"] for i in r["items"]][:4] == ["Academy Group", "Adjara Group", "Bank of Georgia", "BasisBank"]
    assert r["items"][0]["website"] == "http://lutecia.ge/index.php?route=common/home"
    assert r["items"][0]["description"].startswith("For over two decades") and r["items"][4]["website"] == ""
    by = {i["name"]: i for i in r["items"]}
    assert by["Example Holding"]["website"] == "https://example-holding.ge"
    assert by["Example Holding"]["description"] == ("Example Holding is a synthetic member whose description is "
                                                   "published in a plain div. A second synthetic paragraph in another div.")
    assert all(i["source"] == "bag" and i["source_url"] == calls[0] and not i["phones"] for i in r["items"])
    # a member list has no category or city filter (the rows carry no such data): not_applicable, no request
    n = len(calls)
    for kw in ({"query": "bank", "category": "finance", "city": "tbilisi"}, {"category": "finance"},
               {"city": "tbilisi"}, {"query": "bank", "city": "tbilisi"}):
        na = bag.search(**kw)
        assert na.get("not_applicable") is True and na["items"] == [] and "error" not in na, kw
        assert ("category" in na["reason"]) == ("category" in kw) and ("city" in na["reason"]) == ("city" in kw)
        assert len(calls) == n
    assert [i["name"] for i in bag.search(query="bank")["items"]] == ["Bank of Georgia", "BasisBank"]
    assert [i["name"] for i in bag.search(query="ბანკი")["items"]] == ["Bank of Georgia", "BasisBank"]
    am = AmchamAPI()
    calls = stub(am, [("", "associations/amcham_members.html")])
    r = am.search(query="bank")
    assert calls == ["https://amcham.ge/members_01.php"] and [i["name"] for i in r["items"]] == ["Bank of Georgia", "ProCredit Bank"]
    assert r["items"][0]["website"] == "http://www.bog.ge" and r["items"][0]["source"] == "amcham"
    assert r["items"][0]["source_url"] == "https://amcham.ge/members_01.php#bankofgeorgia"
    all_members = am.search()["items"]
    assert [i["name"] for i in all_members] == ["Bank of Georgia", "Wolt Georgia", "KPMG Georgia LLC",
                                                "ProCredit Bank", "Example Holdings LLC", "Example Social LLC"]
    aby = {i["name"]: i for i in all_members}
    assert aby["Example Holdings LLC"]["website"] == "https://example-holdings.ge"      # double-quoted href
    assert aby["Example Social LLC"]["website"] == "" and \
        aby["Example Social LLC"]["socials"] == ["https://www.facebook.com/example-social"]


def test_association_icca_and_eugbc():
    icca = IccaAPI()
    calls = stub(icca, [("", "associations/icca_posts.json")])
    r = icca.search(query="bank")                             # a Latin query finds the Georgian names too
    assert calls == ["https://icca.ge/ka/wp-json/wp/v2/posts?categories=7&per_page=100&_fields=id,link,title,excerpt"]
    assert [i["name"] for i in r["items"]] == ["ბაზის ბანკი"] and r["total"] == 1
    item = r["items"][0]
    assert item["source_url"] == "https://icca.ge/ka/asocirebuli-wevri-kompaniebi/bazis-banki/"
    assert item["source_id"] == "10446" and item["description"].startswith("ბაზისბანკი") and item["website"] == ""
    assert icca.search()["total"] == 4 and icca.search(query="ბანკი")["total"] == 1
    eu = EugbcAPI()
    calls = stub(eu, [("", "associations/eugbc_members.html")])
    r = eu.search()
    assert calls == ["https://eugbc.net/membership/corporate-members/"] and r["total"] == 10
    by = {i["name"]: i for i in r["items"]}
    assert by["APM TERMINALS POTI"]["website"] == "https://www.apmterminals.com/en/poti"
    assert by["BANK OF GEORGIA"]["website"] == "http://www.bog.ge"                      # "BANK OF&nbsp;GEORGIA"
    assert by["Pontos Maritime LLC"]["website"] == "" and by["Foresight Investment Group"]["website"] == "https://foresight.ge"
    assert by["OHM Energy Georgia"]["website"] == "" and by["OHM Energy Georgia"]["socials"][0].startswith("https://www.facebook.com/OHM-")
    assert by["IBCCS Georgia"]["website"] == "https://www.ibccs.ge"                     # no <strong>, logo link only
    assert by["HERETI ENERGY"]["website"] == "" and by["BIOPHARM"]["website"] == ""     # name-only cards
    assert sum(i["name"].lower() == "bank of georgia" for i in r["items"]) == 1          # case-insensitive dedupe
    assert [i["name"] for i in eu.search(query="bank")["items"]] == ["BANK OF GEORGIA", "TBC BANK"]


def test_filters_adapters_cannot_apply_are_skipped_by_the_aggregator(monkeypatch):
    """The adapters return not_applicable for filter combinations their rows cannot answer, so the
    aggregator skips the source instead of emptying it with a local filter over missing fields."""
    import business_api
    monkeypatch.setenv("ORDO_BUSINESS_CACHE", "off")
    gb = GoBatumiAPI()
    gb_calls = stub(gb, [("/api/search", "gobatumi/search_hilton.json")])
    tw = TradeWithGeorgiaAPI()
    tw_calls = stub(tw, [("/companies", "tradewithgeorgia/list_wine.html")])
    bag = BagAPI()
    bag_calls = stub(bag, [("", "associations/bag_members.html")])
    bs = business_api.BusinessSearch(adapters=[gb, tw, bag], timeout=5)
    cases = (("gobatumi", {"category": "hotel", "query": "hilton"}, gb_calls),
             ("tradewithgeorgia", {"category": "winery", "city": "telavi"}, tw_calls),
             ("bag", {"category": "finance"}, bag_calls),
             ("bag", {"query": "bank", "city": "tbilisi"}, bag_calls))
    for source, kw, calls in cases:
        n = len(calls)
        out = bs.search(sources=[source], **kw)
        assert out["items"] == [] and out["total_unique"] == 0 and out["partial"] is False, (source, kw, out)
        assert {s["source"] for s in out["skipped_sources"]} == {source} and len(calls) == n, (source, kw, out)
    # the same adapters still answer the combinations their rows can serve
    assert [i["name"] for i in gb.search(query="hilton")["items"]] == ["Hilton Batumi", "Pelion - Hilton Batumi"]
    assert gb_calls[-1] == "https://gobatumi.com/api/search?locale=ka&q=hilton"
    assert tw.search(category="winery")["total"] == 253 and bag.search(query="bank")["total"] == 2


def test_association_paging_empty_and_layout():
    api = BagAPI()
    api.PAGE_SIZE = 2
    stub(api, [("", "associations/bag_members.html")])
    r1, r3, r4 = api.search(), api.search(page=3), api.search(page=4)
    assert len(r1["items"]) == 2 and r1["has_more"] is True and r1["total"] == 6
    assert len(r3["items"]) == 2 and r3["has_more"] is False and r4["items"] == [] and "error" not in r4
    none = api.search(query="zzzz")
    assert none["items"] == [] and none["total"] == 0 and "error" not in none and "not_applicable" not in none
    for cls, body in ((BagAPI, "RAW:<html><body>redesigned</body></html>"), (IccaAPI, "RAW:[]"),
                      (IccaAPI, "RAW:<html>not json</html>"), (EugbcAPI, "RAW:<html><body>x</body></html>"),
                      (AmchamAPI, "RAW:<html><body><table><tr><td>x</td></tr></table></body></html>")):
        api = cls()
        stub(api, [("", body)])
        r = api.search(query="bank")
        assert r.get("error_code") == "layout_changed" and "items" not in r, cls
        assert api.health()["ok"] is False and api.health()["error_code"] == "layout_changed"


# ── HTTP errors (through the real BusinessSource._get) ──────────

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


def _all_calls(api):
    yield lambda: api.search(**api.HEALTH_QUERY)
    if api.KEY in ("gobatumi", "tradewithgeorgia", "compania"):
        yield lambda: api.company({"gobatumi": "sastumro-blumi", "tradewithgeorgia": "0_22291774596075",
                                   "compania": "400000008/hotel-kruizi"}[api.KEY])
        yield api.categories
    if api.KEY == "gobatumi":
        yield lambda: api.search(query="hilton")


def test_blocked_rate_limited_and_captcha_are_structured_errors(monkeypatch):
    seen = []
    state = {"mode": 403}

    def urlopen(req, timeout=None):
        seen.append(req.full_url)
        assert req.get_header("User-agent") == business_common.UA          # the honest UA, always
        if state["mode"] == "challenge":
            return _Resp("<html><head><title>Just a moment...</title></head><body>cf-challenge</body></html>")
        raise urllib.error.HTTPError(req.full_url, state["mode"], "Blocked", {}, None)
    monkeypatch.setattr(business_common.urllib.request, "urlopen", urlopen)
    for mode, code in ((403, "blocked"), (429, "rate_limited"), ("challenge", "captcha_required"), (500, "http_error")):
        state["mode"] = mode
        for cls in SOURCES:
            api = cls(rate_limit=0)
            for call in _all_calls(api):
                n = len(seen)
                r = call()
                assert r.get("error_code") == code and code in ERROR_CODES, (cls.KEY, mode, r)
                assert r["source"] == cls.KEY and "items" not in r and "found" not in r
                assert len(seen) == n + 1                                    # one request, no retry, no workaround
            h = api.health()
            assert h["ok"] is False and h["error_code"] == code and h["records"] == 0
    assert all(urllib_host(u) in {c.HOST for c in SOURCES} for u in seen)


def urllib_host(url):
    return url.split("//", 1)[1].split("/", 1)[0]


# ── personal data ───────────────────────────────────────────────

def test_no_personal_number_in_any_output():
    outs = []
    api, _ = gobatumi()
    outs += [api.search(category="hotel", city="batumi"), api.search(category="winery"), api.search(query="hilton"),
             api.company("sastumro-blumi"), api.categories()]
    api, _ = twg()
    outs += [api.search(category="winery"), api.search(query="marani"), api.company("0_22291774596075"),
             api.company("0_21821726663621"), api.categories()]
    api, _ = compania()
    outs += [api.search(category="hotel"), api.search(query="hotel", page=3), api.company("400000008/hotel-kruizi"),
             api.company("00000000002/abastumani"), api.categories()]
    for cls, name in ((BagAPI, "bag_members.html"), (IccaAPI, "icca_posts.json"), (EugbcAPI, "eugbc_members.html"),
                      (AmchamAPI, "amcham_members.html")):
        api = cls()
        stub(api, [("", "associations/" + name)])
        outs.append(api.search())
    blob = json.dumps(outs, ensure_ascii=False)
    assert len(outs) == 19 and not PERSONAL_NO.findall(blob)
    # a personal number hidden in a name / address never survives record building either
    rec = CompaniaAPI()._rec("https://compania.ge/companies", "ი/მ მაგალითი 00000000001", address="ქ. 1, 00000000002")
    assert not PERSONAL_NO.search(json.dumps(rec, ensure_ascii=False)) and "[number withheld]" in rec["name"]


def test_fixtures_are_synthetic():
    """Every phone, e-mail, ID code and personal number in the fixture folders is a synthetic one."""
    email = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
    files = [p for d in MINE for p in sorted((FIX / d).glob("*")) if p.is_file()]
    assert len(files) == 21
    for p in files:
        text = p.read_text(encoding="utf-8")
        assert p.stat().st_size < 150_000, p.name
        assert "wire:snapshot" not in text and "csrf-token" not in text, p.name
        for e in email.findall(text):
            assert e.endswith("@example.ge"), (p.name, e)
        for run in re.findall(r"(?<![\w.%/-])\+?\d[\d ()-]{7,16}\d(?![\w.%-])", text):       # phone-like runs
            if re.match(r"20\d\d-\d\d-\d\d\b", run) or re.fullmatch(r"\d{1,3}(?: 000){2}", run):
                continue
            digits = re.sub(r"\D", "", run)
            if len(digits) in (9, 10, 12) and (run.startswith("+") or " " in run or digits[:3] in ("995", "555")):
                assert re.fullmatch(r"(995|0)?5550000\d\d", digits), (p.name, run)
        for href in re.findall(r'href="tel:([^"]+)"', text):
            assert re.fullmatch(r"(995)?5550000\d\d", re.sub(r"\D", "", href)), (p.name, href)
        for run in re.findall(r"(?<![\w.%-])\d{9}(?![\w.%-])", text):                          # ID codes / phones
            assert re.fullmatch(r"4000000\d\d|5550000\d\d", run), (p.name, run)
        for run in re.findall(r"(?<![\w.%-])\d{11}(?![\w.%-])", text):                         # personal numbers
            assert re.fullmatch(r"000000000\d\d", run), (p.name, run)
        for run in re.findall(r"(?<![\w.%-])\d{12}(?![\w.%-])", text):
            assert re.fullmatch(r"9955550000\d\d", run), (p.name, run)
    # the people the sources name are the synthetic ones
    api, _ = compania()
    assert api.company("400000008/hotel-kruizi")["director"] == "გიორგი მაგალითაძე"
    api, _ = twg()
    assert api.company("0_22291774596075")["contact_person"]["name"] == "Nino Example"
    people = re.findall(r"<b>([^<|]+)\|", fx("tradewithgeorgia/detail_marani.html"))
    assert [x.strip() for x in people] == ["Nino Example", "Giorgi Example"]
    assert '"name": "გიორგი მაგალითაძე"' in fx("compania/detail_hotel.html")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _harness import run
    run(globals())
