#!/usr/bin/env python3
"""
higher_courts_api.py — apex courts (Constitutional Court + ECHR)
=================================================================
Two more sources for the Georgia Legal Ecosystem MCP:

  * constcourt.ge      — Constitutional Court of Georgia (საკონსტიტუციო სასამართლო)
  * hudoc.echr.coe.int — European Court of Human Rights (HUDOC), incl. the
                         Georgian translations (language="GEO")
  * hudoc.exec.coe.int — HUDOC-EXEC: Committee of Ministers supervision of the
                         execution of ECHR judgments (status: open/closed,
                         standard/enhanced, leading/repetitive)

Zero dependencies (stdlib only), matching matsne_api.py / court_api.py style.

Authority hierarchy (authority_level, higher = stronger):
  7  — ECHR (supranational; binding on Georgia under the Convention)
  6  — Constitutional Court (can strike down laws)
  5  — Supreme Court Grand Chamber (binding norm interpretation)
  4  — Supreme Court chamber (cassation)
  3  — Appeals court
  2  — First-instance court

Usage:
    from higher_courts_api import ConstitutionalCourtAPI, EchrAPI
    cc = ConstitutionalCourtAPI()
    r = cc.search_acts(intext="საკუთრება")
    act = cc.get_act(15566)

    echr = EchrAPI()
    r = echr.search(respondent="GEO", article="6", doc_type="judgment")
    case = echr.get_case("001-57574")
    st = echr.execution_status(appno="4100/24")
"""

import json
import re
import time
import urllib.parse
from datetime import datetime

from court_api import _BaseAPI, _html_to_text, _convert_date, DATE_FORMATS_HELP

AUTHORITY_CONSTITUTIONAL = 6
AUTHORITY_ECHR = 7

_KA_MONTHS = {"იანვარი": 1, "თებერვალი": 2, "მარტი": 3, "აპრილი": 4, "მაისი": 5,
              "ივნისი": 6, "ივლისი": 7, "აგვისტო": 8, "სექტემბერი": 9, "ოქტომბერი": 10,
              "ნოემბერი": 11, "დეკემბერი": 12}


# ── Constitutional Court of Georgia ───────────────────────────

class ConstitutionalCourtAPI(_BaseAPI):
    """Georgia's Constitutional Court (საკონსტიტუციო სასამართლო)."""

    BASE = "https://www.constcourt.ge"
    QUANTITIES = (10, 20, 50, 100)

    # search-form <select> name → our filter name
    FILTER_FIELDS = {"judge": "judge[]", "collegium": "collegium[]",
                     "defendant": "defendant[]", "result": "result[]",
                     "act_type": "type[]"}

    INTEXT_WARNING = ("constcourt.ge's full-text (intext) search is not deterministic: the "
                      "same query returned different acts and a different number of pages on "
                      "repeated runs (measured 2026-11-20). Treat the list as a sample, not a "
                      "complete result; confirm with fullsearch / number / filters.")

    def __init__(self, rate_limit: float = 0.3):
        super().__init__(rate_limit=rate_limit)
        self._filter_cache = None

    # ── filters (search-form option lists) ──
    def filter_options(self) -> dict:
        """Option lists of the search form's filters: judge, collegium, defendant,
        result, act_type → [{"id", "name"}]. One request, cached per instance."""
        if self._filter_cache is not None:
            return self._filter_cache
        html = self._get("/ka/judicial-acts", {"fullsearch": "საქართველო", "quantity": 10})
        if html.startswith("ERROR"):
            return {"error": html}
        out = self._parse_filter_options(html)
        if not out.get("collegium"):
            return {"error": "filter lists not found on constcourt.ge (layout changed)"}
        self._filter_cache = out
        return out

    @classmethod
    def _parse_filter_options(cls, html: str) -> dict:
        out = {}
        for key, field in cls.FILTER_FIELDS.items():
            m = re.search(r'name="%s"[^>]*>(.*?)</select>' % re.escape(field), html, re.S)
            opts = []
            for v, t in re.findall(r'<option[^>]*value="([^"]*)"[^>]*>(.*?)</option>',
                                   m.group(1) if m else "", re.S):
                name = " ".join(_html_to_text(t).split())
                if v.strip().isdigit() and name:
                    opts.append({"id": int(v), "name": name})
            out[key] = opts
        return out

    def _resolve_filter(self, key: str, values) -> list:
        """ids (int / digit strings) pass through; names are matched against the
        option list (exact, else a unique substring). Raises ValueError."""
        if values in (None, "", []):
            return []
        if not isinstance(values, (list, tuple)):
            values = [values]
        ids, opts = [], None
        for v in values:
            s = " ".join(str(v).split())
            if not s:
                continue
            if s.isdigit():
                ids.append(int(s))
                continue
            if opts is None:
                fo = self.filter_options()
                if "error" in fo:
                    raise ValueError(f"cannot resolve {key} name {s!r}: {fo['error']}")
                opts = fo.get(key, [])
            exact = [o for o in opts if o["name"].lower() == s.lower()]
            subs = exact or [o for o in opts if s.lower() in o["name"].lower()]
            if len(subs) != 1:
                cand = ", ".join(o["name"] for o in subs[:8])
                raise ValueError(f"{key} {s!r} matches {len(subs)} options"
                                 + (f" ({cand})" if cand else "")
                                 + " — pass the id from constitutional_filters")
            ids.append(subs[0]["id"])
        return ids

    def search_acts(self, fullsearch: str = "", intext: str = "", number: str = "",
                    name: str = "", date_from: str = "", date_to: str = "",
                    quantity: int = 20, sort: str = "", page: int = 1,
                    judge=None, collegium=None, defendant=None, result=None,
                    act_type=None, phrase: bool = False) -> dict:
        """
        Search Constitutional Court judicial acts.

        Args:
            fullsearch: search name / number / result (partial matches); claimant
                names appear in act titles ("X v. Parliament of Georgia")
            intext: full-text search inside act texts (NOT deterministic server-side
                — see INTEXT_WARNING); phrase=True asks for the exact phrase
            number: act number (e.g. 'N1/21/1727')
            name: act title / case name
            date_from / date_to: act date; YYYY-MM-DD, DD/MM/YYYY, DD.MM.YYYY…
                (converted to the site's YYYY-MM-DD; DD/MM/YYYY used to give HTTP 404)
            quantity: results per page (10, 20, 50, 100)
            sort: 'desc' (newest first) or 'asc'
            page: page number (1-based)
            judge / collegium / defendant / result / act_type: one or more ids or
                names from filter_options() (e.g. collegium="პლენუმი",
                defendant="საქართველოს პარლამენტი", act_type="გადაწყვეტილება")

        Returns:
            {"items": [{"id", "title", "act_type", "number", "date", "collegium",
                        "judges", "defendants", "result", "summary", "url",
                        "authority_level"}],
             "count", "page", "total_pages", "total_estimate", "has_more"}
        """
        try:
            d_from = _convert_date(date_from, "%Y-%m-%d")
            d_to = _convert_date(date_to, "%Y-%m-%d")
            page = max(1, int(page or 1))
            q = int(quantity or 20)
        except (TypeError, ValueError) as e:
            return {"error": str(e)}
        quantity = min(self.QUANTITIES, key=lambda x: (abs(x - q), x))
        params = [("quantity", quantity)]
        if fullsearch:
            params.append(("fullsearch", fullsearch))
        if intext:
            params += [("intext", intext), ("intextsearch", "intextsearch")]
            if phrase:
                params.append(("searchBy", "phrase"))
        if number:
            params.append(("number", number))
        if name:
            params.append(("nameing", name))
        if d_from:
            params.append(("dateFrom", d_from))
        if d_to:
            params.append(("dateTo", d_to))
        if sort:
            if sort not in ("asc", "desc"):
                return {"error": "sort must be 'asc' or 'desc'"}
            params.append(("sort", sort))
        try:
            for key, val in (("judge", judge), ("collegium", collegium),
                             ("defendant", defendant), ("result", result),
                             ("act_type", act_type)):
                for i in self._resolve_filter(key, val):
                    params.append((self.FILTER_FIELDS[key], i))
        except ValueError as e:
            return {"error": str(e)}
        if len(params) == 1:
            return {"error": "give at least one search criterion (fullsearch, intext, number, "
                             "name, dates or a filter) — constcourt.ge shows nothing for an "
                             "empty search"}
        if page > 1:
            params.append(("page", page))
        url = f"{self.BASE}/ka/judicial-acts?" + urllib.parse.urlencode(params)
        html = self._request(url)
        if html.startswith("ERROR"):
            return {"error": html, "url": url}
        items = self._parse_results(html)
        last_page = self._last_page(html, page)
        out = {"items": items, "count": len(items), "page": page,
               "quantity": quantity, "total_pages": last_page,
               "has_more": page < last_page, "url": url}
        if items:
            out["total_estimate"] = (f"{(last_page - 1) * quantity + 1}–{last_page * quantity}"
                                     if last_page > page else
                                     str((page - 1) * quantity + len(items)))
        elif "legal-act" not in html and "ჩანაწერი ვერ მოიძებნა" not in html \
                and "record not found" not in html.lower():
            return {"error": "constcourt.ge answered without a results list — the layout "
                             "changed or the request was refused; this is NOT 'no results'.",
                    "url": url}
        if intext:
            out["results_unstable"] = True
            out["warning"] = self.INTEXT_WARNING
        return out

    @staticmethod
    def _last_page(html: str, current: int) -> int:
        i = html.find('<ul class="pagination"')
        if i < 0:
            return current
        seg = html[i:html.find("</ul>", i)]
        nums = [int(n) for n in re.findall(r"[?&;]page=(\d+)", seg)]
        nums += [int(n) for n in re.findall(r"<span>(\d+)</span>", seg)]
        return max(nums + [current])

    @staticmethod
    def _ka_date(text: str) -> str:
        m = re.search(r"(\d{1,2})\s+([ა-ჰ]+)\s+(\d{4})", text)
        if m and m.group(2) in _KA_MONTHS:
            try:
                return datetime(int(m.group(3)), _KA_MONTHS[m.group(2)],
                                int(m.group(1))).strftime("%Y-%m-%d")
            except ValueError:
                return ""
        return ""

    def _parse_results(self, html: str) -> list:
        items = []
        for block in re.split(r'<div class="legal-act">', html)[1:]:
            id_m = re.search(r"\?legal=(\d+)", block)
            if not id_m:
                continue
            title = ""
            tm = re.search(r'class="legal-act-title"[^>]*>\s*<a[^>]*>(.*?)</a>', block, re.DOTALL)
            if tm:
                title = _html_to_text(tm.group(1))
            summary, fields = "", {}
            um = re.search(r'<ul class="legal-act-info-list[^"]*"[^>]*>(.*?)</ul>', block, re.DOTALL)
            if um:
                summary = _html_to_text(um.group(1))
                fields = self._summary_fields(um.group(1), summary)
            items.append(dict({
                "id": int(id_m.group(1)),
                "title": title,
                "summary": summary,
                "url": f"{self.BASE}/ka/judicial-acts?legal={id_m.group(1)}",
                "authority_level": AUTHORITY_CONSTITUTIONAL,
            }, **fields))
        return items

    def _summary_fields(self, ul_html: str, summary: str) -> dict:
        """'type | N… | 11 იანვარი 2024 | კოლეგია : judges. მოპასუხე: … შედეგი: …'"""
        lines = [ln.strip() for ln in summary.split("\n") if ln.strip()]
        tt = re.search(r'<li[^>]*title="([^"]*)"', ul_html)
        out = {"act_type": tt.group(1).strip() if tt else "",
               "number": "", "date": "", "collegium": "", "judges": [],
               "defendants": [], "result": ""}
        for ln in lines:
            s = ln.rstrip(" |").strip()
            if not out["number"] and re.match(r"^(N|№)\s*\S*\d", s):
                out["number"] = s
            elif not out["date"] and self._ka_date(s):
                out["date"] = self._ka_date(s)
        cm = re.search(r"<i>(.*?)</i>", ul_html, re.S)
        if cm:
            out["collegium"] = " ".join(_html_to_text(cm.group(1)).split())
        joined = "\n".join(lines)
        jm = re.search(r"\n:\n(.*?)(?:\nმოპასუხე:|\nშედეგი:|$)", joined, re.S)
        if jm:
            out["judges"] = [x.strip(" ,.") for x in jm.group(1).split("\n") if x.strip(" ,.")]
        dm = re.search(r"მოპასუხე:\n(.*?)(?:\nშედეგი:|$)", joined, re.S)
        if dm:
            out["defendants"] = [x.strip(" ,.") for x in dm.group(1).split("\n")
                                 if x.strip(" ,.")]
        rm = re.search(r"შედეგი:\s*(.*)", joined, re.S)
        if rm:
            out["result"] = " ".join(rm.group(1).split())
        return out

    @staticmethod
    def _extract_act_title(html: str) -> str:
        """Title of the act on a detail page.

        The page has two H1s: the site header ("საქართველოს საკონსტიტუციო
        სასამართლო") and the act title inside #printablePageContent. Picking
        the first H1 made every constitutional_get_act return the site name.
        """
        m = re.search(r'id="printablePageContent"[^>]*>.*?<h1[^>]*>(.*?)</h1>',
                      html, re.DOTALL)
        if m:
            return _html_to_text(m.group(1)).strip()
        h1s = re.findall(r'<h1[^>]*>(.*?)</h1>', html, re.DOTALL)
        return _html_to_text(h1s[1]).strip() if len(h1s) > 1 else ""

    @staticmethod
    def _extract_act_meta(html: str) -> dict:
        """Source-file link (.docx/.doc/.pdf as published), the court's own
        citation string ("ციტირება") and related acts from the detail page."""
        out = {}
        fm = re.search(r'<a[^>]*title="ჩამოტვირთვა[^"]*"[^>]*href="([^"]+)"', html) or \
            re.search(r'href="(https?://www\.constcourt\.ge/uploads/documents/[^"]+)"', html)
        if fm:
            out["source_file_url"] = fm.group(1)
        cm = re.search(r"<h3>ციტირება</h3>\s*<li>\s*<p>(.*?)</p>", html, re.S)
        if cm:
            out["citation"] = " ".join(_html_to_text(cm.group(1)).split())
        rel = re.search(r'id="conActsInnerSideInnerUl">(.*?)</ul>\s*</li>', html, re.S)
        if rel:
            out["related_acts"] = [
                {"id": int(i), "title": " ".join(_html_to_text(t).split())}
                for i, t in re.findall(r'\?legal=(\d+)">(.*?)</a>', rel.group(1), re.S)]
        return out

    def get_act(self, legal_id: int) -> dict:
        """
        Get a full Constitutional Court act by its legal id.

        Returns:
            {"id", "title", "text", "url", "authority_level", "source_file_url",
             "citation", "related_acts"} or {"error", "not_found"?}
        """
        try:
            legal_id = int(str(legal_id).strip())
        except (TypeError, ValueError):
            return {"error": f"legal_id must be numeric (got {legal_id!r})"}
        url = f"{self.BASE}/ka/judicial-acts?legal={legal_id}"
        html = self._get("/ka/judicial-acts", {"legal": legal_id})
        if html.startswith("ERROR"):
            if "404" in html:
                return {"error": f"no Constitutional Court act with legal id {legal_id}",
                        "not_found": True, "url": url}
            return {"error": html, "url": url}
        if 'id="printablePageContent"' not in html:
            return {"error": f"act {legal_id}: the act text block was not found (not found or "
                             "layout changed)", "url": url}
        text = self._extract_act_text(html)
        if not text.strip():
            return {"error": f"act {legal_id} has no text on the page", "url": url}
        out = {
            "id": legal_id,
            "title": self._extract_act_title(html),
            "text": text,
            "url": url,
            "authority_level": AUTHORITY_CONSTITUTIONAL,
        }
        out.update(self._extract_act_meta(html))
        return out

    def _extract_act_text(self, html: str) -> str:
        m = re.search(r'<div[^>]*id="printablePageContent"[^>]*>', html)
        if not m:
            return _html_to_text(html)
        i = m.end()
        depth = 1
        end = -1
        k = i
        while k < len(html) - 6:
            if html[k:k + 4] == "<div":
                depth += 1
            elif html[k:k + 6] == "</div>":
                depth -= 1
                if depth == 0:
                    end = k
                    break
            k += 1
        if end < 0:
            return _html_to_text(html[i:])
        return _html_to_text(html[i:end])


# ── European Court of Human Rights (HUDOC) ───────────────────

class EchrAPI(_BaseAPI):
    """European Court of Human Rights case law via the HUDOC database."""

    BASE = "https://hudoc.echr.coe.int"
    EXEC_BASE = "https://hudoc.exec.coe.int"

    # HUDOC sits behind Cloudflare bot management. A browser User-Agent that does
    # NOT also send the matching Sec-CH-UA client hints (or a non-browser UA such as
    # "Python-urllib/3.x") is answered with a managed challenge: HTTP 403 +
    # "Cf-Mitigated: challenge" — even though the same URL returns 200 to curl.
    # Measured 2026-09-25: bare Chrome UA → 403 · Chrome UA + sec-ch-ua* → 200 ·
    # "curl/8.5.0" → 200 · "Python-urllib/3.13" → 403. So: keep UA and client
    # hints consistent, and fall back to a plain UA only if challenged anyway.
    UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36")
    EXTRA_HEADERS = {
        "sec-ch-ua": '"Chromium";v="125", "Not.A/Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "Referer": "https://hudoc.echr.coe.int/",
    }
    FALLBACK_UA = "curl/8.5.0"

    SELECT = ("itemid,docname,doctype,doctypebranch,application,appno,conclusion,"
              "importance,originatingbody,typedescription,kpdate,kpdateAsText,"
              "judgementdate,decisiondate,article,documentcollectionid,"
              "languageisocode,extractedappno,respondent,ecli")

    # doc_type filter → HUDOC doctype prefix. English/French originals use the
    # HE* codes; translations use H<KIND><LANG> (e.g. HJUDGEO, HDECGEO).
    DOC_TYPES = {"judgment": ("HEJUD", "HJUD"), "decision": ("HEDEC", "HDEC"),
                 "communicated": ("HECOM", None), "legal_summary": ("CLIN", None)}
    DOC_TYPE_NAMES = {"HEJUD": "judgment", "HEDEC": "decision", "HECOM": "communicated case",
                      "CLIN": "legal summary", "HEJP9": "judgment (Protocol 9)",
                      "HERES": "resolution", "HEADV": "advisory opinion"}
    IMPORTANCE = {"1": "key case", "2": "high", "3": "medium", "4": "low"}

    def __init__(self, rate_limit: float = 0.5):
        # HUDOC rate-limits aggressively — use a slightly higher delay
        super().__init__(rate_limit=rate_limit)

    @staticmethod
    def _q(value: str) -> str:
        return str(value).replace('"', " ").strip()

    def _build_query(self, respondent="", article="", appno="", text="",
                     language="ENG", doc_type="", importance="", date_from="",
                     date_to="", key_cases_only=False) -> str:
        parts = ["contentsitename:ECHR"]
        parts.append("(NOT (doctype:PR OR doctype:HFCOMOLD OR doctype:HECOMOLD))")
        if language:
            parts.append(f'((languageisocode:"{self._q(language).upper()}"))')
        if respondent:
            parts.append(f'((respondent:"{self._q(respondent).upper()}"))')
        if article:
            parts.append(f'((article:"{self._q(article)}"))')
        if appno:
            parts.append(f'((appno:"{self._q(appno)}"))')
        if text:
            # HUDOC free text is a bare quoted term — `text:"…"` is not a field and
            # silently matched nothing (audit 2026-11-20: always 0 results)
            parts.append(f'("{self._q(text)}")')
        if doc_type:
            orig, trans = self.DOC_TYPES[doc_type]
            lang = self._q(language).upper()
            if trans and lang and lang not in ("ENG", "FRE"):
                parts.append(f"(doctype:{trans}{lang})")
            elif trans and not lang:
                parts.append(f"(doctype:{orig} OR doctype:{trans}GEO)")
            else:
                parts.append(f"(doctype:{orig})")
        if key_cases_only:
            importance = "1"
        if importance:
            parts.append(f'(importance:"{importance}")')
        if date_from or date_to:
            lo = f"{date_from}T00:00:00.0Z" if date_from else "1959-01-01T00:00:00.0Z"
            hi = f"{date_to}T00:00:00.0Z" if date_to else "2100-01-01T00:00:00.0Z"
            parts.append(f'(kpdate>="{lo}" AND kpdate<="{hi}")')
        return " AND ".join(parts)

    def search(self, respondent: str = "", article: str = "", appno: str = "",
               text: str = "", language: str = "ENG",
               start: int = 0, length: int = 20, query: str = "",
               sort: str = "kpdate Descending", doc_type: str = "",
               importance: str = "", date_from: str = "", date_to: str = "",
               key_cases_only: bool = False) -> dict:
        """
        Search ECHR case law in HUDOC.

        Args:
            respondent: respondent state code (e.g. 'GEO' for Georgia)
            article: Convention article (e.g. '6', '6-1', '8', 'P1-1')
            appno: application number (e.g. '26134/19')
            text: free-text keyword or phrase (searched in the full text)
            language: 'ENG', 'FRE', or a translation language — 'GEO' gives the
                Georgian translations / legal summaries (most made by the Supreme
                Court of Georgia's Human Rights Centre; unofficial); '' = any
            doc_type: '' (all) | 'judgment' | 'decision' | 'communicated' |
                'legal_summary'
            importance: '1' (key case) … '4' (low); key_cases_only=True ≡ '1'
            date_from / date_to: document date range (YYYY-MM-DD, DD/MM/YYYY …)
            start / length: pagination (length ≤ 500)
            query: raw HUDOC query string (overrides the structured filters)
            sort: HUDOC sort expression, default 'kpdate Descending' (newest first);
                  sort="" = HUDOC relevance ranking (not re-verified 2026-11-20)

        Returns:
            {"total": int, "items": [...], "query": str} — each item has
            "doc_type" (judgment/decision/…), "date" (judgment/decision date when
            HUDOC has one, else the publication date) and "publication_date".
        """
        doc_type = (doc_type or "").strip().lower()
        if doc_type and doc_type not in self.DOC_TYPES:
            return {"error": f"unknown doc_type {doc_type!r}; use one of "
                             f"{', '.join(self.DOC_TYPES)}"}
        importance = str(importance or "").strip()
        if importance and importance not in self.IMPORTANCE:
            return {"error": "importance must be 1 (key case), 2, 3 or 4"}
        try:
            d_from = _convert_date(date_from, "%Y-%m-%d")
            d_to = _convert_date(date_to, "%Y-%m-%d")
            start = max(0, int(start or 0))
            length = max(1, min(int(length or 20), 500))
        except (TypeError, ValueError) as e:
            return {"error": str(e)}
        if language and not re.fullmatch(r"[A-Za-z]{3}", str(language).strip()):
            return {"error": "language must be a 3-letter HUDOC code such as ENG, FRE, GEO"}
        q = query or self._build_query(respondent, article, appno, text, language,
                                       doc_type, importance, d_from, d_to, key_cases_only)
        url = (f"{self.BASE}/app/query/results"
               f"?query={urllib.parse.quote(q)}"
               f"&select={urllib.parse.quote(self.SELECT)}"
               f"&sort={urllib.parse.quote(sort)}"
               f"&start={start}&length={length}")
        raw = self._request_hudoc(url)
        if raw.startswith("ERROR"):
            return {"error": raw, "hint": self._error_hint(raw), "query": q}
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return {"error": "Invalid JSON from HUDOC (likely rate-limited) — wait a few "
                             "seconds and retry once", "raw": raw[:200]}
        results = data.get("results") or []
        items = [self._normalize(r.get("columns") or {}) for r in results]
        total = data.get("resultcount", len(items))
        return {"total": total, "items": items, "query": q,
                "has_more": start + len(items) < (total or 0)}

    def _error_hint(self, raw: str) -> str:
        if "403" in raw and "challenge" in str(self.last_headers or {}).lower():
            return ("HUDOC answered with a Cloudflare bot challenge (403 + Cf-Mitigated: "
                    "challenge) — not 'no results'; retry later.")
        if "404" in raw:
            return ("HUDOC answers 404 when it rate-limits bursts — pause a few seconds and "
                    "retry once; call HUDOC tools sequentially.")
        return ""

    def _request_hudoc(self, url: str, accept_json: bool = True) -> str:
        """
        GET a HUDOC URL with a one-shot Cloudflare fallback.

        If the browser-consistent header set is still challenged (HTTP 403 with
        'Cf-Mitigated: challenge'), retry once as a plain non-browser client —
        HUDOC/Cloudflare answers 200 to those instead of a challenge page.
        """
        raw = self._request(url, accept_json=accept_json)
        if raw.startswith("ERROR") and "403" in raw:
            self.UA = self.FALLBACK_UA       # instance attr shadows the class attr
            self.EXTRA_HEADERS = {}
            try:
                raw = self._request(url, accept_json=accept_json, retries=1)
            finally:
                del self.UA
                del self.EXTRA_HEADERS
        return raw

    @staticmethod
    def _hudoc_date(value) -> str:
        """'03/02/2026 00:00:00' (DD/MM/YYYY) or '2026-02-03T00:00:00' → ISO date."""
        s = str(value or "").strip()
        m = re.match(r"(\d{2})/(\d{2})/(\d{4})", s)
        if m:
            return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
        m = re.match(r"(\d{4}-\d{2}-\d{2})", s)
        return m.group(1) if m else ""

    def _doc_type_name(self, doctype: str) -> str:
        dt = (doctype or "").upper()
        if dt in self.DOC_TYPE_NAMES:
            return self.DOC_TYPE_NAMES[dt]
        for prefix, name in (("HJUD", "judgment (translation)"),
                             ("HDEC", "decision (translation)")):
            if dt.startswith(prefix):
                return name
        return dt.lower()

    def _normalize(self, columns: dict) -> dict:
        itemid = columns.get("itemid", "")
        kpdate = self._hudoc_date(columns.get("kpdate"))
        judged = self._hudoc_date(columns.get("judgementdate"))
        decided = self._hudoc_date(columns.get("decisiondate"))
        importance = str(columns.get("importance") or "")
        doctype = columns.get("doctype", "") or ""
        return {
            "itemid": itemid,
            "title": columns.get("docname", ""),
            "appno": columns.get("appno") or columns.get("extractedappno", ""),
            "respondent": columns.get("respondent", ""),
            "conclusion": columns.get("conclusion", ""),
            "importance": importance,
            "importance_label": self.IMPORTANCE.get(importance, ""),
            "doc_type": self._doc_type_name(doctype),
            "doctype_code": doctype,
            "formation": columns.get("doctypebranch", "") or "",
            "type": self._doc_type_name(doctype),     # kept for backward compatibility
            "date": judged or decided or kpdate,
            "judgment_date": judged,
            "decision_date": decided,
            "publication_date": kpdate,
            "articles": [a for a in (columns.get("article") or "").split(";") if a],
            "language": columns.get("languageisocode", ""),
            "ecli": columns.get("ecli", ""),
            "authority_level": AUTHORITY_ECHR,
            "url": (f"{self.BASE}/eng#%7B%22itemid%22%3A%5B%22{itemid}%22%5D%7D"),
            "full_text_url": f"{self.BASE}/app/conversion/docx/html/body?library=ECHR&id={itemid}",
        }

    def get_case(self, itemid: str) -> dict:
        """
        Get the full text of an ECHR document by its HUDOC itemid ('001-57574').

        Returns:
            {"itemid", "text", "url", "authority_level"} or {"error", "not_found"?}
            An unknown itemid is an error (HUDOC answers it with an empty body).
        """
        itemid = str(itemid or "").strip()
        if not re.fullmatch(r"\d{3}-\d{1,7}", itemid):
            return {"error": f"invalid HUDOC itemid {itemid!r} — expected the form "
                             "'001-57574' (from echr_search results)"}
        url = f"{self.BASE}/app/conversion/docx/html/body?library=ECHR&id={itemid}"
        html = self._request_hudoc(url, accept_json=False)
        if html.startswith("ERROR"):
            return {"error": html, "hint": self._error_hint(html), "itemid": itemid}
        text = _html_to_text(html)
        if not text.strip():
            return {"error": f"HUDOC returned no text for {itemid}: unknown itemid, or a "
                             "document HUDOC holds without a text version (some recent "
                             "French items, notices). Check the itemid with echr_search.",
                    "not_found": True, "itemid": itemid,
                    "url": f"{self.BASE}/eng#%7B%22itemid%22%3A%5B%22{itemid}%22%5D%7D"}
        return {
            "itemid": itemid,
            "text": text,
            "url": f"{self.BASE}/eng#%7B%22itemid%22%3A%5B%22{itemid}%22%5D%7D",
            "authority_level": AUTHORITY_ECHR,
        }

    # ── HUDOC-EXEC: execution of judgments ─────────────────────

    EXEC_SELECT = ("itemid,exectitle,execstate,execappno,execisclosed,exectype,"
                   "execsupervision,execdocumenttypecollection,execjudgmentdate,"
                   "execlanguage,execidentifier,execreference")
    EXEC_SUPERVISION = {"STAND": "standard supervision", "ENH": "enhanced supervision",
                        "CLOSED": "closed"}
    EXEC_TYPE = {"L": "leading case", "R": "repetitive case"}

    def execution_status(self, appno: str = "", respondent: str = "GEO",
                         text: str = "", start: int = 0, length: int = 20) -> dict:
        """
        Execution of an ECHR judgment under Committee of Ministers supervision
        (HUDOC-EXEC, hudoc.exec.coe.int): whether the case is still pending or
        closed, standard vs enhanced supervision, leading vs repetitive, and the
        related documents (action plans/reports, decisions, resolutions).

        Args:
            appno: application number of the judgment ('4100/24') — best key
            respondent: state code (default 'GEO')
            text: free text (e.g. the case name 'Ramishvili')
        Returns:
            {"cases": [{"title", "appno", "judgment_date", "status", "supervision",
                        "case_type", ...}], "documents": [...], "total", "query"}
        """
        if not appno and not text:
            return {"error": "give appno (best) or text (case name)"}
        try:
            start = max(0, int(start or 0))
            length = max(1, min(int(length or 20), 100))
        except (TypeError, ValueError) as e:
            return {"error": str(e)}
        parts = ["contentsitename:EXEC"]
        if respondent:
            parts.append(f'(execstate:"{self._q(respondent).upper()}")')
        if appno:
            parts.append(f'(execappno:"{self._q(appno)}")')
        if text:
            parts.append(f'("{self._q(text)}")')
        q = " AND ".join(parts)
        url = (f"{self.EXEC_BASE}/app/query/results?query={urllib.parse.quote(q)}"
               f"&select={urllib.parse.quote(self.EXEC_SELECT)}&sort="
               f"&start={start}&length={length}")
        raw = self._request_hudoc(url)
        if raw.startswith("ERROR"):
            return {"error": raw, "hint": self._error_hint(raw), "query": q}
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return {"error": "Invalid JSON from HUDOC-EXEC", "raw": raw[:200]}
        return self._parse_exec(data, q)

    def _parse_exec(self, data: dict, q: str) -> dict:
        cases, docs = [], []
        for r in data.get("results") or []:
            c = r.get("columns") or {}
            coll = (c.get("execdocumenttypecollection") or "").split(";")
            closed = str(c.get("execisclosed") or "").lower()
            row = {
                "title": c.get("exectitle", ""),
                "appno": c.get("execappno", ""),
                "respondent": c.get("execstate", ""),
                "judgment_date": self._hudoc_date(c.get("execjudgmentdate")),
                "status": "closed" if closed == "true" else
                          ("pending" if closed == "false" else ""),
                "supervision": self.EXEC_SUPERVISION.get(c.get("execsupervision", ""),
                                                         c.get("execsupervision", "")),
                "case_type": self.EXEC_TYPE.get(c.get("exectype", ""), c.get("exectype", "")),
                "language": c.get("execlanguage", ""),
                "collection": [x for x in coll if x and x != "all"],
            }
            ident = c.get("execidentifier") or c.get("itemid")
            if ident:
                row["id"] = ident
                row["url"] = (f"{self.EXEC_BASE}/eng#%7B%22EXECIdentifier%22%3A%5B%22"
                              f"{urllib.parse.quote(str(ident))}%22%5D%7D")
            (cases if "CEC" in coll else docs).append(row)
        return {"total": data.get("resultcount", len(cases) + len(docs)),
                "cases": cases, "documents": docs, "query": q,
                "source": {"name": "HUDOC-EXEC (Council of Europe, Department for the "
                                   "Execution of Judgments)", "url": f"{self.EXEC_BASE}/"},
                "note": ("status 'pending' = the Committee of Ministers still supervises "
                         "execution; 'closed' = a final resolution ended supervision. "
                         "Case rows come in English and French versions.")}


# ── CLI Test ──────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    print("=" * 60)
    print("HIGHER COURTS API — LIVE TEST")
    print("=" * 60)
    fails = []

    def check(name, cond):
        print(("  OK   " if cond else "  FAIL ") + name)
        if not cond:
            fails.append(name)

    cc = ConstitutionalCourtAPI()

    print("\n[constcourt] Search acts (intext=საკუთრება):")
    r = cc.search_acts(intext="საკუთრება", quantity=5)
    if "error" not in r:
        print(f"  Count: {r['count']}  pages: {r['total_pages']}")
        for it in r["items"][:3]:
            print(f"  [{it['authority_level']}] {it['id']} | {it['date']} | {it['number']} | "
                  f"{it['title'][:50]}")
        check("intext search flagged unstable", r.get("results_unstable") is True)
    else:
        print("  Error:", r["error"])
        fails.append("constcourt intext")

    print("\n[constcourt] DD/MM/YYYY dates (used to 404):")
    r2 = cc.search_acts(date_from="01/12/2023", date_to="31/12/2023", quantity=50)
    check("DD/MM/YYYY date range returns acts", "error" not in r2 and r2["count"] > 0)

    print("\n[constcourt] Full act (sample):")
    if "error" not in r and r["items"]:
        act = cc.get_act(r["items"][0]["id"])
        if "error" not in act:
            print(f"  Chars: {len(act['text'])}  file: {act.get('source_file_url')}")
            print(f"  Citation: {act.get('citation', '')[:100]}")
    check("unknown act → error", "error" in cc.get_act(99999999))

    echr = EchrAPI(rate_limit=1.5)

    print("\n[echr] Search (respondent=GEO, article=6, judgments):")
    er = echr.search(respondent="GEO", article="6", length=3, doc_type="judgment")
    if "error" not in er:
        print(f"  Total: {er['total']}")
        for it in er["items"]:
            print(f"  {it['date']} | {it['doc_type']} | {it['title'][:50]} | {it['appno']}")
        check("doc_type judgment → only judgments",
              all(i["doc_type"] == "judgment" for i in er["items"]))
    else:
        print("  Error:", er["error"])
        fails.append("echr search")

    time.sleep(2)
    print("\n[echr] Free text (used to return 0 always):")
    et = echr.search(respondent="GEO", text="Merabishvili", length=2)
    check("free text finds documents", "error" not in et and et["total"] > 0)

    time.sleep(2)
    print("\n[echr] Georgian translations:")
    eg = echr.search(language="GEO", respondent="GEO", length=2)
    check("language=GEO returns translations", "error" not in eg and eg["total"] > 0)

    time.sleep(2)
    check("bad itemid → error", "error" in echr.get_case("999-000000"))

    time.sleep(2)
    print("\n[echr-exec] Execution status:")
    ex = echr.execution_status(appno="4100/24")
    if "error" not in ex:
        for c in ex["cases"][:2]:
            print(f"  {c['title']} | {c['status']} | {c['supervision']} | {c['case_type']}")
    check("execution status found", "error" not in ex and bool(ex["cases"]))

    print("\nFAILED: " + ", ".join(fails) if fails else "\nAll tests passed!")
    sys.exit(1 if fails else 0)
