#!/usr/bin/env python3
"""
Matsne.gov.ge API Wrapper — Production Version
================================================
Reverse-engineered from Drupal's internal JavaScript API.

Endpoints discovered (2026-05-17):
  - POST /document/suggest              — autocomplete search
  - GET  /ka/document/search?is-ajax=1  — JSON search results
  - GET  /ka/document/tree/{id}/{part}  — document structure tree
  - GET  /ka/document/backReferences/{id} — back references
  - GET  /ka/document/comment/{id}/read — comments
  - GET  /ka/document/linked/{id}/{anchor} — inline HTML fragment
  - GET  /annotation/api/search         — annotation search
  - POST /favorites                     — favorites management (auth)
  - GET  /favorites?method=getFavoritesList — favorites list (auth)
  - GET  speech.matsne.gov.ge:443/voice — text-to-speech

Usage:
    from matsne_api import MatsneAPI
    api = MatsneAPI()
    results = api.suggest("პერსონალური")
    doc = api.get_document(6840140)
    tree = api.get_tree(6840140)
    recent = api.search(page=0)
"""

import bisect
import difflib
import email.utils
import html as html_lib
import json
import os
import re
import time
import urllib.error
import urllib.request
import urllib.parse
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import ClassVar, Optional

import matsne_reconstruct as _recon

_SUPERSCRIPT = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")
_UNSUPERSCRIPT = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
# Article heading: "მუხლი 361. …", "მუხლი 1507¹. …", English "Article 361 – …"
_ARTICLE_HEAD = r'(?:მუხლი|Article)\s+(\d+)([⁰¹²³⁴⁵⁶⁷⁸⁹]*)\s*(?=[.–—-]|$)'

_SUPDIGITS = "⁰¹²³⁴⁵⁶⁷⁸⁹"
# Superscript markup seen on matsne pages (all of them wrap digits only):
#   <sup>1</sup>   <sup style="..">1</sup>   <sup><span style="position:relative;top:-3pt">1</span>\n</sup>
#   <span style="vertical-align:super">1</span>
_SUP_TAG = re.compile(r'<sup\b[^>]*>((?:(?!</sup\s*>).)*?)</sup\s*>', re.S | re.I)
_SUP_SPAN = re.compile(r'<span\b[^>]*vertical-align\s*:\s*super[^>]*>((?:(?!</span\s*>).)*?)</span\s*>',
                       re.S | re.I)
_SUP_MARK = "\x00"  # private sentinel in front of a converted superscript (see _fragment_to_text)

# Structural heading blocks (<p class="karixml"> …): they END the article before them.
# წიგნი/ნაწილი/კარი/თავი and their titles; article headings are `muxlixml`, body `abzacixml`.
_STRUCT_HEAD = re.compile(
    r'<(?:p|div|h\d)\b[^>]*\bclass=["\']?(?:cigni|cignisatauri|zogadinacili|gansakutrebulinacili|'
    r'nacili|nacilisatauri|kari|karisatauri|tavi|taviixml|tavisatauri|ganyofileba|ganyofilebasatauri|'
    r'qveganyofileba|qveganyofilebasatauri)(?:xml)?(?=["\'\s>])', re.I)
# `<p class=muxlixml>` = an article heading paragraph (quoted or not; used when a page has no part_N anchors)
_ART_BLOCK = re.compile(r'<p\b[^>]*\bclass=["\']?muxlixml(?=["\'\s>])', re.I)
# a plain <p>/<div>/<td> whose text starts with "მუხლი N" (the Labour Code marks some headings with no class
# and no anchor; amending acts carry "მუხლი 1." inline in a body paragraph)
_HEAD_P = re.compile(r'<(?:p|div|td)\b[^>]*>(?:\s|&nbsp;|<(?!/?(?:p|div|td)\b)[^>]*>)*მუხლი\s+\d')
_ARTICLE_HEAD_STRICT = r'მუხლი\s+(\d+)([⁰¹²³⁴⁵⁶⁷⁸⁹]*)\s*[.]'
# heading of a block/anchor that is already known to be an article heading (class muxlixml / part anchor):
# tolerates "[მუხლი 82⁷." (bracketed = inserted by an amendment), "მ უხლი", "მუხლი153⁵", a missing period
# and the "მუხლის" typo seen on matsne
_ARTICLE_HEAD_LOOSE = r'[\[(\s]*მ\s?უხლ(?:ი|ის)\s*(\d+)([⁰¹²³⁴⁵⁶⁷⁸⁹]*)'
# Where the document body ends inside the view page (first marker wins)
_BODY_END = ('<div class="document-changes-bottom', '<!--dialogs-->', '<div class="modal',
             '<div id="footer-wrapper"', '<script')
# English translations have no heading classes; a heading is a line that is ONLY "Chapter One" etc.
_EN_HEAD_LINE = re.compile(
    r'^(?:Book|Part|Chapter|Section|Title|Subsection)\s+(?:[IVXLC]+|\d+|(?:One|Two|Three|Tree|Four|Five|Six|Seven|'
    r'Eight|Nine|Ten|Eleven|Twelve|Thirteen|Fourteen|Fifteen|Sixteen|Seventeen|Eighteen|Nineteen|Twenty|Thirty|'
    r'Forty|Fifty|First|Second|Third|Fourth|Fifth|Sixth|Seventh|Eighth|Ninth|Tenth)(?:[- ](?:One|Two|Three|Four|'
    r'Five|Six|Seven|Eight|Nine))?)\s*$')
# Numbered part line: "2. …", "2¹. …"
_PART_RE = re.compile(r'^(\d+)([⁰¹²³⁴⁵⁶⁷⁸⁹]*)\.\s')
# Amending-act footnote line under an article: "საქართველოს 2011 წლის 1 ივლისის კანონი №4975 - სსმ …"
_NOTE_RE = re.compile(r'^საქართველოს\b[^\n№]{0,140}?\d{4}\s*წლის\s+\d{1,2}\s+[ა-ჰ]+[^\n№]{0,80}№')
# the same, numbered ("3. საქართველოს 2009 …"): only when it also cites a gazette, so a real
# numbered part that merely starts with "საქართველოს <date> კანონი №…" is never swallowed
_NOTE_NUM_RE = re.compile(r'^\d+\.\s*საქართველოს\b[^\n№]{0,140}?\d{4}\s*წლის\s+\d{1,2}\s+[ა-ჰ]+[^\n№]{0,80}№'
                          r'.*(?:ვებგვერდი|სსმ|უწყებანი|საკანონმდებლო მაცნე)')
_LANGS = ("ka", "en")
MAX_ARTICLES_PER_CALL = 30

# ── search / discovery constants (see MatsneAPI.search) ─────────────────────
# The site firewall (WAF) rejects `<` and `'` in query text with the "Access Denied" page.
_WAF_CHARS = "<'"
_FIELD_MAXLEN = 128  # maxlength of the site's text inputs (a longer query returns 0 results)
SEARCH_LIMIT_MAX = 200  # the site silently clamps larger values to 200 (and 0 to 20)
SEARCH_SORTS = ("signingDate_desc", "signingDate_asc", "publishDate_desc", "publishDate_asc",
                "typeName_asc", "typeName_desc", "issuerName_asc", "issuerName_desc")
SEARCH_STATUSES = ("active", "expired", "toBeActivated")  # the site's `status` select
_STATUS_ALIASES = {
    "active": "active", "in_force": "active", "inforce": "active", "მოქმედი": "active",
    "expired": "expired", "repealed": "expired", "ძალადაკარგული": "expired",
    "tobeactivated": "toBeActivated", "to_be_activated": "toBeActivated",
    "pending": "toBeActivated", "not_yet_in_force": "toBeActivated", "ასამოქმედებელი": "toBeActivated",
}
SEARCH_QUERY_TARGETS = ("title", "text", "all")
# Search-result panel colour -> document status.  VERIFIED LIVE 2026-11-20 by running the same
# query with status=active / expired / toBeActivated: active -> only panel-success, expired ->
# only panel-danger, toBeActivated -> only panel-info.  (matsne once showed active documents as
# panel-info too — see search(): when a `status` filter is given it is authoritative and a
# disagreeing class is reported in `warnings` instead of being trusted.)
_PANEL_STATUS = {"success": "active", "danger": "expired", "info": "toBeActivated"}
# The site's 18 subject classifiers (`label` select, Georgian text exactly as the form posts it).
SEARCH_LABELS = (
    "კონსტიტუციური კანონმდებლობა, სახალხო დამცველი, მოქალაქეობა, ლტოლვილები, არჩევნები, რეფერენდუმი, პროფესიული კავშირები, პრესა, პოლიტიკური გაერთიანებები",
    "თავდაცვის, უშიშროების, საზოგადოებრივი წესრიგის შესახებ",
    "სოფლის მეურნეობა",
    "ბიუჯეტი, საბანკო, საფინანსო საკითხები და გადასახადები, ლიცენზიები და ნებართვები, სახელმწიფო შესყიდვები, აუდიტორული საქმიანობა",
    "ეკონომიკა, მრეწველობა, ვაჭრობა, ტრანსპორტი, კავშირგაბმულობა, მშენებლობა, საგზაო, რეგიონალური განვითარება, ტექნიკური რეგლამენტები",
    "საკუთრება, საჯარო რეესტრი და მიწით სარგებლობა",
    "სისხლის სამართალი, სასჯელაღსრულება",
    "განათლება, მეცნიერება, საინფორმაციო ტექნოლოგიები, კულტურა, სპორტი და ტურიზმი",
    "მართვა და სახელმწიფო ხელისუფლების ორგანოები",
    "სამოქალაქო კანონმდებლობა, ნოტარიატი, გაკოტრება, სამეწარმეო, პრივატიზაცია, სააღსრულებო, საარქივო საქმიანობა, საზოგადოებრივი გაერთიანებები",
    "ადმინისტრაციული საკითხები",
    "სასამართლო სისტემა, ადვოკატურა",
    "ჯანმრთელობის დაცვა, დაზღვევა, შრომა, სოციალური საკითხები",
    "ადგილობრივი თვითმმართველობა",
    "კოდექსები",
    "გარემო, ბუნებრივი რესურსები, ენერგეტიკა, ნავთობი, გაზი, წყალმომარაგება",
    "საგარეო და საერთაშორისო ურთიერთობები",
    "ადგილობრივი თვითმმართველობის ბიუჯეტი, ფინანსური, სოციალური საკითხები",
)
_DATE_DMY = re.compile(r'^(\d{1,2})([/.\-])(\d{1,2})\2(\d{4})$')
_DATE_YMD = re.compile(r'^(\d{4})([/.\-])(\d{1,2})\2(\d{1,2})$')
_PUB_TREE_RE = r'tree[\\/]+{doc_id}[\\/]+(\d+)'  # in the view page JS: "tree":"\/ka\/document\/tree\/16426\/296"
SUGGEST_CAP = 50  # the suggest endpoint returns at most this many rows
PUBLISHED_ON_CAP = 2000
# ── optional signed-in (paid subscription) access ───────────────────────────
# The user's OWN matsne account, read from the environment at login time. Never stored in the
# repo, never logged, never echoed in a result or an error message.
MATSNE_USER_ENV = "MATSNE_USERNAME"
MATSNE_PASS_ENV = "MATSNE_PASSWORD"
_SESSION_COOKIE = re.compile(r'^S?SESS[0-9a-zA-Z]{8,}$')  # Drupal session cookie (SSESS… over https)
# Drupal prints the visitor's state as a <body> class on every full page: "not-logged-in" / "logged-in"
_BODY_STATE = re.compile(r'<body\b[^>]*\bclass="[^"]*?(?<![\w-])(not-logged-in|logged-in)(?![\w-])')
_LOGIN_FORM = re.compile(r'<form\b[^>]*\bid="user-login"[^>]*>.*?</form>', re.S)
_CAPTCHA_RE = re.compile(r'captcha|cf-turnstile', re.I)
# the notice block above the document body ("თქვენ უყურებთ დოკუმენტის პირველად სახეს … ფასიანია")
_ALERTS_RE = re.compile(r'<!--\s*document alerts\s*-->(.*?)<div class="document" id="maindoc"', re.S)
_PAYWALL_RE = re.compile(r'ფასიანი|შეიძინ|ყიდვა|is paid|buy the right', re.I)
PAYWALL_NOTE = (
    "matsne served the ORIGINAL (first-published) text of this act, NOT its consolidated version: the "
    "consolidated versions of subordinate normative acts (orders, resolutions) are a paid matsne "
    "service. The amending acts listed for this document are NOT applied to this text - never present "
    "it as the wording in force. For ONE article, matsne_reconstruct_article gives its current wording "
    "cheaply without a subscription (UNOFFICIAL, rebuilt from the free amending acts, with a confidence "
    "level); matsne_law_changes lists the amending acts and their text. ")
# ── saved session (`python matsne_api.py --login`) ─────────────────────────
# The user signs in ONCE in their own terminal; only the session cookie is saved, in a per-user file
# OUTSIDE the repo.  The password is never stored.  The file is a credential while the session lives.
STATE_DIR_ENV = "ORDO_STATE_DIR"
SESSION_FILE_NAME = "matsne_session.json"
_REPO_DIR = os.path.dirname(os.path.abspath(__file__))


def state_dir() -> str:
    """Per-user directory of the saved matsne session: $ORDO_STATE_DIR, else %APPDATA%\\ordo-mcp on
    Windows, else $XDG_CONFIG_HOME/ordo-mcp (default ~/.config/ordo-mcp)."""
    d = os.environ.get(STATE_DIR_ENV, "").strip()
    if d:
        return os.path.abspath(os.path.expanduser(d))
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "ordo-mcp")


def session_file_path() -> str:
    return os.path.join(state_dir(), SESSION_FILE_NAME)


def login_command(action: str = "--login") -> str:
    """The exact terminal command for THIS install (derived from this module's location)."""
    d = _REPO_DIR
    return f'uv --directory {chr(34) + d + chr(34) if " " in d else d} run python matsne_api.py {action}'


# ── remembered credentials ("Remember password" in the sign-in window) ─────
# Stored ONLY in the operating system's credential store - on Windows the Credential Manager
# (generic credential, encrypted by Windows for this user, persisted on this machine).  Never in a
# file, the repo, a log or a result.  Other systems: not supported (the checkbox is disabled).
# ORDO_CREDENTIAL_STORE=off disables reading and writing (the offline tests set it).
CREDENTIAL_TARGET = "ordo-mcp/matsne.gov.ge"
CREDENTIAL_STORE_ENV = "ORDO_CREDENTIAL_STORE"
_CRED_BACKEND_OVERRIDE = None  # tests put a fake store here


class _WinCredentialStore:
    """Windows Credential Manager through advapi32 (ctypes, stdlib)."""
    name = "windows_credential_manager"

    def __init__(self):
        import ctypes
        from ctypes import wintypes as wt
        self.ctypes = ctypes

        class CREDENTIAL(ctypes.Structure):
            _fields_ = [("Flags", wt.DWORD), ("Type", wt.DWORD), ("TargetName", wt.LPWSTR),
                        ("Comment", wt.LPWSTR), ("LastWritten", wt.FILETIME),
                        ("CredentialBlobSize", wt.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                        ("Persist", wt.DWORD), ("AttributeCount", wt.DWORD), ("Attributes", ctypes.c_void_p),
                        ("TargetAlias", wt.LPWSTR), ("UserName", wt.LPWSTR)]
        self.CREDENTIAL = CREDENTIAL
        self.api = ctypes.WinDLL("advapi32", use_last_error=True)
        self.api.CredReadW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.POINTER(ctypes.POINTER(CREDENTIAL))]
        self.api.CredReadW.restype = wt.BOOL
        self.api.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIAL), wt.DWORD]
        self.api.CredWriteW.restype = wt.BOOL
        self.api.CredDeleteW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD]
        self.api.CredDeleteW.restype = wt.BOOL
        self.api.CredFree.argtypes = [ctypes.c_void_p]

    def read(self) -> Optional[tuple]:
        ctypes = self.ctypes
        p = ctypes.POINTER(self.CREDENTIAL)()
        if not self.api.CredReadW(CREDENTIAL_TARGET, 1, 0, ctypes.byref(p)):
            return None
        try:
            c = p.contents
            blob = ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize) if c.CredentialBlobSize else b""
            return (c.UserName or "", blob.decode("utf-16-le", "replace"))
        finally:
            self.api.CredFree(p)

    def write(self, user: str, pw: str) -> bool:
        ctypes = self.ctypes
        data = pw.encode("utf-16-le")
        buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        c = self.CREDENTIAL()
        c.Type, c.Persist = 1, 2  # CRED_TYPE_GENERIC, CRED_PERSIST_LOCAL_MACHINE (this user, this computer)
        c.TargetName, c.UserName = CREDENTIAL_TARGET, user
        c.Comment = "Ordo MCP server: matsne.gov.ge account (remembered in the sign-in window)"
        c.CredentialBlobSize, c.CredentialBlob = len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
        ok = bool(self.api.CredWriteW(ctypes.byref(c), 0))
        ctypes.memset(buf, 0, len(data))
        return ok

    def delete(self) -> bool:
        return bool(self.api.CredDeleteW(CREDENTIAL_TARGET, 1, 0))


def _cred_store():
    """The credential store in use, or None (not Windows / disabled / unavailable)."""
    if os.environ.get(CREDENTIAL_STORE_ENV, "").strip().lower() in ("off", "0", "false", "no"):
        return None
    if _CRED_BACKEND_OVERRIDE is not None:
        return _CRED_BACKEND_OVERRIDE
    if os.name != "nt":
        return None
    try:
        return _WinCredentialStore()
    except Exception:
        return None


def remembered_credentials() -> Optional[tuple]:
    """(username, password) remembered in the OS credential store, or None.  Never log or return them."""
    store = _cred_store()
    try:
        got = store.read() if store else None
    except Exception:
        return None
    return got if got and got[0] and got[1] else None


def remember_credentials(user: str, pw: str) -> bool:
    store = _cred_store()
    try:
        return bool(store and store.write(user, pw))
    except Exception:
        return False


def forget_credentials() -> bool:
    """Delete the remembered credentials; True when there were some."""
    store = _cred_store()
    try:
        return bool(store and store.delete())
    except Exception:
        return False


def _paywall_offer() -> str:
    return (f"OFFER the user matsne's paid mode (only with their OWN paid matsne.gov.ge subscription). If they "
            f"agree, call matsne_login_window: it opens a sign-in form on their screen; they type the username "
            f"and password THERE - never in the chat (never ask for it) - and only the session is saved; the "
            f"server uses it on the next request, no restart. Without a screen (remote server): the terminal "
            f"command {login_command()} , or {MATSNE_USER_ENV} / {MATSNE_PASS_ENV} in the MCP client "
            f"configuration. See matsne_account_status.")


PAYWALL_AUTH = ("The server IS signed in to matsne, so this account has no right to view this act's "
                "consolidated version (subscription expired or not covering it).")
_COMMENT_NOTE = ("matsne user comment — unmoderated personal opinion by a site visitor, often informal "
                 "or transliterated; NOT an official interpretation and not authoritative")


@dataclass
class DocumentMeta:
    """Structured document metadata."""
    id: int
    title: str = ""
    number: str = ""
    organ: str = ""
    date_received: str = ""
    date_published: str = ""
    doc_type: str = ""
    registration_code: str = ""
    status: str = ""  # active / active_until (expiry date in the future) / expired / unknown
    expiry_date: str = ""  # ძალის დაკარგვის თარიღი (DD/MM/YYYY), empty if in force
    url: str = ""
    text: str = ""
    tree: dict = field(default_factory=dict)
    back_references: list = field(default_factory=list)
    comments: list = field(default_factory=list)


class MatsneAPI:
    """Production wrapper around matsne.gov.ge's hidden Drupal API."""

    BASE = "https://matsne.gov.ge"
    VOICE_BASE = "https://speech.matsne.gov.ge:443"
    UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"

    def __init__(self, lang: str = "ka", rate_limit: float = 0.3,
                 username: Optional[str] = None, password: Optional[str] = None):
        """
        Args:
            lang: Language prefix ('ka' for Georgian, 'en' for English)
            rate_limit: Minimum seconds between requests (default 0.3s)
            username / password: optional matsne account (the user's OWN paid subscription).
                Default None = read MATSNE_USERNAME / MATSNE_PASSWORD from the environment at
                login time; with neither, the wrapper is anonymous exactly as before.
        """
        self.lang = lang
        self.rate_limit = rate_limit
        self._cookies = {}
        self._cookie_expires: dict = {}  # cookie name -> expiry (epoch seconds) or None (browser session)
        self._last_request_time = 0
        self._pub_cache: dict = {}  # doc_id -> (time, current publication) read from view pages
        self._username = username
        self._password = password
        self._auth = {"state": "anonymous", "error_code": "", "error": "", "logged_in_at": 0.0,
                      "last_attempt": 0.0, "failures": 0, "logins": 0, "source": ""}
        # the session saved by `--login`: state "" (not tried) | ok | expired | invalid | unverified
        self._saved = {"state": "", "mtime": None, "last_attempt": 0.0, "saved_at": "", "error": ""}
        self._login_trace: list = []   # redirect chain of the last login POST (non-secret)
        self._login_diag: dict = {}    # non-secret facts about the last login attempt

    def __repr__(self) -> str:  # never show the instance dict (it may hold credentials)
        return f"<MatsneAPI lang={self.lang!r} auth={self._auth['state']}>"

    def _wait_rate_limit(self):
        """Enforce rate limiting between requests."""
        elapsed = time.time() - self._last_request_time
        if elapsed < self.rate_limit:
            time.sleep(self.rate_limit - elapsed)
        self._last_request_time = time.time()

    def _headers(self, accept_json: bool = False) -> dict:
        headers = {
            "User-Agent": self.UA,
            "Accept": "application/json" if accept_json else "text/html,application/xhtml+xml",
            "Accept-Language": "ka,en;q=0.9",
        }
        if accept_json:
            headers["X-Requested-With"] = "XMLHttpRequest"
        if self._cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        return headers

    def _store_cookies(self, response_headers) -> list:
        """Apply the Set-Cookie headers of an answer; returns the cookie NAMES it set or deleted.

        A deletion (PHP sends `name=deleted; expires=<1970>; Max-Age=0`, or an empty value) REMOVES
        the cookie - it is never kept as the literal value "deleted"."""
        names = []
        for header in (response_headers.get_all("Set-Cookie") if response_headers else None) or []:
            parts = header.strip().split(";")
            m = re.match(r'\s*([^=\s]+)\s*=\s*(.*)$', parts[0])
            if not m:
                continue
            name, value = m.group(1), m.group(2).strip()
            names.append(name)
            attrs = {}
            for p in parts[1:]:
                k, _, v = p.partition("=")
                attrs[k.strip().lower()] = v.strip()
            expires = None
            if attrs.get("max-age", "").lstrip("-").isdigit():
                expires = time.time() + int(attrs["max-age"])
            elif attrs.get("expires"):
                try:
                    expires = email.utils.parsedate_to_datetime(attrs["expires"].replace("-", " ")).timestamp()
                except (TypeError, ValueError, IndexError, OverflowError):
                    expires = None
            if not value or value == "deleted" or (expires is not None and expires <= time.time()):
                self._cookies.pop(name, None)
                self._cookie_expires.pop(name, None)
            else:
                self._cookies[name] = value
                self._cookie_expires[name] = expires
        return names

    def _request(self, url: str, method: str = "GET",
                 data: Optional[dict] = None,
                 accept_json: bool = False,
                 retries: int = 2) -> str:
        """Make HTTP request with proper headers, cookies, and retry logic."""
        self._wait_rate_limit()

        headers = self._headers(accept_json)
        body = None
        if data:
            body = urllib.parse.urlencode(data).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"

        for attempt in range(retries + 1):
            try:
                req = urllib.request.Request(url, data=body, headers=headers, method=method)
                with urllib.request.urlopen(req, timeout=30) as resp:
                    self._store_cookies(resp.headers)
                    return resp.read().decode("utf-8")
            except Exception as e:
                if attempt < retries:
                    time.sleep(1 * (attempt + 1))  # exponential backoff
                    continue
                return f"ERROR: {e}"

    # ── Signed-in session (optional; the user's own paid matsne account) ────
    #
    # What the subscription is for (matsne help page /ka/node/206, checked 2026-12-01): laws and
    # codes are consolidated for everybody, but for SUBORDINATE normative acts (ministerial orders,
    # government resolutions …) a signed-out visitor gets the ORIGINAL text for every
    # ?publication=N, with a notice that the consolidated version is paid.  A signed-in account
    # that bought access sees the consolidated versions.
    #
    # Login is the site's ordinary Drupal form (POST /ka/user: name, pass, form_build_id,
    # form_id=user_login, op).  It is attempted lazily (first paywalled / denied page), never in a
    # loop: wrong credentials, a CAPTCHA or a blocked account stop all further attempts for the
    # life of the process, so an account cannot be locked by retries.

    LOGIN_FATAL = ("bad_credentials", "captcha_required", "account_blocked", "login_unconfirmed",
                   "layout_changed", "misconfigured")
    LOGIN_MAX_FAILURES = 2        # consecutive non-fatal failures (network / firewall) before giving up
    LOGIN_RETRY_COOLDOWN = 300.0  # seconds between attempts after a non-fatal failure
    RELOGIN_MIN_INTERVAL = 300.0  # never sign in again sooner than this after a successful login
    _LOGIN_HINTS = {
        "bad_credentials": "matsne rejected the username / password - fix MATSNE_USERNAME / MATSNE_PASSWORD "
                           "in the MCP client configuration and restart the server, or sign in with the "
                           "matsne_login_window form (no further automatic attempts are made, so the account "
                           "cannot be locked by retries)",
        "captcha_required": "matsne asks for a CAPTCHA on login - it is not worked around; the user must "
                            "sign in in a browser, then restart the server",
        "account_blocked": "matsne reports the account as blocked / temporarily locked - the user must "
                           "resolve it on matsne.gov.ge",
        "login_unconfirmed": "the login form was submitted but the answer does not look like a signed-in "
                             "page - not retried. A likely cause: the same matsne account is signed in "
                             "somewhere else (a browser) and matsne refused a second session - sign out "
                             "there and restart the server, or sign in with the matsne_login_window form. "
                             "`python matsne_api.py --login` in a terminal "
                             "prints the full (non-secret) diagnostics of a login attempt",
        "session_limit": "matsne refused the login because of its limit on simultaneous sessions - sign "
                         "out of the account in the browser / other device; retried later",
        "layout_changed": "matsne's login page no longer has the expected form - the wrapper needs an update",
        "misconfigured": f"set BOTH {MATSNE_USER_ENV} and {MATSNE_PASS_ENV} (only one of them is set)",
        "network_error": "matsne could not be reached for the login - retried later",
        "redirect_refused": "matsne answered the login with a redirect to another host / to http - not "
                            "followed (the session is never carried off matsne.gov.ge)",
        "blocked_by_firewall": "matsne's firewall answered the login with its Access Denied page - "
                               "retried later, never worked around",
    }

    def _credential_source(self) -> str:
        """Where the login credentials come from: "arguments" | "environment" |
        "windows_credential_manager" (remembered in the sign-in window) | "" (none)."""
        if self._username is not None or self._password is not None:
            return "arguments"
        if os.environ.get(MATSNE_USER_ENV, "").strip() or os.environ.get(MATSNE_PASS_ENV, ""):
            return "environment"
        return getattr(_cred_store(), "name", "credential_store") if remembered_credentials() else ""

    def _credentials(self) -> tuple:
        """Read at login time, never kept on the instance: constructor arguments, else the
        MATSNE_USERNAME / MATSNE_PASSWORD environment variables, else the credentials remembered
        in the OS credential store by the sign-in window."""
        source = self._credential_source()
        if source == "arguments":
            user, pw = self._username, self._password
            user = user if user is not None else os.environ.get(MATSNE_USER_ENV, "")
            pw = pw if pw is not None else os.environ.get(MATSNE_PASS_ENV, "")
        elif source == "environment":
            user, pw = os.environ.get(MATSNE_USER_ENV, ""), os.environ.get(MATSNE_PASS_ENV, "")
        else:
            user, pw = remembered_credentials() or ("", "")
        return (user or "").strip(), pw or ""

    def auth_configured(self) -> bool:
        user, pw = self._credentials()
        return bool(user and pw)

    @property
    def authenticated(self) -> bool:
        """True while this instance holds a signed-in matsne session."""
        return self._auth["state"] == "ok"

    def _has_session(self) -> bool:
        return any(_SESSION_COOKIE.match(k) for k in self._cookies)

    @staticmethod
    def _page_session(html: str) -> str:
        """Who a full matsne page was rendered for: "in" (signed-in visitor), "out" (signed-out
        visitor) or "" (not a full page / no <body> state class: unknown)."""
        m = _BODY_STATE.search(html[:60000]) if isinstance(html, str) else None
        return "" if not m else "out" if m.group(1) == "not-logged-in" else "in"

    @staticmethod
    def _scrub(text: str, *secrets: str) -> str:
        for s in secrets:
            if s:
                text = text.replace(s, "***").replace(urllib.parse.quote(s), "***") \
                           .replace(urllib.parse.quote_plus(s), "***").replace(html_lib.escape(s), "***")
        return text

    def _login_fail(self, code: str, detail: str = "") -> bool:
        a = self._auth
        a["failures"] += 1
        a.update(state="failed", error_code=code,
                 error=self._LOGIN_HINTS.get(code, code) + (f" ({detail})" if detail else ""))
        return False

    LOGIN_MAX_REDIRECTS = 5

    @staticmethod
    def _mask_path(url: str) -> str:
        """Path of a URL for the diagnostics: digit runs (user id …) -> N, query values dropped."""
        parts = urllib.parse.urlsplit(url)
        path = re.sub(r'\d+', 'N', parts.path or "/")
        keys = [k for k, _ in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)]
        return path + ("?" + "&".join(f"{k}=…" for k in keys) if keys else "")

    @staticmethod
    def _login_opener():
        """urllib opener that does NOT follow redirects (a 3xx answer raises HTTPError, which
        `_login_post` handles hop by hop).  A method so the offline tests can replace the network."""
        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None
        return urllib.request.build_opener(_NoRedirect)

    def _login_post(self, url: str, fields: dict) -> str:
        """POST the login form ONCE (no retry) and return the final page.

        Redirects are followed BY HAND, one hop at a time (at most LOGIN_MAX_REDIRECTS, GET only -
        the form is never posted twice): the cookies of every answer, the 302 included, go into the
        jar before the next request is built from it, so the new session cookie is sent on the
        redirected request.  Only https redirects to matsne's own host are followed.  Each hop is
        recorded in `self._login_trace` (method, status, masked path, NAMES of the cookies it set) -
        never a cookie value or the form data.  An HTTP error status is not an exception here: its
        body is returned (and its status recorded) so the caller can tell what matsne answered.
        Returns the body, or "ERROR: …" (a network failure; the text never contains the form data).
        """
        host = urllib.parse.urlsplit(self.BASE).hostname
        trace = self._login_trace = []
        opener = self._login_opener()
        method, data, referer = "POST", urllib.parse.urlencode(fields).encode("utf-8"), url
        for _ in range(self.LOGIN_MAX_REDIRECTS + 1):
            self._wait_rate_limit()
            headers = self._headers()
            headers["Referer"] = referer
            if data is not None:
                headers["Content-Type"] = "application/x-www-form-urlencoded"
            step = {"method": method, "path": self._mask_path(url)}
            trace.append(step)
            try:
                req = urllib.request.Request(url, data=data, headers=headers, method=method)
                with opener.open(req, timeout=30) as resp:
                    status, resp_headers, body = resp.status, resp.headers, resp.read()
            except urllib.error.HTTPError as e:   # 3xx (not followed by the opener) and 4xx / 5xx
                status, resp_headers = e.code, e.headers
                try:
                    body = e.read() or b""
                except Exception:
                    body = b""
            except Exception as e:
                step["error"] = type(e).__name__
                return f"ERROR: {type(e).__name__}: {e}"
            finally:
                data = None  # whatever happened, the form is never sent again
            step["status"] = status
            step["cookies_set"] = self._store_cookies(resp_headers)
            if status in (301, 302, 303, 307, 308):
                nxt = urllib.parse.urljoin(url, (resp_headers.get("Location") or "").strip())
                target = urllib.parse.urlsplit(nxt)
                step["location"] = self._mask_path(nxt) if target.hostname == host else "(another host)"
                if target.scheme != "https" or target.hostname != host:
                    step["refused"] = True
                    return "ERROR: RedirectRefused: the login answer redirects off https://matsne.gov.ge"
                referer, url, method = url, nxt, "GET"
                continue
            return body.decode("utf-8", "replace") if isinstance(body, bytes) else str(body)
        return f"ERROR: TooManyRedirects: more than {self.LOGIN_MAX_REDIRECTS} redirects after the login"

    @staticmethod
    def _login_message(html: str) -> str:
        """Text of the site's error message box on the login page ("" when none)."""
        for classes in (r'alert-danger|messages\s+error|alert-error',
                        r'alert-warning|alert-info|alert-success|messages\s+(?:warning|status)'):
            m = re.search(r'<div\b[^>]*class="[^"]*(?:' + classes + r')[^"]*"[^>]*>(.*?)</div>', html or "", re.S)
            if m:
                return MatsneAPI._norm_ws(MatsneAPI._fragment_to_text(m.group(1)))[:300]
        return ""

    def _login_diagnose(self, html: str, before: dict, *secrets: str) -> dict:
        """Non-secret facts about the login attempt that just ended on `html` (stored in
        `self._login_diag`, printed by `--login` on failure).  `before` = the cookie jar before the
        POST.  Cookie NAMES only, never values; paths masked; texts scrubbed of the secrets."""
        html = html if isinstance(html, str) else ""
        trace = [dict(s) for s in self._login_trace]
        for s in trace:
            for k in ("path", "location"):
                if k in s:
                    s[k] = self._scrub(s[k], *secrets)
        set_names = {n for s in trace for n in s.get("cookies_set", [])}
        changed = {k for k, v in self._cookies.items() if before.get(k) != v}  # also covers test fakes
        title = re.search(r'<title[^>]*>(.*?)</title>', html, re.S)
        title = self._norm_ws(html_lib.unescape(title.group(1)))[:80] if title else ""
        final = trace[-1]["path"] if trace else ""
        if re.search(r'/users?/N(?:[/?]|$)', final):
            title = "(withheld: the title of a user profile page names the account)" if title else ""
        state = self._page_session(html)
        self._login_diag = {
            "cookies_before_post": sorted(before),
            "redirect_chain": trace,
            "session_cookie_received": any(_SESSION_COOKIE.match(n) for n in set_names | changed),
            "session_cookie_held": self._has_session(),
            "final_status": trace[-1].get("status") if trace else None,
            "final_page_title": self._scrub(title, *secrets),
            "final_page_state": {"in": "signed-in", "out": "signed-out"}.get(state, "unknown (no <body> state class)"),
            "login_form_present": bool(_LOGIN_FORM.search(html)),
            "site_message": self._scrub(self._login_message(html), *secrets),
            "access_denied_page": "Access Denied" in html[:3000],
            "captcha_marker": bool(_CAPTCHA_RE.search(html)),
        }
        return self._login_diag

    def _login_facts(self, html: str = "") -> str:
        """One-line, non-secret summary of `self._login_diag` (for the error text)."""
        d = self._login_diag
        chain = " -> ".join(f"{s['method']} {s['path']} {s.get('status', s.get('error', '?'))}"
                            + (f" [cookies: {', '.join(s['cookies_set'])}]" if s.get("cookies_set") else "")
                            for s in d.get("redirect_chain", [])) or "(not recorded)"
        state = d.get("final_page_state", "unknown")
        return (f"page title: {d.get('final_page_title', '')!r}; page rendered for a "
                f"{state.split(' ')[0]} visitor; "
                f"session cookie received: {'yes' if d.get('session_cookie_received') else 'no'}; "
                f"login form on the page: {'yes' if d.get('login_form_present') else 'no'}; "
                f"redirect chain: {chain}")

    def login_diagnostics(self) -> dict:
        """The non-secret facts of the last login attempt ({} before any attempt)."""
        return json.loads(json.dumps(self._login_diag))

    def _login(self) -> bool:
        """Sign in with the configured account.  True = this instance now holds a session.

        At most ONE form submission per call; never called in a loop (see LOGIN_FATAL,
        LOGIN_MAX_FAILURES, LOGIN_RETRY_COOLDOWN).
        """
        a = self._auth
        user, pw = self._credentials()
        if not user and not pw:
            return False
        if not (user and pw):
            a.update(state="failed", error_code="misconfigured", error=self._LOGIN_HINTS["misconfigured"])
            return False
        now = time.time()
        if a["state"] == "failed":
            if a["error_code"] in self.LOGIN_FATAL or a["failures"] >= self.LOGIN_MAX_FAILURES:
                return False
            if now - a["last_attempt"] < self.LOGIN_RETRY_COOLDOWN:
                return False
        if a["logged_in_at"] and now - a["logged_in_at"] < self.RELOGIN_MIN_INTERVAL:
            return False
        a["last_attempt"] = now

        page = self._request(f"{self.BASE}/ka/user")
        if not isinstance(page, str) or page.startswith("ERROR"):
            return self._login_fail("network_error")
        if "Access Denied" in page[:3000]:
            return self._login_fail("blocked_by_firewall")
        form = _LOGIN_FORM.search(page)
        if not form:
            if self._has_session() and self._page_session(page) == "in":
                return self._login_ok(self._credential_source() or "environment")  # the session we hold is still valid
            return self._login_fail("layout_changed")
        form_html = form.group(0)
        if _CAPTCHA_RE.search(form_html):
            return self._login_fail("captcha_required")
        action = re.search(r'<form\b[^>]*\baction="([^"]*)"', form_html)
        fields = {}
        for tag in re.findall(r'<input\b[^>]*type="hidden"[^>]*>', form_html):
            name, value = re.search(r'\bname="([^"]*)"', tag), re.search(r'\bvalue="([^"]*)"', tag)
            if name:
                fields[name.group(1)] = html_lib.unescape(value.group(1)) if value else ""
        op = re.search(r'<button\b[^>]*\bname="op"[^>]*\bvalue="([^"]*)"', form_html)
        fields.setdefault("form_id", "user_login")
        fields["op"] = html_lib.unescape(op.group(1)) if op else "შესვლა"
        fields["name"], fields["pass"] = user, pw
        url = urllib.parse.urljoin(f"{self.BASE}/ka/user", html_lib.unescape(action.group(1)) if action else "")
        if urllib.parse.urlsplit(url).hostname != urllib.parse.urlsplit(self.BASE).hostname \
                or not url.startswith("https://"):
            return self._login_fail("layout_changed", "the login form posts to another host")

        before = dict(self._cookies)
        self._login_trace = []
        final = self._login_post(url, fields)
        fields.clear()
        diag = self._login_diagnose(final, before, pw, user)
        if final.startswith("ERROR"):
            code = "redirect_refused" if "RedirectRefused" in final[:40] else "network_error"
            return self._login_fail(code, self._scrub(final[7:200], pw, user))
        if "Access Denied" in final[:3000]:
            return self._login_fail("blocked_by_firewall")
        if self._has_session() and self._page_session(final) == "in":
            return self._login_ok(self._credential_source() or "environment")
        if self._has_session() and self._page_session(final) == "" and not _LOGIN_FORM.search(final):
            # Seen live 2026-12-01: a successful login redirects to the home page /ka, whose <body> has NO
            # logged-in / not-logged-in class.  Confirm with ONE GET of /ka/user (never a second POST):
            # a signed-out visitor always gets the login form there.
            probe = self._request(f"{self.BASE}/ka/user")
            signed_in = self._user_page_signed_in(probe)
            diag["confirm_probe"] = {
                "path": "/ka/user", "signed_in": signed_in,
                "page_state": {"in": "signed-in", "out": "signed-out"}.get(
                    self._page_session(probe if isinstance(probe, str) else ""), "unknown"),
                "login_form_present": bool(_LOGIN_FORM.search(probe if isinstance(probe, str) else ""))}
            if signed_in:
                return self._login_ok(self._credential_source() or "environment")
        if isinstance(diag.get("final_status"), int) and diag["final_status"] >= 500:
            return self._login_fail("network_error", f"matsne answered HTTP {diag['final_status']}; "
                                    + self._login_facts())
        message = diag["site_message"]
        again = _LOGIN_FORM.search(final)
        if _CAPTCHA_RE.search(message) or (again and _CAPTCHA_RE.search(again.group(0))):
            code = "captcha_required"
        elif re.search(r'block|locked|temporar|დაბლოკ|დროებით|more than \d+ failed', message, re.I):
            code = "account_blocked"
        elif re.search(r'session|სესი|ერთდროულ|simultaneous|already logged', message, re.I):
            code = "session_limit"
        elif again:
            code = "bad_credentials"
        else:
            code = "login_unconfirmed"
        detail = f"matsne said: {message}" if message else ""
        if code in ("login_unconfirmed", "session_limit"):
            detail = "; ".join(x for x in (detail, self._scrub(self._login_facts(final), pw, user)) if x)
        return self._login_fail(code, detail)

    def _login_ok(self, source: str = "environment") -> bool:
        a = self._auth
        a.update(state="ok", error_code="", error="", failures=0, source=source)
        if source != "saved_file":
            a["logged_in_at"] = time.time()
            a["logins"] += 1
        else:
            a["session_loaded_at"] = time.time()
        self._pub_cache.clear()  # the "current publication" of a paid act differs once signed in
        return True

    @staticmethod
    def _user_page_signed_in(page) -> bool:
        """Is this answer to GET /ka/user a signed-in page?  A real matsne page (not an error, not the
        firewall's Access Denied page) that is not marked signed-out and has NO login form - a signed-out
        visitor always gets the form there.  (The <body> state class is not on every page: the home page
        a login redirects to has none.)"""
        if not isinstance(page, str) or page.startswith("ERROR") or "Access Denied" in page[:3000]:
            return False
        return "<body" in page and MatsneAPI._page_session(page) != "out" and not _LOGIN_FORM.search(page)

    def _drop_session_cookies(self) -> None:
        for name in [k for k in self._cookies if _SESSION_COOKIE.match(k)]:
            del self._cookies[name]
            self._cookie_expires.pop(name, None)

    # ── the session saved by `python matsne_api.py --login` ──────────────

    @staticmethod
    def _read_session_file(path: str) -> Optional[dict]:
        """{"saved_at", "cookies"} of a saved session file, or None when it is missing / unreadable."""
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return None
        cookies = data.get("cookies") if isinstance(data, dict) else None
        if not isinstance(cookies, dict):
            return None
        cookies = {k: v for k, v in cookies.items()
                   if isinstance(k, str) and isinstance(v, str) and v and _SESSION_COOKIE.match(k)}
        return {"saved_at": str(data.get("saved_at", "")), "cookies": cookies} if cookies else None

    def _saved_expired_hint(self) -> str:
        s = self._saved
        return (f"the matsne session saved by `--login`{' on ' + s['saved_at'] if s['saved_at'] else ''} is no "
                f"longer signed in (matsne ended it: it timed out, the account signed out, or signed in "
                f"elsewhere). Offer to sign in again: call matsne_login_window (a sign-in form on the user's screen), or "
                f"the user runs {login_command()} in a terminal - the password is typed only there, never in the chat")

    def _mark_saved_expired(self) -> None:
        self._saved.update(state="expired", error=self._saved_expired_hint())
        self._auth.update(state="expired", error_code="saved_session_expired", error=self._saved["error"])

    def _activate_saved_session(self) -> bool:
        """Use the session file written by `--login`: load its cookies and check them ONCE with a
        GET of /ka/user (signed in = <body class="logged-in"> and no login form).

        Each version of the file (by mtime) is tried at most once, so an expired session is reported
        once and never looped on; running `--login` again writes a new file, which is picked up on
        the next need without a restart.  A check that could not decide (network / firewall) is
        repeated after LOGIN_RETRY_COOLDOWN.  True = this instance now holds the saved session."""
        path = session_file_path()
        try:
            mtime = os.stat(path).st_mtime
        except OSError:
            return False
        s = self._saved
        if s["mtime"] == mtime and (s["state"] in ("ok", "expired", "invalid")
                                    or time.time() - s["last_attempt"] < self.LOGIN_RETRY_COOLDOWN):
            return False
        s.update(mtime=mtime, last_attempt=time.time(), error="")
        data = self._read_session_file(path)
        if data is None:
            s.update(state="invalid", saved_at="", error=f"the saved session file {path} is unreadable or holds "
                     f"no matsne session cookie - run {login_command()} again")
            return False
        s["saved_at"] = data["saved_at"]
        self._drop_session_cookies()
        self._cookies.update(data["cookies"])
        page = self._request(f"{self.BASE}/ka/user")
        page = page if isinstance(page, str) else ""
        state, form = self._page_session(page), bool(_LOGIN_FORM.search(page))
        if self._user_page_signed_in(page):
            s["state"] = "ok"
            return self._login_ok(source="saved_file")
        self._drop_session_cookies()
        if state == "out" or form:
            self._mark_saved_expired()
        else:
            s.update(state="unverified", error="the saved matsne session could not be checked (network error or "
                     "matsne's firewall page) - checked again later")
        return False

    def _session_lost(self) -> None:
        """A page came back signed out while this instance thought it was signed in."""
        if self._auth.get("source") == "saved_file":
            self._mark_saved_expired()
        else:
            self._auth.update(state="expired", error_code="session_expired",
                              error="the matsne session expired and could not be renewed yet")
        self._drop_session_cookies()

    def _auth_refetch(self, url: str, html: str) -> str:
        """Called with every fetched view page: sign in when it would help, then fetch again.

        * signed in, but the page is a signed-out page -> the session ended: a saved session is
          reported as expired (never reloaded); an environment login is renewed ONCE
        * not signed in and the page is paywalled / denied -> first the session saved by `--login`
          (if any), then the MATSNE_USERNAME / MATSNE_PASSWORD login (if configured)
        With neither a saved session nor credentials the page is returned untouched (anonymous).
        """
        if not isinstance(html, str) or html.startswith("ERROR"):
            return html
        if self._auth["state"] == "ok":
            if self._page_session(html) != "out":
                return html
            self._session_lost()
        elif not (self._paywall(html) or "Access Denied" in html[:5000]):
            return html
        if self._activate_saved_session() or (self.auth_configured() and self._login()):
            return self._request(url)
        return html

    @staticmethod
    def _paywall(html: str) -> str:
        """The paid-access notice shown above the body of a view page ("" when there is none)."""
        m = _ALERTS_RE.search(html or "")
        if not m:
            return ""
        notice = MatsneAPI._norm_ws(MatsneAPI._fragment_to_text(m.group(1)))
        return notice[:400] if _PAYWALL_RE.search(notice) else ""

    def _access_fields(self, html: str, requested_publication: Optional[int] = None) -> dict:
        """Result fields every text-bearing answer carries: `authenticated`, and - when matsne
        served the original text instead of a consolidated version - `paywalled`, `text_version`,
        `access_warning` (+ `matsne_notice`, the site's own words)."""
        out: dict = {"authenticated": self.authenticated}
        notice = self._paywall(html)
        served = self._active_version(html).get("publication")
        swapped = (isinstance(requested_publication, int) and not isinstance(requested_publication, bool)
                   and requested_publication > 0 and served == 0)
        if notice or swapped:
            out.update(paywalled=True, text_version="original",
                       access_warning=PAYWALL_NOTE + (PAYWALL_AUTH if self.authenticated else _paywall_offer()))
            if notice:
                out["matsne_notice"] = notice
            if not self.authenticated and self._auth["state"] in ("failed", "expired") and self._auth["error_code"]:
                out["login_error"] = {"error_code": self._auth["error_code"], "error": self._auth["error"]}
        return out

    def account_status(self, check: bool = False) -> dict:
        """
        Is this server signed in to matsne.gov.ge with the user's own (paid) account?

        Args:
            check: True = sign in now if not signed in yet (one form submission at most; never
                after a rejected login).  False = report the current state without any request.

        The session saved by `python matsne_api.py --login` is used first; the MATSNE_USERNAME /
        MATSNE_PASSWORD environment login is the fallback.

        Returns {"configured" (both environment variables set), "authenticated", "state": anonymous |
                 ok | failed | expired, "session_source"?: saved_file | environment, "error_code"?,
                 "error"?, "logged_in_at"?, "saved_session": {file, present, state, saved_at?},
                 "login_command", "environment_variables", "unlocks", "note", "how_to_enable"?}.
        The username, the password and cookie values are never returned.
        """
        user, pw = self._credentials()
        path = session_file_path()
        if check and not self.authenticated:
            if not self._activate_saved_session() and user and pw:
                self._login()
        if (user or pw) and not (user and pw) and not self.authenticated:
            self._auth.update(state="failed", error_code="misconfigured", error=self._LOGIN_HINTS["misconfigured"])
        a, s = self._auth, self._saved
        present = os.path.exists(path)
        saved = {"file": path, "present": present,
                 "state": s["state"] or ("not_checked_yet" if present else "none")}
        if s["saved_at"]:
            saved["saved_at"] = s["saved_at"]
        if s["error"] and s["state"] != "ok":
            saved["error"] = s["error"]
        source = self._credential_source() if (user and pw) else ""
        out = {"configured": bool(user and pw), "authenticated": self.authenticated, "state": a["state"],
               "credential_source": source or None,
               "remembered_password": source == "windows_credential_manager",
               "saved_session": saved, "login_command": login_command(),
               "environment_variables": [MATSNE_USER_ENV, MATSNE_PASS_ENV],
               "unlocks": ("consolidated (codified) versions of SUBORDINATE normative acts - ministerial "
                           "orders, government resolutions and the like - as far as the account's "
                           "subscription covers them. Laws and codes are consolidated for everyone and "
                           "need no account."),
               "note": ("Each user signs in with their OWN matsne account. Recommended: the user runs "
                        "`login_command` once in a terminal on this computer (the password is typed only "
                        "there; only the session cookie is saved, in `saved_session.file`). Alternative: "
                        f"{MATSNE_USER_ENV} / {MATSNE_PASS_ENV} in the MCP client configuration. Results say "
                        "`authenticated` and, when matsne served only the original text, `paywalled`. The "
                        "session is used on first need (or with check=true).")}
        if self.authenticated:
            out["session_source"] = a.get("source") or "environment"
        if a["error_code"]:
            out.update(error_code=a["error_code"], error=a["error"])
        if a["logged_in_at"]:
            out["logged_in_at"] = datetime.fromtimestamp(a["logged_in_at"], timezone.utc).isoformat(timespec="seconds")
        if not self.authenticated:
            failed = (f"The automatic login (credentials from {source}) failed ({a['error_code']}); "
                      f"it is NOT retried (check=true will not help) - use the sign-in window instead. "
                      if a["state"] == "failed" and out["configured"] else "")
            out["how_to_enable"] = (
                failed +
                f"Paid mode needs the user's OWN paid matsne.gov.ge subscription. If the user asked for paid access / "
                f"to sign in, call matsne_login_window NOW (that request is the consent); otherwise OFFER it first. "
                f"matsne_login_window opens a sign-in form on the user's screen; they type the "
                f"username and password THERE (never typed into the chat - do not ask for it); only the session "
                f"cookie is saved and the server picks it up on the next request without a restart. Ask them to "
                f"sign out of matsne.gov.ge in their browsers first. Without a screen (remote server): the terminal "
                f"command {login_command()} . Alternative: add {MATSNE_USER_ENV} and {MATSNE_PASS_ENV} to the `env` / "
                f"`environment` block of this server in the MCP client configuration and restart it (the password "
                f"then sits in that file in plain text).")
        return out

    # ── Public API Endpoints ───────────────────────────────────

    # /document/search form values for the document-type filter.  The site's
    # `type` field is NOT the document type — it selects main (consolidated)
    # vs all documents.  The real filter is `group`, and passing a type name
    # in `type` is silently ignored by the server (unfiltered results).
    DOC_TYPES: ClassVar[dict[str, str]] = {
        "კანონი": "1000003",
        "პრეზიდენტის დეკრეტი": "4829717",
        "გაეროს კომიტეტების გადაწყვეტილებები": "5407986",
        "საერთაშორისო ხელშეკრულება": "1319499",
        "ბრძანებულება": "1000005",
        "ბრძანება": "1000006",
        "დადგენილება": "458",
        "საქართველოს პარლამენტის რეზოლუცია": "1333937",
        "თვითმმართველობის დადგენილება": "1000008",
        "თვითმმართველობის გადაწყვეტილება": "1000007",
        "თვითმმართველობის ბრძანება": "1000009",
        "საკონსტიტუციო სასამართლოს გადაწყვეტილება": "1093052",
        "საჯარო გადაწყვეტილება": "4312168",
        "განკარგულება": "1065776",
        "ევროკავშირის კანონმდებლობა": "3591321",
        "ტექნიკური რეგლამენტების რეესტრი": "2208474",
        "სასამართლოს აქტები": "1176355",
        "ინდივიდუალური სამართლებრივი აქტი": "1151616",
        "სახელმწიფო სამართლებრივი ზედამხედველობის ანგარიში": "3193200",
        "ქ.თბილისის მერიის ინდივიდუალური სამართლებრივი აქტი": "2796892",
        "შემოსავლების სამსახურის ბრძანებები": "1365174",
        "ნორმატიული აქტების პროექტები": "1776650",
        "სიტუაციური სახელმძღვანელო": "1730670",
        "საჯარო დაწესებულების ანგარიში": "2106337",
        "განცხადება": "1000010",
        "ხელშეკრულება": "1000004",
        "განმარტებები": "1629214",
        "აქტი": "4801356",
        "პროექტი": "4800792",
    }

    @classmethod
    def _doc_type_id(cls, doc_type: str) -> Optional[str]:
        """Resolve a document-type label (or numeric id) to the site's group id."""
        value = " ".join(str(doc_type).split())
        if value.isdigit():
            return value
        if value in cls.DOC_TYPES:
            return cls.DOC_TYPES[value]
        # tolerate the common "საქართველოს კანონი" form
        prefix = "საქართველოს "
        if value.startswith(prefix) and value[len(prefix):] in cls.DOC_TYPES:
            return cls.DOC_TYPES[value[len(prefix):]]
        return None

    # ── Shared JSON / input handling ───────────────────────────

    ACCESS_DENIED_NOTE = ("matsne returned its 'Access Denied' page (HTTP 200): this may be the site firewall "
                          "(WAF / bot detection), OR the document id / part / publication does not exist or is "
                          "restricted (PRO) - matsne gives the same page for all of these, so they cannot be "
                          "told apart")

    def _json(self, raw, what: str):
        """Parse the body of a JSON endpoint -> (data, None) or (None, error_dict).

        Never raises and never returns a bare parse failure:
          * transport failure ("ERROR: ..." from _request)          -> {"error": "<what>: ERROR: ..."}
          * matsne's ~840-byte "Access Denied" HTML page (HTTP 200)  -> {"error": ..., "blocked": True}
            (wording: possibly the firewall, or a missing / restricted id - indistinguishable)
          * anything else that is not JSON                           -> {"error": "<what>: invalid JSON ...",
                                                                         "raw": <first 200 chars>}
        """
        if not isinstance(raw, str):
            return None, {"error": f"{what}: no response"}
        if raw.startswith("ERROR"):
            return None, {"error": f"{what}: {raw}"}
        head = raw.lstrip()
        if not head:
            return None, {"error": f"{what}: invalid JSON (empty response)"}
        if head[0] not in "{[":
            if "Access Denied" in head[:2000]:
                return None, {"error": f"{what}: {self.ACCESS_DENIED_NOTE}", "blocked": True}
            return None, {"error": f"{what}: invalid JSON (not JSON; matsne sent something else)",
                          "raw": head[:200]}
        try:
            return json.loads(raw), None
        except json.JSONDecodeError as e:
            return None, {"error": f"{what}: invalid JSON ({e.msg} at char {e.pos})", "raw": head[:200]}

    def _json_or_error(self, raw, what: str):
        """_json() for endpoints that return an object: the parsed data, or the error dict."""
        data, err = self._json(raw, what)
        return err if err else data

    @staticmethod
    def _norm_ws(value) -> str:
        """Collapse every run of whitespace (incl. newlines, nbsp) to one space."""
        return " ".join(str(value or "").replace("\xa0", " ").split())

    @staticmethod
    def _as_int(value) -> Optional[int]:
        """int(value) for ints / integral floats / digit strings; None for anything else (bool included)."""
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, float):
            return int(value) if value.is_integer() else None
        if isinstance(value, str) and re.fullmatch(r'\s*[+-]?\d+\s*', value):
            return int(value)
        return None

    @classmethod
    def _clean_text(cls, value, name: str):
        """Prepare a free-text search field -> (cleaned, note|None, error|None).

        `<` and `'` make matsne's firewall answer "Access Denied", so they are removed (and the
        note says so); more than 128 characters (the form's maxlength) returns 0 results, so it is
        an error instead.  Whitespace is normalised.
        """
        text = cls._norm_ws(value)
        note = None
        found = [c for c in _WAF_CHARS if c in text]
        if found:
            for c in found:
                text = text.replace(c, "")
            text = cls._norm_ws(text)
            note = (f"{name}: the character(s) {' '.join(found)} were removed because matsne's firewall "
                    f"rejects them (results are for the cleaned text)")
        if len(text) > _FIELD_MAXLEN:
            return text, note, (f"{name} is {len(text)} characters long; matsne accepts at most "
                                f"{_FIELD_MAXLEN} (a longer text silently returns no results)")
        return text, note, None

    @staticmethod
    def _norm_search_date(value, name: str):
        """Normalise a date to the only format the search form honours, DD-MM-YYYY.

        Accepts DD/MM/YYYY, DD-MM-YYYY, DD.MM.YYYY, YYYY-MM-DD (also YYYY/MM/DD, YYYY.MM.DD), also a
        `date`/`datetime`.  -> (DD-MM-YYYY, date, None) or (None, None, error).  matsne ignores every
        other format WITHOUT any error (unfiltered results), so junk is rejected here, never passed on.
        """
        if isinstance(value, datetime):
            value = value.date()
        if isinstance(value, date):
            d = value
        else:
            s = str(value).strip()
            m = _DATE_DMY.match(s)
            if m:
                day, month, year = int(m.group(1)), int(m.group(3)), int(m.group(4))
            else:
                m = _DATE_YMD.match(s)
                if not m:
                    return None, None, (f"{name}: unrecognised date {s!r} - use DD/MM/YYYY, DD-MM-YYYY, "
                                        f"DD.MM.YYYY or YYYY-MM-DD (matsne silently ignores any other format)")
                year, month, day = int(m.group(1)), int(m.group(3)), int(m.group(4))
            try:
                d = date(year, month, day)
            except ValueError:
                return None, None, f"{name}: {s!r} is not a real calendar date"
        return d.strftime("%d-%m-%Y"), d, None

    def _build_search(self, page=0, query="", limit=20, sort="", issuer="", doc_type="",
                      number="", registration_code="", date_from="", date_to="",
                      published_from="", published_to="", status="", query_target="title",
                      label=""):
        """Validate + build /document/search params (pure - no HTTP).

        -> (params, notes, applied_filters, None) or (None, [], {}, error_dict).  Every argument
        that is given is either applied (and echoed in `applied_filters`) or rejected with an
        error - nothing is dropped or clamped silently.  Pagination is 1-based on the site and
        0-based for callers (`page=1` requests site page 2).
        """
        notes: list = []
        applied: dict = {}

        def bad(msg, **extra):
            return None, [], {}, {"error": msg, **extra}

        pg = self._as_int(page)
        if pg is None or pg < 0:
            return bad(f"page must be an integer >= 0 (0 = first page), got {page!r}")
        lim = self._as_int(limit)
        if lim is None or not 1 <= lim <= SEARCH_LIMIT_MAX:
            return bad(f"limit must be an integer from 1 to {SEARCH_LIMIT_MAX}, got {limit!r} "
                       f"(matsne's own menu offers 10, 20, 30, 50, 100; it clamps larger values silently)")
        params: dict = {"page": pg + 1, "is-ajax": 1, "limit": lim}

        q, note, err = self._clean_text(query, "query")
        if err:
            return bad(err)
        if note:
            notes.append(note)
        qt = str(query_target or "title").strip().lower()
        if qt not in SEARCH_QUERY_TARGETS:
            return bad(f"query_target must be one of {list(SEARCH_QUERY_TARGETS)} (title = titles only, "
                       f"text = inside the document text, all = extended), got {query_target!r}")
        if q:
            params["query"] = q
            params["query_target"] = qt
            applied["query"] = q
            applied["query_target"] = qt
        elif qt != "title":
            notes.append("query_target ignored: no query text was given")

        if sort:
            if sort not in SEARCH_SORTS:
                return bad(f"sort must be one of {list(SEARCH_SORTS)}, got {sort!r}")
            params["sort"] = sort
            applied["sort"] = sort

        for name, value in (("issuer", issuer), ("number", number), ("registration_code", registration_code)):
            if value:
                text, note, err = self._clean_text(value, name)
                if err:
                    return bad(err)
                if note:
                    notes.append(note)
                if text:
                    params[name] = text
                    applied[name] = text

        if doc_type:
            scope = str(doc_type).strip().lower()
            if scope in ("main", "all"):
                # legacy scope switch: main = consolidated documents only
                params["type"] = scope
                applied["type"] = scope
            else:
                group = self._doc_type_id(doc_type)
                if group is None:
                    return bad(f"Unknown doc_type '{doc_type}'", available=sorted(self.DOC_TYPES))
                params["group"] = group
                applied["doc_type"] = doc_type

        if status:
            key = str(status).strip().lower()
            canon = _STATUS_ALIASES.get(key) or _STATUS_ALIASES.get(key.replace(" ", "_"))
            if not canon:
                return bad(f"status must be one of {list(SEARCH_STATUSES)} (active = in force, expired = "
                           f"repealed, toBeActivated = adopted but not yet in force), got {status!r}")
            params["status"] = canon
            applied["status"] = canon

        if label:
            wanted = self._norm_ws(label)
            hit = [l for l in SEARCH_LABELS if l == wanted] or \
                  [l for l in SEARCH_LABELS if wanted.lower() in l.lower()]
            if len(hit) != 1:
                return bad(f"label {label!r} matches {len(hit)} of matsne's subject classifiers - give the "
                           f"exact text or a fragment that is unique", available=list(SEARCH_LABELS))
            params["label"] = hit[0]
            applied["label"] = hit[0]

        pairs = (("signing_date", date_from, date_to, "date_from", "date_to"),
                 ("publishing_date", published_from, published_to, "published_from", "published_to"))
        for field_name, lo, hi, lo_name, hi_name in pairs:
            parsed = {}
            for tag, val, arg in (("fr", lo, lo_name), ("to", hi, hi_name)):
                if val in ("", None):
                    continue
                norm, d, err = self._norm_search_date(val, arg)
                if err:
                    return bad(err)
                params[f"{field_name}_{tag}[date]"] = norm
                applied[arg] = norm
                parsed[tag] = d
            if len(parsed) == 2 and parsed["fr"] > parsed["to"]:
                return bad(f"{lo_name} ({applied[lo_name]}) is after {hi_name} ({applied[hi_name]})")
        return params, notes, applied, None

    def _search_params(self, page: int = 0, query: str = "", limit: int = 20,
                       sort: str = "", issuer: str = "", doc_type: str = "",
                       number: str = "", registration_code: str = "",
                       date_from: str = "", date_to: str = "", published_from: str = "",
                       published_to: str = "", status: str = "", query_target: str = "title",
                       label: str = "") -> dict:
        """The /document/search query params (pure - no HTTP), or {"error": ...} for invalid input."""
        params, _notes, _applied, err = self._build_search(
            page=page, query=query, limit=limit, sort=sort, issuer=issuer, doc_type=doc_type,
            number=number, registration_code=registration_code, date_from=date_from, date_to=date_to,
            published_from=published_from, published_to=published_to, status=status,
            query_target=query_target, label=label)
        return err if err else params

    # ── suggest ────────────────────────────────────────────────

    def _suggest(self, text: str) -> dict:
        """suggest() with the details: {"results", "count", "truncated", "query_used", "note"?} or {"error"}."""
        q, note, err = self._clean_text(text, "text")
        if err:
            return {"error": err}
        if not q:
            return {"error": "text is empty" + (f" after cleaning ({note})" if note else "")}
        raw = self._request(f"{self.BASE}/document/suggest", method="POST", data={"text": q})
        data, jerr = self._json(raw, "suggest")
        if jerr:
            return jerr
        if not isinstance(data, list):
            return {"error": "suggest: unexpected response shape", "raw": str(data)[:200]}
        results = []
        for item in data:
            if not isinstance(item, dict):
                continue
            row = dict(item)
            doc_id = self._as_int(row.get("id"))
            if doc_id is not None:
                row["id"] = doc_id
            if "title" in row:
                row["title"] = self._norm_ws(row["title"])
            results.append(row)
        out = {"results": results, "count": len(results), "truncated": len(results) >= SUGGEST_CAP,
               "query_used": q}
        notes = [note] if note else []
        if out["truncated"]:
            notes.append(f"matsne returns at most {SUGGEST_CAP} rows and this reached the cap: more documents "
                         f"may match - narrow the text, or use search() (paged, with a total)")
        if notes:
            out["note"] = "; ".join(notes)
        return out

    def suggest(self, text: str) -> list[dict]:
        """
        POST /document/suggest - autocomplete search over document TITLES.

        Fast (~0.6 s). Returns at most 50 rows (SUGGEST_CAP) - use suggest_search() to learn whether
        the cap was hit.  `<` and `'` are removed from the text first (they trigger matsne's firewall).

        Returns:
            [{"id": int, "state": "active"|"expired", "title": str (single line)}, ...]
            or [{"error": str, ("blocked": True)}] on failure.
        """
        res = self._suggest(text)
        if "error" in res:
            return [res]
        return res["results"]

    def suggest_search(self, text: str) -> dict:
        """suggest() with a truncation flag.

        Returns {"results": [{id:int, state, title}], "count": int, "truncated": bool (count >= 50, the
        server cap: more documents may match than were returned), "query_used": str (the text actually
        sent: `<` and `'` are stripped), "note"?: str} or {"error": str, "blocked"?: True}.
        """
        return self._suggest(text)

    # ── search ─────────────────────────────────────────────────

    @staticmethod
    def _parse_pagination(html: str) -> dict:
        """The site's pagination block -> {"has_more": bool, "total_pages": int|None}.

        has_more = the "next" link exists and is not disabled; total_pages = page number of the "last"
        link (else the highest numbered link).  An empty block (single page or no results) ->
        has_more False, total_pages None (the caller decides).
        """
        if not html or not html.strip():
            return {"has_more": False, "total_pages": None}
        nxt = re.search(r'<li class="copy next([^"]*)"', html)
        has_more = bool(nxt) and "disabled" not in nxt.group(1)
        total = None
        last = re.search(r'<li class="copy last[^"]*">\s*<a href="[^"]*[?&]page=(\d+)', html)
        if last:
            total = int(last.group(1))
        else:
            nums = [int(n) for n in re.findall(r'data-pagenumber="(\d+)"', html)]
            if nums:
                total = max(nums)
        return {"has_more": has_more, "total_pages": total}

    def _parse_results(self, html: str, lang: str) -> list:
        """The `documents_list` HTML -> [doc dicts]; each has a private `_class` (panel class string)."""
        docs: list = []
        if 'document-search-result-item' in html and '<div class="panel' in html:
            # The item class suffix is not stable ("panel-success" / "-info" / "-danger"): match the item
            # class only, and keep the colour for the status.
            parts = re.split(r'<div class="(panel[^"]*document-search-result-item)">', html)
            for cls, body in zip(parts[1::2], parts[2::2]):
                doc = self._parse_panel(body, cls, lang)
                if doc:
                    docs.append(doc)
        else:
            # Fallback: simple link-based structure (no status information)
            blocks = re.split(r'<p><a href="/(?:ka|en)/document/view/', html)
            for block in blocks[1:]:
                doc_id_m = re.match(r'([0-9]+)', block)
                if not doc_id_m:
                    continue
                doc_id = int(doc_id_m.group(1))
                title_m = re.search(r'">([^<]+)</a>', block)
                date_m = re.search(r'<small>(\d{2}/\d{2}/\d{4})', block)
                docs.append({
                    "id": doc_id,
                    "title": self._norm_ws(html_lib.unescape(title_m.group(1))) if title_m else "N/A",
                    "date": date_m.group(1) if date_m else "N/A",
                    "status": "unknown",
                    "url": f"{self.BASE}/{lang}/document/view/{doc_id}",
                    "_class": "",
                })
        return docs

    def _search_total(self, params: dict, lang: str) -> tuple:
        """The exact result total ("სულ მოიძებნა: N") - only present in the non-ajax page. -> (int|None, note|None)."""
        p = {k: v for k, v in params.items() if k != "is-ajax"}
        p["page"] = 1
        p["limit"] = 10
        html = self._request(f"{self.BASE}/{lang}/document/search?{urllib.parse.urlencode(p)}")
        err = self._html_error(html)
        if err:
            return None, f"total unavailable: {err}"
        m = re.search(r'(?:სულ მოიძებნა|Search count)\s*:?\s*(\d+)', html)
        if not m:
            return None, "total unavailable: the result-count line was not found on the page"
        return int(m.group(1)), None

    def search(self, page: int = 0, query: str = "",
               limit: int = 20, sort: str = "",
               issuer: str = "", doc_type: str = "",
               number: str = "", registration_code: str = "",
               date_from: str = "", date_to: str = "",
               published_from: str = "", published_to: str = "",
               status: str = "", query_target: str = "title",
               with_total: bool = False, label: str = "", lang: str = "") -> dict:
        """
        GET /{lang}/document/search?is-ajax=1 - search matsne legislation.

        IMPORTANT: the default `query_target="title"` searches document TITLES ONLY. Use "text" to
        search inside the document bodies, "all" for the site's extended search (broadest).
        Without `status` the results mix active, expired and not-yet-in-force documents - read each
        result's `status`.  Results are in signing-date order (newest first) unless `sort` is given,
        so the document you want is often NOT first: use suggest()/resolve_law for a known code.

        Args:
            page: 0-based page number (page=0 is the first page); negative -> error
            query: search text (<= 128 chars; `<` and `'` are removed - see `notes`)
            limit: results per page, 1..200 (the site's menu offers 10/20/30/50/100); other -> error
            sort: signingDate_desc|signingDate_asc|publishDate_desc|publishDate_asc|typeName_asc|
                typeName_desc|issuerName_asc|issuerName_desc; anything else -> error
            issuer: issuing body (substring)
            doc_type: a label from DOC_TYPES (e.g. 'კანონი') or its numeric group id; the scope
                switches 'main' (consolidated documents only) / 'all' are accepted too.  Omitted =
                every document type
            number / registration_code: document number / registration code filters
            date_from, date_to: SIGNING (adoption) date range. Accepts DD/MM/YYYY, DD-MM-YYYY,
                DD.MM.YYYY, YYYY-MM-DD; sent to the site as DD-MM-YYYY (the only format it honours -
                any other is silently ignored by matsne, so junk dates are rejected here). A
                from-date after the to-date is an error
            published_from, published_to: PUBLICATION date range on matsne (same formats) - use it
                for "what was published/changed on day X"; independent of the signing date
            status: 'active' (in force) | 'expired' (repealed) | 'toBeActivated' (adopted, not yet
                in force); empty = all
            query_target: 'title' (default) | 'text' | 'all'
            with_total: also fetch the exact result total (one extra request) -> `total`
            label: subject classifier, one of SEARCH_LABELS (exact text or a unique fragment)
            lang: 'ka' (default, the instance language) or 'en' (English translations)

        Returns:
            {"documents": [{id:int, title, date (SIGNING date DD/MM/YYYY), number, doc_type, organ,
                            status: "active"|"expired"|"toBeActivated"|"unknown", url}],
             "count": rows on this page, "page", "limit", "has_more": bool, "total_pages": int|None,
             "applied_filters": {...every filter that was sent, normalised},
             "notes"?: [...], "warnings"?: [...], "total"?: int|None (with_total)}
            or {"error": str, ("blocked": True)}.
            A page beyond the last returns no documents, has_more False and a note.
        """
        lang = lang or self.lang
        if lang not in _LANGS:
            return {"error": f"lang must be one of {list(_LANGS)}, got {lang!r}"}
        params, notes, applied, err = self._build_search(
            page=page, query=query, limit=limit, sort=sort, issuer=issuer, doc_type=doc_type,
            number=number, registration_code=registration_code, date_from=date_from, date_to=date_to,
            published_from=published_from, published_to=published_to, status=status,
            query_target=query_target, label=label)
        if err:
            return err
        pg = params["page"] - 1

        url = f"{self.BASE}/{lang}/document/search?{urllib.parse.urlencode(params)}"
        data, jerr = self._json(self._request(url, accept_json=True), "search")
        if jerr:
            return jerr
        if not isinstance(data, dict) or "documents_list" not in data:
            return {"error": "search: unexpected response shape (no documents_list)", "raw": str(data)[:200]}
        html = data.get("documents_list") or ""
        docs = self._parse_results(html, lang)
        if not docs and "/document/view/" in html:
            return {"error": "search: the result list contains documents but none could be parsed "
                             "(matsne changed its result markup)", "raw": html[:200]}

        warnings: list = []
        want = params.get("status")
        mismatch = 0
        for doc in docs:
            cls = doc.pop("_class", "")
            if doc["status"] == "unknown" and cls and "status_class" not in doc:
                doc["status_class"] = cls
            if want and doc["status"] != want:
                # the server applied the status filter, so the filter is authoritative
                mismatch += 1
                doc["status"] = want
                doc.pop("status_class", None)
        if mismatch:
            warnings.append(f"{mismatch} result(s) had a panel colour that disagrees with the status filter "
                            f"'{want}': status was taken from the filter (the site's panel-colour mapping may "
                            f"have changed)")
        if any(d["status"] == "unknown" for d in docs):
            warnings.append("some results have status 'unknown' (unrecognised panel class, see status_class): "
                            "check them with check_status() before relying on them")

        raw_pag = data.get("pagination") or ""
        pag = self._parse_pagination(raw_pag)
        total_pages = pag["total_pages"]
        if not raw_pag.strip() and docs and pg == 0:
            total_pages = 1  # no pagination block = everything fits on one page
        if not docs:
            if pg > 0:
                notes.append(f"no results on page {pg}: it is beyond the last page, or there are no matches")
            else:
                notes.append("no documents matched")
                total_pages = 0

        out = {
            "documents": docs,
            "count": len(docs),
            "page": pg,
            "limit": params["limit"],
            "has_more": pag["has_more"],
            "total_pages": total_pages,
            "applied_filters": applied,
        }
        if with_total:
            out["total"], tnote = self._search_total(params, lang)
            if tnote:
                notes.append(tnote)
        if notes:
            out["notes"] = notes
        if warnings:
            out["warnings"] = warnings
        return out

    def _parse_panel(self, panel_html: str, panel_class: str = "", lang: str = "") -> Optional[dict]:
        """Parse a single panel block from search results (panel_class = the item's class attribute)."""
        lang = lang or self.lang
        link_m = re.search(r'href="/(?:ka|en)/document/view/(\d+)"[^>]*>(.*?)</a>', panel_html, re.DOTALL)
        if not link_m:
            return None
        doc_id = int(link_m.group(1))
        title = self._norm_ws(html_lib.unescape(re.sub(r'<[^>]+>', '', link_m.group(2))))

        # "active" list items: the document number and the signing date
        actives = [self._norm_ws(html_lib.unescape(a)) for a in
                   re.findall(r'<li class="active">\s*<small>([^<]*)</small>', panel_html)]
        date = next((a for a in actives if re.fullmatch(r'\d{2}/\d{2}/\d{4}', a)), "")
        if not date:
            date_m = re.search(r'<small>(\d{2}/\d{2}/\d{4})', panel_html)
            date = date_m.group(1) if date_m else ""
        number = next((a for a in actives if a and a != date), "")

        type_m = re.search(r'<li>\s*<small>([^<●]+)</small>', panel_html)
        doc_type = self._norm_ws(html_lib.unescape(type_m.group(1))) if type_m else ""
        organ_m = re.search(r'<small>●</small>\s*</li>\s*<li>\s*<small>([^<]+)</small>', panel_html)
        organ = self._norm_ws(html_lib.unescape(organ_m.group(1))) if organ_m else ""

        status = "unknown"
        token = re.search(r'\bpanel-([a-z]+)\b', panel_class or "")
        if token and token.group(1) in _PANEL_STATUS:
            status = _PANEL_STATUS[token.group(1)]
        doc = {
            "id": doc_id,
            "title": title,
            "date": date,
            "number": number,
            "doc_type": doc_type,
            "organ": organ,
            "status": status,
            "url": f"{self.BASE}/{lang}/document/view/{doc_id}",
            "_class": panel_class,
        }
        if status == "unknown" and panel_class:
            doc["status_class"] = panel_class  # never guess: report the raw class
        return doc

    def search_quick(self) -> list[str]:
        """
        Quick check: which SIGNING dates are on the first search page (unfiltered, newest first)?
        Returns the unique dates (DD/MM/YYYY), newest first.  NOTE: these are signing/adoption
        dates, NOT publication dates - use published_on()/has_today() for "published today".
        Raises RuntimeError if the page cannot be fetched (never returns [] for a failure).
        """
        url = f"{self.BASE}/{self.lang}/document/search?page=0"
        html = self._request(url)
        err = self._html_error(html)
        if err:
            raise RuntimeError(f"search_quick failed: {err}")
        dates = re.findall(r'<small>(\d{2}/\d{2}/\d{4})', html)
        return sorted(set(dates), key=lambda s: (s[6:10], s[3:5], s[:2]), reverse=True)

    # ── publication feed ───────────────────────────────────────

    def published_on(self, date_from: str, date_to: str = "") -> dict:
        """
        Every document PUBLISHED on matsne between two dates (inclusive) - the "what is new" feed.

        Uses the site's publication-date filter (not the signing date, which can be much earlier:
        a document signed on the 13th may be published on the 18th) and pages through ALL pages
        (limit 100) until the last. Dates: DD/MM/YYYY, DD-MM-YYYY, DD.MM.YYYY or YYYY-MM-DD;
        date_to defaults to date_from.  At most 2000 documents are collected (`complete` False then).

        Returns {"date_from", "date_to" (DD/MM/YYYY), "count", "documents": [search() rows, status incl.],
                 "complete": bool, "note"?} or {"error", "documents": partial, "complete": False}.
        """
        norm, d_lo, err = self._norm_search_date(date_from, "date_from")
        if err:
            return {"error": err}
        norm_to, d_hi, err = self._norm_search_date(date_to or date_from, "date_to")
        if err:
            return {"error": err}
        if d_lo > d_hi:
            return {"error": f"date_from ({norm}) is after date_to ({norm_to})"}
        docs: list = []
        seen: set = set()
        page = 0
        complete = True
        note = ""
        while True:
            r = self.search(page=page, limit=100, published_from=norm, published_to=norm_to,
                            sort="publishDate_desc")
            if "error" in r:
                out = {"error": r["error"], "documents": docs, "complete": False}
                if r.get("blocked"):
                    out["blocked"] = True
                return out
            for doc in r["documents"]:
                if doc["id"] not in seen:
                    seen.add(doc["id"])
                    docs.append(doc)
            if not r["documents"] or not r["has_more"]:
                break
            if len(docs) >= PUBLISHED_ON_CAP:
                complete = False
                note = (f"stopped at {PUBLISHED_ON_CAP} documents: the range holds more - narrow the "
                        f"dates and call again")
                break
            page += 1
        out = {"date_from": d_lo.strftime("%d/%m/%Y"), "date_to": d_hi.strftime("%d/%m/%Y"),
               "count": len(docs), "documents": docs, "complete": complete}
        if note:
            out["note"] = note
        return out

    def has_today(self) -> bool:
        """True if matsne published at least one document TODAY (publication date, Georgia time UTC+4).

        Raises RuntimeError if matsne cannot be queried (never answers False for a failure)."""
        today = self._georgia_today()
        r = self.search(limit=1, published_from=today, published_to=today)
        if "error" in r:
            raise RuntimeError(f"has_today failed: {r['error']}")
        return bool(r["documents"])

    def today_documents(self) -> list[dict]:
        """All documents published on matsne TODAY (Georgia date, UTC+4), every page.

        Returns [search() rows] ([] = nothing published yet today) or [{"error": ...}] on failure."""
        today = self._georgia_today()
        r = self.published_on(today, today)
        if "error" in r:
            return [{"error": r["error"]}]
        return r["documents"]

    # ── tree / back references / comments / linked ─────────────

    def _remember_publication(self, doc_id: int, html: str) -> Optional[int]:
        """Read the CURRENT publication number from a view page (its JS names the tree URL) and cache it."""
        m = re.search(_PUB_TREE_RE.format(doc_id=int(doc_id)), html or "")
        if not m:
            return None
        pub = int(m.group(1))
        self._pub_cache[int(doc_id)] = (time.time(), pub)
        return pub

    def _current_publication(self, doc_id: int) -> tuple:
        """-> (publication, None) or (None, error string). Cached for 10 minutes."""
        hit = self._pub_cache.get(int(doc_id))
        if hit and time.time() - hit[0] < 600:
            return hit[1], None
        html = self.get_document_html(doc_id)
        err = self._html_error(html)
        if err:
            return None, err
        pub = self._remember_publication(doc_id, html)
        if pub is None:
            return None, "the view page does not name the current publication (no tree URL in its script)"
        return pub, None

    def get_tree(self, doc_id: int, part_id: Optional[int] = None,
                 publication: Optional[int] = None) -> dict:
        """
        GET /ka/document/tree/{id}/{publication} - the document structure tree (articles + anchors).

        The second URL segment is the PUBLICATION number (consolidated version), not a part id.
        Default (publication=None) = the CURRENT publication, discovered from the document's view page.
        publication=0 is the original text (does not exist for every document: matsne answers
        "Access Denied"). `part_id` is a deprecated alias for `publication` (None or 0 = current).
        Documents of every size now work (the Criminal Code 16426, Constitution 30346, Administrative
        Offences Code 28216 failed before because publication 0 does not exist for them).

        Returns {"publication": int, "Title": str, "Anchor": str, "DocumentPart": {...}|[...]}
        or {"error": str, ("blocked": True)}.  `DocumentPart` can be an object OR an array.
        """
        pub = publication
        if pub is None and part_id not in (None, 0, "0", ""):
            pub = part_id
        if pub is not None:
            ipub = self._as_int(pub)
            if ipub is None or ipub < 0:
                return {"error": f"get_tree: publication must be a non-negative integer, got {pub!r}"}
            pub = ipub
        else:
            pub, err = self._current_publication(doc_id)
            if err:
                out = {"error": f"get_tree: could not determine the current publication ({err}); "
                                f"pass publication=N explicitly (see list_versions)"}
                if "Access Denied" in err:
                    out["blocked"] = True
                return out
        url = f"{self.BASE}/ka/document/tree/{doc_id}/{pub}"
        data, jerr = self._json(self._request(url, accept_json=True), f"get_tree({doc_id}, publication={pub})")
        if jerr:
            return jerr
        if not isinstance(data, dict):
            return {"error": f"get_tree({doc_id}): unexpected response shape", "raw": str(data)[:200]}
        return {"publication": pub, **data}

    @staticmethod
    def _part_param(part_id, zero: str, default: str, zero_aliases=()) -> tuple:
        """Normalise a part selector -> (value for ?part_id=, None) or (None, error).

        None / "" -> default; 0 / "0" -> `zero`; "DOCUMENT" (any case); N or "N" -> "part_N";
        "part_N" as is.  `zero_aliases` are extra words meaning 0."""
        if part_id is None or (isinstance(part_id, str) and not part_id.strip()):
            return default, None
        n = None
        if isinstance(part_id, str):
            s = part_id.strip()
            if s.lower() == "document":
                return "DOCUMENT", None
            if s.lower() in zero_aliases:
                return zero, None
            if re.fullmatch(r'part_\d+', s, re.I):
                return "part_" + s.split("_", 1)[1], None
            n = MatsneAPI._as_int(s)
        else:
            n = MatsneAPI._as_int(part_id)
        if n is None or n < 0:
            return None, f"part_id must be an int, 'DOCUMENT' or 'part_N', got {part_id!r}"
        return (zero, None) if n == 0 else (f"part_{n}", None)

    def get_back_references(self, doc_id: int, part_id=0) -> list:
        """
        GET /ka/document/backReferences/{id}?part_id=X - documents that cite this document.

        part_id: 0 (default) = documents citing ANY part (distinct documents, a superset of every
        per-part list); "DOCUMENT" = documents citing the act as a whole; N or "part_N" = citing
        one part (the part numbers are the tree/page anchors `part_N`).

        Returns [{"id": int, "title": str, "group", "groupOriginal", "isExplanation", "links": [...]}]
        ([] = nobody cites it, or the id does not exist - matsne does not distinguish) or
        [{"error": str, ("blocked": True)}] on failure.
        """
        pid, perr = self._part_param(part_id, zero="0", default="0")
        if perr:
            return [{"error": f"get_back_references: {perr}"}]
        url = f"{self.BASE}/ka/document/backReferences/{doc_id}?part_id={pid}"
        data, jerr = self._json(self._request(url, accept_json=True), f"get_back_references({doc_id}, {pid})")
        if jerr:
            return [jerr]
        if not isinstance(data, list):
            return [{"error": f"get_back_references({doc_id}): unexpected response shape", "raw": str(data)[:200]}]
        out = []
        for item in data:
            if not isinstance(item, dict):
                continue
            row = dict(item)
            rid = self._as_int(row.get("id"))
            if rid is not None:
                row["id"] = rid
            for key in ("title", "group", "groupOriginal"):
                if key in row:
                    row[key] = self._norm_ws(row[key])
            out.append(row)
        return out

    def get_comments(self, doc_id: int, part_id="DOCUMENT") -> list:
        """
        GET /ka/document/comment/{id}/read?part_id=X - user comments on a document.

        part_id: "DOCUMENT" (default) = comments on the act as a whole; N or "part_N" = comments on
        one part; 0 or "index" = NOT comments but the per-part INDEX (which parts have comments:
        partId, partTitle, count, rating, lastUpdateDate, timestamp, url).

        Every comment is an UNMODERATED visitor opinion, never an official interpretation
        (`authoritative: False`).  Commenter e-mail, login and uid are NOT returned (privacy); only the
        display name (`author.fullName`) and stated interest.  `rating_votes` = number of votes.

        Returns [{"cid", "text", "html", "anchor", "created", "formattedCreate", "changed",
                  "formattedChange", "author": {"fullName", "interest"}, "rating_votes", "authoritative": False,
                  "kind": str}] or [{"error": str, ("blocked": True)}].
        """
        pid, perr = self._part_param(part_id, zero="0", default="DOCUMENT", zero_aliases=("index",))
        if perr:
            return [{"error": f"get_comments: {perr}"}]
        url = f"{self.BASE}/ka/document/comment/{doc_id}/read?part_id={pid}"
        data, jerr = self._json(self._request(url, accept_json=True), f"get_comments({doc_id}, {pid})")
        if jerr:
            return [jerr]
        if not isinstance(data, list):
            return [{"error": f"get_comments({doc_id}): unexpected response shape", "raw": str(data)[:200]}]
        out = []
        for item in data:
            if not isinstance(item, dict):
                continue
            if pid == "0":  # index mode: not comments
                row = dict(item)
                if isinstance(row.get("url"), str):
                    row["url"] = re.sub(r'/read(?=part_id=)', '/read?', row["url"])
                out.append(row)
                continue
            author = item.get("author") if isinstance(item.get("author"), dict) else {}
            votes = item.get("rating")
            row = {k: v for k, v in item.items() if k not in ("author", "rating")}
            row["author"] = {"fullName": self._norm_ws(author.get("fullName", "")),
                             "interest": self._norm_ws(author.get("interest", ""))}
            # matsne's `rating` is the list of the voters' user ids: only the count is passed on
            row["rating_votes"] = len([v for v in str(votes).split(",") if v.strip()]) if votes else 0
            row["authoritative"] = False
            row["kind"] = _COMMENT_NOTE
            out.append(row)
        return out

    def get_linked(self, doc_id: int, anchor: str = "document",
                   as_text: bool = False, max_chars: int = 0) -> dict:
        """
        GET /ka/document/linked/{id}/{anchor} - inline HTML fragment of the CURRENT text.

        CAUTION: matsne's linked numbering matches neither the tree nor the live page anchors. The
        default anchor ("document") and some part anchors return the WHOLE document (1-2 MB for a
        code); other anchors return "" or a different part than expected. For a specific article use
        get_article()/get_articles().

        Args:
            anchor: "document" (whole current text), "DOCUMENT:1;HEADER:1;" or "part_N"
            as_text: return plain text (`text`) instead of the raw HTML (`html`)
            max_chars: 0 = no limit; N > 0 = return at most N characters (`truncated`, `total_chars`)

        Returns {"html" | "text": str, "total_chars": int, "truncated": bool, "warning"?: str}
        or {"error": str, ("blocked": True)}.
        """
        mc = self._as_int(max_chars)
        if mc is None or mc < 0:
            return {"error": f"max_chars must be an integer >= 0, got {max_chars!r}"}
        anchor_s = str(anchor)
        url = f"{self.BASE}/ka/document/linked/{doc_id}/{urllib.parse.quote(anchor_s, safe=':;_-')}"
        data, jerr = self._json(self._request(url, accept_json=True), f"get_linked({doc_id}, {anchor_s!r})")
        if jerr:
            if "empty response" in jerr["error"]:
                jerr["error"] += (" - matsne answers an anchor it does not know with an empty body; its linked "
                                  "numbering does not always match the tree/page anchors: use get_article")
            return jerr
        if not isinstance(data, dict) or data.get("html") not in (None, False) and not isinstance(data.get("html"), str):
            return {"error": f"get_linked({doc_id}): unexpected response shape", "raw": str(data)[:200]}
        html = data.get("html") or ""  # matsne sends {"html": false} for some anchors
        content = self._fragment_to_text(html) if as_text else html
        total = len(content)
        out: dict = {("text" if as_text else "html"): content[:mc] if mc and total > mc else content,
                     "total_chars": total, "truncated": bool(mc and total > mc)}
        whole_by_design = anchor_s.lower().startswith("document")
        if not html.strip():
            out["warning"] = ("empty result: matsne's linked numbering does not match the live page or "
                              "tree anchors, so this anchor returned nothing - use get_article / get_articles")
        elif whole_by_design or len(html) > 300_000:
            out["warning"] = (("this anchor selects the WHOLE current document" if whole_by_design else
                               "this result is very large: matsne returned (almost) the whole document for "
                               "this anchor") +
                              f" ({len(html)} characters of HTML) - for one article use get_article / get_articles")
        return out

    def get_annotations(self, uri: str) -> dict:
        """
        GET /annotation/api/search?uri=...

        Returns annotations for a document URL.

        Args:
            uri: Document URI (e.g., "document/view/6840140")

        Returns:
            {"total": int, "rows": [...]}
        """
        url = f"{self.BASE}/annotation/api/search?uri={urllib.parse.quote(uri)}"
        raw = self._request(url, accept_json=True)
        return self._json_or_error(raw, "get_annotations")

    # ── Authenticated Endpoints (require login) ────────────────

    def add_comment(self, doc_id: int, anchor: str, text: str, title: str = "") -> dict:
        """
        POST /ka/document/comment/{id}/create — create comment (AUTH REQUIRED).

        Args:
            doc_id: Document ID
            anchor: Document anchor (e.g., "DOCUMENT:1;")
            text: Comment text
            title: Comment title (optional)

        Returns:
            {"cid": int, ...} on success
        """
        url = f"{self.BASE}/ka/document/comment/{doc_id}/create"
        data = {"anchor": anchor, "text": text}
        if title:
            data["title"] = title
        raw = self._request(url, method="POST", data=data, accept_json=True)
        return self._json_or_error(raw, "add_comment")

    def update_comment(self, comment_id: int, text: str) -> dict:
        """
        POST /ka/document/comment/{cid}/update — update comment (AUTH REQUIRED).
        """
        url = f"{self.BASE}/ka/document/comment/{comment_id}/update"
        raw = self._request(url, method="POST", data={"text": text}, accept_json=True)
        return self._json_or_error(raw, "update_comment")

    def remove_comment(self, comment_id: int) -> dict:
        """
        GET /ka/document/comment/{cid}/remove — delete comment (AUTH REQUIRED).
        """
        url = f"{self.BASE}/ka/document/comment/{comment_id}/remove"
        raw = self._request(url, accept_json=True)
        return self._json_or_error(raw, "remove_comment")

    def add_favorite(self, doc_id: int) -> dict:
        """
        POST /favorites — add document to favorites (AUTH REQUIRED).
        """
        url = f"{self.BASE}/favorites"
        raw = self._request(url, method="POST",
                           data={"documentId": doc_id, "method": "add"},
                           accept_json=True)
        return self._json_or_error(raw, "add_favorite")

    def remove_favorite(self, doc_id: int) -> dict:
        """
        POST /favorites — remove document from favorites (AUTH REQUIRED).
        """
        url = f"{self.BASE}/favorites"
        raw = self._request(url, method="POST",
                           data={"documentId": doc_id, "method": "remove"},
                           accept_json=True)
        return self._json_or_error(raw, "remove_favorite")

    def get_favorites_list(self) -> dict:
        """
        GET /favorites?method=getFavoritesList — get favorites (AUTH REQUIRED).
        """
        url = f"{self.BASE}/favorites?method=getFavoritesList"
        raw = self._request(url, accept_json=True)
        return self._json_or_error(raw, "get_favorites_list")

    # ── Voice Server ───────────────────────────────────────────

    def get_voice_url(self, text: str) -> str:
        """
        Get text-to-speech URL for short text.
        Note: Uses anti-bot protection (XZCookie + document.ZXKey).
        """
        return f"{self.VOICE_BASE}/voice?t={urllib.parse.quote(text)}"

    def get_voice_url_big(self, doc_id: int) -> str:
        """
        Get text-to-speech URL for full document.
        POST to this URL with: t=text, r=rate, docId=id, pubId=0
        """
        return f"{self.VOICE_BASE}/voice/big"

    # ── Document HTML (may be blocked by bot detection) ─────────

    def get_document_html(self, doc_id: int, publication: Optional[int] = None,
                          lang: Optional[str] = None) -> str:
        """
        GET /ka/document/view/{id}[?publication=N] — raw HTML page.

        ⚠️ INTERMITTENTLY BLOCKED by bot detection.
        Some IDs work, some return "Access Denied".
        Use as primary attempt, fall back to browser tools.

        Args:
            publication: Consolidated version index (0 = original text).
                None = current version.
            lang: 'ka' or 'en' (English translation page); default self.lang
        """
        url = f"{self.BASE}/{lang or self.lang}/document/view/{doc_id}"
        if publication is not None:
            url += f"?publication={publication}"
        html = self._auth_refetch(url, self._request(url))  # signs in first when that would help
        if publication is None and not html.startswith("ERROR"):
            self._remember_publication(doc_id, html)  # the page's script names the current publication
        return html

    @staticmethod
    def _georgia_today() -> date:
        """Today's date in Georgia (UTC+4, no DST) — independent of the machine's time zone and
        of zoneinfo/tzdata (which Windows may lack)."""
        return datetime.now(timezone(timedelta(hours=4))).date()

    @classmethod
    def _expiry_status(cls, expiry_date: str, today: Optional[date] = None) -> dict:
        """Status from matsne's "ძალის დაკარგვის თარიღი" (expiry_date, DD/MM/YYYY; empty = no expiry).

        An act whose expiry date is still in the FUTURE is in force today:
          ""              → {"status": "active", "in_force": True}
          future date     → {"status": "active_until", "in_force": True, "expires_on": "YYYY-MM-DD"}
          today or past   → {"status": "expired", "in_force": False, "expires_on": "YYYY-MM-DD"}
          unparseable     → {"status": "unknown", "in_force": None}  (never guessed)
        """
        if not (expiry_date or "").strip():
            return {"status": "active", "in_force": True}
        parsed = cls._parse_date(expiry_date)
        if not parsed:
            return {"status": "unknown", "in_force": None}
        today = today or cls._georgia_today()
        iso = parsed.date().isoformat()
        if parsed.date() > today:
            return {"status": "active_until", "in_force": True, "expires_on": iso}
        return {"status": "expired", "in_force": False, "expires_on": iso}

    def parse_document_meta(self, html: str, doc_id: int) -> DocumentMeta:
        """Parse document metadata from HTML table."""
        meta = DocumentMeta(id=doc_id, title="", url=f"{self.BASE}/ka/document/view/{doc_id}")

        # Title from <title> tag
        m = re.search(r'<title>([^<|]+)', html)
        if m:
            # keep the document's own quotation marks (\u201e\u2026\u201c in "\u201eX\u201c \u10e1\u10d0\u10e5\u10d0\u10e0\u10d7\u10d5\u10d4\u10da\u10dd\u10e1 \u10d9\u10d0\u10dc\u10dd\u10dc\u10e8\u10d8 ..."):
            # only a pair of ASCII quotes wrapping the whole title is removed
            title = html_lib.unescape(m.group(1)).strip()
            if len(title) > 1 and title[0] == '"' and title[-1] == '"':
                title = title[1:-1].strip()
            meta.title = title

        # Find metadata table
        tables = re.findall(r'<table[^>]*>(.*?)</table>', html, re.DOTALL)
        for table_html in tables:
            if "დოკუმენტის ნომერი" not in table_html:
                continue
            rows = re.findall(r'<tr>(.*?)</tr>', table_html, re.DOTALL)
            for row in rows:
                cells = re.findall(r'<td[^>]*>(.*?)</td>', row, re.DOTALL)
                if len(cells) < 2:
                    continue
                label = re.sub(r'<[^>]+>', '', cells[0]).strip()
                value = re.sub(r'<[^>]+>', '', cells[1]).strip()
                if "ძალის დაკარგვის" in label:
                    meta.expiry_date = value
                elif "ნომერი" in label:
                    meta.number = value
                elif "მიმღები" in label:
                    meta.organ = value
                elif "მიღების" in label:
                    meta.date_received = value
                elif "გამოქვეყნების" in label:
                    meta.date_published = value
                elif "ტიპი" in label:
                    meta.doc_type = value
                elif "რეგისტრაციო" in label:
                    meta.registration_code = value
            break
        meta.status = self._expiry_status(meta.expiry_date)["status"]

        # Main document text
        main = re.search(r'id="maindoc"[^>]*>(.*?)$', html, re.DOTALL)
        if main:
            text = re.sub(r'<[^>]+>', '\n', main.group(1)[:100000])
            lines = [l.strip() for l in text.split('\n') if l.strip()]
            meta.text = '\n'.join(lines[:500])

        return meta

    def _collect_anchors(self, part: dict | list, max_depth: int = 10) -> list[str]:
        """Recursively collect all anchors from a document tree part."""
        anchors = []
        if isinstance(part, dict):
            anchor = part.get("Anchor", "")
            if anchor and anchor != "DOCUMENT:1;":
                anchors.append(anchor)
            dp = part.get("DocumentPart")
            if max_depth > 0:
                anchors.extend(self._collect_anchors(dp, max_depth - 1))
        elif isinstance(part, list):
            for item in part:
                if max_depth > 0:
                    anchors.extend(self._collect_anchors(item, max_depth - 1))
        return anchors

    def get_text_via_linked(self, doc_id: int, tree: dict) -> str:
        """Get document text by fetching linked fragments for every tree anchor.

        Always available (uses API endpoint, not HTML page).
        """
        # linked/{id}/document returns the whole current text in one call
        full = self.get_linked(doc_id, "document")
        if full.get("html"):
            return self._fragment_to_text(full["html"])
        anchors = self._collect_anchors(tree)
        texts = []
        for anchor in anchors[:100]:
            linked = self.get_linked(doc_id, anchor)
            if "error" not in linked:
                html = linked.get("html", "")
                text = re.sub(r'<[^>]+>', '\n', html)
                lines = [l.strip() for l in text.split('\n') if l.strip()]
                texts.extend(lines)
        return '\n'.join(texts)

    @staticmethod
    def _slice_text(text: str, offset: int, max_chars: int) -> dict:
        """Page through a long text: [offset, offset+max_chars) cut at whitespace, never mid-word.

        Returns text, text_offset (actual start — moved back to the start of the word if
        `offset` fell inside one), text_total_chars, text_truncated, next_offset (None at end).
        Caller has validated offset/max_chars (>= 0) and offset < len(text) (or text empty).
        """
        total = len(text)
        start = offset
        while 0 < start < total and not text[start - 1].isspace() and not text[start].isspace():
            start -= 1
        end = total
        if max_chars and start + max_chars < total:
            end = start + max_chars
            if not text[end].isspace() and not text[end - 1].isspace():
                cut = max(text.rfind(' ', start, end), text.rfind('\n', start, end))
                if cut > start:
                    end = cut
            nxt = end
            while nxt < total and text[nxt].isspace():
                nxt += 1
            return {"text": text[start:end].rstrip(), "text_offset": start,
                    "text_total_chars": total, "text_truncated": True, "next_offset": nxt}
        return {"text": text[start:end], "text_offset": start, "text_total_chars": total,
                "text_truncated": False, "next_offset": None}

    def get_document(self, doc_id: int, publication: Optional[int] = None,
                     include_tree: bool = True, include_comments: bool = True,
                     include_back_references: bool = True, max_chars: int = 0,
                     offset: int = 0, include_amendments: bool = False) -> dict:
        """
        Get a document: metadata + text (+ tree, back-references, comments, amendments).

        publication: consolidated version index (see list_versions); None = current.
        The tree / back-references / comments / linked-text fallback always reflect the CURRENT
        version.  `comments` = visitor comments on the act as a whole (unmoderated opinions, no
        e-mail/uid); `back_references` = every document citing the act or any of its parts.

        Args:
            include_tree / include_comments / include_back_references: skip the (large) extras;
                a skipped extra is returned empty and its request is not made
            max_chars: 0 = whole text; N > 0 = return at most N characters starting at `offset`,
                cut at a whitespace boundary (never mid-word)
            offset: start of the returned window in the full text (>= 0; an offset beyond the
                end is an error stating the total length).  Page with the returned next_offset.
            include_amendments: also return the structured amendment list (`amendments`)
                from the view page; the text itself never contains the amendment-history list

        Uses: view page (metadata + text); the linked API as text fallback when the page is
        blocked; tree endpoint; back-references; comments.

        Returns dict with meta, text, text_offset, text_total_chars, text_truncated,
        next_offset, tree, back_references, comments, errors (every failed sub-request is
        recorded there).
        """
        for name, val in (("max_chars", max_chars), ("offset", offset)):
            if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                return {"id": doc_id, "error": f"{name} must be an integer >= 0"}
        url = f"{self.BASE}/ka/document/view/{doc_id}"
        if publication is not None:
            url += f"?publication={publication}"
        result = {
            "id": doc_id,
            "url": url,
            "publication": publication,
            "meta": {},
            "text": "",
            "tree": {},
            "back_references": [],
            "comments": [],
            "linked_docs": [],
            "errors": []
        }

        # 1. text — view page first (it also names the CURRENT publication the tree needs),
        #    linked API as the fallback
        html = self.get_document_html(doc_id, publication)
        full_text = ""
        amendments = None
        err = self._html_error(html)
        if not err and publication is None:
            self._remember_publication(doc_id, html)

        # 2. tree structure of the CURRENT publication (also the anchor list for the linked-text fallback)
        tree = {}
        if include_tree:
            tree = self._fetch_tree(doc_id, result["errors"])
            result["tree"] = tree

        if err:
            result["errors"].append(f"HTML fetch failed: {err}")
        else:
            meta = self.parse_document_meta(html, doc_id)
            exp = self._expiry_status(meta.expiry_date)
            result["meta"] = {
                "title": meta.title,
                "number": meta.number,
                "organ": meta.organ,
                "date_received": meta.date_received,
                "date_published": meta.date_published,
                "doc_type": meta.doc_type,
                "registration_code": meta.registration_code,
                "status": meta.status,
                "in_force": exp["in_force"],
                "expiry_date": meta.expiry_date,
            }
            if exp.get("expires_on"):
                result["meta"]["expires_on"] = exp["expires_on"]
            result.update(self._access_fields(html, publication))
            # Full body text, not parse_document_meta()'s 500-line preview:
            # a code like the Civil Code is ~6,500 lines and was silently cut.
            full_text = self._maindoc_text(html)
            if include_amendments:
                amendments = self._parse_amendments(html)

        if not full_text and publication is None:
            if err:
                # linked/{id}/document needs no tree; the anchors are only a secondary fallback
                if not include_tree:
                    tree = self._fetch_tree(doc_id, [])
                full_text = self.get_text_via_linked(doc_id, tree)
                if full_text:
                    result["errors"].append(
                        "text taken from the linked API (current version): title, number, status and "
                        "expiry date are NOT available in this fallback")
        if include_amendments:
            if amendments is None:
                result["errors"].append("amendments unavailable: the view page could not be fetched")
                amendments = []
            result["amendments"] = amendments

        # 3. back-references
        if include_back_references:
            refs = self.get_back_references(doc_id)
            if refs and isinstance(refs[0], dict) and "error" in refs[0]:
                result["errors"].append(f"back_references: {refs[0]['error']}")
                refs = []
            result["back_references"] = refs
        # 4. comments (real comments on the whole act, `part_id="DOCUMENT"`; unmoderated opinions)
        if include_comments:
            comments = self.get_comments(doc_id)
            if comments and isinstance(comments[0], dict) and "error" in comments[0]:
                result["errors"].append(f"comments: {comments[0]['error']}")
                comments = []
            result["comments"] = comments

        # 5. text window
        total = len(full_text)
        if offset and offset >= total:
            result["error"] = f"offset {offset} is beyond the end of the text (total {total} characters)"
            result.update(text_offset=offset, text_total_chars=total, text_truncated=False,
                          next_offset=None)
            return result
        result.update(self._slice_text(full_text, offset, max_chars))
        return result

    def _fetch_tree(self, doc_id: int, errors: list) -> dict:
        """get_tree() with a failure recorded in `errors` instead of silently dropped."""
        tree = self.get_tree(doc_id)
        if not isinstance(tree, dict) or "error" in tree:
            detail = tree.get("error", "unexpected response") if isinstance(tree, dict) else "unexpected response"
            raw = tree.get("raw", "") if isinstance(tree, dict) else ""
            if "Access Denied" in str(raw):
                detail += " (Access Denied page: bot detection, or the tree is not served for this id)"
            errors.append(f"tree: {detail}")
            return {}
        return tree

    def search_by_keyword(self, keyword: str, max_results: int = 10, only_active: bool = True) -> list[dict]:
        """
        Title keyword lookup through the suggest endpoint (fast, <= 50 candidates).

        With only_active=True (default) only documents in force (state == "active") are returned -
        repealed ones are filtered OUT before max_results is applied; only_active=False returns every
        match with its status.  Matches titles only, and the endpoint caps at 50 rows (use
        suggest_search() to see the cap / search() for paging).

        Returns [{"id": int, "title": str, "status": "active"|"expired", "url": str}] ([] = no match)
        or [{"error": str, ("blocked": True)}] on failure.
        """
        n = self._as_int(max_results)
        if n is None or n < 1:
            return [{"error": f"max_results must be an integer >= 1, got {max_results!r}"}]
        res = self._suggest(keyword)
        if "error" in res:
            return [res]
        results = []
        for s in res["results"]:
            state = s.get("state")
            if only_active and state != "active":
                continue
            results.append({
                "id": s.get("id"),
                "title": s.get("title"),
                "status": state,
                "url": f"{self.BASE}/ka/document/view/{s.get('id')}",
            })
            if len(results) >= n:
                break
        return results

    def get_document_by_type(self, doc_id: int) -> dict:
        """
        Get document and detect its type from tree structure.
        Returns document data with detected type.
        """
        doc = self.get_document(doc_id)
        tree = doc.get("tree", {})
        if tree and "Title" in tree:
            doc["detected_type"] = self._detect_doc_type(tree)
        return doc

    def _detect_doc_type(self, tree: dict) -> str:
        """Detect document type from tree structure."""
        title = tree.get("Title", "").lower()
        if "კანონი" in title:
            return "law"
        elif "ბრძანებულება" in title:
            return "decree"
        elif "დადგენილება" in title:
            return "resolution"
        elif "კოდექსი" in title:
            return "code"
        elif "ბრძანება" in title:
            return "order"
        else:
            return "other"

    # ── Legal research: versions, articles, status ─────────────

    # Core codes → matsne document id (verified live 2026-10-29).
    # Lowercase stems matched as substrings of the caller's law name; the
    # procedural codes come first so "სამოქალაქო საპროცესო კოდექსი" never
    # resolves to the Civil Code.
    CORE_LAWS = {
        "სამოქალაქო საპროცესო კოდექს": 29962,
        "სისხლის სამართლის საპროცესო კოდექს": 90034,
        "ადმინისტრაციული საპროცესო კოდექს": 16492,
        "ზოგადი ადმინისტრაციული კოდექს": 16270,
        "ადმინისტრაციულ სამართალდარღვევათა კოდექს": 28216,
        "სისხლის სამართლის კოდექს": 16426,
        "სამოქალაქო კოდექს": 31702,
        "საგადასახადო კოდექს": 1043717,
        "შრომის კოდექს": 1155567,
        "კონსტიტუცი": 30346,
        "civil procedure code": 29962,
        "criminal procedure code": 90034,
        "administrative procedure code": 16492,
        "general administrative code": 16270,
        "administrative offences code": 28216,
        "criminal code": 16426,
        "civil code": 31702,
        "tax code": 1043717,
        "labour code": 1155567,
        "labor code": 1155567,
        "constitution": 30346,
        # English abbreviations (whole-token, case-insensitive) — only the unambiguous ones, and
        # AFTER the full names so "criminal procedure code (CPC)" still resolves by its full name.
        # Not added: "TC" and "LC" (ambiguous) and Georgian abbreviations (სსკ is ambiguous).
        "crpc": 90034,
        "cpc": 29962,
        "apc": 16492,
        "gac": 16270,
    }

    BACK_REFERENCES_BASIS = (
        "number of DISTINCT documents that cite this act or any of its parts (matsne's part_id=0 listing, "
        "a superset of the whole-act list). It is not a count of citations: the same listing holds several "
        "times as many (document, part) links, and matsne's page shows a third figure (the number of "
        "references to the act as a whole). A lower bound for 'who relies on this act', not a complete "
        "list of every amending or citing act")

    @staticmethod
    def _html_error(html: str) -> str:
        """Return an error string if a view-page fetch failed or was blocked."""
        if html.startswith("ERROR"):
            return f"HTML fetch failed: {html}"
        if "Access Denied" in html[:5000]:
            # matsne answers HTTP 200 + this page for bot detection AND for ids/publications
            # that do not exist or are PRO-restricted: the cases cannot be told apart.
            return ("matsne returned an 'Access Denied' page: this may be bot detection, OR the "
                    "document id / publication does not exist, OR the document is PRO-restricted "
                    "(matsne gives the same page for all three, so they cannot be told apart)")
        return ""

    @staticmethod
    def _sup_repl(m) -> str:
        """<sup>-like element whose text is only digits → sentinel + superscript digits."""
        inner = html_lib.unescape(re.sub(r'<[^>]*>', '', m.group(1))).replace('\xa0', ' ')
        inner = re.sub(r'[\s\u200b-\u200d\ufeff]+', '', inner)  # incl. zero-width spaces
        if re.fullmatch(r'[0-9]+', inner):
            return _SUP_MARK + inner.translate(_SUPERSCRIPT)
        return m.group(0)

    @staticmethod
    def _fragment_to_text(fragment: str) -> str:
        """HTML fragment → plain text; digit-only superscripts become ¹²³ (151¹ style).

        Any <sup …> (or vertical-align:super span) whose text (inner tags and
        whitespace ignored) is only digits is converted BEFORE tags are stripped
        and whitespace collapsed, so "67" + <sup><span>1</span>\n</sup> gives
        "67¹", never "67 1" / "671".  Leading U+FFFD (indent bytes mangled by
        old publications) is stripped from every line.
        """
        # DOCX-derived matsne bodies embed <style> blocks (p.MsoNormal …);
        # stripping only tags left CSS at the top of full-document text.
        s = re.sub(r'<(script|style)\b[^>]*>.*?</\1>', ' ', fragment, flags=re.S | re.I)
        # Word "<!--[if gte mso 9]><xml>…</xml><![endif]-->" blocks are comments: their text
        # ("Normal 0 false false EN-US X-NONE …") used to leak into the article text
        s = re.sub(r'<!--.*?-->', ' ', s, flags=re.S)
        s = _SUP_TAG.sub(MatsneAPI._sup_repl, s)
        s = _SUP_SPAN.sub(MatsneAPI._sup_repl, s)
        s = re.sub(r'\s+', ' ', s)
        s = re.sub(r'<br\s*/?>|</p>|</div>|</li>|</tr>|</h\d>', '\n', s, flags=re.I)
        s = re.sub(r'<[^>]+>', '', s)
        s = html_lib.unescape(s).replace('\xa0', ' ')
        # invisible zero-width characters sit inside many article numbers ("21<ZWSP>⁴⁶") and
        # would break heading detection; they never separate two words
        s = re.sub('[​-‍⁠﻿]', '', s)
        # glue a superscript to the digit before it ("67 ¹" → "67¹"), then drop the sentinel
        s = re.sub(r'(?<=[0-9' + _SUPDIGITS + r'])[ \t]*' + _SUP_MARK, '', s)
        s = s.replace(_SUP_MARK, '')
        lines = [re.sub(r'[ \t\r]+', ' ', l).strip().lstrip('� ') for l in s.split('\n')]
        # list-item markers: "<span>ა</span>\n) text" in the DOCX-derived source → "ა ) text"
        lines = [re.sub(r'^([ა-ჰ]|\d{1,2}) \)', r'\1)', l) for l in lines]
        # …and an indexed item "ვ<sup>1</sup>) text" → "ვ ¹) text" → "ვ¹) text"
        lines = [re.sub(r'^([ა-ჰ]) ([⁰¹²³⁴⁵⁶⁷⁸⁹]+\))', r'\1\2', l) for l in lines]
        return '\n'.join(l for l in lines if l)

    @staticmethod
    def _body_html(html: str) -> str:
        """The document body of a view page: from #maindoc to the first end marker.

        The inline amendment-history list ("document-changes-bottom"), the
        attachments modals and the footer all follow the body and must never
        end up in article / document text.  A fragment without #maindoc (the
        linked/{id}/document API) is used whole.
        """
        start = html.find('id="maindoc"')
        if start >= 0:
            tag_end = html.find('>', start)
            body = html[tag_end + 1:] if tag_end >= 0 else html[start:]
        else:
            body = html
        cuts = [i for i in (body.find(m) for m in _BODY_END) if i > 0]
        return body[:min(cuts)] if cuts else body

    def _maindoc_text(self, html: str) -> str:
        """Full text of the document body (no 500-line cap, no amendment list/footer/scripts)."""
        return self._fragment_to_text(self._body_html(html))

    @staticmethod
    def _article_key(article) -> str:
        """Normalize an article number: 361 → "361", 1507¹ / "1507^1" → "1507^1"."""
        m = re.match(r'\s*(\d+)\s*(?:([⁰¹²³⁴⁵⁶⁷⁸⁹]+)|\^\s*(\d+))?', str(article))
        if not m:
            return ""
        sup = (m.group(2) or "").translate(_UNSUPERSCRIPT) or m.group(3) or ""
        return m.group(1) + (f"^{sup}" if sup else "")

    @staticmethod
    def _parse_date(value: str) -> Optional[datetime]:
        """Parse DD/MM/YYYY or YYYY-MM-DD."""
        for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d.%m.%Y"):
            try:
                return datetime.strptime(value.strip(), fmt)
            except ValueError:
                continue
        return None

    @staticmethod
    def _core_law_match(stem: str, low: str) -> bool:
        """Whole-word match for English stems; Georgian stems tolerate case endings.

        A plain substring check made "Law on the Constitutional Court" resolve to
        the Constitution (both contain "constitution"/"კონსტიტუცი"), silently
        returning articles of the wrong act.
        """
        if stem.isascii():
            return re.search(rf"(?<![a-z]){re.escape(stem)}(?![a-z])", low) is not None
        if stem == "კონსტიტუცი":
            # allow კონსტიტუცია/კონსტიტუციის, but not კონსტიტუციური/საკონსტიტუციო
            return re.search(r"კონსტიტუცი(?!ო|უ)", low) is not None
        return stem in low

    def resolve_law(self, law: str) -> dict:
        """
        Resolve a law name (Georgian or English, any grammatical case) or a
        numeric id to a matsne document id.

        Core codes resolve from CORE_LAWS without a request; anything else goes
        through suggest(), preferring active documents with an exact title.

        Returns:
            {"doc_id": int, "title": str, "resolved_by": "id"|"core_table"|"suggest"}
        """
        law = (law or "").strip()
        if not law:
            return {"error": "Provide a law name or doc_id"}
        if law.isdigit():
            return {"doc_id": int(law), "title": "", "resolved_by": "id"}
        low = law.lower()
        for stem, doc_id in self.CORE_LAWS.items():
            if self._core_law_match(stem, low):
                found = {"doc_id": doc_id, "title": stem, "resolved_by": "core_table"}
                if stem == "cpc":  # criminal-law readers use "CPC" for the Criminal Procedure Code
                    found["note"] = ("'CPC' resolved as the CIVIL Procedure Code; use 'CrPC' or "
                                     "'criminal procedure code' for the Criminal Procedure Code")
                return found
        hits = [s for s in self.suggest(law) if "error" not in s]
        if not hits:
            return {"error": f"No matsne document matches '{law}'"}
        norm = lambda t: re.sub(r'\s+', ' ', t).strip().lower()
        exact = [s for s in hits if norm(s.get("title", "")) in (low, f"საქართველოს {low}")]
        active = [s for s in (exact or hits) if s.get("state") == "active"]
        best = (active or exact or hits)[0]
        return {"doc_id": int(best["id"]), "title": best.get("title", ""),
                "status": best.get("state", ""), "resolved_by": "suggest"}

    def _parse_versions(self, html: str, doc_id: int) -> list[dict]:
        """Consolidated versions from the view page sidebar, oldest first."""
        versions, seen = [], set()
        pattern = r'href="/\w+/document/view/%d\?publication=(\d+)"[^>]*>\s*(\d{2}/\d{2}/\d{4})\s*<' % doc_id
        for pub, date in re.findall(pattern, html):
            if pub in seen:
                continue
            seen.add(pub)
            versions.append({
                "publication": int(pub),
                "date": date,
                "url": f"{self.BASE}/ka/document/view/{doc_id}?publication={pub}",
            })
        versions.sort(key=lambda v: v["publication"])
        return versions

    def _parse_amendments(self, html: str) -> list[dict]:
        """Amending acts from the "დოკუმენტის ცვლილებები" modal, newest first."""
        i = html.find('id="changesModal"')
        if i < 0:
            return []
        nxt = re.search(r'class="modal[ "]', html[i + 30:])  # next modal, not modal-dialog
        modal = html[i:i + 30 + nxt.start()] if nxt else html[i:]
        amendments = []
        for m in re.finditer(r'<a href="/\w+/document/view/(\d+)"\s+class="row list-group-item">(.*?)</a>',
                             modal, re.S):
            block = m.group(2)
            field_of = lambda label: (re.search(label + r'\s*:\s*([^<]+)<', block) or [None, ""])[1].strip()
            index = re.search(r'col-md-1">\s*(\d+)', block)
            title = re.search(r'col-md-12">(.*?)</div>', block, re.S)
            amendments.append({
                "publication": int(index.group(1)) if index else None,
                "amending_doc_id": int(m.group(1)),
                "date_received": field_of("მიღების თარიღი"),
                "date_published": field_of("გამოქ. თარიღი"),
                "number": field_of("დოკუმენტის ნომერი"),
                "title": self._fragment_to_text(title.group(1)) if title else "",
                "url": f"{self.BASE}/ka/document/view/{m.group(1)}",
            })
        return amendments

    def list_versions(self, doc_id: int) -> dict:
        """
        All consolidated versions (რედაქციები) of a document + the amending acts.

        Each version is reachable via ?publication=N (0 = original text). The
        version date is matsne's consolidation date; individual amendments may
        have their own entry-into-force / transitional rules — check the
        amending act when the exact date matters.

        Returns:
            {"doc_id", "title", "status", "expiry_date", "versions": [{publication, date, url}],
             "amendments": [{publication, amending_doc_id, date_received, date_published, number, title, url}]}
        """
        html = self.get_document_html(doc_id)
        err = self._html_error(html)
        if err:
            return {"doc_id": doc_id, "error": err}
        meta = self.parse_document_meta(html, doc_id)
        return {
            "doc_id": doc_id,
            "title": meta.title,
            "status": meta.status,
            "expiry_date": meta.expiry_date,
            "versions": self._parse_versions(html, doc_id),
            "amendments": self._parse_amendments(html),
            **self._access_fields(html),
        }

    def version_for_date(self, doc_id: int, as_of_date: str) -> dict:
        """
        Pick the consolidated version in force on a date (DD/MM/YYYY or YYYY-MM-DD):
        the latest version whose consolidation date is on or before it.
        """
        target = self._parse_date(as_of_date)
        if not target:
            return {"error": f"Unrecognized date '{as_of_date}' — use DD/MM/YYYY or YYYY-MM-DD"}
        data = self.list_versions(doc_id)
        if "error" in data:
            return data
        if not data["versions"]:
            return {"error": "No consolidated versions listed for this document", "doc_id": doc_id}
        eligible = [v for v in data["versions"] if self._parse_date(v["date"]) <= target]
        if not eligible:
            return {"error": f"{as_of_date} precedes the first published version "
                             f"({data['versions'][0]['date']})", "doc_id": doc_id}
        picked = dict(max(eligible, key=lambda v: v["publication"]))
        picked["amendment"] = next((a for a in data["amendments"]
                                    if a["publication"] == picked["publication"]), None)
        picked["caveat"] = ("Version date = adoption date of the amending act, not its entry "
                            "into force. If the facts fall near this date, read the amending "
                            "act's final provisions and compare with the previous version.")
        return picked

    def _split_articles(self, html: str) -> list[dict]:
        """
        Split a view page into articles: [{key, label, anchor, text}].

        An article starts at a heading paragraph `<p class="muxlixml">` or at an
        `<a name="part_N">` anchor whose label starts with "მუხლი"/"Article" (anchors
        are not unique: a run of repealed articles can share one part id, and some
        headings carry no anchor at all).  It ends at the next article heading, the
        next structural heading block (წიგნი/კარი/თავი … `<p class="karixml">`), the
        next anchor with a different part id, or the end of the document body — the
        amendment-history list, attachments and footer that follow the body are NOT
        part of the last article.
        Without any such markup (English translations) the plain text is split on
        "მუხლი N." / "Article N –" heading lines, ending an article at an English
        "Chapter Two"-style line.
        """
        body = self._body_html(html)
        heads = [m.start() for m in _STRUCT_HEAD.finditer(body)]
        anchors = list(re.finditer(r'<a[^>]*\bname="(part_\d+)"[^>]*>(.*?)</a>', body, re.S))

        # 1. candidate article starts: (start, end_of_heading_element, anchor_id, label)
        cands, blocks = [], []
        classed = {m.start() for m in _ART_BLOCK.finditer(body)}
        for st in sorted(classed | {m.start() for m in _HEAD_P.finditer(body)}):
            ends = [i for i in (body.find(t, st) for t in ('</p>', '</div>', '</td>')) if i >= 0]
            p_end = min(ends) if ends else len(body)
            label = self._fragment_to_text(body[st:p_end]).split('\n', 1)[0]
            if not re.match(_ARTICLE_HEAD_LOOSE if st in classed else _ARTICLE_HEAD_STRICT, label):
                continue
            own = re.search(r'\bname="(part_\d+)"', body[st:p_end])
            cands.append((st, p_end, own.group(1) if own else "", label))
            blocks.append((st, p_end))
        prev_anchor = ""
        for m in anchors:
            if any(lo <= m.start() < hi for lo, hi in blocks):
                continue  # already taken as part of a muxlixml heading
            label = self._fragment_to_text(m.group(2))
            if not re.match(_ARTICLE_HEAD_LOOSE, label):
                continue
            if m.group(1) == prev_anchor:
                continue
            prev_anchor = m.group(1)
            cands.append((m.start(), m.end(), m.group(1), label))
        cands.sort(key=lambda c: c[0])

        def first_after(positions: list[int], lo: int, hi: int) -> int:
            i = bisect.bisect_right(positions, lo)
            return positions[i] if i < len(positions) and positions[i] < hi else hi

        articles = []
        for i, (start, head_end, anchor, label) in enumerate(cands):
            end = cands[i + 1][0] if i + 1 < len(cands) else len(body)
            end = first_after(heads, start, end)
            other = [a.start() for a in anchors if a.group(1) != anchor and a.start() >= head_end]
            end = first_after(other, head_end - 1, end)
            am = re.match(_ARTICLE_HEAD_LOOSE, label)
            articles.append({
                "key": self._article_key(am.group(1) + am.group(2)),
                "label": label,
                "anchor": anchor,
                "text": self._fragment_to_text(body[start:end]),
            })
        if articles:
            return articles

        text = self._fragment_to_text(body)
        found = list(re.finditer(r'(?m)^' + _ARTICLE_HEAD, text))
        for i, am in enumerate(found):
            end = found[i + 1].start() if i + 1 < len(found) else len(text)
            lines = text[am.start():end].strip().split('\n')
            for j, line in enumerate(lines[1:], 1):  # English: "Chapter Two" ends the article
                if _EN_HEAD_LINE.match(line):
                    lines = lines[:j]
                    break
            articles.append({
                "key": self._article_key(am.group(1) + am.group(2)),
                "label": lines[0],
                "anchor": "",
                "text": '\n'.join(lines),
            })
        return articles

    @staticmethod
    def _key_label(key: str) -> str:
        """"67^1" → "67¹" (display form of an article key)."""
        num, _, sup = key.partition("^")
        return num + sup.translate(_SUPERSCRIPT)

    @staticmethod
    def _part_key(part) -> Optional[tuple]:
        """Normalise a part reference: 2, "2", "2¹", "2^1" → (2, "") / (2, "1"); None if invalid."""
        if isinstance(part, bool):
            return None
        if isinstance(part, int):
            return (part, "") if part > 0 else None
        m = re.fullmatch(r'\s*(\d+)\s*(?:([⁰¹²³⁴⁵⁶⁷⁸⁹]+)|\^\s*(\d+))?\s*\.?\s*', str(part))
        if not m or int(m.group(1)) <= 0:
            return None
        return int(m.group(1)), (m.group(2) or "").translate(_UNSUPERSCRIPT) or (m.group(3) or "")

    @staticmethod
    def _is_amendment_note(line: str) -> bool:
        """An amending-act footnote line ("საქართველოს 2011 წლის 1 ივლისის კანონი №4975 …")."""
        return bool(_NOTE_RE.match(line) or _NOTE_NUM_RE.match(line))

    @classmethod
    def _article_notes(cls, text: str) -> list[str]:
        """Amending-act footnote lines of an article, in order (text itself is untouched)."""
        return [l for l in text.split('\n')[1:] if cls._is_amendment_note(l)]

    @classmethod
    def _part_labels(cls, text: str) -> list[str]:
        """Labels of the numbered parts of an article: ["1", "2", "2¹", "3"]."""
        out = []
        for line in text.split('\n')[1:]:
            if cls._is_amendment_note(line):
                continue
            num = _PART_RE.match(line)
            if num:
                out.append(num.group(1) + num.group(2))
        return out

    @classmethod
    def _extract_part(cls, text: str, part) -> str:
        """Pull a numbered part ("2. ...", "2¹. ...") out of an article text, with its sub-points.

        `part` is an int or a string ("2", "2¹", "2^1"); the match is exact, so part 2
        never swallows part 2¹.  Amending-act footnote lines are not part of any part
        (see _article_notes).  Returns "" when the part does not exist.
        """
        want = cls._part_key(part)
        if want is None:
            return ""
        out = []
        for line in text.split('\n')[1:]:  # skip the "მუხლი N." heading
            if cls._is_amendment_note(line):
                continue
            num = _PART_RE.match(line)
            if num:
                if out:
                    break
                if (int(num.group(1)), num.group(2).translate(_UNSUPERSCRIPT)) == want:
                    out.append(line)
            elif out:
                out.append(line)
        return '\n'.join(out)

    @staticmethod
    def _group_articles(arts: list[dict]) -> tuple[list[str], dict, dict]:
        """(keys in document order, primary article per key, other blocks per key).

        The current-version page shows an amendment that is not yet in force right after the
        article it changes, as a SECOND block with the same number whose heading is bracketed
        ("[მუხლი 657. … (ამოქმედდეს 2027 წლის 1 ივნისიდან)]").  The primary block is the first
        one that is not bracketed (else the first); the rest are returned, never dropped.
        """
        order, groups = [], {}
        for a in arts:
            if a["key"] not in groups:
                groups[a["key"]] = []
                order.append(a["key"])
            groups[a["key"]].append(a)
        primary, others = {}, {}
        for k, items in groups.items():
            main = next((a for a in items if not a["label"].lstrip().startswith("[")), items[0])
            primary[k] = main
            others[k] = [a for a in items if a is not main]
        return order, primary, others

    _FFFD_WARNING = ("The text contains U+FFFD replacement characters: matsne's own page has mangled "
                     "characters here (typically a lost dash or quotation mark in older publications). "
                     "Verify the exact wording against the official PDF before quoting.")

    @staticmethod
    def _alternates_info(key: str, others: list[dict]) -> dict:
        """Extra result fields describing the other same-numbered blocks ({} when none)."""
        if not others:
            return {}
        return {
            "other_matches": len(others),
            "other_matches_detail": [{"heading": o["label"], "text": o["text"],
                                      "amendment_notes": MatsneAPI._article_notes(o["text"])}
                                     for o in others],
            "warning": (f"The page holds {len(others)} more block(s) numbered {key}. A bracketed "
                        f"heading ('[მუხლი …') is an amendment that matsne shows ahead of its entry "
                        f"into force (its heading usually says 'ამოქმედდეს <date>'): it is not in "
                        f"force until that date. Read other_matches_detail before relying on `text`."),
        }

    def _active_version(self, html: str) -> dict:
        m = re.search(r'publication=(\d+)"\s*class="active list-group-item">\s*(\d{2}/\d{2}/\d{4})', html)
        return {"publication": int(m.group(1)), "date": m.group(2)} if m else {}

    def _load_articles(self, doc_id: int, law: str, publication: Optional[int],
                       as_of_date: str, lang: str) -> tuple[dict, list]:
        """Fetch a view page and split it into articles (shared by get_article / list_articles /
        get_articles).  Returns (info, articles); `info` carries "error" on failure.

        info: doc_id, publication, version_date, title, status, source, page_url (+ lang /
        as_of_date extras).  Falls back to the linked API (current Georgian text only) when the
        view page is blocked.
        """
        if lang not in _LANGS:
            return {"error": f"Unsupported lang '{lang}': use 'ka' (official) or 'en' (translation)"}, []
        law_note = {}
        if not doc_id:
            resolved = self.resolve_law(law)
            if "error" in resolved:
                return resolved, []
            doc_id = resolved["doc_id"]
            law_note = {"law_resolved_as": resolved.get("title") or str(doc_id)}
            if resolved.get("note"):
                law_note["law_note"] = resolved["note"]
        picked = {}
        if as_of_date:
            picked = self.version_for_date(doc_id, as_of_date)
            if "error" in picked:
                return picked, []
            publication = picked["publication"]

        info = {"doc_id": doc_id, "publication": publication, "version_date": "", "title": "",
                "source": "view_page", **law_note}
        if picked:
            info.update(as_of_date=as_of_date, amendment=picked["amendment"], caveat=picked["caveat"])
        html = self.get_document_html(doc_id, publication, lang=lang)
        err = self._html_error(html)
        if not err:
            meta = self.parse_document_meta(html, doc_id)
            active = self._active_version(html)
            info["title"] = meta.title
            info["status"] = meta.status
            info["publication"] = active.get("publication", publication)
            info["version_date"] = active.get("date", "")
            info.update(self._access_fields(html, publication))
            if lang == "en":
                info["lang"] = "en"
                # the download needs the real publication number — /0/ returns "Access Denied"
                if info["publication"]:
                    info["pdf_url"] = (f"{self.BASE}/en/document/download/{doc_id}/"
                                       f"{info['publication']}/en/pdf")
                info["translation_caveat"] = ("Unofficial English translation — the Georgian text is the "
                                              "only authentic one and the translation may lag behind it.")
        elif publication is None and lang != "en":
            # View page blocked — linked/{id}/document returns the whole current
            # text through the API, which bot detection doesn't cover.
            linked = self.get_linked(doc_id, "document")
            html = linked.get("html", "")
            if not html:
                return {**info, "error": f"{err}; linked fallback: {linked.get('error', 'empty')}"}, []
            info["source"] = "linked_api"
            info["authenticated"] = self.authenticated
            info["consolidation_note"] = (
                "text taken from matsne's linked API because the view page was unavailable: for a law "
                "or code this is the current consolidated text, but for a SUBORDINATE act (order, "
                "resolution) the linked API returns the ORIGINAL text unless the server is signed in "
                "with a subscription (see `authenticated`) - check matsne_list_versions "
                "(`paywalled`, amendments) before relying on it")
        else:
            return {**info, "error": err}, []

        arts = self._split_articles(html)
        if not arts:
            if lang == "en" and not re.search(r'\bArticle\s+\d', html):
                return {**info, "error": "No English translation of this document on matsne"}, []
            return {**info, "error": (
                "No articles could be parsed from this page: the document has no 'მუხლი N' article "
                "structure, or it uses a page layout this parser does not support. Read the plain "
                "text with matsne_get_document (doc_id, publication) instead.")}, []
        query = f"?publication={info['publication']}" if info["publication"] is not None else ""
        info["page_url"] = f"{self.BASE}/{lang}/document/view/{doc_id}{query}"
        return info, arts

    def get_article(self, article: str, law: str = "", doc_id: int = 0,
                    part: Optional[int | str] = None, publication: Optional[int] = None,
                    as_of_date: str = "", lang: str = "ka") -> dict:
        """
        Get one article by human citation — e.g. article="361", law="სამოქალაქო კოდექსი".

        Args:
            article: Article number; superscript articles as "1507¹" or "1507^1"
            law: Law name (Georgian/English, any case) — ignored if doc_id given
            doc_id: Matsne document id
            part: Optional numbered part (ნაწილი) to extract: 2, "2", "2¹" or "2^1"
                (exact match — part 2 never contains part 2¹)
            publication: Consolidated version index (0 = original); None = current
            as_of_date: Return the version in force on this date (DD/MM/YYYY or
                YYYY-MM-DD); overrides `publication`
            lang: 'ka' (official) or 'en' (matsne's English translation, when one
                exists — unofficial and may lag the Georgian text); anything else is an error

        Returns:
            {"doc_id", "title", "article", "heading", "text", "amendment_notes",
             "part_text"?, "publication", "version_date", "url", "source"}
            `amendment_notes` = the amending-act footnote lines found in the article
            (they stay in `text`, but are never inside `part_text`).
        """
        if lang not in _LANGS:
            return {"error": f"Unsupported lang '{lang}': use 'ka' (official) or 'en' (translation)"}
        key = self._article_key(article)
        if not key:
            return {"error": f"Unrecognized article number '{article}'"}
        want = None
        if part is not None:
            want = self._part_key(part)
            if want is None:
                return {"error": f"Invalid part '{part}': use a positive number such as 2, '2¹' or '2^1'"}

        info, arts = self._load_articles(doc_id, law, publication, as_of_date, lang)
        if "error" in info:
            return {"article": key, **info}
        result = {"doc_id": info["doc_id"], "article": key, "publication": info["publication"],
                  "version_date": info["version_date"], "title": info["title"], "heading": "",
                  "text": "", "url": "", "source": info["source"]}
        for k, v in info.items():
            if k not in result and k != "page_url":
                result[k] = v
        _, primary, others = self._group_articles(arts)
        if key not in primary:
            return {**result, "error": f"Article {key} not found in this version"}
        art = primary[key]
        result.update(heading=art["label"], text=art["text"],
                      amendment_notes=self._article_notes(art["text"]))
        result.update(self._alternates_info(key, others[key]))
        if "�" in art["text"]:
            result["warning"] = (result.get("warning", "") + " " + self._FFFD_WARNING).strip()
        anchor = art["anchor"]

        if want is not None:
            result["part"] = part if isinstance(part, int) and not isinstance(part, bool) \
                else f"{want[0]}{want[1].translate(_SUPERSCRIPT)}"
            result["part_text"] = self._extract_part(result["text"], part)
            if not result["part_text"]:
                labels = self._part_labels(result["text"])
                shown = f"{want[0]}{want[1].translate(_SUPERSCRIPT)}"
                if not labels:
                    result["part_error"] = (f"Article {key} has no numbered parts (single unnumbered text); "
                                            f"omit `part` to read it")
                else:
                    result["part_error"] = (f"Part {shown} not found in article {key}; "
                                            f"available parts: {', '.join(labels)}")
        result["url"] = f"{info['page_url']}#{anchor}" if anchor else info["page_url"]
        return result

    def list_articles(self, doc_id: int = 0, law: str = "", publication: Optional[int] = None,
                      as_of_date: str = "", lang: str = "ka") -> dict:
        """
        Table of contents of a law: every article key + heading, parsed exactly like get_article
        (so every listed key can be fetched with get_article / get_articles).  Use it to find a
        superscript article ("580^1") or the range of a chapter instead of guessing keys.

        Returns:
            {"doc_id", "title", "publication", "version_date", "url", "count",
             "articles": [{"key": "67^1", "label": "67¹", "heading", "chars"}]}
            Repeated keys (rare: an article number used twice) are listed once and named in
            "duplicate_keys"; get_article returns the first.
        """
        info, arts = self._load_articles(doc_id, law, publication, as_of_date, lang)
        if "error" in info:
            return info
        order, primary, others = self._group_articles(arts)
        listing = []
        for k in order:
            entry = {"key": k, "label": self._key_label(k), "heading": primary[k]["label"],
                     "chars": len(primary[k]["text"])}
            if others[k]:
                entry["other_matches"] = len(others[k])
            listing.append(entry)
        result = {k: v for k, v in info.items() if k != "page_url"}
        result.update(url=info["page_url"], count=len(listing), articles=listing)
        pending = [k for k in order if others[k]]
        if pending:
            result["keys_with_other_matches"] = pending
            result["note"] = ("keys_with_other_matches: the page holds a second, bracketed block for "
                              "these numbers (an amendment shown ahead of its entry into force); "
                              "get_article returns it as other_matches_detail")
        return result

    _KEY_TOKEN = r'\d+\s*(?:\^\s*\d+|[⁰¹²³⁴⁵⁶⁷⁸⁹]+)?'

    def _parse_article_spec(self, spec) -> tuple[list, str]:
        """["361", "1507^1", "10-12"] or "361-365, 400" → ([("key", k) | ("range", a, b)], error)."""
        if isinstance(spec, (str, int)) and not isinstance(spec, bool):
            items = re.split(r'[,;\n]+', str(spec))
        elif isinstance(spec, (list, tuple)):
            items = [str(x) for x in spec]
        else:
            return [], "articles must be a list of keys or a range string like '361-365'"
        out = []
        for raw in items:
            raw = raw.strip()
            if not raw:
                continue
            rng = re.fullmatch(rf'({self._KEY_TOKEN})\s*[-–—]\s*({self._KEY_TOKEN})', raw)
            if rng:
                a, b = self._article_key(rng.group(1)), self._article_key(rng.group(2))
                out.append(("range", a, b))
                continue
            key = self._article_key(raw)
            if not key:
                return [], f"Unrecognized article number '{raw}'"
            out.append(("key", key))
        if not out:
            return [], "articles is empty"
        return out, ""

    def get_articles(self, articles, law: str = "", doc_id: int = 0,
                     publication: Optional[int] = None, as_of_date: str = "",
                     lang: str = "ka") -> dict:
        """
        Several articles of one law in ONE page fetch.

        Args:
            articles: list of keys (["361", "1507^1"]) or a range string "361-365" (inclusive,
                by document order between the two keys — superscript articles in between
                included); items of a list may themselves be ranges.  Max 30 articles per call.
            law / doc_id / publication / as_of_date / lang: as in get_article

        Returns:
            {"doc_id", "title", "publication", "version_date", "url", "source", "count",
             "articles": [{"article", "label", "heading", "text", "amendment_notes", "url",
             "publication", "version_date"}], "missing": [keys not found]}
        """
        if lang not in _LANGS:
            return {"error": f"Unsupported lang '{lang}': use 'ka' (official) or 'en' (translation)"}
        spec, err = self._parse_article_spec(articles)
        if err:
            return {"error": err}
        explicit = sum(1 for s in spec if s[0] == "key")
        if explicit > MAX_ARTICLES_PER_CALL and explicit == len(spec):
            return {"error": f"{explicit} articles requested; at most {MAX_ARTICLES_PER_CALL} per call"}
        info, arts = self._load_articles(doc_id, law, publication, as_of_date, lang)
        if "error" in info:
            return info
        order, first, others = self._group_articles(arts)
        wanted, missing = [], []

        def add(k):
            if k not in wanted:
                wanted.append(k)

        for s in spec:
            if s[0] == "key":
                add(s[1])
                continue
            _, a, b = s
            bad = [k for k in (a, b) if k not in first]
            if bad:
                return {**info, "error": (f"Range {a}-{b}: article {' and '.join(bad)} not found in this "
                                          f"version (see matsne_list_articles for the keys that exist)")}
            ia, ib = order.index(a), order.index(b)
            if ia > ib:
                return {**info, "error": f"Range {a}-{b}: {a} comes after {b} in this document"}
            for k in order[ia:ib + 1]:
                add(k)
        if len(wanted) > MAX_ARTICLES_PER_CALL:
            return {**info, "error": (f"The selection expands to {len(wanted)} articles; at most "
                                      f"{MAX_ARTICLES_PER_CALL} per call — split it into smaller ranges")}
        out = []
        for k in wanted:
            a = first.get(k)
            if not a:
                missing.append(k)
                continue
            out.append({"article": k, "label": self._key_label(k), "heading": a["label"],
                        "text": a["text"], "amendment_notes": self._article_notes(a["text"]),
                        "url": f"{info['page_url']}#{a['anchor']}" if a["anchor"] else info["page_url"],
                        "publication": info["publication"], "version_date": info["version_date"],
                        **self._alternates_info(k, others[k])})
            if "�" in a["text"]:
                out[-1]["warning"] = (out[-1].get("warning", "") + " " + self._FFFD_WARNING).strip()
        result = {k: v for k, v in info.items() if k != "page_url"}
        result.update(url=info["page_url"], count=len(out), articles=out, missing=missing)
        return result

    def get_full_text(self, doc_id: int, publication: Optional[int] = None) -> dict:
        """
        Complete plain text of a document (no 500-line cap, unlike get_document).

        View page first (any version); for the current version falls back to
        linked/{id}/document, which bot detection doesn't cover.

        Returns:
            {"doc_id", "publication", "text", "source": "view_page"|"linked_api"}
        """
        html = self.get_document_html(doc_id, publication)
        err = self._html_error(html)
        if not err:
            text = self._maindoc_text(html)
            return {"doc_id": doc_id, "publication": publication, "text": text, "source": "view_page",
                    **self._access_fields(html, publication)}
        if publication is not None:
            return {"doc_id": doc_id, "publication": publication, "error": err}
        linked = self.get_linked(doc_id, "document")
        if not linked.get("html"):
            return {"doc_id": doc_id, "error": f"{err}; linked fallback: {linked.get('error', 'empty')}"}
        return {"doc_id": doc_id, "publication": None,
                "text": self._fragment_to_text(linked["html"]), "source": "linked_api"}

    def compare_versions(self, doc_id: int, from_publication: int,
                         to_publication: Optional[int] = None, article: str = "",
                         max_articles: int = 30) -> dict:
        """
        Diff two consolidated versions, article by article.

        Args:
            from_publication: Older version index
            to_publication: Newer version index (None = current)
            article: Limit the diff to one article (an unparseable value is an error)
            max_articles: Cap on the number of articles whose unified diff is returned in
                `diffs` (>= 0; 0 = no cap).  The key lists are always complete.

        Returns:
            {"doc_id", "from": {...}, "to": {...},
             "added": [all keys], "removed": [all keys], "modified": [all keys],
             "modified_count": int,
             "diffs": [{"article", "heading", "diff"}] (first max_articles modified articles,
                      in article order), "diffs_shown", "diffs_omitted", "truncated": bool}
            Keys are article keys ("1145", "580^1"); fetch any of them with get_article.
        """
        if isinstance(max_articles, bool) or not isinstance(max_articles, int) or max_articles < 0:
            return {"doc_id": doc_id, "error": "max_articles must be an integer >= 0 (0 = no cap)"}
        key = ""
        if article and str(article).strip():
            key = self._article_key(article)
            if not key:
                return {"doc_id": doc_id, "error": f"Unrecognized article number '{article}'"}
        pages = {}
        for name, pub in (("from", from_publication), ("to", to_publication)):
            html = self.get_document_html(doc_id, pub)
            err = self._html_error(html)
            if err:
                return {"doc_id": doc_id, "error": f"{name} version: {err}"}
            access = self._access_fields(html, pub)
            if access.get("paywalled"):
                # matsne answers EVERY ?publication=N of a paid act with the original text: a diff
                # of two such pages would falsely say "nothing changed"
                return {"doc_id": doc_id, "error_code": "paywalled", **access,
                        "error": (f"{name} version: matsne did not serve this consolidated version (paid "
                                  f"access) - the versions cannot be compared. Use matsne_law_changes, "
                                  f"which returns the amending acts instead.")}
            _, arts, _ = self._group_articles(self._split_articles(html))
            if not arts:
                return {"doc_id": doc_id, "error": (
                    f"{name} version: no articles could be parsed from this page (unsupported "
                    f"layout or a document without 'მუხლი' articles); cannot compare")}
            pages[name] = (self._active_version(html), arts)
        (from_v, old), (to_v, new) = pages["from"], pages["to"]
        keys = [key] if key else sorted(set(old) | set(new),
                                        key=lambda k: [int(x) for x in k.split("^")])
        result = {"doc_id": doc_id, "from": from_v, "to": to_v, "authenticated": self.authenticated,
                  "added": [], "removed": [], "modified": [], "modified_count": 0,
                  "diffs": [], "diffs_shown": 0, "diffs_omitted": 0, "truncated": False}
        for k in keys:
            if k not in old and k not in new:
                continue
            if k not in old:
                result["added"].append(k)
            elif k not in new:
                result["removed"].append(k)
            elif old[k]["text"] != new[k]["text"]:
                result["modified"].append(k)
                if not max_articles or len(result["diffs"]) < max_articles:
                    diff = difflib.unified_diff(old[k]["text"].split('\n'), new[k]["text"].split('\n'),
                                                lineterm="", n=1)
                    result["diffs"].append({"article": k, "heading": new[k]["label"],
                                            "diff": '\n'.join(list(diff)[2:])})
        result["modified_count"] = len(result["modified"])
        result["diffs_shown"] = len(result["diffs"])
        result["diffs_omitted"] = result["modified_count"] - result["diffs_shown"]
        result["truncated"] = result["diffs_omitted"] > 0
        if key and key not in old and key not in new:
            result["error"] = f"Article {key} not found in either version"
        return result

    CHANGES_CAVEAT = ("Version dates are the ADOPTION dates of the amending acts, not their entry into "
                      "force: an amendment may take effect later (or in stages) - read the final / "
                      "transitional provisions of the amending act when the exact date matters.")

    @staticmethod
    def _cap(text: str, max_chars: int) -> tuple:
        """(text cut at a line/word boundary, truncated?) - max_chars 0 = no cap."""
        if not max_chars or len(text) <= max_chars:
            return text, False
        cut = text[:max_chars]
        edge = max(cut.rfind("\n"), cut.rfind(" "))
        return (cut[:edge] if edge > max_chars // 2 else cut).rstrip(), True

    def changes(self, doc_id: int = 0, law: str = "", from_date: str = "", to_date: str = "",
                from_publication: Optional[int] = None, to_publication: Optional[int] = None,
                article: str = "", max_articles: int = 20, max_chars: int = 4000,
                max_amending_acts: int = 5) -> dict:
        """
        "This act was amended - what changed?" in ONE call.

        Picks two consolidated versions (by publication index or by date; default = the latest
        amendment: previous version -> current) and returns
          * `amending_acts`: the acts adopted in between (number, dates, title, url),
          * `mode: "article_diff"`: for every changed article its change type, a unified diff,
            the NEW consolidated text (`text`) and `amended_by` (the amendment footnotes that are
            new in it) - so nobody has to read the amending acts and apply them by hand;
          * `mode: "amending_acts_only"`: when matsne does not serve the consolidated versions
            (paid access to a subordinate act, no / insufficient subscription) the TEXT of the
            amending acts themselves (they are free to read), newest `max_amending_acts`, each
            capped at `max_chars` - plus `access_warning`;
          * `mode: "text_diff"`: a document without 'მუხლი' articles - one unified diff of the body.

        Args:
            doc_id / law: the act (law = name or abbreviation, resolved like get_article)
            from_date / to_date: DD/MM/YYYY or YYYY-MM-DD.  The state of the text ON from_date is
                compared with the state ON to_date (default: now), so an amendment adopted on
                from_date itself is part of the baseline.  A from_date before the first version
                uses the original text.
            from_publication / to_publication: version indexes from list_versions (override dates)
            article: limit an article diff to one article
            max_articles: cap on detailed article entries (key lists are always complete; 0 = all)
            max_chars: cap per article text / per diff / per amending-act text (0 = no cap)
            max_amending_acts: how many amending-act texts to fetch in amending_acts_only mode

        Returns {"doc_id", "title", "status", "url", "authenticated", "from", "to", "mode",
                 "summary", "amending_acts", "amending_acts_count", "caveat", ...} or {"error"}.
        """
        for name, val in (("max_articles", max_articles), ("max_chars", max_chars),
                          ("max_amending_acts", max_amending_acts)):
            if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                return {"error": f"{name} must be an integer >= 0"}
        key = ""
        if article and str(article).strip():
            key = self._article_key(article)
            if not key:
                return {"error": f"Unrecognized article number '{article}'"}
        extra = {}
        if not doc_id:
            resolved = self.resolve_law(law)
            if "error" in resolved:
                return resolved
            doc_id = resolved["doc_id"]
            extra["law_resolved_as"] = resolved.get("title") or str(doc_id)
        cur_html = self.get_document_html(doc_id)
        err = self._html_error(cur_html)
        if err:
            return {"doc_id": doc_id, "error": err}
        meta = self.parse_document_meta(cur_html, doc_id)
        versions = self._parse_versions(cur_html, doc_id)
        amendments = self._parse_amendments(cur_html)
        access = self._access_fields(cur_html)
        base = {"doc_id": doc_id, "title": meta.title, "status": meta.status,
                "url": f"{self.BASE}/ka/document/view/{doc_id}", **extra,
                "authenticated": access["authenticated"]}
        if len(versions) < 2:
            return {**base, "mode": "no_versions", "amending_acts": [], "amending_acts_count": 0,
                    "summary": "matsne lists no consolidated versions for this document: it has not been "
                               "amended (or it is itself an amending / one-off act)."}
        by_pub = {v["publication"]: v for v in versions}

        def pick(pub, day, label):
            """-> (version, note, error)"""
            if pub is not None:
                ipub = self._as_int(pub)
                if ipub not in by_pub:
                    return None, "", (f"{label}_publication {pub!r} is not a version of this document "
                                      f"(0..{versions[-1]['publication']}, see list_versions)")
                return by_pub[ipub], "", ""
            target = self._parse_date(day)
            if not target:
                return None, "", f"Unrecognized {label}_date '{day}' - use DD/MM/YYYY or YYYY-MM-DD"
            eligible = [v for v in versions if self._parse_date(v["date"]) and self._parse_date(v["date"]) <= target]
            if not eligible:
                return versions[0], (f"{label}_date {day} precedes the first version "
                                     f"({versions[0]['date']}): the original text is used"), ""
            return max(eligible, key=lambda v: v["publication"]), "", ""

        notes = []
        if to_publication is not None or to_date:
            to_v, note, perr = pick(to_publication, to_date, "to")
            if perr:
                return {**base, "error": perr}
            if note:
                notes.append(note)
        else:
            to_v = versions[-1]
        if from_publication is not None or from_date:
            from_v, note, perr = pick(from_publication, from_date, "from")
            if perr:
                return {**base, "error": perr}
            if note:
                notes.append(note)
        else:
            idx = versions.index(to_v)
            from_v = versions[idx - 1] if idx > 0 else to_v
        if from_v["publication"] > to_v["publication"]:
            return {**base, "error": (f"the 'from' version ({from_v['publication']}, {from_v['date']}) is newer "
                                      f"than the 'to' version ({to_v['publication']}, {to_v['date']})")}
        acts = sorted((a for a in amendments if isinstance(a.get("publication"), int)
                       and from_v["publication"] < a["publication"] <= to_v["publication"]),
                      key=lambda a: a["publication"])
        result = {**base, "from": dict(from_v), "to": {**to_v, "is_current": to_v is versions[-1]},
                  "mode": "", "summary": "", "amending_acts": acts, "amending_acts_count": len(acts),
                  "caveat": self.CHANGES_CAVEAT}
        if notes:
            result["notes"] = notes
        if from_v["publication"] == to_v["publication"]:
            result.update(mode="no_change", summary=(
                f"No amendment between these points: both resolve to version {to_v['publication']} "
                f"({to_v['date']})."))
            return result

        def acts_only(access_fields: dict) -> dict:
            shown = acts[-max_amending_acts:] if max_amending_acts else []
            for act in shown:
                html = self.get_document_html(act["amending_doc_id"])
                aerr = self._html_error(html)
                if aerr:
                    act["text_error"] = aerr
                    continue
                act["text"], act["text_truncated"] = self._cap(self._maindoc_text(html), max_chars)
            result.update({k: v for k, v in access_fields.items() if k != "authenticated"})
            result.update(mode="amending_acts_only", consolidated_text_available=False,
                          amending_act_texts_shown=len(shown),
                          amending_act_texts_omitted=len(acts) - len(shown),
                          summary=(f"{len(acts)} amending act(s) between version {from_v['publication']} "
                                   f"({from_v['date']}) and version {to_v['publication']} ({to_v['date']}). "
                                   f"matsne does not serve the consolidated text of this act to this session, "
                                   f"so the changes are given as the amending acts' own text (newest "
                                   f"{len(shown)} included); read an omitted one with matsne_get_document. "
                                   f"For the current wording of ONE article call matsne_reconstruct_article "
                                   f"(article, doc_id={doc_id}): it applies these acts to the original text for "
                                   f"you - unofficial, with a confidence level - instead of reading them all."),
                          reconstruct_tool="matsne_reconstruct_article")
            return result

        if access.get("paywalled"):
            return acts_only(access)
        pages = {}
        for name, ver in (("from", from_v), ("to", to_v)):
            if name == "to" and ver is versions[-1]:
                html = cur_html
            else:
                html = self.get_document_html(doc_id, ver["publication"])
                herr = self._html_error(html)
                if herr:
                    return {**result, "error": f"{name} version: {herr}"}
                page_access = self._access_fields(html, ver["publication"])
                if page_access.get("paywalled"):
                    return acts_only(page_access)
            pages[name] = html
        old = self._group_articles(self._split_articles(pages["from"]))[1]
        new = self._group_articles(self._split_articles(pages["to"]))[1]
        if not old or not new:
            diff = "\n".join(list(difflib.unified_diff(self._maindoc_text(pages["from"]).split("\n"),
                                                       self._maindoc_text(pages["to"]).split("\n"),
                                                       lineterm="", n=1))[2:])
            result["diff"], result["diff_truncated"] = self._cap(diff, max_chars * 5)
            result.update(mode="text_diff", summary=(
                f"{len(acts)} amending act(s) between version {from_v['publication']} ({from_v['date']}) and "
                f"version {to_v['publication']} ({to_v['date']}); the document has no 'მუხლი' article "
                f"structure, so one diff of the whole body is given"
                + ("" if diff else " - the two bodies are identical") + "."))
            return result
        keys = [key] if key else sorted(set(old) | set(new), key=lambda k: [int(x) for x in k.split("^")])
        if key and key not in old and key not in new:
            return {**result, "error": f"Article {key} not found in either version"}
        added, removed, modified, details = [], [], [], []
        query = f"?publication={to_v['publication']}"
        for k in keys:
            if k in old and k in new and old[k]["text"] == new[k]["text"]:
                continue
            kind = "added" if k not in old else "removed" if k not in new else "modified"
            {"added": added, "removed": removed, "modified": modified}[kind].append(k)
            if max_articles and len(details) >= max_articles:
                continue
            old_lines = old[k]["text"].split("\n") if k in old else []
            new_lines = new[k]["text"].split("\n") if k in new else []
            delta = list(difflib.unified_diff(old_lines, new_lines, lineterm="", n=1))[2:]
            entry = {"article": k, "change": kind, "heading": (new.get(k) or old[k])["label"],
                     "lines_added": sum(1 for l in delta if l.startswith("+")),
                     "lines_removed": sum(1 for l in delta if l.startswith("-"))}
            if kind == "modified":
                entry["diff"], entry["diff_truncated"] = self._cap("\n".join(delta), max_chars)
            if kind != "removed":
                entry["text"], entry["text_truncated"] = self._cap(new[k]["text"], max_chars)
                before = set(self._article_notes(old[k]["text"])) if k in old else set()
                entry["amended_by"] = [n for n in self._article_notes(new[k]["text"]) if n not in before]
                anchor = new[k].get("anchor")
                entry["url"] = f"{self.BASE}/ka/document/view/{doc_id}{query}" + (f"#{anchor}" if anchor else "")
            details.append(entry)
        total = len(added) + len(removed) + len(modified)
        result.update(mode="article_diff", consolidated_text_available=True,
                      added=added, removed=removed, modified=modified,
                      articles=details, articles_shown=len(details), articles_omitted=total - len(details),
                      truncated=total > len(details),
                      summary=(f"{len(modified)} article(s) modified, {len(added)} added, {len(removed)} removed "
                               f"between version {from_v['publication']} ({from_v['date']}) and version "
                               f"{to_v['publication']} ({to_v['date']}), by {len(acts)} amending act(s). "
                               f"`text` of each article is its consolidated wording in the 'to' version."))
        if total > len(details):
            result["note"] = ("articles_omitted > 0: repeat with article='<key>' (or a larger max_articles) "
                              "for the remaining keys listed in added / removed / modified")
        return result

    # ── unofficial article reconstruction (paywalled subordinate acts) ───────
    RECON_DIR_NAME = "amendment_index"
    RECON_MAX_FETCH = 20       # amending acts fetched per call by default
    RECON_MAX_FETCH_CAP = 60   # hard cap per call (about a minute at the site's pace)
    _RECON_MEM: ClassVar[dict] = {}   # doc_id -> {"data": stored texts, "parsed": {act_id: parsed}}

    def _recon_store(self) -> "_recon.IndexStore":
        return _recon.IndexStore(os.path.join(state_dir(), self.RECON_DIR_NAME))

    def amendment_index(self, doc_id: int, cur_html: Optional[str] = None,
                        max_fetch: int = RECON_MAX_FETCH) -> dict:
        """
        Parsed instructions of every amending act of a document, built incrementally.

        The amending acts' plain text is kept in process AND in the per-user state directory
        (`state_dir()/amendment_index/<doc_id>.json.gz`, never inside the repo), so each act is
        fetched once; a later call fetches only the acts added since (matsne's list of amending
        acts on the current page is the key).  At most `max_fetch` acts are fetched per call,
        oldest first, sequentially at the normal rate limit - a big act needs several calls.

        Returns {"doc_id", "target", "acts": [parsed act, chronological] (only complete when
        complete=true), "acts_total", "acts_indexed", "fetched_this_call", "complete",
        "fetch_errors"?, "store_error"?} or {"error"}.
        """
        if isinstance(max_fetch, bool) or not isinstance(max_fetch, int) or max_fetch < 0:
            return {"error": "max_fetch must be an integer >= 0"}
        max_fetch = min(max_fetch, self.RECON_MAX_FETCH_CAP)
        if cur_html is None:
            cur_html = self.get_document_html(doc_id)
        err = self._html_error(cur_html)
        if err:
            return {"doc_id": doc_id, "error": err}
        meta = self.parse_document_meta(cur_html, doc_id)
        target = {"doc_id": doc_id, "number": meta.number, "title": meta.title}
        listed = sorted((a for a in self._parse_amendments(cur_html) if a.get("amending_doc_id")),
                        key=lambda a: (a.get("publication") is None, a.get("publication") or 0))
        mem = self._RECON_MEM.get(doc_id)
        store = self._recon_store()
        if mem is None:
            mem = {"data": store.load(doc_id), "parsed": {}}
            self._RECON_MEM[doc_id] = mem
        data = mem["data"]
        if data.get("parser_version") != _recon.PARSER_VERSION:
            mem["parsed"] = {}
            data["parser_version"] = _recon.PARSER_VERSION
        stored = data.setdefault("acts", {})
        missing = [a for a in listed if str(a["amending_doc_id"]) not in stored]
        fetched, errors, dirty = 0, [], False
        for a in missing:
            if fetched >= max_fetch or len(errors) >= 3:
                break
            fetched += 1
            html = self.get_document_html(a["amending_doc_id"])
            aerr = self._html_error(html)
            if aerr:
                errors.append({"amending_doc_id": a["amending_doc_id"], "number": a.get("number"), "error": aerr})
                continue
            stored[str(a["amending_doc_id"])] = {
                "meta": {"amending_doc_id": a["amending_doc_id"], "number": a.get("number", ""),
                         "date": a.get("date_received", ""), "date_published": a.get("date_published", ""),
                         "publication": a.get("publication"), "title": a.get("title", ""), "url": a.get("url", "")},
                "text": self._maindoc_text(html)}
            dirty = True
        data["amending_acts_total"] = len(listed)
        out = {"doc_id": doc_id, "target": target, "acts_total": len(listed),
               "acts_indexed": sum(1 for a in listed if str(a["amending_doc_id"]) in stored),
               "fetched_this_call": fetched}
        if dirty:
            store_error = store.save(doc_id, data)
            if store_error:
                out["store_error"] = f"index not saved to disk ({store_error}); kept in memory only"
        if errors:
            out["fetch_errors"] = errors
        out["complete"] = out["acts_indexed"] == len(listed)
        acts = []
        for a in listed:
            key = str(a["amending_doc_id"])
            if key not in stored:
                continue
            if key not in mem["parsed"]:
                rec = stored[key]
                mem["parsed"][key] = _recon.parse_amending_act(rec["text"], rec["meta"], target)
            acts.append(mem["parsed"][key])
        out["acts"] = acts
        return out

    def reconstruct_article(self, article: str, doc_id: int = 0, law: str = "",
                            part: Optional[int | str] = None, max_fetch: int = RECON_MAX_FETCH,
                            max_chars: int = 6000) -> dict:
        """
        Current wording of ONE article of an act whose consolidated text this session cannot read.

        For a paywalled subordinate act (order, resolution) it returns the ORIGINAL article, every
        instruction of the (free) amending acts that touches it - verbatim, chronological - and an
        UNOFFICIAL `reconstructed_text` built by applying only the instructions that can be applied
        unambiguously, with a per-instruction `status` and an overall `confidence`
        (high = every relevant instruction applied).  When matsne serves the consolidated text to
        this session (laws and codes; a signed-in subscriber) it simply returns that real article
        (mode "consolidated").

        A large act is indexed over several calls (`complete`, `acts_indexed`, `acts_total`); the
        index is cached on disk, so every later call is quick and fetches only new amending acts.
        """
        key = self._article_key(article)
        if not key:
            return {"error": f"Unrecognized article number '{article}'"}
        want = None
        if part is not None and str(part).strip() != "":
            want = self._part_key(part)
            if want is None:
                return {"error": f"Invalid part '{part}': use a positive number such as 2, '2¹' or '2^1'"}
        part_key = f"{want[0]}^{want[1]}" if want and want[1] else (str(want[0]) if want else None)
        for name, val in (("max_fetch", max_fetch), ("max_chars", max_chars)):
            if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                return {"error": f"{name} must be an integer >= 0"}
        extra = {}
        if not doc_id:
            resolved = self.resolve_law(law)
            if "error" in resolved:
                return resolved
            doc_id = resolved["doc_id"]
            extra["law_resolved_as"] = resolved.get("title") or str(doc_id)
        cur_html = self.get_document_html(doc_id)
        err = self._html_error(cur_html)
        if err:
            return {"doc_id": doc_id, "article": key, "error": err}
        meta = self.parse_document_meta(cur_html, doc_id)
        access = self._access_fields(cur_html)
        _, primary, others = self._group_articles(self._split_articles(cur_html))
        url = f"{self.BASE}/ka/document/view/{doc_id}"
        base = {"doc_id": doc_id, "title": meta.title, "status": meta.status, "article": key, **extra,
                "authenticated": access["authenticated"]}
        if want:
            base["part"] = f"{want[0]}{want[1].translate(_SUPERSCRIPT)}"

        def part_of(text):
            return self._extract_part(text, part) if (want and text) else None

        if not access.get("paywalled"):
            if key not in primary:
                return {**base, "mode": "consolidated", "error": f"Article {key} not found in the current version"}
            art = primary[key]
            out = {**base, "mode": "consolidated", "reconstructed": False, "official_consolidated_text": True,
                   "heading": art["label"], "text": art["text"],
                   "amendment_notes": self._article_notes(art["text"]),
                   "version": self._active_version(cur_html),
                   "url": url + (f"#{art['anchor']}" if art.get("anchor") else ""),
                   "note": ("matsne serves the CONSOLIDATED text of this act to this session (a law or code, or "
                            "a signed-in subscriber), so this is matsne's own current wording - no reconstruction "
                            "was needed. Cite it with matsne_get_article.")}
            if want:
                out["part_text"] = part_of(art["text"])
            out.update(self._alternates_info(key, others[key]))
            return out

        idx = self.amendment_index(doc_id, cur_html=cur_html, max_fetch=max_fetch)
        if "error" in idx:
            return {**base, "mode": "reconstruction", "error": idx["error"]}
        # the plain-text splitter finds every "მუხლი N." heading (the markup splitter misses some on Order
        # №996) and, for an order that approves an instruction, takes the instruction's articles 1..N
        plain = self._maindoc_text(cur_html)
        text_of = _recon.article_map(_recon.split_articles_text(plain))
        original = None
        if key in text_of:
            anchor = (primary.get(key) or {}).get("anchor", "")
            original = {"text": text_of[key], "anchor": anchor}
        result = {**base, "mode": "reconstruction", "paywalled": True, "reconstructed": True, "unofficial": True,
                  "warning": _recon.UNOFFICIAL_WARNING,
                  "complete": idx["complete"], "acts_total": idx["acts_total"],
                  "acts_indexed": idx["acts_indexed"], "fetched_this_call": idx["fetched_this_call"],
                  "original_text": original["text"] if original else None,
                  "original_url": url + (f"#{original['anchor']}" if original and original.get("anchor") else ""),
                  "access_warning": access.get("access_warning", "")}
        for k in ("fetch_errors", "store_error"):
            if idx.get(k):
                result[k] = idx[k]
        if want and original:
            result["original_part_text"] = part_of(original["text"])
        if not idx["complete"]:
            left = idx["acts_total"] - idx["acts_indexed"]
            per = max(1, min(max_fetch or self.RECON_MAX_FETCH, self.RECON_MAX_FETCH_CAP))
            result.update(
                reconstructed_text=None, confidence="none", text_complete=False,
                next_step=(f"INDEXING IN PROGRESS: {idx['acts_indexed']} of {idx['acts_total']} amending acts read "
                           f"so far. Call matsne_reconstruct_article again with the same arguments to continue "
                           f"(about {-(-left // per)} more call(s)); the work is saved, nothing is fetched twice. "
                           f"Do NOT use original_text as the wording in force meanwhile."))
            if idx["fetched_this_call"] == 0 and idx.get("fetch_errors"):
                result["next_step"] += " The last attempts failed (fetch_errors): try again later."
            return result
        chapters = _recon.chapter_map(plain)
        rec = _recon.reconstruct(original["text"] if original else None, key, idx["acts"], chapters, part_key)
        if original is None and not rec["instructions"]:
            return {**result, "error": (f"Article {key} is not in the original text and no amending act adds it "
                                        f"(or the instruction that adds it was not recognised - see "
                                        f"matsne_law_changes)."), "reconstructed_text": None}
        cap = max_chars or None
        rows = []
        for r in rec["instructions"]:
            r = dict(r)
            if cap and r.get("new_text") and len(r["new_text"]) > cap:
                r["new_text"], r["new_text_truncated"] = self._cap(r["new_text"], cap)
            rows.append(r)
        future = sorted({d for f in rec["entry_into_force"] for d in _recon.clause_dates(f["text"])
                         if d > self._georgia_today().isoformat()})
        text = rec["reconstructed_text"]
        result.update(
            reconstructed_text=text, confidence=rec["confidence"], text_complete=rec["confidence"] == "high",
            instructions=rows, instructions_relevant=len(rows), applied=rec["applied"],
            not_applied=rec["not_applied"], unparsed=rec["unparsed"],
            entry_into_force=rec["entry_into_force"], other_provisions=rec["other_provisions"][:10])
        if want:
            result["reconstructed_part_text"] = part_of(text) if text else None
        if rec["unattributed_count"]:
            result["unattributed_instructions"] = rec["unattributed_count"]
            result["unattributed_sample"] = rec["unattributed_sample"]
        if future:
            result["future_dates_in_entry_into_force"] = future
        notes = []
        if rec["confidence"] != "high":
            notes.append("reconstructed_text is INCOMPLETE or may be WRONG: "
                         + (f"{rec['not_applied'] + rec['unparsed']} instruction(s) touching this article could not "
                            f"be applied automatically (status not_applied / unparsed, with the reason) - read them "
                            f"verbatim in `instructions` and tell the user. " if rec["not_applied"] + rec["unparsed"] else "")
                         + (f"{rec['unattributed_count']} instruction(s) in the amending acts could not be tied to "
                            f"any article and might touch this one (unattributed_sample). " if rec["unattributed_count"] else ""))
        if future:
            notes.append("An entry-into-force clause of an amending act that touches this article names a date after "
                         "today (" + ", ".join(future) + "): that change may not be in force yet - read entry_into_force.")
        if not rows:
            notes.append("No amending act changes this article: the original wording appears to be the current one "
                         "(still unofficial).")
        if notes:
            result["notes"] = notes
        return result

    def check_status(self, doc_id: int) -> dict:
        """
        "Is this still good law?" for a legislative act: in force or expired,
        latest consolidated version, the most recent amending acts, and how many
        distinct documents cite it (`back_references_count`, see `back_references_basis`; None +
        `back_references_error` if the lookup failed).

        Returns:
            {"doc_id", "title", "in_force": bool|None, "status", "expiry_date", "checked_on",
             "number", "organ", "doc_type", "date_received", "date_published", "versions_count",
             "latest_version", "recent_amendments", "back_references_count", "url"}
            status: "active" | "active_until" (matsne lists an expiry date still in the future,
            `expires_on` ISO; in_force true) | "expired" (expiry date reached, in_force false) |
            "unknown" (page unavailable; in_force null).  Dates are judged against today's date
            in Georgia (UTC+4), `checked_on`.
        """
        result = {"doc_id": doc_id, "url": f"{self.BASE}/ka/document/view/{doc_id}"}
        html = self.get_document_html(doc_id)
        err = self._html_error(html)
        if err:
            # Fall back to the suggest endpoint's active/expired flag.
            tree = self.get_tree(doc_id)
            if isinstance(tree, dict) and "error" in tree:
                tree = self.get_tree(doc_id, publication=0)  # the original text still names the document
            parts = tree.get("DocumentPart") if isinstance(tree, dict) else None
            first = parts[0] if isinstance(parts, list) and parts else parts if isinstance(parts, dict) else {}
            title = html_lib.unescape((first or {}).get("Title", "")).strip()
            state = next((s.get("state") for s in self.suggest(title)
                          if str(s.get("id")) == str(doc_id)), "") if title else ""
            warning = f"{err}; status from suggest endpoint only"
            if not state:
                warning += (" — the status could not be determined: the fetch may be bot-blocked, "
                            "or the document is PRO-restricted, or the id does not exist")
            return {**result, "title": title, "status": state or "unknown",
                    "in_force": state == "active" if state else None,
                    "warning": warning}
        meta = self.parse_document_meta(html, doc_id)
        versions = self._parse_versions(html, doc_id)
        amendments = self._parse_amendments(html)
        refs = self.get_back_references(doc_id)
        refs_error = refs[0]["error"] if refs and isinstance(refs[0], dict) and "error" in refs[0] else ""
        today = self._georgia_today()  # one reading: the verdict and `checked_on` cannot disagree
        exp = self._expiry_status(meta.expiry_date, today)
        result.update({
            "title": meta.title,
            "in_force": exp["in_force"],
            "status": exp["status"],
            "expiry_date": meta.expiry_date,
            "checked_on": today.isoformat(),
            "number": meta.number,
            "organ": meta.organ,
            "doc_type": meta.doc_type,
            "date_received": meta.date_received,
            "date_published": meta.date_published,
            "versions_count": len(versions),
            "latest_version": versions[-1] if versions else None,
            "recent_amendments": amendments[:5],
            "amendments_count": len(amendments),
            "back_references_count": None if refs_error else len({r.get("id") for r in refs if isinstance(r, dict)}),
            "back_references_basis": self.BACK_REFERENCES_BASIS,
            **self._access_fields(html),
        })
        if refs_error:
            result["back_references_error"] = refs_error
        if exp.get("expires_on"):
            result["expires_on"] = exp["expires_on"]
        if exp["status"] == "active_until":
            result["warning"] = (f"In force today, but matsne lists an expiry date of {meta.expiry_date}: "
                                 f"the act loses force on that date")
        elif exp["status"] == "unknown":
            result["warning"] = f"Unparseable expiry date '{meta.expiry_date}': status not determined"
        return result


# ── CLI Test ───────────────────────────────────────────────────

def _auth_check(doc_id: int = 4578118) -> int:
    """`python matsne_api.py --auth-check [doc_id]` - live check of the signed-in access.

    Uses the session saved by `--login`, else MATSNE_USERNAME / MATSNE_PASSWORD from the
    environment (signs in ONCE), and reads a
    subordinate act whose consolidated versions are paid (default: Government Resolution №257 of
    31/05/2019).  Prints states and counts only - never the username, the password or a cookie.
    """
    import sys
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    api = MatsneAPI()
    show = lambda d, keys: {k: d[k] for k in keys if k in d}
    status = api.account_status(check=True)
    print("1. account:", show(status, ("configured", "authenticated", "state", "session_source", "error_code", "error")))
    versions = api.list_versions(doc_id)
    if "error" in versions:
        print("2. document:", versions["error"])
        return 1
    print(f"2. document {doc_id}: {len(versions['versions'])} versions, "
          f"{len(versions['amendments'])} amending acts,", show(versions, ("authenticated", "paywalled")))
    doc = api.get_full_text(doc_id)
    print("3. current text:", len(doc.get("text", "")), "chars,",
          show(doc, ("authenticated", "paywalled", "text_version", "error")))
    ch = api.changes(doc_id, max_articles=3, max_chars=300, max_amending_acts=1)
    print("4. latest change:", show(ch, ("mode", "summary", "error")))
    ok = api.authenticated and not versions.get("paywalled") and ch.get("mode") in ("article_diff", "text_diff")
    if not status["configured"] and not api.authenticated:
        print(f"RESULT: anonymous (sign in with {login_command()}, or set {MATSNE_USER_ENV} and "
              f"{MATSNE_PASS_ENV}, to test a paid account)")
    elif ok:
        print("RESULT: OK - signed in and matsne serves the consolidated versions")
    elif api.authenticated:
        print("RESULT: signed in, but matsne still serves only the original text of this act "
              "(the account's subscription does not cover it)")
    else:
        print("RESULT: NOT signed in -", status.get("error_code", "unknown"))
    return 0 if ok or not (status["configured"] or status["saved_session"]["present"]) else 1


def save_session_file(cookies: dict, cookie_expires: Optional[float] = None) -> str:
    """Write the session file (session cookies ONLY - never a username or password) with owner-only
    permissions where the OS supports them (POSIX 0600 in a 0700 directory; on Windows the file sits
    in the user's own %APPDATA% profile).  Atomic replace.  Returns the path."""
    path = session_file_path()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    data = {"site": MatsneAPI.BASE,
            "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "cookie_expires": (datetime.fromtimestamp(cookie_expires, timezone.utc).isoformat(timespec="seconds")
                               if cookie_expires else None),
            "cookies": {k: v for k, v in cookies.items() if _SESSION_COOKIE.match(k)},
            "note": ("matsne.gov.ge session cookie written by `matsne_api.py --login` for the Ordo MCP server. "
                     "It is a CREDENTIAL while the session lives: do not share it. Delete it with --logout.")}
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    return path


def _utf8_stdout() -> None:
    import sys
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


def _cli_login(make_api=None, ask=None, ask_secret=None, out=print, check_doc: int = 4578118) -> int:
    """`python matsne_api.py --login` - ONE interactive sign-in by the user, in their own terminal.

    The username is read with input(), the password with getpass (never echoed); both live only in
    this process and are never written or printed.  On success only the session cookie is saved
    (`save_session_file`).  On failure the non-secret diagnostics of the attempt are printed."""
    import getpass
    make_api = make_api or MatsneAPI
    ask = ask or input
    ask_secret = ask_secret or getpass.getpass
    path = session_file_path()
    out("matsne.gov.ge — ერთჯერადი შესვლა Ordo-სთვის / one-time sign-in for Ordo")
    out("  პაროლი იკითხება მხოლოდ აქ, ეკრანზე არ ჩანს და არსად ინახება; ინახება მხოლოდ სესიის cookie.")
    out("  The password is read here only, never shown and never stored; only the session cookie is saved to:")
    out(f"  {path}")
    out("  ჯერ გამოდით matsne.gov.ge-დან ყველა ბრაუზერში / First sign out of matsne.gov.ge in every browser.")
    if os.path.exists(path):
        out("  (a saved session already exists - it is replaced only if this sign-in succeeds)")
    try:
        user = (ask("matsne მომხმარებელი / username: ") or "").strip()
        pw = (ask_secret("matsne პაროლი / password (არ გამოჩნდება / not shown): ") or "") if user else ""
    except (EOFError, KeyboardInterrupt):
        out("\nRESULT: შეწყდა / cancelled - nothing was sent or saved")
        return 2
    if not user or not pw:
        out("RESULT: შეწყდა / cancelled - both the username and the password are required; nothing was sent")
        return 2
    api = make_api(username=user, password=pw)
    try:
        ok = api._login()
    finally:
        api._password = ""  # the instance never needs it again ("" = not configured; None would read the env)
        pw = None
    diag = api.login_diagnostics()
    if ok:
        names = [k for k in api._cookies if _SESSION_COOKIE.match(k)]
        expiries = [api._cookie_expires.get(k) for k in names if api._cookie_expires.get(k)]
        saved = save_session_file(api._cookies, min(expiries) if expiries else None)
        out(f"RESULT: OK — შესვლა წარმატებულია, სესია შენახულია / signed in, session saved: {saved}")
        if expiries:
            out(f"  session cookie expires (matsne's own setting): "
                f"{datetime.fromtimestamp(min(expiries), timezone.utc).date().isoformat()} - matsne may end it earlier")
        if check_doc:
            page = api.get_document_html(check_doc)
            if not api.authenticated:
                out(f"  check act {check_doc}: matsne answered it as a SIGNED-OUT page right after the sign-in - "
                    f"the session was not kept (paste this output)")
            elif page.startswith("ERROR") or "Access Denied" in page[:3000]:
                out(f"  check act {check_doc}: could not be read now (network / firewall) - not decisive")
            elif api._paywall(page):
                out(f"  check act {check_doc}: matsne still serves the ORIGINAL text - the subscription may not "
                    f"cover this act (signed in nonetheless)")
            else:
                out(f"  check act {check_doc}: consolidated text served ✓")
        out("  Ordo-ს სერვერი ამ სესიას შემდეგ მოთხოვნაზე გამოიყენებს (გადატვირთვა არ სჭირდება) / the MCP "
            "server uses it on its next request, no restart needed.")
        out(f"  If {MATSNE_PASS_ENV} is in an MCP client config, it can now be removed. Sign out: "
            f"{login_command('--logout')}")
        return 0
    a = api._auth
    out(f"RESULT: FAILED — შესვლა ვერ მოხერხდა / sign-in failed: {a.get('error_code') or 'unknown'}")
    out(f"  {MatsneAPI._LOGIN_HINTS.get(a.get('error_code'), a.get('error', ''))}")
    out("  Diagnostics (no secrets - safe to paste):")
    for key in ("cookies_before_post", "session_cookie_received", "session_cookie_held", "final_status",
                "final_page_title", "final_page_state", "login_form_present", "site_message",
                "access_denied_page", "captcha_marker", "confirm_probe"):
        if key in diag:
            out(f"    {key}: {diag[key]}")
    for i, step in enumerate(diag.get("redirect_chain", []), 1):
        out(f"    step {i}: {step.get('method')} {step.get('path')} -> "
            f"{step.get('status', step.get('error', '?'))}"
            + (f" location={step['location']}" if step.get("location") else "")
            + (f" cookies_set={step['cookies_set']}" if step.get("cookies_set") else " cookies_set=[]")
            + (" REFUSED" if step.get("refused") else ""))
    if not diag:
        out(f"    (the form was not submitted) {a.get('error', '')}")
    out("  Nothing was saved. A wrong password is NOT retried automatically (the account would be locked).")
    return 1


def _login_attempt_text(user: str, pw: str, make_api=None, remember: Optional[bool] = None) -> tuple:
    """One sign-in with values typed into the login WINDOW: (exit code, the result text from the
    RESULT line on).  Same path as `--login` (one POST, session cookie saved, diagnostics on failure);
    the text never contains the password or the username.

    remember: True = after a SUCCESSFUL sign-in keep username + password in the OS credential store
    (Windows Credential Manager), so the server can sign in again by itself when the session ends;
    False = delete any remembered ones; None = leave the store alone.  Never on a failed sign-in."""
    lines: list = []
    rc = _cli_login(make_api=make_api, ask=lambda _: user, ask_secret=lambda _: pw, out=lines.append,
                    check_doc=0)
    start = next((i for i, line in enumerate(lines) if line.startswith("RESULT")), 0)
    if rc == 0 and remember is True:
        lines.append("პაროლი დამახსოვრებულია (Windows Credential Manager) / password remembered"
                     if remember_credentials(user, pw) else
                     "პაროლის დამახსოვრება ვერ მოხერხდა / could not remember the password")
    elif rc == 0 and remember is False and forget_credentials():
        lines.append("დამახსოვრებული პაროლი წაიშალა / remembered password deleted")
    text = "\n".join(lines[start:])
    return rc, MatsneAPI._scrub(text, pw, user)


def _gui_login(make_api=None) -> int:
    """`python matsne_api.py --login-gui` - the same one-time sign-in as `--login`, in a small window
    (tkinter, stdlib) on the user's screen: for users who do not use a terminal.  Opened by the MCP tool
    `matsne_login_window`.  The password is typed only into this window, is never shown, stored or
    printed; only the session cookie is saved.  Exit code 3 = no window can be shown (no tkinter /
    no display)."""
    try:
        import queue
        import threading
        import tkinter as tk
        root = tk.Tk()
    except Exception:
        return 3
    root.title("Ordo — matsne.gov.ge")
    root.resizable(False, False)
    pad = {"padx": 12, "pady": 4}
    tk.Label(root, text="matsne.gov.ge — შესვლა / Sign in", font=("Segoe UI", 13, "bold")).grid(
        row=0, column=0, columnspan=2, sticky="w", padx=12, pady=(12, 4))
    tk.Label(root, justify="left", wraplength=440, text=(
        "შეიყვანეთ თქვენი ფასიანი matsne.gov.ge ანგარიში. პაროლი ჩატში არ იგზავნება; ინახება სესია, პაროლი კი "
        "მხოლოდ თუ „დაიმახსოვრე“ მონიშნეთ (Windows-ის დაშიფრულ საცავში). ჯერ გამოდით matsne.gov.ge-დან ბრაუზერში.\n"
        "Your own paid matsne.gov.ge account. The password is never sent to the chat; the session is saved, the "
        "password only if you tick 'Remember' (encrypted Windows store). Sign out of matsne.gov.ge in your "
        "browser first.")).grid(
        row=1, column=0, columnspan=2, sticky="w", **pad)
    tk.Label(root, text="მომხმარებელი / username").grid(row=2, column=0, sticky="w", **pad)
    user_box = tk.Entry(root, width=34)
    user_box.grid(row=2, column=1, sticky="we", **pad)
    tk.Label(root, text="პაროლი / password").grid(row=3, column=0, sticky="w", **pad)
    pass_box = tk.Entry(root, width=34, show="•")
    pass_box.grid(row=3, column=1, sticky="we", **pad)
    remembered = remembered_credentials()
    store_ok = _cred_store() is not None
    remember_var = tk.BooleanVar(value=bool(remembered))
    tk.Checkbutton(root, variable=remember_var, state="normal" if store_ok else "disabled", justify="left", text=(
        "დაიმახსოვრე პაროლი — სესიის დასრულებისას სერვერი თავად შევა ხელახლა\n"
        "Remember password - the server signs in again by itself when the session ends"
        if store_ok else "პაროლის დამახსოვრება მხოლოდ Windows-ზეა / remembering needs Windows")).grid(
        row=4, column=0, columnspan=2, sticky="w", **pad)
    if remembered:  # prefilled from the encrypted store: the user only clicks Sign in
        user_box.insert(0, remembered[0])
        pass_box.insert(0, remembered[1])
        remembered = None
    status = tk.Label(root, text="", justify="left", wraplength=440, anchor="w")
    status.grid(row=6, column=0, columnspan=2, sticky="we", padx=12, pady=(4, 10))
    buttons = tk.Frame(root)
    buttons.grid(row=5, column=0, columnspan=2, sticky="e", padx=12, pady=8)
    results: "queue.Queue" = queue.Queue()
    state = {"busy": False, "done": False, "rc": 2}
    close_after = 10  # seconds after a successful sign-in

    def submit(_event=None):
        if state["busy"] or state["done"]:
            return
        user, pw = user_box.get().strip(), pass_box.get()
        pass_box.delete(0, "end")          # the window keeps no copy of the password
        if not user or not pw:
            status.config(text="შეიყვანეთ ორივე ველი / enter both fields", fg="#b00020")
            return
        state["busy"] = True
        sign_in.config(state="disabled")
        status.config(text="მიმდინარეობს შესვლა… / signing in…", fg="#333333")
        remember = bool(remember_var.get()) if store_ok else None
        threading.Thread(target=lambda: results.put(_login_attempt_text(user, pw, make_api, remember)),
                         daemon=True).start()

    def countdown(left):
        if left <= 0:
            root.destroy()
            return
        cancel.config(text=f"დახურვა / Close ({left})")
        root.after(1000, countdown, left - 1)

    def poll():
        try:
            rc, text = results.get_nowait()
        except queue.Empty:
            root.after(150, poll)
            return
        state.update(busy=False, rc=rc)
        if rc == 0:
            state["done"] = True
            extra = "\n".join(line for line in text.splitlines() if "remember" in line)
            status.config(fg="#006400", text=(
                f"✓ შესვლა წარმატებულია. ფანჯარა {close_after} წამში დაიხურება — გააგრძელეთ ჩატში.\n"
                f"Signed in. This window closes in {close_after} s - continue in the chat."
                + ("\n" + extra if extra else "")))
            sign_in.pack_forget()
            countdown(close_after)
        else:
            sign_in.config(state="normal")
            status.config(fg="#b00020", text="შესვლა ვერ მოხერხდა / sign-in failed.\n" + text[:900])
            root.after(150, poll)  # keep listening for a new attempt

    sign_in = tk.Button(buttons, text="შესვლა / Sign in", width=16, command=submit)
    sign_in.pack(side="left", padx=4)
    cancel = tk.Button(buttons, text="გაუქმება / Cancel", width=16, command=root.destroy)
    cancel.pack(side="left", padx=4)
    root.bind("<Return>", submit)
    root.bind("<Escape>", lambda _e: root.destroy())
    root.after(150, poll)
    root.attributes("-topmost", True)  # appear in front of the chat window
    root.after(1500, lambda: root.attributes("-topmost", False))
    root.lift()
    root.focus_force()
    user_box.focus_set()
    root.mainloop()
    return 0 if state["done"] else (state["rc"] if state["rc"] != 0 else 2)


_LOGIN_WINDOW: dict = {"proc": None}


def open_login_window(popen=None, wait: float = 4.0) -> dict:
    """Open the sign-in window (`--login-gui`) on the screen of the computer that runs this process,
    WITHOUT blocking: returns at once with what happened.  Used by the MCP tool `matsne_login_window`.

    The window is a separate process whose stdin / stdout / stderr are NOT the MCP stdio pipes.  At most
    one window at a time.  If it cannot be shown (no tkinter / no display: exits within `wait` seconds),
    the result says so and gives the terminal command and the configuration alternative."""
    import subprocess
    import sys
    popen = popen or subprocess.Popen
    fallback = {"terminal_command": login_command(),
                "alternative": f"{MATSNE_USER_ENV} / {MATSNE_PASS_ENV} in the MCP client configuration "
                               f"(env / environment block), then restart the client"}
    proc = _LOGIN_WINDOW["proc"]
    if proc is not None and proc.poll() is None:
        return {"opened": True, "already_open": True,
                "message": "The matsne sign-in window is already open on the user's screen - ask the user to "
                           "use it (it may be behind other windows)."}
    kwargs = {"cwd": _REPO_DIR, "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
              "stderr": subprocess.DEVNULL, "close_fds": True}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = popen([sys.executable, os.path.join(_REPO_DIR, "matsne_api.py"), "--login-gui"], **kwargs)
    except OSError as e:
        return {"opened": False, "error": f"the sign-in window could not be started ({type(e).__name__})", **fallback}
    _LOGIN_WINDOW["proc"] = proc
    try:
        code = proc.wait(timeout=wait)
    except subprocess.TimeoutExpired:
        return {"opened": True,
                "message": ("A matsne.gov.ge sign-in window is now open on the user's screen. Tell the user to type "
                            "their OWN matsne username and password INTO THAT WINDOW (never into the chat) and to "
                            "say when it shows 'signed in'. Then call matsne_account_status(check=true): it should "
                            "say authenticated=true, session_source=saved_file. No restart is needed.")}
    _LOGIN_WINDOW["proc"] = None
    if code == 3:
        return {"opened": False, "error": "no window can be shown on this computer (no display or no tkinter - "
                "e.g. the server runs on a remote machine)", **fallback}
    return {"opened": False, "error": f"the sign-in window closed at once (exit code {code})", **fallback}


def _cli_logout(make_api=None, out=print) -> int:
    """`python matsne_api.py --logout` - end the saved session on matsne (best effort, one request),
    delete the session file and forget the password remembered by the sign-in window."""
    path = session_file_path()
    forgot = forget_credentials()  # a sign-out must not leave an automatic re-login behind
    if forgot:
        out("remembered password deleted / დამახსოვრებული პაროლი წაიშალა (Windows Credential Manager)")
    if not os.path.exists(path):
        out(f"RESULT: no saved session / შენახული სესია არ არის ({path})")
        return 0
    data = MatsneAPI._read_session_file(path)
    ended = "unknown"
    if data:
        api = (make_api or MatsneAPI)()
        api._cookies.update(data["cookies"])
        page = api._request(f"{MatsneAPI.BASE}/ka/user/logout")
        if isinstance(page, str) and not page.startswith("ERROR"):
            ended = "yes" if api._page_session(page) == "out" else "unknown"
    try:
        os.remove(path)
    except OSError as e:
        out(f"RESULT: FAILED to delete {path}: {type(e).__name__}")
        return 1
    out(f"RESULT: OK — სესიის ფაილი წაიშალა / session file deleted: {path} (matsne session ended: {ended})")
    return 0


if __name__ == "__main__":
    import sys
    if "--login-gui" in sys.argv:
        sys.exit(_gui_login())
    if "--login" in sys.argv:
        _utf8_stdout()
        sys.exit(_cli_login())
    if "--logout" in sys.argv:
        _utf8_stdout()
        sys.exit(_cli_logout())
    if "--auth-check" in sys.argv:
        _ids = [int(a) for a in sys.argv[1:] if a.isdigit()]
        sys.exit(_auth_check(*_ids[:1]))
    api = MatsneAPI()

    print("=" * 60)
    print("🔍 MATSNE.GOV.GE API WRAPPER — FULL TEST")
    print("=" * 60)

    # 1. Quick check — today's dates
    print("\n📅 Recent dates on search page:")
    for d in api.search_quick()[:5]:  # SIGNING dates of the newest documents (raises on failure)
        print(f"  {d}")
    print(f"  Published today (Georgia {api._georgia_today()}): {'✅ YES' if api.has_today() else '❌ NO'}")

    # 2. Search recent documents
    print("\n📄 Recent documents (first page):")
    recent = api.search(page=0)
    if "error" not in recent:
        for doc in recent["documents"][:5]:
            print(f"  {doc.get('date', 'N/A')} | ID:{doc['id']} | {doc['title'][:60]}")
    else:
        print(f"  Error: {recent['error']}")

    # 3. Search with query
    print("\n🔎 Search 'პერსონალური' (with query):")
    results = api.search(page=0, query="პერსონალური", limit=5)
    if "error" not in results:
        for doc in results["documents"][:5]:
            print(f"  {doc.get('date', 'N/A')} | ID:{doc['id']} | {doc['title'][:60]}")
    else:
        print(f"  Error: {results['error']}")

    # 4. Suggest search
    print("\n🔎 Suggest: 'შრომის':")
    suggest_results = api.suggest("შრომის")
    for r in suggest_results[:5]:
        if "error" not in r:
            print(f"  [{r['state']}] ID:{r['id']} | {r['title'][:60]}")

    # 5. Get full document
    print("\n📑 Document 6840140 (full):")
    doc = api.get_document(6840140)
    print(f"  Title: {doc['meta'].get('title', 'N/A')[:60]}")
    print(f"  Number: {doc['meta'].get('number', 'N/A')}")
    print(f"  Organ: {doc['meta'].get('organ', 'N/A')}")
    print(f"  Type: {doc['meta'].get('doc_type', 'N/A')}")
    print(f"  Tree: {'✅' if doc['tree'] else '❌'}")
    print(f"  Back-refs: {len(doc['back_references'])} refs")
    print(f"  Comments: {len(doc['comments'])} comments")
    print(f"  Text: {len(doc['text'])} chars")
    print(f"  Errors: {doc['errors'] or 'None'}")

    # 6. Tree endpoint
    print("\n🌳 Tree for 6840140:")
    tree = api.get_tree(6840140)
    if "error" not in tree:
        print(f"  Title: {tree.get('Title', 'N/A')}")
        print(f"  Anchor: {tree.get('Anchor', 'N/A')}")
        if "DocumentPart" in tree:
            dp = tree["DocumentPart"]
            if isinstance(dp, list):
                print(f"  Parts: {len(dp)}")
            elif isinstance(dp, dict):
                print(f"  Part: {dp.get('Title', 'N/A')}")

    # 7. Linked document
    print("\n🔗 Linked doc 6840140:")
    linked = api.get_linked(6840140, "DOCUMENT:1;HEADER:1;")
    if "error" not in linked:
        html = linked.get("html", "")
        print(f"  HTML length: {len(html)} chars")
        print(f"  Preview: {html[:100]}...")

    # 8. Back references
    print("\n📎 Back references for 6840140:")
    refs = api.get_back_references(6840140)
    print(f"  Count: {len(refs)}")
    if refs:
        for r in refs[:3]:
            print(f"  {r}")

    # 9. Comments
    print("\n💬 Comments for 6840140:")
    comments = api.get_comments(6840140)
    print(f"  Count: {len(comments)}")

    # 10. Today's documents
    print("\n📆 Today's documents:")
    today_docs = api.today_documents()
    if today_docs and "error" in today_docs[0]:
        print(f"  Error: {today_docs[0]['error']}")
    elif today_docs:
        for d in today_docs[:10]:
            print(f"  ID:{d['id']} | {d['status']} | {d['title'][:60]}")
    else:
        print("  No documents published today")

    # 11. Versions of the Civil Code
    print("\n🗂️ Civil Code (31702) versions:")
    versions = api.list_versions(31702)
    if "error" not in versions:
        print(f"  Versions: {len(versions['versions'])} | Amending acts: {len(versions['amendments'])}")
        print(f"  Original: {versions['versions'][0]['date']} | Latest: {versions['versions'][-1]['date']}")
    else:
        print(f"  Error: {versions['error']}")

    # 12. Article by citation — current and historical
    print("\n📜 Civil Code art. 361 §2 (current) and art. 1145 on 01/01/2020:")
    art = api.get_article("361", law="სამოქალაქო კოდექსი", part=2)
    print(f"  {art.get('heading', art.get('error'))} → {art.get('part_text', '')[:60]}")
    old = api.get_article("1145", law="civil code", as_of_date="01/01/2020")
    print(f"  v{old.get('publication')} ({old.get('version_date')}): {old.get('text', old.get('error', ''))[:60]}")

    # 13. Diff between two versions (no false "1520": the page tail is not part of an article)
    print("\n🔀 Civil Code diff v138 → v140:")
    diff = api.compare_versions(31702, 138, 140)
    print(f"  Modified: {diff.get('modified')} | Added: {diff.get('added')} | "
          f"Removed: {diff.get('removed')} | truncated: {diff.get('truncated')}")
    assert "1520" not in diff.get("modified", []), "last article must not be reported as modified"

    # 13b. Regression checks for the text-parsing fixes (superscripts, page tail, parts)
    print("\n🧪 Regression checks:")
    crim = api.get_article("67^1", doc_id=16426)
    print(f"  Criminal Code 67^1: {crim.get('heading', crim.get('error'))}")
    assert crim.get("heading", "").startswith("მუხლი 67¹."), crim
    assert "error" in api.get_article("671", doc_id=16426)
    last = api.get_article("1520", doc_id=31702)
    print(f"  Civil Code 1520: {len(last.get('text', ''))} chars (expected ~430, no page tail)")
    assert 300 < len(last.get("text", "")) < 600 and "AzRy" not in last["text"], last.get("error")
    p2 = api.get_article("1145", doc_id=31702, part=2)
    p21 = api.get_article("1145", doc_id=31702, part="2^1")
    print(f"  Civil Code 1145 part 2 ({len(p2.get('part_text', ''))} chars) vs 2¹ ({len(p21.get('part_text', ''))} chars)")
    assert p2["part_text"].startswith("2. ") and "2¹." not in p2["part_text"]
    assert p21["part_text"].startswith("2¹.")
    rng = api.get_articles("361-363", doc_id=31702)
    print(f"  Civil Code 361-363: {[a['article'] for a in rng['articles']]}")
    assert [a["article"] for a in rng["articles"]] == ["361", "362", "363"]
    assert diff.get("modified") == ["1145", "1343"], diff.get("modified")  # v138 → v140 (2026)

    # 14. Status of an expired act (old Labour Code)
    print("\n⚖️ Status of old Labour Code (26350):")
    status = api.check_status(26350)
    print(f"  in_force={status.get('in_force')} expiry={status.get('expiry_date')}")

    # 15. Search / discovery regression checks (live)
    print("\n🔬 Search & discovery checks:")
    jan = api.search(date_from="01/01/2020", date_to="31/01/2020", limit=5, with_total=True)
    print(f"  signing dates 01/01/2020-31/01/2020: total={jan.get('total')} first={[d['date'] for d in jan['documents']]}")
    assert jan["documents"] and all(d["date"].endswith("/01/2020") for d in jan["documents"]), jan  # filter honoured
    assert jan["applied_filters"]["date_from"] == "01-01-2020"
    assert "error" in api.search(date_from="31/02/2020")
    labour = api.search(query="შრომის კოდექსი", limit=50, with_total=True)
    sts = sorted({d["status"] for d in labour["documents"]})
    print(f"  'შრომის კოდექსი' title search: total={labour['total']} statuses={sts} has_more={labour['has_more']}")
    assert "unknown" not in sts and labour["total"] == len(labour["documents"])
    for st in ("active", "expired", "toBeActivated"):
        r = api.search(query="კოდექსი", status=st, limit=5)
        assert r["documents"] and {d["status"] for d in r["documents"]} == {st} and "warnings" not in r, (st, r)
    state = {s["id"]: s["state"] for s in api.suggest("შრომის კოდექსი")}
    assert all(state[d["id"]] == d["status"] for d in labour["documents"] if d["id"] in state)  # panel class == suggest state
    print("  title vs text vs all: " + " / ".join(
        str(api.search(query="მოტყუებით დადებული გარიგება", query_target=t, limit=1, with_total=True)["total"])
        for t in ("title", "text", "all")))
    sug = api.suggest_search("გადასახადი")
    print(f"  suggest 'გადასახადი': {sug['count']} rows, truncated={sug['truncated']}")
    assert sug["truncated"] and isinstance(sug["results"][0]["id"], int)
    act = api.search_by_keyword("სამოქალაქო კოდექსი", 100)
    assert act and all(a["status"] == "active" for a in act), act
    feed = api.published_on("18/11/2026")
    print(f"  published on 18/11/2026: {feed['count']} documents, complete={feed['complete']}")
    assert feed["count"] >= 20 and feed["complete"]
    for doc_id in (16426, 30346, 28216, 31702):
        t = api.get_tree(doc_id)
        assert "error" not in t, t
        print(f"  tree {doc_id}: publication {t['publication']}, title {t.get('Title')!r}")
    blocked = api.get_comments(999999999)
    assert blocked and blocked[0].get("blocked"), blocked  # unknown id -> Access Denied page -> blocked error, not []
    cm = api.get_comments(1043717)
    assert cm and "mail" not in json.dumps(cm) and cm[0]["authoritative"] is False
    print(f"  comments on the Tax Code (whole act): {len(cm)}; back references (any part / whole act): "
          f"{len(api.get_back_references(31702))} / {len(api.get_back_references(31702, 'DOCUMENT'))}")

    print("\n✅ Full test complete!")
