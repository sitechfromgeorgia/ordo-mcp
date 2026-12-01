#!/usr/bin/env python3
"""
research.py — cross-source legal research on top of the stdlib wrappers
========================================================================
Two things a lawyer's assistant needs that no single source provides:

  * verify_citation()  — does the quoted text really appear in the cited
                         article / decision? (anti-hallucination check)
                         verify_citations() checks many quotes in one fetch.
  * research_article() — one article of a law + the court practice that
                         cites it, ordered by authority_level

Zero dependencies (stdlib only). Wrappers are passed in, not created here,
so the MCP server keeps one rate-limited client per site.

Usage:
    from research import LegalResearch
    r = LegalResearch(MatsneAPI(), EcdCourtAPI(), SupremeCourtAPI(),
                      ConstitutionalCourtAPI(), EchrAPI())
    r.verify_citation("ვალდებულება უნდა შესრულდეს ჯეროვნად",
                      source="matsne", law="სამოქალაქო კოდექსი", article="361")
    r.research_article("361", law="სამოქალაქო კოდექსი")
"""

import bisect
import difflib
import re
import time
from collections import Counter
from functools import lru_cache

# ── Normalization ──────────────────────────────────────────────

# Quote/dash variants normalized before comparing
_CHAR_MAP = str.maketrans({
    "„": '"', "“": '"', "”": '"', "«": '"', "»": '"', "'": '"', "‘": '"', "’": '"',
    "‚": '"', "‛": '"', "‹": '"', "›": '"', "`": '"',
    "–": "-", "—": "-", "‑": "-", "‐": "-", "−": "-", "\xa0": " ",
})
# superscripts are kept as "^N" so that "151¹" == "151^1" (and "151" != "151¹")
_SUPER = {c: "^" + str(d) for d, c in enumerate("⁰¹²³⁴⁵⁶⁷⁸⁹")}
_SUPER["¹"], _SUPER["²"], _SUPER["³"] = "^1", "^2", "^3"
# zero-width / soft-hyphen / noncharacter junk that must never decide a match
_DROP = frozenset("​‌‍⁠﻿­￾")


def _normalize_with_map(s: str) -> tuple[str, list[int]]:
    """Lowercase, unify quotes/dashes/superscripts, collapse whitespace; keep a map back to s."""
    out, idx, prev_space = [], [], True
    for i, ch in enumerate(s):
        if ch in _DROP:
            continue
        piece = _SUPER.get(ch)
        if piece is None:
            piece = ch.translate(_CHAR_MAP).lower()
        for c in piece:
            if c.isspace():
                if prev_space:
                    continue
                c, prev_space = " ", True
            else:
                prev_space = False
            out.append(c)
            idx.append(i)
    return "".join(out), idx


# digits (with .,-separated groups and a ^superscript) | "ა)" list labels | any word
_TOKEN = re.compile(r"\d+(?:[.,]\d+)*(?:\^\d+)?|[ა-ჰ]\)|\w+(?:\^\d+)?")


# ── Critical tokens ────────────────────────────────────────────
# A quote that changes any of these misstates the law even when 95% of its
# characters match: numbers, number words, negations, modal / obligation words,
# time units, month names, article/part references and a few logical words.
# Matching is on WHOLE tokens against explicit inflection lists (or tight
# stem+suffix patterns) so that e.g. ორ / ას / ათ / სამ do not fire inside
# unrelated words (სამართალი, ასეთი, ორგანო, ათვისება …).

def _forms(stems, suffixes):
    return {s + x for s in stems for x in suffixes}


_C_SUF = ("ი", "ის", "ს", "მა", "ით", "ში", "ზე", "ისა", "მდე", "იდან", "ზეა")
_A_SUF = ("ა", "ის", "ას", "ამ", "ით", "ად", "აში", "აზე", "ისა", "ამდე", "იდან")
_CARD_C = ("ერთ", "ორ", "სამ", "ოთხ", "ხუთ", "ექვს", "შვიდ", "ათ", "თერთმეტ", "თორმეტ",
           "ცამეტ", "თოთხმეტ", "თხუთმეტ", "თექვსმეტ", "ჩვიდმეტ", "თვრამეტ", "ცხრამეტ",
           "ოც", "ორმოც", "სამოც", "ოთხმოც", "ას", "ათას", "მილიონ", "მილიარდ",
           "ორას", "სამას", "ოთხას", "ხუთას", "ექვსას", "შვიდას", "რვაას", "ცხრაას")
_CARD_A = ("რვ", "ცხრ")
_ORD_P = ("პირველ",)
_ORD_P_SUF = ("ი", "ის", "ს", "მა", "ად", "ით", "ში", "ზე", "ისა")
_ORD_E = ("მეორ", "მესამ", "მეოთხ", "მეხუთ", "მეექვს", "მეშვიდ", "მერვ", "მეცხრ", "მეათ",
          "მეთერთმეტ", "მეთორმეტ", "მეცამეტ", "მეთოთხმეტ", "მეთხუთმეტ", "მეთექვსმეტ",
          "მეჩვიდმეტ", "მეთვრამეტ", "მეცხრამეტ", "მეოც")
_ORD_E_SUF = ("ე", "ის", "ეს", "ემ", "ედ", "ისა", "ეში")

_WORDS: dict[str, str] = {}


def _reg(forms, canonical=None):
    for f in forms:
        _WORDS[f] = canonical if canonical is not None else f


for _stem in _CARD_C:
    _reg(_forms((_stem,), _C_SUF), "numw:" + _stem)
for _stem in _CARD_A:
    _reg(_forms((_stem,), _A_SUF), "numw:" + _stem)
_reg(_forms(_ORD_P, _ORD_P_SUF), "numw:პირველ")
for _stem in _ORD_E:
    _reg(_forms((_stem,), _ORD_E_SUF), "numw:" + _stem)
# compound cardinals: ოცდაერთი, ორმოცდაათი, სამოცდახუთი …
for _tens in ("ოც", "ორმოც", "სამოც", "ოთხმოც"):
    for _u in _CARD_C[:17]:
        _reg(_forms((_tens + "და" + _u,), _C_SUF), "numw:" + _tens + "და" + _u)
    for _u in _CARD_A:
        _reg(_forms((_tens + "და" + _u,), _A_SUF), "numw:" + _tens + "და" + _u)

_EN_NUM = ("one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
           "fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy "
           "eighty ninety hundred thousand million billion first second third fourth fifth sixth "
           "seventh eighth ninth tenth twice once half").split()
for _w in _EN_NUM:
    _WORDS[_w] = "numw:" + _w

# negations
for _w in ("არ", "არა", "ვერ", "არც", "ვერც", "ნუ", "ნურც", "არავინ", "არაფერი", "არსად",
           "არასოდეს", "არასდროს", "ვერავინ", "ვერაფერი", "ვერსად", "not", "no", "never",
           "nor", "neither", "none", "cannot", "without", "nobody", "nothing", "t"):
    _WORDS[_w] = "neg:" + _w

# modal / obligation words (whole tokens)
_reg(("უნდა", "უნდათ"), "mod:must")
_reg(("შეიძლება",), "mod:can")
_reg(("დაიშვება",), "mod:permitted")
_reg(("უფლება", "უფლებას"), "mod:right")
_reg(("სავალდებულო",), "mod:obliged")
for _w in ("may", "must", "shall", "should", "can", "prohibited", "entitled", "obliged",
           "obligated", "required", "mandatory", "forbidden", "permitted", "allowed"):
    _WORDS[_w] = "mod:" + _w

# logical words that flip a rule
_reg(("მხოლოდ", "only"), "lg:only")
_reg(("გარდა", "except", "unless"), "lg:except")
_reg(("ან", "or"), "lg:or")

# time units (+ the qualifiers that change how they are counted)
_reg(_forms(("დღ",), ("ე", "ის", "ეს", "ით", "ეში", "ემდე", "იდან", "იანი", "ისა", "ეები",
                      "ეების", "ებში", "ეებს", "ეთა", "ეც")), "unit:day")
_reg(_forms(("თვ",), ("ე", "ის", "ეს", "ით", "ეში", "ემდე", "იდან", "იანი", "ისა", "ეები",
                      "ეების", "ეებში")), "unit:month")
_reg(("წელი", "წლის", "წელს", "წლით", "წელში", "წლიანი", "წლამდე", "წლიდან", "წლები",
      "წლების", "წლებში", "წლისა", "წელზე"), "unit:year")
_reg(_forms(("კვირ",), ("ა", "ის", "ას", "ით", "აში", "ამდე", "იდან", "ები", "ების", "ისა")),
     "unit:week")
_reg(_forms(("საათ",), ("ი", "ის", "ს", "ით", "ში", "ამდე", "იდან", "ები", "ების", "ისა")),
     "unit:hour")
_reg(_forms(("წუთ",), ("ი", "ის", "ს", "ით", "ში", "ები", "ების")), "unit:minute")
_reg(("day", "days"), "unit:day")
_reg(("month", "months"), "unit:month")
_reg(("year", "years"), "unit:year")
_reg(("week", "weeks"), "unit:week")
_reg(("hour", "hours"), "unit:hour")
_reg(("minute", "minutes"), "unit:minute")
_reg(("სამუშაო",), "unit:working")
_reg(("working",), "unit:working")
_reg(("calendar",), "unit:calendar")

# months
_GE_MONTHS = ("იანვ(?:არ|რ)", "თებერვ(?:ალ|ლ)", "მარტ", "აპრილ", "მაის", "ივნის", "ივლის",
              "აგვისტო?", "სექტემბ(?:ერ|რ)", "ოქტომბ(?:ერ|რ)", "ნოემბ(?:ერ|რ)", "დეკემბ(?:ერ|რ)")
_GE_MONTH_RE = [re.compile(m + r"(?:ი|ის|ს|ში|ით|იდან|ამდე|მდე|ოს|ოში|ოდან|ისა)?$")
                for m in _GE_MONTHS]
_EN_MONTHS = ("january february march april june july august september october november "
              "december").split()
for _i, _m in enumerate(_EN_MONTHS):
    _WORDS[_m] = "mon:" + str([1, 2, 3, 4, 6, 7, 8, 9, 10, 11, 12][_i])

# references to the structure of a norm
_REF_RE = [
    (re.compile(r"მუხლ\w*$"), "ref:article"),
    (re.compile(r"ქვეპუნქტ\w*$"), "ref:subpoint"),
    (re.compile(r"პუნქტ\w*$"), "ref:point"),
    (re.compile(r"ნაწილ(?:ი|ის|ს|ით|ში|ზე|ები|ების|ებს|ებით|ებში|ისა|მა)?$"), "ref:part"),
    (re.compile(r"აბზაც\w*$"), "ref:paragraph"),
]
_reg(("article", "articles"), "ref:article")
_reg(("paragraph", "paragraphs"), "ref:paragraph")
_reg(("section", "sections"), "ref:section")
_reg(("clause", "clauses"), "ref:clause")

# prefix classes for inflected modal / negation words (whole token must match)
_PATTERNS = [
    (re.compile(r"უფლებამოსილ\w*$"), "mod:authorized"),
    (re.compile(r"ვალდებულ\w*$"), "mod:obliged"),
    (re.compile(r"[აე]კრძალ\w*$"), "mod:forbidden"),
    (re.compile(r"დაუშვებელ\w*$"), "mod:inadmissible"),
    (re.compile(r"შეუძლებელ\w*$"), "mod:impossible"),
    (re.compile(r"შეუძლი\w*$"), "mod:can"),
    (re.compile(r"ევალ\w*$"), "mod:duty"),
    (re.compile(r"დაშვებულ\w*$|ნებადართულ\w*$"), "mod:permitted"),
    (re.compile(r"აუცილებელ\w*$"), "mod:necessary"),
    (re.compile(r"კალენდარულ\w*$"), "unit:calendar"),
    (re.compile(r"არ(?:ავ|აფერ|აფრ|ცერთ|აუ|ანაკლებ)\w*$|ვერ(?:ავ|აფერ|აფრ)\w*$"), "neg:*"),
]


@lru_cache(maxsize=None)
def _crit(tok: str):
    """Canonical critical class of a (normalized) token, or None."""
    if any(c.isdigit() for c in tok):
        return "n:" + tok
    if len(tok) == 2 and tok[1] == ")":
        return "lbl:" + tok[0]
    hit = _WORDS.get(tok)
    if hit:
        return hit
    for rx in _GE_MONTH_RE:
        if rx.match(tok):
            return "mon:" + str(_GE_MONTH_RE.index(rx) + 1)
    for rx, cls in _REF_RE:
        if rx.match(tok):
            return cls
    for rx, cls in _PATTERNS:
        if rx.match(tok):
            return "neg:" + tok if cls == "neg:*" else cls
    return None


def _kind(cls: str) -> str:
    return cls.split(":", 1)[0]


# ── Matching engine ────────────────────────────────────────────

_STRIP_HEAD = re.compile(r'^(?:[\s"…]|\.\.\.)+')
_STRIP_TAIL = re.compile(r'[\s.,;:!?…"]+$')


def _word_edge(c: str) -> bool:
    return c.isalnum() or c == "^"


def _tokens(nt: str) -> list[tuple[str, int, int]]:
    return [(m.group(), m.start(), m.end()) for m in _TOKEN.finditer(nt)]


def _common_prefix(a: str, b: str) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def _covered(word: str, span_words: set) -> bool:
    """Is a quote word present in the span, tolerating a case-ending change?"""
    if word in span_words:
        return True
    for sw in span_words:
        if _common_prefix(word, sw) >= max(4, min(len(word), len(sw)) - 2):
            return True
    return False


def _snap_context(text: str, a: int, b: int, context: int) -> str:
    lo, hi = max(0, a - context), min(len(text), b + context)
    while 0 < lo < a and _word_edge(text[lo]) and _word_edge(text[lo - 1]):
        lo += 1
    while b < hi < len(text) and _word_edge(text[hi - 1]) and _word_edge(text[hi]):
        hi -= 1
    return text[lo:hi]


class _Prepared:
    """A source text normalized + tokenized once (verify_citations reuses it per quote)."""

    LONG_TEXT = 100_000  # above this, `partial` needs stronger evidence

    def __init__(self, text: str):
        self.text = text
        self.nt, self.tmap = _normalize_with_map(text)
        self._toks = None
        self._index = None

    # lazily built: only fuzzy searches need them
    @property
    def toks(self):
        if self._toks is None:
            self._toks = _tokens(self.nt)
        return self._toks

    @property
    def index(self):
        if self._index is None:
            idx = {}
            for i, (w, _, _) in enumerate(self.toks):
                if len(w) >= 3:
                    idx.setdefault(w[:5], []).append(i)
            self._index = idx
        return self._index

    def orig(self, a: int, b: int) -> str:
        return self.text[self.tmap[a]:self.tmap[b - 1] + 1]

    # ── locating ──────────────────────────────────────────────
    def _candidates(self, nq: str, qtoks) -> list[tuple[int, int]]:
        """Approximate (lo, hi) windows of nt that may hold the quote, best first."""
        n, nt = len(nq), self.nt
        if len(nt) <= 4 * n + 400:
            return [(0, len(nt))]
        short = len(self.toks) < 4000
        votes = []                     # (diag, weight, quote token index)
        for j, (w, qs, _) in enumerate(qtoks):
            if len(w) < 4:
                continue
            post = self.index.get(w[:5])
            if not post or (len(post) > 400 and not short):
                continue
            wt = min(len(w), 8)
            for i in post:
                votes.append((self.toks[i][1] - qs, wt, j))
        if not votes:
            return []
        votes.sort()
        width = n // 2 + 40
        cnt, score, lo = {}, 0, 0
        scored = []
        for hi, (d, wt, j) in enumerate(votes):
            if cnt.get(j, 0) == 0:
                score += wt
            cnt[j] = cnt.get(j, 0) + 1
            while d - votes[lo][0] > width:
                lj = votes[lo][2]
                cnt[lj] -= 1
                if cnt[lj] == 0:
                    score -= votes[lo][1]
                lo += 1
            scored.append((score, votes[lo][0], d))
        scored.sort(reverse=True)
        picked = []
        for sc, d0, d1 in scored:
            if all(abs(d0 - p[1]) > n for p in picked):
                picked.append((sc, d0, d1))
            if len(picked) == 4:
                break
        slack = n // 3 + 20
        return [(max(0, d0 - slack), min(len(nt), d1 + n + slack)) for _, d0, d1 in picked]

    @staticmethod
    def _chain(blocks, nq_len):
        """Densest chain of matching blocks around the largest one (noise blocks dropped)."""
        blocks = [b for b in blocks if b.size >= 3]
        if not blocks:
            return None
        anchor = max(range(len(blocks)), key=lambda k: blocks[k].size)
        lo = hi = anchor

        def ok(prev_a, prev_b, blk, right):
            if right:
                ga, gb = blk.a - prev_a, blk.b - prev_b
            else:
                ga, gb = prev_a - (blk.a + blk.size), prev_b - (blk.b + blk.size)
            tol = 80 if blk.size >= 8 else 8
            return abs(ga - gb) <= tol and min(ga, gb) <= tol * 2

        while hi + 1 < len(blocks) and ok(blocks[hi].a + blocks[hi].size,
                                          blocks[hi].b + blocks[hi].size, blocks[hi + 1], True):
            hi += 1
        while lo > 0 and ok(blocks[lo].a, blocks[lo].b, blocks[lo - 1], False):
            lo -= 1
        first, last = blocks[lo], blocks[hi]
        return first.a, last.a + last.size, first.b, last.b + last.size

    def _align_char(self, nq: str, qtoks):
        """Best char-level alignment: (a_start, a_end, b_start, b_end) in nt / nq, or None."""
        best, best_score = None, 0
        for lo, hi in self._candidates(nq, qtoks):
            sm = difflib.SequenceMatcher(None, self.nt[lo:hi], nq, autojunk=False)
            ch = self._chain(sm.get_matching_blocks(), len(nq))
            if not ch:
                continue
            score = sm.ratio()
            if score > best_score:
                best_score = score
                best = (lo + ch[0], lo + ch[1], ch[2], ch[3])
        return best

    # ── word-level refinement ─────────────────────────────────
    def _locate(self, nq: str, qtoks):
        al = self._align_char(nq, qtoks)
        if al is None:
            return None
        a0, a1, b0, b1 = al
        toks = self.toks
        # source tokens overlapping the aligned span
        starts = [t[1] for t in toks]
        i0 = max(0, bisect.bisect_right(starts, a0) - 1)
        if toks[i0][2] <= a0:
            i0 += 1
        i1 = bisect.bisect_left(starts, a1)
        if i1 <= i0:
            return None
        # quote tokens overlapping the aligned part
        q0 = next((k for k, t in enumerate(qtoks) if t[2] > b0), len(qtoks))
        q1 = sum(1 for t in qtoks if t[1] < b1)
        # a little slack beyond the quote's own unaligned words: a source word dropped
        # right at the seam of the char alignment must still be seen by the word diff
        hk, tk = min(q0 + 3, 12), min(len(qtoks) - q1 + 3, 12)
        w0, w1 = max(0, i0 - hk), min(len(toks), i1 + tk)
        return w0, w1, i0, i1

    def _word_diff(self, qtoks, w0, w1):
        """
        Align the quote's words with source words [w0, w1).

        Returns (s_lo, s_hi, diffs): the kept source token range (absolute indexes) and the
        non-equal pieces as (q_a, q_b, s_a, s_b) index tuples (s_* absolute).  Words beyond the
        first / last equal run are the extension window — they only count when they pair up
        with a quote word they plausibly replace (similar spelling, or the same kind of
        critical token such as number <-> number, unit <-> unit); otherwise the quote word is
        reported as an extra and the source word is left out of the matched span.
        """
        Q = [t[0] for t in qtoks]
        S = [t[0] for t in self.toks[w0:w1]]
        ops = difflib.SequenceMatcher(None, Q, S, autojunk=False).get_opcodes()
        eq = [o for o in ops if o[0] == "equal"]
        if not eq:
            return w0, w1, [(qa, qb, w0 + sa, w0 + sb) for t, qa, qb, sa, sb in ops]

        def pairs(q_idx, s_idx):          # how many (nearest-first) pairs are plausible
            k = 0
            for qi, si in zip(q_idx, s_idx):
                cq, cs = _crit(Q[qi]), _crit(S[si])
                if (cq and cs and _kind(cq) == _kind(cs)) or                         (min(len(Q[qi]), len(S[si])) >= 4 and
                         difflib.SequenceMatcher(None, Q[qi], S[si]).ratio() >= 0.6):
                    k += 1
                else:
                    break
            return k

        diffs = []
        qh, sh = eq[0][1], eq[0][3]       # head: quote words / source words before 1st equal run
        k = pairs(range(qh - 1, -1, -1), range(sh - 1, -1, -1))
        if qh - k > 0:
            diffs.append((0, qh - k, w0 + sh - k, w0 + sh - k))
        if k:
            diffs.append((qh - k, qh, w0 + sh - k, w0 + sh))
        s_lo = sh - k
        for t, qa, qb, sa, sb in ops:
            if t != "equal" and qa >= qh and qb <= eq[-1][2] and sa >= sh and sb <= eq[-1][4]:
                diffs.append((qa, qb, w0 + sa, w0 + sb))
        qt, st = eq[-1][2], eq[-1][4]     # tail: after the last equal run
        k2 = pairs(range(qt, len(Q)), range(st, len(S)))
        if k2:
            diffs.append((qt, qt + k2, w0 + st, w0 + st + k2))
        if qt + k2 < len(Q):
            diffs.append((qt + k2, len(Q), w0 + st + k2, w0 + st + k2))
        return w0 + s_lo, w0 + st + k2, diffs

    # ── public ────────────────────────────────────────────────
    def find_exact(self, nq: str):
        nt, out, pos = self.nt, [], 0
        while True:
            a = nt.find(nq, pos)
            if a < 0:
                return out
            b = a + len(nq)
            ok = True
            if _word_edge(nq[0]):
                prev = nt[a - 1] if a else ""
                if prev and _word_edge(prev):
                    ok = False
                elif prev in (".", ",") and a >= 2 and nt[a - 2].isdigit() and nq[0].isdigit():
                    ok = False
            if ok and _word_edge(nq[-1]) and b < len(nt):
                nxt = nt[b]
                if _word_edge(nxt):
                    ok = False
                elif nxt in (".", ",") and b + 1 < len(nt) and nt[b + 1].isdigit() \
                        and nq[-1].isdigit():
                    ok = False
            if ok:
                out.append((a, b))
            pos = a + 1

    def verify(self, quote: str, context: int = 200) -> dict:
        nq_full, qmap = _normalize_with_map(quote)
        m1 = _STRIP_HEAD.match(nq_full)
        lo = m1.end() if m1 else 0
        hi = len(nq_full)
        m2 = _STRIP_TAIL.search(nq_full, lo)
        if m2:
            hi = m2.start()
        nq, qmap = nq_full[lo:hi], qmap[lo:hi]
        if len(nq) < 10:
            return {"error": "Quote too short to verify (min 10 characters)"}
        if not self.nt:
            return {"error": "Source text is empty"}

        hits = self.find_exact(nq)
        if hits:
            a, b = hits[0]
            return {"verdict": "exact", "similarity": 1.0, "occurrences": len(hits),
                    "matched_text": self.orig(a, b),
                    "context": _snap_context(self.text, self.tmap[a], self.tmap[b - 1] + 1, context),
                    "differences": [], "critical_differences": []}

        qtoks = _tokens(nq)
        located = self._locate(nq, qtoks) if qtoks else None
        long_text = len(self.nt) > self.LONG_TEXT
        if located is None:
            return {"verdict": "not_found", "similarity": 0.0,
                    "differences": [], "critical_differences": []}
        w0, w1, _, _ = located
        k0, k1, diffs = self._word_diff(qtoks, w0, w1)
        toks = self.toks
        a, b = toks[k0][1], toks[k1 - 1][2]
        span = self.nt[a:b]
        sim = difflib.SequenceMatcher(None, span, nq, autojunk=False).ratio()

        span_words = {t[0] for t in toks[k0:k1]}
        content = [t[0] for t in qtoks if len(t[0]) >= 4 and not any(c.isdigit() for c in t[0])]
        overlap = (sum(1 for w in content if _covered(w, span_words)) / len(content)
                   if content else 1.0)

        def q_text(qa, qb):
            return quote[qmap[qtoks[qa][1]]:qmap[qtoks[qb - 1][2] - 1] + 1] if qb > qa else ""

        def s_text(sa, sb):
            return self.orig(toks[sa][1], toks[sb - 1][2]) if sb > sa else ""

        # word-level differences in the original wording + critical-token comparison
        differences = [{"quote": q_text(qa, qb), "source": s_text(sa, sb)}
                       for qa, qb, sa, sb in diffs]
        qc = Counter(c for c in (_crit(t[0]) for t in qtoks) if c)
        sc = Counter(c for c in (_crit(t[0]) for t in toks[k0:k1]) if c)
        delta = (qc - sc) + (sc - qc)
        crit_diffs = []
        if delta:
            for (qa, qb, sa, sb), d in zip(diffs, differences):
                words = [t[0] for t in qtoks[qa:qb]] + [t[0] for t in toks[sa:sb]]
                if any(_crit(w) in delta for w in words):
                    crit_diffs.append(d)
            if not crit_diffs:
                crit_diffs = [{"quote": " ".join(sorted(qc - sc)),
                               "source": " ".join(sorted(sc - qc))}]

        if long_text:
            partial_sim, partial_ov = 0.7, 0.7
        else:
            partial_sim, partial_ov = 0.6, 0.5
        if sim >= 0.85 and overlap >= 0.75:
            verdict = "close"
        elif sim >= partial_sim and overlap >= partial_ov:
            verdict = "partial"
        else:
            verdict = "not_found"
        result = {"verdict": verdict, "similarity": round(sim, 3),
                  "content_overlap": round(overlap, 3)}
        if verdict == "not_found":
            result.update(differences=[], critical_differences=[])
            return result
        if crit_diffs:
            result["verdict"] = "mismatch"
        result.update(matched_text=self.orig(a, b),
                      context=_snap_context(self.text, self.tmap[a], self.tmap[b - 1] + 1, context),
                      differences=differences, critical_differences=crit_diffs)
        return result


def verify_quote(text: str, quote: str, context: int = 200) -> dict:
    """
    Locate `quote` in `text`, tolerating whitespace / quote-mark / case / dash differences.

    Returns:
        {"verdict": "exact"|"close"|"mismatch"|"partial"|"not_found", "similarity": float,
         "matched_text": str (the source's own wording, whole words), "context": str,
         "differences": [{"quote": str, "source": str}, ...],
         "critical_differences": [...the differences that triggered `mismatch`...]}

        exact     — the quote appears verbatim (after normalizing case, quote marks, dashes,
                    whitespace and trailing punctuation) at word boundaries. "14 დღე" is
                    NOT exact inside "114 დღე".
        close     — same passage, minor wording differences, and NO critical token differs
                    (numbers, number words, negations, modal/obligation words, time units,
                    months, article/part references). Cite matched_text, not the quote.
        mismatch  — the quote matches a passage of the source but MISSTATES it: a critical
                    token differs (e.g. 14 → 44 დღე, ვალდებულია → არ არის ვალდებული, a dropped
                    "არ"). Do NOT use the quote; `differences` / `critical_differences`
                    show exactly what changed.
        partial   — related passage, quote not accurate (similarity ≥ 0.6, ≥ 0.7 in very long
                    texts, plus enough of the quote's content words present). Do not cite.
        not_found — nothing in the text matches; do not attribute the quote to this source.

    `differences` is a word-level diff (empty for exact / not_found). Critical-token
    comparison is made in both directions, so a negation or number DROPPED from the
    quote is caught too.
    """
    return _Prepared(text).verify(quote, context)


def article_phrase(key: str) -> str:
    """
    Georgian citation form used in court decisions: "361-ე მუხლ", "მე-20 მუხლ",
    "პირველი მუხლ", "151¹ მუხლ" (stem without case ending, for full-text search).
    """
    number, _, sup = key.partition("^")
    if sup:
        return f"{number}{sup.translate(str.maketrans('0123456789', '⁰¹²³⁴⁵⁶⁷⁸⁹'))} მუხლ"
    n = int(number)
    if n == 1:
        return "პირველი მუხლ"
    # Georgian ordinals take "მე-…" when the number ends in a round vigesimal word
    if n <= 20 or n % 20 == 0:
        return f"მე-{n} მუხლ"
    return f"{n}-ე მუხლ"


class LegalResearch:
    """Cross-source helpers: citation verification + article-level research."""

    # matsne doc_id → (genitive law name used in decisions, Supreme Court palatas)
    # palata: 0=administrative, 1=civil, 2=criminal
    LAW_CONTEXT = {
        31702: ("სამოქალაქო კოდექსის", [1]),
        29962: ("სამოქალაქო საპროცესო კოდექსის", [1]),
        1155567: ("შრომის კოდექსის", [1]),
        16426: ("სისხლის სამართლის კოდექსის", [2]),
        90034: ("სისხლის სამართლის საპროცესო კოდექსის", [2]),
        16270: ("ზოგადი ადმინისტრაციული კოდექსის", [0]),
        16492: ("ადმინისტრაციული საპროცესო კოდექსის", [0]),
        28216: ("ადმინისტრაციულ სამართალდარღვევათა კოდექსის", [0]),
        1043717: ("საგადასახადო კოდექსის", [0]),
        30346: ("კონსტიტუციის", []),
    }
    # abbreviations courts use for the same codes (only used to RECOGNIZE a mention)
    LAW_ABBR = {
        31702: ("სკ",), 29962: ("სსკ",), 1155567: ("შკ",), 16426: ("სსკ",), 90034: ("სსსკ",),
        16270: ("ზაკ",), 16492: ("ასკ",), 28216: ("ასდკ",), 1043717: ("სგკ",),
    }

    # ids required per source (checked BEFORE any network call)
    _ID_FIELDS = ("law", "doc_id", "article", "part", "as_of_date", "decision_document_id",
                  "instance_id", "case_id", "palata", "legal_id", "itemid", "url")

    # research_article: pause before retrying a rate-limited (HTTP 429) source
    BACKOFF_SECONDS = (3, 8)
    MAX_RETRY_AFTER = 20          # do not sleep for a longer Retry-After than this
    MAX_QUOTES = 20               # verify_citations cap

    def __init__(self, matsne, ecd, supreme, constcourt, echr):
        self.matsne = matsne
        self.ecd = ecd
        self.supreme = supreme
        self.constcourt = constcourt
        self.echr = echr

    # ── source text ───────────────────────────────────────────

    @staticmethod
    def _pos_int(value) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and value > 0

    def _check_ids(self, source: str, ids: dict) -> str:
        """Return an error message when a source's required ids are missing/invalid, else ''."""
        unknown = sorted(set(ids) - set(self._ID_FIELDS))
        if unknown:
            return f"Unknown argument(s) for verify_citation: {', '.join(unknown)}"
        if source == "matsne":
            if not (ids.get("law") or self._pos_int(ids.get("doc_id"))):
                return ("source='matsne' needs `law` (name or abbreviation) or `doc_id`; "
                        "add `article` (and optional `part` / `as_of_date`) to check one article")
        elif source == "ecd":
            if not (self._pos_int(ids.get("decision_document_id")) and
                    self._pos_int(ids.get("instance_id"))):
                return ("source='ecd' needs decision_document_id and instance_id (both positive "
                        "integers, as returned by court_search_decisions)")
        elif source == "supreme":
            if not self._pos_int(ids.get("case_id")):
                return "source='supreme' needs case_id (positive integer) and palata (0, 1 or 2)"
            if "palata" in ids and ids["palata"] not in (0, 1, 2):
                return "palata must be 0 (administrative), 1 (civil) or 2 (criminal)"
        elif source == "constitutional":
            if not self._pos_int(ids.get("legal_id")):
                return "source='constitutional' needs legal_id (positive integer, the act's id)"
        elif source == "echr":
            if not re.fullmatch(r"\d{3}-\d{1,7}", str(ids.get("itemid") or "")):
                return "source='echr' needs itemid in HUDOC form like '001-57574'"
        elif source == "pdf":
            if not re.match(r"https?://", str(ids.get("url") or "")):
                return "source='pdf' needs url (an http(s) link to the PDF)"
        else:
            return (f"Unknown source '{source}' — use matsne, ecd, supreme, constitutional, "
                    "echr or pdf")
        return ""

    def _source_text(self, source: str, law: str = "", doc_id: int = 0, article: str = "",
                     part=None, as_of_date: str = "", decision_document_id: int = 0,
                     instance_id: int = 0, case_id: int = 0, palata: int = 1,
                     legal_id: int = 0, itemid: str = "", url: str = "") -> dict:
        """Fetch the text a quote is attributed to: {"text", "url", "label"} or {"error"}."""
        if source == "pdf":
            from pdf_text import extract_pdf_text  # optional dependency (pypdfium2)
            doc = extract_pdf_text(url)
            if "error" in doc:
                return doc
            if not doc["text"].strip():
                return {"error": doc.get("note") or "PDF has no text layer (scanned)"}
            return {"text": doc["text"], "url": url, "label": f"PDF ({doc['pages']} pages)",
                    "legacy_font_fixed": doc["legacy_font_fixed"]}
        if source == "matsne":
            if article:
                art = self.matsne.get_article(article, law=law, doc_id=doc_id, part=part,
                                              as_of_date=as_of_date)
                if "error" in art:
                    return art
                text = art.get("part_text") or art["text"]
                label = f"{art.get('title', '')} — {art['heading']}"
                if part is not None:
                    if not art.get("part_text"):
                        # never fall back to the whole article: that would verify a quote
                        # against text the caller did not ask about
                        return {"error": art.get("part_error") or
                                         f"part {part} of article {article} not found"}
                    label += f", ნაწილი {part}"
                out = {"text": text, "url": art["url"], "label": label,
                       "version_date": art.get("version_date")}
                if art.get("warning"):
                    out["warning"] = art["warning"]
                return out
            if not doc_id:
                resolved = self.matsne.resolve_law(law)
                if "error" in resolved:
                    return resolved
                doc_id = resolved["doc_id"]
            publication = None
            if as_of_date:
                picked = self.matsne.version_for_date(doc_id, as_of_date)
                if "error" in picked:
                    return picked
                publication = picked["publication"]
            full = self.matsne.get_full_text(doc_id, publication)
            if "error" in full:
                return full
            query = f"?publication={publication}" if publication is not None else ""
            return {"text": full["text"], "label": f"matsne document {doc_id}",
                    "url": f"{self.matsne.BASE}/ka/document/view/{doc_id}{query}"}
        if source == "ecd":
            doc = self.ecd.get_decision(decision_document_id, instance_id)
            return doc if "error" in doc else {
                "text": doc["text"], "url": doc["pdf_url"],
                "label": f"ecd decision {decision_document_id} (instance {instance_id})"}
        if source == "supreme":
            doc = self.supreme.get_case(case_id, palata)
            return doc if "error" in doc else {
                "text": doc["text"], "url": doc["url"], "label": f"Supreme Court case {case_id}"}
        if source == "constitutional":
            doc = self.constcourt.get_act(legal_id)
            return doc if "error" in doc else {
                "text": doc["text"], "url": doc["url"], "label": doc.get("title") or f"act {legal_id}"}
        if source == "echr":
            doc = self.echr.get_case(itemid)
            return doc if "error" in doc else {
                "text": doc["text"], "url": doc["url"], "label": f"ECHR {itemid}"}
        return {"error": f"Unknown source '{source}' — use matsne, ecd, supreme, constitutional, echr or pdf"}

    _ADVICE = {
        "mismatch": ("DO NOT USE THIS QUOTE: it matches a passage of the source but misstates it "
                     "(see critical_differences — a number, negation, modal word, time unit or "
                     "article reference differs). Quote matched_text instead."),
        "partial": ("Do not attribute this quote to the source as written. Use matched_text (if "
                    "any) or re-read the source."),
        "not_found": ("Do not attribute this quote to the source: nothing in it matches. "
                      "Re-check the source (right article / part / version date?) or drop the quote."),
        "close": ("Same passage with minor wording differences and no critical token changed — "
                  "cite matched_text (the source's own wording), not the quote as given."),
    }

    def _finish(self, result: dict, src: dict, source: str, quote: str, ids: dict) -> dict:
        result["source"] = {k: v for k, v in src.items() if k != "text" and v}
        if source == "pdf" and result.get("verdict") in ("exact", "close", "mismatch", "partial"):
            from pdf_text import search_pdf  # cached: no second download
            hit = search_pdf(ids.get("url", ""), quote, max_results=1)
            page = (hit.get("matches") or [{}])[0].get("page") or (hit.get("fuzzy_match") or {}).get("page")
            if page:
                result["source"]["page"] = page
        advice = self._ADVICE.get(result.get("verdict"))
        if advice:
            result["advice"] = advice
        return result

    def verify_citation(self, quote: str, source: str, **ids) -> dict:
        """
        Check that `quote` really appears in the cited source (anti-hallucination guard).

        source + ids:
            matsne         — law or doc_id, optional article / part / as_of_date
            ecd            — decision_document_id + instance_id
            supreme        — case_id + palata
            constitutional — legal_id
            echr           — itemid
            pdf            — url (Grand Chamber, parliament files, ecd/matsne PDFs, …)
        Required ids are validated before any request.

        Returns verify_quote()'s verdict (exact / close / mismatch / partial / not_found, plus
        differences and critical_differences) with the source label and URL (and the page
        number for PDFs) and an `advice` sentence. {"verdict": "source_unavailable", "error"}
        when the source could not be fetched or an id is missing.
        """
        err = self._check_ids(source, ids)
        if err:
            return {"verdict": "source_unavailable", "error": err}
        src = self._source_text(source, **ids)
        if "error" in src:
            return {"verdict": "source_unavailable", "error": src["error"]}
        result = verify_quote(src["text"], quote)
        if "error" in result:
            return {"verdict": "invalid_quote", **result}
        return self._finish(result, src, source, quote, ids)

    def verify_citations(self, quotes: list, source: str, **ids) -> dict:
        """
        Verify several quotes against ONE source with a single fetch (max 20 quotes).

        Returns {"count", "summary": {verdict: n}, "all_exact": bool, "source": {...},
                 "results": [{"quote", ...verify_citation fields...}]} — results are in the
        order of `quotes`. A problem with one quote (too short…) is reported on that entry only.
        """
        if isinstance(quotes, str) or not isinstance(quotes, (list, tuple)) or not quotes:
            return {"verdict": "invalid_request",
                    "error": "quotes must be a non-empty list of strings"}
        if len(quotes) > self.MAX_QUOTES:
            return {"verdict": "invalid_request",
                    "error": f"{len(quotes)} quotes given; at most {self.MAX_QUOTES} per call"}
        err = self._check_ids(source, ids)
        if err:
            return {"verdict": "source_unavailable", "error": err}
        src = self._source_text(source, **ids)
        if "error" in src:
            return {"verdict": "source_unavailable", "error": src["error"]}
        prepared = _Prepared(src["text"])
        results, summary = [], Counter()
        for q in quotes:
            if not isinstance(q, str):
                r = {"verdict": "invalid_quote", "error": "quote must be a string"}
            else:
                r = prepared.verify(q)
                if "error" in r:
                    r = {"verdict": "invalid_quote", **r}
                else:
                    r = self._finish(r, src, source, q, ids)
                    r.pop("source", None)       # identical for every quote: reported once
            summary[r["verdict"]] += 1
            results.append({"quote": q, **r})
        return {"count": len(results), "summary": dict(summary),
                "all_exact": summary.get("exact", 0) == len(results),
                "source": {k: v for k, v in src.items() if k != "text" and v},
                "results": results}

    # ── research_article ──────────────────────────────────────

    @staticmethod
    def _stem(genitive: str) -> str:
        return genitive[:-2] if genitive.endswith("ის") else genitive[:-1] if genitive.endswith("ს") \
            else genitive

    def _doc_type(self, doc_id: int) -> str:
        """matsne document type ('საქართველოს ორგანული კანონი'…), '' if it cannot be read."""
        try:
            doc = self.matsne.get_document(doc_id, max_chars=1)
        except Exception:
            return ""
        return ((doc or {}).get("meta") or {}).get("doc_type", "") if isinstance(doc, dict) else ""

    def _citation_form(self, art: dict, doc_id: int) -> dict:
        """
        How decisions cite this law: {"law_gen", "search_name", "name_patterns", "in_context",
        "precision"}.  Core codes use LAW_CONTEXT; every other law gets the formal citation
        „<title>“ საქართველოს [ორგანული|კონსტიტუციური ]კანონის (codes: "<name> კოდექსის").
        """
        if doc_id in self.LAW_CONTEXT:
            gen = self.LAW_CONTEXT[doc_id][0]
            pats = [re.escape(self._stem(gen)).replace(r"\ ", r"\s+")]
            for ab in self.LAW_ABBR.get(doc_id, ()):
                pats.append(rf"(?<!\w){re.escape(ab)}(?:-(?:ის|ით|ში|ს|სა))?(?!\w)")
            return {"law_gen": gen, "search_name": gen, "name_patterns": pats,
                    "in_context": True, "precision": "normal"}
        title = " ".join((art.get("title") or "").replace("საქართველოს კანონი", "").split()).strip(' „“"')
        dtype = self._doc_type(doc_id)
        if title.endswith("კოდექსი"):
            name = title[len("საქართველოს "):] if title.startswith("საქართველოს ") else title
            gen = name[:-1] + "ის"
            pats = [re.escape(self._stem(gen)).replace(r"\ ", r"\s+")]
            return {"law_gen": gen, "search_name": gen, "name_patterns": pats,
                    "in_context": False, "precision": "low"}
        if "ორგანული" in dtype:
            kind = "საქართველოს ორგანული კანონის"
        elif "კონსტიტუციური" in dtype:
            kind = "საქართველოს კონსტიტუციური კანონის"
        else:
            kind = "საქართველოს კანონის"
        name = title
        return {"law_gen": f"„{name}“ {kind}", "search_name": name,
                "name_patterns": [re.escape(name).replace(r"\ ", r"\s+")],
                "in_context": False, "precision": "low", "doc_type": dtype or None}

    @staticmethod
    def _article_regex(key: str) -> "re.Pattern":
        """Matches how decisions cite article `key`: 361-ე მუხლ, მე-5 მუხლ, პირველი მუხლ, 151¹ მუხლ."""
        number, _, sup = key.partition("^")
        n = int(number)
        if sup:
            sups = "".join("⁰¹²³⁴⁵⁶⁷⁸⁹"[int(c)] for c in sup)
            num = rf"{number}(?:{re.escape(sups)}|\^{sup}|\({sup}\)|\s{sup}(?!\d))"
        else:
            num = rf"(?:მე[-‐‑–—])?{number}(?![\d⁰-⁹])"
            if n == 1:
                num = rf"(?:პირველი|1[-‐‑–—]ლი|{num})"
        return re.compile(rf"(?<![\d.\w]){num}(?:\s*[-‐‑–—]\s*(?:ე|ლი))?\s*მუხლ", re.IGNORECASE)

    @staticmethod
    def _mention(text: str, art_re, name_re, window: int = 150) -> str:
        """The first place the article citation stands within `window` chars of the law name."""
        for m in art_re.finditer(text):
            lo, hi = max(0, m.start() - window), min(len(text), m.end() + window)
            if name_re.search(text[lo:hi]):
                snippet = " ".join(text[max(0, m.start() - 80):m.end() + 80].split())
                return snippet
        return ""

    @staticmethod
    def _is_rate_limited(res) -> bool:
        if not isinstance(res, dict) or "error" not in res:
            return False
        err = str(res.get("error"))
        return res.get("error_code") == "rate_limited" or "429" in err or "Too Many Requests" in err

    def _sleep(self, seconds: float):
        time.sleep(seconds)

    def _call(self, fn, *args, **kw):
        """Call a search; on HTTP 429 back off (BACKOFF_SECONDS) and retry, at most twice."""
        delays = list(self.BACKOFF_SECONDS)
        while True:
            res = fn(*args, **kw)
            if not self._is_rate_limited(res) or not delays:
                return res
            wait = delays.pop(0)
            ra = res.get("retry_after_seconds")
            if isinstance(ra, (int, float)):
                if ra > self.MAX_RETRY_AFTER:
                    return res          # the site asks for a long pause: report, do not hang
                wait = max(wait, ra)
            self._sleep(wait)

    def _verify_hits(self, items: list, fetch, art_re, name_re, limit: int) -> dict:
        """Fetch the text of the top `limit` hits and keep those that really cite the article."""
        kept, dropped, errors, checked = [], [], 0, 0
        for it in items[:limit]:
            checked += 1
            doc = fetch(it)
            if not isinstance(doc, dict) or "error" in doc:
                errors += 1
                kept.append(dict(it, verified=None,
                                 verify_error=(doc or {}).get("error", "no text")
                                 if isinstance(doc, dict) else "no text"))
                continue
            mention = self._mention(doc.get("text", ""), art_re, name_re)
            if mention:
                kept.append(dict(it, verified=True, mention=mention))
            else:
                dropped.append(it.get("id"))
        return {"items": kept, "checked": checked,
                "verified_mentions": sum(1 for k in kept if k.get("verified")),
                "unverified_dropped": len(dropped), "unverified_ids": dropped,
                "verify_errors": errors}

    def research_article(self, article: str, law: str = "", doc_id: int = 0,
                         as_of_date: str = "", max_results: int = 5,
                         verify_hits: bool = True) -> dict:
        """
        One article + the court practice that cites it, strongest authority first.

        Searches the Constitutional Court (intext), the Supreme Court (full text,
        chamber chosen by the law), and common courts (ecd full text) for the
        Georgian citation "<law genitive> <N>-ე მუხლ" — for laws outside LAW_CONTEXT the
        formal form „<title>“ საქართველოს [ორგანული ]კანონის <N>-ე მუხლ.

        Constitutional Court and ecd hits are VERIFIED: the text of the top `max_results`
        hits is fetched and kept only if the article citation stands within ~150 characters
        of the law's name (verify_hits=False skips this).

        Returns:
            {"article": {...get_article...}, "search_phrase", "practice": [
               {"court", "authority_level", "total", "items", "precision",
                + per court: Constitutional: total_is_page_cap; Supreme: total_approximate;
                  verified courts: checked, verified_mentions, unverified_dropped,
                  unverified_ids, verify_errors}],
             "partial": bool, "missing_sources": [{"source", "reason", "rate_limited"}],
             "notes": [...]}
            A source that failed (HTTP 429 after two back-offs, outage, block) is NEVER silently
            dropped: it is listed in missing_sources and partial is true.
        """
        art = self.matsne.get_article(article, law=law, doc_id=doc_id, as_of_date=as_of_date)
        if "error" in art:
            return {"error": art["error"], "article": art}
        doc_id = art["doc_id"]
        max_results = max(1, int(max_results or 5))
        phrase = article_phrase(art["article"])
        _, palatas = self.LAW_CONTEXT.get(doc_id, (None, [0, 1, 2]))
        cite = self._citation_form(art, doc_id)
        law_gen = cite["law_gen"]
        full_phrase = f"{law_gen} {phrase}".strip()
        low = cite["precision"] == "low"
        art_re = self._article_regex(art["article"])
        name_re = re.compile("|".join(cite["name_patterns"]), re.IGNORECASE)
        practice, notes, missing = [], [], []

        def miss(source: str, res: dict):
            missing.append({"source": source, "reason": res.get("error"),
                            "rate_limited": self._is_rate_limited(res)})

        def verified_block(stats: dict) -> dict:
            return {k: stats[k] for k in ("checked", "verified_mentions", "unverified_dropped",
                                          "unverified_ids", "verify_errors")}

        # Constitutional Court ------------------------------------------------
        # loose full-text search on purpose: the site's exact-phrase mode matches whole words
        # only ("მუხლ" would miss "მუხლის") and found 0 acts where the loose search found the 2
        # real ones; the hits are verified below instead
        cc = self._call(self.constcourt.search_acts, intext=full_phrase)
        if "error" in cc:
            miss("constitutional", cc)
            notes.append(f"constitutional: {cc['error']}")
        else:
            hits = cc.get("items", [])
            entry = {"court": "საკონსტიტუციო სასამართლო", "authority_level": 6,
                     "total": cc.get("count", 0), "precision": cite["precision"],
                     "total_is_page_cap": bool(cc.get("has_more")) or
                     cc.get("count", 0) >= (cc.get("quantity") or 20)}
            if cc.get("total_estimate"):
                entry["total_estimate"] = cc["total_estimate"]
            if verify_hits:
                stats = self._verify_hits(
                    hits, lambda it: self.constcourt.get_act(it["id"]), art_re, name_re, max_results)
                entry.update(items=stats["items"], **verified_block(stats))
            else:
                entry["items"] = hits[:max_results]
            practice.append(entry)
            if entry["total_is_page_cap"]:
                notes.append("constitutional: `total` is one result page (the site's page cap), "
                             "not a count of all matching acts.")

        # Supreme Court -------------------------------------------------------
        for palata in palatas:
            sc = self._call(self.supreme.search_cases, palata=palata,
                            texts=[phrase, cite["search_name"]])
            if "error" in sc:
                miss(f"supreme (palata {palata})", sc)
                notes.append(f"supreme palata {palata}: {sc['error']}")
                continue
            practice.append({"court": f"უზენაესი სასამართლო — {sc.get('chamber', palata)}",
                             "authority_level": 4, "total": sc.get("total", 0),
                             "total_approximate": True, "precision": cite["precision"],
                             "items": sc.get("cases", [])[:max_results]})
        if any(p.get("total_approximate") for p in practice):
            notes.append("supreme: the search ANDs two independent substrings (the article "
                         "citation and the law name, anywhere in the decision) and does not match "
                         "abbreviations such as სკ-ის / სსკ-ის, so `total` is approximate — it can "
                         "include decisions citing the same article number of another law, and "
                         "miss abbreviated citations.")

        # common courts (ecd) ---------------------------------------------------
        # ecd matches multi-word texts as whole-word phrases, so search_article ORs
        # the case forms (მუხლის/მუხლით/მუხლი…) and, for the Criminal / Administrative
        # Offences Code, the article's litigation-type classifier ids. For laws
        # outside LAW_CONTEXT the title is not in the genitive, so require it only
        # to co-occur with the article citation instead of preceding it.
        ecd = self._call(self.ecd.search_article, art["article"],
                         law=cite["search_name"], take=max_results,
                         mode="auto" if cite["in_context"] else "cooccur")
        if "error" in ecd:
            miss("ecd", ecd)
            notes.append(f"common courts: {ecd['error']}")
        else:
            hits = sorted(ecd.get("items", []), key=lambda i: -(i.get("authority_level") or 0))
            entry = {"court": "საერთო სასამართლოები (ecd.court.ge)",
                     "authority_level": max((i.get("authority_level") or 0 for i in hits), default=2),
                     "total": ecd.get("total", 0), "total_exact": ecd.get("total_exact"),
                     "search_mode": ecd.get("search_mode"), "precision": cite["precision"]}
            if verify_hits:
                stats = self._verify_hits(
                    hits, lambda it: self.ecd.get_decision(it["id"], it["instance_id"]),
                    art_re, name_re, max_results)
                entry.update(items=stats["items"], **verified_block(stats))
            else:
                entry["items"] = hits
            practice.append(entry)
            notes.append("ecd.court.ge only holds decisions dated 2018-01 … 2020-04; "
                         "its total is a lower bound unless total_exact.")

        practice.sort(key=lambda p: -p["authority_level"])
        if low:
            notes.append(f"This law is not one of the core codes, so decisions are matched on its "
                         f"title only (“{cite['search_name']}”): precision is LOW — rely on "
                         "`verified_mentions` / `mention`, and read every decision before citing it.")
        if verify_hits:
            notes.append("Constitutional Court and ecd hits were fetched and kept only when the "
                         "article citation stands within ~150 characters of the law's name; "
                         "dropped ids are in `unverified_ids` (a decision may still cite the "
                         "article as “ამავე კოდექსის …” — the same code).")
        notes.append("ECHR (authority 7) is NOT searched here: a Georgian article number is not "
                     "a HUDOC concept. Search the Convention case-law with echr_search "
                     "(e.g. by Convention article or by keywords).")
        notes.append("Grand Chamber decisions (authority 5) are PDFs without text search — "
                     "check supreme_grand_chamber, esp. category 'norms'.")
        notes.append("Full-text hits mention the article; read each decision before relying on it "
                     "(it may cite the article only in passing).")
        if missing:
            notes.append("PARTIAL RESULT: " + "; ".join(
                f"{m['source']} unavailable ({'rate limited' if m['rate_limited'] else 'error'})"
                for m in missing) + " — see missing_sources; retry later for the complete picture.")
        return {"article": art, "search_phrase": full_phrase, "practice": practice,
                "partial": bool(missing), "missing_sources": missing, "notes": notes}


# ── CLI Test ───────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    from matsne_api import MatsneAPI
    from court_api import EcdCourtAPI, SupremeCourtAPI
    from higher_courts_api import ConstitutionalCourtAPI, EchrAPI

    r = LegalResearch(MatsneAPI(), EcdCourtAPI(), SupremeCourtAPI(),
                      ConstitutionalCourtAPI(), EchrAPI())

    print("=" * 60)
    print("LEGAL RESEARCH — TEST")
    print("=" * 60)

    print("\nCitation phrases:", [article_phrase(k) for k in ("1", "5", "20", "40", "361", "1507^1")])

    print("\nVerify quotes against Civil Code art. 361 (part 2):")
    base = dict(source="matsne", law="სამოქალაქო კოდექსი", article="361")
    for q in ("ვალდებულება უნდა შესრულდეს ჯეროვნად, კეთილსინდისიერად, დათქმულ დროსა და ადგილას",
              "„ვალდებულება უნდა შესრულდეს ჯეროვნად, კეთილსინდისიერად, დათქმულ დროსა და ადგილას“",
              "ვალდებულება არ უნდა შესრულდეს ჯეროვნად, კეთილსინდისიერად, დათქმულ დროსა და ადგილას",
              "მოვალე პასუხს აგებს კრედიტორის წინაშე ნებისმიერი ზიანისთვის"):
        v = r.verify_citation(q, **base)
        print(f"  {v['verdict']:>9} ({v.get('similarity')}) diffs={v.get('critical_differences')} <- {q[:50]}")

    print("\nRegression: CPC 369 deadline altered 14 -> 44 days must be a mismatch:")
    v = r.verify_citation("სააპელაციო საჩივრის შეტანის ვადაა 44 დღე", source="matsne",
                          law="სამოქალაქო საპროცესო კოდექსი", article="369")
    print(f"  {v['verdict']} differences={v.get('differences')}")
    assert v["verdict"] == "mismatch", v

    print("\nBatch verify (one fetch, 3 quotes):")
    b = r.verify_citations(["სააპელაციო საჩივრის შეტანის ვადაა 14 დღე",
                            "სააპელაციო საჩივრის შეტანის ვადაა 15 დღე",
                            "ვადის გაგრძელება დაუშვებელია"], source="matsne",
                           law="სამოქალაქო საპროცესო კოდექსი", article="369")
    print(f"  summary={b.get('summary')}")

    print("\nMissing ids are rejected before any request:")
    v = r.verify_citation("ზოგიერთი საკმარისად გრძელი ციტატა", source="constitutional")
    print(f"  {v}")

    print("\nResearch Civil Code art. 361:")
    res = r.research_article("361", law="სამოქალაქო კოდექსი", max_results=2)
    print(f"  Phrase: {res.get('search_phrase')}")
    for p in res.get("practice", []):
        print(f"  [{p['authority_level']}] {p['court']}: {p['total']} hits, "
              f"verified={p.get('verified_mentions')}/{p.get('checked')}")
    print(f"  partial={res.get('partial')} missing_sources={res.get('missing_sources')}")
    for n in res.get("notes", []):
        print(f"  note: {n}")

    print("\nResearch outside the core codes (Public Service law art. 5):")
    res = r.research_article("5", law="საჯარო სამსახურის შესახებ", max_results=3)
    print(f"  Phrase: {res.get('search_phrase')}")
    for p in res.get("practice", []):
        print(f"  [{p['authority_level']}] {p['court']}: total={p['total']} "
              f"page_cap={p.get('total_is_page_cap')} verified={p.get('verified_mentions')}/"
              f"{p.get('checked')} dropped={p.get('unverified_dropped')} precision={p.get('precision')}")
    print(f"  partial={res.get('partial')} missing_sources={res.get('missing_sources')}")
    for n in res.get("notes", []):
        print(f"  note: {n}")

    print("\nResearch test complete!")
