"""Offline tests for sanctions_api.py (cached screening across sanctions + MDB debarment lists).

All source payloads are synthetic fixtures under tests/fixtures/sanctions/; no network is used.
The HTTP transport is replaced at sanctions_api._urlopen with a routed fake, so caching,
conditional refresh, error mapping, pagination and partial failures are exercised end to end.

Run:  uv run python tests/test_sanctions.py
      uvx pytest -q tests/test_sanctions.py
"""

import copy
import io
import json
import os
import socket
import sys
import tempfile
import urllib.error
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sanctions_api as sa  # noqa: E402
from sanctions_api import (SanctionsAPI, WARNING, LayoutError, parse_ofac_sdn,  # noqa: E402
                           parse_uk_sanctions, parse_eu_sanctions, parse_un_consolidated,
                           parse_wb_debarment, parse_ebrd_ineligible, parse_idb_sanctions)

FX = Path(__file__).resolve().parent / "fixtures" / "sanctions"


def fxb(name: str) -> bytes:
    return (FX / name).read_bytes()


def fx(name: str) -> str:
    return (FX / name).read_text(encoding="utf-8")


# ── fake HTTP transport ───────────────────────────────────────
class FakeResp:
    def __init__(self, body=b"", status=200, headers=None, url=""):
        self._body = body or b""
        self._pos = 0
        self.status = status
        self.headers = dict(headers or {})
        self._url = url

    def read(self, n=-1):
        if self.status == 304:
            return b""
        if n is None or n < 0:
            chunk = self._body[self._pos:]
            self._pos = len(self._body)
        else:
            chunk = self._body[self._pos:self._pos + n]
            self._pos += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _idb_datastore_handler(req, timeout):
    u = urllib.parse.urlsplit(req.full_url)
    q = urllib.parse.parse_qs(u.query)
    limit = int(q.get("limit", ["1000"])[0])
    offset = int(q.get("offset", ["0"])[0])
    data = json.loads(fxb("idb_datastore.json"))
    result = data["result"]
    page = result["records"][offset:offset + limit]
    body = json.dumps({"success": True, "result": {
        "total": result["total"], "fields": result["fields"], "records": page}}).encode("utf-8")
    return FakeResp(body, 200, {"Content-Type": "application/json"}, req.full_url)


class FakeServer:
    """Routes requests by predicate; records every request; raises on unexpected traffic."""

    def __init__(self):
        self.rules = []
        self.requests = []

    def add_handler(self, pred, fn, front=False):
        if front:
            self.rules.insert(0, (pred, fn))
        else:
            self.rules.append((pred, fn))

    def add(self, pred, body=b"", status=200, headers=None, exc=None, front=False):
        def fn(req, timeout):
            if exc is not None:
                if isinstance(exc, BaseException):
                    raise exc
                raise exc(req)
            b = body(req, timeout) if callable(body) else body
            if status >= 400:
                # Mirror urllib's HTTPErrorProcessor: >=400 raises HTTPError unless handled.
                raise urllib.error.HTTPError(req.full_url, status, f"HTTP {status}",
                                             dict(headers or {}), io.BytesIO(b or b""))
            return FakeResp(b, status, headers, req.full_url)
        self.add_handler(pred, fn, front=front)

    def handler(self, req, timeout):
        self.requests.append({
            "url": req.full_url,
            "method": req.get_method(),
            "headers": {k.lower(): v for k, v in req.header_items()},
            "data": req.data,
        })
        for pred, fn in self.rules:
            if pred(req):
                return fn(req, timeout)
        raise AssertionError(f"unexpected request {req.get_method()} {req.full_url}")


def _contains(text):
    return lambda req: text in req.full_url


def default_server() -> FakeServer:
    s = FakeServer()
    s.add(_contains("SDN.XML"), fxb("ofac_sdn.xml"), headers={
        "ETag": '"sdn-fixture-1"', "Last-Modified": "Fri, 18 Dec 2026 16:32:28 GMT",
        "Content-Type": "text/xml"})
    s.add(_contains("UK-Sanctions-List.csv"), fxb("uk_sanctions.csv"), headers={
        "ETag": '"uk-fixture-1"', "Last-Modified": "Thu, 17 Dec 2026 14:15:05 GMT",
        "Content-Type": "text/csv"})
    s.add(_contains("csvFullSanctionsList"), fxb("eu_sanctions.csv"), headers={
        "ETag": '"eu-fixture-1"', "Last-Modified": "Wed, 16 Dec 2026 17:36:34 GMT",
        "Content-Type": "text/plain"})
    s.add(_contains("consolidated.xml"), fxb("un_consolidated.xml"), headers={
        "ETag": '"un-fixture-1"', "Last-Modified": "Sun, 20 Dec 2026 00:02:00 GMT",
        "Content-Type": "application/xml"})
    s.add(_contains("SANCTIONED_FIRM"), fxb("wb_debarment.json"),
          headers={"Content-Type": "application/json"})
    s.add(_contains("csvdownloader"), fxb("ebrd_ineligible.csv"), headers={
        "Last-Modified": "Mon, 14 Dec 2026 09:44:00 GMT", "Content-Type": "text/csv"})
    s.add(_contains("package_show"), fxb("idb_package.json"),
          headers={"Content-Type": "application/json"})
    s.add_handler(_contains("datastore_search"), _idb_datastore_handler)
    return s


def new_api(monkeypatch, server=None, cache_dir=None, rate_limit=0):
    cd = cache_dir or tempfile.mkdtemp(prefix="sanctions-test-")
    if server is None:
        server = default_server()
    api = SanctionsAPI(rate_limit=rate_limit, cache_dir=cd)
    monkeypatch.setattr(sa, "_urlopen", server.handler)
    return api, server, cd


def seed(monkeypatch, keys=None, cache_dir=None):
    api, server, cd = new_api(monkeypatch, cache_dir=cache_dir)
    r = api.refresh(keys)
    assert r.get("ok"), r
    return api, server, cd


# ── helpers ───────────────────────────────────────────────────
def all_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from all_strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from all_strings(v)


def assert_no_11(obj):
    for s in all_strings(obj):
        for digits in sa._run_digits(s):
            assert len(digits) != 11, f"11-digit run leaked in {s!r}"
        assert "09999999999" not in s
        assert "099 999 999 99" not in s
        assert "099-999-999-99" not in s


def by_id(records):
    return {r["record_id"]: r for r in records}


def hit_keys(res):
    return [(h["list"], h["record_id"]) for h in res["items"]]


def read_meta(cache_dir, key):
    return json.loads((Path(cache_dir) / f"{key}.meta.json").read_text(encoding="utf-8"))


def write_meta(cache_dir, key, meta):
    (Path(cache_dir) / f"{key}.meta.json").write_text(json.dumps(meta), encoding="utf-8")


def http_error(code, msg="err", url="https://example.invalid/"):
    return urllib.error.HTTPError(url, code, msg, {}, io.BytesIO(b""))


# ── parser tests ──────────────────────────────────────────────
def test_parse_ofac_sdn_fixture():
    records, info = parse_ofac_sdn(FX / "ofac_sdn.xml")
    assert info["source_date"] == "2026-12-18"
    assert info["declared_count"] == 3
    assert info["rows"] == 3 and info["records"] == 3
    recs = by_id(records)
    assert set(recs) == {"900001", "900002", "900003"}
    bank = recs["900001"]
    assert bank["category"] == "sanctions" and bank["entity_type"] == "entity"
    assert bank["name"] == "EXAMPLE BANK GEORGIA JSC"
    assert bank["aliases"] == ["EXBANK GEORGIA"]
    assert bank["programmes"] == ["UKRAINE-EO13662", "RUSSIA-EO14024"]
    assert bank["ids"] == ["900000101"]
    assert "1 Example Avenue" in bank["addresses"][0] and "Georgia" in bank["addresses"][0]
    person = recs["900002"]
    assert person["entity_type"] == "individual"
    assert person["name"] == "Vakhtang TESTPERSON"
    assert person["nationalities"] == ["Georgia"]
    assert person["countries"] == ["Georgia"]
    assert person["dob"] == ["1974-12-24"]
    assert person["places_of_birth"] == ["Tbilisi, Georgia"]
    # individual address reduced to city/country (no home street)
    assert person["addresses"] == ["Tbilisi, Georgia"]
    assert "Home Street" not in json.dumps(person["addresses"])
    assert recs["900003"]["entity_type"] == "vessel"
    assert "SYNTHETIC CARRIER" == recs["900003"]["name"]


def test_parse_ofac_layout_changed():
    p = Path(tempfile.mkdtemp()) / "bad.xml"
    p.write_text("<wrong/>", encoding="utf-8")
    try:
        parse_ofac_sdn(p)
    except LayoutError:
        pass
    else:
        raise AssertionError("expected LayoutError for wrong root")
    p.write_text('<sdnList xmlns="urn:x"><sdnEntry><uid>1</uid><lastName>X</lastName></sdnEntry></sdnList>',
                 encoding="utf-8")
    try:
        parse_ofac_sdn(p)
    except LayoutError as e:
        assert "Publish_Date" in str(e)
    else:
        raise AssertionError("expected LayoutError for missing publish info")


def test_parse_uk_fixture_grouping_aliases_ids_privacy():
    records, info = parse_uk_sanctions(FX / "uk_sanctions.csv")
    assert info["source_date"] == "2026-12-17"
    assert info["report_date"] == "17-Dec-2026"
    assert info["rows"] == 7 and info["records"] == 4
    recs = by_id(records)
    assert set(recs) == {"TST0001", "TST0002", "TST0003", "TST0004"}
    entity = recs["TST0001"]
    assert entity["entity_type"] == "entity"
    assert entity["name"] == "EXAMPLE HOLDINGS LTD"
    assert entity["aliases"] == ["EXAMPLE HOLDINGS", "EXAMPLE HOLDINGS LLC", "სინთეტიკური ჰოლდინგები"]
    assert entity["programmes"] == ["The Russia (Sanctions) (EU Exit) Regulations 2019"]
    assert entity["measures"] == ["Asset freeze", "Trust Services Sanctions"]
    assert entity["reference"] == "8801"
    assert entity["listed_on"] == "2026-05-26"
    assert entity["ids"] == ["90000201", "900000202"]       # 8-digit MyGov + 9-digit legal code
    assert entity["_ids8"] == ("90000201",) and entity["_ids9"] == ("900000202",)
    assert any("1 Example Street" in a for a in entity["addresses"])
    assert any("2 Other Street" in a for a in entity["addresses"])
    assert entity["related_entities"] == ["Example Subsidiary LLC", "Example Parent JSC"]
    assert "EXAMPLE HOLDINGS LTD" in entity["reason"]
    # Individual: given + family name, DOB, national ID texts, city/country-only address
    person = recs["TST0002"]
    assert person["entity_type"] == "individual"
    assert person["name"] == "Vakhtang TESTPERSON"
    assert "Vako" in person["aliases"] and "ვახტანგ ტესტპერსონი" in person["aliases"]
    assert person["dob"] == ["1974-12-24"]
    assert person["nationalities"] == ["Georgia"]
    assert person["countries"] == ["Georgia"]
    assert person["addresses"] == ["Georgia"]
    assert "Home Street" not in json.dumps(person["addresses"], ensure_ascii=False)
    assert person["positions"] == ["Test Official"]
    assert person["places_of_birth"] == ["Tbilisi, Georgia"]
    assert person["listed_on"] == "2024-12-19"
    assert "09999999999" in person["ids"]
    assert "Georgian National ID Number - 099 999 999 99" in person["ids"]
    assert "P0000000" in person["ids"]
    assert person["_ids11"] == ("09999999999",)
    # UK partial DOB dd/mm/YYYY -> YYYY
    assert recs["TST0003"]["dob"] == ["1967"]
    assert recs["TST0004"]["name"] == "MÜLLER EXAMPLE LLC"
    # output scrub keeps 9-digit codes and removes 11-digit personal numbers
    cleaned = by_id(sa._scrub_obj(records))
    assert_no_11(cleaned)
    assert "900000202" in json.dumps(cleaned["TST0001"]["ids"])


def test_parse_uk_layout_changed():
    tmp = Path(tempfile.mkdtemp())
    p = tmp / "a.csv"
    p.write_text("not a report date\n", encoding="utf-8")
    try:
        parse_uk_sanctions(p)
    except LayoutError as e:
        assert "Report Date" in str(e)
    else:
        raise AssertionError("bad UK report line accepted")
    p.write_text("Report Date: 17-Dec-2026\nUnique ID,Name type\nTST1,Primary Name\n", encoding="utf-8")
    try:
        parse_uk_sanctions(p)
    except LayoutError as e:
        assert "missing columns" in str(e)
    else:
        raise AssertionError("UK header subset accepted")


def test_parse_eu_fixture_bom_grouping():
    raw = (FX / "eu_sanctions.csv").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    records, info = parse_eu_sanctions(FX / "eu_sanctions.csv")
    assert info["source_date"] == "2026-12-16"
    assert info["rows"] == 8 and info["records"] == 3
    recs = by_id(records)
    assert set(recs) == {"910001", "910002", "910003"}
    bank = recs["910001"]
    assert bank["entity_type"] == "entity"
    assert bank["name"] == "Test Bank Georgia LLC"
    assert bank["aliases"] == ["Test Bank Georgia", "ტესტ ბანკი"]
    assert bank["programmes"] == ["UKR"]
    assert bank["reference"] == "EU.9001.25"
    assert bank["listed_on"] == "2023-06-23"
    assert bank["publication_url"] == "https://example.invalid/eu/9001"
    assert bank["countries"] == ["GEORGIA"]
    assert any("1 Example Avenue" in a for a in bank["addresses"])
    assert "900000301" in bank["ids"]
    assert "Synthetic entity remark" in bank["reason"] and "Designation details fixture" in bank["reason"]
    person = recs["910002"]
    assert person["entity_type"] == "individual"
    assert person["name"] == "Tarkhan Testovich Fixture"
    assert person["aliases"] == ["Tarkhan Fixture"]
    assert person["dob"] == ["1986-01-11"]
    assert "GEORGIA" in person["countries"]
    assert person["nationalities"] == ["GEORGIA"]
    assert person["addresses"] == ["Tbilisi, GEORGIA"]
    assert "2 Example Lane" not in json.dumps(person["addresses"])
    assert any("09999999999" in i for i in person["ids"])
    assert any("09 AB12345" in i for i in person["ids"])
    assert person["_ids11"] == ("09999999999",)
    cyr = recs["910003"]
    assert cyr["name"] == "Дмитрий ФИКСТУР"
    assert "Dmitry Fixture" in cyr["aliases"]
    assert cyr["dob"] == ["1970"]
    cleaned = by_id(sa._scrub_obj(records))
    assert_no_11(cleaned)
    assert "900000350" in json.dumps(cleaned["910003"]["ids"])


def test_parse_eu_layout_changed():
    p = Path(tempfile.mkdtemp()) / "bad.csv"
    p.write_text("fileGenerationDate;Other;Columns\n16/12/2026;x;y\n", encoding="utf-8")
    try:
        parse_eu_sanctions(p)
    except LayoutError as e:
        assert "Entity_LogicalId" in str(e)
    else:
        raise AssertionError("bad EU header accepted")


def test_parse_un_fixture():
    records, info = parse_un_consolidated(FX / "un_consolidated.xml")
    assert info["source_date"] == "2026-12-20"
    assert info["rows"] == 2 and info["records"] == 2
    recs = by_id(records)
    assert set(recs) == {"QDi.900", "QDe.900"}
    person = recs["QDi.900"]
    assert person["entity_type"] == "individual"
    assert person["name"] == "TARKHAN TAYUMURAZOVICH FIXTURE"
    assert person["aliases"] == ["OMAR FIXTURE"]
    assert person["programmes"] == ["Al-Qaida"]
    assert person["nationalities"] == ["Georgia"]
    assert person["countries"] == ["Georgia"]
    assert person["dob"] == ["1986"]
    assert person["places_of_birth"] == ["Tbilisi, Georgia"]
    assert person["addresses"] == ["Tbilisi, Georgia"]
    assert person["listed_on"] == "2014-09-24"
    assert person["reference"] == "9000101"
    assert person["ids"] == ["09999999999"]
    entity = recs["QDe.900"]
    assert entity["entity_type"] == "entity"
    assert entity["aliases"] == ["EXAMPLE ENTITY ALIAS"]
    assert any("1 Example Street" in a for a in entity["addresses"])
    assert entity["reference"] == "9000102"
    cleaned = by_id(sa._scrub_obj(records))
    assert_no_11(cleaned)
    assert "[redacted]" in cleaned["QDi.900"]["ids"][0]


def test_parse_un_layout_changed():
    p = Path(tempfile.mkdtemp()) / "bad.xml"
    p.write_text("<wrong/>", encoding="utf-8")
    try:
        parse_un_consolidated(p)
    except LayoutError:
        pass
    else:
        raise AssertionError("wrong UN root accepted")
    p.write_text('<CONSOLIDATED_LIST dateGenerated="2026-12-20T00:00:00Z"></CONSOLIDATED_LIST>', encoding="utf-8")
    try:
        parse_un_consolidated(p)
    except LayoutError as e:
        assert "no INDIVIDUAL/ENTITY" in str(e)
    else:
        raise AssertionError("empty UN list accepted")


def test_parse_wb_debarment_dedupe_active_indefinite_privacy():
    records, info = parse_wb_debarment(FX / "wb_debarment.json", today="2026-12-21")
    assert info["source_date"] == "2026-12-21"
    assert info["rows"] == 6 and info["records"] == 5
    recs = by_id(records)
    assert set(recs) == {"500001", "500002", "500003", "500004", "500005"}
    active = recs["500001"]   # rows 500001 + 500009 merged
    assert active["entity_type"] == "entity"
    assert active["name"] == "EXAMPLE CONTRACTOR LTD."
    assert active["from"] == "2020-02-06" and active["to"] == ""
    assert active["active"] is True and active["indefinite"] is True
    assert active["countries"] == ["Georgia"]
    assert active["ids"] == ["900000402"]
    assert any("1 EXAMPLE STREET" in a and "TBILISI" in a for a in active["addresses"])
    assert any("2 SECOND AVENUE" in a and "BATUMI" in a for a in active["addresses"])
    assert active["programmes"] == ["Fraudulent Practice"]
    assert "Fraudulent Practice" in active["reason"] and "[footnote *500]" in active["reason"]
    assert active["listed_on"] == "2020-02-06"
    expired = recs["500002"]
    assert expired["from"] == "2010-01-01" and expired["to"] == "2012-12-31"
    assert expired["active"] is False and expired["indefinite"] is False
    assert recs["500003"]["active"] is False
    person = recs["500004"]
    assert person["entity_type"] == "individual"
    assert person["active"] is True and person["indefinite"] is True
    assert person["countries"] == ["Georgia"]
    assert person["addresses"] == ["TBILISI, Georgia"]   # no home street
    assert "Home Street" not in json.dumps(person["addresses"])
    assert "Cross Debarment: ADB" in person["reason"] and "[footnote *600]" in person["reason"]
    # active calc relative to supplied UTC date: 2011-06-01 -> 500002 active
    early, _ = parse_wb_debarment(FX / "wb_debarment.json", today="2011-06-01")
    assert by_id(early)["500002"]["active"] is True
    assert by_id(early)["500001"]["active"] is False   # starts 2020


def test_parse_wb_layout_changed():
    p = Path(tempfile.mkdtemp()) / "bad.json"
    p.write_text('{"response": {}}', encoding="utf-8")
    try:
        parse_wb_debarment(p)
    except LayoutError as e:
        assert "ZPROCSUPP" in str(e)
    else:
        raise AssertionError("WB missing ZPROCSUPP accepted")
    p.write_text('{"response": {"ZPROCSUPP": [{"SUPP_ID": 1}]}}', encoding="utf-8")
    try:
        parse_wb_debarment(p)
    except LayoutError as e:
        assert "missing fields" in str(e)
    else:
        raise AssertionError("WB row with missing columns accepted")


def test_parse_ebrd_fixture_dates_dedupe_alias_privacy():
    records, info = parse_ebrd_ineligible(FX / "ebrd_ineligible.csv", today="2026-12-21",
                                         source_date="2026-12-14")
    assert info["source_date"] == "2026-12-14"
    assert info["rows"] == 6 and info["records"] == 5
    by_name = {}
    for r in records:
        by_name.setdefault(r["name"], []).append(r)
    contractor = by_name["Example Contractor Ltd."]
    assert len(contractor) == 1                             # duplicate rows merged
    c = contractor[0]
    assert c["record_id"].startswith("ebrd-")
    assert c["from"] == "2023-01-01" and c["to"] == "2999-12-31"
    assert c["active"] is True and c["indefinite"] is False
    assert c["programmes"] == ["Cross-debarment from World Bank Group"]
    assert c["reason"] == "Fraudulent Practice"
    assert c["nationalities"] == ["Georgia"]
    assert any("1 Example Street" in a for a in c["addresses"])
    assert any("P.O. Box 5" in a for a in c["addresses"])
    dagi = by_name["LTD Dagi"][0]
    assert dagi["aliases"] == ["Dagi LLC"]
    assert dagi["to"] == "" and dagi["indefinite"] is True and dagi["active"] is True
    assert dagi["programmes"] == ["Cross-debarment from World Bank Group"]
    expired = by_name["Expired Example Inc."][0]
    assert expired["from"] == "2000-01-01" and expired["to"] == "2001-01-01"
    assert expired["active"] is False
    person = by_name["Example Person"][0]
    assert person["entity_type"] == "individual"
    assert person["addresses"] == []                       # individual address omitted
    assert person["indefinite"] is False and person["active"] is True
    special = by_name["Named Special Example"][0]
    assert "Named Special Co" in special["aliases"]
    # date-relative active
    old, _ = parse_ebrd_ineligible(FX / "ebrd_ineligible.csv", today="2000-06-01")
    assert [r for r in old if r["name"] == "Expired Example Inc."][0]["active"] is True


def test_parse_ebrd_layout_changed():
    p = Path(tempfile.mkdtemp()) / "bad.csv"
    p.write_text("Name Of Entity,Notice type\nX,Firm\n", encoding="utf-8")
    try:
        parse_ebrd_ineligible(p)
    except LayoutError as e:
        assert "missing columns" in str(e)
    else:
        raise AssertionError("bad EBRD header accepted")


def test_parse_idb_fixture_dedupe_ongoing_countries():
    pkg = json.loads(fx("idb_package.json"))
    ds = json.loads(fx("idb_datastore.json"))
    combined = Path(tempfile.mkdtemp()) / "idb.json"
    combined.write_text(json.dumps({"package": pkg["result"], "records": ds["result"]["records"],
                                    "total": ds["result"]["total"]}), encoding="utf-8")
    records, info = parse_idb_sanctions(combined, today="2026-12-21")
    assert info["source_date"] == "2026-12-21"
    assert info["rows"] == 6 and info["records"] == 5
    assert info["license"] == "Creative Commons Attribution 4.0 International"
    recs = by_id(records)
    assert set(recs) == {"600001", "600002", "600004", "600005", "600006"}
    ex = recs["600001"]
    assert ex["name"] == "Example Contractor Ltd."        # trailing " (" cleaned
    assert ex["aliases"] == ["Example Contractor"]
    assert ex["entity_type"] == "entity"
    assert ex["from"] == "2023-01-01" and ex["to"] == ""
    assert ex["active"] is True and ex["indefinite"] is True
    assert ex["programmes"] == ["WBG cross debarment"]
    assert ex["reason"] == "Fraud"
    assert ex["nationalities"] == ["Georgia"] and ex["countries"] == ["Georgia"]
    dagi = recs["600002"]
    assert dagi["name"] == "LTD Dagi" and dagi["aliases"] == ["Dagi LLC"]
    assert dagi["active"] is True and dagi["indefinite"] is True
    expired = recs["600004"]
    assert expired["to"] == "2001-01-01" and expired["active"] is False
    foreign = recs["600005"]
    assert foreign["nationalities"] == ["Turkey"]
    assert set(foreign["countries"]) == {"Belarus", "Georgia", "Ukraine"}
    assert foreign["from"] == "2024-01-01" and foreign["to"] == "2031-12-31"
    assert foreign["active"] is True
    person = recs["600006"]
    assert person["entity_type"] == "individual" and person["active"] is True


def test_parse_idb_layout_changed():
    p = Path(tempfile.mkdtemp()) / "bad.json"
    p.write_text('{"result": {"total": 0}}', encoding="utf-8")
    try:
        parse_idb_sanctions(p)
    except LayoutError:
        pass
    else:
        raise AssertionError("IDB missing records accepted")


# ── refresh / cache / list_status ────────────────────────────
def test_refresh_all_fixture_lists_status_and_request_shape(monkeypatch):
    api, server, cd = new_api(monkeypatch)
    r = api.refresh()
    assert r["ok"] is True and r["failed"] == []
    assert r["source_dates"] == {
        "ofac_sdn": "2026-12-18", "uk_sanctions": "2026-12-17",
        "eu_sanctions": "2026-12-16", "un_consolidated": "2026-12-20",
        "wb_debarment": "2026-12-21", "ebrd_ineligible": "2026-12-14",
        "idb_sanctions": "2026-12-21",
    }
    by_list = {s["list"]: s for s in r["lists"]}
    assert all(s["status"] == "refreshed" for s in r["lists"])
    assert by_list["ofac_sdn"]["records"] == 3 and by_list["ofac_sdn"]["rows"] == 3
    assert by_list["uk_sanctions"]["records"] == 4 and by_list["uk_sanctions"]["rows"] == 7
    assert by_list["eu_sanctions"]["records"] == 3 and by_list["eu_sanctions"]["rows"] == 8
    assert by_list["un_consolidated"]["records"] == 2
    assert by_list["wb_debarment"]["records"] == 5 and by_list["wb_debarment"]["rows"] == 6
    assert by_list["ebrd_ineligible"]["records"] == 5 and by_list["ebrd_ineligible"]["rows"] == 6
    assert by_list["idb_sanctions"]["records"] == 5 and by_list["idb_sanctions"]["rows"] == 6
    # request shape: honest UA, WB apikey header, EBRD POST with eventSort, IDB 2 requests
    assert api.UA.startswith("OrdoMCP/0.5")
    assert getattr(SanctionsAPI, "UA", "").startswith("OrdoMCP/0.5")
    wb_reqs = [q for q in server.requests if "SANCTIONED_FIRM" in q["url"]]
    assert len(wb_reqs) == 1 and wb_reqs[0]["headers"].get("apikey") == sa.WB_API_KEY
    ebrd = [q for q in server.requests if "csvdownloader" in q["url"]]
    assert len(ebrd) == 1 and ebrd[0]["method"] == "POST"
    assert b"eventSort=" in ebrd[0]["data"] and b"responseType=csv" in ebrd[0]["data"]
    idb = [q for q in server.requests if "idb" in q["url"] or "iadb.org" in q["url"]]
    assert len(idb) == 2
    assert len(server.requests) == 8
    # metadata JSON, checksum, ETag / Last-Modified
    meta = read_meta(cd, "uk_sanctions")
    assert meta["source_date"] == "2026-12-17" and meta["records"] == 4 and meta["rows"] == 7
    assert meta["etag"] == '"uk-fixture-1"' and meta["last_modified"].startswith("Thu, 17 Dec 2026")
    assert len(meta["sha256"]) == 64 and meta["size"] == (FX / "uk_sanctions.csv").stat().st_size
    for key, d in sa.LIST_DEFS.items():
        assert os.path.exists(Path(cd) / d["file"])
        m = read_meta(cd, key)
        assert m["list"] == key and m["url"] == d["url"] and m["downloaded_at"] and m["checked_at"]
        assert m["license"] == d["license"]
    # list_status is metadata only: no network
    before = len(server.requests)
    st = api.list_status()
    assert len(server.requests) == before
    assert st["total"] == 7 and st["cached"] == 7 and st["missing"] == [] and st["stale"] == []
    assert st["ttl_seconds"] == 86400 and st["cache_dir"] == cd
    by = {e["list"]: e for e in st["lists"]}
    assert by["ofac_sdn"]["url"] == sa.LIST_DEFS["ofac_sdn"]["url"]
    assert by["ofac_sdn"]["records"] == 3 and by["ofac_sdn"]["integrity"] == "ok"
    assert by["ofac_sdn"]["stale"] is False and by["ofac_sdn"]["ttl_seconds"] == 86400
    assert by["uk_sanctions"]["source_date"] == "2026-12-17"
    assert by["ebrd_ineligible"]["license"].startswith("EBRD public listing")
    assert_no_11(st)


def test_no_download_or_cache_write_at_constructor_and_status(monkeypatch):
    cd = Path(tempfile.mkdtemp()) / "not-created-yet"
    server = FakeServer()       # any request raises AssertionError
    api = SanctionsAPI(rate_limit=0, cache_dir=str(cd))
    monkeypatch.setattr(sa, "_urlopen", server.handler)
    assert not cd.exists()
    st = api.list_status()
    assert not cd.exists() and server.requests == []
    assert st["cached"] == 0 and st["total"] == 7
    assert set(st["missing"]) == set(sa.LIST_KEYS)
    assert all(e["cached"] is False and e["integrity"] == "missing_meta" for e in st["lists"])
    # validation errors never touch the network
    assert api.screen(lists=["bogus"])["error_code"] == "bad_input"
    assert api.refresh([])["error_code"] == "bad_input"
    assert api.refresh(["bogus"])["error_code"] == "bad_input"
    assert server.requests == [] and not cd.exists()


# ── screening ─────────────────────────────────────────────────
def test_screen_name_matching_aliases_case_diacritics_and_georgian(monkeypatch):
    api, server, cd = seed(monkeypatch)
    res = api.screen(name="vakhtang testperson")
    assert "error" not in res and res["warning"] == WARNING
    assert res["lists_failed"] == [] and len(res["lists_checked"]) == 7
    keys = hit_keys(res)
    assert ("ofac_sdn", "900002") in keys and ("uk_sanctions", "TST0002") in keys
    assert all(h["match"] == "name_only" and h["category"] == "sanctions" for h in res["items"])
    assert res["truncated"] is False and res["total"] == len(res["items"]) >= 2
    # case-insensitive / first+last name arguments
    res2 = api.screen(first_name="VAKHTANG", last_name="testperson")
    assert any(h["record_id"] == "TST0002" for h in res2["items"])
    # diacritics folded (MÜLLER matched by Muller)
    res3 = api.screen(name="Muller Example")
    assert [h["record_id"] for h in res3["items"]] == ["TST0004"]
    # alias match (EXBANK GEORGIA / OMAR FIXTURE)
    assert "900001" in [h["record_id"] for h in api.screen(name="ExBank Georgia")["items"]]
    assert "QDi.900" in [h["record_id"] for h in api.screen(name="Omar Fixture")["items"]]
    # Georgian-script query matches the Georgian non-latin alias in the UK list
    res4 = api.screen(name="ვახტანგ ტესტპერსონი")
    assert [h["record_id"] for h in res4["items"]] == ["TST0002"]
    # token order independence / aliases in EU
    res5 = api.screen(name="Georgia Bank Test")
    assert "910001" in [h["record_id"] for h in res5["items"]]
    # no network for fresh cache: server only got the 8 seed requests
    assert len(server.requests) == 8


def test_screen_id_code_8_9_11_confirmed_and_scrub(monkeypatch):
    api, server, cd = seed(monkeypatch)
    # 8-digit MyGov code (UK) and 9-digit legal code (UK)
    r8 = api.screen(id_code="90000201")
    assert [h["record_id"] for h in r8["items"]] == ["TST0001"]
    assert r8["items"][0]["match"] == "id_confirmed"
    assert "90000201" in r8["items"][0]["ids"] and "900000202" in r8["items"][0]["ids"]
    r9 = api.screen(id_code="900 000 202")
    assert [h["record_id"] for h in r9["items"]] == ["TST0001"]
    assert r9["items"][0]["match"] == "id_confirmed"
    # 9-digit EU identification number
    reu = api.screen(id_code="900000301")
    assert [h["record_id"] for h in reu["items"]] == ["910001"]
    assert reu["items"][0]["match"] == "id_confirmed"
    # 9-digit WB REGISTER_ID (both active + expired rows share it)
    rwb = api.screen(id_code="900000402", lists=["wb_debarment"])
    assert {h["record_id"] for h in rwb["items"]} == {"500001", "500002"}
    assert all(h["match"] == "id_confirmed" for h in rwb["items"])
    # 11-digit synthetic personal number matches OFAC/UK/EU/UN in memory, never output
    r11 = api.screen(id_code="099 999 999 99")
    assert {h["list"] for h in r11["items"]} == {"ofac_sdn", "uk_sanctions", "eu_sanctions",
                                                 "un_consolidated"}
    assert all(h["match"] == "id_confirmed" for h in r11["items"])
    assert_no_11(r11)
    blob = json.dumps(r11, ensure_ascii=False)
    assert "[redacted]" in blob
    # raw (unspaced) input also accepted, still not echoed
    r11b = api.screen(id_code="09999999999")
    assert r11b["total"] == r11["total"]
    assert_no_11(r11b)
    # invalid id_code: structured error, never echoes the input
    bad = api.screen(id_code="1234567")
    assert bad["error_code"] == "bad_input" and "1234567" not in json.dumps(bad)
    assert len(server.requests) == 8


def test_screen_limit_truncation_sorting_and_cross_debarment(monkeypatch):
    api, server, cd = seed(monkeypatch)
    full = api.screen(name="Example Contractor Ltd.")
    assert full["total"] >= 4 and full["truncated"] is False
    assert all(h["category"] == "debarment" for h in full["items"])
    active_contractor = [h for h in full["items"] if h["list"] == "wb_debarment" and h["active"]]
    assert len(active_contractor) == 1 and active_contractor[0]["record_id"] == "500001"
    assert active_contractor[0]["cross_debarred"] is True
    assert active_contractor[0]["cross_lists"] == ["wb_debarment", "ebrd_ineligible", "idb_sanctions"]
    assert any("Cross-debarment" in n for n in full["notes"])
    # limit / truncated
    one = api.screen(name="Example Contractor Ltd.", limit=1)
    assert one["total"] == full["total"] and one["truncated"] is True
    assert len(one["items"]) == 1 and one["limit"] == 1
    # sanctions sort before debarment: search "Example" hits both categories
    mixed = api.screen(name="Example", limit=200)
    cats = [h["category"] for h in mixed["items"]]
    assert "sanctions" in cats and "debarment" in cats
    assert cats == sorted(cats, key=lambda c: 0 if c == "sanctions" else 1)
    # id_confirmed sorts before name_only within sanctions
    mixed_id = api.screen(name="Example", id_code="900000301", limit=200)
    san = [h for h in mixed_id["items"] if h["category"] == "sanctions"]
    assert san and san[0]["match"] == "id_confirmed"
    assert [h["match"] for h in san] == sorted(
        [h["match"] for h in san], key=lambda m: 0 if m == "id_confirmed" else 1)
    # debarment active before inactive, newest from date first
    deb = [h for h in full["items"] if h["category"] == "debarment"]
    active_flags = [bool(h["active"]) for h in deb]
    assert active_flags == sorted(active_flags, reverse=True)
    assert len(server.requests) == 8


def test_screen_nationality_and_birth_date_filters(monkeypatch):
    api, server, cd = seed(monkeypatch)
    geo = api.screen(nationality="Georgia", limit=200)
    assert geo["total"] > 5 and geo["lists_failed"] == []
    cats = [h["category"] for h in geo["items"]]
    assert cats == sorted(cats, key=lambda c: 0 if c == "sanctions" else 1)
    for h in geo["items"]:
        vals = {sa._norm_country(x) for x in h["nationalities"] + h["countries"]}
        assert "georgia" in vals
    assert any(h["list"] == "idb_sanctions" and h["name"] == "Foreign Firm With Georgia Country"
               for h in geo["items"])
    # conflicting nationality filter drops name hits; matching keeps them
    assert api.screen(name="Example Contractor Ltd.", nationality="Turkey")["total"] == 0
    assert api.screen(name="Example Contractor Ltd.", nationality="GE")["total"] >= 4
    # DATE filters: exact/partial/year and conflict
    exact = api.screen(name="Vakhtang Testperson", birth_date="1974-12-24")
    assert {h["list"] for h in exact["items"]} == {"ofac_sdn", "uk_sanctions"}
    assert api.screen(name="Vakhtang Testperson", birth_date="1975")["total"] == 0
    assert api.screen(name="Vakhtang Testperson", birth_date="1974")["total"] == 2
    by_year = api.screen(birth_date="1986")
    assert {h["list"] for h in by_year["items"]} == {"eu_sanctions", "un_consolidated"}
    assert all(h["match"] == "name_only" for h in by_year["items"])
    # soft filter: records with NO DOB remain candidates for a name hit
    soft = api.screen(name="Example Contractor Ltd.", birth_date="1900-01-01")
    assert soft["total"] >= 4
    # DD/MM/YYYY query and invalid date
    assert api.screen(name="Vakhtang Testperson", birth_date="24/12/1974")["total"] == 2
    assert api.screen(name="Vakhtang", birth_date="not-a-date")["error_code"] == "bad_input"


def test_screen_validation_and_lists_subset(monkeypatch):
    api, server, cd = seed(monkeypatch)
    assert api.screen()["error_code"] == "bad_input"
    assert api.screen(name="   ")["error_code"] == "bad_input"
    assert api.screen(limit=0)["error_code"] == "bad_input"
    assert api.screen(limit=True)["error_code"] == "bad_input"
    assert api.screen(limit=sa.MAX_LIMIT + 1)["error_code"] == "bad_input"
    assert api.screen(name="X", lists=["unknown"]) ["error_code"] == "bad_input"
    assert api.screen(name="X", lists=[])["error_code"] == "bad_input"
    # aliases resolve ("un", "ofsi", "world_bank", "idb"); checked order canonical
    r = api.screen(name="Tarkhan Tayumurazovich Fixture", lists=["un", "uk", "wb", "idb", "ofsi"])
    assert r["lists_checked"] == ["uk_sanctions", "un_consolidated", "wb_debarment", "idb_sanctions"]
    assert not any(h["list"] in ("ofac_sdn", "eu_sanctions") for h in r["items"])
    # only requested debarment list loaded -> cross flags cannot be computed across lists
    one = api.screen(name="Example Contractor Ltd.", lists=["wb_debarment"])
    assert one["lists_checked"] == ["wb_debarment"]
    assert all(h["cross_debarred"] is False and h["cross_lists"] == [] for h in one["items"])
    # no extra network for already-fresh caches
    assert len(server.requests) == 8


def test_partial_failure_keeps_working_lists_and_reports_lists_failed(monkeypatch):
    # seed only UN + WB
    api, server, cd = seed(monkeypatch, ["un_consolidated", "wb_debarment"])
    assert len(server.requests) == 2
    # new API, same cache: OFAC missing and failing with 404
    server2 = FakeServer()
    server2.add(_contains("SDN.XML"), exc=http_error(404, "Not Found"))
    api2 = SanctionsAPI(rate_limit=0, cache_dir=cd)
    monkeypatch.setattr(sa, "_urlopen", server2.handler)
    res = api2.screen(name="Tarkhan Tayumurazovich Fixture",
                      lists=["un_consolidated", "wb_debarment", "ofac_sdn"])
    assert res["total"] == 1 and res["items"][0]["list"] == "un_consolidated"
    assert res["lists_checked"] == ["un_consolidated", "wb_debarment"]
    assert len(res["lists_failed"]) == 1
    f = res["lists_failed"][0]
    assert f["list"] == "ofac_sdn" and f["error_code"] == "http_error" and f["http_status"] == 404
    assert len(server2.requests) == 1
    # layout_changed on a malformed EU CSV does not lose the fresh UK cache
    seed(monkeypatch, ["uk_sanctions"], cache_dir=cd)
    bad_server = FakeServer()
    bad_server.add(_contains("csvFullSanctionsList"), b"not;the;expected;header\n", status=200)
    api3 = SanctionsAPI(rate_limit=0, cache_dir=cd)
    monkeypatch.setattr(sa, "_urlopen", bad_server.handler)
    res3 = api3.screen(name="Vakhtang Testperson", lists=["uk_sanctions", "eu_sanctions"])
    assert any(h["list"] == "uk_sanctions" for h in res3["items"])
    assert res3["lists_failed"][0]["list"] == "eu_sanctions"
    assert res3["lists_failed"][0]["error_code"] == "layout_changed"
    assert len(bad_server.requests) == 1


def test_all_lists_failed_returns_structured_partial_result(monkeypatch):
    server = FakeServer()
    server.add(_contains("SANCTIONED_FIRM"), b"", status=500)
    server.add(_contains("csvdownloader"), b"", status=403)
    cd = tempfile.mkdtemp(prefix="sanctions-test-")
    api = SanctionsAPI(rate_limit=0, cache_dir=cd)
    monkeypatch.setattr(sa, "_urlopen", server.handler)
    res = api.screen(name="Example", lists=["wb_debarment", "ebrd_ineligible"])
    assert res["items"] == [] and res["total"] == 0 and res["truncated"] is False
    assert res["lists_checked"] == []
    assert {f["list"]: f["error_code"] for f in res["lists_failed"]} == {
        "wb_debarment": "http_error", "ebrd_ineligible": "blocked"}
    assert res["warning"] == WARNING


# ── cache TTL, conditional refresh, integrity, stale fallback ─
def test_ttl_fresh_cache_no_network_and_stale_conditional_304(monkeypatch):
    api, server, cd = seed(monkeypatch, ["un_consolidated"])
    assert len(server.requests) == 1
    # fresh cache: a new API does no network
    quiet = FakeServer()
    api2 = SanctionsAPI(rate_limit=0, cache_dir=cd)
    monkeypatch.setattr(sa, "_urlopen", quiet.handler)
    r = api2.screen(name="Tarkhan Tayumurazovich Fixture", lists=["un_consolidated"])
    assert r["total"] == 1 and quiet.requests == []
    # age the cache -> list_status stale
    meta = read_meta(cd, "un_consolidated")
    old_checked = meta["checked_at"]
    meta["checked_at"] = "2000-01-01T00:00:00Z"
    write_meta(cd, "un_consolidated", meta)
    st = api2.list_status()
    assert "un_consolidated" in st["stale"]
    assert next(e for e in st["lists"] if e["list"] == "un_consolidated")["stale"] is True
    # conditional request answers 304 -> cache kept, checked_at updated
    server304 = FakeServer()
    server304.add(_contains("consolidated.xml"), b"", status=304,
                  headers={"ETag": '"un-fixture-1"'})
    api3 = SanctionsAPI(rate_limit=0, cache_dir=cd)
    monkeypatch.setattr(sa, "_urlopen", server304.handler)
    raw_before = (Path(cd) / "un_consolidated.xml").read_bytes()
    r3 = api3.screen(name="Tarkhan Tayumurazovich Fixture", lists=["un_consolidated"])
    assert r3["total"] == 1
    assert len(server304.requests) == 1
    hdrs = server304.requests[0]["headers"]
    assert hdrs.get("if-none-match") == '"un-fixture-1"'
    assert hdrs.get("if-modified-since") == "Sun, 20 Dec 2026 00:02:00 GMT"
    assert (Path(cd) / "un_consolidated.xml").read_bytes() == raw_before
    meta2 = read_meta(cd, "un_consolidated")
    assert meta2["checked_at"] != "2000-01-01T00:00:00Z"
    assert meta2["downloaded_at"] == old_checked
    st2 = api3.list_status()
    assert "un_consolidated" not in st2["stale"]


def test_refresh_true_force_updates_cache(monkeypatch):
    api, server, cd = seed(monkeypatch, ["un_consolidated"])
    old_meta = read_meta(cd, "un_consolidated")
    new_body = fxb("un_consolidated.xml").replace(b"2026-12-20", b"2026-12-22")
    server2 = FakeServer()
    server2.add(_contains("consolidated.xml"), new_body,
                headers={"ETag": '"un-fixture-2"', "Last-Modified": "Tue, 22 Dec 2026 00:02:00 GMT"})
    api2 = SanctionsAPI(rate_limit=0, cache_dir=cd)
    monkeypatch.setattr(sa, "_urlopen", server2.handler)
    r = api2.refresh(["un_consolidated"])
    assert r["ok"] is True and r["lists"][0]["status"] == "refreshed"
    assert r["source_dates"]["un_consolidated"] == "2026-12-22"
    assert len(server2.requests) == 1
    assert server2.requests[0]["headers"].get("if-none-match") == '"un-fixture-1"'
    assert "if-modified-since" in server2.requests[0]["headers"]
    new_meta = read_meta(cd, "un_consolidated")
    assert new_meta["source_date"] == "2026-12-22"
    assert new_meta["etag"] == '"un-fixture-2"'
    assert new_meta["downloaded_at"] != "2000-01-01T00:00:00Z"
    assert (Path(cd) / "un_consolidated.xml").read_bytes() == new_body
    # memoised new data is used by screen on the same instance without another request
    res = api2.screen(name="Tarkhan Tayumurazovich Fixture", lists=["un_consolidated"])
    assert res["source_dates"]["un_consolidated"] == "2026-12-22"
    assert len(server2.requests) == 1
    # screen(refresh=True) with a 500 falls back to the old valid cache and notes it
    fail = FakeServer()
    fail.add(_contains("consolidated.xml"), b"", status=500)
    api3 = SanctionsAPI(rate_limit=0, cache_dir=cd)
    monkeypatch.setattr(sa, "_urlopen", fail.handler)
    r3 = api3.screen(name="Tarkhan Tayumurazovich Fixture", lists=["un_consolidated"],
                     refresh=True)
    assert r3["total"] == 1 and r3["lists_failed"] == []
    assert any("using stale cache" in n for n in r3["notes"])
    assert len(fail.requests) == 1
    # but refresh() itself reports the failure
    r4 = api3.refresh(["un_consolidated"])
    assert r4["ok"] is False and r4["failed"][0]["error_code"] == "http_error"
    assert r4["error_code"] == "http_error"


def test_cache_checksum_corruption_triggers_redownload(monkeypatch):
    api, server, cd = seed(monkeypatch, ["un_consolidated"])
    raw_path = Path(cd) / "un_consolidated.xml"
    raw = raw_path.read_bytes()
    corrupted = raw.replace(b"Synthetic", b"Zynthetic", 1)
    assert len(corrupted) == len(raw)
    raw_path.write_bytes(corrupted)
    # list_status reads metadata/size only: still looks cached
    st = api.list_status()
    assert next(e for e in st["lists"] if e["list"] == "un_consolidated")["integrity"] == "ok"
    server2 = default_server()
    api2 = SanctionsAPI(rate_limit=0, cache_dir=cd)
    monkeypatch.setattr(sa, "_urlopen", server2.handler)
    res = api2.screen(name="Tarkhan Tayumurazovich Fixture", lists=["un_consolidated"])
    assert res["total"] == 1 and res["lists_failed"] == []
    assert len(server2.requests) == 1
    assert raw_path.read_bytes() == fxb("un_consolidated.xml")
    assert read_meta(cd, "un_consolidated")["sha256"] == sa._file_sha256(str(raw_path))


def test_corrupted_cache_offline_fails_as_layout_changed(monkeypatch):
    api, server, cd = seed(monkeypatch, ["un_consolidated"])
    raw_path = Path(cd) / "un_consolidated.xml"
    raw_path.write_bytes(raw_path.read_bytes().replace(b"Synthetic", b"Zynthetic", 1))
    fail = FakeServer()
    fail.add(_contains("consolidated.xml"), b"", status=503)
    api2 = SanctionsAPI(rate_limit=0, cache_dir=cd)
    monkeypatch.setattr(sa, "_urlopen", fail.handler)
    res = api2.screen(name="Tarkhan Tayumurazovich Fixture", lists=["un_consolidated"])
    assert res["items"] == [] and res["lists_checked"] == []
    # checksum invalid -> no stale fallback; the failed refresh is reported
    assert res["lists_failed"][0]["list"] == "un_consolidated"
    assert res["lists_failed"][0]["error_code"] == "http_error"


def test_stale_cache_fallback_on_refresh_failure(monkeypatch):
    api, server, cd = seed(monkeypatch, ["un_consolidated"])
    meta = read_meta(cd, "un_consolidated")
    meta["checked_at"] = "2000-01-01T00:00:00Z"
    write_meta(cd, "un_consolidated", meta)
    fail = FakeServer()
    fail.add(_contains("consolidated.xml"), b"", status=503)
    api2 = SanctionsAPI(rate_limit=0, cache_dir=cd)
    monkeypatch.setattr(sa, "_urlopen", fail.handler)
    res = api2.screen(name="Tarkhan Tayumurazovich Fixture", lists=["un_consolidated"])
    assert res["total"] == 1 and res["lists_failed"] == []
    assert res["lists_checked"] == ["un_consolidated"]
    assert any("using stale cache" in n for n in res["notes"])
    assert len(fail.requests) == 2          # one retry for 503
    # checked_at was NOT refreshed on the failed attempt -> still stale
    assert "un_consolidated" in api2.list_status()["stale"]


def test_http_error_mapping_and_refresh_partial_failure(monkeypatch):
    def run_case(behavior):
        cd = tempfile.mkdtemp(prefix="sanctions-err-")
        s = FakeServer()
        pred = _contains("consolidated.xml")
        if behavior.__class__ is int:
            pass
        if isinstance(behavior, int):
            s.add(pred, b"", status=behavior)
        else:
            s.add(pred, exc=behavior)
        api = SanctionsAPI(rate_limit=0, cache_dir=cd)
        monkeypatch.setattr(sa, "_urlopen", s.handler)
        r = api.refresh(["un_consolidated"])
        return r, len(s.requests)

    for status, code, n_req in ((429, "rate_limited", 1), (403, "blocked", 1),
                                (404, "http_error", 1), (500, "http_error", 1)):
        r, n = run_case(status)
        assert r["ok"] is False and r["error_code"] == code, (status, r)
        assert r["failed"][0]["error_code"] == code
        if status in (404, 500):
            assert r["failed"][0]["http_status"] == status
        assert n == n_req

    r, n = run_case(urllib.error.URLError("connection refused"))
    assert r["ok"] is False and r["failed"][0]["error_code"] == "network_error" and n == 2
    r, n = run_case(socket.timeout("timed out"))
    assert r["ok"] is False and r["failed"][0]["error_code"] == "timeout" and n == 2

    # oversize response handling in _http_get (Content-Length and streamed body)
    cd = tempfile.mkdtemp(prefix="sanctions-big-")
    s = FakeServer()
    s.add(_contains("consolidated.xml"), b"x" * 100)
    api = SanctionsAPI(rate_limit=0, cache_dir=cd)
    monkeypatch.setattr(sa, "_urlopen", s.handler)
    r = api._http_get("https://example.invalid/consolidated.xml", max_bytes=10)
    assert r["error_code"] == "layout_changed"
    s2 = FakeServer()
    s2.add(lambda req: True, b"", headers={"Content-Length": "100"})
    monkeypatch.setattr(sa, "_urlopen", s2.handler)
    r2 = api._http_get("https://example.invalid/consolidated.xml", max_bytes=10)
    assert r2["error_code"] == "layout_changed"

    # partial failure: UN succeeds, WB fails -> no top-level error, per-list statuses
    cd = tempfile.mkdtemp(prefix="sanctions-partial-refresh-")
    s3 = default_server()
    s3.add(_contains("SANCTIONED_FIRM"), b"", status=500, front=True)
    api = SanctionsAPI(rate_limit=0, cache_dir=cd)
    monkeypatch.setattr(sa, "_urlopen", s3.handler)
    r = api.refresh(["un_consolidated", "wb_debarment"])
    assert r["ok"] is False and "error" not in r
    assert r["source_dates"] == {"un_consolidated": "2026-12-20"}
    assert {s["list"]: s["status"] for s in r["lists"]} == {
        "un_consolidated": "refreshed", "wb_debarment": "failed"}
    assert [f["list"] for f in r["failed"]] == ["wb_debarment"]


# ── IDB paging and debarment / cross-debarment ───────────────
def test_idb_refresh_paging(monkeypatch):
    monkeypatch.setattr(sa, "IDB_PAGE_SIZE", 2)
    api, server, cd = new_api(monkeypatch)
    r = api.refresh(["idb_sanctions"])
    assert r["ok"] is True and r["source_dates"]["idb_sanctions"] == "2026-12-21"
    assert r["lists"][0]["records"] == 5 and r["lists"][0]["rows"] == 6
    idb_reqs = [q for q in server.requests if "iadb.org" in q["url"]]
    assert len(idb_reqs) == 4     # package_show + 3 datastore pages (6 records, limit 2)
    assert sum("datastore_search" in q["url"] for q in idb_reqs) == 3
    # cached page-combined records are searchable
    res = api.screen(name="Example Contractor", lists=["idb_sanctions"])
    assert res["total"] == 1 and res["items"][0]["match"] == "name_only"
    assert len(server.requests) == 4


def test_debarment_search_cross_summary_and_flags(monkeypatch):
    api, server, cd = seed(monkeypatch)
    res = api.debarment(name="Example Contractor")
    assert res["lists_checked"] == ["wb_debarment", "ebrd_ineligible", "idb_sanctions"]
    assert res["lists_failed"] == []
    flagged = [h for h in res["items"] if h["cross_debarred"]]
    assert len(flagged) >= 3
    assert all(set(h["cross_lists"]) == {"wb_debarment", "ebrd_ineligible", "idb_sanctions"}
               for h in flagged)
    assert len(res["cross_debarred"]) == 1
    g = res["cross_debarred"][0]
    assert g["name_key"] == sa._deb_primary_key("Example Contractor Ltd.")
    assert g["lists"] == ["wb_debarment", "ebrd_ineligible", "idb_sanctions"]
    assert len(g["list_names"]) == 3
    assert "Georgia" in g["countries"]
    assert set(g["record_ids"]) == {"wb_debarment", "ebrd_ineligible", "idb_sanctions"}
    assert g["active"] is True
    assert res["cross_debarred_total"] == 1 and res["cross_debarred_truncated"] is False
    # EBRD "Also doing business as" alias and IDB variant dedupe merge into Dagi
    d = api.debarment(name="Dagi")
    assert len(d["items"]) == 2
    assert {h["list"] for h in d["items"]} == {"ebrd_ineligible", "idb_sanctions"}
    assert all(h["cross_debarred"] for h in d["items"])
    assert all(set(h["cross_lists"]) == {"ebrd_ineligible", "idb_sanctions"} for h in d["items"])
    gd = d["cross_debarred"][0]
    assert gd["name_key"] == "dagi" and set(gd["lists"]) == {"ebrd_ineligible", "idb_sanctions"}
    names = {n.lower() for n in gd["names"]}
    assert "ltd dagi" in names and "dagi llc" in names
    # id_code search in MDB lists
    rid = api.debarment(id_code="900000402")
    assert {h["record_id"] for h in rid["items"]} == {"500001", "500002"}
    assert all(h["match"] == "id_confirmed" for h in rid["items"])
    assert rid["items"][0]["active"] is True          # active sorts before expired
    # no-query browse: all MDB records with capped cross-debarred summary
    browsed = api.debarment(limit=3)
    assert browsed["total"] > 3 and browsed["truncated"] is True
    assert len(browsed["items"]) == 3
    assert browsed["cross_debarred_total"] >= 1
    assert len(browsed["cross_debarred"]) <= 3
    assert browsed["cross_debarred_truncated"] == (browsed["cross_debarred_total"] > 3)
    # paging/limit validation
    assert api.debarment(limit=0)["error_code"] == "bad_input"
    assert api.debarment(id_code="123")["error_code"] == "bad_input"
    # no extra network after seed
    assert len(server.requests) == 8
    assert_no_11(browsed)


def test_pacing_ua_and_redirect_cap_constants():
    api = SanctionsAPI()
    assert api.rate_limit >= 1.5
    assert api.UA == "OrdoMCP/0.5 (+https://github.com/sitechfromgeorgia/ordo-mcp)"
    assert sa._LimitedRedirectHandler.max_redirections == 5
    assert "eventSort" in sa.EBRD_FORM_FIELDS
    assert sa.WB_API_KEY and "SANCTIONED_FIRM" in sa.WB_URL
    assert "afdb" in sa.EXCLUDED_SOURCES and "opensanctions" in sa.EXCLUDED_SOURCES
    # scrub helper covers contiguous, spaced and dashed 11-digit runs, keeps 9-digit codes
    x = sa._scrub_obj({"a": "ID 09999999999", "b": "ID 099 999 999 99",
                       "c": "ID 099-999-999-99", "d": "code 900000202"})
    assert_no_11(x)
    assert x["a"] == "ID [redacted]" and x["b"] == "ID [redacted]" and x["c"] == "ID [redacted]"
    assert x["d"] == "code 900000202"


if __name__ == "__main__":
    from _harness import run
    run(globals())
