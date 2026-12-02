"""Offline tests for the SARAS wrappers: registries_api.AuditorRegistryAPI (filters, auditor(),
firm sections, cities) and saras_api.py (notices, certified accountants, AML registers, FAQ,
documents, news).

Fixtures under tests/fixtures/saras/ are captured saras.gov.ge pages (2026-12-03), trimmed to the
content column; personal numbers in amlfirm_64.html are replaced by fake ones. No network I/O:
every test stubs `_fetch`. Run from the repo root:

    uv run python tests/test_saras.py
    uvx pytest -q tests/test_saras.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from registries_api import WARNING, AuditorRegistryAPI  # noqa: E402
from saras_api import SarasGuidanceAPI, SarasRegistersAPI  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "saras"
E500 = "ERROR: HTTP Error 500: Internal Server Error"


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def stub(api, routes):
    """routes: [(url substring, fixture name or 'ERROR…')] — first match wins; logs every URL."""
    calls = []

    def fetch(url, *a, **k):
        calls.append(url)
        for key, name in routes:
            if key in url:
                return name if name.startswith("ERROR") else fx(name)
        raise AssertionError(f"unexpected URL {url}")
    api._fetch = fetch
    return calls


# ── public notices ──────────────────────────────────────────────

def notices_api():
    api = SarasRegistersAPI()
    calls = stub(api, [("Message/Details/60", "message_detail_60.html"), ("Message/Details/", E500),
                       ("page=7", "message_page7_past_end.html"), ("page=2", "message_page2.html"),
                       ("SearchIDCode=", "message_regno_301977.html"),
                       ("SelectedMessageType=4", "message_type4.html"), ("/ka/Message", "message_list.html")])
    return api, calls


def test_notices_list_parses_rows_dates_and_subjects():
    api, calls = notices_api()
    r = api.public_notices()
    assert len(r["items"]) == 10 and r["last_page"] == 2 and r["total"] is None
    first = r["items"][0]
    assert first == {"name": "შპს ცერცვაძე და კომპანია", "reg_no": "SARAS-F-301977", "subject": "audit_firm",
                     "published_on": "2026-12-01", "served_on": "2026-12-11", "document_type": "წერილი",
                     "document_type_en": "letter", "detail_id": 61,
                     "detail_url": "https://saras.gov.ge/ka/Message/Details/61", "match": "name_only"}
    persons = [i for i in r["items"] if i["subject"] == "auditor"]
    assert persons and all(i["match"] == "name_only" for i in persons)
    assert "NOT an archive" in r["not_an_archive"] and "22¹(4)" in r["served_on_note"]
    assert "3311504" in r["legal_basis"] and "SUBSTRING" in r["reg_no_note"]
    assert "scanned" in r["files_note"] and r["warning"] == WARNING
    assert calls == ["https://saras.gov.ge/ka/Message?page=1"]


def test_notices_filters_are_sent_and_validated():
    api, calls = notices_api()
    r = api.public_notices(kind="order")
    assert "SelectedMessageType=4" in calls[-1] and {i["document_type_en"] for i in r["items"]} == {"order"}
    r = api.public_notices(reg_no="saras-f-301977")
    assert "SearchIDCode=SARAS-F-301977" in calls[-1] and len(r["items"]) == 3
    r = api.public_notices(name="აუდიტ", kind="ჯარიმა")
    assert "SelectedMessageType=1" in calls[-1] and "identity_warning" in r
    n = len(calls)
    for bad in (dict(kind="sanction"), dict(reg_no="<x>"), dict(page=0), dict(page=True)):
        assert "error" in api.public_notices(**bad) and len(calls) == n, bad


def test_notices_page_past_end_is_an_error_naming_the_last_page():
    api, _ = notices_api()
    r = api.public_notices(page=7)
    assert r["error"] == "page 7 is beyond the last page (2) for this filter"
    r = api.public_notices(page=2)
    assert r["last_page"] == 2 and r["items"][0]["detail_id"] == 51


def test_notice_detail_and_removed_notice():
    api, _ = notices_api()
    d = api.public_notice(60)
    assert d["reg_no"] == "SARAS-F-310711" and d["published_on"] == "2026-10-28"
    assert d["served_on"] == "2026-11-07" and d["document_type_en"] == "fine"
    assert d["files"] == [{"name": "შპს აუდიტ სტანდარტი.pdf", "role": "მთავარი",
                           "url": "https://saras.gov.ge/ka/Message/Download/81", "scanned_pdf_likely": True}]
    gone = api.public_notice(1)
    assert "HTTP 500" in gone["error"] and "not an archive" in gone["error"] and gone["warning"] == WARNING
    assert "error" in api.public_notice(0) and "error" in api.public_notice("60")


# ── certified accountants / AML registers ───────────────────────

def registers_api():
    api = SarasRegistersAPI()
    calls = stub(api, [("DetailsFully/151", "certacc_detail_151.html"), ("DetailsFully/", E500),
                       ("page=99", "certacc_page99.html"), ("page=120", "certacc_page120.html"),
                       ("CertifiedAccountant", "certacc_list.html"),
                       ("AmlFirms/DetailsInfo/64", "amlfirm_64.html"), ("AmlFirms/DetailsInfo/", E500),
                       ("AmlFirms?IdentificationNumber", "amlfirms_by_code.html"), ("AmlFirms", "amlfirms_list.html"),
                       ("Aml?Lastname", "aml_lastname.html"), ("/ka/Aml", "aml_list.html")])
    return api, calls


def test_certified_accountants_list_has_no_total_but_a_last_page():
    api, calls = registers_api()
    r = api.certified_accountants(last_name="აბაიაძე", certificate_number="6/164")
    assert "Lastname=" in calls[-1] and "CertificateNumber=6%2F164" in calls[-1]
    assert r["total"] is None and r["last_page"] == 99 and "upper bound" in r["total_note"]
    assert r["items"][1] == {"certificate_number": "6/164", "first_name": "მიხეილ", "last_name": "აბაიაძე",
                             "workplace": "შპს მოორ ეიბისი", "detail_id": 151,
                             "detail_url": "https://saras.gov.ge/ka/CertifiedAccountant/DetailsFully/151",
                             "match": "name_only"}
    assert api.certified_accountants(page=99)["items"]
    assert api.certified_accountants(page=120)["error"] == "page 120 is beyond the last page (99) for this filter"


def test_certified_accountant_detail_withholds_phones():
    api, _ = registers_api()
    d = api.certified_accountant(151)
    assert d["fields"]["სერტიფიკატის ნომერი"] == "6/164"
    assert d["workplaces"][0]["id_code"] == "206331691" and "phone" not in d["workplaces"][0]
    assert d["continuing_education"][0] == {"year": "2017", "organisation": "საქართველოს პროფესიონალ ბუღალტერთა და "
                                            "აუდიტორთა ფედერაცია", "programme_number": "SARAS-CPD-001/17",
                                            "start": "2017-10-16", "end": "2017-10-27"}
    assert "+995" not in str(d)
    assert "HTTP 500" in api.certified_accountant(9)["error"]


def test_aml_accountants_use_the_site_total_and_never_fetch_details():
    api, calls = registers_api()
    r = api.aml_accountants()
    assert r["total"] == 251 and r["last_page"] == 26 and len(r["items"]) == 10
    assert r["items"][0] == {"registration_number": "SARAS-APPS-173208", "last_name": "აბაიძე",
                             "first_name": "მარიამ", "register_id": 209, "match": "name_only"}
    r = api.aml_accountants(last_name="აბა")
    assert r["total"] == 3 and r["complete"] is True
    assert not [c for c in calls if "DetailsInfo" in c]
    assert "@" not in str(r)


def test_aml_firms_and_firm_detail():
    api, calls = registers_api()
    r = api.aml_firms(id_code="404522600")
    assert r["total"] == 1 and r["items"][0]["match"] == "id_confirmed" and r["items"][0]["detail_id"] == 178
    r = api.aml_firms()
    assert r["total"] == 420 and r["items"][0]["match"] == "name_only"
    assert "error" in api.aml_firms(id_code="12345")
    d = api.aml_firm(64)
    assert d["fields"]["საიდენტიფიკაციო ნომერი"] == "400237962"
    assert [m["id_number_as_published"] for m in d["managers"]] == ["1000000001", "1000000002"]
    assert d["partners"] == [] and "as the SARAS register" in d["personal_numbers_note"]
    assert "HTTP 500" in api.aml_firm(5)["error"]


def test_personal_numbers_can_be_masked_in_one_place(monkeypatch):
    api, _ = registers_api()
    monkeypatch.setattr(SarasRegistersAPI, "MASK_PERSONAL_NUMBERS", True)
    d = api.aml_firm(64)
    assert [m["id_number_as_published"] for m in d["managers"]] == ["100*****01", "100*****02"]


# ── auditor registry (registries_api.AuditorRegistryAPI) ────────

def auditor_api():
    api = AuditorRegistryAPI()
    routes = [(f"/{t}/151", f"auditor_151_{t.lower()}.html") for t in
              ("PersonalInfo", "WorkPlace", "Connection", "Registration", "ProfOrganisation")]
    routes += [("Auditors/Quality/151", "auditor_151_quality.html"),
               ("Auditors/Sanctions/151", "auditor_151_sanctions.html"),
               ("Auditors/Sanctions/586", "auditor_586_sanctions.html"), ("Auditors/PersonalInfo/", E500),
               ("Companies/Info/279", "company_279_info.html"),
               ("EmployedAuditors/279", "company_279_employedauditors.html"),
               ("Owners/279", "company_279_owners.html"), ("Insurance/279", "company_279_insurance.html"),
               ("Incomes/279", "company_279_incomes.html"), ("Employee/279", "company_279_employee.html"),
               ("Companies/Quality/279", "company_279_quality.html"),
               ("Companies/Sanctions/279", "company_202_sanctions.html"),
               ("DealPartners?", "dealpartners_303.html"), ("DealPartnersAuthority", "dealpartnersauthority_1754.html"),
               ("Companies/Info/", E500),
               ("/ka/Companies?", "companies_pie.html"), ("/ka/Auditors?", "auditors_workingplace.html"),
               ("/ka/Auditors", "auditors_list.html")]
    return api, stub(api, routes)


def test_cities_are_read_from_the_form_and_cached():
    api, calls = auditor_api()
    r = api.cities()
    assert r["items"][:2] == [{"id": 1, "name": "თბილისი"}, {"id": 2, "name": "ბათუმი"}] and r["total"] > 50
    api.cities()
    assert calls == ["https://saras.gov.ge/ka/Auditors"]


def test_new_search_filters_are_sent_and_old_positional_calls_still_work():
    api, calls = auditor_api()
    r = api.auditors("", 1, working_place="მოორ", city_id=1, statutory=True, monitored=True)
    url = calls[-1]
    for part in ("WorkingPlace=", "CityId=1", "Statutory=true", "HasQualityControl=true", "page=1"):
        assert part in url, part
    assert "NonStatutory" not in url and r["total"] == 5 and r["items"][0]["detail_id"] == 151
    r = api.firms("", "", 1, pie_authority=True, monitored=True, under_review=True)
    url = calls[-1]
    for part in ("IsAuthority=true", "HasQaulityControl=true", "WorkingProcess=true"):
        assert part in url, part
    assert r["total"] == 15 and r["last_page"] == 2 and r["filters"]["IsAuthority"] == "true"
    n = len(calls)
    for bad in (dict(city_id="Tbilisi"), dict(city_id=0.5), dict(statutory="yes")):
        assert "error" in api.firms(**bad) and "error" in api.auditors(**bad), bad
    assert len(calls) == n


def test_auditor_profile_withholds_street_addresses_and_links_firms():
    api, calls = auditor_api()
    d = api.auditor(151)
    assert d["sections"] == ["personal", "workplace", "connection", "sanctions"] and len(calls) == 4
    assert d["fields"]["ფაქტობრივი მისამართი (ქალაქი)"] == "თბილისი"
    assert "მარჯანიშვილი" not in str(d["fields"]) and "withheld" in d["address_note"]
    assert d["workplace"][0]["rows"][0]["website"] == "http://www.moore-georgia.ge"
    assert [g["rows"][0]["firm_detail_id"] for g in d["connection"][:2]] == [42, 42]
    assert len(d["connection"]) == 3 and d["connection"][2]["rows"] == []     # empty row dropped
    assert d["sanctions"] == [] and d["match"] == "name_only"
    s = api.auditor(586, sections=["sanctions"])
    assert s["sanctions"][1] == {"date": "14.06.2024", "sanction": "ჯარიმა",
                                 "file": "https://saras.gov.ge/ka/Base/DownloadFile/145", "appeal_info": ""}
    assert "HTTP 500" in api.auditor(9)["error"]
    assert "unknown section" in api.auditor(151, sections="owners")["error"]


def test_firm_default_sections_keep_the_old_shape():
    api, calls = auditor_api()
    d = api.firm(279)
    assert set(d) >= {"detail_id", "fields", "sanctions", "sanctions_count", "complete", "source_url"}
    assert len(calls) == 2 and d["fields"]["სარეგისტრაციო ნომერი"] == "SARAS-F-374635"
    assert d["sanctions"][0] == {"date": "14.06.2024", "sanction": "ჯარიმა",
                                 "file": "https://saras.gov.ge/ka/Base/DownloadFileComp/1348", "appeal_info": ""}
    assert "HTTP 500" in api.firm(9)["error"]


def test_firm_optional_sections_and_quality_details():
    api, calls = auditor_api()
    d = api.firm(279, sections="employed_auditors,owners,insurance,incomes,employees,quality")
    assert "fields" not in d
    assert d["insurance"] == [{"insurer": 'სს "სადაზღვევო კომპანია ჯი პი აი ჰოლდინგი"', "period_start": "05.02.2026",
                               "period_end": "04.02.2027", "sum_insured": "1,000,000"}]
    assert d["owners"] == [{"owner": "მარინე ლომიძე", "share": "100%", "votes": "1"}]
    assert d["employed_auditors"][0]["engagement_partner"] == "კი"
    assert d["incomes"][0]["rows"][2] == ["ჯამი:", "135,542", "24,441", "78,560"]   # unclosed <tr> rows
    assert d["employees"][0]["rows"][-1] == ["ჯამი:", "12", "12", "10"]
    q = d["quality"]
    assert [r["kind"] for r in q["results"]] == ["monitoring_result", "authority_assignment", "authority_assignment"]
    assert len(q["details"]) == 3 and q["details_capped"] is False
    assert "მონიტორინგი ვერ განხორციელდა" in q["details"][0]["firm_result"]["შენიშვნა"]
    assert q["details"][2]["engagement_partners"][0]["name"] == "მარინე ლომიძე"


def test_quality_details_are_capped(monkeypatch):
    api, calls = auditor_api()
    monkeypatch.setattr(AuditorRegistryAPI, "QUALITY_DETAIL_CAP", 1)
    q = api.firm(279, sections=["quality"])["quality"]
    assert len(q["details"]) == 1 and q["details_capped"] is True
    assert len([c for c in calls if "DealPartners" in c]) == 1


def test_helpers():
    assert AuditorRegistryAPI._city("საქართველო, ქ. თბილისი, დიდუბის რაიონი") == "თბილისი"
    assert AuditorRegistryAPI._city("ტბელ აბუსერიძის ქ., 18, ბ.17") is None
    assert AuditorRegistryAPI._iso("06.07.2020 00:00:00") == "2020-07-06"
    assert AuditorRegistryAPI._iso("28-10-2026") == "2026-10-28"
    assert AuditorRegistryAPI._sections("all", AuditorRegistryAPI.FIRM_SECTIONS, ())[0] == \
        tuple(AuditorRegistryAPI.FIRM_SECTIONS)


# ── guidance: FAQ, documents, news ──────────────────────────────

def guidance_api():
    api = SarasGuidanceAPI()
    calls = stub(api, [("Faq", "faq.html"), ("Supervision", "doc_supervision.html"),
                       ("FinAudit", "doc_finaudit.html"), ("/ka/Ifrs", "doc_ifrs.html"),
                       ("Legislation", "doc_legislation.html"), ("YearlyReports", "doc_yearly_reports.html"),
                       ("CertificateProgram", "doc_certificate_program.html"),
                       ("ContinuingEducation", "doc_continuing_2024.html"), ("Vacancy", "doc_vacancy.html"),
                       ("Council", "doc_council.html"), ("FilesList/15", "publicinfo_15.html"),
                       ("FilesList/16", "publicinfo_16_empty.html"), ("PublicInfo", "publicinfo_index.html"),
                       ("str=", "news_search_audit.html"), ("AllNews", "news_list.html"),
                       ("News/Detail/2874", "news_detail_2874.html"), ("News/Detail/", E500)])
    return api, calls


def test_faq_is_deduplicated_searchable_and_cached():
    api, calls = guidance_api()
    r = api.faq(limit=100)
    assert r["faq_size"] == 63 and r["total"] == 63          # the fixture repeats a tab: deduplicated
    assert {i["topic"] for i in r["items"]} == {"audit", "reporting", "accountants", "aml_cft"}
    hit = api.faq("ანგარიშგების წარდგენის ვადა")
    assert hit["items"][0]["id"] == 194 and "1 ოქტომბრისა" in hit["items"][0]["answer"]
    assert hit["items"][0]["url"] == "https://saras.gov.ge/ka/Faq#194"
    assert api.faq(topic="aml_cft", limit=100)["total"] == 18
    assert calls == ["https://saras.gov.ge/ka/Faq"]
    assert "error" in api.faq(topic="tax") and "error" in api.faq(limit=0)
    assert r["authority_level"] == 1 and "not legally binding" in r["binding"]


def test_sections_list_every_documents_key():
    api, _ = guidance_api()
    keys = [i["section"] for i in api.sections()["items"]]
    assert keys == list(SarasGuidanceAPI.SECTIONS)
    for k in ("isa", "ifrs", "certificate_programmes", "examination_process", "continuing_education",
              "public_info", "vacancies", "council", "management", "forms", "esrs"):
        assert k in keys, k
    assert "error" in api.documents("nope")


def test_documents_link_pages_group_items_and_flag_copyright():
    api, _ = guidance_api()
    isa = api.documents("isa")
    assert isa["total"] == 59 and "copyright" in isa["copyright_note"].lower()
    assert isa["items"][0] == {"group": "200-299 ზოგადი პრინციპები და პასუხისმგებლობები",
                               "title": "ასს 200 - დამოუკიდებელი აუდიტორის საერთო მიზნები და აუდიტის ჩატარება "
                                        "აუდიტის საერთაშორისო სტანდარტების შესაბამისად",
                               "url": "https://saras.gov.ge/ka/FinAudit/Pdf/1103", "kind": "file"}
    sup = api.documents("audit_supervision")
    assert any(i["kind"] == "matsne" for i in sup["items"]) and "copyright_note" in sup
    leg = api.documents("legislation")
    assert leg["total"] == 4 and leg["items"][0]["kind"] == "pdf" and "copyright_note" not in leg
    ar = api.documents("annual_reports")
    assert ar["items"][0]["title"] == "SARAS AR25 GE.pdf"                    # untitled link → file name
    council = api.documents("council")
    assert council["items"][0]["title"] == "ცოტნე ყავლაშვილი"


def test_documents_tables_year_and_public_info_groups():
    api, calls = guidance_api()
    cp = api.documents("certificate_programmes")
    assert cp["total"] == 2 and cp["items"][0]["row"]["სარეგისტრაციო N"] == "SARAS-IPD-0004"
    ce = api.documents("continuing_education", year=2024)
    assert "year=2024" in calls[-1] and ce["year"] == 2024
    assert ce["items"] and all(i.get("year") in (None, "2024") for i in ce["items"])
    assert "error" in api.documents("isa", year=2024) and "error" in api.documents("continuing_education", year="x")
    idx = api.documents("public_info")
    assert idx["items"][0] == {"group_id": 22, "number": "1.1", "title": "სამსახურის სტრუქტურა და ფუნქციების აღწერა",
                               "update_frequency": "განახლებადია ცვლილების შემთხვევაში",
                               "category": "1. ზოგადი ინფორმაცია სამსახურის შესახებ",
                               "url": "https://saras.gov.ge/ka/PublicInfo/FilesList/22"}
    files = api.documents("public_info", group=15)
    assert files["total"] == 18 and files["items"][0]["date"] == "2020-07-06"
    assert files["items"][0]["url"] == "https://saras.gov.ge/ka/PublicInfo/ShowFiles/17"
    empty = api.documents("public_info", group=16)
    assert empty["total"] == 0 and "no files" in empty["note"]
    vac = api.documents("vacancies")
    assert vac["total"] == 1 and vac["items"][0]["row"]["ვადა"] == "14.09.2026"


def test_document_pages_are_cached():
    api, calls = guidance_api()
    api.documents("legislation")
    api.documents("legislation")
    assert len(calls) == 1


def test_news_list_search_and_item():
    api, calls = guidance_api()
    r = api.news()
    assert len(r["items"]) == 6 and r["items"][0]["detail_id"] == 2874 and r["items"][0]["date"] == "2026-11-27"
    assert r["has_more"] is True
    s = api.news("აუდიტ", page=1)
    assert "str=" in calls[-1] and s["query"] == "აუდიტ" and s["items"]
    d = api.news_item(2874)
    assert d["date"] == "2026-11-27" and d["text"].startswith("ბუღალტრული აღრიცხვის") and d["title"]
    assert "HTTP 500" in api.news_item(1)["error"] and "error" in api.news(page=0)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _harness import run
    run(globals())
