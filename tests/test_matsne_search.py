"""Offline tests for matsne_api.py discovery / navigation: search, suggest, feeds, tree, back
references, comments, linked.  No network: `Fake._request` answers from small recorded fixtures.

    uv run python tests/test_matsne_search.py
    uv run --no-project --with pytest python -m pytest -q tests

Fixtures in tests/fixtures/matsne/ are real matsne.gov.ge responses (search_*.json = the ajax
search answer for one or a few documents; access_denied.html = the 840-byte page matsne sends with
HTTP 200 for bot detection / unknown ids; backrefs_two.json and comment_index.json = the first two
rows of the real answers).
"""

import json
import sys
import urllib.parse
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import matsne_api  # noqa: E402
from matsne_api import MatsneAPI  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "matsne"
DENIED = (FIX / "access_denied.html").read_text(encoding="utf-8")


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


class Fake(MatsneAPI):
    """MatsneAPI whose HTTP layer is a list of (url substring, response | callable(url)) routes."""

    def __init__(self, routes=None, **kw):
        super().__init__(rate_limit=0, **kw)
        self.routes = routes or []
        self.urls = []

    def _request(self, url, method="GET", data=None, accept_json=False, retries=2):
        self.urls.append(url)
        for sub, resp in self.routes:
            if sub in url:
                return resp(url) if callable(resp) else resp
        return "ERROR: no route for " + url


def qs(url: str) -> dict:
    return {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(url).query).items()}


def panel(cls="panel panel-success document-search-result-item", number="N5/04", title="ტესტი"):
    num = (f'<li><small>●</small></li><li class="active"><small>{number}</small></li>' if number else "")
    return (f'<div class="{cls}"><div class="panel-heading"><p><a href="/ka/document/view/77">{title}</a></p></div>'
            f'<div class="panel-body"><ul class="list-inline"><li><small>კანონი</small></li>'
            f'<li><small>●</small></li><li><small>პარლამენტი</small></li>{num}'
            f'<li><small>●</small></li><li class="active"><small>01/02/2020</small></li></ul></div></div>')


def ajax(*panels, pagination=""):
    return json.dumps({"pagination": pagination,
                       "documents_list": '<ul class="list-unstyled document-search-result-items">'
                                         + "".join(panels) + "</ul>"})


# ── dates ───────────────────────────────────────────────────────

def test_date_normalisation_table_and_both_date_pairs():
    api = MatsneAPI()
    table = {
        "01/02/2020": "01-02-2020", "01-02-2020": "01-02-2020", "01.02.2020": "01-02-2020",
        "2020-02-01": "01-02-2020", "2020/02/01": "01-02-2020", "1/2/2020": "01-02-2020",
        " 2020-02-01 ": "01-02-2020", "29/02/2024": "29-02-2024",
        date(2020, 2, 1): "01-02-2020", datetime(2020, 2, 1, 13, 5): "01-02-2020",
    }
    for given, want in table.items():
        p = api._search_params(date_from=given, date_to=given)
        assert p["signing_date_fr[date]"] == want and p["signing_date_to[date]"] == want, (given, p)
        p = api._search_params(published_from=given, published_to=given)
        assert p["publishing_date_fr[date]"] == want and p["publishing_date_to[date]"] == want, (given, p)
        assert "signing_date_fr[date]" not in p


def test_junk_or_impossible_dates_are_errors_never_dropped():
    api = MatsneAPI()
    for junk in ("junk", "2020", "01/13/2020", "31/02/2020", "2021-02-29", "01/01/20", "1 Jan 2020",
                 "01/02-2020", "0/1/2020", "2020-1-1-1"):
        for field in ("date_from", "date_to", "published_from", "published_to"):
            r = api._search_params(**{field: junk})
            assert "error" in r and field in r["error"], (junk, field, r)
    # a filter that is given is either in the params or an error - checked through the public call too
    fake = Fake([("document/search", ajax())])
    assert "error" in fake.search(date_from="31/02/2020")
    assert fake.urls == []  # rejected before any request


def test_date_range_order_is_validated():
    api = MatsneAPI()
    assert "error" in api._search_params(date_from="2021-01-02", date_to="2021-01-01")
    assert "error" in api._search_params(published_from="02/01/2021", published_to="01/01/2021")
    assert "error" not in api._search_params(date_from="2021-01-01", date_to="2021-01-01")
    assert "error" not in api._search_params(date_from="2021-01-01")  # open-ended is fine


def test_search_sends_normalised_dates_and_echoes_them():
    fake = Fake([("document/search", ajax(panel()))])
    r = fake.search(query="x", date_from="01/01/2020", date_to="2020-01-31",
                    published_from="18.11.2026", published_to="18/11/2026")
    q = qs(fake.urls[0])
    assert q["signing_date_fr[date]"] == "01-01-2020" and q["signing_date_to[date]"] == "31-01-2020"
    assert q["publishing_date_fr[date]"] == "18-11-2026" and q["publishing_date_to[date]"] == "18-11-2026"
    assert r["applied_filters"]["date_from"] == "01-01-2020"
    assert r["applied_filters"]["published_to"] == "18-11-2026"


# ── validation ──────────────────────────────────────────────────

def test_page_limit_sort_query_validation():
    api = MatsneAPI()
    for bad_page in (-1, "x", 1.5, True, None.__class__):
        assert "error" in api._search_params(page=bad_page), bad_page
    assert api._search_params(page="2")["page"] == 3  # numeric strings are fine (0-based -> site 1-based)
    for bad_limit in (0, -1, 201, 1000, "abc", True, 2.5):
        r = api._search_params(limit=bad_limit)
        assert "error" in r and "200" in r["error"], bad_limit
    assert api._search_params(limit=200)["limit"] == 200 and api._search_params(limit=1)["limit"] == 1
    for good in matsne_api.SEARCH_SORTS:
        assert api._search_params(sort=good)["sort"] == good
    assert len(matsne_api.SEARCH_SORTS) == 8
    r = api._search_params(sort="publishDate")
    assert "error" in r and "signingDate_desc" in r["error"]
    r = api._search_params(query="x" * 129)
    assert "error" in r and "128" in r["error"]
    assert "error" not in api._search_params(query="x" * 128)
    assert "error" in api._search_params(query_target="fulltext")
    assert "error" in api._search_params(status="alive")
    assert "error" in api._search_params(label="no such topic")


def test_status_target_and_label_params():
    api = MatsneAPI()
    p = api._search_params(query="q", status="active", query_target="text")
    assert p["status"] == "active" and p["query_target"] == "text" and p["query"] == "q"
    assert api._search_params(status="Expired")["status"] == "expired"
    assert api._search_params(status="tobeactivated")["status"] == "toBeActivated"
    assert api._search_params(status="მოქმედი")["status"] == "active"
    # default target is sent with a query (the docstring promises titles only)
    assert api._search_params(query="q")["query_target"] == "title"
    assert "query_target" not in api._search_params()
    lab = api._search_params(label="კოდექსები")["label"]
    assert lab == "კოდექსები" and lab in matsne_api.SEARCH_LABELS
    assert len(matsne_api.SEARCH_LABELS) == 18
    assert "error" in api._search_params(label="საკითხ")  # ambiguous fragment (several topics)
    assert "error" in api._search_params(doc_type="nope") and "available" in api._search_params(doc_type="nope")


def test_waf_characters_are_stripped_and_reported():
    fake = Fake([("document/search", ajax(panel()))])
    r = fake.search(query="შრომის' <კოდექსი")
    assert qs(fake.urls[0])["query"] == "შრომის კოდექსი"
    assert any("removed" in n and "query" in n for n in r["notes"]), r.get("notes")
    assert r["applied_filters"]["query"] == "შრომის კოდექსი"
    assert "error" in MatsneAPI()._suggest("<'")  # nothing left to search for
    sug = Fake([("document/suggest", "[]")]).suggest_search("შრომის' <კოდექსი")
    assert sug["query_used"] == "შრომის კოდექსი" and "removed" in sug["note"]


# ── status / number / pagination parsing ────────────────────────

def test_panel_class_maps_to_status_verified_against_the_status_filter():
    api = MatsneAPI()
    for name, want in (("active", "active"), ("expired", "expired"), ("tba", "toBeActivated")):
        d = json.loads(fx(f"search_{name}.json"))
        docs = api._parse_results(d["documents_list"], "ka")
        assert docs and all(x["status"] == want for x in docs), (name, [x["status"] for x in docs])
        assert all("status_class" not in x for x in docs)


def test_unknown_panel_class_is_reported_never_guessed():
    fake = Fake([("document/search", ajax(panel(cls="panel panel-warning document-search-result-item")))])
    r = fake.search(query="x")
    doc = r["documents"][0]
    assert doc["status"] == "unknown" and doc["status_class"] == "panel panel-warning document-search-result-item"
    assert any("unknown" in w for w in r["warnings"])
    # panel markup without a colour suffix at all
    r = Fake([("document/search", ajax(panel(cls="panel document-search-result-item")))]).search(query="x")
    assert r["documents"][0]["status"] == "unknown"


def test_status_filter_is_authoritative_over_a_drifting_panel_colour():
    # the site answered a status=active query with panel-info panels (colour mapping drifted)
    fake = Fake([("document/search", ajax(panel(cls="panel panel-info document-search-result-item")))])
    r = fake.search(query="x", status="active")
    assert r["documents"][0]["status"] == "active"
    assert any("disagrees" in w for w in r["warnings"]), r.get("warnings")


def test_document_number_title_and_date_parsing():
    fake = Fake([("document/search", fx("search_active.json"))])
    r = fake.search(query="შრომის კოდექსი", limit=2, status="active")
    d0 = r["documents"][0]
    assert d0["id"] == 7000338 and isinstance(d0["id"], int)
    assert d0["number"] == "N1863-VIმს-XIმპ" and d0["date"] == "16/09/2026"
    assert "<b>" not in d0["title"] and "შრომის კოდექსი" in d0["title"] and "\n" not in d0["title"]
    assert d0["doc_type"] == "საქართველოს ორგანული კანონი" and d0["organ"] == "საქართველოს პარლამენტი"
    assert d0["url"] == "https://matsne.gov.ge/ka/document/view/7000338"
    # a document without a number: number "" and the date still the date
    nr = Fake([("document/search", ajax(panel(number="")))]).search(query="x")["documents"][0]
    assert nr["number"] == "" and nr["date"] == "01/02/2020"
    assert "raw_pagination" not in r and r["count"] == 2


def test_pagination_has_more_and_total_pages():
    api = Fake([("document/search", fx("search_active.json"))])
    r = api.search(query="x", limit=2)
    assert r["has_more"] is True and r["total_pages"] == 17 and r["page"] == 0 and r["limit"] == 2
    last = Fake([("document/search", fx("search_lastpage.json"))]).search(query="x", page=1)
    assert last["has_more"] is False and last["total_pages"] == 2 and last["count"] == 6
    one = Fake([("document/search", fx("search_single.json"))]).search(query="x", limit=50)
    assert one["has_more"] is False and one["total_pages"] == 1 and one["count"] == 3
    none = Fake([("document/search", ajax())]).search(query="zzqqxx")
    assert none["count"] == 0 and none["has_more"] is False and none["total_pages"] == 0
    assert any("no documents matched" in n for n in none["notes"])
    beyond = Fake([("document/search", ajax())]).search(query="x", page=7)
    assert beyond["count"] == 0 and beyond["has_more"] is False
    assert any("beyond the last page" in n for n in beyond["notes"])
    assert api._parse_pagination("") == {"has_more": False, "total_pages": None}


def test_with_total_makes_one_extra_request_and_parses_both_languages():
    html_ka = '<div id="search-result-info"><small>სულ მოიძებნა: 26 ( 0.04 წამში )</small></div>'
    html_en = '<div id="search-result-info"><small>Search count: 1 ( 0.15 Seconds )</small></div>'
    fake = Fake([("is-ajax", ajax(panel())), ("document/search", html_ka)])
    r = fake.search(query="x", with_total=True)
    assert r["total"] == 26 and len(fake.urls) == 2 and "is-ajax" not in fake.urls[1]
    en = Fake([("is-ajax", ajax(panel())), ("document/search", html_en)]).search(query="x", with_total=True, lang="en")
    assert en["total"] == 1 and en["documents"][0]["url"].startswith("https://matsne.gov.ge/en/")
    blocked = Fake([("is-ajax", ajax(panel())), ("document/search", DENIED)]).search(query="x", with_total=True)
    assert blocked["total"] is None and any("total unavailable" in n for n in blocked["notes"])
    assert "total" not in Fake([("is-ajax", ajax(panel()))]).search(query="x")
    assert "error" in Fake().search(query="x", lang="xx")


def test_unparseable_result_markup_is_an_error_not_a_silent_zero():
    r = Fake([("document/search", json.dumps({"pagination": "", "documents_list":
              '<ul><li><a href="/ka/document/view/5">new markup</a></li></ul>'}))]).search(query="x")
    assert "error" in r and "none could be parsed" in r["error"]


# ── Access Denied / JSON helper ─────────────────────────────────

def test_json_helper_classifies_failures():
    api = MatsneAPI()
    data, err = api._json('[{"a": 1}]', "x")
    assert data == [{"a": 1}] and err is None
    _, err = api._json("ERROR: timed out", "ep")
    assert err["error"].startswith("ep: ERROR") and "blocked" not in err
    _, err = api._json(DENIED, "ep")
    assert err["blocked"] is True and "firewall" in err["error"] and "cannot be told apart" in err["error"]
    assert len(DENIED) < 1000
    _, err = api._json("<html>maintenance</html>", "ep")
    assert "invalid JSON" in err["error"] and err["raw"].startswith("<html>") and "blocked" not in err
    _, err = api._json("", "ep")
    assert "invalid JSON" in err["error"]
    _, err = api._json('{"a": ', "ep")
    assert "invalid JSON" in err["error"]


def test_access_denied_page_is_a_blocked_error_in_every_json_method():
    fake = Fake([("", DENIED)])
    for name, call in (
        ("suggest_search", lambda: fake.suggest_search("x")),
        ("search", lambda: fake.search(query="x")),
        ("get_tree", lambda: fake.get_tree(1, publication=3)),
        ("get_tree default", lambda: fake.get_tree(2)),
        ("get_linked", lambda: fake.get_linked(1, "document")),
        ("get_annotations", lambda: fake.get_annotations("document/view/1")),
        ("add_favorite", lambda: fake.add_favorite(1)),
    ):
        r = call()
        assert r.get("blocked") is True and "Access Denied" in r["error"], (name, r)
    for name, call in (
        ("suggest", lambda: fake.suggest("x")),
        ("get_back_references", lambda: fake.get_back_references(1)),
        ("get_comments", lambda: fake.get_comments(1)),
        ("search_by_keyword", lambda: fake.search_by_keyword("x")),
    ):
        r = call()
        assert isinstance(r, list) and len(r) == 1 and r[0].get("blocked") is True, (name, r)
    t = Fake([("", "ERROR: HTTP Error 500")])
    assert t.get_back_references(1)[0]["error"].endswith("ERROR: HTTP Error 500")
    assert t.get_comments(1)[0]["error"].endswith("ERROR: HTTP Error 500")


# ── suggest / keyword ───────────────────────────────────────────

def _suggest_rows(n):
    return json.dumps([{"title": f"კოდექსი\n  {i}\r\n", "id": str(1000 + i),
                        "state": "active" if i % 2 == 0 else "expired"} for i in range(n)])


def test_suggest_int_ids_single_line_titles_and_truncated_flag():
    fake = Fake([("document/suggest", _suggest_rows(50))])
    rows = fake.suggest("კოდექსი")
    assert len(rows) == 50 and all(isinstance(r["id"], int) for r in rows)
    assert all("\n" not in r["title"] and "\r" not in r["title"] for r in rows) and rows[3]["title"] == "კოდექსი 3"
    res = fake.suggest_search("კოდექსი")
    assert res["count"] == 50 and res["truncated"] is True and "cap" in res["note"] and res["query_used"] == "კოდექსი"
    small = Fake([("document/suggest", _suggest_rows(3))]).suggest_search("x")
    assert small["count"] == 3 and small["truncated"] is False and "note" not in small
    err = Fake([("document/suggest", "ERROR: boom")]).suggest("x")
    assert err == [{"error": "suggest: ERROR: boom"}]
    assert "error" in Fake().suggest_search("   ")


def test_search_by_keyword_filters_expired_and_surfaces_errors():
    fake = Fake([("document/suggest", _suggest_rows(10))])
    act = fake.search_by_keyword("კოდექსი", 100)
    assert len(act) == 5 and {r["status"] for r in act} == {"active"} and all(isinstance(r["id"], int) for r in act)
    assert all(r["url"].endswith(f"/view/{r['id']}") for r in act)
    # max_results counts ACTIVE documents (expired are removed first)
    assert [r["id"] for r in fake.search_by_keyword("k", 2)] == [1000, 1002]
    allr = fake.search_by_keyword("k", 100, only_active=False)
    assert len(allr) == 10 and {r["status"] for r in allr} == {"active", "expired"}
    assert "error" in fake.search_by_keyword("k", 0)[0]
    assert Fake([("document/suggest", "ERROR: x")]).search_by_keyword("k")[0]["error"].startswith("suggest:")
    assert Fake([("document/suggest", "[]")]).search_by_keyword("k") == []


# ── comments / back references ──────────────────────────────────

def _raw_comment():
    return {"rating": "10395,19152,18555", "text": "მუხლი 136. ტესტი", "html": "<p>მუხლი 136. ტესტი</p>",
            "anchor": "DOCUMENT", "created": "1352392777", "formattedCreate": "08/11/2012 20:39",
            "changed": "1352392777", "formattedChange": "08/11/2012 20:39", "cid": "3048",
            "author": {"name": "1625", "fullName": "Test Person", "mail": "someone@example.com",
                       "created": "1", "login": "someone", "interest": "საგადასახადო სამართალი",
                       "contact": 1, "avatar": {"x": 1}, "uid": "16258"}}


def test_comments_default_is_document_and_private_fields_are_removed():
    fake = Fake([("comment/", json.dumps([_raw_comment()]))])
    out = fake.get_comments(1043717)
    assert qs(fake.urls[0])["part_id"] == "DOCUMENT"
    assert len(out) == 1
    blob = json.dumps(out, ensure_ascii=False)
    for secret in ("someone@example.com", "someone", "16258", "10395", "mail", "uid", "login"):
        assert secret not in blob, secret
    c = out[0]
    assert c["author"] == {"fullName": "Test Person", "interest": "საგადასახადო სამართალი"}
    assert c["rating_votes"] == 3 and c["authoritative"] is False and "unmoderated" in c["kind"]
    assert c["cid"] == "3048" and c["text"].startswith("მუხლი 136")


def test_comments_part_selectors_and_index_mode_with_fixed_url():
    fake = Fake([("comment/", fx("comment_index.json"))])
    idx = fake.get_comments(1043717, 0)
    assert qs(fake.urls[-1])["part_id"] == "0" and idx[0]["partId"] == "DOCUMENT"
    assert idx[0]["url"] == "/ka/document/comment/1043717/read?part_id=DOCUMENT"  # was ".../readpart_id="
    assert "mail" not in json.dumps(idx)
    fake.get_comments(1, "index")
    assert qs(fake.urls[-1])["part_id"] == "0"
    for given, want in ((503, "part_503"), ("503", "part_503"), ("part_503", "part_503"), ("document", "DOCUMENT"),
                        ("", "DOCUMENT"), (None, "DOCUMENT")):
        fake.get_comments(1, given)
        assert qs(fake.urls[-1])["part_id"] == want, given
    assert "error" in fake.get_comments(1, "abc")[0] and "error" in fake.get_comments(1, True)[0]
    assert "error" in fake.get_comments(1, -2)[0]


def test_back_references_part_selector_ids_and_errors():
    fake = Fake([("backReferences", fx("backrefs_two.json"))])
    rows = fake.get_back_references(31702, "DOCUMENT")
    assert qs(fake.urls[-1])["part_id"] == "DOCUMENT"
    assert [r["id"] for r in rows] and all(isinstance(r["id"], int) for r in rows)
    assert all("\n" not in r["title"] for r in rows) and rows[0]["links"] == ["DOCUMENT"]
    for given, want in ((0, "0"), ("0", "0"), (480, "part_480"), ("part_480", "part_480"), ("DOCUMENT", "DOCUMENT")):
        fake.get_back_references(31702, given)
        assert qs(fake.urls[-1])["part_id"] == want, given
    bad = fake.get_back_references(31702, "x")
    assert len(bad) == 1 and "error" in bad[0]
    assert Fake([("backReferences", "[]")]).get_back_references(5) == []  # nobody cites it: a real []


# ── publication feed ────────────────────────────────────────────

def test_published_on_pages_through_every_page(monkeypatch):
    calls = []
    pages = {0: [{"id": 1}, {"id": 2}], 1: [{"id": 2}, {"id": 3}], 2: [{"id": 4}]}

    def fake_search(self, page=0, **kw):
        calls.append((page, kw))
        return {"documents": pages.get(page, []), "has_more": page < 2, "count": len(pages.get(page, []))}

    monkeypatch.setattr(MatsneAPI, "search", fake_search)
    r = MatsneAPI().published_on("18.11.2026")
    assert [d["id"] for d in r["documents"]] == [1, 2, 3, 4] and r["count"] == 4 and r["complete"] is True
    assert [c[0] for c in calls] == [0, 1, 2]
    assert all(c[1]["limit"] == 100 and c[1]["published_from"] == "18-11-2026" and c[1]["published_to"] == "18-11-2026"
               for c in calls)
    assert r["date_from"] == "18/11/2026" and r["date_to"] == "18/11/2026"
    calls.clear()
    MatsneAPI().published_on("2026-11-17", "19/11/2026")
    assert calls[0][1]["published_from"] == "17-11-2026" and calls[0][1]["published_to"] == "19-11-2026"
    assert "error" in MatsneAPI().published_on("junk") and "error" in MatsneAPI().published_on("2026-11-19", "2026-11-18")


def test_published_on_cap_and_midway_error(monkeypatch):
    monkeypatch.setattr(matsne_api, "PUBLISHED_ON_CAP", 3)
    big = {0: [{"id": 1}, {"id": 2}], 1: [{"id": 3}, {"id": 4}], 2: [{"id": 5}]}

    def capped(self, page=0, **kw):
        return {"documents": big.get(page, []), "has_more": True}

    monkeypatch.setattr(MatsneAPI, "search", capped)
    r = MatsneAPI().published_on("2026-11-18")
    assert r["complete"] is False and "narrow" in r["note"] and r["count"] == 4

    def failing(self, page=0, **kw):
        if page == 0:
            return {"documents": [{"id": 1}], "has_more": True}
        return {"error": "search: boom", "blocked": True}

    monkeypatch.setattr(MatsneAPI, "search", failing)
    r = MatsneAPI().published_on("2026-11-18")
    assert r["error"] == "search: boom" and r["complete"] is False and r["documents"] == [{"id": 1}] and r["blocked"]


def test_has_today_and_today_documents_use_publication_date_and_never_hide_errors(monkeypatch):
    seen = []

    def fake_search(self, page=0, **kw):
        seen.append(kw)
        return {"documents": [{"id": 9}], "has_more": False}

    monkeypatch.setattr(MatsneAPI, "search", fake_search)
    api = MatsneAPI()
    api._georgia_today = lambda: date(2026, 11, 20)  # instance override (the harness cannot undo a staticmethod patch)
    assert api.has_today() is True
    assert seen[0]["published_from"] == date(2026, 11, 20) and seen[0]["published_to"] == date(2026, 11, 20)
    assert "date_from" not in seen[0]  # NOT the signing date
    assert [d["id"] for d in api.today_documents()] == [9]
    assert seen[-1]["published_from"] == "20-11-2026"

    monkeypatch.setattr(MatsneAPI, "search", lambda self, page=0, **kw: {"documents": [], "has_more": False})
    assert api.has_today() is False and api.today_documents() == []

    monkeypatch.setattr(MatsneAPI, "search", lambda self, page=0, **kw: {"error": "search: down"})
    try:
        api.has_today()
        raise AssertionError("has_today must raise on failure")
    except RuntimeError as e:
        assert "down" in str(e)
    assert api.today_documents() == [{"error": "search: down"}]


def test_search_quick_sorts_dates_and_raises_on_failure():
    html = "<small>17/11/2026</small><small>05/12/2025</small><small>18/11/2026</small><small>18/11/2026</small>"
    assert Fake([("document/search", html)]).search_quick() == ["18/11/2026", "17/11/2026", "05/12/2025"]
    for body in ("ERROR: timeout", DENIED):
        try:
            Fake([("document/search", body)]).search_quick()
            raise AssertionError("must raise")
        except RuntimeError:
            pass


# ── tree ────────────────────────────────────────────────────────

VIEW_16426 = ('..."url":"\\/ka\\/document\\/view\\/16426\\u0026getMarkers","tree":"\\/ka\\/document\\/tree\\/16426\\/296",'
              '"currentTree":null,...')


def test_get_tree_defaults_to_the_current_publication_found_on_the_view_page():
    tree = json.dumps({"Title": "დოკუმენტი", "Anchor": "DOCUMENT:1;", "DocumentPart": []})
    fake = Fake([("/document/view/16426", VIEW_16426), ("/document/tree/", tree)])
    t = fake.get_tree(16426)
    assert fake.urls[-1].endswith("/ka/document/tree/16426/296") and t["publication"] == 296 and t["Title"] == "დოკუმენტი"
    n = len(fake.urls)
    fake.get_tree(16426)  # publication cached: no second page fetch
    assert len(fake.urls) == n + 1 and fake.urls[-1].endswith("/tree/16426/296")
    # explicit publication, the deprecated part_id alias, and 0 meaning "not given"
    assert fake.get_tree(16426, publication=0)["publication"] == 0 and fake.urls[-1].endswith("/tree/16426/0")
    assert fake.get_tree(16426, 5)["publication"] == 5 and fake.urls[-1].endswith("/tree/16426/5")
    assert fake.get_tree(16426, 0)["publication"] == 296
    for bad in (-1, "x", 1.5):
        assert "error" in fake.get_tree(16426, publication=bad)


def test_get_tree_discovery_failures_are_explicit():
    r = Fake([("/document/view/", DENIED)]).get_tree(5)
    assert r["blocked"] is True and "publication=N" in r["error"]
    r = Fake([("/document/view/", "<html>no script here</html>")]).get_tree(5)
    assert "does not name the current publication" in r["error"]
    r = Fake([("/document/view/", VIEW_16426.replace("16426\\/296", "999\\/296"))]).get_tree(16426)
    assert "error" in r  # a tree URL for a different document id is not accepted
    r = Fake([("/document/tree/", DENIED)]).get_tree(5, publication=2)
    assert r["blocked"] is True and "publication=2" in r["error"]


def test_get_document_reads_the_tree_after_the_page_and_records_failures():
    page = ("<html><body>" + VIEW_16426 + "</body></html>")

    class Doc(Fake):
        def get_document_html(self, doc_id, publication=None, lang=None):
            self.page_calls = getattr(self, "page_calls", 0) + 1
            return page

    api = Doc([("/document/tree/", json.dumps({"Title": "t", "DocumentPart": []})),
               ("backReferences", DENIED), ("comment/", json.dumps([_raw_comment()]))])
    doc = api.get_document(16426)
    assert api.page_calls == 1  # the tree needed no second page fetch (publication read from the first)
    assert any(u.endswith("/tree/16426/296") for u in api.urls)
    assert doc["tree"]["publication"] == 296
    assert any(e.startswith("back_references:") for e in doc["errors"]) and doc["back_references"] == []
    assert doc["comments"][0]["authoritative"] is False and "mail" not in json.dumps(doc["comments"])
    assert any("part_id=DOCUMENT" in u for u in api.urls)  # real comments, not the per-part index


# ── linked ──────────────────────────────────────────────────────

def test_get_linked_text_cap_and_warnings():
    html = "<p>მუხლი 1. ტესტი</p><p>" + "ა" * 100 + "</p>"
    fake = Fake([("linked/1/part_5", json.dumps({"html": html})), ("linked/1/document", json.dumps({"html": html})),
                 ("linked/1/part_6", '{"html":""}'), ("linked/1/part_7", '{"html":false}'),
                 ("linked/1/part_8", json.dumps({"html": "x" * 400_000})), ("linked/1/part_9", "")])
    r = fake.get_linked(1, "part_5")
    assert r["html"] == html and r["truncated"] is False and "warning" not in r  # old callers still get html
    t = fake.get_linked(1, "part_5", as_text=True)
    assert "html" not in t and t["text"].startswith("მუხლი 1. ტესტი") and "<p>" not in t["text"]
    c = fake.get_linked(1, "part_5", as_text=True, max_chars=20)
    assert len(c["text"]) == 20 and c["truncated"] is True and c["total_chars"] == t["total_chars"] > 20
    w = fake.get_linked(1)  # default anchor = the whole document
    assert "WHOLE" in w["warning"]
    for anchor in ("part_6", "part_7"):
        e = fake.get_linked(1, anchor)
        assert e["html"] == "" and "empty result" in e["warning"] and "get_article" in e["warning"]
    big = fake.get_linked(1, "part_8", as_text=True, max_chars=50)
    assert "very large" in big["warning"] and len(big["text"]) == 50
    assert "empty response" in fake.get_linked(1, "part_9")["error"]
    assert "error" in fake.get_linked(1, "part_5", max_chars=-1) and "error" in fake.get_linked(1, "part_5", max_chars="a")
    assert fake.urls[0].endswith("/linked/1/part_5")
    fake.get_linked(1, "DOCUMENT:1;HEADER:1;")
    assert fake.urls[-1].endswith("/linked/1/DOCUMENT:1;HEADER:1;")


# ── check_status back-reference wording ─────────────────────────

def test_check_status_back_references_are_distinct_documents_with_a_stated_basis():
    page = (FIX / "civil_last.html").read_text(encoding="utf-8")

    class Status(MatsneAPI):
        refs = []

        def get_document_html(self, doc_id, publication=None, lang=None):
            return page

        def get_back_references(self, doc_id, part_id=0):
            return self.refs

    api = Status(rate_limit=0)
    api.refs = [{"id": 1}, {"id": 1}, {"id": 2}]
    st = api.check_status(31702)
    assert st["back_references_count"] == 2 and "DISTINCT" in st["back_references_basis"]
    assert "back_references_error" not in st
    api.refs = [{"error": "get_back_references: boom"}]
    st = api.check_status(31702)
    assert st["back_references_count"] is None and st["back_references_error"].endswith("boom")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _harness import run
    run(globals())
