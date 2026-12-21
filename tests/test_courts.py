"""Offline regression tests for the court slice: court_api, higher_courts_api,
supreme_practice_api, pdf_text, court_registers_api, ip_api.

No test performs network I/O (requests are monkeypatched / refused before I/O).
Fixtures are trimmed response shapes with placeholder names — no personal data.

    uv run python tests/test_courts.py
    uvx pytest -q tests/test_courts.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


# ══════════════════════════════════════════════════════════════════
# court_api.py + higher_courts_api.py (lead)
# ══════════════════════════════════════════════════════════════════
import io
import json
import urllib.error
import urllib.parse

import court_api
from court_api import (EcdCourtAPI, SupremeCourtAPI, _BaseAPI, _check_public_url,
                       _norm_article_key, _parse_date_input)
from higher_courts_api import ConstitutionalCourtAPI, EchrAPI


def _no_network(*a, **k):
    raise AssertionError("network must not be touched")


# ── shared helpers ───────────────────────────────────────────────

def test_date_input_formats_and_rejection():
    for s in ("2024-03-05", "05/03/2024", "05.03.2024", "2024/03/05", "05-03-2024"):
        assert _parse_date_input(s).strftime("%Y-%m-%d") == "2024-03-05"
    assert _parse_date_input("") is None
    try:
        _parse_date_input("2024-13-45")
    except ValueError as e:
        assert "YYYY-MM-DD" in str(e)
    else:
        raise AssertionError("bad date accepted")


def test_article_key_normalisation():
    assert _norm_article_key("151¹") == "151^1"
    assert _norm_article_key(" 151 ^ 1 ") == "151^1"
    assert _norm_article_key("361") == "361"
    assert EcdCourtAPI._article_ordinal("151¹") == "151¹"
    for bad in ("abc", "151-1", ""):
        try:
            _norm_article_key(bad)
        except ValueError:
            continue
        raise AssertionError(f"{bad!r} accepted")


def test_check_public_url_refusals():
    assert "http/https" in _check_public_url("file:///etc/passwd")
    assert "non-public" in _check_public_url("http://127.0.0.1/x")
    assert "non-public" in _check_public_url("http://169.254.169.254/latest/meta-data/")
    assert "non-public" in _check_public_url("http://[::1]/")
    assert "non-public" in _check_public_url("http://10.0.0.5/a.pdf")
    assert "credentials" in _check_public_url("http://user:pw@8.8.8.8/")
    assert "not allowed" in _check_public_url("https://8.8.8.8/x", ["supremecourt.ge"])
    assert "not allowed" in _check_public_url("https://supremecourt.ge.evil.example/x",
                                              ["supremecourt.ge"])
    assert _check_public_url("https://8.8.8.8/x") == ""


# ── _BaseAPI: backward compatible retry behaviour ─────────────────

class _FakeHTTPError(urllib.error.HTTPError):
    def __init__(self, code):
        super().__init__("http://x", code, f"code {code}", {}, io.BytesIO(b""))


def _count_urlopen(monkeypatch, code):
    calls = []

    def fake(req, timeout=30):
        calls.append(1)
        raise _FakeHTTPError(code)
    monkeypatch.setattr(court_api.urllib.request, "urlopen", fake)
    monkeypatch.setattr(court_api.time, "sleep", lambda s: None)
    return calls


def test_base_api_default_still_retries(monkeypatch):
    calls = _count_urlopen(monkeypatch, 500)
    api = _BaseAPI(rate_limit=0)
    out = api._request("http://x")
    assert out.startswith("ERROR: HTTP Error 500") and len(calls) == 3
    assert api.last_status == 500


def test_ecd_does_not_retry_deterministic_500(monkeypatch):
    calls = _count_urlopen(monkeypatch, 500)
    api = EcdCourtAPI(rate_limit=0)
    res = api.get_decision(1, 1)
    assert len(calls) == 1
    assert res.get("not_found") is True and "instance" in res["error"]


# ── ecd.court.ge ─────────────────────────────────────────────────

def test_ecd_result_window_refused_without_network():
    api = EcdCourtAPI()
    api._post_json = _no_network
    res = api.search_decisions(skip=9990, take=20)
    assert "result window" in res["error"]
    assert "error" in api.search_any([["ალიმენტი"]], skip=9990, take=20)


def test_ecd_input_validation_and_conversion():
    api = EcdCourtAPI()
    api._post_json = _no_network
    for kw in ({"instance_id": "x"}, {"instance_id": 7}, {"court_code": "abc"},
               {"litigation_type_id": "1-469-1"}, {"date_from": "2019-02-30"}):
        assert "error" in api.search_decisions(**kw), kw
    sent = {}

    def capture(path, payload):
        sent.update(payload)
        return {"success": True, "data": {"Total": 60, "Items": []}}
    api._post_json = capture
    res = api.search_decisions(instance_id=1, court_code="33", date_from="01/02/2019",
                               date_to="28.02.2019", case_no="  12 ", take=20)
    assert sent["InstanceId"] == 1 and sent["CourtCode"] == "033"
    assert sent["DecisionDateFrom"] == "2019-02-01" and sent["DecisionDateTo"] == "2019-02-28"
    assert sent["CaseNo"] == "12"
    assert res["has_more"] is True


def test_ecd_search_article_superscript_and_bad_input():
    api = EcdCourtAPI()
    seen = {}

    def fake_any(variants, skip=0, take=20):
        seen["texts"] = [v.get("texts") for v in variants]
        return {"total": 1, "total_exact": True, "total_max": 1, "variants": [], "items": []}
    api.search_any = fake_any
    res = api.search_article("151¹", law="სამოქალაქო კოდექსის")
    assert "error" not in res and any("151¹ მუხლის" in t[0] for t in seen["texts"])
    assert "error" in api.search_article("abc")


def test_ecd_classifier_mode_is_never_exact():
    api = EcdCourtAPI()
    api.litigation_types_for_article = lambda *a, **k: [{"id": 5, "name": "177 1"}]
    api.search_any = lambda variants, skip=0, take=20: {
        "total": 3, "total_exact": True, "total_max": 3, "variants": [], "items": []}
    res = api.search_article("177", law="სისხლის სამართლის კოდექსის", mode="classifier")
    assert res["total_exact"] is False and "LOWER BOUND" in res["warning"]
    api.litigation_types_for_article = lambda *a, **k: []
    res = api.search_article("999", law="სისხლის სამართლის კოდექსის", mode="classifier")
    assert "no Criminal Code" in res["error"]


def test_ecd_litigation_types_truncation_and_dedupe():
    api = EcdCourtAPI()
    rows = [{"LitigationTypeId": i % 4000, "Id": f"1-{i}", "Name": "x"} for i in range(10000)]
    api._post_json = lambda path, payload: {"success": True, "data": list(rows)}
    res = api.get_litigation_types(case_category_id=1)
    assert res["truncated"] is True and "10000" in res["warning"]
    res = api.get_litigation_types(case_category_id=1, dedupe=True, limit=10)
    assert len(res["data"]) == 10 and res["rows_before_limit"] == 4000
    assert "error" in api.get_courts("abc")


def test_verify_act_explicit_verdict():
    api = EcdCourtAPI()
    api._post_json = lambda path, payload: {"success": True, "data": None}
    res = api.verify_act("123", "456")
    assert res["verified"] is False and res["pdf_url"] is None and "error" in res
    api._post_json = lambda path, payload: {"success": True,
                                            "data": {"DocumentName": "განჩინება"}}
    res = api.verify_act(" 12 3 ", " 2/1-19 ")
    assert res["verified"] is True and res["document_name"] == "განჩინება"
    assert "BarcodeText=123" in res["pdf_url"]
    api._post_json = _no_network
    assert api.verify_act("", "1")["verified"] is False


# ── supremecourt.ge: rate limit, ban, cache, parsing ─────────────

def _sc(monkeypatch, responses):
    """SupremeCourtAPI whose _http_once replays `responses` (list of
    (status, headers, body)); records calls and sleeps."""
    SupremeCourtAPI._reset_state()
    api = SupremeCourtAPI()
    calls, sleeps = [], []
    seq = list(responses)

    def fake_once(url, method, form, ajax):
        calls.append(url)
        return seq.pop(0)
    api._http_once = fake_once
    monkeypatch.setattr(court_api.time, "sleep", lambda s: sleeps.append(s))
    return api, calls, sleeps


CASES_HTML = """<p>სულ მოიძებნა 61</p>
<div class="cases clearfix"><a onclick="seeMore(101,1)">x</a>
<span>საქმის ნომერი:</span> ას-1-2026 <span>თარიღი:</span> 2026-10-01
<span>დავის საგანი:</span> ვალის დაბრუნება <span>შედეგი:</span> დატოვებულია უცვლელად</div>
<div class="cases clearfix"><a onclick="seeMore(102,1)">x</a>
<span>საქმის ნომერი:</span> ას-2-2026</div>"""


def test_supreme_bot_block_is_structured_and_held(monkeypatch):
    api, calls, _ = _sc(monkeypatch, [(403, {}, "<title>Forbidden</title> Blocked for bot activity")])
    res = api.search_cases(palata=1)
    assert res["error_code"] == "blocked_for_bot_activity" and res["retryable"] is False
    res2 = api.search_cases(palata=0)                     # held locally: no request
    assert res2["error_code"] == "blocked_for_bot_activity" and len(calls) == 1
    SupremeCourtAPI._reset_state()


def test_supreme_429_long_retry_after_is_error_short_is_waited(monkeypatch):
    api, calls, sleeps = _sc(monkeypatch, [(429, {"retry-after": "120"}, "")])
    res = api.get_case(5, 1)
    assert res["error_code"] == "rate_limited" and res["retry_after_seconds"] == 120
    assert len(calls) == 1
    api, calls, sleeps = _sc(monkeypatch, [(429, {"retry-after": "5"}, ""),
                                           (200, {}, '<div id="modalBody"><p>ტექსტი</p></div>')])
    res = api.get_case(5, 1)
    assert res["text"] == "ტექსტი" and len(calls) == 2 and any(s >= 4 for s in sleeps)
    SupremeCourtAPI._reset_state()


def test_supreme_pacing_cache_and_no_retry_on_500(monkeypatch):
    api, calls, sleeps = _sc(monkeypatch, [(200, {}, CASES_HTML), (200, {}, CASES_HTML),
                                           (500, {}, "err")])
    api.search_cases(palata=1, page=1)
    api.search_cases(palata=1, page=1)                     # cache hit
    assert len(calls) == 1
    api.search_cases(palata=1, page=2)
    assert any(s > 5 for s in sleeps), "second /ka/ request must wait ~PACE_SECONDS"
    res = api.get_case(77, 1)
    assert res.get("not_found") is True and len(calls) == 3   # 500 not retried
    SupremeCourtAPI._reset_state()


def test_supreme_dates_validation_and_empty_body(monkeypatch):
    api, calls, _ = _sc(monkeypatch, [(200, {}, "   ")])
    assert api.search_cases(palata=1, date_from="2025-02-31")["error_code"] == "bad_input"
    assert api.search_cases(palata=3)["error_code"] == "bad_input"
    assert api.search_cases(palata=1, judge="ა")["error_code"] == "bad_input"
    assert api.search_cases(palata=1, texts=["a"] * 7)["error_code"] == "bad_input"
    assert api.search_cases(palata=2, category="5")["error_code"] == "bad_input"
    assert not calls
    res = api.search_cases(palata=1, date_from="01/01/2025", date_to="2025-01-31")
    assert "tarigiDan=2025%2F01%2F01" in calls[0] and "tarigiMde=2025%2F01%2F31" in calls[0]
    assert res["error_code"] == "empty_response"
    SupremeCourtAPI._reset_state()


def test_supreme_parse_pages_and_duplicates(monkeypatch):
    page2 = CASES_HTML.replace("seeMore(102,1)", "seeMore(103,1)")
    api, calls, _ = _sc(monkeypatch, [(200, {}, CASES_HTML), (200, {}, page2),
                                      (200, {}, "<html>no marker</html>")])
    r1 = api.search_cases(palata=1, page=1)
    assert r1["total"] == 61 and r1["total_pages"] == 3 and r1["has_more"] is True
    assert r1["cases"][0]["case_number"] == "ას-1-2026" and r1["cases"][0]["id"] == 101
    r2 = api.search_cases(palata=1, page=2)
    assert [c["id"] for c in r2["cases"]] == [103] and r2["duplicates_removed"] == 1
    r3 = api.search_cases(palata=1, page=3)
    assert r3["error_code"] == "layout_changed"
    SupremeCourtAPI._reset_state()


def test_supreme_full_text_nested_divs():
    html = ('<div id="modalBody"><div class="a"><p>პირველი</p></div><p>ბოლო</p></div>'
            '<div>footer</div>')
    assert SupremeCourtAPI()._modal_body_text(html) == "პირველი\nბოლო"


GC_HTML = """<h3><span>სისხლის სამართლის საქმეებზე</span></h3>
<h3><strong>2014</strong></h3><ul><li><a href="/files/upload-file/pdf/a.pdf">25 თებერვლის #&nbsp;227აპ-13 განაჩენი</a></li></ul>
<h3><strong>2005</strong></h3><ul><li><a href="/files/upload-file/pdf/b.pdf">6 დეკემბრის ბს-1230-805(კ-05) განჩინება</a></li>
<li><a href="/files/upload-file/pdf/c.pdf">2017 წლის 2 მარტის Nას-664-635-2016 გადაწყვეტილება</a></li></ul>"""


def test_grand_chamber_years_dates_case_numbers():
    items = SupremeCourtAPI()._parse_pdf_list(GC_HTML)
    assert [i["year"] for i in items] == [2014, 2005, 2017]
    assert items[0]["date"] == "2014-02-25" and items[0]["case_number"] == "227აპ-13"
    assert items[1]["date"] == "2005-12-06" and items[1]["case_number"] == "ბს-1230-805(კ-05)"
    assert items[2]["date"] == "2017-03-02" and items[2]["case_number"] == "ას-664-635-2016"


SCHEDULE_HTML = """<div class="tab-pane fade show active" id="home-just" role="tabpanel">
<h3>სხდომის განრიგი</h3>
<div class="card classic-admin-card primary-color"><div class="card-body py-3">
<p><i class="fas fa-calendar"></i> დაწყ. დრო: 25.11.2026 12:00:00</p>
<p><i class="fas fa-calendar"></i> დასრ. დრო: 25.11.2026 13:00:00</p>
<span class="">საქმის # 010000000000000001</span>
<span class="badge rounded-pill badge-success p-2 mt-2">სამოქალაქო</span>
<h6 class="mt-2">მოსამართლე: მოსამართლე ა</h6></div>
<div class="card-body pt-2 pb-3"><p class="small mb-0">პირი 1, სს ბანკი</p></div></div>
</div><div class="tab-pane fade" id="contact-just" role="tabpanel">
<h3>სხდომის განრიგი</h3></div>"""


def test_supreme_schedule_parser_and_filter(monkeypatch):
    rows = SupremeCourtAPI._parse_schedule(SCHEDULE_HTML)
    assert rows == [{"chamber": "civil", "start": "2026-11-25T12:00", "end": "2026-11-25T13:00",
                     "case_number": "010000000000000001", "category": "სამოქალაქო",
                     "judge": "მოსამართლე ა", "parties": ["პირი 1", "სს ბანკი"]}]
    assert SupremeCourtAPI._parse_schedule("<html>nothing</html>") is None
    api, calls, _ = _sc(monkeypatch, [(200, {}, SCHEDULE_HTML)])
    res = api.hearing_schedule(party="ბანკი")
    assert res["total"] == 1 and res["items"][0]["match"] == "name_only" and res["warning"]
    assert api.hearing_schedule(party="ბა")["error_code"] == "bad_input"
    SupremeCourtAPI._reset_state()


def test_supreme_case_categories(monkeypatch):
    api, calls, _ = _sc(monkeypatch, [
        (200, {}, 'function caseGetCategory(val){token="TOK";}'),
        (200, {}, '<option value=""></option><option value="13">შრომითი დავები</option>')])
    res = api.case_categories(palata=1)
    assert res["codes"] == [{"code": "13", "name": "შრომითი დავები"}]
    assert res["level"] == "category"
    assert api.case_categories(palata=2)["error_code"] == "bad_input"
    SupremeCourtAPI._reset_state()


# ── HUDOC ────────────────────────────────────────────────────────

def test_hudoc_free_text_and_filters_in_query():
    api = EchrAPI()
    q = api._build_query(respondent="geo", text="Merabishvili")
    assert '("Merabishvili")' in q and "text:" not in q and 'respondent:"GEO"' in q
    q = api._build_query(language="GEO", doc_type="judgment", importance="1",
                         date_from="2020-01-01", date_to="2020-12-31")
    assert "doctype:HJUDGEO" in q and 'importance:"1"' in q
    assert 'kpdate>="2020-01-01T00:00:00.0Z"' in q
    assert "doctype:HEJUD" in api._build_query(doc_type="judgment")


def test_hudoc_search_validation_and_dates(monkeypatch):
    api = EchrAPI()
    api._request_hudoc = _no_network
    assert "error" in api.search(doc_type="opinion")
    assert "error" in api.search(importance="9")
    assert "error" in api.search(date_from="31/02/2020")
    captured = {}

    def fake(url, accept_json=True):
        captured["url"] = url
        return json.dumps({"resultcount": 1, "results": [{"columns": {
            "itemid": "001-1", "doctype": "HEJUD", "typedescription": "15",
            "judgementdate": "03/02/2026 00:00:00", "kpdate": "2026-02-05T00:00:00",
            "importance": "1", "article": "8;8-1"}}]})
    api._request_hudoc = fake
    res = api.search(respondent="GEO", date_from="01/01/2026")
    assert "2026-01-01T00" in urllib.parse.unquote(captured["url"])
    it = res["items"][0]
    assert it["doc_type"] == "judgment" and it["date"] == "2026-02-03"
    assert it["publication_date"] == "2026-02-05" and it["importance_label"] == "key case"
    assert it["articles"] == ["8", "8-1"]


def test_hudoc_get_case_bad_or_empty_itemid():
    api = EchrAPI()
    api._request_hudoc = _no_network
    assert "invalid HUDOC itemid" in api.get_case("abc")["error"]
    api._request_hudoc = lambda url, accept_json=True: ""
    res = api.get_case("999-000000")
    assert res["not_found"] is True and "error" in res


def test_hudoc_exec_parse():
    data = {"resultcount": 2, "results": [
        {"columns": {"exectitle": "X v. Georgia", "execappno": "1/24", "execstate": "GEO",
                     "execisclosed": "False", "execsupervision": "STAND", "exectype": "L",
                     "execdocumenttypecollection": "CEC;all",
                     "execjudgmentdate": "2026-02-03T00:00:00"}},
        {"columns": {"exectitle": "Action report", "execdocumenttypecollection": "acr;all",
                     "execisclosed": "False"}}]}
    res = EchrAPI()._parse_exec(data, "q")
    c = res["cases"][0]
    assert c["status"] == "pending" and c["supervision"] == "standard supervision"
    assert c["case_type"] == "leading case" and c["judgment_date"] == "2026-02-03"
    assert len(res["documents"]) == 1
    assert "error" in EchrAPI().execution_status()


# ── constcourt.ge ────────────────────────────────────────────────

CC_LIST = """<div class="legal-act"><h5 class="legal-act-title">
<a href="https://www.constcourt.ge/ka/judicial-acts?legal=16144">სს ბანკი საქართველოს პარლამენტის წინააღმდეგ</a></h5>
<ul class="legal-act-info-list clearfx"><li class="" title="განჩინება">განჩინება |</li>
N2/29/1714 |
15 დეკემბერი 2023 |
<i>II კოლეგია</i> :
მოსამართლე ა,
მოსამართლე ბ.
მოპასუხე:
საქართველოს პარლამენტი,
საქართველოს მთავრობა.
შედეგი: მიღებულ იქნა არსებითად განსახილველად
</ul></div>
<ul class="pagination"><li class="active"><span>1</span></li>
<li><a href="https://www.constcourt.ge/ka/judicial-acts?quantity=10&amp;page=2">2</a></li>
<li><a href="https://www.constcourt.ge/ka/judicial-acts?quantity=10&amp;page=64">64</a></li></ul>"""


def test_constcourt_dates_converted_and_fields_parsed():
    api = ConstitutionalCourtAPI()
    urls = []
    api._request = lambda url, **k: urls.append(url) or CC_LIST
    res = api.search_acts(date_from="01/12/2023", date_to="31.12.2023", quantity=15)
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(urls[0]).query)
    assert q["dateFrom"] == ["2023-12-01"] and q["dateTo"] == ["2023-12-31"]
    assert q["quantity"] == ["10"]           # snapped to an allowed page size
    assert res["total_pages"] == 64 and res["has_more"] is True
    it = res["items"][0]
    assert it["act_type"] == "განჩინება" and it["number"].startswith("N2/29/1714")
    assert it["date"] == "2023-12-15" and it["collegium"] == "II კოლეგია"
    assert it["defendants"] == ["საქართველოს პარლამენტი", "საქართველოს მთავრობა"]
    assert it["result"].startswith("მიღებულ იქნა")


def test_constcourt_intext_flagged_and_bad_inputs():
    api = ConstitutionalCourtAPI()
    api._request = lambda url, **k: CC_LIST
    res = api.search_acts(intext="საკუთრება")
    assert res["results_unstable"] is True and "not deterministic" in res["warning"]
    api._request = _no_network
    assert "error" in api.search_acts()
    assert "error" in api.search_acts(fullsearch="x", date_from="2023-02-30")
    api._filter_cache = {"collegium": [{"id": 267, "name": "პლენუმი"}]}
    try:
        api._resolve_filter("collegium", "უცნობი")
    except ValueError:
        pass
    else:
        raise AssertionError("unknown filter name accepted")
    assert api._resolve_filter("collegium", ["პლენუმი", "268"]) == [267, 268]


def test_constcourt_act_meta():
    html = ('<h3>ციტირება</h3> <li><p>საქართველოს საკონსტიტუციო სასამართლოს 2023 წლის '
            '16 ივნისის №1/21/1727 განჩინება</p></li>'
            '<li><a title="ჩამოტვირთვა .doc" href="https://www.constcourt.ge/uploads/documents/x.docx">')
    meta = ConstitutionalCourtAPI._extract_act_meta(html)
    assert meta["source_file_url"].endswith("x.docx")
    assert meta["citation"].endswith("№1/21/1727 განჩინება")


# ══════════════════════════════════════════════════════════════════
# supreme_practice_api.py + pdf_text.py
# ══════════════════════════════════════════════════════════════════
import socket
import sys
import urllib.request


import court_api
import pdf_text
import supreme_practice_api as spa
from supreme_practice_api import SupremePracticeAPI

OLD_PDF = "https://old.supremecourt.ge/files/upload-file/pdf/5-marti-01-21.pdf"
WWW_PDF = "https://www.supremecourt.ge/files/upload-file/pdf/5-marti-01-21.pdf"


class _NoNet:
    """Context: any DNS lookup or HTTP open raises (proves refusals happen before I/O)."""

    def __enter__(self):
        self._gai = socket.getaddrinfo
        self._open = urllib.request.OpenerDirector.open

        real_gai = self._gai

        def gai(host, *a, **k):          # IP literals resolve locally; names would need DNS
            import ipaddress
            try:
                ipaddress.ip_address(str(host).split("%")[0])
            except ValueError:
                raise AssertionError("DNS lookup attempted for " + str(host))
            return real_gai(host, *a, **k)

        def boom(*a, **k):
            raise AssertionError("network access attempted")
        socket.getaddrinfo = gai
        urllib.request.OpenerDirector.open = boom
        return self

    def __exit__(self, *a):
        socket.getaddrinfo = self._gai
        urllib.request.OpenerDirector.open = self._open


class _PublicDns:
    """Context: every host resolves to a public address (no DNS needed)."""

    def __enter__(self):
        self._h = court_api._host_is_public
        court_api._host_is_public = lambda host: (True, "")

    def __exit__(self, *a):
        court_api._host_is_public = self._h


# ── SSRF: supreme_practice ────────────────────────────────────

def test_get_material_refuses_non_supremecourt_urls():
    sp = SupremePracticeAPI()
    with _NoNet():
        for bad in ("file:///etc/passwd", "http://127.0.0.1/", "http://169.254.169.254/latest/meta-data/",
                    "http://[::1]/", "https://example.com/page.html", "ftp://supremecourt.ge/x",
                    "https://supremecourt.ge.evil.com/x.html", "https://evilsupremecourt.ge/x.html",
                    "https://user:pw@www.supremecourt.ge/x.html"):
            for fn in (sp.get_material, sp.check_available):
                r = fn(bad)
                assert "error" in r and r.get("url"), (bad, fn.__name__, r)
                assert r.get("available") in (None, False) and "text" not in r or r.get("text") is None


def test_supremecourt_host_resolving_to_private_ip_is_refused():
    sp = SupremePracticeAPI()
    real = socket.getaddrinfo
    socket.getaddrinfo = lambda *a, **k: [(2, 1, 6, "", ("10.0.0.5", 0))]
    try:
        r = sp.get_material("https://www.supremecourt.ge/journal/ka/issues/current")
    finally:
        socket.getaddrinfo = real
    assert "error" in r and "non-public" in r["error"], r


def test_redirect_to_internal_host_is_refused():
    h = court_api._SafeRedirectHandler(["supremecourt.ge"])
    req = urllib.request.Request("https://www.supremecourt.ge/x")
    for target in ("http://127.0.0.1/admin", "http://169.254.169.254/", "https://evil.example/x"):
        try:
            h.redirect_request(req, None, 302, "Found", {}, target)
        except Exception as e:
            assert "refused" in str(e), e
        else:
            raise AssertionError("redirect to " + target + " was allowed")


# ── old-host PDFs ─────────────────────────────────────────────

def test_norm_url_keeps_old_host_and_alt_url():
    assert spa._norm_url("http://old.supremecourt.ge/files/upload-file/pdf/5-marti-01-21.pdf") == OLD_PDF
    assert spa._norm_url("/old/files/upload-file/pdf/5-marti-01-21.pdf") == OLD_PDF
    assert spa._norm_url("../../files/upload-file/pdf/5-marti-01-21.pdf") == WWW_PDF
    assert spa._norm_url("http://www.supremecourt.ge/files/upload-file/pdf/5-marti-01-21.pdf") == WWW_PDF
    assert spa._alt_url(OLD_PDF) == WWW_PDF and spa._alt_url(WWW_PDF) == OLD_PDF
    assert spa._alt_url("https://www.supremecourt.ge/uploads/files/1/x.pdf") == ""
    # foreign hosts are no longer silently rewritten to www
    assert spa._norm_url("http://evil.example/files/upload-file/pdf/a.pdf").startswith("http://evil.example")
    sp = SupremePracticeAPI()
    html = ('<a href="/old/files/upload-file/pdf/5-marti-01-21.pdf">A decision</a>'
            '<a href="/files/upload-file/pdf/x.pdf">Other</a>')
    items = sp._parse_links("generalizations", html, "src")
    by = {i["url"]: i for i in items}
    assert OLD_PDF in by and by[OLD_PDF]["alt_url"] == WWW_PDF
    assert all(i["available"] is None for i in items)           # not checked


def test_check_available_falls_back_to_other_host():
    sp = SupremePracticeAPI()
    calls = []

    def probe(url):
        calls.append(url)
        return ({"url": url, "status": 404} if "www." in url
                else {"url": url, "status": 206, "content_type": "application/pdf"})
    sp._probe = probe
    with _PublicDns():
        r = sp.check_available(WWW_PDF)
        assert r["available"] is True and r["resolved_url"] == OLD_PDF, r
        assert calls == [WWW_PDF, OLD_PDF]
        m = sp.get_material(WWW_PDF, verify=True)
        assert m["available"] is True and m["resolved_url"] == OLD_PDF and m["alt_url"] == OLD_PDF
        m0 = sp.get_material(WWW_PDF)                              # no probe by default
        assert m0["available"] is None and m0["type"] == "pdf"


def test_dead_on_both_hosts():
    sp = SupremePracticeAPI()
    sp._probe = lambda url: {"url": url, "status": 404}
    with _PublicDns():
        r = sp.check_available(WWW_PDF)
    assert r["available"] is False and r["error"] == "dead link on both hosts", r
    assert [t["url"] for t in r["tried"]] == [WWW_PDF, OLD_PDF]


def test_blocked_probe_is_not_reported_as_dead():
    sp = SupremePracticeAPI()
    sp._probe = lambda url: {"url": url, "status": 403}
    with _PublicDns():
        r = sp.check_available(WWW_PDF)
    assert r["available"] is None and r["tried"], r


# ── year filter / search ──────────────────────────────────────

def _seed(sp, key, items):
    sp._cache[key] = items


def _it(title, year, url="https://www.supremecourt.ge/files/upload-file/pdf/a%d.pdf"):
    return {"title": title, "url": url % hash(title) if "%d" in url else url, "year": year,
            "category": "echr_vs_georgia", "kind": "echr_translation", "authority_level": 7,
            "binding": False, "source_page": "", "available": None}


def test_year_filter_reports_skipped_undated():
    sp = SupremePracticeAPI()
    _seed(sp, "echr_vs_georgia", [_it("A v. Georgia", None), _it("B v. Georgia", None),
                                  _it("C v. Georgia", 2020), _it("D 2019 ruling", 2019)])
    r = sp.list_materials("echr_vs_georgia", year=2020)
    assert r["total"] == 1 and r["skipped_undated"] == 2, r
    assert "without a year" in r["note"]
    # every item undated -> explicit note that the filter cannot apply
    sp2 = SupremePracticeAPI()
    _seed(sp2, "echr_vs_georgia", [_it("A v. Georgia", None), _it("B v. Georgia", None)])
    r2 = sp2.list_materials("echr_vs_georgia", year=2020)
    assert r2["total"] == 0 and r2["skipped_undated"] == 2
    assert "cannot be applied" in r2["note"]
    r3 = sp2.list_materials("echr_vs_georgia")
    assert "skipped_undated" not in r3 and r3["total"] == 2
    assert "available=None" in r3["note"]


def test_search_materials_rejects_empty_query():
    sp = SupremePracticeAPI()
    for q in ("", "   ", None):
        assert "error" in sp.search_materials(q)


# ── journal ───────────────────────────────────────────────────

def test_journal_index_is_not_an_empty_issue():
    sp = SupremePracticeAPI()
    html = ('<h1>Archive</h1><a href="https://www.supremecourt.ge/journal/ka/issues/12">Issue 12</a>'
            '<a href="https://www.supremecourt.ge/journal/ka/issues/3">Issue 3</a>'
            '<a href="https://www.supremecourt.ge/journal/ka/issues/12">dup</a>')
    sp._fetch_text = lambda url, retries=2: html
    with _PublicDns():
        r = sp.get_material("https://www.supremecourt.ge/journal/ka/issues")
    assert r["type"] == "journal_index" and r["count"] == 2, r
    assert r["issues"][0]["url"].endswith("/issues/12") and r["issues"][0]["title"] == "Issue 12"
    assert "ARCHIVE INDEX" in r["note"] and "articles" not in r


def test_empty_issue_page_carries_note():
    sp = SupremePracticeAPI()
    sp._fetch_text = lambda url, retries=2: "<html><h1>Something</h1><p>nothing</p></html>"
    with _PublicDns():
        r = sp.get_material("https://www.supremecourt.ge/journal/ka/issues/7")
    assert r["type"] == "journal_issue" and r["articles"] == [] and "do not treat" in r["note"]


# ── pdf_text: readability ─────────────────────────────────────

GEORGIAN = ("საქართველოს უზენაესი სასამართლოს დიდი პალატა გადაწყვეტილება საქართველოს სახელით "
            "საქმე ას-664-635-2016 მოწინააღმდეგე მხარეები სამოქალაქო საპროცესო კოდექსის მუხლი ") * 5
ENGLISH = ("The Supreme Court held that the applicant had a right to a fair trial under "
           "Article 6 of the Convention and that the domestic courts failed to give reasons. ") * 5
JUNK = ('! "" # " $ "$ ! % " # $ !" $ & " " " $ \'!! $ \' $ $! \'( ( ! " # $ $ " $ # $ # !" ! ' * 12)


def test_readability_classifier():
    assert not pdf_text.page_unreadable(GEORGIAN)
    assert not pdf_text.page_unreadable(ENGLISH)
    assert pdf_text.page_unreadable(JUNK)
    assert pdf_text.page_unreadable("!\n\"\"#\n\" $\n\n\"$ !\n%\n\n\"\n\n#\n$\n\n!\"\n $\n\n&\n\n\" \"\n\"\t $\n\n'!!")  # ABA23 p3 shape
    assert not pdf_text.page_unreadable("")
    assert not pdf_text.page_unreadable("12")                                      # page number only
    assert not pdf_text.page_unreadable("1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20")  # numeric table
    # legacy-font text after conversion is Georgian -> readable
    assert not pdf_text.page_unreadable(pdf_text.legacy_to_unicode(
        "saqarTvelos uzenaesi sasamarTlos didi palata gadawyvetileba " * 5))
    # glyph-index junk made of control / private-use chars
    assert pdf_text.page_unreadable("\ue000\ue001\ue002 \ue003\ue004 " * 60)


def _make_pdf(pages):
    """Minimal PDF: one Helvetica text line per entry of `pages` (list of strings)."""
    objs = {}
    n = len(pages)
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objs[1] = "<< /Type /Catalog /Pages 2 0 R >>"
    objs[2] = f"<< /Type /Pages /Kids [{kids}] /Count {n} >>"
    font_id = 3 + 2 * n
    for i, text in enumerate(pages):
        pid, cid = 3 + 2 * i, 4 + 2 * i
        esc = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 40 700 Td ({esc}) Tj ET"
        objs[pid] = (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                     f"/Contents {cid} 0 R /Resources << /Font << /F1 {font_id} 0 R >> >> >>")
        objs[cid] = f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream"
    objs[font_id] = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    out = b"%PDF-1.4\n"
    offs = {}
    for k in sorted(objs):
        offs[k] = len(out)
        out += f"{k} 0 obj\n{objs[k]}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for k in sorted(objs):
        out += f"{offs[k]:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def _no_pdfium():
    """pypdfium2 is an optional dependency (pdf_text imports it lazily); the PDF
    end-to-end tests need it — under a bare `uvx pytest` it is absent."""
    try:
        import pypdfium2  # noqa: F401
    except ImportError:
        print("  (skipped: pypdfium2 not installed — run with `uv run`)")
        return True
    return False



def test_pdf_unreadable_detected_end_to_end():
    if _no_pdfium():
        return
    junk_line = "! # $ % & ' ( ) * + , - . / : ; < = > ? @ [ ] ^ { | } ~ ! # $ % & ' ( ) * + , - . / "
    data = _make_pdf([junk_line, junk_line, junk_line])
    r = pdf_text.extract_pdf_text(data)
    assert r["unreadable"] is True and r["text"] == "" and r["chars"] == 0, r
    assert r["unreadable_pages"] == [1, 2, 3] and r["sample"] and "no usable Unicode" in r["warning"]
    assert r["legacy_font_fixed"] is False and "Converted" not in r.get("note", "")
    assert "error" not in r
    s = pdf_text.search_pdf(data, "article")
    assert s["unreadable"] is True and "warning" in s and "error" in s and s["total"] is None


def test_pdf_english_and_mixed_not_flagged():
    if _no_pdfium():
        return
    eng = "The court held that the applicant had a right to a fair trial under the Convention."
    data = _make_pdf([eng, eng, eng])
    r = pdf_text.extract_pdf_text(data)
    assert r["unreadable"] is False and "unreadable_pages" not in r and "fair trial" in r["text"]
    # one junk page among good ones: that page is blanked, document stays readable
    junk_line = "! # $ % & ' ( ) * + , - . / : ; < = > ? @ [ ] ^ { | } ~ ! # $ % & ' ( ) * + , - . / "
    r = pdf_text.extract_pdf_text(_make_pdf([eng, junk_line, eng]))
    assert r["unreadable"] is False and r["unreadable_pages"] == [2] and "warning" in r
    assert "fair trial" in r["text"] and "$" not in r["text"]
    s = pdf_text.search_pdf(_make_pdf([eng, junk_line, eng]), "fair trial")
    assert s["total"] == 2 and s["unreadable_pages"] == [2]


# ── pdf_text: truncation flags / clamping ─────────────────────

def test_pages_truncated_and_clamping():
    if _no_pdfium():
        return
    page = "Page text number %d about the fair trial right of the applicant."
    data = _make_pdf([page % i for i in range(1, 6)])
    r = pdf_text.extract_pdf_text(data, max_pages=2)
    assert (r["pages_total"], r["pages_extracted"], r["pages_truncated"], r["text_truncated"]) == (5, 2, True, True)
    r = pdf_text.extract_pdf_text(data)
    assert (r["pages_extracted"], r["pages_truncated"], r["text_truncated"]) == (5, False, False)
    for bad in (0, -1, -50, None):
        r = pdf_text.extract_pdf_text(data, max_pages=bad)
        assert r["pages_extracted"] == 5 and not r["pages_truncated"], bad
    # char paging: negative offset clamped, truncation flagged
    r = pdf_text.extract_pdf_text(data, offset_chars=-10, max_chars=20)
    assert r["offset_chars"] == 0 and len(r["text"]) == 20 and r["text_truncated"] is True
    r = pdf_text.extract_pdf_text(data, offset_chars=10 ** 6)
    assert r["text"] == "" and r["text_truncated"] is False
    # page-cut AND whole text returned -> still truncated
    r = pdf_text.extract_pdf_text(data, max_pages=2, max_chars=10 ** 6)
    assert r["text_truncated"] is True
    # search clamps bad numeric args instead of misbehaving
    s = pdf_text.search_pdf(data, "fair trial", max_results=-3, context=-50)
    assert s["total"] == 5 and s["matches"] == []


# ── pdf_text: SSRF ────────────────────────────────────────────

def test_download_pdf_refuses_internal_urls():
    with _NoNet():
        for bad in ("file:///etc/passwd", "http://127.0.0.1/a.pdf", "http://169.254.169.254/",
                    "http://[::1]/a.pdf", "ftp://example.com/a.pdf", "http://u:p@example.com/a.pdf"):
            r = pdf_text.download_pdf(bad)
            assert isinstance(r, dict) and r["error"].startswith("Refused"), (bad, r)
        r = pdf_text.extract_pdf_text("http://127.0.0.1/a.pdf")
        assert r["error"].startswith("Refused") and r["url"]


def test_download_pdf_refuses_redirect_into_private_space():
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
            self.end_headers()

        def log_message(self, *a):
            pass
    # the first hop is loopback -> already refused before connecting
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        r = pdf_text.download_pdf(f"http://127.0.0.1:{srv.server_port}/x.pdf")
        assert r["error"].startswith("Refused")
        # a public first hop that redirects inward: simulate with the handler directly
        h = court_api._SafeRedirectHandler()
        req = urllib.request.Request("https://example.com/x.pdf")
        try:
            h.redirect_request(req, None, 302, "Found", {}, f"http://127.0.0.1:{srv.server_port}/")
        except Exception as e:
            assert "refused" in str(e)
        else:
            raise AssertionError("redirect to loopback allowed")
    finally:
        srv.shutdown()


# ══════════════════════════════════════════════════════════════════
# court_registers_api.py
# ══════════════════════════════════════════════════════════════════
import json
import re
from datetime import date

import court_registers_api as cr
from court_registers_api import (PublicNotificationAPI, InsolvencyAPI, HearingScheduleAPI,
                                 _parse_date, _parse_insolvency_html,
                                 _parse_insolvency_detail,
                                 _normalize_notification, _normalize_hearing)

INS_DETAIL = (Path(__file__).resolve().parent / "fixtures" / "courts"
              / "insolvency_detail.html").read_text(encoding="utf-8")

PN_OK = json.dumps({"success": True, "data": {"Total": 3, "Items": [{
    "Id": 1, "InstanceId": 1, "CaseNo": "130210126000001", "Court": "სასამართლო 1",
    "CourtCode": "013", "PublicMessageType": "განჩინება", "PublicNotificationTypeId": 1,
    "Addressee": "პირი 1,  \r\n", "Participants": "პირი 1,  \r\nსს ,,ბანკი\",  \r\n",
    "PublishDate": "/Date(1795096110304)/", "Period": 7}]}})

INS_HTML = '''<div id="InsolvencyDocs" class="publickInfoCont publickInfoList">
<input type="hidden" id="dataCount" value="32" /><input type="hidden" id="currentPage" />
<ul><li><span>თარიღი</span><span>საქმის ნომერი</span></li>
<li class="sl" data-sound="x"><a href="/Insolvency/InsolvencyInner?docId=111&amp;instanceId=1" alt="" title="">
<span> <span>19.11.2026 19:45</span></span><span>330210326000111</span><span>თბილისის საქალაქო სასამართლო</span>
<span>მოსამართლე 1</span><span>პირი 1, შპს ბანკი</span><span>ნახვა</span></a></li>
<li class="sl"><a href="/Insolvency/InsolvencyInner?docId=222&instanceId=1"><span> <span>12.11.2026 17:41</span></span><span>330210326000222</span><span>ქუთაისის საქალაქო სასამართლო</span><span></span><span>შპს ბანკი</span><span>ნახვა</span></a></li>
</ul></div>'''

HEAR_OK = json.dumps({"success": True, "data": [
    {"date": "20/11/2026 14:00", "sides": "პირი 1, სს ბანკი", "room": "58",
     "judge": "მოსამართლე 1", "type": 2}]})


def _boom(*a, **k):
    raise AssertionError("network used")


def _assert_envelope(r):
    w = r["warning"]
    assert w["ka"] and w["en"] and w["agent_instruction"]
    assert r["coverage"] and r["source"]["url"] and "query" in r and "total" in r
    for it in r["items"]:
        assert it["match"] == "name_only" and "authority_level" in it and it["kind"]


def test_parse_date_formats():
    assert _parse_date("2026-11-05") == date(2026, 11, 5)
    assert _parse_date("05/11/2026") == date(2026, 11, 5)
    assert _parse_date("05.11.2026") == date(2026, 11, 5)
    assert _parse_date(None) is None and _parse_date("") is None
    for bad in ("11-05-2026", "2026/11/05", "2026-13-01", "yesterday", "5.11.26"):
        try:
            _parse_date(bad)
        except ValueError as e:
            assert "YYYY-MM-DD" in str(e)
        else:
            raise AssertionError(bad)


def test_normalize_notification():
    it = _normalize_notification(json.loads(PN_OK)["data"]["Items"][0])
    assert it["publish_date"] == "2026-11-19"
    assert it["addressee"] == ["პირი 1"]
    assert it["participants"] == ["პირი 1", 'სს ,,ბანკი"']
    assert it["period_days"] == 7 and it["kind"] == "court_notice"
    assert it["match"] == "name_only" and it["authority_level"] == 0


def test_notification_search_ok_and_payload():
    api = PublicNotificationAPI()
    seen = {}

    def fake(url, method="GET", json_payload=None, accept_json=False, retries=2):
        seen.update(json_payload)
        return PN_OK
    api._request = fake
    r = api.search(party="ბანკი", date_from="01.11.2026", date_to="20/11/2026", take=999, skip=-5)
    assert seen["PublishDateFrom"] == "2026-11-01" and seen["PublishDateTo"] == "2026-11-20"
    assert seen["Take"] == 50 and seen["Skip"] == 0 and seen["Texts"] == ["ბანკი"]
    assert r["total"] == 3 and len(r["items"]) == 1 and r["has_more"] is True
    _assert_envelope(r)


def test_notification_success_false_and_http_errors():
    api = PublicNotificationAPI()
    api._request = lambda *a, **k: json.dumps({"success": False, "message": "x"})
    r = api.search(party="ბანკი")
    assert "error" in r and "items" not in r
    api._request = lambda *a, **k: "ERROR: HTTP Error 500: boom"
    r = api.search(party="ბანკი")
    assert r["error"] and r["retryable"] is True and "source" in r
    api._request = lambda *a, **k: "ERROR: HTTP Error 404: nope"
    assert api.search(party="ბანკი")["retryable"] is False
    api._request = lambda *a, **k: "<html>blocked</html>"
    assert "error" in api.search(party="ბანკი")
    api._request = lambda *a, **k: json.dumps({"success": True, "data": {"nope": 1}})
    assert "error" in api.search(party="ბანკი")


def test_empty_and_short_search_rejected_without_network():
    pn, ins, hs = PublicNotificationAPI(), InsolvencyAPI(), HearingScheduleAPI()
    for a in (pn, ins, hs):
        a._request = _boom
        a._post_form = _boom
    assert "empty search" in pn.search()["error"]
    assert "error" in ins.search()
    assert "error" in pn.search(party="აბ")
    assert "error" in ins.search(party="  ab ")
    assert "error" in hs.search()
    assert "error" in hs.search(date_from="2026-11-20")   # date-only would be a dump
    assert "error" in hs.search(party="ბანკი", court="nowhere")
    assert "error" in hs.search(party="ბანკი", category="weird")
    assert "error" in pn.search(party="ბანკი", date_from="31/31/2026")
    assert "error" in pn.search(party="ბანკი", date_from="2026-12-01", date_to="2026-11-01")


def test_parse_insolvency_html():
    p = _parse_insolvency_html(INS_HTML)
    assert p["total"] == 32 and len(p["items"]) == 2
    a, b = p["items"]
    assert a["doc_id"] == "111" and a["instance_id"] == "1"
    assert a["filed_date"] == "2026-11-19" and a["filed_time"] == "19:45"
    assert a["case_no"] == "330210326000111" and a["parties"] == "პირი 1, შპს ბანკი"
    assert a["url"] == "https://ecourt.ge/Insolvency/InsolvencyInner?docId=111&instanceId=1"
    assert b["judge"] == "" and b["court"] == "ქუთაისის საქალაქო სასამართლო"
    assert a["kind"] == "insolvency_filing" and a["match"] == "name_only" and a["authority_level"] == 0


def test_insolvency_zero_ok_but_layout_change_is_error():
    zero = ('<div id="InsolvencyDocs"><input type="hidden" id="dataCount" value="0" />'
            '<ul><li><span>თარიღი</span></li></ul></div>')
    assert _parse_insolvency_html(zero) == {"total": 0, "items": []}
    assert "layout changed" in _parse_insolvency_html("<html>new design</html>")["error"]
    changed = ('<div id="InsolvencyDocs"><input id="dataCount" value="5" />'
               '<a href="/Insolvency/InsolvencyInner?docId=1&instanceId=1"><div>x</div></a></div>')
    assert "layout changed" in _parse_insolvency_html(changed)["error"]
    nothing = '<div id="InsolvencyDocs"><input id="dataCount" value="25" /></div>'
    assert "error" in _parse_insolvency_html(nothing, page=1)
    assert _parse_insolvency_html(nothing, page=9) == {"total": 25, "items": []}


def test_insolvency_search_url_dates_and_result():
    api = InsolvencyAPI()
    seen = {}

    def fake(url, *a, **k):
        seen["url"] = url
        return INS_HTML
    api._request = fake
    r = api.search(party="ბანკი", date_from="2026-11-01", date_to="2026-11-20",
                   court_code="033", page=1)
    assert "FromDate=01.11.2026" in seen["url"] and "ToDate=20.11.2026" in seen["url"]
    assert "CouCode=033" in seen["url"] and "PageNumber=1" in seen["url"]
    assert r["total"] == 32 and r["has_more"] is True and len(r["items"]) == 2
    _assert_envelope(r)
    api._request = lambda *a, **k: "<html>captcha</html>"
    assert "layout changed" in api.search(party="ბანკი")["error"]
    api._request = lambda *a, **k: "ERROR: timed out"
    assert api.search(party="ბანკი")["retryable"] is True


def test_insolvency_courts_helper():
    page = ('<select name="CouCode" id="couCode"><option value="" selected>ყველა</option>'
            '<option value="033">თბილისის საქალაქო სასამართლო</option></select>')
    api = InsolvencyAPI()
    api._request = lambda *a, **k: page
    assert api.courts()["courts"] == [{"code": "033", "name": "თბილისის საქალაქო სასამართლო"}]
    api._request = lambda *a, **k: "<html></html>"
    assert "error" in api.courts()


def test_parse_insolvency_detail_fields_and_attachments():
    d = _parse_insolvency_detail(INS_DETAIL)
    assert "error" not in d, d
    assert d["published"] == "2026-11-24T09:55"
    assert (d["published_date"], d["published_time"]) == ("2026-11-24", "09:55")
    assert d["case_no"] == "330210326013680479"
    assert d["court"] == "თბილისის საქალაქო სასამართლო"
    assert d["judge"] == "მოსამართლე 1"
    assert d["participants"] == ["პირი 1", "შპს ბანკი"]
    att = d["attachments"]
    assert len(att) == 3
    assert att[0]["title"] == "განჩინება" and att[0]["timestamp"] == "2026-12-03T17:48"
    assert att[0]["file_id"] == "5211"
    assert att[0]["url"] == ("https://ecourt.ge/Insolvency/DownloadFile?"
                             "docId=13680479&insolvenclyFileId=5211&instanceId=1")
    assert att[1]["file_id"] == "5191" and att[1]["timestamp"] == "2026-11-24T09:55"
    assert att[2]["timestamp"] == "2026-11-25"
    assert "error" in _parse_insolvency_detail("<html>changed</html>")
    assert "layout changed" in _parse_insolvency_detail(
        INS_DETAIL.replace("publickInnerFiles", "otherFiles"))["error"]
    assert "layout changed" in _parse_insolvency_detail(
        INS_DETAIL.replace("conversationInnerHeader", "otherHeader"))["error"]


def test_insolvency_get_detail_and_links_not_fetched(monkeypatch):
    api = InsolvencyAPI()
    calls = []
    api._request = lambda url, *a, **k: calls.append(url) or INS_DETAIL
    import pdf_text
    monkeypatch.setattr(pdf_text, "extract_pdf_text",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("PDF fetched by default")))
    r = api.get("13680479", 1)
    assert calls == ["https://ecourt.ge/Insolvency/InsolvencyInner?docId=13680479&instanceId=1"]
    assert r["case_no"] == "330210326013680479" and r["published"] == "2026-11-24T09:55"
    assert len(r["attachments"]) == 3 and all("text" not in a for a in r["attachments"])
    assert r["kind"] == "insolvency_filing" and r["match"] == "name_only"
    assert r["authority_level"] == 0 and r["warning"]["agent_instruction"]
    assert r["coverage"] and "not a ruling" in r["note"]
    assert r["text_attachments_fetched"] == 0 and "text_attachments_skipped" not in r


def test_insolvency_get_with_text_bounded_and_scrubbed(monkeypatch):
    api = InsolvencyAPI()
    api._wait_rate_limit = lambda: None
    api._request = lambda *a, **k: INS_DETAIL
    import pdf_text
    calls = []

    def fake_extract(url, max_pages=None, max_chars=0):
        calls.append({"url": url, "max_pages": max_pages, "max_chars": max_chars})
        return {"text": "Case text 01001000001 and more", "chars": 31,
                "text_truncated": True, "pages": 2, "pages_extracted": 1}

    monkeypatch.setattr(pdf_text, "extract_pdf_text", fake_extract)
    r = api.get(13680479, 1, with_text=True, max_chars=100000)
    assert len(calls) == 2 and calls[0]["max_pages"] == 20
    assert all(c["max_chars"] == 50000 for c in calls)
    assert calls[0]["url"] == ("https://ecourt.ge/Insolvency/DownloadFile?"
                               "docId=13680479&insolvenclyFileId=5211&instanceId=1")
    assert r["text_attachments_fetched"] == 2 and r["text_attachments_skipped"] == 1
    assert all("text" in a for a in r["attachments"][:2])
    assert "text" not in r["attachments"][2]
    assert "01001000001" not in json.dumps(r, ensure_ascii=False)
    assert "[withheld]" in r["attachments"][0]["text"]
    assert r["attachments"][0]["text_truncated"] is True


def test_insolvency_get_errors_are_structured():
    api = InsolvencyAPI()
    api._request = lambda *a, **k: "ERROR: HTTP Error 404: Not Found"
    r = api.get("1", "1")
    assert (r["error_code"], r["http_status"], r["retryable"]) == ("not_found", 404, False)
    api._request = lambda *a, **k: "ERROR: HTTP Error 500: Server Error"
    r = api.get("1", "1")
    assert (r["error_code"], r["http_status"], r["retryable"]) == ("http_error", 500, True)
    api._request = lambda *a, **k: "ERROR: timed out"
    r = api.get("1", "1")
    assert r["error_code"] == "network_error" and r["retryable"] is True
    api._request = lambda *a, **k: "<html><body>changed</body></html>"
    r = api.get("1", "1")
    assert r["error_code"] == "layout_changed" and "layout changed" in r["error"]


def test_insolvency_get_rejects_bad_ids_without_network():
    api = InsolvencyAPI()
    api._request = lambda *a, **k: (_ for _ in ()).throw(AssertionError("network used"))
    for args, kwargs in ((("abc", "1"), {}), (("1", "x"), {}), (("", "1"), {}),
                         (("1", ""), {}), (("1", "1"), {"max_chars": "many"})):
        r = api.get(*args, **kwargs)
        assert r["error_code"] == "invalid_input" and "error" in r


def test_insolvency_get_scrubs_personal_numbers():
    html = INS_DETAIL.replace("მოსამართლე 1", "01001000001").replace("პირი 1", "01001000002")
    api = InsolvencyAPI()
    api._request = lambda *a, **k: html
    r = api.get("13680479", 1)
    blob = json.dumps(r, ensure_ascii=False)
    assert not re.search(r"(?<!\d)\d{11}(?!\d)", blob)
    assert r["judge"] == "[withheld]" and r["participants"][0] == "[withheld]"
    assert "01001000001" not in blob and "01001000002" not in blob


def test_normalize_hearing():
    it = _normalize_hearing(json.loads(HEAR_OK)["data"][0], "სასამართლო")
    assert it["hearing_date"] == "2026-11-20" and it["hearing_time"] == "14:00"
    assert it["case_category"] == "civil" and it["room"] == "58"
    assert it["kind"] == "hearing" and it["match"] == "name_only" and "authority_level" in it


def test_hearing_search_ok_form_fields_and_errors():
    api = HearingScheduleAPI()
    seen = {}

    def fake(url, fields, referer=""):
        seen.update(fields)
        seen["url"] = url
        return HEAR_OK
    api._post_form = fake
    r = api.search(party="ბანკი", date_from="2026-11-20", date_to="05.12.2026", category="civil")
    assert seen["dateFrom"] == "11/20/2026" and seen["dateTo"] == "12/05/2026"
    assert seen["categoryId"] == 2 and seen["page"] == 0
    assert seen["url"].endswith("/ka/Sessions/Search")
    assert r["total"] == 1 and r["has_more"] is False and r["query"]["dates_defaulted"] is False
    _assert_envelope(r)
    api._post_form = lambda *a, **k: json.dumps({"success": False})
    assert "error" in api.search(party="ბანკი")
    api._post_form = lambda *a, **k: "<!DOCTYPE html><html>home</html>"
    assert "error" in api.search(party="ბანკი")
    api._post_form = lambda *a, **k: json.dumps({"success": True, "data": None})
    assert "error" in api.search(party="ბანკი")
    api._post_form = lambda *a, **k: "ERROR: HTTP Error 503: down"
    assert api.search(party="ბანკი")["retryable"] is True


def test_hearing_default_dates():
    api = HearingScheduleAPI()
    api._post_form = lambda *a, **k: HEAR_OK
    q = api.search(party="ბანკი")["query"]
    assert q["dates_defaulted"] is True and q["date_from"] <= q["date_to"]


def test_warning_text_content():
    assert "namesake" in cr.WARNING["en"] and "not a judgment" in cr.WARNING["en"]
    assert "personal number" in cr.WARNING["en"]


# ══════════════════════════════════════════════════════════════════
# ip_api.py (Sakpatenti)
# ══════════════════════════════════════════════════════════════════
import sys

from ip_api import SakpatentiAPI, _parse_results, _parse_detail, ROBOTS_NOTE

_HEAD = """<span>რეზულტატი 1-{n}
 სულ: {total}</span>"""

_TM_ROW = """<div class="element-section"><div class="box light"><header>
<div class="span8 entities">სასაქონლო ნიშანი /
<span class="entity-type"><span class="img_with_tooltip"><img style="height:48px;" src="/media/xml_images/3_1_2.jpg"></span></span></div>
<div class="span3 entities">სტატუსი<br />
<span class="entity-type">ნიშანი რეგისტრირებულია</span></div></header>
<dl class="main-info"><dt class="decision">საიდენტიფიკაციო ნომერი</dt>
<dd><a href="/ka/search_engine/view/777/3/" class="bold">777/3</a></dd>
<dt class="decision">რეგ. ნომერი/საერთ. რეგ. ნომერი</dt><dd>39420</dd>
<dt class="decision">რეგისტრაციის თარიღი</dt><dd>2025-03-05</dd>
<dt class="decision">ვადის გასვლის თარიღი</dt><dd>- - - </dd></dl>
<dl><dt class="decision">საქონელი/ მომსახურება</dt><dd>32, 35</dd>
<dt class="decision">მფლობელი/განმცხადებელი</dt><dd>
   შპს ტესტ კომპანი
</dd></dl></div></div>"""

_PATENT_ROW = """<div class="element-section"><header>
<div class="span8 entities">დასახელება <br />
<span class="entity-type">ტესტ ხერხი</span></div>
<div class="span3 entities">სტატუსი<br /><span class="entity-type">პატენტი გაუქმებულია</span></div></header>
<dl><dt class="decision">საქმის ნომერი</dt><dd><a href="/ka/search_engine/view/13257/1/">13257/1</a></dd>
<dt class="decision">პატენტის ნომერი /რეგისტრირებული სასარგებლო მოდელის ნომერი</dt><dd>P 2015 6377 B</dd>
<dt class="decision">შეტანის თარიღი</dt><dd>2013-11-06</dd>
<dt class="decision">განმცხადებელი /  მფლობელი</dt><dd>შპს ტესტ</dd></dl>
<dl><dt>რეფერატი</dt><dd class="describe">მოკლე</dd><dd class="popup_div">გრძელი</dd></dl></div>"""


def _page(rows, total, n=None):
    return _HEAD.format(n=n if n is not None else len(rows), total=total) + "".join(rows)


def _api(html):
    api = SakpatentiAPI(rate_limit=0)
    api.calls = []

    def fake(url):
        api.calls.append(url)
        return html
    api._http_get = fake
    return api


def test_parse_trademark_row():
    r = _parse_results(_page([_TM_ROW], 1))
    assert r["total"] == 1 and r["has_more"] is False
    it = r["items"][0]
    assert it["record_id"] == "777/3"
    assert it["registration_number"] == "39420"
    assert it["registration_date"] == "2025-03-05"
    assert it["expiry_date"] is None          # "- - -" is missing, not a date
    assert it["classes"] == ["32", "35"]
    assert it["owner"] == "შპს ტესტ კომპანი"
    assert it["status"] == "ნიშანი რეგისტრირებულია"
    assert it["image_url"].startswith("https://www.sakpatenti.gov.ge/media/")


def test_parse_patent_row_and_has_more():
    r = _parse_results(_page([_PATENT_ROW], 45, n=20))
    it = r["items"][0]
    assert it["title"] == "ტესტ ხერხი"
    assert it["registration_number"] == "P 2015 6377 B"
    assert it["application_number"] == "13257/1"
    assert it["abstract"] == "მოკლე"
    assert r["has_more"] is True


def test_zero_results_is_not_an_error():
    r = _parse_results(_HEAD.format(n=0, total=0))
    assert r["total"] == 0 and r["items"] == []


def test_layout_changed_is_error_not_zero():
    r = _parse_results("<html><body>Something else entirely</body></html>")
    assert "error" in r and "layout changed" in r["error"] and "total" not in r
    r2 = _parse_results("<div>სულ: 5</div>")      # total but no rows
    assert "error" in r2
    api = _api("<html>redesigned</html>")
    out = api.search_trademarks(owner="ტესტი")
    assert "error" in out and "items" not in out


def test_search_result_shape_and_warning():
    api = _api(_page([_TM_ROW], 1))
    r = api.search_trademarks(owner="ტესტ კომპანი")
    assert r["total"] == 1 and r["items"][0]["match"] == "name_only"
    assert r["items"][0]["kind"] == "trademark"
    assert r["robots_note"] == ROBOTS_NOTE
    for k in ("ka", "en", "agent_instruction"):
        assert r["warning"][k]
    assert r["source"]["url"].startswith("https://www.sakpatenti.gov.ge")
    assert r["query"]["owner"] == "ტესტ კომპანი"
    assert "filter0=owner" in api.calls[0] and "tmsearch_get_data/3/" in api.calls[0]


def test_number_search_not_name_only_and_identical():
    api = _api(_page([_TM_ROW], 1))
    r = api.search_trademarks(number="39420")
    assert "match" not in r["items"][0]
    assert "registration_number" in api.calls[0] and "identical" in api.calls[0]


def test_kind_endpoints():
    for meth, no, field in (("search_patents", "1", "invention_title"),
                            ("search_designs", "4", "design_design_name")):
        api = _api(_page([_PATENT_ROW], 1))
        getattr(api, meth)(name="ხერხი")
        assert f"tmsearch_get_data/{no}/" in api.calls[0] and field in api.calls[0]


def test_input_validation():
    api = _api("unused")
    assert "error" in api.search_trademarks()
    assert "error" in api.search_trademarks(owner="x")
    assert "error" in api.search_trademarks(owner="   ")
    assert "error" in api.search_trademarks(number="<script>")
    assert "error" in api.search_trademarks(owner="ტესტი", match="regex")
    assert "error" in api.search_trademarks(owner="ტესტი", page="abc")
    assert "error" in api._search("copyright", owner="ტესტი")
    assert "error" in api.get_record("trademark", "12; drop")
    assert "error" in api.get_record("book", "1")
    assert api.calls == []                       # nothing requested for bad input
    api.search_trademarks(owner="ტესტი", page=-5)
    assert api.calls[0].count("page=&") == 1     # page clamped to 1 -> empty page param


def test_cache_hit_makes_no_second_request():
    api = _api(_page([_TM_ROW], 1))
    api.search_trademarks(owner="ტესტი")
    api.search_trademarks(owner="ტესტი")
    assert len(api.calls) == 1
    api.search_trademarks(owner="ტესტი", page=2)
    assert len(api.calls) == 2


def test_cache_eviction_and_ttl():
    api = _api(_page([_TM_ROW], 1))
    api.CACHE_MAX = 2
    for i in range(3):
        api.search_trademarks(owner=f"ტესტი{i}")
    assert len(api._cache) == 2
    api.CACHE_TTL = -1
    api.search_trademarks(owner="ტესტი2")
    assert len(api.calls) == 4                   # expired entry refetched


def test_http_error_structured_and_not_cached():
    api = SakpatentiAPI(rate_limit=0)
    seq = iter(["ERROR: HTTP 503 Service Unavailable", "ERROR: HTTP 404 Not Found"])
    api._http_get = lambda url: next(seq)
    r = api.search_trademarks(owner="ტესტი")
    assert r["error"].startswith("ERROR") and r["retryable"] is True and "items" not in r
    r = api.search_trademarks(owner="ტესტი")
    assert r["retryable"] is False
    assert len(api._cache) == 0


_DETAIL = """<div class="larger-printing">
<div class="row title">რეგისტრაცია</div>
<div class="row"><div class="col-xs-5">საიდენტიფიკაციო ნომერი</div><div class="col-xs-7">777/3</div></div>
<div class="row"><div class="col-xs-5">შეტანის თარიღი</div><div class="col-xs-7">2025-02-13</div></div>
<div class="row"><div class="col-xs-5">სტატუსი</div><div class="col-xs-7" style="font-weight:bold;">ნიშანი რეგისტრირებულია</div></div>
<div class="row title">განმცხადებელი</div>
<div class="row"><div class="col-xs-5">სახელი</div><div class="col-xs-7">
 შპს ტესტ კომპანი
</div></div>
<div class="row"><div class="col-xs-5">მისამართი</div><div class="col-xs-7">ტესტ ქუჩა 1</div></div>
<div class="row title">წარმომადგენელი</div>
<div class="row"><div class="col-xs-5">სახელი</div><div class="col-xs-7">წარმომადგენელი X</div></div>
<div class="row title">სასაქონლო ნიშანი</div>
<div class="row"><div class="col-xs-5">ნიშნის გამოსახულება</div><div class="col-xs-7"><img src="/media/xml_images/3_1_2.jpg"></div></div>
<div class="row"><div class="col-xs-5">ნიშნის სიტყვიერი ნაწილი</div><div class="col-xs-7">TESTMARK</div></div>
<div class="row"><div class="col-xs-5">ნიშნის სიტყვიერი ნაწილის ტრანსლიტერაცია</div><div class="col-xs-7">TESTMARK-TR</div></div>
<div class="row"><div class="col-xs-5">საქონლის და/ან მომსახურების კლასები (ნიცის კლასიფიკაცია)</div><div class="col-xs-7">32</div></div>
</div></div><!-- Content -->"""


def test_parse_detail():
    r = _parse_detail(_DETAIL)
    assert r["title"] == "TESTMARK"
    assert r["status"] == "ნიშანი რეგისტრირებულია"
    assert r["application_number"] == "777/3" and r["application_date"] == "2025-02-13"
    assert r["applicant"] == "შპს ტესტ კომპანი" and r["representative"] == "წარმომადგენელი X"
    assert r["classes_nice"] == ["32"]
    assert r["image_urls"] == ["https://www.sakpatenti.gov.ge/media/xml_images/3_1_2.jpg"]
    assert "address" in r["omitted_personal_data"]
    labels = [f["label"] for s in r["sections"] for f in s["fields"]]
    assert "მისამართი" not in labels


def test_parse_detail_layout_changed():
    assert "error" in _parse_detail("<html>not a record</html>")
    assert "error" in _parse_detail('<div class="larger-printing"></div>')


def test_get_record_wrapper_and_cache():
    api = _api(_DETAIL)
    r = api.get_record("trademark", "777/3")
    assert r["record"]["title"] == "TESTMARK" and r["robots_note"] == ROBOTS_NOTE
    assert r["warning"]["agent_instruction"]
    assert r["record"]["detail_url"].endswith("/ka/search_engine/view/777/3/")
    api.get_record("tm", "777")
    assert len(api.calls) == 1


if __name__ == "__main__":
    from _harness import run
    run(globals())
