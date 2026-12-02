"""Offline regression tests for procurement_api.py (State Procurement Agency and linked systems).

Every test feeds saved real responses (tests/fixtures/procurement/, personal data replaced by
synthetic values) or a stubbed transport to the wrappers — no network I/O. Run from the repo root:

    uv run python tests/test_procurement.py
    uvx pytest -q tests/test_procurement.py
"""

import re
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import procurement_api as pa  # noqa: E402
from procurement_api import (ConstructionPricesAPI, DrcSiteAPI, EProcurementAPI,  # noqa: E402
                             ProcurementAgencySiteAPI)

FIX = Path(__file__).resolve().parent / "fixtures" / "procurement"


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def _stub(api, name):
    seen = []

    def fake(url, data=None, headers=None, retries=2, json_body=None, method=None):
        seen.append(url)
        return fx(name) if isinstance(name, str) else name(url)
    api._fetch = fake
    return seen


# ══════════════════════════ e-procurement (tenders.procurement.gov.ge) ══════════════════════════

ROUTES = {
    "search_app": "tenders_search.html", "app_main": "tender_main.html", "app_bids": "tender_bids.html",
    "view_bid": "bid_history.html", "app_tdocs": "tender_tdocs.html", "app_docs": "tender_docs.html",
    "agency_docs": "tender_results.html", "agr_docs": "tender_contract.html", "ssp": "dlg_ssp.html",
    "ssp_list": "cmr_search.html", "search_con": "con_search.html", "application": "con_view.html",
    "smp": "dlg_ssp.html", "smp_list": "smp_search.html", "splan": "dlg_ssp.html",
    "splan_list": "plans_search.html", "get_plan_details": "plan_view.html", "search_qep": "mrs_search.html",
    "qep_main": "mrs_view.html", "profile": "org_profile.html", "lastevents": "latest_events.html",
}


def _ep(monkeypatch, overrides=None, page_html=None):
    """EProcurementAPI with a fake transport: routes by the `action` of the POST form / query."""
    pa._SpaSession._cache.clear()
    api = EProcurementAPI(rate_limit=0)
    log = []
    routes = dict(ROUTES, **(overrides or {}))

    def fake(url, data=None, headers=None, retries=2, json_body=None, method=None):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
        log.append((url, dict(data) if data else None))
        if url.endswith("/public/?lang=ge"):
            return fx("tenders_home.html")
        if "list_org.php" in url:
            return routes.get("list_org", "")
        if "list_org_by_name.php" in url:
            return routes.get("list_org_by_name", "")
        if "cpv_search.php" in url:
            return routes.get("cpv", "")
        action = (data or {}).get("action") or q.get("action")
        if page_html and data is None and any(k in q for k in ("page", "ssp_page", "smp_page", "splan_page")):
            return page_html
        if action == "view":
            return fx("cmr_view.html" if "ssp_controller" in url else "smp_view.html")
        target = routes[action]
        return target if target.startswith(("<", "ERROR")) or "\n" in target else fx(target)

    monkeypatch.setattr(api, "_fetch", fake)
    api.log = log
    return api


def test_tender_search_parses_rows_and_total(monkeypatch):
    api = _ep(monkeypatch)
    r = api.search_tenders(status=140, date_from="2026-06-01", date_to="2026-06-30")
    assert r["total"] == 73 and r["total_pages"] == 19 and r["page_size"] == 4
    first = r["items"][0]
    assert first["id"] == 688812 and first["number"] == "NAT260011413"
    assert first["cpv"]["code"] == "33600000" and first["estimated_value"] == 70400.0
    assert first["url"].endswith("?go=688812&lang=ge") and r["warning"]
    form = api.log[-1][1]
    assert form["app_status"] == 140
    assert form["app_date_from"] == "01.06.2026" and form["app_date_tlll"] == "01.07.2026"  # exclusive end + 1


def test_tender_search_validates_before_any_request(monkeypatch):
    api = _ep(monkeypatch)
    for bad in (dict(status=999), dict(procedure_type="XYZ"), dict(date_from="2026-13-40"),
                dict(date_from="2026-06-02", date_to="2026-06-01"), dict(page=0), dict(amount_from="abc"),
                dict(supplier_result="won"), dict(date_type="nope")):
        res = api.search_tenders(**bad)
        assert res["error_code"] == "bad_input", bad
    assert api.log == []


def test_tender_search_number_prefix_is_filtered_locally(monkeypatch):
    api = _ep(monkeypatch)
    r = api.search_tenders(number="SPA260011413")       # the site matches the digits only
    assert all(i["number"] == "SPA260011413" for i in r["items"]) and "number_note" in r


def test_tender_search_page_two_posts_then_gets(monkeypatch):
    page2 = re.sub(r"\(გვერდი:\s*1/19\)", "(გვერდი: 2/19)", fx("tenders_search.html"))
    api = _ep(monkeypatch, page_html=page2)
    r = api.search_tenders(status=140, page=2)
    assert r["page"] == 2 and r["items"]
    assert api.log[-2][1]["action"] == "search_app"            # filter POST
    assert "action=search_app&page=2" in api.log[-1][0]          # then the page GET
    r = api.search_tenders(status=140, page=500)                 # past the end: no page request
    assert r["items"] == [] and "past the last page" in r["note"]


def test_tender_search_resolves_organisation(monkeypatch):
    api = _ep(monkeypatch, {"list_org": "69238|შპს ნიუ ლაბი|416341202|\n"})
    r = api.search_tenders(supplier="416341202", supplier_result="won")
    form = [f for _, f in api.log if f and f.get("action") == "search_app"][-1]
    assert form["app_monac_id"] == 69238 and form["app_particip_status_id"] == 200
    assert r["resolved"]["supplier"]["code"] == "416341202"


def test_ambiguous_organisation_is_not_searched(monkeypatch):
    api = _ep(monkeypatch, {"list_org": "1|შპს ალფა|400000001|\n2|შპს ალფა ჯგუფი|400000002|\n"})
    r = api.search_tenders(procuring_entity="ალფა ჯ")
    assert r["error_code"] == "ambiguous" and len(r["candidates"]) == 2
    assert not any(f and f.get("action") == "search_app" for _, f in api.log)
    r = api.search_tenders(procuring_entity="შპს ალფა")            # exact name wins
    assert r.get("resolved", {}).get("procuring_entity", {}).get("org_id") == 1


def test_tender_card_drops_officials(monkeypatch):
    api = _ep(monkeypatch)
    t = api.tender(688812)
    assert t["number"] == "NAT260022868" and t["procuring_entity_org_id"] == 1929
    assert t["estimated_value"] == 32000.0 and t["category"]["code"] == "71300000"
    assert t["recorded_at"] == "2026-10-12 14:28" and t["last_modified_at"] == "2026-11-02 22:08"
    assert "თანამშრომელი" not in str(t)                         # the officials' (redacted) names never appear


def test_tender_card_unknown_id(monkeypatch):
    api = _ep(monkeypatch, {"app_main": "<table><tr><td>x</td><td>y</td></tr></table>"})
    assert api.tender(1)["error_code"] == "not_found"
    assert api.tender("abc")["error_code"] == "bad_input"


def test_bids_history_and_bidder_documents(monkeypatch):
    api = _ep(monkeypatch)
    b = api.tender_bids(688812)
    assert b["total"] == 2 and b["bids"][1]["last_offer"] == 54400.0 and b["bids"][1]["bid_id"] == 790382
    h = api.bid_history(688812, 790382)
    assert h["offers"] == [{"amount": 54400.0, "at": "2026-06-15 12:38"}]
    d = api.tender_bidder_documents(688812)
    assert d["total"] == 3 and d["documents"][0]["url"].startswith("https://tenders.procurement.gov.ge/public/library/files.php")


def test_tender_documents_pages_text_and_scrubs_contacts(monkeypatch):
    api = _ep(monkeypatch)
    d = api.tender_documents(688812, max_chars=500)
    assert d["files"] and len(d["text"]) == 500 and d["next_offset"] == 500
    whole = api.tender_documents(688812, max_chars=20000)
    assert "500000000" not in whole["text"] and "info@example.com" not in whole["text"]
    assert "[contact details omitted]" in whole["text"]


def test_tender_results_and_contract(monkeypatch):
    api = _ep(monkeypatch)
    r = api.tender_results(688812)
    assert r["decisions"] == [{"date": "2026-11-20 20:59", "bidder": "შპს ლიფტის კომპანია",
                               "decision": "დისკვალიფიკაცია ტექნიკური დოკუმენტაციის გამო"}]
    assert r["documents"] and "თანამშრომელი" not in str(r)
    c = api.tender_contract(688812)
    k = c["contracts"][0]
    assert k["supplier"] == "შპს ნიუ ლაბი" and k["supplier_org_id"] == 69238 and k["amount"] == 54400.0
    assert k["valid_from"] == "2026-07-01" and k["valid_to"] == "2027-01-31"
    assert k["contract_url"].endswith("mode=contract&file=664747")
    assert c["payments"]["paid_amount"] == 54400.0 and c["payments"]["paid_percent"] == 100.0
    assert c["payments"]["items"][0]["paid_on"] == "2026-08-31"
    assert "თანამშრომელი" not in str(c)


def test_cmr_search_flags_individual_suppliers(monkeypatch):
    api = _ep(monkeypatch)
    r = api.search_cmr(date_from="2026-12-01", date_to="2026-12-02")
    assert r["total"] == 2856595 and r["page_size"] == 5
    persons = [i for i in r["items"] if "supplier_personal_number" in i]
    assert persons and all(i["supplier_kind"] == "natural_person_or_ie" for i in persons)
    form = [f for _, f in api.log if f and f.get("action") == "ssp_list"][-1]
    assert form["ssp_date_tlll"] == "02.12.2026"                    # CMR end date is inclusive
    assert any("action=ssp" in u for u, f in api.log if f is None)   # the dialog is opened first


def test_cmr_supplier_by_name_is_name_only(monkeypatch):
    api = _ep(monkeypatch, {"list_org_by_name": "x|ფიზიკური პირი|01001000001|\n"})
    r = api.search_cmr(supplier="ფიზიკური პირი")
    assert r["identity_warning"] and all(i.get("match") == "name_only" for i in r["items"] if "supplier" in i)
    r = api.search_cmr(supplier="416341202")
    assert all(i.get("match") == "id_confirmed" for i in r["items"] if "supplier" in i)
    api2 = _ep(monkeypatch, {"list_org_by_name": "x|ა|01001000001|\nx|ა|01001000002|\n"})
    assert api2.search_cmr(supplier="ააა")["error_code"] == "ambiguous"


def test_cmr_record(monkeypatch):
    api = _ep(monkeypatch)
    c = api.cmr(3183662)
    assert c["number"] == "CMR260141908" and c["supplier_id_code"] == "416341202"
    assert c["legal_basis"] == ["მონეტარული ზღვრის დაცვით"] and c["contract_value"] == 3458.0
    assert c["document"]["number"] == "1-7" and c["files"][0]["url"].endswith("type=0")
    api = _ep(monkeypatch)
    monkeypatch.setattr(api, "_call", lambda *a, **k: (pa._strip_noise(fx("cmr_view_unknown.html")), None))
    assert api.cmr(1)["error_code"] == "not_found"


def test_con_search_and_contract(monkeypatch):
    api = _ep(monkeypatch)
    r = api.search_con()
    assert r["total"] == 139783 and r["items"][0]["registration_number"] == "CON220000397-03571"
    c = api.con_contract(718132)
    assert c["contract_number"] == "1/21" and c["supplier_org_id"] == 2614
    assert c["funding"] == [{"share": "100%", "source": "ადგილობრივი თვითმართველი ერთეულის ბიუჯეტი"}]
    assert c["documents"][0]["kind"] == "ხელშეკრულება" and c["payments"] == []


def test_smp_search_and_request(monkeypatch):
    api = _ep(monkeypatch)
    r = api.search_smp(status=130)
    assert r["total"] == 46286 and r["items"][0]["number"] == "SMP260003648"
    assert r["items"][0]["amount"] == 3693462.14
    s = api.smp(82639)
    assert s["number"] == "SMP260003648" and s["status"] == "გამოქვეყნებულია"
    assert s["files"] and s["questionnaire"].startswith("1.")
    assert api.search_smp(status=1)["error_code"] == "bad_input"


def test_plans(monkeypatch):
    api = _ep(monkeypatch)
    r = api.search_plans(year=2026)
    assert r["total"] == 4014 and r["items"][0]["number"] == "P260000375"
    p = api.plan(2616819)
    line = p["lines"][0]
    assert p["number"] == "P260000353" and line["cpv"]["code"] == "22800000"
    assert line["estimated_value"] == 221.0 and line["recorded_at"] == "2026-10-24 11:34"
    assert "თანამშრომელი" not in str(p)


def test_market_research(monkeypatch):
    api = _ep(monkeypatch)
    r = api.search_market_research(date_to="2026-12-02")
    assert r["total"] == 38847 and r["items"][0]["number"] == "MRS260075867"
    form = [f for _, f in api.log if f and f.get("action") == "search_qep"][-1]
    assert form["qep_date_till"] == "03.12.2026"                      # exclusive end
    m = api.market_research(100790)
    assert m["number"] == "MRS260075867" and m["procuring_entity_org_id"] == 7535 and m["files"]


def test_org_profile_drops_contacts(monkeypatch):
    api = _ep(monkeypatch)
    p = api.org_profile(69238)
    assert p["name"] == "შპს ნიუ ლაბი" and p["code"] == "416341202" and p["cpv_areas"]
    flat = str(p)
    assert "000000000" not in flat and "info@example.com" not in flat and "თანამშრომელი" not in flat


def test_org_find_and_cpv(monkeypatch):
    api = _ep(monkeypatch, {"list_org": "69238|შპს ნიუ ლაბი|416341202|\n",
                            "cpv": "33600000|ფარმაცევტული პროდუქტები|1|2|3|3|0|\n"})
    r = api.find_organizations("416341202")
    assert r["items"][0]["org_id"] == 69238 and r["items"][0]["match"] == "id_confirmed"
    c = api.cpv_search("ფარმაცევტული")
    assert c["items"] == [{"code": "33600000", "name": "ფარმაცევტული პროდუქტები", "level": 3, "leaf": False}]
    assert api.cpv_search("33600000")["error_code"] == "bad_input"


def test_classifiers_and_cpv_division(monkeypatch):
    api = _ep(monkeypatch)
    c = api.classifiers()
    assert "app_status" in c["fields"] and len(c["cpv_divisions"]) > 200
    api.search_tenders(cpv_division="03100000")
    form = [f for _, f in api.log if f and f.get("action") == "search_app"][-1]
    assert form["app_basecode"] not in (0, "0", "")
    assert api.search_tenders(cpv_division="12345678")["error_code"] == "bad_input"


def test_latest_events(monkeypatch):
    api = _ep(monkeypatch)
    e = api.latest_events()
    assert e["events"] and e["events"][0]["number"].startswith(("CON", "NAT", "SPA"))


def test_blocks_and_errors_are_structured(monkeypatch):
    api = _ep(monkeypatch, {"app_main": '<div class="g-recaptcha"></div>'})
    assert api.tender(5)["error_code"] == "captcha_required"
    api = _ep(monkeypatch, {"app_main": "ERROR: HTTP Error 403: Forbidden"})
    assert api.tender(5)["error_code"] == "blocked"


def test_comment_captcha_is_not_a_block(monkeypatch):
    # SMP pages carry an image captcha for POSTING comments; reading must still work
    page = fx("smp_view.html") + ("<script>$('#recaptcha').button();var captcha = $('#profile_captcha').val();"
                                  "$('#captcha').html('<img src=\\'library/captcha.php\\'>');</script>")
    api = _ep(monkeypatch)
    monkeypatch.setattr(api, "_fetch", lambda url, *a, **k: fx("tenders_home.html") if url.endswith("?lang=ge") else page)
    assert api.smp(82639)["number"] == "SMP260003648"


def test_unknown_tender_and_failed_site_count(monkeypatch):
    api = _ep(monkeypatch, {"app_main": "<table><tr><td>განცხადების ნომერი</td><td>N/A</td></tr></table>"})
    assert api.tender(999999999)["error_code"] == "not_found"
    api = _ep(monkeypatch, {"splan_list": "<table><tr><td>ჩანაწერები არ არის</td></tr></table>"
                                          "[var.prec_count] ჩანაწერი (გვერდი: 1/0)"})
    assert api.search_plans(year=2026)["error_code"] == "site_error"


def test_cache_and_class_level_pacing(monkeypatch):
    api = _ep(monkeypatch)
    api.tender(688812)
    n = len(api.log)
    other = EProcurementAPI(rate_limit=0)
    monkeypatch.setattr(other, "_fetch", lambda *a, **k: "should not be called")
    assert other.tender(688812)["number"] == "NAT260022868"      # class-level cache
    assert len(api.log) == n
    assert EProcurementAPI.MIN_INTERVAL >= 1.5 and EProcurementAPI().rate_limit >= 1.5


def test_strip_noise():
    raw = ("<p>a</p>[8] Undefined offset: 1<br/>File: /var/www/html/x.php - Line:12"
           "<p>b</p>TinyButStrong Error x 'noerr'.<p>c</p>")
    assert pa._strip_noise(raw) == "<p>a</p><p>b</p><p>c</p>"


# ══════════════════════════ procurement.gov.ge, drc.gov.ge, cpp ══════════════════════════

def test_site_news_and_query():
    s = ProcurementAgencySiteAPI(rate_limit=0)
    _stub(s, "site_news.html")
    r = s.news()
    assert r["total_pages"] == 272 and r["items"][0]["url"].startswith("https://procurement.gov.ge/ka/n/News/")
    seen = _stub(s, "site_news_q.html")
    r = s.news(query="ტენდერი")
    assert "q=" in seen[-1] and r["query"] == "ტენდერი" and r["total_pages"] == 68
    assert s.news(query="ab")["error_code"] == "bad_input"
    _stub(s, "site_news_past.html")
    assert "beyond the last page" in s.news(page=999)["error"]


def test_site_entry_and_guidance():
    s = ProcurementAgencySiteAPI(rate_limit=0)
    _stub(s, "site_entry.html")
    e = s.entry("https://procurement.gov.ge/ka/n/News/news196")
    assert e["title"] and e["date"] == "2026-11-30" and e["text"]
    assert s.entry("https://evil.example/ka/n/x")["error_code"] == "bad_input"
    seen = _stub(s, "site_page_legalacts.html")
    g = s.guidance("legal_acts", limit=3)
    assert seen[-1].endswith("/ka/page/legalacts62ea792f-daaf-4102-ade8-f35b9885aa54")
    assert g["total"] == 7 and len(g["items"]) == 3 and g["has_more"] is True
    assert all(i["kind"] == "file" for i in g["items"]) and not g["text"].startswith("id=")
    assert {x["key"] for x in s.guidance_sections()["sections"]} >= {"legal_acts", "manuals", "dispute_council"}
    assert s.guidance("bad slug!")["error_code"] == "bad_input"


def test_drc_library_and_posts():
    d = DrcSiteAPI(rate_limit=0)
    assert len(d.library()["categories"]) == 5
    _stub(d, "drc_library_acts.html")
    lib = d.library("legal_acts")
    assert lib["total"] >= 5 and lib["items"][0]["url"].startswith("https://drc.gov.ge/iBase/file/")
    _stub(d, "drc_library_practice.html")
    empty = d.library("generalized_practice")
    assert empty["total"] == 0 and "no documents" in empty["note"]
    _stub(d, "drc_posts.html")
    p = d.posts()
    assert p["total_pages"] == 2 and p["items"][0]["date"] == "2025-10-02" and len(p["items"]) == 10
    seen = _stub(d, "drc_posts.html")                      # page 2 that re-serves page 1
    assert "re-served" in d.posts(2)["error"] and seen[-1].endswith("/posts/page/2")
    _stub(d, "drc_post.html")
    post = d.post("https://drc.gov.ge/post/x")
    assert post["date"] == "2023-09-04" and "ღია სხდომაზე" in post["text"]
    assert d.library("x")["error_code"] == "bad_input"


def test_construction_prices():
    c = ConstructionPricesAPI(rate_limit=0)
    _stub(c, "cpp_home.html")
    cat = c.catalogue()
    assert cat["total"] == 15 and cat["tables"][0]["year"] == 2026 and cat["tables"][0]["records"] == 27
    seen = _stub(c, "cpp_search.json")
    s = c.search("ბეტონი", per_page=500)
    assert "per_page=50" in seen[-1] and len(s["items"]) == 5 and s["items"][0]["values"]["კოდი"] == "GE110300"
    _stub(c, "cpp_table.html")
    t = c.table("a1b2c3d4-0000-1111-2222-333344445555")
    assert t["columns"][1] == "დასახელება" and t["rows"][0]["დასახელება"] == "მიწის სამუშაოები"
    assert c.table("not-a-uuid")["error_code"] == "bad_input"
    assert c.search("a")["error_code"] == "bad_input"


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _harness import run
    run(globals())
