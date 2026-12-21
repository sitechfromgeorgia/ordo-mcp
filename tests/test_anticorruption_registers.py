"""Offline tests for anticorruption_registers_api.py.

Three Tier 1 anonymous registers — FitrAPI (fitreg.napr.gov.ge), NbePublicNoticesAPI
(nbe.gov.ge, metadata only), ComcomRegistryAPI (registry.comcom.ge) — are exercised
against synthetic fixtures under tests/fixtures/{fitr,nbe_notices,comcom_registry}/.
Vehicles are stubbed at _http (transport); no network I/O.

Run from the repo root:

    uv run python tests/test_anticorruption_registers.py
    uvx pytest -q tests/test_anticorruption_registers.py
"""

import ast
import json
import re
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import anticorruption_registers_api as ar  # noqa: E402
from anticorruption_registers_api import (  # noqa: E402
    COMCOM_BROADCAST_KIND, COMCOM_CATEGORY, COMCOM_LIC_TYPES, COMCOM_OWNERSHIP_KIND,
    COMCOM_STATUS, COMCOM_SUBTYPE, COMCOM_WARNING, FITR_LEGAL_FORMS, FITR_WARNING,
    NBE_WARNING, ComcomRegistryAPI, FitrAPI, NbePublicNoticesAPI, _PN_RE, _scrub,
)

FX = Path(__file__).resolve().parent / "fixtures"
FITR_FX = FX / "fitr"
NBE_FX = FX / "nbe_notices"
COMCOM_FX = FX / "comcom_registry"


def fx(group: Path, name: str) -> str:
    return (group / name).read_text(encoding="utf-8")


def ok(body, status=200, headers=None):
    return {"status": status, "headers": headers or {}, "body": body, "url": ""}


def mock_http(api, routes, monkeypatch):
    """Stub api._http with routes [(pred(url, method, data, kw), response)]. Returns calls."""
    calls = []

    def fake(url, method="GET", data=None, binary=False, **kw):
        calls.append({"url": url, "method": method, "data": data, "binary": binary,
                      "headers": kw.get("headers") or {}})
        for pred, response in routes:
            if pred(url, method, data, kw):
                if callable(response):
                    return response(url, method, data, kw)
                if isinstance(response, str):
                    out = ok(response)
                    out["url"] = url
                    return out
                return response
        raise AssertionError(f"unexpected HTTP {method} {url} data={data!r}")

    monkeypatch.setattr(api, "_http", fake)
    return calls


def has(part, method=None):
    def pred(url, m="GET", data=None, kw=None):
        if method is not None and m != method:
            return False
        return part in url
    return pred


def post_to(part, data_key=None, data_value=None):
    def pred(url, m="GET", data=None, kw=None):
        if m != "POST" or part not in url:
            return False
        if data_key is not None and (data or {}).get(data_key) != data_value:
            return False
        return True
    return pred


def fitr_api(routes, monkeypatch):
    api = FitrAPI(rate_limit=0)
    calls = mock_http(api, routes, monkeypatch)
    return api, calls


# ══════════════════════════════════════════════ FITR

def test_fitr_entities_parse_total_rows_and_post(monkeypatch):
    api, calls = fitr_api([(has("/fitr/fitr-pub/srch-entity"), fx(FITR_FX, "entities_page1.html"))],
                          monkeypatch)
    r = api.entities()
    assert "error" not in r and r["warning"] == FITR_WARNING
    assert r["total"] == 398 and r["page"] == 1 and r["page_size"] == 8
    assert r["last_page"] == 50 and r["has_more"] is True
    assert r["source_url"].endswith("/fitr/fitr-pub/srch-entity")
    assert r["items"][0] == {"id": "1001", "roa": "RoaEntityExample0001!",
                             "legal_number": "400000001", "name": "Example Foundation",
                             "legal_form": "არასამეწარმეო (არაკომერციული) იურ. პირი"}
    assert r["items"][1]["legal_number"] == "900000001"
    assert len(r["items"]) == 3
    assert len(calls) == 1 and calls[0]["method"] == "POST"
    assert calls[0]["data"] == {"legal_number": "", "legal_name": "", "legal_form": ""}
    assert calls[0]["headers"].get("X-Requested-With") == "XMLHttpRequest"


def test_fitr_entities_pager_and_filters(monkeypatch):
    api, calls = fitr_api([(has("srch-entity?page=2"), fx(FITR_FX, "entities_filtered_page2.html"))],
                          monkeypatch)
    r = api.entities(legal_number="400000011", legal_name="Page Two", legal_form="4", page=2)
    assert "error" not in r and r["page"] == 2 and r["total"] == 20
    assert r["last_page"] == 3 and r["has_more"] is True
    assert r["filters"] == {"legal_number": "400000011", "legal_name": "Page Two",
                            "legal_form": "4"}
    assert r["legal_form_label"] == FITR_LEGAL_FORMS["4"]
    assert [i["id"] for i in r["items"]] == ["2001", "2002"]
    call = calls[0]
    assert call["method"] == "POST" and call["url"].endswith("srch-entity?page=2")
    assert call["data"] == {"legal_number": "400000011", "legal_name": "Page Two",
                            "legal_form": "4"}
    # canonical Georgian label is accepted and converted back to the select code
    api2 = FitrAPI(rate_limit=0)
    calls2 = mock_http(api2, [(has("srch-entity"), fx(FITR_FX, "entities_page1.html"))], monkeypatch)
    r2 = api2.entities(legal_form=FITR_LEGAL_FORMS["7"])
    assert r2["filters"]["legal_form"] == "7" and calls2[0]["data"]["legal_form"] == "7"
    assert "page=" not in calls2[0]["url"]
    r3 = api2.entities(legal_form="შპს")
    assert r3["filters"]["legal_form"] == "4" and r3["legal_form_label"] == FITR_LEGAL_FORMS["4"]
    assert calls2[-1]["data"]["legal_form"] == "4"


def test_fitr_entities_validation_empty_and_layout(monkeypatch):
    api = FitrAPI(rate_limit=0)
    calls = mock_http(api, [], monkeypatch)
    for kwargs in ({"page": 0}, {"page": True}, {"page": "1"},
                   {"legal_number": "12345678901"},        # 11-digit personal number
                   {"legal_number": "12345"}, {"legal_name": "<script>"},
                   {"legal_form": "99"}):
        r = api.entities(**kwargs)
        assert "error" in r and r["error_code"] == "bad_input", kwargs
    assert calls == []
    api2, _ = fitr_api([(has("srch-entity"), fx(FITR_FX, "entities_empty.html"))], monkeypatch)
    r = api2.entities(legal_name="No Such Entity")
    assert "error" not in r and r["total"] == 0 and r["items"] == []
    assert r["last_page"] == 0 and r["has_more"] is False
    api3, _ = fitr_api([(has("srch-entity"),
                         lambda u, m, d, kw: {"error": "HTTP 404 Not Found for u",
                                              "error_code": "not_found", "status": 404})],
                       monkeypatch)
    e = api3.entities()
    assert e["error_code"] == "not_found" and e["warning"] == FITR_WARNING
    api4, _ = fitr_api([(has("srch-entity"), "<html><body>maintenance</body></html>")],
                       monkeypatch)
    e = api4.entities()
    assert e["error_code"] == "layout_changed"


def test_fitr_applications_filters_and_dates(monkeypatch):
    api, calls = fitr_api([(has("srch-app?page=2"), fx(FITR_FX, "applications_page1.html"))],
                          monkeypatch)
    r = api.applications(reg_num="ft2026000001", date_from="2026-05-08",
                         date_to="2026-05-09", page=2)
    assert "error" not in r and r["total"] == 467 and r["last_page"] == 59
    assert r["items"][0]["reg_num"] == "FT2026000001"
    assert r["items"][0]["app_id"] == "20001" and r["items"][0]["id"] == "20001"
    assert r["filters"] == {"app_id": "", "reg_num": "FT2026000001",
                            "date_from": "2026-05-08", "date_to": "2026-05-09"}
    c = calls[0]
    assert c["method"] == "POST" and "srch-app?page=2" in c["url"]
    assert c["data"] == {"app_id": "", "reg_num": "FT2026000001",
                         "start_date": "08/05/2026", "end_date": "09/05/2026"}
    api2 = FitrAPI(rate_limit=0)
    calls2 = mock_http(api2, [(has("srch-app"), fx(FITR_FX, "applications_page1.html"))], monkeypatch)
    r2 = api2.applications(app_id="20001")
    assert "page=" not in calls2[0]["url"]
    assert r2["filters"]["app_id"] == "20001" and calls2[0]["data"]["start_date"] == ""
    bad = [dict(date_from="08/05/2026"), dict(date_from="2026-02-30"),
           dict(date_from="2026-05-10", date_to="2026-05-01"),
           dict(reg_num="XX123"), dict(app_id="FT2026000001"), dict(page=0)]
    n = len(calls)
    for kw in bad:
        assert api.applications(**kw)["error_code"] == "bad_input", kw
    assert len(calls) == n


def test_fitr_entity_detail_and_invalid_roa(monkeypatch):
    api, calls = fitr_api([(has("view-entity"), fx(FITR_FX, "entity_detail.html"))], monkeypatch)
    r = api.entity("1001", "RoaTokenExample0001!")
    assert "error" not in r and r["warning"] == FITR_WARNING
    assert r["id"] == "1001" and r["name"] == "Example Foundation"
    assert r["legal_number"] == "400000001"
    assert r["legal_form"] == "არასამეწარმეო (არაკომერციული) იურ. პირი"
    assert r["applications_by_year"] == [
        {"year": 2026, "id": "20001", "roa": "AppRoaExample0001!"},
        {"year": 2025, "id": "20002", "roa": "AppRoaExample0002!"},
    ]
    assert calls[0]["url"].startswith(f"{FitrAPI.PUB}/view-entity?id=1001&roa=")
    assert len(calls) == 1                    # no automatic detail/PDF fetch
    n = len(calls)
    for args in (("abc", "RoaTokenExample0001!"), ("1001", ""), ("1001", "bad token")):
        assert api.entity(*args)["error_code"] == "bad_input"
    assert len(calls) == n
    api2, _ = fitr_api([(has("view-entity"), fx(FITR_FX, "entity_detail_empty.html"))],
                       monkeypatch)
    e = api2.entity("1001", "ExpiredToken!")
    assert e["error_code"] == "not_found" and "expired" in e["error"].lower()
    assert e["warning"] == FITR_WARNING


def test_fitr_application_detail_attachments_are_links_only(monkeypatch):
    api, calls = fitr_api([(has("view-app"), fx(FITR_FX, "app_detail.html"))], monkeypatch)
    r = api.application("20001", "RoaAppExample0001!")
    assert "error" not in r and r["warning"] == FITR_WARNING
    assert r["id"] == "20001" and r["reg_num"] == "FT2026000001"
    assert r["legal_number"] == "400000001" and r["subject"] == "Example Foundation"
    assert r["legal_form"] == "არასამეწარმეო (არაკომერციული) იურ. პირი"
    assert r["submitted_date"] == "2026-05-05"
    assert r["submitted_datetime"] == "2026-05-05T10:15:00"
    assert r["completed_date"] == "2026-09-29"
    assert r["completed_datetime"] == "2026-09-29T16:03:18"
    assert r["status"] == "სარეგისტრაციო წარმოება დასრულებულია"
    assert r["main_document"] == {
        "title": "სარეგისტრაციო წარმოება დასრულებულია",
        "url": "https://bs.napr.gov.ge/GetBlob?pid=105&bid=ExampleMainToken",
    }
    assert [s["title"] for s in r["sections"]] == [
        "წესდება და სადამფუძნებლო დოკუმენტები", "ფინანსური დეკლარაციის ბლოკი"]
    assert [a["title"] for a in r["sections"][0]["attachments"]] == ["წესდება"]  # evil link skipped
    assert [a["title"] for a in r["sections"][1]["attachments"]] == ["დანართი.01", "დანართი.02"]
    assert r["skipped_foreign_links"] == 1
    assert len(r["attachments"]) == 4         # main doc + charter + 2 annexes
    assert all(a["url"].startswith("https://bs.napr.gov.ge/GetBlob?") for a in r["attachments"])
    dump = json.dumps(r, ensure_ascii=False)
    assert "evil.example" not in dump and "Organisation.aspx" not in dump
    assert len(calls) == 1 and calls[0]["method"] == "GET" and calls[0]["binary"] is False
    # expired token on the application view too
    api2, _ = fitr_api([(has("view-app"), fx(FITR_FX, "app_detail_empty.html"))], monkeypatch)
    e = api2.application("20001", "ExpiredToken!")
    assert e["error_code"] == "not_found" and "expired" in e["error"].lower()


def test_fitr_with_text_and_attachment_text_only_on_request(monkeypatch):
    fake_pdf = types.SimpleNamespace(
        extract_pdf_text=lambda data, max_pages=None: {
            "text": "synthetic document text", "pages": 2, "pages_extracted": 2,
            "scanned": False, "legacy_font_fixed": False})
    monkeypatch.setitem(sys.modules, "pdf_text", fake_pdf)
    pdf_bytes = b"%PDF-1.4\n% synthetic\n"
    api, calls = fitr_api([
        (has("view-app"), fx(FITR_FX, "app_detail.html")),
        (has("bs.napr.gov.ge/GetBlob"), lambda u, m, d, kw: {
            "status": 200, "headers": {"Content-Type": "application/pdf"},
            "body": pdf_bytes, "url": u}),
    ], monkeypatch)
    r = api.application("20001", "RoaAppExample0001!", with_text=True)
    assert "error" not in r and r["main_document"]["text"] == "synthetic document text"
    assert r["main_document"]["pages"] == 2
    assert [c["url"] for c in calls if "bs.napr.gov.ge" in c["url"]] == [
        "https://bs.napr.gov.ge/GetBlob?pid=105&bid=ExampleMainToken"]
    assert not [c for c in calls if "ExampleAnnex" in c["url"]]   # annexes never auto-fetched
    blob_call = [c for c in calls if "bs.napr.gov.ge" in c["url"]][0]
    assert blob_call["binary"] is True and blob_call["headers"].get("Accept", "").startswith(
        "application/pdf")
    # explicit single attachment helper; foreign host is refused without a request
    n = len(calls)
    t = api.attachment_text("https://bs.napr.gov.ge/GetBlob?pid=105&bid=ExampleAnnex01Token")
    assert t["text"] == "synthetic document text" and t["warning"] == FITR_WARNING
    e = api.attachment_text("https://evil.example/GetBlob?pid=1&bid=x")
    assert e["error_code"] == "bad_input" and len(calls) == n + 1
    # entity with_text explicitly follows the first application
    api2, calls2 = fitr_api([
        (has("view-entity"), fx(FITR_FX, "entity_detail.html")),
        (has("view-app"), fx(FITR_FX, "app_detail.html")),
        (has("bs.napr.gov.ge/GetBlob"), lambda u, m, d, kw: {
            "status": 200, "headers": {}, "body": pdf_bytes, "url": u}),
    ], monkeypatch)
    ent = api2.entity("1001", "RoaTokenExample0001!", with_text=True)
    assert ent["first_application"]["main_document"]["text"] == "synthetic document text"
    assert any("view-app" in c["url"] for c in calls2)
    # default entity() never fetches application/PDF
    api3, calls3 = fitr_api([(has("view-entity"), fx(FITR_FX, "entity_detail.html"))], monkeypatch)
    api3.entity("1001", "RoaTokenExample0001!")
    assert len(calls3) == 1 and calls3[0]["binary"] is False


def test_fitr_detail_layout_changed(monkeypatch):
    api, _ = fitr_api([(has("view-entity"),
                        "<div class=\"stmt-content\"><div class=\"statement-show\"></div></div>")],
                      monkeypatch)
    assert api.entity("1001", "RoaTokenExample0001!")["error_code"] == "layout_changed"
    api2, _ = fitr_api([(has("view-app"),
                         "<div class=\"stmt-content\"><div class=\"statement-show\"></div></div>")],
                       monkeypatch)
    assert api2.application("20001", "RoaAppExample0001!")["error_code"] == "layout_changed"


# ══════════════════════════════════════════════ NBE

def test_nbe_publications_parse_metadata_and_pdf_host_lock(monkeypatch):
    api = NbePublicNoticesAPI(rate_limit=0)
    calls = mock_http(api, [(has("/publications"), fx(NBE_FX, "page1.html"))], monkeypatch)
    r = api.publications()
    assert "error" not in r and r["warning"] == NBE_WARNING
    assert r["total"] == 6888 and r["page"] == 1 and r["last_page"] == 689
    assert r["per_page"] == 10 and r["metadata_only"] is True
    assert r["source_url"] == "https://nbe.gov.ge/publications?id=63&locale=ka&page=1"
    assert r["items"][0] == {
        "person_name": "Example Person",
        "info": "წინადადება გადაწყვეტილების შესრულების შესახებ : Example Person",
        "date": "2026-12-21",
        "pdf_url": "https://api.nbe.gov.ge/api/nbe-pub-files/500001",
    }
    assert r["items"][1]["pdf_url"].endswith("/500002")
    assert r["items"][2]["pdf_url"] is None
    assert "personal number" in r["pdf_policy"].lower()
    assert "never" in r["pdf_policy"].lower()
    assert len(calls) == 1 and calls[0]["binary"] is False
    assert "api.nbe.gov.ge" not in calls[0]["url"]


def test_nbe_page2_validation_and_past_end(monkeypatch):
    api = NbePublicNoticesAPI(rate_limit=0)
    calls = mock_http(api, [(has("/publications"), fx(NBE_FX, "page2.html"))], monkeypatch)
    r = api.publications(page=2, locale="en", id=63)
    assert "error" not in r and r["page"] == 2
    assert "id=63&locale=en&page=2" in calls[0]["url"]
    assert [i["person_name"] for i in r["items"]] == ["Second Page Person"]
    api2 = NbePublicNoticesAPI(rate_limit=0)
    c2 = mock_http(api2, [(has("/publications"), fx(NBE_FX, "page1.html"))], monkeypatch)
    for kwargs in ({"page": 0}, {"page": True}, {"page": "1"},
                   {"locale": "k1"}, {"id": 0}, {"id": True}):
        assert api2.publications(**kwargs)["error_code"] == "bad_input", kwargs
    assert c2 == []
    e = api2.publications(page=700)
    assert e["error_code"] == "bad_input" and "beyond the last page (689)" in e["error"]


def test_nbe_layout_blocked_and_http_errors(monkeypatch):
    api = NbePublicNoticesAPI(rate_limit=0)
    for name, code in (("missing_next.html", "layout_changed"),
                       ("missing_publications.html", "layout_changed"),
                       ("error_200.html", "blocked")):
        a = NbePublicNoticesAPI(rate_limit=0)
        mock_http(a, [(has("/publications"), fx(NBE_FX, name))], monkeypatch)
        r = a.publications()
        assert "error" in r and r["error_code"] == code and r["warning"] == NBE_WARNING, name
    a = NbePublicNoticesAPI(rate_limit=0)
    mock_http(a, [(has("/publications"),
                   '<script id="__NEXT_DATA__">{not json</script>')], monkeypatch)
    assert a.publications()["error_code"] == "layout_changed"
    b = NbePublicNoticesAPI(rate_limit=0)
    mock_http(b, [(has("/publications"), lambda u, m, d, kw: {
        "error": "HTTP 500 Internal Server Error for u", "error_code": "http_error",
        "status": 500})], monkeypatch)
    e = b.publications()
    assert e["error_code"] == "http_error" and e["warning"] == NBE_WARNING


# ══════════════════════════════════════════════ ComCom

def test_comcom_licences_parse_rows_decision_and_no_org_links(monkeypatch):
    api = ComcomRegistryAPI(rate_limit=0)
    calls = mock_http(api, [(has("/Licenses.aspx?LicTypeID=0"),
                             fx(COMCOM_FX, "licenses_page1.html"))], monkeypatch)
    r = api.licences()
    assert "error" not in r and r["warning"] == COMCOM_WARNING
    assert r["total"] == 9 and r["page"] == 1 and r["page_size"] == 3
    assert r["last_page"] == 3 and r["has_more"] is True
    assert r["source_url"] == "https://registry.comcom.ge/Licenses.aspx?LicTypeID=0"
    assert r["lic_type"] == "all" and r["lic_type_id"] == 0
    first = r["items"][0]
    assert first["lic_no"] == "B001" and first["lic_type"] == "მაუწყებლობა (B)"
    assert first["broadcast_kind"] == "ტელემაუწყებლობა"
    assert first["ownership_kind"] == "კერძო" and first["subtype"] == "საერთო მაუწყებლობა"
    assert first["holder"] == "შპს მაგალითი მაუწყებელი"
    assert first["issue_date"] == "2026-12-31" and first["valid_until"] == "2031-12-31"
    assert first["decision"] == "2026-12-10(გ-26-6/001)"
    assert first["decision_date"] == "2026-12-10" and first["decision_no"] == "გ-26-6/001"
    assert first["decision_url"] == (
        "https://www.comcom.ge/ge/legal-acts/solutions/2026--26-6-001.page")
    assert first["status"] == "მოქმედი"
    items_dump = json.dumps(r["items"], ensure_ascii=False)
    assert "Organisation.aspx" not in items_dump and "OrgID" not in items_dump
    assert "9001" not in items_dump and "Organisation.aspx?" not in json.dumps(
        r, ensure_ascii=False)
    assert len(calls) == 1 and calls[0]["method"] == "GET"
    assert "Organisation.aspx" not in calls[0]["url"]
    # lic_type accepts names and numbers
    a2 = ComcomRegistryAPI(rate_limit=0)
    c2 = mock_http(a2, [(has("/Licenses.aspx?LicTypeID=1"),
                         fx(COMCOM_FX, "licenses_page1.html"))], monkeypatch)
    r2 = a2.licences(lic_type="broadcaster")
    assert r2["lic_type"] == "broadcaster" and r2["lic_type_id"] == 1
    assert c2[0]["url"].endswith("LicTypeID=1")
    # validation
    n = len(c2)
    for kwargs in ({"page": 0}, {"page": True}, {"lic_type": "radio"},
                   {"filters": {"bogus": "x"}}, {"filters": {"status": "unknown"}},
                   {"filters": "status=1"}):
        assert a2.licences(**kwargs)["error_code"] == "bad_input", kwargs
    assert len(c2) == n


def test_comcom_licences_postback_page2_and_past_end(monkeypatch):
    api = ComcomRegistryAPI(rate_limit=0)
    calls = mock_http(api, [
        (has("/Licenses.aspx?LicTypeID=0", method="GET"), fx(COMCOM_FX, "licenses_page1.html")),
        (has("/Licenses.aspx?LicTypeID=0"), fx(COMCOM_FX, "licenses_page2.html")),
    ], monkeypatch)
    r = api.licences(page=2)
    assert "error" not in r and r["page"] == 2 and r["items"][0]["lic_no"] == "B004"
    assert [i["lic_no"] for i in r["items"]] == ["B004", "B005", "B006"]
    assert r["page_size"] == 3 and r["total"] == 9 and r["last_page"] == 3
    assert len(calls) == 2
    assert calls[0]["method"] == "GET" and calls[1]["method"] == "POST"
    post = calls[1]["data"]
    assert post["__EVENTTARGET"] == "ctl00$MainContent$dgvLics"
    assert post["__EVENTARGUMENT"] == "Page$2"
    assert post["__VIEWSTATE"] == "SYNTHETIC_VIEWSTATE_PAGE1"
    assert post["__EVENTVALIDATION"] == "SYNTHETIC_EVENT_VALIDATION_PAGE1"
    assert post["ctl00$MainContent$ddlStatus"] == "1"
    assert post["ctl00$MainContent$cbxShowPages"] == "on"
    assert post["ctl00$MainContent$tbxOrgNameSearch"] == ""
    # page past the last page: one GET, no postback
    api2 = ComcomRegistryAPI(rate_limit=0)
    c2 = mock_http(api2, [(has("/Licenses.aspx"), fx(COMCOM_FX, "licenses_page1.html"))],
                  monkeypatch)
    e = api2.licences(page=4)
    assert e["error_code"] == "bad_input" and "beyond the last page (3)" in e["error"]
    assert len(c2) == 1 and c2[0]["method"] == "GET"


def test_comcom_filters_btnFilter_and_optional_taxcode_columns(monkeypatch):
    api = ComcomRegistryAPI(rate_limit=0)
    calls = mock_http(api, [
        (post_to("/Licenses.aspx", "ctl00$MainContent$btnFilter", "ფილტრი"),
         fx(COMCOM_FX, "licenses_filtered_cancelled.html")),
        (has("/Licenses.aspx"), fx(COMCOM_FX, "licenses_page1.html")),
    ], monkeypatch)
    r = api.licences(lic_type="all", page=1, filters={"status": "cancelled"})
    assert "error" not in r and r["filters"] == {"status": "cancelled"}
    assert r["total"] == 2 and len(r["items"]) == 2 and r["has_more"] is False
    first = r["items"][0]
    assert first["lic_no"] == "B090" and first["status"] == "გაუქმებული"
    assert first["tax_code"] == "400000001" and first["subject"] == "სამაუწყებლო საქმიანობა"
    assert first["decision_date"] == "2026-01-15" and first["decision_no"] == "გ-26-6/090"
    assert first["holder"] == "შპს მაგალითი გაუქმებული"
    assert len(calls) == 2 and calls[0]["method"] == "GET"
    post = calls[1]["data"]
    assert calls[1]["method"] == "POST"
    assert post["ctl00$MainContent$ddlStatus"] == "2"
    assert post["ctl00$MainContent$btnFilter"] == "ფილტრი"
    assert post["__VIEWSTATE"] == "SYNTHETIC_VIEWSTATE_PAGE1"
    assert post["ctl00$MainContent$cbxShowPages"] == "on"
    # "status": "all" must override the form's default status=1 (მოქმედი) with explicit 0
    api2 = ComcomRegistryAPI(rate_limit=0)
    c2 = mock_http(api2, [
        (post_to("/Licenses.aspx", "ctl00$MainContent$btnFilter", "ფილტრი"),
         fx(COMCOM_FX, "licenses_filtered_cancelled.html")),
        (has("/Licenses.aspx"), fx(COMCOM_FX, "licenses_page1.html")),
    ], monkeypatch)
    r_all = api2.licences(filters={"status": "all"})
    assert r_all["filters"] == {"status": "all"}
    assert c2[1]["data"]["ctl00$MainContent$ddlStatus"] == "0"
    assert "Organisation.aspx?" not in json.dumps(r, ensure_ascii=False)
    assert "Organisation.aspx" not in json.dumps(r["items"], ensure_ascii=False)


def test_comcom_seizures_parse_and_page_bounds(monkeypatch):
    api = ComcomRegistryAPI(rate_limit=0)
    calls = mock_http(api, [(has("/Juridical/Incasos.aspx"),
                             fx(COMCOM_FX, "incasos_page1.html"))], monkeypatch)
    r = api.seizures()
    assert "error" not in r and r["warning"] == COMCOM_WARNING
    assert r["total"] == 3 and r["page"] == 1 and r["page_size"] == 3
    assert r["last_page"] == 1 and r["has_more"] is False
    assert r["items"][0] == {
        "company": "ტვ მაგალითი",
        "prohibition": "აეკრძალოს ტვ მაგალითს ლიცენზიის ნებისმიერი ფორმით გასხვისება მესამე პირზე",
        "date": "2026-09-23",
        "applicant": "მაგალითი საავტორო ასოციაცია",
        "letter_no": "შ-26-6/0001",
        "letter_date": "2026-09-29",
        "status": "მოეხსნა",
    }
    assert r["items"][1]["applicant"] == "ნინო მაგალითაძე"
    assert r["items"][1]["status"] == "" and r["items"][1]["date"] == "2025-12-02"
    assert r["items"][2]["status"] == "მოქმედი"
    assert len(calls) == 1 and calls[0]["method"] == "GET"
    # page 2 beyond the single page -> one GET, no postback
    api2 = ComcomRegistryAPI(rate_limit=0)
    c2 = mock_http(api2, [(has("Incasos"), fx(COMCOM_FX, "incasos_page1.html"))], monkeypatch)
    e = api2.seizures(page=2)
    assert e["error_code"] == "bad_input" and "beyond the last page (1)" in e["error"]
    assert len(c2) == 1 and c2[0]["method"] == "GET"


def test_comcom_empty_layout_compromised_and_optional_tabs(monkeypatch):
    api = ComcomRegistryAPI(rate_limit=0)
    mock_http(api, [(has("/Licenses.aspx"), fx(COMCOM_FX, "licenses_empty.html"))], monkeypatch)
    r = api.licences(lic_type="numbering")
    assert "error" not in r and r["items"] == [] and r["total"] == 0
    assert r["last_page"] == 0 and r["has_more"] is False and r["page"] == 1
    api2 = ComcomRegistryAPI(rate_limit=0)
    mock_http(api2, [(has("/Licenses.aspx"), fx(COMCOM_FX, "licenses_layout_changed.html"))],
              monkeypatch)
    assert api2.licences()["error_code"] == "layout_changed"
    # compromised spam marker on any page -> blocked_compromised, never parsed
    spam = fx(COMCOM_FX, "compromised_spam.html")
    for method_call, path in (
        (lambda a: a.licences(), "/Licenses.aspx"),
        (lambda a: a.seizures(), "/Juridical/Incasos.aspx"),
        (lambda a: a.permissions(), "/Permissions.aspx"),
        (lambda a: a.authorizations(kind="ec"), "/ECAuthorizations.aspx"),
        (lambda a: a.authorizations(kind="ba"), "/BAuthorizations.aspx"),
        (lambda a: a.authorizations(kind="av"), "/AvAuthorizations.aspx"),
        (lambda a: a.authorizations(kind="vc"), "/VcAuthorizations.aspx"),
        (lambda a: a.licence_operations(), "/LicOperations.aspx"),
    ):
        a = ComcomRegistryAPI(rate_limit=0)
        calls = mock_http(a, [(has(path), spam)], monkeypatch)
        e = method_call(a)
        assert e["error_code"] == "blocked_compromised", path
        assert e["warning"] == COMCOM_WARNING and "compromised" in e["error"].lower()
        assert len(calls) == 1
    # optional tabs return layout_changed (not parsed) if they ever serve non-spam HTML
    a3 = ComcomRegistryAPI(rate_limit=0)
    mock_http(a3, [(has("/Permissions.aspx"), "<html><body>synthetic non-compromised</body></html>")],
              monkeypatch)
    assert a3.permissions()["error_code"] == "layout_changed"
    a4 = ComcomRegistryAPI(rate_limit=0)
    c4 = mock_http(a4, [], monkeypatch)
    assert a4.authorizations(kind="xx")["error_code"] == "bad_input"
    assert a4.permissions(kind="xx")["error_code"] == "bad_input"
    assert c4 == []


def test_comcom_organisation_blacklist_and_source_guard(monkeypatch):
    api = ComcomRegistryAPI(rate_limit=0)
    url = "https://registry.comcom.ge/Organisation.aspx?OrgID=9001"
    refused = api._guard_url(url)
    assert refused and refused["error_code"] == "blocked_compromised"
    assert api._guard_url("https://registry.comcom.ge/Licenses.aspx?LicTypeID=0") is None
    assert "organisation.aspx" in ComcomRegistryAPI.FORBIDDEN_PATH_FRAGMENTS

    class Boom:
        def open(self, *a, **k):
            raise AssertionError("Organisation.aspx must never reach the opener")

    api2 = ComcomRegistryAPI(rate_limit=0)
    api2._opener = Boom()
    r = api2._http(url)
    assert r["error_code"] == "blocked_compromised" and "refused" in r["error"].lower()
    # every method's requests avoid it, even though fixtures contain holder links to it
    calls = []
    api3 = ComcomRegistryAPI(rate_limit=0)

    def fake(url, method="GET", data=None, binary=False, **kw):
        calls.append(url)
        if "Incasos" in url:
            body = fx(COMCOM_FX, "incasos_page1.html")
        elif "LicTypeID" in url:
            body = fx(COMCOM_FX, "licenses_page1.html")
        else:
            raise AssertionError(f"unexpected {url}")
        return ok(body)

    monkeypatch.setattr(api3, "_http", fake)
    api3.licences()
    api3.seizures()
    assert calls and all("organisation.aspx" not in u.lower() for u in calls)
    src = Path(ar.__file__).read_text(encoding="utf-8")
    assert re.search(r"Organisation\.aspx\?", src, re.I) is None
    # no code string builds that URL (AST constants, excluding nothing — docstrings too)
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert "organisation.aspx?" not in node.value.lower()


def test_comcom_cache_metadata_and_pacing():
    api = ComcomRegistryAPI(rate_limit=0)
    calls = []
    body = fx(COMCOM_FX, "licenses_page1.html")

    def fake(url, method="GET", data=None, binary=False, **kw):
        calls.append(url)
        return ok(body)

    api._http = fake
    r1 = api.licences()
    r2 = api.licences()
    assert r1 is r2 and len(calls) == 1
    assert ComcomRegistryAPI.CACHE_TTL == 600
    default = ComcomRegistryAPI()
    assert default.rate_limit == 1.5 and default.info()["pacing_seconds"] == 1.5
    assert "404" in ComcomRegistryAPI.ROBOTS and "Organisation.aspx" in ComcomRegistryAPI.ROBOTS


# ══════════════════════════════════════════════ shared privacy / metadata / fixtures

def test_privacy_scrub_helpers_and_all_three_wrappers(monkeypatch):
    assert _scrub("id 010-010-000-01 x") == "id [withheld] x"
    assert _scrub(["12345678901", {"k": "a 0100 1000 001"}]) == [
        "[withheld]", {"k": "a [withheld]"}]
    assert _scrub(12345678901) == 12345678901          # numbers other than strings unchanged
    pn_cont = "01001000001"
    pn_group = "010-010-000-01"

    # FITR: detail field scrubbed
    raw = fx(FITR_FX, "app_detail.html").replace("Example Foundation",
                                                 f"Example {pn_cont} Foundation")
    api, _ = fitr_api([(has("view-app"), raw)], monkeypatch)
    r = api.application("20001", "RoaAppExample0001!")
    dump = json.dumps(r, ensure_ascii=False)
    assert "01001000001" not in dump and "[withheld]" in r["subject"]
    assert not _PN_RE.search(dump)

    # NBE: personName and info scrubbed
    nraw = fx(NBE_FX, "page1.html").replace("Example Person", f"Example {pn_group} Person")
    nbe = NbePublicNoticesAPI(rate_limit=0)
    mock_http(nbe, [(has("/publications"), nraw)], monkeypatch)
    nr = nbe.publications()
    ndump = json.dumps(nr, ensure_ascii=False)
    assert "[withheld]" in nr["items"][0]["person_name"]
    assert not _PN_RE.search(ndump)

    # ComCom: seizure applicant text scrubbed
    craw = fx(COMCOM_FX, "incasos_page1.html").replace(
        "ნინო მაგალითაძე", f"ნინო {pn_group} მაგალითაძე")
    cc = ComcomRegistryAPI(rate_limit=0)
    mock_http(cc, [(has("Incasos"), craw)], monkeypatch)
    cr = cc.seizures()
    cdump = json.dumps(cr, ensure_ascii=False)
    assert "[withheld]" in cr["items"][1]["applicant"]
    assert not _PN_RE.search(cdump)
    assert not _PN_RE.search(json.dumps(r, ensure_ascii=False))


def test_robots_pacing_metadata_and_warnings():
    f = FitrAPI()
    n = NbePublicNoticesAPI()
    c = ComcomRegistryAPI()
    for api, cls in ((f, FitrAPI), (n, NbePublicNoticesAPI), (c, ComcomRegistryAPI)):
        assert api.rate_limit == 1.5 and cls.MIN_INTERVAL == 1.5
        info = api.info()
        assert info["class"] == cls.__name__ and info["pacing_seconds"] == 1.5
        assert info["access"] == cls.ACCESS and info["robots"] == cls.ROBOTS
        assert isinstance(info["robots"], str) and info["robots"]
    assert "no directives" in FitrAPI.ROBOTS and "HTTP 200" in FitrAPI.ROBOTS
    assert FitrAPI.PAGE_SIZE == 8
    assert "no directives" in NbePublicNoticesAPI.ROBOTS
    assert NbePublicNoticesAPI.PAGE_SIZE == 10
    assert "404" in ComcomRegistryAPI.ROBOTS and "Organisation.aspx" in ComcomRegistryAPI.ROBOTS
    assert FITR_LEGAL_FORMS == {
        "1": "ინდივიდუალური მეწარმე",
        "2": "სოლიდარული პასუხისმგებლობის საზოგადოება",
        "3": "კოოპერატივი",
        "4": "შეზღუდული პასუხისმგებლობის საზოგადოება",
        "5": "სააქციო საზოგადოება",
        "6": "კომანდიტური საზოგადოება",
        "7": "არასამეწარმეო (არაკომერციული) იურ. პირი",
        "17": "სხვა",
    }
    assert COMCOM_LIC_TYPES["broadcaster"] == 1 and COMCOM_LIC_TYPES["numbering"] == 3
    assert COMCOM_STATUS["active"] == "1" and COMCOM_STATUS["cancelled"] == "2"
    assert COMCOM_BROADCAST_KIND["radio"] == "4" and COMCOM_BROADCAST_KIND["tv"] == "5"
    assert COMCOM_OWNERSHIP_KIND["private"] == "6" and COMCOM_OWNERSHIP_KIND["community"] == "7"
    assert COMCOM_SUBTYPE["general"] == "1" and COMCOM_CATEGORY["numbering"] == "3"
    for w in (FITR_WARNING, NBE_WARNING, COMCOM_WARNING):
        assert set(("ka", "en", "agent_instruction")) <= set(w)
        assert all(isinstance(v, str) and v for v in w.values())
    low = NBE_WARNING["en"].lower()
    assert "metadata only" in low and "personal data" in low
    assert "proof of debt" in low and "crime" in low and "never downloaded" in low
    assert "founding" in FITR_WARNING["en"].lower() and "personal data" in FITR_WARNING["en"].lower()
    assert "compromised" in COMCOM_WARNING["en"].lower()


def test_fixtures_are_sanitized_and_have_synthetic_ids():
    for folder in (FITR_FX, NBE_FX, COMCOM_FX):
        files = sorted(p for p in folder.iterdir() if p.is_file())
        assert files, folder
        for p in files:
            text = p.read_text(encoding="utf-8")
            assert not _PN_RE.search(text), (p.name, "contains an 11-digit personal number")
            assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text), (p.name, "contains an e-mail")
    combined = "".join(p.read_text(encoding="utf-8") for p in FITR_FX.iterdir()) + \
        "".join(p.read_text(encoding="utf-8") for p in COMCOM_FX.iterdir())
    assert "400000001" in combined and "900000001" in combined
    assert "Organisation.aspx?OrgID=" in fx(COMCOM_FX, "licenses_page1.html")
    assert "conivip" in fx(COMCOM_FX, "compromised_spam.html").lower()
    assert "Cloudflare Edge" in fx(COMCOM_FX, "compromised_spam.html")


if __name__ == "__main__":
    from _harness import run
    run(globals())
