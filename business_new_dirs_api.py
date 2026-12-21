#!/usr/bin/env python3
"""
business_new_dirs_api.py — two more Georgian business directories on BusinessSource.

* P1020Source   (1020.ge)   — nationwide business directory: SSR category listings (24 cards/page,
                              ?page=N), public AJAX name+location search, SSR detail pages with
                              JSON-LD LocalBusiness, phones, e-mail, website, legal name, ID code.
                              robots.txt now allows '/' with Content-Signal search=yes,ai-train=no,
                              use=reference; no anti-scraping ToS clause. 9-digit ID codes are kept;
                              11-digit sole-proprietor personal numbers are withheld by record().
* DentosSource  (dentos.ge) — dental-clinic vertical (230 clinics on 2026-12-21): SSR listing
                              24 cards/page with ?page=N, path text search (name/address; a city
                              is searched through its Georgian name), and clinic profile pages on
                              per-clinic subdomains ({slug}.dentos.ge).  A subdomain is a DENTOS
                              profile, never the clinic's own website (website stays "" and gives no
                              domain identity key).  No ID codes, no dedicated city select.

Only stdlib; every request goes through BusinessSource._get / _get_json (pacing >= 1.3 s,
honest UA, structured errors).  ToS/privacy pages are generic; robots facts are noted in LIMITS
as checked on CHECKED.
"""

import html as _html
import json
import re
import sys
import urllib.parse

from business_common import (CITIES, BusinessSource, jsonld_blocks, norm_city, norm_website, record,
                             resolve_category, social_key)

CHECKED = "2026-12-21"
_PERSONAL_NO = re.compile(r"(?<![\d+])\d{11}(?!\d)")
_GEORGIAN = re.compile(r"[ა-ჰ]")


# ── shared parsing helpers ──────────────────────────────────────
def _text(fragment) -> str:
    """Visible text of an HTML fragment (tags dropped, entities decoded, whitespace collapsed)."""
    s = re.sub(r"<(script|style|svg)\b.*?</\1>|<!--.*?-->", " ", str(fragment or ""), flags=re.S | re.I)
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


def _split_list(raw) -> list:
    if raw is None or raw == "":
        return []
    if isinstance(raw, (list, tuple)):
        return [str(x).strip() for x in raw if str(x or "").strip()]
    return [x.strip() for x in re.split(r"[,;|]|\s/\s", str(raw)) if x.strip()]


def _q(value) -> str:
    return urllib.parse.quote(str(value), safe="")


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


def _city_display(address) -> str:
    """Known city (canonical Georgian display name) found in an address; else a place-like first token."""
    s = _text(address)
    slug = norm_city(s)
    if slug:
        return CITIES[slug]["names"][0]
    first = re.split(r"[.,]", s, 1)[0].strip()
    if 2 <= len(first) <= 30 and not re.search(r"\d", first) and not first.startswith(("ქ.", "ქ ")):
        return first
    return ""


def _norm_address(s) -> str:
    s = " ".join(str(s or "").replace("\xa0", " ").split())
    return re.sub(r"\s+([,.;:])", r"\1", s)


def _coords_from_url(url):
    """(lat, lon) embedded in a map URL (@lat,lng or !3d…!4d…), else (None, None)."""
    u = _attr(url)
    m = re.search(r"@(-?\d{1,2}\.\d+),(-?\d{1,2}\.\d+)", u) or \
        re.search(r"!3d(-?\d{1,2}\.\d+)!4d(-?\d{1,2}\.\d+)", u)
    if not m:
        return None, None
    lat, lon = _num(m.group(1)), _num(m.group(2))
    if lat is None or lon is None or not (40.0 <= lat <= 44.5 and 39.0 <= lon <= 47.5):
        return None, None
    return lat, lon


def _coord_pair(v):
    if isinstance(v, dict):
        lat = _num(v.get("lat") if v.get("lat") is not None else v.get("latitude"))
        lon_v = v.get("lng") if v.get("lng") is not None else (
            v.get("lon") if v.get("lon") is not None else v.get("longitude"))
        return lat, _num(lon_v)
    if isinstance(v, (list, tuple)) and len(v) >= 2:
        return _num(v[0]), _num(v[1])
    if isinstance(v, str) and v.strip():
        parts = [p for p in re.split(r"[,\s]+", v.strip()) if p]
        if len(parts) >= 2:
            return _num(parts[0]), _num(parts[1])
    return None, None


_EMAIL_FULL = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+$")


def _cf_decode(hexstr) -> str:
    """Cloudflare e-mail protection (first byte = XOR key over the remaining bytes) -> address or ""."""
    h = re.sub(r"[^0-9a-fA-F]", "", str(hexstr or ""))
    if len(h) < 4 or len(h) % 2:
        return ""
    try:
        key = int(h[:2], 16)
        out = "".join(chr(int(h[i:i + 2], 16) ^ key) for i in range(2, len(h), 2)).lower()
    except ValueError:
        return ""
    return out if _EMAIL_FULL.match(out) else ""


def _info_blocks(page: str) -> dict:
    """1020.ge detail info items: {Georgian title: inner HTML of .info_detail}."""
    out = {}
    for title, inner in re.findall(
            r'<div class="info_title">\s*(.*?)\s*</div>\s*<div class="info_detail"[^>]*>(.*?)</div>',
            page or "", re.S):
        t = _text(title)
        if t and t not in out:
            out[t] = inner
    return out


# ── shared base of this module ─────────────────────────────────
class _NewDir(BusinessSource):
    BASE = ""
    PAGE_SIZE = 24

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

    def _not_found(self, source_id, url) -> dict:
        return {"found": False, "source": self.KEY, "source_id": str(source_id), "source_url": url}


# ══════════════════════════════════════════════════════════════
# 1020.ge
# ══════════════════════════════════════════════════════════════
class P1020Source(_NewDir):
    """1020.ge — Georgian business directory (SSR category listings + public AJAX name/location search)."""

    KEY = "1020"
    HOST = "1020.ge"
    LABEL = "1020.GE — Georgian business directory"
    TIER = 1
    DEFAULT = True
    ACCESS = "html+jsonld"
    COVERAGE = ("Nationwide Georgian business directory: 47 homepage category links, 24 cards per page, "
                "public AJAX name + Georgian-location search; details carry phones, e-mail, website, legal "
                "name, 9-digit ID code and categories (checked " + CHECKED + ")")
    GIVES = ("name", "legal_name", "id_code", "categories", "city", "address", "phones", "emails",
             "website", "description", "lat", "lon")
    FILTERS = ("category", "city", "query")
    LIMITS = (f"robots.txt ({CHECKED}): 'User-agent: * / Content-Signal: search=yes,ai-train=no,use=reference / "
              "Allow: /' — training crawlers are disallowed, reference/search use is allowed; generic privacy "
              "policy only (no anti-scraping ToS clause). Category listing /category/<Georgian-slug> is 24 "
              "cards/page with ?page=N (no total displayed; cards have lazy phone buttons, so phones/email/"
              "website/ID code come from company(source_id) or the AJAX search). AJAX "
              "/ajax/get-businesses.php?name=&location= filters by name and Georgian location and is NOT "
              "paginated (page 1 only). The SSR location filter is unreliable and is never used; a bare city "
              "without category/query is not served, and a city on a category listing is marked not_applied "
              "(addresses/cities are on every card). 11-digit sole-proprietor ID codes are withheld by record().")
    REGIONS = ()
    HEALTH_QUERY = {"category": "restaurant"}
    BASE = "https://1020.ge"
    PAGE_SIZE = 24

    # canonical category -> 1020.ge category slug (verified on the live homepage / category response,
    # 2026-12-21; only categories with a verified site slug are mapped)
    CATEGORY_MAP = {
        "hotel": "სასტუმროები",
        "restaurant": "რესტორნები",
        "construction": "სამშენებლო-კომპანიები",
        "building_materials": "სამშენებლო-მასალები",
        "furniture": "ავეჯის-მაღაზიები",
        "beauty": "სილამაზის-სალონები",
        "logistics": "საკურიერო-მომსახურება",
        "car_rental": "ავტომობილების-გაქირავება",
        "auto_service": "ავტოსერვისი",
        "legal": "იურიდიული-მომსახურება",
        "marketing": "სარეკლამო-კომპანიები",
        "finance": "ფინანსები,-ორგანიზაციები",
        "retail": "მაღაზიები",
        "education": "კერძო-სკოლები",
    }
    # Georgian category slugs linked from the live 1020.ge homepage (2026-12-21) plus categories seen
    # on a live detail page; a Georgian label with spaces matches after spaces -> hyphens.
    SITE_CATEGORIES = (
        "აბაზანის-ავეჯი,-ვაჭრობა",
        "აბიტურიენტთა-და-მოსწავლეთა-მოსამზადებელი-ცენტრები",
        "ავეჯი-სამზარეულოსთვის,-ვაჭრობა",
        "ავეჯის-მაღაზიები",
        "ავტომობილები-სატვირთო-და-სპეციალური,-ვაჭრობა",
        "ავტომობილების-გაქირავება",
        "ავტონაწილები-სატვირთო-ავტომობილებისთვის",
        "ავტოსერვისი",
        "ალკოჰოლიზმი,-მკურნალობა",
        "არქიტექტურა-და-პროექტირება",
        "ბეტონის-დანამატები",
        "ბურღვითი-სამუშაოები",
        "ბუღალტერიის-შემსწავლელი-კურსები",
        "გაბიონები,-დამზადება",
        "განათების-საშუალებების",
        "გეოლოგიური-კვლევები",
        "ეკლესიები-და-ტაძრები,-მართლმადიდებლური",
        "ვაჭრობა",
        "ინტერიერის-დეკორატიული-აქსესუარები",
        "ინტერიერის-დიზაინი",
        "იურიდიული-მომსახურება",
        "კანალიზაციის-და-სანიაღვრე-ქსელები,-პროექტირება",
        "კერამიკული-ფილები",
        "კერამოგრანიტი,-ვაჭრობა",
        "კერძო-სკოლები",
        "მავთულბადეები",
        "მაღაზიები",
        "მიკროავტობუსების-გაქირავება",
        "მომსახურება",
        "მსუბუქი-ავტომობილებით-მომსახურება",
        "ნარკოლოგიური-კლინიკები",
        "ონლაინ–მაღაზიები",
        "პარკეტი-და-ხის-იატაკი,-ვაჭრობა",
        "პროდუქციის-მიწოდება",
        "რესტორნები",
        "საბავშვო-ბაღები-და-ბაგა,ბაღები,-კერძო",
        "საკურიერო-მომსახურება",
        "სამშენებლო-კომპანიები",
        "სამშენებლო-მასალები",
        "სარეკლამო-კომპანიები",
        "საჩუქრები-და-სუვენირები",
        "სილამაზის-სალონები",
        "ტელევიზია,-კომპანიები",
        "ტვირთების-გადაზიდვა-საავტომობილო-ტრანსპორტით",
        "უმაღლესი-სასწავლებლები",
        "ფინანსები,-ორგანიზაციები",
        "ჭაღების-მაღაზიები",
        # seen on a live detail page (same /category/<slug> scheme)
        "სასტუმროები",
        "ბოულინგი",
        "საბილიარდოები",
        "საკონფერენციო-დარბაზები",
        "საცურაო-აუზები",
        "სპა-ცენტრები",
        "ფიტნეს-კლუბები",
    )

    @property
    def _site_index(self) -> dict:
        idx = getattr(self, "_site_idx_cache", None)
        if idx is None:
            idx = {s.lower(): s for s in self.SITE_CATEGORIES}
            self._site_idx_cache = idx
        return idx

    # ── filters ──
    def _site_cat(self, category):
        """Category text -> (site slug, None) or ("", reason)."""
        raw = " ".join(str(category or "").split())
        if not raw:
            return "", None
        low = raw.lower()
        idx = self._site_index
        if low in idx:
            return idx[low], None
        slug = resolve_category(low)
        if slug in self.CATEGORY_MAP:
            return self.CATEGORY_MAP[slug], None
        norm = re.sub(r"\s+", "-", low)
        if norm in idx:
            return idx[norm], None
        mapped = ", ".join(sorted(self.CATEGORY_MAP))
        return "", (f"1020.ge has no verified category link for '{category}' (mapped canonical categories: "
                    f"{mapped}; or pass one of the site's Georgian /category/<slug> links)")

    @staticmethod
    def _geo_city(city_raw: str) -> str:
        if not city_raw:
            return ""
        slug = norm_city(city_raw)
        if slug:
            return CITIES[slug]["names"][0]
        return city_raw

    # ── URL / id helpers ──
    def _sid_from_path(self, href):
        """'/business/{short-id}/{Georgian-slug}' (or a full detail URL) -> (source_id, detail URL)."""
        raw = _attr(href)
        if not raw:
            return "", ""
        if "://" in raw:
            try:
                raw = urllib.parse.urlsplit(raw).path
            except ValueError:
                return "", ""
        path = urllib.parse.unquote(raw).strip("/")
        if path.startswith("business/"):
            path = path[len("business/"):]
        parts = [p for p in path.split("/") if p]
        if len(parts) != 2:
            return "", ""
        short, slug = parts
        if not re.fullmatch(r"[A-Za-z0-9_-]{2,20}", short) or not slug or len(slug) > 150 \
                or slug in (".", "..") or re.search(r"[/?\\\s]", slug):
            return "", ""
        sid = f"{short}/{slug}"
        return sid, f"{self.BASE}/business/{_q(short)}/{_q(slug)}"

    # ── parsing ──
    def _parse_cards(self, html):
        items, seen = [], set()
        for ch in re.split(r'(?=<div class="item" id="business_\d+">)', html or ""):
            if not re.match(r'<div class="item" id="business_\d+">', ch):
                continue
            hm = re.search(r'<div class="item_tl">\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', ch, re.S)
            if not hm:
                continue
            name = _text(hm.group(2))
            sid, detail_url = self._sid_from_path(hm.group(1))
            if not name or not sid or sid in seen:
                continue
            seen.add(sid)
            cm = re.search(r'<div class="cat_gories">(.*?)</div>', ch, re.S)
            cats = [_text(x) for x in re.findall(r'<a[^>]*href="[^"]*/category/[^"]*"[^>]*>(.*?)</a>',
                                                  cm.group(1) if cm else "", re.S)]
            lm = re.search(r'<span class="item_location">(.*?)</span>', ch, re.S)
            address = _text(lm.group(1)) if lm else ""
            items.append(self._rec(detail_url, name, categories=[c for c in cats if c],
                                   city=_city_display(address), address=address, source_id=sid))
        return items

    def _from_ajax(self, row: dict):
        name = _text(row.get("name"))
        if not name:
            return None
        sid, detail_url = self._sid_from_path(row.get("path") or "")
        if not sid:
            rid = str(row.get("id") or "").strip()
            if not rid:
                return None
            sid, detail_url = rid, self.BASE
        address = _text(row.get("address"))
        city = ""
        loc = row.get("location")
        if isinstance(loc, str) and loc.strip():
            city = _city_display(loc) or _text(loc)
        elif isinstance(loc, dict):
            city = _city_display(loc.get("name") or loc.get("title") or "")
        if not city:
            city = _city_display(address)
        raw_site = _attr(row.get("website"))
        site = _site_url(raw_site)
        socials = [raw_site] if raw_site and not site and social_key(raw_site) else []
        cats = [c.strip() for c in re.split(r"[,;]", str(row.get("categories") or "")) if c.strip()]
        lat, lon = _coord_pair(row.get("coordinates"))
        return self._rec(
            detail_url, name, legal_name=_text(row.get("legal_name")),
            id_code=str(row.get("code") or ""), categories=cats, city=city, address=address,
            phones=_split_list(row.get("phone")), emails=_split_list(row.get("email")),
            website=site, socials=socials, description=_text(row.get("description")),
            lat=lat, lon=lon, source_id=sid,
        )

    # ── search ──
    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        p = self._page_no(page)
        if p is None:
            return self._err("page must be an integer >= 1", "bad_input")
        cat_raw = " ".join(str(category or "").split())
        q = " ".join(str(query or "").split())
        city_raw = " ".join(str(city or "").split())

        if q:
            if p > 1:
                return self._na("1020.ge AJAX name/location search returns all matches in one response "
                                "(not paginated; page 1 only)")
            slug, reason = self._site_cat(cat_raw) if cat_raw else ("", None)
            if reason:
                return self._na(reason)
            loc = self._geo_city(city_raw)
            params = [("name", q)]
            if loc:
                params.append(("location", loc))
            url = f"{self.BASE}/ajax/get-businesses.php?" + urllib.parse.urlencode(params)
            data, err = self._get_json(url)
            if err:
                return err
            if not isinstance(data, list):
                return self._layout("AJAX search did not return a JSON array", url)
            items = [x for x in (self._from_ajax(r) for r in data if isinstance(r, dict)) if x]
            if data and not items:
                return self._layout("AJAX business rows have no usable fields", url)
            applied = {"category": "", "city": loc, "query": q}
            not_applied = ["category"] if cat_raw else []
            note = ("AJAX name search (name + Georgian location); returns the whole matching array and is not "
                    "paginated. Rows include phones, e-mail, website, legal name and ID code; 11-digit "
                    "sole-proprietor ID codes are withheld by record().")
            if cat_raw:
                note += " The endpoint has no category filter: filter records by categories locally."
            return self._result(items, total=len(items), page=1, has_more=False, url=url, applied=applied,
                                not_applied=not_applied, note=note)

        if cat_raw:
            slug, reason = self._site_cat(cat_raw)
            if reason:
                return self._na(reason)
            url = f"{self.BASE}/category/{_q(slug)}"
            if p > 1:
                url += f"?page={p}"
            html_text, err = self._get(url)
            if err:
                if err.get("error_code") == "not_found":
                    return self._result([], total=0, page=p, has_more=False, url=url,
                                        applied={"category": slug},
                                        not_applied=["city"] if city_raw else [],
                                        note="no category page for this slug")
                return err
            items = self._parse_cards(html_text)
            if not items and 'class="items_list"' not in html_text and 'id="main"' not in html_text:
                return self._layout("no category card list found", url)
            applied = {"category": slug}
            not_applied = ["city"] if city_raw else []
            note = ("SSR category listing: 24 cards per page, no total displayed. Phones, e-mail, website, "
                    "legal name and ID code are on company(source_id) (or use query search via the AJAX API).")
            if city_raw:
                note += (" The category page has no city filter; every card carries its address/city — "
                         "filter the records locally.")
            return self._result(items, total=None, page=p, has_more=len(items) >= self.PAGE_SIZE, url=url,
                                applied=applied, not_applied=not_applied, note=note)

        if city_raw:
            return self._na("1020.ge cannot serve a city alone: the SSR location filter is unreliable and the "
                            "AJAX location filter is applied together with a name query (pass query)")
        return self._err("1020.ge needs a category or a query", "bad_input")

    # ── detail ──
    def company(self, source_id: str) -> dict:
        sid, url = self._sid_from_path(str(source_id or "").strip())
        if not sid:
            return self._err("1020.ge source_id is the '/business/{short-id}/{Georgian-slug}' path from a "
                             "search result", "bad_input")
        page, err = self._get(url)
        if err:
            return self._not_found(sid, url) if err.get("error_code") == "not_found" else err
        lb = next((b for b in jsonld_blocks(page)
                   if any(t in ("LocalBusiness", "Organization") for t in
                          (b.get("@type") if isinstance(b.get("@type"), list) else [b.get("@type")]))), None)
        blocks = _info_blocks(page)
        name = _text(lb.get("name")) if isinstance(lb, dict) else ""
        if not name:
            return self._layout("detail page carries no business JSON-LD and no info blocks", url)

        def blk(title):
            return _text(blocks.get(title, ""))

        legal_name = (_text(lb.get("legalName")) if isinstance(lb, dict) and lb.get("legalName") else "") \
            or blk("იურიდიული დასახელება")
        phones = _split_list(lb.get("telephone")) if isinstance(lb, dict) and lb.get("telephone") else []
        phones += [_attr(x) for x in re.findall(r'href="tel:([^"]+)"', page)]
        emails = _split_list(lb.get("email")) if isinstance(lb, dict) and lb.get("email") else []
        em_block = blocks.get("Email", "")
        if em_block:
            cf = re.search(r'data-cfemail="([0-9a-fA-F]+)"', em_block) or \
                re.search(r'email-protection#([0-9a-fA-F]+)', em_block)
            if cf:
                emails.append(_cf_decode(cf.group(1)))
            else:
                mt = re.search(r'mailto:([^"\'\s>]+)', em_block)
                if mt:
                    emails.append(_attr(mt.group(1)))
                elif "@" in _text(em_block):
                    emails.append(_text(em_block))
        website = _site_url(lb.get("url")) if isinstance(lb, dict) and lb.get("url") else ""
        if not website and blocks.get("ვებსაიტი"):
            wb = blocks["ვებსაიტი"]
            wm = re.search(r'href="([^"]+)"', wb)
            website = _site_url(_attr(wm.group(1)) if wm else _text(wb))
        address = ""
        if isinstance(lb, dict) and isinstance(lb.get("address"), dict):
            address = _text(lb["address"].get("streetAddress"))
        if not address:
            address = blk("მისამართი")
        code = str(lb.get("taxID") or "") if isinstance(lb, dict) else ""
        if not code:
            code = blk("საიდენტიფიკაციო კოდი")
        cats = []
        if blocks.get("კატეგორიები"):
            cats = [_text(x) for x in re.findall(
                r'<a[^>]*href="[^"]*/category/[^"]*"[^>]*>(.*?)</a>', blocks["კატეგორიები"], re.S)]
            cats = [c for c in cats if c]
        geo = lb.get("geo") if isinstance(lb, dict) and isinstance(lb.get("geo"), dict) else {}
        lat, lon = _num(geo.get("latitude")), _num(geo.get("longitude"))
        rec = self._rec(url, name, legal_name=legal_name, id_code=code, categories=cats,
                        city=_city_display(address), address=address, phones=phones, emails=emails,
                        website=website, description=blk("აღწერა"), lat=lat, lon=lon, source_id=sid)
        return {"found": True, **rec}


# ══════════════════════════════════════════════════════════════
# dentos.ge
# ══════════════════════════════════════════════════════════════
_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_DENTOS_CAT_OK = re.compile(r"(?:dent|stomat|სტომატ|კლინიკ|clinic)", re.I)


class DentosSource(_NewDir):
    """dentos.ge — nation-wide dental-clinic directory; clinic profiles live on *.dentos.ge subdomains."""

    KEY = "dentos"
    HOST = "dentos.ge"
    LABEL = "Dentos.ge — dental clinic directory"
    TIER = 1
    DEFAULT = True
    ACCESS = "html"
    COVERAGE = ("Nationwide Georgian dental clinics: 230 clinics on " + CHECKED + ", 24 cards per page "
                "(10 pages); each clinic has a profile subdomain {slug}.dentos.ge")
    GIVES = ("name", "categories", "city", "address", "phones", "emails", "socials", "description",
             "lat", "lon")
    FILTERS = ("category", "city", "query")
    LIMITS = (f"robots.txt ({CHECKED}): identical Cloudflare-managed file on dentos.ge and *.dentos.ge "
              "subdomains — 'User-agent: * / Content-Signal: search=yes,ai-train=no,use=reference / Allow: /'; "
              "training crawlers disallowed. Terms page is a generic mobile-app privacy policy (no "
              "anti-scraping clause). Dental clinics only (any other category -> not_applicable). No city "
              "select: city and query are one text/address search path (Georgian city name from CITIES); when "
              "both are given only the query is applied upstream and city is marked not_applied for local "
              "filtering (cards carry city/address). Pagination ?page=N supported. Clinic profiles live on "
              "per-clinic *.dentos.ge subdomains: treated as source profile pages, NOT the clinic's own "
              "website (website stays ''; no domain identity key); one detail request per company(), pacing "
              ">= 1.3 s per adapter (all subdomains included). No ID codes; no email on listing cards.")
    REGIONS = ()
    HEALTH_QUERY = {"category": "dental"}
    BASE = "https://dentos.ge"
    PAGE_SIZE = 24
    LIST_PATH = "/stomatologiuri-klinikebi"

    CATEGORY_MAP = {
        "dental": "stomatologiuri-klinikebi",
        "clinic": "stomatologiuri-klinikebi",
    }

    # ── filters ──
    def _dental_cat(self, category):
        """-> (accepted, reason)."""
        raw = " ".join(str(category or "").split())
        if not raw:
            return True, ""
        low = raw.lower()
        slug = resolve_category(low)
        if slug in ("dental", "clinic") or low in ("dental", "dentist", "dentistry", "stomatology",
                                                    "stomatologiuri-klinikebi") or _DENTOS_CAT_OK.search(raw):
            return True, ""
        return False, (f"dentos.ge covers dental clinics only (stomatologiuri-klinikebi), not '{category}'")

    def _georgian_city(self, city_raw):
        """-> (Georgian city text, reason)."""
        slug = norm_city(city_raw)
        if slug:
            return CITIES[slug]["names"][0], ""
        if _GEORGIAN.search(city_raw):
            return city_raw, ""
        return "", (f"dentos.ge searches Georgian address text: no Georgian name is known for city "
                    f"'{city_raw}' (use a Georgian city name)")

    # ── parsing ──
    @staticmethod
    def _total_from_page(page: str):
        m = re.search(r'<input\b[^>]*name=["\']clinics["\'][^>]*>', page or "")
        if not m:
            return None
        vm = re.search(r'value=["\'](\d+)["\']', m.group(0))
        return int(vm.group(1)) if vm else None

    def _parse_cards(self, page: str):
        items, seen = [], set()
        for chunk in re.split(r'<div class="item">', page or "")[1:]:
            if "our-doctors-card" not in chunk:
                continue
            hm = re.search(r'href="(https?://([A-Za-z0-9-]+)\.dentos\.ge)/?"', chunk)
            if not hm:
                continue
            slug = hm.group(2).lower()
            if slug in ("www", "business") or not _SLUG_RE.match(slug) or slug in seen:
                continue
            nm = re.search(r'<h2[^>]*>.*?<a[^>]*>(.*?)</a>', chunk, re.S)
            name = _text(nm.group(1)) if nm else ""
            if not name:
                continue
            seen.add(slug)
            am = re.search(r'<span class="tooltiptext">(.*?)</span>', chunk, re.S) or \
                re.search(r'<p class="text-sm">(.*?)</p>', chunk, re.S)
            address = _norm_address(_text(am.group(1))) if am else ""
            phones = [_attr(x).strip() for x in re.findall(r'href="tel:([^"]+)"', chunk)]
            phones = [p for p in phones if p]
            lat = lon = None
            for mm in re.finditer(r'href="([^"]+)"', chunk):
                href = _attr(mm.group(1))
                if re.search(r"(?:google\.[^/]+/maps|goo\.gl/maps|maps\.app\.goo\.gl)", href):
                    lat, lon = _coords_from_url(href)
                    if lat is not None:
                        break
            profile_url = f"https://{slug}.dentos.ge/"
            items.append(self._rec(profile_url, name, categories=["dental"], city=_city_display(address),
                                   address=address, phones=phones, lat=lat, lon=lon, source_id=slug))
        return items

    # ── search ──
    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        p = self._page_no(page)
        if p is None:
            return self._err("page must be an integer >= 1", "bad_input")
        cat_raw = " ".join(str(category or "").split())
        q = " ".join(str(query or "").split())
        city_raw = " ".join(str(city or "").split())
        applied = {"category": "", "city": "", "query": ""}
        not_applied = []
        if cat_raw:
            ok, reason = self._dental_cat(cat_raw)
            if not ok:
                return self._na(reason)
            applied["category"] = "dental"

        text = ""
        if q:
            text = q
            applied["query"] = q
            if city_raw:
                not_applied.append("city")
        elif city_raw:
            gname, reason = self._georgian_city(city_raw)
            if reason:
                return self._na(reason)
            text = gname
            applied["city"] = gname

        url = f"{self.BASE}{self.LIST_PATH}"
        if text:
            url += f"/{_q(text)}/"
        if p > 1:
            url += f"?page={p}"
        html_text, err = self._get(url)
        if err:
            if err.get("error_code") == "not_found":
                return self._result([], total=0, page=p, has_more=False, url=url, applied=applied,
                                    not_applied=not_applied, note="no clinics matched this search")
            return err
        items = self._parse_cards(html_text)
        total = self._total_from_page(html_text)
        has_form = bool(re.search(r'id="clinics-response"|id="clinics-count"|name=["\']clinics["\']|'
                                  r'class="doctors-body"', html_text))
        if not items and not has_form and total is None:
            return self._layout("no clinic cards or search form found", url)
        has_more = (p * self.PAGE_SIZE < total) if total is not None else (len(items) >= self.PAGE_SIZE)
        note = ("Dental clinics (stomatologiuri-klinikebi), 24 cards per page; the hidden clinics input is the "
                "total. Clinic profiles live on per-clinic *.dentos.ge subdomains: call company(source_id) "
                "for phones, e-mail, socials and coordinates. A subdomain is a source profile, not the "
                "clinic's own website (website stays '').")
        if text:
            note += " Text search matches clinic name and address (city names are matched through Georgian address text)."
        if "city" in not_applied:
            note += " Only one text search exists upstream: the query was applied, filter records by city/address locally."
        return self._result(items, total=total, page=p, has_more=has_more, url=url, applied=applied,
                            not_applied=not_applied, note=note)

    # ── detail ──
    @staticmethod
    def _profile_url(source_id):
        raw = str(source_id or "").strip()
        if not raw:
            return "", "", "dentos source_id is the clinic subdomain slug from a search result"
        slug = ""
        if "://" in raw or raw.startswith("//"):
            try:
                p = urllib.parse.urlsplit(raw if "://" in raw else "https:" + raw)
            except ValueError:
                return "", "", "dentos source_id is not a valid clinic profile URL"
            host = (p.hostname or "").lower()
            if host.endswith(".dentos.ge") and p.path.strip("/") == "":
                slug = host[:-len(".dentos.ge")]
        elif re.fullmatch(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+/?", raw):
            host = raw.rstrip("/").lower()
            if host.endswith(".dentos.ge"):
                slug = host[:-len(".dentos.ge")]
        else:
            slug = raw.lower()
        if not slug or not _SLUG_RE.match(slug) or slug in ("www", "business"):
            return "", "", ("dentos source_id must be the clinic subdomain slug (e.g. 'exampleclinic' from "
                            "https://exampleclinic.dentos.ge/)")
        return slug, f"https://{slug}.dentos.ge/", ""

    def company(self, source_id: str) -> dict:
        slug, url, reason = self._profile_url(source_id)
        if reason:
            return self._err(reason, "bad_input")
        page, err = self._get(url)
        if err:
            return self._not_found(slug, url) if err.get("error_code") == "not_found" else err
        nm = re.search(r'<h2[^>]*class="[^"]*doc-name[^"]*"[^>]*>(.*?)</h2>', page, re.S)
        name = _text(nm.group(1)) if nm else ""
        if not name:
            return self._layout("clinic profile page has no doc-name heading", url)

        fi = page.lower().find("<footer")
        main = page[:fi] if fi > 0 else page
        hi = main.find("doc-info-cont")
        header = main[hi:hi + 12000] if hi >= 0 else main[:15000]
        phones = [_attr(x).strip() for x in re.findall(r'href="tel:([^"]+)"', header)]
        phones = [p for p in phones if p]
        am = re.search(r'fa-address-card[^>]*>(.*?)</p>', header, re.S)
        address = _norm_address(_text(am.group(1))) if am else ""

        lat = lon = None
        for scope in (header, main):
            for mm in re.finditer(r'href="([^"]+)"', scope):
                href = _attr(mm.group(1))
                if re.search(r"(?:google\.[^/]+/maps|goo\.gl/maps|maps\.app\.goo\.gl)", href):
                    lat, lon = _coords_from_url(href)
                    if lat is not None:
                        break
            if lat is not None:
                break

        socials = []
        for tag in re.findall(r"<a\b[^>]*>", main, re.I):
            if re.search(r'class="[^"]*(?:fb-btn|insta-btn)[^"]*"', tag, re.I):
                hm = re.search(r'href="([^"]+)"', tag)
                if hm:
                    s = _attr(hm.group(1))
                    if s and s not in socials and re.search(r"(?:facebook|instagram)\.com", s, re.I):
                        socials.append(s)

        emails = []
        for tag in re.findall(r"<a\b[^>]*>", main, re.I):
            hm = re.search(r'href="([^"]+)"', tag)
            href = _attr(hm.group(1)) if hm else ""
            cf = re.search(r"email-protection#([0-9a-fA-F]+)", href)
            if re.search(r'class="[^"]*msg-btn[^"]*"', tag, re.I) or cf:
                if cf:
                    e = _cf_decode(cf.group(1))
                    if e:
                        emails.append(e)
                elif href.lower().startswith("mailto:"):
                    e = _attr(href[7:].split("?")[0])
                    if e:
                        emails.append(e)
        if not emails:
            for cf in re.findall(r'data-cfemail="([0-9a-fA-F]+)"', main):
                e = _cf_decode(cf)
                if e:
                    emails.append(e)
                    break

        services = []
        for sm in re.finditer(r'<div class="service-list">(.*?)</div>', main, re.S):
            services += [_text(x) for x in re.findall(r'<li[^>]*>(.*?)</li>', sm.group(1), re.S)]
        services = list(dict.fromkeys(s for s in services if s))

        desc = ""
        om = re.search(r'<meta\s+property="og:description"\s+content="(.*?)"\s*/?>', page, re.S | re.I) or \
            re.search(r'<meta[^>]*content="([^"]*)"[^>]*property="og:description"', page, re.S | re.I)
        if om:
            desc = _text(_attr(om.group(1)))
        if services:
            svc = "სერვისები: " + ", ".join(services[:16])
            if not desc:
                desc = svc
            elif len(desc) + 1 + len(svc) <= 480:
                desc = desc + " " + svc
            else:                      # record() caps description at 500 chars: keep the services visible
                keep = max(0, 480 - len(svc) - 2)
                desc = (desc[:keep].rstrip(" ,.;") + "… " if keep > 20 else "") + svc

        rec = self._rec(url, name, categories=["dental"], city=_city_display(address), address=address,
                        phones=phones, emails=emails, socials=socials, description=desc,
                        lat=lat, lon=lon, source_id=slug)
        return {"found": True, **rec}


SOURCES = [P1020Source, DentosSource]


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
        print(f"CHECK {src.KEY} health: {'OK' if ok else 'FAIL'} http={h.get('http_status')} "
              f"records={h.get('records')} total={h.get('total')} ms={h.get('elapsed_ms')} "
              f"sample={h.get('sample')} {h.get('error_code') or ''} {h.get('error') or ''}".rstrip())
        failed += not ok
    print(f"\n{'ALL CHECKS PASSED' if not failed else str(failed) + ' CHECK(S) FAILED'}")
    sys.exit(1 if failed else 0)
