#!/usr/bin/env python3
"""
business_catalogs_api.py — business catalogues and association member lists (source adapters)
==============================================================================================
Adapters of the business-search layer (contract: ``business_common.BusinessSource``). One class =
one host; each does plain HTTP + parsing and returns ``business_common.record()`` records with
provenance. No cache, no threads, no merging here (``business_api`` does that).

  * GoBatumiAPI           gobatumi.com — Adjara tourism catalogue (public JSON API of the site's own
                          catalogue page): accommodation, restaurants, cafes / bars, wine cellars,
                          entertainment, spa & sport, shopping. Phone, e-mail, website, Facebook,
                          address, coordinates. Region-bound: Adjara only.
  * TradeWithGeorgiaAPI   tradewithgeorgia.com — exporters' catalogue (SSR HTML). The listing gives
                          name + sector only; ``company()`` gives contacts and the published
                          business contact person.
  * CompaniaAPI           compania.ge — business directory (HTML listing + JSON-LD on the company
                          page): ID code, director, phone, e-mail, website. Opt-in (see LIMITS).
  * BagAPI, IccaAPI, EugbcAPI, AmchamAPI — association member lists (name + website / description);
                          one list request per call, filtered locally by member name. Opt-in.

Everything below was checked live on 2026-12-16 with the honest ``business_common.UA``:

gobatumi.com      robots.txt: "User-agent: * / Disallow:" (nothing closed). ``GET /api/catalog?locale=ka
                  &category[]=<id>&place[]=<id>&page=N`` -> Laravel paginator, 30 per page, exact total.
                  Several ``category[]`` ids = OR (the site's own filter form sends ids); slugs work
                  only one at a time (two slugs -> HTTP 500); ``place_id[]`` is ignored by the server.
                  ``GET /api/getCatalogData?locale=ka`` -> categories (24), places (20), regions (6).
                  ``GET /api/search?locale=ka&q=`` -> site search; ``data.catalog.byTitle`` rows carry
                  the facility with its contacts. Detail page ``/ka/catalog/<slug>`` (unknown -> 404).
tradewithgeorgia.com  robots.txt: "User-agent: * / Disallow:". ``GET /companies?q=&category=<id>&page=N``,
                  12 cards per page, "N Results", a page past the end = no cards. Profile
                  ``/companies/<id>`` (unknown -> 404).
compania.ge       robots.txt: Allow /, Crawl-delay 1, Disallow /admin/ /dashboard/ /api/ /storage/
                  /vendor/ — only ``/companies`` and ``/<id>/<slug>`` are requested. ``GET /companies?
                  category=<exact tag>&search=<text>&page=N``, 20 cards per page; the search does not
                  match ID codes and ``/<id>`` alone is 404 (no lookup by ID code). Individual
                  entrepreneurs' pages carry the 11-digit personal number in the URL: never requested,
                  never returned.
associations      bag.ge has no robots.txt (the CMS answers the path with its HTML shell); icca.ge and
                  eugbc.net allow everything; amcham.ge serves only the commented content-signals
                  notice with no signal and no rule (quoted in AmchamAPI.LIMITS).

Zero dependencies (stdlib only).

Usage:
    from business_catalogs_api import GoBatumiAPI, SOURCES
    GoBatumiAPI().search(category="hotel", city="batumi")
"""

import html as _html
import json
import re
import sys
import urllib.parse

from business_common import (CATEGORIES, CITIES, BusinessSource, _fold, jsonld_blocks, norm_city, norm_website,
                             record, resolve_category)

CHECKED = "2026-12-16"
_GEORGIAN = re.compile(r"[ა-ჰ]")
_PERSONAL_NO = re.compile(r"(?<![\d+])\d{11}(?!\d)")
_IE_PREFIX = re.compile(r"^(?:ie\b|i/e\b|individual entrepreneur\b|ი/მ|ი\.მ\.?|ინდივიდუალური მეწარმე)", re.I)


# ── helpers ─────────────────────────────────────────────────────
def _text(fragment) -> str:
    """Visible text of an HTML fragment (tags dropped, entities decoded, whitespace collapsed)."""
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>|<!--.*?-->", " ", str(fragment or ""))
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    return " ".join(_html.unescape(s).replace("\xa0", " ").split())


def _low(s) -> str:
    return " ".join(str(s or "").lower().split())


def _words(s) -> list:
    return re.findall(r"[^\W_]+", _low(s))


def _word_hit(word: str, name_words) -> bool:
    """`word` equals a name word or is its stem ("კლუბი" ~ "კლუბები", "hostel" ~ "hostels")."""
    stem = word[:-1] if len(word) > 4 and word.endswith("ი") else word
    return any(n == word or (len(stem) >= 3 and n.startswith(stem)) for n in name_words)


def _site_name_match(text, names: dict, fuzzy: bool = True):
    """names: {key: [site category name, ...]} -> the key whose name equals `text` (case-insensitive);
    with `fuzzy`, else the key whose name contains every word of `text` (shortest name wins)."""
    t = _low(text)
    if not t:
        return None
    for key, ns in names.items():
        if any(t == _low(n) for n in ns):
            return key
    if not fuzzy:
        return None
    tw, best = _words(t), None
    for key, ns in names.items():
        for n in ns:
            nw = _words(n)
            if tw and all(_word_hit(w, nw) for w in tw) and (best is None or len(n) < best[0]):
                best = (len(n), key)
    return best[1] if best else None


def _resolve(text, canon_map: dict, site_names: dict):
    """Free text / canonical slug -> ("canon", slug) | ("site", key) | (None, slug or "").

    An exact canonical slug or synonym wins when the site maps it; then an exact site category name;
    then a canonical slug found inside the text; then a word match against the site's names."""
    t = _low(text)
    slug = resolve_category(t)
    if slug and slug in canon_map:
        c = CATEGORIES[slug]
        if t == slug or t in c["ka"] + c["en"] + c["ru"]:
            return "canon", slug
    key = _site_name_match(t, site_names, fuzzy=False)
    if key is not None:
        return "site", key
    if slug and slug in canon_map:
        return "canon", slug
    key = _site_name_match(t, site_names)
    if key is not None:
        return "site", key
    return None, slug


def _coord(v):
    try:
        f = round(float(str(v).strip()), 6)
    except (TypeError, ValueError):
        return None
    return f if f else None


def _href_ok(href) -> str:
    h = _html.unescape(str(href or "")).strip()
    return "" if h in ("", "#") or h.lower().startswith(("javascript:", "mailto:", "tel:")) else h


class _Catalog(BusinessSource):
    """Shared plumbing of the adapters in this module (result shape, page check, record scrub)."""

    BASE = ""
    PAGE_SIZE = 0

    def _page_no(self, page):
        try:
            n = int(page)
        except (TypeError, ValueError):
            n = 0
        if n < 1 or isinstance(page, bool):
            return None, self._err("page must be an integer >= 1", "bad_input")
        return n, None

    def _result(self, items, *, total, page, has_more, url, applied=None, not_applied=(), note="") -> dict:
        a = {"category": "", "city": "", "query": ""}
        a.update(applied or {})
        return {"items": items, "total": total, "page": page, "has_more": has_more, "source": self.KEY,
                "source_url": url, "applied": a, "not_applied": list(not_applied), "note": note}

    def _rec(self, source_url, name, **kw) -> dict:
        """business_common.record() + a last guard: an 11-digit number never survives in a text field."""
        rec = record(self.KEY, source_url, name, **kw)
        for k in ("name", "legal_name", "address", "description", "director"):
            if rec.get(k) and _PERSONAL_NO.search(rec[k]):
                rec[k] = _PERSONAL_NO.sub("[number withheld]", rec[k])
        return rec

    def _not_found(self, source_id, url) -> dict:
        return {"found": False, "source": self.KEY, "source_id": str(source_id), "source_url": url}


# ── gobatumi.com ────────────────────────────────────────────────
class GoBatumiAPI(_Catalog):
    """Adjara tourism catalogue of the Department of Tourism and Resorts of Adjara (gobatumi.com)."""

    KEY = "gobatumi"
    HOST = "gobatumi.com"
    LABEL = "GoBatumi - Adjara tourism catalogue (Department of Tourism and Resorts of Adjara)"
    TIER = 1
    DEFAULT = True
    ACCESS = "json_api"
    COVERAGE = ("Adjara only: tourism / HoReCa businesses - accommodation, restaurants, cafes, bars, wine "
                "cellars, entertainment, spa & sport, shopping (Batumi alone: 424 entries on " + CHECKED + ")")
    GIVES = ("name", "categories", "city", "region", "address", "phones", "emails", "website", "socials",
             "description", "lat", "lon")
    FILTERS = ("category", "city", "query")
    LIMITS = ("robots.txt (" + CHECKED + "): 'User-agent: * / Disallow:' - nothing is closed, /api/ included. "
              "User agreement (/ka/samomx-setanxmeba): materials may be used for personal purposes with the "
              "source named (Gobatumi.com); printing, copying, reproduction or publication for commercial "
              "use needs the Tourism Department's permission - cite the source and do not republish the "
              "catalogue. One call = one request (30 entries per page); a name query uses the site search, "
              "which cannot be combined with a category and has no paging (its rows carry no categories, so a "
              "name query + category is not applicable; a name query + city is filtered on the records "
              "locally). No ID codes. Contacts are supplied by the businesses and can be outdated.")
    REGIONS = ("adjara",)
    HEALTH_QUERY = {"category": "hotel", "city": "batumi"}
    BASE = "https://gobatumi.com"
    PAGE_SIZE = 30

    # id -> (slug, ka title, en title, ru title) - the live list of /api/getCatalogData (2026-12-16)
    SITE_CATEGORIES = {
        1: ("sastumroebi", "სასტუმროები", "High class hotels", "ВЫСОКОКЛАССНЫЕ ГОСТИНИЦЫ"),
        2: ("sasualobiujetiani-sastumroebi", "საშუალობიუჯეტიანი სასტუმროები", "Middle budget hotels",
            "ГОСТИНИЦЫ СРЕДНЕГО КЛАССА"),
        3: ("dabalbiujetiani-sastumroebi", "დაბალბიუჯეტიანი სასტუმროები", "Low budget hotels", "БЮДЖЕТНЫЕ ГОСТИНИЦЫ"),
        4: ("aparthotels", "აპარტ-ოტელი", "Aparthotels", "АПАРТ-ОТЕЛЬ"),
        5: ("saojaxo-sastumroebi", "საოჯახო სასტუმროები", "Guesthouses", "ГОСТЕВЫЕ ДОМА"),
        6: ("hostelebi", "ჰოსტელები", "Hostels", "ХОСТЕЛЫ"),
        7: ("rural-houses", "სახლი სოფლად", "Rural houses", "СЕЛЬСКИЕ ДОМА"),
        8: ("camping", "კემპინგი", "Camping", "КЕМПИНГ"),
        23: ("restornebi", "რესტორნები", "Restaurants", "РЕСТОРАНЫ"),
        24: ("rvinis-marnebi", "ღვინის მარნები", "Wine cellars", "ВИННЫЕ ПОГРЕБА"),
        25: ("kafeebi", "კაფეები", "Cafes", "КАФЕ"),
        26: ("pabebi", "პაბები", "Pubs", "ПАБЫ"),
        27: ("barebi", "ბარები", "Bars", "БАРЫ"),
        30: ("ramis-klubebi", "ღამის კლუბები", "Night clubs", "НОЧНЫЕ КЛУБЫ"),
        31: ("fast-food", "სწრაფი კვება", "Fast food", "БЫСТРОЕ ПИТАНИЕ"),
        32: ("launji", "ლაუნჯი", "Lounges", "Лаундж"),
        45: ("entertainment", "გართობა", "Entertainment", "РАЗВЛЕЧЕНИЯ"),
        46: ("sightseeing-and-culture", "სანახაობა და კულტურა", "Sightseeing and culture",
             "ДОСТОПРИМЕЧАТЕЛЬНОСТИ И КУЛЬТУРА"),
        47: ("spa-and-sport", "სპა და სპორტი", "Spa and sport", "СПА И СПОРТ"),
        48: ("tours-and-routes", "ტურები და მარშრუტები", "Tours and routes", "ТУРЫ И МАРШРУТЫ"),
        49: ("shopping", "შოპინგი", "Shopping", "ШОПИНГ"),
        51: ("statistika", "სტატისტიკა", "", ""),
        52: ("expedia", "Expedia", "", ""),
        53: ("shemotsmebuli-sastumroebi-covid19", "შემოწმებული სასტუმროები - Covid19", "Checked Hotels",
             "COVID - 19 Regulation"),
    }
    # canonical slug -> site category ids (several ids = OR in one request)
    CATEGORY_MAP = {
        "hotel": (1, 2, 3, 4, 5, 6),
        "restaurant": (23,),
        "cafe_bar": (25, 26, 27, 32),
        "winery": (24,),
        "entertainment": (45, 30),
        "fitness": (47,),
        "retail": (49,),
    }
    # place id -> (ka, en, ru) - localities of the catalogue's place filter
    PLACES = {
        1: ("აჭარისწყალი", "Adjaristskali", "Аджарисцхали"),
        2: ("ბათუმი", "Batumi", "Батуми"),
        3: ("ბეშუმი", "Beshumi", "Бешуми"),
        4: ("გონიო", "Gonio", "Гонио"),
        5: ("გობრონეთი", "Gobroneti", "Гобронети"),
        6: ("გოდერძი", "Goderdzi", "Годердзи"),
        7: ("გომარდული", "Gomarduli", "Гомардули"),
        8: ("დანისპარაული", "Danisparauli", "Даниспараули"),
        9: ("ქედლები", "Kedlebi", "Кедлеби"),
        10: ("ქობულეთი", "Kobuleti", "Кобулети"),
        11: ("კვარიათი", "Kvariati", "Квариати"),
        12: ("მახინჯაური", "Makhinjauri", "Махинджаури"),
        13: ("მწვანე კონცხი", "Green cape", "Зеленый Мыс"),
        14: ("მერისი", "Merisi", "Мериси"),
        15: ("ნიგაზეული", "Nigazeuli", "Нигазеули"),
        16: ("სარფი", "Sarpi", "Сарпи"),
        17: ("ჩაქვი", "Chakvi", "Чакви"),
        18: ("ჩაქვისთავი", "Chakvistavi", "Чаквистави"),
        19: ("ციხისძირი", "Tsikhisdziri", "Цихисдзири"),
        20: ("ცხემლარა", "Ckhemlara", "Цхемлара"),
    }

    # ── filters ──
    def _place(self, city):
        """-> (place id, None) or (None, reason it cannot be served)."""
        t = _low(city)
        slug = norm_city(t)
        if slug and CITIES[slug]["region"] != "adjara":
            return None, (f"gobatumi.com covers Adjara only; '{city}' is in the region "
                          f"'{CITIES[slug]['region']}'")
        names = set(CITIES[slug]["names"]) if slug else set()
        for pid, (ka, en, ru) in self.PLACES.items():
            if ka in names or t in (ka, en.lower(), _low(ru)):
                return pid, None
        return None, (f"gobatumi.com has no place '{city}' (it covers Adjara only; places: "
                      + ", ".join(en for _, en, _ in self.PLACES.values()) + ")")

    def _site_cats(self, category):
        """-> (ids tuple, None) or (None, reason)."""
        names = {cid: [v for v in (slug, ka, en, ru) if v]
                 for cid, (slug, ka, en, ru) in self.SITE_CATEGORIES.items()}
        kind, key = _resolve(category, self.CATEGORY_MAP, names)
        if kind == "canon":
            return self.CATEGORY_MAP[key], None
        if kind == "site":
            return (key,), None
        return None, (f"gobatumi.com has no category for '{category}'"
                      + (f" (canonical '{key}')" if key else "") + "; its categories: "
                      + ", ".join(v[2] or v[1] for v in self.SITE_CATEGORIES.values()))

    # ── records ──
    def _facility(self, f: dict, title="", address="", description="", categories=None) -> dict:
        try:
            pid = int(f.get("place_id") or 0)
        except (TypeError, ValueError):
            pid = 0
        city = self.PLACES.get(pid, ("", "", ""))[0]
        slug = str(f.get("slug") or "")
        coords = f.get("coordinates") if isinstance(f.get("coordinates"), dict) else {}
        address, emails = str(address or f.get("address") or ""), [f.get("email")]
        if "@" in address:          # some entries carry the e-mail in the address field
            emails, address = emails + [address], ""
        return self._rec(
            f"{self.BASE}/ka/catalog/{urllib.parse.quote(slug)}" if slug else f"{self.BASE}/ka/catalog",
            title or f.get("title"), categories=categories or [], city=city, region="adjara",
            address=address, phones=f.get("phone"), emails=emails,
            website=f.get("website") or "", socials=[f.get("social")],
            description=description or _text(f.get("other_services")), lat=_coord(coords.get("lat")),
            lon=_coord(coords.get("lng")), source_id=slug, area_code="" if norm_city(city) else "422")

    # ── search ──
    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        """One page of the catalogue (30 entries). `category`: canonical slug / free text / a site
        category slug or title ("hostelebi", "Wine cellars"); `city`: a place of Adjara; `query`: a
        name search (site search; category and city are then NOT applied by the site)."""
        page, err = self._page_no(page)
        if err:
            return err
        q = " ".join(str(query or "").split())
        place = None
        if _low(city):
            place, reason = self._place(city)
            if reason:
                return self._na(reason)
        if q:
            return self._search_by_name(q, bool(_low(category)), place is not None, page)
        cats = ()
        if _low(category):
            cats, reason = self._site_cats(category)
            if reason:
                return self._na(reason)
        params = "locale=ka" + "".join(f"&category[]={c}" for c in cats)
        if place:
            params += f"&place[]={place}"
        url = f"{self.BASE}/api/catalog?{params}&page={page}"
        data, err = self._get_json(url)
        if err:
            return err
        fac = data.get("facilities") if isinstance(data, dict) else None
        if not isinstance(fac, dict) or not isinstance(fac.get("data"), list) or "total" not in fac:
            return self._err("gobatumi.com /api/catalog no longer returns a 'facilities' paginator",
                             "layout_changed", url=url)
        titles = [self.SITE_CATEGORIES[c][1] for c in cats]
        items = [self._facility(f, categories=titles if len(titles) == 1 else None)
                 for f in fac["data"] if isinstance(f, dict) and f.get("title")]
        if fac["data"] and not items:
            return self._err("gobatumi.com facility rows have no 'title' any more", "layout_changed", url=url)
        total = int(fac.get("total") or 0)
        last = int(fac.get("last_page") or 1)
        note = ""
        if len(cats) > 1:
            note = ("Several site categories were combined (OR): " + ", ".join(titles) + ". The API does not "
                    "say which one an entry belongs to; pass one site category for an exact label.")
        return self._result(items, total=total, page=page, has_more=page < last, url=url,
                            applied={"category": ", ".join(self.SITE_CATEGORIES[c][0] for c in cats),
                                     "city": self.PLACES[place][0] if place else ""}, note=note)

    def _search_by_name(self, q, had_category, had_city, page):
        if had_category:
            return self._na("gobatumi.com name search cannot filter by category and its search rows carry "
                            "no categories; search by name or by category, not both")
        url = f"{self.BASE}/api/search?locale=ka&q={urllib.parse.quote(q)}"
        data, err = self._get_json(url)
        if err:
            return err
        cat = (data.get("data") or {}).get("catalog") if isinstance(data, dict) and isinstance(data.get("data"), dict) else None
        if not isinstance(cat, dict) or not isinstance(cat.get("byTitle"), list):
            return self._err("gobatumi.com /api/search no longer returns data.catalog.byTitle",
                             "layout_changed", url=url)
        rows, seen = [], {}
        for r in cat["byTitle"]:
            f = r.get("facility") if isinstance(r, dict) else None
            if not isinstance(f, dict) or not r.get("title"):
                continue
            fid = f.get("id")
            if fid in seen:
                if r.get("locale") == "ka":      # the same facility matched in several languages
                    rows[seen[fid]] = r
                continue
            seen[fid] = len(rows)
            rows.append(r)
        items = [self._facility(r["facility"], title=r.get("title"), address=r.get("address"),
                                description=_text(r.get("other_services"))) for r in rows]
        not_applied = ["city"] if had_city else []               # search rows carry their place (city)
        note = ("Name search over catalogue titles in every site language (the title is returned in the "
                "language that matched). No paging.")
        if not_applied:
            note += " The site search cannot filter by city: the records carry their place, so filter locally."
        return self._result(items if page == 1 else [], total=len(items), page=page, has_more=False, url=url,
                            applied={"query": q}, not_applied=not_applied, note=note)

    # ── detail ──
    def company(self, source_id: str) -> dict:
        """The catalogue page of one facility; `source_id` is the slug from a search result."""
        slug = str(source_id or "").strip()
        if not slug or len(slug) > 200 or re.search(r"[/?#\\\s]", slug):
            return self._err("source_id must be the facility slug from a gobatumi search result", "bad_input")
        url = f"{self.BASE}/ka/catalog/{urllib.parse.quote(slug)}"
        page, err = self._get(url)
        if err:
            return self._not_found(slug, url) if err.get("error_code") == "not_found" else err
        m = re.search(r'<div class="catalog-info">(.*?)<div class="news-full-related', page, re.S) or \
            re.search(r'<div class="catalog-info">(.{0,6000})', page, re.S)
        name = _text(re.search(r'catalog-info__title[^>]*>(.*?)</h4>', m.group(1), re.S).group(1)) \
            if m and "catalog-info__title" in m.group(1) else ""
        if not name:
            return self._err("gobatumi.com facility page has no 'catalog-info' block any more",
                             "layout_changed", url=url)
        block = m.group(1)
        cats = [_text(x) for x in re.findall(r'class="catalog-info__category"[^>]*>(.*?)</a>', block, re.S)]
        addr = re.search(r"<address[^>]*>(.*?)</address>", block, re.S)
        values = [_text(x) for x in re.findall(r"<span>(.*?)</span>", block, re.S)]
        buttons = {}
        for href, cls in re.findall(r'<a href="([^"]*)"[^>]*class="catalog-button ([^"]*)"', block):
            if "tripadvisor" in cls:                             # an aggregator link, never a social/website
                continue
            kind = "facebook" if "facebook" in cls else "website"
            buttons.setdefault(kind, _href_ok(href))
        other = re.search(r'(?s)<div id="other-services"[^>]*>(.*?)</div>', page)
        desc = _text(other.group(1)) if other else ""
        if not desc:
            og = re.search(r'property="og:description" content="([^"]*)"', page)
            desc = _text(og.group(1)) if og else ""
        rec = self._rec(url, name, categories=cats, region="adjara", address=_text(addr.group(1)) if addr else "",
                        phones=[v for v in values if "@" not in v], emails=[v for v in values if "@" in v],
                        website=buttons.get("website", ""), socials=[buttons.get("facebook")],
                        description=desc, source_id=slug, area_code="422")
        return {"found": True, **rec, "note": "The facility page does not name the place (city); the listing does."}

    def categories(self) -> dict:
        """The site's live category list (one request) with the canonical slug each one serves."""
        url = f"{self.BASE}/api/getCatalogData?locale=ka"
        data, err = self._get_json(url)
        if err:
            return err
        cats = data.get("categories") if isinstance(data, dict) else None
        if not isinstance(cats, list) or not cats:
            return self._err("gobatumi.com /api/getCatalogData no longer returns 'categories'",
                             "layout_changed", url=url)
        canon = {cid: slug for slug, ids in self.CATEGORY_MAP.items() for cid in ids}
        items = []
        for c in cats:
            if not isinstance(c, dict) or not c.get("title"):
                continue
            en = next((t.get("title") for t in c.get("translations") or [] if isinstance(t, dict)
                       and t.get("locale") == "en"), "")
            items.append({"id": c.get("id"), "slug": c.get("slug"), "name": c.get("title"), "name_en": en or "",
                          "canonical": canon.get(c.get("id"), "")})
        return {"items": items, "total": len(items), "source": self.KEY, "source_url": url}


# ── tradewithgeorgia.com ────────────────────────────────────────
class TradeWithGeorgiaAPI(_Catalog):
    """Exporters' catalogue of the state export-promotion agency (tradewithgeorgia.com)."""

    KEY = "tradewithgeorgia"
    HOST = "tradewithgeorgia.com"
    LABEL = "Trade with Georgia - exporters' catalogue"
    TIER = 1
    DEFAULT = True
    ACCESS = "html"
    COVERAGE = ("Georgian exporters, nationwide: 1,293 companies on " + CHECKED + " (food & beverage incl. 253 "
                "wine producers, apparel, professional services, chemicals, industry)")
    GIVES = ("name", "categories", "region", "address", "phones", "emails", "website", "socials",
             "contact_person", "description")
    FILTERS = ("category", "query")
    LIMITS = ("robots.txt (" + CHECKED + "): 'User-agent: * / Disallow:' - nothing is closed. The listing "
              "(12 cards per page) gives ONLY name + sector: contacts, region, address and the published "
              "business contact person come from company(source_id), one request per company. No city "
              "filter and no city on the cards; no ID codes. Profiles are written by the exporters "
              "themselves (English) and can be incomplete.")
    HEALTH_QUERY = {"category": "winery"}
    BASE = "https://tradewithgeorgia.com"
    PAGE_SIZE = 12

    # option value -> (name, parent option value or 0) - the live <select name="category"> (2026-12-16)
    SITE_CATEGORIES = {
        1: ("Food & Beverage", 0), 9: ("Fresh Fruits and vegetables", 1), 11: ("Hazelnuts Products", 1),
        48: ("Walnuts", 1), 50: ("Almond", 1), 12: ("Processed Fruits and Vegetables", 1),
        13: ("Fruits and Vegetable Juices", 1), 14: ("Spring and mineral water", 1), 15: ("Lemonade", 1),
        16: ("Tea", 1), 44: ("Coffee", 1), 17: ("Wine", 1), 18: ("Alcoholic beverages", 1), 19: ("Cheese", 1),
        20: ("Live Animals", 1), 21: ("Meat and Meat Products", 1), 22: ("Bakery and Confectionery Products", 1),
        23: ("Sea Products", 1), 24: ("Honey", 1), 25: ("Herbs and Spices", 1), 26: ("Cereals", 1),
        27: ("Oils", 1), 41: ("Energy drink", 1), 45: ("Dairy products other than cheese", 1),
        2: ("Fashion, Apparel & Leather", 0), 28: ("Bags", 2), 29: ("Clothes", 2), 30: ("Shoes", 2),
        31: ("Accessories", 2), 32: ("Leather", 2), 33: ("Jewelry", 2),
        4: ("Professional Services", 0), 34: ("IT", 4), 35: ("Business Consulting", 4),
        36: ("Architecture and Design", 4),
        3: ("Chemicals & Pharmaceutics", 0), 37: ("Pharmaceutical production", 3), 52: ("Cosmetics", 3),
        58: ("Food supplements", 3),
        5: ("Heavy industry", 0), 38: ("Industrial Production", 5),
        6: ("Other Industries", 0), 39: ("Toys", 6), 40: ("Veterinary medicine & Food/feed additives", 6),
        46: ("Renewable energy", 6), 47: ("Packaging Materials", 6), 51: ("Furniture", 6),
        54: ("Electronic devices", 6), 55: ("Construction Materials", 6), 59: ("Other Categories", 6),
    }
    # canonical slug -> option value (a parent option also returns its sub-sectors)
    CATEGORY_MAP = {"winery": 17, "food_production": 1, "it": 34, "manufacturing": 5, "furniture": 51,
                    "building_materials": 55}
    REGION_SLUGS = (("tbilisi", "tbilisi"), ("kakheti", "kakheti"), ("imereti", "imereti"), ("adjara", "adjara"),
                    ("guria", "guria"), ("samegrelo", "samegrelo"), ("kvemo kartli", "kvemo_kartli"),
                    ("shida kartli", "shida_kartli"), ("samtskhe", "samtskhe_javakheti"),
                    ("mtskheta", "mtskheta_mtianeti"), ("racha", "racha_lechkhumi"))

    def _site_cat(self, category):
        names = {cid: [name] for cid, (name, _) in self.SITE_CATEGORIES.items()}
        kind, key = _resolve(category, self.CATEGORY_MAP, names)
        if kind == "canon":
            return self.CATEGORY_MAP[key], None
        if kind == "site":
            return key, None
        return None, (f"tradewithgeorgia.com has no sector for '{category}'"
                      + (f" (canonical '{key}')" if key else "") + "; its sectors: "
                      + ", ".join(n for n, parent in self.SITE_CATEGORIES.values() if not parent)
                      + " and their sub-sectors (see categories())")

    @staticmethod
    def _options(page: str) -> list:
        m = re.search(r'<select name="category"[^>]*>(.*?)</select>', page, re.S)
        out = []
        for value, label in re.findall(r'<option value="(\d+)"[^>]*>([^<]*)', m.group(1) if m else ""):
            out.append((int(value), _text(label), not label.startswith((" ", "\xa0", "&nbsp;"))))
        return out

    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        """One listing page (12 companies: name + sector). `category`: canonical slug / free text / a
        site sector name ("Wine", "Tea"); `query`: company name. Use company(source_id) for contacts."""
        page, err = self._page_no(page)
        if err:
            return err
        if _low(city):
            return self._na("tradewithgeorgia.com has no city filter and its listing cards carry no city or "
                            "address; search without a city, then call company(source_id) for the region and "
                            "address")
        q = " ".join(str(query or "").split())
        cat = None
        if _low(category):
            cat, reason = self._site_cat(category)
            if reason:
                return self._na(reason)
        params = ([("q", q)] if q else []) + ([("category", cat)] if cat else []) + ([("page", page)] if page > 1 else [])
        url = f"{self.BASE}/companies" + ("?" + urllib.parse.urlencode(params) if params else "")
        text, err = self._get(url)
        if err:
            return err
        m = re.search(r'<div class="search-content[^"]*">(.*?)(?:<div class="directions-small|$)', text, re.S)
        tm = re.search(r'class="result[^"]*">\s*([\d\s,.]+)\s*Results', m.group(1), re.S) if m else None
        if not tm:
            return self._err("tradewithgeorgia.com listing has no 'N Results' block any more",
                             "layout_changed", url=url)
        total = int(re.sub(r"\D", "", tm.group(1)) or 0)
        items = []
        for href, body in re.findall(r'<a class="wrap" href="([^"]+/companies/[^"/?#]+)">(.*?)</a>', m.group(1), re.S):
            name = re.search(r'<h1[^>]*class="[^"]*name[^"]*"[^>]*>(.*?)</h1>', body, re.S)
            sector = re.search(r'<div class="category">(.*?)</div>', body, re.S)
            if not name or not _text(name.group(1)):
                continue
            href = _html.unescape(href)
            nm = _text(name.group(1))
            items.append(self._rec(href, nm, categories=[_text(sector.group(1))] if sector else [],
                                   entity_kind="individual_entrepreneur" if _IE_PREFIX.match(nm) else "",
                                   source_id=href.rsplit("/", 1)[-1]))
        has_more = 'rel="next"' in m.group(1)
        if total and not items and (page - 1) * self.PAGE_SIZE < total:
            return self._err("tradewithgeorgia.com reports results but no company card could be parsed",
                             "layout_changed", url=url)
        note = "Listing cards carry name + sector only; call company(source_id) for contacts, region and address."
        if total and not items:
            note += " The requested page is past the last page."
        return self._result(items, total=total, page=page, has_more=has_more, url=url,
                            applied={"category": self.SITE_CATEGORIES[cat][0] if cat else "", "query": q},
                            note=note)

    def company(self, source_id: str) -> dict:
        """One exporter profile: sector / sub-sectors, description, region, address, phone, e-mail,
        website, Facebook and the business contact person the exporter published."""
        sid = str(source_id or "").strip()
        if not re.fullmatch(r"\d+_\d+", sid):
            return self._err("source_id must be the profile id from a tradewithgeorgia search result "
                             "(digits_digits)", "bad_input")
        url = f"{self.BASE}/companies/{sid}"
        page, err = self._get(url)
        if err:
            return self._not_found(sid, url) if err.get("error_code") == "not_found" else err
        m = re.search(r'<div class="information">(.*?)(?:<div class="directions-small|$)', page, re.S)
        h1 = re.search(r"<h1[^>]*>(.*?)</h1>", m.group(1), re.S) if m else None
        if not h1 or not _text(h1.group(1)) or "Contact information" not in m.group(1):
            return self._err("tradewithgeorgia.com profile page has no 'information' block any more",
                             "layout_changed", url=url)
        info, name = m.group(1), _text(h1.group(1))
        cats = []
        sec = re.search(r"Subsector:\s*</span>\s*(?:<br\s*/?>)?(.*?)</div>", info, re.S)
        if sec:
            sector, _, subs = _text(sec.group(1)).partition(" / ")
            for c in [sector] + subs.split(","):
                c = c.strip()
                if c and c not in cats:
                    cats.append(c)
        body = info.split('class="description-text"', 1)[-1]
        desc = re.search(r"<p>(.*?)</p>", body, re.S)
        labelled = {_text(k).lower(): _text(v).strip(" ,") for k, v in
                    re.findall(r"<h1>([^<]+)</h1>\s*<p>(.*?)</p>", body, re.S)}
        contact = body.split('class="wrap clearfix"', 1)[-1] if 'class="wrap clearfix"' in body else ""
        main = re.search(r'<div class="pull-left">(.*?)</div>', contact, re.S)
        main = main.group(1) if main else ""
        addr = re.search(r'icon-location"></i>(.*?)<br', main, re.S)
        web = re.search(r'icon-web"></i>\s*<a href="([^"]+)"', main)
        soc = re.search(r'<div class="sotial[^"]*">(.*?)</div>', contact, re.S)
        people = []
        members = re.search(r'<ul class="members">(.*?)</ul>', contact, re.S)
        for li in re.findall(r"<li[^>]*>(.*?)</li>", members.group(1) if members else "", re.S):
            who = re.search(r"<b>(.*?)</b>", li, re.S)
            pname, _, role = (_text(who.group(1)) if who else "").partition("|")
            if pname.strip():
                people.append({"name": pname.strip(), "role": role.strip(),
                               "phone": (re.findall(r'href="tel:([^"]+)"', li) or [""])[0],
                               "email": (re.findall(r'href="mailto:([^"]+)"', li) or [""])[0]})
        region_text = labelled.get("regions of georgia", "")
        first_region = region_text.split(",")[0].strip().lower()
        region = next((slug for prefix, slug in self.REGION_SLUGS if first_region.startswith(prefix)), "")
        address = _text(addr.group(1)) if addr else ""
        rec = self._rec(url, name, categories=cats, region=region, address=address,
                        city="Tbilisi" if region == "tbilisi" and not norm_city(address) and "," not in region_text else "",
                        phones=re.findall(r'href="tel:([^"]+)"', main), emails=re.findall(r'href="mailto:([^"]+)"', main),
                        website=_href_ok(web.group(1)) if web else "",
                        socials=[_href_ok(h) for h in re.findall(r'href="([^"]+)"', soc.group(1) if soc else "")],
                        contact_person=people[0] if people else None, description=_text(desc.group(1)) if desc else "",
                        entity_kind="individual_entrepreneur" if _IE_PREFIX.match(name) else "", source_id=sid)
        out = {"found": True, **rec, "regions_published": region_text,
               "founded_year": labelled.get("year of foundation", "")}
        if len(people) > 1:
            out["note"] = (f"The profile names {len(people)} contact persons; the first one is returned as "
                           "contact_person.")
        return out

    def categories(self) -> dict:
        """The site's live sector list (one request: the listing page's own filter)."""
        url = f"{self.BASE}/companies"
        text, err = self._get(url)
        if err:
            return err
        opts = self._options(text)
        if not opts:
            return self._err("tradewithgeorgia.com listing has no category <select> any more",
                             "layout_changed", url=url)
        canon = {v: k for k, v in self.CATEGORY_MAP.items()}
        return {"items": [{"id": v, "name": n, "top_level": top, "canonical": canon.get(v, "")} for v, n, top in opts],
                "total": len(opts), "source": self.KEY, "source_url": url}


# ── compania.ge ─────────────────────────────────────────────────
class CompaniaAPI(_Catalog):
    """compania.ge business directory: listing by category / name, company page with JSON-LD."""

    KEY = "compania"
    HOST = "compania.ge"
    LABEL = "Compania.ge - business directory"
    TIER = 2
    DEFAULT = False
    ACCESS = "html+jsonld"
    COVERAGE = "Georgian companies, nationwide: about 48,700 entries in ~700 activity categories (" + CHECKED + ")"
    GIVES = ("name", "id_code", "legal_form", "categories", "city", "region", "address", "phones", "emails",
             "website", "socials", "director", "description", "lat", "lon")
    FILTERS = ("category", "query")
    ID_LOOKUP = False
    LIMITS = ("robots.txt (" + CHECKED + "): 'User-agent: * / Allow: /', 'Crawl-delay: 1', Disallow /admin/, "
              "/dashboard/, /api/, /storage/, /vendor/ - only /companies and /<id code>/<slug> are requested. "
              "TERMS OF SERVICE (/terms-of-service) forbid 'automated scraping of the platform for commercial "
              "purposes' and loading its infrastructure: this source is therefore opt-in (never a default "
              "source) and is for single on-demand lookups in non-commercial research only - no bulk use, no "
              "lead lists. No lookup by ID code alone (ID_LOOKUP = False): the site search does not match "
              "ID codes and /<id code> without the slug is 404. No city filter (the city is the first part "
              "of the address). Individual entrepreneurs are listed under their 11-digit personal number: "
              "that number, their street address and their company page are never requested or returned "
              "(such records have no source_id). The listing gives name, address and categories; phone, "
              "e-mail, website and director come from company(source_id).")
    HEALTH_QUERY = {"category": "hotel"}
    BASE = "https://compania.ge"
    PAGE_SIZE = 20

    # canonical slug -> the site's own category tags (exact tag match; first = the one used), all present in
    # the live <select> on 2026-12-16
    CATEGORY_MAP = {
        "hotel": ("სასტუმრო", "საოჯახო სასტუმრო", "ჰოსტელი"),
        "restaurant": ("რესტორანი",),
        "cafe_bar": ("კაფე", "ბარი"),
        "travel_agency": ("ტურისტული მომსახურება", "შიდა ტურები"),
        "clinic": ("კლინიკა", "პოლიკლინიკა", "სამედიცინო დიაგნოსტიკური ცენტრი", "ბავშვთა კლინიკა"),
        "dental": ("სტომატოლოგია",),
        "pharmacy": ("აფთიაქი",),
        "beauty": ("სილამაზის სალონი", "ესთეტიკური ცენტრი", "სპაცენტრი"),
        "fitness": ("სატრენაჟორო დარბაზი", "სპორტკლუბი", "სპორტული კომპლექსი", "იოგა"),
        "construction": ("სამშენებლო მომსახურება", "გზების მშენებლობა"),
        "real_estate": ("უძრავი ქონების სააგენტო", "დეველოპერული მომსახურება"),
        "building_materials": ("სამშენებლო მასალების რეალიზაცია", "სარემონტო მასალები", "სამშენებლო მასალების საწარმო"),
        "auto_service": ("ავტოტექმომსახურება", "ავტომანქანების დიაგნოსტიკა", "სათადარიგო ნაწილების მაღაზია",
                         "ავტომანქანების რეალიზაცია", "ავტოსამრეცხაო"),
        "car_rental": ("ავტო გაქირავება",),
        "logistics": ("ლოჯისტიკა", "საავტომობილო გადაზიდვები", "საკურიერო მომსახურება", "საზღვაო გადაზიდვები",
                      "საჰაერო გადაზიდვები", "სარკინიგზო გადაზიდვები"),
        "retail": ("მარკეტი", "სავაჭრო ცენტრი", "ინტერნეტ მაღაზია"),
        "food_production": ("საკვების წარმოება", "საკონდიტრო", "საცხობი", "თონე"),
        "winery": ("ღვინის საწარმო", "მევენახეობა", "ღვინის მაღაზია"),
        "agriculture": ("სოფლის მეურნეობა",),
        "it": ("პროგრამული უზრუნველყოფა", "კომპიუტერული მომსახურება"),
        "marketing": ("სარეკლამო მომსახურება", "მარკეტინგული მომსახურება", "პოლიგრაფიული პროდუქციის დამზადება"),
        "legal": ("იურიდიული მომსახურება", "ადვოკატურა", "ნოტარიუსი"),
        "accounting": ("საბუღალტრო მომსახურება", "აუდიტი"),
        "finance": ("ბანკი", "სადაზღვევო მომსახურება"),
        "education": ("სკოლა", "სასწავლო ცენტრი", "უნივერსიტეტი", "საბავშვო ბაღი", "ავტოსკოლა", "უცხო ენის კურსები"),
        "entertainment": ("გასართობი ცენტრი", "ღამის კლუბი", "კინო"),
        "furniture": ("ავეჯის მაღაზია", "ავეჯის საწარმო"),
        "cleaning_services": ("დასუფთავება", "ქიმწმენდა", "სამრეცხაო"),
        "security": ("დაცვისა და უსაფრთხოების სამსახური", "დაცვისა და უსაფრთხოების სისტემები"),
    }

    def _site_cat(self, category):
        """-> (tag, checked, None) or (None, False, reason). `checked` False = free Georgian text sent as
        is and verified against the page's own category list after the request."""
        primary = {slug: tags[0] for slug, tags in self.CATEGORY_MAP.items()}
        names = {tag: [tag] for tags in self.CATEGORY_MAP.values() for tag in tags}
        exact = _site_name_match(category, names, fuzzy=False)
        if exact is not None:
            return exact, True, None
        kind, key = _resolve(category, primary, names)
        if kind == "canon":
            return primary[key], True, None
        if kind == "site":
            return key, True, None
        raw = " ".join(str(category).split())
        if _GEORGIAN.search(raw):
            return raw, False, None
        return None, False, (f"compania.ge has no category mapped for '{category}'"
                             + (f" (canonical '{key}')" if key else "")
                             + "; pass one of its own Georgian category names (see categories())")

    @staticmethod
    def _options(page: str) -> list:
        m = re.search(r'<select wire:model\.live="category".*?</select>', page, re.S)
        return [_text(v) for v in re.findall(r'<option value="([^"]+)"', m.group(0) if m else "")]

    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        """One listing page (20 companies: name, ID code, address, categories). `category`: canonical
        slug / free text / one of the site's own Georgian category names; `query`: company name."""
        page, err = self._page_no(page)
        if err:
            return err
        q = " ".join(str(query or "").split())
        tag, checked = "", True
        if _low(category):
            tag, checked, reason = self._site_cat(category)
            if reason:
                return self._na(reason)
        params = ([("category", tag)] if tag else []) + ([("search", q)] if q else []) + ([("page", page)] if page > 1 else [])
        url = f"{self.BASE}/companies" + ("?" + urllib.parse.urlencode(params) if params else "")
        text, err = self._get(url)
        if err:
            if err.get("error_code") == "not_found" and page > 1:
                not_applied = ["city"] if _low(city) else []
                note = ("The requested page is past the last page (the site answers HTTP 404 for pages beyond "
                        "the end); the total is unknown without re-reading page 1.")
                if not_applied:
                    note += " The site has no city filter: the city was NOT applied."
                return self._result([], total=None, page=page, has_more=False, url=url,
                                    applied={"category": tag, "query": q}, not_applied=not_applied, note=note)
            return err
        options = self._options(text)
        tm = re.search(r">\s*(\d[\d\s,.]*)\s*კომპანია", text)
        if not tm or not options:
            return self._err("compania.ge listing has no company counter / category list any more",
                             "layout_changed", url=url)
        total = int(re.sub(r"\D", "", tm.group(1)) or 0)
        if tag and tag not in options:
            if checked:
                return self._err(f"compania.ge no longer has the category '{tag}' - CATEGORY_MAP needs an update",
                                 "layout_changed", url=url)
            near = [o for o in options if _low(tag) in _low(o) or _low(o) in _low(tag)][:8]
            return self._na(f"compania.ge has no category named '{tag}'"
                            + (" - similar: " + ", ".join(near) if near else "") + " (see categories())")
        items = []
        for ident, slug, body in re.findall(r'<a href="/(\d{9}|\d{11})/([^"/?#]+)"\s+class="[^"]*card-lift[^"]*">(.*?)</a>',
                                            text, re.S):
            name = re.search(r"<h3[^>]*>(.*?)</h3>", body, re.S)
            if not name or not _text(name.group(1)):
                continue
            addr = re.search(r'<p class="text-xs[^"]*line-clamp-1[^"]*">(.*?)</p>', body, re.S)
            address = _text(addr.group(1)) if addr else ""
            city_part = address.split(" / ")[0].strip() if " / " in address else \
                (address if len(address.split()) == 1 and norm_city(address) else "")
            tags =[_text(t) for t in re.findall(r'<span class="tag[^"]*">(.*?)</span>', body, re.S)]
            if len(ident) == 9:
                items.append(self._rec(f"{self.BASE}/{ident}/{slug}", _text(name.group(1)), id_code=ident,
                                       categories=tags, city=city_part, address=address,
                                       source_id=f"{ident}/{slug}"))
            else:   # individual entrepreneur: the URL holds a personal number - nothing of it is kept
                items.append(self._rec(url, _text(name.group(1)), id_code=ident, categories=tags, city=city_part))
        last = max(1, -(-total // self.PAGE_SIZE))
        if total and not items and page <= last:
            return self._err("compania.ge reports companies but no company card could be parsed",
                             "layout_changed", url=url)
        not_applied = ["city"] if _low(city) else []
        note = ("Listing cards carry name, address and categories; call company(source_id) for phone, e-mail, "
                "website and director. Terms of service: no automated scraping for commercial purposes.")
        if any(i.get("id_code_withheld") for i in items):
            note += (" Individual entrepreneurs: personal number and street address withheld, no source_id "
                     "(their pages are not requested).")
        if not_applied:
            note += " The site has no city filter: the city was NOT applied (filter on the records' city)."
        return self._result(items, total=total, page=page, has_more=page < last, url=url,
                            applied={"category": tag, "query": q}, not_applied=not_applied, note=note)

    def company(self, source_id: str) -> dict:
        """One company page; `source_id` = "<9-digit ID code>/<slug>" from a search result."""
        sid = str(source_id or "").strip().strip("/")
        m = re.fullmatch(r"(\d+)/([A-Za-z0-9\-_.%]+)", sid)
        if m and len(m.group(1)) == 11:
            return self._err("this is an individual entrepreneur's page (personal number in the address): "
                             "it is not requested", "bad_input")
        if not m or len(m.group(1)) != 9:
            return self._err('source_id must be "<9-digit ID code>/<slug>" from a compania search result '
                             "(there is no lookup by ID code alone)", "bad_input")
        code = m.group(1)
        url = f"{self.BASE}/{sid}"
        page, err = self._get(url)
        if err:
            return self._not_found(sid, url) if err.get("error_code") == "not_found" else err
        org = None
        for block in jsonld_blocks(page):
            types = block.get("@type")
            types = types if isinstance(types, list) else [types]
            if "Organization" in types or "LocalBusiness" in types:
                org = block
                break
        if not org or not org.get("name"):
            return self._err("compania.ge company page has no Organization JSON-LD any more",
                             "layout_changed", url=url)
        if re.sub(r"\D", "", str(org.get("taxID") or "")) not in ("", code):
            return self._err("compania.ge company page describes another ID code than the one requested",
                             "layout_changed", url=url)

        def label(name):
            mm = re.search(r">\s*" + re.escape(name) + r"\s*</p>\s*<p[^>]*>(.*?)</p>", page, re.S)
            return _text(mm.group(1)) if mm else ""

        address = label("მისამართი")
        same = org.get("sameAs") if isinstance(org.get("sameAs"), list) else [org.get("sameAs")]
        same = [s for s in same if isinstance(s, str) and s]
        founder = org.get("founder") if isinstance(org.get("founder"), dict) else {}
        geo = org.get("geo") if isinstance(org.get("geo"), dict) else {}
        site = next((s for s in same if norm_website(s)), "")
        rec = self._rec(url, org.get("name"), id_code=code,
                        legal_form=label("იურიდიული სტატუსი") or str(org.get("legalName") or ""),
                        categories=[k.strip() for k in str(org.get("keywords") or "").split(",") if k.strip()],
                        city=address.split(" / ")[0].strip() if address else "", address=address,
                        phones=org.get("telephone"), emails=org.get("email"), website=site,
                        socials=[s for s in same if s != site],
                        director=label("დირექტორი") or str(founder.get("name") or ""),
                        description=_html.unescape(str(org.get("description") or "")),
                        lat=_coord(geo.get("latitude")), lon=_coord(geo.get("longitude")), source_id=sid)
        return {"found": True, **rec}

    def categories(self) -> dict:
        """The site's live category list (one request: the listing page's own filter, ~700 names)."""
        url = f"{self.BASE}/companies"
        text, err = self._get(url)
        if err:
            return err
        options = self._options(text)
        if not options:
            return self._err("compania.ge listing has no category <select> any more", "layout_changed", url=url)
        canon = {tag: slug for slug, tags in self.CATEGORY_MAP.items() for tag in tags}
        return {"items": [{"name": o, "canonical": canon.get(o, "")} for o in options], "total": len(options),
                "source": self.KEY, "source_url": url}


# ── association member lists ────────────────────────────────────
class _MemberList(_Catalog):
    """An association's member list: ONE request per call, filtered locally by member name."""

    TIER = 2
    DEFAULT = False
    ACCESS = "html"
    GIVES = ("name", "website", "description")
    FILTERS = ("query",)
    HEALTH_QUERY = {}
    LIST_URL = ""
    PAGE_SIZE = 50

    def _members(self, text: str) -> list:
        """-> [{"name", "website", "description", "url", "id"}] parsed from the list page."""
        raise NotImplementedError

    def _load(self):
        text, err = self._get(self.LIST_URL)
        if err:
            return None, err
        members, seen = [], set()
        for m in self._members(text):
            name = " ".join(str(m.get("name") or "").split())
            if name and name.lower() not in seen:
                seen.add(name.lower())
                members.append({**m, "name": name})
        if not members:
            return None, self._err(f"{self.HOST} member list could not be parsed (no member found)",
                                   "layout_changed", url=self.LIST_URL)
        return members, None

    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        """Members whose NAME contains `query` (no query = the whole list), 50 per page. The list is
        one page of the site, read once per call; category / city cannot be applied."""
        page, err = self._page_no(page)
        if err:
            return err
        unsupported = [n for n, v in (("category", category), ("city", city)) if _low(v)]
        if unsupported:
            return self._na(f"{self.HOST} is a member list with no {' or '.join(unsupported)} filter and its "
                            f"rows carry no {' or '.join(unsupported)} data; query by member name only")
        members, err = self._load()
        if err:
            return err
        q = " ".join(str(query or "").split())
        if q:
            ql, qf = q.lower(), _fold(q)
            if _GEORGIAN.search(q) and len(qf) > 4 and qf.endswith("i"):
                qf = qf[:-1]            # Georgian nominative ending: "ბანკი" also finds "... Bank"
            members = [m for m in members if ql in m["name"].lower() or (len(qf) >= 3 and qf in _fold(m["name"]))]
        start = (page - 1) * self.PAGE_SIZE
        items = [self._rec(m.get("url") or self.LIST_URL, m["name"], website=m.get("website") or "",
                           description=m.get("description") or "", source_id=m.get("id") or "")
                 for m in members[start:start + self.PAGE_SIZE]]
        note = f"Member list of {self.LABEL}; the query is matched against member names only (locally)."
        return self._result(items, total=len(members), page=page, has_more=start + self.PAGE_SIZE < len(members),
                            url=self.LIST_URL, applied={"query": q}, note=note)


class BagAPI(_MemberList):
    KEY = "bag"
    HOST = "www.bag.ge"
    LABEL = "Business Association of Georgia (BAG)"
    COVERAGE = "BAG members: 157 large Georgian companies and groups (" + CHECKED + ")"
    LIMITS = ("No robots.txt (" + CHECKED + ": www.bag.ge/robots.txt answers HTTP 200 with the site's HTML "
              "shell, i.e. no rules). One static page (/en/members) per call. Names, websites and the "
              "association's own English descriptions only - no phones, e-mails, addresses or ID codes.")
    LIST_URL = "https://www.bag.ge/en/members"

    def _members(self, text):
        out = []
        for block in text.split('<div class="fancybox-content">')[1:]:
            block = block.split('<div class="item', 1)[0]
            name = re.search(r'<h3 class="title">(.*?)</h3>', block, re.S)
            if not name:
                continue
            web = re.search(r'<a class="webaddress" href="([^"]*)"', block)
            info = re.search(r'<div class="info-wrapper[^"]*">(.*)', block, re.S)
            inner = info.group(1) if info else block
            inner = re.sub(r'<h3 class="title">.*?</h3>', " ", inner, count=1, flags=re.S)
            inner = re.sub(r'<a class="webaddress"[^>]*>.*?</a>', " ", inner, count=1, flags=re.S)
            out.append({"name": _text(name.group(1)), "website": _href_ok(web.group(1)) if web else "",
                        "description": _text(inner)})
        return out


class IccaAPI(_MemberList):
    KEY = "icca"
    HOST = "icca.ge"
    LABEL = "Infrastructure Construction Companies Association (ICCA)"
    ACCESS = "json_api"
    GIVES = ("name", "description")
    COVERAGE = "ICCA members: 59 construction, materials, finance and service companies (" + CHECKED + ")"
    LIMITS = ("robots.txt (" + CHECKED + "): 'User-agent: * / Disallow:' - nothing is closed. The member list "
              "is the WordPress category 'ყველა წევრი' (id 7), read in ONE request through the site's public "
              "WordPress REST API (first 100 members; the HTML archive would need 7 pages). Names and the "
              "association's own Georgian descriptions only - no websites, phones, e-mails or ID codes.")
    LIST_URL = "https://icca.ge/ka/wp-json/wp/v2/posts?categories=7&per_page=100&_fields=id,link,title,excerpt"

    def _members(self, text):
        try:
            data = json.loads(text)
        except ValueError:
            return []
        out = []
        for p in data if isinstance(data, list) else []:
            if not isinstance(p, dict):
                continue
            title = p.get("title") if isinstance(p.get("title"), dict) else {}
            excerpt = p.get("excerpt") if isinstance(p.get("excerpt"), dict) else {}
            out.append({"name": _text(title.get("rendered")), "id": p.get("id"),
                        "description": _text(excerpt.get("rendered")).replace("[…]", "…").replace("[...]", "…"),
                        "url": p.get("link") if str(p.get("link") or "").startswith("https://icca.ge/") else ""})
        return out


class EugbcAPI(_MemberList):
    KEY = "eugbc"
    HOST = "eugbc.net"
    LABEL = "EU-Georgia Business Council (EUGBC), corporate members"
    GIVES = ("name", "website")
    COVERAGE = "EUGBC corporate members: 121 companies (" + CHECKED + ")"
    LIMITS = ("robots.txt (" + CHECKED + "): 'User-agent: * / Allow: /'. One static page "
              "(/membership/corporate-members/) per call; the core, affiliated and honorary member pages are "
              "not read. Names and website links only - no phones, e-mails, addresses or ID codes.")
    LIST_URL = "https://eugbc.net/membership/corporate-members/"

    def _members(self, text):
        out = []
        for col in re.split(r'<div class="wpb_column\b', text)[1:]:
            tm = re.search(r'<div[^>]*class="wpb_text_column[^"]*"[^>]*>\s*<div class="wpb_wrapper">(.*?)</div>',
                           col, re.S)
            if not tm:
                continue
            inner = tm.group(1)
            bold = re.search(r"<(strong|b)>(.*?)</\1>", inner, re.S)    # both markups are in use
            name = _text(bold.group(2)) if bold else _text(re.split(r"<br\s*/?>", inner, 1)[0])
            if not name:
                continue
            text_link = re.search(r'<a[^>]*\shref="([^"]*)"', inner)
            fig = re.search(r'<figure[^>]*>(.*?)</figure>', col, re.S)
            logo_link = re.search(r'<a[^>]*\shref="([^"]*)"', fig.group(1)) if fig else None
            web = _href_ok(text_link.group(1)) if text_link else ""
            if not web and logo_link:
                web = _href_ok(logo_link.group(1))
            out.append({"name": name, "website": web})
        return out


class AmchamAPI(_MemberList):
    KEY = "amcham"
    HOST = "amcham.ge"
    LABEL = "American Chamber of Commerce in Georgia (AmCham)"
    COVERAGE = "AmCham Georgia members: 297 companies and organisations (" + CHECKED + ")"
    LIMITS = ("robots.txt (" + CHECKED + ") holds ONLY comments - the content-signals notice ('As a condition "
              "of accessing this website, you agree to abide by the following content signals: ... (c) If the "
              "website operator does not include a content signal for a corresponding use, the website "
              "operator neither grants nor restricts permission via content signal with respect to the "
              "corresponding use. ... ANY RESTRICTIONS EXPRESSED VIA CONTENT SIGNALS ARE EXPRESS RESERVATIONS "
              "OF RIGHTS UNDER ARTICLE 4 OF THE EUROPEAN UNION DIRECTIVE 2019/790') - and NO Content-Signal "
              "line, no User-agent group and no Disallow rule: no signal is set, so nothing is reserved or "
              "closed. Re-read robots.txt before relying on this; if a signal 'ai-input=no' or a Disallow "
              "appears, this source must be removed. One static page (/members_01.php) per call. Names, "
              "websites and the chamber's own descriptions only - no phones, e-mails or ID codes.")
    LIST_URL = "https://amcham.ge/members_01.php"

    def _members(self, text):
        out = []
        for table in re.findall(r"<table class='members'.*?</table>", text, re.S):
            head = re.search(r"<b>(.*?)</b>", table, re.S)
            if not head:
                continue
            anchor = re.search(r'<a name="([^"]+)"', head.group(1))
            name = re.sub(r"\s*\((?:[^()]*\bCategory|Non-Profit[^()]*|Patron[^()]*)\)\s*$", "", _text(head.group(1)), flags=re.I)
            desc = re.search(r"<p class='member_text'>(.*?)</p>", table, re.S)
            web = ""
            for tag in re.findall(r"<a\b[^>]*>", table, re.S):
                if re.search(r"""\bclass\s*=\s*(['"])[^'"]*\bmember_link\b[^'"]*\1""", tag):
                    hm = re.search(r"""\bhref\s*=\s*(['"])(.*?)\1""", tag, re.S)
                    if hm:
                        web = hm.group(2)
                        break
            out.append({"name": name, "website": _href_ok(web),
                        "description": _text(desc.group(1)) if desc else "",
                        "url": f"{self.LIST_URL}#{anchor.group(1)}" if anchor else ""})
        return out


SOURCES = [GoBatumiAPI, TradeWithGeorgiaAPI, CompaniaAPI, BagAPI, IccaAPI, EugbcAPI, AmchamAPI]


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
                f"phone={(it.get('phones') or [''])[0]!r} website={it.get('website')!r}")

    SEARCHES = {"gobatumi": {"category": "hotel", "city": "batumi"}, "tradewithgeorgia": {"category": "winery"},
                "compania": {"category": "hotel"}}
    for cls in SOURCES:
        api = cls()
        h = api.health()
        check(f"{api.KEY}: health", h.get("ok") is True,
              f"status={h.get('http_status')} records={h.get('records')} sample={h.get('sample')} "
              f"ms={h.get('elapsed_ms')}" + (f" error={h.get('error_code')}: {h.get('error')}" if h.get("error") else ""))
        kw = SEARCHES.get(api.KEY, {"query": "bank"})
        r = api.search(**kw)
        check(f"{api.KEY}: search {kw}", "error" not in r and bool(r.get("items")),
              (f"{r.get('error_code')}: {r.get('error')}" if "error" in r else sample(r))
              + f" status={api.last_status} ms={api.last_elapsed_ms}")
        first = next((i for i in r.get("items") or [] if i.get("source_id")), None)
        if first and api.KEY in SEARCHES:
            d = api.company(first["source_id"])
            check(f"{api.KEY}: company {first['source_id']}", d.get("found") is True and bool(d.get("name")),
                  (f"{d.get('error_code')}: {d.get('error')}" if "error" in d else
                   f"name={d.get('name')!r} phone={(d.get('phones') or [''])[0]!r} website={d.get('website')!r} "
                   f"id_code={d.get('id_code')!r}") + f" status={api.last_status} ms={api.last_elapsed_ms}")
    print(f"\n{len(failures)} failure(s)" + (": " + ", ".join(failures) if failures else ""))
    sys.exit(1 if failures else 0)
