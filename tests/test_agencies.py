"""Offline regression tests for agencies_api.py and regulators_api.py.

Every test here feeds saved real responses (tests/fixtures/agencies/) or a
stubbed transport to the wrappers — no network I/O. Run from the repo root:

    uv run python tests/test_agencies.py
    uvx pytest -q tests/test_agencies.py
"""

import io
import json
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import agencies_api  # noqa: E402
from agencies_api import (BarEthicsAPI, CompetitionAgencyAPI, ProcurementDisputeAPI,  # noqa: E402
                          PublicDefenderAPI, RevenueServiceDisputeAPI,
                          TaxDisputeCouncilAPI, TaxGuidanceAPI)
import regulators_api as reg  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "agencies"


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def fxj(name: str):
    return json.loads(fx(name))


# ── shared transport ────────────────────────────────────────────

def test_http_4xx_keeps_the_body_and_is_not_retried(monkeypatch):
    calls = []

    def fake_urlopen(req, timeout=60):
        calls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 422, "Unprocessable Entity", {},
                                     io.BytesIO(b'{"errors":[{"key":"receiptDateTo"}]}'))

    monkeypatch.setattr(agencies_api.urllib.request, "urlopen", fake_urlopen)
    api = TaxDisputeCouncilAPI(rate_limit=0)
    out = api._fetch("https://example.invalid/x")
    assert out.startswith("ERROR: HTTP Error 422") and "receiptDateTo" in out, out
    assert len(calls) == 1


# ── InfoHub: MoF / RS dispute councils, tax guidance ─────────────

def _capture(monkeypatch, api, response=None):
    seen = []

    def fake_api(path, params=None):
        seen.append((path, dict(params or {})))
        return response if response is not None else {"meta": {"total": 0}, "data": []}

    monkeypatch.setattr(api, "_api", fake_api)
    return seen


def test_infohub_date_filter_is_the_decision_date_not_the_upload_date(monkeypatch):
    api = TaxDisputeCouncilAPI()
    seen = _capture(monkeypatch, api)
    res = api.search(date_from="2018-01-01", date_to="2019-12-31")
    params = seen[0][1]
    assert params["receiptDateFrom"] == "2018-01-01" and params["receiptDateTo"] == "2019-12-31"
    assert "fromDate" not in params and "toDate" not in params
    assert res["complete"] is True and res["date_filter"].startswith("decision date")


def test_infohub_published_filter_is_separate_and_inclusive(monkeypatch):
    api = TaxDisputeCouncilAPI()
    seen = _capture(monkeypatch, api)
    api.search(published_from="2023-03-01", published_to="2023-03-01")
    params = seen[0][1]
    # the server's toDate is a 00:00 cut-off → the wrapper adds a day to include the end date
    assert params["fromDate"] == "2023-03-01" and params["toDate"] == "2023-03-02"
    assert "receiptDateFrom" not in params


def test_infohub_input_validation():
    api = TaxDisputeCouncilAPI()
    assert "error" in api.search(date_from="2018/01/01")
    assert "error" in api.search(date_to="2018-13-45")
    assert "error" in api.search(outcome=9)
    assert "error" in api.search(page=0)
    assert "error" in api.search(search_in="body")


def test_infohub_number_also_tries_the_leading_space_variant(monkeypatch):
    api = TaxDisputeCouncilAPI()
    row = fxj("infohub_search_type16.json")["data"][0]
    seen = []

    def fake_api(path, params=None):
        seen.append(params["number"])
        hit = params["number"] == " 27627/2/2026"
        return {"meta": {"total": 1 if hit else 0}, "data": [row] if hit else []}

    monkeypatch.setattr(api, "_api", fake_api)
    res = api.search(number="27627/2/2026")
    assert seen == ["27627/2/2026", " 27627/2/2026"]
    assert res["total"] == 1 and len(res["items"]) == 1


def test_infohub_missing_document_is_not_found_not_invalid_json(monkeypatch):
    api = TaxDisputeCouncilAPI()
    monkeypatch.setattr(api, "_fetch", lambda url, **kw: "")   # HTTP 204, empty body
    res = api.get_decision(999999999)
    assert res["error"] == "document not found" and res.get("not_found") is True


def test_dispute_tools_refuse_the_other_bodys_documents(monkeypatch):
    mof_row = fxj("infohub_search_type16.json")["data"][0]          # type 16 = MoF council
    rs = RevenueServiceDisputeAPI()
    monkeypatch.setattr(rs, "_api", lambda path, params=None: dict(mof_row))
    res = rs.get_decision(mof_row["id"])
    assert res.get("wrong_type") is True and "tax_dispute_get" in res["error"]
    mof = TaxDisputeCouncilAPI()
    monkeypatch.setattr(mof, "_api", lambda path, params=None: dict(mof_row))
    ok = mof.get_decision(mof_row["id"])
    assert "error" not in ok and ok["id"] == mof_row["id"]
    guidance = TaxGuidanceAPI()      # the generic tool accepts any InfoHub document
    monkeypatch.setattr(guidance, "_api", lambda path, params=None: dict(mof_row))
    assert "error" not in guidance.get_decision(mof_row["id"])


def test_all_disputes_means_rs_plus_mof_only(monkeypatch):
    api = TaxGuidanceAPI()
    seen = _capture(monkeypatch, api)
    api.search(doc_type="all_disputes")
    assert seen[0][1]["types"] == [15, 16]           # sent as repeated types=…
    assert api._resolve_types("disputes_and_court_decisions")[0] == [1]
    assert "error" in api.search(doc_type="nope")


def test_situational_guides_exclude_the_registry_index_row(monkeypatch):
    api = TaxGuidanceAPI()
    monkeypatch.setattr(api, "_type_tree", lambda: fxj("infohub_types.json"))
    types, err = api._resolve_types("situational_guide")
    assert err is None and 780 not in types and 4 not in types and len(types) > 10
    junk = fxj("infohub_type4_junk_and_normal.json")
    seen = _capture(monkeypatch, api, {"meta": {"total": 2},
                                       "data": [junk["junk_row"], junk["normal_row"]]})
    res = api.search(doc_type="situational_guide")
    assert [it["id"] for it in res["items"]] == [junk["normal_row"]["id"]]
    assert 780 not in seen[0][1]["types"]


# ── Competition & Consumer Protection Agency ─────────────────────

def test_gcca_consumer_layout_parses_real_titles_and_dates():
    api = CompetitionAgencyAPI()
    res = api._parse_page(fx("gcca_consumer_p1.html"), "consumer", "u")
    assert res["active_page"] == 1 and res["has_next"] is True
    assert len(res["items"]) == 3
    for it in res["items"]:
        assert it["title"] and "<!--" not in it["title"] and "-->" not in it["title"], it["title"]
        assert len(it["date"]) == 10 and it["date"][4] == "-", it["date"]
    assert res["items"][0]["title"] == "თორნიკე ვაშაკიძის საქმე"
    assert res["items"][0]["date"] == "2026-11-12"


def test_gcca_page_past_the_end_is_detected(monkeypatch):
    api = CompetitionAgencyAPI()
    past = api._parse_page(fx("gcca_consumer_p66_past_end.html"), "consumer", "u")
    assert past["active_page"] == 65 and past["has_next"] is False
    first = api._parse_page(fx("gcca_consumer_p1.html"), "consumer", "u")
    pages = {1: first}
    monkeypatch.setattr(api, "_page", lambda cat, p: pages.get(p, past))
    items, reached_end, err = api._crawl("consumer", None)
    # page 2 is answered with the re-served last page (active 65 ≠ 2) → stop, no duplicates
    assert err is None and reached_end is True and len(items) == 3


def test_gcca_total_is_the_real_total_not_the_crawled_count(monkeypatch):
    api = CompetitionAgencyAPI()
    past = api._parse_page(fx("gcca_consumer_p66_past_end.html"), "consumer", "u")
    first = api._parse_page(fx("gcca_consumer_p1.html"), "consumer", "u")
    monkeypatch.setattr(api, "_page", lambda cat, p: first if p == 1 else past)
    res = api.search(category="consumer", page_size=2)
    assert res["total"] == 64 * 10 + len(past["items"])
    assert res["complete"] is True and res["truncated"] is False and len(res["items"]) == 2


def test_gcca_max_pages_cut_is_reported(monkeypatch):
    api = CompetitionAgencyAPI()
    first = api._parse_page(fx("gcca_consumer_p1.html"), "consumer", "u")
    monkeypatch.setattr(api, "_page", lambda cat, p: dict(first, active_page=p))
    res = api.search("საქმე", category="consumer", max_pages=2)
    assert res["truncated"] is True and res["complete"] is False


def test_gcca_decision_without_document_is_kept_with_a_stable_id():
    api = CompetitionAgencyAPI()
    res = api._parse_page(fx("gcca_consumer_p53_nopdf.html"), "consumer", "u")
    assert len(res["items"]) == 10
    nopdf = [it for it in res["items"] if it["pdf_url"] is None]
    assert len(nopdf) == 1 and nopdf[0]["id"].startswith("consumer:nopdf-2024-10-28-")
    again = api._parse_page(fx("gcca_consumer_p53_nopdf.html"), "consumer", "u")
    assert again["items"][[i["pdf_url"] for i in again["items"]].index(None)]["id"] == nopdf[0]["id"]


def test_gcca_unrecognised_page_is_an_error():
    api = CompetitionAgencyAPI()
    assert "error" in api._parse_page("<html><body>maintenance</body></html>", "consumer", "u")


# ── Public Defender ─────────────────────────────────────────────

def test_ombudsman_amicus_listing_parses():
    api = PublicDefenderAPI()
    items = api._parse_list(fx("ombudsman_amicus1.html"), "amicus_curiae")
    assert len(items) >= 2 and all(it["section"] == "amicus_curiae" for it in items)
    assert "amicus" in items[0]["doc_type"] and "court" in items[0]["binding"]


def test_ombudsman_listing_that_does_not_parse_is_an_error():
    api = PublicDefenderAPI()
    broken = fx("ombudsman_rec2.html").replace("<time", "<span")
    try:
        api._parse_list(broken, "recommendations")
    except ValueError as e:
        assert "structure changed" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_ombudsman_max_pages_reports_truncation(monkeypatch):
    api = PublicDefenderAPI()
    full = [api._item(id=f"x{i}", title="პოლიცია", date="2026-01-01", url=f"u{i}", summary="")
            for i in range(12)]
    monkeypatch.setattr(api, "_page", lambda sec, start, slug=None:
                        [dict(it, url=f"{slug}{start}{it['url']}") for it in full])
    res = api.search("პოლიცი", section="recommendations", max_pages=2)
    assert res["truncated"] is True and res["complete"] is False and res["total"] is None
    assert "max_pages" in res["total_note"]


def test_ombudsman_bare_slug_gets_the_section_it_was_listed_under(monkeypatch):
    api = PublicDefenderAPI()
    api._slug_section["some-proposal"] = "proposals"
    page = ('<div class="page_head"><span>4 ნოემბერი, 2026</span></div>'
            '<div class="page_body"><h3 class="news_title">წინადადება</h3>'
            '<div class="page_content"><p>ტექსტი</p></div></article>')
    monkeypatch.setattr(api, "_fetch", lambda url, **kw: page)
    d = api.get_decision("some-proposal")
    assert d["section"] == "proposals" and d["doc_type"] == "წინადადება"
    unknown = api.get_decision("never-listed")
    assert unknown["section"] is None and "section_note" in unknown


# ── Procurement disputes ────────────────────────────────────────

def test_procurement_bad_id_is_not_found(monkeypatch):
    api = ProcurementDisputeAPI()
    monkeypatch.setattr(api, "_xhr", lambda params, post=False: fx("proc_badid.html"))
    res = api.get_decision("999999999")
    assert "not found" in res["error"]


def test_procurement_get_parses_a_real_complaint(monkeypatch):
    api = ProcurementDisputeAPI()
    monkeypatch.setattr(api, "_xhr", lambda params, post=False: fx("proc_get.html"))
    res = api.get_decision("65542:1")
    assert res["number"].startswith("DIS260018547") and res["documents"]


def test_procurement_rows_parse():
    api = ProcurementDisputeAPI()
    rows = api._rows(fx("proc_list.html"))
    assert len(rows) == 3 and all(r["complainant"] and r["procuring_entity"] for r in rows)


def test_procurement_ambiguous_name_returns_candidates(monkeypatch):
    api = ProcurementDisputeAPI()
    api._session_ready = True
    monkeypatch.setattr(api, "_fetch", lambda url, **kw: fx("proc_org_mia.txt"))
    pick = api._pick("შინაგან საქმეთა სამინისტრო", "procuring_entity")
    assert "candidates" in pick and len(pick["candidates"]) > 3
    exact = api._pick("საქართველოს შინაგან საქმეთა სამინისტრო", "procuring_entity")
    assert exact["org"]["id"] == 1369
    by_id = api._pick("id:1493", "procuring_entity")
    assert by_id["org"]["id"] == 1493
    monkeypatch.setattr(api, "_run", lambda form, page: (_ for _ in ()).throw(AssertionError("searched")))
    res = api.search(procuring_entity="შინაგან საქმეთა სამინისტრო")
    assert res["ambiguous"] is True and res["candidates"]["procuring_entity"]


def test_procurement_name_that_is_also_a_bidder_falls_back_to_complainant(monkeypatch):
    api = ProcurementDisputeAPI()
    ent = {"id": 94968, "name": "შლეგელ კონსალტინგ ენჯინირს ჯორჯია", "code": "400284615"}
    bid = {"id": 94969, "name": ent["name"], "code": ent["code"]}
    monkeypatch.setattr(api, "_pick", lambda name, role: {"org": ent if role == "procuring_entity" else bid})
    forms = []

    def fake_run(form, page):
        forms.append(dict(form))
        if form["app_shems_id"]:
            return {"total_pages": 0, "rows": []}
        return {"total_pages": 1, "rows": [{"id": "1:1"}]}

    monkeypatch.setattr(api, "_run", fake_run)
    res = api.search(ent["name"])
    assert res["resolved_as"] == "complainant" and res["items"] == [{"id": "1:1"}]
    assert forms[-1]["app_claim_id"] == 94969 and forms[-1]["app_shems_id"] == 0


def test_procurement_input_validation():
    api = ProcurementDisputeAPI()
    assert "error" in api.search(date_from="2015/01/01")
    assert "error" in api.search(status=55)
    assert "error" in api.search(page=0)


# ── Bar ethics ──────────────────────────────────────────────────

def test_gba_pager_gives_the_last_page_and_past_end_is_empty_not_an_error():
    api = BarEthicsAPI()
    first = api._parse_page(fx("gba_pr.html"), "procedural_refusal")
    assert first["last_page"] == 67 and len(first["items"]) == 3
    past = api._parse_page(fx("gba_pr_past.html"), "procedural_refusal")
    assert past["items"] == [] and "error" not in past
    assert "error" in api._parse_page("<html>down</html>", "procedural_refusal")


def test_gba_supreme_court_chamber_items():
    api = BarEthicsAPI()
    res = api._parse_page(fx("gba_sc.html"), "supreme_court")
    it = res["items"][0]
    assert it["number"].startswith("დს-შ/") and it["authority_level"] == 4 and it["kind"] == "court"
    rec = api._parse_page(fx("gba_recw.html"), "recommendations_written")["items"][0]
    assert rec["number"] and "not binding" in rec["binding"]


def test_gba_query_without_category_searches_every_decision_category(monkeypatch):
    api = BarEthicsAPI()
    seen = set()

    def fake(cat, page):
        seen.add(cat)
        items = []
        if cat == "procedural_refusal" and page == 5:
            items = [api._item(id="h", title="საქმე №077/25", number="077/25", date="2025-12-11",
                               pdf_url="p", category=cat)]
        elif page < 8:
            items = [api._item(id=f"{cat}{page}", title="საქმე №001/26", number="001/26",
                               date="2026-01-01", pdf_url=f"{cat}{page}", category=cat)]
        return {"items": items, "last_page": 10}

    monkeypatch.setattr(api, "_page_res", fake)
    res = api.search("077/25")
    assert [it["number"] for it in res["items"]] == ["077/25"]
    assert res["complete"] is True and seen == set(api.DECISIONS)


def test_gba_query_stops_at_pages_older_than_the_case_year(monkeypatch):
    api = BarEthicsAPI()
    fetched = []

    def fake(cat, page):
        fetched.append((cat, page))
        year = 2027 - page            # page 1 = 2026, page 3 = 2024 …
        return {"items": [api._item(id=f"{cat}{page}", number=f"00{page}/{year % 100}",
                                    date=f"{year}-06-01", pdf_url=f"{cat}{page}")],
                "last_page": 60}

    monkeypatch.setattr(api, "_page_res", fake)
    api.search("077/25", category="procedural_refusal")
    assert max(p for _, p in fetched) == 3      # 2026, 2025, then 2024 < 2025 → stop


def test_gba_browse_total_counts_the_last_page(monkeypatch):
    api = BarEthicsAPI()
    pages = {1: {"items": [api._item(id=str(i), pdf_url=str(i)) for i in range(8)], "last_page": 3},
             3: {"items": [api._item(id="z", pdf_url="z")], "last_page": 3}}
    monkeypatch.setattr(api, "_page_res", lambda cat, page: pages[page])
    res = api.search(category="review_warning")
    assert res["total"] == 17 and res["has_more"] is True


# ── regulators_api parsers ──────────────────────────────────────

def test_comcom_list_and_detail_parse():
    api = reg.ComComAPI()
    res = api._parse_list(fx("reg_comcom_list.html"))
    assert res["items"] and res["max_offset"] and all(i["id"].startswith("solutions/") for i in res["items"])
    det = api._parse_detail(fx("reg_comcom_detail.html"), "solutions", "x")
    assert det["title"] and det["text"]
    assert "error" in api._parse_list("<html></html>")
    broken = fx("reg_comcom_list.html").replace("<h4>", "<h5>", 1)
    assert "error" in api._parse_list(broken)


def test_gnerc_list_parses_with_exact_total():
    api = reg.GnercAPI()
    res = api._parse_list(fx("reg_gnerc_list.html"))
    assert res["total"] == 244 and len(res["items"]) == 3 and all(i["pdf_url"] for i in res["items"])
    assert "error" in api._parse_list("<html>no counter</html>")


def test_hcoj_list_parses():
    res = reg.HcojAPI()._parse_list(fx("reg_hcoj_list.html"))
    assert res["total"] == 4494 and res["items"]


def test_nbg_parsers():
    acts = reg.NbgLegalActsAPI()._parse_list(fxj("reg_nbg_legalacts_list.json"))
    assert acts["total"] > 0 and acts["items"][0]["title"]
    sanc = reg.NbgSanctionsAPI()._parse_list(fxj("reg_nbg_sanctions_list.json"))
    assert sanc["total"] > 0 and sanc["items"][0]["id"]
    assert "error" in reg.NbgSanctionsAPI()._parse_list({"unexpected": True})
    meas = reg.NbgSupervisoryMeasuresAPI()._parse_page(fxj("reg_nbg_measures_page.json"), "consumer", "s")
    assert meas["items"] and all(i["date"] and i["pdf_url"] for i in meas["items"])


def test_csb_library_parses_newest_first():
    res = reg.CivilServiceBureauAPI()._parse_list(fx("reg_csb_getdocuments.json"))
    dates = [i["date"] for i in res["items"]]
    assert len(dates) == 20 and dates == sorted(dates, reverse=True)
    try:
        reg.CivilServiceBureauAPI()._parse_list('{"nope": 1}')
    except ValueError as e:
        assert "structure changed" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_regulators_validate_inputs():
    for api in (reg.ComComAPI(), reg.NbgLegalActsAPI(), reg.HcojAPI(), reg.GnercAPI()):
        assert "error" in api.search(date_from="2025-13-01")
        assert "error" in api.search(page=0)


# ── State Audit Office: a report page states the period, not the audit type ─────────

_SAO_HEAD = ('<div class="report-view"><span class="report-title">ანგარიში X</span>'
             '<span class="bottom-subtitle"><span>პერიოდი:</span><span> 2025 </span></span>%s'
             '<a id="report_review_tab" href="#report_review">მიმოხილვა</a>'
             '<div id="report_review"><div class="article-content"><p>ტექსტი</p></div></div>'
             # a card of ANOTHER report further down the same page
             '<span class="bottom-subtitle"><span>ტიპი:</span><span>შესაბამისობის აუდიტი</span></span>'
             '<span class="bottom-subtitle"><span>პერიოდი:</span><span>2023</span></span></div>')


def _sao(page):
    from sao_api import StateAuditAPI
    api = StateAuditAPI()
    api._fetch = lambda url, *a, **kw: page
    return api.get_report("https://www.sao.ge/ka/ანგარიშები/x20261016055911801ka.html")


def test_sao_report_never_takes_the_audit_type_of_a_related_report():
    res = _sao(_SAO_HEAD % "")
    assert "error" not in res, res
    assert res["audited_period"] == "2025"                 # its own header, not the card's 2023
    assert res["audit_type"] is None and "search row" in res["audit_type_note"]


def test_sao_report_reads_its_own_audit_type_when_the_header_has_one():
    own = '<span class="bottom-subtitle"><span>ტიპი:</span><span>ფინანსური აუდიტი</span></span>'
    res = _sao(_SAO_HEAD % own)
    assert res["audit_type"] == "ფინანსური აუდიტი" and "audit_type_note" not in res


# ── State Audit Office: annual activity reports (numeric entities, pager, query) ──

def _sao_annual_router(seen, page_map=None):
    page_map = page_map or {}

    def fake(url, *a, **kw):
        seen.append(url)
        name = "sao_annual_reports_p2.html" if "page=2" in url else \
            "sao_annual_reports_p1.html"
        name = page_map.get(url, name)
        return fx(name) if isinstance(name, str) else name
    return fake


def test_sao_annual_reports_numeric_entities_pager_and_local_query():
    from sao_api import StateAuditAPI
    api = StateAuditAPI(rate_limit=0)
    seen = []
    api._fetch = _sao_annual_router(seen)
    res = api.annual_reports()
    assert "error" not in res, res
    assert res["section"] == "annual_reports" and res["page"] == 1
    assert res["total_pages"] == 2 and res["has_more"] is True
    assert res["url"] == "https://www.sao.ge/ka/about-us/Annual-Reports"
    assert seen == [res["url"]]
    assert len(res["items"]) == 2
    first, second = res["items"]
    assert first["year"] == 2025 and "2025" in first["title"]
    assert first["title"] == "სახელმწიფო აუდიტის სამსახურის 2025 წლის საქმიანობის ანგარიში"
    assert first["pdf_url"].startswith("https://www.sao.ge/Uploads/2026/6/")
    assert " " not in first["pdf_url"] and "&" not in first["pdf_url"]
    assert "%E1%83%A1" in first["pdf_url"] and first["pdf_url"].endswith("2025.pdf")
    assert first["url"] == res["url"] and first["authority_level"] == 1
    assert first["doc_type"] == "annual activity report" and first["body"] == api.BODY
    assert first["filename"] == "სახელმწიფო 2025.pdf"
    # the second label also carried numeric entities
    assert second["year"] == 2024 and second["title"].startswith("სახელმწიფო 2024")
    assert second["pdf_url"].endswith("2024.pdf")

    res2 = api.annual_reports(page=2)
    assert res2["page"] == 2 and res2["total_pages"] == 2 and res2["has_more"] is False
    assert [it["year"] for it in res2["items"]] == [2018, 2017]
    assert seen[-1] == "https://www.sao.ge/ka/about-us/Annual-Reports?page=2"

    seen.clear()
    queried = api.annual_reports(query="2018")
    assert queried["total"] == 1 and queried["pages_scanned"] == 2
    assert queried["items"][0]["year"] == 2018
    assert len(seen) == 2
    assert api.annual_reports(query="არარსებული")["total"] == 0

    bad = api.annual_reports(page=0)
    assert "error" in bad and "page" in bad["error"]
    assert "error" in api.annual_reports(page="bad")
    assert "error" in api.annual_reports(page=True)


def test_sao_annual_reports_layout_http_and_past_end():
    from sao_api import StateAuditAPI
    api = StateAuditAPI(rate_limit=0)
    api._fetch = lambda url, *a, **kw: "<html><body>maintenance</body></html>"
    err = api.annual_reports()
    assert "error" in err and "structure" in err["error"]

    api._fetch = lambda url, *a, **kw: "ERROR: HTTP Error 500: Internal Server Error"
    err = api.annual_reports(page=2)
    assert "error" in err and "HTTP Error 500" in err["error"]

    # past the last page: no link-list, only the pager (page 3 > last page 2)
    pager_only = ('<div class="pagination-container"><ul class="pagination">'
                  '<li><a href="https://www.sao.ge/x?page=1&amp;">1</a></li>'
                  '<li><a href="https://www.sao.ge/x?page=2&amp;">2</a></li>'
                  '</ul></div>')
    api._fetch = lambda url, *a, **kw: pager_only
    past = api.annual_reports(page=3)
    assert "error" not in past and past["items"] == []
    assert past["total_pages"] == 2 and past["has_more"] is False
    assert "past the last page" in past["note"]


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _harness import run
    run(globals())
