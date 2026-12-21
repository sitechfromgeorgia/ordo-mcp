"""Offline tests for business_api.py (fake adapters + fake registry wrappers, no network).

Synthetic data only (ID codes 4000000NN, phones +995 555 00 00 NN, "გიორგი მაგალითაძე", a
runtime-built synthetic personal number). Covers the merge rules, company_key, the personal-number rule, the TTL cache,
the fan-out (errors, timeouts, not_applicable, unknown sources), input validation of every tool,
the website probe (SSRF guard, robots.txt), the six MCP tools, and the search -> name / company_key
round trip (generic words and legal forms in the asked name, listings joined from the response
cache, the ID code brought in by a detail page), website normalization and structured errors.

Run:  uv run python tests/test_business.py      (or: pytest -q tests/test_business.py)
"""

import copy
import ipaddress
import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import business_api  # noqa: E402
from business_api import BusinessSearch, extract_contacts, merge_records  # noqa: E402
from business_common import (WARNING, BusinessSource, identity_keys, mentions_city, name_core, name_key,  # noqa: E402
                             norm_city, norm_domain, norm_website, record, resolve_category, social_key)

PN, PN2 = "0100100000" + "1", "0100100000" + "2"   # synthetic personal numbers (runtime-built)
ID1, ID2, ID3 = "400000001", "400000002", "400000003"
PH1, PH2, PH3 = "+995 555 00 00 01", "+995 555 00 00 02", "+995 555 00 00 03"
REPO = Path(__file__).resolve().parent.parent


# ── fakes ─────────────────────────────────────────────────────
def rec(source, name, **kw):
    return record(source, kw.pop("url", f"https://{source}.example.ge/x"), name, **kw)


class Fake(BusinessSource):
    """A scripted adapter (the real base class: _err / _na / info / health come from the contract)."""

    ACCESS, GIVES, FILTERS = "html", ("name", "phones"), ("category", "city", "query")

    def __init__(self, key, items=(), behavior="ok", host="", default=True, not_applied=(), delay=0.0,
                 release=None, id_lookup=False, has_more=False, details=None, by_name=False):
        super().__init__(rate_limit=0)
        self.by_name = by_name                               # True: `query` is a real substring search of the name
        self.KEY, self.HOST, self.LABEL, self.DEFAULT = key, host or f"{key}.example.ge", key.title(), default
        self.ID_LOOKUP = id_lookup
        self.items, self.behavior, self.not_applied = list(items), behavior, list(not_applied)
        self.delay, self.release, self.has_more, self.details = delay, release, has_more, details or {}
        self.calls = []

    def _play(self, method, args, answer):
        call = {"method": method, "args": args, "start": time.monotonic()}
        self.calls.append(call)
        try:
            if self.delay:
                time.sleep(self.delay)
            if self.behavior == "raise":
                raise RuntimeError("boom")
            if self.behavior == "error":
                self.last_status = 403
                return self._err(f"HTTP 403 Forbidden from {self.HOST}", "blocked")
            if self.behavior == "hang":
                self.release.wait(30)
            if self.behavior == "na" or (self.behavior == "na_category" and args.get("category")):
                return self._na("covers another region only")
            if self.behavior == "listing_only" and method == "search" and not args.get("category"):
                return self._na("category listings only: no search by name")
            self.last_status, self.last_elapsed_ms = 200, 5
            return answer()
        finally:
            call["end"] = time.monotonic()

    def search(self, category="", city="", query="", page=1):
        args = {"category": category, "city": city, "query": query, "page": page}
        rows = self.items if not (self.by_name and query) else [
            i for i in self.items if query.lower() in f"{i['name']} {i['legal_name']}".lower()]
        return self._play("search", args, lambda: {
            "items": copy.deepcopy(rows), "total": len(rows), "page": page, "has_more": self.has_more,
            "source": self.KEY, "source_url": f"https://{self.HOST}/list", "note": "",
            "applied": {k: v for k, v in args.items() if v and k not in self.not_applied and k != "page"},
            "not_applied": list(self.not_applied)})

    def company_by_id_code(self, id_code):
        hit = next((i for i in self.items if i.get("id_code") == id_code), None)
        return self._play("company_by_id_code", {"id_code": id_code},
                          lambda: {"found": True, **copy.deepcopy(hit)} if hit else {"found": False})

    def n(self, method="search"):
        return sum(c["method"] == method for c in self.calls)


class FakeDetail(Fake):
    def company(self, source_id):
        d = self.details.get(source_id)
        return self._play("company", {"source_id": source_id},
                          lambda: {"found": True, **copy.deepcopy(d)} if d else {"found": False})


GEO_ROWS = [
    {"id_code": ID1, "name": "შპს კოლხეთი", "legal_form": "შეზღუდული პასუხისმგებლობის საზოგადოება",
     "size": "მცირე", "activity": "55.10.1 სასტუმროები", "legal_address": "საქართველო, ქ. ბათუმი, რუსთაველის ქ. 1",
     "legal_region": "აჭარა", "actual_address": "", "head": "გიორგი მაგალითაძე", "head_id_number": PN,
     "partner": "გიორგი მაგალითაძე", "partner_id_number": PN, "email": "info@example.ge", "phone": "555 00 00 01",
     "web": "kolkheti.example.ge"},
    {"id_code": ID2, "name": "შპს ქობულეთის სანაპირო", "legal_form": "შეზღუდული პასუხისმგებლობის საზოგადოება",
     "size": "საშუალო", "activity": "55.10.1 სასტუმროები", "legal_address": "ქობულეთი, აღმაშენებლის 5",
     "legal_region": "აჭარა", "actual_address": None, "head": "Nino Example", "head_id_number": PN,
     "partner": None, "partner_id_number": "", "email": None, "phone": None, "web": None},
    {"id_code": PN, "name": "გიორგი მაგალითაძე", "legal_form": "ინდივიდუალური მეწარმე", "size": None,
     "activity": "55.10.2", "legal_address": "ბათუმი, ჭავჭავაძის 3, ბინა 6", "legal_region": "აჭარა",
     "actual_address": "", "head": "გიორგი მაგალითაძე", "head_id_number": PN, "partner": "", "email": None,
     "phone": "555000009", "web": None},
    {"id_code": "400000009", "name": "ი/მ Nino Example", "legal_form": "ინდივიდუალური მეწარმე", "size": None,
     "activity": "55.10.2", "legal_address": "ბათუმი, გორგილაძის 9", "legal_region": "აჭარა",
     "actual_address": "", "head": "Nino Example", "head_id_number": PN, "partner": "", "email": None,
     "phone": None, "web": None},
]


class FakeGeostat:
    rate_limit, last_status = 0.4, 200

    def __init__(self, rows=None, behavior="ok"):
        self.rows, self.behavior, self.calls = copy.deepcopy(GEO_ROWS if rows is None else rows), behavior, []

    def regions(self):
        self.calls.append(("regions", {}))
        return {"items": [{"code": "11", "name": "ქ. თბილისი"}, {"code": "15", "name": "აჭარა"}]}

    def search(self, **kw):
        self.calls.append(("search", kw))
        if self.behavior == "error":
            return {"error": "ERROR: HTTP Error 503", "warning": {}}
        rows = [r for r in self.rows if not kw.get("id_code") or r["id_code"] == kw["id_code"]]
        rows = [r for r in rows if not kw.get("name") or kw["name"].lower() in r["name"].lower()]
        return {"total": len(rows), "page": kw.get("page", 1), "last_page": 1, "items": copy.deepcopy(rows),
                "source_url": "https://br.geostat.ge/"}

    def n(self, method="search"):
        return sum(c[0] == method for c in self.calls)


class FakeCompanyInfo:
    rate_limit, last_status = 1.1, 200
    ROWS = [{"company_id": 77, "id_code": ID1, "name": "შპს კოლხეთი", "address": "ბათუმი, რუსთაველის ქ. 1",
             "legal_form": "4", "registered": "2015-01-01", "flags": []}]

    def __init__(self):
        self.calls = []

    def search_companies(self, name="", id_code="", status="", page=1, address="", email="",
                         legal_form="", registered_after="", registered_before=""):
        self.calls.append(("search_companies", {"name": name, "id_code": id_code, "page": page}))
        if id_code:
            rows = [r for r in self.ROWS if r["id_code"] == id_code]
        else:
            rows = [r for r in self.ROWS if name.lower() in r["name"].lower()]
        return {"total": len(rows), "page": 1, "per_page": 20, "items": copy.deepcopy(rows),
                "excluded_individual_entrepreneurs": 1}

    def company(self, id_code="", company_id=0, history_limit=40):
        self.calls.append(("company", {"id_code": id_code}))
        if id_code != ID1:
            return {"found": False, "id_code": id_code, "note": "no company with this code"}
        return {"found": True, "company_id": 77, "id_code": ID1, "name": "შპს კოლხეთი", "legal_form": "შპს",
                "address": "ბათუმი, რუსთაველის ქ. 1", "email": "office@example.ge",
                "current_persons": [{"name": "გიორგი მაგალითაძე", "id_number": PN, "role": "დირექტორი"}],
                "source_url": "https://www.companyinfo.ge/ka/corporations/77"}

    def n(self, method):
        return sum(c[0] == method for c in self.calls)


def env(monkeypatch, cache=True):
    """A fresh state directory per test (also when the file runs as a plain script) -> its path."""
    d = tempfile.mkdtemp(prefix="ordo-business-")
    monkeypatch.setitem(os.environ, "ORDO_STATE_DIR", d)
    monkeypatch.setitem(os.environ, "ORDO_BUSINESS_CACHE", "on" if cache else "off")
    return Path(d)


def make(monkeypatch, *adapters, cache=False, geostat=None, companyinfo=None, timeout=5):
    env(monkeypatch, cache)
    bs = BusinessSearch(adapters=list(adapters), geostat=geostat, companyinfo=companyinfo, timeout=timeout)
    bs.PROBE_PAUSE = 0
    return bs


def hotel(source="yell", **kw):
    base = {"city": "ბათუმი", "phones": PH1, "categories": ["სასტუმროები"], "source_id": "h1"}
    return rec(source, kw.pop("name", "Hotel Kolkheti"), **{**base, **kw})


def no_pn(obj):
    dump = json.dumps(obj, ensure_ascii=False)
    assert PN not in dump, dump[max(0, dump.find(PN) - 120):dump.find(PN) + 40]
    assert not re.search(r"(?<![+\d])\d{11}(?!\d)", dump)
    return dump


# ── merge rules (pure) ────────────────────────────────────────
def one(records, **kw):
    return merge_records(records, **kw)


def test_merge_by_id_code():
    m = one([rec("a", "Kolkheti Palace", id_code=ID1), rec("b", "შპს სხვა სახელი", id_code=ID1)])
    assert len(m["items"]) == 1 and m["groups"] == [[0, 1]]
    it = m["items"][0]
    assert it["company_key"] == f"id:{ID1}" and it["merged_on"] == [f"id:{ID1}"] and it["sources_count"] == 2
    assert [s["source"] for s in it["sources"]] == ["a", "b"]


def test_merge_by_phone_domain_and_social():
    by_phone = one([rec("a", "Alpha", phones=PH1), rec("b", "Beta", phones="555000001")])
    assert len(by_phone["items"]) == 1 and by_phone["items"][0]["merged_on"] == ["phone:555000001"]
    by_domain = one([rec("a", "Alpha", website="https://www.alpha.example.ge/ka"),
                     rec("b", "Beta", website="alpha.example.ge")])
    assert len(by_domain["items"]) == 1 and by_domain["items"][0]["merged_on"] == ["domain:alpha.example.ge"]
    by_social = one([rec("a", "Alpha", socials="https://www.facebook.com/AlphaHotel/"),
                     rec("b", "Beta", website="https://facebook.com/alphahotel")])
    assert len(by_social["items"]) == 1 and by_social["items"][0]["merged_on"] == ["social:fb:alphahotel"]
    apart = one([rec("a", "Alpha", phones=PH1), rec("b", "Beta", phones=PH2)])
    assert len(apart["items"]) == 2 and all(i["merged_on"] == [] for i in apart["items"])


def test_merge_by_name_and_city_is_script_independent():
    m = one([rec("a", "Hotel Kolkheti", city="Batumi"), rec("b", "სასტუმრო კოლხეთი", city="ბათუმი"),
             rec("c", "Hotel Kolkheti", city="Tbilisi"), rec("d", "Hotel Kolkheti")])
    assert sorted(m["groups"]) == [[0, 1], [2], [3]]
    assert m["items"][0]["merged_on"] == ["name:kolkheti|batumi"] and m["items"][0]["company_key"] == "name:kolkheti|batumi"


def test_different_id_codes_are_never_merged():
    a = rec("a", "Kolkheti", id_code=ID1, phones=PH1, website="kolkheti.example.ge", city="ბათუმი")
    b = rec("b", "Kolkheti", id_code=ID2, phones=PH1, website="kolkheti.example.ge", city="ბათუმი")
    m = one([a, b])
    assert len(m["items"]) == 2
    keys = {i["company_key"] for i in m["items"]}
    assert keys == {f"id:{ID1}", f"id:{ID2}"}
    for i in m["items"]:
        assert i["shares_contact_with"] == sorted(keys - {i["company_key"]})
    assert {c["key"] for c in m["conflicts"]} == {"phone:555000001", "domain:kolkheti.example.ge"}
    assert m["conflicts"][0]["id_codes"] == [ID1, ID2]
    # a record without a code joins ONE of them, never both
    m3 = one([a, b, rec("c", "Kolkheti reception", phones=PH1)])
    assert sorted(len(g) for g in m3["groups"]) == [1, 2]


def test_generic_phone_is_not_a_merge_key():
    mall = [rec("a", f"Shop {n}", phones=PH1) for n in ("Alpha", "Bravo", "Charlie", "Delta")]
    m = one(mall)
    assert len(m["items"]) == 4
    assert m["generic_keys"] == [{"key": "phone:555000001", "records": 4, "distinct_names": 4}]
    assert all("phone:555000001" not in i["identity_keys"] and not i["company_key"].startswith("phone:")
               for i in m["items"])
    # three records, or four with the same name, are still one company
    assert len(one(mall[:3])["items"]) == 1
    same = one([rec(s, "Shop Alpha", phones=PH1) for s in "abcd"])
    assert len(same["items"]) == 1 and same["generic_keys"] == []


def test_name_key_does_not_merge_against_a_contradiction():
    def pair(**b):
        return one([rec("a", "Hotel Kolkheti", city="ბათუმი", website="kolkheti.example.ge", id_code=b.pop("ida", "")),
                    rec("b", "სასტუმრო კოლხეთი", city="ბათუმი", **b)])
    assert len(pair()["items"]) == 1                                         # nothing contradicts
    assert len(pair(website="other.example.ge")["items"]) == 2               # two different websites
    assert len(pair(website="kolkheti.example.ge")["items"]) == 1
    assert len(pair(ida=ID1, id_code=ID2)["items"]) == 2                     # two different ID codes
    assert len(pair(ida=ID1, phones=PH2)["items"]) == 1                      # a different phone is no contradiction


def test_merged_fields_follow_the_trust_order():
    reg = rec("geostat", "შპს კოლხეთი", legal_name="შპს კოლხეთი", id_code=ID1, legal_form="შპს", nace="55.10",
              size="მცირე", director="გიორგი მაგალითაძე", phones=PH2, address="რეგისტრაციის მისამართი", city="ბათუმი")
    own = rec("yell", "Hotel Kolkheti", legal_name="Kolkheti LLC", phones=[PH1, PH2], emails="info@example.ge",
              website="kolkheti.example.ge", address="რუსთაველის 1", city="ბათუმი", categories=["სასტუმროები"])
    for order in ([reg, own], [own, reg]):
        m = one(order, source_order=["yell"], registry_trust=("geostat", "companyinfo"))
        it = m["items"][0]
        assert len(m["items"]) == 1 and it["sources_count"] == 2
        assert (it["id_code"], it["legal_name"], it["legal_form"], it["director"]) == \
            (ID1, "შპს კოლხეთი", "შპს", "გიორგი მაგალითაძე")                 # registry facts
        assert (it["name"], it["address"], it["website"]) == \
            ("Hotel Kolkheti", "რუსთაველის 1", "https://kolkheti.example.ge")  # the business's own listing
        assert it["phones"] == ["+995555000001", "+995555000002"] and it["emails"] == ["info@example.ge"]
        assert [s["source"] for s in it["sources"]] == ["yell", "geostat"] and it["source"] == "yell"
        assert it["entity_kind"] == "legal_entity"


def test_company_key_is_deterministic_and_sorting():
    recs = [rec("a", "Alpha", phones=[PH3, PH1]), rec("b", "Beta", id_code=ID2), rec("c", "Gamma"),
            rec("d", "Alpha Hotel", phones=PH3, website="alpha.example.ge"), rec("e", "Delta", phones=PH2)]
    m1, m2 = one(recs), one(list(reversed(recs)))
    assert sorted(i["company_key"] for i in m1["items"]) == sorted(i["company_key"] for i in m2["items"])
    keys = [i["company_key"] for i in m1["items"]]
    # more sources first, then an ID code, then contacts, then the rest
    assert keys == ["phone:555000001", f"id:{ID2}", "phone:555000002", "name:gamma|"]
    assert m1["items"][0]["identity_keys"] == ["phone:555000001", "phone:555000003", "domain:alpha.example.ge"]


# ── registry sources ──────────────────────────────────────────
def test_geostat_search_maps_category_region_and_drops_natural_persons(monkeypatch):
    geo = FakeGeostat()
    bs = make(monkeypatch, geostat=geo)
    out = bs.search(category="სასტუმრო", city="ბათუმი")
    kw = geo.calls[-1][1]
    assert (kw["activity_code"], kw["region_code"], kw["active"], kw["page"]) == ("55.1", "15", True, 1)
    assert geo.n("regions") == 1 and geo.n() == 1                       # one search request per call
    src = out["sources_checked"][0]
    assert src["applied"]["category"] == "NACE 55.1" and src["applied"]["region"] == "აჭარა"
    assert src["not_applied"] == ["city"] and "55.2" in src["note"]
    assert out["excluded_natural_persons"] == 2                         # 11-digit code + sole proprietor by form
    assert out["source_counts"] == {"geostat": 4}
    assert src["filtered_out_locally"] == 1                             # the Kobuleti hotel: region matched, city not
    assert [i["id_code"] for i in out["items"]] == [ID1]
    it = out["items"][0]
    assert it["director"] == "გიორგი მაგალითაძე" and it["phones"] == ["+995555000001"]
    assert it["website"] == "https://kolkheti.example.ge" and it["city_slug"] == "batumi"
    assert out["query_resolved"]["category"] == "hotel" and out["query_resolved"]["city"] == "batumi"
    assert out["skipped_sources"] == [] and out["missing_sources"][0]["source"] == "companyinfo"
    no_pn(out)
    # Tbilisi is its own region: the city IS applied upstream
    bs.search(category="hotel", city="Tbilisi")
    assert geo.calls[-1][1]["region_code"] == "11" and geo.n("regions") == 1


def test_companyinfo_needs_a_name_and_unknown_category_becomes_a_query(monkeypatch):
    geo, ci = FakeGeostat(), FakeCompanyInfo()
    bs = make(monkeypatch, geostat=geo, companyinfo=ci)
    out = bs.search(category="hotel")
    assert out["skipped_sources"] == [{"source": "companyinfo",
                                       "reason": "name / ID-code lookup only: pass a company name or 9-digit ID "
                                                 "code as query"}]
    assert out["partial"] is False and ci.calls == []
    out = bs.search(category="კოლხეთი")                                  # not a category
    assert out["query_resolved"]["category"] == "" and "category_note" in out["query_resolved"]
    assert geo.calls[-1][1]["name"] == "კოლხეთი" and "activity_code" not in geo.calls[-1][1]
    assert ci.calls[-1] == ("search_companies", {"name": "კოლხეთი", "id_code": "", "page": 1})
    assert len(out["items"]) == 1 and out["items"][0]["sources_count"] == 2 and out["duplicates_merged"] == 1
    assert out["items"][0]["merged_on"] == [f"id:{ID1}", "name:kolkheti|batumi"]


def test_companyinfo_source_search_id_code_and_legal_form_mapping(monkeypatch):
    ci = FakeCompanyInfo()
    src = business_api.CompanyInfoSource(ci)
    res = src.search(query=f" {ID1[:3]} {ID1[3:]} ")
    assert ci.calls[-1] == ("search_companies", {"name": "", "id_code": ID1, "page": 1})
    assert res["matched_by"] == "id_code" and res["items"][0]["legal_form"] == "შპს"
    assert res["note"] == "matched by ID code"
    res = src.search(query="კოლხეთი")
    assert ci.calls[-1] == ("search_companies", {"name": "კოლხეთი", "id_code": "", "page": 1})
    assert res["matched_by"] == "name" and res["items"][0]["legal_form"] == "შპს"
    assert src._record({"name": "X", "legal_form": "11"}, 1)["legal_form"] == "legal form 11"
    assert src._record({"name": "X", "legal_form": "შპს"}, 1)["legal_form"] == "შპს"


def test_unknown_category_falls_back_to_a_query_on_adapters(monkeypatch):
    a = Fake("yell", [hotel()], behavior="na_category")
    out = make(monkeypatch, a).search(category="ვეტერინარი", sources=["yell"])
    assert [c["args"]["category"] for c in a.calls] == ["ვეტერინარი", ""]
    assert a.calls[1]["args"]["query"] == "ვეტერინარი" and out["total_returned"] == 1


# ── search: fan-out ───────────────────────────────────────────
def test_search_merges_sources_and_reports_counts(monkeypatch):
    a = Fake("yell", [hotel(), hotel(name="Hotel Era Palace", phones=PH2, source_id="h2")], has_more=True)
    b = Fake("gobatumi", [hotel("gobatumi", name="სასტუმრო კოლხეთი", phones="555 00 00 01", website="kolkheti.example.ge")])
    out = make(monkeypatch, a, b).search(category="hotel", city="batumi", sources="yell, gobatumi")
    assert out["source_counts"] == {"yell": 2, "gobatumi": 1}
    assert out["total_returned"] == 2 and out["total_unique"] == 2 and out["duplicates_merged"] == 1
    assert out["has_more"] is True and out["partial"] is False and out["warning"] == WARNING
    first = out["items"][0]
    assert first["sources_count"] == 2 and first["company_key"] == "phone:555000001"
    assert set(first["merged_on"]) == {"phone:555000001", "name:kolkheti|batumi"}
    assert [(s["source"], s["cached"], s["records"]) for s in out["sources_checked"]] == \
        [("yell", False, 2), ("gobatumi", False, 1)]
    assert a.calls[0]["args"] == {"category": "hotel", "city": "batumi", "query": "", "page": 1}
    assert out["cache"] == {"hits": 0, "misses": 2, "enabled": False}
    cut = make(monkeypatch, a, b).search(category="hotel", sources=["yell", "gobatumi"], limit=1)
    assert cut["total_returned"] == 1 and cut["total_unique"] == 2 and cut["truncated_by_limit"] is True


def test_filters_a_source_could_not_apply_are_applied_locally(monkeypatch):
    rows = [hotel(), hotel(name="Hotel Tbilisi Inn", city="თბილისი", phones=PH2),
            hotel(name="Kolkheti Dental", city="ბათუმი", phones=PH3, categories=["სტომატოლოგია"])]
    a = Fake("members", rows, not_applied=("category", "city"))
    out = make(monkeypatch, a).search(category="hotel", city="ბათუმი", sources=["members"])
    assert [i["name"] for i in out["items"]] == ["Hotel Kolkheti"]
    src = out["sources_checked"][0]
    assert src["filtered_out_locally"] == 2 and src["not_applied"] == ["category", "city"]
    assert out["source_counts"] == {"members": 3}


def test_error_timeout_and_exception_go_to_missing_sources(monkeypatch):
    release = threading.Event()
    ok, blocked = Fake("yell", [hotel()]), Fake("city24", behavior="error")
    boom, slow = Fake("madloba", behavior="raise"), Fake("biznesebi", behavior="hang", release=release)
    try:
        t0 = time.monotonic()
        out = make(monkeypatch, ok, blocked, boom, slow, timeout=0.3).search(category="hotel", sources=[
            "yell", "city24", "madloba", "biznesebi"])
        assert time.monotonic() - t0 < 3
    finally:
        release.set()
    assert out["partial"] is True and out["total_returned"] == 1
    miss = {m["source"]: m for m in out["missing_sources"]}
    assert set(miss) == {"city24", "madloba", "biznesebi"}
    assert miss["city24"] == {"source": "city24", "host": "city24.example.ge", "error_code": "blocked",
                              "reason": "HTTP 403 Forbidden from city24.example.ge"}
    assert miss["madloba"]["error_code"] == "internal_error" and "boom" in miss["madloba"]["reason"]
    assert miss["biznesebi"]["error_code"] == "timeout" and "0.3" in miss["biznesebi"]["reason"]
    assert [s["source"] for s in out["sources_checked"]] == ["yell"]


def test_not_applicable_unknown_optin_and_unconfigured_sources(monkeypatch):
    a, na = Fake("yell", [hotel()]), Fake("gobatumi", behavior="na")
    opt = Fake("bag", [hotel("bag", name="Member Bank", phones=PH3)], default=False)
    bs = make(monkeypatch, a, na, opt)
    out = bs.search(category="hotel")                                    # defaults: opt-in source is not run
    assert opt.calls == [] and out["skipped_sources"] == [{"source": "gobatumi", "reason": "covers another region only"}]
    assert [m["source"] for m in out["missing_sources"]] == ["geostat", "companyinfo"]
    assert all(m["error_code"] == "not_configured" for m in out["missing_sources"]) and out["partial"] is True
    out = bs.search(category="hotel", sources=["bag", "nosuch", "gobatumi"])
    assert opt.n() == 1 and out["partial"] is False and out["missing_sources"] == []
    skipped = {s["source"]: s["reason"] for s in out["skipped_sources"]}
    assert set(skipped) == {"nosuch", "gobatumi"} and skipped["nosuch"].startswith("unknown source; valid: [")
    only_bad = bs.search(category="hotel", sources=["nosuch"])
    assert only_bad["error_code"] == "bad_input" and only_bad["skipped_sources"][0]["source"] == "nosuch"


def test_one_request_at_a_time_per_host_hosts_in_parallel(monkeypatch):
    a1, a2 = Fake("one", [hotel("one")], host="shared.example.ge", delay=0.2), \
        Fake("two", [hotel("two", name="Hotel Bravo", phones=PH2)], host="shared.example.ge", delay=0.2)
    b = Fake("three", [hotel("three", name="Hotel Charlie", phones=PH3)], delay=0.2)
    t0 = time.monotonic()
    out = make(monkeypatch, a1, a2, b).search(query="hotel", sources=["one", "two", "three"])
    assert 0.38 < time.monotonic() - t0 < 0.75                           # 2 hosts in parallel, same host in a row
    assert a1.calls[0]["end"] <= a2.calls[0]["start"] and b.calls[0]["start"] < a1.calls[0]["end"]
    assert out["total_returned"] == 3


# ── cache ─────────────────────────────────────────────────────
def test_cache_second_call_is_free_refresh_calls_again(monkeypatch):
    state = env(monkeypatch)
    a = Fake("yell", [hotel()])
    bs = BusinessSearch(adapters=[a], timeout=5)
    first = bs.search(category="სასტუმრო", city="ბათუმი", sources=["yell"])
    assert first["cache"] == {"hits": 0, "misses": 1, "enabled": True} and a.n() == 1
    again = bs.search(category="Hotel", city="Batumi", sources=["yell"])   # the same question, other words
    assert a.n() == 1 and again["cache"] == {"hits": 1, "misses": 0, "enabled": True}
    assert again["sources_checked"][0]["cached"] is True and "fetched_at" in again["sources_checked"][0]
    assert again["items"] == first["items"]
    other = BusinessSearch(adapters=[a], timeout=5).search(category="hotel", city="batumi", sources=["yell"])
    assert a.n() == 1 and other["cache"]["hits"] == 1                    # another instance = the same file
    bs.search(category="hotel", city="batumi", sources=["yell"], page=2)
    assert a.n() == 2                                                    # other arguments = another call
    fresh = bs.search(category="hotel", city="batumi", sources=["yell"], refresh=True)
    assert a.n() == 3 and fresh["cache"]["misses"] == 1 and fresh["sources_checked"][0]["cached"] is False
    db = state / "business_cache.db"
    assert db.is_file() and [p.name for p in state.iterdir()] == ["business_cache.db"]
    assert REPO not in db.resolve().parents


def test_cache_never_keeps_errors_partial_or_not_applicable(monkeypatch):
    env(monkeypatch)
    bad, na = Fake("city24", behavior="error"), Fake("gobatumi", behavior="na")
    part = Fake("yell", [hotel()])
    part.search = lambda **kw: (part.calls.append({"method": "search"}),
                                {"items": [hotel()], "total": 1, "partial": True})[1]
    bs = BusinessSearch(adapters=[bad, na, part], timeout=5)
    for _ in range(2):
        out = bs.search(category="hotel", sources=["city24", "gobatumi", "yell"])
        assert out["cache"]["hits"] == 0 and out["missing_sources"][0]["source"] == "city24"
    assert bad.n() == 2 and na.n() == 2 and part.n() == 2
    bad.behavior = "ok"                                                   # the source came back
    assert bs.search(category="hotel", sources=["city24"])["partial"] is False


def test_cache_ttl_expiry_by_kind(monkeypatch):
    env(monkeypatch)
    clock = [1_000_000.0]
    monkeypatch.setattr(business_api, "_now", lambda: clock[0])
    a, geo = Fake("yell", [hotel()]), FakeGeostat()
    bs = BusinessSearch(adapters=[a], geostat=geo, timeout=5)

    def run():
        return bs.search(category="hotel", sources=["yell", "geostat"])["cache"]

    assert run() == {"hits": 0, "misses": 2, "enabled": True}
    clock[0] += 6.9 * 86400
    assert run()["hits"] == 2
    clock[0] += 0.2 * 86400                                              # listing: 7 days; registry: 30 days
    assert run() == {"hits": 1, "misses": 1, "enabled": True} and a.n() == 2 and geo.n() == 1
    clock[0] += 23 * 86400
    assert run()["misses"] == 2 and geo.n() == 2
    assert business_api.TTL == {"registry": 30 * 86400, "listing": 7 * 86400, "detail": 14 * 86400,
                                "website": 14 * 86400}


def test_cache_off_creates_no_file(monkeypatch):
    state = env(monkeypatch, cache=False)
    a = Fake("yell", [hotel()])
    bs = BusinessSearch(adapters=[a], timeout=5)
    for _ in range(2):
        assert bs.search(category="hotel", sources=["yell"])["cache"] == {"hits": 0, "misses": 1, "enabled": False}
    assert a.n() == 2 and list(state.iterdir()) == []
    assert bs.sources()["cache"]["enabled"] is False


def test_corrupt_or_unwritable_cache_degrades_to_no_cache(monkeypatch):
    state = env(monkeypatch)
    (state / "business_cache.db").write_bytes(b"this is not a database " * 50)
    a = Fake("yell", [hotel()])
    bs = BusinessSearch(adapters=[a], timeout=5)
    for _ in range(2):
        out = bs.search(category="hotel", sources=["yell"])
        assert "error" not in out and out["total_returned"] == 1 and out["cache"]["hits"] == 0
    assert a.n() == 2
    blocker = state / "a-file"
    blocker.write_text("x")
    monkeypatch.setitem(os.environ, "ORDO_STATE_DIR", str(blocker / "below"))   # cannot be created
    assert bs.search(category="hotel", sources=["yell"])["total_returned"] == 1


# ── personal numbers ──────────────────────────────────────────
def test_an_11_digit_number_never_appears_in_any_output(monkeypatch):
    state = env(monkeypatch)
    dirty = hotel(description=f"owner {PN}", address=f"ბათუმი, რუსთაველის 1 ({PN})", id_code=PN,
                  url=f"https://yell.example.ge/company/{PN}")
    dirty["director"] = f"გიორგი მაგალითაძე {PN}"
    a = FakeDetail("yell", [dirty, hotel(name="შპს კოლხეთი", id_code=ID1, phones=PH2, source_id="h2")],
                   id_lookup=True, details={"h1": dirty})
    bs = BusinessSearch(adapters=[a], geostat=FakeGeostat(), companyinfo=FakeCompanyInfo(), timeout=5)
    bs.PROBE_PAUSE = 0
    outs = [bs.search(category="hotel", city="ბათუმი"), bs.search(query=f"კოლხეთი {PN}"),
            bs.company(id_code=ID1), bs.company(id_code=PN), bs.company(name="Hotel Kolkheti", city="ბათუმი"),
            bs.company(name=f"x{PN}"), bs.contacts(id_code=ID1, probe_website=False),
            bs.contacts(name="Hotel Kolkheti", city="ბათუმი", probe_website=False),
            bs.contacts(company_key="phone:555000001", probe_website=False), bs.contacts(id_code=PN),
            bs.dedupe_plan([dirty, {"name": f"Shop {PN}", "id_code": PN, "director": PN, "phones": [PN, PH3]}]),
            bs.dedupe_plan(), bs.sources(), bs.health()]
    for out in outs:
        no_pn(out)
    assert outs[0]["total_returned"] >= 1 and outs[2]["found"] is True and outs[4]["found"] is True
    assert "withheld" in json.dumps(outs[0], ensure_ascii=False)
    assert outs[10]["singletons"][-1]["company_key"].startswith("phone:555000003")
    assert PN.encode() not in (state / "business_cache.db").read_bytes()     # nor in the cache file
    assert "+79161234567" in json.dumps(business_api._scrub({"phones": ["+79161234567"]}))   # foreign phones stay


# ── company ───────────────────────────────────────────────────
def test_company_by_id_code_merges_every_id_lookup(monkeypatch):
    geo, ci = FakeGeostat(), FakeCompanyInfo()
    comp = Fake("compania", [hotel("compania", name="Kolkheti Hotel", id_code=ID1, phones=PH2,
                                   emails="hotel@example.ge")], id_lookup=True)
    plain = Fake("yell", [hotel()])                                       # declares no ID lookup: not asked
    out = make(monkeypatch, comp, plain, geostat=geo, companyinfo=ci).company(id_code=f" {ID1[:3]} {ID1[3:]} ")
    assert out["found"] is True and out["match"] == "id_code" and out["company_key"] == f"id:{ID1}"
    assert [s["source"] for s in out["sources"]] == ["compania", "geostat", "companyinfo"] and plain.calls == []
    assert out["legal_name"] == "შპს კოლხეთი" and out["name"] == "Kolkheti Hotel" and out["legal_form"]
    assert out["phones"] == ["+995555000002", "+995555000001"]
    assert out["emails"] == ["hotel@example.ge", "info@example.ge", "office@example.ge"]
    assert geo.calls[-1] == ("search", {"id_code": ID1, "limit": 5}) and ci.n("company") == 1
    assert out["partial"] is False and all(s["found"] for s in out["sources_checked"])
    miss = make(monkeypatch, geostat=FakeGeostat(), companyinfo=FakeCompanyInfo()).company(id_code=ID3)
    assert miss["found"] is False and "not proof" in miss["note"] and miss["warning"] == WARNING
    half = make(monkeypatch, geostat=FakeGeostat(behavior="error"), companyinfo=FakeCompanyInfo()).company(id_code=ID1)
    assert half["found"] is True and half["partial"] is True and half["missing_sources"][0]["source"] == "geostat"


def test_company_by_name_enriches_the_single_match_with_one_detail_per_source(monkeypatch):
    listing = hotel(phones="", source_id="h1")
    detail = hotel(phones=PH1, emails="info@example.ge", website="kolkheti.example.ge", source_id="h1",
                   contact_person={"name": "Nino Example", "role": "Sales manager", "email": "nino@example.ge"})
    a = FakeDetail("yell", [listing, hotel(name="Hotel Era Palace", phones=PH2, source_id="h2")], details={"h1": detail})
    geo, ci = FakeGeostat(), FakeCompanyInfo()
    out = make(monkeypatch, a, geostat=geo, companyinfo=ci).company(name="კოლხეთი", city="ბათუმი")
    assert out["found"] is True and out["match"] == "exact_name" and out["id_code"] == ID1
    assert a.n("search") == 1 and a.n("company") == 1 and a.calls[-1]["args"] == {"source_id": "h1"}
    assert geo.n() == 1 and ci.n("search_companies") == 1 and ci.n("company") == 1   # Geostat row was complete
    assert out["emails"][0] == "info@example.ge" and out["contact_person"]["name"] == "Nino Example"
    assert out["company_key"] == f"id:{ID1}" and out["sources_count"] == 3
    assert sorted(s["source"] for s in out["sources_checked"] if s.get("detail")) == ["companyinfo", "yell"]


def test_company_by_name_ambiguous_partial_and_not_found(monkeypatch):
    two = Fake("yell", [hotel(id_code=ID1), hotel(id_code=ID2, phones=PH2, city="თბილისი", source_id="h2"),
                        hotel(name="Kolkheti Palace Batumi", phones=PH3, source_id="h3")])
    bs = make(monkeypatch, two)
    amb = bs.company(name="Hotel Kolkheti")
    assert amb["found"] is False and amb["ambiguous"] is True and "nothing was guessed" in amb["note"]
    assert [c["id_code"] for c in amb["candidates"]] == [ID1, ID2] and "phones" not in amb["candidates"][0]
    part = bs.company(name="Kolkheti Palace")                            # one listed name extends it
    assert part["found"] is True and part["match"] == "partial_name" and part["name"] == "Kolkheti Palace Batumi"
    longer = bs.company(name="Kolkheti Batumi Resort")                   # it extends two listed names
    assert longer["ambiguous"] is True and len(longer["candidates"]) == 2
    none = bs.company(name="Nonexistent Trading")
    assert none["found"] is False and none["candidates"] == [] and "ambiguous" not in none


# ── contacts ──────────────────────────────────────────────────
def test_contacts_carry_their_source(monkeypatch):
    comp = Fake("compania", [hotel("compania", id_code=ID1, phones=[PH2, PH1], emails="hotel@example.ge",
                                   socials="https://facebook.com/kolkheti", website="kolkheti.example.ge",
                                   contact_person={"name": "Nino Example", "role": "Manager", "phone": PH3})],
                id_lookup=True)
    out = make(monkeypatch, comp, geostat=FakeGeostat(), companyinfo=FakeCompanyInfo()).contacts(
        id_code=ID1, probe_website=False)
    assert out["found"] is True and out["company_key"] == f"id:{ID1}" and out["website_probe"] == {
        "skipped": "probe_website=false"}
    got = {(c["type"], c["value"]): c for c in out["contacts"]}
    assert got[("phone", "+995555000002")]["source"] == "compania"
    assert got[("phone", "+995555000001")]["also_in"] == ["geostat"]
    assert got[("email", "office@example.ge")]["source"] == "companyinfo"
    assert got[("email", "office@example.ge")]["source_url"] == "https://www.companyinfo.ge/ka/corporations/77"
    assert got[("director", "გიორგი მაგალითაძე")]["source"] == "geostat"
    assert got[("contact_person", "Nino Example")] == {
        "type": "contact_person", "value": "Nino Example", "role": "Manager", "phone": "+995555000003",
        "source": "compania", "source_url": "https://compania.example.ge/x"}
    assert ("website", "https://kolkheti.example.ge") in got and ("social", "https://facebook.com/kolkheti") in got
    assert out["contacts_count"] == len(out["contacts"]) and all(c["source_url"] for c in out["contacts"])
    assert "phones" not in out                                           # contacts only, not the whole record


def test_contacts_company_key_resolution(monkeypatch):
    env(monkeypatch)
    a = Fake("yell", [hotel(website="kolkheti.example.ge")])
    geo = FakeGeostat()
    bs = BusinessSearch(adapters=[a], geostat=geo, timeout=5)
    gone = bs.contacts(company_key="phone:555000001", probe_website=False)
    assert gone["error_code"] == "not_found" and "name + city" in gone["error"] and "website" in gone["error"]
    by_id = bs.contacts(company_key=f"id:{ID1}", probe_website=False)
    assert by_id["found"] is True and geo.calls[-1][1]["id_code"] == ID1
    key = bs.search(category="hotel", sources=["yell"])["items"][0]["company_key"]
    assert key == "phone:555000001"
    calls = a.n()
    for k in (key, "name:kolkheti|batumi"):
        hit = bs.contacts(company_key=k, probe_website=False)
        assert hit["found"] is True and hit["match"] == "company_key" and hit["name"] == "Hotel Kolkheti"
        phone = hit["contacts"][0]                                       # the cached Geostat row joined it
        assert (phone["type"], phone["value"], phone["source"], phone["source_url"], phone["also_in"]) == \
            ("phone", "+995555000001", "yell", "https://yell.example.ge/x", ["geostat"])
        assert hit["id_code"] == ID1 and hit["cache"]["misses"] == 0
    assert a.n() == calls                                                # served from the cache, no request
    assert bs.contacts(company_key="nonsense")["error_code"] == "bad_input"
    assert bs.contacts(company_key="phone:")["error_code"] == "bad_input"


# ── website probe ─────────────────────────────────────────────
HOME = """<html><head><script>var e = "tracker@sentry.io";</script></head><body>
<a href="/ka/about">ჩვენ შესახებ</a> <a href="/ka/contact">კონტაქტი</a> <a href="/ka/contact-2">Contact 2</a>
<a href="https://other.example.com/contact">partner contact</a>
<a href="tel:+995555000001">call</a> <a href="mailto:info@example.ge?subject=hi">mail</a>
<p>Sales: sales@example.ge, logo@2x.png</p>
<a href="https://www.facebook.com/KolkhetiHotel/">fb</a> <a href="https://www.facebook.com/sharer/sharer.php?u=x">share</a>
<a href="https://instagram.com/kolkheti.hotel">ig</a> <a href="https://www.linkedin.com/company/kolkheti">in</a>
<a href="https://www.linkedin.com/in/nino-example">person</a></body></html>"""
CONTACT = """<html><body><a href="tel:0322000002">office</a> <a href="mailto:info@example.ge">mail</a>
booking&#64;example.ge <a href="tel:+995 555 00 00 01">again</a></body></html>"""


class Resp:
    def __init__(self, url, body, status=200):
        self._url, self._body, self.status = url, body.encode("utf-8"), status

    def read(self, n=-1):
        return self._body if n is None or n < 0 else self._body[:n]

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Opener:
    """pages: url -> body | (final_url, body) | an Exception to raise; anything else is HTTP 404."""

    def __init__(self, pages):
        self.pages, self.log = pages, []

    def open(self, req, timeout=None):
        url = req.full_url
        self.log.append({"url": url, "ua": req.get_header("User-agent"), "timeout": timeout})
        page = self.pages.get(url)
        if page is None:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        if isinstance(page, Exception):
            raise page
        return Resp(*page) if isinstance(page, tuple) else Resp(url, page)


def fake_check(url, allowed_hosts=None):
    """_check_public_url without DNS: literal private addresses are refused, names are public."""
    host = urllib.parse.urlsplit(url).hostname or ""
    try:
        return "" if ipaddress.ip_address(host).is_global else f"host {host!r} resolves to a non-public address"
    except ValueError:
        return ""


SITE = "https://kolkheti.example.ge"


def probe(monkeypatch, pages, **kw):
    opener = Opener(pages)
    monkeypatch.setattr(business_api, "_safe_opener", lambda allowed_hosts=None: opener)
    monkeypatch.setattr(business_api, "_check_public_url", fake_check)
    bs = make(monkeypatch, cache=kw.pop("cache", False))
    return bs, opener, bs.contacts(**{"website": SITE, **kw})


def test_website_probe_extracts_contacts_from_home_and_one_contact_page(monkeypatch):
    pages = {SITE + "/robots.txt": "User-agent: *\nDisallow: /admin/\n", SITE: HOME,
             SITE + "/ka/contact": CONTACT, SITE + "/ka/contact-2": CONTACT, SITE + "/ka/about": CONTACT}
    bs, opener, out = probe(monkeypatch, pages, city="თბილისი")
    assert [c["url"] for c in opener.log] == [SITE + "/robots.txt", SITE, SITE + "/ka/contact"]
    assert all(c["ua"] == business_api.bc.UA and c["timeout"] == 15 for c in opener.log)
    got = {(c["type"], c["value"]): c["source_url"] for c in out["contacts"]}
    assert all(c["source"] == "website" for c in out["contacts"])
    assert got == {("phone", "+995555000001"): SITE, ("email", "info@example.ge"): SITE,
                   ("email", "sales@example.ge"): SITE,
                   ("social", "https://www.facebook.com/KolkhetiHotel/"): SITE,
                   ("social", "https://instagram.com/kolkheti.hotel"): SITE,
                   ("social", "https://www.linkedin.com/company/kolkheti"): SITE,
                   ("phone", "+995322000002"): SITE + "/ka/contact",
                   ("email", "booking@example.ge"): SITE + "/ka/contact"}
    wp = out["website_probe"]
    assert wp["robots"] == "allowed" and [p["url"] for p in wp["pages_fetched"]] == [SITE, SITE + "/ka/contact"]
    assert out["found"] is False and out["company_key"] == "domain:kolkheti.example.ge" and out["partial"] is False
    assert out["sources_checked"] == [{"source": "website", "host": "kolkheti.example.ge", "cached": False}]
    assert extract_contacts(HOME, SITE)[0] == {"type": "phone", "value": "+995555000001", "source": "website",
                                               "source_url": SITE}


def test_website_probe_is_cached_and_size_capped(monkeypatch):
    big = HOME + "<p>" + "x" * 1_200_000 + " late@example.ge</p>"
    bs, opener, out = probe(monkeypatch, {SITE: big}, cache=True)        # no robots.txt (404) = allowed
    assert ("email", "late@example.ge") not in {(c["type"], c["value"]) for c in out["contacts"]}
    assert out["cache"]["misses"] == 1 and len(opener.log) == 3
    again = bs.contacts(company_key="domain:kolkheti.example.ge")
    assert len(opener.log) == 3 and again["cache"] == {"hits": 1, "misses": 0, "enabled": True}
    assert again["contacts"] == out["contacts"] and again["sources_checked"][0]["cached"] is True
    bs.contacts(website=SITE, refresh=True)
    assert len(opener.log) == 6


def test_website_probe_respects_robots_txt(monkeypatch):
    for robots in ("User-agent: *\nDisallow: /\n", "User-agent: OrdoMCP\nDisallow: /\n\nUser-agent: *\nAllow: /\n"):
        bs, opener, out = probe(monkeypatch, {SITE + "/robots.txt": robots, SITE: HOME})
        assert out["website_probe"] == {"url": SITE, "skipped": "robots_disallowed"} and out["contacts"] == []
        assert [c["url"] for c in opener.log] == [SITE + "/robots.txt"] and out["partial"] is False
    forbidden = urllib.error.HTTPError(SITE + "/robots.txt", 403, "Forbidden", {}, None)
    bs, opener, out = probe(monkeypatch, {SITE + "/robots.txt": forbidden, SITE: HOME})
    assert out["website_probe"]["skipped"] == "robots_disallowed" and len(opener.log) == 1
    # the contact page is closed, the home page is not
    pages = {SITE + "/robots.txt": "User-agent: *\nDisallow: /ka/contact\n", SITE: HOME, SITE + "/ka/contact": CONTACT}
    bs, opener, out = probe(monkeypatch, pages)
    assert [c["url"] for c in opener.log] == [SITE + "/robots.txt", SITE]
    assert out["website_probe"]["contact_page"] == {"url": SITE + "/ka/contact", "skipped": "robots_disallowed"}
    assert ("phone", "+995555000001") in {(c["type"], c["value"]) for c in out["contacts"]}


def test_website_probe_refuses_non_public_hosts_and_redirects(monkeypatch):
    opener = Opener({})
    monkeypatch.setattr(business_api, "_safe_opener", lambda allowed_hosts=None: opener)
    bs = make(monkeypatch)                                               # the REAL _check_public_url
    for url in ("http://127.0.0.1/", "http://10.0.0.5:8080/admin", "http://169.254.169.254/latest/meta-data"):
        out = bs.contacts(website=url)
        assert out["missing_sources"][0]["error_code"] == "non_public_host" and out["partial"] is True
        assert out["contacts"] == [] and "non-public" in out["website_probe"]["error"]
    assert opener.log == []                                              # nothing was ever requested
    # a redirect that lands on a private address: the body is thrown away
    secret = "<a href='mailto:root@internal.example.ge'>x</a>"
    bs, opener, out = probe(monkeypatch, {SITE: ("http://192.168.1.10/admin", secret)})
    assert out["contacts"] == [] and out["website_probe"]["error_code"] == "non_public_host"
    assert "redirect refused" in out["website_probe"]["error"]
    # ... and the refusal raised by the guarded opener itself
    hop = urllib.error.HTTPError("http://10.0.0.1/", 302, "redirect refused: host '10.0.0.1' resolves to a "
                                 "non-public address (10.0.0.1)", {}, None)
    bs, opener, out = probe(monkeypatch, {SITE: hop})
    assert out["website_probe"]["error_code"] == "non_public_host" and out["partial"] is True
    blocked = urllib.error.HTTPError(SITE, 403, "Forbidden", {}, None)
    bs, opener, out = probe(monkeypatch, {SITE: blocked})
    assert out["missing_sources"] == [{"source": "website", "host": "kolkheti.example.ge",
                                       "reason": "HTTP 403 Forbidden", "error_code": "blocked"}]


# ── input validation of every tool ────────────────────────────
def test_input_validation(monkeypatch):
    a = Fake("yell", [hotel()])
    bs = make(monkeypatch, a)
    bad = [bs.search(), bs.search(city="ბათუმი"), bs.search(category="hotel", limit=0),
           bs.search(category="hotel", limit=101), bs.search(category="hotel", page=0),
           bs.search(category="hotel", limit="many"), bs.search(query="x" * 121),
           bs.company(), bs.company(name="x"), bs.company(id_code="12345678"), bs.company(id_code="40000000A"),
           bs.company(id_code=PN), bs.company(id_code="4000000010"),
           bs.contacts(), bs.contacts(city="ბათუმი"), bs.contacts(company_key="id"),
           bs.contacts(website="https://facebook.com/kolkheti"), bs.contacts(id_code=PN),
           bs.dedupe_plan("x"), bs.dedupe_plan([]), bs.dedupe_plan(["x"]), bs.dedupe_plan([{"name": "a"}] * 501),
           bs.health(sources=["nosuch"])]
    for out in bad:
        assert out["error_code"] == "bad_input" and out["error"] and out["warning"] == WARNING, out
    assert a.calls == []                                                 # nothing was requested
    assert "city alone is too broad" in bad[1]["error"] and "personal number" in bad[11]["error"]
    assert "1..500" in bad[21]["error"] and "501" in bad[21]["error"]


# ── sources / dedupe_plan / health ────────────────────────────
def test_sources_lists_adapters_registries_and_what_is_not_wrapped(monkeypatch):
    a, opt = Fake("yell"), Fake("bag", default=False)
    a.LIMITS, a.TIER = "robots.txt: /search.php disallowed (checked 2026-12)", 1
    out = make(monkeypatch, a, opt, geostat=FakeGeostat()).sources()
    rows = {r["source"]: r for r in out["sources"]}
    assert list(rows) == ["geostat", "companyinfo", "yell", "bag"]
    assert rows["yell"]["limits"] == a.LIMITS and rows["yell"]["kind"] == "directory" and rows["bag"]["opt_in"] is True
    assert rows["geostat"]["kind"] == "registry" and rows["geostat"]["configured"] is True
    assert rows["geostat"]["id_lookup"] is True and rows["companyinfo"]["configured"] is False
    for r in rows.values():
        assert {"label", "host", "tier", "default", "access", "coverage", "gives", "filters", "limits"} <= set(r)
    assert out["default_sources"] == ["geostat", "companyinfo", "yell"] and out["opt_in_sources"] == ["bag"]
    nwf = {r["source"]: r for r in out["not_wrapped"]}
    nw = {k: r["reason"] for k, r in nwf.items()}
    assert set(nw) >= {"gcci.ge", "infoshop.ge", "2gis.ge", "georgiayp.com", "finfo.ge",
                       "statsnet.co", "opencorporates.com"}
    assert "Disallow: /" in nw["gcci.ge"] and "automated" in nw["georgiayp.com"]
    assert "robots-disallowed" in nw["georgiayp.com"]
    assert "1020.ge" not in nw and "dentos.ge" not in nw          # now wrapped sources
    assert "bia.ge" not in nw and "tenders.ge" not in nw          # now opt-in Tier 2 (BIA source / tenders_ge_* tools)
    assert nwf["08.ge"]["manual_url"] == "https://08.ge/" and nwf["itrade.ge"]["manual_url"] == "https://itrade.ge/"
    assert out["warning"] == WARNING and out["cache"]["ttl_days"] == {"registry": 30, "listing": 7, "detail": 14,
                                                                      "website": 14}


def test_dedupe_plan_rules_and_records(monkeypatch):
    bs = make(monkeypatch)
    rules = bs.dedupe_plan()
    assert [k["kind"] for k in rules["key_kinds"]] == ["id", "phone", "domain", "social", "name"]
    assert len(rules["rules"]) >= 6 and rules["example"] and rules["max_records"] == 500
    assert "name" in rules["record_fields"] and rules["warning"] == WARNING
    mine = [{"name": "Hotel Kolkheti", "city": "Batumi", "phones": "555 00 00 01; 0322 00 00 02", "crm_id": 17},
            {"name": "შპს კოლხეთი", "id_code": 400000001, "phones": ["+995555000001"], "website": "KOLKHETI.example.ge/"},
            {"name": "Era Palace", "id_code": ID2, "website": "https://www.kolkheti.example.ge", "lat": "x"},
            {"name": "Lonely Shop", "city": "ქუთაისი", "emails": ["shop@example.ge"], "contact_person": "nobody"},
            *[{"name": f"Mall shop {n}", "phones": "+995 555 00 00 77"} for n in "ABCD"]]
    out = bs.dedupe_plan(mine)
    assert out["records"] == 8 and out["unique_companies"] == 7
    assert [(g["company_key"], g["members"], g["merged_on"]) for g in out["groups"]] == \
        [(f"id:{ID1}", [0, 1], ["phone:555000001"])]
    merged = out["groups"][0]["merged"]
    assert merged["phones"] == ["+995555000001", "+995322000002"] and "crm_id" not in merged
    assert merged["website"] == "https://kolkheti.example.ge" and merged["id_code"] == ID1
    assert [s["index"] for s in out["singletons"]] == [2, 3, 4, 5, 6, 7]
    assert out["singletons"][1]["company_key"] == "name:lonelishop|kutaisi"
    assert out["conflicts"][0]["key"] == "domain:kolkheti.example.ge" and out["conflicts"][0]["members"] == [1, 2]
    assert out["generic_keys"] == [{"key": "phone:555000077", "records": 4, "distinct_names": 4}]
    assert merged["shares_contact_with"] == [f"id:{ID2}"]
    assert bs.dedupe_plan([{"name": "a"}] * 500)["unique_companies"] == 500


def test_health_one_request_per_source_never_cached(monkeypatch):
    env(monkeypatch)
    release = threading.Event()
    ok, bad = Fake("yell", [hotel()]), Fake("city24", behavior="error")
    slow, opt = Fake("madloba", behavior="hang", release=release), Fake("bag", [hotel("bag")], default=False)
    geo = FakeGeostat()
    bs = BusinessSearch(adapters=[ok, bad, slow, opt], geostat=geo, timeout=0.3)
    try:
        out = bs.health()
        rows = {r["source"]: r for r in out["sources"]}
        assert set(rows) == {"geostat", "companyinfo", "yell", "city24", "madloba"} and opt.calls == []
        assert rows["yell"] == {"source": "yell", "host": "yell.example.ge", "ok": True, "http_status": 200,
                                "records": 1, "elapsed_ms": 5, "error_code": None,
                                "sample": {"name": "Hotel Kolkheti", "city": "ბათუმი", "phones": ["+995555000001"]}}
        assert rows["geostat"]["ok"] is True and rows["geostat"]["records"] == 2 and rows["geostat"]["http_status"] == 200
        assert (rows["city24"]["ok"], rows["city24"]["error_code"], rows["city24"]["http_status"]) == (False, "blocked", 403)
        assert rows["madloba"]["error_code"] == "timeout" and rows["companyinfo"]["error_code"] == "not_configured"
        assert out["summary"] == {"checked": 5, "ok": 2, "failed": 3,
                                  "failed_sources": ["companyinfo", "city24", "madloba"]} or \
            sorted(out["summary"]["failed_sources"]) == ["city24", "companyinfo", "madloba"]
        assert out["warning"] == WARNING
        bs.health(sources=["yell", "bag", "nosuch"])
        assert ok.n() == 2 and opt.n() == 1                              # live every time, opt-in when named
    finally:
        release.set()


def test_a_misspelt_website_a_chain_host_and_name_spellings_do_not_decide_identity():
    reg = rec("geostat", "შპს ერა პალასი", id_code=ID1, city="ბათუმი", website="erapalase.example.ge")   # a typo
    own = rec("gobatumi", "ერა პალასი", city="ბათუმი", phones=PH2, website="erapalace.example.ge")
    out = merge_records([reg, own], registry_trust=("geostat",))
    assert len(out["items"]) == 1 and out["items"][0]["merged_on"] == ["name:erapalasi|batumi"]
    assert out["items"][0]["id_code"] == ID1 and out["items"][0]["website"] == "https://erapalace.example.ge"
    other = dict(reg, website="https://erapalasi.example.ge")            # two letters apart: another website
    assert len(merge_records([other, own], registry_trust=("geostat",))["items"]) == 2
    for a, b, near in (("domain:erapalase.ge", "domain:erapalace.ge", True), ("domain:hotelera.ge", "domain:hoteleraa.ge", True),
                       ("domain:era.ge", "domain:ara.ge", False), ("domain:erapalase.ge", "domain:erapalasi.com", False)):
        assert business_api._near(a, b) is near and business_api._near(b, a) is near, (a, b)
    spell = [rec(s, n, city="ბათუმი", phones=PH3) for s, n in (
        ("madloba", "Le Meridien Batumi"), ("infoajara", "ლე მერიდიენ"), ("kompas", "Le Méridien ბათუმი"),
        ("madloba", "5-star hotel Le Meridien Batumi on the seafront"), ("yell", "Le Meridien Batumi Resort"))]
    assert len({name_key(r["name"]) for r in spell}) == 4                # four spellings ...
    one_hotel = merge_records(spell)                                     # ... of ONE name: the phone is no mall number
    assert len(one_hotel["items"]) == 1 and one_hotel["generic_keys"] == []
    assert name_key("Le Méridien") == name_key("Le Meridien") == "lemeridien"
    a = rec("yell", "Sheraton Batumi", city="ბათუმი", phones=PH1, website="https://www.marriott.com/hotels/sheraton-batumi")
    b = rec("kompas", "Le Meridien Batumi", city="ბათუმი", phones=PH2, website="https://www.marriott.com/hotels/le-meridien-batumi/")
    assert a["website"] == "https://www.marriott.com/hotels/sheraton-batumi"            # kept as the website ...
    assert not [k for k in identity_keys(a) + identity_keys(b) if k.startswith("domain:")]     # ... never a key
    assert len(merge_records([a, b])["items"]) == 2
    rows = [rec("yell", "Hotel Kolkheti", source_id="h1"), rec("yell", "Kolkheti Palace", source_id="h1", phones=PH1),
            rec("city24", "Other", source_id="h1")]
    assert len(merge_records(rows)["items"]) == 3                        # a caller's list: never joined on ids
    joined = merge_records(rows, same_listing=True)                      # a pool: a list row + its own detail page
    assert sorted(map(len, joined["groups"])) == [1, 2] and joined["items"][0]["phones"] == ["+995555000001"]


# ── search -> company round trip (name with generic words, company_key, website) ──
ERA_GEO = [{"id_code": ID1, "name": "შპს ერა პალასი", "legal_form": "შეზღუდული პასუხისმგებლობის საზოგადოება",
            "size": "მცირე", "activity": "55.10.1 სასტუმროები", "legal_address": "საქართველო, ქ. ბათუმი, ზღვის ქ. 7",
            "legal_region": "აჭარა", "actual_address": "", "head": "გიორგი მაგალითაძე", "head_id_number": PN,
            "partner": "", "email": "", "phone": "", "web": "https://WWW.ERAPALASI.EXAMPLE.GE"}]


def era(monkeypatch, cache=True, rival=False):
    """The shape of the live case: the listing name carries a generic word ("სასტუმრო …"), the register
    holds "შპს …", and the two directories that list the hotel cannot be searched by name."""
    city24 = Fake("city24", [rec("city24", "სასტუმრო ერა პალასი", city="ბათუმი", address="ზღვის ქ. 7",
                                 source_id="c1", website="erapalasi.example.ge" if rival else "")],
                  behavior="listing_only")
    phonebook = Fake("phonebook", [rec("phonebook", "შპს ერა პალასი", id_code=ID1, city="ბათუმი", phones=PH1,
                                       source_id="p1")], behavior="listing_only")
    # another listing of the same name whose OWN website differs: by the merge rules NOT the same company
    other = Fake("gobatumi", [rec("gobatumi", "ერა პალასი", city="ბათუმი", phones=PH2, source_id="g1",
                                  website="erapalace.example.ge")] if rival else [], by_name=True)
    geo = FakeGeostat(rows=ERA_GEO)
    bs = make(monkeypatch, city24, phonebook, other, geostat=geo, cache=cache)
    return bs, geo, city24, phonebook


def test_website_is_normalized_and_domain_keys_are_unchanged(monkeypatch):
    for raw, want in (("https://WWW.ERAPALASI.EXAMPLE.GE", "https://www.erapalasi.example.ge"),
                      ("HTTP://Example.GE/Path/", "http://example.ge/Path"),          # the path keeps its case
                      ("kolkheti.example.ge/", "https://kolkheti.example.ge"),
                      ("https://x.example.ge/?a=1", "https://x.example.ge/?a=1"),
                      ("https://facebook.com/kolkheti", "")):
        assert norm_website(raw) == want, raw
    assert norm_website(norm_website("WWW.X.Example.ge/")) == "https://www.x.example.ge"       # idempotent
    up, low = rec("a", "Era", website="https://WWW.ERAPALASI.EXAMPLE.GE/"), rec("b", "Era", website="erapalasi.example.ge")
    assert up["website"] == "https://www.erapalasi.example.ge" and norm_domain(up["website"]) == "erapalasi.example.ge"
    assert identity_keys(up) == identity_keys(low) == ["domain:erapalasi.example.ge"]
    stale = dict(up, website="https://WWW.ERAPALASI.EXAMPLE.GE/")        # a row cached before the fix
    assert merge_records([stale])["items"][0]["website"] == "https://www.erapalasi.example.ge"
    bs, _, _, _ = era(monkeypatch)
    item = bs.search(category="hotel", city="ბათუმი")["items"][0]
    assert item["website"] == "https://www.erapalasi.example.ge" and "domain:erapalasi.example.ge" in item["identity_keys"]
    www = Fake("yell", [rec("yell", "Era Palasi", id_code=ID1, website="http://erapalasi.example.ge/")], id_lookup=True)
    cont = make(monkeypatch, www, geostat=FakeGeostat(rows=ERA_GEO)).contacts(id_code=ID1, probe_website=False)
    sites = [(c["value"], c.get("also_in")) for c in cont["contacts"] if c["type"] == "website"]
    assert sites == [("http://erapalasi.example.ge", ["geostat"])]       # http / https / www: one website, once


def test_name_core_drops_generic_words_and_legal_forms():
    for name, core in (("სასტუმრო ერა პალასი", "ერა პალასი"), ("შპს „ერა პალასი“", "ერა პალასი"),
                       ("Era Palace Hotel, LLC", "Era Palace"), ("Hotel Georgia", ""), ("Le Meridien", "Le Meridien")):
        assert name_core(name) == core, name
    assert name_key("სასტუმრო ერა პალასი") == name_key("შპს ერა პალასი") == "erapalasi"
    assert business_api._nk("სასტუმრო ერა") == business_api._nk("შპს ერა") == "era"           # too short for name_key


def test_search_item_resolves_back_by_name_and_city(monkeypatch):
    bs, geo, city24, phonebook = era(monkeypatch)
    item = bs.search(category="სასტუმრო", city="ბათუმი", limit=25)["items"][0]
    assert (item["name"], item["id_code"], item["company_key"]) == ("სასტუმრო ერა პალასი", ID1, f"id:{ID1}")
    assert {s["source"] for s in item["sources"]} == {"city24", "phonebook", "geostat"}
    calls = (city24.n(), phonebook.n())
    out = bs.company(name=item["name"], city=item["city"])
    assert out["found"] is True and out["match"] == "exact_name"
    assert out["company_key"] == item["company_key"] and out["id_code"] == ID1          # the ID code is kept
    assert out["legal_name"] == "შპს ერა პალასი" and out["legal_form"] and out["phones"] == ["+995555000001"]
    assert out["query"] == {"name": "სასტუმრო ერა პალასი", "city": "batumi", "searched_as": ["ერა პალასი"]}
    assert ("search", "ერა პალასი") in [(c[0], c[1].get("name")) for c in geo.calls]    # not "სასტუმრო ერა პალასი"
    assert {s["source"] for s in out["sources"]} == {"city24", "phonebook", "geostat"}
    via = {c["source"] for c in out["sources_checked"] if c.get("via") == "response_cache"}
    assert via == {"city24", "phonebook"}                                # joined from the cache ...
    assert (city24.n("company"), phonebook.n("company")) == (0, 0) and "similar_candidates" not in out
    assert {s["source"] for s in out["skipped_sources"]} == {"city24", "phonebook"}     # ... they have no name search
    assert len(out["skipped_sources"]) == 2 and [m["error_code"] for m in out["missing_sources"]] == ["not_configured"]
    cont = bs.contacts(name=item["name"], city=item["city"], probe_website=False)
    assert cont["found"] is True and cont["company_key"] == item["company_key"] and cont["id_code"] == ID1
    assert (city24.n(), phonebook.n()) == (calls[0] + 2, calls[1] + 2)   # asked, answered "not applicable"; no retry
    assert out["name"] == "სასტუმრო ერა პალასი" and out["other_names"] == ["შპს ერა პალასი"]
    for name in ("შპს ერა პალასი", "ერა პალასი", "Hotel ერა პალასი"):     # other spellings of the same name
        again = bs.company(name=name, city="Batumi")
        assert again["found"] is True and again["company_key"] == f"id:{ID1}", name
    assert bs.company(name="შპს ერა პალასი", city="Batumi")["name"] == "შპს ერა პალასი"    # answers under the asked name


def test_name_lookup_without_cache_asks_for_the_distinctive_words(monkeypatch):
    bs, geo, _, _ = era(monkeypatch, cache=False)
    out = bs.company(name="სასტუმრო ერა პალასი", city="ბათუმი")
    assert out["found"] is True and out["id_code"] == ID1 and out["match"] == "exact_name"
    assert [s["source"] for s in out["sources"]] == ["geostat"] and out["cache"]["enabled"] is False
    none = bs.company(name="სასტუმრო არარსებული", city="ბათუმი")          # both spellings were tried, then given up
    assert none["found"] is False and none["candidates"] == []
    assert none["query"]["searched_as"] == ["არარსებული", "სასტუმრო არარსებული"]
    assert [c[1]["name"] for c in geo.calls if c[0] == "search"][-2:] == ["არარსებული", "სასტუმრო არარსებული"]
    assert len(none["skipped_sources"]) == 2                             # reported once, not once per try
    generic = bs.company(name="Hotel Georgia", city="ბათუმი")            # nothing distinctive: asked as written
    assert generic["found"] is False and "searched_as" not in generic["query"]


def test_same_name_not_merged_is_a_candidate_never_a_guess(monkeypatch):
    one = Fake("biznesebi", [rec("biznesebi", "სასტუმრო ერა პალასი", city="ბათუმი", phones=PH1,
                                 website="erapalasi.example.ge")], by_name=True)
    two = Fake("gobatumi", [rec("gobatumi", "ერა პალასი", city="ბათუმი", phones=PH2,
                                website="erapalace.example.ge")], by_name=True)
    amb = make(monkeypatch, one, two).company(name="შპს ერა პალასი", city="ბათუმი")     # neither is named so
    assert amb["found"] is False and amb["ambiguous"] is True
    assert [c["company_key"] for c in amb["candidates"]] == ["phone:555000001", "phone:555000002"]
    assert "company_key" in amb["note"]
    bs, _, _, _ = era(monkeypatch, rival=True)
    items = bs.search(category="hotel", city="ბათუმი")["items"]
    assert [i["company_key"] for i in items] == [f"id:{ID1}", "phone:555000002"]      # two items in the search too
    out = bs.company(name=items[0]["name"], city="ბათუმი")               # the name as listed picks ITS item ...
    assert out["found"] is True and out["company_key"] == f"id:{ID1}" and out["id_code"] == ID1
    assert [c["company_key"] for c in out["similar_candidates"]] == ["phone:555000002"]  # ... and names the other
    assert "NOT merged" in out["similar_note"] and "phones" not in out["similar_candidates"][0]
    twin = bs.company(name=items[1]["name"], city="ბათუმი")
    assert twin["company_key"] == "phone:555000002" and twin["id_code"] == ""
    assert [c["id_code"] for c in twin["similar_candidates"]] == [ID1]
    cont = bs.contacts(name=items[1]["name"], city="ბათუმი", probe_website=False)
    assert cont["similar_candidates"] == twin["similar_candidates"]


def test_company_takes_a_company_key_without_name_resolution(monkeypatch):
    bs, geo, city24, phonebook = era(monkeypatch, rival=True)
    gone = bs.company(company_key="phone:555000002")
    assert gone["error_code"] == "not_found" and "name + city" in gone["error"]
    items = bs.search(category="hotel", city="ბათუმი")["items"]
    asked = (geo.n(), city24.n(), phonebook.n())
    hit = bs.company(company_key=items[1]["company_key"])                # a phone key: the cache, no request
    assert hit["found"] is True and hit["match"] == "company_key" and hit["name"] == "ერა პალასი"
    assert hit["query"] == {"company_key": "phone:555000002"} and hit["cache"]["misses"] == 0
    assert hit["sources_checked"] == [{"source": "gobatumi", "host": "gobatumi.example.ge", "cached": True,
                                       "via": "response_cache", "records": 1}]
    assert (geo.n(), city24.n(), phonebook.n()) == asked
    by_id = bs.company(company_key=items[0]["company_key"])              # an id key: the ID lookup + cached listings
    assert by_id["found"] is True and by_id["match"] == "id_code" and by_id["id_code"] == ID1
    assert by_id["name"] == "სასტუმრო ერა პალასი" and by_id["phones"] == ["+995555000001"]
    assert {s["source"] for s in by_id["sources"]} == {"city24", "phonebook", "geostat"}
    assert geo.calls[-1] == ("search", {"id_code": ID1, "limit": 5}) and (city24.n(), phonebook.n()) == asked[1:]
    same = bs.company(id_code=ID1)
    assert {k: same[k] for k in ("company_key", "name", "phones", "sources")} == \
        {k: by_id[k] for k in ("company_key", "name", "phones", "sources")}
    wins = bs.company(id_code=ID1, company_key="phone:555000002")        # id_code wins over a key
    assert wins["id_code"] == ID1 and wins["match"] == "id_code"
    for bad in ("nonsense", "phone:", "id", f"id:{PN}", "id:12"):
        assert bs.company(company_key=bad)["error_code"] == "bad_input", bad
    assert "company_key" in bs.company()["error"]


def test_a_detail_page_id_code_brings_in_the_registers(monkeypatch):
    listing = hotel(name="Hotel Marina Coliseum", phones=PH3, source_id="m1")
    detail = hotel(name="Hotel Marina Coliseum", phones=PH3, source_id="m1", id_code=ID3, emails="info@example.ge")
    a = FakeDetail("yell", [listing], details={"m1": detail}, by_name=True)
    rows = [dict(GEO_ROWS[0], id_code=ID3, name="შპს ბათუმი ჰოსპიტალითი", phone="", web="", email="")]
    geo = FakeGeostat(rows=rows)
    out = make(monkeypatch, a, geostat=geo).company(name="სასტუმრო Marina Coliseum", city="ბათუმი")
    assert out["found"] is True and out["id_code"] == ID3 and out["company_key"] == f"id:{ID3}"
    assert out["legal_name"] == "შპს ბათუმი ჰოსპიტალითი" and out["legal_form"] and out["director"]
    assert [s["source"] for s in out["sources"]] == ["yell", "geostat"]
    assert [c[1] for c in geo.calls if c[0] == "search"] == [
        {"page": 1, "limit": 100, "active": True, "name": "Marina Coliseum", "region_code": "15"},
        {"id_code": ID3, "limit": 5}]                                    # by name: nothing; then once by the code
    assert a.n("company") == 1 and a.n("search") == 1


def test_dedupe_plan_reports_unknown_fields(monkeypatch):
    bs = make(monkeypatch)
    out = bs.dedupe_plan([{"name": "Hotel Kolkheti", "phone": PH1}, {"name": "შპს კოლხეთი", "phones": PH1}])
    assert len(out["groups"]) == 1 and out["field_aliases_applied"] == {"phone": "phones"}
    assert out["ignored_fields"] == [] and "fields_note" not in out
    typo = bs.dedupe_plan([{"name": "A shop", "telefon": PH1, "webiste": "a.example.ge", "crm_id": 1},
                           {"name": "B shop", "telefon": PH1, "phones": PH2, "phone": PH3}])
    assert typo["groups"] == [] and "NOT used for matching" in typo["fields_note"]
    assert typo["ignored_fields"] == [{"field": "crm_id", "records": 1},
                                      {"field": "phone", "records": 1, "did_you_mean": "phones"},
                                      {"field": "telefon", "records": 2},
                                      {"field": "webiste", "records": 1, "did_you_mean": "website"}]
    geo = FakeGeostat()
    items = make(monkeypatch, Fake("yell", [hotel()]), geostat=geo).search(category="hotel")["items"]
    back = bs.dedupe_plan(items)                                         # search items are valid records as they are
    assert back["ignored_fields"] == [] and back["field_aliases_applied"] == {} and back["records"] == len(items)


def test_errors_are_dicts_with_an_error_code_never_exceptions(monkeypatch):
    a = Fake("yell", [hotel()])
    bs = make(monkeypatch, a, geostat=FakeGeostat())
    odd = [bs.search(category="hotel", sources=5), bs.health(sources=5), bs.company(name=None),
           bs.company(company_key=5), bs.contacts(company_key=["x"]), bs.dedupe_plan({"name": "a"}),
           bs.company(id_code=object()), bs.contacts(website=5)]
    for out in odd:
        assert isinstance(out, dict) and out["error"] and out["error_code"] == "bad_input", out
    fine = bs.dedupe_plan([{"name": None, "phones": 5, "lat": "x", "contact_person": {"name": 3}, 7: "seven"}])
    assert fine["records"] == 1 and fine["ignored_fields"] == [{"field": "7", "records": 1}]
    assert "error" not in bs.search(category=["hotel"], city=7)          # odd types are read as text, not raised

    def boom(*args, **kw):
        raise RuntimeError("boom")

    monkeypatch.setattr(business_api, "merge_records", boom)             # an internal failure of any tool
    monkeypatch.setattr(bs._cache, "records", boom)
    for out in (bs.search(category="hotel"), bs.company(name="Hotel Kolkheti"), bs.company(id_code=ID1),
                bs.contacts(name="Hotel Kolkheti", probe_website=False), bs.contacts(company_key="phone:555000001"),
                bs.dedupe_plan([{"name": "a"}])):
        assert out["error_code"] == "internal_error" and "boom" in out["error"] and out["warning"] == WARNING, out
    monkeypatch.setattr(bs, "_select", boom)
    assert bs.health()["error_code"] == "internal_error"
    monkeypatch.setattr(business_api, "NOT_WRAPPED", None)
    assert bs.sources()["error_code"] == "internal_error"


# ── MCP tools ─────────────────────────────────────────────────
def test_mcp_tools_exist_and_forward(monkeypatch):
    try:
        import asyncio

        import mcp_server
    except ModuleNotFoundError as exc:                                   # plain script without the mcp package
        print(f"skip MCP tools: {exc}")
        return
    names = {t.name: t for t in asyncio.run(mcp_server.app.list_tools())}
    tools = ["business_search", "business_company", "business_contacts", "business_sources",
             "business_dedupe_plan", "business_health"]
    assert set(tools) <= set(names)
    for t in tools:
        d = names[t].description
        assert len(d) > 300 and "warning" in d.lower(), t
    for needle in ("partial", "missing_sources", "not proof", "business_contacts", "personal"):
        assert needle in names["business_search"].description, needle
    assert isinstance(mcp_server.business, BusinessSearch)
    assert {"geostat", "companyinfo"} <= set(mcp_server.business.sources()["default_sources"])
    seen = []
    for method in ("search", "company", "contacts", "sources", "dedupe_plan", "health"):
        monkeypatch.setattr(mcp_server.business, method,
                            lambda _m=method, **kw: seen.append((_m, kw)) or {"ok": _m})
    assert mcp_server.business_search(category="hotel", city="batumi", sources=["yell"], limit=5) == {"ok": "search"}
    assert seen[-1] == ("search", {"category": "hotel", "city": "batumi", "query": "", "sources": ["yell"],
                                   "limit": 5, "page": 1, "refresh": False})
    mcp_server.business_company(id_code=ID1, refresh=True)
    assert seen[-1] == ("company", {"id_code": ID1, "name": "", "city": "", "refresh": True, "company_key": ""})
    mcp_server.business_company(company_key="phone:555000001")
    assert seen[-1][1]["company_key"] == "phone:555000001"
    for t in ("business_company", "business_dossier"):
        assert "company_key" in names[t].description and "similar_candidates" in names[t].description, t
    assert "ignored_fields" in names["business_dedupe_plan"].description
    mcp_server.business_contacts(company_key="id:400000001", probe_website=False)
    assert seen[-1] == ("contacts", {"id_code": "", "company_key": "id:400000001", "name": "", "city": "",
                                     "website": "", "probe_website": False, "refresh": False})
    mcp_server.business_sources()
    assert seen[-1] == ("sources", {})
    mcp_server.business_dedupe_plan(records=[{"name": "a"}])
    assert seen[-1] == ("dedupe_plan", {"records": [{"name": "a"}]})
    mcp_server.business_health(sources=["geostat"])
    assert seen[-1] == ("health", {"sources": ["geostat"]})


# ── audit regressions: Geostat paging, ID conflicts, privacy, cache, names, keys, differences ──
def test_geostat_advances_pages_when_first_page_is_sole_proprietors(monkeypatch):
    def row(code, name, form, address="ბათუმი, რუსთაველის ქ. 1"):
        return {"id_code": code, "name": name, "legal_form": form, "size": "მცირე",
                "activity": "55.10.1 სასტუმროები", "legal_address": address, "legal_region": "აჭარა",
                "actual_address": "", "head": "გიორგი მაგალითაძე", "email": "info@example.ge",
                "phone": "555 00 00 01", "web": "kolkheti.example.ge"}

    class PagedGeo(FakeGeostat):
        def __init__(self, rows, per_page):
            super().__init__(rows)
            self.per_page = per_page

        def search(self, **kw):
            self.calls.append(("search", kw))
            if self.behavior == "error":
                return {"error": "ERROR: HTTP Error 503", "warning": {}}
            page, total = kw.get("page", 1), len(self.rows)
            start = (page - 1) * self.per_page
            return {"total": total, "page": page,
                    "last_page": max(1, (total + self.per_page - 1) // self.per_page),
                    "items": copy.deepcopy(self.rows[start:start + self.per_page]),
                    "source_url": "https://br.geostat.ge/"}

    ie1 = row(PN, "გიორგი მაგალითაძე", "ინდივიდუალური მეწარმე")
    ie2 = row(PN2, "ნინო Example", "ინდივიდუალური მეწარმე")
    legal1 = row(ID1, "შპს კოლხეთი", "შეზღუდული პასუხისმგებლობის საზოგადოება")
    legal2 = row(ID2, "შპს სალუსი", "შეზღუდული პასუხისმგებლობის საზოგადოება")
    geo = PagedGeo([ie1, ie2, legal1, legal2], per_page=2)
    out = make(monkeypatch, geostat=geo).search(category="სასტუმრო", city="ბათუმი", sources=["geostat"])
    assert [c[1]["page"] for c in geo.calls if c[0] == "search"] == [1, 2]
    assert {i["id_code"] for i in out["items"]} == {ID1, ID2}
    assert out["source_counts"] == {"geostat": 4} and out["excluded_natural_persons"] == 2
    assert out["partial"] is False and out["has_more"] is False
    src = out["sources_checked"][0]
    assert src["records"] == 2 and src["pages_fetched"] == 2 and src["excluded_natural_persons"] == 2
    assert "incomplete" not in src and "incomplete_sources" not in out
    no_pn(out)

    # five bounded pages of sole proprietors with more pages left: never silently "complete"
    many = [row(f"0100100{i:04d}", f"person {i}", "ინდივიდუალური მეწარმე") for i in range(6)]
    geo2 = PagedGeo(many, per_page=1)
    capped = make(monkeypatch, geostat=geo2).search(category="hotel", city="ბათუმი", sources=["geostat"])
    assert geo2.n("search") == 5 and capped["items"] == [] and capped["has_more"] is True
    assert capped["source_counts"] == {"geostat": 5} and capped["excluded_natural_persons"] == 5
    assert capped["incomplete_sources"] == ["geostat"]
    assert capped["sources_checked"][0]["incomplete"] is True
    assert "sole proprietors" in capped["sources_checked"][0]["note"]
    no_pn(capped)


def test_detail_pages_with_different_id_codes_stay_separate(monkeypatch):
    listing_y = rec("yell", "Hotel Kolkheti", city="ბათუმი", phones=PH1, source_id="y1")
    listing_c = rec("city24", "Hotel Kolkheti", city="ბათუმი", phones=PH2, source_id="c1")
    detail_y = rec("yell", "Hotel Kolkheti", city="ბათუმი", phones=PH1, emails="one@example.ge",
                   id_code=ID1, source_id="y1")
    detail_c = rec("city24", "Hotel Kolkheti", city="ბათუმი", phones=PH2, emails="two@example.ge",
                   id_code=ID2, source_id="c1")
    a = FakeDetail("yell", [listing_y], details={"y1": detail_y}, by_name=True)
    b = FakeDetail("city24", [listing_c], details={"c1": detail_c}, by_name=True)
    out = make(monkeypatch, a, b).company(name="Hotel Kolkheti", city="ბათუმი")
    assert out["found"] is True and out["id_code"] == ID1 and out["company_key"] == f"id:{ID1}"
    assert out["phones"] == ["+995555000001"] and out["emails"] == ["one@example.ge"]
    assert f"id:{ID2}" not in out["identity_keys"] and f"id:{ID1}" not in out["identity_keys"][1:]
    assert [c["id_code"] for c in out["similar_candidates"]] == [ID2]
    conflict = next(c for c in out["conflicts"] if c["id_codes"] == [ID1, ID2])
    assert "DIFFERENT ID codes" in conflict["note"]
    assert {r["source"] for r in out["source_records"]} == {"yell"}
    assert "+995555000002" not in json.dumps(out["source_records"]) + json.dumps(out["phones"])


def test_scrub_hides_grouped_personal_numbers_everywhere(monkeypatch):
    spaced, dashed, dashed2 = "0100 1000 001", "010-010-000-01", "0100-1000-001"
    for s in (spaced, dashed, dashed2, PN):
        assert business_api._scrub(f"პ/ნ {s}") == "პ/ნ [withheld]"
        assert business_api._scrub(f"X {s} tel") == "X [withheld] tel"
    for phone in ("+995555000001", "+995 555 000 001", "555000001", "555 000 001", "995555000001"):
        assert business_api._scrub(phone) == phone
    dirty = hotel(name="Hotel Kolkheti", phones=PH1, source_id="h1",
                  director=f"გიორგი მაგალითაძე {spaced}", description=f"პ/ნ {dashed}")
    a = Fake("yell", [dirty])
    done = make(monkeypatch, a).contacts(name="Hotel Kolkheti", city="ბათუმი", probe_website=False)
    dump = json.dumps(done, ensure_ascii=False)
    assert spaced not in dump and dashed not in dump and "[withheld]" in dump
    directors = [c["value"] for c in done["contacts"] if c["type"] == "director"]
    assert directors == ["გიორგი მაგალითაძე [withheld]"]
    plan = make(monkeypatch).dedupe_plan([dict(dirty, description=f"id {dashed2}"),
                                          {"name": f"Hotel Kolkheti {spaced}", "phones": [PH1],
                                           "director": f"X {dashed}"}])
    assert len(plan["groups"]) == 1 and "[withheld]" in plan["groups"][0]["merged"]["description"]
    pdump = json.dumps(plan, ensure_ascii=False)
    assert spaced not in pdump and dashed2 not in pdump and dashed not in pdump and "[withheld]" in pdump


def test_website_probe_cache_key_includes_the_full_site_path(monkeypatch):
    env(monkeypatch, cache=True)
    site_a, site_b = "https://kolkheti.example.ge/a", "https://kolkheti.example.ge/b"
    pages = {site_a: "<html><body><p>a@example.ge</p></body></html>",
             site_b: "<html><body><p>b@example.ge</p></body></html>"}
    opener = Opener(pages)
    monkeypatch.setattr(business_api, "_safe_opener", lambda allowed_hosts=None: opener)
    monkeypatch.setattr(business_api, "_check_public_url", fake_check)
    bs = BusinessSearch(adapters=[], timeout=5)
    bs.PROBE_PAUSE = 0
    first = bs.contacts(website=site_a)
    second = bs.contacts(website=site_b)
    a = {(c["type"], c["value"]) for c in first["contacts"]}
    b = {(c["type"], c["value"]) for c in second["contacts"]}
    assert ("email", "a@example.ge") in a and ("email", "b@example.ge") not in a
    assert ("email", "b@example.ge") in b and ("email", "a@example.ge") not in b
    assert second["cache"] == {"hits": 0, "misses": 1, "enabled": True}
    assert any(entry["url"] == site_b for entry in opener.log)


def test_resolve_category_dental_phrases_and_table():
    table = {
        "dental clinic": "dental", "Dental Clinic in Batumi": "dental", "dental practice": "dental",
        "dentist": "dental", "სტომატოლოგიური კლინიკა": "dental", "სტომატოლოგია": "dental",
        "стоматологическая клиника": "dental", "стоматология": "dental",
        "clinic": "clinic", "სამედიცინო ცენტრი": "clinic", "hospital": "clinic",
        "hotel": "hotel", "სასტუმრო": "hotel", "რესტორნები ბათუმში": "restaurant",
        "კაფე-ბარი": "cafe_bar", "unknown service": "",
    }
    for text, want in table.items():
        assert resolve_category(text) == want, text


def test_cache_key_hashes_raw_args_and_preserves_source_id_case(monkeypatch):
    state = env(monkeypatch, cache=True)
    a = Fake("yell", [hotel()])
    bs = BusinessSearch(adapters=[a], timeout=5)
    one = bs.search(query=PN, sources=["yell"])
    two = bs.search(query=PN2, sources=["yell"])
    assert one["cache"] == {"hits": 0, "misses": 1, "enabled": True}
    assert two["cache"] == {"hits": 0, "misses": 1, "enabled": True}
    assert a.n() == 2
    raw = (state / "business_cache.db").read_bytes()
    assert PN.encode() not in raw and PN2.encode() not in raw
    d = FakeDetail("yell", [], details={"AbC": {"name": "Hotel Detail", "id_code": ID1, "source_id": "AbC"},
                                        "abc": {"name": "Hotel Detail", "id_code": ID1, "source_id": "abc"}})
    bs2 = BusinessSearch(adapters=[d], timeout=5)
    r1, cached1, _ = bs2._call(d, "company", {"source_id": "AbC"}, False)
    r1b, cached1b, _ = bs2._call(d, "company", {"source_id": "AbC"}, False)
    r2, cached2, _ = bs2._call(d, "company", {"source_id": "abc"}, False)
    assert (r1["source_id"], cached1, cached1b) == ("AbC", False, True)
    assert (r2["source_id"], cached2) == ("abc", False) and d.n("company") == 2


def test_punctuated_legal_forms_are_stripped_before_name_keys():
    forms = ("შპს", "სს", "ი/მ", "ი.მ.", "ი.მ", "ა(ა)იპ", "აიპ", "სსიპ", "LLC", "L.L.C.", "ООО")
    for form in forms:
        assert name_core(f"{form} ივანე მაგალითაძე") == "ივანე მაგალითაძე", form
        assert name_key(f"{form} ივანე მაგალითაძე") == name_key("ივანე მაგალითაძე"), form
    assert name_core("ა(ა)იპ ორგანიზაცია") == "ორგანიზაცია"
    assert name_key("ა(ა)იპ ორგანიზაცია") == name_key("ორგანიზაცია")
    assert name_key("ი/მ ივანე მაგალითაძე") == name_key("შპს ივანე მაგალითაძე") == "ivanemagalitadze"
    m = one([rec("a", "ი/მ ივანე მაგალითაძე", city="ბათუმი"),
             rec("b", "შპს ივანე მაგალითაძე", city="ბათუმი")])
    assert len(m["items"]) == 1 and m["items"][0]["merged_on"] == ["name:ivanemagalitadze|batumi"]


def test_company_key_fallbacks_round_trip_and_ambiguous_candidates(monkeypatch):
    env(monkeypatch, cache=True)
    a = Fake("yell", [record("yell", "u", "Hotel Gamma", source_id="g1")])
    bs = BusinessSearch(adapters=[a], timeout=5)
    item = bs.search(category="hotel", sources=["yell"])["items"][0]
    assert item["company_key"] == "src:yell:g1" and item["identity_keys"] == []
    hit = bs.company(company_key=item["company_key"])
    assert hit["found"] is True and hit["match"] == "company_key" and hit["company_key"] == "src:yell:g1"
    assert hit["name"] == "Hotel Gamma" and hit["sources_count"] == 1
    assert bs.contacts(company_key=item["company_key"], probe_website=False)["found"] is True

    env(monkeypatch, cache=True)
    b = Fake("yell", [record("yell", "u", "Gamma", source_id="")])
    bs2 = BusinessSearch(adapters=[b], timeout=5)
    item2 = bs2.search(category="hotel", sources=["yell"])["items"][0]
    assert item2["company_key"] == "name:gamma|" and item2["identity_keys"] == []
    hit2 = bs2.company(company_key="name:gamma|")
    assert hit2["found"] is True and hit2["name"] == "Gamma" and hit2["company_key"] == "name:gamma|"

    env(monkeypatch, cache=True)
    c = Fake("yell", [record("yell", "u", "Gamma", source_id="a"),
                      record("yell", "u", "Gamma", source_id="b")])
    bs3 = BusinessSearch(adapters=[c], timeout=5)
    amb = bs3.company(name="Gamma")
    assert amb["found"] is False and amb["ambiguous"] is True
    keys = [x["company_key"] for x in amb["candidates"]]
    assert keys == ["src:yell:a", "src:yell:b"]
    resolved = [bs3.company(company_key=k) for k in keys]
    assert all(r["found"] is True and r["match"] == "company_key" for r in resolved)
    assert [r["company_key"] for r in resolved] == keys
    assert bs3.company(company_key="src:yell")["error_code"] == "bad_input"
    assert bs3.company(company_key="src:yell:nope")["error_code"] == "not_found"
    assert "src:<source>:<source_id>" in " ".join(bs3.dedupe_plan()["rules"])
    rules = bs3.dedupe_plan()
    assert [k["kind"] for k in rules["key_kinds"]] == ["id", "phone", "domain", "social", "name"]
    assert {k["kind"] for k in rules["company_key_fallbacks"]} == {"src", "name"}

    env(monkeypatch, cache=True)
    d = Fake("yell", [record("yell", "https://yell.example.ge/a", "Gamma"),
                      record("yell", "https://yell.example.ge/b", "Gamma")])
    bs4 = BusinessSearch(adapters=[d], timeout=5)
    amb4 = bs4.company(name="Gamma")
    assert amb4["ambiguous"] is True
    keys4 = [c["company_key"] for c in amb4["candidates"]]
    assert len(set(keys4)) == 2 and all(k.startswith("src:yell:url:") for k in keys4)
    resolved4 = [bs4.company(company_key=k) for k in keys4]
    assert all(r["found"] is True and r["match"] == "company_key" for r in resolved4)


def test_cross_source_differences_source_records_and_search_conflicts(monkeypatch):
    agreeing = merge_records([rec("a", "Hotel Kolkheti", city="ბათუმი", address="რუსთაველის 1", phones=PH1),
                              rec("b", "Hotel Kolkheti", city="ბათუმი", address="რუსთაველის 1", phones=PH1)])
    assert len(agreeing["items"]) == 1
    assert "source_values" not in agreeing["items"][0] and "differences" not in agreeing["items"][0]
    differing = merge_records([
        rec("yell", "Hotel Kolkheti", city="ბათუმი", address="რუსთაველის 1", phones=PH1, source_id="y1"),
        rec("gobatumi", "Hotel Kolkheti", city="ბათუმი", address="ზღვის ქ. 7", phones=PH1, source_id="g1")])
    it = differing["items"][0]
    assert it["differences"] == ["address"] and set(it["source_values"]) == {"address"}
    entries = it["source_values"]["address"]
    assert {e["source"] for e in entries} == {"yell", "gobatumi"}
    assert {e["value"] for e in entries} == {"რუსთაველის 1", "ზღვის ქ. 7"}
    assert all(e["source_url"] for e in entries)

    y = Fake("yell", [hotel(name="Hotel Kolkheti", address="რუსთაველის 1", phones=PH1, source_id="y1")])
    g = Fake("gobatumi", [hotel("gobatumi", name="Hotel Kolkheti", address="ზღვის ქ. 7", phones=PH1,
                                source_id="g1")])
    out = make(monkeypatch, y, g).search(category="hotel", sources=["yell", "gobatumi"])
    assert out["conflicts"] == []
    search_item = out["items"][0]
    assert search_item["differences"] == ["address"] and len(search_item["source_values"]["address"]) == 2
    assert "source_records" not in search_item

    same_phone_ids = [
        Fake("yell", [rec("yell", "Alpha Kolkheti", id_code=ID1, phones=PH1, source_id="x")]),
        Fake("gobatumi", [rec("gobatumi", "Alpha Kolkheti", id_code=ID2, phones=PH1, source_id="y")])]
    outro = make(monkeypatch, *same_phone_ids).search(category="hotel", sources=["yell", "gobatumi"])
    assert outro["conflicts"] and outro["conflicts"][0]["key"] == "phone:555000001"
    assert outro["conflicts"][0]["id_codes"] == [ID1, ID2]

    by_id = [
        Fake("yell", [hotel(name="Hotel Kolkheti", id_code=ID1, address="რუსთაველის 1", phones=PH1,
                            source_id="y1")], id_lookup=True),
        Fake("gobatumi", [hotel("gobatumi", name="Hotel Kolkheti", id_code=ID1, address="ზღვის ქ. 7",
                                phones=PH1, source_id="g1")], id_lookup=True)]
    comp = make(monkeypatch, *by_id).company(id_code=ID1)
    assert comp["found"] and len(comp["source_records"]) == 2
    assert {r["source"] for r in comp["source_records"]} == {"yell", "gobatumi"}
    for row in comp["source_records"]:
        assert set(row) <= {"source", "source_url", "source_id", "name", "legal_name", "id_code", "city",
                            "address", "phones", "emails", "website", "socials", "categories", "director"}
        assert row["source"] and row["source_url"] and "address" in row and "phones" in row
        assert "description" not in row
    assert comp["differences"] == ["address"] and len(comp["source_values"]["address"]) == 2
    assert "source_records_truncated" not in comp


def test_difference_and_source_record_output_is_bounded(monkeypatch):
    adapters = []
    for i in range(14):
        phones = [f"5550000{n:02d}" for n in range(1, 13)] if i == 0 else PH1
        row = hotel(f"s{i}", name="Hotel Kolkheti", id_code=ID1, address=f"{'x' * 300}{i}",
                    phones=phones, source_id=f"id{i}")
        adapters.append(Fake(f"s{i}", [row], id_lookup=True))
    comp = make(monkeypatch, *adapters).company(id_code=ID1)
    assert comp["found"] and len(comp["source_records"]) == 12 and comp["source_records_truncated"] is True
    assert len(comp["source_values"]["address"]) == 4
    assert all(len(e["value"]) <= 201 for e in comp["source_values"]["address"])
    assert all(len(r.get("phones") or []) <= 8 for r in comp["source_records"])


def test_norm_city_case_forms_and_geostat_actual_address(monkeypatch):
    assert norm_city("ბათუმში") == norm_city("ბათუმის") == norm_city("ბათუმი") == "batumi"
    assert norm_city("თბილისში") == "tbilisi" and norm_city("ქ. თბილისში, რუსთაველის 1") == "tbilisi"
    assert norm_city("ქობულეთში") == "kobuleti" and mentions_city("ბათუმში", "batumi") is True
    r = record("yell", "u", "Hotel Kolkheti", address="ბათუმში, რუსთაველის 1")
    assert r["city_slug"] == "batumi" and r["region"] == "adjara"
    assert "name:kolkheti|batumi" in identity_keys(r)

    row = {"id_code": ID1, "name": "შპს კოლხეთი", "legal_form": "შეზღუდული პასუხისმგებლობის საზოგადოება",
           "size": "მცირე", "activity": "55.10.1 სასტუმროები",
           "legal_address": "საქართველო, ქ. ბათუმი, რუსთაველის ქ. 1",
           "actual_address": "ქობულეთში, აღმაშენებლის 5", "legal_region": "აჭარა",
           "head": "გიორგი მაგალითაძე", "email": "info@example.ge", "phone": "555 00 00 01",
           "web": "kolkheti.example.ge"}
    out = make(monkeypatch, geostat=FakeGeostat(rows=[row])).search(category="hotel", city="Kobuleti",
                                                                     sources=["geostat"])
    item = out["items"][0]
    assert item["city_slug"] == "kobuleti" and "ქობულეთში" in item["address"]


def test_fb_me_is_a_facebook_social_identity():
    assert social_key("https://fb.me/kolkheti") == "fb:kolkheti"
    assert social_key("https://www.facebook.com/kolkheti") == "fb:kolkheti"
    a = rec("a", "Alpha", website="https://fb.me/kolkheti")
    b = rec("b", "Beta", website="https://www.facebook.com/kolkheti")
    assert a["socials"] == ["https://fb.me/kolkheti"] and "social:fb:kolkheti" in identity_keys(a)
    m = merge_records([a, b])
    assert len(m["items"]) == 1 and m["items"][0]["merged_on"] == ["social:fb:kolkheti"]
    assert ("social", "https://fb.me/kolkheti") in {(c["type"], c["value"])
                                                    for c in extract_contacts('<a href="https://fb.me/kolkheti">fb</a>', SITE)}


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _harness import run
    run(globals())
