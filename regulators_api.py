#!/usr/bin/env python3
"""
regulators_api.py — published decisions of Georgian regulators
================================================================
Same conventions as agencies_api.py: stdlib only (pdf_text is imported lazily
only for the optional ``with_text=True``); every class subclasses
``agencies_api._AgencyBase`` (rate limit, cookies, retries); every item is built
with ``_item`` (``authority_level`` 1 = reviewable by the courts, ``kind``,
``binding``, citeable ``url``).

Reverse-engineered 2026-11-20. robots.txt checked: comcom.ge, hcoj.gov.ge and
csb.gov.ge have none (404); nbg.gov.ge disallows only /generate-structure-pdf/;
gnerc.org disallows only asset/admin paths (none used). No logins, no CAPTCHAs.

  Body                                        Class                        Source
  ------------------------------------------  ---------------------------  -----------------------------------
  Communications Commission (ComCom/GNCC)     ComComAPI                    comcom.ge  (server-rendered HTML;
    decisions / resolutions / commands          filters = base64 JSON in the URL path)
  National Bank of Georgia — legal acts       NbgLegalActsAPI              nbg.gov.ge/gw/api/pg  (JSON)
  National Bank of Georgia — AML/CFT fines    NbgSanctionsAPI              nbg.gov.ge/gw/api/pg  (JSON)
  National Bank of Georgia — individual       NbgSupervisoryMeasuresAPI    nbg.gov.ge/gw/api/pg page bodies
    supervisory measures (fines on banks,       (HTML in JSON, PDFs)
    MFOs, credit bureaus, securities, consumer
    -rights breaches; published since 2025)
  Energy & Water Regulatory Commission        GnercAPI                     gnerc.org  (HTML + PDF)
  High Council of Justice — council acts      HcojAPI                      hcoj.gov.ge (HTML + PDF; register
                                                                           last updated 2023-06)
  Civil Service Bureau — resource library     CivilServiceBureauAPI        csb.gov.ge (JSON, plain HTTP)

NOT implemented (checked 2026-11-20):
  * Central Election Commission (cesko.ge) — every URL, robots.txt included,
    answers HTTP 403 with ``Cf-Mitigated: challenge`` (Cloudflare managed JS
    challenge) to browser-consistent headers and to curl alike: an access
    control, not UA filtering — not bypassed.
  * Labour Inspection (labour.gov.ge → moh.gov.ge) — same Cloudflare managed
    challenge on every page; no separate agency domain resolves.
  * Special Investigation Service (sis.gov.ge) — TCP to ports 80/443 times out;
    the service was reportedly abolished in 2025 (functions moved to the
    Prosecutor's Office) — not verified against a primary source.
  * National Agency of State Property (nasp.gov.ge) — reachable, but publishes
    only news, annual reports and forms; no list of disposal/privatisation
    decisions. Auctions are on eauction.ge (lots, not decisions).
  * NBG Financial Ombudsman / Disputes Commission — no published decisions.
  * HCOJ disciplinary decisions as a separate corpus — no such section on
    hcoj.gov.ge; disciplinary-liability acts, if any, are inside the council
    acts (HcojAPI).
  State Audit Office, personal-data protection, asset declarations and political
  finance are in sao_api.py / anticorruption_api.py.

``search()`` shape (all classes)::

    {"total": int|None, "page": int, "page_size": int, "items": [...],
     "complete": bool,    # total is the real number of matches
     "truncated": bool,   # a local crawl stopped early (total then None)
     "total_note": str}

Errors are ``{"error": "..."}`` — never an empty list for a page that did not
parse.

Usage:
    from regulators_api import ComComAPI
    c = ComComAPI()
    r = c.search("ლიცენზია", date_from="2025-01-01")
    d = c.get_decision(r["items"][0]["id"])
"""

import base64
import datetime
import html as _html_lib
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable, Optional

from agencies_api import _AgencyBase, _clean, _norm_date
from court_api import _html_to_text

_ISO = re.compile(r"\d{4}-\d{2}-\d{2}$")


# ══════════════════════════════════════════════════════════════
#  helpers
# ══════════════════════════════════════════════════════════════

def _ka_date(value: str) -> str:
    """Georgian/Latin date text → 'YYYY-MM-DD' or '' (never garbage)."""
    v = _norm_date(value or "")
    if _ISO.match(v) and int(v[:4]) >= 1990:
        return v
    return ""


def _dmy_short(value: str) -> str:
    """'15.08.25' / '19.03.2025' → '2025-08-15'; '' if it does not parse."""
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{2}|\d{4})", (value or "").strip())
    if not m:
        return ""
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if y < 100:
        y += 2000
    try:
        return datetime.date(y, mo, d).isoformat()
    except ValueError:
        return ""


def _div_block(html: str, open_pattern: str) -> Optional[str]:
    """Inner HTML of the first <div> whose opening tag matches open_pattern
    (balanced <div>/</div> walk — the page nests divs inside the block)."""
    m = re.search(open_pattern, html)
    if not m:
        return None
    depth, pos = 1, m.end()
    for t in re.finditer(r"<div\b|</div>", html[pos:]):
        depth += 1 if t.group(0).startswith("<div") else -1
        if depth == 0:
            return html[pos:pos + t.start()]
    return html[pos:]


class _RegBase(_AgencyBase):
    """Shared validation / fetching for the batch-A wrappers."""

    PAGE_MAX = 50

    def __init__(self, rate_limit: float = 0.6):
        super().__init__(rate_limit=rate_limit)

    # ── validation ───────────────────────────────────────────
    @staticmethod
    def _check_dates(date_from: str, date_to: str) -> Optional[dict]:
        for name, v in (("date_from", date_from), ("date_to", date_to)):
            if v:
                if not _ISO.match(v):
                    return {"error": f"{name} must be YYYY-MM-DD, got {v!r}"}
                try:
                    datetime.date.fromisoformat(v)
                except ValueError:
                    return {"error": f"{name} is not a real calendar date: {v!r}"}
        if date_from and date_to and date_from > date_to:
            return {"error": f"date_from {date_from} is after date_to {date_to}"}
        return None

    def _check_paging(self, page, page_size) -> Optional[dict]:
        if not isinstance(page, int) or page < 1:
            return {"error": f"page must be an integer >= 1, got {page!r}"}
        if not isinstance(page_size, int) or not 1 <= page_size <= self.PAGE_MAX:
            return {"error": f"page_size must be an integer 1..{self.PAGE_MAX}, got {page_size!r}"}
        return None

    # ── fetching ─────────────────────────────────────────────
    def _get(self, url: str, headers: Optional[dict] = None, retries: int = 2):
        """→ (text, None) or (None, {"error": ...}); 404 → error with not_found."""
        raw = self._fetch(url, headers=headers, retries=retries)
        if raw.startswith("ERROR:"):
            err = {"error": f"{self.BODY or self.BASE}: request failed: {raw[7:].strip()} ({url})"}
            if "404" in raw[:40]:
                err["not_found"] = True
            return None, err
        return raw, None

    def _get_json(self, url: str, headers: Optional[dict] = None, retries: int = 2):
        raw, err = self._get(url, headers=headers, retries=retries)
        if err:
            return None, err
        try:
            return json.loads(raw), None
        except ValueError:
            return None, {"error": f"{url}: response is not JSON — site structure changed? "
                                   f"(first bytes: {raw[:80]!r})"}

    def _probe(self, url: str) -> Optional[dict]:
        """HEAD a file; None if reachable, else {"error"...}. (Rate-limited.)"""
        self._wait_rate_limit()
        self._last_request_time = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": self.UA}, method="HEAD")
            with urllib.request.urlopen(req, timeout=30) as r:
                if r.status == 200:
                    return None
                return {"error": f"HTTP {r.status} for {url}"}
        except urllib.error.HTTPError as e:
            out = {"error": f"HTTP {e.code} for {url}"}
            if e.code == 404:
                out["not_found"] = True
            return out
        except Exception as e:  # noqa: BLE001
            return {"error": f"request failed for {url}: {e}"}

    def _pdf_text(self, url: str, max_pages: Optional[int] = None) -> dict:
        """Optional PDF text via pdf_text.py (lazy: pypdfium2 only needed here)."""
        try:
            import pdf_text  # type: ignore
        except Exception as e:  # noqa: BLE001
            return {"text": None, "text_error": f"pdf_text unavailable: {e}"}
        r = pdf_text.extract_pdf_text(url, max_pages=max_pages)
        if "error" in r:
            return {"text": None, "text_error": r["error"]}
        return {"text": r.get("text"), "pdf_pages": r.get("pages"),
                "scanned": r.get("scanned", False)}

    @staticmethod
    def _window(fetch_page: Callable[[int], object], up_size: int, offset: int, size: int):
        """Slice [offset, offset+size) out of a fixed-page-size upstream list.
        fetch_page(i) (0-based upstream page) → list of items, or an {"error"} dict."""
        first, last = offset // up_size, (offset + size - 1) // up_size
        items: list = []
        for p in range(first, last + 1):
            r = fetch_page(p)
            if isinstance(r, dict):
                return r
            items.extend(r)
            if len(r) < up_size:
                break
        start = offset - first * up_size
        return items[start:start + size]

    @staticmethod
    def _range_to_ymd(date_from: str, date_to: str):
        """Whole-day / whole-month / whole-year ranges → (year, month, day) strings
        for sources that only filter on those; otherwise {"error"}."""
        if not date_from and not date_to:
            return "", "", ""
        if not (date_from and date_to):
            return {"error": "this source filters only on one exact day, month or year: pass both "
                             "date_from and date_to (or its year=/month=/day= arguments)"}
        a, b = datetime.date.fromisoformat(date_from), datetime.date.fromisoformat(date_to)
        if a == b:
            return str(a.year), f"{a.month:02d}", str(a.day)
        nxt = b + datetime.timedelta(days=1)
        if a.day == 1 and nxt.day == 1 and (a.year, a.month) == (b.year, b.month):
            return str(a.year), f"{a.month:02d}", ""
        if (a.month, a.day) == (1, 1) and (b.month, b.day) == (12, 31) and a.year == b.year:
            return str(a.year), "", ""
        return {"error": "this source filters only on one exact day, one calendar month or one "
                         "calendar year — date_from/date_to must describe exactly one of those"}


# ══════════════════════════════════════════════════════════════
#  1. ComCom — Georgian National Communications Commission
# ══════════════════════════════════════════════════════════════

class ComComAPI(_RegBase):
    """comcom.ge — Commission *decisions* (გადაწყვეტილება), *resolutions*
    (დადგენილება) and *commands* (ბრძანება).

    The list pages are plain server-rendered HTML (10 per page). The page's own
    search form is turned into a URL by JS: the form fields are serialised to
    JSON, base64-encoded (first '/' replaced by '\\') and put in the path::

        /ge/legal-acts/{section}/{b64(json)}/{offset}      (no filter: /{section}/0/{offset})
        json keys: text (title), body (full text), order_number_first,
                   order_number_second, getting_date_from, getting_date_to (dd-mm-yyyy)

    Verified: text/body/date/number filters all work; offset is an arbitrary row
    offset. ~18.8k decisions (licensing, numbering, authorisations, market
    analysis, disputes, mergers), 2000-07 → today; ~190 resolutions; ~370 commands.
    """

    BASE = "https://comcom.ge"
    BODY = "საქართველოს კომუნიკაციების ეროვნული კომისია"
    KIND = "administrative_body"
    BINDING = "binding on the parties; appealable to the courts (regulator decision)"
    SECTIONS = {"solutions": "გადაწყვეტილება", "resolutions": "დადგენილება", "commands": "ბრძანება"}
    UP = 10

    # ── URL building ─────────────────────────────────────────
    @staticmethod
    def _enc_filter(**kw) -> str:
        p = {"text": "", "body": "", "order_number_first": "", "order_number_second": "",
             "getting_date_from": "", "getting_date_to": ""}
        p.update({k: v for k, v in kw.items() if v})
        b64 = base64.b64encode(json.dumps(p, ensure_ascii=False,
                                          separators=(",", ":")).encode("utf-8")).decode("ascii")
        return urllib.parse.quote(b64.replace("/", "\\", 1), safe="")

    def _list_url(self, section: str, offset: int, **flt) -> str:
        key = self._enc_filter(**flt) if any(flt.values()) else "0"
        return f"{self.BASE}/ge/legal-acts/{section}/{key}/{offset}"

    # ── parsing (offline-testable) ───────────────────────────
    _ITEM_RE = re.compile(
        r'<span class="number">(.*?)</span>\s*<span>(.*?)</span>.*?'
        r'<a class="news-title orders" href="([^"]+)">\s*<h4>(.*?)</h4>', re.S)

    def _parse_list(self, raw: str, section: str = "solutions") -> dict:
        """List page HTML → {"items": [...], "max_offset": int|None}  or {"error"}."""
        if 'id="orders"' not in raw:
            return {"error": "comcom.ge list page: search form (id=\"orders\") missing — "
                             "site structure changed"}
        items = []
        rows = self._ITEM_RE.findall(raw)
        if len(rows) != raw.count('class="news-title orders"'):
            return {"error": "comcom.ge list page: act rows did not parse — site structure changed"}
        for num, date, href, title in rows:
            m = re.search(r"/legal-acts/([a-z-]+)/(.+?)\.page$", href)
            if not m:
                return {"error": f"comcom.ge list page: unexpected act link {href!r} — "
                                 f"site structure changed"}
            sec, slug = m.group(1), m.group(2)
            number = re.sub(r"^N\s*", "", _clean(num)).strip(" /")
            items.append(self._item(
                id=f"{sec}/{slug}", title=_clean(title), date=_ka_date(date), number=number,
                url=self._abs(self.BASE, href), pdf_url=None,
                doc_type=self.SECTIONS.get(sec, sec)))
        offs = []
        for pager in re.findall(r'class="pagination.*?</ul>', raw, re.S):
            offs += [int(n) for n in re.findall(r'/(\d+)"', pager)]
        return {"items": items, "max_offset": max(offs) if offs else None}

    def _parse_detail(self, raw: str, section: str, slug: str) -> dict:
        title_m = re.search(r'<h1[^>]*class="[^"]*news-title-inner[^"]*"[^>]*>(.*?)</h1>', raw, re.S)
        if not title_m:
            return {"error": "comcom.ge detail page: title (h1.news-title-inner) missing — "
                             "site structure changed or page not found"}
        txt = _div_block(raw, r'<div class="news-text"[^>]*>')
        if txt is None:
            return {"error": "comcom.ge detail page: body (div.news-text) missing — "
                             "site structure changed"}
        num_block = re.search(r'<div class="order_numbers[^"]*">(.*?)</div>', raw, re.S)
        number = ""
        if num_block:
            number = re.sub(r"^ნომერი:\s*", "", _clean(num_block.group(1))).strip()
            number = re.sub(r"\s*/\s*", " / ", number).strip(" /")
        adopted = re.search(r"მიღების თარიღი</span>\s*(.*?)</p>", raw, re.S)
        published = re.search(r"გამოქვეყნების თარიღი\s*</span>\s*(.*?)</p>", raw, re.S)
        files = []
        for h in re.findall(r'href="([^"]*/uploads/[^"]+)"', raw):
            u = self._abs(self.BASE, h)
            if u not in files:
                files.append(u)
        url = f"{self.BASE}/ge/legal-acts/{section}/{slug}.page"
        item = self._item(
            id=f"{section}/{slug}", title=_clean(title_m.group(1)),
            date=_ka_date(adopted.group(1)) if adopted else "", number=number, url=url,
            pdf_url=next((f for f in files if f.lower().endswith(".pdf")), None),
            doc_type=self.SECTIONS.get(section, section))
        item["published"] = _ka_date(published.group(1)) if published else ""
        item["text"] = _html_to_text(txt)
        item["attachments"] = [{"url": f, "name": f.rsplit("/", 1)[-1]} for f in files]
        return item

    # ── API ──────────────────────────────────────────────────
    def search(self, query: str = "", page: int = 1, page_size: int = 20,
               date_from: str = "", date_to: str = "", section: str = "solutions",
               full_text: str = "", number: str = "") -> dict:
        """
        Search ComCom acts, newest first (by adoption date).

        Args:
            query:     words in the TITLE (server-side substring match)
            full_text: words in the BODY text (server-side)
            section:   'solutions' (გადაწყვეტილება, default, ~18.8k), 'resolutions' (დადგენილება),
                       'commands' (ბრძანება)
            number:    e.g. 'გ-25-11 / 56' — first part substring + second part exact
                       (or just 'გ-25-11'; a bare '56' matches second parts equal to 56)
            date_from / date_to: YYYY-MM-DD, inclusive, on the adoption date
        """
        err = self._check_dates(date_from, date_to) or self._check_paging(page, page_size)
        if err:
            return err
        if section not in self.SECTIONS:
            return {"error": f"section must be one of {sorted(self.SECTIONS)}, got {section!r}"}
        first = second = ""
        if number:
            if "/" in number:
                first, second = [x.strip() for x in number.split("/", 1)]
                first = re.sub(r"^N\s*", "", first)
            else:
                first = number.strip()
        flt = {"text": query.strip(), "body": full_text.strip(),
               "order_number_first": first, "order_number_second": second,
               "getting_date_from": _fmt_dmy(date_from), "getting_date_to": _fmt_dmy(date_to)}
        offset = (page - 1) * page_size
        items, max_offset, pages_read = [], None, 0
        while len(items) < page_size:
            raw, err = self._get(self._list_url(section, offset + len(items), **flt))
            if err:
                return err
            parsed = self._parse_list(raw, section)
            if "error" in parsed:
                return parsed
            pages_read += 1
            if parsed["max_offset"] is not None:
                max_offset = parsed["max_offset"]
            if not parsed["items"]:
                break
            items.extend(parsed["items"])
            if len(parsed["items"]) < self.UP:
                break
        # exact total = last pager offset + rows on the last page (one extra request)
        total, single_page_rows = None, None
        if max_offset is None:
            if offset == 0:
                single_page_rows = len(items)           # no pager → everything fit on page 1
            else:                                       # pager info lives on any page: ask page 1
                raw, err = self._get(self._list_url(section, 0, **flt))
                first = self._parse_list(raw, section) if not err else {}
                if "items" in first:
                    max_offset = first["max_offset"]
                    if max_offset is None:
                        single_page_rows = len(first["items"])
        if single_page_rows is not None:
            total = single_page_rows
        elif max_offset is not None:
            raw, err = self._get(self._list_url(section, max_offset, **flt))
            last = self._parse_list(raw, section) if not err else {}
            if "items" in last:
                total = max_offset + len(last["items"])
        out = {"total": total, "page": page, "page_size": page_size, "items": items[:page_size],
               "complete": total is not None, "truncated": False,
               "total_note": "exact: last pager offset + rows on the last page" if total is not None
                             else "could not determine total"}
        return out

    def get_decision(self, id_or_url: str) -> dict:
        """Full text of a ComCom act. id = 'solutions/2025--25-11-56' (from search()) or its URL."""
        s = str(id_or_url).strip()
        m = re.search(r"/legal-acts/([a-z-]+)/([^/?#]+?)(?:\.page)?/?(?:[?#].*)?$", s) \
            if s.startswith("http") else re.fullmatch(r"([a-z-]+)/([^/]+?)(?:\.page)?", s)
        if not m or m.group(1) not in self.SECTIONS:
            return {"error": f"unrecognised ComCom id/url {s!r}; expected 'solutions/<slug>' "
                             f"(sections: {sorted(self.SECTIONS)})"}
        section, slug = m.group(1), m.group(2)
        raw, err = self._get(f"{self.BASE}/ge/legal-acts/{section}/{urllib.parse.quote(slug)}.page",
                             retries=1)
        if err:
            if err.get("not_found"):
                return {"error": f"decision {s} not found"}
            return err
        return self._parse_detail(raw, section, slug)


def _fmt_dmy(iso: str) -> str:
    return f"{iso[8:10]}-{iso[5:7]}-{iso[:4]}" if iso else ""


# ══════════════════════════════════════════════════════════════
#  2–4. National Bank of Georgia (nbg.gov.ge gateway JSON)
# ══════════════════════════════════════════════════════════════

class _NbgBase(_RegBase):
    BASE = "https://nbg.gov.ge"
    API = "https://nbg.gov.ge/gw/api/pg"
    KIND = "administrative_body"
    HDR = {"Accept-Language": "ka", "Accept": "application/json"}

    @staticmethod
    def _file_url(path: str) -> str:
        return "https://nbg.gov.ge/fm/" + urllib.parse.quote(path.lstrip("/"))

    @staticmethod
    def _iso(d: str) -> str:
        return d[:10] if d and _ISO.match(d[:10]) else ""

    def _api(self, path: str, params: Optional[dict] = None, retries: int = 2):
        url = f"{self.API}/{path}"
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v not in ("", None)})
        return self._get_json(url, headers=self.HDR, retries=retries)

    @staticmethod
    def _check_list(obj) -> Optional[dict]:
        if (not isinstance(obj, dict) or not isinstance(obj.get("data"), list)
                or not isinstance(obj.get("meta"), dict) or "total" not in obj["meta"]):
            if isinstance(obj, dict) and obj.get("errors"):
                return {"error": f"NBG API rejected the request: {json.dumps(obj['errors'], ensure_ascii=False)}"}
            return {"error": "NBG API list response lacks data/meta.total — site structure changed"}
        return None


class NbgLegalActsAPI(_NbgBase):
    """National Bank of Georgia legal acts (ეროვნული ბანკის სამართლებრივი აქტები).

    GET /gw/api/pg/pages/static/legalacts?take=&skip=&q=&category=<slug>&subCategory=<slug>
        &recipient=<slug>&status=acting|standby&start=YYYY-MM-DD&end=YYYY-MM-DD
    (header ``Accept-Language: ka`` is needed or titles come back null.) 329 acts in force;
    newest first. ``documentType`` is NOT a working server filter (ignored)."""

    BODY = "საქართველოს ეროვნული ბანკი"
    BINDING = "binding legal acts of the NBG (orders/decrees of the President or Board)"
    LIST = "pages/static/legalacts"

    def _norm(self, d: dict) -> dict:
        files = d.get("files") or []
        main = files[0]["file"] if files and isinstance(files[0], dict) and files[0].get("file") else None
        pdf = self._file_url(main) if main else None
        item = self._item(
            id=str(d.get("id")), title=_clean(d.get("title") or ""), date=self._iso(d.get("date") or ""),
            number=d.get("documentNumber") or "", url=pdf or f"{self.BASE}/legal-acts/acts",
            pdf_url=pdf, doc_type=((d.get("documentType") or {}).get("title") or ""))
        item["category"] = (d.get("category") or {}).get("title")
        item["category_slug"] = (d.get("category") or {}).get("slug")
        item["recipient"] = (d.get("recipient") or {}).get("title")
        item["status"] = d.get("status")
        return item

    def _parse_list(self, obj) -> dict:
        err = self._check_list(obj)
        if err:
            return err
        return {"total": obj["meta"]["total"], "items": [self._norm(d) for d in obj["data"]]}

    def categories(self) -> dict:
        obj, err = self._api(f"{self.LIST}/categories")
        if err:
            return err
        if not isinstance(obj, list):
            return {"error": "categories response is not a list — structure changed"}
        return {"items": [{"id": c["id"], "title": c["title"], "slug": c["slug"]} for c in obj]}

    def search(self, query: str = "", page: int = 1, page_size: int = 20,
               date_from: str = "", date_to: str = "", category: str = "", recipient: str = "",
               status: str = "acting") -> dict:
        """
        Args:
            query:    keyword (server-side, title/number text)
            category: category SLUG (see categories()) e.g. 'string' (= საბანკო ზედამხედველობა), 'vasps'
            recipient: recipient SLUG (e.g. 'sakartvelos-parlamenti')
            status:   'acting' (in force, default) or 'standby' (to be activated)
            date_from/date_to: YYYY-MM-DD, inclusive (server-side `start`/`end`)
        """
        err = self._check_dates(date_from, date_to) or self._check_paging(page, page_size)
        if err:
            return err
        if status not in ("acting", "standby"):
            return {"error": "status must be 'acting' or 'standby'"}
        obj, err = self._api(self.LIST, {"take": page_size, "skip": (page - 1) * page_size,
                                         "q": query.strip(), "category": category, "recipient": recipient,
                                         "status": status, "start": date_from, "end": date_to})
        if err:
            return err
        p = self._parse_list(obj)
        if "error" in p:
            return p
        return {"total": p["total"], "page": page, "page_size": page_size, "items": p["items"],
                "complete": True, "truncated": False,
                "total_note": "server-reported total for this filter"}

    def get_decision(self, id_or_url) -> dict:
        s = str(id_or_url).strip()
        if not s.isdigit():
            return {"error": f"NBG legal act id must be numeric (from search()), got {s!r}"}
        raw, err = self._get(f"{self.API}/{self.LIST}/{s}/details", headers=self.HDR, retries=1)
        if err:
            return err
        if not raw.strip():
            return {"error": f"legal act {s} not found"}
        try:
            d = json.loads(raw)
        except ValueError:
            return {"error": "NBG details response is not JSON — structure changed"}
        if not isinstance(d, dict) or "title" not in d:
            return {"error": f"legal act {s} not found or response structure changed"}
        item = self._norm(d)
        item["text"] = None  # the act is a PDF/DOCX
        item["attachments"] = [{"name": f.get("title"), "url": self._file_url(f["file"])}
                               for f in d.get("files") or [] if isinstance(f, dict) and f.get("file")]
        return item


class NbgSanctionsAPI(_NbgBase):
    """NBG AML/CFT supervision sanctions — fines imposed on obliged entities
    (banks, exchange bureaus, MFOs, brokers, payment providers …).

    GET /gw/api/pg/pages/static/aml_cft/pages?take=(≤100)&skip=&q=&year=&institution=<slug>
    + /pages/years, /institutions, /pages/{slug}/details.
    584 sanctions 2020-01 → today, newest first (verified). Server has no date-range
    filter (start/end are ignored): ranges are applied locally on the newest-first
    crawl and stop at date_from."""

    BODY = "საქართველოს ეროვნული ბანკი (AML/CFT ზედამხედველობა)"
    BINDING = "administrative fine imposed by the NBG (appealable to the courts)"
    LIST = "pages/static/aml_cft/pages"
    MAX_CRAWL_REQUESTS = 8   # × 100 rows

    def _norm(self, d: dict) -> dict:
        slug = d.get("slug") or ""
        item = self._item(
            id=slug, title=_clean(d.get("title") or ""), date=self._iso(d.get("date") or ""),
            number="", url=f"{self.BASE}/supervision/aml-cft/{urllib.parse.quote(slug)}",
            pdf_url=None, doc_type="aml_cft_sanction")
        item["institution_type"] = (d.get("amL_CFTInstitution") or {}).get("title")
        return item

    def _parse_list(self, obj) -> dict:
        err = self._check_list(obj)
        if err:
            return err
        return {"total": obj["meta"]["total"], "items": [self._norm(d) for d in obj["data"]]}

    def years(self) -> dict:
        obj, err = self._api(f"{self.LIST}/years")
        if err:
            return err
        return {"items": sorted(obj, reverse=True)} if isinstance(obj, list) else \
            {"error": "years response is not a list — structure changed"}

    def institutions(self) -> dict:
        obj, err = self._api("pages/static/aml_cft/institutions")
        if err:
            return err
        if not isinstance(obj, list):
            return {"error": "institutions response is not a list — structure changed"}
        return {"items": [{"title": i["title"], "slug": i["slug"]} for i in obj]}

    def search(self, query: str = "", page: int = 1, page_size: int = 20,
               date_from: str = "", date_to: str = "", year: str = "", institution: str = "") -> dict:
        """
        Args:
            query: keyword (server-side, title/body)
            year:  e.g. '2025' (server-side)
            institution: institution-type SLUG (see institutions()): 'pinansuri-institutis-tipi' =
                         კომერციული ბანკი, 'valutis-gadamtsvleli-punktebi' = exchange points, …
            date_from / date_to: YYYY-MM-DD inclusive (local filter on the date-sorted crawl)
        """
        err = self._check_dates(date_from, date_to) or self._check_paging(page, page_size)
        if err:
            return err
        year = str(year or "")
        if year and not re.fullmatch(r"\d{4}", year):
            return {"error": f"year must be 4 digits, got {year!r}"}
        base = {"q": query.strip(), "institution": institution}
        if not (date_from or date_to):
            obj, err = self._api(self.LIST, dict(base, take=page_size, skip=(page - 1) * page_size,
                                                 year=year))
            if err:
                return err
            p = self._parse_list(obj)
            if "error" in p:
                return p
            return {"total": p["total"], "page": page, "page_size": page_size, "items": p["items"],
                    "complete": True, "truncated": False, "total_note": "server-reported total"}
        # local date filtering over a newest-first crawl
        if not year and date_from[:4] and date_from[:4] == (date_to or date_from)[:4] and date_to:
            year = date_from[:4]
        matched, skip, reqs, truncated, reached_end = [], 0, 0, False, False
        while True:
            if reqs >= self.MAX_CRAWL_REQUESTS:
                truncated = True
                break
            obj, err = self._api(self.LIST, dict(base, take=100, skip=skip, year=year))
            if err:
                return err
            reqs += 1
            p = self._parse_list(obj)
            if "error" in p:
                return p
            rows = p["items"]
            for it in rows:
                d = it["date"]
                if date_to and d > date_to:
                    continue
                if date_from and d < date_from:
                    reached_end = True
                    break
                matched.append(it)
            if reached_end or len(rows) < 100 or skip + 100 >= p["total"]:
                reached_end = True
                break
            skip += 100
        start = (page - 1) * page_size
        return {"total": None if truncated else len(matched), "page": page, "page_size": page_size,
                "items": matched[start:start + page_size], "complete": not truncated,
                "truncated": truncated,
                "total_note": ("crawl stopped after %d requests — total unknown, narrow the range" % reqs)
                              if truncated else "count of rows in the date range after a full crawl"}

    def get_decision(self, id_or_url) -> dict:
        s = str(id_or_url).strip()
        m = re.search(r"/supervision/aml-cft/([^/?#]+)", s)
        slug = urllib.parse.unquote(m.group(1)) if m else s
        if not re.fullmatch(r"[a-z0-9-]{3,300}", slug):
            return {"error": f"unrecognised NBG AML/CFT sanction id {s!r} (expected the slug from search())"}
        raw, err = self._get(f"{self.API}/{self.LIST}/{slug}/details", headers=self.HDR, retries=1)
        if err:
            return err
        if not raw.strip():
            return {"error": f"sanction {slug} not found"}
        try:
            d = json.loads(raw)
        except ValueError:
            return {"error": "NBG details response is not JSON — structure changed"}
        if not isinstance(d, dict) or "title" not in d or "description" not in d:
            return {"error": f"sanction {slug} not found or response structure changed"}
        item = self._norm(d)
        files = [f for f in d.get("files") or [] if isinstance(f, dict) and f.get("file")]
        item["attachments"] = [{"name": f.get("title"), "url": self._file_url(f["file"])} for f in files]
        item["pdf_url"] = item["attachments"][0]["url"] if item["attachments"] else None
        item["text"] = _html_to_text(d.get("description") or "") or None
        return item


class NbgSupervisoryMeasuresAPI(_NbgBase):
    """NBG 'individual supervisory measures' (ცალკეული საზედამხედველო ღონისძიებები) —
    monetary fines imposed on supervised entities, published since 1 Jan 2025 under the
    NBG President's order N99/04 of 18 Apr 2024. Four areas:

      banking       commercial banks / microbanks (საბანკო ზედამხედველობა)
      consumer      consumer-rights breaches by banks, MFOs, credit bureaus (მომხმარებელთა უფლებები)
      credit_bureau credit information bureau supervision
      securities    securities-market supervision

    Source: the body of 6 CMS pages (JSON ``/pages/{slug}/details`` → HTML list of
    '<entity> მიმართ ფულადი ჯარიმის დაკისრების თაობაზე - dd.mm.yy' → PDF). There is no
    server-side search — the pages are crawled (6 requests, ~200 rows) and filtered locally;
    the result is therefore always complete. Decisions themselves are PDFs."""

    BODY = "საქართველოს ეროვნული ბანკი (ზედამხედველობა)"
    BINDING = "administrative fine/measure imposed by the NBG (appealable to the courts)"
    AREAS = {
        "banking": ["sabanko-zedamkhedvelo-1"],
        "consumer": ["momkhmarebelta-uplebebis-datsva-2025", "momkhmarebelta-uplebebis-datsva-2026"],
        "credit_bureau": ["sakredito-biuros-zedamkhedvelo-1"],
        "securities": ["pasiani-kaghaldebis-bazris-zedamkhedveloba-2025",
                       "pasiani-kaghaldebis-bazris-zedamkhedveloba-2026"],
    }
    PAGE_SLUG_URL = {"banking": "https://nbg.gov.ge/page/sabanko-zedamkhedvelo-1"}

    _A_RE = re.compile(r'<a\s[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S)

    def _parse_page(self, d: dict, area: str, slug: str) -> dict:
        """JSON of one page's /details → {"items": [...]} or {"error"}."""
        if not isinstance(d, dict) or "description" not in d:
            return {"error": f"NBG page {slug}: no 'description' field — structure changed"}
        desc = d.get("description") or ""
        page_url = f"{self.BASE}/page/{slug}"
        items = []
        for href, inner in self._A_RE.findall(desc):
            text = _clean(inner)
            m = re.search(r"[-–]\s*(\d{1,2}\.\d{1,2}\.\d{2,4})\s*$", text)
            if not m:
                continue
            date = _dmy_short(m.group(1))
            title = text[:m.start()].strip()
            href = _html_lib.unescape(href)
            url = href if href.startswith("http") else self._abs(self.BASE + "/", href)
            # pdf links on the CMS are already percent-encoded or raw unicode — normalise
            parts = urllib.parse.urlsplit(url)
            url = urllib.parse.urlunsplit(parts._replace(path=urllib.parse.quote(urllib.parse.unquote(parts.path))))
            ent = re.match(r"(.+?)\s+მიმართ\b", title)
            item = self._item(id=url, title=title, date=date, number="", url=page_url, pdf_url=url,
                              doc_type="supervisory_measure_fine")
            item["area"] = area
            item["supervised_entity"] = ent.group(1).strip(" „“\"”") if ent else None
            items.append(item)
        if not items and len(desc) > 500:
            return {"error": f"NBG page {slug}: {len(desc)} chars of HTML but no dated PDF links "
                             f"parsed — structure changed"}
        return {"items": items}

    CACHE_TTL = 300   # seconds — the pages change a few times a month

    def _all(self, areas) -> dict:
        key = tuple(areas)
        hit = getattr(self, "_cache", {}).get(key)
        if hit and time.time() - hit[0] < self.CACHE_TTL:
            return hit[1]
        res = self._all_uncached(areas)
        if "error" not in res:
            if not hasattr(self, "_cache"):
                self._cache = {}
            self._cache[key] = (time.time(), res)
        return res

    def _all_uncached(self, areas) -> dict:
        items, errors = [], []
        for area in areas:
            for slug in self.AREAS[area]:
                d, err = self._api(f"pages/{slug}/details")
                if err:
                    errors.append(err["error"])
                    continue
                p = self._parse_page(d, area, slug)
                if "error" in p:
                    errors.append(p["error"])
                    continue
                items.extend(p["items"])
        if errors and not items:
            return {"error": "; ".join(errors)}
        seen, uniq = set(), []
        for it in items:
            if it["id"] not in seen:
                seen.add(it["id"])
                uniq.append(it)
        uniq.sort(key=lambda i: (i["date"], i["title"]), reverse=True)
        return {"items": uniq, "errors": errors}

    def search(self, query: str = "", page: int = 1, page_size: int = 20,
               date_from: str = "", date_to: str = "", area: str = "") -> dict:
        """
        Args:
            query: substring of the title/entity (e.g. 'თიბისი', 'ფინბიურო')
            area:  '' (all) | banking | consumer | credit_bureau | securities
            date_from / date_to: YYYY-MM-DD inclusive, on the decision date in the title
        """
        err = self._check_dates(date_from, date_to) or self._check_paging(page, page_size)
        if err:
            return err
        if area and area not in self.AREAS:
            return {"error": f"area must be one of {sorted(self.AREAS)} or empty, got {area!r}"}
        r = self._all([area] if area else list(self.AREAS))
        if "error" in r:
            return r
        q = query.strip().lower()
        rows = [i for i in r["items"]
                if (not q or q in i["title"].lower())
                and (not date_from or i["date"] >= date_from)
                and (not date_to or i["date"] <= date_to)]
        start = (page - 1) * page_size
        out = {"total": len(rows), "page": page, "page_size": page_size,
               "items": rows[start:start + page_size], "complete": not r["errors"],
               "truncated": False,
               "total_note": "count after crawling all %s page(s) and filtering locally"
                             % sum(len(self.AREAS[a]) for a in ([area] if area else self.AREAS))}
        if r["errors"]:
            out["warnings"] = r["errors"]
        return out

    def get_decision(self, id_or_url, with_text: bool = False) -> dict:
        """id = the PDF URL returned by search(). text is None (PDF); with_text=True
        extracts it via pdf_text.py (needs pypdfium2)."""
        s = str(id_or_url).strip()
        if not s.startswith("https://nbg.gov.ge/fm/"):
            return {"error": f"id must be an nbg.gov.ge/fm/ PDF URL from search(), got {s!r}"}
        r = self._all(list(self.AREAS))
        if "error" in r:
            return r
        for it in r["items"]:
            if it["id"] == s:
                out = dict(it, text=None, attachments=[{"name": it["title"], "url": s}])
                if with_text:
                    out.update(self._pdf_text(s))
                return out
        return {"error": f"measure {s} not found among the published supervisory-measure pages"}


# ══════════════════════════════════════════════════════════════
#  5. GNERC — energy & water regulator
# ══════════════════════════════════════════════════════════════

class GnercAPI(_RegBase):
    """gnerc.org — acts adopted by the Commission (კომისიის მიერ მიღებული აქტები):
    resolutions (დადგენილება), decisions (გადაწყვეტილება), consumer-dispute decisions
    (redacted, folder 'dashtrixuli gadawyvetilebebi'), orders …  ~8.1k PDFs, 2003 → today.

    GET /ge/legislation/komisiis-mier-mighebuli-aqtebi?formsubmit=1&page=N&keywords=&company=
        &year=&month=&day=&docnumber=&sector=&doctype=
    (without formsubmit=1 the list is empty). 12 rows per page, header
    'სულ მოიძებნა N დოკუმენტი' = exact total. Verified filters: keywords (substring of title+text),
    company (title substring), year, month, day, docnumber ('67/44' ≙ file 67-44), sector,
    doctype, page.

    LIMITATION: list rows carry title + PDF only — no date and no number. ``date`` is filled
    only when a day filter pins it; otherwise '' and ``year`` comes from the PDF path. Number is
    derived from the file name (gadawyvetilebebi/2026/67-44.pdf → 67/44)."""

    BASE = "https://gnerc.org"
    BODY = "საქართველოს ენერგეტიკისა და წყალმომარაგების მარეგულირებელი ეროვნული კომისია (სემეკი)"
    KIND = "administrative_body"
    BINDING = "binding regulator act (tariffs, licences, rules, dispute decisions); appealable to the courts"
    LIST_PATH = "/ge/legislation/komisiis-mier-mighebuli-aqtebi"
    UP = 12
    SECTORS = {"electricity": 1, "gas": 2, "water": 3, "other": 4, "irrigation": 5}
    DOCTYPES = {"law": 1, "resolution": 2, "decision": 3, "order": 4, "directive": 5}
    _FOLDER_TYPE = {"dadgenilebebi": "დადგენილება", "gadawyvetilebebi": "გადაწყვეტილება",
                    "dashtrixuli gadawyvetilebebi": "გადაწყვეტილება (დაშტრიხული, დავა)"}

    _ROW_RE = re.compile(r'<li class="col-md-12">\s*<div class="col-md-9 nolpad">(.*?)</div>\s*'
                         r'<div class="col-md-3 norpad"><a href="([^"]+)"', re.S)

    def _parse_list(self, raw: str, fixed_date: str = "") -> dict:
        """List HTML → {"total": int, "items": [...]} or {"error"}."""
        m = re.search(r"სულ მოიძებნა\s+(\d+)", raw)
        if not m or 'id="links"' not in raw:
            return {"error": "gnerc.org list page: 'სულ მოიძებნა N' counter or div#links missing — "
                             "site structure changed (or formsubmit=1 not honoured)"}
        items = []
        rows = self._ROW_RE.findall(raw)
        if len(rows) != raw.count('<li class="col-md-12">'):
            return {"error": "gnerc.org list page: rows did not parse — site structure changed"}
        for title, href in rows:
            href = _html_lib.unescape(href).strip()
            rel = re.sub(r"^/?files/", "", href)
            mm = re.match(r"([^/]+)/(\d{4})/([^/]+?)\.pdf$", rel, re.I)
            folder, year, stem = (mm.group(1), int(mm.group(2)), mm.group(3)) if mm else ("", None, rel.rsplit("/", 1)[-1])
            number = stem.replace("-", "/") if re.fullmatch(r"[\d-]+", stem) else stem
            pdf = f"{self.BASE}/files/" + urllib.parse.quote(rel, safe="/%")
            item = self._item(id=re.sub(r"\.pdf$", "", rel, flags=re.I), title=_clean(title),
                              date=fixed_date, number=number, url=pdf, pdf_url=pdf,
                              doc_type=self._FOLDER_TYPE.get(folder.lower(), folder))
            item["year"] = year
            items.append(item)
        return {"total": int(m.group(1)), "items": items}

    def _list_page(self, up_page: int, params: dict, fixed_date: str):
        q = dict(params, formsubmit=1)
        if up_page > 0:
            q["page"] = up_page + 1
        raw, err = self._get(f"{self.BASE}{self.LIST_PATH}?{urllib.parse.urlencode(q)}")
        if err:
            return err
        return self._parse_list(raw, fixed_date)

    def search(self, query: str = "", page: int = 1, page_size: int = 20,
               date_from: str = "", date_to: str = "", title: str = "", year: str = "",
               month: str = "", day: str = "", number: str = "", sector: str = "",
               doc_type: str = "") -> dict:
        """
        Args:
            query:    keyword (searches title + text; 'ძირეული სიტყვა')
            title:    substring of the title only
            year/month/day: exact filters ('2026', '07', '31'); date_from/date_to are accepted
                      only when they equal ONE day, ONE calendar month or ONE calendar year
            number:   e.g. '67/44' or '30' (matches the file-name number)
            sector:   electricity | gas | water | irrigation | other  (or 1..5)
            doc_type: law | resolution | decision | order | directive (or 1..5)
        Newest first (server order). Total is exact ('სულ მოიძებნა').
        """
        err = self._check_dates(date_from, date_to) or self._check_paging(page, page_size)
        if err:
            return err
        if date_from or date_to:
            r = self._range_to_ymd(date_from, date_to)
            if isinstance(r, dict):
                return r
            year, month, day = year or r[0], month or r[1], day or r[2]
        for nm, v, w in (("year", year, r"\d{4}"), ("month", month, r"\d{1,2}"), ("day", day, r"\d{1,2}")):
            if v and not re.fullmatch(w, str(v)):
                return {"error": f"{nm} has a bad format: {v!r}"}
        sec = self.SECTORS.get(str(sector).lower(), sector) if sector else ""
        dt = self.DOCTYPES.get(str(doc_type).lower(), doc_type) if doc_type else ""
        if sec and str(sec) not in {"1", "2", "3", "4", "5"}:
            return {"error": f"sector must be one of {sorted(self.SECTORS)} or 1..5, got {sector!r}"}
        if dt and str(dt) not in {"1", "2", "3", "4", "5"}:
            return {"error": f"doc_type must be one of {sorted(self.DOCTYPES)} or 1..5, got {doc_type!r}"}
        params = {k: v for k, v in {"keywords": query.strip(), "company": title.strip(),
                                    "year": year, "month": f"{int(month):02d}" if month else "",
                                    "day": str(int(day)) if day else "",
                                    "docnumber": number.strip(), "sector": sec, "doctype": dt}.items() if v}
        fixed = ""
        if year and month and day:
            try:
                fixed = datetime.date(int(year), int(month), int(day)).isoformat()
            except ValueError:
                return {"error": f"{year}-{month}-{day} is not a real date"}
        total_box = {}

        def fetch(p):
            r = self._list_page(p, params, fixed)
            if "error" in r:
                return r
            total_box["total"] = r["total"]
            return r["items"]

        rows = self._window(fetch, self.UP, (page - 1) * page_size, page_size)
        if isinstance(rows, dict):
            return rows
        return {"total": total_box.get("total"), "page": page, "page_size": page_size, "items": rows,
                "complete": True, "truncated": False,
                "total_note": "exact — 'სულ მოიძებნა N დოკუმენტი' reported by the site",
                "date_note": "list rows carry no date; `date` is set only when a day filter pins it "
                             "(see `year`); open the PDF for the adoption date"}

    def get_decision(self, id_or_url, with_text: bool = False) -> dict:
        """id = 'gadawyvetilebebi/2026/67-44' (the id from search()) or the PDF URL. Verifies the
        PDF exists and recovers title/number by re-running the list filter (year + number);
        text is None (PDF) unless with_text=True (pdf_text.py, needs pypdfium2)."""
        s = urllib.parse.unquote(str(id_or_url).strip())
        rel = re.sub(r"^https?://[^/]+/", "", s)
        rel = re.sub(r"^/?files/", "", rel)
        rel = re.sub(r"\.pdf$", "", rel, flags=re.I)
        if not re.fullmatch(r"[A-Za-z0-9 _.-]+(?:/[A-Za-z0-9 _.-]+){1,3}", rel) or ".." in rel:
            return {"error": f"unrecognised GNERC id/url {s!r}; expected '<folder>/<year>/<file>' "
                             f"like 'gadawyvetilebebi/2026/67-44'"}
        pdf = f"{self.BASE}/files/" + urllib.parse.quote(rel) + ".pdf"
        miss = self._probe(pdf)
        if miss:   # gnerc.org answers a missing file with HTTP 500
            return {"error": f"decision {s} not found"} if (miss.get("not_found") or "HTTP 500" in miss["error"]) else miss
        out = None
        mm = re.fullmatch(r"([^/]+)/(\d{4})/([^/]+)", rel)
        if mm:
            year, stem = mm.group(2), mm.group(3)
            number = stem.replace("-", "/") if re.fullmatch(r"[\d-]+", stem) else ""
            if number:
                for pg in range(1, 6):
                    r = self.search(page=pg, page_size=self.UP, year=year, number=number)
                    if "error" in r:
                        break
                    hit = next((i for i in r["items"] if i["id"].lower() == rel.lower()), None)
                    if hit:
                        out = dict(hit, text=None, attachments=[{"name": hit["title"], "url": pdf}])
                        break
                    if pg * self.UP >= (r["total"] or 0):
                        break
        if out is None:
            out = self._item(id=rel, title="", url=pdf, pdf_url=pdf, text=None,
                             attachments=[{"name": rel.rsplit("/", 1)[-1], "url": pdf}])
            out["note"] = "PDF exists but its list row was not found — title unavailable"
        if with_text:
            out.update(self._pdf_text(pdf))
        return out


# ══════════════════════════════════════════════════════════════
#  6. High Council of Justice
# ══════════════════════════════════════════════════════════════

class HcojAPI(_RegBase):
    """hcoj.gov.ge — acts of the High Council of Justice (საბჭოს გადაწყვეტილებები):
    4,494 PDFs (decisions, orders = განკარგულება, resolutions = დადგენილება incl. consolidated
    versions, recommendations, nominations) from ~2007; judges' appointment / transfer /
    dismissal / disciplinary-liability acts are in here.

    GET /ka/ჩვენ-შესახებ/საბჭოს-გადაწყვეტილებები?CategoryId=&DateStart=&DateEnd=&Number=&AllText=
        &MeetingId=&page=N      (dates YYYY-MM-DD; 5 rows per page; counter
        'ჩანაწერების რაოდენობა N (ნაპოვნია M)' — M is the exact match count)
    All filters verified. NOTE: the newest act currently published is dated 2023-06-02 (the
    site is flagged 'running in test mode' — the register has not been updated since).
    There is no separate disciplinary-decisions corpus on the site."""

    BASE = "https://hcoj.gov.ge"
    BODY = "საქართველოს იუსტიციის უმაღლესი საბჭო"
    KIND = "judicial_self_governance_body"
    BINDING = "binding act of the judicial self-governance body (appealable per the Organic Law on Common Courts)"
    LIST_PATH = "/ka/" + "ჩვენ-შესახებ" + "/" + "საბჭოს-გადაწყვეტილებები"
    UP = 5
    CATEGORIES = {"decision": 1, "order": 12, "resolution": 19, "resolution_consolidated": 20,
                  "recommendation": 8, "nomination": 7}

    _BLOCK_RE = re.compile(r'<a class="catalog-item"([^>]*)>(.*?)</a>', re.S)

    def _parse_list(self, raw: str) -> dict:
        """List HTML → {"total": int, "items": [...]} or {"error"}."""
        raw = _html_lib.unescape(raw)   # the site emits Georgian as numeric entities
        m = re.search(r"ჩანაწერების რაოდენობა\s*<b>(\d+)</b>\s*\(ნაპოვნია\s*<b>(\d+)</b>\)", raw)
        if not m:
            return {"error": "hcoj.gov.ge list page: record counter ('ჩანაწერების რაოდენობა N (ნაპოვნია M)') "
                             "missing — site structure changed"}
        # the <ul class="catalog-list"> is absent on empty / past-the-end pages; the caller
        # (search) rejects an empty FIRST page that claims matches
        items = []
        for attrs, blk in self._BLOCK_RE.findall(raw):
            def field(label):
                mm = re.search(rf"<b>\s*{label}:?\s*</b>\s*(.*?)</div>", blk, re.S)
                return _clean(mm.group(1)) if mm else ""
            t = re.search(r'<h3[^>]*>(.*?)</h3>', blk, re.S)
            meet = re.search(r"<b>საბჭოს სხდომა:</b>(.*?)</div>", blk, re.S)
            hm = re.search(r'href="([^"]+)"', attrs)
            raw_date, number = field("თარიღი"), field("ნომერი")
            if hm:   # a few rows (e.g. page 2 of the full list) have no attached file
                path = urllib.parse.unquote(hm.group(1)).split("/Uploads/", 1)[-1]
                pdf = self.BASE + "/Uploads/" + urllib.parse.quote(path)
                url, pid = pdf, path
            else:
                pdf = None
                pid = "nofile:" + _ka_date(raw_date) + ":" + number
                url = f"{self.BASE}{urllib.parse.quote(self.LIST_PATH)}?" + urllib.parse.urlencode({"Number": number})
            item = self._item(id=pid, title=_clean(t.group(1)) if t else "", date=_ka_date(raw_date),
                              number=number, url=url, pdf_url=pdf, doc_type=field("კატეგორია"))
            if raw_date and not item["date"]:
                item["date_raw"] = raw_date           # e.g. '20 მარტი, 0007' (site typo)
            item["meeting"] = _clean(meet.group(1)) if meet else ""
            items.append(item)
        return {"total": int(m.group(2)), "total_all": int(m.group(1)), "items": items}

    def search(self, query: str = "", page: int = 1, page_size: int = 20,
               date_from: str = "", date_to: str = "", category: str = "", number: str = "") -> dict:
        """
        Args:
            query:    words in the title / text (server-side 'AllText')
            category: decision | order | resolution | resolution_consolidated | recommendation |
                      nomination  (or the numeric CategoryId)
            number:   act number, e.g. '1/62'
            date_from / date_to: YYYY-MM-DD inclusive (server-side)
        Newest first (verified); a handful of old rows have no date/number.
        """
        err = self._check_dates(date_from, date_to) or self._check_paging(page, page_size)
        if err:
            return err
        cat = self.CATEGORIES.get(str(category).lower(), category) if category else ""
        if cat and str(cat) not in {str(v) for v in self.CATEGORIES.values()}:
            return {"error": f"category must be one of {sorted(self.CATEGORIES)} or "
                             f"{sorted(self.CATEGORIES.values())}, got {category!r}"}
        params = {k: v for k, v in {"CategoryId": cat, "DateStart": date_from, "DateEnd": date_to,
                                    "Number": number.strip(), "AllText": query.strip()}.items() if v}
        total_box = {}

        def fetch(p):
            q = dict(params)
            if p > 0:
                q["page"] = p + 1
            raw, err = self._get(f"{self.BASE}{urllib.parse.quote(self.LIST_PATH)}"
                                 + ("?" + urllib.parse.urlencode(q) if q else ""))
            if err:
                return err
            r = self._parse_list(raw)
            if "error" in r:
                return r
            total_box["total"] = r["total"]
            if not r["items"] and r["total"] > p * self.UP:
                return {"error": "hcoj.gov.ge list page: counter says %d matches but no rows parsed "
                                 "(ul.catalog-list missing) — site structure changed" % r["total"]}
            return r["items"]

        rows = self._window(fetch, self.UP, (page - 1) * page_size, page_size)
        if isinstance(rows, dict):
            return rows
        return {"total": total_box.get("total"), "page": page, "page_size": page_size, "items": rows,
                "complete": True, "truncated": False,
                "total_note": "exact — 'ნაპოვნია M' reported by the site",
                "currency_note": "register last updated 2023-06; site runs in test mode"}

    def get_decision(self, id_or_url, with_text: bool = False) -> dict:
        """id = upload path from search(), e.g. '2023/6/62-23.pdf', or the full PDF URL.
        Verifies the PDF exists; text is None (PDF) unless with_text=True (pdf_text.py).
        Title/date/number are in the search() row — the site has no per-act page."""
        s = urllib.parse.unquote(str(id_or_url).strip())
        if s.startswith("nofile:"):
            return {"error": "this register row has no attached file on hcoj.gov.ge (id "
                             f"{s!r}); its metadata is in the search() row only"}
        path = s.split("/Uploads/", 1)[-1] if "/Uploads/" in s else s.lstrip("/")
        if not re.fullmatch(r"[^\s?#]+\.(?:pdf|docx?|PDF)", path) or ".." in path:
            return {"error": f"unrecognised HCOJ id/url {s!r}; expected an upload path like "
                             f"'2023/6/62-23.pdf' (from search())"}
        pdf = self.BASE + "/Uploads/" + urllib.parse.quote(path)
        miss = self._probe(pdf)
        if miss:
            if miss.get("not_found"):
                return {"error": f"decision {s} not found"}
            return miss
        out = self._item(id=path, title="", url=pdf, pdf_url=pdf, doc_type="council_act",
                         text=None, attachments=[{"name": path.rsplit("/", 1)[-1], "url": pdf}])
        out["note"] = "metadata (title/date/number/category) comes from search(); the site has no per-act page"
        if with_text:
            out.update(self._pdf_text(pdf))
        return out


# ══════════════════════════════════════════════════════════════
#  7. Civil Service Bureau
# ══════════════════════════════════════════════════════════════

def _check_date(value: str, name: str) -> Optional[str]:
    """Return an error message if value is non-empty and not a real YYYY-MM-DD date."""
    if not value:
        return None
    if not _ISO.match(value):
        return f"{name} must be YYYY-MM-DD, got {value!r}"
    y, m, d = (int(x) for x in value.split("-"))
    if not (1 <= m <= 12 and 1 <= d <= 31):
        return f"{name} is not a valid date: {value!r}"
    return None


class CivilServiceBureauAPI(_AgencyBase):
    """SSIP Civil Service Bureau - resource library (csb.gov.ge).

    The site is an Umbraco CMS. The "Resources" page loads the whole library with ONE
    anonymous GET, ``/umbraco/api/fileattachment/getdocuments?language=ka`` (JSON
    ``{topics, categories, resources}``; ~494 rows, 2019-2025) and paginates/filters
    client-side in JS - so this wrapper does the same: fetch once (cached per instance),
    filter locally, newest first. ``total`` is therefore the real total of the
    filtered library.

    Content is guidance/reports/manuals/government decrees about the civil service -
    NOT adjudicated decisions or legal opinions on individual cases. The 'legal_acts'
    category republishes government resolutions that Matsne holds authoritatively -
    prefer matsne_* for those.

    Transport: plain HTTP only (port 443 refuses connections); no robots.txt (404);
    no CAPTCHA; no cookies needed.
    """

    BASE = "http://csb.gov.ge"
    BODY = "სსიპ საჯარო სამსახურის ბიურო"
    KIND = "administrative_body"
    BINDING = "guidance / informational material; not binding case law"
    LIST_PATH = "/umbraco/api/fileattachment/getdocuments?language=ka"
    EXTRA_HEADERS = {"Accept": "application/json, text/javascript, */*; q=0.01",
                     "X-Requested-With": "XMLHttpRequest"}

    CATEGORIES = {
        "reports": "ანგარიშები",
        "guides": "სახელმძღვანელოები",
        "legal_acts": "სამართლებრივი აქტები",
        "studies": "კვლევები",
        "events": "ღონისძიებები",
        "public_sector_jobs": "დასაქმება საჯარო სექტორში",
        "statements": "განცხადება",
        "trainings": "ტრენინგები",
    }

    def __init__(self, rate_limit: float = 0.6):
        super().__init__(rate_limit)
        self._lib: Optional[dict] = None

    # -- parsing (offline-testable) ---------------------------------
    def _parse_list(self, raw: str) -> dict:
        """Raw JSON text -> {'items': [...], 'categories': [...], 'topics': [...]}.
        Raises ValueError('structure changed: ...') when the shape is wrong."""
        try:
            d = json.loads(raw)
        except (ValueError, TypeError) as e:
            raise ValueError(f"structure changed: not JSON ({e})")
        if not isinstance(d, dict) or not isinstance(d.get("resources"), list):
            raise ValueError("structure changed: no 'resources' list in getdocuments response")
        items = []
        for r in d["resources"]:
            if not isinstance(r, dict) or "id" not in r or "title" not in r:
                raise ValueError("structure changed: resource row without id/title")
            url = (r.get("url") or "").strip()
            ext = (r.get("extension") or "").lstrip(".").lower()
            created = _norm_date(r.get("createDate") or "")
            items.append(self._item(
                id=str(r["id"]), title=_clean(r.get("title") or ""), date=created,
                number="", url=url, pdf_url=url if ext == "pdf" else None,
                doc_type=r.get("category") or "",
                topic=r.get("topic") or "", extension=ext,
                description=_clean(r.get("description") or ""),
            ))
        if items and not any(i["date"] for i in items):
            raise ValueError("structure changed: no createDate values")
        items.sort(key=lambda i: (i["date"], int(i["id"]) if i["id"].isdigit() else 0),
                   reverse=True)
        return {"items": items,
                "categories": [c.get("name") for c in d.get("categories") or []],
                "topics": [t.get("name") for t in d.get("topics") or []]}

    # -- network ----------------------------------------------------
    def _library(self) -> dict:
        if self._lib is None:
            raw = self._fetch(self.BASE + self.LIST_PATH)
            if raw.startswith("ERROR:"):
                raise RuntimeError(f"csb.gov.ge request failed: {raw[6:].strip()}")
            self._lib = self._parse_list(raw)
        return self._lib

    def search(self, query: str = "", page: int = 1, page_size: int = 20,
               date_from: str = "", date_to: str = "",
               category: Optional[str] = None, topic: str = "") -> dict:
        """
        Library documents, newest first.

        Args:
            query: substring (case-insensitive) matched in title + description
            page / page_size: 1-indexed paging (page_size <= 100)
            date_from / date_to: 'YYYY-MM-DD' (upload date on the site)
            category: key of self.CATEGORIES or the Georgian category name
            topic: exact Georgian topic name
        Returns: {"total", "page", "page_size", "items", "complete": True, "truncated": False}
        """
        for v, n in ((date_from, "date_from"), (date_to, "date_to")):
            err = _check_date(v, n)
            if err:
                return {"error": err}
        cat_name = self.CATEGORIES.get(category, category) if category else None
        try:
            page = max(1, int(page))
            size = max(1, min(int(page_size), 100))
        except (TypeError, ValueError):
            return {"error": "page and page_size must be integers"}
        try:
            lib = self._library()
        except (RuntimeError, ValueError) as e:
            return {"error": str(e)}
        if cat_name and cat_name not in lib["categories"]:
            return {"error": f"unknown category {category!r}; use one of "
                             f"{list(self.CATEGORIES)} / {lib['categories']}"}
        q = (query or "").casefold().strip()
        rows = []
        for it in lib["items"]:
            if cat_name and it["doc_type"] != cat_name:
                continue
            if topic and it["topic"] != topic:
                continue
            if date_from and it["date"] < date_from:
                continue
            if date_to and it["date"] > date_to:
                continue
            if q and q not in (it["title"] + " " + it["description"]).casefold():
                continue
            rows.append(it)
        start = (page - 1) * size
        return {"total": len(rows), "page": page, "page_size": size,
                "items": rows[start:start + size], "complete": True, "truncated": False,
                "source_total": len(lib["items"]),
                "note": "document library, not case decisions; fetched over plain HTTP"}

    def get_decision(self, id_or_url: str) -> dict:
        """One library document by id or by its /media/ URL. PDFs are not text-extracted
        here (text=None) - pass pdf_url to pdf_text for the full text."""
        s = str(id_or_url or "").strip()
        if not s:
            return {"error": "empty id"}
        try:
            lib = self._library()
        except (RuntimeError, ValueError) as e:
            return {"error": str(e)}
        for it in lib["items"]:
            if s == it["id"] or (s.startswith("http") and s.rstrip("/") == it["url"].rstrip("/")):
                out = dict(it)
                out["text"] = None
                out["attachments"] = [{"url": it["url"], "type": it["extension"]}] if it["url"] else []
                return out
        return {"error": f"document {s} not found"}


# ==============================================================
#  live test

# ══════════════════════════════════════════════════════════════
#  live test
# ══════════════════════════════════════════════════════════════

def _live_test():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ok_all = True

    def check(label, cond, detail=""):
        nonlocal ok_all
        ok_all &= bool(cond)
        print(f"  {'✓' if cond else '✗'} {label}" + (f"  [{detail}]" if detail else ""))

    def dates_desc(items):
        ds = [i["date"] for i in items if i["date"]]
        return ds == sorted(ds, reverse=True)

    def common(name, api, query, date_from, date_to, bad_id, **kw):
        print(f"\n== {name}")
        r = api.search(page_size=5, **kw)
        check("search() no query", "items" in r and r["items"], f"total={r.get('total')} newest={r['items'][0]['date'] if r.get('items') else None}")
        if "items" not in r:
            print("   ", r); return None
        check("newest-first dates", dates_desc(r["items"]))
        check("items have title+url", all(i["title"] and i["url"] for i in r["items"]))
        r1 = api.search(page=1, page_size=5, **kw)
        r2 = api.search(page=2, page_size=5, **kw)
        check("page 2 differs from page 1", r2.get("items") and r2["items"][0]["id"] != r1["items"][0]["id"]
              and not ({i["id"] for i in r1["items"]} & {i["id"] for i in r2["items"]}))
        q = api.search(query=query, page_size=5, **kw)
        check(f"search(query={query!r})", q.get("items") and q["total"] is not None and q["total"] <= (r["total"] or 10**9),
              f"total={q.get('total')}")
        d = api.search(page_size=50, date_from=date_from, date_to=date_to, **kw)
        inside = d.get("items") and all((not i["date"]) or (date_from <= i["date"] <= date_to) for i in d["items"])
        check(f"date filter {date_from}..{date_to}", "items" in d and (d["total"] == 0 or inside) and d["total"] is not None,
              f"total={d.get('total')} first={d['items'][0]['date'] if d.get('items') else None}")
        bd = api.search(date_from="2025-13-01", **kw)
        check("bad date → error", "error" in bd)
        bp = api.search(page=0, **kw)
        check("bad page → error", "error" in bp)
        det = api.get_decision(r["items"][0]["id"])
        check("get_decision(valid)", "error" not in det and det.get("id") is not None,
              f"text={'yes' if det.get('text') else None} pdf={'yes' if det.get('pdf_url') else None} "
              f"atts={len(det.get('attachments') or [])}")
        nf = api.get_decision(bad_id)
        check("get_decision(bad id) → error", "error" in nf, nf.get("error", "")[:80])
        return r, det

    c = ComComAPI()
    out = common("ComCom decisions", c, "ლიცენზია", "2025-01-01", "2025-01-31", "solutions/no-such-act-0000",
                 )
    r, det = out
    check("ComCom get_decision has text", det.get("text") and len(det["text"]) > 100, f"{len(det.get('text') or '')} chars")
    check("ComCom total ≈ 18.7k", (r["total"] or 0) > 18000, str(r["total"]))
    x = c.search(section="resolutions", page_size=3)
    check("ComCom resolutions section", x.get("items") and x["total"] and x["total"] < 400, f"total={x.get('total')}")
    x = c.search(number="გ-25-11 / 56")
    check("ComCom number filter", x.get("total") == 1 and x["items"][0]["number"] == "გ-25-11 / 56", str(x.get("total")))
    x = c.search(full_text="ნუმერაცია", page_size=3)
    check("ComCom full_text filter", x.get("total") and x["total"] > 100, str(x.get("total")))
    check("ComCom bad section → error", "error" in c.search(section="x"))

    n = NbgLegalActsAPI()
    r, det = common("NBG legal acts", n, "სესხ", "2025-01-01", "2025-12-31", "99999999")
    x = n.search(category="string", page_size=3)
    check("NBG category filter", x.get("total") and x["total"] < r["total"], f"total={x.get('total')}")
    check("NBG categories()", "items" in n.categories() and len(n.categories()["items"]) > 5)

    s = NbgSanctionsAPI()
    r, det = common("NBG AML/CFT sanctions", s, "ბანკ", "2025-01-01", "2025-12-31", "no-such-sanction-slug")
    check("NBG sanctions detail has text", bool(det.get("text")), f"{len(det.get('text') or '')} chars")
    x = s.search(year="2025", page_size=3)
    check("NBG sanctions year filter", x.get("total") and all(i["date"].startswith("2025") for i in x["items"]), f"total={x.get('total')}")
    x = s.search(date_from="2025-03-01", date_to="2025-03-31", page_size=50)
    check("NBG sanctions date range complete", x.get("complete") and not x.get("truncated"), f"total={x.get('total')}")

    m = NbgSupervisoryMeasuresAPI()
    r, det = common("NBG supervisory measures", m, "თიბისი", "2025-01-01", "2025-12-31",
                    "https://nbg.gov.ge/fm/no-such.pdf")
    x = m.search(area="consumer", page_size=3)
    check("NBG measures area filter", x.get("total") and all(i["area"] == "consumer" for i in x["items"]), f"total={x.get('total')}")
    check("NBG measures bad area → error", "error" in m.search(area="zzz"))

    g = GnercAPI()
    r, det = common("GNERC", g, "ტარიფ", "2026-07-31", "2026-07-31", "gadawyvetilebebi/2026/9999-9999")
    check("GNERC total ≈ 8.1k", (r["total"] or 0) > 8000, str(r["total"]))
    check("GNERC day filter sets date", all(i["date"] == "2026-07-31" for i in g.search(date_from="2026-07-31", date_to="2026-07-31")["items"]))
    x = g.search(date_from="2026-01-01", date_to="2026-03-15")
    check("GNERC unsupported range → error", "error" in x)
    x = g.search(number="67/44")
    check("GNERC number filter", x.get("total") == 1, str(x.get("total")))
    check("GNERC sector filter", g.search(sector="water", page_size=3).get("total", 0) > 10)
    check("GNERC get_decision metadata", det.get("title") and det.get("year") == 2026, det.get("title", "")[:50])

    h = HcojAPI()
    r, det = common("HCOJ council acts", h, "გათავისუფლ", "2023-01-01", "2023-03-31", "2023/6/no-such-file.pdf")
    check("HCOJ total 4494", r["total"] == 4494, str(r["total"]))
    x = h.search(category="recommendation", page_size=3)
    check("HCOJ category filter", x.get("total") == 9 and all(i["doc_type"] == "რეკომენდაცია" for i in x["items"]), str(x.get("total")))
    x = h.search(number="1/62", page_size=3)
    check("HCOJ number filter", x.get("total") and all(i["number"] == "1/62" for i in x["items"]), str(x.get("total")))
    x = h.search(page=899, page_size=5)
    check("HCOJ last page parses (undated rows ok)", x.get("items"), f"n={len(x.get('items') or [])}")
    x = h.search(page=1, page_size=12)
    check("HCOJ page_size 12 spans 3 upstream pages", x.get("items") and len(x["items"]) == 12 and len({i["id"] for i in x["items"]}) == 12)

    print("\nALL PASSED" if ok_all else "\nSOME CHECKS FAILED")
    return ok_all


def _live_test_csb():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ok = fail = 0

    def check(name, cond, extra=""):
        nonlocal ok, fail
        if cond:
            ok += 1
        else:
            fail += 1
        print(("\u2713 " if cond else "\u2717 ") + name + (f"  {extra}" if extra else ""))

    print("\n== Civil Service Bureau library")
    api = CivilServiceBureauAPI()
    r = api.search()
    check("search no query", r.get("total", 0) > 400 and r["items"],
          f"total={r.get('total')} newest={r['items'][0]['date'] if r.get('items') else None}")
    kw = "ბიუჯეტ"
    r1 = api.search(kw, page_size=5)
    check("search with query",
          0 < r1["total"] < r["total"] and all(kw in (i["title"] + i["description"]).casefold() for i in r1["items"]),
          f"total={r1['total']}")
    rc = api.search(category="legal_acts", page_size=5)
    check("category filter", rc["total"] > 30 and all(i["doc_type"] == api.CATEGORIES["legal_acts"] for i in rc["items"]),
          f"total={rc['total']}")
    rd = api.search(date_from="2020-04-01", date_to="2020-04-30", page_size=100)
    check("date filter", 0 < rd["total"] < r["total"] and all("2020-04-01" <= i["date"] <= "2020-04-30" for i in rd["items"]),
          f"total={rd['total']}")
    p1 = api.search(page=1, page_size=10)
    p2 = api.search(page=2, page_size=10)
    check("page 2 differs from page 1", p1["items"][0]["id"] != p2["items"][0]["id"])
    check("bad date rejected", "error" in api.search(date_from="2020/01/01") and "error" in api.search(date_to="2020-13-45"))
    check("bad category rejected", "error" in api.search(category="nope"))
    d = api.get_decision(p1["items"][0]["id"])
    check("get_decision by id", bool(d.get("title")) and bool(d.get("attachments")), d.get("title", "")[:50])
    d2 = api.get_decision(p1["items"][0]["url"])
    check("get_decision by url", d2.get("id") == d.get("id"))
    check("get_decision bad id", "not found" in api.get_decision("999999999").get("error", ""))
    print(f"\n{ok} passed, {fail} failed")
    return fail


if __name__ == "__main__":
    ok_a = _live_test()
    fails_b = _live_test_csb()
    sys.exit(0 if ok_a and not fails_b else 1)
