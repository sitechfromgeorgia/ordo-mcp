#!/usr/bin/env python3
"""
reportal_api.py — reportal.ge, SARAS's reporting portal (anonymous content only)
================================================================================
reportal.ge is where Georgian enterprises file their financial / management statements with
SARAS (ბუღალტრული აღრიცხვის, ანგარიშგებისა და აუდიტის ზედამხედველობის სამსახური). The REPORT
FILES themselves need a reportal.ge login (or a one-time SMS code) and are NOT wrapped. Everything
the site serves anonymously is:

  * sanction_orders / sanction_order — SARAS's published orders (deficiency notice, warning, fine,
    double fine, five-fold fine) against enterprises that did not file / filed defectively, with
    the order PDF (text) parsed into fields
  * search_entities / suggest       — the register of reporting entities (name / ID code, legal form,
    size category, NACE section, filing year, securities issuer)
  * entity                          — filing years, the audit (key audit partner, audit firm) and the
    group structure (parent / subsidiaries, shares) per year
  * profile                         — SARAS's registry snapshot of an entity (slow upstream)
  * pie_list / pie_types            — the official list of public-interest entities (სდპ)
  * disclosure_stats                — filers and published reports per year and category
  * filters                         — the live option lists of the search forms
  * size_category                   — the size category (I–IV) computed from the LIVE Law on
    Accounting, Reporting and Auditing (matsne 3311504, art. 2(1)(ტ)–(ქ), art. 3(11)–(15)); no
    threshold is stored here
  * news / news_item / site_search / documents — news, static pages, the site search, standards,
    filing rules, form templates and the video blog

Not wrapped (access controls): report files (login / SMS code `/ka/Reports/RequestCode`,
`/ka/Reports/DownloadReport`), the "current / other information" tab (`GetNbgProfile`, login),
rms.reportal.ge (filers' system, login), sign-up / login (CAPTCHA).

robots.txt: none (HTTP 404). Pacing 1 s between requests; no bulk helpers.
Stdlib only (pdf_text is imported lazily for the order PDFs).
"""

import html as _html
import json
import math
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

from registries_api import WARNING, NAME_MATCH_WARNING, _RegistryBase, _ident, _text

BASE = "https://reportal.ge"
RMS = "https://rms.reportal.ge/"
LAW_DOC_ID = 3311504            # „ბუღალტრული აღრიცხვის, ანგარიშგებისა და აუდიტის შესახებ“ კანონი
CALCULATOR_URL = f"{BASE}/ka/Calculator"

ORDER_NOTE = ("A published order is a snapshot: it may have been appealed (to the SARAS Council or "
              "Tbilisi City Court), annulled, or the fine paid since. The list shows publication and "
              "deemed service (publication + 10 calendar days, as the page states), not the current "
              "status. Cite the order PDF, not this summary.")

SITE_NOTE = ("Source: reportal.ge (SARAS). Informational content; legal force lies only with the "
             "law and SARAS's own acts.")

SIZE_WARNING = {
    "ka": ("ყურადღება: ზომითი კატეგორია გამოთვლილია „ბუღალტრული აღრიცხვის, ანგარიშგებისა და აუდიტის "
           "შესახებ“ კანონის მოქმედი ტექსტიდან (მატსნე), თქვენ მიერ მოცემული მაჩვენებლებით. ეს არ არის "
           "SARAS-ის გადაწყვეტილება: შეამოწმეთ ციტირებული ნორმა, მაჩვენებლების განმარტება (მაგ., "
           "„შემოსავალი“ – მუხლი 2(1)(ღ)) და ორი უწყვეტი პერიოდის წესი (მუხლი 3(11)–(12))."),
    "en": ("WARNING: the size category is computed from the live text of the Law on Accounting, "
           "Reporting and Auditing (matsne) and the figures you supplied. It is not a SARAS decision: "
           "check the quoted norm, the definitions of the figures (e.g. 'revenue', art. 2(1)(ღ)) and "
           "the two-consecutive-periods rule (art. 3(11)–(12))."),
    "agent_instruction": ("Relay this warning; quote the norm returned in `norms`; never present the "
                          "category as final when status is needs_input or not_computed."),
}

SANCTION_TYPES = {          # key → (actionTypeId, label as the site prints it)
    "deficiency": (100, "ხარვეზი"),
    "warning": (200, "გაფრთხილება"),
    "fine": (300, "ჯარიმა"),
    "double_fine": (400, "ორმაგი ჯარიმა"),
    "fivefold_fine": (600, "ხუთმაგი ჯარიმა"),   # works but is missing from the site's dropdown
}
_SANCTION_BY_LABEL = {label: (key, code) for key, (code, label) in SANCTION_TYPES.items()}

CATEGORIES = {              # key → catgoryId of /ka/Reports/List
    "I": "10", "II": "20", "III": "30", "IV": "40", "pie": "50",
    "group_I": "60", "group_II": "70", "group_III": "80", "group_IV": "90",
}
LEGAL_FORMS = {             # key → legalFormId
    "individual_entrepreneur": "01", "general_partnership": "02", "cooperative": "03", "llc": "04",
    "jsc": "05", "limited_partnership": "06", "non_commercial": "07", "lepl": "10",
    "foreign_branch": "26",
}
PIE_TYPES = {"insurer": 1, "pension_scheme_founder": 2, "listed": 3, "commercial_bank": 4,
             "credit_union": 5, "microfinance": 6, "designated_by_saras": 7, "investment_fund": 8,
             "microbank": 9}
DOC_SECTIONS = {
    "standards": f"{BASE}/ka/page/standards",
    "about": f"{BASE}/ka/page/portalis-shesaxeb",
    "auditors": f"{BASE}/ka/page/auditorebi-firmebi",
    "contacts": f"{BASE}/ka/page/contacts",
    "management_report": f"{BASE}/ka/page/mmartvelobis-angarishgeba",
    "calculator": CALCULATOR_URL,
    "filing": RMS,
    "videos": f"{BASE}/ka/VideoBlog",
}

_MONTHS = ("იანვარი", "თებერვალი", "მარტი", "აპრილი", "მაისი", "ივნისი", "ივლისი", "აგვისტო",
           "სექტემბერი", "ოქტომბერი", "ნოემბერი", "დეკემბერი")
_ORDER_STAMP = re.compile(r"(?m)^\s*(\d{1,2})\s+(" + "|".join(_MONTHS) + r")\s+(\d{4})\s*\n\s*N\s?(\d+)\s*$")

PER_PAGE_LIST = 20
PER_PAGE_PIE = 10
PER_PAGE_NEWS = 9
PER_PAGE_SEARCH = 10


# ── small helpers ───────────────────────────────────────────────

def _iso(d: str) -> str:
    """'03.12.2026' → '2026-12-03' ('' stays '')."""
    m = re.fullmatch(r"\s*(\d{2})\.(\d{2})\.(\d{4})\s*", d or "")
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else (d or "").strip()


def _int(s) -> Optional[int]:
    digits = re.sub(r"[^\d]", "", _html.unescape(str(s or "")))
    return int(digits) if digits else None


def _cells(row: str) -> list[str]:
    return [_text(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]


def _rows(html: str) -> list[str]:
    body = html.split("<tbody", 1)[-1].split("</tbody>", 1)[0] if "<tbody" in html else ""
    return re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S)


def _blank(body: str) -> bool:
    """reportal answers 'no rows' / 'page past the end' with CRLFs only (14 bytes)."""
    return not (body or "").strip()


def _kind(url: str) -> str:
    u = url.lower()
    if re.search(r"\.pdf($|\?)", u):
        return "pdf"
    if re.search(r"\.xlsx?($|\?)", u):
        return "xlsx"
    if re.search(r"\.docx?($|\?)", u):
        return "docx"
    if "youtube.com" in u or "facebook.com/plugins/video" in u or "/videos/" in u:
        return "video"
    if "matsne.gov.ge" in u:
        return "legal_act"
    if "showfiles" in u or "/content/files/" in u:
        return "file"
    return "page"


def _links(fragment: str, base: str) -> list[dict]:
    out, seen = [], set()
    for href, label in re.findall(r'<a\s[^>]*href="([^"#][^"]*)"[^>]*>(.*?)</a>', fragment, re.S):
        href = _html.unescape(href).strip()
        if href.startswith(("javascript:", "mailto:", "tel:")):
            continue
        url = urllib.parse.urljoin(base, href)
        if url in seen:
            continue
        seen.add(url)
        out.append({"title": _text(label), "url": url, "kind": _kind(url)})
    return out


def _content(html: str) -> str:
    """The page's own content: after the inner heading / breadcrumbs, before the footer."""
    html = re.sub(r"<(script|style|svg)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    html = re.sub(r"<!--.*?-->", " ", html, flags=re.S)
    start = 0
    for marker in ('class="inner-heading"', 'id="main-content"', "<main"):
        i = html.find(marker)
        if i >= 0:
            start = i
            break
    end = html.find("<footer", start)
    return html[start:end if end > 0 else len(html)]


def _page_numbers(html: str, pattern: str) -> list[int]:
    return [int(n) for n in re.findall(pattern, html)]


# ── order PDF text → fields ─────────────────────────────────────

def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def parse_order_text(text: str) -> dict:
    """
    Fields of a SARAS order (text extracted from its PDF). Nothing is guessed: a field the text
    does not state is None. Returns order_date (ISO), order_number, title, sanction, id_code,
    report_year, category, fine_gel, treasury_code, legal_basis, operative (numbered items),
    deadline_clauses, appeal, signed_by, signed_by_title.
    """
    out = {"order_date": None, "order_number": None, "title": None, "sanction": None, "id_code": None,
           "report_year": None, "category": None, "fine_gel": None, "treasury_code": None,
           "legal_basis": None, "operative": [], "deadline_clauses": [], "appeal": None,
           "signed_by": None, "signed_by_title": None}
    if not text:
        return out
    stamp = _ORDER_STAMP.search(text)
    if stamp:
        out["order_date"] = (f"{stamp.group(3)}-{_MONTHS.index(stamp.group(2)) + 1:02d}-"
                             f"{int(stamp.group(1)):02d}")
        out["order_number"] = "N" + stamp.group(4)
    body = _ORDER_STAMP.sub("\n", text)               # the stamp is a page header/footer
    m = re.search(r"ბრძანება\s*\n(.+?შესახებ)", body, re.S)
    if m:
        out["title"] = _squash(m.group(1))
    title = out["title"] or ""
    for needle, key in (("ხუთმაგ", "fivefold_fine"), ("გაორმაგ", "double_fine"), ("ორმაგ", "double_fine"),
                        ("ჯარიმ", "fine"), ("გაფრთხილ", "warning"), ("ხარვეზ", "deficiency")):
        if needle in title:
            out["sanction"] = key
            break
    m = re.search(r"ს/ნ\s*[-–]\s*(\d{9}|\d{11})", body)
    out["id_code"] = m.group(1) if m else None
    m = re.search(r"(\d{4})\s+წლის\s+საანგარიშგებო\s+პერიოდ", body)
    out["report_year"] = int(m.group(1)) if m else None
    m = re.search(r"((?:I{1,3}|IV|პირველი|მეორე|მესამე|მეოთხე|მე-\d)\s*კატეგორიის\s+საწარმო)", body)
    out["category"] = _squash(m.group(1)) if m else None
    m = re.search(r"ჯარიმა\s+(\d[\d\s]*)\s*\([^)]*\)\s*ლარის\s+ოდენობით", body)
    out["fine_gel"] = int(re.sub(r"\D", "", m.group(1))) if m else None
    m = re.search(r"სახაზინო\s+კოდზე\s*[-–]?\s*(\d+)", body)
    out["treasury_code"] = m.group(1) if m else None

    i = body.find("ვბრძანებ:")
    if i < 0:
        return out
    pre = body[:i]
    j = max(pre.rfind(".\n"), pre.rfind(".“\n"), pre.rfind(".\"\n"))
    out["legal_basis"] = _squash(pre[j + 1:])[-1500:] or None
    ops = body[i + len("ვბრძანებ:"):]
    sig = ops.find("სამსახურის უფროსი")
    if sig >= 0:
        before = ops[:sig].rstrip("\n").rsplit("\n", 1)
        if len(before) == 2:
            out["signed_by"] = _squash(before[1]) or None
            ops = before[0]
        out["signed_by_title"] = "სამსახურის უფროსი"
    items = [_squash(x) for x in re.split(r"\n(?=\d+\.\s)", "\n" + ops.strip()) if _squash(x)]
    out["operative"] = items
    for n, item in enumerate(items, 1):
        if "გასაჩივრ" in item:
            out["appeal"] = item
        for sent in re.split(r"(?<=[;.])\s+", item):
            if "ვადაში" in sent or re.search(r"\d+\s+სამუშაო\s+დღე", sent):
                out["deadline_clauses"].append({"item": n, "text": sent})
    return out


# ── size category: law text → criteria ──────────────────────────

_CAT_POINTS = (("IV", "ტ"), ("III", "უ"), ("II", "ფ"), ("I", "ქ"))
_RANK = {"IV": 1, "III": 2, "II": 3, "I": 4}
_CRIT = (("ა", "total_assets"), ("ბ", "revenue"), ("გ", "employees"))
_NUM_WORDS = {"ორ": 2, "ორი": 2, "სამ": 3, "სამი": 3, "ერთ": 1, "ერთი": 1}


def _money(s: str) -> Optional[float]:
    m = re.search(r"(\d[\d\s.,]*)\s*(მილიარდ|მილიონ|ათას)?\s*ლარ", s)
    if not m:
        return None
    num = float(re.sub(r"[\s,]", "", m.group(1)).rstrip(".") or "nan")
    mult = {"მილიარდ": 1e9, "მილიონ": 1e6, "ათას": 1e3}.get(m.group(2) or "", 1)
    return num * mult


def parse_size_criteria(article_text: str) -> dict:
    """
    Art. 2(1)(ტ)–(ქ) → {"categories": {"IV": {...}, ...}, "min_met": 2} or {"error": ...}.
    Each category: {total_assets, revenue, employees: (op, value)} with op "le" (არ აღემატება) or
    "gt" (აღემატება), plus `quote`. Sanity-checked (thresholds rise IV < III < II, and category I
    uses II's thresholds with "gt"); any mismatch is an error, never a guess.
    """
    lines = [l.strip() for l in (article_text or "").split("\n")]
    cats, min_met = {}, None
    for cat, letter in _CAT_POINTS:
        head = next((l for l in lines if l.startswith(f"{letter})") and "კატეგორიის საწარმო" in l), None)
        if not head:
            return {"error": f"sub-point „{letter}“ ({cat} category) not found in art. 2"}
        m = re.search(r"სულ\s+მცირე\s+(\S+)\s+კრიტერიუმ", head)
        n = _NUM_WORDS.get(m.group(1)) if m else None
        if n is None:
            return {"error": f"sub-point „{letter}“: 'at least N criteria' not recognised"}
        if min_met not in (None, n):
            return {"error": "the categories require different numbers of criteria"}
        min_met = n
        entry, quote = {}, [head]
        for sub, key in _CRIT:
            line = next((l for l in lines if l.startswith(f"{letter}.{sub})")), None)
            if not line:
                return {"error": f"sub-point „{letter}.{sub}“ not found"}
            quote.append(line)
            op = "le" if "არ აღემატება" in line else ("gt" if "აღემატება" in line else None)
            if key == "employees":
                vm = re.search(r"(\d+)\s*-?ს\b", line) or re.search(r"რაოდენობა\s+(\d+)", line)
                val = float(vm.group(1)) if vm else None
            else:
                val = _money(line)
            if op is None or val is None:
                return {"error": f"sub-point „{letter}.{sub}“ did not parse: {line[:120]}"}
            entry[key] = (op, val)
        entry["quote"] = "\n".join(quote)
        cats[cat] = entry
    for key in ("total_assets", "revenue", "employees"):
        iv, iii, ii, i = (cats[c][key] for c in ("IV", "III", "II", "I"))
        if not (iv[0] == iii[0] == ii[0] == "le" and i[0] == "gt"):
            return {"error": f"unexpected comparison words for {key}"}
        if not (iv[1] < iii[1] < ii[1] and i[1] == ii[1]):
            return {"error": f"thresholds for {key} are not increasing / category I does not mirror II"}
    return {"categories": cats, "min_met": min_met}


def _meets(fig: dict, crit: dict, n: int) -> tuple[bool, dict]:
    detail = {}
    for key in ("total_assets", "revenue", "employees"):
        op, val = crit[key]
        detail[key] = {"value": fig[key], "threshold": val, "op": op,
                       "met": fig[key] <= val if op == "le" else fig[key] > val}
    return sum(d["met"] for d in detail.values()) >= n, detail


def classify(fig: dict, criteria: dict) -> tuple[str, dict]:
    """Category for one period's figures (law order: IV, then III, then II, else I)."""
    cats, n = criteria["categories"], criteria["min_met"]
    evaluation = {}
    for cat in ("IV", "III", "II", "I"):
        ok, detail = _meets(fig, cats[cat], n)
        evaluation[cat] = {"criteria_met": ok, "detail": detail}
        if ok:
            return cat, evaluation
    return "", evaluation


# ══════════════════════════════════════════════════════════════
#  reportal.ge
# ══════════════════════════════════════════════════════════════

class ReportalAPI(_RegistryBase):
    """SARAS reporting portal reportal.ge — anonymous registers, orders, statistics, pages."""

    BASE = BASE
    BODY = "ბუღალტრული აღრიცხვის, ანგარიშგებისა და აუდიტის ზედამხედველობის სამსახური (SARAS) — reportal.ge"
    KIND = "public_register"
    PROFILE_TIMEOUT = 20
    TTL = 6 * 3600

    def __init__(self, rate_limit: float = 1.0, matsne=None):
        super().__init__(rate_limit)
        self._matsne = matsne
        self._cache = {}
        self._law = {}

    # ── transport ──────────────────────────────────────────────

    def _http(self, url: str, method: str = "GET", payload=None, timeout: int = 60,
              binary: bool = False, retries: int = 1) -> dict:
        """→ {"status", "body", "headers"} or {"error", "error_code", "status"}."""
        if not url.startswith("http"):
            url = self.BASE + url
        hdrs = {"User-Agent": self.UA, "Accept-Language": "ka,en;q=0.9",
                "Accept": "application/json, text/html;q=0.9, */*;q=0.8"}
        if self._cookies:
            hdrs["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            hdrs["Content-Type"] = "application/json; charset=utf-8"
        for attempt in range(retries + 1):
            self._wait_rate_limit()
            try:
                req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    for h in resp.headers.get_all("Set-Cookie") or []:
                        m = re.match(r"([^=]+)=([^;]+)", h.strip())
                        if m:
                            self._cookies[m.group(1)] = m.group(2)
                    raw = resp.read()
                    return {"status": resp.status, "headers": dict(resp.headers.items()),
                            "body": raw if binary else raw.decode("utf-8", "replace")}
            except urllib.error.HTTPError as e:
                if attempt < retries and e.code in (502, 503, 504, 429):
                    time.sleep(1.5)
                    continue
                code = "not_found" if e.code == 404 else "http_error"
                return {"error": f"reportal.ge answered HTTP {e.code}", "error_code": code, "status": e.code}
            except (socket.timeout, TimeoutError) as e:
                return {"error": f"reportal.ge did not answer within {timeout} s ({e})",
                        "error_code": "timeout", "status": None}
            except urllib.error.URLError as e:
                if isinstance(e.reason, (socket.timeout, TimeoutError)):
                    return {"error": f"reportal.ge did not answer within {timeout} s",
                            "error_code": "timeout", "status": None}
                if attempt < retries:
                    time.sleep(1.5)
                    continue
                return {"error": f"network error: {e.reason}", "error_code": "network_error", "status": None}
            except Exception as e:  # noqa: BLE001
                if attempt < retries:
                    time.sleep(1.5)
                    continue
                return {"error": f"{type(e).__name__}: {e}", "error_code": "network_error", "status": None}

    def _page(self, url: str, method="GET", payload=None, marker: str = "") -> tuple[str, Optional[dict]]:
        r = self._http(url, method, payload)
        if "error" in r:
            return "", self._fail(r["error"], r.get("error_code"))
        body = r["body"]
        if marker and marker not in body and not _blank(body):
            return "", self._fail(f"reportal.ge page has no '{marker}' (structure changed?)", "layout_changed")
        return body, None

    def _fail(self, msg: str, code: Optional[str] = None) -> dict:
        out = self._err(msg)
        if code:
            out["error_code"] = code
        return out

    def _cached(self, key, loader):
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < self.TTL:
            return hit[1]
        data = loader()
        if "error" not in data:
            self._cache[key] = (time.time(), data)
        return data

    def _note(self, **kw) -> dict:
        return {"source": self.BODY, **kw, "note": SITE_NOTE}

    # ── SARAS orders ───────────────────────────────────────────

    def sanction_orders(self, id_code: str = "", name: str = "", report_year: Optional[int] = None,
                        sanction: str = "", sanction_code: Optional[int] = None,
                        page: int = 1, page_size: int = 50) -> dict:
        """
        SARAS's published orders against reporting entities, newest first. Filters (all optional,
        none = the latest orders): id_code (9-digit company code or 11-digit personal number of an
        individual entrepreneur), name (substring), report_year, sanction (deficiency / warning /
        fine / double_fine / fivefold_fine) or a raw numeric sanction_code. page_size 10/20/50/100.
        Items: id_code, name, report_year, published_on, served_on (deemed service), sanction,
        sanction_key, order_id (for sanction_order), pdf_url, entity_url, org_id, match.
        """
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            return self._fail(f"page must be an integer >= 1, got {page!r}", "bad_input")
        if page_size not in (10, 20, 50, 100):
            return self._fail(f"page_size must be 10, 20, 50 or 100, got {page_size!r}", "bad_input")
        idc = ""
        if id_code:
            idc, kind = _ident(id_code)
            if not idc:
                return self._fail(kind, "bad_input")
        code = None
        if sanction:
            if sanction not in SANCTION_TYPES:
                return self._fail(f"sanction must be one of {sorted(SANCTION_TYPES)}, got {sanction!r}", "bad_input")
            code = SANCTION_TYPES[sanction][0]
        if sanction_code not in (None, 0, ""):
            if isinstance(sanction_code, bool) or not isinstance(sanction_code, int) or sanction_code < 1:
                return self._fail(f"sanction_code must be a positive integer, got {sanction_code!r}", "bad_input")
            if code is not None and code != sanction_code:
                return self._fail("give either sanction or sanction_code, not two different ones", "bad_input")
            code = sanction_code
        year = None
        if report_year not in (None, 0, ""):
            try:
                year = int(report_year)
            except (TypeError, ValueError):
                year = None
            if year is None or not 2000 <= year <= 2100:
                return self._fail(f"report_year must be a year such as 2024, got {report_year!r}", "bad_input")
        nm = (name or "").strip()
        params = {"searchName": nm, "searchCode": idc, "reportYear": year or "",
                  "actionTypeId": code or "", "pageNumber": page, "pageSize": page_size}
        url = f"{self.BASE}/ka/PublicInfo/PublicOrders?{urllib.parse.urlencode(params)}"
        html, err = self._page(url, marker="PublicOrders")
        if err:
            return err
        if "მოიძებნა" not in html:
            return self._fail("reportal.ge orders page has no result count (structure changed?)", "layout_changed")
        tm = re.search(r"მოიძებნა\s*:\s*([\d\s&#;nbsp,]+)", html)
        total = _int(tm.group(1)) if tm else None
        pm = re.search(r"Page\s+(\d+)\s+of\s+(\d+)", html)
        last = int(pm.group(2)) if pm else (math.ceil(total / page_size) if total else 0)
        items = []
        for row in _rows(html):
            c = _cells(row)
            oid = re.search(r"orderId=(\d+)", row)
            if len(c) == 1 and "არ მოიძებნა" in c[0]:       # "შედეგი არ მოიძებნა" = no result
                continue
            if len(c) < 7:
                return self._fail("reportal.ge order row did not parse (structure changed?)", "layout_changed")
            label = c[6]
            key, scode = _SANCTION_BY_LABEL.get(label, (None, None))
            items.append({"org_id": c[0], "id_code": c[1], "name": c[2],
                          "report_year": _int(c[3]), "published_on": _iso(c[4]), "served_on": _iso(c[5]),
                          "sanction": label, "sanction_key": key, "sanction_code": scode,
                          "order_id": int(oid.group(1)) if oid else None,
                          "pdf_url": f"{self.BASE}/ka/PublicInfo/DownloadPdf?orderId={oid.group(1)}" if oid else None,
                          "entity_url": f"{self.BASE}/ka/Reports/Report?q={c[1]}",
                          "match": "id_confirmed" if idc else "name_only"})
        if total and not items:
            if page > max(last, 1):
                return self._fail(f"page {page} is beyond the last page ({last})", "bad_input")
            return self._fail("reportal.ge reports orders but no rows parsed (structure changed?)", "layout_changed")
        return self._result(name_search=bool(nm and not idc), total=total, page=page, last_page=last,
                            per_page=page_size, items=items,
                            filters={"id_code": idc, "name": nm, "report_year": year, "sanction_code": code},
                            source_url=url, order_note=ORDER_NOTE)

    def sanction_order(self, order_id: int, max_chars: int = 20000) -> dict:
        """
        One SARAS order (PDF from /ka/PublicInfo/DownloadPdf?orderId=N) as text + parsed fields:
        order_date, order_number, title, sanction, id_code, report_year, category, fine_gel,
        treasury_code, legal_basis, operative items, deadline_clauses, appeal, signed_by.
        """
        if isinstance(order_id, bool) or not isinstance(order_id, int) or order_id < 1:
            return self._fail(f"order_id must be a positive integer (from sanction_orders), got {order_id!r}",
                              "bad_input")
        if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars < 0:
            return self._fail("max_chars must be an integer >= 0 (0 = whole text)", "bad_input")
        url = f"{self.BASE}/ka/PublicInfo/DownloadPdf?orderId={order_id}"
        r = self._http(url, binary=True)
        if "error" in r:
            if r.get("error_code") == "not_found":
                return self._fail(f"no order with order_id {order_id} (HTTP 404)", "not_found")
            return self._fail(r["error"], r.get("error_code"))
        raw = r["body"]
        if not raw.startswith(b"%PDF"):
            return self._fail("reportal.ge did not return a PDF for this order", "layout_changed")
        try:
            from pdf_text import extract_pdf_text
        except ImportError as e:
            return self._fail(f"PDF text extraction unavailable ({e}); open pdf_url directly", "dependency_missing")
        ext = extract_pdf_text(raw)
        if "error" in ext:
            return self._fail(f"PDF could not be read: {ext['error']}", "pdf_error")
        text = ext.get("text") or ""
        fields = parse_order_text(text)
        cd = r["headers"].get("Content-Disposition") or ""
        fn = re.search(r'filename="?([^";]+)', cd)
        out = {"order_id": order_id, "pdf_url": url, "filename": fn.group(1) if fn else None,
               **fields, "pages": ext.get("pages"),
               "unreadable": bool(ext.get("unreadable")), "scanned": bool(ext.get("scanned")),
               "text": text[:max_chars] if max_chars else text,
               "text_truncated": bool(max_chars and len(text) > max_chars),
               "authority_level": 1, "kind": "administrative_act",
               "binding": "SARAS individual administrative act; appealable (see `appeal`)"}
        return self._result(**out, order_note=ORDER_NOTE)

    # ── entity register ────────────────────────────────────────

    def suggest(self, query: str) -> dict:
        """Name / ID-code autocomplete of the entity register (>= 3 characters, at most 10 rows)."""
        q = (query or "").strip()
        if len(q) < 3:
            return self._fail("query must have at least 3 characters", "bad_input")
        r = self._http(f"{self.BASE}/ka/Reports/Search", "POST", {"q": q})
        if "error" in r:
            return self._fail(r["error"], r.get("error_code"))
        try:
            data = json.loads(r["body"])
        except json.JSONDecodeError:
            return self._fail("reportal.ge autocomplete did not return JSON", "layout_changed")
        if not isinstance(data, dict) or "data" not in data:
            return self._fail("reportal.ge autocomplete answer has no 'data'", "layout_changed")
        numeric = bool(re.fullmatch(r"\d{9}|\d{11}", q))
        items = [{"id_code": d.get("ID"), "name": d.get("Name"), "nbg_supervised": d.get("IsNBG"),
                  "entity_url": f"{self.BASE}/ka/Reports/Report?q={d.get('ID')}",
                  "match": "id_confirmed" if numeric and d.get("ID") == q else "name_only"}
                 for d in data["data"] or []]
        return self._result(name_search=not numeric, query=q, total=len(items), items=items,
                            capped=len(items) >= 10, source_url=f"{self.BASE}/ka/Reports")

    def search_entities(self, query: str = "", year: Optional[int] = None, category=None, legal_form=None,
                        nace=None, issuer: bool = False, page: int = 1) -> dict:
        """
        Register of reporting entities (server-side filters, 20 rows/page). query = name substring
        (>= 2 chars) or a 9 / 11-digit ID code; year = has a filing for that reporting year;
        category (I, II, III, IV, pie, group_I..group_IV) and nace (NACE section number 1–21, 1000 =
        no activity) need `year`; legal_form (llc, jsc, individual_entrepreneur, …); issuer=True =
        public securities issuers. A filter is required: query or issuer alone, otherwise at least
        two of year / category / legal_form / nace. Items: id_code, name, category (the CURRENT
        one), activity, legal_form, entity_url, match. Page 1 of a name query also returns the
        autocomplete `suggestions`.
        """
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            return self._fail(f"page must be an integer >= 1, got {page!r}", "bad_input")

        def _many(value, table, label):
            if value in (None, "", [], ()):
                return [], None
            vals = value if isinstance(value, (list, tuple)) else [value]
            out = []
            for v in vals:
                s = str(v).strip()
                if s in table:
                    out.append(table[s])
                elif s in table.values():
                    out.append(s)
                else:
                    return None, f"{label} must be one of {sorted(table)}, got {v!r}"
            return out, None

        cats, err = _many(category, CATEGORIES, "category")
        if err:
            return self._fail(err, "bad_input")
        forms, err = _many(legal_form, LEGAL_FORMS, "legal_form")
        if err:
            return self._fail(err, "bad_input")
        naces = []
        for v in (nace if isinstance(nace, (list, tuple)) else ([nace] if nace not in (None, "") else [])):
            try:
                n = int(v)
            except (TypeError, ValueError):
                n = -1
            if not (1 <= n <= 21 or n == 1000):
                return self._fail(f"nace must be a NACE section number 1–21 (or 1000), got {v!r}", "bad_input")
            naces.append(str(n))
        yr = None
        if year not in (None, 0, ""):
            try:
                yr = int(year)
            except (TypeError, ValueError):
                yr = None
            if yr is None or not 2016 <= yr <= 2100:
                return self._fail(f"year must be a reporting year (2016 or later), got {year!r}", "bad_input")
        if (cats or naces) and not yr:
            return self._fail("category and nace filters need `year` (the site ignores them otherwise)", "bad_input")
        q = (query or "").strip()
        if q and len(q) < 2:
            return self._fail("query must have at least 2 characters", "bad_input")
        structured = sum(bool(x) for x in (yr, cats, forms, naces))
        if not (q or issuer or structured >= 2):
            return self._fail("give a query (name or ID code), issuer=True, or at least two of year / category "
                              "/ legal_form / nace — unfiltered listings are not offered", "bad_input")
        numeric = bool(re.fullmatch(r"\d{9}|\d{11}", q))
        payload = {"page": page}
        if q:
            payload["orgName"] = q
        if yr:
            payload["year"] = str(yr)
        if cats:
            payload["catgoryId"] = cats
        if naces:
            payload["naceCodes"] = naces
        if forms:
            payload["legalFormId"] = forms
        if issuer:
            payload["emitent"] = "1"
        html, err = self._page(f"{self.BASE}/ka/Reports/List", "POST", payload, marker="reports-register--table")
        if err:
            return err
        items = []
        if not _blank(html):
            for row in _rows(html):
                c = _cells(row)
                href = re.search(r"Report\?q=([^\"&]+)", row)
                if len(c) < 5 or not href:
                    return self._fail("reportal.ge register row did not parse (structure changed?)", "layout_changed")
                items.append({"id_code": c[0], "name": c[1], "category": c[2], "activity": c[3],
                              "legal_form": c[4], "entity_url": f"{self.BASE}/ka/Reports/Report?q={c[0]}",
                              "match": "id_confirmed" if numeric and c[0] == q else "name_only"})
        if not items and page > 1:
            return self._fail(f"page {page} is beyond the last page for this filter", "bad_input")
        pages = _page_numbers(html, r'class="page-link"[^>]*data-page="(\d+)"')
        has_more = bool(pages) and max(pages) > page
        total = None if has_more else (page - 1) * PER_PAGE_LIST + len(items)
        out = dict(total=total, total_note=None if total is not None else
                   "the site shows at most 10 page numbers and no count; page on while has_more is true",
                   page=page, per_page=PER_PAGE_LIST, has_more=has_more, items=items,
                   filters={k: v for k, v in payload.items() if k != "page"},
                   source_url=f"{self.BASE}/ka/Reports",
                   reports_note="Report files (financial / management statements, audit reports) need a "
                                "reportal.ge login; entity() gives the anonymous audit and group data.")
        if q and not numeric and page == 1 and len(q) >= 3:
            sug = self.suggest(q)
            out["suggestions"] = sug.get("items", []) if "error" not in sug else []
        return self._result(name_search=bool(q and not numeric), **out)

    @staticmethod
    def _parse_audit(html: str) -> Optional[dict]:
        m = re.search(r'id="table-audit"[^>]*>(.*?)</table>', html, re.S)
        if not m:
            return None
        table = m.group(1)
        heads = [_text(h) for h in re.findall(r"<th[^>]*>(.*?)</th>", table, re.S)][1:]
        cols = ["individual" if "ინდივიდ" in h else "consolidated" if "კონსოლ" in h else h for h in heads]
        keys = (("ანგარიშგების წელი", "report_year"), ("სახელი გვარი", "partner_name"),
                ("სარეგისტრაციო ნომერი", "partner_registration_number"),
                ("ფირმის სახელწოდება", "firm_name"), ("ფირმის საიდენტიფიკაციო", "firm_id_code"),
                ("სდპ აუდიტის", "pie_audit_authorized"))
        out = {c: {} for c in cols}
        for row in _rows(table):
            raw = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
            if not raw:
                continue
            label = _text(raw[0])
            key = next((k for needle, k in keys if needle in label), None)
            if not key:
                continue
            for col, cell in zip(cols, raw[1:]):
                out[col][key] = _text(cell)
                if key == "partner_name":
                    link = re.search(r'href="([^"]+)"', cell)
                    out[col]["partner_url"] = _html.unescape(link.group(1)) if link else None
        out = {c: v for c, v in out.items() if any(x for k, x in v.items() if k != "report_year")}
        for v in out.values():
            if v.get("firm_id_code"):
                v["firm_id_code"] = re.sub(r"\D", "", v["firm_id_code"])
                v["chain"] = {"registry_audit_firms": {"id_code": v["firm_id_code"]}}
            if v.get("partner_name"):
                v.setdefault("chain", {})["registry_auditors"] = {"last_name": v["partner_name"].split()[-1]}
        return out or None

    @staticmethod
    def _parse_group(html: str) -> list[dict]:
        m = re.search(r'id="reports-group-tbody"[^>]*>(.*?)</tbody>', html, re.S)
        if not m:
            return []
        out, seen = [], set()
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", m.group(1), re.S):
            c = _cells(row)
            if len(c) < 6:
                continue
            key = tuple(c[:6])
            if key in seen:
                continue
            seen.add(key)
            share = c[4].replace(",", ".").replace(" ", "")
            try:
                share_v = float(share) if share else None
            except ValueError:
                share_v = None
            out.append({"relation": "parent" if "მშობელი" in c[0] else "subsidiary" if "შვილობილი" in c[0] else c[0],
                        "relation_ka": c[0], "name": c[1], "id_code": c[2], "country": c[3],
                        "share_pct": share_v, "no_longer_subsidiary_since": _iso(c[5]) or None})
        return out

    def entity(self, id_code: str, year: Optional[int] = None) -> dict:
        """
        One entity's anonymous reportal data: the reporting years it filed and, for `year` (default
        the latest), the audit tab (key audit partner + SARAS-A number, audit firm + ID code, PIE audit
        authority; individual / consolidated) and the group structure (parent / subsidiaries, country,
        share %). The report files themselves need a login (reports_available=false).
        """
        idc, kind = _ident(id_code)
        if not idc:
            return self._fail(kind, "bad_input")
        html, err = self._page(f"{self.BASE}/ka/Reports/OrgReports?q={idc}")
        if err:
            return err
        years = sorted({int(y) for y in re.findall(r'data-year="(\d{4})"', html)}, reverse=True)
        entity_url = f"{self.BASE}/ka/Reports/Report?q={idc}"
        base = dict(id_code=idc, entity_url=entity_url, years=years, reports_available=False,
                    reports_note="The report files are shown on reportal.ge only after signing in (or via a "
                                 "one-time SMS code); this tool returns the anonymous audit and group tabs.",
                    match="id_confirmed")
        if not years:
            r = self._http(entity_url)
            if r.get("error_code") == "not_found":
                return self._fail(f"reportal.ge has no entity with ID code {idc}", "not_found")
            return self._result(**base, year=None, audit=None, group=[],
                                note="no reporting years are listed for this entity")
        if year in (None, 0, ""):
            yr = years[0]
        else:
            try:
                yr = int(year)
            except (TypeError, ValueError):
                return self._fail(f"year must be one of {years}, got {year!r}", "bad_input")
            if yr not in years:
                return self._fail(f"no filing year {yr} for {idc}; years: {years}", "bad_input")
        html, err = self._page(f"{self.BASE}/ka/Reports/OrgReportsByYear?q={idc}&year={yr}", marker="reports-audit")
        if err:
            return err
        return self._result(**base, year=yr, audit=self._parse_audit(html), group=self._parse_group(html),
                            login_required_tab="ანგარიშგებების სანახავად გაიარეთ ავტორიზაცია" in html)

    def profile(self, id_code: str) -> dict:
        """
        SARAS's registry snapshot of an entity (GetProfileData JSON): name, legal form, registration
        date, registering body, management bodies, activity, issuer code, regulator, liquidation and
        public-law restriction flags, address / phone / web when present. Slow upstream: answered in
        ~1 s for some entities and 40+ s or never for others — a 20 s timeout returns
        error_code="timeout" (NOT "not found"). Directors and board members are dropped.
        """
        idc, kind = _ident(id_code)
        if not idc:
            return self._fail(kind, "bad_input")
        url = f"{self.BASE}/ka/Reports/GetProfileData?q={idc}"
        r = self._http(url, timeout=self.PROFILE_TIMEOUT, retries=0)
        if "error" in r:
            msg = r["error"]
            if r.get("error_code") == "timeout":
                msg += " — the profile backend is slow for many entities; try entity() / companyinfo instead"
            return self._fail(msg, r.get("error_code"))
        return self._profile_from(r["body"], idc, url)

    def _profile_from(self, body: str, idc: str, url: str) -> dict:
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            return self._fail("reportal.ge profile is not JSON", "layout_changed")
        if not isinstance(data, dict) or not any(v for k, v in data.items() if k not in ("id_code",)):
            return self._fail(f"reportal.ge has no profile for {idc}", "not_found")
        def _filled(v):
            return any(_filled(x) for x in v.values()) if isinstance(v, dict) else bool(v)
        omitted = [k for k in ("directors", "govern_boards") if _filled(data.get(k))]
        fields = {"id_code": "id_code", "name": "name", "form": "legal_form", "registration_date": "registration_date",
                  "registrator": "registering_body", "governance_authority": "management_bodies",
                  "activity": "activity", "emitent_code": "issuer_code", "regulatory": "regulator",
                  "liquidation": "liquidation_reorganisation_insolvency", "legal_reqstrictions": "public_law_restriction",
                  "address": "address", "phone": "phone", "web": "web"}
        prof = {}
        for src, dst in fields.items():
            v = data.get(src)
            if isinstance(v, str):
                v = re.sub(r"(?<!\d)\d{11}(?!\d)", "[personal number removed]", v.replace("\\", "").strip()) or None
            prof[dst] = v
        return self._result(profile=prof, omitted_fields=omitted,
                            omitted_note="directors / board members are not returned (personal data); "
                                         "use companyinfo_company or the official extract" if omitted else None,
                            match="id_confirmed", source_url=url,
                            entity_url=f"{self.BASE}/ka/Reports/Report?q={idc}")

    # ── public-interest entities ───────────────────────────────

    def pie_list(self, id_code: str = "", name: str = "", pie_types=None, page: int = 1) -> dict:
        """
        Official list of public-interest entities (სდპ), 10 rows/page, with the legal ground(s) of
        each. Filters: id_code, name, pie_types (keys of PIE_TYPES or their numbers 1–9). Items:
        id_code, name, grounds[], entity_url, match.
        """
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            return self._fail(f"page must be an integer >= 1, got {page!r}", "bad_input")
        idc = ""
        if id_code:
            idc, kind = _ident(id_code)
            if not idc:
                return self._fail(kind, "bad_input")
        types = []
        for t in (pie_types if isinstance(pie_types, (list, tuple)) else ([pie_types] if pie_types else [])):
            if str(t) in PIE_TYPES:
                types.append(str(PIE_TYPES[str(t)]))
            elif str(t).isdigit() and int(t) in PIE_TYPES.values():
                types.append(str(int(t)))
            else:
                return self._fail(f"pie_types must be among {sorted(PIE_TYPES)} or 1–9, got {t!r}", "bad_input")
        payload = {"Page": page}
        if idc:
            payload["Sid"] = idc
        nm = (name or "").strip()
        if nm:
            payload["Name"] = nm
        if types:
            payload["PieTypeId"] = types
        html, err = self._page(f"{self.BASE}/ka/Pie/List", "POST", payload, marker="<table")
        if err:
            return err
        items = []
        for row in _rows(html):
            c = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
            if len(c) < 3:
                return self._fail("reportal.ge PIE row did not parse (structure changed?)", "layout_changed")
            code = _text(c[0])
            grounds = [_text(p).rstrip(";") for p in re.findall(r"<p[^>]*>(.*?)</p>", c[2], re.S)]
            items.append({"id_code": code, "name": _text(c[1]), "grounds": [g for g in grounds if g],
                          "entity_url": f"{self.BASE}/ka/Reports/Report?q={code}",
                          "match": "id_confirmed" if idc and code == idc else "name_only"})
        pages = _page_numbers(html, r"/ka/Pie\?page=(\d+)")
        last = max(pages + [page]) if items else (0 if page == 1 else None)
        if not items and page > 1:
            return self._fail(f"page {page} is beyond the last page for this filter", "bad_input")
        total = (last - 1) * PER_PAGE_PIE + len(items) if items and page == last else (0 if not items else None)
        return self._result(name_search=bool(nm and not idc), total=total, page=page, last_page=last,
                            per_page=PER_PAGE_PIE, items=items, source_url=f"{self.BASE}/ka/Pie",
                            total_note=None if total is not None else
                            "exact total = (last_page - 1) * 10 + rows on the last page")

    def pie_types(self) -> dict:
        """The PIE grounds (PieTypeId 1–9) with their Georgian labels and the list's update date."""
        def load():
            html, err = self._page(f"{self.BASE}/ka/Pie", marker="PieTypeId")
            if err:
                return err
            sel = re.search(r'id="PieTypeId"[^>]*>(.*?)</select>', html, re.S)
            opts = re.findall(r'<option value="(\d+)">(.*?)</option>', sel.group(1) if sel else "", re.S)
            if not opts:
                return self._fail("reportal.ge PIE type list did not parse", "layout_changed")
            keys = {v: k for k, v in PIE_TYPES.items()}
            upd = re.search(r"განახლების თარიღი:\s*(\d{2}\.\d{2}\.\d{4})", html)
            return self._note(types=[{"code": int(v), "key": keys.get(int(v)), "label": _text(l)} for v, l in opts],
                              updated_on=_iso(upd.group(1)) if upd else None, source_url=f"{self.BASE}/ka/Pie")
        return self._cached("pie_types", load)

    # ── statistics / option lists ──────────────────────────────

    def disclosure_stats(self, year: int) -> dict:
        """Per reporting year: how many entities filed, and published / in-publication reports per category."""
        try:
            yr = int(year)
        except (TypeError, ValueError):
            yr = 0
        if not 2016 <= yr <= 2100:
            return self._fail(f"year must be a reporting year (2016 or later), got {year!r}", "bad_input")
        url = f"{self.BASE}/ka/Stats/List?year={yr}"
        html, err = self._page(url)
        if err:
            return err
        dds = [_text(d) for d in re.findall(r"<dd[^>]*>(.*?)</dd>", html, re.S)]
        if len(dds) < 2:
            return self._fail(f"reportal.ge has no statistics for {yr}", "not_found")
        rows = []
        for row in _rows(html):
            c = _cells(row)
            if len(c) >= 3:
                rows.append({"category": c[0], "published": _int(c[1]), "in_publication": _int(c[2])})
        return self._note(year=_int(dds[0]), entities_filed=_int(dds[1]), by_category=rows,
                          source_url=f"{self.BASE}/ka/Stats",
                          category_note="სდპ = public-interest entities; I–IV = size categories; "
                                        "'ჯგუფი' rows = groups (consolidated reporting)")

    @staticmethod
    def _options(html: str, select_id: str) -> list[dict]:
        sel = re.search(rf'id="{select_id}"[^>]*>(.*?)</select>', html, re.S)
        if not sel:
            return []
        return [{"value": v, "label": _text(l)} for v, l in
                re.findall(r'<option value="([^"]*)"[^>]*>(.*?)</option>', sel.group(1), re.S) if v not in ("",)]

    def filters(self) -> dict:
        """Live option lists of the search forms (entity register, orders, PIE list) + this wrapper's keys."""
        def load():
            rep, err = self._page(f"{self.BASE}/ka/Reports", marker="detailed-search-form")
            if err:
                return err
            orders, err = self._page(f"{self.BASE}/ka/PublicInfo/PublicOrders?pageNumber=1&pageSize=10",
                                     marker="actionTypeId")
            if err:
                return err
            pie = self.pie_types()
            res = self._note(
                entity_register={"categories": self._options(rep, "catgoryId"),
                                 "legal_forms": self._options(rep, "legalFormId"),
                                 "nace_sections": self._options(rep, "naceCodes"),
                                 "years": [o["value"] for o in self._options(rep, "year")],
                                 "issuer": self._options(rep, "emitent")},
                orders={"report_years": [o["value"] for o in self._options(orders, "reportYear")],
                        "sanction_types": self._options(orders, "actionTypeId"),
                        "sanction_types_note": "600 = ხუთმაგი ჯარიმა (five-fold fine) works but is missing "
                                               "from the site's dropdown",
                        "page_sizes": [10, 20, 50, 100]},
                pie_types=pie.get("types", []), pie_list_updated_on=pie.get("updated_on"),
                wrapper_keys={"category": CATEGORIES, "legal_form": LEGAL_FORMS,
                              "sanction": {k: v[0] for k, v in SANCTION_TYPES.items()}, "pie_types": PIE_TYPES},
                no_filter_for=("region / city, auditor and figures: the site offers no such filters"))
            if not res["entity_register"]["legal_forms"] or not res["orders"]["sanction_types"]:
                return self._fail("reportal.ge filter lists did not parse (structure changed?)", "layout_changed")
            return res
        return self._cached("filters", load)

    # ── size category (live law) ───────────────────────────────

    def _law_article(self, article: str, as_of: str) -> dict:
        key = (article, as_of)
        hit = self._law.get(key)
        if hit and (as_of or time.time() - hit[0] < 3600):
            return hit[1]
        if self._matsne is None:
            from matsne_api import MatsneAPI
            self._matsne = MatsneAPI()
        res = self._matsne.get_article(article, doc_id=LAW_DOC_ID, as_of_date=as_of)
        if "error" not in res:
            self._law[key] = (time.time(), res)
        return res

    @staticmethod
    def _part(text: str, part: str) -> str:
        m = re.search(rf"(?m)^{re.escape(part)}\.\s.*?(?=^\d+[¹²³⁴⁵⁶⁷⁸⁹]*\.\s|^\[|\Z)", text, re.S)
        return m.group(0).strip() if m else ""

    def size_category(self, total_assets: float, revenue: float, employees: float,
                      previous_total_assets: Optional[float] = None, previous_revenue: Optional[float] = None,
                      previous_employees: Optional[float] = None, previous_category: str = "",
                      group: bool = False, pie: bool = False, legal_form: str = "",
                      as_of_date: str = "") -> dict:
        """
        Size category (I–IV) of an enterprise (or, group=True, of a group on consolidated figures)
        computed from the LIVE Law on Accounting, Reporting and Auditing: art. 2(1)(ტ)–(ქ) (at least
        2 of 3 criteria: total assets GEL, revenue GEL, average employees, at the end of the period)
        and art. 3(11)–(12) (the category changes only after 2 consecutive periods outside it, unless
        it jumps up 2+ categories), art. 3(14)–(15) for groups. Give previous_category (I–IV) and the
        previous period's figures to apply the two-period rule. pie=True: the entity is a PIE (art.
        2(1)(ყ)) — the size category is still computed. legal_form individual_entrepreneur /
        foreign_branch: art. 2(1)(ე) condition quoted. status: computed / needs_input / not_computed.
        """
        figs = {}
        for key, val in (("total_assets", total_assets), ("revenue", revenue), ("employees", employees)):
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val < 0:
                return {"error": f"{key} must be a finite number >= 0, got {val!r}", "error_code": "bad_input",
                        "warning": SIZE_WARNING}
            figs[key] = float(val)
        prev = [previous_total_assets, previous_revenue, previous_employees]
        if any(v is not None for v in prev):
            if any(v is None for v in prev):
                return {"error": "give all three previous-period figures or none", "error_code": "bad_input",
                        "warning": SIZE_WARNING}
            for v in prev:
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
                    return {"error": f"previous-period figures must be finite numbers >= 0, got {v!r}",
                            "error_code": "bad_input", "warning": SIZE_WARNING}
        pc = (previous_category or "").strip().upper()
        if pc and pc not in _RANK:
            return {"error": f"previous_category must be I, II, III or IV, got {previous_category!r}",
                    "error_code": "bad_input", "warning": SIZE_WARNING}
        lf = (legal_form or "").strip()
        if lf and lf not in LEGAL_FORMS:
            return {"error": f"legal_form must be one of {sorted(LEGAL_FORMS)}, got {legal_form!r}",
                    "error_code": "bad_input", "warning": SIZE_WARNING}

        base = {"inputs": {"current": figs, "previous": dict(zip(("total_assets", "revenue", "employees"), prev))
                           if prev[0] is not None else None, "previous_category": pc or None,
                           "group": group, "pie": pie, "legal_form": lf or None, "as_of_date": as_of_date or None},
                "site_calculator_url": CALCULATOR_URL,
                "site_calculator_note": "reportal.ge's own calculator is client-side JavaScript dated 03.08.2020; "
                                        "this result is computed from the law text instead",
                "warning": SIZE_WARNING}
        art2 = self._law_article("2", as_of_date)
        if "error" in art2:
            return {**base, "status": "not_computed", "reason": f"law text unavailable: {art2['error']}"}
        crit = parse_size_criteria(art2.get("text", ""))
        cite = {"doc_id": LAW_DOC_ID, "url": art2.get("url"), "version_date": art2.get("version_date")}
        if "error" in crit:
            return {**base, "status": "not_computed", "reason": f"art. 2 did not parse: {crit['error']}",
                    "norms": [{**cite, "citation": "მუხლი 2, პუნქტი 1, ქვეპუნქტები „ტ“–„ქ“"}]}
        norms = [{**cite, "citation": f"მუხლი 2, პუნქტი 1, ქვეპუნქტი „{letter}“ ({cat})",
                  "quote": crit["categories"][cat]["quote"]} for cat, letter in _CAT_POINTS]
        thresholds = {cat: {k: {"op": v[0], "value": v[1]} for k, v in crit["categories"][cat].items() if k != "quote"}
                      for cat in ("IV", "III", "II", "I")}
        cat, evaluation = classify(figs, crit)
        art3 = self._law_article("3", as_of_date)
        rule_ok = False
        if "error" not in art3:
            t3 = art3.get("text", "")
            p11, p12 = self._part(t3, "11"), self._part(t3, "12")
            rule_ok = bool(re.search(r"2\s+უწყვეტი\s+საანგარიშგებო\s+პერიოდ", p11)) and "ორი ან მეტი კატეგორიით" in p12
            cite3 = {"doc_id": LAW_DOC_ID, "url": art3.get("url"), "version_date": art3.get("version_date")}
            for p in ("11", "12") + (("14", "15") if group else ()) + (("18",) if pie else ()):
                q = self._part(t3, p)
                if q:
                    norms.append({**cite3, "citation": f"მუხლი 3, პუნქტი {p}", "quote": q})
        out = {**base, "computed_category_for_period": cat, "criteria_min_met": crit["min_met"],
               "evaluation": evaluation, "thresholds": thresholds, "norms": norms,
               "two_period_rule_verified": rule_ok}
        if not cat:
            return {**out, "status": "not_computed", "reason": "no category's criteria are met (law text changed?)"}
        status, category, explanation = "computed", cat, None
        if pc and pc != cat:
            jump = _RANK[cat] - _RANK[pc]
            if jump >= 2:
                explanation = (f"category rose by {jump} categories ({pc} → {cat}): art. 3(12) — the 2-period "
                               "condition does not apply")
            elif prev[0] is None:
                status, category = "needs_input", None
                explanation = (f"the figures fall outside category {pc}; under art. 3(11) the category changes only "
                               f"if the PREVIOUS period was also outside it — give the previous period's figures")
            else:
                pfig = dict(zip(("total_assets", "revenue", "employees"), map(float, prev)))
                prev_cat, _ = classify(pfig, crit)
                out["computed_category_previous_period"] = prev_cat
                if prev_cat == pc:
                    category = pc
                    explanation = (f"the current figures fall outside category {pc}, but the previous period's "
                                   f"did not: the category stays {pc} (art. 3(11))")
                else:
                    explanation = f"two consecutive periods outside category {pc}: the category becomes {cat} (art. 3(11))"
            if not rule_ok and status == "computed":
                explanation += " — NOTE: art. 3(11)–(12) did not match the expected wording; verify the quote"
        elif not pc:
            explanation = ("category for this period's figures; if the entity had a different category before, "
                           "give previous_category (+ previous figures) — art. 3(11)")
        out.update(status=status, category=category, explanation=explanation)
        if group:
            out["group_note"] = ("group category from consolidated figures at the parent's period end (art. 3(14)); "
                                 "art. 3(15) applies the category requirements to groups of categories I–III")
            if category == "IV":
                out["group_is_category_group"] = False
        if pie:
            out["pie_note"] = ("a PIE (art. 2(1)(ყ)) has the PIE regime whatever its size (art. 3(18)); the size "
                               "category still matters e.g. for non-financial reporting (art. 7(5))")
        if lf in ("individual_entrepreneur", "foreign_branch"):
            sub = re.search(r"(?m)^ე\)\s*სუბიექტი.*$", art2.get("text", ""))
            out["subject_condition"] = {"citation": "მუხლი 2, პუნქტი 1, ქვეპუნქტი „ე“",
                                        "quote": sub.group(0).strip() if sub else None, **cite}
            if category == "IV":
                out["is_subject"] = False
                out["is_subject_note"] = ("art. 2(1)(ე) makes an individual entrepreneur / foreign branch a subject "
                                          "only if it meets the criteria of sub-points „უ“–„ქ“ (categories III–I); "
                                          "SARAS's calculator reads it the same way. Verify against the quote.")
        return out

    # ── news, pages, site search, documents ────────────────────

    def news(self, page: int = 1) -> dict:
        """SARAS / reportal news, newest first, 9 per page: id, title, summary, date, url."""
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            return self._fail(f"page must be an integer >= 1, got {page!r}", "bad_input")
        html, err = self._page(f"{self.BASE}/ka/News/List?page={page}")
        if err:
            return err
        items = []
        for art in re.findall(r'<article class="[^"]*news-item[^"]*">(.*?)</article>', html, re.S):
            h = re.search(r'<h2>\s*<a href="([^"]+)">(.*?)</a>', art, re.S)
            if not h:
                return self._fail("reportal.ge news item did not parse (structure changed?)", "layout_changed")
            title = _text(h.group(2))
            m = re.match(r"(\d+)\s*-\s*(.*)", title)
            summ = re.search(r'class="short-text">(.*?)</div>', art, re.S)
            dt = re.search(r'<time datetime="([^"]+)"', art)
            items.append({"id": int(m.group(1)) if m else None, "title": m.group(2) if m else title,
                          "summary": _text(summ.group(1)) if summ else "", "date": _iso(dt.group(1)) if dt else None,
                          "url": urllib.parse.urljoin(self.BASE, _html.unescape(h.group(1)))})
        pages = _page_numbers(html, r'data-page="(\d+)"')
        last = max(pages) if pages else (1 if items else 0)
        if not items:
            if page > 1:
                return self._fail(f"page {page} is beyond the last news page", "bad_input")
            if "news-block" not in html:
                return self._fail("reportal.ge news list did not parse (structure changed?)", "layout_changed")
        return self._note(page=page, last_page=last, per_page=PER_PAGE_NEWS, items=items,
                          source_url=f"{self.BASE}/ka/News/NewsList")

    def news_item(self, url_or_slug: str) -> dict:
        """
        One news item or static page of reportal.ge: title, date, text, links (title / url / kind).
        Accepts a full reportal.ge URL, a path (/ka/News/<slug>, /ka/page/<slug>) or a bare news slug.
        """
        s = (url_or_slug or "").strip()
        if not s:
            return self._fail("url_or_slug is required", "bad_input")
        if s.startswith("http"):
            p = urllib.parse.urlparse(s)
            if p.hostname not in ("reportal.ge", "www.reportal.ge"):
                return self._fail("only reportal.ge pages are read here", "bad_input")
            path = p.path
        elif s.startswith("/"):
            path = s
        else:
            path = "/ka/News/" + s
        if not re.fullmatch(r"/(ka|en)/(News|page)/[^/?#]+", path) or path.endswith("/NewsList"):
            return self._fail("expected /ka/News/<slug> or /ka/page/<slug>", "bad_input")
        url = self.BASE + urllib.parse.quote(path, safe="/%")
        html, err = self._page(url)
        if err:
            return err
        part = _content(html)
        title = re.search(r'<h2 class="news-title">(.*?)</h2>', part, re.S) or re.search(r"<h1[^>]*>(.*?)</h1>", part, re.S)
        body_start = part.find("single-news")
        if body_start < 0:
            body_start = part.find("single-page--content")
        body = part[body_start:] if body_start >= 0 else part
        text = _html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?i)<br\s*/?>|</(p|div|li|h\d|tr)>", "\n", body)))
        text = "\n".join(re.sub(r"[ \t\xa0]+", " ", l).strip() for l in text.split("\n"))
        text = re.sub(r"\n{2,}", "\n", text).strip()
        date = re.search(r"\b(\d{2}\.\d{2}\.\d{4})\b", text)
        if not text and not title:
            return self._fail("reportal.ge page has no content (structure changed?)", "layout_changed")
        return self._note(url=url, kind="news" if "/News/" in path else "page",
                          title=_text(title.group(1)) if title else "", date=_iso(date.group(1)) if date else None,
                          text=text, links=[l for l in _links(body, url) if "/ka/News/NewsList" not in l["url"]])

    def site_search(self, query: str, page: int = 1) -> dict:
        """reportal.ge content search (news and static pages; NOT the entity register), 10 per page."""
        q = (query or "").strip()
        if len(q) < 2:
            return self._fail("query must have at least 2 characters", "bad_input")
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            return self._fail(f"page must be an integer >= 1, got {page!r}", "bad_input")
        url = f"{self.BASE}/ka/Base/Search?{urllib.parse.urlencode({'q': q, 'page': page})}"
        html, err = self._page(url, marker="ძიების შედეგები")
        if err:
            return err
        items = []
        for art in re.findall(r'<article class="[^"]*all-news-short[^"]*">(.*?)</article>', html, re.S):
            a = re.search(r'<a href="([^"]+)">(.*?)</a>', art, re.S)
            if a:
                u = urllib.parse.urljoin(self.BASE, _html.unescape(a.group(1)))
                items.append({"title": _text(a.group(2)), "url": u,
                              "kind": "news" if "/News/" in u else "page" if "/page/" in u else "other"})
        pages = _page_numbers(html, r"/ka/Base/Search\?page=(\d+)")
        last = max(pages) if pages else (1 if items else 0)
        if not items and page > 1:
            return self._fail(f"page {page} is beyond the last page ({last})", "bad_input")
        return self._note(query=q, page=page, last_page=last, per_page=PER_PAGE_SEARCH, items=items,
                          source_url=url, scope_note="searches site content (news / pages); use search_entities "
                                                     "for companies")

    def documents(self, section: str = "") -> dict:
        """
        Links (title, url, kind: pdf / xlsx / video / legal_act / page) of reportal's static pages:
        standards, about, auditors, contacts, management_report, calculator (category guide PDF),
        filing (rms.reportal.ge: filing rules + digital-form templates), videos (video blog).
        No section = the list of sections.
        """
        if not section:
            return self._note(sections={k: v for k, v in DOC_SECTIONS.items()})
        if section not in DOC_SECTIONS:
            return self._fail(f"section must be one of {sorted(DOC_SECTIONS)}, got {section!r}", "bad_input")
        url = DOC_SECTIONS[section]

        def load():
            html, err = self._page(url)
            if err:
                return err
            if section == "videos":
                groups = []
                tabs = dict(re.findall(r'href="#(tabs-\d+)"[^>]*>(.*?)</a>', html, re.S))
                panes = re.split(r'<div class="tab-pane[^"]*" id="(tabs-\d+)"', html)
                for i in range(1, len(panes) - 1, 2):
                    vids = re.findall(r'data-src="([^"]+)".*?<p>(.*?)</p>', panes[i + 1], re.S)
                    groups.append({"group": _text(tabs.get(panes[i], panes[i])),
                                   "items": [{"title": _text(t), "url": _html.unescape(u), "kind": "video"}
                                             for u, t in vids]})
                items = [dict(it, group=g["group"]) for g in groups for it in g["items"]]
            elif section == "filing":
                items = [l for l in _links(html, url) if l["kind"] in ("pdf", "xlsx", "docx", "file")]
            else:
                skip = ("/Account/", "/ka/Reports", "/ka/News/NewsList", "/ka/VideoBlog", "facebook.com/sarasgeorgia",
                        "youtube.com/channel", "linkedin.com")
                items = [l for l in _links(_content(html), url) if not any(s in l["url"] for s in skip)
                         and l["url"].rstrip("/") not in (self.BASE, self.BASE + "/ka")]
            if not items:
                return self._fail(f"no documents found on {url} (structure changed?)", "layout_changed")
            return self._note(section=section, url=url, items=items)
        return self._cached(("documents", section), load)


# ── live test (real internet, paced) ────────────────────────────

if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    api = ReportalAPI()
    fails = 0

    def check(label, ok, extra=""):
        global fails
        print(("CHECK OK   " if ok else "CHECK FAIL ") + label + (f" — {extra}" if extra else ""))
        if not ok:
            fails += 1

    r = api.sanction_orders(id_code="402099475", page_size=10)
    check("orders by ID code", "error" not in r and r["total"] >= 1 and r["items"][0]["order_id"], str(r.get("total")))
    oid = r["items"][0]["order_id"] if r.get("items") else 219550
    r = api.sanction_orders(sanction="fivefold_fine", page_size=10)
    check("orders by sanction 600", "error" not in r and all(i["sanction_code"] == 600 for i in r["items"]))
    r = api.sanction_order(oid, max_chars=500)
    check("order PDF parsed", "error" not in r and r.get("order_number") and r.get("operative"),
          f"{r.get('order_number')} {r.get('fine_gel')} {r.get('error', '')}")
    r = api.suggest("თიბისი")
    check("suggest", "error" not in r and any(i["id_code"] == "204854595" for i in r["items"]))
    r = api.search_entities(query="204378869")
    check("search by ID", "error" not in r and r["total"] == 1 and r["items"][0]["category"] == "სდპ")
    r = api.search_entities(year=2024, category="I")
    check("search year + category I", "error" not in r and len(r["items"]) == 20 and r["has_more"])
    r = api.entity("204378869", 2024)
    check("entity audit + group", "error" not in r and r["audit"] and r["group"],
          f"{(r.get('audit') or {}).get('individual', {}).get('firm_name')} / {len(r.get('group', []))} group rows")
    r = api.pie_list(id_code="204378869")
    check("PIE list by ID", "error" not in r and r["total"] == 1 and r["items"][0]["grounds"])
    r = api.disclosure_stats(2024)
    check("disclosure stats 2024", "error" not in r and (r["entities_filed"] or 0) > 1000, str(r.get("entities_filed")))
    r = api.filters()
    check("filters", "error" not in r and r["entity_register"]["legal_forms"] and r["pie_types"])
    r = api.news()
    check("news list", "error" not in r and r["items"] and r["last_page"] > 1)
    r = api.news_item(r["items"][0]["url"]) if r.get("items") else {"error": "no news"}
    check("news item", "error" not in r and r.get("title") and r.get("text"))
    r = api.site_search("ანგარიშგება")
    check("site search", "error" not in r and r["items"])
    r = api.documents("filing")
    check("documents filing", "error" not in r and any(i["kind"] == "pdf" for i in r["items"]))
    r = api.documents("videos")
    check("documents videos", "error" not in r and len(r["items"]) > 5)
    r = api.size_category(60_000_000, 120_000_000, 300)
    check("size category I from live law", r.get("status") == "computed" and r.get("category") == "I",
          r.get("reason", ""))
    r = api.size_category(500_000, 1_500_000, 5, previous_category="III")
    check("size category two-period rule needs input", r.get("status") == "needs_input")
    r = api.profile("204378869")
    check("profile (may time out upstream)", "error" not in r or r.get("error_code") == "timeout",
          r.get("error", (r.get("profile") or {}).get("name", "")))
    print(f"\n{'ALL OK' if not fails else f'{fails} CHECK(S) FAILED'}")
    sys.exit(1 if fails else 0)
