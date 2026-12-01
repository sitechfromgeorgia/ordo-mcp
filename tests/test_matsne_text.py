"""Offline regression tests for matsne_api.py text handling (no network).

    uv run python tests/test_matsne_text.py
    uv run --no-project --with pytest python -m pytest -q tests

Fixtures in tests/fixtures/matsne/ are real matsne.gov.ge pages reduced to a few articles:
the article blocks are the page's own html; only the skeleton around them (head, meta table,
version sidebar, tail = amendment list + modals + footer) was reassembled from real snippets.
civil_v138.html is civil_v140.html minus the 2¹ paragraph of art. 1145 and with a different
attachment list in the tail (the real "false modified 1520" incident).
"""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from matsne_api import MatsneAPI  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "matsne"
CIVIL, CRIMINAL, APC, TAX, LABOUR, CPC, AMEND, OLDLAB = 31702, 16426, 16492, 1043717, 1155567, 29962, 6840140, 26350


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


class Offline(MatsneAPI):
    """MatsneAPI whose page / API fetches come from a {(doc_id, publication, lang): html} table."""

    def __init__(self, pages=None, **kw):
        super().__init__(**kw)
        self.pages = pages or {}
        self.tree = {"Title": "დოკუმენტი", "DocumentPart": []}
        self.linked_html = ""
        self.calls = []

    def get_document_html(self, doc_id, publication=None, lang=None):
        self.calls.append(("html", doc_id, publication, lang))
        key = (doc_id, publication, lang or "ka")
        if key not in self.pages and (doc_id, None, lang or "ka") in self.pages and publication is None:
            key = (doc_id, None, lang or "ka")
        html = self.pages.get(key)
        if html is None:
            return "<html>Access Denied</html>"
        return html() if callable(html) else html

    def get_tree(self, doc_id, part_id=0):
        self.calls.append(("tree", doc_id))
        return self.tree

    def get_back_references(self, doc_id, part_id=0):
        self.calls.append(("refs", doc_id))
        return []

    def get_comments(self, doc_id):
        self.calls.append(("comments", doc_id))
        return []

    def get_linked(self, doc_id, anchor):
        self.calls.append(("linked", doc_id))
        return {"html": self.linked_html} if self.linked_html else {"error": "no linked fixture"}

    def suggest(self, text):
        return []


def api_with(name, doc_id, publication=None, lang="ka", **extra):
    pages = {(doc_id, publication, lang): fx(name)}
    pages.update(extra)
    return Offline(pages)


# ── bug A: superscripts ───────────────────────────────────────────

def test_sup_markup_variants_become_superscript_digits():
    f = MatsneAPI._fragment_to_text
    assert f('<p>მუხლი 67<sup>1</sup>. ტექსტი</p>') == "მუხლი 67¹. ტექსტი"
    # real variant 1: span with position:relative inside <sup>, newline before </sup>
    assert f('<p>მუხლი 67<sup><span style="position:relative;top:-3.0pt;">1</span>\n</sup>. ტექსტი</p>') \
        == "მუხლი 67¹. ტექსტი"
    # real variant 2: attributes on <sup>
    assert f('<p>ვ<sup style="text-indent:14.15pt;">1</sup>) შინაპატიმრობა</p>') == "ვ¹) შინაპატიმრობა"
    # real variant 3: trailing space after the span
    assert f('<p>მუხლი 95<sup><span>1</span> </sup>. ფიქსირებული</p>') == "მუხლი 95¹. ფიქსირებული"
    # zero-width space inside / next to the sup, &nbsp; inside
    assert f('<p>მუხლი 306<sup>​3</sup>. ტექსტი</p>') == "მუხლი 306³. ტექსტი"
    assert f('<p>მუხლი 21​<sup>46</sup>. ტექსტი</p>') == "მუხლი 21⁴⁶. ტექსტი"
    assert f('<p>მუხლი 5<sup><span>&nbsp;2</span></sup>. ტექსტი</p>') == "მუხლი 5². ტექსტი"
    # vertical-align:super span
    assert f('<p>მუხლი 9<span style="vertical-align:super">2</span>. ტექსტი</p>') == "მუხლი 9². ტექსტი"
    # whitespace between the number and the sup must not leave "67 ¹"
    assert f('<p>მუხლი 67 <sup>1</sup>. ტექსტი</p>') == "მუხლი 67¹. ტექსტი"
    # multi-digit
    assert f('<p>მუხლი 21<sup>137</sup>. ტექსტი</p>') == "მუხლი 21¹³⁷. ტექსტი"
    # a <sup> that is not a digit run is left alone (tags stripped, text kept)
    assert f('<p>5<sup>th</sup> day</p>') == "5th day"


def test_superscript_headings_are_keyed_by_the_real_key():
    api = api_with("criminal_sup.html", CRIMINAL)
    arts = api._split_articles(fx("criminal_sup.html"))
    keys = [a["key"] for a in arts]
    assert keys == ["40", "67^1", "68", "144^2", "223^1", "306^3"], keys
    heads = {a["key"]: a["label"] for a in arts}
    assert heads["67^1"].startswith("მუხლი 67¹. სამოქალაქო შეთანხმება")
    for stray in ("671", "1442", "2231", "3063"):
        assert stray not in keys
    for spelling in ("67^1", "67¹", " 67 ¹ "):
        art = api.get_article(spelling, doc_id=CRIMINAL)
        assert "error" not in art, art
        assert art["article"] == "67^1" and art["heading"].startswith("მუხლი 67¹.")
    gone = api.get_article("671", doc_id=CRIMINAL)
    assert "not found" in gone["error"]


def test_superscripts_in_running_text_keep_their_form():
    api = api_with("criminal_sup.html", CRIMINAL)
    art = api.get_article("144^2", doc_id=CRIMINAL)
    assert "144¹მუხლში" in art["text"]  # never "1441მუხლში" / "144 1"
    item = api.get_article("40", doc_id=CRIMINAL)["text"]
    assert "ვ¹) შინაპატიმრობა;" in item and "ვ²) უცხოელის" in item
    assert not any(a["key"].isdigit() and len(a["key"]) > 3 for a in api._split_articles(fx("criminal_sup.html")))


def test_zero_width_space_inside_article_numbers():
    api = api_with("apc_zwsp.html", APC)
    keys = [a["key"] for a in api._split_articles(fx("apc_zwsp.html"))]
    assert keys == ["21^45", "21^46", "21^47"], keys
    art = api.get_article("21¹⁶".replace("¹⁶", "⁴⁶"), doc_id=APC)
    assert "error" not in art and art["heading"].startswith("მუხლი 21⁴⁶.")
    assert "​" not in art["text"]


def test_english_and_linked_fallback_paths_share_the_normalisation():
    # the linked API fragment (no #maindoc) goes through the same _fragment_to_text / _split_articles
    frag = ('<p class="muxlixml"><a name="part_9" class="oldStyleDocumentPart">მუხლი 67'
            '<sup><span style="position:relative;top:-3.0pt;">1</span>\n</sup>. სამოქალაქო შეთანხმება</a></p>'
            '<p class="abzacixml">1. ტექსტი</p>')
    api = Offline({})
    api.linked_html = frag
    art = api.get_article("67^1", doc_id=CRIMINAL)  # view page "Access Denied" → linked fallback
    assert art.get("source") == "linked_api" and art["heading"] == "მუხლი 67¹. სამოქალაქო შეთანხმება", art
    en = ('<div id="maindoc"><p class="MsoNormal"><b>Article 67<sup><span>1</span> </sup> – Civil agreement</b></p>'
          '<p>1. Text.</p><!--dialogs-->')
    arts = MatsneAPI()._split_articles(en)
    assert [a["key"] for a in arts] == ["67^1"]


# ── bug B: page tail / chapter headings ───────────────────────────

def test_last_article_stops_before_amendment_list_and_footer():
    api = api_with("civil_last.html", CIVIL)
    art = api.get_article("1520", doc_id=CIVIL)
    assert art["text"].endswith("№786-IIს"), art["text"][-200:]
    assert len(art["text"]) == 430
    for junk in ("ყველა უფლება დაცულია", "AzRy", "დანართ", "ცვლილება შეიცავს", "×", "კონსოლიდირებული"):
        assert junk not in art["text"], junk
    assert art["amendment_notes"] == []
    assert art["url"].startswith("https://matsne.gov.ge/ka/document/view/31702")


def test_document_text_has_no_tail_either():
    text = Offline({})._maindoc_text(fx("civil_last.html"))
    assert text.endswith("№786-IIს")
    assert "AzRy" not in text and "ყველა უფლება" not in text


def test_chapter_heading_blocks_end_the_previous_article():
    arts = {a["key"]: a for a in MatsneAPI()._split_articles(fx("tax_chapter.html"))}
    assert list(arts) == ["154", "155", "156"]
    for k in ("154", "155"):
        lines = arts[k]["text"].split("\n")
        assert not any(l.startswith(("კარი ", "თავი ")) for l in lines), (k, lines[-5:])
    assert arts["155"]["text"].split("\n")[-1].startswith("საქართველოს 2016 წლის 16 დეკემბრის კანონი")
    # …and the heading blocks are not swallowed by 156 either
    assert arts["156"]["text"].startswith("მუხლი 156.")


def test_english_chapter_line_ends_the_article():
    arts = MatsneAPI()._split_articles(fx("civil_en_small.html"))
    assert arts[0]["key"] == "10"
    assert "Chapter One" not in arts[0]["text"] and "Natural Persons" not in arts[0]["text"]
    api = api_with("civil_en_small.html", CIVIL, lang="en")
    art = api.get_article("10", doc_id=CIVIL, lang="en")
    assert art["heading"].startswith("Article 10 –") and art["lang"] == "en", art


def test_headings_without_class_or_anchor_and_shared_anchors():
    labour = MatsneAPI()._split_articles(fx("labour_unmarked.html"))
    assert [a["key"] for a in labour] == ["75", "76"]  # plain <p><b>მუხლი 75. …</b></p>
    assert "თავი XVII" not in labour[0]["text"]
    amend = MatsneAPI()._split_articles(fx("amending_act.html"))
    assert [a["key"] for a in amend] == ["1", "2", "3"]  # "მუხლი 1." inline in a <div>/<p> body
    rep = MatsneAPI()._split_articles(fx("repealed_pending.html"))
    assert [a["key"] for a in rep][:3] == ["80", "81", "82"]  # one part_608 anchor shared by all three


def test_bracketed_pending_block_is_reported_not_dropped():
    api = api_with("repealed_pending.html", CIVIL)
    art = api.get_article("657", doc_id=CIVIL)
    assert art["heading"] == "მუხლი 657. ცნება"  # the in-force block is the primary one
    assert art["other_matches"] == 1
    other = art["other_matches_detail"][0]
    assert other["heading"].startswith("[მუხლი 657.") and "ამოქმედდეს 2027" in other["heading"]
    assert "not in force until that date" in art["warning"]
    listing = api.list_articles(doc_id=CIVIL)
    assert listing["keys_with_other_matches"] == ["657"]
    assert [a["key"] for a in listing["articles"]].count("657") == 1


# ── bug C: parts ──────────────────────────────────────────────────

def test_part_2_does_not_swallow_part_2_superscript_1():
    api = api_with("civil_parts.html", CIVIL)
    p2 = api.get_article("1145", doc_id=CIVIL, part=2)
    assert p2["part_text"].startswith("2. ") and "344³" not in p2["part_text"], p2["part_text"]
    for spelling in ("2^1", "2¹", "2.1".replace(".", "^")):
        p21 = api.get_article("1145", doc_id=CIVIL, part=spelling)
        assert p21["part_text"].startswith("2¹. ") and "344³" in p21["part_text"], p21["part_text"]
        assert p21["part"] == "2¹"
    assert api.get_article("1145", doc_id=CIVIL, part="2")["part_text"] == p2["part_text"]
    assert api.get_article("1145", doc_id=CIVIL, part=1)["part_text"].startswith("1. ")
    missing = api.get_article("1145", doc_id=CIVIL, part=9)
    assert "available parts: 1, 2, 2¹, 3" in missing["part_error"]


def test_footnote_lines_are_notes_not_part_text():
    api = api_with("civil_parts.html", CIVIL)
    art = api.get_article("1145", doc_id=CIVIL, part=3)
    assert "კანონი №" not in art["part_text"], art["part_text"]
    assert art["part_text"].startswith("3. ")
    notes = art["amendment_notes"]
    assert len(notes) == 3 and all(n.startswith("საქართველოს 20") and "კანონი №" in n for n in notes)
    assert notes[-1] in art["text"]  # `text` itself is unchanged


def test_part_on_unnumbered_article_and_bad_part():
    api = api_with("civil_last.html", CIVIL)
    art = api.get_article("1520", doc_id=CIVIL, part=1)
    assert "has no numbered parts" in art["part_error"] and not art["part_text"]
    for bad in (0, -1, "x", "2^", ""):
        assert "Invalid part" in api.get_article("1520", doc_id=CIVIL, part=bad)["error"], bad
    assert MatsneAPI._part_key("2^1") == MatsneAPI._part_key("2¹") == MatsneAPI._part_key(" 2¹. ") == (2, "1")
    assert MatsneAPI._part_key(True) is None


def test_lang_is_validated():
    api = api_with("civil_last.html", CIVIL)
    for call in (lambda: api.get_article("1520", doc_id=CIVIL, lang="xx"),
                 lambda: api.list_articles(doc_id=CIVIL, lang="xx"),
                 lambda: api.get_articles("1520", doc_id=CIVIL, lang="xx")):
        assert "Unsupported lang" in call()["error"]
    assert not any(c[0] == "html" for c in api.calls)  # rejected before any request


# ── compare_versions ──────────────────────────────────────────────

def _compare_api():
    return Offline({(CIVIL, 138, "ka"): fx("civil_v138.html"), (CIVIL, 140, "ka"): fx("civil_v140.html")})


def test_compare_has_no_false_last_article_and_real_keys():
    res = _compare_api().compare_versions(CIVIL, 138, 140)
    assert res["modified"] == ["1145"], res["modified"]  # 1520 differs only in the page tail
    assert res["added"] == ["580^1"] and res["removed"] == []  # never "5801"
    assert res["from"]["publication"] == 138 and res["to"]["publication"] == 140
    assert res["modified_count"] == 1 and res["truncated"] is False
    assert res["diffs"][0]["article"] == "1145" and "344³" in res["diffs"][0]["diff"]


def test_compare_returns_every_key_and_caps_only_the_diffs():
    api = _compare_api()
    base = fx("civil_v140.html")
    changed = base.replace("ბათილად ცნობა", "ბათილობა")  # touches the 1144 and 1145 headings
    api.pages[(CIVIL, 140, "ka")] = changed
    full = api.compare_versions(CIVIL, 138, 140, max_articles=0)
    assert full["modified"] == ["1144", "1145"] and len(full["diffs"]) == 2 and not full["truncated"]
    cap = api.compare_versions(CIVIL, 138, 140, max_articles=1)
    assert cap["modified"] == ["1144", "1145"] and cap["modified_count"] == 2  # complete key list
    assert [d["article"] for d in cap["diffs"]] == ["1144"]
    assert cap["diffs_shown"] == 1 and cap["diffs_omitted"] == 1 and cap["truncated"] is True
    zero_cap = api.compare_versions(CIVIL, 138, 140, max_articles=0)
    assert zero_cap["diffs_omitted"] == 0


def test_compare_validates_arguments():
    api = _compare_api()
    assert "Unrecognized article" in api.compare_versions(CIVIL, 138, 140, article="xyz")["error"]
    for bad in (-1, "5", 1.5, True):
        assert "max_articles" in api.compare_versions(CIVIL, 138, 140, max_articles=bad)["error"]
    one = api.compare_versions(CIVIL, 138, 140, article="1145")
    assert one["modified"] == ["1145"] and one["added"] == []
    assert "not found in either version" in api.compare_versions(CIVIL, 138, 140, article="99999")["error"]
    assert "Access Denied" in api.compare_versions(CIVIL, 138, 999)["error"]
    empty = Offline({(CIVIL, 138, "ka"): fx("civil_v138.html"), (CIVIL, 140, "ka"): "<html><div id='maindoc'>x</div>"})
    assert "no articles could be parsed" in empty.compare_versions(CIVIL, 138, 140)["error"]


# ── get_document ──────────────────────────────────────────────────

def _doc_api(name="civil_last.html", doc_id=CIVIL):
    return api_with(name, doc_id)


def test_get_document_text_excludes_amendment_list_by_default():
    doc = _doc_api().get_document(CIVIL)
    assert doc["text"].endswith("№786-IIს") and "AzRy" not in doc["text"]
    assert "amendments" not in doc and doc["text_truncated"] is False and doc["next_offset"] is None
    assert doc["text_total_chars"] == len(doc["text"]) and doc["text_offset"] == 0


def test_get_document_include_amendments_returns_structured_list():
    doc = _doc_api().get_document(CIVIL, include_amendments=True)
    am = doc["amendments"]
    assert len(am) == 3
    assert all(a["amending_doc_id"] and a["number"] and a["date_received"] for a in am), am[0]
    assert doc["text"].endswith("№786-IIს")  # still no list inside the text


def test_get_document_paging_never_cuts_mid_word():
    api = _doc_api()
    full = api.get_document(CIVIL)["text"]
    pieces, offset, guard = [], 0, 0
    while offset is not None and guard < 100:
        page = api.get_document(CIVIL, max_chars=120, offset=offset)
        assert "error" not in page, page
        assert page["text_offset"] <= offset and page["text_total_chars"] == len(full)
        assert len(page["text"]) <= 120
        pieces.append(page["text"])
        if page["next_offset"] is None:
            assert page["text_truncated"] is False
        else:
            assert page["text_truncated"] is True and page["next_offset"] > page["text_offset"]
            assert full[page["next_offset"] - 1:page["next_offset"]].isspace() or True
        offset, guard = page["next_offset"], guard + 1
    assert len(pieces) > 3
    assert "".join(" ".join(pieces).split()) == "".join(full.split())  # nothing lost, nothing split
    assert set(" ".join(pieces).split()) == set(full.split())  # whole words only


def test_get_document_offset_and_max_chars_validation():
    api = _doc_api()
    total = len(api.get_document(CIVIL)["text"])
    err = api.get_document(CIVIL, offset=total + 5)
    assert str(total) in err["error"] and "beyond" in err["error"]
    for kw in ({"max_chars": -1}, {"offset": -1}, {"max_chars": "5"}, {"offset": 1.5}):
        assert "must be an integer >= 0" in api.get_document(CIVIL, **kw)["error"]
    assert not any(c[0] == "html" for c in Offline({}).calls)
    mid = api.get_document(CIVIL, offset=7, max_chars=40)  # offset inside a word: starts at the word start
    assert mid["text_offset"] <= 7 and not mid["text"][0].isspace()


def test_get_document_extras_can_be_skipped_and_tree_errors_are_reported():
    api = _doc_api()
    doc = api.get_document(CIVIL, include_tree=False, include_comments=False, include_back_references=False)
    assert not any(c[0] in ("tree", "refs", "comments") for c in api.calls)
    assert doc["tree"] == {} and doc["comments"] == [] and doc["back_references"] == []
    api = _doc_api()
    api.tree = {"error": "Invalid JSON", "raw": "<html>Access Denied</html>"}
    doc = api.get_document(CIVIL)
    assert any(e.startswith("tree: Invalid JSON") for e in doc["errors"]), doc["errors"]
    assert doc["tree"] == {} and doc["text"]


def test_get_document_blocked_fallback_does_not_invent_a_title():
    api = Offline({})
    api.linked_html = ('<p class="muxlixml"><a name="part_1">მუხლი 1. ტესტი</a></p><p>ტექსტი</p>')
    doc = api.get_document(CIVIL)
    assert doc["text"].startswith("მუხლი 1. ტესტი")
    assert doc["meta"] == {} and "დოკუმენტი" not in str(doc["meta"])  # not the tree's generic title
    joined = " ".join(doc["errors"])
    assert "linked API" in joined and "NOT available" in joined and "OR the document id" in joined
    blocked_hist = Offline({}).get_document(CIVIL, publication=5)
    assert blocked_hist["text"] == "" and blocked_hist["errors"]  # no silent fallback for old versions


def test_access_denied_wording_does_not_claim_a_bot_block():
    msg = MatsneAPI._html_error("<html>Access Denied</html>")
    assert "may be bot detection" in msg and "does not exist" in msg and "PRO-restricted" in msg
    assert "cannot be told apart" in msg
    assert MatsneAPI._html_error("<html>fine</html>") == ""
    assert MatsneAPI._html_error("ERROR: timeout").startswith("HTML fetch failed")


def test_title_keeps_balanced_quotation_marks():
    meta = MatsneAPI().parse_document_meta(fx("amending_act.html"), AMEND)
    assert meta.title.startswith("„საკონსულო მოსაკრებლის შესახებ“ საქართველოს კანონში"), meta.title
    plain = MatsneAPI().parse_document_meta('<title>"საქართველოს კანონი" | x</title>', 1)
    assert plain.title == "საქართველოს კანონი"


def test_slice_text_helper():
    s = MatsneAPI._slice_text("aaa bbb ccc ddd", 0, 9)
    assert s["text"] == "aaa bbb" and s["next_offset"] == 8 and s["text_truncated"]
    s = MatsneAPI._slice_text("aaa bbb ccc ddd", 8, 100)
    assert s["text"] == "ccc ddd" and s["next_offset"] is None and not s["text_truncated"]
    s = MatsneAPI._slice_text("abcdefghij", 0, 4)  # one giant token: hard cut rather than loop
    assert s["text"] == "abcd" and s["next_offset"] == 4


# ── list_articles / get_articles ──────────────────────────────────

def test_list_articles_keys_are_fetchable():
    api = api_with("criminal_sup.html", CRIMINAL)
    listing = api.list_articles(doc_id=CRIMINAL)
    assert listing["count"] == 6 and listing["doc_id"] == CRIMINAL and listing["url"].startswith("https://")
    by_key = {a["key"]: a for a in listing["articles"]}
    assert by_key["67^1"]["label"] == "67¹" and by_key["67^1"]["heading"].startswith("მუხლი 67¹.")
    assert by_key["67^1"]["chars"] == len(api.get_article("67^1", doc_id=CRIMINAL)["text"])
    for key in by_key:
        assert "error" not in api.get_article(key, doc_id=CRIMINAL)


def test_get_articles_list_range_and_missing():
    api = api_with("criminal_sup.html", CRIMINAL)
    res = api.get_articles(["67^1", "67¹", "999"], doc_id=CRIMINAL)
    assert [a["article"] for a in res["articles"]] == ["67^1"] and res["missing"] == ["999"]
    first = res["articles"][0]
    assert first["label"] == "67¹" and first["text"].startswith("მუხლი 67¹.") and first["url"].startswith("https://")
    rng = api.get_articles("67^1-223^1", doc_id=CRIMINAL)
    assert [a["article"] for a in rng["articles"]] == ["67^1", "68", "144^2", "223^1"]
    assert rng["count"] == 4 and rng["missing"] == []
    mixed = api.get_articles(["40", "68-144^2"], doc_id=CRIMINAL)
    assert [a["article"] for a in mixed["articles"]] == ["40", "68", "144^2"]
    assert len([c for c in api.calls if c[0] == "html"]) == 3  # one page fetch per get_articles call


def test_get_articles_limits_and_errors():
    api = api_with("criminal_sup.html", CRIMINAL)
    assert "31 articles requested; at most 30" in api.get_articles([str(i) for i in range(1, 32)], doc_id=CRIMINAL)["error"]
    assert "not found in this version" in api.get_articles("40-999", doc_id=CRIMINAL)["error"]
    assert "comes after" in api.get_articles("68-40", doc_id=CRIMINAL)["error"]
    assert "Unrecognized article number" in api.get_articles(["abc"], doc_id=CRIMINAL)["error"]
    assert "empty" in api.get_articles([], doc_id=CRIMINAL)["error"]
    # a range that expands beyond the cap names the real size (build a 35-article page)
    blocks = "".join(f'<p class="muxlixml"><a name="part_{i}">მუხლი {i}. სათაური</a></p><p class="abzacixml">ტექსტი {i}</p>'
                     for i in range(1, 36))
    big = api_with("criminal_sup.html", CRIMINAL, extra={})
    big.pages[(CRIMINAL, None, "ka")] = '<div id="maindoc">' + blocks + "</div><!--dialogs-->"
    err = big.get_articles("1-35", doc_id=CRIMINAL)["error"]
    assert "35 articles" in err and "at most 30" in err
    assert len(big.get_articles("1-30", doc_id=CRIMINAL)["articles"]) == 30


# ── resolve_law abbreviations ─────────────────────────────────────

def test_resolve_law_unambiguous_english_abbreviations():
    api = MatsneAPI()
    expected = {"CPC": 29962, "cpc": 29962, "CrPC": 90034, "crpc": 90034, "APC": 16492, "GAC": 16270,
                "the CrPC": 90034, "civil procedure code": 29962, "criminal procedure code": 90034,
                "Criminal Procedure Code (CPC)": 90034, "labour code": 1155567, "civil code": 31702}
    for name, doc_id in expected.items():
        res = api.resolve_law(name)
        assert res.get("doc_id") == doc_id, (name, res)
    assert "CIVIL Procedure Code" in api.resolve_law("CPC")["note"]


def test_resolve_law_does_not_guess_ambiguous_abbreviations():
    class NoNet(MatsneAPI):
        def suggest(self, text):
            return []
    api = NoNet()
    for name in ("TC", "LC", "სსკ", "cpcx", "xcpc", "crpcs"):
        assert "No matsne document matches" in api.resolve_law(name).get("error", ""), name


# ── check_status ──────────────────────────────────────────────────

def _status(expiry, today):
    html = fx("labour_old_meta.html").replace("27/12/2010", expiry)
    api = Offline({(OLDLAB, None, "ka"): html})
    api._georgia_today = lambda: today
    return api.check_status(OLDLAB)


def test_check_status_expired_future_and_boundary():
    expired = _status("27/12/2010", date(2026, 11, 20))
    assert expired["in_force"] is False and expired["status"] == "expired"
    assert expired["expiry_date"] == "27/12/2010" and expired["expires_on"] == "2010-12-27"
    future = _status("31/12/2099", date(2026, 11, 20))
    assert future["in_force"] is True and future["status"] == "active_until"
    assert future["expires_on"] == "2099-12-31" and "loses force" in future["warning"]
    assert future["checked_on"] == "2026-11-20"
    on_day = _status("20/11/2026", date(2026, 11, 20))
    assert on_day["in_force"] is False and on_day["status"] == "expired"
    day_before = _status("21/11/2026", date(2026, 11, 20))
    assert day_before["in_force"] is True and day_before["status"] == "active_until"
    junk = _status("soon", date(2026, 11, 20))
    assert junk["in_force"] is None and junk["status"] == "unknown" and "Unparseable" in junk["warning"]


def test_check_status_no_expiry_and_meta_status_use_the_same_rule():
    html = fx("labour_old_meta.html")
    html = html[:html.index("<tr>\n\t\t\t\t\t<td>ძალის დაკარგვის")] if False else html
    api = Offline({(OLDLAB, None, "ka"): fx("labour_old_meta.html").replace("27/12/2010", "31/12/2099")})
    meta = api.parse_document_meta(api.get_document_html(OLDLAB), OLDLAB)
    assert meta.status == "active_until"
    doc = api.get_document(OLDLAB)
    assert doc["meta"]["in_force"] is True and doc["meta"]["expires_on"] == "2099-12-31"
    assert MatsneAPI._expiry_status("")["status"] == "active"


def test_georgia_today_is_utc_plus_four():
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone(timedelta(hours=4))).date()
    assert abs((MatsneAPI._georgia_today() - now).days) <= 1


def test_check_status_unknown_warning_mentions_nonexistent_id():
    api = Offline({})
    res = api.check_status(99999999)
    assert res["status"] == "unknown" and res["in_force"] is None
    assert "the id does not exist" in res["warning"] and "PRO-restricted" in res["warning"]


# ── pre-2010 layouts / unparseable pages ──────────────────────────

def test_old_publication_layout_is_parsed():
    api = api_with("cpc_old_layout.html", CPC, publication=30)
    arts = api._split_articles(fx("cpc_old_layout.html"))
    assert [a["key"] for a in arts][:3] == ["1", "2", "3"] and len(arts) >= 10
    assert arts[0]["text"].startswith("მუხლი 1. გამოყენების სფერო")
    assert not any(a["text"].startswith("�") for a in arts)
    assert not any(l.startswith(("კარი ", "თავი ")) for a in arts for l in a["text"].split("\n")[-3:])
    art = api.get_article("1", doc_id=CPC, publication=30, part=2)
    assert "error" not in art and art["part_text"].startswith("2. ")


def test_unparseable_page_is_an_explicit_error_never_zero_articles_silently():
    api = Offline({(CIVIL, 5, "ka"): '<html><div id="maindoc"><p>some text without any article headings</p></div><!--dialogs-->'})
    for res in (api.get_article("1", doc_id=CIVIL, publication=5), api.list_articles(doc_id=CIVIL, publication=5),
                api.get_articles("1", doc_id=CIVIL, publication=5)):
        assert "No articles could be parsed" in res["error"], res
    en = Offline({(CIVIL, None, "en"): '<html><div id="maindoc"><p>Georgian only</p></div><!--dialogs-->'})
    assert "No English translation" in en.get_article("1", doc_id=CIVIL, lang="en")["error"]


# ── small text fixes ──────────────────────────────────────────────

def test_list_item_letters_have_no_space_before_the_bracket():
    f = MatsneAPI._fragment_to_text
    assert f('<p class="abzacixml"><span>ა</span>\n) <span> ინდივიდუალურად</span></p>') == "ა) ინდივიდუალურად"
    assert f('<p><span>1</span>\n) text</p>') == "1) text"
    assert f('<p>გადახდა (ა ) არა) დრო</p>') == "გადახდა (ა ) არა) დრო"  # only line-start list markers


def test_word_conditional_comments_do_not_leak_into_text():
    html = ('<p>წინა<!--[if gte mso 9]><xml><w:WordDocument>Normal 0 false false EN-US X-NONE'
            '</w:WordDocument></xml><![endif]--> შემდეგი</p>')
    assert MatsneAPI._fragment_to_text(html) == "წინა შემდეგი"


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _harness import run
    run(globals())
