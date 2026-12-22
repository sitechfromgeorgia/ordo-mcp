#!/usr/bin/env python3
"""
MS MAPS and the municipalities' online applications — anonymous public endpoints only.

  * MsMapsAPI          — ms.gov.ge/msmap ("MSDA ერთიანი რუკა", one national map for every
                         municipality): what is at a point / on a cadastral parcel (parcel, zone,
                         construction permits and other applications, restriction zones), text
                         search (cadastral code, document number, street), the layer catalogue,
                         suggested map views, and a paged search of the applications layer
                         (permits, land-use conditions, legalisation, outdoor advertising …).
  * MsApplicationsAPI  — letters.ms.gov.ge public section: the register of applications filed
                         with a municipality and one case with its documents, the municipality's
                         answers and the attached files (drawings, orders).

Sources (all answer without sign-in; verified 2026-12-03):
  https://ms.gov.ge/core-api/v1/layers-tree/                       GET   layer tree (~0.9 MB)
  https://ms.gov.ge/core-api/v1/search/search-by-xy                POST  {lrIds, x=lon, y=lat, zoom}
  https://ms.gov.ge/core-api/v1/search/unified-search              POST  {searchText}
  https://ms.gov.ge/core-api/v1/map-view/                          GET   suggested map views
  https://geoserver1.ms.gov.ge/geoserver/ms_maps_main/wfs          GET   WFS 2.0 GetFeature (JSON)
  https://api.municipal.gov.ge/ms/public/case/applications         POST  register (filter: documentNo)
  https://api.municipal.gov.ge/ms/public/case/{id}/documents       POST  case + document chain
  https://api.municipal.gov.ge/ms/public/case/{id}/document/{doc}  POST  form values, files, parcel
  https://api.municipal.gov.ge/translations/load-all               POST  labels of categories / fields

Facts the code depends on:
  * search-by-xy answers HTTP 500 for the whole request when one data source fails (seen: the
    applications layers at a Tbilisi point), so layers are queried per data-source type, <= 170
    ids per call, and a failed chunk is reported (`failed_chunks`, `partial`) — never hidden.
  * The applications layer `msm_z__uni_integration_item_letters` is not in the GeoServer
    capabilities list but is the layer the public map draws; the owner approved reading it
    (2026-12-03). CQL uses LAT LON order in WFS 2.0 (BBOX(geometry, lat1, lon1, lat2, lon2),
    POINT(lat lon)); the JSON answer is lon, lat. `create_time` is Georgia local time labelled Z.
    Old rows carry no cadastral code / date / parent id.
  * The map has its own client ids (Batumi 296639) — different from the platform's municipality
    ids (Batumi 2715). The link is resolved from DATA: the newest document numbers of the
    municipality (letters register) are looked up in the layer. Nothing is hard-coded.
  * Attribute text of the map's own layers is Georgian typed on a Latin keyboard ("baTUmi");
    it is transliterated, the original is kept under `raw`.

PERSONAL DATA (owner decision 2026-12-03): object data is always returned; a private applicant's
or parcel owner's NAME and personal number only with include_personal=True; e-mails, phones, home
addresses, birth dates never; identity documents and powers of attorney are never listed. The
parsers build their output from a whitelist.

NOT wrapped: MS MAPS object attachments, file manager, thematic maps, client list (HTTP 401), the
3D / oblique views (sign-in), letters private routes, anything that changes state.

Zero dependencies (stdlib only).
"""

import json
import re
import sys
import time
import urllib.parse
from datetime import timedelta
from typing import Optional

from agencies_api import AUTHORITY_ADMIN_BODY
from municipal_api import API, _MunicipalBase, _georgia_date, _is_int, _iso_day, _page_meta
from registries_api import _cadastral

__all__ = ["MsMapsAPI", "MsApplicationsAPI"]

MAP_SITE = "https://ms.gov.ge/msmap/"
CORE = "https://ms.gov.ge/core-api/v1"
WFS = "https://geoserver1.ms.gov.ge/geoserver/ms_maps_main/wfs"
LETTERS_LAYER = "ms_maps_main:msm_z__uni_integration_item_letters"
LETTERS_SITE = "https://letters.ms.gov.ge"
PARCEL_LAYER = "NAPR"
BOUNDARY_TABLE = "MSM_Z__GIS_DATA_00032"       # municipal boundary: carries the platform's municipality id
CHUNK = 170
TREE_TTL = 6 * 3600
LABELS_TTL = 12 * 3600

MAP_WARNING = {
    "ka": ("MS MAPS (ms.gov.ge/msmap) საცნობარო რუკაა: გეომეტრია მიახლოებითია, შრეები სხვადასხვა დროს "
           "ახლდება; იურიდიული ძალა აქვს მხოლოდ ოფიციალურ დოკუმენტს (ნებართვა, ამონაწერი, დადგენილება)."),
    "en": ("MS MAPS is a reference map: geometry is approximate, layers are updated at different times "
           "and may be incomplete. Only the official record (the permit, the registry extract, the "
           "council resolution) is authoritative."),
    "agent_instruction": ("Cite the document number and the returned URL. 'Nothing found at this point' "
                          "is not proof that no permit or restriction exists. Zone coefficients (K1/K2/K3) "
                          "come from the map layer - confirm them in the municipality's zoning act."),
}
LETTERS_WARNING = {
    "ka": ("letters.ms.gov.ge — მუნიციპალიტეტის ელექტრონული განცხადებების საჯარო ნაწილი. მონაცემი "
           "საცნობაროა; ოფიციალურია მუნიციპალიტეტის ხელმოწერილი დოკუმენტი. განმცხადებლის სახელი და "
           "პირადი ნომერი მხოლოდ include_personal=True-ზე ბრუნდება."),
    "en": ("letters.ms.gov.ge public section: applications filed with a municipality and its answers. "
           "Reference data - the municipality's signed document prevails. A private applicant's name and "
           "personal number are returned only with include_personal=True; e-mails, phones, home "
           "addresses and identity documents never."),
    "agent_instruction": ("Cite the document number and URL. Status / result labels/codes are decoded "
                          "from the site's own bundle maps (document_status_label/code, result_type_label/"
                          "code, case_status_label, incoming_type, direction_group); the underlying signed "
                          "document prevails - do not infer an outcome from a code alone."),
}
# Site-decoded meanings (Angular lazy chunk docStatusMap / docResultTypeMap / caseStatusMap; live 2026-12-23).
DOCUMENT_STATUS_LABELS = {
    0: "მონახაზი", 1: "მიმდინარე", 3: "უარყოფა", 5: "გაუქმებული",
    7: "დასრულებული", 8: "ხელმოსაწერი", 10: "წაშლილი",
}
DOCUMENT_STATUS_CODES = {
    0: "draft", 1: "in_progress", 3: "rejected", 5: "cancelled",
    7: "completed", 8: "awaiting_signature", 10: "deleted",
}
RESULT_TYPE_LABELS = {
    1: "თანხმობა", 2: "უარი", 3: "შუალედური", 4: "განუხილველი",
    5: "პირობადადებული", 6: "გადაგზავნილი", 7: "ინფორმაციული",
    9: "ვადაგაგრძელებული", 13: "შეწყვეტილი",
    21: "დაჩქარებულ მომსახურებაზე უარი", 23: "ძალადაკარგული",
}
RESULT_TYPE_CODES = {
    1: "approval", 2: "refusal", 3: "intermediate", 4: "unreviewed",
    5: "conditional", 6: "forwarded", 7: "informational", 9: "extended",
    13: "terminated", 21: "expedited_service_refused", 23: "invalidated",
}
CASE_STATUS_LABELS = {"CLOSED": "დახურული", "IN_PROGRESS": "მიმდინარე", "DRAFT": "მონახაზი"}
CASE_STATUS_CODES = {"CLOSED": "closed", "IN_PROGRESS": "in_progress", "DRAFT": "draft"}
# incomingTypeId -> (semantic incoming type, direction group); 20 seen in the bundle only; 15 unknown.
INCOMING_TYPES = {
    2: ("application", "applicant"),
    4: ("municipal_answer", "municipality"),
    12: ("municipal_answer_legacy", "municipality"),
    13: ("municipal_decision", "municipality"),
    16: ("applicant_letter", "applicant"),
    20: ("municipal_document", "municipality"),
}
PERSONAL_WARNING = {
    "ka": ("განმცხადებლის / მესაკუთრის სახელი და პირადი ნომერი კერძო პირის პერსონალური მონაცემია: "
           "გამოიყენეთ მხოლოდ კვლევის შიდა ანალიზისთვის და ნუ გამოაქვეყნებთ."),
    "en": "Applicants' / owners' names and personal numbers are private persons' personal data.",
    "agent_instruction": ("Use these fields only for a concrete research question (confirming identity "
                          "with person_find, linking applications of one person). Do not print full "
                          "personal numbers in text meant for publication; a name match is not an "
                          "identity match."),
}

# point_info layer groups → substrings of the tree's TOP-LEVEL group names / data-source types
LAYER_GROUPS = {
    "applications": {"types": ("UNIVERSAL_INTEGRATION", "TBILISI_ARCHITECTURE")},
    "zoning": {"tops": ("მიწათსარგებლობის გენგეგმა", "მუნიციპალური გეგმები")},
    "restrictions": {"tops": ("შეზღუდვის ზონები",)},
    "property": {"tops": ("მუნიციპალური ქონება",)},
    "boundaries": {"tops": ("საზღვრები", "სამისამართო")},
    "infrastructure": {"tops": ("ინფრასტრუქტურა", "ტრანსპორტი", "გამწვანება", "ჰიდროგრაფია",
                                "ადგილი და ლოკაცია", "მიწის საფარი")},
}
GROUP_ALIASES = {"planning": ("applications", "zoning", "restrictions"), "all": tuple(LAYER_GROUPS)}

# Latin-keyboard Georgian → Georgian script (the map's own attribute tables)
_TRANSLIT = {"a": "ა", "b": "ბ", "g": "გ", "d": "დ", "e": "ე", "v": "ვ", "z": "ზ", "T": "თ", "i": "ი",
             "k": "კ", "l": "ლ", "m": "მ", "n": "ნ", "o": "ო", "p": "პ", "J": "ჟ", "r": "რ", "s": "ს",
             "t": "ტ", "u": "უ", "f": "ფ", "q": "ქ", "R": "ღ", "y": "ყ", "S": "შ", "C": "ჩ", "c": "ც",
             "Z": "ძ", "w": "წ", "W": "ჭ", "x": "ხ", "j": "ჯ", "h": "ჰ"}
_NO_TRANSLIT_KEYS = {"link", "bmuli", "sakrebulo", "url", "uid", "sys_geometry_type", "sys_geomet"}
_DROP_ATTRS = re.compile(r"^(geometry|wktshape|shape_?\w*|objectid\w*|sys_geom\w*|fid|gid)$", re.I)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<!\d)(?:\+?995[\s-]?)?5\d{2}[\s-]?\d{2}[\s-]?\d{2}[\s-]?\d{2}(?!\d)")
_PID = re.compile(r"(?<!\d)\d{11}(?!\d)")
OMITTED = "[omitted]"


def to_georgian(text: str) -> str:
    """'baTUmi' → 'ბათუმი' (unknown capitals fall back to their lower-case letter)."""
    return "".join(_TRANSLIT.get(ch) or _TRANSLIT.get(ch.lower(), ch) for ch in text)


def _looks_latin_georgian(key: str, val: str) -> bool:
    if key.lower() in _NO_TRANSLIT_KEYS or not re.search(r"[A-Za-z]{2}", val):
        return False
    if re.search(r"https?:|www\.|\\|/|@|\.(pdf|docx?|jpe?g|png)\b", val, re.I):
        return False
    return not re.search(r"[ა-ჰ]", val)


def _scrub(text: str, keep_pid: bool = False) -> str:
    """Contact details out of free text; 11-digit numbers too unless keep_pid."""
    text = _PHONE.sub(OMITTED, _EMAIL.sub(OMITTED, text))
    return text if keep_pid else _PID.sub(OMITTED, text)


def _attrs(rec: dict) -> dict:
    """A map-layer record → {"attributes": {...}, "raw": {...}} without geometry / bookkeeping."""
    out, raw = {}, {}
    for k, v in rec.items():
        if _DROP_ATTRS.match(k) or v in (None, ""):
            continue
        if isinstance(v, (dict, list)):
            continue
        if isinstance(v, str):
            v = v.strip()
            if not v:
                continue
            clean = _scrub(v)
            if _looks_latin_georgian(k, clean):
                raw[k] = clean
                clean = to_georgian(clean)
            out[k] = clean
        else:
            out[k] = v
    res = {"attributes": out}
    if raw:
        res["raw"] = raw
    return res


def _wkt_points(wkt) -> list:
    """All (x, y) pairs of a WKT string."""
    if not isinstance(wkt, str):
        return []
    return [(float(a), float(b)) for a, b in re.findall(r"(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)", wkt)]


def _wkt_centre(wkt) -> Optional[tuple]:
    """(lon, lat) — mean of the vertices; None unless the WKT is plausible EPSG:4326 in Georgia."""
    pts = _wkt_points(wkt)
    if not pts:
        return None
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    lon = sum(p[0] for p in pts) / len(pts)
    lat = sum(p[1] for p in pts) / len(pts)
    return (round(lon, 7), round(lat, 7)) if _in_georgia(lon, lat) else None


def _in_georgia(lon, lat) -> bool:
    return (isinstance(lon, (int, float)) and isinstance(lat, (int, float))
            and not isinstance(lon, bool) and not isinstance(lat, bool)
            and 39.9 <= lon <= 46.8 and 41.0 <= lat <= 43.7)


def _map_url(lon, lat, zoom: int = 18) -> str:
    return f"{MAP_SITE}#C={lon}-{lat}@Z={zoom}"


def _case_url(case_id) -> Optional[str]:
    return f"{LETTERS_SITE}/public/document-details/{case_id}" if _is_int(case_id) else None


def _flatten_tree(root: dict) -> list:
    """The layer tree → flat list of layers with their group path."""
    out = []

    def walk(node, path):
        if not isinstance(node, dict):
            return
        typ = node.get("type")
        name = ((node.get("lrGroup") or {}).get("name") or "").strip()
        if typ == "LAYER" and isinstance(node.get("lr"), dict):
            lr = node["lr"]
            m = re.search(r"universal_integration_group_id\s*=\s*(\d+)", lr.get("filterGeneratedSql") or "")
            out.append({
                "id": lr.get("id"), "name": re.sub(r"\s+", " ", lr.get("name") or "").strip(),
                "name_en": (lr.get("nameEn") or "").strip() or None,
                "path": list(path), "top_group": path[0] if path else None,
                "source_type": lr.get("lrDsType"), "dataset": (lr.get("lrDsName") or "").strip() or None,
                "table": lr.get("lrDsTableName"), "dataset_id": lr.get("lrDsId"),
                "application_group_id": int(m.group(1)) if m else None,
                "ext_detail_id": lr.get("extSystemLayerDetailId"),
                "filter": re.sub(r"\s+", " ", lr.get("filterGeneratedSql") or "").strip() or None,
                "wms_urls": [u.strip() for u in (lr.get("wmsUrls") or "").split(",") if u.strip()],
                "external_wms": (lr.get("wmsUrls") or "").split(",")[0] or None,
            })
        for child in node.get("children") or []:
            walk(child, path + [name] if typ == "GROUP" and name else path)

    walk(root, [])
    return [x for x in out if _is_int(x["id"])]


class _MsBase(_MunicipalBase):
    KIND = "municipal_platform"

    def _json(self, url: str, body=None):
        """→ (parsed, None) or (None, error dict). Lists are allowed (unlike _call)."""
        raw, err = self._fetch_raw(url, body=body)
        if err:
            if err.get("api_keyword") is None:
                err.pop("api_keyword", None)
            return None, err
        try:
            return json.loads(raw), None
        except json.JSONDecodeError:
            m = re.search(r"<(?:ows:)?ExceptionText>(.*?)</", raw or "", re.S)
            if m:
                return None, {"error": "GeoServer: " + re.sub(r"\s+", " ", m.group(1)).strip()[:300],
                              "error_code": "site_error"}
            return None, {"error": "the service answered something that is not JSON",
                          "error_code": "layout_changed", "raw": (raw or "")[:200]}

    def _base(self, source: str, url: str) -> dict:
        return {"source": source, "url": url, "body": self.BODY,
                "authority_level": AUTHORITY_ADMIN_BODY, "kind": self.KIND, "binding": self.BINDING}


class MsApplicationsAPI(_MsBase):
    """letters.ms.gov.ge — public register of applications filed with a municipality."""

    ORIGIN = LETTERS_SITE
    BODY = "მუნიციპალიტეტი — ელექტრონული განცხადებები (letters.ms.gov.ge)"
    BINDING = ("an application and the municipality's answer as shown by the platform — the signed "
               "document is the administrative act, this listing is not")
    WARNING = LETTERS_WARNING
    MAX_LIMIT = 50
    DIRECTIONS = {2: "application", 4: "municipal_answer"}
    _labels = {"at": 0.0, "map": None}          # class-level: the translation table is ~6.7 MB

    # labels of form fields
    _NEVER = re.compile(r"ფოსტა|mail|ტელეფონ|მობილურ|ტელ\.|დაბადებ|საცხოვრებელი|ფაქტობრივი მისამართ|"
                        r"იურიდიული მისამართ|რეგისტრაციის მისამართ|საკონტაქტო", re.I)
    _OPT_IN = re.compile(r"სახელი|გვარი|პირადი\s*(ნომ|N|№)|საიდენტიფიკაციო|დამკვეთ|მესაკუთრ|განმცხადებ|"
                         r"წარმომადგენ|სპეციალისტ|არქიტექტორ|ავტორი|ხელმომწერ", re.I)
    _IDENTITY = re.compile(r"პირადობ|პასპორტ|მინდობილობ|რწმუნებულებ|ID ბარათ|დაბადების მოწმ|"
                           r"პირადი ნომრის", re.I)

    # ── labels ──────────────────────────────────────────────────

    def _label_map(self) -> Optional[dict]:
        box = MsApplicationsAPI._labels
        if box["map"] is not None and time.monotonic() - box["at"] < LABELS_TTL:
            return box["map"]
        res = self._call("/translations/load-all", body={})
        data = self._data(res) if "error" not in res else None
        if not isinstance(data, list):
            return box["map"]                     # stale labels beat none; None on a first failure
        box["map"] = {e.get("keyword"): ((e.get("translations") or {}).get("ge") or "").strip()
                      for e in data if isinstance(e, dict) and e.get("keyword")}
        box["at"] = time.monotonic()
        return box["map"]

    @staticmethod
    def _tx(labels: Optional[dict], keyword) -> Optional[str]:
        if not keyword or not labels:
            return None
        return re.sub(r"\s+", " ", labels.get(keyword) or "").strip() or None

    def _nomenclature(self, noms, labels) -> dict:
        cats, extra = [], {}
        for n in noms or []:
            if not isinstance(n, dict):
                continue
            chain = [self._tx(labels, c.get("translationKeyword")) for c in n.get("categories") or []
                     if isinstance(c, dict)]
            chain = [c for c in chain if c]
            if chain:
                cats.append(chain)
            for key, out in (("action", "action"), ("parentAction", "action_group")):
                lab = self._tx(labels, (n.get(key) or {}).get("translationKeyword")) if isinstance(
                    n.get(key), dict) else None
                if lab:
                    extra[out] = lab
            stages = [self._tx(labels, s.get("translationKeyword")) for s in n.get("stages") or []
                      if isinstance(s, dict)]
            if any(stages):
                extra["stages"] = [s for s in stages if s]
            if _is_int(n.get("classId")):
                extra["building_class"] = n["classId"]
        return {"categories": cats, **extra}

    # ── rows ────────────────────────────────────────────────────

    def _row(self, r: dict, labels, personal: bool) -> dict:
        cid = r.get("caseId") if _is_int(r.get("caseId")) else r.get("id")
        is_person = bool(r.get("person")) or not (r.get("organizationName") or r.get("orgCode"))
        out = {
            "case_id": cid, "document_id": r.get("id"), "document_no": r.get("documentNo"),
            "case_no": r.get("caseNo"), "registered_on": _georgia_date(r.get("registrationDate")),
            "deadline": (r.get("deadLineDate") or None), "case_status": r.get("caseStatus"),
            "document_status_id": r.get("documentStatus"), "result_type_id": r.get("resultTypeId"),
            "answered": r.get("answered"), "municipality_id": r.get("clientId"),
            "direction": self.DIRECTIONS.get(r.get("incomingTypeId"), "other"),
            "incoming_type_id": r.get("incomingTypeId"),
            "incoming_type": (INCOMING_TYPES.get(r.get("incomingTypeId")) or (None, None))[0],
            "direction_group": (INCOMING_TYPES.get(r.get("incomingTypeId")) or (None, None))[1],
            "case_status_label": CASE_STATUS_LABELS.get(r.get("caseStatus")),
            "case_status_code": CASE_STATUS_CODES.get(r.get("caseStatus")),
            "document_status_label": DOCUMENT_STATUS_LABELS.get(r.get("documentStatus")),
            "document_status_code": DOCUMENT_STATUS_CODES.get(r.get("documentStatus")),
            "result_type_label": RESULT_TYPE_LABELS.get(r.get("resultTypeId")),
            "result_type_code": RESULT_TYPE_CODES.get(r.get("resultTypeId"))
            if _is_int(r.get("resultTypeId")) else None,
            "parent_document_id": r.get("parentDocId"),
            **self._nomenclature(r.get("caseNomenclatures") or r.get("nomenclatures"), labels),
            "applicant_type": "natural_person" if is_person else "organization",
            "url": _case_url(cid), "authority_level": AUTHORITY_ADMIN_BODY,
        }
        if not is_person:
            org = {"name": (r.get("organizationName") or "").strip() or None}
            raw_code = str(r.get("orgCode") or "").strip()
            if re.fullmatch(r"\d{9}", raw_code):
                org["code"] = raw_code
            elif raw_code:
                org["code_withheld"] = "not a 9-digit company code (possibly an individual's personal number)"
            out["organization"] = org
        elif personal and (r.get("firstName") or r.get("lastName")):
            out["applicant"] = {"first_name": (r.get("firstName") or "").strip() or None,
                                "last_name": (r.get("lastName") or "").strip() or None,
                                "match": "name_only"}
        return {k: v for k, v in out.items() if v is not None or k in ("case_id", "document_no")}

    def list(self, municipality_id: int = 41, document_no: str = "", page: int = 1, limit: int = 20,
             include_personal: bool = False, municipality_ids=None, sort: str = "desc") -> dict:
        """
        Applications filed with a municipality (or several/all), newest first by default.

        municipality_id: the platform's id (Tbilisi 41, Batumi 2715, Kutaisi 110 …). Use None or
        "all", or municipality_ids="all", for all municipalities (server-side union, ~308k rows).
        municipality_ids: "all" or a non-empty list of up to 100 positive integer ids; overrides
        municipality_id. document_no: exact application number (e.g. "1426336394-91") — the only
        other server filter (undocumented filters such as status/date/category are ignored by the
        API and therefore not accepted here). page 1-based, limit 1..50 (the API accepts 100 but
        this wrapper keeps 50). sort: "desc" (newest first) or "asc". include_personal: add a
        private applicant's first / last name.

        Returns {source, url, municipality_id, municipality_ids, scope, sort, total, total_pages,
        page, page_size, has_more, items, warning}. Item: case_id, document_no, registered_on,
        deadline, categories (label chains), document_status_id + label/code, result_type_id +
        label/code, incoming_type + direction (and direction_group), answered, applicant_type,
        organization {name, code} for legal entities (only a 9-digit company code is exposed),
        case_status (where present), url.
        """
        if municipality_ids is not None:
            if isinstance(municipality_ids, str) and municipality_ids.strip().lower() == "all":
                ids = []
            elif isinstance(municipality_ids, (list, tuple)) and municipality_ids:
                if len(municipality_ids) > 100 or not all(_is_int(v, 1, 10 ** 7) for v in municipality_ids):
                    return self._fail("municipality_ids must be 'all' or a list of up to 100 positive integers")
                ids = [int(v) for v in municipality_ids]
            else:
                return self._fail("municipality_ids must be 'all' or a non-empty list of up to 100 positive integers")
        elif municipality_id is None or (isinstance(municipality_id, str) and municipality_id.strip().lower() == "all"):
            ids = []
        else:
            if not _is_int(municipality_id):
                return self._fail(f"municipality_id must be a positive integer, 'all' or None, got {municipality_id!r}")
            ids = [int(municipality_id)]
        if not _is_int(page):
            return self._fail(f"page must be an integer >= 1, got {page!r}")
        if not _is_int(limit, 1, self.MAX_LIMIT):
            return self._fail(f"limit must be an integer 1..{self.MAX_LIMIT}, got {limit!r}")
        sort_key = str(sort or "").strip().lower()
        if sort_key not in ("asc", "desc"):
            return self._fail(f"sort must be 'asc' or 'desc', got {sort!r}")
        data = {}
        if ids:
            data["clientIds"] = ids
        doc = re.sub(r"\s+", "", str(document_no or ""))
        if doc:
            if not re.fullmatch(r"[0-9A-Za-zა-ჰ/\-]{3,40}", doc):
                return self._fail(f"document_no does not look like an application number: {document_no!r}")
            data["documentNo"] = doc
        res = self._call("/ms/public/case/applications", params={"page": page - 1, "size": limit},
                         body={"data": data, "sort": [{"direction": sort_key.upper(),
                                                       "property": "registrationDate"}]})
        if "error" in res:
            return {**res, "warning": self.WARNING}
        rows = self._data(res)
        if not isinstance(rows, list):
            return self._fail("applications answer has no result.data list — layout changed", "layout_changed")
        labels = self._label_map()
        pg = (res.get("result") or {}).get("page") or {}
        items = [self._row(r, labels, bool(include_personal)) for r in rows if isinstance(r, dict)]
        out = {**self._base("letters.ms.gov.ge", LETTERS_SITE + "/public"),
               "municipality_id": ids[0] if len(ids) == 1 else None,
               "municipality_ids": list(ids) if ids else None,
               "scope": "selected" if ids else "all", "sort": sort_key,
               "document_no": doc or None,
               **_page_meta(pg.get("total") if isinstance(pg, dict) else None, page, limit, len(items)),
               "page": page, "page_size": limit, "items": items, "warning": self.WARNING}
        if labels is None:
            out["labels_unavailable"] = True
        if include_personal:
            out["personal_data_warning"] = PERSONAL_WARNING
        return out

    def categories(self, municipality_id: int = 41, parent_id: int = 0, is_docflow: int = 1) -> dict:
        """Public category catalogue of a municipality's applications (GET /ms/categories/flat):
        top-level categories (parent_id=0) or children of a categoryTemplateId (parent_id=<id>).
        Returns [{id, category_template_id, parent_id, name, translation_keyword, service_type,
        is_docflow, is_chancellery, is_inner, is_free, children_count, order_number, active_from,
        active_to, breadcrumb, description}]. One request; no recursive crawl."""
        if not _is_int(municipality_id):
            return self._fail(f"municipality_id must be a positive integer, got {municipality_id!r}")
        if not _is_int(parent_id, 0, 10 ** 9):
            return self._fail(f"parent_id must be an integer >= 0, got {parent_id!r}")
        if not isinstance(is_docflow, int) or isinstance(is_docflow, bool) or is_docflow not in (0, 1):
            return self._fail(f"is_docflow must be 0 or 1, got {is_docflow!r}")
        res = self._call("/ms/categories/flat",
                         params={"clientId": municipality_id, "isDocflow": int(is_docflow),
                                 "parentId": parent_id})
        if "error" in res:
            return {**res, "warning": self.WARNING}
        rows = self._data(res)
        if not isinstance(rows, list):
            return self._fail("categories answer has no result.data list — layout changed", "layout_changed")
        labels = None
        if any(isinstance(r, dict) and not (r.get("geoName") or "").strip()
               and r.get("translationKeyword") for r in rows):
            labels = self._label_map()
        items = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            name = (r.get("geoName") or "").strip() or self._tx(labels, r.get("translationKeyword"))
            items.append({
                "id": r.get("id"),
                "category_template_id": r.get("categoryTemplateId"),
                "parent_id": r.get("categoryParentId"),
                "name": name,
                "translation_keyword": (r.get("translationKeyword") or None),
                "service_type": r.get("serviceType"),
                "is_docflow": r.get("isDocflow"),
                "is_chancellery": r.get("isChancellery"),
                "is_inner": r.get("isInner"),
                "is_free": r.get("isFree"),
                "children_count": r.get("childrenCnt"),
                "order_number": r.get("orderNumber"),
                "active_from": _georgia_date(r.get("activeFromDate")),
                "active_to": _georgia_date(r.get("activeToDate")),
                "breadcrumb": [b.get("geoName") for b in r.get("breadCrumbList") or []
                               if isinstance(b, dict) and b.get("geoName")],
                "description": (r.get("description") or "").strip() or None,
            })
        return {**self._base("letters.ms.gov.ge", LETTERS_SITE + "/home"),
                "municipality_id": municipality_id, "parent_id": parent_id,
                "is_docflow": int(is_docflow), "total": len(items), "items": items,
                "warning": self.WARNING}

    # ── one case ────────────────────────────────────────────────

    def _document(self, d: dict, labels, personal: bool) -> dict:
        fields_meta, order = {}, 0
        for fs in d.get("fieldSets") or []:
            if not isinstance(fs, dict):
                continue
            sec = self._tx(labels, fs.get("translationKeyword"))
            for f in fs.get("fields") or []:
                if isinstance(f, dict) and f.get("documentFieldId") not in fields_meta:
                    fields_meta[f.get("documentFieldId")] = (sec, self._tx(labels, f.get("translationKeyword")))
        fields, files, withheld_fields, withheld_files, seen = [], [], 0, 0, set()
        for v in d.get("documentValues") or []:
            if not isinstance(v, dict) or v.get("isActive") == 0 or v.get("isLast") == 0:
                continue
            sec, lab = fields_meta.get(v.get("documentFieldId"), (None, None))
            tag = f"{sec or ''} {lab or ''}"
            fid = v.get("fileId")
            if fid:
                if fid in seen:
                    continue
                seen.add(fid)
                if self._IDENTITY.search(tag) or (lab is None and sec is None):
                    withheld_files += 1          # identity papers / unlabelled uploads: never listed
                    continue
                ext = (re.search(r"\.([A-Za-z0-9]{2,5})$", v.get("fileName") or "") or [None, None])[1]
                item = {"section": sec, "label": lab, "title": lab or sec, "extension": ext,
                        "mime": v.get("fileMimeType"), "size": v.get("fileSize"),
                        "url": f"{API}/storage/download/promise/main/{fid}"
                        if re.fullmatch(r"[0-9a-f]{24}", str(fid)) else None}
                if personal:
                    item["file_name"] = v.get("fileName")
                files.append(item)
                continue
            val = v.get("stringValue") or v.get("clobValue")
            if val in (None, "") and v.get("numberValue") is not None:
                val = v.get("numberValue")
            if val in (None, ""):
                val = v.get("dateValueStr") or None
            if val is None:
                continue
            if self._NEVER.search(tag) or (isinstance(val, str) and _EMAIL.fullmatch(val.strip())):
                withheld_fields += 1
                continue
            if self._OPT_IN.search(tag) and not personal:
                withheld_fields += 1
                continue
            if isinstance(val, str):
                val = _scrub(re.sub(r"<[^>]+>", " ", val), keep_pid=personal)
                val = re.sub(r"[ \t]+", " ", val).strip()
                if len(val) > 3000:
                    val = val[:3000].rstrip() + " …"
            key = (sec, lab, val)
            if key in seen:
                continue
            seen.add(key)
            fields.append({"section": sec, "label": lab, "value": val})
        locs = []
        for m in d.get("mapInfos") or []:
            if not isinstance(m, dict) or m.get("isActive") == 0:
                continue
            centre = _wkt_centre(m.get("wktGeometry"))
            loc = {"address": (m.get("address") or "").strip() or None,
                   "cadastral_code": m.get("cadCode") or None, "area_m2": m.get("area"),
                   "application_group_id": m.get("lrId"),
                   "lon": centre[0] if centre else None, "lat": centre[1] if centre else None,
                   "map_url": _map_url(*centre) if centre else None}
            owners = [o.get("personName") for o in m.get("owners") or [] if isinstance(o, dict)
                      and o.get("personName")]
            if owners:
                if personal:
                    loc["owners"] = [re.sub(r"\s+", " ", o).strip() for o in owners]
                    loc["owners_match"] = "name_only"
                else:
                    loc["owners_withheld"] = len(owners)
            locs.append(loc)
        incoming_id = d.get("incomingTypeId")
        status_id = d.get("documentStatus")
        result_id = d.get("resultTypeId")
        meta = d.get("documentBaseMeta") if isinstance(d.get("documentBaseMeta"), dict) else {}
        out = {"document_id": d.get("id"), "document_no": d.get("documentNo"),
               "direction": self.DIRECTIONS.get(incoming_id, "other"),
               "incoming_type_id": incoming_id,
               "incoming_type": (INCOMING_TYPES.get(incoming_id) or (None, None))[0],
               "direction_group": (INCOMING_TYPES.get(incoming_id) or (None, None))[1],
               "document_status_id": status_id,
               "document_status_label": DOCUMENT_STATUS_LABELS.get(status_id),
               "document_status_code": DOCUMENT_STATUS_CODES.get(status_id),
               "result_type_id": result_id,
               "result_type_label": RESULT_TYPE_LABELS.get(result_id),
               "result_type_code": RESULT_TYPE_CODES.get(result_id) if _is_int(result_id) else None,
               "parent_document_id": d.get("parentDocId"),
               "deadline": d.get("deadLineDate") or None,
               "registered_on": _georgia_date(d.get("registrationDate")),
               "fields": fields, "files": files, "locations": locs,
               "fees": [{"days": p.get("days"), "price": p.get("price")} for p in d.get("prices") or []
                        if isinstance(p, dict)],
               "withheld": {"fields": withheld_fields, "files": withheld_files}}
        if _is_int(meta.get("actionDocId")):
            out["action_document_id"] = meta["actionDocId"]
        if personal:
            for ext in d.get("documentExternalWithApplicant") or []:
                ap = ext.get("applicantPerson") if isinstance(ext, dict) else None
                if isinstance(ap, dict) and (ap.get("firstName") or ap.get("lastName") or ap.get("pid")):
                    pid = str(ap.get("pid") or "").strip()
                    out.setdefault("applicants", []).append({
                        "first_name": (ap.get("firstName") or "").strip() or None,
                        "last_name": (ap.get("lastName") or "").strip() or None,
                        "personal_number": pid if re.fullmatch(r"\d{9}|\d{11}", pid) else None,
                        "main": bool(ext.get("isMainApplicantPerson")),
                        "match": "id_confirmed" if re.fullmatch(r"\d{11}", pid) else "name_only"})
        return out

    def get(self, case_id: int, document_id: int = 0, include_personal: bool = False,
            document_no: str = "") -> dict:
        """
        One application case: status, categories, the chain of documents (the application, the
        municipality's answers with their signed PDF), and the form + attached files of ONE
        document (the application itself by default; pass document_id from `documents` for another).

        case_id: from list(), from an MS MAPS record (case_id) or the number in a
        letters.ms.gov.ge/public/document-details/{id} link.

        Returns {found, case {…}, documents [{document_id, document_no, direction, registered_on,
        signed_file_url (municipal answers), …}], document {fields [{section, label, value}],
        files [{label, mime, size, url}], locations [{address, cadastral_code, area_m2, lon, lat}],
        fees, withheld {fields, files}}, warning}. Files are PDFs / images readable with the PDF
        tools. Personal names / numbers: only with include_personal=True; contact details and
        identity documents never (their count is in `withheld`).
        """
        if isinstance(case_id, str) and case_id.strip().isdigit():
            case_id = int(case_id.strip())
        if isinstance(document_id, str) and document_id.strip().isdigit():
            document_id = int(document_id.strip())
        if not _is_int(case_id):
            return self._fail(f"case_id must be a positive integer, got {case_id!r}")
        if document_id and not _is_int(document_id):
            return self._fail(f"document_id must be a positive integer, got {document_id!r}")
        want_no = str(document_no or "").strip()
        if want_no and document_id:
            return self._fail("give either document_id or document_no, not both")
        personal = bool(include_personal)
        res = self._call(f"/ms/public/case/{case_id}/documents", body={"data": {}})
        if "error" in res:
            if res.get("api_keyword") == "INVALID_CASE_Id":
                return {**self._base("letters.ms.gov.ge", _case_url(case_id)), "found": False,
                        "case_id": case_id, "note": "no public case with this id", "warning": self.WARNING}
            return {**res, "warning": self.WARNING}
        data = self._data(res)
        if not isinstance(data, dict) or not isinstance(data.get("caseDoc"), dict):
            return self._fail("case answer has no caseDoc — layout changed", "layout_changed")
        labels = self._label_map()
        case = self._row(data["caseDoc"], labels, personal)
        docs = []
        for d in data.get("documents") or []:
            if not isinstance(d, dict):
                continue
            row = self._row(d, labels, personal)
            item = {k: row.get(k) for k in ("document_id", "document_no", "direction", "incoming_type_id",
                                            "incoming_type", "direction_group", "registered_on", "deadline",
                                            "document_status_id", "document_status_label",
                                            "document_status_code", "result_type_id", "result_type_label",
                                            "result_type_code", "parent_document_id")}
            official = d.get("incomingTypeId") != 2 and not d.get("person")
            fid = d.get("signedFileId") or d.get("fileId")
            if fid and re.fullmatch(r"[0-9a-f]{24}", str(fid)) and (official or personal):
                item["signed_file_url"] = f"{API}/storage/download/promise/main/{fid}"
            docs.append(item)
        target = document_id or case_id
        if want_no and not document_id:
            match = next((d["document_id"] for d in docs if str(d.get("document_no") or "").strip() == want_no
                          and _is_int(d.get("document_id"))), None)
            if match is None:
                return {**self._base("letters.ms.gov.ge", _case_url(case_id)), "found": True,
                        "case_id": case_id, "case": case, "documents": docs, "document": None,
                        "document_error": {"error": f"no document {want_no!r} in case {case_id}",
                                           "error_code": "not_found"},
                        "partial": True, "warning": self.WARNING}
            target = match
        det = self._call(f"/ms/public/case/{case_id}/document/{target}", body={"data": {}})
        out = {**self._base("letters.ms.gov.ge", _case_url(case_id)), "found": True, "case_id": case_id,
               "case": case, "documents": docs, "warning": self.WARNING}
        if "error" in det:
            out["document"] = None
            out["document_error"] = {k: det[k] for k in ("error", "error_code") if k in det}
            out["partial"] = True
        else:
            dd = self._data(det)
            out["document"] = self._document(dd, labels, personal) if isinstance(dd, dict) else None
        if labels is None:
            out["labels_unavailable"] = True
        if personal:
            out["personal_data_warning"] = PERSONAL_WARNING
        return out

    # used by MsMapsAPI to link a municipality to the map's client id
    def _newest_document_numbers(self, municipality_id: int, n: int = 30):
        res = self._call("/ms/public/case/applications", params={"page": 0, "size": n},
                         body={"data": {"clientIds": [municipality_id]},
                               "sort": [{"direction": "DESC", "property": "registrationDate"}]})
        if "error" in res:
            return None, res
        rows = self._data(res)
        return [r.get("documentNo") for r in rows or [] if isinstance(r, dict)
                and re.fullmatch(r"[0-9A-Za-z/\-]{3,40}", str(r.get("documentNo") or ""))], None


class MsMapsAPI(_MsBase):
    """ms.gov.ge/msmap — the national municipal map: identify, search, layers, applications layer."""

    ORIGIN = "https://ms.gov.ge"
    BODY = "მუნიციპალური სერვისების განვითარების სააგენტო — MS MAPS (ms.gov.ge/msmap)"
    BINDING = "a reference map — not an administrative act; the underlying document prevails"
    WARNING = MAP_WARNING
    MAX_LIMIT = 100
    MAX_VALUES = 500
    TBILISI_ARCH_WFS = "https://geosrv1.tbilisi.gov.ge/geoserv/cite/wfs"
    TBILISI_ARCH_LAYER = "cite:ARCHITECTURE_LR"
    _tree = {"at": 0.0, "layers": None}          # class-level cache of the flattened layer tree
    _client_ids = {}                             # municipality id → the map's client id

    def __init__(self, rate_limit: float = 1.0, letters: Optional[MsApplicationsAPI] = None):
        super().__init__(rate_limit)
        self._letters = letters or MsApplicationsAPI(rate_limit)

    # ── layer tree ──────────────────────────────────────────────

    def _layers(self):
        box = MsMapsAPI._tree
        if box["layers"] is not None and time.monotonic() - box["at"] < TREE_TTL:
            return box["layers"], None
        tree, err = self._json(CORE + "/layers-tree/")
        if err:
            return None, err
        flat = _flatten_tree(tree) if isinstance(tree, dict) else []
        if len(flat) < 20:
            return None, {"error": "layer tree has no layers — layout changed", "error_code": "layout_changed"}
        box["layers"], box["at"] = flat, time.monotonic()
        return flat, None

    def kinds(self) -> dict:
        """
        The application kinds drawn on the map (construction permit, land-use conditions,
        legalisation, outdoor advertising, fines …) with the group id that permits_search takes.
        Read from the live layer tree.
        """
        layers, err = self._layers()
        if err:
            return {**err, "warning": self.WARNING}
        seen = {}
        for l in layers:
            gid = l["application_group_id"]
            if l["source_type"] != "UNIVERSAL_INTEGRATION" or not gid:
                continue
            k = seen.setdefault(gid, {"group_id": gid, "name": l["name"], "name_en": l["name_en"],
                                      "section": l["path"][-1] if l["path"] else None, "layer_ids": []})
            k["layer_ids"].append(l["id"])
        items = sorted(seen.values(), key=lambda k: (k["section"] or "", k["name"]))
        return {**self._base("ms.gov.ge/msmap", MAP_SITE), "total": len(items), "items": items,
                "note": "kind = group_id or words of the name in permits_search", "warning": self.WARNING}

    def layers(self, group: str = "", query: str = "", source_type: str = "", page: int = 1,
               limit: int = 50) -> dict:
        """
        The map's layer catalogue (one national tree, ~700 layers).

        group: words of a group name on the layer's path (e.g. "გენგეგმა", "შეზღუდვის ზონები").
        query: words of the layer name (Georgian or English). source_type: MS_MAPS,
        UNIVERSAL_INTEGRATION, TBILISI_ARCHITECTURE, NAPR, EXTERNAL_SYSTEM_WMS. limit 1..100.

        Returns {total, items: [{id, name, name_en, path, top_group, source_type, dataset,
        application_group_id}], groups (top-level group → layer count), warning}.
        """
        if not _is_int(page):
            return self._fail(f"page must be an integer >= 1, got {page!r}")
        if not _is_int(limit, 1, self.MAX_LIMIT):
            return self._fail(f"limit must be an integer 1..{self.MAX_LIMIT}, got {limit!r}")
        layers, err = self._layers()
        if err:
            return {**err, "warning": self.WARNING}
        st = str(source_type or "").strip().upper()
        types = sorted({l["source_type"] for l in layers if l["source_type"]})
        if st and st not in types:
            return self._fail(f"source_type must be one of {types}, got {source_type!r}")
        gw = [w.casefold() for w in str(group or "").split()]
        qw = [w.casefold() for w in str(query or "").split()]
        hits = []
        for l in layers:
            path = " / ".join(l["path"]).casefold()
            name = f"{l['name']} {l['name_en'] or ''}".casefold()
            if (not st or l["source_type"] == st) and all(w in path for w in gw) and all(w in name for w in qw):
                hits.append({k: l[k] for k in ("id", "name", "name_en", "path", "top_group", "source_type",
                                               "dataset", "application_group_id")})
        groups = {}
        for l in layers:
            groups[l["top_group"] or ""] = groups.get(l["top_group"] or "", 0) + 1
        start = (page - 1) * limit
        rows = hits[start:start + limit]
        return {**self._base("ms.gov.ge/msmap", MAP_SITE), "layers_total": len(layers),
                **_page_meta(len(hits), page, limit, len(rows)), "page": page, "page_size": limit,
                "items": rows, "groups": groups, "point_info_groups": sorted(LAYER_GROUPS) + sorted(GROUP_ALIASES),
                "warning": self.WARNING}

    def views(self, municipality: str = "") -> dict:
        """
        Suggested map views (thematic maps prepared per municipality: general plans, transport …).
        municipality: words of the municipality name ("" = all, ~40 views).
        """
        hit = self._cached(("views",), TREE_TTL)
        if hit is None:
            data, err = self._json(CORE + "/map-view/")
            if err:
                return {**err, "warning": self.WARNING}
            if not isinstance(data, list):
                return self._fail("map-view answer is not a list — layout changed", "layout_changed")
            hit = self._store(("views",), [
                {"id": v.get("id"), "name": (v.get("name") or "").strip(), "name_en": v.get("nameEn"),
                 "municipality": (v.get("municipality") or "").strip() or None,
                 "lon": v.get("x"), "lat": v.get("y"), "zoom": v.get("zoom"),
                 "url": _map_url(v.get("x"), v.get("y"), v.get("zoom") or 12)
                 if _in_georgia(v.get("x"), v.get("y")) else MAP_SITE}
                for v in data if isinstance(v, dict)])
        words = [w.casefold() for w in str(municipality or "").split()]
        items = [v for v in hit if all(w in (v["municipality"] or "").casefold() for w in words)]
        return {**self._base("ms.gov.ge/msmap", MAP_SITE), "total": len(items), "views_total": len(hit),
                "items": items, "warning": self.WARNING}

    # ── layer metadata / datasource / features ──────────────────

    @staticmethod
    def _bbox(value):
        """'lon_min,lat_min,lon_max,lat_max' → ([floats], None) or (None, error message)."""
        try:
            box = [float(x) for x in re.split(r"[,;\s]+", str(value).strip())]
        except ValueError:
            box = []
        if len(box) != 4 or not (_in_georgia(box[0], box[1]) and _in_georgia(box[2], box[3])
                                 and box[0] < box[2] and box[1] < box[3]):
            return None, 'bbox must be "lon_min,lat_min,lon_max,lat_max" inside Georgia'
        return box, None

    @staticmethod
    def _safe_filter(text):
        """The map's layer filter, if it is a plain CQL expression; otherwise None."""
        text = re.sub(r"\s+", " ", str(text or "")).strip()
        if not text or not re.fullmatch(r"[\w\s()=<>!'.,%\-]+", text):
            return None
        return text

    @staticmethod
    def _cql_value(value):
        """A CQL literal: bare for numbers, quoted (with doubled quotes) for text."""
        s = str(value)
        if re.fullmatch(r"-?\d+(?:\.\d+)?", s):
            return s
        return "'" + s.replace("'", "''") + "'"

    def _lrds_meta(self, lr_ds_id: int):
        key = ("lrds", lr_ds_id)
        hit = self._cached(key, TREE_TTL)
        if hit is not None:
            return hit, None
        data, err = self._json(CORE + f"/lr-ds/{lr_ds_id}")
        if err:
            return None, err
        if not isinstance(data, dict):
            return None, {"error": "datasource answer is not an object — layout changed",
                          "error_code": "layout_changed"}
        meta = {
            "id": data.get("id"), "name": _scrub((data.get("name") or "").strip()) or None,
            "table_name": (data.get("tableName") or "").strip() or None,
            "geometry_column": (data.get("geomColumnName") or "").strip() or None,
            "type": data.get("type"), "style_mode": data.get("styleMode"), "active": data.get("active"),
            "last_update_time": data.get("lastUpdateTime"),
            "owner_department": _scrub((data.get("ownerMsdaAppsDepartmentName") or "").strip()) or None,
            "owner_client": _scrub((data.get("ownerMsdaAppsClientName") or "").strip()) or None,
            "wms_urls": [u.strip() for u in (data.get("wmsUrls") or "").split(",") if u.strip()],
        }
        return self._store(key, meta), None

    def _lrds_fields(self, lr_ds_id: int):
        key = ("lrds_fields", lr_ds_id)
        hit = self._cached(key, TREE_TTL)
        if hit is not None:
            return hit, None
        data, err = self._json(CORE + f"/lr-ds/{lr_ds_id}/fields")
        if err:
            return None, err
        if not isinstance(data, list):
            return None, {"error": "datasource fields answer is not a list — layout changed",
                          "error_code": "layout_changed"}
        fields = [{"name": x.get("name"), "type": x.get("type")}
                  for x in data if isinstance(x, dict) and x.get("name")]
        return self._store(key, fields), None

    def _lrds_geometry_types(self, lr_ds_id: int):
        key = ("lrds_geom", lr_ds_id)
        hit = self._cached(key, TREE_TTL)
        if hit is not None:
            return hit, None
        data, err = self._json(CORE + f"/lr-ds/{lr_ds_id}/geometry-types")
        if err:
            return None, err
        if not isinstance(data, list):
            return None, {"error": "datasource geometry-types answer is not a list — layout changed",
                          "error_code": "layout_changed"}
        return self._store(key, [x for x in data if isinstance(x, str)]), None

    def layer_info(self, layer_id: int) -> dict:
        """
        One layer of the live layer tree plus its public metadata from the map service
        (name, owner, WMS URL, CQL filter). For a layer's dataset and fields use
        layer_datasource(layer_id's dataset_id) or layers() to find the id.
        """
        if not _is_int(layer_id):
            return self._fail(f"layer_id must be a positive integer, got {layer_id!r}")
        layers, err = self._layers()
        if err:
            return {**err, "warning": self.WARNING}
        node = next((l for l in layers if l["id"] == layer_id), None)
        if node is None:
            return self._fail(f"layer {layer_id} is not in the map layer tree — see layers()", "not_found")
        meta, merr = self._json(CORE + f"/layers/layer-meta-info/{layer_id}")
        if merr:
            if merr.get("http_status") == 404:
                return self._fail(f"layer {layer_id} has no metadata on the map service", "not_found")
            return {**merr, "warning": self.WARNING}
        if not isinstance(meta, dict):
            return self._fail("layer meta answer is not an object — layout changed", "layout_changed")
        layer = {k: node[k] for k in ("id", "name", "name_en", "path", "top_group", "source_type", "dataset",
                                      "dataset_id", "table", "application_group_id", "ext_detail_id", "filter",
                                      "external_wms")}
        return {**self._base("ms.gov.ge/msmap", MAP_SITE), "layer": layer,
                "meta": {"name": _scrub((meta.get("name") or "").strip()) or None,
                         "owner_department": _scrub((meta.get("ownerMsdaAppsDepartmentName") or "").strip()) or None,
                         "owner_client": _scrub((meta.get("ownerMsdaAppsClientName") or "").strip()) or None,
                         "last_update_time": meta.get("lastUpdateTime"), "wms_url": meta.get("wmsUrl"),
                         "cql_filter": meta.get("cqlFilter")}, "warning": self.WARNING}

    def layer_datasource(self, lr_ds_id: int) -> dict:
        """A public datasource (/lr-ds/{id}): table, geometry column, fields and geometry types."""
        if not _is_int(lr_ds_id):
            return self._fail(f"lr_ds_id must be a positive integer, got {lr_ds_id!r}")
        meta, err = self._lrds_meta(lr_ds_id)
        if err:
            return {**err, "warning": self.WARNING}
        fields, ferr = self._lrds_fields(lr_ds_id)
        gtypes, gerr = self._lrds_geometry_types(lr_ds_id)
        out = {**self._base("ms.gov.ge/msmap", MAP_SITE), "datasource": meta, "fields": fields or [],
               "geometry_types": gtypes or [], "warning": self.WARNING}
        if ferr:
            out["fields_error"] = ferr
            out["partial"] = True
        if gerr:
            out["geometry_types_error"] = gerr
            out["partial"] = True
        if out.get("partial"):
            out["note"] = ("some datasource metadata did not answer — an empty fields / geometry_types list "
                           "here is NOT 'the dataset has none'")
        return out

    def distinct_values(self, lr_ds_id: int, field: str, limit: int = 100) -> dict:
        """Distinct values of one column of a public datasource (use them for layer_features field filters)."""
        if not _is_int(lr_ds_id):
            return self._fail(f"lr_ds_id must be a positive integer, got {lr_ds_id!r}")
        if not _is_int(limit, 1, self.MAX_VALUES):
            return self._fail(f"limit must be an integer 1..{self.MAX_VALUES}, got {limit!r}")
        name = str(field or "").strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            return self._fail(f"field must be a column name (letters, digits, underscore), got {field!r}")
        url = CORE + f"/lr-ds/{lr_ds_id}/field-distinct-values?" + urllib.parse.urlencode({"fieldName": name})
        data, err = self._json(url)
        if err:
            return {**err, "warning": self.WARNING}
        if not isinstance(data, list):
            return self._fail("field-distinct-values answer is not a list — layout changed", "layout_changed")
        vals = [_scrub(v) if isinstance(v, str) else v for v in data
                if isinstance(v, (str, int, float, bool)) or v is None]
        return {**self._base("ms.gov.ge/msmap", MAP_SITE), "lr_ds_id": lr_ds_id, "field": name,
                "total": len(data), "returned": min(len(vals), limit), "truncated": len(vals) > limit,
                "values": vals[:limit], "warning": self.WARNING}

    @staticmethod
    def _geojson_points(geom, swap=False):
        pts = []

        def collect(node):
            if not isinstance(node, list):
                return
            if len(node) >= 2 and all(isinstance(v, (int, float)) and not isinstance(v, bool)
                                      for v in node[:2]):
                a, b = float(node[0]), float(node[1])
                pts.append((b, a) if swap else (a, b))
            else:
                for x in node:
                    collect(x)

        if isinstance(geom, dict):
            collect(geom.get("coordinates"))
            for sub in geom.get("geometries") or []:
                if isinstance(sub, dict):
                    collect(sub.get("coordinates"))
        return pts

    @classmethod
    def _geom_summary(cls, geom, swap=False):
        pts = cls._geojson_points(geom, swap)
        if not pts:
            return None, None, None
        lon = round(sum(p[0] for p in pts) / len(pts), 7)
        lat = round(sum(p[1] for p in pts) / len(pts), 7)
        bb = [round(min(p[0] for p in pts), 7), round(min(p[1] for p in pts), 7),
              round(max(p[0] for p in pts), 7), round(max(p[1] for p in pts), 7)]
        return (lon, lat, bb) if _in_georgia(lon, lat) else (None, None, bb)

    def _wfs_query(self, base: str, type_names: str, cql: str, count: int, start: int = 0):
        q = {"service": "WFS", "version": "2.0.0", "request": "GetFeature", "typeNames": type_names,
             "outputFormat": "application/json", "count": count, "startIndex": start, "CQL_FILTER": cql}
        data, err = self._json(base + "?" + urllib.parse.urlencode(q))
        if err:
            if err.get("error_code") == "bad_input" and err.get("http_status") == 400:
                return None, {"error": "the public WFS rejected the query (table not published, unknown field or "
                                      "bad CQL): " + str(err.get("error") or ""), "error_code": "site_error",
                              "http_status": 400}
            return None, err
        if not isinstance(data, dict) or not isinstance(data.get("features"), list):
            return None, {"error": "WFS answer has no features list — layout changed",
                          "error_code": "layout_changed"}
        return data, None

    def layer_features(self, layer_id: int, bbox: str = "", polygon: str = "", field: str = "",
                       value="", limit: int = 20, page: int = 1) -> dict:
        """
        Features of one public map layer inside a bbox / simple polygon and/or matching one attribute.

        layer_id: an id from layers() / layer_info (e.g. 261644 Tbilisi construction permits,
        423446 municipal construction permits, 264235 Tbilisi functional zones).
        bbox: "lon_min,lat_min,lon_max,lat_max". polygon: a simple WGS-84 WKT
        POLYGON ((lon lat, ...)) without holes (e.g. parcel_geometry()["geometry"]).
        field + value: one attribute equality (validate with layer_datasource / distinct_values).
        Use bbox, polygon, field+value or a combination; one call only (page 1-based, limit 1..100).
        MS_MAPS / UNIVERSAL_INTEGRATION layers are read from the ms.gov.ge public WFS;
        TBILISI_ARCHITECTURE layers from the city's public GeoServer WFS. NAPR and
        EXTERNAL_SYSTEM_WMS layers are not on a public WFS (use point_info / search).
        Geometry is not returned; lon/lat is the mean of the geometry's vertices and bbox its extent.
        """
        if not _is_int(layer_id):
            return self._fail(f"layer_id must be a positive integer, got {layer_id!r}")
        if not _is_int(page):
            return self._fail(f"page must be an integer >= 1, got {page!r}")
        if not _is_int(limit, 1, self.MAX_LIMIT):
            return self._fail(f"limit must be an integer 1..{self.MAX_LIMIT}, got {limit!r}")
        box = None
        if str(bbox or "").strip():
            box, berr = self._bbox(bbox)
            if berr:
                return self._fail(berr)
        poly_pts = None
        if str(polygon or "").strip():
            raw = re.sub(r"\s+", " ", str(polygon)).strip()
            m = re.fullmatch(r"POLYGON\s*\(\(([^()]*)\)\)", raw, re.I)
            if not m:
                return self._fail("polygon must be a simple WKT POLYGON ((lon lat, ...)) without holes")
            pts = []
            for token in [t.strip() for t in m.group(1).split(",") if t.strip()]:
                pair = token.split()
                if len(pair) != 2:
                    lon, lat = None, None
                else:
                    try:
                        lon, lat = float(pair[0]), float(pair[1])
                    except ValueError:
                        lon, lat = None, None
                if not _in_georgia(lon, lat):
                    return self._fail("polygon coordinates must all be lon lat pairs inside Georgia")
                pts.append((lon, lat))
            if len(pts) < 3:
                return self._fail("polygon needs at least 3 coordinate pairs")
            poly_pts = pts
        name = str(field or "").strip()
        qval = None
        if name or value not in (None, ""):
            if not name:
                return self._fail("field needs a value (give both field and value, or neither)")
            if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                return self._fail("value must be text or a number")
            qval = str(value).strip()
            if not qval or len(qval) > 120 or any(ord(c) < 32 for c in qval):
                return self._fail("value must be 1..120 printable characters")
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                return self._fail(f"field must be a column name (letters, digits, underscore), got {field!r}")
        if not box and not poly_pts and not qval:
            return self._fail("give bbox, polygon and/or field+value")
        layers, err = self._layers()
        if err:
            return {**err, "warning": self.WARNING}
        node = next((l for l in layers if l["id"] == layer_id), None)
        if node is None:
            return self._fail(f"layer {layer_id} is not in the map layer tree — see layers()", "not_found")
        st = node["source_type"]
        swap, bases, type_name, geom_col = False, [WFS], None, "geometry"
        if st == "TBILISI_ARCHITECTURE":
            swap, type_name, geom_col = True, self.TBILISI_ARCH_LAYER, "SHAPE"
            bases = []
            for u in node.get("wms_urls") or []:
                if isinstance(u, str) and u.endswith("/wms"):
                    w = u[:-4] + "/wfs"
                    if w not in bases:
                        bases.append(w)
            if self.TBILISI_ARCH_WFS not in bases:
                bases.append(self.TBILISI_ARCH_WFS)
        elif st in ("UNIVERSAL_INTEGRATION", "MS_MAPS"):
            ds_id = node.get("dataset_id")
            if not _is_int(ds_id):
                return self._fail(f"layer {layer_id} has no datasource id — layout changed", "layout_changed")
            meta, merr = self._lrds_meta(ds_id)
            if merr:
                return {**merr, "warning": self.WARNING}
            table = meta.get("table_name") or node.get("table")
            if not table:
                return self._fail(f"layer {layer_id}'s datasource has no table — not on the public WFS",
                                  "not_supported")
            type_name = "ms_maps_main:" + str(table).lower()
            geom_col = meta.get("geometry_column") or "geometry"
        elif st in ("NAPR", "EXTERNAL_SYSTEM_WMS"):
            return self._fail(f"layer {layer_id} is {st} (external WMS) — not on the public WFS; "
                              "use point_info(), search() or parcel_geometry()", "not_supported")
        else:
            return self._fail(f"layer {layer_id} has an unsupported source_type {st!r}", "not_supported")
        parts = []
        lfilter = self._safe_filter(node.get("filter") or "")
        if lfilter:
            parts.append(lfilter if lfilter.startswith("(") and lfilter.endswith(")") else f"({lfilter})")
        elif st == "UNIVERSAL_INTEGRATION":
            parts.append("status='ACTIVE'")
            if _is_int(node.get("application_group_id")):
                parts.append(f"universal_integration_group_id={node['application_group_id']}")
        if box:
            parts.append(f"BBOX({geom_col},{box[1]},{box[0]},{box[3]},{box[2]})")
        if poly_pts:
            ring = ", ".join((f"{lat} {lon}" if swap else f"{lon} {lat}") for lon, lat in poly_pts)
            parts.append(f"INTERSECTS({geom_col}, POLYGON(({ring})))")
        if qval:
            parts.append(f"{name} = {self._cql_value(qval)}")
        cql = " AND ".join(parts)
        data, werr = None, None
        if st == "TBILISI_ARCHITECTURE":
            for base in bases[:2]:
                data, werr = self._wfs_query(base, type_name, cql, limit, (page - 1) * limit)
                if not werr:
                    break
                if werr.get("error_code") not in ("network_error", "http_error"):
                    break
        else:
            data, werr = self._wfs_query(WFS, type_name, cql, limit, (page - 1) * limit)
        if werr:
            return {**werr, "warning": self.WARNING}
        items = []
        for f in data["features"]:
            if not isinstance(f, dict):
                continue
            geom = f.get("geometry")
            lon, lat, bb = self._geom_summary(geom, swap=swap)
            attrs = _attrs(f.get("properties") or {})
            items.append({"feature_id": f.get("id"),
                          "geometry_type": geom.get("type") if isinstance(geom, dict) else None,
                          "lon": lon, "lat": lat, "bbox": bb, **attrs})
        total = data.get("numberMatched") if isinstance(data.get("numberMatched"), int) else data.get("totalFeatures")
        if not isinstance(total, int):
            total = None
        filters = {"layer_id": layer_id}
        if box:
            filters["bbox"] = box
        if poly_pts:
            filters["polygon"] = "POLYGON((" + ", ".join(f"{lon} {lat}" for lon, lat in poly_pts) + "))"
        if qval:
            filters["field"], filters["value"] = name, qval
        out = {**self._base("ms.gov.ge/msmap (layer features)", MAP_SITE),
               "layer": {k: node[k] for k in ("id", "name", "name_en", "path", "source_type", "dataset_id",
                                              "table", "filter")},
               "filters": filters, "cql": cql, **_page_meta(total, page, limit, len(items)),
               "page": page, "page_size": limit, "items": items, "warning": self.WARNING}
        if st == "TBILISI_ARCHITECTURE":
            out["note"] = ("Tbilisi Architecture Service layer from the city's public WFS: geometry is served in "
                           "(lat, lon) order and normalised here; the WFS carries status and geometry but no "
                           "document numbers — read AR numbers with search(), point_info() or "
                           "tbilisi_architecture_search() (DOCUMENT_STATUS_ID: 1 თანხმობა / approved, "
                           "2 უარყოფა / refused, 7 შუალედური / intermediate).")
        else:
            out["note"] = ("attributes are as served by the layer (see layer_datasource / distinct_values for "
                           "column names and values); geometry is omitted, lon/lat is the mean of the geometry's "
                           "vertices; paginate with page.")
        return out

    # ── records ─────────────────────────────────────────────────

    def _kind_names(self, layers) -> dict:
        return {l["application_group_id"]: l["name"] for l in layers or []
                if l["source_type"] == "UNIVERSAL_INTEGRATION" and l["application_group_id"]}

    @staticmethod
    def _application(r: dict, kind: Optional[str]) -> dict:
        """A record of the applications layer (search-by-xy / unified-search camelCase shape)."""
        case = r.get("clientObjectParentId") if _is_int(r.get("clientObjectParentId")) else r.get("clientObjectId")
        url = r.get("clientDocumentUrl")
        m = re.search(r"/document-details/(\d+)", url or "")
        if m:
            case = int(m.group(1))
        centre = _wkt_centre(r.get("geometry"))
        return {"document_no": r.get("clientDocumentNo"), "kind": kind or r.get("type"),
                "kind_group_id": r.get("universalIntegrationGroupId"),
                "address": (r.get("clientObjectAddress") or "").strip() or None,
                "cadastral_code": r.get("clientCadcode") or None,
                "document_date": (r.get("clientDocumentDate") or "")[:10] or None,
                "recorded_on": _georgia_date(r.get("createTime")),
                "status_id": r.get("clientDocumentStatusId"),
                "case_id": case if _is_int(case) else None,
                "url": url or _case_url(case), "map_client_id": r.get("clientId"),
                "lon": centre[0] if centre else None, "lat": centre[1] if centre else None}

    @staticmethod
    def _feature(f: dict, kinds: dict) -> dict:
        """A WFS feature of the applications layer (snake_case shape; lon/lat bbox)."""
        p = f.get("properties") or {}
        case = p.get("client_object_parent_id") if _is_int(p.get("client_object_parent_id")) else p.get(
            "client_object_id")
        bb = f.get("bbox") if isinstance(f.get("bbox"), list) and len(f.get("bbox")) == 4 else None
        lon = round((bb[0] + bb[2]) / 2, 5) if bb else None
        lat = round((bb[1] + bb[3]) / 2, 5) if bb else None
        gid = p.get("universal_integration_group_id")
        return {"document_no": p.get("client_document_no"), "kind": kinds.get(gid),
                "kind_group_id": gid, "address": (p.get("client_object_address") or "").strip() or None,
                "cadastral_code": p.get("client_cadcode") or None,
                "document_date": (p.get("client_document_date") or "")[:10] or None,
                "recorded_on": (p.get("create_time") or "")[:10] or None,     # Georgia local, labelled Z
                "status_id": p.get("client_document_status_id"),
                "case_id": case if _is_int(case) else None,
                "url": p.get("client_document_url") or _case_url(case),
                "map_client_id": p.get("client_id"), "lon": lon, "lat": lat,
                "map_url": _map_url(lon, lat) if _in_georgia(lon, lat) else None}

    def _wfs(self, cql: str, count: int, start: int = 0):
        q = {"service": "WFS", "version": "2.0.0", "request": "GetFeature", "typeNames": LETTERS_LAYER,
             "outputFormat": "application/json", "count": count, "startIndex": start,
             "sortBy": "create_time D", "CQL_FILTER": cql}
        data, err = self._json(WFS + "?" + urllib.parse.urlencode(q))
        if err:
            return None, err
        if not isinstance(data, dict) or not isinstance(data.get("features"), list):
            return None, {"error": "WFS answer has no features list — layout changed",
                          "error_code": "layout_changed"}
        return data, None

    # ── text search ─────────────────────────────────────────────

    def _unified(self, text: str):
        return self._json(CORE + "/search/unified-search", {"searchText": text})

    def search(self, text: str) -> dict:
        """
        The map's search box: a cadastral code, an application / permit number (letters number such
        as "1426336394-91" or a Tbilisi Architecture Service number "AR1…"), or a Tbilisi street name.

        Returns {found, parcel {cadastral_code, registration_no, lon, lat}, applications [...],
        tbilisi_architecture [{document_no, kind, url}], roads [{address, lon, lat}], map_objects
        [...], warning}. Free-text addresses with a house number and object names find nothing —
        use point_info with coordinates instead.
        """
        text = re.sub(r"\s+", " ", str(text or "")).strip()
        if not 3 <= len(text) <= 100:
            return self._fail("text must be 3..100 characters")
        data, err = self._unified(text)
        if err:
            return {**err, "warning": self.WARNING}
        if not isinstance(data, dict):
            return self._fail("search answer is not an object — layout changed", "layout_changed")
        layers, _ = self._layers()
        kinds = self._kind_names(layers)
        out = {**self._base("ms.gov.ge/msmap", MAP_SITE), "query": text, "warning": self.WARNING}
        np = data.get("naprSearchResult") or {}
        if np.get("cadCode"):
            c = _wkt_centre(np.get("wktShape"))
            out["parcel"] = {"cadastral_code": np["cadCode"], "registration_no": np.get("appRegNum"),
                             "lon": c[0] if c else None, "lat": c[1] if c else None,
                             "map_url": _map_url(*c) if c else None}
        else:
            out["parcel"] = None
        out["applications"] = [self._application(r, kinds.get(r.get("universalIntegrationGroupId")))
                               for r in data.get("universalIntegrationResult") or [] if isinstance(r, dict)]
        out["tbilisi_architecture"] = [
            {"document_no": r.get("appId"), "kind": r.get("type"), "url": r.get("appUrl")}
            for r in data.get("architectureResult") or [] if isinstance(r, dict)]
        roads = []
        for r in data.get("roadsResult") or []:
            if isinstance(r, dict):
                c = _wkt_centre(r.get("geometry"))
                roads.append({"address": r.get("address"), "kind": r.get("type"), "segments": r.get("cnt"),
                              "lon": c[0] if c else None, "lat": c[1] if c else None})
        out["roads"] = roads
        out["map_objects"] = [_attrs(r) for r in data.get("msMapsSearchResult") or [] if isinstance(r, dict)][:50]
        out["found"] = bool(out["parcel"] or out["applications"] or out["tbilisi_architecture"] or roads
                            or out["map_objects"])
        return out

    def parcel_geometry(self, cadastral_code: str) -> dict:
        """
        The registered parcel's geometry straight from the map's unified search
        (the NAPR geometry controller itself needs auth; the search endpoint is public).
        Returns found, cadastral_code, registration_no, app_id, geometry (WKT), geometry_type,
        bbox [lon_min, lat_min, lon_max, lat_max], lon, lat, map_url, warning.
        """
        code = _cadastral(cadastral_code)
        if not code:
            return self._fail(f"cadastral_code does not look like one (e.g. 05.22.37.001): {cadastral_code!r}")
        data, err = self._unified(code)
        if err:
            return {**err, "warning": self.WARNING}
        if not isinstance(data, dict) or "naprSearchResult" not in data:
            return self._fail("search answer has no naprSearchResult — layout changed", "layout_changed")
        np = data.get("naprSearchResult")
        if not isinstance(np, dict) or not np.get("cadCode") or not np.get("wktShape"):
            return {**self._base("ms.gov.ge/msmap", MAP_SITE), "found": False, "cadastral_code": code,
                    "note": "the map's search found no registered parcel with this code", "warning": self.WARNING}
        wkt = np["wktShape"]
        pts = _wkt_points(wkt) if isinstance(wkt, str) else []
        centre = _wkt_centre(wkt)
        if not pts or not centre or not all(_in_georgia(p[0], p[1]) for p in pts):
            return self._fail("parcel geometry has no plausible WGS-84 coordinates — layout changed",
                              "layout_changed")
        bbox = [round(min(p[0] for p in pts), 7), round(min(p[1] for p in pts), 7),
                round(max(p[0] for p in pts), 7), round(max(p[1] for p in pts), 7)]
        gtype = wkt.split("(", 1)[0].strip().upper() or None
        return {**self._base("ms.gov.ge/msmap", _map_url(*centre)), "found": True,
                "cadastral_code": np["cadCode"], "registration_no": np.get("appRegNum"),
                "app_id": np.get("appId"), "geometry_type": gtype, "geometry": wkt, "bbox": bbox,
                "lon": centre[0], "lat": centre[1], "map_url": _map_url(*centre), "warning": self.WARNING}

    def search_result_geometry(self, result: dict) -> dict:
        """
        Geometry (WKTs) of one map-object item from unified search — pass an item of
        search()["map_objects"] (nested attributes/raw are understood) or the raw
        msMapsSearchResult object. Returns found, total, geometries [{geometry_type, wkt,
        lon, lat, bbox}], map_url, warning.
        """
        if not isinstance(result, dict) or not result:
            return self._fail("result must be a map object item from search() or the unified search answer")
        item = {}
        attrs = result.get("attributes") if isinstance(result.get("attributes"), dict) else None
        raw = result.get("raw") if isinstance(result.get("raw"), dict) else None
        if attrs is not None:
            item.update(attrs)
            if raw:
                item.update(raw)
        else:
            item.update(result)
            if raw:
                item.update(raw)
        src = item.get("sourceOrigin")
        obj = item.get("sourceOriginObjectId")
        if not isinstance(src, str) or not src.strip() or obj in (None, ""):
            return self._fail("result has no sourceOrigin / sourceOriginObjectId — pass one item from "
                              "search()['map_objects']")
        keys = ("sourceOrigin", "sourceOriginId", "sourceOriginFieldId", "sourceOriginObjectId",
                "indexedData", "resultText", "sourceOriginGroupText", "sourceOriginGroupIconUid",
                "sourceOriginResultFieldId")
        payload = {k: item[k] for k in keys if item.get(k) is not None}
        data, err = self._json(CORE + "/search/unified-search-result-geometry", payload)
        if err:
            return {**err, "warning": self.WARNING}
        if not isinstance(data, list):
            return self._fail("geometry answer is not a list — layout changed", "layout_changed")
        geoms = []
        for wkt in data:
            if not isinstance(wkt, str) or not wkt.strip():
                continue
            text = wkt.strip()
            pts = _wkt_points(text)
            if not pts:
                continue
            centre = _wkt_centre(text)
            bb = [round(min(p[0] for p in pts), 7), round(min(p[1] for p in pts), 7),
                  round(max(p[0] for p in pts), 7), round(max(p[1] for p in pts), 7)]
            geoms.append({"geometry_type": text.split("(", 1)[0].strip().upper() or None, "wkt": text,
                          "lon": centre[0] if centre else None, "lat": centre[1] if centre else None,
                          "bbox": bb})
        if data and not geoms:
            return self._fail("geometry answer has no WKT strings — layout changed", "layout_changed")
        out = {**self._base("ms.gov.ge/msmap", MAP_SITE), "found": bool(geoms), "total": len(geoms),
               "geometries": geoms, "warning": self.WARNING}
        first = next((g for g in geoms if g["lon"] is not None), None)
        if first:
            out["map_url"] = _map_url(first["lon"], first["lat"])
        return out

    # ── identify ────────────────────────────────────────────────

    def _select(self, layers, groups) -> list:
        picked = {}
        for g in groups:
            spec = LAYER_GROUPS[g]
            for l in layers:
                if l["source_type"] in ("EXTERNAL_SYSTEM_WMS", "NAPR"):
                    continue
                top = l["top_group"] or ""
                if l["source_type"] in spec.get("types", ()) or (
                        l["source_type"] == "MS_MAPS" and any(t in top for t in spec.get("tops", ()))):
                    picked[l["id"]] = l
        return list(picked.values())

    def point_info(self, lon: float = 0, lat: float = 0, cadastral_code: str = "",
                   layer_group: str = "planning") -> dict:
        """
        "What is here": the registered parcel, the municipality, applications recorded on the spot
        (construction permits, land-use conditions, legalisation, advertising … with document
        numbers and links), Tbilisi Architecture Service documents, zoning (Tbilisi functional
        zones with K1 / K2 / K3) and restriction zones.

        Give lon + lat (WGS-84 decimal degrees) OR cadastral_code (the parcel's centre is used).
        layer_group: comma list of applications, zoning, restrictions, property, boundaries,
        infrastructure; "planning" (default) = applications + zoning + restrictions; "all".
        One request per ~170 layers per data source ("planning" = about 6 requests, 10-20 s).

        Returns {found, point {lon, lat, from}, parcel {cadastral_code, registration_no},
        municipality {id, name, region}, applications [...], tbilisi_architecture [{layer,
        document_no, address, url, building_class}], layers [{layer_id, layer, group, records
        [{attributes, raw}]}], layers_queried, failed_chunks, partial, map_url, warning}.
        """
        code = ""
        if str(cadastral_code or "").strip():
            code = _cadastral(cadastral_code)
            if not code:
                return self._fail(f"cadastral_code does not look like one (e.g. 05.22.37.001): {cadastral_code!r}")
        elif not _in_georgia(lon, lat):
            if _in_georgia(lat, lon):
                return self._fail(f"lon / lat look swapped: lon={lon!r}, lat={lat!r} (Georgia: lon 40-46.7, lat 41-43.6)")
            return self._fail("give lon and lat inside Georgia (lon 40-46.7, lat 41-43.6) or a cadastral_code")
        names = [g.strip().lower() for g in str(layer_group or "planning").split(",") if g.strip()]
        groups = []
        for n in names or ["planning"]:
            if n in GROUP_ALIASES:
                groups += GROUP_ALIASES[n]
            elif n in LAYER_GROUPS:
                groups.append(n)
            else:
                return self._fail(f"layer_group must be a comma list of {sorted(LAYER_GROUPS) + sorted(GROUP_ALIASES)}, "
                                  f"got {layer_group!r}")
        layers, err = self._layers()
        if err:
            return {**err, "warning": self.WARNING}
        point_from, parcel = "input", None
        if code:
            data, err = self._unified(code)
            if err:
                return {**err, "warning": self.WARNING}
            np = (data or {}).get("naprSearchResult") or {}
            centre = _wkt_centre(np.get("wktShape"))
            if not np.get("cadCode") or not centre:
                return {**self._base("ms.gov.ge/msmap", MAP_SITE), "found": False, "cadastral_code": code,
                        "note": "the map's search found no registered parcel with this code",
                        "warning": self.WARNING}
            lon, lat = centre
            point_from = "centre of the parcel's vertices (may fall outside an irregular parcel)"
            parcel = {"cadastral_code": np["cadCode"], "registration_no": np.get("appRegNum")}
        by_id = {l["id"]: l for l in layers}
        picked = self._select(layers, groups)
        napr = [l["id"] for l in layers if l["source_type"] == "NAPR"]
        boundary = [l["id"] for l in layers if l["table"] == BOUNDARY_TABLE]
        chunks, first = [], True
        for st in ("TBILISI_ARCHITECTURE", "UNIVERSAL_INTEGRATION", "MS_MAPS"):
            ids = [l["id"] for l in picked if l["source_type"] == st]
            if st == "MS_MAPS":
                ids = list(dict.fromkeys(boundary + ids))
            for i in range(0, len(ids), CHUNK):
                part = ids[i:i + CHUNK]
                if st != "UNIVERSAL_INTEGRATION" and first:     # the parcel rides on a chunk that is stable
                    part, first = napr + part, False
                chunks.append((st, part))
        if first:
            chunks.insert(0, ("MS_MAPS", napr + boundary))
        kinds = self._kind_names(layers)
        apps, arch, recs, failed, muni, queried = [], [], [], [], None, 0
        for st, ids in chunks:
            data, err = self._json(CORE + "/search/search-by-xy", {"lrIds": ids, "x": lon, "y": lat, "zoom": 18})
            queried += len(ids)
            if err:
                if st == "UNIVERSAL_INTEGRATION":            # fall back to the layer itself
                    w, werr = self._wfs(f"status='ACTIVE' AND INTERSECTS(geometry, POINT({lat} {lon}))", 50)
                    if not werr:
                        apps += [self._feature(f, kinds) for f in w["features"]]
                        continue
                failed.append({"source_type": st, "layers": len(ids), "error": err.get("error")})
                continue
            if not isinstance(data, dict):
                failed.append({"source_type": st, "layers": len(ids), "error": "unexpected answer"})
                continue
            pr = ((data.get("naprTchParcel") or {}).get("layerRecords") or [None])[0]
            if isinstance(pr, dict) and pr.get("cadCode") and not parcel:
                parcel = {"cadastral_code": pr["cadCode"], "registration_no": pr.get("appRegNum")}
            for g in data.get("universalIntegrationLayerDataResult") or []:
                for r in (g or {}).get("layerRecords") or []:
                    apps.append(self._application(r, re.sub(r"\s+", " ", g.get("lrName") or "").strip()))
            for g in data.get("architectureLayerDataResult") or []:
                for r in (g or {}).get("layerRecords") or []:
                    arch.append({"layer": re.sub(r"\s+", " ", g.get("lrName") or "").strip(),
                                 "layer_id": g.get("lrId"), "document_no": r.get("docNo"),
                                 "address": (r.get("address") or "").strip() or None, "url": r.get("link"),
                                 "building_class": r.get("docClass") or None})
            for g in data.get("msMapsSearchResult") or []:
                rows = (g or {}).get("layerRecords") or []
                meta = by_id.get(g.get("lrId"), {})
                if meta.get("table") == BOUNDARY_TABLE and rows:
                    a = _attrs(rows[0])["attributes"]
                    mid = str(rows[0].get("municipal_") or "")
                    muni = {"id": int(mid) if mid.isdigit() else None, "name": a.get("raioni"),
                            "region": a.get("regioni")}
                    continue
                if rows:
                    recs.append({"layer_id": g.get("lrId"),
                                 "layer": re.sub(r"\s+", " ", g.get("lrName") or "").strip(),
                                 "layer_en": g.get("lrNameEn"), "group": " / ".join(meta.get("path") or []) or None,
                                 "records": [_attrs(r) for r in rows[:20] if isinstance(r, dict)],
                                 "records_total": len(rows)})
        seen, uniq = set(), []
        for a in apps:
            key = (a["document_no"], a["kind_group_id"], a["case_id"])
            if key not in seen:
                seen.add(key)
                uniq.append(a)
        out = {**self._base("ms.gov.ge/msmap", _map_url(lon, lat)),
               "found": bool(parcel or uniq or arch or recs),
               "point": {"lon": lon, "lat": lat, "from": point_from}, "parcel": parcel,
               "municipality": muni, "applications": uniq, "tbilisi_architecture": arch, "layers": recs,
               "layer_groups": groups, "layers_queried": queried, "requests": len(chunks),
               "failed_chunks": failed, "partial": bool(failed), "map_url": _map_url(lon, lat),
               "warning": self.WARNING}
        if failed:
            out["note"] = ("some layer groups did not answer — their absence here is NOT 'nothing found'; "
                           "retry or open map_url")
        return out

    # ── applications layer ──────────────────────────────────────

    def _resolve_client(self, municipality_id: int):
        """The map's client id of a municipality, found through its newest document numbers."""
        if municipality_id in MsMapsAPI._client_ids:
            return MsMapsAPI._client_ids[municipality_id], None
        nums, err = self._letters._newest_document_numbers(municipality_id)
        if err:
            return None, err
        if not nums:
            return None, {"error": f"municipality {municipality_id} has no public applications on "
                                   "letters.ms.gov.ge, so its map records cannot be identified",
                          "error_code": "not_found"}
        quoted = ",".join("'" + n.replace("'", "") + "'" for n in nums[:30])
        data, err = self._wfs(f"client_document_no IN ({quoted})", 30)
        if err:
            return None, err
        counts = {}
        for f in data["features"]:
            cid = (f.get("properties") or {}).get("client_id")
            if _is_int(cid):
                counts[cid] = counts.get(cid, 0) + 1
        if not counts:
            return None, {"error": f"none of municipality {municipality_id}'s newest applications is on "
                                   "the map yet — use bbox or cadastral_code instead",
                          "error_code": "not_found"}
        cid = max(counts, key=counts.get)
        MsMapsAPI._client_ids[municipality_id] = cid
        return cid, None

    def _kind_ids(self, kind, layers):
        """kind (group id | words of the name) → (ids, error message)."""
        kinds = self._kind_names(layers)
        s = str(kind or "").strip()
        if not s:
            return [], None
        if s.isdigit():
            return ([int(s)], None) if int(s) in kinds else (None, f"kind {s} is not an application group id — see kinds()")
        words = s.casefold().split()
        ids = [g for g, n in kinds.items() if all(w in n.casefold() for w in words)]
        exact = [g for g, n in kinds.items() if n.casefold() == s.casefold()]
        ids = exact or ids
        if not ids:
            return None, f"no application kind matches {kind!r} — see kinds()"
        return sorted(ids), None

    def object_details(self, layer_id: int, obj_pk: int) -> dict:
        """
        One object of a public layer by its object id: the map's search-object endpoint.
        layer_id + obj_pk (a WFS feature id / property id, or the msmap object id — e.g. a row
        from layer_features() or the id in attributes). Returns found, layer, records (sanitised
        attributes: no geometry blob, attachments or images), note, warning. The Tbilisi
        Architecture layer is external and does not answer this lookup (use point_info/search).
        """
        if not _is_int(layer_id):
            return self._fail(f"layer_id must be a positive integer, got {layer_id!r}")
        if not _is_int(obj_pk):
            return self._fail(f"obj_pk must be a positive integer, got {obj_pk!r}")
        layers, err = self._layers()
        if err:
            return {**err, "warning": self.WARNING}
        node = next((l for l in layers if l["id"] == layer_id), None)
        if node is None:
            return self._fail(f"layer {layer_id} is not in the map layer tree — see layers()", "not_found")
        data, err = self._json(CORE + "/search/search-object-by-lr-id-and-obj-pk",
                               {"lrId": layer_id, "objPk": obj_pk})
        if err:
            return {**err, "warning": self.WARNING}
        if not isinstance(data, dict) or not ("msMapsSearchResult" in data or "universalIntegrationSearchResult" in data):
            return self._fail("object answer has no result fields — layout changed", "layout_changed")
        univ = data.get("universalIntegrationSearchResult")
        ms = data.get("msMapsSearchResult")
        if univ is not None and not isinstance(univ, dict):
            return self._fail("object answer result is not an object — layout changed", "layout_changed")
        if ms is not None and not isinstance(ms, dict):
            return self._fail("object answer result is not an object — layout changed", "layout_changed")
        records = []
        if isinstance(univ, dict):
            rows = univ.get("layerRecords")
            if rows is not None and not isinstance(rows, list):
                return self._fail("object layerRecords is not a list — layout changed", "layout_changed")
            kind = (univ.get("lrName") or "").strip() or node["name"]
            for r in (rows or [])[:20]:
                if not isinstance(r, dict):
                    continue
                rec = self._application(r, kind)
                rec.update({
                    "record_id": r.get("id"), "geometry_type": r.get("geometryType"),
                    "status_name": _scrub((r.get("clientDocumentStatusName") or "").strip()) or None,
                    "work_purpose": _scrub((r.get("clientDocumentWorkPurpose") or "").strip()) or None,
                    "work_place": _scrub((r.get("clientDocumentWorkPlace") or "").strip()) or None,
                    "total_cost": r.get("clientDocumentTotalCost"),
                    "start_date": (r.get("clientDocumentStartDate") or "")[:10] or None,
                    "end_date": (r.get("clientDocumentEndDate") or "")[:10] or None,
                    "spa_code": (r.get("clientDocumentSpaCode") or "").strip() or None,
                    "work_type": _scrub((r.get("clientDocumentWorkType") or "").strip()) or None,
                    "group_name": (r.get("universalIntegrationGroupName") or "").strip() or None,
                })
                if isinstance(rec.get("address"), str):
                    rec["address"] = _scrub(rec["address"])
                records.append(rec)
        if isinstance(ms, dict):
            rows = ms.get("layerRecords")
            if rows is not None and not isinstance(rows, list):
                return self._fail("object layerRecords is not a list — layout changed", "layout_changed")
            for r in (rows or [])[:20]:
                if not isinstance(r, dict):
                    continue
                attrs = _attrs(r)
                centre = _wkt_centre(r.get("geometry"))
                row = {"geometry_type": r.get("sys_geometry_type"), "lon": centre[0] if centre else None,
                       "lat": centre[1] if centre else None, "map_url": _map_url(*centre) if centre else None}
                row.update(attrs)
                records.append(row)
        layer = {k: node[k] for k in ("id", "name", "name_en", "path", "source_type", "dataset", "dataset_id",
                                      "table")}
        if not records:
            note = ("the Tbilisi Architecture layer is an external WFS layer — the object lookup returns nothing; "
                    "use layer_features(261644, bbox=...) and search()/point_info for AR numbers"
                    if node.get("source_type") == "TBILISI_ARCHITECTURE" else
                    "no record with this object pk in this layer — check obj_pk (WFS property id / msmap object id)")
            return {**self._base("ms.gov.ge/msmap", MAP_SITE), "found": False, "layer": layer,
                    "records": [], "note": note, "warning": self.WARNING}
        return {**self._base("ms.gov.ge/msmap", MAP_SITE), "found": True, "layer": layer, "records": records,
                "note": ("records are public layer attributes; geometry was reduced to lon/lat and attachments / "
                         "images are not returned"), "warning": self.WARNING}

    def permits_search(self, municipality_id: int = 0, kind: str = "", cadastral_code: str = "",
                       bbox: str = "", date_from: str = "", date_to: str = "", document_no: str = "",
                       street: str = "", page: int = 1, limit: int = 20) -> dict:
        """
        Applications drawn on the map (construction permits, land-use conditions, legalisation,
        outdoor advertising, fines …), newest first, with the exact total.

        At least one of: municipality_id (platform id: Batumi 2715, Kutaisi 110 …), cadastral_code,
        bbox ("lon_min,lat_min,lon_max,lat_max"), street (a street name the map's search knows),
        document_no (exact, or a prefix ending with *). kind: a group id or words of a kind name from
        kinds() ("მშენებლობის ნებართვა", "ლეგალიზება", "გარე რეკლამა"; "" = every kind).
        date_from / date_to: YYYY-MM-DD, the day the record was put on the map (≈ registration).
        page 1-based, limit 1..100.

        Returns {total, total_pages, page, items: [{document_no, kind, kind_group_id, recorded_on,
        document_date, cadastral_code, case_id, url, lon, lat, map_url}], filters, warning}.
        Open a row with the applications tool (case_id) for status, answers and drawings. Tbilisi's
        own permits are NOT in this layer (they come from the Tbilisi Architecture Service — see
        point_info). Older rows carry no cadastral code or document date.
        """
        if not _is_int(page):
            return self._fail(f"page must be an integer >= 1, got {page!r}")
        if not _is_int(limit, 1, self.MAX_LIMIT):
            return self._fail(f"limit must be an integer 1..{self.MAX_LIMIT}, got {limit!r}")
        if municipality_id and not _is_int(municipality_id):
            return self._fail(f"municipality_id must be a positive integer, got {municipality_id!r}")
        code = ""
        if str(cadastral_code or "").strip():
            code = _cadastral(cadastral_code)
            if not code:
                return self._fail(f"cadastral_code does not look like one: {cadastral_code!r}")
        box = None
        if str(bbox or "").strip():
            try:
                box = [float(x) for x in re.split(r"[,;\s]+", str(bbox).strip())]
            except ValueError:
                box = []
            if len(box) != 4 or not (_in_georgia(box[0], box[1]) and _in_georgia(box[2], box[3])
                                     and box[0] < box[2] and box[1] < box[3]):
                return self._fail('bbox must be "lon_min,lat_min,lon_max,lat_max" inside Georgia')
        doc = re.sub(r"\s+", "", str(document_no or ""))
        if doc and not re.fullmatch(r"[0-9A-Za-z/\-]{3,40}\*?", doc):
            return self._fail(f"document_no does not look like an application number: {document_no!r}")
        street = re.sub(r"\s+", " ", str(street or "")).strip()
        if street and not 3 <= len(street) <= 80:
            return self._fail("street must be 3..80 characters")
        d1, e1 = _iso_day(date_from, "date_from")
        d2, e2 = _iso_day(date_to, "date_to")
        if e1 or e2:
            return self._fail(e1 or e2)
        if d1 and d2 and d2 < d1:
            return self._fail("date_to is before date_from")
        if not (municipality_id or code or box or doc or street):
            return self._fail("give at least one of municipality_id, cadastral_code, bbox, street, document_no")
        layers, err = self._layers()
        if err:
            return {**err, "warning": self.WARNING}
        kind_ids, kerr = self._kind_ids(kind, layers)
        if kerr:
            return self._fail(kerr)
        cql, filters = ["status='ACTIVE'"], {}
        if kind_ids:
            cql.append("universal_integration_group_id IN (%s)" % ",".join(map(str, kind_ids)))
            filters["kind_group_ids"] = kind_ids
        if municipality_id:
            cid, err = self._resolve_client(municipality_id)
            if err:
                return {**err, "warning": self.WARNING}
            cql.append(f"client_id={cid}")
            filters["municipality_id"], filters["map_client_id"] = municipality_id, cid
        if code:
            data, err = self._unified(code)
            if err:
                return {**err, "warning": self.WARNING}
            centre = _wkt_centre(((data or {}).get("naprSearchResult") or {}).get("wktShape"))
            spatial = f" OR INTERSECTS(geometry, POINT({centre[1]} {centre[0]}))" if centre else ""
            cql.append(f"(client_cadcode='{code}'{spatial})")
            filters["cadastral_code"] = code
            filters["cadastral_match"] = "code or the parcel's centre point" if centre else "code only (parcel not on the map)"
        if street:
            data, err = self._unified(street)
            if err:
                return {**err, "warning": self.WARNING}
            roads = [r for r in (data or {}).get("roadsResult") or [] if isinstance(r, dict) and r.get("geometry")]
            exact = [r for r in roads if (r.get("address") or "").casefold() == street.casefold()]
            if len(exact) != 1 and len(roads) != 1:
                return {"error": ("the map's search knows no such street" if not roads else
                                  "several streets match — repeat with one exact name"),
                        "error_code": "not_found" if not roads else "ambiguous",
                        "candidates": list(dict.fromkeys(r.get("address") for r in roads))[:20], "warning": self.WARNING}
            road = (exact or roads)[0]
            pts = _wkt_points(road["geometry"])
            pad = 0.0004                                        # ~35-45 m around the street's extent
            sb = [min(p[0] for p in pts) - pad, min(p[1] for p in pts) - pad,
                  max(p[0] for p in pts) + pad, max(p[1] for p in pts) + pad]
            cql.append(f"BBOX(geometry,{sb[1]:.6f},{sb[0]:.6f},{sb[3]:.6f},{sb[2]:.6f})")
            filters["street"] = road.get("address")
            filters["street_match"] = "bounding box of the street + ~40 m (includes neighbours of a diagonal street)"
        if box:
            cql.append(f"BBOX(geometry,{box[1]},{box[0]},{box[3]},{box[2]})")        # WFS 2.0: lat, lon
            filters["bbox"] = box
        if doc:
            cql.append(f"client_document_no LIKE '{doc[:-1]}%'" if doc.endswith("*")
                       else f"client_document_no='{doc}'")
            filters["document_no"] = doc
        if d1:
            cql.append(f"create_time >= '{d1.isoformat()}T00:00:00Z'")
            filters["date_from"] = d1.isoformat()
        if d2:
            cql.append(f"create_time < '{(d2 + timedelta(days=1)).isoformat()}T00:00:00Z'")
            filters["date_to"] = d2.isoformat()
        data, err = self._wfs(" AND ".join(cql), limit, (page - 1) * limit)
        if err:
            return {**err, "warning": self.WARNING}
        kinds = self._kind_names(layers)
        items = [self._feature(f, kinds) for f in data["features"] if isinstance(f, dict)]
        total = data.get("numberMatched") if isinstance(data.get("numberMatched"), int) else data.get("totalFeatures")
        return {**self._base("ms.gov.ge/msmap (applications layer)", MAP_SITE), "filters": filters,
                **_page_meta(total if isinstance(total, int) else None, page, limit, len(items)),
                "page": page, "page_size": limit, "items": items,
                "note": ("recorded_on = the day the record reached the map; lon / lat = centre of the "
                         "record's bounding box (4 decimals)"), "warning": self.WARNING}


if __name__ == "__main__":
    # Live self-test (real internet, ~25 requests at 1 s). CHECK FAIL = regression.
    sys.stdout.reconfigure(encoding="utf-8")
    fails = []

    def check(label, ok):
        print(f"   CHECK {'ok  ' if ok else 'FAIL'} {label}")
        if not ok:
            fails.append(label)

    def no_personal(obj):
        s = json.dumps(obj, ensure_ascii=False)
        return not (re.search(r'"(firstName|lastName|pid|livingPlace|birthDate|personName|first_name|'
                              r'last_name|personal_number|owners|file_name)"', s)
                    or _EMAIL.search(s) or re.search(r'"\d{11}"', s))

    maps, apps = MsMapsAPI(), MsApplicationsAPI()

    k = maps.kinds()
    print("== kinds:", k.get("error") or k.get("total"))
    check("application kinds from the live tree", "error" not in k and k["total"] >= 25
          and any(i["group_id"] == 12505 and "ნებართვა" in i["name"] for i in k["items"]))
    ly = maps.layers(query="ფუნქციური ზონები")
    check("layer catalogue search", "error" not in ly and ly["layers_total"] > 500 and ly["total"] >= 1)
    vw = maps.views("ქუთაის")
    check("map views", "error" not in vw and vw["views_total"] >= 20)

    b = maps.point_info(lon=41.63366, lat=41.64596, layer_group="applications")
    print("== Batumi point:", b.get("error") or (b.get("parcel"), b.get("municipality"), len(b.get("applications") or [])))
    check("Batumi point: parcel + municipality 2715 + applications",
          "error" not in b and (b["parcel"] or {}).get("cadastral_code") == "05.22.37.001"
          and (b["municipality"] or {}).get("id") == 2715 and b["municipality"]["name"] == "ბათუმი"
          and any(a["url"] and a["document_no"] for a in b["applications"]) and no_personal(b))
    t = maps.point_info(lon=44.7875, lat=41.7234)
    print("== Tbilisi point:", t.get("error") or (t.get("parcel"), len(t.get("tbilisi_architecture") or []),
                                                 len(t.get("layers") or []), t.get("failed_chunks")))
    zone = [r for l in (t.get("layers") or []) for r in l["records"] if "k1" in r["attributes"]]
    check("Tbilisi point: architecture documents + zone coefficients",
          "error" not in t and t["tbilisi_architecture"] and zone and no_personal(t))
    c = maps.point_info(cadastral_code="05.22.37.001", layer_group="applications")
    check("point by cadastral code", "error" not in c and c.get("found")
          and (c["parcel"] or {}).get("cadastral_code") == "05.22.37.001")
    s = maps.search("1426336394-91")
    check("search by document number", "error" not in s and s["found"] and s["applications"]
          and s["applications"][0]["case_id"])
    s2 = maps.search("05.24.04.010.001")
    check("search by cadastral code", "error" not in s2 and s2["parcel"] and s2["parcel"]["lon"])
    p = maps.permits_search(municipality_id=2715, kind="12505", limit=5)
    print("== permits:", p.get("error") or (p.get("total"), p.get("filters")))
    check("permits of a municipality (client id resolved from data)", "error" not in p and p["total"] > 1000
          and len(p["items"]) == 5 and p["items"][0]["recorded_on"] >= p["items"][-1]["recorded_on"])
    pc = maps.permits_search(cadastral_code="05.22.37.001")
    check("permits on a parcel", "error" not in pc and pc["total"] >= 1)
    pb = maps.permits_search(bbox="41.60,41.62,41.66,41.66", kind="ლეგალიზება", date_from="2025-01-01", limit=3)
    check("permits in a bbox + kind + date", "error" not in pb and pb["total"] is not None
          and all(i["kind_group_id"] == 12526 for i in pb["items"]))
    check("validation offline", maps.permits_search().get("error_code") == "bad_input"
          and maps.point_info(lon=41.6, lat=44.8).get("error_code") == "bad_input")

    a = apps.list(2715, limit=5)
    print("== applications:", a.get("error") or a.get("total"))
    check("applications register", "error" not in a and a["total"] > 10000 and len(a["items"]) == 5
          and any(i.get("categories") for i in a["items"]) and no_personal(a))
    one = apps.list(2715, document_no="14252985-06")
    check("register by document number", "error" not in one and one["total"] == 1)
    if one.get("items"):
        g = apps.get(one["items"][0]["case_id"])
        print("== case:", g.get("error") or (g["case"].get("case_status"), len(g["documents"]),
                                             len((g.get("document") or {}).get("files") or [])))
        check("case with answers and files, no personal data",
              "error" not in g and g["found"] and len(g["documents"]) >= 2 and g["document"]
              and any(d.get("signed_file_url") for d in g["documents"]) and no_personal(g))
    miss = apps.get(1)
    check("unknown case = found False", miss.get("found") is False)

    print(f"\n{'ALL CHECKS PASSED' if not fails else f'{len(fails)} CHECK(S) FAILED: ' + '; '.join(fails)}")
    sys.exit(1 if fails else 0)
