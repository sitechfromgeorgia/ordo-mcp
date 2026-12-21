#!/usr/bin/env python3
"""
anticorruption_api.py — Georgian anti-corruption public registers
=================================================================
Zero dependencies (stdlib only). Classes subclass sao_api._StrictBase
(agencies_api._AgencyBase + no retries on definitive HTTP errors). All three
sources are linked from the State Audit Office anti-corruption portal
(https://www.sao.ge/ka/about-us/acportal). Reverse-engineered 2026-11-20.

  Source                                         Class                  Access
  ---------------------------------------------  ---------------------  --------------------------
  Public officials' asset declarations           AssetDeclarationsAPI   declaration.acb.gov.ge —
    (თანამდებობის პირთა ქონებრივი მდგომარეობის           official documented JSON API
    დეკლარაციები)                                                        (/Home/ApiInstruction)
  Political finance monitoring                   PoliticalFinanceAPI    monitoring.sao.ge — Laravel
    (პოლიტიკური ფინანსების მონიტორინგი)                                   DataTables server-side JSON
  Foreign agents registry (FARA)                 FaraAPI                fara-api.sao.ge — anonymous
                                                                         read endpoints (no reCAPTCHA)

Every result carries ``warning`` (personal data of officials, family members,
donors and party staff; reference only; the official record prevails;
namesakes are common — match on more than a name) that the agent must relay.

Asset declarations
------------------
  GET /Api/Declarations?Key=&Firstname=&Lastname=&OrganisationIds=&PositionIds=&YearSelectedValues=
      (repeatable ids/years) → bare JSON array of FULL declarations, no paging.
      An unfiltered (or year-only) query hangs → at least one real filter is required.
  GET /Home/DownloadPdf/{Id}   the filed declaration as PDF (official record; pdf_text reads it)
  Organisation / position / year ids: the <select>s on the 3.7 MB home page (read once, cached).
  robots.txt: ``Crawl-delay: 480``. This wrapper is for on-demand single lookups by a lawyer's
  agent, never crawling: no bulk/iteration helpers, an in-process cache, and
  ``AssetDeclarationsAPI.MIN_INTERVAL`` (default 5 s) between requests — raise it if the
  owner of the site asks for stricter behaviour.
  Public-access caveat (observed 2026-12-21): from some networks/egresses the portal answers
  every path with HTTP 200 + an ~840-byte WAF interstitial ("Access Denied", "Oops! Something
  went wrong… Ref ID: …") instead of the API. This is detected and returned as
  ``error_code: "blocked"`` (not proof of absence; do not retry or try to bypass). Known
  fallbacks: the IDFI yearly XLSX exports of declarations 2017–2024
  (https://idfi.ge/ge/exported-data-of-asset-declarations-of-public-officials), an FOI
  request to the Anti-Corruption Bureau, or the official PDF when reachable. Pacing and the
  robots crawl-delay are unchanged.

Political finance (monitoring.sao.ge)
-------------------------------------
  GET /ka/{donations|advertisement|salaries}?<filters>&draw&start&length&order[0][..]&columns[i][..]
      header ``X-Requested-With: XMLHttpRequest``; the FULL columns[] spec is required (else 500);
      ``recordsTotal`` = count after the custom filters. Filters: p[] party ids, f[] type ids,
      y year (donations only), from/to YYYY-MM-DD (dd/mm/yyyy is silently ignored!),
      af/at amount range, l donor legal form (donations), n name, i id number (LIKE match).
      Party / type option ids are the <select>s of the forms on https://monitoring.sao.ge/ka.

FARA (fara-api.sao.ge)
----------------------
  GET  /api/Fara/GetActiveRegistrants | GetActivePrincipals | GetActiveRegistrationForms
  GET  /api/Fara/SearchFull/{term}
  POST /api/Fara/SearchWithFilter {DocumentType, Status, RegistrationNumber, RegistrantName,
                                   StartDate, EndDate}
  All answer anonymously (the SPA sends no reCAPTCHA token; its reCAPTCHA script is commented
  out) but return no records as of 2026-11-20. GetFaraByID, GeteFilesByRegistrantID and
  GetOrgNameByUserID answer 401 (login) and are NOT wrapped.
"""

import html as _html_lib
import json
import re
import sys
import time
import urllib.parse
from datetime import date
from typing import Iterable, Optional

from agencies_api import AUTHORITY_ADMIN_BODY, _clean
from sao_api import _StrictBase, _quote_url

__all__ = ["AssetDeclarationsAPI", "PoliticalFinanceAPI", "FaraAPI", "WARNING"]

WARNING = {
    "ka": ("ყურადღება: შედეგები შეიცავს თანამდებობის პირების, მათი ოჯახის წევრების, შემომწირველებისა "
           "და პარტიის თანამშრომლების პერსონალურ მონაცემებს. გამოიყენეთ მხოლოდ კანონიერი მიზნით "
           "(„პერსონალურ მონაცემთა დაცვის შესახებ“ კანონი) და არ შეადგინოთ პირის პროფილი. ეს არის "
           "საცნობარო ინფორმაცია: იურიდიული ძალა აქვს ოფიციალურ ჩანაწერს (შევსებული დეკლარაცია / "
           "ოფიციალური რეესტრი). სახელების დამთხვევა ხშირია — პირი დაადგინეთ არა მხოლოდ სახელით."),
    "en": ("WARNING: results contain personal data of public officials, their family members, donors "
           "and party staff. Use them only for a legitimate purpose (Law on Personal Data Protection) "
           "and do not build profiles of people. This is reference information: the official record "
           "(the filed declaration / the official register) prevails; data may be outdated or "
           "self-declared. Namesakes are common — match on more than a name."),
    "agent_instruction": ("Relay this warning; cite the source URL (and the declaration PDF); mention "
                          "only the personal data the user's legal question needs (never family "
                          "members' details, addresses or account data unless the question requires "
                          "them); confirm identity by organisation, position, year or ID number before "
                          "attributing a record to a person; an empty result is not proof that no "
                          "record exists."),
}


def _err(msg: str) -> dict:
    return {"error": msg, "warning": WARNING}


def _ids(values, what: str) -> list:
    if values is None:
        return []
    if isinstance(values, (str, int)):
        values = [values]
    out = []
    for v in values:
        s = str(v).strip()
        if not re.fullmatch(r"\d{1,7}", s):
            raise ValueError(f"{what} must be numeric ids, got {v!r}")
        out.append(s)
    return out


def _iso(d: Optional[str], what: str) -> Optional[str]:
    if not d:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(d)):
        raise ValueError(f"{what} must be YYYY-MM-DD, got {d!r}")
    return str(d)


def _dmy_to_iso(s) -> str:
    m = re.match(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", str(s or ""))
    return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}" if m else (s or "")


def _num(s):
    try:
        return float(str(s).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


_NAME_RE = re.compile(r"[A-Za-zႠ-ჿᲐ-Ჿ][A-Za-zႠ-ჿᲐ-Ჿ\s.'-]{0,59}")

# declaration.acb.gov.ge WAF interstitial served with HTTP 200 instead of JSON
_WAF_MARKERS = re.compile(
    r"Oops!\s*Something\s+went\s+wrong|Ref\s*ID\s*:|Access\s+Denied|<title>\s*Access\s+Denied\s*</title>",
    re.I)
_HTML_PAGE = re.compile(r"<(?:!doctype\s+html|html|head|title|body)\b", re.I)
_WAF_FALLBACK = ("The portal is WAF-blocked from some egress networks: this is not proof that no "
                 "declaration exists; do not retry or try to bypass it. Known fallbacks: the IDFI "
                 "yearly XLSX exports (2017–2024, "
                 "https://idfi.ge/ge/exported-data-of-asset-declarations-of-public-officials), an FOI "
                 "request to the Anti-Corruption Bureau, or the official PDF when reachable.")


def _is_waf_page(raw: str) -> bool:
    """True for the declaration portal's HTTP-200 WAF interstitial (not API JSON)."""
    return bool(_WAF_MARKERS.search(raw or ""))


def _is_html_page(raw: str) -> bool:
    return bool(_HTML_PAGE.search(raw or ""))


def _blocked(url: str, raw: str = "") -> dict:
    if _is_waf_page(raw):
        what = "the portal's WAF blocked this network's request (Access Denied page, not an API reply)"
    else:
        what = "the portal returned an HTML page instead of JSON (WAF/CDN block or maintenance page)"
    return {"error": f"{url}: {what}. {_WAF_FALLBACK}", "error_code": "blocked", "url": url,
            "warning": WARNING}


class _ACBase(_StrictBase):
    KIND = "public_register"

    def _result(self, **kw) -> dict:
        return {"source": self.BODY, "authority_level": AUTHORITY_ADMIN_BODY, "kind": self.KIND,
                "binding": self.BINDING, **kw, "warning": WARNING}

    def _select_options(self, html_fragment: str, name: str) -> list:
        m = re.search(rf'<select[^>]*name="{re.escape(name)}"[^>]*>(.*?)</select>', html_fragment, re.S)
        if not m:
            return []
        return [{"id": v, "name": _clean(t)} for v, t in
                re.findall(r'<option[^>]*value="([^"]*)"[^>]*>(.*?)</option>', m.group(1), re.S)
                if v.strip()]


# ══════════════════════════════════════════════════════════════
#  Asset declarations — declaration.acb.gov.ge
# ══════════════════════════════════════════════════════════════

class AssetDeclarationsAPI(_ACBase):
    """Asset declarations of Georgian public officials (official JSON API).

    search() → summaries (+ full structured declarations with ``full=True``);
    get(id) → structured declaration from this session's search cache, always with
    the official PDF URL; organisations()/positions()/years() → filter ids.
    Robots ``Crawl-delay: 480`` — single on-demand lookups only; MIN_INTERVAL
    seconds (default 5) between requests, results cached in-process.

    Public-access note: the portal may be WAF/geo-blocked (HTTP 200 "Access Denied"
    interstitial instead of JSON). Such a reply is returned as structured
    ``error_code: "blocked"`` — it is not proof of absence; do not retry or bypass it.
    Documented fallbacks: IDFI yearly XLSX exports (2017–2024) or an FOI request to the
    Anti-Corruption Bureau. Pacing (5 s) and the robots crawl-delay are unchanged.
    """

    BASE = "https://declaration.acb.gov.ge"
    BODY = "თანამდებობის პირთა ქონებრივი მდგომარეობის დეკლარაციები (declaration.acb.gov.ge)"
    BINDING = ("self-declared by the official; the filed declaration (PDF) is the official record; "
               "contents are not verified unless the declaration was monitored")
    MIN_INTERVAL = 5.0          # seconds between requests; robots.txt asks Crawl-delay: 480
    TIMEOUT = 120               # broad Key queries return several MB
    MAX_LIMIT = 50

    SECTIONS = {   # API key → returned key
        "FamilyMembers": "family_members", "Properties": "real_estate",
        "MovableProperties": "movable_property", "Securities": "securities",
        "BankAccounts": "bank_accounts", "Cashes": "cash", "Jobs": "paid_work",
        "Contracts": "contracts", "Gifts": "gifts", "InOuts": "income_and_expenses",
        "Enterprice": "enterprises", "LinkedEnterprice": "linked_enterprises",
    }

    def __init__(self, rate_limit: Optional[float] = None):
        super().__init__(self.MIN_INTERVAL if rate_limit is None else max(rate_limit, 1.0))
        self._cache = {}       # url → parsed JSON
        self._by_id = {}       # declaration Id → raw record
        self._lookups = None

    def pdf_url(self, declaration_id) -> str:
        return f"{self.BASE}/Home/DownloadPdf/{int(declaration_id)}"

    @staticmethod
    def _compact(v):
        if isinstance(v, dict):
            return {k: AssetDeclarationsAPI._compact(x) for k, x in v.items()
                    if x not in (None, "", [], {})}
        if isinstance(v, list):
            return [AssetDeclarationsAPI._compact(x) for x in v]
        return v

    def _summary(self, r: dict) -> dict:
        did = r.get("Id")
        return {
            "id": did, "first_name": r.get("FirstName", ""), "last_name": r.get("LastName", ""),
            "organisation": r.get("Organisation", ""), "position": r.get("Position", ""),
            "submitted": _dmy_to_iso(r.get("DeclarationSubmitDate")),
            "edited": _dmy_to_iso(r.get("DateEdited")) if r.get("DateEdited") else "",
            "pdf_url": self.pdf_url(did) if did is not None else None,
            "counts": {out: len(r.get(k) or []) for k, out in self.SECTIONS.items()},
        }

    def _structured(self, r: dict) -> dict:
        d = self._summary(r)
        d.pop("counts")
        d["birth_date"] = r.get("BirthDate", "")
        d["birth_place"] = r.get("BirthPlace", "")
        for k, out in self.SECTIONS.items():
            d[out] = self._compact(r.get(k) or [])
        hist = r.get("DeclarationHistory")
        d["history"] = self._compact(hist) if hist else {}
        d["field_note"] = ("API field names kept as published (incl. its typos 'OwnerLatsName', "
                           "'Enterprice'); amounts are in the stated Currency")
        return d

    def search(self, key: str = "", first_name: str = "", last_name: str = "",
               organisation_ids: Optional[Iterable] = None,
               position_ids: Optional[Iterable] = None,
               years: Optional[Iterable] = None, limit: int = 10, full: bool = False) -> dict:
        """
        Search declarations (newest submission first).

        At least one of key / first_name / last_name / organisation_ids /
        position_ids is required (years alone hang the server).
        key: free text over names AND declared assets (e.g. a village, a car make).
        years: filing years. limit: max declarations returned (≤ 50; ``total`` is
        the full match count). full=True returns the structured declarations.
        """
        try:
            org = _ids(organisation_ids, "organisation_ids")
            pos = _ids(position_ids, "position_ids")
            yrs = _ids(years, "years")
        except ValueError as e:
            return _err(str(e))
        for y in yrs:
            if not 1995 <= int(y) <= date.today().year + 1:
                return _err(f"year out of range: {y}")
        key, first_name, last_name = (key or "").strip(), (first_name or "").strip(), \
            (last_name or "").strip()
        for label, val in (("first_name", first_name), ("last_name", last_name)):
            if val and not _NAME_RE.fullmatch(val):
                return _err(f"{label} must be a name (letters, spaces, hyphens), got {val!r}")
        if key and len(key) < 3:
            return _err("key must be at least 3 characters")
        if len(key) > 100:
            return _err("key is too long")
        if not (key or first_name or last_name or org or pos):
            return _err("at least one filter is required: key, first_name, last_name, "
                        "organisation_ids or position_ids (unfiltered / year-only queries hang "
                        "the server)")
        if first_name and not (last_name or key or org or pos):
            return _err("a first name alone is too broad — add last_name, key or organisation_ids")
        limit = max(1, min(int(limit), self.MAX_LIMIT))
        params = []
        for name, val in (("Key", key), ("Firstname", first_name), ("Lastname", last_name)):
            if val:
                params.append((name, val))
        params += [("OrganisationIds", v) for v in org] + [("PositionIds", v) for v in pos] + \
                  [("YearSelectedValues", v) for v in yrs]
        url = f"{self.BASE}/Api/Declarations?" + urllib.parse.urlencode(params)
        if url not in self._cache:
            raw = self._fetch(url, headers={"Accept": "application/json"}, retries=1)
            if raw.startswith("ERROR"):
                return _err(f"{url}: {raw}")
            try:
                data = json.loads(raw)
            except ValueError:
                if _is_waf_page(raw) or _is_html_page(raw):
                    return _blocked(url, raw)
                return _err(f"{url}: response is not JSON — API changed or blocked "
                            f"(starts {raw[:80]!r})")
            if not isinstance(data, list):
                return _err(f"{url}: expected a JSON array, got {type(data).__name__}")
            self._cache[url] = data
        data = self._cache[url]
        for r in data:
            if isinstance(r, dict) and r.get("Id") is not None:
                self._by_id[r["Id"]] = r
        rows = sorted((r for r in data if isinstance(r, dict)),
                      key=lambda r: _dmy_to_iso(r.get("DeclarationSubmitDate")), reverse=True)
        items = [self._structured(r) if full else self._summary(r) for r in rows[:limit]]
        out = self._result(query={k: v for k, v in params}, total=len(rows), returned=len(items),
                           url=url, items=items)
        if not rows:
            out["note"] = "no declarations match — try another spelling or fewer filters"
        elif len(rows) > limit:
            out["note"] = (f"{len(rows)} declarations match; the newest {limit} are returned — "
                           "narrow with organisation_ids / years rather than paging")
        return out

    def get(self, declaration_id) -> dict:
        """Structured declaration by Id. The API has no by-id query: the record is
        served from this session's search() results; otherwise only the official
        PDF URL is returned (read it with pdf_text)."""
        if not re.fullmatch(r"\d{1,9}", str(declaration_id).strip()):
            return _err(f"declaration id must be numeric, got {declaration_id!r}")
        did = int(declaration_id)
        if did in self._by_id:
            return self._result(**self._structured(self._by_id[did]))
        return self._result(id=did, pdf_url=self.pdf_url(did),
                            note=("structured data is only available for declarations found by "
                                  "search() in this session; the PDF is the official record"))

    def _load_lookups(self) -> Optional[dict]:
        if self._lookups is None:
            url = self.BASE + "/"
            raw = self._fetch(url, retries=1)
            if raw.startswith("ERROR"):
                return _err(f"{url}: {raw}")
            if _is_waf_page(raw):
                return _blocked(url, raw)
            lk = {n: self._select_options(raw, n)
                  for n in ("OrganisationIds", "PositionIds", "YearSelectedValues")}
            if not lk["OrganisationIds"]:
                return _err(f"{url}: organisation <select> not found — site structure changed")
            self._lookups = lk
        return None

    def _lookup(self, name: str, query: str, limit: int) -> dict:
        e = self._load_lookups()
        if e:
            return e
        q = (query or "").strip().lower()
        opts = self._lookups[name]
        hits = [o for o in opts if not q or q in o["name"].lower()]
        return self._result(list=name, query=query, total=len(hits),
                            items=hits[:max(1, min(int(limit), 200))])

    def organisations(self, query: str = "", limit: int = 30) -> dict:
        """Organisation ids for search(organisation_ids=…) — substring match on the name."""
        return self._lookup("OrganisationIds", query, limit)

    def positions(self, query: str = "", limit: int = 30) -> dict:
        """Position ids for search(position_ids=…) — substring match on the name."""
        return self._lookup("PositionIds", query, limit)

    def years(self) -> dict:
        """Filing years offered by the site."""
        return self._lookup("YearSelectedValues", "", 200)


# ══════════════════════════════════════════════════════════════
#  Political finance — monitoring.sao.ge
# ══════════════════════════════════════════════════════════════

class PoliticalFinanceAPI(_ACBase):
    """Political finance monitoring of the State Audit Office (monitoring.sao.ge):
    donations, advertising spend and party salaries as reported by parties.

    donations() / advertisement() / salaries() page with start/length (length ≤ 100);
    filter_options(table) returns the party and type ids; donation_years().
    """

    BASE = "https://monitoring.sao.ge"
    BODY = "სახელმწიფო აუდიტის სამსახური — პოლიტიკური ფინანსების მონიტორინგი"
    BINDING = ("data reported by political parties / candidates and published by the SAO; "
               "reference only — party declarations (PDF) are the official record")
    MAX_LENGTH = 100
    MIN_INTERVAL = 1.0

    # (data, name, searchable)
    COLUMNS = {
        "donations": [("politician.name", "politician.name", True), ("date", "date", True),
                      ("donor.name", "donor.person_name", True),
                      ("donor.number", "donor.person_id", True),
                      ("verified_amount", "verified_amount", True),
                      ("donor.legal_form", "donor.legal_form", False),
                      ("form_id", "form_id", True), ("donor.name", "donor.person_surname", True),
                      ("donor.name", "donor.legal_name", True),
                      ("donor.number", "donor.legal_id", True)],
        "advertisement": [(c, c, True) for c in ("politician.name", "ad_published_at", "ad_type",
                                                 "contractor", "id_number", "duration",
                                                 "total_cost")],
        "salaries": [(c, c, True) for c in ("name", "person_id", "person_name", "person_surname",
                                            "position", "amount")],
    }
    ORDER = {"donations": {"date": 1, "amount": 4, "party": 0},
             "advertisement": {"date": 1, "amount": 6, "party": 0},
             "salaries": {"amount": 5, "party": 0}}

    def __init__(self, rate_limit: Optional[float] = None):
        super().__init__(self.MIN_INTERVAL if rate_limit is None else max(rate_limit, 0.5))
        self._home = None

    def _page_url(self, table: str, filters: list) -> str:
        return f"{self.BASE}/ka/{table}" + ("?" + urllib.parse.urlencode(filters) if filters else "")

    def _query(self, table: str, filters: list, start: int, length: int, order: str,
               direction: str) -> dict:
        if start < 0:
            return _err("start must be >= 0")
        length = max(1, min(int(length), self.MAX_LENGTH))
        col = self.ORDER[table].get(order)
        if col is None:
            return _err(f"order must be one of {list(self.ORDER[table])}")
        if direction not in ("asc", "desc"):
            return _err("direction must be 'asc' or 'desc'")
        params = list(filters) + [("draw", 1), ("start", start), ("length", length),
                                  ("search[value]", ""), ("search[regex]", "false"),
                                  ("order[0][column]", col), ("order[0][dir]", direction)]
        for i, (data, name, searchable) in enumerate(self.COLUMNS[table]):
            params += [(f"columns[{i}][data]", data), (f"columns[{i}][name]", name),
                       (f"columns[{i}][searchable]", "true" if searchable else "false"),
                       (f"columns[{i}][orderable]", "true"),
                       (f"columns[{i}][search][value]", ""),
                       (f"columns[{i}][search][regex]", "false")]
        url = f"{self.BASE}/ka/{table}?" + urllib.parse.urlencode(params)
        raw = self._fetch(url, headers={"X-Requested-With": "XMLHttpRequest",
                                        "Accept": "application/json"}, retries=1)
        if raw.startswith("ERROR"):
            return _err(f"{self._page_url(table, filters)}: {raw}")
        try:
            js = json.loads(raw)
        except ValueError:
            return _err(f"{table}: response is not JSON — the DataTables endpoint changed")
        if "data" not in js or "recordsTotal" not in js:
            return _err(f"{table}: unexpected JSON keys {list(js)[:6]}")
        return {"total": js.get("recordsFiltered", js["recordsTotal"]), "rows": js["data"],
                "start": start, "length": length}

    @staticmethod
    def _filters(party_ids, type_ids, date_from, date_to, amount_from, amount_to, name, id_number,
                 extra=()) -> list:
        f = [("p[]", v) for v in _ids(party_ids, "party_ids")]
        f += [("f[]", v) for v in _ids(type_ids, "type_ids")]
        for k, v in (("from", _iso(date_from, "date_from")), ("to", _iso(date_to, "date_to"))):
            if v:
                f.append((k, v))
        for k, v in (("af", amount_from), ("at", amount_to)):
            if v is not None and v != "":
                if _num(v) is None or _num(v) < 0:
                    raise ValueError(f"amount must be a non-negative number, got {v!r}")
                f.append((k, str(v)))
        if name:
            name = str(name).strip()
            if len(name) < 2 or len(name) > 80:
                raise ValueError("name must be 2–80 characters")
            f.append(("n", name))
        if id_number:
            s = str(id_number).strip()
            if not re.fullmatch(r"\d{9}|\d{11}", s):
                raise ValueError("id_number must be a full 9-digit company code or 11-digit "
                                 "personal number (the site does a substring match on partial ones)")
            f.append(("i", s))
        return f + list(extra)

    def donations(self, donor_name: str = "", donor_id: str = "",
                  party_ids: Optional[Iterable] = None, type_ids: Optional[Iterable] = None,
                  year: Optional[int] = None, date_from: Optional[str] = None,
                  date_to: Optional[str] = None, amount_from=None, amount_to=None,
                  donor_type: str = "all", start: int = 0, length: int = 20,
                  order: str = "date", direction: str = "desc") -> dict:
        """Donations to parties / candidates. donor_type: all | person | legal_entity.
        type_ids (see filter_options('donations')): 10 monetary, 11 in-kind, 14 membership
        fees, 16/17 by legal entities. Dates YYYY-MM-DD; year = calendar year."""
        legal = {"all": "0", "person": "1", "legal_entity": "2"}.get(donor_type)
        if legal is None:
            return _err("donor_type must be all | person | legal_entity")
        extra = [("l", legal)]
        if year is not None:
            if not re.fullmatch(r"\d{4}", str(year)):
                return _err(f"year must be YYYY, got {year!r}")
            extra.append(("y", str(year)))
        try:
            f = self._filters(party_ids, type_ids, date_from, date_to, amount_from, amount_to,
                              donor_name, donor_id, extra)
        except ValueError as e:
            return _err(str(e))
        res = self._query("donations", f, start, length, order, direction)
        if "error" in res:
            return res
        items = []
        for r in res["rows"]:
            d, p = r.get("donor") or {}, r.get("politician") or {}
            items.append({
                "party": (p.get("name") or "").strip(), "date": _dmy_to_iso(r.get("date")),
                "amount": _num(r.get("amount_exportable") or r.get("amount")), "currency": "GEL",
                "donation_type": _clean(r.get("form_id") or ""),
                "donor_name": _clean(d.get("name") or ""),
                "donor_id_number": str(d.get("number") or ""),
                "donor_legal_form": _clean(d.get("legal_form") or ""),
            })
        return self._result(table="donations", url=self._page_url("donations", f),
                            **{k: res[k] for k in ("total", "start", "length")}, items=items,
                            **({"note": "no donations match these filters"} if not items else {}))

    def advertisement(self, contractor_name: str = "", contractor_id: str = "",
                      party_ids: Optional[Iterable] = None, type_ids: Optional[Iterable] = None,
                      date_from: Optional[str] = None, date_to: Optional[str] = None,
                      amount_from=None, amount_to=None, start: int = 0, length: int = 20,
                      order: str = "date", direction: str = "desc") -> dict:
        """Political advertising spend (TV, print, online, billboards…). type_ids: see
        filter_options('advertisement'). Year tabs are ignored by the server — use dates."""
        try:
            f = self._filters(party_ids, type_ids, date_from, date_to, amount_from, amount_to,
                              contractor_name, contractor_id)
        except ValueError as e:
            return _err(str(e))
        res = self._query("advertisement", f, start, length, order, direction)
        if "error" in res:
            return res
        items = [{
            "party": ((r.get("politician") or {}).get("name") or "").strip(),
            "published": _dmy_to_iso(r.get("ad_published_at")) if r.get("ad_published_at") else "",
            "ad_type": _clean(r.get("ad_type") or "").strip("- "), "contractor": _clean(r.get("contractor") or ""),
            "contractor_id": str(r.get("id_number") or ""), "client": _clean(r.get("client") or ""),
            "subject": _clean(r.get("subject") or ""), "duration": r.get("duration") or "",
            "cost": _num(r.get("cost")), "total_cost": _num(_clean(r.get("total_cost") or "")),
            "currency": "GEL",
        } for r in res["rows"]]
        return self._result(table="advertisement", url=self._page_url("advertisement", f),
                            **{k: res[k] for k in ("total", "start", "length")}, items=items,
                            **({"note": "no advertising records match these filters"}
                               if not items else {}))

    def salaries(self, party_ids: Optional[Iterable] = None, amount_from=None, amount_to=None,
                 name: str = "", id_number: str = "", include_personal: bool = False,
                 start: int = 0, length: int = 20, order: str = "amount",
                 direction: str = "desc") -> dict:
        """Salaries paid by parties (party, position, amount). Employees' names and
        personal numbers are returned only with include_personal=True (use only when
        the legal question concerns that person)."""
        try:
            f = self._filters(party_ids, None, None, None, amount_from, amount_to, name, id_number)
        except ValueError as e:
            return _err(str(e))
        res = self._query("salaries", f, start, length, order, direction)
        if "error" in res:
            return res
        items = []
        for r in res["rows"]:
            it = {"party": (r.get("name") or "").strip(), "position": _clean(r.get("position") or ""),
                  "amount": _num(r.get("amount")), "currency": "GEL"}
            if include_personal:
                it.update(first_name=r.get("person_name") or "", last_name=r.get("person_surname") or "",
                          id_number=str(r.get("person_id") or ""))
            items.append(it)
        return self._result(table="salaries", url=self._page_url("salaries", f),
                            **{k: res[k] for k in ("total", "start", "length")}, items=items,
                            personal_fields_included=include_personal,
                            **({"note": "no salary records match these filters"} if not items else {}))

    def _home_html(self):
        if self._home is None:
            raw = self._fetch(self.BASE + "/ka", retries=1)
            if raw.startswith("ERROR"):
                return None, _err(f"{self.BASE}/ka: {raw}")
            self._home = raw
        return self._home, None

    def filter_options(self, table: str = "donations", query: str = "") -> dict:
        """Party (p[]) and type (f[]) option ids of a table's search form; ``query``
        filters party names (e.g. 'ოცნება', 'ნაციონალური')."""
        if table not in self.COLUMNS:
            return _err(f"table must be one of {list(self.COLUMNS)}")
        raw, e = self._home_html()
        if e:
            return e
        fm = re.search(rf'<form[^>]*action="{re.escape(self.BASE)}/ka/{table}"[^>]*>(.*?)</form>',
                       raw, re.S)
        if not fm:
            return _err(f"search form for {table} not found on {self.BASE}/ka — structure changed")
        parties = self._select_options(fm.group(1), "p[]")
        q = (query or "").strip().lower()
        if q:
            parties = [p for p in parties if q in p["name"].lower()]
        return self._result(table=table, query=query, parties=parties,
                            types=self._select_options(fm.group(1), "f[]"),
                            url=f"{self.BASE}/ka")

    def donation_years(self) -> dict:
        """Years offered by the donations page (``year`` filter)."""
        raw = self._fetch(self.BASE + "/ka/donations", retries=1)
        if raw.startswith("ERROR"):
            return _err(f"{self.BASE}/ka/donations: {raw}")
        yrs = sorted({int(y) for y in re.findall(r"[?&;]y=(\d{4})", raw)})
        if not yrs:
            return _err("year tabs not found on the donations page — structure changed")
        return self._result(years=yrs, url=f"{self.BASE}/ka/donations")

    # ── Party financial declarations (static CMS pages with PDFs) ──
    # /ka/declarations/annual and /ka/elections/<type> list sub-pages (paged ?page=N,
    # <li><a href="<section>/<slug>">title</a>); each sub-page has an h1.page-title and
    # PDF links under /files/13/… (one per party), sometimes followed by a note such as
    # a deadline to remedy a defect, or links to further sub-pages (election periods).
    DECLARATION_SECTIONS = {
        "annual": "/ka/declarations/annual",
        "parliamentary": "/ka/elections/parliamentary-elections",
        "local": "/ka/elections/Local-self-government-elections",
        "presidential": "/ka/elections/presidential-elections",
        "midterm": "/ka/elections/midterm-elections",
    }

    @staticmethod
    def _main_column(raw: str):
        """The page's main column (gr-9 …) without the sidebar menu (gr-3@sm), which
        repeats links to every declaration page and must not be read as content."""
        i = raw.find('<div class="gr-9')
        if i < 0:
            return None
        j = raw.find('gr-3@sm', i)
        return raw[i:j if j > 0 else len(raw)]

    def party_declarations(self, section: str = "annual", page: int = 1) -> dict:
        """Index of political-party financial declarations published by the SAO:
        section annual (annual declarations by year and turnover class) or an election
        type (parliamentary, local, presidential, midterm — reporting periods,
        interim declarations). Returns items {title, url}; read one with
        party_declaration_files(url)."""
        path = self.DECLARATION_SECTIONS.get(section)
        if not path:
            return _err(f"section must be one of {list(self.DECLARATION_SECTIONS)}")
        try:
            page = int(page)
        except (TypeError, ValueError):
            return _err("page must be an integer >= 1")
        if page < 1:
            return _err("page must be an integer >= 1")
        base = self.BASE + path
        url = base + (f"?page={page}" if page > 1 else "")
        raw = self._fetch(url, retries=1)
        if raw.startswith("ERROR"):
            return _err(f"{url}: {raw}")
        prefix = urllib.parse.unquote(base) + "/"
        items, seen = [], set()
        main = self._main_column(raw)
        if main is None:
            return _err(f"{url}: main content column not found — layout changed")
        for href, title in re.findall(r'<a\s[^>]*href="([^"]+)"[^>]*>(.*?)</a>', main, re.S):
            h = urllib.parse.unquote(_html_lib.unescape(href))
            if not h.startswith(prefix) or h in seen:
                continue
            seen.add(h)
            items.append({"title": _clean(title), "url": _quote_url(h)})
        pages = [int(p) for p in re.findall(r'[?&]page=(\d+)', raw)]
        last_page = max(pages + [page])
        if not items and page == 1:
            return _err(f"{url}: no declaration pages found — layout changed")
        out = self._result(section=section, page=page, last_page=last_page,
                           has_more=page < last_page, items=items, url=url)
        if not items:
            out["note"] = "page past the end"
        return out

    def party_declaration_files(self, url: str) -> dict:
        """PDF declarations on one sub-page from party_declarations (one PDF per party
        or candidate, with any note the SAO printed next to it, e.g. a deadline to
        remedy a defect) plus links to further sub-pages (election reporting periods)."""
        u = urllib.parse.unquote(str(url or "").strip())
        allowed = [urllib.parse.unquote(self.BASE + p) + "/" for p in self.DECLARATION_SECTIONS.values()]
        if not any(u.startswith(a) for a in allowed):
            return _err("url must be a declaration page under "
                        + ", ".join(self.BASE + p for p in self.DECLARATION_SECTIONS.values())
                        + " (take it from party_declarations)")
        raw = self._fetch(_quote_url(u), retries=1)
        if raw.startswith("ERROR"):
            return _err(f"{u}: {raw}")
        main = self._main_column(raw)
        m = re.search(r'<h1[^>]*>(.*?)</h1>(.*)', main or "", re.S)
        if not m:
            return _err(f"{u}: page title / content block not found — layout changed")
        title, body = _clean(m.group(1)), m.group(2)
        files, pages = [], []
        # one <li> (or <p>) per entry; keep the trailing note text
        for block in re.split(r"</li>|</p>", body):
            for href, label in re.findall(r'<a\s[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S):
                h = urllib.parse.unquote(_html_lib.unescape(href))
                if h.startswith("/"):
                    h = self.BASE + h
                if "/files/" in h and h.lower().endswith((".pdf", ".xlsx", ".xls", ".doc", ".docx")):
                    note = _clean(re.sub(r'<a\s.*?</a>', " ", block, flags=re.S))
                    item = {"party": _clean(label).strip("„“\"' "), "pdf_url": _quote_url(h)}
                    if note.strip(" -–"):
                        item["note"] = note.strip(" -–")
                    files.append(item)
                elif any(h.startswith(a) for a in allowed) and h != u:
                    pages.append({"title": _clean(label), "url": _quote_url(h)})
        if not files and not pages:
            return _err(f"{u}: no files or sub-pages found — layout changed")
        return self._result(title=title, url=_quote_url(u), files=files, subpages=pages,
                            note=("PDFs are the parties' own filings as published by the SAO "
                                  "(the official record); read them with pdf_get_text."))


# ══════════════════════════════════════════════════════════════
#  FARA — foreign agents registry (fara-api.sao.ge)
# ══════════════════════════════════════════════════════════════

class FaraAPI(_ACBase):
    """Registry under the Foreign Agents Registration Act (fara.sao.ge).

    Only anonymous read endpoints are wrapped (no reCAPTCHA token is sent or
    needed). As of 2026-11-20 every one returns no records; results then carry an
    explicit ``note`` — an empty answer is NOT evidence that nobody is registered.
    """

    BASE = "https://fara.sao.ge"
    API = "https://fara-api.sao.ge/api/Fara"
    BODY = "უცხოური აგენტების რეესტრი (FARA) — fara.sao.ge"
    BINDING = "public register entry — the registry record prevails; reference only"
    EXTRA_HEADERS = {"Origin": "https://fara.sao.ge", "Referer": "https://fara.sao.ge/",
                     "Accept": "application/json"}
    STATUS = {1: "published — proceedings ongoing", 2: "published — proceedings ended",
              3: "deregistered", 4: "referred for further action"}
    DOCUMENT_TYPES = [f"დანართი{i}" for i in range(1, 11)]
    EMPTY_NOTE = ("registry currently returns no records for this request (the public FARA "
                  "endpoints answered with an empty list) — this is NOT evidence that no one is "
                  "registered; check https://fara.sao.ge manually")

    def __init__(self, rate_limit: float = 1.0):
        super().__init__(rate_limit)

    def _call(self, path: str, body=None) -> tuple:
        url = f"{self.API}/{path}"
        raw = self._fetch(url, json_body=body, method="POST" if body is not None else "GET",
                          retries=1)
        if raw.startswith("ERROR"):
            if " 401" in raw or " 403" in raw:
                return None, _err(f"{url}: {raw} — this endpoint requires login and is not wrapped")
            return None, _err(f"{url}: {raw}")
        if not raw.strip():
            return [], None
        try:
            return json.loads(raw), None
        except ValueError:
            return None, _err(f"{url}: response is not JSON (starts {raw[:60]!r})")

    def _wrap(self, path: str, page_url: str, records, **kw) -> dict:
        out = self._result(endpoint=f"{self.API}/{path}", url=page_url, total=len(records),
                           items=records, **kw)
        if not records:
            out["note"] = self.EMPTY_NOTE
        return out

    def _list(self, path: str, route: str) -> dict:
        js, e = self._call(path)
        if e:
            return e
        if not isinstance(js, list):
            return _err(f"{path}: expected a JSON array, got {type(js).__name__}")
        return self._wrap(path, f"{self.BASE}/{route}", js)

    def registrants(self) -> dict:
        """Active registrants (organisations registered as agents of a foreign principal)."""
        return self._list("GetActiveRegistrants", "search/active-registrant")

    def principals(self) -> dict:
        """Active foreign principals."""
        return self._list("GetActivePrincipals", "search/by-principal")

    def registration_forms(self) -> dict:
        """Published registration forms."""
        return self._list("GetActiveRegistrationForms", "browse-filing")

    def search(self, term: str) -> dict:
        """Full-text search over the registry (name, registration number…)."""
        t = (term or "").strip()
        if len(t) < 2 or len(t) > 100 or "/" in t:
            return _err("term must be 2–100 characters and contain no '/'")
        path = "SearchFull/" + urllib.parse.quote(t, safe="")
        js, e = self._call(path)
        if e:
            return e
        if not isinstance(js, dict) or "results" not in js:
            return _err(f"SearchFull: unexpected response shape {str(js)[:80]}")
        return self._wrap(path, f"{self.BASE}/filing-search", js.get("results") or [],
                          query=t, reported_total=js.get("totalResults"))

    def filter_search(self, registrant_name: str = "", registration_number: str = "",
                      document_type: str = "", status: Optional[int] = None,
                      start_date: Optional[str] = None, end_date: Optional[str] = None) -> dict:
        """Filtered search of filings. document_type: დანართი1 … დანართი10 (form annexes);
        status: 1 published/ongoing, 2 published/ended, 3 deregistered, 4 referred."""
        if document_type and document_type not in self.DOCUMENT_TYPES:
            return _err(f"document_type must be one of {self.DOCUMENT_TYPES}")
        if status is not None and int(status) not in self.STATUS:
            return _err(f"status must be one of {self.STATUS}")
        try:
            sd, ed = _iso(start_date, "start_date"), _iso(end_date, "end_date")
        except ValueError as e:
            return _err(str(e))
        body = {"DocumentType": document_type or None,
                "Status": int(status) if status is not None else None,
                "RegistrationNumber": (registration_number or "").strip() or None,
                "RegistrantName": (registrant_name or "").strip() or None,
                "StartDate": sd, "EndDate": ed}
        js, e = self._call("SearchWithFilter", body)
        if e:
            return e
        if not isinstance(js, dict) or "results" not in js:
            return _err(f"SearchWithFilter: unexpected response shape {str(js)[:80]}")
        return self._wrap("SearchWithFilter", f"{self.BASE}/filing-search",
                          js.get("results") or [], filters={k: v for k, v in body.items() if v},
                          reported_total=js.get("count"))


# ══════════════════════════════════════════════════════════════
#  Live test (one or two queries on top-level officials / parties only)
# ══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ok = True

    def check(label, res, show=None):
        global ok
        if "error" in res:
            print(f"  ✗ {label}: {res['error']}")
            ok = False
            return False
        if "warning" not in res:
            print(f"  ✗ {label}: no warning attached")
            ok = False
        print(f"  ✓ {label}: " + (show(res) if show else f"total={res.get('total')}"))
        return True

    print("=== AssetDeclarationsAPI (declaration.acb.gov.ge) ===")
    decl = AssetDeclarationsAPI()
    print(f"  (MIN_INTERVAL = {decl.MIN_INTERVAL}s between requests)")
    for bad in ({}, {"years": [2024]}, {"first_name": "ილია"}, {"key": "ab"},
                {"organisation_ids": ["x"]}):
        r = decl.search(**bad)
        print(f"  {'✓' if 'error' in r else '✗'} rejects {bad}: {r.get('error', '')[:70]}")
        ok &= "error" in r
    r = decl.search(first_name="ირაკლი", last_name="კობახიძე", limit=3)
    check("search official by full name", r,
          lambda x: f"total={x['total']} returned={x['returned']} "
                    + "; ".join(f"[{i['submitted']}] {i['position'][:40]} pdf={i['pdf_url']}"
                                for i in x["items"][:2]))
    if r.get("items"):
        g = decl.get(r["items"][0]["id"])
        check("get (structured from cache)", g,
              lambda x: "sections=" + ", ".join(f"{k}:{len(x[k])}" for k in decl.SECTIONS.values())
                        + " | history keys=" + str(len(x["history"])))
    check("get (not cached → pdf only)", decl.get(1), lambda x: f"pdf={x['pdf_url']} note=yes")
    check("organisations('პარლამენტი')", decl.organisations("პარლამენტი", limit=3),
          lambda x: f"total={x['total']} e.g. {[i['name'][:40] for i in x['items'][:2]]}")
    check("positions('მინისტრი')", decl.positions("მინისტრი", limit=3),
          lambda x: f"total={x['total']}")
    check("years", decl.years(), lambda x: f"{x['items'][0]['id']}…{x['items'][-1]['id']}")

    print("\n=== PoliticalFinanceAPI (monitoring.sao.ge) ===")
    pf = PoliticalFinanceAPI()
    fo = pf.filter_options("donations", "ოცნება")
    check("filter_options donations ('ოცნება')", fo,
          lambda x: f"parties={[(p['id'], p['name'][:35]) for p in x['parties'][:2]]} "
                    f"types={[t['id'] for t in x['types']]}")
    pid = fo["parties"][0]["id"] if fo.get("parties") else "674"
    check("donations party, 2024, ≥1000 GEL", pf.donations(party_ids=[pid], year=2024,
                                                        amount_from=1000, length=3),
          lambda x: f"total={x['total']} amounts={[i['amount'] for i in x['items']]} "
                    f"types={[i['donation_type'][:20] for i in x['items']]} (donor fields redacted)")
    check("donations date range Q1 2024", pf.donations(date_from="2024-01-01",
                                                       date_to="2024-03-31", length=2),
          lambda x: f"total={x['total']}")
    print(f"  {'✓' if 'error' in pf.donations(date_from='01/01/2024') else '✗'} rejects dd/mm/yyyy date")
    check("advertisement party since 2024", pf.advertisement(party_ids=[pid],
                                                         date_from="2024-01-01", length=2),
          lambda x: f"total={x['total']} e.g. {[(i['published'], i['ad_type'][:25], i['total_cost']) for i in x['items']]}")
    s = pf.salaries(party_ids=[pid], length=3)
    check("salaries party (no personal fields)", s,
          lambda x: f"total={x['total']} {[(i['position'][:25] if i['position'] else '', i['amount']) for i in x['items']]} "
                    f"personal={x['personal_fields_included']} keys={sorted(x['items'][0]) if x['items'] else []}")
    check("donation_years", pf.donation_years(), lambda x: f"{x['years'][0]}…{x['years'][-1]}")

    print("\n=== FaraAPI (fara-api.sao.ge) ===")
    fa = FaraAPI()
    for label, res in (("registrants", fa.registrants()), ("principals", fa.principals()),
                       ("registration_forms", fa.registration_forms()),
                       ("search 'ფონდი'", fa.search("ფონდი")),
                       ("filter_search status=1", fa.filter_search(status=1))):
        check(label, res, lambda x: f"total={x['total']} note={'yes' if x.get('note') else 'no'}")
    r = fa.filter_search(status=9)
    print(f"  {'✓' if 'error' in r else '✗'} rejects bad status")
    print("\nALL OK" if ok else "\nSOME CHECKS FAILED")
