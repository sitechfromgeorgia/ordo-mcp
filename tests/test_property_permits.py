"""Offline regression tests for property_permits_api.py (eauction.ge, tcsa.gov.ge, kutaisi.gov.ge,
poti.gov.ge).

Every test feeds saved real responses (tests/fixtures/property_permits/, trimmed; private names,
personal numbers, phones and e-mails replaced by synthetic values) or a stubbed transport to the
wrappers - no network I/O. Run from the repo root:

    uv run python tests/test_property_permits.py
    uvx pytest -q tests/test_property_permits.py
"""

import json
import re
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import property_permits_api as pp  # noqa: E402
from property_permits_api import (EAuctionAPI, KutaisiDocumentsAPI, PotiDocumentsAPI,  # noqa: E402
                                  TcsaAPI)

FIX = Path(__file__).resolve().parent / "fixtures" / "property_permits"

SYN_NAMES = ("ნიმუშაძე", "ნიმუში")
PN = re.compile(r"(?<![\d.])\d{11}(?![\d.])")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
MOBILE = re.compile(r"(?<![\d.\-/])5\d{2}(?: ?\d{2}){3}(?![\d\-.])")


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def _stub(api, route):
    """Replace the transport; `route` is a fixture name or a callable(url, json_body) -> text."""
    seen = []

    def fake(url, data=None, headers=None, retries=2, json_body=None, method=None):
        seen.append((url, json_body))
        return fx(route) if isinstance(route, str) else route(url, json_body)
    api._fetch = fake
    return seen


def _dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


# ══════════════════════════ fixtures are sanitised ══════════════════════════

def test_fixtures_hold_only_synthetic_personal_data():
    files = sorted(FIX.iterdir())
    assert len(files) >= 15
    for f in files:
        text = f.read_text(encoding="utf-8")
        for m in PN.finditer(text):
            assert m.group(0) == "00000000000", f"{f.name}: 11-digit number {m.group(0)[:3]}..."
        for m in EMAIL.finditer(text):
            assert m.group(0).endswith("@example.com"), f"{f.name}: e-mail left in the fixture"
        for m in MOBILE.finditer(text):
            assert re.sub(r"\D", "", m.group(0)) == "599000000", f"{f.name}: phone left in the fixture"
    for name in ("tcsa_permits.json", "tcsa_register.json"):
        for row in json.loads(fx(name))["data"]["result"]:
            assert any(s in row["requesterName"] for s in SYN_NAMES), name
            assert row["requesterId"] == "00000000-0000-0000-0000-000000000000"
    for f in json.loads(fx("tcsa_files.json"))["data"]:
        assert f["creatorId"] == "00000000-0000-0000-0000-000000000000"
        assert f["documentSignedUserFullName"] in (None, "ნიმუში მოხელე")
    assert "გიორგი ნიმუშაძე" in fx("eauction_lot_private.html")


# ══════════════════════════ helpers ══════════════════════════

def test_private_and_legal_entity_heuristics():
    assert pp._looks_private("გიორგი ნიმუშაძე")
    assert pp._looks_private("ნინო ნიმუშაძე-ნიმუშიძე")
    assert pp._looks_private("ნიმუშაძე გიორგი 00000000000")
    for org in ("ქალაქ ქუთაისის მერია", "შპს ნიმუში", "სს „ნიმუში ბანკი“", "აღსრულების ეროვნული ბიურო",
                "Sample Group LLC", "ა(ა)იპ ნიმუში", "სსიპ სახელმწიფო ქონების ეროვნული სააგენტო"):
        assert not pp._looks_private(org), org
        assert pp._looks_legal_entity(org), org
    assert not pp._looks_private("") and not pp._looks_legal_entity("გიორგი ნიმუშაძე")


def test_scrub_removes_contacts_and_masks_personal_numbers():
    text = "ნიმუშის ქ. 1, ტელ: 599 00 00 00, +995 599000000, test@example.com, პ/ნ 00000000000, ფართი 1181 კვ.მ"
    out = pp._scrub(text)
    assert "599" not in out and "@" not in out and "00000000000" not in out
    assert "1181" in out and "ნიმუშის ქ. 1" in out
    keep = pp._scrub(text, include_personal=True)
    assert "00000000000" in keep and "599" not in keep and "@" not in keep
    for safe in ("კოდი 03.05.22.549, 212600 ლარი, 2026 წელი", "საქმე 27223-2026, დოკუმენტი 50279-2026",
                 "საქარხნო ნომერი : 121224328", "LH 20/5t.-11,2m-A3", "ფართი 1181 კვ.მ, № 0038/2021"):
        assert pp._scrub(safe) == safe, safe


# ══════════════════════════ eauction.ge ══════════════════════════

def _ea(search="eauction_search.html"):
    api = EAuctionAPI(rate_limit=0)

    def route(url, body):
        if "/Home/Search/" in url:
            return fx(search)
        if "/Home/EntityView/1" in url:
            return fx("eauction_lot.html")
        if "/Home/EntityView/2" in url:
            return fx("eauction_lot_private.html")
        if "/Home/EntityView/" in url:
            return fx("eauction_lot_missing.html")
        return fx("eauction_home.html")
    return api, _stub(api, route)


def _pairs(url):
    path = url.split("/Home/Search/")[1]
    enc, page = path.rsplit("/", 1)
    return {p["key"]: p["value"] for p in EAuctionAPI._decode(enc)}, int(page)


def test_eauction_filters_are_read_from_the_home_page():
    api, seen = _ea()
    f = api.filters()
    assert {s["id"] for s in f["statuses"]} == {10, 18, 11, 13, 14}
    assert any(s["id"] == 9231 and "ქუთაის" in s["name"] for s in f["sellers"])
    assert any(c["id"] == 1017 and c["name"] == "ქუთაისი" for c in f["cities"])
    assert any(c["id"] == 97 for c in f["categories"]) and len(f["sale_types"]) >= 3
    assert f["source"] == "eauction.ge" and f["authority_level"] == 1 and f["warning"]["ka"]
    api.filters()
    assert len(seen) == 1                                   # cached


def test_eauction_filters_layout_change_is_an_error():
    api = EAuctionAPI(rate_limit=0)
    _stub(api, lambda url, body: "<html><body>maintenance</body></html>")
    assert api.filters()["error_code"] == "layout_changed"


def test_eauction_search_url_encoding_and_rows():
    api, seen = _ea()
    r = api.search(seller="9231", status="sold", page=2)
    pairs, page = _pairs(seen[-1][0])
    assert page == 2
    assert pairs == {"DtlSrchLotStatus": "11", "DtlSrchOrgID": "9231", "CategoryID": "0",
                     "ViewInResult": False, "DeepSearch": True}
    assert list(pairs)[-2:] == ["ViewInResult", "DeepSearch"]
    assert r["total"] == 626 and r["total_pages"] == 32 and r["page_size"] == 20 and r["has_more"]
    assert r["mode"] == "detailed" and len(r["items"]) == 3
    it = r["items"][0]
    assert it["lot_id"] == 1349783 and it["status"] == "Sold" and it["price"] == 212600.0
    assert it["auction_no"] == "18" and it["lot_no"] == "1" and it["number"] == "18FBP126"
    assert it["url"] == "https://eauction.ge/Home/EntityView/1349783" and it["category_id"] == 98
    assert "ნიკეას ქუჩა" in it["title"] and it["authority_level"] == 1 and it["source"] == "eauction.ge"
    assert "final sale" in r["price_note"] and r["warning"]["en"]


def test_eauction_long_filter_is_cut_into_250_char_segments():
    api, seen = _ea()
    api.search(name="ქალაქ ქუთაისში მდებარე მიწის ნაკვეთის პრივატიზებისათვის " * 3, status="all_finished")
    path = seen[-1][0].split("/Home/Search/")[1].rsplit("/", 1)[0]
    segs = path.split("/")
    assert len(segs) > 1 and all(len(s) <= 250 for s in segs)
    assert not set("+") & set(path)
    pairs, _ = _pairs(seen[-1][0])
    assert pairs["DtlSrchLotStatus"] == "18" and pairs["DtlSrchName"].startswith("ქალაქ ქუთაისში")


def test_eauction_names_resolve_to_ids_and_dates_convert():
    api, seen = _ea()
    api.search(seller="ქალაქ ქუთაისის მერია", city="ქუთაისი", category="97", price_from=1000,
               price_to="5000.5", ends_from="2026-11-01", ends_to="30.11.2026", auction_no="18", lot_no=1)
    pairs, page = _pairs(seen[-1][0])
    assert page == 1 and pairs["DtlSrchOrgID"] == "9231" and pairs["DtlSrchCityID"] == "1017"
    assert pairs["CategoryID"] == "97" and pairs["DtlSrchPriceFrom"] == "1000"
    assert pairs["DtlSrchPriceTo"] == "5000.5"
    assert pairs["DtlSrchLifeEndFrom"] == "01/11/2026" and pairs["DtlSrchLifeEndTo"] == "30/11/2026"
    assert pairs["DtlSrchAuctionNumber"] == "18" and pairs["DtlSrchLotNumber"] == "1"
    assert "DtlSrchLotStatus" not in pairs                  # no status = current lots (site default)


def test_eauction_quick_search_by_cadastral_code_and_address():
    api, seen = _ea()
    r = api.search(cadastral_code=" 03.05.22.549 ")
    pairs, _ = _pairs(seen[-1][0])
    assert pairs == {"CategoryID": "0", "SimpleSearchType": "1049", "SearchAll": "true",
                     "SortFild": "3", "SimpleSearchFild": "03.05.22.549"}
    assert r["mode"] == "quick"
    api.search(address="ნიკეას ქუჩა")
    pairs, _ = _pairs(seen[-1][0])
    assert pairs["SimpleSearchType"] == "1020" and pairs["SimpleSearchFild"] == "ნიკეას ქუჩა"


def test_eauction_search_validation_makes_no_request():
    api, seen = _ea()
    bad = [
        dict(), dict(page=0, seller="9231"), dict(cadastral_code="abc"),
        dict(cadastral_code="03.05.22.549", address="ნიკეას"),
        dict(cadastral_code="03.05.22.549", seller="9231"), dict(address="ნი"),
        dict(status="sold"),                                # bare finished status: the site refuses it too
        dict(seller="9231", status="weird"), dict(seller="9231", price_from=-1),
        dict(seller="9231", price_from=10, price_to=5), dict(seller="9231", ends_from="31/31/2026"),
        dict(seller="9231", ends_from="2026-02-01", ends_to="2026-01-01"),
        dict(seller="9231", ends_from="2025-01-01", ends_to="2026-06-01"),
        dict(seller="9231", auction_no="18a"), dict(name="ნი"),
    ]
    for kw in bad:
        r = api.search(**kw)
        assert r.get("error_code") == "bad_input" and r["warning"], kw
    assert seen == []


def test_eauction_unknown_or_ambiguous_seller():
    api, _ = _ea()
    assert api.search(seller="არარსებული გამყიდველი")["error_code"] == "bad_input"
    amb = api.search(seller="აღსრულების")
    assert amb["error_code"] == "ambiguous" and len(amb["candidates"]) > 1


def test_eauction_empty_result_and_errors_are_distinct():
    api, _ = _ea("eauction_search_empty.html")
    r = api.search(seller="9231", price_from=1, ends_from="2026-11-01")
    assert r["total"] == 0 and r["items"] == [] and "only one of the two" in r["note"]
    api = EAuctionAPI(rate_limit=0)
    _stub(api, lambda url, body: "ERROR: HTTP Error 500: Internal Server Error")
    assert api.search(seller="9231")["error_code"] == "site_error"
    _stub(api, lambda url, body: "<html>blocked</html>")
    assert api.search(seller="9231", status="sold")["error_code"] == "layout_changed"
    _stub(api, lambda url, body: "ERROR: <urlopen error timed out>")
    assert api.search(city="1017")["error_code"] == "network_error"


def test_eauction_lot_card_of_an_organisation():
    api, _ = _ea()
    lot = api.lot(1349783)
    assert lot["number"] == "18FBP126" and lot["auction_no"] == "18" and lot["lot_no"] == "1"
    assert lot["status"] == "Sold" and lot["status_ka"] == "გაყიდული"
    assert lot["starts"] == "2026-11-10T17:00" and lot["ends"] == "2026-11-25T17:00"
    assert lot["start_price"] == 212600.0 and lot["bid_step"] == 3000.0 and lot["deposit"] == 63780.0
    assert lot["final_price"] is None and "not published" in lot["final_price_note"]
    assert lot["seller"]["kind"] == "organisation" and lot["seller"]["name"] == "ქალაქ ქუთაისის მერია"
    assert lot["cadastral_code"] == "03.05.22.549" and lot["order_number"].startswith("ბ44")
    assert lot["city"] == "ქუთაისი" and "ნიკეას ქუჩა" in lot["address"] and "ნიკეას" in lot["title"]
    assert lot["attributes"]["მიწის ფართობი(მ²)"] == "1181"
    assert lot["files"] == [{"id": 2778765, "name": "ბ44. 442631338.pdf",
                             "url": "https://eauction.ge/Home/DownloadFile/?flId=2778765",
                             "pdf_url": "https://eauction.ge/Home/DownloadFile/?flId=2778765"}]
    assert lot["pdf_url"] == lot["files"][0]["url"] and lot["url"].endswith("/Home/EntityView/1349783")
    dump = _dump(lot)
    assert "599" not in dump and "ტელეფონ" not in dump and "phone" not in dump.lower()
    assert lot["warning"]["ka"] and lot["authority_level"] == 1 and "personal_data_warning" not in lot


def test_eauction_private_seller_is_withheld_by_default():
    api, _ = _ea()
    lot = api.lot(2)
    assert lot["seller"] == {"kind": "natural_person", "name": None, "withheld": True,
                             "note": lot["seller"]["note"]}
    dump = _dump(lot)
    assert "ნიმუშაძე" not in dump and "599" not in dump and "00000000000" not in dump
    assert "personal_data_warning" not in lot
    full = api.lot(2, include_personal=True)
    assert full["seller"]["name"] == "გიორგი ნიმუშაძე" and full["seller"]["kind"] == "natural_person"
    assert full["personal_data_warning"]["en"] and "00000000000" in full["title"]
    assert "599" not in _dump(full)                          # phones never, even on request


def test_eauction_lot_validation_and_not_found():
    api, seen = _ea()
    for bad in ("", "abc", "12/3", None, "1 OR 1"):
        assert api.lot(bad)["error_code"] == "bad_input"
    assert seen == []
    assert api.lot(999)["error_code"] == "not_found"


# ══════════════════════════ tcsa.gov.ge ══════════════════════════

def _tc(listing="tcsa_permits.json"):
    api = TcsaAPI(rate_limit=0)

    def route(url, body):
        if "GetAllCasePublic" in url:
            return fx(listing)
        if "GetPermitTypeTree" in url:
            return fx("tcsa_types.json")
        if "DictionaryTypeId=3" in url:
            return fx("tcsa_dict3.json")
        if "DictionaryTypeId=4" in url:
            return fx("tcsa_dict4.json")
        if "GetAllCaseSharedFileByCaseID?CaseId=21644" in url:
            return fx("tcsa_files.json")
        return fx("tcsa_not_found.json")
    return api, _stub(api, route)


def test_tcsa_default_rows_carry_no_personal_data():
    api, seen = _tc()
    r = api.permits_search()
    body = seen[-1][1]
    assert seen[-1][0] == "https://tcsa.gov.ge/api/GetAllCasePublic"
    assert body["page"] == 0 and body["pageSize"] == 20 and body["filter"] == []
    assert body["CreteByExpert"] is False and body["hideStatus"] == 1
    assert "MoveCaseToAgencyRegisterByExpert" not in body
    assert r["total"] == json.loads(fx("tcsa_permits.json"))["data"]["totalCount"]
    assert r["register"] == "agency_answers" and len(r["items"]) == 5 and "personal_data_warning" not in r
    dump = _dump(r)
    assert "გიორგი" not in dump and "ნინო" not in dump and "ნიმუშაძე" not in dump
    assert "00000000000" not in dump and "599000000" not in dump and "@" not in dump
    assert "requesterId" not in dump and "00000000-0000" not in dump
    first, second = r["items"][0], r["items"][1]
    assert first["applicant"] is None and first["applicant_withheld"] is True
    assert second["applicant"] == "შპს ნიმუში დეველოპმენტი" and second["applicant_kind"] == "legal_entity"
    assert first["details"]["ობიექტის დასახელება"] == "მრავალბინიანი საცხოვრებელი სახლი"
    assert first["details_withheld"] >= 4
    assert not any(re.search(r"ტელეფონ|ფოსტ|მისამართი|პირადი", k) for i in r["items"] for k in i["details"])
    # a company's name and 9-digit code are kept; a phone inside object text is cut out
    assert second["details"]["ნებართვის მაძიებელი/მფლობელი ორგანიზაცია"] == "შპს ნიმუში დეველოპმენტი"
    assert second["details"]["საიდენტიფიკაციო კოდი"] == "000000000"
    assert second["details"]["ფუნქციური დანიშნულება"] == "საცხოვრებელი, ტელ: [contact omitted]"
    assert first["url"] == f"https://tcsa.gov.ge/caseinfo?id={first['case_id']}"
    assert first["cadastral_codes"] == ["74.06.12.060"] and first["municipality"] == "ყაზბეგი"
    assert first["case_number"] == "27223-2026" and first["date"] == "2026-12-02"
    assert second["status"] == 17 and second["status_label"] == "გაგზავნილია"
    assert first["authority_level"] == 1 and first["source"] == "tcsa.gov.ge" and r["warning"]["ka"]


def test_tcsa_include_personal_gives_name_and_number_but_never_contacts():
    api, _ = _tc()
    r = api.permits_search(include_personal=True)
    first = r["items"][0]
    assert first["applicant"] == "გიორგი ნიმუშაძე" and first["match"] == "name_only"
    assert first["details"]["დამკვეთის გვარი"] == "ნიმუშაძე"
    assert first["details"]["დამკვეთის პირადი ნომერი"] == "00000000000"
    assert r["personal_data_warning"]["ka"]
    dump = _dump(r)
    assert "599000000" not in dump and "@" not in dump and "requesterId" not in dump
    assert not any(re.search(r"ტელეფონ|ფოსტ|მისამართი", k) for i in r["items"] for k in i["details"])


def test_tcsa_filters_are_sent_as_the_site_sends_them():
    api, seen = _tc()
    api.permits_search(case_no=" 27239 ", permit_type_id="7", region="აჭარა", city="რუსთავი",
                       cadastral_code="01.10.13", object_name="სასტუმრო", address="რუსთაველის",
                       date_from="01/11/2026", date_to="2026-11-15", page=3, limit=500, status="finished")
    body = seen[-1][1]
    assert body["page"] == 2 and body["pageSize"] == 50
    assert body["permitTypeId"] == 7 and body["cadastralCode"] == "01.10.13" and body["statuses"] == [3, 8, 10]
    assert body["sort"] == [{"fieldName": "CreateDate", "desc": True}]
    f = {(x["fieldName"], x.get("greaterDateTime")): x for x in body["filter"]}
    assert f[("caseNumber", False)]["stringValue"] == "27239"
    assert f[("ObjectName", False)]["stringValue"] == "სასტუმრო"
    assert f[("Address", False)]["stringValue"] == "რუსთაველის"
    assert f[("Region", False)]["stringValue"] == "-221-" and f[("City", False)]["stringValue"] == "-286-"
    assert f[("CreateDate", True)]["dateTimeValue"] == "2026-11-01T00:00:00.000Z"
    assert f[("CreateDate", False)]["dateTimeValue"] == "2026-11-16T00:00:00.000Z"   # inclusive end
    assert all(x["dynamic"] is False for x in body["filter"])


def test_tcsa_object_register_uses_the_register_flag():
    api, seen = _tc("tcsa_register.json")
    r = api.object_register(object_type_id=52, status="3")
    body = seen[-1][1]
    assert body["MoveCaseToAgencyRegisterByExpert"] is True and "CreteByExpert" not in body
    assert body["permitTypeId"] == 52 and body["statuses"] == [3]
    assert r["register"] == "object_register" and r["url"] == "https://tcsa.gov.ge/objectregistry"
    dump = _dump(r)
    assert "ნიმუშაძე" not in dump and "599000000" not in dump and "@" not in dump
    assert "00000000000" not in dump
    assert any("ობიექტის ტიპი" in i["details"] for i in r["items"])


def test_tcsa_validation_makes_no_request():
    api, seen = _tc()
    bad = [dict(page=0), dict(limit=0), dict(page="x"), dict(object_name="ა"), dict(address="აბ"),
           dict(date_from="2026-13-01"), dict(date_from="2026-02-01", date_to="2026-01-01"),
           dict(permit_type_id="seven"), dict(cadastral_code="not a code"), dict(status="maybe"),
           dict(status="99"), dict(case_no="x" * 50)]
    for kw in bad:
        r = api.permits_search(**kw)
        assert r.get("error_code") == "bad_input" and r["warning"], kw
    assert seen == []
    assert api.permits_search(city="არარსებული")["error_code"] == "bad_input"
    assert api.permits_search(city="ქ")["error_code"] == "ambiguous"


def test_tcsa_api_failure_is_an_error_not_an_empty_list():
    api = TcsaAPI(rate_limit=0)
    _stub(api, lambda url, body: '{"success":false,"errors":[{"code":0,"message":"boom"}],"data":null}')
    assert api.permits_search()["error_code"] == "api_error"
    _stub(api, lambda url, body: "<html>gateway</html>")
    assert api.permits_search()["error_code"] == "layout_changed"
    _stub(api, lambda url, body: "ERROR: HTTP Error 503: Service Unavailable")
    r = api.object_register()
    assert r["error_code"] == "http_error" and r["http_status"] == 503
    _stub(api, lambda url, body: '{"success":true,"errors":null,"data":{"items":[]}}')
    assert api.permits_search()["error_code"] == "layout_changed"


def test_tcsa_permit_types_and_regions():
    api, seen = _tc()
    t = api.permit_types()
    by_id = {n["id"]: n for n in t["items"]}
    assert by_id[1]["title"] == "მშენებლობის ნებართვა" and by_id[1]["parent_id"] is None
    assert by_id[1]["leaf"] is False
    leaf = next(n for n in t["items"] if n["leaf"] and n["path"].startswith("მშენებლობის ნებართვა > "))
    assert leaf["parent_id"] in by_id and " > " in leaf["path"]
    assert "icon" not in _dump(t) and t["total"] == len(t["items"])
    g = api.regions()
    assert {"id": 221, "name": "აჭარა"} in g["regions"] and len(g["regions"]) == 12
    assert {"id": 228, "name": "ბათუმი", "region_id": 221} in g["municipalities"]
    n = len(seen)
    api.permit_types(), api.regions()
    assert len(seen) == n                                   # cached


def test_tcsa_case_decisions_never_lists_an_applicant_upload():
    api, seen = _tc()
    r = api.case_decisions(21644)
    assert seen[-1][0].endswith("/api/GetAllCaseSharedFileByCaseID?CaseId=21644")
    raw = json.loads(fx("tcsa_files.json"))["data"]
    uploads = [f for f in raw if not f["internal"]]
    assert len(uploads) == 5
    titles = [i["title"] for i in r["items"]]
    assert titles == ["დანართი (რუკა)", "დახარვეზების აქტის დანართი", "ხარვეზის წერილი",
                      "წარმოების ვადის გაგრძელება", "უარი ნებართვაზე"]
    dump = _dump(r)
    for word in ("პირადობის", "მინდობილობა", "განცხადება", "არქიტექტურული", "საკადასტრო გეგმა",
                 "ბრძანების პროექტი", "საიდუმლო", "ნიმუში მოხელე"):
        assert word not in dump, word
    for f in uploads:
        assert str(f["id"]) not in {str(i["id"]) for i in r["items"]}
    assert r["other_files_withheld"] == len(raw) - 5 == 7    # 5 uploads + a draft + a secret file
    refusal = r["items"][-1]
    assert refusal["signed"] is True and refusal["number"] == "50407-2026" and refusal["date"] == "2026-11-17"
    assert refusal["pdf_url"].startswith("https://tcsa.gov.ge/api/Files/21644/") and "%E1%83" in refusal["pdf_url"]
    assert refusal["pdf_url"].endswith(".pdf") and refusal["case_url"] == "https://tcsa.gov.ge/caseinfo?id=21644"
    assert r["items"][0]["pdf_url"] is None and r["items"][0]["file_type"] == "jpg"
    assert r["total"] == 5 and r["authority_level"] == 1 and r["warning"]["en"]


def test_tcsa_agency_whitelist_is_strict():
    ok = {"internal": True, "documentType": 1, "isSecretDoc": None, "path": "http://tcsa.gov.ge/api/Files/1/a.pdf"}
    assert TcsaAPI._agency_issued(ok)
    for change in ({"internal": False}, {"internal": None}, {"internal": "true"}, {"documentType": 0},
                   {"documentType": None}, {"isSecretDoc": True}, {"path": ""}):
        assert not TcsaAPI._agency_issued(dict(ok, **change)), change
    api = TcsaAPI(rate_limit=0)
    assert api._file_url("http://evil.example/api/Files/1/a.pdf") is None
    assert api._file_url("http://tcsa.gov.ge/other/a.pdf") is None
    assert api._file_url("http://tcsa.gov.ge/api/Files/1/ბრძანება_x.pdf").startswith("https://tcsa.gov.ge/api/Files/1/%E1")


def test_tcsa_case_decisions_validation_and_not_found():
    api, seen = _tc()
    for bad in ("", "27223-2026", "abc", None):
        assert api.case_decisions(bad)["error_code"] == "bad_input"
    assert seen == []
    nf = api.case_decisions(99999999)
    assert nf["error_code"] == "not_found" and nf["url"].endswith("?id=99999999")


def test_tcsa_detail_verdicts():
    api = TcsaAPI(rate_limit=0)
    v = api._detail_verdict
    assert v("ობიექტის დასახელება", "ლიფტი", False) == "keep"              # "დასახელება" is not a name key
    assert v("ობიექტის საიდენტიფიკაციო მონაცემები", "საქ № 1", False) == "keep"
    assert v("დამკვეთის სახელი", "გიორგი", False) == "drop"
    assert v("დამკვეთის სახელი", "გიორგი", True) == "raw"
    assert v("დამკვეთის სახელი", "შპს ნიმუში", False) == "raw"
    assert v("დამკვეთის პირადი ნომერი", "00000000000", False) == "drop"
    assert v("დამკვეთის პირადი ნომერი", "000000000", False) == "drop"       # a "personal" key never leaks
    assert v("ობიექტის მფლობელის საიდენტიფიკაციო კოდი", "000000000", False) == "raw"
    assert v("ობიექტის მფლობელის საიდენტიფიკაციო კოდი", "00000000000", False) == "drop"
    for key in ("ობიექტის მფლობელის საკონტაქტო ტელეფონი", "საკონტაქტო ელ-ფოსტა",
                "დამკვეთის იურიდიული მისამართი", "ობიექტის მფლობელის ფაქტიური მისამართი"):
        assert v(key, "x", True) == "drop", key
    assert v("შენიშვნა", "დაუკავშირდით: test@example.com", True) == "drop"


# ══════════════════════════ kutaisi.gov.ge ══════════════════════════

def _ku(name="kutaisi_search.html"):
    api = KutaisiDocumentsAPI(rate_limit=0)
    return api, _stub(api, name)


def test_kutaisi_search_rows_and_query():
    api, seen = _ku()
    r = api.search(doc_type="21", body="council", number="113", date="26.11.2026", page=2)
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(seen[-1][0]).query, keep_blank_values=True))
    assert q == {"document_type": "21", "document_mimgebi": "17", "gancxadebis_nomeri": "113",
                 "migebis_tarigi": "2026-11-26", "page": "2"}
    assert len(r["items"]) == 4 and r["total"] is None and r["total_pages"] == 52 and r["has_more"]
    it = r["items"][0]
    assert it["pdf_url"].startswith("https://kutaisi.gov.ge/public/files/") and it["pdf_url"].endswith(".pdf")
    assert it["url"] == it["pdf_url"] and it["doc_type"] == "განკარგულება"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", it["date"]) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", it["published"])
    assert it["issuer"] == "ქუთაისის საკრებულო" and it["number"].isdigit() and "ქუთაისის" in it["title"]
    assert it["authority_level"] == 1 and it["kind"] == "municipality" and it["source"] == "kutaisi.gov.ge"
    assert r["warning"]["ka"]


def test_kutaisi_names_resolve_through_the_live_form():
    api, seen = _ku()
    t = api.types()
    assert {"id": "21", "name": "განკარგულება"} in t["doc_types"]
    assert {"id": "17", "name": "ქუთაისის საკრებულო"} in t["bodies"]
    assert not any(x["id"] == "ALL" for x in t["doc_types"])
    api.search(doc_type="დადგენილება", body="city_hall")
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(seen[-1][0]).query, keep_blank_values=True))
    assert q["document_type"] == "28" and q["document_mimgebi"] == "23" and q["page"] == "1"
    assert api.search(doc_type="არარსებული ტიპი")["error_code"] == "bad_input"
    assert api.search(body="parliament")["error_code"] == "bad_input"


def test_kutaisi_empty_page_validation_and_layout_change():
    api, _ = _ku("kutaisi_empty.html")
    r = api.search(doc_type="21", number="99999")
    assert r["items"] == [] and "nothing matches" in r["note"] and r["has_more"] is False
    api, seen = _ku()
    for kw in (dict(page=0), dict(date="2026-99-01"), dict(number="1" * 40)):
        assert api.search(**kw)["error_code"] == "bad_input"
    assert seen == []
    _stub(api, lambda url, body: "<html>maintenance</html>")
    assert api.search(doc_type="24")["error_code"] == "layout_changed"
    _stub(api, lambda url, body: "ERROR: HTTP Error 502: Bad Gateway")
    assert api.search(doc_type="28")["error_code"] == "http_error"


def test_kutaisi_us_dates():
    assert KutaisiDocumentsAPI._us_date("11/26/2026") == "2026-11-26"
    assert KutaisiDocumentsAPI._us_date("n/a") == "n/a"


def test_kutaisi_council_sessions_list_host_lock_and_pagination():
    api = KutaisiDocumentsAPI(rate_limit=0)
    seen = _stub(api, "kutaisi_sessions.html")
    r = api.council_sessions()
    assert "error" not in r, r
    assert seen == [("https://kutaisi.gov.ge/sakrebulos_sxdomebi", None)]
    assert r["source"] == "kutaisi.gov.ge" and r["kind"] == "municipality"
    assert r["page"] == 1 and r["total_pages"] == 19 and r["has_more"] is True
    assert r["count"] == 2 and r["total"] is None
    assert [i["id"] for i in r["items"]] == ["117", "118"]
    it = r["items"][0]
    assert it["title"] == "საკრებულოს კომისიის გაერთიანებული სხდომა"
    assert it["date"] == "2026-11-20" and it["doc_type"] == "council session"
    assert it["url"] == "https://kutaisi.gov.ge/open_sakrebulos_sxdomebi/117"
    assert it["authority_level"] == 1 and r["warning"]["ka"]
    # off-host block (id 999) and the sidebar popular post (id 50) are excluded
    assert all("evil.example" not in i["url"] for i in r["items"])
    assert "50" not in {i["id"] for i in r["items"]}
    assert "free-text search" in r["note"]

    api.council_sessions(page=2)
    assert seen[-1][0] == "https://kutaisi.gov.ge/sakrebulos_sxdomebi?page=2"
    n = len(seen)
    for kw in (dict(page=0), dict(page=True), dict(page="2"), dict(page=1.5)):
        assert api.council_sessions(**kw)["error_code"] == "bad_input", kw
    assert len(seen) == n

    api2 = KutaisiDocumentsAPI(rate_limit=0)
    _stub(api2, lambda url, body: "<html>maintenance</html>")
    assert api2.council_sessions()["error_code"] == "layout_changed"
    api3 = KutaisiDocumentsAPI(rate_limit=0)
    _stub(api3, lambda url, body: "ERROR: HTTP Error 502: Bad Gateway")
    assert api3.council_sessions()["error_code"] == "http_error"


def test_kutaisi_council_session_detail_agenda_pdfs_host_lock_and_validation():
    api = KutaisiDocumentsAPI(rate_limit=0)
    seen = _stub(api, "kutaisi_session.html")
    r = api.council_session(117)
    assert "error" not in r, r
    assert seen == [("https://kutaisi.gov.ge/open_sakrebulos_sxdomebi/117", None)]
    assert r["session_id"] == "117"
    assert r["title"] == "საკრებულოს კომისიის გაერთიანებული სხდომა"
    assert r["date"] == "2026-11-20"
    assert "დღის წესრიგი:" in r["agenda"]
    assert "ნიმუშის საკითხი" in r["agenda"]
    assert r["url"] == "https://kutaisi.gov.ge/open_sakrebulos_sxdomebi/117"
    assert r["source_url"] == r["url"] and r["source"] == "kutaisi.gov.ge"
    assert r["warning"]["en"]
    docs = r["documents"]
    assert [d["title"] for d in docs] == ["კომისიის სხდომა", "დანართი"]
    assert docs[0]["url"] == (
        "https://kutaisi.gov.ge/public/storage/sakrebulosSxdomebiDocuments/syn-doc-1.pdf")
    assert docs[1]["url"].endswith("syn-doc-2.PDF")
    for d in docs:
        u = urllib.parse.urlsplit(d["url"])
        assert u.hostname == "kutaisi.gov.ge" and u.path.startswith("/public/storage/")
        assert u.path.lower().endswith(".pdf")
    # nav PDF (Gegma), image, external PDF and non-PDF links are excluded
    assert not any(("Gegma" in d["url"] or "img.jpg" in d["url"]
                    or "evil.example" in d["url"] or "searchDocument" in d["url"])
                   for d in docs)

    # cached by canonical numeric id
    api.council_session("117")
    assert len(seen) == 1
    for bad in ("abc", "../117", "", None, True, 0, "000", "117/extra",
                "100000000000"):
        err = api.council_session(bad)
        assert err["error_code"] == "bad_input", bad
    assert len(seen) == 1

    api2 = KutaisiDocumentsAPI(rate_limit=0)
    _stub(api2, lambda url, body: "ERROR: HTTP Error 404: Not Found")
    err = api2.council_session(117)
    assert err["error_code"] == "http_error" and err["http_status"] == 404
    api3 = KutaisiDocumentsAPI(rate_limit=0)
    _stub(api3, lambda url, body: "<html>maintenance</html>")
    assert api3.council_session(117)["error_code"] == "layout_changed"
    api4 = KutaisiDocumentsAPI(rate_limit=0)
    _stub(api4, lambda url, body: '<div class="blogs-detail"><h3>სათაური</h3></div>')
    assert api4.council_session(117)["error_code"] == "layout_changed"


def test_kutaisi_session_host_lock_helper_and_fixtures_have_no_pii():
    assert KutaisiDocumentsAPI._session_href(
        "https://kutaisi.gov.ge/open_sakrebulos_sxdomebi/117",
        "https://kutaisi.gov.ge/sakrebulos_sxdomebi") == (
        "https://kutaisi.gov.ge/open_sakrebulos_sxdomebi/117")
    assert KutaisiDocumentsAPI._session_href(
        "/open_sakrebulos_sxdomebi/118", "https://kutaisi.gov.ge/sakrebulos_sxdomebi") == (
        "https://kutaisi.gov.ge/open_sakrebulos_sxdomebi/118")
    for other in ("https://evil.example/open_sakrebulos_sxdomebi/1",
                  "javascript:alert(1)", "//evil.example/x",
                  "ftp://kutaisi.gov.ge/open_sakrebulos_sxdomebi/1"):
        assert KutaisiDocumentsAPI._session_href(other, "https://kutaisi.gov.ge/") is None
    for name in ("kutaisi_sessions.html", "kutaisi_session.html"):
        text = fx(name)
        assert not PN.search(text) and not EMAIL.search(text) and not MOBILE.search(text)


# ══════════════════════════ poti.gov.ge ══════════════════════════

def _po(status=200, headers=None, name="poti_media.json", text=None):
    api = PotiDocumentsAPI(rate_limit=0)
    seen = []

    def fake(url):
        seen.append(url)
        return status, headers if headers is not None else {"X-WP-Total": "554", "X-WP-TotalPages": "185"}, \
            text if text is not None else fx(name)
    api._get_h = fake
    return api, seen


def test_poti_pdf_search():
    api, seen = _po()
    r = api.search("განკარგულება", page=2, limit=3)
    u = urllib.parse.urlparse(seen[-1])
    q = dict(urllib.parse.parse_qsl(u.query))
    assert u.path == "/wp-json/wp/v2/media" and q["mime_type"] == "application/pdf"
    assert q["search"] == "განკარგულება" and q["per_page"] == "3" and q["page"] == "2"
    assert r["total"] == 554 and r["total_pages"] == 185 and r["has_more"] and len(r["items"]) == 3
    it = r["items"][0]
    assert it["title"] == "განკარგულება – პრივატიზაცია 24.11.2026" and it["date"] == "2026-11-25"
    assert it["pdf_url"].startswith("https://poti.gov.ge/wp-content/uploads/2026/11/")
    assert it["pdf_url"].endswith(".pdf") and it["url"] == it["pdf_url"] and it["parent_post_id"] == 1179
    assert it["authority_level"] == 1 and it["source"] == "poti.gov.ge" and r["warning"]["en"]
    assert "not the text inside the PDFs" in r["note"]


def test_poti_page_search_and_limit_cap():
    api, seen = _po(headers={"x-wp-total": "8", "x-wp-totalpages": "4"}, name="poti_pages.json")
    r = api.search("განკარგულება", limit=500, kind="page")
    u = urllib.parse.urlparse(seen[-1])
    assert u.path == "/wp-json/wp/v2/pages" and "per_page=50" in u.query and "mime_type" not in u.query
    assert r["total"] == 8 and r["result_kind"] == "page" and len(r["items"]) == 2
    it = r["items"][0]
    assert it["url"].startswith("https://poti.gov.ge/") and it["pdf_url"] is None and it["doc_type"] == "page"
    assert it["title"] and "<" not in it["excerpt"] and len(it["excerpt"]) <= 500


def test_poti_no_match_errors_and_validation():
    api, _ = _po(headers={"X-WP-Total": "0", "X-WP-TotalPages": "0"}, text="[]")
    r = api.search("zzzqqq")
    assert r["total"] == 0 and r["items"] == [] and r["has_more"] is False
    api, seen = _po()
    for kw in (dict(query=""), dict(query="ა"), dict(query="აბ", kind="doc"), dict(query="აბ", page=0),
               dict(query="აბ", limit="x")):
        assert api.search(**kw)["error_code"] == "bad_input"
    assert seen == []
    api, _ = _po(status=400, text='{"code":"rest_post_invalid_page_number","message":"x"}')
    assert api.search("განკარგულება", page=999)["error_code"] == "bad_input"
    api, _ = _po(status=403, text="forbidden")
    r = api.search("განკარგულება")
    assert r["error_code"] == "http_error" and r["http_status"] == 403
    api, _ = _po(status=0, text="ERROR: timed out")
    assert api.search("განკარგულება")["error_code"] == "network_error"
    api, _ = _po(text="<html>challenge</html>")
    assert api.search("განკარგულება")["error_code"] == "layout_changed"


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _harness import run
    run(globals())
