#!/usr/bin/env python3
"""
court_api.py — Georgian court practice APIs
============================================
Two reverse-engineered, undocumented APIs covering Georgia's court practice:

  * ecd.court.ge      — common courts' case-production system (decisions & acts)
  * supremecourt.ge   — Supreme Court cassation decisions (+ Grand Chamber)

Zero dependencies (stdlib only), matching the style of matsne_api.py.

Authority hierarchy (authority_level, higher = stronger):
  5  — Supreme Court GRAND CHAMBER (binding on all common courts)
  4  — Supreme Court chamber (cassation)
  3  — Appeals court (second instance)
  2  — First-instance court

Endpoints (ecd.court.ge, all POST + JSON):
  /Classifiers/Instances, /Classifiers/Courts, /Classifiers/CaseCategories,
  /Classifiers/LitigationTypes, /Classifiers/DecisionTypes
  /Decision/DecisionDocuments       — decision search
  /Decision/DecisionDocumentText    — full decision text
  /Decision/DecisionDocumentPdf     — decision PDF
  /FinalDocument/FinalDecisionDocument — court-act verification (barcode + case no)
  /FinalDocument/FinalDocumentPdf   — court-act PDF

Endpoints (supremecourt.ge, GET + HTML):
  /ka/getCases                      — cassation search
  /ka/fullcase/{id}/{palata}        — full decision text
  /ka/download/{id}/{palata}        — download

Usage:
    from court_api import EcdCourtAPI, SupremeCourtAPI
    ecd = EcdCourtAPI()
    r = ecd.search_decisions(texts=["ალიმენტი"])
    sc = SupremeCourtAPI()
    r = sc.search_cases(palata=1, texts=["სამსახურიდან გათავისუფლება"])
    case = sc.get_case(75795, 1)
"""

import html as _html_lib
import http.client
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Optional

# ── Authority levels ──────────────────────────────────────────
AUTHORITY_GRAND_CHAMBER = 5
AUTHORITY_SUPREME = 4
AUTHORITY_APPEALS = 3
AUTHORITY_FIRST = 2


# ── Shared helpers ────────────────────────────────────────────

def _parse_csharp_date(value: str) -> str:
    """Convert C# '/Date(1588260918000)/' → 'YYYY-MM-DD' (UTC)."""
    if not value:
        return ""
    m = re.search(r"Date\((-?\d+)\)", value)
    if m:
        try:
            dt = datetime.fromtimestamp(int(m.group(1)) / 1000, tz=timezone.utc)
            return dt.strftime("%Y-%m-%d")
        except (ValueError, OSError, OverflowError):
            return value
    return value


_DATE_INPUT_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%d.%m.%Y", "%d-%m-%Y")
DATE_FORMATS_HELP = "YYYY-MM-DD, YYYY/MM/DD, DD/MM/YYYY, DD.MM.YYYY or DD-MM-YYYY"


def _parse_date_input(value) -> Optional[datetime]:
    """Parse a caller-supplied date in any of _DATE_INPUT_FORMATS.

    Returns None for an empty value; raises ValueError (with the accepted
    formats in the message) for anything else that does not parse.
    """
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    for fmt in _DATE_INPUT_FORMATS:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    raise ValueError(f"unrecognised date {s!r}; use {DATE_FORMATS_HELP}")


def _convert_date(value, out_fmt: str) -> str:
    """Caller date → site format ('' for empty). Raises ValueError if unparseable."""
    d = _parse_date_input(value)
    return d.strftime(out_fmt) if d else ""


_SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")


def _norm_article_key(article) -> str:
    """'151¹' / '151^1' / ' 151 ^ 1 ' → '151^1'; '361' → '361'.
    Raises ValueError for anything that is not <digits>[^<digits>]."""
    s = "".join(str(article).split())
    m = re.match(r"^(\d+)(?:\^(\d+)|([⁰¹²³⁴⁵⁶⁷⁸⁹]+))?$", s)
    if not m:
        raise ValueError(f"invalid article {article!r}: use '361', '151^1' or '151¹'")
    sup = m.group(2) or (m.group(3) or "").translate(_SUPERSCRIPTS)
    return m.group(1) + (f"^{sup}" if sup else "")


def _html_to_text(html_fragment: str) -> str:
    """Strip tags + unescape entities → clean plain-text lines.

    Script/style bodies are dropped before tag stripping: HUDOC's HTML export
    embeds a <style> block, and stripping only the tags used to leave CSS
    (".s800EAC49 { font-size:12pt } …") at the top of every ECHR decision.
    """
    text = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", html_fragment,
                  flags=re.S | re.I)
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = _html_lib.unescape(text)
    text = re.sub(r"<[^>]+>", "\n", text)
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
    return "\n".join(lines)


def _host_is_public(host: str) -> tuple:
    """(ok, reason) — resolve `host` and refuse private / loopback / link-local /
    reserved / multicast addresses (SSRF guard for "fetch this URL" tools)."""
    import ipaddress
    import socket
    if not host:
        return False, "no host"
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError as e:
        return False, f"cannot resolve host {host!r}: {e}"
    for info in infos:
        addr = info[4][0].split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            return False, f"unparseable address {addr!r}"
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified
                or (ip.version == 6 and ip.ipv4_mapped is not None
                    and not ip.ipv4_mapped.is_global)):
            return False, f"host {host!r} resolves to a non-public address ({addr})"
    return True, ""


def _check_public_url(url: str, allowed_hosts=None) -> str:
    """Validate a caller-supplied URL before fetching it. Returns "" when the URL
    is allowed, else a human-readable refusal reason.

    Rules: http/https only, no credentials in the URL, the host must resolve only
    to public addresses, and — when `allowed_hosts` is given — the host must equal
    one of them or be a subdomain of one ("supremecourt.ge" allows
    "www.supremecourt.ge" and "old.supremecourt.ge").
    """
    try:
        p = urllib.parse.urlsplit(str(url).strip())
    except ValueError as e:
        return f"invalid URL: {e}"
    if p.scheme not in ("http", "https"):
        return f"only http/https URLs are allowed (got {p.scheme or 'no scheme'!r})"
    if p.username or p.password:
        return "URLs with embedded credentials are not allowed"
    host = (p.hostname or "").lower().rstrip(".")
    if not host:
        return "URL has no host"
    if allowed_hosts:
        allowed = [h.lower() for h in allowed_hosts]
        if not any(host == h or host.endswith("." + h) for h in allowed):
            return f"host {host!r} is not allowed here (allowed: {', '.join(allowed)})"
    ok, reason = _host_is_public(host)
    return "" if ok else reason


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Redirect handler that re-applies _check_public_url to every hop."""

    def __init__(self, allowed_hosts=None):
        super().__init__()
        self.allowed_hosts = allowed_hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        reason = _check_public_url(newurl, self.allowed_hosts)
        if reason:
            raise urllib.error.HTTPError(newurl, code,
                                         f"redirect refused: {reason}", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _guarded_create_connection(address, timeout=None, source_address=None, *args, **kwargs):
    """socket.create_connection replacement that closes the DNS-rebinding gap:
    the host is resolved ONCE here, every resolved address is checked with the
    same rules as _host_is_public, and the socket connects to that checked IP
    (TLS still verifies the certificate against the original host name, which
    http.client passes as server_hostname). A second, different DNS answer
    between the check and the connect can therefore no longer reach a private
    address."""
    import ipaddress
    import socket
    host, port = address
    try:
        infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    except OSError as e:
        raise OSError(f"cannot resolve host {host!r}: {e}")
    last_err = None
    for family, socktype, proto, _canon, sockaddr in infos:
        addr = sockaddr[0].split("%", 1)[0]
        ip = ipaddress.ip_address(addr)
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified
                or (ip.version == 6 and ip.ipv4_mapped is not None
                    and not ip.ipv4_mapped.is_global)):
            raise OSError(f"refused: host {host!r} resolves to a non-public address ({addr})")
    for family, socktype, proto, _canon, sockaddr in infos:
        sock = socket.socket(family, socktype, proto)
        try:
            if timeout is not None and timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(sockaddr)
            return sock
        except OSError as e:
            last_err = e
            sock.close()
    raise last_err or OSError(f"cannot connect to {host!r}")


class _GuardedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # http.client sets this per instance in __init__, so override it here
        self._create_connection = _guarded_create_connection


class _GuardedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _guarded_create_connection


class _GuardedHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_GuardedHTTPConnection, req)


class _GuardedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_GuardedHTTPSConnection, req,
                            context=self._context)


def _safe_opener(allowed_hosts=None):
    """urllib opener for caller-supplied URLs: redirects are checked like the
    initial URL, and every connection goes to an address that was validated at
    connect time (no DNS-rebinding window between check and connect). Proxies
    from the environment are bypassed, so the checked address is the one
    actually contacted."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                       _GuardedHTTPHandler(), _GuardedHTTPSHandler(),
                                       _SafeRedirectHandler(allowed_hosts))


class _BaseAPI:
    """Shared HTTP plumbing: rate-limit, cookies, retries."""

    UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
          "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36")

    # Subclasses whose origin wants extra headers (e.g. HUDOC/Cloudflare matches
    # a browser UA against the Sec-CH-UA client hints) may override this. Default: none.
    EXTRA_HEADERS = {}

    # HTTP statuses that are deterministic for a subclass's origin (e.g. a 500 for
    # an unknown id): never retried. Default empty = the historical behaviour
    # (every error retried `retries` times).
    NO_RETRY_STATUSES = frozenset()

    # Set after every _request (new, optional diagnostics; None before the first call)
    last_status = None
    last_headers = None

    def __init__(self, rate_limit: float = 0.3):
        self.rate_limit = rate_limit
        self._cookies = {}
        self._last_request_time = 0.0

    def _wait_rate_limit(self):
        elapsed = time.time() - self._last_request_time
        if elapsed < self.rate_limit:
            time.sleep(self.rate_limit - elapsed)
        self._last_request_time = time.time()

    def _opener(self):
        """Optional urllib opener override (e.g. a proxy-routed one). None = direct urlopen."""
        return None

    def _request(self, url: str, method: str = "GET",
                 json_payload: Optional[dict] = None,
                 accept_json: bool = False, retries: int = 2) -> str:
        self._wait_rate_limit()

        headers = {
            "User-Agent": self.UA,
            "Accept": "application/json" if accept_json else "text/html,application/xhtml+xml",
            "Accept-Language": "ka,en;q=0.9",
        }
        headers.update(self.EXTRA_HEADERS)
        if accept_json:
            headers["X-Requested-With"] = "XMLHttpRequest"
        if self._cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())

        body = None
        if json_payload is not None:
            body = json.dumps(json_payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"

        for attempt in range(retries + 1):
            try:
                req = urllib.request.Request(url, data=body, headers=headers, method=method)
                opener = self._opener()
                stream = (opener.open(req, timeout=30) if opener is not None
                          else urllib.request.urlopen(req, timeout=30))
                with stream as resp:
                    self.last_status = getattr(resp, "status", None)
                    self.last_headers = dict(resp.headers.items())
                    for header in resp.headers.get_all("Set-Cookie") or []:
                        m = re.match(r"([^=]+)=([^;]+)", header.strip())
                        if m:
                            self._cookies[m.group(1)] = m.group(2)
                    return resp.read().decode("utf-8")
            except urllib.error.HTTPError as e:
                self.last_status = e.code
                self.last_headers = dict(e.headers.items()) if e.headers else {}
                if e.code in self.NO_RETRY_STATUSES or attempt >= retries:
                    return f"ERROR: {e}"
                time.sleep(1 * (attempt + 1))
                continue
            except Exception as e:
                self.last_status = None
                self.last_headers = None
                if attempt < retries:
                    time.sleep(1 * (attempt + 1))
                    continue
                return f"ERROR: {e}"

    def _get(self, path: str, params: Optional[dict] = None) -> str:
        url = f"{self.BASE}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        return self._request(url, method="GET")

    @staticmethod
    def _json(raw: str) -> dict:
        if raw.startswith("ERROR"):
            return {"error": raw}
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"error": "Invalid JSON", "raw": raw[:200]}


# ── ecd.court.ge ──────────────────────────────────────────────

class EcdCourtAPI(_BaseAPI):
    """Georgia's common courts case-production system (საქმისწარმოების სისტემა)."""

    BASE = "https://ecd.court.ge"

    # InstanceId → (authority_level, name)
    INSTANCES = {
        1: (AUTHORITY_FIRST, "პირველი ინსტანცია"),
        2: (AUTHORITY_APPEALS, "მეორე ინსტანცია"),
        3: (AUTHORITY_SUPREME, "მესამე ინსტანცია"),
    }

    # Unknown ids / wrong instance answer HTTP 500 deterministically, and Take > 50
    # does too — retrying only burns time (audit 2026-11-20: ~3 s of blind retries).
    NO_RETRY_STATUSES = frozenset({400, 404, 500})

    # Elasticsearch result window: skip + take beyond this silently returns
    # Total 0 / no items (measured: skip 9990 + take 20 → total 0).
    RESULT_WINDOW = 10000
    # The litigation-types classifier is cut server-side at exactly this many rows
    CLASSIFIER_CAP = 10000

    def _post_json(self, path: str, payload: dict) -> dict:
        url = f"{self.BASE}{path}"
        raw = self._request(url, method="POST", json_payload=payload, accept_json=True)
        return self._json(raw)

    # ── Input validation ──────────────────────────────────────

    @staticmethod
    def _id_param(value, name: str, allowed=None):
        """'' for empty; int for a numeric id (accepts int or digit string).
        Raises ValueError for anything else (the server silently ignores bad ids)."""
        if value in (None, ""):
            return ""
        s = str(value).strip()
        if not s.isdigit():
            raise ValueError(f"{name} must be a numeric id (got {value!r})")
        n = int(s)
        if allowed is not None and n not in allowed:
            raise ValueError(f"{name} must be one of {sorted(allowed)} (got {value!r})")
        return n

    @staticmethod
    def _court_code(value) -> str:
        """Court codes are 3-digit strings ('033'); '33' / 33 are zero-padded."""
        if value in (None, ""):
            return ""
        s = str(value).strip()
        if not s.isdigit() or len(s) > 3:
            raise ValueError(f"court_code must be the 3-digit CourtId from court_classifiers "
                             f"(e.g. '033'), got {value!r}")
        return s.zfill(3)

    # ── Classifiers ───────────────────────────────────────────

    def get_instances(self) -> dict:
        """Court instances: [{Id, Name, Fullname}, ...]."""
        return self._post_json("/Classifiers/Instances", {})

    def get_courts(self, instance_id=None) -> dict:
        try:
            inst = self._id_param(instance_id, "instance_id", {1, 2, 3})
        except ValueError as e:
            return {"error": str(e)}
        payload = {}
        if inst != "":
            payload["InstanceId"] = inst
        return self._post_json("/Classifiers/Courts", payload)

    def get_case_categories(self, instance_id=None, filter_text: str = "") -> dict:
        try:
            inst = self._id_param(instance_id, "instance_id", {1, 2, 3})
        except ValueError as e:
            return {"error": str(e)}
        payload = {"filterText": filter_text}
        if inst != "":
            payload["InstanceId"] = inst
        return self._post_json("/Classifiers/CaseCategories", payload)

    def get_litigation_types(self, instance_id=None, case_category_id=None,
                             filter_text: str = "", dedupe: bool = False,
                             limit: int = 0) -> dict:
        """
        POST /Classifiers/LitigationTypes.

        The server returns one row per instance (×3 duplicates) and cuts the list
        at exactly 10,000 rows when unfiltered. When the cap is hit the result gets
        "truncated": True + a "warning". dedupe=True keeps one row per
        LitigationTypeId (the id to pass to search_decisions); limit>0 caps rows.
        """
        try:
            inst = self._id_param(instance_id, "instance_id", {1, 2, 3})
            cat = self._id_param(case_category_id, "case_category_id")
        except ValueError as e:
            return {"error": str(e)}
        payload = {"filterText": filter_text}
        if inst != "":
            payload["InstanceId"] = inst
        if cat != "":
            payload["CaseCategoryId"] = cat
        res = self._post_json("/Classifiers/LitigationTypes", payload)
        rows = res.get("data") if isinstance(res, dict) else None
        if not isinstance(rows, list):
            return res
        if len(rows) >= self.CLASSIFIER_CAP:
            res["truncated"] = True
            res["warning"] = (f"The server cut this list at {self.CLASSIFIER_CAP} rows — "
                              "entries are missing. Filter by case_category_id, instance_id "
                              "and/or filter_text (e.g. the article number).")
        if dedupe:
            seen, out = set(), []
            for r in rows:
                key = r.get("LitigationTypeId")
                if key in seen:
                    continue
                seen.add(key)
                out.append(r)
            res["data"] = rows = out
        if limit and limit > 0 and len(rows) > limit:
            res["data"] = rows[:limit]
            res["limited_to"] = limit
            res["rows_before_limit"] = len(rows)
        return res

    def get_decision_types(self, instance_id=None, filter_text: str = "") -> dict:
        try:
            inst = self._id_param(instance_id, "instance_id", {1, 2, 3})
        except ValueError as e:
            return {"error": str(e)}
        payload = {"filterText": filter_text}
        if inst != "":
            payload["InstanceId"] = inst
        return self._post_json("/Classifiers/DecisionTypes", payload)

    # ── Decision search ───────────────────────────────────────

    @staticmethod
    def _authority(instance_id) -> int:
        return EcdCourtAPI.INSTANCES.get(instance_id, (0, ""))[0]

    def _normalize_item(self, item: dict) -> dict:
        instance_id = item.get("InstanceId")
        return {
            "id": item.get("DecisionDocumentId"),
            "instance_id": instance_id,
            "instance": item.get("InstanceName"),
            "authority_level": self._authority(instance_id),
            "case_number": item.get("CaseNo"),
            "court": item.get("CourtName"),
            "case_category": item.get("CaseCategoryName"),
            "decision_type": item.get("TypeName"),
            "litigation_type": item.get("LitigationTypeName"),
            "date": _parse_csharp_date(item.get("DecisionDate") or ""),
            "barcode": item.get("Barcode"),
            "pdf_url": f"{self.BASE}/Decision/DecisionDocumentPdf?InstanceId={instance_id}&DecisionDocumentId={item.get('DecisionDocumentId')}",
        }

    # ── Full-text semantics (measured live 2026-10-29) ─────────
    #
    # The DB only holds decisions dated 2018-01-01 … 2020-04-30 (44,489 docs);
    # nothing newer or older is searchable here — use supremecourt.ge for that.
    #
    # Each entry of Texts is matched like this, and all entries are ANDed:
    #   * ONE word  → substring inside a word: "ალიმენტ" 1363, "ლიმენტ" 1375,
    #                 "ალიმენტი" 1312. '*', '?' are ignored ("ალიმენტ*" 1363).
    #                 A hyphen kills it: "361-ე" → 0 (words are split on '-'),
    #                 while the phrase "361 ე" → 5151.
    #   * SEVERAL words → exact phrase of WHOLE words, adjacent, in order:
    #                 "361-ე მუხლის" 4361 but "361-ე მუხლ" 3 (stem ≠ word),
    #                 "ალიმენტი ბავშვი" 0. No wildcards, no OR/|/quotes syntax.
    #   * Texts=[a, b] → a AND b anywhere in the decision
    #                 (["ალიმენტი", "ბავშვი"] 987).
    # Results come back newest first; Take > 50 → HTTP 500.
    # So: stems only work as single words; in phrases every case form
    # (მუხლის / მუხლით / მუხლი …) is a separate query — OR them via search_any().

    MAX_TAKE = 50

    # Case endings of a consonant-final noun stem, most frequent first
    # (hit counts for "სამოქალაქო საპროცესო კოდექსის 102-ე მუხლ…": ის 6893,
    #  ით 507, ზე 327, ი 279, ში 40, ს 33, ისა 24, იდან 22, მა 16, ების 9).
    STEM_ENDINGS = ("ის", "ით", "ი", "ზე", "ს", "ში", "იდან", "ისა", "მა", "ების", "ებით", "ები")
    ARTICLE_ENDINGS = STEM_ENDINGS[:8]

    @staticmethod
    def _clean_text(text: str) -> str:
        """Normalize one Texts entry to what the server can match: collapse
        whitespace, drop wildcard chars; a single hyphenated word ("361-ე",
        "მე-2") becomes the phrase "361 ე" (the index splits words on '-')."""
        text = " ".join(str(text).replace("%", " ").split())
        if " " not in text:
            text = text.strip("*?")
            if "-" in text:
                text = " ".join(p for p in text.replace("*", "").split("-") if p)
        return text

    @classmethod
    def expand_forms(cls, text: str, endings: Optional[tuple] = None,
                     max_forms: int = 24) -> list:
        """
        Expand a phrase whose words end in '*' into concrete word forms.

        Multi-word texts only match whole words, so "361-ე მუხლ*" must become
        ["361-ე მუხლის", "361-ე მუხლით", "361-ე მუხლი", …]. Single words are
        substring-matched server-side and are returned as-is (minus '*').
        Several starred words expand to their product, capped at max_forms.
        """
        words = " ".join(str(text).split()).split(" ")
        if len(words) < 2 or not any(w.endswith("*") and len(w) > 1 for w in words):
            return [cls._clean_text(text)] if text and text.strip() else []
        endings = endings or cls.STEM_ENDINGS
        forms = [""]
        for w in words:
            alts = [w[:-1] + e for e in endings] if w.endswith("*") and len(w) > 1 else [w]
            forms = [f"{f} {a}".strip() for f in forms for a in alts][:max_forms]
        return forms

    @staticmethod
    def _article_ordinal(article: str) -> str:
        """Georgian ordinal citation form: "361-ე", "მე-20", "პირველი", "151¹"."""
        number, _, sup = _norm_article_key(article).partition("^")
        if sup:
            return number + sup.translate(str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹"))
        n = int(number)
        if n == 1:
            return "პირველი"
        if n <= 20 or n % 20 == 0:
            return f"მე-{n}"
        return f"{n}-ე"

    def search_decisions(self, case_no: str = "", date_from: Optional[str] = None,
                         date_to: Optional[str] = None, instance_id=None,
                         court_code=None, case_category_id=None,
                         litigation_type_id=None, type_id=None,
                         texts: Optional[list] = None,
                         skip: int = 0, take: int = 20,
                         expand: bool = True) -> dict:
        """
        POST /Decision/DecisionDocuments — full decision search.

        Coverage: decisions dated 2018-01-01 … 2020-04-30 only (~44.5k).

        Args:
            case_no: the FULL case number exactly as shown in a result's
                case_number (ecd numbers are 18 digits); partial numbers do NOT
                match (the server compares the whole number)
            date_from / date_to: decision date range — 'YYYY-MM-DD' (also
                DD/MM/YYYY, DD.MM.YYYY, YYYY/MM/DD accepted and converted); a bad
                date is an error, never silently ignored
            instance_id: 1=first, 2=appeals, 3=supreme (int or digit string)
            court_code: 3-digit CourtId from get_courts() ('033'; '33' is padded)
            case_category_id: from get_case_categories() (1=criminal, 2=civil, 3=admin)
            litigation_type_id: ONE numeric LitigationTypeId from
                get_litigation_types() (not the compound "Id" like "1-469-1") —
                for criminal cases a Criminal Code article/part/subparagraph
                ("177 2 ა"); civil cases use dispute categories. In the data only
                first-instance criminal decisions carry these codes reliably.
            type_id: decision type from get_decision_types()
            texts: full-text terms, ANDed. One word = substring match ("ალიმენტ");
                several words = exact phrase of whole words ("361-ე მუხლის", NOT
                "361-ე მუხლ"). End a word with '*' to search all its case forms
                ("სამოქალაქო კოდექსის 361-ე მუხლ*") — this runs one query per form
                and merges them (see search_any).
            skip / take: pagination (take ≤ 50 — the server 500s above that);
                skip + take must stay ≤ 10,000 (the search index's result window —
                beyond it the server silently answers "0 results", so we refuse)
            expand: expand '*' stems in phrases (default True)

        Returns:
            {"total": int, "items": [...], "has_more": bool}
            (+ "variants"/"total_exact" when expanded) or {"error": ...}
        """
        if isinstance(texts, str):
            texts = [texts]
        texts = [t for t in (texts or []) if t and str(t).strip()]
        try:
            skip = max(0, int(skip or 0))
            take = max(1, min(int(take or 20), self.MAX_TAKE))
            instance_id = self._id_param(instance_id, "instance_id", {1, 2, 3})
            case_category_id = self._id_param(case_category_id, "case_category_id")
            litigation_type_id = self._id_param(litigation_type_id, "litigation_type_id")
            type_id = self._id_param(type_id, "type_id")
            court_code = self._court_code(court_code)
            date_from = _convert_date(date_from, "%Y-%m-%d") or None
            date_to = _convert_date(date_to, "%Y-%m-%d") or None
        except (ValueError, TypeError) as e:
            return {"error": str(e)}
        if date_from and date_to and date_from > date_to:
            return {"error": f"date_from {date_from} is after date_to {date_to}"}
        if skip + take > self.RESULT_WINDOW:
            return {"error": f"skip + take = {skip + take} exceeds the server's result window "
                             f"of {self.RESULT_WINDOW}; results past it cannot be retrieved "
                             "(the server would silently report 0). Narrow the search with "
                             "date_from/date_to, court_code or instance_id instead of paging deeper.",
                    "result_window": self.RESULT_WINDOW}
        case_no = " ".join(str(case_no or "").split())
        if expand and any(len(self.expand_forms(t)) > 1 for t in texts):
            # AND of ORs → product of alternatives, one server query each
            combos = [[]]
            for t in texts:
                combos = [c + [f] for c in combos for f in self.expand_forms(t)][:24]
            common = dict(case_no=case_no, date_from=date_from, date_to=date_to,
                          instance_id=instance_id, court_code=court_code,
                          case_category_id=case_category_id,
                          litigation_type_id=litigation_type_id, type_id=type_id)
            return self.search_any([dict(common, texts=c) for c in combos], skip=skip, take=take)
        texts = [c for c in (self._clean_text(t) for t in texts) if c]
        payload = {
            "CaseNo": case_no,
            "DecisionDateFrom": date_from,
            "DecisionDateTo": date_to,
            "InstanceId": instance_id,
            "CourtCode": court_code,
            "CaseCategoryId": case_category_id,
            "LitigationTypeId": litigation_type_id,
            "TypeId": type_id,
            "Texts": texts,
            "Skip": skip,
            "Take": take,
        }
        res = self._post_json("/Decision/DecisionDocuments", payload)
        if "error" in res:
            return res
        if not res.get("success"):
            return {"error": "Server error", "raw": res}
        data = res.get("data") or {}
        items = [self._normalize_item(i) for i in (data.get("Items") or [])]
        total = data.get("Total", len(items))
        out = {"total": total, "items": items,
               "has_more": skip + len(items) < (total or 0)}
        if total and total > self.RESULT_WINDOW:
            out["note"] = (f"Only the first {self.RESULT_WINDOW} of {total} results can be "
                           "paged through; narrow the search to see the rest.")
        return out

    # ── OR-search / article search ────────────────────────────

    def search_any(self, variants: list, skip: int = 0, take: int = 20,
                   exact_total: bool = False, max_scan: int = 2000) -> dict:
        """
        OR-merge several searches (the server itself only ANDs).

        Each variant is a dict of search_decisions() kwargs (texts, litigation_type_id,
        filters …) — or a plain list of texts / a single text string. Every variant is
        queried for its newest skip+take hits (pages of 50), results are de-duplicated
        and re-sorted newest first, so skip/take paginate the union.

        Args:
            variants: [{"texts": [...], "instance_id": 1, ...}, ["a b"], "c", ...]
            skip / take: pagination over the merged result
            exact_total: also page through every variant (≤ max_scan hits each) to
                count the union exactly — slow for broad queries (one request / 50 hits)

        Returns:
            {"total": int, "total_exact": bool, "total_max": int,
             "variants": [{"texts", "litigation_type_id", "total"}],
             "items": [... each with "matched": [variant indexes]]}
            total is exact when total_exact, else a lower bound (largest variant);
            total_max is the sum of variant totals (upper bound).
        """
        merged, report, totals, complete = {}, [], [], True
        skip, take = max(0, int(skip or 0)), max(1, int(take or 20))
        need = skip + take
        if need > self.RESULT_WINDOW:
            return {"error": f"skip + take = {need} exceeds the server's result window of "
                             f"{self.RESULT_WINDOW}; narrow the search instead of paging deeper.",
                    "result_window": self.RESULT_WINDOW}
        for idx, v in enumerate(variants):
            if isinstance(v, str):
                v = {"texts": [v]}
            elif isinstance(v, (list, tuple)):
                v = {"texts": list(v)}
            v = dict(v, expand=False)
            v.pop("skip", None); v.pop("take", None)
            fetched, total, pos = 0, None, 0
            limit = min(max_scan if exact_total else need, self.RESULT_WINDOW)
            while total is None or pos < min(total, limit):
                res = self.search_decisions(skip=pos, take=min(self.MAX_TAKE,
                                                                self.RESULT_WINDOW - pos), **v)
                if "error" in res:
                    return {"error": res["error"], "variant": v}
                total = res.get("total", 0)
                for item in res.get("items", []):
                    key = (item.get("instance_id"), item.get("id"))
                    if key in merged:
                        merged[key]["matched"].append(idx)
                    else:
                        merged[key] = dict(item, matched=[idx])
                    fetched += 1
                if not res.get("items"):
                    break
                pos += self.MAX_TAKE
            totals.append(total or 0)
            complete = complete and fetched >= (total or 0)
            report.append({"texts": v.get("texts"), "litigation_type_id": v.get("litigation_type_id"),
                           "total": total or 0})
        items = sorted(merged.values(), key=lambda i: (i.get("date") or "", i.get("id") or 0),
                       reverse=True)
        return {"total": len(merged) if complete else max(totals, default=0),
                "total_exact": complete, "total_max": sum(totals),
                "variants": report, "items": items[skip:skip + take]}

    # Criminal Code ("177 2 ა", "18 -  177 3 ", "189 (1) 4") and Administrative
    # Offences Code ("165(7)-2", "119-1-ა") litigation-type names
    _LT_CRIMINAL = re.compile(r"^(?:(18|19|25)\s*-\s*)?(\d+)\s*(?:\((\d+)\))?\s*(\d+)?\s*([ა-ჰ])?$")
    _LT_ADMIN = re.compile(r"^(\d+)(?:\((\d+)\))?(?:-(\d+))?(?:-([ა-ჰ]))?$")

    def litigation_types_for_article(self, article: str, part=None, subparagraph: str = "",
                                     case_category_id: int = 1,
                                     include_inchoate: bool = False) -> list:
        """
        Litigation-type ids that encode a code article — the precise, classifier-
        based article filter (no full-text guessing).

        Only criminal (case_category_id=1 → Criminal Code: "177 2 ა" = art. 177
        part 2 subpar. ა; "18 - 177" / "19 - 177" / "25 - 177" = preparation /
        attempt / complicity) and administrative (3 → Administrative Offences Code:
        "165(7)-2" = art. 165⁷ part 2) cases are classified by article. Civil
        cases (2) use dispute categories instead — use texts there.

        Args:
            article: "177" or "189^1" (superscript)
            part / subparagraph: narrow to one part ("2") / subparagraph ("ა")
            include_inchoate: also include art. 18/19/25 combinations (criminal)

        Returns:
            [{"id": int, "name": str}] — the LitigationTypeId values (the
            classifier lists each one once per instance; ids are deduplicated).
            Raises ValueError for an invalid article key.
        """
        number, _, sup = _norm_article_key(article).partition("^")
        res = self.get_litigation_types(case_category_id=case_category_id, filter_text=number)
        if "error" in res:
            return []
        pattern = self._LT_CRIMINAL if int(case_category_id) == 1 else self._LT_ADMIN
        found = {}
        for lt in res.get("data") or []:
            name = " ".join((lt.get("Name") or "").split())
            m = pattern.match(name)
            if not m:
                continue
            if pattern is self._LT_CRIMINAL:
                inchoate, art, art_sup, art_part, letter = m.groups()
                if inchoate and not include_inchoate:
                    continue
            else:
                art, art_sup, art_part, letter = m.groups()
            if art != number or (art_sup or "") != sup:
                continue
            if part not in (None, "") and art_part != str(part):
                continue
            if subparagraph and letter != subparagraph:
                continue
            found[lt["LitigationTypeId"]] = name
        return [{"id": k, "name": v} for k, v in sorted(found.items())]

    def search_article(self, article: str, law: str = "", mode: str = "auto",
                       part=None, instance_id=None, case_category_id=None,
                       date_from: Optional[str] = None, date_to: Optional[str] = None,
                       skip: int = 0, take: int = 20, all_forms: bool = False) -> dict:
        """
        Decisions citing one article of a law — OR-merges the citation's case forms.

        Args:
            article: article key, "361" or "151^1"
            law: the law's name in the GENITIVE as decisions write it, e.g.
                "სამოქალაქო კოდექსის", "სისხლის სამართლის კოდექსის",
                "„საჯარო სამსახურის შესახებ“ საქართველოს კანონის". Empty = any law.
            mode:
                "phrase"     — "<law> 361-ე მუხლის|მუხლით|მუხლი|…" as exact phrases
                               (precise: the article is cited next to the law name)
                "cooccur"    — [law] AND "361-ე მუხლის|…" anywhere (higher recall,
                               catches "ამავე კოდექსის 361-ე მუხლის"; may pick up the
                               same article number of another law in the decision)
                "classifier" — litigation-type ids (Criminal Code / Administrative
                               Offences Code only; exact, independent of wording)
                "auto"       — phrase, plus classifier when law is the Criminal Code
                               or the Administrative Offences Code
            part: with classifier modes, restrict to one part of the article
            all_forms: try all 12 case endings instead of the 8 frequent ones
            instance_id / case_category_id / date_from / date_to: extra filters
            skip / take: pagination over the merged result

        Returns:
            search_any() result + "search_mode", "phrase", "litigation_types".
            Coverage: 2018-01 … 2020-04 only.
        """
        try:
            article = _norm_article_key(article)
        except ValueError as e:
            return {"error": str(e)}
        ordinal = self._article_ordinal(article)
        law = " ".join((law or "").split())
        endings = self.STEM_ENDINGS if all_forms else self.ARTICLE_ENDINGS
        forms = [f"{ordinal} მუხლ{e}" for e in endings]
        common = dict(instance_id=instance_id, case_category_id=case_category_id,
                      date_from=date_from, date_to=date_to)

        lt_category = None
        if "სისხლის სამართლის კოდექს" in law and "საპროცესო" not in law:
            lt_category = 1
        elif "სამართალდარღვევათა კოდექს" in law:
            lt_category = 3
        if mode == "auto":
            mode = "phrase+classifier" if lt_category else "phrase"

        variants, litigation_types = [], []
        if "phrase" in mode:
            variants += [dict(common, texts=[f"{law} {f}".strip()]) for f in forms]
        elif mode == "cooccur":
            variants += [dict(common, texts=([law, f] if law else [f])) for f in forms]
        if "classifier" in mode:
            if not lt_category:
                return {"error": "classifier mode needs law = Criminal Code or "
                                 "Administrative Offences Code (genitive form)"}
            litigation_types = self.litigation_types_for_article(
                article, part=part, case_category_id=lt_category)
            variants += [dict(common, litigation_type_id=lt["id"]) for lt in litigation_types]
        if mode == "classifier" and not litigation_types:
            return {"error": f"no Criminal Code / Administrative Offences Code classifier "
                             f"entry for article {article}"
                             + (f" part {part}" if part not in (None, "") else "")
                             + " — use mode='phrase' or 'cooccur'",
                    "search_mode": mode}
        if not variants:
            return {"error": f"Unknown mode '{mode}' — use auto, phrase, cooccur or classifier"}
        res = self.search_any(variants, skip=skip, take=take)
        if "error" not in res:
            res.update(search_mode=mode, phrase=f"{law} {ordinal} მუხლ…".strip(),
                       litigation_types=litigation_types,
                       coverage="ecd.court.ge holds decisions dated 2018-01-01 … 2020-04-30 only")
            if "classifier" in mode:
                # The classifier only finds decisions that carry a litigation-type
                # code: measured 2026-11-20, appeals/supreme criminal decisions
                # carry none (0/50 sampled) and administrative-offence decisions
                # never use the article codes (0/40 ids had decisions). So a
                # classifier union is never a complete count.
                res["total_exact"] = False
                res["warning"] = ("Classifier codes are recorded almost only on first-instance "
                                  "criminal decisions (appeals / Supreme Court criminal decisions "
                                  "and administrative-offence cases carry none), so classifier "
                                  "hits are a LOWER BOUND. Combine with phrase/cooccur (mode "
                                  "'auto' does) and do not report the count as complete.")
        return res

    def get_decision_text(self, decision_document_id: int, instance_id: int) -> dict:
        """
        POST /Decision/DecisionDocumentText — full decision text.

        Returns:
            {"text": str, "id": int, "instance_id": int}
        """
        try:
            instance_id = self._id_param(instance_id, "instance_id", {1, 2, 3})
            decision_document_id = self._id_param(decision_document_id, "decision_document_id")
        except ValueError as e:
            return {"error": str(e)}
        if instance_id == "" or decision_document_id == "":
            return {"error": "both decision_document_id and instance_id are required"}
        payload = {"InstanceId": instance_id, "DecisionDocumentId": decision_document_id}
        res = self._post_json("/Decision/DecisionDocumentText", payload)
        if "error" in res:
            if "HTTP Error 500" in str(res["error"]) or "HTTP Error 404" in str(res["error"]):
                return {"error": f"decision {decision_document_id} not found at instance "
                                 f"{instance_id} — check that instance_id is the one the search "
                                 "result gave (ids are per instance)",
                        "not_found": True, "id": decision_document_id,
                        "instance_id": instance_id}
            return res
        if not res.get("success"):
            return {"error": "Server error", "raw": res}
        data = res.get("data") or {}
        raw_data = data.get("RawData")
        text = _html_to_text(raw_data) if raw_data else ""
        if not text.strip():
            return {"error": f"decision {decision_document_id} (instance {instance_id}) has no "
                             "text on the server", "not_found": True,
                    "id": decision_document_id, "instance_id": instance_id,
                    "pdf_url": self.decision_pdf_url(decision_document_id, instance_id)}
        return {
            "id": decision_document_id,
            "instance_id": instance_id,
            "text": text,
            "pdf_url": f"{self.BASE}/Decision/DecisionDocumentPdf?InstanceId={instance_id}&DecisionDocumentId={decision_document_id}",
        }

    def get_decision(self, decision_document_id: int, instance_id: int) -> dict:
        """Alias for get_decision_text — full decision content."""
        return self.get_decision_text(decision_document_id, instance_id)

    def decision_pdf_url(self, decision_document_id: int, instance_id: int) -> str:
        return f"{self.BASE}/Decision/DecisionDocumentPdf?InstanceId={instance_id}&DecisionDocumentId={decision_document_id}"

    # ── Court acts (სასამართლო აქტები) ────────────────────────

    def verify_act(self, barcode: str, case_no: str) -> dict:
        """
        POST /FinalDocument/FinalDecisionDocument — verify a court act.

        Requires BOTH the document barcode (შტრიხკოდი) and case number.

        Returns:
            {"verified": True, "document_name": str, "pdf_url": str, ...}
            {"verified": False, "error": ..., "pdf_url": None}  — the server found
                no act for this pair (it answers success:true, data:null)
            {"error": ...}  — the check itself failed (network / server)
        """
        barcode = "".join(str(barcode or "").split())
        case_no = " ".join(str(case_no or "").split())
        if not barcode or not case_no:
            return {"verified": False, "pdf_url": None,
                    "error": "both barcode (შტრიხკოდი) and case_no are required"}
        payload = {"BarcodeText": barcode, "CaseNo": case_no}
        res = self._post_json("/FinalDocument/FinalDecisionDocument", payload)
        if "error" in res:
            return res
        if not res.get("success"):
            return {"error": "Server error", "raw": res}
        data = res.get("data")
        if not isinstance(data, dict) or not data:
            return {"verified": False, "barcode": barcode, "case_no": case_no,
                    "pdf_url": None,
                    "error": "No court act matches this barcode + case number. The act could "
                             "not be verified — check both values exactly as printed on the "
                             "document (the document may be forged, mistyped, or from a "
                             "system ecd does not cover)."}
        return {
            "verified": True,
            "barcode": barcode,
            "case_no": case_no,
            "document_name": data.get("DocumentName"),
            "pdf_url": self.act_pdf_url(barcode, case_no),
        }

    def act_pdf_url(self, barcode: str, case_no: str) -> str:
        return (f"{self.BASE}/FinalDocument/FinalDocumentPdf"
                f"?BarcodeText={urllib.parse.quote(barcode)}"
                f"&CaseNo={urllib.parse.quote(case_no)}")


# ── supremecourt.ge ───────────────────────────────────────────

class SupremeCourtAPI(_BaseAPI):
    """Georgia's Supreme Court — cassation decisions."""

    BASE = "https://www.supremecourt.ge"

    PALATA = {
        0: "ადმინისტრაციული",
        1: "სამოქალაქო",
        2: "სისხლის",
    }

    # 'shedegi' (result) codes — hardcoded from the search form
    RESULT_CODES = {
        "1": "დატოვებულია განუხილველად", "2": "დატოვებულია უცვლელად",
        "16": "შეწყდა", "17": "გაუქმდა და შეწყდა",
        "18": "გაუქმდა და დაუბრუნდა სასამართლოს",
        "19": "გაუქმდა და მიღებულია ახალი გადაწყვეტილება",
        "20": "დაუშვებლად იქნა ცნობილი",
        "21": "გაუქმდა და დაუბრუნდა ხელახლა განსახილველად",
        "22": "დამთავრდა მორიგებით", "23": "დაუბრუნდა ადმინისტრაციულ ორგანოს",
        "30": "გადაეცა სამოქალაქო პალატას",
        "31": "განსჯადობით გადაეცა საქალაქო (რაიონულ) სასამართლოს",
        "32": "საკასაციო საჩივარი ცნობილია დაუშვებლად",
        "33": "დატოვებულია უცვლელად", "34": "შეიცვალა კვალიფიკაცია",
        "35": "შეიცვალა სასჯელი", "36": "შეიცვალა კვალიფიკაცია და სასჯელი",
        "37": "შეიცვალა კვალიფიკაცია დამძიმებისაკენ",
        "38": "შეიცვალა სასჯელი დამძიმებისაკენ",
        "39": "შეიცვალა კვალიფიკაცია და სასჯელი დამძიმებისაკენ",
        "40": "შეიცვალა კვალიფიკაცია სიმსუბუქისკენ და სასჯელი დამძიმდა",
        "41": "შეიცვალა კვალიფიკაცია სიმძიმისკენ და სასჯელი შემსუბუქდა",
        "42": "გაუქმდა გამამტყუნებელი განაჩენი და გამოტანილი იქნა გამამართლებელი",
        "43": "გაუქმდა გამამართლებელი განაჩენი და გამოტანილ იქნა გამამტყუნებელი",
        "44": "განაჩენი გაუქმდა და საქმე შეწყდა",
        "45": "განაჩენი გაუქმდა და საქმე შეწყდა წარმოებით",
        "46": "განაჩენი გაუქმდა და საქმე გადაეცა სასამართლოს ხელახლა განსახილველად",
        "47": "გაუქმდა განაჩენი სამოქალაქო ნაწილში და საქმე ამ ნაწილში ხელახლა განსახილველად გადაეცა სასამართლოს",
        "48": "განაჩენი შეიცვალა სამოქალაქო ნაწილში",
        "49": "შესაბამისობაში მოვიდა ახალ კოდექსთან",
        "50": "ამნისტიის საფუძველზე შეიცვალა სასჯელი",
        "51": "ამნისტიის საფუძველზე განთავისუფლდა",
        "52": "შეწყდა სისხლის სამართლებრივი დევნა შეწყალების გამო",
        "53": "შეწყალების საფუძველზე შეიცვალა სასჯელი",
        "54": "გაუქმდა სააპელაციო სასამართლოს განაჩენი",
        "55": "განაჩენი გაუქმდა და საქმე დაუბრუნდა დამატებით გამოძიებას",
        "56": "საქმე დაუბრუნდა განუხილველად საჩივრის უკან გათხოვის გამო",
        "57": "საკასაციო საჩივარი დატოვებულია განუხილველად ხარვეზის შეუვსებლობის გამო",
        "58": "საკასაციო საჩივარი დატოვებულია განუხილველად კასატორის გამოუცხადებლობის გამო",
        "59": "საქმე დაბრუნდა როგორც არასწორად შემოსული",
        "60": "განჩინება შეიცვალა", "61": "დაკმაყოფილდა", "62": "არ დაკმაყოფილდა",
        "63": "დასაშვებად იქნა მიჩნეული", "64": "ნაწილობრივ დაკმაყოფილდა",
        "65": "უარი ეთქვა", "66": "საჩივარი არ დაკმაყოფილდა",
        "67": "საჩივარი დაკმაყოფილდა",
        "68": "სასჯელის აღსრულება გადაივადა გამოჯანმრთელებამდე",
        "69": "შეიცვალა სასჯელი შემსუბუქებისკენ",
    }

    # 'sSaxe' (appeal type) codes
    APPEAL_TYPE_CODES = {
        "1": "საკასაციო საჩივარი", "2": "კერძო საჩივარი",
        "3": "ახალად აღმოჩენილი გარემოებები", "7": "განმარტება",
        "8": "ბათილად ცნობა", "9": "განსჯადობა", "10": "უზრუნველყოფა",
        "11": "შუამდგომლობა", "12": "საზედამხედველო", "13": "განცხადება",
        "14": "დადგენილება", "15": "შუამდგომლობა", "16": "საზედამხედველო",
    }

    # ── HTTP layer: the site's rate limit and bot ban ─────────
    #
    # supremecourt.ge allows 10 requests / minute on its /ka/* routes
    # (x-ratelimit-limit: 10, then 429 + Retry-After) and answers
    # 403 "Blocked for bot activity" to clients that keep going (measured
    # 2026-11-20: the audit's ~0.3 s-spaced traffic got this IP banned on
    # /ka/cases, /ka/getCases, /ka/fullcase). So, for EVERY instance in the
    # process (state is class-level, shared by all instances):
    #   * /ka/* requests are serialised and spaced ≥ PACE_SECONDS (≈8.5/min);
    #   * 429 → honour Retry-After (wait once if ≤ MAX_WAIT_SECONDS, else error);
    #   * x-ratelimit-remaining: 0 → hold further requests for a minute;
    #   * 403 "Blocked for bot activity" → structured error + local back-off,
    #     no retries; 4xx/5xx are never retried (they are deterministic);
    #   * successful bodies are cached in-process (CACHE_TTL, CACHE_MAX).
    # We never try to get around a block (no UA rotation, proxies, header tricks).

    PACE_SECONDS = 7.0
    OTHER_PACE_SECONDS = 1.0
    MAX_WAIT_SECONDS = 20.0
    BAN_BACKOFF_SECONDS = 900.0
    CACHE_TTL = 3600.0
    CACHE_MAX = 256
    PAGE_SIZE = 30

    _net_lock = threading.Lock()
    _last_paced = 0.0
    _last_other = 0.0
    _hold_until = 0.0
    _hold_reason = ""
    _hold_code = ""
    _cache = OrderedDict()
    _seen_pages = OrderedDict()     # query key → {page: [ids]}

    def __init__(self, rate_limit: float = 0.3):
        super().__init__(rate_limit=rate_limit)

    @classmethod
    def _reset_state(cls):
        """Forget pacing / holds / cache (tests)."""
        with cls._net_lock:
            cls._last_paced = cls._last_other = cls._hold_until = 0.0
            cls._hold_reason = cls._hold_code = ""
            cls._cache.clear()
            cls._seen_pages.clear()

    def _err(self, code: str, message: str, url: str = "", **extra) -> dict:
        out = {"error": message, "error_code": code, "source": "supremecourt.ge"}
        if url:
            out["url"] = url
        out.update(extra)
        return out

    def _cache_get(self, key):
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < self.CACHE_TTL:
            self._cache.move_to_end(key)
            return hit[1]
        if hit:
            self._cache.pop(key, None)
        return None

    def _cache_put(self, key, body: str):
        cls = type(self)
        cls._cache[key] = (time.time(), body)
        cls._cache.move_to_end(key)
        while len(cls._cache) > self.CACHE_MAX:
            cls._cache.popitem(last=False)

    def _http_once(self, url: str, method: str, form: Optional[dict], ajax: bool):
        """One HTTP exchange → (status, headers, body). status 0 = network error."""
        headers = {"User-Agent": self.UA,
                   "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
                   "Accept-Language": "ka,en;q=0.9"}
        if ajax:
            headers["X-Requested-With"] = "XMLHttpRequest"
        if self._cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        data = None
        if form is not None:
            data = urllib.parse.urlencode(form).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                status, hdrs = resp.status, resp.headers
                body = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            status, hdrs = e.code, e.headers
            try:
                body = e.read().decode("utf-8", "replace")
            except Exception:
                body = ""
        except Exception as e:  # network / timeout
            return 0, {}, str(e)
        for h in (hdrs.get_all("Set-Cookie") if hdrs else None) or []:
            m = re.match(r"([^=]+)=([^;]+)", h.strip())
            if m:
                self._cookies[m.group(1)] = m.group(2)
        self.last_status = status
        self.last_headers = dict(hdrs.items()) if hdrs else {}
        return status, (dict((k.lower(), v) for k, v in hdrs.items()) if hdrs else {}), body

    def _fetch(self, path: str, params: Optional[dict] = None, method: str = "GET",
               form: Optional[dict] = None, use_cache: bool = True, ajax: bool = False):
        """Paced, cached request → (body, None) or (None, error dict)."""
        url = f"{self.BASE}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        key = (method, url, urllib.parse.urlencode(sorted((form or {}).items())))
        if use_cache:
            cached = self._cache_get(key)
            if cached is not None:
                return cached, None
        paced = path.startswith("/ka/")
        cls = type(self)
        rate_retry_done = net_retry_done = False
        with cls._net_lock:
            while True:
                now = time.time()
                # holds come from the /ka/* limiter; static pages (Grand Chamber,
                # PDFs) stayed reachable during the 2026-11-20 ban
                if paced and now < cls._hold_until:
                    wait = cls._hold_until - now
                    if wait > self.MAX_WAIT_SECONDS:
                        return None, self._err(
                            cls._hold_code or "rate_limited",
                            f"{cls._hold_reason} — wait about {int(wait) + 1} s before "
                            "querying supremecourt.ge again.",
                            url, retry_after_seconds=int(wait) + 1)
                    time.sleep(wait)
                gap = self.PACE_SECONDS if paced else self.OTHER_PACE_SECONDS
                last = cls._last_paced if paced else cls._last_other
                wait = last + gap - time.time()
                if wait > 0:
                    time.sleep(wait)
                status, hdrs, body = self._http_once(url, method, form, ajax)
                if paced:
                    cls._last_paced = time.time()
                else:
                    cls._last_other = time.time()
                if status == 0:
                    if not net_retry_done:
                        net_retry_done = True
                        time.sleep(2)
                        continue
                    return None, self._err("network_error",
                                           f"supremecourt.ge unreachable: {body}", url,
                                           retryable=True)
                remaining = hdrs.get("x-ratelimit-remaining")
                if status == 429:
                    try:
                        retry_after = max(1, int(float(hdrs.get("retry-after", "60"))))
                    except ValueError:
                        retry_after = 60
                    cls._hold_until = time.time() + retry_after
                    cls._hold_reason = "supremecourt.ge rate limit reached (10 requests/minute)"
                    cls._hold_code = "rate_limited"
                    if retry_after <= self.MAX_WAIT_SECONDS and not rate_retry_done:
                        rate_retry_done = True
                        continue            # loop sleeps until the hold ends
                    return None, self._err(
                        "rate_limited",
                        f"supremecourt.ge rate limit reached (10 requests/minute) — wait "
                        f"{retry_after} s and retry.", url, retry_after_seconds=retry_after,
                        retryable=True)
                if status == 403 and "blocked for bot activity" in body.lower():
                    cls._hold_until = time.time() + self.BAN_BACKOFF_SECONDS
                    cls._hold_reason = ("supremecourt.ge has blocked this server's IP address "
                                        "for bot activity (HTTP 403)")
                    cls._hold_code = "blocked_for_bot_activity"
                    return None, self._err(
                        "blocked_for_bot_activity",
                        "supremecourt.ge has blocked this server's IP address for bot activity "
                        "(HTTP 403 'Blocked for bot activity'). This is the site's access "
                        "control, not 'no results'. How long it lasts is not published (one "
                        "lasted several hours on 2026-11-20); "
                        f"Ordo will not contact the site again for {int(self.BAN_BACKOFF_SECONDS)} s. "
                        "Tell the user the Supreme Court search is temporarily unavailable and "
                        "point them to https://www.supremecourt.ge/ka/cases.",
                        url, retry_after_seconds=int(self.BAN_BACKOFF_SECONDS), retryable=False)
                if remaining is not None and str(remaining).strip() == "0":
                    cls._hold_until = time.time() + 60
                    cls._hold_reason = "supremecourt.ge rate-limit budget used up for this minute"
                    cls._hold_code = "rate_limited"
                if status == 404:
                    return None, self._err("not_found", f"HTTP 404 Not Found: {url}", url,
                                           status=404, retryable=False)
                if status >= 400:
                    return None, self._err("http_error", f"HTTP {status} from supremecourt.ge",
                                           url, status=status, retryable=status >= 500)
                break
        if use_cache:
            self._cache_put(key, body)
        return body, None

    # Backward compatibility: _get / _request keep returning "ERROR: …" strings
    def _get(self, path: str, params: Optional[dict] = None) -> str:
        body, err = self._fetch(path, params)
        return body if err is None else f"ERROR: {err['error']}"

    def _request(self, url: str, method: str = "GET", json_payload: Optional[dict] = None,
                 accept_json: bool = False, retries: int = 2) -> str:
        if url.startswith(self.BASE) and json_payload is None:
            rest = url[len(self.BASE):]
            body, err = self._fetch(rest, method=method)
            return body if err is None else f"ERROR: {err['error']}"
        return super()._request(url, method=method, json_payload=json_payload,
                                accept_json=accept_json, retries=0)

    # ── Parsing ───────────────────────────────────────────────

    @staticmethod
    def _field(block: str, label: str) -> str:
        m = re.search(label + r":?</span>\s*([^<]+)", block)
        return _html_lib.unescape(m.group(1)).strip() if m else ""

    def _parse_cases(self, html: str, palata: int) -> dict:
        if html is None or html.startswith("ERROR"):
            return {"error": html or "no response"}
        if not html.strip():
            return self._err("empty_response",
                             "supremecourt.ge returned an empty page (it does this for "
                             "malformed filters, e.g. a date in the wrong format) — this is "
                             "NOT 'no results'.")
        total_m = re.search(r"სულ მოიძებნა\s*:?\s*(\d+)", html)
        blocks = re.split(r'<div class="cases clearfix">', html)[1:]
        if not total_m and not blocks:
            if re.search(r"ვერ მოიძებნა|არ მოიძებნა|შედეგი არ არის", html):
                return {"total": 0, "palata": palata,
                        "chamber": self.PALATA.get(palata, ""), "cases": []}
            return self._err("layout_changed",
                             "supremecourt.ge answered without the results marker "
                             "('სულ მოიძებნა') — the page layout changed or the request was "
                             "refused; this is NOT 'no results'.")
        total = int(total_m.group(1)) if total_m else len(blocks)
        cases = []
        for block in blocks:
            id_m = re.search(r"seeMore\((\d+),\s*(\d+)\)", block) or \
                   re.search(r"/ka/fullcase/(\d+)/(\d+)", block)
            if not id_m:
                continue
            case_id = int(id_m.group(1))
            case_palata = int(id_m.group(2))
            cases.append({
                "id": case_id,
                "palata": case_palata,
                "chamber": self.PALATA.get(case_palata, ""),
                "authority_level": AUTHORITY_SUPREME,
                "case_number": self._field(block, "საქმის ნომერი"),
                "date": self._field(block, "თარიღი"),
                "subject": self._field(block, "დავის საგანი"),
                "result": self._field(block, "შედეგი"),
                "appeal_type": self._field(block, "საჩივრის სახე"),
                "url": f"{self.BASE}/ka/fullcase/{case_id}/{case_palata}",
                "download_url": f"{self.BASE}/ka/download/{case_id}/{case_palata}",
            })
        if blocks and not cases:
            return self._err("layout_changed",
                             "result blocks found but no case ids could be parsed — the page "
                             "layout changed; this is NOT 'no results'.")
        return {"total": total, "palata": palata,
                "chamber": self.PALATA.get(palata, ""), "cases": cases}

    # ── Search ────────────────────────────────────────────────

    @staticmethod
    def _palata(palata) -> int:
        try:
            p = int(str(palata).strip())
        except (TypeError, ValueError):
            p = -1
        if p not in (0, 1, 2):
            raise ValueError(f"palata must be 0 (administrative), 1 (civil) or 2 (criminal); "
                             f"got {palata!r}")
        return p

    def search_cases(self, palata: int = 1, page: int = 1,
                     texts: Optional[list] = None, case_number: str = "",
                     date_from: str = "", date_to: str = "", judge: str = "",
                     result: str = "", appeal_type: str = "",
                     category: str = "", kind: str = "") -> dict:
        """
        GET /ka/getCases — Supreme Court cassation search (30 results per page).

        Args:
            palata: 0=ადმინისტრაციული, 1=სამოქალაქო, 2=სისხლის
            page: page number (1-indexed)
            texts: full-text search terms, ANDed (at most 6)
            case_number: case number (e.g. 'ას-1374-2025')
            date_from / date_to: decision date; YYYY-MM-DD, DD/MM/YYYY, DD.MM.YYYY
                or YYYY/MM/DD (converted to the site's YYYY/MM/DD)
            judge: judge name (≥ 3 characters; shorter values are ignored by the site)
            result: 'shedegi' code (see RESULT_CODES)
            appeal_type: 'sSaxe' code (see APPEAL_TYPE_CODES)
            category / kind: codes from case_categories(palata) /
                case_categories(palata, category) (not for palata 2)

        Returns:
            {"total", "total_pages", "page", "cases": [...], "palata", "chamber"}
            or {"error", "error_code", ...} — rate limit / bot block / bad input are
            errors, never an empty result.
        """
        try:
            palata = self._palata(palata)
            page = max(1, int(page or 1))
            d_from = _convert_date(date_from, "%Y/%m/%d")
            d_to = _convert_date(date_to, "%Y/%m/%d")
        except (TypeError, ValueError) as e:
            return self._err("bad_input", str(e))
        if d_from and d_to and d_from > d_to:
            return self._err("bad_input", f"date_from {d_from} is after date_to {d_to}")
        if isinstance(texts, str):
            texts = [texts]
        texts = [" ".join(str(t).split()) for t in (texts or []) if t and str(t).strip()]
        if len(texts) > 6:
            return self._err("bad_input", "at most 6 full-text terms are supported")
        judge = " ".join(str(judge or "").split())
        if judge and len(judge) < 3:
            return self._err("bad_input", "judge must be at least 3 characters (the site "
                                          "ignores shorter values and returns everything)")
        for name, val, table in (("result", result, self.RESULT_CODES),
                                 ("appeal_type", appeal_type, self.APPEAL_TYPE_CODES)):
            if val not in (None, "") and str(val).strip() not in table:
                return self._err("bad_input", f"unknown {name} code {val!r}; see "
                                              "supreme_classifiers")
        for name, val in (("category", category), ("kind", kind)):
            if val not in (None, "") and not str(val).strip().isdigit():
                return self._err("bad_input", f"{name} must be a numeric code from "
                                              "supreme_case_categories")
        if palata == 2 and (category or kind):
            return self._err("bad_input", "the criminal chamber (palata 2) has no "
                                          "category/kind classification")
        params = {
            "palata": palata, "page": page,
            "caseNumber": " ".join(str(case_number or "").split()),
            "tarigiDan": d_from, "tarigiMde": d_to,
            "judgeH": judge, "shedegi": str(result or "").strip(),
            "sSaxe": str(appeal_type or "").strip(),
            "sCategory": str(category or "").strip(), "sKind": str(kind or "").strip(),
        }
        for i, t in enumerate(texts):
            params["fulltext" if i == 0 else f"fulltext{i}"] = t
        body, err = self._fetch("/ka/getCases", params)
        if err:
            return err
        res = self._parse_cases(body, palata)
        if "error" in res:
            return res
        total = res["total"]
        res["page"] = page
        res["page_size"] = self.PAGE_SIZE
        res["total_pages"] = -(-total // self.PAGE_SIZE) if total else 0
        res["has_more"] = page < res["total_pages"]
        if total and page > res["total_pages"]:
            res["note"] = f"page {page} is past the last page ({res['total_pages']})"
        # The site's ordering is not stable between equal dates: the audit saw
        # 90 ids over 3 pages with only 88 unique. Drop ids already returned on
        # another page of the same query and say so.
        qkey = urllib.parse.urlencode(sorted((k, str(v)) for k, v in params.items()
                                             if k != "page"))
        cls = type(self)
        pages = cls._seen_pages.setdefault(qkey, {})
        cls._seen_pages.move_to_end(qkey)
        while len(cls._seen_pages) > 128:
            cls._seen_pages.popitem(last=False)
        earlier = {i for p, ids in pages.items() if p != page for i in ids}
        dups = [c for c in res["cases"] if c["id"] in earlier]
        pages[page] = [c["id"] for c in res["cases"]]
        if dups:
            res["cases"] = [c for c in res["cases"] if c["id"] not in earlier]
            res["duplicates_removed"] = len(dups)
        if res["total_pages"] > 1:
            res["ordering_note"] = ("supremecourt.ge does not order decisions of the same date "
                                    "stably, so paging can repeat or skip a few decisions; "
                                    "repeats are removed. For a complete list narrow the search "
                                    "(dates, category) to one page.")
        return res

    def case_categories(self, palata: int = 1, category: str = "") -> dict:
        """
        Category codes for search_cases(category=…), or — with `category` — the
        kind codes for search_cases(kind=…). POST /ka/caseGetCategory (the search
        form's own AJAX call; needs the page's CSRF token, read from /ka/cases).

        palata 0 (administrative) and 1 (civil) only; the criminal chamber has none.
        Returns {"palata", "category", "level": "category"|"kind", "codes": [{code, name}]}.
        """
        try:
            palata = self._palata(palata)
        except ValueError as e:
            return self._err("bad_input", str(e))
        if palata == 2:
            return self._err("bad_input", "the criminal chamber (palata 2) has no "
                                          "category/kind classification")
        category = str(category or "").strip()
        if category and not category.isdigit():
            return self._err("bad_input", "category must be a numeric code")
        page, err = self._fetch("/ka/cases", use_cache=bool(self._cookies))
        if err:
            return err
        tm = re.search(r'token\s*=\s*"([^"]+)"', page) or \
            re.search(r'name="_token"\s+value="([^"]+)"', page) or \
            re.search(r'<meta name="csrf-token" content="([^"]+)"', page)
        if not tm:
            return self._err("layout_changed", "CSRF token not found on /ka/cases")
        val = 2 if category else 1
        form = {"_token": tm.group(1), "sKind": "", "sCategory": category,
                "palata": str(palata), "val": str(val)}
        body, err = self._fetch("/ka/caseGetCategory", method="POST", form=form, ajax=True)
        if err:
            if err.get("status") in (405, 419):
                # stale token/session: refresh once
                self._cache.clear()
            return err
        codes = self._parse_options(body)
        if not codes and "<option" not in (body or ""):
            return self._err("layout_changed", "caseGetCategory returned no <option> list")
        return {"palata": palata, "chamber": self.PALATA.get(palata, ""),
                "category": category or None,
                "level": "kind" if category else "category", "codes": codes}

    @staticmethod
    def _parse_options(html: str) -> list:
        out = []
        for v, t in re.findall(r'<option[^>]*value="([^"]*)"[^>]*>(.*?)</option>', html or "",
                               re.S):
            name = " ".join(_html_lib.unescape(re.sub(r"<[^>]+>", "", t)).split())
            if v.strip() and name:
                out.append({"code": v.strip(), "name": name})
        return out

    def get_case(self, case_id: int, palata: int) -> dict:
        """
        GET /ka/fullcase/{id}/{palata} — full decision text.

        Returns:
            {"id", "palata", "chamber", "authority_level", "url", "download_url", "text"}
            or {"error", "error_code", ...}
        """
        try:
            palata = self._palata(palata)
            case_id = int(str(case_id).strip())
        except (TypeError, ValueError) as e:
            return self._err("bad_input", f"{e}" if "palata" in str(e)
                             else f"case_id must be numeric (got {case_id!r})")
        body, err = self._fetch(f"/ka/fullcase/{case_id}/{palata}")
        if err:
            if err.get("error_code") in ("not_found", "http_error") and \
                    err.get("status") in (404, 500):
                err["error"] = (f"no decision with id {case_id} in palata {palata} "
                                f"(HTTP {err['status']}) — use the id/palata pair from "
                                "supreme_search")
                err["not_found"] = True
            return err
        text = self._modal_body_text(body)
        if not text.strip():
            return self._err("empty_response", f"decision {case_id}/{palata} has no text "
                                               "on the page", f"{self.BASE}/ka/fullcase/{case_id}/{palata}")
        return {
            "id": case_id,
            "palata": palata,
            "chamber": self.PALATA.get(palata, ""),
            "authority_level": AUTHORITY_SUPREME,
            "url": f"{self.BASE}/ka/fullcase/{case_id}/{palata}",
            "download_url": f"{self.BASE}/ka/download/{case_id}/{palata}",
            "text": text,
        }

    @staticmethod
    def _balanced_div(html: str, start: int) -> str:
        """Inner HTML of the <div …> whose opening tag ends at `start`."""
        depth, k = 1, start
        tag = re.compile(r"<(/?)div\b[^>]*>", re.I)
        for m in tag.finditer(html, start):
            depth += -1 if m.group(1) else 1
            if depth == 0:
                return html[start:m.start()]
            k = m.end()
        return html[start:]

    def _modal_body_text(self, html: str) -> str:
        m = re.search(r'<div[^>]*id="modalBody"[^>]*>', html)
        if m:
            return _html_to_text(self._balanced_div(html, m.end()))
        return _html_to_text(html)

    def download_url(self, case_id: int, palata: int) -> str:
        return f"{self.BASE}/ka/download/{case_id}/{palata}"

    # ── Hearing schedule (სხდომების განრიგი) ─────────────────

    def hearing_schedule(self, party: str = "", case_number: str = "") -> dict:
        """
        Supreme Court hearing schedule (https://www.supremecourt.ge/ka/schedule):
        the upcoming oral hearings the court publishes. Optional client-side
        filters: `party` (text in the row, ≥ 3 chars) and `case_number`.

        A hearing is not a decision; party names are text matches only.
        """
        party = " ".join(str(party or "").split())
        if party and len(party) < 3:
            return self._err("bad_input", "party must be at least 3 characters")
        body, err = self._fetch("/ka/schedule")
        if err:
            return err
        rows = self._parse_schedule(body)
        if rows is None:
            return self._err("layout_changed", "no schedule section found on /ka/schedule — the "
                                               "page layout changed; this is NOT 'no hearings'.",
                             f"{self.BASE}/ka/schedule")
        total_listed = len(rows)
        if party:
            rows = [r for r in rows if party.lower() in " ".join(r["parties"]).lower()]
        if case_number:
            cn = "".join(str(case_number).split()).lower()
            rows = [r for r in rows if cn in "".join(r["case_number"].split()).lower()]
        for r in rows:
            r["kind"] = "hearing"
            r["authority_level"] = 0
            if party:
                r["match"] = "name_only"
        return {"source": {"name": "საქართველოს უზენაესი სასამართლო — სხდომების განრიგი",
                           "url": f"{self.BASE}/ka/schedule"},
                "query": {"party": party, "case_number": case_number},
                "total_listed": total_listed, "total": len(rows), "items": rows,
                "coverage": ("only the oral hearings the court currently publishes (a handful, "
                             "the next few weeks; most cassation cases are decided without an "
                             "oral hearing and never appear here)"),
                "warning": {
                    "ka": "სხდომის განრიგი არ არის გადაწყვეტილება და არაფერს ამბობს შედეგზე. "
                          "სახელები ემთხვევა მხოლოდ ტექსტურად — შესაძლოა სხვა პირი იყოს.",
                    "en": "A scheduled hearing is not a decision and says nothing about the "
                          "outcome. Names match as text only — namesakes are possible.",
                    "agent_instruction": "Do not attribute a hearing to a person without "
                                         "confirming identity; cite the schedule URL."}}

    _SCHEDULE_TABS = {"home-just": "civil", "profile-just": "administrative",
                      "contact-just": "criminal"}

    @classmethod
    def _parse_schedule(cls, html: str):
        """Hearing cards of /ka/schedule (one tab per chamber) →
        [{"chamber", "start", "end", "case_number", "category", "judge", "parties"}].
        None if the page has no schedule section at all (layout changed)."""
        if not html or "სხდომის განრიგი" not in html:
            return None
        panes = list(re.finditer(r'<div class="tab-pane[^"]*"\s+id="([^"]+)"', html))
        rows = []
        for n, pm in enumerate(panes):
            seg = html[pm.end(): panes[n + 1].start() if n + 1 < len(panes) else len(html)]
            chamber = cls._SCHEDULE_TABS.get(pm.group(1), pm.group(1))
            for card in re.split(r'<div class="card classic-admin-card', seg)[1:]:
                def grab(rx):
                    m = re.search(rx, card, re.S)
                    return " ".join(_html_lib.unescape(re.sub(r"<[^>]+>", " ", m.group(1))).split()) if m else ""

                def iso(v):
                    try:
                        return datetime.strptime(v, "%d.%m.%Y %H:%M:%S").strftime("%Y-%m-%dT%H:%M")
                    except ValueError:
                        return v
                start = grab(r"დაწყ\. დრო:\s*([^<]+)")
                end = grab(r"დასრ\. დრო:\s*([^<]+)")
                parties = grab(r'<p class="small[^"]*">(.*?)</p>')
                rows.append({
                    "chamber": chamber,
                    "start": iso(start), "end": iso(end),
                    "case_number": grab(r"საქმის\s*#\s*([^<]+)"),
                    "category": grab(r'<span class="badge[^"]*">(.*?)</span>'),
                    "judge": grab(r"მოსამართლე:\s*([^<]+)"),
                    "parties": [x.strip() for x in re.split(r",\s+(?=\S)", parties) if x.strip()]
                    if parties else [],
                })
        return rows

    # ── Grand Chamber (დიდი პალატა) ──────────────────────────

    GRAND_CHAMBER_CATEGORIES = {
        "civil": "samoqalaqo-samartlis-saqmeebze-didi-palata",
        "criminal": "siskhlis-samartlis-saqmeebze-didi-palata",
        "admin": "administratsiul-da-skhva-kategoriis-saqmeebze-didi-palata",
        "norms": "didi-palatis-gadatsyvetilebebshi-gamoyenebul-normata-ganmartebebi",
    }

    _GE_MONTHS = {
        "იანვ": 1, "თებერვ": 2, "მარტ": 3, "აპრილ": 4, "მაის": 5, "ივნის": 6,
        "ივლის": 7, "აგვისტ": 8, "სექტემბ": 9, "ოქტომბ": 10, "ნოემბ": 11, "ნომებ": 11, "დეკემბ": 12,
    }

    def _parse_pdf_list(self, html: str) -> list:
        """PDF links (title + url) from a Grand Chamber page, with the year taken
        from the preceding <h3> year header, and the decision date / case number
        parsed from the title where possible."""
        items = []
        year = None
        token = re.compile(r'<h3[^>]*>(.*?)</h3>|<a href="([^"]+)"[^>]*>(.*?)</a>', re.S)
        for m in token.finditer(html):
            if m.group(1) is not None:
                ym = re.search(r"\b(19|20)\d{2}\b", _html_to_text(m.group(1)))
                if ym:
                    year = int(ym.group(0))
                continue
            href = m.group(2)
            if "/files/upload-file/" not in href and "/uploads/files/" not in href:
                continue
            url = href if href.startswith("http") else self.BASE + href
            title = " ".join(_html_to_text(m.group(3)).replace("\xa0", " ").split())
            item = {"title": title, "url": url, "year": year}
            ty = re.search(r"\b(19|20)\d{2}\b", title)
            if item["year"] is None and ty:
                item["year"] = int(ty.group(0))
            dm = re.match(r"^(?:((?:19|20)\d{2})\s*წლის\s+)?(\d{1,2})\s+([ა-ჰ]+)", title)
            if dm and dm.group(1):
                item["year"] = int(dm.group(1))
            if dm and item["year"]:
                mon = next((n for k, n in self._GE_MONTHS.items() if dm.group(3).startswith(k)),
                           None)
                if mon:
                    try:
                        item["date"] = datetime(item["year"], mon, int(dm.group(2))).strftime(
                            "%Y-%m-%d")
                    except ValueError:
                        pass
            cm = re.search(r"(?:#|№|\bN)\s*([0-9ა-ჰA-Za-z/\-]*\d[0-9ა-ჰA-Za-z/\-]*(?:\([^)]{1,12}\))?)",
                           title)
            if not cm and dm:
                # no '#'/'N' marker: the token right after "<day> <month>" when it
                # looks like a case number ("ბს-847-403(კ-კს-05)", "3გ/ად-169-კ-01")
                cm = re.match(r"\s*(\S*\d\S*-\S+(?:\s*\([^)]{1,12}\))?)", title[dm.end():])
            if cm:
                item["case_number"] = cm.group(1).strip("-")
            items.append(item)
        return items

    def grand_chamber(self, category: str = "civil") -> dict:
        """
        Grand Chamber decisions (binding on all common courts).

        The Grand Chamber's legal interpretation of a norm is mandatory for
        every common court — the highest authority below the Constitution/law.

        Args:
            category: 'civil' | 'criminal' | 'admin' | 'norms'
                'norms' = compiled norm interpretations used in Grand Chamber
                         decisions (the ratio decidendi compilation).

        Returns:
            {"category", "authority_level": 5, "items": [{"title", "url", "year",
             "date"?, "case_number"?}], "latest_year", "coverage_note"}
            Items are PDFs. The site publishes nothing after 2017 (civil),
            2014 (criminal), 2009 (admin) — newer Grand Chamber rulings must be
            found through supreme_search.
        """
        slug = self.GRAND_CHAMBER_CATEGORIES.get(category)
        if not slug:
            return {"error": f"Unknown category: {category}. "
                             f"Use: {list(self.GRAND_CHAMBER_CATEGORIES)}"}
        html, err = self._fetch(f"/decisions-grand-chamber/{slug}")
        if err:
            return err
        items = self._parse_pdf_list(html)
        if not items:
            return self._err("layout_changed", "no PDF links found on the Grand Chamber page — "
                                               "the layout changed; this is NOT 'no decisions'.")
        years = [i["year"] for i in items if i.get("year")]
        return {
            "category": category,
            "authority_level": AUTHORITY_GRAND_CHAMBER,
            "items": items,
            "latest_year": max(years) if years else None,
            "coverage_note": ("This page is the court's static Grand Chamber archive; it is not "
                              "updated with recent rulings. Search newer Grand Chamber "
                              "decisions with supreme_search (texts=['დიდი პალატა'])."),
        }


# ── CLI Test ──────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    print("=" * 60)
    print("COURT PRACTICE API — LIVE TEST")
    print("=" * 60)

    ecd = EcdCourtAPI()
    sc = SupremeCourtAPI()

    # 1. ECD classifiers
    print("\n[ecd] Instances:")
    inst = ecd.get_instances()
    if "error" not in inst:
        for i in inst.get("data", []):
            print(f"  {i.get('Id')} | {i.get('Name')} | {i.get('Fullname')}")

    # 2. ECD search
    print("\n[ecd] Search decisions (first 5, latest):")
    r = ecd.search_decisions(take=5)
    if "error" not in r:
        print(f"  Total: {r['total']}")
        for it in r["items"]:
            print(f"  [{it['authority_level']}] {it['date']} | {it['court']} | "
                  f"{it['case_number']} | {it['decision_type']}")

    # 3. ECD full text
    print("\n[ecd] Decision text (sample):")
    if "error" not in r and r["items"]:
        first = r["items"][0]
        txt = ecd.get_decision(first["id"], first["instance_id"])
        if "error" not in txt:
            print(f"  Chars: {len(txt['text'])}")
            print(f"  Preview: {txt['text'][:120]}")

    # 3b. ECD full-text semantics + article search
    print("\n[ecd] Full-text semantics (stem vs phrase):")
    for t in (["361-ე მუხლ"], ["361-ე მუხლის"], ["361-ე მუხლ*"], ["ალიმენტ"]):
        rr = ecd.search_decisions(texts=t, take=1)
        print(f"  {t} → {rr.get('total')}" + ("" if "total_exact" not in rr
                                               else f" (exact={rr['total_exact']})"))
    print("\n[ecd] search_article: Civil Code 361 / Criminal Code 177:")
    for art, law in (("361", "სამოქალაქო კოდექსის"), ("177", "სისხლის სამართლის კოდექსის")):
        ra = ecd.search_article(art, law=law, take=3)
        if "error" not in ra:
            print(f"  {law} {art}: ≥{ra['total']} (≤{ra['total_max']}) mode={ra['search_mode']} "
                  f"classifier ids={len(ra['litigation_types'])}")
            for it in ra["items"]:
                print(f"    [{it['authority_level']}] {it['date']} | {it['case_number']} | {it['court']}")

    # 3c. Regression checks for the 2026-11-20 audit fixes
    print("\n[ecd] Regression checks:")
    fails = []

    def check(name, cond):
        print(("  OK   " if cond else "  FAIL ") + name)
        if not cond:
            fails.append(name)
    check("skip+take > 10000 is an error", "error" in ecd.search_decisions(skip=9990, take=20))
    va = ecd.verify_act("123", "456")
    check("unknown act → verified False, no pdf_url",
          va.get("verified") is False and va.get("pdf_url") is None)
    a151 = ecd.search_article("151¹", law="სისხლის სამართლის კოდექსის", take=1)
    check("article '151¹' does not crash", "error" not in a151)
    check("classifier mode is never exact", a151.get("total_exact") is False)
    check("bad instance_id is an error", "error" in ecd.search_decisions(instance_id="x"))

    # 4. Supreme search (10 requests/minute; a bot block comes back as an error)
    print("\n[supreme] Cassation search (palata=1, October 2026, DD/MM/YYYY dates):")
    sr = sc.search_cases(palata=1, page=1, date_from="01/10/2026", date_to="31/10/2026")
    if "error" not in sr:
        print(f"  Total: {sr['total']}  pages: {sr['total_pages']}")
        for c in sr["cases"][:3]:
            print(f"  {c['date']} | {c['case_number']} | {c['result']} | "
                  f"{c['subject'][:40]}")
    else:
        print(f"  {sr.get('error_code')}: {sr['error'][:160]}")

    # 5. Supreme full text
    print("\n[supreme] Full case (sample):")
    if "error" not in sr and sr["cases"]:
        c0 = sr["cases"][0]
        full = sc.get_case(c0["id"], c0["palata"])
        if "error" not in full:
            print(f"  Chars: {len(full['text'])}")
            print(f"  Preview: {full['text'][:120]}")
        else:
            print(f"  {full.get('error_code')}: {full['error'][:160]}")

    print("\n[supreme] Hearing schedule:")
    hs = sc.hearing_schedule()
    print(f"  {hs.get('total', hs.get('error_code'))} hearings listed")

    # 6. Grand Chamber (static pages, not under the /ka/ rate limit)
    print("\n[supreme] Grand Chamber (civil):")
    gc = sc.grand_chamber("civil")
    if "error" not in gc:
        for it in gc["items"]:
            print(f"  {it.get('date') or it.get('year')} | {it.get('case_number')} | "
                  f"{it['title'][:60]}")
    else:
        print(f"  {gc.get('error_code')}: {gc['error'][:160]}")
    check("Grand Chamber items carry a year",
          "error" not in gc and all(i.get("year") for i in gc["items"]))
    print("\n[supreme] Grand Chamber norms:")
    gn = sc.grand_chamber("norms")
    if "error" not in gn:
        for it in gn["items"]:
            print(f"  {it['title'][:70]}  →  {it['url']}")

    print("\nFAILED: " + ", ".join(fails) if fails else "\nAll tests complete!")
    sys.exit(1 if fails else 0)
