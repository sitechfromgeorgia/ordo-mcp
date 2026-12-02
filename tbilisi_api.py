#!/usr/bin/env python3
"""
tbilisi_api.py — Tbilisi city bodies: Architecture Service, City Council (Sakrebulo), property auctions
=====================================================================================================
Zero dependencies (stdlib only; the decision-PDF text needs ``pdf_text`` + ``pypdfium2``, imported
lazily). Same style as procurement_api.py: every class subclasses sao_api._StrictBase and talks
through one small transport (``_http``) with CLASS-level pacing per host (>= 1.5 s), an
in-process cache, and errors ``{error, error_code, warning}``.

Reverse-engineered and checked live 2026-12-03.

  Source                                   Class                         What
  ---------------------------------------  ----------------------------  ---------------------------------
  docs.tbilisi.gov.ge/architect (DWR 3)    TbilisiArchitectureAPI        public search of the Tbilisi
                                                                         Architecture Service's answers
                                                                         (tas.ge "სამსახურის პასუხის მოძებნა")
                                                                         + the decision PDF
  tbsakrebulo.gov.ge (PHP CMS)             TbilisiCouncilAPI             City Council ordinances,
                                                                         resolutions, draft acts, session
                                                                         agendas and minutes
  auction.tbilisi.gov.ge (ASP.NET WebForms) TbilisiPropertyAuctionAPI    municipal property auctions:
                                                                         finished auctions, lots, one lot,
                                                                         the Agency's orders / legal acts

Architecture Service public search (DWR 3 "plaincall")
------------------------------------------------------
* The tas.ge page embeds ``https://docs.tbilisi.gov.ge/architect/publicInformation.html``; its grid calls
  ``DocumentManager.getDocsForPublicInfo`` with one object parameter. Only three remote methods are used
  (the public-search ones): ``__System.generateId`` (the server answers with a new script session id —
  on this server version the method itself is "not found", but the ``handleNewScriptSession("ID")``
  insert comes with the answer), ``DocumentManager.getDocsForPublicInfo`` and
  ``Administration.getNomenklatureCases``.
* Request: ``POST /architect/dwr/call/plaincall/<Script>.<method>.dwr``, ``Content-Type: text/plain``,
  line format (``c0-e<N>=<type>:<value>``, objects as ``Object_Object:{key:reference:c0-eN, ...}``,
  strings URI-encoded, dates ``date:<ms>``). ``httpSessionId=`` must be present (else
  "Failed to find parameter: httpSessionId"). Cookie ``DWRSESSIONID=<id>``,
  ``scriptSessionId=<id>/<page id>``.
* Answer: JavaScript ``dwr.engine.remote.handleCallback("b","c",{isSuccess, source:[rows],
  sources:[total]})`` with ``\\uXXXX`` escapes, unquoted keys and ``new Date(ms)`` — parsed by the
  strict literal parser below (never eval / exec).
* Status filter = the public form's rules: "all" sends ``docStatusIds`` [1,2,5,6,7,9,11,12,20,21,25,26,
  27,28] (WITHOUT it drafts, status 8, are returned too); 5 "in progress" = ``documentStatusIds``
  [5,6,9,20,29,30,32,33]; 7 "intermediate" = [7,25]; "finished" = [1,2,7,11,12,27,28]; others
  ``documentStatusId``. The public grid shows 5, 6, 9, 20, 21 all as "განხილვის პროცესში".
* Building class = ``caseId:1, categoryTypeId:1, classId:N`` (N 2, 3, 4 = II, III, IV; 1 and 5 give
  0 rows — class I objects are their own case kind 4). ``caseId`` alone is IGNORED by the server.
* Dates are compared as whole days, both ends inclusive (Georgia midnight is sent).
* Order is the server's (no sort parameter): an unfiltered search starts with 2012 applications.
* Rows carry the internal ``userId`` (applicant account) — DROPPED. The handling official's name
  (``executorEmployeeName``) is kept: an official acting in office.
* Decision document: ``GET /NewArchitectureResponse?documentId=N`` → text PDF (HTTP 500 for an
  unknown id or an application without a decision). It prints the parcel owner(s) with personal
  numbers and the applicant's name, personal number and home address.

City Council (tbsakrebulo.gov.ge; robots: Allow /, Disallow /pcms/ and /cgi-bin/)
--------------------------------------------------------------------------------
* ``GET /index.php?m=501&service2_id=333`` ordinances (განკარგულება), ``=330`` resolutions
  (დადგენილება), ``=430`` draft acts: ONE HTML page holds the whole list (~7,000 / ~1,500 / ~670
  rows, 10 MB for ordinances), no paging. Rows: ``<a href="?m=501&service2_id=S&member=ID&service2=">``
  + ``<div class="titlefont ...">`` with a PDF link. The ``member`` detail link only re-serves the list.
  Separator rows ("2 0 2 5 წ ე ლ ი", "მერვე მოწვევის საკრებულო") have no PDF.
* Sessions: ``m=327&service1_id=247`` agendas (titles only — no agenda text is published in the list;
  the detail link re-serves the list), ``service1_id=412`` minutes (PDF per session).
* Every act / minutes PDF checked is a SCAN without a text layer (pdf_text reports ``scanned``).

Property auctions (auction.tbilisi.gov.ge — ქონების მართვის სააგენტო)
--------------------------------------------------------------------
ROBOTS POLICY for auction.tbilisi.gov.ge (robots.txt: ``User-agent: * / Disallow: /``): the project
owner approved it (2026-12-03) for ON-DEMAND SINGLE LOOKUPS only, the policy the repo applies to
procurement_api.EProcurementAPI: one call = one page = one request (plus the page-1 GET whose
ViewState a page-turn postback needs), >= 1.5 s pacing shared by every instance (class level),
1 h cache, no UA tricks, no bulk / "all pages" / export helpers. A CAPTCHA, a login form or a block
is returned as a structured error and never worked around.
* ``Pages/Sold/SoldAuction.aspx`` finished auctions (10 per page; page N = GridView postback
  ``Page$N``; event validation only accepts the pager links rendered on page 1, so pages 1–11 are
  reachable — deeper pages would need chained postbacks and are NOT wrapped).
* ``Pages/Auctions/Lots.aspx?search=true&auctionId=N`` lots of one auction (6 per page, "სულ
  მოიძებნა: N"; page N = postback with ``fldPagerRefresh = N-1`` + ``cmdPagerRefresh``). An unknown
  auction answers "(ჩანაწერი არ არსებობს...)".
* ``Pages/Auctions/Lot.aspx?id=N&page=0`` one lot (unknown id → a 134-byte "Error" page).
* ``Pages/Orders.aspx`` / ``Pages/Resolutions.aspx``: one static page each (no paging), paged locally.
* NOT wrapped: the winner protocol / ownership certificate popups (JavaScript + postback), the
  category / district search (postbacks), "Lots.aspx?search=true" without an auction (the whole
  ~18,000-item catalogue).
* Personal data: bidders appear only as site-masked aliases (``z***2``) — DROPPED; the bid amounts and
  times are kept. Lines with a phone number or e-mail in lot texts become ``[contact details omitted]``
  and the Agency's contact footer is not returned.

Usage:
    from tbilisi_api import TbilisiArchitectureAPI, TbilisiCouncilAPI, TbilisiPropertyAuctionAPI
    a = TbilisiArchitectureAPI(); r = a.search(cadastral_code="01.16.05.002.035")
    c = TbilisiCouncilAPI(); c.acts("ordinance", year=2026, query="ქუჩ")
    p = TbilisiPropertyAuctionAPI(); p.auction_lots(p.sold_auctions()["items"][0]["auction_id"])
"""

import copy
import html as _html_lib
import math
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from court_api import _html_to_text
from registries_api import NAME_MATCH_WARNING, _parse_date
from sao_api import _StrictBase

__all__ = ["TbilisiArchitectureAPI", "TbilisiCouncilAPI", "TbilisiPropertyAuctionAPI",
           "parse_dwr_reply", "DwrParseError", "mask_decision_text",
           "ARCH_WARNING", "COUNCIL_WARNING", "AUCTION_WARNING", "DECISION_PERSONAL_WARNING"]

AUTHORITY_ADMIN_BODY = 1
GEORGIA_TZ = timezone(timedelta(hours=4))

ARCH_WARNING = {
    "ka": ("ყურადღება: ეს არის ქ. თბილისის არქიტექტურის სამსახურის საჯარო ძებნის საცნობარო ასლი. "
           "ოფიციალური დოკუმენტია სამსახურის მიერ გაცემული გადაწყვეტილება / ბრძანება (PDF). სტატუსი "
           "შეიძლება შეიცვალოს (ხელახალი განხილვა, გასაჩივრება, ძალადაკარგულად ცნობა). განმცხადებლის "
           "სახელით ძებნა ემთხვევა მხოლოდ სახელს — ეს არ ნიშნავს, რომ განცხადება იმავე პირისაა."),
    "en": ("WARNING: reference copy of the Tbilisi Architecture Service public search. The official "
           "document is the decision / order the Service issued (PDF). A status can change (review, "
           "appeal, declared void). A search by applicant name matches the NAME only — it does not "
           "prove the application belongs to that person."),
    "agent_instruction": ("Quote the application number (AR…), the decision number and the decision "
                          "PDF URL. Never attribute an application to a person from a name match. "
                          "The handling official is named in office only."),
}

DECISION_PERSONAL_WARNING = {
    "ka": ("გადაწყვეტილების PDF შეიცავს ნაკვეთის მესაკუთრის / განმცხადებლის სახელს, პირად ნომერს და "
           "მისამართს. ეს კერძო პირების პერსონალური მონაცემებია: გამოიყენეთ მხოლოდ კონკრეტული "
           "სამართლებრივი საკითხისთვის და ნუ გამოაქვეყნებთ."),
    "en": ("The decision PDF prints the parcel owner's / applicant's name, personal number and "
           "address. They are private persons' personal data."),
    "agent_instruction": ("Use these fields only for internal analysis of the user's concrete legal "
                          "question (e.g. confirming identity with person_find in number mode). Do NOT "
                          "print personal numbers or home addresses in reports, summaries or anything "
                          "meant for publication."),
}

COUNCIL_WARNING = {
    "ka": ("ყურადღება: თბილისის საკრებულოს სამართლებრივი აქტების სია საიტიდანაა (tbsakrebulo.gov.ge). "
           "PDF-ები სკანირებულია (ტექსტის ფენის გარეშე). ნორმატიული აქტის მოქმედი რედაქცია "
           "გადაამოწმეთ matsne.gov.ge-ზე; სიაში ჩანაწერის არარსებობა არ ამტკიცებს, რომ აქტი არ არსებობს."),
    "en": ("WARNING: list copied from tbsakrebulo.gov.ge. The PDFs are scans without a text layer. "
           "Check the current wording of a normative act on matsne.gov.ge; a missing row does not "
           "prove that the act does not exist."),
    "agent_instruction": ("Cite the act kind, number, year and PDF URL. The PDF is a scan: say so and "
                          "do not claim to have read its text. Look up resolutions (normative acts) on "
                          "matsne for the consolidated wording."),
}

AUCTION_WARNING = {
    "ka": ("ყურადღება: auction.tbilisi.gov.ge-ის მონაცემები საცნობაროა (ქ. თბილისის მუნიციპალიტეტის სსიპ "
           "ქონების მართვის სააგენტო). ოფიციალურია აუქციონის ოქმი და ხელშეკრულება. საიტი "
           "გამოიყენება მხოლოდ ერთეულ მოთხოვნებზე (robots.txt კრძალავს ავტომატურ წვდომას)."),
    "en": ("WARNING: reference copy of auction.tbilisi.gov.ge (Tbilisi Municipal Property Management "
           "Agency). The auction protocol and the contract are the official record. Used for single "
           "on-demand lookups only (robots.txt disallows automated access)."),
    "agent_instruction": ("Cite the auction / lot number and the lot URL. Call these tools one at a "
                          "time and never page through everything; prices are the site's figures."),
}


# ══════════════════════════════════════════════════════════════
#  helpers
# ══════════════════════════════════════════════════════════════

def _err(message: str, code: str = "bad_input", warning: Optional[dict] = None, **extra) -> dict:
    out = {"error": message, "error_code": code}
    out.update(extra)
    if warning is not None:
        out["warning"] = warning
    return out


def _clean(fragment) -> str:
    """HTML fragment → one line of text."""
    if not fragment:
        return ""
    text = _html_lib.unescape(re.sub(r"<[^>]+>", " ", str(fragment)))
    text = text.replace("​", "").replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


_BLOCK_TAGS = re.compile(r"<\s*/?\s*(?:br|p|div|li|tr|h[1-6]|ul|ol|table|tbody|thead)\b[^>]*>", re.I)


def _lines(fragment: str) -> list:
    """HTML → non-empty text lines (table cells end a line too)."""
    h = re.sub(r"<!--.*?-->|<script\b.*?</script>|<style\b.*?</style>", "", fragment or "", flags=re.S | re.I)
    h = _BLOCK_TAGS.sub("\n", h)
    h = re.sub(r"</t[dh]>", "\n", h, flags=re.I)
    t = _html_lib.unescape(re.sub(r"<[^>]+>", " ", h)).replace("​", "").replace("\xa0", " ")
    out = []
    for line in t.split("\n"):
        line = re.sub(r"[ \t\r]+", " ", line).strip()
        if line and line not in ("|", "-"):
            out.append(line)
    return out


def _page_ok(page, hi: Optional[int] = None) -> str:
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        return f"page must be an integer >= 1, got {page!r}"
    if hi is not None and page > hi:
        return f"page must be <= {hi}, got {page}"
    return ""


def _limit_ok(limit, hi: int) -> str:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= hi:
        return f"limit must be an integer 1..{hi}, got {limit!r}"
    return ""


def _id_ok(value, name: str):
    """Positive integer id (int or digit string) → (int, error)."""
    if isinstance(value, bool):
        return None, f"{name} must be a positive integer, got {value!r}"
    s = str(value if value is not None else "").strip()
    if not re.fullmatch(r"\d{1,12}", s) or int(s) == 0:
        return None, f"{name} must be a positive integer, got {value!r}"
    return int(s), ""


def _page_meta(total: Optional[int], page: int, limit: int, rows: int) -> dict:
    if not isinstance(total, int):
        return {"total": None, "total_pages": None, "has_more": rows == limit}
    pages = math.ceil(total / limit) if limit else 0
    return {"total": total, "total_pages": pages, "has_more": page < pages}


_CONTACT = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+|(?<!\d)(?:\+?995[\s-]?)?(?:\(?\d{2,3}\)?[\s-]?)?"
                      r"(?:5\d{2}|2\d{2})[\s-]?\d{2}[\s-]?\d{2}[\s-]?\d{2}(?!\d)")


def _scrub_contacts(text: str) -> str:
    """Lines with an e-mail address or a phone number → placeholder."""
    return "\n".join("[contact details omitted]" if _CONTACT.search(line) else line
                     for line in (text or "").split("\n"))


_PN = re.compile(r"(?<!\d)\d{11}(?!\d)")


def _mask_numbers(text: str) -> str:
    return _PN.sub("[პ/ნ დამალულია]", text or "")


def _ge_iso_datetime(dt) -> Optional[str]:
    if not isinstance(dt, datetime):
        return None
    return dt.astimezone(GEORGIA_TZ).strftime("%Y-%m-%dT%H:%M")


def _ge_iso_date(dt) -> Optional[str]:
    if not isinstance(dt, datetime):
        return None
    return dt.astimezone(GEORGIA_TZ).date().isoformat()


def _dmy_to_iso(s: str) -> Optional[str]:
    """'30/11/2026' / '30.11.2026' / '30-11-26' → '2026-11-30' (None if not a date)."""
    m = re.match(r"\s*(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})", s or "")
    if not m:
        return None
    y = int(m.group(3))
    y = y + 2000 if y < 100 else y
    try:
        return date(y, int(m.group(2)), int(m.group(1))).isoformat()
    except ValueError:
        return None


def _amount(value) -> Optional[float]:
    """'1329055,00' / '44223,0000' / '7 500.5' → float (None if no number)."""
    s = str(value or "").replace("\xa0", " ").replace(" ", "")
    m = re.search(r"-?\d+(?:[.,]\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", "."))
    except ValueError:
        return None


# ══════════════════════════════════════════════════════════════
#  strict DWR reply parser (JavaScript literal subset — no eval)
# ══════════════════════════════════════════════════════════════

class DwrParseError(ValueError):
    """The DWR answer is not the expected JavaScript literal."""


_ESC = {'"': '"', "'": "'", "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r",
        "t": "\t", "0": "\0", "v": "\v"}
_NUM = re.compile(r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_IDENT = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
_MAX_DEPTH = 40


class _Lit:
    """Recursive-descent parser for the literal subset DWR emits: objects with bare or quoted keys,
    arrays, strings ('…' / "…" with \\uXXXX, \\xXX and single-char escapes), numbers, true / false /
    null and ``new Date(<ms>)`` (→ aware UTC datetime). Anything else raises DwrParseError."""

    def __init__(self, s: str, i: int = 0):
        self.s, self.i = s, i

    def _ws(self):
        s, i = self.s, self.i
        while i < len(s) and s[i] in " \t\r\n":
            i += 1
        self.i = i

    def expect(self, ch: str):
        self._ws()
        if self.s[self.i:self.i + 1] != ch:
            raise DwrParseError(f"expected {ch!r} at offset {self.i}")
        self.i += 1

    def value(self, depth: int = 0):
        if depth > _MAX_DEPTH:
            raise DwrParseError("nesting too deep")
        self._ws()
        s, i = self.s, self.i
        if i >= len(s):
            raise DwrParseError("unexpected end of answer")
        c = s[i]
        if c == "{":
            return self._obj(depth)
        if c == "[":
            return self._arr(depth)
        if c in "\"'":
            return self._str()
        if s.startswith("new Date(", i):
            self.i = i + 9
            self._ws()
            m = _NUM.match(s, self.i)
            if not m:
                raise DwrParseError(f"bad Date at offset {i}")
            self.i = m.end()
            self.expect(")")
            try:
                return datetime.fromtimestamp(float(m.group(0)) / 1000, tz=timezone.utc)
            except (OverflowError, OSError, ValueError) as e:
                raise DwrParseError(f"bad Date value at offset {i}") from e
        for word, val in (("null", None), ("true", True), ("false", False)):
            if s.startswith(word, i) and not (s[i + len(word):i + len(word) + 1].isalnum()):
                self.i = i + len(word)
                return val
        m = _NUM.match(s, i)
        if m:
            self.i = m.end()
            t = m.group(0)
            return float(t) if any(ch in t for ch in ".eE") else int(t)
        raise DwrParseError(f"unexpected {s[i:i + 20]!r} at offset {i}")

    def _str(self) -> str:
        s, q = self.s, self.s[self.i]
        i = self.i + 1
        out = []
        while True:
            if i >= len(s):
                raise DwrParseError("unterminated string")
            c = s[i]
            if c == q:
                self.i = i + 1
                return "".join(out)
            if c == "\\":
                n = s[i + 1:i + 2]
                if n == "u" and re.fullmatch(r"[0-9A-Fa-f]{4}", s[i + 2:i + 6]):
                    out.append(chr(int(s[i + 2:i + 6], 16)))
                    i += 6
                elif n == "x" and re.fullmatch(r"[0-9A-Fa-f]{2}", s[i + 2:i + 4]):
                    out.append(chr(int(s[i + 2:i + 4], 16)))
                    i += 4
                elif n in _ESC:
                    out.append(_ESC[n])
                    i += 2
                else:
                    raise DwrParseError(f"bad escape at offset {i}")
                continue
            out.append(c)
            i += 1

    def _key(self) -> str:
        self._ws()
        if self.s[self.i:self.i + 1] in ("'", '"'):
            return self._str()
        m = _IDENT.match(self.s, self.i)
        if not m:
            raise DwrParseError(f"bad key at offset {self.i}")
        self.i = m.end()
        return m.group(0)

    def _obj(self, depth: int) -> dict:
        self.i += 1
        out = {}
        self._ws()
        if self.s[self.i:self.i + 1] == "}":
            self.i += 1
            return out
        while True:
            k = self._key()
            self.expect(":")
            out[k] = self.value(depth + 1)
            self._ws()
            c = self.s[self.i:self.i + 1]
            self.i += 1
            if c == "}":
                return out
            if c != ",":
                raise DwrParseError(f"expected ',' or '}}' at offset {self.i - 1}")

    def _arr(self, depth: int) -> list:
        self.i += 1
        out = []
        self._ws()
        if self.s[self.i:self.i + 1] == "]":
            self.i += 1
            return out
        while True:
            out.append(self.value(depth + 1))
            self._ws()
            c = self.s[self.i:self.i + 1]
            self.i += 1
            if c == "]":
                return out
            if c != ",":
                raise DwrParseError(f"expected ',' or ']' at offset {self.i - 1}")


_CALLBACK = re.compile(r'dwr\.engine\.remote\.handle(Callback|Exception)\(\s*"[^"]*"\s*,\s*"[^"]*"\s*,')
_NEW_SESSION = re.compile(r'handleNewScriptSession\(\s*"([0-9A-Za-z*$\-_]{8,64})"\s*\)')


def parse_dwr_reply(raw: str):
    """DWR plaincall answer → ("callback" | "exception", value). Raises DwrParseError.

    Only the first handleCallback / handleException argument is parsed, with the strict literal
    parser; nothing in the answer is ever executed."""
    m = _CALLBACK.search(raw or "")
    if not m:
        b = re.search(r"handleBatchException\(\s*\{.*?message\s*:\s*'([^']*)'", raw or "", re.S)
        raise DwrParseError("DWR batch exception: " + (b.group(1) if b else "no callback in the answer"))
    p = _Lit(raw, m.end())
    value = p.value()
    p.expect(")")
    return ("callback" if m.group(1) == "Callback" else "exception"), value


# ══════════════════════════════════════════════════════════════
#  shared transport: class-level pacing per host, cache
# ══════════════════════════════════════════════════════════════

class _TbilisiBase(_StrictBase):
    """One request at a time per host across the process (>= MIN_INTERVAL), network errors and
    429 / 502–504 retried once, other HTTP statuses returned at once. ``_http`` returns
    ``(status, body_bytes, content_type)``; on a network failure ``(None, b"", error text)``."""

    MIN_INTERVAL = 1.5
    TIMEOUT = 60
    TTL = 3600
    CACHE_MAX = 128
    WARNING: dict = {}

    _host_lock = threading.Lock()
    _host_last: dict = {}
    _cache: dict = {}            # per subclass (re-bound below)

    def __init__(self, rate_limit: float = MIN_INTERVAL):
        super().__init__(rate_limit)
        self._cookies = {}

    def _pace(self, host: str):
        with _TbilisiBase._host_lock:
            wait = self.rate_limit - (time.time() - _TbilisiBase._host_last.get(host, 0.0))
            if wait > 0:
                time.sleep(wait)
            _TbilisiBase._host_last[host] = time.time()

    def _http(self, url: str, data: Optional[bytes] = None, headers: Optional[dict] = None,
              retries: int = 1):
        hdrs = {"User-Agent": self.UA, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
                "Accept-Language": "ka,en;q=0.9"}
        if headers:
            hdrs.update(headers)
        if self._cookies:
            hdrs["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        host = urllib.parse.urlsplit(url).netloc
        last = ""
        for attempt in range(retries + 1):
            self._pace(host)
            try:
                req = urllib.request.Request(url, data=data, headers=hdrs,
                                             method="POST" if data is not None else "GET")
                with urllib.request.urlopen(req, timeout=self.TIMEOUT) as resp:
                    self._keep_cookies(resp.headers)
                    return resp.status, resp.read(), resp.headers.get("Content-Type", "")
            except urllib.error.HTTPError as e:
                self._keep_cookies(e.headers)
                if e.code in (429, 502, 503, 504) and attempt < retries:
                    time.sleep(1 + attempt)
                    continue
                try:
                    body = e.read()
                except Exception:  # noqa: BLE001
                    body = b""
                return e.code, body, (e.headers.get("Content-Type", "") if e.headers else "")
            except Exception as e:  # noqa: BLE001 — network errors are retried
                last = f"{type(e).__name__}: {e}"
                if attempt < retries:
                    time.sleep(1 + attempt)
                    continue
        return None, b"", last or "no answer"

    def _keep_cookies(self, headers):
        for header in (headers.get_all("Set-Cookie") if headers else None) or []:
            m = re.match(r"\s*([^=;\s]+)=([^;]*)", header)
            if m:
                self._cookies[m.group(1)] = m.group(2)

    def _text(self, url: str, data: Optional[bytes] = None, headers: Optional[dict] = None, what: str = ""):
        """→ (text, None) | (None, error dict)."""
        status, body, ctype = self._http(url, data=data, headers=headers)
        if status is None:
            return None, _err(f"{what or url}: {ctype}", "network_error", self.WARNING)
        if status != 200:
            code = {404: "not_found", 403: "blocked", 401: "login_required", 429: "rate_limited"}.get(status, "http_error")
            return None, _err(f"{what or url}: HTTP {status}", code, self.WARNING, http_status=status)
        return body.decode("utf-8", "replace"), None

    # cache (class level, per subclass)
    def _cached(self, key):
        hit = type(self)._cache.get(key)
        if hit and time.time() - hit[0] < self.TTL:
            return copy.deepcopy(hit[1])
        return None

    def _store(self, key, value):
        cache = type(self)._cache
        if len(cache) >= self.CACHE_MAX:
            cache.pop(min(cache, key=lambda k: cache[k][0]), None)
        cache[key] = (time.time(), copy.deepcopy(value))
        return value


# ══════════════════════════════════════════════════════════════
#  1. Tbilisi Architecture Service — public search (DWR)
# ══════════════════════════════════════════════════════════════

STATUS_LABELS = {
    1: ("თანხმობა", "approved"), 2: ("უარყოფა", "refused"), 5: ("განხილვის პროცესში", "in progress"),
    6: ("განხილვის პროცესში", "in progress (re-review)"), 7: ("შუალედური", "intermediate"),
    8: ("დრაფტი", "draft"), 9: ("განხილვის პროცესში", "in progress (response mode)"),
    11: ("განუხილველი", "not reviewed"), 12: ("პირობადადებული", "approved with conditions"),
    20: ("განხილვის პროცესში", "in progress (at the commission)"),
    21: ("განხილვის პროცესში", "in progress (sent to other bodies)"),
    25: ("გადახდის მოლოდინში", "awaiting payment"), 26: ("კულტურაში გაგზავნილი", "sent to the culture authority"),
    27: ("ძალადაკარგული", "void"), 28: ("დასრულებული (ლეგალიზება)", "finished (legalisation)"),
    29: ("ვიზიტის დანიშვნის მოლოდინში", "awaiting a visit appointment"),
    30: ("ექსკლუზიური მომსახურების მოლოდინში", "awaiting exclusive service"),
    32: ("ექსკლუზიური მომსახურების გადახდის მოლოდინში", "awaiting exclusive-service payment"),
    33: ("ექსკლუზიური მომსახურების ვიზიტის მოლოდინში", "awaiting exclusive-service visit"),
}

_ALL_PUBLIC = [1, 2, 5, 6, 7, 9, 11, 12, 20, 21, 25, 26, 27, 28]

# key → (form value, label ka, label en, wire field, wire value) — the public form's own rules
STATUS_FILTERS = {
    "all": (-1, "ყველა", "all (the public form's default set)", "docStatusIds", _ALL_PUBLIC),
    "finished": (-2, "დასრულებული", "finished", "documentStatusIds", [1, 2, 7, 11, 12, 27, 28]),
    "approved": (1, "თანხმობა", "approved", "documentStatusId", 1),
    "refused": (2, "უარყოფა", "refused", "documentStatusId", 2),
    "in_progress": (5, "განხილვის პროცესში", "in progress", "documentStatusIds", [5, 6, 9, 20, 29, 30, 32, 33]),
    "intermediate": (7, "შუალედური", "intermediate", "documentStatusIds", [7, 25]),
    "response_mode": (9, "პასუხის რეჟიმში", "response mode", "documentStatusId", 9),
    "not_reviewed": (11, "განუხილველი", "not reviewed", "documentStatusId", 11),
    "approved_with_conditions": (12, "პირობადადებული", "approved with conditions", "documentStatusId", 12),
    "sent_to_culture": (26, "კულტურაში გაგზავნილი", "sent to the culture authority", "documentStatusId", 26),
    "void": (27, "ძალადაკარგული", "void", "documentStatusId", 27),
    "finished_legalisation": (28, "დასრულებული (ლეგალიზება)", "finished (legalisation)", "documentStatusId", 28),
}
_STATUS_BY_ID = {v[0]: k for k, v in STATUS_FILTERS.items()}

BUILDING_CLASSES = {2: "II კლასი", 3: "III კლასი", 4: "IV კლასი"}
_ROMAN = {"II": 2, "III": 3, "IV": 4}

CASE_KINDS_FALLBACK = [
    {"id": 1, "name": "მშენებლობის ნებართვები", "name_en": "construction permits"},
    {"id": 2, "name": "ლეგალიზება", "name_en": "legalisation"},
    {"id": 4, "name": "I კლასის ობიექტები", "name_en": "class I objects"},
    {"id": 3, "name": "სხვა განაცხადები", "name_en": "other applications"},
]
_CASE_EN = {c["id"]: c["name_en"] for c in CASE_KINDS_FALLBACK}

_DECIDED = {1, 2, 7, 11, 12, 26, 27, 28}
_NAME_RE = re.compile(r"[^\W\d_][^\W\d_\-' ]*(?:[\-' ][^\W\d_]+)*")
_CAD_RE = re.compile(r"\d{2}(?:\.\d{1,4}){2,6}")


def _xml_tags(xml: str, tag: str) -> list:
    return [_html_lib.unescape(v).strip() for v in re.findall(rf"<{tag}>(.*?)</{tag}>", xml or "", re.S)]


def _nomenclature(cached_info: str) -> dict:
    """cachedInfo XML (\\0-padded) → whitelisted nomenclature fields. Regex over flat tags only."""
    xml = (cached_info or "").replace("\0", "")

    def one(tag):
        v = _xml_tags(xml, tag)
        return v[0] if v and v[0] not in ("", "-") else None

    case_id = one("caseId")
    case_id = int(case_id) if case_id and case_id.isdigit() else None
    class_id = one("classId")
    out = {
        "case_kind_id": case_id,
        "case_kind": _CASE_EN.get(case_id),
        "parent_category": one("parentCategoryName"),
        "category": one("categoryName"),
        "action": one("actionName"),
        "building_class": one("className"),
        "building_class_id": int(class_id) if class_id and class_id.isdigit() else None,
        "stages": [s for s in _xml_tags(xml, "stadiums") if s and s != "-"],
    }
    official = one("executorEmployeeName")
    return out, official


class TbilisiArchitectureAPI(_TbilisiBase):
    """Public search of the Tbilisi Architecture Service's answers (tas.ge → "სამსახურის პასუხის
    მოძებნა"; DWR at docs.tbilisi.gov.ge/architect) + the decision PDF. See the module docstring."""

    HOST = "https://docs.tbilisi.gov.ge"
    DWR = HOST + "/architect/dwr/call/plaincall/"
    PAGE = "/architect/publicInformation.html"
    BODY = "ქალაქ თბილისის მუნიციპალიტეტის არქიტექტურის სამსახური"
    KIND = "administrative_body"
    BINDING = ("individual administrative act of the Tbilisi Architecture Service (appealable); the "
               "search row is a reference copy")
    WARNING = ARCH_WARNING
    PAGE_SIZE = 25
    SESSION_TTL = 20 * 60
    MAX_TEXT = 4000
    _cache: dict = {}

    def __init__(self, rate_limit: float = _TbilisiBase.MIN_INTERVAL):
        super().__init__(rate_limit)
        self._lock = threading.RLock()
        self._sid = ""
        self._sid_at = 0.0
        self._batch = 0
        self._page_id = "ordo" + format(int(time.time() * 1000) % 0xFFFFFFF, "x")

    # ── DWR plumbing ─────────────────────────────────────────────
    @staticmethod
    def _enc(value, entries: list, prefix: str) -> str:
        """Python value → DWR wire value; nested values become separate c0-eN entries."""
        if value is None:
            return "null:null"
        if isinstance(value, bool):
            return f"boolean:{'true' if value else 'false'}"
        if isinstance(value, (int, float)):
            return f"number:{value}"
        if isinstance(value, datetime):
            return f"date:{int(value.timestamp() * 1000)}"
        if isinstance(value, str):
            return "string:" + urllib.parse.quote(value, safe="-_.!~*'()")
        if isinstance(value, (list, tuple)):
            refs = []
            for v in value:
                name = f"{prefix}-e{len(entries) + 1}"
                slot = [name, None]
                entries.append(slot)
                slot[1] = TbilisiArchitectureAPI._enc(v, entries, prefix)
                refs.append(f"reference:{name}")
            return "array:[" + ",".join(refs) + "]"
        if isinstance(value, dict):
            parts = []
            for k, v in value.items():
                name = f"{prefix}-e{len(entries) + 1}"
                slot = [name, None]
                entries.append(slot)
                slot[1] = TbilisiArchitectureAPI._enc(v, entries, prefix)
                parts.append(f"{urllib.parse.quote(str(k), safe='')}:reference:{name}")
            return "Object_Object:{" + ", ".join(parts) + "}"
        raise TypeError(f"cannot encode {type(value).__name__}")

    def _body(self, script: str, method: str, params: list, script_session: str) -> bytes:
        lines = ["callCount=1", "nextReverseAjaxIndex=0", f"c0-scriptName={script}",
                 f"c0-methodName={method}", "c0-id=0"]
        entries: list = []
        top = []
        for i, p in enumerate(params):
            top.append((f"c0-param{i}", self._enc(p, entries, "c0")))
        lines += [f"{n}={v}" for n, v in entries]
        lines += [f"{n}={v}" for n, v in top]
        self._batch += 1
        lines += [f"batchId={self._batch}", "instanceId=0",
                  "page=" + urllib.parse.quote(self.PAGE, safe=""), "httpSessionId=",
                  f"scriptSessionId={script_session}", "windowName=", ""]
        return "\n".join(lines).encode("utf-8")

    def _post_dwr(self, script: str, method: str, params: list, script_session: str):
        url = f"{self.DWR}{script}.{method}.dwr"
        return self._text(url, data=self._body(script, method, params, script_session),
                          headers={"Content-Type": "text/plain", "Origin": self.HOST,
                                   "Referer": self.HOST + self.PAGE, "Accept": "*/*"},
                          what=f"{script}.{method}")

    def _session(self):
        """Script session id from __System.generateId (cached per instance) → (id, error)."""
        if self._sid and time.time() - self._sid_at < self.SESSION_TTL:
            return self._sid, None
        raw, err = self._post_dwr("__System", "generateId", [], "")
        if err:
            return None, err
        m = _NEW_SESSION.search(raw) or re.search(r'handleCallback\(\s*"[^"]*"\s*,\s*"[^"]*"\s*,\s*"([0-9A-Za-z*$\-_]{8,64})"', raw)
        if not m:
            return None, _err("the DWR server gave no script session id (layout changed?)", "layout_changed",
                              self.WARNING)
        self._sid, self._sid_at = m.group(1), time.time()
        self._cookies["DWRSESSIONID"] = self._sid
        return self._sid, None

    def _call(self, script: str, method: str, params: list):
        """One public-search DWR call → (value, None) | (None, error). One retry with a fresh
        script session when the server rejects the session."""
        with self._lock:
            for attempt in range(2):
                sid, err = self._session()
                if err:
                    return None, err
                raw, err = self._post_dwr(script, method, params, f"{sid}/{self._page_id}")
                if err:
                    return None, err
                low = raw[:3000].lower()
                if "captcha" in low:
                    return None, _err("the server asked for a CAPTCHA — not worked around", "captcha_required",
                                      self.WARNING)
                try:
                    kind, value = parse_dwr_reply(raw)
                except DwrParseError as e:
                    if attempt == 0 and ("session" in str(e).lower()):
                        self._sid = ""
                        continue
                    return None, _err(f"unexpected DWR answer: {e}", "layout_changed", self.WARNING)
                if kind == "exception":
                    msg = value.get("message") if isinstance(value, dict) else str(value)
                    if attempt == 0 and msg and "session" in msg.lower():
                        self._sid = ""
                        continue
                    return None, _err(f"the search service raised an error: {msg}", "site_error", self.WARNING)
                return value, None
        return None, _err("DWR session could not be established", "site_error", self.WARNING)

    # ── public API ───────────────────────────────────────────────
    def statuses(self) -> dict:
        """The public form's status filter values (static, from the site's own JS)."""
        items = [{"key": k, "form_value": v[0], "label": v[1], "label_en": v[2],
                  "matches_status_ids": (v[4] if isinstance(v[4], list) else [v[4]])}
                 for k, v in STATUS_FILTERS.items()]
        return {"source": self.BODY, "items": items,
                "row_status_labels": {str(k): {"ka": v[0], "en": v[1]} for k, v in STATUS_LABELS.items()},
                "note": ("'all' (default) is the public form's status set; drafts (8) are never searched. "
                         "Statuses 5, 6, 9, 20, 21 are all shown publicly as 'განხილვის პროცესში'."),
                "authority_level": AUTHORITY_ADMIN_BODY}

    def case_kinds(self) -> dict:
        """Nomenclature case kinds (live ``Administration.getNomenklatureCases``, 1 h cache) and the
        building-class filter values."""
        cached = self._cached("case_kinds")
        if cached:
            return cached
        value, err = self._call("Administration", "getNomenklatureCases", [])
        live = True
        items = []
        if err is None and isinstance(value, dict) and value.get("isSuccess") and isinstance(value.get("source"), list):
            for r in value["source"]:
                if isinstance(r, dict) and isinstance(r.get("nomenklatureCaseId"), int):
                    cid = r["nomenklatureCaseId"]
                    items.append({"id": cid, "name": str(r.get("nomenklatureCaseName") or ""),
                                  "name_en": _CASE_EN.get(cid)})
        if not items:
            if err and err.get("error_code") in ("captcha_required",):
                return err
            live = False
            items = copy.deepcopy(CASE_KINDS_FALLBACK)
        out = {"source": self.BODY, "items": items, "live": live,
               "building_classes": [{"value": k, "label": v} for k, v in BUILDING_CLASSES.items()],
               "note": ("Each row carries case_kind_id. The server ignores a case kind on its own, so "
                        "search() offers building_class (II–IV, construction permits) as the filter; "
                        "class I objects are case kind 4."),
               "authority_level": AUTHORITY_ADMIN_BODY}
        if not live:
            out["live_error"] = (err or {}).get("error", "unexpected answer")
            return out
        return self._store("case_kinds", out)

    def search(self, document_no: str = "", decision_no: str = "", cadastral_code: str = "",
               applicant_first_name: str = "", applicant_last_name: str = "", architect: str = "",
               date_from: str = "", date_to: str = "", issued_from: str = "", issued_to: str = "",
               status: str = "all", building_class=None, page: int = 1, limit: int = 25) -> dict:
        """Public search of the Architecture Service's applications and answers (one page).

        date_from / date_to = application date, issued_from / issued_to = decision date (inclusive,
        YYYY-MM-DD / DD.MM.YYYY). status: a key of statuses() or its form value. building_class:
        2|3|4 or "II"|"III"|"IV". An applicant-name search needs first AND last name unless another
        filter is given; its rows are name matches only."""
        bad = _page_ok(page) or _limit_ok(limit, self.PAGE_SIZE)
        if bad:
            return _err(bad, warning=self.WARNING)
        q: dict = {"applicationId": 2}
        filters: dict = {}

        doc = re.sub(r"\s+", "", str(document_no or "")).upper()
        if doc:
            if not doc.startswith("AR1"):
                doc = "AR1" + doc            # the site's own rule
            if not re.fullmatch(r"AR1\d{1,10}", doc):
                return _err(f"document_no must look like AR1… followed by digits, got {document_no!r}",
                            warning=self.WARNING)
            q["documentNo"] = filters["document_no"] = doc
        dec = str(decision_no or "").strip().lstrip("№N").strip()
        if dec:
            if not re.fullmatch(r"\d{1,12}", dec):
                return _err(f"decision_no must be digits, got {decision_no!r}", warning=self.WARNING)
            q["responseMotionId"] = filters["decision_no"] = dec
        cad = str(cadastral_code or "").strip()
        if cad:
            if not _CAD_RE.fullmatch(cad):
                return _err(f"cadastral_code must be a dotted code like 01.16.05.002.035, got {cadastral_code!r}",
                            warning=self.WARNING)
            q["naprCadCode"] = filters["cadastral_code"] = cad
        arch = re.sub(r"\s+", " ", str(architect or "")).strip()
        if arch:
            if len(arch) < 3:
                return _err("architect must be at least 3 characters", warning=self.WARNING)
            q["architectName"] = filters["architect"] = arch
        for raw, key, wire in ((date_from, "date_from", "fromDate"), (date_to, "date_to", "toDate"),
                               (issued_from, "issued_from", "responseFromDate"),
                               (issued_to, "issued_to", "responseToDate")):
            if raw:
                d = _parse_date(raw)
                if not d:
                    return _err(f"{key} must be a date as YYYY-MM-DD, DD.MM.YYYY or DD/MM/YYYY, got {raw!r}",
                                warning=self.WARNING)
                q[wire] = datetime(d.year, d.month, d.day, tzinfo=GEORGIA_TZ)
                filters[key] = d.isoformat()
        for a, b, label in (("fromDate", "toDate", "date"), ("responseFromDate", "responseToDate", "issued")):
            if a in q and b in q and q[a] > q[b]:
                return _err(f"{label} period: the start is after the end", warning=self.WARNING)

        st = status if status not in (None, "") else "all"
        if isinstance(st, int) and not isinstance(st, bool):
            st = _STATUS_BY_ID.get(st, st)
        if st not in STATUS_FILTERS:
            return _err(f"status must be one of {sorted(STATUS_FILTERS)} (or their form values), got {status!r}",
                        warning=self.WARNING)
        _, _, _, field, wire_value = STATUS_FILTERS[st]
        q[field] = wire_value
        if st != "all":
            filters["status"] = st

        if building_class not in (None, ""):
            bc = building_class
            if isinstance(bc, str):
                bc = _ROMAN.get(bc.strip().upper().replace("კლასი", "").strip(), bc.strip())
                bc = int(bc) if isinstance(bc, str) and bc.isdigit() else bc
            if bc not in BUILDING_CLASSES:
                return _err("building_class must be 2, 3 or 4 (II, III, IV); class I objects are case kind 4 "
                            "(not filterable here)", warning=self.WARNING)
            q.update({"caseId": 1, "categoryTypeId": 1, "classId": bc})
            filters["building_class"] = BUILDING_CLASSES[bc]

        first = re.sub(r"\s+", " ", str(applicant_first_name or "")).strip()
        last = re.sub(r"\s+", " ", str(applicant_last_name or "")).strip()
        name_search = bool(first or last)
        if name_search:
            for v, label in ((first, "applicant_first_name"), (last, "applicant_last_name")):
                if v and (len(v) < 2 or not _NAME_RE.fullmatch(v)):
                    return _err(f"{label} must be letters only (>= 2), got {v!r}", warning=self.WARNING)
            other = {k for k in filters if k != "status"}
            if not (first and last) and not other:
                return _err("an applicant-name search needs first AND last name unless another filter "
                            "(number, cadastral code, architect, dates, class) is given", warning=self.WARNING)
            if first:
                q["authorFirstName"] = filters["applicant_first_name"] = first
            if last:
                q["authorLastName"] = filters["applicant_last_name"] = last

        q["start"] = (page - 1) * limit
        q["limit"] = limit
        key = ("search", tuple(sorted((k, str(v)) for k, v in q.items())))
        cached = self._cached(key)
        if cached:
            return cached
        value, err = self._call("DocumentManager", "getDocsForPublicInfo", [q])
        if err:
            return err
        if not isinstance(value, dict) or not value.get("isSuccess"):
            msg = value.get("errorMessage") if isinstance(value, dict) else None
            return _err(f"the search service answered isSuccess=false{': ' + str(msg) if msg else ''}",
                        "site_error", self.WARNING)
        rows = value.get("source") or []
        totals = value.get("sources") or []
        total = totals[0] if totals and isinstance(totals[0], int) else None
        if not isinstance(rows, list):
            return _err("unexpected answer shape (source is not a list)", "layout_changed", self.WARNING)
        items = [self._row(r, name_search) for r in rows if isinstance(r, dict)]
        out = {"source": self.BODY, "source_url": "https://tas.ge/?p=searchdocument&menuItemId=7104",
               "filters": filters, "page": page, "page_size": limit,
               **_page_meta(total, page, limit, len(items)), "items": items,
               "order_note": "server order (no sort option): an unfiltered search starts with 2012 applications",
               "authority_level": AUTHORITY_ADMIN_BODY, "kind": self.KIND, "binding": self.BINDING,
               "warning": self.WARNING}
        if name_search:
            out["identity_warning"] = NAME_MATCH_WARNING
        return self._store(key, out)

    def _row(self, r: dict, name_search: bool) -> dict:
        doc_id = r.get("documentId") if isinstance(r.get("documentId"), int) else None
        sid = r.get("documentStatusId") if isinstance(r.get("documentStatusId"), int) else None
        label = STATUS_LABELS.get(sid, (None, None))
        nomen, official = _nomenclature(r.get("cachedInfo") if isinstance(r.get("cachedInfo"), str) else "")
        text = r.get("responseText") if isinstance(r.get("responseText"), str) else ""
        text = _mask_numbers(_html_to_text(text)) if text else ""
        truncated = len(text) > self.MAX_TEXT
        deadline = r.get("deadLineDate")
        deadline = _ge_iso_date(deadline) if isinstance(deadline, datetime) and deadline.year >= 2005 else None
        address = r.get("address") if isinstance(r.get("address"), str) else ""
        item = {
            "document_id": doc_id,
            "number": r.get("documentNo") if isinstance(r.get("documentNo"), str) else None,
            "application_date": _ge_iso_datetime(r.get("registrationDate") or r.get("createDate")),
            "deadline": deadline,
            "status_id": sid, "status": label[0], "status_en": label[1],
            "address": re.sub(r"\s+", " ", address).strip(" ,;") or None,
            "nomenclature": nomen,
            "handling_official": official,
            "decision_text": (text[:self.MAX_TEXT].rstrip() + " …") if truncated else (text or None),
            "decision_text_truncated": truncated,
            "decision_pdf_url": (f"{self.HOST}/NewArchitectureResponse?documentId={doc_id}"
                                 if doc_id and (text or sid in _DECIDED) else None),
            "public_url": f"https://tas.ge/?p=publicpage&documentId={doc_id}" if doc_id else None,
        }
        if name_search:
            item["match"] = "name_only"
        return item

    # ── decision PDF ─────────────────────────────────────────────
    def decision(self, document_id, include_personal: bool = False, max_chars: int = 20000,
                 offset: int = 0) -> dict:
        """Text of the decision / order PDF of one application (``NewArchitectureResponse``) with the
        printed fields parsed. Owner / applicant personal numbers, private names and the applicant's
        address are masked unless include_personal=True."""
        doc_id, bad = _id_ok(document_id, "document_id")
        if bad:
            return _err(bad, warning=self.WARNING)
        if isinstance(max_chars, bool) or not isinstance(max_chars, int) or not 500 <= max_chars <= 100000:
            return _err("max_chars must be an integer 500..100000", warning=self.WARNING)
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return _err("offset must be an integer >= 0", warning=self.WARNING)
        url = f"{self.HOST}/NewArchitectureResponse?documentId={doc_id}"
        key = ("decision_text", doc_id)
        doc = self._cached(key)
        if doc is None:
            status, body, ctype = self._http(url, headers={"Accept": "application/pdf,*/*;q=0.8"})
            if status is None:
                return _err(f"decision PDF: {ctype}", "network_error", self.WARNING)
            if status in (404, 500) or (status == 200 and not body[:1024].lstrip().startswith(b"%PDF")):
                return _err(f"no decision document for documentId {doc_id} (HTTP {status}: unknown id, or "
                            "the application has no decision yet)", "not_found", self.WARNING,
                            http_status=status)
            if status != 200:
                return _err(f"decision PDF: HTTP {status}", "http_error", self.WARNING, http_status=status)
            try:
                import pdf_text                     # lazy: needs pypdfium2
            except ImportError as e:              # pragma: no cover
                return _err(f"pdf_text is not importable: {e}", "dependency_missing", self.WARNING)
            res = pdf_text.extract_pdf_text(bytes(body))
            if res.get("error"):
                code = "dependency_missing" if "pypdfium2" in res["error"] else "pdf_error"
                return _err(f"decision PDF: {res['error']}", code, self.WARNING)
            doc = {"text": res.get("text") or "", "pages": res.get("pages"),
                   "scanned": bool(res.get("scanned")), "size_bytes": len(body)}
            self._store(key, doc)       # raw text kept in memory only (same process), never on disk
        return self._decision_out(doc_id, url, doc, include_personal, max_chars, offset)

    def _decision_out(self, doc_id, url, doc, include_personal, max_chars, offset) -> dict:
        raw = doc["text"]
        fields = parse_decision_fields(raw)
        if include_personal:
            text, masked = raw, None
        else:
            text, masked = mask_decision_text(raw)
        part = text[offset:offset + max_chars]
        nxt = offset + len(part)
        out = {"source": self.BODY, "document_id": doc_id, "pdf_url": url, **fields,
               "pages": doc.get("pages"), "scanned": doc.get("scanned"),
               "chars": len(text), "offset": offset, "text": part,
               "next_offset": nxt if nxt < len(text) else None,
               "public_url": f"https://tas.ge/?p=publicpage&documentId={doc_id}",
               "authority_level": AUTHORITY_ADMIN_BODY, "kind": self.KIND, "binding": self.BINDING,
               "warning": self.WARNING}
        if include_personal:
            out["personal_data_warning"] = DECISION_PERSONAL_WARNING
            out["personal_data"] = "included"
        else:
            out["personal_data"] = "masked"
            out["personal_data_masked"] = masked
        return out


_OWNER_PN = re.compile(r"(?:[^\W\d_][\w.\-]*[ \t\n]+){1,4}\(\s*(?:(?:P/N|პ/ნ)\s*:?\s*)?\d{11}\s*\)")
_APPLICANT_PN = re.compile(r"(?:[^\W\d_][\w.\-]*[ \t]+){1,4}(?:P/N|პ/ნ|პ.ნ\.?)\s*:?\s*\d{11}")
_LABELLED = re.compile(r"^(\.?[^\n:]*?(?:დამკვეთ|განმცხადებ|მესაკუთრ)[^\n:]*?"
                       r"(?:სახელი(?:\s+და\s+გვარი)?|გვარი|პირადი\s+ნომერი|მისამართი)\.?\s*:)\s*(\S.*)$")


def mask_decision_text(text: str):
    """Mask private persons' data in an Architecture Service decision text → (text, counts).

    * an owner / any party written ``<name> (P/N: <11 digits>)`` → ``[ფიზიკური პირი — დამალულია]``
      (legal-entity owners ``<name> (<9 digits>)`` stay);
    * an applicant line ``<name> პ/ნ <11 digits>`` → masked, and the ``მისამართი:`` line right after
      it (the applicant's home address) too;
    * labelled fields of the customer / applicant / owner (name, personal number, address) → value masked;
    * any remaining 11-digit number → ``[პ/ნ დამალულია]``."""
    counts = {"owner_or_party_names": 0, "applicant_lines": 0, "applicant_addresses": 0,
              "labelled_fields": 0, "personal_numbers": 0}
    t, n = _OWNER_PN.subn(lambda m: ("\n" if m.group(0).startswith("\n") else "") + "[ფიზიკური პირი — დამალულია]",
                          text or "")
    counts["owner_or_party_names"] += n
    out = []
    mask_address = False
    for line in t.split("\n"):
        s, n = _APPLICANT_PN.subn("[ფიზიკური პირი — დამალულია]", line)
        if n:
            counts["applicant_lines"] += n
            out.append(s)
            mask_address = True
            continue
        if mask_address and re.match(r"\s*მისამართი\s*:", s):
            s = "მისამართი: [დამალულია]"
            counts["applicant_addresses"] += 1
            out.append(s)
            mask_address = False
            continue
        mask_address = False
        m = _LABELLED.match(s)
        if m and "არქიტექტორ" not in m.group(1) and "დამალულია" not in m.group(2):
            s = f"{m.group(1)} [დამალულია]"
            counts["labelled_fields"] += 1
        s, n = _PN.subn("[პ/ნ დამალულია]", s)
        counts["personal_numbers"] += n
        out.append(s)
    return "\n".join(out), counts


def parse_decision_fields(text: str) -> dict:
    """Printed header fields of a decision PDF (no personal data)."""
    t = text or ""

    def grab(rx):
        m = re.search(rx, t)
        return m.group(1).strip() if m else None

    dec = re.search(r"(გადაწყვეტილება|ბრძანება)\s*№\s*(\d+)", t)
    cad = grab(r"საკადასტრო კოდი:\s*([^\n]+)")
    addr = re.search(r"მისამართი:\s*(.+?)(?=\n(?:ნაკვეთის დანიშნულება|ფართობი|მესაკუთრე|ნომენკლატურა)|\Z)", t, re.S)
    area = grab(r"ფართობი:\s*([\d.,]+)\s*კვ")
    return {
        "number": grab(r"განცხადების ნომერი:\s*(AR\d+)"),
        "decision_kind": ({"გადაწყვეტილება": "decision", "ბრძანება": "order"}[dec.group(1)] if dec else None),
        "decision_no": dec.group(2) if dec else None,
        "issued": _dmy_to_iso(grab(r"გაცემის თარიღი:\s*(\S+)") or ""),
        "received": _dmy_to_iso(grab(r"შემოსვლის თარიღი:\s*(\S+)") or ""),
        "result": grab(r"შედეგი:\s*([^\n]+)"),
        "cadastral_codes": _CAD_RE.findall(cad or ""),
        "address": re.sub(r"\s+", " ", addr.group(1)).strip() if addr else None,
        "land_purpose": grab(r"ნაკვეთის დანიშნულება:\s*([^\n]+)"),
        "area_sqm": _amount(area) if area else None,
    }


# ══════════════════════════════════════════════════════════════
#  2. Tbilisi City Council — legal acts and sessions
# ══════════════════════════════════════════════════════════════

_MONTHS = (("იანვ", 1), ("თებ", 2), ("მარტ", 3), ("აპრ", 4), ("მაის", 5), ("ივნ", 6), ("ივლ", 7),
           ("აგვ", 8), ("სექტ", 9), ("ოქტ", 10), ("ნოემ", 11), ("დეკ", 12))


def _ka_date(text: str) -> Optional[str]:
    """'2026 წლის 20 ნოემბრის' / '(14.11.2017)' → ISO date."""
    m = re.search(r"(\d{4})\s*წლის\s*(\d{1,2})\s*([ა-ჿ]+)", text or "")
    if m:
        for stem, mon in _MONTHS:
            if m.group(3).startswith(stem):
                try:
                    return date(int(m.group(1)), mon, int(m.group(2))).isoformat()
                except ValueError:
                    return None
    m = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", text or "")
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
        except ValueError:
            return None
    return None


class TbilisiCouncilAPI(_TbilisiBase):
    """tbsakrebulo.gov.ge: ordinances, resolutions, draft acts, session agendas and minutes.
    Each list is ONE page on the site (fetched once, 1 h cache) — filtered and paged locally."""

    BASE = "https://tbsakrebulo.gov.ge"
    BODY = "ქალაქ თბილისის მუნიციპალიტეტის საკრებულო"
    KIND = "local_self_government_body"
    WARNING = COUNCIL_WARNING
    ACT_KINDS = {
        "ordinance": (333, "განკარგულება", "individual legal act of the City Council (ordinance)"),
        "resolution": (330, "დადგენილება", "normative act of the City Council (resolution) — check matsne"),
        "draft": (430, "დადგენილების პროექტი", "draft act — not adopted, no legal force"),
    }
    SESSION_KINDS = {"agenda": (247, "სხდომის დღის წესრიგი"), "minutes": (412, "სხდომის ოქმი")}
    MAX_LIMIT = 50
    _cache: dict = {}

    def _list_page(self, url: str, what: str):
        key = ("page", url)
        hit = self._cached(key)
        if hit is not None:
            return hit, None
        raw, err = self._text(url, what=what)
        if err:
            return None, err
        return self._store(key, raw), None

    @staticmethod
    def _rows(raw: str, m: int, param: str, sid: int) -> list:
        """[(member_id, inner_html)] in page order."""
        rx = re.compile(r'<a href="\?m=%d&(?:amp;)?%s_id=%d&(?:amp;)?member=(\d+)&(?:amp;)?%s=">' % (m, param, sid, param))
        parts = rx.split(raw or "")
        out = []
        for i in range(1, len(parts), 2):
            body = parts[i + 1]
            mt = re.search(r'<div class="titlefont[^"]*"[^>]*>(.*?)</div>', body, re.S)
            out.append((int(parts[i]), mt.group(1) if mt else ""))
        return out

    def _abs(self, href: str) -> str:
        href = _html_lib.unescape(href.strip())
        if href.startswith("../"):
            href = href[2:]
        u = urllib.parse.urljoin(self.BASE + "/", href.lstrip("/") if not href.startswith("http") else href)
        return u.replace("http://", "https://")

    _KIND_WORDS = ("განკარგულება", "დადგენილება", "განკატგულება", "დდგენილება", "გაკარგულება")

    @classmethod
    def _act_number(cls, text: str):
        """'განკარგულება N607. Title' / 'გ ანკარგულება N336.' / 'დადგენილება N46-83.,,Title' /
        '2023 წლის განკარგულება N5 …' → (number, title); (None, title) when no number is printed."""
        m = re.match(r"\s*(?:\d{4}\s*წლის\s*)?([ა-ჿ ]{4,30}?)\s*(N|№)?\s*(\d+(?:\s*-\s*\d+)?)"
                     r"(?=[\s.,:;)„\"“]|$)[\s.,:;)]*", text or "")
        if m:
            word = re.sub(r"\s+", "", m.group(1))
            if word in cls._KIND_WORDS or (m.group(2) and len(word) >= 8):
                return re.sub(r"\s+", "", m.group(3)), text[m.end():].strip()
        return None, re.sub(r"^დადგენილების\s+პროექტი\s*[:\-–]\s*", "", text or "").strip()

    def _parse_acts(self, raw: str, kind: str) -> list:
        sid, word, _ = self.ACT_KINDS[kind]
        items, year_ctx, convocation = [], None, None
        for member, inner in self._rows(raw, 501, "service2", sid):
            text = _clean(inner)
            hrefs = [self._abs(h) for h in re.findall(r'href="([^"]+)"', inner)]
            pdfs = [h for h in hrefs if h.lower().endswith(".pdf")]
            compact = re.sub(r"\s+", "", text)
            number, title = self._act_number(text)
            if not pdfs:
                ym = re.fullmatch(r"(\d{4})წელი", compact)
                if ym:
                    year_ctx = int(ym.group(1))
                    continue
                if "მოწვევ" in compact:
                    spaced = re.search(r"(?:^|\s)\S\s\S\s\S(?:\s|$)", text)    # "მ ე შ ვ ი დ ე …"
                    convocation, year_ctx = (compact if spaced else text), None
                    continue
                if not text or not number:
                    continue
            year = None
            for h in pdfs:
                ym = (re.search(r"/(\d{4})/", h) or re.search(r"/\d{1,2}\.\d{1,2}\.(\d{4})/", h)
                      or re.search(r"-(\d{4})\d?(?:-\d+)?\.pdf$", h, re.I))
                if ym:
                    year = int(ym.group(1))
                    break
            year = year or year_ctx
            reg = (re.search(r"№\s*(\d[\d\-]*\d)\s+(\d{1,2}\.\d{1,2}\.\d{4})\s*\)?\s*$", text)
                   if kind == "draft" else None)
            if reg and not number:
                number = reg.group(1)          # the council's registration number of the draft
            items.append({"number": number, "year": year, "title": title or text,
                          "registered": _ka_date(reg.group(2)) if reg else None,
                          "full_title": text, "pdf_url": pdfs[0] if pdfs else None,
                          "other_pdf_urls": pdfs[1:] or None, "member_id": member,
                          "detail_url": f"{self.BASE}/index.php?m=501&service2_id={sid}&member={member}&service2=",
                          "convocation": convocation, "scanned_pdf": True if pdfs else None})
        return items

    def acts(self, kind: str = "ordinance", year=None, number: str = "", query: str = "",
             page: int = 1, limit: int = 20) -> dict:
        """City Council acts of one kind (ordinance | resolution | draft), site order (newest first),
        filtered locally by year, number (exact, e.g. "607" or "62-85") and query words (all must
        occur in the title, case-insensitive)."""
        if kind not in self.ACT_KINDS:
            return _err(f"kind must be one of {list(self.ACT_KINDS)}, got {kind!r}", warning=self.WARNING)
        bad = _page_ok(page) or _limit_ok(limit, self.MAX_LIMIT)
        if bad:
            return _err(bad, warning=self.WARNING)
        if year not in (None, ""):
            if isinstance(year, bool) or not re.fullmatch(r"\d{4}", str(year).strip()) or not 1990 <= int(str(year).strip()) <= 2100:
                return _err(f"year must be a 4-digit year, got {year!r}", warning=self.WARNING)
            year = int(str(year).strip())
        else:
            year = None
        num = re.sub(r"\s+", "", str(number or "")).lstrip("N№")
        if num and not re.fullmatch(r"\d+(?:-\d+)?", num):
            return _err(f"number must look like 607 or 62-85, got {number!r}", warning=self.WARNING)
        words = [w.lower() for w in str(query or "").split() if w.strip()]
        if any(len(w) < 2 for w in words):
            return _err("query words must be at least 2 characters", warning=self.WARNING)
        sid, word, binding = self.ACT_KINDS[kind]
        url = f"{self.BASE}/index.php?m=501&service2_id={sid}"
        key = ("acts", kind)
        items = self._cached(key)
        if items is None:
            raw, err = self._list_page(url, f"tbsakrebulo.gov.ge {kind} list")
            if err:
                return err
            items = self._parse_acts(raw, kind)
            if not items:
                return _err("the council list page had no rows (layout changed?)", "layout_changed", self.WARNING)
            self._store(key, items)
        hits = [it for it in items
                if (year is None or it["year"] == year)
                and (not num or (it["number"] or "") == num)
                and all(w in it["full_title"].lower() for w in words)]
        start = (page - 1) * limit
        part = hits[start:start + limit]
        return {"source": self.BODY, "kind": kind, "act_word": word, "source_url": url,
                "filters": {k: v for k, v in (("year", year), ("number", num or None),
                                               ("query", " ".join(words) or None)) if v},
                "page": page, "page_size": limit, **_page_meta(len(hits), page, limit, len(part)),
                "listed_on_site": len(items), "items": part,
                "note": ("the whole list is one page on the site (fetched once, cached 1 h) and filtered "
                         "here; PDFs are scans without a text layer; the detail link re-serves the list"),
                "authority_level": AUTHORITY_ADMIN_BODY, "binding": binding, "warning": self.WARNING}

    def sessions(self, kind: str = "agenda", page: int = 1, limit: int = 20) -> dict:
        """Council session agendas (titles; the site publishes no agenda text in the list) or minutes
        (PDF per session, scanned), newest first."""
        if kind not in self.SESSION_KINDS:
            return _err(f"kind must be one of {list(self.SESSION_KINDS)}, got {kind!r}", warning=self.WARNING)
        bad = _page_ok(page) or _limit_ok(limit, self.MAX_LIMIT)
        if bad:
            return _err(bad, warning=self.WARNING)
        sid, label = self.SESSION_KINDS[kind]
        url = f"{self.BASE}/index.php?m=327&service1_id={sid}"
        key = ("sessions", kind)
        items = self._cached(key)
        if items is None:
            raw, err = self._list_page(url, f"tbsakrebulo.gov.ge {kind}")
            if err:
                return err
            items = []
            for member, inner in self._rows(raw, 327, "service1", sid):
                text = _clean(inner)
                pdfs = [self._abs(h) for h in re.findall(r'href="([^"]+)"', inner) if h.lower().endswith(".pdf")]
                if not text or (not pdfs and not re.search(r"\d{4}", text)):
                    continue                       # separator rows ("VIII მოწვევის საკრებულო")
                nm = re.search(r"ოქმი\s*N\s*(\d+)", text)
                items.append({"title": text, "date": _ka_date(text), "number": nm.group(1) if nm else None,
                              "pdf_url": pdfs[0] if pdfs else None, "member_id": member,
                              "detail_url": f"{self.BASE}/index.php?m=327&service1_id={sid}&member={member}&service1=",
                              "scanned_pdf": True if pdfs else None})
            if not items:
                return _err("the council sessions page had no rows (layout changed?)", "layout_changed", self.WARNING)
            items.sort(key=lambda x: x["date"] or "", reverse=True)
            self._store(key, items)
        start = (page - 1) * limit
        part = items[start:start + limit]
        return {"source": self.BODY, "kind": kind, "label": label, "source_url": url,
                "page": page, "page_size": limit, **_page_meta(len(items), page, limit, len(part)),
                "items": part,
                "note": ("agendas: the list holds titles only (no agenda text, no PDF); minutes: scanned PDFs"
                         if kind == "agenda" else "minutes PDFs are scans without a text layer"),
                "authority_level": AUTHORITY_ADMIN_BODY, "warning": self.WARNING}


# ══════════════════════════════════════════════════════════════
#  3. Tbilisi municipal property auctions (robots-restricted: single lookups)
# ══════════════════════════════════════════════════════════════

class TbilisiPropertyAuctionAPI(_TbilisiBase):
    """auction.tbilisi.gov.ge — Tbilisi Municipal Property Management Agency (ქონების მართვის სააგენტო).

    ROBOTS POLICY (robots.txt: ``User-agent: * / Disallow: /``): the project owner approved this host
    (2026-12-03) for ON-DEMAND SINGLE LOOKUPS only, as for procurement_api.EProcurementAPI and
    Sakpatenti: one call = one page = one request (plus the page-1 GET whose ViewState a page-turn
    postback needs), >= 1.5 s pacing shared by every instance (class level), 1 h cache, no UA tricks,
    no bulk / "all pages" / export helpers. A CAPTCHA, a login form or a block is returned as a
    structured error and never worked around.
    """

    BASE = "https://auction.tbilisi.gov.ge"
    BODY = "ქალაქ თბილისის მუნიციპალიტეტის სსიპ ქონების მართვის სააგენტო"
    KIND = "administrative_body"
    BINDING = "auction notice / result published by the Agency (the protocol and contract are the record)"
    WARNING = AUCTION_WARNING
    SOLD_MAX_PAGE = 11
    LOTS_PAGE_SIZE = 6
    MAX_TEXT = 6000
    _cache: dict = {}

    # ── transport helpers ────────────────────────────────────────
    def _blocked(self, raw: str) -> Optional[dict]:
        low = (raw or "")[:30000].lower()
        if "g-recaptcha" in low or "recaptcha/api" in low or "h-captcha" in low or (
                "captcha" in low and len(raw) < 5000):
            return _err("auction.tbilisi.gov.ge asked for a CAPTCHA — not worked around; open the page in a "
                        "browser", "captcha_required", self.WARNING)
        if 'type="password"' in low:
            return _err("auction.tbilisi.gov.ge answered a login form — anonymous pages only",
                        "login_required", self.WARNING)
        return None

    def _get(self, url: str, what: str):
        raw, err = self._text(url, what=what)
        if err:
            return None, err
        return raw, self._blocked(raw)

    def _postback(self, url: str, page1: str, fields: dict, what: str):
        """WebForms postback built from page 1's hidden inputs → (html, error)."""
        form = {}
        for tag in re.findall(r"<input\b[^>]*>", page1 or ""):
            if re.search(r'type="hidden"', tag):
                n = re.search(r'name="([^"]+)"', tag)
                v = re.search(r'value="([^"]*)"', tag)
                if n:
                    form[_html_lib.unescape(n.group(1))] = _html_lib.unescape(v.group(1)) if v else ""
        if "__VIEWSTATE" not in form:
            return None, _err(f"{what}: page 1 has no ViewState (layout changed?)", "layout_changed", self.WARNING)
        form.update(fields)
        raw, err = self._text(url, data=urllib.parse.urlencode(form).encode("utf-8"),
                              headers={"Content-Type": "application/x-www-form-urlencoded",
                                       "Origin": self.BASE, "Referer": url}, what=what)
        if err:
            return None, err
        if len(raw) < 400 and "Error" in raw:
            return None, _err(f"{what}: the site refused the page postback", "site_error", self.WARNING)
        return raw, self._blocked(raw)

    def _ok(self, out: dict) -> dict:
        out.update({"authority_level": AUTHORITY_ADMIN_BODY, "kind": self.KIND, "binding": self.BINDING,
                    "warning": self.WARNING})
        return out

    # ── finished auctions ────────────────────────────────────────
    def sold_auctions(self, page: int = 1) -> dict:
        """Finished auctions, newest first (10 per page; pages 1–11 — deeper pages would need chained
        postbacks and are not wrapped): end time, auction number, seller, auction_id for auction_lots()."""
        bad = _page_ok(page, self.SOLD_MAX_PAGE)
        if bad:
            return _err(bad + " (the site's pager only reaches page 11 from page 1)", warning=self.WARNING)
        key = ("sold", page)
        hit = self._cached(key)
        if hit:
            return hit
        url = f"{self.BASE}/Pages/Sold/SoldAuction.aspx"
        raw, err = self._get(url, "finished auctions")
        if err:
            return err
        if page > 1:
            if f"Page${page}" not in _html_lib.unescape(raw):
                return _err(f"page {page} is past the last page", warning=self.WARNING)
            raw, err = self._postback(url, raw, {"__EVENTTARGET": "ctl00$content$grid",
                                                 "__EVENTARGUMENT": f"Page${page}"}, "finished auctions")
            if err:
                return err
        items = self.parse_sold_auctions(raw)
        if not items:
            return _err("finished-auctions page had no rows (layout changed?)", "layout_changed", self.WARNING)
        pager = _html_lib.unescape(raw)
        out = self._ok({"source": self.BODY, "source_url": url, "page": page, "page_size": 10,
                        "has_more": f"Page${page + 1}" in pager, "items": items,
                        "note": "the site shows no total; pages beyond 11 are not reachable with one postback"})
        return self._store(key, out)

    def parse_sold_auctions(self, raw: str) -> list:
        items = []
        for m in re.finditer(r'href="SoldLot\.aspx\?auctionId=(\d+)"[^>]*>(.*?)</a>', raw or "", re.S):
            before = raw[max(0, m.start() - 1500):m.start()]
            after = raw[m.end():m.end() + 800]
            dm = list(re.finditer(r"(\d{2}\.\d{2}\.\d{4})\s+(\d{1,2}:\d{2})(?::\d{2})?", before))
            end = None
            if dm:
                d = _dmy_to_iso(dm[-1].group(1))
                end = f"{d}T{dm[-1].group(2).zfill(5)}" if d else None
            label = _clean(m.group(2))
            no = re.sub(r"^აუქციონი\s*N\s*", "", label).strip()
            seller = re.search(r"<div id='content'>(.*?)</div>", after, re.S)
            items.append({"auction_id": int(m.group(1)), "auction_no": no or None, "end": end,
                          "seller": _clean(seller.group(1)) if seller else None,
                          "lots_url": f"{self.BASE}/Pages/Auctions/Lots.aspx?search=true&auctionId={m.group(1)}"})
        return items

    # ── lots of one auction ──────────────────────────────────────
    def auction_lots(self, auction_id, page: int = 1) -> dict:
        """Lots of one auction (6 per page): lot / auction number, title, status, deadlines, transfer
        form, cadastral code, area, function zone, start price, step, bids count, current price."""
        aid, bad = _id_ok(auction_id, "auction_id")
        bad = bad or _page_ok(page, 50)
        if bad:
            return _err(bad, warning=self.WARNING)
        key = ("lots", aid, page)
        hit = self._cached(key)
        if hit:
            return hit
        url = f"{self.BASE}/Pages/Auctions/Lots.aspx?search=true&auctionId={aid}"
        raw, err = self._get(url, "auction lots")
        if err:
            return err
        if "ჩანაწერი არ არსებობს" in raw and "fldID" not in raw:
            return _err(f"auction {aid} not found", "not_found", self.WARNING)
        total = self._total(raw)
        first = self.parse_lots(raw)
        if not first:
            return _err("auction lots page had no lot cards (layout changed?)", "layout_changed", self.WARNING)
        size = max(self.LOTS_PAGE_SIZE, len(first))
        pages = math.ceil(total / size) if isinstance(total, int) else None
        if page > 1:
            if pages is not None and page > pages:
                return _err(f"page {page} is past the last page ({pages})", warning=self.WARNING,
                            total=total, total_pages=pages)
            raw, err = self._postback(url, raw, {"__EVENTTARGET": "", "__EVENTARGUMENT": "",
                                                 "ctl00$content$grdPager1$fldPagerRefresh": str(page - 1),
                                                 "ctl00$content$grdPager1$cmdPagerRefresh": ""}, "auction lots")
            if err:
                return err
            items = self.parse_lots(raw)
            active = re.search(r'color:Red;font-weight:bold;">(\d+)', raw)
            if active and int(active.group(1)) != page:
                return _err(f"the site served page {active.group(1)} instead of {page}", "site_error", self.WARNING)
        else:
            items = first
        out = self._ok({"source": self.BODY, "source_url": url, "auction_id": aid, "page": page,
                        "page_size": size, "total": total, "total_pages": pages,
                        "has_more": bool(pages and page < pages), "items": items})
        return self._store(key, out)

    @staticmethod
    def _total(raw: str) -> Optional[int]:
        m = re.search(r"სულ მოიძებნა:\s*(?:<[^>]+>\s*)*(\d+)", raw or "")
        return int(m.group(1)) if m else None

    _LOT_LABELS = {
        "განაცხადის მიღების ბოლო ვადა": "application_deadline",
        "აუქციონის დასრულების თარიღი": "auction_end",
        "გამოქვეყნების თარიღი": "published",
        "გადაცემის ფორმა": "transfer_form",
        "საკადასტრო კოდი": "cadastral_code",
        "ფუნქცია": "function_zone",
        "კატეგორია": "category",
        "რაოდენობა": "quantity",
        "მესაკუთრე": "owner",
        "აუქციონის ფორმა": "auction_form",
        "სტატუსი": "status",
        "ქონების ტიპი": "property_type",
        "ქონება": "property_kind",
    }
    _PRICE_LABELS = (("საწყისი", "start_price"), ("ბიჯი (ლარი)", "step"), ("ბე (ლარი)", "deposit"),
                     ("მიმდინარე ფასი", "current_price"))

    def _labelled(self, lines: list) -> dict:
        out = {}
        for i, line in enumerate(lines):
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            label = line.rstrip(":").strip()
            if label.startswith("ფართობი"):
                out["area_label"] = label
                out["area"] = _amount(nxt)
                continue
            for lab, key in self._PRICE_LABELS:
                if label.startswith(lab) and key not in out:
                    out[key] = _amount(nxt)
                    if key == "start_price":
                        out["start_price_label"] = label
                    break
            if label in self._LOT_LABELS and self._LOT_LABELS[label] not in out:
                key = self._LOT_LABELS[label]
                is_label = (nxt.endswith(":") or nxt.rstrip(":") in self._LOT_LABELS
                            or nxt in ("დადებულია", "ბიჯი", "რუკა")
                            or any(nxt.startswith(lab) for lab, _ in self._PRICE_LABELS))
                val = nxt if nxt and not is_label else None
                if val in ("––––––––––––––––––––––––––––––", "--"):
                    val = None
                if key in ("application_deadline", "auction_end", "published") and val:
                    d = _dmy_to_iso(val)
                    tm = re.search(r"\d{1,2}:\d{2}", val)
                    val = f"{d}T{tm.group(0).zfill(5)}" if d and tm else d
                out[key] = val
            if label == "დადებულია" and nxt.isdigit():
                out["bids"] = int(nxt)
        return out

    def parse_lots(self, raw: str) -> list:
        parts = re.split(r'<input type="hidden" name="[^"]*\$fldID" id="[^"]*" value="(\d+)" />', raw or "")
        items = []
        for i in range(1, len(parts), 2):
            lot_id = int(parts[i])
            body = parts[i + 1]
            lines = _lines(body)
            head = re.search(r'href="Lot\.aspx\?id=%d[^"]*"[^>]*>(.*?)</a>' % lot_id, body, re.S)
            htxt = _clean(head.group(1)) if head else ""
            hm = re.search(r"ლოტი\s*N\s*(\S+)\s*აუქციონი\s*N\s*(\S+)\s*(.*)", htxt)
            title = hm.group(3).strip() if hm and hm.group(3).strip() else None
            if title is None:
                try:
                    k = lines.index("აუქციონი")
                    cand = lines[k + 2] if k + 2 < len(lines) else None
                    title = cand if cand and cand not in ("რუკა",) else None
                except ValueError:
                    pass
            status = None
            for s in ("გაყიდულია", "არ შედგა", "შეწყვეტილია", "მიმდინარე", "დამახსოვრება"):
                if s in lines[:15]:
                    status = None if s == "დამახსოვრება" else s
                    if status:
                        break
            st = re.search(r'class="under-status-comment".*?<div[^>]*>\s*([^<]+?)\s*</div>', body, re.S)
            if st:
                status = _clean(st.group(1))
            item = {"lot_id": lot_id, "lot_no": hm.group(1) if hm else None,
                    "auction_no": hm.group(2) if hm else None, "title": title, "status": status,
                    "url": f"{self.BASE}/Pages/Auctions/Lot.aspx?id={lot_id}&page=0"}
            fields = self._labelled(lines)
            for k in ("application_deadline", "auction_end", "transfer_form", "cadastral_code", "area",
                      "area_label", "function_zone", "category", "quantity", "start_price",
                      "start_price_label", "step", "bids", "current_price"):
                if k in fields:
                    item[k] = fields[k]
            mp = re.search(r'href="(https?://maps\.tbilisi\.gov\.ge/[^"]+)"', body)
            if mp:
                item["map_url"] = _html_lib.unescape(mp.group(1))
            items.append(item)
        return items

    # ── one lot ──────────────────────────────────────────────────
    def lot(self, lot_id) -> dict:
        """One lot: prices (start, step, deposit), dates (published, application deadline, end),
        owner body, auction form, transfer form, status, property type, cadastral code, area, function
        zone, purchase conditions, description, notes, bid history (time + amount; bidder aliases dropped)."""
        lid, bad = _id_ok(lot_id, "lot_id")
        if bad:
            return _err(bad, warning=self.WARNING)
        key = ("lot", lid)
        hit = self._cached(key)
        if hit:
            return hit
        url = f"{self.BASE}/Pages/Auctions/Lot.aspx?id={lid}&page=0"
        raw, err = self._get(url, "lot")
        if err:
            return err
        if 'id="tabs1"' not in raw:
            if len(raw) < 1000 and "Error" in raw:
                return _err(f"lot {lid} not found (the site answered its error page)", "not_found", self.WARNING)
            return _err("lot page without the lot form (layout changed?)", "layout_changed", self.WARNING)
        out = self.parse_lot(raw, lid)
        out["url"] = url
        return self._store(key, self._ok(out))

    def parse_lot(self, raw: str, lot_id: int) -> dict:
        lines = _lines(raw[raw.find('id="tabs1"'):])
        if lines and lines[0].startswith('id="tabs1"'):
            lines = lines[1:]
        head = " ".join(lines[:4])
        hm = re.search(r"ლოტი\s*N(\S+)\s*აუქციონი\s*N(\S+)", head)
        title = None
        for ln in lines[4:8]:
            if ln not in ("რუკა", "ლოტი") and not re.fullmatch(r"N\S+|აუქციონი", ln):
                title = ln
                break
        fields = self._labelled(lines)

        def block(start_label: str, stops: tuple) -> Optional[str]:
            try:
                k = next(i for i, ln in enumerate(lines) if ln.rstrip(":").strip() == start_label)
            except StopIteration:
                return None
            out = []
            for ln in lines[k + 1:]:
                if ln.rstrip(":").strip() in stops or any(ln.startswith(s) for s in stops):
                    break
                out.append(ln)
            text = _scrub_contacts("\n".join(out)).strip()
            if len(text) > self.MAX_TEXT:
                text = text[:self.MAX_TEXT].rstrip() + " …"
            return text or None

        stops = ("მესაკუთრე", "აღწერილობა", "შენიშვნები", "ვაჭრობის შედეგები", "დაწვრილებითი ცნობებისათვის",
                 "აუქციონის ფორმა", "გადაცემის ფორმა", "სტატუსი", "ქონების ტიპი", "მომხმარებელი")
        conditions = block("შესყიდვის პირობები", stops)
        description = block("აღწერილობა", ("შენიშვნები", "ვაჭრობის შედეგები", "დაწვრილებითი ცნობებისათვის"))
        notes = block("შენიშვნები", ("ვაჭრობის შედეგები", "დაწვრილებითი ცნობებისათვის"))
        bids = []
        try:
            k = lines.index("ვაჭრობის შედეგები")
            seg = lines[k + 1:]
            stop = next((i for i, ln in enumerate(seg) if ln.startswith("დაწვრილებითი")), len(seg))
            seg = seg[:stop]
            i = 0
            while i < len(seg):
                if seg[i] == "ბიჯის დრო":
                    vals = [v for v in seg[i + 1:i + 12] if v not in ("-",)]
                    when = vals[0] if vals else ""
                    amount = None
                    if "თანხა" in vals:
                        j = vals.index("თანხა")
                        amount = _amount(vals[j + 1]) if j + 1 < len(vals) else None
                    m = re.match(r"(\d{2})-(\d{2})-(\d{2})\s+(\d{1,2}:\d{2}:\d{2})", when)
                    bids.append({"time": (f"20{m.group(3)}-{m.group(2)}-{m.group(1)}T{m.group(4)}" if m else when),
                                 "amount": amount})
                i += 1
        except ValueError:
            pass
        owner = fields.get("owner")
        if owner and (_CONTACT.search(owner) or owner.endswith(":")):
            owner = None
        out = {"lot_id": lot_id, "lot_no": hm.group(1) if hm else None,
               "auction_no": hm.group(2) if hm else None, "title": title}
        for k in ("start_price", "start_price_label", "step", "deposit", "published", "application_deadline",
                  "auction_end", "cadastral_code", "area", "area_label", "function_zone", "category",
                  "quantity", "auction_form", "transfer_form", "status", "property_type", "property_kind"):
            if k in fields:
                out[k] = fields[k]
        out.update({"owner": owner, "conditions": conditions, "description": description, "notes": notes,
                    "bids_count": len(bids), "bids": bids[:50],
                    "current_price": bids[0]["amount"] if bids else None,
                    "personal_data_note": "bidder aliases are not returned; contact lines are omitted"})
        return out

    # ── orders / legal acts (one static page each) ───────────────
    def _acts_page(self, path: str, kind: str, page: int, limit: int, query: str) -> dict:
        bad = _page_ok(page) or _limit_ok(limit, 100)
        if bad:
            return _err(bad, warning=self.WARNING)
        words = [w.lower() for w in str(query or "").split() if w.strip()]
        url = f"{self.BASE}/Pages/{path}"
        key = ("acts", path)
        items = self._cached(key)
        if items is None:
            raw, err = self._get(url, kind)
            if err:
                return err
            items = self.parse_acts_page(raw)
            if not items:
                return _err(f"{kind} page had no entries (layout changed?)", "layout_changed", self.WARNING)
            self._store(key, items)
        hits = [it for it in items if all(w in it["title"].lower() for w in words)]
        start = (page - 1) * limit
        part = hits[start:start + limit]
        return self._ok({"source": self.BODY, "source_url": url, "kind": kind,
                         "query": " ".join(words) or None, "page": page, "page_size": limit,
                         **_page_meta(len(hits), page, limit, len(part)), "items": part,
                         "note": "one static page on the site (cached 1 h), paged and filtered here"})

    def parse_acts_page(self, raw: str) -> list:
        h = re.sub(r"<!--.*?-->", "", raw or "", flags=re.S)
        h = h[h.find("content_with_border"):] if "content_with_border" in h else h
        out, index, section = [], {}, None
        for m in re.finditer(r'<div class="headline"[^>]*>\s*<span[^>]*>(.*?)</span>'
                             r'|class="TextLine"[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', h, re.S):
            if m.group(1) is not None:
                section = _clean(m.group(1))
                continue
            href = _html_lib.unescape(m.group(2)).strip()
            title = _clean(m.group(3))
            if not title:
                continue
            url = href if href.startswith("http") else urllib.parse.urljoin(self.BASE + "/Pages/", href)
            url = urllib.parse.quote(url, safe=":/?&=%#.-_~()")
            k = (section, title)
            if k not in index:
                index[k] = {"title": title, "section": section, "pdf_url": None, "matsne_url": None,
                            "other_url": None}
                out.append(index[k])
            it = index[k]
            if "matsne.gov.ge" in url:
                it["matsne_url"] = it["matsne_url"] or url
            elif url.lower().endswith(".pdf"):
                it["pdf_url"] = it["pdf_url"] or url
            else:
                it["other_url"] = it["other_url"] or url
        return out

    def orders(self, page: int = 1, limit: int = 20, query: str = "") -> dict:
        """Orders and resolutions on auctions (Agency head's orders, City Government / Council acts):
        title, section, PDF. One static page on the site, paged / filtered here."""
        return self._acts_page("Orders.aspx", "orders", page, limit, query)

    def resolutions(self, page: int = 1, limit: int = 20, query: str = "") -> dict:
        """Legal acts the Agency lists (laws, Government and Council resolutions on municipal property):
        title, section, PDF and / or matsne link. One static page, paged / filtered here."""
        return self._acts_page("Resolutions.aspx", "legal_acts", page, limit, query)


# ══════════════════════════════════════════════════════════════
#  live self-test
# ══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    failures = 0

    def check(label, cond, detail=""):
        global failures
        print(f"CHECK {'ok  ' if cond else 'FAIL'} {label}" + (f" — {detail}" if detail else ""))
        if not cond:
            failures += 1

    arch = TbilisiArchitectureAPI()
    r = arch.search(limit=2)
    check("architecture unfiltered total > 400000", isinstance(r.get("total"), int) and r["total"] > 400000,
          str(r.get("total") or r.get("error")))
    r = arch.search(document_no="AR11171097")
    it = (r.get("items") or [{}])[0]
    check("architecture document_no exact", r.get("total") == 1 and it.get("number") == "AR11171097",
          str(r.get("error") or it.get("number")))
    check("architecture row drops userId", "userId" not in it and "user_id" not in it)
    r2 = arch.search(decision_no="8179508")
    check("architecture decision_no", r2.get("total") == 1, str(r2.get("total") or r2.get("error")))
    r3 = arch.search(status="approved", building_class="II", issued_from="2026-11-01", limit=3)
    ok3 = r3.get("total", 0) > 0 and all(i["status_id"] == 1 and i["nomenclature"]["building_class"] == "II კლასი"
                                         for i in r3.get("items", []))
    check("architecture status + class + issued filters", ok3, str(r3.get("total") or r3.get("error")))
    r4 = arch.search(applicant_first_name="სახელი", applicant_last_name="გვარიიიი")
    check("architecture name search answers (name_only contract)", "total" in r4 and "identity_warning" in r4,
          str(r4.get("total") if "total" in r4 else r4.get("error")))
    check("architecture case kinds live", arch.case_kinds().get("live") is True)
    d = arch.decision(1171097)
    check("architecture decision PDF parsed", d.get("decision_no") == "8179508" and d.get("number") == "AR11171097",
          str(d.get("error") or d.get("decision_no")))
    check("architecture decision unknown id → not_found",
          arch.decision(999999999).get("error_code") == "not_found")

    council = TbilisiCouncilAPI()
    a = council.acts("ordinance", year=2026, limit=5)
    check("council ordinances 2026", a.get("total", 0) > 100 and a["items"][0]["pdf_url"],
          str(a.get("total") or a.get("error")))
    a2 = council.acts("resolution", number="19-87", year=2026)
    check("council resolution by number", a2.get("total", 0) >= 1, str(a2.get("total") or a2.get("error")))
    dft = council.acts("draft", limit=3)
    check("council drafts", dft.get("total", 0) > 100, str(dft.get("total") or dft.get("error")))
    s = council.sessions("minutes", limit=3)
    check("council minutes newest first", s.get("items") and s["items"][0]["pdf_url"] and s["items"][0]["date"],
          str(s.get("error") or s["items"][0].get("date")))
    s2 = council.sessions("agenda", limit=3)
    check("council agendas dated", s2.get("items") and s2["items"][0]["date"], str(s2.get("error")))

    auc = TbilisiPropertyAuctionAPI()
    sa = auc.sold_auctions()
    check("auction finished auctions page 1", len(sa.get("items", [])) == 10, str(sa.get("error")))
    sa2 = auc.sold_auctions(page=2)
    check("auction finished auctions page 2 (postback)",
          sa2.get("items") and sa2["items"][0]["auction_id"] != sa["items"][0]["auction_id"], str(sa2.get("error")))
    land = next((x for x in sa.get("items", []) if (x.get("auction_no") or "").isdigit()), None)
    if land:
        lots = auc.auction_lots(land["auction_id"])
        check("auction lots", lots.get("total", 0) >= 1 and lots["items"][0]["lot_id"],
              str(lots.get("total") or lots.get("error")))
        if lots.get("items"):
            lt = auc.lot(lots["items"][0]["lot_id"])
            check("auction lot detail", lt.get("lot_no") and lt.get("auction_end"), str(lt.get("error")))
            check("auction lot drops bidder aliases", all(set(b) == {"time", "amount"} for b in lt.get("bids", [])))
    check("auction unknown lot → not_found", auc.lot(99999999).get("error_code") == "not_found")
    o = auc.orders(limit=5)
    check("auction orders", o.get("total", 0) > 50, str(o.get("total") or o.get("error")))
    rs = auc.resolutions(limit=5)
    check("auction legal acts", rs.get("total", 0) > 10 and any(i.get("matsne_url") for i in
                                                               auc.resolutions(limit=100)["items"]),
          str(rs.get("total") or rs.get("error")))
    print(f"\n{failures} failure(s)")
    sys.exit(1 if failures else 0)
