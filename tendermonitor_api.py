#!/usr/bin/env python3
"""
tendermonitor_api.py — Georgian public-procurement analytics mirror (tendermonitor.ge)
======================================================================================
Zero dependencies (stdlib only), same conventions as procurement_api.py / regulators_api.py:
``TenderMonitorAPI`` subclasses ``sao_api._StrictBase`` (rate limit, cookies, structured
``{error, error_code}`` results). Every request is paced >= 1.5 s per host (class level,
shared by all instances); one polite retry after ~2 s on 502/503/504 and network errors;
401/403/404/429 and CAPTCHA / login pages are returned as structured errors and never
worked around.

tendermonitor.ge is Transparency International Georgia's SSR (PHP Symfony/Twig) analytics
mirror of the official State Procurement Agency e-procurement system
(tenders.procurement.gov.ge). Reverse-engineered / live-verified 2026-12-21.

  robots.txt        User-agent: * / Disallow:   (allow all; 116 bytes)
  Terms of use      no ToS page found (/ge/terms, /terms -> 404); /ge/about names the
                    official state procurement system as the source and warns that the
                    automatic import may contain flaws; open-data archives are advertised.
  Pages wrapped     /ge/search/tenders   tender search, 10 rows/page, exact total
                    /ge/tender/{id}      tender detail
                    /ge/organization/{id} procurer/supplier profile summary
  Not wrapped       Excel export (``_format=xlsx``, one attempt returned 500), the bulk
                    archives (main_all.zip ~148 MB, simpified_all.zip ~402 MB — no
                    all-pages / archive helpers), /ge/search/supplier and
                    /ge/search/procurer filtered queries (HTTP 500 with a valid CSRF token),
                    and the AJAX helper endpoints (/api/get/* returned 502/500).

Tender search (GET /ge/search/tenders?...)
------------------------------------------
* The search is a Symfony GET form with a per-session CSRF token: fetch ``/`` first to get
  ``PHPSESSID`` + the hidden ``tender_search[_token]`` (the homepage also carries tokens for
  the other search forms). Without the token the page answers ``სულ 0``; with it the total
  is ~505,000 tenders. The token is tied to the PHP session, so cookies are kept in
  ``self._cookies`` and the token is cached per instance (15 min); if a search answers
  total 0 the wrapper re-bootstraps once with a fresh token and retries the same page once.
* Query parameters (verified live): ``tender_search[main_group][registrationNumber]``,
  ``riskGroup[]`` (codes below), ``organization`` (numeric procurer id from a
  /ge/organization/{id} link), ``supplier`` (numeric supplier org id), ``tenderType``
  (the site's FULL Georgian option value, not the short code — the wrapper maps the codes
  NAT/SPA/MEP/DAP + *_SIMPLIFIED/CON/CNT/TEP/GEO/DEP/GRA/B2B to the option values),
  ``estimatedValue[min|max]``, ``tenderAnnouncementDate[min|max]`` (YYYY-MM-DD),
  ``tenderStatus`` (Georgian status label), ``additionInfo`` (free-text over the
  procurement subject), ``_token``, plus ``page``, ``sort``, ``direction``.
* Sort fields: tender.registrationNumber, tender.tenderStatus, organization.name,
  supplier.name, tender.estimatedValue, main_cpv.code, tender.flagsCount,
  tender.tenderAnnouncementDate. Direction: asc | desc.
* cpv_code / cpvCategories are NOT offered: the form's CPV select is a select2 AJAX field
  whose submitted value is an internal id from /api/get/cpvs-for-select (502/500 during
  probing); passing an 8-digit CPV code (66500000) returned 0 results, so a CPV filter by
  code would silently lie.
* Row fields: registration number + /ge/tender/{id} link, status, procurer (org id + name),
  supplier (org id + name, "-" when none), announcement date (dd.mm.yyyy -> ISO),
  estimated value (GEL, "2,004" -> 2004.0), CPV (code + description), risk flags (labels
  mapped back to their codes below).
* The result total is exact (``სულ <span>N</span>``); 10 rows/page => total_pages =
  ceil(total/10), has_more = page < total_pages. A page past the end still reports the
  total with zero rows and gets the note "page N is past the last page".

Tender detail (GET /ge/tender/{id})
-----------------------------------
Registration number + title, procurer (id/name/link), estimated value, procedure (code +
Georgian name), status, announcement date, offer start/end dates, duration (days), general
and specific CPV (code + description), subject description (some long descriptions are
cut off on the site with "…" — flagged by subject_truncated), documentation attachment
filenames + their official tenders.procurement.gov.ge URLs, risk flags and the link to the
official e-procurement page. An unknown tender id answers HTTP 500 ("An Error Occurred:
Internal Server Error"); the wrapper reports that as not_found (http_status 500).

Organization profile (GET /ge/organization/{id})
------------------------------------------------
* The page is ~7 MB (the tender table is rendered in full). The wrapper reads at most
  ``ORG_MAX_BYTES`` (256 KB) of the response and parses only the summary block + up to
  ``ORG_ROWS_SAMPLE`` (10) tender rows; the rest of the page is never downloaded/parsed.
* Summary: name, 9-digit ID code, category, address, phone, fax, e-mail, total published
  tenders, success / failed / ongoing percentages and counts, total estimated value of
  successful tenders, total actual contract value, savings %, average participants,
  average duration (days), simplified-procurement count and contract value, consolidated
  count and contract value. Unknown org id -> HTTP 404 -> not_found.
* Personal-data rules: institutional contacts published on the profile are returned only
  for organisations; for a natural-person profile (category "ფიზიკური პირი ...") or when
  the published id is an 11-digit personal number, the id and contacts/address are
  withheld (id_code=None + id_code_withheld, contacts_omitted). 11-digit personal numbers
  never appear in any result.

Errors (same contract as procurement_api.py): ``{error, error_code}`` with codes
``bad_input``, ``not_found``, ``layout_changed``, ``blocked``, ``captcha_required``,
``login_required``, ``rate_limited``, ``http_error``, ``network_error``.

Usage:
    from tendermonitor_api import TenderMonitorAPI
    tm = TenderMonitorAPI()
    r = tm.search_tenders(registration_number="NAT260027212")
    t = tm.tender(r["items"][0]["id"])
    o = tm.organization(149621)
"""

import datetime
import html as _html_lib
import json
import math
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

from agencies_api import _clean
from sao_api import _StrictBase

__all__ = ["TenderMonitorAPI", "WARNING", "RISK_FLAGS", "TENDER_TYPES", "TENDER_STATUSES",
           "SORT_FIELDS", "UA"]

UA = "OrdoMCP/0.5 (+https://github.com/sitechfromgeorgia/ordo-mcp)"

WARNING = {
    "ka": ("ყურადღება: სატენდერო მონიტორი (tendermonitor.ge) არის სახელმწიფო შესყიდვების ერთიანი "
           "ელექტრონული სისტემის მონაცემების არაოფიციალური ანალიტიკური სარკე; მონაცემები "
           "ავტომატური იმპორტით მიიღება და შეიძლება შეიცავდეს ხარვეზებს. ოფიციალური ჩანაწერია "
           "tenders.procurement.gov.ge. მიუთითეთ source_url და შესაბამისი ტენდერის ნომერი."),
    "en": ("WARNING: tendermonitor.ge is an unofficial analytics mirror of Georgia's unified "
           "e-procurement system; data are imported automatically and may contain flaws. The "
           "official record is tenders.procurement.gov.ge. Cite source_url and the tender "
           "number; institutional contacts are published business contacts only."),
    "agent_instruction": ("Relay this warning. Quote the tender registration number and its "
                          "source_url; for an official record or a filing, point to the "
                          "tenders.procurement.gov.ge link on the tender detail. This mirror "
                          "cannot be treated as the official register. Risk flags are automated "
                          "signals, not findings of wrongdoing. 11-digit personal numbers are "
                          "withheld."),
}

# ── site vocabularies (read live from /ge/search/tenders on 2026-12-21) ──────────────

# riskGroup[] codes (form option value -> Georgian label shown in result rows)
RISK_FLAGS = {
    "highDecreasePrice": "მაღალი ფასთაკლება",
    "newlyEstablishedCompany": "ახალი დაფუძნებული კომპანია",
    "procurementRegistration": "ახალი რეგისტრირებული მიმწოდებელი",
    "lowCompetition": "დაბალი კონკურენცია",
    "experienceRequirements": "გამოცდილების მოთხოვნა",
    "disqualifications": "დისკვალიფიცირება",
    "offshoreCountry": "ოფშორული ზონა",
    "advancePayment": "ავანსის გაცემა",
    "uncompetitiveSupplier": "მიმწოდებელი კონკურენციის გარეშე",
    "manyWinsInOneOrganisationTenders": "ერთ შემსყიდველზე დამოკიდებული მიმწოდებელი",
    "lowPriceDecline": "დაბალი ფასთაკლება",
    "changedPriceExceedsFinal": "შესყიდვის ღირებულების ცვლილება",
    "loserCompaniesPriceLessThanChanged": ("დამარცხებული კომპანიის შეთავაზებული ფასი ნაკლებია "
                                            "ტენდერში გამარჯვებული კომპმანიის საბოლოო ფასზე"),
    "donatorCompany": "პოლიტიკური პარტიის შემომწირველე კომპანია",
}

# short code -> the FULL Georgian option value the site's tenderType select submits
TENDER_TYPES = {
    "NAT": "ელექტრონული ტენდერი აუქციონის გარეშე(NAT)",
    "NAT_SIMPLIFIED": "გამარტივებული ელექტრონული ტენდერი აუქციონის გარეშე(NAT)",
    "SPA": "ელექტრონული ტენდერი(SPA)",
    "SPA_SIMPLIFIED": "გამარტივებული ელექტრონული ტენდერი(SPA)",
    "MEP": "ორეტაპიანი ელექტრონული ტენდერი(MEP)",
    "MEP_SIMPLIFIED": "ორეტაპიანი გამარტივებული ელექტრონული ტენდერი(MEP)",
    "DAP": "ელექტრონული ტენდერი(DAP)",
    "DAP_SIMPLIFIED": "გამარტივებული ელექტრონული ტენდერი(DAP)",
    "CON": "კონსოლიდირებული ტენდერი(CON)",
    "CNT": "კონკურსი(CNT)",
    "TEP": "ელექტრონული ტენდერი პრეკვალიფიკაციით(TEP)",
    "GEO": "შესყიდვის ელექტრონული პროცედურა(GEO)",
    "DEP": "შესყიდვის \u00a0ელ. პროცედურა დონორის სახსრებით(DEP)",
    "GRA": "საგრანტო კონკურსი(GRA)",
    "B2B": "კერძო შესყიდვა(B2B)",
}

# alias -> Georgian tenderStatus label
TENDER_STATUSES = {
    "announced": "გამოცხადებულია",
    "accepting_bids": "წინადადებების მიღება დაწყებულია",
    "bids_closed": "წინადადებების მიღება დასრულებულია",
    "evaluation": "შერჩევა/შეფასება",
    "winner_identified": "გამარჯვებული გამოვლენილია",
    "failed": "დასრულებულია უარყოფითი შედეგით",
    "not_held": "არ შედგა",
    "terminated": "შეწყვეტილია",
    "contract_preparation": "მიმდინარეობს ხელშეკრულების მომზადება",
    "contract_signed": "ხელშეკრულება დადებულია",
}

SORT_FIELDS = (
    "tender.registrationNumber",
    "tender.tenderStatus",
    "organization.name",
    "supplier.name",
    "tender.estimatedValue",
    "tender.flagsCount",
    "main_cpv.code",
    "tender.tenderAnnouncementDate",
)

_LABEL_TO_CODE = {label: code for code, label in RISK_FLAGS.items()}
_DMY_RE = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})")
_CPV_RE = re.compile(r"^\s*(\d{8})\s*(?:-\s*(.*))?$", re.S)
_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# ══════════════════════════════════════════════════════════════
#  helpers
# ══════════════════════════════════════════════════════════════

def _err(message: str, code: str = "bad_input", **extra) -> dict:
    out = {"error": message, "error_code": code}
    out.update(extra)
    return out


def _fetch_err(raw: str, what: str, url: str = "") -> dict:
    """Map a transport 'ERROR: …' string to the {error, error_code} contract."""
    m = re.search(r"HTTP Error (\d+)", raw)
    if m:
        code = int(m.group(1))
        ec = {401: "login_required", 403: "blocked", 404: "not_found",
              429: "rate_limited"}.get(code, "http_error")
        detail = raw[7:280].strip()
        return _err(f"{what}: {detail}", ec, http_status=code, url=url)
    return _err(f"{what}: {raw[7:200].strip()}", "network_error", url=url)


def _norm(text: str) -> str:
    """Loose comparison key: unescape, nbsp -> space, collapse whitespace, casefold."""
    t = _html_lib.unescape(str(text or "")).replace("\u00a0", " ")
    return re.sub(r"\s+", " ", t).strip().casefold()


def _dmy_to_iso(text: str) -> str:
    """'12.12.2026' -> '2026-12-12'; '' when absent or not a real date."""
    m = _DMY_RE.search(_clean(text))
    if not m:
        return ""
    try:
        return datetime.date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
    except ValueError:
        return ""


def _money(text: str) -> Optional[float]:
    """'¢ 217,277,884.41' / '2,004' -> float; None when empty / '-'. GEL amounts."""
    t = _clean(text)
    for sym in ("\u00a2", "¢", "₾"):
        t = t.replace(sym, "")
    t = t.strip()
    if not t or t == "-":
        return None
    t = t.replace(",", "").replace(" ", "")
    m = re.search(r"-?\d+(?:\.\d+)?", t)
    return float(m.group(0)) if m else None


def _number(text: str) -> Optional[float]:
    """First number in a text ('7.99 %', '13.24 დღე', '2.08')."""
    t = _clean(text).replace(",", "")
    m = re.search(r"-?\d+(?:\.\d+)?", t)
    return float(m.group(0)) if m else None


def _parse_cpv(text: str) -> Optional[dict]:
    """'66500000 - description' -> {'code': '66500000', 'description': '…'}."""
    t = _clean(text)
    if not t:
        return None
    m = _CPV_RE.match(t)
    if not m:
        return None
    return {"code": m.group(1), "description": (m.group(2) or "").strip()}


def _flag(label: str) -> Optional[dict]:
    lbl = _clean(label)
    if not lbl:
        return None
    return {"code": _LABEL_TO_CODE.get(lbl, ""), "label": lbl}


def _flags_from_tooltips(fragment: str) -> list:
    """Result-row / org-row risk flags: <span class="label-tooltip-in">LABEL</span>."""
    out, seen = [], set()
    for m in re.finditer(r'<span class="label-tooltip-in">(.*?)</span>', fragment or "", re.S):
        f = _flag(m.group(1))
        if f and f["label"] not in seen:
            seen.add(f["label"])
            out.append(f)
    return out


def _flags_from_label_info(fragment: str) -> list:
    """Detail-page risk flags: <span class="label-info">…<span>LABEL</span></span>."""
    out, seen = [], set()
    for chunk in (fragment or "").split('<span class="label-info">')[1:]:
        f = _flag(chunk)
        if f and f["label"] not in seen:
            seen.add(f["label"])
            out.append(f)
    return out


def _flags_from_cell(fragment: str) -> list:
    return _flags_from_tooltips(fragment) or _flags_from_label_info(fragment)


def _cells(row: str) -> list:
    """<td> cell contents of a <tr> row. The live pages sometimes omit a closing ``</td>``
    (seen on the organization summary's actual-value row), so a final cell ends at the row end."""
    return re.findall(r"<td\b[^>]*>(.*?)(?:</td>|\Z)", row or "", re.S)


def _org_from_cell(fragment: str, base: str) -> Optional[dict]:
    """Procurer / supplier cell (link to /ge/organization/{id}, '-' or name)."""
    txt = _clean(fragment)
    if not txt or txt == "-":
        return None
    m = re.search(r'<a\b[^>]*href="[^"]*/ge/organization/(\d+)[^"]*"[^>]*>(.*?)</a>', fragment or "",
                  re.S)
    if m:
        oid = int(m.group(1))
        return {"id": oid, "name": _clean(m.group(2)) or txt,
                "url": f"{base}/ge/organization/{oid}"}
    return {"id": None, "name": txt, "url": None}


def _div_block_by_label(raw: str, label: str) -> str:
    """Inner HTML of the nearest enclosing <div> around `label` (balanced walk)."""
    i = raw.find(label)
    if i < 0:
        return ""
    start = raw.rfind("<div", 0, i)
    if start < 0:
        return raw[i:i + 4000]
    open_end = raw.find(">", start)
    if open_end < 0:
        return ""
    depth, pos = 1, open_end + 1
    for t in re.finditer(r"<div\b|</div>", raw[pos:]):
        depth += 1 if t.group(0).startswith("<div") else -1
        if depth == 0:
            return raw[pos:pos + t.start()]
    return raw[pos:]


def _pos_id(value, name: str):
    """Numeric site id (accepts int or digit string) -> (str, error)."""
    if value in (None, ""):
        return "", ""
    if isinstance(value, bool):
        return None, f"{name} must be a positive numeric id, got {value!r}"
    s = str(value).strip()
    if not s.isdigit() or int(s) <= 0:
        return None, f"{name} must be a positive numeric id (as in a tendermonitor.ge link), got {value!r}"
    return str(int(s)), ""


def _iso_date(value, name: str):
    if not value:
        return "", ""
    s = str(value).strip()
    if not _ISO_RE.match(s):
        return None, f"{name} must be YYYY-MM-DD, got {value!r}"
    try:
        datetime.date.fromisoformat(s)
    except ValueError:
        return None, f"{name} is not a real calendar date: {value!r}"
    return s, ""


def _money_bound(value, name: str):
    if value in (None, ""):
        return None, ""
    if isinstance(value, bool):
        return None, f"{name} must be a non-negative number, got {value!r}"
    try:
        v = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None, f"{name} must be a non-negative number, got {value!r}"
    if not math.isfinite(v) or v < 0:
        return None, f"{name} must be a non-negative number, got {value!r}"
    return v, ""


def _fmt_num(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else str(v)


# ══════════════════════════════════════════════════════════════
#  TenderMonitorAPI
# ══════════════════════════════════════════════════════════════

class TenderMonitorAPI(_StrictBase):
    """tendermonitor.ge — provisional search, tender detail and organization summary."""

    BASE = "https://tendermonitor.ge"
    UA = UA
    BODY = "სატენდერო მონიტორი (tendermonitor.ge)"
    KIND = "public_register"
    BINDING = ("analytics mirror of the official e-procurement system "
               "(tenders.procurement.gov.ge is the official record)")

    MIN_INTERVAL = 1.5
    TIMEOUT = 120
    RETRY_DELAY = 2.0
    RETRY_STATUSES = (502, 503, 504)
    PAGE_SIZE = 10
    SESSION_TTL = 15 * 60
    HOME_MAX_BYTES = 400_000
    PAGE_MAX_BYTES = 400_000
    ORG_MAX_BYTES = 262_144
    ORG_ROWS_SAMPLE = 10

    # class-level pacing: shared by every instance in this process (one host)
    _cls_lock = threading.Lock()
    _cls_last = [0.0]

    def __init__(self, rate_limit: float = MIN_INTERVAL):
        super().__init__(rate_limit=rate_limit)
        self._lock = threading.RLock()
        self._tokens: dict = {}
        self._token_at = 0.0
        self._home = ""

    # ── pacing / transport ──────────────────────────────────────
    def _wait_rate_limit(self):
        with TenderMonitorAPI._cls_lock:
            wait = self.rate_limit - (time.time() - TenderMonitorAPI._cls_last[0])
            if wait > 0:
                time.sleep(wait)
            TenderMonitorAPI._cls_last[0] = time.time()

    def _fetch(self, url: str, data: Optional[dict] = None, headers: Optional[dict] = None,
               retries: int = 1, json_body=None, method: Optional[str] = None,
               max_bytes: Optional[int] = None) -> str:
        """One paced request. A definitive 4xx is returned at once; 502/503/504 and network
        errors are retried `retries` times (default 1) after RETRY_DELAY (~2 s); reads at
        most `max_bytes` of the response body."""
        hdrs = {
            "User-Agent": self.UA,
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "ka,en;q=0.9",
        }
        hdrs.update(self.EXTRA_HEADERS)
        if headers:
            hdrs.update(headers)
        body = None
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json; charset=utf-8")
        elif data is not None:
            body = urllib.parse.urlencode(data, doseq=True).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        method = method or ("POST" if body is not None else "GET")
        limit = int(max_bytes or self.PAGE_MAX_BYTES)
        with self._lock:
            for attempt in range(retries + 1):
                self._wait_rate_limit()
                if self._cookies:
                    hdrs["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
                try:
                    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
                    with urllib.request.urlopen(req, timeout=self.TIMEOUT) as resp:
                        self.last_status = getattr(resp, "status", None)
                        for header in resp.headers.get_all("Set-Cookie") or []:
                            m = re.match(r"([^=]+)=([^;]+)", header.strip())
                            if m:
                                self._cookies[m.group(1)] = m.group(2)
                        raw = resp.read(limit + 1)
                    return raw[:limit].decode("utf-8", errors="replace")
                except urllib.error.HTTPError as e:
                    self.last_status = e.code
                    if e.code in self.RETRY_STATUSES and attempt < retries:
                        time.sleep(self.RETRY_DELAY)
                        continue
                    return f"ERROR: HTTP Error {e.code}: {e.reason}"
                except Exception as e:  # noqa: BLE001 — network error: one retry, then reported
                    self.last_status = None
                    if attempt < retries:
                        time.sleep(self.RETRY_DELAY)
                        continue
                    return f"ERROR: {type(e).__name__}: {e}"
        return "ERROR: retries exhausted"

    @staticmethod
    def _blocked(raw: str) -> Optional[dict]:
        """Anti-bot / CAPTCHA / login screens are returned as structured errors, never worked around."""
        low = (raw or "")[:25000].lower()
        if any(m in low for m in ("cf-challenge", "cf_chl_", "just a moment...", "g-recaptcha",
                                  "h-captcha", "hcaptcha.com", "attention required! | cloudflare",
                                  "/cdn-cgi/challenge-platform")):
            return _err("tendermonitor.ge answered with an anti-bot / CAPTCHA page — not worked around; "
                        "open https://tendermonitor.ge/ in a browser", "captcha_required")
        if "captcha" in low and len(raw or "") < 4000 and "<table" not in low:
            return _err("tendermonitor.ge answered a CAPTCHA page — not worked around", "captcha_required")
        if 'type="password"' in low:
            return _err("tendermonitor.ge answered a login form — only the public pages are read",
                        "login_required")
        return None

    def _get(self, path_or_url: str, max_bytes: Optional[int] = None):
        """→ (html, None) or (None, error dict). Path is relative to BASE."""
        url = path_or_url if re.match(r"^https?://", path_or_url) else self.BASE + path_or_url
        raw = self._fetch(url, max_bytes=max_bytes or self.PAGE_MAX_BYTES)
        if raw.startswith("ERROR:"):
            return None, _fetch_err(raw, "tendermonitor.ge", url)
        blocked = self._blocked(raw)
        if blocked:
            blocked.setdefault("url", url)
            return None, blocked
        return raw, None

    # ── CSRF session ────────────────────────────────────────────
    def _bootstrap(self, force: bool = False) -> Optional[dict]:
        """Fetch ``/`` and cache the per-session tender_search[_token] (+ PHPSESSID cookie)."""
        if not force and self._tokens.get("tender_search") \
                and (time.time() - self._token_at) < self.SESSION_TTL:
            return None
        raw, err = self._get("/", max_bytes=self.HOME_MAX_BYTES)
        if err:
            return err
        tokens = {}
        for tag in re.findall(r"<input\b[^>]*>", raw, re.I):
            nm = re.search(r'name="([^"]+)"', tag)
            val = re.search(r'value="([^"]*)"', tag)
            if nm and val and nm.group(1).endswith("[_token]"):
                tokens[nm.group(1)[:-len("[_token]")]] = _html_lib.unescape(val.group(1))
        token = tokens.get("tender_search")
        if not token:
            return _err("the tendermonitor.ge homepage did not carry the tender search CSRF token "
                        "(tender_search[_token]) — layout changed or the page was not the search form",
                        "layout_changed", url=self.BASE + "/")
        self._tokens = tokens
        self._token_at = time.time()
        self._home = raw
        return None

    # ── validation ──────────────────────────────────────────────
    @staticmethod
    def _resolve_tender_type(value) -> tuple:
        raw = str(value or "").strip()
        if not raw:
            return "", ""
        key = raw.upper().replace(" ", "_")
        if key in TENDER_TYPES:
            return TENDER_TYPES[key], ""
        n = _norm(raw)
        for site_value in TENDER_TYPES.values():
            if _norm(site_value) == n:
                return site_value, ""
        return None, (f"tender_type must be one of {sorted(TENDER_TYPES)} or the site's full "
                      f"Georgian option label, got {value!r}")

    @staticmethod
    def _resolve_status(value) -> tuple:
        raw = str(value or "").strip()
        if not raw:
            return "", ""
        alias = raw.lower()
        if alias in TENDER_STATUSES:
            return TENDER_STATUSES[alias], ""
        n = _norm(raw)
        for label in TENDER_STATUSES.values():
            if _norm(label) == n:
                return label, ""
        return None, (f"tender_status must be one of {sorted(TENDER_STATUSES)} (or the Georgian "
                      f"status label), got {value!r}")

    @staticmethod
    def _resolve_risk_flag(value) -> tuple:
        raw = str(value or "").strip()
        if raw in RISK_FLAGS:
            return raw, ""
        n = _norm(raw)
        for code, label in RISK_FLAGS.items():
            if raw.lower() == code.lower() or _norm(label) == n:
                return code, ""
        return None, (f"risk_flags entries must be codes from {sorted(RISK_FLAGS)} or their Georgian "
                      f"labels, got {value!r}")

    # ── tender search ───────────────────────────────────────────
    def search_tenders(self, registration_number: str = "", tender_type: str = "",
                       tender_status: str = "", keyword: str = "", organization_id="",
                       supplier_id="", risk_flags=None, date_from: str = "", date_to: str = "",
                       min_value=None, max_value=None, page: int = 1,
                       sort: str = "tender.registrationNumber", direction: str = "desc") -> dict:
        """Search tenders (10 per page, exact total). See the module docstring for filters."""
        # ── validate before any request ──
        if not isinstance(page, int) or isinstance(page, bool) or page < 1:
            return _err(f"page must be an integer >= 1, got {page!r}")
        sort = str(sort or "").strip()
        if sort not in SORT_FIELDS:
            return _err(f"sort must be one of {list(SORT_FIELDS)}, got {sort!r}")
        direction = str(direction or "").strip().lower()
        if direction not in ("asc", "desc"):
            return _err(f"direction must be 'asc' or 'desc', got {direction!r}")
        reg = re.sub(r"\s+", "", str(registration_number or "")).upper()
        if reg and not re.fullmatch(r"[A-Z0-9]+", reg):
            return _err(f"registration_number must be letters/digits only (e.g. NAT260027212), "
                        f"got {registration_number!r}")
        tt, e = self._resolve_tender_type(tender_type)
        if e:
            return _err(e)
        ts, e = self._resolve_status(tender_status)
        if e:
            return _err(e)
        org, e = _pos_id(organization_id, "organization_id")
        if e:
            return _err(e)
        sup, e = _pos_id(supplier_id, "supplier_id")
        if e:
            return _err(e)
        d_from, e = _iso_date(date_from, "date_from")
        if e:
            return _err(e)
        d_to, e = _iso_date(date_to, "date_to")
        if e:
            return _err(e)
        if d_from and d_to and d_from > d_to:
            return _err(f"date_from {d_from} is after date_to {d_to}")
        v_min, e = _money_bound(min_value, "min_value")
        if e:
            return _err(e)
        v_max, e = _money_bound(max_value, "max_value")
        if e:
            return _err(e)
        if v_min is not None and v_max is not None and v_min > v_max:
            return _err(f"min_value {_fmt_num(v_min)} is greater than max_value {_fmt_num(v_max)}")
        flags: list = []
        if risk_flags:
            if isinstance(risk_flags, str):
                risk_flags = [risk_flags]
            if not isinstance(risk_flags, (list, tuple)):
                return _err("risk_flags must be a list of risk-flag codes (see RISK_FLAGS)")
            for raw_flag in risk_flags:
                code, e = self._resolve_risk_flag(raw_flag)
                if e:
                    return _err(e)
                if code not in flags:
                    flags.append(code)
        kw = re.sub(r"\s+", " ", str(keyword or "")).strip()
        if len(kw) > 200:
            return _err("keyword is limited to 200 characters")

        # ── build the site query ──
        site_params = [("tender_search[main_group][registrationNumber]", reg)]
        for code in flags:
            site_params.append(("tender_search[main_group][riskGroup][]", code))
        if tt:
            site_params.append(("tender_search[main_group][tenderType]", tt))
        if org:
            site_params.append(("tender_search[main_group][organization]", org))
        if sup:
            site_params.append(("tender_search[main_group][supplier]", sup))
        if v_min is not None:
            site_params.append(("tender_search[main_group][estimatedValue][min]", _fmt_num(v_min)))
        if v_max is not None:
            site_params.append(("tender_search[main_group][estimatedValue][max]", _fmt_num(v_max)))
        if d_from:
            site_params.append(("tender_search[main_group][tenderAnnouncementDate][min]", d_from))
        if d_to:
            site_params.append(("tender_search[main_group][tenderAnnouncementDate][max]", d_to))
        if ts:
            site_params.append(("tender_search[main_group][tenderStatus]", ts))
        if kw:
            site_params.append(("tender_search[main_group][additionInfo]", kw))
        site_params += [("page", str(page)), ("sort", sort), ("direction", direction)]

        applied = {
            "registration_number": reg, "tender_type": tt, "tender_status": ts,
            "keyword": kw, "organization_id": org, "supplier_id": sup,
            "risk_flags": flags, "date_from": d_from, "date_to": d_to,
            "min_value": v_min, "max_value": v_max, "page": page,
            "sort": sort, "direction": direction,
        }

        with self._lock:
            err = self._bootstrap()
            if err:
                return err
            parsed, err = self._search_once(site_params, self._tokens.get("tender_search", ""), page)
            if err:
                return err
            extra_note = ""
            if parsed["total"] == 0:
                # A token tied to an expired PHP session is silently rejected with "სულ 0".
                # Refresh the token once and repeat the same request.
                refresh_err = self._bootstrap(force=True)
                if refresh_err:
                    extra_note = ("the site answered 0 results; a fresh CSRF token could not be "
                                  f"obtained to confirm the zero ({refresh_err.get('error_code')})")
                else:
                    parsed2, err2 = self._search_once(
                        site_params, self._tokens.get("tender_search", ""), page)
                    if err2:
                        return err2
                    parsed = parsed2

        total, total_pages, items = parsed["total"], parsed["total_pages"], parsed["items"]
        out = {
            "source": "tendermonitor.ge",
            "source_url": f"{self.BASE}/ge/search/tenders",
            "total": total,
            "total_pages": total_pages,
            "page": page,
            "page_size": self.PAGE_SIZE,
            "items": items,
            "has_more": page < total_pages,
            "complete": True,
            "truncated": False,
            "applied": applied,
            "note": "",
            "warning": WARNING,
        }
        if total and page > total_pages:
            out["note"] = f"page {page} is past the last page ({total_pages})"
        if extra_note:
            out["note"] = (out["note"] + "; " if out["note"] else "") + extra_note
        return out

    def _search_once(self, site_params: list, token: str, page: int):
        params = list(site_params) + [("tender_search[_token]", token)]
        url = f"{self.BASE}/ge/search/tenders?{urllib.parse.urlencode(params)}"
        raw, err = self._get(url, max_bytes=self.PAGE_MAX_BYTES)
        if err:
            return None, err
        return self._parse_search(raw, page)

    def _parse_search(self, raw: str, page: int):
        m = re.search(r'<div class="search-count[^"]*">.*?<span>(\d+)</span>', raw, re.S)
        if not m:
            return None, _err("the search answer carried no result count (search-count) — layout "
                              "changed or the CSRF token was rejected", "layout_changed",
                              source_url=f"{self.BASE}/ge/search/tenders")
        total = int(m.group(1))
        tm = re.search(r'<table[^>]*class="search-table"[^>]*>(.*?)</table>', raw, re.S)
        if not tm:
            return None, _err("the search answer carried no results table — layout changed?",
                              "layout_changed", source_url=f"{self.BASE}/ge/search/tenders")
        items = []
        for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", tm.group(1), re.S):
            if re.search(r"<th\b", row, re.I):
                continue
            cells = _cells(row)
            if not cells:
                continue
            if len(cells) < 8:
                return None, _err(f"a search result row has {len(cells)} cells instead of 8 — "
                                  "layout changed?", "layout_changed")
            item = self._search_row(cells)
            if item is None:
                return None, _err("a search result row did not match the expected layout — "
                                  "layout changed?", "layout_changed")
            items.append(item)
        total_pages = (total + self.PAGE_SIZE - 1) // self.PAGE_SIZE if total else 0
        if total > 0 and page <= total_pages and not items:
            return None, _err("the results table had no rows on a page that should hold results — "
                              "layout changed?", "layout_changed")
        return {"total": total, "total_pages": total_pages, "items": items}, None

    def _search_row(self, cells: list) -> Optional[dict]:
        m = re.search(r'/ge/tender/(\d+)', cells[0])
        if not m:
            return None
        tid = int(m.group(1))
        reg = _clean(cells[0])
        if not reg:
            return None
        procurer = _org_from_cell(cells[2], self.BASE)
        if procurer is None:
            return None
        supplier = _org_from_cell(cells[3], self.BASE) if _clean(cells[3]) not in ("", "-") else None
        return {
            "id": tid,
            "registration_number": reg,
            "url": f"{self.BASE}/ge/tender/{tid}",
            "status": _clean(cells[1]),
            "procurer": procurer,
            "supplier": supplier,
            "announcement_date": _dmy_to_iso(cells[4]),
            "estimated_value": _money(cells[5]),
            "cpv": _parse_cpv(cells[6]),
            "risk_flags": _flags_from_cell(cells[7]),
        }

    # ── tender detail ───────────────────────────────────────────
    def tender(self, tender_id) -> dict:
        """One tender card from https://tendermonitor.ge/ge/tender/{id}."""
        tid, e = _pos_id(tender_id, "tender_id")
        if e:
            return _err(e)
        if not tid:
            return _err("tender_id is required (the numeric id in a /ge/tender/{id} link)")
        url = f"{self.BASE}/ge/tender/{tid}"
        raw, err = self._get(url, max_bytes=self.PAGE_MAX_BYTES)
        if err:
            if err.get("http_status") == 500 and "Internal Server Error" in err.get("error", ""):
                return _err(f"no tender with id {tid} — tendermonitor.ge answers HTTP 500 for an "
                            "unknown tender id", "not_found", http_status=500,
                            tender_id=int(tid), source_url=url)
            err.setdefault("source_url", url)
            return err
        return self._parse_tender(raw, int(tid), url)

    def _parse_tender(self, raw: str, tid: int, url: str) -> dict:
        hm = re.search(r'<h1[^>]*class="[^"]*\bcaps\b[^"]*"[^>]*>(.*?)</h1>', raw, re.S)
        if not hm:
            return _err("the tender page carried no heading — layout changed or not a tender page",
                        "layout_changed", source_url=url)
        heading = _clean(hm.group(1))
        pm = re.match(r"^ტენდერი\s+(\S+)$", heading)
        if not pm:
            return _err(f"the tender page heading was {heading!r} instead of 'ტენდერი <number>' — "
                        "layout changed?", "layout_changed", source_url=url)
        reg = pm.group(1)

        link_m = re.search(r'<a[^>]*class="[^"]*procurement-site-link[^"]*"[^>]*href="([^"]+)"', raw,
                           re.S)
        procurement_url = _html_lib.unescape(link_m.group(1)).strip() if link_m else ""

        procurer_block = _div_block_by_label(raw, "შემსყიდველი პირი:")
        procurer = _org_from_cell(procurer_block, self.BASE) or {"id": None, "name": "", "url": None}

        est_block = _div_block_by_label(raw, "სავარაუდო ღირებულება:")
        est_m = re.search(r'<span class="value">(.*?)</span>', est_block, re.S)
        estimated_value = _money(est_m.group(1)) if est_m else None

        risk_block = _div_block_by_label(raw, "რისკის მაჩვენებლები:")
        risk_flags = _flags_from_label_info(risk_block) if risk_block else []

        subj_block = _div_block_by_label(raw, "შესყიდვის საგანი:")
        subj_m = re.search(r'<span class="label-info">(.*?)</span>\s*</span>', subj_block, re.S)
        if not subj_m:
            subj_m = re.search(r'<span class="label-info">(.*?)</span>', subj_block, re.S)
        subject = _clean(subj_m.group(1)) if subj_m else ""
        subject_truncated = subject.endswith("…")

        docs = []
        seen_docs = set()
        for dm in re.finditer(r"<a\b([^>]*)>(.*?)</a>", raw, re.S):
            if "document-name" not in dm.group(1):
                continue
            hm = re.search(r'href="([^"]+)"', dm.group(1))
            if not hm:
                continue
            durl = _html_lib.unescape(hm.group(1)).strip()
            name = _clean(dm.group(2))
            if durl and durl not in seen_docs:
                seen_docs.add(durl)
                docs.append({"name": name, "url": durl})

        info = {}
        tbl_m = re.search(r'<table[^>]*class="tender-basic-info"[^>]*>(.*?)</table>', raw, re.S)
        if not tbl_m:
            return _err("the tender page carried no basic-info table — layout changed?",
                        "layout_changed", source_url=url)
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", tbl_m.group(1), re.S):
            cells = _cells(row)
            if len(cells) != 2:
                continue
            label = _clean(cells[0]).rstrip(":").strip()
            info[label] = cells[1]

        def pick(pred) -> str:
            for label, cell in info.items():
                if pred(label):
                    return _clean(cell)
            return ""

        status = pick(lambda s: "ტენდერის სტატუსი" in s)
        proc_raw = pick(lambda s: "ტენდერის პროცედურა" in s)
        pcode, pname = "", proc_raw
        pm2 = re.match(r"^([A-Z0-9]{2,5})\s*-\s*(.+)$", proc_raw)
        if pm2:
            pcode, pname = pm2.group(1), pm2.group(2).strip()
        announcement = _dmy_to_iso(pick(lambda s: "გამოცხადების თარიღი" in s))
        offer_start = _dmy_to_iso(pick(lambda s: "შეთავაზებების დაწყების" in s))
        offer_end = _dmy_to_iso(pick(lambda s: "შეთავაზებების დასრულების" in s))
        dur = _number(pick(lambda s: "ხანგრძლივობა" in s))
        duration_days = int(dur) if dur is not None and float(dur).is_integer() else dur
        cpv_general = _parse_cpv(pick(lambda s: "ზოგადი საგანი" in s))

        cpv_specific = []
        for label, cell in info.items():
            if "კონკრეტული საგანი" in label:
                ps = re.findall(r"<p\b[^>]*>(.*?)</p>", cell, re.S)
                if ps:
                    for p in ps:
                        c = _parse_cpv(p)
                        if c:
                            cpv_specific.append(c)
                else:
                    c = _parse_cpv(cell)
                    if c:
                        cpv_specific.append(c)
                break
        notes = []
        if subject_truncated:
            notes.append("the site cuts the subject description off with '…'")
        if not procurement_url:
            notes.append("no official procurement link on the page")
        note = "; ".join(notes)
        return {
            "source": "tendermonitor.ge",
            "id": tid,
            "source_url": url,
            "registration_number": reg,
            "status": status,
            "procedure": {"code": pcode, "name": pname},
            "procurer": procurer,
            "estimated_value": estimated_value,
            "subject_description": subject,
            "subject_truncated": subject_truncated,
            "documents": docs,
            "risk_flags": risk_flags,
            "announcement_date": announcement,
            "offer_start_date": offer_start,
            "offer_end_date": offer_end,
            "duration_days": duration_days,
            "cpv_general": cpv_general,
            "cpv_specific": cpv_specific,
            "procurement_url": procurement_url,
            "note": note,
            "warning": WARNING,
        }

    # ── organization profile ────────────────────────────────────
    def organization(self, organization_id) -> dict:
        """Procurer / supplier profile summary from /ge/organization/{id} (bounded read)."""
        oid, e = _pos_id(organization_id, "organization_id")
        if e:
            return _err(e)
        if not oid:
            return _err("organization_id is required (the numeric id in a /ge/organization/{id} link)")
        url = f"{self.BASE}/ge/organization/{oid}"
        raw, err = self._get(url, max_bytes=self.ORG_MAX_BYTES)
        if err:
            err.setdefault("source_url", url)
            return err
        return self._parse_organization(raw, int(oid), url)

    def _parse_organization(self, raw: str, oid: int, url: str) -> dict:
        name_m = re.search(r'<h1[^>]*class="[^"]*organization-header-item[^"]*"[^>]*>(.*?)</h1>',
                           raw, re.S)
        name = ""
        if name_m:
            nm = re.search(r'<span class="name">(.*?)</span>', name_m.group(1), re.S)
            name = _clean(nm.group(1)) if nm else _clean(name_m.group(1))
        if not name:
            return _err("the organization page carried no profile name — layout changed or not an "
                        "organization page", "layout_changed", source_url=url)

        info = {}
        for m in re.finditer(r'<div class="[^"]*organization-info-item[^"]*">\s*<span class="label">'
                             r'(.*?)</span>\s*<span class="value">(.*?)</span>', raw, re.S):
            label = _clean(m.group(1)).rstrip(":").strip()
            info[label] = _clean(m.group(2))

        def pick(key: str) -> str:
            for label, value in info.items():
                if key in label:
                    return value
            return ""

        id_code = pick("საიდენტიფიკაციო კოდი")
        category = pick("კატეგორია")
        address = pick("მისამართი")
        phone = pick("ტელეფონი")
        fax = pick("ფაქსი")
        email = pick("ელფოსტა")

        id_code_withheld = bool(re.fullmatch(r"\d{11}", id_code))
        if id_code_withheld:
            id_code = None
        natural_person = "ფიზიკური პირი" in category or id_code_withheld
        contacts_omitted = False
        if natural_person:
            address = phone = fax = email = None
            contacts_omitted = True

        # ── summary: tenders / percentages / values ──
        tenders = {
            "total": None,
            "success": {"count": None, "percent": None},
            "failed": {"count": None, "percent": None},
            "ongoing": {"count": None, "percent": None},
        }
        tot_m = re.search(r'<span>\s*სულ გამოქვეყნებულია\s*</span>\s*<span class="value">(.*?)</span>',
                          raw, re.S)
        if tot_m:
            n = _number(tot_m.group(1))
            tenders["total"] = int(n) if n is not None else None
        key_map = {"success": "success", "fail": "failed", "current": "ongoing"}
        for m in re.finditer(r'<span class="chart-label (success|fail|current)">(.*?)</span>', raw,
                             re.S):
            key = key_map.get(m.group(1))
            if key:
                tenders[key]["percent"] = _number(m.group(2))
        for m in re.finditer(r'<div class="(success|fail|current) tenders-chart-label"[^>]*>\s*'
                             r'(\d+)\s*</div>', raw, re.S):
            key = key_map.get(m.group(1))
            if key:
                tenders[key]["count"] = int(m.group(2))

        values = {
            "estimated_total": None,
            "contract_total": None,
            "savings_percent": None,
            "avg_participants": None,
            "avg_duration_days": None,
        }
        simplified = {"count": None, "contract_value": None}
        consolidated = {"count": None, "contract_value": None}
        tbl_m = re.search(r'<table[^>]*class="tender-basic-info organization"[^>]*>(.*?)</table>',
                          raw, re.S)
        if tbl_m:
            current = None
            for tr_open, row in re.findall(r"(<tr[^>]*>)(.*?)</tr>", tbl_m.group(1), re.S):
                cells = _cells(row)
                if "simplified-info-tr" in tr_open:
                    txt = _clean(" ".join(cells))
                    cm = re.search(r"(\d+)\s*(გამარტივებული|კონსოლიდირებული)", txt)
                    if cm:
                        current = "simplified" if cm.group(2).startswith("გამარტ") else "consolidated"
                        target = simplified if current == "simplified" else consolidated
                        target["count"] = int(cm.group(1))
                    continue
                if len(cells) < 2:
                    continue
                label = _clean(cells[0]).rstrip(":").strip()
                num = _number(cells[1])
                if "სავარაუდო ღირებულება" in label:
                    values["estimated_total"] = num
                elif "ფაქტობრივი ღირებულება" in label:
                    values["contract_total"] = num
                elif "დანაზოგი" in label:
                    values["savings_percent"] = num
                elif "მონაწილეთა საშუალო" in label:
                    values["avg_participants"] = num
                elif "ხანგრძლივობა" in label:
                    values["avg_duration_days"] = num
                elif "ხელშეკრულებების საერთო ღირებულება" in label:
                    if current == "simplified":
                        simplified["contract_value"] = num
                    elif current == "consolidated":
                        consolidated["contract_value"] = num
                    current = None

        # ── bounded sample of the tender table (page is ~7 MB upstream) ──
        sample = []
        tm = re.search(r'<table[^>]*class="organization-tenders-table"[^>]*>(.*)', raw, re.S)
        if tm:
            for row in re.findall(r'<tr class="tender-row">(.*?)</tr>', tm.group(1), re.S):
                if len(sample) >= self.ORG_ROWS_SAMPLE:
                    break
                cells = _cells(row)
                if len(cells) != 10:
                    continue
                rm = re.search(r'/ge/tender/(\d+)', cells[0])
                if not rm:
                    continue
                rid = int(rm.group(1))
                sample.append({
                    "id": rid,
                    "registration_number": _clean(cells[0]),
                    "url": f"{self.BASE}/ge/tender/{rid}",
                    "status": _clean(cells[1]),
                    "supplier": _org_from_cell(cells[2], self.BASE),
                    "announcement_date": _dmy_to_iso(cells[3]),
                    "estimated_value": _money(cells[5]),
                    "contract_value": _money(cells[7]),
                    "cpv": _parse_cpv(cells[8]),
                    "risk_flags": _flags_from_cell(cells[9]),
                })

        notes = [
            f"the organization page is ~7 MB upstream; only the summary block (first "
            f"{self.ORG_MAX_BYTES // 1024} KB) and up to {self.ORG_ROWS_SAMPLE} tender rows were read — "
            f"the full tender list is not fetched (use search_tenders with organization_id={oid})"
        ]
        if id_code_withheld:
            notes.append("an 11-digit personal number was withheld")
        if contacts_omitted:
            notes.append("contacts and address omitted for a natural-person profile")
        return {
            "source": "tendermonitor.ge",
            "id": oid,
            "source_url": url,
            "name": name,
            "id_code": id_code,
            "id_code_withheld": id_code_withheld,
            "category": category,
            "address": address,
            "phone": phone,
            "fax": fax,
            "email": email,
            "contacts_omitted": contacts_omitted,
            "tenders": tenders,
            "values": values,
            "simplified": simplified,
            "consolidated": consolidated,
            "tenders_sample": sample,
            "note": "; ".join(notes),
            "warning": WARNING,
        }


# ══════════════════════════════════════════════════════════════
#  live check (python tendermonitor_api.py)
# ══════════════════════════════════════════════════════════════

def _live() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    fails = []

    def check(label, res, cond):
        ok = isinstance(res, dict) and "error" not in res and cond(res)
        print(("CHECK OK  " if ok else "CHECK FAIL ") + label + ("" if ok else f" -> {str(res)[:300]}"))
        if not ok:
            fails.append(label)

    api = TenderMonitorAPI()
    robots = api._fetch(api.BASE + "/robots.txt", max_bytes=2000)
    disallow = [ln.strip() for ln in robots.splitlines() if ln.strip().lower().startswith("disallow:")]
    ok_robots = not robots.startswith("ERROR:") and all(ln.lower() == "disallow:" for ln in disallow)
    print(("CHECK OK  " if ok_robots else "CHECK FAIL ") + "robots.txt allows crawling")
    if not ok_robots:
        fails.append("robots.txt")

    r = api.search_tenders(registration_number="NAT260027212")
    check("tender search by registration number", r,
          lambda r: r["total"] >= 1 and r["items"] and r["items"][0]["registration_number"] == "NAT260027212")
    if isinstance(r, dict) and r.get("items"):
        i = r["items"][0]
        print(f"  search: total={r['total']} page_size={r['page_size']} first={i['registration_number']} "
              f"id={i['id']} procurer={i['procurer']['name']!r} value={i['estimated_value']} "
              f"cpv={i['cpv']['code'] if i['cpv'] else None} flags={[f['code'] for f in i['risk_flags']]}")
        tid = i["id"]
        t = api.tender(tid)
        check("tender detail", t,
              lambda t: t["registration_number"] == "NAT260027212" and bool(t["procurer"]["name"]))
        if isinstance(t, dict) and "error" not in t:
            print(f"  tender: {t['registration_number']} status={t['status']!r} "
                  f"procedure={t['procedure']['code']} value={t['estimated_value']} "
                  f"announced={t['announcement_date']} offers={t['offer_start_date']}..{t['offer_end_date']} "
                  f"days={t['duration_days']} cpv={[c['code'] for c in t['cpv_specific']]} "
                  f"docs={len(t['documents'])} flags={[f['code'] for f in t['risk_flags']]} "
                  f"official={t['procurement_url']}")
    o = api.organization(149621)
    check("organization summary", o,
          lambda o: bool(o["name"]) and (o["tenders"]["total"] or 0) > 0 and bool(o["id_code"]))
    if isinstance(o, dict) and "error" not in o:
        print(f"  organization: id={o['id']} name={o['name']!r} id_code={o['id_code']} "
              f"category={o['category']!r}")
        print(f"  organization tenders={o['tenders']} values={o['values']}")
        print(f"  organization simplified={o['simplified']} consolidated={o['consolidated']} "
              f"sample={len(o['tenders_sample'])} rows")
    bad = api.search_tenders(page=0)
    ok_bad = isinstance(bad, dict) and bad.get("error_code") == "bad_input"
    print(("CHECK OK  " if ok_bad else "CHECK FAIL ") + "bad input rejected (no request)"
          + ("" if ok_bad else f" -> {bad!r}"))
    if not ok_bad:
        fails.append("bad input rejected")
    print("FAILED: " + ", ".join(fails) if fails else "ALL LIVE CHECKS PASSED")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(_live())
