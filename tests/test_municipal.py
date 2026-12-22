"""Offline regression tests for municipal_api.py (decisions.tbilisi.gov.ge, MS DECISIONS).

Responses are verbatim captures under tests/fixtures/municipal/ (2026-12-03); the transport is
stubbed — no network I/O. Run from the repo root:

    uv run python tests/test_municipal.py
    uvx pytest -q tests/test_municipal.py
"""

import io
import json
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import municipal_api  # noqa: E402
from municipal_api import TbilisiComplaintDecisionsAPI, _georgia_date  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "municipal"
PN = "01001012345"          # synthetic 11-digit code, never sent anywhere


def fx(name: str) -> bytes:
    return (FIX / name).read_bytes()


class _Resp:
    def __init__(self, body: bytes):
        self._b = body

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _stub(monkeypatch, answers):
    """answers: list of bytes (200 body) or (status, bytes) for an HTTPError. Records requests."""
    seen = []
    queue = list(answers)

    def fake_urlopen(req, timeout=40):
        seen.append({"url": req.full_url, "method": req.get_method(),
                     "body": json.loads(req.data.decode("utf-8")) if req.data else None,
                     "headers": dict(req.header_items())})
        a = queue.pop(0)
        if isinstance(a, tuple):
            raise urllib.error.HTTPError(req.full_url, a[0], "err", {}, io.BytesIO(a[1]))
        return _Resp(a)

    monkeypatch.setattr(municipal_api.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(municipal_api.time, "sleep", lambda s: None)
    return seen


def _api():
    return TbilisiComplaintDecisionsAPI(rate_limit=0)


# ── list ────────────────────────────────────────────────────────

def test_search_parses_the_published_list(monkeypatch):
    seen = _stub(monkeypatch, [fx("decisions_all_p0.json")])
    res = _api().search(limit=10)
    assert "error" not in res, res
    assert res["total"] == 2762 and res["total_pages"] == 277 and res["has_more"] and not res["complete"]
    assert len(res["items"]) == 10
    it = res["items"][0]
    assert it["case_no"] == "19/01261751764-16" and it["type"] == "ADMINISTRATIVE"
    assert it["type_label"] == "ადმინისტრაციული სამართალდარღვევა"
    assert it["result"] == "REJECTED" and it["result_label"] == "დაკმაყოფილებაზე უარის თქმის თაობაზე"
    assert it["order_no"] == "2-810" and it["number"] == "2-810"
    # 2026-09-17T20:00Z = 2026-09-18 00:00 in Georgia; createDate 2026-12-02T14:00Z = 18:00 Georgia
    assert it["order_date"] == "2026-09-18" and it["published_on"] == "2026-12-02"
    assert it["deemed_served_on"] == "2027-01-01"            # 30 days, per the site's rule
    assert it["document_public"] is False and it["authority_level"] == 1
    assert it["url"] == "https://decisions.tbilisi.gov.ge/"
    assert "warning" in res and "deemed_service_caveat" in res
    # request: the page's own body, 0-based page, newest first
    req = seen[0]
    assert req["url"] == "https://api.municipal.gov.ge/ad/public/all" and req["method"] == "POST"
    assert req["body"] == {"data": {}, "paging": {"page": 0, "size": 10},
                           "sort": [{"property": "createDate", "direction": "desc"}]}
    assert req["headers"].get("Origin") == "https://decisions.tbilisi.gov.ge"


def test_search_type_filter_and_sort_are_sent(monkeypatch):
    seen = _stub(monkeypatch, [fx("decisions_construction_p0.json")])
    res = _api().search(types=["Construction", "construction"], page=2, limit=5, sort="order_date", order="asc")
    assert "error" not in res, res
    assert seen[0]["body"] == {"data": {"typeList": ["CONSTRUCTION"]}, "paging": {"page": 1, "size": 5},
                               "sort": [{"property": "orderDate", "direction": "asc"}]}
    assert res["types"] == ["construction"]
    assert all(i["type"] == "CONSTRUCTION" for i in res["items"])
    first = res["items"][0]
    assert first["published_on"] == "2026-11-04" and first["deemed_served_on"] == "2026-11-11"   # 7 days


def test_search_types_accepts_a_comma_string(monkeypatch):
    seen = _stub(monkeypatch, [fx("decisions_construction_p0.json")])
    _api().search(types="other, administrative", limit=5)
    assert seen[0]["body"]["data"] == {"typeList": ["OTHER", "ADMINISTRATIVE"]}


def test_search_past_the_end_is_empty_not_an_error(monkeypatch):
    _stub(monkeypatch, [fx("decisions_past_end.json")])
    res = _api().search(page=846, limit=10)
    assert "error" not in res and res["items"] == [] and res["has_more"] is False
    assert "past the end" in res["note"]


def test_rules_quote_the_site_and_cite_the_norms(monkeypatch):
    _stub(monkeypatch, [fx("decisions_all_p0.json")])
    rules = _api().search()["deemed_service_rules"]
    assert set(rules) == {"CONSTRUCTION", "OTHER", "ADMINISTRATIVE"}
    assert rules["CONSTRUCTION"]["days"] == 7 and "მე-7 დღეს" in rules["CONSTRUCTION"]["site_rule_quote"]
    assert rules["CONSTRUCTION"]["norm"]["matsne_doc_id"] == 4276845
    assert rules["OTHER"]["days"] == 30 and "30-ე დღეს" in rules["OTHER"]["site_rule_quote"]
    assert rules["OTHER"]["norm"]["article"] == "268^2"
    assert "PROBABLE" in rules["ADMINISTRATIVE"]["norm"]["norm_match"]
    assert all(r["source_url"] == "https://decisions.tbilisi.gov.ge/" for r in rules.values())


def test_search_input_validation_makes_no_request(monkeypatch):
    seen = _stub(monkeypatch, [])
    api = _api()
    for kw in ({"types": ["parking"]}, {"page": 0}, {"limit": 0}, {"limit": 51}, {"limit": "5"},
               {"sort": "id"}, {"order": "down"}):
        res = api.search(**kw)
        assert res.get("error_code") == "bad_input", (kw, res)
    assert seen == []


def test_api_400_and_500_are_errors_not_empty_results(monkeypatch):
    seen = _stub(monkeypatch, [(400, fx("error_bad_type_400.json")), (500, fx("error_internal_500.json"))])
    api = _api()
    r1 = api.search()
    assert r1["error_code"] == "bad_input" and "WRONG_OBJECT_TYPE" in r1["error"] and "items" not in r1
    r2 = api.search()
    assert r2["error_code"] == "http_error" and "BL_LAYER_INTERNAL_SERVER_ERROR" in r2["error"]
    assert len(seen) == 2                                 # neither retried


def test_errors_inside_a_200_and_layout_changes(monkeypatch):
    _stub(monkeypatch, [fx("error_internal_500.json"), b"<html>maintenance</html>", b'{"result":{"data":null}}'])
    api = _api()
    assert api.search()["error_code"] == "api_error"
    assert api.search()["error_code"] == "layout_changed"
    assert api.search()["error_code"] == "layout_changed"


def test_network_error_retried_once(monkeypatch):
    calls = []

    def boom(req, timeout=40):
        calls.append(1)
        raise OSError("connection reset")

    monkeypatch.setattr(municipal_api.urllib.request, "urlopen", boom)
    monkeypatch.setattr(municipal_api.time, "sleep", lambda s: None)
    res = _api().search()
    assert res["error_code"] == "network_error" and len(calls) == 2


# ── lookup ──────────────────────────────────────────────────────

def test_lookup_not_found_masks_the_code(monkeypatch):
    seen = _stub(monkeypatch, [fx("decisions_search_empty.json")])
    res = _api().lookup("19/01261751764-16", PN)
    assert "error" not in res and res["found"] is False and res["items"] == []
    assert res["match"] == "id_confirmed" and res["code_masked"] == "*******2345"
    assert res["code_kind"] == "personal_number"
    assert PN not in json.dumps(res, ensure_ascii=False)
    assert "Personal" in res["warning"]["en"] or "personal" in res["warning"]["en"]
    assert seen[0]["method"] == "GET"
    assert seen[0]["url"] == ("https://api.municipal.gov.ge/ad/public/search?code=" + PN +
                              "&caseNo=19%2F01261751764-16")


def test_lookup_hit_list_or_single_object_parsed_defensively(monkeypatch):
    row = json.loads(fx("decisions_all_p0.json"))["result"]["data"]["content"][0]
    hit_list = json.dumps({"result": {"data": [dict(row, ownerCode=PN)]}}).encode()
    hit_obj = json.dumps({"result": {"data": row}}).encode()
    _stub(monkeypatch, [hit_list, hit_obj])
    api = _api()
    r1 = api.lookup("19/01261751764-16", PN)
    assert r1["found"] and r1["items"][0]["case_no"] == "19/01261751764-16"
    assert r1["items"][0]["match"] == "id_confirmed"
    assert r1["items"][0]["unparsed_fields"] == ["ownerCode"]     # name only, value withheld
    assert PN not in json.dumps(r1, ensure_ascii=False)
    r2 = api.lookup("19/01261751764-16", "204 378 869")
    assert r2["found"] and r2["code_kind"] == "legal_entity" and "unparsed_fields" not in r2["items"][0]


def test_lookup_validation_makes_no_request(monkeypatch):
    seen = _stub(monkeypatch, [])
    api = _api()
    assert api.lookup("", PN)["error_code"] == "bad_input"
    assert api.lookup("19/0126<script>", PN)["error_code"] == "bad_input"
    assert api.lookup("19/01261751764-16", "12345")["error_code"] == "bad_input"
    assert api.lookup("19/01261751764-16", "")["error_code"] == "bad_input"
    assert seen == []


def test_lookup_error_does_not_echo_the_code(monkeypatch):
    _stub(monkeypatch, [(500, fx("error_internal_500.json"))])
    res = _api().lookup("19/01261751764-16", PN)
    assert res["error_code"] == "http_error" and PN not in json.dumps(res, ensure_ascii=False)


def test_georgia_date_conversion():
    assert _georgia_date("2026-09-17T20:00:00.000+00:00") == "2026-09-18"
    assert _georgia_date("2026-12-02T19:59:59.000+00:00") == "2026-12-02"
    assert _georgia_date("2026-12-02T20:00:00.000+00:00") == "2026-12-03"
    assert _georgia_date("2026-12-02") == "2026-12-02"
    assert _georgia_date(None) is None and _georgia_date("garbage") is None


def test_fixtures_hold_no_personal_number_fields():
    for f in list(FIX.glob("decisions_*.json")) + list(FIX.glob("error_*.json")):
        text = f.read_text(encoding="utf-8")
        for key in ('"code"', '"personalNumber"', '"idNumber"', '"pn"'):
            assert key not in text, (f.name, key)


def test_sibling_fixtures_are_sanitized():
    """calendar / idea / build captures had personal data replaced by synthetic values."""
    import re
    for f in FIX.glob("*.json"):
        text = f.read_text(encoding="utf-8")
        for num in re.findall(r'"(\d{11})"', text):
            assert num == "00000000000", (f.name, num)
        for mail in re.findall(r'[\w.+-]+@[\w-]+\.[\w.]+', text):
            assert mail.endswith("example.invalid"), (f.name, mail)


# ══ shared helpers for the sibling platforms ════════════════════

SYNTHETIC = ("00000000000", "person@example.invalid", "500000000", "სახელი გვარი", '"სახელი"', '"გვარი"')


def _no_personal(obj):
    text = json.dumps(obj, ensure_ascii=False)
    for s in SYNTHETIC:
        assert s not in text, s
    for key in ("pid", "authorPid", "authorEmail", "authorPhone", "authorBirthDate", "authorFullName",
                "personInfo", "primaryEmail", "primaryPhone", "birthDate", "phoneNumber", "mail"):
        assert f'"{key}"' not in text, key


# ── msda.ge ─────────────────────────────────────────────────────

def _msda():
    return municipal_api.MsdaSiteAPI(rate_limit=0)


def test_msda_content_fixes_the_junk_page_number(monkeypatch):
    seen = _stub(monkeypatch, [fx("msda_find_news_p1_s2.json")])
    res = _msda().content("news", page=2, limit=2)
    assert "error" not in res, res
    assert res["total"] == 18 and res["total_pages"] == 9 and res["has_more"] and not res["complete"]
    assert res["content_type"] == "NEWS" and len(res["items"]) == 2
    it = res["items"][0]
    assert it["id"] == "683e817d7c1c71b5aeca728b" and it["title"] == "განახლდა სისტემა MS HELP"
    assert it["url"] == "https://msda.ge/news/683e817d7c1c71b5aeca728b"
    assert "<div>" not in it["text"] and "letters.ms.gov.ge" in it["text"]
    assert it["photos"] and it["photos"][0].startswith("https://api.municipal.gov.ge/storage/download/promise/main/")
    req = seen[0]
    assert req["url"] == "https://api.municipal.gov.ge/msda/web/item/find?page=1&size=2"
    assert req["body"] == {"data": {"type": "NEWS"}} and req["method"] == "POST"
    assert req["headers"].get("Origin") == "https://msda.ge"


def test_msda_files_get_readable_names(monkeypatch):
    _stub(monkeypatch, [fx("msda_find_legalact.json")])
    res = _msda().content("LEGALACT")
    files = [f for it in res["items"] for f in it["files"]]
    assert files and all(f["name"] and "�" not in f["name"] for f in files)
    first = res["items"][0]
    assert first["title"] == "სააგენტოს წესდება" and first["files"][0]["name"] == "სააგენტოს წესდება"
    assert first["files"][0]["url"] == ("https://api.municipal.gov.ge/storage/download/promise/main/"
                                        "694b824302b1f55d895f2247")
    assert first["pdf_url"] == first["files"][0]["url"]
    assert first["url"] == "https://msda.ge/about-us/legal-act?id=63edfb8513caa30014077baf"
    assert first["date"] == "2023-02-16"              # 2023-02-15T20:00Z = midnight in Georgia


def test_msda_empty_type_and_validation(monkeypatch):
    seen = _stub(monkeypatch, [fx("msda_find_empty.json")])
    api = _msda()
    res = api.content("VACANCY", limit=2)
    assert "error" not in res and res["items"] == [] and res["total"] == 0 and res["has_more"] is False
    for kw in ({"content_type": "BLOG"}, {"content_type": "NEWS", "page": 0},
               {"content_type": "NEWS", "limit": 51}):
        assert api.content(**kw)["error_code"] == "bad_input", kw
    assert api.search("x")["error_code"] == "bad_input"
    assert api.item("123")["error_code"] == "bad_input"
    assert len(seen) == 1


def test_msda_search_pages_locally_with_one_request(monkeypatch):
    seen = _stub(monkeypatch, [fx("msda_search_taxi.json")])
    api = _msda()
    p1 = api.search("ტაქსი", limit=2)
    p2 = api.search("ტაქსი", page=2, limit=2)
    assert p1["total"] == 3 and p1["total_pages"] == 2 and len(p1["items"]) == 2 and p1["has_more"]
    assert len(p2["items"]) == 1 and not p2["has_more"]
    assert len(seen) == 1                                   # second page from the cache
    assert seen[0]["body"] == {"data": {"term": "ტაქსი"}}
    # the body is UTF-8 JSON (a mangled encoding gives BL_LAYER_INTERNAL_SERVER_ERROR upstream)
    assert seen[0]["url"] == "https://api.municipal.gov.ge/msda/web/item/search"


def test_msda_item_and_unknown_id(monkeypatch):
    seen = _stub(monkeypatch, [fx("msda_item_legalact.json"), fx("msda_item_unknown.json")])
    api = _msda()
    ok = api.item("63edfb8513caa30014077baf")
    assert ok["item"]["title"] == "სააგენტოს წესდება" and ok["item"]["files"][0]["size"] == 160029
    miss = api.item("0" * 24)
    assert miss["error_code"] == "not_found" and "item" not in miss
    assert seen[0]["method"] == "GET" and seen[0]["url"].endswith("/msda/web/item/63edfb8513caa30014077baf")


def test_msda_service_centres_read_live_from_the_chunk(monkeypatch):
    seen = _stub(monkeypatch, [fx("msda_index.html"), fx("msda_main_routes_excerpt.js"),
                               fx("msda_runtime.js"), fx("msda_chunk_service_centres.js")])
    api = _msda()
    res = api.service_centres()
    assert "error" not in res, res
    assert res["total"] == 11 and res["read_from"] == "https://msda.ge/943.3c3d86009ba080ab0af8.js"
    c = res["items"][0]
    assert c["name"] and c["address"] and 41 < c["lat"] < 42 and 44 < c["lon"] < 45
    assert "\\u" not in json.dumps(res["items"], ensure_ascii=False)
    assert [s["url"] for s in seen] == ["https://msda.ge/", "https://msda.ge/main.b699f1c373694644a587.js",
                                        "https://msda.ge/runtime.32aa36ee0997858be4f3.js",
                                        "https://msda.ge/943.3c3d86009ba080ab0af8.js"]
    assert api.service_centres() is res and len(seen) == 4          # cached


def test_msda_service_centres_layout_changed(monkeypatch):
    _stub(monkeypatch, [fx("msda_index.html"), b"console.log('no routes here')"])
    res = _msda().service_centres()
    assert res["error_code"] == "layout_changed" and "items" not in res
    _stub(monkeypatch, [fx("msda_index.html"), fx("msda_main_routes_excerpt.js"),
                        fx("msda_runtime.js"), b"var x={icon:1}"])
    res = _msda().service_centres()
    assert res["error_code"] == "layout_changed"


# ── calendar.ms.gov.ge ──────────────────────────────────────────

def _cal():
    return municipal_api.MunicipalCalendarAPI(rate_limit=0)


def test_calendar_municipalities(monkeypatch):
    seen = _stub(monkeypatch, [fx("calendar_municipalities.json")])
    res = _cal().municipalities()
    assert res["total"] == 64
    ids = {m["id"]: m["name"] for m in res["items"]}
    assert 41 in ids and 110 in ids and 2748 in ids
    assert seen[0]["url"] == "https://calendar.ms.gov.ge/assets/files/municipalities.json"


def test_calendar_events_whitelists_fields_and_converts_pins(monkeypatch):
    seen = _stub(monkeypatch, [fx("calendar_municipalities.json"), fx("calendar_find_kutaisi_s3.json")])
    res = _cal().events(110, date_from="2024-03-01", date_to="31.03.2024", page=2, limit=3)
    assert "error" not in res, res
    assert res["total"] == 17 and res["total_pages"] == 6 and res["has_more"]
    it = res["items"][0]
    assert it["title"] == "საქართველოს თასი კალათბურთში" and it["municipality_id"] == 110
    assert it["municipality"] and "ქუთაის" in it["municipality"]
    assert it["starts_at"] == "2024-03-06T19:00"                    # 15:00Z in Georgia
    assert it["organiser"] and it["categories"] == ["სპორტი"]
    assert 41.0 < it["lat"] < 43.5 and 40.0 < it["lon"] < 46.8          # inside Georgia
    _no_personal(res)
    body = seen[1]["body"]["data"]
    assert body["flowStatus"] == "PUBLISHED" and body["municipalities"] == [110]
    assert body["eventDateRange"] == {"start": "2024-02-29T20:00:00.000Z", "end": "2024-03-31T19:59:59.999Z"}
    assert seen[1]["url"] == "https://api.municipal.gov.ge/guest/calendar/events/find?page=1&size=3"
    assert seen[1]["headers"].get("Origin") == "https://calendar.ms.gov.ge"


def test_calendar_events_validation(monkeypatch):
    seen = _stub(monkeypatch, [fx("calendar_municipalities.json")])
    api = _cal()
    assert api.events([])["error_code"] == "bad_input"
    assert api.events([999999])["error_code"] == "bad_input"           # not a calendar municipality
    assert api.events(41, date_from="2024-13-01")["error_code"] == "bad_input"
    assert api.events(41, date_from="2024-03-02", date_to="2024-03-01")["error_code"] == "bad_input"
    assert api.events(41, limit=51)["error_code"] == "bad_input"
    assert len(seen) == 1                                               # only the cached list


def test_calendar_empty_and_all(monkeypatch):
    seen = _stub(monkeypatch, [fx("calendar_municipalities.json"), fx("calendar_find_empty.json")])
    res = _cal().events("all", limit=2)
    assert "error" not in res and res["items"] == [] and res["total"] == 0
    assert len(seen[1]["body"]["data"]["municipalities"]) == 64


def test_calendar_search_local_paging_and_no_personal_data(monkeypatch):
    seen = _stub(monkeypatch, [fx("calendar_municipalities.json"), fx("calendar_search_festival.json")])
    api = _cal()
    res = api.search("ფესტივალი", limit=2)
    assert res["total"] == 3 and len(res["items"]) == 2 and res["has_more"]
    res2 = api.search("ფესტივალი", page=2, limit=2)
    assert len(res2["items"]) == 1 and len(seen) == 2
    _no_personal(res)
    # the cache keeps parsed rows only
    _no_personal([v[1] for v in api._cache.values()])
    assert seen[1]["body"] == {"data": {"flowStatus": "PUBLISHED", "term": "ფესტივალი"}}


def test_calendar_event_detail_and_unknown(monkeypatch):
    seen = _stub(monkeypatch, [fx("calendar_municipalities.json"), fx("calendar_event.json"),
                               (500, fx("error_internal_500.json"))])
    api = _cal()
    ev = json.loads(fx("calendar_event.json"))["result"]["data"]
    res = api.event(ev["_id"])
    assert res["item"]["id"] == ev["_id"] and res["item"]["text"]
    _no_personal(res)
    assert seen[1]["method"] == "GET"                    # never the POST that bumps the view counter
    miss = api.event("0" * 24)
    assert miss["error_code"] == "not_found"
    assert api.event("not-an-id")["error_code"] == "bad_input"


def test_calendar_categories(monkeypatch):
    seen = _stub(monkeypatch, [fx("calendar_categories.json")])
    res = _cal().categories()
    assert res["total"] >= 5 and res["items"][0] == {"id": "61b35bc9bdb679834dc0d3e8", "name": "ტურიზმი"}
    assert seen[0]["body"] == {} and seen[0]["method"] == "POST"


def test_web_mercator_conversion():
    lat, lon = municipal_api._web_mercator_to_latlon([4753759, 5201706])      # Kutaisi
    assert abs(lat - 42.27) < 0.05 and abs(lon - 42.70) < 0.05
    assert municipal_api._web_mercator_to_latlon(None) is None
    assert municipal_api._web_mercator_to_latlon(["a", 1]) is None


# ── build.municipal.gov.ge (MS INFRASTRUCTURE) ──────────────────

def _build():
    return municipal_api.MunicipalInfrastructureAPI(rate_limit=0)


def fx_extra(name: str) -> bytes:
    return (FIX / "build_extra" / name).read_bytes()


def test_build_projects_list(monkeypatch):
    seen = _stub(monkeypatch, [fx("build_projects_in_progress_s2.json")])
    res = _build().projects("in_progress", region_ids=[3], address="ღოღობერიძის",
                            date_from="2018-01-01", date_to="2018-12-31", limit=2)
    assert "error" not in res, res
    assert res["total"] == 212 and res["total_pages"] == 106 and res["has_more"]
    it = res["items"][0]
    assert it["id"] == 99 and it["status"] == "IN_PROGRESS" and it["status_label"] == "მიმდინარე"
    assert it["category"] == "საგზაო ინფრასტრუქტურა" and it["customer"] == "ნაძალადევის რაიონული გამგეობა"
    assert it["tender"]["number"] == "NAT170015209" and it["tender"]["url"].startswith("http://tenders.")
    assert it["url"] == "https://build.municipal.gov.ge/project-details/99?clientId=41"
    assert it["work_start"] == "2018-06-04"
    req = seen[0]
    assert req["url"] == "https://api.municipal.gov.ge/build/guest/projects/?size=2&page=0&clientId=41"
    assert req["body"] == {"data": {"clientId": 41, "status": "IN_PROGRESS", "regionIds": [3],
                                    "address": "ღოღობერიძის", "startDate": "2018-01-01T00:00:00.000Z",
                                    "endDate": "2018-12-31T00:00:00.000Z"}}
    assert req["headers"].get("Origin") == "https://build.municipal.gov.ge"


def test_build_projects_legacy_planning_status(monkeypatch):
    seen = _stub(monkeypatch, [fx_extra("projects_planning_s2.json")])
    res = _build().projects("planning", limit=2)
    assert "error" not in res, res
    assert res["status"] == "planning" and res["total"] == 13
    assert res["items"][0]["id"] == 107 and res["items"][0]["status"] == "PLANNING"
    assert res["items"][0]["status_label"] is None
    assert seen[0]["body"] == {"data": {"clientId": 41, "status": "PLANNING"}}


def test_build_project_detail_keeps_contractor_name_and_code_only(monkeypatch):
    _stub(monkeypatch, [fx("build_project_29.json")])
    res = _build().project(29)
    it = res["item"]
    t = it["tender"]
    assert t["number"] == "NAT170013739" and t["estimated_price"] == 398018 and t["contract_price"] == 299299
    assert t["left_money"] == 18583.28 and t["start"] == "2018-01-12"
    assert t["contractor"] == {"name": "შპს როუდ სოლუშენს", "id_code": "405032094"}
    assert it["cpv"] == {"code": "45200000",
                         "name": "მთლიანი ან ნაწილობრივი სამშენებლო სამუშაოები და სამოქალაქო მშენებლობის სამუშაოები"}
    assert it["final_price"] == 40873.79 and it["finished_on"] == "2018-11-02"
    assert it["agreement_number"] == "2.9.12/30/009" and it["regions"] == ["დიდუბე"]
    assert it["images"] and all(u.startswith("https://api.municipal.gov.ge/") for u in it["images"])
    _no_personal(res)
    assert "synthetic" not in json.dumps(res, ensure_ascii=False)          # contractor address dropped


def test_build_project_documents_and_geometry():
    api = _build()
    fid = "6687cca3ff736b6962209c14"
    it = api._project({"id": 99, "status": "IN_PROGRESS", "shapeFileId": fid,
                       "wktGeometriesList": ["POLYGON ((44.8 41.7, 44.9 41.7, 44.9 41.8, 44.8 41.7))", ""],
                       "inProgressStageInfo": {"agreementFileId": fid, "priceByAgreementDocFileId": None},
                       "finishedStageInfo": {"form2FileId": "not-an-id"},
                       "tender": {"number": "NAT1", "classificators": [{"code": "45233000", "name": "გზა"}]}},
                      41, full=True)
    url = f"https://api.municipal.gov.ge/storage/download/promise/main/{fid}"
    assert [(d["stage"], d["kind"], d["url"]) for d in it["documents"]] == [
        ("in_progress", "agreement", url), ("project", "shape", url)]
    assert all(d["label"] for d in it["documents"])
    assert it["has_geometry"] and it["geometry_wkt"] == ["POLYGON ((44.8 41.7, 44.9 41.7, 44.9 41.8, 44.8 41.7))"]
    assert it["work_types"] == [{"code": "45233000", "name": "გზა"}]


def test_build_statistics(monkeypatch):
    def page(n):
        return json.dumps({"result": {"data": [{"id": 1, "name": "საგზაო ინფრასტრუქტურა", "count": n},
                                               {"id": 2, "name": "საინჟინრო ობიექტები", "count": 1}]}}).encode("utf-8")
    seen = _stub(monkeypatch, [page(3), page(5), page(7)])
    res = _build().statistics()
    assert res["categories"][0] == {"id": 1, "name": "საგზაო ინფრასტრუქტურა", "planned": 3,
                                    "in_progress": 5, "finished": 7, "total": 15}
    assert res["totals"] == {"planned": 4, "in_progress": 6, "finished": 8, "total": 18}
    assert [r["body"]["data"]["statuses"] for r in seen] == [["PLANNED"], ["IN_PROGRESS"], ["FINISHED"]]
    assert _build().statistics(municipality_id="x")["error_code"] == "bad_input"


def test_build_contractor_personal_number_is_withheld():
    c = municipal_api.MunicipalInfrastructureAPI._contractor({"name": "ი/მ X", "idNumber": "01001012345"})
    assert c["id_code"] is None and "id_code_withheld" in c and "01001012345" not in json.dumps(c)


def test_build_validation_and_errors(monkeypatch):
    seen = _stub(monkeypatch, [fx("build_error_status_required.json"),
                               (400, b'{"errors":[{"keyword":"PROJECT_NOT_FOUND"}]}')])   # synthetic body
    api = _build()
    for kw in ({"status": ""}, {"status": "done"}, {"status": "planned", "price_from": 10},
               {"status": "finished", "price_from": -1}, {"status": "finished", "region_ids": ["x"]},
               {"status": "finished", "date_from": "yesterday"}, {"status": "finished", "limit": 100},
               {"status": "finished", "municipality_id": 0}):
        assert api.projects(**kw)["error_code"] == "bad_input", kw
    assert api.project("abc")["error_code"] == "bad_input"
    assert seen == []
    assert api.projects("finished")["error_code"] == "api_error"       # STATUS_REQUIRED inside a 200
    miss = api.project(99999999)
    assert miss["error_code"] == "not_found" and "PROJECT_NOT_FOUND" in miss["error"]


def test_build_price_filter_only_for_finished(monkeypatch):
    seen = _stub(monkeypatch, [fx("build_projects_in_progress_s2.json")])
    _build().projects("finished", price_from=100000, price_to=200000.5, category_id=3)
    d = seen[0]["body"]["data"]
    assert d["startPrice"] == 100000 and d["endPrice"] == 200000.5 and d["categoryId"] == 3


def test_build_projects_subcategory_district_and_work_type_filters(monkeypatch):
    seen = _stub(monkeypatch, [fx("build_projects_in_progress_s2.json")])
    _build().projects("in_progress", subcategory_id=10, district_ids=[26, 27],
                      classificator_id=2, limit=2)
    d = seen[0]["body"]["data"]
    assert d["subCategoryId"] == 10 and d["districtIds"] == [26, 27] and d["classificatorId"] == 2
    seen = _stub(monkeypatch, [])
    api = _build()
    for kw in ({"subcategory_id": "x"}, {"district_ids": [0]},
               {"district_ids": list(range(1, 32))}, {"classificator_id": -1}):
        assert api.projects(status="finished", **kw)["error_code"] == "bad_input", kw
    assert seen == []


def test_build_filters(monkeypatch):
    seen = _stub(monkeypatch, [fx("build_category_statistic.json"), fx("build_regions.json"),
                               fx("build_customers.json")])
    api = _build()
    res = api.filters()
    assert len(res["categories"]) == 8 and res["categories"][0]["count"] == 1244
    assert len(res["regions"]) == 10 and len(res["customers"]) == 17
    assert seen[0]["body"] == {"data": {"statuses": ["PLANNED", "IN_PROGRESS", "FINISHED"]}}
    assert all(s["url"].endswith("?clientId=41") for s in seen)
    assert api.filters() is res and len(seen) == 3


def test_build_work_types_classificators(monkeypatch):
    seen = _stub(monkeypatch, [fx_extra("classificators_used.json")])
    api = _build()
    res = api.work_types()
    assert res["total"] == 263 and len(res["items"]) == 263
    assert res["items"][0] == {
        "id": 2, "code": "45110000",
        "name": "შენობის დაშლისა და ნგრევის სამუშაოები და მიწის სამუშაოები",
        "parent_id": 1, "active": True}
    req = seen[0]
    assert req["method"] == "POST"
    assert req["url"] == "https://api.municipal.gov.ge/build/guest/classificators?clientId=41"
    assert req["body"] == {"data": {"onlyUsed": True}}
    assert req["headers"].get("Origin") == "https://build.municipal.gov.ge"
    assert api.work_types() is res and len(seen) == 1


def test_build_work_types_validation_and_errors(monkeypatch):
    seen = _stub(monkeypatch, [fx_extra("classificators_used.json")])
    res = _build().work_types(only_used=False)
    assert res["only_used"] is False and seen[0]["body"] == {"data": {}}

    _stub(monkeypatch, [b'{"result":{"data":null}}'])
    assert _build().work_types()["error_code"] == "layout_changed"
    _stub(monkeypatch, [fx("build_error_status_required.json")])
    res = _build().work_types()
    assert res["error_code"] == "api_error" and "warning" in res
    _stub(monkeypatch, [(500, fx("error_internal_500.json"))])
    res = _build().work_types()
    assert res["error_code"] == "http_error" and "warning" in res

    seen = _stub(monkeypatch, [])
    api = _build()
    for kw in ({"only_used": "yes"}, {"municipality_id": 0}, {"municipality_id": "x"}):
        assert api.work_types(**kw)["error_code"] == "bad_input", kw
    assert seen == []


def test_build_category_tree(monkeypatch):
    seen = _stub(monkeypatch, [fx_extra("categories_tree.json")])
    api = _build()
    res = api.category_tree()
    assert res["total"] == 13 and res["complete"] is True
    roots = res["items"]
    assert len(roots) == 8
    by_id = {n["id"]: n for n in roots}
    assert by_id[5] == {"id": 5, "name": "გარე განათება", "description": None, "parent_id": None,
                        "active": True, "icon": "GG", "map_category_id": 5, "children": []}
    assert {c["id"] for c in by_id[8]["children"]} == {10, 9, 11, 12, 13}
    assert all(c["parent_id"] == 8 and c["children"] == [] for c in by_id[8]["children"])
    assert by_id[3]["name"] == "ხაზობრივი ობიექტები"
    req = seen[0]
    assert req["method"] == "POST"
    assert req["url"] == "https://api.municipal.gov.ge/build/guest/project/categories?clientId=41"
    assert req["body"] == {"data": {"parentIds": [], "includeSubCategories": True,
                                    "includeInactive": False},
                           "paging": {"page": 0, "size": 100}}
    assert req["headers"].get("Origin") == "https://build.municipal.gov.ge"
    assert api.category_tree() is res and len(seen) == 1


def test_build_category_tree_paging_and_errors(monkeypatch):
    seen = _stub(monkeypatch, [fx_extra("categories_tree.json")])
    _build().category_tree(include_inactive=True)
    assert seen[0]["body"]["data"]["includeInactive"] is True

    def page(ids, number, total):
        data = [{"id": i, "name": f"c{i}", "parentId": None, "active": True} for i in ids]
        return json.dumps({"result": {"data": data,
                                      "page": {"total": total, "number": number, "size": 100}}}).encode()

    seen = _stub(monkeypatch, [page(range(1, 101), 0, 101), page([101], 1, 101)])
    res = _build().category_tree()
    assert res["total"] == 101 and len(res["items"]) == 101 and res["complete"] and len(seen) == 2
    assert seen[0]["body"]["paging"] == {"page": 0, "size": 100}
    assert seen[1]["body"]["paging"] == {"page": 1, "size": 100}

    seen = _stub(monkeypatch, [page([1], 0, 3)])
    res = _build().category_tree()
    assert res["complete"] is False and "first 1" in res["note"] and len(seen) == 1

    _stub(monkeypatch, [b'{"result":{"data":null}}'])
    assert _build().category_tree()["error_code"] == "layout_changed"
    seen = _stub(monkeypatch, [])
    api = _build()
    for kw in ({"include_inactive": "yes"}, {"municipality_id": 0}):
        assert api.category_tree(**kw)["error_code"] == "bad_input", kw
    assert seen == []


def test_build_regions_and_districts(monkeypatch):
    seen = _stub(monkeypatch, [fx_extra("regions_roots.json"), fx_extra("regions_districts.json")])
    api = _build()
    res = api.regions()
    assert res["total"] == 10 and len(res["items"]) == 10 and res["parent_ids"] == []
    assert res["items"][0] == {"id": 4, "name": "ჩუღურეთი", "keyword": "CHUGURETI",
                               "parent_id": None, "parent_name": None, "is_district": False,
                               "active": True}
    assert seen[0]["method"] == "POST"
    assert seen[0]["url"] == "https://api.municipal.gov.ge/build/guest/regions?clientId=41"
    assert seen[0]["body"] == {"data": {"parentIds": []}, "paging": {"page": 0, "size": 100}}
    assert seen[0]["headers"].get("Origin") == "https://build.municipal.gov.ge"
    dist = api.districts(region_ids=4)
    assert dist["kind"] == "districts" and dist["parent_ids"] == [4] and dist["total"] == 2
    assert dist["items"][0] == {"id": 26, "name": "ქვემო ჩუღურეთი", "keyword": "QCHU",
                                "parent_id": 4, "parent_name": "ჩუღურეთი", "is_district": True,
                                "active": True}
    assert seen[1]["body"]["data"] == {"parentIds": [4]}
    assert api.regions() is res and len(seen) == 2


def test_build_regions_validation_and_errors(monkeypatch):
    seen = _stub(monkeypatch, [])
    api = _build()
    for kw in ({"parent_ids": "x"}, {"parent_ids": [0]}, {"parent_ids": list(range(1, 32))},
               {"page": 0}, {"limit": 101}, {"municipality_id": 0}):
        assert api.regions(**kw)["error_code"] == "bad_input", kw
    for kw in ({}, {"region_ids": []}, {"region_ids": ""}, {"region_ids": [0]}):
        assert api.districts(**kw)["error_code"] == "bad_input", kw
    assert seen == []

    _stub(monkeypatch, [b'{"result":{"data":{}}}'])
    assert _build().regions()["error_code"] == "layout_changed"
    _stub(monkeypatch, [json.dumps({"result": {"data": [],
                                               "page": {"total": 5, "number": 5, "size": 1}}}).encode()])
    res = _build().regions(page=6, limit=1)
    assert res["items"] == [] and res["has_more"] is False and "past the end" in res["note"]
    _stub(monkeypatch, [(500, fx("error_internal_500.json"))])
    res = _build().regions()
    assert res["error_code"] == "http_error" and "warning" in res


def test_build_projects_advanced(monkeypatch):
    seen = _stub(monkeypatch, [fx_extra("advanced_search_finished.json")])
    res = _build().projects_advanced(status="finished", classificator_id=2, address="  აგლაძის  ",
                                     without_tender=True, sort="oldest", limit=2)
    assert "error" not in res, res
    assert res["status"] == "finished" and res["sort"] == "oldest"
    assert res["total"] == 2918 and res["total_pages"] == 1459 and res["has_more"]
    it = res["items"][0]
    assert it["id"] == 12021 and it["status"] == "FINISHED" and it["status_label"] == "დასრულებული"
    assert it["category"] == "სარეკრეაციო და გამწვანებული ტერიტორიები" and it["category_id"] == 4
    assert it["subcategory"] is None and it["subcategory_id"] is None
    assert it["executor_company"] == {"name": "შპს კვადრელი", "id_code": "204555793"}
    assert it["tender"]["number"] == "NAT230000219"
    assert it["tender"]["contractor"] == {"name": "შპს კვადრელი", "id_code": "204555793"}
    assert it["work_start"] == "2023-04-15" and it["finished_on"] == "2023-07-15"
    assert it["regions"] == [] and it["districts"] == []
    assert it["url"] == "https://build.municipal.gov.ge/project-details/12021?clientId=41"
    req = seen[0]
    assert req["method"] == "POST"
    assert req["url"] == "https://api.municipal.gov.ge/build/guest/projects/advanced-search?clientId=41"
    assert req["body"] == {"data": {"clientId": 41, "status": "FINISHED", "classificatorId": 2,
                                    "address": "აგლაძის", "withoutTender": True},
                           "paging": {"page": 0, "size": 2},
                           "sort": [{"property": "id", "direction": "ASC"}]}
    assert req["headers"].get("Origin") == "https://build.municipal.gov.ge"
    _no_personal(res)
    assert "synthetic" not in json.dumps(res, ensure_ascii=False)


def test_build_projects_advanced_filters_and_errors(monkeypatch):
    seen = _stub(monkeypatch, [fx_extra("advanced_search_no_tender.json")])
    res = _build().projects_advanced(without_tender=True, limit=2)
    assert res["status"] == "all" and res["total"] == 65
    assert res["items"][0]["id"] == 2393 and res["items"][0]["tender"] is None
    assert res["items"][1]["executor_company"] == {"name": "შპს დაგი", "id_code": "205022134"}
    assert seen[0]["body"]["data"] == {"clientId": 41, "withoutTender": True}
    assert seen[0]["body"]["sort"] == [{"property": "id", "direction": "DESC"}]

    seen = _stub(monkeypatch, [fx_extra("advanced_search_in_progress.json")])
    res = _build().projects_advanced(status="in_progress", sort="status_desc", limit=2)
    assert res["status"] == "in_progress" and res["items"][0]["id"] == 99
    assert res["items"][0]["status_label"] == "მიმდინარე"
    assert seen[0]["body"]["data"] == {"clientId": 41, "status": "IN_PROGRESS"}
    assert seen[0]["body"]["sort"] == [{"property": "status", "direction": "DESC"}]

    seen = _stub(monkeypatch, [fx_extra("advanced_search_planning.json")])
    res = _build().projects_advanced(status="planning", limit=8)
    assert res["status"] == "planning" and res["total"] == 8
    assert res["items"][0]["id"] == 4327 and res["items"][0]["status"] == "PLANNING"
    assert res["items"][0]["status_label"] is None
    assert seen[0]["body"]["data"] == {"clientId": 41, "status": "PLANNING"}

    seen = _stub(monkeypatch, [])
    api = _build()
    for kw in ({"status": "done"}, {"municipality_id": 0}, {"classificator_id": 0},
               {"address": "x"}, {"without_tender": "yes"}, {"sort": "address"},
               {"page": 0}, {"limit": 51}):
        assert api.projects_advanced(**kw)["error_code"] == "bad_input", kw
    assert seen == []

    _stub(monkeypatch, [b'{"result":{"data":null}}'])
    assert _build().projects_advanced()["error_code"] == "layout_changed"
    _stub(monkeypatch, [(400, fx("build_error_status_required.json"))])
    res = _build().projects_advanced()
    assert res["error_code"] == "bad_input" and "warning" in res


def test_build_municipalities(monkeypatch):
    seen = _stub(monkeypatch, [fx_extra("municipalities_static.json")])
    api = _build()
    res = api.municipalities()
    assert res["total"] == 65 and len(res["items"]) == 65
    ids = [i["client_id"] for i in res["items"]]
    assert ids == sorted(ids) and 41 in ids
    assert next(i for i in res["items"] if i["client_id"] == 41) == {
        "client_id": 41, "name": "თბილისის",
        "full_name": "ქალაქ თბილისის მუნიციპალიტეტის მერია"}
    assert all(set(i) == {"client_id", "name", "full_name"} for i in res["items"])
    req = seen[0]
    assert req["method"] == "GET"
    assert req["url"] == "https://build.municipal.gov.ge/assets/data/municipalities/municipalities.json"
    assert req["headers"].get("Origin") == "https://build.municipal.gov.ge"
    assert api.municipalities() is res and len(seen) == 1


def test_build_municipalities_errors(monkeypatch):
    _stub(monkeypatch, [b'{"foo":{"name":"x"}}'])
    assert _build().municipalities()["error_code"] == "layout_changed"
    _stub(monkeypatch, [b'[]'])
    assert _build().municipalities()["error_code"] == "layout_changed"
    _stub(monkeypatch, [(500, fx("error_internal_500.json"))])
    res = _build().municipalities()
    assert res["error_code"] == "http_error" and "warning" in res


def test_build_project_extended_map_and_file_fields(monkeypatch):
    _stub(monkeypatch, [fx("build_project_29.json")])
    it = _build().project(29)["item"]
    shape = "6687cca1bb37d20bc5237267"
    assert it["map_object_id"] == "1681" and it["map_category_id"] == 3
    assert it["shape_file_url"] == f"https://api.municipal.gov.ge/storage/download/promise/main/{shape}"
    assert it["shape_file_name"] == "029-Build.zip"
    doc = next(d for d in it["documents"] if d["kind"] == "shape")
    assert doc["url"] == it["shape_file_url"] and doc["name"] == "029-Build.zip"
    assert it["subcategory_id"] is None and it["executor_company"] is None


def test_build_executor_company_and_file_url(monkeypatch):
    api = _build()
    assert api._executor("204555793, შპს X") == {"name": "შპს X", "id_code": "204555793"}
    p = api._executor("01001012345, ი/მ X")
    assert p["id_code"] is None and "id_code_withheld" in p
    assert "01001012345" not in json.dumps(p)
    assert api._executor(None) is None and api._executor("no id, name") is None
    seen = _stub(monkeypatch, [])
    fid = "64B7D8352B577221E74F6F2F"
    res = api.file_url(fid)
    assert res["file_id"] == fid.lower()
    assert res["url"] == f"https://api.municipal.gov.ge/storage/download/promise/main/{fid.lower()}"
    for bad in ("", "abc", "0" * 23, 123):
        assert api.file_url(bad)["error_code"] == "bad_input"
    assert seen == []


def test_build_extra_fixtures_are_sanitized():
    import re
    for f in sorted((FIX / "build_extra").glob("*.json")):
        text = f.read_text(encoding="utf-8")
        for num in re.findall(r'"(\d{11})"', text):
            assert num == "00000000000", (f.name, num)
        for mail in re.findall(r'[\w.+-]+@[\w-]+\.[\w.]+', text):
            assert mail.endswith("example.invalid"), (f.name, mail)
        for phone in re.findall(r'"(?:phone|phoneNumber)":"([^"]*)"', text):
            assert phone in ("", "500000000"), (f.name, phone)


# ── idea.municipal.gov.ge (MS IDEA) ─────────────────────────────

def _idea():
    return municipal_api.MunicipalPetitionsAPI(rate_limit=0)


HIDDEN_AUTHOR = ("00000000000", "person@example.invalid", "500000000", "1900-01-01")


def _only_public_author(obj):
    """the site shows the author's name + id; the pid / birth date / phone / e-mail / address never leave"""
    text = json.dumps(obj, ensure_ascii=False)
    for s in HIDDEN_AUTHOR:
        assert s not in text, s
    for key in ("authorPid", "authorEmail", "authorPhone", "authorBirthDate", "authorAddress",
                "authorId", "authorFullName", "pid", "birthDate"):
        assert f'"{key}"' not in text, key


def test_petitions_list_returns_only_the_public_author(monkeypatch):
    seen = _stub(monkeypatch, [fx("idea_ideas_s2.json")])
    res = _idea().search(limit=2)
    assert "error" not in res, res
    assert res["total"] == 1474 and res["total_pages"] == 737
    it = res["items"][0]
    assert it["id"] == 11065 and it["title"] == "ვეფხისტყაოსნის ქუჩების გაცალმხრივება"
    assert it["status_id"] == 3 and it["status"] == "მიმდინარე" and it["overdue"] is False
    assert it["signatures"] == 8 and it["budget"] == 5000 and it["category"] == "სატრანსპორტო ინფრასტრუქტურა"
    assert it["url"] == "https://idea.municipal.gov.ge/idea-details/11065"
    assert it["voting_deadline"] == "2026-12-25"
    _only_public_author(res)
    assert it["author"] == {"id": 21465, "first_name": "სახელი", "last_name": "გვარი",
                            "name": "სახელი გვარი", "match": "name_only",
                            "url": "https://idea.municipal.gov.ge/author-details/21465"}
    req = seen[0]
    assert req["url"] == "https://api.municipal.gov.ge/ideas?clientId=41"
    assert req["body"]["paging"] == {"page": 0, "size": 2}
    assert req["body"]["sort"] == [{"property": "id", "direction": "DESC"}]
    assert set(req["body"]["data"]["statusIds"]) == set(municipal_api.IDEA_ALL)
    assert req["headers"].get("Origin") == "https://idea.municipal.gov.ge"


def test_petitions_filters_are_sent(monkeypatch):
    seen = _stub(monkeypatch, [fx("idea_ideas_status15.json")])
    res = _idea().search(municipality_id=2748, status="agreed", category_id=4, keyword="პარკი",
                         petition_id=12, date_from="2025-01-01", date_to="2025-01-31",
                         sort="most_signed", page=3, limit=5)
    assert "error" not in res and all(i["status_id"] == 15 for i in res["items"])
    _only_public_author(res)
    body = seen[0]["body"]
    assert body["data"] == {"statusIds": [15], "categoryId": 4, "keyword": "პარკი", "id": 12,
                            "startDate": 1735675200000, "endDate": 1738353600000}   # Georgia midnights
    assert body["paging"] == {"page": 2, "size": 5}
    assert body["sort"] == [{"property": "signerQuantity", "direction": "DESC"}]
    assert seen[0]["url"].endswith("/ideas?clientId=2748")


def test_petitions_validation(monkeypatch):
    seen = _stub(monkeypatch, [])
    api = _idea()
    for kw in ({"status": "open"}, {"sort": "popular"}, {"keyword": "x"}, {"petition_id": -1},
               {"date_from": "2025-02-30"}, {"limit": 0}, {"municipality_id": "tbilisi"}):
        assert api.search(**kw)["error_code"] == "bad_input", kw
    assert seen == []


def test_petitions_by_author(monkeypatch):
    seen = _stub(monkeypatch, [fx("idea_ideas_s2.json")])
    res = _idea().search(author_id="21465", limit=2)
    assert "error" not in res and res["author_id"] == 21465
    assert seen[0]["body"]["data"]["employeeId"] == 21465
    assert _idea().search(author_id=-3)["error_code"] == "bad_input"


def test_petitions_include_personal_is_opt_in(monkeypatch):
    _stub(monkeypatch, [fx("idea_ideas_s2.json"), fx("idea_ideas_s2.json")])
    api = _idea()
    plain = api.search(limit=2)
    assert "personal_data_warning" not in plain and "personal_number" not in plain["items"][0]["author"]
    res = api.search(limit=2, include_personal=True)
    au = res["items"][0]["author"]
    assert au["personal_number"] == "00000000000" and au["phone"] == "500000000"
    assert au["email"] == "person@example.invalid" and au["birth_date"] == "1900-01-01"
    assert au["personal_data_origin"] == "api_only_not_displayed_by_site" and au["id"] == 21465
    assert res["personal_data_warning"]["agent_instruction"]
    assert "authorAddress" not in json.dumps(res) and "address" not in au


def test_petition_authors_list(monkeypatch):
    seen = _stub(monkeypatch, [fx("idea_employees_count.json")])
    api = _idea()
    res = api.authors(status="voting", category_id=4)
    assert "error" not in res and res["authors_total"] == 4 and res["total"] == 4
    assert [a["petitions"] for a in res["items"]] == [44, 7, 7, 1]            # most prolific first
    assert res["items"][0] == {"id": 21465, "first_name": "სახელი", "last_name": "გვარი",
                               "name": "სახელი გვარი", "petitions": 44, "match": "name_only",
                               "url": "https://idea.municipal.gov.ge/author-details/21465"}
    assert seen[0]["url"] == "https://api.municipal.gov.ge/idea/employees/count?clientId=41"
    assert seen[0]["body"] == {"data": {"statusIds": [3, -3], "categoryId": 4}}
    # filters are local: no second request
    rep = api.authors(status="voting", category_id=4, min_petitions=5, name="გვარი სახელი")
    assert [a["id"] for a in rep["items"]] == [21465, 21346] and rep["authors_total"] == 4
    assert api.authors(status="voting", category_id=4, limit=1, page=2)["items"][0]["id"] == 21346
    assert len(seen) == 1
    _only_public_author(res)


def test_petition_authors_validation(monkeypatch):
    seen = _stub(monkeypatch, [])
    api = _idea()
    for kw in ({"status": "open"}, {"min_petitions": 0}, {"limit": 201}, {"page": 0}, {"name": "ა"},
               {"municipality_id": "x"}, {"category_id": -1}):
        assert api.authors(**kw)["error_code"] == "bad_input", kw
    assert seen == []


def test_petition_categories(monkeypatch):
    seen = _stub(monkeypatch, [fx("idea_categories_count.json")])
    res = _idea().categories()
    assert res["total"] == 13 and res["items"][0] == {"id": 3, "name": "საგზაო ინფრასტრუქტურა", "count": 257}
    assert seen[0]["url"] == "https://api.municipal.gov.ge/idea/categories/count?clientId=41"


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _harness import run
    run(globals())
