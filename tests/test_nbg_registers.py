"""Offline tests for nbg_registers_api.py (National Bank of Georgia public registers).

Every test feeds a synthetic fixture (tests/fixtures/nbg/) or an inline stub through the
transport (`NbgRegistersAPI._http`) — no network I/O. Run from the repo root:

    uv run python tests/test_nbg_registers.py
    uvx pytest -q tests/test_nbg_registers.py

Fixtures are synthetic: invented names, company codes (9 digits) and file paths, with the
live JSON/XLSX structure kept. No real personal numbers, directors or company data.
"""

import json
import sys
import urllib.error
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import nbg_registers_api as nr  # noqa: E402
from nbg_registers_api import (NbgRegistersAPI, WARNING, extract_next_props,  # noqa: E402
                               parse_xlsx_bytes)

FX = Path(__file__).resolve().parent / "fixtures" / "nbg"

BANKS_URL = "https://nbg.gov.ge/en/licensed-commercial-banks"
MICRO_URL = "https://nbg.gov.ge/en/licensed-microbanks"
PSP_URL = "https://nbg.gov.ge/en/payment-system/providers"
SEC_URL = "https://nbg.gov.ge/en/supervision/securities-market-supervision"
NB_EN_URL = "https://nbg.gov.ge/en/page/non-bank-institutions"
NB_KA_URL = "https://nbg.gov.ge/page/sakartveloshi-registrirebuli-arasabanko-datsesebulebebi"


def fx(name: str) -> str:
    return (FX / name).read_text(encoding="utf-8")


def fxb(name: str) -> bytes:
    return (FX / name).read_bytes()


def ok(body, status=200, headers=None):
    return {"status": status, "headers": headers or {}, "body": body}


def page_result(url, name, status=200):
    return ok(fx(name), status)


def api_with(monkeypatch, routes):
    """Fresh NbgRegistersAPI whose _http is a routed stub; returns (api, calls)."""
    api = NbgRegistersAPI(rate_limit=0)
    calls = []

    def fake(url, method="GET", **kw):
        calls.append({"url": url, "method": method, **kw})
        for pred, resp in routes:
            if pred(url, method):
                return resp(url, method, **kw) if callable(resp) else resp
        raise AssertionError(f"unexpected request {method} {url}")

    monkeypatch.setattr(api, "_http", fake)
    return api, calls


def has(substr):
    return lambda url, method="GET": substr in url


# ── organization registers (banks / microbanks / securities) ───

def test_licensed_banks_parse_skips_blank_title_and_keeps_published_false(monkeypatch):
    api, calls = api_with(monkeypatch, [
        (has("/en/licensed-commercial-banks"), lambda u, m, **kw: page_result(u, "banks_next.html")),
    ])
    res = api.licensed_banks()
    assert "error" not in res and res["warning"] == WARNING
    assert res["total"] == 2 and res["reported_records"] == 3
    assert res["skipped_count"] == 1 and res["skipped"][0]["reason"] == "blank title"
    assert res["skipped"][0]["id"] == "3" and "data-quality" in res["data_note"]
    assert res["source_url"] == BANKS_URL and res["page_title"] == "Licensed Commercial Banks"
    assert res["language"] == "en" and res["retrieved_at"].endswith("+00:00")
    titles = [i["title"] for i in res["items"]]
    assert titles == ["JSC Example Bank", "JSC Pave Sample Bank"]
    assert all(t.strip() for t in titles)
    first = res["items"][0]
    assert first["license_number"] == "N 001" and first["number"] == "N 001"
    assert first["release_date"] == "2026-01-05" and first["date"] == "2026-01-05"
    assert first["website"] == "https://example-bank.example/"
    assert first["published_in_source"] is False          # published:false yet displayed
    assert first["kind"] == "public_register" and first["authority_level"] == 1
    assert first["doc_type"] == "licensed_commercial_bank"
    assert len(calls) == 1 and calls[0]["url"] == BANKS_URL


def test_microbanks_parse_and_cache_per_instance(monkeypatch):
    api, calls = api_with(monkeypatch, [
        (has("/en/licensed-microbanks"), lambda u, m, **kw: page_result(u, "microbanks_next.html")),
    ])
    res = api.licensed_microbanks()
    assert "error" not in res and res["total"] == 2 and res["skipped_count"] == 0
    assert res["items"][0]["title"] == 'JSC Microbank "ALPHA Sample"'
    assert res["items"][0]["license_number"] == "N 52"
    assert res["items"][0]["release_date"] == "2025-02-12"
    assert res["items"][1]["license_number"] == "N 472"
    assert all(i["doc_type"] == "licensed_microbank" for i in res["items"])
    again = api.licensed_microbanks()
    assert again is res and len(calls) == 1   # 1 h per-instance cache


def test_securities_participants_parse(monkeypatch):
    api, _ = api_with(monkeypatch, [
        (has("/en/supervision/securities-market-supervision"),
         lambda u, m, **kw: page_result(u, "securities_next.html")),
    ])
    res = api.securities_participants()
    assert "error" not in res and res["total"] == 3 and res["skipped_count"] == 0
    first = res["items"][0]
    assert first["title"] == "Example Broker LLC"
    assert first["license_or_order_number"] == "Decree N4 of the Example Vice President"
    assert first["number"] == "Decree N4 of the Example Vice President"
    assert first["identification_code"] == "100000010"
    assert first["contact_info"] == "+995 500 000 001; broker@example-sec.example"
    assert first["release_date"] == "2026-03-20"
    assert first["doc_type"] == "securities_market_participant"
    second = res["items"][1]
    assert second["website"] == "https://sample-sec.example/"
    assert second["license_type"] == "Brokerage"
    assert second["public_securities_type"] == "Public"
    assert second["securities_identification_number"] == "XS0000000001"
    assert res["items"][2]["number"] == "# 342; # 21"


def test_extract_next_props_and_structure_errors(monkeypatch):
    props = extract_next_props(fx("banks_next.html"))
    assert isinstance(props["organizations"], list)
    for body, needle in (
        ("<html><body>maintenance</body></html>", "no __NEXT_DATA__"),
        ('<script id="__NEXT_DATA__">{not json</script>', "not valid JSON"),
        ('<script id="__NEXT_DATA__">{"props":{}}</script>', "pageProps"),
        ('<script id="__NEXT_DATA__">{"props":{"initialProps":{"pageProps":{"x":1}}}}</script>',
         "organizations missing"),
    ):
        api, _ = api_with(monkeypatch, [(has("/en/licensed-commercial-banks"),
                                         lambda u, m, b=body, **kw: ok(b))])
        res = api.licensed_banks()
        assert "error" in res and needle in res["error"] and res["warning"] == WARNING
        assert res.get("source_url") == BANKS_URL
    all_blank = ('<script id="__NEXT_DATA__">{"props":{"initialProps":{"pageProps":'
                 '{"organizations":[{"id":1,"title":" "},{"id":2,"title":""}]}}}}</script>')
    api, _ = api_with(monkeypatch, [(has("/en/licensed-commercial-banks"),
                                     lambda u, m, **kw: ok(all_blank))])
    res = api.licensed_banks()
    assert "error" in res and "none has a title" in res["error"]


# ── payment service providers ───────────────────────────────────

def test_payment_providers_parse_rows_files_and_dirty_row(monkeypatch):
    api, _ = api_with(monkeypatch, [
        (has("/en/payment-system/providers"), lambda u, m, **kw: page_result(u, "payment_providers_next.html")),
    ])
    res = api.payment_providers()
    assert "error" not in res and res["total"] == 3 and res["reported_rows"] == 4
    assert res["skipped_count"] == 1 and res["skipped"] == [{"row": 4, "reason": "blank name"}]
    assert res["page_title"] == "Payment service providers"
    assert all(i["title"] for i in res["items"])
    first, second, third = res["items"]
    assert first["id"] == "0001-9004" and first["title"] == '"Example Pay"'
    assert first["legal_form"] == "LLC" and first["identification_code"] == "100000001"
    assert first["date"] == "2012-12-12" and first["date_as_published"] == "12/12/2012"
    assert first["director"] == "Nino Exampleadze"
    assert first["doc_type"] == "payment_service_provider"
    assert second["date"] == "2026-06-02"
    assert third["id"] == "0004-9004" and third["director"] is None   # ragged row tolerated
    assert res["skipped_count"] == 1 and "data-quality" in res["data_note"]

    files = res["files"]
    assert [f["kind"] for f in files] == ["registered", "canceled", "liquidated", "agents"]
    assert files[0]["title"] == "Registered" and files[0]["format"] == "xlsx"
    assert files[0]["url"].startswith("https://nbg.gov.ge/fm/")
    assert urllib.parse.unquote(files[0]["url"]).endswith("list-of-psps-eng-010126.xlsx")
    assert files[3]["title"] == "agents"      # no title key in the source for agents


def test_payment_providers_header_change_is_structured_error(monkeypatch):
    bad = ('<script id="__NEXT_DATA__">{"props":{"initialProps":{"pageProps":'
           '{"content":{},"dataset":[["Reg No","Provider","Legal Form","Code","Date","Director"],'
           '["0001","X","LLC","100000001","01/01/2020","A"]]}}}}</script>')
    api, _ = api_with(monkeypatch, [(has("/en/payment-system/providers"),
                                     lambda u, m, **kw: ok(bad))])
    res = api.payment_providers()
    assert "error" in res and "header lacks" in res["error"]
    assert "registration_number" in res["error"] and res["warning"] == WARNING


# ── non-bank register file links ────────────────────────────────

def test_nonbank_files_extraction_categories_and_dedupe(monkeypatch):
    api, _ = api_with(monkeypatch, [
        (has("/en/page/non-bank-institutions"), lambda u, m, **kw: page_result(u, "nonbank_en_next.html")),
    ])
    res = api.nonbank_register_files(language="en")
    assert "error" not in res and res["total"] == 4 and res["skipped_count"] == 0
    assert res["formats"] == {"xlsx": 2, "xls": 2}
    assert res["source_url"] == NB_EN_URL and res["language"] == "en"
    by_cat = {i["category"]: i for i in res["items"]}
    assert set(by_cat) == {"microfinance", "loan_issuing_entities", "currency_exchange", "credit_unions"}
    assert by_cat["microfinance"]["format"] == "xlsx" and by_cat["microfinance"]["parsable"] is True
    assert by_cat["microfinance"]["title"] == "The List and the coordinates of Microfinance organizations"
    assert by_cat["microfinance"]["filename"] == "miso-eng-010126.xlsx"
    assert "%E1%83" in by_cat["microfinance"]["url"]          # Georgian path percent-encoded
    assert by_cat["loan_issuing_entities"]["format"] == "xls"
    assert by_cat["loan_issuing_entities"]["parsable"] is False
    assert by_cat["credit_unions"]["filename"] == "credit-union-eng.xlsx"
    assert "legacy .xls" in res["xls_note"]
    assert all(i["doc_type"] == "register_file" and i["source_url"] == NB_EN_URL
               for i in res["items"])
    # the duplicate microfinance anchor was kept once
    micro = [i for i in res["items"] if i["category"] == "microfinance"]
    assert len(micro) == 1


def test_nonbank_ka_page_is_all_legacy_xls(monkeypatch):
    api, _ = api_with(monkeypatch, [
        (has("/page/sakartveloshi"), lambda u, m, **kw: page_result(u, "nonbank_ka_next.html")),
    ])
    res = api.nonbank_register_files(language="ka")
    assert "error" not in res and res["total"] == 4 and res["language"] == "ka"
    assert res["formats"] == {"xls": 4}
    assert all(i["parsable"] is False and i["format"] == "xls" for i in res["items"])
    assert "legacy .xls" in res["xls_note"]
    assert "error" in api.nonbank_register_files(language="de")


def test_nonbank_probe_head_metadata_and_failure(monkeypatch):
    def route(url, method="GET", **kw):
        if method == "HEAD":
            if "miso-eng" in url:
                return {"status": 200, "headers": {
                    "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "Content-Length": "137995", "Last-Modified": "Wed, 01 Jan 2026 00:00:00 GMT",
                }, "body": b""}
            if "loan-register" in url:
                return {"error": "HTTP 404 for file", "error_code": "not_found", "status": 404}
            return {"status": 200, "headers": {"Content-Type": "application/vnd.ms-excel",
                                               "Content-Length": "197120"}, "body": b""}
        return page_result(url, "nonbank_en_next.html")

    api, calls = api_with(monkeypatch, [(lambda u, m: True, route)])
    res = api.nonbank_register_files(language="en", probe=True)
    assert "error" not in res and res["total"] == 4
    by_cat = {i["category"]: i for i in res["items"]}
    micro = by_cat["microfinance"]
    assert micro["size_bytes"] == 137995
    assert micro["last_modified"] == "Wed, 01 Jan 2026 00:00:00 GMT"
    assert "spreadsheetml" in micro["content_type"]
    assert "probe_error" in by_cat["loan_issuing_entities"]
    assert by_cat["currency_exchange"]["size_bytes"] == 197120
    assert sum(1 for c in calls if c["method"] == "HEAD") == 4


# ── XLSX parser ─────────────────────────────────────────────────

EXPECTED_HEADERS = [
    "№", "Registration №", "Company Name", "Legal Form", "Legal Act — №",
    "Legal Act — Date (dd,mm,yy)", "Location — Region", "Location — City",
    "Location — Address", "Wep-page", "Identification Code", "Director: Name, Surname",
]


def test_parse_xlsx_fixture_headers_dates_rich_text_and_skipped():
    parsed = parse_xlsx_bytes(fxb("miso_synthetic.xlsx"))
    assert parsed["sheet_title"] == (
        "List of microfinance organizations registered in Georgia (synthetic fixture)")
    assert parsed["sheet_name"] == "MFO"
    assert [h["header"] for h in parsed["headers"]] == EXPECTED_HEADERS
    assert [h["column"] for h in parsed["headers"]][:3] == ["A", "B", "C"]
    assert parsed["total_rows"] == 2
    assert parsed["skipped_rows"] == [{"row": 6, "reason": "blank name"}]
    first, second = parsed["rows"]
    assert first["Company Name"] == 'MFI"Example One"'          # rich-text shared string
    assert second["Company Name"] == 'MFI"Example Two"'         # inlineStr
    assert first["Registration №"] == "TEST-001" and first["Legal Form"] == "JSC"
    assert first["Legal Act — Date (dd,mm,yy)"] == "2023-03-15"  # Excel serial 45000
    assert second["Legal Act — Date (dd,mm,yy)"] == "2023-07-16"
    assert first["Location — Address"] == "Example Street N1"
    assert first["Identification Code"] == "100000001"
    assert second["Wep-page"] == ""
    assert all(isinstance(v, str) for row in parsed["rows"] for v in row.values())


def test_parse_xlsx_invalid_magic_and_legacy_ole():
    try:
        parse_xlsx_bytes(b"not a zip")
    except ValueError as e:
        assert "not an XLSX" in str(e)
    else:
        raise AssertionError("expected ValueError")
    try:
        parse_xlsx_bytes(b"\xd0\xcf\x11\xe0" + b"0" * 20)
    except ValueError as e:
        assert "legacy .xls" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_parse_mfo_xlsx_from_page_max_rows_and_cache(monkeypatch):
    def route(url, method="GET", **kw):
        if "non-bank-institutions" in url:
            return page_result(url, "nonbank_en_next.html")
        if "miso-eng-010126.xlsx" in url:
            assert kw.get("binary") is True and kw.get("max_bytes") == nr.NbgRegistersAPI.MAX_DOWNLOAD_BYTES
            return ok(fxb("miso_synthetic.xlsx"))
        raise AssertionError(url)

    api, calls = api_with(monkeypatch, [(lambda u, m: True, route)])
    res = api.parse_mfo_xlsx(language="en")
    assert "error" not in res and res["total_rows"] == 2 and res["returned_rows"] == 2
    assert res["truncated"] is False and res["language"] == "en"
    assert res["register_page_url"] == NB_EN_URL
    assert res["source_url"].endswith("miso-eng-010126.xlsx")
    assert [r["Company Name"] for r in res["rows"]] == ['MFI"Example One"', 'MFI"Example Two"']
    assert res["skipped_count"] == 1 and res["warning"] == WARNING
    # second call without max_rows is served from cache (page + xlsx)
    api.parse_mfo_xlsx(language="en")
    assert len(calls) == 2
    # max_rows caps returned rows but reports the true total
    capped = api.parse_mfo_xlsx(language="en", max_rows=1)
    assert capped["returned_rows"] == 1 and capped["total_rows"] == 2 and capped["truncated"] is True
    assert [r["Company Name"] for r in capped["rows"]] == ['MFI"Example One"']


def test_parse_mfo_xlsx_ka_page_only_links_legacy_xls(monkeypatch):
    api, _ = api_with(monkeypatch, [
        (has("/page/sakartveloshi"), lambda u, m, **kw: page_result(u, "nonbank_ka_next.html")),
    ])
    res = api.parse_mfo_xlsx(language="ka")
    assert "error" in res and "legacy .xls" in res["error"]
    assert res["warning"] == WARNING


def test_parse_xlsx_url_guards(monkeypatch):
    api, calls = api_with(monkeypatch, [
        (has("nbg.gov.ge/fm/legacy.xls"), lambda u, m, **kw: ok(b"\xd0\xcf\x11\xe0" + b"0" * 20)),
    ])
    off = api.parse_xlsx_url("https://example.invalid/register.xlsx")
    assert "error" in off and "nbg.gov.ge" in off["error"] and not calls
    assert "error" in api.parse_xlsx_url("https://nbg.gov.ge/fm/x.xlsx", max_rows=0)
    assert "error" in api.parse_xlsx_url("https://nbg.gov.ge/fm/x.xlsx", max_rows=True)
    assert not calls
    legacy = api.parse_xlsx_url("https://nbg.gov.ge/fm/legacy.xls")
    assert "error" in legacy and "legacy .xls" in legacy["error"]
    assert len(calls) == 1


# ── supervision directories & applications ──────────────────────

def _dirs_router(seen=None):
    def route(url, method="GET", **kw):
        if seen is not None:
            seen.append({"url": url, "method": method, **kw})
        if "skip=0" in url:
            return ok(fx("directories_page1.json"))
        if "skip=5" in url:
            return ok(fx("directories_page2.json"))
        raise AssertionError(url)
    return route


def test_directories_pagination_normalization_and_dirty_rows(monkeypatch):
    seen = []
    api, _ = api_with(monkeypatch, [(has("/gw/api/pg/pages/static/directoriesandapplications"),
                                     _dirs_router(seen))])
    res = api.directories_and_applications(page=1, page_size=5)
    assert "error" not in res and res["total"] == 6 and res["page"] == 1 and res["page_size"] == 5
    assert res["count"] == 2 and res["skipped_count"] == 1
    assert res["skipped"] == [{"index": 2, "id": "103", "reason": "blank title"}]
    assert "data-quality" in res["data_note"]
    assert res["has_more"] is True and res["last_page"] == 2
    assert res["language"] == "ka" and res["source_url"] == nr.PAGE_DIRECTORIES
    url = seen[0]["url"]
    assert "take=5" in url and "skip=0" in url
    assert seen[0]["headers"]["Accept-Language"] == "ka"
    assert "idNumber" not in url

    items = res["items"]
    assert all(i["title"] for i in items)
    first, second = items
    assert first["id"] == "101" and first["title"].startswith("სატესტო აქტი N1")
    assert first["date"] == "2026-12-17" and first["publication_date"] == "2026-12-17"
    assert first["account_creation_date"] == "2026-12-17"
    assert first["file"] == "ინდივიდუალური_აქტები/სატესტო-აქტი-1.pdf"
    assert first["file_url"].startswith("https://nbg.gov.ge/fm/")
    assert first["file_url"] == first["pdf_url"] == first["url"]
    assert first["company"] == "კორესპონდენცია"
    assert first["company_slug"] == "shetavazebis-pirobebis-dokumenti"
    assert first["supervision"] == "არასაბანკო ზედამხედველობა"
    assert first["subject_type"] == "ვალუტის გამცვლელი პუნქტი"
    assert first["identification_number"] == "100000001"
    assert first["kind"] == "public_register" and first["doc_type"] == "supervision_document"
    assert second["file_url"] and second["pdf_url"] is None and second["url"] == second["file_url"]

    p2 = api.directories_and_applications(page=2, page_size=5)
    assert "error" not in p2 and p2["has_more"] is False and p2["last_page"] == 2
    assert [i["id"] for i in p2["items"]] == ["104", "105"]
    assert p2["items"][1]["file_url"] is None and p2["items"][1]["url"] == nr.PAGE_DIRECTORIES
    assert "skip=5" in seen[1]["url"]

    filtered = api.directories_and_applications(page=1, page_size=5, id_number=" 100000001 ")
    assert "error" not in filtered and "idNumber=100000001" in seen[2]["url"]


def test_directories_validation_errors_and_cache(monkeypatch):
    api, calls = api_with(monkeypatch, [(lambda u, m: True, _dirs_router())])
    for kwargs, needle in (
        ({"page": 0}, "page"),
        ({"page_size": 0}, "page_size"),
        ({"page_size": 51}, "page_size"),
        ({"id_number": "abc"}, "id_number"),
        ({"id_number": "12345"}, "id_number"),
        ({"id_number": "123456789012"}, "id_number"),
    ):
        res = api.directories_and_applications(**kwargs)
        assert "error" in res and needle in res["error"] and res["warning"] == WARNING
    assert not calls
    first = api.directories_and_applications(page=1, page_size=5)
    again = api.directories_and_applications(page=1, page_size=5)
    assert again is first and len(calls) == 1
    # errors are never cached
    err = lambda u, m, **kw: {"error": "nbg.gov.ge answered HTTP 500", "error_code": "http_error",
                               "status": 500}
    api2, calls2 = api_with(monkeypatch, [(lambda u, m: True, err)])
    assert "error" in api2.directories_and_applications(page=9, page_size=5)
    assert "error" in api2.directories_and_applications(page=9, page_size=5)
    assert len(calls2) == 2


def test_directories_all_blank_and_bad_payload_errors(monkeypatch):
    blank = json.dumps({"meta": {"skip": 0, "take": 10, "count": 1, "total": 1},
                        "data": [{"id": 7, "title": "  ", "file": "", "company": {}, "supervision": {},
                                  "subjectType": {}}]})
    api, _ = api_with(monkeypatch, [(has("directoriesandapplications"), lambda u, m, **kw: ok(blank))])
    res = api.directories_and_applications()
    assert "error" in res and "none has a title" in res["error"]
    assert "warning" in res

    for body, needle in (
        ("<html>maintenance</html>", "not JSON"),
        ('{"data":[],"meta":{"total":"x"}}', "not an integer"),
        ('{"data":"nope","meta":{"total":1}}', "structure changed"),
    ):
        api, _ = api_with(monkeypatch, [(has("directoriesandapplications"),
                                         lambda u, m, b=body, **kw: ok(b))])
        res = api.directories_and_applications()
        assert "error" in res and needle in res["error"] and res["warning"] == WARNING


# ── transport (not stubbed: _http itself) ───────────────────────

def test_http_4xx_is_structured_and_not_retried(monkeypatch):
    calls = []

    def fake_urlopen(req, timeout=60):
        calls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)

    monkeypatch.setattr(nr.urllib.request, "urlopen", fake_urlopen)
    api = NbgRegistersAPI(rate_limit=0)
    res = api._http("https://nbg.gov.ge/en/no-such-page", retries=2)
    assert res["status"] == 404 and res["not_found"] is True and res["error_code"] == "not_found"
    assert "HTTP 404" in res["error"] and len(calls) == 1


def test_http_binary_cap_head_and_error_paths(monkeypatch):
    class FakeResp:
        def __init__(self, body, headers, status=200):
            self._body, self.headers, self.status = body, headers, status

        def read(self, n=-1):
            return self._body if n < 0 else self._body[:n]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    state = {}

    def fake_urlopen(req, timeout=60):
        if "too-big-length" in req.full_url:
            return FakeResp(b"x", {"Content-Length": "9999999"})
        if "too-big-stream" in req.full_url:
            return FakeResp(b"x" * 20, {})
        if req.full_url.endswith("/head"):
            return FakeResp(b"ignored", {"Content-Type": "application/vnd.ms-excel",
                                         "Content-Length": "197120"})
        return FakeResp(b"PK\x03\x04data", {"Content-Type": "application/zip",
                                            "Content-Length": "9"})

    monkeypatch.setattr(nr.urllib.request, "urlopen", fake_urlopen)
    api = NbgRegistersAPI(rate_limit=0)
    cap = api._http("https://nbg.gov.ge/too-big-length", binary=True, max_bytes=5)
    assert cap["error_code"] == "too_large" and "too large" in cap["error"]
    cap2 = api._http("https://nbg.gov.ge/too-big-stream", binary=True, max_bytes=5, retries=0)
    assert cap2["error_code"] == "too_large" and "exceeded" in cap2["error"]
    head = api._http("https://nbg.gov.ge/head", method="HEAD")
    assert head["body"] == "" and head["headers"]["Content-Length"] == "197120"
    data = api._http("https://nbg.gov.ge/file.xlsx", binary=True, max_bytes=20)
    assert data["body"] == b"PK\x03\x04data" and data["status"] == 200


def test_error_is_not_cached_but_success_is(monkeypatch):
    attempts = {"n": 0}

    def route(url, method="GET", **kw):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return {"error": "nbg.gov.ge answered HTTP 500", "error_code": "http_error", "status": 500}
        return page_result(url, "banks_next.html")

    api, calls = api_with(monkeypatch, [(lambda u, m: True, route)])
    first = api.licensed_banks()
    assert "error" in first and first["warning"] == WARNING
    second = api.licensed_banks()
    assert "error" not in second and second["total"] == 2
    third = api.licensed_banks()
    assert third is second and len(calls) == 2


if __name__ == "__main__":
    from _harness import run
    run(globals())
