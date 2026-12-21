#!/usr/bin/env python3
"""
fiscal_budget_api.py — Fiscal.ge open budget data + Ministry of Finance municipal budget XLSX
==============================================================================================
Zero dependencies (stdlib only; `pdf_text` is not needed). Same style as tbilisi_api.py /
tendermonitor_api.py: every class subclasses sao_api._StrictBase and talks through one small
transport (``_http``) with >= 1.5 s per-host pacing (class level, shared by all instances),
a per-instance 1 h cache and structured ``{error, error_code, warning}`` results. Nothing is
ever executed or evaluated; XLSX files are read with zipfile + ElementTree and JSON/CSV with
the standard library.

Reverse-engineered and live-verified 2026-12-21 (anonymous, read-only, polite single requests).

  Source                         Class            What
  -----------------------------  ---------------  ---------------------------------------------
  fiscal.ge/downloads/data/      FiscalBudgetAPI  CC BY 4.0 open budget downloads: national
                                                  expenditure (2004-2026), ministries and major
                                                  programmes (2004-2026), municipal expenditure
                                                  CSV (2015-2025, annual actuals) and catalogue.
  mof.ge/ka/FileList/List        MofBudgetAPI     Ministry of Finance public budget workbooks:
    ?page=1&id=79                                 71 municipality / autonomous-entity XLSX files
                                                  (2016-2025 actuals, 2026 plan, 2026 Jan-Sep
                                                  actuals; sheet per entity);
    ?page=1&id=82                                 6 annual functional-classification XLSX files
                                                  (2020-2025).

Fiscal.ge
---------
* robots.txt: ``User-agent: * / Allow: /``; every JSON carries ``licence: CC BY 4.0``,
  ``licenceUrl``, ``attribution`` (cite "Fiscal.ge, CC BY 4.0") and ``generatedAt``.
* ``national-expenditure.json`` (~0.57 MB): 322 observations 2004-2026, 14 series = total +
  13 public-field categories; 2026 is planned (``basis: planned``), earlier years actual.
* ``ministries.json`` (~3.3 MB): 1,587 observations 2004-2026, 69 series = total + 14
  administrative categories + 54 major programmes (>= GEL 100m); programme ids look like
  ``admin_program.09_01.f5bec61a``. The file contains totals AND their component rows —
  summing all rows double-counts; use ``level`` and ``parentSeriesId``.
* ``municipal-expenditure.csv`` (~0.83 MB; the JSON is ~14.8 MB so the CSV is preferred):
  7,865 annual actual rows 2015-2025 for 64 municipalities + the country aggregate. Exact
  fields: ``year,entity_id,row_type,category_id,functional_code,amount_gel,basis,source_id``.
  11 functional categories + total; totals (``row_type=total``) duplicate function rows.
  Explicit exclusions: functional codes 05/42/43/46/64 are not territorially attributable;
  no monthly/quarterly data, no individual capital projects, no procurement or beneficiary data.
  Entity names/slugs come from the dataset's entities in ``catalogue.json`` (entity ids are
  two-digit codes such as ``04`` = Tbilisi; country aggregate is ``country.georgia``).
* ``catalogue.json`` (~2.48 MB): metadata/licence/generatedAt, dataset summaries, series and
  entity lists, exclusions. Bounded reads (5-6 MB) are enforced.

Ministry of Finance municipal budget workbooks (mof.ge)
-------------------------------------------------------
* robots.txt answers 404 (no restriction); anonymous public-information disclosure, no explicit
  open licence stated — cite the Ministry and the file URL, and do not present it as CC BY.
* ``FileList/List?page=1&id=79`` is a ~330 KB HTML page with 71 XLSX links; each link appears
  twice (thumbnail + title download button) and is deduplicated; ``page=2`` returns identical
  content, so only page 1 is read. Files are NEVER downloaded in bulk — one municipality per
  call, cached after parsing.
* A municipal workbook has one sheet (named after the entity, e.g. "აფხაზეთი"). The header row
  looks like ``დასახელება | 2016 წლის ფაქტი | ... | 2025 წლის ფაქტი | 2026 წლის გეგმა |
  2026 წლის იანვარ-სექტემბრის ფაქტი`` followed by numeric cells (some empty), covering
  revenues, expenditures (incl. subsidies/grants/social/capital/liabilities), balances and a
  second budget-cash-flow reconciliation block. Cells are returned as numeric values with
  missing cells as None.
* A functional workbook (id=82) has a different layout: row A2 states the unit
  ("თანხა ათას ლარში" — amounts in thousands of GEL), a row of functional codes (7, 7.1,
  7.1.1, ...) above a row of Georgian labels, then one row per municipality plus a "ჯამი"
  total row.
* Unit handling: amounts are reported as published. If the worksheet has an explicit note
  (e.g. "თანხა ათას ლარში") the wrapper returns ``unit="thousand GEL"`` with
  ``unit_verified=True`` and the note; otherwise it returns ``unit=None``,
  ``unit_verified=False`` and a conservative ``unit_note`` reminding that MOF budget tables
  conventionally use thousands of GEL but the unit is unverified on that sheet.
* Personal data: no personal data is expected in these budget tables; every returned string
  still passes ``_scrub`` (11-digit numbers are withheld).

Usage:
    from fiscal_budget_api import FiscalBudgetAPI, MofBudgetAPI
    f = FiscalBudgetAPI()
    info = f.dataset_info()
    rows = f.national_expenditure(year=2025, category="education")
    m = f.municipal_expenditure(entity="Tbilisi", year=2025)
    mof = MofBudgetAPI()
    listing = mof.municipal_budget_list()
    b = mof.municipal_budget(municipality=3)          # or name substring / url
    funcs = mof.functional_budget_list()
    fb = mof.functional_budget(year=2025)
"""

import csv
import html as _html_lib
import io
import json
import math
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Optional

from sao_api import _StrictBase

__all__ = [
    "FiscalBudgetAPI", "MofBudgetAPI", "FISCAL_WARNING", "MOF_WARNING",
    "BudgetParseError", "parse_mof_xlsx", "parse_mof_file_list",
]

UA = "OrdoMCP/0.5 (+https://github.com/sitechfromgeorgia/ordo-mcp)"

FISCAL_DOWNLOADS_URL = "https://fiscal.ge/downloads/data/"
FISCAL_CATALOGUE_URL = FISCAL_DOWNLOADS_URL + "catalogue.json"
MOF_BASE = "https://mof.ge"
MOF_MUNICIPAL_LIST_URL = "https://mof.ge/ka/FileList/List?page=1&id=79"
MOF_FUNCTIONAL_LIST_URL = "https://mof.ge/ka/FileList/List?page=1&id=82"
MOF_MUNICIPAL_PAGE_URL = "https://mof.ge/ka/fl/avtonomiuri_respublikebis_da_munitsipalitetebis_biujeti"

FISCAL_WARNING = {
    "ka": ("ყურადღება: მონაცემებიაა fiscal.ge-ს ღია გადმოსაწერი ფაილებიდან, ლიცენზია CC BY 4.0 — "
           "მიუთითეთ ავტორი „Fiscal.ge, CC BY 4.0“ და წყარო. ლამაზი ფაილები შეიცავს ჯამებსაც და "
           "მათ შემადგენელ სტრიქონებსაც; მათი ერთად შეკრება არასწორ შედეგს იძლევა (გამოიყენეთ level და "
           "parentSeriesId). მუნიციპალური მონაცემები მხოლოდ წლიური ფაქტია 2015–2025 წლებში: არ არის "
           "თვიური/კვარტალური მონაცემები, ცალკეული კაპიტალური პროექტები ან ბენეფიციარები; კოდები "
           "05/42/43/46/64 გამორიცხულია."),
    "en": ("WARNING: data are fiscal.ge open downloads under CC BY 4.0 — cite 'Fiscal.ge, CC BY 4.0' "
           "and the source URL. Files contain totals and their component rows; summing all rows "
           "double-counts (use level and parentSeriesId). Municipal data are annual actuals only "
           "for 2015-2025: no monthly/quarterly data, no individual capital projects or "
           "beneficiaries; functional codes 05/42/43/46/64 are excluded."),
    "agent_instruction": ("Quote the dataset, source_url, licence ('CC BY 4.0'), attribution and "
                          "generated_at. Do not sum total rows with component rows. Do not imply "
                          "current-year execution or programme-level detail beyond the stated "
                          "coverage; use level/parentSeriesId to navigate series."),
}

MOF_WARNING = {
    "ka": ("ყურადღება: ეს არის საქართველოს ფინანსთა სამინისტროს საჯარო საბიუჯეტო სამუშაო წიგნები "
           "(mof.ge). საიტზე ღია ლიცენზია მითითებული არ არის — მიუთითეთ სამინისტრო და ფაილის URL. "
           "თანხები წარმოდგენილია ისე, როგორც ფურცელშია; საქართველოს ფინანსთა სამინისტროს "
           "ცხრილებში ჩვეულებრივ ათასი ლარია, მაგრამ ერთეული დადასტურებულია მხოლოდ მაშინ, როცა "
           "unit_verified=true (ფურცელზე არის შენიშვნა). ერთი ფაილი ერთი მოთხოვნით იტვირთება."),
    "en": ("WARNING: Ministry of Finance of Georgia public budget workbooks (mof.ge). No explicit "
           "open licence is stated on the site — cite the Ministry and the file URL. Amounts are "
           "shown as published; MOF budget tables conventionally use thousands of GEL, but the "
           "unit is verified only when unit_verified=true (the worksheet carries an explicit "
           "note). One file per call is downloaded; never bulk-download the list."),
    "agent_instruction": ("Cite the municipality/year and source_url. Check unit_verified and "
                          "unit_note before quoting amounts; if unit_verified is false, say the "
                          "unit is unverified on the worksheet (MOF convention: thousands of GEL). "
                          "Values are from the site's workbook, not an independently checked audit."),
}

MOF_SOURCE_NOTE = ("Official Ministry of Finance municipal/functional budget workbook downloaded "
                   "from mof.ge; public-information disclosure with no explicit open licence "
                   "stated on the site.")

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


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clean(fragment) -> str:
    """HTML fragment → single-line text."""
    if not fragment:
        return ""
    text = _html_lib.unescape(re.sub(r"<[^>]+>", " ", str(fragment)))
    text = text.replace("\u200b", "").replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def _text_arg(value, name: str):
    """Optional string filter: None/'' → '', str or number → stripped string."""
    if value is None:
        return "", ""
    if isinstance(value, bool):
        return None, f"{name} must be a string, got {value!r}"
    if isinstance(value, str):
        return value.strip(), ""
    if isinstance(value, (int, float)):
        return str(value).strip(), ""
    return None, f"{name} must be a string, got {type(value).__name__}"


def _year_arg(value):
    """Optional year filter → (int|None, error). Accepts a 4-digit int or digit string."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, ""
    raw = value
    if isinstance(value, bool):
        return None, f"year must be a 4-digit year (1900-2100) or empty, got {value!r}"
    if isinstance(value, int):
        y = value
    elif isinstance(value, str) and re.fullmatch(r"\d{4}", value.strip()):
        y = int(value.strip())
    else:
        return None, f"year must be a 4-digit year (1900-2100) or empty, got {raw!r}"
    if not 1900 <= y <= 2100:
        return None, f"year must be between 1900 and 2100, got {raw!r}"
    return y, ""


def _pagination_args(limit, offset, hi: int = 2000):
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= hi:
        return None, None, f"limit must be an integer 1..{hi}, got {limit!r}"
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        return None, None, f"offset must be a non-negative integer, got {offset!r}"
    return limit, offset, ""


def _page_fields(total: int, offset: int, returned: int, limit: int) -> dict:
    end = offset + returned
    more = end < total
    return {"total": total, "returned": returned, "limit": limit, "offset": offset,
            "has_more": more, "next_offset": end if more else None}


def _obs_year(obs: dict) -> Optional[int]:
    y = obs.get("year")
    if isinstance(y, bool):
        return None
    if isinstance(y, int):
        return y
    if isinstance(y, str) and y.strip().isdigit():
        return int(y.strip())
    return None


def _source_reviews(data: dict) -> list:
    """Compact unique [{source_id, last_reviewed_at}] from a dataset's ``sources``."""
    out, seen = [], set()
    for src in data.get("sources") or []:
        if not isinstance(src, dict):
            continue
        sid = src.get("sourceId") or src.get("source_id")
        if sid in seen:
            continue
        seen.add(sid)
        out.append({"source_id": sid, "last_reviewed_at": src.get("lastReviewedAt")
                    or src.get("last_reviewed_at")})
    return out


# ══════════════════════════════════════════════════════════════
#  shared transport: class-level pacing per host, cache
# ══════════════════════════════════════════════════════════════

class _BudgetBase(_StrictBase):
    """_StrictBase + one paced binary/text transport returning dicts and a 1 h instance cache.

    Pacing is shared per host across every instance in the process (>= MIN_INTERVAL). A
    definitive HTTP error is returned at once; 429/502/503/504 and network errors are retried.
    ``_http`` -> ``{"status", "headers", "body"}`` or ``{"error", "error_code", "status"?}``.
    """

    UA = UA
    MIN_INTERVAL = 1.5
    TIMEOUT = 90
    RETRY_STATUSES = (429, 502, 503, 504)
    TTL = 3600
    WARNING: dict = {}

    _host_lock = threading.Lock()
    _host_last: dict = {}

    def __init__(self, rate_limit: float = MIN_INTERVAL):
        super().__init__(rate_limit=rate_limit)
        self._cache = {}
        self.last_status = None
        self.last_headers = None

    def _pace(self, host: str):
        with _BudgetBase._host_lock:
            wait = self.rate_limit - (time.time() - _BudgetBase._host_last.get(host, 0.0))
            if wait > 0:
                time.sleep(wait)
            _BudgetBase._host_last[host] = time.time()

    def _cached(self, key, loader):
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < self.TTL:
            return hit[1]
        res = loader()
        if isinstance(res, dict) and "error" not in res:
            self._cache[key] = (time.time(), res)
        return res

    def _err(self, message: str, code: str = "bad_input", **extra) -> dict:
        out = {"error": message, "error_code": code, "warning": self.WARNING}
        out.update({k: v for k, v in extra.items() if v is not None})
        return _scrub(out)

    def _ok(self, **kw) -> dict:
        out = dict(kw)
        out.setdefault("warning", self.WARNING)
        return _scrub(out)

    def _transport_error(self, r: dict, source_url: str) -> dict:
        out = {"error": r.get("error", "request failed"),
               "error_code": r.get("error_code", "network_error"),
               "warning": self.WARNING, "source_url": source_url}
        if r.get("status") is not None:
            out["status"] = r.get("status")
        return _scrub(out)

    def _http(self, url: str, method: str = "GET", headers: Optional[dict] = None,
              timeout: Optional[int] = None, binary: bool = False, retries: int = 2,
              max_bytes: Optional[int] = None) -> dict:
        hdrs = {
            "User-Agent": self.UA,
            "Accept": ("application/json, text/csv;q=0.9, text/html;q=0.8, "
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;q=0.8, "
                       "*/*;q=0.7"),
            "Accept-Language": "ka,en;q=0.9",
        }
        if headers:
            hdrs.update(headers)
        host = (urllib.parse.urlsplit(url).netloc or "").lower()
        timeout = timeout or self.TIMEOUT
        for attempt in range(retries + 1):
            self._pace(host)
            try:
                req = urllib.request.Request(url, headers=hdrs, method=method)
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    status = getattr(resp, "status", None)
                    hdr_out = dict(resp.headers.items())
                    self.last_status = status
                    self.last_headers = hdr_out
                    if method == "HEAD":
                        return {"status": status, "headers": hdr_out,
                                "body": b"" if binary else ""}
                    if binary:
                        if max_bytes is not None:
                            cl = resp.headers.get("Content-Length")
                            if cl and str(cl).isdigit() and int(cl) > max_bytes:
                                return {"error": f"file {url} is too large to download safely "
                                        f"({cl} bytes > {max_bytes})",
                                        "error_code": "too_large", "status": status}
                            data = resp.read(max_bytes + 1)
                            if len(data) > max_bytes:
                                return {"error": f"file {url} exceeded the {max_bytes}-byte "
                                        f"download limit", "error_code": "too_large",
                                        "status": status}
                            return {"status": status, "headers": hdr_out, "body": data}
                        return {"status": status, "headers": hdr_out, "body": resp.read()}
                    raw = resp.read(max_bytes + 1) if max_bytes is not None else resp.read()
                    if max_bytes is not None and len(raw) > max_bytes:
                        return {"error": f"response {url} exceeded the {max_bytes}-byte "
                                f"read limit", "error_code": "too_large", "status": status}
                    return {"status": status, "headers": hdr_out,
                            "body": raw.decode("utf-8", errors="replace")}
            except urllib.error.HTTPError as e:
                self.last_status = e.code
                self.last_headers = dict(e.headers.items()) if e.headers else {}
                if attempt < retries and e.code in self.RETRY_STATUSES:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                if e.code == 404:
                    code = "not_found"
                    msg = f"{host or url} answered HTTP 404 (not found) for {url}"
                elif e.code in (401, 403):
                    code = "blocked"
                    msg = f"{host or url} answered HTTP {e.code} (access denied / blocked) for {url}"
                else:
                    code = "http_error"
                    msg = f"{host or url} answered HTTP {e.code} for {url}"
                return {"error": msg, "error_code": code, "status": e.code}
            except Exception as e:  # noqa: BLE001 — network timeout / DNS / TLS
                self.last_status = None
                self.last_headers = None
                if attempt < retries:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                return {"error": f"request failed for {url}: {type(e).__name__}: {e}",
                        "error_code": "network_error", "status": None}
        return {"error": f"request failed for {url}", "error_code": "network_error",
                "status": None}


# ══════════════════════════════════════════════════════════════
#  Fiscal.ge open budget data (CC BY 4.0)
# ══════════════════════════════════════════════════════════════

class FiscalBudgetAPI(_BudgetBase):
    """fiscal.ge open budget downloads — national, ministries/programmes and municipal expenditure."""

    BASE = FISCAL_DOWNLOADS_URL
    WARNING = FISCAL_WARNING
    TTL = 3600

    FILE_URLS = {
        "catalogue": FISCAL_CATALOGUE_URL,
        "national-expenditure": FISCAL_DOWNLOADS_URL + "national-expenditure.json",
        "ministries": FISCAL_DOWNLOADS_URL + "ministries.json",
        "municipal-expenditure.csv": FISCAL_DOWNLOADS_URL + "municipal-expenditure.csv",
    }
    DATASET_URLS = {
        "national-expenditure": {"json": FISCAL_DOWNLOADS_URL + "national-expenditure.json"},
        "ministries": {"json": FISCAL_DOWNLOADS_URL + "ministries.json"},
        "municipal-expenditure": {
            "csv": FISCAL_DOWNLOADS_URL + "municipal-expenditure.csv",
            "json": FISCAL_DOWNLOADS_URL + "municipal-expenditure.json",
        },
    }
    CORE_DATASETS = ("national-expenditure", "ministries", "municipal-expenditure")
    MAX_BYTES = {
        "catalogue": 6 * 1024 * 1024,
        "national-expenditure": 2 * 1024 * 1024,
        "ministries": 6 * 1024 * 1024,
        "municipal-expenditure.csv": 3 * 1024 * 1024,
    }

    CSV_FIELDS = ("year", "entity_id", "row_type", "category_id", "functional_code",
                  "amount_gel", "basis", "source_id")

    # ── loading helpers ─────────────────────────────────────────
    def _get_bytes(self, url: str, max_bytes: int):
        r = self._http(url, binary=True, max_bytes=max_bytes)
        if "error" in r:
            return None, self._transport_error(r, url)
        return r.get("body") or b"", None

    def _load_json_file(self, key: str, url: str, max_bytes: int) -> dict:
        def loader():
            data, err = self._get_bytes(url, max_bytes)
            if err:
                return err
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError as e:
                return self._err(f"{url}: response is not UTF-8 JSON — source layout changed? "
                                 f"({e})", "layout_changed", source_url=url)
            try:
                obj = json.loads(text)
            except (ValueError, TypeError) as e:
                return self._err(f"{url}: response is not valid JSON — source layout changed? "
                                 f"({e})", "layout_changed", source_url=url)
            if not isinstance(obj, dict):
                return self._err(f"{url}: expected a JSON object, got {type(obj).__name__}",
                                 "layout_changed", source_url=url)
            return obj
        return self._cached(key, loader)

    def _load_catalogue(self) -> dict:
        url = self.FILE_URLS["catalogue"]
        cat = self._load_json_file("fiscal:catalogue", url, self.MAX_BYTES["catalogue"])
        if "error" in cat:
            return cat
        if not isinstance(cat.get("datasets"), list):
            return self._err(f"{url}: catalogue.json has no datasets list — layout changed",
                             "layout_changed", source_url=url)
        return cat

    def _load_dataset(self, name: str) -> dict:
        url = self.FILE_URLS[name]
        data = self._load_json_file(f"fiscal:{name}", url, self.MAX_BYTES[name])
        if "error" in data:
            return data
        obs = data.get("observations")
        if not isinstance(obs, list):
            return self._err(f"{url}: dataset has no observations list — layout changed",
                             "layout_changed", source_url=url)
        for i, o in enumerate(obs):
            if not isinstance(o, dict) or "seriesId" not in o or "year" not in o \
                    or _obs_year(o) is None:
                return self._err(f"{url}: observation {i} is missing seriesId/year — layout "
                                 f"changed", "layout_changed", source_url=url)
        return data

    def _load_municipal_rows(self) -> dict:
        url = self.FILE_URLS["municipal-expenditure.csv"]

        def loader():
            data, err = self._get_bytes(url, self.MAX_BYTES["municipal-expenditure.csv"])
            if err:
                return err
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError as e:
                return self._err(f"{url}: CSV is not UTF-8 — source layout changed? ({e})",
                                 "layout_changed", source_url=url)
            if not text.strip():
                return self._err(f"{url}: empty CSV response — layout changed",
                                 "layout_changed", source_url=url)
            try:
                reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
                fields = reader.fieldnames or []
                missing = [f for f in self.CSV_FIELDS if f not in fields]
                if missing:
                    return self._err(f"{url}: CSV is missing expected columns {missing} — "
                                     f"layout changed (got {fields})", "layout_changed",
                                     source_url=url)
                rows = []
                for row_no, rec in enumerate(reader, start=2):
                    if None in rec or any(rec.get(f) is None for f in self.CSV_FIELDS):
                        return self._err(f"{url}: malformed CSV row {row_no} (wrong column "
                                         f"count) — layout changed", "layout_changed",
                                         source_url=url)
                    raw_year = str(rec["year"]).strip()
                    if not re.fullmatch(r"\d{4}", raw_year):
                        return self._err(f"{url}: CSV row {row_no} has a bad year "
                                         f"{rec['year']!r} — layout changed", "layout_changed",
                                         source_url=url)
                    raw_amount = str(rec["amount_gel"]).strip()
                    try:
                        amount = float(raw_amount)
                    except ValueError:
                        return self._err(f"{url}: CSV row {row_no} has a non-numeric amount_gel "
                                         f"{rec['amount_gel']!r} — layout changed",
                                         "layout_changed", source_url=url)
                    if not math.isfinite(amount):
                        return self._err(f"{url}: CSV row {row_no} has a non-finite amount_gel "
                                         f"— layout changed", "layout_changed", source_url=url)
                    rows.append({
                        "year": int(raw_year),
                        "entity_id": str(rec["entity_id"]).strip(),
                        "row_type": str(rec["row_type"]).strip(),
                        "category_id": str(rec["category_id"]).strip(),
                        "functional_code": str(rec["functional_code"]).strip(),
                        "amount_gel": amount,
                        "basis": str(rec["basis"]).strip(),
                        "source_id": str(rec["source_id"]).strip(),
                    })
            except csv.Error as e:
                return self._err(f"{url}: malformed CSV — layout changed? ({e})",
                                 "layout_changed", source_url=url)
            if not rows:
                return self._err(f"{url}: CSV has no data rows — layout changed",
                                 "layout_changed", source_url=url)
            return {"rows": rows, "source_url": url}
        return self._cached("fiscal:municipal-expenditure.csv", loader)

    @staticmethod
    def _municipal_meta(cat: dict):
        """Extract municipal entity/series maps from catalogue.json."""
        ds = None
        for d in cat.get("datasets") or []:
            if isinstance(d, dict) and d.get("datasetId") == "municipal-expenditure":
                ds = d
                break
        entities, entity_map = [], {}
        series, series_map = [], {}
        if ds:
            if isinstance(ds.get("entities"), list):
                entities = [e for e in ds["entities"] if isinstance(e, dict)]
                entity_map = {str(e.get("entityId")): e for e in entities}
            if isinstance(ds.get("series"), list):
                series = [s for s in ds["series"] if isinstance(s, dict)]
                series_map = {str(s.get("seriesId")): s for s in series}
        return ds or {}, entities, entity_map, series, series_map

    # ── catalogue / metadata ────────────────────────────────────
    def dataset_info(self) -> dict:
        """Metadata, licence, coverage and download URLs from fiscal.ge catalogue.json."""
        cat = self._load_catalogue()
        if "error" in cat:
            return cat
        datasets_by_id = {}
        for d in cat.get("datasets") or []:
            if isinstance(d, dict) and d.get("datasetId"):
                datasets_by_id[d["datasetId"]] = d
        exclusions = []
        for e in cat.get("exclusions") or []:
            if isinstance(e, dict):
                exclusions.append({"entity_id": e.get("entityId"),
                                   "reason": e.get("reason"),
                                   "reason_en": e.get("reasonEn")})
        out_datasets = []
        for ds_id in self.CORE_DATASETS:
            ds = datasets_by_id.get(ds_id)
            if not ds:
                continue
            series = ds.get("series") if isinstance(ds.get("series"), list) else []
            entities = ds.get("entities") if isinstance(ds.get("entities"), list) else None
            urls = self.DATASET_URLS.get(ds_id, {})
            item = {
                "dataset_id": ds_id,
                "label_ka": ds.get("labelKa", ""),
                "label_en": ds.get("labelEn", ""),
                "budget_scope": ds.get("budgetScope", ""),
                "years": ds.get("years"),
                "measures": ds.get("measures", []),
                "series_count": len(series),
                "entity_count": len(entities) if entities is not None else None,
                "urls": urls,
            }
            if urls:
                # the URL this wrapper reads for this dataset (CSV for municipal)
                item["source_url"] = urls.get("csv") or urls.get("json")
            if ds_id == "municipal-expenditure":
                item["entity_types"] = ds.get("entityTypes", [])
                item["exclusions_codes"] = [e["entity_id"] for e in exclusions
                                            if e.get("entity_id")]
                item["coverage_note"] = (
                    "Annual actuals 2015-2025 for 64 municipalities + the country aggregate "
                    "(65 entity ids in municipal-expenditure.csv; catalogue also lists 11 "
                    "regions). No monthly/quarterly data, no individual capital projects or "
                    "beneficiaries. Functional codes 05/42/43/46/64 are excluded.")
            out_datasets.append(item)
        if not out_datasets:
            return self._err("catalogue.json contains none of the wrapped fiscal.ge datasets "
                             "(national-expenditure, ministries, municipal-expenditure) — "
                             "layout changed", "layout_changed",
                             catalogue_url=self.FILE_URLS["catalogue"],
                             available_datasets=sorted(datasets_by_id))
        missing = [d for d in self.CORE_DATASETS if d not in datasets_by_id]
        return self._ok(
            publisher=cat.get("publisher"),
            licence=cat.get("licence"),
            licence_url=cat.get("licenceUrl"),
            attribution=cat.get("attribution"),
            schema_version=cat.get("schemaVersion"),
            data_version=cat.get("dataVersion"),
            release_commit=cat.get("releaseCommit"),
            generated_at=cat.get("generatedAt"),
            notice=cat.get("notice"),
            notice_en=cat.get("noticeEn"),
            catalogue_url=self.FILE_URLS["catalogue"],
            downloads_url=self.BASE,
            robots="robots.txt: User-agent: * / Allow: /",
            datasets=out_datasets,
            missing_wrapped_datasets=missing,
            exclusions=exclusions,
            coverage_note=(
                "national-expenditure 2004-2026 (2026 planned), ministries 2004-2026, "
                "municipal-expenditure 2015-2025 annual actuals only. Individual files list "
                "source review dates under sources[].lastReviewedAt; catalogue generatedAt is "
                "reported above."),
            source_review_note=("source review dates are returned by national_expenditure() "
                                "and ministries() from each dataset's sources[]"),
        )

    # ── national expenditure ────────────────────────────────────
    def national_expenditure(self, year: int | str = "", category: str = "",
                             limit: int = 200, offset: int = 0) -> dict:
        """State-budget expenditure observations (2004-2026, GEL).

        ``category`` matches a substring of seriesId, the Georgian/English series label or the
        level (case-insensitive); ``year`` filters one year. Returns the filter state, matched
        total, paginated rows and source/licence metadata. Rows include both the total and its
        component functions (``level`` / ``parentSeriesId``) — do not sum them together.
        """
        wy, err = _year_arg(year)
        if err:
            return self._err(err, "bad_input")
        limit, offset, err = _pagination_args(limit, offset)
        if err:
            return self._err(err, "bad_input")
        cat_q, err = _text_arg(category, "category")
        if err:
            return self._err(err, "bad_input")
        data = self._load_dataset("national-expenditure")
        if "error" in data:
            return data
        obs = data["observations"]
        cq = (cat_q or "").casefold()
        matched = []
        years_seen = set()
        for o in obs:
            y = _obs_year(o)
            if y is not None:
                years_seen.add(y)
            if wy is not None and y != wy:
                continue
            if cq:
                hay = (str(o.get("seriesId", "")), str(o.get("seriesLabelKa", "")),
                       str(o.get("seriesLabelEn", "")), str(o.get("level", "")))
                if not any(cq in h.casefold() for h in hay):
                    continue
            matched.append(o)
        total = len(matched)
        page = matched[offset:offset + limit]
        url = self.FILE_URLS["national-expenditure"]
        out = {
            "dataset": "national-expenditure",
            "source_url": url,
            "licence": data.get("licence"),
            "licence_url": data.get("licenceUrl"),
            "attribution": data.get("attribution"),
            "generated_at": data.get("generatedAt"),
            "source_reviews": _source_reviews(data),
            "applied": {"year": wy, "category": cat_q or None},
            "rows": page,
            "available_years": sorted(years_seen),
            "unit": "GEL",
            "unit_note": ("Amounts are in GEL as reported (each observation has unit 'GEL'). "
                          "Check each row's basis ('actual' or 'planned') and level; rows include "
                          "the total and its components — do not sum all rows."),
            "notice": data.get("notice"),
            "notice_en": data.get("noticeEn"),
            "caveats": data.get("caveats") if isinstance(data.get("caveats"), list) else [],
        }
        out.update(_page_fields(total, offset, len(page), limit))
        return self._ok(**out)

    # ── ministries / major programmes ───────────────────────────
    def ministries(self, year: int | str = "", query: str = "", programme: str = "",
                   limit: int = 200, offset: int = 0) -> dict:
        """Ministries and major-programme expenditure observations (2004-2026, GEL).

        ``query`` matches seriesId/labels/level/parentSeriesId; ``programme`` restricts to
        major-programme rows and matches the programme code/id or label (e.g. "09_01",
        "admin_program.09_01.f5bec61a" or a Georgian/English name substring). Returns the
        matched count, per-level summary, series metadata for matched series and paginated rows.
        """
        wy, err = _year_arg(year)
        if err:
            return self._err(err, "bad_input")
        limit, offset, err = _pagination_args(limit, offset)
        if err:
            return self._err(err, "bad_input")
        q, err = _text_arg(query, "query")
        if err:
            return self._err(err, "bad_input")
        prog, err = _text_arg(programme, "programme")
        if err:
            return self._err(err, "bad_input")
        data = self._load_dataset("ministries")
        if "error" in data:
            return data
        obs = data["observations"]
        qq = (q or "").casefold()
        pq = (prog or "").casefold()
        matched = []
        all_years = set()
        matched_years = set()
        for o in obs:
            y = _obs_year(o)
            if y is not None:
                all_years.add(y)
            if wy is not None and y != wy:
                continue
            if qq:
                hay = (str(o.get("seriesId", "")), str(o.get("seriesLabelKa", "")),
                       str(o.get("seriesLabelEn", "")), str(o.get("level", "")),
                       str(o.get("parentSeriesId") or ""))
                if not any(qq in h.casefold() for h in hay):
                    continue
            if pq:
                if o.get("level") != "major_program":
                    continue
                hay = (str(o.get("seriesId", "")), str(o.get("seriesLabelKa", "")),
                       str(o.get("seriesLabelEn", "")))
                if not any(pq in h.casefold() for h in hay):
                    continue
            matched.append(o)
            if _obs_year(o) is not None:
                matched_years.add(_obs_year(o))
        total = len(matched)
        page = matched[offset:offset + limit]
        series_ids = []
        seen_series = set()
        by_level = {}
        for o in matched:
            sid = o.get("seriesId")
            if sid not in seen_series:
                seen_series.add(sid)
                series_ids.append(sid)
            lvl = o.get("level") or "unknown"
            by_level[lvl] = by_level.get(lvl, 0) + 1
        cat_series = {}
        cat_block = data.get("catalogue")
        if isinstance(cat_block, dict) and isinstance(cat_block.get("series"), list):
            for s in cat_block["series"]:
                if isinstance(s, dict) and s.get("seriesId"):
                    cat_series[s["seriesId"]] = s
        first_obs = {}
        for o in matched:
            first_obs.setdefault(o.get("seriesId"), o)
        series_meta = []
        for sid in series_ids:
            s = cat_series.get(sid)
            if s:
                series_meta.append({
                    "series_id": sid,
                    "label_ka": s.get("labelKa", ""),
                    "label_en": s.get("labelEn", ""),
                    "level": s.get("level"),
                    "parent_series_id": s.get("parentSeriesId"),
                    "availability": s.get("availability"),
                    "years": s.get("years", []),
                })
            else:
                o = first_obs.get(sid, {})
                series_meta.append({
                    "series_id": sid,
                    "label_ka": o.get("seriesLabelKa", ""),
                    "label_en": o.get("seriesLabelEn", ""),
                    "level": o.get("level"),
                    "parent_series_id": o.get("parentSeriesId"),
                    "availability": None,
                    "years": [],
                })
        url = self.FILE_URLS["ministries"]
        out = {
            "dataset": "ministries",
            "source_url": url,
            "licence": data.get("licence"),
            "licence_url": data.get("licenceUrl"),
            "attribution": data.get("attribution"),
            "generated_at": data.get("generatedAt"),
            "source_reviews": _source_reviews(data),
            "applied": {"year": wy, "query": q or None, "programme": prog or None},
            "summary": {
                "matched_observations": total,
                "matched_series": len(series_ids),
                "by_level": by_level,
                "years": sorted(matched_years),
            },
            "available_years": sorted(all_years),
            "series": series_meta,
            "rows": page,
            "unit": "GEL",
            "unit_note": ("Amounts are in GEL as reported. The file contains totals, the 14 "
                          "administrative categories and major-programme rows; use level and "
                          "parentSeriesId — summing all rows double-counts."),
            "notice": data.get("notice"),
            "notice_en": data.get("noticeEn"),
            "caveats": data.get("caveats") if isinstance(data.get("caveats"), list) else [],
        }
        out.update(_page_fields(total, offset, len(page), limit))
        return self._ok(**out)

    # ── municipal expenditure (CSV) ─────────────────────────────
    def municipal_expenditure(self, entity: str = "", year: str = "", category: str = "",
                              functional_code: str = "", basis: str = "",
                              limit: int = 200, offset: int = 0) -> dict:
        """Municipal expenditure rows from municipal-expenditure.csv (2015-2025 annual actuals).

        ``entity`` matches a two-digit entity id (''04''/''4'' = Tbilisi) or a case-insensitive
        substring of the entity's Georgian/English name or slug from catalogue.json (e.g.
        "Tbilisi" or "თბილისი"); the country aggregate is ``country.georgia``. ``category``
        matches category_id or the Georgian/English series label; ``functional_code`` is an
        exact code such as ''7.9''; ``basis`` is an exact basis such as ''actual''.
        Returns exact live fields (plus entity/category labels), totals before pagination,
        exclusions and coverage notes. Total rows duplicate function rows — do not add them.
        """
        wy, err = _year_arg(year)
        if err:
            return self._err(err, "bad_input")
        limit, offset, err = _pagination_args(limit, offset)
        if err:
            return self._err(err, "bad_input")
        ent_q, err = _text_arg(entity, "entity")
        if err:
            return self._err(err, "bad_input")
        cat_q, err = _text_arg(category, "category")
        if err:
            return self._err(err, "bad_input")
        func_q, err = _text_arg(functional_code, "functional_code")
        if err:
            return self._err(err, "bad_input")
        basis_q, err = _text_arg(basis, "basis")
        if err:
            return self._err(err, "bad_input")
        loaded = self._load_municipal_rows()
        if "error" in loaded:
            return loaded
        cat = self._load_catalogue()
        if "error" in cat:
            return cat
        rows = loaded["rows"]
        ds, entities, entity_map, series, series_map = self._municipal_meta(cat)
        eq = (ent_q or "").casefold()
        cq = (cat_q or "").casefold()
        fq = (func_q or "").casefold()
        bq = (basis_q or "").casefold()
        matched = []
        for r in rows:
            if wy is not None and r["year"] != wy:
                continue
            if eq:
                e = entity_map.get(r["entity_id"], {})
                if eq.isdigit() and r["entity_id"].isdigit():
                    if int(eq) != int(r["entity_id"]):
                        continue
                else:
                    hay = (r["entity_id"], str(e.get("labelKa") or ""),
                           str(e.get("labelEn") or ""), str(e.get("entitySlug") or ""))
                    if not any(eq in h.casefold() for h in hay):
                        continue
            if cq:
                s = series_map.get(r["category_id"], {})
                hay = (r["category_id"], str(s.get("labelKa") or ""),
                       str(s.get("labelEn") or ""))
                if not any(cq in h.casefold() for h in hay):
                    continue
            if fq and r["functional_code"].casefold() != fq:
                continue
            if bq and r["basis"].casefold() != bq:
                continue
            matched.append(r)
        total = len(matched)
        page_in = matched[offset:offset + limit]
        page = []
        for r in page_in:
            e = entity_map.get(r["entity_id"], {})
            s = series_map.get(r["category_id"], {})
            row = dict(r)
            row.update({
                "entity_label_ka": e.get("labelKa"),
                "entity_label_en": e.get("labelEn"),
                "entity_slug": e.get("entitySlug"),
                "category_label_ka": s.get("labelKa"),
                "category_label_en": s.get("labelEn"),
            })
            page.append(row)
        sum_all = round(sum(r["amount_gel"] for r in matched), 2)
        by_type = {}
        for r in matched:
            by_type[r["row_type"]] = round(by_type.get(r["row_type"], 0.0)
                                           + r["amount_gel"], 2)
        exclusions = []
        for e in cat.get("exclusions") or []:
            if isinstance(e, dict):
                exclusions.append({"entity_id": e.get("entityId"),
                                   "reason": e.get("reason"),
                                   "reason_en": e.get("reasonEn")})
        excluded_codes = [e["entity_id"] for e in exclusions if e.get("entity_id")]
        all_entities = sorted({r["entity_id"] for r in rows})
        all_years = sorted({r["year"] for r in rows})
        all_basis = sorted({r["basis"] for r in rows})
        all_types = sorted({r["row_type"] for r in rows})
        url_csv = self.FILE_URLS["municipal-expenditure.csv"]
        out = {
            "dataset": "municipal-expenditure",
            "source_url": url_csv,
            "source_urls": self.DATASET_URLS["municipal-expenditure"],
            "licence": cat.get("licence"),
            "licence_url": cat.get("licenceUrl"),
            "attribution": cat.get("attribution"),
            "generated_at": cat.get("generatedAt"),
            "applied": {"entity": ent_q or None, "year": wy, "category": cat_q or None,
                        "functional_code": func_q or None, "basis": basis_q or None},
            "rows": page,
            "totals": {
                "scope": "all matched rows before limit/offset",
                "matched_rows": total,
                "sum_amount_gel": sum_all,
                "by_row_type": by_type,
                "note": ("Includes total rows and their component function rows; do not add "
                         "total rows and function rows together."),
            },
            "available_years": all_years,
            "coverage": {
                "years": ds.get("years"),
                "engine_years_with_data": all_years,
                "basis": all_basis,
                "row_types": all_types,
                "entity_count": len(all_entities),
                "row_count": len(rows),
                "catalogue_entity_count": len(entities),
                "entity_types": ds.get("entityTypes", []),
                "measures": ds.get("measures", []),
            },
            "limitations": [
                "Annual actuals only (2015-2025): no monthly or quarterly data.",
                "No individual capital projects, procurement transactions or beneficiary-level "
                "data.",
                "Functional codes %s are excluded (not territorially attributable)."
                % ("/".join(excluded_codes) if excluded_codes else "05/42/43/46/64"),
                "row_type='total' rows duplicate the component function rows; do not sum both.",
            ],
            "exclusions": exclusions,
            "unit": "GEL",
            "unit_note": ("amount_gel is in GEL as published in the CSV; data cover 64 "
                          "municipalities plus the country aggregate."),
        }
        out.update(_page_fields(total, offset, len(page), limit))
        return self._ok(**out)


# ══════════════════════════════════════════════════════════════
#  XLSX reader (stdlib zipfile + ElementTree) + MOF layout parsers
# ══════════════════════════════════════════════════════════════

_XLSX_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_OFFICE_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


class BudgetParseError(ValueError):
    """Downloaded workbook is not a readable XLSX or not the expected MOF layout."""

    def __init__(self, message: str, error_code: str = "layout_changed"):
        super().__init__(message)
        self.error_code = error_code


def _xlsx_col_row(ref: str) -> tuple:
    m = re.fullmatch(r"([A-Za-z]+)(\d+)", ref or "")
    if not m:
        raise ValueError(f"bad cell reference {ref!r}")
    col = 0
    for ch in m.group(1).upper():
        col = col * 26 + (ord(ch) - 64)
    return col, int(m.group(2))


def _xlsx_col_index(ref: str) -> int:
    return _xlsx_col_row(ref)[0]


def _xlsx_col_letter(index: int) -> str:
    out = ""
    while index > 0:
        index, rem = divmod(index - 1, 26)
        out = chr(65 + rem) + out
    return out


def _xlsx_cell_text(cell_el, shared: list) -> str:
    ctype = cell_el.get("t")
    if ctype == "inlineStr":
        is_el = cell_el.find(f"{{{_XLSX_NS}}}is")
        if is_el is None:
            return ""
        return "".join(t.text or "" for t in is_el.iter(f"{{{_XLSX_NS}}}t"))
    v_el = cell_el.find(f"{{{_XLSX_NS}}}v")
    if v_el is None or v_el.text is None:
        return ""
    raw = v_el.text
    if ctype == "s":
        try:
            return shared[int(raw)]
        except (ValueError, IndexError):
            return ""
    if ctype == "b":
        return "TRUE" if raw == "1" else "FALSE"
    return raw


def _read_xlsx_book(data: bytes) -> dict:
    """Read the first worksheet of an XLSX file (sheet selection via workbook relationships).

    Returns ``{"sheet_name", "sheet_names", "rows": [(row_number, {col_index: text})]}``.
    Raises BudgetParseError(error_code="zip_error") for a non-ZIP/corrupt/legacy file and
    error_code="too_large" when the uncompressed XML exceeds 50 MB.
    """
    if not isinstance(data, (bytes, bytearray)):
        raise BudgetParseError("XLSX content must be bytes", "zip_error")
    data = bytes(data)
    if not data:
        raise BudgetParseError("empty response — not an XLSX file", "zip_error")
    if data[:4] == b"\xd0\xcf\x11\xe0":
        raise BudgetParseError("legacy .xls (OLE BIFF) is not an XLSX file — only .xlsx is "
                               "supported", "zip_error")
    if not data.startswith(b"PK\x03\x04"):
        raise BudgetParseError(f"not an XLSX (ZIP) file — magic {data[:4].hex()!r}", "zip_error")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise BudgetParseError(f"invalid XLSX archive: {e}", "zip_error")
    with zf as z:
        names = set(z.namelist())
        if "xl/workbook.xml" not in names:
            raise BudgetParseError("XLSX has no xl/workbook.xml", "zip_error")
        uncompressed = sum(info.file_size for info in z.infolist()
                           if info.filename.startswith("xl/"))
        if uncompressed > 50 * 1024 * 1024:
            raise BudgetParseError(f"XLSX worksheet XML is too large to parse safely "
                                   f"({uncompressed} bytes uncompressed)", "too_large")
        try:
            wb = ET.fromstring(z.read("xl/workbook.xml"))
        except ET.ParseError as e:
            raise BudgetParseError(f"invalid xl/workbook.xml: {e}", "zip_error")
        sheet_els = wb.findall(f".//{{{_XLSX_NS}}}sheets/{{{_XLSX_NS}}}sheet")
        if not sheet_els:
            raise BudgetParseError("XLSX workbook has no sheets", "layout_changed")
        rels = {}
        if "xl/_rels/workbook.xml.rels" in names:
            try:
                rel_root = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
            except ET.ParseError:
                rel_root = None
            if rel_root is not None:
                for rel in rel_root.findall(f"{{{_REL_NS}}}Relationship"):
                    rid = rel.get("Id")
                    target = (rel.get("Target") or "").replace("\\", "/").lstrip("/")
                    if not rid or not target:
                        continue
                    rels[rid] = target if target.startswith("xl/") else "xl/" + target
        sheet_defs = []
        for idx, s in enumerate(sheet_els, start=1):
            sname = s.get("name") or f"Sheet{idx}"
            rid = s.get(f"{{{_OFFICE_REL_NS}}}id") or ""
            target = rels.get(rid)
            if not target or target not in names:
                cand = f"xl/worksheets/sheet{idx}.xml"
                target = cand if cand in names else None
            if target:
                sheet_defs.append((sname, target))
        if not sheet_defs:
            raise BudgetParseError("XLSX workbook has no readable worksheet part", "zip_error")
        shared = []
        if "xl/sharedStrings.xml" in names:
            try:
                ss_root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            except ET.ParseError as e:
                raise BudgetParseError(f"invalid xl/sharedStrings.xml: {e}", "zip_error")
            for si in ss_root.findall(f"{{{_XLSX_NS}}}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{_XLSX_NS}}}t")))
        sheet_name, sheet_path = sheet_defs[0]
        try:
            sheet_root = ET.fromstring(z.read(sheet_path))
        except ET.ParseError as e:
            raise BudgetParseError(f"invalid worksheet XML {sheet_path}: {e}", "layout_changed")
        rows = []
        for row_el in sheet_root.findall(f".//{{{_XLSX_NS}}}sheetData/{{{_XLSX_NS}}}row"):
            try:
                rnum = int(row_el.get("r"))
            except (TypeError, ValueError):
                rnum = rows[-1][0] + 1 if rows else 1
            cells = {}
            fallback_col = 0
            for c_el in row_el.findall(f"{{{_XLSX_NS}}}c"):
                fallback_col += 1
                ref = c_el.get("r") or ""
                try:
                    col = _xlsx_col_index(ref) if ref else fallback_col
                except ValueError:
                    col = fallback_col
                txt = _xlsx_cell_text(c_el, shared)
                if txt is None:
                    continue
                txt = txt.strip()
                if txt:
                    cells[col] = txt
            if cells:
                rows.append((rnum, cells))
        return {"sheet_name": sheet_name, "sheet_names": [n for n, _ in sheet_defs],
                "rows": rows}


def _amount_value(raw: Optional[str]):
    """Numeric cell text → float, empty → None, unexpected non-numeric → stripped text."""
    if raw is None:
        return None
    s = str(raw).replace("\xa0", " ").strip()
    if not s:
        return None
    if re.fullmatch(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", s):
        try:
            v = float(s)
            if math.isfinite(v):
                return v
        except ValueError:
            pass
    return s


def _detect_unit_note(book: dict) -> dict:
    """Look for an explicit worksheet unit note; otherwise return a conservative convention note."""
    texts = []
    for _, cells in book["rows"]:
        for val in cells.values():
            if isinstance(val, str) and val.strip():
                texts.append(val.strip())
    for t in texts:
        low = t.casefold()
        if "ათას" in low and "ლარ" in low:
            return {"unit": "thousand GEL", "verified": True, "source_text": t,
                    "note": ("Worksheet states %r: amounts are in thousands of GEL "
                             "(1,000 GEL)." % t)}
        if "მილიონ" in low and "ლარ" in low:
            return {"unit": "million GEL", "verified": True, "source_text": t,
                    "note": "Worksheet states %r: amounts are in millions of GEL." % t}
        if "ლარში" in low and "ათას" not in low and "მილიონ" not in low:
            return {"unit": "GEL", "verified": True, "source_text": t,
                    "note": "Worksheet states %r: amounts are in GEL." % t}
    return {
        "unit": None,
        "verified": False,
        "source_text": None,
        "note": ("No explicit unit note found on this worksheet. Ministry of Finance budget "
                 "workbooks conventionally report amounts in thousands of GEL (1,000 GEL); "
                 "verify against the official source before quoting values."),
    }


def _municipal_year_cols(cells: dict) -> dict:
    """Year/measure header columns in a municipal-budget header row."""
    out = {}
    for col, val in cells.items():
        s = str(val).strip()
        if not s:
            continue
        low = s.casefold()
        m = re.search(r"((?:19|20)\d{2})\s*წლის", s)
        if m and ("ფაქტ" in low or "გეგმ" in low or "fact" in low or "plan" in low):
            out[col] = s
    return out


def _build_year_headers(cells: dict, year_cols: dict, label_col: int) -> list:
    headers = [{"column": _xlsx_col_letter(label_col),
                "label": str(cells.get(label_col, "")).strip(),
                "role": "label"}]
    used = set()
    for col in sorted(year_cols):
        text = str(cells[col]).strip()
        m = re.search(r"((?:19|20)\d{2})", text)
        year = int(m.group(1)) if m else None
        low = text.casefold()
        if "ფაქტ" in low or "fact" in low:
            measure = "actual"
        elif "გეგმ" in low or "plan" in low:
            measure = "plan"
        else:
            measure = "unknown"
        if "იანვარ" in low and "სექტემბ" in low:
            period = "jan_sep"
        else:
            period = "annual"
        key = text
        if key in used:
            key = f"{text} [{_xlsx_col_letter(col)}]"
        used.add(key)
        headers.append({"column": _xlsx_col_letter(col), "label": key, "header": text,
                        "role": "year", "year": year, "measure": measure, "period": period})
    return headers


def _parse_municipal_book(book: dict) -> Optional[dict]:
    """Parse the municipal-budget worksheet layout; None when the layout isn't recognised."""
    rows = book["rows"]
    sections = []
    current = None
    preamble = []
    for rnum, cells in rows:
        year_cols = _municipal_year_cols(cells)
        label_col = None
        if year_cols:
            label_col = max((c for c in cells
                             if c < min(year_cols) and str(cells[c]).strip()), default=None)
        if year_cols and label_col is not None:
            headers = _build_year_headers(cells, year_cols, label_col)
            col_keys = {}
            for h in headers:
                if h["role"] == "year":
                    # map the column back to its header key
                    for c, val in cells.items():
                        if _xlsx_col_letter(c) == h["column"]:
                            col_keys[c] = h["label"]
                            break
            current = {"header_row": rnum, "label_col": label_col, "headers": headers,
                       "col_keys": col_keys, "line_items": []}
            sections.append(current)
            continue
        if current is None:
            preamble.append((rnum, cells))
            continue
        label = str(cells.get(current["label_col"], "")).strip()
        if not label:
            continue
        values = {}
        for col, key in current["col_keys"].items():
            raw = cells.get(col)
            values[key] = None if raw is None or str(raw).strip() == "" \
                else _amount_value(str(raw))
        if not any(v is not None for v in values.values()):
            # footnote / link rows below the table (e.g. "მაცნედან ლინკი")
            continue
        current["line_items"].append({"row": rnum, "label": label, "values": values})
    sections = [s for s in sections if s["line_items"]]
    if not sections:
        return None
    title = None
    first_label_col = sections[0]["label_col"]
    for _, cells in preamble:
        val = str(cells.get(first_label_col, "")).strip()
        if val and len(val) > 1:
            title = val
            break
    if title is None:
        for _, cells in preamble:
            for col in sorted(cells):
                val = str(cells[col]).strip()
                if len(val) > 1:
                    title = val
                    break
            if title:
                break
    unit = _detect_unit_note(book)
    cleaned = []
    for s in sections:
        cleaned.append({"header_row": s["header_row"], "headers": s["headers"],
                        "line_items": s["line_items"]})
    primary = cleaned[0]
    return {
        "layout": "municipal_budget",
        "sheet": book["sheet_name"],
        "sheet_names": book["sheet_names"],
        "title": title or book["sheet_name"],
        "header_row": primary["header_row"],
        "header_rows": [s["header_row"] for s in cleaned],
        "headers": primary["headers"],
        "line_items": primary["line_items"],
        "line_item_count": len(primary["line_items"]),
        "section_count": len(cleaned),
        "other_sections": cleaned[1:],
        "unit": unit["unit"],
        "unit_verified": unit["verified"],
        "unit_note": unit["note"],
        "worksheet_note": unit["source_text"],
    }


def _parse_functional_book(book: dict) -> Optional[dict]:
    """Parse the functional-classification worksheet layout; None when not recognised."""
    rows = book["rows"]
    code_idx = None
    label_col = None
    for idx, (_, cells) in enumerate(rows):
        for col, val in sorted(cells.items()):
            s = str(val).casefold()
            if "ფუნქცი" in s and "კოდი" in s:
                code_idx = idx
                label_col = col
                break
        if code_idx is not None:
            break
    if code_idx is None or label_col is None:
        return None
    code_rnum, code_cells = rows[code_idx]
    code_cols = sorted(c for c in code_cells if c > label_col and str(code_cells[c]).strip())
    if not code_cols:
        raise BudgetParseError("functional layout: code header row has no code columns",
                               "layout_changed")
    if code_idx + 1 >= len(rows):
        raise BudgetParseError("functional layout: missing names row under the code row",
                               "layout_changed")
    name_rnum, name_cells = rows[code_idx + 1]
    columns = []
    code_keys = []
    used_codes = set()
    for c in code_cols:
        code = str(code_cells[c]).strip()
        key = code
        if key in used_codes:
            key = f"{code} [{_xlsx_col_letter(c)}]"
        used_codes.add(key)
        code_keys.append(key)
        columns.append({"column": _xlsx_col_letter(c), "code": key,
                        "source_code": code,
                        "label": str(name_cells.get(c, "")).strip()})
    data_rows = []
    total_row = None
    for rnum, cells in rows[code_idx + 2:]:
        entity = str(cells.get(label_col, "")).strip()
        if not entity:
            continue
        values = {}
        for c, key in zip(code_cols, code_keys):
            raw = cells.get(c)
            values[key] = None if raw is None or str(raw).strip() == "" \
                else _amount_value(str(raw))
        if entity.casefold() == "ჯამი":
            total_row = {"row": rnum, "label": entity, "values": values}
            continue
        if not any(v is not None for v in values.values()):
            continue
        idx_raw = str(cells.get(label_col - 1, "")).strip() if label_col > 1 else ""
        index = int(idx_raw) if idx_raw.isdigit() else (idx_raw or None)
        data_rows.append({"row": rnum, "index": index, "entity": entity, "values": values})
    if not data_rows:
        raise BudgetParseError("functional layout: no municipality rows found", "layout_changed")
    m = re.search(r"((?:19|20)\d{2})", book["sheet_name"])
    year = int(m.group(1)) if m else None
    unit = _detect_unit_note(book)
    return {
        "layout": "functional_budget",
        "sheet": book["sheet_name"],
        "sheet_names": book["sheet_names"],
        "title": book["sheet_name"],
        "year": year,
        "header_rows": [code_rnum, name_rnum],
        "columns": columns,
        "rows": data_rows,
        "row_count": len(data_rows),
        "total_row": total_row,
        "unit": unit["unit"],
        "unit_verified": unit["verified"],
        "unit_note": unit["note"],
        "worksheet_note": unit["source_text"],
    }


def parse_mof_xlsx(data: bytes) -> dict:
    """Parse a Ministry of Finance budget XLSX (stdlib zipfile + XML).

    Detects and returns either layout:
      * ``layout="municipal_budget"`` — header rows with year/actual/plan columns and line items;
      * ``layout="functional_budget"`` — functional code/name header columns, municipality rows
        and a total row.
    Raises ``BudgetParseError`` (``error_code`` "zip_error", "too_large" or "layout_changed").
    """
    book = _read_xlsx_book(data)
    municipal = _parse_municipal_book(book)
    if municipal is not None:
        return _scrub(municipal)
    functional = _parse_functional_book(book)
    if functional is not None:
        return _scrub(functional)
    raise BudgetParseError("worksheet does not match the MOF municipal-budget or "
                           "functional-classification layout", "layout_changed")


# ══════════════════════════════════════════════════════════════
#  MOF FileList HTML parsing
# ══════════════════════════════════════════════════════════════

class _AnchorCollector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.anchors = []
        self._href = None
        self._text = []
        self._alts = []

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if tag == "a":
            self._href = d.get("href") or ""
            self._text = []
            self._alts = []
        elif tag == "img" and self._href is not None:
            alt = d.get("alt") or ""
            if alt:
                self._alts.append(_clean(alt))

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            text = _clean(" ".join(self._text))
            if not text and self._alts:
                text = self._alts[0]
            self.anchors.append((self._href, text))
            self._href = None
            self._text = []
            self._alts = []


def _file_from_url(url: str) -> str:
    """Unquoted XLSX filename from a mof.ge ``/files/download/<name>/<guid>`` URL."""
    path = urllib.parse.urlsplit(url).path
    parts = [urllib.parse.unquote(p) for p in path.split("/") if p]
    for part in reversed(parts):
        if part.casefold().endswith((".xlsx", ".xlsm")):
            return part
    return parts[-2] if len(parts) >= 2 else (parts[-1] if parts else "")


def parse_mof_file_list(html_text: str, source_url: str = "",
                        base: str = MOF_BASE) -> list:
    """Extract unique XLSX file cards from a mof.ge FileList HTML page.

    Each card contains two anchors to the same file (thumbnail + download button); anchors are
    de-duplicated by resolved URL and the display name comes from the first non-empty anchor
    text (falling back to an img alt text, then to the filename).
    """
    parser = _AnchorCollector()
    try:
        parser.feed(html_text or "")
        parser.close()
    except Exception as e:  # noqa: BLE001 — malformed HTML: treat as layout change
        raise BudgetParseError(f"unreadable FileList HTML: {e}", "layout_changed")
    items = []
    by_url = {}
    for href, text in parser.anchors:
        href = (href or "").strip()
        if not href:
            continue
        plain_href = urllib.parse.unquote(href).casefold()
        if ".xlsx" not in plain_href and ".xlsm" not in plain_href:
            continue
        url = urllib.parse.urljoin(base + "/", _html_lib.unescape(href))
        parts = urllib.parse.urlsplit(url)
        if not parts.path.casefold().endswith((".xlsx", ".xlsm")) \
                and ".xlsx" not in parts.path.casefold() and ".xlsm" not in parts.path.casefold():
            continue
        if url in by_url:
            item = by_url[url]
            if not item["name"] and text:
                item["name"] = text
            continue
        file_name = _file_from_url(url)
        name = text or file_name
        item = {"index": len(items) + 1, "name": name, "file": file_name, "url": url}
        items.append(item)
        by_url[url] = item
    return items


# ══════════════════════════════════════════════════════════════
#  Ministry of Finance municipal / functional budget workbooks
# ══════════════════════════════════════════════════════════════

def _looks_html(data: bytes) -> bool:
    head = data[:1024].lstrip().lower()
    return head.startswith(b"<") and (b"<html" in head or b"<!doctype" in head
                                      or b"<form" in head or b"<body" in head
                                      or b"<head" in head)


class MofBudgetAPI(_BudgetBase):
    """mof.ge public budget workbooks: municipal budgets (id=79) and functional budgets (id=82)."""

    BASE = MOF_BASE
    WARNING = MOF_WARNING
    TTL = 3600

    MUNICIPAL_LIST_URL = MOF_MUNICIPAL_LIST_URL
    FUNCTIONAL_LIST_URL = MOF_FUNCTIONAL_LIST_URL
    MUNICIPAL_PAGE_URL = MOF_MUNICIPAL_PAGE_URL
    MAX_LIST_BYTES = 5 * 1024 * 1024
    MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024
    DOWNLOAD_TIMEOUT = 120

    # ── list pages ──────────────────────────────────────────────
    def _load_list(self, kind: str) -> dict:
        url = self.MUNICIPAL_LIST_URL if kind == "municipal" else self.FUNCTIONAL_LIST_URL
        key = ("mof:list", url)

        def loader():
            r = self._http(url, binary=False, max_bytes=self.MAX_LIST_BYTES, timeout=self.TIMEOUT)
            if "error" in r:
                return self._transport_error(r, url)
            body = r.get("body") or ""
            if not body.strip():
                return self._err(f"{url}: empty FileList response — layout changed",
                                 "layout_changed", source_url=url)
            if body.lstrip()[:1] == "{" or body.lstrip()[:1] == "[":
                return self._err(f"{url}: expected HTML FileList, got JSON — layout changed",
                                 "layout_changed", source_url=url)
            try:
                items = parse_mof_file_list(body, url, base=self.BASE)
            except BudgetParseError as e:
                return self._err(f"{url}: {e}", e.error_code, source_url=url)
            if not items:
                return self._err(f"{url}: no .xlsx file links found in the FileList page — "
                                 f"site layout changed or the page is blocked", "layout_changed",
                                 source_url=url)
            if kind == "functional":
                for it in items:
                    m = re.search(r"((?:19|20)\d{2})", it.get("name") or it.get("file") or "")
                    it["year"] = int(m.group(1)) if m else None
            out = {
                "dataset": ("municipal_budget_files" if kind == "municipal"
                            else "functional_budget_files"),
                "source_url": url,
                "page_url": self.MUNICIPAL_PAGE_URL if kind == "municipal" else url,
                "items": items,
                "total": len(items),
                "deduplicated": True,
                "downloads_performed": 0,
                "source_note": MOF_SOURCE_NOTE,
            }
            if kind == "municipal":
                out["note"] = ("Each file is linked twice on the page (thumbnail + download "
                               "button) and deduplicated here. Only page=1 is read: page=2 "
                               "returns identical content. Files are downloaded only one at a "
                               "time by municipal_budget().")
            else:
                out["note"] = ("Annual functional-classification workbooks (2020-2025 live). "
                               "Each file is linked twice and deduplicated. Files are downloaded "
                               "only one at a time by functional_budget().")
            return self._ok(**out)
        return self._cached(key, loader)

    def municipal_budget_list(self) -> dict:
        """List the 71 mof.ge municipal/autonomous-entity budget XLSX files (no downloads)."""
        return _scrub(self._load_list("municipal"))

    def functional_budget_list(self) -> dict:
        """List the 6 mof.ge annual functional-classification budget XLSX files (no downloads)."""
        return _scrub(self._load_list("functional"))

    # ── URL and selector validation ─────────────────────────────
    def _validate_mof_url(self, url) -> tuple:
        if not isinstance(url, str) or not url.strip():
            return None, self._err("url must be a non-empty string", "bad_input")
        u = url.strip()
        try:
            p = urllib.parse.urlsplit(u)
        except ValueError as e:
            return None, self._err(f"invalid URL {url!r}: {e}", "bad_input")
        if p.scheme.lower() != "https":
            return None, self._err(f"URL must use https://, got {u!r}", "bad_input")
        host = (p.hostname or "").lower()
        if host not in ("mof.ge", "www.mof.ge"):
            return None, self._err(f"URL host must be mof.ge, got {host or 'none'!r}",
                                   "bad_input")
        if p.username or p.password:
            return None, self._err("URL must not contain credentials", "bad_input")
        if "/files/download/" not in p.path:
            return None, self._err("URL must be a mof.ge /files/download/ link", "bad_input")
        if ".xlsx" not in p.path.casefold() and ".xlsm" not in p.path.casefold():
            return None, self._err("URL must point to an .xlsx file", "bad_input")
        return u, None

    def _resolve_item(self, items: list, selector, kind: str, prefer_year: bool = False):
        if isinstance(selector, bool) or selector is None:
            return None, self._err(f"{kind} must be a 1-based index, name/year or URL",
                                   "bad_input")
        if prefer_year:
            sel_year = None
            if isinstance(selector, int) and 1900 <= selector <= 2100:
                sel_year = selector
            elif isinstance(selector, str) and re.fullmatch(r"\s*(?:19|20)\d{2}\s*",
                                                            selector):
                sel_year = int(selector.strip())
            if sel_year is not None:
                matches = [it for it in items
                           if it.get("year") == sel_year
                           or (it.get("name") or "").strip() == str(sel_year)]
                if len(matches) == 1:
                    return matches[0], None
                if len(matches) > 1:
                    return None, self._err(f"year {sel_year!r} matches {len(matches)} files",
                                           "ambiguous",
                                           candidates=[{"index": it["index"],
                                                        "name": it["name"],
                                                        "file": it["file"]} for it in matches],
                                           match_count=len(matches))
                return None, self._err(
                    f"no {kind} file for year {sel_year}; available: "
                    f"{[it.get('year') or it.get('name') for it in items]}", "not_found",
                    total=len(items))
        idx = None
        s = ""
        if isinstance(selector, int):
            idx = selector
        elif isinstance(selector, float):
            return None, self._err(f"{kind} must be a 1-based index or a string, got "
                                   f"{selector!r}", "bad_input")
        else:
            s = str(selector).strip()
            if not s:
                return None, self._err(f"{kind} must not be empty", "bad_input")
            if s.isdigit():
                idx = int(s)
        if idx is not None:
            if 1 <= idx <= len(items):
                return items[idx - 1], None
            return None, self._err(f"{kind} index {idx} is out of range 1..{len(items)}",
                                   "not_found", total=len(items))
        s_cf = s.casefold()
        exact = [it for it in items
                 if s_cf == (it.get("name") or "").casefold()
                 or s_cf == (it.get("file") or "").casefold()]
        if len(exact) == 1:
            return exact[0], None
        matches = exact if exact else [
            it for it in items
            if s_cf in (it.get("name") or "").casefold()
            or s_cf in (it.get("file") or "").casefold()]
        if not matches:
            return None, self._err(
                f"no {kind} file matches {selector!r} — pass a 1-based index 1..{len(items)} "
                f"or a name substring", "not_found", total=len(items))
        if len(matches) > 1:
            return None, self._err(
                f"{selector!r} matches {len(matches)} {kind} files — pass an index or URL",
                "ambiguous",
                candidates=[{"index": it["index"], "name": it["name"], "file": it["file"]}
                            for it in matches[:10]],
                match_count=len(matches))
        return matches[0], None

    # ── workbook download / parse (cached per instance) ─────────
    def _load_xlsx(self, url: str) -> dict:
        key = ("mof:xlsx", url)

        def loader():
            r = self._http(url, binary=True, max_bytes=self.MAX_DOWNLOAD_BYTES,
                           timeout=self.DOWNLOAD_TIMEOUT)
            if "error" in r:
                return self._transport_error(r, url)
            data = r.get("body") or b""
            if not data:
                return self._err(f"{url}: empty response — not an XLSX file", "zip_error",
                                 source_url=url)
            if _looks_html(data):
                return self._err(f"{url}: server returned an HTML page instead of an XLSX "
                                 f"workbook — blocked or error page", "blocked",
                                 source_url=url)
            try:
                parsed = parse_mof_xlsx(data)
            except BudgetParseError as e:
                return self._err(f"{url}: {e}", e.error_code, source_url=url)
            hdrs = r.get("headers") or {}
            ctype = next((v for k, v in hdrs.items() if k.lower() == "content-type"), "")
            out = dict(parsed)
            out.update({
                "source_url": url,
                "source_note": MOF_SOURCE_NOTE,
                "generated_note": ("Parsed from the mof.ge workbook; amounts are shown as "
                                   "published in the worksheet. Check unit_verified/unit_note "
                                   "before comparing or summing values."),
                "retrieved_at": _now_iso(),
                "download_bytes": len(data),
                "content_type": ctype or None,
            })
            return self._ok(**out)
        return self._cached(key, loader)

    # ── public methods ──────────────────────────────────────────
    def municipal_budget(self, municipality: str | int = "", url: str = "") -> dict:
        """Download and parse ONE municipal/autonomous-entity budget workbook (XLSX).

        Resolve the file by ``municipality``: a 1-based index into municipal_budget_list()
        (1..71), a case-insensitive substring of the Georgian name or filename (e.g.
        "თბილისი"), or pass the exact mof.ge file ``url`` directly. Only mof.ge HTTPS
        /files/download/ .xlsx URLs are accepted. Returns the sheet, header rows, line items
        (label + values by year column), unit verification note and source metadata. The parsed
        workbook is cached per instance (1 h).
        """
        if url not in (None, ""):
            target_url, err = self._validate_mof_url(url)
            if err:
                return err
            selected = {"index": None, "name": None, "file": _file_from_url(target_url),
                        "url": target_url}
        else:
            if isinstance(municipality, bool) or not isinstance(municipality, (str, int)):
                return self._err("pass municipality (1-based index or name substring) or a "
                                 "mof.ge .xlsx url", "bad_input")
            if isinstance(municipality, str) and not municipality.strip():
                return self._err("pass municipality (1-based index or name substring) or a "
                                 "mof.ge .xlsx url", "bad_input")
            listing = self.municipal_budget_list()
            if "error" in listing:
                return listing
            selected, err = self._resolve_item(listing["items"], municipality, "municipal")
            if err:
                return err
        selected_url = selected["url"]
        parsed = self._load_xlsx(selected_url)
        if "error" in parsed:
            return parsed
        if parsed.get("layout") != "municipal_budget":
            return self._err(f"{selected_url}: worksheet is a {parsed.get('layout')!r} workbook, "
                             f"not a municipal budget sheet — use functional_budget for the "
                             f"functional-classification files", "layout_changed",
                             source_url=selected_url, detected_layout=parsed.get("layout"))
        out = dict(parsed)
        out.update({"index": selected.get("index"), "name": selected.get("name"),
                    "file": selected.get("file"), "source_url": selected_url})
        if selected.get("index") is not None:
            out["list_source_url"] = self.MUNICIPAL_LIST_URL
        return self._ok(**out)

    def functional_budget(self, year: str | int = "", url: str = "") -> dict:
        """Download and parse ONE annual functional-classification workbook (id=82, XLSX).

        Resolve by ``year`` (e.g. 2025, "2025"), by a 1-based index into
        functional_budget_list(), a name substring, or pass the exact mof.ge file ``url``.
        Live files use the functional layout (code row + name row, municipality rows, a "ჯამი"
        total row, explicit unit note "თანხა ათას ლარში" → unit_verified=True). If a selected
        file has the municipal-budget layout instead, it is parsed by that parser as well.
        The parsed workbook is cached per instance (1 h).
        """
        if url not in (None, ""):
            target_url, err = self._validate_mof_url(url)
            if err:
                return err
            selected = {"index": None, "name": None, "file": _file_from_url(target_url),
                        "url": target_url, "year": None}
        else:
            if isinstance(year, bool) or not isinstance(year, (str, int)) \
                    or (isinstance(year, str) and not year.strip()):
                return self._err("pass year (e.g. 2025), a 1-based index, a name substring or "
                                 "a mof.ge .xlsx url", "bad_input")
            listing = self.functional_budget_list()
            if "error" in listing:
                return listing
            selected, err = self._resolve_item(listing["items"], year, "functional",
                                               prefer_year=True)
            if err:
                return err
        selected_url = selected["url"]
        parsed = self._load_xlsx(selected_url)
        if "error" in parsed:
            return parsed
        layout = parsed.get("layout")
        out = dict(parsed)
        if layout == "municipal_budget":
            out["layout_note"] = ("The selected file has the municipal-budget sheet layout; "
                                  "parsed with the municipal-budget parser.")
        if layout == "functional_budget" and not out.get("year") and selected.get("year"):
            out["year"] = selected["year"]
        out.update({"index": selected.get("index"), "name": selected.get("name"),
                    "file": selected.get("file"), "source_url": selected_url})
        if selected.get("index") is not None:
            out["list_source_url"] = self.FUNCTIONAL_LIST_URL
        return self._ok(**out)


# ══════════════════════════════════════════════════════════════
#  live test (hits the real internet — polite single requests)
# ══════════════════════════════════════════════════════════════

def _live_test() -> bool:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ok = True

    def check(label, cond, detail=""):
        nonlocal ok
        if not cond:
            ok = False
        print(f"{'PASS' if cond else 'FAIL'} {label}" + (f" — {detail}" if detail else ""))

    print("Fiscal.ge (fiscal_budget_api.py) live check:")
    f = FiscalBudgetAPI()
    info = f.dataset_info()
    check("dataset_info()", "error" not in info
          and info.get("licence") == "CC BY 4.0"
          and len(info.get("datasets", [])) == 3,
          f"licence={info.get('licence')} datasets={len(info.get('datasets', []))} "
          f"generated={info.get('generated_at')}")
    nat = f.national_expenditure(year=2025, category="education", limit=5)
    check("national_expenditure(2025, education)",
          "error" not in nat and nat.get("total", 0) >= 1 and nat.get("rows"),
          f"total={nat.get('total')} rows={nat.get('returned')}")
    mun = f.municipal_expenditure(entity="Tbilisi", year=2025, limit=5)
    check("municipal_expenditure(entity=Tbilisi, year=2025)",
          "error" not in mun and mun.get("total", 0) >= 1
          and all(r.get("entity_id") == "04" for r in mun.get("rows", [])),
          f"total={mun.get('total')} rows={mun.get('returned')}")
    minis = f.ministries(year=2025, query="education", limit=3)
    check("ministries(year=2025, query=education)",
          "error" not in minis and minis.get("total", 0) >= 1,
          f"total={minis.get('total')} series={len(minis.get('series', []))}")

    print("Ministry of Finance (mof.ge) live check:")
    m = MofBudgetAPI()
    lst = m.municipal_budget_list()
    check("municipal_budget_list()", "error" not in lst and lst.get("total", 0) >= 70,
          f"total={lst.get('total')} first={lst.get('items', [{}])[0].get('name')}")
    if "error" not in lst and lst.get("items"):
        first = lst["items"][0]
        b = m.municipal_budget(municipality=1)
        check("municipal_budget(index=1)",
              "error" not in b and b.get("layout") == "municipal_budget"
              and bool(b.get("line_items")) and bool(b.get("sheet")),
              f"{first.get('name')} sheet={b.get('sheet')!r} items={len(b.get('line_items', []))} "
              f"headers={[h.get('label') for h in b.get('headers', [])][:4]}... "
              f"unit_verified={b.get('unit_verified')}")
    flst = m.functional_budget_list()
    check("functional_budget_list()", "error" not in flst and flst.get("total", 0) >= 6,
          f"total={flst.get('total')} items={[i.get('name') for i in flst.get('items', [])]}")
    if "error" not in flst and flst.get("items"):
        fb = m.functional_budget(year=flst["items"][0].get("year") or 2025)
        check("functional_budget(year)",
              "error" not in fb and fb.get("layout") == "functional_budget"
              and fb.get("rows") and fb.get("unit_verified") is True,
              f"year={fb.get('year')} rows={fb.get('row_count')} unit={fb.get('unit')} "
              f"note={fb.get('worksheet_note')!r}")
    print("ALL LIVE CHECKS PASSED" if ok else "SOME LIVE CHECKS FAILED")
    return ok


if __name__ == "__main__":
    sys.exit(0 if _live_test() else 1)
