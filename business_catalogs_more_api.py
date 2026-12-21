#!/usr/bin/env python3
"""
business_catalogs_more_api.py — further Georgian business catalogues (source adapters)
======================================================================================
Zero dependencies (stdlib only). Three ``business_common.BusinessSource`` adapters (one class =
one host, honest ``business_common.UA``, >= 1.3 s/host pacing, structured errors, strict
``robots.txt`` compliance). Everything below was checked live on 2026-12-21 with the project's
own User-Agent:

  * ExpertClubSource  expertclub.ge — large nationwide English business directory (67,312 places
                      in 39 cities, 30 per page): city x subcategory listings
                      ``/georgia/{city}/{category}`` and category listings
                      ``/catalogue/{group}/{category}``; detail page ``/company/{slug}`` with
                      JSON-LD (address, coordinates, hours, plain website URL). ``robots.txt``
                      disallows only ``/x/na`` and ``/x/no/`` (the website-link redirect wrapper -
                      never fetched; the website is read from JSON-LD ``url``). The site search
                      ``/explore`` is JavaScript-only and ``/explore?q=`` ignores the query, so
                      ``search(query=...)`` is ``not_applicable``.
  * LariSource        www.lari.ge — Georgian business catalogue (SSR HTML, ~126 category pages,
                      20 records/page, internal catalogue IDs, category and text search). Opt-in
                      Tier 2: the site's rules page forbids republication of materials without
                      written permission. No company detail pages.
  * MarketSource      market.ge — legacy static English business directory, 57 category pages,
                      inline listing blocks with contacts. Opt-in Tier 2: low coverage and stale
                      legacy data, no IDs, no detail pages, no site search (external Google Custom
                      Search); robots.txt answers HTTP 404 (no restrictions published).

Usage:
    from business_catalogs_more_api import ExpertClubSource, LariSource, MarketSource, SOURCES
    ExpertClubSource().search(category="restaurant", city="tbilisi")
"""

import html as _html
import re
import sys
import urllib.parse

from business_catalogs_api import _Catalog, _coord, _low, _text
from business_common import CATEGORIES, CITIES, _fold, jsonld_blocks, norm_city, norm_website, resolve_category

CHECKED = "2026-12-21"

_SITE_RE = re.compile(r"^(?:https?://)?[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::\d{1,5})?(?:/[^\s]*)?$")
_EMAIL_RX = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_VOWELS = "აეიოუიaeiouаеёиоуыэюя"


# ── helpers ─────────────────────────────────────────────────────
def _attr(value) -> str:
    return _html.unescape(str(value or "")).strip()


def _clean_site_url(value) -> str:
    """One clean company website URL from a source field, else "". Rejects e-mails, prose and
    multi-URL strings; repairs the malformed ``https://http://host`` wrapper seen on lari.ge."""
    s = _attr(value).strip(" \t\r\n")
    if not s or len(s) > 300:
        return ""
    m = re.match(r"^https?://(https?://.+)$", s, re.I)
    if m:
        s = m.group(1)
    if "@" in s or any(ch in s for ch in " \t\r\n,;\"'<>()|"):
        return ""
    if not _SITE_RE.match(s):
        return ""
    try:
        host = urllib.parse.urlsplit(s if "://" in s else "https://" + s).hostname or ""
    except ValueError:
        return ""
    if "." not in host or host.startswith(".") or host.endswith(".") or ".." in host:
        return ""
    return s if s.lower().startswith(("http://", "https://")) else "https://" + s


def _city_token(text) -> str:
    """The city name as written inside an address (ka / en / ru), else ""."""
    s = " ".join(str(text or "").split())
    if not s:
        return ""
    for _slug, city in CITIES.items():
        for name in city["names"]:
            m = re.search(r"(?<![^\W\d_])" + re.escape(name) + r"(?![^\W\d_])", s, re.I)
            if m:
                return m.group(0)
    return ""


def _words(text) -> list:
    return re.findall(r"[^\W_]+", _fold(text))


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 4 and word[-1] in _VOWELS else word


def _word_same(a: str, b: str) -> bool:
    if a == b:
        return True
    if min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a)) and abs(len(a) - len(b)) <= 4:
        return True
    sa, sb = _stem(a), _stem(b)
    return (len(sa) >= 4 and len(sb) >= 4 and
            (sa == sb or ((sa.startswith(sb) or sb.startswith(sa)) and abs(len(sa) - len(sb)) <= 2)))


def _name_score(name: str, candidates) -> int:
    """How well one of `candidates` (free text + canonical synonyms) matches a site category name:
    every candidate word matches a name word (word / stem), score = candidate length."""
    nws = _words(name)
    best = 0
    for cand in candidates:
        cws = _words(cand)
        if cws and all(any(_word_same(w, nw) for nw in nws) for w in cws):
            best = max(best, len(" ".join(cws)))
    return best


def _balanced_span(fragment: str, cls: str) -> str:
    """Inner HTML of the first ``<span class="... cls ...">`` (nested spans balanced); "" if absent."""
    m = re.search(r'<span\b[^>]*\bclass="[^"]*\b' + re.escape(cls) + r'\b[^"]*"[^>]*>', fragment or "")
    if not m:
        return ""
    start = m.end()
    depth = 1
    for mm in re.finditer(r"<span\b[^>]*>|</span>", fragment[start:]):
        depth += -1 if mm.group(0).startswith("</") else 1
        if depth == 0:
            return fragment[start:start + mm.start()]
    return fragment[start:]


def _phone_parts(value) -> list:
    return [x.strip() for x in re.split(r"[;,|]", str(value or "")) if x.strip()]


def _page_has_marker(page: str, *markers) -> bool:
    return any(m in (page or "") for m in markers)


class _MoreCatalog(_Catalog):
    """Shared plumbing of the adapters in this module."""

    def _rec(self, source_url, name, **kw) -> dict:
        rec = super()._rec(source_url, name, **kw)
        # an 11-digit number is a personal number, never a phone: drop it from the phones list too
        rec["phones"] = [p for p in rec.get("phones") or [] if len(re.sub(r"\D", "", p)) != 11]
        return rec

    def _layout(self, what: str, url: str) -> dict:
        return self._err(f"{self.HOST}: {what} - the page layout seems to have changed", "layout_changed", url=url)


# ══════════════════════════════════════════════════════════════
# expertclub.ge
# ══════════════════════════════════════════════════════════════
class ExpertClubSource(_MoreCatalog):
    """expertclub.ge — nationwide English business directory (SSR + JSON-LD)."""

    KEY = "expertclub"
    HOST = "expertclub.ge"
    LABEL = "Expert Club - Georgian business directory (expertclub.ge)"
    TIER = 1
    DEFAULT = True
    ACCESS = "html+jsonld"
    COVERAGE = ("Georgia, nationwide: 67,312 places in 39 cities and 96 subcategories, 30 per page "
                "(checked " + CHECKED + "); Tbilisi 33,672, Batumi 9,758, Kutaisi 4,629")
    GIVES = ("name", "categories", "city", "region", "address", "website", "description", "lat", "lon")
    FILTERS = ("category", "city")
    LIMITS = ("robots.txt (" + CHECKED + "): 'User-agent: * / Disallow: /x/na / Disallow: /x/no/ / Sitemap: "
              "https://expertclub.ge/sitemap.xml' - the two redirect prefixes are never requested (the website is "
              "read from JSON-LD url, never from the /x/no/ wrapper). Terms of use (/terms-of-use): 'You may "
              "quote and link to our pages with attribution to Expert Club. Bulk copying of the database is not "
              "allowed.' - one page per call, no all-pages helper, cite the source. No phone, e-mail, ID code, "
              "legal name or director is published. Search (/explore) is JavaScript-only and /explore?q= ignores "
              "the query, so name search is not applicable: use category + city and company(slug). City-only "
              "pages show category counts and 12 selected places, not a listing. Cloudflare-fronted.")
    REGIONS = ()
    HEALTH_QUERY = {"category": "restaurant", "city": "tbilisi"}
    BASE = "https://expertclub.ge"
    PAGE_SIZE = 30

    # canonical CATEGORIES slug -> live site subcategory slug (all present in the live /georgia/tbilisi page)
    CATEGORY_MAP = {
        "hotel": "hotels", "restaurant": "restaurants", "cafe_bar": "cafes",
        "dental": "dental-clinics", "clinic": "medical-clinics", "pharmacy": "pharmacies",
        "beauty": "beauty-salons", "auto_service": "auto-repair-shops", "fitness": "gyms",
        "travel_agency": "travel-agencies", "construction": "construction-companies",
        "real_estate": "real-estate-developers", "car_rental": "car-rental-agencies",
        "logistics": "shipping-services", "retail": "stores", "food_production": "bakeries",
        "agriculture": "farms", "winery": "wineries", "it": "software-companies",
        "marketing": "advertising-agencies", "education": "schools", "entertainment": "entertainment-centers",
        "furniture": "furniture-stores", "cleaning_services": "dry-cleaners", "finance": "banks",
    }

    # live site subcategory slug -> its group slug (the /georgia/tbilisi index, checked 2026-12-21)
    SITE_PARENT = {
        "grocery-stores": "shopping", "supermarkets": "shopping", "clothing-stores": "shopping",
        "stores": "shopping", "markets": "shopping", "electronics-stores": "shopping",
        "fruit-and-vegetable-stores": "shopping", "furniture-stores": "shopping",
        "corporate-offices": "business", "construction-companies": "business", "banks": "business",
        "warehouses": "business", "shipping-services": "business", "software-companies": "business",
        "real-estate-developers": "business", "advertising-agencies": "business",
        "restaurants": "food-drink", "bakeries": "food-drink", "bars": "food-drink", "cafes": "food-drink",
        "coffee-shops": "food-drink", "georgian-restaurants": "food-drink",
        "fast-food-restaurants": "food-drink", "wineries": "food-drink",
        "hotels": "culture-travel", "travel-agencies": "culture-travel", "tourist-attractions": "culture-travel",
        "guest-houses": "culture-travel", "vacation-rental": "culture-travel", "hostels": "culture-travel",
        "lodging": "culture-travel", "tour-operators": "culture-travel",
        "auto-repair-shops": "auto", "gas-stations": "auto", "auto-parts-stores": "auto",
        "car-rental-agencies": "auto", "car-washes": "auto", "parking-lots": "auto",
        "car-repair-and-maintenance-services": "auto", "car-dealers": "auto",
        "pharmacies": "health", "dental-clinics": "health", "hospitals": "health",
        "medical-clinics": "health", "medical-centers": "health", "dentists": "health",
        "medical-laboratories": "health", "opticians": "health",
        "beauty-salons": "beauty", "nail-salons": "beauty", "cosmetics-stores": "beauty",
        "barber-shops": "beauty", "massage-therapists": "beauty", "hair-salons": "beauty",
        "laser-hair-removal-services": "beauty", "skin-care-clinics": "beauty",
        "dry-cleaners": "home-services", "tailors": "home-services", "home-builders": "home-services",
        "interior-designers": "home-services", "pet-groomers": "home-services",
        "hvac-contractors": "home-services", "heating-equipment-suppliers": "home-services",
        "shoe-repair-shops": "home-services",
        "parks": "sports", "gyms": "sports", "stadiums": "sports", "hiking-areas": "sports",
        "sports-clubs": "sports", "health-clubs": "sports", "dance-schools": "sports",
        "swimming-pools": "sports",
        "orthodox-churches": "community", "churches": "community", "non-profit-organizations": "community",
        "government-offices": "community", "association-or-organizations": "community",
        "post-offices": "community", "non-governmental-organizations": "community", "cemeteries": "community",
        "plazas": "other", "sculptures": "other", "farms": "other", "murals": "other",
        "car-tuning-services": "other", "entertainment-centers": "other", "overnight-lodging": "other",
        "billiards-halls": "other",
        "kindergartens": "education", "education-centers": "education", "public-schools": "education",
        "driving-schools": "education", "schools": "education", "training-centers": "education",
        "educational-consultants": "education", "educational-institutions": "education",
    }
    PARENT_SLUGS = ("shopping", "business", "food-drink", "culture-travel", "auto", "health", "beauty",
                    "home-services", "sports", "community", "other", "education")

    # live /georgia city slugs (39) -> (display name, region slug)
    SITE_CITIES = {
        "tbilisi": ("Tbilisi", "tbilisi"),
        "batumi": ("Batumi", "adjara"), "kobuleti": ("Kobuleti", "adjara"),
        "kutaisi": ("Kutaisi", "imereti"), "zestaponi": ("Zestaponi", "imereti"),
        "samtredia": ("Samtredia", "imereti"), "sachkhere": ("Sachkhere", "imereti"),
        "chiatura": ("Chiatura", "imereti"), "khoni": ("Khoni", "imereti"),
        "rustavi": ("Rustavi", "kvemo_kartli"), "marneuli": ("Marneuli", "kvemo_kartli"),
        "bolnisi": ("Bolnisi", "kvemo_kartli"), "gardabani": ("Gardabani", "kvemo_kartli"),
        "gori": ("Gori", "shida_kartli"), "khashuri": ("Khashuri", "shida_kartli"),
        "kaspi": ("Kaspi", "shida_kartli"), "surami": ("Surami", "shida_kartli"),
        "telavi": ("Telavi", "kakheti"), "gurjaani": ("Gurjaani", "kakheti"),
        "lagodekhi": ("Lagodekhi", "kakheti"), "akhmeta": ("Akhmeta", "kakheti"),
        "sighnaghi": ("Sighnaghi", "kakheti"), "sagarejo": ("Sagarejo", "kakheti"),
        "kvareli": ("Kvareli", "kakheti"), "dedoplistskaro": ("Dedoplistskaro", "kakheti"),
        "zugdidi": ("Zugdidi", "samegrelo"), "poti": ("Poti", "samegrelo"),
        "senaki": ("Senaki", "samegrelo"), "mestia": ("Mestia", "samegrelo"),
        "akhaltsikhe": ("Akhaltsikhe", "samtskhe_javakheti"), "borjomi": ("Borjomi", "samtskhe_javakheti"),
        "akhalkalaki": ("Akhalkalaki", "samtskhe_javakheti"), "bakuriani": ("Bakuriani", "samtskhe_javakheti"),
        "ozurgeti": ("Ozurgeti", "guria"), "ureki": ("Ureki", "guria"),
        "mtskheta": ("Mtskheta", "mtskheta_mtianeti"), "gudauri": ("Gudauri", "mtskheta_mtianeti"),
        "sukhumi": ("Sukhumi", "abkhazia"), "gagra": ("Gagra", "abkhazia"),
    }
    CITY_MAP = {slug: slug for slug in SITE_CITIES if slug in CITIES}

    # ── filters ──
    def _city(self, city):
        """-> (site city slug, display name, region, None) or (None, "", "", reason)."""
        t = _low(city)
        slug = norm_city(t)
        if slug in self.SITE_CITIES:
            name, region = self.SITE_CITIES[slug]
            return slug, name, region, None
        if t in self.SITE_CITIES:
            name, region = self.SITE_CITIES[t]
            return t, name, region, None
        for s, (name, region) in self.SITE_CITIES.items():
            if t == name.lower():
                return s, name, region, None
        return None, "", "", (f"expertclub.ge has no city {str(city)[:40]!r} (it lists 39 cities, e.g. "
                              + ", ".join(self.SITE_CITIES[k][0] for k in ("tbilisi", "batumi", "kutaisi", "telavi"))
                              + ")")

    def _site_cat(self, category):
        """-> (subcategory slug, group slug, None) or (None, "", reason)."""
        t = _low(category)
        if t in self.SITE_PARENT:                    # an exact raw site slug wins over synonyms
            return t, self.SITE_PARENT[t], None
        canon = resolve_category(t)
        if canon in self.CATEGORY_MAP:
            sub = self.CATEGORY_MAP[canon]
            return sub, self.SITE_PARENT[sub], None
        if t in self.PARENT_SLUGS:
            subs = [k for k, v in self.SITE_PARENT.items() if v == t]
            return None, "", (f"expertclub.ge category {t!r} is a group of subcategories, not a listing; "
                              f"pass one of: {', '.join(subs)}")
        if re.fullmatch(r"[a-z0-9-]+", t):
            return t, "", None
        return None, "", (f"expertclub.ge has no category for {str(category)[:60]!r} (pass a canonical "
                          "category or a site subcategory slug such as restaurants or dental-clinics)")

    # ── parsing ──
    def _cards(self, page: str) -> list:
        out = []
        for m in re.finditer(r'(<a\b[^>]*\bclass="zataf"[^>]*>)(.*?)</a>', page or "", re.S):
            open_tag, inner = m.group(1), m.group(2)
            hm = re.search(r'href="(/company/([^"/?#]+))"', open_tag)
            if not hm:
                continue
            slug = _attr(hm.group(2))
            dom = re.search(r'<span\b[^>]*\bclass="dom"[^>]*>(.*?)</span>', inner, re.S)
            name = _text(dom.group(1)) if dom else ""
            if not name or not slug:
                continue
            zev = re.search(r'<span\b[^>]*\bclass="zevon"[^>]*>(.*?)</span>', inner, re.S)
            label = _text(zev.group(1)) if zev else ""
            hana = _balanced_span(inner, "hana")
            parts = [_text(x) for x in re.findall(r"<span\b[^>]*>(.*?)</span>", hana, re.S)] if hana else []
            parts = [p for p in parts if p]
            address = parts[0] if parts else ""
            hours = parts[1:] if len(parts) > 1 else []
            out.append({"slug": slug, "name": name, "label": label, "address": address, "hours": hours})
        return out

    def _total(self, page: str):
        m = re.search(r"Showing\s+[\d,]+\s*[–\-]\s*[\d,]+\s+of\s+([\d,]+)", page or "")
        try:
            return int(m.group(1).replace(",", "")) if m else None
        except (TypeError, ValueError):
            return None

    # ── search ──
    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        p, err = self._page_no(page)
        if err:
            return err
        q = " ".join(str(query or "").split())
        if q:
            return self._na("expertclub.ge name search is JavaScript-only; use category + city and company(slug)")
        cat_raw = " ".join(str(category or "").strip().lower().split())
        city_raw = " ".join(str(city or "").split())

        c_slug = c_name = c_region = ""
        if city_raw:
            c_slug, c_name, c_region, reason = self._city(city_raw)
            if reason:
                return self._na(reason)
        if not cat_raw:
            if city_raw:
                return self._na("expertclub.ge has no full city-only listing (the city page shows category counts "
                                "and 12 selected places); pass a category with the city")
            return self._err("expertclub.ge needs a category (optionally with a city)", "bad_input")
        sub, parent, reason = self._site_cat(cat_raw)
        if reason:
            return self._na(reason)
        if not c_slug and not parent:
            return self._na(f"expertclub.ge has no category-only listing for {sub!r} (its category groups are "
                            f"{', '.join(self.PARENT_SLUGS)}; pass a known subcategory or add a city)")

        base_path = (f"/georgia/{c_slug}/{sub}" if c_slug else f"/catalogue/{parent}/{sub}")
        url = self.BASE + base_path + (f"/{p}" if p > 1 else "")
        page_text, err = self._get(url)
        if err:
            if err.get("error_code") == "not_found":
                if c_slug and sub not in self.SITE_PARENT:
                    return self._na(f"expertclub.ge has no listing for category {sub!r} in {c_name}")
                if p > 1:
                    return self._result([], total=None, page=p, has_more=False, url=url,
                                        applied={"category": sub, "city": c_name},
                                        note=f"page {p} is past the last page (the site answered HTTP 404).")
            return err

        cards = self._cards(page_text)
        total = self._total(page_text)
        if not cards and total is None:
            if "Showing" in page_text:
                total = 0
            else:
                return self._layout("no /company/ cards and no 'Showing' count", url)
        if total is not None and (p - 1) * self.PAGE_SIZE >= total:
            return self._result([], total=total, page=p, has_more=False, url=url,
                                applied={"category": sub, "city": c_name},
                                note=f"page {p} is past the last page ({total} records).")

        items = []
        for c in cards:
            address = c["address"]
            city_field = c_name or _city_token(address)
            rec_city_slug = c_slug or (norm_city(city_field) if city_field else "")
            region = c_region or (self.SITE_CITIES.get(rec_city_slug, ("", ""))[1] if rec_city_slug else "")
            items.append(self._rec(
                f"{self.BASE}/company/{urllib.parse.quote(c['slug'])}", c["name"],
                categories=[c["label"]] if c["label"] else [], city=city_field, region=region,
                address=address, description="; ".join(c["hours"]), source_id=c["slug"],
            ))
        has_more = (p * self.PAGE_SIZE < total) if total is not None else bool(
            re.search(r'href="' + re.escape(base_path) + r'/' + str(p + 1) + r'"', page_text))
        return self._result(items, total=total, page=p, has_more=has_more, url=url,
                            applied={"category": sub, "city": c_name},
                            note="Listing cards carry name, category, street address and hours only; the website, "
                                 "coordinates and full categories are on company(source_id).")

    # ── detail ──
    def company(self, source_id: str) -> dict:
        sid = str(source_id or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,180}", sid):
            return self._err("source_id must be the /company/<slug> slug from an expertclub search result",
                             "bad_input")
        url = f"{self.BASE}/company/{urllib.parse.quote(sid)}"
        page_text, err = self._get(url)
        if err:
            if err.get("error_code") == "not_found":
                return self._not_found(sid, url)
            return err
        blocks = jsonld_blocks(page_text)

        def _is_biz(b):
            if not isinstance(b, dict) or not b.get("name"):
                return False
            types = b.get("@type") if isinstance(b.get("@type"), list) else [b.get("@type")]
            if any(t in ("BreadcrumbList", "WebSite", "WebPage", "ItemList") for t in types):
                return False
            return isinstance(b.get("address"), dict) or isinstance(b.get("geo"), dict)

        biz = next((b for b in blocks if _is_biz(b)), None)
        if biz is None:
            return self._layout("company page carries no business JSON-LD", url)
        addr = biz.get("address") if isinstance(biz.get("address"), dict) else {}
        geo = biz.get("geo") if isinstance(biz.get("geo"), dict) else {}
        main = re.search(r"<main\b[^>]*>(.*?)</main>", page_text, re.S)
        body = main.group(1) if main else page_text
        rows = {}
        for m in re.finditer(r'<div class="zat"><span class="bel">(.*?)</span><span class="dap">(.*?)</span></div>',
                             body, re.S):
            rows[_text(m.group(1)).lower()] = _text(m.group(2))
        turir = re.search(r'<div class="turir">(.*?)</div>', body, re.S)
        cats = []
        for m in re.finditer(r'<a\b[^>]*href="/catalogue/[^"]+"[^>]*>(.*?)</a>', turir.group(1) if turir else "",
                             re.S):
            t = _text(m.group(1))
            if t and t not in cats:
                cats.append(t)
        if not cats and rows.get("categories"):
            cats = [x.strip() for x in re.split(r",", rows["categories"]) if x.strip()]

        name = _text(biz.get("name"))
        street = _text(addr.get("streetAddress")) or rows.get("address", "")
        city = _text(addr.get("addressLocality")) or rows.get("city", "")
        postal = _text(addr.get("postalCode")) or rows.get("postal code", "")
        district = rows.get("district", "")
        country = _text(addr.get("addressCountry"))
        website = norm_website(biz.get("url")) or norm_website(rows.get("website", ""))
        desc_m = re.search(r'<p class="gozip"[^>]*>(.*?)</p>', body, re.S)
        desc = _text(desc_m.group(1)) if desc_m else _text(biz.get("description"))
        hours = []
        for h in biz.get("openingHoursSpecification") or []:
            if not isinstance(h, dict):
                continue
            days = h.get("dayOfWeek")
            days = ", ".join(_text(x) for x in days) if isinstance(days, list) else _text(days)
            hours.append({"days": days, "opens": _text(h.get("opens")), "closes": _text(h.get("closes"))})
        if not hours:                                  # some types (e.g. FoodEstablishment) list only some days
            for hm in re.finditer(r'<div class="zudi"><span>(.*?)</span><b>(.*?)</b></div>', body, re.S):
                day, span = _text(hm.group(1)), _text(hm.group(2))
                tm = re.match(r"(\d{1,2}:\d{2})\s*[–—-]\s*(\d{1,2}:\d{2})", span)
                hours.append({"days": day, "opens": tm.group(1) if tm else span,
                              "closes": tm.group(2) if tm else ""})
        rec = self._rec(url, name, categories=cats, city=city, address=street, website=website,
                        description=desc, lat=_coord(geo.get("latitude")), lon=_coord(geo.get("longitude")),
                        source_id=sid)
        return {"found": True, **rec, "postal_code": postal, "district": district, "country": country,
                "opening_hours": hours}


# ══════════════════════════════════════════════════════════════
# www.lari.ge
# ══════════════════════════════════════════════════════════════
class LariSource(_MoreCatalog):
    """www.lari.ge — Georgian business catalogue (SSR categories and text search)."""

    KEY = "lari"
    HOST = "www.lari.ge"
    LABEL = "Lari.ge - Georgian business catalogue"
    TIER = 2
    DEFAULT = False
    ACCESS = "html"
    COVERAGE = ("Georgia, nationwide: ~14,000-16,500 listed organisations in 126 catalogue categories "
                "(the site claims 50,000; sitemap-derived estimate on " + CHECKED + "), 20 records per "
                "category page, text search over the catalogue")
    GIVES = ("name", "categories", "city", "region", "address", "phones", "emails", "website")
    FILTERS = ("category", "city", "query")
    LIMITS = ("Opt-in Tier 2 (never a default source). robots.txt (" + CHECKED + "): 'User-agent: * / Sitemap: "
              "https://www.lari.ge/sitemap.xml' - no Disallow rules. The site rules (/40-momsakhureba.html) say: "
              "'Republication of materials is strictly forbidden without written sanction of the edition!' - "
              "single on-demand research lookups only, attribute source_url, no republication or bulk use. No "
              "city filter (the city is in the address text; local filtering only). No company detail pages "
              "(the 'more' links are disabled), no ID codes, legal names, directors, coordinates or hours; the "
              "internal catalogue ID (ID:N) is source_id only, not a legal ID. Listings are paid placements "
              "with stale contacts (old 7-digit phone formats, malformed website URLs); website URLs are "
              "validated and normalized and a malformed URL is never returned. No bulk/all-pages requests.")
    REGIONS = ()
    HEALTH_QUERY = {"category": "hotel"}
    BASE = "https://www.lari.ge"
    PAGE_SIZE = 20
    SEARCH_PAGE_SIZE = 12
    LANDING = "https://www.lari.ge/?page=menu&type=12"

    def __init__(self, rate_limit: float = 1.3):
        super().__init__(rate_limit=rate_limit)
        self._site_cats = None
        self._site_cats_result = None

    # ── categories ──
    def _parse_categories(self, page: str) -> list:
        out, seen = [], set()
        blocks = re.findall(r'<div class="submenu">(.*?)</div>', page or "", re.S) or [page or ""]
        for block in blocks:
            for m in re.finditer(r'<a\b[^>]*\bclass="menu_link"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S):
                href = _attr(m.group(1))
                hm = re.search(r"(?:https?://(?:www\.)?lari\.ge)?/(\d+)-([a-z0-9-]+)\.html$", href)
                if not hm:
                    continue
                cid, slug = hm.group(1), hm.group(2)
                name = _text(m.group(2))
                if not name or cid in seen:
                    continue
                seen.add(cid)
                out.append({"id": cid, "slug": slug, "name": name,
                            "url": f"https://www.lari.ge/{cid}-{slug}.html",
                            "canonical": resolve_category(name)})
        return out

    def categories(self) -> dict:
        """The live category list parsed from the catalogue landing page (cached per instance)."""
        if self._site_cats_result is not None:
            return self._site_cats_result
        page, err = self._get(self.LANDING)
        if err:
            return err
        items = self._parse_categories(page)
        if not items:
            return self._layout("catalogue landing has no category menu links", self.LANDING)
        self._site_cats = items
        self._site_cats_result = {"items": items, "total": len(items), "source": self.KEY,
                                  "source_url": self.LANDING}
        return self._site_cats_result

    def _live_categories(self):
        if self._site_cats is not None:
            return self._site_cats, None
        res = self.categories()
        if "error" in res:
            return None, res
        return self._site_cats or [], None

    def _pick_category(self, category):
        """Exact catalogue id / slug / name first, then resolve_category / a name match against the
        site's own categories -> (category dict, None) or (None, error dict) or (None, None)."""
        cats, err = self._live_categories()
        if err:
            return None, err
        t = _low(category)
        if not t:
            return None, None
        for c in cats:
            if t == c["id"] or t == c["slug"] or t == f"{c['id']}-{c['slug']}":
                return c, None
        for c in cats:
            if _fold(t) == _fold(c["name"]):
                return c, None
        canon = resolve_category(t)
        if canon:
            cands = [t] + CATEGORIES[canon]["ka"] + CATEGORIES[canon]["en"] + CATEGORIES[canon]["ru"]
            hits = []
            for idx, c in enumerate(cats):
                score = _name_score(c["name"], cands)
                if score > 0:
                    hits.append((score, idx, c))
            if hits:
                return min(hits, key=lambda x: (-x[0], x[1]))[2], None
        # last resort: the typed words against the site's category names
        if len(_words(t)) >= 1:
            hits = [(len(_words(t)), idx, c) for idx, c in enumerate(cats)
                    if all(any(_word_same(w, nw) for nw in _words(c["name"])) for w in _words(t))]
            if hits:
                return min(hits, key=lambda x: (-x[0], x[1]))[2], None
        return None, None

    # ── parsing ──
    def _parse_record(self, raw: str, url: str) -> dict:
        raw = re.sub(r"<!--.*?-->", " ", raw or "", flags=re.S)
        leg = re.search(r"<legend\b[^>]*>(.*?)</legend>", raw, re.S)
        tm = re.search(r'id="title"[^>]*>(.*?)</(?:span|div)>', leg.group(1) if leg else raw, re.S)
        name = _text(tm.group(1)) if tm else ""
        if not name:
            return {}
        idm = re.search(r"\(ID:(\d+)\)", raw)
        cid = idm.group(1) if idm else ""

        addr = ""
        dm = re.search(r'<div\b[^>]*\bid="address"[^>]*>(.*?)</div>', raw, re.S)
        if dm:
            addr = _text(dm.group(1))
        if not addr:
            am = re.search(r'title="მისამართი"[^>]*>(.*?)</(?:span|a|div)>', raw, re.S)
            if am:
                addr = _text(am.group(1))
        addr = re.sub(r"^\s*(?:მისამართი|address)\s*:?\s*", "", addr, flags=re.I).strip()

        def labelled(title):
            return [_text(m.group(1)) for m in re.finditer(
                r'<span\b[^>]*title="' + re.escape(title) + r'"[^>]*>(.*?)</(?:span|a|div)>', raw, re.S)]

        phones = []
        for label in ("ტელეფონი", "მობილური"):
            for value in labelled(label):
                phones += _phone_parts(value)

        emails = []
        for m in re.finditer(r'href="mailto:([^"]+)"', raw, re.S):
            e = urllib.parse.unquote(_html.unescape(m.group(1)).split("?", 1)[0])
            if e:
                emails.append(e)
        for e in _EMAIL_RX.findall(_text(raw)):
            if e not in emails:
                emails.append(e)

        website = ""
        extra_sites = []
        anchors = []
        for am in re.finditer(r"<a\b([^>]*)>(.*?)</a>", raw, re.S):
            attrs, inner = am.group(1), am.group(2)
            if 'title="ვებ გვერდი"' in attrs:
                anchors.append((attrs, inner))
        if not anchors:
            im = re.search(r'title="ვებ გვერდი"[^>]*>', raw)
            if im:
                after = raw[im.end():im.end() + 700]
                nm = re.search(r"<a\b([^>]*)>(.*?)</a>", after, re.S)
                if nm:
                    anchors.append((nm.group(1), nm.group(2)))
        for attrs, inner in anchors:
            hm = re.search(r'href="([^"]*)"', attrs, re.S)
            cleaned = _clean_site_url(hm.group(1) if hm else "") or _clean_site_url(_text(inner))
            if cleaned:
                if not website:
                    website = cleaned
                elif cleaned != website:
                    extra_sites.append(cleaned)

        cats = []
        cb = re.search(r'<div\b[^>]*\bid="categories"[^>]*>(.*?)</div>', raw, re.S)
        if cb:
            for m in re.finditer(r'<a\b[^>]*href="[^"]*\d+-[a-z0-9-]+\.html"[^>]*>(.*?)</a>', cb.group(1), re.S):
                t = _text(m.group(1))
                if t and t not in cats:
                    cats.append(t)

        return self._rec(url, name, categories=cats, city=_city_token(addr), address=addr, phones=phones,
                         emails=emails, website=website, socials=extra_sites, source_id=cid)

    def _parse_page(self, page: str, url: str) -> tuple:
        fieldsets = re.findall(r'<fieldset class="abc_catalog">(.*?)</fieldset>', page or "", re.S)
        items = []
        for raw in fieldsets:
            rec = self._parse_record(raw, url)
            if rec:
                items.append(rec)
        return items, fieldsets

    def _max_page(self, page: str, current: int):
        m = re.search(r'<div class="pagination"[^>]*>(.*?)</div>', page or "", re.S)
        if not m:
            return None
        nums = [int(x) for x in re.findall(r"""href=['"][^'"]*/page/(\d+)['"]""", m.group(1))]
        return max(nums + [current]) if nums else current

    # ── search ──
    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        p, err = self._page_no(page)
        if err:
            return err
        q = " ".join(str(query or "").split())
        cat_raw = " ".join(str(category or "").strip().lower().split())
        city_raw = " ".join(str(city or "").split())

        applied, not_applied, note = {}, [], ""
        cat = None
        if q:
            if len(q) > 200:
                return self._err("query must be at most 200 characters", "bad_input")
            url = f"{self.BASE}/search/12/{urllib.parse.quote(q, safe='')}/page/{p}"
            applied = {"query": q}
            if cat_raw:
                not_applied.append("category")
            if city_raw:
                not_applied.append("city")
            note = "Site-wide catalogue search. " + ("category and city were not applied upstream. " if not_applied
                                                     else "")
        elif cat_raw:
            cat, perr = self._pick_category(cat_raw)
            if perr:
                return perr
            if cat is None:
                return self._na(f"lari.ge has no category matching {str(category)[:60]!r} "
                                "(categories() lists the site's own catalogue categories)")
            stem_url = f"{self.BASE}/{cat['id']}-{cat['slug']}"
            url = f"{stem_url}.html" if p == 1 else f"{stem_url}/page/{p}"
            applied = {"category": cat["name"] or cat["id"]}
            if city_raw:
                not_applied.append("city")
                note = "No city filter upstream: the city is in the address text - filter locally."
        else:
            if city_raw:
                return self._na("lari.ge has no city-only listing; pass a category or a query")
            return self._err("lari.ge needs a category or a query", "bad_input")

        page_text, err = self._get(url)
        if err:
            return err
        items, fieldsets = self._parse_page(page_text, url)
        max_page = self._max_page(page_text, p)
        has_pagination = max_page is not None
        max_page = max_page or p

        if not fieldsets:
            if has_pagination or _page_has_marker(page_text, '<div id="content">', "id='content'",
                                                  'class="pagination"', "abc_catalog"):
                total = 0 if p == 1 else None
                return self._result([], total=total, page=p, has_more=False, url=url, applied=applied,
                                    not_applied=not_applied, note=(note + " No records on this page.").strip())
            return self._layout("no fieldset.abc_catalog records and no catalogue page markers", url)

        if p > max_page:
            total = 0 if p == 1 else None
            return self._result([], total=total, page=p, has_more=False, url=url, applied=applied,
                                not_applied=not_applied,
                                note=(note + f" Page {p} is past the last page ({max_page}).").strip())

        total = len(items) if max_page <= 1 and p == 1 else None
        has_more = p < max_page
        return self._result(items, total=total, page=p, has_more=has_more, url=url, applied=applied,
                            not_applied=not_applied, note=note)


# ══════════════════════════════════════════════════════════════
# market.ge
# ══════════════════════════════════════════════════════════════
class MarketSource(_MoreCatalog):
    """market.ge — legacy static Georgian business directory (57 category pages)."""

    KEY = "market"
    HOST = "market.ge"
    LABEL = "Market.ge - Georgian business directory"
    TIER = 2
    DEFAULT = False
    ACCESS = "html"
    COVERAGE = ("Georgia (mostly Tbilisi), legacy static directory: 57 English-slug category pages, low "
                "coverage and few entries per category (e.g. Dentistry 4, Bars/Cafe ~16; checked " + CHECKED + ")")
    GIVES = ("name", "categories", "city", "region", "address", "phones", "emails", "website", "description")
    FILTERS = ("category", "city")
    LIMITS = ("Opt-in Tier 2 (never a default source): low coverage and stale legacy listings with no update "
              "dates, no 9-digit ID codes, no legal names, no coordinates or socials, no detail pages. robots.txt "
              "(" + CHECKED + "): HTTP 404 (no restrictions published); no terms-of-use or privacy page found. "
              "57 static category pages (/directory/<slug>.html), a single page per category (no pagination); no "
              "site search (the homepage search box is an external Google Custom Search) and no city filter (the "
              "city is inside the address text - filter locally); fax and working hours are published inline "
              "and hours are returned in description. 11-digit numbers are never returned.")
    REGIONS = ()
    HEALTH_QUERY = {"category": "dentistry"}
    BASE = "https://market.ge"
    PAGE_SIZE = 0

    # canonical CATEGORIES slug -> live market.ge directory slug (homepage link list)
    CATEGORY_MAP = {
        "hotel": "travel", "travel_agency": "travel",
        "restaurant": "bars", "cafe_bar": "bars",
        "dental": "dentistry", "clinic": "health", "pharmacy": "health",
        "beauty": "fashion", "construction": "architecture", "real_estate": "realestate",
        "auto_service": "automotive", "logistics": "transportation", "retail": "sales",
        "food_production": "food", "it": "computers", "marketing": "marketing",
        "accounting": "accounting", "education": "education", "entertainment": "entertainment",
        "furniture": "furniture", "manufacturing": "manufacturing",
    }

    def __init__(self, rate_limit: float = 1.3):
        super().__init__(rate_limit=rate_limit)
        self._site_cats = None
        self._site_cats_result = None

    # ── categories ──
    def _parse_categories(self, page: str) -> list:
        out, seen = [], set()
        for m in re.finditer(r'<a\b[^>]*href=["\'](?:https?://(?:www\.)?market\.ge/)?directory/'
                             r'([a-z0-9_-]+)\.html["\'][^>]*>(.*?)</a>', page or "", re.S | re.I):
            slug = m.group(1).lower()
            name = _text(m.group(2))
            if not name or slug in seen:
                continue
            seen.add(slug)
            out.append({"id": slug, "slug": slug, "name": name,
                        "url": f"{self.BASE}/directory/{slug}.html", "canonical": resolve_category(name)})
        return out

    def categories(self) -> dict:
        """The live directory category list parsed from the homepage (cached per instance)."""
        if self._site_cats_result is not None:
            return self._site_cats_result
        page, err = self._get(self.BASE + "/")
        if err:
            return err
        items = self._parse_categories(page)
        if not items:
            return self._layout("homepage has no /directory/<slug>.html links", self.BASE + "/")
        self._site_cats = items
        self._site_cats_result = {"items": items, "total": len(items), "source": self.KEY,
                                  "source_url": self.BASE + "/"}
        return self._site_cats_result

    def _live_categories(self):
        if self._site_cats is not None:
            return self._site_cats, None
        res = self.categories()
        if "error" in res:
            return None, res
        return self._site_cats or [], None

    def _pick_category(self, category):
        """-> (slug, live label, None) | (None, None, error dict) | (None, None, None).
        A canonical category mapped to a site slug or a raw mapped slug is accepted without a request;
        other raw slugs and labels are looked up in the live homepage category list."""
        t = _low(category)
        if not t:
            return None, None, None
        canon = resolve_category(t)
        if canon in self.CATEGORY_MAP:
            return self.CATEGORY_MAP[canon], "", None
        if t in self.CATEGORY_MAP.values():
            return t, "", None
        cats, err = self._live_categories()
        if err:
            return None, None, err
        for c in cats:
            if t == c["slug"] or _fold(t) == _fold(c["name"]):
                return c["slug"], c["name"], None
        if canon:
            cands = [t] + CATEGORIES[canon]["ka"] + CATEGORIES[canon]["en"] + CATEGORIES[canon]["ru"]
            hits = []
            for idx, c in enumerate(cats):
                score = _name_score(c["name"], cands)
                if score > 0:
                    hits.append((score, idx, c))
            if hits:
                best = min(hits, key=lambda x: (-x[0], x[1]))[2]
                return best["slug"], best["name"], None
        if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,40}", t):
            hits = [(len(_words(t)), idx, c) for idx, c in enumerate(cats)
                    if all(any(_word_same(w, nw) for nw in _words(c["name"])) for w in _words(t))]
            if hits:
                best = min(hits, key=lambda x: (-x[0], x[1]))[2]
                return best["slug"], best["name"], None
        return None, None, None

    # ── parsing ──
    def _parse_listing(self, page: str, url: str) -> tuple:
        """-> (items, category label, found_container)."""
        m = re.search(r'<div[^>]*class=["\']?txt["\']?[^>]*>(.*?)</div>', page or "", re.S | re.I)
        if not m:
            return [], "", False
        seg = m.group(1)
        label = ""
        for cm in re.finditer(r"<center\b[^>]*>(.*?)</center>", seg, re.S | re.I):
            bm = re.search(r"<b>(.*?)</b>", cm.group(1), re.S | re.I)
            if bm and _text(bm.group(1)):
                label = _text(bm.group(1))
                break
        clean = re.sub(r"<center\b[^>]*>.*?</center>", " ", seg, flags=re.S | re.I)
        clean = re.sub(r"<a\s+name=[^>]*>\s*</a>", " ", clean, flags=re.I)
        clean = re.sub(r"<(script|style)\b.*?</\1>", " ", clean, flags=re.S | re.I)
        blocks = re.split(r"(?:<br\s*/?>\s*){2,}", clean, flags=re.I)
        items = []
        for block in blocks:
            lines = re.split(r"<br\s*/?>", block, flags=re.I)
            start = next((i for i, ln in enumerate(lines) if re.match(r"\s*<b>", ln, re.I)), None)
            if start is None:
                continue
            first_line = lines[start]
            nm = re.search(r"<b>(.*?)</b>", first_line, re.S | re.I)
            name = _text(nm.group(1)) if nm else ""
            if not name:
                continue
            tagline = _text(first_line[nm.end():]) if nm else ""
            tagline = re.sub(r"^[\s\-–—:]+", "", tagline).strip()
            phones, emails, addresses, sites, specialty, hours_text = [], [], [], [], "", ""
            for raw_line in lines[start + 1:]:
                stripped = raw_line.strip()
                if not stripped or re.match(r"<b>", stripped, re.I) or re.match(r"<a\b", stripped, re.I):
                    continue
                line_text = _text(stripped)
                if not line_text:
                    continue
                low = line_text.lower()
                lm = re.match(r"^(address)\b[^:]*:\s*(.*)$", low, re.I)
                if lm:
                    addresses.append(line_text.split(":", 1)[1].strip() if ":" in line_text else "")
                    continue
                lm = re.match(r"^(tel|mobile)\b[^:]*:\s*(.*)$", low, re.I)
                if lm:
                    phones += _phone_parts(line_text.split(":", 1)[1])
                    continue
                if re.match(r"^(fax|to call)\b", low, re.I):
                    continue
                lm = re.match(r"^e-?mail\b[^:]*:\s*(.*)$", low, re.I)
                if lm:
                    for hm in re.finditer(r'href=["\']?mailto:([^"\'>?\s]+)', stripped, re.I):
                        e = urllib.parse.unquote(_html.unescape(hm.group(1)))
                        if e:
                            emails.append(e)
                    for e in _EMAIL_RX.findall(_text(stripped)):
                        if e not in emails:
                            emails.append(e)
                    continue
                lm = re.match(r"^web(?:site)?\b[^:]*:\s*(.*)$", low, re.I)
                if lm:
                    cands = []
                    for am in re.finditer(r"<a\b([^>]*)>(.*?)</a>", stripped, re.S | re.I):
                        hm = re.search(r'href=["\']?([^"\'\s>]+)', am.group(1), re.I)
                        cands += [hm.group(1) if hm else "", _text(am.group(2))]
                    if not cands:
                        cands = [line_text.split(":", 1)[1].strip()]
                    for c in cands:
                        cleaned = _clean_site_url(c)
                        if cleaned:
                            sites.append(cleaned)
                    continue
                lm = re.match(r"^(working days and hours|hours|working hours)\b[^:]*:\s*(.*)$", low, re.I)
                if lm:
                    hours_text = line_text.split(":", 1)[1].strip()
                    continue
                if re.match(r"^[^:]{1,40}:", line_text):
                    continue
                if not specialty:
                    specialty = line_text
            address = re.sub(r"\s+([,;])", r"\1", addresses[0]).strip() if addresses else ""
            category = label or ""
            cats = [category] if category else []
            desc_parts = []
            if specialty:
                desc_parts.append(specialty)
            elif tagline:
                desc_parts.append(tagline)
            if hours_text:
                desc_parts.append("Working days and hours: " + hours_text)
            items.append(self._rec(
                url, name, categories=cats, city=_city_token(address), address=address,
                phones=phones, emails=emails, website=sites[0] if sites else "",
                socials=sites[1:] if len(sites) > 1 else [], description="; ".join(desc_parts),
            ))
        return items, label, True

    # ── search ──
    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        p, err = self._page_no(page)
        if err:
            return err
        q = " ".join(str(query or "").split())
        if q:
            return self._na("market.ge has no site search (its homepage search box is an external Google Custom "
                            "Search); pass a category")
        if p > 1:
            return self._na("market.ge category pages are single static pages (page 1 only)")
        city_raw = " ".join(str(city or "").split())
        cat_raw = " ".join(str(category or "").strip().lower().split())
        if not cat_raw:
            if city_raw:
                return self._na("market.ge has no city-only listing; pass a category")
            return self._err("market.ge needs a category", "bad_input")
        slug, live_label, perr = self._pick_category(cat_raw)
        if perr:
            return perr
        if not slug:
            return self._na(f"market.ge has no directory category matching {str(category)[:60]!r} "
                            "(categories() lists its 57 pages)")
        url = f"{self.BASE}/directory/{slug}.html"
        page_text, err = self._get(url)
        if err:
            if err.get("error_code") == "not_found":
                return self._result([], total=0, page=1, has_more=False, url=url,
                                    applied={"category": live_label or slug},
                                    not_applied=["city"] if city_raw else [],
                                    note="no directory page for this category")
            return err
        items, label, found = self._parse_listing(page_text, url)
        if not found:
            return self._layout("no <div class=txt> listing block on the category page", url)
        not_applied = ["city"] if city_raw else []
        note = "Legacy static category page (no pagination, no detail pages). " + (
            "The site has no city filter: the city is in the address text - filter locally. " if city_raw else "")
        return self._result(items, total=len(items), page=1, has_more=False, url=url,
                            applied={"category": label or live_label or slug}, not_applied=not_applied,
                            note=note.strip())


SOURCES = [ExpertClubSource, LariSource, MarketSource]


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    failed = 0
    for cls in SOURCES:
        src = cls()
        h = src.health()
        ok = bool(h.get("ok"))
        print(f"CHECK {src.KEY} health: {'OK' if ok else 'FAIL'} http={h.get('http_status')} records={h.get('records')} "
              f"total={h.get('total')} ms={h.get('elapsed_ms')} sample={h.get('sample')} "
              f"{h.get('error_code') or ''} {h.get('error') or ''}".rstrip())
        failed += not ok
    print(f"\n{'ALL CHECKS PASSED' if not failed else str(failed) + ' CHECK(S) FAILED'}")
    sys.exit(1 if failed else 0)
