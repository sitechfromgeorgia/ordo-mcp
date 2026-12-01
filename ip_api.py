#!/usr/bin/env python3
"""
ip_api.py — Georgian industrial-property register (Sakpatenti)
===============================================================
Search of trademarks, patents (inventions / utility models) and industrial
designs in the register of Sakpatenti (საქპატენტი — National Intellectual
Property Center of Georgia, https://www.sakpatenti.gov.ge), by owner/applicant
name, mark name / title, and application or registration number.

Zero dependencies (stdlib only); reuses ``court_api._BaseAPI`` for rate-limit and
cookie plumbing.

ROBOTS / POLICY — read this before changing anything
    sakpatenti.gov.ge/robots.txt contains ``Disallow: /ka/search_engine`` and
    ``Disallow: /en/search_engine`` (all user agents) — the search lives exactly
    on that path. The project owner decided to include it anyway, for ON-DEMAND
    SINGLE LOOKUPS directed by a human (a lawyer's agent checking one owner / one
    mark / one number). It is honoured narrowly:
      * no crawling, no bulk / "all pages" helpers, no loops over many queries —
        one call = one result page (20 rows) = one HTTP request;
      * conservative pacing: >= 3 s between requests (class default rate_limit=3.0);
      * small in-process cache (128 entries, 1 h TTL) so an identical repeated
        question never hits the site twice;
      * the shared ``_BaseAPI`` User-Agent (the same browser string every Ordo
        wrapper sends) is used unchanged — no UA rotation or header tricks; no
        CAPTCHA / login / token is bypassed (there is none on these
        endpoints at the time of writing — if one appears, the calls return a
        structured error and must NOT be worked around).
    Do not add pagination loops, exports or "fetch everything" methods.

Endpoints (all GET, HTML fragments, no login / CAPTCHA):
    /ka/search_engine/tmsearch_get_data/{N}/?filter0=<field>&filterval0=<text>
        &filter0_extra=0&filter0_extra=<contains|identical|fuzzy|pattern>
        &filter_max_no=0&search_type_val=advanced&page=<n>&search-target=everywhere
        &selected_rows={}&sm=0&src=frm
      N = object type: 1 patent, 3 trademark, 4 design (7 geographical indication
      and 8 plant variety exist on the site but are not wrapped). Additional
      filters are filter1/filterval1/filter1_extra ... with filter_max_no=1...
      (combined with AND). 20 rows per page; header shows "რეზულტატი a-b / სულ: N".
    /ka/search_engine/view/{id}/{N}/   — full record (labelled rows in sections)

Usage:
    from ip_api import SakpatentiAPI
    ip = SakpatentiAPI()
    r = ip.search_trademarks(owner="ბორჯომი")
    rec = ip.get_record("trademark", "132253")
"""

import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from typing import Optional

from court_api import _BaseAPI, _html_to_text

ROBOTS_NOTE = ("sakpatenti robots.txt disallows automated access to the search path; "
               "Ordo performs single on-demand lookups only")

WARNING = {
    "ka": ("რეესტრის ჩანაწერები შეიძლება მოძველებული იყოს; სტატუსი (ძალაშია / გაუქმებულია / "
           "ვადა ამოიწურა) აუცილებლად გადაამოწმეთ საქპატენტის ოფიციალურ რეესტრში ან "
           "ამონაწერში. მფლობელი მოძებნილია ტექსტური დამთხვევით — შესაძლებელია სახელების "
           "დამთხვევა სხვა პირებთან. ფიზიკური პირის სახელი პერსონალური მონაცემია."),
    "en": ("Register entries can be out of date; confirm the status (in force / cancelled / "
           "expired) in the official Sakpatenti register or an official extract. Owners are "
           "matched as text only, so namesakes are possible. An individual applicant's name "
           "is personal data."),
    "agent_instruction": ("Relay this warning. Do not present a status or ownership as "
                          "confirmed — say it comes from the public register search and must "
                          "be verified with Sakpatenti. Treat a name match as unverified "
                          "identity (check the application/registration number, the owner's "
                          "ID code or address elsewhere). Mention an individual's name only "
                          "as far as the legal question needs it."),
}


# ── parsing helpers (pure, offline-testable) ──────────────────

_MISSING = {"", "-", "- - -", "---", "—", "None"}


def _clean(value) -> str:
    return re.sub(r"\s+", " ", _html_to_text(value or "")).strip()


def _none_if_missing(value: str):
    v = (value or "").strip()
    return None if v in _MISSING or not re.search(r"\w", v) else v


# label substring -> normalized key (first match wins, so order matters)
_LIST_LABELS = [
    ("საიდენტიფიკაციო ნომერი", "application_number"),
    ("საქმის ნომერი", "application_number"),
    ("რეგ. ნომერი", "registration_number"),
    ("რეგისტრაციის ნომერი", "registration_number"),
    ("პატენტის ნომერი", "registration_number"),
    ("რეგისტრაციის თარიღი", "registration_date"),
    ("ვადის გასვლის", "expiry_date"),
    ("შეტანის თარიღი", "application_date"),
    ("მფლობელი", "owner"),
    ("განმცხადებელი", "owner"),
    ("საქონელი", "classes"),
    ("კლასიფიკაცია", "classes"),
    ("რეფერატი", "abstract"),
]

_DT_DD = re.compile(r"<dt[^>]*>(.*?)</dt>\s*((?:<dd.*?</dd>\s*)+)", re.S)
_TOTAL = re.compile(r"სულ:\s*(\d+)")
_RANGE = re.compile(r"რეზულტატი\s+(\d+)\s*-\s*(\d+)")


def _classes(text: Optional[str]):
    if not text:
        return []
    return re.findall(r"\d{1,2}(?:-\d{1,2})?", text)


def _parse_results(html: str, base: str = "https://www.sakpatenti.gov.ge") -> dict:
    """Parse one ``tmsearch_get_data`` fragment.

    Returns {"total": int, "range": (a, b) | None, "has_more": bool, "items": [...]}
    or {"error": "page layout changed ..."} when the expected markers are missing —
    never an empty result for an unrecognised page.
    """
    if not isinstance(html, str) or not html.strip():
        return {"error": "page layout changed: empty response", "retryable": True}
    m_total = _TOTAL.search(html)
    if not m_total:
        return {"error": "page layout changed: result-count marker 'სულ:' not found; "
                         "the Sakpatenti search page may have been redesigned, blocked the "
                         "request or required verification. Result NOT interpreted as zero.",
                "retryable": False}
    total = int(m_total.group(1))
    m_range = _RANGE.search(html)
    rng = (int(m_range.group(1)), int(m_range.group(2))) if m_range else None

    chunks = html.split('<div class="element-section">')[1:]
    items = []
    for ch in chunks:
        link = re.search(r"/search_engine/view/(\d+)/(\d+)/", ch)
        if not link:
            return {"error": "page layout changed: result row without a detail link",
                    "retryable": False}
        rec_id, kind_no = link.group(1), link.group(2)
        item = {
            "record_id": f"{rec_id}/{kind_no}",
            "detail_url": f"{base}/ka/search_engine/view/{rec_id}/{kind_no}/",
            "title": None, "status": None, "application_number": None,
            "registration_number": None, "application_date": None,
            "registration_date": None, "expiry_date": None, "owner": None,
            "classes": [], "image_url": None, "abstract": None,
        }
        m = re.search(r"სტატუსი\s*<br\s*/?>\s*<span class=\"entity-type\">(.*?)</span>", ch, re.S)
        if m:
            item["status"] = _none_if_missing(_clean(m.group(1)))
        m = re.search(r"დასახელება\s*<br\s*/?>\s*<span class=\"entity-type\">(.*?)</span>", ch, re.S)
        if m:
            item["title"] = _none_if_missing(_clean(m.group(1)))
        m = re.search(r"<img[^>]*\bsrc=\"([^\"]+)\"", ch)
        if m:
            item["image_url"] = urllib.parse.urljoin(base + "/", m.group(1))
        raw = {}
        for dt, dds in _DT_DD.findall(ch):
            label = _clean(dt)
            first_dd = re.search(r"<dd[^>]*>(.*?)</dd>", dds, re.S)
            value = _clean(first_dd.group(1)) if first_dd else ""
            if label:
                raw[label] = value
            for sub, key in _LIST_LABELS:
                if sub in label:
                    if key == "classes":
                        item["classes"] = _classes(value)
                    elif item.get(key) in (None, ""):
                        item[key] = _none_if_missing(value)
                    break
        item["fields"] = raw
        items.append(item)

    if total > 0 and not items:
        return {"error": "page layout changed: total > 0 but no result rows recognised",
                "retryable": False}
    shown_to = rng[1] if rng else len(items)
    return {"total": total, "range": rng, "has_more": shown_to < total, "items": items}


# detail page: normalized label substring -> key (equality tried via startswith order)
_DETAIL_LABELS = [
    ("სტატუსი", "status"),
    ("განაცხადის გამოქვეყნების", None),
    ("პატენტის გამოქვეყნების", None),
    ("საიდენტიფიკაციო ნომერი", "application_number"),
    ("საქმის ნომერი", "case_number"),
    ("განაცხადის ნომერი", "application_number"),
    ("შეტანის თარიღი", "application_date"),
    ("რეგისტრაციის თარიღი", "registration_date"),
    ("რეგისტრირების თარიღი", "registration_date"),
    ("ვადის გასვლის", "expiry_date"),
    ("რეგისტრაციის ნომერი", "registration_number"),
    ("პატენტის ნომერი", "registration_number"),
]
_PERSONAL_LABELS = ("გამომგონებელი", "დიზაინერი", "ავტორი")


def _name_only(value: Optional[str]) -> Optional[str]:
    """'Name (GE), street, city' -> 'Name (GE)' — the address part is dropped."""
    if not value:
        return value
    m = re.match(r"^(.*?\([A-Za-z]{2}\))\s*,", value)
    return m.group(1) if m else value


def _parse_detail(html: str, base: str = "https://www.sakpatenti.gov.ge") -> dict:
    """Parse a ``/search_engine/view/{id}/{N}/`` page into sections + derived fields."""
    if not isinstance(html, str) or "larger-printing" not in html:
        return {"error": "page layout changed: record body ('larger-printing') not found; "
                         "the record may not exist or the page was redesigned",
                "retryable": False}
    body = html.split("larger-printing", 1)[1]
    body = body.split("<!-- Content -->", 1)[0]
    token = re.compile(r'<div class="row title">(.*?)</div>'
                       r'|<div class="row"><div class="col-xs-12">(.*?)</div></div>'
                       r'|<div class="col-xs-5[^"]*"[^>]*>(.*?)</div>', re.S)
    matches = list(token.finditer(body))
    if not matches:
        return {"error": "page layout changed: no labelled rows in record page",
                "retryable": False}
    sections, cur = [], None
    for i, m in enumerate(matches):
        nxt = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        if m.group(1) is not None or m.group(2) is not None:
            cur = {"title": _clean(m.group(1) if m.group(1) is not None else m.group(2)),
                   "fields": []}
            sections.append(cur)
            continue
        label = _clean(m.group(3))
        seg = body[m.end():nxt]
        vm = re.search(r'<div class="col-xs-7[^"]*"[^>]*>(.*)', seg, re.S)
        value = _clean(vm.group(1)) if vm else ""
        if cur is None:
            cur = {"title": "", "fields": []}
            sections.append(cur)
        cur["fields"].append({"label": label, "value": value})

    omitted = set()
    rec = {"title": None, "status": None, "application_number": None, "case_number": None,
           "application_date": None, "registration_date": None, "expiry_date": None,
           "registration_number": None, "owner": None, "applicant": None,
           "representative": None, "classes_nice": [], "classification": None,
           "image_urls": []}
    kept_sections = []
    for sec in sections:
        stitle = sec["title"]
        kept = []
        for f in sec["fields"]:
            label = f["label"]
            nlabel = re.sub(r"^\(\d+\)\s*", "", label).strip()
            value = f["value"]
            if nlabel == "მისამართი":
                omitted.add("address")
                continue
            if any(p in nlabel for p in _PERSONAL_LABELS):
                omitted.add("inventor/designer")
                continue
            kept.append({"label": label, "value": value})
            v = _none_if_missing(value)
            # derived fields
            if stitle.startswith("განმცხადებელი") and nlabel == "სახელი":
                rec["applicant"] = rec["applicant"] or v
            elif stitle.startswith("მფლობელი") and nlabel == "სახელი":
                rec["owner"] = rec["owner"] or v
            elif stitle.startswith("წარმომადგენელი") and nlabel == "სახელი":
                rec["representative"] = rec["representative"] or v
            elif nlabel.startswith("განმცხადებელი"):
                rec["applicant"] = rec["applicant"] or v
            elif nlabel.startswith("მფლობელი"):
                rec["owner"] = rec["owner"] or v
            elif nlabel.startswith("წარმომადგენელი"):
                rec["representative"] = rec["representative"] or v
            elif nlabel == "ნიშნის სიტყვიერი ნაწილი" or nlabel == "დასახელება":
                rec["title"] = rec["title"] or v
            elif "ნიცის კლასიფიკაცია" in nlabel:
                rec["classes_nice"] = _classes(value)
            elif nlabel == "კლასიფიკაცია":
                rec["classification"] = rec["classification"] or v
            else:
                for sub, key in _DETAIL_LABELS:
                    if sub in nlabel:
                        if key:
                            rec[key] = rec[key] or v
                        break
        kept_sections.append({"title": stitle, "fields": kept})
    for k in ("owner", "applicant", "representative"):
        rec[k] = _name_only(rec[k])
    rec["image_urls"] = [urllib.parse.urljoin(base + "/", s)
                         for s in dict.fromkeys(re.findall(
                             r"<img[^>]*\bsrc=\"(/media/[^\"]+)\"", body))]
    rec["sections"] = kept_sections
    rec["omitted_personal_data"] = sorted(omitted)
    return rec


# ── API ───────────────────────────────────────────────────────

class SakpatentiAPI(_BaseAPI):
    """Sakpatenti register search — on-demand single lookups only (see module docstring)."""

    BASE = "https://www.sakpatenti.gov.ge"
    SOURCE = {"name": "Sakpatenti (National Intellectual Property Center of Georgia)",
              "url": "https://www.sakpatenti.gov.ge/ka/search_engine/search/"}
    CACHE_MAX = 128
    CACHE_TTL = 3600.0
    MATCH_MODES = ("contains", "identical", "fuzzy", "pattern")
    PAGE_SIZE = 20

    # kind -> (site object number, {param -> site filter field})
    KINDS = {
        "trademark": (3, {"name": "mark_verbal_element_text", "owner": "owner",
                          "number": "registration_number",
                          "application_number": "transaction_id"}),
        "patent": (1, {"name": "invention_title", "owner": "owner",
                       "number": "publication_number_b",
                       "application_number": "transaction_id"}),
        "design": (4, {"name": "design_design_name", "owner": "owner",
                       "number": "publication_number_b",
                       "application_number": "transaction_id"}),
    }
    _KIND_ALIASES = {"tm": "trademark", "trademarks": "trademark", "mark": "trademark",
                     "patents": "patent", "invention": "patent", "designs": "design"}

    def __init__(self, rate_limit: float = 3.0):
        super().__init__(rate_limit=rate_limit)
        self._cache = OrderedDict()

    # ── transport ──
    def _http_get(self, url: str) -> str:
        """One GET; 'ERROR: ...' string on failure. 4xx (except 429) are not retried."""
        for attempt in range(2):
            self._wait_rate_limit()
            headers = {"User-Agent": self.UA,
                       "Accept": "text/html,application/xhtml+xml",
                       "Accept-Language": "ka,en;q=0.9"}
            if self._cookies:
                headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
            try:
                req = urllib.request.Request(url, headers=headers, method="GET")
                with urllib.request.urlopen(req, timeout=30) as resp:
                    for h in resp.headers.get_all("Set-Cookie") or []:
                        m = re.match(r"([^=]+)=([^;]+)", h.strip())
                        if m:
                            self._cookies[m.group(1)] = m.group(2)
                    return resp.read().decode("utf-8", errors="replace")
            except urllib.error.HTTPError as e:
                if e.code == 429 or e.code >= 500:
                    if attempt == 0:
                        continue
                return f"ERROR: HTTP {e.code} {e.reason}"
            except Exception as e:  # network / timeout
                if attempt == 0:
                    continue
                return f"ERROR: {e}"
        return "ERROR: request failed"

    def _fetch(self, url: str) -> str:
        """Cached GET (LRU, TTL). Only successful responses are cached."""
        now = time.time()
        hit = self._cache.get(url)
        if hit and now - hit[0] < self.CACHE_TTL:
            self._cache.move_to_end(url)
            return hit[1]
        text = self._http_get(url)
        if not text.startswith("ERROR"):
            self._cache[url] = (now, text)
            self._cache.move_to_end(url)
            while len(self._cache) > self.CACHE_MAX:
                self._cache.popitem(last=False)
        return text

    @staticmethod
    def _http_error(text: str) -> dict:
        m = re.search(r"HTTP (\d{3})", text)
        code = int(m.group(1)) if m else None
        retryable = code is None or code == 429 or code >= 500
        return {"error": text, "retryable": retryable}

    # ── input validation ──
    @staticmethod
    def _text_arg(label: str, value) -> tuple:
        if value is None or str(value).strip() == "":
            return "", None
        v = re.sub(r"\s+", " ", str(value)).strip()
        if len(v) < 2:
            return "", {"error": f"{label} must be at least 2 characters"}
        if len(v) > 200:
            return "", {"error": f"{label} is too long (max 200 characters)"}
        if re.search(r"[\x00-\x1f<>]", v):
            return "", {"error": f"{label} contains invalid characters"}
        return v, None

    @staticmethod
    def _number_arg(label: str, value) -> tuple:
        if value is None or str(value).strip() == "":
            return "", None
        v = re.sub(r"\s+", " ", str(value)).strip()
        if not re.fullmatch(r"[\w /.\-]{1,40}", v):
            return "", {"error": f"{label} may contain only letters, digits, space, '/', '-', '.' "
                                 "(max 40 characters)"}
        return v, None

    def _search(self, kind: str, owner="", name="", number="", application_number="",
                page=1, match="contains") -> dict:
        kind = self._KIND_ALIASES.get(str(kind).lower(), str(kind).lower())
        if kind not in self.KINDS:
            return {"error": f"unsupported kind {kind!r}; use one of {sorted(self.KINDS)}"}
        site_no, fieldmap = self.KINDS[kind]
        if match not in self.MATCH_MODES:
            return {"error": f"match must be one of {list(self.MATCH_MODES)}"}
        filters = []  # (param, field, value, mode)
        for param, label, checker in (("name", "name", self._text_arg),
                                      ("owner", "owner", self._text_arg),
                                      ("number", "number", self._number_arg),
                                      ("application_number", "application_number",
                                       self._number_arg)):
            val = {"name": name, "owner": owner, "number": number,
                   "application_number": application_number}[param]
            v, err = checker(label, val)
            if err:
                return err
            if v:
                mode = match if param in ("name", "owner") else "identical"
                filters.append((param, fieldmap[param], v, mode))
        if not filters:
            return {"error": "at least one of owner, name, number, application_number is required"}
        try:
            page = max(1, int(page))
        except (TypeError, ValueError):
            return {"error": "page must be an integer >= 1"}

        pairs = []
        for i, (_p, field, v, mode) in enumerate(filters):
            pairs += [(f"filter{i}", field), (f"filterval{i}", v),
                      (f"filter{i}_extra", "0"), (f"filter{i}_extra", mode)]
        pairs += [("filter_max_no", str(len(filters) - 1)), ("search_type_val", "advanced"),
                  ("page", str(page) if page > 1 else ""), ("search-target", "everywhere"),
                  ("selected_rows", "{}"), ("sm", "0"), ("src", "frm")]
        url = (f"{self.BASE}/ka/search_engine/tmsearch_get_data/{site_no}/?"
               + urllib.parse.urlencode(pairs))

        query = {"kind": kind, "page": page, "match": match}
        query.update({p: v for p, _f, v, _m in filters})
        text = self._fetch(url)
        if text.startswith("ERROR"):
            return {**self._http_error(text), "source": self.SOURCE, "query": query}
        parsed = _parse_results(text, self.BASE)
        if "error" in parsed:
            return {**parsed, "source": self.SOURCE, "query": query}
        by_name = any(p in ("owner", "name") for p, *_ in filters)
        for it in parsed["items"]:
            it["kind"] = kind
            if by_name:
                it["match"] = "name_only"
        return {
            "source": self.SOURCE,
            "query": query,
            "total": parsed["total"],
            "range": list(parsed["range"]) if parsed["range"] else None,
            "has_more": parsed["has_more"],
            "page_size": self.PAGE_SIZE,
            "items": parsed["items"],
            "note": ("Rows are one page of 20, newest first as the site orders them. The "
                     "trademark list does not show the mark's text — use get_record() for it."
                     if kind == "trademark" else
                     "Rows are one page of 20 as the site orders them."),
            "robots_note": ROBOTS_NOTE,
            "warning": WARNING,
        }

    # ── public search methods ──
    def search_trademarks(self, owner: str = "", name: str = "", number: str = "",
                          application_number: str = "", page: int = 1,
                          match: str = "contains") -> dict:
        """Trademarks (სასაქონლო ნიშანი) by owner, mark text (name), registration number
        or application number ('132253/3' or '132253'). One page of 20 rows per call."""
        return self._search("trademark", owner, name, number, application_number, page, match)

    def search_patents(self, owner: str = "", name: str = "", number: str = "",
                       application_number: str = "", page: int = 1,
                       match: str = "contains") -> dict:
        """Patents and utility models (პატენტი) by applicant/owner, invention title (name),
        patent number ('P 2015 6377 B') or case number. Coverage of Georgian-script owner
        names may be partial. One page of 20 rows per call."""
        return self._search("patent", owner, name, number, application_number, page, match)

    def search_designs(self, owner: str = "", name: str = "", number: str = "",
                       application_number: str = "", page: int = 1,
                       match: str = "contains") -> dict:
        """Industrial designs (დიზაინი) by owner, design name, registration number or
        application number. One page of 20 rows per call."""
        return self._search("design", owner, name, number, application_number, page, match)

    def get_record(self, kind: str, id) -> dict:
        """Full record: sections of labelled rows plus derived fields (status, title,
        dates, owner/applicant, representative, Nice classes / classification, image URLs).
        `id` is the numeric part of record_id ('132253' or '132253/3')."""
        kind = self._KIND_ALIASES.get(str(kind).lower(), str(kind).lower())
        if kind not in self.KINDS:
            return {"error": f"unsupported kind {kind!r}; use one of {sorted(self.KINDS)}"}
        m = re.match(r"\s*(\d{1,9})(?:/\d+(?:-\d+)?)?\s*$", str(id))
        if not m:
            return {"error": "id must be the numeric record id, e.g. '132253' or '132253/3'"}
        rid = m.group(1)
        site_no = self.KINDS[kind][0]
        url = f"{self.BASE}/ka/search_engine/view/{rid}/{site_no}/"
        query = {"kind": kind, "id": rid}
        text = self._fetch(url)
        if text.startswith("ERROR"):
            return {**self._http_error(text), "source": self.SOURCE, "query": query}
        rec = _parse_detail(text, self.BASE)
        if "error" in rec:
            return {**rec, "source": self.SOURCE, "query": query}
        rec["kind"] = kind
        rec["detail_url"] = url
        return {"source": self.SOURCE, "query": query, "record": rec,
                "robots_note": ROBOTS_NOTE, "warning": WARNING}


if __name__ == "__main__":
    import json
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ip = SakpatentiAPI()

    def show(title, r):
        print(f"\n=== {title}")
        if "error" in r:
            print("  ERROR:", r["error"], "| retryable:", r.get("retryable"))
            return
        print(f"  total={r['total']} has_more={r['has_more']} shown={len(r['items'])}")
        for it in r["items"][:2]:
            print("  -", json.dumps({k: (str(v)[:70] if v else v) for k, v in it.items()
                                      if k != "fields"}, ensure_ascii=False))

    show("trademarks, owner=ბორჯომი", ip.search_trademarks(owner="ბორჯომი"))
    show("patents, owner=GeoMax (company)", ip.search_patents(owner="GeoMax"))
    show("designs, owner=G&A GROUP (company)", ip.search_designs(owner="G&A GROUP"))
    show("trademark by application number", ip.search_trademarks(application_number="132253/3"))
    rec = ip.get_record("trademark", "132253")
    print("\n=== get_record trademark 132253")
    if "error" in rec:
        print("  ERROR:", rec["error"])
    else:
        r = rec["record"]
        print(" ", {k: r[k] for k in ("title", "status", "application_number", "application_date",
                                      "applicant", "representative", "classes_nice")})
    show("bad input", ip.search_trademarks(owner="x"))
