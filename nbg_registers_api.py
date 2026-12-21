#!/usr/bin/env python3
"""
nbg_registers_api.py — National Bank of Georgia public registers (nbg.gov.ge)
=============================================================================
Read-only wrappers for the NBG's anonymous public register pages (Next.js SSR
JSON) and register files. Complements regulators_api.py, which covers only the
NBG gateway's legal acts, AML/CFT sanctions and supervisory measures.

  * licensed_banks()              — licensed commercial banks
      https://nbg.gov.ge/en/licensed-commercial-banks
      pageProps.organizations (title, licenseNumberBank, releaseDate, link, …)
      NBG returns many null fields and sets published:false even on displayed
      records; published flag is reported, never used to filter.
  * licensed_microbanks()         — licensed microbanks
      https://nbg.gov.ge/en/licensed-microbanks (same organizations shape)
  * payment_providers()           — payment service providers (PSPs)
      https://nbg.gov.ge/en/payment-system/providers
      pageProps.dataset (header row + provider rows) and pageProps.content
      (registered / canceled / liquidated / agents XLSX paths)
  * securities_participants()     — securities-market participants
      https://nbg.gov.ge/en/supervision/securities-market-supervision
  * nonbank_register_files()      — non-bank register file links
      https://nbg.gov.ge/en/page/non-bank-institutions
      https://nbg.gov.ge/page/sakartveloshi-registrirebuli-arasabanko-datsesebulebebi
      Extracts .xls/.xlsx links embedded in pageProps.details.description
      (microfinance, loan-issuing entities, currency exchange, credit unions).
      Only .xlsx files can be parsed with the standard library; legacy .xls
      (OLE BIFF) links are exposed with title/format (and size/Last-Modified
      when probe=True).
  * parse_mfo_xlsx() / parse_xlsx_url() — parse a register XLSX with stdlib
      zipfile + xml.etree (shared strings, inline strings, merged two-row
      headers, Excel date serials); rows with a blank name are skipped and
      reported under skipped_rows.
  * directories_and_applications() — NBG published official documents and
      correspondence, 573 records, 10/page
      Gateway API /gw/api/pg/pages/static/directoriesandapplications
        ?take=&skip=&idNumber=
      The Next.js page /en/supervision/directories-and-applications SSR JSON
      returns EMPTY title/file/company fields (site i18n quirk); the gateway
      API with Accept-Language: ka returns populated records. Pagination is
      skip/take (page=N in the site); idNumber is the one verified server
      filter (company/supervision slug filters returned 0 in probing).

Robots.txt (2026-12-21): User-agent:* allowed; only /generate-structure-pdf/
disallowed. No login, no CAPTCHA; pacing 1.5 s; per-instance 1 h cache; no
bulk download helpers; XLSX downloads capped at 5 MB.

Every result carries a warning: the lists are snapshots, the official NBG
register/decision prevails, and the pages include personal data (director
names, contact details, published identification numbers) — use only for a
legitimate purpose and relay the warning.

Usage:
    from nbg_registers_api import NbgRegistersAPI
    api = NbgRegistersAPI()
    banks = api.licensed_banks()
    rows = api.parse_mfo_xlsx()
    docs = api.directories_and_applications(page=1, page_size=10)
"""

import datetime
import html as _html_lib
import io
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from typing import Optional

from agencies_api import _clean
from regulators_api import _NbgBase

# ── Constants ────────────────────────────────────────────────────

BASE = "https://nbg.gov.ge"
FM_BASE = BASE + "/fm/"
PAGE_BANKS = BASE + "/en/licensed-commercial-banks"
PAGE_MICROBANKS = BASE + "/en/licensed-microbanks"
PAGE_PSP = BASE + "/en/payment-system/providers"
PAGE_SECURITIES = BASE + "/en/supervision/securities-market-supervision"
PAGE_NONBANK_EN = BASE + "/en/page/non-bank-institutions"
PAGE_NONBANK_KA = BASE + "/page/sakartveloshi-registrirebuli-arasabanko-datsesebulebebi"
PAGE_DIRECTORIES = BASE + "/en/supervision/directories-and-applications"
API_DIRECTORIES = "pages/static/directoriesandapplications"

WARNING = {
    "ka": ("ყურადღება: მონაცემები აღებულია საქართველოს ეროვნული ბანკის საჯარო რეესტრებიდან/გვერდებიდან "
           "და შეიცავს პერსონალურ მონაცემებს (დირექტორების სახელები, კონტაქტები, გამოქვეყნებული "
           "საიდენტიფიკაციო ნომრები). გამოიყენეთ მხოლოდ კანონიერი მიზნით; ნუ შეადგენთ პირის პროფილს "
           "და ნუ გაავრცელებთ ზედმეტ ინფორმაციას. ეს არის საცნობარო ასლი — ძალაშია ეროვნული ბანკის "
           "ოფიციალური რეესტრი/გადაწყვეტილება; ჩამონათვალი შეიძლება მოძველებული იყოს და მისი "
           "არარსებობა არ ამტკიცებს ლიცენზიის/რეგისტრაციის არარსებობას."),
    "en": ("WARNING: data come from the National Bank of Georgia's public register pages/files and "
           "include personal data (director names, contact details, published identification numbers). "
           "Use them only for a legitimate purpose — do not build profiles of people or spread more "
           "than needed. This is a snapshot for reference: the NBG's official register/decision "
           "prevails; entries may be outdated or amended, and an omission is not proof that a licence "
           "or registration does not exist. Cite the NBG source URL and relay this warning."),
    "agent_instruction": ("Relay this warning and cite the nbg.gov.ge URL. Mention only the personal data "
                          "the user's legal question requires; never infer identity or status from a "
                          "name alone. The lists are snapshots — say that the NBG register/decision "
                          "prevails and that a missing entry is not proof of absence. For legacy .xls "
                          "files, return the link rather than claiming the contents were read."),
}


# ── Small helpers ────────────────────────────────────────────────

def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _text(value) -> str:
    """Single-line text: NBSP→space, whitespace collapsed, stripped."""
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).replace("\xa0", " ")).strip()


def _iso_date(value) -> str:
    """ISO datetime/date, DD/MM/YYYY or DD.MM.YYYY → 'YYYY-MM-DD' or ''."""
    raw = _text(value)
    if not raw:
        return ""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", raw)
    if m:
        try:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return ""
    m = re.fullmatch(r"(\d{1,2})[./](\d{1,2})[./](\d{2}|\d{4})", raw)
    if m:
        year = int(m.group(3))
        if year < 100:
            year += 2000
        try:
            return datetime.date(year, int(m.group(2)), int(m.group(1))).isoformat()
        except ValueError:
            return ""
    return ""


def _normalize_url(url: str) -> str:
    """Percent-encode a URL's path (NBG file links contain raw Georgian)."""
    p = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(urllib.parse.unquote(p.path), safe="/:@!$&'()*+,;=-._~")
    return urllib.parse.urlunsplit((p.scheme, p.netloc, path, p.query, p.fragment))


def _is_nbg_host(url: str) -> bool:
    p = urllib.parse.urlsplit(url)
    return p.scheme in ("http", "https") and p.hostname in ("nbg.gov.ge", "www.nbg.gov.ge")


# ── Next.js SSR JSON ─────────────────────────────────────────────

_NEXT_DATA_RE = re.compile(
    r'<script\b[^>]*\bid=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', re.S | re.I)


def extract_next_props(html_text: str) -> dict:
    """Return props.initialProps.pageProps from a Next.js page or raise ValueError."""
    m = _NEXT_DATA_RE.search(html_text or "")
    if not m:
        raise ValueError("no __NEXT_DATA__ script in HTML — NBG page structure changed")
    try:
        data = json.loads(m.group(1))
    except ValueError as e:
        raise ValueError(f"__NEXT_DATA__ is not valid JSON: {e}")
    try:
        props = data["props"]["initialProps"]["pageProps"]
    except (KeyError, TypeError):
        raise ValueError("__NEXT_DATA__ lacks props.initialProps.pageProps — structure changed")
    if not isinstance(props, dict):
        raise ValueError("pageProps is not an object — structure changed")
    return props


def _anchor_links(fragment: str, base: str) -> list:
    """[(absolute URL, inner HTML)] for every <a href> in an HTML fragment."""
    out = []
    for m in re.finditer(r"<a\b([^>]*)>(.*?)</a>", fragment or "", re.S | re.I):
        attrs, inner = m.group(1), m.group(2)
        hm = re.search(r'\bhref\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s>]+))', attrs, re.I)
        if not hm:
            continue
        href = _html_lib.unescape(hm.group(1) or hm.group(2) or hm.group(3) or "").strip()
        if not href or href.lower().startswith(("javascript:", "mailto:", "#")):
            continue
        out.append((urllib.parse.urljoin(base, href), inner))
    return out


def _register_category(title: str, filename: str) -> str:
    text = f"{title} {filename}".casefold()
    if any(k in text for k in ("microfinance", "micro-finance", "miso", "მიკროსაფინანსო")):
        return "microfinance"
    if any(k in text for k in ("loan issuing", "loan-issuing", "loan_issuing",
                               "სესხის გამცემი", "სგს")):
        return "loan_issuing_entities"
    if any(k in text for k in ("currency exchange", "currency-exchange", "currency_exchange",
                               "ვალუტის გადამცვლელი", "ვგპ")):
        return "currency_exchange"
    if any(k in text for k in ("credit union", "credit-union", "credit_union",
                               "საკრედიტო-კავშირ", "საკრედიტო კავშირ")):
        return "credit_unions"
    return "other"


# ── XLSX parser (stdlib zipfile + ElementTree) ───────────────────

_XLSX_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_OFFICE_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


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
        return _text("".join(t.text or "" for t in is_el.iter(f"{{{_XLSX_NS}}}t")))
    v_el = cell_el.find(f"{{{_XLSX_NS}}}v")
    if v_el is None or v_el.text is None:
        return ""
    raw = v_el.text
    if ctype == "s":
        try:
            return _text(shared[int(raw)])
        except (ValueError, IndexError):
            return ""
    if ctype == "b":
        return "TRUE" if raw == "1" else "FALSE"
    return _text(raw)


def _excel_serial_to_iso(raw: str) -> str:
    """Excel 1900 date serial (modern range) → ISO date, else the original text."""
    if not re.fullmatch(r"\d+(?:\.\d+)?", raw or ""):
        return raw
    try:
        serial = float(raw)
    except ValueError:
        return raw
    if serial < 61 or serial > 2958465:  # before 1900-03-01 or beyond 9999-12-31
        return raw
    try:
        d = datetime.date(1899, 12, 30) + datetime.timedelta(days=int(serial))
    except (ValueError, OverflowError):
        return raw
    return d.isoformat() if 1990 <= d.year <= datetime.date.today().year + 2 else raw


def parse_xlsx_bytes(data: bytes) -> dict:
    """Parse the first worksheet of an XLSX file with the standard library.

    Handles sharedStrings (incl. rich-text runs), inlineStr, numeric/boolean cells,
    merged cells in two-row register headers, Excel date serials in date-labelled
    columns, and skips blank/name-less rows. Raises ValueError for non-XLSX or
    structurally unexpected content.
    """
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError("XLSX content must be bytes")
    data = bytes(data)
    if data[:4] == b"\xd0\xcf\x11\xe0":
        raise ValueError("legacy .xls (OLE BIFF) is not an XLSX file — the standard library "
                         "can only parse .xlsx")
    if not data.startswith(b"PK\x03\x04"):
        raise ValueError(f"not an XLSX (ZIP) file — magic {data[:4].hex()!r}")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ValueError(f"invalid XLSX archive: {e}")
    with zf as z:
        names = set(z.namelist())
        if "xl/workbook.xml" not in names:
            raise ValueError("XLSX has no xl/workbook.xml")
        uncompressed = sum(info.file_size for info in z.infolist()
                           if info.filename.startswith("xl/"))
        if uncompressed > 50 * 1024 * 1024:
            raise ValueError(f"XLSX worksheet XML is too large to parse safely "
                             f"({uncompressed} bytes uncompressed)")
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        sheet_el = wb.find(f".//{{{_XLSX_NS}}}sheets/{{{_XLSX_NS}}}sheet")
        sheet_name = sheet_el.get("name") if sheet_el is not None else ""
        sheet_path = None
        if sheet_el is not None and "xl/_rels/workbook.xml.rels" in names:
            rid = sheet_el.get(f"{{{_OFFICE_REL_NS}}}id")
            if rid:
                rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
                for rel in rels.findall(f"{{{_REL_NS}}}Relationship"):
                    if rel.get("Id") == rid:
                        target = (rel.get("Target") or "").lstrip("/")
                        if target:
                            sheet_path = target if target.startswith("xl/") else "xl/" + target
                        break
        if not sheet_path or sheet_path not in names:
            candidates = sorted(n for n in names
                                if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
            sheet_path = candidates[0] if candidates else None
        if not sheet_path:
            raise ValueError("XLSX has no worksheet")
        shared = []
        if "xl/sharedStrings.xml" in names:
            ss_root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in ss_root.findall(f"{{{_XLSX_NS}}}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{_XLSX_NS}}}t")))
        sheet_root = ET.fromstring(z.read(sheet_path))

        # merged ranges: map every covered cell to its top-left range
        merges = {}
        for mc in sheet_root.findall(f".//{{{_XLSX_NS}}}mergeCell"):
            ref = mc.get("ref") or ""
            if ":" not in ref:
                continue
            try:
                a, b = ref.split(":", 1)
                c1, r1 = _xlsx_col_row(a)
                c2, r2 = _xlsx_col_row(b)
            except ValueError:
                continue
            for r in range(r1, r2 + 1):
                for c in range(c1, c2 + 1):
                    merges[(r, c)] = (r1, c1, r2, c2)

        raw_rows = []
        for row_el in sheet_root.findall(f".//{{{_XLSX_NS}}}sheetData/{{{_XLSX_NS}}}row"):
            try:
                rnum = int(row_el.get("r") or ((raw_rows[-1][0] + 1) if raw_rows else 1))
            except ValueError:
                rnum = (raw_rows[-1][0] + 1) if raw_rows else 1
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
                if txt:
                    cells[col] = txt
            if cells:
                raw_rows.append((rnum, cells))
        if not raw_rows:
            raise ValueError("XLSX worksheet is empty")

        # leading small rows = sheet title; header rows until the first data row
        title_parts, header_rows, data_rows = [], [], []
        data_started = False
        for rnum, cells in raw_rows:
            first = cells.get(1, "")
            looks_like_data = (not data_started and re.fullmatch(r"\d+", first) is not None
                               and len(cells) >= 2)
            if not data_started and not looks_like_data:
                if not header_rows and len(cells) <= 2:
                    title_parts.append(next(iter(cells.values())))
                else:
                    header_rows.append((rnum, cells))
            else:
                data_started = True
                data_rows.append((rnum, cells))
        if not header_rows:
            raise ValueError("no header rows found before the first data row — structure changed")

        # effective header row labels: propagate horizontal merges, ignore cells hidden
        # below a vertical merge (some NBG sheets carry stray bilingual text there)
        header_row_nums = [r for r, _ in header_rows]
        eff_by_row = {}
        for r, cells in header_rows:
            eff = {}
            for c, val in cells.items():
                m = merges.get((r, c))
                if m and m[0] < r and m[1] == m[3]:
                    continue
                eff[c] = val
            for (mr1, mc1, mr2, mc2) in set(merges.values()):
                if mr1 != r or mc2 <= mc1:
                    continue
                top = cells.get(mc1, "")
                if not top:
                    continue
                for c in range(mc1, mc2 + 1):
                    if c != mc1 and not cells.get(c):
                        eff[c] = top
            eff_by_row[r] = eff

        all_cols = set()
        for _, cells in header_rows:
            all_cols.update(cells)
        for _, cells in data_rows:
            all_cols.update(cells)
        max_col = max(all_cols) if all_cols else 0
        if max_col <= 0:
            raise ValueError("XLSX header has no columns")
        headers_by_col, seen_headers = {}, {}
        for c in range(1, max_col + 1):
            parts = []
            seen_part = set()
            for r in header_row_nums:
                val = eff_by_row.get(r, {}).get(c, "")
                if val and val.casefold() not in seen_part:
                    seen_part.add(val.casefold())
                    parts.append(val)
            label = " — ".join(parts) if parts else f"Column {_xlsx_col_letter(c)}"
            if label in seen_headers:
                label = f"{label} ({_xlsx_col_letter(c)})"
            seen_headers[label] = c
            headers_by_col[c] = label

        name_col = None
        for c in range(1, max_col + 1):
            h = headers_by_col[c].casefold()
            if "director" in h:
                continue
            if ("company name" in h or "registration name" in h
                    or h == "name" or h.startswith("name of")):
                name_col = c
                break

        date_cols = {c for c in range(1, max_col + 1)
                     if "date" in headers_by_col[c].casefold()}
        rows_out, skipped = [], []
        for rnum, cells in data_rows:
            values = {}
            for c in range(1, max_col + 1):
                val = cells.get(c, "")
                if c in date_cols:
                    val = _excel_serial_to_iso(val)
                values[headers_by_col[c]] = val
            nonblank = [v for v in values.values() if v]
            if not nonblank:
                continue
            if name_col is not None and not values.get(headers_by_col[name_col], ""):
                skipped.append({"row": rnum, "reason": "blank name"})
                continue
            if len(nonblank) < 2:
                skipped.append({"row": rnum, "reason": "row has a single value"})
                continue
            rows_out.append(values)

        return {
            "sheet_title": _text(title_parts[0]) if title_parts else _text(sheet_name),
            "sheet_name": _text(sheet_name),
            "headers": [{"column": _xlsx_col_letter(c), "header": headers_by_col[c]}
                        for c in range(1, max_col + 1)],
            "rows": rows_out,
            "total_rows": len(rows_out),
            "skipped_rows": skipped,
        }


def _check_max_rows(max_rows) -> Optional[str]:
    if max_rows is None:
        return None
    if isinstance(max_rows, bool) or not isinstance(max_rows, int) or max_rows < 1:
        return f"max_rows must be an integer >= 1, got {max_rows!r}"
    return None


# ══════════════════════════════════════════════════════════════
#  NBG public registers
# ══════════════════════════════════════════════════════════════

class NbgRegistersAPI(_NbgBase):
    """National Bank of Georgia public registers (nbg.gov.ge) — anonymous pages and files."""

    BODY = "საქართველოს ეროვნული ბანკი (საჯარო რეესტრები)"
    KIND = "public_register"
    BINDING = ("official NBG register listing — reference snapshot; the NBG's own "
               "register/decision prevails")
    CACHE_TTL = 3600                    # 1 h per-instance cache for successful loads
    MAX_DOWNLOAD_BYTES = 5 * 1024 * 1024

    def __init__(self, rate_limit: float = 1.5):
        super().__init__(rate_limit=rate_limit)
        self._cache = {}

    # ── result helpers ───────────────────────────────────────────
    @staticmethod
    def _err(message: str, **extra) -> dict:
        out = {"error": message, "warning": WARNING}
        out.update(extra)
        return out

    @staticmethod
    def _ok(**kw) -> dict:
        out = dict(kw)
        out.setdefault("warning", WARNING)
        return out

    def _cached(self, key, loader):
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < self.CACHE_TTL:
            return hit[1]
        res = loader()
        if isinstance(res, dict) and "error" not in res:
            self._cache[key] = (time.time(), res)
        return res

    # ── transport ────────────────────────────────────────────────
    def _http(self, url: str, method: str = "GET", headers: Optional[dict] = None,
              timeout: int = 60, binary: bool = False, retries: int = 2,
              max_bytes: Optional[int] = None) -> dict:
        """Single transport for pages, gateway JSON, files and HEAD probes.

        → {"status", "headers", "body"} or {"error", "error_code", "status"?}.
        A definitive 4xx is returned at once; only 429/502/503/504 and network
        errors are retried. Binary bodies are capped by max_bytes.
        """
        hdrs = {
            "User-Agent": self.UA,
            "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
            "Accept-Language": "ka,en;q=0.9",
        }
        hdrs.update(self.EXTRA_HEADERS)
        if headers:
            hdrs.update(headers)
        for attempt in range(retries + 1):
            self._wait_rate_limit()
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
                                return {"error": f"NBG file {url} is too large to download safely "
                                        f"({cl} bytes > {max_bytes})",
                                        "error_code": "too_large", "status": status}
                            data = resp.read(max_bytes + 1)
                            if len(data) > max_bytes:
                                return {"error": f"NBG file {url} exceeded the {max_bytes}-byte "
                                        f"download limit", "error_code": "too_large",
                                        "status": status}
                            return {"status": status, "headers": hdr_out, "body": data}
                        return {"status": status, "headers": hdr_out, "body": resp.read()}
                    return {"status": status, "headers": hdr_out,
                            "body": resp.read().decode("utf-8", errors="replace")}
            except urllib.error.HTTPError as e:
                self.last_status = e.code
                self.last_headers = dict(e.headers.items()) if e.headers else {}
                if attempt < retries and e.code in (429, 502, 503, 504):
                    time.sleep(1.5 * (attempt + 1))
                    continue
                out = {"error": f"nbg.gov.ge answered HTTP {e.code} for {url}",
                       "error_code": "http_error", "status": e.code}
                if e.code == 404:
                    out["not_found"] = True
                    out["error_code"] = "not_found"
                elif e.code in (401, 403):
                    out["error_code"] = "access_denied"
                return out
            except Exception as e:  # noqa: BLE001 — network timeout / DNS / TLS
                if attempt < retries:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                return {"error": f"request failed for {url}: {type(e).__name__}: {e}",
                        "error_code": "network_error", "status": None}
        return {"error": f"request failed for {url}", "error_code": "network_error",
                "status": None}

    def _api_url(self, path: str, params: Optional[dict] = None) -> str:
        url = f"{self.API}/{path}"
        if params:
            q = urllib.parse.urlencode({k: v for k, v in params.items()
                                        if v not in ("", None)})
            if q:
                url += "?" + q
        return url

    def _gateway_json(self, path: str, params: Optional[dict] = None):
        """→ (obj, None) or (None, error dict). NBG gateway requires Accept-Language: ka."""
        url = self._api_url(path, params)
        r = self._http(url, headers={"Accept-Language": "ka", "Accept": "application/json"})
        if "error" in r:
            return None, self._err(r["error"], error_code=r.get("error_code"),
                                   status=r.get("status"), api_url=url)
        try:
            return json.loads(r["body"]), None
        except (ValueError, TypeError):
            return None, self._err(f"{url}: response is not JSON — site structure changed? "
                                   f"(first bytes: {str(r.get('body'))[:80]!r})",
                                   api_url=url)

    def _get_page_props(self, url: str) -> dict:
        r = self._http(url, headers={"Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8"})
        if "error" in r:
            return {"error": r["error"], "error_code": r.get("error_code"),
                    "status": r.get("status")}
        try:
            props = extract_next_props(r["body"] if isinstance(r["body"], str) else str(r["body"]))
        except ValueError as e:
            return {"error": f"{url}: {e}", "error_code": "structure_error"}
        return {"props": props, "retrieved_at": _now_iso()}

    def _file_url(self, path: str) -> str:
        raw = _text(path)
        if not raw:
            return ""
        if raw.startswith(("http://", "https://")):
            return _normalize_url(raw)
        return _normalize_url(FM_BASE + raw.lstrip("/"))

    # ── organization registers (banks / microbanks / securities) ─
    def _org_item(self, org: dict, page_url: str, doc_type: str) -> Optional[dict]:
        title = _clean(str(org.get("title") or ""))
        if not title:
            return None
        license_bank = _text(org.get("licenseNumberBank")) or _text(org.get("licenseNumber"))
        license_order = _text(org.get("licenseOrOrderNumber"))
        release = _iso_date(org.get("releaseDate"))
        oid = org.get("id")
        item = self._item(
            id=str(oid) if oid is not None else None,
            title=title,
            date=release,
            number=license_bank or license_order,
            url=page_url,
            pdf_url=None,
            doc_type=doc_type,
        )
        item.update({
            "source_url": page_url,
            "website": _text(org.get("link")) or None,
            "license_number": license_bank or None,
            "license_or_order_number": license_order or None,
            "identification_code": _text(org.get("identificationCode")) or None,
            "release_date": release or None,
            "contact_info": _text(org.get("contactInfo")) or None,
            "license_type": _text(org.get("licenseType")) or None,
            "public_securities_type": _text(org.get("publicSecuritiesType")) or None,
            "securities_identification_number":
                _text(org.get("securitiesIdentificationNumber")) or None,
            "published_in_source": bool(org.get("published")) if "published" in org else None,
        })
        return item

    def _organization_register(self, page_url: str, doc_type: str) -> dict:
        def load():
            got = self._get_page_props(page_url)
            if "error" in got:
                extra = {"source_url": page_url}
                if got.get("error_code"):
                    extra["error_code"] = got["error_code"]
                if got.get("status") is not None:
                    extra["status"] = got["status"]
                return self._err(got["error"], **extra)
            props = got["props"]
            orgs = props.get("organizations")
            if not isinstance(orgs, list):
                return self._err(f"{page_url}: pageProps.organizations missing or not a list "
                                 f"— NBG page structure changed", source_url=page_url)
            content = props.get("content") if isinstance(props.get("content"), dict) else {}
            items, skipped = [], []
            for idx, org in enumerate(orgs):
                if not isinstance(org, dict):
                    skipped.append({"index": idx, "id": None, "reason": "not an object"})
                    continue
                item = self._org_item(org, page_url, doc_type)
                if item is None:
                    skipped.append({
                        "index": idx,
                        "id": str(org.get("id")) if org.get("id") is not None else None,
                        "reason": "blank title",
                    })
                else:
                    items.append(item)
            if orgs and not items:
                return self._err(f"{page_url}: {len(orgs)} organization record(s) returned "
                                 f"but none has a title — NBG page data/structure changed",
                                 source_url=page_url, skipped_count=len(skipped))
            res = self._ok(
                items=items, total=len(items), reported_records=len(orgs),
                skipped=skipped, skipped_count=len(skipped),
                source_url=page_url,
                page_title=_clean(str(content.get("title") or "")) or None,
                language="en", retrieved_at=got["retrieved_at"],
            )
            if skipped:
                res["data_note"] = (f"{len(skipped)} record(s) skipped (blank title / invalid "
                                    f"row) — NBG data-quality issue")
            return res
        return self._cached(("orgs", page_url, doc_type), load)

    def licensed_banks(self) -> dict:
        """Licensed commercial banks (NBG register page, pageProps.organizations)."""
        return self._organization_register(PAGE_BANKS, "licensed_commercial_bank")

    def licensed_microbanks(self) -> dict:
        """Licensed microbanks (NBG register page, pageProps.organizations)."""
        return self._organization_register(PAGE_MICROBANKS, "licensed_microbank")

    def securities_participants(self) -> dict:
        """Securities-market participants (NBG register page, pageProps.organizations)."""
        return self._organization_register(PAGE_SECURITIES, "securities_market_participant")

    # ── payment service providers ────────────────────────────────
    def payment_providers(self) -> dict:
        """Payment service providers: pageProps.dataset rows + file links in content."""
        def load():
            got = self._get_page_props(PAGE_PSP)
            if "error" in got:
                extra = {"source_url": PAGE_PSP}
                if got.get("error_code"):
                    extra["error_code"] = got["error_code"]
                if got.get("status") is not None:
                    extra["status"] = got["status"]
                return self._err(got["error"], **extra)
            props = got["props"]
            dataset = props.get("dataset")
            if not isinstance(dataset, list) or not dataset:
                return self._err(f"{PAGE_PSP}: pageProps.dataset missing or empty — "
                                 f"NBG page structure changed", source_url=PAGE_PSP)
            header = dataset[0]
            if not isinstance(header, list) or len(header) < 4:
                return self._err(f"{PAGE_PSP}: pageProps.dataset header row changed",
                                 source_url=PAGE_PSP)
            headers = [_text(h) for h in header]

            def find_col(*patterns, exclude=()):
                for i, h in enumerate(headers):
                    hl = h.casefold()
                    if any(p in hl for p in patterns) and not any(x in hl for x in exclude):
                        return i
                return None

            col_reg = find_col("registration", "№")
            col_name = find_col("name of provider", "provider", exclude=("registration", "director"))
            col_legal = find_col("legal form")
            col_code = find_col("identification")
            col_date = find_col("date")
            col_director = find_col("director")
            required = {
                "registration_number": col_reg, "name": col_name, "legal_form": col_legal,
                "identification_code": col_code, "date": col_date, "director": col_director,
            }
            missing = [k for k, v in required.items() if v is None]
            if missing:
                return self._err(f"{PAGE_PSP}: dataset header lacks expected column(s) "
                                 f"{missing} — NBG page structure changed; headers={headers!r}",
                                 source_url=PAGE_PSP)

            def cell(row, idx):
                if idx is None or idx >= len(row):
                    return ""
                return _text(row[idx])

            items, skipped = [], []
            for idx, row in enumerate(dataset[1:], start=2):
                if not isinstance(row, list):
                    skipped.append({"row": idx, "reason": "not an array"})
                    continue
                padded = [_text(row[i]) if i < len(row) else "" for i in range(len(headers))]
                if not any(padded):
                    continue
                reg_no = cell(row, col_reg)
                name = cell(row, col_name)
                if not name or not reg_no:
                    skipped.append({"row": idx, "reason": "blank name" if not name
                                    else "blank registration number"})
                    continue
                date_iso = _iso_date(cell(row, col_date))
                item = self._item(
                    id=reg_no, title=name, date=date_iso, number=reg_no,
                    url=PAGE_PSP, pdf_url=None, doc_type="payment_service_provider",
                )
                item.update({
                    "source_url": PAGE_PSP,
                    "registration_number": reg_no,
                    "legal_form": cell(row, col_legal) or None,
                    "identification_code": cell(row, col_code) or None,
                    "date_as_published": cell(row, col_date) or None,
                    "director": cell(row, col_director) or None,
                })
                items.append(item)

            content = props.get("content") if isinstance(props.get("content"), dict) else {}
            files, seen_files = [], set()
            for kind, file_key, title_key in (
                ("registered", "registeredProvidersFile", "registeredProvidersTitle"),
                ("canceled", "canceledProvidersFile", "canceledProvidersTitle"),
                ("liquidated", "liquidatedProvidersFile", "liquidatedProvidersTitle"),
                ("agents", "agentsFile", "agentsTitle"),
            ):
                rel = _text(content.get(file_key))
                if not rel:
                    continue
                url = self._file_url(rel)
                if url in seen_files:
                    continue
                seen_files.add(url)
                filename = urllib.parse.unquote(
                    urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])
                files.append({
                    "kind": kind,
                    "title": _clean(str(content.get(title_key) or "")) or kind,
                    "file": rel,
                    "filename": filename,
                    "format": filename.rsplit(".", 1)[-1].lower() if "." in filename else "",
                    "url": url,
                })
            res = self._ok(
                items=items, total=len(items), reported_rows=len(dataset) - 1,
                skipped=skipped, skipped_count=len(skipped), files=files,
                source_url=PAGE_PSP,
                page_title=_clean(str(content.get("title") or "")) or None,
                language="en", retrieved_at=got["retrieved_at"],
            )
            if skipped:
                res["data_note"] = (f"{len(skipped)} dataset row(s) skipped (blank name / "
                                    f"invalid row) — NBG data-quality issue")
            return res
        return self._cached(("psp",), load)

    # ── non-bank register file links ─────────────────────────────
    def nonbank_register_files(self, language: str = "en", probe: bool = False) -> dict:
        """Extract .xls/.xlsx register links from the NBG non-bank institutions page.

        Args:
            language: 'en' or 'ka' (the ka page links the microfinance register only as .xls)
            probe:    if True, HEAD each file for size / Last-Modified / Content-Type
                      (one request per file; failures are recorded as probe_error)
        """
        if language not in ("en", "ka"):
            return self._err(f"language must be 'en' or 'ka', got {language!r}")
        page_url = PAGE_NONBANK_EN if language == "en" else PAGE_NONBANK_KA

        def load():
            got = self._get_page_props(page_url)
            if "error" in got:
                extra = {"source_url": page_url}
                if got.get("error_code"):
                    extra["error_code"] = got["error_code"]
                if got.get("status") is not None:
                    extra["status"] = got["status"]
                return self._err(got["error"], **extra)
            props = got["props"]
            details = props.get("details")
            if not isinstance(details, dict) or not isinstance(details.get("description"), str):
                return self._err(f"{page_url}: pageProps.details.description missing — "
                                 f"NBG page structure changed", source_url=page_url)
            description = details["description"]
            items, skipped, seen, formats = [], [], set(), {}
            for absolute, inner in _anchor_links(description, page_url):
                absolute = _normalize_url(absolute)
                p = urllib.parse.urlsplit(absolute)
                if not _is_nbg_host(absolute) or not p.path.startswith("/fm/"):
                    continue
                filename = urllib.parse.unquote(p.path.rsplit("/", 1)[-1])
                if filename.rsplit(".", 1)[-1].lower() not in ("xls", "xlsx", "xlsm"):
                    continue
                if absolute in seen:
                    continue
                seen.add(absolute)
                title = _clean(inner) or filename
                if not title:
                    skipped.append({"url": absolute, "reason": "blank link text and filename"})
                    continue
                fmt = filename.rsplit(".", 1)[-1].lower()
                formats[fmt] = formats.get(fmt, 0) + 1
                item = self._item(
                    id=absolute, title=title, date="", number="", url=absolute,
                    pdf_url=None, doc_type="register_file",
                )
                item.update({
                    "source_url": page_url,
                    "filename": filename,
                    "format": fmt,
                    "category": _register_category(title, filename),
                    "parsable": fmt == "xlsx",
                })
                items.append(item)
            if not items:
                return self._err(f"{page_url}: no .xls/.xlsx register file links found in "
                                 f"description — NBG page structure changed",
                                 source_url=page_url)
            if probe:
                for it in items:
                    pr = self._http(it["url"], method="HEAD", retries=1)
                    if "error" in pr:
                        it["probe_error"] = pr["error"]
                        continue
                    hdrs = {k.lower(): v for k, v in (pr.get("headers") or {}).items()}
                    if hdrs.get("content-type"):
                        it["content_type"] = hdrs["content-type"]
                    if hdrs.get("last-modified"):
                        it["last_modified"] = hdrs["last-modified"]
                    cl = hdrs.get("content-length")
                    if cl and str(cl).isdigit():
                        it["size_bytes"] = int(cl)
            res = self._ok(
                items=items, total=len(items), skipped=skipped,
                skipped_count=len(skipped), source_url=page_url,
                page_title=_text(details.get("title")) or None,
                language=language, retrieved_at=got["retrieved_at"], formats=formats,
            )
            if any(i["format"] != "xlsx" for i in items):
                res["xls_note"] = ("legacy .xls (OLE BIFF) files cannot be parsed with the "
                                   "standard library — the link, format (and size/Last-Modified "
                                   "when probe=True) are returned; only .xlsx links are parsed")
            return res
        return self._cached(("nonbank", language, bool(probe)), load)

    # ── XLSX files (MFO register etc.) ───────────────────────────
    def parse_xlsx_url(self, url: str, max_rows: Optional[int] = None) -> dict:
        """Download (max 5 MB) and parse an NBG .xlsx register file with the stdlib."""
        target = str(url or "").strip()
        if not target:
            return self._err("url is required")
        if not _is_nbg_host(target):
            return self._err(f"only public http(s) URLs on nbg.gov.ge are accepted, got {target!r}")
        err = _check_max_rows(max_rows)
        if err:
            return self._err(err)
        target = _normalize_url(target)

        def load():
            r = self._http(target, binary=True, max_bytes=self.MAX_DOWNLOAD_BYTES)
            if "error" in r:
                return self._err(r["error"], error_code=r.get("error_code"),
                                 status=r.get("status"), source_url=target)
            try:
                parsed = parse_xlsx_bytes(r.get("body") or b"")
            except ValueError as e:
                return self._err(f"{target}: {e}", source_url=target)
            rows = parsed["rows"]
            total_rows = parsed["total_rows"]
            truncated = False
            if max_rows is not None and len(rows) > max_rows:
                rows = rows[:max_rows]
                truncated = True
            res = self._ok(
                sheet_title=parsed["sheet_title"], sheet_name=parsed["sheet_name"],
                headers=parsed["headers"], rows=rows,
                total_rows=total_rows, returned_rows=len(rows), truncated=truncated,
                skipped_rows=parsed["skipped_rows"],
                skipped_count=len(parsed["skipped_rows"]),
                source_url=target, retrieved_at=_now_iso(),
            )
            if parsed["skipped_rows"]:
                res["data_note"] = (f"{len(parsed['skipped_rows'])} row(s) skipped (blank name / "
                                    f"single-value row) — NBG data-quality issue")
            return res
        return self._cached(("xlsx", target, max_rows), load)

    def parse_mfo_xlsx(self, url: str = "", language: str = "en",
                       max_rows: Optional[int] = None) -> dict:
        """Parse the microfinance organizations register XLSX (stdlib zipfile + XML).

        If url is empty, the .xlsx microfinance link is taken from nonbank_register_files
        for the chosen language. The ka page links only a legacy .xls — pass url=... of
        the .xlsx or use language='en'. max_rows caps the returned rows after parsing.
        """
        err = _check_max_rows(max_rows)
        if err:
            return self._err(err)
        if language not in ("en", "ka"):
            return self._err(f"language must be 'en' or 'ka', got {language!r}")
        target = str(url or "").strip()
        register_page_url = None
        if not target:
            reg = self.nonbank_register_files(language=language)
            if "error" in reg:
                return reg
            matches = [i for i in reg.get("items", [])
                       if i.get("category") == "microfinance" and i.get("format") == "xlsx"]
            if not matches:
                if language == "ka":
                    return self._err("the Georgian non-bank page links the microfinance "
                                     "register only as a legacy .xls; pass the .xlsx url=... "
                                     "or use language='en'",
                                     source_url=reg.get("source_url"))
                return self._err("no XLSX microfinance register link found on the NBG "
                                 "non-bank page — page structure changed",
                                 source_url=reg.get("source_url"))
            target = matches[0]["url"]
            register_page_url = reg.get("source_url")
        res = self.parse_xlsx_url(target, max_rows=max_rows)
        if "error" not in res:
            res = dict(res)          # do not mutate the cached parse_xlsx_url result
            if register_page_url:
                res["register_page_url"] = register_page_url
            res["language"] = language
        return res

    # ── supervision directories & applications ───────────────────
    def _dir_item(self, d: dict, page_url: str) -> Optional[dict]:
        title = _clean(str(d.get("title") or ""))
        if not title:
            return None
        file_rel = _text(d.get("file"))
        file_url = self._file_url(file_rel) if file_rel else None
        pub = _iso_date(d.get("publicationDate"))
        acct = _iso_date(d.get("accountCreationDate"))
        company = d.get("company") if isinstance(d.get("company"), dict) else {}
        supervision = d.get("supervision") if isinstance(d.get("supervision"), dict) else {}
        subject = d.get("subjectType") if isinstance(d.get("subjectType"), dict) else {}
        oid = d.get("id")
        item = self._item(
            id=str(oid) if oid is not None else "",
            title=title,
            date=pub,
            number="",
            url=file_url or page_url,
            pdf_url=file_url if file_url and file_url.lower().endswith(".pdf") else None,
            doc_type="supervision_document",
        )
        item.update({
            "source_url": page_url,
            "file": file_rel or None,
            "file_url": file_url,
            "publication_date": pub or None,
            "account_creation_date": acct or None,
            "identification_number": _text(d.get("identificationNumber")) or None,
            "company": _clean(str(company.get("title") or "")),
            "company_slug": company.get("slug"),
            "supervision": _clean(str(supervision.get("title") or "")),
            "supervision_slug": supervision.get("slug"),
            "subject_type": _clean(str(subject.get("title") or "")),
            "subject_type_slug": subject.get("slug"),
            "published": d.get("published"),
        })
        return item

    def directories_and_applications(self, page: int = 1, page_size: int = 10,
                                     id_number: str = "") -> dict:
        """NBG published official documents and correspondence (573 records, 10/page).

        Args:
            page/page_size: 1-based page; page_size 1..50 sent as take/skip
            id_number:      optional identificationNumber server filter (9-11 digits)
        """
        err = self._check_paging(page, page_size)
        if err:
            return self._err(err["error"])
        ident = re.sub(r"\s+", "", str(id_number or ""))
        if ident and not re.fullmatch(r"\d{9,11}", ident):
            return self._err(f"id_number must be 9-11 digits (NBG identificationNumber), "
                            f"got {id_number!r}")

        def load():
            params = {"take": page_size, "skip": (page - 1) * page_size}
            if ident:
                params["idNumber"] = ident
            api_url = self._api_url(API_DIRECTORIES, params)
            obj, err_res = self._gateway_json(API_DIRECTORIES, params)
            if err_res:
                err_res["source_url"] = PAGE_DIRECTORIES
                return err_res
            check = self._check_list(obj)
            if check:
                return self._err(check["error"], source_url=PAGE_DIRECTORIES, api_url=api_url)
            raw_items = obj["data"]
            try:
                total = int(obj["meta"]["total"])
            except (TypeError, ValueError):
                return self._err("NBG directories API meta.total is not an integer — "
                                 "site structure changed",
                                 source_url=PAGE_DIRECTORIES, api_url=api_url)
            items, skipped = [], []
            for idx, d in enumerate(raw_items):
                if not isinstance(d, dict):
                    skipped.append({"index": idx, "id": None, "reason": "not an object"})
                    continue
                item = self._dir_item(d, PAGE_DIRECTORIES)
                if item is None:
                    skipped.append({
                        "index": idx,
                        "id": str(d.get("id")) if d.get("id") is not None else None,
                        "reason": "blank title",
                    })
                else:
                    items.append(item)
            if raw_items and not items:
                return self._err(f"NBG directories API returned {len(raw_items)} record(s) "
                                 f"but none has a title — site/i18n structure changed",
                                 source_url=PAGE_DIRECTORIES, api_url=api_url,
                                 skipped_count=len(skipped))
            last_page = (total + page_size - 1) // page_size if total > 0 else 0
            res = self._ok(
                total=total, page=page, page_size=page_size,
                items=items, count=len(items),
                has_more=page * page_size < total,
                last_page=last_page,
                skipped=skipped, skipped_count=len(skipped),
                source_url=PAGE_DIRECTORIES, api_url=api_url,
                language="ka", retrieved_at=_now_iso(),
            )
            if skipped:
                res["data_note"] = (f"{len(skipped)} record(s) skipped (blank title / invalid "
                                    f"row) — NBG data-quality issue")
            return res
        return self._cached(("dirs", page, page_size, ident), load)


# ══════════════════════════════════════════════════════════════
#  live test (real internet — python nbg_registers_api.py)

def _live_test() -> bool:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ok_all = True

    def check(label, cond, detail=""):
        nonlocal ok_all
        ok_all &= bool(cond)
        print(f"  {'OK ' if cond else 'FAIL'} {label}" + (f"  [{detail}]" if detail else ""))

    api = NbgRegistersAPI()
    print("\n== NBG public registers (live)")

    # robots.txt
    rob = api._http(BASE + "/robots.txt")
    body = rob.get("body", "") if isinstance(rob.get("body"), str) else ""
    check("robots.txt allows * and blocks only /generate-structure-pdf/",
          not rob.get("error") and "User-agent: *" in body
          and "/generate-structure-pdf/" in body and "Disallow: /en/" not in body,
          f"{len(body)} chars")

    banks = api.licensed_banks()
    items = banks.get("items") or []
    check("licensed_banks()", "error" not in banks and len(items) >= 10
          and all(i.get("title") for i in items),
          f"total={banks.get('total')} first={items[0]['title'] if items else banks.get('error')}")

    micro = api.licensed_microbanks()
    items = micro.get("items") or []
    check("licensed_microbanks()", "error" not in micro and len(items) >= 1
          and all(i.get("title") for i in items),
          f"total={micro.get('total')} first={items[0]['title'] if items else micro.get('error')}")

    psp = api.payment_providers()
    items = psp.get("items") or []
    check("payment_providers()", "error" not in psp and len(items) >= 10
          and psp.get("files") and all(i.get("title") for i in items),
          f"total={psp.get('total')} files={len(psp.get('files') or [])} "
          f"first={items[0]['title'] if items else psp.get('error')}")

    sec = api.securities_participants()
    items = sec.get("items") or []
    check("securities_participants()", "error" not in sec and len(items) >= 5
          and all(i.get("title") for i in items),
          f"total={sec.get('total')} first={items[0]['title'] if items else sec.get('error')}")

    nb = api.nonbank_register_files(language="en")
    items = nb.get("items") or []
    check("nonbank_register_files(en)", "error" not in nb and len(items) >= 4
          and any(i.get("parsable") for i in items),
          f"total={nb.get('total')} formats={nb.get('formats')}")

    mfo = api.parse_mfo_xlsx(language="en")
    rows = mfo.get("rows") or []
    headers = [h["header"] for h in mfo.get("headers") or []]
    date_hdrs = [h for h in headers if "date" in h.casefold()]
    iso_dates = [r.get(h, "") for r in rows for h in date_hdrs
                 if re.fullmatch(r"\d{4}-\d{2}-\d{2}", r.get(h, ""))]
    check("parse_mfo_xlsx() (en, XLSX)", "error" not in mfo and len(rows) >= 5
          and not mfo.get("truncated") and bool(iso_dates),
          f"rows={mfo.get('total_rows')} headers={len(headers)} "
          f"skipped={mfo.get('skipped_count')} dates={len(iso_dates)} "
          f"title={mfo.get('sheet_title')!r}")

    d1 = api.directories_and_applications(page=1, page_size=5)
    i1 = d1.get("items") or []
    check("directories_and_applications(page=1)",
          "error" not in d1 and d1.get("total", 0) > 100 and i1
          and all(i.get("title") for i in i1),
          f"total={d1.get('total')} count={d1.get('count')} last_page={d1.get('last_page')} "
          f"first_id={i1[0]['id'] if i1 else d1.get('error')}")
    d2 = api.directories_and_applications(page=2, page_size=5)
    i2 = d2.get("items") or []
    check("directories_and_applications(page=2) differs",
          "error" not in d2 and i2 and (not i1 or i2[0]["id"] != i1[0]["id"]),
          f"count={d2.get('count')} first_id={i2[0]['id'] if i2 else d2.get('error')}")
    check("bad page / id_number rejected",
          "error" in api.directories_and_applications(page=0)
          and "error" in api.directories_and_applications(id_number="abc")
          and "error" in api.parse_mfo_xlsx(url="https://example.invalid/x.xlsx"))

    print("\nALL PASSED" if ok_all else "\nSOME CHECKS FAILED")
    return ok_all


if __name__ == "__main__":
    sys.exit(0 if _live_test() else 1)
