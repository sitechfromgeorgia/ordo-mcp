#!/usr/bin/env python3
"""
sanctions_api.py — cached screening across official sanctions and MDB debarment lists
=====================================================================================
Stdlib-only (urllib, csv, xml.etree.ElementTree.iterparse, json) wrappers for seven
Tier 1 public lists, cached as bulk files under ``state_dir()/sanctions/`` so a query
never re-downloads 30–50 MB files. ``SanctionsAPI`` subclasses ``sao_api._StrictBase``
and uses an honest ``OrdoMCP/0.5`` User-Agent, >= 1.5 s pacing, <= 5 redirects and a
bounded download size per source.

Lists
-----
=====================  ============================================================  ===========
key                    source                                                         category
=====================  ============================================================  ===========
ofac_sdn               US OFAC Specially Designated Nationals, SDN.XML (302 → S3)     sanctions
uk_sanctions           UK Sanctions List (FCDO/OFSI), UK-Sanctions-List.csv           sanctions
eu_sanctions           EU Consolidated Financial Sanctions List, CSV (``;``, BOM)      sanctions
un_consolidated        UN Security Council Consolidated List, consolidated.xml        sanctions
wb_debarment           World Bank Listing of Ineligible Firms and Individuals (JSON)  debarment
ebrd_ineligible        EBRD Ineligible Entities (CSV form POST)                       debarment
idb_sanctions          IDB Sanctioned Firms and Individuals (CKAN datastore)          debarment
=====================  ============================================================  ===========

Licences / attribution
----------------------
* OFAC — US Government public data (sanctionslistservice.ofac.treas.gov). The non-SDN
  ``CONS_ADVANCED.XML`` (a different advanced schema, 4.6 MB) is NOT included; the SDN
  list already carries the Georgian entities the research identified.
* UK Sanctions List — Open Government Licence v3.0 (FCDO/OFSI, gov.uk publication).
* EU Consolidated List — European Commission reuse notice (Decision 2011/833/EU; data
  marked PUBLIC on data.europa.eu). The static public URL token is part of the endpoint.
* UN Consolidated List — UN Security Council public list (scsanctions.un.org XML).
* World Bank — public listing; no explicit licence is stated on the page. The API is
  called with the public ``apikey`` embedded in the World Bank debarred-firms page JS
  (``WB_API_KEY`` below; header ``apikey``); without it the API returns 401.
* EBRD — public listing; no explicit licence stated on the page. The CSV browser
  downloader form now also expects ``eventSort`` (as sent by the page's JS); without it
  the endpoint answers HTTP 500. The form fields are ``EBRD_FORM_FIELDS`` below.
* IDB — CC BY 4.0 (Creative Commons Attribution 4.0 International) via the CKAN
  datastore ``cd0bd9ac-18c6-44bc-8592-9be468c2efd9`` of
  ``dataset-of-sanctioned-firms-and-individuals`` (data.iadb.org). Attribute IDB.

Cache and errors
----------------
Each list has a raw file (``<key>.xml|.csv|.json``) and ``<key>.meta.json`` storing
``downloaded_at``, ``checked_at``, ``source_date``, ETag/Last-Modified, size, SHA-256,
row count and grouped-record count. TTL is daily (24 h). ``screen``/``debarment`` use a
fresh cache without network; an absent or stale cache is downloaded on demand, and
``refresh=True`` forces a conditional (If-None-Match / If-Modified-Since) update. A
failed refresh with a valid older cache falls back to that cache and adds a note; with
no usable cache the list is reported in ``lists_failed`` (other lists keep working).
No network or cache writes happen at import or in ``list_status()``.

Structured error codes: ``bad_input``, ``network_error``, ``http_error``,
``rate_limited`` (HTTP 429), ``blocked`` (HTTP 403 / anti-bot), ``timeout``,
``layout_changed`` (missing expected root/section/header, or oversized response),
``internal_error``.

Privacy and matching
--------------------
* All output strings are recursively scrubbed: any 11-digit run (contiguous or with
  spaces/dashes, e.g. Georgian personal numbers) becomes ``[redacted]``. 8-digit MyGov
  legal codes and 9-digit legal-entity codes are kept. ``id_code`` accepts an 8- or
  9-digit legal/MyGov code or an 11-digit personal number (digits only, separators
  allowed); it is matched in memory and never echoed. A match against a list
  registration/identification number sets ``match="id_confirmed"``, otherwise
  ``match="name_only"`` (filter-only searches are also ``name_only``).
* Individual addresses are summarised to city/country (or omitted when the source is a
  free-text address); entity (business/registered) addresses may include street lines.
  Raw cached source files keep the official text.
* Name matching is token/substring after case-folding, diacritic stripping and the
  shared Georgian/Cyrillic→Latin folding in ``business_common._fold`` (so common
  Georgian-script names also match their Latin transliterations in the lists). All
  query tokens must occur in the record's name/aliases. It is a screening heuristic:
  name-only hits are candidates, never an identification or finding of wrongdoing.
* ``nationality`` and ``birth_date`` narrow name/id hits only when the record carries
  conflicting data (a record with no nationality/DOB stays a candidate); with no name
  or id_code they act as the search criterion.

Hit shape
---------
``screen`` and ``debarment`` items contain: ``list``, ``list_name``, ``category``,
``record_id``, ``reference``, ``name``, ``aliases``, ``entity_type``,
``programmes``, ``nationalities``, ``countries``, ``addresses``,
``places_of_birth``, ``ids``, ``dob``, ``listed_on``, ``from``, ``to``, ``active``,
``indefinite``, ``reason``, ``source_url``, ``source_date``, ``measures``,
``positions``, ``related_entities``, ``publication_url``, ``match``,
``cross_debarred``, ``cross_lists``. Debarment ``programmes`` holds the basis/grounds
or cross-debarment source; ``reason`` holds the prohibited practice/basis. Cross-
debarment groups (same normalised name in >= 2 MDB lists with compatible countries)
are flagged on hits (``cross_lists`` lists the compatible MDB lists, including the
hit's own; it is empty when ``cross_debarred`` is false) and summarised in
``debarment()["cross_debarred"]``.

Sorting: sanctions hits first (id_confirmed before name_only, then canonical list
order, name, record id); then debarment hits (id_confirmed first, active before
inactive, cross-debarred first, newest ``from`` date first, list order, name).

NOT IMPLEMENTED (checked 2026-12-21; deliberately excluded)
------------------------------------------------------------
* ``CONS_ADVANCED.XML`` (OFAC non-SDN consolidated advanced schema) — different schema,
  not needed for the Georgian entities in SDN.
* AfDB debarred entities — data feed works but ``www.afdb.org/robots.txt`` answers 403
  Cloudflare and some feed rows have stale ``ONGOING`` notes; not clean enough for
  Tier 1.
* Swiss SECO consolidated XML — 47 MB XML, only 3 targets with a Georgia connection,
  no explicit licence found; excluded to keep the cache small.
* Canada consolidated XML — Open Government Licence, 2.95 MB, 0 Georgia hits; low
  value.
* OpenSanctions — CC BY-NC 4.0, API key, robots restrictions.
* OCCRP Aleph — robots ``Disallow: /`` and sign-in.
* ADB debarment register — OAuth/MSAL login gate and Cloudflare on www.adb.org.
* UNGM vendor sanctions — 401 API authorization; no public ineligible list.
* EU EDES — restricted database / 429, no public bulk feed.
* Australia DFAT consolidated list — unreachable during research.
* UK Companies House API — key-gated; UK entities only.
* ICIJ Offshore Leaks bulk — 73 MB zip / ~1 GB uncompressed, separate opt-in product
  (ODbL + CC BY-SA); not part of daily sanctions screening.
* GeorgiLeaks/TI leak material — not a maintained structured database, PII risk.

Usage:
    from sanctions_api import SanctionsAPI
    api = SanctionsAPI()
    print(api.list_status())                         # cache metadata only, no network
    api.refresh(["un_consolidated", "wb_debarment", "ebrd_ineligible", "idb_sanctions"])
    r = api.screen(name="Shalva Bubuteishvili")
    r = api.screen(id_code="10783789")               # 9-digit MyGov/legal code
    d = api.debarment(name="Dimo")                   # MDB lists + cross_debarred summary
    print(r["items"], r["lists_failed"], r["warning"])
"""

import csv
import datetime
import email.utils
import hashlib
import json
import os
import re
import socket
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Optional

from business_common import _clean, _fold
from matsne_api import state_dir
from sao_api import _StrictBase

__all__ = [
    "SanctionsAPI", "WARNING", "LIST_DEFS", "LIST_KEYS", "SANCTIONS_LISTS",
    "DEBARMENT_LISTS", "EXCLUDED_SOURCES", "LayoutError",
    "parse_ofac_sdn", "parse_uk_sanctions", "parse_eu_sanctions",
    "parse_un_consolidated", "parse_wb_debarment", "parse_ebrd_ineligible",
    "parse_idb_sanctions",
]

# ── constants ───────────────────────────────────────────────────
UA = "OrdoMCP/0.5 (+https://github.com/sitechfromgeorgia/ordo-mcp)"
WARNING = (
    "Screening hits are candidates for review only: a name match is not an identification "
    "and inclusion on a sanctions or debarment list is not by itself a finding that the "
    "person or entity committed an offence. Confirm identity with official identifiers, "
    "dates of birth, nationality and primary sources."
)
TTL_SECONDS = 24 * 60 * 60
CACHE_SUBDIR = "sanctions"
DEFAULT_LIMIT = 50
MAX_LIMIT = 200
HEADERS_DATE_FALLBACK = ""

WB_API_KEY = "z9duUaFUiEUYSHs97CU38fcZO7ipOPvm"   # public key embedded in the World Bank page JS
WB_URL = ("https://apigwext.worldbank.org/dvsvc/v1.0/json/APPLICATION/"
          "ADOBE_EXPRNCE_MGR/FIRM/SANCTIONED_FIRM")
EBRD_URL = "https://www.ebrd.com/bin/ebrd_dxp/csvdownloader"
EBRD_FORM_FIELDS = {
    "parentPath": "/content/dam/ebrd_dxp/content-fragments/occo/ineligible-entities",
    "cardType": "iecard",
    "eventSort": "",
    "searchKey": "",
    "sortBy": "newest-first",
    "filters": "",
    "startDate": "",
    "endDate": "",
    "responseType": "csv",
}
IDB_PACKAGE_URL = ("https://data.iadb.org/api/3/action/package_show"
                   "?id=dataset-of-sanctioned-firms-and-individuals")
IDB_DATASTORE_URL = "https://data.iadb.org/api/3/action/datastore_search"
IDB_RESOURCE_ID = "cd0bd9ac-18c6-44bc-8592-9be468c2efd9"
IDB_DATASET_URL = "https://data.iadb.org/dataset/dataset-of-sanctioned-firms-and-individuals"
IDB_PAGE_SIZE = 1000
IDB_MAX_PAGES = 50

EXCLUDED_SOURCES = {
    "ofac_cons_advanced": "OFAC non-SDN consolidated advanced XML: different schema; SDN covers the Georgian entities",
    "afdb": "AfDB debarred entities: www.afdb.org/robots.txt is 403 Cloudflare (unreadable); feed has stale ONGOING notes",
    "swiss_seco": "Swiss SECO consolidated XML: 47 MB, only 3 Georgia-connected targets, no explicit licence found",
    "canada": "Canada consolidated XML: Open Government Licence but 0 Georgia hits",
    "opensanctions": "OpenSanctions: CC BY-NC 4.0, API key, robots restrictions",
    "occrp_aleph": "OCCRP Aleph: robots Disallow: / and sign-in",
    "adb": "ADB debarment register: OAuth/MSAL login gate and Cloudflare",
    "ungm": "UNGM vendor sanctions: 401 API authorization; no public ineligible list",
    "eu_edes": "EU EDES: restricted database / 429, no public bulk feed",
    "australia_dfat": "Australia DFAT consolidated list: unreachable during research",
    "companies_house": "UK Companies House API: key-gated, UK entities only",
    "icij_offshore": "ICIJ Offshore Leaks bulk: 73 MB zip / ~1 GB, separate opt-in with ODbL+CC BY-SA",
    "georgileaks": "GeorgiLeaks/TI leak material: not a maintained structured database; PII risk",
}

LIST_DEFS = {
    "ofac_sdn": {
        "list_name": "US OFAC Specially Designated Nationals (SDN) List",
        "category": "sanctions",
        "url": "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/SDN.XML",
        "file": "ofac_sdn.xml",
        "max_bytes": 80_000_000,
        "license": "US Government public data (OFAC SDN list)",
        "note": "SDN.XML; non-SDN CONS_ADVANCED.XML not included",
    },
    "uk_sanctions": {
        "list_name": "UK Sanctions List (FCDO / OFSI)",
        "category": "sanctions",
        "url": "https://sanctionslist.fcdo.gov.uk/docs/UK-Sanctions-List.csv",
        "file": "uk_sanctions.csv",
        "max_bytes": 90_000_000,
        "license": "Open Government Licence v3.0 (UK)",
        "note": "first line is a Report Date; aliases/addresses grouped by Unique ID",
    },
    "eu_sanctions": {
        "list_name": "EU Consolidated Financial Sanctions List",
        "category": "sanctions",
        "url": ("https://webgate.ec.europa.eu/fsd/fsf/public/files/"
                "csvFullSanctionsList_1_1/content?token=dG9rZW4tMjAxNw"),
        "file": "eu_sanctions.csv",
        "max_bytes": 70_000_000,
        "license": "European Commission reuse notice (Decision 2011/833/EU)",
        "note": "UTF-8 BOM, semicolon delimiter, grouped by Entity_LogicalId",
    },
    "un_consolidated": {
        "list_name": "UN Security Council Consolidated Sanctions List",
        "category": "sanctions",
        "url": "https://scsanctions.un.org/resources/xml/en/consolidated.xml",
        "file": "un_consolidated.xml",
        "max_bytes": 15_000_000,
        "license": "UN Security Council public list",
        "note": "INDIVIDUAL/ENTITY entries; dateGenerated is the source date",
    },
    "wb_debarment": {
        "list_name": "World Bank Listing of Ineligible Firms and Individuals",
        "category": "debarment",
        "url": WB_URL,
        "file": "wb_debarment.json",
        "max_bytes": 20_000_000,
        "license": "World Bank public listing (no explicit licence stated; public apikey header)",
        "note": "response.ZPROCSUPP; duplicate entity rows merged; 2999-12-31 = indefinite",
    },
    "ebrd_ineligible": {
        "list_name": "EBRD Ineligible Entities",
        "category": "debarment",
        "url": EBRD_URL,
        "file": "ebrd_ineligible.csv",
        "max_bytes": 10_000_000,
        "license": "EBRD public listing (no explicit licence stated)",
        "note": "CSV form POST includes eventSort; headers have leading spaces",
    },
    "idb_sanctions": {
        "list_name": "IDB Sanctioned Firms and Individuals",
        "category": "debarment",
        "url": IDB_DATASET_URL,
        "file": "idb_sanctions.json",
        "max_bytes": 20_000_000,
        "license": "CC BY 4.0 (Creative Commons Attribution 4.0 International; IDB)",
        "note": "CKAN datastore resource " + IDB_RESOURCE_ID + "; package licence and date recorded",
    },
}
LIST_KEYS = tuple(LIST_DEFS.keys())
SANCTIONS_LISTS = tuple(k for k in LIST_KEYS if LIST_DEFS[k]["category"] == "sanctions")
DEBARMENT_LISTS = tuple(k for k in LIST_KEYS if LIST_DEFS[k]["category"] == "debarment")
LIST_ORDER = {k: i for i, k in enumerate(LIST_KEYS)}
LIST_ALIASES = {
    "ofac": "ofac_sdn", "ofac_sdn": "ofac_sdn", "sdns": "ofac_sdn", "sdn": "ofac_sdn",
    "uk": "uk_sanctions", "ofsi": "uk_sanctions", "uk_sanctions": "uk_sanctions",
    "eu": "eu_sanctions", "eu_sanctions": "eu_sanctions",
    "un": "un_consolidated", "un_consolidated": "un_consolidated",
    "wb": "wb_debarment", "world_bank": "wb_debarment", "worldbank": "wb_debarment",
    "wb_debarment": "wb_debarment",
    "ebrd": "ebrd_ineligible", "ebrd_ineligible": "ebrd_ineligible",
    "idb": "idb_sanctions", "idb_sanctions": "idb_sanctions",
}
GROUP_ALIASES = {"sanctions": SANCTIONS_LISTS, "debarment": DEBARMENT_LISTS,
                 "mdb": DEBARMENT_LISTS, "all": LIST_KEYS}


# ── low-level helpers ───────────────────────────────────────────
def _utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _utc_today() -> str:
    return _utc_now().date().isoformat()


def _now_iso() -> str:
    return _utc_now().astimezone(datetime.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_ts(value) -> Optional[datetime.datetime]:
    if not value:
        return None
    try:
        dt = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def _err(message: str, code: str = "http_error", **extra) -> dict:
    out = {"error": message, "error_code": code}
    out.update(extra)
    return out


def _clean_opt(value) -> str:
    return _clean(value) if value is not None else ""


def _excerpt(text, limit: int = 1500) -> str:
    s = _clean(text)
    if len(s) <= limit:
        return s
    return s[: max(0, limit - 1)].rstrip() + "…"


def _uniq(values) -> list:
    """Strings cleaned and de-duplicated case-insensitively, order preserved."""
    out, seen = [], set()
    for v in values or ():
        if v is None:
            continue
        s = v if isinstance(v, str) else str(v)
        s = _clean(s)
        if not s:
            continue
        k = s.casefold()
        if k not in seen:
            seen.add(k)
            out.append(s)
    return out


def _split_multi(value, pattern: str = r"[|;]") -> list:
    if value is None:
        return []
    return _uniq([p for p in re.split(pattern, str(value)) if _clean(p)])


def _safe_url(url: str) -> str:
    """Scheme/host/path only — never signed query strings (OFAC S3 tokens)."""
    try:
        p = urllib.parse.urlsplit(url)
        return f"{p.scheme}://{p.netloc}{p.path}"
    except Exception:
        return str(url)[:120]


def _lower_headers(headers) -> dict:
    out = {}
    if headers is None:
        return out
    try:
        items = headers.items()
    except AttributeError:
        return out
    for k, v in items:
        out[str(k).lower()] = str(v)
    return out


def _http_date_to_iso(value: str) -> str:
    raw = _clean(value)
    if not raw:
        return ""
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc).date().isoformat()
    except Exception:
        m = re.match(r"(\d{4}-\d{2}-\d{2})", raw)
        return m.group(1) if m else ""


def _http_code(status: int) -> str:
    if status == 403:
        return "blocked"
    if status == 429:
        return "rate_limited"
    return "http_error"


# ── digit runs and privacy scrubbing ────────────────────────────
# A run is digits with optional whitespace (incl. NBSP/narrow NBSP) or dashes between them.
_DIGIT_RUN_RE = re.compile(r"(?<!\d)\d(?:[\s\u00a0\u202f\-]*\d)*(?!\d)")


def _run_digits(text) -> list:
    out = []
    for m in _DIGIT_RUN_RE.finditer(str(text or "")):
        digits = re.sub(r"\D", "", m.group(0))
        if digits:
            out.append(digits)
    return out


def _id_digits(texts) -> tuple:
    """(8-digit MyGov codes, 9-digit legal codes, 11-digit personal numbers) in raw IDs."""
    eight, nine, eleven = set(), set(), set()
    for text in texts or ():
        for digits in _run_digits(text):
            if len(digits) == 8:
                eight.add(digits)
            elif len(digits) == 9:
                nine.add(digits)
            elif len(digits) == 11:
                eleven.add(digits)
    return eight, nine, eleven


def _scrub_str(text: str) -> str:
    def repl(m):
        digits = re.sub(r"\D", "", m.group(0))
        return "[redacted]" if len(digits) == 11 else m.group(0)
    return _DIGIT_RUN_RE.sub(repl, text)


def _scrub_obj(obj):
    """Recursively mask every 11-digit run in strings (list/dict/tuple safe)."""
    if isinstance(obj, str):
        return _scrub_str(obj)
    if isinstance(obj, list):
        return [_scrub_obj(v) for v in obj]
    if isinstance(obj, tuple):
        return [_scrub_obj(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _scrub_obj(v) for k, v in obj.items()}
    return obj


# ── dates ────────────────────────────────────────────────────────
_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10,
    "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}


def _safe_iso(y: int, mo: int, d: int) -> str:
    try:
        return datetime.date(y, mo, d).isoformat()
    except ValueError:
        return ""


def _mmddyyyy_iso(value) -> str:
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", _clean(value))
    if not m:
        return ""
    return _safe_iso(int(m.group(3)), int(m.group(1)), int(m.group(2)))


def _parse_dd_mm_yyyy(value) -> str:
    s = _clean(value)
    m = re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})", s)
    if not m:
        return ""
    return _safe_iso(int(m.group(3)), int(m.group(2)), int(m.group(1)))


def _parse_report_date(value) -> str:
    s = _clean(value)
    m = re.fullmatch(r"(\d{1,2})-([A-Za-z]{3,9})-(\d{4})", s)
    if not m:
        return ""
    mo = _MONTHS.get(m.group(2).lower())
    if not mo:
        return ""
    return _safe_iso(int(m.group(3)), mo, int(m.group(1)))


def _normalize_dob(raw) -> str:
    """Common DOB forms -> ISO date / YYYY-MM / YYYY; otherwise the cleaned string."""
    s = _clean(raw)
    if not s:
        return ""
    if re.fullmatch(r"\d{4}", s):
        return s
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        iso = _safe_iso(int(s[0:4]), int(s[5:7]), int(s[8:10]))
        if iso:
            return iso
    m = re.fullmatch(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m:
        iso = _safe_iso(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if iso:
            return iso
    m = re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})", s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12:
            iso = _safe_iso(y, mo, d)
            if iso:
                return iso
        if 1 <= d <= 12 and 1 <= mo <= 31:  # tolerate month/day order when unambiguous
            iso = _safe_iso(y, d, mo)
            if iso:
                return iso
    m = re.fullmatch(r"(\d{1,2})[\s.\-]+([A-Za-z]{3,9})[\s.,\-]+(\d{4})", s)
    if m:
        mo = _MONTHS.get(m.group(2).lower())
        if mo:
            iso = _safe_iso(int(m.group(3)), mo, int(m.group(1)))
            if iso:
                return iso
    m = re.fullmatch(r"([A-Za-z]{3,9})[\s.\-]+(\d{1,2})[\s.,\-]+(\d{4})", s)
    if m:
        mo = _MONTHS.get(m.group(1).lower())
        if mo:
            iso = _safe_iso(int(m.group(3)), mo, int(m.group(2)))
            if iso:
                return iso
    m = re.fullmatch(r"([A-Za-z]{3,9})[\s.\-]+(\d{4})", s)
    if m:
        mo = _MONTHS.get(m.group(1).lower())
        if mo:
            return f"{m.group(2)}-{mo:02d}"
    if "dd" in s.lower() or "mm" in s.lower():
        yr = re.search(r"\b(19|20)\d{2}\b", s)
        if yr:
            return yr.group(0)
    yr = re.search(r"\b(19|20)\d{2}\b", s)
    if yr:
        return yr.group(0)
    return s


def _normalize_birth_query(value) -> tuple:
    """-> (normalized YYYY | YYYY-MM | YYYY-MM-DD, error or None)."""
    raw = _clean(value)
    if not raw:
        return "", None
    if re.fullmatch(r"\d{4}", raw):
        return raw, None
    if re.fullmatch(r"\d{4}-\d{2}", raw):
        mo = int(raw[5:7])
        return (raw, None) if 1 <= mo <= 12 else ("", "birth_date must be YYYY, YYYY-MM, YYYY-MM-DD or DD/MM/YYYY")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        iso = _safe_iso(int(raw[0:4]), int(raw[5:7]), int(raw[8:10]))
        return (iso, None) if iso else ("", "birth_date must be YYYY, YYYY-MM, YYYY-MM-DD or DD/MM/YYYY")
    iso = _parse_dd_mm_yyyy(raw)
    if iso:
        return iso, None
    return "", "birth_date must be YYYY, YYYY-MM, YYYY-MM-DD or DD/MM/YYYY"


def _dob_matches(query: str, dob: str) -> bool:
    if not query or not dob:
        return False
    d = _normalize_dob(dob)
    if not d:
        return False
    if len(query) == 4:
        return d.startswith(query)
    if len(query) == 7:
        return d.startswith(query) or d == query[:4]
    if len(query) == 10:
        if d == query:
            return True
        if len(d) == 4:
            return d == query[:4]
        if len(d) == 7:
            return d == query[:7]
        return False
    return d == query


# ── names / countries ────────────────────────────────────────────
def _fold_tokens(text) -> list:
    """Folded alphanumeric tokens of a name (Georgian/Cyrillic folded via business_common)."""
    return [t for t in re.findall(r"[a-z0-9]+", _fold(str(text or ""))) if t]


def _search_text(record: dict) -> str:
    tokens = []
    for nm in [record.get("name", "")] + list(record.get("aliases") or []):
        tokens.extend(_fold_tokens(nm))
    return " ".join(tokens)


def _query_tokens_for(name: str = "", first_name: str = "", last_name: str = "") -> list:
    out, seen = [], set()
    for part in (name, first_name, last_name):
        if part is None or not str(part).strip():
            continue
        for tok in _fold_tokens(part):
            if tok not in seen:
                seen.add(tok)
                out.append(tok)
    return out


def _name_matches(record: dict, query_tokens: list) -> bool:
    text = record.get("_text") or ""
    if not text or not query_tokens:
        return False
    padded = " " + text + " "
    for tok in query_tokens:
        if len(tok) == 1:
            if (" " + tok + " ") not in padded:
                return False
        elif tok not in text:
            return False
    return True


_COUNTRY_ALIASES = {
    "ge": "georgia", "geo": "georgia", "georgia": "georgia",
    "საქართველო": "georgia", "sakartvelo": "georgia",
    "us": "united states", "usa": "united states", "united states": "united states",
    "united states of america": "united states",
    "uk": "united kingdom", "gbr": "united kingdom", "united kingdom": "united kingdom",
    "great britain": "united kingdom", "england": "united kingdom",
    "ru": "russia", "rus": "russia", "russia": "russia", "russian federation": "russia",
    "ua": "ukraine", "ukr": "ukraine", "ukraine": "ukraine",
    "by": "belarus", "blr": "belarus", "belarus": "belarus",
    "az": "azerbaijan", "aze": "azerbaijan", "azerbaijan": "azerbaijan",
    "tr": "turkey", "tur": "turkey", "turkey": "turkey", "türkiye": "turkey",
    "turkiye": "turkey",
    "kz": "kazakhstan", "kaz": "kazakhstan", "kazakhstan": "kazakhstan",
    "cy": "cyprus", "cyp": "cyprus", "cyprus": "cyprus",
    "cn": "china", "chn": "china", "china": "china",
    "ir": "iran", "irn": "iran", "iran": "iran", "iran islamic republic of": "iran",
    "sy": "syria", "syr": "syria", "syria": "syria", "syrian arab republic": "syria",
    "kp": "north korea", "prk": "north korea", "north korea": "north korea",
    "md": "moldova", "mda": "moldova", "moldova": "moldova", "republic of moldova": "moldova",
    "rs": "serbia", "srb": "serbia", "serbia": "serbia",
}


def _norm_country(value) -> str:
    s = _clean(str(value or "")).casefold()
    s = "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))
    s = " ".join(s.replace("\u00a0", " ").split()).strip(" .")
    return _COUNTRY_ALIASES.get(s, s)


def _address_join(parts, limit: int = 300) -> str:
    s = ", ".join(_uniq([p for p in parts if _clean_opt(p)]))
    return s[:limit].rstrip()


# ── debarment name keys and cross-debarment ──────────────────────
_ALIAS_SPLIT_RE = re.compile(
    r"(?i)\s+(?:also\s+doing\s+business\s+as|doing\s+business\s+as|d/b/a|dba|"
    r"formerly\s+known\s+as|f/k/a|a/k/a)\s+")
_HONORIFIC_RE = re.compile(r"(?i)\b(?:mr|mrs|ms|dr|sir|madam|prof)\.?\s+")
_LEGAL_WORD_RE = re.compile(
    r"(?i)\b(?:llc|ltd|limited|inc|incorporated|jsc|jv|llp|gmbh|plc|corp|corporation|"
    r"co|company|ооо|оао|зао|ао|ип)\b\.?")


def _split_aliases_name(name: str) -> list:
    """'LTD Dagi Also doing business as Dagi LLC' -> ['LTD Dagi', 'Dagi LLC']."""
    s = _clean(name)
    s = re.sub(r"\s*\(\s*$", "", s).strip()
    parts = [p.strip(" ,;:-") for p in _ALIAS_SPLIT_RE.split(s)]
    return _uniq([p for p in parts if p])


def _compact_name(part: str) -> str:
    s = _clean(part)
    if not s:
        return ""
    s = _HONORIFIC_RE.sub("", s)
    s = _LEGAL_WORD_RE.sub(" ", s)
    s = re.sub(r"[^a-z0-9]", "", _fold(s))
    return s


def _deb_cross_keys(name: str, aliases=()) -> list:
    keys, seen = [], set()
    for raw in [name] + list(aliases or []):
        for part in _split_aliases_name(raw):
            k = _compact_name(part)
            if k and k not in seen:
                seen.add(k)
                keys.append(k)
    return keys


def _deb_primary_key(name: str) -> str:
    parts = _split_aliases_name(name)
    return _compact_name(parts[0]) if parts else _compact_name(name)


def _deb_country_set(record: dict) -> set:
    vals = set()
    for x in list(record.get("nationalities") or []) + list(record.get("countries") or []):
        n = _norm_country(x)
        if n:
            vals.add(n)
    return vals


def _countries_compatible(a: set, b: set) -> bool:
    if not a or not b:
        return True
    return bool(a & b)


# ── record builder and XML helpers ───────────────────────────────
def _make_record(list_key: str, *, record_id, name, aliases=(), entity_type="other",
                 programmes=(), nationalities=(), countries=(), addresses=(),
                 places_of_birth=(), ids=(), dob=(), listed_on="", from_="", to="",
                 active=None, indefinite=None, reason="", source_date="", reference="",
                 publication_url="", measures=(), positions=(), related_entities=(),
                 extra_id_texts=()) -> dict:
    d = LIST_DEFS[list_key]
    nm = _clean(name)
    alias_list = _uniq([a for a in aliases if _clean(a) and _clean(a).casefold() != nm.casefold()])
    id_list = _uniq([_clean(i) for i in ids if _clean(i)])
    all_id_texts = list(id_list) + [str(x) for x in extra_id_texts if x is not None]
    eight, nine, eleven = _id_digits(all_id_texts)
    rec = {
        "list": list_key,
        "list_name": d["list_name"],
        "category": d["category"],
        "record_id": str(record_id),
        "reference": _clean(reference),
        "name": nm,
        "aliases": alias_list,
        "entity_type": entity_type or "other",
        "programmes": _uniq(programmes),
        "nationalities": _uniq(nationalities),
        "countries": _uniq(countries),
        "addresses": _uniq(addresses),
        "places_of_birth": _uniq(places_of_birth),
        "ids": id_list,
        "dob": _uniq(dob),
        "listed_on": _clean(listed_on),
        "from": _clean(from_),
        "to": _clean(to),
        "active": active,
        "indefinite": indefinite,
        "reason": _clean(reason),
        "source_url": d["url"],
        "source_date": _clean(source_date),
        "measures": _uniq(measures),
        "positions": _uniq(positions),
        "related_entities": _uniq(related_entities),
        "publication_url": _clean(publication_url),
    }
    rec["_text"] = _search_text(rec)
    rec["_ids8"] = tuple(sorted(eight))
    rec["_ids9"] = tuple(sorted(nine))
    rec["_ids11"] = tuple(sorted(eleven))
    if d["category"] == "debarment":
        rec["_cross_keys"] = tuple(_deb_cross_keys(nm, alias_list))
    else:
        rec["_cross_keys"] = ()
    return rec


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _children(elem, tag: str) -> list:
    return [c for c in elem if _local(c.tag) == tag]


def _child(elem, tag: str):
    for c in elem:
        if _local(c.tag) == tag:
            return c
    return None


def _child_text(elem, tag: str) -> str:
    c = _child(elem, tag)
    if c is None:
        return ""
    return _clean(c.text or "")


def _iter_children_texts(elem, child_tag: str, value_tag: str = "VALUE") -> list:
    out = []
    for c in _children(elem, child_tag):
        vals = [_clean(v.text or "") for v in _children(c, value_tag) if _clean(v.text or "")]
        if vals:
            out.extend(vals)
        elif _clean(c.text or ""):
            out.append(_clean(c.text or ""))
    return out


class LayoutError(Exception):
    """A source answered (or a cache file existed) but its schema is not the expected one."""


class CacheIntegrityError(Exception):
    """The cached file no longer matches the size/SHA-256 in its metadata."""


# ── parsers ──────────────────────────────────────────────────────
def parse_ofac_sdn(path) -> tuple:
    """Parse OFAC SDN.XML streaming -> (records, info)."""
    records = []
    publish_raw = ""
    declared = None
    try:
        context = ET.iterparse(str(path), events=("start", "end"))
        event, root = next(context)
        if event != "start" or _local(root.tag) != "sdnList":
            raise LayoutError(f"OFAC SDN: expected <sdnList> root, got <{_local(root.tag)}>")
        for event, elem in context:
            if event != "end":
                continue
            tag = _local(elem.tag)
            if tag == "Publish_Date":
                publish_raw = _clean(elem.text or "")
            elif tag == "Record_Count":
                raw = _clean(elem.text or "")
                if raw.isdigit():
                    declared = int(raw)
            elif tag == "sdnEntry":
                rec = _ofac_entry(elem)
                if rec is not None:
                    records.append(rec)
                elem.clear()
                root.clear()
    except LayoutError:
        raise
    except ET.ParseError as e:
        raise LayoutError(f"OFAC SDN: XML parse error: {e}") from e
    if not publish_raw:
        raise LayoutError("OFAC SDN: publshInformation/Publish_Date missing")
    if not records:
        raise LayoutError("OFAC SDN: no <sdnEntry> records")
    source_date = _mmddyyyy_iso(publish_raw)
    for rec in records:
        rec["source_date"] = source_date
    info = {"source_date": source_date, "publish_date": publish_raw,
            "declared_count": declared, "rows": len(records), "records": len(records)}
    return records, info


def _ofac_entry(elem) -> Optional[dict]:
    uid = _child_text(elem, "uid")
    last = _child_text(elem, "lastName")
    first = _child_text(elem, "firstName")
    if not uid and not last and not first:
        return None
    name = " ".join(x for x in (first, last) if x)
    stype = _child_text(elem, "sdnType").lower()
    if stype == "individual":
        entity_type = "individual"
    elif stype == "entity":
        entity_type = "entity"
    elif stype == "vessel":
        entity_type = "vessel"
    elif stype == "aircraft":
        entity_type = "aircraft"
    else:
        entity_type = "other"
    programmes = []
    for pl in _children(elem, "programList"):
        for p in _children(pl, "program"):
            val = _clean(p.text or "")
            if val:
                programmes.append(val)
    aliases = []
    for aka_list in _children(elem, "akaList"):
        for aka in _children(aka_list, "aka"):
            afirst = _child_text(aka, "firstName")
            alast = _child_text(aka, "lastName")
            aname = " ".join(x for x in (afirst, alast) if x)
            if aname:
                aliases.append(aname)
    ids = []
    for id_list in _children(elem, "idList"):
        for idel in _children(id_list, "id"):
            num = _child_text(idel, "idNumber")
            if num:
                ids.append(num)
    nationalities = []
    for nlist in _children(elem, "nationalityList"):
        for n in _children(nlist, "nationality"):
            c = _child_text(n, "country")
            if c:
                nationalities.append(c)
    for nlist in _children(elem, "citizenshipList"):
        for n in _children(nlist, "citizenship"):
            c = _child_text(n, "country")
            if c:
                nationalities.append(c)
    countries = []
    addresses = []
    for alist in _children(elem, "addressList"):
        for addr in _children(alist, "address"):
            country = _child_text(addr, "country")
            if country:
                countries.append(country)
            if entity_type == "individual":
                summary = _address_join([
                    _child_text(addr, "city"),
                    _child_text(addr, "stateOrProvince"),
                    country,
                ])
            else:
                summary = _address_join([
                    _child_text(addr, "address1"),
                    _child_text(addr, "address2"),
                    _child_text(addr, "address3"),
                    _child_text(addr, "city"),
                    _child_text(addr, "stateOrProvince"),
                    _child_text(addr, "postalCode"),
                    country,
                    _child_text(addr, "addressRemarks"),
                ])
            if summary:
                addresses.append(summary)
    places_of_birth = []
    for plist in _children(elem, "placeOfBirthList"):
        for p in _children(plist, "placeOfBirthItem"):
            v = _child_text(p, "placeOfBirth")
            if v:
                places_of_birth.append(v)
    dobs = []
    for dlist in _children(elem, "dateOfBirthList"):
        for d in _children(dlist, "dateOfBirthItem"):
            v = _child_text(d, "dateOfBirth")
            if v:
                dobs.append(_normalize_dob(v))
    reason = _excerpt(_child_text(elem, "remarks"))
    rec = _make_record(
        "ofac_sdn", record_id=uid or name, name=name, aliases=aliases,
        entity_type=entity_type, programmes=programmes, nationalities=nationalities,
        countries=countries, addresses=addresses, places_of_birth=places_of_birth,
        ids=ids, dob=dobs, reason=reason,
    )
    return rec


def parse_uk_sanctions(path) -> tuple:
    """Parse the UK Sanctions List CSV (Report Date line + header subset tolerated)."""
    with open(str(path), "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.reader(fh)
        try:
            first_row = next(reader)
        except StopIteration:
            raise LayoutError("UK Sanctions List: empty file")
        first_cell = " ".join((first_row[0] if first_row else "").split())
        if not first_cell.lower().startswith("report date:"):
            raise LayoutError("UK Sanctions List: first line is not 'Report Date: ...'")
        report_raw = first_cell.split(":", 1)[1].strip()
        report_iso = _parse_report_date(report_raw)
        if not report_iso:
            raise LayoutError(f"UK Sanctions List: unparseable Report Date {report_raw!r}")
        try:
            header = next(reader)
        except StopIteration:
            raise LayoutError("UK Sanctions List: header row missing")
        hdr = [h.strip() for h in header]
        idx = {h: i for i, h in enumerate(hdr)}
        required = ("Unique ID", "Name 6", "Name type", "Regime Name", "Designation Type")
        missing = [c for c in required if c not in idx]
        if missing:
            raise LayoutError("UK Sanctions List: header missing columns: " + ", ".join(missing))

        def get(row, col):
            i = idx.get(col)
            if i is None or i >= len(row):
                return ""
            return _clean(row[i])

        groups = {}
        rows = 0
        for row in reader:
            if not row or not any(_clean(c) for c in row):
                continue
            rows += 1
            uid = get(row, "Unique ID")
            gid = get(row, "OFSI Group ID")
            key = uid or (("ofsi:" + gid) if gid else "")
            if not key:
                continue
            g = groups.get(key)
            if g is None:
                g = {
                    "uid": uid, "gid": gid, "names": [], "primary": [], "nonlatin": [],
                    "regimes": [], "desig_types": [], "measures": [], "reasons": [],
                    "other_info": [], "addresses": [], "address_keys": set(), "countries": [],
                    "dob": [], "nationalities": [], "ids": [], "id_texts": [],
                    "places_of_birth": [], "positions": [], "related_entities": [],
                    "designated": "",
                }
                groups[key] = g
            name_parts = [get(row, f"Name {i}") for i in (1, 2, 3, 4, 5)] + [get(row, "Name 6")]
            name = " ".join(p for p in name_parts if p)
            if name:
                g["names"].append(name)
                if get(row, "Name type").lower() == "primary name":
                    g["primary"].append(name)
            nonlatin = get(row, "Name non-latin script")
            if nonlatin:
                g["nonlatin"].append(nonlatin)
            if get(row, "Regime Name"):
                g["regimes"].append(get(row, "Regime Name"))
            if get(row, "Designation Type"):
                g["desig_types"].append(get(row, "Designation Type"))
            for m in _split_multi(get(row, "Sanctions Imposed"), r"\|"):
                g["measures"].append(m)
            if get(row, "UK Statement of Reasons"):
                g["reasons"].append(_excerpt(get(row, "UK Statement of Reasons")))
            if get(row, "Other Information"):
                g["other_info"].append(_excerpt(get(row, "Other Information")))
            addr_tuple = tuple(get(row, f"Address Line {i}") for i in (1, 2, 3, 4, 5, 6)) + (
                get(row, "Address Postal Code"), get(row, "Address Country"))
            if any(addr_tuple):
                if addr_tuple not in g["address_keys"]:
                    g["address_keys"].add(addr_tuple)
                    g["addresses"].append(addr_tuple)
            if get(row, "Address Country"):
                g["countries"].append(get(row, "Address Country"))
            if get(row, "Country of birth"):
                g["countries"].append(get(row, "Country of birth"))
            if get(row, "Town of birth") or get(row, "Country of birth"):
                g["places_of_birth"].append(_address_join([get(row, "Town of birth"),
                                                           get(row, "Country of birth")]))
            if get(row, "D.O.B"):
                g["dob"].append(_normalize_dob(get(row, "D.O.B")))
            for n in _split_multi(get(row, "Nationality(/ies)"), r"[|;,]"):
                g["nationalities"].append(n)
            for col in ("National Identifier number", "National Identifier additional information",
                        "Passport number", "Passport additional information", "IMO number"):
                val = get(row, col)
                if val:
                    g["ids"].append(val)
                    g["id_texts"].append(val)
            biz = get(row, "Business registration number (s)")
            if biz:
                g["id_texts"].append(biz)
                for digits in _run_digits(biz):
                    if len(digits) in (8, 9):
                        g["ids"].append(digits)
            if get(row, "Position"):
                g["positions"].append(get(row, "Position"))
            for col in ("Subsidiaries", "Parent company"):
                if get(row, col):
                    g["related_entities"].append(get(row, col))
            if not g["designated"]:
                g["designated"] = _parse_dd_mm_yyyy(get(row, "Date Designated"))

    if not groups:
        raise LayoutError("UK Sanctions List: no data rows after header")
    records = []
    for key, g in groups.items():
        names = _uniq(g["names"])
        if not names:
            continue
        primary = (_uniq(g["primary"]) or names)[0]
        aliases = [n for n in names if n.casefold() != primary.casefold()] + g["nonlatin"]
        dt_lower = {d.casefold() for d in g["desig_types"]}
        if "individual" in dt_lower:
            entity_type = "individual"
        elif "entity" in dt_lower:
            entity_type = "entity"
        elif dt_lower & {"ship", "vessel"}:
            entity_type = "vessel"
        elif dt_lower & {"aircraft"}:
            entity_type = "aircraft"
        else:
            entity_type = "other"
        if entity_type == "individual":
            addresses = _uniq([t[7] for t in g["addresses"] if t[7]])
        else:
            addresses = _uniq([_address_join(list(t[:6]) + [t[6], t[7]]) for t in g["addresses"]])
            addresses = [a for a in addresses if a]
        reason = _excerpt("; ".join(_uniq(g["reasons"] + (g["other_info"] if not g["reasons"] else []))))
        rec = _make_record(
            "uk_sanctions", record_id=key, name=primary, aliases=aliases,
            entity_type=entity_type, programmes=g["regimes"], measures=g["measures"],
            nationalities=g["nationalities"], countries=g["countries"],
            addresses=addresses, places_of_birth=g["places_of_birth"],
            ids=g["ids"], extra_id_texts=g["id_texts"], dob=g["dob"],
            listed_on=g["designated"], reason=reason, source_date=report_iso,
            reference=g["gid"], positions=g["positions"],
            related_entities=g["related_entities"],
        )
        records.append(rec)
    info = {"source_date": report_iso, "report_date": report_raw,
            "rows": rows, "records": len(records)}
    return records, info


def parse_eu_sanctions(path) -> tuple:
    """Parse the EU consolidated CSV (UTF-8 BOM, ';' delimiter) grouped by Entity_LogicalId."""
    with open(str(path), "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.reader(fh, delimiter=";")
        try:
            header = next(reader)
        except StopIteration:
            raise LayoutError("EU list: empty file")
        idx = {h.strip(): i for i, h in enumerate(header)}
        if "Entity_LogicalId" not in idx or "fileGenerationDate" not in idx:
            raise LayoutError("EU list: header missing Entity_LogicalId/fileGenerationDate")
        if not any(c in idx for c in ("NameAlias_WholeName", "NameAlias_LastName",
                                      "NameAlias_FirstName")):
            raise LayoutError("EU list: header missing NameAlias columns")

        def get(row, col):
            i = idx.get(col)
            if i is None or i >= len(row):
                return ""
            return _clean(row[i])

        groups = {}
        rows = 0
        file_date = ""
        for row in reader:
            if not row or not any(_clean(c) for c in row):
                continue
            rows += 1
            if not file_date:
                file_date = get(row, "fileGenerationDate")
            eid = get(row, "Entity_LogicalId")
            if not eid:
                continue
            g = groups.get(eid)
            if g is None:
                g = {
                    "names": [], "programmes": [], "refs": [], "pub_urls": [],
                    "listed": "", "details": [], "remarks": [], "subject": [],
                    "class_codes": [], "addresses": [], "address_keys": set(),
                    "countries": [], "dobs": [], "places_birth": [], "ids": [],
                    "nationalities": [],
                }
                groups[eid] = g
            whole = get(row, "NameAlias_WholeName")
            if not whole:
                last = get(row, "NameAlias_LastName")
                first = get(row, "NameAlias_FirstName")
                middle = get(row, "NameAlias_MiddleName")
                whole = " ".join(x for x in (first, middle, last) if x)
            if whole:
                g["names"].append(whole)
            if get(row, "Entity_SubjectType"):
                g["subject"].append(get(row, "Entity_SubjectType"))
            if get(row, "Entity_SubjectType_ClassificationCode"):
                g["class_codes"].append(get(row, "Entity_SubjectType_ClassificationCode"))
            if get(row, "Entity_Regulation_Programme"):
                g["programmes"].append(get(row, "Entity_Regulation_Programme"))
            if get(row, "Entity_EU_ReferenceNumber") and not g["refs"]:
                g["refs"].append(get(row, "Entity_EU_ReferenceNumber"))
            if get(row, "Entity_Regulation_PublicationUrl"):
                g["pub_urls"].append(get(row, "Entity_Regulation_PublicationUrl"))
            if not g["listed"] and get(row, "Entity_DesignationDate"):
                g["listed"] = _clean(get(row, "Entity_DesignationDate"))
            if get(row, "Entity_DesignationDetails"):
                g["details"].append(_excerpt(get(row, "Entity_DesignationDetails")))
            if get(row, "Entity_Remark"):
                g["remarks"].append(_excerpt(get(row, "Entity_Remark")))
            addr = (get(row, "Address_Street"), get(row, "Address_PoBox"),
                    get(row, "Address_City"), get(row, "Address_Region"),
                    get(row, "Address_Place"), get(row, "Address_ZipCode"),
                    get(row, "Address_CountryDescription"))
            if any(addr):
                if addr not in g["address_keys"]:
                    g["address_keys"].add(addr)
                    g["addresses"].append(addr)
            if addr[6]:
                g["countries"].append(addr[6])
            if get(row, "BirthDate_CountryDescription"):
                g["countries"].append(get(row, "BirthDate_CountryDescription"))
            birth = get(row, "BirthDate_BirthDate")
            if not birth and get(row, "BirthDate_Year"):
                birth = get(row, "BirthDate_Year")
            if not birth and (get(row, "BirthDate_YearRangeFrom") or get(row, "BirthDate_YearRangeTo")):
                birth = "-".join(x for x in (get(row, "BirthDate_YearRangeFrom"),
                                             get(row, "BirthDate_YearRangeTo")) if x)
            if birth:
                g["dobs"].append(_normalize_dob(birth))
            place = _address_join([get(row, "BirthDate_Place"), get(row, "BirthDate_City"),
                                   get(row, "BirthDate_Region"),
                                   get(row, "BirthDate_CountryDescription")])
            if place:
                g["places_birth"].append(place)
            ident = get(row, "Identification_Number")
            if ident:
                g["ids"].append(ident)
            if get(row, "Citizenship_CountryDescription"):
                g["nationalities"].append(get(row, "Citizenship_CountryDescription"))

    if not groups:
        raise LayoutError("EU list: no data rows after header")
    source_date = _parse_dd_mm_yyyy(file_date)
    if not source_date and re.fullmatch(r"\d{4}-\d{2}-\d{2}", file_date):
        source_date = file_date
    if not source_date:
        raise LayoutError("EU list: unparseable fileGenerationDate in first row")
    records = []
    for eid, g in groups.items():
        names = _uniq(g["names"])
        if not names:
            continue
        primary = names[0]
        aliases = names[1:]
        subj = {s.casefold() for s in g["subject"]}
        cls = {c.casefold() for c in g["class_codes"]}
        if cls & {"person", "individual"} or subj & {"p"}:
            entity_type = "individual"
        elif cls & {"enterprise", "entity", "company"} or subj & {"e"}:
            entity_type = "entity"
        elif cls & {"vessel", "ship"}:
            entity_type = "vessel"
        elif cls & {"aircraft"}:
            entity_type = "aircraft"
        else:
            entity_type = "other"
        if entity_type == "individual":
            # city/region + country only; rows with just a country/street add nothing coarse
            addresses = _uniq([_address_join([a[2], a[3], a[6]]) for a in g["addresses"]
                              if a[2] or a[3]])
        else:
            addresses = _uniq([_address_join([a[0], a[1], a[2], a[3], a[4], a[5], a[6]])
                              for a in g["addresses"]])
            addresses = [a for a in addresses if a]
        reason = _excerpt("; ".join(_uniq(g["details"] + g["remarks"])))
        reason = reason.replace("\\n", " ")
        rec = _make_record(
            "eu_sanctions", record_id=eid, name=primary, aliases=aliases,
            entity_type=entity_type, programmes=g["programmes"],
            nationalities=g["nationalities"], countries=g["countries"],
            addresses=addresses, places_of_birth=g["places_birth"], ids=g["ids"],
            dob=g["dobs"], listed_on=g["listed"],
            reason=reason, source_date=source_date,
            reference=(g["refs"][0] if g["refs"] else ""),
            publication_url=(g["pub_urls"][0] if g["pub_urls"] else ""),
        )
        records.append(rec)
    info = {"source_date": source_date, "file_generation_date": file_date,
            "rows": rows, "records": len(records)}
    return records, info


def parse_un_consolidated(path) -> tuple:
    """Parse the UN Security Council consolidated XML (INDIVIDUAL/ENTITY entries)."""
    records = []
    date_generated = ""
    try:
        context = ET.iterparse(str(path), events=("start", "end"))
        event, root = next(context)
        if event != "start" or _local(root.tag) != "CONSOLIDATED_LIST":
            raise LayoutError(f"UN list: expected <CONSOLIDATED_LIST> root, got <{_local(root.tag)}>")
        date_generated = _clean(root.attrib.get("dateGenerated", ""))
        for event, elem in context:
            if event != "end":
                continue
            tag = _local(elem.tag)
            if tag in ("INDIVIDUAL", "ENTITY"):
                rec = _un_entry(elem, "individual" if tag == "INDIVIDUAL" else "entity")
                if rec is not None:
                    records.append(rec)
                elem.clear()
                root.clear()
    except LayoutError:
        raise
    except ET.ParseError as e:
        raise LayoutError(f"UN list: XML parse error: {e}") from e
    if not date_generated:
        raise LayoutError("UN list: dateGenerated attribute missing")
    if not records:
        raise LayoutError("UN list: no INDIVIDUAL/ENTITY entries")
    source_date = date_generated[:10] if re.match(r"\d{4}-\d{2}-\d{2}", date_generated) else ""
    if not source_date:
        raise LayoutError("UN list: unparseable dateGenerated")
    for rec in records:
        rec["source_date"] = source_date
    info = {"source_date": source_date, "date_generated": date_generated,
            "rows": len(records), "records": len(records)}
    return records, info


def _un_entry(elem, entity_type: str) -> Optional[dict]:
    dataid = _child_text(elem, "DATAID")
    first = _child_text(elem, "FIRST_NAME")
    second = _child_text(elem, "SECOND_NAME")
    third = _child_text(elem, "THIRD_NAME")
    fourth = _child_text(elem, "FOURTH_NAME")
    name = " ".join(x for x in (first, second, third, fourth) if x)
    if not name and not dataid:
        return None
    ref = _child_text(elem, "REFERENCE_NUMBER")
    list_type = _child_text(elem, "UN_LIST_TYPE")
    listed_on = _child_text(elem, "LISTED_ON")
    aliases = []
    for tag in ("INDIVIDUAL_ALIAS", "ENTITY_ALIAS"):
        for a in _children(elem, tag):
            an = _child_text(a, "ALIAS_NAME")
            if an:
                aliases.append(an)
    nationalities = []
    for n in _children(elem, "NATIONALITY"):
        vals = [_clean(v.text or "") for v in _children(n, "VALUE") if _clean(v.text or "")]
        nationalities.extend(vals or ([_clean(n.text or "")] if _clean(n.text or "") else []))
    addresses = []
    countries = []
    for atag in ("INDIVIDUAL_ADDRESS", "ENTITY_ADDRESS"):
        for a in _children(elem, atag):
            country = _child_text(a, "COUNTRY")
            if country:
                countries.append(country)
            if entity_type == "individual":
                summary = _address_join([
                    _child_text(a, "CITY"), _child_text(a, "STATE_PROVINCE"), country])
            else:
                summary = _address_join([
                    _child_text(a, "STREET"), _child_text(a, "ADDRESS_LINE_1"),
                    _child_text(a, "ADDRESS_LINE_2"), _child_text(a, "ADDRESS_LINE_3"),
                    _child_text(a, "CITY"), _child_text(a, "STATE_PROVINCE"),
                    _child_text(a, "ZIP_CODE"), country])
            if summary:
                addresses.append(summary)
    places = []
    for p in _children(elem, "INDIVIDUAL_PLACE_OF_BIRTH"):
        place = _address_join([
            _child_text(p, "CITY"), _child_text(p, "STATE_PROVINCE"),
            _child_text(p, "COUNTRY")])
        if place:
            places.append(place)
        if _child_text(p, "COUNTRY"):
            countries.append(_child_text(p, "COUNTRY"))
    dobs = []
    for d in _children(elem, "INDIVIDUAL_DATE_OF_BIRTH"):
        val = _child_text(d, "DATE")
        if not val:
            year = _child_text(d, "YEAR")
            if year:
                val = year
        if not val:
            yf, yt = _child_text(d, "FROM_YEAR"), _child_text(d, "TO_YEAR")
            if yf or yt:
                val = "-".join(x for x in (yf, yt) if x)
        if not val:
            val = _child_text(d, "NOTE")
        if val:
            dobs.append(_normalize_dob(val))
    ids = []
    for doc in _children(elem, "INDIVIDUAL_DOCUMENT"):
        num = _child_text(doc, "NUMBER")
        dtype = _child_text(doc, "TYPE_OF_DOCUMENT")
        if num:
            ids.append(num)
    reason = _excerpt(_child_text(elem, "COMMENTS1"))
    rec = _make_record(
        "un_consolidated", record_id=(ref or dataid), name=name, aliases=aliases,
        entity_type=entity_type, programmes=[list_type] if list_type else [],
        nationalities=nationalities, countries=countries, addresses=addresses,
        places_of_birth=places, ids=ids, dob=dobs, listed_on=listed_on,
        reason=reason, reference=dataid,
    )
    return rec


def parse_wb_debarment(path, today: Optional[str] = None) -> tuple:
    """Parse the World Bank SANCTIONED_FIRM JSON, merging duplicate entity rows."""
    today = today or _utc_today()
    try:
        with open(str(path), "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except (ValueError, OSError) as e:
        raise LayoutError(f"World Bank: invalid JSON: {e}") from e
    if not isinstance(data, dict) or not isinstance(data.get("response"), dict):
        raise LayoutError("World Bank: response object missing")
    rows = data["response"].get("ZPROCSUPP")
    if not isinstance(rows, list):
        raise LayoutError("World Bank: response.ZPROCSUPP list missing")
    if rows:
        required = {"SUPP_ID", "SUPP_NAME", "SUPP_ELIG_STAT", "DEBAR_FROM_DATE", "DEBAR_TO_DATE"}
        if not required.issubset(rows[0].keys()):
            missing = sorted(required - set(rows[0].keys()))
            raise LayoutError("World Bank: ZPROCSUPP row missing fields: " + ", ".join(missing))
    source_date = ""
    for r in rows:
        for col in ("LAST_REFRESH_DATE", "UPD_DATE"):
            v = _clean(r.get(col))
            if re.match(r"\d{4}-\d{2}-\d{2}", v) and v[:10] > source_date:
                source_date = v[:10]
    type_map = {"F": "entity", "I": "individual", "C": "entity", "U": "other"}
    groups = {}
    skipped = 0
    for r in rows:
        name = _clean(r.get("SUPP_NAME"))
        if not name:
            skipped += 1
            continue
        supid = _clean(r.get("SUPP_ID"))
        status = _clean(r.get("SUPP_ELIG_STAT")).upper()
        frm = _clean(r.get("DEBAR_FROM_DATE"))[:10]
        to_raw = _clean(r.get("DEBAR_TO_DATE"))[:10]
        country = _clean(r.get("COUNTRY_NAME"))
        entity_type = type_map.get(_clean(r.get("SUPP_TYPE_CODE")).upper(), "other")
        key = (_deb_primary_key(name) or name.casefold(), country, frm, to_raw)
        g = groups.get(key)
        if g is None:
            g = {
                "ids": [], "names": [], "aliases": [], "addresses": [], "cities": [],
                "countries": [], "reasons": [], "footnotes": [], "ids_text": [],
                "statuses": [], "entity_type": entity_type, "name": name, "sup_ids": [],
                "country": country, "frm": frm, "to": to_raw,
            }
            groups[key] = g
        g["sup_ids"].append(supid)
        g["names"].append(name)
        g["statuses"].append(status)
        if entity_type != "other" and g["entity_type"] == "other":
            g["entity_type"] = entity_type
        if country:
            g["countries"].append(country)
        city = _clean(r.get("SUPP_CITY"))
        if city:
            g["cities"].append(city)
        addr = _clean(r.get("SUPP_ADDR"))
        if entity_type == "individual":
            summary = _address_join([city, country])
        else:
            summary = _address_join([addr, city, country])
        if summary:
            g["addresses"].append(summary)
        if _clean(r.get("DEBAR_REASON")):
            g["reasons"].append(_clean(r.get("DEBAR_REASON")))
        if _clean(r.get("ADD_SUPP_INFO")):
            g["footnotes"].append(_clean(r.get("ADD_SUPP_INFO")))
        reg = _clean(r.get("REGISTER_ID"))
        if reg:
            g["ids_text"].append(reg)
            for digits in _run_digits(reg):
                if len(digits) == 9:
                    g["ids"].append(digits)
    records = []
    for key, g in groups.items():
        names = _uniq(g["names"])
        # Use the (numerically) smallest SUPP_ID for a deterministic record_id.
        numeric_ids = [int(x) for x in g["sup_ids"] if x.isdigit()]
        if numeric_ids:
            primary = str(min(numeric_ids))
        else:
            primary = sorted(g["sup_ids"])[0] if g["sup_ids"] else names[0]
        aliases = [n for n in names if n.casefold() != names[0].casefold()]
        statuses = {s for s in g["statuses"] if s}
        indefinite = g["to"] in ("2999-12-31", "2999-12-30") or bool(re.match(r"2999", g["to"]))
        to_iso = "" if indefinite else g["to"]
        frm_iso = g["frm"]
        active_status = bool(statuses & {"DEBARRED", "X-DEBARRED"})
        active = active_status and (indefinite or not to_iso or to_iso >= today) \
            and (not frm_iso or frm_iso <= today)
        reasons = _uniq(g["reasons"])
        footnotes = _uniq(g["footnotes"])
        reason_text = "; ".join(reasons)
        if footnotes:
            reason_text = (reason_text + " " if reason_text else "") + \
                " ".join(f"[footnote {f}]" for f in footnotes)
        rec = _make_record(
            "wb_debarment", record_id=primary, name=names[0], aliases=aliases,
            entity_type=g["entity_type"], programmes=reasons,
            nationalities=[], countries=g["countries"], addresses=g["addresses"],
            ids=g["ids"], extra_id_texts=g["ids_text"], dob=[], listed_on=frm_iso,
            from_=frm_iso, to=to_iso, active=bool(active), indefinite=bool(indefinite),
            reason=_excerpt(reason_text), source_date=source_date,
        )
        records.append(rec)
    info = {"source_date": source_date, "rows": len(rows), "records": len(records),
            "skipped": skipped}
    return records, info


def parse_ebrd_ineligible(path, today: Optional[str] = None, source_date: str = "") -> tuple:
    """Parse the EBRD ineligible-entities CSV (leading-space headers, DD-MM-YYYY dates)."""
    today = today or _utc_today()
    with open(str(path), "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.reader(fh)
        try:
            header = next(reader)
        except StopIteration:
            raise LayoutError("EBRD: empty file")
        hdr = [h.strip() for h in header]
        idx = {h: i for i, h in enumerate(hdr)}
        required = ("Name Of Entity", "Notice type", "Nationality", "Reason for debarment",
                    "Grounds", "Start date", "End date")
        missing = [c for c in required if c not in idx]
        if missing:
            raise LayoutError("EBRD: header missing columns: " + ", ".join(missing))

        def get(row, col):
            i = idx.get(col)
            if i is None or i >= len(row):
                return ""
            return _clean(row[i])

        groups = {}
        rows = 0
        for row in reader:
            if not row or not any(_clean(c) for c in row):
                continue
            rows += 1
            raw_name = get(row, "Name Of Entity")
            if not raw_name:
                continue
            parts = _split_aliases_name(raw_name)
            if not parts:
                continue
            primary = parts[0]
            special = get(row, "Name (special charcters)")
            if special:
                sparts = _split_aliases_name(special)
                parts.append(sparts[0] if sparts else special)
            notice = get(row, "Notice type")
            nationality = get(row, "Nationality")
            reason_raw = get(row, "Reason for debarment")
            grounds = get(row, "Grounds")
            jurisdiction = get(row, "Jurisdiction of judgement")
            start_iso = _parse_dd_mm_yyyy(get(row, "Start date"))
            end_raw = get(row, "End date")
            end_iso = _parse_dd_mm_yyyy(end_raw)
            ongoing = (not end_raw) or ("ongoing" in end_raw.casefold())
            if ongoing:
                end_iso = ""
            effective_iso = _parse_dd_mm_yyyy(get(row, "Notice effective at EBRD"))
            address = get(row, "Address")
            entity_type = {"firm": "entity", "individual": "individual"}.get(
                notice.casefold(), "other")
            key = (_deb_primary_key(primary), start_iso, end_iso or ("ongoing" if ongoing else ""),
                   notice.casefold(), _norm_country(nationality),
                   _clean(reason_raw).casefold(), _clean(grounds).casefold())
            g = groups.get(key)
            if g is None:
                g = {
                    "primary": primary, "aliases": parts[1:], "entity_type": entity_type,
                    "nationality": nationality, "reason": reason_raw, "grounds": grounds,
                    "jurisdiction": jurisdiction, "start": start_iso, "end": end_iso,
                    "ongoing": ongoing, "effective": effective_iso, "addresses": [],
                }
                groups[key] = g
            else:
                g["aliases"].extend(parts[1:])
            if entity_type == "entity" and address:
                g["addresses"].append(address)
    if not groups:
        raise LayoutError("EBRD: no data rows after header")
    records = []
    for key, g in groups.items():
        indefinite = bool(g["ongoing"])
        active = (indefinite or bool(g["end"] and g["end"] >= today)) \
            and (not g["start"] or g["start"] <= today)
        digest = hashlib.sha1("|".join(str(x) for x in key).encode("utf-8")).hexdigest()[:12]
        reason_parts = [g["reason"]]
        if g["jurisdiction"] and g["jurisdiction"].casefold() not in g["reason"].casefold():
            reason_parts.append(g["jurisdiction"])
        rec = _make_record(
            "ebrd_ineligible", record_id="ebrd-" + digest, name=g["primary"],
            aliases=g["aliases"], entity_type=g["entity_type"],
            programmes=[g["grounds"]] if g["grounds"] else [],
            nationalities=[g["nationality"]] if g["nationality"] else [],
            countries=[], addresses=g["addresses"], ids=[], dob=[],
            listed_on=(g["effective"] or g["start"]), from_=g["start"], to=g["end"],
            active=bool(active), indefinite=indefinite,
            reason=_excerpt("; ".join(x for x in reason_parts if x)),
            source_date=source_date,
        )
        records.append(rec)
    info = {"source_date": source_date, "rows": rows, "records": len(records)}
    return records, info


def parse_idb_sanctions(path, today: Optional[str] = None) -> tuple:
    """Parse the cached IDB CKAN payload (package + records, or a raw datastore result)."""
    today = today or _utc_today()
    try:
        with open(str(path), "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except (ValueError, OSError) as e:
        raise LayoutError(f"IDB: invalid JSON: {e}") from e
    package = None
    rows = None
    if isinstance(data, dict) and isinstance(data.get("records"), list):
        rows = data["records"]
        package = data.get("package") if isinstance(data.get("package"), dict) else None
    elif isinstance(data, dict) and isinstance(data.get("result"), dict) \
            and isinstance(data["result"].get("records"), list):
        rows = data["result"]["records"]
    elif isinstance(data, list):
        rows = data
    if not isinstance(rows, list):
        raise LayoutError("IDB: records list missing")
    if rows:
        required = {"Title", "From", "To"}
        if not required.issubset(rows[0].keys()):
            missing = sorted(required - set(rows[0].keys()))
            raise LayoutError("IDB: record missing fields: " + ", ".join(missing))
    source_date = ""
    license_name = ""
    if isinstance(package, dict):
        result = package.get("result") if isinstance(package.get("result"), dict) else package
        license_name = _clean(result.get("license_title") or result.get("license_id"))
        dates = []
        for key in ("metadata_modified", "modified"):
            v = _clean(result.get(key))
            if re.match(r"\d{4}-\d{2}-\d{2}", v):
                dates.append(v[:10])
        for res in result.get("resources") or []:
            if isinstance(res, dict):
                v = _clean(res.get("last_modified"))
                if re.match(r"\d{4}-\d{2}-\d{2}", v):
                    dates.append(v[:10])
        if dates:
            source_date = max(dates)
    if rows and not source_date:
        # Fall back to retrieved_at in the cache wrapper, if present.
        v = _clean(data.get("retrieved_at")) if isinstance(data, dict) else ""
        if re.match(r"\d{4}-\d{2}-\d{2}", v):
            source_date = v[:10]
    groups = {}
    for r in rows:
        if not isinstance(r, dict):
            continue
        raw_title = _clean(r.get("Title"))
        title = re.sub(r"\s*\(\s*$", "", raw_title).strip()
        if not title:
            continue
        other = _clean(r.get("Other Name"))
        aliases = [other] if other else []
        entity = _clean(r.get("Entity")).casefold()
        entity_type = "individual" if entity == "individual" else (
            "entity" if entity in {"firm", "company", "enterprise"} else "other")
        frm = _clean(r.get("From"))[:10]
        to_raw = _clean(r.get("To"))
        ongoing = (not to_raw) or to_raw.casefold().startswith("ongoing")
        to_iso = "" if ongoing else to_raw[:10]
        if to_iso.startswith("2999"):
            indefinite = True
            to_iso = ""
        else:
            indefinite = bool(ongoing)
        nationality = _split_multi(r.get("Nationality"), r"[,;]")
        country = _split_multi(r.get("Country"), r"[,;]")
        source = _clean(r.get("Source"))
        practice = _clean(r.get("Prohibited Practice"))
        key = (_deb_primary_key(title) or title.casefold(), frm, to_iso if not ongoing else "Ongoing",
               _norm_country(nationality[0] if nationality else ""), source)
        g = groups.get(key)
        if g is None:
            g = {
                "title": title, "aliases": list(aliases), "entity_type": entity_type,
                "frm": frm, "to": to_iso, "indefinite": indefinite,
                "nationality": nationality, "country": country, "source": source,
                "practice": practice, "record_ids": [],
                "sancion": _clean(r.get("Tipo de sancion del BID")),
            }
            groups[key] = g
        else:
            g["aliases"].extend(aliases + [title])
        rid = _clean(r.get("_id"))
        if rid:
            g["record_ids"].append(rid)
    records = []
    for key, g in groups.items():
        numeric = [int(x) for x in g["record_ids"] if x.isdigit()]
        if numeric:
            record_id = str(min(numeric))
        elif g["record_ids"]:
            record_id = sorted(g["record_ids"])[0]
        else:
            record_id = "idb-" + hashlib.sha1(repr(key).encode("utf-8")).hexdigest()[:12]
        indefinite = bool(g["indefinite"])
        active = (indefinite or not g["to"] or g["to"] >= today) \
            and (not g["frm"] or g["frm"] <= today)
        reason_parts = [g["practice"]] if g["practice"] else []
        rec = _make_record(
            "idb_sanctions", record_id=record_id, name=g["title"], aliases=g["aliases"],
            entity_type=g["entity_type"],
            programmes=[g["source"]] if g["source"] else [],
            nationalities=g["nationality"], countries=g["country"],
            addresses=[], ids=[], dob=[], listed_on=g["frm"], from_=g["frm"],
            to=g["to"], active=bool(active), indefinite=indefinite,
            reason=_excerpt("; ".join(reason_parts)), source_date=source_date,
            reference=g["sancion"],
        )
        records.append(rec)
    info = {"source_date": source_date, "rows": len(rows), "records": len(records),
            "license": license_name}
    return records, info


_PARSERS = {
    "ofac_sdn": parse_ofac_sdn,
    "uk_sanctions": parse_uk_sanctions,
    "eu_sanctions": parse_eu_sanctions,
    "un_consolidated": parse_un_consolidated,
    "wb_debarment": parse_wb_debarment,
    "ebrd_ineligible": parse_ebrd_ineligible,
    "idb_sanctions": parse_idb_sanctions,
}


# ── HTTP transport ───────────────────────────────────────────────
class _LimitedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Follow at most five redirects (OFAC 302 -> S3)."""
    max_repeats = 5
    max_redirections = 5


_OPENER = urllib.request.build_opener(_LimitedRedirectHandler())


def _urlopen(req, timeout):
    """Module-level indirection so offline tests can replace the transport."""
    return _OPENER.open(req, timeout=timeout)


# ── cache helpers ────────────────────────────────────────────────
def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _remove_quiet(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _write_json_atomic(path: str, obj) -> None:
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            _remove_quiet(tmp)


class SanctionsAPI(_StrictBase):
    """Cached screening across US/UK/EU/UN sanctions and World Bank/EBRD/IDB debarments.

    Methods
    -------
    screen(name="", id_code="", first_name="", last_name="", nationality="",
           birth_date="", lists=None, limit=50, refresh=False) -> dict
    debarment(name="", id_code="", limit=50, refresh=False) -> dict
    list_status() -> dict
    refresh(lists=None) -> dict
    """

    UA = UA
    TIMEOUT = 120

    def __init__(self, rate_limit: float = 1.5, cache_dir: Optional[str] = None,
                 timeout: float = 120):
        super().__init__(rate_limit=rate_limit)
        self._cache_dir = os.path.abspath(cache_dir) if cache_dir else os.path.join(state_dir(), CACHE_SUBDIR)
        self.TIMEOUT = timeout
        self._memo = {}

    # ── cache paths / metadata ────────────────────────────────
    def _paths(self, key: str) -> tuple:
        raw = os.path.join(self._cache_dir, LIST_DEFS[key]["file"])
        meta = os.path.join(self._cache_dir, key + ".meta.json")
        return raw, meta

    def _read_meta(self, key: str) -> Optional[dict]:
        _, mp = self._paths(key)
        try:
            with open(mp, "r", encoding="utf-8") as fh:
                meta = json.load(fh)
        except (OSError, ValueError):
            return None
        if not isinstance(meta, dict):
            return None
        return meta

    def _cache_check(self, key: str, meta: Optional[dict], verify_hash: bool = False) -> tuple:
        if not meta:
            return False, "missing_meta"
        raw, _ = self._paths(key)
        try:
            st = os.stat(raw)
        except OSError:
            return False, "missing_file"
        if meta.get("size") != st.st_size:
            return False, "size_mismatch"
        if verify_hash:
            sha = meta.get("sha256") or ""
            if not sha or _file_sha256(raw) != sha:
                return False, "checksum_mismatch"
        return True, "ok"

    def _is_stale(self, meta: dict) -> bool:
        ts = _parse_ts(meta.get("checked_at") or meta.get("downloaded_at"))
        if ts is None:
            return True
        age = (_utc_now() - ts).total_seconds()
        return age >= TTL_SECONDS

    def _parse_file(self, key: str, path: str, source_date_fallback: str = "") -> tuple:
        if key == "ebrd_ineligible":
            return parse_ebrd_ineligible(path, today=_utc_today(), source_date=source_date_fallback)
        if key == "wb_debarment":
            return parse_wb_debarment(path, today=_utc_today())
        if key == "idb_sanctions":
            return parse_idb_sanctions(path, today=_utc_today())
        return _PARSERS[key](path)

    def _load_cached_records(self, key: str, meta: dict) -> tuple:
        """Verify checksum (unless memoised for this exact file), parse and memoise."""
        raw, _ = self._paths(key)
        st = os.stat(raw)
        sha = meta.get("sha256") or ""
        memo = self._memo.get(key)
        if memo and sha and memo.get("sha256") == sha and memo.get("size") == st.st_size \
                and memo.get("mtime_ns") == st.st_mtime_ns:
            return memo["records"], memo.get("info", {})
        if sha and _file_sha256(raw) != sha:
            raise CacheIntegrityError("cache checksum mismatch")
        records, info = self._parse_file(key, raw, meta.get("source_date", ""))
        self._memo[key] = {"sha256": sha, "mtime_ns": st.st_mtime_ns, "size": st.st_size,
                           "records": records, "info": info}
        return records, info

    # ── HTTP ──────────────────────────────────────────────────
    def _http_get(self, url: str, dest_path: Optional[str] = None, headers: Optional[dict] = None,
                  data=None, method: Optional[str] = None, max_bytes: Optional[int] = None,
                  retries: int = 1) -> dict:
        """One paced request (with one retry on network/502/503/504) -> metadata dict or error dict."""
        hdrs = {"User-Agent": self.UA, "Accept": "*/*", "Accept-Language": "en"}
        if headers:
            hdrs.update(headers)
        body = None
        if data is not None:
            if isinstance(data, str):
                body = data.encode("utf-8")
            elif isinstance(data, dict):
                body = urllib.parse.urlencode(data, doseq=True).encode("utf-8")
            else:
                body = data
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded; charset=UTF-8")
        method = method or ("POST" if body is not None else "GET")
        host = _safe_url(url)
        last_error = None
        for attempt in range(retries + 1):
            self._wait_rate_limit()
            req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
            try:
                resp = _urlopen(req, self.TIMEOUT)
                with resp:
                    status = int(getattr(resp, "status", None) or getattr(resp, "code", None) or 200)
                    rh = _lower_headers(resp.headers)
                    if status == 304:
                        return {"status": 304, "not_modified": True, "headers": rh}
                    cl = rh.get("content-length")
                    if max_bytes and cl and str(cl).strip().isdigit() and int(cl) > max_bytes:
                        return _err(f"{host}: response Content-Length {cl} exceeds cap {max_bytes} bytes",
                                    "layout_changed")
                    if status >= 400:
                        return _err(f"{host}: HTTP {status}", _http_code(status), http_status=status)
                    h = hashlib.sha256()
                    total = 0
                    chunks = [] if dest_path is None else None
                    fh = open(dest_path, "wb") if dest_path else None
                    too_big = False
                    try:
                        while True:
                            chunk = resp.read(65536)
                            if not chunk:
                                break
                            total += len(chunk)
                            if max_bytes and total > max_bytes:
                                too_big = True
                                break
                            h.update(chunk)
                            if fh is not None:
                                fh.write(chunk)
                            else:
                                chunks.append(chunk)
                    finally:
                        if fh is not None:
                            fh.close()
                    if too_big:
                        if dest_path:
                            _remove_quiet(dest_path)
                        return _err(f"{host}: response exceeds cap {max_bytes} bytes", "layout_changed")
                    out = {
                        "status": status, "headers": rh, "size": total, "sha256": h.hexdigest(),
                        "etag": rh.get("etag") or "", "last_modified": rh.get("last-modified") or "",
                        "content_type": rh.get("content-type") or "",
                    }
                    if chunks is not None:
                        out["body"] = b"".join(chunks)
                    return out
            except urllib.error.HTTPError as e:
                rh = _lower_headers(e.headers) if e.headers is not None else {}
                if e.code == 304:
                    return {"status": 304, "not_modified": True, "headers": rh}
                if e.code in (502, 503, 504) and attempt < retries:
                    continue
                return _err(f"{host}: HTTP {e.code} {e.reason}", _http_code(e.code), http_status=e.code)
            except (socket.timeout, TimeoutError) as e:
                last_error = _err(f"{host}: timeout: {e}", "timeout")
                if attempt < retries:
                    continue
                return last_error
            except urllib.error.URLError as e:
                reason = getattr(e, "reason", e)
                if isinstance(reason, (socket.timeout, TimeoutError)):
                    last_error = _err(f"{host}: timeout: {reason}", "timeout")
                else:
                    last_error = _err(f"{host}: network error: {reason}", "network_error")
                if attempt < retries:
                    continue
                return last_error
            except Exception as e:  # noqa: BLE001 - all network failures are structured
                last_error = _err(f"{host}: network error: {type(e).__name__}: {e}", "network_error")
                if attempt < retries:
                    continue
                return last_error
        return last_error or _err(f"{host}: retries exhausted", "network_error")

    # ── fetching and installing cache ─────────────────────────
    def _install(self, key: str, tmp_path: str, res: dict, records: list, info: dict) -> dict:
        d = LIST_DEFS[key]
        raw_path, meta_path = self._paths(key)
        os.makedirs(self._cache_dir, exist_ok=True)
        os.replace(tmp_path, raw_path)
        now = _now_iso()
        meta = {
            "list": key,
            "list_name": d["list_name"],
            "category": d["category"],
            "url": d["url"],
            "downloaded_at": now,
            "checked_at": now,
            "source_date": _clean(info.get("source_date")),
            "etag": res.get("etag") or "",
            "last_modified": res.get("last_modified") or "",
            "size": int(res.get("size") or os.path.getsize(raw_path)),
            "sha256": res.get("sha256") or _file_sha256(raw_path),
            "records": len(records),
            "rows": int(info.get("rows") if info.get("rows") is not None else len(records)),
            "content_type": res.get("content_type") or "",
            "license": d.get("license", ""),
            "note": d.get("note", ""),
        }
        extra = {k: v for k, v in info.items()
                 if k not in ("source_date", "rows", "records") and v not in (None, "")}
        if extra:
            meta["details"] = extra
        _write_json_atomic(meta_path, meta)
        st = os.stat(raw_path)
        self._memo[key] = {"sha256": meta["sha256"], "mtime_ns": st.st_mtime_ns,
                           "size": st.st_size, "records": records, "info": info}
        return meta

    def _fetch_generic(self, key: str, cond_meta: Optional[dict]) -> dict:
        d = LIST_DEFS[key]
        os.makedirs(self._cache_dir, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=key + ".", suffix=".part", dir=self._cache_dir)
        os.close(fd)
        try:
            headers = {}
            if cond_meta:
                if cond_meta.get("etag"):
                    headers["If-None-Match"] = cond_meta["etag"]
                if cond_meta.get("last_modified"):
                    headers["If-Modified-Since"] = cond_meta["last_modified"]
            data = None
            method = None
            if key == "ofac_sdn":
                headers["Accept"] = "text/xml,application/xml;q=0.9,*/*;q=0.8"
            elif key == "uk_sanctions":
                headers["Accept"] = "text/csv,application/octet-stream;q=0.9,*/*;q=0.8"
            elif key == "eu_sanctions":
                headers["Accept"] = "text/csv,text/plain;q=0.9,*/*;q=0.8"
            elif key == "un_consolidated":
                headers["Accept"] = "application/xml,text/xml;q=0.9,*/*;q=0.8"
            elif key == "wb_debarment":
                headers["Accept"] = "application/json"
                headers["apikey"] = WB_API_KEY
            elif key == "ebrd_ineligible":
                headers["Accept"] = "text/csv,*/*;q=0.8"
                data = EBRD_FORM_FIELDS
                method = "POST"
            res = self._http_get(d["url"], dest_path=tmp, headers=headers, data=data,
                                 method=method, max_bytes=d["max_bytes"])
            if "error" in res:
                return res
            if res.get("not_modified"):
                _remove_quiet(tmp)
                meta = dict(cond_meta or {})
                meta["checked_at"] = _now_iso()
                if res.get("headers", {}).get("etag"):
                    meta["etag"] = res["headers"]["etag"]
                if res.get("headers", {}).get("last-modified"):
                    meta["last_modified"] = res["headers"]["last-modified"]
                _write_json_atomic(self._paths(key)[1], meta)
                return {"not_modified": True, "meta": meta}
            fallback_sd = _http_date_to_iso(res.get("last_modified", ""))
            try:
                records, info = self._parse_file(key, tmp, fallback_sd)
            except LayoutError as e:
                return _err(str(e), "layout_changed")
            meta = self._install(key, tmp, res, records, info)
            return {"records": records, "info": info, "meta": meta}
        finally:
            if os.path.exists(tmp):
                _remove_quiet(tmp)

    def _fetch_idb(self, cond_meta: Optional[dict]) -> dict:
        headers = {"Accept": "application/json"}
        res = self._http_get(IDB_PACKAGE_URL, dest_path=None, headers=headers,
                             max_bytes=5_000_000)
        if "error" in res:
            return res
        try:
            pkg = json.loads((res.get("body") or b"").decode("utf-8", errors="replace"))
        except ValueError as e:
            return _err(f"IDB: package_show returned invalid JSON: {e}", "layout_changed")
        if not isinstance(pkg, dict) or not isinstance(pkg.get("result"), dict):
            return _err("IDB: package_show result object missing", "layout_changed")
        all_rows = []
        total = None
        offset = 0
        pages = 0
        while True:
            q = urllib.parse.urlencode({"resource_id": IDB_RESOURCE_ID,
                                        "limit": IDB_PAGE_SIZE, "offset": offset})
            url = IDB_DATASTORE_URL + "?" + q
            resp = self._http_get(url, dest_path=None, headers=headers, max_bytes=10_000_000)
            if "error" in resp:
                return resp
            try:
                payload = json.loads((resp.get("body") or b"").decode("utf-8", errors="replace"))
            except ValueError as e:
                return _err(f"IDB: datastore_search returned invalid JSON: {e}", "layout_changed")
            result = payload.get("result") if isinstance(payload, dict) else None
            if not isinstance(result, dict) or not isinstance(result.get("records"), list):
                return _err("IDB: datastore_search result.records missing", "layout_changed")
            if total is None:
                total = result.get("total")
                if not isinstance(total, int):
                    total = None
            page_rows = result["records"]
            all_rows.extend(page_rows)
            pages += 1
            offset += len(page_rows)
            if not page_rows:
                break
            if total is not None and offset >= total:
                break
            if total is None and len(page_rows) < IDB_PAGE_SIZE:
                break
            if pages >= IDB_MAX_PAGES:
                return _err(f"IDB: exceeded {IDB_MAX_PAGES} datastore pages", "layout_changed")
        if total is not None and len(all_rows) < total:
            return _err(f"IDB: datastore returned {len(all_rows)} of {total} records", "layout_changed")
        os.makedirs(self._cache_dir, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="idb_sanctions.", suffix=".part", dir=self._cache_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"package": pkg["result"], "records": all_rows,
                           "total": len(all_rows), "retrieved_at": _now_iso()},
                          fh, ensure_ascii=False)
            try:
                records, info = self._parse_file("idb_sanctions", tmp)
            except LayoutError as e:
                return _err(str(e), "layout_changed")
            # Use the package/resource metadata date as source_date; integrity metadata below.
            res_meta = {"etag": "", "last_modified": "", "size": os.path.getsize(tmp),
                        "sha256": _file_sha256(tmp), "content_type": "application/json"}
            meta = self._install("idb_sanctions", tmp, res_meta, records, info)
            return {"records": records, "info": info, "meta": meta}
        finally:
            if os.path.exists(tmp):
                _remove_quiet(tmp)

    def _fetch_and_parse(self, key: str, cond_meta: Optional[dict]) -> dict:
        if key == "idb_sanctions":
            return self._fetch_idb(cond_meta)
        return self._fetch_generic(key, cond_meta)

    # ── per-list ensure ───────────────────────────────────────
    def _ensure_list(self, key: str, refresh: bool = False) -> dict:
        meta = self._read_meta(key)
        valid, why = self._cache_check(key, meta)
        if valid and not refresh and not self._is_stale(meta):
            try:
                records, info = self._load_cached_records(key, meta)
                return {"records": records, "source_date": meta.get("source_date", "")}
            except CacheIntegrityError:
                valid, why = False, "checksum_mismatch"
            except LayoutError as e:
                return {"records": None, "error": str(e), "error_code": "layout_changed"}
            except Exception as e:  # noqa: BLE001
                return {"records": None, "error": f"cache read failed: {e}", "error_code": "internal_error"}

        if valid and meta is not None:
            # Verify checksum before a conditional request so a corrupt cache cannot
            # receive 304 and keep serving its old bytes.
            valid, why = self._cache_check(key, meta, verify_hash=True)
        cond_meta = meta if (valid and meta is not None) else None
        res = self._fetch_and_parse(key, cond_meta)
        if res.get("not_modified"):
            new_meta = res.get("meta") or meta or {}
            try:
                records, info = self._load_cached_records(key, new_meta)
                return {"records": records, "source_date": new_meta.get("source_date", "")}
            except LayoutError as e:
                return {"records": None, "error": str(e), "error_code": "layout_changed"}
            except Exception as e:  # noqa: BLE001
                return {"records": None, "error": f"cache read failed: {e}", "error_code": "internal_error"}
        if "error" in res:
            if valid and meta:
                try:
                    records, info = self._load_cached_records(key, meta)
                    note = (f"{key} refresh failed ({res.get('error_code')}: {res.get('error')}); "
                            f"using stale cache downloaded {meta.get('downloaded_at', 'unknown')}.")
                    return {"records": records, "source_date": meta.get("source_date", ""),
                            "note": note, "stale_cache_used": True}
                except Exception:
                    pass
            err = {"records": None, "error": res.get("error", "request failed"),
                   "error_code": res.get("error_code", "http_error")}
            if "http_status" in res:
                err["http_status"] = res["http_status"]
            return err
        meta_new = res.get("meta") or {}
        return {"records": res.get("records") or [], "source_date": meta_new.get("source_date", "")}

    # ── list resolution / validation ──────────────────────────
    @staticmethod
    def _resolve_lists(lists, allowed=LIST_KEYS) -> tuple:
        if lists is None:
            return list(allowed), None
        if isinstance(lists, str):
            items = [lists]
        else:
            try:
                items = list(lists)
            except TypeError:
                return None, _err("lists must be a list of list keys or a single key", "bad_input")
        keys = []
        for item in items:
            raw = str(item or "").strip().lower()
            if raw in GROUP_ALIASES:
                expanded = [k for k in GROUP_ALIASES[raw] if k in allowed]
                if not expanded:
                    return None, _err(f"list group {raw!r} has no lists in this operation", "bad_input")
                keys.extend(expanded)
                continue
            key = LIST_ALIASES.get(raw)
            if key is None or key not in allowed:
                return None, _err(
                    f"unknown list {item!r}; allowed: {', '.join(allowed)}", "bad_input")
            keys.append(key)
        ordered = [k for k in LIST_KEYS if k in set(keys)]
        if not ordered:
            return None, _err("lists must contain at least one list key", "bad_input")
        return ordered, None

    @staticmethod
    def _norm_id_query(id_code) -> tuple:
        raw = "" if id_code is None else str(id_code).strip()
        if not raw:
            return "", None
        digits = re.sub(r"\D", "", raw)
        if len(digits) not in (8, 9, 11):
            return "", _err(
                "id_code must be an 8-digit MyGov code, a 9-digit legal-entity code or an "
                "11-digit personal number (digits only; spaces/dashes allowed)", "bad_input")
        return digits, None

    @staticmethod
    def _validate_limit(limit) -> tuple:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
            return 0, _err(f"limit must be an integer 1..{MAX_LIMIT}, got {limit!r}", "bad_input")
        return limit, None

    # ── matching / cross-debarment ────────────────────────────
    @staticmethod
    def _id_matches(rec: dict, id_digits: str) -> bool:
        if not id_digits:
            return False
        if len(id_digits) == 8:
            return id_digits in (rec.get("_ids8") or ())
        if len(id_digits) == 9:
            return id_digits in (rec.get("_ids9") or ())
        if len(id_digits) == 11:
            return id_digits in (rec.get("_ids11") or ())
        return False

    @staticmethod
    def _match_record(rec: dict, q_tokens: list, id_digits: str, nat_norm: str,
                      dob_query: str) -> Optional[str]:
        primary_given = bool(q_tokens or id_digits)
        id_hit = bool(id_digits and SanctionsAPI._id_matches(rec, id_digits))
        name_hit = bool(q_tokens and _name_matches(rec, q_tokens))
        if primary_given and not (id_hit or name_hit):
            return None
        # Optional filters: strict when there is no primary identity match, soft otherwise.
        if nat_norm:
            vals = {_norm_country(x) for x in
                    list(rec.get("nationalities") or []) + list(rec.get("countries") or [])
                    if _clean(x)}
            if vals:
                if nat_norm not in vals:
                    return None
            elif not (id_hit or name_hit):
                return None
        if dob_query:
            dobs = list(rec.get("dob") or [])
            if dobs:
                if not any(_dob_matches(dob_query, d) for d in dobs):
                    return None
            elif not (id_hit or name_hit):
                return None
        return "id_confirmed" if id_hit else "name_only"

    @staticmethod
    def _build_cross_index(loaded: dict) -> dict:
        """key -> list of (list_key, record, country_set), across loaded debarment lists."""
        index = {}
        for key in DEBARMENT_LISTS:
            for rec in loaded.get(key) or []:
                cs = _deb_country_set(rec)
                for nk in rec.get("_cross_keys") or ():
                    index.setdefault(nk, []).append((key, rec, cs))
        return index

    @staticmethod
    def _cross_for_record(rec: dict, index: dict) -> list:
        lists = set()
        cs = _deb_country_set(rec)
        for nk in rec.get("_cross_keys") or ():
            for lk, other, ocs in index.get(nk) or ():
                if _countries_compatible(cs, ocs):
                    lists.add(lk)
        return sorted(lists, key=lambda k: LIST_ORDER.get(k, 99))

    @staticmethod
    def _cross_groups(index: dict, only_keys=None) -> list:
        groups = []
        for nk, entries in index.items():
            if only_keys is not None and nk not in only_keys:
                continue
            lists_by = {}
            for lk, rec, cs in entries:
                lists_by.setdefault(lk, []).append((rec, cs))
            if len(lists_by) < 2:
                continue
            # compatible lists: either side has no country data or shares a country token
            all_countries = set()
            for lst in lists_by.values():
                for _, cs in lst:
                    all_countries |= cs
            valid_lists = []
            for lk, lst in lists_by.items():
                ok = False
                for _, cs in lst:
                    if not cs:
                        ok = True
                        break
                    for lk2, lst2 in lists_by.items():
                        if lk2 == lk:
                            continue
                        for _, cs2 in lst2:
                            if _countries_compatible(cs, cs2):
                                ok = True
                                break
                        if ok:
                            break
                    if ok:
                        break
                if ok:
                    valid_lists.append(lk)
            if len(valid_lists) < 2:
                continue
            list_keys = sorted(valid_lists, key=lambda k: LIST_ORDER.get(k, 99))
            names, record_ids = [], {}
            for lk in list_keys:
                for rec, _ in lists_by[lk]:
                    names.append(rec.get("name", ""))
                    names.extend(rec.get("aliases") or [])
                    record_ids.setdefault(lk, [])
                    if rec.get("record_id") and rec["record_id"] not in record_ids[lk]:
                        record_ids[lk].append(rec["record_id"])
            names = _uniq(names)
            display = names[0] if names else nk
            country_vals = sorted(_uniq([x for lk in list_keys for rec, _ in lists_by[lk]
                                         for x in list(rec.get("nationalities") or [])
                                         + list(rec.get("countries") or []) if _clean(x)]))
            any_active = any(bool(rec.get("active")) for lk in list_keys
                             for rec, _ in lists_by[lk])
            groups.append({
                "name_key": nk,
                "name": display,
                "names": names,
                "lists": list_keys,
                "list_names": [LIST_DEFS[lk]["list_name"] for lk in list_keys],
                "countries": country_vals,
                "record_ids": record_ids,
                "active": any_active,
            })
        groups.sort(key=lambda g: (-len(g["lists"]), _fold(g.get("name", "")), g["name_key"]))
        return groups

    # ── result shaping ────────────────────────────────────────
    @staticmethod
    def _public_hit(rec: dict, match: str, cross_lists: list) -> dict:
        hit = {k: v for k, v in rec.items() if not k.startswith("_")}
        hit["match"] = match
        cl = list(cross_lists) if len(cross_lists) >= 2 else []
        hit["cross_debarred"] = bool(cl)
        hit["cross_lists"] = cl
        return hit

    @staticmethod
    def _sort_hits(hits: list) -> list:
        def key(h):
            cat = 0 if h.get("category") == "sanctions" else 1
            m = 0 if h.get("match") == "id_confirmed" else 1
            lr = LIST_ORDER.get(h.get("list"), 99)
            if cat == 0:
                return (0, m, lr, _fold(h.get("name", "")), h.get("record_id", ""))
            active_rank = 0 if h.get("active") else 1
            cross_rank = 0 if h.get("cross_debarred") else 1
            try:
                date_num = int(str(h.get("from") or "").replace("-", ""))
            except ValueError:
                date_num = 0
            return (1, m, active_rank, cross_rank, -date_num, lr,
                    _fold(h.get("name", "")), h.get("record_id", ""))
        return sorted(hits, key=key)

    def _load_for_query(self, keys: list, refresh: bool) -> dict:
        loaded, checked, failed, source_dates, notes = {}, [], [], {}, []
        for key in keys:
            res = self._ensure_list(key, refresh=refresh)
            if res.get("records") is None:
                entry = {"list": key, "list_name": LIST_DEFS[key]["list_name"],
                         "error": res.get("error", "list failed"),
                         "error_code": res.get("error_code", "http_error")}
                if "http_status" in res:
                    entry["http_status"] = res["http_status"]
                failed.append(entry)
                continue
            loaded[key] = res["records"]
            checked.append(key)
            source_dates[key] = res.get("source_date", "")
            if res.get("note"):
                notes.append(res["note"])
        return {"loaded": loaded, "checked": checked, "failed": failed,
                "source_dates": source_dates, "notes": notes}

    # ── public methods ────────────────────────────────────────
    def screen(self, name: str = "", id_code: str = "", first_name: str = "",
               last_name: str = "", nationality: str = "", birth_date: str = "",
               lists=None, limit: int = DEFAULT_LIMIT, refresh: bool = False) -> dict:
        """Screen across sanctions and MDB debarment lists (cached; refreshes on TTL/refresh)."""
        try:
            return self._screen(name, id_code, first_name, last_name, nationality,
                                birth_date, lists, limit, refresh)
        except Exception as e:  # noqa: BLE001 - a tool method never raises
            return _err(f"internal error: {type(e).__name__}: {e}", "internal_error")

    def _screen(self, name, id_code, first_name, last_name, nationality, birth_date,
                lists, limit, refresh) -> dict:
        keys, err = self._resolve_lists(lists, LIST_KEYS)
        if err:
            return err
        limit, err = self._validate_limit(limit)
        if err:
            return err
        id_digits, err = self._norm_id_query(id_code)
        if err:
            return err
        q_tokens = _query_tokens_for(name, first_name, last_name)
        if (name and str(name).strip() or first_name and str(first_name).strip()
                or last_name and str(last_name).strip()) and not q_tokens:
            return _err("name/first_name/last_name contains no searchable letters", "bad_input")
        nat_norm = _norm_country(nationality) if _clean(nationality) else ""
        if nationality and str(nationality).strip() and not nat_norm:
            return _err("nationality must contain letters", "bad_input")
        dob_query, err = _normalize_birth_query(birth_date)
        if err:
            return _err(err, "bad_input")
        if not (q_tokens or id_digits or nat_norm or dob_query):
            return _err("provide name, first_name/last_name, id_code, nationality or birth_date",
                        "bad_input")

        ctx = self._load_for_query(keys, refresh)
        loaded, checked, failed = ctx["loaded"], ctx["checked"], ctx["failed"]
        source_dates, notes = ctx["source_dates"], ctx["notes"]
        cross_index = self._build_cross_index(loaded)
        raw_hits = []
        for key in checked:
            for rec in loaded.get(key) or []:
                m = self._match_record(rec, q_tokens, id_digits, nat_norm, dob_query)
                if m is None:
                    continue
                cross = self._cross_for_record(rec, cross_index) \
                    if rec.get("category") == "debarment" else []
                raw_hits.append(self._public_hit(rec, m, cross))
        raw_hits = self._sort_hits(raw_hits)
        total = len(raw_hits)
        items = raw_hits[:limit]
        if any(h.get("cross_debarred") for h in items):
            notes.append("Cross-debarment: the same normalised name appears in >=2 MDB debarment "
                         "lists (see cross_lists); cross-debarment is an administrative listing, "
                         "not new evidence of wrongdoing.")
        result = {
            "items": items,
            "lists_checked": checked,
            "lists_failed": failed,
            "source_dates": source_dates,
            "total": total,
            "limit": limit,
            "truncated": total > len(items),
            "warning": WARNING,
            "notes": notes,
        }
        return _scrub_obj(result)

    def debarment(self, name: str = "", id_code: str = "", limit: int = DEFAULT_LIMIT,
                  refresh: bool = False) -> dict:
        """Screen the MDB debarment lists only (with cross-debarment flags and group summary)."""
        try:
            return self._debarment(name, id_code, limit, refresh)
        except Exception as e:  # noqa: BLE001
            return _err(f"internal error: {type(e).__name__}: {e}", "internal_error")

    def _debarment(self, name, id_code, limit, refresh) -> dict:
        limit, err = self._validate_limit(limit)
        if err:
            return err
        id_digits, err = self._norm_id_query(id_code)
        if err:
            return err
        q_tokens = _query_tokens_for(name)
        if name and str(name).strip() and not q_tokens:
            return _err("name contains no searchable letters", "bad_input")
        primary_given = bool(q_tokens or id_digits)
        ctx = self._load_for_query(list(DEBARMENT_LISTS), refresh)
        loaded, checked, failed = ctx["loaded"], ctx["checked"], ctx["failed"]
        source_dates, notes = ctx["source_dates"], ctx["notes"]
        cross_index = self._build_cross_index(loaded)
        raw_hits = []
        matched_cross_keys = set()
        for key in checked:
            for rec in loaded.get(key) or []:
                m = self._match_record(rec, q_tokens, id_digits, "", "")
                if m is None:
                    continue
                cross = self._cross_for_record(rec, cross_index)
                matched_cross_keys.update(rec.get("_cross_keys") or ())
                raw_hits.append(self._public_hit(rec, m, cross))
        raw_hits = self._sort_hits(raw_hits)
        total = len(raw_hits)
        items = raw_hits[:limit]
        # Group summary: matching groups when a query was given, otherwise all groups (capped by limit).
        groups = self._cross_groups(cross_index,
                                    only_keys=(matched_cross_keys if primary_given else None))
        cross_total = len(groups)
        cross_items = groups[:limit]
        result = {
            "items": items,
            "lists_checked": checked,
            "lists_failed": failed,
            "source_dates": source_dates,
            "total": total,
            "limit": limit,
            "truncated": total > len(items),
            "warning": WARNING,
            "notes": notes,
            "cross_debarred": cross_items,
            "cross_debarred_total": cross_total,
            "cross_debarred_truncated": cross_total > len(cross_items),
        }
        if any(h.get("cross_debarred") for h in items):
            result["notes"] = notes + [
                "Cross-debarment: the same normalised name appears in >=2 MDB debarment lists "
                "(see cross_lists); cross-debarment is an administrative listing, not new "
                "evidence of wrongdoing."
            ]
        return _scrub_obj(result)

    def list_status(self) -> dict:
        """Per-list cache metadata only — no network, no cache writes, no parsing."""
        try:
            return self._list_status()
        except Exception as e:  # noqa: BLE001
            return _err(f"internal error: {type(e).__name__}: {e}", "internal_error")

    def _list_status(self) -> dict:
        now = _utc_now()
        lists = []
        stale_keys, missing_keys = [], []
        cached = 0
        for key in LIST_KEYS:
            d = LIST_DEFS[key]
            raw, _ = self._paths(key)
            meta = self._read_meta(key)
            if not meta:
                integrity = "missing_meta"
            elif not os.path.exists(raw):
                integrity = "missing_file"
            else:
                try:
                    integrity = "ok" if os.stat(raw).st_size == meta.get("size") else "size_mismatch"
                except OSError:
                    integrity = "missing_file"
            ok = bool(meta and integrity == "ok")
            if ok:
                cached += 1
            else:
                missing_keys.append(key)
            ts = _parse_ts((meta or {}).get("checked_at") or (meta or {}).get("downloaded_at"))
            age = int((now - ts).total_seconds()) if ts else None
            stale = True if not ok else (age is None or age >= TTL_SECONDS)
            if ok and stale:
                stale_keys.append(key)
            entry = {
                "list": key,
                "list_name": d["list_name"],
                "category": d["category"],
                "url": d["url"],
                "cached": ok,
                "integrity": integrity,
                "downloaded_at": (meta or {}).get("downloaded_at", ""),
                "updated_at": (meta or {}).get("checked_at", ""),
                "source_date": (meta or {}).get("source_date", ""),
                "records": (meta or {}).get("records"),
                "rows": (meta or {}).get("rows"),
                "size": (meta or {}).get("size"),
                "etag": (meta or {}).get("etag", ""),
                "last_modified": (meta or {}).get("last_modified", ""),
                "stale": bool(stale),
                "age_seconds": age,
                "ttl_seconds": TTL_SECONDS,
                "license": d.get("license", ""),
                "note": d.get("note", ""),
            }
            lists.append(entry)
        return _scrub_obj({
            "lists": lists,
            "cache_dir": self._cache_dir,
            "total": len(LIST_KEYS),
            "cached": cached,
            "stale": stale_keys,
            "missing": missing_keys,
            "ttl_seconds": TTL_SECONDS,
        })

    def refresh(self, lists=None) -> dict:
        """Force a conditional download + parse of the selected lists; returns per-list statuses."""
        try:
            return self._refresh(lists)
        except Exception as e:  # noqa: BLE001
            return _err(f"internal error: {type(e).__name__}: {e}", "internal_error")

    def _refresh(self, lists) -> dict:
        keys, err = self._resolve_lists(lists, LIST_KEYS)
        if err:
            return err
        statuses = []
        failed = []
        source_dates = {}
        for key in keys:
            meta = self._read_meta(key)
            valid, _why = self._cache_check(key, meta, verify_hash=True)
            cond_meta = meta if valid else None
            res = self._fetch_and_parse(key, cond_meta)
            if res.get("not_modified"):
                new_meta = res.get("meta") or meta or {}
                try:
                    records, info = self._load_cached_records(key, new_meta)
                    sd = new_meta.get("source_date", "")
                    statuses.append({
                        "list": key, "list_name": LIST_DEFS[key]["list_name"],
                        "status": "not_modified", "source_date": sd,
                        "records": len(records), "rows": new_meta.get("rows"),
                        "size": new_meta.get("size"),
                        "downloaded_at": new_meta.get("downloaded_at", ""),
                        "updated_at": new_meta.get("checked_at", ""),
                        "error": "", "error_code": "",
                    })
                    source_dates[key] = sd
                    continue
                except Exception as e:  # noqa: BLE001
                    entry = {"list": key, "list_name": LIST_DEFS[key]["list_name"],
                             "status": "failed", "error": f"304 but cache unreadable: {e}",
                             "error_code": "layout_changed", "source_date": "",
                             "records": None, "rows": None, "size": None,
                             "downloaded_at": "", "updated_at": ""}
                    statuses.append(entry)
                    failed.append({"list": key, "list_name": LIST_DEFS[key]["list_name"],
                                   "error": entry["error"], "error_code": entry["error_code"]})
                    continue
            if "error" in res:
                entry = {"list": key, "list_name": LIST_DEFS[key]["list_name"],
                         "status": "failed", "error": res.get("error", "failed"),
                         "error_code": res.get("error_code", "http_error"),
                         "source_date": "", "records": None, "rows": None, "size": None,
                         "downloaded_at": "", "updated_at": ""}
                statuses.append(entry)
                fentry = {"list": key, "list_name": LIST_DEFS[key]["list_name"],
                          "error": entry["error"], "error_code": entry["error_code"]}
                if "http_status" in res:
                    fentry["http_status"] = res["http_status"]
                failed.append(fentry)
                continue
            meta_new = res.get("meta") or {}
            info = res.get("info") or {}
            sd = meta_new.get("source_date", "")
            statuses.append({
                "list": key, "list_name": LIST_DEFS[key]["list_name"],
                "status": "refreshed", "source_date": sd,
                "records": meta_new.get("records"), "rows": meta_new.get("rows"),
                "size": meta_new.get("size"),
                "downloaded_at": meta_new.get("downloaded_at", ""),
                "updated_at": meta_new.get("checked_at", ""),
                "error": "", "error_code": "",
            })
            source_dates[key] = sd
        out = {"ok": not failed, "lists": statuses, "failed": failed, "source_dates": source_dates}
        if failed and len(failed) == len(statuses):
            out["error"] = "all selected lists failed"
            out["error_code"] = failed[0].get("error_code", "http_error")
        return _scrub_obj(out)


# ── live smoke test (hits the real internet; run explicitly) ─────
def _live_test(include_large: bool = False) -> bool:
    ok = True
    api = SanctionsAPI()
    keys = list(LIST_KEYS) if include_large else ["un_consolidated", "wb_debarment",
                                                   "ebrd_ineligible", "idb_sanctions"]
    print("=== SanctionsAPI live ===")
    print(f"  lists to refresh: {', '.join(keys)}")
    r = api.refresh(keys)
    for st in r.get("lists", []):
        mark = "✓" if st.get("status") in ("refreshed", "not_modified") else "✗"
        print(f"  {mark} {st['list']}: {st.get('status')} records={st.get('records')} "
              f"rows={st.get('rows')} source_date={st.get('source_date')} "
              f"{st.get('error', '')[:100]}")
    ok &= bool(r.get("ok"))
    status = api.list_status()
    print(f"  cache: {status.get('cached')}/{status.get('total')} lists, "
          f"stale={status.get('stale')}, missing={status.get('missing')}")
    checks = [
        ("screen Tarkhan Batirashvili", api.screen(name="Tarkhan Batirashvili", limit=10)),
        ("screen MRB Bank", api.screen(name="MRB Bank", limit=10)),
        ("screen VTB Bank Georgia", api.screen(name="VTB Bank Georgia", limit=10)),
        ("debarment Zimo Ltd.", api.debarment(name="Zimo Ltd.", limit=10)),
    ]
    for label, res in checks:
        if "error" in res:
            print(f"  ✗ {label}: {res['error']}")
            ok = False
            continue
        first = res["items"][0]["name"] if res.get("items") else "-"
        print(f"  ✓ {label}: total={res.get('total')} checked={res.get('lists_checked')} "
              f"failed={[f['list'] for f in res.get('lists_failed', [])]} e.g. {first}")
        if res.get("lists_failed"):
            print(f"    failed details: {res['lists_failed']}")
    # Six Georgian cross-debarment cluster names (WB/EBRD/IDB).
    for nm in ("Avtobani Ltd.", "T&G Ltd.", "Dagi LLC", "CNN Caucasia LLC",
               "Zimo Ltd.", "Shalva Bubuteishvili"):
        res = api.debarment(name=nm, limit=10)
        if "error" in res:
            print(f"  ✗ debarment {nm}: {res['error']}")
            ok = False
            continue
        flagged = [h for h in res.get("items", []) if h.get("cross_debarred")]
        lists = sorted({h["list"] for h in res.get("items", [])})
        if not flagged:
            print(f"  ✗ debarment {nm}: no cross_debarred hit (lists={lists})")
            ok = False
        else:
            print(f"  ✓ debarment {nm}: cross_debarred across {lists} "
                  f"({len(flagged)} flagged hits)")
    if include_large or "uk_sanctions" in status.get("missing", []) is False:
        res = api.screen(id_code="10783789", lists=["uk_sanctions"], limit=10)
        if "error" not in res and res.get("items"):
            print(f"  ✓ UK 9-digit id code 10783789: {res['items'][0]['name']} "
                  f"match={res['items'][0]['match']}")
        elif "error" in res:
            print(f"  ✗ UK id code check: {res['error']}")
            ok = False
        else:
            print("  ! UK 9-digit code check: no hit (cache may be stale/absent)")
    if include_large:
        res = api.screen(name="Example", lists=["ofac_sdn", "eu_sanctions"], limit=3)
        print(f"  {'✓' if 'error' not in res else '✗'} large-list screen: "
              f"checked={res.get('lists_checked')} failed={res.get('lists_failed')}")
        ok &= "error" not in res and bool(res.get("lists_checked"))
    print("\nALL OK" if ok else "\nSOME CHECKS FAILED")
    return ok


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    sys.exit(0 if _live_test(include_large=("--all" in sys.argv)) else 1)
