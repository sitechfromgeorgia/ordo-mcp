"""
Unofficial "current wording of one article" for acts whose consolidated text matsne sells.

matsne.gov.ge serves the consolidated versions of LAWS to everybody, but for SUBORDINATE acts
(orders, resolutions) a visitor without a subscription only gets the ORIGINAL text.  The amending
acts themselves are free.  This module turns their natural-language instructions

    "მე-14 მუხლის პირველ პუნქტს დაემატოს შემდეგი შინაარსის „გ“ ქვეპუნქტი: „გ) …“."
    "50-ე მუხლის მე-2 პუნქტის „ჰ⁴“ ქვეპუნქტი ჩამოყალიბდეს შემდეგი რედაქციით: „ჰ⁴) …“."
    "51-ე მუხლის პირველი პუნქტის „დ“ ქვეპუნქტი ამოღებულ იქნეს."
    "… სიტყვები „A“ შეიცვალოს სიტყვებით „B“."

into structured instructions and applies the ones that can be applied UNAMBIGUOUSLY to one
article.  Everything else is kept verbatim with a reason - never dropped, never guessed.

Pure text processing (stdlib only, no HTTP): `matsne_api.MatsneAPI.reconstruct_article` fetches the
pages and calls `parse_amending_act` / `reconstruct`.  The patterns were catalogued from the 31
amending acts of Government Resolution №257 (doc 4578118), a sample of 34 of the 402 amending acts
of MoF Order №996 (doc 1167887) and 70 amending laws of four codes (see SKILL.md "Unofficial
article reconstruction").
"""

from __future__ import annotations

import gzip
import json
import os
import re
import time
from typing import Optional

PARSER_VERSION = 1
SUP = "⁰¹²³⁴⁵⁶⁷⁸⁹"
_SUPC = f"[{SUP}]"
_SUP_TO = str.maketrans(SUP, "0123456789")
_TO_SUP = str.maketrans("0123456789", SUP)
_INVIS = re.compile("[­​-‏⁠﻿]")
# Georgian alphabet order (for placing an added sub-point between its neighbours)
_ALPHABET = "აბგდევზთიკლმნოპჟრსტუფქღყშჩცძწჭხჯჰ"

OPEN_Q = ("„", ",,")
CLOSE_Q = "“”"

# an ordinal reference to an article / part: პირველი, მე-14, 50-ე, 33¹, 67², 3⁵
_WORD_ORD = {"მეორე": 2, "მესამე": 3, "მეოთხე": 4, "მეხუთე": 5, "მეექვსე": 6, "მეშვიდე": 7, "მერვე": 8,
             "მეცხრე": 9, "მეათე": 10, "მეთერთმეტე": 11, "მეთორმეტე": 12, "მეცამეტე": 13, "მეთოთხმეტე": 14,
             "მეთხუთმეტე": 15, "მეთექვსმეტე": 16, "მეჩვიდმეტე": 17, "მეთვრამეტე": 18, "მეცხრამეტე": 19, "მეოცე": 20}
_ORD = (rf"(?:პირველ(?:ი|ს)?|(?:{'|'.join(_WORD_ORD)})(?![ა-ჰ])|მე-\d+{_SUPC}*|\d+{_SUPC}*-ე|\d+{_SUPC}*)")
_ORD_LIST = rf"{_ORD}(?:\s*(?:და|,|ან|[-–−]|ჩათვლით)\s*{_ORD})*"
_ART_RE = re.compile(rf"(?<![\w-])({_ORD_LIST})\s*მ\s?უ\s?ხ\s?ლ\w*")
# "მუხლი 75⁷ ამოღებულ იქნეს" (the number after the word; not a "მუხლი 75⁷." heading)
_ART_RE2 = re.compile(rf"მუხლ(?:ი|ის)\s+(\d+{_SUPC}*)(?![\d{SUP}])(?!\s*\.)")
_PAR_RE = re.compile(rf"(?<![\w-])({_ORD_LIST})\s*(?:პუნქტ|ნაწილ)\w*")
_QLABEL = r"(?:„|,,|\")\s*([^“”\"„]{1,15}?)\s*[“”\"]"
_SUB_Q_RE = re.compile(rf"((?:{_QLABEL}(?:-?(?:ის|ს))?\s*(?:და|,|[-–−])?\s*)+)\s*ქვეპუ\w*")
_SUB_BARE_RE = re.compile(rf"(?<![\w„“])([ა-ჰ]{_SUPC}*(?:\.[ა-ჰ]{_SUPC}*)*)\s*ქვეპუ\w*")
_CHAPTER_RE = re.compile(rf"(?:(?:თავ|კარ)(?:ი|ის|ს|ში)\s+([IVXLC]+{_SUPC}*)|(?<![\w])([IVXLC]+{_SUPC}*)\s*(?:თავ|კარ)\w*)")
_LABEL_TOKEN = re.compile(r"[ა-ჰ](?:[⁰¹²³⁴⁵⁶⁷⁸⁹]*)(?:\.[ა-ჰ][⁰¹²³⁴⁵⁶⁷⁸⁹]*)*")

# operations (on whitespace-normalised text)
_OP_REPLACE = re.compile(r"ჩამოყალიბდ\w*\s+(შე\w*|თანდართულ\w*)\s+რედაქცი\w*")  # "შედეგი" typo seen
_OP_ADD = re.compile(r"დაემატ\w*")
_OP_DELETE = re.compile(r"ამოღებულ\w*\s+იქნ\w*|ამოირიცხ\w*|ძალადაკარგულად\s+(?:ჩაითვალ|იქნეს\s+ცნობილ|გამოცხადდ|ცხადდებ)\w*")
_QW = r"(?:„|,,)(.*?)[“”](?=\s|$|[,.;:)\-–−]|-?(?:ით|ის|ს)\b)"
_WORDS_REPLACE = re.compile(rf"{_QW}\s*(?:-?ით|-?ის)?\s*[-–−]?\s*შეიცვალ\w*\s+(?:\w+\s+){{0,2}}?{_QW}")
_WORDS_REPLACE_ALT = re.compile(rf"{_QW}\s*(?:\w+\s+){{0,2}}?{_QW}\s*(?:-?ით)?\s*შეიცვალ\w*")
_WORDS_DELETE = re.compile(rf"{_QW}\s*ამოღებულ\w*\s+იქნ\w*")
_WORDS_ADD = re.compile(rf"{_QW}\s*(?:-?ის)?\s*შემდეგ\s+დაემატ\w*\s+(?:\w+\s+){{0,2}}?{_QW}")
_WORDS_HINT = re.compile(r"სიტყვ|ციფრ|რიცხვ|ნიშნ")
_ANY_OP = re.compile(rf"{_OP_REPLACE.pattern}|{_OP_ADD.pattern}|{_OP_DELETE.pattern}|შეიცვალ\w*")

_AMEND_ART_HEAD = re.compile(rf"^მუხლი\s+(\d+){_SUPC}*\s*\.?(?:\s+(.*))?$")
_LIST_LABEL = re.compile(rf"^(?:(\d+{_SUPC}*) ?\.(?!\d)|([ა-ჰ]{_SUPC}*(?:\.[ა-ჰ]{_SUPC}*)*)\))\s*(.*)$")
_ACT_WORD = re.compile(r"(?:ბრძანებ|დადგენილებ|განკარგულებ|კოდექს|კანონ|ინსტრუქცი|დებულებ|რეგლამენტ|წეს(?=ის|ში|ს\b|ი\b))\w*")
_AMEND_MARK = re.compile(r"შეტანილ\w*\s+იქნ\w*\s+(?:შემდეგი\s+)?ცვლილებ\w*(?:\s+და)?|შევიდ\w*\s+(?:შემდეგი\s+)?ცვლილებ\w*(?:\s+და)?")
_FORCE_RE = re.compile(r"ამოქმედდ|ძალაში\s+შე(?:ვიდ|დის)")

# article text structure
_P_LINE = re.compile(rf"^(\d+)({_SUPC}*) ?\.\s")
_S_LINE = re.compile(rf"^([ა-ჰ]{_SUPC}*(?:\.[ა-ჰ]{_SUPC}*)*)\)\s?")
_NOTE_LINE = re.compile(r"^შენიშვნ")
# "მაგალითი 3. …", "მაგალითი №1", "მაგალითი:" - an example printed inside an article (not "მაგალითის …")
_EX_LINE = re.compile(rf"^მაგალითი\s*(?:№\s*)?(\d+\s*{_SUPC}*)?\s*[.:]?(?=\s|$)")
_TRAILING_HEAD = re.compile(r"^(?:თავი|კარი|წიგნი|განყოფილება|ქვეგანყოფილება)\s+[IVXLC\d]+|^ნაწილი\s+[IVXLC]+"
                            r"|^დანართი\s*:?\s*(?:[№N]|[IVXLC]+\b|\d|$)"   # an annex (form) printed after the article
                            r"|^[№N]\s*[IVXLC]+[^\s]*\s+დანართი"
                            r"|^\[\s*მუხლი\s+\d")                    # a not-yet-in-force article block
_REPEALED = re.compile(r"\(ამოღებულია[^)]*\)")

UNOFFICIAL_WARNING = (
    "UNOFFICIAL RECONSTRUCTION from free sources (the act's original text + the amending acts' own "
    "text), made by a program, not by matsne.gov.ge. It is not the official consolidated version and "
    "can be wrong or incomplete: check `confidence` and every instruction's `status`. Entry-into-force "
    "and transitional clauses of the amending acts are QUOTED (`entry_into_force`, "
    "`other_provisions`) but NOT evaluated - an amendment that is not yet in force (or no longer "
    "applies) is still applied in `reconstructed_text`. The official consolidated version on "
    "matsne.gov.ge (paid for this act) prevails. Say all this to the user when you quote the text, "
    "and never present it as the official wording.")


def norm(text: str) -> str:
    """Invisible characters (soft hyphen, zero-width) removed, NBSP -> space, spaces collapsed per line."""
    text = _INVIS.sub("", text or "").replace("\xa0", " ")
    return "\n".join(re.sub(r"[ \t]+", " ", l).strip() for l in text.split("\n"))


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", norm(text)).strip()


def ord_key(token: str) -> Optional[str]:
    """'პირველი' -> '1', 'მე-14' -> '14', '50-ე' -> '50', '33¹' -> '33^1' (matsne article / part keys)."""
    t = token.strip()
    if t.startswith("პირველ"):
        return "1"
    if t in _WORD_ORD:
        return str(_WORD_ORD[t])
    m = re.fullmatch(rf"(?:მე-)?(\d+)({_SUPC}*)(?:-ე)?", t)
    if not m:
        return None
    return m.group(1) + ("^" + m.group(2).translate(_SUP_TO) if m.group(2) else "")


def key_label(key: str) -> str:
    num, _, sup = (key or "").partition("^")
    return num + sup.translate(_TO_SUP)


def _key_sort(key: str) -> tuple:
    num, _, sup = key.partition("^")
    return (int(num) if num.isdigit() else 0, int(sup) if sup.isdigit() else 0)


def _ord_list(text: str) -> list:
    """'მე-4 და მე-5' -> ['4','5']; 'მე-15 – მე-16' / 'პირველი-მე-4' -> range markers kept as ('range', a, b)."""
    toks = re.findall(rf"{_ORD}|და|,|ან|[-–−]|ჩათვლით", text)
    out, pending_range = [], False
    for t in toks:
        if t in ("და", ",", "ან", "ჩათვლით"):
            continue
        if t in "-–−":
            pending_range = True
            continue
        k = ord_key(t)
        if not k:
            continue
        if pending_range and out:
            out[-1] = ("range", out[-1] if isinstance(out[-1], str) else out[-1][2], k)
            pending_range = False
        else:
            out.append(k)
    return out


def _expand_keys(items: list) -> list:
    """Expand numeric ranges of plain keys ('15'-'16' -> 15, 16); superscript ranges stay as given ends."""
    out = []
    for it in items:
        if isinstance(it, tuple):
            a, b = it[1], it[2]
            an, _, asup = a.partition("^")
            bn, _, bsup = b.partition("^")
            if a.isdigit() and b.isdigit() and 0 < int(b) - int(a) <= 50:
                out.extend(str(i) for i in range(int(a), int(b) + 1))
            elif an == bn and bsup.isdigit() and (asup.isdigit() or asup == "") and \
                    0 < int(bsup) - int(asup or 0) <= 50:
                # "79¹-79³" -> 79¹, 79², 79³; "3-3²" -> 3, 3¹, 3²
                out.extend(f"{an}^{i}" if i else an for i in range(int(asup or 0), int(bsup) + 1))
            else:
                out.append(it)
        else:
            out.append(it)
    return out


def sub_sort_key(label: str) -> tuple:
    out = []
    for part in label.split("."):
        letter = part[:1]
        sup = part[1:].translate(_SUP_TO)
        out.append((_ALPHABET.find(letter), int(sup) if sup.isdigit() else 0))
    return tuple(out)


def _sub_labels(group: str) -> list:
    """Quoted sub-point labels of a '„ბ“ და „გ“' / '„ბ - დ“' / '„კ“ − „მ“' group -> labels / ('range', a, b)."""
    labels = []
    quoted = re.findall(_QLABEL, group)
    between = re.findall(rf"[“”\"]\s*(?:-?(?:ის|ს))?\s*([-–−]|და|,)?\s*(?=„|,,|\")", group)
    for i, q in enumerate(quoted):
        q = q.strip()
        rng = re.fullmatch(r"(\S+)\s*[-–−]\s*(\S+)", q)
        if rng:
            labels.append(("range", rng.group(1), rng.group(2)))
            continue
        if i > 0 and i - 1 < len(between) and between[i - 1] and between[i - 1] in "-–−" and labels \
                and isinstance(labels[-1], str):
            labels[-1] = ("range", labels[-1], q)
        else:
            labels.append(q)
    return labels


def _components(phrase: str) -> dict:
    """Unit references in a target phrase: articles, parts, sub-points, chapter, special units."""
    p = p_full = _flat(phrase)
    # quoted titles and parenthesised explanations name other things ("დანართი 4 („ინფორმაცია … ნაწილით …“)")
    p = re.sub(r"(?:„|,,)[^“”„]{16,}[“”]", " ", p)
    p = re.sub(r"\([^()]{12,}\)", " ", p)
    out: dict = {}
    m = list(_ART_RE.finditer(p)) or list(_ART_RE2.finditer(p))
    if m:
        out["articles"] = _expand_keys(_ord_list(m[-1].group(1)))
    # parts: only after the last article reference (else 'მე-20 მუხლის მე-4 პუნქტის შესაბამისად' leaks)
    tail = p[m[-1].end():] if m else p
    pm = list(_PAR_RE.finditer(tail))
    if pm:
        out["parts"] = _expand_keys(_ord_list(pm[0].group(1)))
        if len(pm) > 1:
            out["parts_after"] = _expand_keys(_ord_list(pm[-1].group(1)))
    subs = []
    for sm in _SUB_Q_RE.finditer(tail):
        subs.append(_sub_labels(sm.group(1)))
    if not subs:
        for sm in _SUB_BARE_RE.finditer(tail):
            subs.append([sm.group(1)])
    if subs:
        out["subs"] = subs[0]
        if len(subs) > 1:
            out["subs_after"] = subs[-1]
    exs = []
    for em in re.finditer(rf"({_ORD_LIST})\s*მაგალით", p):
        exs += [k for k in _expand_keys(_ord_list(em.group(1))) if isinstance(k, str)]
    for em in re.finditer(rf"მაგალით(?:ი|ის)\s*(?:№\s*)?(\d+{_SUPC}*)", p):
        k = ord_key(em.group(1))
        if k:
            exs.append(k)
    if exs:
        out["examples"] = exs
    ch = _CHAPTER_RE.search(p)
    if ch and not out.get("articles"):
        out["chapter"] = ("კარი " if "კარ" in ch.group(0) else "თავი ") + (ch.group(1) or ch.group(2))
    for word, unit in (("სათაურ", "title"), ("შენიშვნ", "note"), ("დანართ", "annex"), ("მაგალით", "example"),
                       ("ცხრილ", "table"), ("განაყოფ", "annex"), ("პრეამბულ", "preamble"),
                       ("ზოგადი დებულებ", "preamble")):
        if word in (p_full if unit in ("preamble", "annex") else p):
            out.setdefault("special", [])
            if unit not in out["special"]:
                out["special"].append(unit)
    return out


def _quote_balance(line: str) -> int:
    opens = line.count("„") + line.count(",,")
    closes = sum(line.count(c) for c in CLOSE_Q)
    return opens - closes


def _strip_quotes(block: str) -> str:
    """„…“. / „…“; -> inner text (the instruction's own closing quote + terminator removed)."""
    t = block.strip()
    for o in OPEN_Q:
        if t.startswith(o):
            t = t[len(o):]
            break
    t = re.sub(r"[“”]\s*[.;,]?\s*$", "", t)
    return t.strip()


def _split_new_articles(text: str, announced: tuple = ()) -> list:
    """New text of an added / replaced chapter -> [(article key, article text)].

    announced: the article keys the instruction names ("80¹ და 80² მუხლები"); a line "80². …" for one of
    them is its heading even without the word "მუხლი" (seen in MoF Order №209 of 2012)."""
    out, cur = [], None
    for line in text.split("\n"):
        m = re.match(rf"^„?მუხლი\s+(\d+)({_SUPC}*)\s*\.", line)
        if not m and announced:
            m2 = re.match(rf"^„?(\d+)({_SUPC}+)\s*\.\s", line)
            k2 = m2.group(1) + "^" + m2.group(2).translate(_SUP_TO) if m2 else ""
            if m2 and k2 in announced and all(k != k2 for k, _ in out):
                m = m2
                line = "მუხლი " + line.lstrip("„")
        if m:
            cur = [m.group(1) + ("^" + m.group(2).translate(_SUP_TO) if m.group(2) else ""), [line.lstrip("„")]]
            out.append(cur)
        elif cur:
            cur[1].append(line)
    return [(k, "\n".join(lines)) for k, lines in out]


class _Act:
    """One amending act being parsed."""

    def __init__(self, meta: dict, target: dict):
        self.meta = meta
        self.target = target
        self.instructions: list = []
        self.entry_into_force: list = []
        self.other_provisions: list = []


def _cited_number(ref: str) -> str:
    """The last '№N' of an act citation, parentheses (publication references) removed."""
    ref_np = ref
    while True:
        nxt = re.sub(r"\([^()]*\)", " ", ref_np)
        if nxt == ref_np:
            break
        ref_np = nxt
    nums = re.findall(r"[№N]\s*(\d+)", ref_np)
    return nums[-1] if nums else ""


def _is_target(ref: str, target: dict) -> Optional[bool]:
    """Does the act citation in an amending article's intro name the target act? None = cannot tell."""
    if re.search(r"(?:„|,,)[^“”]*(?:ცვლილებ|დამატებ)[^“”]*[“”]", ref):
        return False  # "„… ცვლილების შეტანის შესახებ“ … კანონში": an amending act is being amended
    ref_np = ref
    while True:
        nxt = re.sub(r"\([^()]*\)", " ", ref_np)
        if nxt == ref_np:
            break
        ref_np = nxt
    nums = re.findall(r"[№N]\s*(\d+)", ref_np)
    want = re.match(r"\s*(\d+)", target.get("number") or "")
    if nums and want:
        return nums[-1] == want.group(1)
    words = [w[:5] for w in re.findall(r"[ა-ჰ]{5,}", (target.get("title") or "").replace("„", " "))][:8]
    if words:
        hits = sum(1 for w in words if w in ref_np)
        if hits / len(words) >= 0.5:
            return True
    if _ACT_WORD.search(ref_np):
        return False if nums else None
    return None


def _cut_intro(line: str) -> tuple:
    """(act citation part, target phrase part) of an amending article's first line."""
    op = _ANY_OP.search(line)
    pre_end = op.start() if op else len(line)
    pre = line[:pre_end]
    marks = list(_AMEND_MARK.finditer(pre))
    limit = marks[-1].start() if marks else len(pre)
    cut = 0
    for rx in (r"\)", _ACT_WORD.pattern):
        for m in re.finditer(rx, pre[:limit]):
            cut = max(cut, m.end())
    if not marks:
        return line[:cut], line[cut:]
    # "… ინსტრუქციის 39² მუხლში შეტანილ იქნეს შემდეგი ცვლილებები:" (target before the formula) and
    # "… შეტანილ იქნეს ცვლილება და დანართი №II-06-ის („…“) …" (target after it): keep both sides
    mark = marks[-1]
    return line[:cut], line[cut:mark.start()] + " " + line[mark.end():]


def parse_amending_act(text: str, meta: dict, target: dict) -> dict:
    """Instructions of one amending act (plain text of its body) addressed to `target`.

    meta: {amending_doc_id, number, date, url, publication, title}
    target: {doc_id, number, title}
    Returns {"meta", "instructions": [...], "entry_into_force": [...], "other_provisions": [...],
             "not_an_amendment"?: True}.
    """
    act = _Act(meta, target)
    # "1.73¹ მუხლის:" - a list label glued to the article number
    lines = [re.sub(rf"^(\d+)\.(?=\d+{_SUPC}*\s*(?:-ე\s*)?მუხლ)", r"\1. ", l) for l in norm(text).split("\n") if l]
    # quote-aware split into the amending act's own articles
    articles, cur, bal, prev_closed = [], None, 0, False
    for line in lines:
        m = _AMEND_ART_HEAD.match(line)
        if m and cur is not None and cur.get("no", "").isdigit() and (
                int(m.group(1)) != int(cur["no"]) + 1 or re.match(rf"^მუხლი\s+\d+\s*{_SUPC}", line)):
            m = None  # the amending act's own articles run 1, 2, 3 …; "მუხლი 56²." is quoted new text
        if m and bal > 0:
            # inside an (apparently) open quotation: only the amending act's NEXT article, right after a
            # line that closes a quotation, is a heading (an inner mark is often left unclosed)
            nxt = cur is not None and cur.get("no", "").isdigit() and int(m.group(1)) == int(cur["no"]) + 1
            own = nxt and re.search(r"(?:ეს|ამ)\s+(?:ბრძანებ|დადგენილებ|კანონ|განკარგულებ)|ამოქმედ", line)
            if not ((prev_closed and (_BARE_HEAD.match(line) or nxt)) or own or (nxt and _BARE_HEAD.match(line))):
                m = None
        if m:
            cur = {"no": m.group(1), "lines": []}
            articles.append(cur)
            if m.group(2):
                cur["lines"].append(m.group(2))
        elif cur is not None:
            cur["lines"].append(line)
        else:
            articles.append({"no": "", "lines": [line], "preamble": True}) if not articles else \
                articles[-1]["lines"].append(line)
            cur = None if articles[-1].get("preamble") else cur
        bal = max(0, bal + _quote_balance(line)) if cur is not None else 0
        prev_closed = bool(_CLOSED_LINE.search(line))
    body_articles = [a for a in articles if not a.get("preamble")]
    if not body_articles:  # an act without 'მუხლი N' structure: everything after the preamble
        body_articles = [{"no": "", "lines": lines}]
    title = meta.get("title") or ""
    if not re.search(r"ცვლილებ|დამატებ|ძალადაკარგ", title + " " + " ".join(lines[:3])):
        act.instructions.append({
            "op": "unparsed", "unit": "act", "articles": [],
            "reason": "this act is not an amending instrument (e.g. a Constitutional Court judgment or a "
                      "new act replacing provisions): read it - its effect is not reconstructed",
            "instruction": "\n".join(lines[:6])[:600], "mentions": _mentions("\n".join(lines))})
        return _finish(act, not_an_amendment=True)
    for art in body_articles:
        _parse_article(act, art["lines"], art.get("no", ""))
    return _finish(act)


def _mentions(text: str) -> list:
    """Article keys mentioned as 'N მუხლ…' anywhere in a text (for unparsed relevance)."""
    keys = set()
    for m in _ART_RE.finditer(_flat(text)):
        for k in _expand_keys(_ord_list(m.group(1))):
            if isinstance(k, str):
                keys.add(k)
    return sorted(keys, key=_key_sort)


def _finish(act: _Act, **extra) -> dict:
    for i, ins in enumerate(act.instructions):
        ins["seq"] = i + 1
    return {"meta": act.meta, "instructions": act.instructions, "entry_into_force": act.entry_into_force,
            "other_provisions": act.other_provisions, **extra}


def _parse_article(act: _Act, lines: list, art_no: str = "") -> None:
    if not lines:
        return
    joined = "\n".join(lines)
    has_op = any(_ANY_OP.search(_flat(l)) for i, l in enumerate(lines) if i == 0 or not l.startswith(OPEN_Q))
    if not has_op or (_FORCE_RE.search(joined) and not _OP_REPLACE.search(joined) and not _OP_ADD.search(joined)
                      and not _OP_DELETE.search(joined) and "შეიცვალ" not in joined):
        if _FORCE_RE.search(joined):
            act.entry_into_force.append(joined[:1500])
        else:
            act.other_provisions.append(joined[:1500])
        return
    ref, phrase = _cut_intro(lines[0])
    is_target = _is_target(ref, act.target) if ref else None
    other_act = is_target is False
    cited = _cited_number(ref) if other_act else ""
    item = None
    start = len(act.instructions)
    ctx: list = [(-1, _components(phrase) if not _ANY_OP.search(_flat(phrase)) else {})]
    pending = None
    i = 0
    first = True
    while i < len(lines):
        line = lines[i]
        if pending is not None and pending.get("_expects_text") and line.startswith('"'):
            lines = lines[:i] + ["„" + line[1:]] + lines[i + 1:]   # an ASCII quote opens the new text
            line = lines[i]
        if pending is not None and pending.get("_expects_text") and not line.startswith(OPEN_Q) \
                and _unquoted_start(pending, line):
            # the new text was printed WITHOUT its opening quotation mark ("3. ამ მუხლის …“.")
            j = i
            while j < len(lines) and j < i + 80 and not re.search(r"[“”]\s*[.;]\s*$", lines[j]):
                if j > i and _next_instruction(lines[j], verbs_only=True):
                    break
                j += 1
            if j < len(lines) and j < i + 80 and re.search(r"[“”]\s*[.;]\s*$", lines[j]):
                lines = lines[:i] + ["„" + lines[i]] + lines[i + 1:]
                line = lines[i]
                pending["quote_repaired"] = True
        if line.startswith(OPEN_Q) and pending is not None and pending.get("_expects_text"):
            block, bal = [line], _quote_balance(line)
            want_item = str(int(item) + 1) if item and item.isdigit() else None
            while i + 1 < len(lines):
                cur, nxt = lines[i], lines[i + 1]
                closed = bool(re.search(r"[“”]\s*[.;]?\s*$", cur))
                nxt_ins = _next_instruction(nxt)
                head = _TEXT_HEAD.match(nxt)
                more = head and (head.group(1) + ("^" + head.group(2).translate(_SUP_TO) if head.group(2) else "")) \
                    in (pending.get("articles") or [])
                if bal <= 0 and (closed or _next_instruction(nxt, verbs_only=True)) and not more:
                    break  # (an announced next article - "81¹ და 81² მუხლები" - continues the block)
                if bal > 0 and ((closed and nxt_ins) or (want_item and _next_instruction(nxt, verbs_only=True)
                                                        and _LIST_LABEL.match(nxt)
                                                        and _LIST_LABEL.match(nxt).group(1) == want_item)):
                    pending["quote_repaired"] = True  # an inner quotation mark is never closed in the source
                    bal = 0
                    break
                i += 1
                block.append(nxt)
                bal += _quote_balance(nxt)
            pending["new_text"] = _strip_quotes("\n".join(block))
            pending["instruction"] += "\n" + "\n".join(block)
            if bal > 0 and not re.search(r"[“”]\s*[.;]?\s*$", block[-1]) and i + 1 < len(lines):
                pending["quote_unbalanced"] = True  # no closing quotation mark at all
            elif bal > 0:
                pending["quote_repaired"] = True    # an inner mark is unclosed; the block itself is closed
            pending["_expects_text"] = False
            i += 1
            continue
        if first:
            text, level = phrase, 0
            first = False
        else:
            lm = _LIST_LABEL.match(line)
            if lm:
                level = 1 if lm.group(1) else 1 + lm.group(2).count(".") + 1
                text = lm.group(3)
                if level == 1:
                    item = lm.group(1).translate(_SUP_TO)
            else:
                level, text = 99, line
        flat = _flat(text)
        while len(ctx) > 1 and ctx[-1][0] >= level:
            ctx.pop()
        has_op = bool(_ANY_OP.search(flat))
        if (pending is not None and pending.get("_expects_text") and level != 99
                and level > pending["_level"] and not has_op):
            # "1. 33-ე მუხლის შემდეგ დაემატოს:" heads a list ("ბ) შემდეგი შინაარსის 33¹ და 33² მუხლები:")
            if pending in act.instructions:
                act.instructions.remove(pending)
            ctx.append((pending["_level"], {**_components(pending["_verb"][1]), "_verb": pending["_verb"]}))
            pending = None
        if not has_op:
            synth = _implied(flat, ctx, i + 1 < len(lines) and lines[i + 1].startswith(OPEN_Q))
            if synth:
                flat, has_op = synth, True
        if has_op:
            pending = _instruction(flat, line, ctx, other_act)
            om = _ANY_OP.search(flat)
            pending.update(amend_article=art_no, item=item if level != 0 else None, _level=level,
                           _verb=(pending.get("op"), flat[:om.start()] if om else ""))
            if cited:
                pending["other_act_number"] = cited
            act.instructions.append(pending)
        elif flat.endswith(":"):
            ctx.append((level, _components(flat)))
            pending = None
        elif re.search(r"მუხლ|პუნქტ|ნაწილ|ქვეპუ|დანართ", flat) and level != 99 \
                and re.search(r"[ა-ჰ]+(?:დეს|ოს|ეს|ნენ)\s*[.;:]?\s*$", flat):
            # it names a provision and ends in an (unknown) imperative verb: an instruction we cannot read
            # (lines of an attached form - "ბ) … შემთხვევაში;" - are not instructions)
            act.instructions.append({"op": "unparsed", "unit": None, "articles": [], "instruction": line,
                                     "reason": "no recognised operation", "mentions": _mentions(line),
                                     "other_act": other_act})
            pending = None
        i += 1
    for ins in act.instructions[start:]:
        for k in ("_expects_text", "_level", "_verb"):
            ins.pop(k, None)
        ins.setdefault("amend_article", art_no)
    # expand chapter additions / replacements into per-article instructions
    extra = []
    for ins in act.instructions[start:]:
        if ins.get("unit") == "chapter" and ins.get("op") in ("add", "replace") and ins.get("new_text"):
            for key, txt in _split_new_articles(ins["new_text"]):
                extra.append({**{k: v for k, v in ins.items() if k not in ("new_text",)},
                              "unit": "article", "articles": [key], "parts": [], "subs": [],
                              "new_text": txt, "derived_from_chapter": ins.get("chapter")})
    act.instructions.extend(extra)


def _implied(flat: str, ctx: list, quote_next: bool) -> str:
    """Instruction text with the verb a line leaves out: inherited from a heading line of the list
    ("… დაემატოს:" / "… ჩამოყალიბდეს შემდეგი რედაქციით:") or implied by "შემდეგი რედაქციით:" /
    "შემდეგი შინაარსის …:" right before a quoted text.  "" when nothing is implied."""
    verb = next((c[1]["_verb"] for c in reversed(ctx) if c[1].get("_verb")), None)
    unit = re.search(r"მუხლ|თავ|კარ|პუნქტ|ნაწილ|ქვეპუ|დანართ|შენიშვნ|მაგალით|სათაურ", flat)
    if verb and unit:
        op, before = verb
        if op in ("add", "add_attached"):
            return _flat(f"{before} დაემატოს {flat}")
        if op in ("replace", "replace_attached"):
            return _flat(re.sub(r"შემდეგი\s+რედაქციით", "", flat).rstrip(":;. ") + " ჩამოყალიბდეს შემდეგი რედაქციით:")
        if op == "delete":
            return _flat(flat.rstrip(":;. ") + " ამოღებულ იქნეს.")
    if quote_next and unit and flat.endswith(":"):
        if re.search(r"შემდეგი\s+რედაქციით", flat):
            return _flat(re.sub(r"შემდეგი\s+რედაქციით", "", flat).rstrip(": ") + " ჩამოყალიბდეს შემდეგი რედაქციით:")
        if re.search(r"შემდეგი\s+შინაარს", flat):
            return _flat("დაემატოს " + flat)
    return ""


def _unquoted_start(pending: dict, line: str) -> bool:
    """Does `line` start exactly the unit the pending instruction announced (its new text sans „)?"""
    unit = pending.get("unit")
    if unit == "paragraph" and pending.get("parts") and isinstance(pending["parts"][0], str):
        return line.startswith(key_label(pending["parts"][0]) + ".")
    if unit == "subparagraph" and pending.get("subs") and isinstance(pending["subs"][0], str):
        return line.startswith(pending["subs"][0] + ")")
    if unit == "article" and pending.get("articles"):
        return bool(re.match(rf"^მუხლი\s+{re.escape(key_label(pending['articles'][0]))}\s*\.", line))
    return False


def _merge(ctx: list, own: dict) -> dict:
    """Own components override; missing higher levels come from the context lines above."""
    merged: dict = {}
    for _, comp in ctx:
        if comp.get("articles"):
            merged = {"articles": comp["articles"]}
        for k in ("parts", "subs", "chapter", "special"):
            if comp.get(k):
                if k == "parts":
                    merged.pop("subs", None)
                merged[k] = comp[k]
    if own.get("articles"):
        merged = {}
    if own.get("parts"):
        merged.pop("parts", None)
        merged.pop("subs", None)
    if own.get("subs"):
        merged.pop("subs", None)
    if own.get("special"):
        merged.pop("special", None)
    merged.update({k: v for k, v in own.items() if v})
    return merged


def _instruction(flat: str, raw_line: str, ctx: list, other_act: bool) -> dict:
    ins: dict = {"instruction": raw_line, "other_act": other_act}
    words = None
    if _WORDS_HINT.search(flat) or re.search(r"[“”]\s*(?:-?ით)?\s*შეიცვალ", flat):
        for rx, op in ((_WORDS_ADD, "add_words"), (_WORDS_REPLACE, "replace_words"),
                       (_WORDS_REPLACE_ALT, "replace_words"), (_WORDS_DELETE, "delete_words")):
            m = rx.search(flat)
            if m:
                words = (op, m)
                break
    if words:
        op, m = words
        unit_phrase = flat[:m.start()]
        comp = _merge(ctx, _components(unit_phrase))
        ins.update(op=op, old_words=m.group(1), new_words=m.group(2) if op != "delete_words" else "")
        if len(re.findall(_QW, flat)) > (1 if op == "delete_words" else 2):
            ins["multiple_word_groups"] = True
    else:
        rm, am, dm = _OP_REPLACE.search(flat), _OP_ADD.search(flat), _OP_DELETE.search(flat)
        found = [(x.start(), name, x) for name, x in (("replace", rm), ("add", am), ("delete", dm)) if x]
        if not found:
            comp = _merge(ctx, _components(flat))
            ins.update(op="unparsed", reason="operation wording not recognised")
            _unit(ins, comp)
            ins["mentions"] = _mentions(flat)
            return ins
        _, op, x = min(found)
        if op == "replace":
            comp = _merge(ctx, _components(flat[:x.start()]))
            ins["op"] = "replace_attached" if x.group(1).startswith("თანდართულ") else "replace"
            ins["_expects_text"] = ins["op"] == "replace"
        elif op == "add":
            before, after = flat[:x.start()], flat[x.end():]
            new = _components(after)
            own_before = _components(before)
            anchor = None
            if re.search(r"(?:შემდეგ|შემდგომ|წინ)\s*$", before.strip()):
                if "example" in (new.get("special") or []) and own_before.get("examples"):
                    anchor = ("example", own_before.pop("examples")[-1])
                    own_before["special"] = [u for u in own_before.get("special", []) if u != "example"]
                elif new.get("subs") and own_before.get("subs"):
                    anchor = ("sub", own_before["subs"][-1])
                    own_before.pop("subs")
                elif new.get("parts") and not new.get("articles") and own_before.get("parts"):
                    anchor = ("part", own_before["parts"][-1])
                    own_before.pop("parts")
                elif new.get("articles") and own_before.get("articles"):
                    anchor = ("article", own_before["articles"][-1])
                    own_before.pop("articles")
                elif new.get("chapter") or re.search(r"თავ|კარ", after):
                    anchor = ("chapter", own_before.get("chapter"))
                    own_before.pop("chapter", None)
                if re.search(r"წინ\s*$", before.strip()):
                    anchor = (anchor[0], anchor[1], "before") if anchor else None
            comp = _merge(ctx, own_before)
            # the new unit replaces the context's own level
            if new.get("articles"):
                comp = {"articles": new["articles"]}
            elif new.get("parts"):
                comp.pop("parts", None)
                comp.pop("subs", None)
                comp["parts"] = new["parts"]
            elif new.get("subs"):
                comp["subs"] = new["subs"]
            elif new.get("chapter"):
                comp = {"chapter": new["chapter"]}
            elif new.get("special"):
                comp["special"] = new["special"]
                if new.get("examples"):
                    comp["examples"] = new["examples"]
            else:
                ch = re.search(rf"([IVXLC]+{_SUPC}*)\s*(თავ|კარ)", after)
                if ch:
                    comp = {"chapter": ("კარი " if ch.group(2) == "კარ" else "თავი ") + ch.group(1)}
            inline_unit = re.search(r"მუხლ|თავ|კარ|პუნქტ|ნაწილ|ქვეპუ", after.split("თანდართულ")[0])
            ins["op"] = "add_attached" if "თანდართულ" in after and not inline_unit else "add"
            ins["_expects_text"] = ins["op"] == "add"
            if anchor and anchor[1]:
                ins["after"] = {"unit": anchor[0], "label": anchor[1]} if len(anchor) == 2 else \
                    {"unit": anchor[0], "label": anchor[1], "before": True}
        else:
            own = _components(flat[:x.start()])
            if not any(own.get(k) for k in ("articles", "parts", "subs", "chapter", "special", "examples")):
                own = _components(flat[x.end():])  # "ამოღებულ იქნეს დანართი №IV-02."
            comp = _merge(ctx, own)
            ins["op"] = "delete"
            if not any(comp.get(k) for k in ("articles", "parts", "subs", "chapter", "special", "examples")) \
                    and re.search(r"ძალადაკარგულ", flat) and re.search(r"(?:„|,,)[^“”]{10,}[“”]", flat):
                ins["other_act"] = True  # repeal of another act named by its title
    _unit(ins, comp)
    return ins


def _unit(ins: dict, comp: dict) -> None:
    ins["articles"] = [a for a in comp.get("articles", []) if isinstance(a, str)]
    if any(not isinstance(a, str) for a in comp.get("articles", [])):
        ins["article_range"] = True
    ins["parts"] = comp.get("parts", [])
    ins["subs"] = comp.get("subs", [])
    ins["examples"] = comp.get("examples", [])
    special = comp.get("special") or []
    if comp.get("chapter") and not ins["articles"]:
        ins["chapter"] = comp["chapter"]
    if "annex" in special and (not ins["articles"] or (
            ins.get("op") in ("add", "add_attached", "replace_attached") and not ins["parts"] and not ins["subs"]
            and "მაგალით" not in ins.get("instruction", "").split("\n")[0])):
        unit = "annex"  # (an annex added "after article N" is not part of article N)
    elif "example" in special:
        unit = "example"
    elif "table" in special:
        unit = "table"
    elif "title" in special:
        unit = "title" if ins["articles"] and not ins["subs"] and not ins["parts"] else \
            ("chapter_title" if ins.get("chapter") else "act_title" if not ins["articles"] else "title_other")
    elif "note" in special:
        unit = "note" if not ins["subs"] else "sub_note"
    elif "preamble" in special and not ins["articles"]:
        unit = "preamble"
    elif ins["subs"]:
        unit = "subparagraph"
    elif ins["parts"]:
        unit = "paragraph"
    elif ins["articles"]:
        unit = "article"
    elif ins.get("chapter"):
        unit = "chapter"
    else:
        unit = None
    ins["unit"] = unit
    if ins.get("op") not in ("unparsed",) and unit is None:
        ins["op_detected"] = ins.get("op")
        ins["op"] = "unparsed"
        ins["reason"] = "could not tell which provision this instruction changes"
        ins["mentions"] = _mentions(ins["instruction"])


# ── applying instructions to one article ─────────────────────────────────

_CLOSED_LINE = re.compile(r"(?:[“”]\s*[.;]|[.;]\s*[“”])\s*$")
_BARE_HEAD = re.compile(r"^მუხლი\s+\d+\s*\.?\s*$")
_NEXT_INSTR = re.compile(r"^(?:\d+ ?\.|[ა-ჰ](?:\.[ა-ჰ])*\))\s(?:.*(?:ჩამოყალიბდ|დაემატ|ამოღებულ\w*\s+იქნ|შეიცვალ)|.*(?:მუხლ|პუნქტ|ნაწილ)\w*\s*:\s*$)")


def _next_instruction(line: str, verbs_only: bool = False) -> bool:
    """Does this line start the amending act's next instruction?  verbs_only: a context line
    ("3. ამ მუხლის პირველი პუნქტის:") is NOT enough - quoted new text has such lines too."""
    m = _NEXT_INSTR.match(line)
    if m and not re.search(r"ჩამოყალიბდ\w*\s+(?:შე|თანდართ)\w*\s+რედაქცი|დაემატ\w*\s+(?:შემდეგი|შედეგი|თანდართ)"
                           r"|ამოღებულ\w*\s+იქნ|[“”]\s*(?:-?\w+\s+){0,2}შეიცვალ", line):
        if verbs_only or not re.search(r"(?:მუხლ|პუნქტ|ნაწილ)\w*\s*:\s*$", line):
            m = None
    return bool(m or _BARE_HEAD.match(line))


_SIGNATURE = re.compile(r"^(?:საქართველოს\s+პრეზიდენტი|პრემიერ\s*-?\s*მინისტრი|თბილისი,|ქ\.\s*თბილისი\s*$)")


def _pkey(m) -> str:
    return m.group(1) + ("^" + m.group(2).translate(_SUP_TO) if m.group(2) else "")


def _own_note(entries: list, i: int) -> None:
    """Decide whose note entries[i] is (observed on the Tax Code: "ამ ქვეპუნქტით …" belongs to the
    sub-point, "ეს ნაწილი …" to the part, a note ending with ';' sits inside a list of sub-points;
    otherwise a note at the very end is the article's note, one in the middle the part's)."""
    e = entries[i]
    text = " ".join(e["lines"])
    head = text[:250]
    last = i == len(entries) - 1
    if re.search(r"(?:ამ|ეს)\s+ქვეპუნქტ", head):
        return
    if re.search(r"(?:ამ|ეს)\s+(?:ნაწილ|პუნქტ)", head):
        entries[i] = {**e, "s": None}
    elif re.search(r"(?:ამ|ეს)\s+მუხლ", head) and last:
        entries[i] = {**e, "p": "#final", "s": None}
    elif text.rstrip(" “”").endswith(";"):
        return
    elif last:
        entries[i] = {**e, "p": "#final", "s": None}
    else:
        entries[i] = {**e, "s": None}


def parse_article(text: str) -> dict:
    """Article text -> {"heading", "entries": [{"p", "s", "lines", "note"?}]}.

    Each numbered part ("2.") and sub-point ("ა)", "ა.ა)") is an entry; unlabelled lines continue the
    entry above.  A note ("შენიშვნა…") is an entry owned by the part / sub-point above it (same p, s),
    so it moves with that provision; the article's FINAL note gets p = "#final" and belongs to no
    provision.  Amendment footnotes, trailing chapter headings and signature lines are dropped.
    """
    lines = [l for l in norm(text).split("\n") if l.strip()]
    if not lines:
        return {"heading": "", "entries": []}
    heading, body = lines[0], lines[1:]
    entries: list = []
    cur_p = cur_s = None
    in_note = False
    skipping = False
    for line in body:
        if _is_note_line(line):
            continue
        if skipping:
            pm = _P_LINE.match(line)
            if not (pm and cur_p not in (None, "#final") and _key_sort(_pkey(pm)) > _key_sort(cur_p)):
                continue
            skipping = False  # the article goes on after a form printed inside it (Order №996 art. 31, 97)
        elif _TRAILING_HEAD.match(line) and re.match(r"^(?:დანართი|[№N]\s*[IVXLC])", line):
            skipping = True
            continue
        elif _TRAILING_HEAD.match(line) or _SIGNATURE.match(line):
            break
        pm, sm = _P_LINE.match(line), _S_LINE.match(line)
        if in_note and pm and (cur_p is None or _key_sort(_pkey(pm)) <= _key_sort(cur_p)):
            pm = None  # "1." inside a note numbered on its own
        if in_note and sm and not pm and (cur_s is None or sub_sort_key(sm.group(1)) <= sub_sort_key(cur_s)):
            sm = None
        if pm:
            cur_p, cur_s, in_note = _pkey(pm), None, False
            entries.append({"p": cur_p, "s": None, "lines": [line]})
        elif sm:
            cur_s, in_note = sm.group(1), False
            entries.append({"p": cur_p, "s": cur_s, "lines": [line]})
        elif _EX_LINE.match(line) and not (in_note and entries and entries[-1].get("ex") is None
                                            and entries[-1].get("note")):
            in_note = True
            lab = re.sub(r"\s+", "", _EX_LINE.match(line).group(1) or "").translate(_SUP_TO)
            lab = re.sub(r"^(\d+)(\d*)$", r"\1", lab) if False else lab
            entries.append({"p": cur_p, "s": cur_s, "lines": [line], "note": True, "ex": _ex_key(line)})
        elif _NOTE_LINE.match(line):
            in_note = True
            entries.append({"p": cur_p, "s": cur_s, "lines": [line], "note": True})
        elif entries and entries[-1]["s"] and not entries[-1].get("note") and not in_note \
                and re.search(r"[.]\s*[“”]?\s*$", entries[-1]["lines"][-1]) and not _S_LINE.match(line):
            # the list of sub-points ended with '.': this line belongs to the part, after its list
            entries.append({"p": cur_p, "s": None, "lines": [line], "tail": True})
            cur_s = None
        elif entries:
            entries[-1]["lines"].append(line)
        else:
            entries.append({"p": None, "s": None, "lines": [line]})
    for i, e in enumerate(entries):
        if e.get("note"):
            _own_note(entries, i)
    return {"heading": heading, "entries": entries}


_NOTE_FOOT = re.compile(r"^(?:\d+\.\s*)?ს?აქა[ა-ჰ]{1,4}ელოს\b[^\n№]{0,140}?\d[\d ]{3,6}\s*წლის\s+\d[\d ]{0,2}\s*[ა-ჰ]+"
                        r"[^\n№]{0,120}[№N]\s*\d")


def _is_note_line(line: str) -> bool:
    """A matsne amendment footnote ('საქართველოს 2011 წლის 1 ივლისის კანონი №4975 - …')."""
    return bool(_NOTE_FOOT.match(line)) and ("ვებგვერდი" in line or "მაცნე" in line or "სსმ" in line
                                            or re.search(r"\d{2}\.\d{2}\.\d{4}|\d{6}", line) is not None)


def render(article: dict) -> str:
    out = [article["heading"]] if article["heading"] else []
    for e in article["entries"]:
        out.extend(e["lines"])
    return "\n".join(out)


def _run(entries: list, p, s=None) -> tuple:
    """(start, end) of the contiguous entries of part p (and sub-point s with its children); (-1,-1) if none."""
    idx = []
    for i, e in enumerate(entries):
        if e["p"] != p:
            continue
        if s is None or (e["s"] is not None and (e["s"] == s or e["s"].startswith(s + "."))):
            idx.append(i)
    if not idx:
        return -1, -1
    return idx[0], idx[-1] + 1


def _repealed_marker(meta: dict) -> str:
    d = (meta.get("date") or "").replace("/", ".")
    num = re.match(r"\s*(\d+)", meta.get("number") or "")
    return f"(ამოღებულია - {d}, №{num.group(1) if num else meta.get('number', '')})"


def _labels_of(entries: list, field: str) -> list:
    return [e[field] for e in entries if e[field] is not None]


def _expand_sub_range(entries: list, p, item) -> Optional[list]:
    if isinstance(item, str):
        return [item]
    _, a, b = item
    tops = []
    for e in entries:
        if e["p"] == p and e["s"] and e["s"].count(".") == a.count(".") and e["s"] not in tops:
            tops.append(e["s"])
    if a in tops and b in tops and tops.index(a) <= tops.index(b):
        return tops[tops.index(a):tops.index(b) + 1]
    return None


def apply_instruction(article: Optional[dict], ins: dict, key: str, meta: dict) -> tuple:
    """Apply one instruction to a parsed article -> (article, status, reason)."""
    op, unit = ins["op"], ins.get("unit")
    if op == "unparsed":
        return article, "unparsed", ins.get("reason", "")
    if ins.get("quote_unbalanced"):
        return article, "not_applied", "the quoted new text has no closing quotation mark"
    if op in ("replace_attached", "add_attached"):
        return article, "not_applied", "the new text is in an attachment of the amending act, not inline"
    if ins.get("article_range") or len(ins.get("articles", [])) > 1 and unit != "article":
        return article, "not_applied", "the instruction addresses several articles at once"
    if unit == "article":
        if op == "replace" or op == "add":
            if op == "add" and article is not None and article["entries"] and \
                    not _REPEALED.search(render(article)):
                return article, "not_applied", "the article to be added already exists"
            text = ins.get("new_text") or ""
            if len(ins.get("articles", [])) > 1:
                parts = dict(_split_new_articles(text, tuple(ins.get("articles", []))))
                text = parts.get(key, "")
                if not text:
                    return article, "not_applied", "the new text of this article was not found in the instruction"
            new = parse_article(text)
            if re.match(r"^მუხლის\s+\d", new["heading"]):
                new = {**new, "heading": "მუხლი" + new["heading"][len("მუხლის"):]}  # source typo "მუხლის 30¹."
            first = _P_LINE.match(text.lstrip("„ "))
            if op == "replace" and article is not None and first and first.group(1) != "1" and not \
                    re.match(r"^მუხლი\s", new["heading"]):
                return article, "not_applied", ("the instruction names the whole article, but the new text starts "
                                                "with a numbered part - the part may be named in words the parser "
                                                "does not know")
            if not re.match(r"^მუხლი\s", new["heading"]):
                body = parse_article("მუხლი\n" + text)
                heading = article["heading"] if article else f"მუხლი {key_label(key)}."
                new = {"heading": heading, "entries": body["entries"]}
            elif article and re.fullmatch(rf"მუხლი\s+\d+\s*{_SUPC}*\s*\.?", new["heading"].strip()) \
                    and not _REPEALED.search(article["heading"]):
                # the new wording repeats only "მუხლი 5." - the title is not changed (matsne keeps it)
                new = {**new, "heading": article["heading"]}
            return new, "applied", ""
        if op == "delete":
            heading = f"მუხლი {key_label(key)}. {_repealed_marker(meta)}"
            return {"heading": heading, "entries": []}, "applied", ""
        if op.endswith("_words"):
            return _apply_words(article, None, ins)
    if article is None:
        return article, "not_applied", "the article does not exist at this point (it is added by a later act?)"
    if unit == "title":
        if op != "replace" or not ins.get("new_text"):
            return article, "not_applied", "only a replaced article title can be applied"
        t = _flat(ins["new_text"]).rstrip(".")
        heading = t if t.startswith("მუხლი") else f"მუხლი {key_label(key)}. {t}"
        return {**article, "heading": heading}, "applied", ""
    if unit == "title_other" and op == "replace" and ins.get("parts") and ins.get("new_text"):
        new = parse_article(ins["new_text"])
        labels = [p for p in ins["parts"] if isinstance(p, str)]
        if not re.match(r"^მუხლი\s", new["heading"]) or [e["p"] for e in new["entries"] if e["s"] is None] != labels:
            return article, "not_applied", "the new text does not hold the announced title and parts"
        ents = list(article["entries"])
        runs = [_run(ents, lab) for lab in labels]
        if any(r[0] < 0 for r in runs):
            return article, "not_applied", "a part to replace was not found"
        start, end = min(r[0] for r in runs), max(r[1] for r in runs)
        return {"heading": new["heading"], "entries": ents[:start] + new["entries"] + ents[end:]}, "applied", ""
    if unit == "note" and [p for p in ins.get("parts", []) if isinstance(p, str)]:
        return _apply_part_note(article, ins)
    if unit == "sub_note":
        return _apply_sub_note(article, ins, meta)
    if unit == "note":
        start, end = _run(article["entries"], "#final")
        if start < 0 and op in ("replace", "delete"):
            # "N მუხლის შენიშვნა" when the article's only note sits under a part: that note
            only = [i for i, e in enumerate(article["entries"]) if e.get("note") and e.get("ex") is None]
            if len(only) == 1:
                start, end = only[0], only[0] + 1
        if op == "delete":
            if start < 0:
                return article, "not_applied", "the article has no note (შენიშვნა)"
            return {**article, "entries": article["entries"][:start] + article["entries"][end:]}, "applied", ""
        if op in ("replace", "add") and ins.get("new_text"):
            new_lines = [l for l in norm(ins["new_text"]).split("\n") if l]
            if op == "add" and start >= 0:
                return article, "not_applied", "the article already has a note"
            entry = {"p": "#final", "s": None, "lines": new_lines, "note": True}
            ents = list(article["entries"])
            if start >= 0:
                entry = {**entry, "p": ents[start]["p"], "s": ents[start]["s"]}
                ents[start:end] = [entry]
            else:
                ents.append(entry)
            return {**article, "entries": ents}, "applied", ""
        return article, "not_applied", "unsupported change of a note"
    if unit == "paragraph":
        return _apply_parts(article, ins, meta)
    if unit == "example":
        return _apply_example(article, ins, meta)
    if unit == "subparagraph":
        return _apply_subs(article, ins, meta)
    return article, "not_applied", f"a change of a '{unit}' is not reconstructed"


def _apply_sub_note(article: dict, ins: dict, meta: dict) -> tuple:
    """The note of a sub-point: "„გ“ ქვეპუნქტის შენიშვნა …" (and "… ქვეპუნქტი, შენიშვნითურთ, ამოღებულ იქნეს")."""
    flat = _flat(ins["instruction"].split("\n")[0])
    labels = [x for x in ins.get("subs", []) if isinstance(x, str)]
    if len(labels) != 1:
        return article, "not_applied", "notes of several sub-points are not changed automatically"
    if ins["op"] == "delete" and "შენიშვნითურთ" in flat:
        return _apply_subs(article, {**ins, "unit": "subparagraph"}, meta)
    if re.search(r"შენიშვნის\s+(?:\S+\s+)?(?:პუნქტ|ქვეპუნქტ|წინადადებ)", flat):
        return article, "not_applied", "a part of a note is not changed automatically"
    p, err = _resolve_part_for_sub(article, ins, labels)
    if err:
        return article, "not_applied", err
    ents = list(article["entries"])
    start, end = _run(ents, p, labels[0])
    if start < 0:
        return article, "not_applied", f"sub-point {labels[0]} not found"
    notes = [i for i in range(start, end) if ents[i].get("note") and ents[i].get("ex") is None
             and ents[i]["s"] == labels[0]]
    op = ins["op"]
    if op == "delete":
        if not notes:
            return article, "not_applied", f"sub-point {labels[0]} has no note"
        return {**article, "entries": [e for i, e in enumerate(ents) if i not in notes]}, "applied", ""
    new_lines = [l for l in norm(ins.get("new_text") or "").split("\n") if l]
    if not new_lines or not _NOTE_LINE.match(new_lines[0]):
        return article, "not_applied", "the new text is not a note"
    entry = {"p": p, "s": labels[0], "lines": new_lines, "note": True}
    if op == "replace":
        if not notes:
            return article, "not_applied", f"sub-point {labels[0]} has no note to replace"
        ents[notes[0]:notes[-1] + 1] = [entry]
    elif op == "add":
        if notes:
            return article, "not_applied", f"sub-point {labels[0]} already has a note"
        ents[end:end] = [entry]
    else:
        return article, "not_applied", "unsupported change of a note"
    return {**article, "entries": ents}, "applied", ""


def _apply_part_note(article: dict, ins: dict) -> tuple:
    """The note (შენიშვნა) of a numbered part: "6¹ პუნქტის შენიშვნა …" or "6¹ პუნქტი და შენიშვნა …"."""
    labels = [p for p in ins["parts"] if isinstance(p, str)]
    if len(labels) != 1:
        return article, "not_applied", "notes of several parts are not changed automatically"
    p = labels[0]
    ents = list(article["entries"])
    start, end = _run(ents, p)
    if start < 0:
        return article, "not_applied", f"part {key_label(p)} not found in the article"
    op = ins["op"]
    both = re.search(r"(?:პუნქტ|ნაწილ)\w*\s+და\s+შენიშვნ", _flat(ins["instruction"]))
    if op == "replace" and both:
        new = _parts_of_text(ins.get("new_text") or "")
        if not new or new[0]["p"] != p:
            return article, "not_applied", "the new text does not start with the part to replace"
        return {**article, "entries": ents[:start] + new + ents[end:]}, "applied", ""
    notes = [i for i in range(start, end) if ents[i].get("note") and ents[i]["s"] is None]
    if op == "delete":
        if not notes:
            return article, "not_applied", f"part {key_label(p)} has no note"
        return {**article, "entries": [e for i, e in enumerate(ents) if i not in notes]}, "applied", ""
    new_lines = [l for l in norm(ins.get("new_text") or "").split("\n") if l]
    if not new_lines or not _NOTE_LINE.match(new_lines[0]):
        return article, "not_applied", "the new text is not a note"
    entry = {"p": p, "s": None, "lines": new_lines, "note": True}
    if op == "replace":
        if not notes:
            return article, "not_applied", f"part {key_label(p)} has no note to replace"
        ents[notes[0]:notes[-1] + 1] = [entry]
    elif op == "add":
        if notes:
            return article, "not_applied", f"part {key_label(p)} already has a note"
        ents[end:end] = [entry]
    else:
        return article, "not_applied", "unsupported change of a note"
    return {**article, "entries": ents}, "applied", ""


def _ex_key(line: str) -> str:
    m = _EX_LINE.match(line)
    return (re.sub(r"\s+", "", m.group(1)).translate(_SUP_TO).replace("¹", "^1") if m and m.group(1) else "") \
        if m else ""


def _norm_ex(label: str) -> str:
    m = re.fullmatch(rf"(\d+)\s*({_SUPC}*|\^\d+)?", label or "")
    if not m:
        return label or ""
    sup = (m.group(2) or "").lstrip("^").translate(_SUP_TO)
    return m.group(1) + ("^" + sup if sup else "")


def _keep_owned(new: list, old: list) -> list:
    """A replaced part / sub-point keeps the EXAMPLES printed under it unless the new text has its own; its
    notes go with it (matsne, Order №996: art. 111² kept its examples, art. 73¹ lost the note of part 2)."""
    if any(e.get("note") for e in new) or not new:
        return new
    # only what is printed under the replaced unit ITSELF survives: a note of one of a replaced part's
    # sub-points ("შენიშვნა: ამ ქვეპუნქტის …") goes with the part (matsne, Order №996 art. 73¹)
    owned = [e for e in old if e.get("ex") is not None and e["s"] == old[0]["s"]]
    return new + owned


def _apply_example(article: dict, ins: dict, meta: dict) -> tuple:
    """Examples (მაგალითი) printed in an article: replace / add / repeal by number (or the only one)."""
    ents = list(article["entries"])
    parts = [x for x in ins.get("parts", []) if isinstance(x, str)]
    subs = [x for x in ins.get("subs", []) if isinstance(x, str)]
    lo, hi = 0, len(ents)
    if parts:
        lo, hi = _run(ents, parts[0], subs[0] if subs else None)
        if lo < 0:
            return article, "not_applied", "the provision the example belongs to was not found"
    labels = [_norm_ex(x) for x in ins.get("examples", [])]
    if re.search(r"შეფასებ", _flat(ins["instruction"]).split("ჩამოყალიბდ")[0]):
        return article, "not_applied", "a part of an example (შეფასება) is not changed automatically"
    scope = [i for i in range(lo, hi) if ents[i].get("ex") is not None]
    op = ins["op"]
    new = _parts_of_text(ins.get("new_text") or "") if op in ("replace", "add") else []
    if op in ("replace", "add") and (not new or new[0].get("ex") is None):
        return article, "not_applied", "the new text does not start with an example"
    if op == "add":
        after = ins.get("after")
        if labels and any(_norm_ex(ents[i]["ex"]) == labels[0] for i in scope):
            return article, "not_applied", "the example to be added already exists"
        if after and after.get("unit") == "example":
            hit = [i for i in scope if _norm_ex(ents[i]["ex"]) == _norm_ex(after["label"])]
            if not hit:
                return article, "not_applied", "the example to insert after was not found"
            pos = hit[0] + 1
        elif scope and labels:
            smaller = [i for i in scope if _key_sort(_norm_ex(ents[i]["ex"]) or "0") < _key_sort(labels[0])]
            pos = (smaller[-1] + 1) if smaller else scope[0]
        else:
            pos = hi
        owner = ents[pos - 1] if pos > 0 else {"p": None, "s": None}
        for e in new:
            e["p"], e["s"] = (owner["p"], owner["s"]) if owner["p"] != "#final" else (None, None)
        return {**article, "entries": ents[:pos] + new + ents[pos:]}, "applied", ""
    if labels:
        hit = [i for i in scope if _norm_ex(ents[i]["ex"]) in labels]
        if len(hit) != len(labels):
            return article, "not_applied", "example(s) " + ", ".join(key_label(x) for x in labels) + " not found"
    else:
        hit = scope
        if len(hit) != 1:
            return article, "not_applied", "the example is not numbered and the provision has %d examples" % len(hit)
    if hit != list(range(hit[0], hit[-1] + 1)):
        return article, "not_applied", "the examples to change are not adjacent"
    p0, s0 = ents[hit[0]]["p"], ents[hit[0]]["s"]
    if op == "delete":
        new = [{"p": p0, "s": s0, "note": True, "ex": ents[i]["ex"],
                "lines": [f"მაგალითი {key_label(_norm_ex(ents[i]['ex']))}. {_repealed_marker(meta)}."]} for i in hit]
    else:
        for e in new:
            e["p"], e["s"] = p0, s0
    return {**article, "entries": ents[:hit[0]] + new + ents[hit[-1] + 1:]}, "applied", ""


def _place(article: dict, ents: list, pos: int, new: list) -> list:
    """Insert `new` at pos; a trailing article-level note of the new text ("#final") goes to the end of
    the article - unless the article already has its own final note, then it stays with the new provision."""
    finals = [e for e in new if e["p"] == "#final"]
    body = [e for e in new if e["p"] != "#final"]
    if not finals:
        return ents[:pos] + new + ents[pos:]
    at_end = all(e["p"] == "#final" for e in ents[pos:])
    if any(e["p"] == "#final" for e in ents) or not body or not at_end:
        owner = body[-1] if body else {"p": None, "s": None}
        out = []
        for f in finals:
            text = " ".join(f["lines"])
            sub_note = bool(re.search(r"(?:ამ|ეს)\s+ქვეპუნქტ", text[:250])) or text.rstrip(" “”").endswith(";")
            out.append({**f, "p": owner["p"], "s": owner["s"] if sub_note else None})
        return ents[:pos] + body + out + ents[pos:]
    return ents[:pos] + body + ents[pos:] + finals


def _parts_of_text(text: str, keep_final: bool = False) -> list:
    """Entries of a quoted new text; a note at its end stays with the provision it follows
    (keep_final: leave it marked as a possible article note, see _place)."""
    ents = parse_article("მუხლი\n" + text)["entries"]
    if ents and ents[-1]["p"] == "#final" and not keep_final:
        owner = next((e for e in reversed(ents[:-1]) if not e.get("note")), None)
        head = " ".join(ents[-1]["lines"])[:250]
        sub_note = bool(re.search(r"(?:ამ|ეს)\s+ქვეპუნქტ", head)) or \
            " ".join(ents[-1]["lines"]).rstrip(" “”").endswith(";")
        # a note closing a part's quoted text belongs to the part unless it says "ამ ქვეპუნქტ…"
        ents[-1] = {**ents[-1], "p": owner["p"] if owner else None,
                    "s": (owner["s"] if sub_note else None) if owner else None}
    return ents


def _end_punct(entries: list) -> str:
    """Trailing ';' / '.' of the provision being repealed (matsne keeps it after the marker)."""
    if not entries:
        return ""
    m = re.search(r"([.;:,])[\s“”]*$", entries[-1]["lines"][-1])
    return m.group(1) if m else ""


def _apply_parts(article: dict, ins: dict, meta: dict) -> tuple:
    if ins["op"].endswith("_words"):
        return _apply_words(article, ins["parts"], ins)
    labels = [p for p in ins["parts"] if isinstance(p, str)]
    if len(labels) != len(ins["parts"]):
        return article, "not_applied", "a range of parts with superscript numbers is not expanded"
    ents = list(article["entries"])
    if ins["op"] == "add":
        new = _parts_of_text(ins.get("new_text") or "", keep_final=True)
        if not new or _labels_of(new, "p")[:1] != labels[:1]:
            return article, "not_applied", "the new text does not start with the announced part number"
        for lab in labels:
            if _run(ents, lab)[0] >= 0:
                return article, "not_applied", f"part {key_label(lab)} already exists"
        after = ins.get("after")
        if after and after["unit"] == "part":
            s, e = _run(ents, after["label"])
            if s < 0:
                return article, "not_applied", f"part {key_label(after['label'])} (insert position) not found"
            pos = s if after.get("before") else e
        else:
            pos = 0
            existing = [p for p in _labels_of(ents, "p") if p != "#final"]
            if not existing and any(e["s"] for e in ents):
                return article, "not_applied", "the article has no numbered parts to place the new one among"
            for i, e in enumerate(ents):
                if e["p"] not in (None, "#final") and _key_sort(e["p"]) < _key_sort(labels[0]):
                    pos = i + 1
                elif e["p"] is None:
                    pos = max(pos, i + 1)
        if all(e["p"] == "#final" or e.get("note") for e in ents[pos:]):
            # a new LAST part goes before the block of examples (and notes among them) that closes the
            # article (matsne, Order №996 art. 39²: 22, 23, examples 1-7, note, examples 8-13)
            back = pos
            while back > 0 and ents[back - 1].get("note"):
                back -= 1
            if any(e.get("ex") is not None for e in ents[back:]):
                pos = back
        return {**article, "entries": _place(article, ents, pos, new)}, "applied", ""
    runs = [_run(ents, lab) for lab in labels]
    missing = [key_label(l) for l, r in zip(labels, runs) if r[0] < 0]
    if missing:
        return article, "not_applied", f"part(s) {', '.join(missing)} not found in the article"
    start, end = min(r[0] for r in runs), max(r[1] for r in runs)
    if {e["p"] for e in ents[start:end]} - set(labels):
        return article, "not_applied", "the parts to change are not adjacent"
    if ins["op"] == "delete":
        punct = _end_punct(ents[start:end])
        new = [{"p": l, "s": None, "lines": [f"{key_label(l)}. {_repealed_marker(meta)}{punct}"]} for l in labels]
        return {**article, "entries": ents[:start] + new + ents[end:]}, "applied", ""
    new = _parts_of_text(ins.get("new_text") or "")
    if not new or [l for l in dict.fromkeys(_labels_of(new, "p"))] != labels:
        return article, "not_applied", "the new text's part numbers do not match the parts to replace"
    return {**article, "entries": ents[:start] + _keep_owned(new, ents[start:end]) + ents[end:]}, "applied", ""


def _resolve_part_for_sub(article: dict, ins: dict, labels: list) -> tuple:
    """(part key or None, error) for a sub-point instruction."""
    parts = [p for p in ins.get("parts", []) if isinstance(p, str)]
    if len(parts) > 1:
        return None, "several parts named"
    if parts:
        return parts[0], ""
    ents = article["entries"]
    owners = {e["p"] for e in ents if e["s"] in labels}
    numbered = [p for p in _labels_of(ents, "p") if p != "#final"]
    if not numbered:
        return None, ""
    if len(owners) == 1:
        return owners.pop(), ""
    if ins["op"] == "add" and len(set(numbered)) == 0:
        return None, ""
    return None, "the part of the sub-point is not stated and cannot be inferred unambiguously"


def _apply_subs(article: dict, ins: dict, meta: dict) -> tuple:
    if ins["op"].endswith("_words"):
        return _apply_words(article, ins.get("parts"), ins)
    ents = list(article["entries"])
    flat_labels = [x for x in ins["subs"] if isinstance(x, str)]
    p, err = _resolve_part_for_sub(article, ins, flat_labels or [ins["subs"][0][1]])
    if err:
        return article, "not_applied", err
    if p is not None and _run(ents, p)[0] < 0:
        return article, "not_applied", f"part {key_label(p)} not found in the article"
    if ins["op"] == "add":
        new = _parts_of_text(ins.get("new_text") or "", keep_final=True)
        for e in new:
            if e["p"] != "#final":
                e["p"] = p
        if not new or not new[0]["s"]:
            return article, "not_applied", "the new text does not start with a sub-point label"
        new_labels = [e["s"] for e in new if e["s"] and "." not in e["s"]] or [new[0]["s"]]
        for lab in new_labels:
            if _run(ents, p, lab)[0] >= 0:
                return article, "not_applied", f"sub-point {lab} already exists"
        after = ins.get("after")
        if after and after["unit"] == "sub":
            alab = after["label"] if isinstance(after["label"], str) else after["label"][-1]
            s, e = _run(ents, p, alab)
            if s < 0:
                return article, "not_applied", f"sub-point {alab} (insert position) not found"
            pos = s if after.get("before") else e
        else:
            ps, pe = _run(ents, p)
            if ps < 0:
                ps, pe = 0, len(ents)
            pos = ps + 1 if p is not None else ps
            target_key = sub_sort_key(new[0]["s"])
            for i in range(ps, pe):
                e = ents[i]
                if e["s"] and sub_sort_key(e["s"]) < target_key:
                    pos = i + 1
            if p is None and not any(e["s"] for e in ents[ps:pe]):
                pos = pe
        return {**article, "entries": _place(article, ents, pos, new)}, "applied", ""
    labels = []
    for item in ins["subs"]:
        got = _expand_sub_range(ents, p, item)
        if got is None:
            return article, "not_applied", "the range of sub-points could not be resolved"
        labels.extend(got)
    runs = [_run(ents, p, lab) for lab in labels]
    missing = [l for l, r in zip(labels, runs) if r[0] < 0]
    if missing:
        where = f" of part {key_label(p)}" if p else ""
        return article, "not_applied", f"sub-point(s) {', '.join(missing)}{where} not found"
    start, end = min(r[0] for r in runs), max(r[1] for r in runs)
    if any(e["p"] != p or not e["s"] for e in ents[start:end]):
        return article, "not_applied", "the sub-points to change are not adjacent"
    if ins["op"] == "delete":
        punct = _end_punct(ents[start:end])
        new = [{"p": p, "s": l, "lines": [f"{l}) {_repealed_marker(meta)}{punct}"]} for l in labels]
        return {**article, "entries": ents[:start] + new + ents[end:]}, "applied", ""
    new = _parts_of_text(ins.get("new_text") or "")
    for e in new:
        e["p"] = p
    if not new or new[0]["s"] != labels[0]:
        return article, "not_applied", "the new text does not start with the sub-point to replace"
    return {**article, "entries": ents[:start] + _keep_owned(new, ents[start:end]) + ents[end:]}, "applied", ""


def _apply_words(article: Optional[dict], parts, ins: dict) -> tuple:
    if article is None:
        return article, "not_applied", "the article does not exist at this point"
    if ins.get("multiple_word_groups"):
        return article, "not_applied", "several word groups in one instruction are not applied automatically"
    ents = list(article["entries"])
    if ins.get("subs"):
        labels = [x for x in ins["subs"] if isinstance(x, str)]
        if len(labels) != 1:
            return article, "not_applied", "words in several sub-points are not changed automatically"
        p, err = _resolve_part_for_sub(article, ins, labels)
        if err:
            return article, "not_applied", err
        rng = _run(ents, p, labels[0])
    elif parts:
        labels = [x for x in parts if isinstance(x, str)]
        if len(labels) != 1:
            return article, "not_applied", "words in several parts are not changed automatically"
        rng = _run(ents, labels[0])
    else:
        rng = (0, len(ents))
    if rng[0] < 0:
        return article, "not_applied", "the provision named in the instruction was not found"
    old = _flat(ins.get("old_words") or "")
    new = _flat(ins.get("new_words") or "")
    if not old:
        return article, "not_applied", "no words to find"
    unit_text = "\n".join("\n".join(e["lines"]) for e in ents[rng[0]:rng[1]])
    count = len(re.findall(re.escape(old), _flat(unit_text)))
    if count != 1:
        return article, "not_applied", (f"the words „{old}“ occur {count} times in the targeted provision "
                                         f"(exactly once required)")
    done = False
    out = []
    for e in ents[:rng[0]]:
        out.append(e)
    for e in ents[rng[0]:rng[1]]:
        lines = []
        for l in e["lines"]:
            fl = _flat(l)
            if not done and old in fl:
                if ins["op"] == "replace_words":
                    fl = fl.replace(old, new, 1)
                elif ins["op"] == "delete_words":
                    fl = re.sub(r"\s{2,}", " ", fl.replace(old, "", 1)).replace(" ,", ",").replace(" .", ".")
                else:
                    fl = fl.replace(old, old + " " + new, 1)
                done = True
                lines.append(fl)
            else:
                lines.append(l)
        out.append({**e, "lines": lines})
    out.extend(ents[rng[1]:])
    if not done:
        return article, "not_applied", "the words span two lines of the article"
    return {**article, "entries": out}, "applied", ""


# ── relevance + reconstruction ───────────────────────────────────────────

_TEXT_HEAD = re.compile(rf"^მუხლი?ს?\s+(\d+)\s*({_SUPC}*)\s*(?:\.|\s+(?=[ა-ჰ„(]))")


def split_articles_text(text: str) -> list:
    """[(key, article text)] from a document's plain text, in order ('მუხლი N.' heading lines).

    Used instead of the view-page markup splitter: on some acts (MoF Order №996) the markup splitter
    misses articles whose heading paragraph is formatted differently."""
    out = []
    for line in norm(text).split("\n"):
        m = _TEXT_HEAD.match(line)
        if m:
            out.append([m.group(1) + ("^" + m.group(2).translate(_SUP_TO) if m.group(2) else ""), [line]])
        elif out:
            out[-1][1].append(line)
    return [(k, "\n".join(lines)) for k, lines in out]


def article_map(pairs: list) -> dict:
    """{key: text}.  When the numbering restarts at 1 (an order whose own articles 1-4 are followed by
    the instruction it approves, articles 1-N), the LAST sequence wins: amending acts address the
    approved instruction ("ბრძანებით დამტკიცებული ინსტრუქციის N მუხლი")."""
    start = 0
    for i, (k, _) in enumerate(pairs):
        if k == "1" and i > 0 and pairs[i - 1][0] != "1":
            start = i
    out = {}
    for k, t in pairs[start:]:
        out.setdefault(k, t)
    return out


def chapter_map(text: str) -> dict:
    """{article key: {"თავი XIV", "კარი II"}} from a document's plain text."""
    out, chapter, part = {}, None, None
    for line in norm(text).split("\n"):
        m = re.match(rf"^თავი\s+([IVXLC]+{_SUPC}*)\b", line)
        if m:
            chapter = "თავი " + m.group(1)
            continue
        k = re.match(rf"^კარი\s+([IVXLC]+{_SUPC}*)", line)
        if k:
            part, chapter = "კარი " + k.group(1), None
            continue
        a = re.match(rf"^მუხლი\s+(\d+)({_SUPC}*)\s*\.", line)
        if a and (chapter or part):
            out.setdefault(a.group(1) + ("^" + a.group(2).translate(_SUP_TO) if a.group(2) else ""),
                           {c for c in (chapter, part) if c})
    return out


def relevant(ins: dict, key: str, chapters: dict, part: Optional[str] = None) -> bool:
    if ins.get("other_act") or ins.get("unit") in ("annex", "act_title", "preamble", "chapter_title"):
        return False
    if key in ins.get("articles", []):
        if part and ins.get("unit") in ("paragraph", "subparagraph") and ins.get("parts") \
                and part not in [p for p in ins["parts"] if isinstance(p, str)]:
            return False
        return True
    if ins.get("unit") == "chapter" and ins.get("chapter") and ins["chapter"] in chapters.get(key, ()):
        return True
    if ins["op"] == "unparsed" and key in (ins.get("mentions") or []):
        return True
    return False


def _num(text) -> str:
    m = re.match(r"\s*(\d+)", str(text or ""))
    return m.group(1) if m else ""


def _overrides(acts: list) -> dict:
    """{(act number, its article, item or None): (op, inner instructions, overriding act meta, publication)}.

    Observed on MoF Order №996: №16 (2021) re-wrote item 1 of article 1 of №331 (2020) - the item that
    inserts article 11² - before №331 took effect; №51 (2011) repealed items of an earlier act.  matsne's
    consolidated text follows the corrected amending act."""
    out: dict = {}
    for act in acts:
        pub = act["meta"].get("publication") or 0
        for ins in act["instructions"]:
            num = ins.get("other_act_number")
            if not num or not ins.get("articles") or ins.get("op") not in ("replace", "delete"):
                continue
            art = ins["articles"][0]
            items = [p for p in ins.get("parts", []) if isinstance(p, str)] if ins.get("unit") == "paragraph" else [None]
            if ins.get("unit") not in ("paragraph", "article") or not items:
                continue
            inner = []
            if ins["op"] == "replace":
                if not ins.get("new_text"):
                    continue
                fake = _Act({}, {})
                _parse_article(fake, ["შეტანილ იქნეს ცვლილება და:"] + norm(ins["new_text"]).split("\n"), art)
                inner = fake.instructions
                if not inner:
                    continue
            for it in items:
                out[(num, art, it)] = (ins["op"], inner, act["meta"], pub)
    return out


def _effective(act: dict, overrides: dict) -> list:
    """The act's instructions after later acts' overrides of its own items."""
    num, pub = _num(act["meta"].get("number")), act["meta"].get("publication") or 0
    if not num or not overrides:
        return act["instructions"]
    out, done = [], set()
    for ins in act["instructions"]:
        hit = None
        for k in ((num, ins.get("amend_article"), ins.get("item")), (num, ins.get("amend_article"), None)):
            if k in overrides and overrides[k][3] > pub and not ins.get("other_act"):
                hit = k
                break
        if not hit:
            out.append(ins)
            continue
        if hit in done:
            continue
        done.add(hit)
        op, inner, by, _ = overrides[hit]
        if op == "delete":
            continue
        for x in inner:
            if hit[2] is None or x.get("item") in (hit[2], None):
                out.append({**x, "other_act": False, "overridden_by": _act_ref(by)})
    return out


def reconstruct(original_text: Optional[str], key: str, acts: list, chapters: Optional[dict] = None,
                part: Optional[str] = None) -> dict:
    """Apply the relevant instructions of `acts` (parsed, chronological) to one article.

    original_text: the article's text in the base version (None = the article does not exist there).
    Returns {"reconstructed_text", "confidence", "instructions": [...], "entry_into_force",
             "other_provisions", "unattributed_count", "unattributed_sample"}.
    """
    chapters = {k: set(v) for k, v in (chapters or {}).items()}
    article = parse_article(original_text) if original_text else None
    rows, forces, others = [], [], []
    unattributed = []
    overrides = _overrides(acts)
    for act in acts:
        meta = act["meta"]
        touched = False
        instructions = _effective(act, overrides)
        derived = any(i.get("derived_from_chapter") and key in i.get("articles", []) for i in instructions)
        for ins in instructions:
            if ins.get("other_act"):
                continue
            if ins["op"] == "unparsed" and not ins.get("articles") and not ins.get("mentions") \
                    and ins.get("unit") in (None,):
                unattributed.append({"act": _act_ref(meta), "instruction": ins["instruction"][:400],
                                     "reason": ins.get("reason", "")})
            if not relevant(ins, key, chapters, part):
                continue
            if derived and ins.get("unit") == "chapter":
                continue  # the same act gives this article's own new text
            touched = True
            if ins.get("unit") == "chapter" and ins["op"] == "delete":
                article = {"heading": f"მუხლი {key_label(key)}. {_repealed_marker(meta)}", "entries": []}
                status, reason = "applied", ""
            elif ins.get("unit") == "chapter":
                status, reason = "not_applied", "the article's chapter is changed as a whole"
            else:
                article, status, reason = apply_instruction(article, ins, key, meta)
                if status == "applied" and ins.get("derived_from_chapter"):
                    # an article added inside a new chapter belongs to it from now on (a later repeal of
                    # that chapter repeals the article)
                    chapters.setdefault(key, set()).add(ins["derived_from_chapter"])
            row = {"amending_act": _act_ref(meta), "op": ins["op"], "unit": ins.get("unit"),
                   "target": _target_str(ins), "instruction": ins["instruction"], "status": status}
            if ins.get("new_text") is not None:
                row["new_text"] = ins["new_text"]
            if ins.get("op", "").endswith("_words"):
                row["old_words"], row["new_words"] = ins.get("old_words"), ins.get("new_words")
            if ins.get("overridden_by"):
                row["as_amended_by"] = ins["overridden_by"]
            if reason:
                row["note" if status == "applied" else "reason"] = reason
            rows.append(row)
        if touched:
            forces.extend({"amending_act": _act_ref(meta), "text": t} for t in act.get("entry_into_force", []))
            others.extend({"amending_act": _act_ref(meta), "text": t} for t in act.get("other_provisions", []))
    applied = sum(1 for r in rows if r["status"] == "applied")
    if rows and applied == len(rows) and not unattributed:
        confidence = "high"
    elif not rows and not unattributed:
        confidence = "high"
    elif applied:
        confidence = "partial"
    elif not rows:
        confidence = "partial"
    else:
        confidence = "none"
    return {"reconstructed_text": render(article) if article else None, "confidence": confidence,
            "instructions": rows, "applied": applied, "not_applied": sum(1 for r in rows if r["status"] == "not_applied"),
            "unparsed": sum(1 for r in rows if r["status"] == "unparsed"),
            "entry_into_force": forces, "other_provisions": others,
            "unattributed_count": len(unattributed), "unattributed_sample": unattributed[:5]}


_MONTHS = ("იანვ", "თებერვ", "მარტ", "აპრილ", "მაის", "ივნის", "ივლის", "აგვისტო", "სექტემბ", "ოქტომბ",
           "ნოემბ", "დეკემბ")
_CLAUSE_DATE = re.compile(r"(\d{4})\s*წლის\s+(\d{1,2}|პირველ\w*)\s+([ა-ჰ]+)")


def clause_dates(text: str) -> list:
    """ISO dates named in an entry-into-force clause ('2027 წლის 1 იანვრიდან' -> '2027-01-01')."""
    out = []
    for y, d, m in _CLAUSE_DATE.findall(text or ""):
        month = next((i + 1 for i, stem in enumerate(_MONTHS) if m.startswith(stem)), None)
        day = 1 if d.startswith("პირველ") else int(d)
        if month and 1 <= day <= 31:
            out.append(f"{int(y):04d}-{month:02d}-{day:02d}")
    return out


def _act_ref(meta: dict) -> dict:
    return {k: meta.get(k) for k in ("amending_doc_id", "number", "date", "publication", "url") if meta.get(k) is not None}


def _target_str(ins: dict) -> str:
    bits = []
    if ins.get("articles"):
        bits.append("article " + ", ".join(key_label(a) for a in ins["articles"]))
    if ins.get("chapter"):
        bits.append(ins["chapter"])
    if ins.get("parts"):
        bits.append("part " + ", ".join(key_label(p) if isinstance(p, str) else f"{key_label(p[1])}-{key_label(p[2])}"
                                       for p in ins["parts"]))
    if ins.get("subs"):
        bits.append("sub-point " + ", ".join(s if isinstance(s, str) else f"{s[1]}-{s[2]}" for s in ins["subs"]))
    if ins.get("unit") in ("title", "note", "annex", "example", "table", "act_title", "preamble", "chapter_title"):
        bits.append(ins["unit"])
    return ", ".join(bits) or "?"


def comparable(text: Optional[str], loose: bool = False) -> str:
    """Normalised form for comparing a reconstruction with matsne's consolidated article.

    loose=True also ignores what matsne's editors change without any amending act: the '.' / ';' at the end
    of a provision, spaces around dashes, superscript vs plain digits ("მ³" / "მ 3")."""
    if not text:
        return ""
    art = parse_article(text)
    t = render(art)
    t = _REPEALED.sub("(ამოღებულია)", t)
    t = re.sub(r"[„“”\"]", '"', t)
    t = re.sub(r"[–−—]", "-", t)
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"\s*([.,;:])", r"\1", t)
    if loose:
        t = t.replace(",,", '"').replace("\ufffd", "-")
        t = re.sub(r'\s*"\s*', '"', t)
        t = re.sub(r"\(?ამოღებულია\)?", "(ამოღებულია)", t)
        t = re.sub(r"\(\s+", "(", t)
        t = re.sub(r"\s+\)", ")", t)
        t = re.sub(r"\s*/\s*", "/", t)
        t = re.sub(r"\bN\s*(?=[IVX])", "№", t)
        t = re.sub(r"\s+(?=[⁰¹²³⁴⁵⁶⁷⁸⁹])", "", t).translate(_SUP_TO)
        t = re.sub(r"\s*-\s*", "-", t)
        t = re.sub(r"[.;,]?(\s|$)", r"\1", t)
        t = re.sub(r"(\d)\s+(\d)", r"\1\2", t)
    return t.strip()


# ── persistent per-act text store ────────────────────────────────────────

class IndexStore:
    """Plain text of each amending act, per target document, in <state dir>/amendment_index/<doc>.json.gz.

    Only texts are stored (parsing is cheap and re-run with the current parser), so a parser
    improvement never needs a refetch.  Nothing is written outside `directory`.
    """

    def __init__(self, directory: str):
        self.directory = directory

    def path(self, doc_id: int) -> str:
        return os.path.join(self.directory, f"{int(doc_id)}.json.gz")

    def load(self, doc_id: int) -> dict:
        try:
            with gzip.open(self.path(doc_id), "rt", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("acts"), dict):
                return data
        except (OSError, ValueError, EOFError):
            pass
        return {"doc_id": int(doc_id), "acts": {}}

    def save(self, doc_id: int, data: dict) -> Optional[str]:
        try:
            os.makedirs(self.directory, exist_ok=True)
            tmp = self.path(doc_id) + ".tmp"
            data = {**data, "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
            with gzip.open(tmp, "wt", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, self.path(doc_id))
            return None
        except OSError as e:
            return str(e)
