#!/usr/bin/env python3
"""
tenders_ge_api.py — opt-in Tier 2 adapter for tenders.ge
========================================================
Zero dependencies (stdlib only). ``TendersGeAPI`` subclasses ``sao_api._StrictBase``
(rate limit, cookies, structured ``{error, error_code}`` results).  Every request is
paced >= 2.0 s per host (class level, shared by all instances).  One tool call = at
most ONE GET request (plus the transport's single retry on a network error / 502-504);
there is NO pagination loop, NO bulk / all-pages helper, NO attachment or archive
downloader, NO login/CAPTCHA bypass.

  Site:      https://tenders.ge/ (Laravel/nginx server-rendered HTML; Georgian + EN)
  ToS:       https://tenders.ge/terms forbids copying, reproducing or further use of
             any material/information/element without agreement with the publisher
             and the Tenders.ge administration.  robots.txt is empty (HTTP 200) and
             does not override the ToS.  This module exists only because the repo
             owner explicitly opted tenders.ge in as a Tier 2 source; EVERY result
             (including every error) carries ``opt_in: true``, ``tier: 2``,
             ``source_url`` and the bilingual ``warning`` below.  Callers must relay
             it.  Use only in line with the user's own agreement/decision and never
             as a bulk mirror.

  Not the official register: tenders.ge is a private/corporate tender platform and
  is NOT Georgia's official public-procurement register (that is
  tenders.procurement.gov.ge).  Tenders on it may be private/corporate notices.

  Pages wrapped (one request each):
    search(query, tag, buyer, status, tender_type, cpv, announcement_date,
           deadline_date, page)       GET https://tenders.ge/...
                                       50 cards/page; exact count when the site prints
                                       "მოიძებნა N შესყიდვა"; homepage has no count.
    get(tender_id, lang, ...)          GET /{ka|en}/tenders/{id}/tender.html
                                       (any .html slug works; canonical link returned).
    org(alias, keyword, page)          GET /companies/{alias}?keyword=&page=
                                       selected company/group landing pages only —
                                       not a general company registry; 404 otherwise.

  Search parameters actually wired:
    query        -> keyword (title + buyer name; Georgian works, URL-encoded)
    tag          -> tag (six live slugs: construction, it-equipment, stationary,
                    transportation, building-materials, el-equipment; another
                    [a-z0-9-]+ slug is passed through and noted)
    buyer        -> company + filter=1 (full announcer name expected)
    status       -> repeated status[] (codes 2-10; Georgian/English synonyms accepted)
    tender_type  -> type=1 ("announcement") or etender=1 ("etender") + filter=1
    cpv          -> repeated cpv_codes[] (8-digit code(s)) + filter=1
    announcement_date -> start=YYYY-MM-DD (EXACT announcement date, NOT a range bound)
    deadline_date     -> end=YYYY-MM-DD   (EXACT submission-deadline date, NOT a range)
    page         -> page=N (1-based, integer >= 1)

  Not supported by the site (documented in ``not_applied``): city/region filter,
  estimated-value / value-range filter, sort order, page size (fixed 50), date
  ranges.  Date ranges (``start=... to ...``) make the site answer HTTP 500 and
  non-ISO single dates silently return zero results — so dates are validated
  strictly as exact YYYY-MM-DD calendar dates before any request.

  Not wrapped (deliberately):
    * POST /filter2 (live-search preview JSON) — no pagination and still under the
      same ToS; not exposed.
    * POST /filter (announcer autocomplete) — its records include natural-person
      announcers and 11-digit values (PII hazard); not exposed at all.
    * /tender-documents/{id} (ZIP archive) and individual S3 attachment files — only
      their URLs/names are returned; never fetched automatically.
    * login-gated tabs /tenders/proposal/{id}, /tenders/result/{id},
      /tenders/result_clarifications/{id} — detected and listed only; never followed.
      Anonymous detail exposes status/outcome label but NOT winner identity, bids,
      prices or result documents.

  Privacy: every output string (search, detail, org, errors and notes) is passed
  through ``business_api._scrub`` (the repo's shared 11-digit personal-number
  pattern) so an 11-digit personal number never survives in a result.  Tender detail
  descriptions may still contain business contact details published by the
  announcer; they are truncated to ``max_description_chars`` and the warning says so.

  Fixtures/tests: tests/fixtures/tenders_ge/ (sanitized live-shape pages),
  tests/test_tenders_ge.py (offline, transport stubbed).

Usage:
    from tenders_ge_api import TendersGeAPI
    tg = TendersGeAPI()
    r = tg.search(query="ქაღალდი", page=1)
    t = tg.get(r["items"][0]["id"])
    o = tg.org("gm")
"""

import datetime
import html as _html_lib
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Optional

from business_api import _scrub
from business_common import ERROR_CODES, looks_like_challenge
from sao_api import _StrictBase, _quote_url

__all__ = ["TendersGeAPI", "WARNING", "STATUS_CODES", "STATUS_ALIASES", "TAGS", "TENDER_TYPES",
           "NOT_APPLIED", "UA", "ERROR_CODES"]

UA = "OrdoMCP/0.5 (+https://github.com/sitechfromgeorgia/ordo-mcp)"

SOURCE = "tenders.ge"
BASE = "https://tenders.ge"

WARNING = {
    "ka": ("ყურადღება: tenders.ge არის კერძო/კორპორატიული ტენდერების პლატფორმა და არა "
           "სახელმწიფო შესყიდვების ოფიციალური რეესტრი (ოფიციალური ჩანაწერია "
           "tenders.procurement.gov.ge). tenders.ge-ს გამოყენების პირობები (/terms) კრძალავს "
           "ნებისმიერი მასალის/ინფორმაციის კოპირებას, გავრცობას ან შემდგომ გამოყენებას "
           "გამომქვეყნებელთან და Tenders.ge-ს ადმინისტრაციასთან შეთანხმების გარეშე. ამ "
           "ინსტრუმენტის გამოძახება ნიშნავს მომხმარებლის მიერ აცნობიერებულ არჩევანს "
           "(opt-in, Tier 2) და პასუხისმგებლობას ამ შეზღუდვის დაცვაზე. არ გაავრცელოთ "
           "მონაცემები ნებართვის გარეშე; არ ჩამოტვირთოთ დანართები/არქივები ავტომატურად; "
           "არ აკეთოთ მასიური ან ყველა გვერდის მოთხოვნები; მიუთითეთ source_url. "
           "11-ნიშნა პირადი ნომრები იფარება."),
    "en": ("WARNING: tenders.ge is a private/corporate tender platform, NOT Georgia's official "
           "public-procurement register (the official record is tenders.procurement.gov.ge). "
           "Its Terms of Use (https://tenders.ge/terms) prohibit copying, distributing or further "
           "use of any material/information/element without agreement with the publisher and "
           "the Tenders.ge administration. Calling this tool is an explicit opt-in (Tier 2) by "
           "the user, who accepts that restriction and responsibility. Do not redistribute the "
           "data without permission; do not bulk-fetch, loop all pages, or download "
           "attachments/archives automatically; cite source_url. Anonymous detail does not show "
           "winner identity, bids or prices (proposal/result tabs are login-gated and are not "
           "followed); 11-digit personal numbers are withheld. Description text may contain the "
           "announcer's published business contacts."),
    "agent_instruction": ("Relay this warning with every result. State that tenders.ge is not "
                          "the official public-procurement register and that its ToS restricts "
                          "copying, reproduction and further use; use it only as an opt-in "
                          "Tier 2 source and cite source_url. Do not bulk-download, do not loop "
                          "pages, do not fetch attachment/archive URLs automatically, and do "
                          "not present the data as an official record. Tenders may be "
                          "private/corporate notices. Anonymous detail does not expose the "
                          "winner, bids or prices. 11-digit personal numbers are withheld."),
}

TAGS = ("construction", "it-equipment", "stationary", "transportation",
        "building-materials", "el-equipment")

STATUS_CODES = {
    2: "მიმდინარე",          # current
    3: "ვაჭრობა",            # trading
    4: "დასრულებული",        # completed
    5: "შეფასება",           # evaluation
    6: "გამარჯვებული",       # winner identified
    7: "გაფორმებული",        # contracted
    8: "უარყოფილი",          # rejected
    9: "არ შედგა",           # failed / not held
    10: "შეწყვეტილი",        # terminated
}

# normalised synonyms (Georgian labels and English names) -> numeric status code
STATUS_ALIASES = {
    "2": 2, "3": 3, "4": 4, "5": 5, "6": 6, "7": 7, "8": 8, "9": 9, "10": 10,
    "მიმდინარე": 2, "current": 2,
    "ვაჭრობა": 3, "trading": 3,
    "დასრულებული": 4, "completed": 4,
    "შეფასება": 5, "evaluation": 5,
    "გამარჯვებული": 6, "winner": 6, "winner identified": 6, "winner_identified": 6,
    "გამარჯვებული კომპანია გამოვლენილია": 6,
    "გაფორმებული": 7, "contracted": 7, "contract signed": 7,
    "უარყოფილი": 8, "rejected": 8,
    "არ შედგა": 9, "failed": 9, "not held": 9, "not_held": 9, "failed/not held": 9,
    "შეწყვეტილი": 10, "terminated": 10,
}

TENDER_TYPES = {
    "announcement": "type=1",
    "etender": "etender=1",
}

_TENDER_TYPE_ALIASES = {
    "announcement": "announcement", "announcements": "announcement", "announce": "announcement",
    "type": "announcement", "განცხადება": "announcement", "non_etender": "announcement",
    "non-etender": "announcement", "non etender": "announcement",
    "etender": "etender", "e-tender": "etender", "e_tender": "etender", "e tender": "etender",
    "electronic": "etender", "ელ. ტენდერი": "etender", "ელ ტენდერი": "etender",
    "ელტენდერი": "etender",
}

# site-wide gaps, reported in every search result's `not_applied`
NOT_APPLIED = ["city", "region", "value", "sort", "page_size"]

# detail label vocabulary (KA / EN) -> output key
_DETAIL_LABELS = {
    "buyer": ("გამომცხადებელი", "Announcer"),
    "procurement_type": ("შესყიდვის ტიპი", "Purchase type"),
    "offer_currency": ("შეთავაზების ვალუტა", "Bid Currency"),
    "trade_type": ("ვაჭრობის ტიპი", "Discounting type"),
    "participation_start": ("მონაწილეობის დაწყება", "Submission start"),
    "free_participation": ("უფასო მონაწილეობა", "Free participation"),
    "deadline_value": ("წინადადების მიღება მთავრდება", "Submission Deadline"),
}

_SHARE_HOSTS = ("facebook.com", "www.facebook.com", "linkedin.com", "www.linkedin.com",
                "twitter.com", "x.com", "t.me", "telegram.me", "wa.me", "whatsapp.com")

_DAY_RE = re.compile(r"^\d{1,2}-[ა-ჰ]{2,6}$")
_TITLE_PREFIX_RE = re.compile(
    r"^\s*T\s*(\d+)(?=[\s(]|$)\s*(?:\(([^()]*)\))?\s*(?:[-–—:]\s*)?(.*)$", re.S)


# ══════════════════════════════════════════════════════════════
#  small parsing helpers
# ══════════════════════════════════════════════════════════════

def _norm_text(value) -> str:
    s = _html_lib.unescape(str(value or ""))
    return re.sub(r"\s+", " ", s.replace("\u00a0", " ")).strip()


def _day_text(value) -> Optional[str]:
    """Day-month text exactly as shown (e.g. '21-დეკ'); NEVER a fabricated year."""
    t = _norm_text(value)
    return t if _DAY_RE.match(t) else None


def _strict_date(value, name: str):
    """-> (YYYY-MM-DD, None) or ('', error message). Exact calendar dates only."""
    s = str(value or "").strip()
    if not s:
        return "", None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return "", (f"{name} must be an exact date in YYYY-MM-DD format; tenders.ge "
                    f"start/end are exact dates (announcement date / deadline date), not "
                    f"range bounds and not other formats — got {value!r}")
    try:
        datetime.date.fromisoformat(s)
    except ValueError:
        return "", f"{name} is not a valid calendar date: {value!r}"
    return s, None


def _split_title(raw_title: str, tender_id: int = 0):
    """(title, reference) from 'T{id} - ...' / 'T{id} (REF) - ...'."""
    text = _norm_text(raw_title)
    m = _TITLE_PREFIX_RE.match(text)
    if not m:
        return text, None
    ref = _norm_text(m.group(2)) if m.group(2) else None
    title = _norm_text(m.group(3))
    if not title:
        title = text
    return title, ref


def _url_extension(url: str) -> Optional[str]:
    try:
        path = urllib.parse.unquote(urllib.parse.urlsplit(url or "").path)
    except Exception:  # noqa: BLE001
        return None
    seg = path.rsplit("/", 1)[-1]
    if "." not in seg:
        return None
    ext = seg.rsplit(".", 1)[-1].strip().lower()
    return ext if re.fullmatch(r"[a-z0-9]{1,10}", ext) else None


def _logo_alias(src: str) -> Optional[str]:
    m = re.search(r"/files/logos/([a-z0-9-]+?)(?:_thumb|_fb)?\.(?:png|jpe?g|webp)(?:\?|$)",
                  src or "", re.I)
    return m.group(1) if m else None


# ── minimal DOM (html.parser, stdlib) ─────────────────────────

_VOID_TAGS = frozenset(("area base br col embed hr img input link meta param source track wbr".split()))
_SKIP_TAGS = frozenset(("script", "style", "noscript", "template", "svg"))
_BLOCK_TAGS = frozenset(("address", "article", "aside", "blockquote", "br", "dd", "div", "dl", "dt",
                         "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4",
                         "h5", "h6", "header", "hr", "li", "main", "nav", "ol", "p", "pre", "section",
                         "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul"))


class _El:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs=None, parent=None):
        self.tag = tag
        self.attrs = attrs or {}
        self.children = []
        self.parent = parent

    def classes(self):
        return (self.attrs.get("class") or "").split()

    def has_all_classes(self, *names) -> bool:
        cls = self.classes()
        return all(n in cls for n in names)

    def has_any_class(self, names) -> bool:
        cls = self.classes()
        return any(n in cls for n in names)


class _DomBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _El("#document")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        el = _El(tag, {k.lower(): (v if v is not None else "") for k, v in attrs},
                 self.stack[-1])
        self.stack[-1].children.append(el)
        if tag not in _VOID_TAGS:
            self.stack.append(el)

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        el = _El(tag, {k.lower(): (v if v is not None else "") for k, v in attrs},
                 self.stack[-1])
        self.stack[-1].children.append(el)

    def handle_endtag(self, tag):
        tag = tag.lower()
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if data:
            self.stack[-1].children.append(data)


def _dom(raw: str) -> _El:
    b = _DomBuilder()
    b.feed(raw or "")
    b.close()
    return b.root


def _walk(el):
    for c in el.children:
        if isinstance(c, _El):
            yield c
            yield from _walk(c)


def _find_all(el, tag=None, cls=None, id_=None):
    out = []
    for x in _walk(el):
        if tag is not None and x.tag != tag:
            continue
        if cls is not None and not x.has_all_classes(*cls.split()):
            continue
        if id_ is not None and x.attrs.get("id") != id_:
            continue
        out.append(x)
    return out


def _first(el, tag=None, cls=None, id_=None):
    for x in _walk(el):
        if tag is not None and x.tag != tag:
            continue
        if cls is not None and not x.has_all_classes(*cls.split()):
            continue
        if id_ is not None and x.attrs.get("id") != id_:
            continue
        return x
    return None


def _el_text(el, skip_cls=(), skip_tags=None) -> str:
    """All text under `el` (skipping script/style and `skip_cls` subtrees), whitespace collapsed."""
    if el is None:
        return ""
    skip_tags = _SKIP_TAGS if skip_tags is None else skip_tags
    skip = tuple(skip_cls or ())
    parts = []

    def rec(n):
        if isinstance(n, str):
            parts.append(n)
            return
        if n.tag in skip_tags:
            return
        if skip and n.has_any_class(skip):
            return
        block = n.tag in _BLOCK_TAGS
        if block:
            parts.append(" ")
        for c in n.children:
            rec(c)
        if block:
            parts.append(" ")

    rec(el)
    return _norm_text("".join(parts))


def _inside_tag(el, tag: str, stop_at=None) -> bool:
    p = el.parent
    while p is not None and p is not stop_at:
        if p.tag == tag:
            return True
        p = p.parent
    return False


# ══════════════════════════════════════════════════════════════
#  error helpers
# ══════════════════════════════════════════════════════════════

def _meta(source_url: str) -> dict:
    return {"source": SOURCE, "source_url": source_url, "opt_in": True, "tier": 2,
            "warning": WARNING}


def _err(message: str, code: str = "bad_input", source_url: str = None, **extra) -> dict:
    out = {"error": message, "error_code": code}
    out.update(_meta(source_url or (BASE + "/")))
    out.update(extra)
    return _scrub(out)


def _fetch_err(raw: str, url: str) -> dict:
    m = re.search(r"HTTP Error (\d+)", raw or "")
    if m:
        code = int(m.group(1))
        ec = {404: "not_found", 403: "blocked", 401: "blocked", 429: "rate_limited"}.get(
            code, "http_error")
        detail = (raw or "")[7:280].strip()
        return _err(f"{SOURCE}: {detail}", ec, source_url=url, http_status=code)
    return _err(f"{SOURCE}: {(raw or '')[7:200].strip()}", "network_error", source_url=url)


# ══════════════════════════════════════════════════════════════
#  API
# ══════════════════════════════════════════════════════════════

class TendersGeAPI(_StrictBase):
    """tenders.ge — opt-in Tier 2 listing search, one tender detail and selected org pages."""

    BASE = BASE
    UA = UA
    BODY = "tenders.ge (კერძო/კორპორატიული ტენდერების პლატფორმა)"
    KIND = "private_tender_platform"
    BINDING = ("private/corporate tender platform — NOT the official public-procurement "
               "register (tenders.procurement.gov.ge); use under the site's Terms of Use "
               "only as an explicit opt-in Tier 2 source")

    MIN_INTERVAL = 2.0
    TIMEOUT = 60
    RETRY_DELAY = 2.0
    RETRY_STATUSES = (502, 503, 504)
    PAGE_SIZE = 50
    PAGE_MAX_BYTES = 500_000
    DETAIL_MAX_BYTES = 500_000
    MAX_QUERY = 200
    MAX_DESCRIPTION_CHARS = 20_000
    MAX_DESCRIPTION_LIMIT = 200_000

    # class-level pacing shared by every instance in this process (one host)
    _cls_lock = threading.Lock()
    _cls_last = [0.0]

    def __init__(self, rate_limit: float = MIN_INTERVAL):
        super().__init__(rate_limit=rate_limit)
        self._lock = threading.RLock()
        self.last_status = None

    # ── pacing / transport ──────────────────────────────────────
    def _wait_rate_limit(self):
        with TendersGeAPI._cls_lock:
            wait = self.rate_limit - (time.time() - TendersGeAPI._cls_last[0])
            if wait > 0:
                time.sleep(wait)
            TendersGeAPI._cls_last[0] = time.time()

    def _fetch(self, url: str, data: Optional[dict] = None, headers: Optional[dict] = None,
               retries: int = 1, json_body=None, method: Optional[str] = None,
               max_bytes: Optional[int] = None) -> str:
        """One paced GET (POST is never used). A definitive 4xx/5xx is returned at once;
        502/503/504 and network errors are retried `retries` times after RETRY_DELAY;
        at most `max_bytes` of the response body are read."""
        hdrs = {
            "User-Agent": self.UA,
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "ka,en;q=0.9",
        }
        hdrs.update(self.EXTRA_HEADERS)
        if headers:
            hdrs.update(headers)
        method = method or "GET"
        if data is not None or json_body is not None or method.upper() != "GET":
            return "ERROR: POST is not exposed by tenders_ge_api (GET only)"
        limit = int(max_bytes or self.PAGE_MAX_BYTES)
        with self._lock:
            for attempt in range(retries + 1):
                self._wait_rate_limit()
                if self._cookies:
                    hdrs["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
                try:
                    req = urllib.request.Request(url, headers=hdrs, method=method)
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

    def _get(self, url: str, max_bytes: Optional[int] = None):
        """-> (html, None) or (None, structured error dict). Never follows redirects to other hosts."""
        raw = self._fetch(url, max_bytes=max_bytes or self.PAGE_MAX_BYTES)
        if raw.startswith("ERROR:"):
            return None, _fetch_err(raw, url)
        if looks_like_challenge(raw):
            return None, _err("tenders.ge answered with an anti-bot / CAPTCHA page — not worked "
                              "around; open https://tenders.ge/ in a browser", "captcha_required",
                              source_url=url)
        # keep the read bound explicit in the result contract
        if len(raw) >= int(max_bytes or self.PAGE_MAX_BYTES):
            self._truncated_read = True
        return raw, None

    # ── validation helpers ──────────────────────────────────────
    @staticmethod
    def _resolve_status(value):
        """-> (list[int], error or None). Accepts codes 2-10, Georgian/English synonyms,
        a comma-separated string or a list/tuple."""
        if value is None or value == "" or value == [] or value == ():
            return [], None
        if isinstance(value, (list, tuple)):
            raw_values = list(value)
        elif isinstance(value, str):
            raw_values = [p for p in value.split(",")] if "," in value else [value]
        else:
            raw_values = [value]
        codes = []
        for raw in raw_values:
            if isinstance(raw, bool):
                return [], (f"status entries must be codes 2-10 or names from "
                            f"{sorted(STATUS_CODES)}; got {raw!r}")
            if isinstance(raw, int):
                code = raw
            elif isinstance(raw, float):
                return [], f"status must be an integer code 2-10 or a name; got {raw!r}"
            else:
                txt = _norm_text(raw)
                if not txt:
                    continue
                low = txt.casefold()
                if low in STATUS_ALIASES:
                    code = STATUS_ALIASES[low]
                elif low.isdigit() and int(low) in STATUS_CODES:
                    code = int(low)
                else:
                    return [], (f"unknown status {raw!r}; use codes 2-10 or names: "
                                f"current(2), trading(3), completed(4), evaluation(5), "
                                f"winner(6), contracted(7), rejected(8), failed(9), "
                                f"terminated(10) / Georgian labels")
            if code not in STATUS_CODES:
                return [], f"status code must be 2-10, got {code!r}"
            if code not in codes:
                codes.append(code)
        return codes, None

    @staticmethod
    def _resolve_type(value):
        if value is None or str(value).strip() == "":
            return "", None
        key = _norm_text(value).casefold()
        tt = _TENDER_TYPE_ALIASES.get(key)
        if not tt:
            return "", (f"tender_type must be 'announcement' (type=1) or 'etender' "
                        f"(etender=1), got {value!r}")
        return tt, None

    @staticmethod
    def _resolve_cpv(value):
        if value is None or value == "" or value == [] or value == ():
            return [], None
        if isinstance(value, (list, tuple)):
            raw_values = list(value)
        elif isinstance(value, str):
            raw_values = value.split(",") if "," in value else [value]
        else:
            raw_values = [value]
        codes = []
        for raw in raw_values:
            if isinstance(raw, bool):
                return [], f"cpv codes must be 8-digit codes, got {raw!r}"
            if isinstance(raw, int):
                txt = str(raw)
            else:
                txt = _norm_text(raw)
            if not txt:
                continue
            if not re.fullmatch(r"\d{8}", txt):
                return [], f"cpv must be an 8-digit CPV code, got {raw!r}"
            if txt not in codes:
                codes.append(txt)
        return codes, None

    # ── listing parser (shared by search and org) ───────────────
    def _parse_listing(self, raw: str, page: int, url: str):
        root = _dom(raw)
        init = _first(root, id_="init_list")
        if init is None:
            return None, _err("the page carries no #init_list results container — layout "
                              "changed?", "layout_changed", source_url=url)
        uls = _find_all(init, tag="ul", cls="tenders-list")

        empty_msg = False
        for cand in _find_all(root, cls="text-red"):
            t = _el_text(cand)
            if t and ("ვერც ერთი შესყიდვა" in t or "არჩეული პარამატრებით" in t):
                empty_msg = True
                break

        cards = []
        if uls:
            for ul in uls:
                for li in ul.children:
                    if not isinstance(li, _El) or li.tag != "li":
                        continue
                    a = None
                    for c in li.children:
                        if isinstance(c, _El) and c.tag == "a" and c.has_all_classes("tenders-list-item"):
                            a = c
                            break
                    if a is None:
                        a = _first(li, tag="a", cls="tenders-list-item")
                    if a is None:
                        continue
                    item, perr = self._card(a)
                    if perr:
                        return None, _err(perr, "layout_changed", source_url=url)
                    cards.append(item)
        elif not empty_msg:
            return None, _err("the results container has no ul.tenders-list — layout changed?",
                              "layout_changed", source_url=url)

        # count / pagination
        init_text = _el_text(init)
        cm = re.search(r"მოიძებნა\s+(\d+)\s+შესყიდვა", init_text)
        count = int(cm.group(1)) if cm else None
        last_page = None
        pla = _first(root, tag="a", cls="pagination-last")
        if pla is not None:
            href = pla.attrs.get("href", "")
            try:
                qs = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query,
                                           keep_blank_values=True)
            except Exception:  # noqa: BLE001
                qs = {}
            vals = qs.get("page") or []
            if vals and vals[0].strip().isdigit():
                last_page = int(vals[0])
            else:
                mm = re.search(r"[?&]page=(\d+)", href)
                if mm:
                    last_page = int(mm.group(1))

        # dedupe by tender id (homepage carries 4 featured duplicate cards and a JS template
        # that the DOM parser never sees as elements). Keep the LAST occurrence's position
        # and fields (main list) and merge boolean flags / missing dates from any duplicate.
        by_id = {}
        last_pos = {}
        for idx, item in enumerate(cards):
            tid = item["id"]
            if tid in by_id:
                prev = by_id[tid]
                for k in ("is_new", "is_vip", "is_etender", "has_price_table", "changed"):
                    item[k] = bool(item[k] or prev[k])
                for k in ("announcement_day_text", "deadline_day_text", "buyer", "buyer_alias",
                          "status", "reference"):
                    if not item.get(k) and prev.get(k):
                        item[k] = prev[k]
            by_id[tid] = item
            last_pos[tid] = idx
        items = sorted(by_id.values(), key=lambda it: last_pos[it["id"]])
        for it in items:
            it["note"] = ("" if it.get("buyer") else
                          "buyer is not shown on this card (tag/CPV filtered cards can omit it); "
                          "call tenders_ge_get for the announcer")

        notes = []
        if not items:
            if empty_msg:
                if count is not None and count > 0:
                    total = None
                    total_pages = (last_page if last_page is not None
                                   else (count + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
                    if total_pages and page > total_pages:
                        notes.append(f"page {page} is past the last page ({total_pages})")
                    elif total_pages:
                        notes.append(f"page {page} returned no cards even though the site "
                                     f"reports {count} tenders ({total_pages} pages)")
                    has_more = False
                else:
                    total = 0
                    total_pages = 0
                    has_more = False
            else:
                if count is not None and count > 0:
                    return None, _err(f"the site reports {count} tenders but the page holds no "
                                      f"tenders-list-item cards — layout changed?", "layout_changed",
                                      source_url=url)
                return None, _err("the page holds no tender cards and no empty-results message — "
                                  "layout changed?", "layout_changed", source_url=url)
        else:
            if count is None and last_page is None:
                return None, _err("a non-empty results page carries neither the result count "
                                  "nor pagination-last — layout changed?", "layout_changed",
                                  source_url=url)
            if count is not None:
                total = count
                if last_page is not None:
                    total_pages = last_page
                else:
                    total_pages = (count + self.PAGE_SIZE - 1) // self.PAGE_SIZE if count else 0
            else:
                total = None
                total_pages = last_page
            has_more = bool(total_pages is not None and page < total_pages)
            if count is None and (last_page is not None or page == 1):
                notes.append("the unfiltered listing carries no result count; total is unknown")

        return {"items": items, "total": total, "total_pages": total_pages,
                "page": page, "page_size": self.PAGE_SIZE, "has_more": has_more,
                "note": "; ".join(notes)}, None

    def _card(self, a: _El):
        """One `<a class="tenders-list-item">` -> (item dict, error string or None)."""
        href = (a.attrs.get("href") or "").strip()
        m = re.search(r"/tenders/(\d+)(?:/|$)", href)
        if not m:
            return None, f"a tenders-list-item card has href {href!r} without a numeric tender id — layout changed?"
        tid = int(m.group(1))
        abs_url = _quote_url(urllib.parse.urljoin(BASE + "/", href))

        h1 = _first(a, tag="h1")
        if h1 is None:
            return None, f"tender card {tid} has no h1 title — layout changed?"
        raw_title = _el_text(h1, skip_cls=("badge-etender", "badge_price_table",
                                           "list-item-title-badge"))
        if not raw_title:
            return None, f"tender card {tid} has an empty h1 title — layout changed?"
        title, reference = _split_title(raw_title, tid)

        buyer = None
        tdiv = _first(a, cls="list-item-title")
        if tdiv is not None:
            for sp in _find_all(tdiv, tag="span"):
                if _inside_tag(sp, "h1", stop_at=tdiv):
                    continue
                t = _el_text(sp)
                if t:
                    buyer = t
                    break

        img = _first(a, tag="img")
        logo_src = (img.attrs.get("src") or "").strip() if img is not None else ""
        buyer_alias = _logo_alias(logo_src) if logo_src else None

        is_etender = _first(a, cls="badge-etender") is not None
        has_price_table = _first(a, cls="badge_price_table") is not None
        changed = any(el.tag == "button" and el.has_all_classes("list-item-title-badge")
                      for el in _walk(a))
        is_new = False
        is_vip = False
        for p in _find_all(a, tag="p"):
            cls = p.classes()
            if "new" in cls:
                is_new = True
            if "vip" in cls:
                is_vip = True

        announcement_day_text = None
        deadline_day_text = None
        status = None
        right = _first(a, cls="list-item-right")
        if right is not None:
            # announcement day lives in a child div (big-indent / small-indent / generic)
            for child in right.children:
                if not isinstance(child, _El) or child.tag != "div":
                    continue
                for p in _find_all(child, tag="p"):
                    cls = p.classes()
                    if "new" in cls:
                        ttl = p.attrs.get("title") or ""
                        dt = _day_text(ttl)
                        if dt and announcement_day_text is None:
                            announcement_day_text = dt
                    elif "vip" in cls:
                        continue
                    else:
                        dt = _day_text(_el_text(p))
                        if dt and announcement_day_text is None:
                            announcement_day_text = dt
            # deadline is the last direct p of .list-item-right
            for child in right.children:
                if isinstance(child, _El) and child.tag == "p":
                    dt = _day_text(_el_text(child))
                    if dt:
                        deadline_day_text = dt
            st = _first(right, cls="status-info")
            if st is not None:
                txt = _el_text(st)
                if txt:
                    status = txt

        return {
            "id": tid,
            "url": abs_url,
            "title": title,
            "reference": reference,
            "buyer": buyer,
            "buyer_alias": buyer_alias,
            "announcement_day_text": announcement_day_text,
            "deadline_day_text": deadline_day_text,
            "is_new": bool(is_new),
            "is_vip": bool(is_vip),
            "is_etender": bool(is_etender),
            "has_price_table": bool(has_price_table),
            "changed": bool(changed),
            "status": status,
            "note": "",
        }, None

    # ── search ──────────────────────────────────────────────────
    def search(self, query: str = "", tag: str = "", buyer: str = "", status: str = "",
               tender_type: str = "", cpv: str = "", announcement_date: str = "",
               deadline_date: str = "", page: int = 1) -> dict:
        """Search tenders.ge (50 cards/page, one GET request). See module docstring.

        Unsupported site filters (city/region, value, sort, page size) are listed in
        ``not_applied``; there is no all-pages / bulk helper.
        """
        if not isinstance(page, int) or isinstance(page, bool) or page < 1:
            return _err(f"page must be an integer >= 1, got {page!r}")
        kw = _norm_text(query)
        if len(kw) > self.MAX_QUERY:
            return _err(f"query is limited to {self.MAX_QUERY} characters")
        tag = _norm_text(tag).lower()
        if tag and not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,60}", tag):
            return _err(f"tag must be a lowercase slug [a-z0-9-]+ (one of {list(TAGS)}), "
                        f"got {tag!r}")
        buyer = _norm_text(buyer)
        if len(buyer) > self.MAX_QUERY:
            return _err(f"buyer is limited to {self.MAX_QUERY} characters")
        status_codes, e = self._resolve_status(status)
        if e:
            return _err(e)
        tt, e = self._resolve_type(tender_type)
        if e:
            return _err(e)
        cpv_codes, e = self._resolve_cpv(cpv)
        if e:
            return _err(e)
        ann, e = _strict_date(announcement_date, "announcement_date")
        if e:
            return _err(e)
        dl, e = _strict_date(deadline_date, "deadline_date")
        if e:
            return _err(e)

        detailed = bool(buyer or status_codes or tt or cpv_codes or ann or dl)
        params = []
        if kw:
            params.append(("keyword", kw))
        if tag:
            params.append(("tag", tag))
        if detailed:
            params.append(("filter", "1"))
        if buyer:
            params.append(("company", buyer))
        for code in status_codes:
            params.append(("status[]", str(code)))
        if tt == "announcement":
            params.append(("type", "1"))
        elif tt == "etender":
            params.append(("etender", "1"))
        for c in cpv_codes:
            params.append(("cpv_codes[]", c))
        if ann:
            params.append(("start", ann))
        if dl:
            params.append(("end", dl))
        params.append(("page", str(page)))
        url = f"{self.BASE}/?{urllib.parse.urlencode(params)}"

        raw, err = self._get(url, max_bytes=self.PAGE_MAX_BYTES)
        if err:
            return _scrub(err)
        parsed, err = self._parse_listing(raw, page, url)
        if err:
            return _scrub(err)

        applied = {
            "query": kw,
            "tag": tag,
            "buyer": buyer,
            "status_codes": status_codes,
            "tender_type": tt,
            "type": "1" if tt == "announcement" else "",
            "etender": "1" if tt == "etender" else "",
            "cpv_codes": cpv_codes,
            "announcement_date": ann,
            "deadline_date": dl,
            "page": page,
            "filter": 1 if detailed else 0,
        }
        notes = []
        if parsed["note"]:
            notes.append(parsed["note"])
        if ann:
            notes.append("announcement_date is an exact announcement date (site start=), "
                         "not a range bound")
        if dl:
            notes.append("deadline_date is an exact submission-deadline date (site end=), "
                         "not a range bound")
        if tag and tag not in TAGS:
            notes.append(f"tag {tag!r} is not one of the six tags shown on the site; passed "
                         f"through as a slug")
        out = {
            **_meta(url),
            "total": parsed["total"],
            "total_pages": parsed["total_pages"],
            "page": page,
            "page_size": self.PAGE_SIZE,
            "has_more": parsed["has_more"],
            "items": parsed["items"],
            "applied": applied,
            "not_applied": list(NOT_APPLIED),
            "note": "; ".join(notes),
            "complete": True,
            "truncated": False,
        }
        return _scrub(out)

    # ── tender detail ───────────────────────────────────────────
    def get(self, tender_id, lang: str = "ka", include_description: bool = True,
            include_attachments: bool = True, max_description_chars: int = 20000) -> dict:
        """One tender detail from https://tenders.ge/{lang}/tenders/{id}/tender.html.

        Any .html slug works (the canonical link is returned). Attachments and the
        archive are returned as URLs/names only and NEVER fetched; login-gated
        proposal/result/clarification tabs are detected and NEVER followed.
        """
        if isinstance(tender_id, bool) or not isinstance(tender_id, (int, str)):
            return _err(f"tender_id must be a positive numeric id, got {tender_id!r}")
        if isinstance(tender_id, str):
            tid_txt = tender_id.strip()
            if not tid_txt.isdigit():
                return _err(f"tender_id must be a positive numeric id, got {tender_id!r}")
            tid = int(tid_txt)
        else:
            tid = int(tender_id)
        if tid <= 0:
            return _err(f"tender_id must be a positive numeric id, got {tender_id!r}")
        lang = _norm_text(lang).lower()
        if lang not in ("ka", "en"):
            return _err(f"lang must be 'ka' or 'en', got {lang!r}")
        if not isinstance(include_description, bool):
            return _err("include_description must be a boolean")
        if not isinstance(include_attachments, bool):
            return _err("include_attachments must be a boolean")
        if isinstance(max_description_chars, bool) or not isinstance(max_description_chars, int) \
                or max_description_chars < 1 or max_description_chars > self.MAX_DESCRIPTION_LIMIT:
            return _err(f"max_description_chars must be an integer between 1 and "
                        f"{self.MAX_DESCRIPTION_LIMIT}, got {max_description_chars!r}")

        url = f"{self.BASE}/{lang}/tenders/{tid}/tender.html"
        raw, err = self._get(url, max_bytes=self.DETAIL_MAX_BYTES)
        if err:
            if err.get("error_code") == "not_found":
                extra = dict(err)
                extra["error"] = (f"tenders.ge has no tender with id {tid} "
                                  f"(detail page returned HTTP 404)")
                extra["tender_id"] = tid
                return _scrub(extra)
            return _scrub(err)
        return self._parse_detail(raw, tid, lang, url, include_description, include_attachments,
                                  max_description_chars)

    @staticmethod
    def _detail_labels(root: _El) -> dict:
        labels = {}
        section = _first(root, cls="tender-details-section-list")
        if section is not None:
            for li in _find_all(section, tag="li"):
                text = _el_text(li)
                if not text:
                    continue
                for key, names in _DETAIL_LABELS.items():
                    for name in names:
                        m = re.match(r"^\s*" + re.escape(name) + r"\s*[:：]?\s*(.*)$",
                                     text, re.I | re.S)
                        if m:
                            val = _norm_text(m.group(1)) or None
                            if key not in labels or (labels.get(key) is None and val):
                                labels[key] = val
                            break
        return labels

    @staticmethod
    def _canonical(root: _El, fallback: str) -> str:
        for ln in _find_all(root, tag="link"):
            rel = (ln.attrs.get("rel") or "").lower().split()
            if "canonical" in rel:
                href = (ln.attrs.get("href") or "").strip()
                if href:
                    return _quote_url(urllib.parse.urljoin(BASE + "/", href))
        return fallback

    @staticmethod
    def _buyer_website(root: _El) -> Optional[str]:
        info = _first(root, cls="tender-details-section-info")
        if info is None:
            return None
        for a in _find_all(info, tag="a"):
            href = (a.attrs.get("href") or "").strip()
            if not re.match(r"^https?://", href, re.I):
                continue
            try:
                host = (urllib.parse.urlsplit(href).hostname or "").lower()
            except Exception:  # noqa: BLE001
                continue
            if not host or host == "tenders.ge" or host.endswith(".tenders.ge") \
                    or host in _SHARE_HOSTS:
                continue
            if any(seg in href.lower() for seg in ("sharer", "share-offsite", "/login",
                                                   "/register", "/contact.html")):
                continue
            return href
        return None

    @staticmethod
    def _categories(root: _El) -> list:
        content = _first(root, cls="tender-content")
        if content is None:
            return []
        for i, ch in enumerate(content.children):
            if not isinstance(ch, _El) or ch.tag != "h2":
                continue
            head = _norm_text(_el_text(ch)).casefold()
            if "ტენდერის კატეგორია" not in head and "tender category" not in head:
                continue
            for sib in content.children[i + 1:]:
                if not isinstance(sib, _El):
                    continue
                if sib.tag != "ul":
                    break
                out = []
                for li in _find_all(sib, tag="li"):
                    txt = _el_text(li)
                    if not txt:
                        continue
                    m = re.match(r"^\s*(\d{8})\s*(.*)$", txt, re.S)
                    if m:
                        out.append({"code": m.group(1), "name": _norm_text(m.group(2))})
                    else:
                        out.append({"code": None, "name": txt})
                return out
        return []

    @staticmethod
    def _description(root: _El):
        """Text of .tender-content excluding the category heading/list, whitespace collapsed."""
        content = _first(root, cls="tender-content")
        if content is None:
            return ""

        def rec(n, out):
            if isinstance(n, str):
                out.append(n)
                return
            if n.tag in _SKIP_TAGS:
                return
            if n.tag == "h2":
                head = _norm_text(_el_text(n)).casefold()
                if "ტენდერის კატეგორია" in head or "tender category" in head:
                    out.append(" ")
                    return "__SKIP_NEXT_UL__"
            block = n.tag in _BLOCK_TAGS
            if block:
                out.append(" ")
            for c in n.children:
                rec(c, out)
            if block:
                out.append(" ")

        parts = []
        skip_ul = False
        for child in content.children:
            if skip_ul:
                if isinstance(child, _El):
                    if child.tag == "ul":
                        skip_ul = False
                        continue
                    skip_ul = False
            before = len(parts)
            marker = rec(child, parts)
            if marker == "__SKIP_NEXT_UL__":
                # remove the heading text we appended? rec was called on child h2: parts may
                # include the heading; easiest: truncate to before
                del parts[before:]
                skip_ul = True
        return _norm_text("".join(p for p in parts if isinstance(p, str)))

    @staticmethod
    def _attachments(root: _El, include: bool):
        if not include:
            return [], None
        attachments = []
        for a in _find_all(root, cls="tender-details-document"):
            href = (a.attrs.get("href") or "").strip()
            if not href:
                continue
            url = _quote_url(urllib.parse.urljoin(BASE + "/", href))
            name = None
            for cls in ("full-title", "truncated-title"):
                sp = _first(a, cls=cls)
                if sp is not None:
                    t = _el_text(sp)
                    if t:
                        name = t
                        break
            if not name:
                name = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])
            attachments.append({"name": name, "url": url, "extension": _url_extension(url)})
        archive = None
        arc = _first(root, cls="tender-details-document-download")
        if arc is not None:
            href = (arc.attrs.get("href") or "").strip()
            if href:
                archive = _quote_url(urllib.parse.urljoin(BASE + "/", href))
        return attachments, archive

    @staticmethod
    def _login_tabs(root: _El):
        tabs = []
        seen = set()
        header = _first(root, cls="tender-details-tab-header")
        if header is None:
            return tabs
        for a in _find_all(header, tag="a"):
            href = (a.attrs.get("href") or "").strip()
            m = re.search(r"/tenders/(proposal|result_clarifications|result)/(\d+)", href)
            if not m:
                continue
            raw_kind = m.group(1)
            kind = "clarifications" if raw_kind == "result_clarifications" else raw_kind
            if kind in seen:
                continue
            seen.add(kind)
            tabs.append({
                "kind": kind,
                "label": _el_text(a),
                "url": _quote_url(urllib.parse.urljoin(BASE + "/", href)),
                "login_required": True,
            })
        return tabs

    @staticmethod
    def _iso_tbilisi(epoch_ms):
        if epoch_ms is None:
            return None
        try:
            ts = int(epoch_ms) / 1000.0
            tz = datetime.timezone(datetime.timedelta(hours=4))  # Asia/Tbilisi is fixed UTC+4
            return datetime.datetime.fromtimestamp(ts, tz=tz).isoformat(timespec="seconds")
        except (OverflowError, OSError, ValueError):
            return None

    def _parse_detail(self, raw: str, tid: int, requested_lang: str, url: str,
                      include_description: bool, include_attachments: bool,
                      max_description_chars: int) -> dict:
        root = _dom(raw)
        h1 = _first(root, tag="h1", cls="tender-details-title")
        if h1 is None:
            return _scrub(_err("the tender page carries no h1.tender-details-title — layout "
                               "changed or not a tender page", "layout_changed", source_url=url))
        raw_title = _el_text(h1, skip_cls=("badge-etender", "badge_price_table",
                                           "list-item-title-badge"))
        if not raw_title:
            return _scrub(_err("the tender page title is empty — layout changed?",
                               "layout_changed", source_url=url))
        title, reference = _split_title(raw_title, tid)

        st_box = _first(root, cls="tender-details-right-status")
        span = _first(st_box, cls="status-info") if st_box is not None else None
        if span is None:
            span = _first(root, cls="status-info")
        status = _el_text(span) if span is not None else ""
        if not status:
            return _scrub(_err("the tender page carries no .status-info status label — layout "
                               "changed?", "layout_changed", source_url=url))
        status_class = " ".join(c for c in span.classes()
                                if c not in ("status-info", "badge")) or None

        labels = self._detail_labels(root)
        deadline_text = None
        rtime = _first(root, cls="tender-details-right-time")
        if rtime is not None:
            p = _first(rtime, tag="p")
            if p is not None:
                deadline_text = _el_text(p) or None
        if not deadline_text:
            deadline_text = labels.get("deadline_value")
        em = re.search(r"var\s+target_date\s*=\s*(\d{10,16})\s*;", raw)
        deadline_epoch_ms = int(em.group(1)) if em else None
        if not deadline_text and deadline_epoch_ms is None:
            return _scrub(_err("the tender page carries no deadline (.tender-details-right-time p / "
                               "target_date) — layout changed?", "layout_changed", source_url=url))
        deadline_iso = self._iso_tbilisi(deadline_epoch_ms)

        html_el = _first(root, tag="html")
        doc_lang = ((html_el.attrs.get("lang") if html_el is not None else "") or "").strip()
        lang = doc_lang.split("-")[0].lower() if doc_lang else requested_lang
        canonical_url = self._canonical(root, url)

        logo_box = _first(root, cls="tender-details-logo")
        logo_img = _first(logo_box, tag="img") if logo_box is not None else None
        buyer_full_name = _norm_text(logo_img.attrs.get("alt", "")) if logo_img is not None else ""
        logo_src = (logo_img.attrs.get("src") or "").strip() if logo_img is not None else ""
        if not buyer_full_name:
            for meta in _find_all(root, tag="meta"):
                if (meta.attrs.get("property") or "").lower() == "og:title":
                    og = _norm_text(meta.attrs.get("content", ""))
                    if " - T" in og:
                        buyer_full_name = _norm_text(og.split(" - T", 1)[0])
                    break
        buyer_logo_url = _quote_url(urllib.parse.urljoin(BASE + "/", logo_src)) if logo_src else None
        buyer_alias = _logo_alias(logo_src) if logo_src else None
        buyer_website = self._buyer_website(root)

        categories = self._categories(root)
        description_text = None
        description_truncated = False
        if include_description:
            full_desc = self._description(root)
            if len(full_desc) > max_description_chars:
                description_text = full_desc[:max_description_chars]
                description_truncated = True
            else:
                description_text = full_desc
        attachments, archive_url = self._attachments(root, include_attachments)
        login_tabs = self._login_tabs(root)

        notes = []
        if not include_description:
            notes.append("description omitted (include_description=false)")
        elif description_truncated:
            notes.append(f"description truncated to {max_description_chars} characters")
        if not include_attachments:
            notes.append("attachments and archive link omitted (include_attachments=false)")
        else:
            notes.append("attachments are returned as URLs/names only; no attachment or archive "
                         "file was downloaded")
        notes.append("the announcement date is not shown on the tender detail page (null); "
                     "the search list shows only a day-month without a year")
        if deadline_epoch_ms is None:
            notes.append("the page's target_date epoch was not found; deadline_text is the "
                         "site's localized deadline text")
        if login_tabs:
            kinds = ", ".join(t["kind"] for t in login_tabs)
            notes.append(f"login-gated tabs present ({kinds}) were not followed; anonymous "
                         f"detail does not show winner identity, bids, prices or result documents")
        else:
            notes.append("anonymous detail does not show winner identity, bids, prices or "
                         "proposal/result content")

        out = {
            **_meta(url),
            "id": tid,
            "canonical_url": canonical_url,
            "lang": lang,
            "title": title,
            "reference": reference,
            "buyer": labels.get("buyer"),
            "buyer_full_name": buyer_full_name or None,
            "buyer_alias": buyer_alias,
            "buyer_logo_url": buyer_logo_url,
            "buyer_website": buyer_website,
            "procurement_type": labels.get("procurement_type"),
            "status": status,
            "status_class": status_class,
            "deadline_text": deadline_text,
            "deadline_epoch_ms": deadline_epoch_ms,
            "deadline_iso": deadline_iso,
            "announcement_date": None,
            "offer_currency": labels.get("offer_currency"),
            "trade_type": labels.get("trade_type"),
            "participation_start": labels.get("participation_start"),
            "free_participation": labels.get("free_participation"),
            "categories": categories,
            "description_text": description_text,
            "description_truncated": description_truncated,
            "attachments": attachments,
            "documents_archive_url": archive_url,
            "login_gated_tabs": login_tabs,
            "has_public_result": False,
            "note": "; ".join(notes),
        }
        return _scrub(out)

    # ── selected company/group profile pages ────────────────────
    def org(self, alias: str, keyword: str = "", page: int = 1) -> dict:
        """Selected tenders.ge company/group landing page (/companies/{alias}).

        Only a handful of aliases have such pages (e.g. gm, rmg-gold); a 404 means no
        profile page, NOT that the company is unknown and NOT a general registry.
        """
        if not isinstance(alias, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,99}",
                                                         alias.strip()):
            return _err(f"alias must be a lowercase slug [a-z0-9-]+ (e.g. 'gm', 'rmg-gold'), "
                        f"got {alias!r}")
        alias = alias.strip()
        if len(alias) > 100:
            return _err("alias is too long (max 100 characters)")
        if not isinstance(page, int) or isinstance(page, bool) or page < 1:
            return _err(f"page must be an integer >= 1, got {page!r}")
        kw = _norm_text(keyword)
        if len(kw) > self.MAX_QUERY:
            return _err(f"keyword is limited to {self.MAX_QUERY} characters")

        params = []
        if kw:
            params.append(("keyword", kw))
        params.append(("page", str(page)))
        url = f"{self.BASE}/companies/{alias}"
        if params:
            url += "?" + urllib.parse.urlencode(params)

        raw, err = self._get(url, max_bytes=self.PAGE_MAX_BYTES)
        if err:
            if err.get("error_code") == "not_found":
                out = dict(err)
                out["error"] = (f"tenders.ge has no company/group profile page for alias "
                                f"{alias!r} (HTTP 404)")
                out["alias"] = alias
                out["note"] = ("tenders.ge company pages exist only for selected aliases; a 404 "
                               "means this alias has no profile landing page, not that the "
                               "company is unknown (this is not a general company registry). "
                               "Use tenders_ge_search(query=...) or buyer=... instead.")
                return _scrub(out)
            return _scrub(err)

        parsed, err = self._parse_listing(raw, page, url)
        if err:
            return _scrub(err)

        root = _dom(raw)
        media = {"video_sources": [], "background_image": None, "promo_url": None,
                 "promo_image": None}
        slider = _first(root, cls="header-slider")
        if slider is not None:
            for source in _find_all(slider, tag="source"):
                src = (source.attrs.get("src") or "").strip()
                if src:
                    u = _quote_url(urllib.parse.urljoin(BASE + "/", src))
                    if u not in media["video_sources"]:
                        media["video_sources"].append(u)
            for video in _find_all(slider, tag="video"):
                src = (video.attrs.get("src") or "").strip()
                if src:
                    u = _quote_url(urllib.parse.urljoin(BASE + "/", src))
                    if u not in media["video_sources"]:
                        media["video_sources"].append(u)
            style = slider.attrs.get("style") or ""
            bm = re.search(r"background-image\s*:\s*url\(\s*['\"]?([^'\")]+)['\"]?\s*\)",
                           style, re.I)
            if bm:
                bg = bm.group(1).strip()
                if bg and "none" not in bg.lower():
                    media["background_image"] = _quote_url(urllib.parse.urljoin(BASE + "/", bg))
        promo = _first(root, tag="a", cls="promo-link")
        if promo is not None:
            href = (promo.attrs.get("href") or "").strip()
            if href:
                media["promo_url"] = _quote_url(urllib.parse.urljoin(BASE + "/", href))
            pimg = _first(promo, tag="img")
            if pimg is not None:
                src = (pimg.attrs.get("src") or "").strip()
                if src:
                    media["promo_image"] = _quote_url(urllib.parse.urljoin(BASE + "/", src))

        cm = re.search(r"company\s*:\s*['\"]?(\d+)['\"]?", raw)
        company_id = int(cm.group(1)) if cm else None

        notes = []
        if parsed["note"]:
            notes.append(parsed["note"])
        notes.append("tenders.ge company pages exist only for selected aliases; this is not "
                     "a general company registry")
        out = {
            **_meta(url),
            "alias": alias,
            "company_id": company_id,
            "media": media,
            "total": parsed["total"],
            "total_pages": parsed["total_pages"],
            "page": page,
            "page_size": self.PAGE_SIZE,
            "has_more": parsed["has_more"],
            "items": parsed["items"],
            "applied": {"alias": alias, "keyword": kw, "page": page},
            "note": "; ".join(notes),
            "complete": True,
            "truncated": False,
        }
        return _scrub(out)


def _live() -> int:
    """Polite live smoke test: one search + one detail (no loops, no attachments)."""
    api = TendersGeAPI()
    r = api.search(query="ქაღალდი", page=1)
    if "error" in r:
        print("search error:", r.get("error_code"), r.get("error"))
        return 1
    print("search:", "total=", r.get("total"), "items=", len(r.get("items", [])),
          "source_url=", r.get("source_url"))
    if r.get("items"):
        d = api.get(r["items"][0]["id"])
        if "error" in d:
            print("detail error:", d.get("error_code"), d.get("error"))
            return 1
        print("detail:", d.get("id"), d.get("status"), d.get("canonical_url"),
              "attachments=", len(d.get("attachments", [])))
    print("warning present:", bool(r.get("warning") and r["warning"].get("en")))
    return 0


if __name__ == "__main__":
    sys.exit(_live())
