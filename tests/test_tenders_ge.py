"""Offline regression tests for tenders_ge_api.py (tenders.ge, opt-in Tier 2).

Every test stubs the transport (`_fetch`) with saved, sanitized, live-shape fixtures
from tests/fixtures/tenders_ge/ or a mutation of one — no network I/O.
Run from the repo root:

    uv run --no-project --with pytest --with "mcp>=1.0.0,<2.0.0" --with pypdfium2 python -m pytest -q tests/test_tenders_ge.py
"""

import inspect
import json
import re
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import tenders_ge_api as tg  # noqa: E402
from tenders_ge_api import TendersGeAPI  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "tenders_ge"
BASE = TendersGeAPI.BASE
NO_PN = re.compile(r"(?<!\d)\d{11}(?!\d)")


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def _api(monkeypatch, routes, rate_limit=0.0):
    """TendersGeAPI with a fake `_fetch`: routes = {substring: str | fn(url)}."""
    TendersGeAPI._cls_last[0] = 0.0
    api = TendersGeAPI(rate_limit=rate_limit)
    log = []

    def fake(url, data=None, headers=None, retries=1, json_body=None, method=None, max_bytes=None):
        log.append({"url": url, "data": data, "json_body": json_body, "method": method,
                    "max_bytes": max_bytes})
        for key, v in routes.items():
            if key in url:
                return v(url) if callable(v) else v
        raise AssertionError(f"unexpected URL: {url}")

    monkeypatch.setattr(api, "_fetch", fake)
    return api, log


def _query(url: str) -> dict:
    """Query string -> {name: [values]} (brackets preserved)."""
    return urllib.parse.parse_qs(urllib.parse.urlparse(url).query, keep_blank_values=True)


def assert_envelope(r: dict, source_url=None):
    """Source/tier/warning envelope + no 11-digit personal number in any string."""
    assert r["source"] == "tenders.ge"
    assert r["opt_in"] is True and r["tier"] == 2
    assert isinstance(r.get("source_url"), str) and r["source_url"].startswith(BASE)
    if source_url is not None:
        assert r["source_url"] == source_url
    w = r["warning"]
    assert w["ka"] and w["en"] and w["agent_instruction"]
    assert "tenders.ge/terms" in w["en"] and "Tenders.ge administration" in w["en"]
    assert "tenders.procurement.gov.ge" in w["en"]
    assert "Tier 2" in w["en"] and "opt-in" in w["en"]
    assert "11-digit" in w["en"]
    assert "tenders.procurement.gov.ge" in w["ka"]
    assert "Tier 2" in w["ka"] and "opt-in" in w["ka"]
    assert "source_url" in w["agent_instruction"]
    assert "bulk" in w["agent_instruction"].lower()
    assert not NO_PN.search(json.dumps(r, ensure_ascii=False))


# ══════════════════════════ search: parsing ══════════════════════════

def test_search_keyword_url_parse_and_fields(monkeypatch):
    api, log = _api(monkeypatch, {"keyword=": fx("search_keyword.html")})
    r = api.search(query="ქაღალდი")
    assert len(log) == 1
    url = log[0]["url"]
    assert log[0]["max_bytes"] == TendersGeAPI.PAGE_MAX_BYTES
    assert url.startswith(BASE + "/?")
    assert "%E1%E3%83%A5" in url or "%E1%83%A5" in url
    q = _query(url)
    assert q["keyword"] == ["ქაღალდი"]
    assert q["page"] == ["1"]
    assert "filter" not in q and "tag" not in q
    assert_envelope(r, url)

    assert r["total"] == 164 and r["total_pages"] == 4
    assert r["page"] == 1 and r["page_size"] == 50
    assert r["has_more"] is True and r["complete"] is True and r["truncated"] is False
    assert r["note"] == ""
    assert len(r["items"]) == 50
    assert len({it["id"] for it in r["items"]}) == 50
    assert r["applied"]["query"] == "ქაღალდი"
    assert r["applied"]["page"] == 1 and r["applied"]["filter"] == 0
    assert set(["city", "region", "value", "sort"]).issubset(set(r["not_applied"]))

    first = r["items"][0]
    assert first == {
        "id": 33040,
        "url": BASE + "/ka/tenders/33040/natakhtari.html",
        "title": "ტენდერი ბრენდირებული ქაღალდის ჭიქების შესყიდვაზე",
        "reference": None,
        "buyer": "ლომისი",
        "buyer_alias": "natakhtari",
        "announcement_day_text": "21-დეკ",
        "deadline_day_text": "31-დეკ",
        "is_new": True,
        "is_vip": False,
        "is_etender": False,
        "has_price_table": False,
        "changed": False,
        "status": None,
        "note": "",
    }
    by_id = {it["id"]: it for it in r["items"]}
    # E badge + "ცვლილება" button (changed), no fabricated year in the day-month values
    second = by_id[32962]
    assert second["title"] == ("ტენდერი ქაღალდის ხელსახოცის (სენსორული დისპენსერისთვის) და "
                               "ტუალეტის ქაღალდის შესყიდვაზე")
    assert second["is_etender"] is True and second["changed"] is True
    assert second["announcement_day_text"] == "9-დეკ"
    assert second["deadline_day_text"] == "23-დეკ"
    assert second["buyer"] == "დაირექტ დებიტ ჯორჯია"
    for it in r["items"]:
        for k in ("announcement_day_text", "deadline_day_text"):
            if it[k] is not None:
                assert re.fullmatch(r"\d{1,2}-[ა-ჰ]{3}", it[k]), it[k]
                assert not re.search(r"\d{4}", it[k])
    # P / price-table badge and leading "(REF)" reference in T{id} (SBL008665) - ...
    third = by_id[32147]
    assert third["has_price_table"] is True and third["is_etender"] is True
    assert third["reference"] == "SBL008665"
    assert third["title"] == "პლოტერის ქაღალდის შესყიდვა"
    assert not NO_PN.search(json.dumps(r, ensure_ascii=False))


def test_search_homepage_dedupes_featured_cards_and_ignores_script_template(monkeypatch):
    api, log = _api(monkeypatch, {"/?": fx("search_home.html")})
    r = api.search()
    assert len(log) == 1 and log[0]["url"] == BASE + "/?page=1"
    assert_envelope(r, log[0]["url"])
    # homepage has no "მოიძებნა N შესყიდვა" count: total unknown, last page from pagination-last
    assert r["total"] is None
    assert r["total_pages"] == 590 and r["has_more"] is True
    assert r["items"] and len(r["items"]) == 50
    ids = [it["id"] for it in r["items"]]
    assert len(set(ids)) == 50
    assert all(isinstance(x, int) for x in ids)
    assert all("${" not in it["url"] for it in r["items"])
    assert "no result count" in r["note"]
    # 4 featured duplicates are merged, not repeated; VIP flag survives from the featured card
    assert {it["id"] for it in r["items"] if it["is_vip"]} == {33007, 33022, 33028, 33030}
    vip = next(it for it in r["items"] if it["id"] == 33007)
    assert vip["is_vip"] is True
    assert vip["announcement_day_text"] == "15-დეკ"
    assert vip["deadline_day_text"] == "22-დეკ"
    assert vip["buyer"] == "ლიბერთი ბანკი"
    assert vip["is_etender"] is True
    # main-list order (the duplicate moved to its main-list position)
    assert ids[0] == 33040
    assert not NO_PN.search(json.dumps(r, ensure_ascii=False))


def test_search_tag_and_cpv_optional_buyer(monkeypatch):
    api, log = _api(monkeypatch, {"tag=construction": fx("search_tag.html")})
    r = api.search(tag="construction")
    assert_envelope(r, log[0]["url"])
    q = _query(log[0]["url"])
    assert q["tag"] == ["construction"] and q["page"] == ["1"]
    assert "filter" not in q
    assert r["total"] == 4658 and r["total_pages"] == 94 and r["has_more"] is True
    assert len(r["items"]) == 50
    # tag-filtered cards can omit the buyer span (empty <span></span>)
    assert all(it["buyer"] is None for it in r["items"])
    assert all("buyer is not shown" in it["note"] for it in r["items"])
    assert r["items"][0]["buyer_alias"] == "procredit-bank"
    assert r["applied"]["tag"] == "construction"

    api2, log2 = _api(monkeypatch, {"cpv_codes": fx("search_cpv.html")})
    r2 = api2.search(cpv="39222120")
    assert_envelope(r2, log2[0]["url"])
    q2 = _query(log2[0]["url"])
    assert q2["filter"] == ["1"]
    assert q2["cpv_codes[]"] == ["39222120"]
    assert q2["page"] == ["1"]
    assert "cpv_codes%5B%5D=39222120" in log2[0]["url"]
    assert r2["total"] == 2 and r2["total_pages"] == 1 and r2["has_more"] is False
    assert [it["id"] for it in r2["items"]] == [33040, 32332]
    assert all(it["buyer"] is None for it in r2["items"])
    assert r2["applied"]["cpv_codes"] == ["39222120"]
    assert r2["applied"]["filter"] == 1


def test_search_full_url_construction_and_applied(monkeypatch):
    api, log = _api(monkeypatch, {"/?": fx("search_keyword.html")})
    r = api.search(
        query="ავტომობილი", tag="transportation", buyer="შპს ლომისი",
        status=["current", "completed", 9], tender_type="etender",
        cpv=[39222120, "60100000"], announcement_date="2026-12-10",
        deadline_date="2026-12-23", page=2)
    assert_envelope(r, log[0]["url"])
    url = log[0]["url"]
    assert "ავტომობილი" not in url  # Georgian is percent-encoded
    q = _query(url)
    assert q["keyword"] == ["ავტომობილი"]
    assert q["tag"] == ["transportation"]
    assert q["filter"] == ["1"]
    assert q["company"] == ["შპს ლომისი"]
    assert q["status[]"] == ["2", "4", "9"]
    assert q["etender"] == ["1"] and "type" not in q
    assert q["cpv_codes[]"] == ["39222120", "60100000"]
    assert q["start"] == ["2026-12-10"] and q["end"] == ["2026-12-23"]
    assert q["page"] == ["2"]
    a = r["applied"]
    assert a["query"] == "ავტომობილი" and a["tag"] == "transportation"
    assert a["buyer"] == "შპს ლომისი" and a["status_codes"] == [2, 4, 9]
    assert a["tender_type"] == "etender" and a["etender"] == "1" and a["type"] == ""
    assert a["cpv_codes"] == ["39222120", "60100000"]
    assert a["announcement_date"] == "2026-12-10" and a["deadline_date"] == "2026-12-23"
    assert a["page"] == 2 and a["filter"] == 1
    assert "exact announcement date" in r["note"] and "exact submission-deadline date" in r["note"]

    # announcement type, Georgian/English status synonyms, comma string, buyer only
    api.search(status="4,6", tender_type="განცხადება")
    q2 = _query(log[-1]["url"])
    assert q2["status[]"] == ["4", "6"] and q2["type"] == ["1"] and "etender" not in q2
    assert q2["filter"] == ["1"]
    api.search(status="მიმდინარე")
    assert _query(log[-1]["url"])["status[]"] == ["2"]
    api.search(status="winner identified")
    assert _query(log[-1]["url"])["status[]"] == ["6"]
    api.search(status="10")
    assert _query(log[-1]["url"])["status[]"] == ["10"]
    api.search(buyer="ლომისი")
    qb = _query(log[-1]["url"])
    assert qb["filter"] == ["1"] and qb["company"] == ["ლომისი"]
    api.search(query="x", page=4)
    assert _query(log[-1]["url"])["page"] == ["4"]

    # unknown tag slug matching [a-z0-9-]+ is passed through and noted
    api.search(tag="new-tag")
    qtag = _query(log[-1]["url"])
    assert qtag["tag"] == ["new-tag"]
    assert "not one of the six tags" in api.search(tag="new-tag")["note"]


def test_search_signature_and_unsupported_args(monkeypatch):
    sig = list(inspect.signature(TendersGeAPI.search).parameters)
    assert sig == ["self", "query", "tag", "buyer", "status", "tender_type", "cpv",
                   "announcement_date", "deadline_date", "page"]
    api, log = _api(monkeypatch, {})
    for bad_kwargs in ({"city": "თბილისი"}, {"region": "adjara"}, {"value": 1000},
                       {"sort": "date"}, {"page_size": 100}):
        try:
            api.search(**bad_kwargs)
        except TypeError:
            pass
        else:
            raise AssertionError(f"unsupported argument accepted: {bad_kwargs}")
    assert log == []
    r = _api(monkeypatch, {"/?": fx("search_keyword.html")})[0].search()
    assert {"city", "region", "value", "sort", "page_size"} <= set(r["not_applied"])


def test_search_validates_before_any_request(monkeypatch):
    api, log = _api(monkeypatch, {})
    bad_cases = [
        {"page": 0}, {"page": -1}, {"page": "1"}, {"page": True}, {"page": None},
        {"query": "x" * 201}, {"buyer": "x" * 201},
        {"tag": "Bad Tag"}, {"tag": "x" * 62}, {"tag": "-bad"},
        {"status": "bogus"}, {"status": "11"}, {"status": [1]}, {"status": [True]},
        {"status": "2,11"}, {"status": 4.5},
        {"tender_type": "bogus"}, {"tender_type": "both"},
        {"cpv": "123"}, {"cpv": "123456789"}, {"cpv": "ABCDEFGH"}, {"cpv": 3922212},
        {"cpv": [True]},
        {"announcement_date": "2026-12-01 to 2026-12-21"},
        {"announcement_date": "01-12-2026"},
        {"announcement_date": "2026-13-01"},
        {"announcement_date": "2026-02-30"},
        {"announcement_date": "2023-02-29"},
        {"deadline_date": "2026-12-01/2026-12-21"},
        {"deadline_date": "2026-12-21 to 2026-12-31"},
        {"deadline_date": "2026-04-31"},
    ]
    for kwargs in bad_cases:
        res = api.search(**kwargs)
        assert res.get("error_code") == "bad_input", (kwargs, res)
        assert res.get("error")
        assert_envelope(res)
    assert log == []


def test_search_empty_out_of_range_and_layout_changed(monkeypatch):
    # genuine zero-result query (no count text, no pagination)
    api, log = _api(monkeypatch, {"keyword=": fx("search_zero.html")})
    r = api.search(query="zzzzqqqxy987")
    assert_envelope(r, log[0]["url"])
    assert r["items"] == [] and r["total"] == 0 and r["total_pages"] == 0
    assert r["has_more"] is False and r["complete"] is True and r["note"] == ""
    assert len(log) == 1

    # out-of-range page: site still prints the count + last page but returns the empty message
    api2, log2 = _api(monkeypatch, {"page=99999": fx("search_empty.html")})
    r2 = api2.search(tag="construction", page=99999)
    assert_envelope(r2, log2[0]["url"])
    assert r2["items"] == [] and r2["total"] is None
    assert r2["total_pages"] == 94 and r2["page"] == 99999
    assert r2["has_more"] is False and r2["complete"] is True
    assert r2["note"] == "page 99999 is past the last page (94)"

    # missing #init_list -> layout_changed
    mutated = fx("search_keyword.html").replace('id="init_list"', 'id="other_list"')
    api3, log3 = _api(monkeypatch, {"keyword=": mutated})
    r3 = api3.search(query="ქაღალდი")
    assert r3["error_code"] == "layout_changed"
    assert_envelope(r3, log3[0]["url"])

    # missing ul.tenders-list on a non-empty page -> layout_changed
    mutated2 = fx("search_keyword.html").replace('class="tenders-list"', 'class="x-list"')
    api4, log4 = _api(monkeypatch, {"keyword=": mutated2})
    r4 = api4.search(query="ქაღალდი")
    assert r4["error_code"] == "layout_changed"
    assert_envelope(r4, log4[0]["url"])

    # non-empty cards but neither count nor pagination-last -> layout_changed
    mutated3 = (fx("search_keyword.html")
                .replace("მოიძებნა 164 შესყიდვა", "შედეგები")
                .replace("pagination-last", "x-last"))
    api5, log5 = _api(monkeypatch, {"keyword=": mutated3})
    r5 = api5.search(query="ქაღალდი")
    assert r5["error_code"] == "layout_changed"
    assert_envelope(r5, log5[0]["url"])

    # card without h1 -> layout_changed
    mutated4 = re.sub(r"<h1>\s*T33040.*?</h1>", "<div>no heading</div>", fx("search_keyword.html"),
                      count=1, flags=re.S)
    api6, _ = _api(monkeypatch, {"keyword=": mutated4})
    assert api6.search(query="ქაღალდი")["error_code"] == "layout_changed"


def test_search_http_and_network_errors_carry_envelope(monkeypatch):
    cases = [
        ("ERROR: HTTP Error 404: Not Found", "not_found"),
        ("ERROR: HTTP Error 403: Forbidden", "blocked"),
        ("ERROR: HTTP Error 429: Too Many Requests", "rate_limited"),
        ("ERROR: HTTP Error 500: Internal Server Error", "http_error"),
        ("ERROR: URLError: <urlopen error timed out>", "network_error"),
        ('<html><head><title>Just a moment...</title></head><body>cf-chl-</body></html>',
         "captcha_required"),
    ]
    for body, expected in cases:
        api, log = _api(monkeypatch, {"/?": body})
        res = api.search(query="ქაღალდი")
        assert res["error_code"] == expected, (body[:40], res)
        assert_envelope(res, log[0]["url"])


# ══════════════════════════ tender detail ══════════════════════════

def test_detail_current_parse_and_no_attachment_fetch(monkeypatch):
    api, log = _api(monkeypatch, {"/tenders/33040/": fx("detail_current.html")})
    d = api.get(33040)
    assert len(log) == 1
    assert log[0]["url"] == BASE + "/ka/tenders/33040/tender.html"
    assert log[0]["max_bytes"] == TendersGeAPI.DETAIL_MAX_BYTES
    assert log[0]["data"] is None and log[0]["json_body"] is None
    assert all("/tender-documents/" not in x["url"] and "linodeobjects" not in x["url"]
               for x in log)
    assert_envelope(d, log[0]["url"])

    assert d["id"] == 33040
    assert d["canonical_url"] == BASE + "/tenders/33040/natakhtari.html"
    assert d["lang"] == "ka"
    assert d["title"] == "ტენდერი ბრენდირებული ქაღალდის ჭიქების შესყიდვაზე"
    assert d["reference"] is None
    assert d["buyer"] == "ლომისი"
    assert d["buyer_full_name"] == "ს.ს ლომისი / ლუდსახარში ნატახტარი"
    assert d["buyer_alias"] == "natakhtari"
    assert d["buyer_logo_url"] == BASE + "/files/logos/natakhtari.png"
    assert d["buyer_website"] == "http://www.natakhtari.com"
    assert d["procurement_type"] == "განცხადება"
    assert d["status"] == "მიმდინარე" and d["status_class"] == "bg-primary"
    assert d["deadline_text"] == "31 დეკემბერი 2026, 18:00"
    assert d["deadline_epoch_ms"] == 1798725600000
    assert d["deadline_iso"] == "2026-12-31T18:00:00+04:00"
    assert d["announcement_date"] is None
    assert d["offer_currency"] is None and d["trade_type"] is None
    assert d["participation_start"] is None and d["free_participation"] is None
    assert d["categories"] == [{"code": "39222120", "name": "ერთჯერადი ჭიქები"}]

    desc = d["description_text"]
    assert d["description_truncated"] is False
    assert desc.startswith("ტენდერის აღწერილობა:")
    assert "\n" not in desc and "<" not in desc and "&nbsp;" not in desc
    assert "ტენდერის კატეგორია" not in desc and "39222120" not in desc
    assert "contact@example.ge" in desc and "tenders@example.ge" in desc
    assert "მეგი" not in desc and "მაისურაძე" not in desc

    assert len(d["attachments"]) == 7
    assert d["attachments"][0] == {
        "name": "Cups 2027",
        "url": "https://tenders-s3-storage.eu-central-1.linodeobjects.com/2026/12/33040/attachment/Cups-2027.docx",
        "extension": "docx",
    }
    assert d["attachments"][1]["extension"] == "pdf"
    assert all(a["url"].startswith("https://") and a["name"] for a in d["attachments"])
    assert d["documents_archive_url"] == BASE + "/tender-documents/33040"
    assert d["login_gated_tabs"] == []
    assert d["has_public_result"] is False
    assert "announcement date is not shown" in d["note"]
    assert "attachments are returned as URLs/names only" in d["note"]
    assert "does not show winner identity" in d["note"]
    assert not NO_PN.search(json.dumps(d, ensure_ascii=False))


def test_detail_etender_winner_and_english_locale(monkeypatch):
    api, log = _api(monkeypatch, {"/tenders/32976/": fx("detail_etender_winner.html")})
    d = api.get(32976)
    assert_envelope(d, log[0]["url"])
    assert d["canonical_url"] == BASE + "/tenders/32976/sellbuy.html"
    assert d["lang"] == "ka"
    assert d["buyer"] == "Sellbuy Limited" and d["buyer_full_name"] == "Sellbuy Limited"
    assert d["buyer_alias"] == "sellbuy"
    assert d["buyer_logo_url"] == BASE + "/files/logos/sellbuy.png"
    assert d["buyer_website"] == "https://www.sbl.ge"
    assert d["procurement_type"] == "ელ. ტენდერი"
    assert d["offer_currency"] == "USD"
    assert d["trade_type"] == "ვაჭრობის გარეშე"
    assert d["participation_start"] == "10 დეკემბერი 2026 დრო 16:35"
    assert d["free_participation"] == "კი"
    assert d["status"] == "გამარჯვებული" and d["status_class"] == "bg-purple"
    assert d["deadline_text"] == "14 დეკემბერი 2026, 15:00"
    assert d["deadline_epoch_ms"] == 1797246000000
    assert d["deadline_iso"] == "2026-12-14T15:00:00+04:00"
    assert d["categories"] == [
        {"code": "60100000", "name": "საავტომობილო ტრანსპორტის მომსახურებები"},
        {"code": "63100000", "name": "ტვირთის გადაზიდვისა და შენახვის მომსახურებები"},
    ]
    assert len(d["attachments"]) == 3
    assert d["attachments"][0]["extension"] == "7z"
    assert d["attachments"][0]["name"] == "ტენდერის-პირობები-Tender-Terms"
    assert d["documents_archive_url"] == BASE + "/tender-documents/32976"
    kinds = [t["kind"] for t in d["login_gated_tabs"]]
    assert kinds == ["proposal", "result", "clarifications"]
    assert all(t["login_required"] is True and t["url"].startswith(BASE + "/tenders/")
               for t in d["login_gated_tabs"])
    assert d["has_public_result"] is False
    assert "login-gated tabs present" in d["note"] and "were not followed" in d["note"]
    assert not NO_PN.search(json.dumps(d, ensure_ascii=False))

    # English locale: /en/ URL, localized labels, same canonical and data
    api2, log2 = _api(monkeypatch, {"/en/tenders/32976/": fx("detail_en.html")})
    e = api2.get(32976, lang="en")
    assert log2[0]["url"] == BASE + "/en/tenders/32976/tender.html"
    assert_envelope(e, log2[0]["url"])
    assert e["lang"] == "en"
    assert e["canonical_url"] == BASE + "/tenders/32976/sellbuy.html"
    assert e["status"] == "Winner" and e["status_class"] == "bg-purple"
    assert e["procurement_type"] == "E-Tender"
    assert e["offer_currency"] == "USD" and e["trade_type"] == "No discounting"
    assert e["participation_start"] == "10 December 2026 Time 16:35"
    assert e["free_participation"] == "Yes"
    assert e["deadline_text"] == "14 December 2026, 15:00"
    assert e["deadline_iso"] == "2026-12-14T15:00:00+04:00"
    assert e["buyer"] == "Sellbuy Limited" and e["buyer_website"] == "https://www.sbl.ge"
    assert e["categories"] == [
        {"code": "60100000", "name": "Road transport services"},
        {"code": "63100000", "name": "Cargo handling and storage services"},
    ]
    assert [t["kind"] for t in e["login_gated_tabs"]] == ["proposal", "result", "clarifications"]
    assert e["title"] == d["title"]


def test_detail_wrong_slug_tolerance_canonical_and_options(monkeypatch):
    raw = fx("detail_current.html")
    api, log = _api(monkeypatch, {"/tenders/33040/": raw})
    d = api.get(33040)
    # requested URL is a placeholder .html slug; canonical link is authoritative
    assert log[0]["url"].endswith("/33040/tender.html")
    assert d["canonical_url"].endswith("/33040/natakhtari.html")
    assert d["source_url"].endswith("/33040/tender.html")

    # include_description / include_attachments / truncation
    api2, _ = _api(monkeypatch, {"/tenders/33040/": raw})
    d2 = api2.get(33040, include_description=False, include_attachments=False)
    assert d2["description_text"] is None and d2["description_truncated"] is False
    assert d2["attachments"] == [] and d2["documents_archive_url"] is None
    assert "description omitted" in d2["note"] and "attachments and archive link omitted" in d2["note"]
    assert "[withheld]" not in json.dumps(d2, ensure_ascii=False)

    api3, _ = _api(monkeypatch, {"/tenders/33040/": raw})
    d3 = api3.get(33040, max_description_chars=60)
    assert len(d3["description_text"]) == 60
    assert d3["description_truncated"] is True
    assert "description truncated to 60 characters" in d3["note"]

    # missing target_date: deadline_text remains, deadline_iso/epoch become null + note
    raw_no_epoch = raw.replace("var target_date = 1798725600000;", "var target_date = null;")
    api4, _ = _api(monkeypatch, {"/tenders/33040/": raw_no_epoch})
    d4 = api4.get(33040)
    assert d4["deadline_epoch_ms"] is None and d4["deadline_iso"] is None
    assert d4["deadline_text"] == "31 დეკემბერი 2026, 18:00"
    assert "target_date epoch was not found" in d4["note"]

    # 11-digit personal number inside the description is scrubbed from the output
    raw_pn = raw.replace("ტენდერის აღწერილობა:", "ტენდერის აღწერილობა: 01234567890 ", 1)
    assert NO_PN.search(raw_pn)
    api5, _ = _api(monkeypatch, {"/tenders/33040/": raw_pn})
    d5 = api5.get(33040)
    assert "[withheld]" in d5["description_text"]
    assert not NO_PN.search(json.dumps(d5, ensure_ascii=False))
    # also scrub a grouped 11-digit number that survives in the result contract
    raw_pn2 = raw.replace("ტენდერის აღწერილობა:", "ტენდერის აღწერილობა: 012 345 678 90 ", 1)
    api6, _ = _api(monkeypatch, {"/tenders/33040/": raw_pn2})
    d6 = api6.get(33040)
    assert "[withheld]" in d6["description_text"]
    assert not NO_PN.search(re.sub(r"[ -]", "", json.dumps(d6, ensure_ascii=False)))

    # reference prefix in a detail title is stripped like in cards
    raw_ref = raw.replace("T33040 - ტენდერი", "T33040 (REF-42) - ტენდერი")
    api7, _ = _api(monkeypatch, {"/tenders/33040/": raw_ref})
    d7 = api7.get(33040)
    assert d7["title"] == "ტენდერი ბრენდირებული ქაღალდის ჭიქების შესყიდვაზე"
    assert d7["reference"] == "REF-42"


def test_detail_layout_changed_when_key_selectors_missing(monkeypatch):
    raw = fx("detail_current.html")
    mutations = [
        raw.replace('class="tender-details-title"', 'class="x-title"'),
        raw.replace('class="status-info bg-primary"', 'class="x-info bg-primary"'),
        (raw.replace('class="tender-details-right-time"', 'class="x-time"')
            .replace("<strong>წინადადების მიღება მთავრდება:</strong>", "<strong>ვადა:</strong>")
            .replace("var target_date = 1798725600000;", "var target_date = 0;")),
    ]
    for body in mutations:
        assert body != raw
        api, log = _api(monkeypatch, {"/tenders/": body})
        res = api.get(33040)
        assert res["error_code"] == "layout_changed", res
        assert_envelope(res, log[0]["url"])
        assert len(log) == 1

    # a 200 page with the generic 404 body is not a tender page
    api, log = _api(monkeypatch, {"/tenders/": fx("not_found.html")})
    res = api.get(33040)
    assert res["error_code"] == "layout_changed"
    assert_envelope(res, log[0]["url"])


def test_detail_not_found_and_errors_and_bad_inputs(monkeypatch):
    api, log = _api(monkeypatch, {})
    bad_ids = [0, -1, "abc", True, False, 1.5, "", "12a", None]
    for bad in bad_ids:
        res = api.get(bad)
        assert res["error_code"] == "bad_input", (bad, res)
        assert_envelope(res)
    for kwargs in ({"lang": "ru"}, {"lang": "de"},
                   {"include_description": "yes"}, {"include_attachments": 1},
                   {"max_description_chars": 0}, {"max_description_chars": -5},
                   {"max_description_chars": "10"}, {"max_description_chars": True},
                   {"max_description_chars": 200001}):
        res = api.get(33040, **kwargs)
        assert res["error_code"] == "bad_input", (kwargs, res)
        assert_envelope(res)
    assert log == []

    # numeric string id is accepted and int id is sent in the URL
    api2, log2 = _api(monkeypatch, {"/tenders/33040/": fx("detail_current.html")})
    d = api2.get("33040")
    assert d["id"] == 33040 and log2[0]["url"] == BASE + "/ka/tenders/33040/tender.html"

    # 404 -> not_found with envelope + tender_id
    api3, log3 = _api(monkeypatch, {"/tenders/": "ERROR: HTTP Error 404: Not Found"})
    res = api3.get(33040)
    assert res["error_code"] == "not_found"
    assert res["tender_id"] == 33040
    assert "no tender with id 33040" in res["error"]
    assert res.get("http_status") == 404
    assert_envelope(res, log3[0]["url"])

    cases = [
        ("ERROR: HTTP Error 403: Forbidden", "blocked"),
        ("ERROR: HTTP Error 429: Too Many Requests", "rate_limited"),
        ("ERROR: HTTP Error 500: Internal Server Error", "http_error"),
        ("ERROR: URLError: <urlopen error timed out>", "network_error"),
        ('<html><body>g-recaptcha</body></html>', "captcha_required"),
    ]
    for body, expected in cases:
        api4, log4 = _api(monkeypatch, {"/tenders/": body})
        res = api4.get(33040)
        assert res["error_code"] == expected, (body[:40], res)
        assert_envelope(res, log4[0]["url"])


# ══════════════════════════ org/profile pages ══════════════════════════

def test_org_profile_and_keyword_pages(monkeypatch):
    api, log = _api(monkeypatch, {"/companies/gm": fx("org_profile.html")})
    o = api.org("gm")
    assert len(log) == 1
    assert log[0]["url"] == BASE + "/companies/gm?page=1"
    assert log[0]["max_bytes"] == TendersGeAPI.PAGE_MAX_BYTES
    assert_envelope(o, log[0]["url"])
    assert o["alias"] == "gm" and o["company_id"] == 2380
    assert o["total"] is None and o["total_pages"] == 157 and o["has_more"] is True
    assert o["page"] == 1 and o["page_size"] == 50
    assert o["applied"] == {"alias": "gm", "keyword": "", "page": 1}
    assert o["media"]["video_sources"] == [
        BASE + "/files/promo/gm.mp4", BASE + "/files/promo/gm.ogg"]
    assert o["media"]["background_image"] is None
    assert o["media"]["promo_url"] is None
    assert len(o["items"]) == 50 and len({it["id"] for it in o["items"]}) == 50
    first = o["items"][0]
    assert first["id"] == 33023 and first["status"] == "მიმდინარე"
    assert first["buyer"] == "Sellbuy Limited" and first["is_etender"] is True
    assert first["url"] == BASE + "/ka/tenders/33023/sellbuy.html"
    statuses = {it["status"] for it in o["items"]}
    assert {"მიმდინარე", "შეფასება", "გამარჯვებული", "არ შედგა"} <= statuses
    assert "not a general company registry" in o["note"]
    assert not NO_PN.search(json.dumps(o, ensure_ascii=False))

    # keyword-filtered company page has an exact count and pagination preserves keyword
    api2, log2 = _api(monkeypatch, {"/companies/gm": fx("org_keyword.html")})
    o2 = api2.org("gm", keyword="transport")
    assert _query(log2[0]["url"]) == {"keyword": ["transport"], "page": ["1"]}
    assert_envelope(o2, log2[0]["url"])
    assert o2["total"] == 148 and o2["total_pages"] == 3 and o2["has_more"] is True
    assert len(o2["items"]) == 50
    assert all(it["status"] for it in o2["items"])
    assert all(it["buyer"] for it in o2["items"])
    o3 = api2.org("gm", keyword="transport", page=3)
    assert _query(log2[-1]["url"]) == {"keyword": ["transport"], "page": ["3"]}
    assert o3["page"] == 3 and o3["has_more"] is False

    # media: background image + promo link + company_id fallback
    mutated = (fx("org_profile.html")
               .replace('style="background-image: none;background-color: transparent;"',
                        'style="background-image: url(\'/files/promo/rmg-gold.jpg\');"')
               .replace('<video width="1170" height="346" autoplay loop>',
                        '<a class="promo-link" href="/promo/landing"><img src="/files/promo/x.png"></a>'
                        '<video width="1170" height="346" autoplay loop>'))
    api3, log3 = _api(monkeypatch, {"/companies/rmg-gold": mutated})
    o4 = api3.org("rmg-gold")
    assert_envelope(o4, log3[0]["url"])
    assert o4["media"]["background_image"] == BASE + "/files/promo/rmg-gold.jpg"
    assert o4["media"]["promo_url"] == BASE + "/promo/landing"
    assert o4["media"]["promo_image"] == BASE + "/files/promo/x.png"
    assert o4["company_id"] == 2380


def test_org_404_and_validation(monkeypatch):
    api, log = _api(monkeypatch, {})
    bad = ["", "GM", "-gm", "gm/x", "gm?x", "gm_1", "gm..", "a" * 101]
    for alias in bad:
        res = api.org(alias)
        assert res["error_code"] == "bad_input", (alias, res)
        assert_envelope(res)
    for kwargs in ({"keyword": "x" * 201}, {"page": 0}, {"page": -1}, {"page": "1"},
                   {"page": True}, {"page": None}):
        res = api.org("gm", **kwargs)
        assert res["error_code"] == "bad_input", (kwargs, res)
        assert_envelope(res)
    assert log == []

    # alias with hyphen and digits is valid, trimmed
    api2, log2 = _api(monkeypatch, {"/companies/rmg-gold": fx("org_keyword.html")})
    o = api2.org(" rmg-gold ", keyword="transport")
    assert log2[0]["url"] == BASE + "/companies/rmg-gold?keyword=transport&page=1"
    assert_envelope(o, log2[0]["url"])

    # 404 means no profile landing page (not a general registry)
    api3, log3 = _api(monkeypatch, {"/companies/natakhtari": "ERROR: HTTP Error 404: Not Found"})
    res = api3.org("natakhtari")
    assert res["error_code"] == "not_found"
    assert res["alias"] == "natakhtari"
    assert "selected aliases" in res["note"]
    assert "not a general company registry" in res["note"]
    assert "not that the company is unknown" in res["note"]
    assert_envelope(res, log3[0]["url"])
    assert len(log3) == 1

    # 200 with generic 404 body or missing #init_list -> layout_changed
    api4, log4 = _api(monkeypatch, {"/companies/x": fx("not_found.html")})
    res = api4.org("x")
    assert res["error_code"] == "layout_changed"
    assert_envelope(res, log4[0]["url"])


# ══════════════════════════ privacy / no-bulk / fixtures ══════════════════════════

def test_privacy_no_11_digit_and_no_bulk_or_archive_helpers(monkeypatch):
    # public surface: exactly search/get/org; no bulk/all-pages/archive/download helper
    public = sorted(k for k in TendersGeAPI.__dict__ if not k.startswith("_") and callable(TendersGeAPI.__dict__[k]))
    assert public == ["get", "org", "search"]
    assert not hasattr(tenders_ge_api_module := tg, "TendersGeSearchAll")
    assert TendersGeAPI.MIN_INTERVAL >= 2.0
    # POST is not exposed by the transport (real method: returns before any request)
    TendersGeAPI._cls_last[0] = 0.0
    real = TendersGeAPI(rate_limit=0.0)
    res = real._fetch(BASE + "/", data={"x": 1})
    assert res.startswith("ERROR: POST is not exposed")
    assert real.last_status is None

    # every success/error result carries the envelope + warning + no 11-digit number
    routes = {
        "keyword=": fx("search_keyword.html"),
        "/tenders/33040/": fx("detail_current.html"),
        "/companies/gm": fx("org_profile.html"),
    }
    api2, _ = _api(monkeypatch, routes)
    results = [
        api2.search(query="ქაღალდი"),
        api2.search(query="x" * 201),
        api2.search(page=0),
        api2.get(33040),
        api2.get(0),
        api2.get(999999, max_description_chars=0),
        api2.org("gm"),
        api2.org("BAD"),
    ]
    for r in results:
        assert_envelope(r)
    assert "error" not in results[0]
    # GET-only: the detail call never requested S3/archive/tab URLs
    assert all("/tender-documents/" not in x["url"] and "proposal/" not in x["url"]
               for x in _)

    # no raw /filter2 or /filter endpoints called or exposed
    for x in _:
        assert "/filter2" not in x["url"] and "/filter?" not in x["url"]


def test_fixtures_are_sanitized_live_shapes():
    required = ["search_home.html", "search_keyword.html", "search_tag.html",
                "search_cpv.html", "search_empty.html", "search_zero.html",
                "detail_current.html", "detail_etender_winner.html", "detail_en.html",
                "org_profile.html", "org_keyword.html", "not_found.html"]
    for name in required:
        text = fx(name)
        assert text.strip(), name
        assert not NO_PN.search(text), name
        # personal name / real contact e-mails from the live captures were replaced
        assert "megi.maisuradze@" not in text and "tenders@ge.anadoluefes.com" not in text, name
        assert "k.simonia@" not in text and "მაისურაძე" not in text, name

    cur = fx("detail_current.html")
    assert "contact@example.ge" in cur and "tenders@example.ge" in cur
    assert fx("search_home.html").count('class="tenders-list-item"') > 50  # featured duplicates + template
    assert "${rec.id}" in fx("search_home.html")
    assert (FIX / "robots.txt").exists() and (FIX / "robots.txt").read_text() == ""
