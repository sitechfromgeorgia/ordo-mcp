"""Offline tests for reportal_api.py (SARAS reporting portal reportal.ge).

No network I/O: the transport (`ReportalAPI._http`) is replaced by a router serving the verbatim
pages captured on 2026-12-03 under tests/fixtures/reportal/ (one director name in
profile_json_glovo.json is replaced by a placeholder). The size-category tests use the free law
text of matsne 3311504 art. 2 and 3 (law_3311504_art2_3.json) through a stub matsne reader.

    uv run python tests/test_reportal.py
    uvx pytest -q tests/test_reportal.py
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import reportal_api as rp  # noqa: E402
from reportal_api import ReportalAPI, parse_order_text, parse_size_criteria  # noqa: E402

FX = Path(__file__).resolve().parent / "fixtures" / "reportal"


def fx(name: str) -> str:
    return (FX / name).read_bytes().decode("utf-8")


def ok(body, status=200, headers=None):
    return {"status": status, "body": body, "headers": headers or {}}


class Router:
    """Fake transport: list of (predicate, response); records every request."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, url, method="GET", payload=None, timeout=60, binary=False, retries=1):
        self.calls.append({"url": url, "method": method, "payload": payload, "timeout": timeout,
                           "retries": retries})
        for pred, resp in self.routes:
            if pred(url, payload):
                return resp(url, payload) if callable(resp) else resp
        raise AssertionError(f"unexpected request {method} {url} {payload}")


def api_with(monkeypatch, routes, matsne=None):
    api = ReportalAPI(rate_limit=0, matsne=matsne)
    router = Router(routes)
    monkeypatch.setattr(api, "_http", router)
    return api, router


def has(s):
    return lambda url, payload: s in url


# ── sanction orders ─────────────────────────────────────────────

def test_orders_by_id_code_parse_rows_and_total(monkeypatch):
    api, r = api_with(monkeypatch, [(has("PublicOrders"), ok(fx("orders_code.html")))])
    res = api.sanction_orders(id_code="402099475")
    assert "error" not in res and res["total"] == 3 and res["last_page"] == 1
    first = res["items"][0]
    assert first["id_code"] == "402099475" and first["order_id"] == 219550
    assert first["sanction"] == "ხუთმაგი ჯარიმა" and first["sanction_key"] == "fivefold_fine"
    assert first["sanction_code"] == 600
    assert first["published_on"] == "2026-12-03" and first["served_on"] == "2026-12-13"
    assert first["pdf_url"].endswith("DownloadPdf?orderId=219550") and first["match"] == "id_confirmed"
    assert [i["sanction_key"] for i in res["items"]] == ["fivefold_fine", "double_fine", "fine"]
    assert "searchCode=402099475" in r.calls[0]["url"] and res["warning"] and res["order_note"]


def test_orders_feed_total_and_pages(monkeypatch):
    api, _ = api_with(monkeypatch, [(has("PublicOrders"), ok(fx("orders_p1.html")))])
    res = api.sanction_orders()
    assert res["total"] == 25869 and res["last_page"] == 518 and len(res["items"]) == 50
    assert all(i["match"] == "name_only" for i in res["items"])


def test_orders_sanction_code_600_and_zero_hits(monkeypatch):
    api, r = api_with(monkeypatch, [(has("actionTypeId=600"), ok(fx("orders_type600.html"))),
                                    (has("actionTypeId=500"), ok(fx("orders_type500.html")))])
    res = api.sanction_orders(sanction="fivefold_fine", page_size=10)
    assert res["total"] == 20 and all(i["sanction_code"] == 600 for i in res["items"])
    res = api.sanction_orders(sanction_code=500, page_size=10)
    assert "error" not in res and res["total"] == 0 and res["items"] == []


def test_orders_input_validation(monkeypatch):
    api, r = api_with(monkeypatch, [])
    assert api.sanction_orders(page_size=30)["error_code"] == "bad_input"
    assert api.sanction_orders(id_code="12345")["error_code"] == "bad_input"
    assert api.sanction_orders(sanction="jail")["error_code"] == "bad_input"
    assert api.sanction_orders(sanction="fine", sanction_code=400)["error_code"] == "bad_input"
    assert api.sanction_orders(report_year="20x4")["error_code"] == "bad_input"
    assert api.sanction_orders(page=0)["error_code"] == "bad_input"
    assert r.calls == []


def test_order_text_fivefold_fine_fields():
    f = parse_order_text(fx("order_219550.txt"))
    assert f["order_date"] == "2026-11-03" and f["order_number"] == "N221603"
    assert f["sanction"] == "fivefold_fine" and f["id_code"] == "402099475" and f["report_year"] == 2024
    assert f["fine_gel"] == 25000 and f["treasury_code"] == "302003549"
    assert "26-ე" in f["legal_basis"] and f["legal_basis"].endswith("საფუძველზე,")
    assert len(f["operative"]) == 5 and f["operative"][0].startswith("1.")
    assert "გასაჩივრ" in f["appeal"] and f["signed_by"] and f["signed_by_title"] == "სამსახურის უფროსი"
    assert any("30 დღის ვადაში" in d["text"] for d in f["deadline_clauses"])
    assert "სამსახურის უფროსი" not in f["operative"][-1]


def test_order_text_deficiency_and_warning():
    d = parse_order_text(fx("order_219530.txt"))
    assert d["sanction"] == "deficiency" and d["fine_gel"] is None and d["order_number"] == "N221583"
    assert d["category"] == "IV კატეგორიის საწარმო"
    assert any("10 სამუშაო დღე" in c["text"] for c in d["deadline_clauses"]) and d["appeal"]
    w = parse_order_text(fx("order_219446.txt"))
    assert w["sanction"] == "warning" and w["order_date"] == "2026-10-29" and w["fine_gel"] is None
    assert parse_order_text("")["operative"] == []


def test_sanction_order_uses_pdf_text_and_handles_404(monkeypatch):
    import pdf_text
    monkeypatch.setattr(pdf_text, "extract_pdf_text", lambda raw: {"text": fx("order_219550.txt"), "pages": 2})
    api, _ = api_with(monkeypatch, [
        (has("orderId=219550"), ok(b"%PDF-1.7 fake", headers={"Content-Disposition": 'inline; filename="402099475_2024_B4.pdf"'})),
        (has("orderId=9"), {"error": "reportal.ge answered HTTP 404", "error_code": "not_found", "status": 404}),
        (has("orderId=7"), ok(b"<!DOCTYPE html>"))])
    res = api.sanction_order(219550, max_chars=100)
    assert res["fine_gel"] == 25000 and res["filename"] == "402099475_2024_B4.pdf"
    assert len(res["text"]) == 100 and res["text_truncated"] and res["authority_level"] == 1
    assert api.sanction_order(9)["error_code"] == "not_found"
    assert api.sanction_order(7)["error_code"] == "layout_changed"
    assert api.sanction_order(0)["error_code"] == "bad_input"


# ── entity register ─────────────────────────────────────────────

def test_suggest_parses_json(monkeypatch):
    api, r = api_with(monkeypatch, [(has("Reports/Search"), lambda u, p: ok(
        fx("search_tbc.json") if p["q"] == "თიბისი" else fx("search_none.json")))])
    res = api.suggest("თიბისი")
    assert res["total"] == 10 and res["capped"] and res["items"][0]["id_code"] == "204854595"
    assert res["items"][0]["nbg_supervised"] is True and res["identity_warning"]
    assert api.suggest("zzqqxx")["items"] == []
    assert api.suggest("ab")["error_code"] == "bad_input"
    assert r.calls[0]["payload"] == {"q": "თიბისი"}


def test_search_entities_by_name_folds_in_suggestions(monkeypatch):
    api, r = api_with(monkeypatch, [(has("Reports/List"), ok(fx("list_tbc_partial.html"))),
                                    (has("Reports/Search"), ok(fx("search_tbc.json")))])
    res = api.search_entities(query="თიბისი")
    assert len(res["items"]) == 14 and res["total"] == 14 and res["has_more"] is False
    bank = res["items"][0]
    assert bank == {**bank, "id_code": "204854595", "category": "სდპ", "legal_form": "სააქციო საზოგადოება",
                    "match": "name_only"}
    assert res["suggestions"] and r.calls[0]["payload"] == {"page": 1, "orgName": "თიბისი"}


def test_search_entities_paging_window_and_last_page(monkeypatch):
    api, r = api_with(monkeypatch, [(lambda u, p: p["page"] == 1, ok(fx("list_y2024_cat1.html"))),
                                    (lambda u, p: p["page"] == 10, ok(fx("list_y2024_cat1_p10.html"))),
                                    (lambda u, p: p["page"] == 40, ok(fx("list_none.html")))])
    res = api.search_entities(year=2024, category="I")
    assert len(res["items"]) == 20 and res["has_more"] and res["total"] is None and res["total_note"]
    assert r.calls[0]["payload"] == {"page": 1, "year": "2024", "catgoryId": ["10"]}
    res = api.search_entities(year=2024, category="I", page=10)
    assert len(res["items"]) == 6 and res["has_more"] is False and res["total"] == 186
    assert api.search_entities(year=2024, category="I", page=40)["error_code"] == "bad_input"


def test_search_entities_crlf_only_answer_is_zero_hits(monkeypatch):
    assert fx("list_none.html") == "\r\n" * 7
    api, _ = api_with(monkeypatch, [(has("Reports/List"), ok(fx("list_none.html")))])
    res = api.search_entities(query="999999999")
    assert "error" not in res and res["total"] == 0 and res["items"] == []


def test_search_entities_requires_a_filter(monkeypatch):
    api, r = api_with(monkeypatch, [])
    assert api.search_entities()["error_code"] == "bad_input"
    assert api.search_entities(year=2024)["error_code"] == "bad_input"
    assert api.search_entities(category="I", legal_form="llc")["error_code"] == "bad_input"  # needs year
    assert api.search_entities(query="a")["error_code"] == "bad_input"
    assert api.search_entities(query="x", legal_form="plc")["error_code"] == "bad_input"
    assert api.search_entities(year=2024, nace=33)["error_code"] == "bad_input"
    assert r.calls == []


def test_entity_audit_group_and_chain(monkeypatch):
    api, r = api_with(monkeypatch, [(has("OrgReportsByYear"), ok(fx("byyear_bog_2024.html"))),
                                    (has("OrgReports?"), ok(fx("orgreports_get.html")))])
    res = api.entity("204378869")
    assert res["years"][0] == 2026 and 2016 in res["years"] and res["year"] == 2026
    assert res["reports_available"] is False and res["login_required_tab"] is True
    ind = res["audit"]["individual"]
    assert ind["firm_id_code"] == "204441158" and ind["partner_registration_number"] == "SARAS-A-615243"
    assert ind["partner_url"].startswith("https://www.saras.gov.ge/")
    assert ind["chain"]["registry_audit_firms"] == {"id_code": "204441158"}
    assert "consolidated" in res["audit"]
    keys = [(g["relation"], g["id_code"], g["no_longer_subsidiary_since"]) for g in res["group"]]
    assert len(keys) == len(set(keys))                       # the page repeats rows
    assert any(g["relation"] == "parent" and g["id_code"] == "405103034" for g in res["group"])
    assert any(g["share_pct"] == 99.98 for g in res["group"])
    assert any(g["no_longer_subsidiary_since"] == "2019-12-11" for g in res["group"])
    assert api.entity("204378869", 2015)["error_code"] == "bad_input"


def test_entity_empty_year_template(monkeypatch):
    api, _ = api_with(monkeypatch, [(has("OrgReportsByYear"), ok(fx("byyear_abeka_2016.html"))),
                                    (has("OrgReports?"), ok('<a data-year="2016">2016</a>'))])
    res = api.entity("404978565", 2016)
    assert res["audit"] is None and res["group"] == []


def test_entity_unknown_is_not_found(monkeypatch):
    api, _ = api_with(monkeypatch, [(has("OrgReports?"), ok("<div></div>")),
                                    (has("Report?q="), {"error": "HTTP 404", "error_code": "not_found", "status": 404})])
    assert api.entity("999999999")["error_code"] == "not_found"


def test_profile_drops_directors_and_reports_timeout(monkeypatch):
    api, r = api_with(monkeypatch, [(has("q=402099475"), ok(fx("profile_json_glovo.json"))),
                                    (has("q=204378869"), ok(fx("profile_json_bog.json"))),
                                    (has("q=404978565"), {"error": "reportal.ge did not answer within 20 s",
                                                          "error_code": "timeout", "status": None})])
    res = api.profile("402099475")
    assert "directors" not in json.dumps(res["profile"]) and res["omitted_fields"] == ["directors"]
    assert '"სახელი"' not in json.dumps(res, ensure_ascii=False)          # the director's first name
    assert res["profile"]["legal_form"] == "შპს" and res["profile"]["registration_date"] == "2018-09-06"
    bog = api.profile("204378869")
    assert bog["profile"]["issuer_code"] == "GEB" and bog["omitted_fields"] == []
    t = api.profile("404978565")
    assert t["error_code"] == "timeout" and "not found" not in t["error"]
    assert r.calls[0]["timeout"] == ReportalAPI.PROFILE_TIMEOUT and r.calls[0]["retries"] == 0


# ── PIE list, stats, filters ────────────────────────────────────

def test_pie_list_pages_and_grounds(monkeypatch):
    api, r = api_with(monkeypatch, [(lambda u, p: p.get("Sid"), ok(fx("pie_sid.html"))),
                                    (lambda u, p: p["Page"] == 1, ok(fx("pie_list_p1.html"))),
                                    (lambda u, p: p["Page"] == 15, ok(fx("pie_list_p15.html")))])
    res = api.pie_list()
    assert len(res["items"]) == 10 and res["last_page"] == 15 and res["total"] is None
    bog = api.pie_list(id_code="204378869")
    assert bog["total"] == 1 and len(bog["items"][0]["grounds"]) == 2 and bog["items"][0]["match"] == "id_confirmed"
    last = api.pie_list(page=15)
    assert last["total"] == 147
    assert api.pie_list(pie_types=["bank"])["error_code"] == "bad_input"
    api.pie_list(pie_types=["microbank", 4])
    assert r.calls[-1]["payload"]["PieTypeId"] == ["9", "4"]


def test_disclosure_stats(monkeypatch):
    api, _ = api_with(monkeypatch, [(has("Stats/List?year=2024"), ok(fx("stats_2024.html")))])
    res = api.disclosure_stats(2024)
    assert res["year"] == 2024 and res["entities_filed"] == 87010
    rows = {r["category"]: r for r in res["by_category"]}
    assert rows["I"]["published"] == 186 and rows["IV"]["published"] == 79950 and rows["სდპ"]["in_publication"] == 1
    assert api.disclosure_stats(1999)["error_code"] == "bad_input"


def test_filters_and_pie_types(monkeypatch):
    api, r = api_with(monkeypatch, [(has("/ka/Reports"), ok(fx("reports.html"))),
                                    (has("PublicOrders"), ok(fx("orders_p1.html"))),
                                    (has("/ka/Pie"), ok(fx("pie.html")))])
    res = api.filters()
    er = res["entity_register"]
    assert {"value": "04", "label": "შპს"} in er["legal_forms"] and len(er["nace_sections"]) == 22
    assert {o["value"] for o in er["categories"]} >= {"10", "50", "90"} and "2016" in er["years"]
    assert [o["value"] for o in res["orders"]["sanction_types"]] == ["100", "200", "300", "400"]
    assert len(res["pie_types"]) == 9 and res["pie_list_updated_on"] == "2026-10-01"
    n = len(r.calls)
    api.filters()
    assert len(r.calls) == n                                # cached


# ── news, pages, search, documents ──────────────────────────────

def test_news_list_and_item(monkeypatch):
    api, _ = api_with(monkeypatch, [(has("News/List?page=1"), ok(fx("news_list_p1.html"))),
                                    (has("/ka/News/samsakhurma"), ok(fx("news_item.html"))),
                                    (has("/ka/page/mmartvelobis"), ok(fx("page_mmart.html")))])
    res = api.news()
    assert len(res["items"]) == 9 and res["last_page"] == 38
    assert res["items"][0]["id"] == 2683 and res["items"][0]["date"] == "2026-06-25"
    item = api.news_item("samsakhurma_SARAS_20262032_tslebis_strategiuli_gegma_gamoakvekna")
    assert item["title"].startswith("სამსახურმა (SARAS) 2026-2032") and item["date"] == "2026-06-16"
    assert any(l["kind"] == "pdf" and "saras.gov.ge" in l["url"] for l in item["links"])
    assert "სტრატეგიული გეგმა" in item["text"] and "youtube" not in item["text"].lower()
    page = api.news_item("https://reportal.ge/ka/page/mmartvelobis-angarishgeba")
    assert page["kind"] == "page" and "საქმიანობის მიმოხილვა" in page["text"]
    assert api.news_item("https://evil.example/ka/News/x")["error_code"] == "bad_input"
    assert api.news_item("/ka/Account/Login")["error_code"] == "bad_input"


def test_site_search(monkeypatch):
    api, r = api_with(monkeypatch, [(has("q=zzqqxx"), ok(fx("sitesearch_none.html"))),
                                    (has("Base/Search"), ok(fx("sitesearch.html")))])
    res = api.site_search("ანგარიშგება")
    assert len(res["items"]) == 10 and res["last_page"] == 3 and res["items"][0]["kind"] == "news"
    assert "Base/Search?q=" in r.calls[0]["url"]
    assert api.site_search("zzqqxx")["items"] == []
    assert api.site_search("a")["error_code"] == "bad_input"


def test_documents_sections(monkeypatch):
    api, _ = api_with(monkeypatch, [(has("standards"), ok(fx("standards.html"))),
                                    (has("rms.reportal.ge"), ok(fx("rms_home.html"))),
                                    (has("VideoBlog"), ok(fx("videoblog.html"))),
                                    (has("Calculator"), ok(fx("calc.html"))),
                                    (has("auditorebi"), ok(fx("auditorebi.html")))])
    assert "standards" in api.documents()["sections"]
    st = api.documents("standards")
    assert any(i["kind"] == "legal_act" for i in st["items"]) and any("Ifrs" in i["url"] for i in st["items"])
    filing = api.documents("filing")
    assert any(i["kind"] == "pdf" for i in filing["items"]) and any(i["kind"] == "xlsx" for i in filing["items"])
    vids = api.documents("videos")
    assert len(vids["items"]) > 15 and {i["group"] for i in vids["items"]} >= {"ვიდეო ინსტრუქციები"}
    assert any(i["kind"] == "pdf" for i in api.documents("calculator")["items"])
    aud = api.documents("auditors")
    assert {i["url"] for i in aud["items"]} >= {"https://saras.gov.ge/ka/Auditors", "https://saras.gov.ge/ka/Companies"}
    assert api.documents("secret")["error_code"] == "bad_input"


# ── size category from the live law (stubbed matsne) ────────────

class StubMatsne:
    def __init__(self, override=None):
        self.data = json.loads(fx("law_3311504_art2_3.json"))
        if override:
            self.data.update(override)
        self.calls = []

    def get_article(self, article, doc_id=None, part=None, as_of_date=""):
        self.calls.append((article, doc_id, as_of_date))
        return dict(self.data[article])


def test_size_criteria_parse_from_law_text():
    crit = parse_size_criteria(json.loads(fx("law_3311504_art2_3.json"))["2"]["text"])
    assert crit["min_met"] == 2
    c = crit["categories"]
    assert c["IV"]["total_assets"] == ("le", 1e6) and c["IV"]["revenue"] == ("le", 2e6) and c["IV"]["employees"] == ("le", 10)
    assert c["III"]["revenue"] == ("le", 2e7) and c["II"]["total_assets"] == ("le", 5e7)
    assert c["I"]["employees"] == ("gt", 250) and "ქ.ა)" in c["I"]["quote"]


def test_size_criteria_refuse_to_guess():
    text = json.loads(fx("law_3311504_art2_3.json"))["2"]["text"]
    assert "error" in parse_size_criteria(text.replace("ტ.ბ) შემოსავალი 2 მილიონ", "ტ.ბ) შემოსავალი ორი"))
    assert "error" in parse_size_criteria(text.replace("50 მილიონ ლარს აღემატება", "60 მილიონ ლარს აღემატება"))
    assert "error" in parse_size_criteria("")


def test_size_category_computes_each_category():
    api = ReportalAPI(rate_limit=0, matsne=StubMatsne())
    assert api.size_category(500_000, 1_500_000, 5)["category"] == "IV"
    assert api.size_category(5e6, 15e6, 40)["category"] == "III"
    assert api.size_category(40e6, 90e6, 200)["category"] == "II"
    r = api.size_category(60e6, 120e6, 10)                 # two of three over the I thresholds
    assert r["category"] == "I" and r["status"] == "computed"
    assert r["norms"][0]["url"].startswith("https://matsne.gov.ge/") and r["two_period_rule_verified"]
    assert r["site_calculator_url"].endswith("/ka/Calculator") and r["warning"] is rp.SIZE_WARNING
    assert api.size_category(2e6, 1e6, 5)["category"] == "IV"   # 2 of 3 IV criteria met


def test_size_category_two_period_rule():
    api = ReportalAPI(rate_limit=0, matsne=StubMatsne())
    r = api.size_category(500_000, 1_500_000, 5, previous_category="III")
    assert r["status"] == "needs_input" and r["category"] is None
    r = api.size_category(500_000, 1_500_000, 5, 5e6, 15e6, 40, previous_category="III")
    assert r["status"] == "computed" and r["category"] == "III"          # previous period still III
    r = api.size_category(500_000, 1_500_000, 5, 600_000, 1_000_000, 6, previous_category="III")
    assert r["category"] == "IV"                                          # two periods outside III
    r = api.size_category(60e6, 120e6, 300, previous_category="III")
    assert r["category"] == "I" and "3(12)" in r["explanation"]           # jump of 2 categories
    assert any(n["citation"] == "მუხლი 3, პუნქტი 11" for n in r["norms"])


def test_size_category_group_pie_and_legal_form():
    api = ReportalAPI(rate_limit=0, matsne=StubMatsne())
    g = api.size_category(500_000, 1e6, 5, group=True)
    assert g["group_is_category_group"] is False and any(n["citation"] == "მუხლი 3, პუნქტი 15" for n in g["norms"])
    p = api.size_category(1e9, 1e9, 1000, pie=True)
    assert p["category"] == "I" and p["pie_note"]
    ie = api.size_category(100, 100, 1, legal_form="individual_entrepreneur")
    assert ie["is_subject"] is False and ie["subject_condition"]["quote"].startswith("ე) სუბიექტი")


def test_size_category_bad_input_and_law_failures():
    api = ReportalAPI(rate_limit=0, matsne=StubMatsne())
    assert api.size_category(-1, 0, 0)["error_code"] == "bad_input"
    assert api.size_category(float("nan"), 0, 0)["error_code"] == "bad_input"
    assert api.size_category(1, 1, 1, previous_total_assets=1)["error_code"] == "bad_input"
    assert api.size_category(1, 1, 1, previous_category="V")["error_code"] == "bad_input"
    down = ReportalAPI(rate_limit=0, matsne=StubMatsne({"2": {"error": "matsne Access Denied"}}))
    r = down.size_category(1, 1, 1)
    assert r["status"] == "not_computed" and "category" not in r
    broken = StubMatsne()
    broken.data["2"]["text"] = broken.data["2"]["text"].replace("ქ.გ)", "ქ.x)")
    r = ReportalAPI(rate_limit=0, matsne=broken).size_category(1, 1, 1)
    assert r["status"] == "not_computed" and "ქ.გ" in r["reason"]


def test_size_category_caches_law_and_passes_as_of_date():
    m = StubMatsne()
    api = ReportalAPI(rate_limit=0, matsne=m)
    api.size_category(1, 1, 1)
    api.size_category(2, 2, 2)
    assert m.calls.count(("2", 3311504, "")) == 1
    api.size_category(1, 1, 1, as_of_date="2024-01-01")
    assert ("2", 3311504, "2024-01-01") in m.calls


if __name__ == "__main__":
    from _harness import run
    run(globals())
