"""Offline tests for letters.ms.gov.ge public applications additions (2026-12-23).

Fixtures live under tests/fixtures/letters/ and contain synthetic personal data (00000000000,
სახელი გვარი, person@example.invalid, 500000000, 1900-01-01) that the parser must withhold/scrub.
No network I/O; the transport is stubbed.
"""

import io
import json
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import municipal_api  # noqa: E402
from msmaps_api import MsApplicationsAPI  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "letters"
SYNTHETIC = ("00000000000", "person@example.invalid", "500000000", "1900-01-01")


def fx(name: str) -> bytes:
    return (FIX / name).read_bytes()


class _Resp:
    def __init__(self, body: bytes):
        self._b = body

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _stub(monkeypatch, answers):
    seen = []
    queue = list(answers)

    def fake_urlopen(req, timeout=40):
        seen.append({"url": req.full_url, "method": req.get_method(),
                     "body": json.loads(req.data.decode("utf-8")) if req.data else None})
        a = queue.pop(0)
        if isinstance(a, tuple):
            raise urllib.error.HTTPError(req.full_url, a[0], "err", {}, io.BytesIO(a[1]))
        return _Resp(a)

    monkeypatch.setattr(municipal_api.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(municipal_api.time, "sleep", lambda s: None)
    monkeypatch.setattr(MsApplicationsAPI, "_labels", {"at": 0.0, "map": None})
    return seen


def _apps():
    return MsApplicationsAPI(rate_limit=0)


def _no_personal(obj):
    text = json.dumps(obj, ensure_ascii=False)
    for value in SYNTHETIC:
        assert value not in text, value
    for key in ("firstName", "lastName", "pid", "livingPlace", "birthDate", "personName", "first_name",
                "last_name", "personal_number", "owners", "applicants", "file_name", "identity.pdf"):
        assert f'"{key}"' not in text, key


def test_applications_all_municipalities_and_multi(monkeypatch):
    seen = _stub(monkeypatch, [fx("applications_scope_all.json"), fx("translations_labels.json")])
    res = _apps().list(municipality_id="all", limit=3)
    assert "error" not in res, res
    assert res["scope"] == "all" and res["municipality_ids"] is None and res["municipality_id"] is None
    assert res["total"] == 308208 and res["sort"] == "desc" and len(res["items"]) == 3
    assert seen[0]["url"].endswith("/ms/public/case/applications?page=0&size=3")
    assert seen[0]["body"]["data"] == {}
    assert seen[0]["body"]["sort"] == [{"direction": "DESC", "property": "registrationDate"}]
    second = res["items"][1]
    assert second["organization"]["code"] == "123456789"
    assert second["result_type_label"] == "თანხმობა"
    assert res["items"][2]["result_type_label"] == "პირობადადებული"
    assert res["items"][0]["categories"] == [
        ["მიწათსარგებლობის გენერალურ გეგმაში ცვლილება", "ფუნქციური ზონის ცვლილება"]]
    _no_personal(res)

    seen = _stub(monkeypatch, [fx("applications_scope_all.json"), fx("translations_labels.json")])
    res2 = _apps().list(municipality_ids=[41, 2715], limit=3)
    assert res2["municipality_ids"] == [41, 2715] and res2["municipality_id"] is None
    assert res2["scope"] == "selected"
    assert seen[0]["body"]["data"] == {"clientIds": [41, 2715]}


def test_applications_sort_asc_and_bad_sort(monkeypatch):
    seen = _stub(monkeypatch, [fx("applications_scope_all.json"), fx("translations_labels.json")])
    res = _apps().list(41, sort="ASC")
    assert res["sort"] == "asc"
    assert seen[0]["body"]["sort"][0]["direction"] == "ASC"

    seen = _stub(monkeypatch, [])
    for kw in ({"sort": "sideways"}, {"municipality_ids": []}, {"municipality_ids": "bogus"},
               {"municipality_ids": [0]}, {"municipality_ids": list(range(1, 102))}):
        assert _apps().list(**kw)["error_code"] == "bad_input", kw
    assert seen == []


def test_applications_label_fields(monkeypatch):
    _stub(monkeypatch, [fx("applications_scope_all.json"), fx("translations_labels.json")])
    items = _apps().list(41, limit=3)["items"]
    assert items[0]["document_status_label"] == "მიმდინარე"
    assert items[0]["document_status_code"] == "in_progress"
    assert items[0].get("result_type_label") is None
    assert items[0]["incoming_type"] == "application" and items[0]["direction_group"] == "applicant"
    assert items[0]["direction"] == "application"
    assert items[1]["document_status_label"] == "დასრულებული"
    assert items[1]["document_status_code"] == "completed"
    assert items[1]["result_type_label"] == "თანხმობა" and items[1]["result_type_code"] == "approval"


def test_categories_catalog(monkeypatch):
    seen = _stub(monkeypatch, [fx("categories_41.json")])
    res = _apps().categories()
    assert "error" not in res and res["total"] == 3
    assert seen[0]["url"].endswith("/ms/categories/flat?clientId=41&isDocflow=1&parentId=0")
    assert seen[0]["method"] == "GET"
    assert res["items"][0]["name"] == "ნაძალადევის რაიონის გამგეობა"
    assert res["items"][0]["service_type"] == "DISTRICT_GOVERNMENT"
    assert res["items"][0]["children_count"] == 12
    assert res["items"][0]["category_template_id"] == 5014
    assert res["items"][0]["breadcrumb"] == []

    _stub(monkeypatch, [fx("categories_41_child.json")])
    child = _apps().categories(parent_id=5021)
    assert child["items"][0]["parent_id"] == 5021
    assert child["items"][0]["breadcrumb"] == ["მუნიციპალური შესყიდვების საქალაქო სამსახური"]

    _stub(monkeypatch, [])
    for kw in ({"municipality_id": 0}, {"parent_id": -1}, {"is_docflow": 2}, {"is_docflow": True}):
        assert _apps().categories(**kw)["error_code"] == "bad_input", kw


def test_case_chain_labels_and_parents(monkeypatch):
    seen = _stub(monkeypatch, [fx("case_answer_chain.json"), fx("translations_labels.json"),
                               fx("document_answer_fields.json")])
    res = _apps().get(29203343)
    assert "error" not in res and res["found"], res
    case = res["case"]
    assert case["case_status"] == "CLOSED" and case["case_status_label"] == "დახურული"
    assert case["document_status_label"] == "დასრულებული"
    assert case["incoming_type"] == "application" and case["direction_group"] == "applicant"
    docs = res["documents"]
    assert [d["direction"] for d in docs] == ["application", "municipal_answer", "application", "other"]
    assert [d["parent_document_id"] for d in docs] == [None, 29203343, 29203343, 30185534]
    assert docs[1]["incoming_type"] == "municipal_answer" and docs[1]["direction_group"] == "municipality"
    assert docs[3]["incoming_type"] == "municipal_decision"
    assert docs[1]["result_type_label"] == "შუალედური" and docs[2]["result_type_label"] == "თანხმობა"
    assert docs[1]["signed_file_url"] and docs[3]["signed_file_url"]
    assert "signed_file_url" not in docs[0] and "signed_file_url" not in docs[2]
    assert seen[0]["url"].endswith("/ms/public/case/29203343/documents")
    assert seen[2]["url"].endswith("/ms/public/case/29203343/document/29203343")


def test_get_by_document_no(monkeypatch):
    seen = _stub(monkeypatch, [fx("case_answer_chain.json"), fx("translations_labels.json"),
                               fx("document_answer_fields.json")])
    res = _apps().get(29203343, document_no="06-142535374")
    assert res["document"]["document_id"] == 30135784
    assert seen[2]["url"].endswith("/ms/public/case/29203343/document/30135784")

    seen = _stub(monkeypatch, [fx("case_answer_chain.json"), fx("translations_labels.json")])
    miss = _apps().get(29203343, document_no="does-not-exist")
    assert miss["found"] is True and miss["partial"] is True and miss["document"] is None
    assert miss["document_error"]["error_code"] == "not_found"
    assert miss["case"]["case_id"] == 29203343 and len(miss["documents"]) == 4

    seen = _stub(monkeypatch, [])
    assert _apps().get(29203343, document_id=1, document_no="x")["error_code"] == "bad_input"
    assert seen == []


def test_answer_document_privacy_and_labels(monkeypatch):
    _stub(monkeypatch, [fx("case_answer_chain.json"), fx("translations_labels.json"),
                        fx("document_answer_fields.json")])
    res = _apps().get(29203343, document_id=30135784)
    d = res["document"]
    assert "error" not in res, res
    assert d["document_id"] == 30135784
    assert d["incoming_type"] == "municipal_answer" and d["direction_group"] == "municipality"
    assert d["result_type_label"] == "შუალედური" and d["document_status_label"] == "დასრულებული"
    assert d["parent_document_id"] == 29203343 and d["deadline"] == "2026-01-05"
    assert d["action_document_id"] == 29203343
    assert d["fields"] == [{"section": "მოთხოვნის შინაარსი", "label": "მოთხოვნის ტექსტი",
                            "value": next(f["value"] for f in d["fields"] if f["label"] == "მოთხოვნის ტექსტი")}]
    assert len(d["files"]) == 1
    f = d["files"][0]
    assert f["label"].endswith("pdf ფაილი") and f["title"] == f["label"]
    assert f["url"].endswith("/storage/download/promise/main/333333333333333333333333")
    assert d["withheld"] == {"fields": 4, "files": 1}
    loc = d["locations"][0]
    assert loc["cadastral_code"] == "05.22.37.001" and loc["area_m2"] == 319 and loc["owners_withheld"] == 1
    assert loc["lon"] == 41.635 and loc["lat"] == 41.645 and loc["map_url"].startswith("https://ms.gov.ge/msmap/#C=")
    assert d["fees"] == [{"days": 20, "price": 0}]
    _no_personal(res)

    _stub(monkeypatch, [fx("case_answer_chain.json"), fx("translations_labels.json"),
                        fx("document_answer_fields.json")])
    pers = _apps().get(29203343, document_id=30135784, include_personal=True)
    pd = pers["document"]
    assert pd["applicants"] == [{"first_name": "სახელი", "last_name": "გვარი",
                                 "personal_number": "00000000000", "main": True, "match": "id_confirmed"}]
    assert pd["locations"][0]["owners"] == ["სახელი გვარი"]
    assert pd["files"][0]["file_name"] == "ფაილი.pdf"
    text = json.dumps(pers, ensure_ascii=False)
    for forbidden in ("person@example.invalid", "500000000", "1900-01-01"):
        assert forbidden not in text
    assert "მისამართი\"" not in text and "livingPlace" not in text and "birthDate" not in text
    assert "answerDocumentValues" not in text and pers["personal_data_warning"]["en"]


def test_invalid_document_id_is_partial(monkeypatch):
    _stub(monkeypatch, [fx("case_answer_chain.json"), fx("translations_labels.json"),
                        (400, fx("error_invalid_document.json"))])
    res = _apps().get(29203343, document_id=1)
    assert res["found"] is True and res["document"] is None and res["partial"] is True
    assert res["document_error"]["error_code"] == "bad_input"
    assert res["document_error"]["error"].startswith("HTTP 400")


def test_org_code_guard():
    api = _apps()
    row = {"id": 1, "documentNo": "1-1", "organizationName": "შპს ტესტი", "orgCode": "12345678901",
           "documentStatus": 7, "resultTypeId": 1, "incomingTypeId": 2}
    out = api._row(row, None, False)
    assert out["organization"] == {"name": "შპს ტესტი",
                                   "code_withheld": "not a 9-digit company code (possibly an individual's personal number)"}
    assert "12345678901" not in json.dumps(out, ensure_ascii=False)
    row["orgCode"] = "123456789"
    assert api._row(row, None, False)["organization"] == {"name": "შპს ტესტი", "code": "123456789"}


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _harness import run
    run(globals())
