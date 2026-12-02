"""Offline regression tests for registries_api.py (one or more per bug fixed in 2026-11).

No network I/O: every test stubs the transport (`_fetch`, `_post_json`, `_api`) with
SYNTHETIC responses shaped like the live sites (names/codes below are invented or belong
to large companies — no personal data). Run from the repo root:

    uv run python tests/test_registries.py
    uvx pytest -q tests/test_registries.py
"""

import json
import sys
import urllib.parse
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import registries_api as ra  # noqa: E402
from registries_api import (CompanyInfoAPI, CompanyRegistryAPI, GeostatRegisterAPI,  # noqa: E402
                            LawyerRegistryAPI, LienRegistryAPI, MovablePledgeAPI, NotaryAPI,
                            ProcurementListsAPI, PropertyRegistryAPI)

BOG = "204378869"


# ── synthetic page builders ─────────────────────────────────────

def enreg_page(rows: list[str], total: int) -> str:
    return (f"<table><tbody>{''.join(f'<tr>{r}</tr>' for r in rows)}</tbody></table>"
            f"<td>სულ <strong>{total}</strong><br/> გვერდი 1</td>")


def app_row(app_id: int, reg: str, service="საზოგადოების დაშლის რეგისტრაცია", people=("განმცხადებელი შპს ტესტი",)):
    lis = "".join(f"<li class=cl_applicant1>{p}</li>" for p in people)
    return (f'<td valign="top"><a onclick="show_app({app_id})"><img></a></td>'
            f'<td valign="top"><span style="font-weight:bold">{reg}</span><br/>'
            f'<span style="color:#444">06 ნოემბერი 2026 18:56</span><br/><br/>'
            f'<span style="color:#777">{app_id} - 06 ნოემბერი 2026 18:54</span></td>'
            f'<td valign="top"><span>{service}<br/><span style="color:#f00">სარეგისტრაციო წარმოება '
            f'დასრულებულია</span><br/></span><div align="center"><img/></div></td>'
            f'<td valign="top"><ul class="people">{lis}</ul></td>')


def part_row(rid: int, code: str, entity: str, participant: str, role: str):
    return (f'<td><a onclick="show_legal_person({rid})"><img></a></td>'
            f'<td valign="top"><span style="font-weight:bold">{code}</span></td>'
            f'<td valign="top"><span style="font-weight:bold"></span></td>'
            f'<td valign="top"><span title="შეზღუდული პასუხისმგებლობის საზოგადოება">{entity}</span></td>'
            f'<td valign="top"><span> {participant}</span></td><td valign="top"><span>{role}</span></td>')


def company_row(rid: int, code: str, name: str):
    return (f'<td><a onclick="show_legal_person({rid})"><img></a></td><td>{code}</td><td></td>'
            f'<td>{name}</td><td>სააქციო საზოგადოება</td><td><span class="st1">რეგისტრირებული</span></td>')


MMR_ROW = """<tr bgcolor="#ffffff">
  <td valign="top"><a href="javascript:void(0)" onclick="show_lien_details( {id})"><img></a></td>
  <td valign="top">
    <div class="srch_res_block"><span style="font-weight:bold">ლიზინგი ( R26000{id} )</span>
      11 ნოე 2026 10:30:00</div>
    <div class="srch_res_block">ლიზინგის უფლების წარმოშობის რეგისტრაცია</div>
    <div class="srch_res_block"><span style="color:#0a0">სარეგისტრაციო წარმოება დასრულებულია</span></div>
  </td>
  <td valign="top"><div class="srch_prsn"><ul>
    <li class=cl_lien_issuer>ლიზინგის გამცემი :  <strong class="one_person">სს ტესტ ლიზინგი</strong> (საქართველო) <span class="pers_link">205016560</span></li>
    <li class=cl_owner>მესაკუთრე :  <strong class="one_person">შპს ტესტი</strong> (საქართველო) <span class="pers_link">400000001</span></li>
  </ul></div></td>
  <td valign="top"></td>
</tr>"""


def mmr_page(n: int) -> str:
    rows = "".join(MMR_ROW.replace("{id}", str(1000 + i)) for i in range(n))
    return f'<table class="main_tbl shadow">{rows}</table><td>სულ <strong>{n}</strong><br/> გვერდი 1</td>'


# ── shared helpers ──────────────────────────────────────────────

def test_total_parses_both_spellings():
    assert ra._total("სულ&nbsp;<strong>65</strong>") == 65
    assert ra._total("სულ <strong>1961</strong><br/>") == 1961


def test_dates_strict_and_ordered():
    assert ra._dates("2026-11-01", "01.11.2026")[2] == ""
    assert "date_from" in ra._dates("2024-13-45", "")[2]
    assert "after" in ra._dates("2026-11-02", "2026-11-01")[2]


def test_app_rows_parse_without_html_leaks():
    items = ra._app_rows(enreg_page([app_row(3410978, "B26460411")], 1))
    assert items[0]["reg_number"] == "B26460411" and items[0]["app_id"] == 3410978
    assert items[0]["status"].startswith("სარეგისტრაციო") and items[0]["parties"] == ["განმცხადებელი შპს ტესტი"]
    assert "<" not in json.dumps(items, ensure_ascii=False)


# ── enreg (company registry) ────────────────────────────────────

def _enreg(monkeypatch, pages):
    """Stub CompanyRegistryAPI._fetch: filter POST → pages[1], p=N → pages[N]."""
    api = CompanyRegistryAPI(rate_limit=0)
    sent = []

    def fake_fetch(url, data=None, headers=None, retries=2):
        sent.append(dict(data or {}))
        if not data:
            return "<html>session</html>"
        return pages.get(int(data.get("p", 1)), pages[1])

    monkeypatch.setattr(api, "_fetch", fake_fetch)
    return api, sent


def test_applications_send_exclusive_end_and_report_inclusive_period(monkeypatch):
    api, sent = _enreg(monkeypatch, {1: enreg_page([app_row(1, "B26000001")], 1)})
    res = api.search_applications("2026-11-18", "2026-11-18")
    form = sent[-1]
    assert form["s_app_from_date"] == "18.11.2026" and form["s_app_to_date"] == "19.11.2026", form
    assert res["period"] == ["2026-11-18", "2026-11-18"] and res["period_inclusive"] is True


def test_applications_default_window_includes_today(monkeypatch):
    api, sent = _enreg(monkeypatch, {1: enreg_page([], 0) + "ჩანაწერები არ მოიძებნა"})
    api.search_applications()
    assert sent[-1]["s_app_to_date"] == (date.today() + timedelta(days=1)).strftime("%d.%m.%Y")


def test_applications_date_to_alone_and_bad_dates(monkeypatch):
    api, sent = _enreg(monkeypatch, {1: enreg_page([app_row(1, "B1")], 1)})
    res = api.search_applications(date_to="2026-01-10")
    assert res["period"] == ["2026-01-03", "2026-01-10"]
    assert "error" in api.search_applications(date_from="2026-02-30")


def test_applications_reg_number_uppercased(monkeypatch):
    api, sent = _enreg(monkeypatch, {1: enreg_page([app_row(1, "B26454308")], 1)})
    api.search_applications(reg_number=" b26454308 ")
    assert sent[-1]["s_app_regnumber"] == "B26454308"
    assert "error" in api.search_applications(reg_number="abc")


def test_post_2021_types_and_legacy_note(monkeypatch):
    api, sent = _enreg(monkeypatch, {1: enreg_page([], 0) + "ჩანაწერები არ მოიძებნა"})
    assert CompanyRegistryAPI.APP_TYPES["state_forced_deregistration"] == 66
    api.search_applications("2026-10-01", "2026-11-01", app_type="state_forced_deregistration")
    assert sent[-1]["s_app_tr_type"] == "66"
    res = api.search_applications("2025-01-01", "2025-02-01", app_type="liquidation_start")
    assert "old-law" in res["note"]
    assert "error" in api.search_applications(app_type="nonsense")


def test_applications_page_past_end_is_error(monkeypatch):
    api, _ = _enreg(monkeypatch, {1: enreg_page([app_row(1, "B1")], 3)})
    assert "beyond the last page" in api.search_applications("2026-11-01", "2026-11-02", page=2)["error"]


def test_company_search_validation_and_ranking(monkeypatch):
    rows = [company_row(1, "111111111", "სს საქართველოს ბანკის ფონდი"),
            company_row(2, BOG, "სს საქართველოს ბანკი")]
    api, sent = _enreg(monkeypatch, {1: enreg_page(rows, 2)})
    assert "error" in api.search_companies(name="ბან")            # site ignores < 4 chars
    assert "error" in api.search_companies(email="gmail.com")      # site ignores values without @
    assert "error" in api.search_companies(name="ბანკი", legal_form="xx")
    res = api.search_companies(name="საქართველოს ბანკი", legal_form="jsc")
    assert sent[-1]["s_legal_person_form"] == "5"
    assert res["items"][0]["id_code"] == BOG and res["items"][0]["exact_name"]


def test_company_search_wrap_to_page_one_is_error(monkeypatch):
    rows = [company_row(i, f"2000000{i:02d}", f"შპს ბანკი {i}") for i in range(15)]
    page = enreg_page(rows, 376)
    api, _ = _enreg(monkeypatch, {1: page, 15: page})
    res = api.search_companies(name="ბანკი", page=15)
    assert "error" in res and "wrapped" in res["error"]


def test_participations_person_name_dedupe_and_match(monkeypatch):
    rows = [part_row(248697, "204478519", "შპს ა", "საქართველოს ბანკი", "დამფუძნებელი"),
            part_row(248697, "204478519", "შპს ა", "საქართველოს ბანკი", "დამფუძნებელი"),
            part_row(300000, "400000002", "შპს ბ", "საქართველოს ბანკი", "პარტნიორი")]
    api, sent = _enreg(monkeypatch, {1: enreg_page(rows, 3)})
    assert "error" in api.find_participations(last_name="ტესტაძე")
    res = api.find_participations(first_name="გიორგი", last_name="ტესტაძე", citizenship="საქართველო")
    assert sent[-1]["s_participants_firstname"] == "გიორგი" and sent[-1]["s_participants_citizenship"] == "საქართველო"
    assert res["duplicates_removed"] == 1 and len(res["items"]) == 2
    assert all(i["match"] == "name_only" for i in res["items"]) and "identity_warning" in res
    res = api.find_participations(id_code=BOG)
    assert all(i["match"] == "id_confirmed" for i in res["items"]) and "identity_warning" not in res


def test_search_applicants_fields_and_match(monkeypatch):
    api, sent = _enreg(monkeypatch, {1: enreg_page([app_row(5, "B26000005")], 1)})
    res = api.search_applicants(id_code=BOG)
    assert sent[-1]["m"] == "search_people" and sent[-1]["s_people_idnumber"] == BOG
    assert res["items"][0]["match"] == "id_confirmed"
    res = api.search_applicants(first_name="გიორგი", last_name="ტესტაძე")
    assert sent[-1]["s_people_firstname"] == "გიორგი" and res["items"][0]["match"] == "name_only"
    assert "error" in api.search_applicants(first_name="გიორგი")


# ── naprweb (real-estate application book) ──────────────────────

def _naprweb(monkeypatch, response):
    api = PropertyRegistryAPI(rate_limit=0)
    sent = []

    def fake_post(url, payload, headers=None, timeout=60):
        sent.append(payload)
        return response

    monkeypatch.setattr(api, "_post_json", fake_post)
    return api, sent


def test_property_dates_each_bound_and_exclusive_end(monkeypatch):
    api, sent = _naprweb(monkeypatch, {"total": 1, "page": 1, "lastpage": 1,
                                       "applist": [{"regNumber": "882025000001", "address": "x"}]})
    api.applications(cadastral_code="01.18.04.009.016", date_from="2025-08-15", date_to="2025-08-15")
    assert sent[-1]["datefrom"] == "15-08-2025" and sent[-1]["dateto"] == "16-08-2025"
    api.applications(cadastral_code="01.18.04.009.016", date_to="2020-01-01")
    assert sent[-1]["datefrom"] is None and sent[-1]["dateto"] == "02-01-2020"   # date_to alone is sent
    res = api.applications(id_code=BOG, date_to="2020-01-01")                       # 90-day guard kept
    assert sent[-1]["datefrom"] == "03-10-2019" and res["period"] == ["2019-10-03", "2020-01-01"]
    assert "error" in api.applications(id_code=BOG, date_from="2025-01-01", date_to="2025-12-31")
    assert "error" in api.applications(cadastral_code="01.18.04.009.016", date_from="yesterday")


def test_property_reg_number_validation(monkeypatch):
    api, sent = _naprweb(monkeypatch, {"total": 0, "applist": []})
    assert "error" in api.applications(reg_number="abc")
    assert "error" in api.applications(reg_number="88202")
    api.applications(reg_number="882026059027")
    assert sent[-1]["regno"] == "882026059027"


def test_property_unknown_cadastral_is_not_found(monkeypatch):
    junk = {"total": 1132, "page": 1, "lastpage": 114, "applist": [{"regNumber": "1", "address": None}] * 10}
    api, _ = _naprweb(monkeypatch, junk)
    res = api.applications(cadastral_code="99.99.99.999.999")
    assert res["found"] is False and res["total"] == 0 and res["items"] == []
    api, _ = _naprweb(monkeypatch, {"total": 5450949, "applist": [{"address": "x"}]})
    assert api.applications(cadastral_code="01.18.04.009.999")["found"] is False


def test_property_name_search_window_and_timeout_hint(monkeypatch):
    api, sent = _naprweb(monkeypatch, {"error": "HTTP 504: Gateway Time-out", "http_status": 504})
    res = api.applications(person="შპს ტესტი")
    assert (date.fromisoformat("2000-01-01") and sent[-1]["person"] == "შპს ტესტი")
    assert "60 s" in res["error"] and "id_code" in res["error"]
    assert "error" in api.applications(person="შპს ტესტი", date_from="2026-11-01", date_to="2026-11-20")


# ── naprlmr (liens) ─────────────────────────────────────────────

def test_parcel_unit_code_resolves_and_not_found_explains(monkeypatch):
    api = PropertyRegistryAPI(rate_limit=0)
    asked = []

    def fake_fetch(url, data=None, headers=None, retries=2):
        if data:                                   # maps.gov.ge search
            asked.append(data["keyword"])
            known = data["keyword"] == "05.34.23.779"
            return json.dumps({"result": [{"name": data["keyword"], "descript": "ბათუმი",
                                           "details": {"info_link": "/info?x=1"}}] if known else []})
        return ('<div> საკადასტრო კოდი </div><div>05.34.23.779</div>'
                '<!-- MI.OWNERS --><!--end of MI.OWNERS-->')

    monkeypatch.setattr(api, "_fetch", fake_fetch)
    res = api.parcel("05.34.23.779.01.01.506")
    assert asked == ["05.34.23.779.01.01.506", "05.34.23.779.01", "05.34.23.779"]
    assert res["found"] and res["resolved_from_unit_code"] == "05.34.23.779.01.01.506"
    assert "no owners" in res["note"] and "registry_liens" in res["note"]
    res = api.parcel("01.18.04.009.999")
    assert res["found"] is False and "5-segment" in res["note"]


def _lien_row(name, obj_id, pid=1):
    return {"PERSON_NAME": name, "PERSON_ID": pid, "OBJ_ID": obj_id, "ISACTIVE": "1",
            "LIEN_OBJ_TYPE_NAME": "ყადაღა", "LIEN_TYPE_NAME": "უძრავი ნივთი", "CREATE_DATE": "1700000000"}


def _naprlmr(monkeypatch, response):
    api = LienRegistryAPI(rate_limit=0)
    sent = []

    def fake_post(url, payload, headers=None, timeout=60):
        sent.append((url, payload))
        return response(payload) if callable(response) else response

    monkeypatch.setattr(api, "_post_json", fake_post)
    return api, sent


def test_lien_name_filter_namesakes_and_types(monkeypatch):
    rows = [_lien_row("გიორგი ტესტაძე", "01.01", 1), _lien_row("გიორგი ტესტაძე", "01.02", 2),
            _lien_row("ნიკოლოზ ტესტაძეშვილი", "01.03", 3)]
    api, sent = _naprlmr(monkeypatch, {"total": 3, "page": 1, "lastpage": 1, "lienlist": rows})
    res = api.search(name="ტესტაძე გიორგი", lien_type="tax_lien")
    assert sent[-1][1]["flName"] == "ტესტაძე გიორგი" and sent[-1][1]["flType"] == "2"
    assert len(res["items"]) == 2 and res["filtered_out_on_page"] == 1
    assert res["namesakes"] is True and all(i["match"] == "name_only" for i in res["items"])
    assert "error" in api.search(id_code=BOG, lien_type="arrest")


def test_lien_cadastral_prefix_flagged(monkeypatch):
    rows = [_lien_row("x", "01.14.14.005.032"), _lien_row("y", "01.14.14.005.032.01.503")]
    api, _ = _naprlmr(monkeypatch, {"total": 2, "lienlist": rows})
    res = api.search(cadastral_code="01.14.14.005.032")
    assert [i["exact_object"] for i in res["items"]] == [True, False]
    assert "prefix" in res["note"]


def test_lien_applications_exclusive_end_and_name_order_retry(monkeypatch):
    def resp(payload):
        return {"total": 4 if payload["flPerson"] == "ტესტაძე გიორგი" else 0, "page": 1, "lastpage": 1,
                "applist": [{"regNumber": "102026000001", "applicants": ["x"]}] if payload["flPerson"] ==
                "ტესტაძე გიორგი" else []}
    api, sent = _naprlmr(monkeypatch, resp)
    res = api.applications(person="გიორგი ტესტაძე", date_from="2026-11-19", date_to="2026-11-19")
    assert sent[0][1]["flFdate"] == "19-11-2026" and sent[0][1]["flTdate"] == "20-11-2026"
    assert res["matched_person_text"] == "ტესტაძე გიორგი" and res["items"][0]["match"] == "name_only"
    res = api.applications(person=BOG)
    assert sent[-1][1]["flPerson"] == BOG and res.get("total") == 0
    assert "error" in api.applications()


# ── mmr (movable pledges) ───────────────────────────────────────

def _mmr(monkeypatch, html):
    api = MovablePledgeAPI(rate_limit=0)
    sent = []

    def fake_fetch(url, data=None, headers=None, retries=2):
        sent.append((url, dict(data or {})))
        return html(url, data) if callable(html) else html

    monkeypatch.setattr(api, "_fetch", fake_fetch)
    return api, sent


def test_pledge_rows_parse_without_html_and_page_locally(monkeypatch):
    api, sent = _mmr(monkeypatch, mmr_page(60))
    res = api.search("205016560")
    assert res["total"] == 60 and res["last_page"] == 2 and len(res["items"]) == 50
    it = res["items"][0]
    assert it["reg_number"] == "R260001000" and it["kind"] == "ლიზინგი"
    assert it["searched_roles"] == ["lessor"] and it["owner"] == "შპს ტესტი"
    assert "<" not in json.dumps(res["items"], ensure_ascii=False)
    res2 = api.search("205016560", page=2)
    assert len(res2["items"]) == 10 and res2["items"][0]["app_id"] != it["app_id"]
    assert sum(1 for _, d in sent if d.get("m") == "search_lien_by_person_and_object") == 1   # cached
    assert "error" in api.search("205016560", page=3)


def test_pledge_description_and_serial_search(monkeypatch):
    assert "creditor" in MovablePledgeAPI.search.__doc__ and "NO reliable" in MovablePledgeAPI.search.__doc__
    api, sent = _mmr(monkeypatch, "<p>გირავნობა/ლიზინგი: არ არის რეგისტრირებული</p>")
    res = api.search(item_serial="SFT0125CE2418")
    assert sent[-1][1]["s_person_serial_both"] == "SFT0125CE2418"
    assert res["total"] == 0 and "not proof" in res["note"]
    assert "error" in api.search()


def test_pledge_bogus_app_id_is_error(monkeypatch):
    stub = "<html><div>უფლების რეგისტრაციის ვადა: ვადიანი: - მდე</div></html>"
    api, _ = _mmr(monkeypatch, stub)
    assert "error" in api.get_pledge(999999999)
    real = ("<div>უფლების რეგისტრაციის თარიღი: 11.11.2026</div><table class='ptitle'></table>"
            "<a onclick=\"see_lien_details(5292206)\">სრულად ნახვა</a>")
    api, _ = _mmr(monkeypatch, real)
    res = api.get_pledge(10949189)
    assert res["found"] and res["item_text_truncated_by_site"] is True


# ── gba.ge / notaries / procurement ─────────────────────────────

def test_lawyer_fallback_snapshot_is_flagged(monkeypatch):
    api = LawyerRegistryAPI(rate_limit=0)

    def fake_fetch(url, data=None, headers=None, retries=2):
        if url == api.KNOWN_JSON:
            return json.dumps({"data": [["ტესტ ტესტაძე", "0001", "საერთო", ""]]})
        return "<html>no json link here</html>"

    monkeypatch.setattr(api, "_fetch", fake_fetch)
    res = api.search("0001")
    assert res["data_source"] == "fallback_snapshot" and "STALE" in res["note"]
    assert res["items"][0]["match"] == "id_confirmed"


def _notary(monkeypatch, n_bureaus=159):
    api = NotaryAPI(rate_limit=0)
    districts = [{"id": 1096, "name": "დიდი დიღომი"}, {"id": 2902, "name": "დიღომი"},
                 {"id": 2904, "name": "ზემო ჩუღურეთი"}, {"id": 2903, "name": "ქვემო ჩუღურეთი"}]
    posted = []

    def fake_get(path):
        if path == "GetRegions":
            return [{"id": 2897, "name": "თბილისი"}, {"id": 2898, "name": "აჭარა"}, {"id": 2899, "name": "რაიონები"}]
        return districts

    def fake_post(url, payload, headers=None, timeout=60):
        posted.append(payload)
        data = [{"fullName": f"ნოტარიუსი{i} ტესტაძე", "regionName": "თბილისი", "email": "x@example.org"}
                for i in range(n_bureaus)]
        return {"data": data, "totalItemCount": n_bureaus, "page": 1, "pageCount": 1}

    monkeypatch.setattr(api, "_get_json", fake_get)
    monkeypatch.setattr(api, "_post_json", fake_post)
    return api, posted


def test_notary_loads_every_bureau_and_filters_names(monkeypatch):
    api, posted = _notary(monkeypatch)
    res = api.search("თბილისი", name="ნოტარიუსი158")
    assert posted[-1]["offset"] >= 159 and res["total"] == 1      # the last bureau is reachable
    res = api.search("თბილისი", page=8)
    assert res["last_page"] == 8 and len(res["items"]) == 19


def test_notary_district_exact_or_ambiguous(monkeypatch):
    api, posted = _notary(monkeypatch)
    api.search("თბილისი", district="დიღომი")
    assert posted[-1]["cityDistrictId"] == 2902                    # exact beats "დიდი დიღომი"
    res = api.search("თბილისი", district="ჩუღურეთი")
    assert "ambiguous" in res["error"] and "ზემო ჩუღურეთი" in res["error"]


def _proc_page(page: int, last: int, per=5) -> str:
    links = "".join(f'<li class="page-item"><a class="page-link" href="/ka/n/BlackList?page={p}">{p}</a></li>'
                    for p in range(1, last + 1) if p != page)
    items = "".join(f'<a href="/ka/n/e{page}-{i}">შპს მიმწოდებელი {page}-{i} (ს/ნ: 4000{page:03d}{i:02d})</a>'
                    f'<span class="DateBox"> 12.11.2026 </span>' for i in range(per))
    return f'{items}<ul class="pagination"><li class="page-item active"><a class="page-link">{page}</a></li>{links}</ul>'


def _proc(monkeypatch, last=82, server="fail"):
    """server: "fail" (the q request errors), "ignore" (the site answers q with the unfiltered
    list) or "work" (a real server-side substring search over titles)."""
    api = ProcurementListsAPI(rate_limit=0)
    calls, qcalls = [], []
    every = [(p, i) for p in range(1, last + 1) for i in range(5)]

    def fake_fetch(url, data=None, headers=None, retries=2):
        p = int(url.split("page=")[1].split("&")[0])
        if "q=" not in url:
            calls.append(p)
            return _proc_page(min(p, last), last)          # the site repeats the last page past the end
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["q"][0]
        qcalls.append((p, q))
        if server == "fail":
            return "ERROR: HTTP Error 500: Internal Server Error"
        if server == "ignore":
            return _proc_page(min(p, last), last)
        rows = [e for e in every if q in f"შპს მიმწოდებელი {e[0]}-{e[1]} (ს/ნ: 4000{e[0]:03d}{e[1]:02d})"]
        if not rows:
            return '<div class="col-md-12"><h4> სიახლეები ვერ მოიძებნა</h4></div>'
        pages = (len(rows) + 4) // 5
        cur = min(p, pages)
        items = "".join(f'<a href="/ka/n/e{a}-{i}">შპს მიმწოდებელი {a}-{i} (ს/ნ: 4000{a:03d}{i:02d})</a>'
                        f'<span class="DateBox"> 12.11.2026 </span>' for a, i in rows[(cur - 1) * 5:cur * 5])
        links = "".join(f'<li class="page-item"><a class="page-link" href="/ka/n/BlackList?page={n}">{n}</a></li>'
                        for n in range(1, pages + 1) if n != cur)
        return f'{items}<ul class="pagination"><li class="page-item active"><a class="page-link">{cur}</a></li>{links}</ul>'

    monkeypatch.setattr(api, "_fetch", fake_fetch)
    api.qcalls = qcalls
    return api, calls


def test_procurement_total_pages_and_past_end(monkeypatch):
    api, _ = _proc(monkeypatch, last=29)
    assert api.list_entries("white")["total_pages"] == 29
    assert "beyond the last page" in api.list_entries("white", 500)["error"]
    assert "error" in api.list_entries("white", 0)
    assert "error" in api.list_entries("purple")


def test_procurement_search_scans_whole_list_once(monkeypatch):
    api, calls = _proc(monkeypatch, last=82)           # the q request fails → scan fallback
    res = api.search("400008204")                      # an entry on the last (oldest) page
    assert res["search_mode"] == "scan"
    assert res["complete"] is True and res["total"] == 1 and res["entries_scanned"] == 410
    assert sorted(calls) == list(range(1, 83))         # each page once, no rescans
    assert res["items"][0]["match"] == "id_confirmed" and res["items"][0]["matched_in"] == "title"
    res = api.search("400008204", max_pages=10)        # cached full scan answers
    assert res["complete"] is True
    assert "error" in api.search("x", list_type="x")


def test_procurement_partial_scan_is_flagged(monkeypatch):
    api, _ = _proc(monkeypatch, last=82)
    res = api.search("nothing", max_pages=15)
    assert res["complete"] is False and "INCOMPLETE" in res["note"] and res["search_mode"] == "scan"


def test_procurement_search_uses_server_q(monkeypatch):
    api, calls = _proc(monkeypatch, last=82, server="work")
    res = api.search("400008204")
    assert res["search_mode"] == "server" and res["complete"] is True
    assert res["total"] == 1 and res["items"][0]["url"].endswith("/ka/n/e82-4")
    assert calls == [] and len(api.qcalls) == 1          # one request, no scan
    res = api.search("მიმწოდებელი 8-")                   # 5 hits on page 8 → 1 result page
    assert res["total"] == 5 and res["search_mode"] == "server"
    assert all(i["match"] == "name_only" for i in res["items"])


def test_procurement_server_empty_answer_is_no_hit(monkeypatch):
    api, calls = _proc(monkeypatch, last=82, server="work")
    res = api.search("999999999")
    assert res["search_mode"] == "server" and res["total"] == 0 and res["complete"] is True
    assert res["note"] == "not on this list"
    assert calls == []                                   # no 82-page scan for a real "no hits"


def test_procurement_server_pages_and_cap(monkeypatch):
    api, calls = _proc(monkeypatch, last=82, server="work")
    res = api.search("შპს")                              # every entry: 82 result pages
    assert res["search_mode"] == "server" and res["complete"] is False
    assert res["pages_scanned"] == api.SERVER_MAX_PAGES and res["total"] == 5 * api.SERVER_MAX_PAGES
    assert "INCOMPLETE" in res["note"] and calls == []
    res = api.search("მიმწოდებელი 1", max_pages=2)
    assert res["pages_scanned"] == 2 and res["complete"] is False


def test_procurement_ignored_q_falls_back_to_scan(monkeypatch):
    api, calls = _proc(monkeypatch, last=30, server="ignore")
    res = api.search("400003001")
    assert res["search_mode"] == "scan" and res["total"] == 1 and res["complete"] is True
    assert set(calls) == set(range(1, 31))


def test_procurement_short_query_scans(monkeypatch):
    api, calls = _proc(monkeypatch, last=5, server="work")
    res = api.search("4-")
    assert res["search_mode"] == "scan" and api.qcalls == [] and res["total"] == 5


# ── companyinfo.ge ──────────────────────────────────────────────

def _ci(monkeypatch, routes):
    api = CompanyInfoAPI(rate_limit=0)
    seen = []

    def fake_api(path, params=None):
        seen.append((path, dict(params or {})))
        for prefix, value in routes.items():
            if path.startswith(prefix):
                return value
        return {}

    monkeypatch.setattr(api, "_api", fake_api)
    return api, seen


def _aff(pid, role, ex, day):
    return {"personId": pid, "personName": ": პირი", "personIdNumber": "", "role": role, "exPerson": ex,
            "date": day, "document_link": "/uploads/x/docs/1/a.pdf", "registration_number": "B1"}


def test_companyinfo_history_has_former_roles_newest_first_and_no_uploads(monkeypatch):
    aff = ([_aff(i, "დირექტორი", False, "November 10, 2026") for i in range(30)]
           + [_aff(1, "დირექტორი", False, "May 1, 2020")]                     # repeated current row
           + [_aff(100 + i, "დირექტორი", True, "June 1, 2019") for i in range(20)])
    corp = {"corporation": {"idCode": BOG, "name": "სს ტესტ ბანკი"}, "status": "აქტიური",
            "corporationAffiliations": aff}
    api, _ = _ci(monkeypatch, {"getcorporation/": 646857, "corporations/": corp,
                               "company-info/": {"persons": []},
                               "corporation-person-info/": {"ownership": [{"documentLink": "/uploads/y.pdf",
                                                                           "name": "შპს"}]}})
    res = api.company(id_code=BOG, history_limit=10)
    hist = res["role_history"]
    assert sum(h["former"] for h in hist) == 10 and sum(not h["former"] for h in hist) == 10
    assert [h["date"] for h in hist] == sorted((h["date"] for h in hist), reverse=True)
    assert res["role_history_total"] == 51 and res["role_history_former_distinct"] == 20
    assert res["role_history_truncated"] is True
    assert "/uploads/" not in json.dumps(res, ensure_ascii=False)
    assert res["owns"] == [{"name": "შპს"}]


def test_companyinfo_unknown_ids_are_not_found(monkeypatch):
    shell = {"corporation": None, "corporationAffiliations": [], "status": None}
    api, _ = _ci(monkeypatch, {"corporations/": shell, "getcorporation/": {"empty": True}})
    assert api.company(company_id=99999999)["found"] is False
    assert api.company(id_code="999999999")["found"] is False
    api, _ = _ci(monkeypatch, {"people/": {"error": "ERROR: HTTP Error 500: Internal Server Error"}})
    assert api.person(99999999)["found"] is False


def test_companyinfo_status_whitelist_and_dedupe(monkeypatch):
    rows = [{"id": 1, "idCode": " 204378869", "name": "junk"},
            {"id": 2, "idCode": BOG, "name": "სს საქართველოს ბანკი", "registrationDate": {"date": "1994-01-01"}},
            {"id": 3, "idCode": "000000001", "legalForm": "1"}]
    api, seen = _ci(monkeypatch, {"corporations/search": {"items": rows, "totalItems": 3}})
    assert "error" in api.search_companies(name="ბანკი", status="X")
    res = api.search_companies(name="ბანკი", status="registered")
    assert seen[-1][1]["status"] == "რეგისტრირებულია"
    assert [i["company_id"] for i in res["items"]] == [2]
    assert res["excluded_individual_entrepreneurs"] == 1 and res["duplicates_removed"] == 1


def test_companyinfo_people_match_flags(monkeypatch):
    rows = [{"id": 1, "name": ": გიორგი ტესტაძე", "idNumber": "01000000001"},
            {"id": 2, "name": "გიორგი ტესტაძე", "idNumber": "01000000002"}]
    api, _ = _ci(monkeypatch, {"people/search": {"items": rows, "totalItems": 2}})
    res = api.search_people(name="გიორგი ტესტაძე")
    assert res["items"][0]["name"] == "გიორგი ტესტაძე" and res["candidate_identities"] == 2
    assert all(i["match"] == "name_only" for i in res["items"]) and "identity_warning" in res


# ── Geostat ─────────────────────────────────────────────────────

def _geo(monkeypatch, reps=475):
    api = GeostatRegisterAPI(rate_limit=0)
    seen = []

    def fake_api(path, params=None):
        seen.append((path, dict(params or {})))
        if path == "documents":
            return {"data": [{"Stat_ID": 7, "Legal_Code": BOG, "Full_Name": "სს ტესტ ბანკი"}],
                    "pagination": {"page": 1, "limit": 20, "total": 1, "totalPages": 1}}
        if path == "representatives":
            return [{"Name": f"პირი {i}", "Position": "დირექტორი", "Date": "2026-06"} for i in range(reps)]
        if path == "legal-forms":
            return [{"ID": 1, "Abbreviation": "შპს"}, {"ID": 2, "Abbreviation": "სს"}]
        if path == "locations/regions":
            return [{"Location_Code": "11"}, {"Location_Code": "15"}]
        return []

    monkeypatch.setattr(api, "_api", fake_api)
    return api, seen


def test_geostat_noop_filters_are_errors(monkeypatch):
    api, seen = _geo(monkeypatch)
    assert "error" in api.search(name="ფოსტა", size="unknown")
    assert "error" in api.search(name="ფოსტა", active=False)
    assert "error" in api.search(name="ფოსტა", legal_form_id=99)
    assert "error" in api.search(name="ფოსტა", region_code="99")
    assert "error" in api.search(active=True)
    res = api.search(activity_code="K")
    assert seen[-1][1]["activityCode"] == "K" and res["total"] == 1
    api.search(activity_code="K 64.19", head_name="ტესტაძე")
    assert seen[-1][1]["activityCode"] == "64.19" and seen[-1][1]["head"] == "ტესტაძე"


def test_geostat_representatives_total(monkeypatch):
    api, _ = _geo(monkeypatch, reps=475)
    res = api.company(BOG, representatives_limit=60)
    assert len(res["representatives"]) == 60 and res["representatives_total"] == 475
    assert res["representatives_truncated"] is True


def test_geostat_spacing_below_api_limit():
    # the API allows 300 requests / 60 s; keep at most half of that
    assert 60 / GeostatRegisterAPI().rate_limit <= 150


def test_companyinfo_owns_is_capped_like_the_role_history(monkeypatch):
    owns = [{"name": f"შპს {i}"} for i in range(5)]
    routes = {"getcorporation/": 7, "corporations/": {"corporation": {"idCode": BOG, "name": "X"}},
              "company-info/": {}, "corporation-person-info/": {"ownership": owns}}
    api, _ = _ci(monkeypatch, routes)
    res = api.company(id_code=BOG, history_limit=2)
    assert res["owns"] == owns[:2] and res["owns_total"] == 5 and res["owns_truncated"] is True
    full = api.company(id_code=BOG)
    assert len(full["owns"]) == 5 and full["owns_truncated"] is False


if __name__ == "__main__":
    from _harness import run
    run(globals())
