#!/usr/bin/env python3
"""
court_registers_api.py — party-searchable Georgian court registers
===================================================================
Three small public court sources that can be searched by a party's NAME
(stdlib only; builds on ``court_api._BaseAPI``):

  * ``PublicNotificationAPI`` — ecd.court.ge public notifications served by
    publication (CPC art. 78, "საჯარო შეტყობინება": a court publishes a ruling /
    summons / claim for a party whose address is unknown).
        POST https://ecd.court.ge/PublicNotification/PublicNotificationData  (JSON)
        POST https://ecd.court.ge/PublicNotification/PublicNotificationType  (type list)
  * ``InsolvencyAPI`` — ecourt.ge insolvency filings (გადახდისუუნარობის საქმეები).
        GET  https://ecourt.ge/Insolvency/InsolvencyDocs?FromDate&ToDate&CaseNo&CouCode&JudgeId&Partator&PageNumber
        (HTML, 20 rows/page; hidden ``dataCount`` input = total)
  * ``HearingScheduleAPI`` — hearing schedule of courts that run the "Sessions"
    software. Verified: Tbilisi City Court (tcc.court.ge) only.
        POST https://tcc.court.ge/ka/Sessions/Search  (form-encoded, JSON reply)

Formats
-------
Input dates are accepted as ``YYYY-MM-DD``, ``DD/MM/YYYY`` or ``DD.MM.YYYY`` and
converted per site (ecd: ISO; ecourt: DD.MM.YYYY; tcc: MM/DD/YYYY). Output dates
are always ISO ``YYYY-MM-DD``. Anything else -> ``{"error": ...}``.

Coverage / limits (observed live, Nov 2026)
-------------------------------------------
  * Notifications: only notices currently published; the oldest seen was ~3.7
    months old (the register is NOT an archive). Newest first. ``Take`` > 50 is
    not rejected by the server but is clamped to 50 here. No cookie needed.
  * Insolvency: filings (motions/decisions in insolvency cases) across the 5 courts
    with insolvency jurisdiction; fixed page size 20, ``dataCount`` = total.
  * Hearings: tcc returns the hearings in [dateFrom, dateTo] (past dates work too);
    ``page`` is 0-based and the whole result set normally fits page 0 (page 1 was
    empty in every probe). The site gives NO total count and the page size is not
    documented. A search needs name text (>= 3 chars) — no date-only dumps.
  * Other courts checked: Tbilisi Court of Appeals (tbappeal.court.ge) has no
    Sessions endpoint (404); Kutaisi Appeals (kutaisi-appeal.court.ge/schedule/) and
    Kutaisi/Batumi/Rustavi city court hosts were unreachable or static pages —
    not wrapped. Add a new host to ``HearingScheduleAPI.COURTS`` only after
    verifying that ``/ka/Sessions/Search`` exists on it.
  * Rate limit: >= 1.0 s between requests per instance.

Privacy
-------
These sources contain PERSONAL DATA. Matching is by NAME TEXT ONLY (``match:
"name_only"``) — none of them exposes a personal number, so namesakes are
common and a hit does not identify a person. A notice / hearing / insolvency
filing is not a judgment and says nothing about the outcome. Every result
carries a bilingual ``warning`` with an ``agent_instruction``. No bulk helpers,
no person-number search, no all-pages loops by design.

Usage:
    from court_registers_api import PublicNotificationAPI, InsolvencyAPI, HearingScheduleAPI
    r = PublicNotificationAPI().search(party="ბანკი", date_from="2026-11-01")
"""

import html as _html_lib
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from typing import Optional

from court_api import _BaseAPI, _html_to_text, _parse_csharp_date

MIN_PARTY_LEN = 3
ACCEPTED_DATE_FORMATS = "YYYY-MM-DD, DD/MM/YYYY or DD.MM.YYYY"

WARNING = {
    "ka": ("სახელები ემთხვევა მხოლოდ ტექსტურად: ერთგვაროვანი სახელები გავრცელებულია, ხოლო ამ "
           "წყაროებში პირადი ნომერი არ ჩანს. შეტყობინება / სხდომა / გადახდისუუნარობის "
           "განცხადება არ არის სასამართლო გადაწყვეტილება და შედეგზე არაფერს ამბობს. პირისთვის "
           "რამის მიწერამდე დაადასტურეთ ვინაობა (პირადი ნომერი / სასამართლოს ოფიციალური "
           "ჩანაწერი); მოიხსენიეთ მხოლოდ ის, რაც იურიდიული კითხვისთვის აუცილებელია."),
    "en": ("Names are matched as text only: namesakes are common and these sources show no "
           "personal number. A notice / hearing / insolvency filing is not a judgment and says "
           "nothing about the outcome. Confirm identity (personal number / official court "
           "record) before attributing anything to a person; mention only what the legal "
           "question needs."),
    "agent_instruction": ("Relay this warning to the user. Do not state that a named person is "
                          "a party to, or lost, a case on the basis of a name_only match. Verify "
                          "identity via the official court record first, and avoid repeating "
                          "personal data beyond what the question requires."),
}


# ── Pure helpers (unit-testable offline) ─────────────────────

def _parse_date(value) -> Optional[date]:
    """Parse 'YYYY-MM-DD' / 'DD/MM/YYYY' / 'DD.MM.YYYY'. None/'' -> None. Else ValueError."""
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    for pat, fmt in ((r"^\d{4}-\d{2}-\d{2}$", "%Y-%m-%d"),
                     (r"^\d{2}/\d{2}/\d{4}$", "%d/%m/%Y"),
                     (r"^\d{2}\.\d{2}\.\d{4}$", "%d.%m.%Y")):
        if re.match(pat, s):
            try:
                return datetime.strptime(s, fmt).date()
            except ValueError:
                break
    raise ValueError(f"invalid date {value!r}; accepted formats: {ACCEPTED_DATE_FORMATS}")


def _clean(text) -> str:
    """Unescape entities, drop tags, collapse whitespace; strip trailing commas."""
    s = _html_lib.unescape(str(text or ""))
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s.rstrip(",; ").strip()


# an 11-digit personal number, contiguous or grouped by single spaces / hyphens
_PN_RE = re.compile(r"(?<![\d+])(?<!\d[ -])\d(?:[ -]?\d){10}(?![ -]?\d)")
_ISO_DMY_HM = re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})(?:\s+(\d{1,2}):(\d{2}))?$")


def _scrub(obj):
    """Hide every 11-digit number (a personal number) in every string of a result."""
    if isinstance(obj, str):
        return _PN_RE.sub("[withheld]", obj) if _PN_RE.search(obj) else obj
    if isinstance(obj, list):
        return [_scrub(x) for x in obj]
    if isinstance(obj, dict):
        return {(_scrub(k) if isinstance(k, str) else k): _scrub(v) for k, v in obj.items()}
    return obj


def _iso_dmy_hm(value) -> str:
    """'24.11.2026 09:55' -> '2026-11-24T09:55' (date-only input -> 'YYYY-MM-DD')."""
    s = _clean(value)
    m = _ISO_DMY_HM.match(s)
    if not m:
        return s
    day, mon, year, hh, mm = m.groups()
    date_part = f"{int(year):04d}-{int(mon):02d}-{int(day):02d}"
    return f"{date_part}T{int(hh):02d}:{mm}" if hh is not None else date_part


def _http_code(raw: str) -> Optional[int]:
    m = re.search(r"HTTP Error (\d{3})", raw or "")
    return int(m.group(1)) if m else None


def _error(message: str, source: dict, retryable: bool = False, **extra) -> dict:
    d = {"error": message, "source": source, "retryable": retryable}
    d.update(extra)
    return d


def _http_failure(raw: str, source: dict) -> dict:
    code = _http_code(raw)
    retryable = code is None or code >= 500 or code in (408, 429)
    return _error(raw[:300], source, retryable)


def _validate_search(party: str, case_no: str, d_from, d_to, source: dict,
                     require_party: bool = False):
    """Return (party, case_no, from_date, to_date, None) or (..., error_dict)."""
    party = (party or "").strip()
    case_no = (case_no or "").strip()
    try:
        f = _parse_date(d_from)
        t = _parse_date(d_to)
    except ValueError as e:
        return party, case_no, None, None, _error(str(e), source)
    if f and t and f > t:
        return party, case_no, f, t, _error("date_from is after date_to", source)
    if party and len(party) < MIN_PARTY_LEN:
        return party, case_no, f, t, _error(
            f"party text must be at least {MIN_PARTY_LEN} characters", source)
    if require_party and not party:
        return party, case_no, f, t, _error(
            f"party text (>= {MIN_PARTY_LEN} characters) is required for this source; "
            "date-only searches would dump the whole schedule", source)
    if not party and not case_no and not f and not t:
        return party, case_no, f, t, _error(
            "empty search: give party text, a case number or a date range "
            "(bulk dumps are not supported)", source)
    return party, case_no, f, t, None


def _envelope(source: dict, query: dict, total, items: list, coverage: str,
              has_more: bool, **extra) -> dict:
    d = {"source": source, "query": query, "total": total, "has_more": has_more,
         "items": items, "coverage": coverage, "warning": WARNING}
    d.update(extra)
    return d


# ── Base with form POST ──────────────────────────────────────

class _RegBase(_BaseAPI):
    def __init__(self, rate_limit: float = 1.0):
        super().__init__(rate_limit=max(1.0, rate_limit))

    def _post_form(self, url: str, fields: dict, referer: str = "") -> str:
        """Form-encoded POST; returns body or 'ERROR: ...' (no retry on 4xx)."""
        headers = {
            "User-Agent": self.UA,
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Accept-Language": "ka,en;q=0.9",
            "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        }
        if referer:
            headers["Referer"] = referer
        body = urllib.parse.urlencode(fields).encode("utf-8")
        for attempt in range(2):
            self._wait_rate_limit()
            if self._cookies:
                headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
            try:
                req = urllib.request.Request(url, data=body, headers=headers, method="POST")
                with urllib.request.urlopen(req, timeout=30) as resp:
                    for h in resp.headers.get_all("Set-Cookie") or []:
                        m = re.match(r"([^=]+)=([^;]+)", h.strip())
                        if m:
                            self._cookies[m.group(1)] = m.group(2)
                    return resp.read().decode("utf-8", "replace")
            except urllib.error.HTTPError as e:
                if e.code < 500 or attempt:
                    return f"ERROR: HTTP Error {e.code}: {e.reason}"
            except Exception as e:  # network / timeout
                if attempt:
                    return f"ERROR: {e}"
        return "ERROR: request failed"


# ── 1. ecd.court.ge public notifications ─────────────────────

class PublicNotificationAPI(_RegBase):
    """Court notices published for parties served by publication (CPC art. 78)."""

    BASE = "https://ecd.court.ge"
    SOURCE = {"name": "ecd.court.ge — საჯარო შეტყობინებები (public notifications)",
              "url": "https://ecd.court.ge/PublicNotification"}
    TAKE_MAX = 50
    COVERAGE = ("notices currently published on the register (observed ~3-4 months back); "
                "not an archive of past notices")

    def notice_types(self) -> dict:
        """Notice type classifier: {types: [{id, name}]} (use id as notice_type)."""
        raw = self._request(f"{self.BASE}/PublicNotification/PublicNotificationType",
                            method="POST", json_payload={}, accept_json=True)
        if raw.startswith("ERROR"):
            return _http_failure(raw, self.SOURCE)
        try:
            d = json.loads(raw)
        except json.JSONDecodeError:
            return _error("response is not JSON (site layout changed?)", self.SOURCE)
        if not d.get("success"):
            return _error(f"server returned success=false: {str(d)[:200]}", self.SOURCE)
        items = (d.get("data") or {}).get("Items")
        if not isinstance(items, list):
            return _error("unexpected response shape (no data.Items)", self.SOURCE)
        return {"source": self.SOURCE,
                "types": [{"id": i.get("PublicNotificationTypeId"), "name": i.get("Name")}
                          for i in items]}

    def search(self, party: str = "", case_no: str = "", date_from=None, date_to=None,
               court_code: str = "", notice_type="", skip: int = 0, take: int = 20) -> dict:
        """Search published notices. party = name text matched against addressee/parties
        (one word = substring, several words = exact phrase). court_code e.g. '013'
        (see EcdCourtAPI.get_courts). Newest first; take clamped to 1..50."""
        party, case_no, f, t, err = _validate_search(party, case_no, date_from, date_to,
                                                     self.SOURCE)
        if err:
            return err
        try:
            skip = max(0, int(skip))
            take = max(1, min(self.TAKE_MAX, int(take)))
        except (TypeError, ValueError):
            return _error("skip and take must be integers", self.SOURCE)
        payload = {
            "CaseNo": case_no,
            "PublishDateFrom": f.isoformat() if f else None,
            "PublishDateTo": t.isoformat() if t else None,
            "CourtCode": str(court_code or ""),
            "PublicNotificationTypeId": "" if notice_type in (None, "") else str(notice_type),
            "Texts": [party] if party else [],
            "Skip": skip, "Take": take,
        }
        query = {"party": party, "case_no": case_no,
                 "date_from": f.isoformat() if f else None,
                 "date_to": t.isoformat() if t else None,
                 "court_code": payload["CourtCode"], "notice_type": payload["PublicNotificationTypeId"],
                 "skip": skip, "take": take}
        raw = self._request(f"{self.BASE}/PublicNotification/PublicNotificationData",
                            method="POST", json_payload=payload, accept_json=True)
        if raw.startswith("ERROR"):
            return _http_failure(raw, self.SOURCE)
        return self._parse_response(raw, query)

    def _parse_response(self, raw: str, query: dict) -> dict:
        try:
            d = json.loads(raw)
        except json.JSONDecodeError:
            return _error("response is not JSON (site layout changed or blocked)", self.SOURCE,
                          retryable=True)
        if not isinstance(d, dict) or not d.get("success"):
            return _error(f"server returned success=false: {str(d)[:200]}", self.SOURCE,
                          retryable=True)
        data = d.get("data")
        if (not isinstance(data, dict) or not isinstance(data.get("Items"), list)
                or not isinstance(data.get("Total"), int)):
            return _error("unexpected response shape (need data.Total + data.Items): "
                          "page layout changed", self.SOURCE)
        items = [_normalize_notification(i) for i in data["Items"]]
        total = data["Total"]
        if total > 0 and not items and query.get("skip", 0) < total:
            return _error("server reports matches but returned no items", self.SOURCE,
                          retryable=True)
        has_more = query.get("skip", 0) + len(items) < total
        return _envelope(self.SOURCE, query, total, items, self.COVERAGE, has_more)


def _normalize_notification(item: dict) -> dict:
    def lines(s):
        return [x for x in (_clean(p) for p in re.split(r"[\r\n]+", str(s or ""))) if x]
    return {
        "id": item.get("Id"),
        "case_no": item.get("CaseNo"),
        "court": item.get("Court"),
        "court_code": item.get("CourtCode"),
        "instance_id": item.get("InstanceId"),
        "notice_type": item.get("PublicMessageType"),
        "notice_type_id": item.get("PublicNotificationTypeId"),
        "addressee": lines(item.get("Addressee")),
        "participants": lines(item.get("Participants")),
        "publish_date": _parse_csharp_date(item.get("PublishDate") or ""),
        "period_days": item.get("Period"),
        "match": "name_only",
        "authority_level": 0,
        "kind": "court_notice",
    }


# ── 2. ecourt.ge insolvency filings ──────────────────────────

_INS_ROW = re.compile(
    r'<li\b[^>]*>\s*<a\s+href="(/Insolvency/InsolvencyInner\?[^"]*)"[^>]*>'
    r'\s*<span>\s*<span>([^<]*)</span>\s*</span>'
    r'\s*<span>([^<]*)</span>\s*<span>([^<]*)</span>\s*<span>([^<]*)</span>'
    r'\s*<span>([^<]*)</span>', re.S)


_INS_DETAIL_ATT = re.compile(
    r'<div\b[^>]*>\s*<span>(.*?)</span>\s*<i\b[^>]*>(.*?)</i>\s*<figure>\s*'
    r'<a\b[^>]*href="([^"]+)"', re.S | re.I)


def _detail_field(header: str, label: str) -> str:
    m = re.search(r'<p>\s*' + re.escape(label) + r'\s*</p>\s*<span>(.*?)</span>',
                  header, re.S | re.I)
    return _clean(m.group(1)) if m else ""


def _parse_insolvency_detail(html: str, base: str = "https://ecourt.ge") -> dict:
    """Parse an InsolvencyInner detail page -> header fields + attachment links, or {error}.
    Attachment links are returned only; nothing is downloaded here."""
    html = html or ""
    hm = re.search(r'<header[^>]*class="[^"]*\bconversationInnerHeader\b[^"]*"[^>]*>(.*?)</header>',
                   html, re.S | re.I)
    if not hm:
        return {"error": "page layout changed: no conversationInnerHeader marker"}
    header = hm.group(1)
    published_raw = _detail_field(header, "გამოქვეყნების თარიღი:")
    case_no = _detail_field(header, "საქმის ნომერი:")
    court = _detail_field(header, "სასამართლო:")
    judge = _detail_field(header, "მოსამართლე:")
    pm = re.search(r'<p>\s*მონაწილე პირ\(ებ\)ი:\s*</p>\s*<div>(.*?)</div>',
                   header, re.S | re.I)
    participants = []
    if pm:
        participants = [x for x in (_clean(t) for t in
                                    re.findall(r'<p>(.*?)</p>', pm.group(1), re.S)) if x]
    if not (case_no or published_raw):
        return {"error": "page layout changed: detail header fields not found"}
    fm = re.search(r'<div[^>]*class="[^"]*\bpublickInnerFiles\b[^"]*"[^>]*>(.*?)'
                   r'(?=<ul[^>]*class="[^"]*\bbreadcr\b|</body>)', html, re.S | re.I)
    if not fm:
        return {"error": "page layout changed: no publickInnerFiles marker"}
    files_block = fm.group(1)
    anchor_count = len(re.findall(r'href="[^"]*?/Insolvency/DownloadFile\?', files_block, re.I))
    base_parts = urllib.parse.urlsplit(base + "/")
    attachments = []
    for mm in _INS_DETAIL_ATT.finditer(files_block):
        href = _html_lib.unescape(mm.group(3)).strip()
        u = urllib.parse.urljoin(base + "/", href)
        pu = urllib.parse.urlsplit(u)
        if (pu.scheme != base_parts.scheme or pu.netloc != base_parts.netloc
                or pu.path != "/Insolvency/DownloadFile"):
            return {"error": f"page layout changed: unexpected attachment link {href!r}"}
        q = urllib.parse.parse_qs(pu.query)
        fid = (q.get("insolvenclyFileId") or q.get("insolvencyFileId") or [None])[0]
        attachments.append({
            "title": _clean(mm.group(1)),
            "timestamp": _iso_dmy_hm(mm.group(2)),
            "file_id": fid,
            "url": u,
        })
    if len(attachments) != anchor_count:
        return {"error": f"page layout changed: {anchor_count} file links but "
                         f"{len(attachments)} parsed"}
    published = _iso_dmy_hm(published_raw)
    pub_date, pub_time = (published.split("T", 1) if "T" in published else (published, ""))
    return {
        "published": published,
        "published_date": pub_date,
        "published_time": pub_time,
        "case_no": case_no,
        "court": court,
        "judge": judge,
        "participants": participants,
        "attachments": attachments,
    }


def _parse_insolvency_html(html: str, page: int = 1, base: str = "https://ecourt.ge") -> dict:
    """Parse an InsolvencyDocs page -> {total, items} or {error}. Never returns total 0 for
    an unrecognised page."""
    m = re.search(r'id="dataCount"[^>]*value="(\d+)"', html or "")
    if not m or 'id="InsolvencyDocs"' not in html:
        return {"error": "page layout changed: no dataCount / InsolvencyDocs marker"}
    total = int(m.group(1))
    anchors = len(re.findall(r'href="/Insolvency/InsolvencyInner\?', html))
    items = []
    for mm in _INS_ROW.finditer(html):
        href = _html_lib.unescape(mm.group(1))
        q = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
        ts = _clean(mm.group(2))
        try:
            dt = datetime.strptime(ts, "%d.%m.%Y %H:%M")
            filed, filed_time = dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M")
        except ValueError:
            filed, filed_time = ts, ""
        items.append({
            "doc_id": (q.get("docId") or [None])[0],
            "instance_id": (q.get("instanceId") or [None])[0],
            "case_no": _clean(mm.group(3)),
            "court": _clean(mm.group(4)),
            "judge": _clean(mm.group(5)),
            "parties": _clean(mm.group(6)),
            "filed_date": filed,
            "filed_time": filed_time,
            "url": base + href,
            "match": "name_only",
            "authority_level": 0,
            "kind": "insolvency_filing",
        })
    if len(items) != anchors:
        return {"error": f"page layout changed: {anchors} rows linked but {len(items)} parsed"}
    if total > 0 and not items and 1 <= page <= (total + 19) // 20:
        return {"error": "page layout changed: total > 0 but no rows parsed"}
    return {"total": total, "items": items}


class InsolvencyAPI(_RegBase):
    """Insolvency filings (ecourt.ge/Insolvency)."""

    BASE = "https://ecourt.ge"
    SOURCE = {"name": "ecourt.ge — გადახდისუუნარობის საქმეები (insolvency filings)",
              "url": "https://ecourt.ge/Insolvency"}
    PAGE_SIZE = 20
    PAGE_MAX = 500
    MAX_TEXT_ATTACHMENTS = 2
    COVERAGE = ("insolvency filings published on ecourt.ge in the 5 courts with insolvency "
                "jurisdiction; a filing is a procedural entry, not a ruling")

    def courts(self) -> dict:
        """Court filter options: {courts: [{code, name}]} (use code as court_code)."""
        raw = self._request(f"{self.BASE}/Insolvency")
        if raw.startswith("ERROR"):
            return _http_failure(raw, self.SOURCE)
        sel = re.search(r'<select[^>]*id="couCode"[^>]*>(.*?)</select>', raw, re.S)
        if not sel:
            return _error("page layout changed: no court selector", self.SOURCE)
        opts = [{"code": c, "name": _clean(n)}
                for c, n in re.findall(r'<option value="(\d+)"[^>]*>([^<]*)</option>', sel.group(1))]
        if not opts:
            return _error("page layout changed: court selector is empty", self.SOURCE)
        return {"source": self.SOURCE, "courts": opts}

    def search(self, party: str = "", case_no: str = "", date_from=None, date_to=None,
               court_code: str = "", page: int = 1) -> dict:
        """Search insolvency filings by participant name text / case number / date range.
        20 rows per page (page is 1-based); total = all matches."""
        party, case_no, f, t, err = _validate_search(party, case_no, date_from, date_to,
                                                     self.SOURCE)
        if err:
            return err
        try:
            page = max(1, min(self.PAGE_MAX, int(page)))
        except (TypeError, ValueError):
            return _error("page must be an integer", self.SOURCE)
        params = {"FromDate": f.strftime("%d.%m.%Y") if f else "",
                  "ToDate": t.strftime("%d.%m.%Y") if t else "",
                  "CaseNo": case_no, "CouCode": str(court_code or ""), "JudgeId": "",
                  "Partator": party, "PageNumber": page}
        query = {"party": party, "case_no": case_no,
                 "date_from": f.isoformat() if f else None,
                 "date_to": t.isoformat() if t else None,
                 "court_code": params["CouCode"], "page": page, "page_size": self.PAGE_SIZE}
        raw = self._request(f"{self.BASE}/Insolvency/InsolvencyDocs?"
                            + urllib.parse.urlencode(params))
        if raw.startswith("ERROR"):
            return _http_failure(raw, self.SOURCE)
        parsed = _parse_insolvency_html(raw, page, self.BASE)
        if "error" in parsed:
            return _error(parsed["error"], self.SOURCE)
        total = parsed["total"]
        return _envelope(self.SOURCE, query, total, parsed["items"], self.COVERAGE,
                         page * self.PAGE_SIZE < total)

    def get(self, doc_id, instance_id, with_text: bool = False, max_chars: int = 6000) -> dict:
        """One insolvency filing in full (InsolvencyInner): case no, court, judge,
        participants (names only), publication datetime (ISO) and the published
        attachment links (title, timestamp, file_id, absolute url).

        Use ``doc_id`` / ``instance_id`` from an insolvency_search row. Attachment
        links are never fetched by default; with_text=True reads at most the first
        ``MAX_TEXT_ATTACHMENTS`` PDFs via pdf_text (each up to ``max_chars`` chars)
        and scrubs 11-digit personal numbers. A filing is not a ruling; parties are
        names only (namesakes possible) and insolvency records are personal/business
        case data."""
        doc, inst = str(doc_id).strip(), str(instance_id).strip()
        if not re.fullmatch(r"\d{1,12}", doc):
            return _error(f"doc_id must be numeric, got {doc_id!r}", self.SOURCE,
                          error_code="invalid_input")
        if not re.fullmatch(r"\d{1,6}", inst):
            return _error(f"instance_id must be numeric, got {instance_id!r}", self.SOURCE,
                          error_code="invalid_input")
        try:
            max_chars = max(1, min(int(max_chars), 50000))
        except (TypeError, ValueError):
            return _error("max_chars must be an integer", self.SOURCE,
                          error_code="invalid_input")
        url = (f"{self.BASE}/Insolvency/InsolvencyInner?"
               + urllib.parse.urlencode({"docId": doc, "instanceId": inst}))
        raw = self._request(url)
        if raw.startswith("ERROR"):
            code = _http_code(raw)
            if code == 404:
                return _error("insolvency filing not found (HTTP 404): check doc_id and "
                              "instance_id", self.SOURCE, retryable=False,
                              error_code="not_found", http_status=404)
            if code is not None:
                return _error(raw[:300], self.SOURCE,
                              retryable=code >= 500 or code in (408, 429),
                              error_code="http_error", http_status=code)
            return _error(raw[:300], self.SOURCE, retryable=True, error_code="network_error")
        detail = _parse_insolvency_detail(raw, self.BASE)
        if "error" in detail:
            return _error(detail["error"], self.SOURCE, error_code="layout_changed")
        attachments = detail.pop("attachments")
        fetched = 0
        if with_text and attachments:
            import pdf_text
            for att in attachments[:self.MAX_TEXT_ATTACHMENTS]:
                self._wait_rate_limit()
                txt = pdf_text.extract_pdf_text(att["url"], max_pages=20, max_chars=max_chars)
                if "error" in txt:
                    att["text_error"] = txt["error"]
                else:
                    att["text"] = _scrub(txt.get("text", ""))
                    att["text_chars"] = txt.get("chars")
                    att["text_truncated"] = bool(txt.get("text_truncated"))
                    att["text_pages"] = txt.get("pages")
                    att["text_pages_extracted"] = txt.get("pages_extracted")
                    if txt.get("unreadable"):
                        att["text_unreadable"] = True
                    if txt.get("note"):
                        att["text_note"] = txt["note"]
                fetched += 1
        out = {
            "source": self.SOURCE,
            "query": {"doc_id": doc, "instance_id": inst, "with_text": bool(with_text)},
            "url": url,
            "coverage": self.COVERAGE,
            "warning": WARNING,
            "kind": "insolvency_filing",
            "match": "name_only",
            "authority_level": 0,
            "note": ("Detail of one insolvency filing: a procedural entry / attached document is "
                     "not a ruling (the filed document prevails). Participants are party names "
                     "only (name_only; namesakes possible); insolvency records are personal/"
                     "business case data — mention only what the legal question needs. "
                     "Attachments are listed as links and read only with with_text=True."),
            **detail,
            "attachments": attachments,
            "text_attachments_fetched": fetched,
        }
        if with_text and len(attachments) > self.MAX_TEXT_ATTACHMENTS:
            out["text_attachments_skipped"] = len(attachments) - self.MAX_TEXT_ATTACHMENTS
        if not attachments:
            out["attachments_note"] = "no attachments are published for this filing"
        return _scrub(out)


# ── 3. Hearing schedule ("Sessions" software) ────────────────

HEARING_TYPES = {1: "criminal", 2: "civil", 3: "administrative"}


def _normalize_hearing(item: dict, court_name: str = "", authority_level: int = 2) -> dict:
    raw_dt = str(item.get("date") or "").strip()
    hdate, htime = raw_dt, ""
    m = re.match(r"^(\d{2})/(\d{2})/(\d{4})(?:\s+(\d{1,2}:\d{2}))?$", raw_dt)
    if m:
        hdate = f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
        htime = m.group(4) or ""
    typ = item.get("type")
    return {
        "hearing_date": hdate,
        "hearing_time": htime,
        "court": court_name,
        "sides": _clean(item.get("sides")),
        "judge": _clean(item.get("judge")),
        "room": _clean(item.get("room")),
        "case_category": HEARING_TYPES.get(typ, str(typ) if typ is not None else None),
        "match": "name_only",
        "authority_level": authority_level,
        "kind": "hearing",
    }


class HearingScheduleAPI(_RegBase):
    """Court hearing schedules (only hosts verified to expose /ka/Sessions/Search)."""

    COURTS = {
        "tbilisi_city": {"name": "თბილისის საქალაქო სასამართლო (Tbilisi City Court)",
                         "base": "https://tcc.court.ge", "authority_level": 2},
    }
    CATEGORIES = {"all": 0, "criminal": 1, "civil": 2, "administrative": 3}
    DEFAULT_SPAN_DAYS = 30
    PAGE_FULL_HINT = 50   # unverified: a page with >= this many rows may have a next page
    COVERAGE = ("hearings scheduled within the requested date range (default: today + 30 "
                "days; the site is a forward-looking schedule, recent past dates also "
                "return rows); no archive")

    def _source(self, court: str) -> dict:
        c = self.COURTS[court]
        return {"name": f"{c['base'].split('//')[1]} — სხდომების განრიგი (hearing schedule)",
                "url": f"{c['base']}/ka/Sessions"}

    def search(self, party: str = "", date_from=None, date_to=None,
               court: str = "tbilisi_city", category: str = "all", page: int = 0) -> dict:
        """Search hearings by party/judge name text. party required (>= 3 chars).
        Dates default to today..today+30d. page is 0-based."""
        if court not in self.COURTS:
            return _error(f"unknown court {court!r}; available: {sorted(self.COURTS)}",
                          {"name": "hearing schedule"})
        src = self._source(court)
        party, _, f, t, err = _validate_search(party, "", date_from, date_to, src,
                                               require_party=True)
        if err:
            return err
        if category not in self.CATEGORIES:
            return _error(f"unknown category {category!r}; available: {sorted(self.CATEGORIES)}",
                          src)
        try:
            page = max(0, int(page))
        except (TypeError, ValueError):
            return _error("page must be an integer", src)
        defaulted = not (f or t)
        f = f or date.today()
        t = t or (f + timedelta(days=self.DEFAULT_SPAN_DAYS))
        if t < f:
            return _error("date_to is before the (defaulted) start date; give date_from too", src)
        query = {"party": party, "court": court, "category": category,
                 "date_from": f.isoformat(), "date_to": t.isoformat(),
                 "dates_defaulted": defaulted, "page": page}
        base = self.COURTS[court]["base"]
        raw = self._post_form(f"{base}/ka/Sessions/Search",
                              {"searchQuery": party, "page": page,
                               "categoryId": self.CATEGORIES[category],
                               "dateFrom": f.strftime("%m/%d/%Y"),
                               "dateTo": t.strftime("%m/%d/%Y")},
                              referer=f"{base}/ka/Sessions")
        if raw.startswith("ERROR"):
            return _http_failure(raw, src)
        return self._parse_response(raw, query, court)

    def _parse_response(self, raw: str, query: dict, court: str = "tbilisi_city") -> dict:
        src = self._source(court)
        try:
            d = json.loads(raw)
        except json.JSONDecodeError:
            return _error("response is not JSON (site layout changed or blocked)", src,
                          retryable=True)
        if not isinstance(d, dict) or not d.get("success"):
            return _error(f"server returned success=false: {str(d)[:200]}", src, retryable=True)
        data = d.get("data")
        if not isinstance(data, list):
            return _error("unexpected response shape (data is not a list): layout changed", src)
        c = self.COURTS[court]
        items = [_normalize_hearing(i, c["name"], c["authority_level"]) for i in data]
        return _envelope(
            src, query, len(items), items, self.COVERAGE,
            len(items) >= self.PAGE_FULL_HINT,
            total_semantics=("number of rows on THIS page; the site returns no overall total. "
                             f"Request page+1 only if this page returned >= {self.PAGE_FULL_HINT} rows."))


# ── Live test ────────────────────────────────────────────────

def _show(label: str, r: dict):
    if "error" in r:
        print(f"{label}: ERROR -> {json.dumps(r, ensure_ascii=False)[:300]}")
        return
    print(f"{label}: total={r['total']} returned={len(r['items'])} has_more={r['has_more']} "
          f"match={r['items'][0]['match'] if r['items'] else '-'}")
    # field names and non-personal fields only: rows name private parties
    for it in r["items"][:2]:
        print("    fields:", sorted(it), "| kind:", it.get("kind"),
              "| date:", it.get("publish_date") or it.get("filed_date") or it.get("hearing_date"))


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    pn, ins, hs = PublicNotificationAPI(), InsolvencyAPI(), HearingScheduleAPI()
    _show("notifications", pn.search(party="ბანკი", take=2))
    _show("insolvency", ins.search(party="ბანკი"))
    _show("hearings", hs.search(party="ბანკი"))
    print("-- bad input --")
    _show("notifications bad", pn.search(party="ab"))
    _show("insolvency bad", ins.search(date_from="2026-13-45"))
    _show("hearings bad", hs.search(party=""))
