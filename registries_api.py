#!/usr/bin/env python3
"""
registries_api.py — Georgian public registries (anonymous endpoints only)
==========================================================================
Read-only wrappers for the public registries a lawyer or a due-diligence researcher checks:

  * CompanyRegistryAPI   — enreg.reestri.gov.ge (NAPR entrepreneurs & non-commercial legal
                           entities): company search (name / code / legal form / e-mail),
                           entity detail card (subject fields, application history, scanned-
                           document links), partner/founder search (organisation, ID code or a
                           person's first + last name), registry applications by period/type,
                           applications by applicant (ID code or first + last name)
  * PropertyRegistryAPI  — maps.gov.ge parcel card + naprweb.reestri.gov.ge real-estate
                           application book (cadastral code, application number, applicant ID
                           code or name, address)
  * LienRegistryAPI      — naprlmr.reestri.gov.ge: seizures, prohibitions, tax liens (by ID
                           code, name, cadastral code) and the lien-registry application book
  * MovablePledgeAPI     — mmr.reestri.gov.ge: pledges / leasing of movables (owner/debtor ID
                           code, item serial number) and the feed of new registrations
  * LawyerRegistryAPI    — gba.ge unified list of Bar members
  * LawBureauRegistryAPI — gba.ge register of law bureaus
  * NotaryAPI            — notary bureaus directory (api.my.gov.ge)
  * ProcurementListsAPI  — procurement.gov.ge black / white / warned supplier lists
  * CompanyInfoAPI       — companyinfo.ge (Transparency International Georgia): company and
                           people graph — directors/partners history, sanctions, blacklists,
                           asset declarations, financial reports; person search by name
  * GeostatRegisterAPI   — br.geostat.ge statistical business register: NACE activity, size,
                           addresses, director, name/address history, filtered lists
  * MediatorRegistryAPI, InsolvencyPractitionerAPI (+ private enforcers), AuditorRegistryAPI,
    ArbitratorRosterAPI, RevenueServiceListsAPI — professional / status registers

Only endpoints that answer anonymously, without login or CAPTCHA, are used. The enreg entity
detail card (show_legal_person) answers anonymously (2026-12: the old CAPTCHA flow is inactive;
if the gate returns, the wrapper reports captcha_required and never works around it) and is
wrapped as CompanyRegistryAPI.company_detail. The enreg application detail page (show_app)
exposes an individual applicant's name and 11-digit personal number and is deliberately NOT
wrapped; 11-digit personal numbers are scrubbed from detail output. The enreg card publishes
no director/partner table (use companyinfo role history or an official extract), and its
scanned GetBlob document links are listed without any bulk-download helper. The debtors
registry, the rs.ge taxpayer / VAT-payer check and real-estate / lien application details are
CAPTCHA-protected and deliberately NOT wrapped.

Person search: every registry that accepts a person's name is wrapped for it. A name match is
NOT an identity match — each hit of a person-capable search carries
`match: "id_confirmed"` (found by / showing the same ID code or personal number) or
`match: "name_only"` (namesake risk). Personal numbers are returned in full where the source
publishes them, so the agent can confirm identity and cross-check the other registries.
Every result carries `warning` that the agent must relay.

Zero dependencies (stdlib only) — reuses _AgencyBase from agencies_api.py.

Usage:
    from registries_api import CompanyRegistryAPI, PropertyRegistryAPI, LienRegistryAPI
    CompanyRegistryAPI().search_companies(id_code="204378869")
    CompanyRegistryAPI().company_detail_by_id_code("204378869")
    PropertyRegistryAPI().parcel("01.18.04.009.016")
    LienRegistryAPI().search(id_code="204378869")
"""

import html as _html
import json
import math
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from typing import Optional

from agencies_api import _AgencyBase
from court_api import _html_to_text

# ── Warning carried by every result ─────────────────────────────

WARNING = {
    "ka": ("ყურადღება: მონაცემები აღებულია საჯარო რეესტრებიდან და შეიცავს პერსონალურ მონაცემებს. "
           "გამოიყენეთ მხოლოდ კანონიერი მიზნით („პერსონალურ მონაცემთა დაცვის შესახებ“ კანონი) — "
           "არ შეადგინოთ პირის პროფილი და არ გაავრცელოთ ზედმეტი ინფორმაცია. სახელით და გვარით "
           "დამთხვევა არ ნიშნავს, რომ ეს იგივე პირია — სეხნიები ხშირია: არაფერი მიაწეროთ პირს, "
           "სანამ პირადი ნომრით ან ოფიციალური ამონაწერით არ დაადასტურებთ. ეს არის საცნობარო "
           "ინფორმაცია: იურიდიული ძალა აქვს მხოლოდ ოფიციალურ ამონაწერს (napr.gov.ge / my.gov.ge); "
           "მონაცემი შეიძლება მოძველებული ან არასრული იყოს — ჩანაწერის არარსებობა არ ამტკიცებს, "
           "რომ უფლება/ვალდებულება არ არსებობს."),
    "en": ("WARNING: data come from public registries and include personal data. Use them only for "
           "a legitimate purpose (Law on Personal Data Protection) — do not build profiles of people "
           "or spread more than needed. A NAME MATCH IS NOT AN IDENTITY MATCH: namesakes are common, "
           "so do not attribute any company, lien, pledge, property or fact to a person until it is "
           "confirmed by personal number / ID code or an official extract. This is reference "
           "information: only an official registry extract (napr.gov.ge / my.gov.ge) has legal "
           "force; data may be outdated or incomplete — an empty result is not proof that no "
           "right, lien or pledge exists."),
    "agent_instruction": ("Relay this warning; cite the source URL; mention only the personal data the "
                          "user's legal question needs. For every hit say whether it is "
                          "match='id_confirmed' or match='name_only'; never merge name_only hits into "
                          "one person, never present a name_only hit as the person the user asked "
                          "about, and stay within the user's legal question — do not assemble a "
                          "general profile of a private individual. Use the full personal number / "
                          "ID code from one source to cross-check the same person or company in the "
                          "other registries."),
}

NAME_MATCH_WARNING = ("These hits were found by NAME. People with the same name are common and this "
                      "source matches names only — a hit is a candidate, not the person. Confirm "
                      "identity by personal number / ID code or an official extract before "
                      "attributing anything to anyone.")


def _ident(code) -> tuple[str, str]:
    """Normalize an identification code → (digits, kind) or ("", error message)."""
    digits = re.sub(r"\D", "", str(code or ""))
    if len(digits) == 9:
        return digits, "legal_entity"
    if len(digits) == 11:
        return digits, "personal_number"
    return "", f"identification code must be 9 digits (legal entity) or 11 (personal number), got '{code}'"


def _cadastral(code) -> str:
    """'01.18.04.009.016' (dots/spaces tolerated) or '' if it does not look like one."""
    code = re.sub(r"\s", "", str(code or ""))
    return code if re.fullmatch(r"\d{2}(\.\d{2,3}){2,}(\.\d{1,3}[ა-ჰ]?)*", code) else ""


def _parse_date(value) -> Optional[date]:
    if not value:
        return None
    if isinstance(value, date):
        return value
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(str(value).strip(), fmt).date()
        except ValueError:
            continue
    return None


def _dates(date_from, date_to) -> tuple[Optional[date], Optional[date], str]:
    """Strictly parse an inclusive [date_from, date_to] pair → (from, to, error)."""
    d_from, d_to = _parse_date(date_from), _parse_date(date_to)
    for raw, parsed, label in ((date_from, d_from, "date_from"), (date_to, d_to, "date_to")):
        if raw and not parsed:
            return None, None, (f"{label} must be a date as YYYY-MM-DD, DD.MM.YYYY or DD/MM/YYYY, "
                                f"got {raw!r}")
    if d_from and d_to and d_from > d_to:
        return None, None, f"date_from {d_from} is after date_to {d_to}"
    return d_from, d_to, ""


def _check_page(page) -> Optional[str]:
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        return f"page must be an integer >= 1, got {page!r}"
    return None


def _check_limit(limit, hi: int = 500) -> Optional[str]:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= hi:
        return f"limit must be an integer between 1 and {hi}, got {limit!r}"
    return None


def _unix(ts) -> str:
    try:
        return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OSError):
        return ""


def _text(fragment: str) -> str:
    """HTML fragment → one line of text."""
    return re.sub(r"\s+", " ", " ".join(_html_to_text(fragment or "").split("\n"))).strip()


def _cells(row_html: str) -> list[str]:
    """<td> texts of one table row (tags stripped, whitespace collapsed)."""
    return [_text(cell) for cell in re.findall(r"<td[^>]*>(.*?)</td>", row_html, re.S)]


def _rows(html: str) -> list[str]:
    body = html.split("<tbody>", 1)[-1].split("</tbody>", 1)[0]
    return re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S)


def _total(html: str) -> Optional[int]:
    m = re.search(r"სულ(?:&nbsp;|\s)*(?:<strong>|\|)?\s*(\d+)", html)
    return int(m.group(1)) if m else None


def _fold(text: str) -> str:
    """Lower-case + strip diacritics and quotes for tolerant name matching."""
    text = str(text or "").replace("ı", "i").replace("İ", "I")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    return re.sub(r"[\"'„“”«»‘’`.,()]", " ", text)


def _name_hit(text: str, query: str) -> bool:
    """True when every word of `query` occurs (as a substring) in `text`, in any order."""
    t = _fold(text)
    return all(w in t for w in _fold(query).split())


def _word_hit(text: str, query: str) -> bool:
    """True when every word of `query` starts a word of `text` (any order) — stricter than substring."""
    words = _fold(text).split()
    return all(any(w.startswith(q) for w in words) for q in _fold(query).split())


def _app_rows(html: str) -> list[dict]:
    """Application rows of the enreg / mmr application search (show_app rows)."""
    items = []
    for row in _rows(html):
        if "show_app(" not in row:
            continue
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        if len(cells) < 4:
            continue
        head = [l.strip() for l in _html_to_text(cells[1]).split("\n") if l.strip()]
        svc = [l.strip() for l in _html_to_text(re.sub(r"<div.*?</div>", "", cells[2], flags=re.S)).split("\n")
               if l.strip()]
        lis = re.findall(r"<li[^>]*>(.*?)</li>", cells[3], re.S)
        people = [_text(li) for li in lis] if lis else [l.strip() for l in _html_to_text(cells[3]).split("\n")
                                                         if l.strip()]
        app_id = re.search(r"show_app\((\d+)\)", row)
        created = re.match(r"\d+\s*-\s*(.+)", head[2]) if len(head) > 2 else None
        items.append({"reg_number": head[0] if head else "",
                      "registered": head[1] if len(head) > 1 else "",
                      "created": created.group(1).strip() if created else "",
                      "app_id": int(app_id.group(1)) if app_id else None,
                      "service": svc[0] if svc else "", "status": svc[1] if len(svc) > 1 else "",
                      "parties": people})
    return items


# 11-digit Georgian personal numbers (spaced/dashed forms included) are scrubbed from detail output.
_PN11_RE = re.compile(r"(?<!\w)[0-9](?:[\s\-]?[0-9]){10}(?!\w)")
_PN_REDACTED = "[redacted]"
_CAPTCHA_MARKERS = ("captcha", "recaptcha", "g-recaptcha", "enteredcaptcha", "სურათზე მოცემული",
                    "საკონტროლო კოდი")


def _scrub_personal_numbers(obj):
    """Recursively replace 11-digit personal numbers (with optional spaces/dashes) in strings."""
    if isinstance(obj, str):
        return _PN11_RE.sub(_PN_REDACTED, obj)
    if isinstance(obj, list):
        return [_scrub_personal_numbers(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _scrub_personal_numbers(v) for k, v in obj.items()}
    return obj


def _registry_id(value) -> tuple[Optional[int], str]:
    """Validate the internal enreg registry_id (positive integer from search_companies)."""
    if isinstance(value, bool) or value is None:
        return None, (f"registry_id must be the positive integer id from search_companies "
                      f"(e.g. 244586), got {value!r}")
    s = str(value).strip()
    if not re.fullmatch(r"[0-9]+", s) or int(s) <= 0:
        return None, (f"registry_id must be the positive integer id from search_companies "
                      f"(e.g. 244586), got {value!r}")
    return int(s), ""


def _captcha_page(html: str) -> bool:
    """True when a page looks like the anti-bot/CAPTCHA gate (checked only without a subject table)."""
    low = (html or "").lower()
    return any(marker in low for marker in _CAPTCHA_MARKERS)


class _RegistryBase(_AgencyBase):
    KIND = "public_registry"
    BODY = ""

    def _post_json(self, url: str, payload: dict, headers: Optional[dict] = None,
                   timeout: int = 60) -> dict:
        self._wait_rate_limit()
        hdrs = {"User-Agent": self.UA, "Content-Type": "application/json; charset=utf-8",
                "Accept": "application/json", "Accept-Language": "ka,en;q=0.9", **(headers or {})}
        req = urllib.request.Request(url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                     headers=hdrs, method="POST")
        for attempt in range(2):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return json.loads(resp.read().decode("utf-8", "replace"))
            except json.JSONDecodeError:
                return {"error": "Invalid JSON from registry"}
            except urllib.error.HTTPError as e:
                try:
                    detail = e.read().decode("utf-8", "replace")[:300].strip()
                except Exception:  # noqa: BLE001
                    detail = ""
                if attempt == 0 and e.code >= 500 and e.code != 504:
                    time.sleep(1)
                    continue
                return {"error": f"HTTP {e.code}: {e.reason}" + (f" — {detail}" if detail and
                                                                  not detail.startswith("<") else ""),
                        "http_status": e.code}
            except Exception as e:  # noqa: BLE001 — mirror _BaseAPI behaviour
                if attempt == 0:
                    time.sleep(1)
                    continue
                return {"error": f"{type(e).__name__}: {e}"}

    def _result(self, name_search: bool = False, **kw) -> dict:
        out = {"registry": self.BODY, **kw}
        if name_search:
            out["identity_warning"] = NAME_MATCH_WARNING
        out["warning"] = WARNING
        return out

    @staticmethod
    def _err(msg: str) -> dict:
        return {"error": msg, "warning": WARNING}


class _CachedRegistry(_RegistryBase):
    """_RegistryBase + a per-instance cache (6 h) for whole small registers (1 s request spacing)."""

    TTL = 6 * 3600

    def __init__(self, rate_limit: float = 1.0):
        super().__init__(rate_limit)
        self._cache = {}

    def _cached(self, key, loader):
        """loader() → (data, error). Only successful loads are cached."""
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < self.TTL:
            return hit[1], None
        data, err = loader()
        if err is None:
            self._cache[key] = (time.time(), data)
        return data, err


# ══════════════════════════════════════════════════════════════
#  Entrepreneurs & non-commercial legal entities (enreg)
# ══════════════════════════════════════════════════════════════

class CompanyRegistryAPI(_RegistryBase):
    """NAPR registry of entrepreneurs and non-commercial legal entities (search + entity detail)."""

    BASE = "https://enreg.reestri.gov.ge/_dea/main.php"
    BODY = "მეწარმეთა და არასამეწარმეო იურიდიულ პირთა რეესტრი (NAPR)"
    SOURCE = "https://enreg.reestri.gov.ge/_dea/main.php?m=new_index"
    PAGE_SIZE = 15
    # find_legal_persons / find_participations2 serve only the first 14 pages of a large result:
    # any page >= 15 silently wraps back to page 1 on the site.
    MAX_PAGES = 14

    # s_app_tr_type option values of the live search form (2026-11). Keys are stable API names.
    APP_TYPES = {
        "new_registration": 1, "change_of_data": 2, "reorganization": 3, "deregistration": 6,
        "state_forced_deregistration": 66, "technical_correction": 7, "extract": 8,
        "liquidation_start": 9, "information": 10, "redomiciliation": 11,
        "identification_details_change": 12, "defect_wrongly_registered": 13,
        "insolvency_start": 16, "insolvency_end": 17,
        "reorganization_start": 18, "reorganization_end": 19, "liquidation_end": 20,
        "document_copies": 21, "forced_liquidation_start": 22, "public_info_classification": 23,
        "registration_decision_annulled": 24,
        "share_pledge": 25, "share_pledge_change": 26, "share_pledge_end": 27,
        "contact_address_registration": 28, "special_plaintiff_status": 32,
        "special_plaintiff_status_end": 33, "dissolution": 40, "dissolution_reversed": 41,
        "redomiciliation_start": 42, "redomiciliation_from_georgia": 43,
        "redomiciliation_to_georgia": 44, "defect_established": 46, "email_phone_registration": 47,
        "conformity_with_new_law": 48, "e_address_activation": 49,
    }
    APP_TYPE_LABELS = {
        1: "ახალი სუბიექტის რეგისტრაცია", 2: "სუბიექტის რეგისტრირებულ მონაცემებში ცვლილების რეგისტრაცია",
        3: "სუბიექტის რეორგანიზაცია", 6: "რეგისტრაციის გაუქმება",
        66: "რეგისტრაციის გაუქმება მეწარმეთა შესახებ კანონის 254-ე მუხლის 1(8) პუნქტის მიხედვით",
        9: "ლიკვიდაციის პროცესის დაწყების რეგისტრაცია", 16: "გადახდისუუნარობის საქმის წარმოების დაწყება",
        17: "გადახდისუუნარობის წარმოების შეწყვეტა", 20: "ლიკვიდაციის პროცესის შეწყვეტის რეგისტრაცია",
        22: "იძულებითი ლიკვიდაციის პროცესის დაწყების რეგისტრაცია", 25: "წილზე გირავნობის უფლების რეგისტრაცია",
        27: "წილზე გირავნობის უფლების შეწყვეტის რეგისტრაცია", 40: "საზოგადოების დაშლის რეგისტრაცია",
        41: "დაშლილი საზოგადოების არსებობის გაგრძელება",
        48: "ცვლილების რეგისტრაცია (ახალ კანონთან შესაბამისობაში მოყვანა)",
    }
    # Types of the old Law on Entrepreneurs: no filing of these exists after 2021-12-31
    # (verified 2026-11 over 2022-01-01..2026-11-21: 0 each).
    LEGACY_TYPES = {9, 18, 19, 20, 22}
    LEGAL_FORMS = {
        "individual_entrepreneur": 1, "general_partnership": 2, "cooperative": 3, "llc": 4, "jsc": 5,
        "limited_partnership": 6, "non_commercial": 7, "public_law_entity": 10,
        "foreign_company_branch": 26, "foreign_non_commercial_branch": 27, "free_industrial_zone_branch": 31,
    }
    # Labels of the show_legal_person subject card → stable API field names.
    INFO_LABELS = {
        "საიდენტიფიკაციო კოდი": "id_code",
        "პირადი ნომერი": "personal_number",
        "სახელმწიფო რეგისტრაციის ნომერი": "registration_number",
        "დასახელება": "name",
        "სამართლებრივი ფორმა": "legal_form",
        "რეგისტრაციის თარიღი": "registration_date",
        "სტატუსი": "status",
        "ინფორმაცია ერთი პირის საწარმოს შესახებ": "single_person_enterprise_info",
        "სარეგისტრაციო მონაცემების კანონთან შესაბამისობაში მოყვანის ვალდებულება": "law_compliance",
        "კონსოლიდირებული სადამფუძნებლო შეთანხმება / წესდება": "charter",
    }

    def __init__(self, rate_limit: float = 0.3):
        super().__init__(rate_limit)
        self._session = False

    def _ensure_session(self) -> str:
        """GET the start page once to obtain the MMR_PUBLIC cookie session; "" on success."""
        if self._session:
            return ""
        home = self._fetch(self.SOURCE)
        if home.startswith("ERROR"):
            return f"ERROR: enreg session bootstrap (new_index) failed — {home}"
        self._session = True
        return ""

    def _search(self, method: str, form: dict, page: int) -> tuple[str, str]:
        """POST the filter (→ page 1), then re-POST p=N. Returns (page html, page-1 html)."""
        err = self._ensure_session()
        if err:
            return err, err
        first = self._fetch(self.BASE, {"c": "search", "m": method, **form})
        if first.startswith("ERROR") or page <= 1:
            return first, first
        return self._fetch(self.BASE, {"c": "search", "m": method, "p": page}), first

    def _paged(self, html: str, first: str, page: int, total: int, key, rows: list,
               wraps: bool) -> Optional[str]:
        """Error message if `page` is past the end or the site wrapped back to page 1."""
        last = max(1, math.ceil(total / self.PAGE_SIZE))
        if page > last:
            return f"page {page} is beyond the last page ({last}) for {total} results"
        if wraps and page > 1:
            first_keys = [key(r) for r in _rows(first)]
            if first_keys and [key(r) for r in rows] == first_keys:
                return (f"the site serves only the first {self.MAX_PAGES} pages ({self.MAX_PAGES * self.PAGE_SIZE} "
                        f"rows) of a result and wrapped page {page} back to page 1 — narrow the search "
                        f"(full name, legal_form, id_code)")
        return None

    def search_companies(self, id_code: str = "", name: str = "", page: int = 1,
                         legal_form: str = "", email: str = "") -> dict:
        """
        Find legal entities / individual entrepreneurs by identification code, name (substring,
        at least 4 characters — the site ignores shorter names), legal form (key of LEGAL_FORMS
        or its numeric id) and/or registered e-mail (must contain "@"). Filters are ANDed.

        Returns {"total", "page", "last_page", "items": [{id_code, personal_number, name,
                 legal_form, status, registry_id, exact_name}], "source_url", "warning"}.
        Results are not ranked — exact-name matches are moved to the top of the page; search by
        id_code to get one entity, then pass the item's registry_id to company_detail() for the
        subject card (applications, scanned-document links); the card has no director/partner table.
        """
        bad = _check_page(page)
        if bad:
            return self._err(bad)
        code = ""
        if id_code:
            code, kind = _ident(id_code)
            if not code:
                return self._err(kind)
        nm = " ".join((name or "").split())
        if nm and len(nm) < 4:
            return self._err("name must be at least 4 characters (the site silently ignores shorter names "
                             "and returns the whole register)")
        form_id = 0
        if legal_form:
            lf = str(legal_form).strip()
            form_id = self.LEGAL_FORMS.get(lf) or (int(lf) if lf.isdigit() and int(lf) in
                                                  self.LEGAL_FORMS.values() else 0)
            if not form_id:
                return self._err(f"unknown legal_form '{legal_form}'; use one of {self.LEGAL_FORMS}")
        mail = (email or "").strip()
        if mail and "@" not in mail:
            return self._err("email must contain '@' (the site ignores other values)")
        if not (code or nm or mail or form_id):
            return self._err("give id_code, name, legal_form or email")
        html, first = self._search("find_legal_persons", {
            "s_legal_person_idnumber": code, "s_legal_person_name": nm,
            "s_legal_person_form": str(form_id), "s_legal_person_email": mail}, page)
        if html.startswith("ERROR"):
            return self._err(html)
        rows = [r for r in _rows(html) if "show_legal_person(" in r]
        total = _total(html)
        if total is None:
            if "show_legal_person(" in html or "ჩანაწერები არ მოიძებნა" not in html:
                return self._err("enreg result page not recognised (no total) — the site may have changed")
            total = 0
        rid = lambda r: (re.search(r"show_legal_person\((\d+)\)", r) or [None, None])[1]  # noqa: E731
        if total:
            msg = self._paged(html, first, page, total, rid, rows, wraps=True)
            if msg:
                return self._err(msg)
        items = []
        target = _fold(nm)
        for row in rows:
            c = _cells(row)
            r_id = rid(row)
            if len(c) >= 6:
                items.append({"id_code": c[1], "personal_number": c[2], "name": c[3],
                              "legal_form": c[4], "status": c[5],
                              "registry_id": int(r_id) if r_id else None,
                              "exact_name": bool(target) and _fold(c[3]).split()[-len(target.split()):]
                              == target.split()})
        if total and not items:
            return self._err("enreg reported results but no row parsed — the page layout may have changed")
        items.sort(key=lambda i: not i["exact_name"])
        return self._result(total=total, page=page, last_page=max(1, math.ceil(total / self.PAGE_SIZE)),
                            items=items, source_url=self.SOURCE,
                            note="results are not ranked by the site (exact-name matches are moved to the top "
                                 "of each page); the subject card (applications, scanned-document links) is "
                                 "available anonymously via company_detail(registry_id) — it has no "
                                 "director/partner table, so use companyinfo or an official extract "
                                 "(my.gov.ge / napr.gov.ge) for officers/owners")

    def find_participations(self, org_name: str = "", id_code: str = "", page: int = 1,
                            first_name: str = "", last_name: str = "", citizenship: str = "") -> dict:
        """
        Entities in which a participant is registered as founder / partner, searched by
        - id_code: the participant's 9-digit ID code or 11-digit personal number (match id_confirmed),
        - org_name: an organisation participant's name (substring; match name_only),
        - first_name + last_name: a person participant (both required, each matched as an exact
          whole name; match name_only — namesakes!). citizenship: Georgian country name
          (e.g. "საქართველო") narrows a name or org search; unrecognised values are ignored by
          the site.

        Returns {"total", "items": [{entity_id_code, entity_personal_number, entity_name,
                 entity_kind, participant, role, registry_id, match}], "duplicates_removed", ...}
        The public list shows founders/partners as registered; it is not a full ownership
        history and an empty result is not proof of no participation.
        """
        bad = _check_page(page)
        if bad:
            return self._err(bad)
        code = ""
        if id_code:
            code, kind = _ident(id_code)
            if not code:
                return self._err(kind)
        fn, ln = " ".join((first_name or "").split()), " ".join((last_name or "").split())
        if bool(fn) != bool(ln):
            return self._err("give BOTH first_name and last_name (the site returns nothing for one of them alone)")
        org = " ".join((org_name or "").split())
        if not (code or org or fn):
            return self._err("give id_code, org_name, or first_name + last_name")
        cit = " ".join((citizenship or "").split())
        html, first = self._search("find_participations2", {
            "s_participants_orgname": org, "s_participants_idnumber": code,
            "s_participants_firstname": fn, "s_participants_lastname": ln,
            "s_participants_citizenship": cit}, page)
        if html.startswith("ERROR"):
            return self._err(html)
        rows = [r for r in _rows(html) if "show_legal_person(" in r]
        total = _total(html)
        if total is None:
            if rows or "ჩანაწერები არ მოიძებნა" not in html:
                return self._err("enreg result page not recognised (no total) — the site may have changed")
            total = 0
        key = lambda r: tuple(_cells(r))  # noqa: E731
        if total:
            msg = self._paged(html, first, page, total, key, rows, wraps=True)
            if msg:
                return self._err(msg)
        items, seen, dups = [], set(), 0
        for row in rows:
            c = _cells(row)
            rid = re.search(r"show_legal_person\((\d+)\)", row)
            kind = re.search(r'title="([^"]+)"', row)
            if len(c) < 6:
                continue
            k = (rid.group(1) if rid else c[1], c[4], c[5])
            if k in seen:
                dups += 1
                continue
            seen.add(k)
            items.append({"entity_id_code": c[1] or c[2], "entity_personal_number": c[2] if c[1] else "",
                          "entity_name": c[3], "entity_kind": kind.group(1) if kind else "",
                          "participant": c[4], "role": c[5], "registry_id": int(rid.group(1)) if rid else None,
                          "match": "id_confirmed" if code else "name_only"})
        if total and not items and not dups:
            return self._err("enreg reported results but no row parsed — the page layout may have changed")
        return self._result(name_search=not code, total=total, page=page,
                            last_page=max(1, math.ceil(total / self.PAGE_SIZE)), items=items,
                            duplicates_removed=dups, query={"id_code": code, "org_name": org,
                                                            "first_name": fn, "last_name": ln,
                                                            "citizenship": cit},
                            source_url=self.SOURCE,
                            note="founders/partners as registered; the registry list can be incomplete — "
                                 "an empty result is not proof of no participation. Name searches match the "
                                 "exact first and last name (no prefixes); confirm the person by personal "
                                 "number in the entity's extract")

    def _app_type(self, app_type) -> tuple[int, str]:
        if app_type in ("", None, 0, "0", "all"):
            return 0, ""
        t = str(app_type).strip()
        if t in self.APP_TYPES:
            return self.APP_TYPES[t], ""
        if t.isdigit() and int(t) in self.APP_TYPES.values():
            return int(t), ""
        return -1, f"unknown app_type '{app_type}'; use one of {list(self.APP_TYPES)} (or the numeric id)"

    def search_applications(self, date_from: str = "", date_to: str = "", app_type: str = "",
                            reg_number: str = "", page: int = 1) -> dict:
        """
        Registry applications filed in a period, optionally of one type (liquidation under the
        old law, dissolution, deregistration, state-forced deregistration, insolvency, share
        pledge...) or one application by registration number (e.g. "B26439530"; case-insensitive).

        app_type: key of APP_TYPES (or its numeric id) or "" for all.
        Dates: inclusive, YYYY-MM-DD / DD.MM.YYYY; default = the last 7 days including today.
        Old-law types (liquidation_start/end, forced_liquidation_start, reorganization_start/end)
        have no filings after 2021-12-31: for companies ending today use dissolution (40),
        deregistration (6), state_forced_deregistration (66) and insolvency_start (16).
        """
        bad = _check_page(page)
        if bad:
            return self._err(bad)
        type_id, msg = self._app_type(app_type)
        if msg:
            return self._err(msg)
        d_from, d_to, msg = _dates(date_from, date_to)
        if msg:
            return self._err(msg)
        reg = re.sub(r"\s", "", reg_number or "").upper()
        if reg and not re.fullmatch(r"[A-Z]{0,2}\d{6,10}", reg):
            return self._err(f"reg_number must look like B26439530, got '{reg_number}'")
        d_to = d_to or date.today()
        d_from = d_from or (d_to - timedelta(days=7))
        form = {"s_app_regnumber": reg, "s_app_app_id": "",
                # the site's s_app_to_date is EXCLUSIVE — send the day after the inclusive end
                "s_app_from_date": "" if reg else d_from.strftime("%d.%m.%Y"),
                "s_app_to_date": "" if reg else (d_to + timedelta(days=1)).strftime("%d.%m.%Y"),
                "s_app_tr_type": str(type_id), "s_app_status": "0", "s_office": "0"}
        html, _ = self._search("search_app", form, page)
        if html.startswith("ERROR"):
            return self._err(html)
        items = _app_rows(html)
        total = _total(html)
        if total is None:
            if items or "ჩანაწერები არ მოიძებნა" not in html:
                return self._err("enreg result page not recognised (no total) — the site may have changed")
            total = 0
        last = max(1, math.ceil(total / self.PAGE_SIZE))
        if total and page > last:
            return self._err(f"page {page} is beyond the last page ({last}) for {total} results")
        if total and not items:
            return self._err("enreg reported results but no row parsed — the page layout may have changed")
        notes = ["the subject company is shown on the subject detail card (CompanyRegistryAPI.company_detail "
                 "or company_detail_by_id_code; resolve registry_id with search_companies); the application "
                 "detail page (show_app) is not wrapped because it exposes applicant personal data; match "
                 "this filing by registration number with the company's extract"]
        if type_id in self.LEGACY_TYPES and (reg or d_to >= date(2022, 1, 1)):
            notes.insert(0, "this is an old-law type with no filings after 2021-12-31 (new Law on "
                            "Entrepreneurs): 0 here does NOT mean no company is ending — search dissolution, "
                            "deregistration, state_forced_deregistration and insolvency_start instead")
        return self._result(total=total, page=page, last_page=last,
                            period=None if reg else [d_from.isoformat(), d_to.isoformat()],
                            period_inclusive=True, app_type=app_type or "all", app_type_id=type_id,
                            items=items, source_url="https://www.my.gov.ge/ka-ge/services/6/service/179",
                            note="; ".join(notes))

    def search_applicants(self, id_code: str = "", first_name: str = "", last_name: str = "",
                          page: int = 1) -> dict:
        """
        Registry applications by APPLICANT (site: "განმცხადებლით ძებნა") — every filing a company
        or a person made, newest first: by 9-digit ID code / 11-digit personal number
        (match id_confirmed), or by a person's exact first_name + last_name (both required,
        first name in first_name; match name_only — namesakes!). Organisation names do not work
        on the site: resolve the company's code with search_companies and search by id_code.
        Items: reg_number, registered, app_id, service, status, parties.
        """
        bad = _check_page(page)
        if bad:
            return self._err(bad)
        code = ""
        if id_code:
            code, kind = _ident(id_code)
            if not code:
                return self._err(kind)
        fn, ln = " ".join((first_name or "").split()), " ".join((last_name or "").split())
        if bool(fn) != bool(ln):
            return self._err("give BOTH first_name and last_name")
        if not (code or fn):
            return self._err("give id_code (company code / personal number) or first_name + last_name")
        html, _ = self._search("search_people", {"s_people_idnumber": code, "s_people_firstname": fn,
                                                 "s_people_lastname": ln, "s_people_orgname": ""}, page)
        if html.startswith("ERROR"):
            return self._err(html)
        items = _app_rows(html)
        total = _total(html)
        if total is None:
            if items or "ჩანაწერები არ მოიძებნა" not in html:
                return self._err("enreg result page not recognised (no total) — the site may have changed")
            total = 0
        last = max(1, math.ceil(total / self.PAGE_SIZE))
        if total and page > last:
            return self._err(f"page {page} is beyond the last page ({last}) for {total} results")
        if total and not items:
            return self._err("enreg reported results but no row parsed — the page layout may have changed")
        for it in items:
            it["match"] = "id_confirmed" if code else "name_only"
        return self._result(name_search=not code, total=total, page=page, last_page=last, items=items,
                            query={"id_code": code, "first_name": fn, "last_name": ln},
                            source_url=self.SOURCE,
                            note="applications filed by this applicant (as applicant / representative); the "
                                 "subject company is on the subject detail card (company_detail / "
                                 "company_detail_by_id_code), while the application detail page (show_app) is not "
                                 "wrapped because it exposes applicant personal data. Name search needs the exact "
                                 "first and last name; swapped names return nothing")

    # ── entity detail card (show_legal_person) ───────────────────

    def _parse_card(self, html: str):
        """Subject info table → (fields by English key, other_fields, charter docs) or None."""
        table = ""
        for tbl in re.findall(r"<table[^>]*>(.*?)</table>", html, re.S):
            if "ინფორმაცია სუბიექტზე" in tbl:
                table = tbl
                break
        if not table:
            return None
        fields, other, docs = {}, {}, []
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", table, re.S):
            cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
            if len(cells) < 2:
                continue
            label = _text(cells[0])
            value = _text(cells[1])
            key = self.INFO_LABELS.get(label)
            if key:
                fields[key] = value
            elif label:
                other[label] = value
            if label == "კონსოლიდირებული სადამფუძნებლო შეთანხმება / წესდება":
                link = re.search(r'href="(https://bs\.napr\.gov\.ge/GetBlob[^"]+)"', cells[1])
                if link:
                    docs.append({"url": _html.unescape(link.group(1)), "label": value,
                                 "category": label, "date": ""})
        return fields, other, docs

    def _parse_applications(self, html: str):
        """Applications table of the detail card → (items, layout error or None)."""
        table = ""
        for tbl in re.findall(r"<table[^>]*>(.*?)</table>", html, re.S):
            if re.search(r"<caption[^>]*>\s*განცხადებები\s*</caption>", tbl):
                table = tbl
                break
        if not table:
            if re.search(r"show_app\(\d+", html):
                return [], ("enreg detail page has application links but its table was not recognised — "
                            "the site layout may have changed")
            return [], None
        links = len(re.findall(r"show_app\(\d+", table))
        items = []
        for row in _rows(table):
            m = re.search(r"show_app\((\d+)", row)
            if not m:
                continue
            cells = [_text(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
            if len(cells) < 5:
                continue
            app_id = int(m.group(1))
            items.append({"app_id": app_id, "reg_number": cells[1], "service": cells[2],
                          "status": cells[3], "date": cells[4],
                          "link": (f"{self.BASE}?c=app&m=show_app&app_id={app_id}"
                                   f"&parent=personPage&personID=")})
        if links and len(items) < links:
            return [], ("enreg detail page application rows were not parsed — the site layout may have "
                        "changed")
        return items, None

    def _parse_documents(self, html: str, card_docs: list[dict]):
        """GetBlob document links from the card table, scanned-docs table and tabs-2 categories."""
        docs, seen = [], set()

        def add(url: str, label: str, category: str, date: str = "") -> None:
            url = _html.unescape(url or "").strip()
            if not url.startswith("https://bs.napr.gov.ge/GetBlob") or url in seen:
                return
            seen.add(url)
            docs.append({"url": url, "label": label, "category": category, "date": date})

        for d in card_docs:
            add(d["url"], d["label"], d["category"], d["date"])
        for tbl in re.findall(r"<table[^>]*>(.*?)</table>", html, re.S):
            if not re.search(r"<caption[^>]*>\s*სკანირებული დოკუმენტები\s*</caption>", tbl):
                continue
            for row in _rows(tbl):
                link = re.search(r'href="(https://bs\.napr\.gov\.ge/GetBlob[^"]+)"', row)
                if not link:
                    continue
                cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
                label = ""
                if len(cells) >= 2:
                    a = re.search(r"<a[^>]*>(.*?)</a>", cells[1], re.S)
                    label = _text(a.group(1) if a else cells[1])
                add(link.group(1), label, "სკანირებული დოკუმენტები")
            break
        tabs2 = html[html.find('id="tabs-2"'):] if 'id="tabs-2"' in html else ""
        title_re = re.compile(r'<div[^>]*style="[^"]*padding-bottom:\s*10px[^"]*color\s*:\s*#0097aa[^"]*"'
                              r'[^>]*>(.*?)</div>', re.S)
        titles = list(title_re.finditer(tabs2))
        for idx, tm in enumerate(titles):
            end = titles[idx + 1].start() if idx + 1 < len(titles) else len(tabs2)
            seg = tabs2[tm.end():end]
            title = _text(tm.group(1))
            category = re.sub(r"\s*\(სულ\s+\d+\s+დოკუმენტი\)\s*$", "", title).strip()
            for block in re.findall(r'<div[^>]*style="[^"]*padding:\s*3px[^"]*"[^>]*>(.*?)</div>',
                                    seg, re.S):
                link = re.search(r'href="(https://bs\.napr\.gov\.ge/GetBlob[^"]+)"', block)
                if not link:
                    continue
                strongs = [_text(s) for s in re.findall(r"<strong[^>]*>(.*?)</strong>", block, re.S)]
                strongs = [s for s in strongs if s]
                label = strongs[0] if strongs else ""
                date = strongs[1] if len(strongs) > 1 else ""
                add(link.group(1), label, category, date)
        links = {_html.unescape(x) for x in
                 re.findall(r'href="(https://bs\.napr\.gov\.ge/GetBlob[^"]+)"', html)}
        if links - seen:
            return [], ("enreg detail page has document links that were not parsed — the site layout may "
                        "have changed")
        return docs, None

    def company_detail(self, registry_id, applications_limit: int = 50,
                       documents_limit: int = 100) -> dict:
        """
        Subject card of one enreg entity (show_legal_person) keyed by the internal registry_id
        returned by search_companies (item["registry_id"]).

        Returns {"found": True, "registry_id", "id_code", "name", "legal_form",
                 "registration_number", "registration_date", "status",
                 "single_person_enterprise_info", "law_compliance", "charter", "other_fields",
                 "applications": [{app_id, reg_number, service, status, date, link}],
                 "applications_total", "applications_truncated",
                 "documents": [{url, label, category, date}], "documents_total",
                 "documents_truncated", "source_url", "warning"}.
        Applications and documents are bounded (default 50 / 100, max 500). Document links are
        scanned files on bs.napr.gov.ge (GetBlob, DjVu/PDF) — no download helper; application
        detail pages (show_app) are NOT wrapped because they carry applicant personal data.
        11-digit personal numbers are scrubbed from every output field. Unknown ids return
        found=False; a CAPTCHA gate returns {"error", "captcha_required": True}.
        """
        rid, msg = _registry_id(registry_id)
        if msg:
            return self._err(msg)
        for param, value in (("applications_limit", applications_limit),
                             ("documents_limit", documents_limit)):
            bad = _check_limit(value)
            if bad:
                return self._err(f"{param}: {bad}")
        err = self._ensure_session()
        if err:
            return self._err(err)
        url = f"{self.BASE}?c=app&m=show_legal_person&legal_code_id={rid}"
        html = self._fetch(url)
        if html.startswith("ERROR"):
            if "404" in html:
                return self._err(f"enreg detail page not found (HTTP 404) for registry_id {rid}: {html}")
            if "429" in html:
                return self._err(f"enreg detail request was rate-limited (HTTP 429) for registry_id {rid}; "
                                 f"wait and retry: {html}")
            return self._err(f"enreg detail request failed for registry_id {rid}: {html}")
        if "ინფორმაცია სუბიექტზე" not in html and _captcha_page(html):
            out = self._err("enreg detail page is CAPTCHA-protected (anti-bot gate active) — not "
                            "bypassed; retry later or use an official extract (my.gov.ge / napr.gov.ge)")
            out["captcha_required"] = True
            out["source_url"] = url
            return out
        card = self._parse_card(html)
        if card is None:
            return self._err("enreg detail page not recognised (no subject table) — the site layout may "
                             "have changed")
        fields, other, card_docs = card
        if not (fields.get("id_code") or fields.get("name") or fields.get("registration_number")
                or fields.get("legal_form")):
            out = self._result(
                found=False, registry_id=rid, source_url=url,
                note="no subject found on the enreg detail card for this registry_id — the id may be "
                     "unknown/invalid or the subject unpublished; resolve registry_id with "
                     "search_companies(id_code=...) first")
            return _scrub_personal_numbers(out)
        applications, err = self._parse_applications(html)
        if err:
            return self._err(err)
        documents, err = self._parse_documents(html, card_docs)
        if err:
            return self._err(err)
        notes = ["subject card (show_legal_person) — no director/partner table is published here; use "
                 "CompanyInfoAPI (companyinfo.ge role history) or an official extract (my.gov.ge / "
                 "napr.gov.ge) for officers and owners",
                 "application detail pages (show_app) are not wrapped: they expose applicant personal "
                 "data (name, 11-digit personal number); 11-digit personal numbers are scrubbed from "
                 "every field of this output"]
        if fields.get("personal_number"):
            notes.append("the card's personal-number field (პირადი ნომერი) is not returned (personal data)")
        if documents:
            notes.append("document links are scanned files on bs.napr.gov.ge (GetBlob, DjVu/PDF) — the "
                         "wrapper does not download them, and the site paginates some document categories "
                         "(only the first page is linked here)")
        if len(applications) > applications_limit:
            notes.append(f"applications list truncated to {applications_limit} of {len(applications)} — "
                         f"raise applications_limit (max 500)")
        if len(documents) > documents_limit:
            notes.append(f"documents list truncated to {documents_limit} of {len(documents)} — raise "
                         f"documents_limit (max 500)")
        out = self._result(
            found=True, registry_id=rid,
            id_code=fields.get("id_code", ""), name=fields.get("name", ""),
            legal_form=fields.get("legal_form", ""),
            registration_number=fields.get("registration_number", ""),
            registration_date=fields.get("registration_date", ""),
            status=fields.get("status", ""),
            single_person_enterprise_info=fields.get("single_person_enterprise_info", ""),
            law_compliance=fields.get("law_compliance", ""),
            charter=fields.get("charter", ""),
            applications=applications[:applications_limit],
            applications_total=len(applications),
            applications_truncated=len(applications) > applications_limit,
            documents=documents[:documents_limit], documents_total=len(documents),
            documents_truncated=len(documents) > documents_limit,
            source_url=url, note="; ".join(notes))
        if other:
            out["other_fields"] = other
        return _scrub_personal_numbers(out)

    def company_detail_by_id_code(self, id_code: str, applications_limit: int = 50,
                                  documents_limit: int = 100) -> dict:
        """
        Resolve a 9-digit legal-entity ID code or 11-digit personal number with search_companies
        and return its subject card via company_detail(registry_id). Input validation and limits
        are the same as company_detail; 11-digit personal numbers are scrubbed from the output.
        """
        code, kind = _ident(id_code)
        if not code:
            return self._err(kind)
        for param, value in (("applications_limit", applications_limit),
                             ("documents_limit", documents_limit)):
            bad = _check_limit(value)
            if bad:
                return self._err(f"{param}: {bad}")
        res = self.search_companies(id_code=code)
        if "error" in res:
            return self._err(res["error"])
        matches = [it for it in res.get("items") or []
                   if any(re.sub(r"\D", "", str(it.get(k) or "")) == code
                          for k in ("id_code", "personal_number"))]
        if not matches:
            out = self._result(
                found=False, query={"id_code": code}, source_url=self.SOURCE,
                note="no entity found in enreg for this id_code — check the 9-digit legal-entity code "
                     "or 11-digit personal number")
            return _scrub_personal_numbers(out)
        rid = next((it.get("registry_id") for it in matches if it.get("registry_id")), None)
        if not rid:
            return self._err("enreg search returned a matching entity without registry_id — the site "
                             "layout may have changed")
        return self.company_detail(rid, applications_limit=applications_limit,
                                   documents_limit=documents_limit)


# ══════════════════════════════════════════════════════════════
#  Real estate (maps.gov.ge parcel card + naprweb application book)
# ══════════════════════════════════════════════════════════════

class PropertyRegistryAPI(_RegistryBase):
    """NAPR real-estate registry: public parcel card and application book."""

    MAPS = "https://maps.gov.ge"
    NAPRWEB = "https://naprweb.reestri.gov.ge/api/search"
    BODY = "უძრავი ქონების საჯარო რეესტრი (NAPR)"
    PAGE_SIZE = 10
    ID_WINDOW_DEFAULT, ID_WINDOW_MAX = 90, 92        # longer ID searches hit the 60 s gateway limit
    NAME_WINDOW_DEFAULT, NAME_WINDOW_MAX = 3, 7      # name / address searches are much slower
    _LABELS = {"საკადასტრო კოდი": "cadastral_code", "ფართობი": "area", "ნაკვეთის ტიპი": "parcel_type",
               "მისამართი": "address", "საკუთრების ტიპი": "ownership_type"}

    def parcel(self, cadastral_code: str) -> dict:
        """
        Public parcel card: area, type, address, ownership type, registered owners and the
        list of registry documents (extracts, cadastral plans) with direct PDF links —
        read the extract PDFs with pdf_text.extract_pdf_text. A unit (flat) code with more than
        5 segments is resolved to its 5-segment parcel.
        """
        code = _cadastral(cadastral_code)
        if not code:
            return self._err(f"not a cadastral code: '{cadastral_code}' (e.g. 01.18.04.009.016)")
        tried = [code]
        parts = code.split(".")
        if len(parts) > 5:          # a unit code: try its parcel (5 segments, then 4 — city codes vary)
            tried += [".".join(parts[:k]) for k in (5, 4)]
        hit, hits = None, []
        for c in tried:
            raw = self._fetch(f"{self.MAPS}/map/portal/search", {"keyword": c, "keyword_description": ""})
            try:
                hits = json.loads(raw).get("result") or []
            except (json.JSONDecodeError, AttributeError):
                return self._err(raw[:200] if raw.startswith("ERROR") else "maps.gov.ge search failed")
            hit = next((h for h in hits if h.get("name") == c), None)
            if hit:
                code = c
                break
        if not hit:
            return self._result(found=False, cadastral_code=tried[0],
                                candidates=[{"cadastral_code": h.get("name"), "address": h.get("descript")}
                                            for h in hits[:10]],
                                note="no parcel card for this code: maps.gov.ge resolves 5-segment parcel codes "
                                     "(e.g. 01.18.04.009.016); a 4-segment block code has no card. Check the "
                                     "code, or search registry_liens / registry_property_applications by it")
        link = (hit.get("details") or {}).get("info_link") or ""
        html = self._fetch(self.MAPS + link + "&lang=ka")
        if html.startswith("ERROR"):
            return self._err(html)
        out = {"found": True, "cadastral_code": code, "address": hit.get("descript", "")}
        if code != tried[0]:
            out["resolved_from_unit_code"] = tried[0]
        for label, key in self._LABELS.items():
            m = re.search(r">\s*" + re.escape(label) + r"\s*</div>\s*<div[^>]*>(.*?)</div>", html, re.S)
            if m:
                out[key] = _text(m.group(1))
        owners = re.search(r"MI\.OWNERS.*?-->(.*?)<!--end of MI\.OWNERS", html, re.S | re.I)
        out["owners"] = ([re.sub(r"\s+", " ", _html_to_text(p)).strip()
                          for p in re.findall(r"<p[^>]*>(.*?)</p>", owners.group(1), re.S)] if owners else [])
        docs, seen = [], set()
        block = re.search(r"MI\.OUT_DOC_LIST.*?-->(.*?)<!--end of MI\.OUT_DOC_LIST", html, re.S | re.I)
        for section in re.split(r'<span class="flex-1 line-clamp-1">', block.group(1) if block else "")[1:]:
            title = re.sub(r"\s*\(\d+\)\s*$", "", _html_to_text(section.split("</span>", 1)[0])
                           .replace("\n", " ").strip())
            for url, inner in re.findall(r'<a href="(https://bs\.napr\.gov\.ge/GetBlob[^"]+)"[^>]*>(.*?)</a>',
                                         section, re.S):
                if url in seen:
                    continue
                seen.add(url)
                parts = [p for p in _html_to_text(inner).split("\n") if p.strip()]
                docs.append({"type": title, "reg_number": parts[0].strip() if parts else "",
                             "date": parts[1].strip() if len(parts) > 1 else "", "pdf_url": url})
        out["documents"] = docs
        geo = re.search(r"google\.com/maps/place/([\d.]+),([\d.]+)", html)
        if geo:
            out["coordinates"] = [float(geo.group(1)), float(geo.group(2))]
        notes = ["the newest 'ამონაწერი' PDF is the latest registry extract — it can predate later "
                 "seizures, mortgages or transfers: check registry_liens and registry_property_applications "
                 "for filings after the extract date"]
        if not out["owners"]:
            notes.insert(0, "no owners are shown on this card (e.g. a building with co-owned units) — read the "
                            "newest extract PDF for the owners")
        else:
            notes.insert(0, "owners shown here are the registered owners on the card")
        return self._result(**out, source_url=f"{self.MAPS}/map/portal?cadcode={code}", note="; ".join(notes))

    def applications(self, cadastral_code: str = "", reg_number: str = "", id_code: str = "",
                     date_from: str = "", date_to: str = "", page: int = 1,
                     person: str = "", address: str = "") -> dict:
        """
        Real-estate registry application book: transactions filed (sale, mortgage, lease,
        seizure...) by cadastral code, application number (12 digits exact, or the 6-digit
        sequence part, which matches that number in every year), applicant ID code / personal
        number, applicant NAME (`person`) or address (substring).

        Dates are inclusive (YYYY-MM-DD / DD.MM.YYYY); each bound may be given alone.
        - ID-code searches need a window: default the last 90 days, maximum 92 days.
        - person-name and address searches: default the last 3 days, maximum 7 days.
        The server cuts every request at 60 s; organisation names in `person` currently always
        time out there — search organisations by id_code.
        """
        bad = _check_page(page)
        if bad:
            return self._err(bad)
        cad = _cadastral(cadastral_code) if cadastral_code else ""
        if cadastral_code and not cad:
            return self._err(f"not a cadastral code: '{cadastral_code}'")
        code = ""
        if id_code:
            code, kind = _ident(id_code)
            if not code:
                return self._err(kind)
        name = " ".join((person or "").split())
        if name and re.fullmatch(r"[\d\s-]+", name):
            code, kind = _ident(name)
            if not code:
                return self._err(kind)
            name = ""
        reg = re.sub(r"\s", "", reg_number or "")
        if reg and not re.fullmatch(r"\d{12}|\d{6}", reg):
            return self._err(f"reg_number must be the 12-digit application number (or its last 6 digits), "
                             f"got '{reg_number}'")
        addr = " ".join((address or "").split())
        if not (cad or reg or code or name or addr):
            return self._err("give cadastral_code, reg_number, id_code, person or address")
        d_from, d_to, msg = _dates(date_from, date_to)
        if msg:
            return self._err(msg)
        window = None
        if code:
            window = (self.ID_WINDOW_DEFAULT, self.ID_WINDOW_MAX)
        if name or addr:
            window = (self.NAME_WINDOW_DEFAULT, self.NAME_WINDOW_MAX)
        if window and not (cad or reg):
            d_to = d_to or date.today()
            d_from = d_from or (d_to - timedelta(days=window[0]))
            if (d_to - d_from).days + 1 > window[1]:
                return self._err(f"this search allows at most {window[1]} days per request (the server times out "
                                 f"beyond that) — split the period, got {d_from}..{d_to}")
        payload = {"page": page, "search": "", "regno": reg,
                   "datefrom": d_from.strftime("%d-%m-%Y") if d_from else None,
                   # the server's dateto is EXCLUSIVE — send the day after the inclusive end
                   "dateto": (d_to + timedelta(days=1)).strftime("%d-%m-%Y") if d_to else None,
                   "person": code or name, "address": addr, "cadcode": cad}
        res = self._post_json(self.NAPRWEB, payload, timeout=75)
        if "error" in res:
            hint = ""
            if res.get("http_status") == 504 or "timed out" in res["error"]:
                hint = (" — the registry gave up after 60 s: shorten the period"
                        + (" (organisation names in `person` always time out — use id_code)" if name else ""))
            return self._err(res["error"] + hint)
        total = res.get("total")
        raw_items = res.get("applist") or []
        if cad and not (reg or code or name or addr) and isinstance(total, int) and (
                total > 200000 or (total == 1132 and raw_items and all(a.get("address") is None for a in raw_items))):
            return self._result(found=False, total=0, items=[], cadastral_code=cad,
                                note="the application book does not know this cadastral code (the server ignored "
                                     f"the filter and returned {total} unrelated rows) — check the code with "
                                     "registry_property_parcel; unit codes need the full unit code")
        items = [{"reg_number": a.get("regNumber"), "app_id": a.get("appID"),
                  "transaction": a.get("webTransact"), "status": a.get("status"),
                  "address": a.get("address"), "registered": _unix(a.get("appRegDate")),
                  "last_action": _unix(a.get("lastActDate")), "applicants": a.get("applicants") or [],
                  **({"match": "id_confirmed" if code else "name_only"} if (code or name) else {})}
                 for a in raw_items]
        last = res.get("lastpage")
        if isinstance(last, int) and total and page > last:
            return self._err(f"page {page} is beyond the last page ({last}) for {total} results")
        notes = []
        if reg and len(reg) == 6:
            notes.append("a 6-digit reg_number matches that sequence number in every year — check the year prefix")
        if isinstance(total, int) and total > 1000:
            notes.append(f"{total} applications — narrow the period to page through them")
        if name:
            notes.append("name search matches the applicant text the registry stores — try both name orders; "
                         "0 is not proof of no transaction")
        return self._result(name_search=bool(name), total=total, page=res.get("page"), last_page=last,
                            period=[d_from.isoformat() if d_from else None, d_to.isoformat() if d_to else None]
                            if (d_from or d_to) else None, period_inclusive=True, items=items,
                            source_url="https://www.my.gov.ge/ka-ge/services/5/service/176",
                            note="; ".join(notes) or "application details (/api/app) are CAPTCHA-protected")


# ══════════════════════════════════════════════════════════════
#  Seizures / prohibitions / tax liens (naprlmr)
# ══════════════════════════════════════════════════════════════

class LienRegistryAPI(_RegistryBase):
    """NAPR registry of seizures (ყადაღა), prohibitions (აკრძალვა) and tax liens."""

    BASE = "https://naprlmr.reestri.gov.ge/api"
    BODY = "ყადაღის/აკრძალვის და საგადასახადო გირავნობის რეესტრი (NAPR)"
    PAGE_SIZE = 5
    # flType / flAppType values of the site (AppConfig "carmoebebi")
    LIEN_TYPES = {"seizure": "1", "prohibition": "3", "registration_prohibition": "7", "tax_lien": "2"}
    # flObjectType / flSubjectType values ("sagnebi")
    OBJECT_TYPES = {"whole_property": 1, "movable": 2, "real_estate": 3, "unspecified": 4, "intangible": 5,
                    "incomplete_whole_property": 7, "registration_prohibition": 10, "legal_entity": 11}

    def _lien_type(self, lien_type) -> tuple[str, str]:
        if not lien_type or lien_type in ("all", "0"):
            return "0", ""
        t = str(lien_type).strip()
        if t in self.LIEN_TYPES:
            return self.LIEN_TYPES[t], ""
        if t in self.LIEN_TYPES.values():
            return t, ""
        return "", f"unknown lien_type '{lien_type}'; use one of {list(self.LIEN_TYPES)}"

    def search(self, id_code: str = "", cadastral_code: str = "", page: int = 1, name: str = "",
               lien_type: str = "", object_type: str = "") -> dict:
        """
        Current liens on a person/entity (by 9/11-digit identification code, or by NAME) or on a
        property (by cadastral code — a PREFIX match: a parcel code also returns liens on its
        units; `exact_object` marks the rows whose object is exactly that code).

        name: words of a person's or organisation's name, any order (e.g. "გიორგი ბერიძე");
              the server matches each word as a substring, then this wrapper keeps only rows in
              which every word starts a word of the holder's name. Hits are match="name_only".
        lien_type: seizure | prohibition | registration_prohibition | tax_lien (default all).
        object_type: key of OBJECT_TYPES (e.g. real_estate, movable) (default all).

        Returns {"total", "last_page", "items": [{kind, object_type, object, object_id,
                 exact_object, note, active, holder, holder_registry_id, basis, annulment,
                 reg_number, registered, status, app_id, match}]}
        Only current liens are published (annulled ones are not listed).
        """
        bad = _check_page(page)
        if bad:
            return self._err(bad)
        code = cad = ""
        if id_code:
            code, kind = _ident(id_code)
            if not code:
                return self._err(kind)
        if cadastral_code:
            cad = _cadastral(cadastral_code)
            if not cad:
                return self._err(f"not a cadastral code: '{cadastral_code}'")
        nm = " ".join(re.sub(r"[,;]", " ", name or "").split())
        if nm and len(nm.replace(" ", "")) < 3:
            return self._err("name is too short")
        ltype, msg = self._lien_type(lien_type)
        if msg:
            return self._err(msg)
        otype = "3" if cad else "0"
        if object_type:
            ot = self.OBJECT_TYPES.get(str(object_type).strip())
            if not ot:
                return self._err(f"unknown object_type '{object_type}'; use one of {list(self.OBJECT_TYPES)}")
            if cad and ot != 3:
                return self._err("a cadastral_code search is always object_type real_estate")
            otype = str(ot)
        if not (code or cad or nm):
            return self._err("give id_code, name or cadastral_code")
        res = self._post_json(f"{self.BASE}/searchlien",
                              {"page": page, "flType": ltype, "flName": nm, "flIdnumber": code,
                               "flObjectType": otype, "flObject": cad})
        if "error" in res:
            return self._err(res["error"])
        if res.get("success") is False:
            return self._err(f"registry refused the search: {res.get('message') or res}")
        total, last = res.get("total"), res.get("lastpage")
        if isinstance(last, int) and total and page > last:
            return self._err(f"page {page} is beyond the last page ({last}) for {total} results")
        items, dropped = [], 0
        for l in res.get("lienlist") or []:
            holder = (l.get("PERSON_NAME") or "").strip()
            if nm and not _word_hit(holder, nm):
                dropped += 1
                continue
            obj_id = (l.get("OBJ_ID") or "").strip()
            items.append({"kind": l.get("LIEN_OBJ_TYPE_NAME"), "object_type": l.get("LIEN_TYPE_NAME"),
                          "object": l.get("OBJ_DESC"), "object_id": obj_id,
                          **({"exact_object": obj_id == cad} if cad else {}),
                          "note": (l.get("OBJ_NOTE") or "").strip(), "active": l.get("ISACTIVE") == "1",
                          "holder": holder, "holder_registry_id": l.get("PERSON_ID"),
                          "basis": (l.get("LIEN_DOC") or "").strip(),
                          "annulment": (l.get("ANNUL_DOC") or "").strip(),
                          "reg_number": l.get("MAIN_REGNUMBER"), "registered": _unix(l.get("CREATE_DATE")),
                          "last_action": _unix(l.get("MAIN_CREATE_DATE")), "transaction": l.get("TR_NAME1"),
                          "status": l.get("STATUS_NAME1"), "app_id": l.get("APP_ID"),
                          **({"match": "id_confirmed" if code else "name_only"} if (code or nm) else {})})
        out = dict(total=total, page=res.get("page"), last_page=last, items=items,
                   lien_type=lien_type or "all", source_url="https://naprlmr.reestri.gov.ge/")
        notes = ["'basis' names the act (court ruling, enforcement or tax order); only current liens are "
                 "published — an empty result is not proof that no lien ever existed"]
        if cad:
            notes.insert(0, "a cadastral search is a prefix match — rows with exact_object=false are liens on "
                            "units/other parcels under this code")
        if nm:
            holders = sorted({i["holder_registry_id"] for i in items if i["holder_registry_id"]})
            out.update(filtered_out_on_page=dropped, distinct_holders_on_page=len(holders),
                       namesakes=len(holders) > 1)
            notes.insert(0, "name search: 'total' counts the server's substring matches; rows whose holder "
                            "name does not contain every given word are dropped (filtered_out_on_page). "
                            "holder_registry_id is NAPR's internal person id (not a personal number) — "
                            "different ids are different people")
        return self._result(name_search=bool(nm) and not code, **out, note="; ".join(notes))

    def applications(self, person: str = "", reg_number: str = "", date_from: str = "",
                     date_to: str = "", lien_type: str = "", page: int = 1) -> dict:
        """
        Lien-registry application book (who applied to register / change / lift a seizure,
        prohibition or tax lien): by applicant (`person` = 9/11-digit ID code → id_confirmed, or a
        name → name_only, matched as a phrase in the stored word order — the other order is
        tried automatically when the first returns nothing), by 12-digit reg_number, and/or by an
        inclusive date range (dates alone are allowed). lien_type as in search().
        Items: reg_number, app_id, registered, last_action, status, transaction, lien_type, applicants.
        """
        bad = _check_page(page)
        if bad:
            return self._err(bad)
        code, nm = "", ""
        p = " ".join((person or "").split())
        if p and re.fullmatch(r"[\d\s-]+", p):
            code, kind = _ident(p)
            if not code:
                return self._err(kind)
        else:
            nm = p
        reg = re.sub(r"\s", "", reg_number or "")
        if reg and not re.fullmatch(r"\d{12}", reg):
            return self._err(f"reg_number must be the 12-digit application number, got '{reg_number}'")
        d_from, d_to, msg = _dates(date_from, date_to)
        if msg:
            return self._err(msg)
        ltype, msg = self._lien_type(lien_type)
        if msg:
            return self._err(msg)
        if not (code or nm or reg or d_from or d_to):
            return self._err("give person (ID code or name), reg_number or a date range")

        def query(who):
            return self._post_json(f"{self.BASE}/searchapp", {
                "page": page, "flAppType": ltype, "flRegnumber": reg, "flPerson": who,
                "flFdate": d_from.strftime("%d-%m-%Y") if d_from else None,
                # flTdate is EXCLUSIVE on the server — send the day after the inclusive end
                "flTdate": (d_to + timedelta(days=1)).strftime("%d-%m-%Y") if d_to else None,
                "flTransaction": "0", "flStatusId": "0", "flSubjectType": [1, 2, 3, 4, 5, 7, 10, 11]}, timeout=90)

        res, used = query(code or nm), code or nm
        if nm and len(nm.split()) >= 2 and "error" not in res and not res.get("total") and page == 1:
            alt = " ".join(reversed(nm.split()))
            res2 = query(alt)
            if "error" not in res2 and res2.get("total"):
                res, used = res2, alt
        if "error" in res:
            return self._err(res["error"])
        if res.get("success") is False:
            return self._err(f"registry refused the search: {res.get('message') or res}")
        total, last = res.get("total"), res.get("lastpage")
        if isinstance(last, int) and total and page > last:
            return self._err(f"page {page} is beyond the last page ({last}) for {total} results")
        items = [{"reg_number": a.get("regNumber"), "app_id": a.get("appID"),
                  "registered": _unix(a.get("appRegDate")), "last_action": _unix(a.get("lastActDate")),
                  "status": a.get("status"), "transaction": a.get("webTransact"), "lien_type": a.get("lienType"),
                  "applicants": a.get("applicants") or [],
                  **({"match": "id_confirmed" if code else "name_only"} if (code or nm) else {})}
                 for a in res.get("applist") or []]
        return self._result(name_search=bool(nm), total=total, page=res.get("page"), last_page=last,
                            items=items, matched_person_text=used or None,
                            period=[d_from.isoformat() if d_from else None, d_to.isoformat() if d_to else None]
                            if (d_from or d_to) else None, period_inclusive=True,
                            source_url="https://naprlmr.reestri.gov.ge/",
                            note="the applicant is who filed (creditor, court, enforcement bureau, tax authority "
                                 "or the debtor); application details are CAPTCHA-protected")


# ══════════════════════════════════════════════════════════════
#  Pledge / leasing of movables (mmr)
# ══════════════════════════════════════════════════════════════

class MovablePledgeAPI(_RegistryBase):
    """NAPR registry of pledges and leasing of movable property and intangible assets."""

    BASE = "https://mmr.reestri.gov.ge/_dea/main.php"
    BODY = "მოძრავ ნივთებსა და არამატერიალურ ქონებრივ სიკეთეზე გირავნობის/ლიზინგის რეესტრი (NAPR)"
    PER_PAGE = 50
    FEED_PAGE_SIZE = 5
    ROLES = {"cl_owner": "owner", "cl_debtor": "debtor", "cl_creaditor": "creditor",
             "cl_creditor": "creditor", "cl_lien_issuer": "lessor", "cl_lien_receiver": "lessee"}
    FEED_KINDS = {"all": "0", "pledge": "4", "leasing": "5"}
    COUNTRIES = {"საქართველო": 995, "georgia": 995, "აშშ": 1, "usa": 1, "დიდი ბრიტანეთი": 19, "uk": 19,
                 "გერმანია": 24, "germany": 24, "თურქეთი": 46, "turkey": 46}

    def __init__(self, rate_limit: float = 0.3):
        super().__init__(rate_limit)
        self._session = False
        self._last = None          # (query key, time, parsed rows) — the site returns all rows at once

    def _ensure_session(self):
        if not self._session:
            self._fetch(self.BASE)
            self._session = True

    def _country(self, country) -> tuple[int, str]:
        c = str(country if country not in (None, "") else "995").strip()
        if c.isdigit():
            return int(c), ""
        cid = self.COUNTRIES.get(c.casefold()) or self.COUNTRIES.get(c)
        if cid:
            return cid, ""
        self._ensure_session()
        home = self._fetch(self.BASE)
        sel = re.search(r'name="s_person_country_id_both"[^>]*>(.*?)</select>', home, re.S)
        for val, label in re.findall(r"<option[^>]*value=\"?(\d+)\"?[^>]*>([^<]+)</option>", sel.group(1) if sel else ""):
            if label.strip().casefold() == c.casefold():
                return int(val), ""
        return 0, f"unknown country '{country}' — give the site's numeric country id (Georgia = 995)"

    def _parse(self, html: str) -> list[dict]:
        out = []
        for row in re.findall(r"<tr bgcolor=.*?</tr>", html, re.S):
            app_id = re.search(r"show_lien_details\(\s*(\d+)\s*\)", row)
            if not app_id:
                continue
            blocks = [_text(b) for b in re.findall(r'<div class="srch_res_block">(.*?)</div>', row, re.S)]
            head = re.search(r'<span style="font-weight:bold">(.*?)</span>(.*?)</div>', row, re.S)
            kind_reg = _text(head.group(1)) if head else (blocks[0] if blocks else "")
            km = re.match(r"(.+?)\s*\(\s*([A-Z]?\d+)\s*\)", kind_reg)
            parties = []
            for cls, li in re.findall(r"<li class=\"?(cl_\w+)\"?>(.*?)</li>", row, re.S):
                nm = re.search(r'<strong class="one_person">(.*?)</strong>', li, re.S)
                pid = re.search(r'<span class="pers_link">(.*?)</span>', li, re.S)
                ctry = re.search(r"</strong>\s*\(([^)]*)\)", li)
                parties.append({"role": self.ROLES.get(cls, cls), "role_ka": _text(li.split(":", 1)[0]),
                                "name": _text(nm.group(1)) if nm else "", "country": ctry.group(1).strip() if ctry else "",
                                "id_code": _text(pid.group(1)) if pid else ""})
            out.append({"app_id": int(app_id.group(1)), "kind": km.group(1).strip() if km else kind_reg,
                        "reg_number": km.group(2) if km else "",
                        "registered": _text(head.group(2)) if head else "",
                        "service": blocks[1] if len(blocks) > 1 else "",
                        "status": blocks[2] if len(blocks) > 2 else "", "parties": parties,
                        "creditor": "; ".join(p["name"] for p in parties if p["role"] in ("creditor", "lessor")),
                        "owner": "; ".join(p["name"] for p in parties if p["role"] in ("owner", "lessee"))})
        return out

    def search(self, id_code: str = "", page: int = 1, item_serial: str = "", country: str = "995") -> dict:
        """
        Pledges / leasing found by the site's only person search: an OWNER / DEBTOR identification
        code (9 or 11 digits for Georgia; a foreign person's ID with `country` = the site's country
        id or name) and/or an ITEM serial number (VIN, chassis, device serial — exact and
        case-sensitive). Rows may also show the code as creditor/lessor, but there is NO reliable
        creditor-side search on the site: absence here does not mean a bank or lessor has no
        pledges, and an empty result is not proof that an item is unencumbered.

        The site returns every match at once; this wrapper pages locally (PER_PAGE rows).
        Items: app_id, kind, reg_number, registered, service, status, parties [{role, name,
        country, id_code}], creditor, owner, searched_roles, match.
        """
        bad = _check_page(page)
        if bad:
            return self._err(bad)
        cid, msg = self._country(country)
        if msg:
            return self._err(msg)
        code = ""
        raw_id = re.sub(r"\s", "", str(id_code or ""))
        if raw_id:
            if cid == 995:
                code, kind = _ident(raw_id)
                if not code:
                    return self._err(kind)
            elif re.fullmatch(r"[A-Za-z0-9/-]{3,30}", raw_id):
                code = raw_id
            else:
                return self._err(f"foreign identification code looks invalid: '{id_code}'")
        serial = (item_serial or "").strip()
        if serial and not re.fullmatch(r"[A-Za-z0-9/.\-]{3,40}", serial):
            return self._err(f"item_serial looks invalid: '{item_serial}'")
        if not (code or serial):
            return self._err("give id_code (owner/debtor) and/or item_serial")
        key = (code, serial, cid)
        if self._last and self._last[0] == key and time.time() - self._last[1] < 600:
            rows, not_registered = self._last[2], self._last[3]
        else:
            self._ensure_session()
            html = self._fetch(self.BASE, {"c": "search", "m": "search_lien_by_person_and_object",
                                           "s_person_idnumber_both": code, "s_person_serial_both": serial,
                                           "s_person_country_id_both": str(cid)})
            if html.startswith("ERROR"):
                return self._err(html)
            rows = self._parse(html)
            not_registered = "არ არის რეგისტრირებული" in html
            total_site = _total(html)
            if not rows and not not_registered and (total_site or "show_lien_details" in html):
                return self._err("mmr returned results that could not be parsed — the page layout may have changed")
            if total_site is not None and total_site != len(rows):
                return self._err(f"mmr reported {total_site} records but {len(rows)} were parsed")
            self._last = (key, time.time(), rows, not_registered)
        for r in rows:
            r["searched_roles"] = sorted({p["role"] for p in r["parties"] if code and p["id_code"] == code})
            r["match"] = "id_confirmed"
        total = len(rows)
        last = max(1, math.ceil(total / self.PER_PAGE))
        if total and page > last:
            return self._err(f"page {page} is beyond the last page ({last}) for {total} records")
        notes = ["searches the OWNER/DEBTOR side (and item serials) only — there is no creditor/pledgee search, "
                 "so a lender or lessor can show few or no records here; 0 is not proof of no pledge"]
        if not_registered:
            notes.insert(0, "the site answered 'not registered' for this query")
        return self._result(total=total, page=page, last_page=last, items=rows[(page - 1) * self.PER_PAGE:
                                                                               page * self.PER_PAGE],
                            query={"id_code": code, "item_serial": serial, "country_id": cid},
                            source_url="https://mmr.reestri.gov.ge/", note="; ".join(notes))

    def new_registrations(self, date_from: str = "", date_to: str = "", kind: str = "all",
                          page: int = 1) -> dict:
        """
        Feed of applications in the movable-pledge / leasing registry for an inclusive period
        (default: last 7 days incl. today): new pledges, leasing, changes and terminations.
        kind: all | pledge | leasing. 5 rows per page (site paging). Items: reg_number,
        registered, app_id, service, status, parties (applicant / representative as listed).
        """
        bad = _check_page(page)
        if bad:
            return self._err(bad)
        if kind not in self.FEED_KINDS:
            return self._err(f"kind must be one of {list(self.FEED_KINDS)}")
        d_from, d_to, msg = _dates(date_from, date_to)
        if msg:
            return self._err(msg)
        d_to = d_to or date.today()
        d_from = d_from or (d_to - timedelta(days=7))
        self._ensure_session()
        form = {"c": "search", "m": "search_app", "s_app_type": self.FEED_KINDS[kind], "s_app_regnumber": "",
                "s_app_app_id": "", "s_app_from_date": d_from.strftime("%d.%m.%Y"),
                # s_app_to_date is EXCLUSIVE on the site
                "s_app_to_date": (d_to + timedelta(days=1)).strftime("%d.%m.%Y"),
                "s_app_tr_type": "0", "s_app_status": "0"}
        html = self._fetch(self.BASE, form)
        if not html.startswith("ERROR") and page > 1:
            html = self._fetch(self.BASE, {"c": "search", "m": "search_app", "p": page})
        if html.startswith("ERROR"):
            return self._err(html)
        items = _app_rows(html)
        total = _total(html)
        if total is None:
            if items or "show_app(" in html:
                return self._err("mmr feed page not recognised (no total)")
            total = 0
        last = max(1, math.ceil(total / self.FEED_PAGE_SIZE))
        if total and page > last:
            return self._err(f"page {page} is beyond the last page ({last}) for {total} results")
        if total and not items:
            return self._err("mmr reported results but no row parsed — the page layout may have changed")
        return self._result(total=total, page=page, last_page=last, period=[d_from.isoformat(), d_to.isoformat()],
                            period_inclusive=True, kind=kind, items=items, source_url="https://mmr.reestri.gov.ge/",
                            note="the debtor/creditor of each filing is on its detail record (get_pledge(app_id) "
                                 "works only for registered rights, not for every application)")

    def get_pledge(self, app_id: int, max_chars: int = 6000) -> dict:
        """Pledge/leasing record: dates, term, creditor, owner, pledged items, documents, scans."""
        try:
            aid = int(app_id)
        except (TypeError, ValueError):
            return self._err(f"app_id must be a number, got {app_id!r}")
        if aid <= 0:
            return self._err(f"app_id must be positive, got {app_id!r}")
        html = self._fetch(f"{self.BASE}?c=mortgage&m=show_lien_details&app_id={aid}")
        if html.startswith("ERROR"):
            return self._err(html)
        if "უფლების რეგისტრაციის თარიღი" not in html:
            return self._err(f"no pledge/leasing record with app_id {aid} (the site returned an empty template)")
        body = re.sub(r"<script.*?</script>", "", html, flags=re.S)
        text = "\n".join(l.strip() for l in _html_to_text(body).split("\n")
                         if l.strip() and l.strip() != "&nbsp;")
        text = re.sub(r"^.*?გვერდის განახლება\n", "", text, flags=re.S)
        scans = sorted(set(_html.unescape(u) for u in re.findall(
            r'(https://mmr\.reestri\.gov\.ge/_dea/main\.php\?c=mortgage&(?:amp;)?m=get_lien_scandoc_by_id[^"\']+)', html)))
        site_cut = "see_lien_details(" in html or "სრულად ნახვა" in html
        notes = []
        if site_cut:
            notes.append("the site shortens the pledged-item description ('...'); the full text is not available "
                         "anonymously — read the scans or order an extract")
        if "ptitle" not in html:
            notes.append("old record without party/item tables")
        return self._result(found=True, app_id=aid, text=text[:max_chars], truncated=len(text) > max_chars,
                            item_text_truncated_by_site=site_cut, scans=scans[:20],
                            source_url=f"{self.BASE}?c=mortgage&m=show_lien_details&app_id={aid}",
                            **({"note": "; ".join(notes)} if notes else {}))


# ══════════════════════════════════════════════════════════════
#  Lawyers (Georgian Bar Association) and notaries
# ══════════════════════════════════════════════════════════════

class LawyerRegistryAPI(_RegistryBase):
    """Georgian Bar Association — unified list of members (is a lawyer registered?)."""

    PAGE = "https://gba.ge/ka/ადვოკატები-რეესტრი/წევრთა-ერთიანი-სია"
    # Snapshot URL used only when the live hash cannot be read from PAGE (flagged in results).
    KNOWN_JSON = "https://gba.ge/ajax/employers/ka-6afef47515c7e.json"
    BODY = "საქართველოს ადვოკატთა ასოციაცია — წევრთა ერთიანი სია"
    TTL = 6 * 3600

    def __init__(self, rate_limit: float = 0.3):
        super().__init__(rate_limit)
        self._rows = None
        self._loaded_at = 0.0
        self._source = ""

    def _load(self) -> list:
        if self._rows is not None and time.time() - self._loaded_at < self.TTL:
            return self._rows
        page = self._fetch(urllib.parse.quote(self.PAGE, safe=":/"))
        live = []
        for u in re.findall(r"""['"]([^'"]*ajax/employers/[^'"]+\.json)['"]""",
                            page if page and not page.startswith("ERROR") else ""):
            u = urllib.parse.urljoin("https://gba.ge/", u)
            if u not in live:
                live.append(u)
        for u in live + ([self.KNOWN_JSON] if self.KNOWN_JSON not in live else []):
            raw = self._fetch(u)
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict):
                data = data.get("data") or []
            if isinstance(data, list) and data:
                self._rows, self._loaded_at = data, time.time()
                self._source = "live" if u in live else "fallback_snapshot"
                self._source_url = u
                return data
        self._rows, self._loaded_at, self._source = [], time.time(), ""
        return []

    def search(self, query: str, limit: int = 20) -> dict:
        """
        Find a lawyer by name (any word order, partial) or by list number (e.g. "0001").
        Returns name, list number and specializations. Suspension/disbarment is NOT shown —
        check bar_ethics_search for disciplinary decisions. Name hits are match="name_only".
        """
        q = (query or "").strip()
        if not q:
            return self._err("give a name or a list number")
        rows = self._load()
        if not rows:
            return self._err("gba.ge members list unavailable")
        words = [w.lower() for w in q.split()]
        hits = []
        for r in rows:
            cells = [_html_to_text(str(c)).replace("\n", " ").strip() for c in r]
            name = cells[0] if cells else ""
            number = cells[1] if len(cells) > 1 else ""
            by_number = q.isdigit() and number.lstrip("0") == q.lstrip("0")
            if by_number or (not q.isdigit() and all(w in name.lower() for w in words)):
                hits.append({"name": name, "list_number": number,
                             "specialization": cells[2] if len(cells) > 2 else "",
                             "additional_specialization": cells[3] if len(cells) > 3 else "",
                             "match": "id_confirmed" if by_number else "name_only"})
        out = dict(total_members=len(rows), total=len(hits), items=hits[:max(1, limit)],
                   complete=len(hits) <= max(1, limit), data_source=self._source,
                   source_url=self.PAGE,
                   note="the list does not show suspension or disbarment — see bar_ethics_search")
        if self._source == "fallback_snapshot":
            out["note"] = ("STALE DATA: the live members list could not be located on gba.ge, so a stored "
                           "snapshot file was used — recent admissions/removals may be missing; "
                           + out["note"])
        return self._result(name_search=not q.isdigit(), **out)


class LawBureauRegistryAPI(_CachedRegistry):
    """
    Georgian Bar Association — register of law bureaus (ბიუროების რეესტრი, ~430 entries).

    Use it to check that a law firm / law office ("ბიურო") exists and to get its published
    address, phone and website. IMPORTANT: this is a bureau (organisation) list — being in it
    does NOT mean a given person is a practising lawyer (use LawyerRegistryAPI for members) and
    suspension / disbarment is not shown (see bar_ethics_search). Names of bureaus can contain
    a lawyer's own name, so every item carries match="name_only". Address/phone are the
    bureau's office contacts as published by the Association.
    """

    PAGE = "https://gba.ge/ka/ადვოკატები-რეესტრი/ბიუროების-რეესტრი"
    BODY = "საქართველოს ადვოკატთა ასოციაცია — ბიუროების რეესტრი"
    HEADER_KEY = "ბიუროს სახელწოდება"

    def _fetch_rows(self):
        raw = self._fetch(urllib.parse.quote(self.PAGE, safe=":/"))
        if not raw or raw.startswith("ERROR"):
            return None, f"gba.ge bureau register unavailable: {str(raw)[:200]}"
        i = raw.find("var data = ")
        if i < 0:
            return None, "gba.ge page has no 'var data = ' register literal (structure changed?)"
        try:
            data, _ = json.JSONDecoder().raw_decode(raw[i + len("var data = "):])
        except json.JSONDecodeError as e:
            return None, f"gba.ge register literal is not valid JSON ({e})"
        if (not isinstance(data, list) or len(data) < 2 or not isinstance(data[0], list)
                or self.HEADER_KEY not in str(data[0][0])):
            return None, "gba.ge register literal has an unexpected shape (header row missing)"
        rows = [r for r in data[1:] if isinstance(r, list) and r]
        if len(rows) != len(data) - 1:
            return None, "gba.ge register contains malformed rows"
        return {"header": data[0], "rows": rows}, None

    def search(self, query: str = "", limit: int = 20, list_all: bool = False) -> dict:
        """
        Find law bureaus by name (case-insensitive, all words must appear, any order).
        An empty query is an error unless list_all=True (then the first `limit` bureaus are
        returned; `total` is the full register size). Items: name, address, phone, website.
        """
        bad = _check_limit(limit)
        if bad:
            return self._err(bad)
        q = (query or "").strip()
        if not q and not list_all:
            return self._err("give a bureau name (or pass list_all=True to list the register)")
        data, err = self._cached("rows", self._fetch_rows)
        if err:
            return self._err(err)

        def cell(r, i):
            return str(r[i]).strip() if i < len(r) and r[i] is not None else ""

        hits = [r for r in data["rows"] if not q or _name_hit(cell(r, 0), q)]
        items = [{"name": cell(r, 0), "address": cell(r, 1), "phone": cell(r, 2),
                  "website": cell(r, 3), "match": "name_only"} for r in hits[:limit]]
        return self._result(
            total=len(hits), register_size=len(data["rows"]), items=items,
            complete=len(hits) <= limit, source_url=self.PAGE,
            note="register of law BUREAUS, not of lawyers: membership here is not lawyer status "
                 "and suspension is not shown — check registry_lawyer_search / bar_ethics_search")


class NotaryAPI(_RegistryBase):
    """Notary bureaus directory (my.gov.ge service 205, data of the Notary Chamber)."""

    BASE = "https://api.my.gov.ge/api/NotaryBureaus"
    BODY = "სანოტარო ბიუროები (my.gov.ge / საქართველოს ნოტარიუსთა პალატა)"
    HEADERS = {"Content-Language": "ka-ge", "DeviceTypeId": "1"}
    FIELDS = ("fullName", "regionName", "cityDistrictName", "mobileNumber", "email")
    PER_PAGE = 20
    ALL_OFFSET = 1000      # one request returns every bureau of a region (~160 max)

    def _get_json(self, path: str):
        raw = self._fetch(f"{self.BASE}/{path}", headers={**self.HEADERS, "Accept": "application/json"})
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"error": raw[:200]}

    def regions(self) -> list:
        data = self._get_json("GetRegions")
        return data if isinstance(data, list) else (data.get("data") or [] if isinstance(data, dict) else [])

    @staticmethod
    def _pick(options: list, wanted: str, what: str) -> tuple[Optional[dict], str]:
        """Exact name first, then a unique substring match; ambiguity is an error with candidates."""
        w = " ".join((wanted or "").split())
        exact = [o for o in options if str(o.get("name", "")).strip() == w]
        if exact:
            return exact[0], ""
        subs = [o for o in options if w and w in str(o.get("name", ""))]
        if len(subs) == 1:
            return subs[0], ""
        names = [o.get("name") for o in (subs or options)]
        return None, (f"{what} '{wanted}' is ambiguous — candidates: {names}" if subs
                      else f"{what} '{wanted}' not found; available: {names}")

    def search(self, region: str = "თბილისი", district: str = "", name: str = "", page: int = 1) -> dict:
        """
        Notary bureaus in a region (თბილისი / აჭარა / რაიონები, or "" = all three), optionally in
        one city district (exact name; ambiguous fragments return the candidates) and filtered by
        notary name (all words, any order). Every bureau of the region is loaded and paged
        locally (PER_PAGE). Items: fullName, regionName, cityDistrictName, mobileNumber, email
        (the directory no longer publishes office addresses or landlines).
        """
        bad = _check_page(page)
        if bad:
            return self._err(bad)
        regs = self.regions()
        if not regs:
            return self._err("notary directory unavailable (GetRegions failed)")
        if (region or "").strip() in ("", "all", "ყველა"):
            chosen = regs
            if district:
                return self._err("a district filter needs a region")
        else:
            reg, msg = self._pick(regs, region, "region")
            if not reg:
                return self._err(msg)
            chosen = [reg]
        district_id = None
        if district:
            ds = self._get_json(f"GetCityAndDistricts?regionId={chosen[0]['id']}")
            ds = ds if isinstance(ds, list) else (ds.get("data") or [] if isinstance(ds, dict) else [])
            d, msg = self._pick(ds, district, "district")
            if not d:
                return self._err(msg)
            district_id = d.get("id")
        rows = []
        for reg in chosen:
            res = self._post_json(f"{self.BASE}/GetNotaryBureaus",
                                  {"regionId": reg["id"], "cityDistrictId": district_id,
                                   "page": 1, "offset": self.ALL_OFFSET}, headers=self.HEADERS)
            if "error" in res:
                return self._err(res["error"])
            data = res.get("data") or []
            declared = res.get("totalItemCount")
            if isinstance(declared, int) and declared != len(data):
                return self._err(f"notary directory returned {len(data)} of {declared} bureaus for "
                                 f"{reg.get('name')} — incomplete load")
            rows += [{k: n.get(k) for k in self.FIELDS if n.get(k)} for n in data]
        q = (name or "").strip()
        hits = [r for r in rows if not q or _name_hit(r.get("fullName", ""), q)]
        for h in hits:
            if q:
                h["match"] = "name_only"
        last = max(1, math.ceil(len(hits) / self.PER_PAGE))
        if page > last:
            return self._err(f"page {page} is beyond the last page ({last}) for {len(hits)} bureaus")
        return self._result(name_search=bool(q),
                            region=", ".join(r.get("name", "") for r in chosen), district=district or None,
                            total=len(hits), page=page, last_page=last, complete=True,
                            items=hits[(page - 1) * self.PER_PAGE: page * self.PER_PAGE],
                            source_url="https://www.my.gov.ge/ka-ge/services/6/service/205",
                            note="the directory publishes name, district, mobile number and e-mail only")


# ══════════════════════════════════════════════════════════════
#  Public procurement supplier lists
# ══════════════════════════════════════════════════════════════

class ProcurementListsAPI(_RegistryBase):
    """procurement.gov.ge black list (banned), white list (reliable) and warned suppliers."""

    BASE = "https://procurement.gov.ge"
    BODY = "სახელმწიფო შესყიდვების სააგენტო — მიმწოდებელთა სიები"
    LISTS = {"black": 4, "white": 3, "warned": 5}
    TTL = 3600

    def __init__(self, rate_limit: float = 0.3):
        super().__init__(rate_limit)
        self._scans = {}       # list_type → (time, items, total_pages)

    @staticmethod
    def _total_pages(html: str) -> Optional[int]:
        pager = re.search(r'<ul class="pagination">(.*?)</ul>', html, re.S)
        if not pager:
            return None
        nums = [int(n) for n in re.findall(r"[?&]page=(\d+)", pager.group(1))]
        cur = re.search(r'page-item active"><a class="page-link">(\d+)<', pager.group(1))
        if cur:
            nums.append(int(cur.group(1)))
        return max(nums) if nums else None

    SERVER_MAX_PAGES = 20      # server-side search: at most 20 result pages (100 entries) per call
    NO_HITS = "ვერ მოიძებნა"   # the site's own "nothing found" text

    def _page(self, cat: int, page: int, q: str = "") -> tuple[Optional[list], Optional[int], str]:
        url = f"{self.BASE}/ka/News/List?page={page}&category={cat}"
        if q:
            url += "&" + urllib.parse.urlencode({"q": q})
        html = self._fetch(url)
        if html.startswith("ERROR"):
            return None, None, html
        if q and self.NO_HITS in html and "/ka/n/" not in html:
            return [], 0, ""
        items = []
        for href, title, dt in re.findall(r'<a href="(/ka/n/[^"]+)">(.*?)</a>\s*<span class="DateBox">\s*'
                                          r'([^<]*?)\s*</span>', html, re.S):
            title = _html_to_text(title).replace("\n", " ").strip()
            code = re.search(r"(?<!\d)(\d{11}|\d{9})(?!\d)", title)
            items.append({"title": title, "id_code": code.group(1) if code else "",
                          "date": dt.strip(), "url": self.BASE + href})
        tp = self._total_pages(html)
        if tp is None and items:
            tp = 1
        if not items:
            return None, tp, "procurement.gov.ge list page had no entries (layout change?)"
        if q:
            cur = re.search(r'page-item active"><a class="page-link">(\d+)<', html)
            if cur and int(cur.group(1)) != page:     # past the end: the site re-serves the last page
                return [], tp, ""
        return items, tp, ""

    def list_entries(self, list_type: str = "black", page: int = 1) -> dict:
        """One page of a supplier list, newest first: [{title, id_code, date, url}] + total_pages."""
        lt = (list_type or "").strip().lower()
        cat = self.LISTS.get(lt)
        if not cat:
            return self._err(f"list_type must be one of {list(self.LISTS)}, got '{list_type}'")
        bad = _check_page(page)
        if bad:
            return self._err(bad)
        if page > 1:
            first, tp, msg = self._page(cat, 1)
            if msg:
                return self._err(msg)
            if tp and page > tp:
                return self._err(f"page {page} is beyond the last page ({tp}) of the {lt} list")
        items, tp, msg = self._page(cat, page)
        if msg:
            return self._err(msg)
        return self._result(list_type=lt, page=page, total_pages=tp, items=items,
                            source_url=f"{self.BASE}/ka/News/List?category={cat}")

    def _scan(self, lt: str, max_pages: int) -> tuple[list, int, int, str]:
        hit = self._scans.get(lt)
        if hit and time.time() - hit[0] < self.TTL:
            return hit[1], hit[2], hit[2], ""
        cat = self.LISTS[lt]
        items, tp, msg = self._page(cat, 1)
        if msg:
            return [], 0, 0, msg
        tp = tp or 1
        scanned, seen = 1, {i["url"] for i in items}
        limit = tp if not max_pages else min(tp, max_pages)
        for p in range(2, limit + 1):
            page_items, _, msg = self._page(cat, p)
            if msg:
                return items, scanned, tp, f"page {p}: {msg}"
            scanned = p
            for i in page_items:
                if i["url"] not in seen:
                    seen.add(i["url"])
                    items.append(i)
        if scanned == tp:
            self._scans[lt] = (time.time(), items, tp)
        return items, scanned, tp, ""

    def _server_search(self, lt: str, q: str, max_pages: int):
        """The site's own text search (``q``, titles AND bodies, substring). → (result kwargs) or
        None when the request failed or the site evidently ignored q (then the caller scans)."""
        cat = self.LISTS[lt]
        items, tp, msg = self._page(cat, 1, q)
        if msg or items is None:
            return None
        if not items:                                   # the site's explicit "nothing found"
            return {"hits": [], "scanned": 1, "tp": 0, "complete": True, "msg": ""}
        low = q.lower()
        if not any(low in i["title"].lower() or q in i["id_code"] for i in items):
            _, tp_all, msg_all = self._page(cat, 1)
            if msg_all or tp_all == tp:                 # same pager as the unfiltered list → q ignored
                return None
        limit = min(tp or 1, self.SERVER_MAX_PAGES, max_pages or self.SERVER_MAX_PAGES)
        seen, hits, scanned, err = set(), [], 1, ""
        page_items = items
        for p in range(1, limit + 1):
            if p > 1:
                page_items, _, err = self._page(cat, p, q)
                if err:
                    err = f"page {p}: {err}"
                    break
                scanned = p
                if not page_items:
                    break
            for i in page_items:
                if i["url"] not in seen:
                    seen.add(i["url"])
                    hits.append(i)
        return {"hits": hits, "scanned": scanned, "tp": tp or 1, "complete": scanned >= (tp or 1) and not err,
                "msg": err}

    def search(self, query: str, list_type: str = "black", max_pages: int = 0) -> dict:
        """
        Search a supplier list for an identification code or a company name. A query of 3+
        characters uses the site's own server-side search (``q``: substring of titles AND entry
        texts — one request per 5 hits, at most 20 pages); ``search_mode: "server"``. An empty
        answer to it is a real "not on this list". Shorter queries — or a q request that failed or
        was evidently ignored by the site — fall back to scanning every page (~80 requests for the
        black list, cached for an hour; ``search_mode: "scan"``). max_pages > 0 limits either mode
        (then `complete` is false unless the result is shorter). Hits carry ``matched_in`` (title /
        text) and ``match`` (id_confirmed when the query is the entry's 9/11-digit code).
        """
        q = (query or "").strip()
        if not q:
            return self._err("give an identification code or a company name")
        lt = (list_type or "").strip().lower()
        if lt not in self.LISTS:
            return self._err(f"list_type must be one of {list(self.LISTS)}, got '{list_type}'")
        try:
            mp = int(max_pages or 0)
        except (TypeError, ValueError):
            return self._err(f"max_pages must be an integer, got {max_pages!r}")
        if mp < 0:
            return self._err("max_pages must be >= 0 (0 = all pages)")
        server = self._server_search(lt, q, mp) if len(q) >= 3 else None
        if server is not None:
            mode, hits, scanned, tp, msg = "server", server["hits"], server["scanned"], server["tp"], server["msg"]
            complete, entries = server["complete"], len(server["hits"])
        else:
            items, scanned, tp, msg = self._scan(lt, mp)
            if msg and not items:
                return self._err(msg)
            mode, entries = "scan", len(items)
            hits = [i for i in items if q in i["id_code"] or q.lower() in i["title"].lower()]
            complete = scanned == tp and not msg
        code_q = bool(re.fullmatch(r"\d{9}|\d{11}", q))
        hits = [dict(i, matched_in=("title" if (q in i["id_code"] or q.lower() in i["title"].lower()) else "text"),
                     match=("id_confirmed" if code_q and i["id_code"] == q else "name_only")) for i in hits]
        if complete:
            note = ("not on this list" if not hits else "open 'url' for the procuring body, tender and legal basis")
            if mode == "server" and any(h["matched_in"] == "text" for h in hits):
                note += ("; hits with matched_in='text' contain the query only in the entry text (e.g. as the "
                         "procuring body's code) — they are not necessarily about that supplier")
        else:
            note = (f"INCOMPLETE: scanned {scanned} of {tp} pages" + (f" ({msg})" if msg else "")
                    + " — not found here is NOT proof that the supplier is not listed"
                    + (" (refine the query)" if mode == "server" else ""))
        return self._result(list_type=lt, query=q, total=len(hits), pages_scanned=scanned, total_pages=tp,
                            entries_scanned=entries, complete=complete, items=hits, note=note,
                            search_mode=mode, name_search=not code_q,
                            source_url=f"{self.BASE}/ka/News/List?category={self.LISTS[lt]}")

    def get_entry(self, url: str) -> dict:
        """Text of one list entry (procuring entity, tender number, legal basis, dates)."""
        if not str(url or "").startswith(self.BASE + "/ka/n/"):
            return self._err("url must be a procurement.gov.ge list entry (/ka/n/...)")
        html = self._fetch(url)
        if html.startswith("ERROR"):
            return self._err(f"could not open the entry: {html[7:200].split(' — <')[0].strip()}")
        title = re.search(r'CMSBreadCrumbsCurrentItem">(.*?)</span>', html, re.S)
        dt = re.search(r'<div class="Date">([^<]*)</div>', html)
        body = re.search(r'<div class="NewsBody">(.*?)<div class="(?:Clearer|Footer|LeftSide)', html, re.S)
        if not body:
            return self._err("entry text not found — open the url")
        text = _html_to_text(body.group(1))
        return self._result(url=url, title=_html_to_text(title.group(1)).strip() if title else "",
                            date=dt.group(1).strip() if dt else "",
                            text="\n".join(l.strip() for l in text.split("\n") if l.strip())[:6000])


# ══════════════════════════════════════════════════════════════
#  companyinfo.ge (Transparency International Georgia) — company & people graph
# ══════════════════════════════════════════════════════════════

def _pn(value) -> str:
    """Personal number as published (full, so it can be cross-checked in other registries)."""
    return str(value or "").strip()


def _ci_date(value) -> str:
    if isinstance(value, dict):
        value = value.get("date", "")
    return str(value or "")[:10]


def _en_date(value) -> str:
    """'November 10, 2026' → '2026-11-10' ('' if unparseable)."""
    try:
        return datetime.strptime(str(value or "").strip(), "%B %d, %Y").date().isoformat()
    except ValueError:
        return ""


_UPLOAD_KEYS = {"document_link", "documentLink", "documentlink"}


def _scrub(obj):
    """Drop robots-disallowed /uploads/ links (companyinfo.ge) from any nested structure."""
    if isinstance(obj, dict):
        return {k: _scrub(v) for k, v in obj.items()
                if k not in _UPLOAD_KEYS and not (isinstance(v, str) and "/uploads/" in v)}
    if isinstance(obj, list):
        return [_scrub(v) for v in obj if not (isinstance(v, str) and "/uploads/" in v)]
    return obj


def _ci_pdf_url(value) -> str:
    """Resolve a reportal/report PDF path against companyinfo.ge (empty when absent)."""
    url = str(value or "").strip()
    if not url:
        return ""
    if url.startswith("//"):
        return "https:" + url
    if not urllib.parse.urlsplit(url).scheme:
        return "https://companyinfo.ge" + (url if url.startswith("/") else "/" + url)
    return url


def _ci_truth(value):
    """Boolean view of a site flag that may be a bool/0/1/'0'/'1'; None when unrecognized."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    s = str(value).strip().lower()
    if s in ("1", "true", "yes"):
        return True
    if s in ("0", "false", "no", ""):
        return False
    return None


def _ci_int(value, label: str, lo: int = 0, hi: Optional[int] = None) -> tuple[Optional[int], str]:
    """Strict integer argument validation -> (int, '') or (None, error message)."""
    if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
        return None, f"{label} must be an integer, got {value!r}"
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None, f"{label} must be an integer, got {value!r}"
    if n < lo:
        return None, f"{label} must be >= {lo}, got {value!r}"
    if hi is not None and n > hi:
        return None, f"{label} must be between {lo} and {hi}, got {value!r}"
    return n, ""


def _ci_id_list(value, label: str) -> tuple[list, str]:
    """Positive numeric ids from a scalar, comma string or list -> ([ints], '') or ([], error)."""
    if value is None or value == "":
        return [], ""
    raw = value if isinstance(value, (list, tuple, set)) else [value]
    flat = []
    for item in raw:
        if isinstance(item, (list, tuple, set)):
            flat.extend(item)
        elif isinstance(item, str) and "," in item:
            flat.extend(item.split(","))
        else:
            flat.append(item)
    out = []
    for item in flat:
        if isinstance(item, bool):
            return [], f"{label} must contain positive numeric ids, got {item!r}"
        s = str(item).strip()
        if not re.fullmatch(r"[0-9]+", s) or int(s) <= 0:
            return [], f"{label} must contain positive numeric ids, got {item!r}"
        n = int(s)
        if n not in out:
            out.append(n)
    return out, ""


class CompanyInfoAPI(_RegistryBase):
    """
    companyinfo.ge — Transparency International Georgia's monthly mirror of the NAPR business
    registry, joined with sanctions, procurement black/warning lists, asset declarations,
    financial reports (reportal), mining licences and construction permits. Also wraps the
    site's connections graph (/relationship-graph, /graph-card-flags), entity typeahead
    (/company/{q}, /person/{q}), metadata/country lists, advanced filter-only company search,
    people-search filters and the compact /company-info and /person-info cards.

    Profile pages on www.companyinfo.ge are client-rendered shells (all profile data comes from
    the XHR API endpoints below). Its robots.txt disallows individual-entrepreneur pages and
    /uploads/ (registry PDFs), so individual entrepreneurs are excluded and /uploads/ document
    links are never returned; report PDFs under /reportal/ are allowed. Only anonymous read
    endpoints are wrapped (the reCAPTCHA report/update POST endpoints and the static DBS bulk
    downloads are not).
    """

    BASE = "https://api.companyinfo.ge/api"
    BODY = "companyinfo.ge (საერთაშორისო გამჭვირვალობა — საქართველო; NAPR-ის ყოველთვიური ასლი)"
    _EXCLUDED_IDS = {904548, 944894, 259504}  # listed in companyinfo.ge robots.txt
    _FLAGS = ("sanctionPersons", "indirectSanctionPersons", "procurementBlacklist", "procurementWarningList",
              "dataDeclarations", "officialAffiliationPersons", "privatization", "directPrivatization",
              "miningLicenses", "constructionPermits", "financialReports", "beneficiaries",
              "manufacturedInGeorgia", "businessRegistry")
    # Friendly status aliases; the site accepts 23 exact Georgian status texts and any other
    # non-empty status value is passed through unchanged (advanced-search filter).
    STATUSES = {"registered": "რეგისტრირებულია", "liquidated": "ლიკვიდირებულია", "active": "აქტიური"}
    _GRAPH_NODE_KEYS = ("id", "label", "idCode", "group", "legalForm", "status",
                        "hasPrivatization", "hasDirectPrivatization")

    def __init__(self, rate_limit: float = 1.1):
        super().__init__(rate_limit)

    def _api(self, path: str, params: Optional[dict] = None):
        url = f"{self.BASE}/{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
        raw = self._fetch(url, headers={"Accept": "application/json"})
        if raw.startswith("ERROR"):
            return {"error": raw}
        if not raw.strip():
            return {"empty": True}
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"error": "Invalid JSON from companyinfo.ge"}

    def _flags(self, row: dict) -> list:
        out = []
        for f in self._FLAGS:
            v = row.get(f)
            if (v is True or (isinstance(v, (list, dict)) and bool(v))
                    or (isinstance(v, (int, float)) and not isinstance(v, bool) and v != 0)):
                out.append(f)
        return out

    def search_companies(self, name: str = "", id_code: str = "", status: str = "", page: int = 1,
                         address: str = "", email: str = "", legal_form: str = "",
                         registered_after: str = "", registered_before: str = "") -> dict:
        """
        Advanced company search — any combination of filters works (no name or ID code needed):
        name (substring), id_code (9-digit legal-entity code), address, email, status (any
        Georgian company-status text such as 'აქტიური' or 'რეორგანიზებულია'; friendly aliases
        registered/liquidated/active map to Georgian), legal_form ('1'..'10' — the site's
        numeric form codes), registered_after / registered_before (YYYY-MM-DD). Returns id,
        name, address, form, registration date and linked-dataset flags.
        """
        bad = _check_page(page)
        if bad:
            return self._err(bad)
        params = {"page": page}
        if id_code not in (None, ""):
            code, kind = _ident(id_code)
            if not code:
                return self._err(kind)
            if kind != "legal_entity":
                return self._err(f"id_code must be a 9-digit legal-entity code, got '{id_code}'")
            params["idCode"] = code
        if (name or "").strip():
            params["name"] = " ".join(name.split())
        if (address or "").strip():
            params["address"] = " ".join(address.split())
        if (email or "").strip():
            params["email"] = email.strip()
        if legal_form not in (None, ""):
            lf = str(legal_form).strip()
            if not re.fullmatch(r"(?:[1-9]|10)", lf):
                return self._err(f"legal_form must be a numeric code 1..10 (site legal-form list), "
                                 f"got '{legal_form}'")
            params["legalForm"] = lf
        if (status or "").strip():
            st = " ".join(str(status).split())
            params["status"] = self.STATUSES.get(st.lower(), st)
        for key, value in (("registered_after", registered_after), ("registered_before", registered_before)):
            if value not in (None, ""):
                ymd = str(value).strip()
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", ymd):
                    return self._err(f"{key} must be YYYY-MM-DD, got '{value}'")
                try:
                    datetime.strptime(ymd, "%Y-%m-%d")
                except ValueError:
                    return self._err(f"{key} must be a real date (YYYY-MM-DD), got '{value}'")
                params[key] = ymd
        if len(params) <= 1:
            return self._err("give at least one filter: name, id_code, status, address, email, legal_form, "
                             "registered_after, registered_before")
        res = self._api("corporations/search", params)
        if "error" in res:
            return self._err(res["error"])
        rows = res.get("items") or []
        best = {}
        skipped = 0
        for r in rows:
            code = (r.get("idCode") or "").strip()
            if r.get("legalForm") == "1" or r.get("id") in self._EXCLUDED_IDS:
                skipped += 1
                continue
            k = code or f"id:{r.get('id')}"
            # junk duplicate rows (e.g. "\xa0204378869" with no registration date): keep the real one
            if k not in best or (not best[k].get("registrationDate") and r.get("registrationDate")):
                best[k] = r
        dups = len(rows) - skipped - len(best)
        items = [{"company_id": r.get("id"), "id_code": (r.get("idCode") or "").strip(), "name": r.get("name"),
                  "address": r.get("address"), "legal_form": r.get("legalForm"),
                  "registered": _ci_date(r.get("registrationDate")), "flags": self._flags(r)}
                 for r in best.values()]
        filters = {k: v for k, v in params.items() if k != "page"}
        return self._result(total=res.get("totalItems"), page=res.get("currentPage"), per_page=res.get("itemPerPage"),
                            items=items, returned=len(items), excluded_individual_entrepreneurs=skipped,
                            duplicates_removed=dups, status_filter=params.get("status"), filters=filters,
                            source_url="https://www.companyinfo.ge/ka",
                            note="'total' is the site's count and includes excluded individual entrepreneurs and "
                                 "duplicate rows; filters echoes the query sent to the site; flags show linked "
                                 "datasets — open with companyinfo_company")

    def company(self, id_code: str = "", company_id: int = 0, history_limit: int = 40) -> dict:
        """
        Full company card: status, legal form, address, email, current directors/partners with roles
        and shares, role history (newest first: up to history_limit CURRENT and up to history_limit
        FORMER distinct person+role entries, with totals, nationality and per-row linked-dataset
        flags), owned companies, business registry data (size, NACE activity), beneficiaries,
        manufactured-in-Georgia list, privatization counts and lists, sanctions, procurement
        black/warning list, asset declarations of linked officials, mining licences, construction
        permits, financial reports (with reportal PDF links).
        """
        try:
            cid, limit = int(company_id or 0), int(history_limit)
        except (TypeError, ValueError):
            return self._err("company_id and history_limit must be integers")
        if limit < 0:
            return self._err("history_limit must be >= 0")
        if not cid:
            code, kind = _ident(id_code)
            if not code:
                return self._err(kind)
            got = self._api(f"getcorporation/{code}")
            if isinstance(got, dict) and "error" in got:
                return self._err(got["error"])
            try:
                cid = int(got)
            except (TypeError, ValueError):
                return self._result(found=False, id_code=code,
                                    note="companyinfo.ge has no company with this code (or it is an individual "
                                         "entrepreneur, which is excluded) — try registry_company_search")
        if cid in self._EXCLUDED_IDS:
            return self._err("this record is excluded by companyinfo.ge robots.txt")
        c = self._api(f"corporations/{cid}")
        if "error" in c:
            return self._err(c["error"])
        corp = c.get("corporation")
        if not corp:
            return self._result(found=False, company_id=cid, note="companyinfo.ge has no company with this id")
        if c.get("legalForm") == "1":
            return self._err("individual entrepreneurs are excluded (companyinfo.ge robots.txt) — "
                             "use geostat_company or registry_company_search")
        info = self._api(f"company-info/{cid}")
        if not isinstance(info, dict) or "error" in info:
            info = {}
        current = [{"person_id": p.get("personId"), "name": (p.get("personName") or "").lstrip(": ").strip(),
                    "id_number": _pn(p.get("personIdNumber")), "nationality": p.get("personNationality"),
                    "role": p.get("personRole"), "share": p.get("personShare")}
                   for p in info.get("persons") or [] if isinstance(p, dict)]
        aff = c.get("corporationAffiliations") or []
        seen, cur_rows, former_rows = set(), [], []
        for a in aff:                       # upstream order is newest first
            role = " ".join(str(a.get("role") or "").split())
            k = (a.get("personId"), role, bool(a.get("exPerson")))
            if k in seen:
                continue
            seen.add(k)
            row = {"person_id": a.get("personId"), "name": (a.get("personName") or "").lstrip(": ").strip(),
                   "id_number": _pn(a.get("personIdNumber")), "person_nationality": a.get("personNationality"),
                   "role": role, "share": a.get("share"), "date": _en_date(a.get("date")) or a.get("date"),
                   "former": bool(a.get("exPerson")), "registry_application": a.get("registration_number"),
                   "data_declarations": bool(a.get("dataDeclarations")),
                   "sanction_persons": bool(a.get("sanctionPersons")),
                   "indirect_sanction_persons": bool(a.get("indirectSanctionPersons"))}
            (former_rows if row["former"] else cur_rows).append(row)
        history = cur_rows[:limit] + former_rows[:limit]
        history.sort(key=lambda r: str(r["date"] or ""), reverse=True)
        owned = self._api(f"corporation-person-info/{cid}")
        owns_all = owned.get("ownership") if isinstance(owned, dict) else None
        owns = owns_all[:limit] if isinstance(owns_all, list) else owns_all
        reports = [{"year": r.get("year"), "categories": r.get("categories"),
                    "files": [{"period": f.get("period"), "kind": f.get("kind"), "language": f.get("language"),
                               "submittedAt": f.get("submittedAt"), "file_id": f.get("fileId"),
                               "pdf_url": _ci_pdf_url(f.get("pdfUrl"))}
                              for f in r.get("files") or [] if isinstance(f, dict)]}
                   for r in c.get("financialReports") or [] if isinstance(r, dict)]
        out = dict(
            found=True, company_id=cid, id_code=corp.get("idCode"), name=corp.get("name"),
            legal_form=c.get("legalFormKa"), status=c.get("status"),
            registered=_ci_date(corp.get("registrationDate")), address=corp.get("address"),
            email=corp.get("email"), data_as_of=_ci_date(corp.get("updateDate")),
            current_persons=current, role_history=history,
            role_history_total=len(aff), role_history_current_distinct=len(cur_rows),
            role_history_former_distinct=len(former_rows),
            role_history_truncated=len(cur_rows) > limit or len(former_rows) > limit,
            shareholders=c.get("shareHolders"),
            owns=owns, owns_total=(len(owns_all) if isinstance(owns_all, list) else None),
            owns_truncated=(isinstance(owns_all, list) and len(owns_all) > limit),
            reorganisations=info.get("reorganisations"),
            business_registry=c.get("businessRegistry"),
            beneficiaries=c.get("beneficiaries") or [],
            manufactured_in_georgia=c.get("manufacturedInGeorgia") or [],
            privatization_count=info.get("privatization"),
            direct_privatization_count=info.get("directPrivatization"),
            sanctions=c.get("sanctionPersons") or [], indirect_sanctions=c.get("indirectSanctionPersons") or [],
            procurement_blacklist=c.get("procurementBlacklist") or [],
            procurement_warning_list=c.get("procurementWarningList") or [],
            linked_officials=c.get("officialAffiliationPersons") or [],
            asset_declarations=c.get("dataDeclarations") or [],
            mining_licenses=c.get("miningLicenses") or [], construction_permits=c.get("constructionPermits") or [],
            financial_reports=reports,
            source_url=f"https://www.companyinfo.ge/ka/corporations/{cid}",
            note="monthly mirror of the NAPR registry (see data_as_of) — confirm current directors/partners "
                 "with an official extract; role_history entries are distinct person+role pairs, newest first "
                 "(role_history_total counts the raw rows); financial report PDFs are on reportal.ge")
        info_status = info.get("companyStatus")
        if info_status and info_status != c.get("status"):
            out["company_status"] = info_status
        for key, raw in (("privatization", c.get("privatization")),
                         ("direct_privatization", c.get("directPrivatization"))):
            if raw is not None:
                out[key] = raw
        return self._result(**_scrub(out))

    def search_people(self, name: str = "", id_number: str = "", page: int = 1,
                      address: str = "", nationality: str = "") -> dict:
        """
        People registered as directors / partners / founders, by name (single word or full
        name, substring) or personal number; address and nationality are optional filters and
        any combination works (filter-only queries included). Name results can include
        namesakes: each item has match="name_only"; `candidate_identities` and `namesakes`
        describe this page only. Home address is filtered on but never returned; each item
        includes comp_count, legal_form and company_id from the site row.
        """
        bad = _check_page(page)
        if bad:
            return self._err(bad)
        params = {"page": page}
        by_id = False
        if id_number not in (None, ""):
            code, kind = _ident(id_number)
            if not code:
                return self._err(kind)
            params["idNumber"] = code
            by_id = True
        name_q = " ".join((name or "").split())
        if name_q:
            params["name"] = name_q
        if (address or "").strip():
            params["address"] = " ".join(address.split())
        if (nationality or "").strip():
            params["nationality"] = nationality.strip()
        if len(params) <= 1:
            return self._err("give at least one filter: name, id_number, address, nationality")
        res = self._api("people/search", params)
        if "error" in res:
            return self._err(res["error"])
        items = [{"person_id": r.get("id"), "name": (r.get("name") or "").lstrip(": ").strip(),
                  "id_number": _pn(r.get("idNumber") or r.get("personalIdNumber")),
                  "nationality": r.get("nationality"), "flags": self._flags(r),
                  "comp_count": r.get("compCnt"), "legal_form": r.get("legalForm"),
                  "company_id": r.get("companyId"),
                  "match": "id_confirmed" if by_id else "name_only"}
                 for r in res.get("items") or [] if isinstance(r, dict)]
        names = [i["name"] for i in items]
        namesakes = sorted({n for n in names if names.count(n) > 1})
        ids = {i["id_number"] for i in items if i["id_number"]}
        return self._result(name_search=not by_id, total=res.get("totalItems"), page=res.get("currentPage"),
                            items=items, namesakes=namesakes, candidate_identities=len(ids),
                            identity_warning_detail=("Several different people match — identify the right one by "
                                                     "personal number and roles before attributing any company, "
                                                     "debt or fact to them.") if (len(ids) > 1 or namesakes) else "",
                            source_url="https://www.companyinfo.ge/ka",
                            note="home address is filtered on but never returned; candidate_identities and "
                                 "namesakes describe this page only")

    def entity_lookup(self, query: str = "", kind: str = "company") -> dict:
        """
        Graph typeahead lookup: GET /company/{q} or /person/{q} (min 3 characters, Georgian
        URL-encoded) -> up to 10 rows. Company rows: id, name, id_code. Person rows: id, name,
        id_number, id_number_withheld (an 11-digit personal number is withheld), nationality.
        This is the autocomplete endpoint of the connections graph, not the paginated search.
        """
        k = str(kind or "").strip().lower()
        if k not in ("company", "person"):
            return self._err(f"kind must be 'company' or 'person', got '{kind}'")
        q = " ".join(str(query or "").split())
        if len(q) < 3:
            return self._err("query must be at least 3 characters (the site suppresses shorter typeahead queries)")
        data = self._api(f"{k}/{urllib.parse.quote(q, safe='')}")
        if isinstance(data, dict) and "error" in data:
            return self._err(data["error"])
        if isinstance(data, list):
            rows = data
        elif isinstance(data, dict) and not data.get("empty"):
            rows = data.get("items") if isinstance(data.get("items"), list) else []
        else:
            rows = []
        items = []
        if k == "company":
            for r in rows:
                if not isinstance(r, dict):
                    continue
                items.append({"id": r.get("id"),
                              "name": (r.get("name") or "").lstrip(": ").strip(),
                              "id_code": (r.get("idCode") or "").strip()})
        else:
            for r in rows:
                if not isinstance(r, dict):
                    continue
                digits = re.sub(r"\D", "", str(r.get("idNumber") or ""))
                withheld = len(digits) == 11
                items.append({"id": r.get("id"),
                              "name": (r.get("name") or "").lstrip(": ").strip(),
                              "id_number": "" if withheld else _pn(r.get("idNumber")),
                              "id_number_withheld": withheld,
                              "nationality": r.get("nationality")})
        items = items[:10]
        return self._result(kind=k, query=q, items=items, count=len(items),
                            source_url="https://www.companyinfo.ge/ka",
                            note="graph typeahead (up to 10 rows, minimum 3 characters) — not the paginated "
                                 "search; use search_companies / search_people for result lists"
                                 + ("; person personal numbers of 11 digits are withheld" if k == "person" else ""))

    def relationship_graph(self, company_id: int = 0, person_id: int = 0, level: int = 1,
                           max_nodes: int = 200, max_edges: int = 500) -> dict:
        """
        Connections graph around exactly one seed (company_id or person_id) at layer level 1..4.
        Returns {nodes, edges, nodes_count, edges_count, truncated, source_url}; node fields id,
        label, idCode, group, legalForm, status, hasPrivatization, hasDirectPrivatization are
        preserved, edges keep the raw is_new string plus is_new_bool. Lists are capped at
        max_nodes / max_edges (truncated flag). An upstream HTTP 500 is an error, never an
        empty graph.
        """
        cid, err = _ci_int(company_id, "company_id", 0)
        if err:
            return self._err(err)
        pid, err = _ci_int(person_id, "person_id", 0)
        if err:
            return self._err(err)
        if (cid > 0) == (pid > 0):
            return self._err("give exactly one of company_id or person_id (positive integer)")
        lvl, err = _ci_int(level, "level", 1, 4)
        if err:
            return self._err(err)
        ncap, err = _ci_int(max_nodes, "max_nodes", 1, 5000)
        if err:
            return self._err(err)
        ecap, err = _ci_int(max_edges, "max_edges", 1, 10000)
        if err:
            return self._err(err)
        kind, seed_id = ("company", cid) if cid > 0 else ("person", pid)
        params = {kind: str(seed_id), "level": lvl}
        res = self._api("relationship-graph", params)
        if isinstance(res, dict) and "error" in res:
            out = self._err(res["error"])
            if "HTTP Error 500" in str(res["error"]):
                out["note"] = ("companyinfo.ge relationship-graph answered HTTP 500 (upstream error); "
                               "this is not an empty graph — try again later")
            return out
        if not isinstance(res, dict) or "empty" in res:
            return self._err("unexpected relationship-graph response from companyinfo.ge")
        if "nodes" not in res and "edges" not in res:
            return self._err("relationship-graph response has no nodes/edges")
        raw_nodes = res.get("nodes") if isinstance(res.get("nodes"), list) else []
        raw_edges = res.get("edges") if isinstance(res.get("edges"), list) else []
        nodes = [{k: n.get(k) for k in self._GRAPH_NODE_KEYS}
                 for n in raw_nodes if isinstance(n, dict)]
        edges = [{"from": e.get("from"), "to": e.get("to"), "is_new": e.get("is_new"),
                  "is_new_bool": _ci_truth(e.get("is_new"))}
                 for e in raw_edges if isinstance(e, dict)]
        nodes_total, edges_total = len(nodes), len(edges)
        nodes, edges = nodes[:ncap], edges[:ecap]
        return self._result(nodes=nodes, edges=edges, nodes_count=len(nodes), edges_count=len(edges),
                            nodes_total=nodes_total, edges_total=edges_total,
                            truncated=len(nodes) < nodes_total or len(edges) < edges_total,
                            seed={"kind": kind, "id": seed_id}, level=lvl,
                            source_url="https://www.companyinfo.ge/ka",
                            note="companyinfo.ge connections graph (layers 1..4; level 3-4 can be large); "
                                 "edges are the site's raw relations and is_new is kept as sent")

    def graph_card_flags(self, company_ids=None, person_ids=None) -> dict:
        """
        Badge flags for graph cards in one request: GET /graph-card-flags?companyIds=a,b&
        personIds=x,y -> {companies, people, people_nationalities, source_url}. All ids must
        be positive numeric ids.
        """
        cids, err = _ci_id_list(company_ids, "company_ids")
        if err:
            return self._err(err)
        pids, err = _ci_id_list(person_ids, "person_ids")
        if err:
            return self._err(err)
        if not cids and not pids:
            return self._err("give company_ids and/or person_ids (positive numeric ids)")
        params = {}
        if cids:
            params["companyIds"] = ",".join(str(i) for i in cids)
        if pids:
            params["personIds"] = ",".join(str(i) for i in pids)
        res = self._api("graph-card-flags", params)
        if isinstance(res, dict) and "error" in res:
            return self._err(res["error"])
        if not isinstance(res, dict) or "empty" in res:
            return self._err("unexpected graph-card-flags response from companyinfo.ge")
        def _map(v) -> dict:
            return v if isinstance(v, dict) else {}
        return self._result(companies=_map(res.get("companies")), people=_map(res.get("people")),
                            people_nationalities=_map(res.get("peopleNationalities")),
                            requested={"company_ids": cids, "person_ids": pids},
                            source_url="https://www.companyinfo.ge/ka",
                            note="one request: boolean badge flags for the requested company/person graph cards")

    def metadata(self) -> dict:
        """Dataset freshness and totals: update_date, corporation_amount, person_amount, nationalities."""
        res = self._api("metadata")
        if isinstance(res, dict) and "error" in res:
            return self._err(res["error"])
        if not isinstance(res, dict) or "empty" in res:
            return self._err("unexpected metadata response from companyinfo.ge")
        def _amount(v):
            try:
                return int(str(v).strip())
            except (TypeError, ValueError):
                return v
        update_date = _ci_date(res.get("updateDate"))
        nationalities = res.get("nationalities") if isinstance(res.get("nationalities"), list) else []
        return self._result(update_date=update_date, data_as_of=update_date,
                            corporation_amount=_amount(res.get("corporationAmount")),
                            person_amount=_amount(res.get("personAmount")),
                            nationalities=nationalities,
                            source_url="https://www.companyinfo.ge/ka",
                            note="site totals as of update_date (monthly NAPR mirror; counts include all rows)")

    def countries(self) -> dict:
        """Country/nationality autocomplete list used by the people-search nationality filter."""
        res = self._api("countries")
        if isinstance(res, dict) and "error" in res:
            return self._err(res["error"])
        if isinstance(res, list):
            names = [str(c).strip() for c in res if isinstance(c, str) and str(c).strip()]
        elif isinstance(res, dict) and "empty" in res:
            names = []
        else:
            return self._err("unexpected countries response from companyinfo.ge")
        return self._result(count=len(names), countries=names,
                            source_url="https://www.companyinfo.ge/ka",
                            note="country names for the nationality filter / typeahead")

    def person_info(self, person_id: int) -> dict:
        """Compact graph-card person summary from /person-info/{id} (current companies, legal form, nationality)."""
        pid, err = _ci_int(person_id, "person_id", 1)
        if err:
            return self._err(err)
        info = self._api(f"person-info/{pid}")
        if isinstance(info, dict) and "error" in info:
            return self._err(info["error"])
        if not isinstance(info, dict) or not (info.get("personName") or info.get("personId")):
            return self._result(found=False, person_id=pid,
                                note="companyinfo.ge has no person-info card for this id")
        companies = [{"company_id": c.get("companyId"), "company": c.get("companyName"),
                      "id_code": (c.get("companyIdCode") or "").strip(), "role": c.get("personRole"),
                      "share": c.get("personShare"), "date": _en_date(c.get("date")) or c.get("date")}
                     for c in info.get("companies") or [] if isinstance(c, dict)]
        digits = re.sub(r"\D", "", str(info.get("personIdNumber") or ""))
        withheld = len(digits) == 11
        return self._result(**_scrub(dict(
            found=True, person_id=info.get("personId", pid),
            name=(info.get("personName") or "").lstrip(": ").strip(),
            id_number="" if withheld else _pn(info.get("personIdNumber")),
            id_number_withheld=withheld, nationality=info.get("personNationality"),
            person_legal_form=info.get("personLegalForm"), company_id=info.get("companyId"),
            companies=companies, companies_count=len(companies),
            source_url=f"https://www.companyinfo.ge/ka/people/{pid}",
            note="compact graph-card person summary (no home address; 11-digit personal numbers withheld)")))

    def company_info(self, company_id: int) -> dict:
        """Compact graph-card company summary from /company-info/{id}: status, persons, reorganisation and privatization counts."""
        cid, err = _ci_int(company_id, "company_id", 1)
        if err:
            return self._err(err)
        if cid in self._EXCLUDED_IDS:
            return self._err("this record is excluded by companyinfo.ge robots.txt")
        info = self._api(f"company-info/{cid}")
        if isinstance(info, dict) and "error" in info:
            return self._err(info["error"])
        if not isinstance(info, dict) or not (info.get("companyId") or info.get("companyName")):
            return self._result(found=False, company_id=cid,
                                note="companyinfo.ge has no company-info card for this id")
        persons = [{"person_id": p.get("personId"), "name": (p.get("personName") or "").lstrip(": ").strip(),
                    "id_number": _pn(p.get("personIdNumber")), "nationality": p.get("personNationality"),
                    "role": p.get("personRole"), "share": p.get("personShare")}
                   for p in info.get("persons") or [] if isinstance(p, dict)]
        return self._result(**_scrub(dict(
            found=True, company_id=info.get("companyId", cid),
            id_code=(info.get("companyIdCode") or "").strip(), name=info.get("companyName"),
            status=info.get("companyStatus"), persons=persons,
            reorganisations=info.get("reorganisations") or [],
            privatization_count=info.get("privatization"),
            direct_privatization_count=info.get("directPrivatization"),
            source_url=f"https://www.companyinfo.ge/ka/corporations/{cid}",
            note="compact graph-card company summary; use company() for role history, sanctions and reports")))

    def person(self, person_id: int) -> dict:
        """A person's business roles: companies (current and former), role, date, ownership, sanctions."""
        try:
            pid = int(person_id)
        except (TypeError, ValueError):
            return self._err(f"person_id must be a number, got {person_id!r}")
        p = self._api(f"people/{pid}")
        if "error" in p:
            if "HTTP Error 500" in p["error"]:
                return self._result(found=False, person_id=pid,
                                    note="companyinfo.ge answered HTTP 500, which is what it returns for a person_id "
                                         "that does not exist — get ids from companyinfo_people_search")
            return self._err(p["error"])
        info = p.get("person") or {}
        if not info:
            return self._result(found=False, person_id=pid, note="companyinfo.ge has no person with this id")
        roles = [{"company_id": a.get("companyId"), "company": a.get("companyName"),
                  "id_code": (a.get("idCode") or "").strip(),
                  "role": a.get("role"), "date": _en_date(a.get("date")) or a.get("date"),
                  "former": bool(a.get("ex")), "company_flags": self._flags(a)}
                 for a in p.get("affiliations") or [] if isinstance(a, dict)]
        roles.sort(key=lambda r: (r["former"], ""))
        return self._result(**_scrub(dict(
            found=True, person_id=pid, name=(info.get("name") or "").lstrip(": ").strip(),
            id_number=_pn(info.get("idNumber")), nationality=info.get("nationality"),
            person_legal_form=info.get("personLegalForm") or info.get("legalForm"),
            company_id=info.get("companyId"),
            roles=roles, roles_current=sum(not r["former"] for r in roles),
            roles_former=sum(r["former"] for r in roles), ownership=p.get("ownership") or [],
            sanctions=p.get("sanctionPersons") or [],
            indirect_sanctions=p.get("indirectSanctionPersons") or [],
            asset_declarations=p.get("dataDeclarations") or [],
            source_url=f"https://www.companyinfo.ge/ka/people/{pid}",
            note="business roles only (home address withheld); monthly NAPR mirror — "
                 "confirm with an official extract")))


# ══════════════════════════════════════════════════════════════
#  Geostat statistical business register (br.geostat.ge)
# ══════════════════════════════════════════════════════════════

class GeostatRegisterAPI(_RegistryBase):
    """
    Geostat statistical business register: ~1.15M entities with NACE activity, size, legal and
    actual address, director, registration dates and name/address history. Open API; license
    requires citing Geostat (საქსტატი). Statistical data — NAPR remains the legal register.
    """

    BASE = "https://br-api.geostat.ge/api"
    BODY = "საქსტატი — ბიზნეს რეგისტრი (br.geostat.ge)"
    # /sizes: 1 small, 2 medium, 3 large; 4 "size unknown" exists but the API cannot filter by it
    SIZES = {"small": 1, "medium": 2, "large": 3}

    # The API allows 300 requests / 60 s on entity endpoints (X-RateLimit-Limit, sliding window)
    # and 600 on lookups; 0.4 s spacing (≤150/min) stays comfortably below.
    def __init__(self, rate_limit: float = 0.4):
        super().__init__(rate_limit)
        self._activities = None
        self._lookups = {}

    def _api(self, path: str, params: Optional[dict] = None):
        url = f"{self.BASE}/{path}" + ("?" + urllib.parse.urlencode(params, doseq=True) if params else "")
        raw = self._fetch(url, headers={"Accept": "application/json"})
        if raw.startswith("ERROR"):
            return {"error": raw}
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"error": "Invalid JSON from br-api.geostat.ge"}

    def _lookup(self, path: str) -> list:
        if path not in self._lookups:
            data = self._api(path, {"lang": "ge"})
            if not isinstance(data, list):
                return []
            self._lookups[path] = data
        return self._lookups[path]

    @staticmethod
    def _entity(d: dict) -> dict:
        return {
            "stat_id": d.get("Stat_ID"), "id_code": d.get("Legal_Code"),
            "name": d.get("Full_Name"), "legal_form": d.get("Legal_Form"),
            "active": d.get("ISActive") == 1, "size": d.get("Zoma"),
            "activity": f"{d.get('Activity_2_Code') or ''} {d.get('Activity_2_Name') or ''}".strip(),
            "ownership": (d.get("Ownership_Type") or "").strip(),
            "legal_address": d.get("Address"), "legal_region": d.get("Region_name"),
            "actual_address": d.get("Address2"), "head": d.get("Head"),
            "head_id_number": _pn(d.get("Head_PN")), "partner": d.get("Partner"),
            "partner_id_number": _pn(d.get("Partner_PN")),
            "email": d.get("Email"), "phone": d.get("mob"), "web": d.get("web"),
            "registered": str(d.get("Init_Reg_date") or "")[:10],
            "last_change": str(d.get("Reg_Date") or "")[:10],
        }

    def search(self, name: str = "", id_code: str = "", activity_code: str = "", region_code: str = "",
               legal_form_id: int = 0, size: str = "", active: Optional[bool] = None,
               page: int = 1, limit: int = 20, head_name: str = "", partner_name: str = "",
               ownership_type: int = 0) -> dict:
        """
        Search/filter the register: name (ordered phrase substring), ID code, NACE rev.2 activity
        code without the section letter ("64.19", prefix match) or a bare section letter ("K"),
        region code ("11" = Tbilisi; see regions()), legal_form_id (see legal_forms()), size
        (small / medium / large — "unknown" cannot be filtered), active=True (the API cannot list
        inactive entities), head_name / partner_name (director / partner name substring — a
        person search: hits are match="name_only"), ownership_type (see legal_forms()).
        """
        bad = _check_page(page) or _check_limit(limit, 100)
        if bad:
            return self._err(bad)
        params = {"lang": "ge", "page": page, "limit": limit}
        if id_code:
            code, kind = _ident(id_code)
            if not code:
                return self._err(kind)
            params["identificationNumber"] = code
        if (name or "").strip():
            params["organizationName"] = " ".join(name.split())
        if activity_code:
            ac = activity_code.strip().upper()
            if re.fullmatch(r"[A-Z]", ac):
                params["activityCode"] = ac
            else:
                ac = re.sub(r"^[A-Z]\s*", "", ac)
                if not re.fullmatch(r"\d{2}(\.\d{1,2}(\.\d)?)?", ac):
                    return self._err(f"activity_code must look like '64', '64.19', '64.19.1' or a section letter "
                                     f"'K', got '{activity_code}'")
                params["activityCode"] = ac
        if region_code:
            rc = str(region_code).strip()
            known = {str(r.get("Location_Code")) for r in self._lookup("locations/regions")}
            if known and rc not in known:
                return self._err(f"unknown region_code '{region_code}'; use one of {sorted(known)} (see regions())")
            params["legalAddressRegion"] = rc
        if legal_form_id:
            known = {int(f.get("ID")) for f in self._lookup("legal-forms") if str(f.get("ID", "")).isdigit()}
            if known and int(legal_form_id) not in known:
                return self._err(f"unknown legal_form_id {legal_form_id}; see legal_forms()")
            params["legalForm"] = int(legal_form_id)
        if ownership_type:
            known = {int(f.get("ID")) for f in self._lookup("ownership-types") if str(f.get("ID", "")).isdigit()}
            if known and int(ownership_type) not in known:
                return self._err(f"unknown ownership_type {ownership_type}; see legal_forms()")
            params["ownershipType"] = int(ownership_type)
        if size:
            if size not in self.SIZES:
                return self._err(f"size must be one of {list(self.SIZES)} — entities of unknown size cannot be "
                                 f"filtered (the API ignores that value and returns the whole register)")
            params["size"] = self.SIZES[size]
        if active is not None:
            if not active:
                return self._err("the API cannot list inactive entities (isActive=false returns nothing) — "
                                 "omit `active` and check the `active` field of each item")
            params["isActive"] = "true"
        hn, pn = " ".join((head_name or "").split()), " ".join((partner_name or "").split())
        if hn:
            params["head"] = hn
        if pn:
            params["partner"] = pn
        if len(params) <= 3 or set(params) <= {"lang", "page", "limit", "isActive"}:
            return self._err("give at least one of name, id_code, activity_code, region_code, legal_form_id, "
                             "size, head_name, partner_name, ownership_type")
        res = self._api("documents", params)
        if "error" in res:
            return self._err(res["error"])
        pg = res.get("pagination") or {}
        items = [self._entity(d) for d in res.get("data") or []]
        person = bool(hn or pn)
        if person:
            for i in items:
                i["match"] = "name_only"
        total_pages = pg.get("totalPages")
        if isinstance(total_pages, int) and pg.get("total") and page > total_pages:
            return self._err(f"page {page} is beyond the last page ({total_pages})")
        return self._result(name_search=person, total=pg.get("total"), page=pg.get("page"),
                            last_page=total_pages, pagination=pg, items=items,
                            source_url="https://br.geostat.ge/", cite="წყარო: საქსტატი (Geostat business register)")

    def company(self, id_code: str, representatives_limit: int = 100) -> dict:
        """
        One entity with director history (representatives, newest first, with total) and dated
        name/address history.
        """
        code, kind = _ident(id_code)
        if not code:
            return self._err(kind)
        try:
            rlim = int(representatives_limit)
        except (TypeError, ValueError):
            return self._err("representatives_limit must be an integer")
        if rlim < 0:
            return self._err("representatives_limit must be >= 0")
        res = self._api("documents", {"identificationNumber": code, "lang": "ge", "page": 1, "limit": 5})
        if "error" in res:
            return self._err(res["error"])
        data = res.get("data") or []
        if not data:
            return self._result(found=False, id_code=code)
        ent = self._entity(data[0])
        sid = ent["stat_id"]
        reps = self._api("representatives", {"statId": sid})
        names = self._api("full-name-web", {"statId": sid})
        addrs = self._api("address-web", {"statId": sid})
        for label, part in (("representatives", reps), ("name history", names), ("address history", addrs)):
            if isinstance(part, dict) and "error" in part:
                return self._err(f"Geostat {label} request failed: {part['error']}")
        reps = reps if isinstance(reps, list) else []
        return self._result(
            found=True, **ent,
            representatives=[{"name": r.get("Name"), "position": r.get("Position"), "as_of": r.get("Date")}
                             for r in reps][:rlim],
            representatives_total=len(reps), representatives_truncated=len(reps) > rlim,
            name_history=[{"name": n.get("Full_Name"), "legal_form": n.get("Legal_Form"), "as_of": n.get("Date")}
                          for n in (names if isinstance(names, list) else [])],
            address_history=[{"address": a.get("Address"), "as_of": a.get("Date")}
                             for a in (addrs if isinstance(addrs, list) else [])],
            source_url="https://br.geostat.ge/", cite="წყარო: საქსტატი (Geostat business register)",
            note="statistical register — the legal register is NAPR (registry_company_search)")

    def activity_codes(self, query: str, limit: int = 20) -> dict:
        """Find NACE rev.2 activity codes by Georgian keyword or code prefix (for search filters)."""
        if self._activities is None:
            acts = self._api("activities")
            if not isinstance(acts, list):
                return self._err(f"Geostat activities dictionary unavailable: {acts.get('error') if isinstance(acts, dict) else acts}")
            self._activities = acts
        q = (query or "").strip().lower()
        if not q:
            return self._err("give a keyword or a code prefix")
        if re.fullmatch(r"[a-z]\s*\d.*", q):
            q = re.sub(r"^[a-z]\s*", "", q)
        hits = []
        for a in self._activities:
            code = str(a.get("Activity_Code") or a.get("Code") or "")
            label = str(a.get("Activity_Name") or a.get("Name") or "")
            if code.lower().startswith(q) or q in label.lower():
                hits.append({"code": code, "name": label})
        return self._result(total=len(hits), items=hits[:max(1, int(limit))])

    def regions(self) -> dict:
        regs = self._api("locations/regions")
        if not isinstance(regs, list):
            return self._err(f"Geostat regions unavailable: {regs.get('error') if isinstance(regs, dict) else regs}")
        return self._result(items=[{"code": r.get("Location_Code"), "name": r.get("Location_Name")} for r in regs])

    def legal_forms(self) -> dict:
        """Legal-form ids (for legal_form_id), ownership-type ids (ownership_type) and size classes."""
        forms, owners, sizes = (self._lookup("legal-forms"), self._lookup("ownership-types"),
                                self._lookup("sizes"))
        if not forms:
            return self._err("Geostat legal-forms lookup unavailable")
        return self._result(
            legal_forms=[{"id": f.get("ID"), "abbreviation": f.get("Abbreviation"), "name": f.get("Legal_Form"),
                          "inactive": bool(f.get("Inactive"))} for f in forms],
            ownership_types=[{"id": o.get("ID"), "name": o.get("Ownership_Type") or o.get("Name") or o.get("name")}
                             for o in owners],
            sizes=sizes, size_filter_values=list(self.SIZES),
            source_url="https://br.geostat.ge/", cite="წყარო: საქსტატი (Geostat business register)")


# ══════════════════════════════════════════════════════════════
#  Mediators (mediators.ge)
# ══════════════════════════════════════════════════════════════

class MediatorRegistryAPI(_CachedRegistry):
    """
    Georgian Mediators Association (mediators.ge) — list of mediators (~330).

    This is the Association's own list, not a state register. Court-annexed mediators are
    flagged by `mediator_type` ("სასამართლო მედიატორი") on the detail page (get()). Contact
    details are deliberately not returned — use profile_url. Items carry match="name_only":
    namesakes exist, confirm identity from the profile before attributing anything.
    """

    BASE = "https://mediators.ge"
    BODY = "საქართველოს მედიატორთა ასოციაცია — მედიატორთა სია"
    LIST_URL = BASE + "/ka/mediators/all/worldwide/all/all/0/{page}/"
    PER_PAGE = 12
    MAX_PAGES = 60
    _ITEM = re.compile(r'<a\s+href="(https://mediators\.ge/ka/mediator/[^"]+/(\d+))"\s+class="item">(.*?)</a>',
                       re.S)
    _URL_OK = re.compile(r"^https://mediators\.ge/ka/mediator/[^/?#\s]+/\d+/?$")

    def _parse_list(self, raw: str):
        items = []
        for m in self._ITEM.finditer(raw):
            t = re.search(r'<h2 class="title">(.*?)</h2>', m.group(3), re.S)
            s = re.search(r'<div class="subtitle">(.*?)</div>', m.group(3), re.S)
            items.append({"id": m.group(2), "name": re.sub(r"\s+", " ", _html.unescape(t.group(1))).strip() if t else "",
                          "role": re.sub(r"\s+", " ", _html.unescape(s.group(1))).strip() if s else "",
                          "profile_url": m.group(1)})
        if len(items) != len(re.findall(r'class="item"', raw)) or any(not i["name"] for i in items):
            return None
        return items

    def _load_all(self):
        seen, order, prev = {}, [], None
        for page in range(1, self.MAX_PAGES + 1):
            raw = self._fetch(self.LIST_URL.format(page=page))
            if not raw or raw.startswith("ERROR"):
                return None, f"mediators.ge page {page} failed: {str(raw)[:200]}"
            items = self._parse_list(raw)
            if items is None:
                return None, f"mediators.ge page {page}: list markup not recognised (structure changed?)"
            ids = [i["id"] for i in items]
            if not items:
                if page == 1:
                    return None, "mediators.ge returned no mediators on page 1 (structure changed?)"
                break
            if ids == prev:      # past the last page the site repeats the last page
                break
            prev = ids
            for i in items:
                if i["id"] not in seen:
                    seen[i["id"]] = i
                    order.append(i["id"])
        else:
            return None, f"mediators.ge list did not end within {self.MAX_PAGES} pages"
        return [seen[i] for i in order], None

    def search(self, name: str = "", page: int = 1, limit: int = 12) -> dict:
        """
        List mediators (empty name = the whole list), filtered by name (case-insensitive, all
        words, any order) and paginated locally. Items: id, name, role, profile_url, match.
        Use get(profile_url) for list number, mediator type and languages.
        """
        bad = _check_page(page) or _check_limit(limit, 100)
        if bad:
            return self._err(bad)
        data, err = self._cached("all", self._load_all)
        if err:
            return self._err(err)
        q = (name or "").strip()
        hits = [i for i in data if not q or _name_hit(i["name"], q)]
        last = max(1, math.ceil(len(hits) / limit))
        if page > last:
            return self._err(f"page {page} is beyond the last page ({last}) for {len(hits)} matches")
        chunk = hits[(page - 1) * limit: page * limit]
        return self._result(
            total=len(hits), register_size=len(data), page=page, last_page=last,
            items=[{**i, "match": "name_only"} for i in chunk], complete=last == 1,
            source_url=self.BASE + "/ka/mediators",
            note="the Mediators Association's own list (not a state register); court mediators "
                 "are flagged by mediator_type on the profile — see get()")

    def get(self, url: str) -> dict:
        """
        Profile of one mediator from a profile_url (https://mediators.ge/ka/mediator/<slug>/<id>):
        name, list_number ("სიითი N…"), mediator_type (e.g. "სასამართლო მედიატორი" when a
        court mediator), working_languages and a short bio (<=1500 chars, phone/e-mail removed).
        """
        url = str(url or "").strip()
        if not self._URL_OK.match(url):
            return self._err("url must look like https://mediators.ge/ka/mediator/<slug>/<id>")
        raw = self._fetch(url)
        if not raw or raw.startswith("ERROR"):
            return self._err(f"mediator profile failed: {str(raw)[:200]}")
        raw = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
        h1 = re.search(r'<h1 class="ttl">(.*?)</h1>', raw, re.S)
        if not h1:
            return self._err("mediator profile markup not recognised (structure changed?)")
        clean = lambda s: re.sub(r"\s+", " ", _html_to_text(s)).strip()  # noqa: E731
        pos = re.search(r'<div class="position[^"]*">(.*?)</div>', raw, re.S)
        num = re.search(r'<div class="member-number[^"]*">(.*?)</div>', raw, re.S)
        typ = re.search(r'<div class="member">.*?<span[^>]*>(.*?)</span>', raw, re.S)
        txt = re.search(r'<div class="text">(.*?)</div>\s*<div class="bottom">', raw, re.S)
        bio = clean(re.sub(r"<br\s*/?>", "\n", txt.group(1))) if txt else ""
        langs = re.search(r"სამუშაო ენ(?:ა|ები)\s*:\s*([^\n<]+?)\s*(?:$|\n)", _html_to_text(txt.group(1)) if txt else "")
        bio = re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", "[e-mail removed]", bio)
        bio = re.sub(r"(?<!\d)\+?\d[\d\s()-]{7,}\d", "[number removed]", bio)
        return self._result(
            url=url, name=clean(h1.group(1)), role=clean(pos.group(1)) if pos else "",
            list_number=clean(num.group(1)) if num else "",
            mediator_type=clean(typ.group(1)) if typ else "",
            working_languages=clean(langs.group(1)) if langs else "",
            bio=bio[:1500], bio_truncated=len(bio) > 1500, match="name_only", source_url=url)


# ══════════════════════════════════════════════════════════════
#  National Bureau of Enforcement: insolvency practitioners, private enforcers
# ══════════════════════════════════════════════════════════════

class InsolvencyPractitionerAPI(_CachedRegistry):
    """
    National Bureau of Enforcement (აღსრულების ეროვნული ბიურო, nbe.gov.ge) public registers:
      - search(): insolvency (bankruptcy) practitioners — გადახდისუუნარობის პრაქტიკოსთა რეესტრი
      - private_enforcers(): licensed private enforcers — კერძო აღმასრულებელთა რეესტრი
    Both are small whole-register lists (~16 / ~21 entries) loaded once and cached for 6 hours.
    Birth dates / personal numbers present in the API are dropped. Each item has
    match="name_only" — confirm identity (authorization / licence number) before attributing.
    """

    API = "https://api.nbe.gov.ge/api/public-info/"
    BODY = "აღსრულების ეროვნული ბიურო — საჯარო რეესტრები"
    PRACTITIONER_URL = "https://nbe.gov.ge/public-information/insolvency-practitioners?locale=ka&id=8"
    ENFORCER_URL = "https://nbe.gov.ge/public-information/registry?locale=ka&id=12"

    def _load(self, endpoint: str):
        rows, page, last = [], 1, 1
        while page <= last:
            raw = self._fetch(f"{self.API}{endpoint}?page={page}",
                              headers={"locale": "ka", "Accept": "application/json"})
            if not raw or raw.startswith("ERROR"):
                return None, f"api.nbe.gov.ge {endpoint} page {page} failed: {str(raw)[:200]}"
            try:
                items = json.loads(raw)["items"]
                data, last = items["data"], int(items.get("last_page") or 1)
                declared = items.get("total")
            except (ValueError, KeyError, TypeError):
                return None, f"api.nbe.gov.ge {endpoint}: unexpected response shape"
            rows.extend(data)
            page += 1
            if page > 20:
                return None, f"api.nbe.gov.ge {endpoint}: too many pages"
        if declared is not None and declared != len(rows):
            return None, f"api.nbe.gov.ge {endpoint}: got {len(rows)} rows but total says {declared}"
        return [r for r in rows if not r.get("deleted_at")], None

    @staticmethod
    def _tr(row: dict) -> dict:
        tr = row.get("translates") or []
        return next((t for t in tr if t.get("language") == "ka"), tr[0] if tr else {})

    def _list(self, endpoint, mapper, name, limit, source_url, note):
        bad = _check_limit(limit)
        if bad:
            return self._err(bad)
        rows, err = self._cached(endpoint, lambda: self._load(endpoint))
        if err:
            return self._err(err)
        items = [mapper(r) for r in rows]
        q = (name or "").strip()
        hits = [i for i in items if not q or _name_hit(i["name"], q)]
        return self._result(total=len(hits), register_size=len(items), items=hits[:limit],
                            complete=len(hits) <= limit, source_url=source_url, note=note)

    def search(self, name: str = "", limit: int = 100) -> dict:
        """
        Insolvency practitioners (empty name = the whole list, ~16). Items: name, status
        (raw NBE flag), position, authorization_number, authorization_date, authorization_type
        (e.g. permanent/temporary), registration_number, email (professional), comment.
        Practitioner addresses are omitted.
        """
        def mapper(r):
            t = self._tr(r)
            return {"name": (t.get("title") or "").strip(), "status": r.get("status"),
                    "position": r.get("position"),
                    "authorization_number": r.get("authorization_number"),
                    "authorization_date": r.get("autorization_date"),
                    "authorization_type": r.get("authorization_type"),
                    "registration_number": r.get("registration_number"),
                    "email": r.get("email"), "comment": t.get("comment"), "match": "name_only"}
        return self._list("insolvent", mapper, name, limit, self.PRACTITIONER_URL,
                          "NBE public register; 'status' is the raw CMS flag (soft-deleted entries "
                          "are excluded) — verify current standing with the Bureau")

    def private_enforcers(self, name: str = "", limit: int = 100) -> dict:
        """
        Licensed private enforcers (კერძო აღმასრულებლები; empty name = whole list, ~21).
        Items: name, licence_number, licence_date, registration_number, registration_date,
        office_address (the enforcer's working office), administrative_act (title/number/date
        as published, e.g. the licensing order), comment. Personal numbers and birth dates
        are dropped.
        """
        def mapper(r):
            t = self._tr(r)
            act = {"title": t.get("administration_act_title"), "number": r.get("administration_act_num"),
                   "date": r.get("administration_act_release_date")}
            return {"name": (t.get("name") or "").strip(), "status": r.get("status"),
                    "licence_number": r.get("license_num"), "licence_date": r.get("license_release_date"),
                    "registration_number": r.get("registration_num"),
                    "registration_date": r.get("registration_date"),
                    "office_address": t.get("working_address"),
                    "administrative_act": act if any(act.values()) else None,
                    "comment": t.get("comment"), "match": "name_only"}
        return self._list("private-executor", mapper, name, limit, self.ENFORCER_URL,
                          "NBE public register (API found at api.nbe.gov.ge/api/public-info/"
                          "private-executor); 'status' is the raw CMS flag — verify with the Bureau")


# ══════════════════════════════════════════════════════════════
#  Audit supervision (SARAS)
# ══════════════════════════════════════════════════════════════

class AuditorRegistryAPI(_RegistryBase):
    """
    SARAS — Service for Accounting, Reporting and Auditing Supervision (saras.gov.ge):
    public registers of statutory auditors and audit firms.

    - auditors(last_name, …filters): individual auditors (professional register data only)
    - firms(id_code / name, …filters): audit firms, with authority (statutory / non-statutory),
      whether quality monitoring was done, and any restriction
    - firm(detail_id, sections): firm profile + sanctions list (სანქციები); optional tabs:
      employed auditors, owners, professional-liability insurance, audit income, headcount,
      quality-monitoring results (+ up to 5 result details)
    - auditor(detail_id, sections): one auditor's profile tabs (street addresses withheld)
    - cities(): the city ids the site's CityId filter takes
    The site does the filtering (server-side), 10 rows per page; `total` and `last_page` come
    from the page's own summary. Auditor items carry match="name_only"; firm items match
    "id_confirmed" when searched by id_code. Sanction files are scanned PDFs (no text layer).

    The static helpers (_tables, _label_pairs, _last_page, _city, _iso, _main) are shared with
    saras_api.py (same site, same markup).
    """

    BASE = "https://saras.gov.ge"
    BODY = "ბუღალტრული აღრიცხვის, ანგარიშგებისა და აუდიტის ზედამხედველობის სამსახური (SARAS)"
    PER_PAGE = 10
    CACHE_TTL = 3600
    QUALITY_DETAIL_CAP = 5
    SCAN_NOTE = ("SARAS sanction / notice files are scanned PDFs without a text layer: pdf_get_text returns "
                 "no text (scanned) — the act cannot be quoted from them.")
    ADDRESS_NOTE = "street addresses of natural persons are withheld; only the city is returned"

    FIRM_SECTIONS = {
        "info": "Info", "sanctions": "Sanctions", "employed_auditors": "EmployedAuditors",
        "owners": "Owners", "insurance": "Insurance", "incomes": "Incomes",
        "employees": "Employee", "quality": "Quality",
    }
    FIRM_DEFAULT = ("info", "sanctions")
    AUDITOR_SECTIONS = {
        "personal": "PersonalInfo", "workplace": "WorkPlace", "connection": "Connection",
        "registration": "Registration", "prof_organisation": "ProfOrganisation",
        "quality": "Quality", "sanctions": "Sanctions",
    }
    AUDITOR_DEFAULT = ("personal", "workplace", "connection", "sanctions")

    # table header (Georgian) → output key
    HEADER_KEYS = {
        "სანქცია": "sanction", "თარიღი": "date", "ფაილი": "file",
        "გასაჩივრების შესახებ ინფორმაცია": "appeal_info",
        "სარეგისტრაციო ნომერი": "registration_number", "აუდიტორი": "auditor",
        "კავშირი ფირმასთან": "relation", "მმართველობით ორგანოში წევრობის ფორმა": "management_role",
        "არის გარიგების პარტნიორი": "engagement_partner", "წილის მფლობელი": "owner",
        "წილობრივი მონაწილეობა": "share", "ხმის უფლება": "votes",
        "სადაზღვევო კომპანია": "insurer", "პერიოდის დასაწყისი": "period_start",
        "პერიოდის დასასრული": "period_end", "ჯამი": "sum_insured",
        "შემოსავლის წყარო": "source", "დასაქმების სფერო": "field",
        "დასკვნითი შეფასება": "final_assessment", "უფლებამოსილება": "authority",
        "სახელწოდება": "name", "იურიდიული მისამართი": "legal_address", "ვებ-გვერდი": "website",
        "ძირითადი": "main", "კავშირის ფორმა": "relation", "ქვეყანა": "country",
        "საიდენტიფიკაციო ნომერი": "id_code",
        "პროფესიული ორგანიზაციის სახელწოდება": "organisation",
        "მარეგისტრირებელი ორგანოს სახელწოდება": "registering_body",
        "მარეგისტრირებელ ორგანოში რეგისტრაციის ნომერი (არსებობის შემთხვევაში)": "registration_number",
        "კავშირი აუდიტორულ ფირმასთან": "relation",
        "სახელი, გვარი": "name", "მინიჭებული უფლებამოსილება": "authority_granted",
        "შემზღუდველი ხასიათის რეკომენდაცია": "restrictive_recommendation",
        "დაკისრებული პასუხისმგებლობა": "liability_imposed",
        "განსახორციელებელი/დასრულებული მონიტორინგი": "monitoring",
    }

    def __init__(self, rate_limit: float = 1.0):
        super().__init__(rate_limit)
        self._cache = {}

    # ── shared parsing helpers (also used by saras_api.py) ──

    @staticmethod
    def _main(page: str) -> str:
        """The page's content column (between the menu and the footer); whole text if not found."""
        s = page or ""
        i = s.find('id="css-table"')
        if i < 0:
            return re.sub(r"<!--.*?-->", "", s, flags=re.S)
        ends = [j for j in (s.find('<div id="block"', i), s.find("<footer", i)) if j > 0]
        return re.sub(r"<!--.*?-->", "", s[i:min(ends) if ends else len(s)], flags=re.S)

    @staticmethod
    def _label_pairs(fragment: str) -> dict:
        """`<label>Key:</label><label>Value</label>` pairs → {key: value} (text, whitespace collapsed)."""
        pairs = re.findall(r'<label class="control-label">([^<]*?)\s*:?\s*</label>\s*'
                           r'<label class="control-label"[^>]*>(.*?)</label>', fragment or "", re.S)
        return {re.sub(r"\s+", " ", k).strip(): _text(v) for k, v in pairs}

    @classmethod
    def _tables(cls, fragment: str) -> list:
        """Every <table> → {"title", "headers", "rows": [{"cells", "links", "attrs"}]}.

        Robust to unclosed <tr> (the Incomes tab) and header rows inside <tbody>. `title` is the
        last <h3>/<h4>/<p>/<label> text before the table."""
        out = []
        pos = 0
        src = fragment or ""
        for m in re.finditer(r"<table\b[^>]*>(.*?)</table>", src, re.S):
            before = src[pos:m.start()]
            pos = m.end()
            heads = re.findall(r"<(h[1-4]|p|label)\b[^>]*>(.*?)</\1>", before, re.S)
            title = ""
            for _, t in reversed(heads):
                t = _text(t)
                if t:
                    title = t
                    break
            tbl, headers, rows = m.group(1), [], []
            th = re.search(r"<thead\b[^>]*>(.*?)</thead>", tbl, re.S)
            if th:
                headers = [_text(c) for c in re.findall(r"<t[hd]\b[^>]*>(.*?)</t[hd]>", th.group(1), re.S)]
                tbl = tbl.replace(th.group(0), "")
                if len(headers) == 1:          # a section heading spanning the table (PublicInfo index)
                    title, headers = headers[0] or title, []
            parts = re.split(r"(<tr\b[^>]*>)", tbl)
            for tr_tag, chunk in zip(parts[1::2], parts[2::2]):
                chunk = chunk.split("</tr>", 1)[0]
                if "<td" not in chunk and "<th" in chunk:
                    if not headers:
                        headers = [_text(c) for c in re.findall(r"<th\b[^>]*>(.*?)</th>", chunk, re.S)]
                    continue
                tds = re.findall(r"<td\b[^>]*>(.*?)(?:</td>|(?=<td\b)|$)", chunk, re.S)
                if not tds:
                    continue
                links = [_html.unescape(h) for h in re.findall(r'href="([^"#][^"]*)"', chunk)]
                attrs = dict(re.findall(r'data-(targeturl|year)="([^"]*)"', tr_tag + chunk))
                rows.append({"cells": [_text(c) for c in tds], "links": links, "attrs": attrs})
            out.append({"title": title, "headers": headers, "rows": rows})
        return out

    @classmethod
    def _keyed(cls, table: dict, base: str = "") -> list:
        """Rows of a _tables() table as dicts keyed by HEADER_KEYS (unknown headers kept as is).
        A column whose header maps to "file" gets the absolute link of the row."""
        hdr = [cls.HEADER_KEYS.get(h.rstrip(":").strip(), h) for h in table["headers"]]
        out = []
        for r in table["rows"]:
            cells = r["cells"]
            if hdr and len(hdr) != len(cells) and hdr[0] == "ID" and len(cells) == len(hdr) - 1:
                hdr = hdr[1:]
            row = {}
            for i, c in enumerate(cells):
                key = hdr[i] if i < len(hdr) and hdr[i] else f"col{i + 1}"
                row[key] = c
            if r["links"]:
                links = [urllib.parse.urljoin(base or AuditorRegistryAPI.BASE, h) for h in r["links"]]
                if "file" in row:
                    row["file"] = links[0]
                else:
                    for k, v in row.items():          # a "ბმული" (link) cell → the link itself
                        if v == "ბმული":
                            ext = [u for u in links if "saras.gov.ge" not in u]
                            if ext:
                                row[k] = ext[0]
                    row["links"] = links
            if not any(v for v in row.values()):
                continue                              # the site renders an empty row for "none"
            out.append(row)
        return out

    @staticmethod
    def _last_page(page: str) -> Optional[int]:
        """Highest page number linked from the PagedList pager (None = no pager)."""
        m = re.search(r'<ul class="pagination">(.*?)</ul>', page or "", re.S)
        if not m:
            return None
        body = re.sub(r'<li class="PagedList-skipTo(?:Previous|First)">.*?</li>', '', m.group(1), flags=re.S)
        nums = [int(n) for n in re.findall(r"[?&](?:amp;)?page=(\d+)", body)]
        act = re.search(r'class="active">\s*<a[^>]*>(\d+)<', body)
        if act:
            nums.append(int(act.group(1)))
        return max(nums) if nums else None

    @staticmethod
    def _iso(value: str) -> str:
        """dd.mm.yyyy / dd-mm-yyyy / dd/mm/yyyy (optionally with a time) → YYYY-MM-DD; else unchanged."""
        v = (value or "").strip()
        m = re.match(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})", v)
        if m:
            return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})", v)
        return m.group(0) if m else v

    @staticmethod
    def _city(address: str) -> Optional[str]:
        """City of an address ('საქართველო, ქ. თბილისი, …' → 'თბილისი'); None when not recognisable."""
        parts = [p.strip() for p in re.split(r"[,/]", address or "") if p.strip()]
        parts = [p for p in parts if p not in ("საქართველო", "Georgia")]
        if not parts:
            return None
        first = re.sub(r"^(?:ქ\.|ქალაქი|ქ)\s*", "", parts[0]).strip()
        if not first or re.search(r"\d|ქუჩ|გამზ|ქ\.$|რაიონ|ჩიხ|შესახ", first):
            return None
        return first

    def _cached(self, key, loader):
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < self.CACHE_TTL:
            return hit[1], None
        data, err = loader()
        if err is None:
            self._cache[key] = (time.time(), data)
        return data, err

    @staticmethod
    def _sections(sections, allowed: dict, default: tuple):
        """None/'' → default; 'a,b' or a list → tuple; 'all' → every section. → (tuple, error)."""
        if sections is None or sections == "" or sections == []:
            return tuple(default), ""
        if isinstance(sections, str):
            sections = [s for s in re.split(r"[,\s]+", sections) if s]
        if not isinstance(sections, (list, tuple)):
            return (), f"sections must be a list or a comma-separated string, got {sections!r}"
        if [s for s in sections if str(s).strip().lower() == "all"]:
            return tuple(allowed), ""
        bad = [s for s in sections if str(s).strip().lower() not in allowed]
        if bad:
            return (), f"unknown section(s) {bad}; allowed: {sorted(allowed)} or 'all'"
        seen = []
        for s in sections:
            s = str(s).strip().lower()
            if s not in seen:
                seen.append(s)
        return tuple(seen), ""

    @staticmethod
    def _check_id(detail_id) -> str:
        if isinstance(detail_id, bool) or not isinstance(detail_id, int) or detail_id < 1:
            return f"detail_id must be a positive integer, got {detail_id!r}"
        return ""

    # ── cities ──

    def cities(self) -> dict:
        """City ids accepted by the CityId filter of auditors() / firms() (read from the live form, cached 1 h)."""
        def load():
            raw = self._fetch(f"{self.BASE}/ka/Auditors")
            if not raw or raw.startswith("ERROR"):
                return None, f"saras.gov.ge request failed: {str(raw)[:200]}"
            sel = re.search(r'<select[^>]*id="CityId".*?</select>', raw, re.S)
            if not sel:
                return None, "saras.gov.ge city list not found (structure changed?)"
            opts = [{"id": int(v), "name": _text(t)}
                    for v, t in re.findall(r'<option value="(\d+)">(.*?)</option>', sel.group(0), re.S)]
            return (opts, None) if opts else (None, "saras.gov.ge city list is empty (structure changed?)")
        data, err = self._cached("cities", load)
        if err:
            return self._err(err)
        return self._result(total=len(data), items=data, complete=True,
                            note="pass `id` as city_id to registry_auditor_search (auditors and firms)",
                            source_url=f"{self.BASE}/ka/Auditors")

    # ── lists ──

    @staticmethod
    def _check_filters(city_id, flags: dict) -> str:
        if city_id not in (None, "", 0) and (isinstance(city_id, bool) or not isinstance(city_id, int)
                                             or city_id < 1):
            return f"city_id must be a positive integer from registry cities, got {city_id!r}"
        for k, v in flags.items():
            if not isinstance(v, bool) and v is not None:
                return f"{k} must be true or false, got {v!r}"
        return ""

    def _list(self, path: str, params: dict, page: int, cols: int, mapper, source_url: str) -> dict:
        q = {**{k: v for k, v in params.items() if v}, "page": page}
        raw = self._fetch(f"{self.BASE}{path}?{urllib.parse.urlencode(q)}")
        if not raw or raw.startswith("ERROR"):
            return self._err(f"saras.gov.ge request failed: {str(raw)[:200]}")
        if 'id="auditor-insurance"' not in raw:
            return self._err("saras.gov.ge page has no register table (structure changed?)")
        body = raw.split("<tbody>", 1)[-1].split("</tbody>", 1)[0] if "<tbody>" in raw else ""
        trs = re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S)
        items = []
        for tr in trs:
            cells = _cells(tr)
            href = re.search(r'href="(/ka/[A-Za-z]+/Detail/(\d+))"', tr)
            if len(cells) < cols or not href:
                return self._err("saras.gov.ge row did not parse (structure changed?)")
            notes = [_html.unescape(t).strip() for t in re.findall(r'title="([^"]+)"', tr)]
            items.append(mapper(cells, href, notes))
        m = re.search(r"ჩანაწერი გვერდზე:\s*(\d+)", raw)
        has_pager = 'class="pagination"' in raw
        if m:
            total = int(m.group(1))
        elif not has_pager:
            total = len(items)
        else:
            total = None
        last = math.ceil(total / self.PER_PAGE) if total is not None else self._last_page(raw)
        if page > 1 and not items:
            return self._err(f"page {page} is beyond the last page"
                             + (f" ({last})" if last else "") + " for this filter")
        if total is not None and page == 1 and total > 0 and not items:
            return self._err("saras.gov.ge reports records but no rows parsed (structure changed?)")
        applied = {k: v for k, v in params.items() if v}
        return self._result(total=total, page=page, last_page=last, per_page=self.PER_PAGE, items=items,
                            complete=bool(total is not None and total <= self.PER_PAGE and page == 1),
                            filters=applied, source_url=source_url)

    def auditors(self, last_name: str = "", page: int = 1, working_place: str = "",
                 city_id: Optional[int] = None, statutory: bool = False, non_statutory: bool = False,
                 individual: bool = False, under_review: bool = False, monitored: bool = False) -> dict:
        """
        Statutory auditors, filtered server-side by last name (Georgian script; partial match
        as implemented by the site). Empty filters list the whole register (~430, 10/page).
        Extra filters (all server-side): working_place (audit firm name, partial), city_id (from
        cities()), statutory / non_statutory (authority), individual (works individually),
        under_review (a study is in progress), monitored (quality monitoring done).
        Items: registration_number (SARAS-A-…), last_name, first_name, workplace (audit firm),
        authority, monitoring_done, restriction, detail_id (for auditor()), match.
        """
        bad = _check_page(page) or self._check_filters(city_id, {
            "statutory": statutory, "non_statutory": non_statutory, "individual": individual,
            "under_review": under_review, "monitored": monitored})
        if bad:
            return self._err(bad)
        ln = (last_name or "").strip()

        def mapper(c, href, notes):
            return {"registration_number": c[0], "last_name": c[1], "first_name": c[2],
                    "workplace": c[3], "authority": c[4], "monitoring_done": c[5],
                    "restriction": c[6], "detail_id": int(href.group(2)),
                    "detail_url": self.BASE + href.group(1), "match": "name_only"}
        params = {"LastName": ln, "WorkingPlace": (working_place or "").strip(),
                  "CityId": city_id or "", "Statutory": "true" if statutory else "",
                  "NonStatutory": "true" if non_statutory else "",
                  "IsIndividual": "true" if individual else "",
                  "WorkingProcess": "true" if under_review else "",
                  "HasQualityControl": "true" if monitored else ""}
        return self._list("/ka/Auditors", params, page, 7, mapper, f"{self.BASE}/ka/Auditors")

    def firms(self, id_code: str = "", name: str = "", page: int = 1, city_id: Optional[int] = None,
              statutory: bool = False, non_statutory: bool = False, monitored: bool = False,
              under_review: bool = False, pie_authority: bool = False) -> dict:
        """
        Audit firms, filtered server-side by 9-digit id_code and/or name. Empty filters list
        the whole register (~240, 10/page). Extra filters: city_id (from cities()), statutory /
        non_statutory (authority), monitored (quality monitoring done), under_review (study in
        progress), pie_authority (authorised to audit public-interest entities, სდპ).
        Items: registration_number (SARAS-F-…), id_code, name, authority (e.g. სავალდებულო =
        statutory), monitoring_done, restriction, detail_id (for firm()), notes (site badges), match.
        """
        bad = _check_page(page) or self._check_filters(city_id, {
            "statutory": statutory, "non_statutory": non_statutory, "monitored": monitored,
            "under_review": under_review, "pie_authority": pie_authority})
        if bad:
            return self._err(bad)
        idc = re.sub(r"\s", "", str(id_code or ""))
        if idc and not re.fullmatch(r"\d{9}", idc):
            return self._err(f"id_code must be a 9-digit legal-entity code, got {id_code!r}")

        def mapper(c, href, notes):
            return {"registration_number": c[0], "id_code": c[1], "name": c[2], "authority": c[3],
                    "monitoring_done": c[4], "restriction": c[5], "detail_id": int(href.group(2)),
                    "detail_url": self.BASE + href.group(1), "notes": notes,
                    "match": "id_confirmed" if idc else "name_only"}
        params = {"IdCode": idc, "Name": (name or "").strip(), "CityId": city_id or "",
                  "Statutory": "true" if statutory else "",
                  "NonStatutory": "true" if non_statutory else "",
                  "HasQaulityControl": "true" if monitored else "",   # sic: the site's field name
                  "WorkingProcess": "true" if under_review else "",
                  "IsAuthority": "true" if pie_authority else ""}
        return self._list("/ka/Companies", params, page, 6, mapper, f"{self.BASE}/ka/Companies")

    # ── detail tabs ──

    def _tab(self, kind: str, tab: str, detail_id: int):
        """Fetch one detail tab fragment → (html, error)."""
        raw = self._fetch(f"{self.BASE}/ka/{kind}/{tab}/{detail_id}")
        noun = "firm" if kind == "Companies" else "auditor"
        if raw and raw.startswith("ERROR: HTTP Error 500"):
            return None, f"no {noun} with detail_id {detail_id} (site answered HTTP 500)"
        if not raw or raw.startswith("ERROR"):
            return None, f"saras.gov.ge {tab} tab failed: {str(raw)[:120]}"
        return raw, ""

    def _sanctions(self, html: str) -> list:
        if "<table" not in html:
            return None
        tables = self._tables(html)
        rows = self._keyed(tables[0]) if tables else []
        out = []
        for r in rows:
            out.append({"date": r.get("date", ""), "sanction": r.get("sanction", ""),
                        "file": r.get("file") if str(r.get("file", "")).startswith("http") else None,
                        "appeal_info": r.get("appeal_info", "")})
        return out

    def _quality(self, html: str) -> dict:
        """Quality tab → {"results": [...], "details": [...]} (details: up to QUALITY_DETAIL_CAP modals)."""
        results = []
        for t in self._tables(html):
            for row in t["rows"]:
                url = row["attrs"].get("targeturl")
                rec = {"kind": ("monitoring_result" if "DealPartners?" in (url or "")
                                else "authority_assignment" if "DealPartnersAuthority" in (url or "") else ""),
                       "context": t["title"]}
                for i, h in enumerate(t["headers"]):
                    if h and i < len(row["cells"]):
                        rec[self.HEADER_KEYS.get(h, h)] = row["cells"][i]
                if url:
                    rec["detail_url"] = urllib.parse.urljoin(self.BASE, _html.unescape(url))
                results.append(rec)
        details, capped = [], False
        for rec in results:
            if not rec.get("detail_url"):
                continue
            if len(details) >= self.QUALITY_DETAIL_CAP:
                capped = True
                break
            raw = self._fetch(rec["detail_url"])
            if not raw or raw.startswith("ERROR"):
                details.append({"detail_url": rec["detail_url"], "error": str(raw)[:120]})
                continue
            details.append({"detail_url": rec["detail_url"], **self._quality_detail(raw)})
        return {"results": results, "details": details, "details_capped": capped,
                "details_cap": self.QUALITY_DETAIL_CAP}

    @classmethod
    def _quality_detail(cls, raw: str) -> dict:
        fields = {}
        for k, v in re.findall(r'<label class="col-md-5">(.*?)</label>\s*<div[^>]*>(.*?)</div>', raw, re.S):
            fields[cls.HEADER_KEYS.get(_text(k), _text(k))] = _text(v)
        partners = []
        for t in cls._tables(raw):
            partners.extend(cls._keyed(t))
        return {"firm_result": fields, "engagement_partners": partners}

    def firm(self, detail_id: int, sections=None) -> dict:
        """
        Profile of one audit firm (detail_id from firms()). Default sections ("info", "sanctions"):
        registration date, legal form, addresses, firm contact (office phone / e-mail / website)
        and the sanctions list (date, sanction, file link, appeal info). Optional sections (one
        request each): employed_auditors (auditors, management role, engagement partner),
        owners (share %, votes), insurance (professional-liability insurer, period, sum),
        incomes (audit income, 3 years), employees (headcount, 3 years), quality (monitoring
        results + up to 5 result details: authority granted, restrictive recommendation, liability,
        note, engagement partners). 'all' = every section.
        """
        bad = self._check_id(detail_id)
        if bad:
            return self._err(bad)
        secs, bad = self._sections(sections, self.FIRM_SECTIONS, self.FIRM_DEFAULT)
        if bad:
            return self._err(bad)
        out = {"detail_id": detail_id, "sections": list(secs)}
        for sec in secs:
            raw, err = self._tab("Companies", self.FIRM_SECTIONS[sec], detail_id)
            if err:
                return self._err(err)
            if sec == "info":
                pairs = self._label_pairs(raw)
                if not pairs:
                    return self._err(f"no firm with detail_id {detail_id} (or markup changed)")
                out["fields"] = pairs
            elif sec == "sanctions":
                s = self._sanctions(raw)
                if s is None:
                    return self._err("saras.gov.ge sanctions tab markup not recognised")
                out["sanctions"] = s
                out["sanctions_count"] = len(s)
                out["files_note"] = self.SCAN_NOTE
            elif sec == "quality":
                out["quality"] = self._quality(raw)
            elif sec == "incomes":
                out["incomes"] = [{"scope": t["title"], "headers": t["headers"],
                                   "rows": [r["cells"] for r in t["rows"]]} for t in self._tables(raw)]
            elif sec == "employees":
                out["employees"] = [{"headers": t["headers"], "rows": [r["cells"] for r in t["rows"]]}
                                    for t in self._tables(raw)]
            else:
                tables = self._tables(raw)
                out[sec] = self._keyed(tables[0]) if tables else []
        return self._result(**out, complete=True,
                            source_url=f"{self.BASE}/ka/Companies/Detail/{detail_id}")

    def auditor(self, detail_id: int, sections=None) -> dict:
        """
        Profile of one statutory auditor (detail_id from auditors()). Default sections:
        personal (registration date/number, name, CITY only — street addresses are withheld),
        workplace (audit firm(s)), connection (management / ownership links to firms, with the
        firm detail_id), sanctions (date, sanction, file, appeal). Optional: registration
        (registered abroad), prof_organisation (membership), quality (monitoring results + up to 5
        details). 'all' = every section. One request per section.
        """
        bad = self._check_id(detail_id)
        if bad:
            return self._err(bad)
        secs, bad = self._sections(sections, self.AUDITOR_SECTIONS, self.AUDITOR_DEFAULT)
        if bad:
            return self._err(bad)
        out = {"detail_id": detail_id, "sections": list(secs)}
        for sec in secs:
            raw, err = self._tab("Auditors", self.AUDITOR_SECTIONS[sec], detail_id)
            if err:
                return self._err(err)
            if sec == "personal":
                pairs = self._label_pairs(raw)
                if not pairs:
                    return self._err(f"no auditor with detail_id {detail_id} (or markup changed)")
                fields = {}
                for k, v in pairs.items():
                    if "მისამართი" in k:          # factual / legal address of a natural person
                        fields[k.replace("მისამართი", "მისამართი (ქალაქი)")] = self._city(v)
                    else:
                        fields[k] = v
                out["fields"] = fields
                out["address_note"] = self.ADDRESS_NOTE
            elif sec == "sanctions":
                s = self._sanctions(raw)
                if s is None:
                    return self._err("saras.gov.ge sanctions tab markup not recognised")
                out["sanctions"] = s
                out["sanctions_count"] = len(s)
                out["files_note"] = self.SCAN_NOTE
            elif sec == "quality":
                out["quality"] = self._quality(raw)
            elif sec == "connection":
                groups = []
                for t in self._tables(raw):
                    rows = self._keyed(t)
                    for r in rows:
                        m = re.search(r"/ka/Companies/Detail/(\d+)", " ".join(r.get("links", [])))
                        if m:
                            r["firm_detail_id"] = int(m.group(1))
                    groups.append({"title": t["title"], "rows": rows})
                out["connection"] = groups
            else:
                tables = self._tables(raw)
                out[sec] = [{"title": t["title"], "rows": self._keyed(t)} for t in tables]
        return self._result(**out, complete=True, match="name_only",
                            source_url=f"{self.BASE}/ka/Auditors/Detail/{detail_id}")


# ══════════════════════════════════════════════════════════════
#  Arbitrators (GIAC roster)
# ══════════════════════════════════════════════════════════════

class ArbitratorRosterAPI(_CachedRegistry):
    """
    Roster of arbitrators of the Georgian International Arbitration Centre (GIAC, giac.ge).

    This is ONE institution's roster — NOT a state register: Georgia has no central register
    of arbitrators, so absence here says nothing about whether someone sits as an arbitrator
    elsewhere. Names are in Latin script, surname first. Each item links the arbitrator's CV
    PDF (readable with pdf_get_text). match="name_only".
    """

    URL = "https://giac.ge/arbitrators"
    BODY = "საქართველოს საერთაშორისო საარბიტრაჟო ცენტრი (GIAC) — არბიტრთა სია"
    _LI = re.compile(r'<li>\s*<a\s+href="(https://giac\.ge/cv/[^"]+)"[^>]*>(.*?)</a>\s*</li>', re.S)

    def _load(self):
        raw = self._fetch(self.URL)
        if not raw or raw.startswith("ERROR"):
            return None, f"giac.ge request failed: {str(raw)[:200]}"
        block = raw.split('class="arbitrators-list"', 1)
        if len(block) < 2:
            return None, "giac.ge page has no arbitrators list (structure changed?)"
        seg = block[1]
        items = []
        for href, label in self._LI.findall(seg):
            name = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", "", label))).strip()
            items.append({"name": name, "cv_pdf_url": urllib.parse.quote(href, safe=":/%")})
        if not items or len(items) != seg.count("/cv/"):
            return None, "giac.ge arbitrators list did not parse completely (structure changed?)"
        return items, None

    def search(self, name: str = "", limit: int = 200) -> dict:
        """Arbitrators by name (case/diacritic-insensitive, all words, any order; empty = whole roster, ~94). Items: name, cv_pdf_url, match."""
        bad = _check_limit(limit)
        if bad:
            return self._err(bad)
        data, err = self._cached("roster", self._load)
        if err:
            return self._err(err)
        q = (name or "").strip()
        hits = [i for i in data if not q or _name_hit(i["name"], q)]
        return self._result(
            total=len(hits), register_size=len(data), complete=len(hits) <= limit,
            items=[{**i, "match": "name_only"} for i in hits[:limit]], source_url=self.URL,
            note="GIAC's own roster, not a state register — no central register of arbitrators "
                 "exists in Georgia; read a CV with pdf_get_text(cv_pdf_url)")


# ══════════════════════════════════════════════════════════════
#  Revenue Service public lists (rs.ge jsGrid registries)
# ══════════════════════════════════════════════════════════════

class RevenueServiceListsAPI(_RegistryBase):
    """
    Revenue Service (rs.ge) public lists: international-company status, charity organisations,
    gambling permits, mountain-region status, authorized exporters, AEO (authorized economic
    operators), pharmaceutical companies, tax-privilege agreements. See lists().

    WHAT THIS IS NOT: the taxpayer / VAT-payer status check (rs.ge/TaxPayersRegistry) is
    protected by reCAPTCHA and is deliberately NOT wrapped. These lists therefore do NOT tell
    you whether a company is a VAT payer, is registered as a taxpayer, or has tax debts — an
    absence from a list means only that the company holds no such special status. The
    fixed-tax-payers list is excluded (it carries individuals' personal numbers); rows whose
    identifier is an 11-digit personal number (individual entrepreneurs) are returned with the
    number AND the name withheld and individual=True.
    """

    BASE = "https://www.rs.ge"
    BODY = "შემოსავლების სამსახური — საჯარო სიები (rs.ge)"
    LISTS = {
        "company_status": ("CompanyStatus", "CompanyStatus/GrdCompanyStatus", "SAID_PID", "COMPANY_NAME"),
        "charity": ("CharityOrganization", "CharityOrganizations/GrdCharityOrganization", "SA_IDENT_NO", "FULL_NAME"),
        "gambling_permits": ("GamblingBusiness", "GamblingBusiness/GrdGamblingPermission", "SAIDENT_NO", "GAMB_NAME"),
        "mountain_region": ("MountainRegion", "MountainRegion/GrdMountainRegion", "SAID_PID", "FULL_NAME"),
        "authorized_exporters": ("ExporterStatus", "ExporterStatus/GrdExporterStatus", "SAID_KOD", "FULL_NAME"),
        "aeo": ("AuthorizedPersons", "AuthorizedPersons/GetAuthorizedPersons", "SA_IDENT_NO", "FULL_NAME"),
        "pharma": ("PharmCompStatuses", "PharmCompStatuses/GrdPharmCompStatuses", "SAID_CODE", "PAYER_NAME"),
        "tax_privileges": ("TaxPrivileges", "TaxPrivileges/TaxPrivilegesGrid", "REALISATOR_SN", "REALISATOR_NAME"),
    }
    DESCRIPTIONS = {
        "company_status": "International company status (საერთაშორისო კომპანიის სტატუსი): companies holding it, status date, registration date",
        "charity": "Charity organisations (საქველმოქმედო ორგანიზაციები) granted charity status, with start/end dates",
        "gambling_permits": "Gambling business permits (აზარტული და მოგებაზე დაფუძნებული თამაშობები): holder, permit type/number, validity, premises address",
        "mountain_region": "Mountain-region (მაღალმთიანი რეგიონი) status holders: individuals are redacted",
        "authorized_exporters": "Authorized exporters (უფლებამოსილი ექსპორტიორები)",
        "aeo": "Authorized economic operators, AEO (უფლებამოსილი ეკონომიკური ოპერატორები): type, status, status date",
        "pharma": "Pharmaceutical companies with the special status (ფარმაცევტული კომპანიები), accept date",
        "tax_privileges": "Tax-privilege agreements / projects (საგადასახადო შეღავათები): agreement, project, beneficiary, VAT/excise/import-tax relief, validity",
    }
    DROP_FIELDS = {"ID"}          # internal row keys
    TOKEN_TTL = 600

    def __init__(self, rate_limit: float = 1.0):
        super().__init__(rate_limit)
        self._tokens = {}         # list_key → (time, token)

    def lists(self) -> dict:
        """Describe the available list_key values (English), with their id/name filter fields and page URLs."""
        return self._result(items=[
            {"key": k, "description": self.DESCRIPTIONS[k], "id_field": v[2], "name_field": v[3],
             "page_url": f"{self.BASE}/{v[0]}"} for k, v in self.LISTS.items()],
            total=len(self.LISTS), complete=True, source_url=self.BASE,
            note="status lists only — NOT the VAT-payer / taxpayer check (reCAPTCHA-protected, not wrapped)")

    def _token(self, key: str, fresh: bool = False):
        hit = self._tokens.get(key)
        if hit and not fresh and time.time() - hit[0] < self.TOKEN_TTL:
            return hit[1], None
        raw = self._fetch(f"{self.BASE}/{self.LISTS[key][0]}")
        if not raw or raw.startswith("ERROR"):
            return None, f"rs.ge page {self.LISTS[key][0]} failed: {str(raw)[:200]}"
        m = (re.search(r'name="__RequestVerificationToken"[^>]*value="([^"]+)"', raw)
             or re.search(r'value="([^"]+)"[^>]*name="__RequestVerificationToken"', raw))
        if not m:
            return None, "rs.ge page has no anti-forgery token (structure changed?)"
        self._tokens[key] = (time.time(), m.group(1))
        return m.group(1), None

    def _grid(self, key: str, filters: list, start: int, rows: int):
        for attempt in (0, 1):
            tok, err = self._token(key, fresh=bool(attempt))
            if err:
                return None, err
            d = {"__RequestVerificationToken": tok, "gridData[StartRowIndex]": start,
                 "gridData[MaximumRows]": rows, "gridData[DataPart]": 0,
                 "gridData[DataExportType]": 0, "gridData[IgnorePeriod]": "false"}
            for i, (field, value) in enumerate(filters):
                p = f"gridData[FilterExpression][{i}]"
                d.update({f"{p}[FieldName]": field, f"{p}[DataType]": 0, f"{p}[Func]": 1,
                          f"{p}[FilterValueStr]": value})
            raw = self._fetch(f"{self.BASE}/RsGe.Module/{self.LISTS[key][1]}", data=d,
                              headers={"X-Requested-With": "XMLHttpRequest"})
            if raw.startswith("ERROR"):
                return None, f"rs.ge list request failed: {raw[:200]}"
            try:
                j = json.loads(raw)
                return (j["Data"]["Fields"], j["Data"]["Rows"], int(j["Summary"]["_Count"])), None
            except (ValueError, KeyError, TypeError):
                if attempt:
                    return None, "rs.ge returned an unexpected (non-JSON) response for the list request"
        return None, "unreachable"

    def search(self, list_key: str, id_code: str = "", name: str = "", page: int = 1, limit: int = 50) -> dict:
        """
        Query one Revenue Service list (see lists()). id_code = 9-digit legal-entity code
        (11-digit personal numbers are refused); name = words that must all appear (any order).
        Empty filters page through the whole list. Returns items as {field: value} (site field
        names, dates dd-mm-yyyy / dd-Mon-yyyy), total (server count for the filter), page,
        complete (True when this call returned every match), source_url. Reminder: this does not
        show VAT-payer status or tax debts.
        """
        if list_key not in self.LISTS:
            return self._err(f"unknown list_key {list_key!r}; choose from {sorted(self.LISTS)}")
        bad = _check_page(page) or _check_limit(limit, 500)
        if bad:
            return self._err(bad)
        idc = re.sub(r"\s", "", str(id_code or ""))
        if idc and not re.fullmatch(r"\d{9}", idc):
            return self._err("id_code must be a 9-digit legal-entity code "
                             "(personal numbers are deliberately not searchable)")
        words = (name or "").split()
        _, _, id_field, name_field = self.LISTS[list_key]
        filters = ([(id_field, idc)] if idc else []) + [(name_field, w) for w in words]
        res, err = self._grid(list_key, filters, (page - 1) * limit, limit)
        if err:
            return self._err(err)
        fields, rows, total = res
        if page > 1 and not rows and total > 0 and (page - 1) * limit >= total:
            return self._err(f"page {page} is beyond the last page for {total} matches")
        items, withheld = [], 0
        for r in rows:
            if len(r) != len(fields):
                return self._err("rs.ge row/field count mismatch (structure changed?)")
            row = {f: v for f, v in zip(fields, r) if f not in self.DROP_FIELDS}
            personal = [f for f, v in row.items() if isinstance(v, str) and re.fullmatch(r"\d{11}", v.strip())]
            if personal:
                for f in personal + [name_field]:
                    row.pop(f, None)
                row["individual"] = True
                row["withheld"] = "personal number and name of a private individual"
                withheld += 1
            if idc or words:
                row["match"] = "id_confirmed" if idc else "name_only"
            items.append(row)
        return self._result(
            list=list_key, description=self.DESCRIPTIONS[list_key], total=total, page=page,
            limit=limit, items=items, withheld_individuals=withheld,
            complete=page == 1 and len(rows) >= total, source_url=f"{self.BASE}/{self.LISTS[list_key][0]}",
            note="special-status list only — does NOT show VAT-payer status or tax debts "
                 "(that check is reCAPTCHA-protected and not wrapped)")


if __name__ == "__main__":
    # Live self-test: one call per registry plus CHECK lines for every bug fixed in 2026-11
    # (a CHECK FAIL line means a regression). Prints counts and codes only.
    sys.stdout.reconfigure(encoding="utf-8")
    BOG, TBC = "204378869", "204854595"
    fails = []

    def show(label, res, keys=("total",), n=1):
        print(f"\n== {label}: " + ("ERROR " + res["error"] if "error" in res else
                                    " ".join(f"{k}={res.get(k)}" for k in keys)))
        for it in (res.get("items") or [])[:n]:
            print("   ", json.dumps(it, ensure_ascii=False)[:220])
        return res

    def check(label, ok):
        print(f"   CHECK {'ok  ' if ok else 'FAIL'} {label}")
        if not ok:
            fails.append(label)

    co = CompanyRegistryAPI()
    show("company by id", co.search_companies(id_code=BOG))
    r = show("company by name + legal form", co.search_companies(name="საქართველოს ბანკი", legal_form="jsc"),
             ("total", "last_page"))
    check("exact name ranked first", bool(r.get("items")) and r["items"][0]["exact_name"])
    check("short name refused", "error" in co.search_companies(name="ბან"))
    r = show("participations by id", co.find_participations(id_code=BOG))
    check("participations deduped", "duplicates_removed" in r and all(i["match"] == "id_confirmed" for i in r["items"]))
    check("one name alone refused", "error" in co.find_participations(last_name="ბერიძე"))
    y = date.today() - timedelta(days=2)
    r = show("applications one day (inclusive end)", co.search_applications(y.isoformat(), y.isoformat()),
             ("total", "period"))
    check("single-day window not empty", (r.get("total") or 0) > 0)
    r = show("state-forced deregistration 60 d", co.search_applications(
        (date.today() - timedelta(days=60)).isoformat(), app_type="state_forced_deregistration"), ("total",))
    check("type 66 searchable", "error" not in r)
    r = co.search_applications(date_from="2024-01-01", date_to="2024-12-31", app_type="liquidation_start")
    check("legacy type flagged", "old-law" in (r.get("note") or ""))
    r = co.search_applications(reg_number="b26454308")
    check("reg_number case-insensitive", r.get("total") == 1)
    check("bad date refused", "error" in co.search_applications(date_from="2024-13-45"))
    r = show("applicant search by id", co.search_applicants(id_code=BOG), ("total", "last_page"))
    check("applicant search works", (r.get("total") or 0) > 100)
    d = co.company_detail_by_id_code(BOG, applications_limit=5, documents_limit=5)
    print("\n== company detail card:",
          {k: d.get(k) for k in ("found", "name", "id_code", "registration_number", "status")},
          "apps", len(d.get("applications") or []), "of", d.get("applications_total"),
          "docs", len(d.get("documents") or []), "of", d.get("documents_total"), d.get("error", ""))
    check("detail resolves id_code", d.get("found") is True and d.get("id_code") == BOG)
    check("detail applications bounded", len(d.get("applications") or []) <= 5)
    check("no 11-digit personal numbers in detail",
          not re.search(r"\d{11}", json.dumps(d, ensure_ascii=False)))
    check("unknown registry_id -> found False", co.company_detail(999999999).get("found") is False)

    pr = PropertyRegistryAPI()
    p = pr.parcel("01.18.04.009.016")
    print("\n== parcel:", {k: p.get(k) for k in ("cadastral_code", "area", "ownership_type")},
          "docs:", len(p.get("documents", [])), p.get("error", ""))
    r = show("property applications", pr.applications(cadastral_code="01.18.04.009.016"), ("total", "last_page"))
    r2 = pr.applications(cadastral_code="01.18.04.009.016", date_from="2025-08-15", date_to="2025-08-15")
    check("property single day inclusive", r2.get("total") == 1)
    check("date_to alone applied", pr.applications(id_code=BOG, date_to="2020-01-01").get("period") is not None)
    check("bad reg_number refused", "error" in pr.applications(reg_number="abc"))
    check("unknown cadastral -> found False", pr.applications(cadastral_code="99.99.99.999.999").get("found") is False)
    check("id window > 92 days refused", "error" in pr.applications(id_code=BOG, date_from="2025-01-01",
                                                                       date_to="2025-12-31"))

    li = LienRegistryAPI()
    show("liens by id", li.search(id_code=BOG), ("total", "last_page"))
    r = show("liens by parcel", li.search(cadastral_code="01.14.14.005"), ("total",))
    check("prefix rows flagged", bool(r.get("items")) and all("exact_object" in i for i in r["items"]))
    r = show("liens by name (org)", li.search(name="საქართველოს ბანკი"), ("total", "filtered_out_on_page"))
    check("name hits are name_only", all(i.get("match") == "name_only" for i in r.get("items", [])))
    r = show("seizures only", li.search(id_code=TBC, lien_type="seizure"), ("total",))
    check("lien_type filter", (r.get("total") or 0) < (li.search(id_code=TBC).get("total") or 0))
    show("lien applications by id", li.applications(person=BOG, date_from="2026-11-01"), ("total",))

    mp = MovablePledgeAPI()
    r = show("movable pledges (lessor co)", mp.search("205016560"), ("total", "last_page"))
    check("no HTML leaks in parties", not any("<" in json.dumps(i, ensure_ascii=False) for i in r.get("items", [])))
    if (r.get("total") or 0) > mp.PER_PAGE:
        r2 = mp.search("205016560", page=2)
        check("page 2 differs", r2.get("items") and r2["items"][0]["app_id"] != r["items"][0]["app_id"])
    check("bogus app_id is an error", "error" in mp.get_pledge(999999999))
    show("new registrations 3 d", mp.new_registrations((date.today() - timedelta(days=3)).isoformat()), ("total",))

    show("lawyer by number", LawyerRegistryAPI().search("0001"), ("total_members", "total", "data_source"), n=0)
    show("law bureaus", LawBureauRegistryAPI().search("საადვოკატო", limit=1), ("total", "register_size"))
    no = NotaryAPI()
    r = show("notaries Tbilisi", no.search("თბილისი"), ("total", "last_page"), n=0)
    check("all Tbilisi bureaus loaded", (r.get("total") or 0) > 100)
    check("ambiguous district refused", "error" in no.search("თბილისი", district="ჩუღურეთი"))

    pl = ProcurementListsAPI()
    b = show("black list p1", pl.list_entries("black"), ("list_type", "total_pages"))
    check("past-the-end page refused", "error" in pl.list_entries("white", 500))
    check("invalid list_type refused", "error" in pl.search("x", list_type="x"))
    r = show("black list full scan", pl.search("zzzz-not-there"), ("pages_scanned", "total_pages", "complete"))
    check("whole list scanned", r.get("complete") is True and (r.get("entries_scanned") or 0) > 300)

    ci = CompanyInfoAPI()
    show("companyinfo search", ci.search_companies(name="ბანკი"), ("total", "returned"))
    check("unknown status refused", "error" in ci.search_companies(name="ბანკი", status="X"))
    r = ci.company(id_code=BOG, history_limit=10)
    print("\n== companyinfo company:", r.get("name"), "history", len(r.get("role_history") or []),
          "former", sum(h["former"] for h in r.get("role_history") or []), r.get("error", ""))
    check("role history includes former roles", any(h["former"] for h in r.get("role_history") or []))
    check("no /uploads/ links", "/uploads/" not in json.dumps(r, ensure_ascii=False))
    check("unknown company_id -> found False", ci.company(company_id=99999999).get("found") is False)

    ge = GeostatRegisterAPI()
    show("geostat search", ge.search(name="ფოსტა"), ("total", "last_page"))
    check("size=unknown refused", "error" in ge.search(name="ფოსტა", size="unknown"))
    check("active=False refused", "error" in ge.search(name="ფოსტა", active=False))
    r = ge.company(BOG, representatives_limit=10)
    print("\n== geostat company:", r.get("name"), "representatives", len(r.get("representatives") or []),
          "of", r.get("representatives_total"), r.get("error", ""))
    check("representatives total reported", (r.get("representatives_total") or 0) > 10)
    show("geostat legal forms", ge.legal_forms(), ())
    show("geostat activity K64", ge.activity_codes("K64"), ("total",))

    show("mediators", MediatorRegistryAPI().search(), ("total", "last_page"), n=0)
    ins = InsolvencyPractitionerAPI()
    show("insolvency practitioners", ins.search(), ("total",), n=0)
    show("private enforcers", ins.private_enforcers(), ("total",), n=0)
    show("audit firms KPMG", AuditorRegistryAPI().firms(name="KPMG"), ("total",))
    show("GIAC arbitrators", ArbitratorRosterAPI().search(limit=1), ("total",), n=0)
    show("rs.ge charity list", RevenueServiceListsAPI().search("charity", limit=1), ("total",))

    print(f"\n{len(fails)} CHECK failure(s)" + (": " + "; ".join(fails) if fails else ""))
    sys.exit(1 if fails else 0)
