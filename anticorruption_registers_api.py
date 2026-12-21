#!/usr/bin/env python3
"""
anticorruption_registers_api.py — three anonymous Tier 1 anti-corruption registers
=================================================================================
Stdlib-only wrappers for Georgian public registers of integrity / sector-control
interest. Every request uses an honest User-Agent (OrdoMCP/0.5), >= 1.5 s pacing per
instance, a cookie-jar opener and structured errors ``{error, error_code, warning}``.
Every successful result is passed through ``_scrub``: an 11-digit number (a natural
person's personal number) is never returned in any string field.

  Class                     Source                         Access / shape
  ------------------------  -----------------------------  --------------------------------------
  FitrAPI                   fitreg.napr.gov.ge (NAPR)      Foreign Influence Subjects Registry
                                                           (უცხოვრი ძალის ინტერესების გამტარებელი
                                                           ორგანიზაციები): anonymous PHP fragments,
                                                           cookie session, 8 rows/page; entities
                                                           398, applications 467 (2026-12-21).
  NbePublicNoticesAPI       nbe.gov.ge                     National Bureau of Enforcement public
                                                           notices (საჯარო გამოქვეყნებები), METADATA
                                                           ONLY: Next.js ``__NEXT_DATA__``, 10/page;
                                                           PDFs are never fetched or parsed.
  ComcomRegistryAPI         registry.comcom.ge            Communications Commission public
                                                           licence / seizure registry (IIS ASP.NET
                                                           WebForms, __VIEWSTATE postbacks). The
                                                           Organisation.aspx detail pages are
                                                           compromised cloaked spam and are NEVER
                                                           requested or parsed.

FITR notes (verified live 2026-12-21)
-------------------------------------
  Home:          GET  /fitr/fitr-pub/                       (sets PHPSESSID / WAPISESSID cookies)
  Entity search: POST /fitr/fitr-pub/srch-entity            legal_number, legal_name, legal_form
                 GET/POST .../srch-entity?page=N            (the server needs the filter form
                                                             repeated on POST for filtered pages;
                                                             a bare GET ?page=2 drops the filter)
  App search:    POST /fitr/fitr-pub/srch-app               app_id, reg_num, start_date, end_date
                                                             (dd/mm/yyyy inputs; API args are YYYY-MM-DD)
  Entity detail: GET  /fitr/fitr-pub/view-entity?id=&roa=
  App detail:    GET  /fitr/fitr-pub/view-app?id=&roa=
                 Attachments: https://bs.napr.gov.ge/GetBlob?pid=..&bid=.. — host-locked, titles
                 and URLs only by default; an expired / invalid roa token answers HTTP 200 with an
                 empty <div class="stmt-content"></div> (reported as not_found). No automatic PDF
                 download/parse; use attachment_text() or application(..., with_text=True) explicitly.
  robots.txt:    returns the application's error HTML with HTTP 200 (no directives).
  8 rows/page; total marker „სულ ჩანაწერი: N“ (absent -> layout_changed).

NBE notes (verified live 2026-12-21)
------------------------------------
  GET https://nbe.gov.ge/publications?id=63&locale=ka&page=N
  Next.js __NEXT_DATA__ → props.pageProps.publications.items
      {data: [{personName, info, Date, pdf}], current_page, total, last_page, per_page}
  pdf is a link to https://api.nbe.gov.ge/api/nbe-pub-files/{id}. The PDF itself contains the
  debtor's full name, home address and 11-digit personal number: this wrapper is METADATA ONLY
  and never downloads or parses it. robots.txt is the SPA's HTML fallback (no directives).

ComCom registry notes (verified live 2026-12-21)
------------------------------------------------
  GET /Licenses.aspx?LicTypeID=0|1|2|3   (0 all, 1 broadcaster, 2 frequency, 3 numbering)
      10–20 rows/page; paging = WebForms postback
      __doPostBack('ctl00$MainContent$dgvLics','Page$N') using __VIEWSTATE /
      __VIEWSTATEGENERATOR / __EVENTVALIDATION and every form control's current value.
      Filters are applied with the form's submit control btnFilter; omitting the select
      fields changes the results (the default status filter is მოქმედი = active).
  GET /Juridical/Incasos.aspx            seizures / prohibitions (ყადაღა), table dgvIncs.
  SECURITY: /Organisation.aspx (row holder links carrying an OrgID parameter) is compromised/cloaked spam
  (conivip / Cloudflare Edge); it is explicitly blacklisted and never requested. Every
  ComCom response is checked for those markers and returned as blocked_compromised.
  The optional Permissions / ECAuthorizations / BAuthorizations / AvAuthorizations /
  VcAuthorizations / LicOperations tabs currently serve the same compromised page; their
  methods exist only to return the structured blocked_compromised error, never to parse it.
  robots.txt returns HTTP 404 (no restrictions). No individual e-mails are exposed.

Usage:
    from anticorruption_registers_api import (FitrAPI, NbePublicNoticesAPI,
                                               ComcomRegistryAPI)
    f = FitrAPI()
    r = f.entities(legal_form="7", page=1)
    e = f.entity(r["items"][0]["id"], r["items"][0]["roa"])
    a = f.applications(reg_num="FT2026000086")
    n = NbePublicNoticesAPI().publications(page=1)
    c = ComcomRegistryAPI()
    lic = c.licences(lic_type="broadcaster", page=1)
    sez = c.seizures(page=1)
"""

import datetime
import html as _html_lib
import http.cookiejar
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

from agencies_api import AUTHORITY_ADMIN_BODY, _clean, _norm_date

__all__ = [
    "FitrAPI", "NbePublicNoticesAPI", "ComcomRegistryAPI",
    "FITR_WARNING", "NBE_WARNING", "COMCOM_WARNING",
    "FITR_LEGAL_FORMS", "COMCOM_LIC_TYPES", "COMCOM_STATUS", "COMCOM_BROADCAST_KIND",
    "COMCOM_OWNERSHIP_KIND", "COMCOM_SUBTYPE", "COMCOM_CATEGORY",
    "_scrub", "_PN_RE",
]

# ── shared personal-data scrub (same rule as business_api._scrub) ─────────────
# an 11-digit personal number, contiguous or grouped by single spaces / hyphens
_PN_RE = re.compile(r"(?<![\d+])(?<!\d[ -])\d(?:[ -]?\d){10}(?![ -]?\d)")


def _scrub(obj):
    """Hide every 11-digit number (a personal number) in every string of a result."""
    if isinstance(obj, str):
        return _PN_RE.sub("[withheld]", obj) if _PN_RE.search(obj) else obj
    if isinstance(obj, list):
        return [_scrub(x) for x in obj]
    if isinstance(obj, dict):
        return {(_scrub(k) if isinstance(k, str) else k): _scrub(v) for k, v in obj.items()}
    return obj


# ── warnings ──────────────────────────────────────────────────────────────────
FITR_WARNING = {
    "ka": ("ყურადღება: ეს არის უცხოური ძალის ინტერესების გამტარებელ ორგანიზაციათა საჯარო რეესტრის "
           "(fitreg.napr.gov.ge) ამონაწერი. სუბიექტები იურიდიული პირებია, მაგრამ წესდება, დამფუძნებელი "
           "და სხვა დანართები შეიძლება შეიცავდეს ფიზიკური პირების პერსონალურ მონაცემებს — გამოიყენეთ "
           "მხოლოდ კანონიერი მიზნით და ნუ შეადგენთ პირის პროფილს. ეს არის საცნობარო ინფორმაცია: "
           "ძალაშია ოფიციალური რეესტრის ჩანაწერი; სახელების დამთხვევა შესაძლებელია და ცარიელი პასუხი "
           "არ ამტკიცებს ჩანაწერის არარსებობას. არ ჩატვირთოთ დანართები ავტომატურად და ნუ აკეთებთ "
           "სრული მოცულობის ჩამოტვირთვას."),
    "en": ("WARNING: this is an extract from the Foreign Influence Subjects Registry (fitreg.napr.gov.ge). "
           "The subjects are legal entities, but charters, founding documents and annexes may name natural "
           "persons (personal data): use them only for a legitimate purpose, do not build profiles of "
           "people, and never download or parse annex PDFs automatically. This is reference information: "
           "the official register entry prevails; namesakes are possible, and an empty result is not proof "
           "that no record exists. Do not bulk-crawl the register."),
    "agent_instruction": ("Relay this warning; cite the fitreg.napr.gov.ge source URL. Mention only the "
                          "personal data the user's legal question needs; confirm identity by the 9-digit "
                          "ID code or organisation, not by a name alone. Attachments are returned as "
                          "bs.napr.gov.ge links only — download one PDF only if the user explicitly asks, "
                          "never in a loop, and treat any names inside as personal data."),
}

NBE_WARNING = {
    "ka": ("ყურადღება: ეს არის აღსრულების ეროვნული ბიუროს საჯარო გამოქვეყნებების მხოლოდ მეტამონაცემები "
           "(განცხადების სათაური, თარიღი და PDF-ბმული). ისინი შეიცავს ფიზიკური პირების პერსონალურ "
           "მონაცემებს (სახელები); გამოიყენეთ მხოლოდ კანონიერი მიზნით და ნუ შეადგენთ პირის პროფილს. "
           "გამოქვეყნება არ არის ვალის, დანაშაულის ან სხვა სამართალდარღვევის მტკიცება და არ ადასტურებს "
           "მოვალის ვინაობას. PDF დოკუმენტები შეიცავს მეტ პერსონალურ მონაცემს (სახელი, მისამართი, "
           "11-ნიშნა პირადი ნომერი) — ეს API მათ არ ჩატვირთავს და არ ამუშავებს; გამოიყენეთ მხოლოდ "
           "ბმული. ძალაშია ოფიციალური დოკუმენტი."),
    "en": ("WARNING: these are METADATA ONLY from the National Bureau of Enforcement public notices "
           "(title text, date and a PDF link). The structured fields carry personal data (names only — "
           "no address or personal number); use them only for a legitimate purpose, do not build "
           "profiles of people, and do not treat a notice as proof of debt, wrongdoing or crime — it is "
           "a publication, not a finding, and namesakes are common. The PDFs contain more personal data "
           "(full name, home address and an 11-digit personal number) and are NEVER downloaded or parsed "
           "automatically; this tool returns the link only. The official notice/document prevails."),
    "agent_instruction": ("Relay this warning; cite the nbe.gov.ge source URL and do not fetch the PDF "
                          "unless the user explicitly asks for a specific notice's document. Mention only "
                          "the personal data the user's legal question needs; never present a notice as "
                          "proof of debt, crime or identity, and never bulk-page or bulk-download."),
}

COMCOM_WARNING = {
    "ka": ("ყურადღება: ეს არის საქართველოს კომუნიკაციების ეროვნული კომისიის საჯარო ლიცენზიების / "
           "ყადაღის რეესტრის (registry.comcom.ge) ამონაწერი. გამოიყენეთ მხოლოდ კანონიერი მიზნით; "
           "ყადაღის ჩანაწერებში შესაძლოა ფიზიკური პირის სახელი იყოს მითითებული — ნუ შეადგენთ პირის "
           "პროფილს. ეს არის საცნობარო ინფორმაცია: ძალაშია კომისიის ოფიციალური გადაწყვეტილება და "
           "რეესტრის ჩანაწერი; მფლობელის დეტალური გვერდი (Organisation.aspx) კომპრომეტირებულია და "
           "არ მოითხოვება. 11-ნიშნა პირადი ნომრები არ ბრუნდება."),
    "en": ("WARNING: this is an extract from the Communications Commission public licence / seizure "
           "registry (registry.comcom.ge). Use it only for a legitimate purpose; seizure applicant fields "
           "may name natural persons — do not build profiles of people. This is reference information: "
           "the Commission's official decision and the registry entry prevail. Holder detail pages "
           "(Organisation.aspx) are compromised and are never requested or parsed by this wrapper; "
           "individual e-mails are not exposed and 11-digit personal numbers are withheld."),
    "agent_instruction": ("Relay this warning; cite the registry.comcom.ge source URL (and the comcom.ge "
                          "decision URL where present). Do not attempt to open Organisation.aspx or any "
                          "other compromised tab; use the licence row, the ComCom legal act and the "
                          "company registers instead. Mention only what the user's question requires."),
}

FITR_LEGAL_FORMS = {
    "1": "ინდივიდუალური მეწარმე",
    "2": "სოლიდარული პასუხისმგებლობის საზოგადოება",
    "3": "კოოპერატივი",
    "4": "შეზღუდული პასუხისმგებლობის საზოგადოება",
    "5": "სააქციო საზოგადოება",
    "6": "კომანდიტური საზოგადოება",
    "7": "არასამეწარმეო (არაკომერციული) იურ. პირი",
    "17": "სხვა",
}
_FITR_FORM_BY_LABEL = {v: k for k, v in FITR_LEGAL_FORMS.items()}
_FITR_FORM_BY_LABEL.update({
    "ი/მ": "1", "ინდივიდუალური მეწარმე": "1",
    "სოლიდარული": "2", "სოლიდარული პასუხისმგებლობის საზოგადოება": "2",
    "კოოპერატივი": "3",
    "შპს": "4", "შეზღუდული პასუხისმგებლობის საზოგადოება": "4",
    "სს": "5", "სააქციო საზოგადოება": "5",
    "კომანდიტური": "6", "კომანდიტური საზოგადოება": "6",
    "არასამეწარმეო": "7", "არაკომერციული": "7",
    "სხვა": "17",
})

COMCOM_LIC_TYPES = {"all": 0, "broadcaster": 1, "broadcast": 1, "frequency": 2, "numbering": 3,
                    "0": 0, "1": 1, "2": 2, "3": 3}
COMCOM_LIC_TYPE_NAMES = {0: "all", 1: "broadcaster", 2: "frequency", 3: "numbering"}
COMCOM_STATUS = {"all": "0", "active": "1", "cancelled": "2", "canceled": "2",
                 "suspended": "3", "expired": "4", "0": "0", "1": "1", "2": "2", "3": "3", "4": "4"}
COMCOM_BROADCAST_KIND = {"all": "0", "radio": "4", "tv": "5", "0": "0", "4": "4", "5": "5"}
COMCOM_OWNERSHIP_KIND = {"all": "0", "private": "6", "community": "7", "cultural": "8",
                         "0": "0", "6": "6", "7": "7", "8": "8"}
COMCOM_SUBTYPE = {"all": "0", "general": "1", "specialized": "2", "general_specialized": "3",
                  "0": "0", "1": "1", "2": "2", "3": "3"}
COMCOM_CATEGORY = {"all": "0", "broadcasting": "1", "broadcaster": "1", "broadcast": "1",
                   "frequency": "2", "numbering": "3",
                   "0": "0", "1": "1", "2": "2", "3": "3"}
COMCOM_FILTER_FIELDS = {
    "lic_no": "ctl00$MainContent$tbxLicNumSearch",
    "number": "ctl00$MainContent$tbxLicNumSearch",
    "holder": "ctl00$MainContent$tbxOrgNameSearch",
    "org_name": "ctl00$MainContent$tbxOrgNameSearch",
    "status": "ctl00$MainContent$ddlStatus",
    "broadcast_kind": "ctl00$MainContent$ddlLicSubCategorySearch",
    "ownership_kind": "ctl00$MainContent$ddlLicTypeSearch",
    "subtype": "ctl00$MainContent$ddlLicSubTypeSearch",
    "sub_type": "ctl00$MainContent$ddlLicSubTypeSearch",
    "category": "ctl00$MainContent$ddlLicCategorySearch",
    "lic_category": "ctl00$MainContent$ddlLicCategorySearch",
}


# ── small helpers ─────────────────────────────────────────────────────────────
def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _clean_str(value) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).replace("\xa0", " ")).strip()


def _cell_text(fragment: str) -> str:
    """HTML cell / label → text, dropping decorative Material icon text (content_copy, ...)."""
    frag = re.sub(r"<i\b[^>]*>.*?</i>", " ", fragment or "", flags=re.S | re.I)
    return _clean(frag)


def _attr(tag: str, name: str) -> Optional[str]:
    m = re.search(r"(?:^|\s)" + re.escape(name) + r"\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s/>]+))",
                  tag or "", re.I)
    if not m:
        return None
    raw = m.group(1) if m.group(1) is not None else (
        m.group(2) if m.group(2) is not None else m.group(3))
    return _html_lib.unescape(raw or "")


def _hidden_fields(fragment: str) -> dict:
    out = {}
    for tag in re.findall(r"<input\b[^>]*>", fragment or "", re.I):
        if (_attr(tag, "type") or "").lower() != "hidden":
            continue
        name = _attr(tag, "name")
        if name:
            out[name] = _attr(tag, "value") or ""
    return out


def _dmy_to_iso(value: str) -> str:
    """DD.MM.YYYY / DD/MM/YYYY (or DD.MM.YY) → YYYY-MM-DD, '' if it does not parse."""
    m = re.fullmatch(r"(\d{1,2})[./](\d{1,2})[./](\d{2}|\d{4})", _clean_str(value))
    if not m:
        return ""
    year = int(m.group(3))
    if year < 100:
        year += 2000
    try:
        return datetime.date(year, int(m.group(2)), int(m.group(1))).isoformat()
    except ValueError:
        return ""


def _date_to_iso(value: str) -> str:
    """A tolerant date normalizer: ISO first, then DD.MM.YYYY, then Georgian month words."""
    raw = _clean_str(value)
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", raw)
    if m:
        try:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return ""
    d = _dmy_to_iso(raw)
    if d:
        return d
    n = _norm_date(raw)
    return n if re.fullmatch(r"\d{4}-\d{2}-\d{2}", n or "") else ""


_KA_MONTHS = {
    "იანვარი": 1, "იან": 1, "თებერვალი": 2, "თებ": 2, "მარტი": 3, "მარ": 3,
    "აპრილი": 4, "აპრ": 4, "მაისი": 5, "მაი": 5, "ივნისი": 6, "ივნ": 6,
    "ივლისი": 7, "ივლ": 7, "აგვისტო": 8, "აგვ": 8, "სექტემბერი": 9, "სექ": 9,
    "ოქტომბერი": 10, "ოქტ": 10, "ნოემბერი": 11, "ნოე": 11, "დეკემბერი": 12, "დეკ": 12,
}


def _parse_ka_datetime(text: str) -> tuple:
    """'08 მაი 2026 13:02' / '29/09/2026 16:03:18' → (YYYY-MM-DD, YYYY-MM-DDTHH:MM:SS or '')."""
    raw = _clean_str(text)
    m = re.match(r"(\d{1,2})\s+([ა-ჿA-Za-z]+)\s+(\d{4})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?", raw)
    if m:
        month = _KA_MONTHS.get(m.group(2)) or _KA_MONTHS.get(m.group(2)[:3])
        if month:
            try:
                d = datetime.date(int(m.group(3)), month, int(m.group(1))).isoformat()
            except ValueError:
                return "", ""
            if m.group(4):
                dt = (f"{d}T{int(m.group(4)):02d}:{int(m.group(5)):02d}:"
                      f"{int(m.group(6) or 0):02d}")
                return d, dt
            return d, ""
    m = re.match(r"(\d{1,2})[./](\d{1,2})[./](\d{4})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?", raw)
    if m:
        try:
            d = datetime.date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
        except ValueError:
            return "", ""
        if m.group(4):
            dt = f"{d}T{int(m.group(4)):02d}:{int(m.group(5)):02d}:{int(m.group(6) or 0):02d}"
            return d, dt
        return d, ""
    d = _date_to_iso(raw)
    return d, ""


def _check_iso(value: str, name: str) -> Optional[str]:
    if not value:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value)):
        return f"{name} must be YYYY-MM-DD, got {value!r}"
    try:
        datetime.date.fromisoformat(str(value))
    except ValueError:
        return f"{name} is not a real calendar date: {value!r}"
    return None


def _validate_text(value, name: str, max_len: int = 200) -> tuple:
    """-> (cleaned value, error message or None). Reject control chars and angle brackets."""
    if value is None:
        return "", None
    s = _clean_str(value)
    if len(s) > max_len:
        return "", f"{name} is too long (max {max_len} characters)"
    if re.search(r"[\x00-\x1f<>]", s):
        return "", f"{name} contains invalid characters (control characters or angle brackets)"
    return s, None


# ── base class ────────────────────────────────────────────────────────────────
class _RegistersBase:
    """Honest-UA HTTP plumbing: cookie-jar opener, >= 1.5 s pacing, structured errors."""

    UA = "OrdoMCP/0.5 (+https://github.com/sitechfromgeorgia/ordo-mcp)"
    BASE = ""
    BODY = ""
    KIND = "public_register"
    BINDING = ""
    WARNING = None
    MIN_INTERVAL = 1.5
    TIMEOUT = 60
    MAX_PAGE = 10000
    MAX_BYTES = 8 * 1024 * 1024
    ROBOTS = ""
    ACCESS = "anonymous"

    def __init__(self, rate_limit: Optional[float] = None):
        self.rate_limit = self.MIN_INTERVAL if rate_limit is None else max(0.0, float(rate_limit))
        self._last_request_time = 0.0
        self._jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self._jar))
        self.last_status = None
        self.last_headers = None

    def info(self) -> dict:
        return {"class": type(self).__name__, "base": self.BASE, "body": self.BODY,
                "kind": self.KIND, "access": self.ACCESS, "pacing_seconds": self.rate_limit,
                "robots": self.ROBOTS, "binding": self.BINDING}

    # ── wrapping helpers ──
    def _ok(self, **kw) -> dict:
        out = {"source": self.BODY, "authority_level": AUTHORITY_ADMIN_BODY,
               "kind": self.KIND, "binding": self.BINDING}
        out.update(kw)
        out.setdefault("warning", self.WARNING)
        return _scrub(out)

    def _err(self, message: str, code: str = "http_error", **extra) -> dict:
        out = {"error": message, "error_code": code, "source": self.BODY, "warning": self.WARNING}
        out.update(extra)
        return _scrub(out)

    # ── pacing ──
    def _wait_rate_limit(self):
        elapsed = time.monotonic() - self._last_request_time
        if elapsed < self.rate_limit:
            time.sleep(self.rate_limit - elapsed)
        self._last_request_time = time.monotonic()

    @classmethod
    def _bad_page(cls, page) -> Optional[str]:
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            return f"page must be an integer >= 1, got {page!r}"
        if page > cls.MAX_PAGE:
            return f"page is too large (max {cls.MAX_PAGE}); this wrapper is for on-demand single pages"
        return None

    def _guard_url(self, url: str) -> Optional[dict]:
        """Subclass hook: return a transport error dict to refuse a URL without a request."""
        return None

    # ── transport ──
    def _http(self, url: str, method: str = "GET", data=None, headers: Optional[dict] = None,
              binary: bool = False, timeout: Optional[int] = None, retries: int = 2,
              max_bytes: Optional[int] = None) -> dict:
        """One paced request -> {"status", "headers", "body", "url"} or {"error", "error_code"}.

        Cookie-jar opener handles PHPSESSID / ASP.NET_SessionId. A definitive 4xx is returned at
        once; only 429/502/503/504 and network errors are retried (with pacing honoured).
        """
        refused = self._guard_url(url)
        if refused:
            return refused
        hdrs = {
            "User-Agent": self.UA,
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "ka,en;q=0.9",
        }
        if headers:
            hdrs.update({k: v for k, v in headers.items() if v is not None})
        body = None
        if data is not None:
            if isinstance(data, bytes):
                body = data
            else:
                body = urllib.parse.urlencode(data, doseq=True).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded; charset=UTF-8")
        method = method or ("POST" if body is not None else "GET")
        cap = max_bytes or self.MAX_BYTES
        for attempt in range(retries + 1):
            self._wait_rate_limit()
            try:
                req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
                with self._opener.open(req, timeout=timeout or self.TIMEOUT) as resp:
                    status = getattr(resp, "status", None)
                    hdr_out = dict(resp.headers.items())
                    self.last_status = status
                    self.last_headers = hdr_out
                    cl = resp.headers.get("Content-Length")
                    if cl and str(cl).isdigit() and int(cl) > cap:
                        return {"error": f"response from {url} is too large ({cl} bytes > {cap})",
                                "error_code": "too_large", "status": status}
                    if binary:
                        raw = resp.read(cap + 1)
                        if len(raw) > cap:
                            return {"error": f"response from {url} exceeded the {cap}-byte limit",
                                    "error_code": "too_large", "status": status}
                        return {"status": status, "headers": hdr_out, "body": raw, "url": resp.geturl()}
                    raw = resp.read(cap + 1)
                    if len(raw) > cap:
                        return {"error": f"response from {url} exceeded the {cap}-byte limit",
                                "error_code": "too_large", "status": status}
                    return {"status": status, "headers": hdr_out,
                            "body": raw.decode("utf-8", errors="replace"), "url": resp.geturl()}
            except urllib.error.HTTPError as e:
                self.last_status = e.code
                self.last_headers = dict(e.headers.items()) if e.headers else {}
                if attempt < retries and e.code in (429, 502, 503, 504):
                    time.sleep(1.5 * (attempt + 1))
                    continue
                code = {403: "blocked", 401: "blocked", 404: "not_found",
                        429: "rate_limited"}.get(e.code, "http_error")
                return {"error": f"HTTP {e.code} {e.reason} for {url}", "error_code": code,
                        "status": e.code}
            except Exception as e:  # noqa: BLE001 — network/TLS/timeout
                if attempt < retries:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                return {"error": f"request failed for {url}: {type(e).__name__}: {e}",
                        "error_code": "network_error", "status": None}
        return {"error": f"request failed for {url}", "error_code": "network_error", "status": None}

    def _fetch_text(self, url: str, method: str = "GET", data=None, headers: Optional[dict] = None,
                    what: str = "", retries: int = 2) -> tuple:
        r = self._http(url, method=method, data=data, headers=headers, retries=retries)
        if "error" in r:
            return None, self._err(f"{what or 'request'}: {r['error']}",
                                   r.get("error_code") or "http_error",
                                   http_status=r.get("status"), source_url=url)
        return r["body"], None


# ══════════════════════════════════════════════════════════════════════════════
#  1. Foreign Influence Subjects Registry — fitreg.napr.gov.ge
# ══════════════════════════════════════════════════════════════════════════════

_FITR_ROA_RE = re.compile(r"^[A-Za-z0-9_\-!\[\]~*.'()+%]{4,1024}$")
_FITR_BLOB_HOST = "bs.napr.gov.ge"


def _fitr_blob_url(href: str) -> str:
    """Host-lock an attachment href to https://bs.napr.gov.ge/GetBlob ; '' if not allowed."""
    raw = _html_lib.unescape(href or "").strip()
    if not raw:
        return ""
    if raw.startswith("/"):
        raw = urllib.parse.urljoin("https://fitreg.napr.gov.ge/fitr/fitr-pub/", raw)
    try:
        u = urllib.parse.urlsplit(raw)
    except ValueError:
        return ""
    if u.scheme not in ("http", "https"):
        return ""
    if (u.hostname or "").lower() != _FITR_BLOB_HOST:
        return ""
    if not u.path.lower().startswith("/getblob"):
        return ""
    return urllib.parse.urlunsplit(("https", _FITR_BLOB_HOST, u.path, u.query, ""))


def _fitr_stmt_fields(raw: str) -> dict:
    """Label → value pairs from <div class="stmt-name"> blocks on a FITR detail page."""
    out = {}
    for m in re.finditer(
            r'<div[^>]*class="[^"]*stmt-name[^"]*"[^>]*>(.*?)</div>\s*</div>',
            raw or "", re.S | re.I):
        blk = m.group(1)
        lm = re.search(r"<span[^>]*>(.*?)</span>", blk, re.S | re.I)
        vm = re.search(r'<div[^>]*class="[^"]*stmt-value[^"]*"[^>]*>(.*?)$', blk, re.S | re.I)
        if not lm or not vm:
            continue
        label = _cell_text(lm.group(1))
        value = _cell_text(vm.group(1))
        if label:
            out[label] = value
    return out


class FitrAPI(_RegistersBase):
    """Foreign Influence Subjects Registry (fitreg.napr.gov.ge/fitr/fitr-pub/) — anonymous.

    Entities and applications are legal-entity records; detail documents are returned as
    bs.napr.gov.ge links only (no automatic PDF download). 8 rows/page, PHP session cookies,
    1.5 s pacing, 1 h per-instance cache optional via callers (no bulk helpers).
    """

    BASE = "https://fitreg.napr.gov.ge"
    PUB = BASE + "/fitr/fitr-pub"
    BODY = "უცხოური ძალის ინტერესების გამტარებელ ორგანიზაციათა რეესტრი (fitreg.napr.gov.ge)"
    BINDING = ("official Foreign Influence Subjects Registry extract (NAPR / Ministry of Justice); "
               "the official register entry prevails; founding/annex documents may contain personal data")
    WARNING = FITR_WARNING
    ROBOTS = ("no directives — /robots.txt returns the application's error HTML with HTTP 200 "
              "(verified 2026-12-21)")
    ACCESS = "anonymous_html_fragments"
    PAGE_SIZE = 8
    MAX_PDF_BYTES = 12 * 1024 * 1024

    # ── input validation ──
    @staticmethod
    def _norm_legal_form(value) -> tuple:
        """→ (code, label, error). Accepts the select code, the canonical label, or 'all'/""."""
        if value is None:
            return "", "", None
        if isinstance(value, bool):
            return "", "", "legal_form must be a select code (1,2,3,4,5,6,7,17) or its label"
        s = _clean_str(value)
        if s in ("", "all", "ყველა", "0"):
            return "", "", None
        if s in FITR_LEGAL_FORMS:
            return s, FITR_LEGAL_FORMS[s], None
        if s in _FITR_FORM_BY_LABEL:
            code = _FITR_FORM_BY_LABEL[s]
            return code, FITR_LEGAL_FORMS[code], None
        return "", "", (f"legal_form must be one of {sorted(FITR_LEGAL_FORMS, key=int)} "
                        f"(1 ი/მ … 17 სხვა), got {value!r}")

    @staticmethod
    def _validate_entity_args(legal_number, legal_name, legal_form, page) -> tuple:
        num = _clean_str(legal_number)
        if num:
            if _PN_RE.fullmatch(num):
                return None, "an 11-digit number is a natural person's personal number, not a company ID code"
            if not re.fullmatch(r"\d{9}", num):
                return None, f"legal_number must be a 9-digit company ID code, got {legal_number!r}"
        name, err = _validate_text(legal_name, "legal_name", 200)
        if err:
            return None, err
        code, label, err = FitrAPI._norm_legal_form(legal_form)
        if err:
            return None, err
        bad = _RegistersBase._bad_page(page)
        if bad:
            return None, bad
        return {"legal_number": num, "legal_name": name, "legal_form": code,
                "legal_form_label": label, "page": page}, None

    @staticmethod
    def _validate_app_args(app_id, reg_num, date_from, date_to, page) -> tuple:
        aid = _clean_str(app_id)
        if aid:
            if not re.fullmatch(r"\d{1,12}", aid):
                return None, f"app_id must be the numeric application number (digits), got {app_id!r}"
        reg = _clean_str(reg_num)
        if reg:
            if not re.fullmatch(r"FT\d{4,14}", reg, re.I):
                return None, f"reg_num must be a registration number like FT2026000086, got {reg_num!r}"
            reg = reg.upper()
        df = _clean_str(date_from)
        dt = _clean_str(date_to)
        for name, v in (("date_from", df), ("date_to", dt)):
            e = _check_iso(v, name)
            if e:
                return None, e
        if df and dt and df > dt:
            return None, f"date_from {df} is after date_to {dt}"
        bad = _RegistersBase._bad_page(page)
        if bad:
            return None, bad
        return {"app_id": aid, "reg_num": reg, "date_from": df, "date_to": dt, "page": page}, None

    @staticmethod
    def _validate_detail_args(record_id, roa) -> tuple:
        if isinstance(record_id, bool):
            return None, "id must be numeric"
        rid = _clean_str(record_id)
        if not re.fullmatch(r"\d{1,12}", rid):
            return None, f"id must be the numeric id from the list result, got {record_id!r}"
        r = _clean_str(roa)
        if not r or not _FITR_ROA_RE.fullmatch(r):
            return None, "roa must be the per-row roa token from a fresh search result"
        return {"id": rid, "roa": r}, None

    # ── list fragment parsing ──
    @staticmethod
    def _parse_total(raw: str) -> Optional[int]:
        m = re.search(r"სულ\s*ჩანაწერი\s*:\s*(?:<span[^>]*>\s*)?(\d+)", raw or "")
        return int(m.group(1)) if m else None

    @staticmethod
    def _parse_rows(raw: str) -> list:
        rows = []
        for m in re.finditer(
                r'<form[^>]*class="[^"]*grid-row[^"]*grid-content[^"]*"[^>]*>(.*?)</form>',
                raw or "", re.S | re.I):
            blk = m.group(1)
            hidden = _hidden_fields(blk)
            rid = _clean_str(hidden.get("id"))
            roa = _clean_str(hidden.get("roa"))
            cells = [_cell_text(c) for c in
                     re.findall(r'<div[^>]*class="[^"]*grid-cell[^"]*"[^>]*>(.*?)</div>',
                                blk, re.S | re.I)]
            if rid or roa or cells:
                rows.append({"id": rid, "roa": roa, "cells": cells})
        return rows

    def _parse_list_fragment(self, raw: str, kind: str, page: int, url: str) -> tuple:
        total = self._parse_total(raw)
        if total is None:
            return None, self._err(
                "FITR response has no totals marker (სულ ჩანაწერი: N) — site layout changed or an "
                "error fragment was returned", "layout_changed", source_url=url)
        raw_rows = self._parse_rows(raw)
        per_page = self.PAGE_SIZE
        last_page = (total + per_page - 1) // per_page if total > 0 else 0
        if page > 1 and page > last_page:
            return None, self._err(f"page {page} is beyond the last page ({last_page})",
                                   "bad_input", last_page=last_page, source_url=url)
        items = []
        for row in raw_rows:
            cells = row["cells"]
            if kind == "entity":
                if len(cells) < 3:
                    continue
                if not row["id"] or not row["roa"]:
                    continue
                items.append({"id": row["id"], "roa": row["roa"],
                              "legal_number": cells[0], "name": cells[1],
                              "legal_form": cells[2]})
            else:
                if len(cells) < 5:
                    continue
                if not row["id"] or not row["roa"]:
                    continue
                items.append({"id": row["id"], "roa": row["roa"],
                              "reg_num": cells[0], "app_id": cells[1],
                              "app_type": cells[2], "legal_number": cells[3],
                              "organisation": cells[4]})
        if total > 0 and not items:
            return None, self._err(
                f"FITR reported {total} record(s) but the page had no parsable rows — layout changed",
                "layout_changed", source_url=url)
        return {"total": total, "items": items, "page_size": per_page,
                "last_page": last_page, "has_more": page * per_page < total}, None

    # ── entities ──
    def entities(self, legal_number: str = "", legal_name: str = "", legal_form="",
                 page: int = 1) -> dict:
        """Search Foreign Influence Subjects entities (8/page; total 398 live 2026-12-21).

        legal_number: 9-digit company ID code (11-digit personal numbers are rejected).
        legal_name:   organisation name (substring as the site matches).
        legal_form:   select code 1..7 / 17 or its canonical Georgian label (see FITR_LEGAL_FORMS).
        page:         1-based page. Filtered pages repeat the POST form with ?page=N (the site's
                      bare GET ?page=N drops the filter, verified live).
        """
        args, err = self._validate_entity_args(legal_number, legal_name, legal_form, page)
        if err:
            return self._err(err, "bad_input")
        url = f"{self.PUB}/srch-entity" + (f"?page={args['page']}" if args["page"] > 1 else "")
        data = {"legal_number": args["legal_number"], "legal_name": args["legal_name"],
                "legal_form": args["legal_form"]}
        raw, ferr = self._fetch_text(url, method="POST", data=data,
                                     headers={"Accept": "text/html, */*;q=0.8",
                                              "X-Requested-With": "XMLHttpRequest",
                                              "Referer": f"{self.PUB}/"},
                                     what="FITR entity search")
        if ferr:
            return ferr
        parsed, perr = self._parse_list_fragment(raw, "entity", args["page"], url)
        if perr:
            return perr
        return self._ok(source_url=url, page=args["page"], page_size=parsed["page_size"],
                        total=parsed["total"], last_page=parsed["last_page"],
                        has_more=parsed["has_more"], items=parsed["items"],
                        filters={"legal_number": args["legal_number"],
                                 "legal_name": args["legal_name"],
                                 "legal_form": args["legal_form"]},
                        legal_form_label=args["legal_form_label"],
                        retrieved_at=_now_iso(),
                        note=("Subsidiary legal entities only; detail roa tokens come from a fresh search "
                              "and may expire. No bulk crawling; annex PDFs are links only."))

    # ── applications ──
    def applications(self, app_id: str = "", reg_num: str = "", date_from: str = "",
                     date_to: str = "", page: int = 1) -> dict:
        """Search Foreign Influence Subjects applications (8/page; total 467 live 2026-12-21).

        app_id: numeric application number; reg_num: FT… registration number. Dates are ISO
        YYYY-MM-DD API arguments, sent to the site as DD/MM/YYYY. Filtered pages repeat the POST
        form with ?page=N.
        """
        args, err = self._validate_app_args(app_id, reg_num, date_from, date_to, page)
        if err:
            return self._err(err, "bad_input")
        url = f"{self.PUB}/srch-app" + (f"?page={args['page']}" if args["page"] > 1 else "")
        data = {"app_id": args["app_id"], "reg_num": args["reg_num"]}
        for key, iso in (("start_date", args["date_from"]), ("end_date", args["date_to"])):
            data[key] = (f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}" if iso else "")
        raw, ferr = self._fetch_text(url, method="POST", data=data,
                                     headers={"Accept": "text/html, */*;q=0.8",
                                              "X-Requested-With": "XMLHttpRequest",
                                              "Referer": f"{self.PUB}/"},
                                     what="FITR application search")
        if ferr:
            return ferr
        parsed, perr = self._parse_list_fragment(raw, "application", args["page"], url)
        if perr:
            return perr
        return self._ok(source_url=url, page=args["page"], page_size=parsed["page_size"],
                        total=parsed["total"], last_page=parsed["last_page"],
                        has_more=parsed["has_more"], items=parsed["items"],
                        filters={"app_id": args["app_id"], "reg_num": args["reg_num"],
                                 "date_from": args["date_from"], "date_to": args["date_to"]},
                        retrieved_at=_now_iso(),
                        note=("Application rows carry hidden id + roa for application(id, roa). "
                              "Dates sent as DD/MM/YYYY as the site's datepicker expects."))

    # ── entity detail ──
    def _parse_entity_detail(self, raw: str, url: str) -> tuple:
        if not re.search(r'<div[^>]*class="[^"]*statement-show[^"]*"', raw or "", re.I):
            if re.search(r'<div[^>]*class="[^"]*stmt-content[^"]*"[^>]*>\s*</div>', raw or "", re.I):
                return None, self._err(
                    "entity not found or the roa token expired or is invalid — repeat entities() to "
                    "get a fresh id + roa", "not_found", source_url=url)
            return None, self._err("FITR entity detail has no statement block — layout changed",
                                   "layout_changed", source_url=url)
        fields = _fitr_stmt_fields(raw)
        labels = {"დასახელება": "name",
                  "საიდენტიფიკაციო კოდი": "legal_number",
                  "სამართლებრივი ფორმა": "legal_form"}
        item = {"name": "", "legal_number": "", "legal_form": ""}
        for label, key in labels.items():
            if label in fields:
                item[key] = fields[label]
        if not any(item.values()):
            return None, self._err("FITR entity detail has no recognised fields — layout changed",
                                   "layout_changed", source_url=url)
        apps = []
        for m in re.finditer(r"<form\b[^>]*>(.*?)</form>", raw or "", re.S | re.I):
            blk = m.group(1)
            hidden = _hidden_fields(blk)
            aid, roa = _clean_str(hidden.get("id")), _clean_str(hidden.get("roa"))
            if not aid or not roa:
                continue
            after = raw[m.end():m.end() + 500]
            ym = re.search(r'<div[^>]*class="[^"]*appregyear[^"]*"[^>]*>\s*(\d{4})\s*</div>',
                           after, re.S | re.I)
            apps.append({"year": int(ym.group(1)) if ym else None,
                         "id": aid, "roa": roa})
        return {"fields": item, "applications_by_year": apps}, None

    def entity(self, entity_id, roa, with_text: bool = False) -> dict:
        """One entity: name, 9-digit ID code, legal form and applications by year.

        entity_id + roa come from entities() (the token can expire → not_found). with_text=True
        explicitly fetches the main PDF of the first listed application (never automatic).
        """
        args, err = self._validate_detail_args(entity_id, roa)
        if err:
            return self._err(err, "bad_input")
        url = f"{self.PUB}/view-entity?" + urllib.parse.urlencode(
            {"id": args["id"], "roa": args["roa"]})
        raw, ferr = self._fetch_text(url, headers={"Accept": "text/html, */*;q=0.8",
                                                   "X-Requested-With": "XMLHttpRequest"},
                                     what="FITR entity detail")
        if ferr:
            return ferr
        parsed, perr = self._parse_entity_detail(raw, url)
        if perr:
            return perr
        out = self._ok(source_url=url, id=args["id"], retrieved_at=_now_iso(),
                       **parsed["fields"], applications_by_year=parsed["applications_by_year"],
                       note=("Labels: დასახელება=name, საიდენტიფიკაციო კოდი=legal_number, "
                             "სამართლებრივი ფორმა=legal_form. Applications by year carry id + roa "
                             "for application(id, roa)."))
        if with_text and parsed["applications_by_year"]:
            first = parsed["applications_by_year"][0]
            app = self.application(first["id"], first["roa"], with_text=True)
            out["first_application"] = app
        return _scrub(out)

    # ── application detail ──
    def _parse_app_detail(self, raw: str, url: str) -> tuple:
        if not re.search(r'<div[^>]*class="[^"]*statement-show[^"]*"', raw or "", re.I):
            if re.search(r'<div[^>]*class="[^"]*stmt-content[^"]*"[^>]*>\s*</div>', raw or "", re.I):
                return None, self._err(
                    "application not found or the roa token expired / is invalid — repeat "
                    "applications() to get a fresh id + roa", "not_found", source_url=url)
            return None, self._err("FITR application detail has no statement block — layout changed",
                                   "layout_changed", source_url=url)
        fields = _fitr_stmt_fields(raw)
        labels = {"საიდენტიფიკაციო ნომერი": "legal_number",
                  "სუბიექტი": "subject",
                  "სამართლებრივი ფორმა": "legal_form"}
        item = {"legal_number": "", "subject": "", "legal_form": ""}
        for label, key in labels.items():
            if label in fields:
                item[key] = fields[label]
        reg_m = re.search(r"რეგისტრაციის\s+ნომერი\s*:\s*<span[^>]*>(.*?)</span>", raw, re.S | re.I)
        reg_num = _cell_text(reg_m.group(1)) if reg_m else ""
        date_m = re.search(r"განაცხადის\s+შევსების\s+თარიღი\s*:\s*<span[^>]*>(.*?)</span>",
                           raw, re.S | re.I)
        submitted_raw = _cell_text(date_m.group(1)) if date_m else ""
        submitted_date, submitted_at = _parse_ka_datetime(submitted_raw)

        # main / status document in stmt-end-process (before the sections)
        end_block = ""
        em = re.search(r'<div[^>]*class="[^"]*stmt-end-process[^"]*"[^>]*>(.*?)'
                       r'<div[^>]*class="[^"]*stmt-articles[^"]*"', raw, re.S | re.I)
        if em:
            end_block = em.group(1)
        main_document = None
        for am in re.finditer(r"<a\b([^>]*)>(.*?)</a>", end_block, re.S | re.I):
            href = _attr(am.group(1), "href")
            blob = _fitr_blob_url(href or "")
            if blob:
                title = _cell_text(am.group(2)) or "main document"
                main_document = {"title": title, "url": blob}
                break
        status_text = main_document["title"] if main_document else ""
        completed_m = re.search(r"დასრულების\s+თარიღი\s*:\s*([^<]+)", raw, re.S | re.I)
        completed_raw = _clean_str(completed_m.group(1)) if completed_m else ""
        completed_date, completed_at = _parse_ka_datetime(completed_raw)
        if not completed_date and completed_raw:
            # the track-end-date div may contain the text after entities/nested tags
            cm2 = re.search(r'<div[^>]*class="[^"]*track-end-date[^"]*"[^>]*>(.*?)</div>',
                            raw, re.S | re.I)
            if cm2:
                txt = _clean_str(re.sub(r"დასრულების\s+თარიღი\s*:", " ", _cell_text(cm2.group(1))))
                cd2, ca2 = _parse_ka_datetime(txt)
                completed_date, completed_at = completed_date or cd2, completed_at or ca2

        sections = []
        skipped_foreign = 0
        parts = re.split(r'<div[^>]*class="[^"]*stmt-articles[^"]*"[^>]*>', raw, flags=re.S | re.I)
        for part in parts[1:]:
            hm = re.search(r"<h2[^>]*>(.*?)</h2>", part, re.S | re.I)
            section_title = _cell_text(hm.group(1)) if hm else ""
            attachments = []
            for am in re.finditer(r"<a\b([^>]*)>(.*?)</a>", part, re.S | re.I):
                href = _attr(am.group(1), "href") or ""
                blob = _fitr_blob_url(href)
                if not blob:
                    if "getblob" in href.lower():
                        skipped_foreign += 1
                    continue
                inner = am.group(2)
                tm = re.search(r'<h1[^>]*class="[^"]*report_text[^"]*"[^>]*>(.*?)</h1>',
                               inner, re.S | re.I)
                atitle = _cell_text(tm.group(1)) if tm else (_cell_text(inner) or "attachment")
                atitle = _clean_str(atitle)
                attachments.append({"title": atitle, "url": blob})
            if section_title or attachments:
                sections.append({"title": section_title, "attachments": attachments})
        flat_attachments = []
        if main_document:
            flat_attachments.append({"title": main_document["title"],
                                     "url": main_document["url"], "section": "main_document"})
        for sec in sections:
            for at in sec["attachments"]:
                flat_attachments.append({"title": at["title"], "url": at["url"],
                                         "section": sec["title"]})
        if not reg_num and not any(item.values()):
            return None, self._err("FITR application detail has no recognised fields — layout changed",
                                   "layout_changed", source_url=url)
        return {
            "reg_num": reg_num,
            "submitted_date": submitted_date,
            "submitted_datetime": submitted_at,
            "submitted_as_published": submitted_raw,
            "completed_date": completed_date,
            "completed_datetime": completed_at,
            "completed_as_published": completed_raw,
            "status": status_text,
            "main_document": main_document,
            "sections": sections,
            "attachments": flat_attachments,
            "skipped_foreign_links": skipped_foreign,
            **item,
        }, None

    def application(self, app_id, roa, with_text: bool = False) -> dict:
        """One application: FT registration number, dates, ID code, subject, legal form, status,
        sections and annexes as bs.napr.gov.ge links only.

        app_id + roa come from applications() (numeric hidden id). with_text=False (default)
        never downloads any PDF; with_text=True explicitly extracts text from the main
        registration PDF only via pdf_text. Use attachment_text(url) for one annex.
        """
        args, err = self._validate_detail_args(app_id, roa)
        if err:
            return self._err(err, "bad_input")
        url = f"{self.PUB}/view-app?" + urllib.parse.urlencode(
            {"id": args["id"], "roa": args["roa"]})
        raw, ferr = self._fetch_text(url, headers={"Accept": "text/html, */*;q=0.8",
                                                   "X-Requested-With": "XMLHttpRequest"},
                                     what="FITR application detail")
        if ferr:
            return ferr
        parsed, perr = self._parse_app_detail(raw, url)
        if perr:
            return perr
        out = self._ok(source_url=url, id=args["id"], retrieved_at=_now_iso(), **parsed,
                       attachments_note=("Annex PDFs are returned as titles + bs.napr.gov.ge URLs only; "
                                         "they are never downloaded or parsed automatically. Call "
                                         "attachment_text(url) for one annex explicitly, or pass "
                                         "with_text=True to read the main registration PDF."))
        if with_text and out.get("main_document"):
            txt = self.attachment_text(out["main_document"]["url"])
            if "error" in txt:
                out["main_document"] = {**out["main_document"],
                                        "text_error": txt.get("error"),
                                        "text_error_code": txt.get("error_code")}
            else:
                out["main_document"] = {**out["main_document"],
                                        "text": txt.get("text", ""),
                                        "pages": txt.get("pages"),
                                        "scanned": txt.get("scanned", False)}
        return _scrub(out)

    def attachment_text(self, url: str, max_pages: Optional[int] = None) -> dict:
        """Explicit single-PDF fetch: only https://bs.napr.gov.ge/GetBlob is allowed.

        Fetches the blob with the wrapper's pacing/UA and extracts text with pdf_text (pypdfium2
        imported lazily). Never called automatically by list/detail methods.
        """
        blob = _fitr_blob_url(url)
        if not blob:
            return self._err("only https://bs.napr.gov.ge/GetBlob attachment URLs may be fetched",
                             "bad_input", url=str(url))
        r = self._http(blob, headers={"Accept": "application/pdf,*/*;q=0.8"},
                       binary=True, timeout=90, max_bytes=self.MAX_PDF_BYTES)
        if "error" in r:
            return self._err(f"FITR attachment fetch failed: {r['error']}",
                             r.get("error_code") or "http_error", http_status=r.get("status"),
                             url=blob)
        try:
            import pdf_text  # lazy: pypdfium2 only needed for explicit PDF text
        except Exception as e:  # noqa: BLE001
            return self._err(f"pdf_text unavailable: {e}", "dependency_missing", url=blob)
        res = pdf_text.extract_pdf_text(r["body"], max_pages=max_pages)
        if isinstance(res, dict) and "error" in res:
            return self._err(f"PDF extraction failed: {res['error']}", "pdf_error", url=blob)
        out = self._ok(url=blob, text=res.get("text", ""), pages=res.get("pages"),
                       pages_extracted=res.get("pages_extracted"), scanned=res.get("scanned", False),
                       legacy_font_fixed=res.get("legacy_font_fixed", False),
                       note=("PDF text may contain personal data (names, addresses); use only what "
                             "the legal question requires."))
        return out


# ══════════════════════════════════════════════════════════════════════════════
#  2. National Bureau of Enforcement — public notices (METADATA ONLY)
# ══════════════════════════════════════════════════════════════════════════════

_NEXT_DATA_RE = re.compile(
    r'<script\b[^>]*\bid=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', re.S | re.I)

_NBE_BLOCK_MARKERS = (
    "access denied", "attention required", "just a moment", "checking your browser",
    "cf-chl", "captcha", "request blocked", "forbidden", "internal server error",
    "service unavailable", "something went wrong", "bad gateway", "error 500",
    "500 error", "maintenance", "oops!",
)


def _nbe_pdf_url(raw: str) -> tuple:
    """Validate and normalize a PDF link -> (url or None, id or None); host-locked."""
    s = _clean_str(raw)
    if not s:
        return None, None
    try:
        u = urllib.parse.urlsplit(s)
    except ValueError:
        return None, None
    host = (u.hostname or "").lower()
    if host != "api.nbe.gov.ge" or u.scheme not in ("http", "https"):
        return None, None
    m = re.fullmatch(r"/api/nbe-pub-files/(\d{1,20})", u.path)
    if not m:
        return None, None
    return f"https://api.nbe.gov.ge/api/nbe-pub-files/{m.group(1)}", m.group(1)


class NbePublicNoticesAPI(_RegistersBase):
    """National Bureau of Enforcement public notices (nbe.gov.ge/publications?id=63) — METADATA ONLY.

    Returns item metadata and the PDF link only. The PDFs contain debtor full name, home address
    and an 11-digit personal number: NEVER downloaded or parsed automatically. Outgoing numbers
    are scrubbed from all returned JSON as well.
    """

    BASE = "https://nbe.gov.ge"
    BODY = "აღსრულების ეროვნული ბიუროს საჯარო გამოქვეყნებები (nbe.gov.ge)"
    BINDING = ("official NBE public notice metadata only — the published notice/document prevails; "
               "a notice is a publication, not proof of debt, wrongdoing or crime")
    WARNING = NBE_WARNING
    ROBOTS = ("no directives — /robots.txt is the Next.js SPA's HTML fallback with HTTP 200 "
              "(verified 2026-12-21)")
    ACCESS = "anonymous_next_data_json"
    PAGE_SIZE = 10
    DEFAULT_ID = 63

    def publications(self, page: int = 1, locale: str = "ka", id: int = 63) -> dict:
        """One page of NBE public notices (10/page; total 6888, last_page 689 live 2026-12-21).

        Metadata only: {person_name, info, date, pdf_url}; the PDF is never fetched or parsed.
        """
        bad = self._bad_page(page)
        if bad:
            return self._err(bad, "bad_input")
        if isinstance(id, bool) or not isinstance(id, int) or not 1 <= id <= 1_000_000:
            return self._err(f"id must be a positive integer (default 63), got {id!r}", "bad_input")
        loc = _clean_str(locale).lower()
        if not re.fullmatch(r"[a-z]{2}(?:-[a-z]{2})?", loc):
            return self._err(f"locale must be a two-letter code such as 'ka' or 'en', got {locale!r}",
                             "bad_input")
        url = f"{self.BASE}/publications?" + urllib.parse.urlencode(
            {"id": id, "locale": loc, "page": page})
        raw, ferr = self._fetch_text(url, headers={"Accept": "text/html,application/xhtml+xml,"
                                                           "application/json;q=0.9,*/*;q=0.8"},
                                     what="NBE public notices")
        if ferr:
            return ferr
        m = _NEXT_DATA_RE.search(raw or "")
        if not m:
            low = (raw or "").lower()
            if any(marker in low for marker in _NBE_BLOCK_MARKERS):
                return self._err("nbe.gov.ge returned a 200 HTML error / block page instead of the "
                                 "notices page — not worked around", "blocked", source_url=url)
            return self._err("nbe.gov.ge page has no __NEXT_DATA__ script — site layout changed",
                             "layout_changed", source_url=url)
        try:
            data = json.loads(m.group(1))
        except (ValueError, TypeError) as e:
            return self._err(f"nbe.gov.ge __NEXT_DATA__ is not valid JSON: {e}",
                             "layout_changed", source_url=url)
        props = None
        if isinstance(data, dict) and isinstance(data.get("props"), dict):
            props = data["props"]
            if not isinstance(props.get("pageProps"), dict) \
                    and isinstance(props.get("initialProps"), dict) \
                    and isinstance(props["initialProps"].get("pageProps"), dict):
                props = props["initialProps"]
            props = props.get("pageProps")
        if not isinstance(props, dict) or not isinstance(props.get("publications"), dict):
            return self._err("nbe.gov.ge __NEXT_DATA__.props.pageProps.publications is missing — "
                             "site layout changed", "layout_changed", source_url=url)
        pub = props["publications"]
        items_obj = pub.get("items")
        if not isinstance(items_obj, dict) or not isinstance(items_obj.get("data"), list):
            return self._err("nbe.gov.ge publications.items.data is missing — site layout changed",
                             "layout_changed", source_url=url)
        try:
            total = int(items_obj.get("total"))
            last_page = int(items_obj.get("last_page"))
            per_page = int(items_obj.get("per_page") or self.PAGE_SIZE)
            current_page = int(items_obj.get("current_page") or page)
        except (TypeError, ValueError):
            return self._err("nbe.gov.ge publications.items has non-numeric paging fields — "
                             "site layout changed", "layout_changed", source_url=url)
        if total < 0 or last_page < 0 or per_page < 1:
            return self._err("nbe.gov.ge publications.items paging fields are inconsistent — "
                             "site layout changed", "layout_changed", source_url=url)
        if page > max(last_page, 0) and total > 0:
            return self._err(f"page {page} is beyond the last page ({last_page})", "bad_input",
                             last_page=last_page, source_url=url)
        items = []
        skipped = 0
        for d in items_obj["data"]:
            if not isinstance(d, dict):
                skipped += 1
                continue
            person = _clean_str(d.get("personName"))
            info = _clean_str(d.get("info"))
            date = _date_to_iso(_clean_str(d.get("Date")))
            pdf_url, _ = _nbe_pdf_url(d.get("pdf"))
            if not person and not info and not pdf_url:
                skipped += 1
                continue
            items.append({"person_name": person, "info": info, "date": date,
                          "pdf_url": pdf_url})
        if items_obj["data"] and not items:
            return self._err("nbe.gov.ge returned notice rows but none had parsable fields — "
                             "site layout changed", "layout_changed", source_url=url)
        return self._ok(source_url=url, page=current_page, per_page=per_page, total=total,
                        last_page=last_page, has_more=current_page * per_page < total,
                        items=items, skipped_count=skipped, locale=loc, notice_id=id,
                        metadata_only=True, retrieved_at=_now_iso(),
                        pdf_policy=("PDFs at api.nbe.gov.ge/api/nbe-pub-files/{id} contain the debtor's "
                                    "full name, home address and 11-digit personal number — this wrapper "
                                    "never downloads or parses them; only the link is returned."))


# ══════════════════════════════════════════════════════════════════════════════
#  3. Communications Commission public licence / seizure registry
# ══════════════════════════════════════════════════════════════════════════════

def _is_compromised(raw: str) -> bool:
    """True for the cloaked spam page served by compromised registry.comcom.ge paths."""
    low = (raw or "").lower()
    return "conivip" in low or "cloudflare edge" in low


def _collect_form_fields(page: str) -> dict:
    """All successful form controls in the page's WebForms <form method="post">, with values.

    The site uses every control's current value (notably ddlStatus, whose default is მოქმედი)
    when computing a postback; omitting selects silently changes the result count. Checkboxes
    without a value attribute submit "on" when checked (cbxShowPages controls row paging).
    """
    start = -1
    fm = re.search(r'<form\b[^>]*\bmethod\s*=\s*["\']?post["\']?[^>]*>', page or "", re.I)
    if fm:
        start = fm.start()
    end = page.find("</form>", start) if start >= 0 else -1
    seg = page[start:end] if start >= 0 and end > start else (page or "")
    fields = {}
    for tag in re.findall(r"<input\b[^>]*>", seg, re.I):
        t = (_attr(tag, "type") or "text").lower()
        if t in ("button", "submit", "image", "reset", "file"):
            continue
        if re.search(r"\bdisabled\b", tag, re.I):
            continue
        name = _attr(tag, "name")
        if not name:
            continue
        val = _attr(tag, "value")
        if t in ("checkbox", "radio"):
            if re.search(r"\bchecked\b", tag, re.I):
                fields[name] = val if val is not None else "on"
            continue
        fields[name] = val or ""
    for sm in re.finditer(r"<select\b([^>]*)>(.*?)</select>", seg, re.S | re.I):
        attrs, inner = sm.group(1), sm.group(2)
        if re.search(r"\bdisabled\b", attrs, re.I):
            continue
        name = _attr(attrs, "name")
        if not name:
            continue
        opts = re.findall(r"<option\b([^>]*)>(.*?)</option>", inner, re.S | re.I)
        chosen = None
        for oa, ot in opts:
            if re.search(r"\bselected\b", oa, re.I):
                v = _attr(oa, "value")
                chosen = v if v is not None else _cell_text(ot)
                break
        if chosen is None and opts:
            v = _attr(opts[0][0], "value")
            chosen = v if v is not None else _cell_text(opts[0][1])
        if chosen is not None:
            fields[name] = chosen
    for tm in re.finditer(r"<textarea\b([^>]*)>(.*?)</textarea>", seg, re.S | re.I):
        attrs = tm.group(1)
        if re.search(r"\bdisabled\b", attrs, re.I):
            continue
        name = _attr(attrs, "name")
        if name:
            fields[name] = _html_lib.unescape(tm.group(2))
    return fields


def _grid_table(raw: str, grid_id: str) -> tuple:
    """Extract a WebForms grid → (headers list, data row td-lists, found boolean).

    Data rows are <tr>s without colspan/nested table/<th, with the same number of <td>s as
    the header <th>s; the inner pager table row is skipped. Header text keeps its original
    language for header-based mapping.
    """
    gm = re.search(r'<table\b[^>]*\bid=["\']?' + re.escape(grid_id) + r'["\']?[^>]*>(.*?)</table>',
                   raw or "", re.S | re.I)
    if not gm:
        return [], [], False
    seg = gm.group(1)
    trs = list(re.finditer(r"<tr\b[^>]*>(.*?)</tr>", seg, re.S | re.I))
    headers = []
    header_idx = -1
    for i, tm in enumerate(trs):
        if re.search(r"<th\b", tm.group(1), re.I):
            headers = [_cell_text(x) for x in
                       re.findall(r"<th\b[^>]*>(.*?)</th>", tm.group(1), re.S | re.I)]
            header_idx = i
            break
    if not headers:
        return [], [], True
    rows = []
    for tm in trs[header_idx + 1:]:
        row_html = tm.group(1)
        if re.search(r"<th\b", row_html, re.I):
            continue
        if re.search(r"\bcolspan\s*=|<table\b", row_html, re.I):
            continue
        tds = re.findall(r"<td\b[^>]*>(.*?)</td>", row_html, re.S | re.I)
        if len(tds) != len(headers):
            continue
        rows.append(tds)
    return headers, rows, True


def _first_href(fragment: str) -> str:
    m = re.search(r"<a\b([^>]*)>", fragment or "", re.I)
    if not m:
        return ""
    return _attr(m.group(1), "href") or ""


def _comcom_decision_url(href: str) -> str:
    raw = _html_lib.unescape(href or "").strip()
    if not raw:
        return ""
    try:
        u = urllib.parse.urlsplit(raw)
    except ValueError:
        return ""
    if u.scheme not in ("http", "https"):
        return ""
    if (u.hostname or "").lower() not in ("comcom.ge", "www.comcom.ge"):
        return ""
    return urllib.parse.urlunsplit(("https", u.netloc, u.path, u.query, ""))


_LICENCE_HEADER_ALIASES = {
    "ლიც. №": "lic_no", "ლიცენზიის ნომერი": "lic_no", "ლიც. ნომერი": "lic_no",
    "ლიც. ტიპი": "lic_type", "ლიცენზიის ტიპი": "lic_type",
    "მაუწყ. სახე": "broadcast_kind", "მაუწყებლობის სახე": "broadcast_kind",
    "მაუწყ. სახეობა": "ownership_kind", "მაუწყებლობის სახეობა": "ownership_kind",
    "მაუწყ. ქვესახეობა": "subtype", "მაუწყებლობის ქვესახეობა": "subtype",
    "მფლობელი": "holder",
    "ს/კ": "tax_code", "საგადასახადო კოდი": "tax_code", "საიდენტიფიკაციო კოდი": "tax_code",
    "საიდენტიფიკაციო ნომერი": "tax_code",
    "საგანი": "subject", "საქმიანობის სახეობა": "subject", "საგნის სახეობა": "subject",
    "გაცემის თარიღი": "issue_date",
    "მოქმედების ვადა": "valid_until", "მოქმედების ვადის გასვლა": "valid_until",
    "გადაწყვ. №": "decision", "გადაწყვეტილების №": "decision",
    "გადაწყვეტილება": "decision", "გადაწყვეტილების ნომერი": "decision",
    "სტატუსი": "status",
}
_LICENCE_ITEM_KEYS = (
    "lic_no", "lic_type", "broadcast_kind", "ownership_kind", "subtype", "holder",
    "tax_code", "subject", "issue_date", "valid_until", "decision", "decision_date",
    "decision_no", "decision_url", "status",
)
_SEIZURE_HEADER_ALIASES = {
    "საწარმოს დასახელება": "company", "საწარმო": "company",
    "ყადაღა დაედო": "prohibition", "ყადაღა დაედო(რას)": "prohibition",
    "დადების თარიღი": "date", "ყადაღის დადების თარიღი": "date",
    "შუამდგომლობის ავტორი": "applicant",
    "წერილის N": "letter_no", "წერილის ნომერი": "letter_no",
    "წერილის თარიღი": "letter_date",
    "სტატუსი": "status",
}
_SEIZURE_ITEM_KEYS = ("company", "prohibition", "date", "applicant", "letter_no",
                      "letter_date", "status")


class ComcomRegistryAPI(_RegistersBase):
    """Communications Commission public licence / seizure registry (registry.comcom.ge).

    Licences: /Licenses.aspx?LicTypeID=0|1|2|3, 10–20 rows/page, WebForms postbacks with the
    full form state. Seizures: /Juridical/Incasos.aspx (dgvIncs). 1.5 s pacing, 10 min
    per-instance cache. /Organisation.aspx is compromised cloaked spam: explicitly refused
    and never requested (see _guard_url).
    """

    BASE = "https://registry.comcom.ge"
    BODY = "საქართველოს კომუნიკაციების ეროვნული კომისიის საჯარო რეესტრი (registry.comcom.ge)"
    BINDING = ("official Communications Commission public licence / seizure registry entry; "
               "the Commission's decision prevails")
    WARNING = COMCOM_WARNING
    ROBOTS = ("robots.txt returns HTTP 404 (no restrictions) — verified 2026-12-21; /Organisation.aspx "
              "detail pages are compromised and are never requested")
    ACCESS = "anonymous_aspnet_webforms"
    CACHE_TTL = 600
    FORBIDDEN_PATH_FRAGMENTS = ("organisation.aspx",)
    COMPROMISED_TABS_NOTE = ("Permissions, ECAuthorizations, BAuthorizations, AvAuthorizations, "
                             "VcAuthorizations and LicOperations currently serve the same compromised "
                             "cloaked page; their methods return blocked_compromised and never parse it.")

    def __init__(self, rate_limit: Optional[float] = None):
        super().__init__(rate_limit=rate_limit)
        self._cache = {}

    def _guard_url(self, url: str) -> Optional[dict]:
        try:
            path = (urllib.parse.urlsplit(url).path or "").lower()
        except ValueError:
            path = ""
        if any(frag in path for frag in self.FORBIDDEN_PATH_FRAGMENTS):
            return {"error": ("refused: registry.comcom.ge Organisation.aspx detail pages are "
                              "compromised/cloaked spam and are never requested or parsed"),
                    "error_code": "blocked_compromised", "status": None}
        return None

    # ── cache / fetching ──
    def _cached(self, key, loader):
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < self.CACHE_TTL:
            return hit[1]
        res = loader()
        if isinstance(res, dict) and "error" not in res:
            self._cache[key] = (time.time(), res)
        return res

    def _compromised_err(self, url: str) -> dict:
        return self._err(
            "registry.comcom.ge returned the compromised cloaked spam page (conivip / Cloudflare "
            "Edge) — not parsed; the host is treated as compromised", "blocked_compromised",
            source_url=url)

    def _fetch_html(self, url: str, what: str, data=None) -> tuple:
        headers = {"Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8"}
        if data is not None:
            headers["Referer"] = url
            headers["Origin"] = self.BASE
        r = self._http(url, method="POST" if data is not None else "GET", data=data,
                       headers=headers)
        if "error" in r:
            return None, self._err(f"{what}: {r['error']}", r.get("error_code") or "http_error",
                                   http_status=r.get("status"), source_url=url)
        text = r["body"]
        if _is_compromised(text):
            return None, self._compromised_err(url)
        return text, None

    def _postback(self, url: str, page_html: str, extra: dict, what: str) -> tuple:
        fields = _collect_form_fields(page_html)
        if "__VIEWSTATE" not in fields:
            return None, self._err(f"{what}: page has no __VIEWSTATE — layout changed or blocked?",
                                   "layout_changed", source_url=url)
        fields.update(extra)
        return self._fetch_html(url, what, data=fields)

    # ── table parsing ──
    @staticmethod
    def _total_from_label(raw: str) -> Optional[int]:
        m = re.search(r"ჩანაწერების\s+რაოდენობა\s*:\s*(\d+)", raw or "")
        return int(m.group(1)) if m else None

    @staticmethod
    def _pager_pages(raw: str, grid_id: str) -> list:
        txt = _html_lib.unescape(raw or "")
        found = re.findall(
            r"__doPostBack\(\s*['\"]ctl00\$MainContent\$" + re.escape(grid_id) +
            r"['\"]\s*,\s*['\"]Page\$(\d+)['\"]\s*\)", txt)
        return sorted({int(x) for x in found})

    @staticmethod
    def _last_page(total: Optional[int], per_page: int, pager_pages: list) -> Optional[int]:
        if total is not None:
            if total <= 0:
                return 0
            return (total + per_page - 1) // per_page if per_page > 0 else 1
        if pager_pages:
            return max(pager_pages)
        return None

    def _parse_licences_raw(self, raw: str, url: str) -> tuple:
        total = self._total_from_label(raw)
        headers, rows, found = _grid_table(raw, "MainContent_dgvLics")
        if not found:
            if total == 0:
                return {"items": [], "total": 0, "pager_pages": []}, None
            if total is None:
                return None, self._err("ComCom licence table MainContent_dgvLics and count label are "
                                       "both missing — layout changed", "layout_changed",
                                       source_url=url)
            return None, self._err("ComCom licence table MainContent_dgvLics is missing — layout changed",
                                   "layout_changed", source_url=url)
        if not headers:
            return None, self._err("ComCom licence table has no header row — layout changed",
                                   "layout_changed", source_url=url)
        idx = {}
        for i, h in enumerate(headers):
            key = _LICENCE_HEADER_ALIASES.get(_clean_str(h))
            if key:
                idx[i] = key
        if not any(k in _LICENCE_ITEM_KEYS for k in idx.values()):
            return None, self._err(f"ComCom licence table headers not recognised ({headers[:5]!r}) — "
                                   "layout changed", "layout_changed", source_url=url)
        items = []
        for tds in rows:
            item = {k: "" for k in _LICENCE_ITEM_KEYS}
            for i, key in idx.items():
                if i >= len(tds):
                    continue
                cell = tds[i]
                text = _cell_text(cell)
                if key in ("issue_date", "valid_until"):
                    text = _date_to_iso(text) or text
                if key == "decision":
                    item["decision"] = text
                    dm = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})\s*\(([^)]*)\)", text)
                    if dm:
                        try:
                            item["decision_date"] = datetime.date(
                                int(dm.group(1)), int(dm.group(2)), int(dm.group(3))).isoformat()
                        except ValueError:
                            item["decision_date"] = ""
                        item["decision_no"] = _clean_str(dm.group(4))
                    else:
                        item["decision_no"] = text
                    item["decision_url"] = _comcom_decision_url(_first_href(cell))
                    continue
                item[key] = text
            if not any(item[k] for k in ("lic_no", "holder", "decision", "status")):
                continue
            items.append(item)
        if (total or 0) > 0 and not items:
            return None, self._err(f"ComCom licence table reported {total} record(s) but no data rows "
                                   "parsed — layout changed", "layout_changed", source_url=url)
        if total is None and not self._pager_pages(raw, "dgvLics"):
            total = len(items)
        return {"items": items, "total": total,
                "pager_pages": self._pager_pages(raw, "dgvLics")}, None

    def _parse_seizures_raw(self, raw: str, url: str) -> tuple:
        total = self._total_from_label(raw)
        headers, rows, found = _grid_table(raw, "MainContent_dgvIncs")
        pager_pages = self._pager_pages(raw, "dgvIncs")
        if not found:
            if total == 0:
                return {"items": [], "total": 0, "pager_pages": pager_pages}, None
            return None, self._err("ComCom seizure table MainContent_dgvIncs is missing — layout changed",
                                   "layout_changed", source_url=url)
        if not headers:
            return None, self._err("ComCom seizure table has no header row — layout changed",
                                   "layout_changed", source_url=url)
        idx = {}
        for i, h in enumerate(headers):
            key = _SEIZURE_HEADER_ALIASES.get(_clean_str(h))
            if key:
                idx[i] = key
        if not any(k in _SEIZURE_ITEM_KEYS for k in idx.values()):
            return None, self._err(f"ComCom seizure table headers not recognised ({headers[:5]!r}) — "
                                   "layout changed", "layout_changed", source_url=url)
        items = []
        for tds in rows:
            item = {k: "" for k in _SEIZURE_ITEM_KEYS}
            for i, key in idx.items():
                if i >= len(tds):
                    continue
                text = _cell_text(tds[i])
                if key in ("date", "letter_date"):
                    text = _date_to_iso(text) or text
                item[key] = text
            if not any(item.values()):
                continue
            items.append(item)
        if (total or 0) > 0 and not items:
            return None, self._err(f"ComCom seizure table reported {total} record(s) but no data rows "
                                   "parsed — layout changed", "layout_changed", source_url=url)
        if total is None and not pager_pages:
            total = len(items)
        return {"items": items, "total": total, "pager_pages": pager_pages}, None

    # ── filters ──
    @staticmethod
    def _normalise_filters(filters) -> tuple:
        """→ (overrides {form field: value}, applied friendly dict, error or None)."""
        if not filters:
            return {}, {}, None
        if not isinstance(filters, dict):
            return {}, {}, "filters must be a dict of friendly filter names"
        maps = {
            "status": ("ctl00$MainContent$ddlStatus", COMCOM_STATUS),
            "broadcast_kind": ("ctl00$MainContent$ddlLicSubCategorySearch", COMCOM_BROADCAST_KIND),
            "ownership_kind": ("ctl00$MainContent$ddlLicTypeSearch", COMCOM_OWNERSHIP_KIND),
            "subtype": ("ctl00$MainContent$ddlLicSubTypeSearch", COMCOM_SUBTYPE),
            "sub_type": ("ctl00$MainContent$ddlLicSubTypeSearch", COMCOM_SUBTYPE),
            "category": ("ctl00$MainContent$ddlLicCategorySearch", COMCOM_CATEGORY),
            "lic_category": ("ctl00$MainContent$ddlLicCategorySearch", COMCOM_CATEGORY),
        }
        text_fields = {"lic_no": "ctl00$MainContent$tbxLicNumSearch",
                       "number": "ctl00$MainContent$tbxLicNumSearch",
                       "holder": "ctl00$MainContent$tbxOrgNameSearch",
                       "org_name": "ctl00$MainContent$tbxOrgNameSearch"}
        overrides, applied = {}, {}
        for raw_key, value in filters.items():
            key = _clean_str(raw_key).lower()
            if key in text_fields:
                txt, err = _validate_text(value, key, 120)
                if err:
                    return {}, {}, err
                if txt:
                    overrides[text_fields[key]] = txt
                    applied["holder" if key == "org_name" else
                            ("lic_no" if key == "number" else key)] = txt
                continue
            if key in maps:
                field, mapping = maps[key]
                s = _clean_str(value).lower()
                code = mapping.get(s)
                if code is None:
                    return {}, {}, (f"filters[{raw_key!r}] has an unsupported value {value!r}; "
                                    f"supported: {sorted(set(mapping) - {'0','1','2','3','4','5','6','7','8'})}")
                # "0" (all) must be submitted explicitly: ddlStatus defaults to 1 (მოქმედი)
                overrides[field] = code
                applied["subtype" if key == "sub_type" else
                        ("category" if key == "lic_category" else key)] = s
                continue
            return {}, {}, (f"unknown filter {raw_key!r}; allowed: "
                            f"{sorted(set(text_fields) | set(maps))}")
        return overrides, applied, None

    @staticmethod
    def _norm_lic_type(lic_type) -> tuple:
        if isinstance(lic_type, bool):
            return None, "lic_type must be all|broadcaster|frequency|numbering or 0..3"
        s = _clean_str(lic_type).lower() or "all"
        if s not in COMCOM_LIC_TYPES:
            return None, (f"lic_type must be all|broadcaster|frequency|numbering or 0..3, "
                          f"got {lic_type!r}")
        return COMCOM_LIC_TYPES[s], None

    # ── licences ──
    def licences(self, lic_type="all", page: int = 1, filters: Optional[dict] = None) -> dict:
        """ComCom licence rows (lic no, type, broadcast kind, ownership kind, subtype, holder,
        tax code / subject when present, issue date, validity, decision no/date/link, status).

        lic_type: all|broadcaster|frequency|numbering or 0..3 (LicTypeID).
        filters:  optional dict with any of lic_no, holder, status
                  (all|active|cancelled|suspended|expired), broadcast_kind (all|radio|tv),
                  ownership_kind (all|private|community|cultural),
                  subtype (all|general|specialized|general_specialized),
                  category (all|broadcasting|frequency|numbering).
        page:     1-based; page > 1 is a WebForms postback (all form controls preserved).
        """
        bad = self._bad_page(page)
        if bad:
            return self._err(bad, "bad_input")
        type_code, terr = self._norm_lic_type(lic_type)
        if terr:
            return self._err(terr, "bad_input")
        overrides, applied, ferr = self._normalise_filters(filters)
        if ferr:
            return self._err(ferr, "bad_input")
        url = f"{self.BASE}/Licenses.aspx?LicTypeID={type_code}"
        cache_key = ("licences", type_code, page, tuple(sorted(overrides.items())))

        def load():
            raw, err = self._fetch_html(url, "ComCom licences")
            if err:
                return err
            initial, perr = self._parse_licences_raw(raw, url)
            if perr:
                return perr
            per_page = len(initial["items"])
            base_total = initial["total"]
            current = raw
            # apply the filter on page 1 first (the submit control is btnFilter)
            if overrides:
                fields = _collect_form_fields(current)
                if "__VIEWSTATE" not in fields:
                    return self._err("ComCom licences: page has no __VIEWSTATE — layout changed",
                                     "layout_changed", source_url=url)
                changed = {k: v for k, v in overrides.items() if fields.get(k) != v}
                if changed:
                    changed["ctl00$MainContent$btnFilter"] = "ფილტრი"
                    current, err = self._fetch_html(url, "ComCom licence filter", data={**fields,
                                                                                       **changed})
                    if err:
                        return err
                    filtered, perr = self._parse_licences_raw(current, url)
                    if perr:
                        return perr
                    if per_page == 0:
                        per_page = len(filtered["items"])
                    base_total = filtered["total"]
            last_page = self._last_page(base_total, per_page, initial["pager_pages"])
            if page > 1:
                if last_page is not None and page > last_page:
                    return self._err(f"page {page} is beyond the last page ({last_page})",
                                     "bad_input", last_page=last_page, source_url=url)
                current, err = self._postback(
                    url, current, {"__EVENTTARGET": "ctl00$MainContent$dgvLics",
                                   "__EVENTARGUMENT": f"Page${page}"},
                    "ComCom licence page postback")
                if err:
                    return err
            parsed, perr = self._parse_licences_raw(current, url)
            if perr:
                return perr
            total = parsed["total"]
            last_page = self._last_page(total, per_page, parsed["pager_pages"])
            if page > 1 and last_page is not None and page > last_page:
                return self._err(f"page {page} is beyond the last page ({last_page})",
                                 "bad_input", last_page=last_page, source_url=url)
            has_more = (page * per_page < total) if (total is not None and per_page) else (
                bool(last_page and page < last_page))
            return self._ok(
                source_url=url, page=page, page_size=per_page, total=total,
                last_page=last_page, has_more=has_more, items=parsed["items"],
                lic_type=COMCOM_LIC_TYPE_NAMES[type_code], lic_type_id=type_code,
                filters=applied, retrieved_at=_now_iso(),
                note=("Licence rows are reference entries; holder links to the compromised "
                      "Organisation.aspx detail pages are never requested or returned. The row's "
                      "decision_url points to the ComCom legal act (fetch it with comcom_get)."))

        return self._cached(cache_key, load)

    # ── seizures ──
    def seizures(self, page: int = 1) -> dict:
        """Seizures / prohibitions on licences (ყადაღა), /Juridical/Incasos.aspx table dgvIncs.

        Fields: company, prohibition, date, applicant, letter_no, letter_date, status.
        Applicant text may include natural-person names — business/legal text only, no 11-digit IDs.
        """
        bad = self._bad_page(page)
        if bad:
            return self._err(bad, "bad_input")
        url = f"{self.BASE}/Juridical/Incasos.aspx"
        cache_key = ("seizures", page)

        def load():
            raw, err = self._fetch_html(url, "ComCom seizures")
            if err:
                return err
            initial, perr = self._parse_seizures_raw(raw, url)
            if perr:
                return perr
            per_page = len(initial["items"])
            last_page = self._last_page(initial["total"], per_page, initial["pager_pages"])
            if page > 1:
                if last_page is not None and page > last_page:
                    return self._err(f"page {page} is beyond the last page ({last_page})",
                                     "bad_input", last_page=last_page, source_url=url)
                raw, err = self._postback(
                    url, raw, {"__EVENTTARGET": "ctl00$MainContent$dgvIncs",
                               "__EVENTARGUMENT": f"Page${page}"},
                    "ComCom seizure page postback")
                if err:
                    return err
            parsed, perr = self._parse_seizures_raw(raw, url)
            if perr:
                return perr
            total = parsed["total"]
            last_page = self._last_page(total, per_page, parsed["pager_pages"])
            if page > 1 and last_page is not None and page > last_page:
                return self._err(f"page {page} is beyond the last page ({last_page})",
                                 "bad_input", last_page=last_page, source_url=url)
            has_more = (page * per_page < total) if (total is not None and per_page) else (
                bool(last_page and page < last_page))
            return self._ok(
                source_url=url, page=page, page_size=per_page, total=total,
                last_page=last_page, has_more=has_more, items=parsed["items"],
                retrieved_at=_now_iso(),
                note=("Seizure applicant text may name natural persons (legal/business text only); "
                      "11-digit personal numbers are never returned. The site shows no total for "
                      "this table in the live page; total is derived from the rows/pager."))

        return self._cached(cache_key, load)

    # ── compromised optional tabs (structured error only) ──
    def _compromised_tab(self, url: str, what: str) -> dict:
        """Fetch an optional tab only to detect its response; never parse it if compromised."""
        raw, err = self._fetch_html(url, what)
        if err:
            return err
        return self._err(
            f"{what}: registry.comcom.ge served non-compromised content whose table layout is not "
            "wrapped (the tab is documented as compromised/unverified)", "layout_changed",
            source_url=url)

    def permissions(self, page: int = 1, kind="all") -> dict:
        """Usage-rights tab (Permissions.aspx?PerTypeID=0|1|15) — currently compromised spam.

        Returns a structured blocked_compromised error; never parses or exposes the response.
        """
        bad = self._bad_page(page)
        if bad:
            return self._err(bad, "bad_input")
        kmap = {"all": 0, "0": 0, "numbering": 1, "1": 1, "frequency": 15, "15": 15}
        k = _clean_str(kind).lower() or "all"
        if k not in kmap:
            return self._err(f"kind must be all|numbering|frequency or 0|1|15, got {kind!r}",
                             "bad_input")
        url = f"{self.BASE}/Permissions.aspx?PerTypeID={kmap[k]}"
        return self._compromised_tab(url, "ComCom permissions tab")

    def authorizations(self, kind: str = "ec", page: int = 1) -> dict:
        """Authorization tabs (EC/BA/Av/Vc) — currently compromised spam.

        Returns blocked_compromised without parsing the response.
        """
        bad = self._bad_page(page)
        if bad:
            return self._err(bad, "bad_input")
        paths = {"ec": "ECAuthorizations.aspx", "ba": "BAuthorizations.aspx",
                 "av": "AvAuthorizations.aspx", "vc": "VcAuthorizations.aspx"}
        k = _clean_str(kind).lower()
        if k not in paths:
            return self._err(f"kind must be one of {sorted(paths)}, got {kind!r}", "bad_input")
        url = f"{self.BASE}/{paths[k]}"
        return self._compromised_tab(url, f"ComCom {k} authorizations tab")

    def licence_operations(self, page: int = 1) -> dict:
        """Licence-transfer operations tab (LicOperations.aspx) — currently compromised spam."""
        bad = self._bad_page(page)
        if bad:
            return self._err(bad, "bad_input")
        url = f"{self.BASE}/LicOperations.aspx"
        return self._compromised_tab(url, "ComCom licence operations tab")


# ══════════════════════════════════════════════════════════════════════════════
#  live test (real internet — one page/query per site; never Organisation.aspx)
# ══════════════════════════════════════════════════════════════════════════════

def _live_test() -> bool:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ok_all = True

    def check(label, cond, detail=""):
        nonlocal ok_all
        ok_all &= bool(cond)
        print(f"  {'OK ' if cond else 'FAIL'} {label}" + (f"  [{detail}]" if detail else ""))

    print("\n== anticorruption_registers_api live test (paced 1.5 s/instance)")

    print("\n-- FitrAPI (fitreg.napr.gov.ge)")
    f = FitrAPI()
    ent = f.entities(page=1)
    eitems = ent.get("items") or []
    check("entities(page=1)", "error" not in ent and eitems and ent.get("total", 0) > 100,
          f"total={ent.get('total')} count={len(eitems)} "
          f"first={eitems[0].get('name') if eitems else ent.get('error')}")
    apps = f.applications(page=1)
    aitems = apps.get("items") or []
    check("applications(page=1)", "error" not in apps and aitems and apps.get("total", 0) > 100,
          f"total={apps.get('total')} count={len(aitems)} "
          f"first={aitems[0].get('reg_num') if aitems else apps.get('error')}")
    if eitems:
        det = f.entity(eitems[0]["id"], eitems[0]["roa"])
        check("entity(first row)", "error" not in det and det.get("name"),
              f"name={det.get('name') if 'error' not in det else det.get('error')} "
              f"apps={len(det.get('applications_by_year') or [])}")
    else:
        check("entity(first row)", False, "no list row")

    print("\n-- NbePublicNoticesAPI (nbe.gov.ge, metadata only)")
    n = NbePublicNoticesAPI()
    pub = n.publications(page=1)
    nitems = pub.get("items") or []
    check("publications(page=1)",
          "error" not in pub and nitems and pub.get("total", 0) > 100
          and pub.get("last_page") and pub.get("metadata_only") is True,
          f"total={pub.get('total')} last_page={pub.get('last_page')} "
          f"count={len(nitems)} first={nitems[0].get('date') if nitems else pub.get('error')}")

    print("\n-- ComcomRegistryAPI (registry.comcom.ge; Organisation.aspx never requested)")
    c = ComcomRegistryAPI()
    lic = c.licences(lic_type="all", page=1)
    litems = lic.get("items") or []
    check("licences(all, page=1)", "error" not in lic and litems and lic.get("total", 0) > 10,
          f"total={lic.get('total')} count={len(litems)} "
          f"first={litems[0].get('lic_no') if litems else lic.get('error')}")
    sez = c.seizures(page=1)
    sitems = sez.get("items") or []
    check("seizures(page=1)", "error" not in sez and len(sitems) >= 1,
          f"count={len(sitems)} first={sitems[0].get('company') if sitems else sez.get('error')}")
    check("Organisation.aspx refused before any request",
          c._guard_url("https://registry.comcom.ge/Organisation.aspx") is not None)

    print("\nALL PASSED" if ok_all else "\nSOME CHECKS FAILED")
    return ok_all


if __name__ == "__main__":
    sys.exit(0 if _live_test() else 1)
