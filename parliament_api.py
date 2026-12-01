#!/usr/bin/env python3
"""
parliament_api.py — Parliament of Georgia legislative tracker (info.parliament.ge)
==================================================================================
Bills (კანონპროექტები) before they reach matsne: what is being drafted, by whom,
which hearing it is at, and the attached documents (draft text, explanatory
note, current wording of the articles being amended, committee conclusions).

Zero dependencies (stdlib only), matching matsne_api.py / court_api.py style.
The site is an ExtJS app; its REST endpoints (reverse-engineered 2026-10-29
from app.js + network traffic) return JSON and work without a browser:

  GET /law/1/bill?searchItem=&billTypeId=&page=&start=&limit=  — bill search
      searchItem = bill name OR package name OR a sibling bill's name; billTypeId
      is IGNORED when searchItem is set. Advanced-search fields (app.js
      SearchBill form) DO combine with billTypeId server-side: billName,
      packageName, billDescription (substring), registrationNumber,
      documentNumber, initiator, author, registrationDate1/2 (d-m-Y) …
      ExtJS `filter` JSON (property billType.id / billTypeId) is ignored.
  GET /law/1/bill/{id}                                         — one bill
  GET /law/1/billPackage/{package_id}/bill                     — bills in a package
  GET /law/1/bill/{id}/billReview                              — stages (hearings)
  GET /law/1/billReview/{review_id}/billReviewContent          — stage files
  GET /law/1/billReview/{review_id}/billCommittee              — committees
  GET /law/lib/1/billType                                      — bill types
  GET /file/1/BillReviewContent/{file_id}                      — file download (PDF/DOC)

Dates come back as DD-MM-YYYY. The advanced-search date fields (registrationDate1/2) honour ONLY
DD-MM-YYYY — any other format is silently ignored by the server (it returns everything), so the
wrapper converts. The advanced fields are also ignored together with searchItem (the date filter
does not apply to a searchItem query), so a query + filters search uses billName. registrationNumber
is an EXACT match (the whole number, e.g. "388/2-XIმპ-1"); initiator is a substring match.

Usage:
    from parliament_api import ParliamentAPI
    p = ParliamentAPI()
    r = p.search_bills("საგადასახადო კოდექსი", bill_type_id=1)   # stem applied: "...კოდექს"
    bill = p.get_bill(8235)
"""

import json
import os
import re
import threading
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from court_api import _BaseAPI


class ParliamentAPI(_BaseAPI):
    """Parliament of Georgia bill tracker (საკანონმდებლო მაცნე-მდე ეტაპი)."""

    BASE = "https://info.parliament.ge"
    PAGE_MAX = 50  # larger "limit" values return an empty body
    PENDING_SCAN_PAGES = 12  # pending_only scans at most this many 50-row pages

    # info.parliament.ge answers HTTP 403 to datacenter IPs (WAF), while the same request from a
    # Georgian residential IP returns 200. Callers that have such an egress can expose it as an
    # HTTP proxy; we then send ONLY this origin's traffic through it. Resolution order:
    #   1. env ORDO_PARLIAMENT_PROXY        e.g. http://127.0.0.1:8080
    #   2. ~/.config/ordo/egress.json       {"parliament_proxy": "http://127.0.0.1:8080"}
    # Unset → plain direct requests (current behaviour, 403 included).
    PROXY_ENV = "ORDO_PARLIAMENT_PROXY"

    def _parliament_proxy(self) -> str:
        proxy = os.environ.get(self.PROXY_ENV, "").strip()
        if proxy:
            return proxy
        cfg_path = os.path.join(os.path.expanduser("~"), ".config", "ordo", "egress.json")
        try:
            with open(cfg_path, encoding="utf-8") as fh:
                return str(json.load(fh).get("parliament_proxy") or "").strip()
        except (OSError, ValueError):
            return ""

    def _opener(self):
        """Return a proxy-routed opener for this origin, else None (direct)."""
        proxy = self._parliament_proxy()
        if not proxy:
            return None
        cached = getattr(self, "_proxy_opener", None)
        if cached is not None and cached[0] == proxy:
            return cached[1]
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        self._proxy_opener = (proxy, opener)
        return opener

    # Most useful billTypeId values (full list: bill_types())
    BILL_TYPES = {
        1: "საქართველოს კანონის პროექტი",
        2: "საქართველოს პარლამენტის დადგენილების პროექტი",
        11: "საქართველოს ორგანული კანონის პროექტი",
        12: "საქართველოს კონსტიტუციური კანონის პროექტი",
        17: "კოდექსი",
    }

    # Georgian case endings stripped from the LAST query word (longest first): the site matches
    # a plain substring, and amendments are titled "...კოდექსში ცვლილების..." so the dictionary
    # form "კოდექსი" misses ~99% of them while the stem "კოდექს" finds them all.
    _CASE_ENDINGS = ("ის", "ში", "ით", "მა", "ად", "ს", "ი")
    FILE_SIZE_NOTE = ("listed_size is the size the site lists BEFORE it stamps the download: "
                      "PDFs download about 10% larger (DOC/DOCX sizes match)")

    def _get_json(self, path: str, params: dict = None):
        url = f"{self.BASE}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        raw = self._request(url, accept_json=True)
        if raw.startswith("ERROR"):
            return {"error": raw}
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"error": "Invalid JSON", "raw": raw[:200]}

    def _normalize_bill(self, item: dict) -> dict:
        package = item.get("billPackage") or {}
        stages = item.get("billReviewTypes") or []
        procedure = package.get("reviewProcedureType")
        return {
            "id": item.get("id"),
            "name": item.get("billName"),
            "description": item.get("billDescription"),
            "type": (item.get("billType") or {}).get("name"),
            "registration_number": package.get("registrationNumber"),
            "registration_date": package.get("registrationDate"),
            "initiator": package.get("initiator"),
            "author": package.get("author"),
            "package_id": package.get("id"),
            "package_name": package.get("packageName"),
            "bills_in_package": package.get("billCount"),
            # e.g. "ინიციატორი ითხოვს პროექტის დაჩქარებული წესით განხილვას" (expedited procedure)
            "review_procedure": procedure.get("name") if isinstance(procedure, dict) else procedure,
            "procedure_confirmed": package.get("confirmedProcedure"),
            "bill_note": item.get("billNote") or None,
            "stages": [s.get("name") for s in stages],
            "current_stage": stages[-1].get("name") if stages else None,
            "finished": bool(stages and stages[-1].get("finalReview")),
            "url": f"{self.BASE}/#law-drafting/{item.get('id')}",
        }

    # ── input handling ────────────────────────────────────────

    @classmethod
    def stem_query(cls, query: str) -> str:
        """
        Strip a Georgian case ending from the LAST word of `query` (the stem the site matches):
        "საგადასახადო კოდექსი" / "…კოდექსის" / "…კოდექსში" → "საგადასახადო კოდექს".
        The stem keeps ≥ 3 letters; a last word without Georgian letters is left alone.
        """
        words = (query or "").split()
        if not words or not re.search(r"[ა-ჰ]", words[-1]):
            return " ".join(words)
        last = words[-1]
        for end in cls._CASE_ENDINGS:
            if last.endswith(end) and len(last) - len(end) >= 3:
                words[-1] = last[:-len(end)]
                break
        return " ".join(words)

    @staticmethod
    def _int(value, name: str, lo: int, hi: int = None):
        """Validated integer (bool / float / text are rejected) or ValueError."""
        if isinstance(value, str) and value.strip().lstrip("-").isdigit():
            value = int(value)
        if isinstance(value, bool) or not isinstance(value, int) or value < lo or \
                (hi is not None and value > hi):
            rng = f"between {lo} and {hi}" if hi is not None else f">= {lo}"
            raise ValueError(f"{name} must be an integer {rng} (got {value!r})")
        return value

    @staticmethod
    def _date(value, name: str) -> str:
        """DD/MM/YYYY, DD-MM-YYYY, DD.MM.YYYY or YYYY-MM-DD → the site's DD-MM-YYYY ('' if empty)."""
        text = str(value or "").strip()
        if not text:
            return ""
        fmts = (("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d") if re.match(r"^\d{4}\D", text)
                else ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y"))
        for fmt in fmts:
            try:
                return datetime.strptime(text, fmt).strftime("%d-%m-%Y")
            except ValueError:
                continue
        raise ValueError(f"{name}: unrecognized or impossible date {text!r} — use DD/MM/YYYY, "
                         "DD-MM-YYYY or YYYY-MM-DD")

    # ── search ────────────────────────────────────────────────

    def search_bills(self, query: str = "", bill_type_id: int = None,
                     page: int = 1, limit: int = 20, scan_related=None,
                     exact_query: bool = False, registered_from: str = "",
                     registered_to: str = "", initiator: str = "",
                     registration_number: str = "", pending_only: bool = False) -> dict:
        """
        Search bills, newest first.

        Args:
            query: Free text matched against bill / package names (Georgian). The LAST word
                is reduced to its stem (case ending stripped: "კოდექსი" → "კოდექს") because
                the site matches substrings and amendments are titled "…კოდექსში…";
                exact_query=True sends the text unchanged. The result reports query_original
                and query_used.
            bill_type_id: Filter by type — 1 = law draft, 11 = organic law (labour code,
                election code …), 12 = constitutional law, 2 = parliament resolution
                (see bill_types())
            page / limit: Pagination (page ≥ 1; limit 1..50 — anything else is an error)
            scan_related: only with query + bill_type_id — whether to also collect
                "related" bills (query only in the package / a sibling bill, not in
                the bill's own name). None (default) = only when the requested page
                runs past the name matches; True = always (exact total, slower);
                False = never.
            exact_query: do not stem the query
            registered_from / registered_to: registration date range, inclusive
                (DD/MM/YYYY, DD-MM-YYYY or YYYY-MM-DD; converted to the site's DD-MM-YYYY)
            initiator: substring of the initiator's name ("მთავრობა", "ფრაქცია"…)
            registration_number: the EXACT registration number ("388/2-XIმპ-1")
            pending_only: keep only bills whose last stage is not final (finished=False).
                Done client-side over the newest PENDING_SCAN_PAGES × 50 matches — see
                total / total_at_least / has_more for what is exact.

            Dates / initiator / registration number are applied server-side, but the site
            ignores them together with its free-text field, so a query + filters search uses
            the bill NAME field (bills related only through their package are then not
            included, and scan_related=True is refused). pending_only likewise lists name
            matches only.

        Returns:
            {"total": int|None, "total_at_least": int, "has_more": bool,
             "query_original", "query_used", "filters": {...applied...},
             "bills": [... each with name_match ...]}
            With query + bill_type_id also: name_matches, related_scanned,
            text_matches, scanned, note. With pending_only: pending_only, scanned, scanned_of.
        """
        try:
            page = self._int(page, "page", 1)
            limit = self._int(limit, "limit", 1, self.PAGE_MAX)
            if bill_type_id is not None:
                bill_type_id = self._int(bill_type_id, "bill_type_id", 1)
            d_from = self._date(registered_from, "registered_from")
            d_to = self._date(registered_to, "registered_to")
            if d_from and d_to and (datetime.strptime(d_from, "%d-%m-%Y") >
                                    datetime.strptime(d_to, "%d-%m-%Y")):
                raise ValueError(f"registered_from {d_from} is after registered_to {d_to}")
        except ValueError as e:
            return {"error": str(e)}
        if not isinstance(query, str):
            return {"error": f"query must be a string (got {query!r})"}
        original = " ".join(query.split())
        used = original if exact_query else self.stem_query(original)
        extra = {}
        if d_from:
            extra["registrationDate1"] = d_from
        if d_to:
            extra["registrationDate2"] = d_to
        if str(initiator or "").strip():
            extra["initiator"] = " ".join(str(initiator).split())
        if str(registration_number or "").strip():
            extra["registrationNumber"] = str(registration_number).strip()
        if extra and scan_related is True:
            return {"error": "scan_related=True cannot be combined with registered_from / "
                             "registered_to / initiator / registration_number: related bills "
                             "cannot be filtered server-side. Drop scan_related (name matches "
                             "are filtered by the site)."}
        if extra and scan_related is None:
            scan_related = False
        if pending_only:
            res = self._search_pending(used, bill_type_id, page, limit, extra)
        else:
            res = self._search_page(used, bill_type_id, page, limit, extra, scan_related)
        if "error" in res:
            return res
        res.update(query_original=original, query_used=used, filters=dict(extra))
        if extra and original and not bill_type_id:
            res["note"] = ("filters applied → matched on the bill NAME only (the site ignores "
                           "filters together with its free-text field); bills related to the "
                           "query only through their package are not listed")
        return res

    SORT = json.dumps([{"property": "billPackage.registrationDate", "direction": "DESC"}])

    def _search_page(self, query: str, bill_type_id, page: int, limit: int, extra: dict,
                     scan_related=None) -> dict:
        # "id" sorts as a string server-side; the package date sorts correctly
        sort = self.SORT
        if query and bill_type_id:
            return self._search_filtered(query, bill_type_id, page, limit, sort,
                                         scan_related, extra=extra)
        params = {"page": page, "start": (page - 1) * limit, "limit": limit, "sort": sort}
        if query and extra:
            params["billName"] = query      # advanced fields are ignored with searchItem
        else:
            params["searchItem"] = query
        params.update(extra)
        if bill_type_id:
            params["billTypeId"] = bill_type_id
        res = self._get_json("/law/1/bill", params)
        if "error" in res:
            return res
        total = res.get("total", 0)
        return {"total": total, "total_at_least": total, "has_more": page * limit < total,
                "bills": [self._with_name_match(self._normalize_bill(i), query)
                          for i in res.get("list", [])]}

    @staticmethod
    def _with_name_match(bill: dict, query: str) -> dict:
        # searchItem also matches the package name, so a bill can be a hit only
        # because a sibling bill in its package mentions the query
        bill["name_match"] = bool(query) and query.lower() in (bill.get("name") or "").lower()
        return bill

    # Parallel page fetches: the server spends ~0.1 s per returned row (a 50-row
    # page takes 3–7 s) but serves concurrent requests in parallel — measured
    # 8 × 50-row pages: 38.5 s sequential, 11.1 s with 4 workers, 7.3 s with 8.
    SCAN_WORKERS = 6

    def __init__(self, rate_limit: float = 0.3):
        super().__init__(rate_limit)
        self._rate_lock = threading.Lock()

    def _wait_rate_limit(self):
        # thread-safe variant of _BaseAPI's: request STARTS stay ≥ rate_limit apart
        with self._rate_lock:
            super()._wait_rate_limit()

    def _search_pending(self, query: str, bill_type_id, page: int, limit: int,
                        extra: dict) -> dict:
        """
        pending_only: the site has no stage filter (the stage / finished parameters it
        accepts are ignored), so scan the newest PENDING_SCAN_PAGES × 50 matches and keep the
        bills whose last stage is not final. Stops as soon as the requested page is full.
        """
        start, end = (page - 1) * limit, page * limit
        first = self._search_page(query, bill_type_id, 1, self.PAGE_MAX, extra, scan_related=False)
        if "error" in first:
            return first
        under_total = first.get("total") or 0
        pending, scanned = [], 0

        def take(res):
            nonlocal scanned
            rows = res.get("bills", [])
            scanned += len(rows)
            pending.extend(b for b in rows if not b["finished"])

        take(first)
        last = min(self.PENDING_SCAN_PAGES, -(-under_total // self.PAGE_MAX))
        p = 2
        with ThreadPoolExecutor(max_workers=self.SCAN_WORKERS) as pool:
            while p <= last and len(pending) < end:
                batch = list(range(p, min(p + self.SCAN_WORKERS, last + 1)))
                results = list(pool.map(
                    lambda n: self._search_page(query, bill_type_id, n, self.PAGE_MAX, extra,
                                                scan_related=False), batch))
                for res in results:             # map keeps page order
                    if "error" in res:
                        return res
                    take(res)
                p = batch[-1] + 1
        exhausted = scanned >= under_total
        return {"total": len(pending) if exhausted else None,
                "total_at_least": len(pending),
                "has_more": end < len(pending) or not exhausted,
                "pending_only": True, "scanned": scanned, "scanned_of": under_total,
                "note": (f"pending_only is a client-side filter (finished = last stage not "
                         f"final) over the {scanned} newest of {under_total} name matches"
                         + ("" if exhausted else "; older matches were not scanned, so "
                            "`total` is unknown and `total_at_least` is a lower bound")
                         + "; bills related only through their package are not included. "
                           "Old bills that were never adopted or rejected stay 'pending' on the "
                           "site — check registration_date before treating one as live"),
                "bills": pending[start:end]}

    def _search_filtered(self, query: str, bill_type_id: int, page: int, limit: int,
                         sort: str, scan_related=None, scan_pages: int = 10,
                         extra: dict = None) -> dict:
        """
        Type-filtered text search. The server ignores billTypeId together with
        searchItem, but honours it with the advanced-search field billName
        (substring of the bill's own name — exactly the name_match set):

          1. name matches  — GET /law/1/bill?billName=q&billTypeId=t (server-side,
             exact, one request per page; `extra` = date / initiator / number filters)
          2. related bills — searchItem also hits bills whose package / sibling bill
             mentions q; those can only be type-filtered client-side, so the newest
             scan_pages × PAGE_MAX searchItem hits are fetched in parallel batches,
             stopping early once the requested page is filled (unless exhaustive).
             Never done together with `extra` filters (the site ignores them there).

        Order: name matches (newest first), then related bills (newest first).
        """
        extra = extra or {}
        start, end = (page - 1) * limit, page * limit
        res = self._get_json("/law/1/bill", {"billName": query, "billTypeId": bill_type_id,
                                             "page": page, "start": start,
                                             "limit": limit, "sort": sort, **extra})
        if "error" in res:
            return res
        name_total = res.get("total", 0)
        bills = [self._with_name_match(self._normalize_bill(i), query) for i in res.get("list", [])]
        for b in bills:
            b["name_match"] = True  # server matched the name (normalization-safe)

        exhaustive = scan_related is True
        if extra or scan_related is False or (scan_related is None and end <= name_total):
            if extra:
                note = ("name matches only (server-side billName + billTypeId + filters); the "
                        "site cannot filter package-related bills")
            elif scan_related is False:
                note = "name matches only (server-side billName + billTypeId)"
            else:
                note = ("name matches only (server-side billName + billTypeId); bills "
                        "related to the query only via their package are listed after "
                        "them — request a later page or scan_related=True")
            return {"total": None if scan_related is None else name_total,
                    "total_at_least": name_total, "has_more": end < name_total,
                    "name_matches": name_total, "related_scanned": False,
                    "note": note, "bills": bills}

        want = end - name_total  # related bills needed to fill this page
        related, total, scanned = [], 0, 0

        def fetch(p):
            return self._get_json("/law/1/bill", {"searchItem": query, "page": p,
                                                  "start": (p - 1) * self.PAGE_MAX,
                                                  "limit": self.PAGE_MAX, "sort": sort})

        def take(page_res):
            nonlocal total, scanned
            total = page_res.get("total", total)
            rows = page_res.get("list", [])
            scanned += len(rows)
            for i in rows:
                if (i.get("billType") or {}).get("id") != bill_type_id:
                    continue
                b = self._with_name_match(self._normalize_bill(i), query)
                if not b["name_match"]:
                    related.append(b)

        first = fetch(1)
        if "error" in first:
            return first
        take(first)
        last = min(scan_pages, -(-total // self.PAGE_MAX))
        p = 2
        with ThreadPoolExecutor(max_workers=self.SCAN_WORKERS) as pool:
            while p <= last and (exhaustive or len(related) < want):
                # exhaustive: everything at once; otherwise one batch at a time so
                # we can stop as soon as the requested page is filled
                step = last if exhaustive else self.SCAN_WORKERS
                batch = list(range(p, min(p + step, last + 1)))
                for page_res in pool.map(fetch, batch):  # map keeps page order
                    if "error" in page_res:
                        return page_res
                    take(page_res)
                p = batch[-1] + 1
        complete = scanned >= total
        r_start, r_end = max(0, start - name_total), max(0, want)
        full_total = name_total + len(related)
        return {"total": full_total if complete else None,
                "total_at_least": full_total,
                "has_more": (end < full_total) if complete else True,
                "name_matches": name_total, "related_scanned": True,
                "text_matches": total, "scanned": scanned,
                "note": (f"name matches server-side; related bills filtered client-side over "
                         f"the {scanned} newest of {total} text matches"),
                "bills": (bills if start < name_total else []) + related[r_start:r_end]}

    def bill_types(self) -> dict:
        """All bill types: {"total", "list": [{id, name}]}."""
        return self._get_json("/law/lib/1/billType")

    def get_bill(self, bill_id: int, with_files: bool = True) -> dict:
        """
        One bill with its legislative history: every stage (initiated version,
        I/II/III hearing, resolution, adopted law) with dates, vote counts,
        committees and downloadable files.

        Returns:
            {..bill fields.., "stages": [{name, dates, session_number, bureau_number,
             votes_for, votes_against, resolution, committees,
             files: [{type, date, format, listed_size, url}]}]}
            {"error": "Bill N not found"} for an unknown id.
        """
        try:
            bill_id = self._int(bill_id, "bill_id", 1)
        except ValueError as e:
            return {"error": str(e)}
        res = self._get_json(f"/law/1/bill/{bill_id}")
        if isinstance(res, dict) and "error" in res:
            return res
        # an unknown id answers [null] (not []), so check the element too
        if not isinstance(res, list) or not res or not isinstance(res[0], dict):
            return {"error": f"Bill {bill_id} not found"}
        bill = self._normalize_bill(res[0])

        reviews = self._get_json(f"/law/1/bill/{bill_id}/billReview")
        if isinstance(reviews, dict) and "error" in reviews:
            bill["stages_error"] = reviews["error"]
            return bill
        stages = []
        for r in reviews:
            stage = {
                "review_id": r.get("id"),
                "name": r.get("reviewTypeName") or (r.get("billReviewType") or {}).get("name"),
                "bureau_review_date": r.get("bureauReviewDate"),
                "session_review_date": r.get("sessionReviewDate"),
                "review_from": r.get("billReviewFromDate"),
                "review_to": r.get("billReviewToDate"),
                "document_number": r.get("documentNumber"),
                "session_number": r.get("sessionNumber"),
                "bureau_number": r.get("bureauNumber"),
                "votes_for": r.get("voteY"),
                "votes_against": r.get("voteN"),
                "resolution": r.get("billReviewResolution") or None,
                "note": r.get("billReviewNote") or None,
            }
            if with_files:
                files = self._get_json(f"/law/1/billReview/{r.get('id')}/billReviewContent")
                stage["files"] = [] if isinstance(files, dict) else [{
                    "type": (f.get("billReviewAttachmentType") or {}).get("name"),
                    "date": f.get("note"),
                    "format": (f.get("extension") or "").lstrip("."),
                    "listed_size": f.get("size"),
                    "url": f"{self.BASE}/file/1/BillReviewContent/{f.get('id')}",
                } for f in files]
                committees = self._get_json(f"/law/1/billReview/{r.get('id')}/billCommittee")
                stage["committees"] = [] if isinstance(committees, dict) else [{
                    "name": c.get("nodeName"),
                    "role": (c.get("billCommitteeType") or {}).get("name"),
                } for c in committees]
            stages.append(stage)
        bill["stages"] = stages
        if with_files and any(s.get("files") for s in stages):
            bill["file_size_note"] = self.FILE_SIZE_NOTE
        return bill

    def get_package_bills(self, package_id: int) -> dict:
        """All bills in one legislative package (a main law + its accompanying amendments)."""
        try:
            package_id = self._int(package_id, "package_id", 1)
        except ValueError as e:
            return {"error": str(e)}
        # PAGE_MAX is a server limit: a larger `limit` returns an empty body,
        # so a 100-row request used to make every package look empty.
        items, page, total = [], 1, None
        while True:
            res = self._get_json(f"/law/1/billPackage/{package_id}/bill",
                                 {"page": page, "start": (page - 1) * self.PAGE_MAX,
                                  "limit": self.PAGE_MAX})
            if "error" in res:
                return res
            batch = (res.get("list") or []) if isinstance(res, dict) else res
            if not batch:
                break
            items.extend(batch)
            if total is None and isinstance(res, dict):
                total = res.get("total")
            if total is not None and len(items) >= int(total):
                break
            if len(batch) < self.PAGE_MAX:
                break
            page += 1
            if page > 20:  # safety valve: a package this large is not expected
                break
        return {"package_id": package_id, "total": total if total is not None else len(items),
                "bills": [self._normalize_bill(i) for i in items if isinstance(i, dict)]}


# ── CLI Test ───────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    import time
    sys.stdout.reconfigure(encoding="utf-8")
    p = ParliamentAPI()

    print("=" * 60)
    print("PARLIAMENT (info.parliament.ge) — TEST")
    print("=" * 60)

    print("\nLatest law drafts:")
    r = p.search_bills(bill_type_id=1, limit=5)
    print(f"  Total law drafts: {r.get('total')} (has_more={r.get('has_more')})")
    for b in r.get("bills", []):
        print(f"  {b['registration_date']} | {b['registration_number']} | {b['current_stage']} | {b['name'][:60]}")

    print("\nSearch 'საგადასახადო კოდექს':")
    r = p.search_bills("საგადასახადო კოდექს", limit=3)
    print(f"  Total: {r.get('total')}")
    for b in r.get("bills", []):
        print(f"  ID:{b['id']} | {b['type']} | {b['name'][:60]}")

    print("\nStem normalization: nominative == stem (type 1, name matches):")
    t0 = time.time()
    a = p.search_bills("საგადასახადო კოდექსი", bill_type_id=1, limit=3)
    b = p.search_bills("საგადასახადო კოდექს", bill_type_id=1, limit=3)
    old = p.search_bills("საგადასახადო კოდექსი", bill_type_id=1, limit=1, exact_query=True)
    print(f"  nominative -> query_used={a.get('query_used')!r} name_matches={a.get('name_matches')}"
          f"; stem -> {b.get('name_matches')}; exact_query keeps the old behaviour "
          f"({old.get('name_matches')}) ({time.time() - t0:.1f}s)")
    assert a.get("name_matches") == b.get("name_matches") and a["name_matches"] > 100, (a, b)
    print(f"  fast path reports total_at_least={a.get('total_at_least')} has_more={a.get('has_more')}")
    for x in a.get("bills", []):
        print(f"  ID:{x['id']} | {x['registration_date']} | name_match={x['name_match']} | {x['name'][:50]}")

    print("\nDate filter (registered 01/10/2026 .. 31/10/2026, ISO input also accepted):")
    r1 = p.search_bills(bill_type_id=1, registered_from="01/10/2026", registered_to="2026-10-31", limit=3)
    r0 = p.search_bills(bill_type_id=1, limit=1)
    print(f"  filtered total={r1.get('total')} vs unfiltered {r0.get('total')}; filters={r1.get('filters')}")
    assert r1["total"] < r0["total"]

    print("\nPending only (tax code amendments, name matches):")
    r = p.search_bills("საგადასახადო კოდექსი", bill_type_id=1, pending_only=True, limit=5)
    print(f"  total={r.get('total')} total_at_least={r.get('total_at_least')} has_more={r.get('has_more')} "
          f"scanned={r.get('scanned')}/{r.get('scanned_of')}")
    for x in r.get("bills", []):
        print(f"  ID:{x['id']} | {x['current_stage']} | finished={x['finished']} | {x['name'][:50]}")

    print("\nInput validation (no hang, explicit errors):")
    for kw in ({"limit": 0}, {"limit": -1}, {"limit": 51}, {"page": 0}, {"registered_from": "31/13/2026"}):
        print(f"  {kw} -> {p.search_bills('x', **kw)}")
    print(f"  get_bill(99999999) -> {p.get_bill(99999999)}")
    print(f"  get_bill(0) -> {p.get_bill(0)}")

    print("\nBill 8235 with stages and files:")
    bill = p.get_bill(8235)
    print(f"  {bill.get('name')} | finished={bill.get('finished')}")
    for s in bill.get("stages", []):
        print(f"  - {s['name']} | session {s['session_review_date']} | "
              f"votes {s['votes_for']}/{s['votes_against']} | files {len(s.get('files', []))}")
    print(f"  {bill.get('file_size_note')}")

    print("\nBill 32573 (expedited procedure field):")
    print(f"  review_procedure={p.get_bill(32573, with_files=False).get('review_procedure')}")

    print("\nParliament test complete!")
