#!/usr/bin/env python3
"""Property auctions, construction / technical permits and municipal acts outside Tbilisi.

Four anonymous sources (verified live 2026-12-03; stdlib only):

* ``EAuctionAPI``          - eauction.ge (Ministry of Finance Service Agency): the state e-auction
                             used by ministries, NASP, the enforcement bureaus and the municipalities
                             (Batumi, Adjara, Kutaisi, Rustavi, Poti, Zugdidi, Gori, Telavi ...) to sell
                             or lease property. Search + lot card + live filter lists.
* ``TcsaAPI``              - tcsa.gov.ge (Technical and Construction Supervision Agency): the public
                             list of construction-permit / registration cases ("agency answers"), the
                             register of high-risk technical objects, the permit-type tree, the
                             region / municipality dictionaries and the documents the AGENCY issued
                             in a case (never the applicant's uploads).
* ``KutaisiDocumentsAPI``  - kutaisi.gov.ge legal acts of the City Council and City Hall.
* ``PotiDocumentsAPI``     - poti.gov.ge (WordPress REST): PDF documents and pages by text.

Rules shared with the rest of Ordo: read-only requests, no login / CAPTCHA / access-control
bypass, >= 1 s pacing per host, one call = one page (no "download everything" helper), errors are
``{"error", "error_code", "warning"}`` and never an empty list.

Personal data: object data (address, cadastral code, object, permit type, dates) is always
returned. A private person's name / personal number is returned only with
``include_personal=True``; phones, e-mails and contact addresses are never returned; identity
documents, powers of attorney and every other applicant upload are never listed.

Live self-test:  python property_permits_api.py     (prints CHECK lines, exit 1 on failure)
"""

import base64
import html as _html_lib
import json
import math
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from typing import Optional

from court_api import _html_to_text
from registries_api import _cadastral
from sao_api import _StrictBase

__all__ = ["EAuctionAPI", "TcsaAPI", "KutaisiDocumentsAPI", "PotiDocumentsAPI", "WARNING",
           "PERSONAL_DATA_WARNING"]

WARNING = {
    "ka": ("ყურადღება: მონაცემები აღებულია საჯარო ვებგვერდიდან და მხოლოდ საცნობაროა. იურიდიული ძალა "
           "აქვს მხოლოდ ორგანოს მიერ გამოცემულ დოკუმენტს / ოფიციალურ ამონაწერს. ჩანაწერის არარსებობა "
           "არ ნიშნავს, რომ ნებართვა, აქტი ან აუქციონი არ არსებობს - საიტი არქივი არ არის."),
    "en": ("WARNING: data come from a public website and are reference information only. Only the "
           "document issued by the authority / an official extract has legal force. A missing record "
           "does not prove that no permit, act or auction exists - the site is not an archive."),
    "agent_instruction": ("Cite the `url` / `pdf_url` of every item you use. An `error` is never "
                          "\"no results\". Do not attribute a record to a person from a name alone."),
}

PERSONAL_DATA_WARNING = {
    "ka": ("შედეგი შეიცავს ფიზიკური პირის მონაცემებს (სახელი, გვარი და/ან პირადი ნომერი). გამოიყენეთ "
           "მხოლოდ კონკრეტული კანონიერი მიზნით („პერსონალურ მონაცემთა დაცვის შესახებ“ კანონი); არ "
           "შეადგინოთ პირის პროფილი; სახელის დამთხვევა არ ნიშნავს, რომ ეს იგივე პირია."),
    "en": ("The result contains a natural person's data (name and / or personal number). Use it only "
           "for a concrete lawful purpose (Law on Personal Data Protection); do not build a profile "
           "of the person; a name match is not an identity match."),
}

_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y", "%d-%m-%Y")
_DATE_HELP = "use YYYY-MM-DD, DD/MM/YYYY or DD.MM.YYYY"

# words that mark an organisation (a name without any of them, made of 2-3 plain words, is
# treated as a private person and withheld by default)
_ORG_WORDS = (
    "შპს", "სს", "სსიპ", "ააიპ", "ა(ა)იპ", "იმ", "ი/მ", "კს", "სპს", "შ.პ.ს", "ს.ს", "სამინისტრო",
    "მერია", "საკრებულო", "მუნიციპალიტეტ", "სააგენტო", "ბიურო", "ბანკი", "ბანკ", "სამსახური",
    "დეპარტამენტ", "ფონდი", "კომპანია", "კორპორაცია", "ჯგუფი", "ჰოლდინგ", "კოოპერატივ", "ამხანაგობა",
    "ასოციაცია", "კავშირი", "უნივერსიტეტ", "სკოლა", "საავადმყოფო", "კლინიკა", "ცენტრი", "სახელმწიფო",
    "მთავრობა", "ადმინისტრაცია", "ინსპექცია", "პოლიცია", "ეკლესია", "საპატრიარქო", "ფილიალი",
    "წარმომადგენლობა", "სამმართველო", "რესპუბლიკ", "ორგანიზაცია", "საზოგადოება", "კორპ",
    "llc", "ltd", "jsc", "inc", "gmbh", "company", "corp", "bank", "group", "holding", "limited",
)
_WORD_RE = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)?", re.UNICODE)
_PHONE_RE = re.compile(
    r"(?<![\d.\-№#/])(?:"
    r"\+?995[\s-]?\d{2,3}(?:[\s-]?\d{2,3}){2,3}"                       # international form
    r"|5\d{2}(?:\d{6}|(?: \d{2}){3}|(?:-\d{2}){3}|[ -]\d{3}[ -]\d{3}|[ -]\d{2}[ -]\d{2}[ -]\d{2})"
    r"|\(?0?32\)?[\s-]2[\s-]?\d{2}[\s-]?\d{2}[\s-]?\d{2}"            # Tbilisi landline
    r"|2[ -]\d{2}[ -]\d{2}[ -]\d{2}"
    r")(?!\d|[.\-/]\d)")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PN_RE = re.compile(r"(?<![\d.])\d{11}(?![\d.])")


def _err(message: str, code: str, **extra) -> dict:
    out = {"error": message, "error_code": code, "warning": WARNING}
    out.update(extra)
    return out


def _clean(value) -> str:
    """Tags, entities and runs of whitespace removed."""
    return re.sub(r"\s+", " ", _html_lib.unescape(re.sub(r"<[^>]+>", " ", str(value or "")))).strip()


def _parse_date(value) -> Optional[date]:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()[:10]
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _num(value) -> Optional[float]:
    """'212600,00' / ' 3000 ' -> float; None when there is no number."""
    text = re.sub(r"[\s ]", "", str(value if value is not None else "")).replace(",", ".")
    m = re.search(r"-?\d+(?:\.\d+)?", text)
    return float(m.group(0)) if m else None


def _looks_legal_entity(name: str) -> bool:
    low = f" {str(name or '').lower()} "
    low = re.sub(r"[\"'„“”«»().,]", " ", low.replace("ა(ა)იპ", "ააიპ"))
    words = set(low.split())
    for w in _ORG_WORDS:
        w2 = w.replace("(", "").replace(")", "")
        if len(w2) <= 4:
            if w2 in words:
                return True
        elif w2 in low:
            return True
    return False


def _looks_private(name: str) -> bool:
    """True when the text looks like a natural person's name: 2-3 letter-only words and no
    organisation / legal-form word. Conservative on purpose - an unusual company name without a
    legal form is withheld too (the caller sees `*_withheld: true`)."""
    name = str(name or "").strip()
    if not name or _looks_legal_entity(name):
        return False
    if re.search(r"\d", name):
        return bool(_PN_RE.search(name))
    return 2 <= len(_WORD_RE.findall(name)) <= 3 and len(name) <= 60


def _scrub(text, include_personal: bool = False) -> str:
    """Free text: phones and e-mails always removed; 11-digit personal numbers masked unless
    include_personal."""
    text = str(text or "")
    if not text:
        return ""
    text = _EMAIL_RE.sub("[contact omitted]", text)
    if not include_personal:
        text = _PN_RE.sub("[personal number omitted]", text)
    else:
        text = re.sub(r"(?<![\d.])(\d{11})(?![\d.])", lambda m: "\x00" + m.group(1) + "\x00", text)
    text = _PHONE_RE.sub("[contact omitted]", text)
    return text.replace("\x00", "")


class _Cache:
    """Tiny TTL cache (per instance)."""

    def __init__(self, ttl: float, size: int = 128):
        self.ttl, self.size, self._d = ttl, size, {}

    def get(self, key):
        hit = self._d.get(key)
        if hit and time.time() - hit[0] < self.ttl:
            return hit[1]
        return None

    def put(self, key, value):
        if len(self._d) >= self.size:
            self._d.pop(next(iter(self._d)))
        self._d[key] = (time.time(), value)
        return value


class _Base(_StrictBase):
    SOURCE = ""
    KIND = "public_register"

    def __init__(self, rate_limit: float = 1.2):
        super().__init__(rate_limit=rate_limit)
        self._cache = _Cache(900)
        self._long = _Cache(3600, 16)

    def _get(self, url: str, **kw):
        """-> (text, None) or (None, error dict)."""
        text = self._fetch(url, **kw)
        if not isinstance(text, str) or text.startswith("ERROR:"):
            m = re.search(r"HTTP Error (\d+)", str(text))
            code = "http_error" if m else "network_error"
            return None, _err(f"{self.SOURCE}: {str(text)[:200]}", code,
                              **({"http_status": int(m.group(1))} if m else {}))
        return text, None

    def _json(self, url: str, **kw):
        text, err = self._get(url, **kw)
        if err:
            return None, err
        try:
            return json.loads(text), None
        except ValueError:
            return None, _err(f"{self.SOURCE}: the answer is not JSON (layout changed or blocked)",
                              "layout_changed")

    def _out(self, **kw) -> dict:
        out = {"source": self.SOURCE, "authority_level": 1, "kind": self.KIND}
        out.update(kw)
        out["warning"] = WARNING
        return out


# ══════════════════════════════════════════════════════════════════
#  eauction.ge
# ══════════════════════════════════════════════════════════════════

class EAuctionAPI(_Base):
    """eauction.ge - state electronic auction (sale / lease of state, municipal, seized and private
    property). Anonymous pages only.

    Search URL: ``/Home/Search/<enc>/<page>`` where ``enc`` = base64 of the compact JSON list
    ``[{"key","value"},...]`` with ``+`` -> ``-`` and ``/`` -> ``@``, cut into 250-character path
    segments (the site's own GetCropUrl). ``CategoryID`` is mandatory ("0" = all; without it the
    site answers HTTP 500). 20 lots per page; the exact total is in the page.

    NOT visible anonymously, so not returned: the final sale price and the bid history (a sold
    lot shows "current price 0"; /Home/BidingList answers an empty grid). `price` in the list is
    the start / current price.
    """

    BASE = "https://eauction.ge"
    SOURCE = "eauction.ge"
    BODY = "ელექტრონული აუქციონი (საქართველოს ფინანსთა სამინისტროს მომსახურების სააგენტო)"
    KIND = "public_auction"
    BINDING = "auction notice - reference only; the seller's order and the auction record prevail"
    PAGE_SIZE = 20
    MAX_WINDOW_DAYS = 365

    STATUSES = {"current": 10, "all_finished": 18, "sold": 11, "not_sold": 13, "cancelled": 14}
    QUICK_FIELDS = {"name": 1006, "application_no": 1122, "auction_no": 1039, "lot_no": 1040,
                    "case_no": 1041, "barcode": 1042, "cadastral_code": 1049, "address": 1020}
    _COMBOS = {"statuses": "DtlSrchLotStatus", "sellers": "DtlSrchOrgID", "categories": "CategoryID",
               "sale_types": "DtlSrchSaleType", "cities": "DtlSrchCityID"}
    _ATTR_DROP = {"PhoneNumber", "naprlink", "Cadastre-Map", "Rs-Map-Support"}

    def __init__(self, rate_limit: float = 1.5):
        super().__init__(rate_limit=rate_limit)

    # ── url ──
    @staticmethod
    def _encode(pairs) -> str:
        raw = json.dumps([{"key": k, "value": v} for k, v in pairs], ensure_ascii=False,
                         separators=(",", ":"))
        enc = base64.b64encode(raw.encode("utf-8")).decode("ascii").replace("+", "-").replace("/", "@")
        return "/".join(enc[i:i + 250] for i in range(0, len(enc), 250))

    @classmethod
    def _decode(cls, path: str) -> list:
        """Inverse of _encode (used by the tests)."""
        enc = path.replace("/", "").replace("-", "+").replace("@", "/")
        return json.loads(base64.b64decode(enc).decode("utf-8"))

    def _search_url(self, pairs, page: int) -> str:
        return f"{self.BASE}/Home/Search/{self._encode(pairs)}/{page}"

    # ── filters ──
    def filters(self) -> dict:
        """Live option lists of the search form (statuses, sellers, categories, sale types, cities)
        read from the home page; ids are what `search` accepts. Cached 1 h."""
        hit = self._long.get("filters")
        if hit:
            return hit
        html, err = self._get(self.BASE + "/")
        if err:
            return err
        out = {}
        for key, combo in self._COMBOS.items():
            m = re.search(r'jQuery\("#' + combo + r'"\)\.kendoComboBox\((\{.*?\})\);', html, re.S)
            rows = None
            if m:
                try:
                    rows = json.loads(re.sub(r'"change":\w+,', "", m.group(1))).get("dataSource")
                except ValueError:
                    rows = None
            if not rows:
                return _err(f"eauction.ge: the '{combo}' list was not found on the home page",
                            "layout_changed")
            out[key] = [{"id": r.get("Value"), "name": str(r.get("Text") or "").strip()} for r in rows]
        res = self._out(url=self.BASE + "/", status_aliases=dict(self.STATUSES),
                        note=("`seller`, `city`, `category` take an id or a name from these lists; "
                              "`status` takes an alias (current, all_finished, sold, not_sold, "
                              "cancelled) or an id. No status = current lots only."), **out)
        return self._long.put("filters", res)

    def _resolve(self, kind: str, value, label: str):
        """id or name -> (id string, error)."""
        text = str(value if value is not None else "").strip()
        if not text or text == "0":
            return "", None
        if re.fullmatch(r"\d+", text):
            return text, None
        f = self.filters()
        if "error" in f:
            return None, f
        low = text.lower()
        rows = f[kind]
        exact = [r for r in rows if r["name"].lower() == low]
        hits = exact or [r for r in rows if low in r["name"].lower()]
        if len(hits) == 1:
            return str(hits[0]["id"]), None
        if not hits:
            return None, _err(f"eauction.ge: unknown {label} '{text}' - see filters()", "bad_input")
        return None, _err(f"eauction.ge: {label} '{text}' is ambiguous - pass an id", "ambiguous",
                          candidates=hits[:20])

    # ── search ──
    def search(self, seller="", city="", category="", status="", price_from=None, price_to=None,
               ends_from="", ends_to="", auction_no="", lot_no="", cadastral_code="", address="",
               name="", page: int = 1, include_personal: bool = False) -> dict:
        """One page (20 lots) of the auction search.

        Detailed mode: seller / city / category (id or name from filters()), status (alias or id;
        empty = current lots), price_from / price_to (GEL), ends_from / ends_to (auction end date,
        window <= 365 days), auction_no, lot_no, name (words of the lot title).
        Quick mode: cadastral_code OR address - searched over current AND finished lots; it cannot
        be combined with the detailed filters (the site has two separate forms).
        """
        try:
            page = int(page)
        except (TypeError, ValueError):
            return _err("page must be an integer >= 1", "bad_input")
        if page < 1:
            return _err("page must be an integer >= 1", "bad_input")
        cad_in, addr = str(cadastral_code or "").strip(), str(address or "").strip()
        detailed_given = any(str(x if x is not None else "").strip() for x in (
            seller, city, category, status, price_from, price_to, ends_from, ends_to, auction_no,
            lot_no, name))
        if cad_in or addr:
            if cad_in and addr:
                return _err("pass cadastral_code OR address, not both (quick search has one field)",
                            "bad_input")
            if detailed_given:
                return _err("cadastral_code / address use the site's quick search and cannot be "
                            "combined with seller, city, category, status, price, dates, auction_no, "
                            "lot_no or name - run two searches", "bad_input")
            if cad_in:
                cad = _cadastral(cad_in)
                if not cad:
                    return _err("cadastral_code must look like 03.05.22.549", "bad_input")
                field, text = self.QUICK_FIELDS["cadastral_code"], cad
            else:
                if len(addr) < 3:
                    return _err("address needs at least 3 characters", "bad_input")
                field, text = self.QUICK_FIELDS["address"], addr
            pairs = [("CategoryID", "0"), ("SimpleSearchType", str(field)), ("SearchAll", "true"),
                     ("SortFild", "3"), ("SimpleSearchFild", text)]
            mode = "quick"
        else:
            if not detailed_given:
                return _err("at least one filter is required (seller, city, category, status, price, "
                            "dates, auction_no, lot_no, name, cadastral_code or address)", "bad_input")
            pairs, err = self._detailed_pairs(seller, city, category, status, price_from, price_to,
                                              ends_from, ends_to, auction_no, lot_no, name)
            if err:
                return err
            mode = "detailed"
        url = self._search_url(pairs, page)
        key = ("s", url, bool(include_personal))
        hit = self._cache.get(key)
        if hit:
            return hit
        html, err = self._get(url)
        if err:
            if err.get("http_status") == 500:
                err["error"] += " (the site rejects this filter combination)"
                err["error_code"] = "site_error"
            return err
        m = re.search(r"eAuction\.Search\.PageCounts\s*=\s*(\d+)", html)
        if not m:
            return _err("eauction.ge: the result counter was not found (layout changed or blocked)",
                        "layout_changed", url=url)
        total = int(m.group(1))
        items = self._rows(html, include_personal)
        total_pages = math.ceil(total / self.PAGE_SIZE) if total else 0
        out = self._out(url=url, mode=mode, total=total, page=page, page_size=self.PAGE_SIZE,
                        total_pages=total_pages, has_more=page < total_pages, count=len(items),
                        items=items,
                        price_note=("`price` is the start / current price in GEL. The final sale "
                                    "price and the bids are not shown to anonymous visitors."))
        if total and not items and page > total_pages:
            out["note"] = f"page {page} is past the last page ({total_pages})"
        if not total and mode == "detailed" and (price_from or price_to) and (ends_from or ends_to):
            out["note"] = ("The site returned 0 lots for a price filter combined with end dates in "
                           "every test on 2026-12-03, also when lots matched both - repeat the "
                           "search with only one of the two before concluding there is nothing.")
        if include_personal:
            out["personal_data_warning"] = PERSONAL_DATA_WARNING
        return self._cache.put(key, out)

    def _detailed_pairs(self, seller, city, category, status, price_from, price_to, ends_from,
                        ends_to, auction_no, lot_no, name):
        st = str(status if status is not None else "").strip().lower()
        if st and st not in self.STATUSES and not re.fullmatch(r"\d+", st):
            return None, _err("status must be one of " + ", ".join(self.STATUSES) + " (or an id from "
                              "filters())", "bad_input")
        st_id = str(self.STATUSES.get(st, st)) if st else ""
        org, err = self._resolve("sellers", seller, "seller")
        if err:
            return None, err
        cty, err = self._resolve("cities", city, "city")
        if err:
            return None, err
        cat, err = self._resolve("categories", category, "category")
        if err:
            return None, err
        prices = []
        for label, value in (("price_from", price_from), ("price_to", price_to)):
            if value in (None, ""):
                prices.append("")
                continue
            n = _num(value)
            if n is None or n < 0 or not math.isfinite(n):
                return None, _err(f"{label} must be a number >= 0", "bad_input")
            prices.append(str(int(n)) if n == int(n) else str(n))
        if prices[0] and prices[1] and float(prices[0]) > float(prices[1]):
            return None, _err("price_from is greater than price_to", "bad_input")
        d1, d2 = _parse_date(ends_from), _parse_date(ends_to)
        if (ends_from and not d1) or (ends_to and not d2):
            return None, _err(f"ends_from / ends_to: invalid date - {_DATE_HELP}", "bad_input")
        if d1 and d2:
            if d1 > d2:
                return None, _err("ends_from is after ends_to", "bad_input")
            if (d2 - d1).days > self.MAX_WINDOW_DAYS:
                return None, _err("the end-date window may not exceed 365 days (site rule)",
                                  "bad_input")
        nums = []
        for label, value in (("auction_no", auction_no), ("lot_no", lot_no)):
            text = str(value if value is not None else "").strip()
            if text and not re.fullmatch(r"\d{1,9}", text):
                return None, _err(f"{label} must be digits", "bad_input")
            nums.append(text)
        nm = str(name or "").strip()
        if nm and len(nm) < 3:
            return None, _err("name needs at least 3 characters", "bad_input")
        finished = st_id in ("18", "11", "13", "14")
        if finished and not any((org, cty, cat, prices[0], prices[1], d1, d2, nums[0], nums[1], nm)):
            return None, _err("a finished-lot status needs one more filter (seller, city, category, "
                              "dates ...) - the site refuses the bare status too", "bad_input")
        pairs = []
        if nm:
            pairs.append(("DtlSrchName", nm))
        if st_id:
            pairs.append(("DtlSrchLotStatus", st_id))
        if org:
            pairs.append(("DtlSrchOrgID", org))
        pairs.append(("CategoryID", cat or "0"))
        if cty:
            pairs.append(("DtlSrchCityID", cty))
        if prices[0]:
            pairs.append(("DtlSrchPriceFrom", prices[0]))
        if prices[1]:
            pairs.append(("DtlSrchPriceTo", prices[1]))
        if d1:
            pairs.append(("DtlSrchLifeEndFrom", d1.strftime("%d/%m/%Y")))
        if d2:
            pairs.append(("DtlSrchLifeEndTo", d2.strftime("%d/%m/%Y")))
        if nums[1]:
            pairs.append(("DtlSrchLotNumber", nums[1]))
        if nums[0]:
            pairs.append(("DtlSrchAuctionNumber", nums[0]))
        pairs += [("ViewInResult", False), ("DeepSearch", True)]
        return pairs, None

    def _rows(self, html: str, include_personal: bool) -> list:
        items, seen = [], set()
        for m in re.finditer(r'<a href="/Home/EntityView/(\d+)">\s*<li id="\d+" name="([^"]*)"([^>]*)>'
                             r'(.*?)</li>', html, re.S):
            lot_id, state, tag, body = m.groups()
            cat = re.search(r'data-category-id="(\d+)"', tag)
            cat_id = cat.group(1) if cat else ""
            if lot_id in seen:
                continue
            seen.add(lot_id)

            def part(pattern, body=body):
                mm = re.search(pattern, body, re.S)
                return _clean(mm.group(1)) if mm else ""
            numbers = re.search(r"(\d+)\s*/\s*(\d+)", part(r'class="eLotNumber">(.*?)</div>'))
            views = re.search(r"ნახვა:\s*(\d+)", _clean(body))
            url = f"{self.BASE}/Home/EntityView/{lot_id}"
            items.append(self._item(
                id=int(lot_id), lot_id=int(lot_id), source=self.SOURCE,
                title=_scrub(part(r'class="eLotTitle">(.*?)</div>'), include_personal),
                description=_scrub(part(r'class="eLotDescription">(.*?)</div>'), include_personal),
                status=state, price=_num(part(r'id="CurrentPrice">(.*?)</span>')), currency="GEL",
                auction_no=numbers.group(1) if numbers else "",
                lot_no=numbers.group(2) if numbers else "",
                number=re.sub(r"^№:\s*", "", part(r'class="eEntityNumber">(.*?)</div>')),
                category_id=int(cat_id) if cat_id else None,
                sale_type=part(r'class="eAuctionType_\w+">.*?<span>(.*?)</span>'),
                views=int(views.group(1)) if views else None, url=url, doc_type="auction_lot"))
        return items

    # ── lot ──
    def lot(self, lot_id, include_personal: bool = False) -> dict:
        """Lot card: seller, numbers, dates, status, start price, bid step, deposit, attributes
        (address, city, area, cadastral code, order number ...) and attached files. The seller's
        phone is never returned; a private seller's name and address are returned only with
        include_personal=True."""
        text = str(lot_id if lot_id is not None else "").strip()
        if not re.fullmatch(r"\d{1,10}", text):
            return _err("lot_id must be the numeric id from the lot URL (/Home/EntityView/<id>)",
                        "bad_input")
        url = f"{self.BASE}/Home/EntityView/{text}"
        key = ("l", text, bool(include_personal))
        hit = self._cache.get(key)
        if hit:
            return hit
        html, err = self._get(url)
        if err:
            return err
        if 'id="EntityGenNumber"' not in html:
            return _err(f"eauction.ge: lot {text} was not found", "not_found", url=url)

        def cell(label_re, source=html):
            m = re.search(r"<th[^>]*>\s*(?:<span>)?\s*" + label_re + r".*?</th>\s*<td[^>]*>(.*?)</td>",
                          source, re.S)
            return _clean(m.group(1)) if m else ""

        def by_id(el_id):
            m = re.search(r'id="' + el_id + r'"[^>]*>(.*?)</(?:span|td|h4)>', html, re.S)
            return _clean(m.group(1)) if m else ""

        i = html.find('id="UserDetailsInfoBlock"')
        block = html[i:html.find("</table>", i)] if i >= 0 else ""
        seller_name = cell("დასახელება", block)
        private = _looks_private(seller_name)
        seller = {"kind": "natural_person" if private else "organisation"}
        if private and not include_personal:
            seller.update(name=None, withheld=True,
                          note="private seller - name and address are returned only with "
                               "include_personal=True")
        else:
            seller.update(name=seller_name, address=_scrub(cell("მისამართი", block), include_personal),
                          website=cell("ვებ გვერდი", block) or None)
        title = re.sub(r"^დასახელება:\s*", "", by_id("dvName") or "")
        if not title:
            m = re.search(r'id="dvName">\s*<h4>(.*?)</h4>', html, re.S)
            title = re.sub(r"^დასახელება:\s*", "", _clean(m.group(1))) if m else ""
        period = re.search(r'id="StartEnd".*?<span>\s*(\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2})\s*-\s*'
                           r'(\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2})', html, re.S)

        def iso(stamp):
            try:
                return datetime.strptime(stamp, "%d/%m/%Y %H:%M").strftime("%Y-%m-%dT%H:%M")
            except ValueError:
                return stamp
        attributes, attr_keys = {}, {}
        table = re.search(r'<table id="AttributesTable">(.*?)</table>', html, re.S)
        if table:
            for m in re.finditer(r'<td name="([^"]+)"[^>]*>\s*<strong>(.*?)</strong>\s*</td>\s*'
                                 r'<td[^>]*name="\1"[^>]*>(.*?)</td>', table.group(1), re.S):
                key_, label, value = m.group(1), _clean(m.group(2)), _clean(m.group(3))
                if key_ in self._ATTR_DROP or not value or not label:
                    continue
                attributes[label] = _scrub(value, include_personal)
                attr_keys[key_] = attributes[label]
        files = []
        tab = re.search(r'<div id="tab-3"[^>]*>(.*?)<div id="PaymentTabBody"', html, re.S)
        for m in re.finditer(r'<a href="(/Home/DownloadFile/\?flId=(\d+))"[^>]*>(.*?)</a>',
                             tab.group(1) if tab else "", re.S):
            name = _scrub(_clean(m.group(3)), include_personal)
            link = self.BASE + m.group(1)
            files.append({"id": int(m.group(2)), "name": name, "url": link,
                          "pdf_url": link if name.lower().endswith(".pdf") else None})
        m_state = re.search(r'id="EntityStatus"[^>]*value="([^"]*)"', html)
        out = self._item(
            id=int(text), lot_id=int(text), source=self.SOURCE, url=url, title=_scrub(title, include_personal),
            number=by_id("EntityGenNumber"), auction_no=cell("აუქციონის #:"), lot_no=cell("ლოტის #:"),
            status=m_state.group(1) if m_state else "", status_ka=by_id("dvStatus"),
            starts=iso(period.group(1)) if period else "", ends=iso(period.group(2)) if period else "",
            date=iso(period.group(2))[:10] if period else "",
            start_price=_num(by_id("tdPriceStart")), bid_step=_num(by_id("dvPriceStep")),
            deposit=_num(by_id("tdPriceRequired")), currency="GEL",
            final_price=None,
            final_price_note=("not published for anonymous visitors: a finished lot shows current "
                              "price 0 and the bid list is empty - ask the seller or read its order"),
            seller=seller, cadastral_code=re.sub(r"\s+", "", attr_keys.get("Cadastre-code", "")) or None,
            order_number=attr_keys.get("OrderNumber") or None, city=attr_keys.get("City") or None,
            address=attr_keys.get("Place-of-Publication") or None, attributes=attributes,
            files=files, pdf_url=next((f["pdf_url"] for f in files if f["pdf_url"]), None),
            doc_type="auction_lot")
        out["warning"] = WARNING
        if include_personal:
            out["personal_data_warning"] = PERSONAL_DATA_WARNING
        return self._cache.put(key, out)


# ══════════════════════════════════════════════════════════════════
#  tcsa.gov.ge
# ══════════════════════════════════════════════════════════════════

class TcsaAPI(_Base):
    """tcsa.gov.ge - Technical and Construction Supervision Agency (ტექნიკური და სამშენებლო
    ზედამხედველობის სააგენტო): construction permits for objects of special importance and the
    register of high-risk technical objects (lifts, cranes, boilers, pressure vessels ...).

    ``POST /api/GetAllCasePublic`` is what the public pages /agencyanswers and /objectregistry
    call. Body: ``pageSize``, ``page`` (0-based), ``sort``, ``filter`` (list of ``{fieldName,
    stringValue | dateTimeValue, dynamic, greaterDateTime}``), top-level ``permitTypeId`` (LEAF
    ids only - a parent id matches nothing), ``cadastralCode`` (substring), ``statuses``.
    Region / municipality filters are dictionary ids sent as ``-<id>-``.
    """

    BASE = "https://tcsa.gov.ge"
    SOURCE = "tcsa.gov.ge"
    BODY = "ტექნიკური და სამშენებლო ზედამხედველობის სააგენტო"
    KIND = "administrative_body"
    BINDING = "case register - reference only; the agency's signed act prevails"
    MAX_LIMIT = 50
    EXTRA_HEADERS = {"Origin": "https://tcsa.gov.ge", "Referer": "https://tcsa.gov.ge/agencyanswers",
                     "Accept": "application/json, text/plain, */*"}

    # the site's own status table (bundle `uZ`, labels shown to visitors)
    STATUS_LABELS = {
        1: "არ არის შევსებული", 2: "განხილვის პროცესშია", 3: "დასრულებულია - დადებითი პასუხი",
        4: "დახარვეზებულია", 5: "განხილვის პროცესშია", 6: "ძალადაკარგულად გამოცხადდა",
        7: "განხილვის პროცესშია", 8: "დასრულებულია - უარი ნებართვაზე",
        9: "გამოცხადდა ძალადაკარგულად", 10: "დასრულებულია პირობით", 11: "განხილვის პროცესშია",
        12: "მოთხოვნა ექსპლოატაციაში მიღებაზე", 13: "განხილვის პროცესშია", 14: "განუხილველი",
        15: "ვადაგაგრძელებული", 16: "განხილვის პროცესშია", 17: "გაგზავნილია", 18: "შიდა განაცხადი",
    }
    STATUS_ALIASES = {"approved": [3], "refused": [8], "conditional": [10], "finished": [3, 8, 10],
                      "in_progress": [2, 5, 7, 11, 13, 16], "deficient": [4], "unexamined": [14],
                      "void": [6, 9]}
    DICT_REGION, DICT_MUNICIPALITY = 3, 4

    # caseDetails labels: contact data is never returned; identity data only with include_personal
    _NEVER_KEY = re.compile(r"ტელეფონ|ელ[\s.\-]*ფოსტ|მეილ|mail|მისამართი")
    _ID_KEY = re.compile(r"პირადი\s+ნომ|საიდენ[ტთ]იფიკაციო\s+(?:ნომ|კოდ)")
    _NAME_KEY = re.compile(r"(?<!და)სახელი|გვარი|მფლობელ|დამკვეთ|მაძიებ|გამწევი\s+პირ|განმცხადებ")

    # ── dictionaries ──
    def permit_types(self) -> dict:
        """The permit / object-type tree, flattened: id, title, parent_id, leaf, path. Only LEAF
        ids filter the lists. Cached 1 h."""
        hit = self._long.get("types")
        if hit:
            return hit
        data, err = self._api("GetPermitTypeTree")
        if err:
            return err
        items = []

        def walk(nodes, parent, path):
            for n in nodes or []:
                if not isinstance(n, dict):
                    continue
                kids = n.get("childrenPermitTypes") or []
                title = str(n.get("title") or "").strip()
                here = path + [title]
                items.append({"id": n.get("id"), "title": title, "parent_id": parent,
                              "leaf": not kids, "path": " > ".join(here)})
                walk(kids, n.get("id"), here)
        walk(data if isinstance(data, list) else [], None, [])
        if not items:
            return _err("tcsa.gov.ge: the permit-type tree is empty (layout changed)", "layout_changed")
        return self._long.put("types", self._out(
            url=self.BASE + "/agencyanswers", total=len(items), items=items,
            note="pass a LEAF id as permit_type_id / object_type_id; a parent id matches nothing"))

    def regions(self) -> dict:
        """Regions and municipalities (dictionary ids accepted by `region` / `city`). Cached 1 h."""
        hit = self._long.get("regions")
        if hit:
            return hit
        out = {}
        for key, type_id in (("regions", self.DICT_REGION), ("municipalities", self.DICT_MUNICIPALITY)):
            data, err = self._api(f"GetAllDictionary?DictionaryTypeId={type_id}")
            if err:
                return err
            rows = [{"id": r.get("id"), "name": str(r.get("typesName") or "").strip(),
                     **({"region_id": r.get("dictionaryId")} if key == "municipalities" else {})}
                    for r in (data or []) if isinstance(r, dict)]
            if not rows:
                return _err(f"tcsa.gov.ge: dictionary {type_id} is empty (layout changed)",
                            "layout_changed")
            out[key] = rows
        return self._long.put("regions", self._out(url=self.BASE + "/agencyanswers", **out))

    def _api(self, path: str, json_body=None):
        """-> (data, error). TCSA wraps answers as {success, errors, data}."""
        doc, err = self._json(f"{self.BASE}/api/{path}", json_body=json_body)
        if err:
            return None, err
        if not isinstance(doc, dict) or "success" not in doc:
            return None, _err("tcsa.gov.ge: unexpected answer shape", "layout_changed")
        if not doc.get("success"):
            msgs = "; ".join(str((e or {}).get("message") or "")[:120] for e in doc.get("errors") or []
                             if isinstance(e, dict))
            code = "not_found" if "not found" in msgs.lower() else "api_error"
            return None, _err(f"tcsa.gov.ge: {msgs or 'the API reported a failure'}", code)
        return doc.get("data"), None

    def _dict_id(self, kind: str, value, label: str):
        text = str(value if value is not None else "").strip()
        if not text:
            return None, None
        if re.fullmatch(r"\d+", text):
            return int(text), None
        d = self.regions()
        if "error" in d:
            return None, d
        low = text.lower()
        exact = [r for r in d[kind] if r["name"].lower() == low]
        hits = exact or [r for r in d[kind] if low in r["name"].lower()]
        if len(hits) == 1:
            return hits[0]["id"], None
        if not hits:
            return None, _err(f"tcsa.gov.ge: unknown {label} '{text}' - see regions()", "bad_input")
        return None, _err(f"tcsa.gov.ge: {label} '{text}' is ambiguous - pass an id", "ambiguous",
                          candidates=hits[:20])

    # ── lists ──
    def permits_search(self, case_no="", permit_type_id=None, region="", city="", cadastral_code="",
                       object_name="", address="", date_from="", date_to="", page: int = 1,
                       limit: int = 20, include_personal: bool = False, status="") -> dict:
        """Public case list of the agency ("agency answers"): construction-permit stages and
        object registrations, newest first. Every filter is optional (no filter = the newest
        cases). `city` = municipality (id or name), `cadastral_code` = substring match,
        `date_from` / `date_to` = application date, `status` = approved | refused | conditional |
        finished | in_progress | deficient | unexamined | void or status ids ("3,8")."""
        return self._list(False, case_no, permit_type_id, region, city, cadastral_code, object_name,
                          address, date_from, date_to, page, limit, include_personal, status)

    def object_register(self, case_no="", object_type_id=None, region="", city="", cadastral_code="",
                        object_name="", address="", date_from="", date_to="", page: int = 1,
                        limit: int = 20, include_personal: bool = False, status="") -> dict:
        """Register of high-risk technical objects (lifts, escalators, cranes, boilers, pressure
        vessels, cableways ...). Same filters as permits_search; `object_type_id` is a leaf id of
        permit_types()."""
        return self._list(True, case_no, object_type_id, region, city, cadastral_code, object_name,
                          address, date_from, date_to, page, limit, include_personal, status)

    def _list(self, register, case_no, type_id, region, city, cadastral_code, object_name, address,
              date_from, date_to, page, limit, include_personal, status) -> dict:
        try:
            page, limit = int(page), int(limit)
        except (TypeError, ValueError):
            return _err("page and limit must be integers", "bad_input")
        if page < 1 or limit < 1:
            return _err("page and limit must be >= 1", "bad_input")
        limit = min(limit, self.MAX_LIMIT)
        filters = []

        def add(field, value, kind="string", greater=False):
            filters.append({"fieldName": field, f"{kind}Value": value, "dynamic": False,
                            "greaterDateTime": greater})
        case_no = str(case_no if case_no is not None else "").strip()
        if case_no:
            if len(case_no) > 40:
                return _err("case_no is too long", "bad_input")
            add("caseNumber", case_no)
        for label, value, field in (("object_name", object_name, "ObjectName"),
                                    ("address", address, "Address")):
            value = str(value or "").strip()
            if value:
                if len(value) < 3:
                    return _err(f"{label} needs at least 3 characters", "bad_input")
                add(field, value)
        reg_id, err = self._dict_id("regions", region, "region")
        if err:
            return err
        mun_id, err = self._dict_id("municipalities", city, "city (municipality)")
        if err:
            return err
        if reg_id:
            add("Region", f"-{reg_id}-")
        if mun_id:
            add("City", f"-{mun_id}-")
        d1, d2 = _parse_date(date_from), _parse_date(date_to)
        if (date_from and not d1) or (date_to and not d2):
            return _err(f"date_from / date_to: invalid date - {_DATE_HELP}", "bad_input")
        if d1 and d2 and d1 > d2:
            return _err("date_from is after date_to", "bad_input")
        if d1:
            add("CreateDate", f"{d1.isoformat()}T00:00:00.000Z", "dateTime", True)
        if d2:
            add("CreateDate", f"{(d2 + timedelta(days=1)).isoformat()}T00:00:00.000Z", "dateTime")
        body = {"pageSize": limit, "page": page - 1, "sort": [{"fieldName": "CreateDate", "desc": True}],
                "filter": filters, "caseFileInspectFileFileFilters": {},
                "caseFileSertificatFileFilters": {}}
        if register:
            body["MoveCaseToAgencyRegisterByExpert"] = True
        else:
            body.update(CreteByExpert=False, hideStatus=1)
        if type_id not in (None, ""):
            if not re.fullmatch(r"\d{1,7}", str(type_id).strip()):
                return _err("the type id must be a number from permit_types()", "bad_input")
            body["permitTypeId"] = int(str(type_id).strip())
        cad_in = str(cadastral_code or "").strip()
        if cad_in:
            cad = re.sub(r"\s", "", cad_in)
            if not re.fullmatch(r"\d{2}(\.\d{1,3}){1,6}[ა-ჰ]?", cad):
                return _err("cadastral_code must look like 01.10.13.025.001 (a prefix such as "
                            "01.10.13 is accepted)", "bad_input")
            body["cadastralCode"] = cad
        statuses, err = self._statuses(status)
        if err:
            return err
        if statuses:
            body["statuses"] = statuses
        data, err = self._api("GetAllCasePublic", json_body=body)
        if err:
            return err
        if not isinstance(data, dict) or "result" not in data:
            return _err("tcsa.gov.ge: the list answer has no 'result' (layout changed)",
                        "layout_changed")
        rows = [r for r in data.get("result") or [] if isinstance(r, dict)]
        total = data.get("totalCount")
        total = int(total) if isinstance(total, (int, float)) else None
        items = [self._case(r, include_personal) for r in rows]
        total_pages = math.ceil(total / limit) if total else 0
        out = self._out(
            url=self.BASE + ("/objectregistry" if register else "/agencyanswers"),
            register="object_register" if register else "agency_answers",
            total=total, page=page, page_size=limit, total_pages=total_pages,
            has_more=bool(total and page < total_pages), count=len(items), items=items,
            period_note=("date_from / date_to filter the application date; the public list starts "
                         "in 2026 - older cases are not shown"))
        if type_id not in (None, "") and not total:
            out["note"] = ("0 rows: check that the type id is a LEAF of permit_types() - a parent id "
                           "matches nothing")
        if include_personal:
            out["personal_data_warning"] = PERSONAL_DATA_WARNING
        return out

    def _statuses(self, status):
        text = str(status if status is not None else "").strip().lower()
        if not text:
            return None, None
        if text in self.STATUS_ALIASES:
            return list(self.STATUS_ALIASES[text]), None
        if re.fullmatch(r"\d+(\s*,\s*\d+)*", text):
            ids = [int(x) for x in re.split(r"\s*,\s*", text)]
            if all(i in self.STATUS_LABELS for i in ids):
                return ids, None
        return None, _err("status must be one of " + ", ".join(self.STATUS_ALIASES) +
                          " or status ids such as '3,8'", "bad_input")

    @staticmethod
    def _day(value) -> str:
        return str(value)[:10] if value else ""

    def _case(self, r: dict, include_personal: bool) -> dict:
        """Whitelisted row: object data always; applicant identity only on request."""
        cid = r.get("id")
        status = r.get("status")
        item = self._item(
            id=cid, case_id=cid, source=self.SOURCE,
            url=f"{self.BASE}/caseinfo?id={cid}",
            number=str(r.get("caseNumber") or "").strip(), case_number=str(r.get("caseNumber") or "").strip(),
            title=str(r.get("permitTypeTitle") or "").strip(),
            permit_type_id=r.get("permitTypeId"), permit_type=str(r.get("permitTypeTitle") or "").strip(),
            request=_scrub(str(r.get("request") or "").strip(), include_personal),
            status=status, status_label=self.STATUS_LABELS.get(status, ""),
            date=self._day(r.get("createDate")), deadline=self._day(r.get("dedline")),
            finished=self._day(r.get("finishDate")),
            finished_with_condition=bool(r.get("finishedWithCondition")),
            condition_deadline=self._day(r.get("conditionDeadline")),
            term_of_permit=self._day(r.get("termOfPermitDate")),
            region=str(r.get("regionsNames") or "").strip(),
            municipality=str(r.get("citysNames") or "").strip(),
            council=str(r.get("councilsNames") or "").strip(),
            settlement=str(r.get("populatedAreasNames") or "").strip(),
            cadastral_codes=[c for c in re.split(r"[$;,\s]+", str(r.get("cadastralCode") or "")) if c],
            object_name=_scrub(str(r.get("objectName") or "").strip(), include_personal),
            address=_scrub(str(r.get("address") or "").strip(), include_personal),
            object_registry_id=str(r.get("objectRegistryID") or "").strip() or None,
            doc_type="tcsa_case")
        name = str(r.get("requesterName") or "").strip()
        if name:
            if _looks_legal_entity(name):
                item["applicant"], item["applicant_kind"] = name, "legal_entity"
            elif include_personal:
                item["applicant"], item["applicant_kind"] = name, "natural_person_or_unknown"
                item["match"] = "name_only"
            else:
                item["applicant"], item["applicant_withheld"] = None, True
        details, withheld = {}, 0
        for d in r.get("caseDetails") or []:
            if not isinstance(d, dict):
                continue
            key, value = str(d.get("key") or "").strip(), str(d.get("value") or "").strip()
            if not key or not value:
                continue
            verdict = self._detail_verdict(key, value, include_personal)
            if verdict == "keep":
                details[key] = _scrub(value, include_personal)
            elif verdict == "raw":
                details[key] = value
            else:
                withheld += 1
        item["details"] = details
        if withheld:
            item["details_withheld"] = withheld
        return item

    def _detail_verdict(self, key: str, value: str, include_personal: bool) -> str:
        """'keep' (object data, scrubbed), 'raw' (identity data allowed out) or 'drop'."""
        if self._NEVER_KEY.search(key) or _EMAIL_RE.search(value):
            return "drop"
        if self._ID_KEY.search(key):
            digits = re.sub(r"\D", "", value)
            if len(digits) == 9 and "პირადი" not in key:
                return "raw"                       # a company's identification code
            return "raw" if include_personal else "drop"
        if self._NAME_KEY.search(key):
            if _looks_legal_entity(value):
                return "raw"
            return "raw" if include_personal else "drop"
        return "keep"

    # ── agency documents of one case ──
    def case_decisions(self, case_id) -> dict:
        """Documents the AGENCY issued in a case (order, refusal, deficiency letter, extension of
        the term, annexes) with their PDF links. Applicant uploads - identity documents, powers of
        attorney, applications, project files - are never listed; only their count is reported.
        `case_id` is the `case_id` of a list row (the id in /caseinfo?id=N), not the case number."""
        text = str(case_id if case_id is not None else "").strip()
        if not re.fullmatch(r"\d{1,9}", text):
            return _err("case_id must be the numeric id of a list row (not the case number)",
                        "bad_input")
        data, err = self._api(f"GetAllCaseSharedFileByCaseID?CaseId={text}")
        url = f"{self.BASE}/caseinfo?id={text}"
        if err:
            err["url"] = url
            return err
        if not isinstance(data, list):
            return _err("tcsa.gov.ge: the file list has an unexpected shape", "layout_changed", url=url)
        items, other = [], 0
        for f in data:
            if not isinstance(f, dict):
                continue
            if not self._agency_issued(f):
                other += 1
                continue
            link = self._file_url(f.get("path"))
            if not link:
                other += 1
                continue
            ext = str(f.get("ext") or "").lower().lstrip(".")
            items.append(self._item(
                id=f.get("id"), source=self.SOURCE, case_id=int(text),
                title=str(f.get("name") or "").strip(),
                number=str(f.get("documentNumber") or "").strip(),
                date=self._day(f.get("createdAt")), signed=bool(f.get("documentSignedUserFullName")),
                document_type_code=f.get("documentType"), file_type=ext or None,
                url=link, pdf_url=link if ext == "pdf" or link.lower().endswith(".pdf") else None,
                case_url=url, doc_type="tcsa_agency_document"))
        items.sort(key=lambda x: x["date"])
        return self._out(
            url=url, case_id=int(text), total=len(items), count=len(items), items=items,
            other_files_withheld=other,
            note=("Only files the agency itself produced as case documents are listed (internal = "
                  "true and a document type set). Drafts and everything the applicant uploaded are "
                  "not listed. `signed` = the file carries an electronic signature of an official. "
                  "Read a PDF with the PDF tools."))

    @staticmethod
    def _agency_issued(f: dict) -> bool:
        """Strict whitelist: produced by the agency (internal), a real document type (0 = upload
        or draft), not secret."""
        return (f.get("internal") is True and f.get("documentType") not in (0, None, "")
                and not f.get("isSecretDoc") and bool(f.get("path")))

    def _file_url(self, path) -> Optional[str]:
        parts = urllib.parse.urlsplit(str(path or "").strip())
        if parts.netloc.lower() not in ("tcsa.gov.ge", "www.tcsa.gov.ge") or \
                not parts.path.startswith("/api/Files/"):
            return None
        return self.BASE + urllib.parse.quote(urllib.parse.unquote(parts.path), safe="/()")


# ══════════════════════════════════════════════════════════════════
#  kutaisi.gov.ge
# ══════════════════════════════════════════════════════════════════

class KutaisiDocumentsAPI(_Base):
    """kutaisi.gov.ge - legal acts of Kutaisi City Council (საკრებულო) and City Hall (მერია).

    ``GET /documents/searchDocument?document_type=&document_mimgebi=&gancxadebis_nomeri=
    &migebis_tarigi=&page=N`` (HTML, 16 rows per page, newest first, no total - only the last page
    number). Empty value = all ("ALL" returns nothing). The page's free-text box shares the
    name `document_type` with the type list and returned nothing in tests - not offered.
    Also ``council_sessions(page)`` (the `/sakrebulos_sxdomebi` session list) and
    ``council_session(session_id)`` (one page's agenda text + host-locked PDF links under
    `/public/storage/...`, titles/URLs only): paged list only, no free-text search claim.
    """

    BASE = "https://kutaisi.gov.ge"
    SOURCE = "kutaisi.gov.ge"
    BODY = "ქალაქ ქუთაისის მუნიციპალიტეტი"
    KIND = "municipality"
    BINDING = "municipal legal act (PDF as published by the municipality)"
    PAGE_SIZE = 16
    BODIES = {"council": "17", "city_hall": "23"}
    SESSIONS_PATH = "/sakrebulos_sxdomebi"
    SESSION_PATH = "/open_sakrebulos_sxdomebi"
    SESSION_PAGE_SIZE = 6
    SESSION_HOSTS = ("kutaisi.gov.ge", "www.kutaisi.gov.ge")

    def types(self) -> dict:
        """Live lists of document types and issuing bodies from the search form. Cached 1 h."""
        hit = self._long.get("types")
        if hit:
            return hit
        html, err = self._get(self._url("", "", "", "", 1))
        if err:
            return err
        out = {}
        for key, name in (("doc_types", "document_type"), ("bodies", "document_mimgebi")):
            m = re.search(r'<select[^>]*name="' + name + r'"[^>]*>(.*?)</select>', html, re.S)
            rows = [{"id": v, "name": _clean(t)} for v, t in
                    re.findall(r'<option[^>]*value="(\d+)"[^>]*>([^<]*)', m.group(1) if m else "")]
            if not rows:
                return _err(f"kutaisi.gov.ge: the '{name}' list was not found", "layout_changed")
            out[key] = rows
        return self._long.put("types", self._out(
            url=self.BASE + "/documents/searchDocument", body_aliases=dict(self.BODIES), **out))

    def _url(self, doc_type, body, number, day, page) -> str:
        return self.BASE + "/documents/searchDocument?" + urllib.parse.urlencode({
            "document_type": doc_type, "document_mimgebi": body, "gancxadebis_nomeri": number,
            "migebis_tarigi": day, "page": page})

    def search(self, doc_type="", body="", number="", date="", page: int = 1) -> dict:
        """One page (16 rows) of acts. doc_type = id or Georgian name from types() (21
        განკარგულება, 24 ბრძანება, 28 დადგენილება, 54 ოქმი, 57 ბიუჯეტი ...); body = council |
        city_hall | id; number = the act's number (exact); date = adoption date."""
        try:
            page = int(page)
        except (TypeError, ValueError):
            return _err("page must be an integer >= 1", "bad_input")
        if page < 1:
            return _err("page must be an integer >= 1", "bad_input")
        body_text = str(body or "").strip().lower()
        body_id = self.BODIES.get(body_text, body_text)
        type_id = str(doc_type or "").strip()
        if (type_id and not type_id.isdigit()) or (body_id and not body_id.isdigit()):
            t = self.types()
            if "error" in t:
                return t
            if type_id and not type_id.isdigit():
                hit = [r for r in t["doc_types"] if r["name"].lower() == type_id.lower()]
                if not hit:
                    return _err(f"unknown doc_type '{type_id}' - see types()", "bad_input",
                                candidates=t["doc_types"])
                type_id = hit[0]["id"]
            if body_id and not body_id.isdigit():
                hit = [r for r in t["bodies"] if body_id in r["name"].lower()]
                if len(hit) != 1:
                    return _err("body must be council, city_hall or an id from types()", "bad_input")
                body_id = hit[0]["id"]
        number = str(number if number is not None else "").strip()
        if len(number) > 30:
            return _err("number is too long", "bad_input")
        day = ""
        if date:
            d = _parse_date(date)
            if not d:
                return _err(f"date: invalid date - {_DATE_HELP}", "bad_input")
            day = d.isoformat()
        url = self._url(type_id, body_id, number, day, page)
        hit = self._cache.get(url)
        if hit:
            return hit
        html, err = self._get(url)
        if err:
            return err
        start = html.find("<tbody")
        if start < 0 or 'name="document_mimgebi"' not in html:
            return _err("kutaisi.gov.ge: the result table was not found (layout changed)",
                        "layout_changed", url=url)
        tbody = html[start:html.find("</tbody", start)]
        items = []
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", tbody, re.S):
            cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
            link = re.search(r'<a[^>]*href="([^"]+)"', cells[0]) if cells else None
            if len(cells) < 6 or not link:
                continue
            href = self._abs(self.BASE, link.group(1))
            pdf = href if href.lower().split("?")[0].endswith(".pdf") else None
            items.append(self._item(
                source=self.SOURCE, title=_clean(cells[0]), number=_clean(cells[1]),
                doc_type=_clean(cells[2]), date=self._us_date(_clean(cells[3])),
                published=self._us_date(_clean(cells[4])), issuer=_clean(cells[5]),
                url=href, pdf_url=pdf))
        pages = [int(p) for p in re.findall(r"[?&](?:amp;)?page=(\d+)", html)]
        last = max(pages + [page if items else 0])
        out = self._out(url=url, page=page, page_size=self.PAGE_SIZE, total=None, total_pages=last,
                        total_note="the site shows no total - only the last page number",
                        has_more=page < last, count=len(items), items=items)
        if not items:
            out["note"] = ("no rows on this page - either nothing matches or the page is past the "
                           "end" if page > 1 else "nothing matches these filters")
        return self._cache.put(url, out)

    @staticmethod
    def _us_date(text: str) -> str:
        """The site prints MM/DD/YYYY."""
        try:
            return datetime.strptime(text.strip(), "%m/%d/%Y").date().isoformat()
        except ValueError:
            return text.strip()

    @staticmethod
    def _session_href(href: str, base: str) -> Optional[str]:
        """Absolute host-locked kutaisi.gov.ge URL; None for another host / bad URL."""
        url = urllib.parse.urljoin(base, _html_lib.unescape(href or ""))
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https"):
            return None
        if (parts.hostname or "").lower() not in KutaisiDocumentsAPI.SESSION_HOSTS:
            return None
        return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                                        parts.query, ""))

    def council_sessions(self, page: int = 1) -> dict:
        """One page (6 items) of Kutaisi City Council sessions
        (`GET /sakrebulos_sxdomebi?page=N`, 19 pages on the live site).

        Items: id, title, date (ISO), url (`/open_sakrebulos_sxdomebi/{id}`), source,
        authority metadata and the municipality warning. Links to another host or a
        non-numeric session id are rejected (host lock + numeric id validation).
        The site has NO free-text search for sessions — this is a paged list only.
        """
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            return _err("page must be an integer >= 1", "bad_input")
        url = (self.BASE + self.SESSIONS_PATH
               + (f"?page={page}" if page > 1 else ""))
        hit = self._cache.get(url)
        if hit:
            return hit
        html, err = self._get(url)
        if err:
            return err
        items, seen = [], set()
        for block in re.split(
                r'<div[^>]*class="[^"]*\bnews-block-two\b[^"]*"[^>]*>',
                html)[1:]:
            tm = re.search(
                r'<h3[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
            if not tm:
                continue
            href = self._session_href(tm.group(1), url)
            if not href:
                continue
            path = urllib.parse.urlsplit(href).path
            m = re.fullmatch(r"/open_sakrebulos_sxdomebi/(\d+)", path)
            if not m:
                continue
            sid = str(int(m.group(1)))
            if sid == "0" or sid in seen:
                continue
            seen.add(sid)
            title = _scrub(_clean(tm.group(2)))
            if not title:
                continue
            dm = re.search(r'class="post-date"[^>]*>([^<]*)<', block)
            date_text = _clean(dm.group(1)) if dm else ""
            parsed_date = _parse_date(date_text)
            date_iso = parsed_date.isoformat() if parsed_date else date_text
            items.append(self._item(
                source=self.SOURCE, id=sid, title=title, date=date_iso, url=href,
                pdf_url=None, doc_type="council session"))
        pages = [int(n) for n in re.findall(r"[?&](?:amp;)?page=(\d+)", html)]
        last = max(pages + [page if items else 0])
        if not items and (page == 1 or
                          ("pagination" not in html and "open_sakrebulos_sxdomebi" not in html)):
            return _err("kutaisi.gov.ge: no council sessions parsed (layout changed)",
                        "layout_changed", url=url)
        out = self._out(
            url=url, page=page, page_size=self.SESSION_PAGE_SIZE, total=None,
            total_pages=last,
            total_note="the site shows no total - only the last page number",
            has_more=page < last, count=len(items), items=items,
            note=("the site offers no free-text search for council sessions - this is "
                  "a paged list only; call council_session(session_id) for the agenda "
                  "text and PDF links"))
        if not items:
            out["note"] = (f"no council sessions on this page - page {page} may be past "
                           "the last page")
        return self._cache.put(url, out)

    def council_session(self, session_id) -> dict:
        """One Kutaisi City Council session page
        (`GET /open_sakrebulos_sxdomebi/{id}`): title, date, agenda plain text and
        PDF links under `/public/storage/...` (titles/URLs only — never downloaded or
        parsed). ``session_id`` must be the numeric id returned by council_sessions();
        every link is host-locked to kutaisi.gov.ge. No free-text search claim.
        """
        if isinstance(session_id, bool):
            return _err("session_id must be a numeric id from council_sessions()",
                        "bad_input")
        raw = str(session_id if session_id is not None else "").strip()
        if not re.fullmatch(r"\d{1,10}", raw) or int(raw) < 1:
            return _err(f"session_id must be a numeric id from council_sessions(), "
                        f"got {session_id!r}", "bad_input")
        sid = str(int(raw))
        url = f"{self.BASE}{self.SESSION_PATH}/{sid}"
        hit = self._cache.get(url)
        if hit:
            return hit
        html, err = self._get(url)
        if err:
            return err
        start = html.find('<div class="blogs-detail">')
        if start < 0:
            start = html.find('id="sizeThis"')
        if start < 0:
            return _err("kutaisi.gov.ge: session detail block not found "
                        "(layout changed)", "layout_changed", url=url)
        ends = [p for p in (html.find('<div class="sidebar-side', start),
                            html.find("<aside", start)) if p > start]
        block = html[start:min(ends)] if ends else html[start:]
        tm = re.search(r"<h3[^>]*>(.*?)</h3>", block, re.S)
        if not tm:
            return _err("kutaisi.gov.ge: session title not found (layout changed)",
                        "layout_changed", url=url)
        title = _scrub(_clean(tm.group(1)))
        if not title:
            return _err("kutaisi.gov.ge: empty session title (layout changed)",
                        "layout_changed", url=url)
        dm = (re.search(r'class="post-date"[^>]*>([^<]*)<', block)
              or re.search(r'class="post-date"[^>]*>([^<]*)<', html))
        date_text = _clean(dm.group(1)) if dm else ""
        parsed_date = _parse_date(date_text)
        date_iso = parsed_date.isoformat() if parsed_date else date_text
        am = re.search(r'<div class="text">(.*?)</div>\s*(?:<ul\b|<!--post-share-options-->)',
                       block, re.S)
        if not am:
            am = re.search(r'<div class="text">(.*?)</div>', block, re.S)
        if not am:
            return _err("kutaisi.gov.ge: session agenda text not found "
                        "(layout changed)", "layout_changed", url=url)
        lines = [re.sub(r"[ \t\xa0]+", " ", ln).strip()
                 for ln in _html_to_text(am.group(1)).splitlines()]
        agenda = _scrub("\n".join(ln for ln in lines if ln))
        docs, seen = [], set()
        for m in re.finditer(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S):
            href = _html_lib.unescape(m.group(1)).strip()
            if not href:
                continue
            doc_url = self._session_href(href, url)
            if not doc_url:
                continue
            path = urllib.parse.urlsplit(doc_url).path
            if not path.startswith("/public/storage/") or \
                    not path.lower().endswith(".pdf"):
                continue
            if doc_url in seen:
                continue
            seen.add(doc_url)
            label = _scrub(_clean(m.group(2))) or urllib.parse.unquote(
                path.rsplit("/", 1)[-1])
            docs.append({"title": label, "url": doc_url})
        out = self._out(
            url=url, source_url=url, session_id=sid, title=title, date=date_iso,
            agenda=agenda, documents=docs, count=len(docs),
            note=("agenda text and PDF links only - PDFs are not downloaded or parsed; "
                  "session links are host-locked to kutaisi.gov.ge; the site offers no "
                  "free-text search for sessions"))
        return self._cache.put(url, out)


# ══════════════════════════════════════════════════════════════════
#  poti.gov.ge
# ══════════════════════════════════════════════════════════════════

class PotiDocumentsAPI(_Base):
    """poti.gov.ge (WordPress REST API): the municipality's uploaded PDF documents (council
    ordinances, mayor's orders, privatisation and auction acts, budgets ...) and its pages, by text.

    ``GET /wp-json/wp/v2/media?mime_type=application/pdf&search=&per_page=&page=`` and
    ``/wp-json/wp/v2/pages?search=``; the exact total is in the ``X-WP-Total`` header. The search
    matches titles / file names (and page text for kind=page), not the text inside the PDFs.
    """

    BASE = "https://poti.gov.ge"
    SOURCE = "poti.gov.ge"
    BODY = "ქალაქ ფოთის მუნიციპალიტეტი"
    KIND = "municipality"
    BINDING = "municipal document (PDF as published by the municipality)"
    MAX_LIMIT = 50

    def _get_h(self, url: str):
        """-> (status, headers dict, text). Own tiny GET because the total is a response header."""
        self._wait_rate_limit()
        req = urllib.request.Request(url, headers={"User-Agent": self.UA, "Accept": "application/json",
                                                   "Accept-Language": "ka,en;q=0.9"})
        try:
            with urllib.request.urlopen(req, timeout=self.TIMEOUT) as resp:
                return resp.status, dict(resp.headers.items()), resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            try:
                detail = e.read().decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                detail = ""
            return e.code, dict(e.headers.items()) if e.headers else {}, detail
        except Exception as e:  # noqa: BLE001 - network failure
            return 0, {}, f"ERROR: {e}"

    def search(self, query, page: int = 1, limit: int = 20, kind: str = "pdf") -> dict:
        """Documents (kind="pdf", default) or site pages (kind="page") whose title matches
        `query` (>= 2 characters), newest first; limit <= 50; exact `total`."""
        query = str(query or "").strip()
        if len(query) < 2:
            return _err("query needs at least 2 characters", "bad_input")
        kind = str(kind or "pdf").strip().lower()
        if kind not in ("pdf", "page"):
            return _err("kind must be 'pdf' or 'page'", "bad_input")
        try:
            page, limit = int(page), int(limit)
        except (TypeError, ValueError):
            return _err("page and limit must be integers", "bad_input")
        if page < 1 or limit < 1:
            return _err("page and limit must be >= 1", "bad_input")
        limit = min(limit, self.MAX_LIMIT)
        if kind == "pdf":
            params = {"mime_type": "application/pdf", "search": query, "per_page": limit,
                      "page": page, "_fields": "id,date,title,source_url,post,link"}
            url = f"{self.BASE}/wp-json/wp/v2/media?" + urllib.parse.urlencode(params)
        else:
            params = {"search": query, "per_page": limit, "page": page,
                      "_fields": "id,date,modified,title,link,excerpt"}
            url = f"{self.BASE}/wp-json/wp/v2/pages?" + urllib.parse.urlencode(params)
        hit = self._cache.get(url)
        if hit:
            return hit
        status, headers, text = self._get_h(url)
        if status == 0:
            return _err(f"poti.gov.ge: {text[:200]}", "network_error")
        if status == 400 and "rest_post_invalid_page_number" in text:
            return _err(f"poti.gov.ge: page {page} is past the last page", "bad_input", url=url)
        if status != 200:
            return _err(f"poti.gov.ge: HTTP {status}", "http_error", http_status=status, url=url)
        try:
            rows = json.loads(text)
        except ValueError:
            rows = None
        if not isinstance(rows, list):
            return _err("poti.gov.ge: the answer is not a JSON list (layout changed or blocked)",
                        "layout_changed", url=url)
        low = {k.lower(): v for k, v in headers.items()}

        def header_int(name):
            try:
                return int(low.get(name, ""))
            except (TypeError, ValueError):
                return None
        total, total_pages = header_int("x-wp-total"), header_int("x-wp-totalpages")
        items = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            title = _clean((r.get("title") or {}).get("rendered") if isinstance(r.get("title"), dict)
                           else r.get("title"))
            if kind == "pdf":
                src = str(r.get("source_url") or "")
                if not src:
                    continue
                items.append(self._item(
                    id=r.get("id"), source=self.SOURCE, title=title, date=str(r.get("date") or "")[:10],
                    url=src, pdf_url=src, attachment_page=r.get("link") or None,
                    parent_post_id=r.get("post") or None, doc_type="pdf"))
            else:
                excerpt = (r.get("excerpt") or {}).get("rendered") if isinstance(r.get("excerpt"), dict) else ""
                items.append(self._item(
                    id=r.get("id"), source=self.SOURCE, title=title, date=str(r.get("date") or "")[:10],
                    modified=str(r.get("modified") or "")[:10], url=str(r.get("link") or ""),
                    excerpt=_scrub(_html_to_text(excerpt or "").strip())[:500], doc_type="page"))
        out = self._out(url=url, query=query, result_kind=kind, total=total, page=page, page_size=limit,
                        total_pages=total_pages,
                        has_more=bool(total_pages and page < total_pages), count=len(items), items=items,
                        note=("the search matches titles / file names, not the text inside the PDFs "
                              "- read a PDF with the PDF tools"))
        return self._cache.put(url, out)


# ══════════════════════════════════════════════════════════════════
#  live self-test
# ══════════════════════════════════════════════════════════════════

def _selftest() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    failed = []

    def check(name, ok, detail=""):
        print(f"CHECK {'ok  ' if ok else 'FAIL'} {name}" + (f" - {detail}" if detail else ""))
        if not ok:
            failed.append(name)

    def no_personal(obj) -> bool:
        text = json.dumps(obj, ensure_ascii=False)
        return not _PN_RE.search(text) and not _EMAIL_RE.search(text)

    ea = EAuctionAPI()
    f = ea.filters()
    check("eauction filters", "error" not in f and len(f.get("sellers", [])) > 30
          and len(f.get("cities", [])) > 50, f.get("error", f"{len(f.get('sellers', []))} sellers"))
    r = ea.search(seller="9231", status="sold")
    check("eauction search: Kutaisi City Hall, sold", "error" not in r and r.get("total", 0) > 100
          and len(r.get("items", [])) > 0, r.get("error", f"total {r.get('total')}"))
    check("eauction search carries no personal numbers / e-mails", no_personal(r.get("items", [])))
    lot_id = (r.get("items") or [{}])[0].get("lot_id")
    r2 = ea.search(seller="ქუთაისის მერია", status="sold", page=2)
    check("eauction page 2 by seller name", "error" not in r2 and r2.get("page") == 2
          and r2.get("items") and r2["items"][0]["lot_id"] != lot_id, r2.get("error", ""))
    r3 = ea.search(cadastral_code="03.05.22.549")
    check("eauction quick search by cadastral code", "error" not in r3 and r3.get("total", 0) >= 1,
          r3.get("error", f"total {r3.get('total')}"))
    lot = ea.lot(lot_id) if lot_id else {"error": "no lot id"}
    check("eauction lot card", "error" not in lot and lot.get("number") and lot.get("start_price")
          and lot.get("seller", {}).get("kind") == "organisation" and "phone" not in json.dumps(lot),
          lot.get("error", f"{lot.get('number')} / {lot.get('status')} / files {len(lot.get('files', []))}"))
    check("eauction unknown lot -> not_found", ea.lot(999999999).get("error_code") == "not_found")
    rp = ea.search(seller="48", status="all_finished")
    plot = ea.lot(rp["items"][0]["lot_id"]) if rp.get("items") else {}
    check("eauction private seller withheld by default",
          "error" not in rp and (not plot or plot.get("seller", {}).get("withheld") is True
                                 or plot.get("seller", {}).get("kind") == "organisation"),
          rp.get("error", f"{rp.get('total')} private-seller lots"))

    tc = TcsaAPI()
    p = tc.permits_search(limit=10)
    check("tcsa permits list", "error" not in p and (p.get("total") or 0) > 100 and len(p["items"]) == 10,
          p.get("error", f"total {p.get('total')}"))
    check("tcsa default rows carry no personal numbers / e-mails / natural-person applicants",
          no_personal(p.get("items", [])) and all(
              i.get("applicant") is None or i.get("applicant_kind") == "legal_entity"
              for i in p.get("items", [])))
    t = tc.permit_types()
    check("tcsa permit types", "error" not in t and t.get("total", 0) > 50, t.get("error", f"{t.get('total')} nodes"))
    g = tc.regions()
    check("tcsa regions", "error" not in g and len(g.get("regions", [])) >= 10
          and len(g.get("municipalities", [])) >= 60, g.get("error", ""))
    c = tc.permits_search(city="რუსთავი", limit=5)
    check("tcsa municipality filter", "error" not in c and (c.get("total") or 0) > 0
          and all("რუსთავი" in i["municipality"] for i in c["items"]), c.get("error", f"total {c.get('total')}"))
    dts = tc.permits_search(date_from="2026-11-01", date_to="2026-11-15", limit=5)
    check("tcsa date range", "error" not in dts and (dts.get("total") or 0) > 0
          and all("2026-11-01" <= i["date"] <= "2026-11-16" for i in dts["items"]),
          dts.get("error", f"total {dts.get('total')}"))
    leaf = next((n["id"] for n in t.get("items", []) if n["leaf"] and "ახალი მშენებლობა" in n["title"]), None)
    fin = tc.permits_search(status="finished", permit_type_id=leaf, limit=5) if leaf else {"error": "no leaf"}
    check("tcsa leaf type + status", "error" not in fin and (fin.get("total") or 0) > 0,
          fin.get("error", f"type {leaf}: total {fin.get('total')}"))
    cad = next((x for i in tc.permits_search(limit=50).get("items", []) for x in i["cadastral_codes"]), None)
    if cad:
        cc = tc.permits_search(cadastral_code=cad)
        check("tcsa cadastral filter", "error" not in cc and (cc.get("total") or 0) >= 1, cc.get("error", ""))
    o = tc.object_register(limit=5)
    check("tcsa object register", "error" not in o and (o.get("total") or 0) > 1000, o.get("error", f"total {o.get('total')}"))
    case_id = (fin.get("items") or [{}])[0].get("case_id")
    dec = tc.case_decisions(case_id) if case_id else {"error": "no case"}
    check("tcsa case decisions: agency documents only", "error" not in dec and dec.get("total", 0) >= 1
          and all(i["pdf_url"] or i["url"] for i in dec["items"]),
          dec.get("error", f"{dec.get('total')} agency files, {dec.get('other_files_withheld')} withheld"))
    check("tcsa unknown case -> not_found", tc.case_decisions(99999999).get("error_code") == "not_found")

    ku = KutaisiDocumentsAPI()
    kt = ku.types()
    check("kutaisi types", "error" not in kt and len(kt.get("doc_types", [])) > 10, kt.get("error", ""))
    k = ku.search(doc_type="21", body="council")
    check("kutaisi search: council ordinances", "error" not in k and len(k.get("items", [])) == 16
          and k["items"][0]["pdf_url"] and re.fullmatch(r"\d{4}-\d{2}-\d{2}", k["items"][0]["date"])
          and k.get("total_pages", 0) > 10, k.get("error", f"last page {k.get('total_pages')}"))
    kn = ku.search(doc_type="განკარგულება", number="113")
    check("kutaisi number filter", "error" not in kn and kn.get("items")
          and all(i["number"] == "113" for i in kn["items"]), kn.get("error", ""))
    cs = ku.council_sessions()
    check("kutaisi council sessions list", "error" not in cs
          and len(cs.get("items", [])) == 6 and cs.get("total_pages", 0) >= 19
          and all(i["url"].startswith("https://kutaisi.gov.ge/open_sakrebulos_sxdomebi/")
                  for i in cs.get("items", [])),
          cs.get("error", f"items {len(cs.get('items', []))}, pages {cs.get('total_pages')}"))
    sid = (cs.get("items") or [{}])[0].get("id")
    sd = ku.council_session(sid) if sid else {"error": "no session id"}
    check("kutaisi council session detail", "error" not in sd and sd.get("title")
          and sd.get("agenda")
          and all(d["url"].startswith("https://kutaisi.gov.ge/public/storage/")
                  and d["url"].lower().endswith(".pdf") for d in sd.get("documents", [])),
          sd.get("error", f"docs {len(sd.get('documents', []))}, "
                          f"agenda {len(sd.get('agenda', ''))} chars"))

    po = PotiDocumentsAPI()
    pr = po.search("განკარგულება", limit=5)
    check("poti pdf search", "error" not in pr and (pr.get("total") or 0) > 100 and len(pr["items"]) == 5
          and pr["items"][0]["pdf_url"].lower().endswith(".pdf"), pr.get("error", f"total {pr.get('total')}"))
    pg = po.search("განკარგულება", limit=2, kind="page")
    check("poti page search", "error" not in pg and (pg.get("total") or 0) >= 1, pg.get("error", ""))
    pn = po.search("zzzqqqxxy")
    check("poti no match = total 0", pn.get("total") == 0 and pn.get("items") == [])

    print(f"\n{'FAILED: ' + ', '.join(failed) if failed else 'ALL CHECKS PASSED'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_selftest())
