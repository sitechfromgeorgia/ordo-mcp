#!/usr/bin/env python3
"""
public_money_registers_api.py — Tier 2 opt-in public-money registers
=====================================================================
Zero dependencies (stdlib only). ``NasapSOEAPI``, ``RdaCoopAPI`` and
``InnovationStatusAPI`` subclass ``sao_api._StrictBase`` (paced requests,
structured ``{error, error_code, warning}`` results). Every request is paced
>= 1.5 s, uses an honest ``OrdoMCP/0.5`` User-Agent, and one call = at most
one document fetch (per-instance 1 h cache; no crawl loops).

Every result and error carries ``opt_in=True``, ``tier=2``, ``source_url`` and
the bilingual ``warning``; callers must relay the warning. None of these is an
official registry extract: each is a reference snapshot, and the official
register/decision prevails.

  NasapSOEAPI           nasp.gov.ge page_id=22 -> Google Sheet (state-participation
                        enterprises, 9-digit company ID codes). ``list_soes()`` reads
                        the single XLSX export of that sheet (bounded download, 1 h
                        cache). ``sources()`` returns link-out metadata (Drive files /
                        folders / annual reports) and never crawls the Drive folder or
                        parses the PDFs. The share column is inconsistent free text:
                        the raw value is always kept; a best-effort fraction/percent is
                        returned only when clear, otherwise None + a note.
  RdaCoopAPI            rda.gov.ge/cooperation/registry -> XLSX export
                        (``/api/registry/export``, sheet ``ელექტრონული რეესტრი``).
                        Rows are sparse (cells omitted): parsed by cell reference and
                        header letter, never shifted positionally. The page carries a
                        test-mode banner ("ვებგვერდი მუშაობს სატესტო რეჟიმში"), so every
                        result warns about test-mode / staleness. ``chairperson`` is the
                        legal representative's name published as a business contact and
                        comes with a personal-data warning; only 9-digit company ID
                        codes are exposed and 11-digit personal numbers are withheld.
                        The ``/monitoring`` test page is deliberately NOT wrapped.
  InnovationStatusAPI   innovationstatus.gov.ge/ka/awarded-companies — innovation
                        status registry cards. robots.txt Content-Signal says
                        search=yes, ai-train=no, use=reference: reference use only.
                        ``awarded_companies()`` reads the list page only (cards
                        de-duplicated by company id; no pagination — ``?page=2`` repeats
                        the same cards); ``company(awarded_id)`` fetches ONE detail page
                        on demand (never all 21 automatically). No grant amounts are
                        published on the page. 11-digit personal numbers are withheld.

Usage:
    from public_money_registers_api import NasapSOEAPI, RdaCoopAPI, InnovationStatusAPI
    nes = NasapSOEAPI()
    s = nes.list_soes(query="", status="", has_board=None, limit=None)
    co = RdaCoopAPI()
    c = co.cooperatives(region="კახეთი", limit=50)
    inv = InnovationStatusAPI()
    l = inv.awarded_companies(query="", status="")
    d = inv.company(l["items"][0]["id"])

Live self-test:  python public_money_registers_api.py
"""

import collections
import datetime
import html as _html_lib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

from nbg_registers_api import parse_xlsx_bytes
from sao_api import _StrictBase, _quote_url

__all__ = ["NasapSOEAPI", "RdaCoopAPI", "InnovationStatusAPI",
           "normalize_state_share", "NASP_WARNING", "RDA_WARNING",
           "INNOVATION_WARNING", "PERSONAL_DATA_WARNING", "CONTENT_SIGNAL_NOTE",
           "UA"]

UA = "OrdoMCP/0.5 (+https://github.com/sitechfromgeorgia/ordo-mcp)"

_PN_RE = re.compile(r"(?<![\d.])\d{11}(?![\d.])")


def _clean_text(value) -> str:
    """NBSP -> space, whitespace collapsed, stripped (None -> '')."""
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).replace("\xa0", " ")).strip()


def _html_label(fragment) -> str:
    """HTML fragment -> single-line unescaped label (with 11-digit scrubbing)."""
    text = re.sub(r"<[^>]+>", " ", str(fragment or ""))
    return _scrub(_html_lib.unescape(text))


def _scrub(value) -> str:
    """Single-line text with 11-digit personal numbers withheld."""
    return _PN_RE.sub("[personal number omitted]", _clean_text(value))


def _host_allowed(url: str, allowed_hosts, allow_suffixes=()) -> bool:
    """http(s) URL whose hostname is exactly in allowed_hosts (or a permitted suffix)."""
    try:
        parts = urllib.parse.urlsplit(url or "")
    except ValueError:
        return False
    if parts.scheme not in ("http", "https"):
        return False
    host = (parts.hostname or "").lower()
    if not host:
        return False
    if any(host == h.lower() for h in allowed_hosts):
        return True
    return any(host.endswith(s.lower()) for s in allow_suffixes)


def _date_to_iso(value) -> str:
    """DD.MM.YYYY (site format) or YYYY-MM-DD -> ISO 'YYYY-MM-DD' or ''."""
    text = _clean_text(value)
    if not text:
        return ""
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", text)
    if m:
        try:
            return datetime.date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
        except ValueError:
            return ""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            return datetime.date.fromisoformat(text).isoformat()
        except ValueError:
            return ""
    return ""


def normalize_state_share(raw) -> dict:
    """Best-effort normalisation of the NASP state-share cell.

    Returns ``{"raw", "fraction", "percent", "parse", "note"}`` where ``parse`` is one
    of ``fraction`` (plain 0..1 number, e.g. 1, 0.51), ``percent`` (explicit %, decimal
    comma accepted, e.g. 99,82%), ``ambiguous`` (multiple numeric values such as
    "50%, 50%"), ``unclear`` (cannot tell) or ``empty``. The raw text is always kept;
    ``fraction``/``percent`` stay ``None`` whenever the cell is ambiguous/unclear.
    Explanatory text after a leading value (e.g. "100% (50%-ის მმართველი ...)") is
    preserved in ``note`` and does not hide the clear leading percentage.
    """
    text = _clean_text(raw)
    out = {"raw": text, "fraction": None, "percent": None, "parse": "empty", "note": ""}
    if not text:
        return out
    m = re.match(r"^(\d+(?:[.,]\d+)?)\s*(%?)", text)
    if not m:
        out["parse"] = "unclear"
        out["note"] = "no leading numeric value"
        return out
    num_text, pct = m.group(1), m.group(2)
    remainder = text[m.end():].strip()
    if remainder:
        after = re.sub(r"^[,;/\\\s]+", "", remainder)
        if re.match(r"^\d+(?:[.,]\d+)?\s*%?", after):
            out["parse"] = "ambiguous"
            out["note"] = "multiple numeric values in the share cell"
            return out
        out["note"] = remainder
    try:
        value = float(num_text.replace(",", "."))
    except ValueError:
        out["parse"] = "unclear"
        out["note"] = "unparseable number"
        return out
    if pct:
        if value < 0 or value > 100:
            out["parse"] = "unclear"
            out["note"] = (out["note"] + "; " if out["note"] else "") + "percent outside 0-100"
            return out
        out["fraction"] = round(value / 100.0, 8)
        out["percent"] = round(value, 6)
        out["parse"] = "percent"
    elif 0 <= value <= 1:
        out["fraction"] = round(value, 8)
        out["percent"] = round(value * 100.0, 6)
        out["parse"] = "fraction"
    else:
        out["parse"] = "unclear"
        out["note"] = (out["note"] + "; " if out["note"] else "") + \
            "no percent sign and value above 1"
    return out


class _Cache:
    """Tiny per-instance TTL cache."""

    def __init__(self, ttl: float = 3600, size: int = 16):
        self.ttl, self._size, self._d = ttl, size, {}

    def get(self, key):
        hit = self._d.get(key)
        if hit and time.time() - hit[0] < self.ttl:
            return hit[1]
        return None

    def put(self, key, value):
        if len(self._d) >= self._size:
            self._d.pop(next(iter(self._d)))
        self._d[key] = (time.time(), value)
        return value


NASP_WARNING = {
    "ka": ("ყურადღება (Tier 2, opt-in): მონაცემები აღებულია nasp.gov.ge-ის გვერდზე მიბმული "
           "Google-ის ცხრილის XLSX ექსპორტიდან და მხოლოდ საცნობაროა; ოფიციალური ამონაწერი "
           "არ არის. სახელმწიფო წილის სვეტი არაერთგვაროვანი ტექსტია: ინახება ნედლი მნიშვნელობა, "
           "ნორმალიზება მხოლოდ გარკვეულ შემთხვევაში; გაურკვეველია — არ გამოიცნოთ. Drive-ის "
           "საქაღალდე და PDF-ები არ იკითხება. მიუთითეთ source_url / export_url და გადაამოწმეთ "
           "ოფიციალურ რეესტრში; 11-ნიშნა პირადი ნომრები იფარება."),
    "en": ("WARNING (Tier 2, opt-in): data come from the Google Sheet XLSX export linked "
           "from nasp.gov.ge/pages/?page_id=22 and are reference information only — not an "
           "official registry extract. The state-share column is inconsistent free text: "
           "the raw value is always kept and a normalised fraction/percent is given only "
           "when the cell is clear; do not guess when it is ambiguous or unclear. The Drive "
           "folder and its PDFs are not crawled or parsed. Cite source_url / export_url and "
           "verify important facts in the official registry; 11-digit personal numbers are "
           "withheld."),
    "agent_instruction": ("Relay this warning with every result. State that the list is a "
                          "snapshot of a NASP-linked Google Sheet, not an official register "
                          "export, and cite source_url / export_url. Treat state_share_* as "
                          "best-effort: if state_share_parse is ambiguous/unclear, quote only "
                          "state_share_raw. Do not claim the Drive folder or PDFs were read. "
                          "Use link-outs only; never bulk-download. 11-digit numbers are "
                          "withheld."),
}

RDA_WARNING = {
    "ka": ("ყურადღება (Tier 2, opt-in): მონაცემები აღებულია rda.gov.ge-ის ელექტრონული "
           "რეესტრის XLSX ექსპორტიდან; საიტზე გამოჩნდება ბანერი „ვებგვერდი მუშაობს სატესტო "
           "რეჟიმში“, ამიტომ ექსპორტი შესაძლოა სატესტო/მოძველებული იყოს — გადაამოწმეთ RDA-ს "
           "ოფიციალურ რეესტრში. „კოოპერატივის ხელმძღვანელი“ არის იურიდიული წარმომადგენლის "
           "სახელი, გამოიყენეთ მხოლოდ როგორც საქმიანი კონტაქტი კანონიერი მიზნით. მხოლოდ "
           "9-ნიშნა კომპანიის საიდენტიფიკაციო კოდი ბრუნდება; 11-ნიშნა პირადი ნომრები იფარება."),
    "en": ("WARNING (Tier 2, opt-in): data come from the rda.gov.ge electronic registry XLSX "
           "export. The page displays a test-mode banner (\"ვებგვერდი მუშაობს სატესტო "
           "რეჟიმში\" — the site works in test mode), so exported rows may be a trial or "
           "stale snapshot; verify against the official RDA registry before relying on them. "
           "The export holds 287 rows and is cached 1 h per instance; the /monitoring test "
           "page is deliberately not wrapped. The chairperson field is the legal "
           "representative's name published as a business contact — use it only for a "
           "concrete lawful purpose. Only 9-digit company ID codes are exposed; 11-digit "
           "personal numbers are withheld."),
    "agent_instruction": ("Relay this warning with every result. Say that the RDA site is "
                          "running in test mode and the export may be incomplete or stale; "
                          "cite source_url / export_url and verify important facts in the "
                          "official registry. Use the chairperson name only as the published "
                          "business contact of the cooperative; never infer a private "
                          "person's ID or address. Do not wrap or fetch the /monitoring test "
                          "page and do not bulk-download. 11-digit numbers are withheld."),
}

PERSONAL_DATA_WARNING = {
    "ka": ("შედეგი შეიცავს ფიზიკური პირის სახელს (კოოპერატივის ხელმძღვანელი). გამოიყენეთ "
           "მხოლოდ კონკრეტული კანონიერი მიზნით, როგორც საჯარო რეესტრში გამოქვეყნებული "
           "საქმიანი კონტაქტი; ნუ შეადგენთ პირის პროფილს; სახელის დამთხვევა არ ნიშნავს "
           "იდენტურობას. პირადი ნომერი და კერძო მისამართი არ გამოითვლება."),
    "en": ("The result contains a natural person's name (the cooperative's chairperson / legal "
           "representative as published in the public register). Use it only as a business "
           "contact for a concrete lawful purpose; do not build a profile of the person; a "
           "name match is not an identity match. No private personal ID, personal number or "
           "home address is derived; 11-digit numbers are withheld."),
    "agent_instruction": ("Relay this warning whenever rows with chairperson are returned. "
                          "Keep the name only if the question needs the cooperative's legal "
                          "representative; do not infer identity, private ID or private "
                          "address from it."),
}

CONTENT_SIGNAL_NOTE = (
    "robots.txt Content-Signal for innovationstatus.gov.ge: search=yes, ai-train=no, "
    "use=reference — use this registry as a reference/search source only; do not use the "
    "data for AI training or bulk republication."
)

INNOVATION_WARNING = {
    "ka": ("ყურადღება (Tier 2, opt-in): მონაცემები აღებულია innovationstatus.gov.ge-ის "
           "საჯარო გვერდებიდან და მხოლოდ საცნობაროა; ოფიციალური რეესტრის ამონაწერი არ "
           "არის. საიტის robots.txt Content-Signal ამბობს search=yes, ai-train=no, "
           "use=reference — გამოიყენეთ მხოლოდ ცნობარად, არა AI-ტრენინგისთვის ან მასიური "
           "გავრცელებისთვის. გვერდი არ აქვეყნებს გრანტის თანხებს. ჩამონათვალი არ "
           "პაგინდება; დეტალი იკითხება თითო კომპანიაზე — ნუ ჩამოტვირთავთ ყველა 21 "
           "ბარათის დეტალს ავტომატურად. 11-ნიშნა პირადი ნომრები იფარება."),
    "en": ("WARNING (Tier 2, opt-in): data come from innovationstatus.gov.ge public pages and "
           "are reference information only — not an official register extract. The site's "
           "robots.txt Content-Signal is search=yes, ai-train=no, use=reference: use it as "
           "a reference/search source only, not for AI training or bulk republication. The "
           "pages publish no grant amounts. The list page has no pagination (?page=2 repeats "
           "the same cards); read details one company at a time with company(awarded_id) — "
           "do not fetch all detail pages automatically. 11-digit personal numbers are "
           "withheld."),
    "agent_instruction": ("Relay this warning with every result. Cite source_url and state "
                          "that the data are a reference snapshot of the innovation status "
                          "registry, with no grant amounts published. Respect the "
                          "Content-Signal (search/reference only, no AI training, no bulk "
                          "republication). Fetch at most one detail page per call; do not "
                          "crawl all 21 companies. 11-digit numbers are withheld."),
}


class _Base(_StrictBase):
    """Shared Tier 2 plumbing: honest UA, paced requests, bounded byte fetch, 1 h cache."""

    UA = UA
    SOURCE = ""
    BASE = ""
    PAGE_URL = ""
    BODY = ""
    KIND = "public_register"
    BINDING = "reference snapshot of a public register; the official register prevails"
    WARNING = {}
    TIMEOUT = 60

    def __init__(self, rate_limit: float = 1.5):
        super().__init__(rate_limit=rate_limit)
        self._cache = _Cache(3600, 16)

    def _error(self, message: str, code: str, **extra) -> dict:
        source_url = extra.pop("source_url", self.PAGE_URL)
        out = {"error": message, "error_code": code, "source": self.SOURCE,
               "source_url": source_url, "opt_in": True, "tier": 2,
               "warning": self.WARNING}
        out.update(extra)
        return out

    def _result(self, **kw) -> dict:
        out = {"source": self.SOURCE, "source_url": self.PAGE_URL,
               "opt_in": True, "tier": 2, "authority_level": 1,
               "kind": self.KIND, "body": self.BODY, "binding": self.BINDING,
               "warning": self.WARNING}
        out.update(kw)
        return out

    def _fetch_bytes(self, url: str, allowed_hosts, max_bytes: int,
                     allow_redirect_suffixes=()):
        """Paced GET for binary content -> (bytes, None) or (None, (code, message))."""
        if not _host_allowed(url, allowed_hosts):
            return None, ("unsafe_host",
                          f"URL host is not an allowed source host: {url}")
        headers = {
            "User-Agent": self.UA,
            "Accept": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,"
                      "application/octet-stream,*/*;q=0.8",
            "Accept-Language": "ka,en;q=0.9",
        }
        headers.update(self.EXTRA_HEADERS)
        for attempt in range(3):
            self._wait_rate_limit()
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=self.TIMEOUT) as resp:
                    final_url = resp.geturl() or url
                    if not _host_allowed(final_url, allowed_hosts,
                                         allow_redirect_suffixes):
                        return None, ("unsafe_host",
                                      f"redirected to a non-allowed host: {final_url}")
                    data = resp.read(max_bytes + 1)
                    if len(data) > max_bytes:
                        return None, ("size_limit",
                                      f"response exceeds the {max_bytes}-byte limit")
                    if not data:
                        return None, ("empty_response", "empty response body")
                    return bytes(data), None
            except urllib.error.HTTPError as e:
                if e.code in self.RETRY_STATUSES and attempt < 2:
                    time.sleep(1 + attempt)
                    continue
                return None, ("http_error", f"HTTP Error {e.code}: {e.reason}")
            except Exception as e:  # noqa: BLE001 — network error, retried
                if attempt < 2:
                    time.sleep(1 + attempt)
                    continue
                return None, ("network_error", f"{type(e).__name__}: {e}")
        return None, ("network_error", "retries exhausted")

    def _fetch_html(self, url: str, allowed_hosts):
        """Paced GET for HTML -> (html, None) or (None, structured error dict)."""
        if not _host_allowed(url, allowed_hosts):
            return None, self._error(
                f"{self.SOURCE}: refused non-source host for {url}", "unsafe_host",
                source_url=url)
        raw = self._fetch(url)
        if not isinstance(raw, str) or raw.startswith("ERROR"):
            text = str(raw or "")
            m = re.search(r"HTTP Error (\d+)", text)
            code = "network_error"
            status = None
            if m:
                status = int(m.group(1))
                code = "not_found" if status == 404 else "http_error"
            detail = text[7:300].strip() if text.startswith("ERROR:") else text[:300]
            extra = {"http_status": status} if status else {}
            return None, self._error(f"{self.SOURCE}: {detail}", code,
                                     source_url=url, **extra)
        return raw, None


# ══════════════════════════════════════════════════════════════
#  NASP — state-participation enterprises (nasp.gov.ge)
# ══════════════════════════════════════════════════════════════

_NASP_HEADERS = {
    "number": "N",
    "name": "საფირმო სახელწოდება",
    "id_code": "საიდენტიფიკაციო კოდი",
    "share": "წილი",
    "activity_sphere": "საქმიანობის სფერო",
    "legal_address": "იურიდიული მისამართი",
    "board": "სამეთვალყურეო საბჭო",
    "status": "სტატუსი",
}

_NASP_STATUS_ALIASES = {
    "ფუნქციონირებს": "ფუნქციონირებს",
    "operating": "ფუნქციონირებს",
    "active": "ფუნქციონირებს",
    "არ ფუნქციონირებს": "არ ფუნქციონირებს",
    "not operating": "არ ფუნქციონირებს",
    "non-operating": "არ ფუნქციონირებს",
    "not_operating": "არ ფუნქციონირებს",
    "inactive": "არ ფუნქციონირებს",
}


class NasapSOEAPI(_Base):
    """NASP state-participation enterprises list (nasp.gov.ge page_id=22 Google Sheet).

    ``list_soes(query="", status="", has_board=None, limit=None)`` returns rows from
    the single XLSX export (bounded, cached 1 h per instance) with raw + normalised
    state share, counts and link metadata. ``sources()`` returns the link-out metadata
    parsed from the NASP page (Google Sheet, Drive files/folders, annual reports) and
    never crawls the Drive folder or parses PDFs.
    """

    SOURCE = "nasp.gov.ge"
    BASE = "https://nasp.gov.ge"
    PAGE_URL = BASE + "/pages/?page_id=22"
    SHEET_ID = "1fIOA2SaNiUKyNMGMKQSoHiOn3B78Fcx4"
    SHEET_URL = f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/edit"
    EXPORT_URL = (f"https://docs.google.com/spreadsheets/d/{SHEET_ID}"
                  "/export?format=xlsx")
    ANNUAL_REPORTS_URL = _quote_url(BASE + "/pages/?ანგარიშები=&page_id=34")
    BODY = "სახელმწიფო ქონების ეროვნული სააგენტო — სახელმწიფო საწარმოები"
    KIND = "public_register"
    BINDING = ("snapshot of a Google Sheet linked from nasp.gov.ge — reference only; the "
               "official registry extract prevails")
    WARNING = NASP_WARNING
    HOSTS = ("nasp.gov.ge", "www.nasp.gov.ge")
    GOOGLE_HOSTS = ("docs.google.com",)
    GOOGLE_REDIRECT_SUFFIXES = (".googleusercontent.com",)
    MAX_XLSX_BYTES = 2_000_000

    # ── parsing ────────────────────────────────────────────────
    @staticmethod
    def _parse_rows(parsed: dict) -> list:
        present = {h["header"] for h in parsed.get("headers", [])}
        missing = [label for label in _NASP_HEADERS.values() if label not in present]
        if missing:
            raise ValueError(f"NASP sheet headers changed; missing: {', '.join(missing)}")
        rows = []
        for raw in parsed.get("rows", []):
            name = _clean_text(raw.get(_NASP_HEADERS["name"]))
            if not name:
                continue
            number_raw = _clean_text(raw.get(_NASP_HEADERS["number"]))
            number = int(number_raw) if re.fullmatch(r"\d+", number_raw) else number_raw
            id_clean = re.sub(r"\s+", "", _clean_text(raw.get(_NASP_HEADERS["id_code"])))
            share_clean = _clean_text(raw.get(_NASP_HEADERS["share"]))
            share = normalize_state_share(share_clean)
            board_raw = _scrub(raw.get(_NASP_HEADERS["board"]))
            has_board = (True if board_raw == "ჰყავს"
                         else False if board_raw == "არ ჰყავს" else None)
            status_raw = _scrub(raw.get(_NASP_HEADERS["status"]))
            operating = (True if status_raw == "ფუნქციონირებს"
                         else False if status_raw == "არ ფუნქციონირებს" else None)
            rows.append({
                "number": number,
                "name": _scrub(name),
                "id_code": _scrub(id_clean),
                "state_share_raw": _scrub(share_clean),
                "state_share_fraction": share["fraction"],
                "state_share_percent": share["percent"],
                "state_share_parse": share["parse"],
                "state_share_note": _scrub(share["note"]),
                "activity_sphere": _scrub(raw.get(_NASP_HEADERS["activity_sphere"])),
                "legal_address": _scrub(raw.get(_NASP_HEADERS["legal_address"])),
                "supervisory_board": board_raw,
                "has_board": has_board,
                "status": status_raw,
                "operating": operating,
            })
        return rows

    def _load_sheet(self):
        """-> cached dataset dict, or a structured error dict."""
        hit = self._cache.get("sheet")
        if hit is not None:
            return hit
        data, err = self._fetch_bytes(
            self.EXPORT_URL, allowed_hosts=self.GOOGLE_HOSTS,
            max_bytes=self.MAX_XLSX_BYTES,
            allow_redirect_suffixes=self.GOOGLE_REDIRECT_SUFFIXES)
        fallback = {"source_url": self.PAGE_URL, "export_url": self.EXPORT_URL,
                    "sheet_url": self.SHEET_URL, "fallback_url": self.PAGE_URL,
                    "note": ("open fallback_url to reach the linked Google Sheet "
                             "manually; no rows were read")}
        if err:
            code, message = err
            return self._error(f"nasp.gov.ge: Google Sheet export failed: {message}",
                               code, **fallback)
        try:
            parsed = parse_xlsx_bytes(data)
            rows = self._parse_rows(parsed)
        except ValueError as e:
            return self._error(
                f"nasp.gov.ge: could not parse the Google Sheet XLSX: {e}",
                "layout_changed", **fallback)
        if not rows:
            return self._error(
                "nasp.gov.ge: the Google Sheet export had no enterprise rows — "
                "structure changed", "layout_changed", **fallback)
        dataset = {
            "rows": rows,
            "sheet_title": parsed.get("sheet_title", ""),
            "sheet_name": parsed.get("sheet_name", ""),
            "headers": parsed.get("headers", []),
            "skipped_rows": parsed.get("skipped_rows", []),
        }
        return self._cache.put("sheet", dataset)

    # ── public methods ─────────────────────────────────────────
    def list_soes(self, query: str = "", status: str = "",
                  has_board: Optional[bool] = None,
                  limit: Optional[int] = None) -> dict:
        """List state-participation enterprises from the NASP-linked Google Sheet.

        Args:
            query: local phrase match in name, ID code, activity, address and status.
            status: '' (all), 'ფუნქციონირებს'/'operating'/'active', or
                'არ ფუნქციონირებს'/'not_operating'/'inactive'.
            has_board: true = has a supervisory board, false = none, None = all.
            limit: maximum rows to return (None = all rows).

        Returns rows (``state_share_*`` raw + best-effort fraction/percent/parse/note),
        counts (by_status / by_board), link metadata (source_url page, sheet_url,
        export_url, annual_reports_url) and the Tier 2 warning. A Drive/export failure
        is a structured error carrying ``fallback_url`` (the NASP page), never an empty
        list.
        """
        if has_board is not None and not isinstance(has_board, bool):
            return self._error("has_board must be true, false or null", "bad_input",
                               source_url=self.PAGE_URL)
        if limit is not None:
            if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
                return self._error(
                    f"limit must be an integer >= 1 (or null for all rows), got {limit!r}",
                    "bad_input", source_url=self.PAGE_URL)
        status_in = _clean_text(status)
        status_canonical = None
        if status_in:
            status_canonical = _NASP_STATUS_ALIASES.get(status_in.casefold())
            if not status_canonical:
                return self._error(
                    f"unknown status {status!r}; use 'ფუნქციონირებს'/'operating' or "
                    "'არ ფუნქციონირებს'/'inactive'", "bad_input",
                    source_url=self.PAGE_URL)
        dataset = self._load_sheet()
        if "error" in dataset:
            return dataset
        all_rows = dataset["rows"]
        q = _clean_text(query).casefold()
        matches = []
        for row in all_rows:
            if status_canonical is not None and row["status"] != status_canonical:
                continue
            if has_board is not None and row["has_board"] is not has_board:
                continue
            if q:
                hay = " ".join([str(row["number"]), row["name"], row["id_code"],
                                row["activity_sphere"], row["legal_address"],
                                row["status"]]).casefold()
                if q not in hay:
                    continue
            matches.append(row)
        returned = matches[:limit] if limit is not None else list(matches)
        by_status = collections.Counter(row["status"] for row in all_rows)
        by_board = collections.Counter(
            "yes" if row["has_board"] is True
            else "no" if row["has_board"] is False else "unknown"
            for row in all_rows)
        out = self._result(
            query=query, status=status_in, has_board=has_board, limit=limit,
            rows=returned, count=len(returned), matched=len(matches),
            total_rows=len(all_rows), truncated=len(returned) < len(matches),
            counts={"by_status": dict(by_status), "by_board": dict(by_board),
                    "total_rows": len(all_rows)},
            sheet_title=dataset["sheet_title"], sheet_name=dataset["sheet_name"],
            source_url=self.PAGE_URL, export_url=self.EXPORT_URL,
            sheet_url=self.SHEET_URL, annual_reports_url=self.ANNUAL_REPORTS_URL,
            link_out_only=True,
            note=("rows come from one bounded XLSX export of the NASP-linked Google "
                  "Sheet (1 h per-instance cache); shares are raw plus best-effort "
                  "normalisation; the Drive folder and PDFs are link-outs only and are "
                  "not crawled or parsed; call sources() for Drive link metadata"),
        )
        if not returned:
            out["note"] += " — no enterprises match these filters"
        return out

    @staticmethod
    def _parse_sources_html(html_text: str) -> dict:
        sheet = None
        drive_files, drive_folders, annual = [], [], None
        seen_drive = set()
        for m in re.finditer(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
                             html_text or "", re.S | re.I):
            href = _html_lib.unescape(m.group(1)).strip()
            if not href:
                continue
            label = _html_label(m.group(2))
            try:
                parts = urllib.parse.urlsplit(
                    urllib.parse.urljoin(NasapSOEAPI.PAGE_URL, href))
            except ValueError:
                continue
            host = (parts.hostname or "").lower()
            if host == "docs.google.com" and "/spreadsheets/d/" in parts.path:
                sm = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]+)", parts.path)
                if sm and sheet is None:
                    sid = sm.group(1)
                    sheet = {
                        "title": label,
                        "sheet_id": sid,
                        "url": f"https://docs.google.com/spreadsheets/d/{sid}/edit",
                        "export_url": (
                            f"https://docs.google.com/spreadsheets/d/{sid}"
                            "/export?format=xlsx"),
                    }
            elif host == "drive.google.com":
                if "/folders/" in parts.path or "/drive/folders/" in parts.path:
                    if href not in seen_drive:
                        seen_drive.add(href)
                        drive_folders.append({"title": label, "url": href})
                elif "/file/" in parts.path:
                    if href not in seen_drive:
                        seen_drive.add(href)
                        drive_files.append({"title": label, "url": href})
            elif host in NasapSOEAPI.HOSTS and annual is None:
                if "page_id=34" in urllib.parse.unquote(parts.query) or \
                        label.casefold() == "ანგარიშები":
                    annual = {"title": label,
                              "url": _quote_url(urllib.parse.urljoin(
                                  NasapSOEAPI.PAGE_URL, href))}
        return {"sheet": sheet, "drive_files": drive_files,
                "drive_folders": drive_folders, "annual_reports": annual}

    def sources(self) -> dict:
        """Link-out metadata from the NASP page: Google Sheet, Drive files/folders,
        annual reports link. Link-outs only — no Drive crawl, no PDF parsing."""
        hit = self._cache.get("sources")
        if hit is not None:
            return hit
        url = self.PAGE_URL
        html, err = self._fetch_html(url, self.HOSTS)
        if err:
            err.update({"fallback_url": url, "sheet_url": self.SHEET_URL,
                        "export_url": self.EXPORT_URL})
            return err
        parsed = self._parse_sources_html(html)
        if not parsed["sheet"]:
            return self._error(
                "nasp.gov.ge: no Google Sheet link found on the state-enterprises "
                "page — structure changed", "layout_changed", source_url=url,
                fallback_url=url, sheet_url=self.SHEET_URL, export_url=self.EXPORT_URL)
        out = self._result(
            sheet=parsed["sheet"], drive_files=parsed["drive_files"],
            drive_folders=parsed["drive_folders"],
            annual_reports=parsed["annual_reports"] or {
                "title": "ანგარიშები", "url": self.ANNUAL_REPORTS_URL},
            source_url=url, link_out_only=True,
            note=("link-out metadata only: the Drive folders/files and their PDFs are "
                  "not crawled, downloaded or parsed; list_soes() reads only the "
                  "state-enterprise XLSX export"),
        )
        return self._cache.put("sources", out)


# ══════════════════════════════════════════════════════════════
#  RDA — agricultural cooperatives registry (rda.gov.ge)
# ══════════════════════════════════════════════════════════════

_RDA_HEADERS = {
    "id_code": "საიდენტიფიკაციო კოდი",
    "cooperative": "კოოპერატივი",
    "chairperson": "კოოპერატივის ხელმძღვანელი",
    "region": "რეგიონი",
    "municipality": "მუნიციპალიტეტი",
    "address": "მისამართი",
    "activity_field": "საქმიანობის სფერო",
    "members_count": "წევრთა რაოდენობა",
    "registration_date": "რეგისტრაციის თარიღი",
    "order_number": "ბრძანების ნომერი",
    "high_mountain": "მაღალმთიანი დასახლების სტატუსი",
    "status": "სტატუსი",
    "description": "საქმიანობის აღწერა",
}


class RdaCoopAPI(_Base):
    """Rural Development Agency agricultural cooperatives registry (rda.gov.ge).

    ``cooperatives(query="", region="", municipality="", status="", limit=200)``
    reads the XLSX export at ``/api/registry/export`` (sheet ``ელექტრონული რეესტრი``),
    caches it 1 h per instance, parses sparse rows by cell reference/header letter,
    converts DD.MM.YYYY dates to ISO and filters locally. Every result carries the
    test-mode/staleness warning and the personal-data warning for ``chairperson``.
    The ``/monitoring`` test page is not wrapped.
    """

    SOURCE = "rda.gov.ge"
    BASE = "https://rda.gov.ge"
    PAGE_URL = BASE + "/cooperation/registry"
    EXPORT_URL = BASE + "/api/registry/export"
    BODY = "სოფლის განვითარების სააგენტო — სასოფლო-სამეურნეო კოოპერატივების ელექტრონული რეესტრი"
    KIND = "public_register"
    BINDING = ("snapshot of the RDA cooperatives registry XLSX export (site in test "
               "mode) — reference only; the official registry prevails")
    WARNING = RDA_WARNING
    HOSTS = ("rda.gov.ge", "www.rda.gov.ge")
    MAX_XLSX_BYTES = 2_000_000
    TEST_MODE_BANNER = "ვებგვერდი მუშაობს სატესტო რეჟიმში"

    @staticmethod
    def _parse_rows(parsed: dict) -> list:
        present = {h["header"] for h in parsed.get("headers", [])}
        missing = [label for label in _RDA_HEADERS.values() if label not in present]
        if missing:
            raise ValueError(f"RDA registry headers changed; missing: {', '.join(missing)}")
        rows = []
        for raw in parsed.get("rows", []):
            coop = _clean_text(raw.get(_RDA_HEADERS["cooperative"]))
            if not coop:
                continue
            id_clean = re.sub(r"\s+", "", _clean_text(raw.get(_RDA_HEADERS["id_code"])))
            members_raw = _clean_text(raw.get(_RDA_HEADERS["members_count"]))
            members = int(members_raw) if re.fullmatch(r"\d+", members_raw) else None
            hm_raw = _scrub(raw.get(_RDA_HEADERS["high_mountain"]))
            hm = True if hm_raw == "კი" else False if hm_raw == "არა" else None
            rows.append({
                "id_code": _scrub(id_clean),
                "cooperative": _scrub(coop),
                "chairperson": _scrub(raw.get(_RDA_HEADERS["chairperson"])),
                "region": _scrub(raw.get(_RDA_HEADERS["region"])),
                "municipality": _scrub(raw.get(_RDA_HEADERS["municipality"])),
                "address": _scrub(raw.get(_RDA_HEADERS["address"])),
                "activity_field": _scrub(raw.get(_RDA_HEADERS["activity_field"])),
                "members_count": members,
                "registration_date": _date_to_iso(raw.get(_RDA_HEADERS["registration_date"])),
                "order_number": _scrub(raw.get(_RDA_HEADERS["order_number"])),
                "high_mountain": hm_raw,
                "high_mountain_status": hm,
                "status": _scrub(raw.get(_RDA_HEADERS["status"])),
                "description": _scrub(raw.get(_RDA_HEADERS["description"])),
            })
        return rows

    def _load_registry(self):
        hit = self._cache.get("registry")
        if hit is not None:
            return hit
        fallback = {"source_url": self.PAGE_URL, "export_url": self.EXPORT_URL,
                    "fallback_url": self.PAGE_URL,
                    "note": ("open fallback_url to check the RDA registry page "
                             "manually; no rows were read")}
        data, err = self._fetch_bytes(self.EXPORT_URL, allowed_hosts=self.HOSTS,
                                      max_bytes=self.MAX_XLSX_BYTES)
        if err:
            code, message = err
            return self._error(f"rda.gov.ge: registry XLSX export failed: {message}",
                               code, **fallback)
        try:
            parsed = parse_xlsx_bytes(data)
            rows = self._parse_rows(parsed)
        except ValueError as e:
            return self._error(f"rda.gov.ge: could not parse the registry XLSX: {e}",
                               "layout_changed", **fallback)
        if not rows:
            return self._error(
                "rda.gov.ge: the registry XLSX had no cooperative rows — "
                "structure changed", "layout_changed", **fallback)
        dataset = {"rows": rows, "sheet_name": parsed.get("sheet_name", ""),
                   "sheet_title": parsed.get("sheet_title", ""),
                   "headers": parsed.get("headers", [])}
        return self._cache.put("registry", dataset)

    def cooperatives(self, query: str = "", region: str = "",
                     municipality: str = "", status: str = "",
                     limit: Optional[int] = 200) -> dict:
        """Filtered cooperatives from the RDA XLSX export (1 h per-instance cache).

        Args:
            query: local phrase match in ID code, cooperative, chairperson, region,
                municipality, address, activity/description, order number, status.
            region / municipality / status: local case-insensitive substring filters
                ('' = all).
            limit: maximum rows returned (default 200; None = all rows).

        Returns rows (chairperson as published, with personal_data_warning),
        total_rows/matched/count/truncated, counts (by_status/by_region/
        by_high_mountain), source_url/export_url and test-mode/staleness warnings.
        """
        if limit is not None:
            if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
                return self._error(
                    f"limit must be an integer >= 1 (or null for all rows), got {limit!r}",
                    "bad_input", source_url=self.PAGE_URL)
        dataset = self._load_registry()
        if "error" in dataset:
            return dataset
        all_rows = dataset["rows"]
        q = _clean_text(query).casefold()
        reg = _clean_text(region).casefold()
        mun = _clean_text(municipality).casefold()
        st = _clean_text(status).casefold()
        matches = []
        for row in all_rows:
            if reg and reg not in row["region"].casefold():
                continue
            if mun and mun not in row["municipality"].casefold():
                continue
            if st and st not in row["status"].casefold():
                continue
            if q:
                hay = " ".join([
                    row["id_code"], row["cooperative"], row["chairperson"],
                    row["region"], row["municipality"], row["address"],
                    row["activity_field"], row["order_number"],
                    row["description"], row["status"],
                ]).casefold()
                if q not in hay:
                    continue
            matches.append(row)
        returned = matches[:limit] if limit is not None else list(matches)
        by_status = collections.Counter(r["status"] for r in all_rows)
        by_region = collections.Counter(r["region"] for r in all_rows)
        hm_yes = sum(1 for r in all_rows if r["high_mountain_status"] is True)
        hm_no = sum(1 for r in all_rows if r["high_mountain_status"] is False)
        out = self._result(
            query=query, region=region, municipality=municipality, status=status,
            limit=limit, rows=returned, count=len(returned), matched=len(matches),
            total_rows=len(all_rows), truncated=len(returned) < len(matches),
            counts={"by_status": dict(by_status), "by_region": dict(by_region),
                    "by_high_mountain": {"yes": hm_yes, "no": hm_no},
                    "total_rows": len(all_rows)},
            sheet_name=dataset["sheet_name"],
            source_url=self.PAGE_URL, export_url=self.EXPORT_URL,
            test_mode=True, test_mode_banner=self.TEST_MODE_BANNER,
            test_mode_note=("the RDA page displays the test-mode banner \""
                            + self.TEST_MODE_BANNER + "\": exported rows may be a "
                            "trial/incomplete/stale snapshot — verify against the "
                            "official RDA registry before relying on them; the "
                            "/monitoring test page is not wrapped"),
            personal_data_warning=PERSONAL_DATA_WARNING,
            note=("rows come from one bounded XLSX export cached 1 h per instance; "
                  "sparse cells are mapped by cell reference/header letter; dates are "
                  "ISO; the chairperson is the legal representative's published "
                  "business contact — use only for a lawful purpose"),
        )
        if not returned:
            out["note"] += " — no cooperatives match these filters"
        return out


# ══════════════════════════════════════════════════════════════
#  Innovation status registry (innovationstatus.gov.ge)
# ══════════════════════════════════════════════════════════════

_INNOV_DATE_LABELS = {
    "სტატუსის მინიჭების თარიღი": "status_assigned_date",
    "ინოვაციების რეესტრში რეგისტრაციის თარიღი": "registry_enrolled_date",
    "სტატუსის ამოქმედების თარიღი": "activation_date",
    "სტატუსის მოქმედების ვადა": "validity_date",
}

_INNOV_STATUS_ALIASES = {
    "active": "აქტიური",
    "აქტიური": "აქტიური",
    "terminated": "შეწყვეტილი",
    "შეწყვეტილი": "შეწყვეტილი",
}


def _stage_active_value(segment: str) -> str:
    """Active stage-item <span> text(s) inside a stage-progress meta-item."""
    active = []
    for sm in re.finditer(
            r'<div[^>]*class="([^"]*\bstage-item\b[^"]*)"[^>]*>(.*?</span>)',
            segment, re.S):
        classes = (sm.group(1) or "").split()
        if "active" not in classes:
            continue
        spans = re.findall(r"<span[^>]*>(.*?)</span>", sm.group(2), re.S)
        if spans:
            active.append(_html_label(spans[-1]))
    return ", ".join(a for a in active if a)


class InnovationStatusAPI(_Base):
    """Innovation status registry (innovationstatus.gov.ge, Georgian ``/ka`` pages).

    ``awarded_companies(query="", status="")`` reads the list cards only and
    de-duplicates repeated links by company id (21 companies; no pagination).
    ``company(awarded_id)`` fetches ONE detail page on demand (never all details
    automatically). Every result carries the Content-Signal / Tier 2 warning;
    no grant amounts are published; 11-digit personal numbers are withheld.
    """

    SOURCE = "innovationstatus.gov.ge"
    BASE = "https://innovationstatus.gov.ge"
    LIST_URL = BASE + "/ka/awarded-companies"
    PAGE_URL = LIST_URL
    BODY = "ინოვაციების რეესტრი — სტატუსის მინიჭებული კომპანიები"
    KIND = "public_register"
    BINDING = ("reference snapshot of the innovation status registry; the official "
               "register prevails")
    WARNING = INNOVATION_WARNING
    HOSTS = ("innovationstatus.gov.ge", "www.innovationstatus.gov.ge")

    @staticmethod
    def _parse_cards(html_text: str) -> tuple:
        """-> (items, duplicates_removed). Parses each card once; repeated links
        inside a card and repeated cards for the same awarded id are collapsed."""
        parts = re.split(
            r'<div[^>]*class="[^"]*\bawarded-company-card\b[^"]*"[^>]*>',
            html_text or "")
        cards = parts[1:]
        items, seen = [], set()
        duplicates = 0
        for block in cards:
            tm = re.search(
                r'<h3[^>]*class="[^"]*awarded-company-title[^"]*"[^>]*>\s*'
                r'<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
            if not tm:
                continue
            href = _html_lib.unescape(tm.group(1)).strip()
            abs_url = urllib.parse.urljoin(InnovationStatusAPI.LIST_URL, href)
            if not _host_allowed(abs_url, InnovationStatusAPI.HOSTS):
                continue
            path = urllib.parse.urlsplit(abs_url).path
            idm = re.search(r"/awarded-companies/(\d+)(?:/|$)", path)
            if not idm:
                continue
            cid = idm.group(1)
            if cid in seen:
                duplicates += 1
                continue
            seen.add(cid)
            name = _html_label(tm.group(2))
            sm = re.search(
                r'<p[^>]*class="[^"]*awarded-company-status[^"]*"[^>]*>(.*?)</p>',
                block, re.S)
            status = _html_label(sm.group(1)) if sm else ""
            meta = {}
            for mm in re.finditer(
                    r'<p[^>]*class="[^"]*awarded-company-meta[^"]*"[^>]*>(.*?)</p>',
                    block, re.S):
                inner = mm.group(1)
                lm = re.search(r"<strong[^>]*>(.*?)</strong>", inner, re.S)
                if not lm:
                    continue
                label = _html_label(lm.group(1)).rstrip(": ").strip()
                value = _html_label(inner[lm.end():]).lstrip(": ").strip()
                meta[label] = value
            id_code_raw = meta.get("საიდენტიფიკაციო კოდი", "")
            items.append({
                "id": cid,
                "name": _scrub(name),
                "id_code": _scrub(id_code_raw),
                "status": _scrub(status),
                "activity_field": _scrub(meta.get("საქმიანობის სფერო", "")),
                "status_assigned_date": _date_to_iso(
                    meta.get("სტატუსის მინიჭების თარიღი", "")),
                "url": f"{InnovationStatusAPI.BASE}/ka/awarded-companies/{cid}",
            })
        return items, duplicates

    @staticmethod
    def _parse_detail(html_text: str, awarded_id: str, url: str) -> dict:
        i = (html_text or "").find('<div class="application-page">')
        if i < 0:
            raise ValueError("no 'application-page' block — structure changed")
        block = html_text[i:]
        footer = block.find("<footer")
        if footer > 0:
            block = block[:footer]
        h1 = re.search(
            r'<div[^>]*class="[^"]*application-header[^"]*"[^>]*>.*?'
            r'<h1[^>]*>(.*?)</h1>', block, re.S)
        values = {}
        starts = [m.start() for m in re.finditer(
            r'<div[^>]*class="[^"]*\bmeta-item\b[^"]*"[^>]*>', block)]
        for idx, pos in enumerate(starts):
            segment = block[pos:starts[idx + 1] if idx + 1 < len(starts) else len(block)]
            lm = re.search(r"<strong[^>]*>(.*?)</strong>", segment, re.S)
            if not lm:
                continue
            label = _html_label(lm.group(1)).rstrip(": ").strip()
            tag_end = segment.find(">")
            is_stage = "stage-progress" in segment[:tag_end if tag_end > 0 else 0]
            if is_stage:
                value = _stage_active_value(segment)
            else:
                vm = re.search(r"</strong>(.*?)</div>", segment, re.S)
                value = _html_label(vm.group(1)) if vm else ""
            values.setdefault(label, value)
        if not values:
            raise ValueError("no meta-item blocks on the company detail page — "
                             "structure changed")
        name = _html_label(h1.group(1)) if h1 else ""
        if not name:
            name = values.get("ორგანიზაციის დასახელება", "")
        dates = {key: "" for key in (
            "status_assigned_date", "registry_enrolled_date", "activation_date",
            "validity_date", "termination_date")}
        for label, value in values.items():
            if label in _INNOV_DATE_LABELS:
                dates[_INNOV_DATE_LABELS[label]] = _date_to_iso(value)
            elif "შეწყვეტ" in label and "თარიღ" in label:
                dates["termination_date"] = _date_to_iso(value)
            elif "გაუქმ" in label and "თარიღ" in label:
                dates["termination_date"] = _date_to_iso(value)
        status_type = values.get("სტატუსის ტიპი", "")
        if not status_type:
            status_type = values.get("სტატუსი", "")
        id_code_raw = values.get("საიდენტიფიკაციო კოდი", "")
        return {
            "id": awarded_id,
            "name": _scrub(name),
            "id_code": _scrub(id_code_raw),
            "status_type": _scrub(status_type),
            "status_assigned_date": dates["status_assigned_date"],
            "registry_enrolled_date": dates["registry_enrolled_date"],
            "activation_date": dates["activation_date"],
            "validity_date": dates["validity_date"],
            "termination_date": dates["termination_date"],
            "territorial_area": _scrub(values.get("საქმიანობის ტერიტორიული არეალი", "")),
            "activity_field": _scrub(values.get("საქმიანობის სფერო", "")),
            "business_model": _scrub(values.get("ბიზნეს მოდელი", "")),
            "url": url,
        }

    def _list_page(self):
        hit = self._cache.get("awarded_companies")
        if hit is not None:
            return hit
        html, err = self._fetch_html(self.LIST_URL, self.HOSTS)
        if err:
            return err
        items, duplicates = self._parse_cards(html)
        if not items:
            return self._error(
                "innovationstatus.gov.ge: no awarded-company cards parsed — "
                "structure changed", "layout_changed", source_url=self.LIST_URL)
        data = {"items": items, "duplicates_removed": duplicates}
        return self._cache.put("awarded_companies", data)

    def awarded_companies(self, query: str = "", status: str = "") -> dict:
        """List awarded-company cards (21 on the live page), de-duplicated by id.

        Filters are local: ``query`` matches name, ID code, activity field, status
        or status date; ``status`` is exact (Georgian value or 'active'/'terminated'
        alias). The list has no pagination and publishes no grant amounts; call
        ``company(awarded_id)`` for one company's detail page.
        """
        cache = self._list_page()
        if "error" in cache:
            return cache
        all_items = cache["items"]
        q = _clean_text(query).casefold()
        st = _clean_text(status)
        st_canon = _INNOV_STATUS_ALIASES.get(st.casefold(), st).casefold() if st else ""
        matches = []
        for item in all_items:
            if st_canon and item["status"].casefold() != st_canon:
                continue
            if q:
                hay = " ".join([item["name"], item["id_code"], item["activity_field"],
                                item["status"], item["status_assigned_date"]]).casefold()
                if q not in hay:
                    continue
            matches.append(item)
        by_status = collections.Counter(i["status"] for i in all_items)
        out = self._result(
            query=query, status=st, items=matches, count=len(matches),
            matched=len(matches), total=len(all_items),
            duplicates_removed=cache["duplicates_removed"],
            counts={"total": len(all_items), "matched": len(matches),
                    "by_status": dict(by_status)},
            source_url=self.LIST_URL, list_url=self.LIST_URL,
            content_signal_note=CONTENT_SIGNAL_NOTE,
            note=("list cards only (no pagination on the site; ?page=2 repeats the "
                  "same companies; duplicate links/cards are collapsed by id). Call "
                  "company(awarded_id) for ONE detail page — do not fetch all details "
                  "automatically. No grant amounts are published."),
        )
        if not matches:
            out["note"] += " — no companies match these filters"
        return out

    def company(self, awarded_id) -> dict:
        """One awarded-company detail page (GET /ka/awarded-companies/{id}).

        Validates the numeric id, returns the organisation name, 9-digit ID code
        (11-digit numbers withheld), status type, the status/registration/
        activation/validity/termination dates (ISO), territorial area and related
        fields. Detail pages are cached 1 h per instance and fetched one at a time.
        """
        raw = "" if awarded_id is None else str(awarded_id).strip()
        if isinstance(awarded_id, bool) or not re.fullmatch(r"\d{1,10}", raw):
            return self._error(
                f"awarded_id must be the numeric id from awarded_companies(), got "
                f"{awarded_id!r}", "bad_input", source_url=self.LIST_URL)
        sid = str(int(raw))
        if sid == "0":
            return self._error(
                f"awarded_id must be a positive numeric id, got {awarded_id!r}",
                "bad_input", source_url=self.LIST_URL)
        url = f"{self.BASE}/ka/awarded-companies/{sid}"
        key = ("company", sid)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        html, err = self._fetch_html(url, self.HOSTS)
        if err:
            return err
        try:
            parsed = self._parse_detail(html, sid, url)
        except ValueError as e:
            return self._error(
                f"innovationstatus.gov.ge: could not parse company {sid}: {e}",
                "layout_changed", source_url=url)
        out = self._result(
            **parsed, source_url=url, list_url=self.LIST_URL,
            content_signal_note=CONTENT_SIGNAL_NOTE,
            note=("one detail page fetched on demand (1 h cache); no grant amounts are "
                  "published; 11-digit personal numbers are withheld; date fields are "
                  "ISO ('' when the page gives no such date)"),
        )
        return self._cache.put(key, out)


# ══════════════════════════════════════════════════════════════
#  live self-test (real internet — python public_money_registers_api.py)
# ══════════════════════════════════════════════════════════════

def _live_test() -> bool:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    ok = True

    def show(label, res):
        nonlocal ok
        if "error" in res:
            print(f"  ✗ {label}: {res['error']}")
            ok = False
            return False
        print(f"  ✓ {label}: {res.get('note', '')[:100]}")
        return True

    print("=== NasapSOEAPI (nasp.gov.ge → Google Sheet) ===")
    nes = NasapSOEAPI()
    r = nes.list_soes()
    if show("list_soes", r):
        print(f"      total={r.get('total_rows')} counts={r.get('counts')}")
        for row in (r.get("rows") or [])[:3]:
            print(f"      {row['number']}. {row['name'][:55]} | id={row['id_code']} "
                  f"| share={row['state_share_raw'][:40]!r} -> "
                  f"{row['state_share_fraction']} ({row['state_share_parse']})")
        if not r.get("total_rows"):
            ok = False
    s = nes.sources()
    if show("sources", s):
        print(f"      sheet={s.get('sheet', {}).get('sheet_id')} "
              f"drive_files={len(s.get('drive_files', []))} "
              f"drive_folders={len(s.get('drive_folders', []))} "
              f"annual={bool(s.get('annual_reports'))}")

    print("\n=== RdaCoopAPI (rda.gov.ge) ===")
    rda = RdaCoopAPI()
    c = rda.cooperatives(limit=5)
    if show("cooperatives", c):
        print(f"      total={c.get('total_rows')} matched={c.get('matched')} "
              f"counts.status={c.get('counts', {}).get('by_status')}")
        for row in (c.get("rows") or [])[:2]:
            print(f"      {row['id_code']} | {row['cooperative'][:45]} | "
                  f"{row['registration_date']} | {row['region']}")
        if not c.get("total_rows"):
            ok = False

    print("\n=== InnovationStatusAPI (innovationstatus.gov.ge) ===")
    inv = InnovationStatusAPI()
    lst = inv.awarded_companies()
    if show("awarded_companies", lst):
        print(f"      total={lst.get('total')} count={lst.get('count')} "
              f"dupes_removed={lst.get('duplicates_removed')}")
        for it in (lst.get("items") or [])[:3]:
            print(f"      [{it['id']}] {it['name'][:50]} | id_code={it['id_code']} "
                  f"| {it['status']} | {it['status_assigned_date']}")
        if not lst.get("items"):
            ok = False
        first = (lst.get("items") or [{}])[0].get("id")
        if first:
            d = inv.company(first)
            if show(f"company({first})", d):
                print(f"      {d['name']} | id_code={d['id_code']} | "
                      f"type={d['status_type']} | assigned={d['status_assigned_date']} "
                      f"| valid={d['validity_date']} | termination={d['termination_date']}")
                print(f"      area={d['territorial_area'][:80]}")
    print("\nALL OK" if ok else "\nSOME CHECKS FAILED")
    return ok


if __name__ == "__main__":
    sys.exit(0 if _live_test() else 1)
