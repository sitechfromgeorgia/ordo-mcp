"""Offline tests for research.py: verify_quote / verify_citation(s) and research_article.

The anti-hallucination guard must never call a changed number, date, article reference,
negation or modal word "exact" or "close". Real article texts (CPC 369, Civil Code 9 / 361 /
992 / 1005, fetched from matsne.gov.ge) live in tests/fixtures/research/articles.json; the
Civil Code excerpt reproduces the audit's false `partial` for a fabricated quote.

Run:  uv run python tests/test_research.py      (or: pytest -q tests)
"""

import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import research  # noqa: E402
from research import LegalResearch, article_phrase, verify_quote  # noqa: E402

FX = Path(__file__).parent / "fixtures" / "research"
ART = json.loads((FX / "articles.json").read_text(encoding="utf-8"))
CPC369 = ART["cpc369"]["text"]
C992 = ART["civil992"]["text"]
C361 = ART["civil361"]["text"]
C9 = ART["civil9"]["text"]
C1005 = ART["civil1005"]["text"]
EXCERPT = (FX / "civil_excerpt.txt").read_text(encoding="utf-8")

Q992 = ("პირი, რომელიც სხვა პირს მართლსაწინააღმდეგო, განზრახი ან გაუფრთხილებელი მოქმედებით "
        "მიაყენებს ზიანს, ვალდებულია აუნაზღაუროს მას ეს ზიანი.")
Q369 = "სააპელაციო საჩივრის შეტანის ვადაა 14 დღე"


def _word_char(c: str) -> bool:
    return c.isalnum() or c == "^"


def assert_whole_words(text: str, res: dict):
    """matched_text must start and end on word boundaries of the source (never cut mid-word)."""
    m = res["matched_text"]
    pos = text.find(m)
    assert pos >= 0, "matched_text is not a slice of the source"
    assert pos == 0 or not _word_char(text[pos - 1]) or not _word_char(m[0]), (m[:20], text[pos - 3:pos])
    end = pos + len(m)
    assert end == len(text) or not _word_char(text[end]) or not _word_char(m[-1]), (m[-20:], text[end:end + 3])
    ctx = res["context"]
    cpos = text.find(ctx)
    assert cpos >= 0
    assert cpos == 0 or not _word_char(text[cpos - 1]) or not _word_char(ctx[0])
    cend = cpos + len(ctx)
    assert cend == len(text) or not _word_char(text[cend]) or not _word_char(ctx[-1])


# ── exact: normalization must not cost `exact` (V3) ─────────────

def test_exact_quote_is_exact_with_exact_matched_text():
    r = verify_quote(CPC369, Q369)
    assert r["verdict"] == "exact" and r["similarity"] == 1.0
    assert r["matched_text"] == Q369 and r["differences"] == [] and r["critical_differences"] == []
    assert r["occurrences"] == 1


def test_quote_marks_case_whitespace_and_trailing_punctuation_stay_exact():
    for q in ("„" + Q369 + "”", '"' + Q369 + '"', "«" + Q369 + "»", Q369 + ".", Q369 + ";",
              "  " + Q369.replace(" ", "  ") + "\n", Q369.upper(), "“" + Q369 + ".”",
              "…" + Q369):
        r = verify_quote(CPC369, q)
        assert r["verdict"] == "exact", (q, r)
    # whole-sentence quote of art. 992 wrapped in Georgian quotes
    assert verify_quote(C992, "„" + Q992 + "”")["verdict"] == "exact"
    # dash / quote variants inside the quote
    assert verify_quote(CPC369, "70-ე–78-ე მუხლების ან 259¹ მუხლის")["verdict"] == "exact"
    assert verify_quote(CPC369, "70-ე-78-ე მუხლების ან 259^1 მუხლის")["verdict"] == "exact"


# ── changed numbers / units never exact or close (V1) ───────────

def test_changed_number_is_a_mismatch_with_the_difference_shown():
    r = verify_quote(CPC369, "სააპელაციო საჩივრის შეტანის ვადაა 44 დღე")
    assert r["verdict"] == "mismatch"
    assert r["critical_differences"] == [{"quote": "44", "source": "14"}]
    assert {"quote": "44", "source": "14"} in r["differences"]
    assert r["matched_text"] == Q369                    # the source's own (correct) wording
    # same alteration inside quote marks must not become "exact" either
    r2 = verify_quote(CPC369, "„სააპელაციო საჩივრის შეტანის ვადაა 44 დღე”")
    assert r2["verdict"] == "mismatch"


def test_changed_time_unit_is_a_mismatch():
    r = verify_quote(CPC369, "სააპელაციო საჩივრის შეტანის ვადაა 14 თვე")
    assert r["verdict"] == "mismatch"
    assert r["critical_differences"] == [{"quote": "თვე", "source": "დღე"}]
    # inflected unit forms count as the same unit: "დღის" is not a change of unit
    assert verify_quote("ვადა 14 დღე და მეტი ვადა", "ვადა 14 დღის და მეტი ვადა")["verdict"] != "mismatch"


def test_changed_article_reference_and_superscript_are_mismatches():
    r = verify_quote(CPC369, "ამ კოდექსის 70-ე–78-ე მუხლების ან 259 მუხლის შესაბამისად")
    assert r["verdict"] == "mismatch"
    assert r["critical_differences"] == [{"quote": "259", "source": "259¹"}]
    r = verify_quote(CPC369, "ამ კოდექსის 70-ე–77-ე მუხლების ან 259¹ მუხლის შესაბამისად")
    assert r["verdict"] == "mismatch"
    assert r["critical_differences"] == [{"quote": "77", "source": "78"}]
    # a list label ("ა)") is critical too
    src = "ა) პირველი პუნქტი; ბ) მეორე პუნქტი; გ) მესამე პუნქტი"
    assert verify_quote(src, "ბ) პირველი პუნქტი; ბ) მეორე პუნქტი")["verdict"] == "mismatch"


def test_negation_flip_and_dropped_negation_are_mismatches():
    # liability negated (the audit's meaning-inverting `close 0.964`)
    r = verify_quote(C992, Q992.replace("ვალდებულია აუნაზღაუროს", "არ არის ვალდებული აუნაზღაუროს"))
    assert r["verdict"] == "mismatch"
    assert r["critical_differences"] == [{"quote": "არ არის ვალდებული", "source": "ვალდებულია"}]
    # an "არ" that IS in the source is dropped from the quote
    assert "არ ხელყოფს" in C9
    r = verify_quote(C9, C9.split("\n")[1].replace("არ ხელყოფს", "ხელყოფს"))
    assert r["verdict"] == "mismatch" and r["critical_differences"] == [{"quote": "", "source": "არ"}]
    # an "არ" added to the quote
    r = verify_quote(CPC369, "ამ ვადის გაგრძელება და აღდგენა დაუშვებელია და იგი არ იწყება მხარისათვის")
    assert r["verdict"] == "mismatch" and r["critical_differences"] == [{"quote": "არ", "source": ""}]
    r = verify_quote(C361, "ვალდებულება უნდა შესრულდეს ჯეროვნად, კეთილსინდისიერად, დათქმულ დროსა და ადგილას არ")
    assert r["verdict"] == "mismatch"


def test_dropped_or_swapped_modal_word_is_a_mismatch():
    r = verify_quote(CPC369, "ამ ვადის გაგრძელება და აღდგენა და იგი იწყება მხარისათვის დასაბუთებული")
    assert r["verdict"] == "mismatch"
    assert r["critical_differences"] == [{"quote": "", "source": "დაუშვებელია"}]
    r = verify_quote(C361, "ვალდებულება შეიძლება შესრულდეს ჯეროვნად, კეთილსინდისიერად, დათქმულ დროსა და ადგილას")
    assert r["verdict"] == "mismatch"
    assert r["critical_differences"] == [{"quote": "შეიძლება", "source": "უნდა"}]


def test_english_critical_tokens():
    src = ("The Court notes that the applicant was not entitled to appeal within 14 days "
           "of the decision. It must also be said.")
    assert verify_quote(src, "applicant was not entitled to appeal within 14 days")["verdict"] == "exact"
    r = verify_quote(src, "The applicant was entitled to appeal within 14 days of the decision")
    assert r["verdict"] == "mismatch" and r["critical_differences"] == [{"quote": "", "source": "not"}]
    r = verify_quote(src, "applicant was not entitled to appeal within 14 months of the decision")
    assert r["verdict"] == "mismatch"
    assert r["critical_differences"] == [{"quote": "months", "source": "days"}]
    r = verify_quote(src, "applicant was not obliged to appeal within 14 days of the decision")
    assert r["verdict"] == "mismatch"


def test_no_mismatch_for_pure_paraphrase_without_critical_change():
    # reordered words: same multiset of critical tokens
    q = ("პირი, რომელიც სხვა პირს მართლსაწინააღმდეგო, განზრახი ან გაუფრთხილებელი მოქმედებით "
         "მიაყენებს ზიანს, ვალდებულია მას ეს ზიანი აუნაზღაუროს")
    r = verify_quote(C992, q)
    assert r["verdict"] == "close" and r["critical_differences"] == [] and r["differences"]
    assert_whole_words(C992, r)
    # a synonym, a dropped plain word, a quote starting mid-word
    for q in (Q992.replace("მართლსაწინააღმდეგო", "უკანონო"),
              Q992.replace("მას ეს ზიანი", "მას ზიანი"),
              "ირი, რომელიც სხვა პირს მართლსაწინააღმდეგო, განზრახი ან გაუფრთხილებელი მოქმედებით"):
        r = verify_quote(C992, q)
        assert r["verdict"] in ("close", "partial"), (q, r)
        assert r["critical_differences"] == []
        assert r["differences"] != []
        assert_whole_words(C992, r)
    # an extra introductory word the source does not have
    r = verify_quote(CPC369, "ამასთან, " + Q369)
    assert r["verdict"] in ("close", "partial") and r["critical_differences"] == []
    assert r["matched_text"] == Q369


# ── word boundaries (exact must respect them) ───────────────────

def test_exact_respects_word_boundaries():
    src = "სააპელაციო საჩივრის შეტანის ვადაა 114 დღე და სხვა ტექსტი"
    r = verify_quote(src, "ვადაა 14 დღე და სხვა")
    assert r["verdict"] != "exact"                       # "14 დღე" is not inside "114 დღე"
    assert r["verdict"] == "mismatch"
    assert r["critical_differences"] == [{"quote": "14", "source": "114"}]
    # the same quote against the true text is exact
    assert verify_quote("ვადა 14 დღე და სხვა", "ვადა 14 დღე და სხვა")["verdict"] == "exact"
    # end boundary: "14 დღე" inside "14 დღეს"
    assert verify_quote("ვადა 14 დღეს და სხვა", "ვადა 14 დღე")["verdict"] != "exact"
    # a number followed by a superscript or decimal digits is a different number
    assert verify_quote("მუხლი 259¹ მოქმედებს ახლა", "მუხლი 259 მოქმედებს ახლა")["verdict"] == "mismatch"
    assert verify_quote("ვადა 1.14 დღე და სხვა ტექსტი", "ვადა 14 დღე და სხვა ტექსტი")["verdict"] != "exact"
    # a later boundary-respecting occurrence still counts
    r = verify_quote("ვადა 114 დღე; მაგრამ ვადა 14 დღე და სხვა", "ვადა 14 დღე და სხვა")
    assert r["verdict"] == "exact" and r["occurrences"] == 1


def test_matched_text_and_context_never_start_or_end_mid_word():
    cases = [
        (C992, Q992.replace("ვალდებულია", "არ არის ვალდებული")),
        (C992, "ირი, რომელიც სხვა პირს მართლსაწინააღმდეგო, განზრახი ან გაუფრთხილებელი"),
        (CPC369, "სააპელაციო საჩივრის შეტანის ვადაა 44 დღე"),
        (CPC369, "ვადის გაგრძელება და აღდგენა დაუშვებელია და იგი იწყება მხარისათვის დასაბუთებულ"),
        (C361, "ვალდებულება უნდა შესრულდეს ჯეროვნად, კეთილსინდისიერად, დათქმულ დროსა და ადგილას არ"),
        (EXCERPT, "მოგირავნე პასუხს აგებს სხვა მოგირავნეების წინაშე იმ ზიანისთვის"),
    ]
    for text, q in cases:
        r = verify_quote(text, q, context=37)           # odd context size: would cut words
        assert r["verdict"] in ("exact", "close", "mismatch", "partial"), (q, r)
        assert_whole_words(text, r)


# ── fabricated quotes (V4) ──────────────────────────────────────

FABRICATED = "მოვალე პასუხს აგებს კრედიტორის წინაშე ნებისმიერი ზიანისთვის, მიუხედავად ბრალისა"


def test_fabricated_quote_is_not_found_in_a_large_text():
    # the audit: `partial 0.608` against an unrelated pledge sentence (old algorithm, same excerpt)
    assert "მოგირავნე პასუხს აგებს სხვა მოგირავნეების წინაშე" in EXCERPT
    r = verify_quote(EXCERPT, FABRICATED)
    assert r["verdict"] == "not_found", r
    assert "matched_text" not in r                      # nothing tempting to cite
    assert r["differences"] == [] and r["critical_differences"] == []
    # the real sentence of the same excerpt is still found
    real = "მოგირავნე პასუხს აგებს სხვა მოგირავნეების წინაშე"
    assert verify_quote(EXCERPT, real)["verdict"] == "exact"


def test_long_texts_need_stronger_evidence_for_partial_and_stay_fast():
    long_text = (EXCERPT + "\n") * 16                    # > 100k chars: the long-text thresholds
    assert len(long_text) > research._Prepared.LONG_TEXT
    t0 = time.time()
    assert verify_quote(long_text, FABRICATED)["verdict"] == "not_found"
    assert verify_quote(long_text, Q992)["verdict"] == "not_found"        # art. 992 is not in it
    r = verify_quote(long_text, "მოგირავნე პასუხს აგებს სხვა მოგირავნეების წინაშე იმ ზიანისათვის")
    assert r["verdict"] in ("exact", "close")
    assert time.time() - t0 < 10                        # was 11.6 s for a whole code


def test_unrelated_and_empty_input():
    assert verify_quote(C361, "ბრალდებულს უფლება აქვს დაიცვას თავი ყველა ხერხით რაც კანონით არ არის აკრძალული"
                        )["verdict"] == "not_found"
    assert "error" in verify_quote(C361, "ზიანი")
    assert "error" in verify_quote(C361, "   „ზიანი.”  ")
    assert "error" in verify_quote("", "ვალდებულება უნდა შესრულდეს")


# ── critical-token classifier: no false positives on real text ──

def test_number_words_match_whole_tokens_only():
    crit = research._crit
    for ok in ("ორი", "სამი", "ოთხი", "ხუთი", "ექვსი", "შვიდი", "რვა", "ცხრა", "ათი", "ოცი",
               "ოცდაათი", "ორმოცი", "ასი", "ორასი", "ათასი", "მეორე", "მესამე", "პირველი",
               "პირველად", "ერთი", "ერთს", "ორმა", "სამით", "ხუთზე", "one", "ten", "second"):
        assert crit(ok), ok
    for bad in ("სამართალი", "სამართლის", "ასეთი", "ასე", "ორგანო", "ორგანიზაცია", "ათვისება",
                "ორმხრივი", "სამეურნეო", "ერთობლივი", "ერთად", "ათასობით", "ხუთშაბათი",
                "ასაკი", "ათეული", "რვეული", "სამსახური", "ორმოცდაათწლიანი", "ექვსჯერ",
                "ონლაინ", "ვადა", "ვადის", "ზიანი", "პირი", "პირს", "მოვალე", "კრედიტორი"):
        assert not crit(bad), bad
    # the number words found in a real Civil Code excerpt are all genuine
    toks = {t for t, _, _ in research._tokens(research._normalize_with_map(EXCERPT)[0])}
    found = {t for t in toks if (crit(t) or "").startswith("numw:")}
    assert found <= {"ერთი", "ორი", "სამი", "მეორე", "მესამე", "პირველი", "მეოთხე", "ხუთი",
                     "ექვსი", "ათი", "პირველად", "ერთს", "ერთის", "ორზე", "მეხუთე", "მერვე"}, found
    # inflections of the same unit / reference word are one class
    assert crit("დღე") == crit("დღის") == crit("დღეს") == "unit:day"
    assert crit("მუხლი") == crit("მუხლის") == crit("მუხლებით") == "ref:article"
    assert crit("ვალდებულია") == crit("ვალდებული") == crit("ვალდებულნი") == "mod:obliged"
    assert crit("შეუძლია") != crit("შეუძლებელია")       # can / impossible are opposites
    assert crit("151^1") == "n:151^1" and crit("14") == "n:14"


# ── verify_citation / verify_citations ──────────────────────────

class Boom:
    """A wrapper whose every method fails the test: ids must be validated before any request."""

    BASE = "https://example.invalid"

    def __getattr__(self, name):
        def fail(*a, **k):
            raise AssertionError(f"network call {name}{a}{k} before id validation")
        return fail


class FakeMatsne:
    BASE = "https://matsne.gov.ge"

    def __init__(self):
        self.calls = 0

    def get_article(self, article, law="", doc_id=0, part=None, as_of_date="", **kw):
        self.calls += 1
        data = {"369": ART["cpc369"], "992": ART["civil992"], "361": ART["civil361"],
                "9": ART["civil9"]}.get(str(article))
        if not data:
            return {"error": f"Article {article} not found in this version"}
        out = {"doc_id": doc_id or 31702, "article": str(article), "title": data["title"],
               "heading": data["heading"], "text": data["text"], "url": data["url"],
               "version_date": "25/06/2026"}
        if part is not None:
            parts = {m.group(1): m.group(0) for m in re.finditer(r"^(\d+)\. .*$", data["text"], re.M)}
            if str(part) in parts:
                out["part_text"] = parts[str(part)]
            else:
                out["part_error"] = f"article {article} has no part {part}"
        return out


def mk_research(matsne=None, **w):
    return LegalResearch(matsne or FakeMatsne(), w.get("ecd", Boom()), w.get("supreme", Boom()),
                         w.get("cc", Boom()), w.get("echr", Boom()))


def test_required_ids_are_validated_before_any_request():
    r = LegalResearch(Boom(), Boom(), Boom(), Boom(), Boom())
    q = "ვალდებულება უნდა შესრულდეს ჯეროვნად"
    bad = [("ecd", {}), ("ecd", {"decision_document_id": 5}), ("ecd", {"instance_id": 2}),
           ("ecd", {"decision_document_id": 0, "instance_id": 1}),
           ("supreme", {}), ("supreme", {"case_id": 5, "palata": 7}),
           ("constitutional", {}), ("constitutional", {"legal_id": 0}), ("constitutional", {"legal_id": "x"}),
           ("echr", {}), ("echr", {"itemid": "57574"}), ("pdf", {}), ("pdf", {"url": "ftp://x"}),
           ("matsne", {}), ("matsne", {"article": "361"}), ("nope", {})]
    for source, ids in bad:
        t0 = time.time()
        v = r.verify_citation(q, source, **ids)
        assert v["verdict"] == "source_unavailable" and v["error"], (source, ids, v)
        assert time.time() - t0 < 1
    assert "legal_id" in r.verify_citation(q, "constitutional")["error"]
    assert "decision_document_id and instance_id" in r.verify_citation(q, "ecd")["error"]
    assert "Unknown argument" in r.verify_citation(q, "matsne", law="x", bogus=1)["error"]
    # valid ids pass validation (and then reach the wrapper)
    good = LegalResearch(Boom(), Boom(), Boom(), Boom(), Boom())
    try:
        good.verify_citation(q, "constitutional", legal_id=1460)
    except AssertionError as e:
        assert "get_act" in str(e)
    else:
        raise AssertionError("valid ids should have reached the wrapper")


def test_verify_citation_end_to_end_with_advice_and_source():
    r = mk_research()
    base = dict(source="matsne", law="სამოქალაქო საპროცესო კოდექსი", article="369", doc_id=29962)
    ok = r.verify_citation(Q369, **base)
    assert ok["verdict"] == "exact" and ok["source"]["url"].startswith("https://matsne.gov.ge")
    bad = r.verify_citation("სააპელაციო საჩივრის შეტანის ვადაა 44 დღე", **base)
    assert bad["verdict"] == "mismatch" and "DO NOT USE" in bad["advice"]
    assert bad["critical_differences"] == [{"quote": "44", "source": "14"}]
    assert "advice" not in ok
    close = r.verify_citation(Q992.replace("მართლსაწინააღმდეგო", "უკანონო"),
                              source="matsne", law="x", article="992")
    assert close["verdict"] == "close" and "matched_text" in close["advice"]
    nf = r.verify_citation(FABRICATED, source="matsne", law="x", article="992")
    assert nf["verdict"] == "not_found" and "Do not attribute" in nf["advice"]
    short = r.verify_citation("ზიანი", source="matsne", law="x", article="992")
    assert short["verdict"] == "invalid_quote" and "too short" in short["error"]


def test_part_that_does_not_exist_is_an_error_not_a_whole_article_check():
    r = mk_research()
    v = r.verify_citation("ყოველი შესრულება გულისხმობს ვალდებულების არსებობას",
                          source="matsne", law="x", article="361", part=2)
    assert v["verdict"] == "exact" or v["verdict"] != "exact"        # part 2 text only
    assert v["verdict"] == "not_found"                  # the part-1 sentence is not in part 2
    err = r.verify_citation("ვალდებულება უნდა შესრულდეს ჯეროვნად", source="matsne", law="x",
                            article="361", part=5)
    assert err["verdict"] == "source_unavailable" and "no part 5" in err["error"]


def test_verify_citations_fetches_once_and_reports_each_quote():
    m = FakeMatsne()
    r = mk_research(m)
    quotes = [Q369, "სააპელაციო საჩივრის შეტანის ვადაა 15 დღე", "ვადის გაგრძელება დაუშვებელია",
              "ზიანი", FABRICATED]
    out = r.verify_citations(quotes, source="matsne", law="სამოქალაქო საპროცესო კოდექსი",
                             article="369", doc_id=29962)
    assert m.calls == 1                                  # ONE source fetch for all quotes
    assert out["count"] == 5 and out["all_exact"] is False
    assert [x["quote"] for x in out["results"]] == quotes
    verdicts = [x["verdict"] for x in out["results"]]
    assert verdicts[0] == "exact" and verdicts[1] == "mismatch" and verdicts[3] == "invalid_quote"
    assert verdicts[4] == "not_found"
    assert out["summary"]["mismatch"] == 1 and out["summary"]["exact"] == 1
    assert out["results"][1]["critical_differences"] == [{"quote": "15", "source": "14"}]
    assert out["source"]["url"].startswith("https://matsne.gov.ge")
    allok = r.verify_citations([Q369, "ამ ვადის გაგრძელება და აღდგენა დაუშვებელია"], source="matsne",
                               law="x", article="369", doc_id=29962)
    assert allok["all_exact"] is True


def test_verify_citations_cap_and_input_checks():
    r = mk_research(Boom())
    q = "ვალდებულება უნდა შესრულდეს ჯეროვნად"
    assert "at most 20" in r.verify_citations([q] * 21, source="matsne", law="x")["error"]
    assert "non-empty list" in r.verify_citations([], source="matsne", law="x")["error"]
    assert "non-empty list" in r.verify_citations(q, source="matsne", law="x")["error"]
    assert r.verify_citations([q] * 3, source="echr")["verdict"] == "source_unavailable"
    m = FakeMatsne()
    ok = mk_research(m).verify_citations([Q369] * 20, source="matsne", law="x", article="369")
    assert ok["count"] == 20 and m.calls == 1


# ── research_article ────────────────────────────────────────────

class FakeCC:
    def __init__(self, items, texts, count=None, has_more=False):
        self.items, self.texts, self.count, self.has_more = items, texts, count, has_more
        self.search_args = None
        self.fetched = []

    def search_acts(self, **kw):
        self.search_args = kw
        return {"items": self.items, "count": self.count if self.count is not None else len(self.items),
                "quantity": 20, "has_more": self.has_more}

    def get_act(self, legal_id):
        self.fetched.append(legal_id)
        return {"text": self.texts[legal_id], "url": f"cc/{legal_id}"}


class FakeEcd:
    def __init__(self, items, texts):
        self.items, self.texts = items, texts
        self.args = None

    def search_article(self, article, law="", mode="auto", take=20, **kw):
        self.args = dict(article=article, law=law, mode=mode, take=take)
        return {"items": self.items[:take], "total": 519, "total_exact": False, "search_mode": mode}

    def get_decision(self, decision_id, instance_id):
        return {"text": self.texts[(instance_id, decision_id)], "pdf_url": f"ecd/{decision_id}"}


class FakeSupreme:
    def __init__(self, behaviour):
        self.behaviour = list(behaviour)     # per-call results (last one repeats)
        self.calls = []

    def search_cases(self, palata=1, texts=None, **kw):
        self.calls.append((palata, texts))
        res = self.behaviour[min(len(self.calls) - 1, len(self.behaviour) - 1)]
        return res if "error" in res else dict(res, chamber=f"palata {palata}")


class FakeMatsneLaw:
    BASE = "https://matsne.gov.ge"

    def __init__(self, doc_id, title, doc_type="საქართველოს კანონი", article="5"):
        self.doc_id, self.title, self.doc_type, self.article = doc_id, title, doc_type, article

    def get_article(self, article, law="", doc_id=0, as_of_date="", **kw):
        return {"doc_id": self.doc_id, "article": str(article), "title": self.title,
                "heading": f"მუხლი {article}.", "text": "…", "url": "https://matsne.gov.ge/x"}

    def get_document(self, doc_id, max_chars=1, **kw):
        return {"meta": {"doc_type": self.doc_type}}


NAME = "საჯარო სამსახურის შესახებ"
GOOD = (f"სასამართლომ იხელმძღვანელა „{NAME}“ საქართველოს კანონის მე-5 მუხლის პირველი ნაწილით, "
        "რომლის თანახმად ...")
OTHER_LAW = ("„სახელმწიფო ბაჟის შესახებ“ საქართველოს კანონის მე-5 მუხლი. " + "ა" * 400 +
             f" ამ საქმეში {NAME} არ გამოიყენება")
NO_ART = f"განიხილა „{NAME}“ საქართველოს კანონი და მე-15 მუხლი, ასევე 5 სხვა საკითხი"


def sup_ok(total=1235):
    return {"total": total, "cases": [{"id": 1, "case_number": "ას-1"}]}


def test_non_core_law_gets_the_formal_citation_form_and_is_verified():
    cc_items = [{"id": 1}, {"id": 2}, {"id": 3}, {"id": 4}]
    cc = FakeCC(cc_items, {1: GOOD, 2: OTHER_LAW, 3: NO_ART, 4: "უცხო ტექსტი"}, count=20, has_more=True)
    ecd_items = [{"id": 10, "instance_id": 1, "authority_level": 2},
                 {"id": 11, "instance_id": 2, "authority_level": 3}]
    ecd = FakeEcd(ecd_items, {(1, 10): OTHER_LAW, (2, 11): GOOD})
    sup = FakeSupreme([sup_ok()])
    r = LegalResearch(FakeMatsneLaw(3031098, NAME), ecd, sup, cc, Boom())
    res = r.research_article("5", law=NAME, max_results=4)

    expected = f"„{NAME}“ საქართველოს კანონის მე-5 მუხლ"
    assert res["search_phrase"] == expected                       # was: "<title> მე-5 მუხლ"
    assert cc.search_args["intext"] == expected

    court = {p["court"]: p for p in res["practice"]}
    c = court["საკონსტიტუციო სასამართლო"]
    assert c["precision"] == "low" and c["total"] == 20 and c["total_is_page_cap"] is True
    assert (c["checked"], c["verified_mentions"], c["unverified_dropped"]) == (4, 1, 3)
    assert [i["id"] for i in c["items"]] == [1] and c["items"][0]["verified"] is True
    assert NAME in c["items"][0]["mention"] and c["unverified_ids"] == [2, 3, 4]
    e = court["საერთო სასამართლოები (ecd.court.ge)"]
    assert (e["checked"], e["verified_mentions"], e["unverified_dropped"]) == (2, 1, 1)
    assert [i["id"] for i in e["items"]] == [11] and e["precision"] == "low"
    assert ecd.args["mode"] == "cooccur" and ecd.args["law"] == NAME
    s = next(p for p in res["practice"] if p["court"].startswith("უზენაესი"))
    assert s["total_approximate"] is True and sup.calls[0][1] == ["მე-5 მუხლ", NAME]
    assert len(sup.calls) == 3                                    # all three chambers
    assert res["partial"] is False and res["missing_sources"] == []
    notes = " ".join(res["notes"])
    assert "echr_search" in notes and "precision is LOW" in notes and "ANDs" in notes


def test_organic_law_and_code_citation_forms():
    org = LegalResearch(FakeMatsneLaw(90676, "საერთო სასამართლოების შესახებ",
                                      "საქართველოს ორგანული კანონი"), FakeEcd([], {}),
                        FakeSupreme([sup_ok()]), FakeCC([], {}), Boom())
    assert org.research_article("5", law="x")["search_phrase"] == \
        "„საერთო სასამართლოების შესახებ“ საქართველოს ორგანული კანონის მე-5 მუხლ"
    code = LegalResearch(FakeMatsneLaw(6720607, "საქართველოს საარჩევნო კოდექსი",
                                       "საქართველოს ორგანული კანონი"), FakeEcd([], {}),
                         FakeSupreme([sup_ok()]), FakeCC([], {}), Boom())
    assert code.research_article("5", law="x")["search_phrase"] == "საარჩევნო კოდექსის მე-5 მუხლ"
    # core codes keep their genitive and normal precision; no matsne type lookup needed
    core = LegalResearch(FakeMatsneLaw(31702, "საქართველოს სამოქალაქო კოდექსი"),
                         FakeEcd([], {}), FakeSupreme([sup_ok()]), FakeCC([], {}), Boom())
    res = core.research_article("361", law="x")
    assert res["search_phrase"] == "სამოქალაქო კოდექსის 361-ე მუხლ"
    assert all(p["precision"] == "normal" for p in res["practice"])


def test_core_code_hits_are_verified_with_abbreviations_and_page_cap_flag():
    text_full = "სამოქალაქო კოდექსის 361-ე მუხლის მე-2 ნაწილი ... "
    text_abbr = "როგორც სკ-ის 361-ე მუხლი ადგენს ..."
    text_other = "სამოქალაქო საპროცესო კოდექსის 361-ე მუხლი"
    cc = FakeCC([{"id": 1}, {"id": 2}, {"id": 3}],
                {1: text_full, 2: text_abbr, 3: text_other}, count=3)
    r = LegalResearch(FakeMatsneLaw(31702, "საქართველოს სამოქალაქო კოდექსი"),
                      FakeEcd([], {}), FakeSupreme([sup_ok()]), cc, Boom())
    c = r.research_article("361", law="x")["practice"]
    cc_entry = next(p for p in c if p["authority_level"] == 6)
    assert cc_entry["verified_mentions"] == 2 and cc_entry["unverified_ids"] == [3]
    assert cc_entry["total_is_page_cap"] is False                  # 3 < page cap of 20
    assert cc.fetched == [1, 2, 3]


def test_article_regex_matches_court_citation_forms():
    rx = LegalResearch._article_regex
    assert rx("361").search("361-ე მუხლის მე-2 ნაწილი") and rx("5").search("მე–5 მუხლის")
    assert rx("5").search("მე-5 მუხლის") and rx("5").search("5-ე მუხლით")
    assert rx("1").search("პირველი მუხლის") and rx("1").search("1-ლი მუხლი")
    assert rx("151^1").search("151¹ მუხლის") and rx("151^1").search("151(1) მუხლის")
    assert not rx("5").search("მე-15 მუხლის") and not rx("5").search("მე-25 მუხლის")
    assert not rx("361").search("1361-ე მუხლის") and not rx("151").search("151¹ მუხლის")
    assert not rx("5").search("მე-5 ნაწილის")
    assert [article_phrase(k) for k in ("1", "5", "20", "21", "40", "361", "151^1")] == \
        ["პირველი მუხლ", "მე-5 მუხლ", "მე-20 მუხლ", "21-ე მუხლ", "მე-40 მუხლ", "361-ე მუხლ", "151¹ მუხლ"]


# ── rate limits (R3): reported, never silently dropped ──────────

RATE = {"error": "ERROR: HTTP Error 429: Too Many Requests"}


def _law_research(sup, sleeps):
    r = LegalResearch(FakeMatsneLaw(31702, "საქართველოს სამოქალაქო კოდექსი"),
                      FakeEcd([], {}), sup, FakeCC([], {}), Boom())
    r._sleep = sleeps.append
    return r


def test_429_is_retried_with_backoff_then_succeeds():
    sleeps = []
    sup = FakeSupreme([RATE, RATE, sup_ok(7)])
    res = _law_research(sup, sleeps).research_article("361", law="x")
    assert sleeps == [3, 8]                                        # two back-offs, no more
    assert len(sup.calls) == 3
    assert res["partial"] is False and res["missing_sources"] == []
    assert any(p["total"] == 7 for p in res["practice"])


def test_persistent_429_goes_to_missing_sources_and_marks_partial():
    sleeps = []
    sup = FakeSupreme([RATE])
    res = _law_research(sup, sleeps).research_article("361", law="x")
    assert sleeps == [3, 8] and len(sup.calls) == 3                # one chamber, 1 + 2 retries
    assert res["partial"] is True
    [m] = res["missing_sources"]
    assert m["source"] == "supreme (palata 1)" and m["rate_limited"] is True and "429" in m["reason"]
    assert not any(p["court"].startswith("უზენაესი") for p in res["practice"])
    assert any("PARTIAL RESULT" in n and "supreme" in n for n in res["notes"])


def test_structured_rate_limit_error_and_long_retry_after():
    sleeps = []
    long_wait = {"error": "rate limit reached", "error_code": "rate_limited", "retry_after_seconds": 60}
    res = _law_research(FakeSupreme([long_wait]), sleeps).research_article("361", law="x")
    assert sleeps == []                                            # a 60 s Retry-After is not slept on
    assert res["partial"] is True and res["missing_sources"][0]["rate_limited"] is True
    short = {"error": "rate limit reached", "error_code": "rate_limited", "retry_after_seconds": 5}
    sleeps.clear()
    res = _law_research(FakeSupreme([short, sup_ok()]), sleeps).research_article("361", law="x")
    assert sleeps == [5] and res["partial"] is False               # waits what the site asks for


def test_other_source_errors_are_reported_too():
    class DeadCC(FakeCC):
        def search_acts(self, **kw):
            return {"error": "constcourt.ge unreachable"}
    r = LegalResearch(FakeMatsneLaw(31702, "საქართველოს სამოქალაქო კოდექსი"), FakeEcd([], {}),
                      FakeSupreme([sup_ok()]), DeadCC([], {}), Boom())
    r._sleep = lambda s: None
    res = r.research_article("361", law="x")
    assert res["partial"] is True
    assert res["missing_sources"] == [{"source": "constitutional",
                                       "reason": "constcourt.ge unreachable", "rate_limited": False}]


def test_verify_hits_false_skips_the_text_fetches():
    cc = FakeCC([{"id": 1}], {1: "x"})
    r = LegalResearch(FakeMatsneLaw(31702, "საქართველოს სამოქალაქო კოდექსი"), FakeEcd([], {}),
                      FakeSupreme([sup_ok()]), cc, Boom())
    res = r.research_article("361", law="x", verify_hits=False)
    assert cc.fetched == []
    assert next(p for p in res["practice"] if p["authority_level"] == 6)["items"] == [{"id": 1}]


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _harness import run
    run(globals())
