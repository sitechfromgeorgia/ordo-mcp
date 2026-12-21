"""Offline tests for person_search.py (fake wrappers only, no network).

Synthetic data only ("Testa Testadze", runtime-built synthetic personal numbers...). Covers input validation, mode routing,
per-host serialisation, failure/timeout handling, match tagging, candidate identities, warnings
and number masking.

Run:  uv run python tests/test_person_search.py      (or: pytest -q tests/test_person_search.py)
"""

import copy
import json
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import person_search  # noqa: E402
from person_search import PERSON_SOURCES, PersonSearch  # noqa: E402

NUM = "0100100000" + "1"
NUM2 = "0100100000" + "2"

# constructor argument → wrapper methods PersonSearch calls on it
METHODS = {
    "company_registry": ("find_participations", "search_applicants"),
    "property_registry": ("applications",),
    "lien_registry": ("search", "applications"),
    "pledge_registry": ("search",),
    "companyinfo": ("search_people",),
    "geostat": ("search",),
    "political_finance": ("donations",),
    "court_notices": ("search",),
    "insolvency": ("search",),
    "hearings": ("search",),
    "lawyers": ("search",),
    "notaries": ("search",),
    "auditors": ("auditors",),
    "mediators": ("search",),
    "declarations": ("search",),
    "sakpatenti": ("search_trademarks",),
    "saras_registers": ("certified_accountants", "aml_accountants", "public_notices"),
}


class Fake:
    """Records every call (tag, method, kwargs, start, end) into a shared log."""

    def __init__(self, log, tag, delay=0.0, items=None, behavior="ok", release=None):
        self.log, self.tag, self.delay = log, tag, delay
        self.items = items if items is not None else [{"name": "Testa Testadze"}]
        self.behavior, self.release = behavior, release
        for m in METHODS[tag]:
            setattr(self, m, self._make(m))

    def _make(self, method):
        def call(**kwargs):
            rec = {"tag": self.tag, "method": method, "kwargs": kwargs, "start": time.monotonic()}
            self.log.append(rec)
            try:
                if self.delay:
                    time.sleep(self.delay)
                if self.behavior == "raise":
                    raise RuntimeError("boom")
                if self.behavior == "error":
                    return {"error": "site says no", "warning": {"en": "x"}}
                if self.behavior == "hang":
                    self.release.wait(30)
                items = copy.deepcopy(self.items)
                return {"total": len(items), "items": items, "source_url": f"https://fake/{self.tag}"}
            finally:
                rec["end"] = time.monotonic()
        return call


def make(log, delay=0.0, only=None, **overrides):
    """PersonSearch with fakes for every wrapper (or only `only`); overrides = ready Fake objects."""
    kw = {}
    for tag in METHODS:
        if only is not None and tag not in only:
            continue
        kw[tag] = overrides.pop(tag, None) or Fake(log, tag, delay=delay)
    kw.update(overrides)
    return PersonSearch(**kw)


def keys_called(log):
    return {(r["tag"], r["method"]) for r in log}


def overlap(a, b):
    return a["start"] < b["end"] and b["start"] < a["end"]


# ── validation ────────────────────────────────────────────────

def test_name_mode_requires_both_names():
    log = []
    ps = make(log)
    for kw in ({"first_name": "Testa"}, {"last_name": "Testadze"}):
        r = ps.find(**kw)
        assert "error" in r and "BOTH" in r["error"], r
    assert not log


def test_rejects_wildcards_digits_and_modes():
    log = []
    ps = make(log)
    for fn, ln in (("Test*", "Testadze"), ("Testa", "Test%"), ("Testa1", "Testadze"), ("T", "Testadze")):
        assert "error" in ps.find(first_name=fn, last_name=ln), (fn, ln)
    assert "error" in ps.find()
    assert "error" in ps.find(first_name="Testa", last_name="Testadze", number=NUM)
    assert not log


def test_bad_number_rejected():
    ps = make([])
    for bad in ("123", "0100100000", "010010000012", "abc01001000001", "0100100000A"):
        assert "error" in ps.find(number=bad), bad
    assert "error" not in ps.find(number="204378869", sources=["liens"])   # 9-digit ID code is fine


# ── routing ───────────────────────────────────────────────────

def test_name_mode_routing():
    log = []
    r = make(log).find(first_name="Testa", last_name="Testadze", timeout=5)
    called = keys_called(log)
    assert ("pledge_registry", "search") not in called             # number mode only
    for t in ("court_notices", "insolvency", "hearings", "property_registry", "lawyers", "notaries",
              "auditors", "mediators", "geostat"):
        assert any(c[0] == t for c in called), t
    assert not any(c[0] in ("declarations", "sakpatenti") for c in called)   # opt-in
    assert "movable_pledges" not in r["sources_queried"]
    assert not r["missing_sources"] and r["partial"] is False
    byname = {(x["tag"], x["method"]): x["kwargs"] for x in log}
    assert byname[("company_registry", "find_participations")] == {"first_name": "Testa", "last_name": "Testadze"}
    assert byname[("lien_registry", "search")] == {"name": "Testa Testadze"}
    assert byname[("auditors", "auditors")] == {"last_name": "Testadze"}
    assert byname[("saras_registers", "certified_accountants")] == {"first_name": "Testa", "last_name": "Testadze"}
    assert byname[("saras_registers", "aml_accountants")] == {"last_name": "Testadze", "first_name": "Testa"}
    assert byname[("saras_registers", "public_notices")] == {"name": "Testadze"}
    assert byname[("geostat", "search")] in ({"head_name": "Testa Testadze"}, {"partner_name": "Testa Testadze"})
    pa = byname[("property_registry", "applications")]
    assert pa["person"] == "Testa Testadze" and len(pa["date_from"]) == 10   # short window given


def test_number_mode_routing():
    log = []
    r = make(log).find(number=NUM, timeout=5)
    called = keys_called(log)
    assert ("pledge_registry", "search") in called
    for t in ("court_notices", "insolvency", "hearings", "property_registry", "lawyers", "notaries",
              "auditors", "mediators", "geostat", "declarations", "sakpatenti"):
        assert not any(c[0] == t for c in called), t
    assert {"company_participations", "company_applicants", "liens", "lien_applications", "movable_pledges",
            "companyinfo_people", "political_donations"} == set(r["sources_queried"])
    by = {(x["tag"], x["method"]): x["kwargs"] for x in log}
    assert by[("pledge_registry", "search")] == {"id_code": NUM}
    assert by[("companyinfo", "search_people")] == {"id_number": NUM}
    assert by[("political_finance", "donations")] == {"donor_id": NUM}
    assert by[("lien_registry", "applications")] == {"person": NUM}


def test_opt_in_only_when_listed_and_invalid_skipped():
    log = []
    ps = make(log)
    r = ps.find(first_name="Testa", last_name="Testadze", sources=["asset_declarations", "sakpatenti",
                                                                     "movable_pledges", "nonsense", "liens"],
                timeout=5)
    assert set(r["sources_queried"]) == {"asset_declarations", "sakpatenti", "liens"}
    assert {s["source"] for s in r["skipped_sources"]} == {"movable_pledges", "nonsense"}
    assert all(s["reason"] for s in r["skipped_sources"])
    by = {(x["tag"], x["method"]): x["kwargs"] for x in log}
    assert by[("declarations", "search")] == {"first_name": "Testa", "last_name": "Testadze"}
    assert by[("sakpatenti", "search_trademarks")] == {"owner": "Testa Testadze"}
    # nothing usable -> error (still with warning and the skip reasons)
    e = ps.find(first_name="Testa", last_name="Testadze", sources=["movable_pledges", "nope"])
    assert "error" in e and e["skipped_sources"] and "warning" in e


def test_unconfigured_source_is_missing():
    ps = make([], only={"lien_registry"})
    r = ps.find(first_name="Testa", last_name="Testadze", sources=["liens", "court_notices"], timeout=5)
    assert set(r["results"]) == {"liens"}
    assert r["missing_sources"] == [{"source": "court_notices", "host": "ecd.court.ge",
                                     "reason": "not configured"}]
    assert r["partial"] is True


# ── concurrency ───────────────────────────────────────────────

def test_same_host_never_concurrent_different_hosts_overlap():
    log = []
    ps = make(log, delay=0.2)
    t0 = time.monotonic()
    r = ps.find(number=NUM, timeout=5)
    wall = time.monotonic() - t0
    assert not r["missing_sources"]
    by_tag = {}
    for rec in log:
        by_tag.setdefault(rec["tag"], []).append(rec)
    # enreg (company_registry x2) and naprlmr (lien_registry x2): sequential within the host
    for tag in ("company_registry", "lien_registry"):
        a, b = by_tag[tag]
        assert len(by_tag[tag]) == 2 and not overlap(a, b), tag
    # different hosts run at the same time
    assert overlap(by_tag["company_registry"][0], by_tag["lien_registry"][0])
    assert overlap(by_tag["company_registry"][0], by_tag["companyinfo"][0])
    assert wall < 1.5, wall          # 7 sources * 0.2 s sequentially would be 1.4 s; groups cap at 0.4 s


def test_name_mode_geostat_same_host_sequential():
    log = []
    make(log, delay=0.1).find(first_name="Testa", last_name="Testadze", timeout=5)
    g = [r for r in log if r["tag"] == "geostat"]
    assert len(g) == 2 and not overlap(*g)


# ── failures ──────────────────────────────────────────────────

def test_raise_error_and_hang_are_missing_others_survive():
    log, release = [], threading.Event()
    try:
        ps = make(log,
                  lien_registry=Fake(log, "lien_registry", behavior="raise"),
                  companyinfo=Fake(log, "companyinfo", behavior="error"),
                  political_finance=Fake(log, "political_finance", behavior="hang", release=release))
        t0 = time.monotonic()
        r = ps.find(number=NUM, timeout=0.4)
        assert time.monotonic() - t0 < 5
    finally:
        release.set()
    miss = {m["source"]: m for m in r["missing_sources"]}
    assert set(miss) == {"liens", "lien_applications", "companyinfo_people", "political_donations"}
    assert "boom" in miss["liens"]["reason"] and "boom" in miss["lien_applications"]["reason"]
    assert miss["companyinfo_people"]["reason"] == "site says no"
    assert miss["political_donations"]["reason"] == "timeout after 0.4s"
    assert miss["liens"]["host"] == "naprlmr.reestri.gov.ge"
    assert r["partial"] is True
    assert set(r["results"]) == {"company_participations", "company_applicants", "movable_pledges"}
    assert all(i["match"] == "id_confirmed" for s in r["results"].values() for i in s["items"])


def test_hanging_source_does_not_block_its_host_group():
    log, release = [], threading.Event()
    try:
        # two sources on the same host: the first hangs, the second must still be queried and returned
        ps = make(log, only={"geostat"}, geostat=Fake(log, "geostat", behavior="hang", release=release))
        ps._w["geostat"].search = lambda **kw: (
            log.append({"tag": "geostat", "kwargs": kw, "method": "search", "start": 0, "end": 0}) or
            ({"total": 0, "items": []} if "partner_name" in kw else release.wait(30)))
        r = ps.find(first_name="Testa", last_name="Testadze", sources=["geostat_directors", "geostat_partners"],
                    timeout=0.3)
    finally:
        release.set()
    assert [m["source"] for m in r["missing_sources"]] == ["geostat_directors"]
    assert "geostat_partners" in r["results"]


# ── match tagging, identities ─────────────────────────────────

def test_name_hits_name_only_number_hits_id_confirmed():
    log = []
    ps = make(log)
    ps._w["lien_registry"] = Fake(log, "lien_registry", items=[{"holder": "X", "match": "id_confirmed"}])
    rn = ps.find(first_name="Testa", last_name="Testadze", sources=["liens"], timeout=5)
    assert rn["results"]["liens"]["match"] == "name_only"
    assert all(i["match"] == "name_only" for i in rn["results"]["liens"]["items"])     # name_only wins
    ps._w["lien_registry"] = Fake(log, "lien_registry", items=[{"holder": "X"}, {"holder": "Y", "match": "name_only"}])
    ri = ps.find(number=NUM, sources=["liens"], timeout=5)
    assert [i["match"] for i in ri["results"]["liens"]["items"]] == ["id_confirmed", "name_only"]
    assert ri["results"]["liens"]["url"] == "https://fake/lien_registry"
    assert ri["results"]["liens"]["total"] == 2 and ri["results"]["liens"]["host"] == "naprlmr.reestri.gov.ge"


def test_candidate_identities_and_namesakes():
    log = []
    ps = make(log)
    ps._w["companyinfo"] = Fake(log, "companyinfo", items=[
        {"name": "Testa Testadze", "id_number": NUM, "person_id": 9001, "comp_count": "2",
         "legal_form": "შპს", "company_id": 77, "flags": ["sanctionPersons"]},
        {"name": "Testa Testadze", "id_number": NUM2}])
    ps._w["political_finance"] = Fake(log, "political_finance", items=[
        {"donor_name": "Testa Testadze", "donor_id_number": NUM}])
    r = ps.find(first_name="Testa", last_name="Testadze", sources=["companyinfo_people", "political_donations"],
                timeout=5)
    cands = {c["number"]: c for c in r["candidate_identities"]}
    assert set(cands) == {NUM, NUM2}
    assert cands[NUM]["count"] == 2 and sorted(cands[NUM]["sources"]) == ["companyinfo_people", "political_donations"]
    assert cands[NUM2]["sources"] == ["companyinfo_people"] and cands[NUM2]["count"] == 1
    item = r["results"]["companyinfo_people"]["items"][0]
    assert (item["person_id"], item["comp_count"], item["legal_form"], item["company_id"],
            item["flags"]) == (9001, "2", "შპს", 77, ["sanctionPersons"])
    assert r["namesakes"] is True
    assert "re-run person_find in number mode" in r["instruction"]
    # a single number, every hit numbered -> no namesake flag
    ps._w["companyinfo"] = Fake(log, "companyinfo", items=[{"name": "Testa Testadze", "id_number": NUM}])
    r1 = ps.find(first_name="Testa", last_name="Testadze", sources=["companyinfo_people"], timeout=5)
    assert r1["namesakes"] is False and len(r1["candidate_identities"]) == 1
    # name_only hits in a source that shows no numbers -> namesakes
    ps._w["lien_registry"] = Fake(log, "lien_registry", items=[{"holder": "Testa Testadze"}])
    r2 = ps.find(first_name="Testa", last_name="Testadze", sources=["liens"], timeout=5)
    assert r2["candidate_identities"] == [] and r2["namesakes"] is True


def test_auditors_filtered_by_first_name():
    log = []
    ps = make(log, only={"auditors"}, auditors=Fake(log, "auditors", items=[
        {"last_name": "Testadze", "first_name": "Testa"}, {"last_name": "Testadze", "first_name": "Other"}]))
    r = ps.find(first_name="Testa", last_name="Testadze", sources=["auditors"], timeout=5)
    assert [i["first_name"] for i in r["results"]["auditors"]["items"]] == ["Testa"]


# ── warning, masking, table ───────────────────────────────────

def test_warning_on_every_result_including_errors():
    ps = make([])
    outs = [ps.find(), ps.find(first_name="Testa"), ps.find(number="12"),
            ps.find(first_name="Testa", last_name="Testadze", sources=["nope"]),
            ps.find(first_name="Testa", last_name="Testadze", sources=["liens"], timeout=5),
            ps.find(number=NUM, sources=["liens"], timeout=5)]
    for o in outs:
        w = o["warning"]
        assert w["en"].startswith("WARNING") and "NAME MATCH IS NOT AN IDENTITY MATCH" in w["en"]
        assert "court notices" in w["en"] and "profile" in w["en"] and w["ka"] and w["agent_instruction"]
    assert person_search.WARNING is not __import__("registries_api").WARNING     # copy, not mutated original
    assert "court notices" not in __import__("registries_api").WARNING["en"]


def test_full_number_never_in_output():
    log = []
    ps = make(log)
    # a wrapper that echoes the number in an item and in its query (as the real ones do)
    ps._w["lien_registry"] = Fake(log, "lien_registry", items=[{"holder": "X", "note": f"id {NUM} here"}])
    r = ps.find(number=NUM, timeout=5)
    s = json.dumps(r, ensure_ascii=False)
    assert NUM not in s
    assert r["query"]["number"] == "*******0001" and r["query"]["kind"] == "personal_number"
    assert "elapsed_seconds" in r and r["sources_queried"]
    # errors never echo it either
    assert NUM not in json.dumps(PersonSearch().find(number=NUM, first_name="Testa", last_name="Testadze"))


def test_person_sources_table():
    assert list(PERSON_SOURCES)[0] == "company_participations" and len(PERSON_SOURCES) == 22
    for k, m in PERSON_SOURCES.items():
        assert set(m) == {"modes", "host", "opt_in", "label"} and m["modes"] and m["label"], k
        assert set(m["modes"]) <= {"name", "number"}
    assert {k for k, m in PERSON_SOURCES.items() if m["opt_in"]} == {"asset_declarations", "sakpatenti"}
    assert PERSON_SOURCES["movable_pledges"]["modes"] == ["number"]
    assert PERSON_SOURCES["property_applications"]["modes"] == ["name"]


def test_hosts_match_wrapper_base_urls():
    import anticorruption_api as ac
    import court_registers_api as cr
    import ip_api
    import registries_api as rg

    def host(url):
        return urlparse(url).hostname

    expect = {
        "company_participations": rg.CompanyRegistryAPI.BASE, "company_applicants": rg.CompanyRegistryAPI.BASE,
        "liens": rg.LienRegistryAPI.BASE, "lien_applications": rg.LienRegistryAPI.BASE,
        "movable_pledges": rg.MovablePledgeAPI.BASE, "property_applications": rg.PropertyRegistryAPI.NAPRWEB,
        "companyinfo_people": rg.CompanyInfoAPI.BASE, "geostat_directors": rg.GeostatRegisterAPI.BASE,
        "geostat_partners": rg.GeostatRegisterAPI.BASE, "political_donations": ac.PoliticalFinanceAPI.BASE,
        "court_notices": cr.PublicNotificationAPI.BASE, "insolvency": cr.InsolvencyAPI.BASE,
        "court_hearings": cr.HearingScheduleAPI.COURTS["tbilisi_city"]["base"], "lawyers": rg.LawyerRegistryAPI.PAGE,
        "notaries": rg.NotaryAPI.BASE, "auditors": rg.AuditorRegistryAPI.BASE, "mediators": rg.MediatorRegistryAPI.BASE,
        "asset_declarations": ac.AssetDeclarationsAPI.BASE, "sakpatenti": ip_api.SakpatentiAPI.BASE,
        "certified_accountants": rg.AuditorRegistryAPI.BASE, "aml_accountants": rg.AuditorRegistryAPI.BASE,
        "saras_notices": rg.AuditorRegistryAPI.BASE,
    }
    assert set(expect) == set(PERSON_SOURCES)
    for k, url in expect.items():
        assert host(url) == PERSON_SOURCES[k]["host"], (k, url)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
    from _harness import run
    run(globals())
