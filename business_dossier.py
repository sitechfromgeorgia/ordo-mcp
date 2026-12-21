#!/usr/bin/env python3
"""
business_dossier.py — one company's public dossier + the tech profile of its website
====================================================================================
`BusinessDossier` adds two things on top of `business_api.BusinessSearch`:

* `web_profile(website)` — objective, evidence-backed signals read from a company's OWN website
  (home page + at most one contact page): https, mobile viewport, languages, CMS / framework,
  structured data, booking / payment / chat / analytics markers, contacts, and a list of factual
  `gaps`. `analyze_website_html()` is the pure analyzer (no HTTP).
* `dossier(id_code | name + city)` — the company resolved through the business sources, then
  enriched in parallel from the injected wrappers: governance (companyinfo.ge, Geostat),
  accounting supervision (reportal.ge), public procurement (e-procurement, supplier lists),
  permits (companyinfo.ge, tcsa.gov.ge), liens (NAPR) and the website profile.

No HTTP of its own except the website fetch, which goes through `BusinessSearch._fetch_public`
(SSRF guard, honest User-Agent, 15 s, 1 MB) and honours robots.txt. A failed or unconfigured
source is listed in `missing_sections` (+ `partial: true`), an inapplicable one in
`skipped_sections`; an 11-digit personal number is never returned.

Live test (real internet, one company by ID code):  python business_dossier.py [id_code]
"""

import html as _html_lib
import re
import sys
import time
import urllib.parse
import urllib.robotparser
from concurrent.futures import ThreadPoolExecutor, wait

import business_common as bc
from business_api import BusinessSearch, _Cache, _clean, _guarded, _scrub, _short, extract_contacts
from business_common import WARNING, jsonld_blocks, norm_domain, norm_id_code, norm_website
from court_api import _check_public_url, _html_to_text
from person_search import _run_with_timeout

# ── markers (lower-case regexes; the key is the evidence name) ──
STACK_MARKERS = {
    "wordpress": r"wp-content|wp-includes|generator[^>]*wordpress",
    "woocommerce": r"woocommerce",
    "wix": r"wixstatic|wix\.com",
    "shopify": r"cdn\.shopify\.com|myshopify\.com",
    "tilda": r"tilda\.ws|tildacdn",
    "webflow": r"webflow",
    "squarespace": r"squarespace",
    "drupal": r"drupal",
    "joomla": r"joomla|/media/jui/",
    "opencart": r"opencart|catalog/view/theme|route=common/home",
    "bitrix": r"/bitrix/(?:templates|js|cache|components)|x-powered-cms: bitrix",
    "nextjs": r"__next_data__|_next/static",
    "nuxt": r"__nuxt|_nuxt/",
    "react": r"data-reactroot|react-dom|react(?:\.production)?(?:\.min)?\.js",
    "vue": r"data-v-[0-9a-f]{6,}|data-v-app|__vue|vue(?:\.runtime)?(?:\.global)?(?:\.prod)?(?:\.min)?\.js",
    "laravel": r"laravel|livewire",
}
FEATURE_MARKERS = {
    "online_booking": {
        "booking.com": r"booking\.com", "airbnb": r"airbnb", "cloudbeds": r"cloudbeds", "exely": r"exely",
        "travelline": r"travelline", "bnovo": r"bnovo", "otelms": r"otelms", "calendly": r"calendly",
        "booksy": r"booksy", "wubook": r"wubook", "siteminder": r"siteminder", "/booking": r"/booking",
        "/reservation": r"/reservation"},
    "online_payment": {
        "tbcpay": r"tbcpay", "ipay.ge": r"ipay\.ge", "bog.ge/pay": r"bog\.ge/pay", "flitt": r"flitt\.com|flitt",
        "fondy": r"fondy", "keepz": r"keepz", "stripe": r"stripe\.com|stripe\.js|stripe-", "paypal": r"paypal",
        "woocommerce-checkout": r"woocommerce-checkout", "shopify-payment": r"shopify-payment"},
    "chat_or_messenger": {
        "tawk.to": r"tawk\.to", "intercom": r"intercom\.io|intercomcdn|intercomsettings", "zendesk": r"zendesk|zdassets",
        "jivosite": r"jivosite|jivochat|jivo\.chat", "crisp.chat": r"crisp\.chat", "livechat": r"livechat",
        "tidio": r"tidio", "bitrix24": r"bitrix24", "whatsapp": r"(?<![a-z0-9.])wa\.me/|api\.whatsapp\.com",
        "messenger": r"(?<![a-z0-9.])m\.me/|messenger\.com", "telegram": r"(?<![a-z0-9.])t\.me/",
        "viber": r"viber://"},
    "analytics": {
        "google_tag": r"googletagmanager|\bgtag\(", "meta_pixel": r"fbevents|\bfbq\(",
        "yandex_metrika": r"mc\.yandex|\bym\(\d", "plausible": r"plausible\.io", "matomo": r"matomo",
        "hotjar": r"hotjar"},
}
GAP_FEATURES = (("online_booking", "no_booking_detected"), ("online_payment", "no_payment_detected"),
                ("chat_or_messenger", "no_chat_widget"), ("analytics", "no_analytics"))
_LANG = {"ka": "ka", "ge": "ka", "geo": "ka", "kat": "ka", "en": "en", "eng": "en", "ru": "ru", "rus": "ru"}
_ATTR = re.compile(r"([a-zA-Z:-]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s\"'>]+))")
_BOILERPLATE = ("body", "authority_level", "kind", "binding", "warning", "identity_warning")
_ID_KEY = re.compile(r"(?i)id_?number|personal|person_?id$|birth|passport")
SOURCES = {   # job key -> (source name, default source_url)
    "companyinfo": ("companyinfo", "https://www.companyinfo.ge/ka"),
    "geostat": ("geostat", "https://br.geostat.ge/"),
    "reportal": ("reportal", "https://reportal.ge/"),
    "eproc": ("e-procurement", "https://tenders.procurement.gov.ge/public/?lang=ge"),
    "procurement_lists": ("procurement_lists", "https://procurement.gov.ge/"),
    "tcsa": ("tcsa", "https://tcsa.gov.ge/agencyanswers"),
    "liens": ("lien_registry", "https://naprlmr.reestri.gov.ge/"),
    "website": ("website", ""),
}
COMPANY_FIELDS = ("name", "legal_name", "id_code", "legal_form", "nace", "size", "city", "address", "phones",
                  "emails", "website", "socials", "director", "categories", "company_key", "sources")
NEEDS_CODE = "needs the company's 9-digit ID code (none was given or found)"


def _fetch_public(url: str, max_bytes: int = 0):
    """One guarded GET -> (text, final_url, status, None) or (None, url, status, error): the
    business layer's own fetcher (SSRF guard, honest UA, 15 s, 1 MB); nothing is duplicated here.
    The result also carries `.headers` (or a 5th dict element in a test fake)."""
    return BusinessSearch._fetch_public(BusinessSearch, url, max_bytes)


def _fetch_headers(result) -> dict:
    headers = getattr(result, "headers", None)
    if isinstance(headers, dict):
        return headers
    try:
        if len(result) >= 5 and isinstance(result[4], dict):
            return result[4]
    except TypeError:
        pass
    return {}


def _metas(page: str) -> list:
    return [{k.lower(): (a or b or c) for k, a, b, c in _ATTR.findall(tag)}
            for tag in re.findall(r"<meta\b[^>]*>", page, re.I)]


def _languages(page: str, html_lang: str) -> list:
    """Subset of ka / en / ru: html lang, hreflang, /ka/ /en/ /ru/ links, or the visible script."""
    found = set()
    for v in [html_lang] + re.findall(r"hreflang\s*=\s*[\"']?([A-Za-z-]+)", page, re.I):
        found.add(_LANG.get(v.lower().split("-")[0]))
    for v in re.findall(r"href\s*=\s*[\"'][^\"'>]*?(?:/|[?&]lang=)(ka|ge|geo|en|eng|ru|rus)(?=[/\"'?#&])", page, re.I):
        found.add(_LANG.get(v.lower()))
    text = _html_to_text(page[:300_000]).lower()
    ka, ru, la = (len(re.findall(p, text)) for p in ("[ა-ჰ]", "[а-яё]", "[a-z]"))
    letters = (ka + ru + la) or 1
    found |= {lang for lang, n, least, share in (("ka", ka, 30, 0.1), ("ru", ru, 30, 0.1), ("en", la, 300, 0.3))
              if n >= least and n / letters >= share}
    return sorted(found - {None})


def analyze_website_html(html: str, final_url: str, headers: dict | None = None, contact_html: str = "",
                         contact_url: str = "") -> dict:
    """Objective signals of one website (home page + optionally one contact page). Pure: no HTTP.
    Every `features` entry names the markers it matched; `gaps` are facts about THESE pages only."""
    page = html or ""
    low = page.lower() + "\n" + (contact_html or "").lower()
    stack_hay = low + "\n" + "\n".join(f"{k}: {v}".lower() for k, v in (headers or {}).items())
    metas = _metas(page)

    def meta(name):
        return _clean(next((m.get("content") or "" for m in metas
                            if (m.get("name") or m.get("property") or "").lower() == name), ""))

    title = re.search(r"<title[^>]*>(.*?)</title>", page, re.S | re.I)
    lang = re.search(r"<html\b[^>]*?\blang\s*=\s*[\"']?([A-Za-z-]+)", page, re.I)
    html_lang = lang.group(1).lower() if lang else ""
    https = str(final_url or "").lower().startswith("https://")
    blocks = jsonld_blocks(page)
    types = []
    for b in blocks:
        t = b.get("@type")
        types += [str(x) for x in (t if isinstance(t, list) else [t]) if x and str(x) not in types]
    features = {}
    for feat, markers in FEATURE_MARKERS.items():
        hits = [name for name, pat in markers.items() if re.search(pat, low)]
        features[feat] = {"detected": bool(hits), "evidence": hits[:5]}
    contacts = extract_contacts(page, final_url)
    if contact_html:
        have = {(c["type"], c["value"]) for c in contacts}
        contacts += [c for c in extract_contacts(contact_html, contact_url or final_url)
                     if (c["type"], c["value"]) not in have]
    out = {
        "https": https, "title": _clean(_html_lib.unescape(re.sub(r"<[^>]+>", " ", title.group(1)))) if title else "",
        "meta_description": meta("description"), "has_viewport": bool(meta("viewport")), "html_lang": html_lang,
        "languages_detected": _languages(page, html_lang),
        "cms_or_stack": sorted(k for k, pat in STACK_MARKERS.items() if re.search(pat, stack_hay)),
        "structured_data": {"has_jsonld": bool(blocks), "jsonld_types": types[:15],
                            "has_opengraph": any((m.get("property") or "").lower().startswith("og:") for m in metas)},
        "features": features, "contacts": contacts,
    }
    checks = (("no_https", https), ("no_mobile_viewport", out["has_viewport"]),
              ("no_meta_description", out["meta_description"]), ("no_structured_data", blocks),
              *((gap, features[feat]["detected"]) for feat, gap in GAP_FEATURES),
              ("single_language_only", len(out["languages_detected"]) > 1))
    out["gaps"] = [gap for gap, present in checks if not present]
    return out


def _drop_ids(obj, cap: int = 20):
    """A raw upstream structure without identity keys (id numbers, person ids, birth dates), lists capped."""
    if isinstance(obj, dict):
        return {k: _drop_ids(v, cap) for k, v in obj.items() if not (isinstance(k, str) and _ID_KEY.search(k))}
    if isinstance(obj, list):
        return [_drop_ids(x, cap) for x in obj[:cap]]
    if isinstance(obj, int) and not isinstance(obj, bool) and len(str(abs(obj))) == 11:
        return "[withheld]"
    return obj


def _slim(item, drop=_BOILERPLATE) -> dict:
    """One list row for a sample: boilerplate and identity keys dropped."""
    return {k: v for k, v in _drop_ids(item).items() if k not in drop} if isinstance(item, dict) else {}


def _count(v):
    return len(v) if isinstance(v, (list, dict)) else 0


def _count_or_value(v):
    """Entry count for a list/dict, 0/1 for a boolean flag, else the numeric value itself."""
    if isinstance(v, bool):
        return 1 if v else 0
    if isinstance(v, (list, dict)):
        return len(v)
    if isinstance(v, (int, float)):
        return v
    return 0


class BusinessDossier:
    """Company dossier + website tech profile over the injected wrappers (all optional)."""

    PAUSE = BusinessSearch.PROBE_PAUSE          # seconds between the (at most three) requests to one website
    SAMPLE = 5

    def __init__(self, business=None, geostat=None, companyinfo=None, reportal=None,
                 eproc=None, procurement_lists=None, lien_registry=None, tcsa=None,
                 timeout: float = 25.0):
        self.business, self.geostat, self.companyinfo, self.reportal = business, geostat, companyinfo, reportal
        self.eproc, self.procurement_lists, self.lien_registry, self.tcsa = eproc, procurement_lists, lien_registry, tcsa
        self.timeout = float(timeout) if timeout and timeout > 0 else 25.0
        self._cache = _Cache()

    @staticmethod
    def _err(msg: str, code: str = "bad_input", **extra) -> dict:
        return _scrub({"error": msg, "error_code": code, **extra, "warning": WARNING})

    # ── 1. website tech profile ──
    @_guarded
    def web_profile(self, website: str, refresh: bool = False) -> dict:
        """Tech / digital-readiness profile of a company's own website (home page + one contact page)."""
        t0 = time.monotonic()
        raw = _clean(website)
        scheme = raw.lower().startswith(("http://", "https://"))
        site = "" if (not raw or len(raw) > 300 or " " in raw or ("://" in raw and not scheme)) else norm_website(raw)
        try:
            p = urllib.parse.urlsplit(site)
            site = urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path or "/", p.query, "")) if site else ""
        except ValueError:
            site = ""
        if not site:
            return self._err("website must be the address of a company's own site, e.g. 'example.ge' or "
                             "'https://example.ge' (not a social network or a listing page)")
        reason = _check_public_url(site)
        if reason:
            return self._err(f"refused: {reason}", "non_public_host", url=site, reachable=False)
        key = "web_profile:" + site.rstrip("/")
        hit = None if refresh else self._cache.get(key)
        if hit:
            out, cached = hit[0], True
        else:
            cached = False
            for candidate in [site] + ([] if scheme else ["http://" + site[len("https://"):]]):
                out = self._profile(candidate)          # a bare domain is tried as https, then once as http
                if out.get("error_code") != "network_error":
                    break
            if "error" in out:
                return self._err(out.pop("error"), out.pop("error_code", "http_error"), **out)
            if out.get("reachable"):
                self._cache.put(key, "website", "website", _scrub(out))
        return _scrub({**out, "cached": cached, "elapsed_ms": int((time.monotonic() - t0) * 1000),
                       "warning": WARNING})

    def _profile(self, site: str) -> dict:
        """robots.txt + home page + at most ONE same-site contact page -> profile, or {"error", ...}."""
        p = urllib.parse.urlsplit(site)
        blocked = {"url": site, "domain": norm_domain(site), "reachable": False, "robots_disallowed": True,
                   "gaps": ["robots_disallowed"],
                   "note": "the site's robots.txt does not allow reading it: nothing was fetched"}
        fail = {"url": site, "reachable": False}
        fetched = _fetch_public(f"{p.scheme}://{p.netloc}/robots.txt", 200_000)
        text, _, status, err = fetched[:4]
        if status in (401, 403):
            return blocked
        if err and not (status and 400 <= status < 500 and status != 429):      # another 4xx = no robots.txt
            return {**err, **fail, "step": "robots.txt"}
        rp = urllib.robotparser.RobotFileParser()
        rp.parse((text or "").splitlines())
        if not rp.can_fetch(bc.UA, site):
            return blocked
        time.sleep(self.PAUSE)
        home = _fetch_public(site)
        headers = _fetch_headers(home)
        page, final, status, err = home[:4]
        if err:
            return {**err, **fail, "step": "home page"}
        if bc.looks_like_challenge(page):
            return {"error": "the site answered with an anti-bot / CAPTCHA page; it is not worked around",
                    "error_code": "captcha_required", **fail}
        pages, page2, final2, link = [{"url": final, "http_status": status}], "", "", None
        for href, label in re.findall(r"<a\b[^>]*?href=[\"']([^\"'#]+)[\"'][^>]*>(.{0,300}?)</a>", page, re.S | re.I):
            url = urllib.parse.urljoin(final, _html_lib.unescape(href.strip()))
            if (BusinessSearch.CONTACT_LINK.search(href + " " + re.sub(r"<[^>]+>", " ", label))
                    and norm_domain(url) == norm_domain(final) and url.rstrip("/") != final.rstrip("/")):
                link = url                                  # same site only; one contact page at most
                break
        contact = None
        if link and not rp.can_fetch(bc.UA, link):
            contact = {"url": link, "skipped": "robots_disallowed"}
        elif link:
            time.sleep(self.PAUSE)
            contact_res = _fetch_public(link)
            got, final2, status2, err2 = contact_res[:4]
            if err2:
                contact = {"url": link, **err2}
            else:
                page2 = got
                headers = {**headers, **_fetch_headers(contact_res)}
                pages.append({"url": final2, "http_status": status2})
        out = {"url": site, "final_url": final, "domain": norm_domain(final) or norm_domain(site), "reachable": True,
               "http_status": status, "redirected": final.rstrip("/") != site.rstrip("/"),
               "robots_disallowed": False, "pages_fetched": pages,
               **analyze_website_html(page, final, headers, page2, final2)}
        if contact:
            out["contact_page"] = contact
        return out

    # ── 2. dossier ──
    @_guarded
    def dossier(self, id_code: str = "", name: str = "", city: str = "", include_procurement: bool = True,
                include_permits: bool = True, include_liens: bool = True, include_reportal: bool = True,
                probe_website: bool = True, refresh: bool = False, company_key: str = "") -> dict:
        """One company (ID code, a company_key of business_search, or name + city) with every enabled
        enrichment section."""
        t0 = time.monotonic()
        raw, name, city, key = str(id_code or "").strip(), _clean(name), _clean(city), _clean(company_key)
        if key.startswith("id:") and not raw:
            raw, key = key[3:].strip() or key, ""           # an 'id:…' key IS the ID code
        key = "" if raw else key                            # id_code wins over a key
        code = ""
        if norm_id_code(raw)[1] or (re.fullmatch(r"[\d\s-]+", name) and norm_id_code(name)[1]):
            return self._err("an 11-digit number is a natural person's personal number: the dossier takes the "
                             "9-digit ID code of a company only")
        if raw:
            code = norm_id_code(raw)[0]
            if not code or not re.fullmatch(r"[\d\s-]+", raw):
                return self._err("id_code must be the 9-digit ID code of a company")
        elif len(name) < 2 and not key:
            return self._err("give id_code (9 digits), company_key or name (+ city)")
        missing, skipped, prov, company, match, similar = [], [], [], None, None, {}

        def miss(section, source, reason, error_code):
            row = {"section": section, "source": source, "reason": _short(reason), "error_code": error_code}
            if row not in missing:
                missing.append(row)

        def early(**out):
            return _scrub({"found": False, **out, "missing_sections": missing, "skipped_sections": skipped,
                           "partial": bool(missing), "elapsed_seconds": round(time.monotonic() - t0, 2),
                           "warning": WARNING})

        query = {"id_code": code} if code else {"company_key": key} if key else {"name": name, "city": city}
        if self.business is None:
            miss("company", "business_search", "not configured", "not_configured")
            if not code:
                return early(query=query, note="the business sources are not configured: a name or a key cannot "
                                               "be resolved - call again with the 9-digit id_code")
        else:
            res = self.business.company(id_code=code, name=name, city=city, refresh=refresh,
                                        **({"company_key": key} if key else {}))
            if not isinstance(res, dict) or "error" in res:
                res = res if isinstance(res, dict) else {"error": "unexpected answer of the business sources"}
                return self._err(res["error"], res.get("error_code") or "http_error")
            for m in res.get("missing_sources") or []:
                miss("company", m.get("source"), m.get("reason") or "failed", m.get("error_code") or "http_error")
            query = res.get("query") or query
            if res.get("ambiguous"):
                return early(ambiguous=True, query=query, candidates=res.get("candidates", []),
                             note=res.get("note") or "several businesses match this name: nothing was guessed - "
                                                     "call again with the id_code, or with name + city")
            if res.get("found"):
                company, match = {k: res.get(k) for k in COMPANY_FIELDS}, res.get("match")
                similar = {k: res[k] for k in ("similar_candidates", "similar_note") if res.get(k)}
                code = norm_id_code(res.get("id_code"))[0] or code
                prov += [{"section": "company", "source": s.get("source"), "source_url": s.get("source_url")}
                         for s in res.get("sources") or [] if isinstance(s, dict)]
            elif not code:
                return early(query=query, candidates=res.get("candidates", []),
                             note=res.get("note") or "no source returned a business with this name - not proof "
                                                     "that it does not exist")
        cname = (company or {}).get("name") or (company or {}).get("legal_name") or ""
        website = (company or {}).get("website") or ""

        # ── jobs: one per host, each a short chain of wrapper calls ──
        jobs, off = {}, set()

        def job(key, wrapper, calls):
            if wrapper is None:
                off.add(key)
            else:
                jobs[key] = calls

        if code:
            job("companyinfo", self.companyinfo,
                [("card", lambda: self.companyinfo.company(id_code=code, history_limit=20))])
            job("geostat", self.geostat,
                [("card", lambda: self.geostat.company(id_code=code, representatives_limit=25))])
        else:
            skipped.append({"section": "governance", "reason": NEEDS_CODE})
        for section, flag, on in (("accounting", "include_reportal", include_reportal),
                                  ("procurement", "include_procurement", include_procurement),
                                  ("liens", "include_liens", include_liens),
                                  ("permits", "include_permits", include_permits),
                                  ("website_profile", "probe_website", probe_website)):
            if not on:
                skipped.append({"section": section, "reason": f"not requested ({flag}=false)"})
            elif not code and section in ("accounting", "procurement", "liens"):
                skipped.append({"section": section, "reason": NEEDS_CODE})
        if code and include_reportal:
            job("reportal", self.reportal,
                [("entity", lambda: self.reportal.entity(code)),
                 ("orders", lambda: self.reportal.sanction_orders(id_code=code, page_size=10)),
                 ("register", lambda: self.reportal.search_entities(query=code))])
        if code and include_procurement:
            job("eproc", self.eproc, [("tenders", lambda: self.eproc.search_tenders(supplier=code, page=1)),
                                      ("cmr", lambda: self.eproc.search_cmr(supplier=code, page=1))])
            job("procurement_lists", self.procurement_lists,
                [("black", lambda: self.procurement_lists.search(code, list_type="black")),
                 ("white", lambda: self.procurement_lists.search(code, list_type="white"))])
        if code and include_liens:
            job("liens", self.lien_registry, [("liens", lambda: self.lien_registry.search(id_code=code, page=1))])
        tcsa_on = include_permits and len(cname) >= 4
        if tcsa_on:
            job("tcsa", self.tcsa, [("cases", lambda: self.tcsa.permits_search(object_name=cname, limit=self.SAMPLE))])
        if probe_website and website:
            jobs["website"] = [("profile", lambda: self.web_profile(website, refresh=refresh))]
        outcomes = self._run(jobs)

        def take(section, key, part, soft=()):
            """The usable answer of one call, else None (+ a missing_sections row)."""
            source, url = SOURCES[key]
            if key in off:
                return miss(section, source, "not configured", "not_configured")
            if key not in jobs:
                return None
            state, val = outcomes.get(key, ("timeout", None))
            if state != "ok" or not isinstance(val, dict):
                return miss(section, source, f"timeout after {self._budget(key, jobs[key]):g}s", "timeout")
            r = val.get(part)
            if not isinstance(r, dict):
                return miss(section, source, f"unexpected result type {type(r).__name__}", "layout_changed")
            if "error" in r and r.get("error_code") not in soft:
                return miss(section, source, r["error"], r.get("error_code") or "http_error")
            if "error" not in r:
                prov.append({"section": section, "source": source,
                             "source_url": r.get("source_url") or r.get("entity_url") or r.get("url") or url})
            return r

        sections, sig = {}, set()
        ci = geo = None
        if code:
            ci, geo = take("governance", "companyinfo", "card"), take("governance", "geostat", "card")
            gov = {}
            if ci is not None:
                gov["companyinfo"] = self._companyinfo(ci)
            if geo is not None:
                gov["geostat"] = self._geostat(geo)
                sig |= {s for s, on in (("is_active", geo.get("active") is True), ("has_phone", geo.get("phone")),
                                        ("has_email", geo.get("email"))) if on}
            if gov:
                sections["governance"] = gov
        if "reportal" in jobs or "reportal" in off:
            acc = self._accounting(lambda part, soft=(): take("accounting", "reportal", part, soft))
            if acc:
                sections["accounting"] = acc
                sig |= {s for s, on in (("saras_reporting_entity", acc.get("found")),
                                        ("saras_sanctions_present", acc.get("sanction_orders_total"))) if on}
        if code and include_procurement:
            proc = self._procurement(lambda key, part, soft=(): take("procurement", key, part, soft))
            if proc:
                sections["procurement"] = proc
                sig |= {s for s, on in (("active_procurement_supplier", proc.get("tenders_total") or proc.get("cmr_total")),
                                        ("procurement_blacklisted", proc.get("blacklisted")),
                                        ("procurement_whitelisted", proc.get("whitelisted"))) if on}
        if code and include_liens:
            li = take("liens", "liens", "liens")
            if li is not None:
                sections["liens"] = {"total": li.get("total"), "source_url": li.get("source_url"),
                                     "items": [_slim(i, ()) for i in (li.get("items") or [])[:self.SAMPLE]],
                                     "note": "current liens only - an empty result is not proof that none ever existed"}
                sig |= {"has_liens"} if li.get("total") or li.get("items") else set()
        if include_permits:
            per = {}
            pc = take("permits", "companyinfo", "card") if code else None
            if pc is not None and pc.get("found"):
                rows = pc.get("construction_permits") or []
                rows = rows if isinstance(rows, list) else [rows]
                per["companyinfo"] = {"total": len(rows), "items": [_slim(r) for r in rows[:self.SAMPLE]],
                                      "source_url": pc.get("source_url"), "match": "id_confirmed"}
                sig |= {"has_permits"} if rows else set()
            ts = take("permits", "tcsa", "cases") if tcsa_on else None
            if ts is not None:
                per["tcsa"] = {"total": ts.get("total"), "source_url": ts.get("url") or SOURCES["tcsa"][1],
                               "match": "name_only", "searched_object_name": cname,
                               "items": [{**_slim(i), "match": "name_only"} for i in (ts.get("items") or [])[:self.SAMPLE]],
                               "note": "matched by the object's NAME only: not proof that the case is this company's"}
                sig |= {"possible_permits_name_match"} if ts.get("total") or ts.get("items") else set()
            if per:
                sections["permits"] = per
            elif not code and not tcsa_on:
                skipped.append({"section": "permits", "reason": "needs the ID code or a name of 4+ characters"})
        gaps = []
        if probe_website and not website:
            sections["website_profile"] = {"has_website": False, "reachable": False, "gaps": ["no_website"]}
        elif probe_website:
            wp = take("website_profile", "website", "profile")
            if wp is not None:
                sections["website_profile"] = {"has_website": True, **{k: v for k, v in wp.items() if k != "warning"}}
        gaps = list((sections.get("website_profile") or {}).get("gaps") or ([] if website else ["no_website"]))
        contacts = (sections.get("website_profile") or {}).get("contacts") or []
        sig |= {s for s, on in (
            ("has_id_code", code), ("has_website", website),
            ("has_phone", (company or {}).get("phones") or any(c.get("type") == "phone" for c in contacts)),
            ("has_email", (company or {}).get("emails") or any(c.get("type") == "email" for c in contacts)),
            ("has_socials", (company or {}).get("socials") or any(c.get("type") == "social" for c in contacts))) if on}
        found = bool(company) or any((gov_src or {}).get("found") for gov_src in (ci, geo))
        out = {"found": found, "match": match, "query": query, "id_code": code, "company": company, **similar,
               **sections,
               "digital_gaps": gaps, "activity_signals": sorted(sig),
               "provenance": [p for i, p in enumerate(prov) if p not in prov[:i]],
               "sources_relied_on_count": len({p["source"] for p in prov if p.get("source")}),
               "missing_sections": missing, "skipped_sections": skipped, "partial": bool(missing),
               "elapsed_seconds": round(time.monotonic() - t0, 2), "warning": WARNING}
        if not company:
            out["note"] = ("the business sources returned no company for this ID code; the registers that can be "
                           "read by ID code were still asked - `found: false` is not proof that it does not exist")
        return _scrub(out)

    def _run(self, jobs: dict) -> dict:
        """Every job in its own thread (one job = one host, its calls one after another)
        -> {key: ("ok", {part: result}) | ("timeout", None)}. An exception becomes that part's error."""
        def chain(calls):
            out = {}
            for part, fn in calls:
                try:
                    out[part] = fn()
                except Exception as e:  # noqa: BLE001 - reported per section, never propagated
                    out[part] = {"error": f"{type(e).__name__}: {e}", "error_code": "internal_error"}
            return out

        outcomes = {}
        if jobs:
            ex = ThreadPoolExecutor(max_workers=len(jobs), thread_name_prefix="dossier")
            futs = [ex.submit(lambda k=k, c=c: outcomes.__setitem__(
                k, _run_with_timeout(lambda: chain(c), self._budget(k, c)))) for k, c in jobs.items()]
            wait(futs, timeout=max(self._budget(k, c) for k, c in jobs.items()) + 2)
            ex.shutdown(wait=False)
        return outcomes

    def _budget(self, key: str, calls: list) -> float:
        """Seconds allowed to one job: the per-call timeout times its calls (a website = up to 3 fetches)."""
        return self.timeout * (2 if key == "website" else len(calls))

    # ── section builders (whitelists: nothing is passed through unseen) ──
    @staticmethod
    def _companyinfo(c: dict) -> dict:
        if not c.get("found"):
            return {"found": False, "note": c.get("note", "")}
        out = {k: c.get(k) for k in ("found", "name", "legal_form", "status", "company_status", "registered",
                                     "address", "email", "data_as_of", "source_url")}
        out["current_persons"] = [{k: p.get(k) for k in ("name", "role", "share")}
                                  for p in c.get("current_persons") or [] if isinstance(p, dict)][:25]
        out["shareholders"] = _drop_ids(c.get("shareholders") or [])
        out["owns"], out["owns_total"] = _drop_ids(c.get("owns") or []), c.get("owns_total")
        br = c.get("business_registry")
        if isinstance(br, dict) and br:
            out["business_registry"] = {k: br.get(k) for k in (
                "status", "size", "activity", "activityCode", "region", "ownershipForm", "asOfDate")}
        elif br:
            out["business_registry"] = _drop_ids(br)

        def _priv_count(count_key: str, list_key: str) -> int:
            n = c.get(count_key)
            if isinstance(n, (int, float)) and not isinstance(n, bool):
                return int(n)
            return _count_or_value(c.get(list_key))

        out["counts"] = {k: _count(c.get(k)) for k in (
            "sanctions", "indirect_sanctions", "procurement_blacklist", "procurement_warning_list",
            "asset_declarations", "linked_officials", "mining_licenses", "construction_permits",
            "financial_reports")}
        out["counts"].update(
            beneficiaries=_count_or_value(c.get("beneficiaries")),
            manufactured_georgia=_count_or_value(c.get("manufactured_in_georgia")),
            privatization=_priv_count("privatization_count", "privatization"),
            direct_privatization=_priv_count("direct_privatization_count", "direct_privatization"))
        out["note"] = "monthly mirror of the NAPR registry (see data_as_of): confirm with an official extract"
        return out

    @staticmethod
    def _geostat(g: dict) -> dict:
        if not g.get("found"):
            return {"found": False}
        out = {k: g.get(k) for k in ("found", "name", "legal_form", "active", "size", "activity", "ownership",
                                     "legal_address", "legal_region", "actual_address", "registered", "last_change",
                                     "phone", "email", "web", "source_url", "cite")}
        out["representatives"] = [{k: r.get(k) for k in ("name", "position", "as_of")}
                                  for r in g.get("representatives") or [] if isinstance(r, dict)]
        out["representatives_total"] = g.get("representatives_total")
        out["name_history_count"], out["address_history_count"] = _count(g.get("name_history")), _count(g.get("address_history"))
        out["note"] = "statistical register - the legal register is NAPR"
        return out

    def _accounting(self, take) -> dict:
        ent, orders, reg = take("entity", ("not_found",)), take("orders"), take("register")
        out = {}
        if ent is not None:
            years = [y for y in ent.get("years") or [] if isinstance(y, int)]
            found = "error" not in ent
            out.update(found=found, filings_count=len(years), latest_year=max(years) if years else None,
                       years=years[:15], entity_url=ent.get("entity_url"), auditor=None,
                       reports_note="the report files themselves need a reportal.ge login")
            if not found:
                out["note"] = "reportal.ge has no reporting entity with this ID code"
            audit = ent.get("audit") if isinstance(ent.get("audit"), dict) else {}
            firms = [{"statement": col, **{k: a.get(k) for k in ("report_year", "firm_name", "firm_id_code",
                                                                 "pie_audit_authorized")}}
                     for col, a in audit.items() if isinstance(a, dict) and a.get("firm_name")]
            if firms:
                out["auditor"] = firms[0] if len(firms) == 1 else firms
        if reg is not None:
            row = next((i for i in reg.get("items") or [] if isinstance(i, dict) and i.get("match") == "id_confirmed"), None)
            out["category"] = row.get("category") if row else None
            out.setdefault("found", bool(row))
        if orders is not None:
            out["sanction_orders_total"] = orders.get("total") if orders.get("total") is not None else len(orders.get("items") or [])
            out["sanction_orders"] = [{k: o.get(k) for k in ("order_id", "report_year", "published_on", "served_on",
                                                             "sanction", "sanction_key", "pdf_url")}
                                      for o in (orders.get("items") or [])[:self.SAMPLE] if isinstance(o, dict)]
            out["sanction_orders_note"] = ("served_on is the site's deemed-service date (publication + 10 days); the "
                                           "fine amount is in the order PDF (reportal_sanction_order)")
        return out

    def _procurement(self, take) -> dict:
        out = {}
        tenders, cmr = take("eproc", "tenders", ("not_found",)), take("eproc", "cmr")
        if tenders is not None and "error" in tenders:
            out.update(tenders_total=0, tenders_sample=[],
                       tenders_note="not registered as a supplier in the e-procurement system")
        elif tenders is not None:
            out.update(tenders_total=tenders.get("total") or 0,
                       tenders_sample=[_slim(i) for i in (tenders.get("items") or [])[:self.SAMPLE]],
                       tenders_note="tenders this supplier took part in (not only the ones it won); 4 per page")
        if cmr is not None:
            out.update(cmr_total=cmr.get("total") or 0,
                       cmr_sample=[_slim(i) for i in (cmr.get("items") or [])[:self.SAMPLE]])
        for part, flag in (("black", "blacklisted"), ("white", "whitelisted")):
            res = take("procurement_lists", part)
            if res is None:
                continue
            hits = [i for i in res.get("items") or [] if isinstance(i, dict) and i.get("match") == "id_confirmed"]
            out[flag] = True if hits else (False if res.get("complete", True) else None)
            out[flag + "_entries"] = [{k: h.get(k) for k in ("title", "url", "date") if h.get(k)} for h in hits[:3]]
            if out[flag] is None:
                out[flag + "_note"] = "the list was not read completely: not found here is not proof"
        return out


if __name__ == "__main__":
    from procurement_api import EProcurementAPI
    from property_permits_api import TcsaAPI
    from registries_api import CompanyInfoAPI, GeostatRegisterAPI, LienRegistryAPI, ProcurementListsAPI
    from reportal_api import ReportalAPI
    from business_api import load_adapters

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    geo_api, ci_api = GeostatRegisterAPI(), CompanyInfoAPI()
    bd = BusinessDossier(business=BusinessSearch(adapters=load_adapters(), geostat=geo_api, companyinfo=ci_api),
                         geostat=geo_api, companyinfo=ci_api, reportal=ReportalAPI(), eproc=EProcurementAPI(),
                         procurement_lists=ProcurementListsAPI(), lien_registry=LienRegistryAPI(), tcsa=TcsaAPI(),
                         timeout=40)
    d = bd.dossier(id_code=sys.argv[1] if len(sys.argv) > 1 else "204378869")
    if "error" in d:
        print("FAILED", d.get("error_code"), d["error"])
        sys.exit(1)
    comp = d.get("company") or {}
    print(f"found={d['found']} {comp.get('name')} | {d.get('id_code')} | {comp.get('website')} | {d['elapsed_seconds']} s")
    for sec in ("governance", "accounting", "procurement", "permits", "liens", "website_profile"):
        body = d.get(sec)
        print(f"CHECK {sec}: " + ("-" if body is None else ", ".join(
            f"{k}={v if not isinstance(v, (list, dict)) else len(v)}" for k, v in list(body.items())[:9])))
    print("digital_gaps:", d["digital_gaps"])
    print("activity_signals:", d["activity_signals"])
    print("sources relied on:", d["sources_relied_on_count"], sorted({p["source"] for p in d["provenance"]}))
    for m in d["missing_sections"]:
        print(f"  MISSING {m['section']} / {m['source']}: {m['error_code']} {m['reason']}")
    for s in d["skipped_sections"]:
        print(f"  skipped {s['section']}: {s['reason']}")
    print("\nRESULT:", "OK" if d["found"] and not d["partial"] else "PARTIAL" if d["found"] else "FAILED")
    sys.exit(0 if d["found"] else 1)
