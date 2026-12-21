"""Offline tests for business_dossier.py (fake wrappers + a fake website fetcher, no network).

Synthetic data only (ID codes 4000000NN, phones +995 555 00 00 NN, "გიორგი მაგალითაძე", personal
number 01001000001, hosts *.example.ge). Covers the pure HTML analyzer, the website profile
(cache, SSRF guard, robots.txt, contact page, bad input), the dossier (parallel assembly, name
resolution, ambiguity, the personal-number rule, failed / unconfigured / inapplicable sections,
flags, provenance) and the two MCP tools.

Run:  uv run python tests/test_business_dossier.py      (or: pytest -q tests/test_business_dossier.py)
"""

import copy
import json
import os
import re
import sys
import tempfile
import threading
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import business_api  # noqa: E402
import business_dossier  # noqa: E402
import court_api  # noqa: E402
from business_common import WARNING  # noqa: E402
from business_dossier import BusinessDossier, analyze_website_html  # noqa: E402

PN = "0100100000" + "1"                  # synthetic personal number (runtime-built, no literal 11-digit)
ID1, ID2 = "400000001", "400000002"
SITE = "https://kolkheti.example.ge"

RICH = """<!doctype html><html lang="ka"><head><title>სასტუმრო კოლხეთი &amp; სპა</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="სასტუმრო ბათუმში, ზღვის პირას">
<meta name="generator" content="WordPress 6.5"><meta property="og:title" content="Kolkheti">
<link rel="alternate" hreflang="en" href="/en/"><link rel="stylesheet" href="/wp-content/themes/x/style.css">
<script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"Hotel","name":"Kolkheti"},
{"@type":["WebSite","Thing"]}]}</script>
<script async src="https://www.googletagmanager.com/gtag/js?id=G-1"></script><script>fbq('init','1');</script>
</head><body class="woocommerce-page">
<p>სასტუმრო კოლხეთი ბათუმში გთავაზობთ კომფორტულ ნომრებს ზღვის ხედით და საუკეთესო მომსახურებას.</p>
<a href="/ru/">Русский</a> <a href="https://www.booking.com/hotel/ge/kolkheti.html">Booking</a>
<a href="/booking/">დაჯავშნა</a> <form class="woocommerce-checkout" action="https://ecommerce.example.ge/tbcpay"></form>
<a href="https://wa.me/995555000001">WhatsApp</a> <script src="https://embed.tawk.to/1/default"></script>
<a href="tel:+995555000001">ზარი</a> <a href="mailto:info@kolkheti.example.ge">მოგვწერეთ</a>
<a href="https://facebook.com/kolkheti">fb</a> <a href="/contact">კონტაქტი</a>
<p>დირექტორი: გიორგი მაგალითაძე, პ/ნ 01001000001</p></body></html>"""
BARE = "<html><head><title>Old site</title></head><body><p>Welcome.</p></body></html>"
CONTACT = ('<html><body><a href="tel:+995555000002">tel</a> <a href="mailto:info@kolkheti.example.ge">m</a>'
           '<a href="mailto:sales@kolkheti.example.ge">s</a></body></html>')
ALL_GAPS = ["no_https", "no_mobile_viewport", "no_meta_description", "no_structured_data", "no_booking_detected",
            "no_payment_detected", "no_chat_widget", "no_analytics", "single_language_only"]


def no_pn(obj):
    dump = json.dumps(obj, ensure_ascii=False)
    assert PN not in dump, dump[max(0, dump.find(PN) - 120):dump.find(PN) + 40]
    assert not re.search(r"(?<![+\d])\d{11}(?!\d)", dump)
    return dump


# ── fakes ─────────────────────────────────────────────────────
class Web:
    """A scripted `_fetch_public`: {url: text | (status, error_code)}; an unknown URL is HTTP 404."""

    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def __call__(self, url, max_bytes=0):
        self.calls.append(url)
        hit = self.pages.get(url, self.pages.get(url.rstrip("/"), (404, "not_found")))
        if isinstance(hit, tuple):
            return None, url, hit[0], {"error": f"HTTP {hit[0]}" if hit[0] else "URLError: down", "error_code": hit[1]}
        return hit, url, 200, None


class Wrapper:
    """A scripted wrapper: every method answers `answers[method]` (dict, or a callable of the kwargs)."""

    def __init__(self, behavior="ok", release=None, **answers):
        self.answers, self.behavior, self.release, self.calls = answers, behavior, release, []

    def __getattr__(self, method):
        if method.startswith("_") or method not in self.answers:
            raise AttributeError(method)

        def call(*args, **kw):
            self.calls.append((method, args, kw))
            if self.behavior == "raise":
                raise RuntimeError("boom")
            if self.behavior == "error":
                return {"error": "HTTP 503 from the source", "error_code": "http_error"}
            if self.behavior == "hang":
                self.release.wait(30)
            a = self.answers[method]
            return copy.deepcopy(a(*args, **kw) if callable(a) else a)
        return call

    def n(self, method):
        return sum(c[0] == method for c in self.calls)


COMPANY = {"found": True, "match": "id_code", "query": {"id_code": ID1}, "name": "Hotel Kolkheti",
           "legal_name": "შპს კოლხეთი", "id_code": ID1, "legal_form": "შპს", "nace": "55.10.1 სასტუმროები",
           "size": "მცირე", "city": "ბათუმი", "address": "ბათუმი, რუსთაველის ქ. 1", "phones": ["+995555000001"],
           "emails": [], "website": SITE, "socials": [], "director": "გიორგი მაგალითაძე", "categories": [],
           "company_key": f"id:{ID1}", "missing_sources": [], "warning": WARNING,
           "sources": [{"source": "geostat", "source_url": "https://br.geostat.ge/", "source_id": ID1},
                       {"source": "yell", "source_url": "https://yell.example.ge/1", "source_id": "1"}]}
CI_CARD = {"found": True, "company_id": 77, "id_code": ID1, "name": "შპს კოლხეთი", "legal_form": "შპს",
           "status": "აქტიური", "registered": "2015-01-01", "address": "ბათუმი, რუსთაველის ქ. 1",
           "email": "office@example.ge", "data_as_of": "2026-11-01",
           "current_persons": [{"person_id": 5, "name": "გიორგი მაგალითაძე", "id_number": PN, "role": "დირექტორი",
                                "share": "100%"}],
           "shareholders": [{"name": "გიორგი მაგალითაძე", "idNumber": PN, "share": 100, "note": f"პ/ნ {PN}"}],
           "owns": [{"companyName": "შპს შვილობილი", "idCode": ID2}], "owns_total": 1,
           "sanctions": [], "procurement_blacklist": [], "asset_declarations": [{"x": 1}],
           "construction_permits": [{"number": "N-12", "address": "ბათუმი", "applicant_id_number": PN,
                                     "text": f"განმცხადებელი {PN}"}],
           "beneficiaries": [{"personName": "გიორგი მაგალითაძე"}, {"personName": "ნინო Example"}],
           "manufactured_in_georgia": [{"product": "ღვინო"}],
           "privatization": [{"object": "ქონება"}], "privatization_count": 2,
           "direct_privatization": [], "direct_privatization_count": 0,
           "business_registry": {"status": "active", "size": "მცირე", "activity": "სასტუმრო",
                                 "activityCode": "55.10", "region": "აჭარა", "ownershipForm": "კერძო",
                                 "asOfDate": "2026-01-01"},
           "financial_reports": [{"year": 2024}], "source_url": "https://www.companyinfo.ge/ka/corporations/77"}
GEO_CARD = {"found": True, "stat_id": 9, "id_code": ID1, "name": "შპს კოლხეთი", "legal_form": "შპს", "active": True,
            "size": "მცირე", "activity": "55.10.1 სასტუმროები", "legal_address": "ბათუმი", "head": "გიორგი მაგალითაძე",
            "head_id_number": PN, "partner_id_number": PN, "email": "info@example.ge", "phone": "555000001",
            "web": "kolkheti.example.ge", "representatives": [{"name": "გიორგი მაგალითაძე", "position": "დირექტორი",
                                                               "as_of": "2020-01-01"}],
            "representatives_total": 1, "name_history": [{"name": "a"}, {"name": "b"}], "address_history": [],
            "source_url": "https://br.geostat.ge/", "cite": "წყარო: საქსტატი"}
ORDER = {"org_id": "1", "id_code": ID1, "name": "შპს კოლხეთი", "report_year": 2023, "published_on": "2024-11-01",
         "served_on": "2024-11-11", "sanction": "გაფრთხილება", "sanction_key": "warning", "order_id": 55,
         "pdf_url": "https://reportal.ge/ka/PublicInfo/DownloadPdf?orderId=55", "match": "id_confirmed"}


def wrappers(**over):
    w = {
        "business": Wrapper(company=COMPANY),
        "companyinfo": Wrapper(company=CI_CARD),
        "geostat": Wrapper(company=GEO_CARD),
        "reportal": Wrapper(
            entity={"id_code": ID1, "entity_url": f"https://reportal.ge/ka/Reports/Report?q={ID1}",
                    "years": [2024, 2023, 2022], "year": 2024, "group": [],
                    "audit": {"individual": {"report_year": "2024", "partner_name": "ნინო მაგალითაძე",
                                             "firm_name": "შპს აუდიტი", "firm_id_code": ID2}}},
            sanction_orders={"total": 7, "items": [dict(ORDER, order_id=i) for i in range(7)],
                             "source_url": "https://reportal.ge/ka/PublicInfo/PublicOrders"},
            search_entities={"items": [{"id_code": ID1, "category": "III", "match": "id_confirmed"}],
                             "source_url": "https://reportal.ge/ka/Reports"}),
        "eproc": Wrapper(
            search_tenders={"total": 9, "items": [{"id": i, "number": f"NAT26000{i}", "status": "ok", "body": "x",
                                                   "authority_level": 1, "kind": "k", "binding": "b"}
                                                  for i in range(4)],
                            "source_url": "https://tenders.procurement.gov.ge/public/?lang=ge"},
            search_cmr={"total": 2, "items": [{"id": 1, "number": "CMR1", "supplier": "შპს კოლხეთი",
                                               "supplier_personal_number": PN}],
                        "source_url": "https://tenders.procurement.gov.ge/public/?lang=ge"}),
        "procurement_lists": Wrapper(search=lambda query, list_type="black": {
            "list_type": list_type, "total": 1, "complete": True, "source_url": "https://procurement.gov.ge/l",
            "items": [{"id_code": ID1, "title": "შპს კოლხეთი", "url": "https://procurement.gov.ge/ka/n/1",
                       "match": "id_confirmed" if list_type == "white" else "name_only", "matched_in": "text"}]}),
        "lien_registry": Wrapper(search={"total": 1, "source_url": "https://naprlmr.reestri.gov.ge/",
                                         "items": [{"kind": "ყადაღა", "object": "ავტომობილი", "holder": "შპს კოლხეთი",
                                                    "basis": f"განჩინება, მოვალე {PN}", "match": "id_confirmed"}]}),
        "tcsa": Wrapper(permits_search={"total": 1, "url": "https://tcsa.gov.ge/agencyanswers",
                                        "items": [{"id": 3, "case_number": "T-1", "object_name": "Hotel Kolkheti",
                                                   "body": "x"}]}),
    }
    w.update(over)
    return w


def make(monkeypatch, pages=None, cache=False, timeout=5, **over):
    """-> (dossier, wrappers, web). A fresh state directory per test; no host is ever resolved."""
    monkeypatch.setitem(os.environ, "ORDO_STATE_DIR", tempfile.mkdtemp(prefix="ordo-dossier-"))
    monkeypatch.setitem(os.environ, "ORDO_BUSINESS_CACHE", "on" if cache else "off")
    web = Web({SITE: RICH, SITE + "/contact": CONTACT} if pages is None else pages)
    monkeypatch.setattr(business_dossier, "_fetch_public", web)
    monkeypatch.setattr(business_dossier, "_check_public_url", lambda url, allowed_hosts=None: "")
    w = wrappers(**over)
    bd = BusinessDossier(timeout=timeout, **w)
    bd.PAUSE = 0
    return bd, w, web


# ── analyze_website_html (pure) ───────────────────────────────
def test_analyze_rich_site():
    out = analyze_website_html(RICH, SITE + "/", contact_html=CONTACT, contact_url=SITE + "/contact")
    assert out["https"] and out["has_viewport"] and out["html_lang"] == "ka"
    assert out["title"] == "სასტუმრო კოლხეთი & სპა" and out["meta_description"].startswith("სასტუმრო ბათუმში")
    assert out["languages_detected"] == ["en", "ka", "ru"]
    assert out["cms_or_stack"] == ["woocommerce", "wordpress"]
    assert out["structured_data"] == {"has_jsonld": True, "jsonld_types": ["Hotel", "WebSite", "Thing"],
                                      "has_opengraph": True}
    f = out["features"]
    assert f["online_booking"] == {"detected": True, "evidence": ["booking.com", "/booking"]}
    assert f["online_payment"]["evidence"] == ["tbcpay", "woocommerce-checkout"]
    assert f["chat_or_messenger"]["evidence"] == ["tawk.to", "whatsapp"]
    assert f["analytics"]["evidence"] == ["google_tag", "meta_pixel"]
    assert out["gaps"] == []
    got = {(c["type"], c["value"]): c["source_url"] for c in out["contacts"]}
    assert got[("phone", "+995555000001")] == SITE + "/" and got[("phone", "+995555000002")] == SITE + "/contact"
    assert ("email", "sales@kolkheti.example.ge") in got and len(got) == len(out["contacts"])     # deduped


def test_analyze_bare_http_site_has_every_gap():
    out = analyze_website_html(BARE, "http://old.example.ge/")
    assert out["gaps"] == ALL_GAPS and not out["https"] and out["title"] == "Old site"
    assert out["cms_or_stack"] == [] and out["contacts"] == [] and out["languages_detected"] == []
    assert all(v == {"detected": False, "evidence": []} for v in out["features"].values())
    assert analyze_website_html("", "")["gaps"] == ALL_GAPS                       # an empty page never raises


def test_analyze_markers_do_not_fire_on_lookalikes():
    page = ('<html><body><table class="table-striped"></table><script>var x=anonym(1);about.me/x;'
            'chat.me/y</script><script src="https://cdn.bitrix24.com/b1/loader.js"></script></body></html>')
    out = analyze_website_html(page, "https://x.example.ge/")
    assert not out["features"]["online_payment"]["detected"] and not out["features"]["analytics"]["detected"]
    assert out["features"]["chat_or_messenger"]["evidence"] == ["bitrix24"]      # a chat widget, not the CMS
    assert out["cms_or_stack"] == []
    many = analyze_website_html(" ".join(f"https://{m}/x" for m in (
        "booking.com", "airbnb.com", "cloudbeds.com", "exely.com", "travelline.ru", "bnovo.ru", "calendly.com")),
        "https://x.example.ge/")
    assert len(many["features"]["online_booking"]["evidence"]) == 5              # evidence is capped


def test_analyze_reads_stack_from_headers_and_scripts():
    page = '<html lang="en-US"><body><script id="__NEXT_DATA__">{}</script><script src="/_next/static/a.js"></script>'
    out = analyze_website_html(page, "https://x.example.ge/", headers={"Set-Cookie": "laravel_session=abc",
                                                                       "X-Generator": "Drupal 10"})
    assert out["cms_or_stack"] == ["drupal", "laravel", "nextjs"] and out["languages_detected"] == ["en"]
    assert "single_language_only" in out["gaps"]


# ── web_profile ───────────────────────────────────────────────
def test_web_profile_reads_home_and_one_contact_page(monkeypatch):
    bd, _, web = make(monkeypatch)
    out = bd.web_profile("kolkheti.example.ge")
    assert web.calls == [SITE + "/robots.txt", SITE + "/", SITE + "/contact"]    # robots 404 = allowed
    assert out["reachable"] and out["https"] and out["http_status"] == 200 and not out["robots_disallowed"]
    assert out["url"] == SITE + "/" and out["domain"] == "kolkheti.example.ge" and out["cached"] is False
    assert [p["url"] for p in out["pages_fetched"]] == [SITE + "/", SITE + "/contact"]
    assert {c["value"] for c in out["contacts"]} >= {"+995555000002", "sales@kolkheti.example.ge"}
    assert out["gaps"] == [] and out["warning"] == WARNING and isinstance(out["elapsed_ms"], int)
    no_pn(out)                                                                   # the page's personal number is gone


def test_web_profile_cache_and_refresh(monkeypatch):
    bd, _, web = make(monkeypatch, cache=True)
    first = bd.web_profile(SITE)
    n = len(web.calls)
    again = bd.web_profile("HTTPS://Kolkheti.Example.ge/")
    assert len(web.calls) == n and again["cached"] is True and not first["cached"]
    assert again["gaps"] == first["gaps"] and again["contacts"] == first["contacts"] and again["warning"] == WARNING
    fresh = bd.web_profile(SITE, refresh=True)
    assert len(web.calls) == 2 * n and fresh["cached"] is False
    no_pn(Path(os.environ["ORDO_STATE_DIR"], "business_cache.db").read_bytes().decode("utf-8", "replace"))


def test_web_profile_never_caches_errors(monkeypatch):
    bd, _, web = make(monkeypatch, pages={SITE: (503, "http_error")}, cache=True)
    out = bd.web_profile(SITE)
    assert out["error_code"] == "http_error" and out["reachable"] is False and out["step"] == "home page"
    assert "gaps" not in out and out["warning"] == WARNING
    n = len(web.calls)
    bd.web_profile(SITE)
    assert len(web.calls) == 2 * n                                               # asked again: nothing was cached
    web.pages[SITE] = "<html><title>Just a moment...</title><div class='cf-challenge'></div></html>"
    assert bd.web_profile(SITE)["error_code"] == "captcha_required"


def test_web_profile_refuses_non_public_hosts(monkeypatch):
    bd, _, web = make(monkeypatch)
    monkeypatch.setattr(business_dossier, "_check_public_url", court_api._check_public_url)   # the REAL guard
    for url in ("http://127.0.0.1/admin", "http://192.168.1.10/", "http://169.254.169.254/latest/meta-data"):
        out = bd.web_profile(url)
        assert out["error_code"] == "non_public_host" and out["reachable"] is False, url
    assert web.calls == []                                                       # nothing was fetched


def test_web_profile_respects_robots_txt(monkeypatch):
    for robots in ("User-agent: *\nDisallow: /", (403, "blocked")):
        bd, _, web = make(monkeypatch, pages={SITE + "/robots.txt": robots, SITE: RICH})
        out = bd.web_profile(SITE)
        assert web.calls == [SITE + "/robots.txt"]
        assert out["robots_disallowed"] is True and out["reachable"] is False and out["gaps"] == ["robots_disallowed"]
        assert "error" not in out and out["warning"] == WARNING
    pages = {SITE + "/robots.txt": "User-agent: *\nDisallow: /contact", SITE: RICH, SITE + "/contact": CONTACT}
    bd, _, web = make(monkeypatch, pages=pages)
    out = bd.web_profile(SITE)
    assert SITE + "/contact" not in web.calls and out["contact_page"]["skipped"] == "robots_disallowed"
    assert out["reachable"] and "+995555000002" not in json.dumps(out)


def test_web_profile_bad_input_and_http_fallback(monkeypatch):
    bd, _, web = make(monkeypatch)
    for bad in ("", "   ", "not a site", "localhost", "ftp://kolkheti.example.ge", "https://facebook.com/kolkheti",
                "x" * 400 + ".ge"):
        out = bd.web_profile(bad)
        assert out["error_code"] == "bad_input" and out["warning"] == WARNING, bad
    assert web.calls == []
    plain = "http://old.example.ge"
    bd, _, web = make(monkeypatch, pages={"https://old.example.ge/robots.txt": (None, "network_error"),
                                          "https://old.example.ge": (None, "network_error"), plain: BARE})
    out = bd.web_profile("old.example.ge")                                       # a bare domain: https, then http
    assert out["reachable"] and out["https"] is False and out["gaps"][0] == "no_https" and out["url"] == plain + "/"
    bd, _, web = make(monkeypatch, pages={"https://old.example.ge/robots.txt": (None, "network_error"), plain: BARE})
    assert bd.web_profile("https://old.example.ge")["error_code"] == "network_error"   # an explicit scheme is kept


# ── dossier ───────────────────────────────────────────────────
def test_dossier_by_id_code_assembles_every_section(monkeypatch):
    bd, w, web = make(monkeypatch)
    out = bd.dossier(id_code=f" {ID1[:3]} {ID1[3:]} ")
    assert out["found"] and out["id_code"] == ID1 and out["partial"] is False and out["missing_sections"] == []
    assert out["skipped_sections"] == [] and out["warning"] == WARNING and out["company"]["name"] == "Hotel Kolkheti"
    assert w["business"].calls == [("company", (), {"id_code": ID1, "name": "", "city": "", "refresh": False})]
    gov = out["governance"]
    assert gov["companyinfo"]["current_persons"] == [{"name": "გიორგი მაგალითაძე", "role": "დირექტორი", "share": "100%"}]
    assert gov["companyinfo"]["counts"]["asset_declarations"] == 1 and gov["companyinfo"]["counts"]["sanctions"] == 0
    assert gov["companyinfo"]["counts"]["beneficiaries"] == 2
    assert gov["companyinfo"]["counts"]["manufactured_georgia"] == 1
    assert gov["companyinfo"]["counts"]["privatization"] == 2
    assert gov["companyinfo"]["counts"]["direct_privatization"] == 0
    assert gov["companyinfo"]["counts"]["financial_reports"] == 1
    assert gov["companyinfo"]["business_registry"]["activityCode"] == "55.10"
    assert gov["companyinfo"]["business_registry"]["asOfDate"] == "2026-01-01"
    assert gov["geostat"]["active"] is True and gov["geostat"]["name_history_count"] == 2
    assert gov["geostat"]["representatives"][0]["position"] == "დირექტორი" and "head_id_number" not in gov["geostat"]
    assert w["companyinfo"].calls == [("company", (), {"id_code": ID1, "history_limit": 20})]
    assert w["geostat"].calls == [("company", (), {"id_code": ID1, "representatives_limit": 25})]
    acc = out["accounting"]
    assert acc["found"] and acc["category"] == "III" and acc["filings_count"] == 3 and acc["latest_year"] == 2024
    assert acc["auditor"]["firm_name"] == "შპს აუდიტი" and "partner_name" not in acc["auditor"]
    assert acc["sanction_orders_total"] == 7 and len(acc["sanction_orders"]) == 5
    assert w["reportal"].calls[1] == ("sanction_orders", (), {"id_code": ID1, "page_size": 10})
    proc = out["procurement"]
    assert proc["tenders_total"] == 9 and len(proc["tenders_sample"]) == 4 and "body" not in proc["tenders_sample"][0]
    assert proc["cmr_total"] == 2 and "supplier_personal_number" not in proc["cmr_sample"][0]
    assert proc["blacklisted"] is False and proc["whitelisted"] is True          # a text mention is not a listing
    assert [c[2] for c in w["procurement_lists"].calls] == [{"list_type": "black"}, {"list_type": "white"}]
    assert out["liens"]["total"] == 1 and out["liens"]["items"][0]["kind"] == "ყადაღა"
    per = out["permits"]
    assert per["companyinfo"]["total"] == 1 and per["companyinfo"]["match"] == "id_confirmed"
    assert per["tcsa"]["match"] == "name_only" and per["tcsa"]["items"][0]["match"] == "name_only"
    assert w["tcsa"].calls == [("permits_search", (), {"object_name": "Hotel Kolkheti", "limit": 5})]
    wp = out["website_profile"]
    assert wp["has_website"] and wp["reachable"] and "warning" not in wp and out["digital_gaps"] == []
    assert out["activity_signals"] == sorted([
        "has_id_code", "is_active", "has_website", "has_phone", "has_email", "has_socials", "saras_reporting_entity",
        "saras_sanctions_present", "active_procurement_supplier", "procurement_whitelisted", "has_liens",
        "has_permits", "possible_permits_name_match"])
    assert isinstance(out["elapsed_seconds"], float)
    no_pn(out)


def test_dossier_provenance_names_every_source(monkeypatch):
    bd, _, _ = make(monkeypatch)
    out = bd.dossier(id_code=ID1)
    prov = out["provenance"]
    assert all(set(p) == {"section", "source", "source_url"} and p["source_url"] for p in prov)
    assert len(prov) == len({json.dumps(p, sort_keys=True) for p in prov})                 # no duplicate rows
    by_section = {}
    for p in prov:
        by_section.setdefault(p["section"], set()).add(p["source"])
    assert by_section == {"company": {"geostat", "yell"}, "governance": {"companyinfo", "geostat"},
                          "accounting": {"reportal"}, "procurement": {"e-procurement", "procurement_lists"},
                          "liens": {"lien_registry"}, "permits": {"companyinfo", "tcsa"},
                          "website_profile": {"website"}}
    assert out["sources_relied_on_count"] == 9
    assert {"section": "website_profile", "source": "website", "source_url": SITE + "/"} in prov


def test_dossier_by_name_and_city(monkeypatch):
    res = dict(COMPANY, match="exact_name", query={"name": "Hotel Kolkheti", "city": "batumi"})
    bd, w, _ = make(monkeypatch, business=Wrapper(company=res))
    out = bd.dossier(name="  Hotel   Kolkheti ", city="Batumi", refresh=True)
    assert w["business"].calls == [("company", (), {"id_code": "", "name": "Hotel Kolkheti", "city": "Batumi",
                                                     "refresh": True})]
    assert out["found"] and out["match"] == "exact_name" and out["id_code"] == ID1          # the code was resolved
    assert out["governance"]["geostat"]["found"] and out["liens"]["total"] == 1 and not out["partial"]


def test_dossier_by_company_key(monkeypatch):
    bd, w, _ = make(monkeypatch)
    out = bd.dossier(company_key=f"id:{ID1}")                            # an id key IS the ID code
    assert w["business"].calls == [("company", (), {"id_code": ID1, "name": "", "city": "", "refresh": False})]
    assert out["found"] and out["id_code"] == ID1 and out["query"] == {"id_code": ID1} and out["governance"]
    similar = [{"company_key": f"id:{ID2}", "name": "შპს კოლხეთი 2", "id_code": ID2}]
    res = dict(COMPANY, match="company_key", query={"company_key": "phone:555000001"}, id_code="",
               similar_candidates=similar, similar_note="other records with the same name that were NOT merged")
    bd, w, _ = make(monkeypatch, business=Wrapper(company=res))
    out = bd.dossier(company_key=" phone:555000001 ")                    # another key: resolved by the business layer
    assert w["business"].calls == [("company", (), {"id_code": "", "name": "", "city": "", "refresh": False,
                                                     "company_key": "phone:555000001"})]
    assert out["found"] and out["match"] == "company_key" and out["id_code"] == ""
    assert out["similar_candidates"] == similar and "NOT merged" in out["similar_note"]      # the pointer is kept
    assert {s["section"] for s in out["skipped_sections"]} >= {"governance", "accounting", "procurement", "liens"}
    assert not any(w[k].calls for k in ("companyinfo", "geostat", "reportal", "eproc", "lien_registry"))
    gone = {"error": "phone:555000009 is no longer in the response cache", "error_code": "not_found"}
    bd, _, _ = make(monkeypatch, business=Wrapper(company=gone))
    assert bd.dossier(company_key="phone:555000009")["error_code"] == "not_found"
    bd, w, _ = make(monkeypatch)
    bd.dossier(id_code=ID1, company_key="phone:555000001")               # id_code wins over a key
    assert w["business"].calls[0][2] == {"id_code": ID1, "name": "", "city": "", "refresh": False}
    assert bd.dossier(company_key=f"id:{PN}")["error_code"] == "bad_input"
    assert "company_key" in bd.dossier()["error"]
    assert BusinessDossier().dossier(company_key="phone:555000001")["found"] is False       # not configured: no guess
    bd, _, _ = make(monkeypatch, business=Wrapper("raise", company={}))
    boom = bd.dossier(id_code=ID1)
    assert boom["error_code"] == "internal_error" and "boom" in boom["error"] and boom["warning"] == WARNING


def test_dossier_ambiguous_name_guesses_nothing(monkeypatch):
    cands = [{"company_key": f"id:{ID1}", "name": "Kolkheti"}, {"company_key": f"id:{ID2}", "name": "Kolkheti 2"}]
    amb = {"found": False, "ambiguous": True, "query": {"name": "Kolkheti", "city": ""}, "candidates": cands,
           "note": "several businesses match", "missing_sources": []}
    bd, w, web = make(monkeypatch, business=Wrapper(company=amb))
    out = bd.dossier(name="Kolkheti")
    assert out["found"] is False and out["ambiguous"] is True and out["candidates"] == cands
    assert out["partial"] is False and out["warning"] == WARNING and "governance" not in out
    assert web.calls == [] and not any(w[k].calls for k in w if k != "business")            # nothing was enriched


def test_dossier_refuses_a_personal_number_and_strips_it_everywhere(monkeypatch):
    bd, w, web = make(monkeypatch)
    for kw in ({"id_code": PN}, {"id_code": "01001 000001"}, {"name": PN}, {"id_code": PN, "name": "Kolkheti"}):
        out = bd.dossier(**kw)
        assert out["error_code"] == "bad_input" and "personal number" in out["error"], kw
        no_pn(out)
    assert not any(x.calls for x in w.values()) and web.calls == []
    for bad in ({}, {"name": "x"}, {"id_code": "12345"}, {"id_code": "40000000A"}):
        assert bd.dossier(**bad)["error_code"] == "bad_input", bad
    full = bd.dossier(id_code=ID1)                           # every fake section carries the number: all gone
    dump = no_pn(full)
    assert "[withheld]" in dump and "idNumber" not in dump and "applicant_id_number" not in dump
    assert "id_number" not in json.dumps(full["governance"])


def test_dossier_failed_sections_are_missing_and_partial(monkeypatch):
    release = threading.Event()
    try:
        bd, w, _ = make(monkeypatch, timeout=0.4, pages={SITE: (503, "http_error")},
                        companyinfo=Wrapper("error", company={}), eproc=Wrapper("raise", search_tenders={}, search_cmr={}),
                        lien_registry=Wrapper("hang", release, search={}))
        out = bd.dossier(id_code=ID1)
    finally:
        release.set()
    assert out["found"] and out["partial"] is True
    miss = {(m["section"], m["source"]): m["error_code"] for m in out["missing_sections"]}
    assert miss == {("governance", "companyinfo"): "http_error", ("permits", "companyinfo"): "http_error",
                    ("procurement", "e-procurement"): "internal_error", ("liens", "lien_registry"): "timeout",
                    ("website_profile", "website"): "http_error"}
    assert all(m["reason"] for m in out["missing_sections"])
    assert "liens" not in out and "website_profile" not in out and out["digital_gaps"] == []
    assert "companyinfo" not in out["governance"] and out["governance"]["geostat"]["found"]   # the rest still answered
    assert out["accounting"]["found"] and out["procurement"]["whitelisted"] is True
    assert "tenders_total" not in out["procurement"] and out["permits"]["tcsa"]["total"] == 1
    assert "has_liens" not in out["activity_signals"] and "is_active" in out["activity_signals"]


def test_dossier_without_an_id_code_skips_and_is_not_partial(monkeypatch):
    res = dict(COMPANY, id_code="", match="exact_name", company_key="phone:555000001",
               sources=[{"source": "yell", "source_url": "https://yell.example.ge/1", "source_id": "1"}])
    bd, w, _ = make(monkeypatch, business=Wrapper(company=res))
    out = bd.dossier(name="Hotel Kolkheti", city="ბათუმი")
    assert out["found"] and out["id_code"] == "" and out["partial"] is False and out["missing_sections"] == []
    assert {s["section"] for s in out["skipped_sections"]} == {"governance", "accounting", "procurement", "liens"}
    assert all("ID code" in s["reason"] for s in out["skipped_sections"])
    assert not any(w[k].calls for k in ("companyinfo", "geostat", "reportal", "eproc", "procurement_lists",
                                        "lien_registry"))
    assert set(out["permits"]) == {"tcsa"} and out["website_profile"]["reachable"]            # name-based parts ran
    assert "has_id_code" not in out["activity_signals"] and "has_website" in out["activity_signals"]
    nothing = {"found": False, "query": {"name": "Nope", "city": ""}, "candidates": [], "note": "no source returned",
               "missing_sources": [{"source": "yell", "host": "yell.example.ge", "reason": "HTTP 403",
                                    "error_code": "blocked"}]}
    bd, w, _ = make(monkeypatch, business=Wrapper(company=nothing))
    out = bd.dossier(name="Nope")
    assert out["found"] is False and out["partial"] is True and out["note"] and not w["geostat"].calls
    assert out["missing_sections"] == [{"section": "company", "source": "yell", "reason": "HTTP 403",
                                        "error_code": "blocked"}]


def test_dossier_flags_switch_sections_off(monkeypatch):
    bd, w, web = make(monkeypatch)
    out = bd.dossier(id_code=ID1, include_procurement=False, include_permits=False, include_liens=False,
                     include_reportal=False, probe_website=False)
    assert not any(k in out for k in ("accounting", "procurement", "permits", "liens", "website_profile"))
    assert not any(w[k].calls for k in ("reportal", "eproc", "procurement_lists", "lien_registry", "tcsa"))
    assert web.calls == [] and out["governance"]["companyinfo"]["found"] and out["partial"] is False
    assert {s["section"]: s["reason"] for s in out["skipped_sections"]} == {
        "accounting": "not requested (include_reportal=false)", "procurement": "not requested (include_procurement=false)",
        "liens": "not requested (include_liens=false)", "permits": "not requested (include_permits=false)",
        "website_profile": "not requested (probe_website=false)"}
    assert out["digital_gaps"] == [] and out["sources_relied_on_count"] == 3     # geostat, yell, companyinfo
    one = bd.dossier(id_code=ID1, include_procurement=False)
    assert "procurement" not in one and one["liens"]["total"] == 1 and one["website_profile"]["reachable"]


def test_dossier_no_website_and_soft_not_found_answers(monkeypatch):
    not_found = {"error": "no entity / supplier with this code", "error_code": "not_found"}
    bd, w, web = make(
        monkeypatch, business=Wrapper(company=dict(COMPANY, website="", phones=[], socials=[])),
        reportal=Wrapper(entity=not_found, sanction_orders={"total": 0, "items": []}, search_entities={"items": []}),
        eproc=Wrapper(search_tenders=not_found, search_cmr={"total": 0, "items": []}),
        procurement_lists=Wrapper(search={"total": 0, "items": [], "complete": False}),
        companyinfo=Wrapper(company={"found": False, "note": "no company with this code"}))
    out = bd.dossier(id_code=ID1)
    assert out["partial"] is False and out["missing_sections"] == []             # "not there" is an answer
    assert out["website_profile"] == {"has_website": False, "reachable": False, "gaps": ["no_website"]}
    assert out["digital_gaps"] == ["no_website"] and web.calls == []
    assert out["accounting"]["found"] is False and out["accounting"]["sanction_orders_total"] == 0
    assert out["procurement"]["tenders_total"] == 0 and "not registered" in out["procurement"]["tenders_note"]
    assert out["procurement"]["blacklisted"] is None and "blacklisted_note" in out["procurement"]   # incomplete list
    assert out["governance"]["companyinfo"] == {"found": False, "note": "no company with this code"}
    assert "companyinfo" not in out["permits"]
    assert out["activity_signals"] == sorted(["has_id_code", "is_active", "has_phone", "has_email", "has_liens",
                                              "possible_permits_name_match"])       # phone / e-mail: Geostat's


def test_dossier_unconfigured_wrappers_are_reported(monkeypatch):
    monkeypatch.setitem(os.environ, "ORDO_BUSINESS_CACHE", "off")
    bd = BusinessDossier(timeout=5)                                              # nothing injected at all
    out = bd.dossier(name="Kolkheti")
    assert out["found"] is False and out["partial"] is True
    assert out["missing_sections"][0]["error_code"] == "not_configured"
    out = bd.dossier(id_code=ID1)
    assert out["found"] is False and out["partial"] is True and out["company"] is None and out["note"]
    assert {(m["section"], m["source"]) for m in out["missing_sections"]} == {
        ("company", "business_search"), ("governance", "companyinfo"), ("governance", "geostat"),
        ("accounting", "reportal"), ("procurement", "e-procurement"), ("procurement", "procurement_lists"),
        ("liens", "lien_registry"), ("permits", "companyinfo")}
    assert all(m["error_code"] == "not_configured" for m in out["missing_sections"])
    assert out["digital_gaps"] == ["no_website"] and out["activity_signals"] == ["has_id_code"]
    err = BusinessDossier(business=Wrapper(company={"error": "HTTP 500", "error_code": "http_error"})).dossier(id_code=ID1)
    assert err["error_code"] == "http_error" and err["warning"] == WARNING


# ── MCP tools ─────────────────────────────────────────────────
def test_mcp_tools_exist_and_forward(monkeypatch):
    try:
        import asyncio

        import mcp_server
    except ModuleNotFoundError as exc:                                   # plain script without the mcp package
        print(f"skip MCP tools: {exc}")
        return
    names = {t.name: t for t in asyncio.run(mcp_server.app.list_tools())}
    for t in ("business_web_profile", "business_dossier"):
        d = names[t].description
        assert len(d) > 300 and "warning" in d.lower() and "personal number" in d, t
    for needle in ("missing_sections", "partial", "skipped_sections", "ambiguous", "name_only", "activity_signals"):
        assert needle in names["business_dossier"].description, needle
    for needle in ("robots.txt", "non_public_host", "gaps", "JavaScript"):
        assert needle in names["business_web_profile"].description, needle
    bd = mcp_server.business_dossier_api
    assert isinstance(bd, BusinessDossier) and bd.business is mcp_server.business
    assert (bd.geostat, bd.companyinfo, bd.reportal, bd.eproc, bd.procurement_lists, bd.lien_registry, bd.tcsa) == (
        mcp_server.geostat, mcp_server.companyinfo, mcp_server.reportal, mcp_server.eproc,
        mcp_server.procurement_lists, mcp_server.lien_registry, mcp_server.tcsa)
    seen = []
    for method in ("web_profile", "dossier"):
        monkeypatch.setattr(bd, method, lambda _m=method, **kw: seen.append((_m, kw)) or {"ok": _m})
    assert mcp_server.business_web_profile(website="example.ge") == {"ok": "web_profile"}
    assert seen[-1] == ("web_profile", {"website": "example.ge", "refresh": False})
    assert mcp_server.business_dossier(id_code=ID1, include_liens=False, refresh=True) == {"ok": "dossier"}
    assert seen[-1] == ("dossier", {"id_code": ID1, "name": "", "city": "", "include_procurement": True,
                                    "include_permits": True, "include_liens": False, "include_reportal": True,
                                    "probe_website": True, "refresh": True, "company_key": ""})
    mcp_server.business_dossier(company_key="phone:555000001")
    assert seen[-1][1]["company_key"] == "phone:555000001" and "company_key" in names["business_dossier"].description


# ── audit regressions: grouped personal numbers, response headers ──
def test_dossier_scrubs_grouped_personal_numbers(monkeypatch):
    spaced, dashed = "0100 1000 001", "010-010-000-01"
    company = dict(COMPANY, address=f"ბათუმი, პ/ნ {spaced}")
    ci = copy.deepcopy(CI_CARD)
    ci["address"] = f"ბათუმი {dashed}"
    ci["current_persons"][0]["name"] = f"გიორგი მაგალითაძე {spaced}"
    geo = copy.deepcopy(GEO_CARD)
    geo["legal_address"] = f"ბათუმი {spaced}"
    bd, _, _ = make(monkeypatch, business=Wrapper(company=company),
                    companyinfo=Wrapper(company=ci), geostat=Wrapper(company=geo))
    out = bd.dossier(id_code=ID1)
    dump = json.dumps(out, ensure_ascii=False)
    assert out["found"] and "[withheld]" in dump
    assert spaced not in dump and dashed not in dump
    assert not re.search(r"(?<![+\d])\d{11}(?!\d)", dump)
    assert "+995555000001" in dump


def test_dossier_companyinfo_count_fallbacks_and_flag_counts():
    out = BusinessDossier._companyinfo({
        "found": True, "beneficiaries": True, "manufactured_in_georgia": [1, 2],
        "privatization": [1, 2, 3], "privatization_count": None,
        "direct_privatization": [1], "direct_privatization_count": 4,
        "business_registry": {"status": "active", "activityCode": "55.10"}})
    assert out["counts"]["beneficiaries"] == 1 and out["counts"]["manufactured_georgia"] == 2
    assert out["counts"]["privatization"] == 3 and out["counts"]["direct_privatization"] == 4
    assert out["business_registry"] == {"status": "active", "size": None, "activity": None,
                                       "activityCode": "55.10", "region": None, "ownershipForm": None,
                                       "asOfDate": None}


class HeaderResp:
    def __init__(self, url, body, status=200, headers=None):
        self._url, self._body, self.status = url, body.encode("utf-8"), status
        self.headers = headers or {}

    def read(self, n=-1):
        return self._body if n is None or n < 0 else self._body[:n]

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class HeaderOpener:
    def __init__(self, pages):
        self.pages, self.log = pages, []

    def open(self, req, timeout=None):
        self.log.append(req.full_url)
        hit = self.pages.get(req.full_url)
        if hit is None:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
        body, headers = hit
        return HeaderResp(req.full_url, body, 200, headers)


def test_web_profile_uses_response_headers_for_stack_detection(monkeypatch):
    monkeypatch.setitem(os.environ, "ORDO_STATE_DIR", tempfile.mkdtemp(prefix="ordo-dossier-hdr-"))
    monkeypatch.setitem(os.environ, "ORDO_BUSINESS_CACHE", "off")
    site = "https://header.example.ge/"
    opener = HeaderOpener({
        site + "robots.txt": ("User-agent: *\nAllow: /\n", {}),
        site: ('<html lang="en"><head><title>Header site</title></head><body>Hello</body></html>',
               {"X-Generator": "Drupal 10", "Set-Cookie": "laravel_session=abc"})})
    monkeypatch.setattr(business_api, "_safe_opener", lambda allowed_hosts=None: opener)
    monkeypatch.setattr(business_api, "_check_public_url", lambda url, allowed_hosts=None: "")
    monkeypatch.setattr(business_dossier, "_check_public_url", lambda url, allowed_hosts=None: "")
    bd = BusinessDossier(timeout=5, **wrappers())
    bd.PAUSE = 0
    out = bd.web_profile(site)
    assert out["reachable"] is True and out["cms_or_stack"] == ["drupal", "laravel"]
    assert "single_language_only" in out["gaps"]
    assert out["pages_fetched"][0]["url"] == site
    assert len(opener.log) == 2                                  # robots.txt + home page, no contact link


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _harness import run
    run(globals())
