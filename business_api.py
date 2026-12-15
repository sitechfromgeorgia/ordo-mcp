#!/usr/bin/env python3
"""
business_api.py — business search across public directories and registers (the aggregator)
==========================================================================================
`BusinessSearch` fans one question out to the source adapters (`business_directories_api`,
`business_catalogs_api`: subclasses of `business_common.BusinessSource`) and to two registry
sources built on the existing wrappers (Geostat business register, companyinfo.ge), then merges
the answers into ONE record per company with provenance.

It is a SEARCH layer, not a database: nothing about a company is stored. The only file on disk
is a TTL cache of ADAPTER CALLS (SQLite, `matsne_api.state_dir()/business_cache.db`), there to be
polite to the sources; `ORDO_BUSINESS_CACHE=off` disables it.

* fan-out: one worker per host, hosts in parallel, a timeout per source; a failed / blocked / late
  source is listed in `missing_sources` (+ `partial: true`), never dropped silently;
* merge: union-find over `business_common.identity_keys` (`merge_records`, pure);
* personal data: sole proprietors' register rows are excluded, an 11-digit personal number is
  never returned (also scrubbed from every text of every result).

Live test (real internet, one request per source + one search):  python business_api.py
"""

import contextlib
import html as _html_lib
import json
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from concurrent.futures import ThreadPoolExecutor, wait

import business_common as bc
from business_common import (CATEGORIES, CITIES, KEY_STRENGTH, RECORD_FIELDS, WARNING, identity_keys, name_key,
                             norm_city, norm_domain, norm_email, norm_id_code, norm_phone, norm_website, record,
                             resolve_category, social_key)
from court_api import _check_public_url, _html_to_text, _safe_opener
from matsne_api import state_dir
from person_search import _run_with_timeout

CACHE_ENV, CACHE_FILE = "ORDO_BUSINESS_CACHE", "business_cache.db"
DAY = 86400
TTL = {"registry": 30 * DAY, "listing": 7 * DAY, "detail": 14 * DAY, "website": 14 * DAY}
MAX_DEDUPE_RECORDS = 500
GENERIC_MIN = 4                         # a phone / domain on 4+ records with different names is not an identity
_LIST_FIELDS = ("phones", "emails", "socials", "categories")
_REGISTRY_FIELDS = ("id_code", "legal_name", "legal_form", "nace", "size", "director", "entity_kind")
_KIND_ORDER = ("id", "phone", "domain", "social", "name")
_STRONG = _KIND_ORDER[:4]
_PN_RE = re.compile(r"(?<![+\d])\d{11}(?!\d)")       # a personal number; phones are kept as "+digits"
NOT_WRAPPED = [
    {"source": "gcci.ge", "reason": "robots.txt: Disallow: / (the chamber's member list is not read)"},
    {"source": "08.ge", "reason": "robots.txt: trailing User-agent: * / Disallow: /"},
    {"source": "1020.ge", "reason": "robots.txt: trailing User-agent: * / Disallow: /"},
    {"source": "dentos.ge", "reason": "robots.txt: trailing User-agent: * / Disallow: /"},
    {"source": "bia.ge", "reason": "paid service"},
    {"source": "infoshop.ge", "reason": "paid service"},
    {"source": "2gis.ge", "reason": "anti-bot challenge on the site; the data API is paid"},
    {"source": "georgiayp.com", "reason": "HTTP 403 to an honest client - not worked around"},
]


def _now() -> float:
    return time.time()


def _clean(s) -> str:
    return " ".join(str(s or "").split())


def _short(msg, n: int = 300) -> str:
    s = str(msg)
    return s if len(s) <= n else s[:n] + "…"


def _kind(key: str) -> str:
    return key.split(":", 1)[0]


def _nk(name) -> str:
    """Name key for comparing names; unlike name_key() a short name still gives a (folded) key."""
    return name_key(name) or re.sub(r"[^a-z0-9]", "", bc._fold(name))


def _key_order(keys) -> list:
    """Identity keys, strongest kind first; inside a kind the smallest value first (deterministic)."""
    return sorted(set(keys), key=lambda k: (_KIND_ORDER.index(_kind(k)), k))


def _company_key(ordered: list, name) -> str:
    """The strongest key; a record with no key at all still gets a (non-merging) name key."""
    return ordered[0] if ordered else "name:" + (_nk(name) or re.sub(r"\W+", "-", _clean(name).lower()).strip("-")) + "|"


def _scrub(obj):
    """Hide every 11-digit number (a personal number) in every string of a result."""
    if isinstance(obj, str):
        return _PN_RE.sub("[withheld]", obj) if _PN_RE.search(obj) else obj
    if isinstance(obj, list):
        return [_scrub(x) for x in obj]
    if isinstance(obj, dict):
        return {(_scrub(k) if isinstance(k, str) else k): _scrub(v) for k, v in obj.items()}
    return obj


def _mentions_city(text: str, slug: str) -> bool:
    """True when `text` (an address) names the city, also in a Georgian case form (ბათუმის, ბათუმში)."""
    t = _clean(text).lower()
    for n in CITIES.get(slug, {}).get("names", ()):
        pat = re.escape(n[:-1]) + "(?:ი|ის|ში|ს)?" if n.endswith("ი") else re.escape(n)
        if re.search(r"(?<![^\W\d_])" + pat + r"(?![^\W\d_])", t):
            return True
    return False


# ── merge (pure) ────────────────────────────────────────────────
def _combine(recs: list, source_order=(), registry_trust=()) -> dict:
    """One record out of records of the same company: list fields = union, registry facts from the
    registry sources first, everything else from the business's own listings first."""
    order = list(source_order) + [r.get("source") for r in recs]
    reg = list(registry_trust)

    def contact_rank(r):
        s = r.get("source")
        return (1, reg.index(s)) if s in reg else (0, order.index(s))

    by_contact = sorted(recs, key=contact_rank)
    by_registry = sorted(by_contact, key=lambda r: 0 if r.get("source") in reg else 1)
    out = {}
    for f in RECORD_FIELDS[:-3] + ("city_slug",):
        ranked = by_registry if f in _REGISTRY_FIELDS else by_contact
        if f in _LIST_FIELDS:
            out[f] = []
            for r in ranked:
                out[f] += [v for v in r.get(f) or [] if v not in out[f]]
        else:
            empty = ("", None, "unknown") if f == "entity_kind" else ("", None)
            out[f] = next((r[f] for r in ranked if r.get(f) not in empty), recs[0].get(f) if recs else "")
    geo = next((r for r in by_contact if r.get("lat") is not None and r.get("lon") is not None), None)
    out["lat"], out["lon"] = (geo["lat"], geo["lon"]) if geo else (None, None)
    if not out["id_code"] and any(r.get("id_code_withheld") for r in recs):
        out["id_code_withheld"] = True
    out["sources"] = []
    for r in by_contact:
        s = {"source": r.get("source"), "source_url": r.get("source_url"), "source_id": r.get("source_id", "")}
        if s not in out["sources"]:
            out["sources"].append(s)
    out.update(out["sources"][0] if out["sources"] else {})
    out["sources_count"] = len({s["source"] for s in out["sources"]})
    return out


def merge_records(records: list, source_order=(), registry_trust=()) -> dict:
    """Group records of the same company (union-find over identity keys) and merge each group.

    -> {"items": [merged, ...] (sorted), "groups": [[record indexes], ...] (same order as items),
        "generic_keys": [...], "conflicts": [...]}. Rules: see RULES / BusinessSearch.dedupe_plan()."""
    n = len(records)
    keys = [identity_keys(r) for r in records]
    names = [name_key(r.get("name")) or _clean(r.get("name")).lower() for r in records]
    by_key = {}
    for i, ks in enumerate(keys):
        for k in ks:
            by_key.setdefault(k, []).append(i)
    generic = {k: idx for k, idx in by_key.items() if _kind(k) in ("phone", "domain") and len(idx) >= GENERIC_MIN
               and len({names[i] for i in idx}) >= GENERIC_MIN}
    parent = list(range(n))
    ids = [{r["id_code"]} if r.get("id_code") else set() for r in records]
    doms = [{k for k in ks if _kind(k) == "domain" and k not in generic} for ks in keys]

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a, b, key) -> bool:
        ra, rb = find(a), find(b)
        if ra == rb:
            return True
        if ids[ra] and ids[rb] and ids[ra] != ids[rb]:
            return False                                  # different ID codes are never one company
        if _kind(key) == "name" and doms[ra] and doms[rb] and not doms[ra] & doms[rb]:
            return False                                  # same name + city but different websites
        ra, rb = min(ra, rb), max(ra, rb)
        parent[rb] = ra
        ids[ra] |= ids[rb]
        doms[ra] |= doms[rb]
        return True

    for kind in _KIND_ORDER:
        for k in sorted(k for k in by_key if _kind(k) == kind and k not in generic):
            reps = []
            for i in by_key[k]:
                if not any(union(r, i, k) for r in reps):
                    reps.append(i)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    built = []
    for idx in groups.values():
        item = _combine([records[i] for i in idx], source_order, registry_trust)
        ordered = _key_order(k for i in idx for k in keys[i] if k not in generic)
        item.update(company_key=_company_key(ordered, item["name"]), identity_keys=ordered)
        item["merged_on"] = [k for k in ordered if sum(k in keys[i] for i in idx) > 1]
        built.append((item, idx))
    built.sort(key=lambda b: (-b[0]["sources_count"], not b[0]["id_code"],
                              not (b[0]["phones"] or b[0]["emails"] or b[0]["website"] or b[0]["socials"]), b[1][0]))
    conflicts = []
    for k in _key_order(by_key):
        codes = sorted({records[i]["id_code"] for i in by_key[k] if records[i].get("id_code")})
        if _kind(k) in _STRONG[1:] and k not in generic and len(codes) > 1:
            roots = {find(i) for i in by_key[k]}
            hit = [item for item, idx in built if find(idx[0]) in roots]
            for item in hit:
                item["shares_contact_with"] = sorted(set(item.get("shares_contact_with", []))
                                                     | {h["company_key"] for h in hit if h is not item})
            conflicts.append({"key": k, "id_codes": codes, "members": by_key[k],
                              "note": "same contact, different ID codes: kept as separate companies"})
    return {"items": [b[0] for b in built], "groups": [b[1] for b in built], "conflicts": conflicts,
            "generic_keys": [{"key": k, "records": len(idx), "distinct_names": len({names[i] for i in idx})}
                             for k, idx in sorted(generic.items())]}


RULES = {
    "key_kinds": [
        {"kind": "id", "form": "id:<9-digit ID code>", "strength": KEY_STRENGTH["id"], "merges": True},
        {"kind": "phone", "form": "phone:<9 national digits>", "strength": KEY_STRENGTH["phone"], "merges": True},
        {"kind": "domain", "form": "domain:<own website host>", "strength": KEY_STRENGTH["domain"], "merges": True},
        {"kind": "social", "form": "social:fb:<handle> | social:ig:<handle>", "strength": KEY_STRENGTH["social"],
         "merges": True},
        {"kind": "name", "form": "name:<script-independent name key>|<city slug>", "strength": KEY_STRENGTH["name"],
         "merges": "only when nothing contradicts it"}],
    "rules": [
        "Records that share an id / phone / domain / social key are one company.",
        "Two records with DIFFERENT non-empty id_code are never merged, whatever else they share; each then lists "
        "the other in shares_contact_with and the key is reported in conflicts.",
        f"A phone or domain found on {GENERIC_MIN}+ records with different names (call centre, mall, franchise) is "
        "not an identity: it is not used for merging and is listed in generic_keys.",
        "The name+city key merges only when the two sides do not have different ID codes and do not both have "
        "websites on different domains. It is the weakest key: say so when a merge rests on it alone.",
        "Merged record: phones / emails / socials / categories = union; id_code, legal_name, legal_form, nace, "
        "size, director from a register first; name, address, website and the rest from the business's own "
        "listing first.",
        "company_key = the strongest key of the merged record (id, then phone, domain, social, name+city; the "
        "smallest value of that kind). It is computed from the data, so it is stable only while that data is.",
        "An 11-digit personal number is never an ID code: it is dropped (id_code_withheld: true)."],
    "example": {"records": [
        {"name": "Hotel Era", "city": "Batumi", "phones": ["+995 555 00 00 01"], "source": "a"},
        {"name": "შპს ერა", "id_code": "400000001", "phones": ["555000001"], "source": "b"}],
        "result": "one group, company_key id:400000001, merged_on [phone:555000001]"},
}


# ── TTL response cache (adapter calls, not companies) ───────────
class _Cache:
    """SQLite TTL cache. One connection per call under a lock; any failure degrades to "no cache"."""

    def __init__(self):
        self._lock = threading.Lock()

    @staticmethod
    def enabled() -> bool:
        return os.environ.get(CACHE_ENV, "").strip().lower() not in ("off", "0", "false", "no")

    @staticmethod
    def path() -> str:
        return os.path.join(state_dir(), CACHE_FILE)

    def _run(self, fn):
        if not self.enabled():
            return None
        with self._lock:
            try:
                os.makedirs(state_dir(), exist_ok=True)
                with contextlib.closing(sqlite3.connect(self.path(), timeout=5)) as db:
                    db.execute("CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, source, kind, payload, "
                               "fetched_at, expires_at)")
                    db.execute("DELETE FROM cache WHERE expires_at <= ?", (_now(),))
                    out = fn(db)
                    db.commit()
                    return out
            except (sqlite3.Error, OSError, ValueError):
                return None

    def get(self, key: str):
        """-> (payload, fetched_at) or None."""
        row = self._run(lambda db: db.execute("SELECT payload, fetched_at FROM cache WHERE key = ?",
                                              (key,)).fetchone())
        try:
            return (json.loads(row[0]), row[1]) if row else None
        except ValueError:
            return None

    def put(self, key: str, source: str, kind: str, payload) -> None:
        try:
            row = (key, source, kind, json.dumps(payload, ensure_ascii=False), _now(), _now() + TTL[kind])
        except (TypeError, ValueError):
            return
        self._run(lambda db: db.execute("INSERT OR REPLACE INTO cache VALUES (?, ?, ?, ?, ?, ?)", row))

    def records(self) -> list:
        """Every company record held in live listing / registry / detail rows (newest rows first)."""
        rows = self._run(lambda db: db.execute("SELECT payload FROM cache WHERE kind != 'website' "
                                               "ORDER BY fetched_at DESC LIMIT 2000").fetchall()) or []
        out = []
        for (raw,) in rows:
            try:
                p = json.loads(raw)
            except ValueError:
                continue
            if isinstance(p, dict):
                out += [r for r in (p.get("items") or ([p] if p.get("found") else [])) if isinstance(r, dict)]
        return out


# ── registry sources (the injected wrappers behind the adapter interface; no HTTP here) ──
class _RegistrySource:
    KIND, TIER, DEFAULT, ACCESS, REGIONS, ID_LOOKUP = "registry", 1, True, "json_api", (), True
    KEY = HOST = LABEL = COVERAGE = LIMITS = ""
    GIVES = FILTERS = ()
    PERSON_FORMS = ("ინდივიდუალური მეწარმე", "ფიზიკური პირი")

    def __init__(self, wrapper):
        self.w = wrapper

    def info(self) -> dict:
        return {"source": self.KEY, "label": self.LABEL, "host": self.HOST, "tier": self.TIER,
                "default": self.DEFAULT, "access": self.ACCESS, "coverage": self.COVERAGE, "gives": list(self.GIVES),
                "filters": list(self.FILTERS), "regions": [], "limits": self.LIMITS,
                "pacing_seconds": getattr(self.w, "rate_limit", None)}

    def _err(self, res: dict) -> dict:
        return {"error": res.get("error"), "error_code": res.get("error_code") or "http_error", "source": self.KEY}

    def _na(self, reason: str) -> dict:
        return {"items": [], "total": 0, "not_applicable": True, "reason": reason, "source": self.KEY}

    def _is_person(self, code, legal_form="") -> bool:
        return norm_id_code(code)[1] or any(f in str(legal_form or "") for f in self.PERSON_FORMS)

    def _lookup(self, res: dict, rec) -> dict:
        return {"found": True, **rec} if rec else {"found": False, "source": self.KEY, "note": res.get("note", "")}

    def health(self) -> dict:
        t0 = time.monotonic()
        res = self._health_call()
        out = {"source": self.KEY, "host": self.HOST, "http_status": getattr(self.w, "last_status", None),
               "elapsed_ms": int((time.monotonic() - t0) * 1000)}
        if "error" in res:
            return {**out, "ok": False, "records": 0, "error": res["error"], "error_code": res.get("error_code")}
        items = res.get("items") or []
        sample = {k: v for k, v in (items[0] if items else {}).items() if v and k in ("name", "city", "id_code")}
        out.update(ok=bool(items), records=len(items), total=res.get("total"), sample=sample)
        if not items:
            out.update(error="the health query returned no records", error_code="layout_changed")
        return out


class GeostatSource(_RegistrySource):
    KEY, HOST, LABEL = "geostat", "br-api.geostat.ge", "Geostat statistical business register"
    COVERAGE = "all registered entities of Georgia (~1.15M); legal entities only are returned here"
    GIVES = ("name", "legal_name", "id_code", "legal_form", "nace", "size", "region", "address", "phones", "emails",
             "website", "director")
    FILTERS = ("category", "city", "query")
    LIMITS = ("open API, licence: cite Geostat (საქსტატი). category = ONE NACE prefix per call; the only place "
              "filter is the region, the city is matched on the address; sole proprietors (natural persons) are "
              "excluded; statistical register - NAPR is the legal one")
    PAGE_SIZE = 100
    REGION_STEMS = {"tbilisi": "თბილის", "adjara": "აჭარ", "imereti": "იმერეთ", "kakheti": "კახეთ", "guria": "გური",
                    "kvemo_kartli": "ქვემო ქართლ", "shida_kartli": "შიდა ქართლ", "samegrelo": "სამეგრელო",
                    "samtskhe_javakheti": "სამცხე", "mtskheta_mtianeti": "მცხეთა"}

    def __init__(self, wrapper):
        super().__init__(wrapper)
        self._regions = None

    def _region(self, city_slug: str):
        """-> (code, name) of the Geostat region of a city, from the wrapper's own regions() list."""
        stem = self.REGION_STEMS.get(CITIES.get(city_slug, {}).get("region", ""))
        if not stem:
            return None
        if self._regions is None:
            res = self.w.regions()
            if "error" in res:
                return None
            self._regions = res.get("items") or []
        return next(((str(r["code"]), r["name"]) for r in self._regions if stem in str(r.get("name"))), None)

    def _record(self, e: dict) -> dict:
        addr = e.get("actual_address") if norm_city(e.get("actual_address")) else e.get("legal_address")
        slug = norm_city(addr) or next((s for s in CITIES if _mentions_city(addr, s)), "")
        return record(self.KEY, "https://br.geostat.ge/", e.get("name"), legal_name=e.get("name"),
                      id_code=e.get("id_code"), legal_form=e.get("legal_form"), nace=e.get("activity"),
                      size=e.get("size"), city=CITIES[slug]["names"][0] if slug else "", region=e.get("legal_region"),
                      address=addr, phones=str(e.get("phone") or ""), emails=str(e.get("email") or ""),
                      website=e.get("web"), director=e.get("head"), source_id=e.get("id_code"))

    def _rows(self, res: dict):
        rows = [e for e in res.get("items") or [] if isinstance(e, dict)]
        keep = [e for e in rows if not self._is_person(e.get("id_code"), e.get("legal_form"))]
        return [self._record(e) for e in keep], len(rows) - len(keep), len(rows)

    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        slug, kw, applied, not_applied, note = resolve_category(category), {}, {"active": True}, [], ""
        if slug:
            codes = CATEGORIES[slug]["nace"]
            kw["activity_code"] = codes[0]
            applied["category"] = f"NACE {codes[0]}"
            if len(codes) > 1:
                note = f"one NACE prefix per call: {codes[0]} was used, not {', '.join(codes[1:])}. "
        name = _clean(query) or ("" if slug else _clean(category))
        if name:
            kw["name"] = name
            applied["query"] = name
        if not kw:
            return self._na("give a category or a name")
        cslug = norm_city(city)
        if city:
            region = self._region(cslug)
            if region:
                kw["region_code"], applied["region"] = region[0], region[1]
            if not (region and cslug == "tbilisi"):
                not_applied.append("city")            # only the region is filtered upstream
        res = self.w.search(page=page, limit=self.PAGE_SIZE, active=True, **kw)
        if "error" in res:
            return self._err(res)
        items, excluded, raw = self._rows(res)
        last = res.get("last_page")
        return {"items": items, "total": res.get("total"), "raw_rows": raw, "page": page,
                "has_more": isinstance(last, int) and page < last, "source": self.KEY,
                "source_url": "https://br.geostat.ge/", "applied": applied, "not_applied": not_applied,
                "excluded_natural_persons": excluded,
                "note": note + "total counts every row of the register filter, sole proprietors included"}

    def company_by_id_code(self, id_code: str) -> dict:
        res = self.w.search(id_code=id_code, limit=5)
        if "error" in res:
            return self._err(res)
        items, excluded, _ = self._rows(res)
        if excluded and not items:
            return {"found": False, "source": self.KEY, "excluded_natural_persons": excluded,
                    "note": "the code belongs to a sole proprietor (natural person): not returned"}
        return self._lookup(res, items[0] if items else None)

    def _health_call(self) -> dict:
        res = self.w.search(activity_code="64.19", size="large", limit=5, active=True)
        return res if "error" in res else {"items": self._rows(res)[0], "total": res.get("total")}


class CompanyInfoSource(_RegistrySource):
    KEY, HOST, LABEL = "companyinfo", "api.companyinfo.ge", "companyinfo.ge (TI Georgia, monthly NAPR mirror)"
    COVERAGE = "legal entities of the NAPR business registry (monthly copy)"
    GIVES = ("name", "legal_name", "id_code", "legal_form", "address", "emails", "director")
    FILTERS = ("query",)
    LIMITS = ("name / ID-code lookup only (no category or city filter); individual entrepreneurs are excluded by "
              "its robots.txt; the ID lookup is the wrapper's company card = 4 paced API requests")

    def _record(self, c: dict, cid) -> dict:
        addr = c.get("address")
        slug = norm_city(addr) or next((s for s in CITIES if _mentions_city(addr, s)), "")
        form = c.get("legal_form") if not str(c.get("legal_form") or "").isdigit() else ""
        boss = next((p.get("name") for p in c.get("current_persons") or [] if isinstance(p, dict)
                     and "დირექტორ" in str(p.get("role") or "")), "")
        return record(self.KEY, f"https://www.companyinfo.ge/ka/corporations/{cid}", c.get("name"),
                      legal_name=c.get("name"), id_code=c.get("id_code"), legal_form=form,
                      city=CITIES[slug]["names"][0] if slug else "", address=addr, emails=str(c.get("email") or ""),
                      director=boss, source_id=cid)

    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        name = _clean(query) or ("" if resolve_category(category) else _clean(category))
        if not name:
            return self._na("name / ID-code lookup only: pass a company name as query")
        res = self.w.search_companies(name=name, page=page)
        if "error" in res:
            return self._err(res)
        rows = [r for r in res.get("items") or [] if isinstance(r, dict)]
        keep = [r for r in rows if not self._is_person(r.get("id_code"))]
        total, per = res.get("total"), res.get("per_page") or 0
        return {"items": [self._record(r, r.get("company_id")) for r in keep], "total": total, "raw_rows": len(rows),
                "page": page, "has_more": isinstance(total, int) and bool(per) and page * per < total,
                "source": self.KEY, "source_url": "https://www.companyinfo.ge/ka", "applied": {"query": name},
                "not_applied": [f for f, v in (("category", resolve_category(category)), ("city", city)) if v],
                "excluded_natural_persons": len(rows) - len(keep) + (res.get("excluded_individual_entrepreneurs") or 0),
                "note": "matched by name only"}

    def company_by_id_code(self, id_code: str) -> dict:
        res = self.w.company(id_code=id_code, history_limit=0)
        if "error" in res:
            return self._err(res)
        found = res.get("found") and not self._is_person(res.get("id_code"), res.get("legal_form"))
        return self._lookup(res, self._record(res, res.get("company_id")) if found else None)

    def _health_call(self) -> dict:
        return self.search(query="ბანკი")


def load_adapters() -> list:
    """Instances of every adapter class listed in the business adapter modules' SOURCES."""
    out = []
    for mod in ("business_directories_api", "business_catalogs_api", "business_extra_dirs_api",
                "business_verticals_api"):
        try:
            classes = list(getattr(__import__(mod), "SOURCES", []))
        except Exception:  # noqa: BLE001 - a broken adapter module must not take the server down
            continue
        for cls in classes:
            try:
                out.append(cls())
            except Exception:  # noqa: BLE001
                continue
    return out


class _Run:
    """What one tool call did: the sources that answered, failed or were skipped, cache hits / misses."""

    def __init__(self):
        self.t0, self.checked, self.missing, self.skipped, self.hits, self.misses = time.monotonic(), [], [], [], 0, 0

    def envelope(self) -> dict:
        return {"sources_checked": self.checked, "missing_sources": self.missing, "skipped_sources": self.skipped,
                "partial": bool(self.missing),
                "cache": {"hits": self.hits, "misses": self.misses, "enabled": _Cache.enabled()}}


class BusinessSearch:
    """Business search over the injected source adapters + the Geostat / companyinfo wrappers."""

    SOURCE_TIMEOUT = 30.0                       # seconds allowed per source call
    REGISTRY_TRUST = ("geostat", "companyinfo")  # who wins id_code / legal_name / legal_form / nace / size / director
    CONTACT_TRUST = ()                          # sources ranked first for contacts; the rest follow in adapter order
    PROBE_TIMEOUT, PROBE_MAX_BYTES, PROBE_PAUSE = 15, 1_000_000, 1.0
    CONTACT_LINK = re.compile(r"contact|კონტაქტ|დაგვიკავშირდ|контакт|kontakt", re.I)

    def __init__(self, adapters=None, geostat=None, companyinfo=None, timeout: float = 0):
        self._src = {"geostat": GeostatSource(geostat), "companyinfo": CompanyInfoSource(companyinfo)}
        for a in adapters or []:
            if getattr(a, "KEY", "") and a.KEY not in self._src:
                self._src[a.KEY] = a
        self._order = list(self.CONTACT_TRUST) + [k for k in self._src if k not in self.REGISTRY_TRUST]
        self.timeout = float(timeout) if timeout and timeout > 0 else self.SOURCE_TIMEOUT
        self._cache = _Cache()

    # ── plumbing ──
    @staticmethod
    def _err(msg: str, code: str = "bad_input", **extra) -> dict:
        return _scrub({"error": msg, "error_code": code, **extra, "warning": WARNING})

    @staticmethod
    def _finish(out: dict, run: _Run) -> dict:
        out.update(run.envelope())
        out["warning"] = WARNING
        out["elapsed_seconds"] = round(time.monotonic() - run.t0, 2)
        return _scrub(out)

    @staticmethod
    def _has_detail(src) -> bool:
        return getattr(type(src), "company", None) not in (None, bc.BusinessSource.company)

    def _merge(self, records: list) -> dict:
        return merge_records(records, self._order, self.REGISTRY_TRUST)

    def _select(self, sources, run: _Run, want=lambda s: True) -> list:
        """Source objects to run: the named ones, or every default source; unknown names -> skipped."""
        if isinstance(sources, str):
            sources = [s for s in re.split(r"[,\s]+", sources) if s]
        if not sources:
            names = [k for k, s in self._src.items() if s.DEFAULT]
        else:
            names = []
            for s in dict.fromkeys(str(x).strip().lower() for x in sources if str(x).strip()):
                if s in self._src:
                    names.append(s)
                else:
                    run.skipped.append({"source": s, "reason": f"unknown source; valid: {list(self._src)}"})
        picked = []
        for k in (k for k in self._src if k in names):
            src = self._src[k]
            if isinstance(src, _RegistrySource) and src.w is None:
                run.missing.append({"source": k, "host": src.HOST, "reason": "not configured",
                                    "error_code": "not_configured"})
            elif want(src):
                picked.append(src)
        return picked

    def _call(self, src, method: str, args: dict, refresh: bool):
        """One adapter call through the cache -> (result, cached, fetched_at). Only complete,
        error-free answers are stored."""
        kind = "registry" if isinstance(src, _RegistrySource) else "listing" if method == "search" else "detail"
        key = _scrub(f"{src.KEY}|{method}|" + json.dumps({k: (v.lower() if isinstance(v, str) else v)
                                                          for k, v in args.items()}, ensure_ascii=False, sort_keys=True))
        if not refresh:
            hit = self._cache.get(key)
            if hit:
                return hit[0], True, hit[1]
        res = getattr(src, method)(**args)
        if isinstance(res, dict) and "error" not in res and not res.get("partial") and not res.get("not_applicable"):
            self._cache.put(key, src.KEY, kind, _scrub(res))
        return res, False, None

    def _fan_out(self, jobs: list, run: _Run) -> dict:
        """jobs = [(source object, fn)], fn() -> (result, cached, fetched_at). One worker per host
        (its sources one after another), hosts in parallel, a timeout per source.
        -> {source key: result} for the sources that answered; the rest go to run.missing / run.skipped."""
        groups, outcomes, good = {}, {}, {}
        for src, fn in jobs:
            groups.setdefault(src.HOST, []).append((src, fn))

        def run_group(group):
            for src, fn in group:
                t0 = time.monotonic()
                state, val = _run_with_timeout(fn, self.timeout)
                outcomes[src.KEY] = (state, val, int((time.monotonic() - t0) * 1000))

        if groups:
            ex = ThreadPoolExecutor(max_workers=len(groups), thread_name_prefix="business")
            wait([ex.submit(run_group, g) for g in groups.values()],
                 timeout=self.timeout * max(len(g) for g in groups.values()) + 2)
            ex.shutdown(wait=False)
        for src, _ in jobs:
            state, val, ms = outcomes.get(src.KEY, ("timeout", None, None))
            res, cached, fetched = val if state == "ok" and isinstance(val, tuple) else (None, False, None)
            miss = {"source": src.KEY, "host": src.HOST}
            if state == "timeout":
                run.missing.append({**miss, "reason": f"timeout after {self.timeout:g}s", "error_code": "timeout"})
            elif state == "raised":
                run.missing.append({**miss, "reason": _short(f"{type(val).__name__}: {val}"),
                                    "error_code": "internal_error"})
            elif not isinstance(res, dict):
                run.missing.append({**miss, "reason": f"unexpected result type {type(res).__name__}",
                                    "error_code": "layout_changed"})
            elif "error" in res:
                run.misses += 1
                run.missing.append({**miss, "reason": _short(res["error"]),
                                    "error_code": res.get("error_code") or "http_error"})
            elif res.get("not_applicable"):
                run.skipped.append({"source": src.KEY, "reason": res.get("reason") or "not applicable"})
            else:
                run.hits, run.misses = run.hits + cached, run.misses + (not cached)
                entry = {"source": src.KEY, "host": src.HOST, "cached": cached, "elapsed_ms": ms}
                if cached and fetched:
                    entry["fetched_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(fetched))
                good[src.KEY] = (res, entry)
                run.checked.append(entry)
        return good

    def _listing(self, good: dict, city_slug: str, city: str, query: str, cat_slug: str, cat_text: str):
        """Records of every listing answer, after the local filters for what a source could not apply."""
        records, counts, excluded, more = [], {}, 0, False
        for key, (res, entry) in good.items():
            rows = [r for r in res.get("items") or [] if isinstance(r, dict)]
            counts[key] = res.get("raw_rows", len(rows))
            excluded += res.get("excluded_natural_persons") or 0
            more = more or bool(res.get("has_more"))
            na = res.get("not_applied") or []
            keep = rows
            if "city" in na and city:
                def in_city(r):
                    place = f"{r.get('city')} {r.get('address')}"
                    return (r.get("city_slug") == city_slug or _mentions_city(place, city_slug)) if city_slug \
                        else city.lower() in place.lower()
                keep = [r for r in keep if in_city(r)]
            for flt, needles in (("query", [query]), ("category", self._needles(cat_slug, cat_text))):
                if flt in na and any(needles):
                    keep = [r for r in keep if self._text_hit(r, needles)]
            entry.update(records=len(keep), total=res.get("total"), source_url=res.get("source_url"),
                         applied=res.get("applied") or {}, not_applied=na)
            if len(keep) < len(rows):
                entry["filtered_out_locally"] = len(rows) - len(keep)
            if res.get("note"):
                entry["note"] = res["note"]
            records += keep
        return records, counts, excluded, more

    @staticmethod
    def _needles(cat_slug: str, cat_text: str) -> list:
        c = CATEGORIES.get(cat_slug)
        return (c["ka"] + c["en"] + c["ru"]) if c else [cat_text]

    @staticmethod
    def _text_hit(rec: dict, needles: list) -> bool:
        text = " ".join([rec.get("name") or "", rec.get("legal_name") or "", rec.get("description") or "",
                         rec.get("nace") or ""] + list(rec.get("categories") or [])).lower()
        return any(n and n.lower() in text for n in needles)

    # ── 1. search ──
    def search(self, category: str = "", city: str = "", query: str = "", sources=None, limit: int = 25,
               page: int = 1, refresh: bool = False) -> dict:
        """Businesses by category and / or name, optionally in one city: page N of every source, merged."""
        cat, city, query = _clean(category), _clean(city), _clean(query)
        if not (cat or query):
            return self._err("give a category or a query (a city alone is too broad)")
        if any(len(x) > 120 for x in (cat, city, query)):
            return self._err("category, city and query must be at most 120 characters each")
        try:
            limit, page = int(limit), int(page)
        except (TypeError, ValueError):
            return self._err("limit and page must be integers")
        if not 1 <= limit <= 100 or not 1 <= page <= 500:
            return self._err("limit must be 1..100 and page 1..500")
        run = _Run()
        cat_slug, city_slug = resolve_category(cat), norm_city(city)
        fallback = cat if cat and not cat_slug and not query else ""
        resolved = {"category": cat_slug, "category_input": cat, "city": city_slug, "city_input": city,
                    "query": query, "page": page}
        if cat and not cat_slug:
            resolved["category_note"] = ("not a known category: passed to the sources as written"
                                         + (" and used as a name query where a source has no such category"
                                            if fallback else ""))
        if city and not city_slug:
            resolved["city_note"] = "not a known city: passed to the sources as written"
        picked = self._select(sources, run)
        if not picked and not run.missing:
            return self._err("no usable source in `sources`", skipped_sources=run.skipped)
        args = {"category": cat_slug or cat, "city": city_slug or city, "query": query, "page": page}

        def job(src):
            out = self._call(src, "search", args, refresh)
            if fallback and isinstance(out[0], dict) and out[0].get("not_applicable"):
                out = self._call(src, "search", {**args, "category": "", "query": fallback}, refresh)
            return out

        good = self._fan_out([(s, lambda s=s: job(s)) for s in picked], run)
        records, counts, excluded, more = self._listing(good, city_slug, city, query, cat_slug, cat)
        merged = self._merge(records)
        items = merged["items"]
        out = {"query_resolved": resolved, "items": items[:limit], "total_returned": min(len(items), limit),
               "total_unique": len(items), "truncated_by_limit": len(items) > limit, "source_counts": counts,
               "duplicates_merged": len(records) - len(items), "has_more": more,
               "excluded_natural_persons": excluded, "generic_keys": merged["generic_keys"]}
        return self._finish(out, run)

    # ── 2. company ──
    def company(self, id_code: str = "", name: str = "", city: str = "", refresh: bool = False) -> dict:
        """One company by ID code, or by name (+ city)."""
        run = _Run()
        res, _ = self._company(id_code, name, city, refresh, run)
        return res if "error" in res else self._finish(res, run)

    def _company(self, id_code, name, city, refresh, run: _Run):
        """-> (result without the envelope, the member records behind it)."""
        raw, name, city = str(id_code or "").strip(), _clean(name), _clean(city)
        if raw:
            code, personal = norm_id_code(raw)
            if personal:
                return self._err("an 11-digit number is a natural person's personal number: business tools take "
                                 "the 9-digit ID code of a company only"), []
            if not code or not re.fullmatch(r"[\d\s-]+", raw):
                return self._err("id_code must be the 9-digit ID code of a company"), []
            jobs = [(s, lambda s=s: self._call(s, "company_by_id_code", {"id_code": code}, refresh))
                    for s in self._select(None, run, lambda s: getattr(s, "ID_LOOKUP", False))]
            good = self._fan_out(jobs, run)
            members = []
            for key, (res, entry) in good.items():
                entry["found"] = bool(res.get("found"))
                if res.get("found"):
                    members.append({**{k: v for k, v in res.items() if k != "found"}, "id_code": code})
            query = {"id_code": code}
            if not members:
                return {"found": False, "query": query,
                        "note": "no source returned this ID code - not proof that the company does not exist"}, []
            return self._one(members, "id_code", query), members
        if len(name) < 2:
            return self._err("give id_code (9 digits) or name (+ city)"), []
        if len(name) > 120 or len(city) > 120:
            return self._err("name and city must be at most 120 characters each"), []
        city_slug = norm_city(city)
        args = {"category": "", "city": city_slug or city, "query": name, "page": 1}
        jobs = [(s, lambda s=s: self._call(s, "search", args, refresh)) for s in self._select(None, run)]
        good = self._fan_out(jobs, run)
        records, _, _, _ = self._listing(good, city_slug, city, name, "", "")
        merged = self._merge(records)
        want = _nk(name)

        def keys_of(item):
            return {_nk(item[f]) for f in ("name", "legal_name") if item[f]}

        # exact name, else a listed name that extends the asked one, else one the asked name extends
        tiers = [[i for i, it in enumerate(merged["items"]) if any(test(k) for k in keys_of(it))]
                 for test in (lambda k: k == want, lambda k: len(want) >= 3 and want in k,
                              lambda k: len(k) >= 3 and k in want)]
        exact, pick = tiers[0], next((t for t in tiers if t), [])
        query = {"name": name, "city": city_slug or city}
        if not pick:
            return {"found": False, "query": query, "candidates": [],
                    "note": "no source returned a business with this name - not proof that it does not exist"}, []
        if len(pick) > 1:
            cands = [{k: merged["items"][i][k] for k in ("company_key", "name", "legal_name", "id_code", "city",
                                                         "address", "website", "sources_count")} for i in pick[:10]]
            return {"found": False, "ambiguous": True, "query": query, "candidates": cands,
                    "note": "several businesses match this name: nothing was guessed - call again with the "
                            "id_code, or with name + city"}, []
        members = [records[i] for i in merged["groups"][pick[0]]]
        members += self._details(merged["items"][pick[0]], members, refresh, run)
        return self._one(members, "exact_name" if exact else "partial_name", query), members

    def _details(self, item: dict, members: list, refresh: bool, run: _Run) -> list:
        """At most ONE detail request per source for the chosen company."""
        jobs, code = [], item.get("id_code")
        have = {m["source"]: m.get("source_id") for m in members}
        for key, src in self._src.items():
            if isinstance(src, _RegistrySource) and (src.w is None or key in have and key == "geostat"):
                continue                                    # a Geostat row is already the full record
            if have.get(key) and self._has_detail(src):
                jobs.append((src, lambda s=src: self._call(s, "company", {"source_id": have[s.KEY]}, refresh)))
            elif code and getattr(src, "ID_LOOKUP", False) and (key in have or src.DEFAULT):
                jobs.append((src, lambda s=src: self._call(s, "company_by_id_code", {"id_code": code}, refresh)))
        out = []
        for key, (res, entry) in self._fan_out(jobs, run).items():
            entry.update(detail=True, found=bool(res.get("found")))
            if res.get("found") and (not code or res.get("id_code") in ("", None, code)):
                out.append({k: v for k, v in res.items() if k != "found"})
        return out

    def _one(self, members: list, match: str, query: dict) -> dict:
        item = _combine(members, self._order, self.REGISTRY_TRUST)
        keys = _key_order(k for m in members for k in identity_keys(m))
        item.update(company_key=_company_key(keys, item["name"]), identity_keys=keys)
        return {"found": True, "match": match, "query": query, **item}

    # ── 3. contacts ──
    def contacts(self, id_code: str = "", company_key: str = "", name: str = "", city: str = "", website: str = "",
                 probe_website: bool = True, refresh: bool = False) -> dict:
        """Contacts of one company, each with the source it came from."""
        run = _Run()
        key, site_in = _clean(company_key), _clean(website)
        site = norm_website(site_in) if site_in else ""
        if site_in and not site:
            return self._err("website must be the company's own site (not a social network or a listing page)")
        members, res = [], None
        if key:
            kind, _, value = key.partition(":")
            if kind == "id":
                id_code = value
            elif kind == "domain" and norm_website(value):
                site = site or norm_website(value)
            elif kind in ("phone", "name", "social") and value:
                hit = [r for r in self._cache.records() if key in identity_keys(r)]
                if not hit:
                    return self._err(f"{key} is no longer in the response cache (or the cache is off): call "
                                     "business_contacts with name + city, or with website", "not_found")
                uniq = [r for i, r in enumerate(hit) if r not in hit[:i]]
                m = self._merge(uniq)
                group = next((g for it, g in zip(m["items"], m["groups"]) if key in it["identity_keys"]), m["groups"][0])
                members = [uniq[i] for i in group]
                res = self._one(members, "company_key", {"company_key": key})
                run.hits += 1
            else:
                return self._err("company_key must be a key returned by business_search (id:… / phone:… / "
                                 "domain:… / social:… / name:…)")
        if res is None and (str(id_code or "").strip() or _clean(name)):
            res, members = self._company(id_code, name, city, refresh, run)
            if "error" in res:
                return res
            if not res.get("found") and not site:
                return self._finish({**res, "contacts": []}, run)
        elif res is None and not site:
            return self._err("give id_code, company_key, name (+ city) or website")
        found = bool(res and res.get("found"))
        out = {"found": found, "query": (res or {}).get("query") or {"website": site}}
        if found:
            out.update({k: res.get(k) for k in ("match", "company_key", "name", "legal_name", "id_code", "city",
                                                "address", "sources", "sources_count")})
        else:
            out["company_key"] = "domain:" + norm_domain(site)
        rows = []

        def add(kind, value, src, url, **extra):
            old = next((r for r in rows if r["type"] == kind and r["value"] == value), None)
            if old and src != old["source"] and src not in old.setdefault("also_in", []):
                old["also_in"].append(src)
            elif value and not old:
                rows.append({"type": kind, "value": value, **extra, "source": src, "source_url": url})

        order = {s: i for i, s in enumerate(self._order + list(self.REGISTRY_TRUST))}
        for m in sorted(members, key=lambda m: order.get(m.get("source"), 99)):
            src, url = m.get("source"), m.get("source_url")
            for kind, values in (("phone", m.get("phones")), ("email", m.get("emails")),
                                 ("website", [m.get("website")]), ("social", m.get("socials")),
                                 ("director", [m.get("director")])):
                for v in values or []:
                    add(kind, v, src, url)
            cp = m.get("contact_person")
            if isinstance(cp, dict) and cp.get("name"):
                add("contact_person", cp["name"], src, url, **{k: cp[k] for k in ("role", "phone", "email")
                                                               if cp.get(k)})
        site = site or (res or {}).get("website") or ""
        if not probe_website:
            out["website_probe"] = {"skipped": "probe_website=false"}
        elif not site:
            out["website_probe"] = {"skipped": "no_website"}
        else:
            area = CITIES.get((res or {}).get("city_slug") or norm_city(city), {}).get("area_code", "")
            probe, cached = self._probe_cached(site, area, refresh)
            if "error" in probe:
                run.misses += 1
                run.missing.append({"source": "website", "host": norm_domain(site), "reason": _short(probe["error"]),
                                    "error_code": probe.get("error_code")})
            else:
                run.hits, run.misses = run.hits + cached, run.misses + (not cached)
                run.checked.append({"source": "website", "host": norm_domain(site), "cached": cached})
            for c in probe.pop("contacts", []):
                add(c["type"], c["value"], "website", c["source_url"])
            out["website_probe"] = probe
        out.update(contacts=rows, contacts_count=len(rows))
        return self._finish(out, run)

    # ── website probe (SSRF-guarded, robots.txt honoured) ──
    def _fetch_public(self, url: str, max_bytes: int = 0):
        """One GET of a caller-supplied URL -> (text, final_url, status, None) or (None, url, status, error)."""
        reason = _check_public_url(url)
        if reason:
            return None, url, None, {"error": f"refused: {reason}", "error_code": "non_public_host"}
        req = urllib.request.Request(url, headers={"User-Agent": bc.UA, "Accept-Language": "ka,en;q=0.8",
                                                   "Accept": "text/html,text/plain;q=0.9,*/*;q=0.5"})
        try:
            with _safe_opener().open(req, timeout=self.PROBE_TIMEOUT) as resp:
                final, status = resp.geturl(), getattr(resp, "status", 200)
                reason = _check_public_url(final) if final != url else ""
                if reason:
                    return None, final, status, {"error": f"redirect refused: {reason}",
                                                 "error_code": "non_public_host"}
                raw = resp.read((max_bytes or self.PROBE_MAX_BYTES) + 1)[:max_bytes or self.PROBE_MAX_BYTES]
            return raw.decode("utf-8", errors="replace"), final, status, None
        except urllib.error.HTTPError as e:
            refused = "redirect refused" in str(e.reason)
            code = "non_public_host" if refused else {403: "blocked", 429: "rate_limited",
                                                      404: "not_found"}.get(e.code, "http_error")
            return None, url, e.code, {"error": f"HTTP {e.code} {e.reason}", "error_code": code}
        except Exception as e:  # noqa: BLE001 - network errors are reported, never retried here
            return None, url, None, {"error": f"{type(e).__name__}: {e}", "error_code": "network_error"}

    def _probe_cached(self, site: str, area: str, refresh: bool):
        key = "website|probe|" + json.dumps([norm_domain(site), area])
        hit = None if refresh else self._cache.get(key)
        if hit:
            return hit[0], True
        probe = self._probe_website(site, area)
        if "error" not in probe:
            self._cache.put(key, "website", "website", _scrub(probe))
        return probe, False

    def _probe_website(self, site: str, area: str = "") -> dict:
        """Home page + at most ONE contact page of a company's own site (3 requests with robots.txt)."""
        p = urllib.parse.urlsplit(site)
        origin = f"{p.scheme}://{p.netloc}"
        text, _, status, err = self._fetch_public(origin + "/robots.txt", 200_000)
        rp = urllib.robotparser.RobotFileParser()
        if status in (401, 403):
            return {"url": site, "skipped": "robots_disallowed", "note": f"robots.txt answered HTTP {status}"}
        if err and not (status and 400 <= status < 500 and status != 429):      # another 4xx = no robots.txt
            return {**err, "url": site, "step": "robots.txt"}
        rp.parse((text or "").splitlines())
        if not rp.can_fetch(bc.UA, site):
            return {"url": site, "skipped": "robots_disallowed"}
        time.sleep(self.PROBE_PAUSE)
        page, final, status, err = self._fetch_public(site)
        if err:
            return {**err, "url": site, "step": "home page"}
        if bc.looks_like_challenge(page):
            return {"error": "the site answered with an anti-bot / CAPTCHA page; it is not worked around",
                    "error_code": "captcha_required", "url": site}
        contacts, pages = extract_contacts(page, final, area), [{"url": final, "http_status": status}]
        link = None
        for href, label in re.findall(r"<a\b[^>]*?href=[\"']([^\"'#]+)[\"'][^>]*>(.{0,300}?)</a>", page, re.S | re.I):
            url = urllib.parse.urljoin(final, _html_lib.unescape(href.strip()))
            if (self.CONTACT_LINK.search(href + " " + re.sub(r"<[^>]+>", " ", label))
                    and norm_domain(url) == norm_domain(final) and url.rstrip("/") != final.rstrip("/")):
                link = url                                  # same site only; one contact page at most
                break
        out = {"url": final, "robots": "allowed"}
        if link and not rp.can_fetch(bc.UA, link):
            out["contact_page"] = {"url": link, "skipped": "robots_disallowed"}
        elif link:
            time.sleep(self.PROBE_PAUSE)
            page2, final2, status2, err2 = self._fetch_public(link)
            if err2:
                out["contact_page"] = {"url": link, **err2}
            else:
                pages.append({"url": final2, "http_status": status2})
                contacts += [c for c in extract_contacts(page2, final2, area)
                             if (c["type"], c["value"]) not in {(x["type"], x["value"]) for x in contacts}]
        out.update(pages_fetched=pages, contacts=contacts, contacts_found=len(contacts))
        return out

    # ── 4. sources ──
    def sources(self) -> dict:
        """Every source: what it gives, access, coverage, limits, tier, default or opt-in."""
        rows = []
        for key, src in self._src.items():
            reg = isinstance(src, _RegistrySource)
            rows.append({**src.info(), "kind": "registry" if reg else "directory", "opt_in": not src.DEFAULT,
                         "id_lookup": bool(getattr(src, "ID_LOOKUP", False)), "detail_lookup": self._has_detail(src),
                         "configured": not reg or src.w is not None})
        extra = [x for mod in ("business_directories_api", "business_catalogs_api")
                 for x in getattr(sys.modules.get(mod), "NOT_WRAPPED", []) if isinstance(x, dict)]
        return _scrub({"sources": rows, "default_sources": [r["source"] for r in rows if r["default"]],
                       "opt_in_sources": [r["source"] for r in rows if not r["default"]],
                       "not_wrapped": NOT_WRAPPED + extra,
                       "cache": {"enabled": _Cache.enabled(), "what": "adapter responses only, never companies",
                                 "ttl_days": {k: v // DAY for k, v in TTL.items()},
                                 "disable": f"{CACHE_ENV}=off"},
                       "note": "opt-in sources run only when named in `sources`; a source can be down at any "
                               "time - business_health checks them live",
                       "warning": WARNING})

    # ── 5. dedupe_plan (pure) ──
    def dedupe_plan(self, records=None) -> dict:
        """Identity rules (no argument), or the duplicate groups among the caller's own records."""
        if records is None:
            return {**RULES, "max_records": MAX_DEDUPE_RECORDS,
                    "record_fields": [f for f in RECORD_FIELDS if f not in ("lat", "lon")], "warning": WARNING}
        if not isinstance(records, list) or not all(isinstance(r, dict) for r in records):
            return self._err("records must be a list of objects in the record shape (see record_fields)")
        if not records or len(records) > MAX_DEDUPE_RECORDS:
            return self._err(f"give 1..{MAX_DEDUPE_RECORDS} records per call (got {len(records)})")
        norm = []
        for i, r in enumerate(records):
            kw = {}
            for f in RECORD_FIELDS[1:-3]:
                v = r.get(f)
                if v in (None, "") or f == "contact_person" and not isinstance(v, dict):
                    continue
                if f in ("lat", "lon"):
                    kw[f] = v if isinstance(v, (int, float)) and not isinstance(v, bool) else None
                elif f in _LIST_FIELDS and isinstance(v, (list, tuple)):
                    kw[f] = [str(x) for x in v if x]
                else:
                    kw[f] = v if isinstance(v, (str, dict)) else str(v)
            norm.append(record(_clean(r.get("source")) or "caller", _clean(r.get("source_url")), r.get("name"),
                               source_id=r.get("source_id") or "", **kw))
        m = merge_records(norm, self._order, self.REGISTRY_TRUST)
        groups = [{"company_key": it["company_key"], "members": g, "merged_on": it["merged_on"], "merged": it}
                  for it, g in zip(m["items"], m["groups"]) if len(g) > 1]
        singles = sorted(({"index": g[0], "company_key": it["company_key"]}
                          for it, g in zip(m["items"], m["groups"]) if len(g) == 1), key=lambda s: s["index"])
        return _scrub({"records": len(records), "unique_companies": len(m["items"]), "groups": groups,
                       "singletons": singles, "conflicts": m["conflicts"], "generic_keys": m["generic_keys"],
                       "note": "members are indexes into your list; nothing was stored or fetched",
                       "warning": WARNING})

    # ── 6. health ──
    def health(self, sources=None) -> dict:
        """One cheap live request per source (never cached)."""
        run = _Run()
        picked = self._select(sources, run)
        if not picked and not run.missing:
            return self._err("no usable source in `sources`", skipped_sources=run.skipped)
        box = {}

        def job(src):
            box[src.KEY] = res = src.health()
            return ({"items": []} if res.get("ok") else
                    {"error": res.get("error") or "health check failed", "error_code": res.get("error_code")}), 0, 0

        self._fan_out([(s, lambda s=s: job(s)) for s in picked], run)
        failed = {m["source"]: m for m in run.missing}
        rows = []
        for src in picked + [self._src[k] for k in failed if self._src[k] not in picked]:
            h, miss = box.get(src.KEY) or {}, failed.get(src.KEY) or {}
            row = {"source": src.KEY, "host": src.HOST, "ok": bool(h.get("ok")) and not miss,
                   "http_status": h.get("http_status"), "records": h.get("records", 0),
                   "elapsed_ms": h.get("elapsed_ms"), "error_code": miss.get("error_code")}
            if miss:
                row["error"] = miss.get("reason")
            if h.get("sample"):
                row["sample"] = h["sample"]
            rows.append(row)
        bad = [r["source"] for r in rows if not r["ok"]]
        return _scrub({"sources": rows, "summary": {"checked": len(rows), "ok": len(rows) - len(bad),
                                                    "failed": len(bad), "failed_sources": bad},
                       "skipped_sources": run.skipped, "warning": WARNING,
                       "elapsed_seconds": round(time.monotonic() - run.t0, 2)})


_JUNK_MAIL = ("sentry.io", "wixpress.com", "example.com", "domain.com", "email.com")


def extract_contacts(page: str, page_url: str, area_code: str = "") -> list:
    """Business contacts of one HTML page: mailto: / tel: links, e-mails in the visible text,
    Facebook / Instagram / LinkedIn company links -> [{type, value, source: "website", source_url}]."""
    out, seen = [], set()

    def add(kind, value):
        if value and (kind, value) not in seen and sum(k == kind for k, _ in seen) < 10:
            seen.add((kind, value))
            out.append({"type": kind, "value": value, "source": "website", "source_url": page_url})

    hrefs = [_html_lib.unescape(h).strip() for h in re.findall(r"href=[\"']([^\"']+)[\"']", page or "", re.I)]
    for h in hrefs:
        low = h.lower()
        if low.startswith("tel:"):
            add("phone", norm_phone(urllib.parse.unquote(h[4:]), area_code))
        elif low.startswith("mailto:"):
            add("email", norm_email(urllib.parse.unquote(h)))
    text = _html_to_text(page or "")
    for m in re.finditer("@", text):            # a bounded window around each "@": linear on any page
        left = re.search(r"[A-Za-z0-9._%+-]+$", text[max(0, m.start() - 64):m.start()])
        right = re.match(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", text[m.end():m.end() + 190])
        e = norm_email(left.group() + "@" + right.group()) if left and right else ""
        if e and not e.split("@")[1].endswith(_JUNK_MAIL):
            add("email", e)
    for h in hrefs:
        host = bc._host(h)
        company_page = "/company/" in urllib.parse.urlsplit(h if "://" in h else "http://" + h).path
        if social_key(h) or (bc._host_in(host, ("linkedin.com",)) and company_page):
            add("social", h if h.lower().startswith("http") else "https://" + h.lstrip("/"))
    return out


if __name__ == "__main__":
    from registries_api import CompanyInfoAPI, GeostatRegisterAPI

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    bs = BusinessSearch(adapters=load_adapters(), geostat=GeostatRegisterAPI(), companyinfo=CompanyInfoAPI())
    print(f"sources: {list(bs._src)}  cache: {_Cache.path() if _Cache.enabled() else 'off'}")
    health, failed = bs.health(list(bs._src)), 0
    for row in health["sources"]:
        sample = "; ".join(f"{k}={v}" for k, v in list((row.get("sample") or {}).items())[:3])
        print(f"CHECK {row['source']}: HTTP {row['http_status']}, {row['records']} records, {sample or '-'}, "
              f"{row['elapsed_ms']} ms" + ("" if row["ok"] else f"  FAILED {row['error_code']}: {row.get('error')}"))
        failed += not row["ok"]
    first = bs.search(category="სასტუმრო", city="ბათუმი", refresh=True)
    print(f"\nsearch(სასტუმრო, ბათუმი): raw rows per source {first.get('source_counts')}, "
          f"{first.get('total_unique')} unique companies after dedupe ({first.get('duplicates_merged')} merged, "
          f"{first.get('excluded_natural_persons')} sole proprietors excluded), {first.get('elapsed_seconds')} s")
    for m in first.get("missing_sources") or []:
        print(f"  MISSING {m['source']}: {m['error_code']} {m['reason']}")
    for s in first.get("skipped_sources") or []:
        print(f"  skipped {s['source']}: {s['reason']}")
    for it in (first.get("items") or [])[:5]:
        print(f"  {it['company_key']} | {it['name']} | {it['phones'][:1]} | {it['website']} | "
              f"{[s['source'] for s in it['sources']]}")
    second = bs.search(category="სასტუმრო", city="ბათუმი")
    live = (second.get("cache") or {}).get("misses")
    print(f"same search again: {live} live requests, {(second.get('cache') or {}).get('hits')} served from cache")
    failed += "error" in first or bool(first.get("missing_sources"))
    failed += bool(_Cache.enabled() and live)
    print("\nRESULT:", "FAILED" if failed else "OK")
    sys.exit(1 if failed else 0)
