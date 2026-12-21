"""Offline tests for business_verticals_api.py: Doc100Source, MedicardSource, KorterSource, WineGovSource,
GetWineSource, FixupSource.

Fixtures under tests/fixtures/business/{doc100,medicard,korter,wine_gov,getwine,fixup}/ come from pages / JSON
captured on 2026-12-16 with the project's own User-Agent, trimmed to a few entries. The page shell around the
data was cut down to the element the adapter reads (the Next.js flight chunks, ``window.INITIAL_STATE``,
``bp-boot``, the register blocks, the list rows / cards), with the data re-serialized after trimming. Every
phone, e-mail, ID code and personal number is synthetic (phones +9955550000NN, e-mails infoN@example.ge, ID
codes 4000000NN, personal numbers 000000000NN) and so is every person (reviewers, doctors, staff, natural
persons of the wine register, mechanics: "გიორგი მაგალითაძე" / "ნინო მაგალითაძე" / "Nino Example" /
"Giorgi Example"). `*_empty.*`, `fixup/shell.html`, `korter/building_page.html` and the minimal additions
(`doc100/city_rustavi.html`, `medicard/api_mestia.json`, `medicard/api_other_tbilisi.json`,
`wine_gov/search_email.html`, `wine_gov/search_marani_page2.html`) are hand-made synthetic pages.
No network I/O: every test stubs `_get` (or `urlopen` for the HTTP-error tests). Run from the repo root:

    uv run python tests/test_business_verticals.py
    uvx pytest -q tests/test_business_verticals.py
"""

import json
import re
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import business_common  # noqa: E402
from business_common import CATEGORIES, ERROR_CODES, RECORD_FIELDS  # noqa: E402
from business_verticals_api import (SOURCES, Doc100Source, FixupSource, GetWineSource, KorterSource,  # noqa: E402
                                    MedicardSource, WineGovSource)

FIX = Path(__file__).resolve().parent / "fixtures" / "business"
MINE = ("doc100", "medicard", "korter", "wine_gov", "getwine", "fixup")
PERSONAL_NO = re.compile(r"(?<![\d+.])\d{11}(?!\d)")
BATUMI_KA = "%E1%83%91%E1%83%90%E1%83%97%E1%83%A3%E1%83%9B%E1%83%98"                               # ბათუმი
MESTIA_KA = "%E1%83%9B%E1%83%94%E1%83%A1%E1%83%A2%E1%83%98%E1%83%90"                               # მესტია
DEDOPLI_KA = ("%E1%83%93%E1%83%94%E1%83%93%E1%83%9D%E1%83%A4%E1%83%9A%E1%83%98%E1%83%A1"
              "%E1%83%AC%E1%83%A7%E1%83%90%E1%83%A0%E1%83%9D")                                  # დედოფლისწყარო
TSKALTUBO_KA = "%E1%83%AC%E1%83%A7%E1%83%90%E1%83%9A%E1%83%A2%E1%83%A3%E1%83%91%E1%83%9D"          # წყალტუბო
# what each host's robots.txt closes (checked 2026-12-16) + what the adapters must never touch
FORBIDDEN = {"100doc.ge": r"/api/|/tourist/|/doctors?/|\?",
             "medicard.ge": r"/admin|/api/(?!book/)|/uploads|/app(/|$)|/business/|/book/me|/book/appointments|"
                            r"/book/[^/]+/book|/i/|/u/|/c/|/crew/|/share|/promo",
             "korter.ge": r"/redirect|/building/geo|/api/|/pyapi/|/node-api/|/fpm-status/|/email/|email-html|"
                          r"construction-photo-id|/amp/",
             "wine.gov.ge": r"/Language/|/admin",
             "getwine.ge": r"/search|/api/|/admin|_rsc=|\?.*&|/og/",
             "fixup.ge": r"/dashboard|/admin|/chat|/api|/reset-password|/update-password|/add-listing|/add-service|"
                         r"/book|/s/|/city/|/service/|/mechanic"}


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


def doc100():
    api = Doc100Source()
    return api, stub(api, [("/ka/batumi/clinic/page/9/", not_found(api)), ("/clinic/no-such-clinic/", not_found(api)),
                           ("/ka/batumi/clinic/", "doc100/city_batumi.html"),
                           ("/ka/kobuleti/clinic/nesi-dent/", "doc100/detail_nesi_dent.html"),
                           ("/ka/gori/clinic/", "doc100/city_empty.html"),
                           ("/ka/zugdidi/clinic/", "doc100/city_empty.html"),
                           ("/ka/rustavi/clinic/", "doc100/city_rustavi.html"),
                           ("/ka/clinic/", "doc100/listing.html"), ("/clinic/", not_found(api))])


def medicard():
    api = MedicardSource()
    return api, stub(api, [("city=%E1%83%92%E1%83%9D%E1%83%A0%E1%83%98", 'RAW:{"businesses":[],"mode":"list"}'),
                           ("city=" + MESTIA_KA, "medicard/api_mestia.json"),
                           ("category=OTHER", "medicard/api_other_tbilisi.json"),
                           ("/api/book/businesses", "medicard/api_dental_batumi.json"),
                           ("/book/dental-effect-219e46", "medicard/detail_dental_effect.html"),
                           ("/book/", not_found(api))])


def korter():
    api = KorterSource()
    return api, stub(api, [("kutaisi?page=9", not_found(api)), ("-kutaisi", "korter/listing_kutaisi.html"),
                           ("/samsheneblo-kompaniebi-", "korter/listing_tbilisi.html"),
                           ("/archi", "korter/detail_archi.html"), ("/king-tamar-tbilisi", "korter/building_page.html"),
                           ("korter.ge/", not_found(api))])


def wine_gov():
    api = WineGovSource()
    return api, stub(api, [("lotNumber=1100", "wine_gov/search_badagoni.html"),
                           ("lotNumber=1157", "wine_gov/search_person.html"),
                           ("lotNumber=1400", "wine_gov/search_email.html"),
                           ("companyName=emailtest", "wine_gov/search_email.html"),
                           ("companyName=%E1%83%91%E1%83%90%E1%83%93%E1%83%90%E1%83%92%E1%83%9D%E1%83%9C%E1%83%98",
                            "wine_gov/search_badagoni.html"),
                           ("companyName=%E1%83%9B%E1%83%90%E1%83%A0%E1%83%90%E1%83%9C%E1%83%98",
                            "wine_gov/search_marani_page2.html"),
                           ("/geo/Companies/SearchCompany", "wine_gov/search_none.html"),
                           ("/geo/WineCompaniesAndWineries", "wine_gov/list_page2.html")])


def getwine():
    api = GetWineSource()
    return api, stub(api, [("region=adjara", "getwine/region_adjara.html"), ("region=guria", "getwine/region_empty.html"),
                           ("/ka/wineries/39-qvevri", "getwine/detail_39_qvevri.html"),
                           ("/ka/wineries/", not_found(api)), ("/ka/wineries", "getwine/wineries.html")])


def fixup():
    api = FixupSource()
    return api, stub(api, [("/category/diagnostika", "fixup/category_diagnostika.html"),
                           ("/category/", "fixup/shell.html"), ("/services", "fixup/services.html")])


FACTORIES = (doc100, medicard, korter, wine_gov, getwine, fixup)


def check_records(items, key):
    for it in items:
        assert set(RECORD_FIELDS) <= set(it) and it["source"] == key and it["name"] and it["source_id"], it
        assert it["source_url"].startswith("https://"), it


# ── contract ────────────────────────────────────────────────────

def test_sources_contract():
    assert [c.KEY for c in SOURCES] == ["doc100", "medicard", "korter", "wine_gov", "getwine", "fixup"]
    assert [c.HOST for c in SOURCES] == ["100doc.ge", "medicard.ge", "korter.ge", "wine.gov.ge", "getwine.ge", "fixup.ge"]
    for cls in SOURCES:
        info = cls().info()
        assert cls.KEY and cls.HOST and cls.LABEL and cls.COVERAGE, cls
        assert cls.TIER == 1 and cls.DEFAULT is True
        assert cls.ACCESS in ("json_api", "html", "html+jsonld")
        assert "2026-12-16" in cls.LIMITS and "robots.txt" in cls.LIMITS, cls       # the check date + the rules
        assert set(cls.GIVES) <= set(RECORD_FIELDS) and set(cls.FILTERS) <= {"category", "city", "query"}
        assert cls.CATS and set(cls.CATS) <= set(CATEGORIES)
        assert info["source"] == cls.KEY and info["pacing_seconds"] >= 1.3 and cls.UA == business_common.UA
        assert cls.HEALTH_QUERY and cls().search(**{**cls.HEALTH_QUERY, "category": "hotel"})["not_applicable"]
    assert "Disallow /redirect" in KorterSource.LIMITS and "Allow: /api/book/" in MedicardSource.LIMITS
    assert "HTTP 404" in WineGovSource.LIMITS and "/ka/search" in GetWineSource.LIMITS
    assert "/add-listing" in FixupSource.LIMITS and "/api/redirect-doctor/" in Doc100Source.LIMITS


def test_unrelated_category_is_not_applicable_without_http():
    for make in FACTORIES:
        api, calls = make()
        for cat in ("hotel", "სასტუმრო", "restaurant", "legal", "ресторан", "no such sector"):
            for kw in ({}, {"city": "batumi"}, {"query": "x"}, {"page": 3}):
                r = api.search(category=cat, **kw)
                assert r == {"items": [], "total": 0, "not_applicable": True, "reason": r["reason"],
                             "source": api.KEY}, (api.KEY, cat, r)
                assert "error" not in r and r["reason"]
        assert calls == [], api.KEY                                                  # 0 HTTP requests
    # a vertical serves its own sector only
    served = {c.KEY: set(c.CATS) for c in SOURCES}
    assert served == {"doc100": {"clinic", "dental"}, "medicard": {"clinic", "dental", "beauty", "fitness"},
                      "korter": {"real_estate", "construction"}, "wine_gov": {"winery"}, "getwine": {"winery"},
                      "fixup": {"auto_service"}}


def test_bad_page_is_bad_input():
    for cls in SOURCES:
        api = cls()
        calls = stub(api, [])
        for bad in (0, -1, "x", None, True):
            r = api.search(page=bad)
            assert r["error_code"] == "bad_input" and r["source"] == cls.KEY, (cls, bad)
        assert calls == []


# ── 100doc.ge ───────────────────────────────────────────────────

def test_doc100_listing():
    api, calls = doc100()
    r = api.search(category="clinic")
    assert calls == ["https://100doc.ge/ka/clinic/"]
    assert r["total"] == 1222 and r["page"] == 1 and r["has_more"] is False and "page 1 only" in r["note"]
    assert r["applied"] == {"category": "clinic", "city": "", "query": ""} and r["not_applied"] == []
    check_records(r["items"], "doc100")
    assert [i["source_id"] for i in r["items"]] == ["kobuleti/nesi-dent", "kutaisi/dental-clinic-spartdental",
                                                    "batumi/da-ni-dent", "telavi/synevo-telavi",
                                                    "tbilisi/a-clinic-tbilisi", "tbilisi/mclinic-georgia"]
    first = r["items"][0]
    assert first["name"] == "NESIDENT" and first["city"] == "ქობულეთი" and first["city_slug"] == "kobuleti"
    assert first["source_url"] == "https://100doc.ge/ka/kobuleti/clinic/nesi-dent/"
    assert first["categories"][:3] == ["clinic", "dental", "სტომატოლოგია"] and first["phones"] == []
    assert "Nino Example" not in json.dumps(r, ensure_ascii=False)                  # reviewers are never returned
    assert api.search()["total"] == 1222                                             # no category = the whole sector


def test_doc100_dental_is_picked_locally():
    api, calls = doc100()
    r = api.search(category="სტომატოლოგია")
    assert [i["name"] for i in r["items"]] == ["NESIDENT", "Dental Clinic SpartDental",
                                               "სტომატოლოგიური კლინიკა DA-NI DENT", "Mclinic_Georgia"]
    assert all("dental" in i["categories"] for i in r["items"])
    assert r["applied"]["category"] == "dental" and r["filtered_locally"] == ["category"]
    assert r["total"] is None and r["raw_rows"] == 6 and "no dental filter" in r["note"]
    lab = next(i for i in api.search(category="clinic")["items"] if i["name"] == "სინევო")
    assert "dental" not in lab["categories"] and lab["categories"] == ["clinic", "ლაბორატორია"]


def test_doc100_city_mapping_and_paging():
    api, calls = doc100()
    for city in ("batumi", "ბათუმი", "Батуми"):
        r = api.search(category="clinic", city=city)
        assert r["applied"]["city"] == "batumi" and r["total"] == 312 and r["has_more"] is True
        assert all(i["city_slug"] == "batumi" for i in r["items"]) and len(r["items"]) == 5
    assert set(calls) == {"https://100doc.ge/ka/batumi/clinic/"}
    assert api.search(city="batumi", page=2)["source_url"] == "https://100doc.ge/ka/batumi/clinic/page/2/"
    past = api.search(city="batumi", page=9)                                         # a page past the end: not an error
    assert past["items"] == [] and past["has_more"] is False and "error" not in past
    n = len(calls)
    r = api.search(page=2)                                                           # nationwide list: page 1 only
    assert r["error_code"] == "bad_input" and "pass a city" in r["error"]
    for kw in ({"city": "atlantis"}, {"query": "nesident"}):
        r = api.search(category="dental", **kw)
        assert r["not_applicable"] is True and "error" not in r, kw
    assert len(calls) == n


def test_doc100_all_live_cities_and_rustavi():
    live = {"akhaltsikhe", "batumi", "borjomi", "chokhatauri", "gori", "gurjaani", "kareli", "khashuri", "kobuleti",
            "kutaisi", "lagodekhi", "lanchkhuti", "marneuli", "poti", "rustavi", "samtredia", "senaki", "tbilisi",
            "telavi", "zestaponi", "zugdidi"}
    assert set(Doc100Source.SITE_CITIES) == live and len(Doc100Source.SITE_CITIES) == 21
    for slug, label in (("chokhatauri", "ჩოხატაური"), ("kareli", "ქარელი"), ("lanchkhuti", "ლანჩხუთი")):
        rec = Doc100Source()._row({"slug": "example", "city": slug, "name": {"ka": "Example"}})
        assert rec["city"] == label and not re.search(r"[A-Za-z]", rec["city"]), slug
    api, calls = doc100()
    r = api.search(category="clinic", city="rustavi")
    assert calls == ["https://100doc.ge/ka/rustavi/clinic/"]
    assert r["applied"]["city"] == "rustavi" and r["total"] == 49 and r["has_more"] is True
    assert len(r["items"]) == 2 and all(i["city"] == "რუსთავი" and i["city_slug"] == "rustavi" for i in r["items"])
    check_records(r["items"], "doc100")
    dental = api.search(category="dental", city="რუსთავი")
    assert calls[-1] == "https://100doc.ge/ka/rustavi/clinic/"
    assert [i["name"] for i in dental["items"]] == ["Example Dental Rustavi"]
    zug = api.search(category="clinic", city="zugdidi")
    assert calls[-1] == "https://100doc.ge/ka/zugdidi/clinic/" and "not_applicable" not in zug


def test_doc100_company():
    api, calls = doc100()
    d = api.company("kobuleti/nesi-dent")
    assert calls == ["https://100doc.ge/ka/kobuleti/clinic/nesi-dent/"]
    assert d["found"] is True and d["name"] == "NESIDENT" and d["source_id"] == "kobuleti/nesi-dent"
    assert d["phones"] == ["+995555000011"] and d["emails"] == ["info1@example.ge"]
    assert d["city"] == "ქობულეთი" and d["address"] == "ქობულეთი, ჭავჭავაძის ქ. 1" and d["region"] == "adjara"
    assert d["website"] == "" and d["socials"] == []                                 # a Google Maps link is no website
    assert d["categories"][:2] == ["clinic", "dental"] and d["contact_person"] is None and d["director"] == ""
    blob = json.dumps(d, ensure_ascii=False)
    for private in ("მაგალითაძე", "Nino Example", "Giorgi Example", "info9@example.ge"):   # doctors, reviewers, the site
        assert private not in blob, private
    miss = api.company("batumi/no-such-clinic")
    assert miss == {"found": False, "source": "doc100", "source_id": "batumi/no-such-clinic",
                    "source_url": "https://100doc.ge/ka/batumi/clinic/no-such-clinic/"}
    n = len(calls)
    for bad in ("", "nesi-dent", "tourist/api", "api/redirect-doctor", "batumi/x/y", "Batumi/Clinic", "a/b?c=1"):
        assert api.company(bad)["error_code"] == "bad_input", bad
    assert len(calls) == n


def test_doc100_empty_and_layout_changed():
    api, _ = doc100()
    r = api.search(category="dental", city="gori")
    assert r["items"] == [] and "error" not in r and r["applied"]["city"] == "gori"   # zero results != error
    for body in ("RAW:<html><body><h1>clinics</h1></body></html>",
                 'RAW:<html><script>self.__next_f.push([1,"18:[\\"$\\",\\"div\\",null,{\\"x\\":1}]"])</script></html>'):
        api = Doc100Source()
        stub(api, [("", body)])
        assert api.search(category="clinic")["error_code"] == "layout_changed"
        assert api.company("batumi/roli-dent")["error_code"] == "layout_changed"
        assert api.health()["ok"] is False


# ── medicard.ge ─────────────────────────────────────────────────

def test_medicard_listing():
    api, calls = medicard()
    r = api.search(category="dental", city="batumi")
    assert calls == [f"https://medicard.ge/api/book/businesses?category=DENTAL&city={BATUMI_KA}&limit=40"]
    assert r["total"] == 6 and r["has_more"] is False and r["page"] == 1 and r["not_applied"] == []
    assert r["applied"] == {"category": "dental", "city": "ბათუმი", "query": ""}
    check_records(r["items"], "medicard")
    first = r["items"][0]
    assert first["name"] == "3D dental" and first["phones"] == ["+995555000020"] and first["city_slug"] == "batumi"
    assert first["categories"] == ["dental", "სტომატოლოგია"] and first["address"] == "შალვა ინასარიძის ქუჩა 16ა"
    assert isinstance(first["lat"], float) and isinstance(first["lon"], float)
    assert first["source_url"] == "https://medicard.ge/book/" + first["source_id"]
    assert [i["phones"] for i in r["items"]].count([]) == 1                           # a place without a phone


def test_medicard_category_and_city_mapping():
    api, calls = medicard()
    for text, site in (("clinic", "CLINIC"), ("კლინიკა", "CLINIC"), ("dentist", "DENTAL"), ("სილამაზის სალონი", "BEAUTY"),
                       ("gym", "FITNESS"), ("optics", "OPTICS"), ("ლაბორატორია", "LAB"), ("Physiotherapy", "PHYSIO")):
        api.search(category=text)
        assert calls[-1] == f"https://medicard.ge/api/book/businesses?category={site}&limit=40", text
    api.search()
    assert calls[-1] == "https://medicard.ge/api/book/businesses?limit=40"
    for city, ka in (("zestaponi", "ზესტაფონი"), ("Тбилиси", "თბილისი"), ("gardabani", "გარდაბანი"),
                     ("წყალტუბო", "წყალტუბო")):
        assert api.search(city=city)["applied"]["city"] == ka, city
    n = len(calls)
    for kw in ({"city": "atlantis"}, {"category": "pharmacy"}, {"category": "winery"}):
        assert api.search(**kw)["not_applicable"] is True, kw
    assert len(calls) == n


def test_medicard_live_category_labels():
    api, calls = medicard()
    live = {
        "DENTAL": ("სტომატოლოგია", "Dental"),
        "BEAUTY": ("სილამაზის სალონი", "Beauty salon"),
        "HAIR": ("თმა და ბარბერი", "Hair and barber"),
        "NAILS": ("ფრჩხილები", "Nails"),
        "AESTHETIC": ("ესთეტიკა და კოსმეტოლოგია", "Aesthetics and cosmetology"),
        "SPA": ("სპა და მასაჟი", "Spa and massage"),
        "CLINIC": ("კლინიკა და ექიმები", "Clinics and doctors"),
        "FITNESS": ("ფიტნესი და იოგა", "Fitness and yoga"),
        "OPTICS": ("ოპტიკა", "Optics"),
        "LAB": ("ლაბორატორია", "Laboratory"),
        "MIND": ("ფსიქოლოგი", "Psychology"),
        "PHYSIO": ("ფიზიოთერაპია", "Physiotherapy"),
        "TATTOO": ("ტატუ და პირსინგი", "Tattoo and piercing"),
        "OTHER": ("სხვა", "Other"),
    }
    canonical = {"DENTAL": "dental", "BEAUTY": "beauty", "CLINIC": "clinic", "FITNESS": "fitness"}
    for site, labels in live.items():
        for label in labels:
            r = api.search(category=label)
            assert calls[-1] == f"https://medicard.ge/api/book/businesses?category={site}&limit=40", label
            assert r["applied"]["category"] == canonical.get(site, site) and "not_applicable" not in r, label
    r = api.search(category="clinics")
    assert calls[-1].endswith("?category=CLINIC&limit=40") and r["applied"]["category"] == "clinic"


def test_medicard_more_towns_and_other_bucket():
    api, calls = medicard()
    r = api.search(city="mestia")
    assert calls[-1] == f"https://medicard.ge/api/book/businesses?city={MESTIA_KA}&limit=40"
    assert r["applied"]["city"] == "მესტია" and r["total"] == 1
    assert [i["name"] for i in r["items"]] == ["Example Optics"] and r["items"][0]["city_slug"] == "mestia"
    for city, ka, q in (("Местиа", "მესტია", MESTIA_KA), ("dedoplistskaro", "დედოფლისწყარო", DEDOPLI_KA),
                        ("Цхалтубо", "წყალტუბო", TSKALTUBO_KA)):
        r = api.search(city=city)
        assert calls[-1].endswith(f"?city={q}&limit=40") and r["applied"]["city"] == ka, city
    r = api.search(category="სხვა")
    assert calls[-1] == "https://medicard.ge/api/book/businesses?category=OTHER&limit=40"
    assert r["applied"]["category"] == "OTHER" and r["total"] == 1
    assert [i["name"] for i in r["items"]] == ["Example Lounge"] and r["items"][0]["categories"] == ["სხვა"]
    api.search(category="Other")
    assert calls[-1] == "https://medicard.ge/api/book/businesses?category=OTHER&limit=40"


def test_medicard_query_paging_and_empty():
    api, calls = medicard()
    r = api.search(category="dental", city="batumi", query="  Golden ")
    assert calls[-1] == f"https://medicard.ge/api/book/businesses?q=Golden&category=DENTAL&city={BATUMI_KA}&limit=200"
    assert [i["name"] for i in r["items"]] == ["Golden Dent"] and r["total"] == 1
    assert r["filtered_locally"] == ["query"] and r["raw_rows"] == 6 and r["applied"]["query"] == "Golden"
    assert [i["name"] for i in api.search(query="აბულაძე")["items"]] == ["Abuladze Dental Center"]   # script-insensitive
    assert api.search(query="zzzz")["items"] == [] and api.search(query="zzzz")["total"] == 0
    api.PAGE_SIZE, api.API_CAP = 2, 8                                               # the API has a limit, no offset
    p1, p2 = api.search(category="dental"), api.search(category="dental", page=2)
    assert calls[-2].endswith("limit=2") and calls[-1].endswith("limit=4")
    assert [i["name"] for i in p1["items"]] == ["3D dental", "Abuladze Dental Center"]
    assert [i["name"] for i in p2["items"]] == ["Apex Dental", "Batumi Dental Clinic"]
    assert p1["has_more"] is True and p1["total"] is None and p2["has_more"] is True
    n = len(calls)
    assert api.search(page=5)["error_code"] == "bad_input" and len(calls) == n       # past the API cap: no request
    empty = api.search(category="dental", city="gori")
    assert empty["items"] == [] and empty["total"] == 0 and "error" not in empty     # zero results != error


def test_medicard_company():
    api, calls = medicard()
    d = api.company("dental-effect-219e46")
    assert calls == ["https://medicard.ge/book/dental-effect-219e46"]
    assert d["found"] is True and d["name"] == "Dental Effect" and d["city_slug"] == "kutaisi"
    assert d["phones"] == ["+995555000026"] and d["emails"] == ["info2@example.ge"]
    assert d["website"] == "https://dental-effect.example.ge"
    assert d["socials"] == ["https://instagram.com/dentaleffect.example", "https://www.facebook.com/dentaleffect.example"]
    assert d["address"].startswith("25 Zviad Gamsakhurdia") and d["description"] == "სტომატოლოგიური კლინიკა ქუთაისში."
    assert "მაგალითაძე" not in json.dumps(d, ensure_ascii=False)                      # staff and reviewers stay out
    assert api.company("no-such-place-abcdef")["found"] is False
    n = len(calls)
    for bad in ("", "me", "map", "places/dental", "appointments/1", "dental-effect-219e46/book", "x y-abcdef"):
        assert api.company(bad)["error_code"] == "bad_input", bad
    assert len(calls) == n


def test_medicard_layout_changed():
    for body in ('RAW:{"places":[]}', "RAW:[]", "RAW:<html>maintenance</html>"):
        api = MedicardSource()
        stub(api, [("", body)])
        assert api.search(category="dental")["error_code"] == "layout_changed", body
        assert api.company("dental-effect-219e46")["error_code"] == "layout_changed"


# ── korter.ge ───────────────────────────────────────────────────

def test_korter_listing():
    api, calls = korter()
    r = api.search(category="construction")
    assert calls == ["https://korter.ge/samsheneblo-kompaniebi-tbilisi"]
    assert r["total"] == 401 and r["has_more"] is True and "Tbilisi was used" in r["note"]
    assert r["applied"] == {"category": "construction", "city": "tbilisi", "query": ""}
    check_records(r["items"], "korter")
    assert [i["source_id"] for i in r["items"]] == ["archi", "next-group", "white-square", "apart-development"]
    first = r["items"][0]
    assert first["name"] == "არქი" and first["city"] == "თბილისი" and first["source_url"] == "https://korter.ge/archi"
    assert first["categories"] == ["real_estate", "construction", "დეველოპერული კომპანია"]
    assert first["description"].startswith("Developer, founded 2006; projects on sale: 15; completed: 26; e.g. King Tamar")
    assert first["phones"] == [] and first["website"] == ""


def test_korter_city_mapping_and_paging():
    api, calls = korter()
    for city, path in (("kutaisi", "kutaisi"), ("ქუთაისი", "kutaisi"), ("Gudauri", "gudaurshi"), ("ურეკი", "ureki"),
                       ("batumi", "batumi")):
        r = api.search(category="real estate", city=city)
        assert calls[-1] == f"https://korter.ge/samsheneblo-kompaniebi-{path}", city
        assert r["note"] == "" and r["applied"]["category"] == "real_estate"
    r = api.search(category="developer", city="kutaisi")
    assert r["total"] == 29 and r["has_more"] is True and [i["city_slug"] for i in r["items"]] == ["kutaisi"] * 3
    api.search(city="kutaisi", page=2)
    assert calls[-1] == "https://korter.ge/samsheneblo-kompaniebi-kutaisi?page=2"
    past = api.search(city="kutaisi", page=9)
    assert past["items"] == [] and past["has_more"] is False and "error" not in past
    n = len(calls)
    for kw in ({"city": "kobuleti"}, {"city": "telavi"}, {"query": "archi"}):
        assert api.search(category="construction", **kw)["not_applicable"] is True, kw
    assert len(calls) == n


def test_korter_company():
    api, calls = korter()
    d = api.company("archi")
    assert calls == ["https://korter.ge/archi"]
    assert d["found"] is True and d["name"] == "არქი" and d["city"] == "თბილისი" and d["source_id"] == "archi"
    assert d["website"] == "https://archi.ge/ge" and d["phones"] == ["+995555000031"]
    assert "founded 2006" in d["description"] and "Archi, Arki" in d["description"]
    assert api.company("king-tamar-tbilisi")["found"] is False                         # a building page, not a developer
    assert api.company("no-such-developer")["found"] is False
    n = len(calls)
    for bad in ("", "redirect", "api", "pyapi", "building/geo", "archi?x=1", "email", "ARCHI", "node-api"):
        assert api.company(bad)["error_code"] == "bad_input", bad
    assert len(calls) == n and not any("/redirect" in u for u in calls)


def test_korter_layout_changed():
    for body in ("RAW:<html><body>developers</body></html>",
                 'RAW:<script>window.INITIAL_STATE = {"developerListingStore":{"developers":null}};</script>'):
        api = KorterSource()
        stub(api, [("", body)])
        assert api.search(category="construction")["error_code"] == "layout_changed", body
    api = KorterSource()
    stub(api, [("", "RAW:<html><body>developer</body></html>")])
    assert api.company("archi")["error_code"] == "layout_changed"


# ── wine.gov.ge ─────────────────────────────────────────────────

def test_wine_gov_listing():
    api, calls = wine_gov()
    r = api.search(category="winery", page=2)
    assert calls == ["https://wine.gov.ge/geo/WineCompaniesAndWineries?page=2&pageSize=40"]
    assert r["page"] == 2 and r["has_more"] is True and r["total"] is None and r["total_pages"] == 93
    assert r["raw_rows"] == 6 and r["excluded_natural_persons"] == 2                  # ი/მ + ფ/პ are left out
    check_records(r["items"], "wine_gov")
    assert [i["id_code"] for i in r["items"]] == ["400000041", "400000042", "400000043", "400000044"]
    first = r["items"][0]
    assert first["name"] == "ვაზი 1" and first["legal_name"] == "შ.პ.ს ვაზი 1" and first["legal_form"] == "შ.პ.ს"
    assert first["entity_kind"] == "legal_entity" and first["categories"][0] == "winery"
    assert first["address"] and first["website"].startswith("http") and first["source_id"].isdigit()
    assert first["source_url"] == "https://wine.gov.ge/geo/WineCompaniesAndWineries#inline_" + first["source_id"]
    assert sum(1 for i in r["items"] if i["website"]) == 2
    assert "მაგალითაძე" not in json.dumps(r, ensure_ascii=False)
    for cat in ("ღვინო", "wine cellar", "მარანი", ""):
        assert "error" not in api.search(category=cat) and calls[-1].endswith("page=1&pageSize=40")


def test_wine_gov_query_city_and_empty():
    api, calls = wine_gov()
    r = api.search(category="winery", query="ბადაგონი", city="telavi")
    assert calls[-1].startswith("https://wine.gov.ge/geo/Companies/SearchCompany?lotNumber=&companyName=%E1%83%91")
    assert calls[-1].endswith("&page=1&pageSize=40")                                 # the site pages its search too
    assert r["total"] == 1 and r["has_more"] is False and r["applied"] == {"category": "winery", "city": "", "query": "ბადაგონი"}
    assert r["not_applied"] == ["city"] and "NOT applied" in r["note"]               # the caller filters by address
    hit = r["items"][0]
    assert hit["name"] == "ბადაგონი" and hit["legal_form"] == "ს/ს" and hit["id_code"] == "400000040"
    assert hit["source_id"] == "1100" and hit["address"] == "ახმეტის რაიონი, სოფელი ზემო ხოდაშენი"
    none = api.search(query="zzzqqqxxx")
    assert none["items"] == [] and none["total"] == 0 and "error" not in none        # "ჩანაწერი ვერ მოიძებნა."
    api.search(query="მარანი", page=3)
    assert calls[-1].endswith("&page=3&pageSize=40")


def test_wine_gov_company():
    api, calls = wine_gov()
    d = api.company("1100")
    assert calls == ["https://wine.gov.ge/geo/Companies/SearchCompany?lotNumber=1100&companyName="]
    assert d["found"] is True and d["id_code"] == "400000040" and d["legal_name"] == "ს/ს ბადაგონი"
    person = api.company("1157")                                                     # a natural person's entry
    assert person["found"] is False and "natural person" in person["note"]
    assert not PERSONAL_NO.search(json.dumps(person, ensure_ascii=False)) and "მაგალითაძე" not in json.dumps(person)
    assert api.company("99999")["found"] is False
    n = len(calls)
    for bad in ("", "abc", "11 00", "1100&x=1", "12345678"):
        assert api.company(bad)["error_code"] == "bad_input", bad
    assert len(calls) == n


def test_wine_gov_layout_changed():
    api = WineGovSource()
    stub(api, [("", "RAW:<html><body><h1>National Wine Agency</h1></body></html>")])
    assert api.search(category="winery")["error_code"] == "layout_changed"
    assert api.search(query="x")["error_code"] == "layout_changed"
    assert api.company("1100")["error_code"] == "layout_changed"


def test_wine_gov_email_link_and_search_pager():
    api, calls = wine_gov()
    r = api.search(category="winery", query="emailtest")
    assert calls[-1].startswith("https://wine.gov.ge/geo/Companies/SearchCompany?")
    by_id = {i["source_id"]: i for i in r["items"]}
    assert by_id["1400"]["emails"] == ["info1@example.ge", "info2@example.ge"]
    assert by_id["1400"]["website"] == ""
    assert by_id["1401"]["website"] == "http://www.example-winery.ge" and by_id["1401"]["emails"] == []
    hit = api.company("1400")
    assert hit["found"] is True and hit["emails"] == ["info1@example.ge", "info2@example.ge"]
    assert hit["website"] == ""
    r = api.search(category="winery", query="მარანი", page=2)
    assert r["page"] == 2 and r["has_more"] is True and r["total_pages"] == 5
    assert [i["source_id"] for i in r["items"]] == ["1500"] and r["items"][0]["id_code"] == "400000053"


# ── getwine.ge ──────────────────────────────────────────────────

def test_getwine_listing():
    api, calls = getwine()
    r = api.search(category="winery")
    assert calls == ["https://getwine.ge/ka/wineries"]
    assert r["total"] == 11 and r["has_more"] is False and r["not_applied"] == []
    check_records(r["items"], "getwine")
    first = r["items"][0]
    assert first["name"] == "39 Qvevri" and first["source_id"] == "39-qvevri" and first["region"] == "ქართლი"
    assert first["categories"] == ["winery", "მამულის მარანი"] and first["source_url"] == "https://getwine.ge/ka/wineries/39-qvevri"
    assert first["description"] == "მამულის მარანი; 10 ღვინო კატალოგში" and first["city"] == ""
    api.PAGE_SIZE = 4                                                               # the list is one page: paged locally
    p3 = api.search(page=3)
    assert len(p3["items"]) == 3 and p3["has_more"] is False and api.search(page=1)["has_more"] is True
    assert api.search(page=9)["items"] == []


def test_getwine_query_and_region():
    api, calls = getwine()
    r = api.search(query="marani")
    assert [i["name"] for i in r["items"]] == ["Marani Bakhtrioni"] and r["total"] == 1
    assert r["filtered_locally"] == ["query"] and r["raw_rows"] == 11 and calls[-1] == "https://getwine.ge/ka/wineries"
    assert [i["name"] for i in api.search(query="შატო მუხრანი")["items"]] == []        # folded, but "château" != "shato"
    assert [i["name"] for i in api.search(query="mukhrani")["items"]] == ["Château Mukhrani"]
    assert api.search(query="zzzz")["total"] == 0
    r = api.search(category="winery", city="batumi")
    assert calls[-1] == "https://getwine.ge/ka/wineries?region=adjara"
    assert r["total"] == 2 and r["not_applied"] == ["city"] and "region 'adjara'" in r["note"]
    assert {i["region"] for i in r["items"]} == {"აჭარა"}
    api.search(city="ozurgeti")
    assert calls[-1] == "https://getwine.ge/ka/wineries?region=guria"
    n = len(calls)
    assert api.search(city="atlantis")["not_applicable"] is True and len(calls) == n
    for u in calls:
        assert u.count("=") <= 1 and "&" not in u and "/search" not in u            # one parameter, never the search


def test_getwine_company_empty_and_layout():
    api, calls = getwine()
    d = api.company("39-qvevri")
    assert d["found"] is True and d["name"] == "39 Qvevri" and d["website"] == "http://www.39qvevri.ge"
    assert d["region"] == "ქართლი" and "მამულის მარანი" in d["description"] and d["phones"] == []
    assert api.company("no-such-winery")["found"] is False
    n = len(calls)
    for bad in ("", "letter", "search", "letter/a", "39-qvevri?_rsc=1", "A B"):
        assert api.company(bad)["error_code"] == "bad_input", bad
    assert len(calls) == n
    empty = api.search(city="ozurgeti")
    assert empty["items"] == [] and empty["total"] == 0 and "error" not in empty      # zero results != error
    api = GetWineSource()
    stub(api, [("", "RAW:<html><body><h1>getwine</h1></body></html>")])
    assert api.search(category="winery")["error_code"] == "layout_changed"
    assert api.company("39-qvevri")["error_code"] == "layout_changed"


# ── fixup.ge ────────────────────────────────────────────────────

def test_fixup_listing():
    api, calls = fixup()
    r = api.search(category="auto_service")
    assert calls == ["https://fixup.ge/services"]
    assert r["total"] == 561 and r["unreachable_rows"] == 556 and r["has_more"] is False
    assert "first 24 cards" in r["note"] and r["applied"]["category"] == "auto_service"
    check_records(r["items"], "fixup")
    assert len(r["items"]) == 5                                                      # the blog card is skipped
    first = r["items"][0]
    assert first["name"] == "Accumulator Accumulator" and first["address"] == "მირიან მეფის ქუჩა 106"
    assert first["categories"] == ["auto_service", "აკუმულატორი"] and first["phones"] == []
    assert first["source_id"].startswith("174-") and first["source_url"] == "https://fixup.ge/service/" + first["source_id"]
    assert r["items"][1]["description"].startswith("სავალი ნაწილი — ")
    for cat in ("ავტოსერვისი", "car repair", "автосервис", ""):
        assert "error" not in api.search(category=cat) and calls[-1] == "https://fixup.ge/services"


def test_fixup_site_category_and_limits():
    api, calls = fixup()
    for cat in ("დიაგნოსტიკა", "diagnostika"):
        r = api.search(category=cat)
        assert calls[-1] == "https://fixup.ge/category/diagnostika" and r["applied"]["category"] == "დიაგნოსტიკა"
        assert [i["name"] for i in r["items"]] == ["Prime Motors", "ავტო მასტერსი", "Leader motors ლიდერ მოტორსი"]
        assert r["total"] == 24 and all(i["categories"] == ["auto_service", "დიაგნოსტიკა"] for i in r["items"])
    n = len(calls)
    for kw in ({"city": "tbilisi"}, {"city": "ბათუმი"}, {"query": "prime"}):
        r = api.search(category="auto_service", **kw)                                # JS-only / no search: skipped
        assert r["not_applicable"] is True and "error" not in r, kw
    p2 = api.search(category="auto_service", page=2)
    assert p2["items"] == [] and p2["has_more"] is False and "error" not in p2
    assert len(calls) == n                                                           # none of them made a request
    assert api.company("174-x")["error_code"] == "bad_input" and len(calls) == n      # no detail lookup on this site


def test_fixup_layout_changed():
    api, _ = fixup()
    assert api.search(category="ვულკანიზაცია")["error_code"] == "layout_changed"       # the JavaScript shell
    api = FixupSource()
    stub(api, [("", 'RAW:<html data-ssg="/services"><body><div id="root"><p>no cards</p></div></body></html>')])
    assert api.search(category="auto_service")["error_code"] == "layout_changed"
    assert api.health()["ok"] is False


# ── robots.txt, HTTP errors ─────────────────────────────────────

def _all_calls(api):
    """Every call of a source that makes a request (one each)."""
    key = api.KEY
    yield lambda: api.search(**api.HEALTH_QUERY)
    if key == "doc100":
        yield lambda: api.search(category="dental")
        yield lambda: api.search(city="batumi", page=2)
        yield lambda: api.company("kobuleti/nesi-dent")
    elif key == "medicard":
        yield lambda: api.search(category="clinic", query="dent")
        yield lambda: api.search(page=3)
        yield lambda: api.company("dental-effect-219e46")
    elif key == "korter":
        yield lambda: api.search(category="construction", city="kutaisi", page=2)
        yield lambda: api.company("archi")
    elif key == "wine_gov":
        yield lambda: api.search(page=2)
        yield lambda: api.search(query="ბადაგონი")
        yield lambda: api.company("1100")
    elif key == "getwine":
        yield lambda: api.search(query="marani")
        yield lambda: api.search(city="telavi")
        yield lambda: api.company("39-qvevri")
    elif key == "fixup":
        yield lambda: api.search(category="დიაგნოსტიკა")


def test_forbidden_paths_are_never_requested():
    seen = []
    for make in FACTORIES:
        api, calls = make()
        for call in _all_calls(api):
            assert "error" not in call(), api.KEY
        for bad in ("redirect", "api/x", "../admin", "book", "search", "tourist/api", "me"):
            api.company(bad)                                                        # hostile ids make no request
        assert calls, api.KEY
        for u in calls:
            assert u.startswith(f"https://{api.HOST}/"), u
            path = u.split(api.HOST, 1)[1]
            assert not re.search(FORBIDDEN[api.HOST], path), (api.KEY, u)
        seen += calls
    assert any("/api/book/businesses" in u for u in seen)                            # the one path robots.txt re-allows
    bad = [u for u in seen if re.search(r"korter\.ge/redirect|/ka/search|fixup\.ge/(api|book|add-listing)", u)]
    assert not bad, bad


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
    assert {u.split("//", 1)[1].split("/", 1)[0] for u in seen} == {c.HOST for c in SOURCES}


# ── personal data ───────────────────────────────────────────────

def test_no_personal_number_in_any_output():
    outs = []
    for make in FACTORIES:
        api, _ = make()
        outs += [call() for call in _all_calls(api)]
    api, _ = wine_gov()
    outs += [api.company("1157"), api.search(category="winery", city="telavi")]
    blob = json.dumps(outs, ensure_ascii=False)
    assert len(outs) == 23 and not PERSONAL_NO.findall(blob)
    assert "000000000" in fx("wine_gov/list_page2.html")                              # the numbers ARE in the source page
    for name in ("გიორგი მაგალითაძე", "ნინო მაგალითაძე", "Nino Example", "Giorgi Example"):
        if name == "გიორგი მაგალითაძე":                                              # only as a mechanic's own listing name
            assert blob.count(name) == sum(1 for o in outs for i in o.get("items", []) if i["name"] == name) > 0
        else:
            assert name not in blob, name
    # a personal number hidden in a name / address never survives record building either
    rec = WineGovSource()._rec("https://wine.gov.ge/geo/WineCompaniesAndWineries", "ი/მ მაგალითი 00000000001",
                               id_code="00000000001", address="ქ. 1, 00000000002")
    assert not PERSONAL_NO.search(json.dumps(rec, ensure_ascii=False)) and rec["id_code"] == ""
    assert rec["id_code_withheld"] is True and "[number withheld]" in rec["name"]


def test_fixtures_are_synthetic():
    """Every phone, e-mail, ID code and personal number in the fixture folders is a synthetic one."""
    email = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
    files = [p for d in MINE for p in sorted((FIX / d).glob("*")) if p.is_file()]
    assert len(files) == 26 and all((FIX / d).is_dir() for d in MINE)
    for p in files:
        text = p.read_text(encoding="utf-8")
        assert p.stat().st_size < 150_000, p.name
        assert "csrf" not in text.lower() and "cookie" not in text.lower() and "token" not in text.lower(), p.name
        for e in email.findall(text):
            assert re.fullmatch(r"info\d+@example\.ge", e), (p.name, e)
        for href in re.findall(r'(?:href="|")(?:tel:|mailto:)([^"]+)"', text):
            assert re.fullmatch(r"\+?(995)?5550000\d\d|info\d+@example\.ge", href), (p.name, href)
        for run in re.findall(r"(?<![\w.%/@-])\+?\d[\d ()-]{7,16}\d(?![\w.%-])", text):       # phone-like runs
            digits = re.sub(r"\D", "", run)
            if re.match(r"20\d\d-\d\d-\d\d\b", run) or len(digits) < 9:
                continue
            assert re.fullmatch(r"(995|0)?5550000\d\d|4000000\d\d|000000000\d\d", digits), (p.name, run)
        for run in re.findall(r"(?<![\w.%-])\d{9}(?![\w.%-])", text):                          # ID codes / phones
            assert re.fullmatch(r"4000000\d\d|5550000\d\d", run), (p.name, run)
        for run in re.findall(r"(?<![\w.%-])\d{11}(?![\w.%-])", text):                         # personal numbers
            assert re.fullmatch(r"000000000\d\d", run), (p.name, run)
        for run in re.findall(r"(?<![\w.%-])\d{12}(?![\w.%-])", text):
            assert re.fullmatch(r"9955550000\d\d", run), (p.name, run)
    # every "phone" / "email" value of the JSON-carrying fixtures is synthetic or empty
    blob = "".join(fx(f"{d}/{p.name}") for d in MINE for p in sorted((FIX / d).glob("*")))
    for val in re.findall(r'"(?:phone|telephone)"\s*:\s*"([^"]*)"', blob) + re.findall(r'"phones"\s*:\s*\["([^"]*)"', blob):
        assert re.fullmatch(r"\+?(995)?5550000\d\d", re.sub(r"[ ()-]", "", val)), val
    # the people the fixtures name are the synthetic ones
    people = (re.findall(r'"author":\{"@type":"Person","name":"([^"]+)"', blob)
              + re.findall(r'"user":\{"name":"([^"]+)"', blob) + re.findall(r'"@type":"Physician","name":"([^"]+)"', blob)
              + re.findall(r'"staff":\[\{"id":"[^"]+","name":"([^"]+)"', blob))
    assert people and set(people) <= {"Nino Example", "გიორგი მაგალითაძე", "ნინო მაგალითაძე"}, set(people)
    for rel in ("wine_gov/list_page2.html", "wine_gov/search_person.html"):            # natural persons of the register
        for form, name in re.findall(r"<h2>\s*(ი/მ|ფ/პ)\s*&nbsp;\s*(.*?)<span>", fx(rel)):
            assert name.strip() == "გიორგი მაგალითაძე", (rel, form, name)
    assert "გიორგი მაგალითაძე" in fx("fixup/services.html") and "IE Giorgi Example" in fx("doc100/detail_nesi_dent.html")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _harness import run
    run(globals())
