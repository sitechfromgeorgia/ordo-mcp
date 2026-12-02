#!/usr/bin/env python3
"""
procurement_api.py — Georgian public procurement (State Procurement Agency and linked systems)
==============================================================================================
Zero dependencies (stdlib only), same style as agencies_api.py / sao_api.py: every class
subclasses sao_api._StrictBase (court_api._BaseAPI: rate limit, cookies, a definitive HTTP
status is returned at once, network errors / 429 / 5xx retried).

Reverse-engineered 2026-12-03.

  Source                                   Class                      What
  ---------------------------------------  -------------------------  ----------------------------------
  procurement.gov.ge (ASP.NET CMS)         ProcurementAgencySiteAPI   news, market-research notices,
                                                                      every /ka/page/* document page
  drc.gov.ge (Laravel / iGenerator)        DrcSiteAPI                 Dispute Resolution Council e-library + news
  cpp.procurement.gov.ge (Laravel)         ConstructionPricesAPI      construction reference prices (JSON search)
  tenders.procurement.gov.ge/public (PHP)  EProcurementAPI            the e-procurement system's GUEST view:
                                                                      tenders, bids, results, contracts, payments,
                                                                      CMR simplified purchases, CON contracts,
                                                                      SMP consent requests, ePLAN plans, MRS market
                                                                      research, organisations, CPV, classifiers

ROBOTS POLICY for tenders.procurement.gov.ge (robots.txt: ``User-agent: * / Disallow: /``):
the project owner decided (2026-12-03) to include it for ON-DEMAND SINGLE LOOKUPS only, as
for Sakpatenti: one call = one page = one request (plus the session GET when a session is
needed and the filter POST + page GET pair for page N > 1; a name→id lookup adds one
autocomplete request), >= 1.5 s pacing shared by every instance (class level), 1 h cache,
no UA tricks, no bulk / "all pages" / export helpers. A CAPTCHA, a login form or a block is
returned as a structured error and never worked around. The other hosts have no robots
restriction (procurement.gov.ge has no robots.txt; cpp / drc allow everything).

Not wrappable / dead (checked 2026-12-03): ctd.cpb.gov.ge (= ctd.spa.ge, login only),
opendata.spa.ge, charts.procurement.gov.ge, emarket.spa.ge (connection timeouts),
stats.spa.ge (HTTP 503 maintenance page), vod.spa.ge (revoked TLS certificate),
procurement.gov.ge/ka/rss (404), the e-procurement "today's bids" view (Facebook login),
cpp table export (a file download — not wrapped).

E-procurement guest view (tenders.procurement.gov.ge/public/)
-------------------------------------------------------------
* Session: ``GET /public/?lang=ge`` sets ``SPALITE`` (PHP session). Every AJAX call sends
  ``X-Requested-With: XMLHttpRequest``. Searches are POST-then-page: the POST stores the
  filter in the session and answers page 1; page N = ``GET <controller>?action=<list>&page=N``
  (``ssp_page`` / ``smp_page`` / ``splan_page`` for CMR / SMP / plans). The pager button gives
  the exact total: ``N&nbsp;ჩანაწერი&nbsp;(გვერდი: p/P)``; a page past the end answers an
  empty list (the wrapper does not request it).
* Page sizes are fixed by the site: tenders 4, CMR 5, CON 4, SMP 5, plans 10, MRS 5.
* Dates are ``dd.mm.yyyy``; ISO dates are SILENTLY ignored by the site (unfiltered answer),
  so the wrapper converts. End dates: tenders (``app_date_tlll`` — the site's own typo;
  ``app_date_till`` is ignored), SMP and MRS are EXCLUSIVE; CMR (contract date!) and CON are
  inclusive. The wrapper always takes an inclusive period and adds the day where needed.
  The plan (ePLAN) date filter is broken on the site (0 rows, "[var.prec_count]" pager) — not offered.
* A CAPTCHA on SMP pages belongs to the "add a comment" form (library/captcha.php) and is NOT a
  block; only a reCAPTCHA / hCaptcha widget or a bare captcha page is reported as captcha_required.
* ``app_reg_id`` matches the NUMERIC part only (the letter prefix is ignored, a partial number
  gives 0) — the wrapper filters the prefix itself.
* Inline PHP / Oracle warnings ("[8] Undefined offset … File: … Line:N", "TinyButStrong
  Error …", ORA-…) appear in several answers; they are stripped before parsing.
* File links (``library/files.php?mode=…``, ``library/contract.php?go=N``,
  ``library/getnbsfile.php?file_path=…``) download anonymously; ``pdf_text`` needs the host
  ``tenders.procurement.gov.ge`` in its allow-list to read them.
* Personal data: CMR rows carry individual suppliers' personal numbers (returned in
  ``supplier_personal_number`` + WARNING + ``match``); officials' names (who uploaded a
  document / edited a notice / a plan) and organisation contact persons, phones and e-mails
  are DROPPED by the wrapper.

Usage:
    from procurement_api import EProcurementAPI
    ep = EProcurementAPI()
    r = ep.search_tenders(supplier="416341202", supplier_result="won")
    t = ep.tender(r["items"][0]["id"]); c = ep.tender_contract(t["id"])
"""

import copy
import html as _html_lib
import json
import re
import sys
import threading
import time
import urllib.parse
from datetime import date, timedelta
from typing import Optional

from registries_api import NAME_MATCH_WARNING, WARNING as _REG_WARNING, _parse_date
from sao_api import _StrictBase

__all__ = ["ProcurementAgencySiteAPI", "DrcSiteAPI", "ConstructionPricesAPI", "EProcurementAPI",
           "WARNING"]

AUTHORITY_ADMIN_BODY = 1

WARNING = copy.deepcopy(_REG_WARNING)
WARNING["ka"] += (" სახელმწიფო შესყიდვების ერთიანი ელექტრონული სისტემის მონაცემები საცნობაროა: "
                  "ოფიციალური ჩანაწერი სისტემაშია (tenders.procurement.gov.ge). მიმწოდებელი შეიძლება "
                  "იყოს ფიზიკური პირი ან ინდივიდუალური მეწარმე.")
WARNING["en"] += (" Procurement data are reference copies of the unified e-procurement system "
                  "(tenders.procurement.gov.ge, the official record). Suppliers and bidders can be "
                  "natural persons or individual entrepreneurs.")
WARNING["agent_instruction"] += (" Quote the tender / CMR / contract number and its URL. An "
                                 "individual supplier's personal number is personal data — mention "
                                 "it only when the user's question needs it.")


# ══════════════════════════════════════════════════════════════
#  helpers
# ══════════════════════════════════════════════════════════════

def _err(message: str, code: str = "bad_input", **extra) -> dict:
    out = {"error": message, "error_code": code}
    out.update(extra)
    return out


def _fetch_err(raw: str, what: str) -> dict:
    """Map a _StrictBase 'ERROR: …' string to the error contract."""
    m = re.search(r"HTTP Error (\d+)", raw)
    if m:
        code = int(m.group(1))
        ec = {404: "not_found", 403: "blocked", 401: "login_required", 429: "rate_limited"}.get(code, "http_error")
        return _err(f"{what}: HTTP {code}", ec, http_status=code)
    return _err(f"{what}: {raw[7:200].strip()}", "network_error")


def _clean(fragment) -> str:
    """HTML fragment → one line of text."""
    if not fragment:
        return ""
    text = _html_lib.unescape(re.sub(r"<[^>]+>", " ", str(fragment)))
    text = text.replace("​", "").replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


_BLOCK_TAGS = re.compile(r"<\s*(?:br|/p|p|/div|/li|/tr|/h[1-6]|/section|/ul|/ol|/table|/thead|/tbody)\b[^>]*>|<\s*/?\s*br[^>]*>", re.I)


def _lines(fragment: str) -> list:
    """HTML → list of non-empty text lines (cells joined with ' | ')."""
    h = re.sub(r"<!--.*?-->|<script.*?</script>|<style.*?</style>", "", fragment or "", flags=re.S | re.I)
    h = _BLOCK_TAGS.sub("\n", h)
    h = re.sub(r"</t[dh]>", " | ", h, flags=re.I)
    t = _html_lib.unescape(re.sub(r"<[^>]+>", " ", h)).replace("​", "").replace("\xa0", " ")
    out = []
    for line in t.split("\n"):
        line = re.sub(r"[ \t\r]+", " ", line).strip()
        line = re.sub(r"(\s*\|\s*)+$", "", line).strip()
        line = re.sub(r"^(\|\s*)+", "", line).strip()
        if line and line not in ("|", "-->", "<!--"):
            out.append(line)
    return out


_NOISE = [
    re.compile(r"\[\d+\]\s.{0,800}?File:\s*/[^\n<]*?Line:\s*\d+", re.S),
    re.compile(r"TinyButStrong Error.{0,400}?'noerr'\.", re.S),
]


def _strip_noise(raw: str) -> str:
    """Remove inline PHP notices / Oracle errors / template-engine errors."""
    for rx in _NOISE:
        raw = rx.sub("", raw or "")
    return raw


def _amount(value) -> Optional[float]:
    """'3`693`462.14 GEL' / '54400 ლარი' → 3693462.14 (None if no number)."""
    s = str(value or "").replace("`", "").replace("'", "").replace("\xa0", " ")
    m = re.search(r"-?\d[\d ]*(?:[.,]\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0).replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def _iso(value: str) -> str:
    """'25.11.2026 16:05' → '2026-11-25 16:05'; '25.11.2026' → '2026-11-25'; else unchanged."""
    v = (value or "").strip()
    m = re.match(r"(\d{1,2})\.(\d{1,2})\.(\d{4})(?:\s+(\d{1,2}:\d{2}))?", v)
    if not m:
        return v
    out = f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    return out + (f" {m.group(4)}" if m.group(4) else "")


def _dmy(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def _period(date_from, date_to, end_exclusive: bool):
    """Inclusive caller period → (from 'dd.mm.yyyy', till 'dd.mm.yyyy', error)."""
    d_from, d_to = _parse_date(date_from), _parse_date(date_to)
    for raw, parsed, label in ((date_from, d_from, "date_from"), (date_to, d_to, "date_to")):
        if raw and not parsed:
            return "", "", f"{label} must be a date as YYYY-MM-DD, DD.MM.YYYY or DD/MM/YYYY, got {raw!r}"
    if d_from and d_to and d_from > d_to:
        return "", "", f"date_from {d_from} is after date_to {d_to}"
    till = d_to + timedelta(days=1) if (d_to and end_exclusive) else d_to
    return (_dmy(d_from) if d_from else ""), (_dmy(till) if till else ""), ""


def _num(value, label: str):
    """Optional non-negative number → (str for the form, error)."""
    if value in (None, ""):
        return "", ""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return "", f"{label} must be a number, got {value!r}"
    if v < 0:
        return "", f"{label} must be >= 0"
    return (str(int(v)) if v == int(v) else str(v)), ""


def _page_ok(page) -> str:
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        return f"page must be an integer >= 1, got {page!r}"
    return ""


def _name_code(text: str):
    """'შპს ნიუ ლაბი (416341202)' → ('შპს ნიუ ლაბი', '416341202')."""
    t = _clean(text)
    m = re.match(r"(.*?)\s*\((\d{5,13})\)\s*$", t)
    return (m.group(1).strip(), m.group(2)) if m else (t, "")


def _party(text: str, prefix: str) -> dict:
    """A party (procuring entity / supplier) with the code split by kind."""
    name, code = _name_code(text)
    out = {f"{prefix}": name}
    if len(code) == 11:
        out[f"{prefix}_personal_number"] = code
        out[f"{prefix}_kind"] = "natural_person_or_ie"
    elif code:
        out[f"{prefix}_id_code"] = code
        out[f"{prefix}_kind"] = "legal_entity" if len(code) == 9 else "other"
    return out


def _cpv(text: str) -> dict:
    """'33600000-ფარმაცევტული პროდუქტები' / '33600000 - …' → {'code', 'name'}."""
    t = _clean(text)
    m = re.match(r"(\d{8})\s*-?\s*(.*)", t)
    return {"code": m.group(1), "name": m.group(2).strip()} if m else {"code": "", "name": t}


def _pairs(fragment: str) -> list:
    """Two-cell table rows → [(label, value_text, value_html)]."""
    out = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", fragment or "", re.S | re.I):
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)
        if len(tds) == 2:
            label = _clean(tds[0]).rstrip(":").strip()
            if label:
                out.append((label, " ".join(_lines(tds[1])), tds[1]))
    return out


_CONTACT = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+|(?<!\d)(?:\+?995[\s-]?)?5\d{2}[\s-]?\d{2}[\s-]?\d{2}[\s-]?\d{2}(?!\d)")


def _scrub_contacts(text: str) -> str:
    """Lines with an e-mail address or a mobile number (a contact person) → placeholder."""
    return "\n".join("[contact details omitted]" if _CONTACT.search(line) else line
                     for line in (text or "").split("\n"))


def _date_only(text: str) -> str:
    """'16.06.2026 21:07 :: <official>' → '2026-06-16 21:07' (the official's name is dropped)."""
    t = _clean(text).split("::")[0].strip()
    m = re.search(r"\d{1,2}\.\d{1,2}\.\d{4}(?:\s+\d{1,2}:\d{2})?", t)
    return _iso(m.group(0)) if m else ""


_SECTION_LINE = re.compile(r"\s*\|\s*$")


def _sections(lines: list, headers: tuple) -> dict:
    """Group lines under known header lines → {header: [lines]}."""
    out, cur = {}, None
    hs = set(headers)
    for line in lines:
        if line in hs:
            cur = line
            out.setdefault(cur, [])
        elif cur:
            out[cur].append(line)
    return out


# ══════════════════════════════════════════════════════════════
#  procurement.gov.ge — the Agency's own site
# ══════════════════════════════════════════════════════════════

class ProcurementAgencySiteAPI(_StrictBase):
    """procurement.gov.ge: news, market-research notices, every document page (/ka/page/*).

    Lists: ``GET /ka/News/List?page=N&category=C[&q=text]`` (5 per page, newest first;
    ``q`` >= 3 characters is a SERVER-side text search over titles AND bodies). Categories:
    1 news, 2 market research notices (mostly donor-funded EOI / RFQ), 3 white list,
    4 black list, 5 warned suppliers (the three supplier lists are wrapped by
    registries_api.ProcurementListsAPI). A page past the end re-serves the last page.
    Entries: ``/ka/n/<Category>/<slug>`` (``<div class="NewsBody">``).
    Document pages: ``/ka/page/<slug>`` — content in ``<div id="main-content">``; links to
    ``/Files/ShowFiles?id=<GUID>`` are the documents (PDF / DOCX; readable by pdf_text).
    """

    BASE = "https://procurement.gov.ge"
    BODY = "სახელმწიფო შესყიდვების სააგენტო"
    KIND = "administrative_body"
    BINDING = "information published by the State Procurement Agency (not itself a decision)"
    CATEGORIES = {"news": 1, "market_research": 2}
    MAX_TEXT = 8000
    MAX_ITEMS = 200

    # key → (slug, label). Any other /ka/page/<slug> is accepted too.
    SECTIONS = {
        "about": ("AboutAgency", "სააგენტოს შესახებ"),
        "regulations": ("regulations", "დებულება"),
        "legal_acts": ("legalacts62ea792f-daaf-4102-ade8-f35b9885aa54", "სამართლებრივი აქტები"),
        "methodological_guidance": ("metod-mititebebi-da-recomendaciebi", "მეთოდური მითითებები და რეკომენდაციები"),
        "guidance_two_stage_tender": ("metoduri-mititebebi-oretapiani", "მეთოდური მითითებები — ორეტაპიანი ტენდერი"),
        "guidance_contest": ("metod-mitit-konk-mod-shesaxeb", "მეთოდური მითითებები — კონკურსის მოდული"),
        "manuals": ("Manuals", "სახელმძღვანელოები"),
        "e_library": ("ELibrary", "E-ბიბლიოთეკა"),
        "analytical_reports": ("AnalyticalStudiesReports", "ანალიტიკური კვლევები და ანგარიშები"),
        "public_information": ("PublicInformation", "საჯარო ინფორმაცია"),
        "strategy_action_plan": ("StrategyActionPlan", "სტრატეგია და სამოქმედო გეგმა"),
        "action_plans": ("action-plans", "სამოქმედო გეგმები"),
        "action_plan_reports": ("Action-Plan-Reports", "საერთაშორისო ანგარიშები"),
        "international_cooperation": ("International-Cooperation", "საერთაშორისო თანამშრომლობა"),
        "international_legislation": ("International-Legislation", "საერთაშორისო კანონმდებლობა"),
        "international_agreements": ("international-agreements", "საერთაშორისო შეთანხმებები"),
        "eu_directives": ("eu-directives-on-public-procurement", "ევროკავშირის დირექტივები"),
        "international_publications": ("INT-PUBLIC", "საერთაშორისო პუბლიკაციები"),
        "international_partners": ("InternPartners", "საერთაშორისო პარტნიორები"),
        "international_events": ("international-events", "საერთაშორისო ღონისძიებები"),
        "memorandums": ("Memorandums", "მემორანდუმები"),
        "civil_society": ("Civil-Society-Cooperation", "თანამშრომლობა სამოქალაქო საზოგადოებასთან"),
        "civil_society_partners": ("Partners", "პარტნიორები სამოქალაქო საზოგადოებიდან"),
        "media_releases": ("media-relises", "მედია-რელიზები"),
        "e_newsletter": ("ENewsletter", "E-Newsletter"),
        "useful_resources": ("UsefulResources", "სასარგებლო ელექტრონული რესურსები"),
        "consolidated_tenders": ("Konsolidirebuli", "კონსოლიდირებული ტენდერები"),
        "dispute_council": ("Davebi", "დავების საბჭო"),
        "donor_procurement": ("Shesyidvebi", "შესყიდვები დონორების სახსრებით"),
        "training_center": ("TrainingCenter", "სასწავლო ცენტრი"),
        "training_center_about": ("about-the-training-center", "ცენტრის შესახებ"),
        "video": ("video", "ვიდეო"),
    }

    def __init__(self, rate_limit: float = 1.0):
        super().__init__(rate_limit)

    # ── lists ───────────────────────────────────────────────────
    @staticmethod
    def _pager(html: str):
        pager = re.search(r'<ul class="pagination">(.*?)</ul>', html, re.S)
        if not pager:
            return None, None
        nums = [int(n) for n in re.findall(r"[?&]page=(\d+)", pager.group(1))]
        cur = re.search(r'page-item active"><a class="page-link">(\d+)<', pager.group(1))
        active = int(cur.group(1)) if cur else None
        if active:
            nums.append(active)
        return (max(nums) if nums else None), active

    def _news_list(self, kind: str, page: int, query: str) -> dict:
        bad = _page_ok(page)
        if bad:
            return _err(bad)
        q = (query or "").strip()
        if q and len(q) < 3:
            return _err("query must be at least 3 characters (the site ignores shorter text)")
        cat = self.CATEGORIES[kind]
        params = {"page": page, "category": cat}
        if q:
            params["q"] = q
        url = f"{self.BASE}/ka/News/List?" + urllib.parse.urlencode(params)
        raw = self._fetch(url)
        if raw.startswith("ERROR"):
            return _fetch_err(raw, "procurement.gov.ge list")
        items = []
        for href, title, dt in re.findall(r'<a href="(/ka/n/[^"]+)">(.*?)</a>\s*<span class="DateBox">\s*([^<]*?)\s*</span>',
                                          raw, re.S):
            items.append({"title": _clean(title), "date": _iso(dt.strip()), "url": self.BASE + href})
        total_pages, active = self._pager(raw)
        if total_pages is None:
            total_pages = 1 if items else 0
        if active and active != page:
            return _err(f"page {page} is beyond the last page ({total_pages})", "bad_input",
                        total_pages=total_pages)
        if not items and not q:
            return _err("procurement.gov.ge list page had no entries (layout change?)", "layout_changed")
        return {"source": self.BODY, "category": kind, "query": q or None, "page": page,
                "page_size": 5, "total_pages": total_pages, "items": items,
                "has_more": page < (total_pages or 0),
                "note": ("server-side text search over titles and bodies" if q else None),
                "source_url": f"{self.BASE}/ka/n/{'News' if cat == 1 else 'MarketResearch'}"}

    def news(self, page: int = 1, query: str = "") -> dict:
        """Agency news, newest first (5 per page). query >= 3 chars = server-side text search."""
        return self._news_list("news", page, query)

    def market_research_notices(self, page: int = 1, query: str = "") -> dict:
        """Market-research / expression-of-interest notices published on procurement.gov.ge
        (category 2, mostly donor-funded projects), newest first. query >= 3 chars."""
        return self._news_list("market_research", page, query)

    def entry(self, url: str, offset: int = 0, max_chars: int = MAX_TEXT) -> dict:
        """Text + attachments of one /ka/n/... entry (news, market research, list entries)."""
        u = str(url or "").strip().replace("http://", "https://").replace("://www.", "://")
        if not re.match(re.escape(self.BASE) + r"/ka/n/[^\s]+$", u):
            return _err("url must be a procurement.gov.ge entry (https://procurement.gov.ge/ka/n/...)")
        raw = self._fetch(u)
        if raw.startswith("ERROR"):
            return _fetch_err(raw, "procurement.gov.ge entry")
        title = re.search(r'CMSBreadCrumbsCurrentItem">(.*?)</span>', raw, re.S)
        dt = re.search(r'<div class="Date">([^<]*)</div>', raw)
        body = re.search(r'<div class="NewsBody">(.*?)<div class="(?:Clearer|Footer|LeftSide)', raw, re.S)
        if not body:
            return _err("entry text not found (layout change?) — open the url", "layout_changed", url=u)
        text = "\n".join(_lines(body.group(1)))
        offset = max(0, int(offset or 0))
        max_chars = max(500, min(int(max_chars or self.MAX_TEXT), 20000))
        files = []
        for href, name in re.findall(r'<a[^>]+href="([^"#]+)"[^>]*>(.*?)</a>', body.group(1), re.S):
            full = urllib.parse.urljoin(u, _html_lib.unescape(href))
            if re.search(r"showfiles|getattachment|\.(pdf|docx?|xlsx?|zip)\b", full, re.I):
                files.append({"name": _clean(name) or full.rsplit("/", 1)[-1], "url": full})
        part = text[offset:offset + max_chars]
        return {"source": self.BODY, "url": u, "title": _clean(title.group(1)) if title else "",
                "date": _iso(dt.group(1).strip()) if dt else "", "text": part, "offset": offset,
                "next_offset": offset + len(part) if offset + len(part) < len(text) else None,
                "total_chars": len(text), "files": files, "authority_level": AUTHORITY_ADMIN_BODY,
                "kind": self.KIND}

    # ── document pages ──────────────────────────────────────────
    def guidance_sections(self) -> dict:
        """Catalogue of the Agency's document pages: key → slug, label, url."""
        return {"sections": [{"key": k, "slug": s, "label": lbl, "url": f"{self.BASE}/ka/page/{s}"}
                             for k, (s, lbl) in self.SECTIONS.items()],
                "note": ("Pass a key, a slug or a procurement.gov.ge/ka/page/... URL to "
                         "procurement_guidance. Items of kind 'page' name a sub-section (its 'section' "
                         "value can be passed again)."),
                "source_url": self.BASE}

    def _slug(self, section: str):
        s = str(section or "").strip()
        if not s:
            return "", "give a section key, a slug or a URL (see guidance_sections())"
        if s in self.SECTIONS:
            return self.SECTIONS[s][0], ""
        m = re.match(r"(?:https?://(?:www\.)?procurement\.gov\.ge)?/?(?:ka/page/)?([A-Za-z0-9_\-().]+)/?$", s,
                     re.I)
        if not m:
            return "", f"unknown section {section!r} (see guidance_sections())"
        return m.group(1), ""

    def guidance(self, section: str, offset: int = 0, limit: int = 100) -> dict:
        """One document page: its documents / links (title, url, kind) and its prose text."""
        slug, bad = self._slug(section)
        if bad:
            return _err(bad)
        try:
            offset, limit = max(0, int(offset or 0)), int(limit or 100)
        except (TypeError, ValueError):
            return _err("offset and limit must be integers")
        limit = max(1, min(limit, self.MAX_ITEMS))
        url = f"{self.BASE}/ka/page/{slug}"
        raw = self._fetch(url)
        if raw.startswith("ERROR"):
            return _fetch_err(raw, f"procurement.gov.ge page {slug}")
        i = raw.find('id="main-content"')
        if i < 0:
            return _err("page content not found (layout change or not a document page)", "layout_changed", url=url)
        j = raw.find('<div class="clear"></div>', i)
        content = raw[raw.find(">", i) + 1:j if j > 0 else len(raw)]
        title = re.search(r'CMSBreadCrumbsCurrentItem">(.*?)</span>', raw, re.S)
        items, seen = [], set()
        for m_link in re.finditer(r'<a[^>]+href="([^"#]+)"[^>]*>(.*?)</a>', content, re.S):
            href, inner = m_link.group(1), m_link.group(2)
            href = _html_lib.unescape(href).strip()
            if href.lower().startswith(("javascript:", "mailto:")):
                continue
            full = urllib.parse.urljoin(url, href)
            if full in seen:
                continue
            name = _clean(inner)
            if not name:
                alt = re.search(r'(?:alt|title)="([^"]+)"', inner)
                name = _clean(alt.group(1)) if alt else ""
            if not name:
                continue
            seen.add(full)
            low = full.lower()
            if re.search(r"procurement\.gov\.ge/(files/show|getattachment)|\.(pdf|docx?|xlsx?|zip|pptx?)(\?|$)", low):
                kind, extra = "file", {}
            elif re.search(r"procurement\.gov\.ge/ka/page/", low):
                kind, extra = "page", {"section": full.split("/ka/page/", 1)[1].split("?")[0].strip("/")}
            elif re.search(r"procurement\.gov\.ge/ka/n/", low):
                kind, extra = "entry", {}
            else:
                kind, extra = "external", {}
            after = re.match(r"[\s|]*(\d{2}\.\d{2}\.\d{4})", _clean(content[m_link.end():m_link.end() + 2500]))
            if after:
                extra["date"] = _iso(after.group(1))
            items.append({"title": name, "url": full, "kind": kind, **extra})
        text = "\n".join(_lines(content))
        part = items[offset:offset + limit]
        return {"source": self.BODY, "section": slug, "url": url,
                "title": _clean(title.group(1)) if title else "", "total": len(items),
                "offset": offset, "items": part,
                "has_more": offset + len(part) < len(items),
                "text": text[:self.MAX_TEXT], "text_truncated": len(text) > self.MAX_TEXT,
                "authority_level": AUTHORITY_ADMIN_BODY, "kind": self.KIND,
                "note": "documents open via their url; PDF text through pdf_get_text"}


# ══════════════════════════════════════════════════════════════
#  drc.gov.ge — Dispute Resolution Council site (library + news)
# ══════════════════════════════════════════════════════════════

class DrcSiteAPI(_StrictBase):
    """drc.gov.ge — the Dispute Resolution Council's own site. Complaints and decisions are
    NOT here (they live in agencies_api.ProcurementDisputeAPI, tenders.procurement.gov.ge/
    dispute); the site adds the e-library (5 categories, PDFs under /iBase/file/) and news
    (/posts?page=N, /post/<slug>)."""

    BASE = "https://drc.gov.ge"
    BODY = "სახელმწიფო შესყიდვებთან დაკავშირებული დავების განხილვის საბჭო"
    KIND = "administrative_body"
    BINDING = "information published by the Dispute Resolution Council"
    LIBRARY = {
        "legal_acts": "სამართლებრივი-აქტები",
        "manuals": "სახელმძღვანელოები",
        "council_activity": "საბჭოს-საქმიანობის-შესახებ",
        "generalized_practice": "გადაწყვეტილებების-განზოგადებული-პრაქტიკა",
        "faq": "ხშირად-დასმული-კითხვები",
    }

    def __init__(self, rate_limit: float = 1.0):
        super().__init__(rate_limit)

    def library(self, category: str = "") -> dict:
        """E-library. No category → the category list; a category key (legal_acts, manuals,
        council_activity, generalized_practice, faq) or its Georgian name → its documents."""
        c = str(category or "").strip()
        if not c:
            return {"source": self.BODY, "categories": [
                {"key": k, "name": v.replace("-", " "), "url": f"{self.BASE}/e-library/{v}"}
                for k, v in self.LIBRARY.items()], "source_url": f"{self.BASE}/e-library"}
        slug = self.LIBRARY.get(c) or next((v for v in self.LIBRARY.values()
                                            if v == c.replace(" ", "-")), "")
        if not slug:
            return _err(f"category must be one of {list(self.LIBRARY)}, got {category!r}")
        url = f"{self.BASE}/e-library/{urllib.parse.quote(slug)}"
        raw = self._fetch(url)
        if raw.startswith("ERROR"):
            return _fetch_err(raw, "drc.gov.ge library")
        main = raw[raw.find("<main"):] if "<main" in raw else raw
        main = main.split("<footer", 1)[0]
        items = []
        for href, inner in re.findall(r'<a href="(https?://drc\.gov\.ge/iBase/file/[^"]+)"[^>]*>(.*?)</a>', main, re.S):
            h = re.search(r"<h3>(.*?)</h3>", inner, re.S)
            items.append({"title": _clean(h.group(1) if h else inner) or href.rsplit("/", 1)[-1],
                          "url": href, "kind": "file"})
        text = "\n".join(l for l in _lines(main) if l not in ("დოკუმენტები",))
        return {"source": self.BODY, "category": c, "url": f"{self.BASE}/e-library/{slug}",
                "total": len(items), "items": items,
                "text": text[:6000] if not items else "",
                "note": None if items else "this category has no documents on the site right now",
                "authority_level": AUTHORITY_ADMIN_BODY, "kind": self.KIND}

    def posts(self, page: int = 1) -> dict:
        """Council news, newest first, 10 per page (``/posts/page/N`` — the URL the site's own
        changePage POST answers with). NB 2026-12-03: page 2 re-served page 1's ten posts; the
        wrapper reports that as the end of the list instead of returning duplicates."""
        bad = _page_ok(page)
        if bad:
            return _err(bad)
        url = f"{self.BASE}/posts" + (f"/page/{page}" if page > 1 else "")
        raw = self._fetch(url)
        if raw.startswith("ERROR"):
            return _fetch_err(raw, "drc.gov.ge news")
        items = []
        for block in re.findall(r'<div class="cnt-box cnt-box-blog-side[^"]*" data-href="([^"]+)">(.*?)</p>', raw, re.S):
            href, inner = block
            spans = re.findall(r"<span>([^<]*)</span>", inner)
            title = re.search(r"<h2>(.*?)</h2>", inner, re.S)
            summary = re.search(r"<p>(.*)$", inner, re.S)
            items.append({"title": _clean(title.group(1)) if title else "",
                          "date": _drc_date(" ".join(spans)), "url": href,
                          "summary": _clean(summary.group(1)) if summary else ""})
        pages = [int(p) for p in re.findall(r"changePage\('(\d+)'\)", raw)]
        total_pages = max(pages) if pages else (1 if items else 0)
        active = re.search(r'<li class="page\s+active\s*">\s*<a[^>]*changePage\(\'(\d+)\'\)', raw)
        if page > 1 and (not active or int(active.group(1)) != page):
            return _err(f"page {page}: the site re-served its first page — there are no further posts "
                        f"to show", "bad_input", total_pages=1)
        if not items:
            return _err("drc.gov.ge news page had no entries (layout change or past the end?)", "layout_changed")
        return {"source": self.BODY, "page": page, "total_pages": total_pages, "items": items,
                "has_more": page < total_pages, "source_url": f"{self.BASE}/posts"}

    def post(self, url: str) -> dict:
        """One news post: title, date, text, attachments."""
        u = str(url or "").strip()
        if not u.startswith(("http://", "https://")):
            u = f"{self.BASE}/post/{u.strip('/')}"
        if not re.match(r"https?://drc\.gov\.ge/post/.+", u):
            return _err("url must be a drc.gov.ge/post/... address (or the post slug)")
        path = u.split("drc.gov.ge", 1)[1]
        fetch_url = self.BASE + urllib.parse.quote(urllib.parse.unquote(path), safe="/()-_.~")
        raw = self._fetch(fetch_url)
        if raw.startswith("ERROR"):
            return _fetch_err(raw, "drc.gov.ge post")
        title = re.search(r"<h1[^>]*>(.*?)</h1>", raw, re.S)
        i = raw.find('<div class="col-lg-8">')
        j = raw.find('<div class="col-lg-4 widget', i)
        if i < 0:
            return _err("post body not found (layout change?)", "layout_changed", url=u)
        body = raw[i:j if j > 0 else len(raw)]
        dt = re.search(r'icon-calendar"></i><a[^>]*>([^<]*)</a>', body)
        files = [{"name": _clean(n) or h.rsplit("/", 1)[-1], "url": h}
                 for h, n in re.findall(r'<a[^>]+href="(https?://drc\.gov\.ge/iBase/file/[^"]+)"[^>]*>(.*?)</a>', body, re.S)]
        text = "\n".join(l for l in _lines(body) if not dt or l != _clean(dt.group(1)))
        return {"source": self.BODY, "url": u, "title": _clean(title.group(1)) if title else "",
                "date": _drc_date(dt.group(1)) if dt else "", "text": text[:8000], "files": files,
                "authority_level": AUTHORITY_ADMIN_BODY, "kind": self.KIND}


_KA_MONTHS = {"იანვარი": 1, "თებერვალი": 2, "მარტი": 3, "აპრილი": 4, "მაისი": 5, "ივნისი": 6,
              "ივლისი": 7, "აგვისტო": 8, "სექტემბერი": 9, "ოქტომბერი": 10, "ნოემბერი": 11, "დეკემბერი": 12}


def _drc_date(text: str) -> str:
    """'04 სექტემბერი 2023' → '2023-09-04'."""
    parts = _clean(text).split()
    day = next((int(p) for p in parts if p.isdigit() and len(p) <= 2), None)
    year = next((int(p) for p in parts if p.isdigit() and len(p) == 4), None)
    month = next((_KA_MONTHS[p] for p in parts if p in _KA_MONTHS), None)
    return f"{year}-{month:02d}-{day:02d}" if day and month and year else _clean(text)


# ══════════════════════════════════════════════════════════════
#  cpp.procurement.gov.ge — construction price portal
# ══════════════════════════════════════════════════════════════

class ConstructionPricesAPI(_StrictBase):
    """cpp.procurement.gov.ge — the Agency's construction price portal (reference market
    prices of machinery, labour, materials, transport … used for cost estimates in public
    construction procurement). Catalogue on '/' (tables grouped by year), JSON row search
    ``/reference-tables/search?q=&per_page=&page=``, tables ``/tables/<uuid>?page=&q=``.
    The table export (file download) is not wrapped."""

    BASE = "https://cpp.procurement.gov.ge"
    BODY = "სახელმწიფო შესყიდვების სააგენტო — სამშენებლო ფასების პორტალი"
    KIND = "administrative_body"
    BINDING = "recommended reference prices (not binding)"
    MAX_PER_PAGE = 50
    _UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

    def __init__(self, rate_limit: float = 1.0):
        super().__init__(rate_limit)

    def catalogue(self) -> dict:
        """All published price tables, grouped by year: id, title, year, status, records, description."""
        raw = self._fetch(self.BASE + "/")
        if raw.startswith("ERROR"):
            return _fetch_err(raw, "cpp.procurement.gov.ge")
        tables = []
        for year, sect in re.findall(r'year-group__label">\s*(\d{4})\s*</span>(.*?)(?=year-group__label|$)', raw, re.S):
            for href, card in re.findall(r'<a href="(https://cpp\.procurement\.gov\.ge/tables/[^"]+)" class="card table-card[^"]*">(.*?)</a>',
                                         sect, re.S):
                badges = [_clean(b) for b in re.findall(r'<span class="badge[^"]*">(.*?)</span>', card, re.S)]
                recs = next((b for b in badges if "ჩანაწერი" in b), "")
                title = re.search(r"<h5[^>]*>(.*?)</h5>", card, re.S)
                desc = re.search(r'<p class="text-muted[^"]*">(.*?)</p>', card, re.S)
                tables.append({"table_id": href.rsplit("/", 1)[-1], "url": href, "year": int(year),
                               "title": _clean(title.group(1)) if title else "",
                               "status": next((b for b in badges if "ჩანაწერი" not in b), ""),
                               "records": int(re.sub(r"\D", "", recs) or 0) if recs else None,
                               "description": _clean(desc.group(1)) if desc else ""})
        if not tables:
            return _err("no tables found on the catalogue page (layout change?)", "layout_changed")
        return {"source": self.BODY, "total": len(tables), "tables": tables, "source_url": self.BASE,
                "binding": self.BINDING}

    def search(self, query: str, page: int = 1, per_page: int = 20) -> dict:
        """Search every table's rows (JSON): table, row values (label → value)."""
        q = (query or "").strip()
        if len(q) < 2:
            return _err("query must be at least 2 characters")
        bad = _page_ok(page)
        if bad:
            return _err(bad)
        try:
            per_page = max(1, min(int(per_page or 20), self.MAX_PER_PAGE))
        except (TypeError, ValueError):
            return _err("per_page must be an integer")
        url = f"{self.BASE}/reference-tables/search?" + urllib.parse.urlencode(
            {"q": q, "per_page": per_page, "page": page})
        raw = self._fetch(url, headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"})
        if raw.startswith("ERROR"):
            return _fetch_err(raw, "cpp search")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return _err("cpp search did not answer JSON (layout change?)", "layout_changed")
        items = []
        for row in data.get("data") or []:
            items.append({"table_id": row.get("table_id"), "table_title": row.get("table_title"),
                          "table_url": row.get("table_url"), "row_id": row.get("id"),
                          "values": {v.get("label"): v.get("value") for v in row.get("values") or []}})
        return {"source": self.BODY, "query": q, "page": data.get("current_page", page),
                "per_page": per_page, "items": items, "has_more": bool(data.get("next_page_url")),
                "total": None, "note": "the site does not report a total; use has_more",
                "binding": self.BINDING, "source_url": self.BASE}

    def table(self, table_id: str, page: int = 1, query: str = "") -> dict:
        """One price table page: title, year, columns, rows (the site's own page size)."""
        m = self._UUID.search(str(table_id or ""))
        if not m:
            return _err("table_id must be the table's UUID (from catalogue or search)")
        bad = _page_ok(page)
        if bad:
            return _err(bad)
        params = {"page": page}
        if (query or "").strip():
            params["q"] = query.strip()
        url = f"{self.BASE}/tables/{m.group(0)}?" + urllib.parse.urlencode(params)
        raw = self._fetch(url)
        if raw.startswith("ERROR"):
            return _fetch_err(raw, "cpp table")
        title = re.search(r"<h2[^>]*>(.*?)</h2>", raw, re.S)
        badges = [_clean(b) for b in re.findall(r'<span class="badge[^"]*">(.*?)</span>', raw, re.S)]
        tab = re.search(r"<table[^>]*>(.*?)</table>", raw, re.S)
        if not tab:
            return _err("table not found (unknown id or layout change)", "not_found", url=url)
        cols = [_clean(c) for c in re.findall(r"<th[^>]*>(.*?)</th>", tab.group(1), re.S)]
        rows = []
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tab.group(1).split("<tbody", 1)[-1], re.S):
            cells = [_clean(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            if cells:
                rows.append(dict(zip(cols, cells)) if len(cells) == len(cols) else {"cells": cells})
        pages = [int(p) for p in re.findall(r"[?&]page=(\d+)", raw)]
        total_pages = max(pages + [page]) if pages else 1
        desc = re.search(r'<p class="[^"]*(?:text-muted|description)[^"]*">(.*?)</p>', raw, re.S)
        return {"source": self.BODY, "table_id": m.group(0), "url": f"{self.BASE}/tables/{m.group(0)}",
                "title": _clean(title.group(1)) if title else "", "badges": badges,
                "description": _clean(desc.group(1))[:3000] if desc else "",
                "columns": cols, "rows": rows, "page": page, "total_pages": total_pages,
                "has_more": page < total_pages, "query": params.get("q"), "binding": self.BINDING}


# ══════════════════════════════════════════════════════════════
#  tenders.procurement.gov.ge/public — the e-procurement guest view
# ══════════════════════════════════════════════════════════════

class _SpaSession(_StrictBase):
    """PHP-session plumbing of the e-procurement guest view (see the module docstring).

    Pacing and the cache are CLASS level (shared by every instance in the process); the
    filter POST + page GET pair runs under an instance lock (the session holds the filter).
    """

    BASE = "https://tenders.procurement.gov.ge/public"
    BODY = "სახელმწიფო შესყიდვების ერთიანი ელექტრონული სისტემა"
    KIND = "public_register"
    BINDING = "reference copy of the e-procurement record"
    MIN_INTERVAL = 1.5
    TTL = 3600
    CACHE_MAX = 256
    SESSION_TTL = 15 * 60

    _cls_lock = threading.Lock()
    _cls_last = [0.0]
    _cache: dict = {}

    def __init__(self, rate_limit: float = MIN_INTERVAL):
        super().__init__(rate_limit)
        self._lock = threading.RLock()
        self._session_at = 0.0
        self._home = ""

    def _wait_rate_limit(self):
        with _SpaSession._cls_lock:
            wait = self.rate_limit - (time.time() - _SpaSession._cls_last[0])
            if wait > 0:
                time.sleep(wait)
            _SpaSession._cls_last[0] = time.time()

    # ── cache ───────────────────────────────────────────────────
    def _cached(self, key, fn):
        hit = _SpaSession._cache.get(key)
        if hit and time.time() - hit[0] < self.TTL:
            return copy.deepcopy(hit[1])
        out = fn()
        if isinstance(out, dict) and "error" not in out:
            if len(_SpaSession._cache) >= self.CACHE_MAX:
                oldest = min(_SpaSession._cache, key=lambda k: _SpaSession._cache[k][0])
                _SpaSession._cache.pop(oldest, None)
            _SpaSession._cache[key] = (time.time(), copy.deepcopy(out))
        return out

    # ── transport ───────────────────────────────────────────────
    def _session(self) -> Optional[dict]:
        if self._session_at and time.time() - self._session_at < self.SESSION_TTL and self._home:
            return None
        raw = self._fetch(f"{self.BASE}/?lang=ge")
        if raw.startswith("ERROR"):
            return _fetch_err(raw, "e-procurement session")
        blocked = self._blocked(raw)
        if blocked:
            return blocked
        self._home = raw
        self._session_at = time.time()
        return None

    @staticmethod
    def _blocked(raw: str) -> Optional[dict]:
        low = raw[:20000].lower()
        # NB: SMP pages carry a captcha for POSTING a comment (library/captcha.php, #recaptcha refresh
        # button) — that is not a block. A block = a reCAPTCHA / hCaptcha widget, or a short page that
        # is nothing but a captcha form.
        if ("g-recaptcha" in low or "recaptcha/api" in low or "h-captcha" in low
                or ("captcha" in low and len(raw) < 3000 and "<table" not in low)):
            return _err("the e-procurement system asked for a CAPTCHA — not worked around; open "
                        "https://tenders.procurement.gov.ge/public/ in a browser", "captcha_required")
        if 'type="password"' in low:
            return _err("the e-procurement system answered a login form — guest access only", "login_required")
        return None

    def _call(self, path: str, params: Optional[dict] = None, data: Optional[dict] = None, what: str = ""):
        """→ (html, None) | (None, error dict). Path relative to /public/."""
        err = self._session()
        if err:
            return None, err
        url = f"{self.BASE}/{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        raw = self._fetch(url, data=data, headers={"X-Requested-With": "XMLHttpRequest",
                                                   "Referer": f"{self.BASE}/?lang=ge"})
        if raw.startswith("ERROR"):
            return None, _fetch_err(raw, what or path)
        blocked = self._blocked(raw)
        if blocked:
            return None, blocked
        return _strip_noise(raw), None

    _PAGER = re.compile(r"(\d+)(?:&nbsp;|\s)*ჩანაწერი(?:&nbsp;|\s)*\(გვერდი:\s*(\d+)\s*/\s*(\d+)\)")

    def _search(self, path: str, form: dict, list_action: str, page_param: str, page: int, what: str):
        """Filter POST (+ page GET) → (html, total, total_pages, None) | (None, .., .., error)."""
        with self._lock:
            raw, err = self._call(path, data=form, what=what)
            if err:
                return None, None, None, err
            m = self._PAGER.search(raw)
            if not m:
                if "[var.prec_count]" in raw:     # the site's own template failure (seen with plan dates)
                    return None, None, None, _err(f"{what}: the site could not run this filter (its own "
                                                  "count failed) — try without it", "site_error")
                return None, None, None, _err(f"{what}: no pager in the answer (layout change?)", "layout_changed")
            total, pages = int(m.group(1)), int(m.group(3))
            if page > 1:
                if page > pages:
                    return "", total, pages, None
                raw, err = self._call(path, params={"action": list_action, page_param: page}, what=what)
                if err:
                    return None, None, None, err
                m2 = self._PAGER.search(raw)
                if not m2 or int(m2.group(2)) != page:
                    return None, None, None, _err(f"{what}: the session lost the filter while paging — retry",
                                                  "session_lost")
            return raw, total, pages, None

    def _result(self, items, total, pages, page, page_size, name_search=False, **extra) -> dict:
        out = {"source": self.BODY, "total": total, "total_pages": pages, "page": page,
               "page_size": page_size, "items": items, "has_more": page < (pages or 0),
               "complete": True, "truncated": False}
        if page > (pages or 0) and total:
            out["note"] = f"page {page} is past the last page ({pages})"
        out.update(extra)
        if name_search:
            out["identity_warning"] = NAME_MATCH_WARNING
        out["source_url"] = f"{self.BASE}/?lang=ge"
        out["warning"] = WARNING
        return out

    def _item(self, **kw) -> dict:
        item = {"body": self.BODY, "authority_level": AUTHORITY_ADMIN_BODY, "kind": self.KIND,
                "binding": self.BINDING}
        item.update(kw)
        return item

    # ── organisations ───────────────────────────────────────────
    def _orgs(self, query: str, orgtype: int):
        raw, err = self._call("library/list_org.php", params={"q": query, "orgtype": orgtype, "limit": 50},
                              what="organisation lookup")
        if err:
            return None, err
        out = []
        for line in raw.strip().splitlines():
            parts = line.split("|")
            if len(parts) >= 2 and parts[0].strip().isdigit():
                out.append({"org_id": int(parts[0]), "name": parts[1].strip(),
                            "code": parts[2].strip() if len(parts) > 2 else ""})
        if raw.strip() and not out:
            return None, _err("organisation lookup answered an unexpected format (layout change?)", "layout_changed")
        return out, None

    @staticmethod
    def _norm_name(s: str) -> str:
        return re.sub(r"[\s\"'„“”«»,.]+", " ", s or "").strip().lower()

    def _pick(self, value: str, role: str) -> dict:
        """'id:N' | 9/11-digit code | exact name → {'org'} | {'candidates'} | {'none'} | {'error'}."""
        v = str(value or "").strip()
        m = re.fullmatch(r"(?i)id:\s*(\d+)", v)
        if m:
            return {"org": {"org_id": int(m.group(1)), "name": None, "code": None}}
        if len(v) < 3:
            return {"error": _err(f"{role} must have at least 3 characters (or 'id:<org_id>')")}
        orgs, err = self._orgs(v, 1 if role == "supplier" else 3)
        if err:
            return {"error": err}
        if not orgs:
            return {"none": True}
        if re.fullmatch(r"\d{9}|\d{11}", v):
            exact = [o for o in orgs if o["code"] == v]
        else:
            exact = [o for o in orgs if self._norm_name(o["name"]) == self._norm_name(v)]
        if len(exact) == 1:
            return {"org": exact[0]}
        if len(orgs) == 1:
            return {"org": orgs[0]}
        return {"candidates": exact or orgs}

    def _resolve(self, value: str, role: str):
        """→ (org dict, None) | (None, error dict)."""
        p = self._pick(value, role)
        if "error" in p:
            return None, p["error"]
        if "none" in p:
            return None, _err(f"no {role.replace('_', ' ')} named {value!r} in the e-procurement system",
                              "not_found")
        if "candidates" in p:
            return None, _err(f"{value!r} matches several organisations — nothing was searched. Repeat with "
                              f"'id:<org_id>' (or the exact name / identification code) of the one you mean.",
                              "ambiguous", ambiguous=True, candidates=p["candidates"])
        return p["org"], None

    def _cpv_division(self, code: str, select: str = "app_basecode"):
        """'33600000' → the internal option id of the CPV division select."""
        c = re.sub(r"\D", "", str(code or ""))
        if not c:
            return "0", ""
        err = self._session()
        if err:
            return "", err["error"]
        m = re.search(r'name="%s"[^>]*>(.*?)</select>' % select, self._home, re.S)
        opts = re.findall(r'<option[^>]*value="(\d+)"[^>]*>\s*(\d{8})', m.group(1)) if m else []
        for oid, oc in opts:
            if oc == c:
                return oid, ""
        return "", f"cpv_division {code!r} is not one of the {len(opts)} divisions (see procurement_classifiers)"


class EProcurementAPI(_SpaSession):
    """tenders.procurement.gov.ge guest view — every anonymous search and card (T1–T16)."""

    TENDER_TYPES = {
        "NAT": 9, "SPA": 2, "CON": 4, "CNT": 6, "MEP": 11, "DAP": 15, "TEP": 16, "GEO": 3, "DEP": 5,
        "GRA": 7, "PPP": 22, "B2B": 20, "NAT_SIMPLIFIED": 8, "SPA_SIMPLIFIED": 1, "MEP_SIMPLIFIED": 10,
        "DAP_SIMPLIFIED": 14,
    }
    TENDER_STATUSES = {10: "გამოცხადებულია", 20: "წინადადებების მიღება დაწყებულია",
                       30: "წინადადებების მიღება დასრულებულია", 40: "შერჩევა/შეფასება",
                       50: "გამარჯვებული გამოვლენილია", 70: "გამარჯვებული მიმწოდებლის მიერ გადახდილია თანხა",
                       100: "დასრულებულია უარყოფითი შედეგით", 110: "არ შედგა", 120: "შეწყვეტილია",
                       130: "მიმდინარეობს ხელშეკრულების მომზადება", 140: "ხელშეკრულება დადებულია"}
    CONTRACT_STATUSES = {10: "მიმდინარე ხელშეკრულება", 20: "შესრულებული ხელშეკრულება",
                         30: "შეუსრულებელი ხელშეკრულება", 40: "მიმდინარე ხელშეკრულება - საგარანტიო პერიოდი"}
    SUPPLIER_RESULTS = {"won": 200, "disqualified": 100}
    DATE_TYPES = {"registration": 1, "bidding": 2, "status": 3}
    CMR_TYPES = {11: "გამარტივებული შესყიდვა", 12: "კონკურსი", 13: "კონსოლიდირებული ტენდერი"}
    CURRENCIES = {"GEL": 2, "USD": 1, "EUR": 3}
    SMP_STATUSES = {20: "დასაზუსტებელი", 30: "დაზუსტებულია", 40: "განიხილება", 50: "თანხმობა",
                    100: "უარყოფა", 110: "განუხილველი", 120: "გახმობილია", 125: "გაუქმებულია",
                    130: "გამოქვეყნებულია", 160: "არ მიემართება შესათანხმლებლად",
                    170: "გამოქვეყნების პროცესი შეწყვეტილია", 180: "გამოქვეყნების შეწყვეტილია"}
    SMP_BASES = {600: "ცვლილება გამარტივებული შესყიდვის შესახებ გადაწყვეტილებაში",
                 100: "ექსკლუზიური უფლებამოსილება", 200: "გადაუდებელი აუცილებლობა",
                 300: "შეთანხმება გადაუდებელი აუცილებლობით შესყიდვის შემდგომ",
                 400: "ხარისხის გაუარესების თავიდან აცილება",
                 500: "სახელმწიფოებრივი და საზოგადოებრივი მნიშვნელობის ღონისძიების შეზღუდულ ვადებში ჩატარება"}
    MRS_PROCEDURES = {1: "გამარტივებული შესყიდვა", 2: "ელექტრონული შესყიდვა", 3: "სხვა"}
    MRS_STATUSES = {10: "გამოცხადებულია", 20: "წინადადების მიღება დაწყებულია",
                    30: "წინადადების მიღება დასრულებულია", 110: "არ შედგა", 120: "შეწყვეტილია",
                    140: "ბაზრის კვლევა დასრულებულია"}
    PAGE_SIZES = {"tenders": 4, "cmr": 5, "con": 4, "smp": 5, "plans": 10, "market_research": 5}

    # ── small validators ────────────────────────────────────────
    @staticmethod
    def _code(value, mapping: dict, label: str):
        if value in (None, "", 0):
            return 0, ""
        try:
            v = int(value)
        except (TypeError, ValueError):
            inv = {str(n).lower(): k for k, n in mapping.items()}
            v = inv.get(str(value).strip().lower())
            if v is None:
                return 0, f"{label} must be one of {mapping}, got {value!r}"
        if v not in mapping:
            return 0, f"{label} must be one of {mapping}, got {value!r}"
        return v, ""

    def _tender_type(self, value):
        if value in (None, "", 0):
            return 0, ""
        if isinstance(value, int) or str(value).isdigit():
            v = int(value)
            return (v, "") if v in self.TENDER_TYPES.values() else (0, f"procedure_type code {v} unknown")
        v = self.TENDER_TYPES.get(str(value).strip().upper().replace(" ", "_"))
        return (v, "") if v else (0, f"procedure_type must be one of {list(self.TENDER_TYPES)} or a code")

    @staticmethod
    def _cpv_list(cpv) -> str:
        if not cpv:
            return ""
        codes = re.findall(r"\d{8}", str(cpv))
        return ", ".join(codes)

    # ═════════ T1 tenders ═════════
    def search_tenders(self, number: str = "", procuring_entity: str = "", supplier: str = "",
                       supplier_result: str = "", status=None, contract_status=None, procedure_type=None,
                       cpv: str = "", cpv_division: str = "", donor=None, date_type: str = "registration",
                       date_from: str = "", date_to: str = "", amount_from=None, amount_to=None,
                       price_list=None, page: int = 1) -> dict:
        """Tender search (guest view, 4 per page, exact total). See the module docstring."""
        bad = _page_ok(page)
        if bad:
            return _err(bad)
        st, e1 = self._code(status, self.TENDER_STATUSES, "status")
        cs, e2 = self._code(contract_status, self.CONTRACT_STATUSES, "contract_status")
        pt, e3 = self._tender_type(procedure_type)
        sr = self.SUPPLIER_RESULTS.get(str(supplier_result or "").strip().lower(), None) if supplier_result else 0
        e4 = "" if sr is not None else f"supplier_result must be one of {list(self.SUPPLIER_RESULTS)}"
        dt = self.DATE_TYPES.get(str(date_type or "registration").strip().lower())
        e5 = "" if dt else f"date_type must be one of {list(self.DATE_TYPES)}"
        d_from, d_till, e6 = _period(date_from, date_to, end_exclusive=True)
        a_from, e7 = _num(amount_from, "amount_from")
        a_to, e8 = _num(amount_to, "amount_to")
        if price_list is True or price_list == "with":
            pl = 1
        elif price_list is False or price_list == "without":
            pl = 2
        else:
            pl = 0 if price_list in (None, "") else None
        e9 = "" if pl is not None else "price_list must be true (with a price list) / false (without) / empty"
        try:
            dn = int(donor or 0)
            e10 = ""
        except (TypeError, ValueError):
            dn, e10 = 0, "donor must be the numeric donor code (see procurement_classifiers)"
        for e in (e1, e2, e3, e4, e5, e6, e7, e8, e9, e10):
            if e:
                return _err(e)
        if sr and not supplier:
            return _err("supplier_result needs a supplier")
        num = re.sub(r"\s+", "", str(number or "")).upper()
        form = {"action": "search_app", "app_t": 0, "search": "", "app_reg_id": num, "app_shems_id": 0,
                "org_a": "", "app_monac_id": 0, "org_b": "", "app_particip_status_id": sr or 0,
                "app_donor_id": dn, "app_status": st, "app_agr_status": cs, "app_type": pt,
                "app_basecode": 0, "app_codes": self._cpv_list(cpv), "app_date_type": dt,
                "app_date_from": d_from, "app_date_tlll": d_till, "app_amount_from": a_from,
                "app_amount_to": a_to, "app_currency": 2, "app_pricelist": pl}
        resolved = {}
        if procuring_entity:
            org, err = self._resolve(procuring_entity, "procuring_entity")
            if err:
                return err
            form["app_shems_id"], form["org_a"], resolved["procuring_entity"] = org["org_id"], org["name"] or "x", org
        if supplier:
            org, err = self._resolve(supplier, "supplier")
            if err:
                return err
            form["app_monac_id"], form["org_b"], resolved["supplier"] = org["org_id"], org["name"] or "x", org
        if cpv_division:
            oid, err = self._cpv_division(cpv_division)
            if err:
                return _err(err)
            form["app_basecode"] = oid
        key = ("tenders", tuple(sorted((k, str(v)) for k, v in form.items())), page)

        def run():
            raw, total, pages, err = self._search("library/controller.php", form, "search_app", "page", page,
                                                  "tender search")
            if err:
                return err
            items = self._tender_rows(raw) if raw else []
            if isinstance(items, dict):
                return items
            extra = {"resolved": resolved}
            if num and re.match(r"[A-Z]", num):
                kept = [i for i in items if i.get("number", "").upper() == num]
                if len(kept) != len(items):
                    extra["number_note"] = ("the site matches only the numeric part of a tender number; rows "
                                            "with another prefix were dropped (total counts them)")
                items = kept
            return self._result(items, total, pages, page, self.PAGE_SIZES["tenders"], **extra,
                                period_note=("dates are inclusive (date_type: registration / bidding / status date)"
                                             if (date_from or date_to) else None))
        return self._cached(key, run)

    def _tender_rows(self, raw: str):
        items = []
        blocks = re.findall(r'<tr id="A(\d+)"[^>]*ShowApp\((\d+),\s*\'[^\']*\',\s*\d+,\s*\'([0-9a-f]*)\'\)[^>]*>(.*?)</tr>',
                            raw, re.S)
        if len(blocks) != raw.count('<tr id="A'):
            return _err("tender rows did not parse (layout change?)", "layout_changed")
        for _, app_id, key, body in blocks:
            it = self._item(id=int(app_id), url=f"{self.BASE}/?go={app_id}&lang=ge")
            st = re.search(r'<p class="status">([^<]*)', body)
            it["status"] = _clean(st.group(1)) if st else ""
            cs = re.search(r'class="agrfg\d+">([^<]*)', body)
            it["contract_status"] = _clean(cs.group(1)) if cs else None
            lbl = re.search(r"class='lbl[^']*'>([^<]*)</p>", body)
            it["procedure"] = _clean(lbl.group(1)) if lbl else ""
            for line in _lines(body):
                if line.startswith("გამარჯვებული:"):
                    it["winner"] = line.split(":", 1)[1].strip()
                elif line.startswith("მონაწილეთა რაოდენობა"):
                    n = re.search(r"\d+", line)
                    it["bidders"] = int(n.group(0)) if n else None
                elif line.startswith("განცხადების ნომერი:"):
                    it["number"] = line.split(":", 1)[1].strip()
                elif line.startswith("შესყიდვის გამოცხადების თარიღი:"):
                    it["announced"] = _iso(line.split(":", 1)[1].strip())
                elif line.startswith("წინადადებების მიღების ვადა:"):
                    it["bid_deadline"] = _iso(line.split(":", 1)[1].strip())
                elif line.startswith("შემსყიდველი:"):
                    it["procuring_entity"] = line.split(":", 1)[1].strip()
                elif line.startswith("შესყიდვის კატეგორია:"):
                    it["cpv"] = _cpv(line.split(":", 1)[1])
                elif line.startswith("შესყიდვის სავარაუდო ღირებულება:"):
                    it["estimated_value"] = _amount(line.split(":", 1)[1])
                    it["currency"] = "GEL" if "ლარი" in line else _clean(line.split()[-1])
            it["title"] = f"{it.get('number', app_id)} — {it.get('procuring_entity', '')}"
            items.append(it)
        return items

    def _app_id(self, tender):
        """tender id (int / digits) or a tender number (NAT…/SPA…) → (app_id, error)."""
        t = str(tender or "").strip()
        if re.fullmatch(r"\d{1,9}", t):
            return int(t), None
        if re.fullmatch(r"(?i)[A-Z]{2,4}\d{6,}", t):
            res = self.search_tenders(number=t)
            if "error" in res:
                return None, res
            if not res["items"]:
                return None, _err(f"tender {t} not found", "not_found")
            return res["items"][0]["id"], None
        return None, _err("tender must be the system id (e.g. 688812) or the tender number (e.g. NAT260011413)")

    # ═════════ T2 tender card ═════════
    _MAIN_FIELDS = {
        "შესყიდვის ტიპი": "procedure", "განცხადების ნომერი": "number", "შესყიდვის სტატუსი": "status",
        "შემსყიდველი": "procuring_entity", "შესყიდვის გამოცხადების თარიღი": "announced",
        "წინადადებების მიღება იწყება": "bids_open", "წინადადებების მიღება მთავრდება": "bids_close",
        "შესყიდვის სავარაუდო ღირებულება": "estimated_value_text",
        "წინადადება წარმოდგენილი უნდა იყოს": "price_basis", "შესყიდვის კატეგორია": "category",
        "მოწოდების ვადა": "delivery_term", "დამატებითი ინფორმაცია": "additional_info",
        "შესყიდვის რაოდენობა ან მოცულობა": "quantity", "შეთავაზების ფასის კლების ბიჯი": "bid_step",
        "გარანტიის ოდენობა": "guarantee_amount", "გარანტიის მოქმედების ვადა": "guarantee_validity",
    }

    def tender(self, tender) -> dict:
        """Main card of one tender (id or number): procedure, status, entity, dates, value, CPV codes,
        delivery term, guarantee, bid step. Officials' names are dropped."""
        app_id, err = self._app_id(tender)
        if err:
            return err

        def run():
            raw, err = self._call("library/controller.php", params={"action": "app_main", "app_id": app_id, "key": 0},
                                  what="tender card")
            if err:
                return err
            pairs = _pairs(raw)
            fields = {lbl: val for lbl, val, _ in pairs}
            if fields.get("განცხადების ნომერი", "N/A").strip() in ("", "N/A"):
                return _err(f"tender {app_id} not found", "not_found", id=app_id)
            out = self._item(id=app_id, url=f"{self.BASE}/?go={app_id}&lang=ge")
            for lbl, val, vh in pairs:
                key = self._MAIN_FIELDS.get(lbl)
                if key:
                    out[key] = val
                    if key == "procuring_entity":
                        m = re.search(r"ShowProfile\((\d+)\)", vh)
                        out["procuring_entity_org_id"] = int(m.group(1)) if m else None
            for k in ("announced", "bids_open", "bids_close"):
                if k in out:
                    out[k] = _iso(out[k])
            if "estimated_value_text" in out:
                out["estimated_value"] = _amount(out["estimated_value_text"])
            if "category" in out:
                out["category"] = _cpv(out["category"])
            codes = re.search(r"კლასიფიკატორის კოდები.*?<ul[^>]*>(.*?)</ul>", raw, re.S)
            out["cpv_codes"] = [_cpv(li) for li in re.findall(r"<li[^>]*>(.*?)</li>", codes.group(1), re.S)] if codes else []
            out["other_fields"] = {lbl: val for lbl, val in fields.items()
                                   if lbl not in self._MAIN_FIELDS and val and lbl != "კლასიფიკატორის კოდები"}
            text = "\n".join(_lines(raw))
            rec = re.search(r"განცხადების ჩაწერა:.*?::\s*([\d.]+\s+[\d:]+)", text)
            mod = re.search(r"ბოლო შესწორება:.*?::\s*([\d.]+\s+[\d:]+)", text)
            out["recorded_at"] = _iso(rec.group(1)) if rec else None
            out["last_modified_at"] = _iso(mod.group(1)) if mod else None
            out["title"] = f"{out.get('number', '')} — {out.get('procuring_entity', '')}"
            out["tabs"] = ["procurement_tender_bids", "procurement_tender_documents", "procurement_tender_results",
                           "procurement_tender_contract"]
            out["warning"] = WARNING
            return out
        return self._cached(("tender", app_id), run)

    # ═════════ T3 bids ═════════
    def tender_bids(self, tender) -> dict:
        """Bidders with first / last offer (amount, time), number of offers, bid ids (for bid_history)."""
        app_id, err = self._app_id(tender)
        if err:
            return err

        def run():
            raw, err = self._call("library/controller.php", params={"action": "app_bids", "app_id": app_id, "key": 0},
                                  what="tender bids")
            if err:
                return err
            bids = []
            for bid_row in re.findall(r'<tr[^>]*id="B\d+"[^>]*>(.*?)</tr>', raw, re.S):
                tds = re.findall(r"<td[^>]*>(.*?)</td>", bid_row, re.S)
                if len(tds) < 4:
                    continue
                org = re.search(r"ShowProfile\((\d+)\)", tds[0])
                hist = re.search(r"ShowBidHistory\((\d+),\s*(\d+)\)", tds[3])
                cnt = re.search(r"\[(\d+)\]", tds[3])

                def amt_time(cell):
                    dtm = re.search(r'class="date">([^<]*)', cell)
                    return _amount(re.sub(r'<span class="date">.*?</span>', "", cell)), (_iso(_clean(dtm.group(1))) if dtm else "")
                last_a, last_t = amt_time(tds[1])
                first_a, first_t = amt_time(tds[2])
                bids.append({"bidder": _clean(tds[0]), "bidder_org_id": int(org.group(1)) if org else None,
                             "last_offer": last_a, "last_offer_at": last_t, "first_offer": first_a,
                             "first_offer_at": first_t, "offers": int(cnt.group(1)) if cnt else None,
                             "bid_id": int(hist.group(2)) if hist else None})
            if not bids and "პრეტენდენტი" not in raw:
                return _err(f"tender {app_id}: bids tab did not parse (unknown id or layout change)", "not_found")
            return {"source": self.BODY, "id": app_id, "url": f"{self.BASE}/?go={app_id}&lang=ge",
                    "total": len(bids), "bids": bids,
                    "note": "amounts as offered (currency of the tender); a lower last offer = the auction result",
                    "warning": WARNING}
        return self._cached(("bids", app_id), run)

    def bid_history(self, tender, bid_id: int) -> dict:
        """Every offer of one bidder in one tender (amount, time)."""
        app_id, err = self._app_id(tender)
        if err:
            return err
        try:
            bid_id = int(bid_id)
        except (TypeError, ValueError):
            return _err("bid_id must be the integer from procurement_tender_bids")

        def run():
            # the site's JS swaps the names: app_id carries the bid id and bid_id the tender id
            raw, err = self._call("library/controller.php",
                                  params={"action": "view_bid", "app_id": app_id, "bid_id": bid_id},
                                  what="bid history")
            if err:
                return err
            offers = []
            for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", raw, re.S):
                tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
                if len(tds) >= 2 and _amount(tds[0]) is not None and re.search(r"\d{2}\.\d{2}\.\d{4}", tds[1]):
                    offers.append({"amount": _amount(tds[0]), "at": _iso(_clean(tds[1]))})
            return {"source": self.BODY, "id": app_id, "bid_id": bid_id, "offers": offers, "total": len(offers),
                    "warning": WARNING}
        return self._cached(("bidhist", app_id, bid_id), run)

    def tender_bidder_documents(self, tender) -> dict:
        """Documents the bidders uploaded (price tables, certificates …): bidder, file, time."""
        app_id, err = self._app_id(tender)
        if err:
            return err

        def run():
            raw, err = self._call("library/controller.php", params={"action": "app_tdocs", "app_id": app_id},
                                  what="bidder documents")
            if err:
                return err
            docs = []
            for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", raw, re.S):
                tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
                link = re.search(r'href="(library/files\.php\?[^"]+)"[^>]*>(.*?)</a>', tr, re.S)
                if len(tds) >= 3 and link:
                    docs.append({"bidder": _clean(tds[0]), "name": _clean(link.group(2)),
                                 "url": f"{self.BASE}/" + _html_lib.unescape(link.group(1)),
                                 "uploaded_at": _iso(_clean(tds[2]))})
            return {"source": self.BODY, "id": app_id, "total": len(docs), "documents": docs, "warning": WARNING}
        return self._cached(("tdocs", app_id), run)

    # ═════════ T4 documentation + Q&A ═════════
    def tender_documents(self, tender, offset: int = 0, max_chars: int = 8000) -> dict:
        """Tender documentation: the structured conditions (text, paged), attached files and the
        clarification Q&A thread ids (open one with tender_qa)."""
        app_id, err = self._app_id(tender)
        if err:
            return err
        try:
            offset = max(0, int(offset or 0))
            max_chars = max(500, min(int(max_chars or 8000), 20000))
        except (TypeError, ValueError):
            return _err("offset / max_chars must be integers")

        def run():
            raw, err = self._call("library/controller.php", params={"action": "app_docs", "app_id": app_id, "key": 0},
                                  what="tender documentation")
            if err:
                return err
            files, seen = [], set()
            for href, name in re.findall(r'href="(library/files\.php\?[^"]+)"[^>]*>(.*?)</a>', raw, re.S):
                url = f"{self.BASE}/" + _html_lib.unescape(href)
                if url not in seen:
                    seen.add(url)
                    files.append({"name": _clean(name), "url": url})
            qa = sorted({(int(a), int(c)) for a, c in re.findall(r'id="[A-Za-z]*_(\d+)_(\d+)"[^>]*class="[^"]*show_reply', raw)}
                        | {(int(a), int(c)) for a, c in re.findall(r'class="[^"]*show_reply[^"]*"[^>]*id="[A-Za-z]*_(\d+)_(\d+)"', raw)})
            text = _scrub_contacts("\n".join(_lines(raw)))
            return {"source": self.BODY, "id": app_id, "url": f"{self.BASE}/?go={app_id}&lang=ge",
                    "full_text": text, "files": files,
                    "qa_threads": [{"chat_id": c} for _, c in qa], "warning": WARNING}
        out = self._cached(("docs", app_id), run)
        if "error" in out:
            return out
        text = out.pop("full_text")
        part = text[offset:offset + max_chars]
        out.update(text=part, offset=offset, total_chars=len(text),
                   next_offset=offset + len(part) if offset + len(part) < len(text) else None)
        return out

    def tender_qa(self, tender, chat_id: int) -> dict:
        """One clarification question + answer of the tender documentation."""
        app_id, err = self._app_id(tender)
        if err:
            return err
        try:
            chat_id = int(chat_id)
        except (TypeError, ValueError):
            return _err("chat_id must be the integer from procurement_tender_documents")
        raw, err = self._call("library/controller.php", params={"action": "show_qa", "app_id": app_id, "chat_id": chat_id},
                              what="tender Q&A")
        if err:
            return err
        return {"source": self.BODY, "id": app_id, "chat_id": chat_id, "text": _scrub_contacts("\n".join(_lines(raw)))[:8000],
                "warning": WARNING, "note": "lines with contact details (e-mail / phone) are omitted"}

    # ═════════ T5 results + contract ═════════
    @staticmethod
    def _docs(fragment: str, base: str) -> list:
        """File rows → [{name, url, uploaded_at, doc_type_code}] (the uploader's name is dropped)."""
        out = []
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", fragment, re.S):
            link = re.search(r'href="(library/(?:files|contract|getnbsfile)\.php\?[^"]+)"[^>]*>(.*?)</a>', tr, re.S)
            if not link:
                continue
            dt = re.search(r'class="date">(.*?)</td>', tr, re.S)
            dtype = re.search(r'class="doctype(\d+)', tr)
            out.append({"name": _clean(link.group(2)), "url": f"{base}/" + _html_lib.unescape(link.group(1)),
                        "uploaded_at": _date_only(dt.group(1)) if dt else "",
                        "doc_type_code": int(dtype.group(1)) if dtype else None})
        return out

    def tender_results(self, tender) -> dict:
        """Commission results: protocols / decisions / notices (files) and the disqualification /
        decision lines (date, bidder, decision)."""
        app_id, err = self._app_id(tender)
        if err:
            return err

        def run():
            raw, err = self._call("library/controller.php", params={"action": "agency_docs", "app_id": app_id, "key": 0},
                                  what="tender results")
            if err:
                return err
            raw = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
            docs = self._docs(raw, self.BASE)
            decisions = []
            for box in re.findall(r'<div class="ui-state-highlight[^"]*"[^>]*>(.*?)</div>', raw, re.S):
                for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", box, re.S):
                    tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
                    if len(tds) == 3 and re.search(r"\d{2}\.\d{2}\.\d{4}", tds[0]):
                        decisions.append({"date": _iso(_clean(tds[0])), "bidder": _clean(tds[1]),
                                          "decision": _clean(tds[2])})
            if not docs and not decisions and "agency_docs" not in raw:
                return _err(f"tender {app_id}: results tab did not parse (unknown id?)", "not_found")
            return {"source": self.BODY, "id": app_id, "url": f"{self.BASE}/?go={app_id}&lang=ge",
                    "documents": docs, "decisions": decisions, "warning": WARNING,
                    "note": "officials' names are omitted; open a document url for its text (pdf_get_text)"}
        return self._cached(("results", app_id), run)

    def tender_contract(self, tender) -> dict:
        """Contract(s) of a tender: supplier, number, amount, validity, contract PDF, amendments /
        acceptance acts / penalty letters, and the ACTUAL PAYMENTS."""
        app_id, err = self._app_id(tender)
        if err:
            return err

        def run():
            raw, err = self._call("library/controller.php", params={"action": "agr_docs", "app_id": app_id, "key": 0},
                                  what="tender contract")
            if err:
                return err
            raw = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
            contracts = []
            for block in re.findall(r'<div class="ui-state-highlight[^"]*"[^>]*>(.*?)</table>\s*</div>', raw, re.S):
                if "ShowProfile" not in block:
                    continue
                txt = _lines(block)
                c = {"status": None, "supplier": None, "supplier_org_id": None}
                st = re.search(r'class="agrfg\d+"[^>]*>([^<]*)', block)
                c["status"] = _clean(st.group(1)) if st else None
                org = re.search(r"ShowProfile\((\d+)\)", block)
                c["supplier_org_id"] = int(org.group(1)) if org else None
                sup = re.search(r"ShowProfile\(\d+\).*?<strong>(.*?)</strong>", block, re.S)
                c["supplier"] = _clean(sup.group(1)) if sup else None
                for line in txt:
                    if line.startswith("ნომერი/თანხა:"):
                        v = line.split(":", 1)[1]
                        num, _, amt = v.rpartition("/")
                        c["contract_number"] = num.strip()
                        c["amount"] = _amount(amt)
                        c["currency"] = "GEL" if "ლარი" in amt else None
                    elif line.startswith("ხელშეკრულება ძალაშია:"):
                        rng = re.findall(r"\d{2}\.\d{2}\.\d{4}", line)
                        c["valid_from"], c["valid_to"] = (_iso(rng[0]) if rng else None), (_iso(rng[1]) if len(rng) > 1 else None)
                    elif line.startswith("ხელშეკრულების თარიღი:"):
                        c["contract_date"] = _iso(line.split(":", 1)[1].strip())
                    elif "დღე ხელშეკრულების მოქმედების ვადის ამოწურვამდე" in line:
                        n = re.search(r"\d+", line)
                        c["days_to_expiry"] = int(n.group(0)) if n else None
                pdf = re.search(r'href="(library/(?:files\.php\?mode=contract[^"]*|contract\.php\?go=\d+))"', block)
                c["contract_url"] = f"{self.BASE}/" + _html_lib.unescape(pdf.group(1)) if pdf else None
                contracts.append(c)
            docs_tab = re.search(r'id="last_docs"(.*?)</table>', raw, re.S)
            docs = self._docs(docs_tab.group(1), self.BASE) if docs_tab else []
            payments = {"contract_amount": None, "paid_amount": None, "paid_percent": None, "items": []}
            pay = re.search(r"ფაქტობრივი გადახდები(.*?)</table>", raw, re.S)
            if pay:
                ptxt = " ".join(_lines(pay.group(1)))
                ca = re.search(r"ხელშეკრულების თანხა:\s*([\d`.,]+)", ptxt)
                pa = re.search(r"გადახდილი თანხა:\s*([\d`.,]+)[^(]*(?:\((\d+(?:\.\d+)?)%\))?", ptxt)
                payments["contract_amount"] = _amount(ca.group(1)) if ca else None
                if pa:
                    payments["paid_amount"] = _amount(pa.group(1))
                    payments["paid_percent"] = float(pa.group(2)) if pa.group(2) else None
                for tr in re.findall(r'<tr class="activebid\d*"[^>]*>(.*?)</tr>', pay.group(1), re.S):
                    tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
                    if len(tds) >= 4:
                        src = re.search(r'class="color-2">([^<]*)', tds[0])
                        payments["items"].append({"amount": _amount(re.sub(r"<span.*", "", tds[0], flags=re.S)),
                                                  "funding": _clean(src.group(1)) if src else "",
                                                  "year": _clean(tds[1]), "quarter": _clean(tds[2]),
                                                  "paid_on": _iso(_clean(tds[3]))})
            out = {"source": self.BODY, "id": app_id, "url": f"{self.BASE}/?go={app_id}&lang=ge",
                   "contracts": contracts, "documents": docs, "payments": payments, "warning": WARNING}
            if not contracts:
                out["note"] = "no contract is published for this tender (yet)"
            return out
        return self._cached(("contract", app_id), run)

    # ═════════ T6/T7 CMR ═════════
    def _supplier_code(self, supplier: str):
        """CMR / SMP supplier: a 9/11-digit code is used as is; a name is resolved through the
        CMR name autocomplete → (code, resolved, name_search, error)."""
        s = str(supplier or "").strip()
        if not s:
            return "", None, False, None
        digits = re.sub(r"\D", "", s)
        if digits and len(digits) in (9, 11) and len(digits) >= len(re.sub(r"\s", "", s)) - 1:
            return digits, None, False, None
        if len(s) < 3:
            return "", None, False, _err("supplier must have at least 3 characters or be a 9/11-digit code")
        raw, err = self._call("library/ssp/list_org_by_name.php", params={"q": s, "limit": 50},
                              what="supplier lookup")
        if err:
            return "", None, False, err
        cands, seen = [], set()
        for line in raw.splitlines():
            parts = line.split("|")
            if len(parts) >= 3 and parts[2].strip().isdigit():
                k = (parts[1].strip(), parts[2].strip())
                if k not in seen:
                    seen.add(k)
                    cands.append({"name": k[0], "code": k[1]})
        if not cands:
            return "", None, True, _err(f"no supplier named {s!r} in the CMR register", "not_found")
        exact = [c for c in cands if self._norm_name(c["name"]) == self._norm_name(s)]
        codes = {c["code"] for c in (exact or cands)}
        if len(codes) == 1:
            pick = (exact or cands)[0]
            return pick["code"], pick, True, None
        return "", None, True, _err(f"{s!r} matches several suppliers — nothing was searched. Repeat with the "
                                    f"identification code / personal number of the one you mean.",
                                    "ambiguous", ambiguous=True, candidates=(exact or cands)[:20])

    def search_cmr(self, number: str = "", procuring_entity: str = "", supplier: str = "",
                   contract_status=None, purchase_type=None, cpv: str = "", cpv_division: str = "",
                   date_from: str = "", date_to: str = "", amount_from=None, amount_to=None,
                   currency: str = "", page: int = 1) -> dict:
        """CMR register (simplified purchases and other reported contracts), newest registration first,
        5 per page. date_from/date_to filter the CONTRACT date (inclusive)."""
        bad = _page_ok(page)
        if bad:
            return _err(bad)
        cs, e1 = self._code(contract_status, self.CONTRACT_STATUSES, "contract_status")
        ty, e2 = self._code(purchase_type, self.CMR_TYPES, "purchase_type")
        d_from, d_till, e3 = _period(date_from, date_to, end_exclusive=False)
        a_from, e4 = _num(amount_from, "amount_from")
        a_to, e5 = _num(amount_to, "amount_to")
        cur = self.CURRENCIES.get(str(currency or "").upper(), 0) if currency else 0
        e6 = "" if (cur or not currency) else f"currency must be one of {list(self.CURRENCIES)}"
        for e in (e1, e2, e3, e4, e5, e6):
            if e:
                return _err(e)
        form = {"action": "ssp_list", "search": "yez", "ssp_status": 0,
                "assp": re.sub(r"\s+", "", str(number or "")).upper(), "ssp_agr_status": cs, "ssp_shems_id": 0,
                "aorg_a": "", "ssp_mimc_id": "", "ssp_shems_org": "", "aorg_b": "", "ssp_purchase_type": ty,
                "ssp_basecode": 0, "ssp_codes": self._cpv_list(cpv), "ssp_date_from": d_from,
                "ssp_date_tlll": d_till, "ssp_amount_from": a_from, "ssp_amount_to": a_to, "ssp_currency": cur}
        resolved, match, name_search = {}, None, False
        if procuring_entity:
            org, err = self._resolve(procuring_entity, "procuring_entity")
            if err:
                return err
            form["ssp_shems_id"], form["aorg_a"], resolved["procuring_entity"] = org["org_id"], org["name"] or "x", org
        if supplier:
            code, pick, name_search, err = self._supplier_code(supplier)
            if err:
                return err
            form["ssp_mimc_id"] = code
            match = "name_only" if name_search else "id_confirmed"
            if pick:
                resolved["supplier"] = pick
        if cpv_division:
            oid, err = self._cpv_division(cpv_division)
            if err:
                return _err(err)
            form["ssp_basecode"] = oid
        key = ("cmr", tuple(sorted((k, str(v)) for k, v in form.items())), page)

        def run():
            # the CMR dialog must have been opened in the session before its search answers
            with self._lock:
                _, err = self._call("library/controller.php", params={"action": "ssp", "org_id": 0}, what="CMR form")
                if err:
                    return err
                raw, total, pages, err = self._search("library/ssp/ssp_controller.php", form, "ssp_list", "ssp_page",
                                                      page, "CMR search")
            if err:
                return err
            items = self._cmr_rows(raw, "ShowSSP", match) if raw else []
            if isinstance(items, dict):
                return items
            return self._result(items, total, pages, page, self.PAGE_SIZES["cmr"], name_search=name_search,
                                resolved=resolved, date_note="dates filter the contract date (inclusive)")
        return self._cached(key, run)

    def _cmr_rows(self, raw: str, fn: str, match=None):
        blocks = re.findall(r'<tr id="A(\d+)"[^>]*%s\((\d+)\)[^>]*>(.*?)</tr>' % fn, raw, re.S)
        if len(blocks) != raw.count('<tr id="A'):
            return _err(f"{fn} rows did not parse (layout change?)", "layout_changed")
        items = []
        for _, rid, body in blocks:
            it = self._item(id=int(rid))
            st = re.search(r'<div class="status">([^<]*)<br/>([^<]*)</div>', body)
            if st:
                it["status" if fn == "ShowSMP" else "status_label"] = _clean(st.group(1))
                it["registered_at" if fn == "ShowSSP" else "status_at"] = _iso(_clean(st.group(2)))
            num = re.search(r"<strong>([A-Z]{3}\d+)</strong>\s*(.*?)</div>", body, re.S)
            if num:
                it["number"] = num.group(1)
                it["purchase_type" if fn == "ShowSSP" else "basis"] = _clean(num.group(2))
            shem = re.search(r"შემსყიდველი:\s*<span[^>]*>(.*?)</span>", body, re.S)
            if shem:
                it.update(_party(shem.group(1), "procuring_entity"))
            mim = re.search(r"მიმწოდებელი:\s*<span[^>]*>(.*?)</span>", body, re.S)
            if mim and _clean(mim.group(1)):
                it.update(_party(mim.group(1), "supplier"))
                if match:
                    it["match"] = match
            agr = re.search(r'<div class="shem">([^<]*)<span class="agrfg\d+">\(([^)]*)\)</span>', body)
            if agr:
                it["duration"] = _clean(agr.group(1))
                it["contract_status"] = _clean(agr.group(2))
            it["cpv"] = [_cpv(c) for c in re.findall(r'<div class="cpv">(.*?)</div>\s*</div>', body, re.S)
                         for c in re.findall(r"<div>(.*?)</div>", c + "</div>", re.S)] or \
                        [_cpv(c) for c in re.findall(r'<div class="cpv"><div>(.*?)</div>', body, re.S)]
            amt = re.search(r"თანხა:\s*([^<]*)</div>", body)
            if amt:
                it["amount"] = _amount(amt.group(1))
                cur = re.search(r"[A-Z]{3}", amt.group(1))
                it["currency"] = cur.group(0) if cur else None
            if fn == "ShowSSP":
                it["url"] = f"{self.BASE}/library/ssp/ssp_controller.php?action=view&ssp_id={rid}"
            else:
                it["url"] = f"{self.BASE}/library/smp/smp_controller.php?action=view&smp_id={rid}"
            it["title"] = f"{it.get('number', rid)} — {it.get('procuring_entity', '')}"
            items.append(it)
        return items

    _CMR_HEADERS = ("შემსყიდველი", "მიმწოდებელი", "თანხები", "თანხები CPV-ს მიხედვით", "დაფინანსება",
                    "შესყიდვის საფუძვლები", "დოკუმენტი", "მიმაგრებული ფაილები", "თანმდევი დოკუმენტები",
                    "შესყიდვის ტიპი", "დოკუმენტის ტიპი", "ხელშეკრულების ღირებულება", "ხელშეკრულების შესრულება",
                    "CPV კოდები (ძირითადი)", "CPV კოდები (დეტალური)")

    def cmr(self, ssp_id) -> dict:
        """One CMR record: parties, value, value by CPV, funding, LEGAL BASIS, contract number /
        date / validity, the attached contract file(s)."""
        try:
            sid = int(str(ssp_id).strip())
        except (TypeError, ValueError):
            return _err("ssp_id must be the integer id from procurement_cmr_search")

        def run():
            raw, err = self._call("library/ssp/ssp_controller.php", params={"action": "view", "ssp_id": sid},
                                  what="CMR record")
            if err:
                return err
            raw = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
            lines = _lines(raw)
            if not lines or not re.match(r"[A-Z]{3}\d+", lines[0]) or "დაურეგისტრირებელი" in " ".join(lines[:5]):
                return _err(f"CMR record {sid} not found", "not_found", id=sid)
            sec = _sections(lines, self._CMR_HEADERS)
            out = self._item(id=sid, number=lines[0],
                             url=f"{self.BASE}/library/ssp/ssp_controller.php?action=view&ssp_id={sid}")
            st = next((l for l in lines if l.startswith("სტატუსი:")), "")
            out["contract_status"] = st.split(":", 1)[1].strip() if st else None
            if sec.get("შემსყიდველი"):
                out.update(_party(sec["შემსყიდველი"][0], "procuring_entity"))
            if sec.get("მიმწოდებელი"):
                out.update(_party(sec["მიმწოდებელი"][0], "supplier"))
            out["purchase_type"] = (sec.get("შესყიდვის ტიპი") or [None])[0]
            out["document_type"] = (sec.get("დოკუმენტის ტიპი") or [None])[0]
            val = (sec.get("ხელშეკრულების ღირებულება") or [""])[0]
            out["contract_value"] = _amount(val)
            out["currency"] = (re.search(r"[A-Z]{3}", val) or [None])[0] if val else None
            out["duration"] = (sec.get("ხელშეკრულების შესრულება") or [None])[0]
            out["legal_basis"] = [l for l in sec.get("შესყიდვის საფუძვლები", []) if l != "|"]
            out["funding"] = [l for l in sec.get("დაფინანსება", []) if not re.fullmatch(r"[\d.]+%", l)]
            amounts = sec.get("თანხები", [])
            out["value_changes"] = [{"kind": (amounts[i - 1].rstrip(".") if i and not re.match(r"[\d`.,]+\s*[A-Z]{3}$", amounts[i - 1]) else None),
                                     "date": _iso(amounts[i]), "amount": _amount(amounts[i + 1])}
                                    for i in range(len(amounts) - 1)
                                    if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", amounts[i])]
            cpvam = sec.get("თანხები CPV-ს მიხედვით", [])
            out["value_by_cpv"] = [{"cpv": cpvam[i], "amount": _amount(cpvam[i + 1])}
                                   for i in range(0, len(cpvam) - 1, 2) if re.fullmatch(r"\d{8}", cpvam[i])]
            doc = sec.get("დოკუმენტი", [])
            out["document"] = {"kind": doc[0] if doc else None,
                               "number": next((l[1:].strip() for l in doc if l.startswith("#")), None),
                               "date": next((_iso(l) for l in doc if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", l)), None),
                               "valid": next((l.split(":", 1)[1].strip() for l in doc if l.startswith("ძალაშია")), None)}
            out["cpv_main"] = [_cpv(l) for l in sec.get("CPV კოდები (ძირითადი)", [])]
            out["cpv_detailed"] = [_cpv(l) for l in sec.get("CPV კოდები (დეტალური)", [])]
            out["files"] = [{"name": _clean(n).lstrip("~ ").strip(), "url": f"{self.BASE}/" + _html_lib.unescape(h)}
                            for h, n in re.findall(r'href="(library/files\.php\?[^"]+)"[^>]*>(.*?)</a>', raw, re.S)]
            out["title"] = f"{out['number']} — {out.get('procuring_entity', '')}"
            out["warning"] = WARNING
            return out
        return self._cached(("cmr", sid), run)

    # ═════════ T8/T9 CON (consolidated-tender contracts) ═════════
    def search_con(self, tender_number: str = "", registration_number: str = "", procuring_entity: str = "",
                   supplier: str = "", contract_status=None, cpv: str = "", cpv_division: str = "",
                   date_type: str = "contract", date_from: str = "", date_to: str = "",
                   amount_from=None, amount_to=None, page: int = 1) -> dict:
        """Contracts signed under consolidated (central purchasing body) tenders, 4 per page, with
        the SUM of contract amounts and of actual payments over the whole result."""
        bad = _page_ok(page)
        if bad:
            return _err(bad)
        cs, e1 = self._code(contract_status, self.CONTRACT_STATUSES, "contract_status")
        dtc = {"registration": 1, "contract": 2}.get(str(date_type or "contract").lower())
        e2 = "" if dtc else "date_type must be 'registration' or 'contract'"
        d_from, d_till, e3 = _period(date_from, date_to, end_exclusive=False)
        a_from, e4 = _num(amount_from, "amount_from")
        a_to, e5 = _num(amount_to, "amount_to")
        for e in (e1, e2, e3, e4, e5):
            if e:
                return _err(e)
        form = {"action": "search_con", "search": "yez", "con_type": 1,
                "con_no": re.sub(r"\s+", "", str(tender_number or "")).upper(),
                "reg_no": re.sub(r"\s+", "", str(registration_number or "")).upper(),
                "con_shems_id": 0, "con_org_a": "", "con_monac_id": 0, "con_org_b": "", "con_agr_status": cs,
                "con_basecode": 0, "con_codes": self._cpv_list(cpv),
                "con_date_type": dtc if (date_from or date_to) else 0, "con_date_from": d_from,
                "con_date_tlll": d_till, "con_amount_from": a_from, "con_amount_to": a_to}
        resolved = {}
        if procuring_entity:
            org, err = self._resolve(procuring_entity, "procuring_entity")
            if err:
                return err
            form["con_shems_id"], form["con_org_a"], resolved["procuring_entity"] = org["org_id"], org["name"] or "x", org
        if supplier:
            org, err = self._resolve(supplier, "supplier")
            if err:
                return err
            form["con_monac_id"], form["con_org_b"], resolved["supplier"] = org["org_id"], org["name"] or "x", org
        if cpv_division:
            oid, err = self._cpv_division(cpv_division)
            if err:
                return _err(err)
            form["con_basecode"] = oid
        key = ("con", tuple(sorted((k, str(v)) for k, v in form.items())), page)

        def run():
            raw, total, pages, err = self._search("library/con/con_controller.php", form, "search_con", "page", page,
                                                  "CON search")
            if err:
                return err
            items = []
            for row in re.findall(r'<tr id="A\d+"[^>]*ShowCON\((\d+)\)[^>]*>(.*?)</tr>', raw or "", re.S):
                cid, body = row
                it = self._item(id=int(cid),
                                url=f"{self.BASE}/library/con/con_controller.php?action=application&con_agr_id={cid}")
                st = re.search(r'<p class="status[^"]*">([^<]*)', body)
                it["contract_status"] = _clean(st.group(1)) if st else ""
                for line in _lines(body):
                    k, _, v = line.partition(":")
                    v = v.strip()
                    if k == "გამარჯვებული":
                        it["supplier"] = v
                    elif k == "რეგისტრაციის ნომერი":
                        it["registration_number"] = v
                    elif k == "ხელშეკრულების გაფორმების თარიღი":
                        it["contract_date"] = _iso(v)
                    elif k == "ხელშეკრულების მოქმედების ვადები":
                        rng = re.findall(r"\d{2}\.\d{2}\.\d{4}", v)
                        it["valid_from"] = _iso(rng[0]) if rng else None
                        it["valid_to"] = _iso(rng[1]) if len(rng) > 1 else None
                    elif k == "შემსყიდველი":
                        it["procuring_entity"] = v
                    elif k == "შესყიდვის კატეგორია":
                        it["cpv"] = _cpv(v)
                    elif k == "ხელშეკრულების თანხა":
                        it["amount"] = _amount(v)
                it["title"] = f"{it.get('registration_number', cid)} — {it.get('procuring_entity', '')}"
                items.append(it)
            if raw and len(items) != raw.count("ShowCON("):
                return _err("CON rows did not parse (layout change?)", "layout_changed")
            txt = " ".join(_lines(raw or ""))
            s1 = re.search(r"ხელშეკრულებების ჯამური თანხა:\s*([\d`.,]+)", txt)
            s2 = re.search(r"ფაქტობრივი გადახდების ჯამური თანხა:\s*([\d`.,]+)", txt)
            return self._result(items, total, pages, page, self.PAGE_SIZES["con"], resolved=resolved,
                                sum_contract_amounts=_amount(s1.group(1)) if s1 else None,
                                sum_actual_payments=_amount(s2.group(1)) if s2 else None,
                                sums_note="sums in GEL over the WHOLE result, all pages" if s1 else None)
        return self._cached(key, run)

    def con_contract(self, con_agr_id) -> dict:
        """One CON contract: parties, number, dates, value, CPV, funding, documents, payments."""
        try:
            cid = int(str(con_agr_id).strip())
        except (TypeError, ValueError):
            return _err("con_agr_id must be the integer id from procurement_con_search")

        def run():
            raw, err = self._call("library/con/con_controller.php", params={"action": "application", "con_agr_id": cid},
                                  what="CON contract")
            if err:
                return err
            head = re.search(r'<table[^>]*class="ktable with-label"[^>]*>(.*?)</table>', raw, re.S)
            pairs = _pairs(head.group(1) if head else "")
            fields = {lbl: val for lbl, val, _ in pairs}
            if not fields.get("რეგისტრაციის ნომერი"):
                return _err(f"CON contract {cid} not found", "not_found", id=cid)
            out = self._item(id=cid, url=f"{self.BASE}/library/con/con_controller.php?action=application&con_agr_id={cid}",
                             registration_number=fields.get("რეგისტრაციის ნომერი"),
                             registered_on=_iso(fields.get("რეგისტრაციის თარიღი", "")),
                             contract_status=fields.get("ხელშეკრულების სტატუსი"),
                             procuring_entity=fields.get("შემსყიდველი"), supplier=fields.get("მიმწოდებელი"),
                             contract_number=fields.get("ხელშეკრულების ნომერი"),
                             contract_date=_iso(fields.get("ხელშეკრულების გაფორმების თარიღი", "")),
                             validity=fields.get("ხელშეკრულების მოქმედების ვადები"),
                             contract_value=_amount(fields.get("ხელშეკრულების ღირებულება")),
                             delivery_period=fields.get("შესყიდვის ობიექტის მოწოდების ვადები"),
                             other_fields={k: v for k, v in fields.items() if k not in (
                                 "რეგისტრაციის ნომერი", "რეგისტრაციის თარიღი", "ხელშეკრულების სტატუსი", "შემსყიდველი",
                                 "მიმწოდებელი", "ხელშეკრულების ნომერი", "ხელშეკრულების გაფორმების თარიღი",
                                 "ხელშეკრულების მოქმედების ვადები", "ხელშეკრულების ღირებულება",
                                 "შესყიდვის ობიექტის მოწოდების ვადები")})
            for lbl, _, vh in pairs:
                m = re.search(r"ShowProfile\((\d+)\)", vh)
                if m and lbl == "შემსყიდველი":
                    out["procuring_entity_org_id"] = int(m.group(1))
                elif m and lbl == "მიმწოდებელი":
                    out["supplier_org_id"] = int(m.group(1))
            out["cpv"] = sorted({c["code"] + " - " + c["name"] for c in
                                 (_cpv(l) for l in _lines(raw)) if c["code"]})
            out["documents"] = []
            for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", raw, re.S):
                links = re.findall(r'href="(library/getnbsfile\.php\?[^"]+)"[^>]*>(.*?)</a>', tr, re.S)
                if not links:
                    continue
                name = next((_clean(n).strip("() ") for _, n in links if _clean(n)), "")
                dt = re.search(r'class="date">([^<]*)', tr)
                kind, _, when = (_clean(dt.group(1)).rpartition(" - ") if dt else ("", "", ""))
                out["documents"].append({"name": name, "kind": kind or None, "uploaded_at": _iso(when),
                                         "url": f"{self.BASE}/" + _html_lib.unescape(links[0][0])})
            pay = re.search(r"ფაქტობრივი გადახდები(.*?)</table>", raw, re.S)
            items = []
            if pay:
                for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", pay.group(1), re.S):
                    tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
                    if len(tds) >= 4 and _amount(tds[0]) is not None:
                        items.append({"amount": _amount(tds[0]), "year": _clean(tds[1]), "quarter": _clean(tds[2]),
                                      "paid_on": _iso(_clean(tds[3]))})
            out["payments"] = items
            fund = re.search(r"დაფინანსების წყაროები(.*?)</table>", raw, re.S)
            out["funding"] = []
            for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", fund.group(1) if fund else "", re.S):
                tds = [_clean(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
                if len(tds) == 2 and tds[0].endswith("%"):
                    out["funding"].append({"share": tds[0], "source": tds[1]})
            out["title"] = f"{out['registration_number']} — {out.get('procuring_entity', '')}"
            out["warning"] = WARNING
            return out
        return self._cached(("con", cid), run)

    # ═════════ T10/T11 SMP (simplified-purchase consent requests) ═════════
    def search_smp(self, number: str = "", status=None, procuring_entity: str = "", supplier: str = "",
                   basis=None, cpv: str = "", cpv_division: str = "", date_from: str = "", date_to: str = "",
                   amount_from=None, amount_to=None, currency: str = "", page: int = 1) -> dict:
        """Requests to the Agency for consent to a simplified purchase (emergency, exclusive right,
        events …) and the Agency's answer (consent / refusal …), newest first, 5 per page."""
        bad = _page_ok(page)
        if bad:
            return _err(bad)
        st, e1 = self._code(status, self.SMP_STATUSES, "status")
        bs, e2 = self._code(basis, self.SMP_BASES, "basis")
        d_from, d_till, e3 = _period(date_from, date_to, end_exclusive=True)
        a_from, e4 = _num(amount_from, "amount_from")
        a_to, e5 = _num(amount_to, "amount_to")
        cur = self.CURRENCIES.get(str(currency or "").upper(), 0) if currency else 0
        e6 = "" if (cur or not currency) else f"currency must be one of {list(self.CURRENCIES)}"
        for e in (e1, e2, e3, e4, e5, e6):
            if e:
                return _err(e)
        form = {"action": "smp_list", "search": "yez", "smp_no": re.sub(r"\s+", "", str(number or "")).upper(),
                "smp_status": st, "smp_shems_kodi": "", "smp_shems_id": "", "aorg_a": "", "smp_mimc_id": "",
                "smp_mimc_org": "", "aorg_b": "", "smp_purchase_type": bs, "smp_basecode": 0,
                "smp_codes": self._cpv_list(cpv), "smp_date_from": d_from, "smp_date_tlll": d_till,
                "smp_amount_from": a_from, "smp_amount_to": a_to, "smp_currency": cur}
        resolved, match, name_search = {}, None, False
        if procuring_entity:
            pe = str(procuring_entity).strip()
            if re.fullmatch(r"\d{9}", pe):
                form["smp_shems_kodi"] = pe
            else:
                org, err = self._resolve(pe, "procuring_entity")
                if err:
                    return err
                form["smp_shems_id"], form["aorg_a"], resolved["procuring_entity"] = org["org_id"], org["name"] or "x", org
        if supplier:
            code, pick, name_search, err = self._supplier_code(supplier)
            if err:
                return err
            form["smp_mimc_id"] = code
            match = "name_only" if name_search else "id_confirmed"
            if pick:
                resolved["supplier"] = pick
        if cpv_division:
            oid, err = self._cpv_division(cpv_division)
            if err:
                return _err(err)
            form["smp_basecode"] = oid
        key = ("smp", tuple(sorted((k, str(v)) for k, v in form.items())), page)

        def run():
            with self._lock:
                _, err = self._call("library/controller.php", params={"action": "smp", "org_id": 0}, what="SMP form")
                if err:
                    return err
                raw, total, pages, err = self._search("library/smp/smp_controller.php", form, "smp_list", "smp_page",
                                                      page, "SMP search")
            if err:
                return err
            items = self._cmr_rows(raw, "ShowSMP", match) if raw else []
            if isinstance(items, dict):
                return items
            return self._result(items, total, pages, page, self.PAGE_SIZES["smp"], name_search=name_search,
                                resolved=resolved)
        return self._cached(key, run)

    def smp(self, smp_id) -> dict:
        """One SMP request: entity, legal basis, value, CPV, justification answers, attached files
        (government orders, invoices, technical specifications) and the comments / Agency answer."""
        try:
            sid = int(str(smp_id).strip())
        except (TypeError, ValueError):
            return _err("smp_id must be the integer id from procurement_smp_search")

        def run():
            raw, err = self._call("library/smp/smp_controller.php", params={"action": "view", "smp_id": sid},
                                  what="SMP request")
            if err:
                return err
            lines = _lines(raw)
            head = re.match(r"(SMP\d+)\s*>\s*(.*)", lines[0]) if lines else None
            if not head:
                return _err(f"SMP request {sid} not found", "not_found", id=sid)
            sec = _sections(lines, ("შემსყიდველი", "შესყიდვის საფუძველი", "შესყიდვის ღირებულება",
                                    "შესყიდვის კატეგორია", "კლასიფიკატორის კოდები", "მიმაგრებული ფაილები",
                                    "მიმწოდებელი"))
            out = self._item(id=sid, number=head.group(1), status=head.group(2).strip(),
                             url=f"{self.BASE}/library/smp/smp_controller.php?action=view&smp_id={sid}")
            out["procuring_entity"] = (sec.get("შემსყიდველი") or [None])[0]
            out["supplier"] = (sec.get("მიმწოდებელი") or [None])[0]
            out["basis"] = (sec.get("შესყიდვის საფუძველი") or [None])[0]
            out["value"] = _amount((sec.get("შესყიდვის ღირებულება") or [""])[0])
            out["categories"] = [_cpv(l) for l in sec.get("შესყიდვის კატეგორია", []) if re.match(r"\d{8}", l)]
            out["cpv_codes"] = [_cpv(l) for l in sec.get("კლასიფიკატორის კოდები", []) if re.match(r"\d{8}", l)]
            files = []
            for h, n in re.findall(r'href="(library/files\.php\?[^"]+)"[^>]*>(.*?)</a>', raw, re.S):
                t = re.search(r"type=(\d+)", h)
                files.append({"name": _clean(n), "url": f"{self.BASE}/" + _html_lib.unescape(h),
                              "section": {"1": "attachment", "3": "comment / answer"}.get(t.group(1) if t else "", "other")})
            out["files"] = files
            comm = raw.find('id="comment"')
            qtext = raw[:comm] if comm > 0 else raw
            questions = re.search(r"მიმაგრებული ფაილები.*?</table>(.*)", qtext, re.S)
            out["questionnaire"] = _scrub_contacts("\n".join(_lines(questions.group(1))))[:8000] if questions else ""
            out["comments"] = _scrub_contacts("\n".join(_lines(raw[raw.find(">", comm) + 1:])))[:6000] if comm > 0 else ""
            out["title"] = f"{out['number']} — {out.get('procuring_entity') or ''}"
            out["warning"] = WARNING
            return out
        return self._cached(("smp", sid), run)

    # ═════════ T12 plans ═════════
    def search_plans(self, number: str = "", procuring_entity: str = "", year=None, status=None, funding=None,
                     method=None, cpv: str = "", cpv_division: str = "",
                     amount_from=None, amount_to=None, multiyear: bool = False, page: int = 1) -> dict:
        """Annual procurement plans (ePLAN), 10 per page. status / funding / method are the numeric
        codes listed by classifiers('plans'). No date filter: the site's own plan date filter fails
        (always 0 rows and an uncounted pager, checked 2026-12-03) — filter by year instead."""
        bad = _page_ok(page)
        if bad:
            return _err(bad)
        try:
            yr = int(year) if year not in (None, "") else 0
            stc = int(status or 0)
            fnd = int(funding or 0)
            mth = int(method or 0)
        except (TypeError, ValueError):
            return _err("year / status / funding / method must be integers (see procurement_classifiers 'plans')")
        a_from, e2 = _num(amount_from, "amount_from")
        a_to, e3 = _num(amount_to, "amount_to")
        for e in (e2, e3):
            if e:
                return _err(e)
        d_from = d_till = ""
        form = {"action": "splan_list", "search": "yez", "searchmode": 1,
                "splan_regno": re.sub(r"\s+", "", str(number or "")).upper(), "splan_shems_id": 0, "splan_org_a": "",
                "splan_year": yr or "", "splan_status": stc, "splan_ckaro": fnd, "splan_sashualeba": mth,
                "splan_basecode": 0, "splan_codes": self._cpv_list(cpv), "splan_date_from": d_from,
                "splan_date_till": d_till, "splan_amount_from": a_from, "splan_amount_to": a_to,
                "splan_multiyear": 1 if multiyear else 0}
        resolved = {}
        if procuring_entity:
            org, err = self._resolve(procuring_entity, "procuring_entity")
            if err:
                return err
            form["splan_shems_id"], form["splan_org_a"], resolved["procuring_entity"] = org["org_id"], org["name"] or "x", org
        if cpv_division:
            oid, err = self._cpv_division(cpv_division)
            if err:
                return _err(err)
            form["splan_basecode"] = oid
        key = ("plans", tuple(sorted((k, str(v)) for k, v in form.items())), page)

        def run():
            with self._lock:
                _, err = self._call("library/controller.php", params={"action": "splan", "org_id": 0}, what="plan form")
                if err:
                    return err
                raw, total, pages, err = self._search("library/splan/splan_controller.php", form, "splan_list",
                                                      "splan_page", page, "plan search")
            if err:
                return err
            items = []
            for pid, tr in re.findall(r'<tr id="(\d+)"[^>]*>(.*?)</tr>', raw or "", re.S):
                tds = [_clean(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
                if len(tds) < 6:
                    continue
                items.append(self._item(id=int(pid), year=tds[0], procuring_entity=tds[1], total_amount=_amount(tds[2]),
                                        number=tds[3], status=tds[4], last_modified_at=_iso(tds[5]),
                                        title=f"{tds[3]} — {tds[1]} ({tds[0]})"))
            return self._result(items, total, pages, page, self.PAGE_SIZES["plans"], resolved=resolved)
        return self._cached(key, run)

    def plan(self, plan_id) -> dict:
        """One annual plan: every line (CPV, value, procurement method, quarters, basis, funding,
        flags). Who entered / edited a line is dropped (the times are kept)."""
        try:
            pid = int(str(plan_id).strip())
        except (TypeError, ValueError):
            return _err("plan_id must be the integer id from procurement_plan_search")

        def run():
            raw, err = self._call("library/splan/splan_controller.php", params={"action": "get_plan_details", "plan_id": pid},
                                  what="plan")
            if err:
                return err
            lines = _lines(raw)
            head = next((l for l in lines if re.search(r"P\d{9}", l)), "")
            if not head:
                return _err(f"plan {pid} not found", "not_found", id=pid)
            idx = lines.index(head)
            out = self._item(id=pid, number=re.search(r"P\d{9}", head).group(0),
                             status=head.replace(re.search(r"P\d{9}", head).group(0), "").strip(),
                             procuring_entity=lines[idx + 1] if idx + 1 < len(lines) else "",
                             year=(re.search(r"\d{4}", lines[idx + 2]).group(0) if idx + 2 < len(lines)
                                   and re.search(r"\d{4}", lines[idx + 2]) else None))
            rows = []
            for line_id, tr in re.findall(r'<tr class="planrow[^"]*" id="SPL(\d+)">(.*?)</tr>', raw, re.S):
                tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
                if len(tds) < 16:
                    continue
                name = re.search(r'title="<strong><div>\d{8}\s*-\s*(.*?)</div>', tds[2], re.S)
                code = re.search(r"\d{8}", _clean(tds[2]))
                flags = [bool(re.search(r"mark_1", c)) for c in tds[9:13]]
                rows.append({"line": _clean(tds[0]).rstrip("."), "line_id": int(line_id),
                             "cpv": {"code": code.group(0) if code else "",
                                     "name": _clean(name.group(1)) if name else ""},
                             "cpv_detailed": re.findall(r"\d{8}", _clean(tds[3])),
                             "estimated_value": _amount(tds[4]), "method": _clean(tds[5]),
                             "quarters": _clean(tds[6]).replace(" ,", ","), "basis": _clean(tds[7]),
                             "funding": _clean(tds[8]), "price_list": flags[0], "two_stage": flags[1],
                             "alternative": flags[2], "joint": flags[3], "comment": _clean(tds[13]),
                             "recorded_at": _date_only(tds[14]), "edited_at": _date_only(tds[15])})
            out["lines"] = rows
            out["total_lines"] = len(rows)
            out["note"] = "who entered / edited a line is omitted (personal data)"
            out["url"] = f"{self.BASE}/?lang=ge"
            out["title"] = f"{out['number']} — {out['procuring_entity']}"
            out["warning"] = WARNING
            return out
        return self._cached(("plan", pid), run)

    # ═════════ T13 market research (MRS) ═════════
    def search_market_research(self, number: str = "", procedure: int = 1, procuring_entity: str = "", status=None,
                               cpv: str = "", cpv_division: str = "", date_type: str = "registration",
                               date_from: str = "", date_to: str = "", page: int = 1) -> dict:
        """Market-research notices (MRS) of the e-procurement system, newest first, 5 per page.
        procedure: 1 simplified purchase, 2 electronic procurement, 3 other (the site needs one)."""
        bad = _page_ok(page)
        if bad:
            return _err(bad)
        pr, e1 = self._code(procedure or 1, self.MRS_PROCEDURES, "procedure")
        st, e2 = self._code(status, self.MRS_STATUSES, "status")
        dt = self.DATE_TYPES.get(str(date_type or "registration").lower())
        e3 = "" if dt else f"date_type must be one of {list(self.DATE_TYPES)}"
        d_from, d_till, e4 = _period(date_from, date_to, end_exclusive=True)
        for e in (e1, e2, e3, e4):
            if e:
                return _err(e)
        form = {"action": "search_qep", "search": "yez", "qep_amount_from": "", "qep_amount_to": "",
                "qep_reg_no": re.sub(r"\s+", "", str(number or "")).upper(), "qep_app_type": pr, "qep_shems_id": 0,
                "org_f": "", "qep_status": st, "qep_basecode": 0, "qep_codes": self._cpv_list(cpv),
                "qep_date_type": dt, "qep_date_from": d_from, "qep_date_till": d_till}
        resolved = {}
        if procuring_entity:
            org, err = self._resolve(procuring_entity, "procuring_entity")
            if err:
                return err
            form["qep_shems_id"], form["org_f"], resolved["procuring_entity"] = org["org_id"], org["name"] or "x", org
        if cpv_division:
            oid, err = self._cpv_division(cpv_division, "qep_basecode")
            if err:
                return _err(err)
            form["qep_basecode"] = oid
        key = ("mrs", tuple(sorted((k, str(v)) for k, v in form.items())), page)

        def run():
            raw, total, pages, err = self._search("library/qep/qep_controller.php", form, "search_qep", "page", page,
                                                  "market research search")
            if err:
                return err
            items = []
            for qid, body in re.findall(r'<tr id="A\d+"[^>]*ShowQep\((\d+)\)[^>]*>(.*?)</tr>', raw or "", re.S):
                it = self._item(id=int(qid),
                                url=f"{self.BASE}/library/qep/qep_controller.php?action=qep_main&qep_id={qid}")
                ls = _lines(body)
                it["status"] = ls[0] if ls else ""
                it["procedure"] = ls[1] if len(ls) > 1 else ""
                for line in ls:
                    k, _, v = line.partition(":")
                    v = v.strip()
                    if k == "განცხადების ნომერი":
                        it["number"] = v
                    elif k == "შესყიდვის გამოცხადების თარიღი":
                        it["announced"] = _iso(v)
                    elif k == "წინადადებების მიღების ვადა":
                        it["bid_deadline"] = _iso(v)
                    elif k == "შემსყიდველი":
                        it["procuring_entity"] = v
                    elif k == "შესყიდვის კატეგორია" and v:
                        it["cpv"] = _cpv(v)
                it["title"] = f"{it.get('number', qid)} — {it.get('procuring_entity', '')}"
                items.append(it)
            return self._result(items, total, pages, page, self.PAGE_SIZES["market_research"], resolved=resolved)
        return self._cached(key, run)

    def market_research(self, qep_id) -> dict:
        """One market-research notice: procedure, dates, status, entity, object description, value,
        delivery term, CPV, attached files."""
        try:
            qid = int(str(qep_id).strip())
        except (TypeError, ValueError):
            return _err("qep_id must be the integer id from procurement_market_research_search")

        def run():
            raw, err = self._call("library/qep/qep_controller.php", params={"action": "qep_main", "qep_id": qid},
                                  what="market research notice")
            if err:
                return err
            raw = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
            fields = {lbl: val for lbl, val, _ in _pairs(raw)}
            if not fields.get("რეგისტრაციის ნომერი"):
                return _err(f"market research notice {qid} not found", "not_found", id=qid)
            m = re.search(r"ShowProfile\((\d+)\)", raw)
            cpvs = [_cpv(l) for l in _lines(raw) if re.match(r"\d{8} - ", l)]
            out = self._item(id=qid, number=fields.get("რეგისტრაციის ნომერი"),
                             url=f"{self.BASE}/library/qep/qep_controller.php?action=qep_main&qep_id={qid}",
                             procedure=fields.get("შესყიდვის პროცედურა"),
                             registered_at=_iso(fields.get("რეგისტრაციის თარიღი", "")),
                             bids_open=_iso(fields.get("წინადადებების მიღება იწყება", "")),
                             bids_close=_iso(re.sub(r"\s+", " ", fields.get("წინადადებების მიღება მთავრდება", ""))),
                             status=fields.get("განცხადების სტატუსი"),
                             procuring_entity=fields.get("შემსყიდველი"),
                             procuring_entity_org_id=int(m.group(1)) if m else None,
                             description=fields.get("შესყიდვის ობიექტის აღწერა"),
                             value=_amount(fields.get("შესყიდვის ღირებულება")),
                             delivery_term=fields.get("მოწოდების ვადა"), fiscal_year=fields.get("საფინანსო წელი"),
                             cpv_division=cpvs[0] if cpvs else None, cpv_codes=cpvs[1:],
                             files=[{"name": _clean(n), "url": f"{self.BASE}/" + _html_lib.unescape(h)}
                                    for h, n in re.findall(r'href="(library/files\.php\?[^"]+)"[^>]*>(.*?)</a>', raw, re.S)])
            out["title"] = f"{out['number']} — {out.get('procuring_entity') or ''}"
            out["warning"] = WARNING
            return out
        return self._cached(("mrs", qid), run)

    # ═════════ T14 organisations ═════════
    def find_organizations(self, query: str, role: str = "supplier") -> dict:
        """Name (>= 3 chars) or 9/11-digit code → organisations registered in the e-procurement system
        (org_id for every other filter, name, code). role: supplier | procuring_entity."""
        q = (query or "").strip()
        if len(q) < 3:
            return _err("query must have at least 3 characters")
        r = {"supplier": 1, "procuring_entity": 3}.get(str(role or "").lower())
        if not r:
            return _err("role must be 'supplier' or 'procuring_entity'")

        def run():
            orgs, err = self._orgs(q, r)
            if err:
                return err
            name_search = not re.fullmatch(r"\d{9}|\d{11}", q)
            for o in orgs:
                o["match"] = "name_only" if name_search else ("id_confirmed" if o["code"] == q else "name_only")
                if len(o["code"]) == 11:
                    o["kind"] = "natural_person_or_ie"
            out = {"source": self.BODY, "query": q, "role": role, "total": len(orgs), "items": orgs,
                   "truncated": len(orgs) >= 50,
                   "note": "the site's autocomplete returns at most 50 names; refine the query when truncated",
                   "source_url": f"{self.BASE}/?lang=ge", "warning": WARNING}
            if name_search:
                out["identity_warning"] = NAME_MATCH_WARNING
            return out
        return self._cached(("orgs", q, r), run)

    _PROFILE_DROP = ("ტელეფონი", "ფაქსი", "ელ-ფოსტა", "საკონტაქტო პირები", "მობილური")

    def org_profile(self, org_id) -> dict:
        """Profile of an organisation (supplier or procuring entity): legal form, name, code, country,
        city, address, website, registered CPV areas. Phones, e-mails and contact persons are dropped."""
        try:
            oid = int(str(org_id).replace("id:", "").strip())
        except (TypeError, ValueError):
            return _err("org_id must be the integer org_id (procurement_org_find)")

        def run():
            raw, err = self._call("library/controller.php", params={"action": "profile", "org_id": oid, "isdialog": 1},
                                  what="organisation profile")
            if err:
                return err
            tables = re.findall(r"<table[^>]*>(.*?)</table>", raw, re.S)
            if not tables:
                return _err(f"organisation {oid} not found", "not_found", id=oid)
            out = self._item(id=oid)
            first = _pairs(tables[0])
            if not first:
                return _err(f"organisation {oid} not found", "not_found", id=oid)
            role_lbl, role_val, role_html = first[0]
            form = re.search(r"<label>(.*?)</label>", role_html, re.S)
            name = re.search(r"<strong>(.*?)</strong>", role_html, re.S)
            out["role"] = role_lbl
            out["legal_form"] = _clean(form.group(1)) if form else ""
            out["name"] = _clean(name.group(1)) if name else role_val
            keep = {"საიდენტიფიკაციო კოდი": "code", "ქვეყანა": "country", "ქალაქი/დაბა/სოფელი": "city",
                    "მისამართი": "address", "ვებ-გვერდი": "website"}
            for lbl, val, _ in first[1:]:
                if lbl in self._PROFILE_DROP:
                    continue
                k = keep.get(lbl)
                if k:
                    out[k] = "" if (k == "website" and val.strip() in ("http://", "https://")) else val
                else:
                    out.setdefault("other_fields", {})[lbl] = val
            if len(out.get("code", "")) == 11:
                out["kind"] = "natural_person_or_ie"
                out.pop("address", None)
            out["cpv_areas"] = [_cpv(l) for l in _lines(raw) if re.match(r"\d{8} - ", l)]
            out["url"] = f"{self.BASE}/?lang=ge"
            out["title"] = out["name"]
            out["note"] = "phones, e-mails and contact persons are omitted (personal data)"
            out["warning"] = WARNING
            return out
        return self._cached(("profile", oid), run)

    # ═════════ T15 classifiers ═════════
    def cpv_search(self, query: str) -> dict:
        """CPV codes by a word (Georgian, >= 3 chars): code, name, level, leaf."""
        q = (query or "").strip()
        if len(q) < 3 or q.isdigit():
            return _err("query must be a word of at least 3 characters (the site's CPV search ignores numbers)")

        def run():
            raw, err = self._call("library/cpv/cpv_search.php", params={"q": q, "limit": 50}, what="CPV search")
            if err:
                return err
            items = []
            for line in raw.splitlines():
                p = line.split("|")
                if len(p) >= 7 and re.fullmatch(r"\d{8}", p[0].strip()):
                    items.append({"code": p[0].strip(), "name": _clean(p[1]), "level": int(p[5]) if p[5].isdigit() else None,
                                  "leaf": p[6].strip() == "1"})
            return {"source": self.BODY, "query": q, "total": len(items), "items": items,
                    "truncated": len(items) >= 50, "source_url": f"{self.BASE}/?lang=ge"}
        return self._cached(("cpv", q), run)

    _DIALOGS = {"cmr": "ssp", "con": "con", "smp": "smp", "plans": "splan"}

    def classifiers(self, module: str = "tenders") -> dict:
        """Option lists of a search form: tenders (incl. market research), cmr, con, smp, plans →
        {field: [{value, label}]} and the CPV divisions (8-digit code + label) usable as cpv_division."""
        m = str(module or "tenders").lower()
        if m not in ("tenders", "market_research") and m not in self._DIALOGS:
            return _err(f"module must be one of {['tenders', 'market_research', *self._DIALOGS]}")

        def run():
            if m in ("tenders", "market_research"):
                err = self._session()
                if err:
                    return err
                raw = self._home
                fid = "search_frm" if m == "tenders" else "qep_search_frm"
                i = raw.find(f'id="{fid}"')
                raw = raw[i:raw.find("</form>", i)] if i >= 0 else ""
            else:
                raw, err = self._call("library/controller.php", params={"action": self._DIALOGS[m], "org_id": 0},
                                      what=f"{m} form")
                if err:
                    return err
            fields, divisions = {}, []
            for name, body in re.findall(r'<select[^>]*name="([^"]+)"[^>]*>(.*?)</select>', raw, re.S):
                opts = [{"value": v, "label": _clean(lbl)} for v, lbl in
                        re.findall(r'<option[^>]*value="([^"]*)"[^>]*>(.*?)</option>', body, re.S) if v not in ("", "0")]
                if name.endswith("basecode"):
                    divisions = [{"cpv_division": o["label"][:8], "label": o["label"][11:].strip()}
                                 for o in opts if re.match(r"\d{8}", o["label"])]
                    continue
                fields[name] = opts
            if not fields:
                return _err(f"{m} form not found (layout change?)", "layout_changed")
            return {"source": self.BODY, "module": m, "fields": fields, "cpv_divisions": divisions,
                    "note": "pass the 'value' codes to the search tools; cpv_division takes the 8-digit code"}
        return self._cached(("classifiers", m), run)

    # ═════════ T16 latest events ═════════
    def latest_events(self) -> dict:
        """The last 5 tender status changes (system-wide)."""
        def run():
            raw, err = self._call("library/controller.php", params={"action": "lastevents"}, what="latest events")
            if err:
                return err
            events = []
            for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", raw, re.S):
                ls = _lines(tr)
                if len(ls) < 2:
                    continue
                m = re.match(r"(.*?)\s+(\d{2}\.\d{2}\.\d{4} \d{2}:\d{2})$", ls[0])
                ev = {"status": m.group(1) if m else ls[0], "at": _iso(m.group(2)) if m else "", "number": ls[1]}
                for l in ls[2:]:
                    k, _, v = l.partition(":")
                    if k == "შემსყიდველი":
                        ev["procuring_entity"] = v.strip()
                    elif k == "კატეგორია":
                        ev["cpv"] = v.strip()
                go = re.search(r"ShowApp\((\d+)", tr)
                if go:
                    ev["id"] = int(go.group(1))
                    ev["url"] = f"{self.BASE}/?go={go.group(1)}&lang=ge"
                events.append(ev)
            return {"source": self.BODY, "events": events, "source_url": f"{self.BASE}/?lang=ge"}
        return run()


# ══════════════════════════════════════════════════════════════
#  live test (real internet, paced)
# ══════════════════════════════════════════════════════════════

def _live() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    fails = []

    def check(label, res, cond):
        ok = isinstance(res, dict) and "error" not in res and cond(res)
        print(("CHECK OK  " if ok else "CHECK FAIL ") + label + ("" if ok else f" → {str(res)[:300]}"))
        if not ok:
            fails.append(label)

    site = ProcurementAgencySiteAPI()
    check("site news", site.news(), lambda r: r["items"] and r["total_pages"] > 100)
    r = site.market_research_notices(query="ბაზრის")
    check("site market research q", r, lambda r: r["items"])
    if r.get("items"):
        check("site entry", site.entry(r["items"][0]["url"]), lambda r: r["text"])
    check("site guidance legal_acts", site.guidance("legal_acts"), lambda r: r["total"] > 20)
    check("site guidance manuals", site.guidance("manuals"), lambda r: r["total"] > 5)
    drc = DrcSiteAPI()
    check("drc library acts", drc.library("legal_acts"), lambda r: r["items"])
    p = drc.posts()
    check("drc posts", p, lambda r: r["items"])
    if p.get("items"):
        check("drc post", drc.post(p["items"][0]["url"]), lambda r: r["text"])
    cpp = ConstructionPricesAPI()
    c = cpp.catalogue()
    check("cpp catalogue", c, lambda r: r["tables"])
    check("cpp search", cpp.search("ბეტონი"), lambda r: r["items"])
    if c.get("tables"):
        check("cpp table", cpp.table(c["tables"][0]["table_id"]), lambda r: r["rows"])
    ep = EProcurementAPI()
    t = ep.search_tenders(number="NAT260011413")
    check("tenders by number", t, lambda r: r["total"] == 1 and r["items"][0]["id"] == 688812)
    check("tender card", ep.tender(688812), lambda r: r["number"] == "NAT260011413")
    check("tender bids", ep.tender_bids(688812), lambda r: r["bids"])
    check("tender contract", ep.tender_contract(688812), lambda r: r["contracts"] and r["payments"]["paid_amount"])
    check("cmr by supplier code", ep.search_cmr(supplier="416341202"), lambda r: r["total"] > 0)
    check("smp refused", ep.search_smp(status=100), lambda r: r["total"] > 0)
    check("org find", ep.find_organizations("416341202"), lambda r: r["items"])
    print("FAILED: " + ", ".join(fails) if fails else "ALL LIVE CHECKS PASSED")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(_live())
