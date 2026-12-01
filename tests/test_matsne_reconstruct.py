"""Offline tests for the unofficial article reconstruction of paywalled subordinate acts
(matsne_reconstruct.py + MatsneAPI.amendment_index / reconstruct_article; no network).

    uv run python tests/test_matsne_reconstruct.py
    uv run --no-project --with pytest python -m pytest -q tests

Fixtures (tests/fixtures/matsne/reconstruct/, captured anonymously 2026-12-01):
  * subordinate_acts.json - the VERBATIM plain text (MatsneAPI._maindoc_text of the view page) of
    7 amending acts of Government Resolution №257 (doc 4578118: №270, №246, №273, №378, №58, №112,
    №21) and 4 of MoF Order №996 (doc 1167887: publications 71, 113, 141, 239), plus the original
    (signed-out) text of article 14 of doc 4578118.
  * law_cases.json - ground truth from LAWS, whose consolidated versions are free: the article as it
    stood in an older publication (base_text), matsne's current consolidated article (current_text)
    and the verbatim text of the amending laws in between that touch it (Tax Code 1043717 art. 26,
    157, 194 from publication 228; General Administrative Code 16270 art. 92 from publication 30).
  * ../sub_paywalled.html - the real signed-out page of doc 4578118 reduced to articles 1-2 (shared
    with test_matsne_auth.py); its list of 31 amending acts drives the index tests.  Amending acts
    that are not in subordinate_acts.json are served as a SYNTHETIC act with no instruction (marked
    in `Site.page`).
"""

import json
import os
import re
import sys
import tempfile
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import matsne_api  # noqa: E402
import matsne_reconstruct as R  # noqa: E402
from matsne_api import STATE_DIR_ENV, MatsneAPI  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
FIX = Path(__file__).resolve().parent / "fixtures" / "matsne"
SUB = json.loads((FIX / "reconstruct" / "subordinate_acts.json").read_text(encoding="utf-8"))
LAW = json.loads((FIX / "reconstruct" / "law_cases.json").read_text(encoding="utf-8"))
PAYWALLED = (FIX / "sub_paywalled.html").read_text(encoding="utf-8")
DOC = 4578118

if __name__ == "__main__":  # plain-script run: never touch the user's real state directory
    os.environ[STATE_DIR_ENV] = tempfile.mkdtemp(prefix="ordo-state-")
    os.environ["ORDO_CREDENTIAL_STORE"] = "off"


def parsed(act_id: str, doc: str = str(DOC)) -> dict:
    rec = SUB["acts"][act_id]
    return R.parse_amending_act(rec["text"], rec["meta"], SUB["targets"][doc])


def act_id(number: str) -> str:
    return next(k for k, v in SUB["acts"].items() if v["meta"]["number"] == number)


def act_by_pub(pub: int) -> str:
    return next(k for k, v in SUB["acts"].items() if v["meta"]["publication"] == pub
                and v["meta"]["number"] not in ("270", "246", "273", "378", "58", "112", "21"))


# ── parser: patterns observed in the amending acts ───────────────────────

def test_numbered_list_of_instructions_with_quoted_new_text():
    p = parsed(act_id("270"))
    ops = [(i["op"], i["unit"], i["articles"], i["parts"], i["subs"]) for i in p["instructions"]]
    assert ops == [
        ("replace", "act_title", [], [], []),
        ("replace", "preamble", [], [], []),
        ("replace", "paragraph", ["1"], ["1"], []),
        ("add", "subparagraph", ["14"], ["1"], ["გ"]),
        ("replace", "subparagraph", ["50"], ["2"], ["ჰ⁴"]),
        ("add", "subparagraph", ["50"], ["2"], ["ჰ⁵"]),
        ("replace", "paragraph", ["60"], ["5"], []),
    ]
    third = p["instructions"][2]
    assert third["new_text"].startswith("1. ეს დადგენილება მოიცავს") and not third["new_text"].endswith("“.")
    assert third["instruction"].startswith("3. პირველი მუხლის პირველი პუნქტი ჩამოყალიბდეს")
    # the nested sub-points of the added "გ" stay inside its quoted text
    assert "გ.ბ.ე) 10 წლის სტაჟისა" in p["instructions"][3]["new_text"]
    assert p["entry_into_force"] and "ამოქმედდეს გამოქვეყნებისთანავე" in p["entry_into_force"][0]


def test_context_from_the_intro_line_and_insert_position():
    p = parsed(act_id("246"))  # "… დადგენილების მე-14 მუხლის პირველი პუნქტის:" then "1. „გ“ …", "2. „გ“-ის შემდეგ …"
    a, b = p["instructions"]
    assert (a["op"], a["articles"], a["parts"], a["subs"]) == ("replace", ["14"], ["1"], ["გ"])
    assert (b["op"], b["articles"], b["parts"], b["subs"]) == ("add", ["14"], ["1"], ["დ"])
    assert b["after"] == {"unit": "sub", "label": "გ"}


def test_single_instruction_inside_the_intro_line():
    p = parsed(act_id("273"))
    (only,) = p["instructions"]
    assert (only["op"], only["articles"], only["parts"], only["subs"]) == ("replace", ["14"], ["1"], ["ბ"])
    assert only["new_text"].startswith("ბ) ეკონომიკური თანამშრომლობისა")


def test_added_chapter_is_split_into_its_articles():
    p = parsed(act_id("58"))
    derived = [i for i in p["instructions"] if i.get("derived_from_chapter")]
    assert [i["articles"] for i in derived] == [["67^2"]]
    assert derived[0]["new_text"].startswith("მუხლი 67².") and derived[0]["op"] == "add"
    title_and_part = [i for i in parsed(act_id("112"))["instructions"] if i["unit"] == "title_other"]
    assert title_and_part and title_and_part[0]["parts"] == ["1"]


def test_kari_section_addition_and_deletions_of_order_996():
    kari = parsed(act_by_pub(113), "1167887")["instructions"]
    assert kari[0]["unit"] == "chapter" and kari[0]["chapter"] == "კარი VII¹"
    assert all(i["articles"] for i in kari[1:]) and len(kari) > 1
    dels = parsed(act_by_pub(71), "1167887")["instructions"]
    kinds = {(i["op"], i["unit"], i.get("chapter")) for i in dels}
    assert ("delete", "subparagraph", None) in kinds and ("delete", "chapter", "თავი XIV¹") in kinds
    assert ("delete", "annex", None) in kinds


def test_two_sub_points_in_one_intro_instruction():
    (ins,) = parsed(act_by_pub(141), "1167887")["instructions"]
    assert (ins["articles"], ins["parts"], ins["subs"]) == (["79"], ["4"], ["ბ", "გ"])


def test_an_act_amending_another_amending_act_is_not_applied_to_the_target():
    p = parsed(act_by_pub(239), "1167887")
    assert p["instructions"] and all(i["other_act"] for i in p["instructions"])
    assert not any(R.relevant(i, "2", {}) for i in p["instructions"])


def test_unclassifiable_instruction_is_kept_verbatim_as_unparsed():
    text = ("„X“ შესახებ საქართველოს კანონში ცვლილების შეტანის შესახებ\nმუხლი 1\n"
            "„ნორმატიული აქტების შესახებ“ … შეტანილ იქნეს ცვლილება და:\n"
            "1. 2021 წლის 1 აპრილიდან ძალადაკარგულად გამოცხადდეს:\n"
            "მუხლი 2\nეს კანონი ამოქმედდეს გამოქვეყნებისთანავე.")  # wording seen in a Labour Code amendment
    p = R.parse_amending_act(text, {"number": "1", "date": "01/01/2021", "title": "ცვლილების შეტანის შესახებ"},
                             {"number": "", "title": "X"})
    (ins,) = p["instructions"]
    assert ins["op"] == "unparsed" and "ძალადაკარგულად გამოცხადდეს" in ins["instruction"] and ins["reason"]


def test_word_operations():  # SYNTHETIC wording, the standard formula of Georgian amending acts
    ctx = [(-1, {})]
    r = R._instruction(R._flat("2. მე-5 მუხლის მე-2 პუნქტში სიტყვები „ათი დღის“ შეიცვალოს სიტყვებით „ხუთი დღის“."),
                       "2. …", ctx, False)
    assert (r["op"], r["articles"], r["parts"], r["old_words"], r["new_words"]) == \
        ("replace_words", ["5"], ["2"], "ათი დღის", "ხუთი დღის")
    d = R._instruction(R._flat("მე-5 მუხლის პირველ პუნქტში სიტყვები „ან ფოსტით“ ამოღებულ იქნეს."), "…", ctx, False)
    assert (d["op"], d["old_words"]) == ("delete_words", "ან ფოსტით")


def test_ordinals_and_dates():
    assert [R.ord_key(t) for t in ("პირველი", "მე-14", "50-ე", "33¹", "67²")] == ["1", "14", "50", "33^1", "67^2"]
    assert R._expand_keys(R._ord_list("მე-15 – მე-17")) == ["15", "16", "17"]
    assert R.clause_dates("ამოქმედდეს 2027 წლის 1 იანვრიდან და 2026 წლის პირველი ივლისიდან") == \
        ["2027-01-01", "2026-07-01"]


# ── patterns found by comparing with the paid consolidated text of Order №996 ─────────────

O996 = json.loads((FIX / "reconstruct" / "order996_acts.json").read_text(encoding="utf-8"))


def p996(number: str) -> dict:
    rec = next(v for v in O996["acts"].values() if v["meta"]["number"] == number)
    return R.parse_amending_act(rec["text"], rec["meta"], O996["target"])


def test_part_named_by_a_word_ordinal_is_not_a_whole_article():
    ins = [i for i in p996("267")["instructions"] if i.get("articles") == ["95"]]
    assert ins and ins[0]["unit"] == "paragraph" and ins[0]["parts"] == ["2"]   # "95-ე მუხლის მეორე პუნქტი"
    art = "მუხლი 95. სათაური\n1. პირველი.\n2. მეორე."
    bad = {**ins[0], "unit": "article", "parts": []}                            # the old misreading
    assert R.apply_instruction(R.parse_article(art), bad, "95", {})[1] == "not_applied"


def test_number_after_the_word_and_broken_spacing():
    dels = [i for i in p996("302")["instructions"] if i["op"] == "delete" and i.get("articles") == ["75^7"]]
    assert dels and dels[0]["unit"] == "article"                                # "მუხლი 75⁷ ამოღებულ იქნ ე ს."
    adds = [i for i in p996("209")["instructions"] if i.get("articles") == ["80^1", "80^2"]]
    assert adds and adds[0]["op"] == "add"                                      # "80¹ და 80² მ უხლ ებ ი", "2 ." labels
    r = R.reconstruct(None, "80^2", [p996("209")])
    assert r["confidence"] == "high" and r["reconstructed_text"].startswith("მუხლი 80².")  # "80². …" without "მუხლი"


def test_verb_inherited_from_the_list_heading():
    ins = p996("29")["instructions"]                     # "1. 33-ე მუხლის შემდეგ დაემატოს:" / "ბ) … 33¹ და 33² მუხლები:"
    arts = [i for i in ins if i.get("unit") == "article"]
    assert arts and arts[0]["op"] == "add" and arts[0]["articles"] == ["33^1", "33^2"]
    assert arts[0]["after"] == {"unit": "article", "label": "33"}
    assert any(i["unit"] == "annex" for i in ins)       # "ა) დანართი №II-04¹ თანდართული რედაქციით"
    assert not any(i["op"] == "unparsed" for i in ins)


def test_later_act_rewriting_an_earlier_amending_act_wins():
    r = R.reconstruct(None, "11^2", [p996("331"), p996("16")])  # №16 (2021) re-wrote item 1 of №331 (2020)
    (row,) = r["instructions"]
    assert row["status"] == "applied" and row["as_amended_by"]["number"] == "16"
    t331 = next(i["new_text"] for i in p996("331")["instructions"] if "11^2" in i.get("articles", []))
    assert any(l not in t331 for l in r["reconstructed_text"].split("\n"))     # the wording is №16's


def test_new_text_without_opening_quotation_mark():
    ins = next(i for i in p996("115")["instructions"] if i.get("articles") == ["1"] and i.get("parts") == ["3"])
    assert ins["new_text"].startswith("3. ამ მუხლის") and ins.get("quote_repaired")


def test_plain_text_splitter_takes_the_approved_instruction():
    text = ("მუხლი 1. დამტკიცდეს ინსტრუქცია\nმუხლი 2. ბრძანება ამოქმედდეს\n"
            "მუხლი 1. ინსტრუქციის მიზანი\n1. ტექსტი.\nმუხლი 2 ტერმინები\n1. ტერმინი.")    # SYNTHETIC
    m = R.article_map(R.split_articles_text(text))
    assert m["1"].startswith("მუხლი 1. ინსტრუქციის") and m["2"].startswith("მუხლი 2 ტერმინები")


def test_examples_and_notes_in_an_article():  # SYNTHETIC article in the observed layout
    art = ("მუხლი 9. წესი\n1. ზოგადი.\n2. ვადა.\nმაგალითი 1. პირველი მაგალითი.\nმაგალითი 2. მეორე მაგალითი.\n"
           "შენიშვნა: ამ მუხლის მოქმედება.")
    acts = [_act("1. მე-9 მუხლის მე-2 მაგალითი ჩამოყალიბდეს შემდეგი რედაქციით:\n„მაგალითი 2. ახალი მაგალითი.“.\n"
                 "2. მე-9 მუხლის პირველი მაგალითი ამოღებულ იქნეს.\n"
                 "3. მე-9 მუხლის მე-2 პუნქტის შემდეგ დაემატოს შემდეგი შინაარსის მე-3 პუნქტი:\n„3. ახალი ნაწილი.“.",
                 number="5")]
    r = R.reconstruct(art, "9", acts)
    assert r["confidence"] == "high", r["instructions"]
    lines = r["reconstructed_text"].split("\n")
    assert lines.index("3. ახალი ნაწილი.") < lines.index("მაგალითი 2. ახალი მაგალითი.")  # new last part before examples
    assert any(l.startswith("მაგალითი 1. (ამოღებულია - 01.02.2024, №5)") for l in lines)


def test_replaced_part_drops_its_note_but_keeps_its_example():  # SYNTHETIC (matsne: №996 art. 73¹, 111²)
    art = "მუხლი 4. წესი\n1. ძველი.\nშენიშვნა: ამ პუნქტის შენიშვნა.\n2. მეორე.\nმაგალითი 1. მაგალითი.\n3. მესამე."
    r = R.reconstruct(art, "4", [_act("1. მე-4 მუხლის პირველი პუნქტი ჩამოყალიბდეს შემდეგი რედაქციით:\n„1. ახალი.“.\n"
                                      "2. მე-4 მუხლის მე-2 პუნქტი ჩამოყალიბდეს შემდეგი რედაქციით:\n„2. ახალი მეორე.“.")])
    text = r["reconstructed_text"]
    assert "ამ პუნქტის შენიშვნა" not in text and "მაგალითი 1. მაგალითი." in text and r["confidence"] == "high"


# ── reconstruction: statuses and confidence ──────────────────────────────

def _acts_4578118() -> list:
    acts = [parsed(k) for k, v in SUB["acts"].items() if v["meta"]["publication"] < 40
            and v["meta"]["number"] in ("270", "246", "273", "378", "58", "112", "21")]
    return sorted(acts, key=lambda a: a["meta"]["publication"])


def test_article_14_of_resolution_257_is_rebuilt_with_high_confidence():
    original = SUB["original_articles"][str(DOC)]["14"]
    r = R.reconstruct(original, "14", _acts_4578118())
    assert r["confidence"] == "high" and r["applied"] == len(r["instructions"]) == 5
    text = r["reconstructed_text"]
    lines = text.split("\n")
    order = [l.split(")")[0] for l in lines if re.match(r"^[ა-ჰ]\)", l)][:5]
    assert order == ["ა", "ბ", "გ", "დ", "ე"]                     # გ, დ, ე added in the right places
    assert "ბ) ეკონომიკური თანამშრომლობისა" in text               # №273 replaced ბ
    assert "დაქირავებულ შესაბამის უფლებამოსილ ადმინისტრაციულ ორგანოს" in text  # №246's wording of გ wins
    assert r["instructions"][0]["amending_act"]["number"] == "270"  # chronological
    assert "მ) საჭიროების შემთხვევაში" in text                       # part 3 untouched


def test_article_added_by_a_chapter_then_amended():
    r = R.reconstruct(None, "67^2", _acts_4578118())
    assert r["confidence"] == "high" and [x["status"] for x in r["instructions"]] == ["applied"] * 3
    assert r["reconstructed_text"].startswith("მუხლი 67².")


def test_law_ground_truth_cases_match_matsne_exactly():
    for case in LAW["cases"]:
        acts = [R.parse_amending_act(LAW["acts"][str(i)]["text"], LAW["acts"][str(i)]["meta"], case["target"])
                for i in case["acts"]]
        acts.sort(key=lambda a: a["meta"]["publication"])
        r = R.reconstruct(case["base_text"], case["article"], acts)
        assert r["confidence"] == "high", (case["doc_id"], case["article"], r["instructions"])
        got, want = r["reconstructed_text"], case["current_text"]
        if (case["doc_id"], case["article"]) in ((1043717, "157"), (1043717, "194")):
            # matsne's editors turned the old last sub-point's '.' into ';' - in no amending act; the
            # reconstruction never invents punctuation, so these match only in the loose comparison
            assert R.comparable(got) != R.comparable(want)
            assert R.comparable(got, loose=True) == R.comparable(want, loose=True), case["article"]
        else:
            assert R.comparable(got) == R.comparable(want), (case["doc_id"], case["article"])


def test_unclosed_inner_quotation_mark_does_not_swallow_the_next_instructions():
    p = parsed(act_id("21"))  # №21 (2025): the quoted text of "კ"-"მ" never closes an inner „…
    got = [(i["op"], i["articles"], i["subs"]) for i in p["instructions"]]
    assert got == [("add", ["17"], [("range", "კ", "მ")]), ("add", ["30"], ["მ"]), ("add", ["36"], ["ვ"]),
                   ("replace", ["50"], ["შ"])], got
    assert p["instructions"][0].get("quote_repaired") and p["entry_into_force"]


def _act(instruction_lines: str, number: str = "9", date: str = "01/02/2024") -> dict:
    """SYNTHETIC one-article amending act for status tests."""
    text = ("„Y“ შესახებ ბრძანებაში ცვლილების შეტანის თაობაზე\nმუხლი 1\n"
            "„Y“ შესახებ მინისტრის 2020 წლის 1 მაისის №5 ბრძანებაში შეტანილ იქნეს ცვლილება და:\n"
            + instruction_lines + "\nმუხლი 2\nბრძანება ამოქმედდეს 2099 წლის 1 იანვრიდან.")
    return R.parse_amending_act(text, {"number": number, "date": date, "publication": 1,
                                       "title": "ცვლილების შეტანის თაობაზე"}, {"number": "5", "title": "Y"})


ART = "მუხლი 3. ტერმინები\n1. ტერმინებს აქვს შემდეგი მნიშვნელობა:\nა) პირი – ფიზიკური პირი;\nბ) ორგანო – სამინისტრო.\n2. ვადა არის ათი დღე."


def test_not_applied_and_confidence_none():
    r = R.reconstruct(ART, "3", [_act("1. მე-3 მუხლის პირველი პუნქტის „ვ“ ქვეპუნქტი ჩამოყალიბდეს შემდეგი რედაქციით:\n„ვ) ახალი;“.")])
    (row,) = r["instructions"]
    assert row["status"] == "not_applied" and "not found" in row["reason"]
    assert r["confidence"] == "none" and r["reconstructed_text"] == R.render(R.parse_article(ART))


def test_partial_when_one_of_two_is_applied_and_word_replacement_once_only():
    r = R.reconstruct(ART, "3", [_act(
        "1. მე-3 მუხლის მე-2 პუნქტში სიტყვები „ათი დღე“ შეიცვალოს სიტყვებით „ხუთი დღე“.\n"
        "2. მე-3 მუხლის პირველ პუნქტში სიტყვა „პირი“ შეიცვალოს სიტყვით „სუბიექტი“.")])
    assert [x["status"] for x in r["instructions"]] == ["applied", "not_applied"]
    assert "2 times" in r["instructions"][1]["reason"] or "occur 2" in r["instructions"][1]["reason"]
    assert "2. ვადა არის ხუთი დღე." in r["reconstructed_text"] and r["confidence"] == "partial"


def test_repeal_keeps_the_label_and_punctuation():
    r = R.reconstruct(ART, "3", [_act("1. მე-3 მუხლის პირველი პუნქტის „ა“ ქვეპუნქტი ამოღებულ იქნეს.", number="77")])
    assert "ა) (ამოღებულია - 01.02.2024, №77);" in r["reconstructed_text"] and r["confidence"] == "high"
    assert r["entry_into_force"][0]["text"].startswith("ბრძანება ამოქმედდეს 2099")


def test_unattributed_instruction_caps_confidence():
    acts = [_act("1. ამ ბრძანების რაღაც ნაწილი შეიცვალოს:")]
    r = R.reconstruct(ART, "3", acts)
    assert r["instructions"] == [] and r["unattributed_count"] == 1 and r["confidence"] == "partial"


# ── MatsneAPI: index, cache, cap, short-circuit ──────────────────────────

def _act_page(text: str) -> str:
    body = "".join(f"<p>{escape(line)}</p>" for line in text.split("\n"))
    return f'<html><body><div class="document" id="maindoc">{body}</div></body></html>'


class Site(MatsneAPI):
    """MatsneAPI whose page fetches come from the fixtures; counts amending-act fetches."""

    def __init__(self, main_page: str = PAYWALLED, **kw):
        super().__init__(rate_limit=0, **kw)
        self.main_page = main_page
        self.fetches = []

    def get_document_html(self, doc_id, publication=None, lang=None):
        if doc_id == DOC or doc_id == 31702:
            return self.main_page
        self.fetches.append(doc_id)
        rec = SUB["acts"].get(str(doc_id))
        if rec:
            return _act_page(rec["text"])
        # SYNTHETIC: an amending act that is not in the fixture, with no instruction of its own
        return _act_page("„…“ დადგენილებაში ცვლილების შეტანის თაობაზე\nმუხლი 1\n"
                         "დადგენილება ამოქმედდეს გამოქვეყნებისთანავე.")


def fresh(monkeypatch) -> str:
    d = tempfile.mkdtemp(prefix="ordo-state-")
    monkeypatch.setitem(os.environ, STATE_DIR_ENV, d)
    monkeypatch.setitem(os.environ, "ORDO_CREDENTIAL_STORE", "off")
    monkeypatch.setattr(MatsneAPI, "_RECON_MEM", {})
    return d


def test_act_page_round_trip():
    rec = SUB["acts"][act_id("270")]
    assert MatsneAPI()._maindoc_text(_act_page(rec["text"])) == rec["text"]


def test_index_is_built_over_several_calls_and_reconstructs_article_1(monkeypatch):
    state = fresh(monkeypatch)
    site = Site()
    first = site.reconstruct_article("1", doc_id=DOC, max_fetch=12)
    assert first["complete"] is False and first["acts_indexed"] == 12 and first["acts_total"] == 31
    assert first["reconstructed_text"] is None and "call matsne_reconstruct_article again" in first["next_step"].lower()
    assert first["original_text"].startswith("მუხლი 1.") and "UNOFFICIAL" in first["warning"]
    second = site.reconstruct_article("1", doc_id=DOC, max_fetch=12)
    third = site.reconstruct_article("1", doc_id=DOC, max_fetch=12)
    assert (second["acts_indexed"], third["acts_indexed"], third["complete"]) == (24, 31, True)
    assert len(site.fetches) == 31 == len(set(site.fetches))        # every act fetched exactly once
    assert third["confidence"] == "high" and third["instructions"][0]["amending_act"]["number"] == "270"
    assert "(მათ შორის, რადიაციული ან ბირთვული ობიექტების)" in third["reconstructed_text"]
    assert third["mode"] == "reconstruction" and third["unofficial"] is True and third["paywalled"] is not False
    assert os.path.exists(os.path.join(state, "amendment_index", f"{DOC}.json.gz"))
    part = site.reconstruct_article("1", doc_id=DOC, part=1)
    assert part["reconstructed_part_text"].startswith("1. ეს დადგენილება მოიცავს") and site.fetches[31:] == []


def test_disk_cache_and_incremental_refresh(monkeypatch):
    fresh(monkeypatch)
    Site().amendment_index(DOC, max_fetch=60)
    monkeypatch.setattr(MatsneAPI, "_RECON_MEM", {})                # a new process: memory empty
    again = Site()
    out = again.amendment_index(DOC, max_fetch=60)
    assert out["complete"] and again.fetches == []                  # everything came from disk
    # matsne lists one more amending act -> only that one is fetched
    extra = ('<a href="/ka/document/view/999001" class="row list-group-item"><div class="col-md-1">32</div>'
             '<div class="col-md-12">ახალი</div>მიღების თარიღი: 01/11/2026<br/>დოკუმენტის ნომერი: 999<br/></a>')
    page = PAYWALLED
    i = page.find('<a href="/ka/document/view/', page.find('id="changesModal"'))
    newer = Site(main_page=page[:i] + extra + page[i:])
    out = newer.amendment_index(DOC, max_fetch=60)
    assert out["acts_total"] == 32 and out["complete"] and newer.fetches == [999001]


def test_per_call_cap(monkeypatch):
    fresh(monkeypatch)
    monkeypatch.setattr(MatsneAPI, "RECON_MAX_FETCH_CAP", 5)
    site = Site()
    out = site.amendment_index(DOC, max_fetch=50)
    assert out["fetched_this_call"] == 5 and out["complete"] is False and len(site.fetches) == 5
    assert site.reconstruct_article("1", doc_id=DOC, max_fetch=0)["acts_indexed"] == 5  # 0 = read nothing new
    assert site.amendment_index(DOC, max_fetch=-1)["error"]


def test_not_paywalled_returns_the_real_consolidated_article(monkeypatch):
    fresh(monkeypatch)
    law_page = (FIX / "civil_parts.html").read_text(encoding="utf-8")
    site = Site(main_page=law_page)
    key = MatsneAPI._group_articles(MatsneAPI()._split_articles(law_page))[0][0]
    out = site.reconstruct_article(key, doc_id=31702)
    assert out["mode"] == "consolidated" and out["reconstructed"] is False and out["text"].startswith("მუხლი")
    assert site.fetches == [] and "reconstructed_text" not in out


def test_nothing_is_written_inside_the_repo(monkeypatch):
    def snapshot():
        return {p for p in REPO.rglob("*") if ".git" not in p.parts and "__pycache__" not in p.parts
                and ".pytest_cache" not in p.parts}
    before = snapshot()
    state = fresh(monkeypatch)
    Site().reconstruct_article("1", doc_id=DOC, max_fetch=60)
    assert snapshot() == before
    assert not Path(state).resolve().is_relative_to(REPO)
    assert Path(MatsneAPI()._recon_store().directory).resolve() == (Path(state) / "amendment_index").resolve()


def test_paywall_warning_and_law_changes_point_to_the_tool(monkeypatch):
    fresh(monkeypatch)
    assert "matsne_reconstruct_article" in matsne_api.PAYWALL_NOTE
    import asyncio
    import mcp_server
    tools = {t.name: t for t in asyncio.run(mcp_server.app.list_tools())}
    assert "matsne_reconstruct_article" in tools and "matsne_reconstruct_article" in tools["matsne_law_changes"].description
    assert "matsne_reconstruct_article" in mcp_server.app.instructions


if __name__ == "__main__":
    from _harness import run
    run(globals())
