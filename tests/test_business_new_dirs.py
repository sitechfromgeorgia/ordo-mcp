"""Offline tests for business_new_dirs_api.py: P1020Source (1020.ge) and DentosSource (dentos.ge).

Fixtures under tests/fixtures/business/{1020,dentos}/ reproduce the live page structure captured
on 2026-12-21 with the project's own User-Agent, trimmed and sanitized so every phone, e-mail,
ID code, personal number and person name is synthetic. Run from the repo root:

    uv run --no-project --with pytest python -m pytest -q tests/test_business_new_dirs.py
    uv run python tests/test_business_new_dirs.py
"""

import json
import re
import sys
import urllib.error
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import business_common  # noqa: E402
from business_common import CATEGORIES, ERROR_CODES, RECORD_FIELDS  # noqa: E402
from business_new_dirs_api import CHECKED, SOURCES, DentosSource, P1020Source  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "business"
MINE = ("1020", "dentos")
PERSONAL_NO = re.compile(r"(?<![\d+.])\d{11}(?!\d)")


def fx(rel: str) -> str:
    return (FIX / rel).read_text(encoding="utf-8")


def q(s: str) -> str:
    return urllib.parse.quote(s, safe="")


def stub(api, routes):
    calls = []

    def get(url, headers=None, data=None, json_body=None):
        calls.append(url)
        if data is not None or json_body is not None:
            raise AssertionError(f"unexpected POST to {url}")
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
    assert [c.KEY for c in SOURCES] == ["1020", "dentos"]
    assert [(c.KEY, c.HOST) for c in SOURCES] == [("1020", "1020.ge"), ("dentos", "dentos.ge")]
    assert len({c.HOST for c in SOURCES}) == len(SOURCES)
    for cls in SOURCES:
        info = cls().info()
        assert cls.KEY and cls.HOST and cls.LABEL and cls.COVERAGE and cls.LIMITS
        assert cls.TIER == 1 and cls.DEFAULT is True
        assert cls.GIVES and set(cls.GIVES) <= set(RECORD_FIELDS)
        assert cls.FILTERS and set(cls.FILTERS) <= {"category", "city", "query"}
        assert "robots.txt" in cls.LIMITS and CHECKED in cls.LIMITS
        assert cls.CATEGORY_MAP and set(cls.CATEGORY_MAP) <= set(CATEGORIES)
        assert info["pacing_seconds"] >= 1.3
        assert info["default"] is True and info["tier"] == 1
    assert set(P1020Source.CATEGORY_MAP.values()) <= set(P1020Source.SITE_CATEGORIES)
    assert set(DentosSource.CATEGORY_MAP.values()) == {"stomatologiuri-klinikebi"}


def test_bad_page_is_bad_input():
    for cls, kw in ((P1020Source, {"category": "restaurant"}), (DentosSource, {"category": "dental"})):
        api = cls()
        calls = stub(api, [])
        for bad in (0, -1, "x", None, True):
            r = api.search(page=bad, **kw)
            assert r["error_code"] == "bad_input" and r["source"] == cls.KEY
        assert calls == []


# ── 1020.ge ─────────────────────────────────────────────────────

def test_1020_category_listing_and_pagination():
    api = P1020Source()
    rest = q("რესტორნები")
    calls = stub(api, [
        (f"category/{rest}?page=2", "1020/category_page2.html"),
        (f"category/{rest}", "1020/category_page1.html"),
    ])
    r = api.search(category="restaurant")
    assert calls == [f"https://1020.ge/category/{rest}"]
    assert r["source"] == "1020" and r["total"] is None and r["page"] == 1
    assert len(r["items"]) == 24 and r["has_more"] is True and r["not_applied"] == []
    assert r["applied"] == {"category": "რესტორნები", "city": "", "query": ""}
    first = r["items"][0]
    assert first["name"] == "რესტორანი მაგალითი 01"
    assert first["categories"] == ["რესტორნები"]
    assert first["city"] == "თბილისი" and first["city_slug"] == "tbilisi"
    assert first["address"] == "თბილისი, მაგალითის ქ. 01"
    assert first["phones"] == []          # listing cards only carry a lazy phone button
    assert first["source_id"] == "p001/რესტორანი-მაგალითი-01"
    assert first["source_url"] == f"https://1020.ge/business/p001/{q('რესტორანი-მაგალითი-01')}"
    second = r["items"][1]
    assert second["city_slug"] == "batumi"
    assert set(second["categories"]) == {"რესტორნები", "სილამაზის სალონები"}
    assert "company(source_id)" in r["note"]

    r2 = api.search(category="რესტორნები", page=2)
    assert calls[-1] == f"https://1020.ge/category/{rest}?page=2"
    assert r2["page"] == 2 and r2["has_more"] is False and len(r2["items"]) == 2
    assert r2["items"][0]["source_id"] == "p025/რესტორანი-მაგალითი-25"
    assert r2["items"][1]["city_slug"] == "rustavi"


def test_1020_category_text_slug_and_city_not_applied():
    api = P1020Source()
    calls = stub(api, [
        (q("სამშენებლო-კომპანიები"), "1020/category_page1.html"),
        (q("სილამაზის-სალონები"), "1020/category_page1.html"),
        (q("სასტუმროები"), "1020/category_page1.html"),
        (q("რესტორნები"), "1020/category_page1.html"),
    ])
    r = api.search(category="სამშენებლო კომპანიები")       # Georgian label with a space -> site slug
    assert calls[-1] == f"https://1020.ge/category/{q('სამშენებლო-კომპანიები')}" and r["items"]
    r = api.search(category="სილამაზის-სალონები")          # a site slug accepted verbatim
    assert calls[-1] == f"https://1020.ge/category/{q('სილამაზის-სალონები')}" and r["items"]
    r = api.search(category="hotel")                        # canonical -> mapped site slug
    assert calls[-1] == f"https://1020.ge/category/{q('სასტუმროები')}" and r["items"]
    assert r["applied"]["category"] == "სასტუმროები"

    n = len(calls)
    r = api.search(category="restaurant", city="batumi")
    assert len(calls) == n + 1 and f"category/{q('რესტორნები')}" in calls[-1]
    assert "city=" not in calls[-1]
    assert r["applied"] == {"category": "რესტორნები", "city": "", "query": ""}
    assert r["not_applied"] == ["city"]
    assert all(it["address"] and it["city"] for it in r["items"])
    assert "locally" in r["note"]

    n = len(calls)
    for bad in ("dental", "zzz_unknown", "სტომატოლოგია"):
        rr = api.search(category=bad)
        assert rr.get("not_applicable") is True and rr["source"] == "1020"
    assert len(calls) == n


def test_1020_query_ajax_and_privacy():
    api = P1020Source()
    calls = stub(api, [("get-businesses.php", "1020/ajax_search.json")])
    r = api.search(query="მაგალითი")
    expected = "https://1020.ge/ajax/get-businesses.php?" + urllib.parse.urlencode([("name", "მაგალითი")])
    assert calls == [expected]
    assert r["source"] == "1020" and r["total"] == 4 and r["page"] == 1 and r["has_more"] is False
    assert r["applied"] == {"category": "", "city": "", "query": "მაგალითი"} and r["not_applied"] == []
    items = r["items"]
    assert len(items) == 4

    a = items[0]
    assert a["name"] == "მაგალითი კომპანია" and a["legal_name"] == "შპს მაგალითი კომპანია"
    assert a["id_code"] == "400000001" and "id_code_withheld" not in a
    assert a["phones"] == ["+995555000001", "+995555000002"]
    assert a["emails"] == ["info1@example.ge"] and a["website"] == "http://example.ge"
    assert a["categories"] == ["ბოულინგი", "რესტორნები", "სასტუმროები"]
    assert a["city"] == "თბილისი" and a["city_slug"] == "tbilisi"
    assert a["address"] == "თბილისი. მაგალითის ქ. 55" and a["description"] == "მაგალითი აღწერა"
    assert a["source_id"] == "q001/მაგალითი-კომპანია"
    assert a["source_url"] == f"https://1020.ge/business/q001/{q('მაგალითი-კომპანია')}"
    assert a["lat"] is None and a["lon"] is None

    b = items[1]                             # sole proprietor: 11-digit personal number withheld
    assert b["id_code"] == "" and b["id_code_withheld"] is True
    assert b["entity_kind"] == "individual_entrepreneur"
    assert b["legal_name"] == "ი/მ მაგალითი მეწარმე"
    assert b["website"] == "" and b["emails"] == []
    assert b["city"] == "ურეკი" and b["city_slug"] == ""
    assert b["phones"] == ["+995555000003"]

    c = items[2]                             # same 9-digit code on another listing id: kept, distinct source_id
    assert c["id_code"] == a["id_code"] and c["source_id"] == "q003/მაგალითი-კომპანია"
    assert c["source_id"] != a["source_id"]
    assert set(c["categories"]) == {"რესტორნები", "სილამაზის სალონები"}

    d = items[3]
    assert d["lat"] == 41.633 and d["lon"] == 41.606 and d["city_slug"] == "batumi"


def test_1020_query_city_and_filter_combinations():
    api = P1020Source()
    calls = stub(api, [
        ("location=", "1020/ajax_batumi.json"),
        ("get-businesses.php", "1020/ajax_search.json"),
        ("category/", "1020/category_page1.html"),
    ])
    expected = "https://1020.ge/ajax/get-businesses.php?" + urllib.parse.urlencode(
        [("name", "მაგალითი"), ("location", "ბათუმი")])
    r = api.search(query="მაგალითი", city="batumi")
    assert calls == [expected]
    assert r["applied"] == {"category": "", "city": "ბათუმი", "query": "მაგალითი"}
    assert len(r["items"]) == 2
    assert r["items"][0]["city_slug"] == "batumi" and r["items"][0]["lat"] is None
    assert r["items"][1]["city"] == "ბათუმი" and r["items"][1]["city_slug"] == "batumi"

    r = api.search(query="მაგალითი", city="ბათუმი")       # Georgian city input -> same location value
    assert calls[-1] == expected
    assert r["applied"]["city"] == "ბათუმი"

    r = api.search(query="მაგალითი", category="restaurant")
    assert calls[-1] == "https://1020.ge/ajax/get-businesses.php?" + urllib.parse.urlencode([("name", "მაგალითი")])
    assert r["applied"] == {"category": "", "city": "", "query": "მაგალითი"}
    assert r["not_applied"] == ["category"] and "locally" in r["note"]

    n = len(calls)
    assert api.search(query="მაგალითი", category="dental").get("not_applicable") is True
    assert api.search(query="მაგალითი", page=2).get("not_applicable") is True
    assert api.search(city="batumi").get("not_applicable") is True
    assert api.search()["error_code"] == "bad_input"
    assert len(calls) == n

    r = api.search(query="მაგალითი", city="batumi", category="restaurant")
    assert calls[-1] == expected and r["applied"]["city"] == "ბათუმი" and r["not_applied"] == ["category"]


def test_1020_query_empty_and_errors():
    api = P1020Source()
    stub(api, [("get-businesses.php", "1020/empty.json")])
    r = api.search(query="არარსებული")
    assert r["items"] == [] and r["total"] == 0 and r["has_more"] is False and "error" not in r
    assert r["applied"]["query"] == "არარსებული"

    bad = P1020Source()
    stub(bad, [("get-businesses.php", "RAW:<html>not json</html>")])
    assert bad.search(query="x")["error_code"] == "layout_changed"

    bad2 = P1020Source()
    stub(bad2, [("get-businesses.php", 'RAW:{"error":"x"}')])
    assert bad2.search(query="x")["error_code"] == "layout_changed"

    bad3 = P1020Source()
    stub(bad3, [("category/", "RAW:<html><body>changed</body></html>")])
    assert bad3.search(category="restaurant")["error_code"] == "layout_changed"


def test_1020_detail():
    api = P1020Source()
    sid = "q001/მაგალითი-კომპანია"
    url = f"https://1020.ge/business/q001/{q('მაგალითი-კომპანია')}"
    calls = stub(api, [
        ("business/q001/", "1020/detail.html"),
        ("business/q002/", "1020/detail_sole_prop.html"),
        ("business/missing/", not_found(api)),
        ("business/broken/", "RAW:<html><body>changed</body></html>"),
    ])
    d = api.company(sid)
    assert calls == [url]
    assert d["found"] is True and d["source"] == "1020" and d["source_id"] == sid
    assert d["source_url"] == url
    assert d["name"] == "მაგალითი კომპანია" and d["legal_name"] == "შპს მაგალითი კომპანია"
    assert d["id_code"] == "400000001" and "id_code_withheld" not in d
    assert d["phones"] == ["+995555000001", "+995555000002"]
    assert d["emails"] == ["info1@example.ge"]
    assert d["website"] == "http://example.ge"
    assert d["city"] == "თბილისი" and d["city_slug"] == "tbilisi"
    assert d["address"] == "თბილისი. მაგალითის ქ. 55"
    assert d["categories"] == ["ბოულინგი", "რესტორნები", "სასტუმროები"]

    d_url = api.company(url)                 # a full detail URL is accepted as source_id
    assert d_url["found"] is True and d_url["source_id"] == sid
    assert calls[-1] == url

    d2 = api.company("q002/მაგალითი-სასტუმრო")   # 11-digit personal number -> withheld
    assert d2["found"] is True and d2["id_code"] == "" and d2["id_code_withheld"] is True
    assert d2["entity_kind"] == "individual_entrepreneur"
    assert d2["legal_name"] == "ი/მ მაგალითი მეწარმე"
    assert d2["city"] == "ურეკი" and d2["city_slug"] == "" and d2["phones"] == ["+995555000003"]

    nf = api.company("missing/არარსებული")
    assert nf["found"] is False and nf["source"] == "1020" and nf["source_id"] == "missing/არარსებული"
    assert nf["source_url"] == f"https://1020.ge/business/missing/{q('არარსებული')}"
    assert api.company("broken/დაზიანებული")["error_code"] == "layout_changed"

    n = len(calls)
    for bad in ("", "short", "q001", "a/b/c", "q001/has space", "../x/y", "q001/..", "q001/" + "x" * 200):
        r = api.company(bad)
        assert r["error_code"] == "bad_input" and r["source"] == "1020"
    assert len(calls) == n


# ── dentos.ge ───────────────────────────────────────────────────

def test_dentos_listing_and_pagination():
    api = DentosSource()
    calls = stub(api, [
        ("exampleclinic.dentos.ge", "dentos/detail_clinic.html"),
        ("stomatologiuri-klinikebi?page=2", "dentos/listing_page2.html"),
        ("stomatologiuri-klinikebi", "dentos/listing_page1.html"),
    ])
    r = api.search(category="dental")
    assert calls == ["https://dentos.ge/stomatologiuri-klinikebi"]
    assert r["source"] == "dentos" and r["total"] == 230 and r["page"] == 1 and r["has_more"] is True
    assert r["applied"] == {"category": "dental", "city": "", "query": ""} and r["not_applied"] == []
    assert len(r["items"]) == 3
    a = r["items"][0]
    assert a["name"] == "მაგალითი სტომატოლოგია" and a["categories"] == ["dental"]
    assert a["city"] == "თბილისი" and a["city_slug"] == "tbilisi"
    assert a["address"] == "თბილისი, მაგალითის ქ. 22"
    assert a["phones"] == ["+995555000010"]
    assert a["website"] == "" and a["emails"] == []
    assert a["source_id"] == "exampleclinic" and a["source_url"] == "https://exampleclinic.dentos.ge/"
    assert a["lat"] == 41.709697 and a["lon"] == 44.783189
    b = r["items"][1]
    assert b["source_id"] == "batumiclinic" and b["city"] == "ბათუმი" and b["city_slug"] == "batumi"
    assert b["phones"] == ["+995555000011"] and b["lat"] is None and b["lon"] is None
    c = r["items"][2]
    assert c["source_id"] == "thirdclinic" and c["city_slug"] == "kutaisi"
    assert c["phones"] == ["+995555000012"]
    assert "subdomain" in r["note"].lower() and "website" in r["note"].lower()

    r2 = api.search(category="dental", page=2)
    assert calls[-1] == "https://dentos.ge/stomatologiuri-klinikebi?page=2"
    assert r2["page"] == 2 and r2["total"] == 230 and r2["has_more"] is True
    assert [i["source_id"] for i in r2["items"]] == ["page2clinic", "lastclinic"]

    r3 = api.search()                        # no category -> all dental clinics
    assert calls[-1] == "https://dentos.ge/stomatologiuri-klinikebi"
    assert r3["applied"]["category"] == "" and len(r3["items"]) == 3


def test_dentos_category_validation():
    api = DentosSource()
    calls = stub(api, [("stomatologiuri-klinikebi", "dentos/listing_page1.html")])
    for bad in ("hotel", "restaurant", "სასტუმრო", "beauty", "ფიტნესი"):
        r = api.search(category=bad)
        assert r.get("not_applicable") is True and r["source"] == "dentos" and r["items"] == []
    assert calls == []
    for ok_cat in ("dental", "clinic", "dentist", "სტომატოლოგიური კლინიკა", "სტომატოლოგია",
                   "კლინიკა", "stomatologiuri-klinikebi"):
        r = api.search(category=ok_cat)
        assert r["items"] and r["applied"]["category"] == "dental" and "error" not in r
    assert len(calls) == 7


def test_dentos_city_and_query_search():
    api = DentosSource()
    bat = q("ბათუმი")
    mat = q("მაგალითი")
    calls = stub(api, [
        (f"stomatologiuri-klinikebi/{bat}/?page=2", "dentos/search_batumi.html"),
        (f"stomatologiuri-klinikebi/{bat}/", "dentos/search_batumi.html"),
        (f"stomatologiuri-klinikebi/{mat}/", "dentos/search_batumi.html"),
        (f"stomatologiuri-klinikebi/{q('არარსებული')}/", "dentos/search_empty.html"),
        ("stomatologiuri-klinikebi", "dentos/listing_page1.html"),
    ])
    r = api.search(category="dental", city="batumi")
    assert calls[-1] == f"https://dentos.ge/stomatologiuri-klinikebi/{bat}/"
    assert r["applied"] == {"category": "dental", "city": "ბათუმი", "query": ""}
    assert r["not_applied"] == [] and r["total"] == 6 and r["has_more"] is False and r["page"] == 1
    assert [i["source_id"] for i in r["items"]] == ["batumiclinic", "batumisecond"]
    assert all(i["city_slug"] == "batumi" and i["address"] for i in r["items"])
    assert "address" in r["note"].lower()

    r = api.search(city="ბათუმი")           # Georgian city name -> same path search
    assert calls[-1] == f"https://dentos.ge/stomatologiuri-klinikebi/{bat}/"
    assert r["applied"] == {"category": "", "city": "ბათუმი", "query": ""}

    r = api.search(query="მაგალითი")
    assert calls[-1] == f"https://dentos.ge/stomatologiuri-klinikebi/{mat}/"
    assert r["applied"] == {"category": "", "city": "", "query": "მაგალითი"}
    assert r["total"] == 6 and r["items"]

    r = api.search(query="მაგალითი", city="batumi")
    assert calls[-1] == f"https://dentos.ge/stomatologiuri-klinikebi/{mat}/"
    assert r["applied"] == {"category": "", "city": "", "query": "მაგალითი"}
    assert r["not_applied"] == ["city"] and "locally" in r["note"]
    assert all(i["address"] and i["city_slug"] for i in r["items"])

    r = api.search(city="batumi", page=2)
    assert calls[-1] == f"https://dentos.ge/stomatologiuri-klinikebi/{bat}/?page=2"
    assert r["page"] == 2

    r = api.search(query="არარსებული")
    assert r["items"] == [] and r["total"] == 0 and r["has_more"] is False and "error" not in r

    n = len(calls)
    r = api.search(city="Atlantis")          # unknown non-Georgian city -> not_applicable, no request
    assert r.get("not_applicable") is True and r["source"] == "dentos" and len(calls) == n


def test_dentos_detail():
    api = DentosSource()
    url = "https://exampleclinic.dentos.ge/"
    calls = stub(api, [
        ("exampleclinic.dentos.ge", "dentos/detail_clinic.html"),
        ("missingclinic.dentos.ge", not_found(api)),
        ("broken.dentos.ge", "RAW:<html><body>changed</body></html>"),
    ])
    d = api.company("exampleclinic")
    assert calls == [url]
    assert d["found"] is True and d["source"] == "dentos"
    assert d["name"] == "მაგალითი სტომატოლოგია" and d["categories"] == ["dental"]
    assert d["phones"] == ["+995555000020", "+995555000021"]      # footer hotline excluded
    assert d["emails"] == ["clinic@example.ge"]                   # cfemail decoded; footer e-mail excluded
    assert d["socials"] == ["https://www.facebook.com/example.clinic",
                            "https://www.instagram.com/example.clinic/?fbclid=synthetic"]
    assert all("dentos" not in s for s in d["socials"])
    assert d["website"] == "" and d["source_id"] == "exampleclinic" and d["source_url"] == url
    assert d["city"] == "თბილისი" and d["city_slug"] == "tbilisi"
    assert d["address"] == "თბილისი, მაგალითის ქ. 22"
    assert d["lat"] == 41.709697 and d["lon"] == 44.783189
    assert "მაგალითი კლინიკის აღწერა" in d["description"]
    assert "ორთოპედია" in d["description"] and "ორთოდონტია" in d["description"]
    assert "platform@example.ge" not in d["emails"]

    assert api.company(url)["source_id"] == "exampleclinic"
    assert api.company("exampleclinic.dentos.ge")["source_id"] == "exampleclinic"
    assert api.company("EXAMPLEclinic.dentos.ge")["source_id"] == "exampleclinic"

    nf = api.company("missingclinic")
    assert nf["found"] is False and nf["source"] == "dentos" and nf["source_id"] == "missingclinic"
    assert nf["source_url"] == "https://missingclinic.dentos.ge/"
    assert api.company("broken")["error_code"] == "layout_changed"

    n = len(calls)
    for bad in ("", "business", "www", "evil.ge", "a/b", "exampleclinic.dentos.ge.evil",
                "https://evil.example/", "UPPER CASE", "x" * 70):
        r = api.company(bad)
        assert r["error_code"] == "bad_input" and r["source"] == "dentos"
    assert len(calls) == n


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
    for mode, code in ((403, "blocked"), (429, "rate_limited"), ("challenge", "captcha_required"),
                       (500, "http_error")):
        state["mode"] = mode
        for cls in SOURCES:
            api = cls(rate_limit=0)
            n = len(seen)
            r = api.search(**api.HEALTH_QUERY)
            assert r.get("error_code") == code and code in ERROR_CODES and len(seen) == n + 1


def test_no_personal_number_and_fixtures_are_synthetic():
    outs = []
    a = P1020Source()
    stub(a, [("get-businesses.php", "1020/ajax_search.json")])
    outs.append(a.search(query="მაგალითი"))
    a = P1020Source()
    stub(a, [("business/q001/", "1020/detail.html")])
    outs.append(a.company("q001/მაგალითი-კომპანია"))
    a = P1020Source()
    stub(a, [("business/q002/", "1020/detail_sole_prop.html")])
    outs.append(a.company("q002/მაგალითი-სასტუმრო"))
    d = DentosSource()
    stub(d, [("stomatologiuri-klinikebi", "dentos/listing_page1.html")])
    outs.append(d.search(category="dental"))
    d = DentosSource()
    stub(d, [("exampleclinic.dentos.ge", "dentos/detail_clinic.html")])
    outs.append(d.company("exampleclinic"))
    text = json.dumps(outs, ensure_ascii=False)
    assert not PERSONAL_NO.findall(text)
    assert "00000000011" not in text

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
            dnum = re.sub(r"\D", "", run)
            if len(dnum) in (9, 10, 12) and (run.startswith("+") or " " in run or dnum[:3] in ("995", "555", "032", "042")):
                assert re.fullmatch(r"(995|0)?5550000\d\d", dnum), (p.name, run)
        for run in re.findall(r"(?<![\w.%-])\d{11}(?![\w.%-])", text):
            assert re.fullmatch(r"000000000\d\d", run), (p.name, run)


if __name__ == "__main__":
    from _harness import run
    run(globals())
