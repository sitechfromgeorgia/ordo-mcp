#!/usr/bin/env python3
"""
municipal_api.py — MSDA municipal platforms (api.municipal.gov.ge)
====================================================================
The Municipal Services Development Agency (msda.ge, ქალაქ თბილისის მუნიციპალიტეტის ა(ა)იპ
„მუნიციპალური სერვისების განვითარების სააგენტო“) runs one backend, https://api.municipal.gov.ge,
for many municipal web apps. The anonymous parts that the public pages themselves call:

  * TbilisiComplaintDecisionsAPI — decisions.tbilisi.gov.ge: decisions on administrative complaints
  * MsdaSiteAPI                  — msda.ge: the agency's own site (legal acts, public information,
                                   news, products, projects …) and its service centres
  * MunicipalCalendarAPI         — calendar.ms.gov.ge: events published by 60+ municipalities
  * MunicipalInfrastructureAPI   — build.municipal.gov.ge ("MS INFRASTRUCTURE"): municipal
                                   infrastructure works — tender number, contractor, prices, dates
  * MunicipalPetitionsAPI        — idea.municipal.gov.ge ("MS IDEA"): citizens' petitions (ideas)
                                   to the municipality, their status and signature counts

PERSONAL DATA: the calendar and petition APIs return far more than their pages show — the event
author's account (personal number, birth date, phone, e-mail) and the petition author's personal
number, birth date, phone, e-mail and address. Every parser here builds its output from a WHITELIST
of fields; none of those values is returned by default (petitions: only on include_personal=True,
owner decision 2026-12-03; calendar: never). A petition author's NAME and author id are
returned, because the site publishes them itself (petition page, "ავტორები" list). Contractor contact details (phone, e-mail, address)
are dropped too.

Not wrapped (login, CAPTCHA, a personal identifier, or a write action): see the module notes at
the end of this docstring and the class docstrings.

decisions.tbilisi.gov.ge ("MS DECISIONS", built by the Municipal Services Development Agency,
msda.ge) publishes the decisions that the higher administrative body of Tbilisi City took on
ADMINISTRATIVE COMPLAINTS against fines / resolutions for offences: construction offences and
other administrative offences. Publication there is a form of SERVICE: when personal service fails
or is refused, the decision counts as served a fixed number of days after it is published
(Spatial Planning, Architecture and Construction Code art. 128(1¹), (1⁴): 7th day; Code of
Administrative Offences art. 268²(3): 30th day). So the publication date shown by the site can
start the time limit for a court appeal.

  * TbilisiComplaintDecisionsAPI.search()  — the published list (newest first), by type
  * TbilisiComplaintDecisionsAPI.lookup()  — the site's own search: complaint number + the
                                             complainant's personal number / ID code

Backend (anonymous JSON, the public page's own calls):
  POST https://api.municipal.gov.ge/ad/public/all
       {"data": {} | {"typeList": [...]}, "paging": {"page": N, "size": M},
        "sort": [{"property": "createDate" | "orderDate", "direction": "desc" | "asc"}]}
  GET  https://api.municipal.gov.ge/ad/public/search?code=<pn / ID code>&caseNo=<complaint no>

NOT wrapped: the document download (`/ad/public/check-pass` + `/storage/downstream/...`) — the
site releases the decision text only against the complainant's personal number / ID code; that
is an access gate around a personal document. Results carry the site URL instead.

NOT wrappable on the same backend (checked 2026-12-03, not probed further): parking.tbilisi.gov.ge
(fines by car plate, balances — sign-in or a vehicle identifier), taxi.tbilisi.gov.ge (licence
office behind sign-in; penalties by personal number behind reCAPTCHA), consultant.tbilisi.gov.ge
(consultation list HTTP 403; parcel lookup needs a session), chargers.tbilisi.gov.ge,
letters.ms.gov.ge, ms.gov.ge (sign-in portals), petition signer lists (names of private persons),
the MS DECISIONS document gate, and every POST that changes state (the calendar's view counter).
maps.municipal.gov.ge / maps.tbilisi.gov.ge (MS MAPS) is a GIS viewer (layers, WMS/WFS tiles),
not a search — not wrapped.

Zero dependencies (stdlib only) — reuses _AgencyBase (agencies_api.py), the registry identifier
validation / warning (registries_api.py) and the HTML-to-text helper (court_api.py).

Usage:
    from municipal_api import TbilisiComplaintDecisionsAPI, MunicipalInfrastructureAPI
    TbilisiComplaintDecisionsAPI().search(types=["construction"], limit=10)
    MunicipalInfrastructureAPI().projects(status="finished", address="აგლაძის")
"""

import json
import math
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from agencies_api import AUTHORITY_ADMIN_BODY, _AgencyBase
from court_api import _html_to_text
from registries_api import WARNING as REGISTRY_WARNING
from registries_api import _ident

__all__ = ["TbilisiComplaintDecisionsAPI", "MsdaSiteAPI", "MunicipalCalendarAPI",
           "MunicipalInfrastructureAPI", "MunicipalPetitionsAPI"]

API = "https://api.municipal.gov.ge"
SITE = "https://decisions.tbilisi.gov.ge/"
GEORGIA_TZ = timezone(timedelta(hours=4))

# type key (API) <- user input (Latin, lower case); labels exactly as the site's table renders them
TYPES = {"construction": "CONSTRUCTION", "other": "OTHER", "administrative": "ADMINISTRATIVE"}
TYPE_LABELS = {
    "CONSTRUCTION": "სამშენებლო სამართალდარღვევა",
    "ADMINISTRATIVE": "ადმინისტრაციული სამართალდარღვევა",
    "OTHER": "სხვა ადმინისტრაციული სამართალდარღვევა",
}
RESULT_LABELS = {
    "ACCEPTED": "დაკმაყოფილების თაობაზე",
    "REJECTED": "დაკმაყოფილებაზე უარის თქმის თაობაზე",
    "IGNORED": "განუხილველად დატოვების თაობაზე",
    "PARTIALLY_ACCEPTED": "ნაწილობრივ დაკმაყოფილების თაობაზე",
    "PARTIALLY_REJECTED_IGNORED": "ნაწილობრივ უარის თქმისა და ნაწილობრივ განუხილველად დატოვების თაობაზე",
    "PARTIALLY_ACCEPTED_IGNORED": "ნაწილობრივ დაკმაყოფილებისა და ნაწილობრივ განუხილველად დატოვების თაობაზე",
}
SORTS = {"published": "createDate", "order_date": "orderDate"}
MAX_LIMIT = 50

# The three notices on the site's page, VERBATIM (bundle main.90f30dacfabbf963.js, 2026-12-03).
# Each heading ends with the same words as one type label of the table — that label match is the
# only link between a row's type and a notice; the rows themselves do not name the issuing body.
SITE_NOTICES = {
    "CONSTRUCTION": {
        "heading": "ქალაქ თბილისის მუნიციპალიტეტის მერია, იურიდიული საქალაქო სამსახური - სამშენებლო "
                   "სამართალდარღვევა",
        "text": ("გაცნობებთ, რომ თუ სამშენებლო სამართალდამრღვევი არ იმყოფება ადმინისტრაციულ საჩივარში "
                 "მითითებულ მისამართზე ან უარს აცხადებს გადაწყვეტილების გაცნობაზე, გაცნობად ჩაითვლება "
                 "შესაბამისი გადაწყვეტილების სამშენებლო ობიექტის თვალსაჩინო ადგილზე და მუნიციპალიტეტის "
                 "ოფიციალურ ვებგვერდზე განთავსებიდან მე-7 დღეს. იმ შემთხვევაში, თუ შესაბამისი "
                 "გადაწყვეტილების სამშენებლო ობიექტის თვალსაჩინო ადგილზე განთავსებისა და ვებგვერდზე "
                 "განთავსების დრო არ ემთხვევა ერთმანეთს, ჩაბარების 7 დღიანი ვადის ათვლა იწყება უფრო გვიან "
                 "განხორციელებული განთავსებიდან."),
    },
    "OTHER": {
        "heading": "ქალაქ თბილისის მუნიციპალიტეტის მერია, იურიდიული საქალაქო სამსახური - სხვა "
                   "ადმინისტრაციული სამართალდარღვევა",
        "text": ("თუ ადმინისტრაციული სამართალდარღვევის საქმეზე ადმინისტრაციული საჩივრის განხილვის "
                 "საფუძველზე ზემდგომი ადმინისტრაციული ორგანოს მიერ მიღებული გადაწყვეტილების ჩაბარება "
                 "შესაბამისი პირისთვის ვერ მოხერხდა ან მისი გაგზავნა შეუძლებელია, აღნიშნული გადაწყვეტილება "
                 "(მისი ასლი) ჩაბარებულად მიიჩნევა ამ გადაწყვეტილების ქალაქ თბილისის მუნიციპალიტეტის "
                 "სათანადო უფლებამოსილი ორგანოს ოფიციალურ ვებგვერდზე გამოქვეყნებიდან 30-ე დღეს."),
    },
    "ADMINISTRATIVE": {
        "heading": "სსიპ - თბილისის ტრანსპორტისა და ურბანული განვითარების სააგენტო - ადმინისტრაციული "
                   "სამართალდარღვევა",
        "text": ("ადმინისტრაციული სამართალდარღვევის საქმეზე საჩივრის განხილვის საფუძველზე მიღებული "
                 "დადგენილების კანონმდებლობით განსაზღვრული უფლებამოსილი პირისათვის განმეორებით "
                 "ჩაუბარებლობის შემთხვევაში, დოკუმენტბრუნვის ელექტრონულ პროგრამაში ჩაუბარებლობის შესახებ "
                 "შესაბამისი დოკუმენტის ასახვის შემდეგ, განმეორებით ჩაუბარებელი დადგენილება განთავსდება "
                 "ქალაქ თბილისის მუნიციპალიტეტის სათანადო უფლებამოსილი ორგანოს ოფიციალურ ვებგვერდზე. "
                 "მიღებული დადგენილება კანონმდებლობით განსაზღვრულ უფლებამოსილი პირისათვის ჩაბარებულად "
                 "მიიჩნევა ოფიციალურ ვებგვერდზე გამოქვეყნებიდან 30-ე დღეს."),
    },
}

# Norms found on matsne (current consolidated text, read 2026-12-03). `norm_match` says how far
# the site's notice and the norm agree; the lawyer confirms the version in force on the date.
NORMS = {
    "CONSTRUCTION": {
        "citation": "საქართველოს სივრცის დაგეგმარების, არქიტექტურული და სამშენებლო საქმიანობის კოდექსი, "
                    "მუხლი 128, ნაწილები 1¹ და 1⁴",
        "matsne_doc_id": 4276845, "article": "128", "parts": ["1^1", "1^4"],
        "url": "https://matsne.gov.ge/ka/document/view/4276845",
        "norm_match": ("the code's art. 128(1⁴) states the same 7th-day rule and the later-posting rule; "
                       "note it says posting on the site OR on the city hall's website, the 7 days running "
                       "from the later of the two when they differ"),
    },
    "OTHER": {
        "citation": "საქართველოს ადმინისტრაციულ სამართალდარღვევათა კოდექსი, მუხლი 268², ნაწილი 3",
        "matsne_doc_id": 28216, "article": "268^2", "part": 3,
        "url": "https://matsne.gov.ge/ka/document/view/28216",
        "norm_match": ("the site's notice repeats art. 268²(3) word for word (matsne notes law №1286 of "
                       "17.12.2025 on this article: check the version in force on the publication date)"),
    },
    "ADMINISTRATIVE": {
        "citation": "საქართველოს ადმინისტრაციულ სამართალდარღვევათა კოდექსი, მუხლი 268², ნაწილი 3 (სავარაუდოდ)",
        "matsne_doc_id": 28216, "article": "268^2", "part": 3,
        "url": "https://matsne.gov.ge/ka/document/view/28216",
        "norm_match": ("PROBABLE only: the site's notice does not name a norm; art. 268²(3) gives the same "
                       "30th-day rule for Tbilisi decisions on complaints, and art. 268²(4) leaves the "
                       "publication procedure to the Tbilisi City Assembly (that resolution was not found)"),
    },
}
SERVICE_DAYS = {"CONSTRUCTION": 7, "OTHER": 30, "ADMINISTRATIVE": 30}

DEEMED_SERVICE_CAVEAT = (
    "`deemed_served_on` is computed ONLY per the site's stated rule: the publication date shown by "
    "the site + N days. It applies only if personal service at the complaint's address failed or was "
    "refused. For construction decisions the 7 days run from the LATER of the posting on the "
    "construction site and the web posting — the site shows only the web date, so a later board "
    "posting moves the date. The day-counting convention and the norm version in force on the "
    "publication date must be confirmed by the lawyer; never present this date as certain.")

BODY = "ქალაქ თბილისის მუნიციპალიტეტი — MS DECISIONS (decisions.tbilisi.gov.ge)"
BINDING = ("decision of the higher administrative body on an administrative complaint — appealable in "
           "court; the published row is metadata only (the decision text is not public)")

WARNING = {
    "ka": ("ყურადღება: decisions.tbilisi.gov.ge აქვეყნებს მხოლოდ საჩივრის ნომერს, შედეგს, თარიღებს და "
           "ბრძანების ნომერს — გადაწყვეტილების ტექსტი საჯარო არ არის. ჩაბარებულად მიჩნევის თარიღი "
           "გამოთვლილია მხოლოდ საიტზე მითითებული წესით და საჭიროებს იურისტის გადამოწმებას; "
           "სიაში ჩანაწერის არარსებობა არ ამტკიცებს, რომ გადაწყვეტილება არ არსებობს."),
    "en": ("WARNING: decisions.tbilisi.gov.ge publishes only the complaint number, outcome, dates and "
           "order number — not the decision text. The deemed-service date is computed only from the "
           "rule the site states and must be confirmed by a lawyer; a missing row does not prove that "
           "no decision exists (rows are also removed over time)."),
    "agent_instruction": ("Relay this warning. Quote the deemed-service rule with its source (site URL "
                          "and norm citation), say the computed date is per the site's rule, and never "
                          "give it as the certain start of a time limit."),
}

_CASE_RE = re.compile(r"[0-9A-Za-z/_.\- ]{3,64}")


def _georgia_date(value) -> Optional[str]:
    """'2026-12-02T14:00:05.194+00:00' → '2026-12-02' in Georgia time (UTC+4); None if unparseable."""
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        m = re.match(r"(\d{4}-\d{2}-\d{2})", value)
        return m.group(1) if m else None
    if dt.tzinfo is None:
        return dt.date().isoformat()
    return dt.astimezone(GEORGIA_TZ).date().isoformat()


def _mask(number: str) -> str:
    return "*" * (len(number) - 4) + number[-4:]


def _scrub(obj, secret: str, masked: str):
    if isinstance(obj, str):
        return obj.replace(secret, masked) if secret and secret in obj else obj
    if isinstance(obj, list):
        return [_scrub(o, secret, masked) for o in obj]
    if isinstance(obj, dict):
        return {k: _scrub(v, secret, masked) for k, v in obj.items()}
    return obj


def _rules() -> dict:
    return {t: {"type_label": TYPE_LABELS[t], "days": SERVICE_DAYS[t],
                "site_notice_heading": SITE_NOTICES[t]["heading"],
                "site_rule_quote": SITE_NOTICES[t]["text"], "source_url": SITE,
                "norm": NORMS[t]} for t in TYPES.values()}


def _is_int(v, lo: int = 1, hi: Optional[int] = None) -> bool:
    return (isinstance(v, int) and not isinstance(v, bool) and v >= lo
            and (hi is None or v <= hi))


def _iso_day(value, name: str):
    """'' → (None, None); a valid date → (date, None); else (None, error message).
    Accepts YYYY-MM-DD, DD.MM.YYYY, DD/MM/YYYY, DD-MM-YYYY."""
    s = str(value or "").strip()
    if not s:
        return None, None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).date(), None
        except ValueError:
            continue
    return None, f"{name} must be a date (YYYY-MM-DD or DD.MM.YYYY), got {value!r}"


def _georgia_midnight_utc(d: date) -> datetime:
    """00:00 of `d` in Georgia (UTC+4), as an aware UTC datetime."""
    return datetime(d.year, d.month, d.day, tzinfo=GEORGIA_TZ).astimezone(timezone.utc)


def _utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def _georgia_datetime(value) -> Optional[str]:
    """'2024-03-06T15:00:00.000Z' → '2024-03-06T19:00' (Georgia local time); None if unparseable."""
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00").replace("+0000", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.strftime("%Y-%m-%dT%H:%M")
    return dt.astimezone(GEORGIA_TZ).strftime("%Y-%m-%dT%H:%M")


def _ge_text(val, limit: Optional[int] = None) -> str:
    """Text of the platform's multilingual fields: {"ge","en"}, or a list of
    {"formType", "value": {"ge","en"}} paragraphs (HTML allowed). Georgian first, else English."""
    parts = []
    if isinstance(val, dict):
        if "value" in val and isinstance(val["value"], dict):
            val = val["value"]
        s = val.get("ge") or val.get("en") or ""
        parts.append(s if isinstance(s, str) else "")
    elif isinstance(val, list):
        for p in val:
            parts.append(_ge_text(p))
    elif isinstance(val, str):
        parts.append(val)
    text = "\n".join(p for p in parts if p)
    if "<" in text and ">" in text:
        text = _html_to_text(text)
    text = re.sub(r"[ \t ⁣​]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    if limit and len(text) > limit:
        text = text[:limit].rstrip() + " …"
    return text


def _file_url(file_id) -> Optional[str]:
    if isinstance(file_id, str) and re.fullmatch(r"[0-9a-f]{24}", file_id):
        return f"{API}/storage/download/promise/main/{file_id}"
    return None


def _clean_name(name) -> Optional[str]:
    """A file name, unless it is the storage's mojibake (U+FFFD runs)."""
    if isinstance(name, str) and name.strip() and "�" not in name:
        return name.strip()
    return None


def _web_mercator_to_latlon(pin):
    """[x, y] in EPSG:3857 → (lat, lon) rounded to 6 decimals; None if not a plausible pair."""
    if not (isinstance(pin, (list, tuple)) and len(pin) == 2
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in pin)):
        return None
    x, y = pin
    r = 6378137.0
    lon = x / r * 180 / math.pi
    lat = (2 * math.atan(math.exp(y / r)) - math.pi / 2) * 180 / math.pi
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return round(lat, 6), round(lon, 6)


def _page_meta(total: Optional[int], page: int, limit: int, rows: int) -> dict:
    """total / total_pages / has_more computed by the wrapper (the API's page.number is junk:
    it is total / size, a fraction)."""
    if not isinstance(total, int):
        return {"total": None, "total_pages": None, "has_more": rows == limit, "complete": False}
    pages = math.ceil(total / limit) if limit else 0
    return {"total": total, "total_pages": pages, "has_more": page < pages,
            "complete": pages <= 1 and page == 1}


class _MunicipalBase(_AgencyBase):
    """Shared transport for api.municipal.gov.ge: browser-consistent headers with the calling
    site's Origin, pacing >= 1 s (one request at a time), 4xx never retried, network errors and
    429/502/503/504 retried once. Errors: {"error", "error_code", "http_status"?}."""

    BASE = API
    ORIGIN = "https://msda.ge"
    KIND = "municipal_platform"

    def __init__(self, rate_limit: float = 1.0):
        super().__init__(rate_limit)
        self._cache = {}   # key → (stored_at, value)

    # ── transport ───────────────────────────────────────────────

    def _fetch_raw(self, url: str, body: Optional[dict] = None, retries: int = 1,
                   accept: str = "application/json, text/plain, */*"):
        """→ (text, None) or (None, error dict)."""
        hdrs = {"User-Agent": self.UA, "Accept": accept, "Accept-Language": "ka,en;q=0.9",
                "Origin": self.ORIGIN, "Referer": self.ORIGIN + "/"}
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs["Content-Type"] = "application/json; charset=utf-8"
        for attempt in range(retries + 1):
            self._wait_rate_limit()
            try:
                req = urllib.request.Request(url, data=data, headers=hdrs,
                                             method="POST" if data is not None else "GET")
                with urllib.request.urlopen(req, timeout=40) as resp:
                    return resp.read().decode("utf-8", "replace"), None
            except urllib.error.HTTPError as e:
                try:
                    detail = e.read().decode("utf-8", "replace")
                except Exception:  # noqa: BLE001
                    detail = ""
                keyword = self._api_keyword(detail)
                if e.code in (502, 503, 504, 429) and attempt < retries:
                    time.sleep(1 + attempt)
                    continue
                return None, {"error": f"HTTP {e.code}: {e.reason}" + (f" ({keyword})" if keyword else ""),
                              "error_code": "bad_input" if e.code == 400 else "http_error",
                              "http_status": e.code, "api_keyword": keyword or None}
            except Exception as e:  # noqa: BLE001 — network errors
                if attempt < retries:
                    time.sleep(1 + attempt)
                    continue
                return None, {"error": f"{type(e).__name__}: {e}", "error_code": "network_error"}
        return None, {"error": "no answer", "error_code": "network_error"}

    def _call(self, path: str, params: Optional[dict] = None, body: Optional[dict] = None,
              retries: int = 1) -> dict:
        """JSON call → parsed dict, or {"error", "error_code", "http_status"?}."""
        url = (path if path.startswith("http") else API + path) + (
            "?" + urllib.parse.urlencode(params) if params else "")
        raw, err = self._fetch_raw(url, body=body, retries=retries)
        if err:
            if err.get("api_keyword") is None:
                err.pop("api_keyword", None)
            return err
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {"error": "the API answered something that is not JSON", "error_code": "layout_changed",
                    "raw": raw[:200]}
        if isinstance(parsed, dict) and parsed.get("errors"):
            kw = self._api_keyword(raw)
            return {"error": f"API error: {kw or 'unknown'}", "error_code": "api_error",
                    "api_keyword": kw or None}
        if not isinstance(parsed, dict):
            return {"error": "unexpected JSON shape", "error_code": "layout_changed"}
        return parsed

    @staticmethod
    def _api_keyword(raw: str) -> str:
        try:
            errs = json.loads(raw).get("errors") or []
            return ", ".join(str(e.get("keyword")) for e in errs if isinstance(e, dict) and e.get("keyword"))
        except Exception:  # noqa: BLE001
            return ""

    def _cached(self, key, ttl: float):
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < ttl:
            return hit[1]
        return None

    def _store(self, key, value):
        if len(self._cache) > 128:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = (time.monotonic(), value)
        return value

    @staticmethod
    def _data(res: dict):
        r = res.get("result") if isinstance(res, dict) else None
        return r.get("data") if isinstance(r, dict) else None

    def _fail(self, msg: str, code: str = "bad_input") -> dict:
        return {"error": msg, "error_code": code, "warning": self.WARNING}


class TbilisiComplaintDecisionsAPI(_MunicipalBase):
    """decisions.tbilisi.gov.ge — published decisions on administrative complaints (Tbilisi)."""

    BASE = API
    ORIGIN = SITE.rstrip("/")
    BODY = BODY
    KIND = "administrative_body"
    BINDING = BINDING
    WARNING = WARNING

    def __init__(self, rate_limit: float = 1.0):
        super().__init__(rate_limit)

    # ── parsing ─────────────────────────────────────────────────

    def _row(self, r: dict) -> dict:
        tkey = (r.get("type") or {}).get("key") if isinstance(r.get("type"), dict) else r.get("type")
        rkey = (r.get("result") or {}).get("key") if isinstance(r.get("result"), dict) else r.get("result")
        published = _georgia_date(r.get("createDate"))
        days = SERVICE_DAYS.get(tkey)
        served = None
        if published and days:
            served = (date.fromisoformat(published) + timedelta(days=days)).isoformat()
        rgeo = (r.get("result") or {}).get("geo") if isinstance(r.get("result"), dict) else None
        return self._item(
            id=r.get("id"),
            title=f"საჩივარი №{r.get('caseNo') or '?'} — {rgeo or RESULT_LABELS.get(rkey, rkey or '')}",
            date=_georgia_date(r.get("orderDate")) or "",
            number=r.get("orderNo") or "",
            url=SITE,
            doc_type="ბრძანება / დადგენილება (ადმინისტრაციულ საჩივარზე)",
            case_no=r.get("caseNo"),
            type=tkey,
            type_label=TYPE_LABELS.get(tkey) or ((r.get("type") or {}).get("geo") if isinstance(r.get("type"), dict) else None),
            result=rkey,
            result_label=rgeo or RESULT_LABELS.get(rkey),
            order_no=r.get("orderNo"),
            order_date=_georgia_date(r.get("orderDate")),
            published_on=published,
            deemed_served_on=served,
            deemed_service_basis=("per the site's stated rule (see deemed_service_rules[type]); "
                                  "not verified for this decision") if served else None,
            document_public=False,
        )

    # ── public methods ──────────────────────────────────────────

    def search(self, types: Optional[list] = None, page: int = 1, limit: int = 20,
               sort: str = "published", order: str = "desc") -> dict:
        """
        The published list, newest first by default.

        types: any of "construction", "other", "administrative" (None / [] = all).
        page: 1-based. limit: 1..50. sort: "published" (the site's publication date, createDate)
        or "order_date" (date of the decision). order: "desc" | "asc".

        Returns {total, total_pages, page, page_size, has_more, complete, items, types, sort, order,
        deemed_service_rules, deemed_service_caveat, source_url, warning}. Each item: id, case_no,
        type, type_label, result, result_label, order_no, order_date, published_on,
        deemed_served_on (per the site's rule), document_public=False, + the common agency
        fields (authority_level 1, kind, binding, url). No server-side filter exists for the case
        number or a date range (unknown filters are silently ignored by the API).
        """
        if isinstance(types, str):
            types = [t for t in re.split(r"[,\s]+", types) if t]
        keys = []
        for t in types or []:
            k = TYPES.get(str(t).strip().lower())
            if not k:
                return self._err(f"unknown type {t!r}; use any of {sorted(TYPES)}")
            if k not in keys:
                keys.append(k)
        if not isinstance(page, int) or isinstance(page, bool) or page < 1:
            return self._err(f"page must be an integer >= 1, got {page!r}")
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_LIMIT:
            return self._err(f"limit must be an integer 1..{MAX_LIMIT}, got {limit!r}")
        if sort not in SORTS:
            return self._err(f"sort must be one of {sorted(SORTS)}, got {sort!r}")
        if order not in ("desc", "asc"):
            return self._err(f"order must be 'desc' or 'asc', got {order!r}")
        body = {"data": {"typeList": keys} if keys else {},
                "paging": {"page": page - 1, "size": limit},
                "sort": [{"property": SORTS[sort], "direction": order}]}
        res = self._call("/ad/public/all", body=body)
        if "error" in res:
            return {**res, "warning": WARNING}
        data = (res.get("result") or {}).get("data")
        if not isinstance(data, dict) or not isinstance(data.get("content"), list):
            return self._err("the list answer has no result.data.content — layout changed",
                             "layout_changed")
        rows = [self._row(r) for r in data["content"] if isinstance(r, dict)]
        total = data.get("totalElements")
        total_pages = data.get("totalPages")
        last = bool(data.get("last", True))
        out = {
            "source": "decisions.tbilisi.gov.ge", "total": total, "total_pages": total_pages,
            "page": page, "page_size": limit, "has_more": not last, "complete": last and page == 1,
            "items": rows, "types": [k.lower() for k in keys] or sorted(TYPES), "sort": sort, "order": order,
            "deemed_service_rules": _rules(), "deemed_service_caveat": DEEMED_SERVICE_CAVEAT,
            "source_url": SITE, "warning": WARNING,
        }
        if not rows and total and page > 1:
            out["note"] = f"page {page} is past the end ({total_pages} pages of {limit})"
        return out

    def lookup(self, case_no: str, code: str) -> dict:
        """
        The site's own search: complaint number (exactly as on the complaint / decision, e.g.
        "19/01261751764-16") + the complainant's personal number (11 digits), an organisation's
        ID code (9 digits) or the personal number of a homeowners' association chair. Both are
        required by the site.

        Returns {found, match: "id_confirmed", items, code_masked, case_no, deemed_service_rules,
        deemed_service_caveat, source_url, warning (registry personal-data warning + this
        source's)}. The queried code is masked everywhere in the output.

        NOTE: the shape of a real hit is UNVERIFIED (no valid test code was available); the
        site's page treats the answer as a list or a single object with the list's row fields.
        Rows are parsed defensively: the known list-row fields are returned, any other keys are
        listed by NAME only in `unparsed_fields` (values withheld — they may be personal data).
        """
        case_no = str(case_no or "").strip()
        if not case_no or not _CASE_RE.fullmatch(case_no):
            return self._err("case_no is required: the complaint number as printed, e.g. "
                             "'19/01261751764-16' (3-64 characters: digits, letters, / - . _)")
        digits, kind = _ident(code)
        if not digits:
            return self._err(kind)
        masked = _mask(digits)
        res = self._call("/ad/public/search", params={"code": digits, "caseNo": case_no})
        if "error" in res:
            return _scrub({**res, "warning": self._lookup_warning()}, digits, masked)
        data = (res.get("result") or {}).get("data") if isinstance(res.get("result"), dict) else None
        if data is None:
            rows_raw = []
        elif isinstance(data, list):
            rows_raw = data
        elif isinstance(data, dict):
            rows_raw = data.get("content") if isinstance(data.get("content"), list) else [data]
        else:
            return _scrub(self._err("unexpected lookup answer shape — layout changed", "layout_changed"),
                          digits, masked)
        known = {"id", "caseNo", "type", "orderDate", "result", "createDate", "fileId", "fileName",
                 "bucketName", "orderNo"}
        items = []
        for r in rows_raw:
            if not isinstance(r, dict):
                continue
            it = self._row(r)
            it["match"] = "id_confirmed"
            extra = sorted(k for k in r if k not in known)
            if extra:
                it["unparsed_fields"] = extra
            items.append(it)
        out = {"source": "decisions.tbilisi.gov.ge", "found": bool(items), "match": "id_confirmed",
               "case_no": case_no, "code_masked": masked, "code_kind": kind, "items": items,
               "deemed_service_rules": _rules(), "deemed_service_caveat": DEEMED_SERVICE_CAVEAT,
               "source_url": SITE, "warning": self._lookup_warning()}
        if not items:
            out["note"] = ("no published decision for this complaint number + code. Not proof that no "
                           "decision exists: it may have been served in person, not published yet, removed, "
                           "or the number / code may differ from the complaint's.")
        return _scrub(out, digits, masked)

    # ── helpers ─────────────────────────────────────────────────

    @staticmethod
    def _lookup_warning() -> dict:
        return {"ka": WARNING["ka"] + " " + REGISTRY_WARNING["ka"],
                "en": WARNING["en"] + " " + REGISTRY_WARNING["en"],
                "agent_instruction": WARNING["agent_instruction"] + " " + REGISTRY_WARNING["agent_instruction"]}

    @staticmethod
    def _err(msg: str, code: str = "bad_input") -> dict:
        return {"error": msg, "error_code": code, "warning": WARNING}


# ══════════════════════════════════════════════════════════════════
# msda.ge — the agency's own site
# ══════════════════════════════════════════════════════════════════

MSDA_SITE = "https://msda.ge"
# content type → (page URL template on msda.ge, Georgian label of the site's section)
MSDA_TYPES = {
    "LEGALACT": ("/about-us/legal-act?id={id}", "სამართლებრივი აქტები"),
    "PUBLICINFO": ("/public-info?id={id}", "საჯარო ინფორმაცია"),
    "REPORT": ("/about-us/report?id={id}", "ანგარიშები"),
    "NEWS": ("/news/{id}", "სიახლეები"),
    "PRODUCT": ("/products/{id}", "პროდუქტები"),
    "SERVICE": ("/services?id={id}", "სერვისები"),
    "VACANCY": ("/about-us/vacancy?id={id}", "ვაკანსიები"),
    "PROJECT": ("/projects?id={id}", "პროექტები"),
}
MSDA_BODY = "ა(ა)იპ მუნიციპალური სერვისების განვითარების სააგენტო (msda.ge)"
MSDA_WARNING = {
    "ka": ("msda.ge არის სააგენტოს ვებგვერდი: სიახლეები, პროდუქტების აღწერა და სააგენტოს აქტები. "
           "აქტის ოფიციალური ტექსტი — matsne.gov.ge ან თავად დოკუმენტი; სიის სისრულე არ არის გარანტირებული."),
    "en": ("msda.ge is the agency's own website (news, product descriptions, its internal acts and "
           "reports). It is a reference source, not an official register; normative acts are official "
           "on matsne.gov.ge. Lists may be incomplete or edited by the agency at any time."),
    "agent_instruction": ("Cite the item's page URL and date; for a normative act prefer the matsne "
                          "text. File names come from the site's own metadata."),
}
_HEX24 = re.compile(r"[0-9a-f]{24}")


class MsdaSiteAPI(_MunicipalBase):
    """msda.ge — content of the Municipal Services Development Agency's site (anonymous CMS API).

    Not wrapped: the contact / vacancy e-mail forms (reCAPTCHA v3, a write action)."""

    ORIGIN = MSDA_SITE
    BODY = MSDA_BODY
    BINDING = "information published by the agency — not a decision, not an official register"
    WARNING = MSDA_WARNING
    MAX_LIMIT = 50
    CENTRES_TTL = 6 * 3600
    SEARCH_TTL = 1800

    # ── parsing ─────────────────────────────────────────────────

    @staticmethod
    def _files(d: dict) -> list:
        """media.files[] with a readable name: the item's own fileName, else the old-media entry
        (same position / same size), else the stored name when it is not mojibake."""
        media = d.get("media") if isinstance(d.get("media"), dict) else {}
        files = [f for f in (media.get("files") or []) if isinstance(f, dict)]
        old = [f for f in ((d.get("oldMedia") or {}).get("files") or []) if isinstance(f, dict)] \
            if isinstance(d.get("oldMedia"), dict) else []
        out = []
        for i, f in enumerate(files):
            meta = f.get("fileMeta") if isinstance(f.get("fileMeta"), dict) else {}
            size = meta.get("size") if isinstance(meta.get("size"), int) else None
            name = None
            fn = f.get("fileName")
            if isinstance(fn, list) and fn:
                name = _clean_name(_ge_text(fn[0]))
            elif isinstance(fn, (dict, str)):
                name = _clean_name(_ge_text(fn))
            if not name:
                same = [o for o in old if size is not None and o.get("size") == size]
                cand = same[0] if len(same) == 1 else (old[i] if len(old) == len(files) else None)
                name = _clean_name((cand or {}).get("name"))
            if not name:
                name = _clean_name(meta.get("name"))
            out.append({"file_id": f.get("id"), "name": name, "size": size,
                        "mime_type": meta.get("mimeType"), "url": _file_url(f.get("id"))})
        return out

    def _row(self, d: dict, full: bool = False) -> dict:
        typ = d.get("type") if isinstance(d.get("type"), str) else None
        tmpl = MSDA_TYPES.get(typ, ("/", ""))[0]
        iid = d.get("_id")
        add = d.get("additionalInfo") if isinstance(d.get("additionalInfo"), dict) else {}
        rec = d.get("record") if isinstance(d.get("record"), dict) else {}
        when = add.get("date") or rec.get("createdAt")
        media = d.get("media") if isinstance(d.get("media"), dict) else {}
        photos = [p.get("id") for p in (media.get("photos") or []) if isinstance(p, dict)]
        item = self._item(
            id=iid, title=_ge_text(d.get("title")), date=_georgia_date(when) or "",
            url=MSDA_SITE + tmpl.format(id=iid) if iid else MSDA_SITE,
            doc_type=MSDA_TYPES.get(typ, ("", typ or ""))[1],
            content_type=typ,
            subtitle=_ge_text(d.get("subTitle")) or None,
            text=_ge_text(d.get("description"), None if full else 600),
            link=add.get("link") if isinstance(add.get("link"), str) else None,
            status=add.get("status") if isinstance(add.get("status"), str) else None,
            files=self._files(d),
            photos=[u for u in (_file_url(p) for p in photos[: (20 if full else 3)]) if u],
            api_url=f"{API}/msda/web/item/{iid}" if iid else None,
        )
        pdfs = [f["url"] for f in item["files"] if (f.get("mime_type") or "").endswith("pdf") and f.get("url")]
        item["pdf_url"] = pdfs[0] if pdfs else None
        if not full:
            item["text_truncated"] = len(_ge_text(d.get("description"))) > 600
        return item

    @staticmethod
    def _type(content_type) -> Optional[str]:
        t = str(content_type or "").strip().upper().replace("_", "").replace(" ", "")
        aliases = {"LEGALACTS": "LEGALACT", "ACTS": "LEGALACT", "REPORTS": "REPORT", "PRODUCTS": "PRODUCT",
                   "SERVICES": "SERVICE", "VACANCIES": "VACANCY", "PROJECTS": "PROJECT",
                   "PUBLICINFORMATION": "PUBLICINFO"}
        t = aliases.get(t, t)
        return t if t in MSDA_TYPES else None

    # ── public methods ──────────────────────────────────────────

    def content(self, content_type: str, page: int = 1, limit: int = 20) -> dict:
        """
        One section of msda.ge, newest first (the site's own order).

        content_type: LEGALACT (the agency's charter / internal rules), PUBLICINFO, REPORT, NEWS,
        PRODUCT (the agency's systems: MS Taxi, MS Parking …), SERVICE, VACANCY, PROJECT.
        page: 1-based; limit 1..50.

        Returns {source, content_type, total, total_pages, page, page_size, has_more, complete,
        items, warning}. Item: id, title, date (Georgia), url (msda.ge page), content_type,
        subtitle, text (600 chars, `text_truncated`), link, status, files [{file_id, name, size,
        mime_type, url}], photos [url], pdf_url, api_url + the common fields.
        """
        typ = self._type(content_type)
        if not typ:
            return self._fail(f"unknown content_type {content_type!r}; use one of {sorted(MSDA_TYPES)}")
        if not _is_int(page):
            return self._fail(f"page must be an integer >= 1, got {page!r}")
        if not _is_int(limit, 1, self.MAX_LIMIT):
            return self._fail(f"limit must be an integer 1..{self.MAX_LIMIT}, got {limit!r}")
        res = self._call("/msda/web/item/find", params={"page": page - 1, "size": limit},
                         body={"data": {"type": typ}})
        if "error" in res:
            return {**res, "warning": self.WARNING}
        data = self._data(res)
        if not isinstance(data, list):
            return self._fail("the list answer has no result.data list — layout changed", "layout_changed")
        pg = (res.get("result") or {}).get("page") or {}
        rows = [self._row(d) for d in data if isinstance(d, dict)]
        meta = _page_meta(pg.get("total") if isinstance(pg, dict) else None, page, limit, len(rows))
        out = {"source": "msda.ge", "content_type": typ, **meta, "page": page, "page_size": limit,
               "items": rows, "warning": self.WARNING}
        if not rows and meta["total"] and page > 1:
            out["note"] = f"page {page} is past the end ({meta['total_pages']} pages of {limit})"
        return out

    def search(self, term: str, page: int = 1, limit: int = 20) -> dict:
        """
        The site's search box (every section). The API returns ALL matches at once; this wrapper
        pages them locally (one request per term, cached 30 min).

        Returns {source, term, total, total_pages, page, page_size, has_more, complete, items,
        warning}; items as in content().
        """
        term = re.sub(r"\s+", " ", str(term or "")).strip()
        if not 2 <= len(term) <= 100:
            return self._fail("term must be 2..100 characters")
        if not _is_int(page):
            return self._fail(f"page must be an integer >= 1, got {page!r}")
        if not _is_int(limit, 1, self.MAX_LIMIT):
            return self._fail(f"limit must be an integer 1..{self.MAX_LIMIT}, got {limit!r}")
        key = ("search", term.lower())
        data = self._cached(key, self.SEARCH_TTL)
        if data is None:
            res = self._call("/msda/web/item/search", body={"data": {"term": term}})
            if "error" in res:
                return {**res, "warning": self.WARNING}
            data = self._data(res)
            if not isinstance(data, list):
                return self._fail("the search answer has no result.data list — layout changed",
                                  "layout_changed")
            self._store(key, data)
        total = len(data)
        chunk = data[(page - 1) * limit: page * limit]
        rows = [self._row(d) for d in chunk if isinstance(d, dict)]
        return {"source": "msda.ge", "term": term, **_page_meta(total, page, limit, len(rows)),
                "page": page, "page_size": limit, "items": rows,
                "paging": "local (the site returns every match in one answer)", "warning": self.WARNING}

    def item(self, item_id: str) -> dict:
        """One item with its full text and all files. item_id: the 24-hex id from content() /
        search(). An unknown id is error_code "not_found" (the API answers data: null)."""
        iid = str(item_id or "").strip().lower()
        if not _HEX24.fullmatch(iid):
            return self._fail("item_id must be the 24-character hex id from msda_content / msda_search")
        res = self._call(f"/msda/web/item/{iid}")
        if "error" in res:
            if res.get("http_status") == 500:
                return {**res, "error_code": "not_found", "warning": self.WARNING}
            return {**res, "warning": self.WARNING}
        data = self._data(res)
        if data is None:
            return self._fail(f"no msda.ge item with id {iid}", "not_found")
        if not isinstance(data, dict):
            return self._fail("unexpected item answer — layout changed", "layout_changed")
        return {"source": "msda.ge", "item": self._row(data, full=True), "warning": self.WARNING}

    def service_centres(self) -> dict:
        """
        The MSDA service centres in Tbilisi (name, address, phone, e-mail, coordinates).

        The site has no API for them: the list is hard-coded in the JavaScript chunk of its
        /service-centers page. This method reads it LIVE (home page → main bundle → chunk id of
        ServiceCentersModule → runtime hash → chunk), 4 requests, cached 6 h. If the pattern is
        gone the answer is error_code "layout_changed" — never a stale copy.
        """
        hit = self._cached("centres", self.CENTRES_TTL)
        if hit is not None:
            return hit
        home, err = self._fetch_raw(MSDA_SITE + "/", accept="text/html,*/*")
        if err:
            return {**err, "warning": self.WARNING}
        main = re.search(r'src="(main\.[0-9a-f]+\.js)"', home)
        runtime = re.search(r'src="(runtime\.[0-9a-f]+\.js)"', home)
        if not main or not runtime:
            return self._fail("msda.ge home page: main / runtime bundle not found — layout changed",
                              "layout_changed")
        main_js, err = self._fetch_raw(f"{MSDA_SITE}/{main.group(1)}", accept="*/*")
        if err:
            return {**err, "warning": self.WARNING}
        m = re.search(r"\.e\((\d+)\)\.then\(\w+\.bind\(\w+,\d+\)\)\.then\(\(?\w+\)?=>\w+\.ServiceCentersModule\)",
                      main_js)
        if not m:
            return self._fail("ServiceCentersModule chunk not found in the main bundle — layout changed",
                              "layout_changed")
        chunk_id = m.group(1)
        rt_js, err = self._fetch_raw(f"{MSDA_SITE}/{runtime.group(1)}", accept="*/*")
        if err:
            return {**err, "warning": self.WARNING}
        h = re.search(r"[{,]" + chunk_id + r':"([0-9a-f]+)"', rt_js)
        if not h:
            return self._fail(f"hash of chunk {chunk_id} not found in the runtime — layout changed",
                              "layout_changed")
        chunk_url = f"{MSDA_SITE}/{chunk_id}.{h.group(1)}.js"
        chunk, err = self._fetch_raw(chunk_url, accept="*/*")
        if err:
            return {**err, "warning": self.WARNING}
        items = self.parse_service_centres(chunk)
        if not items:
            return self._fail("no service-centre entries in the page's chunk — layout changed",
                              "layout_changed")
        out = {"source": "msda.ge", "total": len(items), "items": items,
               "page_url": MSDA_SITE + "/service-centers", "read_from": chunk_url,
               "note": ("read live from the site's JavaScript (the page has no API); the list is the "
                        "one the page shows today"),
               "warning": self.WARNING}
        return self._store("centres", out)

    _CENTRE_RE = re.compile(
        r'\{icon:"([^"]*)",name:"([^"]*)",adress:"([^"]*)",phone:"([^"]*)",email:"([^"]*)",'
        r'location:\{position:\{lat:(-?[\d.]+),lng:(-?[\d.]+)\},title:"([^"]*)"\}\}')

    @classmethod
    def parse_service_centres(cls, js: str) -> list:
        def dec(s):
            try:
                return json.loads('"' + s + '"').strip()
            except ValueError:
                return s.strip()
        out = []
        for icon, name, addr, phone, email, lat, lng, title in cls._CENTRE_RE.findall(js or ""):
            out.append({"name": dec(name), "address": dec(addr), "phone": dec(phone) or None,
                        "email": dec(email) or None, "lat": float(lat), "lon": float(lng),
                        "title_en": dec(title) or None,
                        "photo_url": (MSDA_SITE + dec(icon)) if icon.startswith("/") else None})
        return out


# ══════════════════════════════════════════════════════════════════
# calendar.ms.gov.ge — events published by municipalities
# ══════════════════════════════════════════════════════════════════

CAL_SITE = "https://calendar.ms.gov.ge"
CAL_MUNICIPALITIES_URL = CAL_SITE + "/assets/files/municipalities.json"
CAL_WARNING = {
    "ka": ("calendar.ms.gov.ge — მუნიციპალიტეტების მიერ გამოქვეყნებული ღონისძიებები; საინფორმაციო "
           "წყარო, ცვლილება შესაძლებელია. ორგანიზატორის საკონტაქტო პირის მონაცემები არ ბრუნდება."),
    "en": ("calendar.ms.gov.ge lists events published by municipalities — information only; dates and "
           "places may change. The API also exposes the publishing employee's and the contact "
           "person's personal data: Ordo drops it (only the organiser's name is kept)."),
    "agent_instruction": "Cite the event's api_url / site and say the data is what the municipality published.",
}


class MunicipalCalendarAPI(_MunicipalBase):
    """calendar.ms.gov.ge — published events of Georgian municipalities (MS CALENDAR).

    PERSONAL DATA: the API returns the author's account (personal number, birth date, phone,
    e-mail) and the contact person's name / phone / e-mail with every event — none of it is
    returned here. Not wrapped: POST /guest/calendar/event/{id} (it increments the view counter)."""

    ORIGIN = CAL_SITE
    BODY = "მუნიციპალიტეტები — MS CALENDAR (calendar.ms.gov.ge)"
    BINDING = "information published by a municipality — not an administrative act"
    WARNING = CAL_WARNING
    MAX_LIMIT = 50
    MAX_MUNICIPALITIES = 80
    LIST_TTL = 24 * 3600
    SEARCH_TTL = 1800

    # ── reference lists ─────────────────────────────────────────

    def _municipalities_map(self):
        """→ ({id: name}, None) or (None, error)."""
        hit = self._cached("munis", self.LIST_TTL)
        if hit is not None:
            return hit, None
        raw, err = self._fetch_raw(CAL_MUNICIPALITIES_URL)
        if err:
            return None, err
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return None, {"error": "municipalities.json is not JSON — layout changed",
                          "error_code": "layout_changed"}
        if not isinstance(data, dict) or not data:
            return None, {"error": "municipalities.json has an unexpected shape — layout changed",
                          "error_code": "layout_changed"}
        out = {}
        for k, v in data.items():
            if isinstance(v, dict):
                cid = v.get("clientId", k)
                try:
                    out[int(cid)] = {"name": v.get("name"), "disabled": bool(v.get("disabled"))}
                except (TypeError, ValueError):
                    continue
        if not out:
            return None, {"error": "municipalities.json lists no municipality — layout changed",
                          "error_code": "layout_changed"}
        return self._store("munis", out), None

    def municipalities(self) -> dict:
        """The municipality list the calendar's picker uses: [{id, name, disabled}]. The same ids
        are the `clientId` of MS INFRASTRUCTURE and MS IDEA (Tbilisi 41)."""
        m, err = self._municipalities_map()
        if err:
            return {**err, "warning": self.WARNING}
        items = [{"id": k, "name": v["name"], "disabled": v["disabled"]}
                 for k, v in sorted(m.items(), key=lambda kv: kv[1]["name"] or "")]
        return {"source": "calendar.ms.gov.ge", "total": len(items), "items": items,
                "source_url": CAL_MUNICIPALITIES_URL, "warning": self.WARNING}

    def categories(self) -> dict:
        """Event categories: [{id, name}] (cached 24 h)."""
        hit = self._cached("cats", self.LIST_TTL)
        if hit is not None:
            return hit
        res = self._call("/guest/calendar/event/categories/all", body={})
        if "error" in res:
            return {**res, "warning": self.WARNING}
        data = self._data(res)
        if not isinstance(data, list):
            return self._fail("categories answer has no list — layout changed", "layout_changed")
        items = [{"id": c.get("_id"), "name": c.get("name")} for c in data if isinstance(c, dict)]
        return self._store("cats", {"source": "calendar.ms.gov.ge", "total": len(items), "items": items,
                                    "warning": self.WARNING})

    # ── parsing ─────────────────────────────────────────────────

    def _event(self, e: dict, munis: Optional[dict], full: bool = False) -> dict:
        eid = e.get("_id")
        addr = e.get("address") if isinstance(e.get("address"), dict) else {}
        dt = e.get("date") if isinstance(e.get("date"), dict) else {}
        flows = e.get("flows") if isinstance(e.get("flows"), dict) else {}
        contact = e.get("contact") if isinstance(e.get("contact"), dict) else {}
        media = e.get("media") if isinstance(e.get("media"), dict) else {}
        before = media.get("before") if isinstance(media.get("before"), dict) else {}
        try:
            cid = int(e.get("clientId"))
        except (TypeError, ValueError):
            cid = None
        ll = _web_mercator_to_latlon(addr.get("pin"))
        start = _georgia_datetime(dt.get("startDate"))
        images = [_file_url(i.get("id")) for i in (before.get("images") or []) if isinstance(i, dict)]
        files = []
        for f in before.get("files") or []:
            if isinstance(f, dict):
                meta = f.get("fileMeta") if isinstance(f.get("fileMeta"), dict) else {}
                files.append({"name": _clean_name(meta.get("name")), "url": _file_url(f.get("id"))})
        return self._item(
            id=eid, title=_ge_text(e.get("title")),
            date=(start or "")[:10],
            url=CAL_SITE + "/",
            doc_type="ღონისძიება",
            starts_at=start, ends_at=_georgia_datetime(dt.get("endDate")),
            municipality_id=cid,
            municipality=(munis or {}).get(cid, {}).get("name") if cid is not None else None,
            address=_ge_text(addr.get("addressStr")) or None,
            cadastral_code=addr.get("cadCode") if isinstance(addr.get("cadCode"), str) else None,
            lat=ll[0] if ll else None, lon=ll[1] if ll else None,
            organiser=_ge_text(contact.get("organiser")) or None,
            categories=[c.get("name") for c in (e.get("categories") or []) if isinstance(c, dict)],
            state=e.get("state"),
            published_on=_georgia_date(flows.get("publishDate")),
            views=e.get("seen") if isinstance(e.get("seen"), int) else None,
            text=_ge_text(e.get("description"), None if full else 500),
            images=[u for u in images if u][: (20 if full else 2)],
            files=[f for f in files if f["url"]],
            api_url=f"{API}/guest/calendar/event/{eid}" if eid else None,
        )

    # ── public methods ──────────────────────────────────────────

    def events(self, municipality_ids, date_from: str = "", date_to: str = "", page: int = 1,
               limit: int = 20) -> dict:
        """
        Published events of one or more municipalities, optionally within a date range.

        municipality_ids: an id or a list of ids from municipalities() (Tbilisi 41, Kutaisi 110,
        Rustavi 2748), or "all". REQUIRED — the API returns nothing without it.
        date_from / date_to: YYYY-MM-DD (Georgia days, inclusive); either may be left empty.
        page: 1-based; limit 1..50.

        Returns {source, municipality_ids, date_from, date_to, total, total_pages, page,
        page_size, has_more, complete, items, warning}. Item: id, title, starts_at / ends_at
        (Georgia local time), municipality_id, municipality, address, cadastral_code, lat, lon,
        organiser, categories, state, published_on, views, text (500 chars), images, files,
        api_url.
        """
        munis, err = self._municipalities_map()
        if err:
            return {**err, "warning": self.WARNING}
        if isinstance(municipality_ids, str) and municipality_ids.strip().lower() == "all":
            ids = sorted(munis)
        else:
            raw = municipality_ids if isinstance(municipality_ids, (list, tuple)) else [municipality_ids]
            ids = []
            for v in raw:
                if isinstance(v, str) and v.strip().isdigit():
                    v = int(v.strip())
                if not _is_int(v):
                    return self._fail(f"municipality id must be a positive integer, got {v!r}")
                if v not in munis:
                    return self._fail(f"unknown municipality id {v}; see calendar_municipalities")
                if v not in ids:
                    ids.append(v)
            if not ids:
                return self._fail("municipality_ids is required (an id, a list of ids, or 'all')")
        d1, e1 = _iso_day(date_from, "date_from")
        d2, e2 = _iso_day(date_to, "date_to")
        if e1 or e2:
            return self._fail(e1 or e2)
        if d1 and d2 and d2 < d1:
            return self._fail("date_to is before date_from")
        if not _is_int(page):
            return self._fail(f"page must be an integer >= 1, got {page!r}")
        if not _is_int(limit, 1, self.MAX_LIMIT):
            return self._fail(f"limit must be an integer 1..{self.MAX_LIMIT}, got {limit!r}")
        data = {"flowStatus": "PUBLISHED", "municipalities": ids}
        if d1 or d2:
            rng = {}
            if d1:
                rng["start"] = _utc_iso(_georgia_midnight_utc(d1))
            if d2:
                rng["end"] = _utc_iso(_georgia_midnight_utc(d2 + timedelta(days=1)) - timedelta(milliseconds=1))
            data["eventDateRange"] = rng
        res = self._call("/guest/calendar/events/find", params={"page": page - 1, "size": limit},
                         body={"data": data})
        if "error" in res:
            return {**res, "warning": self.WARNING}
        rows_raw = self._data(res)
        if not isinstance(rows_raw, list):
            return self._fail("events answer has no result.data list — layout changed", "layout_changed")
        pg = (res.get("result") or {}).get("page") or {}
        rows = [self._event(e, munis) for e in rows_raw if isinstance(e, dict)]
        meta = _page_meta(pg.get("total") if isinstance(pg, dict) else None, page, limit, len(rows))
        return {"source": "calendar.ms.gov.ge", "municipality_ids": ids if len(ids) <= 10 else f"{len(ids)} ids",
                "date_from": d1.isoformat() if d1 else None, "date_to": d2.isoformat() if d2 else None,
                **meta, "page": page, "page_size": limit, "items": rows, "warning": self.WARNING}

    def search(self, term: str, page: int = 1, limit: int = 20) -> dict:
        """Full-text search over published events of every municipality. The API returns all
        matches in one answer (it ignores paging); this wrapper pages them locally (cached 30 min)."""
        term = re.sub(r"\s+", " ", str(term or "")).strip()
        if not 2 <= len(term) <= 100:
            return self._fail("term must be 2..100 characters")
        if not _is_int(page):
            return self._fail(f"page must be an integer >= 1, got {page!r}")
        if not _is_int(limit, 1, self.MAX_LIMIT):
            return self._fail(f"limit must be an integer 1..{self.MAX_LIMIT}, got {limit!r}")
        munis, err = self._municipalities_map()
        if err:
            return {**err, "warning": self.WARNING}
        key = ("search", term.lower())
        data = self._cached(key, self.SEARCH_TTL)
        if data is None:
            res = self._call("/guest/calendar/event/search", params={"page": 0, "size": self.MAX_LIMIT},
                             body={"data": {"flowStatus": "PUBLISHED", "term": term}})
            if "error" in res:
                return {**res, "warning": self.WARNING}
            data = self._data(res)
            if not isinstance(data, list):
                return self._fail("search answer has no result.data list — layout changed", "layout_changed")
            # keep only what the parser needs: the raw rows carry personal data
            data = [self._event(e, munis) for e in data if isinstance(e, dict)]
            self._store(key, data)
        chunk = data[(page - 1) * limit: page * limit]
        return {"source": "calendar.ms.gov.ge", "term": term, **_page_meta(len(data), page, limit, len(chunk)),
                "page": page, "page_size": limit, "items": chunk,
                "paging": "local (the API returns every match in one answer)", "warning": self.WARNING}

    def event(self, event_id: str) -> dict:
        """One event with its full description. event_id: the 24-hex id. The API answers HTTP 500
        for an unknown id — mapped to error_code "not_found"."""
        eid = str(event_id or "").strip().lower()
        if not _HEX24.fullmatch(eid):
            return self._fail("event_id must be the 24-character hex id from calendar_events / calendar_search")
        munis, err = self._municipalities_map()
        if err:
            munis = {}
        res = self._call(f"/guest/calendar/event/{eid}")
        if "error" in res:
            if res.get("http_status") == 500:
                return {**res, "error_code": "not_found",
                        "error": f"no published event {eid} (the API answers HTTP 500 for unknown ids)",
                        "warning": self.WARNING}
            return {**res, "warning": self.WARNING}
        data = self._data(res)
        if data is None:
            return self._fail(f"no published event {eid}", "not_found")
        if not isinstance(data, dict):
            return self._fail("unexpected event answer — layout changed", "layout_changed")
        return {"source": "calendar.ms.gov.ge", "item": self._event(data, munis, full=True),
                "warning": self.WARNING}


# ══════════════════════════════════════════════════════════════════
# build.municipal.gov.ge — MS INFRASTRUCTURE (municipal works)
# ══════════════════════════════════════════════════════════════════

BUILD_SITE = "https://build.municipal.gov.ge"
BUILD_STATUSES = {"planned": "PLANNED", "in_progress": "IN_PROGRESS", "finished": "FINISHED"}
BUILD_STATUS_LABELS = {"PLANNED": "დაგეგმილი", "IN_PROGRESS": "მიმდინარე", "FINISHED": "დასრულებული"}
BUILD_WARNING = {
    "ka": ("MS INFRASTRUCTURE — მუნიციპალიტეტის მიერ შეყვანილი ინფორმაცია ინფრასტრუქტურული სამუშაოების "
           "შესახებ; ტენდერის ოფიციალური მონაცემები — tenders.procurement.gov.ge."),
    "en": ("MS INFRASTRUCTURE (build.municipal.gov.ge) holds what the municipality entered about its "
           "works; it can be incomplete or late. The tender's official record is on "
           "tenders.procurement.gov.ge (tender.url). Contractor contact details are not returned."),
    "agent_instruction": ("Cite the project page URL; for prices and the contractor confirm on the tender "
                          "page before relying on them."),
}
# the SPA's client selector: a static public JSON keyed by clientId (65 municipalities, live 2026-12-23)
BUILD_MUNICIPALITIES_URL = BUILD_SITE + "/assets/data/municipalities/municipalities.json"
# advanced-search sort keys verified live (id and status accept both directions; other properties fail)
BUILD_ADVANCED_SORTS = {"newest": ("id", "DESC"), "oldest": ("id", "ASC"),
                        "status_desc": ("status", "DESC"), "status_asc": ("status", "ASC")}
# both project endpoints also accept a legacy PLANNING status (13 rows on the list, 8 on
# advanced-search for Tbilisi, live 2026-12-23), distinct from PLANNED (3 rows); the site's
# status filter has no PLANNING key/label, so it is not in filters()/statistics().
BUILD_PROJECT_STATUSES = {**BUILD_STATUSES, "planning": "PLANNING"}


# project detail: (stage, source block, [(file-id field, label)]) — files the municipality uploaded
BUILD_DOC_FIELDS = (
    ("planning", "planning", [("agreementFileId", "შეთანხმება / ხელშეკრულება (დაგეგმვა)"),
                              ("presumablePriceDocFileId", "სავარაუდო ღირებულების დოკუმენტი"),
                              ("priceDocFileId", "ღირებულების დოკუმენტი"),
                              ("taskDocFileId", "საპროექტო დავალება"),
                              ("elVersionFileId", "ელექტრონული ვერსია"),
                              ("deliveryAndAcceptanceDocFileId", "მიღება-ჩაბარების აქტი (დაგეგმვა)")]),
    ("planned", "planned", [("defectActDocFileId", "დეფექტური აქტი")]),
    ("tender", "tender", [("defectActDocFileId", "დეფექტური აქტი (ტენდერი)"),
                          ("presumablePriceDocFileId", "სავარაუდო ღირებულება (ტენდერი)")]),
    ("in_progress", "in_progress", [("agreementFileId", "ხელშეკრულება"),
                                    ("priceByAgreementDocFileId", "სახელშეკრულებო ღირებულების დოკუმენტი")]),
    ("finished", "finished", [("form2FileId", "ფორმა №2"),
                              ("deliveryAndAcceptanceDocFileId", "მიღება-ჩაბარების აქტი"),
                              ("priceDocFileId", "საბოლოო ღირებულების დოკუმენტი")]),
    ("project", "project", [("shapeFileId", "shapefile (გეომეტრია)")]),
)


class MunicipalInfrastructureAPI(_MunicipalBase):
    """build.municipal.gov.ge — infrastructure projects of a municipality (planned / in progress /
    finished), with tender number, contractor, prices and dates. Anonymous `guest` endpoints only;
    the `member` endpoints (edit, organisation details) need sign-in and are not wrapped."""

    ORIGIN = BUILD_SITE
    BODY = "მუნიციპალიტეტი — MS INFRASTRUCTURE (build.municipal.gov.ge)"
    BINDING = "information entered by the municipality — not an administrative act"
    WARNING = BUILD_WARNING
    MAX_LIMIT = 50
    REGIONS_MAX_LIMIT = 100
    CATEGORY_PAGE_SIZE = 100
    CATEGORY_MAX_PAGES = 4
    LIST_TTL = 6 * 3600

    @staticmethod
    def _client(municipality_id):
        if isinstance(municipality_id, str) and municipality_id.strip().isdigit():
            municipality_id = int(municipality_id.strip())
        return municipality_id if _is_int(municipality_id, 1, 10 ** 7) else None

    # ── parsing ─────────────────────────────────────────────────

    @staticmethod
    def _contractor(org) -> Optional[dict]:
        if not isinstance(org, dict) or not org.get("name"):
            return None
        idn = re.sub(r"\D", "", str(org.get("idNumber") or ""))
        out = {"name": org.get("name"), "id_code": None}
        if len(idn) == 9:
            out["id_code"] = idn
        elif idn:
            out["id_code_withheld"] = "not a 9-digit company code (possibly an individual's personal number)"
        return out

    @staticmethod
    def _executor(raw) -> Optional[dict]:
        """'204555793, შპს ...' (executorCompany) → {name, id_code}; only a 9-digit code is kept."""
        if not isinstance(raw, str):
            return None
        m = re.match(r"^\s*(\d{5,15})\s*,\s*(.+?)\s*$", raw)
        if not m:
            return None
        idn = m.group(1)
        name = re.sub(r"\s+", " ", m.group(2)).strip()
        if not name:
            return None
        out = {"name": name, "id_code": None}
        if len(idn) == 9:
            out["id_code"] = idn
        else:
            out["id_code_withheld"] = "not a 9-digit company code (possibly an individual's personal number)"
        return out

    def _project(self, p: dict, client_id: int, full: bool = False) -> dict:
        pid = p.get("id")
        tender = p.get("tender") if isinstance(p.get("tender"), dict) else {}
        prog = p.get("inProgressStageInfo") if isinstance(p.get("inProgressStageInfo"), dict) else {}
        fin = p.get("finishedStageInfo") if isinstance(p.get("finishedStageInfo"), dict) else {}
        plan = p.get("plannedStageInfo") if isinstance(p.get("plannedStageInfo"), dict) else {}
        planning = p.get("planningStageInfo") if isinstance(p.get("planningStageInfo"), dict) else {}
        cat = p.get("category") if isinstance(p.get("category"), dict) else {}
        sub = p.get("subCategory") if isinstance(p.get("subCategory"), dict) else {}
        status = p.get("status")
        cpv = tender.get("mainClassificator") if isinstance(tender.get("mainClassificator"), dict) else {}

        def _num(v):
            return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None

        def _regions(key):
            out = []
            for r in p.get(key) or []:
                reg = r.get("region") if isinstance(r, dict) and isinstance(r.get("region"), dict) else {}
                if reg.get("name"):
                    out.append(reg["name"])
            return out

        tnum = str(tender.get("number") or "").strip() or None
        map_id = p.get("mapObjectId")
        if isinstance(map_id, bool) or not isinstance(map_id, (str, int)) or map_id == "":
            map_id = None
        elif isinstance(map_id, int):
            map_id = str(map_id)
        map_cat = cat.get("mapCategoryId")
        if not isinstance(map_cat, int) or isinstance(map_cat, bool):
            map_cat = None
        shape_url = _file_url(p.get("shapeFileId"))
        shape_name = _clean_name(p.get("shapeFileName"))
        exec_raw = (prog.get("executorCompany") or fin.get("executorCompany")
                    or plan.get("executorCompany") or planning.get("executorCompany"))
        item = self._item(
            id=pid, title=(p.get("address") or "").strip() or f"project {pid}",
            date=_georgia_date(fin.get("endDate") or prog.get("endDate") or prog.get("startDate")) or "",
            number=tnum or "",
            url=f"{BUILD_SITE}/project-details/{pid}?clientId={client_id}",
            doc_type="ინფრასტრუქტურული პროექტი",
            municipality_id=client_id,
            status=status, status_label=BUILD_STATUS_LABELS.get(status),
            address=(p.get("address") or "").strip() or None,
            description=_ge_text(p.get("description"), None if full else 500) or None,
            category=cat.get("name"), category_id=cat.get("id"),
            subcategory=sub.get("name") or None, subcategory_id=sub.get("id"),
            customer=((plan.get("customer") or {}).get("name") if isinstance(plan.get("customer"), dict) else None),
            executor_company=self._executor(exec_raw),
            map_object_id=map_id, map_category_id=map_cat,
            shape_file_url=shape_url, shape_file_name=shape_name,
            work_start=_georgia_date(prog.get("startDate")), work_end_planned=_georgia_date(prog.get("endDate")),
            finished_on=_georgia_date(fin.get("endDate")),
            final_price=_num(fin.get("price")),
            tender={"number": tnum,
                    "url": tender.get("url") if isinstance(tender.get("url"), str) else None,
                    "status": tender.get("status"),
                    "start": _georgia_date(tender.get("startDate")), "end": _georgia_date(tender.get("endDate")),
                    "estimated_price": _num(tender.get("presumablePrice")),
                    "contract_price": _num(tender.get("priceByAgreement")),
                    "left_money": _num(tender.get("leftMoney")),
                    "contractor": self._contractor(tender.get("organisation")),
                    } if tender else None,
            cpv={"code": cpv.get("code"), "name": cpv.get("name")} if cpv.get("code") else None,
            regions=_regions("regions"), districts=_regions("districts"),
            without_tender=p.get("withoutTender") if isinstance(p.get("withoutTender"), bool) else None,
            api_url=f"{API}/build/guest/project/{pid}?clientId={client_id}",
        )
        if full:
            item["agreement_number"] = prog.get("agreementNumber") or planning.get("agreementNumber")
            item["images"] = [u for u in (_file_url(i.get("fileId")) for i in (p.get("images") or [])
                                          if isinstance(i, dict)) if u][:20]
            geoms = [g for g in (p.get("wktGeometriesList") or []) if isinstance(g, str) and g.strip()]
            item["has_geometry"] = bool(geoms)
            # WGS84 lon lat; long outlines are cut (the shapefile has the full geometry)
            item["geometry_wkt"] = [g if len(g) <= 4000 else g[:4000] + " …" for g in geoms[:5]]
            docs = []
            for stage, src, fields in BUILD_DOC_FIELDS:
                blk = {"planning": planning, "planned": plan, "in_progress": prog, "finished": fin,
                       "tender": tender, "project": p}[src]
                for key, label in fields:
                    u = _file_url(blk.get(key))
                    if u:
                        doc = {"stage": stage, "kind": key[:-6] if key.endswith("FileId") else key,
                               "label": label, "url": u}
                        nm = _clean_name(blk.get(key[:-2] + "Name")) if key.endswith("FileId") else None
                        if nm:
                            doc["name"] = nm
                        docs.append(doc)
            item["documents"] = docs
            item["work_types"] = [{"code": c.get("code"), "name": c.get("name")}
                                  for c in (tender.get("classificators") or [])
                                  if isinstance(c, dict) and c.get("code")][:20]
        else:
            pic = p.get("profilePicture") if isinstance(p.get("profilePicture"), dict) else {}
            item["image"] = _file_url(pic.get("fileId"))
        return item

    # ── public methods ──────────────────────────────────────────

    def projects(self, status: str, municipality_id: int = 41, category_id: int = 0,
                 region_ids: Optional[list] = None, address: str = "", date_from: str = "",
                 date_to: str = "", price_from: Optional[float] = None, price_to: Optional[float] = None,
                 page: int = 1, limit: int = 20, subcategory_id: int = 0,
                 district_ids: Optional[list] = None, classificator_id: int = 0) -> dict:
        """
        Projects with one status (the API requires it): "planned", "in_progress", "finished",
        plus the legacy "planning" status (PLANNING; accepted by the API but absent from the
        site's filter and from filters()/statistics(); status_label is None).

        municipality_id: the platform's client id (Tbilisi 41; see municipalities()).
        category_id: from filters(); subcategory_id: from category_tree() children;
        region_ids: Tbilisi raioni ids from regions(); district_ids: child district ids from
        districts() (both accept up to 30 ids); classificator_id: work_types() id (classified
        live as working on the list endpoint). address: words of the street / place.
        date_from / date_to: YYYY-MM-DD. Verified live 2026-12-23: the date filter applies to the
        active stage's end date (inProgressStageInfo.endDate for in_progress,
        finishedStageInfo.endDate for finished; a 2023 range matched no planned projects).
        price_from / price_to: GEL, only with status "finished" (the site enables them there only;
        final price; the backend accepts them for other statuses too but list rows carry no price
        to verify what is matched). page: 1-based; limit 1..50.
        List rows carry no prices and no contractor — project(id) has them (plus executor_company).
        Order: the API's (oldest project id first).

        Returns {source, status, municipality_id, total, total_pages, page, page_size, has_more,
        complete, items, warning}. Item: id, address, description, status, status_label,
        category, subcategory, customer, work_start, work_end_planned, finished_on, final_price,
        tender {number, url, …} (list rows carry number + url only), regions, districts, image,
        url (project page), api_url.
        """
        st = BUILD_PROJECT_STATUSES.get(str(status or "").strip().lower())
        if not st:
            return self._fail(f"status must be one of {sorted(BUILD_PROJECT_STATUSES)}, got {status!r}")
        cid = self._client(municipality_id)
        if not cid:
            return self._fail(f"municipality_id must be a positive integer, got {municipality_id!r}")
        data = {"clientId": cid, "status": st}
        if category_id:
            if not _is_int(category_id):
                return self._fail(f"category_id must be a positive integer, got {category_id!r}")
            data["categoryId"] = category_id
        if region_ids:
            rids = region_ids if isinstance(region_ids, (list, tuple)) else [region_ids]
            if len(rids) > 30 or not all(_is_int(r) for r in rids):
                return self._fail("region_ids must be a list of up to 30 positive integers")
            data["regionIds"] = list(rids)
        if subcategory_id:
            if not _is_int(subcategory_id):
                return self._fail(f"subcategory_id must be a positive integer, got {subcategory_id!r}")
            data["subCategoryId"] = subcategory_id
        if district_ids:
            dids = district_ids if isinstance(district_ids, (list, tuple)) else [district_ids]
            if len(dids) > 30 or not all(_is_int(d) for d in dids):
                return self._fail("district_ids must be a list of up to 30 positive integers")
            data["districtIds"] = list(dids)
        if classificator_id:
            if not _is_int(classificator_id):
                return self._fail(f"classificator_id must be a positive integer, got {classificator_id!r}")
            data["classificatorId"] = classificator_id
        address = re.sub(r"\s+", " ", str(address or "")).strip()
        if address:
            if not 2 <= len(address) <= 100:
                return self._fail("address must be 2..100 characters")
            data["address"] = address
        d1, e1 = _iso_day(date_from, "date_from")
        d2, e2 = _iso_day(date_to, "date_to")
        if e1 or e2:
            return self._fail(e1 or e2)
        if d1 and d2 and d2 < d1:
            return self._fail("date_to is before date_from")
        if d1:
            data["startDate"] = f"{d1.isoformat()}T00:00:00.000Z"
        if d2:
            data["endDate"] = f"{d2.isoformat()}T00:00:00.000Z"
        for name, v, key in (("price_from", price_from, "startPrice"), ("price_to", price_to, "endPrice")):
            if v is None or v == "":
                continue
            if st != "FINISHED":
                return self._fail("price_from / price_to work only with status 'finished' (final price)")
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not (0 <= v < 1e12) or v != v:
                return self._fail(f"{name} must be a number >= 0, got {v!r}")
            data[key] = v
        if not _is_int(page):
            return self._fail(f"page must be an integer >= 1, got {page!r}")
        if not _is_int(limit, 1, self.MAX_LIMIT):
            return self._fail(f"limit must be an integer 1..{self.MAX_LIMIT}, got {limit!r}")
        res = self._call("/build/guest/projects/", params={"size": limit, "page": page - 1, "clientId": cid},
                         body={"data": data})
        if "error" in res:
            return {**res, "warning": self.WARNING}
        rows_raw = self._data(res)
        if not isinstance(rows_raw, list):
            return self._fail("projects answer has no result.data list — layout changed", "layout_changed")
        pg = (res.get("result") or {}).get("page") or {}
        rows = [self._project(p, cid) for p in rows_raw if isinstance(p, dict)]
        meta = _page_meta(pg.get("total") if isinstance(pg, dict) else None, page, limit, len(rows))
        out = {"source": "build.municipal.gov.ge", "status": st.lower(), "municipality_id": cid,
               **meta, "page": page, "page_size": limit, "items": rows, "warning": self.WARNING}
        if not rows and meta["total"] and page > 1:
            out["note"] = f"page {page} is past the end ({meta['total_pages']} pages of {limit})"
        return out

    def project(self, project_id: int, municipality_id: int = 41) -> dict:
        """One project in full: tender (number, URL, dates, estimated / contract price, money left,
        contractor name + company code), CPV code, agreement number, final price, images,
        documents [{stage, kind, label, url}] (contract, cost estimates, defect act, form 2,
        acceptance act, shapefile - whatever the municipality uploaded; PDFs read with the PDF
        tools), geometry_wkt (WGS84 lon lat) and work_types (CPV codes of the tender)."""
        if isinstance(project_id, str) and project_id.strip().isdigit():
            project_id = int(project_id.strip())
        if not _is_int(project_id):
            return self._fail(f"project_id must be a positive integer, got {project_id!r}")
        cid = self._client(municipality_id)
        if not cid:
            return self._fail(f"municipality_id must be a positive integer, got {municipality_id!r}")
        res = self._call(f"/build/guest/project/{project_id}", params={"clientId": cid})
        if "error" in res:
            if res.get("http_status") in (404, 500) or "NOT_FOUND" in str(res.get("api_keyword") or ""):
                return {**res, "error_code": "not_found",
                        "error": f"no project {project_id} for municipality {cid} ({res.get('error')})",
                        "warning": self.WARNING}
            return {**res, "warning": self.WARNING}
        data = self._data(res)
        if data is None:
            return self._fail(f"no project {project_id} for municipality {cid}", "not_found")
        if not isinstance(data, dict):
            return self._fail("unexpected project answer — layout changed", "layout_changed")
        return {"source": "build.municipal.gov.ge", "item": self._project(data, cid, full=True),
                "warning": self.WARNING}

    def statistics(self, municipality_id: int = 41) -> dict:
        """Project counts of a municipality per category and status (the site's dashboard):
        {categories: [{id, name, planned, in_progress, finished, total}], totals}. 3 requests,
        cached 6 h. A municipality that does not use the platform returns zeros."""
        cid = self._client(municipality_id)
        if not cid:
            return self._fail(f"municipality_id must be a positive integer, got {municipality_id!r}")
        hit = self._cached(("stats", cid), self.LIST_TTL)
        if hit is not None:
            return hit
        cats: dict = {}
        for key, st in BUILD_STATUSES.items():
            res = self._call("/build/guest/project/categories/statistic", params={"clientId": cid},
                             body={"data": {"statuses": [st]}})
            if "error" in res:
                return {**res, "warning": self.WARNING}
            rows = self._data(res)
            if not isinstance(rows, list):
                return self._fail("statistic answer has no list — layout changed", "layout_changed")
            for c in rows:
                if isinstance(c, dict) and c.get("id") is not None:
                    row = cats.setdefault(c["id"], {"id": c["id"], "name": c.get("name"),
                                                    **{k: 0 for k in BUILD_STATUSES}})
                    row[key] = c.get("count") if isinstance(c.get("count"), int) else 0
        items = list(cats.values())
        for r in items:
            r["total"] = sum(r[k] for k in BUILD_STATUSES)
        totals = {k: sum(r[k] for r in items) for k in (*BUILD_STATUSES, "total")}
        return self._store(("stats", cid), {"source": "build.municipal.gov.ge", "municipality_id": cid,
                                            "categories": items, "totals": totals,
                                            "warning": self.WARNING})

    def filters(self, municipality_id: int = 41) -> dict:
        """Filter values for projects(): categories with project counts (all statuses), regions
        (districts) and customers (the ordering bodies). 3 requests, cached 6 h."""
        cid = self._client(municipality_id)
        if not cid:
            return self._fail(f"municipality_id must be a positive integer, got {municipality_id!r}")
        hit = self._cached(("filters", cid), self.LIST_TTL)
        if hit is not None:
            return hit
        q = {"clientId": cid}
        cats = self._call("/build/guest/project/categories/statistic", params=q,
                          body={"data": {"statuses": list(BUILD_STATUSES.values())}})
        if "error" in cats:
            return {**cats, "warning": self.WARNING}
        regs = self._call("/build/guest/regions", params=q,
                          body={"data": {"parentIds": []}, "paging": {"page": 0, "size": 100}})
        if "error" in regs:
            return {**regs, "warning": self.WARNING}
        custs = self._call("/build/guest/customers", params=q,
                           body={"data": {"includeSubCategories": True}, "paging": {"page": 0, "size": 100}})
        if "error" in custs:
            return {**custs, "warning": self.WARNING}
        lists = [self._data(x) for x in (cats, regs, custs)]
        if not all(isinstance(x, list) for x in lists):
            return self._fail("a filter answer has no result.data list — layout changed", "layout_changed")
        out = {"source": "build.municipal.gov.ge", "municipality_id": cid,
               "categories": [{"id": c.get("id"), "name": c.get("name"), "count": c.get("count")}
                              for c in lists[0] if isinstance(c, dict)],
               "regions": [{"id": r.get("id"), "name": r.get("name")} for r in lists[1] if isinstance(r, dict)],
               "customers": [{"id": c.get("id"), "name": c.get("name")} for c in lists[2] if isinstance(c, dict)],
               "statuses": sorted(BUILD_STATUSES), "warning": self.WARNING}
        return self._store(("filters", cid), out)

    def work_types(self, municipality_id: int = 41, only_used: bool = True) -> dict:
        """CPV work types (classificators) for a municipality: {id, code, name, parent_id, active}.
        only_used=True (the site's filter default) returns the 263 work types used on projects;
        only_used=False returns the full CPV tree (1614 entries, live 2026-12-23). One request,
        cached 6 h. The API requires clientId in the query string, not the body."""
        cid = self._client(municipality_id)
        if not cid:
            return self._fail(f"municipality_id must be a positive integer, got {municipality_id!r}")
        if not isinstance(only_used, bool):
            return self._fail(f"only_used must be true or false, got {only_used!r}")
        key = ("work_types", cid, only_used)
        hit = self._cached(key, self.LIST_TTL)
        if hit is not None:
            return hit
        body = {"data": {"onlyUsed": True}} if only_used else {"data": {}}
        res = self._call("/build/guest/classificators", params={"clientId": cid}, body=body)
        if "error" in res:
            return {**res, "warning": self.WARNING}
        rows = self._data(res)
        if not isinstance(rows, list):
            return self._fail("classificators answer has no result.data list — layout changed", "layout_changed")
        items = [{"id": c.get("id"), "code": c.get("code"), "name": c.get("name"),
                  "parent_id": c.get("parentId"),
                  "active": c.get("active") if isinstance(c.get("active"), bool) else None}
                 for c in rows if isinstance(c, dict) and c.get("id") is not None]
        pg = (res.get("result") or {}).get("page") or {}
        total = pg.get("total") if isinstance(pg, dict) and isinstance(pg.get("total"), int) else len(items)
        return self._store(key, {"source": "build.municipal.gov.ge", "municipality_id": cid,
                                 "only_used": only_used, "total": total, "items": items,
                                 "warning": self.WARNING})

    def category_tree(self, municipality_id: int = 41, include_inactive: bool = False) -> dict:
        """Project categories as a nested tree: [{id, name, description, parent_id, active,
        icon, map_category_id, children: [...]}]. One request per page (100 rows, at most 4
        pages), cached 6 h. include_inactive=True asks for inactive categories too."""
        cid = self._client(municipality_id)
        if not cid:
            return self._fail(f"municipality_id must be a positive integer, got {municipality_id!r}")
        if not isinstance(include_inactive, bool):
            return self._fail(f"include_inactive must be true or false, got {include_inactive!r}")
        key = ("category_tree", cid, include_inactive)
        hit = self._cached(key, self.LIST_TTL)
        if hit is not None:
            return hit
        rows, total = [], None
        for page in range(self.CATEGORY_MAX_PAGES):
            res = self._call("/build/guest/project/categories", params={"clientId": cid},
                             body={"data": {"parentIds": [], "includeSubCategories": True,
                                            "includeInactive": include_inactive},
                                   "paging": {"page": page, "size": self.CATEGORY_PAGE_SIZE}})
            if "error" in res:
                return {**res, "warning": self.WARNING}
            chunk = self._data(res)
            if not isinstance(chunk, list):
                return self._fail("category answer has no result.data list — layout changed", "layout_changed")
            pg = (res.get("result") or {}).get("page") or {}
            if isinstance(pg, dict) and isinstance(pg.get("total"), int):
                total = pg["total"]
            rows.extend(c for c in chunk if isinstance(c, dict))
            if (not chunk or total is None or len(rows) >= total
                    or len(chunk) < self.CATEGORY_PAGE_SIZE):
                break
        nodes, order = {}, []
        for c in rows:
            nid = c.get("id")
            if nid is None or nid in nodes:
                continue
            node = {"id": nid, "name": c.get("name"), "description": c.get("description"),
                    "parent_id": c.get("parentId"),
                    "active": c.get("active") if isinstance(c.get("active"), bool) else None,
                    "icon": c.get("iconKeyword"), "map_category_id": c.get("mapCategoryId"),
                    "children": []}
            nodes[nid] = node
            order.append(node)
        roots = []
        for node in order:
            par = nodes.get(node["parent_id"])
            if par is not None and par is not node:
                par["children"].append(node)
            else:
                roots.append(node)
        truncated = isinstance(total, int) and len(rows) < total
        out = {"source": "build.municipal.gov.ge", "municipality_id": cid,
               "include_inactive": include_inactive,
               "total": total if isinstance(total, int) else len(rows),
               "complete": not truncated, "items": roots, "warning": self.WARNING}
        if truncated:
            out["note"] = f"returned the first {len(rows)} categories (the API reports {total})"
        return self._store(key, out)

    def regions(self, municipality_id: int = 41, parent_ids=None, page: int = 1,
                limit: int = 100) -> dict:
        """Regions (municipality districts, e.g. Tbilisi's 10 raionis) when parent_ids is empty,
        or their districts when parent_ids lists region ids: [{id, name, keyword, parent_id,
        parent_name, is_district, active}]. One request, cached 6 h. parent_ids: [] / None →
        top-level regions; [4] → districts of region 4; up to 30 positive integers. limit 1..100."""
        cid = self._client(municipality_id)
        if not cid:
            return self._fail(f"municipality_id must be a positive integer, got {municipality_id!r}")
        if parent_ids is None:
            rids = []
        else:
            rids = list(parent_ids) if isinstance(parent_ids, (list, tuple)) else [parent_ids]
            if len(rids) > 30 or not all(_is_int(r) for r in rids):
                return self._fail("parent_ids must be a list of up to 30 positive integers (region ids)")
        if not _is_int(page):
            return self._fail(f"page must be an integer >= 1, got {page!r}")
        if not _is_int(limit, 1, self.REGIONS_MAX_LIMIT):
            return self._fail(f"limit must be an integer 1..{self.REGIONS_MAX_LIMIT}, got {limit!r}")
        key = ("regions", cid, tuple(rids), page, limit)
        hit = self._cached(key, self.LIST_TTL)
        if hit is not None:
            return hit
        res = self._call("/build/guest/regions", params={"clientId": cid},
                         body={"data": {"parentIds": rids},
                               "paging": {"page": page - 1, "size": limit}})
        if "error" in res:
            return {**res, "warning": self.WARNING}
        rows = self._data(res)
        if not isinstance(rows, list):
            return self._fail("regions answer has no result.data list — layout changed", "layout_changed")
        items = []
        for r in rows:
            if not isinstance(r, dict) or r.get("id") is None:
                continue
            par = r.get("parent") if isinstance(r.get("parent"), dict) else {}
            items.append({"id": r.get("id"), "name": r.get("name"), "keyword": r.get("keyword"),
                          "parent_id": r.get("parentId"), "parent_name": par.get("name"),
                          "is_district": r.get("parentId") is not None,
                          "active": r.get("active") if isinstance(r.get("active"), bool) else None})
        pg = (res.get("result") or {}).get("page") or {}
        meta = _page_meta(pg.get("total") if isinstance(pg, dict) else None, page, limit, len(items))
        out = {"source": "build.municipal.gov.ge", "municipality_id": cid, "parent_ids": rids,
               **meta, "page": page, "page_size": limit, "items": items, "warning": self.WARNING}
        if not items and meta["total"] and page > 1:
            out["note"] = f"page {page} is past the end ({meta['total_pages']} pages of {limit})"
        return self._store(key, out)

    def districts(self, municipality_id: int = 41, region_ids=None) -> dict:
        """Districts of one or more regions (region_ids: a positive integer or a list of up to 30
        from regions()). Same answer shape as regions() (items with parent_id/parent_name) plus
        kind='districts'. One request."""
        if region_ids is None or region_ids == "" or (isinstance(region_ids, (list, tuple)) and not region_ids):
            return self._fail("region_ids is required: one or more region ids from regions()")
        res = self.regions(municipality_id=municipality_id, parent_ids=region_ids, page=1,
                           limit=self.REGIONS_MAX_LIMIT)
        if "error" in res:
            return res
        out = dict(res)
        out["kind"] = "districts"
        return out

    def projects_advanced(self, status: str = "", municipality_id: int = 41,
                          classificator_id: Optional[int] = None, address: str = "",
                          without_tender: Optional[bool] = None, sort: str = "newest",
                          page: int = 1, limit: int = 20) -> dict:
        """Advanced project search (POST /build/guest/projects/advanced-search): unlike
        projects(), status is optional (empty = all statuses) and the verified filters are
        classificatorId, address and withoutTender (category/region/date/price filters are
        ignored by this endpoint, live 2026-12-23). status also accepts the legacy 'planning'
        (PLANNING, distinct from 'planned'; its status_label is None — the site has no label).
        sort: 'newest' (id DESC), 'oldest' (id ASC), 'status_desc' or 'status_asc'. Rows are
        lighter than project(id): no prices/description; use project(id) for full detail.
        limit 1..50."""
        st = ""
        if status not in (None, ""):
            st = BUILD_PROJECT_STATUSES.get(str(status).strip().lower())
            if not st:
                return self._fail(f"status must be one of {sorted(BUILD_PROJECT_STATUSES)} or empty, got {status!r}")
        cid = self._client(municipality_id)
        if not cid:
            return self._fail(f"municipality_id must be a positive integer, got {municipality_id!r}")
        data = {"clientId": cid}
        if st:
            data["status"] = st
        if classificator_id is not None:
            if not _is_int(classificator_id):
                return self._fail(f"classificator_id must be a positive integer, got {classificator_id!r}")
            data["classificatorId"] = classificator_id
        address = re.sub(r"\s+", " ", str(address or "")).strip()
        if address:
            if not 2 <= len(address) <= 100:
                return self._fail("address must be 2..100 characters")
            data["address"] = address
        if without_tender is not None:
            if not isinstance(without_tender, bool):
                return self._fail(f"without_tender must be true or false, got {without_tender!r}")
            if without_tender:
                data["withoutTender"] = True
        sort_key = str(sort or "").strip().lower()
        pair = BUILD_ADVANCED_SORTS.get(sort_key)
        if not pair:
            return self._fail(f"sort must be one of {sorted(BUILD_ADVANCED_SORTS)}, got {sort!r}")
        if not _is_int(page):
            return self._fail(f"page must be an integer >= 1, got {page!r}")
        if not _is_int(limit, 1, self.MAX_LIMIT):
            return self._fail(f"limit must be an integer 1..{self.MAX_LIMIT}, got {limit!r}")
        res = self._call("/build/guest/projects/advanced-search", params={"clientId": cid},
                         body={"data": data, "paging": {"page": page - 1, "size": limit},
                               "sort": [{"property": pair[0], "direction": pair[1]}]})
        if "error" in res:
            return {**res, "warning": self.WARNING}
        rows_raw = self._data(res)
        if not isinstance(rows_raw, list):
            return self._fail("advanced-search answer has no result.data list — layout changed", "layout_changed")
        pg = (res.get("result") or {}).get("page") or {}
        rows = [self._project(p, cid) for p in rows_raw if isinstance(p, dict)]
        meta = _page_meta(pg.get("total") if isinstance(pg, dict) else None, page, limit, len(rows))
        out = {"source": "build.municipal.gov.ge", "status": st.lower() if st else "all",
               "municipality_id": cid, "sort": sort_key, **meta, "page": page, "page_size": limit,
               "items": rows, "warning": self.WARNING}
        if not rows and meta["total"] and page > 1:
            out["note"] = f"page {page} is past the end ({meta['total_pages']} pages of {limit})"
        return out

    def municipalities(self) -> dict:
        """Client selector data: the 65 municipalities in the SPA's static JSON
        (build.municipal.gov.ge/assets/data/municipalities/municipalities.json), as
        [{client_id, name, full_name}] sorted by client_id. One request, cached 6 h."""
        key = ("municipalities",)
        hit = self._cached(key, self.LIST_TTL)
        if hit is not None:
            return hit
        res = self._call(BUILD_MUNICIPALITIES_URL)
        if "error" in res:
            return {**res, "warning": self.WARNING}
        if not isinstance(res, dict):
            return self._fail("municipality list is not a JSON object — layout changed", "layout_changed")
        items = []
        for v in res.values():
            if not isinstance(v, dict):
                continue
            cid = v.get("clientId")
            name = v.get("name")
            full = v.get("fullName")
            if not _is_int(cid) or not isinstance(name, str) or not name.strip():
                continue
            items.append({"client_id": cid, "name": name.strip(),
                          "full_name": full.strip() if isinstance(full, str) and full.strip() else None})
        if not items:
            return self._fail("municipality list has no usable entries — layout changed", "layout_changed")
        items.sort(key=lambda i: i["client_id"])
        return self._store(key, {"source": "build.municipal.gov.ge", "total": len(items),
                                 "items": items, "warning": self.WARNING})

    def file_url(self, file_id: str) -> dict:
        """Public download URL for a 24-character hex storage id (project documents/images/
        shapefiles). The anonymous path is /storage/download/promise/main/{id} (verified live;
        the SPA's /api/fs/file/{id} answers 403 anonymously). No network call."""
        fid = file_id.strip().lower() if isinstance(file_id, str) else ""
        if not re.fullmatch(r"[0-9a-f]{24}", fid):
            return self._fail("file_id must be a 24-character hex storage file id")
        return {"source": "build.municipal.gov.ge", "file_id": fid, "url": _file_url(fid),
                "warning": self.WARNING}


# ══════════════════════════════════════════════════════════════════
# idea.municipal.gov.ge — MS IDEA (citizens' petitions)
# ══════════════════════════════════════════════════════════════════

IDEA_SITE = "https://idea.municipal.gov.ge"
# status ids → label, exactly the site's statusText map (bundle, 2026-12-03); negative = overdue
IDEA_STATUS_TEXT = {
    2: "ახალი", 3: "მიმდინარე", 4: "დაბლოკილი", 5: "დაბლოკილი / გამოქვეყნებული", 6: "დასრულებული",
    7: "განუხილველი", 8: "განხილვის პროცესში", 9: "განხილვამდე უარყოფილი", 10: "უარყოფილი",
    11: "ხარვეზი", 12: "შესწორებული", 13: "განხილული", 14: "მერის თანხმობა", 15: "შეთანხმებული",
    16: "მერის უარყოფა", 17: "უარყოფილი",
    -2: "განხილვის პროცესში / ვადაგადაცილებული", -3: "მიმდინარე / ვადაგადაცილებული",
    -6: "დასრულებული / ვადაგადაცილებული", -8: "განხილვის პროცესში / ვადაგადაცილებული",
    -9: "განხილვამდე უარყოფილი / ვადაგადაცილებული", -11: "ხარვეზი / ვადაგადაცილებული",
    -12: "შესწორებული / ვადაგადაცილებული", -13: "განხილული / ვადაგადაცილებული",
    -14: "მერის თანხმობა / ვადაგადაცილებული", -16: "მერის უარყოფა / ვადაგადაცილებული",
}
# the site's public tabs: key → (label, status ids sent by the page)
IDEA_TABS = {
    "voting": ("მიმდინარე", [3, -3]),
    "in_review": ("განხილვის პროცესში", [8, 14, 16, 6, 13, -2, -6, -8, -16, -14, -13]),
    "agreed": ("შეთანხმებული", [15]),
    "rejected": ("უარყოფილი", [17, 10, 9, -9]),
    "failed": ("არშემდგარი", [7]),
    "blocked": ("დაბლოკილი", [5]),
}
IDEA_ALL = [s for _, ids in IDEA_TABS.values() for s in ids]
IDEA_SORTS = {"newest": ("id", "DESC"), "oldest": ("id", "ASC"), "most_signed": ("signerQuantity", "DESC")}
IDEA_WARNING = {
    "ka": ("MS IDEA — მოქალაქეთა ინიციატივები (პეტიციები) და მათი სტატუსი; ავტორისა და ხელმომწერების "
           "პირადი ნომერი, დაბადების თარიღი, ტელეფონი და ელფოსტა მხოლოდ include_personal=True-ზე ბრუნდება, "
           "მისამართი არასდროს. ავტორის სახელი "
           "და გვარი ისეა ნაჩვენები, როგორც საიტზე; სახელის დამთხვევა პიროვნების იდენტიფიკაცია არ არის."),
    "en": ("MS IDEA (idea.municipal.gov.ge): citizens' petitions to the municipality, their status and "
           "signature counts. The author's name and the site's author id are returned exactly as the "
           "site shows them (petition page, public 'Authors' list). The API also carries the author's "
           "personal number, birth date, phone, e-mail and address, which the site does NOT display — "
           "Ordo returns them only on include_personal=True (never the address); signer lists are "
           "not wrapped."),
    "agent_instruction": ("Cite the petition URL; status labels are the site's own. author.id is the "
                          "platform's own account id: the same id = the same account, so it is the "
                          "reliable key for 'same author' analysis (a name alone is not — namesakes "
                          "exist). An account is not a verified identity; many petitions by one account "
                          "is a pattern to examine, not proof of coordination or wrongdoing."),
}


IDEA_PERSONAL_WARNING = {
    "ka": ("ავტორის პირადი ნომერი, დაბადების თარიღი, ტელეფონი და ელფოსტა API-ის პასუხიდანაა — საიტი მათ არ "
           "აჩვენებს. ეს კერძო პირების პერსონალური მონაცემებია: გამოიყენეთ მხოლოდ კვლევის შიდა "
           "ანალიზისთვის (იდენტობის დადასტურება, ანგარიშების დაკავშირება) და ნუ გამოაქვეყნებთ."),
    "en": ("The author's personal number, birth date, phone and e-mail come from the API answer; the "
           "site does not display them. They are private citizens' personal data."),
    "agent_instruction": ("Use these fields only for internal analysis (confirming identity with "
                          "person_find in number mode, linking accounts that share a contact). Do NOT "
                          "print phones, e-mails, birth dates or full personal numbers in reports, "
                          "summaries or anything meant for publication - refer to authors by name and "
                          "author id, and say how the link was established."),
}


class MunicipalPetitionsAPI(_MunicipalBase):
    """idea.municipal.gov.ge — citizens' petitions ("ideas") to a municipality.

    PERSONAL DATA: list rows carry authorPid / authorBirthDate / authorPhone / authorEmail /
    authorAddress — the site does not display them; the parser (a whitelist) returns pid / birth date
    / phone / e-mail only on search(include_personal=True) and never the address.
    What the site itself shows IS returned: the author's first / last name and author id (petition
    page → /author-details/{id}; public "ავტორები" list). Not wrapped: the signer list (private
    persons' names), sign-in features, admin endpoints."""

    ORIGIN = IDEA_SITE
    BODY = "მუნიციპალიტეტი — MS IDEA (idea.municipal.gov.ge)"
    BINDING = "a citizens' petition and the municipality's status for it — not an administrative act"
    WARNING = IDEA_WARNING
    MAX_LIMIT = 50
    LIST_TTL = 6 * 3600

    @staticmethod
    def _author(aid, first, last) -> Optional[dict]:
        first, last = (first or "").strip(), (last or "").strip()
        if not (isinstance(aid, int) and not isinstance(aid, bool)) and not (first or last):
            return None
        aid = aid if isinstance(aid, int) and not isinstance(aid, bool) else None
        return {"id": aid, "first_name": first or None, "last_name": last or None,
                "name": " ".join(x for x in (first, last) if x) or None,
                "url": f"{IDEA_SITE}/author-details/{aid}" if aid else None,
                "match": "name_only"}

    @staticmethod
    def _author_personal(r: dict) -> dict:
        """Fields the API carries but the site does NOT display. Only on include_personal=True."""
        def s(v):
            v = str(v).strip() if v not in (None, "") else ""
            return v or None
        pid = s(r.get("authorPid"))
        return {"personal_number": pid, "birth_date": (s(r.get("authorBirthDate")) or "")[:10] or None,
                "phone": s(r.get("authorPhone")), "email": s(r.get("authorEmail")),
                "personal_data_origin": "api_only_not_displayed_by_site"}

    def _idea(self, r: dict, personal: bool = False) -> dict:
        iid = r.get("id")
        sid = r.get("statusId") if isinstance(r.get("statusId"), int) else None
        author = self._author(r.get("employeeId"), r.get("authorFirstName"), r.get("authorLastName"))
        if personal:
            author = {**(author or {}), **self._author_personal(r)}
        return self._item(
            id=iid, title=(r.get("title") or "").strip(),
            date=_georgia_date(r.get("createdAt")) or "",
            url=f"{IDEA_SITE}/idea-details/{iid}",
            doc_type="მოქალაქეთა იდეა (პეტიცია)",
            municipality_id=r.get("clientId"),
            category=(r.get("categoryTitle") or "").strip() or None, category_id=r.get("categoryId"),
            status_id=sid, status=IDEA_STATUS_TEXT.get(sid, str(sid) if sid is not None else None),
            overdue=bool(sid is not None and sid < 0),
            signatures=r.get("signerQuantity") if isinstance(r.get("signerQuantity"), int) else None,
            budget=r.get("budget") if isinstance(r.get("budget"), (int, float)) else None,
            created_on=_georgia_date(r.get("createdAt")), updated_on=_georgia_date(r.get("updatedAt")),
            status_changed_on=_georgia_date(r.get("statusCreatedAt")),
            voting_deadline=_georgia_date(r.get("deadlineDate")),
            execution_period=_georgia_date(r.get("executionPeriod")),
            text=_ge_text(r.get("description"), 1500),
            commentary=_ge_text(r.get("commentary")) or None,
            legal_ground=_ge_text(r.get("legalGround")) or None,
            author=author,
        )

    def search(self, municipality_id: int = 41, status: str = "", category_id: int = 0,
               keyword: str = "", petition_id: int = 0, date_from: str = "", date_to: str = "",
               sort: str = "newest", page: int = 1, limit: int = 20, author_id: int = 0,
               include_personal: bool = False) -> dict:
        """
        Petitions of a municipality, filtered like the site's list page.

        status: one of the site's tabs — "voting", "in_review", "agreed", "rejected", "failed",
        "blocked" ("" = all of them). category_id: from categories(). keyword: words of the title /
        text. petition_id: one petition by number. date_from / date_to: YYYY-MM-DD, Georgia days,
        inclusive (creation date, as the site's filter). sort: "newest", "oldest", "most_signed".
        page: 1-based; limit 1..50. author_id: every petition of one author (the id from an item's
        author.id or from authors()) — the site's own author page.

        Returns {source, municipality_id, status, total, total_pages, page, page_size, has_more,
        complete, items, warning}. Item: id, title, url, category, status_id, status (the site's
        label), overdue, signatures, budget, created_on, updated_on, status_changed_on,
        voting_deadline, execution_period, text (1500 chars), commentary, legal_ground, author
        {id, first_name, last_name, name, url, match: "name_only"} as the site shows it. The
        author's personal number / birth date / phone / e-mail are returned ONLY with
        include_personal=True (owner decision 2026-12-03): the API carries them but the site does
        not display them, so they are marked personal_data_origin and the result gets
        personal_data_warning. The author's address is never returned.
        """
        cid = MunicipalInfrastructureAPI._client(municipality_id)
        if not cid:
            return self._fail(f"municipality_id must be a positive integer, got {municipality_id!r}")
        st = str(status or "").strip().lower()
        if st and st not in IDEA_TABS:
            return self._fail(f"status must be one of {sorted(IDEA_TABS)} or empty, got {status!r}")
        data = {"statusIds": list(IDEA_TABS[st][1]) if st else list(IDEA_ALL)}
        if category_id:
            if not _is_int(category_id):
                return self._fail(f"category_id must be a positive integer, got {category_id!r}")
            data["categoryId"] = category_id
        keyword = re.sub(r"\s+", " ", str(keyword or "")).strip()
        if keyword:
            if not 2 <= len(keyword) <= 100:
                return self._fail("keyword must be 2..100 characters")
            data["keyword"] = keyword
        if petition_id:
            if isinstance(petition_id, str) and petition_id.strip().isdigit():
                petition_id = int(petition_id.strip())
            if not _is_int(petition_id):
                return self._fail(f"petition_id must be a positive integer, got {petition_id!r}")
            data["id"] = petition_id
        if author_id:
            if isinstance(author_id, str) and author_id.strip().isdigit():
                author_id = int(author_id.strip())
            if not _is_int(author_id):
                return self._fail(f"author_id must be a positive integer, got {author_id!r}")
            data["employeeId"] = author_id
        d1, e1 = _iso_day(date_from, "date_from")
        d2, e2 = _iso_day(date_to, "date_to")
        if e1 or e2:
            return self._fail(e1 or e2)
        if d1 and d2 and d2 < d1:
            return self._fail("date_to is before date_from")
        if d1:
            data["startDate"] = int(_georgia_midnight_utc(d1).timestamp() * 1000)
        if d2:   # the site sends the next midnight (exclusive end)
            data["endDate"] = int(_georgia_midnight_utc(d2 + timedelta(days=1)).timestamp() * 1000)
        if sort not in IDEA_SORTS:
            return self._fail(f"sort must be one of {sorted(IDEA_SORTS)}, got {sort!r}")
        if not _is_int(page):
            return self._fail(f"page must be an integer >= 1, got {page!r}")
        if not _is_int(limit, 1, self.MAX_LIMIT):
            return self._fail(f"limit must be an integer 1..{self.MAX_LIMIT}, got {limit!r}")
        prop, direction = IDEA_SORTS[sort]
        res = self._call("/ideas", params={"clientId": cid},
                         body={"data": data, "paging": {"page": page - 1, "size": limit},
                               "sort": [{"property": prop, "direction": direction}]})
        if "error" in res:
            return {**res, "warning": self.WARNING}
        rows_raw = self._data(res)
        if not isinstance(rows_raw, list):
            return self._fail("ideas answer has no result.data list — layout changed", "layout_changed")
        pg = (res.get("result") or {}).get("page") or {}
        rows = [self._idea(r, bool(include_personal)) for r in rows_raw if isinstance(r, dict)]
        meta = _page_meta(pg.get("total") if isinstance(pg, dict) else None, page, limit, len(rows))
        out = {"source": "idea.municipal.gov.ge", "municipality_id": cid, "status": st or "all",
               "sort": sort, **({"author_id": author_id} if author_id else {}),
               **meta, "page": page, "page_size": limit, "items": rows,
               "statuses": {k: v[0] for k, v in IDEA_TABS.items()}, "warning": self.WARNING}
        if include_personal:
            out["personal_data_warning"] = IDEA_PERSONAL_WARNING
        if not rows and meta["total"] and page > 1:
            out["note"] = f"page {page} is past the end ({meta['total_pages']} pages of {limit})"
        return out

    def authors(self, municipality_id: int = 41, name: str = "", status: str = "",
                category_id: int = 0, min_petitions: int = 1, page: int = 1, limit: int = 50) -> dict:
        """
        The site's public "ავტორები" list: every petition author of a municipality with the number
        of their public petitions, most prolific first.

        name: words of the first / last name (all must occur; matched locally). status: one of the
        site's tabs ("" = all) and category_id narrow WHICH petitions are counted. min_petitions:
        keep authors with at least that many. page 1-based, limit 1..200 (the site returns the
        whole list in one answer; it is paged locally and cached 6 h).

        Returns {source, municipality_id, authors_total (before name / min filter), total,
        total_pages, page, page_size, items: [{id, first_name, last_name, name, petitions, url,
        match: "name_only"}], warning}. Follow with search(author_id=...) for the petitions.
        """
        cid = MunicipalInfrastructureAPI._client(municipality_id)
        if not cid:
            return self._fail(f"municipality_id must be a positive integer, got {municipality_id!r}")
        st = str(status or "").strip().lower()
        if st and st not in IDEA_TABS:
            return self._fail(f"status must be one of {sorted(IDEA_TABS)} or empty, got {status!r}")
        if category_id and not _is_int(category_id):
            return self._fail(f"category_id must be a positive integer, got {category_id!r}")
        if not _is_int(min_petitions):
            return self._fail(f"min_petitions must be an integer >= 1, got {min_petitions!r}")
        if not _is_int(page):
            return self._fail(f"page must be an integer >= 1, got {page!r}")
        if not _is_int(limit, 1, 200):
            return self._fail(f"limit must be an integer 1..200, got {limit!r}")
        words = [w.casefold() for w in re.sub(r"\s+", " ", str(name or "")).strip().split(" ") if w]
        if any(len(w) < 2 for w in words) or len(words) > 4:
            return self._fail("name: up to 4 words of at least 2 characters each")
        key = ("authors", cid, st, category_id or 0)
        full = self._cached(key, self.LIST_TTL)
        if full is None:
            data = {"statusIds": list(IDEA_TABS[st][1]) if st else list(IDEA_ALL)}
            if category_id:
                data["categoryId"] = category_id
            res = self._call("/idea/employees/count", params={"clientId": cid}, body={"data": data})
            if "error" in res:
                return {**res, "warning": self.WARNING}
            raw = self._data(res)
            if not isinstance(raw, list):
                return self._fail("authors answer has no list — layout changed", "layout_changed")
            full = []
            for a in raw:
                if not isinstance(a, dict):
                    continue
                au = self._author(a.get("id"), a.get("firstName"), a.get("lastName"))
                if not au or not au["id"]:
                    continue
                au = {k: v for k, v in au.items() if k not in ("url", "match")}
                au["petitions"] = a.get("count") if isinstance(a.get("count"), int) else None
                au["url"] = f"{IDEA_SITE}/author-details/{au['id']}"
                au["match"] = "name_only"
                full.append(au)
            full.sort(key=lambda a: (-(a["petitions"] or 0), a["id"]))
            self._store(key, full)
        hits = [a for a in full if (a["petitions"] or 0) >= min_petitions
                and all(w in (a["name"] or "").casefold() for w in words)]
        start = (page - 1) * limit
        rows = hits[start:start + limit]
        out = {"source": "idea.municipal.gov.ge", "municipality_id": cid, "status": st or "all",
               "authors_total": len(full), **_page_meta(len(hits), page, limit, len(rows)),
               "page": page, "page_size": limit, "items": rows,
               "note": ("Counts are public petitions per author ACCOUNT. Namesakes are different ids; "
                        "one person may also hold more than one account."),
               "warning": self.WARNING}
        return out

    def categories(self, municipality_id: int = 41) -> dict:
        """Petition categories of a municipality with the number of public petitions in each."""
        cid = MunicipalInfrastructureAPI._client(municipality_id)
        if not cid:
            return self._fail(f"municipality_id must be a positive integer, got {municipality_id!r}")
        hit = self._cached(("cats", cid), self.LIST_TTL)
        if hit is not None:
            return hit
        res = self._call("/idea/categories/count", params={"clientId": cid},
                         body={"data": {"statusIds": list(IDEA_ALL)}})
        if "error" in res:
            return {**res, "warning": self.WARNING}
        data = self._data(res)
        if not isinstance(data, list):
            return self._fail("categories answer has no list — layout changed", "layout_changed")
        items = [{"id": c.get("id"), "name": (c.get("title") or "").strip(), "count": c.get("count")}
                 for c in data if isinstance(c, dict)]
        return self._store(("cats", cid), {"source": "idea.municipal.gov.ge", "municipality_id": cid,
                                           "total": len(items), "items": items, "warning": self.WARNING})


if __name__ == "__main__":
    # Live self-test (real internet, ~5 requests at 1 s). CHECK FAIL = regression.
    sys.stdout.reconfigure(encoding="utf-8")
    fails = []

    def check(label, ok):
        print(f"   CHECK {'ok  ' if ok else 'FAIL'} {label}")
        if not ok:
            fails.append(label)

    api = TbilisiComplaintDecisionsAPI()
    r = api.search(limit=5)
    print("== all:", r.get("error") or f"total={r.get('total')} pages={r.get('total_pages')}")
    for it in (r.get("items") or [])[:2]:
        print("   ", json.dumps({k: it[k] for k in ("case_no", "type", "result", "order_date",
                                                     "published_on", "deemed_served_on")}, ensure_ascii=False))
    check("list answers with rows and a total", "error" not in r and r.get("total", 0) > 0 and len(r["items"]) == 5)
    check("newest first", r.get("items") and r["items"][0]["published_on"] >= r["items"][-1]["published_on"])
    check("every row has a deemed-service date", all(i.get("deemed_served_on") for i in r.get("items") or []))

    c = api.search(types=["construction"], limit=3)
    print("== construction:", c.get("error") or f"total={c.get('total')}")
    check("type filter honoured", "error" not in c and all(i["type"] == "CONSTRUCTION" for i in c["items"])
          and c["total"] < r["total"])
    check("construction rule = 7 days", "error" not in c and all(
        (date.fromisoformat(i["deemed_served_on"]) - date.fromisoformat(i["published_on"])).days == 7
        for i in c["items"]))

    o = api.search(sort="order_date", order="asc", limit=2)
    print("== oldest order:", o.get("error") or [i["order_date"] for i in o["items"]])
    check("ascending order date", "error" not in o and o["items"][0]["order_date"] <= o["items"][-1]["order_date"])

    p = api.search(page=10_000, limit=50)
    check("page past the end = empty, no error", "error" not in p and p["items"] == [] and not p["has_more"])

    check("bad type refused offline", api.search(types=["parking"]).get("error_code") == "bad_input")
    check("limit > 50 refused offline", "error" in api.search(limit=51))
    check("lookup needs a valid code offline", "error" in api.lookup("19/01261751764-16", "123"))

    case = (r.get("items") or [{}])[0].get("case_no") or "19/01261751764-16"
    lk = api.lookup(case, "000000000")
    print("== lookup (dummy code):", lk.get("error") or f"found={lk['found']} code={lk['code_masked']}")
    check("lookup with a non-matching code = not found, code masked",
          "error" not in lk and lk["found"] is False and "000000000" not in json.dumps(lk))

    def no_personal(obj):
        s = json.dumps(obj, ensure_ascii=False)
        return not re.search(r'"(pid|authorPid|authorEmail|authorPhone|authorBirthDate|personInfo|'
                             r'primaryEmail|primaryPhone|birthDate|authorAddress|firstName|lastName)"', s)

    # ── msda.ge ──
    ms = MsdaSiteAPI()
    n = ms.content("NEWS", page=1, limit=5)
    print("== msda news:", n.get("error") or f"total={n.get('total')} pages={n.get('total_pages')}")
    check("msda news list", "error" not in n and n["total"] and n["items"] and n["items"][0]["title"])
    check("msda total_pages is an integer", isinstance(n.get("total_pages"), int))
    la = ms.content("LEGALACT", limit=10)
    names = [f["name"] for it in la.get("items") or [] for f in it["files"]]
    print("== msda legal acts:", la.get("error") or names[:4])
    check("msda legal-act files have readable names", names and all(names))
    if la.get("items"):
        one = ms.item(la["items"][0]["id"])
        check("msda item by id", "error" not in one and one["item"]["id"] == la["items"][0]["id"])
    check("msda unknown id = not_found", ms.item("0" * 24).get("error_code") == "not_found")
    s = ms.search("ტაქსი")
    print("== msda search:", s.get("error") or f"total={s.get('total')}")
    check("msda search (Georgian, UTF-8)", "error" not in s and s["total"] >= 1)
    sc = ms.service_centres()
    print("== msda service centres:", sc.get("error") or f"{sc['total']} from {sc['read_from']}")
    check("service centres read live (>= 5)", "error" not in sc and sc["total"] >= 5
          and all(c["address"] and c["lat"] for c in sc["items"]))

    # ── calendar ──
    cal = MunicipalCalendarAPI()
    mu = cal.municipalities()
    check("calendar municipalities (> 50, Tbilisi 41)", "error" not in mu and mu["total"] > 50
          and any(m["id"] == 41 for m in mu["items"]))
    ev = cal.events([110], limit=3)
    print("== calendar Kutaisi:", ev.get("error") or f"total={ev.get('total')}")
    check("calendar events for Kutaisi", "error" not in ev and ev["total"] and ev["items"])
    check("calendar rows carry no personal data", no_personal(ev))
    if ev.get("items"):
        one = cal.event(ev["items"][0]["id"])
        check("calendar event by id", "error" not in one and one["item"]["lat"] and no_personal(one))
    check("calendar unknown event = not_found", cal.event("0" * 24).get("error_code") == "not_found")
    cs = cal.search("ფესტივალი", limit=5)
    print("== calendar search:", cs.get("error") or f"total={cs.get('total')}")
    check("calendar search", "error" not in cs and cs["total"] >= 1 and no_personal(cs))
    ct = cal.categories()
    check("calendar categories", "error" not in ct and ct["total"] >= 5)

    # ── MS INFRASTRUCTURE ──
    b = MunicipalInfrastructureAPI()
    bp = b.projects("in_progress", limit=3)
    print("== build in progress:", bp.get("error") or f"total={bp.get('total')}")
    check("build projects in progress", "error" not in bp and bp["total"] and bp["items"])
    bf = b.projects("finished", address="აგლაძის", limit=5)
    check("build address filter", "error" not in bf and 0 < (bf.get("total") or 0) < 100)
    pr = b.project(29)
    print("== build project 29:", pr.get("error") or json.dumps(pr["item"]["tender"], ensure_ascii=False)[:200])
    check("build project detail with tender + contractor", "error" not in pr and pr["item"]["tender"]
          and pr["item"]["tender"]["number"])
    check("build detail drops contractor contacts", "error" not in pr
          and not re.search(r'"(mail|phoneNumber)"', json.dumps(pr, ensure_ascii=False)))
    fl = b.filters()
    check("build filters", "error" not in fl and fl["categories"] and fl["regions"] and fl["customers"])
    check("build status required offline", b.projects("").get("error_code") == "bad_input")

    # ── MS IDEA ──
    ide = MunicipalPetitionsAPI()
    ip = ide.search(limit=3)
    print("== petitions:", ip.get("error") or f"total={ip.get('total')}")
    check("petitions list", "error" not in ip and ip["total"] and ip["items"])
    check("petition rows: public author name + id only", no_personal(ip)
          and all(set(i["author"]) == {"id", "first_name", "last_name", "name", "url", "match"}
                  and i["author"]["id"] for i in ip["items"]))
    au = ide.authors(limit=3)
    print("== petition authors:", au.get("error") or f"authors={au.get('authors_total')}")
    check("authors list, most prolific first", "error" not in au and au["authors_total"] > 100
          and au["items"][0]["petitions"] >= au["items"][-1]["petitions"] and no_personal(au))
    if au.get("items"):
        top = au["items"][0]
        mine = ide.search(author_id=top["id"], limit=3)
        check("petitions of one author", "error" not in mine and mine["total"] == top["petitions"]
              and all(i["author"]["id"] == top["id"] for i in mine["items"]))
    ia = ide.search(status="agreed", limit=3)
    check("petitions status tab", "error" not in ia and all(i["status_id"] == 15 for i in ia["items"]))
    ik = ide.search(keyword="პარკი", sort="most_signed", limit=3)
    check("petitions keyword + sort", "error" not in ik and ik["total"] and
          ik["items"][0]["signatures"] >= ik["items"][-1]["signatures"])
    ic = ide.categories()
    check("petition categories", "error" not in ic and ic["total"] >= 5)

    print(f"\n{len(fails)} CHECK failure(s)" + (": " + "; ".join(fails) if fails else ""))
    sys.exit(1 if fails else 0)
