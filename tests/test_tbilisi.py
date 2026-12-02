"""Offline regression tests for tbilisi_api.py (Tbilisi Architecture Service public search,
City Council acts and sessions, municipal property auctions).

Every test feeds saved real responses (tests/fixtures/tbilisi/, personal data replaced by
synthetic values) to a stubbed transport — no network I/O. Run from the repo root:

    uv run python tests/test_tbilisi.py
    uvx pytest -q tests/test_tbilisi.py
"""

import re
import sys
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import tbilisi_api as tb  # noqa: E402
from tbilisi_api import (DwrParseError, TbilisiArchitectureAPI, TbilisiCouncilAPI,  # noqa: E402
                         TbilisiPropertyAuctionAPI, mask_decision_text, parse_decision_fields,
                         parse_dwr_reply)

FIX = Path(__file__).resolve().parent / "fixtures" / "tbilisi"


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def _fresh(cls):
    cls._cache.clear()
    return cls(rate_limit=0)


def _stub(api, route):
    """route(url, data) → str | bytes | (status, bytes) ; records every request."""
    seen = []

    def fake(url, data=None, headers=None, retries=1):
        seen.append((url, data))
        r = route(url, data)
        if isinstance(r, tuple):
            return r[0], r[1], "text/html"
        return 200, (r.encode("utf-8") if isinstance(r, str) else r), "text/html"
    api._http = fake
    return seen


def _dwr_route(search_fixture="arch_search.txt", cases_fixture="arch_cases.txt"):
    def route(url, data):
        if "__System.generateId" in url:
            return fx("arch_generate_id.txt")
        if "getNomenklatureCases" in url:
            return fx(cases_fixture)
        if "getDocsForPublicInfo" in url:
            return fx(search_fixture)
        raise AssertionError(f"unexpected DWR call {url}")
    return route


def _body_lines(data: bytes) -> list:
    return data.decode("utf-8").split("\n")


def _search_param(data: bytes) -> dict:
    """Decode the c0-param0 object of a getDocsForPublicInfo body → {key: wire value}."""
    lines = dict(ln.split("=", 1) for ln in _body_lines(data) if "=" in ln)
    obj = lines["c0-param0"]
    assert obj.startswith("Object_Object:{")
    out = {}
    for part in obj[len("Object_Object:{"):-1].split(", "):
        k, ref = part.split(":reference:")
        out[k] = lines[ref]
    out["_lines"] = lines
    return out


# ══════════════════════════ DWR reply parser ══════════════════════════

def test_parse_dwr_callback_escapes_dates_padding():
    raw = ('//#DWR-REPLY\ndwr.engine.remote.handleCallback("3","0",{a:"\\u10D0\\\'b",'
           'd:new Date(1764460020000),n:-1.5,z:"x\\0\\0",l:[1,null,true,false],\'q\':{}});')
    kind, v = parse_dwr_reply(raw)
    assert kind == "callback"
    assert v["a"] == "ა'b"
    assert v["d"] == datetime.fromtimestamp(1764460020, tz=timezone.utc)
    assert v["n"] == -1.5 and v["l"] == [1, None, True, False] and v["q"] == {}
    assert v["z"] == "x\0\0"


def test_parse_dwr_exception_and_batch_exception():
    kind, v = parse_dwr_reply(fx("arch_exception.txt"))
    assert kind == "exception" and "Data conversion error" in v["message"]
    try:
        parse_dwr_reply(fx("arch_batch_exception.txt"))
    except DwrParseError as e:
        assert "httpSessionId" in str(e)
    else:
        raise AssertionError("batch exception not raised")


def test_parse_dwr_rejects_junk_without_executing():
    for raw in ("", "<html>x</html>", 'dwr.engine.remote.handleCallback("1","0",{a:alert(1)});',
                'dwr.engine.remote.handleCallback("1","0",{a:"unterminated});'):
        try:
            parse_dwr_reply(raw)
        except DwrParseError:
            continue
        raise AssertionError(f"accepted {raw!r}")


def test_parse_dwr_search_fixture():
    kind, v = parse_dwr_reply(fx("arch_search.txt"))
    assert kind == "callback" and v["isSuccess"] is True
    assert len(v["source"]) == 2 and isinstance(v["sources"][0], int)


# ══════════════════════════ DWR request body ══════════════════════════

def test_body_encoding_arrays_strings_session_line():
    api = _fresh(TbilisiArchitectureAPI)
    body = api._body("DocumentManager", "getDocsForPublicInfo",
                     [{"docStatusIds": [1, 2], "address": "ა b", "x": None, "f": True}], "SID/page")
    lines = _body_lines(body)
    assert "httpSessionId=" in lines and "scriptSessionId=SID/page" in lines
    assert "page=%2Farchitect%2FpublicInformation.html" in lines
    d = dict(ln.split("=", 1) for ln in lines if "=" in ln)
    p = d["c0-param0"]
    refs = dict(part.split(":reference:") for part in p[len("Object_Object:{"):-1].split(", "))
    arr = d[refs["docStatusIds"]]
    assert arr.startswith("array:[reference:")
    items = [d[r.replace("reference:", "")] for r in arr[len("array:["):-1].split(",")]
    assert items == ["number:1", "number:2"]
    assert d[refs["address"]] == "string:" + urllib.parse.quote("ა b")
    assert d[refs["x"]] == "null:null" and d[refs["f"]] == "boolean:true"


# ══════════════════════════ architecture search ══════════════════════════

def test_search_rows_whitelisted_and_masked():
    api = _fresh(TbilisiArchitectureAPI)
    seen = _stub(api, _dwr_route())
    r = api.search(document_no="1171097")
    assert "error" not in r, r
    assert r["total"] is not None and len(r["items"]) == 2
    assert r["authority_level"] == 1 and r["warning"]
    one, two = r["items"]
    assert one["document_id"] == 1171097 and one["application_date"] == "2026-11-30T04:07"
    assert one["deadline"] == "2027-01-08" and one["public_url"].endswith("documentId=1171097")
    assert two["deadline"] is None and two["nomenclature"]["building_class_id"] == 2
    assert "&" in two["nomenclature"]["category"] and len(two["nomenclature"]["stages"]) == 2
    assert "[პ/ნ დამალულია]" in two["decision_text"]
    for it in r["items"]:
        flat = repr(it)
        assert "userId" not in flat and "111111" not in flat and "222222" not in flat
        assert not re.search(r"(?<!\d)\d{11}(?!\d)", flat)
        assert "match" not in it
    # session first, then the search; DWRSESSIONID cookie kept
    assert "__System.generateId" in seen[0][0] and "getDocsForPublicInfo" in seen[1][0]
    assert api._cookies.get("DWRSESSIONID") == "6342CC85484CC4859A9FA237617FD996"
    q = _search_param(seen[1][1])
    assert q["documentNo"] == "string:AR11171097"
    assert q["docStatusIds"].startswith("array:")          # status "all" = the public set
    assert q["_lines"]["scriptSessionId"].startswith("6342CC85484CC4859A9FA237617FD996/")


def test_search_status_class_dates_wire_fields():
    api = _fresh(TbilisiArchitectureAPI)
    seen = _stub(api, _dwr_route("arch_search_empty.txt"))
    r = api.search(cadastral_code="01.16.05.002.035", status="approved", building_class="III",
                   date_from="2026-01-01", date_to="31.01.2026", page=2, limit=10)
    assert "error" not in r and r["total"] == 0 and r["items"] == []
    q = _search_param(seen[-1][1])
    assert q["documentStatusId"] == "number:1" and "docStatusIds" not in q
    assert q["caseId"] == "number:1" and q["categoryTypeId"] == "number:1" and q["classId"] == "number:3"
    # Georgia midnight (UTC+4) = 20:00 UTC the day before
    assert q["fromDate"] == "date:%d" % int(datetime(2025, 12, 31, 20, tzinfo=timezone.utc).timestamp() * 1000)
    assert q["start"] == "number:10" and q["limit"] == "number:10"
    r = api.search(cadastral_code="01.16.05.002.035", status="in_progress")
    q = _search_param(seen[-1][1])
    assert q["documentStatusIds"].startswith("array:") and "documentStatusId" not in q


def test_search_validation_makes_no_request():
    api = _fresh(TbilisiArchitectureAPI)
    seen = _stub(api, _dwr_route())
    bad = [dict(document_no="XYZ"), dict(decision_no="12a"), dict(cadastral_code="1.2"),
           dict(architect="ab"), dict(date_from="2026-13-01"), dict(date_from="2026-02-01", date_to="2026-01-01"),
           dict(status="nope"), dict(building_class=1), dict(building_class="V"),
           dict(applicant_last_name="გვარი"), dict(applicant_first_name="სახელი1", applicant_last_name="გვარი"),
           dict(page=0), dict(limit=26)]
    for kw in bad:
        r = api.search(**kw)
        assert r.get("error_code") == "bad_input", (kw, r)
        assert r["warning"]
    assert seen == []


def test_search_by_name_flags_name_only():
    api = _fresh(TbilisiArchitectureAPI)
    seen = _stub(api, _dwr_route())
    r = api.search(applicant_first_name="სახელი", applicant_last_name="გვარი")
    assert "error" not in r and r["identity_warning"]
    assert all(it["match"] == "name_only" for it in r["items"])
    q = _search_param(seen[-1][1])
    assert q["authorFirstName"] == "string:" + urllib.parse.quote("სახელი")
    # a last name alone is fine together with another filter
    r = api.search(applicant_last_name="გვარი", date_from="2026-01-01")
    assert "error" not in r


def test_search_cached():
    api = _fresh(TbilisiArchitectureAPI)
    seen = _stub(api, _dwr_route())
    api.search(document_no="AR11171097")
    n = len(seen)
    api.search(document_no="AR11171097")
    assert len(seen) == n


def test_search_session_error_retried_once():
    api = _fresh(TbilisiArchitectureAPI)
    calls = {"n": 0}
    sess_exc = ('dwr.engine.remote.handleException("1","0",{message:"Invalid session, please reload"});')

    def route(url, data):
        if "generateId" in url:
            return fx("arch_generate_id.txt")
        calls["n"] += 1
        return sess_exc if calls["n"] == 1 else fx("arch_search_empty.txt")
    seen = _stub(api, route)
    r = api.search(document_no="1")
    assert "error" not in r, r
    assert sum("generateId" in u for u, _ in seen) == 2


def test_search_site_exception_and_captcha():
    api = _fresh(TbilisiArchitectureAPI)
    _stub(api, lambda u, d: fx("arch_generate_id.txt") if "generateId" in u else fx("arch_exception.txt"))
    r = api.search(document_no="1")
    assert r["error_code"] == "site_error" and "Data conversion" in r["error"]
    api = _fresh(TbilisiArchitectureAPI)
    _stub(api, lambda u, d: fx("arch_generate_id.txt") if "generateId" in u else "<div class=captcha>")
    assert api.search(document_no="1")["error_code"] == "captcha_required"
    api = _fresh(TbilisiArchitectureAPI)
    _stub(api, lambda u, d: (503, b""))
    assert api.search(document_no="1")["error_code"] == "http_error"


def test_statuses_static():
    r = _fresh(TbilisiArchitectureAPI).statuses()
    keys = {i["key"] for i in r["items"]}
    assert {"all", "finished", "approved", "in_progress"} <= keys
    allk = next(i for i in r["items"] if i["key"] == "all")
    assert 8 not in allk["matches_status_ids"]


def test_case_kinds_live_and_fallback():
    api = _fresh(TbilisiArchitectureAPI)
    _stub(api, _dwr_route())
    r = api.case_kinds()
    assert r["live"] is True and [i["id"] for i in r["items"]] == [1, 2, 4, 3]
    assert r["items"][0]["name_en"] == "construction permits"
    assert [c["value"] for c in r["building_classes"]] == [2, 3, 4]
    api = _fresh(TbilisiArchitectureAPI)
    _stub(api, _dwr_route(cases_fixture="arch_exception.txt"))
    r = api.case_kinds()
    assert r["live"] is False and len(r["items"]) == 4 and r["live_error"]


# ══════════════════════════ decision PDF ══════════════════════════

def test_mask_decision_text():
    raw = fx("decision_text.txt")
    text, counts = mask_decision_text(raw)
    assert not re.search(r"(?<!\d)\d{11}(?!\d)", text)
    assert "204521794" in text                     # legal-entity owner kept
    assert "სოფელი სანიმუშო" not in text            # applicant's home address masked
    assert "მისამართი: ქალაქი თბილისი, ქუჩა სანიმუშო, N 1" in text   # the plot address stays
    assert "მთავარი არქიტექტორის/სპეციალისტი სახელი და გვარი.: სახელი გვარი" in text
    assert counts["owner_or_party_names"] == 2 and counts["applicant_lines"] == 1
    assert counts["applicant_addresses"] == 1 and counts["labelled_fields"] == 2
    assert counts["personal_numbers"] == 1


def test_parse_decision_fields():
    f = parse_decision_fields(fx("decision_text.txt"))
    assert f["number"] == "AR11148317" and f["decision_kind"] == "order" and f["decision_no"] == "8180963"
    assert f["issued"] == "2026-12-02" and f["received"] == "2026-06-21"
    assert f["result"] == "თანხმობა" and f["cadastral_codes"] == ["81.21.04.400"]
    assert f["area_sqm"] == 450.0 and f["land_purpose"] == "სასოფლო-სამეურნეო"
    assert f["address"] == "ქალაქი თბილისი, ქუჩა სანიმუშო, N 1"


def _pdf_stub(monkeypatch_setattr):
    import pdf_text
    monkeypatch_setattr(pdf_text, "extract_pdf_text",
                        lambda data, *a, **k: {"text": fx("decision_text.txt"), "pages": 1, "scanned": False})


def test_decision_masked_and_included(monkeypatch):
    _pdf_stub(monkeypatch.setattr)
    api = _fresh(TbilisiArchitectureAPI)
    seen = _stub(api, lambda u, d: b"%PDF-1.4 fake")
    r = api.decision(1148317)
    assert "error" not in r, r
    assert seen[0][0].endswith("/NewArchitectureResponse?documentId=1148317")
    assert r["personal_data"] == "masked" and r["personal_data_masked"]["applicant_lines"] == 1
    assert not re.search(r"(?<!\d)\d{11}(?!\d)", r["text"])
    assert r["decision_no"] == "8180963" and "personal_data_warning" not in r
    r = api.decision(1148317, include_personal=True)
    assert r["personal_data"] == "included" and r["personal_data_warning"]
    assert "00000000000" in r["text"]
    assert len(seen) == 1                                       # text cached
    r = api.decision(1148317, max_chars=500, offset=0)
    assert len(r["text"]) <= 500 and (r["next_offset"] is None or r["next_offset"] == 500)


def test_decision_not_found_and_bad_input(monkeypatch):
    _pdf_stub(monkeypatch.setattr)
    api = _fresh(TbilisiArchitectureAPI)
    _stub(api, lambda u, d: (500, b"<html>error</html>"))
    assert api.decision(1)["error_code"] == "not_found"
    api = _fresh(TbilisiArchitectureAPI)
    _stub(api, lambda u, d: "<html>not a pdf</html>")
    assert api.decision(2)["error_code"] == "not_found"
    for bad in ("x", -1, 0, True):
        assert api.decision(bad)["error_code"] == "bad_input"
    assert api.decision(3, max_chars=10)["error_code"] == "bad_input"


# ══════════════════════════ City Council ══════════════════════════

def _council(name_by_sid):
    api = _fresh(TbilisiCouncilAPI)
    seen = _stub(api, lambda u, d: fx(name_by_sid[re.search(r"service[12]_id=(\d+)", u).group(1)]))
    return api, seen


COUNCIL = {"333": "council_ordinances.html", "330": "council_resolutions.html", "430": "council_drafts.html",
           "247": "council_agendas.html", "412": "council_minutes.html"}


def test_council_ordinances_parse_and_filters():
    api, seen = _council(COUNCIL)
    r = api.acts("ordinance", limit=50)
    assert "error" not in r, r
    got = [(i["number"], i["year"]) for i in r["items"]]
    assert got[:5] == [("607", 2026), ("606", 2026), ("605", 2026), ("336", 2025), ("105", 2026)]
    assert r["items"][0]["pdf_url"].startswith("https://") and r["items"][0]["scanned_pdf"] is True
    assert r["items"][0]["convocation"] == "მერვე მოწვევის საკრებულო"
    nopdf = [i for i in r["items"] if i["pdf_url"] is None]
    assert nopdf and nopdf[0]["number"] == "287"
    r = api.acts("ordinance", year=2025)
    assert {i["year"] for i in r["items"]} == {2025}
    r = api.acts("ordinance", number="N607")
    assert [i["number"] for i in r["items"]] == ["607"] and r["total"] == 1
    r = api.acts("ordinance", limit=2, page=2)
    assert len(r["items"]) == 2 and r["has_more"] is True
    assert len(seen) == 1                                       # one page, cached


def test_council_resolutions_and_drafts():
    api, _ = _council(COUNCIL)
    r = api.acts("resolution")
    assert [(i["number"], i["year"]) for i in r["items"]] == [("19-87", 2026), ("46-83", 2024), ("8-16", 2022)]
    assert r["items"][2]["convocation"] == "მეშვიდემოწვევისსაკრებულო"
    r = api.acts("resolution", number="46-83")
    assert r["total"] == 1
    r = api.acts("draft")
    d = r["items"][0]
    assert d["number"] == "12-032633118-03" and d["registered"] == "2026-11-27" and d["year"] == 2026


def test_council_query_and_validation():
    api, seen = _council(COUNCIL)
    first = api.acts("ordinance")["items"][0]
    word = first["full_title"].split()[-1]
    r = api.acts("ordinance", query=word.upper())
    assert r["total"] >= 1 and first in r["items"]
    n = len(seen)
    for kw in (dict(kind="law"), dict(year=26), dict(year="abcd"), dict(number="6a"),
               dict(query="a"), dict(limit=51), dict(page=0)):
        assert api.acts(**kw)["error_code"] == "bad_input", kw
    assert api.sessions(kind="x")["error_code"] == "bad_input"
    assert len(seen) == n


def test_council_sessions_sorted():
    api, _ = _council(COUNCIL)
    for kind in ("agenda", "minutes"):
        r = api.sessions(kind)
        assert "error" not in r and r["items"], (kind, r)
        dates = [i["date"] for i in r["items"] if i["date"]]
        assert dates == sorted(dates, reverse=True)
    m = api.sessions("minutes")["items"][0]
    assert m["date"] == "2026-11-18" and m["pdf_url"] and m["scanned_pdf"] is True
    a = api.sessions("agenda")["items"][0]
    assert a["pdf_url"] is None


def test_council_http_error():
    api = _fresh(TbilisiCouncilAPI)
    _stub(api, lambda u, d: (404, b""))
    assert api.acts()["error_code"] == "not_found"


# ══════════════════════════ property auctions ══════════════════════════

def test_auction_docstring_has_robots_policy():
    doc = TbilisiPropertyAuctionAPI.__doc__
    assert "ROBOTS POLICY" in doc and "Disallow: /" in doc and "SINGLE LOOKUPS" in doc


def test_sold_auctions_page1_and_postback():
    api = _fresh(TbilisiPropertyAuctionAPI)
    seen = _stub(api, lambda u, d: fx("auction_sold.html"))
    r = api.sold_auctions()
    assert "error" not in r and len(r["items"]) == 10 and r["has_more"] is True
    a = r["items"][0]
    assert a == {"auction_id": 7068, "auction_no": "925", "end": "2026-11-27T17:00",
                 "seller": "ქ.თბილისის მუნიციპალიტეტი",
                 "lots_url": "https://auction.tbilisi.gov.ge/Pages/Auctions/Lots.aspx?search=true&auctionId=7068"}
    assert r["authority_level"] == 1 and r["warning"]
    r = api.sold_auctions(page=3)
    assert "error" not in r
    url, data = seen[-1]
    form = dict(urllib.parse.parse_qsl(data.decode()))
    assert form["__EVENTARGUMENT"] == "Page$3" and form["__EVENTTARGET"] == "ctl00$content$grid"
    assert form["__VIEWSTATE"] == "dDwtMTIzNDU2Nzg5"
    n = len(seen)
    for bad in (12, 0, "x"):
        assert api.sold_auctions(page=bad)["error_code"] == "bad_input"
    assert len(seen) == n


def test_sold_auctions_refused_postback():
    api = _fresh(TbilisiPropertyAuctionAPI)
    _stub(api, lambda u, d: fx("auction_lot_error.html") if d else fx("auction_sold.html"))
    assert api.sold_auctions(page=2)["error_code"] == "site_error"


def test_auction_lots_page1_and_page2():
    api = _fresh(TbilisiPropertyAuctionAPI)
    page1 = fx("auction_lots_movable.html").replace(
        "<form", '<input type="hidden" name="__VIEWSTATE" id="__VIEWSTATE" value="vs" /><form', 1)
    page2 = page1.replace('color:Red;font-weight:bold;">1', 'color:Red;font-weight:bold;">2')
    seen = _stub(api, lambda u, d: page2 if d else page1)
    r = api.auction_lots(7067)
    assert "error" not in r, r
    assert r["total"] == 12 and r["total_pages"] == 2 and r["has_more"] is True and len(r["items"]) == 6
    assert all(i["lot_id"] and i["url"] for i in r["items"])
    r = api.auction_lots(7067, page=2)
    assert "error" not in r and r["page"] == 2 and r["has_more"] is False
    form = dict(urllib.parse.parse_qsl(seen[-1][1].decode(), keep_blank_values=True))
    assert form["ctl00$content$grdPager1$fldPagerRefresh"] == "1"
    assert "ctl00$content$grdPager1$cmdPagerRefresh" in form
    assert api.auction_lots(7067, page=3)["error_code"] == "bad_input"


def test_auction_lots_land_fields_and_unknown():
    api = _fresh(TbilisiPropertyAuctionAPI)
    _stub(api, lambda u, d: fx("auction_lots_land.html"))
    r = api.auction_lots(7067)
    it = r["items"][0]
    assert it["lot_id"] == 33024 and it["cadastral_code"] and it["start_price"]
    assert it.get("quantity") != "დადებულია"
    api = _fresh(TbilisiPropertyAuctionAPI)
    _stub(api, lambda u, d: fx("auction_lots_unknown.html"))
    assert api.auction_lots(1)["error_code"] == "not_found"


def test_lot_parse_scrubs_contacts_and_aliases():
    api = _fresh(TbilisiPropertyAuctionAPI)
    _stub(api, lambda u, d: fx("auction_lot_land.html"))
    r = api.lot(33024)
    assert "error" not in r, r
    assert r["lot_no"] == "1" and r["auction_no"] == "924" and r["deposit"] == 265811.0
    assert r["bids"] == [{"time": "2026-11-20T10:09:49", "amount": 1348991.0}]
    assert r["current_price"] == 1348991.0 and r["bids_count"] == 1
    flat = repr(r)
    assert "person@example.invalid" not in flat and "555 00 00 00" not in flat and "u***x" not in flat
    assert "[contact details omitted]" in (r["description"] or "") + (r["notes"] or "") + (r["conditions"] or "")
    assert r["authority_level"] == 1 and r["url"].endswith("Lot.aspx?id=33024&page=0")


def test_lot_unknown_and_captcha():
    api = _fresh(TbilisiPropertyAuctionAPI)
    _stub(api, lambda u, d: fx("auction_lot_error.html"))
    assert api.lot(99999999)["error_code"] == "not_found"
    api = _fresh(TbilisiPropertyAuctionAPI)
    _stub(api, lambda u, d: '<html><div class="g-recaptcha"></div></html>')
    assert api.lot(5)["error_code"] == "captcha_required"
    api = _fresh(TbilisiPropertyAuctionAPI)
    _stub(api, lambda u, d: '<html><form><input type="password" name="p"></form></html>')
    assert api.orders()["error_code"] == "login_required"
    assert api.lot("abc")["error_code"] == "bad_input"


def test_orders_and_resolutions():
    api = _fresh(TbilisiPropertyAuctionAPI)
    seen = _stub(api, lambda u, d: fx("auction_orders.html" if "Orders" in u else "auction_resolutions.html"))
    r = api.orders(limit=100)
    assert "error" not in r and r["total"] == 14 and len(r["items"]) == 14
    assert all(i["pdf_url"] or i["matsne_url"] or i["other_url"] for i in r["items"])
    r = api.orders(query="343-ე")
    assert r["total"] == 1
    r = api.orders(limit=5, page=3)
    assert len(r["items"]) == 4 and r["has_more"] is False
    r = api.resolutions(limit=100)
    assert r["total"] == 7 and any(i["matsne_url"] for i in r["items"])
    assert {i["section"] for i in r["items"]} >= {"კანონები"}
    assert len(seen) == 2
    assert api.orders(limit=101)["error_code"] == "bad_input"


def test_acts_page_skips_commented_entries():
    api = _fresh(TbilisiPropertyAuctionAPI)
    html = ('<div class="content_with_border"><div class="headline"><span>S</span></div>'
            '<!-- <td class="TextLine"><a href="old.pdf">Old</a></td> -->'
            '<td class="TextLine"><a href="../Files/a b.pdf">New</a></td></div>')
    items = api.parse_acts_page(html)
    assert [i["title"] for i in items] == ["New"]
    assert items[0]["pdf_url"] == "https://auction.tbilisi.gov.ge/Files/a%20b.pdf"


# ══════════════════════════ fixtures carry no real personal data ══════════════════════════

def test_fixtures_have_only_synthetic_personal_data():
    for p in FIX.iterdir():
        text = p.read_text(encoding="utf-8")
        for n in re.findall(r"(?<!\d)\d{11}(?!\d)", text):
            assert n == "00000000000", (p.name, n)
        for m in re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", text):
            assert m == "person@example.invalid", (p.name, m)
        for alias in re.findall(r"\b\w\*{3}\w\b", text):
            assert alias == "u***x", (p.name, alias)
        for ph in re.findall(r"(?<!\d)5\d{2}[\s-]?\d{2}[\s-]?\d{2}[\s-]?\d{2}(?!\d)", text):
            assert re.sub(r"\D", "", ph) == "555000000", (p.name, ph)
    search = fx("arch_search.txt")
    for uid in re.findall(r"userId\s*:\s*(\d+)", search):
        assert uid in ("111111", "222222")


def test_only_the_three_public_search_methods_are_ever_called():
    """Other remote methods of that application expose applicants' accounts - never add one."""
    import ast
    import tbilisi_api as mod
    src = Path(mod.__file__).read_text(encoding="utf-8")
    assert "UserMethods" not in src
    calls = set()
    for node in ast.walk(ast.parse(src)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("_call", "_post_dwr") and len(node.args) >= 2
                and all(isinstance(a, ast.Constant) for a in node.args[:2])):
            calls.add((node.args[0].value, node.args[1].value))
    assert calls == {("__System", "generateId"), ("DocumentManager", "getDocsForPublicInfo"),
                     ("Administration", "getNomenklatureCases")}, calls


if __name__ == "__main__":
    from _harness import run
    run(globals())
