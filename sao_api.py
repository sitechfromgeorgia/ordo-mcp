#!/usr/bin/env python3
"""
sao_api.py — State Audit Office of Georgia + Personal Data Protection Service
============================================================================
Zero dependencies (stdlib only), same style as agencies_api.py: both classes
subclass agencies_api._AgencyBase (court_api._BaseAPI: rate-limit >= 0.3 s,
cookies, retries) and every item carries authority metadata + citeable URLs.

Reverse-engineered 2026-11-20.

  Body                                          Class               Source
  --------------------------------------------  ------------------  -------------------------------
  Personal Data Protection Service              DataProtectionAPI   pdp.sao.ge   (Laravel, HTML)
    (პერსონალურ მონაცემთა დაცვის სამსახური) — decisions (summaries), recommendations,
    reports, legislation, international decisions. pdps.ge (old host) times out;
    pdp.sao.ge is the same site at a new address.
  State Audit Office (სახელმწიფო აუდიტის სამსახური) StateAuditAPI       www.sao.ge   (ASP.NET Core, HTML)
    — ~1,050 audit reports 2010→, budget opinions, Presidium decisions,
    recommendation-monitoring statistics, municipal summaries, annual audit plan.

pdp.sao.ge
----------
  /ka/content/{type}/{slug}?page=N      list (slug ignored but REQUIRED — without it 404;
                                        9 per page; total in "of <span class="font-medium">N")
  /ka/content/{type}/{item}/{slug}      detail (decisions, campaigns, blog)
  /ka/search?q=...&page=N               site search, 16/page, detail-type items only
  type 980 "გადაწყვეტილებები" (decisions of the Service) is NOT in the menu; 984
  recommendations, 988 reports, 1080 international decisions, 1063 laws, 1064 by-laws,
  993 international regulations, 986 world practice, 1065 proactive information are
  PDF-card lists (the card title links straight to /files/content/<raw Georgian>.pdf).
  Types 978 (news) and 1068 (foreign DPA decisions) appear in search but their
  detail pages 404 on the live site.

www.sao.ge
----------
  /ka/ანგარიშები?IsAudit=true|false&Phrase=&SectorIds=&TypeIds=&OfficeIds=&Period=
     &StartDate=YYYY-MM-DD&EndDate=YYYY-MM-DD&StateLevelIds=&page=N   (10/page;
     multi-selects repeat the name; page=0 → HTTP 500; past the end → empty page)
  /ka/<slug><timestamp>ka.html          report page: summary tab (#report_review),
                                        recommendations tab (#report_recommendation),
                                        a.report-download (main PDF), a.document-download
  /ka/reports_/presidium-decisions?page=N   Presidium decisions (PDF list, 10/page)
  Georgian text is mostly numeric entities (&#x10E8;) — always unescape; PDF hrefs
  contain raw Georgian + spaces — always percent-encode (`_quote_url`).

Authority representation (as agencies_api.py)
---------------------------------------------
``authority_level = 1`` (administrative body, reviewable by the common courts),
``kind = "administrative_body"``; ``binding`` explains the concrete act:
PDPS decisions bind the controller/processor (appealable to court) but are published
only as anonymised summaries; PDPS recommendations and SAO audit recommendations are
non-binding guidance; Presidium decisions are administrative acts (appealable).

Usage:
    from sao_api import DataProtectionAPI, StateAuditAPI
    pdp = DataProtectionAPI()
    r = pdp.list("decisions"); d = pdp.get(r["items"][0]["id"])
    sao = StateAuditAPI()
    r = sao.search_reports("ჯანმრთელობა", type_ids=[9]); rep = sao.get_report(r["items"][0]["url"])
"""

import html as _html_lib
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Iterable, Optional

from agencies_api import AUTHORITY_ADMIN_BODY, _AgencyBase, _clean, _norm_date
from court_api import _html_to_text

__all__ = ["DataProtectionAPI", "StateAuditAPI", "OldPdpArchiveAPI", "PdpJournalAPI",
           "AUTHORITY_ADMIN_BODY"]


class SaoStructureError(RuntimeError):
    """The page was fetched but its HTML no longer matches the expected layout."""


class _StrictBase(_AgencyBase):
    """_AgencyBase with a stricter `_fetch`: a definitive HTTP status (404, 401,
    403, 500 …) is returned at once as "ERROR: HTTP Error <code>: …" instead of
    being retried three times; only network errors and 429/502/503/504 are
    retried (with the rate limit honoured on every attempt). Also supports JSON
    bodies and explicit methods (used by anticorruption_api.py)."""

    RETRY_STATUSES = (429, 502, 503, 504)
    TIMEOUT = 60

    def _fetch(self, url: str, data: Optional[dict] = None,
               headers: Optional[dict] = None, retries: int = 2,
               json_body=None, method: Optional[str] = None) -> str:
        hdrs = {
            "User-Agent": self.UA,
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "ka,en;q=0.9",
        }
        hdrs.update(self.EXTRA_HEADERS)
        if headers:
            hdrs.update(headers)
        if self._cookies:
            hdrs["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        body = None
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            hdrs["Content-Type"] = "application/json; charset=utf-8"
        elif data is not None:
            body = urllib.parse.urlencode(data, doseq=True).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        method = method or ("POST" if body is not None else "GET")
        for attempt in range(retries + 1):
            self._wait_rate_limit()
            try:
                req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
                with urllib.request.urlopen(req, timeout=self.TIMEOUT) as resp:
                    for header in resp.headers.get_all("Set-Cookie") or []:
                        m = re.match(r"([^=]+)=([^;]+)", header.strip())
                        if m:
                            self._cookies[m.group(1)] = m.group(2)
                    return resp.read().decode("utf-8", errors="replace")
            except urllib.error.HTTPError as e:
                if e.code in self.RETRY_STATUSES and attempt < retries:
                    time.sleep(1 + attempt)
                    continue
                return f"ERROR: HTTP Error {e.code}: {e.reason}"
            except Exception as e:  # noqa: BLE001 — network errors are retried
                if attempt < retries:
                    time.sleep(1 + attempt)
                    continue
                return f"ERROR: {type(e).__name__}: {e}"
        return "ERROR: retries exhausted"


def _quote_url(url: str) -> str:
    """Entity-unescape and percent-encode a URL whose path/query may hold raw
    Georgian, spaces or already-%-encoded parts (idempotent)."""
    url = _html_lib.unescape(url or "").strip()
    parts = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(urllib.parse.unquote(parts.path), safe="/()!$'*,;:@~+=-._")
    query = urllib.parse.quote(urllib.parse.unquote(parts.query), safe="=&/:,+-._~")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, ""))


def _readable_url(url: str) -> str:
    """Percent-encoded URL → human-readable form (for display only)."""
    return urllib.parse.unquote(url or "")


def _unescape2(s: str) -> str:
    """pdp.sao.ge double-escapes excerpts (&amp;ldquo;)."""
    return _html_lib.unescape(_html_lib.unescape(s or ""))


def _text(fragment: str) -> str:
    """HTML block → multi-line plain text (paragraphs kept)."""
    if not fragment:
        return ""
    return _html_to_text(fragment).strip()


def _pdf_links(fragment: str, base: str) -> list:
    """All links to files (pdf/doc/xls) inside an HTML fragment, de-duplicated."""
    out, seen = [], set()
    for href, label in re.findall(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', fragment or "", re.S):
        h = _html_lib.unescape(href)
        if not re.search(r"\.(pdf|docx?|xlsx?|zip)(\?|$)", h, re.I) and "/files/" not in h \
                and "/Uploads/" not in h:
            continue
        u = _quote_url(urllib.parse.urljoin(base, h))
        if u not in seen:
            seen.add(u)
            out.append({"title": _clean(label) or _readable_url(u).rsplit("/", 1)[-1], "url": u})
    return out


# ══════════════════════════════════════════════════════════════
#  Personal Data Protection Service — pdp.sao.ge
# ══════════════════════════════════════════════════════════════

class DataProtectionAPI(_StrictBase):
    """Personal Data Protection Service of Georgia (pdp.sao.ge, former pdps.ge).

    Sections (``SECTIONS``): decisions (anonymised summaries of the Service's
    decisions, 2023→), recommendations (incl. the precedent-decisions compilation and
    the fine-setting methodology), reports, international_decisions, laws, bylaws,
    international_regulations, world_practice, proactive_info, campaigns, blog.
    """

    BASE = "https://pdp.sao.ge"
    BODY = "პერსონალურ მონაცემთა დაცვის სამსახური"
    BINDING = "administrative body; its decisions are appealable to court"
    PAGE_SIZE = 9
    SEARCH_PAGE_SIZE = 16
    MAX_PAGES = 15   # largest list today: decisions, 11 pages

    # key → (type id, layout "pdf"|"detail", Georgian name, binding note)
    SECTIONS = {
        "decisions": (980, "detail", "გადაწყვეტილებები",
                      "decision of the Service (binding on the controller/processor, appealable "
                      "to court) — published only as an anonymised summary, not the full act"),
        "recommendations": (984, "pdf", "რეკომენდაციები",
                            "non-binding guidance / recommendation of the Service"),
        "reports": (988, "pdf", "ანგარიშები",
                    "activity / thematic report — informational, not binding"),
        "international_decisions": (1080, "pdf", "საერთაშორისო გადაწყვეტილებები",
                                    "foreign or international decision compiled by the Service — "
                                    "persuasive only, not binding in Georgia"),
        "laws": (1063, "pdf", "კანონები",
                 "copy of a law — cite the in-force text from matsne.gov.ge"),
        "bylaws": (1064, "pdf", "კანონქვემდებარე ნორმატიული აქტები",
                   "copy of a by-law — cite the in-force text from matsne.gov.ge"),
        "international_regulations": (993, "pdf", "საერთაშორისო რეგულაციები",
                                      "international instrument (convention / EU act) — copy"),
        "world_practice": (986, "pdf", "მსოფლიო პრაქტიკა",
                           "foreign guidance / practice — persuasive only"),
        "proactive_info": (1065, "pdf", "პროაქტიული ინფორმაცია",
                           "proactively published public information — informational"),
        "campaigns": (987, "detail", "საინფორმაციო კამპანიები",
                      "awareness campaign — informational, not binding"),
        "blog": (1075, "detail", "ბლოგი", "blog post — informational, not binding"),
    }
    # types reachable only through search (detail pages 404 on the live site)
    SEARCH_ONLY_TYPES = {978: "სიახლეები (news)",
                         1068: "საზედამხედველო ორგანოების გადაწყვეტილებები (foreign DPA decisions)"}

    def __init__(self, rate_limit: float = 0.3):
        super().__init__(rate_limit)
        self._cache = {}   # (type, page) → parsed page

    # ── helpers ───────────────────────────────────────────────
    def _section_by_type(self, type_id: int):
        for key, (tid, _layout, name, binding) in self.SECTIONS.items():
            if tid == type_id:
                return key, name, binding
        if type_id in self.SEARCH_ONLY_TYPES:
            return None, self.SEARCH_ONLY_TYPES[type_id], "informational (search-only item)"
        return None, "", ""

    def _parse_cards(self, raw: str, page_url: str) -> list:
        items = []
        for card in re.split(r'<div class="pdata-course course-style-1', raw)[1:]:
            m = re.search(r'<h3 class="title[^"]*">\s*<a\s+href="([^"]+)"[^>]*>(.*?)</a>', card, re.S)
            if not m:
                raise SaoStructureError("pdp.sao.ge card without <h3 class=\"title\"><a href> — "
                                        "layout changed")
            href, title = _html_lib.unescape(m.group(1)), _clean(_unescape2(m.group(2)))
            dm = (re.search(r'<p>\s*(\d{4}-\d{2}-\d{2})\s*</p>', card)
                  or re.search(r'alt="(\d{4}-\d{2}-\d{2})"', card))
            date = dm.group(1) if dm else ""
            em = re.search(r'</h3>\s*<p>(.*?)</p>', card, re.S)
            excerpt = _clean(_unescape2(em.group(1))) if em else ""
            dmatch = re.search(r"/content/(\d+)/(\d+)(?:/([^\"?#]*))?", href)
            if dmatch and "/files/" not in href:
                tid, iid = int(dmatch.group(1)), dmatch.group(2)
                section, sec_name, binding = self._section_by_type(tid)
                slug = dmatch.group(3) or "x"
                url = _quote_url(f"{self.BASE}/ka/content/{tid}/{iid}/{slug}")
                items.append(self._item(
                    id=f"{tid}/{iid}", title=title, date=date, url=url, pdf_url=None,
                    doc_type=sec_name, section=section, binding=binding or self.BINDING,
                    summary=excerpt, detail_available=tid not in self.SEARCH_ONLY_TYPES,
                ))
            else:
                file_url = _quote_url(urllib.parse.urljoin(self.BASE + "/", href))
                tm = re.search(r"/content/(\d+)/", page_url)
                tid = int(tm.group(1)) if tm else None
                section, sec_name, binding = self._section_by_type(tid) if tid else (None, "", "")
                stem = re.sub(r"\.\w+$", "", _readable_url(file_url).rsplit("/", 1)[-1])
                items.append(self._item(
                    id=f"{tid}:{stem}", title=title, date=date, url=page_url,
                    pdf_url=file_url, doc_type=sec_name, section=section,
                    binding=binding or self.BINDING, summary=excerpt,
                ))
        return items

    @staticmethod
    def _total(raw: str) -> Optional[int]:
        flat = re.sub(r"\s+", " ", raw)
        m = re.search(r'of <span class="font-medium">(\d+)</span>', flat)
        return int(m.group(1)) if m else None

    def _list_page(self, type_id: int, page: int) -> dict:
        key = (type_id, page)
        if key in self._cache:
            return self._cache[key]
        url = f"{self.BASE}/ka/content/{type_id}/x" + (f"?page={page}" if page > 1 else "")
        raw = self._fetch(url)
        if raw.startswith("ERROR"):
            return {"error": f"{url}: {raw}"}
        if "pdata-course-area" not in raw:
            return {"error": f"{url}: unexpected page layout (no list container) — "
                             "pdp.sao.ge structure may have changed"}
        try:
            items = self._parse_cards(raw, f"{self.BASE}/ka/content/{type_id}/x")
        except SaoStructureError as e:
            return {"error": f"{url}: {e}"}
        total = self._total(raw)
        if total is None and page == 1:
            total = len(items)          # single page, no paginator
        if not items and page == 1:
            return {"error": f"{url}: no items parsed on page 1 — structure may have changed"}
        res = {"url": url, "items": items, "total": total}
        self._cache[key] = res
        return res

    # ── public API ────────────────────────────────────────────
    def list(self, section: str = "decisions", page: int = 1) -> dict:
        """
        One page of a section, newest first (9 per page).

        Returns {"section", "section_name", "total", "page", "page_size",
        "total_pages", "url", "items": [...]}; items carry title, date
        (YYYY-MM-DD or "" — older cards are undated), url (citeable page) and
        pdf_url (PDF sections) or summary + id "type/item" (decisions etc.).
        """
        if section not in self.SECTIONS:
            return {"error": f"unknown section {section!r}; use one of {list(self.SECTIONS)}"}
        if page < 1:
            return {"error": "page must be >= 1"}
        tid, _layout, name, _b = self.SECTIONS[section]
        res = self._list_page(tid, page)
        if "error" in res:
            return res
        total = res["total"]
        if total is None and page > 1:   # past the end → no paginator; read page 1 for the total
            first = self._list_page(tid, 1)
            total = first.get("total")
        total_pages = -(-total // self.PAGE_SIZE) if total else 0
        out = {"section": section, "section_name": name, "total": total, "page": page,
               "page_size": self.PAGE_SIZE, "total_pages": total_pages,
               "url": _quote_url(f"{self.BASE}/ka/content/{tid}/x"), "items": res["items"]}
        if not res["items"]:
            out["note"] = f"page {page} is past the last page ({total_pages})"
        return out

    def search(self, query: str, section: Optional[str] = None, page: int = 1,
               page_size: int = 20) -> dict:
        """
        Search.

        * section None, or a detail section (decisions, campaigns, blog): the
          site's full-text search (/ka/search?q=), 16 hits per site page; with a
          section, hits of other types are dropped from that page (``total`` is the
          site-wide hit count, ``page`` is the site page). The site search also
          returns news (978) and foreign-DPA decision summaries (1068) whose detail
          pages are gone (``detail_available: False``).
        * a PDF section (recommendations, reports, laws, …): the site search does
          not index these, so the whole section is read (≤ 7 pages) and ``query``
          is matched in titles locally; paging uses ``page_size``.
        """
        q = (query or "").strip()
        if not q:
            return {"error": "query is required (use list() to browse)"}
        if page < 1:
            return {"error": "page must be >= 1"}
        if section and section not in self.SECTIONS:
            return {"error": f"unknown section {section!r}; use one of {list(self.SECTIONS)}"}

        if section and self.SECTIONS[section][1] == "pdf":
            tid = self.SECTIONS[section][0]
            matches, ql = [], q.lower()
            for p in range(1, self.MAX_PAGES + 1):
                res = self._list_page(tid, p)
                if "error" in res:
                    return res
                if not res["items"]:
                    break
                matches += [it for it in res["items"]
                            if ql in (it["title"] + " " + it.get("summary", "")).lower()]
                total = res["total"] or 0
                if p * self.PAGE_SIZE >= total:
                    break
            start = (page - 1) * page_size
            return {"query": q, "section": section, "mode": "local title match",
                    "total": len(matches), "page": page,
                    "items": matches[start:start + page_size]}

        url = f"{self.BASE}/ka/search?" + urllib.parse.urlencode(
            {"q": q, **({"page": page} if page > 1 else {})})
        raw = self._fetch(url)
        if raw.startswith("ERROR"):
            return {"error": f"{url}: {raw}"}
        if 'class="filter-form"' not in raw and "pdata-course-area" not in raw:
            return {"error": f"{url}: unexpected search page layout — structure may have changed"}
        try:
            items = self._parse_cards(raw, url)
        except SaoStructureError as e:
            return {"error": f"{url}: {e}"}
        total = self._total(raw)
        if total is None:
            total = len(items) if page == 1 else None
        if section:
            tid = self.SECTIONS[section][0]
            items = [it for it in items if it["id"].startswith(f"{tid}/")]
        return {"query": q, "section": section, "mode": "site search",
                "total": total, "page": page, "page_size": self.SEARCH_PAGE_SIZE,
                "total_pages": -(-total // self.SEARCH_PAGE_SIZE) if total else 0,
                "url": url, "items": items}

    def get(self, id_or_url: str) -> dict:
        """
        Full text of a detail item (decision / campaign / blog post).

        Accepts "980/8224", "980:8224" or a pdp.sao.ge / pdps.ge content URL.
        PDF-section items have no detail page — their ``pdf_url`` is the document
        (read it with pdf_text). Returns title, date, url, text, attachments.
        """
        s = str(id_or_url).strip()
        m = re.search(r"(?:content/)?(\d{3,4})[/:](\d+)", s)
        if not m:
            return {"error": f"cannot parse {s!r}; expected 'type/item' such as '980/8224' "
                             "or a /ka/content/{type}/{item}/... URL"}
        tid, iid = int(m.group(1)), m.group(2)
        url = f"{self.BASE}/ka/content/{tid}/{iid}/x"
        raw = self._fetch(url)
        if raw.startswith("ERROR"):
            hint = (" (this item type's detail pages are no longer served by the site)"
                    if tid in self.SEARCH_ONLY_TYPES else "")
            return {"error": f"{url}: {raw}{hint}"}
        i = raw.find('class="pdata-details-content"')
        if i < 0:
            return {"error": f"{url}: no 'pdata-details-content' block — not a detail page "
                             "or structure changed"}
        block = raw[i:]
        end = len(block)
        for marker in (r'<div class="col-lg-12">\s*<h4>', r'<footer'):
            mm = re.search(marker, block)
            if mm:
                end = min(end, mm.start())
        block = block[:end]
        tm = re.search(r"<h1[^>]*>(.*?)</h1>", block, re.S)
        if not tm:
            return {"error": f"{url}: no <h1> title — structure changed"}
        dm = re.search(r"<p>\s*(\d{4}-\d{2}-\d{2})\s*</p>", block[:tm.start()])
        hr = block.find("<hr", tm.end())
        body = block[hr:] if hr >= 0 else block[tm.end():]
        body = re.sub(r"^<hr\s*/?>", "", body)
        section, sec_name, binding = self._section_by_type(tid)
        text = _text(body)
        return self._item(
            id=f"{tid}/{iid}", title=_clean(tm.group(1)), date=dm.group(1) if dm else "",
            url=url, pdf_url=None, doc_type=sec_name, section=section,
            binding=binding or self.BINDING, text=text,
            attachments=_pdf_links(body, self.BASE + "/"),
        )


# ══════════════════════════════════════════════════════════════
#  State Audit Office — www.sao.ge
# ══════════════════════════════════════════════════════════════

class StateAuditAPI(_StrictBase):
    """State Audit Office of Georgia (სახელმწიფო აუდიტის სამსახური), www.sao.ge.

    search_reports() — audit reports (audit=True, ~1,050 since 2010) or budget
    opinions (audit=False) with the site's own filters; get_report() — summary,
    recommendations and PDF links; filters() — the live option lists (sector,
    audit type, audited body, period, state level); presidium_decisions() and
    documents() — the PDF lists; annual_reports() — annual activity reports
    (2016→, numeric-entity PDF links, pager pages 1-2).
    """

    BASE = "https://www.sao.ge"
    BODY = "სახელმწიფო აუდიტის სამსახური"
    BINDING = ("audit report — findings and recommendations addressed to the audited entity; "
               "recommendations are non-binding (implementation is monitored by the SAO)")
    PAGE_SIZE = 10
    REPORTS_PATH = "/ka/ანგარიშები"
    ANNUAL_REPORTS_PATH = "/ka/about-us/Annual-Reports"
    ANNUAL_PAGE_SIZE = 10
    MAX_ANNUAL_PAGES = 10

    DOC_SECTIONS = {
        "presidium_decisions": ("/ka/reports_/presidium-decisions", "პრეზიდიუმის გადაწყვეტილებები",
                                "decision of the SAO Presidium (administrative act on a complaint "
                                "or procedural matter; appealable to court)"),
        "recommendation_monitoring": ("/ka/reports_/Recommendation-Implementation-System",
                                      "რეკომენდაციების მონიტორინგი",
                                      "statistics on implementation of SAO recommendations — "
                                      "informational"),
        "municipal_summaries": ("/ka/reports_/მუნიციპალიტეტების-აუდიტების-შემაჯამებელი-ანგარიშები",
                                "მუნიციპალიტეტების აუდიტების შემაჯამებელი ანგარიშები",
                                "summary of municipal audits — informational"),
        "annual_audit_plan": ("/ka/reports_/აუდიტორული-საქმიანობის-წლიური-გეგმა",
                              "აუდიტორული საქმიანობის წლიური გეგმა",
                              "annual audit plan and its amendments — informational"),
    }
    FILTER_NAMES = ("SectorIds", "TypeIds", "OfficeIds", "Period", "StateLevelIds")

    def __init__(self, rate_limit: float = 0.3):
        super().__init__(rate_limit)
        self._filters = {}

    def _url(self, path: str, params=None) -> str:
        u = self.BASE + urllib.parse.quote(path, safe="/_-.")
        if params:
            u += "?" + urllib.parse.urlencode(params, doseq=True)
        return u

    # ── reports ───────────────────────────────────────────────
    @staticmethod
    def _ids(values) -> list:
        if values is None:
            return []
        if isinstance(values, (str, int)):
            values = [values]
        out = []
        for v in values:
            if not re.fullmatch(r"\d+", str(v).strip()):
                raise ValueError(f"filter ids must be numeric, got {v!r} (see filters())")
            out.append(str(v).strip())
        return out

    def search_reports(self, query: str = "", page: int = 1, audit: bool = True,
                       sector_ids: Optional[Iterable] = None,
                       type_ids: Optional[Iterable] = None,
                       office_ids: Optional[Iterable] = None,
                       periods: Optional[Iterable] = None,
                       date_from: Optional[str] = None, date_to: Optional[str] = None,
                       state_level_ids: Optional[Iterable] = None) -> dict:
        """
        Audit reports (audit=True) or budget reports/opinions (audit=False), newest
        first, 10 per page, filtered server-side.

        Args:
            query: phrase searched by the site (Phrase)
            sector_ids / type_ids / office_ids: ids from filters() (audit only).
                type_ids: 6 financial, 7 compliance, 8 financial+compliance,
                9 performance audit
            periods: audited years, e.g. [2022, 2023] (not the publication year)
            date_from / date_to: publication date range, YYYY-MM-DD
            state_level_ids: budget reports only — 3 central, 12 Adjara,
                13 Abkhazia, 14 local
        """
        if page < 1:
            return {"error": "page must be >= 1"}
        try:
            params = [("IsAudit", "true" if audit else "false")]
            if query and query.strip():
                params.append(("Phrase", query.strip()))
            for name, vals in (("SectorIds", sector_ids), ("TypeIds", type_ids),
                               ("OfficeIds", office_ids), ("Period", periods),
                               ("StateLevelIds", state_level_ids)):
                params += [(name, v) for v in self._ids(vals)]
        except ValueError as e:
            return {"error": str(e)}
        for name, d in (("StartDate", date_from), ("EndDate", date_to)):
            if d:
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
                    return {"error": f"{name} must be YYYY-MM-DD, got {d!r}"}
                params.append((name, d))
        if page > 1:
            params.append(("page", page))
        url = self._url(self.REPORTS_PATH, params)
        raw = self._fetch(url)
        if raw.startswith("ERROR"):
            return {"error": f"{_readable_url(url)}: {raw}"}
        if 'name="Phrase"' not in raw:
            return {"error": f"{_readable_url(url)}: report list form not found — "
                             "www.sao.ge structure may have changed"}
        self._remember_filters(raw, audit)
        items = []
        blocks = re.split(r'<div class="report-item', raw)[1:]
        for block in blocks:
            block = block.split('<div class="row-divider', 1)[0]
            tm = re.search(r'class="report-title"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
            if not tm:
                return {"error": f"{_readable_url(url)}: report item without a.report-title — "
                                 "structure changed"}
            dm = re.search(r'class="report-date[^"]*"[^>]*>([^<]+)<', block)
            sm = re.search(r'class="top-subtitle[^"]*"[^>]*>([^<]*)<', block)
            labels = {}
            for lab, val in re.findall(r"<span>([^<:]+):</span>\s*<span>(.*?)</span>",
                                       _html_lib.unescape(block), re.S):
                labels[lab.strip()] = _clean(val)
            rurl = _quote_url(urllib.parse.urljoin(self.BASE, _html_lib.unescape(tm.group(1))))
            items.append(self._item(
                id=self._report_id(rurl), title=_clean(tm.group(2)),
                date=_norm_date(dm.group(1)) if dm else "", url=rurl, pdf_url=None,
                doc_type=("audit report" if audit else "budget report"),
                audit_type=labels.get("ტიპი", ""), audited_period=labels.get("პერიოდი", ""),
                sector=_clean(sm.group(1)) if sm else "",
            ))
        pages = [int(n) for n in re.findall(r"[?&;]page=(\d+)", _html_lib.unescape(raw))]
        total_pages = max(pages + [page if items else 0]) if (pages or items) else 0
        out = {"query": query, "audit": audit, "page": page, "page_size": self.PAGE_SIZE,
               "total_pages": total_pages, "url": url, "items": items}
        if not items:
            out["note"] = ("no reports match these filters" if page == 1
                           else f"page {page} is past the last page")
        return out

    @staticmethod
    def _report_id(url: str) -> str:
        return urllib.parse.unquote(url.rsplit("/", 1)[-1])

    def _remember_filters(self, raw: str, audit: bool):
        key = "audit" if audit else "budget"
        if key in self._filters:
            return
        out = {}
        for name in self.FILTER_NAMES:
            m = re.search(rf'<select[^>]*name="{name}"[^>]*>(.*?)</select>', raw, re.S)
            if m:
                out[name] = [{"id": v, "name": _clean(t)} for v, t in
                             re.findall(r'<option[^>]*value="([^"]*)"[^>]*>(.*?)</option>',
                                        m.group(1), re.S) if v]
        if out:
            self._filters[key] = out

    def filters(self, audit: bool = True) -> dict:
        """Live option lists of the report filter form: {SectorIds, TypeIds,
        OfficeIds (audited bodies), Period} for audit reports, {StateLevelIds,
        Period, …} for budget reports — each a list of {"id", "name"}."""
        key = "audit" if audit else "budget"
        if key not in self._filters:
            url = self._url(self.REPORTS_PATH, {"IsAudit": "true" if audit else "false"})
            raw = self._fetch(url)
            if raw.startswith("ERROR"):
                return {"error": f"{_readable_url(url)}: {raw}"}
            self._remember_filters(raw, audit)
            if key not in self._filters:
                return {"error": "filter form not found — www.sao.ge structure may have changed"}
        return {"audit": audit, "filters": self._filters[key]}

    def get_report(self, id_or_url: str) -> dict:
        """
        One report page: title, date, sector, audited period, summary text
        (``text``), recommendations text, ``pdf_url`` (full report) and
        ``documents`` (other PDFs: recommendation letters, annexes).

        Accepts the url/id returned by search_reports() (".../<slug>ka.html").
        """
        s = _html_lib.unescape(str(id_or_url).strip())
        if s.startswith("http"):
            if urllib.parse.urlsplit(s).netloc not in ("www.sao.ge", "sao.ge"):
                return {"error": f"not a sao.ge URL: {s}"}
            url = _quote_url(s)
        else:
            slug = urllib.parse.unquote(s).lstrip("/")
            if slug.startswith("ka/"):
                slug = slug[3:]
            if not re.search(r"(ka|en)\.html$", slug):
                return {"error": f"expected a report id ending in 'ka.html', got {s!r}"}
            url = _quote_url(f"{self.BASE}/ka/{slug}")
        raw = self._fetch(url)
        if raw.startswith("ERROR"):
            return {"error": f"{_readable_url(url)}: {raw}"}
        i = raw.find('class="report-view"')
        if i < 0:
            return {"error": f"{_readable_url(url)}: no 'report-view' block — not a report "
                             "page or structure changed"}
        view = raw[i:]
        tm = re.search(r'<span class="report-title"[^>]*>(.*?)</span>', view, re.S)
        if not tm:
            return {"error": f"{_readable_url(url)}: report title not found — structure changed"}
        dm = re.search(r'class="[^"]*report-date[^"]*"[^>]*>([^<]+)<', view)
        sm = re.search(r'section-header--secondary[^"]*"[^>]*>\s*<span class="float-left"[^>]*>([^<]*)<',
                       view)
        # Only the report's OWN header: the page continues with tabs and then cards of OTHER
        # reports, whose "ტიპი:" / "პერიოდი:" labels must never be attributed to this one.
        tab = view.find('id="report_review_tab"', tm.end())
        header = view[:tab] if tab > 0 else view[:tm.end() + 2000]
        labels = {}
        for lab, val in re.findall(r"<span>([^<:]+):</span>\s*<span>(.*?)</span>",
                                   _html_lib.unescape(header), re.S):
            labels[lab.strip()] = _clean(val)
        main = re.search(r'<a\b[^>]*class="[^"]*report-download[^"]*"[^>]*>', view)
        pdf_url = None
        if main:
            hm = re.search(r'href="([^"]+)"', main.group(0))
            pdf_url = _quote_url(urllib.parse.urljoin(self.BASE, _html_lib.unescape(hm.group(1)))) \
                if hm else None
        documents = []
        for tag, label in re.findall(
                r'(<a\b[^>]*class="[^"]*document-download[^"]*"[^>]*>)(.*?)</a>', view, re.S):
            hm = re.search(r'href="([^"]+)"', tag)
            if hm:
                documents.append({"title": _clean(label), "url": _quote_url(
                    urllib.parse.urljoin(self.BASE, _html_lib.unescape(hm.group(1))))})

        def pane(pid: str) -> str:
            pm = re.search(rf'id="{pid}"[^>]*>\s*<div class="article-content"[^>]*>(.*?)'
                           rf'</div>\s*</div>', view, re.S)
            return pm.group(1) if pm else ""

        review, recs = pane("report_review"), pane("report_recommendation")
        for d in _pdf_links(recs, self.BASE + "/"):
            if d["url"] not in {x["url"] for x in documents}:
                documents.append(d)
        out = self._item(
            id=self._report_id(url), title=_clean(tm.group(1)),
            date=_norm_date(dm.group(1)) if dm else "", url=url, pdf_url=pdf_url,
            doc_type="audit report", sector=_clean(sm.group(1)) if sm else "",
            audited_period=labels.get("პერიოდი", ""), audit_type=labels.get("ტიპი") or None,
            text=_text(review), recommendations=_text(recs), documents=documents,
            recommendations_binding="non-binding recommendations to the audited entity",
        )
        if out["audit_type"] is None:
            out["audit_type_note"] = ("the report page does not state the audit type (financial / "
                                      "compliance / performance): it is shown only on the search row "
                                      "(search_reports / sao_report_search)")
        return out

    # ── PDF lists (Presidium decisions etc.) ──────────────────
    def _doc_page(self, section: str, page: int) -> dict:
        path, name, binding = self.DOC_SECTIONS[section]
        url = self._url(path, {"page": page} if page > 1 else None)
        raw = self._fetch(url)
        if raw.startswith("ERROR"):
            return {"error": f"{_readable_url(url)}: {raw}"}
        i = raw.find('class="link-list"')
        if i < 0:
            if page > 1 and "section-header" in raw:
                return {"url": url, "items": [], "pages": []}
            return {"error": f"{_readable_url(url)}: no 'link-list' block — structure changed"}
        items = []
        for href, label in re.findall(
                r'class="document-download"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', raw[i:], re.S):
            title = _clean(label)
            pdf = _quote_url(urllib.parse.urljoin(self.BASE, _html_lib.unescape(href)))
            num = re.search(r"№\s*([\d/\-]+)", title)
            dm = re.search(r"(\d{4})\s*წლის\s*(\d{1,2})\s*([ა-ჰ]+)", title)
            date = ""
            if dm:
                date = _norm_date(f"{dm.group(2)} {dm.group(3)} {dm.group(1)}")
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
                    date = ""
            items.append(self._item(
                id=_readable_url(pdf).rsplit("/", 1)[-1], title=title, date=date,
                number=num.group(1) if num else "", url=_quote_url(self._url(path)),
                pdf_url=pdf, doc_type=name, binding=binding, section=section,
            ))
        pages = [int(n) for n in re.findall(r"[?&;]page=(\d+)", _html_lib.unescape(raw))]
        return {"url": url, "items": items, "pages": pages}

    def documents(self, section: str = "presidium_decisions", page: int = 1,
                  query: str = "") -> dict:
        """
        PDF lists: presidium_decisions (10/page, ~25 in total),
        recommendation_monitoring, municipal_summaries, annual_audit_plan.
        With ``query`` all pages are read and titles matched locally.
        Presidium items carry ``number`` and ``date`` parsed from the title.
        """
        if section not in self.DOC_SECTIONS:
            return {"error": f"unknown section {section!r}; use one of {list(self.DOC_SECTIONS)}"}
        if page < 1:
            return {"error": "page must be >= 1"}
        q = (query or "").strip().lower()
        if not q:
            res = self._doc_page(section, page)
            if "error" in res:
                return res
            if not res["items"] and page == 1:
                return {"error": f"{_readable_url(res['url'])}: no documents parsed — "
                                 "structure changed"}
            total_pages = max(res["pages"] + [page if res["items"] else 1])
            return {"section": section, "page": page, "total_pages": total_pages,
                    "url": res["url"], "items": res["items"],
                    **({"note": f"page {page} is past the last page"} if not res["items"] else {})}
        found = []
        for p in range(1, 21):
            res = self._doc_page(section, p)
            if "error" in res:
                return res
            if not res["items"]:
                break
            found += [it for it in res["items"] if q in it["title"].lower()]
            if p >= max(res["pages"] + [p]):
                break
        return {"section": section, "query": query, "mode": "local title match",
                "total": len(found), "page": 1, "items": found}

    def presidium_decisions(self, page: int = 1, query: str = "") -> dict:
        """Decisions of the SAO Presidium (PDFs) — shortcut for documents()."""
        return self.documents("presidium_decisions", page=page, query=query)

    # ── annual activity reports ───────────────────────────────
    def _annual_page(self, page: int) -> dict:
        url = self._url(self.ANNUAL_REPORTS_PATH, {"page": page} if page > 1 else None)
        raw = self._fetch(url)
        if raw.startswith("ERROR"):
            return {"error": f"{_readable_url(url)}: {raw}", "url": url}
        pager = re.search(r'<div class="pagination-container"[^>]*>(.*?)</div>',
                          raw, re.S)
        pager_html = _html_lib.unescape(pager.group(1) if pager else raw)
        pages = [int(n) for n in re.findall(r"[?&]page=(\d+)", pager_html)]
        i = raw.find('class="link-list"')
        if i < 0:
            if page > 1 and ("pagination-container" in raw or "Annual-Reports" in raw):
                return {"url": url, "items": [], "pages": pages}
            return {"error": f"{_readable_url(url)}: no 'link-list' block — "
                             "structure changed", "url": url}
        j = raw.find('<div class="pagination-container"', i)
        block = raw[i:j] if j > 0 else raw[i:]
        items = []
        for m in re.finditer(r"<a\b([^>]*)>(.*?)</a>", block, re.S):
            attrs, label_html = m.group(1), m.group(2)
            if "document-download" not in attrs:
                continue
            hm = re.search(r'href="([^"]+)"', attrs)
            if not hm:
                continue
            href = _html_lib.unescape(hm.group(1)).strip()
            if not href:
                continue
            pdf = _quote_url(urllib.parse.urljoin(self.BASE, href))
            title = _clean(label_html)
            if not title:
                continue
            ym = re.search(r"(\d{4})\s*წლის", title)
            year = int(ym.group(1)) if ym else None
            fname = _readable_url(pdf).rsplit("/", 1)[-1]
            items.append(self._item(
                id=fname, title=title, date="", number="", url=url, pdf_url=pdf,
                doc_type="annual activity report",
                binding=("annual activity report of the State Audit Office — "
                         "informational; not an audit finding on an entity"),
                year=year, filename=fname, section="annual_reports"))
        return {"url": url, "items": items, "pages": pages}

    def annual_reports(self, page: int = 1, query: str = "") -> dict:
        """SAO annual activity reports (`/ka/about-us/Annual-Reports`, PDF list).

        Each item: ``title``, ``year`` (from "<YYYY> წლის", None if absent),
        ``pdf_url`` (entity-unescaped, percent-encoded /Uploads/... URL), ``url``
        (the list page fetched), ``filename``, ``authority_level``/``body`` etc.
        ``page`` is 1-based (the live pager has pages 1-2; 10 reports on page 1).
        With ``query`` all pages are scanned (bounded) and titles/years matched
        locally (mode: local title/year match).
        """
        if isinstance(page, bool):
            return {"error": "page must be an integer >= 1"}
        try:
            page = int(page)
        except (TypeError, ValueError):
            return {"error": "page must be an integer >= 1"}
        if page < 1:
            return {"error": "page must be >= 1"}
        q = (query or "").strip()
        if q:
            ql = q.casefold()
            found, total_pages, scanned, first_url = [], 0, 0, None
            for p in range(1, self.MAX_ANNUAL_PAGES + 1):
                res = self._annual_page(p)
                if "error" in res:
                    return res
                if first_url is None:
                    first_url = res["url"]
                scanned = p
                pages, items = res["pages"], res["items"]
                total_pages = max(pages + [p if items else total_pages])
                if not items:
                    break
                for it in items:
                    hay = f"{it.get('year') or ''} {it['title']}".casefold()
                    if ql in hay:
                        found.append(it)
                if p >= max(pages + [p]):
                    break
            return {"section": "annual_reports", "query": query,
                    "mode": "local title/year match", "pages_scanned": scanned,
                    "page": 1, "total_pages": total_pages, "url": first_url,
                    "total": len(found), "items": found}
        res = self._annual_page(page)
        if "error" in res:
            return res
        items = res["items"]
        if not items and page == 1:
            return {"error": f"{_readable_url(res['url'])}: no annual reports parsed — "
                             "structure changed", "url": res["url"]}
        pages = res["pages"]
        if items:
            total_pages = max(pages + [page])
        else:
            total_pages = max(pages + [page - 1]) if pages else page - 1
        out = {"section": "annual_reports", "page": page,
               "page_size": self.ANNUAL_PAGE_SIZE, "total_pages": total_pages,
               "has_more": page < total_pages, "url": res["url"], "items": items}
        if not items:
            out["note"] = f"page {page} is past the last page"
        return out


# ══════════════════════════════════════════════════════════════
#  Archive of the pre-merger PDPS website — oldpdp.sao.ge
# ══════════════════════════════════════════════════════════════

_EN_MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"], 1)}


def _en_date(value: str) -> str:
    """'14 March, 2024' → '2024-03-14' ('' if unknown)."""
    m = re.search(r"(\d{1,2})\s+([A-Za-z]+),?\s+(\d{4})", value or "")
    if m and m.group(2).lower() in _EN_MONTHS:
        return f"{m.group(3)}-{_EN_MONTHS[m.group(2).lower()]:02d}-{int(m.group(1)):02d}"
    return ""


class OldPdpArchiveAPI(_StrictBase):
    """Archive of the former Personal Data Protection Inspector / State Inspector's
    Service / PDPS website (oldpdp.sao.ge, frozen in 2024; Laravel).

    What is UNIQUE here (not on pdp.sao.ge): annual activity reports 2013–2021 and
    interim statistics 2021–2023 (``documents("reports")``), ~860 press releases and
    statements 2012-12 → 2024-03 (``list_posts("press")``), library posts 2016 → 2024
    (video series, podcasts, "მსოფლიო პრაქტიკა" digests 2023-10 → 2024-02). Mostly
    DUPLICATED on the new site: legislation PDFs (``documents("legislation")``),
    the 2022+ reports, 2023-24 news. NOT available: the archive's decisions,
    recommendations, organisation and search pages all answer HTTP 500 — there is
    no archive of individual decisions anywhere.
    """

    BASE = "https://oldpdp.sao.ge"
    BODY = "პერსონალურ მონაცემთა დაცვის სამსახური (ძველი ვებგვერდის არქივი)"
    BINDING = "archived publication — informational, not binding"
    PAGE_SIZE = 10
    MAX_SCAN_PAGES = 30

    POST_SECTIONS = {
        "press": ("/ka/press", "პრესცენტრი (განცხადებები + სიახლეები)"),
        "statements": ("/ka/press/statement", "განცხადებები"),
        "stories": ("/ka/press/new-story", "სიახლეები"),
        "library": ("/ka/library", "ბიბლიოთეკა (ყველა)"),
        "library_news": ("/ka/library/news", "ბიბლიოთეკა — სიახლეები"),
        "library_video": ("/ka/library/video", "ბიბლიოთეკა — ვიდეო"),
    }
    DOC_SECTIONS = {
        "reports": ("/ka/about-us", "ანგარიშები, სტატისტიკა, საჯარო ინფორმაცია"),
        "legislation": ("/ka/legislation", "კანონმდებლობა"),
    }

    def __init__(self, rate_limit: float = 0.7):
        super().__init__(rate_limit)
        self._cache = {}

    def _get(self, path: str, params=None) -> str:
        url = self.BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
        if url not in self._cache:
            raw = self._fetch(url)
            if raw.startswith("ERROR"):
                return raw
            self._cache[url] = raw
        return self._cache[url]

    def _posts_page(self, section: str, page: int) -> dict:
        path, _name = self.POST_SECTIONS[section]
        url = self.BASE + path + (f"?page={page}" if page > 1 else "")
        raw = self._get(path, {"page": page} if page > 1 else None)
        if raw.startswith("ERROR"):
            return {"error": f"{url}: {raw}"}
        cards = re.split(r'<div class="post-tag news-card-item">', raw)[1:]
        items = []
        for card in cards:
            hm = re.search(r'href="(https?://oldpdp\.sao\.ge/ka/(?:press|library)/post/(\d+))"', card)
            tm = re.search(r"<h4[^>]*>(.*?)</h4>", card, re.S)
            if not hm or not tm:
                return {"error": f"{url}: news card without post link/title — structure changed"}
            dm = re.search(r"</svg>\s*</span>\s*([^<]+?)\s*</div>", card)
            items.append(self._item(
                id=hm.group(2), title=_clean(tm.group(1)), date=_en_date(dm.group(1)) if dm else "",
                url=hm.group(1), pdf_url=None, doc_type=self.POST_SECTIONS[section][1],
                section=section, source="oldpdp.sao.ge (archive)",
            ))
        if not items and page == 1:
            return {"error": f"{url}: no posts parsed on page 1 — structure changed"}
        pages = [int(n) for n in re.findall(r"[?&;]page=(\d+)", _html_lib.unescape(raw))]
        return {"url": url, "items": items, "total_pages": max(pages + [page if items else 1])}

    def list_posts(self, section: str = "press", page: int = 1) -> dict:
        """Archived press releases / library posts, newest first, 10 per page."""
        if section not in self.POST_SECTIONS:
            return {"error": f"unknown section {section!r}; use one of {list(self.POST_SECTIONS)}"}
        if page < 1:
            return {"error": "page must be >= 1"}
        res = self._posts_page(section, page)
        if "error" in res:
            return res
        out = {"section": section, "page": page, "page_size": self.PAGE_SIZE, **res}
        if not res["items"]:
            out["note"] = f"page {page} is past the last page"
        return out

    def search_posts(self, query: str, section: str = "press", max_pages: int = 10) -> dict:
        """Title match over the first ``max_pages`` list pages (the archive's own
        search is broken — HTTP 500). ``complete`` tells whether every page was read."""
        q = (query or "").strip().lower()
        if not q:
            return {"error": "query is required"}
        if section not in self.POST_SECTIONS:
            return {"error": f"unknown section {section!r}; use one of {list(self.POST_SECTIONS)}"}
        max_pages = max(1, min(int(max_pages), self.MAX_SCAN_PAGES))
        found, total_pages, scanned = [], None, 0
        for p in range(1, max_pages + 1):
            res = self._posts_page(section, p)
            if "error" in res:
                return res
            if not res["items"]:
                break
            scanned = p
            total_pages = max(total_pages or 0, res["total_pages"])
            found += [it for it in res["items"] if q in it["title"].lower()]
            if p >= total_pages:
                break
        return {"query": query, "section": section, "mode": "local title match",
                "pages_scanned": scanned, "total_pages": total_pages,
                "complete": bool(total_pages) and scanned >= total_pages,
                "total": len(found), "items": found}

    def get_post(self, post_id) -> dict:
        """Full text of an archived post (id from list_posts / search_posts)."""
        if not re.fullmatch(r"\d{1,7}", str(post_id).strip()):
            return {"error": f"post id must be numeric, got {post_id!r}"}
        url = f"{self.BASE}/ka/press/post/{int(post_id)}"
        raw = self._get(f"/ka/press/post/{int(post_id)}")
        if raw.startswith("ERROR"):
            hint = " (the archive answers HTTP 500 for ids that do not exist)" if " 500" in raw else ""
            return {"error": f"{url}: {raw}{hint}"}
        i = raw.find('class="single-post-header')
        if i < 0:
            return {"error": f"{url}: no 'single-post-header' block — structure changed"}
        block = raw[i:]
        tm = re.search(r"<h2[^>]*>(.*?)</h2>", block, re.S)
        dm = re.search(r"<span>\s*(\d{4}-\d{2}-\d{2})(?: \d{2}:\d{2}:\d{2})?\s*</span>", block)
        bm = re.search(r'class="text clearfix[^"]*"[^>]*>(.*?)<div class="mobile-socials', block, re.S)
        body = bm.group(1) if bm else ""
        return self._item(
            id=str(int(post_id)), title=_clean(tm.group(1)) if tm else "",
            date=dm.group(1) if dm else "", url=url, pdf_url=None, doc_type="არქივირებული პუბლიკაცია",
            source="oldpdp.sao.ge (archive)", text=_text(body),
            attachments=_pdf_links(body, self.BASE + "/"),
        )

    def documents(self, section: str = "reports", query: str = "") -> dict:
        """File lists: ``reports`` (the about-us page: annual reports 2013 →, statistics,
        inspection plans, quarterly public-information reports; ``category`` = tab)
        or ``legislation`` (laws, orders, forms). ``query`` filters titles."""
        if section not in self.DOC_SECTIONS:
            return {"error": f"unknown section {section!r}; use one of {list(self.DOC_SECTIONS)}"}
        path, name = self.DOC_SECTIONS[section]
        url = self.BASE + path
        raw = self._get(path)
        if raw.startswith("ERROR"):
            return {"error": f"{url}: {raw}"}
        blocks = re.split(r'class="content-block', raw) if section == "reports" else [raw]
        items, q = [], (query or "").strip().lower()
        for block in blocks:
            hm = re.search(r'<h2 class="title[^"]*"[^>]*>(.*?)</h2>', block, re.S)
            category = _clean(hm.group(1)) if hm else name
            for part in re.split(r'class="name has-sound"', block)[1:]:
                tm = re.match(r"[^>]*>(.*?)(?:</div>|<div)", part, re.S)
                links = re.findall(r'<a href="([^"]+)"[^>]*class="download-pdf', part[:3000])
                if not tm or not links:
                    continue
                title = _clean(tm.group(1))
                direct = [h for h in links if "/download/" not in h]
                dl = [h for h in links if "/download/" in h]
                file_url = _quote_url(urllib.parse.urljoin(self.BASE + "/", _html_lib.unescape(
                    (direct or dl)[0])))
                ym = re.search(r"(20\d\d)", title)
                if q and q not in (title + " " + category).lower():
                    continue
                items.append(self._item(
                    id=_readable_url(file_url).rsplit("/", 1)[-1], title=title, date="",
                    year=ym.group(1) if ym else "", url=url, pdf_url=file_url,
                    download_url=(_quote_url(urllib.parse.urljoin(self.BASE + "/", dl[0]))
                                  if dl else None),
                    doc_type=category, category=category, section=section,
                    source="oldpdp.sao.ge (archive)",
                ))
        if not items and not q:
            return {"error": f"{url}: no documents parsed — structure changed"}
        return {"section": section, "query": query, "total": len(items), "url": url,
                "items": items}


# ══════════════════════════════════════════════════════════════
#  Journal of Personal Data Protection Law — journalpdp.sao.ge
# ══════════════════════════════════════════════════════════════

class PdpJournalAPI(_StrictBase):
    """„პერსონალურ მონაცემთა დაცვის სამართლის ჟურნალი" (Journal of Personal Data
    Protection Law, ISSN 2720-8761, published by the Service since 2023) at
    journalpdp.sao.ge. Issues → articles (title, authors, abstract) → PDF.

    The article pages link PDFs on the dead host journal.pdps.ge; they are rewritten
    to https://journalpdp.sao.ge/doc/… (verified). Listing pages truncate titles and
    abstracts mid-character — get_article() returns the full ones. Articles are
    keyed by the global ``adgi`` id (PDF file names repeat across issues).
    """

    BASE = "https://journalpdp.sao.ge"
    BODY = "პერსონალურ მონაცემთა დაცვის სამსახური — სამართლის ჟურნალი"
    KIND = "academic_journal"
    BINDING = "academic article (doctrine) — persuasive only, not binding"

    def __init__(self, rate_limit: float = 0.7):
        super().__init__(rate_limit)
        self._cache = {}

    def _get(self, params: dict) -> str:
        url = self.BASE + "/?" + urllib.parse.urlencode(params)
        if url not in self._cache:
            raw = self._fetch(url)
            if raw.startswith("ERROR"):
                return raw
            self._cache[url] = raw
        return self._cache[url]

    def _pdf(self, href: str) -> str:
        h = _html_lib.unescape(href)
        path = urllib.parse.urlsplit(h).path if h.startswith("http") else "/" + h.lstrip("./")
        return _quote_url(self.BASE + path)

    def issues(self) -> dict:
        """All issues: archived ones (id = 'YYYY-MM-DD') + the current one (id = 'current')."""
        raw = self._get({"cat": "arq", "leng": "ge"})
        if raw.startswith("ERROR"):
            return {"error": f"{self.BASE}/?cat=arq&leng=ge: {raw}"}
        found = re.findall(r"href='\?cat=arq&(?:amp;)?leng=ge&(?:amp;)?arq=(\d{4}-\d{2}-\d{2})'"
                           r"[^>]*>\s*<p>(.*?)</p>", raw, re.S)
        items = [{"issue_id": d, "label": _clean(lbl), "published": d,
                  "url": f"{self.BASE}/?cat=arq&leng=ge&arq={d}"} for d, lbl in found]
        cur = self._get({"cat": "nomer", "leng": "ge"})
        if cur.startswith("ERROR"):
            return {"error": f"{self.BASE}/?cat=nomer&leng=ge: {cur}"}
        lm = re.search(r"<div class='mtext'>\s*<span>(.*?)</span>", cur, re.S)
        if lm:
            items.append({"issue_id": "current", "label": _clean(lm.group(1)), "published": "",
                          "url": f"{self.BASE}/?cat=nomer&leng=ge"})
        if not items:
            return {"error": "no issues parsed — journalpdp.sao.ge structure changed"}
        items.sort(key=lambda x: x["published"] or "9999")
        return {"total": len(items), "items": items, "body": self.BODY}

    def articles(self, issue: str = "current") -> dict:
        """Articles of one issue ('current' or an issue_id 'YYYY-MM-DD' from issues())."""
        issue = str(issue).strip()
        if issue == "current":
            params = {"cat": "nomer", "leng": "ge"}
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", issue):
            params = {"cat": "arq", "leng": "ge", "arq": issue}
        else:
            return {"error": f"issue must be 'current' or 'YYYY-MM-DD' (see issues()), got {issue!r}"}
        url = self.BASE + "/?" + urllib.parse.urlencode(params)
        raw = self._get(params)
        if raw.startswith("ERROR"):
            return {"error": f"{url}: {raw}"}
        items = []
        for block in re.split(r"<div class='mtext'>", raw)[1:]:
            am = re.search(r"<a href='[^']*adgi=(\d+)[^']*'>\s*<p>(.*?)</p>\s*</a>", block, re.S)
            if not am:
                continue
            label = _clean(block[:am.start()])
            au = re.search(r'<p style="margin-top: -10px;">(.*?)</p>', block, re.S)
            ab = re.search(r"<div class='desc'></div>\s*<span>(.*?)</span>", block, re.S)
            authors = [a.strip() for a in _clean(au.group(1)).split("∘") if a.strip()] if au else []
            items.append(self._item(
                id=am.group(1), title=_clean(am.group(2)).replace("�", ""),
                issue=label, url=f"{self.BASE}/?cat=nomer&leng=ge&adgi={am.group(1)}",
                pdf_url=None, authors=authors, doc_type="სამეცნიერო სტატია",
                abstract=_clean(ab.group(1)).replace("�", "") if ab else "",
                truncated=True,
            ))
        if not items:
            return {"error": f"{url}: no articles parsed — unknown issue or structure changed"}
        return {"issue": issue, "total": len(items), "url": url, "items": items,
                "note": "titles/abstracts are truncated by the site in listings — "
                        "use get_article(id) for the full text and PDF"}

    def get_article(self, article_id) -> dict:
        """One article: full title, authors, abstract, issue, pdf_url (read with pdf_text)."""
        if not re.fullmatch(r"\d{1,6}", str(article_id).strip()):
            return {"error": f"article id (adgi) must be numeric, got {article_id!r}"}
        aid = int(article_id)
        url = f"{self.BASE}/?cat=nomer&leng=ge&adgi={aid}"
        raw = self._get({"cat": "nomer", "leng": "ge", "adgi": aid})
        if raw.startswith("ERROR"):
            return {"error": f"{url}: {raw}"}
        i = raw.find("<div class='textv'>")
        if i < 0:
            return {"error": f"{url}: no article block — structure changed"}
        block = raw[i:]
        end = block.find("<hr")
        block = block[:end] if end > 0 else block
        tm = re.search(r"<b>(.*?)</b>", block, re.S)
        if not tm or not _clean(tm.group(1)):
            return {"error": f"{url}: no article with id {aid} (the site returns an empty page)"}
        lm = re.search(r"<span>(.*?)</span>", block, re.S)
        rest = block[tm.end():]
        am = re.match(r"\s*<br\s*/?>(.*?)<br", rest, re.S)
        authors = [a.strip() for a in _clean(am.group(1)).split("∘") if a.strip()] if am else []
        abm = re.search(r"<div class='abstrakt'>.*?</div>(.*?)(?:<span>\s*იხილეთ სრული|$)", rest, re.S)
        pm = re.search(r'href="([^"]*/doc/[^"]+)"', block)
        return self._item(
            id=str(aid), title=_clean(tm.group(1)), issue=_clean(lm.group(1)) if lm else "",
            url=url, pdf_url=self._pdf(pm.group(1)) if pm else None, authors=authors,
            abstract=_text(abm.group(1)) if abm else "", doc_type="სამეცნიერო სტატია",
        )

    def search(self, query: str) -> dict:
        """Local match of ``query`` in titles, authors and abstracts of every issue
        (the journal has no search). Listing text is truncated, so a phrase that
        sits late in a long title/abstract may be missed."""
        q = (query or "").strip().lower()
        if not q:
            return {"error": "query is required"}
        iss = self.issues()
        if "error" in iss:
            return iss
        found = []
        for it in iss["items"]:
            res = self.articles(it["issue_id"])
            if "error" in res:
                return res
            found += [a for a in res["items"]
                      if q in " ".join([a["title"], a["abstract"], *a["authors"]]).lower()]
        return {"query": query, "mode": "local match (titles, authors, abstracts)",
                "issues_scanned": len(iss["items"]), "total": len(found), "items": found}


# ══════════════════════════════════════════════════════════════
#  Live test
# ══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    ok = True

    def show(label, res, n=2):
        global ok
        if "error" in res:
            print(f"  ✗ {label}: {res['error']}")
            ok = False
            return False
        total = res.get("total", res.get("total_pages"))
        print(f"  ✓ {label}: total={total} pages={res.get('total_pages')} items={len(res['items'])}")
        for it in res["items"][:n]:
            print(f"      [{it['date'] or '----------'}] {it.get('number') or ''} "
                  f"{it['title'][:90]}")
            print(f"        {it['pdf_url'] or it['url']}")
        if not res["items"]:
            ok = False
        return bool(res["items"])

    print("=== DataProtectionAPI (pdp.sao.ge) ===")
    pdp = DataProtectionAPI()
    dec = pdp.list("decisions")
    show("decisions p1", dec)
    show("recommendations p1", pdp.list("recommendations"))
    show("recommendations p6 (undated cards)", pdp.list("recommendations", page=6), n=1)
    show("international_decisions", pdp.list("international_decisions"), n=1)
    show("bylaws", pdp.list("bylaws"), n=1)
    show("reports", pdp.list("reports"), n=1)
    r = pdp.search("პრეცედენტ", section="recommendations")
    show("search recommendations 'პრეცედენტ'", r, n=1)
    r = pdp.search("ვიდეოთვალთვალ", section="decisions")
    show("search decisions 'ვიდეოთვალთვალ' (site search)", r)
    if dec.get("items"):
        d = pdp.get(dec["items"][0]["id"])
        if "error" in d:
            print(f"  ✗ get: {d['error']}"); ok = False
        else:
            print(f"  ✓ get {d['id']}: [{d['date']}] {d['title'][:80]} — {len(d['text'])} chars, "
                  f"{len(d['attachments'])} attachments")
            print("      " + d["text"][:200].replace("\n", " "))
    bad = pdp.list("nonexistent")
    print(f"  ✓ unknown section → error: {bad.get('error', '')[:60]}" if "error" in bad
          else "  ✗ unknown section did not error")

    print("\n=== StateAuditAPI (www.sao.ge) ===")
    sao = StateAuditAPI()
    rep = sao.search_reports()
    show("audit reports p1", rep)
    show("performance audits, health sector, period 2022",
         sao.search_reports(sector_ids=[20], type_ids=[9], periods=[2022]))
    show("phrase 'საპენსიო'", sao.search_reports("საპენსიო"))
    show("budget reports", sao.search_reports(audit=False), n=1)
    show("reports published 2024", sao.search_reports(date_from="2024-01-01", date_to="2024-12-31"), n=1)
    f = sao.filters()
    if "error" in f:
        print(f"  ✗ filters: {f['error']}"); ok = False
    else:
        print("  ✓ filters: " + ", ".join(f"{k}={len(v)}" for k, v in f["filters"].items()))
    if rep.get("items"):
        g = sao.get_report(rep["items"][0]["url"])
        if "error" in g:
            print(f"  ✗ get_report: {g['error']}"); ok = False
        else:
            print(f"  ✓ get_report: [{g['date']}] {g['title'][:80]}")
            print(f"      sector={g['sector']} period={g['audited_period']} "
                  f"text={len(g['text'])} chars recs={len(g['recommendations'])} chars")
            print(f"      pdf={g['pdf_url']}")
            print(f"      documents={[x['title'] for x in g['documents']]}")
    show("presidium decisions p1", sao.presidium_decisions())
    show("presidium decisions p3", sao.presidium_decisions(page=3), n=1)
    show("annual audit plan", sao.documents("annual_audit_plan"), n=1)
    ar = sao.annual_reports()
    if "error" in ar:
        print(f"  ✗ annual reports: {ar['error']}"); ok = False
    else:
        print(f"  ✓ annual reports: page={ar['page']} last={ar['total_pages']} "
              f"items={len(ar['items'])}")
        for it in ar["items"][:2]:
            print(f"      [{it.get('year')}] {it['title'][:80]}")
            print(f"        {it['pdf_url']}")
    show("recommendation monitoring", sao.documents("recommendation_monitoring"), n=1)
    show("municipal summaries", sao.documents("municipal_summaries"), n=1)
    t0 = time.time()
    e = pdp.get("1068/3372")
    print(f"  ✓ 404 not retried: {time.time() - t0:.1f}s — {e.get('error', '')[:70]}"
          if "error" in e and time.time() - t0 < 5 else f"  ✗ 404 handling: {e}")

    print("\n=== OldPdpArchiveAPI (oldpdp.sao.ge) ===")
    old = OldPdpArchiveAPI()
    show("press p1", old.list_posts("press"))
    show("press last page", old.list_posts("press", page=87), n=1)
    show("library p1", old.list_posts("library"), n=1)
    rep_old = old.documents("reports")
    show("about-us documents", rep_old, n=1)
    if "items" in rep_old:
        ann = [d for d in rep_old["items"] if d["category"] == "ანგარიშები"]
        print(f"      annual reports: {len(ann)} — years "
              f"{sorted({d['year'] for d in ann if d['year']})}")
    show("legislation", old.documents("legislation"), n=1)
    show("search library 'ვიდეორგოლი' (3 pages)", old.search_posts("ვიდეორგოლი", "library", 3), n=1)
    p = old.get_post(3027)
    if "error" in p:
        print(f"  ✗ get_post: {p['error']}"); ok = False
    else:
        print(f"  ✓ get_post 3027: [{p['date']}] {p['title'][:70]} — {len(p['text'])} chars")
    b = old.get_post(9999999)
    print(f"  ✓ missing post → error: {b['error'][:90]}" if "error" in b
          else "  ✗ missing post did not error")

    print("\n=== PdpJournalAPI (journalpdp.sao.ge) ===")
    jr = PdpJournalAPI()
    iss = jr.issues()
    if "error" in iss:
        print(f"  ✗ issues: {iss['error']}"); ok = False
    else:
        print(f"  ✓ issues: {[(i['issue_id'], i['label']) for i in iss['items']]}")
    arts = jr.articles("2024-11-05")
    show("articles 2024 №1", arts)
    if arts.get("items"):
        a = jr.get_article(arts["items"][1]["id"])
        if "error" in a:
            print(f"  ✗ get_article: {a['error']}"); ok = False
        else:
            print(f"  ✓ get_article {a['id']}: {a['title'][:70]} | authors={len(a['authors'])} "
                  f"abstract={len(a['abstract'])} chars")
            print(f"      pdf={a['pdf_url']}")
            if a["pdf_url"]:
                req = urllib.request.Request(a["pdf_url"], headers={"User-Agent": jr.UA,
                                                                    "Range": "bytes=0-7"})
                with urllib.request.urlopen(req, timeout=60) as r:
                    print(f"      PDF check: HTTP {r.status} {r.headers.get('Content-Type')}")
    show("journal search 'GDPR'", jr.search("GDPR"), n=1)
    print("\nALL OK" if ok else "\nSOME CHECKS FAILED")
