#!/usr/bin/env python3
"""
business_verticals_api.py — vertical (single-sector) Georgian business sources (source adapters)
=================================================================================================
Adapters of the business-search layer (contract: ``business_common.BusinessSource``). One class =
one host; each does plain HTTP + parsing and returns ``business_common.record()`` records with
provenance. No cache, no threads, no merging here (``business_api`` does that).

A vertical source knows ONE sector. Asked for any other category it answers ``self._na(...)``
WITHOUT a request, so ``business_search(category="hotel")`` skips all of them at once.

  * Doc100Source    100doc.ge — medical and dental clinics (Next.js; the clinic list is in the page's
                    flight data). ``company()`` adds phone, e-mail, address.
  * MedicardSource  medicard.ge (MEDIBOOK) — dental, clinics, beauty, fitness and other health /
                    beauty places: the site's own public JSON API (``/api/book/``, explicitly allowed
                    by robots.txt). Phone, address, coordinates; ``company()`` adds e-mail / website.
  * KorterSource    korter.ge — construction / development companies per city (state JSON in the
                    page). ``company()`` adds the developer's website and sales phone.
  * WineGovSource   wine.gov.ge — the National Wine Agency's list of wine companies and cellars:
                    legal form, 9-digit ID code, address, website. Natural persons are left out.
  * GetWineSource   getwine.ge — an independent catalogue of 684 wineries (one page), by region.
                    ``company()`` adds the winery's website.
  * FixupSource     fixup.ge — car-service listings; only the prerendered pages are readable.

Everything below was checked live on 2026-12-16 with the honest ``business_common.UA`` (at most 5
requests per host, paced):

100doc.ge       robots.txt (User-agent: *): Allow /; Disallow /api/redirect-doctor/,
                /api/redirect-doctor-by-slug/, /api/redirect-clinic-by-slug/, /tourist/api/, /tourist/
                checkout…, /tourist/payment/, /tourist/stats …; "Content-Signal: search=yes, ai-input=yes,
                ai-train=yes". ``GET /ka/clinic/`` = 24 of 1,222 clinics, ``GET /ka/<city>/clinic/`` (+
                ``page/N/`` as the site's own pager links it) = that city. ``/ka/clinic/?page=2`` re-serves
                page 1 and ``/ka/clinic/page/2/`` is 404, so the nationwide list is page 1 only. Clinic
                page ``/ka/<city>/clinic/<slug>/`` (unknown -> 404) has a JSON-LD MedicalClinic. There is
                no dental filter: dental clinics are recognised locally (name / directions / specialties).
                Reviewers' and doctors' names are on the pages and are never returned.
medicard.ge     robots.txt (User-agent: *): Allow /; Disallow /admin, /api/, /uploads, /app$, /app/,
                /business/, /book/me, /book/appointments/, /book/*/book, /i/, /u/, /c/, /crew/, /share,
                /promo$, /promo/; "Allow: /api/book/". ``GET /api/book/businesses?category=<ID>&city=<Georgian
                town name>&q=<text>&limit=<1..200>`` -> {"businesses": [...], "mode"}; there is no offset
                and no total (the adapter asks for page*40 rows and keeps the last 40; 5 pages at most).
                ``q`` ranks rather than filters, so the adapter also matches the text locally.
                Place page ``/book/<slug>`` carries the full business in ``<script id="bp-boot">``.
korter.ge       robots.txt (User-agent: *): Disallow /redirect, /building/geo, /api/, /pyapi/, /node-api/,
                /fpm-status/, /email/, /get-email-html/, /post-email-html/, /*construction-photo-id=,
                */amp/. ``GET /samsheneblo-kompaniebi-<city>?page=N`` -> 20 developers per page and the
                exact total in ``window.INITIAL_STATE.developerListingStore``; developer page ``/<slug>``
                (unknown -> 404) -> ``developerLandingStore``. The developer's website is published only as
                a ``/redirect?...&to=<url>`` link: the adapter reads the target from the page and never
                requests /redirect. No name search on permitted paths.
wine.gov.ge     /robots.txt answers HTTP 404 (no rules). ``GET /geo/WineCompaniesAndWineries?page=N&pageSize=40``
                (93 pages of 40), ``GET /geo/Companies/SearchCompany?lotNumber=<n>&companyName=<text>&page=N
                &pageSize=40`` -> the same blocks and pager as an HTML fragment (8 rows without pageSize;
                "ჩანაწერი ვერ მოიძებნა." = none). Each block: register
                number, legal form, "საიდენტიფიკაციო კოდი", address, sometimes a website.
getwine.ge      robots.txt (User-Agent: *): "Content-Signal: search=yes, ai-input=yes, ai-train=yes"; Allow /;
                Disallow /ka/search, /en/search, /ru/search, /fr/search, /api/, /admin, /*_rsc=. ``GET
                /ka/wineries`` = all 684 wineries on one page (1.6 MB), ``?region=<slug>`` filters server-side,
                winery page ``/ka/wineries/<slug>`` (unknown -> 404) has a JSON-LD Organization. The adapter
                never sends more than one query parameter.
fixup.ge        robots.txt (User-agent: *): Allow /, /services, /category/*, /service/*, /city/* …; Disallow
                /dashboard, /admin, /chat, /api, /reset-password, /update-password, /add-listing,
                /add-service, /book, /s/. Only ``/services`` (24 of 561 cards) and ``/category/<slug>`` are
                prerendered; ``/city/<slug>`` and ``/service/<id>`` answer the JavaScript shell
                (``data-ssg="/"``) and the rest of the list comes from a client-side API, which is not
                used. So: first 24 cards, no city, no phone, no detail lookup.

Zero dependencies (stdlib only).

Usage:
    from business_verticals_api import WineGovSource, SOURCES
    WineGovSource().search(category="winery", query="ბადაგონი")
"""

import html as _html
import json
import re
import sys
import urllib.parse

from business_catalogs_api import _Catalog, _coord, _low, _resolve, _text
from business_common import CATEGORIES, CITIES, _fold, jsonld_blocks, norm_city, norm_website, resolve_category

CHECKED = "2026-12-16"
_NATURAL_FORMS = ("ფ/პ", "ი/მ", "ფ.პ", "ი.მ", "ფიზიკური პირი", "ინდივიდუალური მეწარმე")


# ── helpers ─────────────────────────────────────────────────────
def _next_flight(page: str) -> str:
    """The React flight payload of a Next.js page: every ``self.__next_f.push([1,"…"])`` chunk, decoded and joined."""
    out = []
    for m in re.finditer(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', page or "", re.S):
        try:
            out.append(json.loads('"' + m.group(1) + '"'))
        except ValueError:
            continue
    return "".join(out)


def _json_after(text: str, marker: str):
    """The JSON value that starts right after `marker` -> (value, end index) or (None, -1)."""
    i = (text or "").find(marker)
    if i < 0:
        return None, -1
    try:
        return json.JSONDecoder().raw_decode(text, i + len(marker))
    except ValueError:
        return None, -1


def _script_json(page: str, script_id: str):
    m = re.search(r'<script[^>]*\bid="' + re.escape(script_id) + r'"[^>]*>(.*?)</script>', page or "", re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except ValueError:
        return None


def _name_hit(query: str, *texts) -> bool:
    """Every word of `query` occurs in the texts (case- and script-insensitive: Georgian / Cyrillic folded)."""
    hay = _fold(" ".join(str(t or "") for t in texts))
    return all(_fold(w) in hay for w in _low(query).split())


_SITE_CITY_NAMES = {"chokhatauri": "ჩოხატაური", "kareli": "ქარელი", "lanchkhuti": "ლანჩხუთი"}


def _city_name(slug: str) -> str:
    if slug in CITIES:
        return CITIES[slug]["names"][0]
    return _SITE_CITY_NAMES.get(slug, slug.replace("-", " ").title())


_EMAIL_VALUE = re.compile(r"^[^@\s/]+@[^@\s/]+\.[^@\s/]+$", re.I)


def _email_of(value: str) -> str:
    """An e-mail address in a contact link or its visible text (scheme / mailto: stripped), else ""."""
    v = (value or "").strip()
    low = v.lower()
    if low.startswith("mailto:"):
        v = v[7:]
    elif low.startswith(("http://", "https://")):
        v = v.split("://", 1)[1]
    v = v.rstrip("/")
    return v if _EMAIL_VALUE.match(v) else ""


class _Vertical(_Catalog):
    """A single-sector source: `CATS` = the canonical categories it serves."""

    CATS = ()
    TIER = 1
    DEFAULT = True

    def _sector(self, category):
        """-> (canonical slug | "", not-applicable result | None). No category = the source's whole sector."""
        if not _low(category):
            return "", None
        slug = resolve_category(category)
        if slug in self.CATS:
            return slug, None
        return "", self._na(f"{self.HOST} lists only {' / '.join(self.CATS)} businesses - category "
                            f"{category!r} is outside it")

    def _slice(self, rows: list, page: int):
        a = (page - 1) * self.PAGE_SIZE
        return rows[a:a + self.PAGE_SIZE], a + self.PAGE_SIZE < len(rows)


# ── 100doc.ge ───────────────────────────────────────────────────
class Doc100Source(_Vertical):
    KEY = "doc100"
    HOST = "100doc.ge"
    LABEL = "100doc.ge — clinics and dental clinics"
    ACCESS = "html+jsonld"
    COVERAGE = ("Medical and dental clinics, laboratories and aesthetic clinics, ~1,200 (Batumi, Tbilisi, Kutaisi, "
                "Kobuleti, Gori and other towns)")
    GIVES = ("name", "categories", "city", "description", "phones", "emails", "address", "website")
    FILTERS = ("category", "city")
    LIMITS = (f"robots.txt checked {CHECKED} (User-agent: *): Allow /; Disallow /api/redirect-doctor/, "
              "/api/redirect-doctor-by-slug/, /api/redirect-clinic-by-slug/, /tourist/api/, /tourist/checkout*, "
              "/tourist/payment/, /tourist/stats; Content-Signal: search=yes, ai-input=yes, ai-train=yes. Only "
              "/ka/clinic/, /ka/<city>/clinic/ and the clinic page are requested. 24 clinics per page; the "
              "nationwide list is page 1 only (pass a city to page). The site has no dental filter: `dental` is "
              "matched locally inside the fetched page. No name search. Reviewers' and doctors' names are never "
              "returned; phone / e-mail / address only from company().")
    HEALTH_QUERY = {"category": "clinic", "city": "batumi"}
    BASE = "https://100doc.ge"
    PAGE_SIZE = 24
    CATS = ("clinic", "dental")
    # all 21 city slugs in the site's own sitemap on the check date (site slug = Ordo slug where both exist)
    SITE_CITIES = ("akhaltsikhe", "batumi", "borjomi", "chokhatauri", "gori", "gurjaani", "kareli", "khashuri",
                   "kobuleti", "kutaisi", "lagodekhi", "lanchkhuti", "marneuli", "poti", "rustavi", "samtredia",
                   "senaki", "tbilisi", "telavi", "zestaponi", "zugdidi")
    _DENTAL = re.compile(r"stomatolog|dent|ortodont|implantolog|სტომატ|დენტ|იმპლანტ|ორთოდონტ|стомат|дент|зуб", re.I)
    _SID = re.compile(r"^[a-z][a-z-]*/[a-z0-9][a-z0-9-]*$")

    def _city(self, city):
        if not _low(city):
            return "", None
        slug = norm_city(city) or _low(city).replace(" ", "-")
        if slug in self.SITE_CITIES:
            return slug, None
        return "", self._na(f"100doc.ge has no clinic list for city {city!r} (cities: {', '.join(self.SITE_CITIES)})")

    def _is_dental(self, c: dict) -> bool:
        name = c.get("name") if isinstance(c.get("name"), dict) else {"ka": c.get("name")}
        text = " ".join([str(v or "") for v in name.values()] + [str(x) for x in c.get("directions") or []]
                        + [str(x) for x in c.get("doctorSpecialtySlugs") or []])
        return bool(self._DENTAL.search(text))

    def _row(self, c: dict) -> dict:
        name = c.get("name") if isinstance(c.get("name"), dict) else {}
        city, slug = str(c.get("city") or ""), str(c.get("slug") or "")
        directions = [str(x) for x in c.get("directions") or [] if x]
        cats = ["clinic"] + (["dental"] if self._is_dental(c) else []) + directions[:6]
        return self._rec(f"{self.BASE}/ka/{city}/clinic/{slug}/", name.get("ka") or name.get("en") or name.get("ru"),
                         categories=cats, city=_city_name(city), description=", ".join(directions),
                         source_id=f"{city}/{slug}")

    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        n, err = self._page_no(page)
        if err:
            return err
        slug, na = self._sector(category)
        if na:
            return na
        if _low(query):
            return self._na("100doc.ge has no name search - use category / city")
        cslug, na = self._city(city)
        if na:
            return na
        if n > 1 and not cslug:
            return self._err("100doc.ge serves only page 1 of its nationwide clinic list - pass a city to read "
                             "further pages", "bad_input")
        url = f"{self.BASE}/ka/{cslug}/clinic/" if cslug else f"{self.BASE}/ka/clinic/"
        if n > 1:
            url += f"page/{n}/"
        text, err = self._get(url)
        if err:
            if err.get("error_code") == "not_found" and n > 1:        # a page past the end
                return self._result([], total=None, page=n, has_more=False, url=url,
                                    applied={"category": slug, "city": cslug})
            return err
        flight = _next_flight(text)
        clinics, end = _json_after(flight, '"clinics":')
        if not isinstance(clinics, list):
            return self._err("100doc.ge: the clinic list is not in the page data - the layout changed",
                             "layout_changed", url=url)
        m = re.match(r',"total":(\d+)', flight[end:end + 30])
        total = int(m.group(1)) if m else None
        rows = [c for c in clinics if isinstance(c, dict) and c.get("slug") and c.get("city")]
        has_more = (n * self.PAGE_SIZE < total) if total is not None and cslug else (None if cslug else False)
        note = "" if cslug else "Nationwide list: the site serves page 1 only (24 clinics); pass a city for more."
        out = self._result([self._row(c) for c in rows if slug != "dental" or self._is_dental(c)],
                           total=total, page=n, has_more=has_more, url=url,
                           applied={"category": slug or "clinic", "city": cslug}, note=note)
        if slug == "dental":
            out.update(total=None, filtered_locally=["category"], raw_rows=len(rows),
                       note=(note + " The site has no dental filter: dental clinics were picked locally from this "
                             f"page of {len(rows)} clinics (all kinds: {total}).").strip())
        return out

    def company(self, source_id: str) -> dict:
        sid = str(source_id or "").strip().strip("/")
        if not self._SID.match(sid) or sid.split("/")[0] in ("tourist", "api"):
            return self._err("source_id must be '<city>/<clinic slug>' as returned by search", "bad_input")
        city, slug = sid.split("/")
        url = f"{self.BASE}/ka/{city}/clinic/{slug}/"
        text, err = self._get(url)
        if err:
            return self._not_found(sid, url) if err.get("error_code") == "not_found" else err
        ld = next((b for b in jsonld_blocks(text) if "MedicalClinic" in (b.get("@type") if isinstance(b.get("@type"), list)
                                                                        else [b.get("@type")])), None)
        flight = _next_flight(text)
        at = flight.find('"clinic":{"clinicId"')                      # the clinic itself, not a doctor's "clinic" name
        clinic, _ = _json_after(flight[at:], '"clinic":') if at >= 0 else (None, -1)
        clinic = clinic if isinstance(clinic, dict) and clinic.get("slug") == slug else {}
        if not ld and not clinic:
            return self._err("100doc.ge: no clinic data in the page - the layout changed", "layout_changed", url=url)
        ld = ld or {}
        addr = ld.get("address") if isinstance(ld.get("address"), dict) else {}
        addresses = [a.get("ka") or a.get("en") for a in clinic.get("addresses") or [] if isinstance(a, dict)]
        name = clinic.get("name") if isinstance(clinic.get("name"), dict) else {}
        directions = [str(x) for x in (clinic.get("directions") or ld.get("medicalSpecialty") or []) if x]
        probe = {"name": name or ld.get("name"), "directions": directions,
                 "doctorSpecialtySlugs": clinic.get("doctorSpecialtySlugs")}
        rec = self._rec(url, name.get("ka") or ld.get("name"),
                        categories=["clinic"] + (["dental"] if self._is_dental(probe) else []) + directions[:8],
                        city=addr.get("addressLocality") or _city_name(city),
                        address=addr.get("streetAddress") or (addresses[0] if addresses else ""),
                        phones=list(clinic.get("phones") or []) + [ld.get("telephone")],
                        emails=clinic.get("email"), website=clinic.get("website") or "",
                        description=", ".join(directions), source_id=sid)
        return {"found": True, **rec}


# ── medicard.ge ─────────────────────────────────────────────────
class MedicardSource(_Vertical):
    KEY = "medicard"
    HOST = "medicard.ge"
    LABEL = "medicard.ge (MEDIBOOK) — dental, clinics, beauty and wellness places"
    ACCESS = "json_api"
    COVERAGE = ("Health and beauty places in 24 Georgian towns, ~5,800: dental (~950), clinics, laboratories, "
                "beauty salons, hair, nails, aesthetics, spa, fitness, optics, physiotherapy, psychology")
    GIVES = ("name", "categories", "city", "address", "phones", "lat", "lon", "emails", "website", "socials",
             "description")
    FILTERS = ("category", "city", "query")
    LIMITS = (f"robots.txt checked {CHECKED} (User-agent: *): Allow /; Disallow /admin, /api/, /uploads, /app$, /app/, "
              "/business/, /book/me, /book/appointments/, /book/*/book, /i/, /u/, /c/, /crew/, /share, /promo$, "
              "/promo/; Allow: /api/book/. Only GET /api/book/businesses (the list) and the place page /book/<slug> "
              "are requested. The API has a limit (<= 200) but no offset and no total: 40 rows per page, 5 pages at "
              "most; `q` only ranks, so a query is also matched locally over the first 200 rows. Staff, reviews "
              "and booking data are never read.")
    HEALTH_QUERY = {"category": "dental", "city": "batumi"}
    BASE = "https://medicard.ge"
    PAGE_SIZE = 40
    API_CAP = 200
    CATS = ("clinic", "dental", "beauty", "fitness")
    CANON = {"clinic": "CLINIC", "dental": "DENTAL", "beauty": "BEAUTY", "fitness": "FITNESS"}
    # the site's categories and their live kit.js labels (ka + en), reachable by their own names
    SITE_CATS = {"CLINIC": ["კლინიკა და ექიმები", "clinics and doctors", "clinics"],
                 "OTHER": ["სხვა", "other"],
                 "HAIR": ["თმა და ბარბერი", "hair and barber", "hair", "barber"], "NAILS": ["ფრჩხილები", "nails"],
                 "AESTHETIC": ["ესთეტიკა და კოსმეტოლოგია", "aesthetics and cosmetology", "aesthetic", "cosmetology"],
                 "SPA": ["სპა და მასაჟი", "spa and massage", "massage"], "OPTICS": ["ოპტიკა", "optics"],
                 "LAB": ["ლაბორატორია", "laboratory", "lab"], "MIND": ["ფსიქოლოგი", "psychology", "psychologist"],
                 "PHYSIO": ["ფიზიოთერაპია", "physiotherapy", "physio"],
                 "TATTOO": ["ტატუ და პირსინგი", "tattoo and piercing", "tattoo"]}
    # kit.js TOWN_ROWS: (Georgian name sent as `city`, the site's English name)
    TOWNS = (("თბილისი", "tbilisi"), ("ბათუმი", "batumi"), ("ქუთაისი", "kutaisi"), ("რუსთავი", "rustavi"),
             ("გორი", "gori"), ("ზუგდიდი", "zugdidi"), ("ფოთი", "poti"), ("თელავი", "telavi"),
             ("ქობულეთი", "kobuleti"), ("ახალციხე", "akhaltsikhe"), ("ოზურგეთი", "ozurgeti"),
             ("მარნეული", "marneuli"), ("გარდაბანი", "gardabani"), ("მცხეთა", "mtskheta"),
             ("სამტრედია", "samtredia"), ("ხაშური", "khashuri"), ("სენაკი", "senaki"), ("ზესტაფონი", "zestafoni"),
             ("წყალტუბო", "tskaltubo"), ("ბორჯომი", "borjomi"), ("სიღნაღი", "sighnaghi"), ("ბოლნისი", "bolnisi"),
             ("კასპი", "kaspi"), ("გურჯაანი", "gurjaani"), ("დედოფლისწყარო", "dedoplistskaro"),
             ("მესტია", "mestia"))
    # Russian forms of site towns that are not in CITIES (norm_city() already knows the rest)
    _TOWN_RU = {"гардабани": "გარდაბანი", "цхалтубо": "წყალტუბო", "болниси": "ბოლნისი",
                "каспи": "კასპი", "гурджаани": "გურჯაანი"}
    _SID = re.compile(r"^[^\s/?#&]+-[0-9a-f]{6}$")

    def _category(self, category):
        """-> (site category id | "", canonical slug | "", not-applicable | None)."""
        if not _low(category):
            return "", "", None
        kind, key = _resolve(category, self.CANON, self.SITE_CATS)
        if kind == "canon":
            return self.CANON[key], key, None
        if kind == "site":
            canon = next((slug for slug, site in self.CANON.items() if site == key), "")
            return key, canon, None
        return "", "", self._na(f"medicard.ge lists health and beauty places only - category {category!r} is "
                                "outside it")

    def _town(self, city):
        t = _low(city)
        if not t:
            return "", None
        if t in self._TOWN_RU:
            return self._TOWN_RU[t], None
        slug = {"zestaponi": "zestafoni"}.get(norm_city(t), norm_city(t)) or t
        for ka, en in self.TOWNS:
            if slug == en or t == ka:
                return ka, None
        if slug in CITIES:
            return CITIES[slug]["names"][0], None
        return "", self._na(f"medicard.ge has no town {city!r} (towns: {', '.join(en for _, en in self.TOWNS)})")

    def _row(self, b: dict, full: bool = False) -> dict:
        slug = str(b.get("slug") or b.get("id") or "")
        canon = next((k for k, v in self.CANON.items() if v == b.get("category")), "")
        kw = {}
        if full:
            ig = str(b.get("instagram") or "").strip()
            if ig and "/" not in ig:
                ig = "https://instagram.com/" + ig.lstrip("@")
            kw = {"emails": b.get("email"), "website": b.get("website") or "",
                  "socials": [x for x in (ig, b.get("facebook")) if x], "description": b.get("description") or ""}
        return self._rec(f"{self.BASE}/book/{urllib.parse.quote(slug)}", b.get("name"),
                         categories=[x for x in (canon, b.get("categoryLabel")) if x], city=b.get("city") or "",
                         address=b.get("address") or "", phones=b.get("phone"), lat=_coord(b.get("lat")),
                         lon=_coord(b.get("lng")), source_id=slug, **kw)

    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        n, err = self._page_no(page)
        if err:
            return err
        cat, canon, na = self._category(category)
        if na:
            return na
        town, na = self._town(city)
        if na:
            return na
        q = " ".join(str(query or "").split())[:80]
        if n * self.PAGE_SIZE > self.API_CAP:
            return self._err(f"medicard.ge serves at most {self.API_CAP} rows of a list (pages 1.."
                             f"{self.API_CAP // self.PAGE_SIZE}) - narrow the search by city or category", "bad_input")
        limit = self.API_CAP if q else n * self.PAGE_SIZE
        params = [(k, v) for k, v in (("q", q), ("category", cat), ("city", town)) if v] + [("limit", limit)]
        url = f"{self.BASE}/api/book/businesses?" + urllib.parse.urlencode(params)
        data, err = self._get_json(url)
        if err:
            return err
        rows = data.get("businesses") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            return self._err("medicard.ge: the API answer has no `businesses` list - the layout changed",
                             "layout_changed", url=url)
        rows = [b for b in rows if isinstance(b, dict) and b.get("name")]
        capped, applied = len(rows) >= limit, {"category": canon or cat, "city": town, "query": q}
        if q:
            hits = [b for b in rows if _name_hit(q, b.get("name"), b.get("address"), " ".join(b.get("tags") or []))]
            items, more = self._slice(hits, n)
            out = self._result([self._row(b) for b in items], total=None if capped else len(hits), page=n,
                               has_more=more, url=url, applied=applied,
                               note="The site search ranks rather than filters: the query was also matched locally "
                                    f"(name / address / tags) over the first {len(rows)} rows.")
            out.update(filtered_locally=["query"], raw_rows=len(rows))
            return out
        items = rows[(n - 1) * self.PAGE_SIZE:n * self.PAGE_SIZE]
        last = limit >= self.API_CAP
        note = (f"The list is cut at the API's cap of {self.API_CAP} rows; narrow by city or category."
                if capped and last else "")
        return self._result([self._row(b) for b in items], total=None if capped else len(rows), page=n,
                            has_more=capped and not last, url=url, applied=applied, note=note)

    def company(self, source_id: str) -> dict:
        sid = urllib.parse.unquote(str(source_id or "").strip())
        if not self._SID.match(sid):
            return self._err("source_id must be the place slug returned by search (…-xxxxxx)", "bad_input")
        url = f"{self.BASE}/book/{urllib.parse.quote(sid)}"
        text, err = self._get(url)
        if err:
            return self._not_found(sid, url) if err.get("error_code") == "not_found" else err
        boot = _script_json(text, "bp-boot")
        biz = ((boot or {}).get("place") or {}).get("business") if isinstance(boot, dict) else None
        if not isinstance(biz, dict) or not biz.get("name"):
            return self._err("medicard.ge: the place data (bp-boot) is not in the page - the layout changed",
                             "layout_changed", url=url)
        return {"found": True, **self._row(biz, full=True)}


# ── korter.ge ───────────────────────────────────────────────────
class KorterSource(_Vertical):
    KEY = "korter"
    HOST = "korter.ge"
    LABEL = "korter.ge — construction and development companies"
    ACCESS = "html"
    COVERAGE = ("Residential developers / construction companies by city, ~700 (Tbilisi ~400, Batumi ~210, Rustavi, "
                "Kutaisi, Gori and resort towns)")
    GIVES = ("name", "categories", "city", "description", "website", "phones")
    FILTERS = ("category", "city")
    LIMITS = (f"robots.txt checked {CHECKED} (User-agent: *): Disallow /redirect, /building/geo, /api/, /pyapi/, "
              "/node-api/, /fpm-status/, /email/, /get-email-html/, /post-email-html/, /*construction-photo-id=, "
              "*/amp/. Only the city developer list /samsheneblo-kompaniebi-<city> and the developer page /<slug> "
              "are requested; /redirect is never requested (the website is read from the link's own target). "
              "The list is per city (no city = Tbilisi) and has no name search; 20 developers per page. Phone and "
              "website only from company().")
    HEALTH_QUERY = {"category": "real_estate", "city": "batumi"}
    BASE = "https://korter.ge"
    PAGE_SIZE = 20
    CATS = ("real_estate", "construction")
    # the site's city lists (developerListingStore.seo.seoLinks on the check date): slug -> (path, Georgian name)
    CITY_PATHS = {"tbilisi": ("/samsheneblo-kompaniebi-tbilisi", "თბილისი"),
                  "batumi": ("/samsheneblo-kompaniebi-batumi", "ბათუმი"),
                  "kutaisi": ("/samsheneblo-kompaniebi-kutaisi", "ქუთაისი"),
                  "rustavi": ("/samsheneblo-kompaniebi-rustavi", "რუსთავი"),
                  "gori": ("/samsheneblo-kompaniebi-gori", "გორი"),
                  "zugdidi": ("/samsheneblo-kompaniebi-zugdidi", "ზუგდიდი"),
                  "poti": ("/samsheneblo-kompaniebi-poti", "ფოთი"),
                  "mtskheta": ("/samsheneblo-kompaniebi-mtskheta", "მცხეთა"),
                  "borjomi": ("/samsheneblo-kompaniebi-borjomi", "ბორჯომი"),
                  "bakuriani": ("/samsheneblo-kompaniebi-bakuriani", "ბაკურიანი"),
                  "gudauri": ("/samsheneblo-kompaniebi-gudaurshi", "გუდაური"),
                  "gurjaani": ("/samsheneblo-kompaniebi-gurjaani", "გურჯაანი"),
                  "ureki": ("/samsheneblo-kompaniebi-ureki", "ურეკი"),
                  "bazaleti": ("/samsheneblo-kompaniebi-bazaleti", "ბაზალეთი")}
    _SID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
    _CLOSED = ("redirect", "building", "api", "pyapi", "node-api", "fpm-status", "email", "get-email-html",
               "post-email-html", "amp")

    def _city(self, city):
        t = _low(city)
        if not t:
            return "tbilisi", None
        slug = norm_city(t) or next((k for k, (_, ka) in self.CITY_PATHS.items() if t in (k, ka)), "")
        if slug in self.CITY_PATHS:
            return slug, None
        return "", self._na(f"korter.ge has no developer list for city {city!r} (cities: "
                            f"{', '.join(self.CITY_PATHS)})")

    def _state(self, text: str, store: str):
        state, _ = _json_after(text, "window.INITIAL_STATE = ")
        return state.get(store) if isinstance(state, dict) and isinstance(state.get(store), dict) else None

    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        n, err = self._page_no(page)
        if err:
            return err
        slug, na = self._sector(category)
        if na:
            return na
        if _low(query):
            return self._na("korter.ge has no name search on the paths its robots.txt permits - use category / city")
        cslug, na = self._city(city)
        if na:
            return na
        path, city_ka = self.CITY_PATHS[cslug]
        url = self.BASE + path + (f"?page={n}" if n > 1 else "")
        applied = {"category": slug or "real_estate", "city": cslug}
        note = "" if _low(city) else "korter.ge lists developers per city: no city was given, Tbilisi was used."
        text, err = self._get(url)
        if err:
            if err.get("error_code") == "not_found" and n > 1:
                return self._result([], total=None, page=n, has_more=False, url=url, applied=applied, note=note)
            return err
        store = self._state(text, "developerListingStore")
        if store is None or not isinstance(store.get("developers"), list):
            return self._err("korter.ge: the developer list is not in the page state - the layout changed",
                             "layout_changed", url=url)
        items = []
        for d in store["developers"]:
            link = str(d.get("link") or "") if isinstance(d, dict) else ""
            if not link.startswith("/") or not d.get("name"):
                continue
            b = d.get("buildings") if isinstance(d.get("buildings"), dict) else {}
            projects = [str(x.get("name")) for x in b.get("buildings") or [] if isinstance(x, dict) and x.get("name")]
            bits = ["Developer" + (f", founded {d['foundationYear']}" if d.get("foundationYear") else ""),
                    f"projects on sale: {b.get('count')}" if b.get("count") else "",
                    f"completed: {d.get('readyCount')}" if d.get("readyCount") else "",
                    "e.g. " + ", ".join(projects[:4]) if projects else ""]
            items.append(self._rec(self.BASE + link, d.get("name"), categories=["real_estate", "construction",
                                                                              "დეველოპერული კომპანია"],
                                   city=city_ka, description="; ".join(x for x in bits if x),
                                   source_id=link.strip("/")))
        total = store.get("totalCount") if isinstance(store.get("totalCount"), int) else None
        return self._result(items, total=total, page=n,
                            has_more=(n * self.PAGE_SIZE < total) if total is not None else None, url=url,
                            applied=applied, note=note)

    def company(self, source_id: str) -> dict:
        sid = str(source_id or "").strip().strip("/")
        if not self._SID.match(sid) or sid in self._CLOSED:
            return self._err("source_id must be the developer slug returned by search (e.g. 'archi')", "bad_input")
        url = f"{self.BASE}/{sid}"
        text, err = self._get(url)
        if err:
            return self._not_found(sid, url) if err.get("error_code") == "not_found" else err
        if "window.INITIAL_STATE" not in text:
            return self._err("korter.ge: no page state - the layout changed", "layout_changed", url=url)
        store = self._state(text, "developerLandingStore")
        dev = store.get("developer") if store else None
        if not isinstance(dev, dict) or not dev.get("name"):
            return self._not_found(sid, url)                         # a building / listing page, not a developer
        site = dev.get("site") if isinstance(dev.get("site"), dict) else {}
        target = urllib.parse.parse_qs(urllib.parse.urlsplit(str(site.get("url") or "")).query).get("to", [""])[0]
        phones, projects = [], []
        for key in ("ongoingBuildings", "completeBuildings"):
            for b in (store.get(key) or {}).get("buildings") or []:
                if not isinstance(b, dict):
                    continue
                projects.append(str(b.get("name") or ""))
                if b.get("phone") and b.get("isDeveloperPhoneShown"):
                    phones.append(str(b["phone"]))
        crumbs = (store.get("breadcrumbs") or {}).get("listing") or {}
        geo = [str(g.get("nominative")) for g in dev.get("geoObjects") or [] if isinstance(g, dict) and g.get("nominative")]
        bits = ["Developer" + (f", founded {dev['foundationYear']}" if dev.get("foundationYear") else ""),
                f"also known as {dev['synonym']}" if dev.get("synonym") else "",
                "cities: " + ", ".join(geo) if geo else "",
                "projects: " + ", ".join(p for p in projects[:6] if p) if projects else ""]
        rec = self._rec(url, dev.get("name"), categories=["real_estate", "construction", "დეველოპერული კომპანია"],
                        city=crumbs.get("geoObjectGenitive") or (geo[0] if geo else ""),
                        website=target or site.get("name") or "", phones=phones,
                        description="; ".join(x for x in bits if x), source_id=sid)
        return {"found": True, **rec}


# ── wine.gov.ge ─────────────────────────────────────────────────
class WineGovSource(_Vertical):
    KEY = "wine_gov"
    HOST = "wine.gov.ge"
    LABEL = "wine.gov.ge — National Wine Agency: wine companies and cellars"
    ACCESS = "html"
    COVERAGE = "Wine companies and cellars registered with the National Wine Agency, ~3,700 (nationwide)"
    GIVES = ("name", "legal_name", "legal_form", "id_code", "address", "website", "emails", "phones")
    FILTERS = ("category", "query")
    LIMITS = (f"robots.txt checked {CHECKED}: /robots.txt answers HTTP 404 - the site states no rules. Only the "
              "public list /geo/WineCompaniesAndWineries (40 per page) and its own search "
              "/geo/Companies/SearchCompany are requested, paced, one page per call. No city filter (the address "
              "is free text). Natural persons (ფ/პ, ი/მ, 11-digit numbers) are left out and counted in "
              "excluded_natural_persons. The site gives no total, only a last page (total_pages).")
    HEALTH_QUERY = {"category": "winery"}
    BASE = "https://wine.gov.ge"
    PAGE_SIZE = 40
    CATS = ("winery",)
    _BLOCK = '<div class="fileBlock wineCompany">'

    def _parse(self, text: str):
        """-> (records, excluded natural persons). One block = one register entry."""
        items, excluded = [], 0
        for raw in text.split(self._BLOCK)[1:]:
            block = raw.split('<!--End of class="fileBlock"-->')[0]
            lot = re.search(r'<div class="contactIcon">\s*<span>\s*(\d+)\s*</span>', block)
            desc = re.search(r'<div class="wineCompanyDesc">(.*?)(?:<!--if \(Model|\Z)', block, re.S)
            head = re.search(r"<h2>(.*?)<span>", desc.group(1), re.S) if desc else None
            if not lot or not head:
                continue
            form, _, name = _html.unescape(head.group(1)).replace("\t", " ").partition("\xa0")
            form, name = " ".join(form.split()), _text(name)
            if not name:
                form, name = "", _text(head.group(1))
            h3 = [_text(x) for x in re.findall(r"<h3>(.*?)</h3>", desc.group(1), re.S)]
            code = next((re.sub(r"\D", "", x) for x in h3 if "საიდენტიფიკაციო" in x), "")
            address = next((x for x in h3 if x and "საიდენტიფიკაციო" not in x), "")
            if len(code) == 11 or form.lower().rstrip(".") in _NATURAL_FORMS:
                excluded += 1                                           # a natural person: never returned
                continue
            contacts = re.search(r'<ul class="contactList">(.*?)</ul>', desc.group(1), re.S)
            body = contacts.group(1) if contacts else ""
            phones, emails, sites = [], [], []
            for raw_href, inner in re.findall(r'<a[^>]*\bhref="([^"]*)"[^>]*>(.*?)</a>', body, re.S):
                href = _html.unescape(raw_href).strip()
                email = _email_of(href) or _email_of(_text(inner))
                if email:
                    emails.append(email)
                elif href.lower().startswith("tel:"):
                    phones.append(href[4:])
                elif href.lower().startswith(("http://", "https://")):
                    sites.append(href)
            items.append(self._rec(f"{self.BASE}/geo/WineCompaniesAndWineries#inline_{lot.group(1)}", name,
                                   legal_name=f"{form} {name}".strip(), legal_form=form, id_code=code,
                                   categories=["winery", "ღვინის კომპანია / მარანი"], address=address,
                                   website=next((h for h in sites if h.lower().startswith("http")), ""),
                                   emails=emails, phones=phones, source_id=lot.group(1)))
        return items, excluded

    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        n, err = self._page_no(page)
        if err:
            return err
        _, na = self._sector(category)
        if na:
            return na
        q = " ".join(str(query or "").split())
        not_applied = ["city"] if _low(city) else []
        note = ("wine.gov.ge has no city filter: NOT applied - filter the records by address locally."
                if not_applied else "")
        if q:
            url = f"{self.BASE}/geo/Companies/SearchCompany?" + urllib.parse.urlencode(
                [("lotNumber", ""), ("companyName", q), ("page", n), ("pageSize", self.PAGE_SIZE)])
        else:
            url = f"{self.BASE}/geo/WineCompaniesAndWineries?page={n}&pageSize={self.PAGE_SIZE}"
        text, err = self._get(url)
        if err:
            return err
        rows, excluded = self._parse(text)
        if not rows and not excluded and not ("ვერ მოიძებნა" in text or 'id="SearchResult"' in text):
            return self._err("wine.gov.ge: no register entries and no 'not found' notice - the layout changed",
                             "layout_changed", url=url)
        applied = {"category": "winery", "query": q}
        more = 'rel="next"' in text
        pager = text[text.find('<ul class="pager">'):] if '<ul class="pager">' in text else text
        last = re.search(r'page=(\d+)&(?:amp;)?pageSize=\d+">»»', pager)
        if last:
            total_pages = int(last.group(1))
        else:                                                        # search pager: numeric links, no »» marker
            pages = [int(x) for x in re.findall(r'page=(\d+)&(?:amp;)?pageSize=\d+', pager)]
            total_pages = max(pages) if pages else None
        out = self._result(rows, total=len(rows) if n == 1 and not more else None, page=n, has_more=more, url=url,
                           applied=applied, not_applied=not_applied, note=note)
        if total_pages is not None:
            out["total_pages"] = total_pages
        out.update(raw_rows=len(rows) + excluded, excluded_natural_persons=excluded)
        return out

    def company(self, source_id: str) -> dict:
        sid = str(source_id or "").strip()
        if not re.fullmatch(r"\d{1,7}", sid):
            return self._err("source_id must be the register (lot) number returned by search", "bad_input")
        url = f"{self.BASE}/geo/Companies/SearchCompany?" + urllib.parse.urlencode([("lotNumber", sid),
                                                                                   ("companyName", "")])
        text, err = self._get(url)
        if err:
            return err
        rows, excluded = self._parse(text)
        if not rows and not excluded and "ვერ მოიძებნა" not in text:
            return self._err("wine.gov.ge: no register entry and no 'not found' notice - the layout changed",
                             "layout_changed", url=url)
        hit = next((r for r in rows if r["source_id"] == sid), None)
        if hit:
            return {"found": True, **hit}
        out = self._not_found(sid, url)
        if excluded:
            out["note"] = "The entry belongs to a natural person and is not returned."
        return out


# ── getwine.ge ──────────────────────────────────────────────────
class GetWineSource(_Vertical):
    KEY = "getwine"
    HOST = "getwine.ge"
    LABEL = "getwine.ge — independent catalogue of Georgian wineries"
    ACCESS = "html+jsonld"
    COVERAGE = "Georgian wineries, 684 (Kakheti ~350, Kartli, Imereti, Racha-Lechkhumi and other regions)"
    GIVES = ("name", "categories", "region", "description", "website", "socials")
    FILTERS = ("category", "query")
    LIMITS = (f"robots.txt checked {CHECKED} (User-Agent: *): Content-Signal: search=yes, ai-input=yes, ai-train=yes; "
              "Allow /; Disallow /ka/search, /en/search, /ru/search, /fr/search, /api/, /admin, /*_rsc=. Only "
              "/ka/wineries (optionally ?region=<slug>, one parameter) and /ka/wineries/<slug> are requested; the "
              "site search is never used (a query is matched locally over the one-page list). The site knows a "
              "winery's REGION, not its town: a city is narrowed to its region and still reported as not applied. "
              "The winery class shown is getwine's own classification, not a legal status. Website only from "
              "company().")
    HEALTH_QUERY = {"category": "winery", "city": "batumi"}
    BASE = "https://getwine.ge"
    PAGE_SIZE = 50
    MAX_BYTES = 5_000_000
    CATS = ("winery",)
    # Ordo region slug -> the site's region slug (its ?region= links on the check date)
    REGIONS_MAP = {"kakheti": "kakheti", "imereti": "imereti", "samegrelo": "samegrelo", "guria": "guria",
                   "samtskhe_javakheti": "samtskhe-javakheti", "adjara": "adjara", "shida_kartli": "kartli",
                   "kvemo_kartli": "kartli", "mtskheta_mtianeti": "kartli", "tbilisi": "kartli"}
    _ROW = re.compile(r'<div class="gw-wrow".*?</div></li>', re.S)
    _SID = re.compile(r"^[a-z0-9][a-z0-9-]*$")

    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        n, err = self._page_no(page)
        if err:
            return err
        _, na = self._sector(category)
        if na:
            return na
        region, not_applied, note = "", [], ""
        if _low(city):
            cslug = norm_city(city)
            region = self.REGIONS_MAP.get(CITIES[cslug]["region"], "") if cslug else ""
            if not region:
                return self._na(f"getwine.ge lists wineries by wine region only - city {city!r} maps to none of them")
            not_applied = ["city"]
            note = (f"getwine.ge knows a winery's region, not its town: the list was narrowed to region "
                    f"'{region}' and the city itself was NOT applied.")
        url = f"{self.BASE}/ka/wineries" + (f"?region={region}" if region else "")
        text, err = self._get(url)
        if err:
            return err
        rows = []
        for raw in self._ROW.findall(text):
            link = re.search(r'<a href="/ka/wineries/([a-z0-9-]+)" class="gw-wrow-link">(.*?)</a>', raw, re.S)
            if not link:
                continue
            badge = re.search(r'<span class="gw-wrow-badge">(.*?)</span><i>', raw, re.S)
            facts = _text(re.search(r"<i>(.*?)</i>", raw, re.S).group(1)) if "<i>" in raw else ""
            reg, _, wines = facts.partition(" · ")
            if not wines and re.match(r"\d", reg):
                reg, wines = "", reg
            rows.append((link.group(1), _text(link.group(2)), _text(badge.group(1)) if badge else "", reg, wines))
        if not rows and "/ka/wineries/letter/" not in text and "gw-" not in text:
            return self._err("getwine.ge: the winery list is not in the page - the layout changed", "layout_changed",
                             url=url)
        q = " ".join(str(query or "").split())
        hits = [r for r in rows if _name_hit(q, r[1])] if q else rows
        part, more = self._slice(hits, n)
        items = [self._rec(f"{self.BASE}/ka/wineries/{slug}", name, categories=["winery"] + ([badge] if badge else []),
                           region=reg, description="; ".join(x for x in (badge, wines) if x), source_id=slug)
                 for slug, name, badge, reg, wines in part]
        out = self._result(items, total=len(hits), page=n, has_more=more, url=url,
                           applied={"category": "winery", "query": q}, not_applied=not_applied, note=note)
        if q:
            out.update(filtered_locally=["query"], raw_rows=len(rows))
        return out

    def company(self, source_id: str) -> dict:
        sid = str(source_id or "").strip().strip("/")
        if not self._SID.match(sid) or sid in ("letter", "search"):
            return self._err("source_id must be the winery slug returned by search", "bad_input")
        url = f"{self.BASE}/ka/wineries/{sid}"
        text, err = self._get(url)
        if err:
            return self._not_found(sid, url) if err.get("error_code") == "not_found" else err
        org = next((b for b in jsonld_blocks(text) if "Winery" in str(b.get("additionalType") or b.get("@type") or "")),
                   None)
        if not org or not org.get("name"):
            return self._err("getwine.ge: no winery JSON-LD in the page - the layout changed", "layout_changed", url=url)
        addr = org.get("address") if isinstance(org.get("address"), dict) else {}
        same = org.get("sameAs") or []
        same = [same] if isinstance(same, str) else [s for s in same if isinstance(s, str)]
        site = next((s for s in same if norm_website(s)), "")
        rec = self._rec(url, org.get("name"), categories=["winery"], region=addr.get("addressRegion") or "",
                        city=addr.get("addressLocality") or "", address=addr.get("streetAddress") or "",
                        website=site, socials=[s for s in same if s != site], phones=org.get("telephone"),
                        emails=org.get("email"), description=org.get("description") or "", source_id=sid)
        return {"found": True, **rec}


# ── fixup.ge ────────────────────────────────────────────────────
class FixupSource(_Vertical):
    KEY = "fixup"
    HOST = "fixup.ge"
    LABEL = "fixup.ge (ავტოხელოსანი) — car services and mechanics"
    ACCESS = "html+jsonld"
    COVERAGE = ("Car-service listings in Georgia, ~560 (mostly Tbilisi): only the 24 cards the site prerenders per "
                "list page are readable")
    GIVES = ("name", "categories", "address", "description")
    FILTERS = ("category",)
    LIMITS = (f"robots.txt checked {CHECKED} (User-agent: *): Allow /, /services, /category/*, /service/*, /city/*; "
              "Disallow /dashboard, /admin, /chat, /api, /reset-password, /update-password, /add-listing, "
              "/add-service, /book, /s/. Only /services and /category/<slug> are requested. The site is a "
              "JavaScript app: those two page types are prerendered with their first 24 cards; /city/<slug> and "
              "/service/<id> answer the empty shell and the rest of the list comes from a client-side API that is "
              "not used. So: no city filter (cards carry a street address only), no name search, no phone, no "
              "detail lookup, page 1 only.")
    HEALTH_QUERY = {"category": "auto_service"}
    BASE = "https://fixup.ge"
    PAGE_SIZE = 24
    CATS = ("auto_service",)
    # the site's service categories (/category/<slug> links of /services on the check date)
    SITE_CATS = {"dzravis-sheketeba": "ძრავის შეკეთება", "diagnostika": "დიაგნოსტიკა", "vulkanizatsia": "ვულკანიზაცია",
                 "zetis-shetsvla": "ზეთის შეცვლა", "eleqtrooba": "ელექტროობა",
                 "savali-natsilis-sheketeba": "სავალი ნაწილის შეკეთება", "samghebro-samushaoebi": "სამღებრო სამუშაოები",
                 "kondintsioneri-preoni": "კონდინციონერი (ფრეონი)", "gadatsemata-kolopi": "გადაცემათა კოლოფი",
                 "satunuqe-samushaoebi": "სათუნუქე სამუშაოები", "akumulatori": "აკუმულატორი", "airbagi": "აირბაგი",
                 "hibriduli-sistema": "ჰიბრიდული სისტემა", "polireba": "პოლირება", "diteilingi": "დითეილინგი",
                 "qimtsmenda": "ქიმწმენდა", "parebis-aghdgena": "ფარების აღდგენა", "minebis-damuqeba": "მინების დამუქება",
                 "saqare-minebi": "საქარე მინები", "dinamos-da-starteris-sheketeba": "დინამოს და სტარტერის შეკეთება",
                 "tvlebis-sheqra": "თვლების შეყრა", "tsqlis-sistema": "წყლის სისტემა",
                 "manqanis-gasaghebi": "მანქანის გასაღები", "aalebis-santlebi": "აალების სანთლები",
                 "manqanis-saloni": "მანქანის სალონი", "gamonabolqvis-sistema": "გამონაბოლქვის სისტემა",
                 "katalizatoris-servisi": "კატალიზატორის სერვისი",
                 "gazis-sistemis-montazhisheketeba": "გაზის სისტემის მონტაჟი/შეკეთება", "sachis-sistema": "საჭის სისტემა",
                 "diskebis-sheghebvaaghdgena": "დისკების შეღებვა/აღდგენა", "piris-gadakvra": "ფირის გადაკვრა",
                 "plasmasis-aghdgena": "პლასმასის აღდგენა", "tuningi": "ტუნინგი", "tsvis-sistema": "წვის სისტემა",
                 "dazianebuli-avtomobilis-sruli-aghdgena": "დაზიანებული ავტომობილის სრული აღდგენა",
                 "akhali-natsilebi": "ახალი ნაწილები", "dashlilebi": "დაშლილები", "karis-gagheba": "კარის გაღება",
                 "saghebavebis-shezaveba": "საღებავების შეზავება", "vizualuri-detalebi": "ვიზუალური დეტალები"}
    _CARD = '<div class="border bg-card text-card-foreground shadow-sm group'

    def _category(self, category):
        """-> (path, applied label, not-applicable | None): the whole sector, or one of the site's categories."""
        t = _low(category)
        if not t or resolve_category(t) == "auto_service" and (t == "auto_service" or t in sum(
                (CATEGORIES["auto_service"][k] for k in ("ka", "en", "ru")), [])):
            return "/services", "auto_service", None
        for slug, name in self.SITE_CATS.items():
            if t in (slug, name.lower()):
                return f"/category/{slug}", name, None
        if resolve_category(t) == "auto_service":
            return "/services", "auto_service", None
        return "", "", self._na(f"fixup.ge lists only car services - category {category!r} is outside it")

    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        n, err = self._page_no(page)
        if err:
            return err
        path, label, na = self._category(category)
        if na:
            return na
        if _low(city):
            return self._na("fixup.ge: city pages are rendered by JavaScript only and the cards carry no city - "
                            "the source cannot serve a city filter")
        if _low(query):
            return self._na("fixup.ge has no name search on prerendered pages")
        url, applied = self.BASE + path, {"category": label}
        note = ("Only the first 24 cards of the list are prerendered; the rest loads through a client-side API "
                "that is not used.")
        if n > 1:
            return self._result([], total=None, page=n, has_more=False, url=url, applied=applied, note=note)
        text, err = self._get(url)
        if err:
            return err
        ssg = re.search(r'<html[^>]*\bdata-ssg="([^"]*)"', text)
        root = text[text.find('id="root"'):] if 'id="root"' in text else ""
        if not ssg or ssg.group(1).rstrip("/") != path or not root:
            return self._err("fixup.ge answered its JavaScript shell instead of the prerendered list - the layout "
                             "changed", "layout_changed", url=url)

        def one(pattern, card):
            m = re.search(pattern, card, re.S)
            return _text(m.group(1)) if m else ""

        items, seen = [], set()
        for card in root.split(self._CARD)[1:]:
            href = re.search(r'href="/service/(\d+(?:-[^"/?#]*)?)"', card)
            title = one(r"<h3[^>]*>(.*?)</h3>", card)
            if not href or not title or href.group(1) in seen:
                continue                                               # blog / advertising cards
            seen.add(href.group(1))
            provider = one(r'<p class="text-sm font-medium text-gray-900">(.*?)</p>', card)
            cat = one(r'<div class="inline-flex items-center rounded-full border[^"]*">(.*?)</div>', card)
            about = one(r'<p class="text-sm text-gray-600 line-clamp-2">(.*?)</p>', card)
            items.append(self._rec(f"{self.BASE}/service/{href.group(1)}", provider or title,
                                   categories=["auto_service"] + ([cat] if cat else []),
                                   address=one(r'<span class="line-clamp-2">(.*?)</span>', card),
                                   description=" — ".join(x for x in (title if provider else "", about) if x),
                                   source_id=href.group(1)))
        if not items and "/service/" not in root and "სერვის" not in root:
            return self._err("fixup.ge: no service cards in the prerendered list - the layout changed",
                             "layout_changed", url=url)
        listed = next((b["mainEntity"].get("numberOfItems") for b in jsonld_blocks(text)
                       if isinstance(b.get("mainEntity"), dict)), None)
        total = listed if isinstance(listed, int) and listed >= len(items) else len(items)
        out = self._result(items, total=total, page=1, has_more=False, url=url, applied=applied, note=note)
        if total > len(items):
            out["unreachable_rows"] = total - len(items)
        return out


SOURCES = [Doc100Source, MedicardSource, KorterSource, WineGovSource, GetWineSource, FixupSource]


# ── live test ───────────────────────────────────────────────────
if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    failures = []

    def check(label, ok, detail=""):
        print(f"CHECK {'OK  ' if ok else 'FAIL'} {label}" + (f" — {detail}" if detail else ""))
        if not ok:
            failures.append(label)

    def sample(res):
        it = (res.get("items") or [{}])[0]
        return (f"records={len(res.get('items') or [])} total={res.get('total')} name={it.get('name')!r} "
                f"city={it.get('city')!r} id_code={it.get('id_code')!r} phone={(it.get('phones') or [''])[0]!r}")

    SEARCHES = {"doc100": {"category": "dental", "city": "kutaisi"}, "medicard": {"category": "clinic", "city": "tbilisi"},
                "korter": {"category": "construction", "city": "kutaisi"}, "wine_gov": {"category": "winery", "query": "მარანი"},
                "getwine": {"category": "winery", "query": "marani"}, "fixup": {"category": "დიაგნოსტიკა"}}
    for cls in SOURCES:
        api = cls()
        h = api.health()
        check(f"{api.KEY}: health", h.get("ok") is True,
              f"status={h.get('http_status')} records={h.get('records')} sample={h.get('sample')} "
              f"ms={h.get('elapsed_ms')}" + (f" error={h.get('error_code')}: {h.get('error')}" if h.get("error") else ""))
        kw = SEARCHES[api.KEY]
        r = api.search(**kw)
        check(f"{api.KEY}: search {kw}", "error" not in r and bool(r.get("items")),
              (f"{r.get('error_code')}: {r.get('error')}" if "error" in r else sample(r))
              + f" status={api.last_status} ms={api.last_elapsed_ms}")
        na = api.search(category="hotel")
        check(f"{api.KEY}: hotel is not applicable", na.get("not_applicable") is True)
        first = next((i for i in r.get("items") or [] if i.get("source_id")), None)
        if first and api.KEY != "fixup":
            d = api.company(first["source_id"])
            check(f"{api.KEY}: company {first['source_id']}", d.get("found") is True and bool(d.get("name")),
                  (f"{d.get('error_code')}: {d.get('error')}" if "error" in d else
                   f"name={d.get('name')!r} phone={(d.get('phones') or [''])[0]!r} website={d.get('website')!r} "
                   f"id_code={d.get('id_code')!r}") + f" status={api.last_status} ms={api.last_elapsed_ms}")
    print(f"\n{len(failures)} failure(s)" + (": " + ", ".join(failures) if failures else ""))
    sys.exit(1 if failures else 0)
