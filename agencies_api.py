#!/usr/bin/env python3
"""
agencies_api.py — decisions of specialised Georgian bodies (quasi-jurisprudence)
=================================================================================
Published decisions of administrative / quasi-judicial / advisory bodies that
Georgian practitioners cite next to court practice. Zero dependencies (stdlib
only), same style as court_api.py / parliament_api.py; all classes subclass
court_api._BaseAPI (rate-limit >= 0.3 s, cookies, retries).

Reverse-engineered 2026-10-29.

  Body                                        Class                        Source
  ------------------------------------------  ---------------------------  ------------------------------
  MoF Dispute Resolution Council              TaxDisputeCouncilAPI         infohubapi.rs.ge  (JSON API)
    (ფინანსთა სამინისტროსთან არსებული დავების განხილვის საბჭო) — 4.8k decisions, decided 2018→
  Revenue Service dispute decisions           RevenueServiceDisputeAPI     infohubapi.rs.ge  (JSON API)
    (შემოსავლების სამსახურის დავების განხილვის საბჭო) — 6.8k orders, decided 2016→
  MoF public tax rulings + RS situational     TaxGuidanceAPI               infohubapi.rs.ge  (JSON API)
    guides (საჯარო გადაწყვეტილება / სიტუაციური სახელმძღვანელო)
  Competition & Consumer Protection Agency    CompetitionAgencyAPI         gcca.gov.ge       (HTML + PDF)
  Public Defender (Ombudsman)                 PublicDefenderAPI            ombudsman.ge      (HTML + PDF)
  State Procurement Dispute Resolution Council ProcurementDisputeAPI       tenders.procurement.gov.ge/dispute
  Georgian Bar Association Ethics Commission  BarEthicsAPI                 gba.ge            (HTML + PDF)
    + Supreme Court Disciplinary Chamber decisions on lawyers, ethics recommendations

Regulators (Communications Commission, National Bank, GNERC, High Council of
Justice, Civil Service Bureau) live in regulators_api.py. Not implemented here:
the Personal Data Protection Service (pdps.ge / personaldata.ge no longer
resolve — the function moved to the State Audit Office, see sao_api.py);
competition.ge does not resolve (the agency is gcca.gov.ge); rs.ge advance
rulings (InfoHub type 3/791 is not public).

Completeness contract: every list result carries ``complete`` (True = every
matching item was seen, so ``total`` is exact) and ``truncated`` (True = a
crawl/page limit stopped the scan early — more matches may exist). ``total`` is
None when it is not known.

InfoHub endpoints (GET, JSON; header ``languageCode: ka`` is REQUIRED —
without it the API answers "Value cannot be null."):
  /api/documents/search?q=&types=&skip=&take=(<99)&...   — search
  /api/documents/search/types?...                        — type tree with counts
  /api/documents/{id}/details                            — full document (HTML)
  /api/documents/{uniqueKey}/details-by-key              — same, by GUID
  /api/documents/{id}/export/pdf                         — rendered PDF
  /api/documents/{id}/files/{file}/download              — attached file
  (/api/documents/{id} itself is 401 — use /details)

Authority representation
------------------------
All items carry ``authority_level = 1`` (AUTHORITY_ADMIN_BODY): below
first-instance courts (2) because every one of these decisions is reviewable by
the common courts, yet above plain doctrine. ``kind`` tells the agent *what*
sort of body spoke — "administrative_body" (state agencies & dispute councils;
binding on the parties / the agency), "advisory_body" (Public Defender —
recommendations, not binding) or "self_regulatory_body" (Bar ethics). ``binding``
is a short human-readable qualifier and ``doc_type`` the concrete act type.

Usage:
    from agencies_api import TaxDisputeCouncilAPI
    mof = TaxDisputeCouncilAPI()
    r = mof.search("დღგ ჩათვლა", page=1)
    d = mof.get_decision(r["items"][0]["id"])
"""

import html as _html_lib
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import date as _date, timedelta as _timedelta
from typing import Optional

from court_api import _BaseAPI, _html_to_text

AUTHORITY_ADMIN_BODY = 1

_KA_MONTHS = {
    "იანვარი": 1, "თებერვალი": 2, "მარტი": 3, "აპრილი": 4, "მაისი": 5, "ივნისი": 6,
    "ივლისი": 7, "აგვისტო": 8, "სექტემბერი": 9, "ოქტომბერი": 10, "ნოემბერი": 11,
    "დეკემბერი": 12,
}


def _clean(fragment: str) -> str:
    """HTML fragment → single-line text."""
    if not fragment:
        return ""
    text = _html_lib.unescape(re.sub(r"<[^>]+>", " ", fragment))
    return re.sub(r"\s+", " ", text).strip()


def _norm_date(value: str) -> str:
    """Many Georgian date shapes → 'YYYY-MM-DD' (returns input if unknown)."""
    if not value:
        return ""
    v = _clean(value).replace(",", " ")
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", v)
    if m:
        return m.group(0)
    m = re.match(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})", v)
    if m:
        return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    parts = v.split()
    day = year = month = None
    for p in parts:
        if p in _KA_MONTHS:
            month = _KA_MONTHS[p]
        elif p.isdigit() and len(p) == 4:
            year = int(p)
        elif p.isdigit():
            day = int(p)
    if day and month and year:
        return f"{year}-{month:02d}-{day:02d}"
    return v


def _to_ddmmyyyy(iso: str) -> str:
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", iso or "")
    return f"{m.group(3)}.{m.group(2)}.{m.group(1)}" if m else (iso or "")


def _check_iso(value: str, name: str) -> Optional[str]:
    """None if value is '' or a real 'YYYY-MM-DD' date, else an error message."""
    if not value:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            _date.fromisoformat(value)
            return None
        except ValueError:
            pass
    return f"{name} must be a real date in YYYY-MM-DD form, got {value!r}"


def _dedupe(items: list, key: str) -> list:
    seen, out = set(), []
    for it in items:
        k = it.get(key)
        if k not in seen:
            seen.add(k)
            out.append(it)
    return out


class _AgencyBase(_BaseAPI):
    """_BaseAPI + form-POST / custom headers (the shared _request only does JSON)."""

    BASE = ""
    BODY = ""              # human-readable body name (Georgian)
    KIND = "administrative_body"
    BINDING = ""

    def _fetch(self, url: str, data: Optional[dict] = None,
               headers: Optional[dict] = None, retries: int = 2) -> str:
        self._wait_rate_limit()
        hdrs = {
            "User-Agent": self.UA,
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "ka,en;q=0.9",
        }
        hdrs.update(self.EXTRA_HEADERS)
        if headers:
            hdrs.update(headers)
        if self._cookies:
            hdrs["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        body = None
        if data is not None:
            body = urllib.parse.urlencode(data).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        for attempt in range(retries + 1):
            try:
                req = urllib.request.Request(url, data=body, headers=hdrs,
                                             method="POST" if body is not None else "GET")
                with urllib.request.urlopen(req, timeout=60) as resp:
                    for header in resp.headers.get_all("Set-Cookie") or []:
                        m = re.match(r"([^=]+)=([^;]+)", header.strip())
                        if m:
                            self._cookies[m.group(1)] = m.group(2)
                    return resp.read().decode("utf-8", errors="replace")
            except urllib.error.HTTPError as e:
                # 4xx (except timeout / rate limit) will not change on retry; keep
                # the start of the body — APIs explain validation errors there
                if attempt < retries and (e.code >= 500 or e.code in (408, 429)):
                    time.sleep(1 * (attempt + 1))
                    continue
                try:
                    detail = e.read().decode("utf-8", errors="replace")[:300].strip()
                except Exception:  # noqa: BLE001
                    detail = ""
                return f"ERROR: {e}" + (f" — {detail}" if detail else "")
            except Exception as e:  # noqa: BLE001 — mirror _BaseAPI behaviour
                if attempt < retries:
                    time.sleep(1 * (attempt + 1))
                    continue
                return f"ERROR: {e}"

    def _item(self, **kw) -> dict:
        item = {
            "id": None, "title": "", "date": "", "number": "", "url": "",
            "pdf_url": None, "body": self.BODY,
            "authority_level": AUTHORITY_ADMIN_BODY, "kind": self.KIND,
            "binding": self.BINDING, "doc_type": "",
        }
        item.update(kw)
        return item

    @staticmethod
    def _abs(base: str, href: str) -> str:
        return urllib.parse.urljoin(base, _html_lib.unescape(href or ""))


# ══════════════════════════════════════════════════════════════
#  InfoHub (Revenue Service knowledge hub) — tax disputes & guidance
# ══════════════════════════════════════════════════════════════

class _InfoHubAPI(_AgencyBase):
    """infohub.rs.ge — Revenue Service 'Information & Methodology Hub' JSON API.

    Date semantics (verified 2026-11-20): ``receiptDateFrom/To`` filter the
    decision/act date (``receiptDate``, inclusive both ends); ``fromDate/toDate``
    filter the date the document was uploaded to the hub (``createDate``; toDate
    is a 00:00 cut-off, i.e. exclusive). The 2016-2021 dispute archive was bulk-
    uploaded Dec 2022 - Feb 2023, so the two differ a lot. Results come back in
    upload order (newest upload first), not strictly by decision date.
    """

    BASE = "https://infohubapi.rs.ge/api"
    SITE = "https://infohub.rs.ge/ka"
    EXTRA_HEADERS = {"languageCode": "ka"}  # mandatory
    TAKE_MAX = 98                            # server: take must be < 99

    TYPES = {}             # name → InfoHub document-type id (int) or list of ids
    DEFAULT_TYPE = None
    ALL_SUBTYPES = False   # search nested sub-types (situational guides are nested)
    # type ids get_decision() accepts (None = any InfoHub document)
    ACCEPT_TYPES = None
    WRONG_TYPE_HINT = ""

    # documentDecisionContent ids (outcome of a dispute)
    OUTCOMES = {
        1: "დაკმაყოფილდა",               # upheld
        2: "არ დაკმაყოფილდა",            # rejected
        3: "ნაწილობრივ დაკმაყოფილდა",    # partly upheld
        4: "განუხილველად დარჩა",         # left without consideration
        5: "საჩივრის თაობაზე",           # procedural ruling "on the complaint"
    }

    def _api(self, path: str, params: Optional[dict] = None):
        url = f"{self.BASE}/{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params, doseq=True)
        raw = self._fetch(url, headers={"Accept": "application/json"})
        if raw.startswith("ERROR"):
            return {"error": f"InfoHub request failed: {raw}"}
        if not raw.strip():
            # the API answers a missing id with HTTP 204 + empty body
            return {"error": "document not found", "not_found": True}
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"error": "InfoHub returned non-JSON (structure changed?)", "raw": raw[:200]}

    def _doc_type_name(self, d: dict) -> str:
        return (d.get("type") or {}).get("name") or ""

    @staticmethod
    def _type_ids(d: dict) -> set:
        t = d.get("type") or {}
        ids = {t.get("id"), t.get("parentId"), (d.get("baseType") or {}).get("id")}
        ids.discard(None)
        return ids

    def _normalize(self, d: dict) -> dict:
        key = d.get("uniqueKey")
        outcome = (d.get("documentDecisionContent") or {}).get("name")
        return self._item(
            id=d.get("id"),
            title=_clean(d.get("name")),
            date=(d.get("receiptDate") or d.get("publishDate") or d.get("createDate") or "")[:10],
            published=(d.get("createDate") or "")[:10],
            number=(d.get("documentNumber") or "").strip(),
            url=f"{self.SITE}/workspace/document/{key}" if key else "",
            pdf_url=f"{self.BASE}/documents/{d.get('id')}/export/pdf" if d.get("id") else None,
            doc_type=self._doc_type_name(d),
            summary=_html_to_text(d.get("additionalDescription") or "")[:1500],
            outcome=outcome,
            status=(d.get("status") or {}).get("name"),
            unique_key=key,
        )

    def _resolve_types(self, doc_type: Optional[str]):
        """→ (list of type ids, error)."""
        type_id = self.TYPES.get(doc_type) if doc_type else self.DEFAULT_TYPE
        if doc_type and type_id is None:
            return None, f"unknown doc_type {doc_type!r}; use one of {list(self.TYPES)}"
        if type_id is None:
            return [], None
        return (list(type_id) if isinstance(type_id, (list, tuple)) else [type_id]), None

    def search(self, query: str = "", page: int = 1, page_size: int = 20,
               number: str = "", date_from: str = "", date_to: str = "",
               outcome: Optional[int] = None, doc_type: Optional[str] = None,
               search_in: str = "all", published_from: str = "",
               published_to: str = "") -> dict:
        """
        Full-text search (title + text), newest upload first.

        Args:
            query: Georgian free text ('' = browse everything). Several words are
                matched as one exact phrase.
            page / page_size: 1-indexed paging (page_size 1..98)
            number: document number, exact match (e.g. '104738/1/2026'); the
                wrapper also tries the variant with a leading space that some
                stored numbers carry
            date_from / date_to: 'YYYY-MM-DD', inclusive — the DECISION date
                (receiptDate)
            published_from / published_to: 'YYYY-MM-DD', inclusive — the date
                the document was uploaded to InfoHub (rarely what you want)
            outcome: 1 upheld (rare), 2 rejected, 3 partly upheld, 4 left without
                consideration, 5 "on the complaint" (procedural). Search rows carry
                outcome=None — the value is filled by get_decision()
            doc_type: key of self.TYPES (subclass-specific)
            search_in: 'all' | 'title' | 'text'

        Returns:
            {"total": int, "page", "page_size", "items": [...], "complete",
             "truncated", "has_more"}  — total is the server's exact count
        """
        types, err = self._resolve_types(doc_type)
        if err:
            return {"error": err}
        for name, value in (("date_from", date_from), ("date_to", date_to),
                            ("published_from", published_from), ("published_to", published_to)):
            err = _check_iso(value, name)
            if err:
                return {"error": err}
        if outcome is not None and outcome not in self.OUTCOMES:
            return {"error": f"outcome must be one of {list(self.OUTCOMES)} ({self.OUTCOMES})"}
        try:
            page, page_size = int(page), int(page_size)
        except (TypeError, ValueError):
            return {"error": "page and page_size must be integers"}
        if page < 1:
            return {"error": "page is 1-indexed (page >= 1)"}
        if search_in not in ("all", "title", "text"):
            return {"error": "search_in must be 'all', 'title' or 'text'"}
        take = max(1, min(page_size, self.TAKE_MAX))
        search_type = {"title": "1", "text": "2"}.get(search_in, "3")
        params = {
            "q": query or "", "AISearch": "false",
            "searchInName": "true" if search_type != "2" else "false",
            "searchInText": "true" if search_type != "1" else "false",
            "searchType": search_type, "searchForm": "false",
            "legislativeNormIds": "", "skip": (page - 1) * take, "take": take,
            "searchInAllSubTypes": "true" if self.ALL_SUBTYPES else "false",
        }
        if types:
            params["types"] = types          # repeated types=…&types=… (comma lists → 422)
        if date_from:
            params["receiptDateFrom"] = date_from
        if date_to:
            params["receiptDateTo"] = date_to
        if published_from:
            params["fromDate"] = published_from
        if published_to:   # server's toDate excludes the day itself → +1 day
            params["toDate"] = (_date.fromisoformat(published_to) + _timedelta(days=1)).isoformat()
        if outcome:
            params["decisionContentId"] = outcome
        number = (number or "").strip()
        variants = [number, " " + number] if number else [None]
        total, rows = 0, []
        for n in variants:
            p = dict(params)
            if n is not None:
                p["number"] = n
            res = self._api("documents/search", p)
            if "error" in res:
                return res
            if not isinstance(res, dict) or "data" not in res or "meta" not in res:
                return {"error": "InfoHub search response has no data/meta (structure changed?)"}
            total += (res.get("meta") or {}).get("total", 0)
            rows.extend(res.get("data") or [])
        items = _dedupe([self._normalize(d) for d in rows], "id")
        has_more = page * take < total
        return {"total": total, "page": page, "page_size": take, "items": items,
                "complete": True, "truncated": False, "has_more": has_more,
                "date_filter": "decision date (receiptDate)" if (date_from or date_to) else None}

    def get_decision(self, id_or_url) -> dict:
        """
        Full decision text.

        Args:
            id_or_url: numeric id, uniqueKey GUID, or an infohub.rs.ge URL

        Returns:
            normalized item + {"text", "html", "summary", "related" (dispute
            chain: earlier/later stages), "attachments", "legal_norms"}
        """
        s = str(id_or_url).strip()
        m = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", s, re.I)
        if m:
            d = self._api(f"documents/{m.group(0)}/details-by-key")
        elif re.fullmatch(r"\d+", s):
            d = self._api(f"documents/{s}/details")
        else:
            return {"error": f"unrecognised InfoHub id/url: {s}"}
        if not isinstance(d, dict):
            return {"error": "unexpected InfoHub response (structure changed?)"}
        if "error" in d:
            return dict(d, id=s)
        if "id" not in d or "type" not in d:
            return {"error": "InfoHub document has no id/type (structure changed?)", "id": s}
        if self.ACCEPT_TYPES is not None and not (self._type_ids(d) & set(self.ACCEPT_TYPES)):
            return {"error": f"document {s} is a '{self._doc_type_name(d)}' "
                             f"(InfoHub type {(d.get('type') or {}).get('id')}), not a decision of "
                             f"{self.BODY}. {self.WRONG_TYPE_HINT}".strip(),
                    "wrong_type": True, "id": s}
        item = self._normalize(d)
        doc_id = d.get("id")
        attachments = []
        if d.get("mainAttachedDocumentFile"):
            f = d["mainAttachedDocumentFile"]
            attachments.append({"name": f, "url": f"{self.BASE}/documents/{doc_id}/files/"
                                                  f"{urllib.parse.quote(f)}/download"})
        for a in d.get("attachedDocuments") or []:
            name = a.get("path") or a.get("name") or a.get("fileName")
            if name:
                attachments.append({"name": a.get("name") or name,
                                    "url": f"{self.BASE}/documents/{doc_id}/files/"
                                           f"{urllib.parse.quote(name)}/download"})
        related = []
        for link in d.get("taxCustomsDisputeLinks") or []:
            related.append({"title": link.get("name"),
                            "url": (link.get("link") or {}).get("href"),
                            "stage": link.get("taxCustomsDisputeStages")})
        for link in d.get("relatedLinks") or []:
            related.append({"title": link.get("name"),
                            "url": (link.get("link") or {}).get("href") if isinstance(link.get("link"), dict) else link.get("link"),
                            "stage": None})
        item.update({
            "text": _html_to_text(d.get("description") or ""),
            "html": d.get("description") or "",
            "related": related,
            "attachments": attachments,
            "legal_norms": [n.get("name") for n in d.get("legislativeNorms") or [] if isinstance(n, dict)],
            "tags": [t.get("name") for t in d.get("tags") or [] if isinstance(t, dict)],
            "accounting_authorities": [a.get("name") for a in d.get("accountingAuthorities") or []],
        })
        if item["pdf_url"] is None and attachments:
            item["pdf_url"] = attachments[0]["url"]
        return item

    def _type_tree(self):
        if getattr(self, "_tree", None) is None:
            res = self._api("documents/search/types", {"q": "", "skip": 0, "take": 10})
            if isinstance(res, dict):
                return res
            self._tree = res
        return self._tree

    def type_counts(self) -> list:
        """InfoHub document-type tree with public document counts."""
        res = self._type_tree()
        if isinstance(res, dict):
            return [res]

        def walk(nodes, depth=0):
            out = []
            for n in nodes:
                out.append({"id": n["id"], "name": n["name"], "key": n.get("key"),
                            "depth": depth,
                            "count": n.get("documentCount", 0) + n.get("nestedDocumentCount", 0)})
                out.extend(walk(n.get("children") or [], depth + 1))
            return out
        return walk(res)


class TaxDisputeCouncilAPI(_InfoHubAPI):
    """Dispute Resolution Council at the Ministry of Finance (2nd-stage tax appeals).

    Taxpayers appeal Revenue Service acts here before (or instead of) court;
    decisions follow a fixed structure: სადავო საკითხი / ფაქტობრივი გარემოებები /
    გადაწყვეტილება / დასაბუთება (+ cited Tax Code articles). ~4.8k decisions;
    decision dates 2018-07 → present (only 43 before 2022), updated daily.
    Decision PDFs are rendered on demand.
    """
    BODY = "ფინანსთა სამინისტროსთან არსებული დავების განხილვის საბჭო"
    BINDING = "binding on the Revenue Service; appealable to court"
    TYPES = {"decision": 16}
    DEFAULT_TYPE = 16
    ACCEPT_TYPES = (16,)
    WRONG_TYPE_HINT = ("Revenue Service dispute orders: rs_dispute_get; "
                       "other InfoHub documents: tax_guidance_get.")


class RevenueServiceDisputeAPI(_InfoHubAPI):
    """Revenue Service's own dispute council (1st-stage tax/customs appeals) —
    ~6.8k orders, decision dates 2016-06 → present."""
    BODY = "შემოსავლების სამსახურის დავების განხილვის საბჭო"
    BINDING = "binding on the Revenue Service; appealable to MoF council / court"
    TYPES = {"decision": 15}
    DEFAULT_TYPE = 15
    ACCEPT_TYPES = (15,)
    WRONG_TYPE_HINT = ("MoF council decisions: tax_dispute_get; "
                       "other InfoHub documents: tax_guidance_get.")


class TaxGuidanceAPI(_InfoHubAPI):
    """Official tax guidance and tax-related acts published on InfoHub.

    doc_type (InfoHub type ids; counts as of 2026-11):
      'public_decision'        — Minister of Finance public rulings (საჯარო
                                 გადაწყვეტილება — official interpretation of the
                                 Tax Code), ~16
      'situational_guide'      — Revenue Service situational guides (სიტუაციური
                                 სახელმძღვანელო), ~631 numbered Q&A explanations
                                 (the registry index row, type 780, is excluded)
      'methodological_guidance'— RS methodological guidance (მეთოდური მითითება, 44)
                                 + procedural manuals (პროცედურული სახელმძღვანელო, 45)
      'individual_act'         — all individual administrative acts on InfoHub
                                 (orders, decrees, methodological guidance…) (5), ~325
      'subordinate_act'        — subordinate normative acts: government
                                 resolutions, ministerial orders and their
                                 amendments (10), ~1,456
      'international_agreement'— conventions, interstate / intergovernmental /
                                 interagency agreements incl. double-taxation
                                 treaties (9), ~130
      'municipal_resolution'   — municipal council (საკრებულო) resolutions (83):
                                 property tax (87) and gaming business (85), ~163
      'municipal_property_tax' — only the property-tax resolutions (87)
      'legislative_act'        — laws and their amendments as filed on InfoHub (8)
                                 — matsne.gov.ge is the authoritative source
      'constitutional_court'   — Constitutional Court judgments on tax (12)
      'cjeu'                   — CJEU judgments curated by RS (13)
      'tax_court_decision'     — court decisions in tax cases curated by RS (17), ~203
      'all_disputes'           — RS (15) + MoF council (16) dispute decisions
      'disputes_and_court_decisions' — type 1 = all_disputes + tax_court_decision
    Advance/individual rulings (წინასწარი გადაწყვეტილება) are NOT public on InfoHub.
    """
    BODY = "შემოსავლების სამსახური / ფინანსთა სამინისტრო"
    BINDING = "binding on the tax authority (public rulings); guidance otherwise"
    TYPES = {"public_decision": 2, "situational_guide": 4,
             "methodological_guidance": [44, 45], "individual_act": 5,
             "subordinate_act": 10, "international_agreement": 9,
             "municipal_resolution": 83, "municipal_property_tax": 87,
             "legislative_act": 8, "constitutional_court": 12, "cjeu": 13,
             "tax_court_decision": 17, "all_disputes": [15, 16],
             "disputes_and_court_decisions": 1}
    DEFAULT_TYPE = 2
    ALL_SUBTYPES = True
    JUNK_TYPES = (780,)    # "სიტუაციური სახელმძღვანელოების რეესტრი" — an index row, not a guide

    def _resolve_types(self, doc_type):
        types, err = super()._resolve_types(doc_type)
        if err or 4 not in (types or []):
            return types, err
        # situational guides: search every child of type 4 except the registry row
        tree = self._type_tree()
        if isinstance(tree, dict):
            return None, f"cannot load the InfoHub type tree: {tree.get('error')}"
        node = next((n for n in tree if n.get("id") == 4), None)
        children = [c["id"] for c in (node or {}).get("children") or []
                    if c.get("id") not in self.JUNK_TYPES]
        if not children:
            return None, "InfoHub type 4 has no children (structure changed?)"
        return [t for t in types if t != 4] + children, None

    def search(self, query: str = "", page: int = 1, page_size: int = 20,
               doc_type: str = "public_decision", **kw) -> dict:
        res = super().search(query, page, page_size, doc_type=doc_type, **kw)
        if "items" in res:   # belt and braces: never show the registry index row
            res["items"] = [it for it in res["items"] if it["doc_type"] != "სიტუაციური სახელმძღვანელოების რეესტრი"]
        return res


# ══════════════════════════════════════════════════════════════
#  Competition and Consumer Protection Agency — gcca.gov.ge
# ══════════════════════════════════════════════════════════════

class CompetitionAgencyAPI(_AgencyBase):
    """Georgian Competition and Consumer Protection Agency (gcca.gov.ge).

    PHP site; each category page lists 10 decisions, newest first (title,
    date, summary, PDF). The site search does not cover decisions, so `query`
    is matched locally against title + summary after crawling EVERY page of the
    selected categories (consumer decisions alone are ~65 pages; pages are
    cached per instance). Asking for a page past the end makes the server
    re-serve the last page — the pager's active page number exposes that, so
    the crawl stops there and `?page=9999` yields the exact total cheaply.
    """

    BASE = "https://gcca.gov.ge"
    BODY = "საქართველოს კონკურენციისა და მომხმარებლის დაცვის სააგენტო"
    BINDING = "binding administrative act; appealable to court"

    # category → (m, cat_id, Georgian name)
    CATEGORIES = {
        "dominance": ("352", "76", "დომინანტური მდგომარეობის ბოროტად გამოყენება"),
        "agreements": ("353", "76", "კონკურენციის შემზღუდველი შეთანხმებები"),
        "state_bodies": ("354", "76", "სახელმწიფო უწყებების მხრიდან კონკურენციის შეზღუდვა"),
        "unfair_competition": ("355", "76", "არაკეთილსინდისიერი კონკურენცია"),
        "mergers": ("356", None, "კონცენტრაციების კონტროლი"),
        "state_aid": ("357", None, "სახელმწიფო დახმარება"),
        "consumer": ("379", "103", "მომხმარებლის უფლებები — გადაწყვეტილება"),
        "market_monitoring": ("358", None, "ბაზრის მონიტორინგი"),
        "antidumping": ("362", None, "ანტიდემპინგი — სააგენტოს დასკვნა"),
    }
    COMPETITION = ("dominance", "agreements", "state_bodies", "unfair_competition",
                   "mergers", "state_aid")
    PAGE_SIZE = 10
    MAX_PAGES = 200        # safety net only — real categories end long before
    LAST = 9999            # a page number past any end → server serves the last page

    def __init__(self, rate_limit: float = 0.3):
        super().__init__(rate_limit)
        self._cache = {}   # (category, page) → parsed page
        self._totals = {}  # category → (total, last_page)

    def _url(self, category: str, page: int) -> str:
        m, cat_id, _ = self.CATEGORIES[category]
        params = {"m": m}
        if cat_id:
            params["cat_id"] = cat_id
        if page > 1:
            params["page"] = page
        return f"{self.BASE}/index.php?" + urllib.parse.urlencode(params)

    def _parse_page(self, raw: str, category: str, url: str) -> dict:
        """Listing HTML → {"items", "active_page", "has_next"} or {"error"}."""
        # the consumer layout ships a commented-out <div class="sm_title"> before the
        # real title — parse only live markup
        raw = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
        name = self.CATEGORIES[category][2]
        if 'id="pagination"' not in raw and "page_info" not in raw:
            return {"error": f"gcca.gov.ge listing has neither items nor pager "
                             f"(structure changed?): {url}"}
        active = re.search(r'class="navbar_active"[^>]*>\s*<div[^>]*>\s*(\d+)', raw)
        has_next = bool(re.search(r"fa-chevron-right", raw))
        items, bad = [], 0
        for block in re.split(r'<div class="page_info', raw)[1:]:
            pdf = re.search(r'href="([^"]+\.(?:pdf|docx?|PDF))"', block)
            if not pdf and "date_item" not in block and "sm_title" not in block:
                continue
            title = re.search(r'class="sm_title[^"]*">(.*?)</div>', block, re.S)
            date = re.search(r'date__container">(.*?)</div>', block, re.S)
            if title:
                title, date = title.group(1), date.group(1) if date else ""
            else:  # consumer layout: <div class="date_item"><p>title</p><p>date</p>
                ps = re.search(r'class="date_item[^"]*"[^>]*>\s*<p>(.*?)</p>\s*<p>(.*?)</p>', block, re.S)
                title, date = (ps.group(1), ps.group(2)) if ps else ("", "")
            title, date = _clean(title), _norm_date(date or "")
            if not title or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
                bad += 1
            summary = re.search(r'class="sm_txt">(.*?)</div>', block, re.S)
            extra = {}
            if pdf:
                pdf_url = self._abs(f"{self.BASE}/index.php", pdf.group(1))
                stem = re.sub(r"\.\w+$", "", pdf_url.rsplit("/", 1)[-1])
            else:   # a few listed decisions have no document attached on the site
                pdf_url, stem = None, f"nopdf-{date}-{zlib.crc32(title.encode()):08x}"
                extra["note"] = "no decision document is attached on gcca.gov.ge"
            items.append(self._item(
                id=f"{category}:{stem}", title=title, date=date,
                url=url, pdf_url=pdf_url, doc_type=name, category=category,
                summary=_clean(summary.group(1)) if summary else "", **extra,
            ))
        if items and bad == len(items):
            return {"error": f"gcca.gov.ge: no title/date parsed on {url} (structure changed?)"}
        return {"items": items, "active_page": int(active.group(1)) if active else 1,
                "has_next": has_next}

    def _page(self, category: str, page: int) -> dict:
        key = (category, page)
        if key in self._cache:
            return self._cache[key]
        url = self._url(category, page)
        raw = self._fetch(url)
        if raw.startswith("ERROR"):
            return {"error": f"gcca.gov.ge request failed: {raw}", "url": url}
        res = self._parse_page(raw, category, url)
        if "error" not in res:
            self._cache[key] = res
        return res

    def category_total(self, category: str) -> dict:
        """Exact number of decisions in a category (one request: page past the end)."""
        if category in self._totals:
            total, last = self._totals[category]
            return {"total": total, "last_page": last}
        res = self._page(category, self.LAST)
        if "error" in res:
            return res
        last = res["active_page"]
        total = (last - 1) * self.PAGE_SIZE + len(res["items"])
        self._totals[category] = (total, last)
        self._cache[(category, last)] = res
        return {"total": total, "last_page": last}

    def _crawl(self, category: str, max_pages: Optional[int]):
        """All items of a category → (items, reached_end, error)."""
        out = []
        limit = min(max_pages or self.MAX_PAGES, self.MAX_PAGES)
        for p in range(1, limit + 1):
            res = self._page(category, p)
            if "error" in res:
                return out, False, res
            if res["active_page"] != p:      # past the end: server re-served the last page
                return out, True, None
            out.extend(res["items"])
            if not res["has_next"]:
                return out, True, None
        return out, False, None

    def search(self, query: str = "", page: int = 1, category: Optional[str] = None,
               page_size: int = 20, max_pages: Optional[int] = None) -> dict:
        """
        Agency decisions, newest first.

        Args:
            query: text matched (case-insensitive) in title + summary; '' = browse.
                A query crawls every page of the selected categories.
            page / page_size: paging over the merged result
            category: one of CATEGORIES (dominance, agreements, state_bodies,
                unfair_competition, mergers, state_aid, consumer,
                market_monitoring, antidumping); None = all categories
            max_pages: optional cap on listing pages crawled per category for a
                query (None = all); hitting it sets truncated=True

        Returns:
            {"total", "page", "page_size", "items", "complete", "truncated",
             "per_category": {category: total}}. total is exact when complete.
        """
        if category and category not in self.CATEGORIES:
            return {"error": f"unknown category {category!r}; use one of {list(self.CATEGORIES)}"}
        try:
            page, page_size = int(page), int(page_size)
        except (TypeError, ValueError):
            return {"error": "page and page_size must be integers"}
        if page < 1 or page_size < 1:
            return {"error": "page and page_size must be >= 1"}
        cats = [category] if category else list(self.CATEGORIES)
        q = (query or "").lower().strip()
        need = page * page_size
        results, per_cat, truncated, cut = [], {}, False, []
        for cat in cats:
            if q:
                items, reached_end, err = self._crawl(cat, max_pages)
                if err:
                    return err
                if not reached_end:
                    truncated = True
                    cut.append(cat)
                hits = [it for it in items if q in (it["title"] + " " + it["summary"]).lower()]
                per_cat[cat] = len(hits)
                results.extend(hits)
            else:
                tot = self.category_total(cat)
                if "error" in tot:
                    return tot
                per_cat[cat] = tot["total"]
                for p in range(1, min(-(-need // self.PAGE_SIZE), tot["last_page"]) + 1):
                    res = self._page(cat, p)
                    if "error" in res:
                        return res
                    results.extend(res["items"])
        # de-duplicate (some decisions are listed in two categories)
        uniq = _dedupe(results, "id")
        uniq.sort(key=lambda x: x["date"], reverse=True)
        start = (page - 1) * page_size
        if q:
            total = len(uniq)
            note = ("matches in every page of the selected categories" if not truncated else
                    f"max_pages cut the crawl of {cut}; more matches may exist")
        else:
            total = sum(per_cat.values())
            note = ("decisions in the selected categories (a decision listed in two "
                    "categories is counted twice here, shown once)")
        return {"total": total, "page": page, "page_size": page_size,
                "items": uniq[start:start + page_size], "complete": not truncated,
                "truncated": truncated, "total_note": note, "per_category": per_cat,
                "has_more": start + page_size < total}

    def get_decision(self, id_or_url: str) -> dict:
        """Decision metadata + pdf_url (decisions are PDFs; text extraction is
        pdf_text.py's job). Accepts an id from search() or a PDF URL."""
        s = str(id_or_url).strip()
        cat = s.split(":", 1)[0] if ":" in s and not s.startswith("http") else None
        stem = s.rsplit("/", 1)[-1].split(":")[-1]
        stem = re.sub(r"\.\w+$", "", stem)
        if not stem:
            return {"error": f"unrecognised decision id: {s}"}
        for c in ([cat] if cat in self.CATEGORIES else list(self.CATEGORIES)):
            items, _, err = self._crawl(c, None)
            if err:
                return err
            for it in items:
                if it["id"].split(":", 1)[1] == stem:
                    return dict(it, text=None)
        if s.startswith("http"):
            return self._item(id=s, url=s, pdf_url=s, text=None,
                              note="PDF not found in any listing — metadata unknown")
        return {"error": f"decision {s} not found in any gcca.gov.ge category"}


# ══════════════════════════════════════════════════════════════
#  Public Defender (Ombudsman) — ombudsman.ge
# ══════════════════════════════════════════════════════════════

class PublicDefenderAPI(_AgencyBase):
    """Public Defender of Georgia — recommendations, proposals, general proposals,
    amicus curiae briefs, special and annual reports.

    Listings are 12 per page (?start=N; past the end → 0 items). Site search
    needs a session token and ignores these sections, so `query` is matched
    locally on title + teaser. Detail pages contain the narrative + attached
    PDF/DOCX of the act. A detail slug is global: the server serves it under
    ANY section prefix and the breadcrumb just mirrors the prefix requested, so
    the true section of a bare slug is only known from the listings.
    """

    BASE = "https://www.ombudsman.ge"
    BODY = "საქართველოს სახალხო დამცველი"
    KIND = "advisory_body"
    BINDING = "recommendation — not binding (addressee must respond within 20 days)"
    PAGE_SIZE = 12

    # section → (listing slug(s), Georgian doc type, binding note)
    SECTIONS = {
        "recommendations": ("rekomendatsiebi", "რეკომენდაცია", BINDING),
        "proposals": ("tsinadadebebi", "წინადადება", BINDING),
        "general_proposals": ("qvela-zogadi-tsinadadeba", "ზოგადი წინადადება", BINDING),
        "amicus_curiae": (("191030123037sasamartlo-megobris-mosazreba",
                           "2sasamartlo-megobris-mosazrebatsinadadebarekomendatsiebi",
                           "amicus-curiae"),
                          "სასამართლოს მეგობრის მოსაზრება (amicus curiae)",
                          "amicus curiae opinion filed with a court — not binding; "
                          "the court decides whether to rely on it"),
        "special_reports": (("191030122948spetsialuri-angarishebi",
                             "190321044913angarishebi",
                             "190307075330spetsialuri-angarishebi"),
                            "სპეციალური ანგარიში",
                            "special report — findings and recommendations, not binding"),
        "annual_reports": ("tsliuri-angarishebi", "ანგარიში",
                           "report to Parliament — not binding"),
    }

    def __init__(self, rate_limit: float = 0.3):
        super().__init__(rate_limit)
        self._cache = {}
        self._slug_section = {}   # detail slug → section, learned from listings
        self._slug_url = {}       # detail slug → URL under its own listing

    @classmethod
    def _slugs(cls, section: str) -> tuple:
        s = cls.SECTIONS[section][0]
        return s if isinstance(s, tuple) else (s,)

    def _parse_list(self, raw: str, section: str) -> list:
        """Listing HTML → items; raises ValueError when the markup is not recognised."""
        _, name, binding = self.SECTIONS[section]
        items = []
        for m in re.finditer(
                r'<h3 class="news_title">\s*<a href="([^"]+)"[^>]*>(.*?)</a>\s*</h3>\s*'
                r'<time[^>]*>(.*?)</time>\s*(?:<div[^>]*class="news_desc">(.*?)</div>)?', raw, re.S):
            href = self._abs(self.BASE + "/", m.group(1))
            items.append(self._item(
                id=href.rstrip("/").rsplit("/", 1)[-1], title=_clean(m.group(2)),
                date=_norm_date(m.group(3)), url=href, doc_type=name, section=section,
                binding=binding, summary=_clean(m.group(4) or ""),
            ))
        if len(items) != raw.count('<h3 class="news_title">'):
            raise ValueError("ombudsman.ge listing items did not parse (structure changed?)")
        if not items and "pagination" not in raw:
            raise ValueError("ombudsman.ge listing has neither items nor pager (structure changed?)")
        return items

    def _page(self, section: str, start: int, slug: Optional[str] = None) -> list:
        slug = slug or self._slugs(section)[0]
        key = (slug, start)
        if key in self._cache:
            return self._cache[key]
        url = f"{self.BASE}/geo/{slug}" + (f"/?start={start}&date=" if start else "")
        raw = self._fetch(url)
        if raw.startswith("ERROR"):
            return [{"error": f"ombudsman.ge request failed: {raw}", "url": url}]
        try:
            items = self._parse_list(raw, section)
        except ValueError as e:
            return [{"error": f"{e}: {url}"}]
        for it in items:
            self._slug_section[it["id"]] = section
            self._slug_url[it["id"]] = it["url"]
        self._cache[key] = items
        return items

    def search(self, query: str = "", page: int = 1, section: Optional[str] = None,
               page_size: int = 12, max_pages: int = 30) -> dict:
        """
        Args:
            query: text matched in title + teaser ('' = browse newest)
            section: recommendations | proposals | general_proposals |
                amicus_curiae | special_reports | annual_reports | None (all)
            max_pages: listing pages crawled per listing when query is given
                (12 items/page; recommendations ≈ 23 pages, the rest ≤ 13)

        Returns:
            {"total", "page", "page_size", "items", "complete", "truncated",
             "pages_crawled"} — total is exact only when complete=True; when
            browsing, only the pages needed for the requested page are read, so
            total is None (pass a query to count).  pdf_url is filled by
            get_decision.
        """
        if section and section not in self.SECTIONS:
            return {"error": f"unknown section {section!r}; use one of {list(self.SECTIONS)}"}
        try:
            page, page_size, max_pages = int(page), int(page_size), int(max_pages)
        except (TypeError, ValueError):
            return {"error": "page, page_size and max_pages must be integers"}
        if page < 1 or page_size < 1 or max_pages < 1:
            return {"error": "page, page_size and max_pages must be >= 1"}
        sections = [section] if section else list(self.SECTIONS)
        q = (query or "").lower().strip()
        need = page * page_size
        found, crawled, cut, all_ended = [], 0, [], True
        for sec in sections:
            for slug in self._slugs(sec):
                limit = max_pages if q else -(-need // self.PAGE_SIZE)
                ended = False
                for i in range(limit):
                    items = self._page(sec, i * self.PAGE_SIZE, slug)
                    if items and "error" in items[0]:
                        return items[0]
                    crawled += 1
                    found.extend(it for it in items
                                 if not q or q in (it["title"] + " " + it["summary"]).lower())
                    if len(items) < self.PAGE_SIZE:
                        ended = True
                        break
                if not ended:
                    all_ended = False
                    if q:
                        cut.append(slug)
        uniq = _dedupe(found, "url")
        uniq.sort(key=lambda x: x["date"], reverse=True)
        start = (page - 1) * page_size
        res = {"page": page, "page_size": page_size, "items": uniq[start:start + page_size],
               "pages_crawled": crawled, "complete": all_ended, "truncated": bool(cut)}
        if all_ended:
            res["total"] = len(uniq)
        else:
            res["total"] = None
            res["total_note"] = (f"max_pages={max_pages} stopped the crawl of {cut} before the "
                                 f"end — raise max_pages for a complete answer" if q else
                                 "browse reads only the pages needed for this page; "
                                 "more items exist (use page=2…, or a query to count)")
            res["has_more"] = True
        return res

    def get_decision(self, id_or_url: str) -> dict:
        """Full narrative text + attachments (PDF/DOCX of the act).
        Prefer the URL from search(); a bare slug works but its section is only
        known if search() has listed it in this session."""
        s = str(id_or_url).strip()
        if s.startswith("http"):
            url = s
        elif "/" in s:
            url = f"{self.BASE}/geo/{s.strip('/')}"
        elif s in self._slug_url:   # listed earlier → its real (citeable) listing URL
            url = self._slug_url[s]
        else:   # bare slug: the server serves it under any section prefix
            url = f"{self.BASE}/geo/rekomendatsiebi/{s}"
        raw = self._fetch(url)
        if raw.startswith("ERROR"):
            if "404" in raw:
                return {"error": "not found (HTTP 404)", "url": url}
            return {"error": raw, "url": url}
        title = re.search(r'<div class="page_body">\s*<h3[^>]*>(.*?)</h3>', raw, re.S)
        if not title:
            return {"error": "detail page has no title block (not found or structure changed)",
                    "url": url}
        date = re.search(r'<div class="page_head">.*?<span[^>]*>(.*?)</span>', raw, re.S)
        content = re.search(r'<div class="page_content">(.*?)</div>\s*(?:<div class="page_media|</article>)',
                            raw, re.S)
        attachments = []
        att = re.search(r'class="page_media page_attachments">(.*?)</ul>', raw, re.S)
        if att:
            for m in re.finditer(r'<a href="([^"]+)"[^>]*class="attachment_title"[^>]*>(.*?)</a>',
                                 att.group(1), re.S):
                attachments.append({"name": _clean(m.group(2)),
                                    "url": self._abs(self.BASE + "/", m.group(1))})
        pdf = next((a["url"] for a in attachments if a["url"].lower().endswith(".pdf")),
                   attachments[0]["url"] if attachments else None)
        slug = url.rstrip("/").rsplit("/", 1)[-1].split("?")[0]
        section = self._slug_section.get(slug)
        if section is None and (s.startswith("http") or "/" in s):
            prefix = url.split("/geo/", 1)[-1].split("/", 1)[0]
            section = next((k for k in self.SECTIONS if prefix in self._slugs(k)), None)
        item = self._item(
            id=slug, title=_clean(title.group(1)),
            date=_norm_date(date.group(1)) if date else "", url=url, pdf_url=pdf,
            doc_type=self.SECTIONS[section][1] if section else "", section=section,
            text=_html_to_text(content.group(1)) if content else "", attachments=attachments,
        )
        if section:
            item["binding"] = self.SECTIONS[section][2]
        else:
            item["section_note"] = ("section unknown: the slug is served under any prefix — "
                                    "pass the URL from ombudsman_search to get its type")
        return item


# ══════════════════════════════════════════════════════════════
#  State procurement Dispute Resolution Council — tenders.procurement.gov.ge
# ══════════════════════════════════════════════════════════════

class ProcurementDisputeAPI(_AgencyBase):
    """Dispute Resolution Council for public procurement (drc.gov.ge front-end;
    data lives in the SPA e-procurement 'dispute' module).

    PHP + session: a POST to engine/controller.php (action=search_app) stores
    the filter in the PHP session, pages are then GET ...&page=N. ~15k
    complaints since 2011 (≈50 per page); each has a structured complaint and,
    once decided, the council decision PDF (via engine/document.php proxy).
    Organisation filters need numeric ids — names are resolved through the
    site's autocomplete (engine/list_org.php).
    """

    BASE = "https://tenders.procurement.gov.ge/dispute"
    BODY = "სახელმწიფო შესყიდვების დავების განხილვის საბჭო"
    BINDING = "binding on the procuring entity; appealable to court"

    STATUSES = {
        40: "დაუშვებლად მიჩნეული",        # inadmissible
        50: "განხილვის პროცესში",         # pending
        60: "საჩივარი დაკმაყოფილდა",      # upheld
        70: "საჩივარი არ დაკმაყოფილდა",   # rejected
        80: "ნაწილობრივ დაკმაყოფილდა",    # partly upheld
        90: "საჩივარი გაუქმებულია",       # withdrawn
        95: "განუხილველი",                # not considered
    }

    AUTOCOMPLETE_LIMIT = 20

    def __init__(self, rate_limit: float = 0.3):
        super().__init__(rate_limit)
        self._session_ready = False

    def _xhr(self, params: dict, post: bool = False) -> str:
        if not self._session_ready:
            self._fetch(f"{self.BASE}/")
            self._session_ready = True
        url = f"{self.BASE}/engine/controller.php"
        hdrs = {"X-Requested-With": "XMLHttpRequest"}
        if post:
            return self._fetch(url, data=params, headers=hdrs)
        return self._fetch(url + "?" + urllib.parse.urlencode(params), headers=hdrs)

    def _find(self, name: str, role: str):
        """Autocomplete → (orgs, error)."""
        if not self._session_ready:
            self._fetch(f"{self.BASE}/")
            self._session_ready = True
        orgtype = 3 if role == "procuring_entity" else 1
        raw = self._fetch(f"{self.BASE}/engine/list_org.php?" + urllib.parse.urlencode(
            {"q": name, "orgtype": orgtype, "limit": self.AUTOCOMPLETE_LIMIT}))
        if raw.startswith("ERROR"):
            return [], f"organisation lookup failed: {raw}"
        out = []
        for line in raw.strip().splitlines():
            parts = line.split("|")
            if len(parts) >= 2 and parts[0].isdigit():
                out.append({"id": int(parts[0]), "name": parts[1],
                            "code": parts[2] if len(parts) > 2 else ""})
        if raw.strip() and not out:
            return [], "organisation lookup returned an unexpected format (structure changed?)"
        return out, None

    def find_organization(self, name: str, role: str = "procuring_entity") -> list:
        """Autocomplete: role 'procuring_entity' (orgtype 3) or 'bidder' (orgtype 1).
        Returns [{"id", "name", "code"}] (at most 20; [] on failure)."""
        return self._find(name, role)[0]

    @staticmethod
    def _norm_name(s: str) -> str:
        return re.sub(r"[\s\"'„“”«»]+", " ", s or "").strip().lower()

    def _pick(self, name: str, role: str) -> dict:
        """Resolve an organisation name → {"org"} | {"candidates"} | {"none"} | {"error"}.

        'id:1234' selects an autocomplete id directly; a 9/11-digit value is
        matched against the identification code. A name resolves only when it
        equals one candidate's name (or there is a single candidate)."""
        name = (name or "").strip()
        m = re.fullmatch(r"(?i)id:\s*(\d+)", name)
        if m:
            return {"org": {"id": int(m.group(1)), "name": None, "code": None}}
        orgs, err = self._find(name, role)
        if err:
            return {"error": err}
        if not orgs:
            return {"none": True}
        if re.fullmatch(r"\d{9}|\d{11}", name):
            exact = [o for o in orgs if o["code"].strip() == name]
        else:
            exact = [o for o in orgs if self._norm_name(o["name"]) == self._norm_name(name)]
        if len(exact) == 1:
            return {"org": exact[0]}
        if len(orgs) == 1:
            return {"org": orgs[0]}
        return {"candidates": exact or orgs,
                "candidates_truncated": len(orgs) >= self.AUTOCOMPLETE_LIMIT and not exact}

    def _ambiguous(self, field: str, value: str, picks: dict) -> dict:
        return {"error": f"'{value}' matches several organisations — nothing was searched. "
                         f"Repeat the call with {field}='id:<id>' (or the exact name / "
                         f"identification code) of the one you mean.",
                "ambiguous": True, "candidates": picks}

    def _rows(self, raw: str) -> list:
        items = []
        for m in re.finditer(
                r'<tr class="claim[^"]*" id="A(\d+)A(\d+)">\s*<td[^>]*>\s*<img[^>]*title="(\d+) - ([^"]*)"[^>]*>'
                r'\s*([^<]+?)<br\s*/?>\s*<span[^>]*>([^<]+)</span>\s*</td>\s*<td>(.*?)</td>\s*<td>(.*?)</td>',
                raw, re.S):
            app_id, ctype, st, st_name, number, dt, claimant, entity = m.groups()
            claimant = re.sub(r"<!--.*?-->", "", claimant, flags=re.S)
            date = _norm_date(dt.split()[0])
            items.append(self._item(
                id=f"{app_id}:{ctype}", title=f"საჩივარი {number.strip()} — {_clean(claimant)} v. {_clean(entity)}",
                date=date, number=number.strip(),
                url=f"{self.BASE}/engine/controller.php?action=showapp&app_id={app_id}&claim_type_id={ctype}",
                doc_type="საჩივარი / საბჭოს გადაწყვეტილება", status=_clean(st_name),
                status_code=int(st), complainant=_clean(claimant),
                procuring_entity=_clean(entity),
            ))
        return items

    def _run(self, form: dict, page: int) -> dict:
        raw = self._xhr(form, post=True)
        if raw.startswith("ERROR"):
            return {"error": raw}
        if page > 1:
            raw = self._xhr({"action": "search_app", "page": str(page)})
            if raw.startswith("ERROR"):
                return {"error": raw}
        rows = self._rows(raw)
        if raw.count('<tr class="claim') != len(rows):
            return {"error": "procurement dispute rows did not parse (structure changed?)"}
        last = re.search(r"plastpage = eval\('(\d+)'\)", raw)
        total_pages = int(last.group(1)) if last else (1 if rows else 0)
        return {"total_pages": total_pages, "rows": rows}

    def search(self, query: str = "", page: int = 1, status: Optional[int] = None,
               date_from: str = "", date_to: str = "", procuring_entity: str = "",
               complainant: str = "", tender_number: str = "", complaint_number: str = "",
               simplified: bool = False) -> dict:
        """
        Search complaints / council decisions, newest first (50 per page).

        Args:
            query: smart field — a complaint no. (DIS…/DET…) or tender no.
                (NAT…/SPA…/CON…) is matched exactly; anything else is resolved
                as an organisation name: first as procuring entity, and — when
                that is unknown or gives no complaints — as complainant
            status: 60 upheld, 70 rejected, 80 partly upheld, 40 inadmissible,
                50 pending, 90 withdrawn, 95 not considered
            date_from / date_to: 'YYYY-MM-DD' or 'DD.MM.YYYY' (complaint date)
            procuring_entity / complainant: organisation name, identification
                code, or 'id:<autocomplete id>'. A name matching several
                organisations returns {"error", "ambiguous": True,
                "candidates"} instead of guessing
            tender_number / complaint_number: exact numbers
            simplified: True → 'agreement/publication' complaints (claim type 2)

        Returns:
            {"total_pages", "page", "page_size": 50, "items", "has_more",
             "complete": True, "truncated": False, "resolved": {...},
             "resolved_as": "procuring_entity" | "complainant" | None}
        """
        try:
            page = int(page)
        except (TypeError, ValueError):
            return {"error": "page must be an integer"}
        if page < 1:
            return {"error": "page is 1-indexed (page >= 1)"}
        if status not in (None, "", 0) and int(status) not in self.STATUSES:
            return {"error": f"status must be one of {self.STATUSES}"}
        dates = {}
        for label, value in (("date_from", date_from), ("date_to", date_to)):
            value = (value or "").strip()
            if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", value):
                value = f"{value[6:]}-{value[3:5]}-{value[:2]}"
            err = _check_iso(value, label)
            if err:
                return {"error": err.replace("YYYY-MM-DD form", "YYYY-MM-DD or DD.MM.YYYY form")}
            dates[label] = value
        form = {"action": "search_app", "search": "yez", "app_claim_type_id": 2 if simplified else 1,
                "app_reg_id": complaint_number, "app_prefix": "", "app_spa_no": tender_number,
                "app_claim_id": 0, "org_b": "", "pcustomer_idnumber": "", "app_involved_id": 0,
                "org_c": "", "pinvolved_idnumber": "", "app_shems_id": 0, "org_a": "",
                "pclaimer_idnumber": "", "tender_status": 0, "tender_type": 0, "app_cpv": 0,
                "app_status": status or "", "app_law": "", "app_motxovna": 0,
                "app_date_from": _to_ddmmyyyy(dates["date_from"]),
                "app_date_till": _to_ddmmyyyy(dates["date_to"]),
                "app_pcomp_basis_type": 0, "app_pcomp_basis_id": 0, "app_sort": 1}
        resolved, resolved_as, fallback = {}, None, None
        q = (query or "").strip()
        smart_name = None
        if q:
            if re.match(r"(?i)^(DIS|DET)\d", q):
                form["app_reg_id"] = re.sub(r"\(.*\)$", "", q)
            elif re.match(r"(?i)^[A-Z]{2,4}\d{6,}", q):
                form["app_spa_no"] = q
            elif not procuring_entity and not complainant:
                smart_name = q
        if smart_name:
            pe, pb = self._pick(q, "procuring_entity"), self._pick(q, "bidder")
            for p in (pe, pb):
                if "error" in p:
                    return p
            if "candidates" in pe or ("none" in pe and "candidates" in pb):
                return self._ambiguous("procuring_entity or complainant", q, {
                    "procuring_entity": pe.get("candidates") or ([pe["org"]] if "org" in pe else []),
                    "complainant": pb.get("candidates") or ([pb["org"]] if "org" in pb else [])})
            if "org" in pe:
                form["app_shems_id"], resolved["procuring_entity"] = pe["org"]["id"], pe["org"]
                resolved_as = "procuring_entity"
                if "org" in pb:
                    fallback = pb["org"]
            elif "org" in pb:
                form["app_claim_id"], resolved["complainant"] = pb["org"]["id"], pb["org"]
                resolved_as = "complainant"
            else:
                return {"error": f"no procuring entity or complainant named {q!r} "
                                 f"(organisation autocomplete found nothing)"}
        if procuring_entity:
            pe = self._pick(procuring_entity, "procuring_entity")
            if "error" in pe:
                return pe
            if "none" in pe:
                return {"error": f"procuring entity not found: {procuring_entity}"}
            if "candidates" in pe:
                return self._ambiguous("procuring_entity", procuring_entity,
                                       {"procuring_entity": pe["candidates"]})
            form["app_shems_id"], resolved["procuring_entity"] = pe["org"]["id"], pe["org"]
        if complainant:
            pb = self._pick(complainant, "bidder")
            if "error" in pb:
                return pb
            if "none" in pb:
                return {"error": f"complainant (bidder) not found: {complainant}"}
            if "candidates" in pb:
                return self._ambiguous("complainant", complainant, {"complainant": pb["candidates"]})
            form["app_claim_id"], resolved["complainant"] = pb["org"]["id"], pb["org"]
        res = self._run(form, page)
        if "error" in res:
            return res
        if fallback and res["total_pages"] == 0:
            # the name is both a procuring entity and a bidder — no complaints
            # against it as procuring entity, so search it as complainant
            form["app_shems_id"], form["app_claim_id"] = 0, fallback["id"]
            resolved = {"complainant": fallback}
            resolved_as = "complainant"
            res = self._run(form, page)
            if "error" in res:
                return res
        out = {"total_pages": res["total_pages"], "page": page, "page_size": 50,
               "items": res["rows"], "has_more": page < res["total_pages"],
               "complete": True, "truncated": False, "resolved": resolved,
               "resolved_as": resolved_as}
        if fallback and resolved_as == "procuring_entity":
            out["other_role"] = {"complainant": fallback,
                                 "hint": "the same name is also a bidder — search "
                                         f"complainant='id:{fallback['id']}' for its own complaints"}
        if page > res["total_pages"] and res["total_pages"]:
            out["items"] = []
            out["note"] = f"page {page} is past the last page ({res['total_pages']})"
        return out

    def get_decision(self, id_or_url: str) -> dict:
        """Complaint details + council decision PDF link(s).
        id: '65720:1' (app_id:claim_type) or bare app_id or a showapp URL."""
        s = str(id_or_url)
        m = re.search(r"app_id=(\d+)(?:&claim_type_id=(\d+))?", s) or re.match(r"(\d+)(?::(\d+))?$", s.strip())
        if not m:
            return {"error": f"unrecognised id: {s}"}
        app_id, ctype = m.group(1), m.group(2) or "1"
        raw = self._xhr({"action": "showapp", "app_id": app_id, "claim_type_id": ctype})
        if raw.startswith("ERROR"):
            return {"error": raw}
        body = re.sub(r"<script.*?</script>|<style.*?</style>", "", raw, flags=re.S)
        body = re.sub(r"TinyButStrong Error.*?'noerr'\.", "", _html_lib.unescape(body), flags=re.S)
        text = _html_to_text(body)
        number = re.search(r"საჩივარი #\s*(\S*\d\S*)", text)
        if not number:
            # unknown ids render an empty form ("საჩივარი # საჩივრის …")
            return {"error": f"complaint {app_id}:{ctype} not found", "id": f"{app_id}:{ctype}"}
        status = re.search(r"საჩივრის მიმდინარე სტატუსი\n\s*(.+)", text)
        docs = []
        for dm in re.finditer(r'href="(engine/document\.php\?[^"]+)"', raw):
            href = _html_lib.unescape(dm.group(1))
            name = urllib.parse.parse_qs(urllib.parse.urlparse(href).query).get("save", [""])[0]
            url = f"{self.BASE}/" + href.split("?")[0] + "?" + urllib.parse.urlencode(
                urllib.parse.parse_qs(urllib.parse.urlparse(href).query), doseq=True)
            if url not in [d["url"] for d in docs]:
                docs.append({"name": name, "url": url})
        decision = next((d["url"] for d in docs if "გადაწყვეტილება" in d["name"]), None)
        tender = re.search(r'href="(https?://tenders\.procurement\.gov\.ge/public/\?go=\d+[^"]*)"', raw)
        return self._item(
            id=f"{app_id}:{ctype}", title=f"საჩივარი {number.group(1) if number else app_id}",
            number=number.group(1) if number else "",
            url=f"{self.BASE}/engine/controller.php?action=showapp&app_id={app_id}&claim_type_id={ctype}",
            pdf_url=decision or (docs[0]["url"] if docs else None),
            doc_type="საჩივარი / საბჭოს გადაწყვეტილება",
            status=status.group(1).strip() if status else "", documents=docs,
            tender_url=_html_lib.unescape(tender.group(1)) if tender else None, text=text,
        )


# ══════════════════════════════════════════════════════════════
#  Georgian Bar Association — Ethics Commission decisions (gba.ge)
# ══════════════════════════════════════════════════════════════

class BarEthicsAPI(_AgencyBase):
    """GBA Ethics Commission disciplinary decisions (anonymised PDFs), the Supreme
    Court Disciplinary Chamber's decisions on lawyers, and the Commission's
    recommendations on the Code of Ethics.

    Listing = collegium → outcome category → paginated cards, 8 per page,
    newest first (case no. 'საქმე №077/25', date, PDF). Only metadata is in
    HTML; the site's own date/full-text filters are broken (HTTP 500 / always
    empty), so `query` filters case numbers locally. Page 1's Laravel pager
    carries the last page number; a page past the end returns 0 cards.
    """

    BASE = "https://gba.ge"
    BODY = "საქართველოს ადვოკატთა ასოციაციის ეთიკის კომისია"
    KIND = "self_regulatory_body"
    BINDING = "disciplinary sanction on a lawyer; appealable to the Supreme Court"
    ROOT = "ეთიკის_კომისია/გადაწყვეტილებები"
    PAGE_SIZE = 8

    # category key → (collegium path, outcome path, Georgian label); collegium
    # None = the outcome path is the full path below /ka/
    CATEGORIES = {
        "procedural_refusal": ("საპროცესო-კოლეგია", "დისციპლინური-დევნის-აღძვრაზე-უარი",
                               "საპროცესო კოლეგია — დისციპლინური დევნის აღძვრაზე უარი"),
        "procedural_termination": ("საპროცესო-კოლეგია", "წარმოების-შეწყვეტა",
                                   "საპროცესო კოლეგია — წარმოების შეწყვეტა"),
        "review_warning": ("განხილვის-კოლეგია",
                           "ეთიკის_კომისია - გადაწყვეტილებები - განხილვის კოლეგია - გაფრთხილება",
                           "განხილვის კოლეგია — გაფრთხილება"),
        "review_recommendation": ("განხილვის-კოლეგია", "კერძო-სარეკომენდაციო-ბარათი",
                                  "განხილვის კოლეგია — კერძო სარეკომენდაციო ბარათი"),
        "review_acquittal": ("განხილვის-კოლეგია", "პასუხისმგებლობის-დაკისრებაზე-უარი",
                             "განხილვის კოლეგია — პასუხისმგებლობის დაკისრებაზე უარი"),
        "review_termination": ("განხილვის-კოლეგია", "წარმოების-შეწყვეტა",
                               "განხილვის კოლეგია — წარმოების შეწყვეტა"),
        "plenary_warning": ("მთლიანი-შემადგენლობა", "ეთიკის_კომისია - გადაწყვეტილებები - მთლიანი შემადგენლობა-გაფრთხილება", "მთლიანი შემადგენლობა — გაფრთხილება"),
        "plenary_recommendation": ("მთლიანი-შემადგენლობა", "ეთიკის_კომისია - გადაწყვეტილებები - მთლიანი შემადგენლობა-კერძო-სარეკომენდაციო-ბარათი",
                                   "მთლიანი შემადგენლობა — კერძო სარეკომენდაციო ბარათი"),
        "plenary_acquittal": ("მთლიანი-შემადგენლობა", "ეთიკის_კომისია - გადაწყვეტილებები - მთლიანი შემადგენლობა-პასუხისმგებლობის-დაკისრებაზე-უარი",
                              "მთლიანი შემადგენლობა — პასუხისმგებლობის დაკისრებაზე უარი"),
        "plenary_suspension": ("მთლიანი-შემადგენლობა", "ეთიკის_კომისია - გადაწყვეტილებები - მთლიანი შემადგენლობა-საქმიანობის უფლების შეჩერება",
                               "მთლიანი შემადგენლობა — საქმიანობის უფლების შეჩერება"),
        "plenary_disbarment": ("მთლიანი-შემადგენლობა", "ეთიკის_კომისია - გადაწყვეტილებები - მთლიანი შემადგენლობა-საქმიანობის უფლების შეწყვეტა",
                               "მთლიანი შემადგენლობა — საქმიანობის უფლების შეწყვეტა"),
        "plenary_termination": ("მთლიანი-შემადგენლობა", "წარმოების-შეწყვეტა",
                                "მთლიანი შემადგენლობა — წარმოების შეწყვეტა"),
        "supreme_court": (None, "ეთიკის_კომისია/გადაწყვეტილებები/უზენაესი-სასამართლოს-სადისციპლინო-პალატა",
                          "უზენაესი სასამართლოს სადისციპლინო პალატა"),
        "recommendations_written": (None, "ეთიკის_კომისია/რეკომენდაციები/ეთიკის-კომისია-რეკომენდაციები-წერილობითი-რეკომენდაციები",
                                    "ეთიკის კომისიის წერილობითი რეკომენდაცია"),
        "recommendations_hotline": (None, "ეთიკის_კომისია/რეკომენდაციები/ცხელი-ხაზის-რეკომენდაციები",
                                    "ეთიკის კომისიის ცხელი ხაზის რეკომენდაცია"),
    }
    # categories that are actual sanctions / merits decisions
    SANCTIONS = ("review_warning", "review_recommendation", "plenary_warning",
                 "plenary_recommendation", "plenary_suspension", "plenary_disbarment")
    # default scope (category=None): every disciplinary decision listing
    DECISIONS = tuple(k for k in CATEGORIES if not k.startswith("recommendations_"))
    RECOMMENDATIONS = ("recommendations_written", "recommendations_hotline")
    # per-category overrides of the item metadata
    META = {
        "supreme_court": {"body": "საქართველოს უზენაესი სასამართლოს სადისციპლინო პალატა",
                          "authority_level": 4, "kind": "court",
                          "binding": "final — Supreme Court Disciplinary Chamber ruling on an "
                                     "appeal against a Bar Ethics Commission decision"},
        "recommendations_written": {"binding": "interpretive recommendation on the Code of "
                                               "Professional Ethics — not a sanction, not binding"},
        "recommendations_hotline": {"binding": "hotline (oral) recommendation on the Code of "
                                               "Professional Ethics — not a sanction, not binding"},
    }

    def __init__(self, rate_limit: float = 0.3):
        super().__init__(rate_limit)
        self._cache = {}

    def _url(self, category: str) -> str:
        coll, leaf, _ = self.CATEGORIES[category]
        path = leaf if coll is None else f"{self.ROOT}/{coll}/{leaf}"
        return f"{self.BASE}/ka/" + urllib.parse.quote(path)

    def _parse_page(self, raw: str, category: str) -> dict:
        """Listing HTML → {"items", "last_page"} or {"error"}."""
        items = []
        for m in re.finditer(r'<h1><a href="([^"]+\.pdf)"[^>]*>([^<]+)</a></h1>\s*<div>\s*<img[^>]*>\s*'
                             r'<h5>([^<]+)</h5>', raw):
            pdf = m.group(1)
            title = _clean(m.group(2))
            num = re.search(r"№\s*([\d/._-]+)", title) or re.search(r"საქმე\s+(\S+)", title)
            hid = re.search(r"/pdf/([^/]+?)\.pdf", pdf)
            items.append(self._item(
                id=hid.group(1) if hid else pdf,
                title=title, date=_norm_date(m.group(3)),
                number=num.group(1) if num else "", url=self._url(category), pdf_url=pdf,
                doc_type=self.CATEGORIES[category][2], category=category,
                **self.META.get(category, {}),
            ))
        if len(items) != len(re.findall(r'<h1><a href="[^"]+\.pdf"', raw)):
            return {"error": f"gba.ge cards did not parse (structure changed?): {self._url(category)}"}
        pager = 'class="pagination"' in raw
        if not items and not pager:
            return {"error": f"gba.ge listing has neither cards nor pager (empty or structure "
                             f"changed?): {self._url(category)}"}
        pages = [int(x) for x in re.findall(r'\?page=(\d+)"', raw)]
        return {"items": items, "last_page": max(pages + [1])}

    def _page_res(self, category: str, page: int) -> dict:
        key = (category, page)
        if key in self._cache:
            return self._cache[key]
        url = self._url(category) + (f"?page={page}" if page > 1 else "")
        raw = self._fetch(url)
        if raw.startswith("ERROR"):
            return {"error": f"gba.ge request failed: {raw}", "url": url}
        res = self._parse_page(raw, category)
        if "error" not in res:
            self._cache[key] = res
        return res

    def _page(self, category: str, page: int) -> list:
        """Backward-compatible: list of items (or [{"error"}])."""
        res = self._page_res(category, page)
        return [res] if "error" in res else res["items"]

    def category_total(self, category: str) -> dict:
        first = self._page_res(category, 1)
        if "error" in first:
            return first
        last = first["last_page"]
        if last == 1:
            return {"total": len(first["items"]), "last_page": 1}
        tail = self._page_res(category, last)
        if "error" in tail:
            return tail
        return {"total": (last - 1) * self.PAGE_SIZE + len(tail["items"]), "last_page": last}

    def search(self, query: str = "", page: int = 1, category: Optional[str] = None,
               max_pages: Optional[int] = None, page_size: int = 20) -> dict:
        """
        Args:
            query: case number fragment, e.g. '077/25' or 'დს-შ/02-26' ('' = browse).
                Matched against every page of the selected categories.
            page: result page (page_size items) — when browsing one category,
                page_size defaults to the site's 8 cards
            category: key of CATEGORIES; None = all disciplinary decisions (the
                12 Ethics Commission categories + supreme_court);
                'recommendations' = both recommendation listings
            max_pages: optional cap on listing pages per category for a query
                (None = all); hitting it sets truncated=True

        Returns:
            {"total", "page", "items", "complete", "truncated", "has_more",
             "per_category"} — total is exact when complete=True
        """
        if category == "recommendations":
            cats = list(self.RECOMMENDATIONS)
        elif category and category not in self.CATEGORIES:
            return {"error": f"unknown category {category!r}; use one of "
                             f"{list(self.CATEGORIES) + ['recommendations']}"}
        else:
            cats = [category] if category else list(self.DECISIONS)
        try:
            page = int(page)
            page_size = int(page_size) if not (category in self.CATEGORIES and not query) else self.PAGE_SIZE
        except (TypeError, ValueError):
            return {"error": "page and page_size must be integers"}
        if page < 1 or page_size < 1:
            return {"error": "page and page_size must be >= 1"}
        q = (query or "").strip().replace("_", "/").replace(".", "/")
        # a case number ending in a 2-digit year cannot be decided before that year,
        # and listings are newest first → stop a category once a page is older
        yy = re.search(r"[/-](\d{2})$", q)
        min_year = 2000 + int(yy.group(1)) if yy else None
        out, per_cat, cut = [], {}, []
        if q:
            for cat in cats:
                first = self._page_res(cat, 1)
                if "error" in first:
                    return first
                last, hits = first["last_page"], 0
                limit = min(last, max_pages) if max_pages else last
                for p in range(1, limit + 1):
                    res = self._page_res(cat, p)
                    if "error" in res:
                        return res
                    found = [it for it in res["items"] if q in it["number"] or q in it["title"]]
                    hits += len(found)
                    out.extend(found)
                    if not res["items"]:
                        break
                    if min_year and all(it["date"][:4].isdigit() and int(it["date"][:4]) < min_year
                                        for it in res["items"]):
                        break
                else:
                    if limit < last:
                        cut.append(cat)
                per_cat[cat] = hits
            out = _dedupe(out, "pdf_url")
            out.sort(key=lambda x: x["date"], reverse=True)
            start = (page - 1) * page_size
            res = {"total": len(out), "page": page, "page_size": page_size,
                   "items": out[start:start + page_size], "complete": not cut,
                   "truncated": bool(cut), "per_category": per_cat,
                   "has_more": start + page_size < len(out)}
            if cut:
                res["total_note"] = f"max_pages stopped the crawl of {cut}; more matches may exist"
            return res
        # browse
        if category in self.CATEGORIES:
            tot = self.category_total(category)
            if "error" in tot:
                return tot
            res = self._page_res(category, page) if page <= tot["last_page"] else {"items": []}
            if "error" in res:
                return res
            return {"total": tot["total"], "page": page, "page_size": self.PAGE_SIZE,
                    "items": res["items"], "complete": True, "truncated": False,
                    "has_more": page < tot["last_page"], "per_category": {category: tot["total"]}}
        need = page * page_size
        for cat in cats:
            tot = self.category_total(cat)
            if "error" in tot:
                return tot
            per_cat[cat] = tot["total"]
            for p in range(1, min(-(-need // self.PAGE_SIZE), tot["last_page"]) + 1):
                res = self._page_res(cat, p)
                if "error" in res:
                    return res
                out.extend(res["items"])
        out = _dedupe(out, "pdf_url")
        out.sort(key=lambda x: x["date"], reverse=True)
        total = sum(per_cat.values())
        start = (page - 1) * page_size
        return {"total": total, "page": page, "page_size": page_size,
                "items": out[start:start + page_size], "complete": True, "truncated": False,
                "has_more": start + page_size < total, "per_category": per_cat}

    def get_decision(self, id_or_url: str) -> dict:
        """Ethics decisions are PDFs only → returns {pdf_url, text: None}
        (extract the text with pdf_text). Pass the pdf_url from search()."""
        s = str(id_or_url).strip()
        for res in self._cache.values():
            for it in res["items"]:
                if s in (it.get("id"), it.get("pdf_url")):
                    return dict(it, text=None)
        if s.startswith("https://gba.ge/"):
            return self._item(id=s, url=s, pdf_url=s, text=None,
                              note="metadata unknown — not listed by a search in this session")
        return {"error": "unknown id — pass the pdf_url from bar_ethics_search"}


# ══════════════════════════════════════════════════════════════
#  Live test
# ══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    failures = []

    def check(label, ok, detail=""):
        mark = "✓" if ok else "✗"
        print(f"  {mark} {label}" + (f"  [{detail}]" if detail not in ("", None) else ""))
        if not ok:
            failures.append(label)
        return ok

    def show(label, res, n=2):
        if "error" in res:
            return check(label, False, res["error"])
        total = res.get("total", res.get("total_pages"))
        check(f"{label}: total={total} items={len(res['items'])} complete={res.get('complete')}",
              bool(res["items"]))
        for it in res["items"][:n]:
            print(f"      [{it['date']}] {it['number'] or ''} {it['title'][:90]}"
                  f"{'  pdf' if it.get('pdf_url') else ''}")
        return bool(res["items"])

    def iso(it):
        return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", it.get("date") or ""))

    print("=== MoF Dispute Resolution Council (InfoHub) ===")
    mof = TaxDisputeCouncilAPI()
    r = mof.search("დღგ", page_size=3)
    show("search 'დღგ'", r)
    show("search number", mof.search(number="104738/1/2026"))
    # decision-date filter: 2018-2019 decisions exist (they were uploaded in 2022-23)
    r1819 = mof.search(date_from="2018-01-01", date_to="2019-12-31", page_size=98)
    check("decision-date filter 2018-2019 finds the pre-2020 decisions",
          r1819.get("total", 0) >= 20 and all("2018-01-01" <= it["date"] <= "2019-12-31"
                                              for it in r1819.get("items", [])), r1819.get("total"))
    show("2025-01 partly upheld", mof.search(date_from="2025-01-01", date_to="2025-02-01",
                                              outcome=3, page_size=3))
    check("leading-space number found without the space",
          mof.search(number="27627/2/2026").get("total") == 1)
    check("bad date → error", "error" in mof.search(date_from="2018/01/01"))
    check("bad id → 'not found'", mof.get_decision(999999999).get("error") == "document not found")
    if r.get("items"):
        d = mof.get_decision(r["items"][0]["id"])
        check(f"get_decision: {d.get('title')} outcome={d.get('outcome')} "
              f"text={len(d.get('text') or '')} chars", len(d.get("text") or "") > 500)

    print("\n=== Revenue Service dispute council (InfoHub) ===")
    rsd = RevenueServiceDisputeAPI()
    r = rsd.search("ქონების გადასახადი", page_size=3)
    show("search 'ქონების გადასახადი'", r)
    if r.get("items"):
        d = rsd.get_decision(r["items"][0]["unique_key"])
        check(f"get_decision(by GUID): text={len(d.get('text') or '')} chars", bool(d.get("text")))
        check("MoF tool refuses an RS order", bool(mof.get_decision(r["items"][0]["id"]).get("wrong_type")))
    check("RS decisions before 2018 exist (2016→)",
          rsd.search(date_to="2017-12-31", page_size=1).get("total", 0) > 0)

    print("\n=== Tax guidance (InfoHub) ===")
    tg = TaxGuidanceAPI()
    show("public decisions", tg.search(page_size=3))
    r = tg.search("დივიდენდი", doc_type="situational_guide", page_size=10)
    show("situational guides 'დივიდენდი'", r)
    check("registry index row (13447) is not returned", all(it["id"] != 13447 for it in r.get("items", [])))
    a = tg.search(doc_type="all_disputes", page_size=1).get("total", 0)
    c = tg.search(doc_type="tax_court_decision", page_size=1).get("total", 0)
    m = mof.search(page_size=1).get("total", 0)
    s = rsd.search(page_size=1).get("total", 0)
    check(f"all_disputes = RS + MoF ({a} = {s} + {m}); court decisions ({c}) not included", a == s + m)
    for key in ("international_agreement", "methodological_guidance", "subordinate_act",
                "municipal_property_tax"):
        show(f"doc_type {key}", tg.search(doc_type=key, page_size=1), n=1)
    if r.get("items"):
        d = tg.get_decision(r["items"][0]["id"])
        print(f"      get_decision: attachments={[x['name'] for x in d.get('attachments', [])]} "
              f"text={len(d.get('text') or '')} chars")

    print("\n=== Competition & Consumer Protection Agency ===")
    cc = CompetitionAgencyAPI()
    r = cc.search(category="mergers", page_size=3)
    show("browse mergers", r)
    check("mergers total is the real total (>= 80), not the crawled count", r.get("total", 0) >= 80)
    r = cc.search(category="consumer", page_size=5)
    show("browse consumer", r)
    check("consumer items have real titles and ISO dates",
          bool(r.get("items")) and all(iso(it) and "<!--" not in it["title"] and "-->" not in it["title"]
                                       for it in r["items"]))
    check("consumer total >= 600", r.get("total", 0) >= 600, r.get("total"))
    allr = cc.search(page_size=3)
    check("no-category browse includes the newest consumer decision",
          bool(allr.get("items")) and bool(r.get("items")) and allr["items"][0]["date"] >= r["items"][0]["date"])
    q = cc.search("მოვაჭრ", category="consumer", page_size=3)
    check("query crawls every consumer page (complete, > 150 hits)",
          bool(q.get("complete")) and q.get("total", 0) > 150, q.get("total"))
    r = cc.search("ფარმაცევტ")
    show("search 'ფარმაცევტ' (all categories)", r)
    if r.get("items"):
        check("get_decision", bool(cc.get_decision(r["items"][0]["id"]).get("pdf_url")))

    print("\n=== Public Defender ===")
    pd = PublicDefenderAPI()
    show("browse general proposals", pd.search(section="general_proposals", page_size=3))
    r = pd.search("დისკრიმინაცი", section="recommendations", max_pages=4)
    check("max_pages limit is reported as truncated", r.get("truncated") is True and r.get("total") is None)
    r = pd.search("დისკრიმინაცი", section="recommendations")
    show("recommendations 'დისკრიმინაცი' (all pages)", r)
    check("full crawl is complete", r.get("complete") is True)
    show("amicus curiae briefs", pd.search(section="amicus_curiae", page_size=3))
    show("special reports", pd.search(section="special_reports", page_size=3))
    p = pd.search(section="proposals", page_size=1)
    if p.get("items"):
        d = pd.get_decision(p["items"][0]["id"])
        check("bare proposal slug is labelled 'proposals'", d.get("section") == "proposals", d.get("section"))
        check(f"get_decision: text={len(d.get('text') or '')} chars pdf={d.get('pdf_url')}", bool(d.get("text")))

    print("\n=== Procurement Dispute Resolution Council ===")
    pr = ProcurementDisputeAPI()
    r = pr.search("თბილისის მერია", status=60)
    show("Tbilisi City Hall, upheld", r)
    show("2015 page 2", pr.search(date_from="2015-01-01", date_to="2015-12-31", page=2))
    r2 = pr.search("შლეგელ კონსალტინგ ენჯინირს ჯორჯია")
    check("a complainant that is also a procuring entity is found as complainant",
          r2.get("resolved_as") == "complainant" and bool(r2.get("items")), r2.get("error"))
    amb = pr.search("შინაგან საქმეთა სამინისტრო")
    check("ambiguous organisation returns candidates, not a silent pick",
          bool(amb.get("ambiguous")) and bool(amb.get("candidates")))
    check("bad complaint id → not found", "not found" in (pr.get_decision("999999999").get("error") or ""))
    if r.get("items"):
        d = pr.get_decision(r["items"][0]["id"])
        check(f"get_decision: {d.get('number')} status={d.get('status')} "
              f"docs={len(d.get('documents') or [])}", bool(d.get("number")))

    print("\n=== Bar Association Ethics Commission ===")
    be = BarEthicsAPI()
    show("plenary disbarments", be.search(category="plenary_disbarment"))
    show("browse warnings p2", be.search(category="review_warning", page=2))
    r = be.search("077/25")
    check("query '077/25' without category finds the procedural-collegium case",
          any(it["number"] == "077/25" for it in r.get("items", [])), r.get("total"))
    r = be.search(category="supreme_court")
    show("Supreme Court Disciplinary Chamber", r)
    check("Supreme Court items carry authority_level 4 and a case number",
          bool(r.get("items")) and all(it["authority_level"] == 4 and it["number"] for it in r["items"]))
    show("ethics recommendations", be.search(category="recommendations", page_size=3))

    print("\n" + ("ALL PASSED" if not failures else f"{len(failures)} FAILED: {failures}"))
    sys.exit(1 if failures else 0)
