"""Offline tests for parliament_api.py (info.parliament.ge): input validation, stem
normalization, filters, pending_only, total/has_more semantics and get_bill.

Run:  uv run python tests/test_parliament.py      (or: pytest -q tests)
Fixtures (tests/fixtures/parliament/bills.json) are real responses of the site, trimmed.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from parliament_api import ParliamentAPI  # noqa: E402

FIX = json.loads((Path(__file__).parent / "fixtures" / "parliament" / "bills.json")
                 .read_text(encoding="utf-8"))


def no_network(path, params=None):
    raise AssertionError(f"unexpected request: {path} {params}")


def mk_bill(i, name, finished=False, type_id=1, date="01-01-2026"):
    return {"id": i, "billName": name, "billDescription": None,
            "billPackage": {"id": i, "registrationNumber": f"N{i}", "packageName": name,
                            "initiator": "საქართველოს მთავრობა", "author": "x",
                            "registrationDate": date, "billCount": 1,
                            "confirmedProcedure": None, "reviewProcedureType": None},
            "billType": {"id": type_id, "name": "კანონის პროექტი", "index": 1},
            "billNote": None,
            "billReviewTypes": [{"id": 1, "name": "ინიციირებული ვარიანტი", "finalReview": False}]
            + ([{"id": 9, "name": "მიღებული კანონი", "finalReview": True}] if finished else [])}


class FakeServer:
    """A minimal info.parliament.ge: substring match on billName / searchItem, type filter."""

    def __init__(self, bills):
        self.bills = bills          # newest first
        self.calls = []

    def __call__(self, path, params=None):
        params = dict(params or {})
        self.calls.append((path, params))
        assert path == "/law/1/bill", path
        rows = self.bills
        if params.get("billName"):
            rows = [b for b in rows if params["billName"] in b["billName"]]
        if params.get("searchItem"):
            rows = [b for b in rows if params["searchItem"] in b["billName"]]
        if params.get("billTypeId") and not params.get("searchItem"):
            rows = [b for b in rows if b["billType"]["id"] == params["billTypeId"]]
        for key, field in (("initiator", "initiator"), ):
            if params.get(key):
                rows = [b for b in rows if params[key] in b["billPackage"][field]]
        if params.get("registrationNumber"):
            rows = [b for b in rows
                    if b["billPackage"]["registrationNumber"] == params["registrationNumber"]]
        start, limit = int(params.get("start", 0)), int(params.get("limit", 20))
        return {"total": len(rows), "list": rows[start:start + limit]}


# ── input validation (the audit's limit=0 hung 93 s) ────────────

def test_limit_and_page_are_validated_before_any_request(monkeypatch):
    api = ParliamentAPI()
    monkeypatch.setattr(api, "_get_json", no_network)
    for kw in ({"limit": 0}, {"limit": -1}, {"limit": 51}, {"limit": 1.5}, {"limit": True},
               {"page": 0}, {"page": -3}, {"bill_type_id": 0}):
        res = api.search_bills("კოდექს", **kw)
        assert "error" in res, kw
    assert "limit must be an integer between 1 and 50" in api.search_bills(limit=0)["error"]
    assert "page must be an integer >= 1" in api.search_bills(page=0)["error"]
    # the boundaries themselves are fine (and numeric text is accepted)
    srv = FakeServer([mk_bill(1, "ა")])
    monkeypatch.setattr(api, "_get_json", srv)
    assert "error" not in api.search_bills(limit=1)
    assert "error" not in api.search_bills(limit=50, page="1")


# ── stem normalization (S1) ─────────────────────────────────────

def test_stem_query_strips_case_endings_from_last_word_only():
    stem = ParliamentAPI.stem_query
    assert stem("საგადასახადო კოდექსი") == "საგადასახადო კოდექს"
    assert stem("საგადასახადო კოდექსის") == "საგადასახადო კოდექს"
    assert stem("საგადასახადო კოდექსში") == "საგადასახადო კოდექს"
    assert stem("შრომის კოდექსით") == "შრომის კოდექს"
    assert stem("სამოქალაქო კოდექსად") == "სამოქალაქო კოდექს"
    assert stem("კანონი") == "კანონ"
    # only the LAST word; the earlier genitive stays
    assert stem("შრომის კოდექსი") == "შრომის კოდექს"
    # keep >= 3 letters, leave non-Georgian words alone
    assert stem("ტყის") == "ტყი"           # "ის" would leave 2 letters: the next ending applies
    assert stem("2026") == "2026"
    assert stem("") == ""


def test_nominative_query_is_stemmed_and_reported(monkeypatch):
    amend = [mk_bill(i, f"„საქართველოს საგადასახადო კოდექსში ცვლილების შეტანის შესახებ“ {i}")
             for i in range(10, 16)]
    old = [mk_bill(2, "საგადასახადო კოდექსი")]
    api = ParliamentAPI()
    srv = FakeServer(amend + old)
    monkeypatch.setattr(api, "_get_json", srv)

    nominative = api.search_bills("საგადასახადო კოდექსი", bill_type_id=1)
    assert nominative["query_original"] == "საგადასახადო კოდექსი"
    assert nominative["query_used"] == "საგადასახადო კოდექს"
    assert nominative["name_matches"] == 7           # amendments + the old code itself
    exact = api.search_bills("საგადასახადო კოდექსი", bill_type_id=1, exact_query=True)
    assert exact["query_used"] == "საგადასახადო კოდექსი"
    assert exact["name_matches"] == 1                # the old behaviour: 99% of amendments lost
    sent = [p["billName"] for _, p in srv.calls if "billName" in p]
    assert sent == ["საგადასახადო კოდექს", "საგადასახადო კოდექსი"]

    # without a type the free-text field gets the stem too
    res = api.search_bills("საგადასახადო კოდექსი")
    assert srv.calls[-1][1]["searchItem"] == "საგადასახადო კოდექს"
    assert res["total"] == 7 and res["query_used"] == "საგადასახადო კოდექს"


# ── total_at_least / has_more (S3) ──────────────────────────────

def test_fast_path_reports_total_at_least_and_has_more(monkeypatch):
    bills = [mk_bill(i, f"კოდექსში ცვლილება {i}") for i in range(30)]
    api = ParliamentAPI()
    monkeypatch.setattr(api, "_get_json", FakeServer(bills))
    res = api.search_bills("კოდექსი", bill_type_id=1, limit=10)
    assert res["total"] is None and res["total_at_least"] == 30 and res["has_more"] is True
    assert res["related_scanned"] is False
    last = api.search_bills("კოდექსი", bill_type_id=1, limit=10, page=3)
    assert last["has_more"] is False and last["total_at_least"] == 30
    explicit = api.search_bills("კოდექსი", bill_type_id=1, limit=10, scan_related=False)
    assert explicit["total"] == 30            # name matches, exact
    plain = api.search_bills("", limit=10)
    assert plain["total"] == 30 and plain["has_more"] is True


# ── filters (S4): dates, initiator, registration number ─────────

def test_date_filters_are_converted_to_the_sites_format(monkeypatch):
    api = ParliamentAPI()
    srv = FakeServer([mk_bill(1, "ა")])
    monkeypatch.setattr(api, "_get_json", srv)
    for given in ("01/10/2026", "01-10-2026", "2026-10-01", "01.10.2026", "2026/10/01"):
        api.search_bills(registered_from=given, registered_to="31/10/2026")
        sent = srv.calls[-1][1]
        assert sent["registrationDate1"] == "01-10-2026", given     # the ONLY format honoured
        assert sent["registrationDate2"] == "31-10-2026"
    res = api.search_bills(registered_from="2026-10-01")
    assert res["filters"] == {"registrationDate1": "01-10-2026"}


def test_bad_dates_are_errors(monkeypatch):
    api = ParliamentAPI()
    monkeypatch.setattr(api, "_get_json", no_network)
    for bad in ("31/02/2026", "2026-13-01", "yesterday", "10/2026"):
        res = api.search_bills(registered_from=bad)
        assert "error" in res and "registered_from" in res["error"], bad
    res = api.search_bills(registered_from="2026-11-01", registered_to="2026-10-01")
    assert "after" in res["error"]


def test_filters_are_never_dropped_silently(monkeypatch):
    api = ParliamentAPI()
    srv = FakeServer([mk_bill(1, "კოდექსში ცვლილება"), mk_bill(2, "კოდექსში სხვა")])
    monkeypatch.setattr(api, "_get_json", srv)

    # query + filters, no type: the free-text field would ignore them -> billName is used
    res = api.search_bills("კოდექსი", initiator="მთავრობა", registration_number="N2",
                           registered_from="01/01/2026")
    sent = srv.calls[-1][1]
    assert "searchItem" not in sent and sent["billName"] == "კოდექს"
    assert sent["initiator"] == "მთავრობა" and sent["registrationNumber"] == "N2"
    assert sent["registrationDate1"] == "01-01-2026"
    assert res["filters"] == {"registrationDate1": "01-01-2026", "initiator": "მთავრობა",
                              "registrationNumber": "N2"}
    assert [b["id"] for b in res["bills"]] == [2] and "NAME only" in res["note"]

    # query + type + filters: name path carries them, related scan is switched off, and said so
    res = api.search_bills("კოდექსი", bill_type_id=1, initiator="მთავრობა")
    sent = srv.calls[-1][1]
    assert sent["initiator"] == "მთავრობა" and sent["billTypeId"] == 1
    assert res["related_scanned"] is False and "filters" in res["note"]

    # an explicit scan_related=True cannot honour the filter -> refused, not ignored
    res = api.search_bills("კოდექსი", bill_type_id=1, initiator="მთავრობა", scan_related=True)
    assert "scan_related=True cannot be combined" in res["error"]

    # no query: filters go straight to the list request
    api.search_bills(bill_type_id=11, registration_number="N1")
    sent = srv.calls[-1][1]
    assert sent["registrationNumber"] == "N1" and sent["billTypeId"] == 11


# ── pending_only (S4) ───────────────────────────────────────────

def test_pending_only_filters_client_side_with_honest_totals(monkeypatch):
    # newest first: 7 pending, 3 finished interleaved
    bills = [mk_bill(i, f"კოდექსში {i}", finished=(i % 3 == 0)) for i in range(1, 11)]
    api = ParliamentAPI()
    srv = FakeServer(bills)
    monkeypatch.setattr(api, "_get_json", srv)

    res = api.search_bills("კოდექსი", bill_type_id=1, pending_only=True, limit=5)
    assert res["pending_only"] is True
    assert all(not b["finished"] for b in res["bills"]) and len(res["bills"]) == 5
    assert res["scanned"] == 10 == res["scanned_of"]
    assert res["total"] == 7 and res["total_at_least"] == 7        # everything scanned -> exact
    assert res["has_more"] is True
    page2 = api.search_bills("კოდექსი", bill_type_id=1, pending_only=True, limit=5, page=2)
    assert len(page2["bills"]) == 2 and page2["has_more"] is False
    ids = [b["id"] for b in res["bills"]] + [b["id"] for b in page2["bills"]]
    assert ids == [1, 2, 4, 5, 7, 8, 10]


def test_pending_only_reports_unknown_total_when_scan_is_capped(monkeypatch):
    bills = [mk_bill(i, f"კოდექსში {i}", finished=True) for i in range(1, 121)]
    api = ParliamentAPI()
    monkeypatch.setattr(api, "_get_json", FakeServer(bills))
    monkeypatch.setattr(api, "PENDING_SCAN_PAGES", 2, raising=False)
    res = api.search_bills("კოდექსი", bill_type_id=1, pending_only=True)
    assert res["bills"] == [] and res["scanned"] == 100 and res["scanned_of"] == 120
    assert res["total"] is None and res["total_at_least"] == 0 and res["has_more"] is True
    assert "not scanned" in res["note"]


# ── get_bill (G1-G3) ────────────────────────────────────────────

def router(extra=None):
    """Answer the get_bill REST calls from the recorded fixtures."""
    extra = extra or {}

    def fake(path, params=None):
        if path in extra:
            return extra[path]
        if path == "/law/1/bill/32517":
            return FIX["bill_32517"]
        if path == "/law/1/bill/32573":
            return FIX["bill_32573"]
        if path == "/law/1/bill/99999999":
            return FIX["bill_unknown"]                 # [null]
        if path == "/law/1/bill/32517/billReview":
            return FIX["reviews_32517"]
        if path == "/law/1/bill/32573/billReview":
            return FIX["reviews_32573"]
        for rid, rows in FIX["content"].items():
            if path == f"/law/1/billReview/{rid}/billReviewContent":
                return rows
        for rid, rows in FIX["committees"].items():
            if path == f"/law/1/billReview/{rid}/billCommittee":
                return rows
        return []
    return fake


def test_unknown_bill_is_an_error_not_a_crash(monkeypatch):
    assert FIX["bill_unknown"] == [None]                # the real answer of the site
    api = ParliamentAPI()
    monkeypatch.setattr(api, "_get_json", router())
    assert api.get_bill(99999999) == {"error": "Bill 99999999 not found"}
    monkeypatch.setattr(api, "_get_json", lambda path, params=None: [])
    assert api.get_bill(5) == {"error": "Bill 5 not found"}


def test_bill_id_is_validated_before_any_request(monkeypatch):
    api = ParliamentAPI()
    monkeypatch.setattr(api, "_get_json", no_network)
    for bad in (0, -5, "abc", None, True, 1.5):
        assert "error" in api.get_bill(bad), bad
    assert "error" in api.get_package_bills(0)


def test_get_bill_fields_votes_and_listed_size(monkeypatch):
    api = ParliamentAPI()
    monkeypatch.setattr(api, "_get_json", router())
    bill = api.get_bill(32517)
    assert bill["id"] == 32517 and bill["stages"]
    hearing = next(s for s in bill["stages"] if s["votes_for"] is not None)
    assert isinstance(hearing["votes_for"], int)
    assert "session_number" in hearing and "bureau_number" in hearing and "resolution" in hearing
    files = [f for s in bill["stages"] for f in s["files"]]
    assert files and all("listed_size" in f and "size" not in f for f in files)
    assert files[0]["url"].startswith("https://info.parliament.ge/file/1/BillReviewContent/")
    assert "BEFORE it stamps" in bill["file_size_note"]
    # raw listed size of the first PDF is passed through unchanged (68608 in the recording)
    assert files[0]["listed_size"] == FIX["content"][str(FIX["reviews_32517"][0]["id"])][0]["size"]
    nofiles = api.get_bill(32517, with_files=False)
    assert "file_size_note" not in nofiles and "files" not in nofiles["stages"][0]


def test_expedited_procedure_and_note_fields(monkeypatch):
    api = ParliamentAPI()
    monkeypatch.setattr(api, "_get_json", router())
    bill = api.get_bill(32573, with_files=False)
    assert "დაჩქარებული" in bill["review_procedure"]      # expedited procedure requested
    assert bill["procedure_confirmed"] is True
    assert bill["bill_note"] is None
    plain = api._normalize_bill(mk_bill(1, "x"))
    assert plain["review_procedure"] is None and plain["bill_note"] is None
    noted = mk_bill(2, "x")
    noted["billNote"] = "შენიშვნა"
    assert api._normalize_bill(noted)["bill_note"] == "შენიშვნა"


def test_recorded_search_page_normalizes(monkeypatch):
    api = ParliamentAPI()
    monkeypatch.setattr(api, "_get_json", lambda path, params=None: FIX["search_tax_type1_p1"])
    res = api.search_bills("საგადასახადო კოდექსი", bill_type_id=1, limit=6)
    assert res["name_matches"] == FIX["search_tax_type1_p1"]["total"]
    assert len(res["bills"]) == 6 and all(b["name_match"] for b in res["bills"])
    assert res["bills"][0]["registration_date"] and res["bills"][0]["type"]


# ── optional egress proxy (only this origin, only when configured) ──

def test_no_proxy_configured_means_direct_requests(monkeypatch):
    import parliament_api
    monkeypatch.setattr(ParliamentAPI, "PROXY_ENV", "ORDO_TEST_PROXY_VARIABLE_NEVER_SET")
    monkeypatch.setattr(parliament_api.os.path, "expanduser", lambda p: "Z:/no-such-ordo-home")
    assert ParliamentAPI()._opener() is None


def test_proxy_from_env_builds_one_cached_opener_for_this_class_only(monkeypatch):
    import urllib.request
    import parliament_api
    from court_api import _BaseAPI
    monkeypatch.setitem(parliament_api.os.environ, ParliamentAPI.PROXY_ENV, " http://127.0.0.1:8080 ")
    api = ParliamentAPI()
    opener = api._opener()
    proxies = [h.proxies for h in opener.handlers if isinstance(h, urllib.request.ProxyHandler)]
    assert proxies == [{"http": "http://127.0.0.1:8080", "https": "http://127.0.0.1:8080"}]
    assert api._opener() is opener                      # cached while the setting is unchanged
    monkeypatch.setitem(parliament_api.os.environ, ParliamentAPI.PROXY_ENV, "http://127.0.0.1:9090")
    assert api._opener() is not opener                  # a changed setting is picked up
    assert _BaseAPI()._opener() is None                 # every other source stays direct


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _harness import run
    run(globals())
