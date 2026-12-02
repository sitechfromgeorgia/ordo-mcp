"""Offline regression tests for msmaps_api.py (MS MAPS + letters.ms.gov.ge public applications).

Responses are trimmed captures under tests/fixtures/msmaps/ (2026-12-03): long geometries are cut,
the layer tree is pruned to ~45 layers, and every private name, personal number, phone, e-mail,
home address and file name is replaced by a synthetic value (a test enforces it). The transport is
stubbed — no network I/O. Run from the repo root:

    uv run python tests/test_msmaps.py
    uvx pytest -q tests/test_msmaps.py
"""

import io
import json
import re
import sys
import urllib.error
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import municipal_api  # noqa: E402
import msmaps_api  # noqa: E402
from msmaps_api import MsApplicationsAPI, MsMapsAPI, to_georgian  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "msmaps"
SYNTHETIC = ("00000000000", "person@example.invalid", "500000000", "სახელი გვარი", '"სახელი"', '"გვარი"',
             "ფაილი.pdf", "1900-01-01")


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
    # class-level caches must not leak between tests
    monkeypatch.setattr(MsMapsAPI, "_tree", {"at": 0.0, "layers": None})
    monkeypatch.setattr(MsMapsAPI, "_client_ids", {})
    monkeypatch.setattr(MsApplicationsAPI, "_labels", {"at": 0.0, "map": None})
    return seen


def _maps():
    return MsMapsAPI(rate_limit=0)


def _apps():
    return MsApplicationsAPI(rate_limit=0)


def _no_personal(obj):
    text = json.dumps(obj, ensure_ascii=False)
    for s in SYNTHETIC:
        assert s not in text, s
    for key in ("firstName", "lastName", "pid", "livingPlace", "birthDate", "personName", "first_name",
                "last_name", "personal_number", "owners", "applicants", "file_name"):
        assert f'"{key}"' not in text, key


def _cql(req) -> str:
    return urllib.parse.parse_qs(urllib.parse.urlsplit(req["url"]).query)["CQL_FILTER"][0]


# ── fixtures ────────────────────────────────────────────────────

def test_fixtures_are_sanitized():
    for f in FIX.glob("*.json"):
        text = f.read_text(encoding="utf-8")
        for num in re.findall(r'(?<![\w.\-])\d{11}(?![\w.\-])', text):   # not inside a uuid / coordinate
            assert num == "00000000000", (f.name, num)
        for mail in re.findall(r'[\w.+-]+@[\w-]+\.[\w.]+', text):
            assert mail.endswith("example.invalid"), (f.name, mail)
        data = json.loads(text)

        def walk(o):
            if isinstance(o, dict):
                for k, v in o.items():
                    if isinstance(v, str) and v:
                        expect = {"firstName": "სახელი", "lastName": "გვარი", "personName": "სახელი გვარი",
                                  "livingPlace": "მისამართი", "fileName": "ფაილი.pdf"}.get(k)
                        assert expect is None or v == expect, (f.name, k)
                        assert k != "birthDate" or v.startswith("1900-01-01"), f.name
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(data)


def test_latin_keyboard_georgian():
    assert to_georgian("baTUmi") == "ბათუმი"
    assert to_georgian("aWaris avtonomiuri respublika") == "აჭარის ავტონომიური რესპუბლიკა"
    assert to_georgian("sacxovrebeli zona-6") == "საცხოვრებელი ზონა-6"
    a = msmaps_api._attrs({"zona": "sarekreacio zona (rz)", "k1": 0.5, "link": "Documents\\zona.pdf",
                           "sakrebulo": "https://matsne.gov.ge/ka/document/view/1", "geometry": "POLYGON((1 2))",
                           "objectid": 5, "shape_star": 1.0, "senisvna": "", "tel": "tel 599 12 34 56",
                           "owner": "01001012345"})
    assert a["attributes"]["zona"] == "სარეკრეაციო ზონა (რზ)" and a["raw"]["zona"] == "sarekreacio zona (rz)"
    assert a["attributes"]["k1"] == 0.5 and a["attributes"]["link"] == "Documents\\zona.pdf"
    assert a["attributes"]["sakrebulo"].startswith("https://matsne.gov.ge")
    assert not {"geometry", "objectid", "shape_star", "senisvna"} & set(a["attributes"])
    assert "599" not in json.dumps(a) and "01001012345" not in json.dumps(a)      # contact / number scrubbed


# ── layers ──────────────────────────────────────────────────────

def test_kinds_come_from_the_live_tree(monkeypatch):
    seen = _stub(monkeypatch, [fx("layers_tree.json")])
    api = _maps()
    res = api.kinds()
    assert "error" not in res and res["total"] == 32, res.get("total")
    permit = next(k for k in res["items"] if k["group_id"] == 12505)
    assert permit["name"] == "მშენებლობის ნებართვა" and permit["layer_ids"] == [423446]
    assert next(k for k in res["items"] if k["group_id"] == 12907)["layer_ids"].__len__() == 2   # listed twice
    assert seen[0]["url"] == "https://ms.gov.ge/core-api/v1/layers-tree/" and seen[0]["method"] == "GET"
    assert seen[0]["headers"].get("Origin") == "https://ms.gov.ge"
    lay = api.layers(query="ფუნქციური ზონები")                       # cached tree: no second request
    assert len(seen) == 1 and lay["total"] == 1 and lay["items"][0]["id"] == 264235
    assert lay["items"][0]["source_type"] == "MS_MAPS" and lay["items"][0]["top_group"] == "მიწათსარგებლობის გენგეგმა"
    assert api.layers(source_type="napr")["items"][0]["id"] == 261415
    assert api.layers(group="არქიტექტურული", source_type="UNIVERSAL_INTEGRATION")["total"] >= 5
    for kw in ({"source_type": "wms"}, {"limit": 101}, {"page": 0}):
        assert api.layers(**kw)["error_code"] == "bad_input", kw


def test_tree_layout_change_is_an_error(monkeypatch):
    _stub(monkeypatch, [b'{"type": "APP_INSTANCE", "children": []}'])
    assert _maps().kinds()["error_code"] == "layout_changed"


def test_map_views(monkeypatch):
    seen = _stub(monkeypatch, [fx("map_views.json")])
    api = _maps()
    res = api.views()
    assert res["views_total"] == 6 and res["total"] == 6 and res["items"][0]["name"] == "ტრანსპორტი"
    assert res["items"][0]["url"].startswith("https://ms.gov.ge/msmap/#C=44.78")
    assert api.views("თბილისის")["total"] >= 1 and api.views("არარსებული")["total"] == 0
    assert len(seen) == 1 and seen[0]["url"].endswith("/core-api/v1/map-view/")


# ── identify ────────────────────────────────────────────────────

def test_point_info_batumi(monkeypatch):
    seen = _stub(monkeypatch, [fx("layers_tree.json"), fx("xy_batumi_parcel.json"),
                               fx("xy_batumi_applications.json"), fx("xy_batumi_boundary.json")])
    res = _maps().point_info(lon=41.63366, lat=41.64596, layer_group="applications")
    assert "error" not in res and res["found"] and not res["partial"], res
    assert res["parcel"] == {"cadastral_code": "05.22.37.001", "registration_no": "882008243745"}
    assert res["municipality"] == {"id": 2715, "name": "ბათუმი", "region": "აჭარის ავტონომიური რესპუბლიკა"}
    assert len(res["applications"]) == 7
    permit = next(a for a in res["applications"] if a["document_no"] == "1426336394-91")
    assert permit["kind"] == "მშენებლობის ნებართვა" and permit["kind_group_id"] == 12505
    assert permit["case_id"] == 35647514 and permit["cadastral_code"] == "05.22.37.001"
    assert permit["url"] == "https://letters.ms.gov.ge/public/document-details/35647514"
    assert permit["document_date"] == "2026-12-02" and permit["recorded_on"] == "2026-12-02"
    gap = next(a for a in res["applications"] if a["document_no"] == "1425176841-06")
    assert gap["kind_group_id"] == 12509 and gap["address"].startswith("ქალაქი ბათუმი")
    assert 41.63 < gap["lon"] < 41.64 and 41.64 < gap["lat"] < 41.65
    assert res["map_url"] == "https://ms.gov.ge/msmap/#C=41.63366-41.64596@Z=18"
    # three chunks, one per data source; the parcel layer rides on the first, x = lon, y = lat
    bodies = [r["body"] for r in seen[1:]]
    assert [r["url"] for r in seen[1:]] == ["https://ms.gov.ge/core-api/v1/search/search-by-xy"] * 3
    assert all(b["x"] == 41.63366 and b["y"] == 41.64596 for b in bodies)
    assert bodies[0]["lrIds"][0] == 261415 and 261644 in bodies[0]["lrIds"]
    assert 423446 in bodies[1]["lrIds"] and 261415 not in bodies[1]["lrIds"] and len(bodies[1]["lrIds"]) == 36
    assert bodies[2]["lrIds"] == [260825]
    _no_personal(res)


def test_point_info_tbilisi_falls_back_to_the_layer_when_the_applications_chunk_fails(monkeypatch):
    seen = _stub(monkeypatch, [fx("layers_tree.json"), fx("xy_tbilisi_architecture.json"),
                               (500, fx("error_ms_maps_500.json")), fx("wfs_empty.json"),
                               fx("xy_tbilisi_zoning.json")])
    res = _maps().point_info(lon=44.7875, lat=41.7234, layer_group="applications,zoning")
    assert "error" not in res and res["failed_chunks"] == [] and not res["partial"], res
    assert res["parcel"]["cadastral_code"] == "01.13.07.019.049" and res["applications"] == []
    assert len(res["tbilisi_architecture"]) == 13
    ar = res["tbilisi_architecture"][0]
    assert ar == {"layer": "მშენებლობის ნებართვები", "layer_id": 261644, "document_no": "AR11111300",
                  "address": ar["address"], "url": "http://tas.ge/?p=publicpage&documentId=1111300",
                  "building_class": 4}
    zone = next(l for l in res["layers"] if l["layer_id"] == 264235)
    rec = zone["records"][0]
    assert zone["group"].startswith("მიწათსარგებლობის გენგეგმა")
    assert rec["attributes"]["k1"] == 0.5 and rec["attributes"]["k2"] == 2.5 and rec["attributes"]["k3"] == 0.3
    assert rec["attributes"]["zona"] == "საცხოვრებელი ზონა" and rec["raw"]["zona"] == "sacxovrebeli zona"
    assert rec["attributes"]["leb"] == "სზ-6" and rec["attributes"]["link"] == "Documents\\zona_ganmarteba.pdf"
    assert "geometry" not in json.dumps(res["layers"])
    wfs = seen[3]
    assert wfs["url"].startswith("https://geoserver1.ms.gov.ge/geoserver/ms_maps_main/wfs?")
    assert _cql(wfs) == "status='ACTIVE' AND INTERSECTS(geometry, POINT(41.7234 44.7875))"   # lat lon
    assert seen[4]["body"]["lrIds"][0] == 260825 and 264235 in seen[4]["body"]["lrIds"]


def test_point_info_reports_a_failed_chunk(monkeypatch):
    _stub(monkeypatch, [fx("layers_tree.json"), (500, fx("error_ms_maps_500.json")),
                        fx("xy_batumi_applications.json"), fx("xy_batumi_boundary.json")])
    res = _maps().point_info(lon=41.63366, lat=41.64596, layer_group="applications")
    assert res["partial"] is True and res["failed_chunks"][0]["source_type"] == "TBILISI_ARCHITECTURE"
    assert "NOT" in res["note"] and res["parcel"] is None and len(res["applications"]) == 7


def test_point_info_by_cadastral_code(monkeypatch):
    seen = _stub(monkeypatch, [fx("layers_tree.json"), fx("search_cad.json"), fx("xy_batumi_parcel.json"),
                               fx("xy_batumi_applications.json"), fx("xy_batumi_boundary.json")])
    res = _maps().point_info(cadastral_code="05.24.04.010.001", layer_group="applications")
    assert "error" not in res and res["parcel"]["cadastral_code"] == "05.24.04.010"   # the map's own match
    assert res["point"]["from"].startswith("centre of the parcel")
    assert seen[1]["url"].endswith("/search/unified-search") and seen[1]["body"] == {"searchText": "05.24.04.010.001"}
    assert 41.60 < seen[2]["body"]["x"] < 41.62 and 41.63 < seen[2]["body"]["y"] < 41.64


def test_point_info_unknown_parcel_and_validation(monkeypatch):
    seen = _stub(monkeypatch, [fx("layers_tree.json"), fx("search_none.json")])
    api = _maps()
    res = api.point_info(cadastral_code="05.99.99.999")
    assert res["found"] is False and "error" not in res and len(seen) == 2
    n = len(seen)
    assert "swapped" in api.point_info(lon=41.72, lat=44.78)["error"]
    for kw in ({}, {"lon": 2.35, "lat": 48.85}, {"cadastral_code": "abc"},
               {"lon": 44.78, "lat": 41.72, "layer_group": "everything"}):
        assert api.point_info(**kw)["error_code"] == "bad_input", kw
    assert len(seen) == n


# ── text search ─────────────────────────────────────────────────

def test_search_by_document_number(monkeypatch):
    seen = _stub(monkeypatch, [fx("search_doc.json"), fx("layers_tree.json")])
    res = _maps().search(" 1426336394-91 ")
    assert res["found"] and res["parcel"] is None and len(res["applications"]) == 1
    a = res["applications"][0]
    assert a["document_no"] == "1426336394-91" and a["kind"] == "მშენებლობის ნებართვა" and a["case_id"] == 35647514
    assert a["url"] == "https://letters.ms.gov.ge/public/document-details/35647514" and a["lon"]
    assert seen[0]["body"] == {"searchText": "1426336394-91"}


def test_search_other_kinds(monkeypatch):
    _stub(monkeypatch, [fx("search_cad.json"), fx("layers_tree.json"), fx("search_ar.json"),
                        fx("search_street.json"), fx("search_none.json")])
    api = _maps()
    cad = api.search("05.24.04.010.001")
    assert cad["parcel"]["cadastral_code"] == "05.24.04.010" and cad["parcel"]["registration_no"] == "882019018758"
    assert 41.60 < cad["parcel"]["lon"] < 41.62
    ar = api.search("AR11111300")
    assert ar["tbilisi_architecture"] == [{"document_no": "AR11111300", "kind": "მშენებლობის ნებართვები",
                                           "url": "http://tas.ge/?p=publicpage&documentId=1111300"}]
    st = api.search("რუსთაველის")
    assert len(st["roads"]) == 10 and st["roads"][0]["address"] == "რუსთაველის გას." and st["roads"][0]["lat"]
    none = api.search("zzzqqqxxx")
    assert none["found"] is False and "error" not in none
    assert api.search("ab")["error_code"] == "bad_input"


# ── applications layer (WFS) ────────────────────────────────────

def test_permits_search_resolves_the_map_client_from_data(monkeypatch):
    seen = _stub(monkeypatch, [fx("layers_tree.json"), fx("applications_2715.json"),
                               fx("wfs_client_lookup.json"), fx("wfs_permits.json")])
    api = _maps()
    res = api.permits_search(municipality_id=2715, kind="მშენებლობის ნებართვა", date_from="01.11.2026",
                             date_to="2026-11-30", page=3, limit=2)
    assert "error" not in res, res
    assert res["total"] == 1888 and res["total_pages"] == 944 and res["has_more"]
    assert res["filters"] == {"kind_group_ids": [12505], "municipality_id": 2715, "map_client_id": 296639,
                              "date_from": "2026-11-01", "date_to": "2026-11-30"}
    it = res["items"][0]
    assert it["document_no"] == "14263353-91" and it["map_client_id"] == 296639 and it["recorded_on"].startswith("2026-11")
    assert it["url"].startswith("https://letters.ms.gov.ge/public/document-details/") and it["case_id"]
    assert 41.5 < it["lon"] < 41.8 and 41.5 < it["lat"] < 41.8 and it["map_url"]
    # the municipality's newest document numbers are looked up in the layer
    assert seen[1]["url"] == "https://api.municipal.gov.ge/ms/public/case/applications?page=0&size=30"
    assert seen[1]["body"]["data"] == {"clientIds": [2715]}
    assert _cql(seen[2]).startswith("client_document_no IN ('14263372-91','1426336729-91'")
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(seen[3]["url"]).query)
    assert q["typeNames"] == ["ms_maps_main:msm_z__uni_integration_item_letters"]
    assert q["count"] == ["2"] and q["startIndex"] == ["4"] and q["sortBy"] == ["create_time D"]
    assert q["CQL_FILTER"][0] == ("status='ACTIVE' AND universal_integration_group_id IN (12505) AND "
                                  "client_id=296639 AND create_time >= '2026-11-01T00:00:00Z' AND "
                                  "create_time < '2026-12-01T00:00:00Z'")
    # second call: the client id is remembered
    monkeypatch.setattr(municipal_api.urllib.request, "urlopen",
                        lambda req, timeout=40: (seen.append({"url": req.full_url}), _Resp(fx("wfs_empty.json")))[1])
    again = api.permits_search(municipality_id=2715)
    assert again["total"] == 0 and again["items"] == [] and len(seen) == 5


def test_permits_search_spatial_filters(monkeypatch):
    seen = _stub(monkeypatch, [fx("layers_tree.json"), fx("wfs_empty.json"), fx("search_cad.json"),
                               fx("wfs_empty.json"), fx("wfs_empty.json")])
    api = _maps()
    api.permits_search(bbox="41.60, 41.62, 41.66, 41.66", kind="12526")
    assert _cql(seen[1]) == ("status='ACTIVE' AND universal_integration_group_id IN (12526) AND "
                             "BBOX(geometry,41.62,41.6,41.66,41.66)")           # WFS 2.0: lat, lon
    res = api.permits_search(cadastral_code="05.24.04.010.001")
    cql = _cql(seen[3])
    assert cql.startswith("status='ACTIVE' AND (client_cadcode='05.24.04.010.001' OR INTERSECTS(geometry, POINT(41.63")
    assert res["filters"]["cadastral_match"].startswith("code or")
    api.permits_search(document_no="14263363*")
    assert _cql(seen[4]) == "status='ACTIVE' AND client_document_no LIKE '14263363%'"


def test_permits_search_street(monkeypatch):
    seen = _stub(monkeypatch, [fx("layers_tree.json"), fx("search_street.json"), fx("search_street.json"),
                               fx("wfs_empty.json")])
    api = _maps()
    amb = api.permits_search(street="რუსთაველის")
    assert amb["error_code"] == "ambiguous" and "რუსთაველის გას." in amb["candidates"]
    res = api.permits_search(street="რუსთაველის გას.")
    assert "error" not in res and res["filters"]["street"] == "რუსთაველის გას."
    m = re.search(r"BBOX\(geometry,([\d.]+),([\d.]+),([\d.]+),([\d.]+)\)", _cql(seen[3]))
    lat1, lon1, lat2, lon2 = map(float, m.groups())
    assert 41 < lat1 < lat2 < 42 and 44 < lon1 < lon2 < 45


def test_permits_search_validation(monkeypatch):
    seen = _stub(monkeypatch, [fx("layers_tree.json")])
    api = _maps()
    for kw in ({}, {"kind": "12505"}, {"municipality_id": -1}, {"bbox": "1,2,3"}, {"bbox": "41.66,41.62,41.60,41.66"},
               {"cadastral_code": "x"}, {"municipality_id": 2715, "limit": 101}, {"municipality_id": 2715, "page": 0},
               {"municipality_id": 2715, "date_from": "2026-02-30"}, {"document_no": "a'b"},
               {"municipality_id": 2715, "date_from": "2026-03-01", "date_to": "2026-02-01"}):
        assert api.permits_search(**kw)["error_code"] == "bad_input", kw
    assert seen == []
    bad = api.permits_search(bbox="41.60,41.62,41.66,41.66", kind="ასეთი სახე არ არსებობს")
    assert bad["error_code"] == "bad_input" and "kinds()" in bad["error"] and len(seen) == 1


def test_wfs_exception_report_is_an_error(monkeypatch):
    _stub(monkeypatch, [fx("layers_tree.json"),
                        b'<?xml version="1.0"?><ows:ExceptionReport><ows:Exception><ows:ExceptionText>'
                        b'Could not parse CQL filter</ows:ExceptionText></ows:Exception></ows:ExceptionReport>'])
    res = _maps().permits_search(bbox="41.60,41.62,41.66,41.66")
    assert res["error_code"] == "site_error" and "CQL" in res["error"]


# ── letters.ms.gov.ge ───────────────────────────────────────────

def test_applications_list_has_no_applicant_name_by_default(monkeypatch):
    seen = _stub(monkeypatch, [fx("applications_2715.json"), fx("translations.json")])
    res = _apps().list(2715, limit=3)
    assert "error" not in res and res["total"] == 27410 and res["total_pages"] == 9137 and len(res["items"]) == 3
    it = res["items"][0]
    assert it["document_no"] == "14263372-91" and it["case_id"] == 35658190 and it["registered_on"] == "2026-12-03"
    assert it["deadline"] == "2026-12-17" and it["direction"] == "application"
    assert it["categories"] == [["ქალაქგეგმარება", "მიწის ნაკვეთის საზღვრების მომზადება", "მიწის ნაკვეთის დაყოფა"]]
    assert it["applicant_type"] == "natural_person" and "applicant" not in it
    assert it["url"] == "https://letters.ms.gov.ge/public/document-details/35658190"
    assert "personal_data_warning" not in res
    _no_personal(res)
    req = seen[0]
    assert req["url"] == "https://api.municipal.gov.ge/ms/public/case/applications?page=0&size=3"
    assert req["body"] == {"data": {"clientIds": [2715]},
                           "sort": [{"direction": "DESC", "property": "registrationDate"}]}
    assert req["headers"].get("Origin") == "https://letters.ms.gov.ge"
    assert seen[1]["url"] == "https://api.municipal.gov.ge/translations/load-all"


def test_applications_list_include_personal_and_filter(monkeypatch):
    seen = _stub(monkeypatch, [fx("applications_by_number.json"), fx("translations.json")])
    res = _apps().list(2715, document_no=" 1426336394-91 ", include_personal=True)
    it = res["items"][0]
    assert it["applicant"] == {"first_name": "სახელი", "last_name": "გვარი", "match": "name_only"}
    assert res["personal_data_warning"]["agent_instruction"]
    assert it["categories"] == [["მშენებლობის ნებართვა", "ადმინისტრაციული - საქმიანი ობიექტები", "ოფისი"]]
    assert seen[0]["body"]["data"] == {"clientIds": [2715], "documentNo": "1426336394-91"}


def test_applications_validation_and_missing_labels(monkeypatch):
    seen = _stub(monkeypatch, [])
    api = _apps()
    for kw in ({"municipality_id": 0}, {"limit": 51}, {"page": 0}, {"document_no": "a b'c"}):
        assert api.list(**kw)["error_code"] == "bad_input", kw
    for kw in ({"case_id": 0}, {"case_id": "x"}, {"case_id": 5, "document_id": -1}):
        assert api.get(**kw)["error_code"] == "bad_input", kw
    assert seen == []
    _stub(monkeypatch, [fx("applications_2715.json"), (503, b""), (503, b"")])
    res = api.list(2715, limit=3)
    assert "error" not in res and res["labels_unavailable"] is True and res["items"][0]["categories"] == []


def test_case_with_answers_and_files(monkeypatch):
    seen = _stub(monkeypatch, [fx("case_29203343.json"), fx("translations.json"), fx("document_35647514.json")])
    res = _apps().get("29203343")
    assert "error" not in res and res["found"], res
    assert res["case"]["document_no"] == "14252985-06" and res["case"]["case_status"] == "CLOSED"
    assert res["case"]["registered_on"] == "2025-10-25" and res["case"]["answered"] is True
    docs = res["documents"]
    assert [d["direction"] for d in docs] == ["application", "municipal_answer", "application", "other"]
    assert docs[1]["document_no"] == "06-142535374" and docs[1]["parent_document_id"] == 29203343
    assert docs[1]["signed_file_url"] == "https://api.municipal.gov.ge/storage/download/promise/main/6944f923955e7b6ce9648617"
    assert "signed_file_url" not in docs[0] and "signed_file_url" not in docs[2]     # applicants' own PDFs
    assert docs[3]["signed_file_url"]
    d = res["document"]
    assert {(f["section"], f["label"]) for f in d["fields"]} == {
        ("მოთხოვნის შინაარსი", "მოთხოვნის ტექსტი"), ("სატიტულო ინფორმაცია", "ფუნქციური დანიშნულების სახეობა")}
    text = next(f["value"] for f in d["fields"] if f["label"] == "მოთხოვნის ტექსტი")
    assert text == "გთხოვთ გამიგრძელოთ მშენებლობის ნებართვის ვადა. ტელ: [omitted]"
    assert d["withheld"] == {"fields": 6, "files": 0}
    assert len(d["files"]) == 5 and all(f["url"].startswith("https://api.municipal.gov.ge/storage/download/promise/main/")
                                        for f in d["files"])
    order = next(f for f in d["files"] if f["label"] == "ბრძანების pdf ფაილი")
    assert order["mime"] == "application/pdf" and order["extension"] == "pdf" and order["title"] == order["label"]
    loc = d["locations"][0]
    assert loc["cadastral_code"] == "05.22.37.001" and loc["area_m2"] == 319 and loc["owners_withheld"] == 2
    assert loc["address"].startswith("ქალაქი ბათუმი") and 41.63 < loc["lon"] < 41.64
    _no_personal(res)
    assert seen[0]["url"] == "https://api.municipal.gov.ge/ms/public/case/29203343/documents"
    assert seen[0]["body"] == {"data": {}} and seen[2]["url"].endswith("/ms/public/case/29203343/document/29203343")


def test_case_include_personal(monkeypatch):
    seen = _stub(monkeypatch, [fx("case_35647514.json"), fx("translations.json"), fx("document_35647514.json")])
    res = _apps().get(35647514, document_id=35647514, include_personal=True)
    assert res["case"]["applicant"] == {"first_name": "სახელი", "last_name": "გვარი", "match": "name_only"}
    assert res["case"]["action_group"] == "მშენებლობის ნებართვის ვადის გაგრძელება" and res["case"]["building_class"] == 2
    d = res["document"]
    assert d["applicants"] == [{"first_name": "სახელი", "last_name": "გვარი", "personal_number": "00000000000",
                                "main": True, "match": "id_confirmed"}]
    labels = {f["label"] for f in d["fields"]}
    assert {"დამკვეთ(ებ)ის სახელი და გვარი", "დამკვეთ(ებ)ის პირადი ნომერი"} <= labels
    assert d["locations"][0]["owners"] == ["სახელი გვარი", "სახელი გვარი"]
    assert d["files"][0]["file_name"] == "ფაილი.pdf"
    assert res["personal_data_warning"]["en"]
    # contact details never, even with include_personal
    text = json.dumps(res, ensure_ascii=False)
    assert "person@example.invalid" not in text and "500000000" not in text and "1900-01-01" not in text
    assert "მისამართი\"" not in text and "livingPlace" not in text and d["withheld"]["fields"] == 3


def test_unknown_case_is_found_false(monkeypatch):
    _stub(monkeypatch, [(400, fx("error_invalid_case_400.json"))])
    res = _apps().get(1)
    assert res["found"] is False and "error" not in res and res["warning"]


def test_case_document_error_is_partial(monkeypatch):
    _stub(monkeypatch, [fx("case_35647514.json"), fx("translations.json"), (500, b"oops"), (500, b"oops")])
    res = _apps().get(35647514)
    assert res["found"] and res["document"] is None and res["partial"] is True
    assert res["document_error"]["error_code"] == "http_error"


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _harness import run
    run(globals())
