"""Offline tests for public_money_registers_api.py (NASP SOE list, RDA cooperatives
registry, innovation status registry).

Every test feeds a synthetic fixture (tests/fixtures/public_money/) or an inline stub
through the transport — no network I/O. Run from the repo root:

    uv run python tests/test_public_money_registers.py
    uvx pytest -q tests/test_public_money_registers.py

Fixtures are synthetic: invented names, synthetic 9-digit company codes (400000001 /
900000001 ...), synthetic 11-digit placeholder 00000000000 and @example.ge addresses.
"""

import json
import re
import sys
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import public_money_registers_api as pm  # noqa: E402
from public_money_registers_api import (CONTENT_SIGNAL_NOTE,  # noqa: E402
                                        InnovationStatusAPI, NasapSOEAPI, RdaCoopAPI,
                                        normalize_state_share)

FIX = Path(__file__).resolve().parent / "fixtures" / "public_money"

PN = re.compile(r"(?<![\d.])\d{11}(?![\d.])")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
MOBILE = re.compile(r"(?<![\d.\-/])5\d{2}(?: ?\d{2}){3}(?![\d\-.])")


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def fxb(name: str) -> bytes:
    return (FIX / name).read_bytes()


def _xlsx_texts(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        return "\n".join(z.read(n).decode("utf-8", errors="replace")
                         for n in z.namelist() if n.endswith(".xml"))


def _nasp_api(body: bytes, url_hook=None):
    api = NasapSOEAPI(rate_limit=0)
    calls = []

    def fake(url, allowed_hosts, max_bytes, allow_redirect_suffixes=()):
        calls.append((url, tuple(allowed_hosts), max_bytes, tuple(allow_redirect_suffixes)))
        if url_hook:
            return url_hook(url)
        return body, None
    api._fetch_bytes = fake
    return api, calls


def _rda_api(body: bytes, url_hook=None):
    api = RdaCoopAPI(rate_limit=0)
    calls = []

    def fake(url, allowed_hosts, max_bytes, allow_redirect_suffixes=()):
        calls.append((url, tuple(allowed_hosts), max_bytes, tuple(allow_redirect_suffixes)))
        if url_hook:
            return url_hook(url)
        return body, None
    api._fetch_bytes = fake
    return api, calls


def _html_api(cls, routes):
    api = cls(rate_limit=0)
    seen = []

    def fake(url, *a, **kw):
        seen.append(url)
        for pred, value in routes:
            if pred(url):
                return value(url) if callable(value) else value
        raise AssertionError(f"unexpected URL {url}")
    api._fetch = fake
    return api, seen


# ══════════════════════════ fixtures are sanitised ══════════════════════════

def test_fixtures_hold_only_synthetic_personal_data():
    files = sorted(FIX.iterdir())
    names = {f.name for f in files}
    assert {"nasp_page.html", "nasp_synthetic.xlsx", "rda_synthetic.xlsx",
            "innov_list.html", "innov_detail.html"} <= names
    for f in files:
        text = _xlsx_texts(f) if f.suffix == ".xlsx" else f.read_text(encoding="utf-8")
        for m in PN.finditer(text):
            assert m.group(0) == "00000000000", f"{f.name}: 11-digit number {m.group(0)[:3]}..."
        for m in EMAIL.finditer(text):
            assert m.group(0).endswith(("@example.ge", "@example.com")), \
                f"{f.name}: e-mail left in the fixture"
        for m in MOBILE.finditer(text):
            assert re.sub(r"\D", "", m.group(0)) == "599000000", \
                f"{f.name}: phone left in the fixture"
    assert "SYNTH_SHEET_0001" in fx("nasp_page.html")
    assert "1fIOA2SaNiUKyNMGMKQSoHiOn3B78Fcx4" not in fx("nasp_page.html")


# ══════════════════════════ helpers ══════════════════════════

def test_normalize_state_share_cases():
    def sh(v):
        return normalize_state_share(v)

    assert sh("1")["fraction"] == 1.0 and sh("1")["percent"] == 100.0
    assert sh("1")["parse"] == "fraction" and sh("1")["raw"] == "1"
    assert sh("0.51")["fraction"] == 0.51 and sh("0.51")["percent"] == 51.0
    assert sh("0,51")["fraction"] == 0.51 and sh("0,51")["parse"] == "fraction"
    assert sh("0.12")["percent"] == 12.0 and sh("0.05")["percent"] == 5.0
    pct = sh("99,82%")
    assert pct["parse"] == "percent" and pct["percent"] == 99.82
    assert pct["fraction"] == 0.9982 and pct["raw"] == "99,82%"
    assert sh("48,55%")["fraction"] == 0.4855
    explained = sh("100% (50%-ის მმართველი საქართველოს ფინანსთა სამინისტრო)")
    assert explained["fraction"] == 1.0 and explained["percent"] == 100.0
    assert explained["parse"] == "percent" and "50%-ის მმართველი" in explained["note"]
    assert explained["raw"].startswith("100% (")
    gold = sh("0,01% (ოქროს აქცია)")
    assert gold["percent"] == 0.01 and gold["fraction"] == 0.0001
    assert "ოქროს აქცია" in gold["note"]
    stake = sh("7,73% წილი (1104 ერთეული AG კლასის აქცია)")
    assert stake["percent"] == 7.73 and "წილი" in stake["note"]
    amb = sh("50%, 50%")
    assert amb["parse"] == "ambiguous" and amb["fraction"] is None and amb["percent"] is None
    assert amb["raw"] == "50%, 50%" and "multiple" in amb["note"]
    for text in ("", "   "):
        assert sh(text)["parse"] == "empty" and sh(text)["fraction"] is None
    for text in ("n/a", "1.5", "101%"):
        res = sh(text)
        assert res["fraction"] is None and res["percent"] is None
        assert res["parse"] == "unclear" and res["raw"] == text.strip()


# ══════════════════════════ NASP ══════════════════════════

def test_nasp_sources_link_out_metadata_without_driving_drive():
    api, seen = _html_api(NasapSOEAPI, [(lambda u: True, fx("nasp_page.html"))])
    res = api.sources()
    assert "error" not in res
    assert res["sheet"]["sheet_id"] == "SYNTH_SHEET_0001"
    assert res["sheet"]["title"] == "სახელმწიფო საწარმოები"
    assert res["sheet"]["url"] == "https://docs.google.com/spreadsheets/d/SYNTH_SHEET_0001/edit"
    assert res["sheet"]["export_url"] == (
        "https://docs.google.com/spreadsheets/d/SYNTH_SHEET_0001/export?format=xlsx")
    assert len(res["drive_files"]) == 2 and len(res["drive_folders"]) == 2
    assert all(d["url"].startswith("https://drive.google.com/") for d in
               res["drive_files"] + res["drive_folders"])
    assert res["annual_reports"]["url"].startswith("https://nasp.gov.ge/pages/?")
    assert "page_id=34" in res["annual_reports"]["url"]
    assert "%E1%83" in res["annual_reports"]["url"]
    assert res["link_out_only"] is True
    assert res["opt_in"] is True and res["tier"] == 2
    assert res["warning"] == pm.NASP_WARNING and res["source_url"] == api.PAGE_URL
    assert seen == [api.PAGE_URL]            # one page request, no Drive crawl
    api.sources()
    assert len(seen) == 1                     # 1 h per-instance cache


def test_nasp_sources_errors_are_structured():
    api, _ = _html_api(NasapSOEAPI, [
        (lambda u: True, "ERROR: HTTP Error 503: Service Unavailable")])
    err = api.sources()
    assert "error" in err and err["error_code"] == "http_error"
    assert err["fallback_url"] == api.PAGE_URL
    assert err["sheet_url"] == api.SHEET_URL and err["export_url"] == api.EXPORT_URL
    assert err["opt_in"] is True and err["tier"] == 2 and err["warning"] == pm.NASP_WARNING

    api2, _ = _html_api(NasapSOEAPI, [(lambda u: True, "<html><a href='/x'>nothing</a></html>")])
    err2 = api2.sources()
    assert err2["error_code"] == "layout_changed" and err2["fallback_url"] == api2.PAGE_URL


def test_nasp_list_soes_xlsx_rows_shares_scrub_and_counts():
    api, calls = _nasp_api(fxb("nasp_synthetic.xlsx"))
    res = api.list_soes()
    assert "error" not in res
    assert res["source"] == "nasp.gov.ge" and res["opt_in"] is True and res["tier"] == 2
    assert res["warning"] == pm.NASP_WARNING
    assert res["source_url"] == api.PAGE_URL and res["export_url"] == api.EXPORT_URL
    assert res["sheet_url"] == api.SHEET_URL
    assert res["annual_reports_url"] == api.ANNUAL_REPORTS_URL
    assert res["link_out_only"] is True
    assert res["sheet_title"].startswith("სახელმწიფო წილობრივი")
    assert res["total_rows"] == 8 and res["count"] == 8 and res["matched"] == 8
    assert res["truncated"] is False
    assert res["counts"]["by_status"] == {"ფუნქციონირებს": 5, "არ ფუნქციონირებს": 3}
    assert res["counts"]["by_board"] == {"yes": 4, "no": 4}
    assert calls[0][0] == api.EXPORT_URL
    assert calls[0][1] == ("docs.google.com",)
    assert calls[0][2] == api.MAX_XLSX_BYTES
    assert calls[0][3] == (".googleusercontent.com",)

    rows = res["rows"]
    assert [r["number"] for r in rows] == [1, 2, 3, 4, 5, 6, 7, 8]
    assert rows[0]["name"] == "შპს ნიმუში ერთი"
    assert rows[0]["id_code"] == "400000001" and rows[1]["id_code"] == "900000001"
    assert rows[0]["state_share_raw"] == "1"
    assert rows[0]["state_share_fraction"] == 1.0 and rows[0]["state_share_percent"] == 100.0
    assert rows[0]["state_share_parse"] == "fraction"
    assert rows[1]["state_share_fraction"] == 0.51 and rows[2]["state_share_percent"] == 99.82
    assert rows[3]["state_share_percent"] == 100.0 and "50%-ის მმართველი" in rows[3]["state_share_note"]
    assert rows[4]["state_share_parse"] == "ambiguous"
    assert rows[4]["state_share_fraction"] is None and rows[4]["state_share_percent"] is None
    assert rows[4]["state_share_raw"] == "50%, 50%"
    assert rows[5]["state_share_fraction"] == 0.0001 and "ოქროს აქცია" in rows[5]["state_share_note"]
    assert rows[6]["state_share_percent"] == 7.73 and "წილი" in rows[6]["state_share_note"]
    assert rows[7]["state_share_fraction"] == 0.4855
    assert rows[0]["has_board"] is True and rows[1]["has_board"] is False
    assert rows[0]["operating"] is True and rows[2]["operating"] is False
    assert rows[0]["activity_sphere"] == "მომსახურება"
    assert "[personal number omitted]" in rows[6]["legal_address"]
    blob = json.dumps(res, ensure_ascii=False)
    assert not PN.search(blob)
    assert "00000000000" not in blob


def test_nasp_list_soes_filters_limit_validation_and_cache():
    api, calls = _nasp_api(fxb("nasp_synthetic.xlsx"))
    assert api.list_soes(query="ნიმუში ერთი")["count"] == 1
    assert api.list_soes(query="400000001")["count"] == 1
    op = api.list_soes(status="ფუნქციონირებს")
    assert op["matched"] == 5 and all(r["operating"] is True for r in op["rows"])
    assert api.list_soes(status="operating")["matched"] == 5
    assert api.list_soes(status="არ ფუნქციონირებს")["matched"] == 3
    assert api.list_soes(status="inactive")["matched"] == 3
    assert api.list_soes(has_board=True)["matched"] == 4
    assert api.list_soes(has_board=False)["matched"] == 4
    assert api.list_soes(has_board=True, status="operating")["matched"] == 2
    lim = api.list_soes(limit=2)
    assert lim["count"] == 2 and lim["matched"] == 8 and lim["truncated"] is True
    assert api.list_soes(limit=None)["count"] == 8
    none = api.list_soes(query="zzz")
    assert none["count"] == 0 and none["matched"] == 0 and "no enterprises match" in none["note"]
    assert len(calls) == 1                      # every filtered call came from the cache

    for kw in (dict(status="unknown"), dict(has_board="yes"), dict(limit=0),
               dict(limit=True), dict(limit="5"), dict(limit=-1)):
        err = api.list_soes(**kw)
        assert err["error_code"] == "bad_input", kw
        assert err["opt_in"] is True and err["tier"] == 2 and err["warning"] == pm.NASP_WARNING
    assert len(calls) == 1                      # validation fails before any fetch


def test_nasp_export_failure_invalid_xlsx_and_bounded_download(monkeypatch):
    api, _ = _nasp_api(b"", url_hook=lambda url: (
        None, ("http_error", "HTTP Error 503: Service Unavailable")))
    err = api.list_soes()
    assert err["error_code"] == "http_error"
    assert err["fallback_url"] == api.PAGE_URL
    assert err["export_url"] == api.EXPORT_URL and err["sheet_url"] == api.SHEET_URL
    assert err["source_url"] == api.PAGE_URL
    assert err["opt_in"] is True and err["tier"] == 2 and err["warning"] == pm.NASP_WARNING
    assert "rows" not in err and "error" in err

    api2, _ = _nasp_api(b"not an xlsx")
    err2 = api2.list_soes()
    assert err2["error_code"] == "layout_changed" and err2["fallback_url"] == api2.PAGE_URL
    assert "could not parse" in err2["error"]

    api3 = NasapSOEAPI(rate_limit=0)
    data, err3 = api3._fetch_bytes("https://evil.example/export.xlsx",
                                   allowed_hosts=("docs.google.com",), max_bytes=10)
    assert data is None and err3[0] == "unsafe_host"

    class _Resp:
        def __init__(self, payload, final_url):
            self.payload, self.final = payload, final_url

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def geturl(self):
            return self.final

        def read(self, n=-1):
            return self.payload if n < 0 else self.payload[:n]

    def oversized(req, timeout=60):
        return _Resp(b"PK" + b"x" * 32, api3.EXPORT_URL)
    monkeypatch.setattr(urllib.request, "urlopen", oversized)
    data, err = api3._fetch_bytes(api3.EXPORT_URL, allowed_hosts=("docs.google.com",),
                                  max_bytes=10,
                                  allow_redirect_suffixes=(".googleusercontent.com",))
    assert data is None and err[0] == "size_limit"

    def redirect_evil(req, timeout=60):
        return _Resp(b"PK\x03\x04", "https://evil.example/payload.xlsx")
    monkeypatch.setattr(urllib.request, "urlopen", redirect_evil)
    data, err = api3._fetch_bytes(api3.EXPORT_URL, allowed_hosts=("docs.google.com",),
                                  max_bytes=100,
                                  allow_redirect_suffixes=(".googleusercontent.com",))
    assert data is None and err[0] == "unsafe_host"

    def google_cdn(req, timeout=60):
        return _Resp(b"PK\x03\x04data",
                     "https://doc-04-4k-sheets.googleusercontent.com/export/x?format=xlsx")
    monkeypatch.setattr(urllib.request, "urlopen", google_cdn)
    data, err = api3._fetch_bytes(api3.EXPORT_URL, allowed_hosts=("docs.google.com",),
                                  max_bytes=100,
                                  allow_redirect_suffixes=(".googleusercontent.com",))
    assert err is None and data == b"PK\x03\x04data"


# ══════════════════════════ RDA ══════════════════════════

def test_rda_cooperatives_sparse_mapping_dates_privacy_counts():
    api, calls = _rda_api(fxb("rda_synthetic.xlsx"))
    res = api.cooperatives()
    assert "error" not in res
    assert res["source"] == "rda.gov.ge" and res["opt_in"] is True and res["tier"] == 2
    assert res["warning"] == pm.RDA_WARNING
    assert res["personal_data_warning"] == pm.PERSONAL_DATA_WARNING
    assert res["source_url"] == api.PAGE_URL and res["export_url"] == api.EXPORT_URL
    assert res["test_mode"] is True
    assert res["test_mode_banner"] == "ვებგვერდი მუშაობს სატესტო რეჟიმში"
    assert "stale" in res["test_mode_note"] or "trial" in res["test_mode_note"]
    assert res["total_rows"] == 4 and res["count"] == 4 and res["matched"] == 4
    assert res["truncated"] is False
    assert res["sheet_name"] == "ელექტრონული რეესტრი"
    assert res["counts"]["by_status"] == {"აქტიური": 3, "შეჩერებული": 1}
    assert res["counts"]["by_region"]["კახეთი"] == 2
    assert res["counts"]["by_high_mountain"] == {"yes": 2, "no": 2}
    assert calls[0][0] == api.EXPORT_URL and calls[0][1] == ("rda.gov.ge", "www.rda.gov.ge")

    rows = res["rows"]
    assert rows[0]["id_code"] == "400000001"
    assert rows[1]["id_code"] == "900000001"
    # row 2 omits the municipality cell: nothing shifts into it or into the address
    assert rows[0]["municipality"] == ""
    assert rows[0]["address"] == "მესტია, ნიმუშის ქ. 7"
    assert rows[0]["activity_field"] == "მეფუტკრეობა"
    assert rows[0]["members_count"] == 15
    assert rows[0]["registration_date"] == "2026-10-20"
    assert rows[0]["order_number"] == "№ 2-1250"
    assert rows[0]["high_mountain"] == "არა" and rows[0]["high_mountain_status"] is False
    assert rows[0]["chairperson"] == "გამგეობის თავმჯდომარე, გიორგი ნიმუშაძე"
    # row 3 omits the activity-field cell: H/I/J stay in their own columns
    assert rows[1]["activity_field"] == ""
    assert rows[1]["members_count"] == 8
    assert rows[1]["address"] == "შუახევი, ნიმუშის ქ. 3"
    assert rows[1]["registration_date"] == "2024-05-01"
    assert rows[1]["high_mountain_status"] is True
    # row 4 omits region/municipality/address/members/date/order: all stay empty
    assert rows[3]["region"] == "" and rows[3]["municipality"] == ""
    assert rows[3]["address"] == "" and rows[3]["members_count"] is None
    assert rows[3]["registration_date"] == "" and rows[3]["order_number"] == ""
    assert rows[3]["activity_field"] == "მეცხოველეობა"
    assert "[personal number omitted]" in rows[3]["description"]
    blob = json.dumps(res, ensure_ascii=False)
    assert not PN.search(blob) and "00000000000" not in blob


def test_rda_filters_limit_validation_cache_and_errors():
    api, calls = _rda_api(fxb("rda_synthetic.xlsx"))
    assert api.cooperatives(query="თაფლი")["count"] == 1
    assert api.cooperatives(query="900000001")["count"] == 1
    assert api.cooperatives(query="ნიმუშაძე")["count"] == 3
    assert api.cooperatives(region="კახეთი")["matched"] == 2
    assert api.cooperatives(municipality="თელავის")["count"] == 1
    assert api.cooperatives(status="შეჩერებული")["count"] == 1
    assert api.cooperatives(status="აქტიური", region="კახეთი")["count"] == 1
    lim = api.cooperatives(limit=2)
    assert lim["count"] == 2 and lim["matched"] == 4 and lim["truncated"] is True
    assert api.cooperatives(limit=None)["count"] == 4
    none = api.cooperatives(query="zzz")
    assert none["count"] == 0 and none["matched"] == 0 and "no cooperatives match" in none["note"]
    assert len(calls) == 1
    for kw in (dict(limit=0), dict(limit=True), dict(limit="10"), dict(limit=-5)):
        err = api.cooperatives(**kw)
        assert err["error_code"] == "bad_input", kw
        assert err["warning"] == pm.RDA_WARNING and err["opt_in"] is True
    assert len(calls) == 1

    bad, _ = _rda_api(b"", url_hook=lambda url: (
        None, ("http_error", "HTTP Error 502: Bad Gateway")))
    err = bad.cooperatives()
    assert err["error_code"] == "http_error" and err["fallback_url"] == bad.PAGE_URL
    assert err["export_url"] == bad.EXPORT_URL and err["opt_in"] is True

    bad2, _ = _rda_api(b"not an xlsx")
    err2 = bad2.cooperatives()
    assert err2["error_code"] == "layout_changed" and err2["fallback_url"] == bad2.PAGE_URL


# ══════════════════════════ Innovation status ══════════════════════════

def test_innovation_list_dedups_links_filters_scrubs_and_caches():
    api, seen = _html_api(InnovationStatusAPI, [
        (lambda u: u == InnovationStatusAPI.LIST_URL, fx("innov_list.html"))])
    res = api.awarded_companies()
    assert "error" not in res
    assert res["source"] == "innovationstatus.gov.ge"
    assert res["opt_in"] is True and res["tier"] == 2
    assert res["warning"] == pm.INNOVATION_WARNING
    assert res["content_signal_note"] == CONTENT_SIGNAL_NOTE
    assert "ai-train=no" in CONTENT_SIGNAL_NOTE and "use=reference" in CONTENT_SIGNAL_NOTE
    assert res["source_url"] == InnovationStatusAPI.LIST_URL
    assert res["total"] == 3 and res["count"] == 3 and res["matched"] == 3
    assert res["duplicates_removed"] == 1
    assert res["counts"]["by_status"] == {"აქტიური": 2, "შეწყვეტილი": 1}
    assert [it["id"] for it in res["items"]] == ["10001", "10002", "10003"]
    first = res["items"][0]
    assert first["name"] == "შპს ნიმუში ინოვაცია"
    assert first["id_code"] == "400000001" and first["status"] == "აქტიური"
    assert first["activity_field"] == "ხელოვნური ინტელექტი"
    assert first["status_assigned_date"] == "2026-04-03"
    assert first["url"] == "https://innovationstatus.gov.ge/ka/awarded-companies/10001"
    assert res["items"][1]["id_code"] == "900000001"
    assert res["items"][2]["id_code"] == "[personal number omitted]"
    blob = json.dumps(res, ensure_ascii=False)
    assert not PN.search(blob) and "00000000000" not in blob
    assert seen == [InnovationStatusAPI.LIST_URL]

    assert api.awarded_companies(query="ინოვაცია")["count"] == 1
    assert api.awarded_companies(query="900000001")["count"] == 1
    assert api.awarded_companies(status="აქტიური")["count"] == 2
    assert api.awarded_companies(status="active")["count"] == 2
    assert api.awarded_companies(status="შეწყვეტილი")["count"] == 1
    assert api.awarded_companies(status="nonexistent")["count"] == 0
    assert api.awarded_companies(query="zzz")["matched"] == 0
    assert "no companies match" in api.awarded_companies(query="zzz")["note"]
    assert len(seen) == 1
    assert "no pagination" in res["note"] and "No grant amounts" in res["note"]


def test_innovation_list_errors():
    api, _ = _html_api(InnovationStatusAPI, [
        (lambda u: True, "<html>maintenance</html>")])
    err = api.awarded_companies()
    assert err["error_code"] == "layout_changed" and err["source_url"] == InnovationStatusAPI.LIST_URL
    assert err["warning"] == pm.INNOVATION_WARNING and err["opt_in"] is True

    api2, _ = _html_api(InnovationStatusAPI, [
        (lambda u: True, "ERROR: HTTP Error 403: Forbidden")])
    err2 = api2.awarded_companies()
    assert err2["error_code"] == "http_error" and err2["http_status"] == 403


def test_innovation_company_detail_dates_status_type_validation_and_cache():
    detail_url = "https://innovationstatus.gov.ge/ka/awarded-companies/10001"
    api, seen = _html_api(InnovationStatusAPI, [
        (lambda u: u == detail_url, fx("innov_detail.html"))])
    res = api.company(10001)
    assert "error" not in res
    assert res["id"] == "10001" and res["name"] == "შპს ნიმუში ინოვაცია"
    assert res["id_code"] == "400000001"
    assert res["status_type"] == "ინოვაციური სტარტაპი"
    assert res["status_assigned_date"] == "2026-04-03"
    assert res["registry_enrolled_date"] == "2026-04-07"
    assert res["activation_date"] == "2026-05-01"
    assert res["validity_date"] == "2027-05-01"
    assert res["termination_date"] == "2027-06-01"
    assert res["territorial_area"].startswith("საქართველო, ევროკავშირის ქვეყნები")
    assert res["activity_field"] == "ხელოვნური ინტელექტი"
    assert res["business_model"] == "Enterprise"
    assert res["url"] == detail_url and res["source_url"] == detail_url
    assert res["list_url"] == InnovationStatusAPI.LIST_URL
    assert res["opt_in"] is True and res["tier"] == 2
    assert res["warning"] == pm.INNOVATION_WARNING
    assert res["content_signal_note"] == CONTENT_SIGNAL_NOTE
    assert "no grant amounts" in res["note"]
    assert seen == [detail_url]
    api.company("10001")
    assert len(seen) == 1                     # cached by canonical id

    api_bad, bad_seen = _html_api(InnovationStatusAPI, [(lambda u: True, "unexpected")])
    for bad in ("abc", "../10001", "", None, True, 0, "000", "117/extra", "12345678901"):
        err = api_bad.company(bad)
        assert err["error_code"] == "bad_input", bad
        assert err["warning"] == pm.INNOVATION_WARNING and err["opt_in"] is True
    assert bad_seen == []                     # validation fails before any fetch

    api404, _ = _html_api(InnovationStatusAPI, [
        (lambda u: True, "ERROR: HTTP Error 404: Not Found")])
    e404 = api404.company(10001)
    assert e404["error_code"] == "not_found" and e404["http_status"] == 404
    assert e404["source_url"] == detail_url and e404["tier"] == 2

    api_bad_html, _ = _html_api(InnovationStatusAPI, [
        (lambda u: True, "<html><body>maintenance</body></html>")])
    e = api_bad_html.company(10001)
    assert e["error_code"] == "layout_changed" and e["source_url"] == detail_url


def test_tier2_warnings_pacing_and_ua():
    assert pm.UA.startswith("OrdoMCP/0.5")
    for cls in (NasapSOEAPI, RdaCoopAPI, InnovationStatusAPI):
        api = cls()
        assert api.rate_limit >= 1.5
        assert api.UA == pm.UA
        assert isinstance(api.WARNING, dict)
        assert api.WARNING.get("ka") and api.WARNING.get("en") \
            and api.WARNING.get("agent_instruction")
    assert "PERSONAL_DATA_WARNING" in pm.__all__


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _harness import run
    run(globals())
