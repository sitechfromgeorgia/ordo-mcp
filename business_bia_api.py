#!/usr/bin/env python3
"""
business_bia_api.py — bia.ge: BIA / Business Information Agency (Georgia)
=========================================================================
Read-only adapter for the public anonymous pages of bia.ge, Georgia's large
business-information directory (28 top categories / 1,463 subcategories,
~80,000 active companies, checked 2026-12-21).

IMPORTANT — Tier 2 opt-in source
  bia.ge robots.txt allows /Company/..., /Home/... and /Shared/... and disallows
  /Admin, /Login, /Cart, /Products, /Orders, /Checkout, /GoogleMap, /Contact.
  Its Terms §2.1 forbids automated browsing/downloading and creating a database
  from the site.  The owner therefore made this source Tier 2, opt-in only
  (DEFAULT = False; callers must pass sources=["bia"]).  This adapter never logs
  in, never requests the disallowed paths, never touches the gated management /
  marketing / finance / PR tabs, the contact form, ratings, favorites or the
  analytics visit logger, and keeps requests modest: serial, paced >= 2 s,
  page 1 / 10 cards per call, no page loops, PageLimit 500 is never requested.

Public endpoints (all anonymous, no credentials):
  GET  /Company/IndustryCategories          top categories (27; category 89 only on home)
  GET  /                                    home categories (adds 89)
  GET  /EN/Company/IndustryCategories + /EN English labels
  GET  /Company/IndustryCategory/{catId}    subcategories for a top category
  GET  /Company/Industry/{subId}            subcategory listing (Filter.PageNumber/Limit)
  POST /Company/Industry?ServiceCategoryId={catId}
                                            category-wide listing (all Subcategories selected)
  POST /Company/Search                      anonymous search + category filter + paging
                                            (ephemeral http.cookiejar + __RequestVerificationToken)
  GET  /Company/{id}                        company profile (KA page; parser also reads EN labels)

Taxonomy
  Top-level BIA category ids are non-contiguous; they are parsed dynamically
  from /Company/IndustryCategories + home (89) and cached per adapter instance.
  A canonical CATEGORIES slug maps to a broad top-level BIA category id via
  CATEGORY_MAP (only verified sensible mappings; the BIA category is wider than
  the canonical slug).  category= accepts:
    * a canonical slug from CATEGORY_MAP            -> top-category-wide listing
    * a numeric top-category id (56..89)            -> validated against the live index
    * an exact top-category name (ka or EN)         -> validated against the live index
    * a numeric subcategory id (> 89, or not top)   -> GET /Company/Industry/{id}
    * "{catId}:{subId}"                             -> subcategory listing with ServiceCategoryId
  city= is not available anonymously: it exists only in the login-gated
  AdvancedSearch, so search(city=...) returns _na(...) honestly.

Result notes
  search() returns the BusinessSource contract dict plus "pages" and "limit".
  company(source_id) returns {"found": True, **record_fields, "extra": {...}}
  (see the docstring of BiaSource for the exact "extra" shape; lists of
  branches / service centers / tender history are capped with *_total and
  *_truncated flags; never emits an 11-digit personal number).
"""

import html as _html
import http.cookiejar
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from business_common import (CATEGORIES, CITIES, BusinessSource, looks_like_challenge, norm_city, norm_website,
                             record, resolve_category)

CHECKED = "2026-12-21"

_PERSONAL_NO = re.compile(r"(?<![\d+])\d{11}(?!\d)")
_SITE = "https://www.bia.ge"

TIER2_NOTE = ("Tier 2 opt-in source (DEFAULT=False, explicit sources=['bia'] only): BIA ToS §2.1 forbids automated "
              "browsing/downloading and database copying; keep calls modest, one page of 10 per request, no loops.")


# ── small parsing helpers ───────────────────────────────────────
def _text(fragment) -> str:
    """Visible text of an HTML fragment (tags dropped, entities unescaped, whitespace collapsed)."""
    s = re.sub(r"<[^>]+>", " ", str(fragment or ""))
    return " ".join(_html.unescape(s).replace("\xa0", " ").split())


def _attr(value) -> str:
    return _html.unescape(str(value or "")).strip()


def _attrs(tag) -> dict:
    """Attributes of one HTML start tag (or attribute string) -> {lower-case name: unescaped value}."""
    out = {}
    for m in re.finditer(r'([A-Za-z_:][-A-Za-z0-9_:.]*)\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s>]+))', str(tag or "")):
        val = next(g for g in m.groups()[1:] if g is not None)
        out[m.group(1).lower()] = _attr(val)
    return out


def _int_count(value):
    s = re.sub(r"[^\d]", "", str(value or ""))
    return int(s) if s else None


def _span_matches(html, cls) -> list:
    """All <span class="... cls ...">inner</span> -> [(start, end, inner, attrs)]; class is a whole token."""
    out = []
    for m in re.finditer(r"<span\b([^>]*)>(.*?)</span>", html or "", re.S | re.I):
        attrs = _attrs(m.group(1))
        if cls in (attrs.get("class") or "").split():
            out.append((m.start(), m.end(), m.group(2), attrs))
    return out


def _meta_og_url(html) -> str:
    for m in re.finditer(r"<meta\b[^>]*>", html or "", re.I):
        a = _attrs(m.group(0))
        if (a.get("property") or a.get("name") or "").lower() == "og:url":
            return a.get("content", "")
    return ""


def _page_title(html) -> str:
    m = re.search(r"<title\b[^>]*>(.*?)</title>", html or "", re.S | re.I)
    return _text(m.group(1)) if m else ""


def _is_soft_error(html) -> bool:
    og = _meta_og_url(html).lower()
    if "/home/errorpage" in og or "aspxerrorpath=" in og:
        return True
    return False


def _page_no(page):
    if isinstance(page, bool):
        return None
    if isinstance(page, float) and not page.is_integer():
        return None
    try:
        p = int(page)
    except (TypeError, ValueError):
        return None
    return p if p >= 1 else None


def _iso_date(raw) -> str:
    s = _text(raw).strip()
    if not s:
        return ""
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m:
        return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    return m.group(1) if m else s


_PLACEHOLDERS = frozenset(("", "-", "—", "–", "n/a", "none", "no", "not available", "not applicable",
                           "არ აქვს", "არ არის", "არ არის მითითებული", "არ აქვს ინფორმაცია"))


def _is_placeholder(text) -> bool:
    return _text(text).strip(" .:;,").lower() in _PLACEHOLDERS


def _scrub_obj(value):
    if isinstance(value, str):
        return _PERSONAL_NO.sub("[number withheld]", value)
    if isinstance(value, list):
        return [_scrub_obj(x) for x in value]
    if isinstance(value, tuple):
        return tuple(_scrub_obj(x) for x in value)
    if isinstance(value, dict):
        return {k: _scrub_obj(v) for k, v in value.items()}
    return value


def _top_level_items(html) -> list:
    """Inner HTML of every top-level <li> in an HTML fragment (nested lists stay inside their item)."""
    out, depth, start = [], 0, None
    for m in re.finditer(r"<(/?)li\b[^>]*>", html or "", re.I):
        if not m.group(1):
            if depth == 0:
                start = m.end()
            depth += 1
        elif depth > 0:
            depth -= 1
            if depth == 0 and start is not None:
                out.append(html[start:m.start()])
                start = None
    return out


def _outer_ul(chunk) -> str:
    """Inner HTML of the first data-list <ul> (or any <ul>) in a fragment, honouring nesting."""
    if not chunk:
        return ""
    m = re.search(r"<ul\b[^>]*class=[\"'][^\"']*\bdata-list\b[^\"']*[\"'][^>]*>", chunk, re.I) or \
        re.search(r"<ul\b[^>]*>", chunk, re.I)
    if not m:
        return ""
    depth, pos, start = 1, m.end(), m.end()
    for t in re.finditer(r"<(/?)ul\b[^>]*>", chunk[m.end():], re.I):
        if t.group(1):
            depth -= 1
            if depth == 0:
                return chunk[start:m.end() + t.start()]
        else:
            depth += 1
    return chunk[start:]


def _list_from_chunk(chunk) -> list:
    inner = _outer_ul(chunk)
    if not inner:
        return []
    out = []
    for item in _top_level_items(inner):
        txt = _text(item).strip(" ;,")
        if txt and not _is_placeholder(txt) and txt not in out:
            out.append(txt)
    return out


def _span_value(chunk) -> str:
    if not chunk:
        return ""
    spans = _span_matches(chunk, "data-list")
    if not spans:
        return ""
    val = _text(spans[0][2]).strip(" ;,")
    return "" if _is_placeholder(val) else val


def _links_in_chunk(chunk, kind: str) -> list:
    """Links of /Company/IndustryCategory/{id} (kind='category') or /Company/Industry/{id} ('service')."""
    needle = r"/Company/IndustryCategory/(\d+)" if kind == "category" else r"/Company/Industry/(\d+)"
    out, seen = [], set()
    for m in re.finditer(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', chunk or "", re.S | re.I):
        href = _attr(m.group(1))
        mm = re.search(needle, href)
        if not mm:
            continue
        name = _text(m.group(2)).strip(" ;,")
        cid = int(mm.group(1))
        if name and cid not in seen:
            seen.add(cid)
            out.append({"id": cid, "name": name})
    return out


def _norm_label(text) -> str:
    s = _text(text).replace("’", "'").replace("‘", "'").strip()
    return s.rstrip(":").strip().lower()


def _find_chunk(label_map, names):
    for name in names:
        key = _norm_label(name)
        if key in label_map:
            return label_map[key]
    return None


def _find_chunk_contains(label_map, needle):
    needle = needle.lower()
    for key, chunk in label_map.items():
        if needle in key:
            return chunk
    return None


# ── detail-page helpers ─────────────────────────────────────────
def _about_section(html) -> str:
    m = re.search(r"<[A-Za-z]+\b[^>]*\bid=[\"']tpAboutCompany[\"'][^>]*>", html or "", re.I)
    if not m:
        return ""
    start = m.end()
    end_m = re.search(r"<[A-Za-z]+\b[^>]*\bid=[\"']tpManagement[\"']", html[start:], re.I)
    if end_m:
        return html[start:start + end_m.start()]
    end_m = re.search(r"<[A-Za-z]+\b[^>]*\bid=[\"']ContactsBox[\"']", html[start:], re.I)
    if end_m:
        return html[start:start + end_m.start()]
    return html[start:]


def _label_chunks(about) -> dict:
    spans = _span_matches(about, "data-title")
    out = {}
    for i, (start, end, inner, _attrs_dict) in enumerate(spans):
        label = _norm_label(_text(inner))
        if not label or label in out:
            continue
        chunk_end = spans[i + 1][0] if i + 1 < len(spans) else len(about)
        out[label] = about[end:chunk_end]
    return out


def _parse_nace(chunk) -> list:
    out = []
    for raw in _list_from_chunk(chunk):
        m = re.match(r"^(.*?)\s*\(([0-9][0-9.]*)\)\s*$", raw)
        if m:
            out.append({"name": m.group(1).strip(), "code": m.group(2).strip()})
        else:
            out.append({"name": raw, "code": ""})
    return out


def _contact_kind(label) -> str:
    l = _norm_label(label)
    if any(x in l for x in ("ტელ", "phone", "tel", "მობ")):
        return "phones"
    if any(x in l for x in ("ელ-ფოსტ", "mail")):
        return "emails"
    if any(x in l for x in ("ვებ", "website", "web site", "web-page", "site", "url")):
        return "websites"
    if any(x in l for x in ("facebook", "instagram", "linkedin", "youtube", "twitter", "social")):
        return "socials"
    return ""


def _split_contact_values(raw) -> list:
    out = []
    for part in re.split(r"\s*,\s*", _text(raw)):
        part = part.strip(" ,;")
        if part and not _is_placeholder(part):
            out.append(part)
    return out


def _parse_branch(inner) -> dict:
    title_spans = _span_matches(inner, "sub-data-title")
    label = _text(title_spans[0][2]).strip() if title_spans else _text(inner).strip()
    label = label.rstrip(";")
    name, address = label, ""
    parts = re.split(r"\s+-\s+", label, maxsplit=1)
    if len(parts) == 2:
        name, address = parts[0].strip(), parts[1].strip()
    working_hours = []
    contacts = {"phones": [], "emails": [], "websites": [], "socials": []}
    markers = _span_matches(inner, "sub-data-list-title")
    for i, (_s, e, raw_title, _a) in enumerate(markers):
        end = markers[i + 1][0] if i + 1 < len(markers) else len(inner)
        body = inner[e:end]
        title = _norm_label(raw_title)
        if "სამუშაო" in title or "working" in title:
            working_hours = _list_from_chunk(body)
        elif "საკონტაქტო" in title or "contact" in title:
            pairs = _span_matches(body, "sub-data-title")
            for j, (_ps, pe, raw_label, _pa) in enumerate(pairs):
                value_end = pairs[j + 1][0] if j + 1 < len(pairs) else len(body)
                kind = _contact_kind(raw_label)
                if not kind:
                    continue
                val = _text(body[pe:value_end]).strip(" ;,")
                if not val or _is_placeholder(val):
                    continue
                for v in _split_contact_values(val):
                    if v not in contacts[kind]:
                        contacts[kind].append(v)
    return {"label": label, "name": name, "address": address,
            "working_hours": working_hours, "contacts": contacts}


def _parse_tender_item(inner) -> dict:
    raw_lines = re.split(r"<br\s*/?>", inner or "", flags=re.I)
    lines = [_text(x).strip() for x in raw_lines]
    period, name, cats = "", "", []
    for line in lines:
        if not line:
            continue
        if re.match(r"^(პერიოდი|period)\s*:", line, re.I):
            period = re.sub(r"^(?:პერიოდი|period)\s*:\s*", "", line, flags=re.I).strip()
        elif re.match(r"^(დასახელება|name|title)\s*:", line, re.I):
            name = re.sub(r"^(?:დასახელება|name|title)\s*:\s*", "", line, flags=re.I).strip()
        elif re.match(r"^(კატეგორია|category)\s*:", line, re.I):
            rest = re.sub(r"^(?:კატეგორია|category)\s*:\s*", "", line, flags=re.I).strip()
            if rest and not _is_placeholder(rest):
                cats.append(rest)
        elif line.startswith(("●", "•", "·")):
            c = line.lstrip("●•· ").strip()
            if c and c not in cats:
                cats.append(c)
    start, end = "", ""
    parts = re.split(r"\s+-\s+", period, maxsplit=1)
    if len(parts) == 2:
        start, end = _iso_date(parts[0]), _iso_date(parts[1])
    return {"period": period, "start": start, "end": end, "name": name, "categories": cats}


def _contact_values(cell_html) -> list:
    out = []
    for raw in re.split(r"<br\s*/?>", cell_html or "", flags=re.I):
        txt = _text(raw).strip(" ,;")
        if not txt or _is_placeholder(txt):
            continue
        for v in re.split(r"\s*,\s*", txt):
            v = v.strip(" ,;")
            if v and not _is_placeholder(v) and v not in out:
                out.append(v)
    return out


def _parse_contacts_box(html) -> dict:
    out = {"address": "", "phones": [], "websites": [], "emails": []}
    box = re.search(r"<div\b[^>]*\bid=[\"']ContactsBox[\"'][^>]*>", html or "", re.I)
    if not box:
        return out
    tbl = re.search(r"<table\b[^>]*class=[\"'][^\"']*\bbody\b[^\"']*[\"'][^>]*>(.*?)</table>",
                    html[box.end():], re.S | re.I)
    if not tbl:
        return out
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", tbl.group(1), re.S | re.I):
        label = ""
        for im in re.finditer(r"<img\b[^>]*>", row, re.I):
            a = _attrs(im.group(0))
            if a.get("data-title"):
                label = a["data-title"]
                break
        if not label:
            continue
        cell_m = re.search(r"<td\b[^>]*class=[\"'][^\"']*\bdata-list\b[^\"']*[\"'][^>]*>(.*?)</td>",
                           row, re.S | re.I)
        cell = cell_m.group(1) if cell_m else ""
        l = _norm_label(label)
        if l in ("მისამართი", "address"):
            val = _text(cell).strip(" ,;")
            if val and not _is_placeholder(val):
                out["address"] = val
        elif l in ("ტელეფონი", "phone", "ტელ", "ტელ."):
            for v in _contact_values(cell):
                if v not in out["phones"]:
                    out["phones"].append(v)
        elif l in ("ვებ-საიტი", "website", "web site", "ვებგვერდი"):
            for v in _contact_values(cell):
                if v not in out["websites"]:
                    out["websites"].append(v)
        elif l in ("ელ-ფოსტა", "email", "e-mail"):
            for v in _contact_values(cell):
                if v not in out["emails"]:
                    out["emails"].append(v)
    return out


def _topbar_socials(html) -> list:
    m = re.search(r"<div\b[^>]*\bid=[\"']ContactsTopBar[\"'][^>]*>(.*?)</div>", html or "", re.S | re.I)
    if not m:
        return []
    out = []
    for hm in re.finditer(r"<a\b[^>]*href=[\"']([^\"']+)[\"']", m.group(1), re.I):
        href = _attr(hm.group(1))
        if href and href not in out and not href.lower().startswith(("javascript:", "#")):
            out.append(href)
    return out


def _logo_url(html) -> str:
    m = re.search(r"<div\b[^>]*\bid=[\"']LogoImageUploaderBox[\"'][^>]*>", html or "", re.I)
    if not m:
        return ""
    a = _attrs(m.group(0))
    if "empty" in (a.get("class") or "").split():
        return ""
    style = a.get("style") or ""
    um = re.search(r"url\(\s*['\"]?([^'\")]+)['\"]?\s*\)", style, re.I)
    return um.group(1).strip() if um else ""


def _profile_fill(html) -> str:
    for m in re.finditer(r"<div\b[^>]*\bid=[\"']CompanyFillingStars[\"'][^>]*>", html or "", re.I):
        a = _attrs(m.group(0))
        if a.get("data-title"):
            return a["data-title"].strip()
    return ""


def _last_updated(html) -> str:
    m = re.search(r"<div\b[^>]*\bid=[\"']LastUpdateDate[\"'][^>]*>(.*?)</div>", html or "", re.S | re.I)
    if not m:
        return ""
    txt = _text(m.group(1))
    dm = re.search(r"(\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})", txt)
    return _iso_date(dm.group(1)) if dm else txt


def _trademarks(html, about) -> list:
    out = []
    m = re.search(r"<ul\b[^>]*\bid=[\"']TrademarksListBox[\"'][^>]*>(.*?)</ul>", about or html or "", re.S | re.I)
    if m:
        for item in _top_level_items(m.group(1)):
            t = _text(item).strip(" ;,")
            if t and not _is_placeholder(t) and t not in out:
                out.append(t)
    if not out:
        box = re.search(r"<div\b[^>]*\bid=[\"']TrademarksBox[\"'][^>]*>(.*?)</div>", html or "", re.S | re.I)
        if box:
            for _s, _e, inner, _a in _span_matches(box.group(1), "list-item"):
                t = _text(inner).strip(" ;,")
                if t and not _is_placeholder(t) and t not in out:
                    out.append(t)
    return out


def _parse_top_categories(html, lang="ka") -> list:
    out, seen = [], set()
    for m in re.finditer(r"<a\b([^>]*)>(.*?)</a>", html or "", re.S | re.I):
        a = _attrs(m.group(1))
        mm = re.search(r"/Company/IndustryCategory/(\d+)", a.get("href", ""))
        if not mm:
            continue
        cid = int(mm.group(1))
        inner = m.group(2)
        tm = re.search(r"<span\b[^>]*class=[\"'][^\"']*\btitle-text\b[^\"']*[\"'][^>]*>(.*?)</span>",
                       inner, re.S | re.I)
        name = _text(tm.group(1)) if tm else ""
        if not name or cid in seen:
            continue
        seen.add(cid)
        count = None
        for im in re.finditer(r"<span\b[^>]*class=[\"'][^\"']*\binfo-text\b[^\"']*[\"'][^>]*>(.*?)</span>",
                              inner, re.S | re.I):
            c = _int_count(_text(im.group(1)))
            if c is not None:
                count = c
                break
        url = _SITE + ("/EN" if lang == "en" else "") + f"/Company/IndustryCategory/{cid}"
        out.append({"id": cid, "name": name, "count": count, "url": url})
    return out


def _parse_search_form(html):
    inner = None
    for fm in re.finditer(r"<form\b([^>]*)>(.*?)</form>", html or "", re.S | re.I):
        if (_attrs(fm.group(1)).get("id") or "").strip() == "CompaniesFormBox":
            inner = fm.group(2)
            break
    if inner is None:
        return None
    labels = {}
    for li in re.findall(r'<li\b[^>]*class=["\'][^"\']*\blist-row\b[^"\']*["\'][^>]*>(.*?)</li>',
                         inner, re.S | re.I):
        ids = []
        for im in re.finditer(r"<input\b[^>]*>", li, re.I):
            a = _attrs(im.group(0))
            if re.match(r"^ServiceCategories\[\d+\]\.Id$", a.get("name", "")):
                ids.append(a.get("value", ""))
        if not ids:
            continue
        span = _span_matches(li, "from-right")
        name = _text(span[0][2]) if span else ""
        for cid in ids:
            labels[cid] = name
    token, cats = "", []
    for im in re.finditer(r"<input\b[^>]*>", inner, re.I):
        a = _attrs(im.group(0))
        nm = a.get("name", "")
        if nm == "__RequestVerificationToken" and not token:
            token = a.get("value", "")
        cm = re.match(r"^ServiceCategories\[(\d+)\]\.Id$", nm)
        if cm:
            idx = int(cm.group(1))
            cid = a.get("value", "")
            cats.append({"index": idx, "id": cid, "name": labels.get(cid, "")})
    return {"token": token, "categories": cats}


def _login_url(url) -> bool:
    try:
        path = urllib.parse.urlsplit(str(url or "")).path.lower()
    except ValueError:
        return False
    return "/account/login" in path or path.rstrip("/").endswith("/login") or "/login/" in path


def _looks_like_login(url, html) -> bool:
    if _login_url(url):
        return True
    text = html or ""
    if "CompaniesFormBox" in text:
        return False
    return bool(re.search(r'<form\b[^>]*action=["\'][^"\']*/Account/Login', text, re.I))


class _BiaNoLoginRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect to the login page; lets the adapter report blocked/login_required."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _login_url(newurl):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


# ══════════════════════════════════════════════════════════════
# BiaSource
# ══════════════════════════════════════════════════════════════
class BiaSource(BusinessSource):
    """bia.ge — the Business Information Agency business directory (Tier 2 opt-in, anonymous HTML).

    search(category="", city="", query="", page=1):
      * city != ""  -> {"not_applicable": True, ...} (city/region filtering exists only behind login)
      * query != "" -> anonymous cookie-jar POST /Company/Search (company text or 9-digit company ID code;
                       category (top-level only) checked via ServiceCategories[i].Checked=true; page via
                       Filter.PageNumber/Filter.PageLimit=10)
      * query == "" and category != "" -> GET /Company/Industry/{subId} or category-wide
                       POST /Company/Industry?ServiceCategoryId={catId} (all Subcategories selected)
      * neither -> bad_input error.
      Result keys: items (record()), total (int|None), page, pages, limit, has_more, source, source_url,
      applied {"category","city","query"}, not_applied, note (includes the Tier 2 legal warning).
      If page > pages (bia.ge clamps server-side), returns items=[] with a note; no re-fetch.
      Unknown annotation category text -> _na(reason).

    company(source_id) -> {"found": False, source, source_id, source_url} for soft 404 /
      {"found": True, **record_fields, "extra": {exact keys below}}:
        extra = {
          "trademarks": [str], "brands": [str],
          "registration_number": str, "registered": ISO date str ("" if absent),
          "registration_authority": str, "status": str,
          "working_hours": [str], "products_services": [str],
          "categories_ids": [int],
          "subcategories": [{"id": int, "name": str}],
          "nace_2004": [{"name": str, "code": str}], "nace_2016": [{"name": str, "code": str}],
          "branches": [branch], "branches_total": int, "branches_truncated": bool,
          "service_centers": [branch], "service_centers_total": int, "service_centers_truncated": bool,
          "tender_status": str,
          "tender_history": [{"period": str, "start": ISO, "end": ISO, "name": str, "categories": [str]}],
          "tender_history_total": int, "tender_history_truncated": bool, "tender_history_status": str,
          "last_updated": ISO date str, "logo": str, "suspended": bool,
          "profile_fill": str, "contact_address": str, "websites": [normalised URL str],
        }
        branch = {"label": raw title, "name": best-effort part before " - ", "address": rest,
                  "working_hours": [str],
                  "contacts": {"phones": [str], "emails": [str], "websites": [str], "socials": [str]}}
      Lists are capped at MAX_BRANCHES / MAX_SERVICE_CENTERS / MAX_TENDER_HISTORY (20/20/10) with
      *_total and *_truncated flags.  record fields filled: name, legal_form, id_code (9-digit only;
      11-digit withheld), categories (top category names), nace (NACE 2016 codes, else NACE 2004 codes,
      comma-joined), city/city_slug/region (from address via norm_city), address (legal address, else
      contact address), phones (normalised by record()), emails (ContactsBox + published branch contacts),
      website (first own website), socials (ContactsTopBar), description (record() caps at 500),
      source_id, source_url.

    Taxonomy helpers (per-instance cache):
      bia_categories(lang="ka") -> [{"id","name","name_ka","name_en","count","url"}] | error dict
      bia_subcategories(category_id, lang="ka") -> [{"id","name","count","url"}] | error dict
    """

    KEY = "bia"
    HOST = "www.bia.ge"
    LABEL = "BIA — Business Information Agency (business information agency)"
    TIER = 2
    DEFAULT = False
    ACCESS = "html"
    COVERAGE = ("Nationwide Georgian business directory (BIA / Business Information Agency), ~80,000 active "
                "companies, 28 top categories / 1,463 subcategories (checked " + CHECKED + "); anonymous listings "
                "and search cards carry name, trademarks and service spheres, full legal/contact fields are on "
                "the company profile")
    GIVES = ("name", "legal_form", "id_code", "categories", "nace", "city", "region", "address", "phones",
             "emails", "website", "socials", "description")
    FILTERS = ("category", "query")
    LIMITS = (
        "robots.txt (checked " + CHECKED + "): 'User-agent: *' Disallow: /Admin, /Login, /Cart, /Products, "
        "/Orders, /Checkout, /GoogleMap, /Contact (named search bots Googlebot/Yandex/bingbot/Mail.Ru/BLEXBot "
        "carry Crawl-delay: 60); this adapter never requests those disallowed paths and paces >= 2 s serially. "
        "Terms §2.1 https://www.bia.ge/Home/TermsAndConditions forbids copying, republishing, advertising, "
        "reselling or creating a database and any automated browsing or downloading function (§2.2 also bans "
        "using BIA data in a product/service or transferring it to third parties). Free anonymous access covers "
        "only the general profile, displayed name, trademarks, working hours and published business contacts "
        "(address/phone/email/website) plus branch addresses; advanced search, city/region filters, and the "
        "management/marketing/finance/PR tabs require registration/paid access and are never touched. Tier 2 "
        "opt-in (DEFAULT=False, TIER=2, explicit sources=['bia'] only) because ToS §2.1 conflicts with automated "
        "access: use only for modest user-triggered research, page 1 with 10 cards per request, no bulk or deep "
        "pagination loops, PageLimit never 500, ephemeral cookie jar for the anonymous search POST only, no "
        "login/CAPTCHA/paywall bypass, no 11-digit personal numbers, checked " + CHECKED + ".")
    REGIONS = ()
    HEALTH_QUERY = {"category": "2322"}   # subcategory 'ავტოსერვისი' (624 companies), one GET page 1
    BASE = _SITE
    PAGE_SIZE = 10
    MAX_BRANCHES = 20
    MAX_SERVICE_CENTERS = 20
    MAX_TENDER_HISTORY = 10

    # canonical CATEGORIES slug -> BROAD top-level BIA category id (verified live 2026-12-21; the BIA
    # top category is wider than the canonical slug, e.g. 'clinic'/'dental'/'pharmacy'/'beauty'/'fitness'
    # all share the health-beauty-sport top category 70). Only sensible verified mappings are listed.
    CATEGORY_MAP = {
        "auto_service": 56,             # ავტობიზნესი (Auto Business)
        "education": 57,                # განათლება და მეცნიერება (Education and Science)
        "entertainment": 58,            # გართობა (Entertainment)
        "food_production": 61,          # კვების პროდუქტები (Nutrition Products)
        "it": 62,                       # კომპიუტერული და პროგრამული მომსახურება (Computer and Software Services)
        "construction": 64,             # სამშენებლო პროდუქცია, მშენებლობა და უძრავი ქონება
        "real_estate": 64,
        "building_materials": 64,
        "marketing": 65,                # მასმედია, რეკლამა და პოლიგრაფია (Media, Advertising and Printing)
        "restaurant": 66,               # რესტორნები, ბარები (Restaurants, Bars)
        "cafe_bar": 66,
        "legal": 68,                    # საკონსულტაციო მომსახურება (Consulting Services)
        "accounting": 68,
        "clinic": 70,                   # მედიცინა, სილამაზე და სპორტი (Medicine, Beauty and Sport)
        "dental": 70,
        "pharmacy": 70,
        "beauty": 70,
        "fitness": 70,
        "agriculture": 71,              # სოფლის მეურნეობა (Agriculture)
        "winery": 71,
        "cleaning_services": 74,        # სხვა მომსახურება (Other Services)
        "hotel": 78,                    # ტურიზმი (Tourism)
        "travel_agency": 78,
        "finance": 80,                  # ფინანსები (Finance)
    }

    def __init__(self, rate_limit: float = 2.0):
        super().__init__(rate_limit=rate_limit)
        self._cats_cache = {}       # lang -> [{"id","name","count","url"}]
        self._cats_meta = {}        # id -> {"id","name_ka","name_en","count","url"}
        self._landing_cache = {}    # (lang, cat_id) -> landing info

    # ── small shared helpers ──
    def _result(self, items, *, total, page, pages, has_more, url, applied=None, not_applied=(), note=""):
        a = {"category": "", "city": "", "query": ""}
        a.update(applied or {})
        full_note = (note.strip() + " " + TIER2_NOTE).strip() if note else TIER2_NOTE
        return {"items": items, "total": total, "page": page, "pages": pages, "limit": self.PAGE_SIZE,
                "has_more": has_more, "source": self.KEY, "source_url": url, "applied": a,
                "not_applied": [x for x in not_applied if x], "note": full_note}

    def _rec(self, source_url, name, **kw) -> dict:
        rec = record(self.KEY, source_url, name, **kw)
        for k in ("name", "legal_name", "legal_form", "address", "description", "director", "nace", "website", "city"):
            if isinstance(rec.get(k), str) and rec[k]:
                rec[k] = _PERSONAL_NO.sub("[number withheld]", rec[k])
        for k in ("categories", "socials", "emails", "phones"):
            if isinstance(rec.get(k), list):
                rec[k] = [_PERSONAL_NO.sub("[number withheld]", x) if isinstance(x, str) else x for x in rec[k]]
        return rec

    def _layout(self, what: str, url: str) -> dict:
        return self._err(f"{self.HOST}: {what} - the page layout seems to have changed", "layout_changed", url=url)

    def _not_found(self, source_id, url) -> dict:
        return {"found": False, "source": self.KEY, "source_id": str(source_id), "source_url": url}

    def _login_blocked(self, url) -> dict:
        return self._err("bia.ge answered with its login page/redirect; login is not available or bypassed here",
                         "blocked", login_required=True, url=url)

    # ── taxonomy (cached per instance) ──
    def _load_categories(self, lang="ka"):
        if lang not in ("ka", "en"):
            return None, self._err("lang must be 'ka' or 'en'", "bad_input")
        cached = self._cats_cache.get(lang)
        if cached is not None:
            return cached, None
        prefix = "/EN" if lang == "en" else ""
        idx_url = f"{self.BASE}{prefix}/Company/IndustryCategories"
        idx_html, err = self._get(idx_url)
        if err:
            return None, err
        entries = _parse_top_categories(idx_html, lang)
        if not entries:
            return None, self._layout("no top-level categories on the category index", idx_url)
        home_url = self.BASE + (prefix if prefix else "/")
        home_html, herr = self._get(home_url)
        if herr:
            return None, herr
        home_entries = _parse_top_categories(home_html, lang)
        if not home_entries:
            return None, self._layout("no top-level categories on the home page", home_url)
        merged, seen = list(entries), {e["id"] for e in entries}
        for e in home_entries:
            if e["id"] not in seen:
                merged.append(e)
                seen.add(e["id"])
        self._cats_cache[lang] = merged
        for e in merged:
            meta = self._cats_meta.setdefault(e["id"], {"id": e["id"], "name_ka": "", "name_en": "",
                                                         "count": e["count"], "url": e["url"]})
            meta["name_" + lang] = e["name"]
            if lang == "ka":
                meta["count"], meta["url"] = e["count"], e["url"]
        return merged, None

    def bia_categories(self, lang="ka"):
        """Top-level BIA categories parsed from the live index + home (cached per instance), with
        ka/en labels and company counts. Returns a list or an error dict (layout_changed/network/etc.)."""
        entries, err = self._load_categories(lang)
        if err:
            return err
        out = []
        for e in entries:
            meta = self._cats_meta.get(e["id"], {})
            out.append({"id": e["id"], "name": e["name"], "name_ka": meta.get("name_ka", ""),
                        "name_en": meta.get("name_en", ""), "count": e["count"], "url": e["url"]})
        return out

    def _parse_category_landing(self, html, cat_id, lang="ka", url=""):
        if _is_soft_error(html):
            return None, self._err(f"bia.ge: category {cat_id} not found", "not_found", url=url)
        if "IndustryCategoryBox" not in (html or ""):
            return None, self._layout("category landing has no IndustryCategoryBox", url)
        name = ""
        cb = re.search(r"<div\b[^>]*\bid=[\"']CoverBox[\"'][^>]*>(.*?)</div>", html or "", re.S | re.I)
        if cb:
            tm = re.search(r"<div\b[^>]*class=[\"'][^\"']*\btitle\b[^\"']*[\"'][^>]*>(.*?)</div>",
                           cb.group(1), re.S | re.I)
            if not tm:
                # CoverBox's first nested div is the title itself
                tm = re.search(r"<div\b[^>]*>(.*?)(?:</div>|$)", cb.group(1), re.S | re.I)
            name = _text(tm.group(1)) if tm else ""
        if not name:
            title = _page_title(html)
            if title.lower() not in ("", "bia"):
                name = re.sub(r"\s*-\s*BIA\s*$", "", title, flags=re.I).strip()
        if not name:
            return None, self._err(f"bia.ge: category {cat_id} not found (empty category page)", "not_found", url=url)
        count = None
        cm = re.search(r"number-value[^>]*>(.*?)<", html or "", re.S | re.I)
        if cm:
            count = _int_count(_text(cm.group(1)))
        subs, seen = [], set()
        for li in re.findall(r'<li\b[^>]*class=["\'][^"\']*\blist-row\b[^"\']*["\'][^>]*>(.*?)</li>',
                             html or "", re.S | re.I):
            sid = None
            for im in re.finditer(r"<input\b[^>]*>", li, re.I):
                a = _attrs(im.group(0))
                if re.match(r"^Subcategories\[\d+\]\.Id$", a.get("name", "")):
                    sid = _int_count(a.get("value"))
                    break
            anchor = re.search(r'<a\b[^>]*href=["\']([^"\']*/Company/Industry/(\d+)[^"\']*)["\'][^>]*>(.*?)</a>',
                               li, re.S | re.I)
            if anchor and sid is None:
                sid = int(anchor.group(2))
            if not sid or sid in seen:
                continue
            seen.add(sid)
            sname, scount = "", None
            if anchor:
                sattrs = _attrs(anchor.group(0).split(">", 1)[0] + ">")
                sname = _attr(sattrs.get("title", "")) or _text(anchor.group(3))
                sname = re.sub(r"\s*\[[\d\s,\u00a0]+\]\s*$", "", sname).strip()
                cm2 = re.search(r"\[([\d\s,\u00a0]+)\]\s*$", _text(anchor.group(3)))
                if cm2:
                    scount = _int_count(cm2.group(1))
            lab = re.search(r"<label\b[^>]*>", li, re.I)
            if lab:
                la = _attrs(lab.group(0))
                if la.get("data-companies-count") is not None:
                    scount = _int_count(la.get("data-companies-count"))
            if not sname:
                continue
            surl = f"{self.BASE}{'/EN' if lang == 'en' else ''}/Company/Industry/{sid}?ServiceCategoryId={cat_id}"
            subs.append({"id": sid, "name": sname, "count": scount, "url": surl})
        info = {"id": int(cat_id), "name": name, "count": count, "subcategories": subs, "url": url, "lang": lang}
        return info, None

    def _load_category_info(self, cat_id, lang="ka"):
        key = (lang, int(cat_id))
        if key in self._landing_cache:
            return self._landing_cache[key], None
        url = f"{self.BASE}{'/EN' if lang == 'en' else ''}/Company/IndustryCategory/{cat_id}"
        html, err = self._get(url)
        if err:
            return None, err
        info, perr = self._parse_category_landing(html, cat_id, lang=lang, url=url)
        if perr:
            return None, perr
        self._landing_cache[key] = info
        return info, None

    def bia_subcategories(self, category_id, lang="ka"):
        """Subcategories of one top-level BIA category (cached per instance): [{"id","name","count","url"}]
        or an error dict."""
        raw = str(category_id if category_id is not None and not isinstance(category_id, bool) else "").strip()
        if not re.fullmatch(r"[1-9]\d{0,8}", raw):
            return self._err("category_id must be a positive numeric BIA top-category id", "bad_input")
        info, err = self._load_category_info(int(raw), lang)
        if err:
            return err
        return list(info["subcategories"])

    # ── category resolution ──
    def _classify_category(self, category):
        """category text -> ('top'|'sub'|'', (cat_id, sub_id) | int | None, name, error_or_none)."""
        raw = " ".join(str(category or "").split())
        if not raw:
            return "", None, None, None
        colon = re.fullmatch(r"(\d{1,9})\s*:\s*(\d{1,9})", raw)
        if colon:
            return "sub", (int(colon.group(1)), int(colon.group(2))), None, None
        if raw.isdigit():
            cid = int(raw)
            if cid > 89:
                return "sub", (None, cid), None, None
            entries, err = self._load_categories("ka")
            if err:
                return "", None, None, err
            for e in entries:
                if e["id"] == cid:
                    return "top", cid, e["name"], None
            return "sub", (None, cid), None, None
        slug = resolve_category(raw)
        if slug in self.CATEGORY_MAP:
            return "top", self.CATEGORY_MAP[slug], None, None
        want = " ".join(_html.unescape(raw).split()).casefold()
        for lang in ("ka", "en"):
            entries, err = self._load_categories(lang)
            if err:
                return "", None, None, err
            for e in entries:
                if " ".join(e["name"].split()).casefold() == want:
                    return "top", e["id"], e["name"], None
        mapped = ", ".join(sorted(self.CATEGORY_MAP))
        return "", None, None, ("na", f"bia.ge has no top-level category named '{category}' (canonical categories: "
                                      f"{mapped}; or pass a numeric BIA top-category id, a numeric subcategory id, "
                                      f"a '{'{catId}:{subId}'}' pair, or an exact BIA category name in ka/en)")

    # ── listing parsing ──
    def _parse_pager(self, html):
        page_in = None
        for m in re.finditer(r"<input\b[^>]*>", html or "", re.I):
            a = _attrs(m.group(0))
            if (a.get("name") or "").strip() == "Filter.PageNumber":
                page_in = a
                break
        total = None
        tm = re.search(r"(?:სულ|Total)\s*:\s*([\d\s\u00a0,]+)\s*(?:კომპანია|Companies)", html or "", re.I)
        if tm:
            total = _int_count(tm.group(1))
        max_pages = _int_count(page_in.get("max")) if page_in else None
        return total, max_pages, page_in

    def _parse_listing(self, html, url, requested_page, limit=None):
        limit = limit or self.PAGE_SIZE
        if _is_soft_error(html):
            return None, self._err(f"{self.HOST}: page not found (soft error page)", "not_found", url=url)
        has_result = bool(re.search(r'class=["\'][^"\']*\bresult-box\b', html or "", re.I))
        total, max_pages, _page_in = self._parse_pager(html)
        if not has_result and total is None:
            return None, self._layout("listing page has no result list or pager", url)
        if total is None and max_pages is None:
            return None, self._layout("listing page has no total or page count", url)
        if total is not None:
            pages = max(1, (total + limit - 1) // limit)
        else:
            pages = max(1, max_pages)
        beyond = requested_page > pages
        items = [] if beyond else self._parse_cards(html)
        note_extra = ""
        if beyond:
            note_extra = (f"Requested page {requested_page} exceeds the {pages} page(s) of results; bia.ge clamps "
                          f"page numbers server-side, so the clamped page was ignored and no results are returned.")
        elif total is not None and len(items) == 0 and total > 0:
            return None, self._layout("listing claims results but no company cards were parsed", url)
        return {"items": items, "total": total, "pages": pages, "beyond": beyond, "note_extra": note_extra}, None

    def _parse_cards(self, html) -> list:
        chunks = re.split(r'(?=<li\b[^>]*class=["\'][^"\']*\blist-row-box\b)', html or "")
        items, seen = [], set()
        for ch in chunks:
            if not re.match(r'<li\b[^>]*class=["\'][^"\']*\blist-row-box\b', ch):
                continue
            tm = re.search(r'<a\b[^>]*class=["\'][^"\']*\btitle\b[^"\']*["\'][^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
                           ch, re.S | re.I)
            if not tm:
                tm = re.search(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*class=["\'][^"\']*\btitle\b[^"\']*["\'][^>]*>(.*?)</a>',
                               ch, re.S | re.I)
            if not tm:
                continue
            href, name = _attr(tm.group(1)), _text(tm.group(2)).strip()
            cm = re.search(r"/Company/(\d+)", href)
            if not name or not cm:
                continue
            cid = cm.group(1)
            if cid in seen:
                continue
            seen.add(cid)
            cats = []
            for lm in re.finditer(r'<div\b[^>]*class=["\'][^"\']*\bdata-list\b[^"\']*["\'][^>]*>(.*?)</div>\s*</div>',
                                  ch, re.S | re.I):
                block = lm.group(1)
                lm_title = re.search(r'<div\b[^>]*class=["\'][^"\']*\bdata-title\b[^"\']*["\'][^>]*>(.*?)</div>',
                                     block, re.S | re.I)
                if not lm_title:
                    continue
                label = _norm_label(lm_title.group(1))
                if not any(x in label for x in ("საქმიანობის სფერო", "industries spheres", "service sphere")):
                    continue
                for am in re.finditer(r'<a\b[^>]*href=["\'][^"\']*/Company/Industry/\d+[^"\']*["\'][^>]*>(.*?)</a>',
                                      block, re.S | re.I):
                    cname = _text(am.group(1)).strip(" ;,")
                    if cname and cname != "..." and cname not in cats:
                        cats.append(cname)
            detail_url = f"{self.BASE}/Company/{cid}"
            items.append(self._rec(detail_url, name, categories=cats, source_id=cid))
        return items

    # ── HTTP session (anonymous cookie jar, used only for POST /Company/Search) ──
    def _new_session(self):
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), _BiaNoLoginRedirect())
        return jar, opener

    def _session_request(self, opener, url, data=None, headers=None):
        hdrs = {"User-Agent": self.UA, "Accept-Language": "ka,en;q=0.9",
                "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8"}
        hdrs.update(self.EXTRA_HEADERS)
        if headers:
            hdrs.update(headers)
        body = None
        if data is not None:
            body = urllib.parse.urlencode(data, doseq=True).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        with self._lock:
            for attempt in (0, 1):
                self._wait_rate_limit()
                t0 = time.monotonic()
                try:
                    req = urllib.request.Request(url, data=body, headers=hdrs,
                                                 method="POST" if body is not None else "GET")
                    with opener.open(req, timeout=self.TIMEOUT) as resp:
                        raw = resp.read(self.MAX_BYTES + 1)
                        self.last_status = getattr(resp, "status", None)
                        self.last_elapsed_ms = int((time.monotonic() - t0) * 1000)
                        final_url = resp.geturl() if hasattr(resp, "geturl") else url
                    text = raw[:self.MAX_BYTES].decode("utf-8", errors="replace").lstrip("\ufeff")
                    if looks_like_challenge(text):
                        return None, self._err(f"{self.HOST} answered with an anti-bot / CAPTCHA page; "
                                               "it is not worked around", "captcha_required", url=url), final_url
                    return text, None, final_url
                except urllib.error.HTTPError as e:
                    self.last_status = e.code
                    self.last_elapsed_ms = int((time.monotonic() - t0) * 1000)
                    loc = ""
                    try:
                        loc = e.headers.get("Location", "") if e.headers else ""
                    except Exception:  # noqa: BLE001
                        loc = ""
                    if e.code in (301, 302, 303, 307, 308):
                        if _login_url(loc) or _login_url(url):
                            return None, self._login_blocked(url), loc or None
                        return None, self._err(f"HTTP {e.code} redirect to {loc or 'unknown'}", "http_error",
                                               http_status=e.code, url=url), None
                    if e.code in (502, 503, 504) and attempt == 0:
                        time.sleep(2)
                        continue
                    code = {403: "blocked", 429: "rate_limited", 404: "not_found"}.get(e.code, "http_error")
                    return None, self._err(f"HTTP {e.code} {e.reason} from {self.HOST}", code,
                                           http_status=e.code, url=url), None
                except Exception as e:  # noqa: BLE001 - network errors: one retry, then reported
                    self.last_status = None
                    self.last_elapsed_ms = int((time.monotonic() - t0) * 1000)
                    if attempt == 0:
                        time.sleep(2)
                        continue
                    return None, self._err(f"{type(e).__name__}: {e}", "network_error", url=url), None
        return None, self._err("retries exhausted", "network_error", url=url), None

    # ── search / listing methods ──
    def _search_by_query(self, q, p, top_cat_id=None):
        seed_url = f"{self.BASE}/Company/Search?value={urllib.parse.quote(q, safe='')}&entityId=1"
        _jar, opener = self._new_session()
        seed_html, err, final_url = self._session_request(opener, seed_url)
        if err:
            return err
        if _looks_like_login(final_url, seed_html):
            return self._login_blocked(seed_url)
        form = _parse_search_form(seed_html)
        if not form or not form.get("token"):
            return self._layout("search form or __RequestVerificationToken not found", seed_url)
        pairs = [("__RequestVerificationToken", form["token"])]
        cats = form.get("categories") or []
        matched = False
        for c in cats:
            pairs.append((f"ServiceCategories[{c['index']}].Id", str(c["id"])))
            if top_cat_id is not None and str(c["id"]) == str(top_cat_id):
                pairs.append((f"ServiceCategories[{c['index']}].Checked", "true"))
                matched = True
        if top_cat_id is not None and not matched:
            next_idx = (max(c["index"] for c in cats) + 1) if cats else 0
            pairs.append((f"ServiceCategories[{next_idx}].Id", str(top_cat_id)))
            pairs.append((f"ServiceCategories[{next_idx}].Checked", "true"))
        pairs.extend([("Id", ""), ("Filter.Query", q), ("SearchEntityId", "1"), ("SearchText", q),
                      ("Filter.PageNumber", str(p)), ("Filter.PageLimit", str(self.PAGE_SIZE))])
        post_url = f"{self.BASE}/Company/Search"
        post_html, err, final_url = self._session_request(opener, post_url, data=pairs,
                                                          headers={"Referer": seed_url})
        if err:
            return err
        if _looks_like_login(final_url, post_html):
            return self._login_blocked(post_url)
        parsed, perr = self._parse_listing(post_html, post_url, p, limit=self.PAGE_SIZE)
        if perr:
            return perr
        cat_name = ""
        if top_cat_id is not None:
            cat_name = next((c.get("name", "") for c in cats if str(c.get("id")) == str(top_cat_id)), "")
            if not cat_name:
                entries, cerr = self._load_categories("ka")
                if not cerr:
                    cat_name = next((e["name"] for e in entries if str(e["id"]) == str(top_cat_id)), "")
            cat_name = cat_name or str(top_cat_id)
        note = ("Anonymous search POST (cookie jar + __RequestVerificationToken discarded after the call); "
                "search cards carry name, trademarks and service spheres only - call company(source_id) for "
                "legal/contact fields.")
        if parsed["note_extra"]:
            note += " " + parsed["note_extra"]
        return self._result(parsed["items"], total=parsed["total"], page=p, pages=parsed["pages"],
                            has_more=(p < parsed["pages"] and not parsed["beyond"]), url=post_url,
                            applied={"category": cat_name, "query": q}, not_applied=[], note=note)

    def _search_subcategory(self, cat_id, sub_id, p):
        params = []
        if cat_id is not None:
            params.append(("ServiceCategoryId", str(cat_id)))
        params.append(("Filter.PageNumber", str(p)))
        params.append(("Filter.PageLimit", str(self.PAGE_SIZE)))
        url = f"{self.BASE}/Company/Industry/{sub_id}?" + urllib.parse.urlencode(params)
        html, err = self._get(url)
        if err:
            return err
        parsed, perr = self._parse_listing(html, url, p, limit=self.PAGE_SIZE)
        if perr:
            return perr
        applied_cat = str(sub_id)
        sm = re.search(r'<div\b[^>]*class=["\'][^"\']*\bservices-box\b[^"\']*["\'][^>]*>(.*?)</div>',
                       html or "", re.S | re.I)
        if sm:
            first = re.search(r'<a\b[^>]*href=["\'][^"\']*/Company/Industry/\d+[^"\']*["\'][^>]*>(.*?)</a>',
                              sm.group(1), re.S | re.I)
            if first:
                applied_cat = _text(first.group(1)).strip(" ;,")
        note = ("Subcategory listing (10 cards per page; cards carry name, trademarks and service spheres only - "
                "call company(source_id) for legal/contact fields).")
        if parsed["note_extra"]:
            note += " " + parsed["note_extra"]
        return self._result(parsed["items"], total=parsed["total"], page=p, pages=parsed["pages"],
                            has_more=(p < parsed["pages"] and not parsed["beyond"]), url=url,
                            applied={"category": applied_cat}, not_applied=[], note=note)

    def _search_top_category(self, cat_id, p, known_name=None):
        info, err = self._load_category_info(cat_id, "ka")
        if err:
            return err
        applied_cat = info.get("name") or known_name or str(cat_id)
        subs = info.get("subcategories") or []
        if not subs:
            total = info.get("count")
            total = total if isinstance(total, int) else 0
            if p > 1:
                return self._result([], total=total, page=p, pages=1, has_more=False, url=info.get("url", ""),
                                    applied={"category": applied_cat},
                                    note=f"Requested page {p} exceeds the 1 page of results (category has no companies).")
            return self._result([], total=total, page=p, pages=1, has_more=False, url=info.get("url", ""),
                                applied={"category": applied_cat},
                                note="Category has no subcategories/companies in the anonymous listing.")
        post_url = f"{self.BASE}/Company/Industry?ServiceCategoryId={cat_id}"
        pairs = []
        for i, sub in enumerate(subs):
            pairs.append((f"Subcategories[{i}].Id", str(sub["id"])))
            pairs.append((f"Subcategories[{i}].Checked", "true"))
            pairs.append((f"Subcategories[{i}].Checked", "false"))
        pairs.extend([("Filter.PageNumber", str(p)), ("Filter.PageLimit", str(self.PAGE_SIZE))])
        html, err = self._get(post_url, data=pairs)
        if err:
            return err
        parsed, perr = self._parse_listing(html, post_url, p, limit=self.PAGE_SIZE)
        if perr:
            return perr
        note = (f"Category-wide listing across all {len(subs)} subcategories (duplicates deduped); cards carry name, "
                "trademarks and service spheres only - call company(source_id) for legal/contact fields.")
        if parsed["note_extra"]:
            note += " " + parsed["note_extra"]
        return self._result(parsed["items"], total=parsed["total"], page=p, pages=parsed["pages"],
                            has_more=(p < parsed["pages"] and not parsed["beyond"]), url=post_url,
                            applied={"category": applied_cat}, not_applied=[], note=note)

    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        p = _page_no(page)
        if p is None:
            return self._err("page must be an integer >= 1", "bad_input")
        city_raw = " ".join(str(city or "").split())
        if city_raw:
            return self._na("bia.ge city/region filtering exists only in the login-gated advanced search; "
                            "unusable anonymously")
        q = " ".join(str(query or "").split())
        if q and _PERSONAL_NO.search(q):
            return self._err("bia.ge simple company search accepts names, keywords or 9-digit company ID codes, "
                             "not 11-digit personal numbers", "bad_input")
        cat_raw = " ".join(str(category or "").split())
        if not q and not cat_raw:
            return self._err("bia.ge needs a category or a query", "bad_input")
        if _PERSONAL_NO.search(cat_raw):
            return self._err("bia.ge category ids and names never accept 11-digit personal numbers", "bad_input")
        kind, val, cname, cerr = self._classify_category(cat_raw) if cat_raw else ("", None, None, None)
        if cerr:
            if isinstance(cerr, tuple) and cerr[0] == "na":
                return self._na(cerr[1])
            return cerr
        if q and kind == "sub":
            return self._na("bia.ge company search filters by top-level category only; pass a canonical category "
                            "slug/top-category id with query, or list the subcategory without a query")
        if q:
            return self._search_by_query(q, p, top_cat_id=(val if kind == "top" else None))
        if kind == "top":
            return self._search_top_category(val, p, known_name=cname)
        cat_id, sub_id = val
        return self._search_subcategory(cat_id, sub_id, p)

    # ── company detail ──
    def company(self, source_id: str) -> dict:
        raw = str(source_id if source_id is not None and not isinstance(source_id, bool) else "").strip()
        if not re.fullmatch(r"\d{1,10}", raw):
            if re.fullmatch(r"\d{11}", raw):
                return self._err("bia.ge source_id must be a company id (shorter than 11 digits); 11-digit personal "
                                 "numbers are never accepted", "bad_input")
            return self._err("bia.ge source_id must be the numeric company id from a listing or search result",
                             "bad_input")
        url = f"{self.BASE}/Company/{raw}"
        html, err = self._get(url)
        if err:
            return self._not_found(raw, url) if err.get("error_code") == "not_found" else err
        html = (html or "").lstrip("\ufeff")
        if _is_soft_error(html):
            return self._not_found(raw, url)
        nm = re.search(r"<div\b[^>]*\bid=[\"']CompanyNameBox[\"'][^>]*>(.*?)</div>", html, re.S | re.I)
        title = _page_title(html)
        if nm is None or title.strip().lower() == "bia":
            return self._not_found(raw, url)
        name = _text(nm.group(1)).strip()
        if not name:
            return self._layout("company name box is empty", url)
        about = _about_section(html)
        label_map = _label_chunks(about) if about else {}
        if not about or not label_map:
            return self._layout("company page has no about-company data section", url)

        chunks = {
            "legal_form": _find_chunk(label_map, ("სამართლებრივი ფორმა", "Legal Form")),
            "id_code": _find_chunk(label_map, ("საიდენტიფიკაციო კოდი", "VAT Number", "Identification Code")),
            "reg_number": _find_chunk(label_map, ("რეგისტრაციის ნომერი", "Registration Number")),
            "reg_date": _find_chunk(label_map, ("რეგისტრაციის თარიღი", "Registration Date")),
            "reg_authority": _find_chunk(label_map, ("მარეგისტრ. ორგანო", "Registration Authority",
                                                     "Registering Authority")),
            "legal_address": _find_chunk(label_map, ("იურიდიული მისამართი", "Legal Address")),
            "status": _find_chunk(label_map, ("სტატუსი", "Status")),
            "working_hours": _find_chunk(label_map, ("სამუშაო საათები", "Working Hours")),
            "products": _find_chunk(label_map, ("პროდუქტები", "Products")),
            "categories": _find_chunk(label_map, ("საქმიანობის კატეგორიები", "Service Categories")),
            "services": _find_chunk(label_map, ("საქმიანობის სფერო", "Business Activity")),
            "description": _find_chunk(label_map, ("აღწერილობა", "Description")),
            "brands": _find_chunk(label_map, ("ბრენდები", "Brands")),
            "branches": _find_chunk(label_map, ("ფილიალები", "Branches")),
            "service_centers": _find_chunk(label_map, ("სერვის-ცენტრები", "Service Centers")),
            "tenders": _find_chunk(label_map, ("ტენდერები", "Tenders")),
            "tender_history": _find_chunk(label_map, ("ტენდერების ისტორია", "Tenders' history", "Tender History",
                                                     "Tenders history")),
        }
        nace_2004_chunk = _find_chunk_contains(label_map, "nace 2004")
        nace_2016_chunk = _find_chunk_contains(label_map, "nace 2016")

        legal_form = _span_value(chunks["legal_form"])
        id_code_raw = _span_value(chunks["id_code"])
        reg_number = _span_value(chunks["reg_number"])
        reg_date = _iso_date(_span_value(chunks["reg_date"]))
        reg_authority = _span_value(chunks["reg_authority"])
        legal_address = _span_value(chunks["legal_address"])
        status = _span_value(chunks["status"])
        working_hours = _list_from_chunk(chunks["working_hours"])
        products_services = _list_from_chunk(chunks["products"])
        cat_links = _links_in_chunk(chunks["categories"], "category")
        sub_links = _links_in_chunk(chunks["services"], "service")
        description = _span_value(chunks["description"])
        brands = _list_from_chunk(chunks["brands"])
        nace_2004 = _parse_nace(nace_2004_chunk)
        nace_2016 = _parse_nace(nace_2016_chunk)
        trademarks = _trademarks(html, about)
        tender_status = _span_value(chunks["tenders"])

        branch_items = _top_level_items(_outer_ul(chunks["branches"])) if chunks["branches"] else []
        branches_all = [_parse_branch(x) for x in branch_items]
        center_items = _top_level_items(_outer_ul(chunks["service_centers"])) if chunks["service_centers"] else []
        centers_all = [_parse_branch(x) for x in center_items]
        branch_email_source = branches_all + centers_all

        history_all, tender_history_status = [], ""
        if chunks["tender_history"]:
            inner = _outer_ul(chunks["tender_history"])
            if inner:
                history_all = [_parse_tender_item(x) for x in _top_level_items(inner)]
            else:
                tender_history_status = _span_value(chunks["tender_history"])

        contacts = _parse_contacts_box(html)
        social_top = _topbar_socials(html)
        emails = list(contacts["emails"])
        for br in branch_email_source:
            for e in br.get("contacts", {}).get("emails", []):
                if e not in emails:
                    emails.append(e)
        websites_raw = list(contacts["websites"])
        website_first = next((w for w in websites_raw if norm_website(w)), "")
        websites_norm = []
        for w in websites_raw:
            nw = norm_website(w)
            if nw and nw not in websites_norm:
                websites_norm.append(nw)

        address = legal_address or contacts["address"]
        city_slug = norm_city(address) or norm_city(contacts["address"])
        city = CITIES[city_slug]["names"][0] if city_slug else ""
        nace_codes = [x["code"] for x in nace_2016 if x["code"]] or [x["code"] for x in nace_2004 if x["code"]]
        nace = ", ".join(dict.fromkeys(nace_codes))

        rec = self._rec(
            url, name, legal_form=legal_form, id_code=id_code_raw,
            categories=[c["name"] for c in cat_links], nace=nace, city=city, address=address,
            phones=contacts["phones"], emails=emails, website=website_first, socials=social_top,
            description=description, source_id=raw,
        )

        status_box = re.search(r"<div\b[^>]*\bid=[\"']CompanyStatusBox[\"'][^>]*>", html, re.I)
        sb_classes = ((_attrs(status_box.group(0)).get("class") or "").split()) if status_box else []
        suspended = ("suspended" in sb_classes) or (status.lower() in ("შეჩერებული", "suspended"))

        extra = {
            "trademarks": trademarks,
            "brands": brands,
            "registration_number": reg_number,
            "registered": reg_date,
            "registration_authority": reg_authority,
            "status": status,
            "working_hours": working_hours,
            "products_services": products_services,
            "categories_ids": [c["id"] for c in cat_links],
            "subcategories": sub_links,
            "nace_2004": nace_2004,
            "nace_2016": nace_2016,
            "branches": branches_all[:self.MAX_BRANCHES],
            "branches_total": len(branches_all),
            "branches_truncated": len(branches_all) > self.MAX_BRANCHES,
            "service_centers": centers_all[:self.MAX_SERVICE_CENTERS],
            "service_centers_total": len(centers_all),
            "service_centers_truncated": len(centers_all) > self.MAX_SERVICE_CENTERS,
            "tender_status": tender_status,
            "tender_history": history_all[:self.MAX_TENDER_HISTORY],
            "tender_history_total": len(history_all),
            "tender_history_truncated": len(history_all) > self.MAX_TENDER_HISTORY,
            "tender_history_status": tender_history_status,
            "last_updated": _last_updated(html),
            "logo": _logo_url(html),
            "suspended": suspended,
            "profile_fill": _profile_fill(html),
            "contact_address": contacts["address"],
            "websites": websites_norm,
        }
        return {"found": True, **rec, "extra": _scrub_obj(extra)}


SOURCES = [BiaSource]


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
