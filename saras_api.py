#!/usr/bin/env python3
"""
saras_api.py — SARAS (saras.gov.ge): notices, professional registers, guidance and documents
=============================================================================================
Read-only wrappers for the public pages of the Service for Accounting, Reporting and Auditing
Supervision (ბუღალტრული აღრიცხვის, ანგარიშგებისა და აუდიტის ზედამხედველობის სამსახური).
The auditor / audit-firm registers themselves are `registries_api.AuditorRegistryAPI`.

  * SarasRegistersAPI
      - public_notices / public_notice — "საჯარო გამოქვეყნებები": SARAS acts (fine, warning, letter,
        order) served on an auditor / audit firm BY PUBLICATION (Law on Accounting, Reporting and
        Auditing, art. 22¹(4): deemed served on the 10th calendar day after publication). NOT an
        archive: only the current ~20 notices are online, older ids answer HTTP 500.
      - certified_accountants / certified_accountant — register of certified accountants
      - aml_accountants / aml_firms / aml_firm — AML/CFT state registers of professional-service
        accountants and accounting firms (the person detail page is never fetched: it only shows
        a private e-mail)
  * SarasGuidanceAPI
      - faq — official Q&A (audit / reporting / accountants / AML-CFT), searched locally
      - sections / documents — the site's document and list pages (legislation, standards,
        guidance, forms, annual reports, programmes, vacancies, proactive public information …)
      - news / news_item — SARAS news

ASP.NET MVC site; filters are server-side GET parameters, 10 rows per page; unknown detail ids
answer HTTP 500. Downloads send the FILE NAME as Content-Type (check the %PDF magic, which
pdf_text does). Sanction / notice PDFs are scans (no text layer).

robots.txt allows `*` but disallows named AI crawlers; Ordo is an on-demand user tool with its
own UA: one call = one page (detail tools fan out only to the sections asked), >= 1 s pacing,
1 h in-process cache for FAQ / document lists, no bulk or "all pages" helpers.

Zero dependencies (stdlib only).

Usage:
    from saras_api import SarasRegistersAPI, SarasGuidanceAPI
    SarasRegistersAPI().public_notices(kind="fine")
    SarasGuidanceAPI().faq("ზომითი კატეგორია")
"""

import html as _html
import re
import sys
import time
import urllib.parse
from typing import Optional

from agencies_api import _AgencyBase
from registries_api import WARNING, AuditorRegistryAPI, _RegistryBase, _check_page, _text

BASE = "https://saras.gov.ge"
BODY = AuditorRegistryAPI.BODY
_H = AuditorRegistryAPI          # shared markup helpers (same site)

NOTICE_KINDS = {"fine": 1, "warning": 2, "letter": 3, "order": 4}
_KIND_ALIASES = {"1": 1, "2": 2, "3": 3, "4": 4, "ჯარიმა": 1, "გაფრთხილება": 2, "წერილი": 3, "ბრძანება": 4}
_KIND_EN = {"ჯარიმა": "fine", "გაფრთხილება": "warning", "წერილი": "letter", "ბრძანება": "order"}

LEGAL_BASIS = ("„ბუღალტრული აღრიცხვის, ანგარიშგებისა და აუდიტის შესახებ“ საქართველოს კანონი, მუხლი 22¹(4) "
               "(matsne.gov.ge/ka/document/view/3311504)")
NOT_AN_ARCHIVE = ("NOT an archive: the site shows only the notices currently published (about 20; older "
                  "ones are removed and their pages answer HTTP 500). Absence here does NOT mean that no "
                  "sanction or act exists — check the firm's / auditor's sanctions tab "
                  "(registry_audit_firm / registry_auditor_get) and ask SARAS.")
SERVED_ON_NOTE = ("served_on is the date the site states (ჩაბარების თარიღი). Per the Law on Accounting, "
                  "Reporting and Auditing art. 22¹(4), a document SARAS could not deliver (even on a second "
                  "attempt) and published on its website is deemed served on the 10th calendar day after "
                  "publication (art. 22¹(7): the same rule for acts published on reportal.ge). Deadlines to "
                  "challenge the act run from service; the official act and its own appeal clause prevail — "
                  "read the act.")
REG_NO_NOTE = ("reg_no is matched as a SUBSTRING of the SARAS registration number (SARAS-A-… auditor, "
               "SARAS-F-… audit firm), e.g. '301977' — it is not a company ID code or a personal number.")

AML_PN_NOTE = ("id_number_as_published = the personal number / ID code exactly as the SARAS register "
               "publishes it (some values are not 11 digits). Use it only to confirm identity for the "
               "user's legal question.")
COPYRIGHT_NOTE = ("The Georgian translations of IFRS / IFRS for SMEs / ISA (IAASB) / IESBA texts are "
                  "copyrighted (IFRS Foundation, IFAC); SARAS publishes them with a copyright notice "
                  "(/Content/files/NOTICE_geo.pdf). Links only — quote a passage, do not reproduce the text.")


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", _html.unescape(s or "")).strip()


def _abs(href: str) -> str:
    return urllib.parse.urljoin(BASE + "/", _html.unescape(href or "").strip())


def _kind_of(url: str) -> str:
    u = urllib.parse.unquote(url or "").lower()
    if "matsne.gov.ge" in u:
        return "matsne"
    m = re.search(r"\.(pdf|docx?|xlsx?|pptx?|zip|rar)(?:$|[?#])", u)
    if m:
        return {"doc": "doc", "docx": "doc", "xls": "xlsx", "xlsx": "xlsx", "ppt": "pptx",
                "pptx": "pptx"}.get(m.group(1), m.group(1))
    if re.search(r"/(?:finaudit|ifrs)/pdf/\d+|/publicinfo/showfiles/\d+|/message/download/\d+|"
                 r"/base/downloadfile", u):
        return "file"
    if u.startswith("mailto:") or u.startswith("tel:"):
        return "contact"
    return "page" if urllib.parse.urlparse(u).netloc.endswith("saras.gov.ge") else "external"


# ══════════════════════════════════════════════════════════════
#  Notices + professional registers
# ══════════════════════════════════════════════════════════════

class SarasRegistersAPI(_RegistryBase):
    """SARAS public notices, certified accountants and the AML/CFT registers (server-side filters)."""

    BASE = BASE
    BODY = BODY
    PER_PAGE = 10
    MASK_PERSONAL_NUMBERS = False      # one switch: True → id_number_as_published is masked

    def __init__(self, rate_limit: float = 1.0):
        super().__init__(rate_limit)

    # ── helpers ──

    def _get(self, path: str, params: Optional[dict] = None):
        q = {k: v for k, v in (params or {}).items() if v not in (None, "")}
        url = f"{self.BASE}{path}" + (f"?{urllib.parse.urlencode(q)}" if q else "")
        raw = self._fetch(url)
        if raw and raw.startswith("ERROR: HTTP Error 500"):
            return None, url, "http_500"
        if not raw or raw.startswith("ERROR"):
            return None, url, f"saras.gov.ge request failed: {str(raw)[:200]}"
        return raw, url, ""

    @classmethod
    def _published_id(cls, value: str) -> str:
        v = (value or "").strip()
        if cls.MASK_PERSONAL_NUMBERS and re.fullmatch(r"\d{10,11}", v):
            return v[:3] + "*" * (len(v) - 5) + v[-2:]
        return v

    def _paged(self, raw: str, items: list, page: int, total: Optional[int]):
        last = self._last_or_total(raw, total)
        if page > 1 and not items:
            return None, (f"page {page} is beyond the last page" + (f" ({last})" if last else "")
                          + " for this filter")
        if total is None and (last is None or last == 1) and page == 1:
            total = len(items)
        return {"total": total, "page": page, "last_page": last if last else (1 if page == 1 else None),
                "per_page": self.PER_PAGE,
                "complete": bool(total is not None and total <= self.PER_PAGE and page == 1)}, ""

    def _last_or_total(self, raw: str, total: Optional[int]):
        if total is not None:
            return max(1, -(-total // self.PER_PAGE))
        return _H._last_page(raw)

    @staticmethod
    def _site_total(raw: str) -> Optional[int]:
        m = re.search(r"ყველა ჩანაწერი\s*:\s*(\d+)", raw)
        return int(m.group(1)) if m else None

    # ── public notices (საჯარო გამოქვეყნებები) ──

    def public_notices(self, name: str = "", reg_no: str = "", kind: str = "", page: int = 1) -> dict:
        """
        SARAS acts served on auditors / audit firms by publication on the website.
        Filters (server-side): name (partial: person "გვარი სახელი" or firm name), reg_no (SUBSTRING
        of the SARAS registration number, e.g. "301977" or "SARAS-F-301977"), kind (fine | warning |
        letter | order, or 1-4 / the Georgian word). Items: name, reg_no, subject (auditor /
        audit_firm), document_type (+ _en), published_on, served_on (ISO), detail_id, match.
        NOT an archive (~20 current notices). 10 per page; no site total — last_page from the pager.
        """
        bad = _check_page(page)
        if bad:
            return self._err(bad)
        k = str(kind or "").strip().lower()
        type_id = NOTICE_KINDS.get(k) or _KIND_ALIASES.get(k) if k else None
        if k and not type_id:
            return self._err(f"kind must be one of {sorted(NOTICE_KINDS)} (or 1-4), got {kind!r}")
        rn = re.sub(r"\s", "", str(reg_no or "")).upper()
        if rn and not re.fullmatch(r"[A-Z0-9-]{3,20}", rn):
            return self._err(f"reg_no must be (part of) a SARAS registration number like SARAS-F-301977 or "
                             f"301977, got {reg_no!r}")
        raw, url, err = self._get("/ka/Message", {"SearchName": (name or "").strip(), "SearchIDCode": rn,
                                                   "SelectedMessageType": type_id or "", "page": page})
        if err:
            return self._err(err if err != "http_500" else "saras.gov.ge answered HTTP 500")
        if "tbl-message" not in raw:
            return self._err("saras.gov.ge notices table not found (structure changed?)")
        body = raw.split("tbl-message", 1)[1]
        body = body.split("<tbody>", 1)[-1].split("</tbody>", 1)[0]
        items = []
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S):
            c = [_text(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            href = re.search(r'href="(/ka/Message/Details/(\d+))"', tr)
            if len(c) < 5 or not href:
                return self._err("saras.gov.ge notice row did not parse (structure changed?)")
            reg = c[1]
            items.append({"name": c[0], "reg_no": reg,
                          "subject": ("auditor" if reg.startswith("SARAS-A-") else
                                      "audit_firm" if reg.startswith("SARAS-F-") else None),
                          "published_on": _H._iso(c[2]), "served_on": _H._iso(c[3]),
                          "document_type": c[4], "document_type_en": _KIND_EN.get(c[4], ""),
                          "detail_id": int(href.group(2)), "detail_url": self.BASE + href.group(1),
                          "match": "name_only"})
        meta, bad = self._paged(raw, items, page, None)
        if bad:
            return self._err(bad)
        return self._result(name_search=bool(name), **meta, items=items,
                            filters={k2: v for k2, v in {"name": (name or "").strip(), "reg_no": rn,
                                                         "kind": k}.items() if v},
                            not_an_archive=NOT_AN_ARCHIVE, served_on_note=SERVED_ON_NOTE,
                            legal_basis=LEGAL_BASIS, reg_no_note=REG_NO_NOTE,
                            files_note=AuditorRegistryAPI.SCAN_NOTE, source_url=url)

    def public_notice(self, detail_id: int) -> dict:
        """One published notice: name, reg_no, published_on, served_on, document_type and its files
        (/ka/Message/Download/{id}; scanned PDFs). HTTP 500 = removed / unknown id."""
        bad = _H._check_id(detail_id)
        if bad:
            return self._err(bad)
        raw, url, err = self._get(f"/ka/Message/Details/{detail_id}")
        if err == "http_500":
            return self._err(f"no published notice with detail_id {detail_id} (site answered HTTP 500 — the "
                             "notice may have been removed; the list is not an archive)")
        if err:
            return self._err(err)
        main = _H._main(raw)
        pairs = _H._label_pairs(main)
        if not pairs:
            return self._err(f"no published notice with detail_id {detail_id} (or markup changed)")
        g = lambda key: next((v for k, v in pairs.items() if k.startswith(key)), "")  # noqa: E731
        files = []
        for t in _H._tables(main):
            for r in t["rows"]:
                if r["links"]:
                    files.append({"name": r["cells"][0] if r["cells"] else "",
                                  "role": r["cells"][1] if len(r["cells"]) > 1 else "",
                                  "url": _abs(r["links"][0]), "scanned_pdf_likely": True})
        reg = g("სარეგისტრაციო ნომერი")
        dt = g("დოკუმენტის აღწერა")
        return self._result(detail_id=detail_id, name=g("სახელი და გვარი"), reg_no=reg,
                            subject=("auditor" if reg.startswith("SARAS-A-") else
                                     "audit_firm" if reg.startswith("SARAS-F-") else None),
                            published_on=_H._iso(g("გასაჯაროების თარიღი")),
                            served_on=_H._iso(g("ჩაბარების თარიღი")),
                            document_type=dt, document_type_en=_KIND_EN.get(dt, ""), files=files,
                            match="name_only", not_an_archive=NOT_AN_ARCHIVE, served_on_note=SERVED_ON_NOTE,
                            legal_basis=LEGAL_BASIS, files_note=AuditorRegistryAPI.SCAN_NOTE,
                            complete=True, source_url=url)

    # ── certified accountants ──

    def certified_accountants(self, first_name: str = "", last_name: str = "", workplace: str = "",
                              certificate_number: str = "", page: int = 1) -> dict:
        """
        Register of certified accountants (members of a professional organisation). Server-side,
        partial filters: first_name, last_name, workplace (employer name), certificate_number.
        Items: certificate_number, first_name, last_name, workplace, detail_id, match=name_only.
        10 per page; the site shows NO total (~980 rows) — last_page comes from the pager.
        """
        bad = _check_page(page)
        if bad:
            return self._err(bad)
        params = {"Firstname": (first_name or "").strip(), "Lastname": (last_name or "").strip(),
                  "WorkplaceName": (workplace or "").strip(),
                  "CertificateNumber": (certificate_number or "").strip(), "page": page}
        raw, url, err = self._get("/ka/CertifiedAccountant", params)
        if err:
            return self._err(err if err != "http_500" else "saras.gov.ge answered HTTP 500")
        if 'id="auditor-insurance"' not in raw:
            return self._err("saras.gov.ge register table not found (structure changed?)")
        tables = _H._tables(_H._main(raw))
        rows = tables[0]["rows"] if tables else []
        items = []
        for r in rows:
            c = r["cells"]
            m = re.search(r"/ka/CertifiedAccountant/DetailsFully/(\d+)", " ".join(r["links"]))
            if len(c) < 5:
                return self._err("saras.gov.ge certified-accountant row did not parse (structure changed?)")
            items.append({"certificate_number": c[1], "first_name": c[2], "last_name": c[3],
                          "workplace": c[4], "detail_id": int(m.group(1)) if m else int(c[0]),
                          "detail_url": f"{self.BASE}/ka/CertifiedAccountant/DetailsFully/"
                                        f"{m.group(1) if m else c[0]}",
                          "match": "name_only"})
        meta, bad = self._paged(raw, items, page, None)
        if bad:
            return self._err(bad)
        if meta["total"] is None:
            meta["total_note"] = "the site shows no total; last_page × 10 is an upper bound"
        return self._result(name_search=bool(first_name or last_name), **meta, items=items,
                            filters={k: v for k, v in params.items() if v and k != "page"}, source_url=url)

    def certified_accountant(self, detail_id: int) -> dict:
        """One certified accountant: professional organisation, membership date, certificate issuer /
        number / date, workplaces (employer code, name, address, website, main or secondary; phones
        withheld) and continuing-education records (year, organisation, programme no, dates)."""
        bad = _H._check_id(detail_id)
        if bad:
            return self._err(bad)
        raw, url, err = self._get(f"/ka/CertifiedAccountant/DetailsFully/{detail_id}")
        if err == "http_500":
            return self._err(f"no certified accountant with detail_id {detail_id} (site answered HTTP 500)")
        if err:
            return self._err(err)
        main = _H._main(raw)
        fields = _H._label_pairs(main)
        if not fields:
            return self._err(f"no certified accountant with detail_id {detail_id} (or markup changed)")
        workplaces, cpd = [], []
        for t in _H._tables(main):
            for r in t["rows"]:
                c = r["cells"]
                if "სამუშაო" in t["title"] and len(c) >= 8:
                    workplaces.append({"id_code": self._published_id(c[1]), "name": c[2], "address": c[3],
                                       "website": c[5], "main_or_secondary": c[6],
                                       "accounting_service_provider": c[7]})
                elif "განათლება" in t["title"] and len(c) >= 6:
                    cpd.append({"year": c[1], "organisation": c[2], "programme_number": c[3],
                                "start": _H._iso(c[4]), "end": _H._iso(c[5])})
        return self._result(detail_id=detail_id, fields=fields, workplaces=workplaces,
                            continuing_education=cpd, match="name_only", complete=True,
                            note="workplace phone numbers are withheld (often personal mobiles)",
                            source_url=url)

    # ── AML/CFT registers ──

    def aml_accountants(self, last_name: str = "", first_name: str = "", reg_number: str = "",
                        page: int = 1) -> dict:
        """
        AML/CFT state register of accountants providing professional services (SARAS-APPS-…).
        Server-side partial filters: last_name, first_name, reg_number. Items: registration_number,
        last_name, first_name, register_id, match=name_only. The site's person detail page shows
        only a private e-mail and is NOT fetched. 10 per page, site total ("ყველა ჩანაწერი").
        """
        bad = _check_page(page)
        if bad:
            return self._err(bad)
        params = {"Lastname": (last_name or "").strip(), "Firstname": (first_name or "").strip(),
                  "RegNumber": (reg_number or "").strip(), "page": page}
        raw, url, err = self._get("/ka/Aml", params)
        if err:
            return self._err(err if err != "http_500" else "saras.gov.ge answered HTTP 500")
        if 'id="auditor-insurance"' not in raw:
            return self._err("saras.gov.ge register table not found (structure changed?)")
        tables = _H._tables(_H._main(raw))
        items = []
        for r in (tables[0]["rows"] if tables else []):
            c = r["cells"]
            if len(c) < 4:
                return self._err("saras.gov.ge AML register row did not parse (structure changed?)")
            items.append({"registration_number": c[1], "last_name": c[2], "first_name": c[3],
                          "register_id": int(c[0]) if c[0].isdigit() else None, "match": "name_only"})
        total = self._site_total(raw)
        meta, bad = self._paged(raw, items, page, total)
        if bad:
            return self._err(bad)
        return self._result(name_search=bool(first_name or last_name), **meta, items=items,
                            filters={k: v for k, v in params.items() if v and k != "page"},
                            note="contact details of individuals are not returned", source_url=url)

    def aml_firms(self, reg_number: str = "", id_code: str = "", name: str = "", page: int = 1) -> dict:
        """
        AML/CFT state register of accounting firms (SARAS-AF-…). Server-side filters: reg_number,
        id_code (9-digit legal-entity code), name (partial). Items: registration_number, id_code,
        name, detail_id (for aml_firm), match. 10 per page, site total.
        """
        bad = _check_page(page)
        if bad:
            return self._err(bad)
        idc = re.sub(r"\s", "", str(id_code or ""))
        if idc and not re.fullmatch(r"\d{9}", idc):
            return self._err(f"id_code must be a 9-digit legal-entity code, got {id_code!r}")
        params = {"RegNumber": (reg_number or "").strip(), "IdentificationNumber": idc,
                  "Name": (name or "").strip(), "page": page}
        raw, url, err = self._get("/ka/AmlFirms", params)
        if err:
            return self._err(err if err != "http_500" else "saras.gov.ge answered HTTP 500")
        if 'id="auditor-insurance"' not in raw:
            return self._err("saras.gov.ge register table not found (structure changed?)")
        tables = _H._tables(_H._main(raw))
        items = []
        for r in (tables[0]["rows"] if tables else []):
            c = r["cells"]
            m = re.search(r"/ka/AmlFirms/DetailsInfo/(\d+)", " ".join(r["links"]))
            if len(c) < 4:
                return self._err("saras.gov.ge AML firm row did not parse (structure changed?)")
            items.append({"registration_number": c[1], "id_code": c[2], "name": c[3],
                          "detail_id": int(m.group(1)) if m else None,
                          "detail_url": f"{self.BASE}/ka/AmlFirms/DetailsInfo/{m.group(1)}" if m else None,
                          "match": "id_confirmed" if idc else "name_only"})
        meta, bad = self._paged(raw, items, page, self._site_total(raw))
        if bad:
            return self._err(bad)
        return self._result(**meta, items=items,
                            filters={k: v for k, v in params.items() if v and k != "page"}, source_url=url)

    def aml_firm(self, detail_id: int) -> dict:
        """One AML-registered accounting firm: id code, legal form, name, legal address, website,
        managers / representatives and partners holding > 25% (names, role, share and the personal
        number / ID code as the register publishes it in `id_number_as_published`)."""
        bad = _H._check_id(detail_id)
        if bad:
            return self._err(bad)
        raw, url, err = self._get(f"/ka/AmlFirms/DetailsInfo/{detail_id}")
        if err == "http_500":
            return self._err(f"no AML-registered firm with detail_id {detail_id} (site answered HTTP 500)")
        if err:
            return self._err(err)
        main = _H._main(raw)
        fields = _H._label_pairs(main)
        if not fields:
            return self._err(f"no AML-registered firm with detail_id {detail_id} (or markup changed)")
        managers, partners = [], []
        for t in _H._tables(main):
            for r in t["rows"]:
                c = r["cells"]
                if len(c) < 4:
                    continue
                person = {"first_name_or_entity": c[1], "last_name": c[2],
                          "id_number_as_published": self._published_id(c[3])}
                if "პარტნიორ" in t["title"]:
                    person["share"] = c[4] if len(c) > 4 else ""
                    person["role"] = "partner (>25%)"
                    partners.append(person)
                else:
                    person["role"] = "manager / representative"
                    managers.append(person)
        return self._result(detail_id=detail_id, fields=fields, managers=managers, partners=partners,
                            personal_numbers_note=AML_PN_NOTE, complete=True, source_url=url)


# ══════════════════════════════════════════════════════════════
#  Guidance: FAQ, document / list pages, news
# ══════════════════════════════════════════════════════════════

class SarasGuidanceAPI(_AgencyBase):
    """SARAS FAQ, document and list pages, news. authority_level 1 (regulator), not binding."""

    BASE = BASE
    BODY = BODY
    KIND = "regulator"
    BINDING = ("SARAS guidance, FAQ answers and news are not legally binding; the law and SARAS "
               "normative acts (matsne.gov.ge) prevail")
    CACHE_TTL = 3600
    NEWS_PER_PAGE = 6

    FAQ_TOPICS = {"audit-1": "audit", "audit-2": "reporting", "audit-3": "accountants", "audit-4": "aml_cft"}

    # key → (path, English label, Georgian label)
    SECTIONS = {
        "legislation": ("/ka/Home/Legislation", "General legislation: law, statutes, register rules", "ზოგადი"),
        "audit_supervision": ("/ka/Home/Supervision", "Audit: registration, insurance, quality assurance, "
                              "ethics and auditing standards by effective date, investigation", "აუდიტი"),
        "reporting_supervision": ("/ka/Home/ReportSupervision", "Financial reporting by entity category",
                                  "ანგარიშგება"),
        "aml_cft": ("/ka/Home/AmlCft", "AML/CFT supervision: obligated persons, deadlines, rules, guidance",
                    "AML/CFT ზედამხედველობა"),
        "professional_education": ("/ka/Home/ProfEduSupervision", "Professional education rules and standards",
                                   "პროფესიული განათლება"),
        "euro_legislation": ("/ka/Home/EuroLegislation", "EU directives (Georgian translations)",
                             "ევრო-კანონმდებლობა"),
        "audit_committees": ("/ka/Home/AuditCommittees", "Resources for audit committees", "აუდიტის კომიტეტები"),
        "manuals": ("/ka/Home/Manuals", "Manuals and training modules", "სახელმძღვანელოები"),
        "forms": ("/ka/Home/Blanks", "Standard forms", "ტიპიური ფორმები"),
        "research": ("/ka/Home/Research", "Studies and research", "კვლევები"),
        "smp_materials": ("/ka/Home/Smp", "Materials for small and medium practices", "მასალა SMP-ებისთვის"),
        "links": ("/ka/Home/Links", "Useful links", "ბმულები"),
        "isa": ("/ka/FinAudit", "International auditing / assurance standards (ISA, ISRE, ISAE, ISRS) — "
                "Georgian", "აუდიტის საერთაშორისო სტანდარტები"),
        "ifrs": ("/ka/Ifrs", "IFRS standards and interpretations — Georgian", "ფასს"),
        "ifrs_for_smes": ("/ka/Home/IfrsForSmes", "IFRS for SMEs — Georgian", "მსს ფასს"),
        "esrs": ("/ka/home/esrs", "European sustainability reporting standards (ESRS) — Georgian",
                 "მდგრადობის ანგარიშგების სტანდარტები"),
        "certificate_programmes": ("/ka/CertificateProgram", "Recognised certification programmes",
                                   "სასერტიფიკაციო პროგრამა"),
        "examination_process": ("/ka/ExaminationProcess", "Recognised examination processes",
                                "საგამოცდო პროცესი"),
        "continuing_education": ("/ka/ContinuingEducation", "Recognised continuing-education programmes "
                                 "(pass year=YYYY)", "განგრძობითი განათლება"),
        "annual_reports": ("/ka/Home/YearlyReports", "SARAS annual reports", "წლიური ანგარიშები"),
        "strategy": ("/ka/Home/YearsMission", "SARAS strategy", "სტრატეგია"),
        "council": ("/ka/Home/Council", "SARAS council members (biography pages)", "საბჭო"),
        "management": ("/ka/Home/Management", "SARAS management (biography pages)", "ხელმძღვანელობა"),
        "vacancies": ("/ka/Vacancy", "Vacancies", "ვაკანსიები"),
        "public_info": ("/ka/PublicInfo", "Proactive public information: index of file groups (pass "
                        "group=<group_id> for one group's files)", "საჯარო ინფორმაცია"),
    }
    COPYRIGHT_SECTIONS = ("isa", "ifrs", "ifrs_for_smes", "audit_supervision")

    def __init__(self, rate_limit: float = 1.0):
        super().__init__(rate_limit)
        self._cache = {}

    def _result(self, **kw) -> dict:
        return {"body": self.BODY, "authority_level": 1, "kind": self.KIND, "binding": self.BINDING, **kw}

    @staticmethod
    def _err(msg: str) -> dict:
        return {"error": msg}

    def _page(self, path: str, params: Optional[dict] = None, cache: bool = True):
        q = {k: v for k, v in (params or {}).items() if v not in (None, "")}
        url = f"{self.BASE}{path}" + (f"?{urllib.parse.urlencode(q)}" if q else "")
        hit = self._cache.get(url) if cache else None
        if hit and time.time() - hit[0] < self.CACHE_TTL:
            return hit[1], url, ""
        raw = self._fetch(url)
        if raw and raw.startswith("ERROR: HTTP Error 500"):
            return None, url, "http_500"
        if raw and raw.startswith("ERROR: HTTP Error 404"):
            return None, url, "http_404"
        if not raw or raw.startswith("ERROR"):
            return None, url, f"saras.gov.ge request failed: {str(raw)[:200]}"
        if cache:
            self._cache[url] = (time.time(), raw)
        return raw, url, ""

    # ── FAQ ──

    @classmethod
    def _faq_parse(cls, raw: str) -> list:
        """All Q&A of the FAQ page, deduplicated by panel id (the live page repeats every tab 4 times)."""
        tabs = {}
        for href, label in re.findall(r'<a href="#(audit-\d)"[^>]*data-toggle="tab"[^>]*>(.*?)</a>', raw, re.S):
            tabs[href] = _text(label)
        out, seen = [], set()
        parts = re.split(r'(<div role="tabpanel" class="tab-pane" id="audit-\d">)', raw)
        topic_id = None
        for part in parts:
            m = re.match(r'<div role="tabpanel" class="tab-pane" id="(audit-\d)">', part)
            if m:
                topic_id = m.group(1)
                continue
            if not topic_id:
                continue
            for qid, q in re.findall(r'data-toggle="collapse"[^>]*href="#(\d+)"[^>]*>(.*?)</a>', part, re.S):
                if qid in seen:
                    continue
                am = re.search(r'<div id="' + qid + r'"[^>]*>\s*<div class="panel-body">(.*?)</div>\s*</div>',
                               part, re.S)
                if not am:
                    continue
                seen.add(qid)
                links = [_abs(h) for h in re.findall(r'href="([^"#][^"]*)"', am.group(1))]
                out.append({"id": int(qid), "topic": cls.FAQ_TOPICS.get(topic_id, topic_id),
                            "topic_label": tabs.get(topic_id, ""), "question": _text(q),
                            "answer": _text(am.group(1)), "links": links})
        return out

    def faq(self, query: str = "", topic: str = "", limit: int = 20) -> dict:
        """
        Official SARAS FAQ (63 Q&A in 4 topics: audit, reporting, accountants, aml_cft), searched
        locally: every word of `query` must occur in the question or answer (case-insensitive,
        word-prefix tolerant). Empty query lists the topic. Items: id, topic, question, answer,
        links, url. Cached 1 h. Guidance only — not binding.
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            return self._err(f"limit must be an integer between 1 and 100, got {limit!r}")
        t = str(topic or "").strip().lower()
        if t and t not in self.FAQ_TOPICS.values():
            return self._err(f"topic must be one of {sorted(self.FAQ_TOPICS.values())}, got {topic!r}")
        raw, url, err = self._page("/ka/Faq")
        if err:
            return self._err(err)
        allq = self._faq_parse(raw)
        if not allq:
            return self._err("saras.gov.ge FAQ markup not recognised (structure changed?)")
        words = [w for w in re.split(r"\s+", str(query or "").strip().lower()) if w]
        # Georgian case endings: match on a stem (drop the last char of words longer than 4)
        stems = [w[:-1] if len(w) > 4 else w for w in words]
        hits = []
        for q in allq:
            if t and q["topic"] != t:
                continue
            hay = (q["question"] + " " + q["answer"]).lower()
            if all(s in hay for s in stems):
                hits.append({**q, "url": f"{url}#{q['id']}"})
        return self._result(query=query, topic=t or None, total=len(hits), returned=min(len(hits), limit),
                            items=hits[:limit], faq_size=len(allq), truncated=len(hits) > limit,
                            note="SARAS FAQ answers are explanations, not law; check the cited norms",
                            source_url=url)

    # ── documents / lists ──

    def sections(self) -> dict:
        """Available `documents(section)` keys with English / Georgian labels and source URLs."""
        items = [{"section": k, "label": v[1], "label_ka": v[2], "url": self.BASE + v[0],
                  "params": ("year" if k == "continuing_education" else "group" if k == "public_info" else None)}
                 for k, v in self.SECTIONS.items()]
        return self._result(total=len(items), items=items,
                            note="faq, news, notices and the registers have their own tools")

    @classmethod
    def _parse_listing(cls, main: str) -> list:
        """Headings, link lists and tables of a content page → items in page order.

        Item: {group, title, url, kind} for links; table rows also carry `row` (header → cell)."""
        items, by_url, pending = [], {}, []
        group = ""
        pat = re.compile(
            r'(?P<table><table\b[^>]*>.*?</table>)'
            r'|<h[1-4]\b[^>]*>(?P<h>.*?)</h[1-4]>'
            r'|<a\b[^>]*data-toggle="(?:collapse|tab)"[^>]*>(?P<acc>.*?)</a>'
            r'|<a\b(?P<aattr>[^>]*)>(?P<atext>.*?)</a>', re.S)
        generic = {"", "ბმული", "სრულად", "ნახვა", "ბიოგრაფია", "იხილეთ აქ", "ფორმა", "link"}

        def add(item):
            u = item.get("url")
            if u and u in by_url:
                old = by_url[u]
                if not old["title"] and item["title"]:
                    old["title"] = item["title"]
                return
            if u:
                by_url[u] = item
            items.append(item)

        for m in pat.finditer(main):
            if m.group("table"):
                tbl = _H._tables(m.group("table"))[0]
                if tbl["title"] and not tbl["headers"] and not tbl["rows"]:
                    group = tbl["title"]
                    continue
                tgroup = tbl["title"] or group
                for r in tbl["rows"]:
                    cells = [c for c in r["cells"] if c]
                    if not cells:
                        continue
                    row = {}
                    for i, c in enumerate(r["cells"]):
                        h = tbl["headers"][i] if i < len(tbl["headers"]) else f"col{i + 1}"
                        if c and h != "ID":
                            row[h or f"col{i + 1}"] = c
                    urls = [_abs(h) for h in r["links"] if not h.lower().startswith(("mailto:", "tel:",
                                                                                       "javascript"))]
                    it = {"group": tgroup, "title": " | ".join(cells)[:300], "url": urls[0] if urls else None,
                          "kind": _kind_of(urls[0]) if urls else "row", "row": row}
                    if len(urls) > 1:
                        it["other_urls"] = urls[1:]
                    if r["attrs"].get("year"):
                        it["year"] = r["attrs"]["year"]
                    add(it)
            elif m.group("h") is not None or m.group("acc") is not None:
                h = _text(m.group("h") if m.group("h") is not None else m.group("acc"))
                if h:
                    group = h
                    for it in pending:          # an image link before its caption (council, management)
                        it["title"] = h
                    pending = []
            else:
                href = re.search(r'href="([^"]*)"', m.group("aattr") or "")
                if not href:
                    continue
                h = _html.unescape(href.group(1)).strip()
                if not h or h.startswith(("#", "javascript", "mailto:", "tel:")):
                    continue
                url = _abs(h)
                title = _text(m.group("atext"))
                if not title:
                    alt = re.search(r'<img[^>]*\balt="([^"]+)"', m.group("atext") or "")
                    title = _clean(alt.group(1)) if alt else ""
                if not title and _kind_of(url) == "page":
                    if url not in by_url:
                        it = {"group": group, "title": "", "url": url, "kind": "page"}
                        pending.append(it)
                        add(it)
                    continue
                if title in generic:
                    fname = urllib.parse.unquote(urllib.parse.urlparse(url).path.rsplit("/", 1)[-1])
                    title = "" if title in ("", "ბიოგრაფია") and _kind_of(url) == "page" else title
                    if not title or title in generic:
                        title = group if _kind_of(url) == "page" else (fname or group)
                add({"group": group, "title": title, "url": url, "kind": _kind_of(url)})
        return items

    def documents(self, section: str, year: Optional[int] = None, group: Optional[int] = None) -> dict:
        """
        One of SARAS's document / list pages as items (group heading, title, url, kind: pdf / doc /
        xlsx / matsne / file / page / external; table rows also carry `row`). `section` from
        sections(). continuing_education takes year (e.g. 2024; default = the site's current year);
        public_info without group lists the file groups (number, title, update frequency, group id),
        with group=<group_id> it lists that group's files (title, posting date, url). Cached 1 h; PDFs are
        readable with pdf_get_text. Links only for the standards (copyright).
        """
        key = str(section or "").strip().lower()
        if key not in self.SECTIONS:
            return self._err(f"unknown section {section!r}; call sections() — allowed: {sorted(self.SECTIONS)}")
        params = {}
        path = self.SECTIONS[key][0]
        if year not in (None, ""):
            if key != "continuing_education":
                return self._err("year applies only to section 'continuing_education'")
            if isinstance(year, bool) or not isinstance(year, int) or not 2000 <= year <= 2100:
                return self._err(f"year must be an integer like 2024, got {year!r}")
            params["year"] = year
        if group not in (None, ""):
            if key != "public_info":
                return self._err("group applies only to section 'public_info'")
            if isinstance(group, bool) or not isinstance(group, int) or group < 1:
                return self._err(f"group must be a positive integer from documents('public_info'), got {group!r}")
            path = f"/ka/PublicInfo/FilesList/{group}"
        raw, url, err = self._page(path, params)
        if err in ("http_500", "http_404"):
            return self._err(f"saras.gov.ge has no such page ({url}, {err.replace('_', ' ').upper()})")
        if err:
            return self._err(err)
        main = _H._main(raw)
        h1 = re.search(r'<h1[^>]*class="page-title"[^>]*>(.*?)</h1>', main, re.S)
        title = _text(h1.group(1)) if h1 else self.SECTIONS[key][2]
        items = self._parse_listing(main)
        if key == "public_info" and group in (None, ""):
            groups = []
            for it in items:
                m = re.search(r"/ka/PublicInfo/FilesList/(\d+)", it.get("url") or "")
                if m:
                    row = list(it.get("row", {}).values())
                    groups.append({"group_id": int(m.group(1)), "number": row[0] if row else "",
                                   "title": row[1] if len(row) > 1 else it["title"],
                                   "update_frequency": row[2] if len(row) > 2 else "",
                                   "category": it["group"], "url": it["url"]})
            items = groups
        elif key == "public_info":
            for it in items:
                vals = list(it.get("row", {}).values())
                if len(vals) >= 2:
                    it["title"] = vals[0]
                    it["date"] = _H._iso(vals[1])
        elif key == "continuing_education":
            sel = re.search(r'<select[^>]*id="Year".*?</select>', raw, re.S)
            if sel:
                cur = re.search(r'selected="selected" value="(\d{4})"', sel.group(0))
                params["year"] = int(cur.group(1)) if cur else params.get("year")
            if params.get("year"):              # the page hides other years' rows with JS (data-year)
                items = [it for it in items if not it.get("year") or it["year"] == str(params["year"])]
        if not items and key not in ("public_info", "vacancies"):
            return self._err(f"saras.gov.ge page {url} has no recognisable items (structure changed?)")
        out = self._result(section=key, label=self.SECTIONS[key][1], page_title=title, total=len(items),
                           items=items, complete=True, source_url=url)
        if params.get("year"):
            out["year"] = params["year"]
        if group not in (None, ""):
            out["group"] = group
        if key in self.COPYRIGHT_SECTIONS:
            out["copyright_note"] = COPYRIGHT_NOTE
        if key == "vacancies" and not items:
            out["note"] = "no open vacancies listed"
        if key == "public_info" and group not in (None, "") and not items:
            out["note"] = "this group currently has no files"
        return out

    # ── news ──

    def news(self, query: str = "", page: int = 1) -> dict:
        """SARAS news, newest first (6 per page): title, date, summary, detail_id. `query` = the site's
        own news search (GET str=). has_more / last_page from the pager."""
        bad = _check_page(page)
        if bad:
            return self._err(bad)
        q = str(query or "").strip()
        raw, url, err = self._page("/ka/News/AllNews", {"str": q, "page": page}, cache=False)
        if err:
            return self._err(err)
        main = _H._main(raw)
        if "main-page-news" not in main:
            return self._err("saras.gov.ge news list not found (structure changed?)")
        items = []
        for block in re.split(r'<div class="col-md-12 news">', main)[1:]:
            m = re.search(r'href="/ka/News/Detail/(\d+)"', block)
            if not m:
                continue
            title = re.search(r"<h3>(.*?)</h3>", block, re.S)
            when = re.search(r"<time>(.*?)</time>", block, re.S)
            summ = re.search(r'<div class="news-body">(.*?)</div>', block, re.S)
            items.append({"detail_id": int(m.group(1)), "title": _text(title.group(1)) if title else "",
                          "date": _H._iso(_text(when.group(1))) if when else "",
                          "summary": _text(summ.group(1)) if summ else "",
                          "url": f"{self.BASE}/ka/News/Detail/{m.group(1)}"})
        if page > 1 and not items:
            return self._err(f"page {page} is beyond the last page of the news list")
        pager = re.search(r'<ul class="pagination">(.*?)</ul>', raw, re.S)
        nums = [int(n) for n in re.findall(r"page=(\d+)", pager.group(1))] if pager else []
        return self._result(query=q or None, page=page, per_page=self.NEWS_PER_PAGE, items=items,
                            has_more=any(n > page for n in nums), highest_linked_page=max(nums) if nums else page,
                            source_url=url)

    def news_item(self, detail_id: int) -> dict:
        """One news item: title, date, full text, links in the text, image url."""
        bad = _H._check_id(detail_id)
        if bad:
            return self._err(bad)
        raw, url, err = self._page(f"/ka/News/Detail/{detail_id}", cache=False)
        if err == "http_500":
            return self._err(f"no news item with detail_id {detail_id} (site answered HTTP 500)")
        if err:
            return self._err(err)
        main = _H._main(raw)
        title = re.search(r'<div class="detail-news-title">\s*<h1>(.*?)</h1>', main, re.S)
        if not title or not _text(title.group(1)):
            return self._err(f"no news item with detail_id {detail_id}")
        when = re.search(r"<time>(.*?)</time>", main, re.S)
        body = re.search(r'<div class="full-text">(.*?)</div>\s*</div>', main, re.S)
        text_html = body.group(1) if body else ""
        img = re.search(r'href="(/ka/News/GetNewsImage/\d+)"', main)
        return self._result(detail_id=detail_id, title=_text(title.group(1)),
                            date=_H._iso(_text(when.group(1))) if when else "",
                            text=_text(text_html),
                            links=[_abs(h) for h in re.findall(r'href="([^"#][^"]*)"', text_html)],
                            image_url=_abs(img.group(1)) if img else None, complete=True, source_url=url)


# ══════════════════════════════════════════════════════════════
#  Live test (real internet, paced)
# ══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    reg, gd, aud = SarasRegistersAPI(), SarasGuidanceAPI(), AuditorRegistryAPI()
    failures = []

    def check(label, ok, detail=""):
        print(f"CHECK {'OK  ' if ok else 'FAIL'} {label}" + (f" — {detail}" if detail else ""))
        if not ok:
            failures.append(label)

    r = reg.public_notices()
    check("notices list", "items" in r and len(r["items"]) > 0, str(r.get("error") or len(r.get("items", []))))
    if r.get("items"):
        first = r["items"][0]
        d = reg.public_notice(first["detail_id"])
        check("notice detail", d.get("reg_no") == first["reg_no"] and bool(d.get("files")),
              str(d.get("error") or d.get("files", [])[:1]))
    r = reg.public_notices(kind="fine")
    check("notices kind=fine", "items" in r and all(i["document_type_en"] == "fine" for i in r["items"]),
          str(r.get("error") or len(r["items"])))
    r = reg.public_notice(1)
    check("notice removed id → error", "error" in r, str(r.get("error"))[:80])
    r = reg.certified_accountants(last_name="აბაიაძე")
    check("certified accountants", r.get("items") and r["items"][0]["last_name"].startswith("აბაიაძე"),
          str(r.get("error") or len(r.get("items", []))))
    if r.get("items"):
        d = reg.certified_accountant(r["items"][0]["detail_id"])
        check("certified accountant detail", bool(d.get("fields")), str(d.get("error") or list(d.get("fields", {}))[:3]))
    r = reg.aml_accountants(last_name="აბა")
    check("aml accountants", isinstance(r.get("total"), int) and r["total"] >= 1, str(r.get("error") or r.get("total")))
    r = reg.aml_firms(id_code="404522600")
    check("aml firms by code", r.get("total") == 1, str(r.get("error") or r.get("total")))
    if r.get("items"):
        d = reg.aml_firm(r["items"][0]["detail_id"])
        check("aml firm detail", bool(d.get("fields")), str(d.get("error") or ""))
    r = aud.cities()
    check("cities", r.get("total", 0) > 10, str(r.get("error") or r.get("total")))
    r = aud.firms(pie_authority=True)
    check("firms pie_authority", isinstance(r.get("total"), int) and r["total"] >= 1, str(r.get("error") or r.get("total")))
    r = aud.auditors(working_place="მოორ")
    check("auditors working_place", r.get("items") and r["items"][0].get("detail_id"), str(r.get("error") or r.get("total")))
    if r.get("items"):
        d = aud.auditor(r["items"][0]["detail_id"])
        check("auditor detail", bool(d.get("fields")) and "sanctions" in d, str(d.get("error") or ""))
    d = aud.firm(279, sections=["info", "insurance", "owners"])
    check("firm sections", "insurance" in d and "fields" in d, str(d.get("error") or list(d)))
    r = gd.faq("ანგარიშგების წარდგენის ვადა")
    check("faq search", r.get("total", 0) >= 1, str(r.get("error") or r.get("total")))
    for sec in ("legislation", "isa", "public_info", "certificate_programmes", "vacancies"):
        r = gd.documents(sec)
        check(f"documents {sec}", "items" in r and (len(r["items"]) > 0 or sec == "vacancies"),
              str(r.get("error") or len(r.get("items", []))))
    r = gd.documents("public_info", group=15)
    check("documents public_info group 15", len(r.get("items", [])) > 0, str(r.get("error") or len(r["items"])))
    r = gd.news()
    check("news list", len(r.get("items", [])) > 0, str(r.get("error") or len(r["items"])))
    if r.get("items"):
        d = gd.news_item(r["items"][0]["detail_id"])
        check("news item", bool(d.get("text")), str(d.get("error") or len(d.get("text", ""))))
    print(f"\n{'ALL OK' if not failures else 'FAILED: ' + ', '.join(failures)}")
    sys.exit(1 if failures else 0)
