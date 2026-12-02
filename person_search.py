#!/usr/bin/env python3
"""
person_search.py — one cross-registry person lookup on top of the existing wrappers
====================================================================================
`PersonSearch.find()` fans a person query out to the public sources that can answer it
and returns the hits GROUPED BY SOURCE, each hit tagged `match`:

  * id_confirmed — the source was queried by the personal number / ID code,
  * name_only    — the source was queried by name: a CANDIDATE, never "the person".

Name hits are never merged into a profile. When name-mode hits carry personal numbers
they are surfaced as `candidate_identities`, so the agent can pick the right person and
re-run `find(number=...)`; only id_confirmed hits may be attributed to that person.

Pure aggregation, zero dependencies: wrappers are passed in (no HTTP here), exactly like
research.LegalResearch. Concurrency: sources are grouped by HOST; each host group runs its
sources one after another in one worker thread, the groups run in parallel — so no host
ever receives two requests at once from one find() call. Every source call gets its own
timeout; a failing / late source is listed in `missing_sources`, never dropped silently.

Usage:
    ps = PersonSearch(company_registry=CompanyRegistryAPI(), lien_registry=LienRegistryAPI(), ...)
    ps.find(first_name="გიორგი", last_name="ბერიძე")          # name mode (both names required)
    ps.find(number="01001000001", sources=["liens", "movable_pledges"])   # number mode
"""

import copy
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, timedelta
from typing import Optional

from registries_api import WARNING as _REG_WARNING, _ident

# ── Source table ───────────────────────────────────────────────

# key → {"modes": [...], "host": ..., "opt_in": bool, "label": ...}; order = query order.
PERSON_SOURCES = {
    "company_participations": {"modes": ["name", "number"], "host": "enreg.reestri.gov.ge", "opt_in": False,
                               "label": "Companies where the person is registered founder/partner (enreg)"},
    "company_applicants": {"modes": ["name", "number"], "host": "enreg.reestri.gov.ge", "opt_in": False,
                           "label": "Company-registry applications filed by the person (enreg)"},
    "liens": {"modes": ["name", "number"], "host": "naprlmr.reestri.gov.ge", "opt_in": False,
              "label": "Current liens: seizures, prohibitions, tax liens (naprlmr)"},
    "lien_applications": {"modes": ["name", "number"], "host": "naprlmr.reestri.gov.ge", "opt_in": False,
                          "label": "Lien-registry applications filed by the person (naprlmr)"},
    "movable_pledges": {"modes": ["number"], "host": "mmr.reestri.gov.ge", "opt_in": False,
                        "label": "Movable-property pledges / leasing where the number is a party (mmr)"},
    "property_applications": {"modes": ["name"], "host": "naprweb.reestri.gov.ge", "opt_in": False,
                              "label": "Real-estate application book by name, last 3 days only (naprweb)"},
    "companyinfo_people": {"modes": ["name", "number"], "host": "api.companyinfo.ge", "opt_in": False,
                           "label": "Directors/partners graph (companyinfo.ge, Transparency International)"},
    "geostat_directors": {"modes": ["name"], "host": "br-api.geostat.ge", "opt_in": False,
                          "label": "Business register: entities by director name (Geostat)"},
    "geostat_partners": {"modes": ["name"], "host": "br-api.geostat.ge", "opt_in": False,
                         "label": "Business register: entities by partner name (Geostat)"},
    "political_donations": {"modes": ["name", "number"], "host": "monitoring.sao.ge", "opt_in": False,
                            "label": "Political donations (State Audit Office monitoring)"},
    "court_notices": {"modes": ["name"], "host": "ecd.court.ge", "opt_in": False,
                      "label": "Court notices served by publication (ecd.court.ge)"},
    "insolvency": {"modes": ["name"], "host": "ecourt.ge", "opt_in": False,
                   "label": "Insolvency filings by participant name (ecourt.ge)"},
    "court_hearings": {"modes": ["name"], "host": "tcc.court.ge", "opt_in": False,
                       "label": "Upcoming Tbilisi City Court hearings by party (tcc.court.ge)"},
    "lawyers": {"modes": ["name"], "host": "gba.ge", "opt_in": False,
                "label": "Georgian Bar Association members list (gba.ge)"},
    "notaries": {"modes": ["name"], "host": "api.my.gov.ge", "opt_in": False,
                 "label": "Notary directory (api.my.gov.ge)"},
    "auditors": {"modes": ["name"], "host": "saras.gov.ge", "opt_in": False,
                 "label": "Statutory auditors register (saras.gov.ge)"},
    "certified_accountants": {"modes": ["name"], "host": "saras.gov.ge", "opt_in": False,
                              "label": "Certified accountants register (saras.gov.ge)"},
    "aml_accountants": {"modes": ["name"], "host": "saras.gov.ge", "opt_in": False,
                        "label": "AML/CFT register of professional-service accountants (saras.gov.ge)"},
    "saras_notices": {"modes": ["name"], "host": "saras.gov.ge", "opt_in": False,
                      "label": "SARAS sanctions / acts served by publication on auditors (saras.gov.ge; "
                               "current notices only)"},
    "mediators": {"modes": ["name"], "host": "mediators.ge", "opt_in": False,
                  "label": "Mediators Association list (mediators.ge)"},
    "asset_declarations": {"modes": ["name"], "host": "declaration.acb.gov.ge", "opt_in": True,
                           "label": "Officials' asset declarations (declaration.acb.gov.ge; opt-in, paced 5 s)"},
    "sakpatenti": {"modes": ["name"], "host": "www.sakpatenti.gov.ge", "opt_in": True,
                   "label": "Trademarks by owner (sakpatenti.gov.ge; opt-in, robots-restricted)"},
}

# source key → PersonSearch constructor argument holding its wrapper
_WRAPPER_ARG = {
    "company_participations": "company_registry", "company_applicants": "company_registry",
    "liens": "lien_registry", "lien_applications": "lien_registry", "movable_pledges": "pledge_registry",
    "property_applications": "property_registry", "companyinfo_people": "companyinfo",
    "geostat_directors": "geostat", "geostat_partners": "geostat", "political_donations": "political_finance",
    "court_notices": "court_notices", "insolvency": "insolvency", "court_hearings": "hearings",
    "lawyers": "lawyers", "notaries": "notaries", "auditors": "auditors", "mediators": "mediators",
    "asset_declarations": "declarations", "sakpatenti": "sakpatenti",
    "certified_accountants": "saras_registers", "aml_accountants": "saras_registers",
    "saras_notices": "saras_registers",
}

# Personal-number field of a hit, per source (only fields that identify the PERSON searched for,
# not the company / other party of the row).
_NUMBER_FIELD = {
    "companyinfo_people": "id_number",
    "political_donations": "donor_id_number",
    "geostat_directors": "head_id_number",
    "geostat_partners": "partner_id_number",
}

# ── Warning (registries_api.WARNING extended) ──────────────────

WARNING = copy.deepcopy(_REG_WARNING)
WARNING["ka"] += (" ამ ძიების შედეგები მოიცავს რეესტრების ჩანაწერებს, სასამართლო შეტყობინებებსა და "
                  "სხდომებს და პოლიტიკური შემოწირულობების ჩანაწერებს. ერთი და იგივე სახელისა და გვარის "
                  "მქონე პირები ხშირია; ოფიციალური ამონაწერი / სასამართლოს ჩანაწერი უპირატესია; ცარიელი "
                  "შედეგი არ ადასტურებს არარსებობას. არ შეადგინოთ კერძო პირის პროფილი.")
WARNING["en"] += (" These person-search results combine registry records, court notices / hearings and "
                  "political-donation records. People with the same name are common; the official extract / "
                  "court record prevails; an empty result is not proof of absence. Do not compile a "
                  "profile of a private individual.")
WARNING["agent_instruction"] += (" Name matches are not identity matches: report name_only hits as "
                                 "candidates only, and list missing_sources (partial=true) so the user knows "
                                 "which registries were NOT checked.")

CANDIDATE_INSTRUCTION = ("Name matches are not identity matches. Pick the right person by personal number and "
                         "re-run person_find in number mode with it; only id_confirmed hits may be attributed "
                         "to that person.")

# Names: letters (any script), inner spaces, hyphens, apostrophes, dots; no digits / wildcards.
_NAME_RE = re.compile(r"[^\W\d_](?:[^\W\d_]|[\s.'’-])*")
DEFAULT_TIMEOUT = 45.0
_MARGIN = 2.0


def _mask(number: str) -> str:
    return "*" * (len(number) - 4) + number[-4:]


def _scrub(obj, number: str, masked: str):
    """Replace the full queried number by its masked form in every string (number mode)."""
    if isinstance(obj, str):
        return obj.replace(number, masked) if number in obj else obj
    if isinstance(obj, list):
        return [_scrub(o, number, masked) for o in obj]
    if isinstance(obj, dict):
        return {(_scrub(k, number, masked) if isinstance(k, str) else k): _scrub(v, number, masked)
                for k, v in obj.items()}
    return obj


def _short(msg, n: int = 300) -> str:
    s = str(msg)
    return s if len(s) <= n else s[:n] + "…"


# ── Per-source calls (wrapper method + the person's keys) ──────

def _call_participations(w, q):
    return w.find_participations(id_code=q["number"]) if q["mode"] == "number" else \
        w.find_participations(first_name=q["first"], last_name=q["last"])


def _call_applicants(w, q):
    return w.search_applicants(id_code=q["number"]) if q["mode"] == "number" else \
        w.search_applicants(first_name=q["first"], last_name=q["last"])


def _call_liens(w, q):
    return w.search(id_code=q["number"]) if q["mode"] == "number" else w.search(name=q["full"])


def _call_lien_applications(w, q):
    return w.applications(person=q["number"] if q["mode"] == "number" else q["full"])


def _call_pledges(w, q):
    return w.search(id_code=q["number"])


def _call_property(w, q):
    # name mode only; the application book is slow, so a short window (wrapper max 7 days, default 3)
    return w.applications(person=q["full"], date_from=(q["today"] - timedelta(days=2)).isoformat())


def _call_companyinfo(w, q):
    return w.search_people(id_number=q["number"]) if q["mode"] == "number" else w.search_people(name=q["full"])


def _call_geostat_directors(w, q):
    return w.search(head_name=q["full"])


def _call_geostat_partners(w, q):
    return w.search(partner_name=q["full"])


def _call_donations(w, q):
    return w.donations(donor_id=q["number"]) if q["mode"] == "number" else w.donations(donor_name=q["full"])


def _call_party(w, q):
    return w.search(party=q["full"])


def _call_lawyers(w, q):
    return w.search(query=q["full"])


def _call_notaries(w, q):
    return w.search(region="", name=q["full"])


def _call_auditors(w, q):
    res = w.auditors(last_name=q["last"])
    if not isinstance(res, dict) or "error" in res or not isinstance(res.get("items"), list):
        return res
    first = q["first"].lower()
    keep = [i for i in res["items"]
            if isinstance(i, dict) and first in str(i.get("first_name") or "").lower()]
    return {**res, "items": keep, "total": len(keep), "total_before_first_name_filter": res.get("total"),
            "note": ("auditors are listed by last name (page 1 of the register only), then kept when the first "
                     "name also matches; " + str(res.get("note") or "")).strip()}


def _call_certified_accountants(w, q):
    return w.certified_accountants(first_name=q["first"], last_name=q["last"])


def _call_aml_accountants(w, q):
    return w.aml_accountants(last_name=q["last"], first_name=q["first"])


def _call_saras_notices(w, q):
    res = w.public_notices(name=q["last"])          # rows are "გვარი სახელი" or a firm name
    if not isinstance(res, dict) or "error" in res or not isinstance(res.get("items"), list):
        return res
    first = q["first"].lower()
    keep = [i for i in res["items"] if isinstance(i, dict) and i.get("subject") == "auditor"
            and first in str(i.get("name", "")).lower()]
    return {**res, "items": keep, "total": len(keep),
            "note": "searched by last name, kept when the first name also matches; "
                    + str(res.get("not_an_archive") or "")}


def _call_mediators(w, q):
    return w.search(name=q["full"])


def _call_declarations(w, q):
    return w.search(first_name=q["first"], last_name=q["last"])


def _call_sakpatenti(w, q):
    return w.search_trademarks(owner=q["full"])


_CALLS = {
    "company_participations": _call_participations, "company_applicants": _call_applicants,
    "liens": _call_liens, "lien_applications": _call_lien_applications, "movable_pledges": _call_pledges,
    "property_applications": _call_property, "companyinfo_people": _call_companyinfo,
    "geostat_directors": _call_geostat_directors, "geostat_partners": _call_geostat_partners,
    "political_donations": _call_donations, "court_notices": _call_party, "insolvency": _call_party,
    "court_hearings": _call_party, "lawyers": _call_lawyers, "notaries": _call_notaries,
    "auditors": _call_auditors, "mediators": _call_mediators, "asset_declarations": _call_declarations,
    "sakpatenti": _call_sakpatenti, "certified_accountants": _call_certified_accountants,
    "aml_accountants": _call_aml_accountants, "saras_notices": _call_saras_notices,
}


def _run_with_timeout(fn, timeout: float):
    """Run fn() in its own daemon thread. -> ("ok", result) | ("raised", exc) | ("timeout", None).
    A late result is discarded; the abandoned thread may finish in the background."""
    box, done = {}, threading.Event()

    def runner():
        try:
            box["res"] = fn()
        except BaseException as e:  # noqa: BLE001 - reported, never propagated
            box["exc"] = e
        finally:
            done.set()

    threading.Thread(target=runner, daemon=True).start()
    if not done.wait(timeout):
        return "timeout", None
    return ("raised", box["exc"]) if "exc" in box else ("ok", box.get("res"))


def _items_of(res: dict) -> list:
    items = res.get("items")
    if isinstance(items, list):
        return items
    for v in res.values():
        if isinstance(v, list) and v and isinstance(v[0], dict):
            return v
    return []


def _url_of(res: dict):
    u = res.get("source_url") or res.get("url")
    if not u and isinstance(res.get("source"), dict):
        u = res["source"].get("url")
    return u if isinstance(u, str) else None


class PersonSearch:
    """Cross-registry person lookup. Wrappers are injected; a missing wrapper → missing_sources."""

    def __init__(self, *, company_registry=None, property_registry=None, lien_registry=None,
                 pledge_registry=None, companyinfo=None, geostat=None, political_finance=None,
                 court_notices=None, insolvency=None, hearings=None, lawyers=None, notaries=None,
                 auditors=None, mediators=None, declarations=None, sakpatenti=None, saras_registers=None):
        self._w = {"company_registry": company_registry, "property_registry": property_registry,
                   "lien_registry": lien_registry, "pledge_registry": pledge_registry,
                   "companyinfo": companyinfo, "geostat": geostat, "political_finance": political_finance,
                   "court_notices": court_notices, "insolvency": insolvency, "hearings": hearings,
                   "lawyers": lawyers, "notaries": notaries, "auditors": auditors, "mediators": mediators,
                   "declarations": declarations, "sakpatenti": sakpatenti,
                   "saras_registers": saras_registers}

    @staticmethod
    def _today() -> date:
        return date.today()

    @staticmethod
    def _err(msg: str) -> dict:
        return {"error": msg, "warning": WARNING}

    # ── input ──
    @staticmethod
    def _normalize_sources(sources):
        if sources is None:
            return None
        if isinstance(sources, str):
            sources = [s for s in re.split(r"[,\s]+", sources) if s]
        names = []
        for s in sources or []:
            s = str(s).strip()
            if s and s not in names:
                names.append(s)
        return names or None

    def find(self, first_name: str = "", last_name: str = "", number: str = "",
             sources=None, timeout: float = DEFAULT_TIMEOUT) -> dict:
        """
        Look a person up across the public sources in PERSON_SOURCES.

        Name mode: first_name AND last_name (letters only, no wildcards/digits). Number mode:
        number = 11-digit personal number or 9-digit ID code. Exactly one mode per call.
        sources: subset of PERSON_SOURCES keys; None = every default (non-opt-in) source valid for
        the mode. Opt-in sources run only when listed. timeout = seconds allowed per source call.
        """
        t0 = time.monotonic()
        fn, ln = " ".join((first_name or "").split()), " ".join((last_name or "").split())
        num_raw = str(number or "").strip()
        if num_raw and (fn or ln):
            return self._err("give EITHER first_name + last_name OR number, not both")
        if not num_raw and not (fn or ln):
            return self._err("give first_name + last_name (name mode) or number (number mode)")
        q = {"today": self._today()}
        if num_raw:
            if not re.fullmatch(r"[\d\s-]+", num_raw):
                return self._err("number must contain digits only (11-digit personal number or 9-digit ID code)")
            code, kind = _ident(num_raw)
            if not code:
                return self._err(kind)
            q.update(mode="number", number=code)
            query = {"mode": "number", "number": _mask(code), "kind": kind}
        else:
            if not (fn and ln):
                return self._err("name mode needs BOTH first_name and last_name (single words are too broad)")
            for label, val in (("first_name", fn), ("last_name", ln)):
                if not _NAME_RE.fullmatch(val) or len(val) < 2:
                    return self._err(f"{label} must be a name: letters, spaces, hyphens only — "
                                     f"no digits or wildcards (* %), got {val!r}")
            q.update(mode="name", first=fn, last=ln, full=f"{fn} {ln}")
            query = {"mode": "name", "first_name": fn, "last_name": ln}
        mode = q["mode"]
        try:
            timeout = float(timeout)
        except (TypeError, ValueError):
            timeout = DEFAULT_TIMEOUT
        if timeout <= 0:
            timeout = DEFAULT_TIMEOUT
        timeout = min(timeout, 300.0)

        # ── pick sources ──
        requested = self._normalize_sources(sources)
        skipped, selected = [], []
        if requested is None:
            selected = [k for k, m in PERSON_SOURCES.items() if mode in m["modes"] and not m["opt_in"]]
        else:
            for k in requested:
                m = PERSON_SOURCES.get(k)
                if m is None:
                    skipped.append({"source": k, "reason": f"unknown source; valid: {list(PERSON_SOURCES)}"})
                elif mode not in m["modes"]:
                    skipped.append({"source": k, "reason": f"not available in {mode} mode "
                                                           f"(modes: {', '.join(m['modes'])})"})
                else:
                    selected.append(k)
            selected = [k for k in PERSON_SOURCES if k in selected]      # stable order
        if not selected:
            out = self._err(f"no usable source left for {mode} mode")
            out["skipped_sources"] = skipped
            out["query"] = query
            return out

        missing, runnable = [], []
        for k in selected:
            if self._w[_WRAPPER_ARG[k]] is None:
                missing.append({"source": k, "host": PERSON_SOURCES[k]["host"], "reason": "not configured"})
            else:
                runnable.append(k)

        # ── run: one worker per host (sources sequential), hosts in parallel ──
        groups: dict = {}
        for k in runnable:
            groups.setdefault(PERSON_SOURCES[k]["host"], []).append(k)
        outcomes: dict = {}

        def run_group(keys):
            for k in keys:
                w = self._w[_WRAPPER_ARG[k]]
                state, val = _run_with_timeout(lambda w=w, k=k: _CALLS[k](w, q), timeout)
                outcomes[k] = (state, val)

        if groups:
            cap = timeout * max(len(g) for g in groups.values()) + _MARGIN
            ex = ThreadPoolExecutor(max_workers=len(groups), thread_name_prefix="person")
            futures = [ex.submit(run_group, g) for g in groups.values()]
            wait(futures, timeout=cap)
            ex.shutdown(wait=False)

        results, hits_by_source = {}, {}
        for k in runnable:
            meta = PERSON_SOURCES[k]
            state, val = outcomes.get(k, ("timeout", None))
            if state == "timeout":
                missing.append({"source": k, "host": meta["host"], "reason": f"timeout after {timeout:g}s"})
            elif state == "raised":
                missing.append({"source": k, "host": meta["host"],
                                "reason": _short(f"{type(val).__name__}: {val}")})
            elif not isinstance(val, dict):
                missing.append({"source": k, "host": meta["host"],
                                "reason": f"unexpected result type {type(val).__name__}"})
            elif "error" in val:
                missing.append({"source": k, "host": meta["host"], "reason": _short(val["error"])})
            else:
                entry = self._shape(k, val, mode)
                results[k] = entry
                hits_by_source[k] = entry["items"]
        order = {k: i for i, k in enumerate(PERSON_SOURCES)}
        missing.sort(key=lambda m: order[m["source"]])

        out = {"query": query, "sources_queried": runnable, "results": results,
               "missing_sources": missing, "partial": bool(missing)}
        if skipped:
            out["skipped_sources"] = skipped
        if mode == "name":
            out.update(self._identities(hits_by_source))
        out["warning"] = WARNING
        out["elapsed_seconds"] = round(time.monotonic() - t0, 2)
        if mode == "number":
            out = _scrub(out, q["number"], _mask(q["number"]))
        return out

    # ── aggregation ──
    @staticmethod
    def _shape(key: str, res: dict, mode: str) -> dict:
        meta = PERSON_SOURCES[key]
        items = []
        for it in _items_of(res):
            if not isinstance(it, dict):
                items.append(it)
                continue
            it = dict(it)
            # name mode: name_only always; number mode: id_confirmed unless the wrapper says name_only
            it["match"] = "name_only" if (mode == "name" or it.get("match") == "name_only") else "id_confirmed"
            items.append(it)
        entry = {"host": meta["host"], "label": meta["label"], "url": _url_of(res)}
        if "total" in res:
            entry["total"] = res["total"]
        entry["items"] = items
        entry["match"] = "name_only" if any(isinstance(i, dict) and i["match"] == "name_only"
                                            for i in items) or mode == "name" else "id_confirmed"
        total = res.get("total")
        if isinstance(total, int) and total > len(items):
            entry["more_available"] = True
        for extra in ("note", "coverage", "has_more", "complete", "total_before_first_name_filter"):
            if res.get(extra) not in (None, ""):
                entry[extra] = res[extra]
        return entry

    @staticmethod
    def _identities(hits_by_source: dict) -> dict:
        seen: dict = {}
        unnumbered = False
        for key, items in hits_by_source.items():
            field = _NUMBER_FIELD.get(key)
            for it in items:
                if not isinstance(it, dict) or it.get("match") != "name_only":
                    continue
                num, _ = _ident(it.get(field)) if field else ("", "")
                if num:
                    rec = seen.setdefault(num, {"number": num, "sources": [], "count": 0})
                    rec["count"] += 1
                    if key not in rec["sources"]:
                        rec["sources"].append(key)
                else:
                    unnumbered = True
        cands = sorted(seen.values(), key=lambda r: (-r["count"], r["number"]))
        return {"candidate_identities": cands, "namesakes": len(cands) > 1 or unnumbered,
                "instruction": CANDIDATE_INSTRUCTION}


if __name__ == "__main__":
    # Offline smoke check (no network): see tests/test_person_search.py for the real tests.
    import json
    import sys

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print(json.dumps(PersonSearch().find(first_name="Testa", last_name="Testadze"),
                     ensure_ascii=False, indent=1)[:600])
