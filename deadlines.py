#!/usr/bin/env python3
"""
deadlines.py — procedural-deadline helper for Georgian law (SAFE mode)
======================================================================
Computes procedural deadlines (appeal, cassation, private complaint, default
judgment objection, administrative lawsuits/complaints, criminal appeals,
limitation periods...) WITHOUT hardcoding any number of days or months.

How it stays safe:
  * The module stores only a map  procedure → (law doc_id, article, part).
    The period itself ("14 დღე", "ერთი თვის", "1 კვირის", "ათ წელს") is read
    live from matsne.gov.ge, from the version of the law in force on the date
    of the triggering event, and the exact sentence it came from is quoted.
  * Counting rules (when counting starts, how months end, what happens when
    the last day is a holiday/rest day) are also read live from the codes and
    checked with a regex. If the wording changed, nothing is computed.
  * Public holidays come live from Labour Code art. 30 (fixed dates parsed
    from the text + Orthodox Easter days computed as the article lists them).
  * Ambiguous extraction → no date; the article text is returned instead.
  * Every result carries a `warning` the agent must relay to the user.

Zero dependencies (stdlib only) — reuses MatsneAPI from matsne_api.py.

Usage:
    from deadlines import DeadlineCalculator
    dc = DeadlineCalculator()
    dc.list_procedures()
    dc.get_deadline_rule("civil_appeal")
    dc.calculate_deadline("civil_appeal", "2026-03-27")
    dc.calculate_custom("2026-03-27", 30, "days", regime="civil_code")
"""

import calendar
import re
import sys
import time
from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from matsne_api import MatsneAPI

# ── Warning carried by every result ─────────────────────────────

WARNING = {
    "ka": ("ყურადღება: ეს არის ავტომატური გამოთვლა ციტირებული ნორმის საფუძველზე და არა "
           "იურიდიული კონსულტაცია. აუცილებლად გადაამოწმეთ: ვადის ათვლის დაწყების თარიღი "
           "(დასაბუთებული გადაწყვეტილების/აქტის ჩაბარება, გამოცხადება ან გაცნობა), სპეციალური "
           "ნორმები და გამონაკლისები, ვადის შეჩერება/აღდგენა/გაგრძელება, მთავრობის მიერ დამატებით "
           "გამოცხადებული უქმე დღეები და ნორმის რედაქცია მოვლენის დღეს. გაშვებული საპროცესო ვადა "
           "ხშირად არ აღდგება — საჩივარი წარადგინეთ ვადის ბოლო დღემდე ადრე და მიმართეთ "
           "კომპეტენტურ სასამართლოს ან ადვოკატს."),
    "en": ("WARNING: this is an automated calculation from the cited norm, not legal advice. "
           "Verify: the start date (delivery/announcement/receipt of the reasoned decision or act), "
           "special rules and exceptions, suspension/restoration/extension of the term, any extra "
           "public holidays declared by the Government, and which version of the law applied on the "
           "event date. A missed procedural deadline is often irreversible — file well before the "
           "last day and consult the competent court or a lawyer."),
    "agent_instruction": ("Relay this warning to the user together with the date, quote the cited "
                          "sentence and give the article URL. Never present the date as certain."),
}

# ── Georgian number words (stems, case endings optional) ────────

_UNIT_STEMS = {1: "ერთ", 2: "ორ", 3: "სამ", 4: "ოთხ", 5: "ხუთ", 6: "ექვს", 7: "შვიდ",
               8: "რვა", 9: "ცხრა", 10: "ათ", 11: "თერთმეტ", 12: "თორმეტ", 13: "ცამეტ",
               14: "თოთხმეტ", 15: "თხუთმეტ", 16: "თექვსმეტ", 17: "ჩვიდმეტ", 18: "თვრამეტ",
               19: "ცხრამეტ"}
_TENS_STEMS = {20: "ოც", 40: "ორმოც", 60: "სამოც", 80: "ოთხმოც"}


def _build_number_words() -> dict:
    """Stem → value for 1..100 (vigesimal: ოცდაათი = 20+10, ორმოცდახუთი = 40+5)."""
    words = {stem: n for n, stem in _UNIT_STEMS.items()}
    for tens, stem in _TENS_STEMS.items():
        words[stem] = tens
        for n, unit in _UNIT_STEMS.items():
            words[f"{stem}და{unit}"] = tens + n
    words["ას"] = 100
    return words


_NUMBER_WORDS = _build_number_words()
_NUM_ALT = "|".join(sorted(map(re.escape, _NUMBER_WORDS), key=len, reverse=True))
# "14 დღე", "ერთი თვის", "10-დღიანი", "ათდღიანი", "5 კალენდარულ დღეს", "1 კვირის", "ათ წელს"
_PERIOD_RE = re.compile(
    r'(?<![\w⁰¹²³⁴⁵⁶⁷⁸⁹])(?P<num>\d{1,4}|(?:' + _NUM_ALT + r')ი?)'
    r'(?:\s*-\s*|\s+|)'
    r'(?P<adj>(?:კალენდარულ|სამუშაო)\w*\s+)?'
    r'(?P<unit>დღე-ღამ|დღ|კვირ|თვ|წელიწად|წელ|წლ)\w*')
_UNIT_MAP = {"დღე-ღამ": "days", "დღ": "days", "კვირ": "weeks", "თვ": "months",
             "წელიწად": "years", "წელ": "years", "წლ": "years"}
_UNIT_ALIASES = {"day": "days", "days": "days", "d": "days", "week": "weeks", "weeks": "weeks",
                 "w": "weeks", "month": "months", "months": "months", "m": "months",
                 "year": "years", "years": "years", "y": "years",
                 "working_days": "working_days", "working_day": "working_days"}

# Amendment-history lines appended under each article on matsne
_HISTORY_LINE = re.compile(r'^(?:საქართველოს\s+\d{4}\s+წლის|სსმ\s)')

_GE_MONTHS = {"იანვარ": 1, "თებერვალ": 2, "მარტ": 3, "აპრილ": 4, "მაის": 5, "ივნის": 6,
              "ივლის": 7, "აგვისტო": 8, "სექტემბერ": 9, "ოქტომბერ": 10, "ნოემბერ": 11,
              "დეკემბერ": 12}
_GE_WEEKDAYS = ["ორშაბათი", "სამშაბათი", "ოთხშაბათი", "ხუთშაბათი", "პარასკევი", "შაბათი", "კვირა"]
_EN_WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

# ── Law ids (matsne document ids) ───────────────────────────────

CPC, APC, GAC, CRPC, CC, LABOUR = 29962, 16492, 16270, 90034, 31702, 1155567
TAX, ARB = 1043717, 89284  # Tax Code; Law on Arbitration (არბიტრაჟის შესახებ)
LAW_NAMES = {
    TAX: "საქართველოს საგადასახადო კოდექსი (Tax Code)",
    ARB: "საქართველოს კანონი „არბიტრაჟის შესახებ“ (Law on Arbitration)",
    CPC: "საქართველოს სამოქალაქო საპროცესო კოდექსი (Civil Procedure Code)",
    APC: "საქართველოს ადმინისტრაციული საპროცესო კოდექსი (Administrative Procedure Code)",
    GAC: "საქართველოს ზოგადი ადმინისტრაციული კოდექსი (General Administrative Code)",
    CRPC: "საქართველოს სისხლის სამართლის საპროცესო კოდექსი (Criminal Procedure Code)",
    CC: "საქართველოს სამოქალაქო კოდექსი (Civil Code)",
    LABOUR: "საქართველოს შრომის კოდექსი (Labour Code)",
}

# ── Counting regimes: which live norms govern the arithmetic ────
# Each rule: (doc_id, article, part, regex that must match the live text, role).
# The regex is a tripwire: if the legislature rewords the rule, computation stops.

_CPC_RULES = [
    (CPC, "60", 2, r"მომდევნო\s+დღიდან", "start: counting begins on the day after the triggering event"),
    (CPC, "61", 1, r"შესაბამის\s+თვესა\s+და\s+რიცხვში.*უკანასკნელ\s+დღეს",
     "months: end on the same-numbered day of the last month, or that month's last day"),
    (CPC, "61", 2, r"უქმე\s+და\s+დასვენების\s+დღეს.*მომდევნო\s+პირველი\s+სამუშაო\s+დღე",
     "end on a holiday/rest day → next working day"),
    (CPC, "61", 3, r"ოცდაოთხ\s+საათამდე", "the act may be done until 24:00 of the last day (incl. by post)"),
]
_CC_RULES = [
    (CC, "121", None, r"კანონებში", "scope: Civil Code term rules apply to terms set in laws"),
    (CC, "122", None, r"არ\s+მიეთვლება\s+ის\s+დღე", "start: the day of the event is not counted"),
    (CC, "123", None, r"შეესაბამება\s+მოვლენის\s+დადგომის\s+დღეს.*ბოლო\s+დღის",
     "weeks/months/years: end on the corresponding day, or the month's last day"),
    (CC, "127", None, r"მომდევნო\s+სამუშაო\s+დღე", "end on a non-working day → next working day"),
]
REGIMES = {
    "civil_procedure": {
        "description": "CPC arts. 60–61: start next day; month → same day number; "
                       "last day on holiday/rest day → next working day",
        "rules": _CPC_RULES, "count": "calendar", "shift": True,
    },
    "administrative_procedure": {
        "description": "APC art. 1(2) applies the CPC, so CPC arts. 60–61 govern the counting",
        "rules": [(APC, "1", 2, r"სამოქალაქო\s+საპროცესო\s+კოდექსის\s+დებულებანი",
                   "APC refers to the CPC for anything it does not regulate")] + _CPC_RULES,
        "count": "calendar", "shift": True,
    },
    "criminal_procedure": {
        "description": "CrPC art. 86: start day not counted; non-working days INCLUDED; no shift",
        "rules": [
            (CRPC, "86", 1, r"მხედველობაში\s+არ\s+მიიღება\s+ის\s+დღე-ღამე",
             "start: the day the term begins is not counted"),
            (CRPC, "86", 2, r"შედის\s+არასამუშაო\s+დროც", "non-working days and holidays are included (no shift)"),
            (CRPC, "86", 3, r"ბოლო\s+თვის\s+შესაბამის\s+რიცხვში",
             "months: end on the corresponding day, or that month's last day"),
        ],
        "count": "calendar", "shift": False,
    },
    "general_administrative": {
        "description": "GAC art. 15: holidays and rest days are not counted; start/end per Civil Code "
                       "arts. 121–123 (CC applies to terms set in laws)",
        "rules": [(GAC, "15", None, r"უქმე\s+და\s+დასვენების\s+დღეები\s+არ\s+ჩაითვლება",
                   "holidays and rest days are not counted")] + _CC_RULES[:3],
        "count": "working", "shift": True,
    },
    "civil_code": {
        "description": "Civil Code arts. 121–127: start next day; corresponding day; "
                       "non-working last day → next working day",
        "rules": _CC_RULES, "count": "calendar", "shift": True,
    },
    "tax_code": {
        "description": "Tax Code art. 3: start next day; days are calendar days unless stated; "
                       "last day on a non-working day → next working day (periods in days only)",
        "rules": [
            (TAX, "3", 2, r"ვადის\s+ათვლა\s+იწყება.*მომდევნო\s+დღიდან",
             "start: counting begins on the day after the triggering action"),
            (TAX, "3", 2, r"თუ\s+არ\s+არის\s+მითითებული,\s+დღე\s+არის\s+კალენდარული",
             "unless stated otherwise a day is a calendar day"),
            (TAX, "3", 6, r"არასამუშაო\s+დღეს.*შემდეგი\s+სამუშაო\s+დღის",
             "last day on a non-working day → extended to the end of the next working day"),
        ],
        "count": "calendar", "shift": True, "units": ("days",),
    },
    "arbitration_law": {
        "description": "Law on Arbitration art. 7: start the day after the event; last day on a "
                       "holiday/rest day → next working day (periods in days only)",
        "rules": [
            (ARB, "7", 1, r"შემდგომი\s+დღიდან", "start: counting begins on the day after the event"),
            (ARB, "7", 2, r"უქმე\s+ან\s+დასვენების\s+დღეს.*მომდევნო\s+პირველი\s+სამუშაო\s+დღე",
             "last day on a holiday/rest day → next working day"),
        ],
        "count": "calendar", "shift": True, "units": ("days",),
    },
}

# calculate_custom bounds (per unit). Longer than any real procedural term; stops absurd input
# and keeps date arithmetic far from datetime's year limits.
MAX_PERIOD = {"days": 36500, "weeks": 5200, "months": 1200, "years": 100, "working_days": 10000}
YEAR_RANGE = (1900, 2099)  # accepted years for input dates and holidays(year=...)

# Shown in every special-chapter warning: where the live check reads the shorter terms from.
_SPECIAL_CHAPTER_NORMS = [(APC, "21^106", 1, "appeal"), (APC, "21^107", 1, "private complaint")]

# ── Procedure map — NO durations here, only where to read them ──
# near: regex that must precede the wanted period in the same sentence (when an
#       article names several periods); related: extra norms quoted for the start rule.

PROCEDURES = {
    "civil_appeal": {
        "name_ka": "სააპელაციო საჩივარი (სამოქალაქო საქმე)",
        "name_en": "Civil appeal (to the Court of Appeals)",
        "doc_id": CPC, "article": "369", "part": 1, "regime": "civil_procedure",
        "start_hint": "delivery of the reasoned decision (or its announcement if present; CPC 259¹ deemed delivery)",
        "related": [(CPC, "369", 2), (CPC, "259^1", 1), (CPC, "59", 4)],
    },
    "civil_cassation": {
        "name_ka": "საკასაციო საჩივარი (სამოქალაქო საქმე)",
        "name_en": "Civil cassation complaint (to the Supreme Court)",
        "doc_id": CPC, "article": "397", "part": 1, "regime": "civil_procedure",
        "start_hint": "delivery of the appellate decision (or announcement of the reasoned decision if present)",
        "related": [(CPC, "397", 2), (CPC, "259^1", 1), (CPC, "59", 4)],
    },
    "civil_private_complaint": {
        "name_ka": "კერძო საჩივარი (სამოქალაქო საქმე)",
        "name_en": "Private complaint against a court ruling (განჩინება), civil",
        "doc_id": CPC, "article": "416", "part": None, "regime": "civil_procedure",
        "start_hint": "delivery of the ruling, or its announcement if the complainant attended",
        "related": [(CPC, "59", 4)],
    },
    "civil_default_judgment_objection": {
        "name_ka": "დაუსწრებელი გადაწყვეტილების გასაჩივრება",
        "name_en": "Objection to a default judgment (to the same court)",
        "doc_id": CPC, "article": "237", "part": None, "regime": "civil_procedure",
        "start_hint": "service of the default judgment copy under CPC arts. 70–78",
        "related": [(CPC, "236", None)],
    },
    "admin_court_appeal": {
        "name_ka": "სააპელაციო საჩივარი (ადმინისტრაციული საქმე)",
        "name_en": "Appeal in an administrative case (CPC rule via APC art. 1(2))",
        "doc_id": CPC, "article": "369", "part": 1, "regime": "administrative_procedure",
        "start_hint": "delivery of the reasoned decision; runs only if the act explained the appeal (APC 12)",
        "related": [(APC, "12", 1), (APC, "12", 2), (CPC, "259^1", 1)],
    },
    "admin_court_cassation": {
        "name_ka": "საკასაციო საჩივარი (ადმინისტრაციული საქმე)",
        "name_en": "Cassation in an administrative case (CPC rule via APC art. 1(2))",
        "doc_id": CPC, "article": "397", "part": 1, "regime": "administrative_procedure",
        "start_hint": "delivery of the appellate decision; runs only if the act explained the appeal (APC 12)",
        "related": [(APC, "12", 1), (APC, "12", 2), (APC, "34", 1)],
    },
    "admin_court_private_complaint": {
        "name_ka": "კერძო საჩივარი (ადმინისტრაციული საქმე)",
        "name_en": "Private complaint in an administrative case (CPC rule via APC art. 1(2)); "
                   "special chapters of the APC may set shorter terms",
        "doc_id": CPC, "article": "416", "part": None, "regime": "administrative_procedure",
        "start_hint": "delivery/announcement of the ruling; check APC special chapters",
        "related": [(APC, "12", 1)],
    },
    "admin_appeal_unexplained": {
        "name_ka": "გასაჩივრება, როცა გასაჩივრების წესი არ განემარტა (ადმ. სამართალწარმოება)",
        "name_en": "Appeal when the court act did not explain how to appeal (APC art. 12(2))",
        "doc_id": APC, "article": "12", "part": 2, "regime": "administrative_procedure",
        "start_hint": "the date the court act was issued (გამოტანა)",
        "related": [(APC, "12", 1)],
    },
    "admin_lawsuit_individual_act": {
        "name_ka": "სარჩელი ინდივიდუალური ადმინისტრაციულ-სამართლებრივი აქტის ბათილად ცნობაზე",
        "name_en": "Lawsuit to annul an individual administrative act (or complaint decision)",
        "doc_id": APC, "article": "22", "part": 3, "regime": "administrative_procedure",
        "near": r"ინდივიდუალური\s+ადმინისტრაციულ",
        "start_hint": "acquaintance with the act / complaint decision, or expiry of the complaint-decision term",
        "related": [(GAC, "180", 1)],
    },
    "admin_lawsuit_normative_act": {
        "name_ka": "სარჩელი ნორმატიული აქტის თაობაზე",
        "name_en": "Lawsuit against a normative administrative act",
        "doc_id": APC, "article": "22", "part": 3, "regime": "administrative_procedure",
        "near": r"ნორმატიული\s+აქტის",
        "start_hint": "the day direct damage was caused",
        "related": [],
    },
    "admin_lawsuit_refusal_to_issue": {
        "name_ka": "სარჩელი ადმინისტრაციულ-სამართლებრივი აქტის გამოცემის თაობაზე",
        "name_en": "Lawsuit compelling issuance of an administrative act (after refusal)",
        "doc_id": APC, "article": "23", "part": 3, "regime": "administrative_procedure",
        "start_hint": "receipt of the refusal (missed issuance term = refusal, GAC art. 177(2))",
        "related": [(GAC, "177", 2)],
    },
    "gac_complaint_act": {
        "name_ka": "ადმინისტრაციული საჩივარი ადმინისტრაციულ-სამართლებრივ აქტზე",
        "name_en": "Administrative complaint against an administrative act (GAC)",
        "doc_id": GAC, "article": "180", "part": 1, "regime": "general_administrative",
        "start_hint": "publication of the act or official acquaintance with it",
        "related": [(GAC, "180", 4)],
    },
    "gac_complaint_action": {
        "name_ka": "ადმინისტრაციული საჩივარი ადმინისტრაციული ორგანოს ქმედებაზე",
        "name_en": "Administrative complaint against an action of an administrative body (GAC)",
        "doc_id": GAC, "article": "180", "part": 2, "regime": "general_administrative",
        "start_hint": "the day the party learned of the action/inaction",
        "related": [(GAC, "180", 4)],
    },
    "criminal_appeal": {
        "name_ka": "სააპელაციო საჩივარი (სისხლის სამართლის საქმე)",
        "name_en": "Criminal appeal against a first-instance verdict",
        "doc_id": CRPC, "article": "293", "part": 1, "regime": "criminal_procedure",
        "start_hint": "announcement (გამოცხადება) of the verdict",
        "related": [(CRPC, "87", 1), (CRPC, "89", 1)],
    },
    "criminal_cassation": {
        "name_ka": "საკასაციო საჩივარი (სისხლის სამართლის საქმე)",
        "name_en": "Criminal cassation complaint against an appellate verdict",
        "doc_id": CRPC, "article": "302", "part": 1, "regime": "criminal_procedure",
        "start_hint": "announcement (გამოცხადება) of the appellate verdict",
        "related": [(CRPC, "87", 1), (CRPC, "89", 1)],
    },
    "criminal_restore_term_motion": {
        "name_ka": "გაცდენილი ვადის აღდგენის შუამდგომლობა (სისხლის სამართლის პროცესი)",
        "name_en": "Motion to restore a missed term (criminal procedure)",
        "doc_id": CRPC, "article": "89", "part": 2, "regime": "criminal_procedure",
        "near": r"საპატიო\s+მიზეზის\s+აღმოფხვრიდან",
        "start_hint": "the day the valid reason for missing the term ceased",
        "related": [(CRPC, "89", 1)],
    },
    "labour_dismissal_lawsuit": {
        "name_ka": "შრომითი ხელშეკრულების შეწყვეტის გასაჩივრება სასამართლოში",
        "name_en": "Court challenge of a dismissal (after the employer's written reasons)",
        "doc_id": LABOUR, "article": "48", "part": 6, "regime": "civil_code",
        "near": r"დასაბუთების\s+მიღებიდან",
        "start_hint": "receipt of the employer's written reasons (if none within the term: art. 48(7))",
        "related": [(LABOUR, "48", 7)],
    },
    "labour_dismissal_reasons_request": {
        "name_ka": "შეწყვეტის საფუძვლის წერილობითი დასაბუთების მოთხოვნა",
        "name_en": "Employee's request for written reasons for dismissal",
        "doc_id": LABOUR, "article": "48", "part": 4, "regime": "civil_code",
        "start_hint": "receipt of the employer's termination notice",
        "related": [(LABOUR, "48", 5)],
    },
    "labour_other_claims": {
        "name_ka": "შრომის კოდექსიდან გამომდინარე სხვა სარჩელი",
        "name_en": "Other Labour Code claims (limitation)",
        "doc_id": LABOUR, "article": "74", "part": None, "regime": "civil_code",
        "start_hint": "the day the person learned or should have learned of the violation",
        "related": [],
    },
    "civil_limitation_general": {
        "name_ka": "ხანდაზმულობის საერთო ვადა",
        "name_en": "General limitation period (Civil Code)",
        "doc_id": CC, "article": "128", "part": 3, "regime": "civil_code",
        "start_hint": "the moment the claim arose (CC art. 130)",
        "related": [(CC, "130", 1)],
    },
    "civil_limitation_contract": {
        "name_ka": "სახელშეკრულებო მოთხოვნის ხანდაზმულობა",
        "name_en": "Limitation period for contractual claims",
        "doc_id": CC, "article": "129", "part": 1, "regime": "civil_code",
        "near": r"სახელშეკრულებო\s+მოთხოვნების\s+ხანდაზმულობის",
        "start_hint": "the moment the claim arose (CC art. 130)",
        "related": [(CC, "130", 1)],
    },
    "civil_limitation_contract_immovable": {
        "name_ka": "უძრავ ნივთთან დაკავშირებული სახელშეკრულებო მოთხოვნის ხანდაზმულობა",
        "name_en": "Limitation period for contractual claims concerning immovable property",
        "doc_id": CC, "article": "129", "part": 1, "regime": "civil_code",
        "near": r"უძრავ\s+ნივთებთან",
        "start_hint": "the moment the claim arose (CC art. 130)",
        "related": [(CC, "130", 1)],
    },
    "civil_limitation_tort": {
        "name_ka": "დელიქტით გამოწვეული ზიანის ანაზღაურების მოთხოვნის ხანდაზმულობა",
        "name_en": "Limitation period for damages claims arising from a tort (Civil Code art. 1008)",
        "doc_id": CC, "article": "1008", "part": None, "regime": "civil_code",
        "start_hint": "the moment the injured person learned of the damage or of the person liable "
                      "to compensate it (art. 1008)",
        "related": [],
    },
    "civil_reopening_application": {
        "name_ka": "განცხადება გადაწყვეტილების ბათილად ცნობაზე / ახლად აღმოჩენილ გარემოებათა გამო "
                   "საქმის წარმოების განახლებაზე (სსსკ 426)",
        "name_en": "Application to annul a judgment or to reopen proceedings on newly discovered "
                   "circumstances (general one-month term, CPC art. 426(1); CPC applies in "
                   "administrative cases via APC art. 1(2))",
        "doc_id": CPC, "article": "426", "part": 1, "regime": "civil_procedure",
        "start_hint": "the day the party learned of the grounds for annulment/reopening (CPC 426(2)); "
                      "the 5-year outer limit of 426(4) and its exceptions are quoted in related_norms; "
                      "for ECtHR / UN-committee grounds see the two procedures below",
        "related": [(CPC, "426", 2), (CPC, "426", 4), (CPC, "423", 1)],
    },
    "civil_reopening_echr_judgment": {
        "name_ka": "განცხადება საქმის წარმოების განახლებაზე ადამიანის უფლებათა ევროპული სასამართლოს "
                   "გადაწყვეტილების გამო (სსსკ 426(2¹))",
        "name_en": "Application to reopen civil proceedings after an ECtHR judgment finding a violation "
                   "(CPC art. 426(2¹), 423(1)(ზ))",
        "doc_id": CPC, "article": "426", "part": "2^1", "regime": "civil_procedure",
        "near": r"ევროპული\s+სასამართლოს\s+გადაწყვეტილების",
        "start_hint": "entry into legal force of the ECtHR judgment (decision)",
        "related": [(CPC, "423", 1)],
    },
    "civil_reopening_un_committee_decision": {
        "name_ka": "განცხადება საქმის წარმოების განახლებაზე გაეროს კომიტეტის გადაწყვეტილების გამო "
                   "(სსსკ 426(2¹))",
        "name_en": "Application to reopen civil proceedings after a UN treaty-committee decision finding "
                   "a violation (CPC art. 426(2¹), 423(1)(თ))",
        "doc_id": CPC, "article": "426", "part": "2^1", "regime": "civil_procedure",
        "near": r"კომიტეტის\s+გადაწყვეტილების\s+მიღებიდან",
        "start_hint": "the day the committee decision was adopted (მიღება)",
        "related": [(CPC, "423", 1)],
    },
    "arbitration_award_set_aside": {
        "name_ka": "საჩივარი საარბიტრაჟო გადაწყვეტილების გაუქმების შესახებ (არბიტრაჟის შესახებ კანონი, მუხლი 42)",
        "name_en": "Application to set aside a domestic arbitral award (Law on Arbitration art. 42(3))",
        "doc_id": ARB, "article": "42", "part": 3, "regime": "arbitration_law",
        "start_hint": "delivery of the award to the applicant (or of the decision on a request under "
                      "art. 41 — see the second sentence of art. 42(3))",
        "related": [(ARB, "42", 1)],
    },
    "tax_complaint_dispute_body": {
        "name_ka": "საგადასახადო ორგანოს გადაწყვეტილების გასაჩივრება დავის განმხილველ ორგანოში "
                   "(საგადასახადო კოდექსი, მუხლი 299(4))",
        "name_en": "Complaint against a tax authority decision to the dispute-resolution body "
                   "(Tax Code art. 299(4))",
        "doc_id": TAX, "article": "299", "part": 4, "regime": "tax_code",
        "start_hint": "delivery (ჩაბარება) of the tax authority's decision; late complaints are "
                      "admissible only on the grounds of art. 299(6)–(8) (new circumstances, decision "
                      "not sent)",
        "related": [(TAX, "299", 5), (TAX, "299", 6), (TAX, "299", 8)],
    },
    "tax_appeal_revenue_service_decision": {
        "name_ka": "შემოსავლების სამსახურის გადაწყვეტილების გასაჩივრება დავების განხილვის საბჭოში ან "
                   "სასამართლოში (საგადასახადო კოდექსი, მუხლი 305(1))",
        "name_en": "Appeal of a Revenue Service decision to the Disputes Council or the court "
                   "(Tax Code art. 305(1))",
        "doc_id": TAX, "article": "305", "part": 1, "regime": "tax_code",
        "start_hint": "delivery (ჩაბარება) of the Revenue Service decision",
        "related": [(TAX, "305", 3), (TAX, "305", 4), (TAX, "305", 5)],
    },
    "tax_appeal_disputes_council_decision": {
        "name_ka": "დავების განხილვის საბჭოს გადაწყვეტილების გასაჩივრება სასამართლოში "
                   "(საგადასახადო კოდექსი, მუხლი 305(2))",
        "name_en": "Court appeal of a Disputes Council decision (Tax Code art. 305(2))",
        "doc_id": TAX, "article": "305", "part": 2, "regime": "tax_code",
        "start_hint": "delivery (ჩაბარება) of the Disputes Council decision",
        "related": [(TAX, "305", 3), (TAX, "305", 5)],
    },
}

# Every administrative-court procedure may be displaced by a special APC chapter with shorter terms
# (expedited proceedings: art. 21¹⁰⁶ appeal, 21¹⁰⁷ private complaint, ...). Results carry
# `special_regime_warning`, which quotes those terms live.
for _key, _spec in PROCEDURES.items():
    if _key.startswith("admin_"):
        _spec["special_regime"] = True


def orthodox_easter(year: int) -> date:
    """Orthodox Easter Sunday (Meeus Julian algorithm) converted to the Gregorian calendar."""
    a, b, c = year % 4, year % 7, year % 19
    d = (19 * c + 15) % 30
    e = (2 * a + 4 * b - d + 34) % 7
    month, day = divmod(d + e + 114, 31)
    julian_offset = year // 100 - year // 400 - 2  # 13 days for 1900–2099
    return date(year, month, day + 1) + timedelta(days=julian_offset)


_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y", "%d-%m-%Y")
DATE_FORMATS_HELP = ("YYYY-MM-DD, DD/MM/YYYY, DD.MM.YYYY or DD-MM-YYYY — day first; US-style "
                     "MM/DD/YYYY is NOT accepted (05/06/2026 means 5 June 2026)")


def _parse_input_date(value) -> Optional[date]:
    """date / YYYY-MM-DD / DD/MM/YYYY / DD.MM.YYYY / DD-MM-YYYY → date (None if not a real date)."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(value.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _today() -> date:
    """Today's date in Georgia (UTC+4)."""
    return datetime.now(timezone(timedelta(hours=4))).date()


def _err(message: str, **extra) -> dict:
    """Error dict that always carries the warning."""
    return {"error": message, **extra, "warning": WARNING}


def _date_arg(value, name: str, required: bool = False):
    """
    Validate a user-supplied date. Returns (date | None, error_dict | None).
    Empty value → (None, None) unless `required`. Anything non-empty that is not a real calendar
    date in YEAR_RANGE (junk, US-style order, 2026-02-30...) is an explicit error, never a fallback.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            return None, _err(f"{name} is required — use {DATE_FORMATS_HELP}")
        return None, None
    d = _parse_input_date(value)
    if d is None:
        return None, _err(f"Unrecognized {name} {value!r} — not a valid calendar date. Use {DATE_FORMATS_HELP}")
    if not YEAR_RANGE[0] <= d.year <= YEAR_RANGE[1]:
        return None, _err(f"{name} {value!r} is outside the supported years {YEAR_RANGE[0]}–{YEAR_RANGE[1]}")
    return d, None


def _extra_holidays_arg(items):
    """
    Validate extra_holidays. Returns (set_of_dates, error_dict | None). Every item must parse —
    one bad item rejects the whole call (a silently dropped holiday would move a deadline).
    """
    if items is None:
        return set(), None
    if isinstance(items, (str, bytes)) or not isinstance(items, (list, tuple, set, frozenset)):
        return set(), _err(f"extra_holidays must be a list of dates, got {type(items).__name__}. "
                           f"Accepted formats: {DATE_FORMATS_HELP}")
    out = set()
    for i, item in enumerate(items):
        d = _parse_input_date(item)
        if d is None:
            return set(), _err(f"extra_holidays[{i}] {item!r} is not a valid date — nothing was "
                               f"calculated. Accepted formats: {DATE_FORMATS_HELP}",
                               invalid_item=item if isinstance(item, (str, int, float, bool, type(None))) else repr(item),
                               invalid_index=i)
        if not YEAR_RANGE[0] <= d.year <= YEAR_RANGE[1]:
            return set(), _err(f"extra_holidays[{i}] {item!r} is outside the supported years "
                               f"{YEAR_RANGE[0]}–{YEAR_RANGE[1]}", invalid_index=i)
        out.add(d)
    return out, None


def _period_value_arg(value, unit: str):
    """Validate calculate_custom's value for a normalized unit → (int | None, error_dict | None)."""
    raw = value
    if isinstance(value, bool):
        return None, _err(f"value must be a whole number, got {raw!r}")
    if isinstance(value, float):
        if not value.is_integer():
            return None, _err(f"value must be a whole number, got {raw!r}")
        value = int(value)
    elif isinstance(value, str):
        if not re.fullmatch(r"\s*\d+\s*", value):
            return None, _err(f"value must be a whole number, got {raw!r}")
        value = int(value)
    elif not isinstance(value, int):
        return None, _err(f"value must be a whole number, got {raw!r}")
    if value < 1:
        return None, _err(f"value must be at least 1, got {raw!r}")
    cap = MAX_PERIOD[unit]
    if value > cap:
        return None, _err(f"value {value} is too large for unit {unit!r} (maximum {cap}) — "
                          f"check the period; no real procedural term is this long")
    return value, None


def _add_months(d: date, months: int) -> date:
    """Same day number `months` later; clamps to the month's last day (31 Jan + 1m → 28/29 Feb)."""
    y, m = divmod(d.month - 1 + months, 12)
    y += d.year
    return date(y, m + 1, min(d.day, calendar.monthrange(y, m + 1)[1]))


def _fmt(d: date) -> str:
    return f"{d.isoformat()} ({_EN_WEEKDAYS[d.weekday()]} / {_GE_WEEKDAYS[d.weekday()]})"


# The "current" version of a law changes when matsne publishes an amendment, so anything cached
# for the current text expires; numbered (historical) publications never change.
_CURRENT_TTL = 3600.0


class _CachingMatsne(MatsneAPI):
    """
    MatsneAPI whose view-page fetches are cached (LRU) per (doc_id, publication, lang) and whose
    version lists are cached per document. Entries for the CURRENT text (publication None) and the
    version list expire after an hour so a long-running server notices a new amendment.
    """

    def __init__(self, *args, max_pages: int = 16, **kwargs):
        super().__init__(*args, **kwargs)
        self._pages = OrderedDict()
        self._max_pages = max_pages
        self._page_time = {}
        self._versions = {}

    def get_document_html(self, doc_id: int, publication: Optional[int] = None,
                          lang: Optional[str] = None) -> str:
        key = (int(doc_id), publication, lang or self.lang)
        expired = (publication is None
                   and time.monotonic() - self._page_time.get(key, 0) > _CURRENT_TTL)
        if key in self._pages and expired:
            del self._pages[key]
        if key in self._pages:
            self._pages.move_to_end(key)
            return self._pages[key]
        html = super().get_document_html(doc_id, publication, lang)
        if not self._html_error(html):  # never cache failures / bot blocks
            self._pages[key] = html
            self._page_time[key] = time.monotonic()
            while len(self._pages) > self._max_pages:
                self._pages.popitem(last=False)
        return html

    def list_versions(self, doc_id: int) -> dict:
        hit = self._versions.get(int(doc_id))
        if hit and time.monotonic() - hit[0] <= _CURRENT_TTL:
            return hit[1]
        res = super().list_versions(doc_id)
        if "error" not in res:  # never cache failures
            self._versions[int(doc_id)] = (time.monotonic(), res)
        return res


class DeadlineCalculator:
    """Live, citation-backed procedural deadline calculator for Georgian law."""

    def __init__(self, rate_limit: float = 0.3, weekend_days: tuple = (5, 6)):
        """
        Args:
            rate_limit: Seconds between matsne requests (MatsneAPI default 0.3)
            weekend_days: Weekdays treated as rest days (დასვენების დღე); 5,6 = Sat, Sun.
                The codes refer to "rest days" without naming them; Labour Code art. 24(7)
                only guarantees weekly rest — Saturday/Sunday is the courts' working week.
        """
        self.api = _CachingMatsne(rate_limit=rate_limit)
        self.weekend_days = tuple(weekend_days)
        self._articles = {}
        self._holiday_articles = {}  # publication -> key of the holiday article

    # ── Live norm access ────────────────────────────────────────

    def _article(self, doc_id: int, article: str, part: Optional[int | str], as_of: str) -> dict:
        """
        get_article() with an in-instance cache; adds `body` (text minus history lines).
        Failures are never cached (a transient matsne error must not poison a long-lived server);
        results for the current text (as_of "") expire after an hour.
        """
        key = (doc_id, article, part, as_of)
        hit = self._articles.get(key)
        if hit is not None and (as_of or time.monotonic() - hit[0] <= _CURRENT_TTL):
            return hit[1]
        res = self.api.get_article(article, doc_id=doc_id, part=part, as_of_date=as_of)
        if "error" not in res:
            src = res.get("part_text") if part is not None else res.get("text", "")
            lines = (src or "").split("\n")
            if part is None and lines:
                lines = lines[1:]  # drop "მუხლი N. heading"
            res["body"] = "\n".join(l for l in lines if not _HISTORY_LINE.match(l)).strip()
            if part is not None and not res["body"]:
                res["error"] = res.get("part_error", f"Part {part} not found in article {article}")
        if "error" not in res:
            self._articles[key] = (time.monotonic(), res)
        return res

    @staticmethod
    def _cite(doc_id: int, article: str, part: Optional[int | str]) -> str:
        sup = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")
        art = re.sub(r"\^(\d+)", lambda m: m.group(1).translate(sup), str(article))
        shown = re.sub(r"\^(\d+)", lambda m: m.group(1).translate(sup), str(part)) if part else ""
        return f"{LAW_NAMES.get(doc_id, doc_id)}, მუხლი {art}" + (f", ნაწილი {shown}" if part else "")

    def _quote(self, doc_id: int, article: str, part: Optional[int | str], as_of: str) -> dict:
        res = self._article(doc_id, article, part, as_of)
        out = {"citation": self._cite(doc_id, article, part), "doc_id": doc_id,
               "article": article, "part": part}
        if "error" in res:
            out["error"] = res["error"]
            return out
        out.update(quote=res["body"], url=res.get("url", ""),
                   version_date=res.get("version_date", ""), publication=res.get("publication"))
        if res.get("caveat"):
            out["version_caveat"] = res["caveat"]
        return out

    # ── Period extraction ───────────────────────────────────────

    @staticmethod
    def _sentences(text: str) -> list[str]:
        out = []
        for line in text.split("\n"):
            line = re.sub(r'^\d+[⁰¹²³⁴⁵⁶⁷⁸⁹]*\.\s*', '', line.strip())
            out += [s.strip() for s in re.split(r'(?<=[.;])\s+', line) if s.strip()]
        return out

    @staticmethod
    def _parse_number(raw: str) -> Optional[int]:
        if raw.isdigit():
            return int(raw)
        return _NUMBER_WORDS.get(raw, _NUMBER_WORDS.get(raw[:-1]) if raw.endswith("ი") else None)

    @classmethod
    def find_periods(cls, text: str) -> list[dict]:
        """
        All period expressions in a norm text, with the sentence each sits in.

        Returns:
            [{"value": int, "unit": "days"|"weeks"|"months"|"years", "working_days": bool,
              "calendar_days": bool, "text": matched text, "sentence": str, "pos": int}]
        """
        found = []
        for sentence in cls._sentences(text):
            for m in _PERIOD_RE.finditer(sentence):
                value = cls._parse_number(m.group("num"))
                unit = _UNIT_MAP[m.group("unit")]
                if not value or (unit == "years" and value >= 1000):  # "2015 წლის" is a date
                    continue
                adj = m.group("adj") or ""
                found.append({"value": value, "unit": unit,
                              "working_days": adj.startswith("სამუშაო"),
                              "calendar_days": adj.startswith("კალენდარულ"),
                              "text": m.group(0).strip(), "sentence": sentence, "pos": m.start()})
        return found

    def _extract(self, spec: dict, body: str) -> dict:
        """Pick the one period this procedure refers to, or explain why not."""
        periods = self.find_periods(body)
        if not periods:
            return {"ok": False, "reason": "No period expression found in the norm text"}
        near = spec.get("near")
        if near:
            picks = []
            for sentence in dict.fromkeys(p["sentence"] for p in periods):
                m = re.search(near, sentence)
                if m:
                    after = [p for p in periods if p["sentence"] == sentence and p["pos"] >= m.end()]
                    if after:
                        picks.append(min(after, key=lambda p: p["pos"]))
            distinct = {(p["value"], p["unit"]) for p in picks}
            if len(distinct) != 1:
                return {"ok": False, "candidates": [p["text"] for p in periods],
                        "reason": f"Selector /{near}/ matched {len(distinct)} distinct periods — ambiguous"}
            return {"ok": True, "period": picks[0], "candidates": [p["text"] for p in periods]}
        distinct = {(p["value"], p["unit"], p["working_days"]) for p in periods}
        if len(distinct) > 1:
            return {"ok": False, "candidates": [p["text"] for p in periods],
                    "reason": "The norm names several different periods — ambiguous, not computed"}
        return {"ok": True, "period": periods[0], "candidates": [p["text"] for p in periods]}

    # ── Counting rules and holidays ─────────────────────────────

    def _counting_rules(self, regime: str, as_of: str) -> tuple[list, bool]:
        """Fetch + verify every live rule of a regime. Returns (quotes, all_verified)."""
        quotes, ok = [], True
        for doc_id, article, part, check, role in REGIMES[regime]["rules"]:
            q = self._quote(doc_id, article, part, as_of)
            q["role"] = role
            q["verified"] = "quote" in q and bool(re.search(check, q["quote"], re.S))
            if not q["verified"]:
                ok = False
                q["verification_failed"] = (f"Expected wording /{check}/ not found — the rule may have "
                                            f"changed; arithmetic disabled")
            quotes.append(q)
        return quotes, ok

    # ── Holidays ────────────────────────────────────────────────

    def holidays(self, year: int, as_of_date: str = "") -> dict:
        """
        Public holidays (უქმე დღეები) of a year, parsed live from the Labour Code holiday article
        (art. 30(1) now) + Orthodox Easter days computed as the article lists them.

        Which law version is used:
          * `as_of_date` given -> the Labour Code version in force on that date.
          * otherwise, a PAST year -> the version in force during THAT year (not today's law):
            the versions at 1 January and at 31 December are both read. If the holiday list
            differs between them the result says so (`changed_during_year`: both lists, the
            change date) and `dates` holds only the days that are holidays in BOTH versions;
            the others are in `uncertain_dates`.
          * the current/a future year -> the current version.
        A matsne version date is the amending act's ADOPTION date, not its entry into force
        (carried in `source.version_caveat`).

        Args:
            year: 1900-2099
            as_of_date: YYYY-MM-DD / DD/MM/YYYY / DD.MM.YYYY / DD-MM-YYYY (day first)

        Returns:
            {"year", "easter", "dates": [{date, label}], "source": {...}, "note", "warning", ...}
            or {"error", "warning"} (invalid year/date, or no Labour Code version for that year)
        """
        if isinstance(year, str) and re.fullmatch(r"\s*\d{1,5}\s*", year):
            year = int(year)
        if isinstance(year, bool) or not isinstance(year, int):
            return _err(f"year must be a whole number, got {year!r}")
        if not YEAR_RANGE[0] <= year <= YEAR_RANGE[1]:
            return _err(f"year {year} is outside the supported range {YEAR_RANGE[0]}-{YEAR_RANGE[1]} "
                        f"(the Orthodox Easter computation and the Labour Code versions only cover it)",
                        year=year)
        as_of_d, err = _date_arg(as_of_date, "as_of_date")
        if err:
            return err
        if as_of_d:
            spec = self._holiday_spec(as_of_d.isoformat(), allow_fallback=False)
            if "error" in spec:
                return _err(spec["error"], year=year, as_of_date=as_of_d.isoformat())
            out = self._holidays_out(year, spec)
            out["basis"] = f"Labour Code version in force on as_of_date {as_of_d.isoformat()}"
            if as_of_d.year != year:
                out["note_as_of"] = (f"as_of_date {as_of_d.isoformat()} is not in {year}: the list is "
                                     f"the law of that date applied to the dates of {year}")
            return out
        today = _today()
        if year >= today.year:
            spec = self._holiday_spec("", allow_fallback=False)
            if "error" in spec:
                return _err(spec["error"], year=year)
            out = self._holidays_out(year, spec)
            out["basis"] = "current version of the Labour Code (the year is the current or a future year)"
            if year > today.year:
                out["note_future_year"] = "Future year: the holiday list may still be amended."
            return out
        end_spec = self._holiday_spec(f"{year}-12-31", allow_fallback=False)
        if "error" in end_spec:
            return _err(f"The list of public holidays in force in {year} cannot be determined: "
                        f"{end_spec['error']}. Today's law is deliberately NOT applied to a past year; "
                        f"pass as_of_date to read a specific version.", year=year)
        start_spec = self._holiday_spec(f"{year}-01-01", allow_fallback=False)
        return self._holidays_for_past_year(year, start_spec, end_spec)

    def _holidays_out(self, year: int, spec: dict) -> dict:
        days = self._holiday_dates(year, spec)
        return {"year": year, "easter": orthodox_easter(year).isoformat(),
                "dates": [{"date": d.isoformat(), "label": lbl} for d, lbl in sorted(days.items())],
                "source": spec["source"],
                "note": "Labour Code (holiday article, part 1; part 3: the Government may declare additional "
                        "holidays by decree - those are NOT included; pass them as extra_holidays).",
                "warning": WARNING}

    def _holidays_for_past_year(self, year: int, start_spec: dict, end_spec: dict) -> dict:
        out = self._holidays_out(year, end_spec)
        end_days = self._holiday_dates(year, end_spec)
        versions = []
        data = self.api.list_versions(LABOUR)
        if "error" not in data:
            for v in data.get("versions", []):
                d = _parse_input_date(v.get("date", ""))
                if d and d.year == year:
                    versions.append({"publication": v["publication"], "date": v["date"]})
        out["basis"] = f"Labour Code versions in force during {year} (read at 1 January and 31 December)"
        end_info = {"publication": end_spec["source"].get("publication"),
                    "version_date": end_spec["source"].get("version_date"),
                    "dates": [d.isoformat() for d in sorted(end_days)]}
        if "error" in start_spec:
            out["dates"] = []
            out["uncertain_dates"] = [{"date": d.isoformat(), "label": lbl,
                                       "in": "version in force at the end of the year only"}
                                      for d, lbl in sorted(end_days.items())]
            out["changed_during_year"] = {
                "changed": True, "list_at_start_of_year": None, "list_at_end_of_year": end_info,
                "change_date": end_spec["source"].get("version_date"),
                "versions_in_year": versions,
                "note": f"No Labour Code version was in force on 1 January {year} "
                        f"({start_spec['error']}) - the first version of the year appeared during the "
                        f"year, so no day is listed as certain; see uncertain_dates."}
            return out
        start_days = self._holiday_dates(year, start_spec)
        start_info = {"publication": start_spec["source"].get("publication"),
                      "version_date": start_spec["source"].get("version_date"),
                      "dates": [d.isoformat() for d in sorted(start_days)]}
        if start_info["publication"] == end_info["publication"]:
            out["changed_during_year"] = {"changed": False, "versions_in_year": versions}
            return out
        only_end = {d: l for d, l in end_days.items() if d not in start_days}
        only_start = {d: l for d, l in start_days.items() if d not in end_days}
        if not only_end and not only_start:
            out["changed_during_year"] = {
                "changed": False, "versions_in_year": versions,
                "note": "The Labour Code was amended during the year but the holiday list is identical "
                        "in the versions at 1 January and 31 December."}
            return out
        common = {d: l for d, l in end_days.items() if d in start_days}
        out["dates"] = [{"date": d.isoformat(), "label": lbl} for d, lbl in sorted(common.items())]
        out["uncertain_dates"] = (
            [{"date": d.isoformat(), "label": l,
              "in": f"only the version in force at the END of the year (dated {end_info['version_date']})"}
             for d, l in sorted(only_end.items())]
            + [{"date": d.isoformat(), "label": l,
                "in": f"only the version in force at the START of the year (dated {start_info['version_date']})"}
               for d, l in sorted(only_start.items())])
        out["changed_during_year"] = {
            "changed": True,
            "list_at_start_of_year": start_info, "list_at_end_of_year": end_info,
            "change_date": end_info["version_date"],
            "change_date_note": "Matsne's version date is the ADOPTION date of the amending act; the "
                                "entry into force may be later - read the amending act to see from "
                                "which day each changed holiday applied.",
            "dates_only_after_change": [d.isoformat() for d in sorted(only_end)],
            "dates_only_before_change": [d.isoformat() for d in sorted(only_start)],
            "versions_in_year": versions,
            "note": f"The holiday list changed during {year}. `dates` lists only the days that are "
                    f"holidays in both versions; days that are in just one are in `uncertain_dates` - "
                    f"do not assume them either way."}
        return out

    def _resolve_version(self, as_of: str) -> dict:
        """Labour Code version in force on `as_of` ('' = current) -> {publication, version_date, caveat}
        or {"error", "no_version"} (no_version: the date precedes the first published version)."""
        if not as_of:
            return {"publication": None, "version_date": "", "caveat": ""}
        picked = self.api.version_for_date(LABOUR, as_of)
        if "error" in picked:
            return {"error": picked["error"], "no_version": "precedes the first published" in picked["error"]}
        return {"publication": picked["publication"], "version_date": picked.get("date", ""),
                "caveat": picked.get("caveat", "")}

    def _holiday_article(self, as_of: str) -> tuple:
        """
        (article_key, error) of the "უქმე დღეები" article in the Labour Code version in force on
        `as_of` - it moved (art. 20 before the 2020 reform, art. 30 now), so it is located by its
        heading, not hardcoded.
        """
        ver = self._resolve_version(as_of)
        if "error" in ver:
            return "", ver
        pub = ver["publication"]
        if pub is not None and pub in self._holiday_articles:
            return self._holiday_articles[pub], None
        html = self.api.get_document_html(LABOUR, pub)
        if self.api._html_error(html):
            return "", {"error": "the Labour Code page could not be fetched from matsne (blocked or unavailable)",
                        "no_version": False}
        for art in self.api._split_articles(html):
            if re.search(r'უქმე\s+დღეები', art["label"]):
                if pub is not None:
                    self._holiday_articles[pub] = art["key"]
                return art["key"], None
        return "", {"error": "the 'უქმე დღეები' article was not found in this Labour Code version",
                    "no_version": False}

    def _holiday_spec(self, as_of: str, allow_fallback: bool = True) -> dict:
        """
        Parsed holiday list of the Labour Code version in force on `as_of` ('' = current):
        {"fixed", "easter", "source", "fallback"} or {"error", "no_version"}.
        `allow_fallback`: for a date before the first Labour Code version, use the CURRENT list and
        flag it (`fallback`, `source.caveat`) instead of failing. A transient fetch error is never
        papered over with the current list.
        """
        as_of_used, caveat, fallback = as_of, "", False
        article, aerr = self._holiday_article(as_of)
        if not article and aerr and aerr.get("no_version") and as_of and allow_fallback:
            caveat = (f"No Labour Code version existed on {as_of}; the CURRENT holiday list was applied - "
                      f"it is NOT verified for that date.")
            as_of_used, fallback = "", True
            article, aerr = self._holiday_article("")
        if not article:
            return {"error": f"Could not read the Labour Code holiday article (as of {as_of or 'today'}): "
                             f"{aerr['error'] if aerr else 'unknown error'}",
                    "no_version": bool(aerr and aerr.get("no_version"))}
        q = self._quote(LABOUR, article, 1, as_of_used)
        if "error" in q:
            return {"error": f"Could not read Labour Code art. {article}: {q['error']}", "no_version": False}
        fixed, easter = [], []
        for line in q["quote"].split("\n"):
            m = re.match(r'^[^\s)]{1,4}\)\s*((?:\d{1,2}\s*(?:,|და)\s*)*\d{1,2})\s+(\S+)\s*[–—-]?\s*(.*)', line)
            if m:
                month = next((n for stem, n in _GE_MONTHS.items() if m.group(2).startswith(stem)), None)
                if month:
                    for day in re.findall(r'\d{1,2}', m.group(1)):
                        fixed.append((month, int(day), m.group(3).strip(" –—−-;.")[:80]))
                    continue
            if "აღდგომ" in line:
                for needle, offset, label in (("დიდი პარასკევი", -2, "დიდი პარასკევი (Good Friday)"),
                                              ("დიდი შაბათი", -1, "დიდი შაბათი (Holy Saturday)"),
                                              ("აღდგომის დღე", 0, "აღდგომა (Easter Sunday)"),
                                              ("აღდგომის მეორე დღე", 1, "აღდგომის მეორე დღე (Easter Monday)")):
                    if needle in line:
                        easter.append((offset, label))
        if len(fixed) < 5:
            return {"error": f"The holiday list in Labour Code art. {article}(1) could not be parsed reliably",
                    "no_version": False, "source": q}
        source = {k: q[k] for k in ("citation", "quote", "url", "version_date", "publication")}
        if q.get("version_caveat"):
            source["version_caveat"] = q["version_caveat"]
        if caveat:
            source["caveat"] = caveat
        return {"fixed": fixed, "easter": easter, "source": source, "fallback": fallback}

    @staticmethod
    def _holiday_dates(year: int, spec: dict) -> dict:
        days = {}
        for month, day, label in spec["fixed"]:
            try:
                days[date(year, month, day)] = label
            except ValueError:
                pass
        e = orthodox_easter(year)
        for offset, label in spec["easter"]:
            days[e + timedelta(days=offset)] = label
        return days

    def _non_working(self, spec: dict, extra: set):
        cache = {}

        def reason(d: date) -> str:
            if d.year not in cache:
                cache[d.year] = self._holiday_dates(d.year, spec)
            if d in extra:
                return "extra holiday (passed by caller)"
            if d in cache[d.year]:
                return f"public holiday: {cache[d.year][d]}"
            if d.weekday() in self.weekend_days:
                return f"rest day ({_EN_WEEKDAYS[d.weekday()]})"
            return ""
        return reason

    # ── Arithmetic ──────────────────────────────────────────────

    def _compute(self, start: date, value: int, unit: str, regime: str, working_days: bool,
                 spec: dict, extra: set) -> dict:
        """Apply a regime's (verified) rules. Returns {end, steps, status, notes}."""
        reg = REGIMES[regime]
        why = self._non_working(spec, extra)
        steps = [f"Triggering event: {_fmt(start)} — this day is not counted; counting starts "
                 f"{(start + timedelta(days=1)).isoformat()}"]
        status, notes = "computed", []
        count_working = working_days or (reg["count"] == "working" and unit in ("days", "weeks"))

        if count_working:
            n = value * (7 if unit == "weeks" else 1)
            d, counted, skipped = start, 0, []
            while counted < n:
                d += timedelta(days=1)
                r = why(d)
                if r:
                    skipped.append(f"{d.isoformat()} ({r})")
                else:
                    counted += 1
            steps.append(f"Counted {n} working days (non-working days skipped: "
                         f"{', '.join(skipped) if skipped else 'none'}) → {_fmt(d)}")
            end = d
        else:
            if unit == "days":
                end = start + timedelta(days=value)
            elif unit == "weeks":
                end = start + timedelta(days=7 * value)
            else:
                months = value * (12 if unit == "years" else 1)
                end = _add_months(start, months)
                if end.day != start.day:
                    steps.append(f"{end.strftime('%m/%Y')} has no day {start.day} → last day of that month")
            steps.append(f"+{value} {unit} → last day {_fmt(end)}")
            if reg["count"] == "working":
                status = "conservative"
                notes.append("GAC art. 15 excludes holidays/rest days but the period is in "
                             f"{unit}; how to exclude them from a {unit}-based period is not spelled "
                             "out. The date given is the EARLIEST plausible one (calendar period, "
                             "then moved off a non-working day) — a stricter reading could give a "
                             "later date. Treat this date as the safe filing limit.")

        if reg["shift"]:
            while why(end):
                steps.append(f"{_fmt(end)} is a non-working day — {why(end)} → moved to next day")
                end += timedelta(days=1)
        elif why(end):
            steps.append(f"{_fmt(end)} is a non-working day ({why(end)}) but this regime does NOT "
                         f"move the deadline (non-working days are included)")
            notes.append(f"The last day, {_fmt(end)}, is a non-working day ({why(end)}). This regime "
                         f"(criminal procedure, CrPC art. 86) counts non-working days and does NOT move the "
                         f"deadline to the next working day. Filing on a non-working day must be checked in "
                         f"advance with the court's intake / e-filing arrangements — if in doubt, file on the "
                         f"last WORKING day before it.")
        steps.append(f"DEADLINE (last day): {_fmt(end)}")
        return {"end": end, "steps": steps, "status": status, "notes": notes}

    def _calculate(self, start: date, value: int, unit: str, regime: str, working_days: bool,
                   as_of: str, extra: set, pinned: bool = False) -> dict:
        """
        Shared core: counting rules + holidays + arithmetic. `extra` = validated extra-holiday dates.

        Holiday list used: `pinned` (the caller gave as_of_date) -> the Labour Code version in force
        on `as_of`, no re-check; otherwise the version in force on the START date, re-read at the
        computed END date — if the version differs the end-date version is used (the list that
        applies to the days being counted last) and a note says so.
        """
        reg = REGIMES[regime]
        rules, verified = self._counting_rules(regime, as_of)
        out = {"counting_regime": regime, "counting_regime_description": reg["description"],
               "counting_rules": rules}
        if not verified:
            out.update(status="not_computed",
                       reason="A counting-rule norm could not be fetched or its wording changed — "
                              "read counting_rules and compute manually.")
            return out
        allowed = reg.get("units")
        if allowed and unit not in allowed:
            out.update(status="not_computed",
                       reason=f"The {regime} regime's counting rules cover periods in {', '.join(allowed)} only, "
                              f"not {unit} — compute manually from the cited norm.")
            return out
        notes = []
        try:
            spec = self._holiday_spec(as_of if pinned else start.isoformat())
            if "error" in spec:
                out.update(status="not_computed", reason=spec["error"])
                return out
            basis = (f"Labour Code version in force on the as_of_date ({as_of})" if pinned
                     else "Labour Code version in force on the start date")
            res = self._compute(start, value, unit, regime, working_days, spec, extra)
            if not pinned:
                # Holidays may have changed between start and end: re-read the list at the end date
                spec_end = self._holiday_spec(res["end"].isoformat(), allow_fallback=False)
                if "error" in spec_end:
                    if not spec_end.get("no_version"):
                        notes.append("The holiday list could not be re-checked at the computed end date "
                                     f"({spec_end['error']}); the start-date list was used.")
                        res["status"] = "conservative" if res["status"] == "computed" else res["status"]
                elif spec.get("fallback") or \
                        spec_end["source"].get("publication") != spec["source"].get("publication"):
                    res = self._compute(start, value, unit, regime, working_days, spec_end, extra)
                    basis = (f"Labour Code version in force on the END date "
                             f"({spec_end['source'].get('version_date')}); the start-date version differs")
                    if not spec.get("fallback"):
                        notes.append("The Labour Code holiday list changed between the start and the end of the "
                                     "period; the list of the version in force at the end date was used. "
                                     "Matsne's version date is the amending act's adoption date, so check the "
                                     "amending act's entry into force if a changed holiday is near the end date.")
                    spec = spec_end
        except (OverflowError, ValueError) as e:
            out.update(status="not_computed", error=f"Date arithmetic failed ({e}); the result would fall "
                                                    f"outside the supported calendar range.")
            return out
        status = res["status"]
        if spec.get("fallback"):
            if status == "computed":
                status = "conservative"
            notes.append(spec["source"].get("caveat", "The holiday list for this date is unverified."))
        out.update(status=status, end_date=res["end"].isoformat(),
                   end_date_display=res["end"].strftime("%d/%m/%Y"),
                   end_weekday=f"{_EN_WEEKDAYS[res['end'].weekday()]} / {_GE_WEEKDAYS[res['end'].weekday()]}",
                   steps=res["steps"], holidays_source=spec["source"], holidays_basis=basis,
                   rest_days=[_EN_WEEKDAYS[d] for d in self.weekend_days],
                   rest_days_note="The codes say 'rest days' without naming them; Saturday/Sunday "
                                  "is assumed (courts' 5-day week). Labour Code art. 24(7) only "
                                  "guarantees a weekly rest period.")
        if extra:
            out["extra_holidays_applied"] = sorted(d.isoformat() for d in extra)
        notes = res["notes"] + notes
        if notes:
            out["interpretation_notes"] = notes
        return out

    def _special_regime_warning(self, as_of: str) -> dict:
        """Warning for administrative-court procedures: APC special chapters set SHORTER terms.
        The terms of the known special chapter (APC 21¹⁰⁶ appeal, 21¹⁰⁷ private complaint) are read live."""
        live = []
        for doc_id, article, part, label in _SPECIAL_CHAPTER_NORMS:
            q = self._quote(doc_id, article, part, as_of)
            item = {"term_for": label, "citation": q["citation"]}
            if "quote" in q:
                periods = sorted({f"{p['value']} {p['unit']}" + (" (calendar days)" if p["calendar_days"] else "")
                                  for p in self.find_periods(q["quote"])})
                item.update(url=q.get("url", ""), version_date=q.get("version_date", ""),
                            periods_in_text=periods, quote=q["quote"])
            else:
                item["error"] = q["error"]
            live.append(item)
        return {
            "text_en": ("The term in this result is the GENERAL one. The Administrative Procedure Code has "
                        "special chapters / expedited proceedings whose terms are SHORTER and replace the "
                        "general ones (live check below: e.g. art. 21¹⁰⁶ appeal, art. 21¹⁰⁷ private complaint). "
                        "Before relying on this date, establish whether the case falls under such a chapter; if "
                        "it does, use deadline_calculate_custom with the shorter period, regime "
                        "administrative_procedure, and cite the article. Such terms usually cannot be extended "
                        "or restored."),
            "text_ka": ("ამ შედეგში მოცემული ვადა ზოგადია. ადმინისტრაციულ საპროცესო კოდექსს აქვს სპეციალური "
                        "თავები/დაჩქარებული წარმოება, სადაც ვადები უფრო მოკლეა და ზოგად ვადებს ანაცვლებს "
                        "(მაგ. მუხლი 21¹⁰⁶ — სააპელაციო საჩივარი, მუხლი 21¹⁰⁷ — კერძო საჩივარი). დარწმუნდით, "
                        "რომ საქმე არ ექვემდებარება სპეციალურ თავს."),
            "live_check": live,
        }

    # ── Public API ──────────────────────────────────────────────

    def list_procedures(self) -> list[dict]:
        """Available procedures with the law + article where their period is read (no network)."""
        return [{"procedure": key, "name_ka": p["name_ka"], "name_en": p["name_en"],
                 "law": LAW_NAMES[p["doc_id"]], "doc_id": p["doc_id"], "article": p["article"],
                 "part": p["part"], "counting_regime": p["regime"], "start_event": p["start_hint"],
                 "special_regime_warning": bool(p.get("special_regime"))}
                for key, p in PROCEDURES.items()]

    def get_deadline_rule(self, procedure: str, as_of_date: str = "") -> dict:
        """
        The live norm behind a procedure: article text, quoted period, extracted
        duration, start-rule norms and the (verified) counting rules — no dates.

        Args:
            procedure: Key from list_procedures()
            as_of_date: Version of the law in force on this date (YYYY-MM-DD, DD/MM/YYYY,
                DD.MM.YYYY or DD-MM-YYYY — day first); default = current version.
                A non-empty value that is not a real date is an error.
        """
        spec = PROCEDURES.get(procedure)
        if not spec:
            return _err(f"Unknown procedure '{procedure}'", available=list(PROCEDURES))
        as_of_d, err = _date_arg(as_of_date, "as_of_date")
        if err:
            return err
        as_of = as_of_d.isoformat() if as_of_d else ""
        res = self._article(spec["doc_id"], spec["article"], spec["part"], as_of)
        out = {"procedure": procedure, "name_ka": spec["name_ka"], "name_en": spec["name_en"],
               "citation": self._cite(spec["doc_id"], spec["article"], spec["part"]),
               "as_of_date": as_of or "current", "warning": WARNING}
        if "error" in res:
            out.update(error=res["error"], status="not_computed")
            return out
        out.update(norm_text=res["body"], url=res.get("url", ""),
                   version_date=res.get("version_date", ""), publication=res.get("publication"))
        if res.get("caveat"):
            out["version_caveat"] = res["caveat"]
        ext = self._extract(spec, res["body"])
        if ext["ok"]:
            p = ext["period"]
            out["period"] = {"value": p["value"], "unit": p["unit"], "working_days": p["working_days"],
                             "calendar_days": p["calendar_days"], "matched_text": p["text"],
                             "quoted_sentence": p["sentence"]}
            out["status"] = "extracted"
        else:
            out.update(status="not_extracted", reason=ext["reason"],
                       candidates=ext.get("candidates", []))
        out["start_event"] = spec["start_hint"] + " — confirm against the quoted sentence"
        out["related_norms"] = [self._quote(d, a, p, as_of) for d, a, p in spec.get("related", [])]
        out["counting_rules"], out["counting_rules_verified"] = self._counting_rules(spec["regime"], as_of)
        out["counting_regime"] = spec["regime"]
        if spec.get("special_regime"):
            out["special_regime_warning"] = self._special_regime_warning(as_of)
        return out

    def calculate_deadline(self, procedure: str, start_date: str, as_of_date: str = "",
                           extra_holidays: Optional[list] = None) -> dict:
        """
        Compute the last day of a procedural term from the live norm.

        Args:
            procedure: Key from list_procedures()
            start_date: Triggering event (delivery/announcement/acquaintance...); YYYY-MM-DD,
                DD/MM/YYYY, DD.MM.YYYY or DD-MM-YYYY (day first — US-style order is rejected)
            as_of_date: Law version date; default = start_date (version in force on the event day).
                When given, the holiday list of that version is used too, without re-checking at the
                end date. A non-empty value that is not a real date is an error.
            extra_holidays: Additional non-working dates declared by Government decree (same date
                formats). Every item must parse — one bad item is an error, nothing is dropped.

        Holiday list: the Labour Code version in force on the start date, re-read at the computed end
        date (if it differs, the end-date version is used and a note says so); see `holidays_basis`.

        Returns:
            {"status": "computed"|"conservative"|"not_computed", "end_date", "steps",
             "period": {value, unit, matched_text, quoted_sentence}, "url", "counting_rules",
             "holidays_source", "related_norms", "warning", ...}; admin_* procedures also carry
            `special_regime_warning`; errors are {"error", "warning"}.
        """
        start, err = _date_arg(start_date, "start_date", required=True)
        if err:
            return err
        extra, err = _extra_holidays_arg(extra_holidays)
        if err:
            return err
        as_of_d, err = _date_arg(as_of_date, "as_of_date")
        if err:
            return err
        rule = self.get_deadline_rule(procedure, (as_of_d or start).isoformat())
        if "error" in rule and "procedure" not in rule:
            return rule
        out = {k: rule[k] for k in ("procedure", "name_ka", "name_en", "citation", "as_of_date")}
        out["start_date"] = start.isoformat()
        out.update({k: rule[k] for k in ("url", "version_date", "publication", "version_caveat",
                                         "period", "start_event", "related_norms",
                                         "special_regime_warning") if k in rule})
        if rule.get("status") != "extracted":
            out.update(status="not_computed",
                       reason=rule.get("reason") or rule.get("error", "norm not available"),
                       norm_text=rule.get("norm_text", ""), candidates=rule.get("candidates", []),
                       counting_rules=rule.get("counting_rules", []), warning=WARNING)
            return out
        p = rule["period"]
        calc = self._calculate(start, p["value"], p["unit"], rule["counting_regime"],
                               p["working_days"], rule["as_of_date"] if rule["as_of_date"] != "current" else "",
                               extra, pinned=bool(as_of_d))
        out.update(calc)
        out["warning"] = WARNING
        return out

    def calculate_custom(self, start_date: str, value: int, unit: str = "days",
                         regime: str = "civil_procedure", law: str = "", article: str = "",
                         part: Optional[int | str] = None, as_of_date: str = "",
                         extra_holidays: Optional[list] = None) -> dict:
        """
        Compute a period the agent found itself (e.g. in a special law), with live counting rules.

        Args:
            start_date: Triggering event date (YYYY-MM-DD, DD/MM/YYYY, DD.MM.YYYY or DD-MM-YYYY)
            value, unit: a whole number >= 1 and "days" | "weeks" | "months" | "years" | "working_days".
                Upper bounds (anything larger is an error): days 36500, weeks 5200, months 1200,
                years 100, working_days 10000 (see MAX_PERIOD)
            regime: civil_procedure | administrative_procedure | criminal_procedure |
                    general_administrative | civil_code | tax_code (days only) | arbitration_law (days only)
            law, article, part: Source norm (name or doc_id) — fetched and quoted; if the norm
                names exactly one period and it differs from value/unit, a mismatch is flagged
            as_of_date: Law version date; default = start_date. When given, the holiday list of
                that version is used too. A non-empty value that is not a real date is an error.
            extra_holidays: Government-declared non-working dates; every item must parse
        """
        start, err = _date_arg(start_date, "start_date", required=True)
        if err:
            return err
        unit = _UNIT_ALIASES.get(str(unit).lower().strip())
        if not unit:
            return _err("unit must be days, weeks, months, years or working_days")
        if regime not in REGIMES:
            return _err(f"Unknown regime '{regime}'", available=list(REGIMES))
        value, err = _period_value_arg(value, unit)
        if err:
            return err
        allowed = REGIMES[regime].get("units")
        if allowed and ("days" if unit == "working_days" else unit) not in allowed:
            return _err(f"The {regime} regime's counting rules cover periods in {', '.join(allowed)} only, "
                        f"not {unit}")
        extra, err = _extra_holidays_arg(extra_holidays)
        if err:
            return err
        as_of_d, err = _date_arg(as_of_date, "as_of_date")
        if err:
            return err
        as_of = (as_of_d or start).isoformat()
        working = unit == "working_days"
        unit = "days" if working else unit
        out = {"start_date": start.isoformat(), "period": {"value": value, "unit": unit,
                                                           "working_days": working,
                                                           "source": "supplied by caller"},
               "as_of_date": as_of}
        if article:
            doc_id = int(law) if str(law).isdigit() else 0
            if not doc_id:
                resolved = self.api.resolve_law(law)
                if "error" in resolved:
                    return {**out, "error": resolved["error"], "warning": WARNING}
                doc_id = resolved["doc_id"]
            q = self._quote(doc_id, self.api._article_key(article), part, as_of)
            out["source_norm"] = q
            if "quote" in q:
                found = {(p["value"], p["unit"]) for p in self.find_periods(q["quote"])}
                out["source_norm"]["periods_in_text"] = sorted(f"{v} {u}" for v, u in found)
                if found and (value, unit) not in found:
                    out["mismatch"] = (f"The cited norm mentions {sorted(found)}, not {value} {unit} — "
                                       f"re-check the period before relying on this date.")
        else:
            out["source_norm"] = "not given — the agent must cite the norm the period comes from"
        out.update(self._calculate(start, value, unit, regime, working, as_of, extra, pinned=bool(as_of_d)))
        out["warning"] = WARNING
        return out


# ════════════════════════════════════════════════════════════════
# CLI / Live test
# ════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    dc = DeadlineCalculator()

    print("Easter check:", [orthodox_easter(y).isoformat() for y in (2024, 2025, 2026, 2027)])
    print("\nProcedures:")
    for p in dc.list_procedures():
        print(f"  {p['procedure']:38} art. {p['article']}" + (f"({p['part']})" if p['part'] else "")
              + f"  doc {p['doc_id']}")

    print("\nRule extraction (current versions):")
    for key in PROCEDURES:
        r = dc.get_deadline_rule(key)
        per = r.get("period")
        print(f"  {key:38} {r['status']:13} "
              + (f"{per['value']} {per['unit']} ← «{per['matched_text']}»" if per else r.get("reason", r.get("error", "")))
              + ("" if r.get("counting_rules_verified", True) else "  [COUNTING RULES NOT VERIFIED]"))

    def show(res):
        print(f"\n== {res.get('procedure', 'custom')}  start={res.get('start_date')}  "
              f"law-version={res.get('version_date', res.get('as_of_date'))}")
        if res.get("period", {}).get("quoted_sentence"):
            print(f"  «{res['period']['quoted_sentence'][:160]}»")
            print(f"  {res.get('url')}")
        for s in res.get("steps", []):
            print("   ", s)
        print(f"  status={res.get('status')} end={res.get('end_date')} {res.get('reason', '')}")
        for n in res.get("interpretation_notes", []):
            print("  note:", n[:140])
        if res.get("mismatch"):
            print("  MISMATCH:", res["mismatch"])

    show(dc.calculate_deadline("civil_appeal", "2026-04-27"))            # +14d → 11 May (Mon)
    show(dc.calculate_deadline("civil_private_complaint", "2026-05-14"))  # +12d → 26 May = holiday
    show(dc.calculate_deadline("civil_cassation", "2026-01-31"))
    show(dc.calculate_deadline("civil_default_judgment_objection", "2025-12-29"))
    show(dc.calculate_deadline("admin_lawsuit_individual_act", "2026-01-31"))  # month end clamp
    show(dc.calculate_deadline("gac_complaint_act", "2026-03-07"))
    show(dc.calculate_deadline("criminal_appeal", "2026-03-09"))           # no shift
    show(dc.calculate_deadline("criminal_restore_term_motion", "2026-04-08"))
    show(dc.calculate_deadline("labour_dismissal_lawsuit", "2026-04-10"))
    show(dc.calculate_deadline("civil_appeal", "2015-06-01"))              # historical version
    show(dc.calculate_custom("2026-04-08", 7, "days", regime="administrative_procedure",
                             law="ადმინისტრაციული საპროცესო კოდექსი", article="21^107", part=1))
    # procedures added with the audit fixes: tort limitation, reopening, arbitration, tax disputes
    for key in ("civil_limitation_tort", "civil_reopening_application", "civil_reopening_echr_judgment",
                "civil_reopening_un_committee_decision", "arbitration_award_set_aside",
                "tax_complaint_dispute_body", "tax_appeal_revenue_service_decision",
                "tax_appeal_disputes_council_decision"):
        show(dc.calculate_deadline(key, "2026-03-26"))
    show(dc.calculate_deadline("criminal_appeal", "2026-03-26"))            # Sunday end -> interpretation note
    sw = dc.get_deadline_rule("admin_court_appeal")["special_regime_warning"]
    print("\nspecial regime (admin_court_appeal):",
          [(i["term_for"], i.get("periods_in_text"), i.get("error")) for i in sw["live_check"]])
    print("\nHolidays 2026:", [(h["date"], h["label"][:25]) for h in dc.holidays(2026)["dates"]])
    h24 = dc.holidays(2024)   # law in force DURING 2024: 17 May is not a certain holiday
    ch = h24["changed_during_year"]
    print("\nHolidays 2024: 17 May certain =", "2024-05-17" in {h["date"] for h in h24["dates"]},
          "| uncertain =", [(u["date"], u["in"][:48]) for u in h24.get("uncertain_dates", [])],
          "| changed =", ch["changed"], ch.get("change_date"),
          "| versions in year =", ch.get("versions_in_year"))
    h24b = dc.holidays(2024, "2024-10-01")
    print("Holidays 2024 as of 2024-10-01: 17 May =", "2024-05-17" in {h["date"] for h in h24b["dates"]},
          "| pub", h24b["source"]["publication"], h24b["source"]["version_date"])
    for bad in (dc.holidays(1800), dc.holidays(2024, "garbage"), dc.holidays(2005)):
        print("error path:", bad.get("error", "")[:110], "| warning:", "warning" in bad)
    print("\nCached pages:", len(dc.api._pages))
