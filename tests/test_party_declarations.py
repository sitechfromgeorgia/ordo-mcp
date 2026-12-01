"""Offline tests for PoliticalFinanceAPI.party_declarations / party_declaration_files
(monitoring.sao.ge party financial declaration pages). Fixtures are saved live pages."""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from anticorruption_api import PoliticalFinanceAPI  # noqa: E402

FIX = HERE / "fixtures" / "anticorruption"


def _api(pages):
    api = PoliticalFinanceAPI()
    api.calls = []

    def fake_fetch(url, *a, **kw):
        api.calls.append(url)
        for key, name in pages.items():
            if key in url:
                return (FIX / name).read_text(encoding="utf-8")
        return "ERROR HTTP 404"
    api._fetch = fake_fetch
    return api


def test_listing_ignores_sidebar_and_reads_pager():
    api = _api({"/ka/declarations/annual": "sao_declarations_annual.html"})
    r = api.party_declarations("annual")
    assert "error" not in r, r
    titles = [i["title"] for i in r["items"]]
    assert titles[0] == "2025 წლის წლიური დეკლარაციები"
    assert len(titles) == 9 and len(set(titles)) == 9
    assert r["last_page"] == 2 and r["has_more"] is True
    assert all(i["url"].startswith("https://monitoring.sao.ge/ka/declarations/annual/") for i in r["items"])
    assert "warning" in r and r["authority_level"] == 1


def test_year_index_gives_subpages_not_sidebar():
    api = _api({"annual/": "sao_declarations_2025_index.html"})
    r = api.party_declaration_files(
        "https://monitoring.sao.ge/ka/declarations/annual/წლის-წლიური-დეკლარაციები.html-46")
    assert "error" not in r, r
    assert r["title"] == "2025 წლის წლიური დეკლარაციები"
    assert r["files"] == [] and len(r["subpages"]) == 3


def test_files_with_notes():
    api = _api({"annual/": "sao_declarations_2024_no_turnover.html"})
    r = api.party_declaration_files(
        "https://monitoring.sao.ge/ka/declarations/annual/2024-წლის-წლიური-დეკლარაციები-ანგარიშბრუნვის-გარეშე")
    assert "error" not in r, r
    assert len(r["files"]) == 30
    first = r["files"][0]
    assert first["party"] == "საქართველოს თავისუფალ-დემოკრატიული პარტია"
    assert first["pdf_url"].startswith("https://monitoring.sao.ge/files/13/") and " " not in first["pdf_url"]
    assert any("ხარვეზის" in f.get("note", "") for f in r["files"])


def test_bad_input_and_foreign_url_refused():
    api = _api({})
    assert "error" in api.party_declarations("nope")
    assert "error" in api.party_declarations("annual", page=0)
    assert "error" in api.party_declaration_files("https://evil.example/ka/declarations/annual/x")
    assert api.calls == []


def test_http_error_is_error_not_empty():
    api = _api({})
    r = api.party_declarations("presidential")
    assert "error" in r and "warning" in r


if __name__ == "__main__":
    from _harness import run
    run(globals())
