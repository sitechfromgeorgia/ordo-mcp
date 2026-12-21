#!/usr/bin/env python3
"""
business_directories_api.py — Georgian business directories as business-search sources
=======================================================================================
Zero dependencies (stdlib only). Four adapters, one host each, all subclasses of
``business_common.BusinessSource`` (honest fixed User-Agent, one request at a time, >= 1.3 s
apart, structured errors, no retry / CAPTCHA / block workaround). They do HTTP + parsing only:
no caching of results, no threads, no merging. One call = one listing page or one detail page
(plus, at most once per adapter instance - or per city for madloba - the site's own category list
to resolve its exact category ids and names before the canonical table kept here).

Checked live 2026-12-16 (robots.txt of every host read first, rules for ``User-agent: *``):

  Source      Class            Host            What one search page gives
  ----------  ---------------  --------------  ---------------------------------------------------
  yell        YellSource       www.yell.ge     25 companies: name, city, address, phones, e-mail,
                                               website, Facebook, categories; detail adds the
                                               legal name and the 9-digit ID code (taxID)
  biznesebi   BiznesebiSource  biznesebi.ge    20 businesses: name, category, city, address, phone,
                                               coordinates; detail adds e-mail, website, socials
  city24      City24Source     city24.ge       20 organizations: name, address, description;
                                               contacts only on the detail page
  madloba     MadlobaSource    madloba.info    16 organizations (page 1 only): name, address,
                                               phones; detail adds website / socials, coordinates

yell.ge (legacy PHP, server-rendered)
-------------------------------------
  companies.php?lan=geo&rub=<id>[&city_id=<id>][&SR_pg=<n>]   listing, 25 per page; the pager text
        "გვერდი: 1 (6)" = page 1 of 6 (no total count); cards ``id="SR_div_<company id>"`` plus one
        JSON-LD ItemList; no match = HTTP 200 with "ამ მონაცემებით ინფორმაცია ვერ მოიძებნა"
  company.php?lan=geo&id=<id>      detail, JSON-LD LocalBusiness (name, legalName, taxID, telephone[],
        email, url, sameAs, address, geo); unknown id = HTTP 404
  categories.php?lan=geo           the whole category list (~990 ``rub`` ids) in one page
  The site's own search form posts to search.php, which robots.txt DISALLOWS together with
  search11.php and every URL carrying sort= / filter= / ubani= - none of them is ever requested,
  so there is no free-text search here. Restaurants live in a separate section (resto.php), not
  in the ``rub`` categories - not wrapped.

biznesebi.ge (Next.js, server-rendered stream)
----------------------------------------------
  /dzieba?type=businesses[&q=][&kategoria=<category slug>][&qalaqi=<GEORGIAN city name>][&page=N]
        20 per page, exact total in the heading ("· 1 426"); ``kategoria`` takes a slug of any level;
        ``qalaqi`` takes the Georgian name (a Latin slug matches nothing); ``category=`` / ``city=``
        are silently ignored by the site; no match = "ვერაფერი მოიძებნა" and total 0
  /biznesi/<slug>                  detail, JSON-LD LocalBusiness + BreadcrumbList; unknown = HTTP 404
  /kategoria                       the two upper category levels (83 slugs)
  robots.txt: ``*`` may read pages; /api/, /paneli/, /biznesi/*/motxovna and account pages are
  disallowed (never requested). The same file disallows everything for several NAMED AI crawlers
  (GPTBot, anthropic-ai, CCBot ...); Ordo's own User-Agent is not among them and falls under ``*``.

city24.ge (server-rendered)
---------------------------
  /ge/<city>/catalogue/<category>[/<subcategory>][/page-N]   20 per page; <city> is one of 19 city
        slugs or "georgia" (whole country); the pager's last link is the last page; a category that
        has no organization in that city answers HTTP 200 with the site's "404 Not Found" page
  /ge/<city>/organizations/<id>/<slug>   detail (schema.org microdata; e-mail entity-encoded)
  /ge/<city>/catalogue/            the 21 top categories of a city with counts
  /ge/<city>/search/<text> draws its results on a map with JavaScript - the server-rendered page
  holds only sponsored blocks, so free-text search is not offered here.
  robots.txt disallows only /signup/, /cms/, /adminka/ and similar service folders.

madloba.info (server-rendered, TIER 2)
--------------------------------------
  /ka/<city>/<category>/           listing, 16 cards, "ნაპოვნია: N / N" = total; category slugs
        DIFFER PER CITY (hotels = "hotels" in Batumi, "oteli" in Kutaisi); a slug the city does not
        have = HTTP 404; a group page (e.g. "it-companies-...") is a listing with 0 organizations
  /ka/<city>/<category>/<slug>/    detail, JSON-LD LocalBusiness
  /ka/<city>/                      the city's category cards
  robots.txt disallows /search/*, ?q=, ?page=, ?type=, ?tag=, ?address= -> ONLY page 1 of a
  city x category listing and direct detail URLs are requested: page > 1 and free-text search are
  answered ``not_applicable``. Many Georgian labels on the site are machine translations.

Personal data: only what the directory publishes about the BUSINESS is returned, every record is
built by ``business_common.record()`` (an 11-digit personal number is never returned).
"""

import html as _html_lib
import json
import re
import sys
import time
import urllib.parse

from business_common import (CATEGORIES, CITIES, BusinessSource, jsonld_blocks, norm_city, norm_website,
                             record, resolve_category)

CHECKED = "2026-12-16"
_GEO = re.compile(r"[ა-ჿ]")
_WORD_START = r"(?<![^\W\d_])"
_PHONE_RX = re.compile(r"(?:\(\d{3}\)\s*)?\d[\d ]{4,}\d")


# ── helpers ─────────────────────────────────────────────────────
def _text(fragment) -> str:
    """HTML fragment -> plain text (tags and scripts dropped, entities decoded, whitespace collapsed)."""
    s = re.sub(r"<(script|style|svg)\b.*?</\1>|<!--.*?-->", " ", str(fragment or ""), flags=re.S | re.I)
    s = _html_lib.unescape(re.sub(r"<[^>]+>", " ", s))
    return " ".join(s.replace("​", "").split())


def _attr(value) -> str:
    return _html_lib.unescape(str(value or "")).strip()


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_list(value) -> list:
    if value is None or value == "":
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _match_name(candidates, names: dict):
    """Best site category for free text: the shortest category NAME in which a candidate starts a
    word ("სასტუმრო" -> "სასტუმროები"). -> (id, name) or (None, "")."""
    for cand in candidates:
        cand = " ".join(str(cand or "").lower().split())
        if len(cand) < 3:
            continue
        rx = re.compile(_WORD_START + re.escape(cand))
        hits = [(len(name), str(cid), name) for cid, name in names.items() if rx.search(name.lower())]
        if hits:
            _, cid, name = min(hits)
            return next(k for k in names if str(k) == cid), name
    return None, ""


def _own_site(links) -> str:
    """The first link that is a company's own website (not a social network / aggregator)."""
    return next((str(x) for x in links if norm_website(x)), "")


def _local_business(page: str):
    """The LocalBusiness-like JSON-LD object of a detail page (or None)."""
    for b in jsonld_blocks(page):
        types = _as_list(b.get("@type"))
        if b.get("name") and any(t in ("LocalBusiness", "Organization", "Hotel", "Restaurant", "Store",
                                       "LodgingBusiness", "MedicalBusiness") for t in types):
            return b
    return None


def _by_georgian_name(site_cities: dict) -> dict:
    """canonical city slug -> site id, for the canonical cities whose Georgian name is in the site's list."""
    return {slug: site_cities[c["names"][0]] for slug, c in CITIES.items() if c["names"][0] in site_cities}


class _Directory(BusinessSource):
    """What the four adapters share: input checks, category / city resolution, the result envelope."""

    BASE = ""
    PAGE_SIZE = 20
    CATEGORY_MAP = {}       # canonical category slug -> the site's own category id
    SITE_CATEGORIES = {}    # the site's category id -> its Georgian name (the part of the live list kept here)
    NUMERIC_CATEGORY_IDS = False   # the site's category ids are numeric (yell rub ids)
    CITY_MAP = {}           # canonical city slug -> the site's own city id
    SITE_CITIES = {}        # Georgian city name -> the site's own city id (cities beyond business_common.CITIES)

    # ── inputs ──
    @staticmethod
    def _page(page):
        try:
            p = int(page)
        except (TypeError, ValueError):
            return None
        return p if p >= 1 and str(page).strip().lstrip("+").isdigit() else None

    def _pick_category(self, category: str, live=None):
        """-> (site id, site name, error). Order: an exact category id, then an exact category name
        (the site's own list fetched once through `live()` when given, then the kept table); a
        numeric category id for sources that use them; the canonical slug through CATEGORY_MAP; a
        text match against the site's category names."""
        text = " ".join(str(category or "").lower().split())

        def norm(value):
            return " ".join(str(value or "").lower().split())

        names = {}
        if live is not None:
            names, err = live()
            if err:
                return None, "", err
            names = names or {}
            for cid, name in names.items():
                if str(cid).lower() == text:
                    return cid, name, None
            for cid, name in names.items():
                if norm(name) == text:
                    return cid, name, None
        for cid, name in self.SITE_CATEGORIES.items():
            if str(cid).lower() == text or norm(name) == text:
                return cid, names.get(cid) or name, None
        if live is not None and self.NUMERIC_CATEGORY_IDS and re.fullmatch(r"\d+", text) and int(text) > 0:
            cid = int(text)
            return cid, names.get(cid, ""), None
        slug = resolve_category(text)
        if slug in self.CATEGORY_MAP:
            cid = self.CATEGORY_MAP[slug]
            return cid, names.get(cid) or self.SITE_CATEGORIES.get(cid, ""), None
        cands = [text] + (CATEGORIES[slug]["ka"] if slug else [])
        cid, name = _match_name(cands, self.SITE_CATEGORIES)
        if cid is None and live is not None:
            cid, name = _match_name(cands, names)
        return cid, name, None

    def _pick_city(self, city: str):
        """-> (site id or None, the city name as the site knows it, canonical slug or "")."""
        slug = norm_city(city)
        if slug in self.CITY_MAP:
            return self.CITY_MAP[slug], CITIES[slug]["names"][0], slug
        text = " ".join(str(city or "").lower().split())
        for name, cid in self.SITE_CITIES.items():
            if name.lower() == text or str(cid).lower() == text:
                return cid, name, slug
        return None, "", slug

    def _no_category(self, category: str) -> dict:
        return self._na(f"{self.HOST} has no category matching {str(category)[:60]!r} "
                        f"(categories() lists the site's own categories)")

    # ── outputs ──
    def _result(self, items, total, page, has_more, url, applied, not_applied, note="", **extra) -> dict:
        out = {"items": items, "total": total, "page": page, "has_more": has_more, "source": self.KEY,
               "source_url": url, "applied": {k: v for k, v in applied.items() if v},
               "not_applied": [f for f in not_applied if f], "note": note}
        out.update(extra)
        return out

    def _layout(self, what: str, url: str) -> dict:
        return self._err(f"{self.HOST}: {what} - the page layout seems to have changed", "layout_changed", url=url)

    def _detail(self, url: str):
        """-> (page, None) | (None, {"found": False}) on HTTP 404 | (None, error)."""
        page, err = self._get(url)
        if err:
            if err.get("error_code") == "not_found":
                return None, {"found": False, "source": self.KEY, "source_url": url,
                              "note": f"{self.HOST} answered HTTP 404 for this id"}
            return None, err
        return page, None


# ══════════════════════════════════════════════════════════════
# yell.ge
# ══════════════════════════════════════════════════════════════
class YellSource(_Directory):
    """yell.ge - the oldest national yellow pages (companies.php listings + company.php details)."""

    KEY = "yell"
    HOST = "www.yell.ge"
    LABEL = "Yell.ge (ყვითელი ფურცლები)"
    TIER = 1
    DEFAULT = True
    ACCESS = "html+jsonld"
    COVERAGE = "nationwide yellow pages, ~990 activity categories, 88 cities / towns; strongest in Tbilisi"
    GIVES = ("name", "city", "address", "phones", "emails", "website", "socials", "categories",
             "legal_name", "id_code", "lat", "lon")
    FILTERS = ("category", "city")
    LIMITS = (f"robots.txt ({CHECKED}): /search.php, /search11.php and URLs with sort= / filter= / ubani= are "
              "disallowed and never requested, so there is no free-text search - a category is required; "
              "25 companies per page and no total count (only the number of pages); legal name and ID code "
              "only on the detail page; restaurants are a separate site section (resto.php), not wrapped.")
    REGIONS = ()
    HEALTH_QUERY = {"category": "hotel", "city": "batumi"}
    BASE = "https://www.yell.ge/"
    PAGE_SIZE = 25
    NUMERIC_CATEGORY_IDS = True

    CATEGORY_MAP = {"hotel": 367, "travel_agency": 445, "clinic": 174, "dental": 420, "pharmacy": 51,
                    "beauty": 398, "fitness": 467, "construction": 339, "real_estate": 456,
                    "building_materials": 340, "auto_service": 19, "car_rental": 24, "logistics": 28,
                    "retail": 210, "food_production": 170, "winery": 3739, "agriculture": 406, "it": 271,
                    "marketing": 357, "legal": 157, "accounting": 80, "finance": 66, "education": 370,
                    "entertainment": 95, "furniture": 3, "cleaning_services": 103, "security": 108}
    SITE_CATEGORIES = {
        367: "სასტუმროები", 2680: "ჰოსტელები", 445: "ტურისტული კომპანიები",
        174: "კლინიკები და სამკურნალო-დიაგნოსტიკური ცენტრები", 228: "საავადმყოფოები - მოზრდილთა",
        420: "სტომატოლოგიური კლინიკები", 51: "აფთიაქები", 398: "სილამაზის სალონები", 2340: "სპა ცენტრები",
        3953: "ბარბერშოპი", 467: "ფიტნეს კლუბები", 339: "სამშენებლო კომპანიები",
        534: "სამშენებლო-დეველოპერული კომპანიები", 456: "უძრავი ქონების სააგენტოები", 340: "სამშენებლო მასალები",
        19: "ავტოსერვისი", 13: "ავტონაწილები და აქსესუარები", 3487: "ავტოსალონები", 24: "ავტომობილების გაქირავება",
        28: "ტვირთების გადაზიდვა საავტომობილო ტრანსპორტით", 126: "ტვირთების ექსპედირება",
        325: "საკურიერო მომსახურება", 210: "მარკეტები", 311: "სავაჭრო ცენტრები", 422: "სასურსათო მაღაზიები",
        170: "კვების პროდუქტები - წარმოება", 3619: "პურის ქარხნები და საცხობები", 3739: "ღვინის წარმოება",
        3608: "ღვინის მარნები – ღვინის ტურები, დეგუსტაცია", 406: "სოფლის მეურნეობა - ორგანიზაციები",
        271: "პროგრამული უზრუნველყოფის შექმნა", 357: "სარეკლამო კომპანიები", 3481: "მარკეტინგული სააგენტოები",
        258: "პოლიგრაფიული მომსახურება", 157: "იურიდიული მომსახურება", 2: "ადვოკატები", 244: "ნოტარიუსები",
        80: "ბუღალტრული მომსახურება", 48: "აუდიტორული მომსახურება", 66: "ბანკები",
        2260: "მიკროსაფინანსო ორგანიზაციები", 102: "სადაზღვევო კომპანიები", 370: "სასწავლო ცენტრები",
        401: "კერძო სკოლები", 448: "უმაღლესი სასწავლებლები", 21: "ავტოსკოლები",
        95: "გასართობი და სათამაშო ცენტრები", 335: "კაზინოები", 172: "კინოთეატრები", 3: "ავეჯის მაღაზიები",
        4: "ავეჯის დამზადება", 103: "დალაგება დასუფთავება - ბინების და კომერციული ფართების",
        3534: "ტანსაცმლის ქიმწმენდა", 108: "დაცვის სამსახურები", 450: "დაცვის სისტემები"}
    # the site's city filter (F_select_region_city list on every listing page): Georgian name -> city_id
    SITE_CITIES = {
        "თბილისი": 1, "აბაშა": 2, "ადიგენი": 3, "ამბროლაური": 4, "ასპინძა": 5, "ახალქალაქი": 7, "ახალციხე": 8,
        "ახმეტა": 9, "ბათუმი": 10, "ბაღდათი": 11, "ბოლნისი": 13, "ბორჯომი": 14, "გარდაბანი": 17, "გორი": 19,
        "გურჯაანი": 22, "დედოფლისწყარო": 23, "დმანისი": 24, "დუშეთი": 25, "ვანი": 26, "ზესტაფონი": 27,
        "ზუგდიდი": 29, "თეთრიწყარო": 30, "თელავი": 31, "თერჯოლა": 32, "თიანეთი": 33, "კასპი": 34, "ლაგოდეხი": 35,
        "ლანჩხუთი": 36, "ლენტეხი": 38, "მარნეული": 40, "მარტვილი": 41, "მესტია": 43, "მცხეთა": 44,
        "ნინოწმინდა": 45, "ოზურგეთი": 46, "ონი": 47, "რუსთავი": 50, "საგარეჯო": 51, "სამტრედია": 52,
        "საჩხერე": 53, "სენაკი": 54, "სიღნაღი": 55, "ტყიბული": 58, "ფოთი": 59, "ქარელი": 60, "ქედა": 61,
        "ქობულეთი": 62, "ქუთაისი": 63, "სტეფანწმინდა": 65, "ყვარელი": 66, "შუახევი": 68, "ჩოხატაური": 70,
        "ჩხოროწყუ": 71, "ცაგერი": 72, "წალენჯიხა": 75, "წალკა": 76, "წყალტუბო": 79, "ჭიათურა": 80,
        "ხარაგაული": 81, "ხაშური": 82, "ხელვაჩაური": 83, "ხობი": 84, "ხონი": 85, "ხულო": 86, "აბასთუმანი": 90,
        "ბაკურიანი": 91, "ანაკლია": 92, "გუდაური": 93, "ურეკი": 95, "ჩაქვი": 97, "ახალგორი": 98, "ვალე": 99,
        "ჯვარი": 100, "გალი": 101, "წნორი": 102}
    CITY_MAP = _by_georgian_name(SITE_CITIES)
    CITY_PARENT = {"gonio": "batumi"}     # yell files Gonio addresses under Batumi

    def __init__(self, rate_limit: float = 1.3):
        super().__init__(rate_limit=rate_limit)
        self._site_cats = None

    # ── category list ──
    def categories(self) -> dict:
        """The site's whole category list (one request): {"items": [{"id", "name"}], "total"}."""
        url = self.BASE + "categories.php?lan=geo"
        page, err = self._get(url)
        if err:
            return err
        names = {}
        for cid, title in re.findall(r'<a[^>]*href="companies\.php\?lan=geo&(?:amp;)?rub=(\d+)"[^>]*>\s*<div[^>]*'
                                     r'class="category_div_2020"[^>]*title="([^"]*)"', re.sub(r"<!--.*?-->", "", page,
                                                                                               flags=re.S)):
            if _attr(title):
                names.setdefault(int(cid), _attr(title))
        if len(names) < 50:
            return self._layout("the category list was not found", url)
        self._site_cats = names
        return {"items": [{"id": k, "name": v} for k, v in names.items()], "total": len(names),
                "source": self.KEY, "source_url": url}

    def _live_categories(self):
        if self._site_cats is None:
            res = self.categories()
            if "error" in res:
                return None, res
        return self._site_cats, None

    # ── search ──
    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        p = self._page(page)
        if p is None:
            return self._err("page must be an integer >= 1", "bad_input")
        if not str(category or "").strip():
            if str(query or "").strip():
                return self._na("yell.ge: free-text search (search.php) is disallowed by its robots.txt; "
                                "only category listings are read - pass a category")
            return self._err("yell.ge needs a category (free text or a canonical slug)", "bad_input")
        rub, rub_name, err = self._pick_category(category, self._live_categories)
        if err:
            return err
        if rub is None:
            if resolve_category(category) == "restaurant":
                return self._na("yell.ge keeps restaurants in a separate site section (resto.php) that this "
                                "source does not wrap: no rub category listing is available for restaurants")
            return self._no_category(category)
        applied = {"category": (f"{rub_name} (rub {rub})" if str(rub_name or "").strip() else f"rub {rub}")}
        not_applied = ["query"] if str(query or "").strip() else []
        params = [("lan", "geo"), ("rub", rub)]
        note = ""
        if str(city or "").strip():
            cid, cname, slug = self._pick_city(city)
            if cid is None and slug in self.CITY_PARENT:
                parent = self.CITY_PARENT[slug]
                cid, cname = self.CITY_MAP[parent], CITIES[parent]["names"][0]
                not_applied.append("city")
                note = (f"yell.ge has no separate city {CITIES[slug]['names'][0]}: the {cname} listing is "
                        "returned - filter on the address. ")
            elif cid is None:
                return self._na(f"yell.ge has no city {str(city)[:40]!r} in its city filter")
            params.append(("city_id", cid))
            applied["city"] = cname
        if p > 1:
            params.append(("SR_pg", p))
        url = self.BASE + "companies.php?" + urllib.parse.urlencode(params)
        html, err = self._get(url)
        if err:
            return err
        items = self._parse_listing(html)
        if not items:
            if "ინფორმაცია ვერ მოიძებნა" in html:
                return self._result([], 0, p, False, url, applied, not_applied, note + "no company in this listing")
            return self._layout("no company cards and no 'nothing found' notice", url)
        m = re.search(r"გვერდი:\s*</span>\s*<span[^>]*>\s*(\d+)\s*\((\d+)\)", html)
        pages = int(m.group(2)) if m else None
        if pages is not None and p > pages:
            return self._result([], None, p, False, url, applied, not_applied,
                                note + f"page {p} is past the last page ({pages}): yell.ge re-serves its last page "
                                       "for higher page numbers, so no items are returned instead of duplicates",
                                total_pages=pages)
        has_more = (p < pages) if pages else False
        total = None if has_more or p > 1 else len(items)
        return self._result(items, total, p, has_more, url, applied, not_applied,
                            note + "yell.ge gives no total count, only the number of pages", total_pages=pages)

    def _parse_listing(self, page: str) -> list:
        ld = {}
        for b in jsonld_blocks(page):
            for e in _as_list(b.get("itemListElement")):
                it = e.get("item") if isinstance(e, dict) else None
                m = re.search(r"[?&]id=(\d+)", (it or {}).get("url") or "") if isinstance(it, dict) else None
                if m:
                    ld[m.group(1)] = it
        chunks = re.split(r'<div[^>]*\bid="SR_div_(\d+)"', page)
        cards = [(chunks[i], chunks[i + 1]) for i in range(1, len(chunks) - 1, 2)]
        if not cards:
            cards = [(cid, "") for cid in ld]
        items, seen = [], set()
        for cid, body in cards:
            if cid in seen:
                continue
            seen.add(cid)
            it = ld.get(cid) or {}
            addr = it.get("address") if isinstance(it.get("address"), dict) else {}
            name = _text(it.get("name")) or next(
                (t for t in (_text(x) for x in re.findall(
                    r'<a[^>]*href="/?company\.php\?lan=geo&(?:amp;)?id=' + cid + r'"[^>]*>(.*?)</a>', body, re.S))
                 if t and t != "map"), "")
            if not name:
                continue
            city, street = _text(addr.get("addressLocality")), _text(addr.get("streetAddress"))
            m = re.search(r"<!--misamarti-->(.*?)<style", body, re.S)
            shown = _text(m.group(1)) if m else ""
            if shown and "." in shown:
                head, rest = shown.split(".", 1)
                city = city or head.strip()
                street = re.sub(r"\s+,", ",", rest).strip() or street
            m = re.search(r'class="tel_font_companies"[^>]*>(.*?)</div>', body, re.S)
            phones = _PHONE_RX.findall(_text(m.group(1))) if m else _as_list(it.get("telephone"))
            links = [(_attr(h), _text(t).lower()) for h, t in re.findall(
                r'<a[^>]*href="([^"]*)"[^>]*id="SR_links_2_New"[^>]*>(.*?)</a>', body, re.S)]
            cats = [_text(t) for t in re.findall(r'<a[^>]*href="companies\.php\?lan=geo&(?:amp;)?rub=\d+"[^>]*>(.*?)</a>',
                                                 body, re.S)]
            items.append(record(self.KEY, f"{self.BASE}company.php?lan=geo&id={cid}", name, city=city,
                                address=street, phones=phones,
                                emails=[h for h, _ in links if h.lower().startswith("mailto:")],
                                website=next((h for h, t in links if t == "website"), ""),
                                socials=[h for h, t in links if h.lower().startswith("http") and t != "website"],
                                categories=[c for c in cats if c], source_id=cid))
        return items

    # ── detail ──
    def company(self, source_id: str) -> dict:
        cid = str(source_id or "").strip()
        if not re.fullmatch(r"\d{1,9}", cid):
            return self._err("yell source_id is the numeric company id (company.php?id=...)", "bad_input")
        url = f"{self.BASE}company.php?lan=geo&id={cid}"
        page, stop = self._detail(url)
        if stop:
            return stop
        b = _local_business(page)
        if not b:
            return self._layout("the company page carries no LocalBusiness JSON-LD", url)
        addr = b.get("address") if isinstance(b.get("address"), dict) else {}
        geo = b.get("geo") if isinstance(b.get("geo"), dict) else {}
        street = ", ".join(x for x in (_text(addr.get("addressRegion")), _text(addr.get("streetAddress"))) if x)
        i = page.find("კატეგორიები:")
        cats = [_text(t).strip(" |,") for t in re.findall(
            r'<a[^>]*href="companies\.php\?lan=geo&(?:amp;)?rub=\d+"[^>]*>(.*?)</a>',
            page[i:i + 6000] if i >= 0 else "", re.S)]
        phones = [str(x) for x in _as_list(b.get("telephone"))]
        for m in re.finditer(r'class="tel_font(?:\s[^"]*)?"[^>]*>(.*?)</div>', page, re.S):
            phones += _PHONE_RX.findall(_text(m.group(1)))
        rec = record(self.KEY, url, _text(b.get("name")), legal_name=_text(b.get("legalName")),
                     id_code=b.get("taxID"), city=_text(addr.get("addressLocality")), address=street,
                     phones=phones, emails=str(b.get("email") or ""),
                     website=str(b.get("url") or ""), socials=[str(x) for x in _as_list(b.get("sameAs"))],
                     description=_text(b.get("description")), categories=[c for c in cats if c],
                     lat=_num(geo.get("latitude")), lon=_num(geo.get("longitude")), source_id=cid)
        return {"found": True, **rec}


# ══════════════════════════════════════════════════════════════
# biznesebi.ge
# ══════════════════════════════════════════════════════════════
class BiznesebiSource(_Directory):
    """biznesebi.ge - national business directory (one search endpoint with category / city / text)."""

    KEY = "biznesebi"
    HOST = "biznesebi.ge"
    LABEL = "Biznesebi.ge"
    TIER = 1
    DEFAULT = True
    ACCESS = "html+jsonld"
    COVERAGE = "nationwide business directory, ~18,000 businesses, 70 cities / towns, 3-level category tree"
    GIVES = ("name", "categories", "city", "address", "phones", "description", "lat", "lon", "emails",
             "website", "socials")
    FILTERS = ("category", "city", "query")
    LIMITS = (f"robots.txt ({CHECKED}): pages are open to 'User-agent: *'; /api/, /paneli/, account pages and "
              "/biznesi/*/motxovna are disallowed and never requested; the same file disallows everything for "
              "several named AI crawlers (GPTBot, anthropic-ai, CCBot ...) - Ordo's own User-Agent is not one of "
              "them. A search card has one phone and no e-mail / website: those are on the detail page. "
              "20 businesses per page.")
    REGIONS = ()
    HEALTH_QUERY = {"category": "hotel", "city": "batumi"}
    BASE = "https://biznesebi.ge"

    CATEGORY_MAP = {
        "hotel": "sastumroebi-da-gantavseba", "restaurant": "restornebi-kafeebi-barebi-klubebi",
        "cafe_bar": "restornebi-kafeebi-barebi-klubebi", "travel_agency": "turebi-da-eqskursiebi",
        "clinic": "klinikebi-da-eqimebi", "dental": "stomatologiuri-momsakhureba",
        "pharmacy": "aftiaqebi-da-farmatsia", "beauty": "silamaze-da-higiena", "fitness": "sporti-da-fitnesi",
        "construction": "mshenebloba-remonti-udzravi-qoneba", "real_estate": "udzravi-qoneba",
        "building_materials": "samsheneblo-masalebi-da-instrumentebi", "auto_service": "avtoservisi-da-remonti",
        "logistics": "transporti-da-gadazidvebi", "retail": "maghaziebi-da-vachroba",
        "food_production": "kvebis-mrewveloba-sasmelebi", "winery": "sasmelebis-da-ghvinis-warmoeba",
        "manufacturing": "b2b-da-warmoeba", "agriculture": "soflis-meurneoba-mebagheoba-tskhovelebi",
        "it": "sainformatsio-teqnologiebi-kavshirgabmuloba", "marketing": "reklama-poligrafia-masmedia",
        "legal": "samartali-da-notariusi", "accounting": "finansebi-dazghveva-samartali",
        "finance": "finansebi-da-dazghveva", "education": "ganatleba-metsniereba-dasaqmeba",
        "entertainment": "gartoba-da-tavisufali-dro", "furniture": "aveji-saojakho-nivtebi-sachuqrebi",
        "cleaning_services": "sayofatskhovrebo-momsakhureba", "security": "datsva-da-usafrtkhoeba"}
    # the two upper levels of the site's category tree (/kategoria), slug -> Georgian name
    SITE_CATEGORIES = {
        "kveba-da-gartoba": "კვება და სასმელი", "restornebi-kafeebi-barebi-klubebi": "რესტორნები, კაფეები, ბარები",
        "sasursato-vachroba": "სასურსათო მაღაზიები", "janmrteloba-da-silamaze": "ჯანმრთელობა და სილამაზე",
        "klinikebi-da-eqimebi": "კლინიკები და ექიმები", "stomatologiuri-momsakhureba": "სტომატოლოგია",
        "aftiaqebi-da-farmatsia": "აფთიაქები და ფარმაცია",
        "diagnostika-da-laboratoriebi": "დიაგნოსტიკა და ლაბორატორიები",
        "sameditsino-teqnika-da-optika": "სამედიცინო ტექნიკა და ოპტიკა",
        "reabilitatsia-da-movla": "რეაბილიტაცია და მოვლა", "silamaze-da-higiena": "სილამაზის სალონები",
        "estetikuri-meditsina-da-spa": "ესთეტიკური მედიცინა და სპა",
        "maghaziebi-da-vachroba": "მაღაზიები და ვაჭრობა",
        "tansatsmeli-fekhsatsmeli-aqsesuarebi": "ტანსაცმელი და ფეხსაცმელი",
        "samkauli-da-aqsesuarebi": "სამკაული და აქსესუარები",
        "parfiumeria-da-kosmetikis-maghaziebi": "პარფიუმერია და კოსმეტიკა",
        "aveji-saojakho-nivtebi-sachuqrebi": "ავეჯი", "sakhlis-dekori-da-nivtebi": "სახლის დეკორი და ნივთები",
        "sachuqrebi-satamashoebi-wignebi": "საჩუქრები, სათამაშოები, წიგნები",
        "yvavilebi-da-mtsenareebi": "ყვავილები და მცენარეები",
        "saojakho-saofise-teqnika-kompiuterebi": "ტექნიკა და ელექტრონიკა",
        "tskhovelebi-da-zoomaghaziebi": "ცხოველები და ზოომაღაზიები",
        "momsakhureba-da-khelosnebi": "მომსახურება და ხელოსნები",
        "sayofatskhovrebo-momsakhureba": "საყოფაცხოვრებო მომსახურება", "remonti-da-khelosani": "რემონტი და ხელოსანი",
        "veterinaria-da-tskhovelebis-movla": "ვეტერინარია და ცხოველების მოვლა",
        "rituali-da-tseremonia": "რიტუალური მომსახურება", "datsva-da-usafrtkhoeba": "დაცვა და უსაფრთხოება",
        "avto-da-transporti": "ავტო და ტრანსპორტი", "avtomobilebi-mototeqnika": "ავტომობილები და გაყიდვა",
        "avtoservisi-da-remonti": "ავტოსერვისი და რემონტი",
        "avtonawilebi-da-aqsesuarebi": "ავტონაწილები და აქსესუარები",
        "sawvavi-da-avtosadgomi": "საწვავი და ავტოსადგომი", "avtoskolebi-da-swavleba": "ავტოსკოლები",
        "transporti-da-gadazidvebi": "გადაზიდვები და ლოჯისტიკა", "mgzavrta-gadayvana": "მგზავრთა გადაყვანა",
        "mshenebloba-da-udzravi-qoneba": "მშენებლობა და უძრავი ქონება", "udzravi-qoneba": "უძრავი ქონება",
        "mshenebloba-remonti-udzravi-qoneba": "სამშენებლო კომპანიები და სამუშაოები",
        "samsheneblo-masalebi-da-instrumentebi": "სამშენებლო მასალები და ინსტრუმენტები",
        "sainzhinro-sistemebi": "საინჟინრო სისტემები", "kari-fanjara-fasadi": "კარი, ფანჯარა, ფასადი",
        "interieri-da-dizaini": "ინტერიერი და დიზაინი", "teqnikis-gaqiraveba": "ტექნიკის გაქირავება",
        "finansebi-da-samartali": "ბიზნესი, ფინანსები და სამართალი",
        "finansebi-da-dazghveva": "ფინანსები და დაზღვევა", "samartali-da-notariusi": "სამართალი და ნოტარიუსი",
        "finansebi-dazghveva-samartali": "ბუღალტერია და აუდიტი", "konsaltingi-da-hr": "კონსალტინგი და HR",
        "reklama-poligrafia-masmedia": "რეკლამა და მარკეტინგი", "poligrafia-da-bechdva": "პოლიგრაფია და ბეჭდვა",
        "media-da-gamotsemebi": "მედია და გამოცემები",
        "ganatleba-da-teqnologiebi": "განათლება და ტექნოლოგიები",
        "ganatleba-metsniereba-dasaqmeba": "სკოლები და ბაღები", "umaghlesi-da-profesiuli": "უმაღლესი და პროფესიული",
        "kursebi-da-treningebi": "კურსები და ტრენინგები", "khelovnebis-skolebi": "ხელოვნება და მუსიკა",
        "metsniereba-da-bibliotekebi": "მეცნიერება და ბიბლიოთეკები",
        "sainformatsio-teqnologiebi-kavshirgabmuloba": "IT და პროგრამირება",
        "telekomi-da-interneti": "ტელეკომი და ინტერნეტი", "turizmi-da-gantavseba": "ტურიზმი და განთავსება",
        "sastumroebi-da-gantavseba": "სასტუმროები და განთავსება", "turebi-da-eqskursiebi": "ტურები და ექსკურსიები",
        "biletebi-da-transferi": "ბილეთები და ტრანსფერი", "sporti-gartoba-kultura": "სპორტი, გართობა და კულტურა",
        "sporti-da-fitnesi": "სპორტი და ფიტნესი",
        "sportuli-inventari-da-aghchurviloba": "სპორტული ინვენტარი და აღჭურვილობა",
        "gartoba-da-tavisufali-dro": "გართობა და თავისუფალი დრო", "azartuli-tamashebi": "აზარტული თამაშები",
        "kultura-da-khelovneba": "კულტურა და ხელოვნება",
        "kultura-khelovneba-shoubiznesi": "ღონისძიებები და წარმოება",
        "b2b-da-warmoeba": "წარმოება, აგრო და B2B", "kvebis-mrewveloba-sasmelebi": "კვების წარმოება",
        "sasmelebis-da-ghvinis-warmoeba": "სასმელების და ღვინის წარმოება",
        "qimiuri-samto-metalurgiuli-mrewveloba": "ქიმია და მრეწველობა",
        "energetika-eleqtroteqnika-avtomatizatsia": "ენერგეტიკა და ელექტროტექნიკა",
        "soflis-meurneoba-mebagheoba-tskhovelebi": "სოფლის მეურნეობა",
        "sabitumo-da-distributsia": "საბითუმო და დისტრიბუცია",
        "biznes-lojistika-da-relokatsia": "ბიზნეს ლოჯისტიკა და რელოკაცია",
        "sakhelmwifo-da-sazogado": "სახელმწიფო და საზოგადოება",
        "sakhelmwifo-organoebi-saelchoebi": "სახელმწიფო ორგანოები",
        "sazogadoebrivi-religiuri-organizatsiebi": "საზოგადოებრივი ორგანიზაციები",
        "religia-da-tadzrebi": "რელიგია და ტაძრები"}
    # the site filters on the GEORGIAN city name; Gudauri / Gonio / Chakvi are not in its city list
    CITY_MAP = {slug: c["names"][0] for slug, c in CITIES.items() if slug not in ("gudauri", "gonio", "chakvi")}

    def categories(self) -> dict:
        """The two upper levels of the site's category tree (one request)."""
        url = self.BASE + "/kategoria"
        page, err = self._get(url)
        if err:
            return err
        names = {}
        for slug, inner in re.findall(r'<a[^>]*href="/kategoria/([a-z0-9-]+)"[^>]*>(.*?)</a>', page, re.S):
            m = re.search(r"<h[1-4][^>]*>(.*?)</h[1-4]>", inner, re.S)
            name = _text(m.group(1) if m else inner)
            if name and slug not in names:
                names[slug] = name[:80]
        if len(names) < 20:
            return self._layout("the category list was not found", url)
        return {"items": [{"id": k, "name": v} for k, v in names.items()], "total": len(names),
                "source": self.KEY, "source_url": url}

    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        p = self._page(page)
        if p is None:
            return self._err("page must be an integer >= 1", "bad_input")
        category, city, query = (" ".join(str(x or "").split()) for x in (category, city, query))
        if not (category or city or query):
            return self._err("biznesebi.ge needs a category, a city or a query", "bad_input")
        params, applied, not_applied = [("type", "businesses")], {}, []
        if query:
            params.append(("q", query))
            applied["query"] = query
        if category:
            slug, name, _ = self._pick_category(category)
            if slug is None and re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)+", category):
                slug, name = category, ""          # a site slug of the third level, passed as is
            if slug is None:
                return self._no_category(category)
            params.append(("kategoria", slug))
            applied["category"] = f"{name} ({slug})" if name else slug
        if city:
            cname, _, cslug = self._pick_city(city)
            if cname is None and not cslug and _GEO.search(city):
                cname = city                       # a Georgian town name outside the canonical list
            if cname is None:
                return self._na(f"biznesebi.ge has no city {city[:40]!r} in its city filter "
                                "(it filters on the Georgian city name)")
            params.append(("qalaqi", cname))
            applied["city"] = cname
        if p > 1:
            params.append(("page", p))
        url = self.BASE + "/dzieba?" + urllib.parse.urlencode(params)
        html, err = self._get(url)
        if err:
            return err
        m = re.search(r"data-list-toolbar.*?<h1[^>]*>.*?</h1>\s*<span[^>]*>(.*?)</span>", html, re.S)
        digits = re.sub(r"\D", "", _text(m.group(1))) if m else ""
        if not digits:
            return self._layout("the result count was not found", url)
        total = int(digits)
        items = self._parse_cards(html)
        if not items and (total or "ვერაფერი მოიძებნა" not in html) and not (total and p > 1):
            return self._layout(f"the page states {total} results but no business card was parsed", url)
        return self._result(items, total, p, p * self.PAGE_SIZE < total, url, applied, not_applied,
                            "e-mail and website are on the detail page: company(source_id)" if items
                            else "no business matched")

    def _parse_cards(self, page: str) -> list:
        """Result cards of /dzieba. The streamed data objects (address, coordinates) are used when
        present; the rendered <article> cards are the fallback."""
        data = {}
        for raw in re.findall(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', page):
            try:
                chunk = json.loads(raw)
            except ValueError:
                continue
            dec = json.JSONDecoder()
            for m in re.finditer(r'\{"id":"[^"]+","nameKa":', chunk):
                try:
                    obj, _ = dec.raw_decode(chunk, m.start())
                except ValueError:
                    continue
                if isinstance(obj, dict) and obj.get("slug"):     # "$5c"-style values point at other chunks
                    data.setdefault(obj["slug"], {k: ("" if isinstance(v, str) and re.fullmatch(r"\$[0-9a-f]+", v)
                                                      else v) for k, v in obj.items()})
        items, seen = [], set()
        for art in re.findall(r"<article\b.*?</article>", page, re.S):
            m = re.search(r'href="/biznesi/([^"?#/]+)[^"]*"', art)
            if not m or m.group(1) in seen:
                continue
            slug = urllib.parse.unquote(m.group(1))
            seen.add(m.group(1))
            o = data.get(slug) or {}
            h3 = re.search(r"<h3[^>]*>(.*?)</h3>", art, re.S)
            name = _text(o.get("nameKa") or o.get("name") or (h3.group(1) if h3 else ""))
            if not name:
                continue
            tail = art[h3.end():] if h3 else art
            spans = [t for t in (_text(x) for x in re.findall(r"<span[^>]*>([^<]*)</span>", tail.split("<p", 1)[0])) if t]
            geo = o.get("_geo") if isinstance(o.get("_geo"), dict) else {}
            ll = re.search(r"destination=(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)", art)
            desc = re.search(r"<p[^>]*>(.*?)</p>", art, re.S)
            city = _text(o.get("cityKa")) or (spans[1] if len(spans) > 1 else "")
            items.append(record(
                self.KEY, f"{self.BASE}/biznesi/{slug}", name,
                categories=[_text(o.get("categoryNameKa")) or (spans[0] if spans else "")],
                city=city.split(",")[0].strip(),
                address=", ".join(x for x in (_text(o.get("districtKa")), _text(o.get("addressKa"))) if x),
                phones=[_attr(x) for x in re.findall(r'href="tel:([^"]+)"', art)] or [str(o.get("phone") or "")],
                description=_text(_html_lib.unescape(str(o.get("descriptionKa") or ""))) or
                (_text(_html_lib.unescape(desc.group(1))) if desc else ""),
                lat=_num(geo.get("lat")) if geo else (_num(ll.group(1)) if ll else None),
                lon=_num(geo.get("lng")) if geo else (_num(ll.group(2)) if ll else None), source_id=slug))
        return items

    def company(self, source_id: str) -> dict:
        slug = str(source_id or "").strip().strip("/")
        if not re.fullmatch(r"[A-Za-z0-9%_.\-]{1,200}", slug):
            return self._err("biznesebi source_id is the slug of /biznesi/<slug>", "bad_input")
        url = f"{self.BASE}/biznesi/{slug}"
        page, stop = self._detail(url)
        if stop:
            return stop
        b = _local_business(page)
        if not b:
            return self._layout("the business page carries no LocalBusiness JSON-LD", url)
        addr = b.get("address") if isinstance(b.get("address"), dict) else {}
        geo = b.get("geo") if isinstance(b.get("geo"), dict) else {}
        crumbs = next((x for x in jsonld_blocks(page) if "BreadcrumbList" in _as_list(x.get("@type"))), {})
        cats = [_text(e.get("name")) for e in _as_list(crumbs.get("itemListElement"))
                if isinstance(e, dict) and "/kategoria/" in str(e.get("item") or "")]
        same = [str(x) for x in _as_list(b.get("sameAs"))]
        rec = record(self.KEY, url, _text(b.get("name")), legal_name=_text(b.get("legalName")),
                     city=_text(addr.get("addressLocality")),
                     address=_text(addr.get("streetAddress")), phones=[str(x) for x in _as_list(b.get("telephone"))],
                     emails=[str(x) for x in _as_list(b.get("email"))], website=_own_site(same),
                     socials=same, description=_text(b.get("description")), categories=list(dict.fromkeys(cats[::-1])),
                     lat=_num(geo.get("latitude")), lon=_num(geo.get("longitude")), source_id=slug)
        return {"found": True, **rec}


# ══════════════════════════════════════════════════════════════
# city24.ge
# ══════════════════════════════════════════════════════════════
class City24Source(_Directory):
    """city24.ge - city map + organization catalogue (category x city listings, detail pages)."""

    KEY = "city24"
    HOST = "city24.ge"
    LABEL = "City24.ge"
    TIER = 1
    DEFAULT = True
    ACCESS = "html"
    COVERAGE = ("organization catalogue of 19 cities / resorts plus the whole country ('georgia') "
                "(Tbilisi by far the largest, Batumi ~500), 25 categories with subcategories; "
                "many entries are several years old")
    GIVES = ("name", "city", "address", "description", "phones", "emails", "website", "socials", "categories")
    FILTERS = ("category", "city")
    LIMITS = (f"robots.txt ({CHECKED}): only service folders (/signup/, /cms/, /adminka/ ...) are disallowed. "
              "A listing card has name, address and description only - phones, e-mail and website are on the "
              "detail page (company). The site search draws results with JavaScript, so there is no free-text "
              "search here; 20 organizations per page; no ID codes.")
    REGIONS = ()
    HEALTH_QUERY = {"category": "hotel", "city": "batumi"}
    BASE = "https://city24.ge"

    CATEGORY_MAP = {
        "hotel": "tourism/hotels", "restaurant": "bars-restaurants-entertainment",
        "cafe_bar": "bars-restaurants-entertainment/cafe-bars", "travel_agency": "tourism/travel-companies",
        "clinic": "medicine/clinics", "dental": "medicine/dental-services", "pharmacy": "medicine/pharmacies",
        "beauty": "health-and-beauty/beauty-saloons", "fitness": "health-and-beauty/fitness-clubs",
        "construction": "real-estate-construction/development-and-construction-companies",
        "real_estate": "real-estate-construction/real-estate-companies",
        "building_materials": "real-estate-construction/building-and-construction-materials",
        "auto_service": "auto-moto/auto-service", "car_rental": "auto-moto/car-rentals",
        "logistics": "transport-shipping/shipping-logistics", "retail": "shops-and-shopping",
        "food_production": "food-and-drink", "winery": "food-and-drink/alcoholic-drinks",
        "manufacturing": "manufacturing-and-production", "agriculture": "manufacturing-and-production/agriculture",
        "it": "computer-internet", "marketing": "advertising-polygraphy", "legal": "jurisprudence",
        "accounting": "banks-finance-insurance/accounting-auditing", "finance": "banks-finance-insurance",
        "education": "education-and-science",
        "entertainment": "bars-restaurants-entertainment/entertainment-and-gaming-centers",
        "furniture": "shops-and-shopping/household-furniture", "cleaning_services": "service/harvesting-cleaning",
        "security": "safety-and-security"}
    SITE_CATEGORIES = {
        "auto-moto": "ავტო - მოტო", "banks-finance-insurance": "ბანკები, ფინანსები, დაზღვევა",
        "bars-restaurants-entertainment": "ბარები, რესტორნები, გართობა",
        "education-and-science": "განათლება და მეცნიერება", "safety-and-security": "დაცვა და უსაფრთხოება",
        "mother-and-child": "დედა და ბავშვი", "diplomacy-society-politics": "დიპლომატია, საზოგადოება, პოლიტიკა",
        "jurisprudence": "იურისპრუდენცია", "food-and-drink": "კვების პროდუქტები და სასმელები",
        "computer-internet": "კომპიუტერი, ინტერნეტი", "culture-and-art": "კულტურა და ხელოვნება",
        "shops-and-shopping": "მაღაზიები და შოპინგი", "medicine": "მედიცინა", "service": "მომსახურება",
        "manufacturing-and-production": "მრეწველობა და წარმოება", "advertising-polygraphy": "რეკლამა, პოლიგრაფია",
        "state-institutions": "სახელმწიფო დაწესებულებები", "sport": "სპორტი", "tourism": "ტურიზმი",
        "transport-shipping": "ტრანსპორტი, გადაზიდვები", "real-estate-construction": "უძრავი ქონება, მშენებლობა",
        "health-and-beauty": "ჯანმრთელობა და სილამაზე",
        "communications-media": "კავშირგაბმულობა, მედია", "religion": "რელიგია", "pets": "შინაური ცხოველები",
        # subcategories the canonical map points at
        "tourism/hotels": "სასტუმროები", "tourism/hostels": "ჰოსტელები",
        "tourism/travel-companies": "ტურისტული კომპანიები",
        "bars-restaurants-entertainment/cafe-bars": "კაფე-ბარები",
        "bars-restaurants-entertainment/georgian-restaurants": "ქართული რესტორნები",
        "bars-restaurants-entertainment/night-clubs": "ღამის კლუბები",
        "bars-restaurants-entertainment/entertainment-and-gaming-centers": "გასართობი და სათამაშო ცენტრები",
        "medicine/clinics": "კლინიკები", "medicine/dental-services": "სტომატოლოგიური მომსახურება",
        "medicine/pharmacies": "აფთიაქები", "health-and-beauty/beauty-saloons": "სილამაზის სალონები",
        "health-and-beauty/fitness-clubs": "ფიტნეს კლუბები", "health-and-beauty/spa-saloons": "სპა სალონები",
        "real-estate-construction/development-and-construction-companies": "დეველოპერული და სამშენებლო კომპანიები",
        "real-estate-construction/real-estate-companies": "უძრავი ქონების კომპანიები",
        "real-estate-construction/building-and-construction-materials": "სამშენებლო მასალები",
        "auto-moto/auto-service": "ავტო სერვისი", "auto-moto/car-rentals": "ავტო ტრანსპორტის გაქირავება",
        "auto-moto/auto-parts": "ავტო ნაწილები", "transport-shipping/shipping-logistics": "ტვირთების გადაზიდვა, ლოგისტიკა",
        "food-and-drink/alcoholic-drinks": "ალკოჰოლური სასმელები",
        "manufacturing-and-production/agriculture": "სოფლის მეურნეობა",
        "banks-finance-insurance/accounting-auditing": "ბუღალტერია, აუდიტი",
        "banks-finance-insurance/banks": "ბანკები", "jurisprudence/lawyers": "ადვოკატურა",
        "jurisprudence/notaries": "ნოტარიუსები", "shops-and-shopping/household-furniture": "საყოფაცხოვრებო ავეჯი",
        "service/harvesting-cleaning": "დალაგება, დასუფთავება",
        "computer-internet/software-development": "პროგრამული უზრუნველყოფა (შექმნა)",
        "advertising-polygraphy/advertising-agencies": "სარეკლამო სააგენტოები"}
    CITY_MAP = {"tbilisi": "tbilisi", "batumi": "batumi", "kutaisi": "kutaisi", "rustavi": "rustavi",
                "poti": "poti", "gori": "gori", "bakuriani": "bakuriani",
                "akhaltsikhe": "akhaltsikhe", "gudauri": "gudauri",
                "stepantsminda": "kazbegi", "marneuli": "marneuli",
                "sighnaghi": "signagi", "mestia": "mestia"}
    SITE_CITIES = {"საქართველო": "georgia", "ცემი": "cemi", "გარდაბანი": "gardabani", "კოჯორი": "kojori",
                   "ყვარელი": "kvareli", "შეკვეთილი": "shekvetili", "წყალტუბო": "tskaltubo"}
    _CITY_NAMES = {}        # site city slug -> Georgian name (filled below the class)

    def categories(self, city: str = "") -> dict:
        """The top categories of a city (or of the whole country) with organization counts (one request)."""
        if str(city or "").strip():
            cslug, _, _ = self._pick_city(city)
            if cslug is None:
                return self._na(f"city24.ge does not cover the city {str(city)[:40]!r}")
        else:
            cslug = "georgia"
        url = f"{self.BASE}/ge/{cslug}/catalogue/"
        page, err = self._get(url)
        if err:
            return err
        items = []
        for slug, inner in re.findall(r'<a[^>]*href="/ge/' + cslug + r'/catalogue/([a-z0-9-]+)"[^>]*>(.*?)</a>',
                                      page, re.S):
            n = re.search(r"csd-cat-name[^>]*>(.*?)</section>", inner, re.S)
            c = re.search(r"csd-cat-count[^>]*>\s*\((\d+)\)", inner)
            if n and not any(i["id"] == slug for i in items):
                items.append({"id": slug, "name": _text(n.group(1)), "count": int(c.group(1)) if c else None})
        if not items:
            return self._layout("the category list was not found", url)
        return {"items": items, "total": len(items), "source": self.KEY, "source_url": url}

    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        p = self._page(page)
        if p is None:
            return self._err("page must be an integer >= 1", "bad_input")
        if not str(category or "").strip():
            if str(query or "").strip():
                return self._na("city24.ge: the site search draws its results with JavaScript (not in the "
                                "server-rendered page); only category listings are read - pass a category")
            return self._err("city24.ge needs a category (free text or a canonical slug)", "bad_input")
        path, name, _ = self._pick_category(category)
        if path is None:
            return self._no_category(category)
        cslug, cname = "georgia", ""
        if str(city or "").strip():
            cslug, cname, _ = self._pick_city(city)
            if cslug is None:
                return self._na(f"city24.ge does not cover the city {str(city)[:40]!r} "
                                "(19 cities: Tbilisi, Batumi, Kutaisi, Rustavi, Poti, Gori ...)")
        applied = {"category": f"{name} ({path})" if name else path, "city": cname if cslug != "georgia" else ""}
        not_applied = ["query"] if str(query or "").strip() else []
        url = f"{self.BASE}/ge/{cslug}/catalogue/{path}" + (f"/page-{p}" if p > 1 else "")
        html, err = self._get(url)
        if err:
            return err
        lst = re.search(r'<ul class="csd-organizations-ul">(.*?)</ul>', html, re.S)
        if not lst:
            if re.search(r"<title>[^<]*404 Not Found", html):
                if p > 1:
                    return self._result([], None, p, False, url, applied, not_applied,
                                        f"city24.ge has no page {p} for this category (its own '404 Not Found' "
                                        "page): the requested page is past the last page; the total number of "
                                        "organizations is not known")
                return self._result([], 0, p, False, url, applied, not_applied,
                                    "city24.ge has no such category page for this city (its own '404 Not Found' "
                                    "page): no organization of this category is listed there")
            return self._layout("the organization list was not found", url)
        items = []
        for li in re.split(r"<li\b", lst.group(1))[1:]:
            m = re.search(r'csd-org-name[^>]*>\s*<a href="/ge/([a-z-]+)/organizations/(\d+)/([^"]*)"[^>]*>(.*?)</a>',
                          li, re.S)
            if not m:
                continue
            oc, oid, oslug, oname = m.group(1), m.group(2), m.group(3), _text(m.group(4))
            d = re.search(r'class="csd-org-descr"[^>]*>(.*?)</section>', li, re.S)
            a = re.search(r'class="csd-org-addr[^"]*"[^>]*>(.*?)</section>', li, re.S)
            items.append(record(self.KEY, f"{self.BASE}/ge/{oc}/organizations/{oid}/{oslug}", oname,
                                city=self._CITY_NAMES.get(oc, ""), address=_text(a.group(1)).rstrip(", ") if a else "",
                                description=_text(d.group(1)) if d else "",
                                categories=[name] if name else [], source_id=f"{oc}/{oid}/{oslug}"))
        if not items:
            return self._layout("the organization list is empty", url)
        pages = [int(x) for x in re.findall(r'/catalogue/' + re.escape(path) + r'/page-(\d+)"', html)]
        last = max(pages) if pages else p
        sub = re.search(r'href="/ge/' + cslug + r'/catalogue/' + re.escape(path) + r'"[^>]*>.*?\((\d+)\)', html, re.S)
        total = int(sub.group(1)) if sub and "/" in path else (len(items) if last <= 1 and p == 1 else None)
        return self._result(items, total, p, p < last, url, applied, not_applied,
                            "phones, e-mail and website are on the detail page: company(source_id)",
                            total_pages=last)

    def company(self, source_id: str) -> dict:
        m = re.fullmatch(r"([a-z-]+)/(\d+)(?:/([^/?#\s]*))?", str(source_id or "").strip().strip("/"))
        if not m:
            return self._err('city24 source_id is "<city>/<id>/<slug>" (from /ge/<city>/organizations/<id>/<slug>)',
                             "bad_input")
        oc, oid, oslug = m.group(1), m.group(2), m.group(3) or "-"
        url = f"{self.BASE}/ge/{oc}/organizations/{oid}/{oslug}"
        page, stop = self._detail(url)
        if stop:
            return stop
        h1 = re.search(r'<h1[^>]*itemprop="name"[^>]*>(.*?)</h1>', page, re.S)
        if not h1:
            if re.search(r"<title>[^<]*404 Not Found", page):
                return {"found": False, "source": self.KEY, "source_url": url,
                        "note": "city24.ge answered its '404 Not Found' page for this id"}
            return self._layout("the organization name was not found", url)

        def block(cls):
            return " ".join(re.findall(r'<li class="' + cls + r'"[^>]*>(.*?)</li>', page, re.S))

        phones = [re.sub(r"^\+?995\s*0", "+995", _attr(x)) for x in re.findall(r'href="tel:([^"]+)"', block("csd-org-li-phone"))]
        links = [_attr(x) for x in re.findall(r'<a[^>]*href="([^"]+)"', block("csd-org-li-www"))]
        after = page[h1.end():h1.end() + 6000]
        d = re.search(r"<h2[^>]*>(.*?)</h2>", after, re.S)
        cats = list(dict.fromkeys(_text(x) for x in re.findall(
            r'<h2><a href="/ge/[a-z-]+/catalogue/[^"]+">(.*?)</a></h2>', page, re.S)))
        rec = record(self.KEY, url, _text(h1.group(1)), city=self._CITY_NAMES.get(oc, ""),
                     address=_text(block("csd-org-li-address")).rstrip(", "), phones=phones,
                     emails=[_attr(x) for x in re.findall(r'href="mailto:([^"]+)"', block("csd-org-li-at"))],
                     website=_own_site(links), socials=links,
                     description=_text(d.group(1)) if d else "", categories=cats, source_id=f"{oc}/{oid}/{oslug}")
        return {"found": True, **rec}


City24Source._CITY_NAMES = {**{v: k for k, v in City24Source.SITE_CITIES.items()},
                            **{v: CITIES[k]["names"][0] for k, v in City24Source.CITY_MAP.items()}}


# ══════════════════════════════════════════════════════════════
# madloba.info
# ══════════════════════════════════════════════════════════════
class MadlobaSource(_Directory):
    """madloba.info - city guide / review catalogue. robots.txt leaves only page 1 of a city x category
    listing and the detail pages, so this is a TIER 2 source."""

    KEY = "madloba"
    HOST = "madloba.info"
    LABEL = "Madloba.info"
    TIER = 2
    DEFAULT = True
    ACCESS = "html+jsonld"
    COVERAGE = ("review catalogue of ~110 cities / villages; Batumi, Tbilisi and Kutaisi are the large ones "
                "(Batumi hotels: ~1,050); category slugs differ per city")
    GIVES = ("name", "city", "address", "phones", "description", "website", "socials", "lat", "lon")
    FILTERS = ("category", "city")
    LIMITS = (f"robots.txt ({CHECKED}): /search/*, ?q=, ?page=, ?type=, ?tag=, ?address= are disallowed - ONLY "
              "page 1 (16 organizations) of a city x category listing and direct detail pages are read; "
              "page > 1 and free-text search are answered not_applicable. A city is required. Category slugs "
              "differ per city: verified for Batumi, Tbilisi, Kutaisi, elsewhere the common slug is tried and "
              "HTTP 404 is answered not_applicable. Many Georgian labels are machine translations; no ID codes.")
    REGIONS = ()
    HEALTH_QUERY = {"category": "hotel", "city": "batumi"}
    BASE = "https://madloba.info"
    PAGE_SIZE = 16

    CATEGORY_MAP = {"hotel": "hotels", "restaurant": "restaurants", "cafe_bar": "cafe",
                    "travel_agency": "travel-companies", "clinic": "medical-centers", "dental": "dentistry",
                    "pharmacy": "pharmacy", "beauty": "beauty-salons", "fitness": "sportivnyye-kompleksy",
                    "construction": "construction-companies", "real_estate": "real-estate-agency",
                    "building_materials": "magaziny-stroimaterialov", "auto_service": "car-services",
                    "car_rental": "rent-car", "retail": "shops", "food_production": "bakery",
                    "entertainment": "fun-and-games", "furniture": "furniture-stores"}
    # where a city's own slug differs from the common one (read from the city pages)
    CITY_CATEGORY = {"kutaisi": {"hotel": "oteli", "beauty": "salony-krasoty",
                                 "entertainment": "entertainment-centers-and-parks"},
                     "tbilisi": {"dental": "dentistry-tbilisi", "beauty": "salony-krasoty"}}
    SITE_CATEGORIES = {
        "hotels": "სასტუმროები", "hostels": "ჰოსტელები", "guest-houses": "სასტუმრო სახლები და კოტეჯები",
        "restaurants": "რესტორნები", "georgian-restaurants": "ქართული რესტორნები",
        "cafe": "კაფეები და სასადილოები", "bars": "ბარები", "travel-companies": "ტურისტული კომპანიები",
        "medical-centers": "სამედიცინო ცენტრები და კლინიკები", "hospitals": "საავადმყოფოები",
        "dentistry": "სტომატოლოგია", "pharmacy": "აფთიაქები", "beauty-salons": "სილამაზის სალონები",
        "sportivnyye-kompleksy": "ფიტნეს კლუბები, სპორტული კომპლექსები და სპორტული დარბაზები",
        "construction-companies": "სამშენებლო კომპანიები", "real-estate-agency": "უძრავი ქონების სააგენტო",
        "developerskie-kompanii": "დეველოპერული კომპანიები",
        "magaziny-stroimaterialov": "სამშენებლო მასალების მაღაზიები", "car-services": "ავტომობილების მომსახურება",
        "rent-car": "მანქანის დაქირავება",
        "shops": "სასურსათო მაღაზიები, სუპერმარკეტები და ჰიპერმარკეტები", "malls": "სავაჭრო ცენტრები",
        "bakery": "თონეები", "pastry-shops": "საკონდიტრო მაღაზიები", "wine-shops": "ღვინისა და ალკოჰოლის მაღაზიები",
        "fun-and-games": "გასართობი ცენტრები და პარკები", "night-clubs": "ღამის კლუბები",
        "furniture-stores": "ავეჯის და დეკორაციის მაღაზიები"}
    # every canonical city has its own page under the same slug except Zestaponi (region pages, 2026-12-16)
    CITY_MAP = {slug: {"zestaponi": "zestafoni"}.get(slug, slug) for slug in CITIES}
    SITE_CITIES = {"ხულო": "khulo", "ქედა": "keda", "შუახევი": "shuakhevi", "ხელვაჩაური": "khelvachauri",
                   "კვარიათი": "kvariati", "მახინჯაური": "makhinjauri", "სარფი": "sarpi", "ურეკი": "ureki",
                   "ლანჩხუთი": "lanchkhuti", "წყალტუბო": "tskaltubo", "ჭიათურა": "chiatura", "ყვარელი": "kvareli",
                   "ლაგოდეხი": "lagodekhi", "გურჯაანი": "gurjaani", "წინანდალი": "tsinandali", "ანაკლია": "anaklia",
                   "უშგული": "ushguli", "ახალქალაქი": "akhalkalaki", "კასპი": "kaspi", "ქარელი": "kareli",
                   "დუშეთი": "dusheti", "ბოლნისი": "bolnisi", "გარდაბანი": "gardabani"}

    def __init__(self, rate_limit: float = 1.3):
        super().__init__(rate_limit=rate_limit)
        self._city_cats = {}

    def categories(self, city: str = "") -> dict:
        """The category cards of one city page (one request): {"items": [{"id": slug, "name"}]}."""
        cslug, _, _ = self._pick_city(city)
        if cslug is None:
            return self._err("madloba.info: categories are listed per city - pass a city it covers", "bad_input")
        url = f"{self.BASE}/ka/{cslug}/"
        page, err = self._get(url)
        if err:
            return err
        names = {}
        for slug, inner in re.findall(r'<a[^>]*href="/ka/' + re.escape(cslug) + r'/([a-z0-9-]+)/"[^>]*class="card[^"]*"'
                                      r'[^>]*>(.*?)</a>', page, re.S):
            m = re.search(r'card__title[^>]*>(.*?)</h3>', inner, re.S)
            if m and _text(m.group(1)):
                names.setdefault(slug, _text(m.group(1)))
        if not names:
            return self._layout("no category card on the city page", url)
        self._city_cats[cslug] = names
        return {"items": [{"id": k, "name": v} for k, v in names.items()], "total": len(names),
                "source": self.KEY, "source_url": url, "city": cslug}

    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        p = self._page(page)
        if p is None:
            return self._err("page must be an integer >= 1", "bad_input")
        if p > 1:
            return self._na("madloba.info: robots.txt disallows ?page= - only page 1 of a listing is read")
        if not str(category or "").strip():
            if str(query or "").strip():
                return self._na("madloba.info: robots.txt disallows /search/ and ?q= - no free-text search; "
                                "pass a category and a city")
            return self._err("madloba.info needs a category and a city", "bad_input")
        if not str(city or "").strip():
            return self._na("madloba.info lists organizations per city - pass a city")
        cslug, cname, canon_city = self._pick_city(city)
        if cslug is None:
            return self._na(f"madloba.info: no city page known for {str(city)[:40]!r}")

        def live():
            if cslug not in self._city_cats:
                res = self.categories(city)
                if "error" in res:
                    return None, res
            return self._city_cats[cslug], None

        slug, name, err = self._pick_category(category, live)
        if err:
            if err.get("error_code") == "not_found":
                return self._na(f"madloba.info has no city page /ka/{cslug}/ (HTTP 404)")
            return err
        if slug is None:
            return self._no_category(category)
        canon = next((k for k, v in self.CATEGORY_MAP.items() if v == slug), "")
        slug = self.CITY_CATEGORY.get(canon_city, {}).get(canon, slug)      # the city's own slug where it differs
        not_applied = ["query"] if str(query or "").strip() else []
        url = f"{self.BASE}/ka/{cslug}/{slug}/"
        html, err = self._get(url)
        if err and err.get("error_code") == "not_found" and name:
            # this city may file the category under another slug: look its name up on the city page, once
            names, lerr = live()
            alt = next((k for k, v in (names or {}).items() if v.lower() == name.lower()), None)
            if lerr or not alt or alt == slug:
                err = self._na(f"madloba.info has no listing /ka/{cslug}/{slug}/ (HTTP 404): category slugs "
                               "differ per city - categories(city) lists this city's own")
            else:
                slug, url = alt, f"{self.BASE}/ka/{cslug}/{alt}/"
                html, err = self._get(url)
        if err:
            if err.get("error_code") == "not_found":
                return self._na(f"madloba.info has no listing /ka/{cslug}/{slug}/ (HTTP 404): category slugs "
                                "differ per city - categories(city) lists this city's own")
            return err
        applied = {"category": f"{name} ({slug})" if name else slug, "city": cname}
        m = re.search(r"organization-filters__count[^>]*>[^<\d]*(\d[\d\s]*)/", html)
        if not m:
            return self._layout("the result count was not found", url)
        total = int(re.sub(r"\D", "", m.group(1)))
        items = []
        for oid, art in re.findall(r'<article id="organization-(\d+)">(.*?)</article>', html, re.S):
            h = re.search(r'<a[^>]*class="organization-item[^"]*"[^>]*href="/ka/([^"?#]+?)/?"', art) or \
                re.search(r'<a[^>]*href="/ka/([^"?#]+?)/?"[^>]*class="organization-item', art)
            t = re.search(r'organization-item__title[^>]*>(.*?)</h3>', art, re.S)
            if not h or not t:
                continue
            a = re.search(r'organization-item__address[^>]*>(.*?)</address>', art, re.S)
            ph = re.search(r'organization-item__phones[^>]*>(.*?)</p>', art, re.S)
            d = re.search(r'organization-item__description[^>]*>(.*?)</div>', art, re.S)
            items.append(record(self.KEY, f"{self.BASE}/ka/{h.group(1)}/", _text(t.group(1)), city=cname,
                                address=_text(a.group(1)) if a else "",
                                phones=re.findall(r"\+?\d[\d ()\-]{6,}\d", _text(ph.group(1))) if ph else [],
                                description=_text(d.group(1)) if d else "",
                                categories=[name] if name else [], source_id=h.group(1)))
        if total and not items:
            return self._layout(f"the page states {total} organizations but no card was parsed", url)
        note = ("only page 1 can be read (robots.txt disallows ?page=); website and socials are on the detail "
                "page: company(source_id)")
        if not total:
            note = "this madloba.info page lists no organization (it may be a group page of sub-categories)"
        return self._result(items, total, 1, total > len(items), url, applied, not_applied, note)

    def _category_from_detail(self, page: str, cslug: str, catslug: str) -> str:
        """The category label of /ka/<city>/<category>/ from a detail page's breadcrumbs - JSON-LD
        BreadcrumbList or the page's <nav class="breadcrumbs"> - or ""."""
        cat_rx = re.compile(r"(?:https?://[^/]+)?/ka/" + re.escape(cslug) + r"/([a-z0-9-]+)/?$")
        for b in jsonld_blocks(page):
            if "BreadcrumbList" not in _as_list(b.get("@type")):
                continue
            for e in _as_list(b.get("itemListElement")):
                if not isinstance(e, dict):
                    continue
                item = e.get("item")
                if isinstance(item, dict):
                    item = item.get("@id") or item.get("url") or ""
                m = cat_rx.match(str(item or ""))
                if m and m.group(1) == catslug and _text(e.get("name")):
                    return _text(e.get("name"))
        nav = re.search(r'<nav[^>]*class="[^"]*breadcrumbs[^"]*"[^>]*>.*?</nav>', page, re.S)
        scope = nav.group(0) if nav else page
        for href, inner in re.findall(r'<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', scope, re.S):
            m = cat_rx.match(href)
            if m and m.group(1) == catslug:
                label = _text(inner)
                if label:
                    return label
        return ""

    def company(self, source_id: str) -> dict:
        path = str(source_id or "").strip().strip("/")
        if not re.fullmatch(r"[a-z0-9-]+/[a-z0-9-]+/[A-Za-z0-9%_.\-]+", path):
            return self._err('madloba source_id is "<city>/<category>/<slug>" (from /ka/<city>/<category>/<slug>/)',
                             "bad_input")
        url = f"{self.BASE}/ka/{path}/"
        page, stop = self._detail(url)
        if stop:
            return stop
        b = _local_business(page)
        if not b:
            return self._layout("the organization page carries no LocalBusiness JSON-LD", url)
        addr = b.get("address") if isinstance(b.get("address"), dict) else {}
        geo = b.get("geo") if isinstance(b.get("geo"), dict) else {}
        phones = [str(x) for x in _as_list(b.get("telephone"))] + [
            str(c.get("telephone") or "") for c in _as_list(b.get("contactPoint")) if isinstance(c, dict)]
        same = [str(x) for x in _as_list(b.get("sameAs"))]
        cslug, catslug = path.split("/", 1)[0], path.split("/")[1]
        canon = next((k for k, v in self.CITY_MAP.items() if v == cslug), "")
        city = CITIES[canon]["names"][0] if canon else next((k for k, v in self.SITE_CITIES.items() if v == cslug), "")
        cat = self._category_from_detail(page, cslug, catslug)
        if not cat:
            cat = (self._city_cats.get(cslug) or {}).get(catslug, "")
        if not cat:
            canonical = next((k for k, v in self.CITY_CATEGORY.get(cslug, {}).items() if v == catslug), "")
            mapped = self.CATEGORY_MAP.get(canonical, "")
            cat = self.SITE_CATEGORIES.get(mapped, "") or self.SITE_CATEGORIES.get(canonical, "")
        if not cat:
            cat = self.SITE_CATEGORIES.get(catslug, "")
        rec = record(self.KEY, url, _text(b.get("name")), city=city, address=_text(addr.get("streetAddress")),
                     categories=[cat] if cat else [], phones=phones, emails=[str(x) for x in _as_list(b.get("email"))], website=_own_site(same),
                     socials=same, description=_text(b.get("description")),
                     lat=_num(geo.get("latitude")), lon=_num(geo.get("longitude")), source_id=path)
        return {"found": True, **rec}


SOURCES = [YellSource, BiznesebiSource, City24Source, MadlobaSource]


# ── live test (real internet: 2 requests per host, paced) ───────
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
        t0 = time.monotonic()
        r = src.search(category="hotel", city="batumi")
        ms = int((time.monotonic() - t0) * 1000)
        if "error" in r or r.get("not_applicable") or not r.get("items"):
            ok2, status = False, r.get("error_code") or ("not_applicable: " + str(r.get("reason")) if
                                                         r.get("not_applicable") else "no records")
            print(f"CHECK {src.KEY} search: FAIL {status} {r.get('error') or ''} ms={ms}".rstrip())
        else:
            ok2, first = True, r["items"][0]
            print(f"CHECK {src.KEY} search: OK records={len(r['items'])} total={r.get('total')} "
                  f"has_more={r.get('has_more')} applied={r.get('applied')} | {first['name']} | "
                  f"{first['phones']} | {first['website']} | {first['source_url']} ms={ms}")
        failed += (not ok) + (not ok2)
    print(f"\n{'ALL CHECKS PASSED' if not failed else str(failed) + ' CHECK(S) FAILED'}")
    sys.exit(1 if failed else 0)
