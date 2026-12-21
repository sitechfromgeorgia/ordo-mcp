#!/usr/bin/env python3
"""
business_extra_dirs_api.py — additional Georgian regional & national business directories
=========================================================================================
Zero dependencies (stdlib only). Four ``business_common.BusinessSource`` adapters (one class =
one host, honest ``business_common.UA``, >= 1.3 s/host pacing, structured errors, strict
``robots.txt`` compliance):

  * InfoAjaraSource  infoajara.com — Adjara Tourism Products Development Agency public REST JSON
                     API (/api/v1/information-base/{hotels,restaurants,agencies,entertainments,
                     transports}): name, phones/mobile, email, website, manager, address, coords,
                     municipality. Region-bound: Adjara only.
  * PhonebookSource  phonebook.ge — national B2B directory by NACE category x city/municipality
                     (HTML listing + LocalBusiness JSON-LD detail with 9-digit taxID).
  * KompasSource     kompas.ge — national business portal (Astro SSR category x city listings +
                     LocalBusiness JSON-LD detail pages).
  * IbnSource        ibn.ge — curated Georgian companies catalogue across 45 categories (HTML
                     cards with name, website and description).

Checked live 2026-12-16 with ``business_common.UA``.
"""

import html as _html
import json
import re
import sys
import time
import urllib.parse

from business_common import (CATEGORIES, CITIES, BusinessSource, jsonld_blocks, norm_city, norm_email,
                             norm_website, record, resolve_category)

CHECKED = "2026-12-16"
_PERSONAL_NO = re.compile(r"(?<![\d+])\d{11}(?!\d)")


def _text(frag) -> str:
    s = re.sub(r"<(script|style|svg)\b.*?</\1>|<!--.*?-->", " ", str(frag or ""), flags=re.S | re.I)
    s = _html.unescape(re.sub(r"<[^>]+>", " ", s))
    return " ".join(s.replace("\xa0", " ").split())


def _attr(v) -> str:
    return _html.unescape(str(v or "")).strip()


def _num(v):
    try:
        f = float(str(v).strip(" \t\r\n,;"))
        return round(f, 6) if f else None
    except (TypeError, ValueError):
        return None


def _as_list(v) -> list:
    if v is None or v == "":
        return []
    return list(v) if isinstance(v, (list, tuple)) else [v]


def _own_site(links) -> str:
    return next((str(x) for x in links if norm_website(x)), "")


_SITE_RE = re.compile(r"^(?:https?://)?[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::\d{1,5})?(?:/[^\s]*)?$")


def _site_url(value) -> str:
    """One clean company website URL from a source field, else "". Rejects e-mails, prose,
    multi-URL strings (comma / whitespace) and social / aggregator links (norm_website -> "")."""
    s = str(value or "").strip()
    if not s or len(s) > 300 or "@" in s or any(ch in s for ch in " \t\r\n,;\"'<>()"):
        return ""
    if not _SITE_RE.match(s):
        return ""
    try:
        host = urllib.parse.urlsplit(s if "://" in s else "https://" + s).hostname or ""
    except ValueError:
        return ""
    if "." not in host or host.startswith(".") or host.endswith(".") or ".." in host:
        return ""
    return norm_website(s)


class _ExtraDir(BusinessSource):
    BASE = ""
    PAGE_SIZE = 25

    @staticmethod
    def _page_no(page):
        if isinstance(page, bool):
            return None
        try:
            p = int(page)
        except (TypeError, ValueError):
            return None
        return p if p >= 1 else None

    def _result(self, items, *, total, page, has_more, url, applied=None, not_applied=(), note="") -> dict:
        a = {"category": "", "city": "", "query": ""}
        a.update(applied or {})
        return {"items": items, "total": total, "page": page, "has_more": has_more, "source": self.KEY,
                "source_url": url, "applied": a, "not_applied": [x for x in not_applied if x], "note": note}

    def _rec(self, source_url, name, **kw) -> dict:
        rec = record(self.KEY, source_url, name, **kw)
        for k in ("name", "legal_name", "address", "description", "director"):
            if rec.get(k) and _PERSONAL_NO.search(rec[k]):
                rec[k] = _PERSONAL_NO.sub("[number withheld]", rec[k])
        return rec

    def _layout(self, what: str, url: str) -> dict:
        return self._err(f"{self.HOST}: {what} - the page layout seems to have changed", "layout_changed", url=url)


# ══════════════════════════════════════════════════════════════
# infoajara.com (Adjara Tourism Products Development Agency)
# ══════════════════════════════════════════════════════════════
class InfoAjaraSource(_ExtraDir):
    """infoajara.com — official Adjara tourism information base (public REST JSON API)."""

    KEY = "infoajara"
    HOST = "infoajara.com"
    LABEL = "InfoAjara — Adjara Tourism Information Base (official JSON API)"
    TIER = 1
    DEFAULT = True
    ACCESS = "json_api"
    COVERAGE = ("Adjara only: ~2,439 official tourism/HoReCa businesses across 13 municipalities "
                "(1,024 hotels, 716 restaurants, 368 transports, 243 entertainments, 88 travel agencies on "
                + CHECKED + ")")
    GIVES = ("name", "categories", "city", "region", "address", "phones", "emails", "website",
             "director", "description", "lat", "lon")
    FILTERS = ("category", "city", "query")
    LIMITS = (f"robots.txt ({CHECKED}): 'User-agent: * / Disallow:' - fully open. Covers Adjara only "
              "(13 municipalities: Batumi, Kobuleti, Gonio, Kvariati, Sarpi, Chakvi, Khelvachauri, Keda, "
              "Shuakhevi, Khulo, Goderdzi, Gomarduli, Chirukhi). 5 business endpoints (hotels, restaurants, "
              "agencies, entertainments, transports); 25 rows per page; no 9-digit ID codes.")
    REGIONS = ("adjara",)
    HEALTH_QUERY = {"category": "hotel", "city": "batumi"}
    BASE = "https://infoajara.com"
    PAGE_SIZE = 25

    CATEGORY_MAP = {
        "hotel": "hotels",
        "restaurant": "restaurants",
        "cafe_bar": "restaurants",
        "travel_agency": "agencies",
        "entertainment": "entertainments",
        "logistics": "transports",
        "car_rental": "transports",
    }
    ENDPOINT_LABELS = {
        "hotels": "განთავსება",
        "restaurants": "კვება",
        "agencies": "ტურისტული სააგენტოები",
        "entertainments": "გართობა",
        "transports": "ტრანსპორტი",
    }
    # live /api/v1/information-base/lookups/municipalities (2026-12-16)
    MUNICIPALITIES = {
        1: ("ბათუმი", "batumi", "Батуми"), 2: ("გონიო", "gonio", "Гонио"),
        3: ("კვარიათი", "kvariati", "Квариати"), 4: ("სარფი", "sarpi", "Сарпи"),
        5: ("ქობულეთი", "kobuleti", "Кобулети"), 7: ("ხელვაჩაური", "khelvachauri", "Хелвачаури"),
        8: ("ქედა", "keda", "Кеда"), 9: ("შუახევი", "shuakhevi", "Шуахеви"),
        10: ("ხულო", "khulo", "Хуло"), 11: ("ჩაქვი", "chakvi", "Чакви"),
        15: ("გოდერძი", "goderdzi", "Годердзи"), 16: ("გომარდული", "gomarduli", "Гомардули"),
        17: ("ჩირუხი", "chirukhi", "Чирухи"),
    }

    def _muni(self, city: str):
        t = " ".join(str(city or "").lower().split())
        slug = norm_city(t)
        if slug and CITIES[slug]["region"] != "adjara":
            return None, "", f"infoajara.com covers Adjara only; '{city}' is in '{CITIES[slug]['region']}'"
        names = {n.lower() for n in CITIES[slug]["names"]} if slug else set()
        for mid, names_tuple in self.MUNICIPALITIES.items():
            ka = names_tuple[0]
            if ka in names or t in {n.lower() for n in names_tuple}:
                return mid, ka, None
        return None, "", f"infoajara.com has no Adjara municipality '{city}'"

    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        p = self._page_no(page)
        if p is None:
            return self._err("page must be an integer >= 1", "bad_input")
        cat_raw = " ".join(str(category or "").strip().lower().split())
        q = " ".join(str(query or "").split())
        if cat_raw:
            slug = resolve_category(cat_raw)
            ep = self.CATEGORY_MAP.get(slug) or (cat_raw if cat_raw in self.ENDPOINT_LABELS else "")
            if not ep:
                return self._na(f"infoajara.com covers hotels, restaurants, travel agencies, entertainments and "
                                f"transports only (not '{category}')")
            endpoints = [ep]
        elif q:
            endpoints = list(self.ENDPOINT_LABELS)      # a name-only search asks every endpoint
        else:
            return self._err("infoajara.com needs a category or a query", "bad_input")

        params = [("perPage", self.PAGE_SIZE), ("page", p)]
        applied = {"category": endpoints[0] if len(endpoints) == 1 else "all"}
        if str(city or "").strip():
            mid, mname, reason = self._muni(city)
            if reason:
                return self._na(reason)
            params.append(("municipality_id[]", mid))
            applied["city"] = mname
        if q:
            params.append(("search", q[:200]))
            applied["query"] = q

        urls, items, totals, has_more = [], [], [], False
        for ep in endpoints:
            url = f"{self.BASE}/api/v1/information-base/{ep}?" + urllib.parse.urlencode(params)
            urls.append(url)
            raw, err = self._get(url, headers={"Accept": "application/json"})
            if err:
                return err
            try:
                payload = json.loads(raw)
            except ValueError:
                return self._layout("API did not return JSON", url)
            if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                return self._layout("JSON has no 'data' array", url)
            totals.append(payload.get("total") if isinstance(payload.get("total"), int) else None)
            last_page = payload.get("last_page") or 1
            has_more = has_more or p < last_page
            for row in payload["data"]:
                if not isinstance(row, dict):
                    continue
                name = _text(row.get("name_ka") or row.get("name_en") or row.get("name_ru"))
                if not name:
                    continue
                muni = row.get("municipality") if isinstance(row.get("municipality"), dict) else {}
                street = row.get("street") if isinstance(row.get("street"), dict) else {}
                village = row.get("village") if isinstance(row.get("village"), dict) else {}
                cat_obj = row.get("category") if isinstance(row.get("category"), dict) else {}
                city_name = _text(muni.get("name_ka") or muni.get("name_en"))
                addr_parts = [_text(village.get("name_ka")), _text(street.get("name_ka")),
                              str(row.get("address_number") or "").strip()]
                address = ", ".join(x for x in addr_parts if x)
                phones = [str(row.get(k)) for k in ("phone", "mobile") if row.get(k)]
                raw_sites = [str(row.get(k) or "").strip() for k in ("website", "website_link") if row.get(k)]
                site_val = next((_site_url(x) for x in raw_sites if _site_url(x)), "")
                emails = [str(row.get("email"))] if row.get("email") else []
                for x in raw_sites:                    # an e-mail published in the website field
                    e = norm_email(x)
                    if e and e not in emails:
                        emails.append(e)
                cats = [c for c in (_text(cat_obj.get("name_ka")), self.ENDPOINT_LABELS.get(ep, "")) if c]
                cats = list(dict.fromkeys(cats))
                desc = _text(row.get("text_ka") or row.get("text_en") or row.get("additional_info"))
                rid = row.get("id")
                items.append(self._rec(
                    f"{self.BASE}/information-base/{ep}#id-{rid}" if rid else f"{self.BASE}/information-base/{ep}",
                    name, categories=cats, city=city_name, region="adjara", address=address,
                    phones=phones, emails=emails, website=site_val, socials=raw_sites,
                    director=_text(row.get("manager")), description=desc,
                    lat=_num(row.get("lat")), lon=_num(row.get("long")),
                    source_id=f"{ep}/{rid}" if rid is not None else "",
                ))
        total = sum(totals) if totals and all(isinstance(t, int) for t in totals) else None
        out = self._result(items, total=total, page=p, has_more=has_more, url=urls[0], applied=applied,
                           note="Official Adjara Tourism Products Development Agency information base (infoajara.com).")
        if len(urls) > 1:
            out["source_urls"] = urls
        return out


# ══════════════════════════════════════════════════════════════
# phonebook.ge
# ══════════════════════════════════════════════════════════════
class PhonebookSource(_ExtraDir):
    """phonebook.ge — Georgian B2B directory organised by NACE category and municipality."""

    KEY = "phonebook"
    HOST = "phonebook.ge"
    LABEL = "Phonebook.ge (Georgian B2B directory)"
    TIER = 1
    DEFAULT = True
    ACCESS = "html+jsonld"
    COVERAGE = "nationwide Georgian B2B directory by NACE category across 83 municipalities/districts, with 9-digit ID codes"
    GIVES = ("name", "legal_name", "id_code", "categories", "city", "address", "phones", "emails",
             "website", "socials", "description", "lat", "lon")
    FILTERS = ("category", "city")
    LIMITS = (f"robots.txt ({CHECKED}): /search, /admin, /manage/, /request, /account, /checkout/, /export and "
              "/payments/ are disallowed and never requested — category/city listings and company pages only "
              "(no free-text search). Tbilisi is split into 12 districts on the site, so Tbilisi queries use the "
              "national category listing with city marked not_applied. 30 companies per page.")
    REGIONS = ()
    HEALTH_QUERY = {"category": "hotel", "city": "batumi"}
    BASE = "https://phonebook.ge"
    PAGE_SIZE = 30

    # Live /category/<slug> slugs verified 2026-12-16
    CATEGORY_MAP = {
        "hotel": "sastumroebi-da-gantavsebis-msgavsi-sashualebebi-restornebit-55101",
        "restaurant": "restornebi-da-sakvebit-mobiluri-momsakhurebis-sakmianobebi-56100",
        "cafe_bar": "sasmelebit-momsakhurebis-sakmianobebi-56300",
        "clinic": "zogadi-sameditsino-praktikis-sakmianobebi-86210",
        "beauty": "saparikmakheroebis-da-skhva-silamazis-salonebis-momsakhureba-96020",
        "construction": "satskhovrebeli-da-arasatskhovrebeli-shenobebis-mshenebloba-41200",
        "real_estate": "udzravi-konebis-saagentoebi-68310",
        "building_materials": "sabitumo-vachroba-samsheneblo-masalebit-46732",
        "auto_service": "avtomobilebis-teknikuri-momsakhureba-da-remonti-45200",
        "car_rental": "avtomobilebis-da-msubuki-avtosatransporto-sashualebebis-77110",
        "logistics": "gadazidvis-momsakhureba-49420",
        "retail": "satsalo-vachroba-araspetsializebul-maghaziebshi-upiratesad-47110",
        "food_production": "arakhangrdzlivi-shenakhvis-sakonditro-natsarmis-tsarmoeba-10712",
        "agriculture": "bostneulis-da-baghcheulis-dzirkhvenebis-da-tuberebis-moqvana-01130",
        "it": "kompiuteruli-daprogramebis-sakmianobebi-62010",
        "marketing": "sareklamo-saagentoebis-sakmianoba-73110",
        "legal": "iuridiuli-sakmianobebi-6910",
        "finance": "komertsiuli-bankebis-sakmianoba-64191",
        "education": "adreuli-da-skolamdeli-ganatleba-85100",
        "entertainment": "gartobis-da-dasvenebis-skhva-sakmianobebi-93290",
        "furniture": "avejis-tsarmoeba-datsesebulebebis-da-maghaziebisatvis-31010",
        "cleaning_services": "shenobebis-saerto-dasuptaveba-81210",
        "security": "usaprtkhoebis-datsvis-kerdzo-samsakhurebis-sakmianobebi-80100",
    }
    # Live /city/<slug> slugs verified 2026-12-16 (Tbilisi has 12 separate district slugs, handled via national list)
    CITY_MAP = {
        "batumi": "batumi", "kutaisi": "kutaisi", "rustavi": "rustavi", "poti": "poti",
        "zugdidi": "zugdidis-munitsipaliteti", "gori": "goris-munitsipaliteti",
        "telavi": "telavis-munitsipaliteti", "kobuleti": "kobuletis-munitsipaliteti",
        "borjomi": "borjomis-munitsipaliteti", "akhaltsikhe": "akhaltsikhis-munitsipaliteti",
        "mtskheta": "mtskhetis-munitsipaliteti", "ozurgeti": "ozurgetis-munitsipaliteti",
        "samtredia": "samtrediis-munitsipaliteti", "zestaponi": "zestaponis-munitsipaliteti",
        "khashuri": "khashuris-munitsipaliteti", "senaki": "senakis-munitsipaliteti",
        "marneuli": "marneulis-munitsipaliteti", "sighnaghi": "sighnaghis-munitsipaliteti",
        "mestia": "mestiis-munitsipaliteti",
    }

    TBILISI_DISTRICTS = ("chughuretis-raioni", "didubis-raioni", "dzveli-tbilisis-raioni", "gldanis-raioni",
                         "isnis-raioni", "krtsanisis-raioni", "mtatsmindis-raioni", "nadzaladevis-raioni",
                         "saburtalos-raioni", "samgoris-raioni", "vakis-raioni")

    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        p = self._page_no(page)
        if p is None:
            return self._err("page must be an integer >= 1", "bad_input")
        cat_raw = " ".join(str(category or "").strip().lower().split())
        if not cat_raw:
            if str(query or "").strip():
                return self._na("phonebook.ge: /search is disallowed by robots.txt — pass a category")
            return self._err("phonebook.ge needs a category", "bad_input")
        slug = resolve_category(cat_raw)
        cat_slug = self.CATEGORY_MAP.get(slug) or (cat_raw if re.fullmatch(r"[a-z0-9-]+-\d{4,5}", cat_raw) else "")
        if not cat_slug:
            return self._na(f"phonebook.ge has no mapped NACE category for '{category}'")

        applied = {"category": cat_slug}
        not_applied = ["query"] if str(query or "").strip() else []
        cslug = norm_city(city)
        pb_city = self.CITY_MAP.get(cslug, "")
        if str(city or "").strip():
            if pb_city:
                applied["city"] = CITIES[cslug]["names"][0]
            else:
                not_applied.append("city")
        path = f"/city/{pb_city}/{cat_slug}" if pb_city else f"/category/{cat_slug}"
        url = self.BASE + path + (f"?page={p}" if p > 1 else "")
        html, err = self._get(url)
        if err:
            if err.get("error_code") == "not_found":
                return self._result([], total=0, page=p, has_more=False, url=url, applied=applied,
                                    not_applied=not_applied, note="no company listed for this category/city")
            return err

        items = []
        for open_tag, art in re.findall(r'(<article\b[^>]*>)(.*?)</article>', html, re.S):
            if not re.search(r'class="co[^"]*"', open_tag):
                continue
            m = re.search(r'href="(?:https://phonebook\.ge)?/company/([^"?#]+)"[^>]*>(.*?)</a>', art, re.S)
            if not m:
                continue
            comp_slug, name = m.group(1), _text(m.group(2))
            if not name:
                continue
            idm = re.search(r"-(\d{9})$", comp_slug)
            id_code = idm.group(1) if idm else ""
            cat_m = re.search(r'href="(?:https://phonebook\.ge)?/category/[^"]+"[^>]*>(.*?)</a>', art, re.S)
            city_m = re.search(r'href="(?:https://phonebook\.ge)?/city/([^"/]+)"[^>]*>(.*?)</a>', art, re.S)
            city_name = _text(city_m.group(2)) if city_m else ""
            if city_m and city_m.group(1) in self.TBILISI_DISTRICTS:
                city_name = CITIES["tbilisi"]["names"][0]
            addr_m = re.search(r'<div class="addr"[^>]*>(.*?)</div>', art, re.S)
            phones = [_attr(x) for x in re.findall(r'href="tel:([^"]+)"', art)]
            site = ""
            site_m = re.search(r'<a[^>]*class="btn sm"[^>]*href="(https?://[^"]+)"', art, re.I)
            if site_m:
                site = norm_website(_attr(site_m.group(1)))
            if not site:
                dc = re.search(r'data-company="([^"]*)"', art)
                if dc:
                    try:
                        card = json.loads(_attr(dc.group(1)))
                    except ValueError:
                        card = None
                    if isinstance(card, dict):
                        site = norm_website(str(card.get("website") or ""))
            items.append(self._rec(
                f"{self.BASE}/company/{comp_slug}", name, id_code=id_code,
                categories=[_text(cat_m.group(1))] if cat_m else [],
                city=city_name,
                address=_text(addr_m.group(1)) if addr_m else "",
                phones=phones, website=site, source_id=comp_slug,
            ))
        tm = re.search(r"(\d[\d\s,]*)\s*კომპანია", html)
        total = int(re.sub(r"\D", "", tm.group(1))) if tm else (len(items) if items else None)
        if not items and total is None and "კომპანია ვერ" not in html and "ვერ მოიძებნა" not in html:
            return self._layout("no company cards or counter found", url)
        has_more = (f"?page={p + 1}" in html) or (isinstance(total, int) and p * self.PAGE_SIZE < total)
        note = ("Listing cards carry 9-digit ID code, phone, address and website; "
                "call company(source_id) for e-mail and socials.")
        return self._result(items, total=total or 0, page=p, has_more=has_more, url=url, applied=applied,
                            not_applied=not_applied, note=note)

    def company(self, source_id: str) -> dict:
        sid = str(source_id or "").strip().strip("/")
        if not re.fullmatch(r"[a-z0-9][a-z0-9\-]{1,180}", sid):
            return self._err("phonebook source_id is the company slug of /company/<slug>", "bad_input")
        url = f"{self.BASE}/company/{sid}"
        page, err = self._get(url)
        if err:
            if err.get("error_code") == "not_found":
                return {"found": False, "source": self.KEY, "source_id": sid, "source_url": url}
            return err
        lb = next((b for b in jsonld_blocks(page) if "LocalBusiness" in _as_list(b.get("@type"))
                   or "Organization" in _as_list(b.get("@type"))), None)
        if not lb or not lb.get("name"):
            return self._layout("company page carries no LocalBusiness JSON-LD", url)
        addr = lb.get("address") if isinstance(lb.get("address"), dict) else {}
        geo = lb.get("geo") if isinstance(lb.get("geo"), dict) else {}
        same = [str(x) for x in _as_list(lb.get("sameAs")) if isinstance(x, str)]
        site = _own_site(same)
        loc = _text(addr.get("addressLocality"))
        reg = _text(addr.get("addressRegion"))
        if reg == CITIES["tbilisi"]["names"][0] or (loc and loc.endswith("რაიონი")):
            city = CITIES["tbilisi"]["names"][0]
        else:
            city = loc or reg
        rec = self._rec(
            url, _text(lb.get("name")), legal_name=_text(lb.get("legalName")),
            id_code=str(lb.get("taxID") or ""), city=city, address=_text(addr.get("streetAddress")),
            phones=[str(x) for x in _as_list(lb.get("telephone"))],
            emails=[str(x) for x in _as_list(lb.get("email"))],
            website=site, socials=[s for s in same if s != site],
            description=_text(lb.get("description")),
            lat=_num(geo.get("latitude")), lon=_num(geo.get("longitude")), source_id=sid,
        )
        return {"found": True, **rec}


# ══════════════════════════════════════════════════════════════
# kompas.ge
# ══════════════════════════════════════════════════════════════
class KompasSource(_ExtraDir):
    """kompas.ge — Georgian business portal (SSR city x category listings + JSON-LD detail pages)."""

    KEY = "kompas"
    HOST = "kompas.ge"
    LABEL = "Kompas.ge (Georgian business portal)"
    TIER = 1
    DEFAULT = True
    ACCESS = "html+jsonld"
    COVERAGE = ("nationwide Georgian business directory across 18 cities (Tbilisi, Batumi, Kutaisi, Kobuleti, "
                "Telavi, Gudauri, Borjomi, Bakuriani, Gori, Akhaltsikhe, Rustavi, Zugdidi, Mtskheta, Sighnaghi, "
                "Mestia, Samtredia, Poti, Kazbegi)")
    GIVES = ("name", "categories", "city", "address", "phones", "emails", "website", "socials",
             "description", "lat", "lon")
    FILTERS = ("category", "city")
    LIMITS = (f"robots.txt ({CHECKED}): 'User-agent: * / Allow: /'; /search, /api/, /admin, /trap-data-export/ "
              "and /company/*/edit are disallowed and never requested — category/city listings and company "
              "pages only (page 1, no free-text search). No 9-digit ID codes.")
    REGIONS = ()
    HEALTH_QUERY = {"category": "hotel", "city": "batumi"}
    BASE = "https://kompas.ge"
    PAGE_SIZE = 34

    CATEGORY_MAP = {
        "hotel": "hotel", "restaurant": "restaurant", "cafe_bar": "restaurant",
        "clinic": "medical", "dental": "medical", "pharmacy": "medical",
        "beauty": "beauty", "fitness": "sport", "construction": "realestate",
        "real_estate": "realestate", "auto_service": "auto", "logistics": "transport",
        "retail": "shop", "finance": "finance", "education": "education",
        "entertainment": "entertainment", "cleaning_services": "service",
    }
    CITY_MAP = {
        "tbilisi": "tbilisi", "batumi": "batumi", "kutaisi": "kutaisi", "kobuleti": "kobuleti",
        "telavi": "telavi", "gudauri": "gudauri", "borjomi": "borjomi", "bakuriani": "bakuriani",
        "gori": "gori", "akhaltsikhe": "akhaltsikhe", "rustavi": "rustavi", "zugdidi": "zugdidi",
        "mtskheta": "mtskheta", "sighnaghi": "sighnaghi", "mestia": "mestia",
        "samtredia": "samtredia", "poti": "poti", "stepantsminda": "kazbegi",
    }

    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        p = self._page_no(page)
        if p is None:
            return self._err("page must be an integer >= 1", "bad_input")
        if p > 1:
            return self._na("kompas.ge catalog pages serve page 1 statically; page > 1 is not supported")
        cat_raw = " ".join(str(category or "").strip().lower().split())
        if not cat_raw:
            if str(query or "").strip():
                return self._na("kompas.ge: /search is disallowed by robots.txt — pass a category")
            return self._err("kompas.ge needs a category", "bad_input")
        slug = resolve_category(cat_raw)
        kcat = self.CATEGORY_MAP.get(slug) or (cat_raw if cat_raw in self.CATEGORY_MAP.values() else "")
        if not kcat:
            return self._na(f"kompas.ge has no catalog category for '{category}'")

        applied = {"category": kcat}
        not_applied = ["query"] if str(query or "").strip() else []
        cslug = norm_city(city)
        kcity = self.CITY_MAP.get(cslug, "")
        if str(city or "").strip():
            if kcity:
                applied["city"] = CITIES[cslug]["names"][0]
            else:
                return self._na(f"kompas.ge has no city page for '{city}'")
        url = f"{self.BASE}/{kcity}/catalog/{kcat}" if kcity else f"{self.BASE}/catalog/{kcat}"
        html, err = self._get(url)
        if err:
            if err.get("error_code") == "not_found":
                return self._result([], total=0, page=1, has_more=False, url=url, applied=applied,
                                    not_applied=not_applied, note="no listing page for this city/category")
            return err

        main_i = html.find("<main")
        body = html[main_i:] if main_i >= 0 else html
        items, seen = [], set()
        for art in re.findall(r'<article\b[^>]*data-company-slug="([^"]+)"[^>]*>(.*?)</article>', body, re.S):
            comp_slug, inner = art
            if comp_slug in seen:
                continue
            seen.add(comp_slug)
            hm = re.search(r"<h3[^>]*>(.*?)</h3>", inner, re.S)
            name = _text(hm.group(1)) if hm else ""
            if not name:
                continue
            cat_m = re.search(r'<p[^>]*uppercase[^>]*>(.*?)</p>', inner, re.S)
            ps = [_text(x) for x in re.findall(r'<p class="text-muted[^"]*">(.*?)</p>', inner, re.S)]
            desc = ps[0] if len(ps) >= 2 else ""
            addr = ps[1] if len(ps) >= 2 else (ps[0] if ps else "")
            phones = [_attr(x) for x in re.findall(r'href="tel:([^"]+)"', inner)]
            items.append(self._rec(
                f"{self.BASE}/company/{comp_slug}", name,
                categories=[_text(cat_m.group(1))] if cat_m else [],
                city=applied.get("city", ""), address=addr, phones=phones,
                description=desc, source_id=comp_slug,
            ))
        if not items and "<main" not in html:
            return self._layout("no <main> company catalog found", url)
        return self._result(items, total=len(items), page=1, has_more=False, url=url, applied=applied,
                            not_applied=not_applied, note="Website, socials and coordinates are on company(source_id).")

    def company(self, source_id: str) -> dict:
        sid = str(source_id or "").strip().strip("/")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9\-_]{1,180}", sid):
            return self._err("kompas source_id is the company slug of /company/<slug>", "bad_input")
        url = f"{self.BASE}/company/{sid}"
        page, err = self._get(url)
        if err:
            if err.get("error_code") == "not_found":
                return {"found": False, "source": self.KEY, "source_id": sid, "source_url": url}
            return err
        lb = next((b for b in jsonld_blocks(page)
                   if b.get("name") and str(b.get("name")).strip().lower() != "kompas"
                   and any(t not in ("BreadcrumbList", "WebSite", "WebPage") for t in _as_list(b.get("@type")))), None)
        if not lb:
            return self._layout("company page carries no business JSON-LD", url)
        addr = lb.get("address") if isinstance(lb.get("address"), dict) else {}
        geo = lb.get("geo") if isinstance(lb.get("geo"), dict) else {}
        same = [str(x) for x in _as_list(lb.get("sameAs")) if isinstance(x, str)]
        site = _own_site(same)
        rec = self._rec(
            url, _text(lb.get("name")), city=_text(addr.get("addressLocality")),
            address=_text(addr.get("streetAddress")),
            phones=[str(x) for x in _as_list(lb.get("telephone"))],
            emails=[str(x) for x in _as_list(lb.get("email"))],
            website=site, socials=[s for s in same if s != site],
            description=_text(lb.get("description")),
            lat=_num(geo.get("latitude")), lon=_num(geo.get("longitude")), source_id=sid,
        )
        return {"found": True, **rec}


# ══════════════════════════════════════════════════════════════
# ibn.ge
# ══════════════════════════════════════════════════════════════
class IbnSource(_ExtraDir):
    """ibn.ge — curated Georgian business directory across 45 categories (names, websites, descriptions)."""

    KEY = "ibn"
    HOST = "ibn.ge"
    LABEL = "IBN.ge (Georgian companies catalogue)"
    TIER = 2
    DEFAULT = True
    ACCESS = "html"
    COVERAGE = "curated Georgian business directory across 45 categories (mostly Tbilisi and national brands)"
    GIVES = ("name", "website", "description", "categories")
    FILTERS = ("category", "query")
    LIMITS = (f"robots.txt ({CHECKED}): 'User-agent: * / Allow: /'; /search/, /?s=, /wp-json/ and /wp-admin/ "
              "are disallowed and never requested. Curated category pages only (no city filter, no phones or "
              "ID codes on cards); query is filtered locally.")
    REGIONS = ()
    HEALTH_QUERY = {"category": "hotel"}
    BASE = "https://ibn.ge"
    PAGE_SIZE = 50

    CATEGORY_MAP = {
        "hotel": "sastumroebi", "restaurant": "restornebi", "travel_agency": "turistuli",
        "clinic": "samedicino", "dental": "stomatologia", "pharmacy": "aptiakebi",
        "beauty": "silamazis-saloni", "fitness": "fitnes-klubi", "construction": "samshenebloebi",
        "real_estate": "udzravi-qoneba", "auto_service": "avtoservisi", "logistics": "logistika",
        "it": "it-kompanibi", "marketing": "sareklamo", "legal": "iuridiuli",
        "accounting": "sabukhaltro", "finance": "mikrosafinansoebi", "education": "saswavlo-centri",
        "entertainment": "sabavshvo-gasartobi", "furniture": "avejis-magaziebi",
        "cleaning_services": "klinings", "security": "dacva",
    }

    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        p = self._page_no(page)
        if p is None:
            return self._err("page must be an integer >= 1", "bad_input")
        if p > 1:
            return self._na("ibn.ge category pages are single-page curated lists (page 1 only)")
        cat_raw = " ".join(str(category or "").strip().lower().split())
        if not cat_raw:
            if str(query or "").strip():
                return self._na("ibn.ge: /search/ and /?s= are disallowed by robots.txt — pass a category")
            return self._err("ibn.ge needs a category", "bad_input")
        slug = resolve_category(cat_raw)
        cat_slug = self.CATEGORY_MAP.get(slug) or (cat_raw if cat_raw in self.CATEGORY_MAP.values() else "")
        if not cat_slug:
            return self._na(f"ibn.ge has no category mapped for '{category}'")
        if str(city or "").strip():
            return self._na("ibn.ge company cards publish no city or address; a city filter is not supported")

        url = f"{self.BASE}/companies/{cat_slug}/"
        html, err = self._get(url)
        if err:
            if err.get("error_code") == "not_found":
                return self._result([], total=0, page=1, has_more=False, url=url,
                                    applied={"category": cat_slug}, not_applied=["city"] if city else [])
            return err

        cards = re.findall(r'<a[^>]*href="([^"]+)"[^>]*class="ibn-company-card"[^>]*>(.*?)</a>', html, re.S)
        if not cards:
            cards = [(h, b) for b, h in re.findall(r'<a[^>]*class="ibn-company-card"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html, re.S)]
        if not cards and "ibn-company-grid" not in html:
            return self._layout("no ibn-company-card elements found", url)

        q = " ".join(str(query or "").split())
        ql = q.lower()
        items = []
        for href, body in cards:
            nm = re.search(r'class="ibn-company-name"[^>]*>(.*?)</h\d>', body, re.S)
            dm = re.search(r'class="ibn-company-desc"[^>]*>(.*?)</p>', body, re.S)
            name = _text(nm.group(1)) if nm else ""
            desc = _text(dm.group(1)) if dm else ""
            if not name:
                continue
            if ql and ql not in name.lower() and ql not in desc.lower():
                continue
            site = _attr(href)
            items.append(self._rec(
                url, name, categories=[cat_slug],
                website=site if norm_website(site) else "",
                socials=[site] if site and not norm_website(site) else [],
                description=desc,
            ))
        return self._result(items, total=len(items), page=1, has_more=False, url=url,
                            applied={"category": cat_slug, "query": q},
                            note="Curated category list (names, websites, descriptions); no city filter upstream.")


SOURCES = [InfoAjaraSource, PhonebookSource, KompasSource, IbnSource]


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
