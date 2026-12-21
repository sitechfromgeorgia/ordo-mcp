"""Offline tests for business_extra_dirs_api.py: InfoAjaraSource, PhonebookSource, KompasSource
and IbnSource.

Fixtures under tests/fixtures/business/{infoajara,phonebook,kompas,ibn}/ are pages / JSON captured
on 2026-12-16 with the project's own User-Agent, trimmed and sanitized so every phone, e-mail,
ID code, personal number and person name is synthetic. Run from the repo root:

    uv run python tests/test_business_extra_dirs.py
    uvx pytest -q tests/test_business_extra_dirs.py
"""

import json
import re
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import business_common  # noqa: E402
from business_common import CATEGORIES, ERROR_CODES, RECORD_FIELDS  # noqa: E402
from business_extra_dirs_api import (SOURCES, IbnSource, InfoAjaraSource, KompasSource,  # noqa: E402
                                     PhonebookSource)

FIX = Path(__file__).resolve().parent / "fixtures" / "business"
MINE = ("infoajara", "phonebook", "kompas", "ibn")
PERSONAL_NO = re.compile(r"(?<![\d+.])\d{11}(?!\d)")


def fx(rel: str) -> str:
    return (FIX / rel).read_text(encoding="utf-8")


def stub(api, routes):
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
    assert [c.KEY for c in SOURCES] == ["infoajara", "phonebook", "kompas", "ibn"]
    assert len({c.HOST for c in SOURCES}) == len(SOURCES)
    for cls in SOURCES:
        info = cls().info()
        assert cls.KEY and cls.HOST and cls.LABEL and cls.COVERAGE and cls.LIMITS
        assert cls.TIER in (1, 2) and isinstance(cls.DEFAULT, bool)
        assert cls.GIVES and set(cls.GIVES) <= set(RECORD_FIELDS)
        assert cls.FILTERS and set(cls.FILTERS) <= {"category", "city", "query"}
        assert "robots.txt" in cls.LIMITS and "2026-12-16" in cls.LIMITS
        assert set(cls.CATEGORY_MAP) <= set(CATEGORIES)
        assert info["pacing_seconds"] >= 1.3
    assert InfoAjaraSource.REGIONS == ("adjara",)


def test_bad_page_is_bad_input():
    for cls in SOURCES:
        api = cls()
        calls = stub(api, [])
        for bad in (0, -1, "x", None, True):
            r = api.search(category="hotel", city="batumi", page=bad)
            assert r["error_code"] == "bad_input" and r["source"] == cls.KEY
        assert calls == []


# ── infoajara.com ───────────────────────────────────────────────

def infoajara():
    api = InfoAjaraSource()
    calls = stub(api, [
        ("search=none", "infoajara/empty.json"),
        ("/agencies?", "infoajara/agencies.json"),
        ("/hotels?", "infoajara/hotels_batumi.json"),
    ])
    return api, calls


def test_infoajara_hotels_and_agencies():
    api, calls = infoajara()
    r = api.search(category="hotel", city="batumi")
    assert calls == ["https://infoajara.com/api/v1/information-base/hotels?perPage=25&page=1&municipality_id%5B%5D=1"]
    assert r["source"] == "infoajara" and r["total"] == 241 and r["has_more"] is True and len(r["items"]) == 4
    assert r["applied"] == {"category": "hotels", "city": "ბათუმი", "query": ""}
    first = r["items"][0]
    assert first["name"] == "აისი" and first["city_slug"] == "batumi" and first["region"] == "adjara"
    assert first["director"] == "გიორგი მაგალითაძე" and first["website"] == "https://www.hotelaisi.ge"
    assert first["phones"] and first["phones"][0].startswith("+9955550000")
    r2 = api.search(category="travel_agency")
    assert r2["total"] == 88 and r2["items"][0]["name"] == "არგო ტური ბათუმი"


def test_infoajara_region_guard_and_empty():
    api, calls = infoajara()
    assert api.search(category="hotel", city="tbilisi").get("not_applicable") is True
    assert api.search(category="clinic", city="batumi").get("not_applicable") is True
    assert api.search()["error_code"] == "bad_input"
    assert calls == []
    z = api.search(category="hotel", query="none")
    assert z["items"] == [] and z["total"] == 0 and z["has_more"] is False and "error" not in z
    bad = InfoAjaraSource()
    stub(bad, [("", "RAW:<html>broken</html>")])
    assert bad.search(category="hotel")["error_code"] == "layout_changed"


def test_infoajara_query_only_asks_every_endpoint():
    api = InfoAjaraSource()
    calls = stub(api, [
        ("information-base/restaurants", "infoajara/restaurants_query.json"),
        ("information-base/hotels", "infoajara/empty.json"),
        ("information-base/agencies", "infoajara/agencies.json"),
        ("information-base/entertainments", "infoajara/empty.json"),
        ("information-base/transports", "infoajara/empty.json"),
    ])
    r = api.search(query="ქობრონი")
    assert len(calls) == 5 and all("search=" in u for u in calls)
    assert [u.split("/information-base/")[1].split("?")[0] for u in calls] == \
        ["hotels", "restaurants", "agencies", "entertainments", "transports"]
    assert r["applied"]["category"] == "all" and r["applied"]["query"] == "ქობრონი"
    assert "ქობრონი" in [i["name"] for i in r["items"]]
    assert r["total"] == 89 and len(r.get("source_urls") or []) == 5


def test_infoajara_website_validation_and_coordinates():
    api = InfoAjaraSource()
    stub(api, [("information-base/hotels", "infoajara/site_and_coords.json")])
    r = api.search(category="hotel")
    assert len(r["items"]) == 3
    bellevue, togo, scroll = r["items"]
    assert bellevue["website"] == "https://bellevue.example.ge"
    assert bellevue["emails"] == ["info1@example.ge", "reception@example.ge"]
    assert bellevue["lat"] == 41.644464 and bellevue["lon"] == 41.63228
    assert togo["website"] == "" and togo["socials"] == []
    assert scroll["website"] == "" and scroll["socials"] == []


def test_infoajara_russian_municipality():
    api, _ = infoajara()
    assert api._muni("Хуло") == (10, "ხულო", None)
    assert InfoAjaraSource()._muni("Батуми") == (1, "ბათუმი", None)


# ── phonebook.ge ────────────────────────────────────────────────

def phonebook():
    api = PhonebookSource()
    calls = stub(api, [
        ("/city/batumi/sastumroebi-", "phonebook/batumi_hotels.html"),
        ("/category/sastumroebi-", "phonebook/batumi_hotels.html"),
        ("/company/akhali-nateba-400000001", "phonebook/detail.html"),
        ("/company/", not_found(api)),
    ])
    return api, calls


def test_phonebook_listing_and_detail():
    api, calls = phonebook()
    r = api.search(category="hotel", city="batumi")
    assert "/city/batumi/sastumroebi-" in calls[0]
    assert r["total"] == 86 and r["has_more"] is True and len(r["items"]) == 4
    assert r["applied"]["city"] == "ბათუმი" and r["not_applied"] == []
    first = r["items"][0]
    assert first["name"] == "შპს MARINA COLISEUM" and first["id_code"] == "400000001"
    assert first["phones"] == ["+995555000004", "+995555000005"] and first["source_id"] == "marina-coliseum-400000001"
    assert first["website"] == "https://colosseummarina.ge"
    # Tbilisi falls back to national category listing with city in not_applied
    r_tb = api.search(category="hotel", city="tbilisi")
    assert "/category/sastumroebi-" in calls[-1] and "city" in r_tb["not_applied"]
    d = api.company("akhali-nateba-400000001")
    assert d["found"] is True and d["name"] == "ახალი ნათება" and d["id_code"] == "400000001"
    assert d["emails"] == ["info1@example.ge"] and d["website"] == "https://newlight.ge"
    assert api.company("missing-400000099")["found"] is False
    assert api.company("bad/slug")["error_code"] == "bad_input"


def test_phonebook_tbilisi_district_listing_and_batumi_detail():
    api = PhonebookSource()
    calls = stub(api, [
        ("/category/sastumroebi-", "phonebook/tbilisi_district.html"),
        ("/company/sinteturi-sastumro-400000002", "phonebook/detail_batumi.html"),
    ])
    r = api.search(category="hotel", city="tbilisi")
    assert "/category/sastumroebi-" in calls[0] and r["not_applied"] == ["city"]
    item = r["items"][0]
    assert item["city"] == "თბილისი" and item["city_slug"] == "tbilisi"
    assert item["website"] == "https://example.ge" and item["address"] == "პეკინის გამზირი 3"
    d = api.company("sinteturi-sastumro-400000002")
    assert d["found"] is True and d["city"] == "ბათუმი" and d["city_slug"] == "batumi"
    assert d["region"] == "adjara" and d["id_code"] == "400000002"


def test_phonebook_forbidden_and_layout():
    api, calls = phonebook()
    assert api.search(query="bank").get("not_applicable") is True
    assert api.search(category="zzzz_unknown").get("not_applicable") is True
    assert api.search()["error_code"] == "bad_input"
    api.search(category="hotel", city="batumi", query="ignored")
    for u in calls:
        assert not re.search(r"/(search|admin|manage|request|account|checkout|export|payments)\b", u), u
    bad = PhonebookSource()
    stub(bad, [("", "RAW:<html><body>changed</body></html>")])
    assert bad.search(category="hotel")["error_code"] == "layout_changed"
    assert bad.company("x-400000001")["error_code"] == "layout_changed"


# ── kompas.ge ───────────────────────────────────────────────────

def kompas():
    api = KompasSource()
    calls = stub(api, [
        ("/batumi/catalog/hotel", "kompas/batumi_hotels.html"),
        ("/catalog/hotel", "kompas/batumi_hotels.html"),
        ("/company/billionaire-hotel-casino-3061", "kompas/detail.html"),
        ("/company/", not_found(api)),
    ])
    return api, calls


def test_kompas_listing_and_detail():
    api, calls = kompas()
    r = api.search(category="hotel", city="batumi")
    assert calls == ["https://kompas.ge/batumi/catalog/hotel"] and len(r["items"]) == 4
    assert r["items"][0]["name"] == "Billionaire Hotel & Casino"
    assert r["items"][0]["phones"] == ["+995555000005"]
    d = api.company("billionaire-hotel-casino-3061")
    assert d["found"] is True and d["name"] == "Billionaire Hotel & Casino" and d["city_slug"] == "batumi"
    assert d["phones"] == ["+995555000002"] and d["lat"] is not None
    assert api.company("missing-slug")["found"] is False
    assert api.company("bad/slug")["error_code"] == "bad_input"
    assert api.search(category="hotel", city="batumi", page=2).get("not_applicable") is True
    assert api.search(query="hilton").get("not_applicable") is True
    for u in calls:
        assert not re.search(r"/(search|api|admin|trap-data-export)/", u), u


def test_kompas_city_map_covers_live_cities():
    api = KompasSource()
    calls = stub(api, [
        ("/zugdidi/catalog/hotel", "kompas/batumi_hotels.html"),
        ("/kazbegi/catalog/hotel", "kompas/batumi_hotels.html"),
        ("/mestia/catalog/hotel", "kompas/batumi_hotels.html"),
    ])
    for city, slug in (("zugdidi", "zugdidi"), ("stepantsminda", "kazbegi"), ("მესტია", "mestia")):
        r = api.search(category="hotel", city=city)
        assert len(r["items"]) == 4 and f"/{slug}/catalog/hotel" in calls[-1]
    assert {"rustavi", "zugdidi", "mtskheta", "sighnaghi", "mestia", "samtredia", "poti",
            "stepantsminda"} <= set(KompasSource.CITY_MAP)


# ── ibn.ge ──────────────────────────────────────────────────────

def ibn():
    api = IbnSource()
    calls = stub(api, [("/companies/sastumroebi/", "ibn/hotels.html")])
    return api, calls


def test_ibn_listing_and_local_query():
    api, calls = ibn()
    r = api.search(category="hotel")
    assert calls == ["https://ibn.ge/companies/sastumroebi/"] and len(r["items"]) == 5
    assert r["items"][0]["website"] == "https://betsyshotel.com"
    city_res = api.search(category="hotel", city="batumi")
    assert city_res.get("not_applicable") is True and len(calls) == 1
    r2 = api.search(category="hotel", query="radisson")
    assert len(r2["items"]) == 1 and "Radisson" in r2["items"][0]["name"]
    assert api.search(category="hotel", page=2).get("not_applicable") is True
    assert api.search(query="hotel").get("not_applicable") is True
    for u in calls:
        assert not re.search(r"/search/|/\?s=|/wp-json/|/wp-admin/", u), u


# ── HTTP errors, privacy & synthetic fixtures ───────────────────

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
    for mode, code in ((403, "blocked"), (429, "rate_limited"), ("challenge", "captcha_required"), (500, "http_error")):
        state["mode"] = mode
        for cls in SOURCES:
            api = cls(rate_limit=0)
            n = len(seen)
            r = api.search(**api.HEALTH_QUERY)
            assert r.get("error_code") == code and code in ERROR_CODES and len(seen) == n + 1


def test_no_personal_number_and_fixtures_are_synthetic():
    outs = []
    a, _ = infoajara()
    outs += [a.search(category="hotel", city="batumi"), a.search(category="travel_agency")]
    a, _ = phonebook()
    outs += [a.search(category="hotel", city="batumi"), a.company("akhali-nateba-400000001")]
    a, _ = kompas()
    outs += [a.search(category="hotel", city="batumi"), a.company("billionaire-hotel-casino-3061")]
    a, _ = ibn()
    outs += [a.search(category="hotel")]
    assert not PERSONAL_NO.findall(json.dumps(outs, ensure_ascii=False))

    email = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
    files = [p for d in MINE for p in sorted((FIX / d).glob("*")) if p.is_file()]
    assert len(files) == 12
    for p in files:
        text = p.read_text(encoding="utf-8")
        assert p.stat().st_size < 150_000, p.name
        for e in email.findall(text):
            assert e.endswith("@example.ge"), (p.name, e)
        for href in re.findall(r'href="tel:([^"]+)"', text):
            assert re.fullmatch(r"(995)?5550000\d\d", re.sub(r"\D", "", href)), (p.name, href)
        for run in re.findall(r"(?<![\w.%/-])\+?\d[\d ()-]{7,16}\d(?![\w.%-])", text):
            if re.match(r"20\d\d-\d\d-\d\d\b|\d\d-\d\d-20\d\d\b", run):
                continue
            d = re.sub(r"\D", "", run)
            if len(d) in (9, 10, 12) and (run.startswith("+") or " " in run or d[:3] in ("995", "555", "032", "042")):
                assert re.fullmatch(r"(995|0)?5550000\d\d", d), (p.name, run)
        for run in re.findall(r"(?<![\w.%-])\d{11}(?![\w.%-])", text):
            assert re.fullmatch(r"000000000\d\d", run), (p.name, run)


if __name__ == "__main__":
    from _harness import run
    run(globals())
