"""Offline tests for AssetDeclarationsAPI WAF/blocked detection (saved WAF fixture)."""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from anticorruption_api import AssetDeclarationsAPI  # noqa: E402

FIX = HERE / "fixtures" / "anticorruption"
WAF = (FIX / "declaration_waf.html").read_text(encoding="utf-8")


def _api(raw):
    api = AssetDeclarationsAPI()
    api._fetch = lambda *a, **k: raw
    return api


def test_waf_interstitial_is_structured_blocked():
    api = _api(WAF)
    r = api.search(last_name="Testa")
    assert r["error_code"] == "blocked"
    assert "WAF blocked" in r["error"] and "not proof" in r["error"]
    assert "not JSON" not in r["error"]
    assert "do not retry or try to bypass" in r["error"]
    assert "idfi.ge" in r["error"] and "FOI" in r["error"]
    assert r["warning"] and r["url"].startswith("https://declaration.acb.gov.ge/Api/Declarations?")


def test_waf_interstitial_on_lookup_page_is_blocked():
    api = _api(WAF)
    r = api.organisations()
    assert r["error_code"] == "blocked" and "WAF" in r["error"]


def test_html_instead_of_json_is_blocked_not_a_json_parse_error():
    api = _api("<!DOCTYPE html><html><head><title>Maintenance</title></head>"
               "<body>temporarily unavailable</body></html>")
    r = api.search(last_name="Testa")
    assert r["error_code"] == "blocked"
    assert "HTML page instead of JSON" in r["error"]
    assert "not JSON" not in r["error"]


def test_json_search_still_works():
    data = [{"Id": 7, "FirstName": "Ana", "LastName": "Testa", "Organisation": "Org",
             "Position": "Pos", "DeclarationSubmitDate": "01.01.2026",
             "DeclarationHistory": {}}]
    api = _api(json.dumps(data))
    r = api.search(last_name="Testa")
    assert "error" not in r, r
    assert r["total"] == 1 and r["items"][0]["id"] == 7
    assert r["items"][0]["submitted"] == "2026-01-01"
    assert r["items"][0]["pdf_url"] == "https://declaration.acb.gov.ge/Home/DownloadPdf/7"


if __name__ == "__main__":
    from _harness import run
    run(globals())
