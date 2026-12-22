#!/usr/bin/env python3
"""
Ordo — MCP server for Georgia's legal ecosystem (Ordo ab chao: order out of legal chaos).

Sources:
  - matsne.gov.ge    - legislation (საკანონმდებლო მაცნე)
  - ecd.court.ge     - common courts' decisions & acts, court notices (CPC 78)
  - ecourt.ge / tcc.court.ge - insolvency filings, Tbilisi City Court hearings
  - supremecourt.ge  - Supreme Court cassation + Grand Chamber decisions, hearing schedule
  - constcourt.ge    - Constitutional Court acts
  - HUDOC / HUDOC-EXEC - European Court of Human Rights + execution supervision
  - info.parliament.ge - bills (კანონპროექტები) and their legislative history
  - supremecourt.ge analytics - practice generalizations, recommendations,
                       explanations, decision collections, journal
  - administrative bodies - MoF tax dispute council, Revenue Service,
                       competition agency, Public Defender, procurement
                       disputes, Bar ethics commission + Supreme Disciplinary Chamber
  - regulators       - ComCom, National Bank, GNERC, High Council of Justice, Civil Service Bureau
  - State Audit Office + Personal Data Protection Service (pdp.sao.ge and archives)
  - anti-corruption  - asset declarations, political finance, FARA registry
  - Sakpatenti       - trademarks, patents, industrial designs
Plus procedural-deadline and court state-fee calculation from live norms
(deadlines.py, state_fee.py) and
PDF text extraction with legacy Georgian font repair (pdf_text.py), and the
public registries (registries_api.py): companies, real estate, liens, movable
pledges, lawyers, law bureaus, notaries, mediators, enforcement professionals,
auditors, arbitrators, procurement supplier lists, Revenue Service status lists,
companyinfo.ge, Geostat.
Plus cross-source research (research.py): citation verification and
article-level practice search, and MCP prompts for common legal workflows.

Exposes search / full-text / classifiers / verification tools so any AI agent
can research Georgian law and court practice end-to-end. This module is a thin
transport layer: every tool forwards its arguments to a wrapper method.
"""

import json

from mcp.server.fastmcp import FastMCP

from matsne_api import MatsneAPI, open_login_window
from court_api import EcdCourtAPI, SupremeCourtAPI
from higher_courts_api import ConstitutionalCourtAPI, EchrAPI
from parliament_api import ParliamentAPI
from research import LegalResearch
from supreme_practice_api import SupremePracticeAPI
from agencies_api import (TaxDisputeCouncilAPI, RevenueServiceDisputeAPI, TaxGuidanceAPI,
                          CompetitionAgencyAPI, PublicDefenderAPI, ProcurementDisputeAPI,
                          BarEthicsAPI)
from regulators_api import (ComComAPI, NbgLegalActsAPI, NbgSanctionsAPI, NbgSupervisoryMeasuresAPI,
                            GnercAPI, HcojAPI, CivilServiceBureauAPI)
from nbg_registers_api import NbgRegistersAPI
from deadlines import DeadlineCalculator
from state_fee import FeeCalculator
from registries_api import (CompanyRegistryAPI, PropertyRegistryAPI, LienRegistryAPI,
                            MovablePledgeAPI, LawyerRegistryAPI, LawBureauRegistryAPI, NotaryAPI,
                            ProcurementListsAPI, CompanyInfoAPI, GeostatRegisterAPI,
                            MediatorRegistryAPI, InsolvencyPractitionerAPI, AuditorRegistryAPI,
                            ArbitratorRosterAPI, RevenueServiceListsAPI)
from saras_api import SarasGuidanceAPI, SarasRegistersAPI
from reportal_api import ReportalAPI
from procurement_api import ProcurementAgencySiteAPI, DrcSiteAPI, ConstructionPricesAPI, EProcurementAPI
from tendermonitor_api import TenderMonitorAPI
from tenders_ge_api import TendersGeAPI
from fiscal_budget_api import FiscalBudgetAPI, MofBudgetAPI
from public_money_registers_api import NasapSOEAPI, RdaCoopAPI, InnovationStatusAPI
from sanctions_api import SanctionsAPI
from municipal_api import (TbilisiComplaintDecisionsAPI, MsdaSiteAPI, MunicipalCalendarAPI,
                           MunicipalInfrastructureAPI, MunicipalPetitionsAPI)
from msmaps_api import MsMapsAPI, MsApplicationsAPI
from tbilisi_api import TbilisiArchitectureAPI, TbilisiCouncilAPI, TbilisiPropertyAuctionAPI
from property_permits_api import EAuctionAPI, TcsaAPI, KutaisiDocumentsAPI, PotiDocumentsAPI
from court_registers_api import PublicNotificationAPI, InsolvencyAPI, HearingScheduleAPI
from ip_api import SakpatentiAPI
from sao_api import DataProtectionAPI, StateAuditAPI, OldPdpArchiveAPI, PdpJournalAPI
from anticorruption_api import AssetDeclarationsAPI, PoliticalFinanceAPI, FaraAPI
from anticorruption_registers_api import FitrAPI, NbePublicNoticesAPI, ComcomRegistryAPI
from business_bia_api import BiaSource
from person_search import PersonSearch, PERSON_SOURCES
from business_api import BusinessSearch, load_adapters
from business_dossier import BusinessDossier
from pdf_text import extract_pdf_text, search_pdf

matsne = MatsneAPI()
ecd = EcdCourtAPI()
supreme = SupremeCourtAPI()
constcourt = ConstitutionalCourtAPI()
echr = EchrAPI()
parliament = ParliamentAPI()
research = LegalResearch(matsne, ecd, supreme, constcourt, echr)
supreme_practice = SupremePracticeAPI()
tax_disputes = TaxDisputeCouncilAPI()
rs_disputes = RevenueServiceDisputeAPI()
tax_guidance = TaxGuidanceAPI()
competition = CompetitionAgencyAPI()
ombudsman = PublicDefenderAPI()
procurement = ProcurementDisputeAPI()
bar_ethics = BarEthicsAPI()
comcom = ComComAPI()
nbg_acts = NbgLegalActsAPI()
nbg_sanctions = NbgSanctionsAPI()
nbg_measures = NbgSupervisoryMeasuresAPI()
nbg_registers = NbgRegistersAPI()
gnerc = GnercAPI()
hcoj = HcojAPI()
csb = CivilServiceBureauAPI()
deadline_calc = DeadlineCalculator()
fee_calc = FeeCalculator(deadlines=deadline_calc)
company_registry = CompanyRegistryAPI()
property_registry = PropertyRegistryAPI()
lien_registry = LienRegistryAPI()
pledge_registry = MovablePledgeAPI()
lawyer_registry = LawyerRegistryAPI()
law_bureaus = LawBureauRegistryAPI()
notaries = NotaryAPI()
procurement_lists = ProcurementListsAPI()
companyinfo = CompanyInfoAPI()
geostat = GeostatRegisterAPI()
mediators = MediatorRegistryAPI()
nbe_registers = InsolvencyPractitionerAPI()
auditors = AuditorRegistryAPI()
saras_registers = SarasRegistersAPI()
saras_guidance = SarasGuidanceAPI()
reportal = ReportalAPI()
tbilisi_decisions = TbilisiComplaintDecisionsAPI()
msda = MsdaSiteAPI()
ms_calendar = MunicipalCalendarAPI()
ms_infra = MunicipalInfrastructureAPI()
ms_idea = MunicipalPetitionsAPI()
ms_letters = MsApplicationsAPI()
ms_maps = MsMapsAPI(letters=ms_letters)
eauction = EAuctionAPI()
tbilisi_arch = TbilisiArchitectureAPI()
tbilisi_council = TbilisiCouncilAPI()
tbilisi_auction = TbilisiPropertyAuctionAPI()
tcsa = TcsaAPI()
kutaisi_docs = KutaisiDocumentsAPI()
poti_docs = PotiDocumentsAPI()
proc_site = ProcurementAgencySiteAPI()
drc_site = DrcSiteAPI()
cpp = ConstructionPricesAPI()
eproc = EProcurementAPI()
tendermonitor = TenderMonitorAPI()
tenders_ge = TendersGeAPI()
fiscal = FiscalBudgetAPI()
mof_budget = MofBudgetAPI()
nasp = NasapSOEAPI()
rda = RdaCoopAPI()
innovation = InnovationStatusAPI()
sanctions = SanctionsAPI()
arbitrators = ArbitratorRosterAPI()
rs_lists = RevenueServiceListsAPI()
court_notices = PublicNotificationAPI()
insolvency = InsolvencyAPI()
hearings = HearingScheduleAPI()
sakpatenti = SakpatentiAPI()
pdp = DataProtectionAPI()
sao = StateAuditAPI()
pdp_archive = OldPdpArchiveAPI()
pdp_journal_api = PdpJournalAPI()
declarations = AssetDeclarationsAPI()
political_finance = PoliticalFinanceAPI()
fara = FaraAPI()
fitr = FitrAPI()
nbe_notices = NbePublicNoticesAPI()
comcom_registry = ComcomRegistryAPI()
bia = BiaSource()
person_search = PersonSearch(
    company_registry=company_registry, property_registry=property_registry,
    lien_registry=lien_registry, pledge_registry=pledge_registry,
    companyinfo=companyinfo, geostat=geostat, political_finance=political_finance,
    court_notices=court_notices, insolvency=insolvency, hearings=hearings,
    lawyers=lawyer_registry, notaries=notaries, auditors=auditors, mediators=mediators,
    declarations=declarations, sakpatenti=sakpatenti, saras_registers=saras_registers)
business = BusinessSearch(adapters=load_adapters(), geostat=geostat, companyinfo=companyinfo)
business_dossier_api = BusinessDossier(
    business=business, geostat=geostat, companyinfo=companyinfo, reportal=reportal, eproc=eproc,
    procurement_lists=procurement_lists, lien_registry=lien_registry, tcsa=tcsa)

app = FastMCP(
    "ordo",
    instructions=(
        "Ordo — Georgia's public legal, registry, procurement and municipal data in one server, for "
        "lawyers, analysts and researchers. SOURCES: legislation (matsne_*: "
        "matsne.gov.ge), common courts (court_*: decisions 2018-01..2020-04, court notices served "
        "by publication, hearing schedule of the Tbilisi City Court, insolvency filings), Supreme "
        "Court (supreme_*: cassation, Grand Chamber, hearing schedule, analytics via "
        "supreme_practice_*), Constitutional Court (constitutional_*), European Court of Human "
        "Rights (echr_*: HUDOC case law + HUDOC-EXEC execution supervision), Parliament "
        "(parliament_*: bills and legislative history), administrative bodies (tax_*, rs_*, "
        "competition_*, ombudsman_*, procurement_dispute_*, bar_ethics_*) and regulators "
        "(comcom_*, nbg_*, gnerc_*, hcoj_*, csb_*), the Personal Data Protection Service and "
        "State Audit Office (pdp_*, sao_*), anti-corruption sources (asset_declaration_*, "
        "political_finance_*, fara_search), the Sakpatenti IP registers (ip_*), public "
        "registries (registry_*, companyinfo_*, geostat_*, rs_status_lists), accounting / audit "
        "supervision (saras_*: notices, FAQ, documents, news; reportal_*: sanction orders, reporting "
        "entities, audit and group data, public-interest entities, statistics, size-category "
        "calculator), public procurement (procurement_*: tenders, bids, contracts and payments, "
        "simplified purchases, consent requests, annual plans, organisations, CPV, guidance; drc_*; "
        "construction_prices_*), municipal platforms (tbilisi_complaint_*, ms_infrastructure_* "
        "incl. advanced search/work types/categories/regions/districts/municipalities, "
        "ms_idea_*, ms_calendar_*, msda_* - filter by municipality id), construction and urban "
        "planning (ms_map_point_info = what is at a point / cadastral code; ms_map_parcel_geometry "
        "+ ms_map_layer_features = issued construction permits intersecting a parcel/bbox, "
        "including Tbilisi layer 261644 and municipal layer 423446; ms_map_object_details = one "
        "layer record; ms_permits_search = permits of any municipality; ms_application_list/"
        "categories/get = public applications with decoded status/result labels and drawings; "
        "tbilisi_architecture_* = Tbilisi permits and decisions; tcsa_* = special-importance "
        "objects), municipal property and acts (eauction_*, tbilisi_property_*, tbilisi_council_*, "
        "kutaisi_documents, poti_documents), deadline and state-fee "
        "calculators (deadline_*, fee_*), PDF reading (pdf_*) and cross-source research "
        "(verify_citation, verify_citations, research_article). person_find fans out a person "
        "search across registries, court notices and political donations in one call. "
        "AUTHORITY: every court / body result carries authority_level — weigh precedent by it: "
        "7=ECHR (supranational), 6=Constitutional Court, 5=Supreme Court Grand Chamber (binding on "
        "all common courts), 4=Supreme Court cassation (also the Supreme Disciplinary Chamber rows "
        "of bar_ethics_search), 3=appeals, 2=first instance, 1=administrative bodies, regulators "
        "and public registers (reviewable by courts). Analytical guidance of the Supreme Court is "
        "4 but not binding — the Grand Chamber prevails. "
        "ERRORS: a tool 'error' (rate limit, block, layout change, unreadable PDF, unverified act, "
        "source down) is NEVER 'no results' — say what failed, and never infer absence from an "
        "error or from an empty result of a source that says it is incomplete. "
        "RATE LIMITS: supremecourt.ge allows 10 requests per minute and bans bots — call supreme_* "
        "tools sequentially, never in parallel loops; on error_code blocked_for_bot_activity tell "
        "the user the Supreme Court search is temporarily unavailable and give "
        "https://www.supremecourt.ge/ka/cases; never work around a block. HUDOC (echr_*) "
        "rate-limits bursts — make echr requests one at a time, pause and retry once on an "
        "empty/error answer (a 403 Cloudflare challenge is a bot challenge, not 'no results'). "
        "LEGISLATION: cite articles via matsne_get_article (not by reading whole codes); when the "
        "facts happened in the past pass as_of_date so you apply the version then in force; "
        "confirm an act is in force with matsne_check_status; parliament_* tools show pending "
        "bills that may change the law soon. 'What changed in this act?' = matsne_law_changes (one "
        "call: amending acts + per-article diff + new wording). PAID ACCESS: matsne sells the "
        "consolidated versions of SUBORDINATE acts (orders, resolutions); when a matsne_* result "
        "says paywalled=true its text is the ORIGINAL one - relay access_warning, never present it "
        "as the wording in force, and OFFER the user the paid mode (their OWN paid matsne "
        "subscription). Without a subscription, matsne_reconstruct_article gives ONE article's "
        "current wording cheaply: an UNOFFICIAL reconstruction from the free amending acts with a "
        "confidence level and every relevant instruction verbatim - relay its warning, and when "
        "confidence is not high say which instructions were not applied (never call matsne_law_changes "
        "and apply dozens of amending acts yourself for one article). When the user asks for paid access / to sign in and matsne_account_status "
        "says authenticated=false, call matsne_login_window right away (the request is the consent; "
        "do not offer check=true retries after a failed login): a sign-in form opens on their "
        "screen and they type the username and password THERE, NEVER in the chat (never ask for "
        "it); then matsne_account_status(check=true). No restart is needed. "
        "matsne_account_status tells whether a session is active and where it came from. "
        "VERIFY EVERY QUOTE: before quoting any law or decision in an answer run verify_citation "
        "(or verify_citations for several quotes of one source). Use matched_text when the verdict "
        "is close; mismatch, partial or not_found means DO NOT use the quote. research_article "
        "gathers an article's court practice in one call. "
        "DEADLINES AND FEES: NEVER state a procedural deadline from memory — use deadline_calculate "
        "/ deadline_get_rule and always relay their warning, quoted norm and URL; the same for "
        "court state fees (სახელმწიფო ბაჟი): fee_calculate / fee_get_rule, never amounts from "
        "memory. "
        "COVERAGE: ecd.court.ge holds common-court decisions only for 2018-01..2020-04 (nothing "
        "newer is published anywhere) — say so and use the Supreme Court search for later practice. "
        "PDFs (Grand Chamber, Supreme Court analytics, parliament files, agency, regulator and audit "
        "decisions) are read with pdf_get_text / pdf_search; an 'unreadable' PDF must be read by "
        "the user, never quoted as junk. "
        "PERSONAL DATA AND IDENTITY: registries (registry_*, companyinfo_*, geostat_*), court "
        "notices, insolvency filings, hearing schedules, political donations and asset declarations "
        "are reference data — relay their personal-data warning, mention only what the legal "
        "question needs, say that only an official extract has legal force, and build no profiles "
        "of private individuals. A NAME MATCH IS NOT AN IDENTITY MATCH: every person hit is "
        "match=id_confirmed (found by / showing the same ID or personal number) or match=name_only "
        "(namesake risk). Attribute only id_confirmed hits; confirm a name_only hit by personal "
        "number, organisation, position or year, and never merge name_only hits across sources. "
        "Search a person by name only for a concrete legal purpose (due diligence, dispute, "
        "enforcement, conflict check). For counterparty checks combine companyinfo_company, "
        "geostat_company, registry_liens, registry_movable_pledges and registry_property_parcel. "
        "SLOW SINGLE LOOKUPS: asset_declaration_* (officials only, paced at one request per 5 s; "
        "the site's robots.txt asks for slow crawling) and ip_* (Sakpatenti; robots.txt disallows "
        "automated access to its search) are on-demand single lookups — never loop over many "
        "queries."
    ),
)


# ── Matsne (legislation) ─────────────────────────────────────

@app.tool(description="""Fast title lookup of Georgian legislation on matsne.gov.ge (autocomplete over document TITLES). Returns {results: [{id (int), state: 'active'|'expired', title}], count, truncated, query_used, note?}. truncated=true means matsne's cap of 50 rows was reached and more documents match: narrow the text or use matsne_search (paged, with totals). The characters < and ' are removed from the text (matsne's firewall rejects them); query_used shows what was sent. Best way to find a known code or law by name; check `state` (active = in force, expired = repealed). Errors come back as {error, blocked?}: blocked=true means matsne answered with its Access Denied page, which can be the firewall OR a missing/restricted id - they cannot be told apart.""")
def matsne_suggest(text: str) -> dict:
    return matsne.suggest_search(text)


@app.tool(description="""Search Georgian legislation on matsne.gov.ge (საკანონმდებლო მაცნე). IMPORTANT: by default (query_target='title') only document TITLES are searched; use query_target='text' to search inside the documents and 'all' for the site's extended search (very broad: thousands of hits). Results mix active, expired and not-yet-in-force documents unless you set status ('active' = in force, 'expired' = repealed, 'toBeActivated' = adopted, not yet in force); every result carries its own `status`, `number`, `doc_type`, `organ` and `date` (the SIGNING date). Default order is signing date, newest first, so the document you want is often not first (use matsne_suggest for a known code). Dates: date_from/date_to filter the SIGNING date, published_from/published_to the PUBLICATION date on matsne (use these for 'what is new'); accepted formats DD/MM/YYYY, DD-MM-YYYY, DD.MM.YYYY, YYYY-MM-DD; invalid dates are errors (matsne itself silently ignores bad dates). page is 0-based; limit 1..200; sort one of signingDate_desc|signingDate_asc|publishDate_desc|publishDate_asc|typeName_asc|typeName_desc|issuerName_asc|issuerName_desc; query max 128 chars (< and ' are removed). doc_type is a document type such as 'კანონი' or 'დადგენილება'. label = one of matsne's 18 subject classifiers (exact text or a unique fragment, e.g. 'კოდექსები'). lang='en' searches the English translations. Returns {documents, count, page, limit, has_more, total_pages, applied_filters (every filter that was sent, normalised - check it), notes?, warnings?, total? (with_total=true adds one request for the exact total)}; or {error, blocked?}.""")
def matsne_search(query: str = "", page: int = 0, limit: int = 20, sort: str = "", issuer: str = "",
                  doc_type: str = "", number: str = "", registration_code: str = "",
                  date_from: str = "", date_to: str = "", published_from: str = "",
                  published_to: str = "", status: str = "", query_target: str = "title",
                  with_total: bool = False, label: str = "", lang: str = "ka") -> dict:
    return matsne.search(page=page, query=query, limit=limit, sort=sort, issuer=issuer,
                         doc_type=doc_type, number=number, registration_code=registration_code,
                         date_from=date_from, date_to=date_to, published_from=published_from,
                         published_to=published_to, status=status, query_target=query_target,
                         with_total=with_total, label=label, lang=lang)


@app.tool(description="""Get a legislative document: metadata (incl. status / expiry_date / in_force) and TEXT, paged. Text is returned in windows: max_chars (default 20000; 0 = everything) starting at offset; the window is cut at a word boundary and the result carries text_offset, text_total_chars, text_truncated and next_offset - call again with offset=next_offset to continue (next_offset null = end). The text never contains the amendment-history list or site footer; set include_amendments=true for the structured list of amending acts. The structure tree, comments and back-references are large and OFF by default (include_tree / include_comments / include_back_references); comments are whole-act visitor comments (unmoderated opinions, never authoritative) and back_references all citing documents. publication (0 = original) or as_of_date selects a historical version for the text (tree/comments/back-references are always current). Failed sub-requests are listed in `errors` (never silent). For ONE article use matsne_get_article, for a table of contents matsne_list_articles; for a whole code read it page by page.""")
def matsne_get_document(doc_id: int, publication: int | None = None, as_of_date: str = "",
                        include_tree: bool = False, include_comments: bool = False,
                        include_back_references: bool = False, include_amendments: bool = False,
                        max_chars: int = 20000, offset: int = 0) -> dict:
    if as_of_date:
        picked = matsne.version_for_date(doc_id, as_of_date)
        if "error" in picked:
            return picked
        publication = picked["publication"]
    doc = matsne.get_document(doc_id, publication, include_tree=include_tree,
                              include_comments=include_comments,
                              include_back_references=include_back_references,
                              max_chars=max_chars, offset=offset,
                              include_amendments=include_amendments)
    if as_of_date:
        doc["as_of_date"] = as_of_date
        doc["version"] = picked
    return doc


@app.tool(description="""Get ONE article of a law by human citation, e.g. article='361', law='სამოქალაქო კოდექსი' (or 'civil code', 'CrPC', any grammatical case, or doc_id). Superscript articles as '580¹' or '580^1' (the same key is used by matsne_list_articles). Optional part (ნაწილი) as 2, '2', '2¹' or '2^1' - exact match: part 2 never contains part 2¹; an article without numbered parts gives a part_error. as_of_date (DD/MM/YYYY or YYYY-MM-DD) returns the version in force on that date - use it whenever the facts happened in the past. lang='en' (or 'ka'; nothing else) returns matsne's unofficial English translation (+ PDF link) when one exists. Returns text, amendment_notes (the amending-act footnote lines under the article), a stable URL to cite, and publication/version_date. IMPORTANT: if the result has a `warning` / `other_matches_detail`, the page also holds a second, bracketed block with the same number - an amendment shown ahead of its entry into force ('ამოქმედდეს <date>'); read it before relying on `text`. A U+FFFD warning means matsne's own text is mangled at that spot - check the official PDF before quoting.""")
def matsne_get_article(article: str, law: str = "", doc_id: int = 0, part: int | str | None = None,
                       as_of_date: str = "", publication: int | None = None,
                       lang: str = "ka") -> dict:
    return matsne.get_article(article, law=law, doc_id=doc_id, part=part,
                              publication=publication, as_of_date=as_of_date, lang=lang)


@app.tool(description="""Table of contents of a law: every article key, display label and heading (+ size in characters), parsed exactly like matsne_get_article, so every listed key can be fetched. Use it to find superscript articles ('580^1' = 580¹) or the first/last article of a chapter instead of guessing keys. law = name or abbreviation (civil code, CrPC, ...) or doc_id; publication / as_of_date select a historical version; lang 'ka' or 'en'. keys_with_other_matches names articles for which the page also shows a bracketed not-yet-in-force block (read them with matsne_get_article). SIZE: one row per article, so a large code is a large answer (Civil Code: ~230 KB) - call it once and reuse it.""")
def matsne_list_articles(doc_id: int = 0, law: str = "", publication: int | None = None,
                         as_of_date: str = "", lang: str = "ka") -> dict:
    return matsne.list_articles(doc_id=doc_id, law=law, publication=publication,
                                as_of_date=as_of_date, lang=lang)


@app.tool(description="""Read several articles of ONE law in a single request: articles = a list of keys (['361', '1507^1']) or a range string '361-365' (inclusive, in document order - superscript articles in between are included; list items may themselves be ranges, e.g. ['40', '67^1-70']). At most 30 articles per call (the error says how many were requested). Returns each article in the matsne_get_article shape (heading, text, amendment_notes, url, publication, version_date, plus warning / other_matches_detail when a bracketed pending block exists) and `missing` for keys not in this version. as_of_date / publication select the version; lang 'ka' or 'en'.""")
def matsne_get_articles(articles: list[str] | str, law: str = "", doc_id: int = 0,
                        publication: int | None = None, as_of_date: str = "",
                        lang: str = "ka") -> dict:
    return matsne.get_articles(articles, law=law, doc_id=doc_id, publication=publication,
                               as_of_date=as_of_date, lang=lang)


@app.tool(description="List all consolidated versions (რედაქციები) of a legislative document (publication index + date, 0 = original) and the amending acts behind each version (number, adoption/publication dates, link). Version dates are adoption dates of the amending act, not entry into force.")
def matsne_list_versions(doc_id: int) -> dict:
    return matsne.list_versions(doc_id)


@app.tool(description="""Diff two versions of a legislative document article by article. Returns the COMPLETE lists of added, removed and modified article keys ('1145', '580^1'), modified_count, and unified diffs for the first max_articles modified articles (default 30; 0 = all) in `diffs`, with diffs_shown / diffs_omitted / truncated - fetch an omitted article's diff by repeating the call with article='<key>'. to_publication omitted = current version; article limits the diff to one article (an unparseable value is an error). The page tail (amendment list, attachments) is not part of any article, so the last article is no longer reported as changed. Pending bracketed amendments ('ამოქმედდეს …') are not compared (the in-force block is).""")
def matsne_compare_versions(doc_id: int, from_publication: int, to_publication: int | None = None,
                            article: str = "", max_articles: int = 30) -> dict:
    return matsne.compare_versions(doc_id, from_publication, to_publication, article, max_articles)


@app.tool(description="""'This act was amended - what changed?' in ONE call (use it instead of reading every amending act). Give doc_id or law (name / abbreviation) and optionally a period: from_date / to_date (DD/MM/YYYY or YYYY-MM-DD; the text as it stood ON from_date is compared with the text ON to_date, default now) or from_publication / to_publication (indexes from matsne_list_versions). With no period it explains the LATEST amendment (previous version -> current). Returns from / to versions, amending_acts (number, adoption and publication dates, title, url), summary, caveat and a `mode`: 'article_diff' = complete lists added / removed / modified of article keys plus, per changed article (first max_articles, default 20; article='<key>' for one), change, heading, a unified diff, `text` = the article's consolidated wording in the 'to' version, amended_by (the new amendment footnotes) and url; 'amending_acts_only' = matsne did not serve the consolidated versions (paid access: consolidated versions of SUBORDINATE acts - orders, resolutions - need the user's own matsne subscription), so the TEXT of the newest max_amending_acts amending acts is returned instead, with access_warning - relay it and do not claim to know the consolidated wording; for ONE article's current wording use matsne_reconstruct_article instead (it applies the amending acts for you, unofficial, with a confidence level); 'text_diff' = a document without articles, one diff of the body; 'no_change' / 'no_versions' = nothing was amended in the period. max_chars caps each text / diff (0 = no cap). Version dates are adoption dates of the amending acts, not entry into force (caveat). `authenticated` says whether the server was signed in to matsne.""")
def matsne_law_changes(doc_id: int = 0, law: str = "", from_date: str = "", to_date: str = "",
                       from_publication: int | None = None, to_publication: int | None = None,
                       article: str = "", max_articles: int = 20, max_chars: int = 4000,
                       max_amending_acts: int = 5) -> dict:
    return matsne.changes(doc_id=doc_id, law=law, from_date=from_date, to_date=to_date,
                          from_publication=from_publication, to_publication=to_publication,
                          article=article, max_articles=max_articles, max_chars=max_chars,
                          max_amending_acts=max_amending_acts)


@app.tool(description="""Current wording of ONE article of an act WITHOUT a matsne subscription - the cheap way when a result says paywalled=true (consolidated versions of SUBORDINATE acts - orders, resolutions - are paid on matsne; the amending acts are free). Give article ('14', '67¹' / '67^1') and doc_id (or law), optionally part. For a paywalled act it returns: original_text (the act as first published), `instructions` = every instruction of the amending acts that touches this article, chronological and VERBATIM (amending_act number / date / url, op, target, new_text, status applied | not_applied + reason | unparsed), reconstructed_text = an UNOFFICIAL text built by applying only what can be applied unambiguously (whole article / numbered part / sub-point replaced, added or repealed; exact word replacement when the words occur once), confidence = high (every instruction touching the article was applied) | partial | none (then the text is incomplete: read the not_applied / unparsed instructions yourself), entry_into_force and other_provisions (quoted, NOT evaluated - future_dates_in_entry_into_force flags dates after today), warning. ALWAYS relay `warning`: this is not the official consolidated version, which prevails (the user can get it with their own matsne subscription - matsne_login_window). A large act is indexed over several calls: while complete=false (acts_indexed / acts_total) call again with the same arguments - each call reads at most max_fetch (default 20, cap 60) amending acts, the work is saved on disk and never repeated. For a law / code (or a signed-in subscriber) it returns matsne's real consolidated article (mode='consolidated'), no reconstruction. Checked against matsne's paid consolidated text (Resolution №257, Order №996 with 402 amending acts) and against laws: no article marked 'high' differed in wording (differences were punctuation/spacing or typos matsne fixed itself); 'partial' results list what could not be applied.""")
def matsne_reconstruct_article(article: str, doc_id: int = 0, law: str = "", part: str = "",
                               max_fetch: int = 20, max_chars: int = 6000) -> dict:
    return matsne.reconstruct_article(article, doc_id=doc_id, law=law, part=part or None,
                                      max_fetch=max_fetch, max_chars=max_chars)


@app.tool(description="""Is this server signed in to matsne.gov.ge with the user's OWN (paid) account? Laws and codes are consolidated for everybody; the account matters for SUBORDINATE normative acts (ministerial orders, government resolutions), whose consolidated versions matsne sells - without it matsne serves their ORIGINAL text and the matsne_* results say paywalled=true with an access_warning. Returns {configured (environment variables set), authenticated, state: anonymous | ok | failed | expired, session_source?: saved_file | environment, error_code? (e.g. saved_session_expired, bad_credentials, login_unconfirmed), error?, logged_in_at?, saved_session: {file, present, state}, login_command, environment_variables, unlocks, how_to_enable?}. check=true uses the saved session / signs in now (one attempt; never repeated after a rejected login, a CAPTCHA or a blocked account, so the account cannot be locked); check=false only reports. How a user enables it: matsne_login_window (recommended), or `login_command` ONCE in a terminal on the computer that runs this server - it asks the username and password THERE (password never shown, never stored) and saves only the session cookie; the server picks it up on the next request, no restart. When authenticated=false (how_to_enable is present): if the user asked for paid access / to sign in, call matsne_login_window right away; otherwise OFFER the paid mode and call it once they agree (a sign-in form on the user's screen - the easiest way, no terminal) and afterwards matsne_account_status(check=true). Alternative: MATSNE_USERNAME / MATSNE_PASSWORD in the MCP client configuration. NEVER ask the user to type a password into the chat; credentials and cookies are never returned.""")
def matsne_account_status(check: bool = False) -> dict:
    return matsne.account_status(check=check)


@app.tool(description="""Open a matsne.gov.ge SIGN-IN WINDOW on the user's screen (the computer that runs this server) so the user can enable paid access to consolidated versions of subordinate acts with their OWN paid matsne account - no terminal needed. Call it when the user asks for paid access / to sign in and the server is not signed in (matsne_account_status authenticated=false - also after a failed MATSNE_USERNAME / MATSNE_PASSWORD login), or after the user accepted your offer (offer it when a result says paywalled=true). Do not call it while authenticated=true. The user types the username and password INTO THAT WINDOW: never ask for them and never accept them in the chat. Only the session cookie is saved (a per-user file outside the repo); the server uses it on the next request, no restart. The window has a 'Remember password' box (Windows): ticked, the account is kept in the Windows Credential Manager and the server signs in again by itself when matsne ends the session. The window closes itself 10 s after a successful sign-in. Returns at once {opened, message} - tell the user to sign in in the window and say when it shows 'signed in', then call matsne_account_status(check=true) (expect authenticated=true, session_source=saved_file). If no window can be shown (remote server, no display): {opened: false, error, terminal_command, alternative} - relay those. At most one window at a time.""")
def matsne_login_window() -> dict:
    return open_login_window()


@app.tool(description="""'Is this still good law?' for a legislative act: in_force (true / false / null), status ('active', 'active_until' = matsne lists a FUTURE expiry date, see expires_on; 'expired'; 'unknown' = page unavailable, which can mean bot-block, PRO-restricted or a non-existent id), expiry_date, checked_on (today's date in Georgia, UTC+4, used for the comparison), latest version, the most recent amending acts and how many documents cite it (back_references_count = distinct citing documents, see back_references_basis; null on failure). Check this before relying on any act.""")
def matsne_check_status(doc_id: int) -> dict:
    return matsne.check_status(doc_id)


@app.tool(description="""Structure tree (chapters/articles with their page anchors `part_N`) of a legislative document. publication=None (default) = the CURRENT consolidated version; give a number from matsne_list_versions for an older one (0 = original text, not available for every document). Returns {publication, Title, Anchor, DocumentPart} - DocumentPart can be an object or an array. The anchors match the live page for the current publication and can be used with matsne_get_back_references / matsne_get_comments (part_N), but a few repealed articles share one anchor; to read an article use matsne_get_article. SIZE: the whole tree comes back at once (Civil Code: ~280 KB); to find an article prefer matsne_list_articles / matsne_get_article. Errors: {error, blocked?} (blocked = Access Denied page: firewall OR missing id, indistinguishable).""")
def matsne_get_tree(doc_id: int, publication: int | None = None) -> dict:
    return matsne.get_tree(doc_id, publication=publication)


@app.tool(description="""Documents that cite a legislative document (amending acts, regulations, explanations). part_id: '0' (default) = documents citing the act or ANY of its parts (distinct documents); 'DOCUMENT' = documents citing the act as a whole; a number N or 'part_N' = documents citing that part (anchors from matsne_get_tree). Returns [{id (int), title, group, groupOriginal, isExplanation, links}]; [] = nobody cites it (or the id is unknown); [{error}] on failure. Not a complete list of amending acts - use matsne_list_versions for those.""")
def matsne_get_back_references(doc_id: int, part_id: str = "0") -> list[dict]:
    return matsne.get_back_references(doc_id, part_id)


@app.tool(description="""Visitor comments on a legislative document on matsne.gov.ge. part_id: 'DOCUMENT' (default) = comments on the act as a whole; a number N or 'part_N' = comments on one article/part; '0' or 'index' = NOT comments but the list of parts that have comments (partId, partTitle, count, url). SIZE: a heavily discussed act returns every comment at once (Civil Code, 'DOCUMENT': ~900 KB) - start with 'index' and then read one part. WARNING: comments are unmoderated personal opinions of site visitors, often informal or transliterated - never an official interpretation or legal authority (each has authoritative=false). Commenter e-mail/login/ids are not returned (author = display name + stated interest). Errors: [{error, blocked?}].""")
def matsne_get_comments(doc_id: int, part_id: str = "DOCUMENT") -> list[dict]:
    return matsne.get_comments(doc_id, part_id)


@app.tool(description="""Low-level: matsne's inline fragment endpoint for the CURRENT text. DANGEROUS for citation: its numbering does not always match the tree/page anchors - it can return the whole document (default anchor 'document' = 700,000+ characters), an empty result, or a neighbouring article; the result's `warning` says when. To read a specific article use matsne_get_article / matsne_get_articles instead. as_text=true (default here) returns plain text, max_chars caps it (truncated, total_chars). Errors: {error, blocked?}.""")
def matsne_get_linked(doc_id: int, anchor: str = "document", as_text: bool = True,
                      max_chars: int = 20000) -> dict:
    return matsne.get_linked(doc_id, anchor, as_text=as_text, max_chars=max_chars)


@app.tool(description="""Quick keyword lookup of legislation by TITLE (via matsne's suggest endpoint, at most 50 candidates). By default returns only documents currently IN FORCE (only_active=true); only_active=false also returns repealed ones with their status. Returns [{id (int), title, status, url}] or [{error, blocked?}] on failure. For paging, date filters or full-text use matsne_search.""")
def matsne_search_by_keyword(keyword: str, max_results: int = 10,
                             only_active: bool = True) -> list[dict]:
    return matsne.search_by_keyword(keyword, max_results, only_active)


@app.tool(description="""Has matsne.gov.ge published at least one document TODAY (publication date, Georgia time UTC+4)? Returns {published_today: bool, date}; {error} if matsne could not be queried (never a false 'no'). Based on the publication date, not the signing date.""")
def matsne_has_today() -> dict:
    try:
        return {"published_today": matsne.has_today(), "date": str(matsne._georgia_today())}
    except Exception as e:  # the wrapper raises RuntimeError; never turn any failure into a 'no'
        return {"error": str(e)}


@app.tool(description="""All documents published on matsne.gov.ge today (Georgia date, UTC+4; publication date, not signing date; every page). Each row: id, title, date (signing date), number, doc_type, organ, status, url. [] = nothing published yet today; [{error}] on failure.""")
def matsne_today_documents() -> list[dict]:
    return matsne.today_documents()


@app.tool(description="""Everything matsne.gov.ge PUBLISHED between two dates (inclusive; date_to defaults to date_from) - the 'what is new / what changed' feed, e.g. matsne_published('18/11/2026') -> 26 documents. Uses the publication date (a document signed on the 13th may be published on the 18th). Formats DD/MM/YYYY, DD-MM-YYYY, DD.MM.YYYY, YYYY-MM-DD. Pages through ALL pages (max 2000 documents; complete=false + note if the cap was hit). Returns {date_from, date_to, count, documents: [{id, title, date (signing), number, doc_type, organ, status, url}], complete, note?} or {error, documents (partial), complete: false}.""")
def matsne_published(date_from: str, date_to: str = "") -> dict:
    return matsne.published_on(date_from, date_to)


# ── Common courts (ecd.court.ge) ─────────────────────────────

@app.tool(description="""Search common-court decisions (ecd.court.ge). COVERAGE: only decisions dated 2018-01 to 2020-04. Lower-court decisions after April 2020 are not published anywhere (Organic Law on Common Courts art. 13(3¹) is not implemented), so use supreme_search for later practice.

Filters:
- case_no: the FULL 18-digit number exactly as in a result's case_number. Partial numbers never match.
- date range: YYYY-MM-DD; DD/MM/YYYY and DD.MM.YYYY are also accepted.
- instance_id: 1=first, 2=appeals, 3=supreme.
- court_code: the 3-digit CourtId from court_classifiers kind=courts, e.g. '033'.
- case_category_id, decision type_id.
- litigation_type_id: the numeric LitigationTypeId, NOT the compound 'Id'.
An invalid filter returns an error and is never silently ignored.

texts:
- One word is a substring match, so stems work (e.g. 'ალიმენტ').
- Several words are an exact phrase of whole adjacent words: write '361-ე მუხლის', not '361-ე მუხლ'.
- Several list items are ANDed.
- End a word with * to OR-search all its case forms ('სამოქალაქო კოდექსის 361-ე მუხლ*').

Paging: take is at most 50. skip+take must stay at or below 10,000 (the index's result window); deeper paging returns an error - narrow by dates or court instead. has_more tells whether more pages exist.

For one article prefer court_search_article. Results carry authority_level.""")
def court_search_decisions(
    case_no: str = "",
    date_from: str = "",
    date_to: str = "",
    instance_id: int | str = "",
    court_code: str = "",
    case_category_id: int | str = "",
    litigation_type_id: int | str = "",
    type_id: int | str = "",
    texts: list[str] | None = None,
    skip: int = 0,
    take: int = 20,
    expand: bool = True,
) -> dict:
    return ecd.search_decisions(
        case_no=case_no,
        date_from=date_from or None,
        date_to=date_to or None,
        instance_id=instance_id,
        court_code=court_code,
        case_category_id=case_category_id,
        litigation_type_id=litigation_type_id,
        type_id=type_id,
        texts=texts or [],
        skip=skip, take=take, expand=expand,
    )


@app.tool(description="""Common-court decisions (ecd.court.ge, 2018-01..2020-04) that cite ONE article.

- article: '361', '151^1' or '151¹'. Anything else returns an error.
- law: in the GENITIVE as decisions write it ('სამოქალაქო კოდექსის', 'სისხლის სამართლის კოდექსის').
- mode: auto | phrase (law and article adjacent) | cooccur (both anywhere, higher recall) | classifier (Criminal Code / Administrative Offences Code litigation-type codes; these are recorded almost only on first-instance criminal decisions, so classifier counts are a LOWER BOUND and total_exact is always false in this mode - read the 'warning').

total is a lower bound unless total_exact is true. Do not report a lower bound as a complete count.""")
def court_search_article(article: str, law: str = "", mode: str = "auto", part: str = "",
                         instance_id: int | str = "", case_category_id: int | str = "",
                         date_from: str = "", date_to: str = "", skip: int = 0,
                         take: int = 20) -> dict:
    return ecd.search_article(article, law=law, mode=mode, part=part or None,
                              instance_id=instance_id or None,
                              case_category_id=case_category_id or None,
                              date_from=date_from or None, date_to=date_to or None,
                              skip=skip, take=take)


@app.tool(description="Get the full text of a common-court decision by decision_document_id and instance_id - the `id` and `instance_id` fields of a court_search_decisions result. An unknown id or wrong instance_id returns {error, not_found: true}. Ids are per instance, so use the pair from the search result.")
def court_get_decision(decision_document_id: int, instance_id: int) -> dict:
    return ecd.get_decision(decision_document_id, instance_id)


@app.tool(description="""Classifier dictionaries for the court_search_decisions filters. kind is one of: instances, courts, case_categories, litigation_types, decision_types. Pass instance_id and/or case_category_id to cascade.

The usable filter codes are CourtId (3-digit string) and LitigationTypeId (numeric, not the compound 'Id').

litigation_types: the server repeats each type once per instance; dedupe=true keeps one row per LitigationTypeId. The server cuts unfiltered lists at 10,000 rows ('truncated': true + warning) - filter by case_category_id and filter_text, e.g. the article number '177'. limit caps the rows returned (rows_before_limit says how many there were).

An invalid instance_id returns an error.""")
def court_classifiers(
    kind: str = "instances",
    instance_id: int | str = "",
    case_category_id: int | str = "",
    filter_text: str = "",
    dedupe: bool = True,
    limit: int = 500,
) -> dict:
    iid = instance_id if instance_id not in ("", None) else None
    cid = case_category_id if case_category_id not in ("", None) else None
    if kind == "instances":
        return ecd.get_instances()
    if kind == "courts":
        return ecd.get_courts(iid)
    if kind == "case_categories":
        return ecd.get_case_categories(iid, filter_text)
    if kind == "litigation_types":
        return ecd.get_litigation_types(iid, cid, filter_text, dedupe=dedupe, limit=limit)
    if kind == "decision_types":
        return ecd.get_decision_types(iid, filter_text)
    return {"error": f"Unknown kind: {kind}"}


@app.tool(description="""Verify a court act (სასამართლო აქტი) by its barcode (შტრიხკოდი) AND case number, both exactly as printed on the document.

Returns verified: true, plus document_name and pdf_url, only when ecd.court.ge holds a matching act. verified: false (pdf_url null) means NO act matches - tell the user the document could not be verified; it may be mistyped or not genuine.

An 'error' without 'verified' means the check itself failed. Never present an unverified act as verified.""")
def court_verify_act(barcode: str, case_no: str) -> dict:
    return ecd.verify_act(barcode, case_no)


# ── Court notices, insolvency filings, hearings (court_registers_api.py) ──

@app.tool(description="""Court notices served by publication (საჯარო შეტყობინება, CPC art. 78) on ecd.court.ge. These are summonses, judgments, default judgments, rulings and claims that a court could not deliver personally.

Search:
- party: name text matched against addressee/parties. One word is a substring; several words are an exact phrase.
- case_no.
- dates: publication date range.
- court_code: 3-digit, from court_classifiers.
- notice_type: id from court_notice_types.
- skip/take: take <= 50.
At least a party (>= 3 chars), case_no or date range is required.

COVERAGE: only notices currently published (about the last 4 months); this is not an archive.

Names match as text only. There is no personal number, so namesakes are common and every item is match:'name_only'. A notice is not proof of the outcome. Relay the warning, confirm identity before attributing anything to a person, and mention only what the legal question needs.""")
def court_notices_search(party: str = "", case_no: str = "", date_from: str = "",
                         date_to: str = "", court_code: str = "", notice_type: str = "",
                         skip: int = 0, take: int = 20) -> dict:
    return court_notices.search(party=party, case_no=case_no, date_from=date_from or None,
                                date_to=date_to or None, court_code=court_code,
                                notice_type=notice_type, skip=skip, take=take)


@app.tool(description="Notice types for court_notices_search(notice_type=…), e.g. 8 = default judgment (დაუსწრებელი გადაწყვეტილება), 3 = summons (უწყება).")
def court_notice_types() -> dict:
    return court_notices.notice_types()


@app.tool(description="Insolvency (bankruptcy / rehabilitation) filings in Georgian courts (ecourt.ge). Search by party (participant name text, >= 3 chars), case_no, filing date range and court_code (codes from insolvency_courts: Tbilisi, Kutaisi, Rustavi, Gori, Zestafoni). 20 rows per page (page is 1-based); total covers all matches, back to at least 2017. Each item: case_no, court, judge, parties, filed_date, url. Names match as text only (items are match:'name_only', namesakes possible). A filing is not a ruling. Relay the warning and confirm identity before attributing.")
def insolvency_search(party: str = "", case_no: str = "", date_from: str = "",
                      date_to: str = "", court_code: str = "", page: int = 1) -> dict:
    return insolvency.search(party=party, case_no=case_no, date_from=date_from or None,
                             date_to=date_to or None, court_code=court_code, page=page)


@app.tool(description="Court codes for insolvency_search(court_code=…).")
def insolvency_courts() -> dict:
    return insolvency.courts()


@app.tool(description="One insolvency filing in full (ecourt.ge InsolvencyInner) by doc_id + instance_id from an insolvency_search item: case number, court, judge, participants (party names only; namesakes possible), publication datetime ISO, and published attachment list [{title, timestamp, file_id, absolute url}] (links only — never auto-downloaded). with_text=true explicitly reads at most 2 attachment PDFs (paced, bounded max_chars, 11-digit numbers scrubbed) and sets text_truncated/chars/pages/errors. 404 → not_found; malformed page → layout_changed. A filing or attachment is NOT a ruling; insolvency records are personal/business case data — relay the warning and confirm identity before attributing. Reference copy only: the official court document prevails; party names are match name_only (never attribute a namesake without confirmation).")
def insolvency_get(doc_id: str, instance_id: str, with_text: bool = False,
                   max_chars: int = 6000) -> dict:
    return insolvency.get(doc_id, instance_id, with_text=with_text, max_chars=max_chars)


@app.tool(description="""Hearing schedule of the Tbilisi City Court (tcc.court.ge), searched by party or judge name text (party required, >= 3 chars). Dates default to today through today+30 days; earlier dates also work. category: all | criminal | civil | administrative. Each item: hearing_date, hearing_time, sides, judge, room, case_category.

Other courts (Tbilisi/Kutaisi appeals, Batumi/Kutaisi/Rustavi city) have no searchable schedule and are not covered; for the Supreme Court use supreme_hearing_schedule.

A hearing is not a judgment and says nothing about the outcome. Names match as text only (match:'name_only'). Relay the warning and confirm identity before attributing.""")
def court_hearings_search(party: str, date_from: str = "", date_to: str = "",
                          category: str = "all", page: int = 0) -> dict:
    return hearings.search(party=party, date_from=date_from or None, date_to=date_to or None,
                           court="tbilisi_city", category=category, page=page)


# ── Supreme Court (supremecourt.ge) ──────────────────────────

@app.tool(description="""Search Supreme Court of Georgia cassation decisions (supremecourt.ge), 30 per page.

Filters:
- palata: 0=administrative, 1=civil, 2=criminal.
- case number.
- decision dates: YYYY-MM-DD, DD/MM/YYYY or DD.MM.YYYY.
- judge: at least 3 characters.
- result code and appeal-type code: from supreme_classifiers.
- category / kind codes: from supreme_case_categories; palata 0/1 only.
- texts: up to 6 full-text terms, ANDed.

Results carry total, total_pages and has_more. The site does not order same-date decisions stably, so repeats across pages are removed ('duplicates_removed'); for complete lists narrow by dates.

RATE LIMIT: the site allows 10 requests per minute and bans bots. Ordo spaces requests about 7 s apart and caches them, so call this tool sequentially, never in parallel loops. Errors carry an error_code:
- 'rate_limited': wait retry_after_seconds.
- 'blocked_for_bot_activity': the site has blocked this server's IP. Tell the user the Supreme Court search is temporarily unavailable and give https://www.supremecourt.ge/ka/cases.
- 'empty_response' / 'layout_changed': NOT 'no results'.""")
def supreme_search(
    palata: int = 1,
    page: int = 1,
    texts: list[str] | None = None,
    case_number: str = "",
    date_from: str = "",
    date_to: str = "",
    judge: str = "",
    result: str = "",
    appeal_type: str = "",
    category: str = "",
    kind: str = "",
) -> dict:
    return supreme.search_cases(
        palata=palata, page=page, texts=texts or [],
        case_number=case_number, date_from=date_from, date_to=date_to,
        judge=judge, result=result, appeal_type=appeal_type,
        category=category, kind=kind,
    )


@app.tool(description="Get the full text of a Supreme Court cassation decision by case id and palata (both come from supreme_search results). Unknown id/palata gives an error with not_found: true. The same 10 requests/minute limit and the same error codes as supreme_search apply.")
def supreme_get_case(case_id: int, palata: int) -> dict:
    return supreme.get_case(case_id, palata)


@app.tool(description="Supreme Court result (shedegi) and appeal-type (sSaxe) codes for the supreme_search filters. Category/kind codes: use supreme_case_categories.")
def supreme_classifiers() -> dict:
    return {
        "result_codes": supreme.RESULT_CODES,
        "appeal_type_codes": supreme.APPEAL_TYPE_CODES,
        "palata": supreme.PALATA,
    }


@app.tool(description="Category codes for supreme_search(category=…), or, given category, the kind codes for supreme_search(kind=…). palata 0 (administrative) or 1 (civil); the criminal chamber has no categories. Read live from the court's search form (counts toward supremecourt.ge's 10 requests/minute limit; same error codes as supreme_search).")
def supreme_case_categories(palata: int = 1, category: str = "") -> dict:
    return supreme.case_categories(palata, category)


@app.tool(description="""Supreme Court GRAND CHAMBER decisions: the binding norm interpretations (authority_level 5, mandatory for all common courts). category: civil, criminal, admin, or norms (the compiled norm interpretations).

Each item is a PDF with title, year, date (ISO, when the title gives day and month) and case_number.

The court's static archive has nothing after 2017 (civil), 2014 (criminal) and 2009 (admin). Look for later Grand Chamber rulings with supreme_search (texts=['დიდი პალატა']).

Read a PDF with pdf_get_text / pdf_search.""")
def supreme_grand_chamber(category: str = "civil") -> dict:
    return supreme.grand_chamber(category)


@app.tool(description="Supreme Court of Georgia published hearing schedule (supremecourt.ge/ka/schedule): upcoming ORAL hearings only (a handful; most cassation cases are decided without one). Each item: chamber, start/end (ISO), case_number, category, judge, parties. Optional filters: party (text, >= 3 chars) and case_number. A hearing is not a decision; party names match as text only (namesakes possible), so items are match:'name_only'. Relay the warning; confirm identity before attributing.")
def supreme_hearing_schedule(party: str = "", case_number: str = "") -> dict:
    return supreme.hearing_schedule(party=party, case_number=case_number)


# ── Constitutional Court (constcourt.ge) ─────────────────────

@app.tool(description="""Search Constitutional Court of Georgia acts (authority_level 6).

Search fields:
- fullsearch: title / number / result, partial. Claimants appear in titles ('X v. Parliament of Georgia').
- intext: full text; phrase=true for an exact phrase.
- number: e.g. 'N1/21/1727'.
- name.
- date range: YYYY-MM-DD or DD/MM/YYYY.

Filters: judge, collegium, defendant, result and act_type each take ids or names from constitutional_filters, e.g. collegium='პლენუმი', defendant='საქართველოს პარლამენტი', act_type='გადაწყვეტილება'. An ambiguous name returns an error listing the candidates.

Paging: quantity is 10/20/50/100. Use page; total_pages and has_more come back.

Items carry act_type, number, date (ISO), collegium, judges, defendants and result.

WARNING: the site's intext search is not deterministic. Repeated runs return different acts, so intext results are flagged results_unstable. Treat them as a sample and confirm with fullsearch, number or filters.""")
def constitutional_search_acts(
    fullsearch: str = "",
    intext: str = "",
    number: str = "",
    name: str = "",
    date_from: str = "",
    date_to: str = "",
    quantity: int = 20,
    sort: str = "",
    page: int = 1,
    judge: list[str] | None = None,
    collegium: list[str] | None = None,
    defendant: list[str] | None = None,
    result: list[str] | None = None,
    act_type: list[str] | None = None,
    phrase: bool = False,
) -> dict:
    return constcourt.search_acts(
        fullsearch=fullsearch, intext=intext, number=number, name=name,
        date_from=date_from, date_to=date_to, quantity=quantity, sort=sort, page=page,
        judge=judge, collegium=collegium, defendant=defendant, result=result,
        act_type=act_type, phrase=phrase,
    )


@app.tool(description="""Full text of a Constitutional Court act by its legal id (from constitutional_search_acts). Also returns:
- source_file_url: the court's .doc/.docx original.
- citation: the court's own citation string; use it when citing.
- related_acts.

An unknown id returns {error, not_found: true}.""")
def constitutional_get_act(legal_id: int) -> dict:
    return constcourt.get_act(legal_id)


@app.tool(description="Option lists for constitutional_search_acts filters: judge, collegium (პლენუმი / I კოლეგია / II კოლეგია), defendant (state bodies), result, act_type. Each [{id, name}].")
def constitutional_filters() -> dict:
    return constcourt.filter_options()


# ── European Court of Human Rights (HUDOC) ───────────────────

@app.tool(description="""Search European Court of Human Rights case law (HUDOC, authority_level 7).

Filters:
- respondent: state code, e.g. 'GEO'.
- article: Convention article, e.g. '6', '6-1', '8', 'P1-1'.
- appno: application number.
- text: free-text word or phrase, searched in the full text.
- doc_type: judgment | decision | communicated | legal_summary.
- importance: 1=key case ... 4=low; key_cases_only=true is the same as importance 1.
- date_from/date_to: document date.
- language: 'ENG' / 'FRE' = originals; 'GEO' = Georgian translations and summaries, mostly by the Supreme Court of Georgia's Human Rights Centre (unofficial; cite the original); '' = any language.

Each item carries doc_type, formation, date (the judgment/decision date; publication_date separately), importance_label, articles and conclusion.

HUDOC rate-limits bursts (it answers HTTP 404): call it sequentially and retry once after a pause. A 403 with Cloudflare challenge is a bot challenge, not 'no results'.""")
def echr_search(
    respondent: str = "",
    article: str = "",
    appno: str = "",
    text: str = "",
    language: str = "ENG",
    start: int = 0,
    length: int = 20,
    doc_type: str = "",
    importance: str = "",
    date_from: str = "",
    date_to: str = "",
    key_cases_only: bool = False,
) -> dict:
    return echr.search(
        respondent=respondent, article=article, appno=appno, text=text,
        language=language, start=start, length=length, doc_type=doc_type,
        importance=importance, date_from=date_from, date_to=date_to,
        key_cases_only=key_cases_only,
    )


@app.tool(description="Get the full text of an ECHR decision by its HUDOC itemid (from echr_search results). itemid must look like '001-57574'. An unknown or empty document returns {error, not_found: true}. NOTE: HUDOC rate-limits - call sequentially and retry once if empty/error.")
def echr_get_case(itemid: str) -> dict:
    return echr.get_case(itemid)


@app.tool(description="""Execution of an ECHR judgment under Committee of Ministers supervision (HUDOC-EXEC). Best key: appno (application number, e.g. '4100/24'); or text (case name). respondent defaults to 'GEO'. Returns:
- cases: status 'pending' (still supervised) or 'closed' (final resolution); supervision 'standard' or 'enhanced'; case_type 'leading' or 'repetitive'; judgment_date. English and French rows are both listed.
- documents: action plans and reports, decisions, resolutions.
Authority: the Committee of Ministers' supervision record; cite it as such. Call sequentially like echr_search.""")
def echr_execution_status(appno: str = "", text: str = "", respondent: str = "GEO",
                          start: int = 0, length: int = 20) -> dict:
    return echr.execution_status(appno=appno, respondent=respondent, text=text,
                                 start=start, length=length)


# ── Parliament (info.parliament.ge) ──────────────────────────

@app.tool(description="""Search bills in the Parliament of Georgia (კანონპროექტები), newest first - laws being drafted that may soon change the legislation. query matches bill/package names; the LAST word is reduced to its stem automatically ('საგადასახადო კოდექსი' is searched as 'საგადასახადო კოდექს', because amendments are titled '...კოდექსში ცვლილების...'); exact_query=true disables this; the result shows query_original / query_used. bill_type_id: 1=law draft, 11=ORGANIC law (codes that are organic laws, e.g. Labour Code and Election Code, are amended by type 11 - search both 1 and 11), 12=constitutional law, 2=parliament resolution (bill types: parliament_bill_types). Filters: registered_from / registered_to (DD/MM/YYYY, DD-MM-YYYY or YYYY-MM-DD, inclusive), initiator (substring, e.g. 'მთავრობა'), registration_number (EXACT, e.g. '388/2-XIმპ-1'), pending_only=true (bills whose last stage is not final; client-side over the newest 600 matches - see total / total_at_least / has_more; old never-decided bills also count as pending, check registration_date). With any filter or pending_only only bills whose OWN name matches are listed (the site ignores filters together with its text field; scan_related=true is then refused). name_match=false means the hit came from another bill of the same package. Each bill shows current_stage (I/II/III hearing, კანონი = adopted), finished, review_procedure (expedited procedure request) and bill_note. With query + bill_type_id: own-name matches server-side (fast); related bills need a slow scan (scan_related: default only when the page runs past the name matches; true = always, exact total; false = never). Totals: total is exact or null; total_at_least is always a lower bound; has_more says whether further pages exist. limit 1..50, page >= 1 (otherwise an error).""")
def parliament_search_bills(query: str = "", bill_type_id: int | None = None, page: int = 1,
                            limit: int = 20, scan_related: bool | None = None,
                            exact_query: bool = False, registered_from: str = "",
                            registered_to: str = "", initiator: str = "",
                            registration_number: str = "", pending_only: bool = False) -> dict:
    return parliament.search_bills(query, bill_type_id=bill_type_id, page=page, limit=limit,
                                   scan_related=scan_related, exact_query=exact_query,
                                   registered_from=registered_from, registered_to=registered_to,
                                   initiator=initiator, registration_number=registration_number,
                                   pending_only=pending_only)


@app.tool(description="""Full legislative history of one bill (id from parliament_search_bills; unknown id -> error 'Bill N not found'): every stage (initiated version, I/II/III hearing, resolutions, adopted law) with dates, session/bureau numbers, vote counts for/against (abstentions are not published), resolution, committees, and downloadable files (draft text, explanatory note, current wording of the articles being amended, committee conclusions) - read them with pdf_get_text; older adopted-law files are scans without a text layer. Also review_procedure (expedited procedure), bill_note, package_id (siblings: parliament_package_bills). File `listed_size` is the size the site lists before stamping; PDFs download ~10% larger. with_files=false skips the file/committee requests (faster).""")
def parliament_get_bill(bill_id: int, with_files: bool = True) -> dict:
    return parliament.get_bill(bill_id, with_files=with_files)


@app.tool(description="All bills of one legislative package (package_id from parliament_search_bills / parliament_get_bill): the main law plus the accompanying amendment bills, each with type, stage and finished flag - the usual way to see what ELSE changes together with a law.")
def parliament_package_bills(package_id: int) -> dict:
    return parliament.get_package_bills(package_id)


@app.tool(description="All parliamentary bill types with their ids (51: law draft 1, resolution 2, organic law 11, constitutional law 12, code 17, committee conclusion, report ...) for the bill_type_id filter of parliament_search_bills.")
def parliament_bill_types() -> dict:
    return parliament.bill_types()


# ── Cross-source research ────────────────────────────────────

@app.tool(description="""Anti-hallucination check: does the quoted text really appear in the cited source? Run it on EVERY quote before it goes into an answer. source='matsne' (+ law or doc_id; optional article, part, as_of_date), 'ecd' (+ decision_document_id AND instance_id), 'supreme' (+ case_id, palata 0/1/2), 'constitutional' (+ legal_id), 'echr' (+ itemid like '001-57574'), 'pdf' (+ url; the page is returned). Required ids are checked before any request. Pass article (and part) for matsne so the quote is compared with that article only. Matching ignores case, quote marks („ “ " « »), dashes, spacing and trailing punctuation, and works on whole words. VERDICTS: 'exact' = the quote is verbatim. 'close' = same passage, small wording differences and NO critical token changed - cite matched_text (the source's own wording), not your quote. 'mismatch' = the quote matches a passage but MISSTATES it: a number, date, article/part reference, negation (არ, ვერ, not...), modal/obligation word (უნდა, შეუძლია, ვალდებულია, უფლება, may, must...), time unit (დღე vs თვე) or month differs. DO NOT USE a mismatching quote; `differences` (word-level diff) and `critical_differences` show exactly what changed (e.g. quote '44' vs source '14'); quote matched_text instead. 'partial' = related passage, quote not accurate - do not cite. 'not_found' = nothing matches - do not attribute the quote to this source. Other results: 'source_unavailable' (error says why: missing id, source down), 'invalid_quote' (under 10 characters). `advice` says what to do. For several quotes against one source use verify_citations.""")
def verify_citation(quote: str, source: str, law: str = "", doc_id: int = 0,
                    article: str = "", part: int | str | None = None, as_of_date: str = "",
                    decision_document_id: int = 0, instance_id: int = 0,
                    case_id: int = 0, palata: int = 1, legal_id: int = 0,
                    itemid: str = "", url: str = "") -> dict:
    return research.verify_citation(
        quote, source, law=law, doc_id=doc_id, article=article, part=part,
        as_of_date=as_of_date, decision_document_id=decision_document_id,
        instance_id=instance_id, case_id=case_id, palata=palata,
        legal_id=legal_id, itemid=itemid, url=url,
    )


@app.tool(description="""Verify up to 20 quotes against ONE source with a single fetch (same source/id arguments and verdicts as verify_citation: exact / close / mismatch / partial / not_found; 'mismatch' = a number, negation, modal word, unit or reference differs - do not use the quote, see critical_differences). Returns results in the order of `quotes` (each with the quote, verdict, similarity, matched_text, differences, critical_differences, advice), `summary` (verdict counts) and `all_exact`. Use it to check a whole memo's quotes from one article or decision.""")
def verify_citations(quotes: list[str], source: str, law: str = "", doc_id: int = 0,
                     article: str = "", part: int | str | None = None, as_of_date: str = "",
                     decision_document_id: int = 0, instance_id: int = 0,
                     case_id: int = 0, palata: int = 1, legal_id: int = 0,
                     itemid: str = "", url: str = "") -> dict:
    return research.verify_citations(
        quotes, source, law=law, doc_id=doc_id, article=article, part=part,
        as_of_date=as_of_date, decision_document_id=decision_document_id,
        instance_id=instance_id, case_id=case_id, palata=palata,
        legal_id=legal_id, itemid=itemid, url=url,
    )


@app.tool(description="""One-call research of a law article: its text (optionally as_of_date) plus the court practice citing it - Constitutional Court (authority 6), Supreme Court (4, chamber chosen by the law) and common courts (ecd, 2-3) - strongest first. Search uses the Georgian citation form: core codes 'სამოქალაქო კოდექსის 361-ე მუხლ'; other laws '„<title>“ საქართველოს [ორგანული ]კანონის <N>-ე მუხლ' (precision 'low': matched on the title only). Constitutional Court and ecd hits are VERIFIED: the top max_results hits are fetched and kept only if the article is cited next to the law name (verified_mentions / checked / unverified_dropped / unverified_ids; each kept item has `mention`; verify_hits=false skips this and is faster). Totals: Constitutional `total_is_page_cap` = one result page, not a count; Supreme `total_approximate` (two ANDed substrings, no abbreviations); ecd total is a lower bound and only covers 2018-01..2020-04. A source that failed (rate limit HTTP 429 after two back-offs, outage, block) is NEVER dropped silently: see `missing_sources` and `partial: true` and tell the user the picture is incomplete. ECHR is not searched here (use echr_search); Grand Chamber norm interpretations: supreme_grand_chamber. Takes 20-40 s. Read the decisions before relying on them.""")
def research_article(article: str, law: str = "", doc_id: int = 0, as_of_date: str = "",
                     max_results: int = 5, verify_hits: bool = True) -> dict:
    return research.research_article(article, law=law, doc_id=doc_id, as_of_date=as_of_date,
                                     max_results=max_results, verify_hits=verify_hits)


# ── Procedural deadlines (deadlines.py) ──────────────────────

@app.tool(description="""List the 30 procedural-deadline types with the law article each period is read from: civil appeal, cassation, private complaint, default-judgment objection; application to annul a judgment / reopen proceedings (CPC 426: general one-month term, ECtHR judgment, UN committee decision); administrative-court appeal, cassation, private complaint and lawsuits; GAC administrative complaints; criminal appeal, cassation, restoration motion; labour disputes; civil limitation periods incl. tort (Civil Code 1008); setting aside an arbitral award (Law on Arbitration 42); tax disputes (Tax Code 299, 305). No periods are stored - they are read live from matsne. `special_regime_warning: true` marks administrative-court procedures whose general term can be displaced by a SHORTER special APC chapter (e.g. 5-day private complaint, art. 21^107). Not covered (use deadline_calculate_custom and cite the norm): statement of defence (court-set), the CPC 259^1 appearance window, enforcement-proceedings terms, Constitutional Court claim terms, terms counted in hours.""")
def deadline_list_procedures() -> list[dict]:
    return deadline_calc.list_procedures()


@app.tool(description="""Live text of the norm that sets a procedural deadline: the period with its quoted sentence, start-rule norms and the counting rules (start day, months, non-working days), each verified against the live wording. Use it before stating any deadline. as_of_date = date of the triggering event (version then in force), YYYY-MM-DD, DD/MM/YYYY, DD.MM.YYYY or DD-MM-YYYY (day first; an unparseable or impossible date is an error, never ignored). Administrative-court (admin_*) results carry special_regime_warning - read it. Errors are {error, warning}; relay the warning.""")
def deadline_get_rule(procedure: str, as_of_date: str = "") -> dict:
    return deadline_calc.get_deadline_rule(procedure, as_of_date)


@app.tool(description="""Compute the last day of a procedural term from the live norm and live counting/holiday rules. start_date (YYYY-MM-DD, DD/MM/YYYY, DD.MM.YYYY or DD-MM-YYYY, day first) is the triggering event (delivery/announcement of the reasoned decision, acquaintance with the act). status: computed | conservative | not_computed (ambiguous or changed norm - no date guessed). Holidays: the Labour Code version in force on the start date, re-read at the computed end date (the end-date version wins if it differs; see holidays_basis and interpretation_notes); as_of_date pins the law version (and its holiday list) instead. extra_holidays: ad-hoc non-working days declared by government, same date formats; EVERY item must parse - a bad item is an error (nothing is dropped). Criminal-procedure results whose last day is a non-working day carry an interpretation note (CrPC 86 does not shift the deadline - check court intake). admin_* results carry special_regime_warning (shorter special APC terms). ALWAYS relay the warning, the quoted sentence and the URL; the start date and special rules must be verified by a lawyer.""")
def deadline_calculate(procedure: str, start_date: str, as_of_date: str = "",
                       extra_holidays: list[str] | None = None) -> dict:
    return deadline_calc.calculate_deadline(procedure, start_date, as_of_date, extra_holidays)


@app.tool(description="""Compute a period the agent found in another norm (e.g. a special 5-day term) using the live counting rules of a regime: civil_procedure, administrative_procedure, criminal_procedure, general_administrative, civil_code, tax_code (days only), arbitration_law (days only). unit: days, weeks, months, years, working_days; value: a whole number >= 1 with per-unit maximums (days 36500, weeks 5200, months 1200, years 100, working_days 10000 - larger is an error). Cite law + article (+ part, superscripts as "2^1"): the norm is fetched and a mismatch with the stated period is flagged. start_date/as_of_date: day-first formats; an invalid as_of_date is an error. extra_holidays: every item must parse. Relay the warning.""")
def deadline_calculate_custom(start_date: str, value: int, unit: str = "days",
                              regime: str = "civil_procedure", law: str = "", article: str = "",
                              part: int | str | None = None, as_of_date: str = "",
                              extra_holidays: list[str] | None = None) -> dict:
    return deadline_calc.calculate_custom(start_date, value, unit=unit, regime=regime, law=law,
                                          article=article, part=part, as_of_date=as_of_date,
                                          extra_holidays=extra_holidays)


@app.tool(description="""Public holidays (non-working days) of a year (1900-2099), parsed live from the Labour Code holiday article + Orthodox Easter dates, with the source article. Which law: as_of_date = that version; otherwise a past year uses the version in force DURING that year (read at 1 January and 31 December - if the list changed during the year the result says so: `changed_during_year` with both lists and the change date, `dates` = days that are holidays in both, `uncertain_dates` = the rest); the current or a future year uses the current version. A matsne version date is the amending act's ADOPTION date, not its entry into force. If no version exists for the year the result is an error (today's law is not applied to the past). Government-decreed extra holidays are not included. Relay the warning.""")
def deadline_holidays(year: int, as_of_date: str = "") -> dict:
    return deadline_calc.holidays(year, as_of_date)


# ── Court state fee (state_fee.py) ───────────────────────────

@app.tool(description="""List court state-fee (სახელმწიფო ბაჟი) types - property/non-property claim, appeal, cassation, private complaint, claim security, reopening, uncontested proceedings, bill of exchange, arbitration and mediation applications - with the Civil Procedure Code art. 39 sub-point each amount is read from. No amounts are stored - they are read live from matsne. Administrative-court claims use the same types (CPC 38(ე)): a claim to annul an administrative act or to compel issuing one is a NON-property claim -> `claim_non_property` (fixed amount); use `claim_property` (percentage) only for a monetary claim.""")
def fee_list_types() -> list[dict]:
    return fee_calc.list_fee_types()


@app.tool(description="""Live text of the norm that sets a court state fee: the quoted CPC art. 39(1) sub-point, extracted percentage + minimum or fixed amount, the per-instance ceilings for individuals / legal entities (art. 39(3)), the magistrate rule (art. 39(2)) and, for court_mediation_claim, the additional fee payable if mediation fails. as_of_date = filing date (day-first formats; invalid -> error).""")
def fee_get_rule(fee_type: str, as_of_date: str = "") -> dict:
    return fee_calc.get_fee_rule(fee_type, as_of_date)


@app.tool(description="""Compute a court state fee in GEL from the live norm. claim_value (GEL, a finite number >= 0; NaN/inf/non-numeric is an error) is required for percentage types (property claim/appeal/cassation, court-mediation claim) - determine it per CPC art. 40-41. party_type 'individual' | 'legal_entity' selects the art. 39(3) ceiling (status needs_input with both amounts if it matters and is missing). magistrate=true halves the fee (art. 39(2)). settlement: 'at_main_hearing' (halved) | 'before_main_hearing' (waived) for withdrawal, admission or settlement (art. 49). court_mediation_claim also returns additional_fee_if_mediation_fails (the extra fee due if mediation ends without settlement; ceilings/halving not applied to it). administrative=true only appends APC art. 9 (exemptions, halving on termination) to related_norms - NOTHING from APC 9 is applied to the amount. status: computed | conservative | needs_input | not_computed. Exemptions (CPC 46-48, APC 9, special laws) are NOT applied automatically - check related_norms. ALWAYS relay the warning, the quoted sub-point and the URL.""")
def fee_calculate(fee_type: str, claim_value: float | None = None, party_type: str = "",
                  magistrate: bool = False, filing_date: str = "", settlement: str = "",
                  administrative: bool = False) -> dict:
    return fee_calc.calculate_fee(fee_type, claim_value, party_type, magistrate, filing_date,
                                  settlement, administrative)


# ── Public registries (registries_api.py) ────────────────────
# Anonymous endpoints only; CAPTCHA-protected pages (company extract, debtors registry,
# taxpayer / VAT check) are not wrapped. Every result carries a personal-data warning.

_REG = (" Reference data only: relay the personal-data `warning`; an official extract prevails, and an "
        "empty result is not proof that nothing is registered. Person hits carry match='id_confirmed' "
        "(found by / showing the same ID code or personal number) or match='name_only' (namesake risk — "
        "never attribute a name_only hit to a person without confirming the personal number).")


@app.tool(description="Company registry (NAPR entrepreneurs & non-commercial legal entities): find a legal entity or individual entrepreneur by identification code, name (substring, >= 4 characters), legal_form (individual_entrepreneur, general_partnership, cooperative, llc, jsc, limited_partnership, non_commercial, public_law_entity, foreign_company_branch, foreign_non_commercial_branch, free_industrial_zone_branch) and/or registered e-mail (must contain @). Filters are ANDed. Returns id code, name, legal form, status (active / liquidated / code cancelled), total, last_page, and `registry_id` (pass it to registry_company_detail for the public entity card, application history and document links); exact-name matches come first on each page. Large results: the site serves only the first 14 pages (210 rows) — deeper pages return an error asking you to narrow the search. No director/partner table or paid extract is published anonymously on this site — use companyinfo_company for role history or order an official extract; registry_company_detail has the anonymous detail page (applications + document links; applicant personal data excluded)." + _REG)
def registry_company_search(id_code: str = "", name: str = "", page: int = 1, legal_form: str = "",
                            email: str = "") -> dict:
    return company_registry.search_companies(id_code=id_code, name=name, page=page,
                                             legal_form=legal_form, email=email)


@app.tool(description="Company registry: entities in which someone is registered as founder or partner — by the participant's identification code (9-digit company code or 11-digit personal number; match id_confirmed), an organisation's name (org_name, substring), or a PERSON's first_name + last_name (both required, exact whole names, no prefixes; match name_only — namesakes are common). citizenship (Georgian country name, e.g. 'საქართველო') narrows a name search. Duplicate site rows are removed. An empty result is not proof of no participation; confirm a person by personal number in the entity's extract." + _REG)
def registry_company_participations(org_name: str = "", id_code: str = "", page: int = 1,
                                    first_name: str = "", last_name: str = "",
                                    citizenship: str = "") -> dict:
    return company_registry.find_participations(org_name=org_name, id_code=id_code, page=page,
                                                first_name=first_name, last_name=last_name,
                                                citizenship=citizenship)


@app.tool(description="Company registry applications filed in a period (dates inclusive, YYYY-MM-DD; default the last 7 days including today) or one by registration number (e.g. B26439530, any case). app_type (or its numeric id): new_registration, change_of_data, conformity_with_new_law, reorganization, deregistration, state_forced_deregistration (deregistration by the registry under Law on Entrepreneurs art. 254), dissolution, dissolution_reversed, insolvency_start, insolvency_end, share_pledge, share_pledge_change, share_pledge_end, redomiciliation_start, redomiciliation_from_georgia, redomiciliation_to_georgia, defect_established, registration_decision_annulled, technical_correction, identification_details_change, extract, e_address_activation, email_phone_registration, contact_address_registration, special_plaintiff_status(_end), public_info_classification, information, document_copies, redomiciliation, defect_wrongly_registered, and the OLD-LAW types liquidation_start, liquidation_end, forced_liquidation_start, reorganization_start, reorganization_end — these have had NO filings since 2022-01-01, so to monitor companies that are ending use dissolution, deregistration, state_forced_deregistration and insolvency_start. The subject company is only on a CAPTCHA page; parties list the applicant/representative." + _REG)
def registry_company_applications(date_from: str = "", date_to: str = "", app_type: str = "",
                                  reg_number: str = "", page: int = 1) -> dict:
    return company_registry.search_applications(date_from, date_to, app_type, reg_number, page)


@app.tool(description="Company registry applications by APPLICANT ('განმცხადებლით ძებნა'): every filing a company or a person made (as applicant or representative), newest first — by id_code (9-digit company code / 11-digit personal number; match id_confirmed) or by a person's exact first_name + last_name (both required, first name in first_name; match name_only). Organisation NAMES do not work on the site: find the company's code with registry_company_search, then search by id_code. Items: reg_number, registered, app_id, service, status, parties." + _REG)
def registry_company_applicants(id_code: str = "", first_name: str = "", last_name: str = "",
                                page: int = 1) -> dict:
    return company_registry.search_applicants(id_code=id_code, first_name=first_name,
                                              last_name=last_name, page=page)


@app.tool(description="Company registry (NAPR / enreg.reestri.gov.ge) ENTITY DETAIL page: the public company card plus its applications and document links — by registry_id (the `registry_id` field of a registry_company_search item; fastest) or by id_code (9-digit legal-entity code or 11-digit personal number; resolved through search first). Returns the published company card (name, legal form, registration number and date, status, single-person-enterprise info, charter/law-compliance flags, optional other fields), `applications` [{app_id, reg_number, service, status, date, link}] and `documents` [{url, label, category, date}] (enreg/GetBlob links — no download helper; read a scanned document with pdf_get_text only if it is a PDF). Applicant personal data and show_app contents are deliberately NOT returned; every output string is scrubbed of 11-digit personal numbers. An empty result or found=false is not proof that nothing is registered. If the site re-enables its CAPTCHA, captcha_required=true is reported and never worked around. Large results: applications_limit/documents_limit 1..500. Reference data only — relay the personal-data warning; an official extract prevails.")
def registry_company_detail(registry_id: str = "", id_code: str = "", applications_limit: int = 50,
                            documents_limit: int = 100) -> dict:
    if str(registry_id or "").strip():
        return company_registry.company_detail(registry_id, applications_limit=applications_limit,
                                               documents_limit=documents_limit)
    if str(id_code or "").strip():
        return company_registry.company_detail_by_id_code(id_code, applications_limit=applications_limit,
                                                          documents_limit=documents_limit)
    return {"error": "give registry_id (from registry_company_search) or id_code (9-digit company code)",
            "error_code": "bad_input"}


@app.tool(description="Real-estate registry parcel card by cadastral code (e.g. 01.18.04.009.016; a unit code with more segments is resolved to its parcel): area, parcel type, address, ownership type, registered owners and every registry document (extracts, cadastral plans) with a direct PDF link — read the newest extract with pdf_get_text for rights and encumbrances. The extract can predate later seizures or transfers: check registry_liens and registry_property_applications for filings after its date. found=false explains why (only 5-segment parcel codes have a card)." + _REG)
def registry_property_parcel(cadastral_code: str) -> dict:
    return property_registry.parcel(cadastral_code)


@app.tool(description="Real-estate registry application book: transactions filed (sale, mortgage, lease, seizure...) with status and dates — by cadastral code, application number (12 digits exact; 6 digits = that sequence number in every year), applicant identification code, applicant NAME (person) or address (substring). Dates inclusive (YYYY-MM-DD), each bound optional. ID-code searches: default last 90 days, max 92 days per call. person-name and address searches: default last 3 days, max 7 days. The registry cuts requests at 60 s: organisation names in `person` time out — search organisations by id_code. Unknown cadastral codes return found=false. Name hits are match name_only." + _REG)
def registry_property_applications(cadastral_code: str = "", reg_number: str = "", id_code: str = "",
                                   date_from: str = "", date_to: str = "", page: int = 1,
                                   person: str = "", address: str = "") -> dict:
    return property_registry.applications(cadastral_code, reg_number, id_code, date_from, date_to, page,
                                          person=person, address=address)


@app.tool(description="Seizure / prohibition / tax-lien registry (NAPR): CURRENT liens on a person or entity (identification code → match id_confirmed, or NAME → match name_only: words in any order, each must start a word of the holder's name; holder_registry_id distinguishes different people with the same name, `namesakes` flags them) or on a property (cadastral code — a PREFIX match: exact_object=false rows are liens on units/other parcels under that code). lien_type: seizure | prohibition | registration_prohibition | tax_lien. object_type: whole_property, movable, real_estate, unspecified, intangible, incomplete_whole_property, registration_prohibition, legal_entity. Returns kind, object, basis (court ruling, enforcement or tax order with number and date), registration number, status. Annulled liens are not published." + _REG)
def registry_liens(id_code: str = "", cadastral_code: str = "", page: int = 1, name: str = "",
                   lien_type: str = "", object_type: str = "") -> dict:
    return lien_registry.search(id_code=id_code, cadastral_code=cadastral_code, page=page, name=name,
                                lien_type=lien_type, object_type=object_type)


@app.tool(description="Lien-registry application book (who applied to register, change or lift a seizure, prohibition or tax lien, and when): by applicant (`person` = 9/11-digit ID code → match id_confirmed, or a name → match name_only; names are matched as a phrase, both word orders are tried), 12-digit reg_number and/or an inclusive date range (dates alone allowed). lien_type as in registry_liens. Details are CAPTCHA-protected." + _REG)
def registry_lien_applications(person: str = "", reg_number: str = "", date_from: str = "",
                               date_to: str = "", lien_type: str = "", page: int = 1) -> dict:
    return lien_registry.applications(person=person, reg_number=reg_number, date_from=date_from,
                                      date_to=date_to, lien_type=lien_type, page=page)


@app.tool(description="Movable-property / intangible-asset pledge and leasing registry (NAPR). The site searches the OWNER / DEBTOR side only: id_code = owner/debtor identification code (foreign persons: their ID with `country` = the site's country id, Georgia 995) and/or item_serial = the item's serial number / VIN (exact, case-sensitive). There is NO creditor/pledgee search: a bank or lessor will show few or no records, and 0 is NOT proof that a person's assets or an item are unencumbered. Returns kind, reg number, date, status, parties with roles (owner, debtor, creditor, lessor, lessee) and searched_roles; pages of 50." + _REG)
def registry_movable_pledges(id_code: str = "", page: int = 1, item_serial: str = "",
                             country: str = "995") -> dict:
    return pledge_registry.search(id_code, page, item_serial=item_serial, country=country)


@app.tool(description="Feed of filings in the movable pledge / leasing registry for an inclusive period (default last 7 days): new pledges and leasing, changes, terminations. kind: all | pledge | leasing. 5 rows per page. Use registry_movable_pledge_get(app_id) for registered rights." + _REG)
def registry_movable_pledge_feed(date_from: str = "", date_to: str = "", kind: str = "all",
                                 page: int = 1) -> dict:
    return pledge_registry.new_registrations(date_from, date_to, kind, page)


@app.tool(description="One movable pledge/leasing record by app_id (from registry_movable_pledges): registration date and term, creditor, owner, pledged items, documents and scan links. A non-existent app_id returns an error. item_text_truncated_by_site=true means the site shortened the item description (the full text is not available anonymously — read the scans)." + _REG)
def registry_movable_pledge_get(app_id: int, max_chars: int = 6000) -> dict:
    return pledge_registry.get_pledge(app_id, max_chars)


@app.tool(description="Georgian Bar Association unified members list: is a person a registered lawyer? Search by name (any order, partial; match name_only) or list number (match id_confirmed) → list number and specializations. data_source='fallback_snapshot' means the live list could not be located and a stored snapshot was used (possibly stale). Suspension/disbarment is not shown — check bar_ethics_search.")
def registry_lawyer_search(query: str, limit: int = 20) -> dict:
    return lawyer_registry.search(query, limit)


@app.tool(description="Notary bureaus directory (my.gov.ge): every notary of a region — თბილისი (default), აჭარა, რაიონები, or '' for all three — optionally one city district (exact name; an ambiguous fragment such as 'ჩუღურეთი' returns the candidates) and a name filter (all words, any order). Paged locally, 20 per page, with total. Fields: name, region, district, mobile number, e-mail (the directory no longer publishes office addresses).")
def registry_notary_search(region: str = "თბილისი", district: str = "", name: str = "", page: int = 1) -> dict:
    return notaries.search(region, district, name, page)


@app.tool(description="Public procurement supplier lists (procurement.gov.ge), newest first: list_type black (banned from tenders), white (reliable), warned. One page (5 entries) → title, identification code, date, entry URL, total_pages. A page past the end is an error.")
def registry_procurement_list(list_type: str = "black", page: int = 1) -> dict:
    return procurement_lists.list_entries(list_type, page)


@app.tool(description="Search a procurement supplier list (black / white / warned) for an identification code or company name. A query of 3+ characters uses the site's own server-side search over titles AND entry texts (search_mode='server'; an empty answer is a real 'not listed'); shorter queries, or a failed / ignored server search, scan every page (search_mode='scan', cached 1 h). complete=true means the whole list / result was checked. Hits carry matched_in (title|text: a 'text' hit only mentions the query in its body, e.g. as the procuring body's code) and match (id_confirmed only when the query is the entry's own 9/11-digit code). max_pages > 0 limits either mode.")
def registry_procurement_search(query: str, list_type: str = "black", max_pages: int = 0) -> dict:
    return procurement_lists.search(query, list_type, max_pages)


@app.tool(description="Text of one procurement list entry (URL from registry_procurement_list/search): procuring entity, tender number, CPV, supplier, legal basis.")
def registry_procurement_get(url: str) -> dict:
    return procurement_lists.get_entry(url)


@app.tool(description="Georgian Bar Association register of law BUREAUS (~430 law firms / law offices): name (all words, any order), published office address, phone, website. A bureau listing is not lawyer status and suspension is not shown — use registry_lawyer_search / bar_ethics_search for individual lawyers. list_all=true lists the register." + _REG)
def registry_law_bureau_search(query: str = "", limit: int = 20, list_all: bool = False) -> dict:
    return law_bureaus.search(query, limit, list_all)


@app.tool(description="Mediators list of the Georgian Mediators Association (mediators.ge, ~330; not a state register): search by name (all words, any order; match name_only), paged locally → name, role, profile_url. Use registry_mediator_get(profile_url) for the list number, mediator type ('სასამართლო მედიატორი' = court mediator) and working languages." + _REG)
def registry_mediator_search(name: str = "", page: int = 1, limit: int = 12) -> dict:
    return mediators.search(name, page, limit)


@app.tool(description="One mediator's profile (profile_url from registry_mediator_search): name, list number, mediator type (court mediator or not), working languages, short bio. Contacts are not returned." + _REG)
def registry_mediator_get(profile_url: str) -> dict:
    return mediators.get(profile_url)


@app.tool(description="National Bureau of Enforcement public registers: kind='insolvency_practitioners' (გადახდისუუნარობის პრაქტიკოსები, ~16: authorization number/date/type, registration number, professional e-mail) or kind='private_enforcers' (კერძო აღმასრულებლები, ~21: licence number/date, registration number/date, office address). Optional name filter (match name_only). 'status' is the Bureau's raw flag — verify current standing with the Bureau." + _REG)
def registry_enforcement_professionals(kind: str = "insolvency_practitioners", name: str = "",
                                       limit: int = 100) -> dict:
    if kind == "private_enforcers":
        return nbe_registers.private_enforcers(name, limit)
    if kind != "insolvency_practitioners":
        return {"error": "kind must be 'insolvency_practitioners' or 'private_enforcers'"}
    return nbe_registers.search(name, limit)


@app.tool(description="SARAS (audit supervision service) registers: kind='firms' — audit firms by 9-digit id_code and/or name (authority statutory/non-statutory, quality monitoring done, restriction; detail_id for registry_audit_firm); kind='auditors' — statutory auditors by last name (Georgian; workplace, authority, restriction; detail_id for registry_auditor_get; match name_only). Server-side filters: city_id (ids from saras_cities), statutory / non_statutory, monitored (quality monitoring done), under_review (study in progress); auditors only: working_place (audit firm name, partial), individual (works individually); firms only: pie_authority (authorised to audit public-interest entities, სდპ). 10 per page with total and last_page." + _REG)
def registry_auditor_search(kind: str = "firms", id_code: str = "", name: str = "", page: int = 1,
                            city_id: int = 0, statutory: bool = False, non_statutory: bool = False,
                            monitored: bool = False, under_review: bool = False, working_place: str = "",
                            individual: bool = False, pie_authority: bool = False) -> dict:
    kind = (kind or "firms").strip().lower()
    common = {k: v for k, v in {"city_id": city_id or None, "statutory": statutory, "non_statutory": non_statutory,
                                "monitored": monitored, "under_review": under_review}.items() if v}
    if kind == "auditors":
        if pie_authority:
            return auditors._err("pie_authority applies to kind='firms' only")
        extra = {k: v for k, v in {"working_place": working_place, "individual": individual}.items() if v}
        return auditors.auditors(name, page, **common, **extra)
    if kind != "firms":
        return auditors._err("kind must be 'firms' or 'auditors'")
    if working_place or individual:
        return auditors._err("working_place / individual apply to kind='auditors' only")
    extra = {"pie_authority": True} if pie_authority else {}
    return auditors.firms(id_code, name, page, **common, **extra)


@app.tool(description="City ids for the SARAS city_id filter of registry_auditor_search (read from the live form, cached 1 h)." + _REG)
def saras_cities() -> dict:
    return auditors.cities()


@app.tool(description="One audit firm's SARAS profile (detail_id from registry_auditor_search). Default sections 'info,sanctions': registration data, office contacts and the SANCTIONS list (date, sanction, decision file = scanned PDF, appeal). Optional sections (comma list or 'all', one request each): employed_auditors (auditors, management role, engagement partner), owners (share %, votes), insurance (professional-liability insurer, period, sum insured), incomes (audit income, 3 years), employees (headcount, 3 years), quality (quality-monitoring results + up to 5 result details: authority granted, restrictive recommendation, liability, note, engagement partners)." + _REG)
def registry_audit_firm(detail_id: int, sections: str = "") -> dict:
    return auditors.firm(detail_id, sections or None)


@app.tool(description="One statutory auditor's SARAS profile (detail_id from registry_auditor_search kind='auditors'). Default sections 'personal,workplace,connection,sanctions': registration date/number, name, CITY only (street addresses withheld), audit firm(s), management/ownership links to firms (firm_detail_id for registry_audit_firm), sanctions (date, sanction, scanned decision file, appeal). Optional: registration (registered abroad), prof_organisation, quality; 'all' = every section. match name_only." + _REG)
def registry_auditor_get(detail_id: int, sections: str = "") -> dict:
    return auditors.auditor(detail_id, sections or None)


@app.tool(description="SARAS acts served BY PUBLICATION on auditors / audit firms ('საჯარო გამოქვეყნებები': fine, warning, letter, order). Filters: name (partial; person 'გვარი სახელი' or firm), reg_no (SUBSTRING of the SARAS registration number, e.g. 301977), kind fine|warning|letter|order. Each item: published_on and served_on — deemed served on the 10th calendar day after publication (Law on Accounting, Reporting and Auditing art. 22¹(4); deadlines run from service, the act's own appeal clause prevails). NOT an archive (only the ~20 current notices): absence does not mean no sanction — also check registry_audit_firm / registry_auditor_get sanctions. Files are scanned PDFs (no text). match name_only." + _REG)
def saras_public_notices(name: str = "", reg_no: str = "", kind: str = "", page: int = 1) -> dict:
    return saras_registers.public_notices(name, reg_no, kind, page)


@app.tool(description="One SARAS published notice (detail_id from saras_public_notices): addressee, SARAS reg no, published_on, served_on, document type and file links (/ka/Message/Download/…, scanned PDFs). An HTTP 500 means the notice was removed (the list is not an archive)." + _REG)
def saras_public_notice_get(detail_id: int) -> dict:
    return saras_registers.public_notice(detail_id)


@app.tool(description="SARAS register of certified accountants (members of professional organisations, ~980): partial server-side filters first_name, last_name, workplace (employer), certificate_number → certificate no, name, workplace, detail_id (for registry_certified_accountant_get). 10 per page; the site shows no total (last_page from the pager). match name_only." + _REG)
def registry_certified_accountants(first_name: str = "", last_name: str = "", workplace: str = "",
                                   certificate_number: str = "", page: int = 1) -> dict:
    return saras_registers.certified_accountants(first_name, last_name, workplace, certificate_number, page)


@app.tool(description="One certified accountant (detail_id from registry_certified_accountants): professional organisation, membership date, certificate issuer / number / date, workplaces (employer ID code, name, address, website, main/secondary; phones withheld), continuing-education history." + _REG)
def registry_certified_accountant_get(detail_id: int) -> dict:
    return saras_registers.certified_accountant(detail_id)


@app.tool(description="SARAS AML/CFT state registers: kind='accountants' — accountants providing professional services (SARAS-APPS-…, ~250; filters last_name, first_name, reg_number; contact details are not returned); kind='firms' — accounting firms (SARAS-AF-…, ~420; filters reg_number, id_code = 9-digit company code, name; detail_id for registry_aml_firm_get). 10 per page with the site's total." + _REG)
def registry_aml_accountants(kind: str = "accountants", last_name: str = "", first_name: str = "",
                             reg_number: str = "", id_code: str = "", name: str = "", page: int = 1) -> dict:
    kind = (kind or "accountants").strip().lower()
    if kind == "firms":
        if last_name or first_name:
            return saras_registers._err("kind='firms' takes reg_number / id_code / name")
        return saras_registers.aml_firms(reg_number, id_code, name, page)
    if kind != "accountants":
        return saras_registers._err("kind must be 'accountants' or 'firms'")
    if id_code or name:
        return saras_registers._err("kind='accountants' takes last_name / first_name / reg_number")
    return saras_registers.aml_accountants(last_name, first_name, reg_number, page)


@app.tool(description="One AML/CFT-registered accounting firm (detail_id from registry_aml_accountants kind='firms'): ID code, legal form, name, legal address, website, managers / representatives and partners > 25% with share and the personal number / ID code as the register publishes it (id_number_as_published — use only to confirm identity for a concrete question)." + _REG)
def registry_aml_firm_get(detail_id: int) -> dict:
    return saras_registers.aml_firm(detail_id)


@app.tool(description="SARAS official FAQ (63 Q&A; topics audit, reporting, accountants, aml_cft): local search — every word of query must occur in the question or answer. Returns question, answer, links and a citeable URL. Regulator guidance, NOT binding; check the norms it cites (matsne). Cached 1 h.")
def saras_faq_search(query: str = "", topic: str = "", limit: int = 20) -> dict:
    return saras_guidance.faq(query, topic, limit)


@app.tool(description="SARAS document and list pages. section='' lists the available sections. Sections: legislation, audit_supervision (registration, insurance, quality assurance, ethics/auditing standards by effective date), reporting_supervision, aml_cft, professional_education, euro_legislation, audit_committees, manuals, forms, research, smp_materials, links, isa, ifrs, ifrs_for_smes, esrs, certificate_programmes, examination_process, continuing_education (year=YYYY), annual_reports, strategy, council, management, vacancies, public_info (without group: index of proactive-disclosure file groups — budget, HR, procurement, legal acts …; group=<group_id>: that group's files with dates). Items: group heading, title, url, kind (pdf / doc / xlsx / matsne / file / page / external); table rows also carry `row`. PDFs are readable with pdf_get_text. Standards translations (isa, ifrs, …) are copyrighted: links / short quotes only. Cached 1 h.")
def saras_documents(section: str = "", year: int = 0, group: int = 0) -> dict:
    if not (section or "").strip():
        return saras_guidance.sections()
    return saras_guidance.documents(section, year or None, group or None)


@app.tool(description="SARAS news, newest first (6 per page): title, date, summary, detail_id; query = the site's own news search. has_more / highest_linked_page for paging.")
def saras_news(query: str = "", page: int = 1) -> dict:
    return saras_guidance.news(query, page)


@app.tool(description="One SARAS news item (detail_id from saras_news): title, date, full text, links, image.")
def saras_news_get(detail_id: int) -> dict:
    return saras_guidance.news_item(detail_id)


_RP = (" Source: reportal.ge (SARAS). Report FILES (financial / management statements, audit reports) need a "
       "reportal.ge login and are not available here.")


@app.tool(description="SARAS orders against reporting entities (deficiency notice, warning, fine, double fine, five-fold fine) published on reportal.ge, newest first (~26,000). Filter by id_code (9-digit company code or 11-digit personal number of an individual entrepreneur), name (substring), report_year, sanction (deficiency/warning/fine/double_fine/fivefold_fine) or raw sanction_code; page_size 10/20/50/100. Each row: published and deemed-service date (publication + 10 days), sanction, order_id → reportal_sanction_order. An order may since have been appealed or paid — relay order_note." + _REG + _RP)
def reportal_sanction_orders(id_code: str = "", name: str = "", report_year: int = 0, sanction: str = "",
                             sanction_code: int = 0, page: int = 1, page_size: int = 50) -> dict:
    return reportal.sanction_orders(id_code=id_code, name=name, report_year=report_year or None, sanction=sanction,
                                    sanction_code=sanction_code or None, page=page, page_size=page_size)


@app.tool(description="One SARAS order (PDF) by order_id from reportal_sanction_orders: the text plus parsed fields — order number and date, sanction, fine in GEL, treasury code, report year, enterprise category, legal basis, numbered operative items, deadline clauses, appeal clause (SARAS Council or Tbilisi City Court; an appeal does not suspend the order), signatory. Cite pdf_url." + _RP)
def reportal_sanction_order(order_id: int, max_chars: int = 20000) -> dict:
    return reportal.sanction_order(order_id, max_chars)


@app.tool(description="Register of entities that file with SARAS (reportal.ge): query = name substring or 9/11-digit ID code; year = filed for that reporting year; category (I, II, III, IV, pie, group_I..group_IV) and nace (NACE section 1–21, 1000 = no activity) need year; legal_form (llc, jsc, individual_entrepreneur, non_commercial, foreign_branch, …; see reportal_filters); issuer=true = public securities issuers. Needs query or issuer, or two structured filters. 20 rows/page; total is null while has_more is true. The category shown is the current one. Page 1 of a name query adds autocomplete suggestions. The site has no region / city filter." + _REG + _RP)
def reportal_entity_search(query: str = "", year: int = 0, category: list[str] | None = None,
                           legal_form: list[str] | None = None, nace: list[int] | None = None,
                           issuer: bool = False, page: int = 1) -> dict:
    return reportal.search_entities(query=query, year=year or None, category=category, legal_form=legal_form,
                                    nace=nace, issuer=issuer, page=page)


@app.tool(description="Fast name/ID-code autocomplete of the reportal.ge entity register (≥ 3 characters, at most 10 hits; nbg_supervised flag)." + _REG)
def reportal_entity_suggest(query: str) -> dict:
    return reportal.suggest(query)


@app.tool(description="One entity on reportal.ge by ID code: the reporting years it filed and, for a year (default latest), the AUDIT (key audit partner + SARAS-A number, audit firm + ID code, PIE-audit authority; individual / consolidated — chain to registry_auditor_search) and the GROUP STRUCTURE (parent and subsidiaries with country, share %, date it stopped being a subsidiary). The report files need a login (reports_available=false)." + _REG + _RP)
def reportal_entity(id_code: str, year: int = 0) -> dict:
    return reportal.entity(id_code, year or None)


@app.tool(description="SARAS's registry snapshot of an entity (reportal.ge profile): legal form, registration date, registering body, management bodies, activity, securities issuer code, regulator, liquidation/insolvency and public-law-restriction flags. The upstream is slow: a 20 s timeout gives error_code='timeout' (not 'not found') — then use companyinfo_company. Directors are not returned." + _REG)
def reportal_entity_profile(id_code: str) -> dict:
    return reportal.profile(id_code)


@app.tool(description="Official list of public-interest entities (საზოგადოებრივი დაინტერესების პირი, ~147) on reportal.ge with the legal ground(s) of each (insurer, pension scheme founder, listed, commercial bank, credit union, microfinance, designated by SARAS, investment fund, microbank). Filter by id_code, name, pie_types (keys or 1–9). 10 rows/page." + _REG)
def reportal_pie_list(id_code: str = "", name: str = "", pie_types: list[str] | None = None, page: int = 1) -> dict:
    return reportal.pie_list(id_code=id_code, name=name, pie_types=pie_types, page=page)


@app.tool(description="The public-interest-entity grounds (PieTypeId 1–9, Georgian labels) and the date the PIE list was last updated.")
def reportal_pie_types() -> dict:
    return reportal.pie_types()


@app.tool(description="reportal.ge disclosure statistics for a reporting year (2016+): how many enterprises filed, and published / in-publication reports per category (PIE, I–IV, groups I–IV).")
def reportal_disclosure_stats(year: int) -> dict:
    return reportal.disclosure_stats(year)


@app.tool(description="Live option lists of reportal.ge's search forms (categories, legal forms, NACE sections, years, issuer flag, order report years and sanction types incl. the hidden 600 = five-fold fine, PIE types) plus the wrapper's keys.")
def reportal_filters() -> dict:
    return reportal.filters()


@app.tool(description="CALCULATOR: size category (I–IV) of an enterprise — or of a group on consolidated figures (group=true) — computed from the LIVE Law on Accounting, Reporting and Auditing (matsne 3311504): art. 2(1)(ტ)–(ქ), at least 2 of 3 criteria (total assets GEL, revenue GEL, average employees) at period end; art. 3(11)–(12): the category changes only after 2 consecutive periods outside it unless it rises 2+ categories — give previous_category and the previous period's figures. pie=true for a PIE; legal_form individual_entrepreneur / foreign_branch quotes art. 2(1)(ე). Returns status computed / needs_input / not_computed, the quoted norms and the thresholds read; nothing is hard-coded. Relay the warning.")
def reportal_size_category(total_assets: float, revenue: float, employees: float,
                           previous_total_assets: float | None = None, previous_revenue: float | None = None,
                           previous_employees: float | None = None, previous_category: str = "",
                           group: bool = False, pie: bool = False, legal_form: str = "", as_of_date: str = "") -> dict:
    return reportal.size_category(total_assets, revenue, employees, previous_total_assets, previous_revenue,
                                  previous_employees, previous_category, group, pie, legal_form, as_of_date)


@app.tool(description="SARAS / reportal.ge news, newest first, 9 per page (id, title, summary, date, url → reportal_page).")
def reportal_news(page: int = 1) -> dict:
    return reportal.news(page)


@app.tool(description="Read one reportal.ge news item or static page (URL, /ka/News/<slug>, /ka/page/<slug> or a news slug): title, date, text and its links (PDF / XLSX / legal act / page).")
def reportal_page(url_or_slug: str) -> dict:
    return reportal.news_item(url_or_slug)


@app.tool(description="reportal.ge site search over news and static pages (NOT companies — use reportal_entity_search), 10 per page.")
def reportal_site_search(query: str, page: int = 1) -> dict:
    return reportal.site_search(query, page)


@app.tool(description="Documents and links of reportal.ge's static sections: standards (IFRS, IFRS for SMEs, category-IV and non-commercial standards), about, auditors (registers on saras.gov.ge), contacts, management_report, calculator (size-category guide PDF), filing (rms.reportal.ge filing rules PDF + digital-form XLSX templates), videos (video blog: instructions, FAQ, information videos). No section = list of sections.")
def reportal_documents(section: str = "") -> dict:
    return reportal.documents(section)


# ── MSDA municipal platforms (municipal_api.py) ──

@app.tool(description="Tbilisi City decisions on ADMINISTRATIVE COMPLAINTS against fines/resolutions for offences (decisions.tbilisi.gov.ge, 'MS DECISIONS'), newest published first. types: any of 'construction', 'other', 'administrative' (labels as the site shows them; empty = all). Each row: complaint number (case_no), outcome (result: ACCEPTED / REJECTED / IGNORED / PARTIALLY_*), order number and date, published_on (the site's publication date) and deemed_served_on = published_on + 7 days (construction) or + 30 days (other / administrative), computed ONLY per the rule the site states. Publication counts as service only when personal service failed or was refused; for construction decisions a later posting on the construction site moves the date. Quote `deemed_service_rules` (site text + norm: Spatial Planning Code art. 128(1¹),(1⁴); Code of Administrative Offences art. 268²(3)) and `deemed_service_caveat`; never present the date as certain. Metadata only: the decision text is not public. No case-number or date filter exists: use tbilisi_complaint_decision_lookup for one complaint. page is 1-based, limit 1..50, sort 'published' | 'order_date', order 'desc' | 'asc'. authority_level 1 (administrative body).")
def tbilisi_complaint_decisions(types: list[str] | None = None, page: int = 1, limit: int = 20,
                                sort: str = "published", order: str = "desc") -> dict:
    return tbilisi_decisions.search(types, page, limit, sort, order)


@app.tool(description="Look up ONE published Tbilisi decision on an administrative complaint (decisions.tbilisi.gov.ge's own search): case_no = the complaint number exactly as printed (e.g. '19/01261751764-16') AND code = the complainant's 11-digit personal number, a 9-digit organisation ID code or the personal number of a homeowners' association chair; the site needs both. Use only with the client's own data for a concrete question. found=false is NOT proof that no decision exists (it may have been served in person, not yet published, or removed). Hits are match='id_confirmed'; the code is masked in the output. Returns the same row fields and deemed-service rules as tbilisi_complaint_decisions. The decision document itself is not available here (the site releases it only to the complainant)." + _REG)
def tbilisi_complaint_decision_lookup(case_no: str, code: str) -> dict:
    return tbilisi_decisions.lookup(case_no, code)


@app.tool(description="msda.ge (Municipal Services Development Agency, builds Tbilisi's/municipalities' e-services): one section of its site, newest first. content_type: LEGALACT (charter, internal rules), PUBLICINFO, REPORT, NEWS, PRODUCT (MS Taxi, MS Parking, MS Letters …), SERVICE, VACANCY, PROJECT. Items have text, readable file names and download URLs. Reference source; normative acts are official on matsne.")
def msda_content(content_type: str, page: int = 1, limit: int = 20) -> dict:
    return msda.content(content_type, page=page, limit=limit)


@app.tool(description="Search the whole msda.ge site (all sections) for a word or phrase (Georgian or Latin, 2-100 chars). The site returns every match at once; paged locally.")
def msda_search(term: str, page: int = 1, limit: int = 20) -> dict:
    return msda.search(term, page=page, limit=limit)


@app.tool(description="One msda.ge item by its 24-hex id (from msda_content / msda_search): full text, every attached file with its name and download URL. Unknown id -> error_code not_found.")
def msda_item(item_id: str) -> dict:
    return msda.item(item_id)


@app.tool(description="The MSDA service centres in Tbilisi (name, address, phone, e-mail, coordinates), read live from the msda.ge page's code (no API exists). error_code layout_changed means the page changed - do not guess addresses.")
def msda_service_centres() -> dict:
    return msda.service_centres()


@app.tool(description="Municipality ids (64) used by calendar.ms.gov.ge and the other MSDA platforms (ms_infrastructure_*, ms_idea_*): Tbilisi 41, Kutaisi 110, Rustavi 2748, ... Use them to search by city / municipality.")
def ms_calendar_municipalities() -> dict:
    return ms_calendar.municipalities()


@app.tool(description="Event categories of calendar.ms.gov.ge (culture, sport, tourism, ...).")
def ms_calendar_categories() -> dict:
    return ms_calendar.categories()


@app.tool(description="Events published by municipalities on calendar.ms.gov.ge. municipality_ids is required: a list of ids (ms_calendar_municipalities; Tbilisi 41) or ['all']. date_from/date_to YYYY-MM-DD (Georgia days, inclusive, optional). Items: title, start/end in Georgia time, address + lat/lon, organiser, categories, municipality. Information only; no personal data of the publisher/contact is returned.")
def ms_calendar_events(municipality_ids: list[int | str], date_from: str = "", date_to: str = "",
                       page: int = 1, limit: int = 20) -> dict:
    ids = municipality_ids
    if isinstance(ids, list) and len(ids) == 1 and str(ids[0]).strip().lower() == "all":
        ids = "all"
    return ms_calendar.events(ids, date_from=date_from, date_to=date_to, page=page, limit=limit)


@app.tool(description="Full-text search over published events of every municipality on calendar.ms.gov.ge (2-100 chars). Returns all matches paged locally.")
def ms_calendar_search(term: str, page: int = 1, limit: int = 20) -> dict:
    return ms_calendar.search(term, page=page, limit=limit)


@app.tool(description="One calendar.ms.gov.ge event by its 24-hex id with the full description. Unknown id -> not_found.")
def ms_calendar_event(event_id: str) -> dict:
    return ms_calendar.event(event_id)


@app.tool(description="MS INFRASTRUCTURE (build.municipal.gov.ge): a municipality's infrastructure works (roads, water/sewer lines, yards, ...). status is required: planned, in_progress, finished or legacy planning (PLANNING). Filters: category_id / subcategory_id (ms_infrastructure_category_tree), region_ids (ms_infrastructure_regions), district_ids (ms_infrastructure_districts), classificator_id / work type (ms_infrastructure_work_types), address words, date_from/date_to (active stage end date), price_from/price_to GEL (finished only). Rows give the tender number + procurement URL, customer, dates; prices and contractor via ms_infrastructure_project. municipality_id: Tbilisi 41 (see ms_infrastructure_municipalities / ms_calendar_municipalities). For cross-status/classificator/without-tender search use ms_infrastructure_projects_advanced.")
def ms_infrastructure_projects(status: str, municipality_id: int = 41, category_id: int = 0,
                               region_ids: list[int] | None = None, address: str = "", date_from: str = "",
                               date_to: str = "", price_from: float | None = None,
                               price_to: float | None = None, page: int = 1, limit: int = 20,
                               subcategory_id: int = 0, district_ids: list[int] | None = None,
                               classificator_id: int = 0) -> dict:
    return ms_infra.projects(status, municipality_id=municipality_id, category_id=category_id,
                             region_ids=region_ids, address=address, date_from=date_from, date_to=date_to,
                             price_from=price_from, price_to=price_to, page=page, limit=limit,
                             subcategory_id=subcategory_id, district_ids=district_ids,
                             classificator_id=classificator_id)


@app.tool(description="One MS INFRASTRUCTURE project in full: tender number/URL/dates, estimated and contract price, money left, contractor (name + company code), CPV code, agreement number, final price, photos, documents (contract, cost estimates, defect act, form 2, acceptance act, shapefile - whatever was uploaded; read PDFs with pdf_get_text), geometry_wkt (WGS84) and the tender's CPV work types. Confirm prices/contractor on the tender page (tender.url).")
def ms_infrastructure_project(project_id: int, municipality_id: int = 41) -> dict:
    return ms_infra.project(project_id, municipality_id=municipality_id)


@app.tool(description="MS INFRASTRUCTURE dashboard: how many infrastructure projects a municipality has per category and status (planned / in_progress / finished) with totals. Zeros = the municipality does not publish projects on the platform (e.g. Batumi 2715).")
def ms_infrastructure_statistics(municipality_id: int = 41) -> dict:
    return ms_infra.statistics(municipality_id=municipality_id)


@app.tool(description="Filter values for ms_infrastructure_projects: categories with project counts, regions (Tbilisi districts) and customers (ordering bodies) of a municipality. For detailed category hierarchy use ms_infrastructure_category_tree; regions/districts via ms_infrastructure_regions/districts; work types via ms_infrastructure_work_types.")
def ms_infrastructure_filters(municipality_id: int = 41) -> dict:
    return ms_infra.filters(municipality_id=municipality_id)


@app.tool(description="MS INFRASTRUCTURE work types (CPV classificators) for a municipality: {id, code, name, parent_id, active}. only_used=True returns the types used on the municipality's projects; false returns the full CPV tree. Use id as classificator_id in ms_infrastructure_projects / ms_infrastructure_projects_advanced.")
def ms_infrastructure_work_types(municipality_id: int = 41, only_used: bool = True) -> dict:
    return ms_infra.work_types(municipality_id=municipality_id, only_used=only_used)


@app.tool(description="MS INFRASTRUCTURE project category tree of a municipality: nested [{id, name, description, parent_id, active, icon, map_category_id, children}]. include_inactive=True also lists inactive categories. Use category id for ms_infrastructure_projects(category_id=...) or a child id for subcategory_id.")
def ms_infrastructure_category_tree(municipality_id: int = 41, include_inactive: bool = False) -> dict:
    return ms_infra.category_tree(municipality_id=municipality_id, include_inactive=include_inactive)


@app.tool(description="MS INFRASTRUCTURE regions (top-level municipality districts/raioni) or, with parent_ids=[region_id...], their child districts: [{id, name, keyword, parent_id, parent_name, is_district, active}], paged. Use returned ids in ms_infrastructure_projects(region_ids=...) / district_ids=... or ms_infrastructure_districts(region_ids=...).")
def ms_infrastructure_regions(municipality_id: int = 41, parent_ids: list[int] | None = None,
                              page: int = 1, limit: int = 100) -> dict:
    return ms_infra.regions(municipality_id=municipality_id, parent_ids=parent_ids, page=page, limit=limit)


@app.tool(description="MS INFRASTRUCTURE child districts of one or more regions: pass region_ids (id(s) from ms_infrastructure_regions). Returns items with parent_id/parent_name; use ids as district_ids in ms_infrastructure_projects.")
def ms_infrastructure_districts(municipality_id: int = 41, region_ids: list[int] | None = None) -> dict:
    return ms_infra.districts(municipality_id=municipality_id, region_ids=region_ids)


@app.tool(description="MS INFRASTRUCTURE advanced project search: status optional ('' = all statuses, or planned/in_progress/finished/planning); filters classificator_id (work type), address words, without_tender=True (projects without tender), municipality_id. sort: newest, oldest, status_desc, status_asc. Rows are lighter than project(id) — open with ms_infrastructure_project for prices/docs/contractor/geometry.")
def ms_infrastructure_projects_advanced(status: str = "", municipality_id: int = 41,
                                        classificator_id: int | None = None, address: str = "",
                                        without_tender: bool | None = None, sort: str = "newest",
                                        page: int = 1, limit: int = 20) -> dict:
    return ms_infra.projects_advanced(status=status, municipality_id=municipality_id,
                                      classificator_id=classificator_id, address=address,
                                      without_tender=without_tender, sort=sort, page=page, limit=limit)


@app.tool(description="MS INFRASTRUCTURE municipality/client list (65 entries from the site's public JSON): client_id, name, full_name. Use client_id as municipality_id in all ms_infrastructure_* tools.")
def ms_infrastructure_municipalities() -> dict:
    return ms_infra.municipalities()


@app.tool(description="Public download URL for a 24-character hex storage file id (project documents/images/shapefiles) on MS INFRASTRUCTURE. The anonymous URL is https://api.municipal.gov.ge/storage/download/promise/main/{id}; no network call is made. Use with PDF tools for document text.")
def ms_infrastructure_file_url(file_id: str) -> dict:
    return ms_infra.file_url(file_id)


@app.tool(description="MS IDEA (idea.municipal.gov.ge): citizens' petitions to a municipality with status and signature counts. status: voting, in_review, agreed, rejected, failed, blocked ('' = all public). Filters: category_id (ms_idea_categories), keyword, petition_id, date_from/date_to (creation, YYYY-MM-DD). sort: newest, oldest, most_signed. author_id = all petitions of one author (id from an item's author.id or ms_idea_authors). Each item carries author {id, name, url} as the site shows it; author.id is the platform's account id - the reliable 'same author' key (a name alone is not). include_personal=True adds the author's personal number, birth date, phone and e-mail - data the API carries but the site does NOT display (private citizens): use it only for a concrete research question (confirming identity via person_find number mode, linking accounts that share a contact) and never print those values in output meant for publication.")
def ms_idea_search(municipality_id: int = 41, status: str = "", category_id: int = 0, keyword: str = "",
                   petition_id: int = 0, date_from: str = "", date_to: str = "", sort: str = "newest",
                   page: int = 1, limit: int = 20, author_id: int = 0, include_personal: bool = False) -> dict:
    return ms_idea.search(municipality_id=municipality_id, status=status, category_id=category_id,
                          keyword=keyword, petition_id=petition_id, date_from=date_from, date_to=date_to,
                          sort=sort, page=page, limit=limit, author_id=author_id,
                          include_personal=include_personal)


@app.tool(description="MS IDEA public 'Authors' list of a municipality: every petition author (name + the site's author id) with the number of their public petitions, most prolific first. Filters: name (words of the first / last name), status tab and category_id (which petitions are counted), min_petitions (e.g. 5 = repeat authors only). Use it to see who files petitions and how concentrated authorship is, then ms_idea_search(author_id=...) for one author's petitions. An author id is an account, not a verified identity; many petitions by one account is a pattern to examine, not proof of coordination.")
def ms_idea_authors(municipality_id: int = 41, name: str = "", status: str = "", category_id: int = 0,
                    min_petitions: int = 1, page: int = 1, limit: int = 50) -> dict:
    return ms_idea.authors(municipality_id=municipality_id, name=name, status=status,
                           category_id=category_id, min_petitions=min_petitions, page=page, limit=limit)


@app.tool(description="MS MAPS (ms.gov.ge/msmap, the national municipal map): WHAT IS AT A PLACE. Give lon + lat (WGS-84, e.g. Batumi lon 41.63366 lat 41.64596) or a cadastral_code. Returns the registered parcel, the municipality, applications recorded on the spot (construction permits, land-use conditions / GAP, legalisation, outdoor advertising, fines ... with document numbers, case_id and links), Tbilisi Architecture Service documents, zoning (Tbilisi functional zones with K1/K2/K3) and restriction zones. layer_group: comma list of applications, zoning, restrictions, property, boundaries, infrastructure; 'planning' (default) = the first three; 'all'. Several requests, 10-20 s. Reference map only - the underlying document prevails.")
def ms_map_point_info(lon: float = 0, lat: float = 0, cadastral_code: str = "",
                      layer_group: str = "planning") -> dict:
    return ms_maps.point_info(lon=lon, lat=lat, cadastral_code=cadastral_code, layer_group=layer_group)


@app.tool(description="MS MAPS text search: a cadastral code (parcel + coordinates), a municipal application / permit number (e.g. 1426336394-91 -> kind + link), a Tbilisi Architecture Service number (AR...) or a street name. 3+ characters. Follow with ms_map_point_info or ms_application_get.")
def ms_map_search(text: str) -> dict:
    return ms_maps.search(text)


@app.tool(description="MS MAPS layer catalogue (700+ layers for all municipalities): zoning and general plans, restriction zones, municipal property, infrastructure, boundaries, application layers. Filter by group (top-group words), query (layer name words) or source_type. Tells which data exists for a city before using ms_map_point_info.")
def ms_map_layers(group: str = "", query: str = "", source_type: str = "", page: int = 1,
                  limit: int = 50) -> dict:
    return ms_maps.layers(group=group, query=query, source_type=source_type, page=page, limit=limit)


@app.tool(description="MS MAPS saved map views per municipality (general plans, development plans of Poti, Kutaisi, Rustavi ...): name, municipality, centre lon/lat, zoom, URL.")
def ms_map_views(municipality: str = "") -> dict:
    return ms_maps.views(municipality=municipality)


@app.tool(description="MS MAPS registered parcel geometry from the map's public unified search: cadastral_code -> WKT geometry, geometry_type, bbox, centre lon/lat, registration_no, app_id, map_url. Use the returned WKT polygon with ms_map_layer_features(polygon=...) to find permits intersecting an entire parcel (a point inside the parcel can miss a permit polygon).")
def ms_map_parcel_geometry(cadastral_code: str) -> dict:
    return ms_maps.parcel_geometry(cadastral_code)


@app.tool(description="MS MAPS one layer from the live tree plus public layer metadata (owner, last update, WMS URL, layer filter). Use layer_datasource(layer['dataset_id']) for fields and geometry types, and layer_features(layer_id) to query features. Unknown id -> not_found.")
def ms_map_layer_info(layer_id: int) -> dict:
    return ms_maps.layer_info(layer_id)


@app.tool(description="MS MAPS public datasource metadata (/lr-ds/{id}): table name, geometry column, fields and geometry types. External datastores (Tbilisi Architecture / NAPR) may answer partial with fields_error — an empty list is not 'no fields' there.")
def ms_map_layer_datasource(lr_ds_id: int) -> dict:
    return ms_maps.layer_datasource(lr_ds_id)


@app.tool(description="Distinct values of one column of a public MS MAPS datasource (for building layer_features field+value filters): returns values with total/returned/truncated; contact details and 11-digit numbers are scrubbed. Validate the field name via ms_map_layer_datasource first.")
def ms_map_distinct_values(lr_ds_id: int, field: str, limit: int = 100) -> dict:
    return ms_maps.distinct_values(lr_ds_id, field, limit=limit)


@app.tool(description="MS MAPS features of ONE public layer inside bbox ('lon_min,lat_min,lon_max,lat_max'), simple WKT polygon (e.g. ms_map_parcel_geometry()['geometry']), and/or one field+value equality. Construction permits: Tbilisi layer 261644 (TBILISI_ARCHITECTURE, city public WFS; statuses: DOCUMENT_STATUS_ID 1 თანხმობა/approved, 2 უარყოფა/refused, 7 შუალედური; no AR numbers — use ms_map_point_info/ms_map_search/tbilisi_architecture_search) and municipal layer 423446 (UNIVERSAL_INTEGRATION; opens with ms_map_object_details(layer_id, obj_pk) -> ms_application_get(case_id)). bbox/polygon/field+value required; limit 1..100, page 1-based. NAPR/external WMS layers -> not_supported. Geometry omitted; lon/lat is mean of vertices. Layer theory/caveats: reference map, official document prevails.")
def ms_map_layer_features(layer_id: int, bbox: str = "", polygon: str = "", field: str = "",
                          value: str | int | float = "", limit: int = 20, page: int = 1) -> dict:
    return ms_maps.layer_features(layer_id, bbox=bbox, polygon=polygon, field=field, value=value,
                                  limit=limit, page=page)


@app.tool(description="MS MAPS one object of a layer by layer_id + obj_pk (the WFS feature 'id' / objectid for MS_MAPS and UNIVERSAL_INTEGRATION layers): attributes with contact/personal data scrubbed; geometry/attachment blobs omitted. Use the result's case_id / ids with ms_application_get; Tbilisi ARCHITECTURE layers are external and return nothing here (use tbilisi_architecture_search).")
def ms_map_object_details(layer_id: int, obj_pk: int) -> dict:
    return ms_maps.object_details(layer_id, obj_pk)


@app.tool(description="Geometry (WKT list, bbox, centre, map_url) for ONE map-object item from ms_map_search()['map_objects'] (or the raw msMapsSearchResult object): pass the item dict as returned. Works for MS_MAPS source objects; returns an error for item shapes the geometry endpoint rejects.")
def ms_map_result_geometry(result: dict) -> dict:
    return ms_maps.search_result_geometry(result)


@app.tool(description="The kinds of municipal applications drawn on MS MAPS (32: construction permit, land-use conditions / GAP, class I objects, legalisation, outdoor advertising, commissioning, fines, enforcement, zonal agreement ...) with the group id used as 'kind' in ms_permits_search.")
def ms_application_kinds() -> dict:
    return ms_maps.kinds()


@app.tool(description="Construction permits and other municipal applications of a city / area from MS MAPS, newest first, exact total. At least one of: municipality_id (platform id: Batumi 2715, Kutaisi 110, Rustavi 2748 - ms_calendar_municipalities), cadastral_code, bbox ('lon_min,lat_min,lon_max,lat_max'), street (a street name the map knows), document_no (exact or prefix*). kind: group id or name words from ms_application_kinds ('' = all). date_from/date_to: YYYY-MM-DD (day recorded on the map). limit <= 100, paged. Rows: document_no, kind, address, cadastral_code, dates, case_id, url, lon/lat. Open a row with ms_application_get(case_id) for status, the municipality's answer and drawings. Tbilisi's own permits are NOT here: use tbilisi_architecture_search.")
def ms_permits_search(municipality_id: int = 0, kind: str = "", cadastral_code: str = "", bbox: str = "",
                      date_from: str = "", date_to: str = "", document_no: str = "", street: str = "",
                      page: int = 1, limit: int = 20) -> dict:
    return ms_maps.permits_search(municipality_id=municipality_id, kind=kind, cadastral_code=cadastral_code,
                                  bbox=bbox, date_from=date_from, date_to=date_to,
                                  document_no=document_no, street=street, page=page, limit=limit)


@app.tool(description="Public register of applications to municipalities (letters.ms.gov.ge; Tbilisi ~150k, Batumi ~27k, all ~308k), newest first by default: number, registration date, deadline, decoded status/result labels+codes (document_status_label/code, result_type_label/code, incoming_type, direction_group), categories (e.g. construction permit), whether answered, applicant type and organisation. Filters: municipality_id (41 Tbilisi, 2715 Batumi, …), municipality_ids='all' or list of ids (server-side union; overrides municipality_id), exact document_no only; sort desc/asc. Private applicant names only with include_personal=True (never print in publication output). Status/date/category filters are ignored by the public API and not offered; use ms_map_layer_features / ms_application_get for more.")
def ms_application_list(municipality_id: int = 41, document_no: str = "", page: int = 1, limit: int = 20,
                        include_personal: bool = False, municipality_ids: str | list[int] | None = None,
                        sort: str = "desc") -> dict:
    return ms_letters.list(municipality_id=municipality_id, document_no=document_no, page=page,
                           limit=limit, include_personal=include_personal, municipality_ids=municipality_ids,
                           sort=sort)


@app.tool(description="Public category catalogue of a municipality's applications (letters.ms.gov.ge /ms/categories/flat): top-level with parent_id=0 or children of a categoryTemplateId; names, translation keys, service_type (MUNICIPAL_SERVICE / DISTRICT_GOVERNMENT / ORGANIZATION), children_count, breadcrumbs. One request, no recursive crawl.")
def ms_application_categories(municipality_id: int = 41, parent_id: int = 0, is_docflow: int = 1) -> dict:
    return ms_letters.categories(municipality_id=municipality_id, parent_id=parent_id, is_docflow=is_docflow)


@app.tool(description="One municipal application case (case_id from ms_permits_search / ms_map_point_info / ms_application_list): decoded case/document status and result labels+codes, the chain of documents incl. the municipality's answer (incoming_type, direction_group, parent_document_id), form fields (object, address, cadastral code), fees and attached FILES with download URLs - architectural drawings, schedules, the signed municipal answer (read PDFs with pdf_get_text). Pick a document by document_id or document_no (exact number from the chain). Identity documents and powers of attorney never listed; applicant/owner names, original file names, applicant PDF only with include_personal=True; answerDocumentValues HTML is never returned.")
def ms_application_get(case_id: int, document_id: int = 0, include_personal: bool = False,
                       document_no: str = "") -> dict:
    return ms_letters.get(case_id, document_id=document_id, include_personal=include_personal,
                          document_no=document_no)


@app.tool(description="Tbilisi Architecture Service public search (docs.tbilisi.gov.ge/architect; ~500,000 applications since 2012): construction permits, project approvals, land-use conditions (GAP), legalisation - with the decision text. Filters: document_no (AR...), decision_no, cadastral_code, applicant_first_name + applicant_last_name (both needed unless another filter is given; rows are match name_only - a name match is not an identity match), architect, date_from/date_to (application date), issued_from/issued_to (decision date), status (tbilisi_architecture_filters; 'all' = every public status), building_class 2, 3 or 4. 25 rows per page, exact total, the site's own order (no sort). Rows: number, dates, status, address, case kind / category / class / stages, handling official, decision_text, decision_pdf_url. Dates YYYY-MM-DD.")
def tbilisi_architecture_search(document_no: str = "", decision_no: str = "", cadastral_code: str = "",
                                applicant_first_name: str = "", applicant_last_name: str = "",
                                architect: str = "", date_from: str = "", date_to: str = "",
                                issued_from: str = "", issued_to: str = "", status: str = "all",
                                building_class: int | None = None, page: int = 1, limit: int = 25) -> dict:
    return tbilisi_arch.search(document_no=document_no, decision_no=decision_no, cadastral_code=cadastral_code,
                               applicant_first_name=applicant_first_name,
                               applicant_last_name=applicant_last_name, architect=architect,
                               date_from=date_from, date_to=date_to, issued_from=issued_from,
                               issued_to=issued_to, status=status, building_class=building_class,
                               page=page, limit=limit)


@app.tool(description="The decision document of one Tbilisi Architecture Service application (document_id from tbilisi_architecture_search): full text of the decision / order PDF plus parsed fields (number, decision no., issued, result, cadastral codes, address, land purpose, area). Paged with max_chars / offset. Natural persons' names, personal numbers and home addresses in the text are masked by default; include_personal=True returns the raw text (private citizens' data - only for a concrete research question, never print it in output meant for publication). Legal entities and officials are always shown. No decision yet / unknown id -> not_found.")
def tbilisi_architecture_decision(document_id: int, include_personal: bool = False, max_chars: int = 20000,
                                  offset: int = 0) -> dict:
    return tbilisi_arch.decision(document_id, include_personal=include_personal, max_chars=max_chars,
                                 offset=offset)


@app.tool(description="Option lists for tbilisi_architecture_search: status filters (approved, refused, in_progress, ...) and the case kinds / building classes of the Tbilisi Architecture Service.")
def tbilisi_architecture_filters() -> dict:
    return {"statuses": tbilisi_arch.statuses(), "case_kinds": tbilisi_arch.case_kinds()}


@app.tool(description="Tbilisi City Council (tbsakrebulo.gov.ge) acts: kind='ordinance' (განკარგულება - individual acts: property transfers, consents, appointments; ~5,300 since 2018; NOT on matsne), 'resolution' (დადგენილება, normative) or 'draft'. Filter by year, number, query (title words). Items: number, year, title, pdf_url. The PDFs are scans without a text layer - the title carries the substance.")
def tbilisi_council_acts(kind: str = "ordinance", year: int | None = None, number: str = "",
                         query: str = "", page: int = 1, limit: int = 20) -> dict:
    return tbilisi_council.acts(kind=kind, year=year, number=number, query=query, page=page, limit=limit)


@app.tool(description="Tbilisi City Council sessions: kind='agenda' (titles) or 'minutes' (PDF, scanned), newest first.")
def tbilisi_council_sessions(kind: str = "agenda", page: int = 1, limit: int = 20) -> dict:
    return tbilisi_council.sessions(kind=kind, page=page, limit=limit)


@app.tool(description="Tbilisi municipal property auctions (auction.tbilisi.gov.ge): FINISHED auctions, 10 per page (pages 1-11 only): auction_id, auction number, end date, seller. Follow with tbilisi_property_auction_lots. Single on-demand lookups only (the site's robots.txt disallows crawling): call sequentially, never loop over pages.")
def tbilisi_property_sold_auctions(page: int = 1) -> dict:
    return tbilisi_auction.sold_auctions(page=page)


@app.tool(description="Lots of one Tbilisi municipal property auction (auction_id from tbilisi_property_sold_auctions), 6 per page: lot_id, title, status, cadastral code, area, functional zone, start price, step, number of bids, current price.")
def tbilisi_property_auction_lots(auction_id: int, page: int = 1) -> dict:
    return tbilisi_auction.auction_lots(auction_id, page=page)


@app.tool(description="One Tbilisi municipal property lot: start price, step, deposit, dates, cadastral code, area, functional zone, transfer form (sale / lease), owner body, conditions, and the bids as time + amount (bidder aliases and contact persons are not returned), current price.")
def tbilisi_property_lot(lot_id: int) -> dict:
    return tbilisi_auction.lot(lot_id)


@app.tool(description="Tbilisi Property Management Agency documents on auction.tbilisi.gov.ge: kind='orders' (the agency's orders, ~160 PDFs) or 'legal_acts' (resolutions and rules, with matsne links). query filters titles.")
def tbilisi_property_documents(kind: str = "orders", query: str = "", page: int = 1, limit: int = 20) -> dict:
    if str(kind or "").strip().lower() in ("legal_acts", "resolutions"):
        return tbilisi_auction.resolutions(page=page, limit=limit, query=query)
    return tbilisi_auction.orders(page=page, limit=limit, query=query)


@app.tool(description="eauction.ge - the state / municipal e-auction platform: property sold or leased by Kutaisi and Batumi City Halls, the Adjara Ministry of Finance, the National Agency of State Property and its regional centres, the enforcement bureau and others. One page = 20 lots with the exact total. seller / city / category: id or name from eauction_filters (ambiguous name -> candidates). status: current (default), all_finished, sold, not_sold, cancelled. price_from/price_to GEL, ends_from/ends_to YYYY-MM-DD (<= 1 year), auction_no, lot_no, name. cadastral_code or address use the site's quick search over current AND finished lots and cannot be combined with other filters. The final sale price and bids are not public. Private sellers' names only with include_personal=True.")
def eauction_search(seller: str = "", city: str = "", category: str = "", status: str = "",
                    price_from: float | None = None, price_to: float | None = None,
                    ends_from: str = "", ends_to: str = "", auction_no: str = "", lot_no: str = "",
                    cadastral_code: str = "", address: str = "", name: str = "", page: int = 1,
                    include_personal: bool = False) -> dict:
    return eauction.search(seller=seller, city=city, category=category, status=status,
                           price_from=price_from, price_to=price_to, ends_from=ends_from, ends_to=ends_to,
                           auction_no=auction_no, lot_no=lot_no, cadastral_code=cadastral_code,
                           address=address, name=name, page=page, include_personal=include_personal)


@app.tool(description="One eauction.ge lot (lot_id from eauction_search): seller, auction / lot numbers, start and end, status, start price, bid step, deposit, city, address, area, cadastral code, the disposing ORDER number, conditions and attached files (order PDF - read with pdf_get_text). Final price is not shown by the site.")
def eauction_lot(lot_id: int, include_personal: bool = False) -> dict:
    return eauction.lot(lot_id, include_personal=include_personal)


@app.tool(description="Filter values for eauction_search read live from eauction.ge: sellers (68 bodies incl. Kutaisi and Batumi City Halls, Adjara Ministry of Finance, National Agency of State Property), cities (89), categories (land, buildings, lease, superficies ...), sale types and statuses.")
def eauction_filters() -> dict:
    return eauction.filters()


@app.tool(description="Technical and Construction Supervision Agency (tcsa.gov.ge): construction permits for objects of SPECIAL IMPORTANCE (stages I-III, commissioning, simplified permits) - the agency's public answers, newest first, exact total. Filters: case_no, permit_type_id (LEAF id from tcsa_permit_types), region / city (id or name from tcsa_regions), cadastral_code, object_name, address, date_from/date_to (YYYY-MM-DD), status (approved, refused, conditional, finished, in_progress, deficient, unexamined, void). limit <= 50. The public list starts in 2026. A private applicant's name only with include_personal=True; legal entities are always shown.")
def tcsa_permits_search(case_no: str = "", permit_type_id: int | None = None, region: str = "",
                        city: str = "", cadastral_code: str = "", object_name: str = "", address: str = "",
                        date_from: str = "", date_to: str = "", status: str = "", page: int = 1,
                        limit: int = 20, include_personal: bool = False) -> dict:
    return tcsa.permits_search(case_no=case_no, permit_type_id=permit_type_id, region=region, city=city,
                               cadastral_code=cadastral_code, object_name=object_name, address=address,
                               date_from=date_from, date_to=date_to, page=page, limit=limit,
                               include_personal=include_personal, status=status)


@app.tool(description="TCSA register of high-risk technical objects (lifts, cranes, boilers, pressure vessels ...): same filters as tcsa_permits_search, with object_type_id instead of permit_type_id.")
def tcsa_object_register(case_no: str = "", object_type_id: int | None = None, region: str = "",
                         city: str = "", cadastral_code: str = "", object_name: str = "", address: str = "",
                         date_from: str = "", date_to: str = "", status: str = "", page: int = 1,
                         limit: int = 20, include_personal: bool = False) -> dict:
    return tcsa.object_register(case_no=case_no, object_type_id=object_type_id, region=region, city=city,
                                cadastral_code=cadastral_code, object_name=object_name, address=address,
                                date_from=date_from, date_to=date_to, page=page, limit=limit,
                                include_personal=include_personal, status=status)


@app.tool(description="TCSA permit / procedure types as a flat tree (id, title, parent_id, leaf, path). Only LEAF ids filter tcsa_permits_search.")
def tcsa_permit_types() -> dict:
    return tcsa.permit_types()


@app.tool(description="TCSA regions (12) and municipalities (71) with ids for the region / city filters.")
def tcsa_regions() -> dict:
    return tcsa.regions()


@app.tool(description="The agency-issued documents of one TCSA case (case_id from tcsa_permits_search): orders, deficiency letters, extension orders with PDF links (pdf_get_text). Applicant uploads (identity documents, powers of attorney, project files) are never listed - only counted.")
def tcsa_case_decisions(case_id: int) -> dict:
    return tcsa.case_decisions(case_id)


@app.tool(description="Kutaisi City Hall and City Council document register (kutaisi.gov.ge): ordinances, mayor's orders, resolutions, minutes, budget, privatisation plans - with PDF links. doc_type: id or name from kutaisi_document_types ('' = all); body: council, city_hall or id; number; date YYYY-MM-DD. 16 rows per page; only total_pages is known. No free-text search on the site.")
def kutaisi_documents(doc_type: str = "", body: str = "", number: str = "", date: str = "",
                      page: int = 1) -> dict:
    return kutaisi_docs.search(doc_type=doc_type, body=body, number=number, date=date, page=page)


@app.tool(description="Document types and issuing bodies of the Kutaisi document register (for kutaisi_documents).")
def kutaisi_document_types() -> dict:
    return kutaisi_docs.types()


@app.tool(description="Kutaisi City Council session list (kutaisi.gov.ge/sakrebulos_sxdomebi): paginated council-session items with id, title, date and URL (/open_sakrebulos_sxdomebi/{id}); 6/page live, 19 pages; IDs feed kutaisi_council_session. Host-locked to kutaisi.gov.ge; PDFs are links only. No free-text search.")
def kutaisi_council_sessions(page: int = 1) -> dict:
    return kutaisi_docs.council_sessions(page=page)


@app.tool(description="One Kutaisi City Council session by numeric id from kutaisi_council_sessions: title, date, plain-text agenda (11-digit numbers/contacts scrubbed) and attached documents [{title, url}] — PDFs under /public/storage on kutaisi.gov.ge only, links only (never downloaded/parsed). Cached; not a ruling; confirm identity.")
def kutaisi_council_session(session_id: str) -> dict:
    return kutaisi_docs.council_session(session_id)


@app.tool(description="Poti municipality (poti.gov.ge): text search over its published PDFs (council ordinances, mayor's orders, privatisation and auction acts, budgets; ~5,000 files) or its pages (kind='page'). Exact total; limit <= 50.")
def poti_documents(query: str, page: int = 1, limit: int = 20, kind: str = "pdf") -> dict:
    return poti_docs.search(query, page=page, limit=limit, kind=kind)


@app.tool(description="Petition categories of a municipality on MS IDEA with the number of public petitions in each.")
def ms_idea_categories(municipality_id: int = 41) -> dict:
    return ms_idea.categories(municipality_id=municipality_id)


# ── Public procurement (procurement_api.py) ──

@app.tool(description="State Procurement Agency (procurement.gov.ge) news, newest first, 5 per page. query (>= 3 chars) = the site's own full-text search over titles and texts. Open an item with procurement_entry.")
def procurement_news(page: int = 1, query: str = "") -> dict:
    return proc_site.news(page, query)


@app.tool(description="Market-research / expression-of-interest notices published on procurement.gov.ge (mostly donor-funded projects), newest first, 5 per page; query >= 3 chars. For market research inside the e-procurement system use procurement_market_research_search.")
def procurement_market_research_notices(page: int = 1, query: str = "") -> dict:
    return proc_site.market_research_notices(page, query)


@app.tool(description="Text and attachments of one procurement.gov.ge entry (https://procurement.gov.ge/ka/n/...): news, market-research notice or supplier-list entry. Paged by offset / max_chars.")
def procurement_entry(url: str, offset: int = 0, max_chars: int = 8000) -> dict:
    return proc_site.entry(url, offset, max_chars)


@app.tool(description="Catalogue of the Agency's document pages (legal acts, methodological guidance, manuals, analytical reports, strategy, international, consolidated tenders, donor-funded procurement, training centre ...): key, slug, label, url. Open one with procurement_guidance.")
def procurement_guidance_sections() -> dict:
    return proc_site.guidance_sections()


@app.tool(description="Documents and links on one procurement.gov.ge document page: section = a key from procurement_guidance_sections, any /ka/page/ slug, or its URL. Items: title, url, kind (file|page|entry|external), date when listed. File URLs (/Files/ShowFiles?id=...) open with pdf_get_text. offset / limit (<= 200) page long lists (donor_procurement has ~365).")
def procurement_guidance(section: str, offset: int = 0, limit: int = 100) -> dict:
    return proc_site.guidance(section, offset, limit)


@app.tool(description="E-library of the Dispute Resolution Council for public procurement (drc.gov.ge): no category = the 5 categories; category = legal_acts | manuals | council_activity | generalized_practice | faq -> PDF documents. The complaints and decisions themselves: procurement_dispute_search.")
def drc_library(category: str = "") -> dict:
    return drc_site.library(category)


@app.tool(description="News of the Dispute Resolution Council (drc.gov.ge), newest first, 10 per page.")
def drc_news(page: int = 1) -> dict:
    return drc_site.posts(page)


@app.tool(description="One Dispute Resolution Council news post (URL or slug from drc_news): title, date, text, attachments.")
def drc_news_get(url: str) -> dict:
    return drc_site.post(url)


@app.tool(description="Construction price portal of the State Procurement Agency (cpp.procurement.gov.ge): every published reference-price table (machinery, labour, materials, transport ...) by year with status and record count. Recommended reference prices, not binding.")
def construction_prices_catalogue() -> dict:
    return cpp.catalogue()


@app.tool(description="Search the rows of every construction reference-price table (e.g. 'ბეტონი', a code like GE110300). per_page <= 50; has_more tells whether another page exists.")
def construction_prices_search(query: str, page: int = 1, per_page: int = 20) -> dict:
    return cpp.search(query, page, per_page)


@app.tool(description="One construction reference-price table page (table_id = UUID from construction_prices_catalogue / _search): columns and rows; query filters rows inside the table.")
def construction_prices_table(table_id: str, page: int = 1, query: str = "") -> dict:
    return cpp.table(table_id, page, query)


_TENDERMONITOR = (" Source: tendermonitor.ge — an independent analytics mirror of Georgia's official state procurement "
                  "system (data can lag or contain import flaws; cite source_url). Tier 2: verify important facts in "
                  "the official procurement_* tools; single on-demand pages only, never bulk/loop over all pages. "
                  "Reference data only; keep the warning.")


@app.tool(description="Search Georgia's public tenders on tendermonitor.ge (10 per page, exact total): registration_number (e.g. NAT260027212), keyword (words in the addition info/title), tender_type (NAT, SPA, MEP, DAP, CON, CNT, TEP, GEO, DEP, GRA, B2B or *_SIMPLIFIED), tender_status (announced, accepting_bids, bids_closed, evaluation, winner_identified, failed, not_held, terminated, contract_preparation, contract_signed), organization_id / supplier_id (site select2 ids, e.g. from tendermonitor_organization), risk_flags (list of codes e.g. lowCompetition, highDecreasePrice, donatorCompany, newlyEstablishedCompany or Georgian labels), date_from/date_to YYYY-MM-DD (announcement date), min_value/max_value (estimated value GEL), sort (tender.registrationNumber | tender.tenderStatus | organization.name | supplier.name | tender.estimatedValue | tender.flagsCount | main_cpv.code | tender.tenderAnnouncementDate), direction asc|desc. A CSRF session token is bootstrapped automatically (paced >=1.5 s, one retry on 502). Items: registration_number, status, procurer, supplier, announcement_date, estimated_value, cpv, risk_flags." + _TENDERMONITOR)
def tendermonitor_search(registration_number: str = "", tender_type: str = "", tender_status: str = "",
                         keyword: str = "", organization_id: str = "", supplier_id: str = "",
                         risk_flags: list[str] | None = None, date_from: str = "", date_to: str = "",
                         min_value: float | None = None, max_value: float | None = None,
                         page: int = 1, sort: str = "tender.registrationNumber",
                         direction: str = "desc") -> dict:
    return tendermonitor.search_tenders(
        registration_number=registration_number, tender_type=tender_type, tender_status=tender_status,
        keyword=keyword, organization_id=organization_id, supplier_id=supplier_id, risk_flags=risk_flags,
        date_from=date_from, date_to=date_to, min_value=min_value, max_value=max_value, page=page,
        sort=sort, direction=direction)


@app.tool(description="One tender on tendermonitor.ge by its site id (from tendermonitor_search item id, e.g. 685713): registration number, status, procedure, procurer, estimated value, subject description, document links, risk flags, announcement and offer dates, duration, CPV codes, official procurement-system URL. Unknown ids answer HTTP 500 on the site -> not_found." + _TENDERMONITOR)
def tendermonitor_tender(tender_id: str) -> dict:
    return tendermonitor.tender(tender_id)


@app.tool(description="Organization profile on tendermonitor.ge by its site id (from a tender's procurer/supplier id, e.g. 149621): name, 9-digit ID code (11-digit person numbers withheld), category, address, phone/fax/email (contacts omitted for natural persons), tender success/failed/ongoing counts and percentages, total estimated and contract values, savings %, average participants/duration, simplified/consolidated counts and values, and a bounded tender sample. The live page is ~7 MB; only a bounded summary is read." + _TENDERMONITOR)
def tendermonitor_organization(organization_id: str) -> dict:
    return tendermonitor.organization(organization_id)


_TENDERS_GE = (" Source: tenders.ge — PRIVATE/CORPORATE tender aggregation platform (not the official state e-procurement "
               "system; use procurement_* / tendermonitor_* for official records). Owner-authorized TIER 2 OPT-IN "
               "only; its ToS /terms prohibits copying, reproducing or further use of material without the publisher's "
               "and Tenders.ge administration's agreement (info@tenders.ge, +995 322 47 88 77). Use sparingly for "
               "public-interest research, cite source_url, never bulk-loop, never download attachment ZIPs, never "
               "bypass login-gated proposal/result tabs. 11-digit personal numbers are withheld; keep the warning.")


@app.tool(description="Search tenders.ge (PRIVATE/CORPORATE tenders), 50/page. GET only, one page per call. query → keyword (title+buyer name; e.g. ქაღალდი); tag → one of construction, it-equipment, stationary, transportation, building-materials, el-equipment (other slug pattern passed through); buyer → full announcer/company name (company= + filter=1); status → codes 2–10 or names/Georgian labels comma/list (2 current, 3 trading, 4 completed, 5 evaluation, 6 winner identified, 7 contracted, 8 rejected, 9 failed/not held, 10 terminated); tender_type → announcement (type=1) or etender (etender=1); cpv → 8-digit CPV code(s); announcement_date / deadline_date → EXACT dates YYYY-MM-DD only (the site treats them as exact announcement/submission dates, not ranges — range requests are rejected); page ≥ 1. Returns total (when count text exists; null on unfiltered home/out-of-range), total_pages, has_more, items (id, url, title, buyer, buyer_alias, flags, status, day-month dates without year), applied/not_applied (city/region/value/sort/page_size unavailable), warning. Auction winners/prices/bids are login-gated and NOT available anonymously." + _TENDERS_GE)
def tenders_ge_search(query: str = "", tag: str = "", buyer: str = "", status: str = "",
                      tender_type: str = "", cpv: str = "", announcement_date: str = "",
                      deadline_date: str = "", page: int = 1) -> dict:
    return tenders_ge.search(query=query, tag=tag, buyer=buyer, status=status, tender_type=tender_type,
                             cpv=cpv, announcement_date=announcement_date, deadline_date=deadline_date, page=page)


@app.tool(description="One tenders.ge tender by numeric id (or its URL id; wrong slug tolerated): title, buyer + full name/alias/website, procurement_type (announcement/ელ. ტენდერი), status + class, deadline text + epoch/ISO (UTC+4), optional e-tender offer_currency/trade_type/participation_start/free_participation, CPV categories [{code,name}], sanitized description (bounded), attachment names/URLs/extensions (links ONLY — never fetched), documents_archive_url (link only), login_gated_tabs + has_public_result=false. locale ka|en. 404 → not_found; missing key selectors → layout_changed. Winner/bids/prices remain login-gated." + _TENDERS_GE)
def tenders_ge_get(tender_id: str, lang: str = "ka", include_description: bool = True,
                   include_attachments: bool = True, max_description_chars: int = 20000) -> dict:
    return tenders_ge.get(tender_id, lang=lang, include_description=include_description,
                          include_attachments=include_attachments, max_description_chars=max_description_chars)


@app.tool(description="tenders.ge company/group landing page by alias (e.g. 'gm', 'rmg-gold'): only selected profiles exist — this is NOT a general company registry; 404 → not_found. Returns company_id when inline JS exposes it, promo media, tender cards with status (50/page), keyword search within the page, pagination. buyer= / query= search covers other buyers." + _TENDERS_GE)
def tenders_ge_org(alias: str, keyword: str = "", page: int = 1) -> dict:
    return tenders_ge.org(alias, keyword=keyword, page=page)


_BIA = (" Source: bia.ge (Business Information Agency) — OWNER-AUTHORIZED TIER 2 OPT-IN source (business_search sources=['bia']). "
        "Its ToS §2.1 prohibits automated browsing/downloading and building a database; only public anonymous fields are read "
        "(trade names, legal form, 9-digit ID code, registration data, legal/contact address, phones, e-mails, websites, socials, "
        "working hours, products/services, activity categories, NACE, branches, service centres, public tender status/history, "
        "description); management/marketing/finance/press tabs are paid and NEVER touched, and login/CAPTCHA are never bypassed. "
        "Polite 2 s pacing, one page per call, no bulk loops; 11-digit personal numbers withheld; cite source_url; keep the warning.")


@app.tool(description="Full public BIA (bia.ge) company profile by numeric company id (from business_search/business_company items with source 'bia'): standard record fields (name, legal_form, 9-digit id_code, categories, nace, city/region, address, phones, emails, website, socials, description) PLUS `extra`: trademarks, brands, registration_number/registered/registration_authority, status, working_hours, products_services, categories_ids, subcategories [{id,name}], nace_2004/nace_2016 named lists, branches and service_centers (capped 20 with totals/truncated flags; each with hours/contacts), tender_status + tender_history (capped 10 with total/truncated), last_updated, logo, suspended, profile_fill, contact_address, websites. Logged-in/paid tabs and contact/analytics forms are never requested. Soft 404 → found=false." + _BIA)
def bia_company(company_id: str) -> dict:
    return bia.company(company_id)


@app.tool(description="BIA (bia.ge) category taxonomy: with no category_id returns all 28 top-level categories [{id, name, count, url}] (ids 56..89, non-contiguous; e.g. 56 ავტობიზნესი, 66 რესტორნები/ბარები); with category_id returns its subcategories [{id, name, count, url}] (e.g. 56 → 2322 ავტოსერვისი / 3715 ავტობაზრობა). Use top category id or numeric subcategory id in business_search(category=…, sources=['bia']); lang ka|en; cached per instance (Tier 2 opt-in; cite source_url)." + _BIA)
def bia_catalog(category_id: str = "", lang: str = "ka") -> dict:
    if str(category_id or "").strip():
        return bia.bia_subcategories(category_id, lang=lang)
    return bia.bia_categories(lang=lang)


_FITR = (" Source: Foreign Influence Subjects Registry (fitreg.napr.gov.ge, NAPR/Ministry of Justice; anonymous public register). "
         "Legal entities only, but charters/founding documents/annexes may name natural persons — use only for a legitimate purpose, "
         "do not build profiles of people, never bulk-crawl; namesakes are possible and an empty result is not proof of absence. "
         "Attachments are bs.napr.gov.ge links only; fetch one PDF only when explicitly requested, never in a loop; 11-digit personal "
         "numbers are withheld. Relay the warning.")


@app.tool(description="Search Foreign Influence Subjects Registry entities (8/page; live ~398): legal_number (9-digit company ID code; 11-digit personal numbers rejected), legal_name (organisation name substring), legal_form (select code 1..17 or canonical Georgian label: 1 ი/მ, 2 სოლიდარული, 3 კოოპერატივი, 4 შპს, 5 სს, 6 კომანდიტური, 7 არასამეწარმეო, 17 სხვა), page ≥1 (filtered pages repeat POST with ?page=N). Returns rows with 9-digit ID code, name, legal form, entity_id and per-row `roa` token (needed for fitr_entity; tokens expire → not_found)." + _FITR)
def fitr_entities(legal_number: str = "", legal_name: str = "", legal_form: str = "",
                  page: int = 1) -> dict:
    return fitr.entities(legal_number=legal_number, legal_name=legal_name, legal_form=legal_form, page=page)


@app.tool(description="Search Foreign Influence Subjects Registry applications (8/page; live ~467): app_id (numeric application number), reg_num (registration number like FT2026000086), date_from / date_to (ISO YYYY-MM-DD, inclusive), page. Returns application rows (registration no, application no, type, ID code, organisation, status/dates, app_id + `roa` token for fitr_application)." + _FITR)
def fitr_applications(app_id: str = "", reg_num: str = "", date_from: str = "",
                      date_to: str = "", page: int = 1) -> dict:
    return fitr.applications(app_id=app_id, reg_num=reg_num, date_from=date_from, date_to=date_to, page=page)


@app.tool(description="One FITR entity by entity_id + roa token from fitr_entities: name, 9-digit ID code, legal form, applications by year (with app_id/roa links). with_text=true explicitly fetches the main PDF of the first listed application and extracts bounded text via pdf_text (never automatic; 11-digit numbers scrubbed); expired/invalid roa → not_found." + _FITR)
def fitr_entity(entity_id: str, roa: str, with_text: bool = False) -> dict:
    return fitr.entity(entity_id, roa, with_text=with_text)


@app.tool(description="One FITR application by app_id + roa token from fitr_applications/fitr_entity: registration number, application date/time, ID code, subject, legal form, status and completion datetime, sections and annex attachment links (bs.napr.gov.ge GetBlob — links only). with_text=true explicitly fetches the first annex PDF and extracts bounded text via pdf_text (never automatic; 11-digit numbers scrubbed); expired roa → not_found." + _FITR)
def fitr_application(app_id: str, roa: str, with_text: bool = False) -> dict:
    return fitr.application(app_id, roa, with_text=with_text)


@app.tool(description="Explicitly fetch and extract text from ONE FITR annex PDF URL (only https://bs.napr.gov.ge/GetBlob is allowed): returns text/pages/scanned/truncated; max_pages bounds PDF pages. Never called automatically; single on-demand request only, paced; treat names inside as personal data; 11-digit numbers scrubbed." + _FITR)
def fitr_attachment_text(url: str, max_pages: int | None = None) -> dict:
    return fitr.attachment_text(url, max_pages=max_pages)


@app.tool(description="National Bureau of Enforcement (nbe.gov.ge) PUBLIC NOTICES — METADATA ONLY: paginated list (10/page; live total ~6,877, last_page ~688) from /publications?id=63?locale=ka: person_name (natural-person debtor name), info (notice title text), date, pdf_url (host-locked api.nbe.gov.ge/api/nbe-pub-files/{id}). PDFs contain full name, home address and 11-digit personal number and are NEVER downloaded or parsed automatically — this tool returns the link only. A notice is not proof of debt, wrongdoing or identity; personal data, namesakes; no bulk paging. Relay the warning." + _REG)
def nbe_public_notices(page: int = 1, locale: str = "ka") -> dict:
    return nbe_notices.publications(page=page, locale=locale)


_COMCOM_REG = (" Source: Communications Commission public licence/seizure registry (registry.comcom.ge; anonymous ASP.NET WebForms, 1.5 s pacing). "
               "Licences: lic no/type (broadcaster/frequency/numbering), broadcast kind TV/radio, ownership kind private/community/cultural, "
               "subtype, holder, tax code, subject, issue date, validity, decision no+date+comcom.ge legal-act link, status; ~20 rows/page. "
               "Seizures (ყადაღა): company, prohibition text, date, applicant, letter no/date, status. Individual holder detail pages "
               "(Organisation.aspx) are COMPROMISED cloaked spam and are NEVER requested; other tabs (Permissions/Authorizations/LicOperations) "
               "currently also serve that compromised page and are not exposed. 11-digit personal numbers withheld; keep the warning.")


@app.tool(description="Communications Commission public LICENCES registry (registry.comcom.ge /Licenses.aspx): lic_type all|broadcaster|frequency|numbering (or 0..3); optional filters dict keys: lic_no, holder (substring), status (all|active|cancelled|suspended|expired; default site shows active — pass status='all' to see all), broadcast_kind (all|radio|tv), ownership_kind (all|private|community|cultural), subtype (all|general|specialized|general_specialized), category (all|broadcasting|frequency|numbering). page ≥1 (postback preserves full form state; 20 rows/page live; cached 10 min). Returns items + total/pages/source_url; compromised detail pages are never fetched." + _COMCOM_REG)
def comcom_registry_licences(lic_type: str = "all", page: int = 1,
                              filters: dict | None = None) -> dict:
    return comcom_registry.licences(lic_type=lic_type, page=page, filters=filters)


@app.tool(description="Communications Commission public SEIZURES/prohibitions registry (registry.comcom.ge /Juridical/Incasos.aspx): rows with company, prohibition text, date, applicant, letter no/date and status (e.g. მოეხსნა). 7 rows live; no pager/count label (total derived from rows); 10 min cache. Applicant fields may name natural persons — personal data; no profiles; 11-digit numbers withheld. Compromised detail pages never fetched." + _COMCOM_REG)
def comcom_registry_seizures(page: int = 1) -> dict:
    return comcom_registry.seizures(page=page)


_FISCAL = (" Source: fiscal.ge open budget data (CC BY 4.0 — attribute 'fiscal.ge' and cite licence URL). "
           "Annual data only: state expenditure 2004–2026 (2026 = approved plan) and 64 municipalities 2015–2025 (actuals); "
           "no monthly/quarterly, no individual capital projects, no procurement, no beneficiary-level data; exclusions: "
           "functional/programme codes 05/42/43/46/64. Reference data — an error/empty result is not proof of absence.")


@app.tool(description="fiscal.ge dataset catalogue + licence/attribution: dataset URLs, coverage, generatedAt/source review dates, exclusions and caveats (one small cached request; CC BY 4.0). Call before budget queries to confirm coverage/version." + _FISCAL)
def fiscal_dataset_info() -> dict:
    return fiscal.dataset_info()


@app.tool(description="fiscal.ge national state-budget expenditure (ANNUAL, 2004–2026; 2026 approved plan): filter by year (int or 'YYYY') and category text/id (14 administrative categories/functions); bounded pagination limit 1..2000 + offset. Returns rows (year, category/function, amount GEL), total, applied, available_years, licence/attribution, source_url. No quarterly/monthly or programme granularity here (use fiscal_ministries)." + _FISCAL)
def fiscal_national_expenditure(year: str | int = "", category: str = "",
                                limit: int = 200, offset: int = 0) -> dict:
    return fiscal.national_expenditure(year=year, category=category, limit=limit, offset=offset)


@app.tool(description="fiscal.ge state expenditure by MINISTRY/agency and major programme (69 series: total + 14 administrative categories + 54 programmes ≥ GEL 100m; annual 2004–2026): filters year, query (series/name substring), programme (code/id/label; major_program level only), limit 1..2000 + offset. Returns rows, summary (matched observations/series, by level, years), series metadata and source/licence." + _FISCAL)
def fiscal_ministries(year: str | int = "", query: str = "", programme: str = "",
                       limit: int = 200, offset: int = 0) -> dict:
    return fiscal.ministries(year=year, query=query, programme=programme, limit=limit, offset=offset)


@app.tool(description="fiscal.ge municipal expenditure 2015–2025 (64 municipalities + country aggregate; 11 functional categories + total; basis=actual): filters entity (name/Georgian/English/slug/id), year, category (name/id), functional_code, basis, limit 1..2000 + offset. Returns rows (year, entity, row_type, category, functional_code, amount_gel, basis, source_id), totals computed before pagination, coverage/limitations/exclusions/source URLs; amounts in GEL (numeric)." + _FISCAL)
def fiscal_municipal_expenditure(entity: str = "", year: str = "", category: str = "",
                                 functional_code: str = "", basis: str = "",
                                 limit: int = 200, offset: int = 0) -> dict:
    return fiscal.municipal_expenditure(entity=entity, year=year, category=category,
                                        functional_code=functional_code, basis=basis,
                                        limit=limit, offset=offset)


_MOF = (" Source: Ministry of Finance of Georgia (mof.ge) official municipal/functional budget XLSX sheets "
        "(anonymous; robots 404; public-information disclosure). ONE workbook per call, no bulk auto-download of all 71; "
        "values are in MOF convention thousands GEL where the worksheet note says so (unit_note/unit_verified flags report "
        "whether verified) — check before quoting an amount. Cite source_url; cached 1 h.")


@app.tool(description="MOF municipal budget file list (mof.ge FileList id=79): 71 official XLSX links (municipalities + autonomous entities, deduped thumbnail/title links, Georgian names + direct URLs); pagination does not apply (page=2 identical). No downloads. Use a name/index/url in mof_municipal_budget." + _MOF)
def mof_municipal_budget_list() -> dict:
    return mof_budget.municipal_budget_list()


@app.tool(description="One MOF municipal budget XLSX (2016–2025 actuals, 2026 plan, 2026 Jan–Sep actual): choose municipality (index, name substring, or exact URL from mof_municipal_budget_list; ambiguous names return candidates). Returns sheet/title/header rows with year+measure columns, line_items (revenues/expenditures incl. subsidies, grants, capital, liabilities; missing cells null), other_sections, unit/unit_note/unit_verified (conservative if no explicit note), download bytes and source_url. One workbook per call; 20 MB cap; no auto-download of all." + _MOF)
def mof_municipal_budget(municipality: str | int = "", url: str = "") -> dict:
    return mof_budget.municipal_budget(municipality=municipality, url=url)


@app.tool(description="MOF annual functional-classification budget file list (mof.ge FileList id=82): 6 annual XLSX files 2020–2025 with names + URLs. No downloads." + _MOF)
def mof_functional_budget_list() -> dict:
    return mof_budget.functional_budget_list()


@app.tool(description="One MOF functional-classification budget XLSX by year ('2025'..'2020'), index/name, or URL: columns (CPV-like function codes + labels) and rows by municipality/entity with values; explicit unit='thousand GEL' + unit_verified when the worksheet states it; total_row; also accepts a municipal-layout workbook with a note. One workbook per call; 20 MB cap." + _MOF)
def mof_functional_budget(year: str | int = "", url: str = "") -> dict:
    return mof_budget.functional_budget(year=year, url=url)


_NASP = (" Source: National Agency of State Property (nasp.gov.ge) — OWNER-APPROVED TIER 2 opt-in: state-enterprise list is a public "
         "Google Sheets XLSX export (link-out metadata; if Google export fails the result carries fallback_url, never a silent empty). "
         "92 rows live: ID code, state share raw + best-effort normalized fraction/percent (ambiguous values flagged), activity sphere, "
         "legal address, supervisory board yes/no, status (71 operating / 21 not operating). No Drive-folder crawl; cite source_url.")


@app.tool(description="NASP official list of enterprises with STATE SHAREHOLDING (92 live; cached 1 h): rows with number, name, 9-digit ID code, state_share_raw + state_share_fraction/percent + state_share_parse (fraction|percent|ambiguous|unclear|empty), activity_sphere, legal_address, supervisory_board/has_board, status/operating. Filters query (name substring), status (operating/active|not_operating/inactive or Georgian), has_board bool, limit (None=all; int >=1). Returns counts, matched/total_rows, truncated, sheet metadata, source_url/export_url/sheet_url, link_out_only, Tier 2 warning." + _NASP)
def nasp_soe_list(query: str = "", status: str = "", has_board: bool | None = None,
                  limit: int | None = None) -> dict:
    return nasp.list_soes(query=query, status=status, has_board=has_board, limit=limit)


@app.tool(description="NASP state-enterprise page metadata (link-out only, no crawl): Google Sheet title/id/url/export_url, Drive files and folders links, annual-reports link. Use to verify the source or fall back when the XLSX export fails." + _NASP)
def nasp_soe_sources() -> dict:
    return nasp.sources()


_RDA = (" Source: Rural Development Agency (rda.gov.ge) agricultural COOPERATIVES registry XLSX export (anonymous; 287 rows live; "
        "site banner says it runs in test mode — recheck before publishing counts). Chairperson is a natural person's name published "
        "for a legal entity: personal data — use only for a legitimate purpose, do not build profiles; 11-digit numbers withheld; "
        "Tier 2 opt-in; cite source_url.")


@app.tool(description="RDA agricultural cooperatives registry (287 live; XLSX parsed by cell reference A–M so sparse rows do not shift columns; cached 1 h): filters query, region, municipality, status (local substrings), limit (default 200; None=all). Rows: id_code (9-digit), cooperative, chairperson, region, municipality, address, activity_field, members_count, registration_date ISO, order_number, high_mountain/high_mountain_status, status, description. Returns counts (by_status/by_region/by_high_mountain), matched/total_rows, truncated, test_mode banner/note, personal_data_warning, source_url/export_url." + _RDA)
def rda_cooperatives(query: str = "", region: str = "", municipality: str = "",
                     status: str = "", limit: int | None = 200) -> dict:
    return rda.cooperatives(query=query, region=region, municipality=municipality,
                            status=status, limit=limit)


_INNOV = (" Source: innovationstatus.gov.ge (Innovation and Technology Agency status registry) — OWNER-APPROVED TIER 2 opt-in; "
          "only 21 awarded companies, no grant amounts; list is Cloudflare-fronted with Content-Signal search=yes, ai-train=no, "
          "use=reference (reference use only, no bulk/training); cite source_url; 11-digit numbers withheld.")


@app.tool(description="Innovation-status awarded companies (innovationstatus.gov.ge; 21 live; cards deduped by id): filters query (name substring) and status (Georgian or active|terminated). Items: id, name, 9-digit id_code, status, activity_field, status_assigned_date ISO, url; counts/total/duplicates_removed, content_signal_note, Tier 2 warning. Call innovation_status_company(id) for dates/territory detail (one detail request, not all 21)." + _INNOV)
def innovation_status_companies(query: str = "", status: str = "") -> dict:
    return innovation.awarded_companies(query=query, status=status)


@app.tool(description="One innovationstatus.gov.ge awarded-company detail by numeric id from innovation_status_companies (cached 1 h): name, 9-digit id_code, status_type, status_assigned_date, registry_enrolled_date, activation_date, validity_date, termination_date, territorial_area, activity_field, business_model, url; 404 → not_found; layout changes → layout_changed." + _INNOV)
def innovation_status_company(awarded_id: str) -> dict:
    return innovation.company(awarded_id)


_SANCTIONS = (" Source: official public sanctions/debarment lists cached locally (TTL 24 h): US OFAC SDN XML, UK FCDO/OFSI sanctions CSV, "
              "EU consolidated financial sanctions CSV, UN Security Council consolidated XML, World Bank ineligible firms, EBRD ineligible "
              "entities, IDB sanctioned firms. First query of a list downloads and parses the official file (UK/EU/OFAC are 30–50 MB — "
              "may take time; subsequent queries use the cache); refresh=true re-downloads only when explicitly needed. Matching: "
              "name-only hits are CANDIDATES (transliteration/namesakes/aliases); only id_confirmed (exact 9-digit registration code match) "
              "is identity-confirmed. A list hit is NOT a finding of wrongdoing; cite the source_url/source_date and relay the warning. "
              "11-digit personal numbers are withheld; excluded/restricted sources (OpenSanctions, OCCRP Aleph, ADB login, UNGM key, EU EDES) "
              "are not wrapped.")


@app.tool(description="Screen a person or company across sanctions (OFAC SDN, UK OFSI/FCDO, EU consolidated, UN Security Council) and MDB debarment (World Bank, EBRD, IDB) lists. Inputs: name OR first_name+last_name (Georgian/Latin; name_only candidate matching), id_code (9-digit registration/company code → id_confirmed where a list carries it), nationality, birth_date (YYYY-MM-DD or Year/Month/Day variants), lists (subset e.g. ['ofac_sdn','uk_sanctions','eu_sanctions','un_consolidated','wb_debarment','ebrd_ineligible','idb_sanctions'] or aliases 'sanctions'/'debarment'/'all'; default all), limit 1..200, refresh=false. Returns normalized hits [{list,list_name,category,record_id,name,aliases,entity_type,programmes,countries,nationality,ids (9-digit code kept; 11-digit scrubbed),from,to,active,indefinite,reason/grounds excerpt,source_url,source_date,match ('id_confirmed'|'name_only'),cross_debarred_lists}], cross_debarment summary groups, lists_checked/lists_failed, cache metadata and warning. Partial per-list failures do not lose other lists." + _SANCTIONS)
def sanctions_screen(name: str = "", id_code: str = "", first_name: str = "",
                     last_name: str = "", nationality: str = "", birth_date: str = "",
                     lists: list[str] | None = None, limit: int = 50,
                     refresh: bool = False) -> dict:
    return sanctions.screen(name=name, id_code=id_code, first_name=first_name, last_name=last_name,
                            nationality=nationality, birth_date=birth_date, lists=lists,
                            limit=limit, refresh=refresh)


@app.tool(description="MDB DEBARMENT check only (World Bank, EBRD, IDB): name and/or 9-digit id_code, limit 1..200, refresh=false. Returns active/expired/indefinite debarment hits with reason/grounds, dates, source_url/source_date and name_only or id_confirmed match flags, plus cross-debarment flags/groups (same normalized name on ≥2 MDB lists; e.g. Georgian cross-debarred cluster). A debarment hit is an official exclusion record, but name matches are still candidates — confirm identity/aliases before naming a local company." + _SANCTIONS)
def sanctions_debarment_check(name: str = "", id_code: str = "", limit: int = 50,
                              refresh: bool = False) -> dict:
    return sanctions.debarment(name=name, id_code=id_code, limit=limit, refresh=refresh)


@app.tool(description="Status of the local sanctions/debarment cache (NO network, no parsing): per list — cached?, downloaded_at, source date (e.g. report/publish date), record count, stale flag (TTL 24 h), endpoint URL; plus overall lists. Call this first to see whether a screen will download 30–50 MB files (UK/EU/OFAC) or is already fresh." + _SANCTIONS)
def sanctions_list_status() -> dict:
    return sanctions.list_status()


@app.tool(description="Force a conditional download + re-parse of selected sanctions/debarment lists (lists subset/aliases or None=all; default only stale? this forces). Can download 30–50 MB per large list (UK/EU/OFAC) — call only when the user explicitly wants fresh lists; returns per-list status/counts/errors; lists are cached under the Ordo state dir." + _SANCTIONS)
def sanctions_refresh(lists: list[str] | None = None) -> dict:
    return sanctions.refresh(lists=lists)


_EPROC = (" Source: the e-procurement system's guest view (tenders.procurement.gov.ge) — single on-demand lookups "
          "only, paced; call sequentially, never loop over all pages. Reference copy; data can include natural "
          "persons (keep the warning).")


@app.tool(description="Search public tenders (e-procurement system), newest first, 4 per page, exact total. Filters: number (NAT/SPA/... number), procuring_entity / supplier (name, 9/11-digit code or 'id:<org_id>' from procurement_org_find; an ambiguous name returns candidates and nothing is searched), supplier_result won|disqualified (needs supplier; 'won' = contract concluded), status (10 announced .. 50 winner identified, 100 failed, 110 not held, 120 terminated, 130 contract in preparation, 140 contract signed), contract_status (10 current, 20 fulfilled, 30 not fulfilled, 40 warranty), procedure_type (NAT, SPA, CON, CNT, MEP, DAP, TEP, GEO, DEP, GRA, PPP, B2B, NAT_SIMPLIFIED ...), cpv (8-digit codes), cpv_division (8-digit division from procurement_classifiers), donor, date_type registration|bidding|status with an INCLUSIVE date_from/date_to, amount_from/to (GEL), price_list true/false. The system has no region / city filter." + _EPROC)
def procurement_tender_search(number: str = "", procuring_entity: str = "", supplier: str = "", supplier_result: str = "",
                              status: int | None = None, contract_status: int | None = None, procedure_type: str = "",
                              cpv: str = "", cpv_division: str = "", donor: int | None = None,
                              date_type: str = "registration", date_from: str = "", date_to: str = "",
                              amount_from: float | None = None, amount_to: float | None = None,
                              price_list: bool | None = None, page: int = 1) -> dict:
    return eproc.search_tenders(number=number, procuring_entity=procuring_entity, supplier=supplier,
                                supplier_result=supplier_result, status=status, contract_status=contract_status,
                                procedure_type=procedure_type, cpv=cpv, cpv_division=cpv_division, donor=donor,
                                date_type=date_type, date_from=date_from, date_to=date_to, amount_from=amount_from,
                                amount_to=amount_to, price_list=price_list, page=page)


@app.tool(description="Main card of one tender (system id or tender number): procedure, status, procuring entity (+org_id), announcement and bidding dates, estimated value, CPV codes, delivery term, guarantee, bid step. Next: procurement_tender_bids / _documents / _results / _contract." + _EPROC)
def procurement_tender_get(tender: str) -> dict:
    return eproc.tender(tender)


@app.tool(description="Bidders of a tender with first and last offer (amount, time), number of offers and bid_id (for procurement_bid_history)." + _EPROC)
def procurement_tender_bids(tender: str) -> dict:
    return eproc.tender_bids(tender)


@app.tool(description="Every offer of one bidder in one tender (bid_id from procurement_tender_bids)." + _EPROC)
def procurement_bid_history(tender: str, bid_id: int) -> dict:
    return eproc.bid_history(tender, bid_id)


@app.tool(description="Documents the bidders uploaded to a tender (price tables, certificates ...): bidder, file URL, upload time." + _EPROC)
def procurement_tender_bidder_documents(tender: str) -> dict:
    return eproc.tender_bidder_documents(tender)


@app.tool(description="Tender documentation: the structured conditions as text (paged by offset / max_chars), attached files (technical specs, draft contract ...) and the ids of clarification Q&A threads (open with procurement_tender_qa). Contact-person lines are omitted." + _EPROC)
def procurement_tender_documents(tender: str, offset: int = 0, max_chars: int = 8000) -> dict:
    return eproc.tender_documents(tender, offset, max_chars)


@app.tool(description="One clarification question and answer of a tender's documentation (chat_id from procurement_tender_documents)." + _EPROC)
def procurement_tender_qa(tender: str, chat_id: int) -> dict:
    return eproc.tender_qa(tender, chat_id)


@app.tool(description="Tender commission results: protocols, decisions and notices (file URLs, upload time) and the disqualification / decision lines (date, bidder, decision)." + _EPROC)
def procurement_tender_results(tender: str) -> dict:
    return eproc.tender_results(tender)


@app.tool(description="Contract(s) of a tender: supplier (+org_id), contract number, amount, validity, contract date, contract file, amendments / acceptance acts / penalty letters, and the ACTUAL PAYMENTS (amount, funding source, year, quarter, date, paid %)." + _EPROC)
def procurement_tender_contract(tender: str) -> dict:
    return eproc.tender_contract(tender)


@app.tool(description="CMR register: simplified purchases and other directly reported contracts (2.8M+), newest first, 5 per page. date_from/date_to filter the CONTRACT date (inclusive). supplier = 9/11-digit code (match id_confirmed) or a name (resolved via the site's autocomplete; match name_only + identity_warning). purchase_type 11 simplified, 12 contest, 13 consolidated; contract_status 10/20/30/40; currency GEL|USD|EUR. Individual suppliers appear with supplier_personal_number (personal data)." + _EPROC)
def procurement_cmr_search(number: str = "", procuring_entity: str = "", supplier: str = "",
                           contract_status: int | None = None, purchase_type: int | None = None, cpv: str = "",
                           cpv_division: str = "", date_from: str = "", date_to: str = "",
                           amount_from: float | None = None, amount_to: float | None = None, currency: str = "",
                           page: int = 1) -> dict:
    return eproc.search_cmr(number=number, procuring_entity=procuring_entity, supplier=supplier,
                            contract_status=contract_status, purchase_type=purchase_type, cpv=cpv,
                            cpv_division=cpv_division, date_from=date_from, date_to=date_to,
                            amount_from=amount_from, amount_to=amount_to, currency=currency, page=page)


@app.tool(description="One CMR record (ssp_id from procurement_cmr_search): parties, value and its changes, value by CPV, funding, the LEGAL BASIS of the simplified purchase, contract number / date / validity, attached contract file(s)." + _EPROC)
def procurement_cmr_get(ssp_id: int) -> dict:
    return eproc.cmr(ssp_id)


@app.tool(description="Contracts signed under consolidated tenders (central purchasing body), 4 per page, with sum_contract_amounts and sum_actual_payments over the whole result. date_type registration|contract, inclusive dates." + _EPROC)
def procurement_con_search(tender_number: str = "", registration_number: str = "", procuring_entity: str = "",
                           supplier: str = "", contract_status: int | None = None, cpv: str = "",
                           cpv_division: str = "", date_type: str = "contract", date_from: str = "",
                           date_to: str = "", amount_from: float | None = None, amount_to: float | None = None,
                           page: int = 1) -> dict:
    return eproc.search_con(tender_number=tender_number, registration_number=registration_number,
                            procuring_entity=procuring_entity, supplier=supplier, contract_status=contract_status,
                            cpv=cpv, cpv_division=cpv_division, date_type=date_type, date_from=date_from,
                            date_to=date_to, amount_from=amount_from, amount_to=amount_to, page=page)


@app.tool(description="One consolidated-tender contract (con_agr_id from procurement_con_search): parties, numbers, dates, value, CPV, funding, documents, payments." + _EPROC)
def procurement_con_get(con_agr_id: int) -> dict:
    return eproc.con_contract(con_agr_id)


@app.tool(description="Requests to the Procurement Agency for CONSENT to a simplified purchase (emergency, exclusive right, events of state importance ...) and the Agency's answer, newest first, 5 per page. status 20..180 (50 consent, 100 refusal, 130 published ...), basis 100 exclusive right, 200 emergency, 300 post-emergency, 400 quality, 500 events, 600 amendment; dates inclusive." + _EPROC)
def procurement_smp_search(number: str = "", status: int | None = None, procuring_entity: str = "", supplier: str = "",
                           basis: int | None = None, cpv: str = "", cpv_division: str = "", date_from: str = "",
                           date_to: str = "", amount_from: float | None = None, amount_to: float | None = None,
                           currency: str = "", page: int = 1) -> dict:
    return eproc.search_smp(number=number, status=status, procuring_entity=procuring_entity, supplier=supplier,
                            basis=basis, cpv=cpv, cpv_division=cpv_division, date_from=date_from, date_to=date_to,
                            amount_from=amount_from, amount_to=amount_to, currency=currency, page=page)


@app.tool(description="One simplified-purchase consent request (smp_id): entity, legal basis, value, CPV, the justification questionnaire, attached files (government orders, invoices, specs) and the comments / Agency answer." + _EPROC)
def procurement_smp_get(smp_id: int) -> dict:
    return eproc.smp(smp_id)


@app.tool(description="Annual procurement plans (ePLAN), 10 per page: year, entity, total, plan number, status. status / funding / method codes: procurement_classifiers('plans'). No date filter (broken on the site; use year)." + _EPROC)
def procurement_plan_search(number: str = "", procuring_entity: str = "", year: int | None = None,
                            status: int | None = None, funding: int | None = None, method: int | None = None,
                            cpv: str = "", cpv_division: str = "", amount_from: float | None = None,
                            amount_to: float | None = None, multiyear: bool = False, page: int = 1) -> dict:
    return eproc.search_plans(number=number, procuring_entity=procuring_entity, year=year, status=status,
                              funding=funding, method=method, cpv=cpv, cpv_division=cpv_division,
                              amount_from=amount_from, amount_to=amount_to, multiyear=multiyear, page=page)


@app.tool(description="Every line of one annual procurement plan (plan_id): CPV, estimated value, procurement method, quarters, basis, funding, flags, times." + _EPROC)
def procurement_plan_get(plan_id: int) -> dict:
    return eproc.plan(plan_id)


@app.tool(description="Market-research notices (MRS) of the e-procurement system, newest first, 5 per page. procedure 1 simplified purchase (default), 2 electronic procurement, 3 other; date_type registration|bidding|status, inclusive dates." + _EPROC)
def procurement_market_research_search(number: str = "", procedure: int = 1, procuring_entity: str = "",
                                       status: int | None = None, cpv: str = "", cpv_division: str = "",
                                       date_type: str = "registration", date_from: str = "", date_to: str = "",
                                       page: int = 1) -> dict:
    return eproc.search_market_research(number=number, procedure=procedure, procuring_entity=procuring_entity,
                                        status=status, cpv=cpv, cpv_division=cpv_division, date_type=date_type,
                                        date_from=date_from, date_to=date_to, page=page)


@app.tool(description="One market-research notice (qep_id): procedure, dates, status, entity, object description, value, delivery term, CPV, files." + _EPROC)
def procurement_market_research_get(qep_id: int) -> dict:
    return eproc.market_research(qep_id)


@app.tool(description="Find organisations registered in the e-procurement system by name (>= 3 chars) or 9/11-digit code: org_id (use as 'id:<org_id>' in other filters), name, code, match. role supplier | procuring_entity. At most 50 names." + _EPROC)
def procurement_org_find(query: str, role: str = "supplier") -> dict:
    return eproc.find_organizations(query, role)


@app.tool(description="Profile of a supplier or procuring entity (org_id): legal form, name, code, country, city, address, website, registered CPV areas. Phones, e-mails and contact persons are omitted." + _EPROC)
def procurement_org_profile(org_id: int) -> dict:
    return eproc.org_profile(org_id)


@app.tool(description="CPV codes by a Georgian word (>= 3 chars): code, name, level, leaf. Codes go into the cpv filters of the procurement search tools." + _EPROC)
def procurement_cpv_search(query: str) -> dict:
    return eproc.cpv_search(query)


@app.tool(description="Option lists of a procurement search form: module tenders | market_research | cmr | con | smp | plans -> {field: [{value, label}]} and the 273 CPV divisions (cpv_division values)." + _EPROC)
def procurement_classifiers(module: str = "tenders") -> dict:
    return eproc.classifiers(module)


@app.tool(description="The last 5 tender status changes system-wide." + _EPROC)
def procurement_latest_events() -> dict:
    return eproc.latest_events()


@app.tool(description="Roster of arbitrators of the Georgian International Arbitration Centre (GIAC, ~94): name search (Latin script, any order, diacritic-insensitive; match name_only) → name and CV PDF link (read with pdf_get_text). This is one institution's roster — Georgia has no central register of arbitrators." + _REG)
def registry_arbitrator_search(name: str = "", limit: int = 200) -> dict:
    return arbitrators.search(name, limit)


@app.tool(description="Revenue Service (rs.ge) special-status lists: list_key = company_status (international company status), charity, gambling_permits, mountain_region, authorized_exporters, aeo (authorized economic operators), pharma, tax_privileges. Filter by 9-digit id_code and/or name words. NOT the VAT-payer / taxpayer / tax-debt check — that service is reCAPTCHA-protected and is not available; absence from a list only means the company holds no such special status. Rows of individuals are returned without their name and personal number. Call with list_key='' for descriptions." + _REG)
def rs_status_lists(list_key: str = "", id_code: str = "", name: str = "", page: int = 1, limit: int = 50) -> dict:
    if not list_key:
        return rs_lists.lists()
    return rs_lists.search(list_key, id_code, name, page, limit)


# ── companyinfo.ge + Geostat business register (registries_api.py) ──

@app.tool(description="companyinfo.ge (Transparency International Georgia, monthly mirror of the NAPR business registry; ~1.30M companies): ADVANCED company search — all filters optional and combinable (filter-only works): name (substring), id_code (9-digit; NBSP duplicates deduped), address (address fragment), email, legal_form ('1'..'10'; 1 = individual entrepreneur, whose rows are excluded by robots policy), status (live Georgian status text pass-through; aliases registered | liquidated | active map to რეგისტრირებულია | ლიკვიდირებულია | აქტიური; 23 statuses exist, e.g. რეორგანიზებულია), registered_after / registered_before (YYYY-MM-DD), page. 25 rows/page; returns totalItems/currentPage plus items with company_id, id_code, name, address, legal_form, registered, flags (sanctions, indirectSanctionPersons, procurementBlacklist, procurementWarningList, dataDeclarations, officialAffiliationPersons, privatization, directPrivatization, miningLicenses, constructionPermits, financialReports, beneficiaries [state-programme beneficiaries, NOT beneficial owners], manufacturedInGeorgia, businessRegistry). Individual entrepreneurs and robots-disallowed company ids are excluded. Individual entrepreneurs are excluded (site robots.txt)." + _REG)
def companyinfo_company_search(name: str = "", id_code: str = "", status: str = "", page: int = 1,
                               address: str = "", email: str = "", legal_form: str = "",
                               registered_after: str = "", registered_before: str = "") -> dict:
    return companyinfo.search_companies(name=name, id_code=id_code, status=status, page=page,
                                        address=address, email=email, legal_form=legal_form,
                                        registered_after=registered_after, registered_before=registered_before)


@app.tool(description="companyinfo.ge full company card by identification code (or company_id): status/company_status, form, address, email, CURRENT directors/partners with roles, shares and nationality, role history newest first — up to history_limit CURRENT and up to history_limit FORMER distinct person+role entries with totals (role_history_total, _current_distinct, _former_distinct, _truncated) and per-row flags (data_declarations, sanction_persons, indirect_sanction_persons, person_nationality) — shareholders (legacy shape passed through), companies it owns (`owns`, owns_total/owns_truncated), reorganisations, business_registry (size/activity/NACE), sanctions, procurement black/warning list, linked officials and their asset declarations, mining licences, construction permits, privatization_count / direct_privatization_count (+ privatization/direct_privatization lists when present), beneficiaries (state-programme beneficiaries — NOT beneficial owners), manufactured_in_georgia, financial_reports (years + files with file_id/pdf_url — /reportal report PDFs allowed, /uploads/ robots disallowed and scrubbed). found=false for an unknown code/id. 11-digit personal numbers are NEVER returned (withheld); cross-check identities in registry_liens, registry_movable_pledges, companyinfo_people_search." + _REG)
def companyinfo_company(id_code: str = "", company_id: int = 0, history_limit: int = 40) -> dict:
    return companyinfo.company(id_code=id_code, company_id=company_id, history_limit=history_limit)


@app.tool(description="companyinfo.ge people search — persons registered as directors/partners/founders, by name (single word or full name substring; match name_only), personal number (match id_confirmed), nationality, or address fragment (the address filter is sent upstream; the home address is never returned). Every filter is optional; 25 rows/page. Items include id, name, flags (dataDeclarations, sanctionPersons, indirectSanctionPersons), comp_count, legal_form, company_id; candidate_identities counts distinct personal numbers among hits and namesakes lists repeated names. Pick the right person by number and roles before attributing anything, then cross-check in registry_company_participations, registry_liens, registry_lien_applications, registry_movable_pledges, registry_property_applications, registry_company_applicants." + _REG)
def companyinfo_people_search(name: str = "", id_number: str = "", page: int = 1,
                              address: str = "", nationality: str = "") -> dict:
    return companyinfo.search_people(name=name, id_number=id_number, page=page,
                                     address=address, nationality=nationality)


@app.tool(description="companyinfo.ge person card by person_id (from companyinfo_people_search, companyinfo_lookup or companyinfo_company): business roles only — companies (current and former, with counts), role, date, ownership, sanctions, asset declarations, person_legal_form/company_id when published, full row flags. Home address is withheld; 11-digit personal numbers are never returned; found=false for an unknown id." + _REG)
def companyinfo_person(person_id: int) -> dict:
    return companyinfo.person(person_id)


@app.tool(description="companyinfo.ge graph TYPESEARCH (min 3 characters; up to 10 rows, not paginated): kind='company' finds companies by name fragment or 9-digit ID code → [{id, name, id_code}]; kind='person' finds people by name fragment → [{id, name, id_number (11-digit values withheld with id_number_withheld=true), nationality}]. Use the numeric `id` in companyinfo_graph / companyinfo_company / companyinfo_person." + _REG)
def companyinfo_lookup(query: str, kind: str = "company") -> dict:
    return companyinfo.entity_lookup(query=query, kind=kind)


@app.tool(description="companyinfo.ge CONNECTIONS GRAPH (the site's home-network tool): up to 5 company_ids and/or 5 person_ids seeds, relationship level 1..4, returns merged nodes {id,label,idCode,group ('company'|'user'),legalForm,status,hasPrivatization,hasDirectPrivatization} and edges {from,to,is_new (raw '0'/'1'),is_new_bool}, capped by max_nodes/max_edges with truncated flags; one /relationship-graph request per seed (paced) then one /graph-card-flags request for node badges when include_flags=true (flags map: companies/people -> booleans, people_nationalities). Level 3-4 can be large; HTTP 500 is a structured error, not an empty graph. Node idCode values are raw site data (can include 11-digit personal ids — do not republish them); cite source_url https://www.companyinfo.ge/ka and verify identities before attributing." + _REG)
def companyinfo_graph(company_ids: list[int] | None = None, person_ids: list[int] | None = None,
                      level: int = 1, max_nodes: int = 200, max_edges: int = 500,
                      include_flags: bool = True) -> dict:
    def _ids(v):
        if v is None:
            return []
        if isinstance(v, (int, str)):
            v = [v]
        out = []
        for x in v:
            try:
                n = int(str(x).strip())
            except (TypeError, ValueError):
                return None
            if n > 0 and n not in out:
                out.append(n)
        return out
    cids, pids = _ids(company_ids), _ids(person_ids)
    if cids is None or pids is None:
        return {"error": "company_ids/person_ids must be positive integer ids", "error_code": "bad_input"}
    if not cids and not pids:
        return {"error": "give at least one company_ids or person_ids seed", "error_code": "bad_input"}
    if len(cids) > 5 or len(pids) > 5:
        return {"error": "companyinfo_graph accepts at most 5 company_ids and 5 person_ids seeds", "error_code": "bad_input"}
    nodes, edges, truncated = {}, {}, False
    seeds = []
    for kind, vals in (("company", cids), ("person", pids)):
        for sid in vals:
            kw = {"company_id": sid} if kind == "company" else {"person_id": sid}
            res = companyinfo.relationship_graph(level=level, max_nodes=max_nodes, max_edges=max_edges, **kw)
            if "error" in res:
                return res
            seeds.append({"kind": kind, "id": sid})
            truncated = truncated or bool(res.get("truncated"))
            for n in res.get("nodes") or []:
                if isinstance(n, dict) and n.get("id") is not None:
                    nodes[str(n["id"])] = n
            for e in res.get("edges") or []:
                if isinstance(e, dict):
                    key = (str(e.get("from")), str(e.get("to")), str(e.get("is_new")))
                    edges[key] = e
    node_list = list(nodes.values())[:max_nodes]
    edge_list = list(edges.values())[:max_edges]
    truncated = truncated or len(nodes) > max_nodes or len(edges) > max_edges
    out = {"nodes": node_list, "edges": edge_list, "nodes_count": len(node_list), "edges_count": len(edge_list),
           "nodes_total": len(nodes), "edges_total": len(edges), "truncated": truncated, "seeds": seeds,
           "level": level, "source_url": "https://www.companyinfo.ge/ka",
           "note": "connections are the site's raw relation graph (level 1-4); not proof of present control or ownership"}
    if include_flags and node_list:
        cflag, pflag = [], []
        for n in node_list:
            try:
                nid = int(str(n.get("id")).strip())
            except (TypeError, ValueError):
                continue
            (cflag if str(n.get("group") or "") == "company" else pflag).append(nid)
        flags = companyinfo.graph_card_flags(company_ids=cflag[:200] or None, person_ids=pflag[:200] or None)
        out["flags"] = flags if "error" not in flags else {"error": flags.get("error"), "error_code": flags.get("error_code")}
    return out


@app.tool(description="companyinfo.ge DATASET METADATA + freshness: update_date/data_as_of, corporation_amount (~1.30M), person_amount (~346k), nationalities; include_countries=true also returns the 268 country names used for the nationality filter (one extra request). No parameters needed otherwise." + _REG)
def companyinfo_meta(include_countries: bool = False) -> dict:
    meta = companyinfo.metadata()
    if "error" in meta:
        return meta
    out = dict(meta)
    if include_countries:
        countries = companyinfo.countries()
        if "error" in countries:
            out["countries_error"] = countries
        else:
            out["countries"] = countries.get("countries")
    return out


@app.tool(description="Geostat statistical business register (br.geostat.ge, ~1.16M entities): search/filter by name (phrase substring), identification code, NACE rev.2 activity code without the section letter ('64.19', prefix match) or a bare section letter ('K'), region code ('11' = Tbilisi — geostat_regions), legal_form_id and ownership_type (geostat_legal_forms), size (small/medium/large — unknown size cannot be filtered), active=true (inactive entities cannot be listed), head_name / partner_name (director / partner name substring — person search, match name_only). Returns total, last_page, activity, size, legal and actual address, director, registration date. Cite 'საქსტატი'." + _REG)
def geostat_search(name: str = "", id_code: str = "", activity_code: str = "", region_code: str = "",
                   legal_form_id: int = 0, size: str = "", active: bool | None = None,
                   page: int = 1, limit: int = 20, head_name: str = "", partner_name: str = "",
                   ownership_type: int = 0) -> dict:
    return geostat.search(name, id_code, activity_code, region_code, legal_form_id, size, active, page, limit,
                          head_name=head_name, partner_name=partner_name, ownership_type=ownership_type)


@app.tool(description="Geostat business register entity by identification code: activity, size, ownership, legal + actual address, director, dates, director history (representatives, newest first, up to representatives_limit, with representatives_total), dated name and address history. Statistical register — NAPR is the legal one. Cite 'საქსტატი'." + _REG)
def geostat_company(id_code: str, representatives_limit: int = 100) -> dict:
    return geostat.company(id_code, representatives_limit)


@app.tool(description="Find NACE rev.2 activity codes in the Geostat dictionary by Georgian keyword or code prefix (e.g. 'ბანკ', '64.19', 'K64') — for geostat_search filters.")
def geostat_activity_codes(query: str, limit: int = 20) -> dict:
    return geostat.activity_codes(query, limit)


@app.tool(description="Geostat region codes for geostat_search (e.g. '11' = Tbilisi, '15' = Adjara).")
def geostat_regions() -> dict:
    return geostat.regions()


@app.tool(description="Geostat lookup lists for geostat_search: legal-form ids (legal_form_id), ownership-type ids (ownership_type: private local / private foreign / state / municipal / mixed) and size classes.")
def geostat_legal_forms() -> dict:
    return geostat.legal_forms()


# ── Sakpatenti: trademarks, patents, designs (ip_api.py) ─────

@app.tool(description="""Georgian trademark register (Sakpatenti / საქპატენტი). Search by owner (holder/applicant name text), name (the mark's word element), number (registration number) or application_number ('132253/3'); match: contains | identical | fuzzy. Number searches are always exact.

20 rows per page; one call is one page. Rows give application/registration number, dates, expiry, status, owner, Nice classes, image and detail_url. The mark text itself comes from ip_get_record.

The register can lag: confirm status in an official Sakpatenti extract. Owner names match as text (match:'name_only'). Single lookups only; do not loop over many queries (Sakpatenti's robots.txt disallows automated access to the search path).""")
def ip_trademark_search(owner: str = "", name: str = "", number: str = "",
                        application_number: str = "", page: int = 1,
                        match: str = "contains") -> dict:
    return sakpatenti.search_trademarks(owner=owner, name=name, number=number,
                                        application_number=application_number,
                                        page=page, match=match)


@app.tool(description="Georgian patents and utility models (Sakpatenti). Search by owner (applicant/holder text), name (invention title), number (patent number, e.g. 'P 2015 6377 B') or application_number (case number). 20 rows per page. CAUTION: Georgian-script searches of the patent register often return 0 even when patents exist. 0 is not proof of absence; try the Latin-script owner name or the number. Same warnings and single-lookup rule as ip_trademark_search.")
def ip_patent_search(owner: str = "", name: str = "", number: str = "",
                     application_number: str = "", page: int = 1,
                     match: str = "contains") -> dict:
    return sakpatenti.search_patents(owner=owner, name=name, number=number,
                                     application_number=application_number,
                                     page=page, match=match)


@app.tool(description="Georgian industrial designs (Sakpatenti). Search by owner, name (design title), number (registration number) or application_number ('1505/4-001'). 20 rows per page; rows include Locarno class, dates, status and image. Same warnings and single-lookup rule as ip_trademark_search.")
def ip_design_search(owner: str = "", name: str = "", number: str = "",
                     application_number: str = "", page: int = 1,
                     match: str = "contains") -> dict:
    return sakpatenti.search_designs(owner=owner, name=name, number=number,
                                     application_number=application_number,
                                     page=page, match=match)


@app.tool(description="Full Sakpatenti record. kind: trademark | patent | design; id: the record id from a search row (record_id, e.g. '132253' or '132253/3'). Returns status, title/mark text, application/registration/expiry dates, owner/applicant, representative, classes (Nice/IPC/Locarno) and image URLs. Inventor and designer names and private addresses are omitted ('omitted_personal_data'). Single on-demand lookup (Sakpatenti's robots.txt disallows bulk automated access).")
def ip_get_record(kind: str, id: str) -> dict:
    return sakpatenti.get_record(kind, id)


# ── PDF documents (pdf_text.py) ──────────────────────────────

@app.tool(description="""Extract text from a PDF found on official Georgian sites: supremecourt.ge, info.parliament.ge, ecd.court.ge, matsne, agencies, regulators, the State Audit Office and others. Only public http(s) URLs are accepted; private and internal addresses are refused.

Converts legacy Georgian fonts (AcadNusx/LitNusx…) to Unicode.

Reports problem PDFs:
- Scanned/image-only pages are flagged (no OCR).
- Unreadable PDFs whose fonts have no Unicode mapping (e.g. some Supreme Court 'ABA' publications) return unreadable: true, text withheld, and a warning. Tell the user the PDF must be read directly; never quote junk.

Paging:
- Use offset_chars / max_chars.
- pages_truncated is true when max_pages cut the document.
- text_truncated is true when either max_pages or max_chars cut the text.""")
def pdf_get_text(url: str, max_pages: int = 30, offset_chars: int = 0,
                 max_chars: int = 50000) -> dict:
    return extract_pdf_text(url, max_pages=max_pages or None,
                            offset_chars=max(0, offset_chars), max_chars=max(0, max_chars))


@app.tool(description="Find a phrase in a PDF; returns page numbers and surrounding passages. Tolerates line breaks, hyphenation, quote styles and legacy fonts; falls back to fuzzy matching for quotes of 10+ characters. Only public http(s) URLs are accepted. For an unreadable (glyph-encoded) PDF it returns unreadable: true with total: null and an error. That is NOT '0 hits'.")
def pdf_search(url: str, query: str, max_results: int = 10) -> dict:
    return search_pdf(url, query, max_results=max_results)


# ── Supreme Court analytical materials ───────────────────────

@app.tool(description="List Supreme Court analytical-material categories with authority levels: practice generalizations, recommendations (civil/admin/criminal/magistrate), important explanations (განმარტებები №1-100), decision collections (digest_*), research, human-rights centre, ECHR translations, international acts, 'Justice and Law' journal.")
def supreme_practice_categories() -> dict:
    return supreme_practice.list_categories()


@app.tool(description="""List the materials (mostly PDFs) of one Supreme Court analytics category, optionally filtered by title text and year. Analytical guidance is authority_level 4 and NOT binding - the Grand Chamber (5) prevails; cite the underlying decision. Read PDFs with pdf_get_text.

Items carry available: null, meaning the link was NOT checked. Many early-year (2000-2007) collection PDFs are dead upstream; check one with supreme_practice_get(url, verify=true) before citing it.

Some PDFs exist only on old.supremecourt.ge. Their url keeps that host, and alt_url gives the other host.

With year, items without a year are not matched; skipped_undated says how many were skipped.""")
def supreme_practice_list(category: str, query: str = "", year: int | None = None,
                          limit: int = 50) -> dict:
    return supreme_practice.list_materials(category, query=query, year=year, limit=limit)


@app.tool(description="Search titles of Supreme Court generalizations, recommendations, explanations, research and ECHR translations (sorted by authority, then year). Pass categories=['journal'] or ['digest_civil'] to search those too. An empty query returns an error.")
def supreme_practice_search(query: str, categories: list[str] | None = None,
                            limit: int = 30) -> dict:
    return supreme_practice.search_materials(query, categories=categories, limit=limit)


@app.tool(description="""Get a Supreme Court analytics material: an HTML page, a journal issue's table of contents, or the journal archive index (type 'journal_index').

For PDFs it returns the URL to pass to pdf_get_text. verify=true probes the PDF on www and old.supremecourt.ge and returns:
- available true/false;
- resolved_url, the host that works;
- 'dead link on both hosts' when neither has it.

Only supremecourt.ge URLs are accepted.""")
def supreme_practice_get(url: str, max_chars: int = 20000, verify: bool = False) -> dict:
    return supreme_practice.get_material(url, max_chars=max_chars, verify=verify)


# ── Administrative bodies (authority_level 1) ────────────────

@app.tool(description="Search decisions of the Ministry of Finance Dispute Resolution Council (2nd-stage tax appeals; ~4,800 decisions, full text, decided 2018→, most from 2022→). date_from/date_to (YYYY-MM-DD, inclusive) filter the DECISION date; published_from/published_to filter the date the decision was uploaded to InfoHub (the 2016-2021 archive was bulk-uploaded in 2022-23, so use date_from/date_to for 'decided in year X'). Results are ordered by upload date, newest first. query: Georgian text; several words are matched as one exact phrase. number: exact decision number such as '104738/1/2026'. outcome: 1 upheld, 2 rejected, 3 partly upheld, 4 left without consideration, 5 procedural ruling 'on the complaint' (search rows carry outcome=None; tax_dispute_get fills it). Returns total (exact), has_more, complete.")
def tax_dispute_search(query: str = "", page: int = 1, page_size: int = 20, number: str = "",
                       date_from: str = "", date_to: str = "", outcome: int | None = None,
                       published_from: str = "", published_to: str = "") -> dict:
    return tax_disputes.search(query, page=page, page_size=page_size, number=number,
                               date_from=date_from, date_to=date_to, outcome=outcome,
                               published_from=published_from, published_to=published_to)


@app.tool(description="Full text of one MoF Dispute Resolution Council decision: facts, reasoning, cited Tax Code articles, outcome, the dispute chain (Revenue Service → MoF) and a PDF link. decision_id: numeric id, GUID or infohub.rs.ge URL from tax_dispute_search. Returns an error (not found / wrong_type) if the id is not a MoF council decision — use rs_dispute_get for Revenue Service orders.")
def tax_dispute_get(decision_id: str) -> dict:
    return tax_disputes.get_decision(decision_id)


@app.tool(description="Search Revenue Service dispute-council orders (1st-stage tax/customs disputes; ~6,800 orders, full text, decided 2016→). Same parameters and date semantics as tax_dispute_search: date_from/date_to = decision date, published_from/published_to = InfoHub upload date. RS order numbers are reused across years — check the date.")
def rs_dispute_search(query: str = "", page: int = 1, page_size: int = 20, number: str = "",
                      date_from: str = "", date_to: str = "", outcome: int | None = None,
                      published_from: str = "", published_to: str = "") -> dict:
    return rs_disputes.search(query, page=page, page_size=page_size, number=number,
                              date_from=date_from, date_to=date_to, outcome=outcome,
                              published_from=published_from, published_to=published_to)


@app.tool(description="Full text of one Revenue Service dispute-council order (id, GUID or URL from rs_dispute_search). Returns an error if the id is a MoF council decision (use tax_dispute_get) or another document type.")
def rs_dispute_get(decision_id: str) -> dict:
    return rs_disputes.get_decision(decision_id)


@app.tool(description="Search tax guidance and tax-related acts on the Revenue Service InfoHub. doc_type: public_decision (Minister of Finance public rulings — official, binding on the tax authority), situational_guide (Revenue Service situational guides, ~630), methodological_guidance (RS methodological guidance + procedural manuals), individual_act (all individual administrative acts on InfoHub, ~325), subordinate_act (government resolutions, ministerial orders and their amendments, ~1,450), international_agreement (conventions and interstate/intergovernmental/interagency agreements incl. double-taxation treaties, ~130), municipal_resolution (municipal council resolutions on property tax and gaming business), municipal_property_tax (only the property-tax resolutions), legislative_act (laws as filed on InfoHub — matsne is authoritative), constitutional_court (12 tax judgments), cjeu (13 CJEU judgments), tax_court_decision (court decisions in tax cases curated by RS, ~200), all_disputes (Revenue Service + MoF council dispute decisions), disputes_and_court_decisions (all_disputes + tax_court_decision). date_from/date_to: act date (YYYY-MM-DD, inclusive). Advance/individual tax rulings are not public.")
def tax_guidance_search(query: str = "", doc_type: str = "public_decision", page: int = 1,
                        page_size: int = 20, date_from: str = "", date_to: str = "",
                        number: str = "") -> dict:
    return tax_guidance.search(query, page=page, page_size=page_size, doc_type=doc_type,
                               date_from=date_from, date_to=date_to, number=number)


@app.tool(description="Full text of any InfoHub document (public ruling, situational guide, methodological guidance, treaty, municipal resolution, tax court decision, dispute decision) with attachments and a PDF link.")
def tax_guidance_get(document_id: str) -> dict:
    return tax_guidance.get_decision(document_id)


@app.tool(description="Decisions of the Competition and Consumer Protection Agency (gcca.gov.ge), newest first. category: dominance, agreements, state_bodies, unfair_competition, mergers, state_aid, consumer (consumer-rights decisions, ~650 — the largest set), market_monitoring, antidumping; omit for all. query matches title + summary text and crawls EVERY page of the selected categories (a first query over all categories takes ~1 minute; later ones are cached). total is exact; per_category gives counts; truncated=true only if you set max_pages. Decisions are PDFs — pass pdf_url to pdf_get_text. A few decisions have no document on the site (pdf_url null, note says so).")
def competition_search(query: str = "", category: str | None = None, page: int = 1,
                       page_size: int = 20, max_pages: int | None = None) -> dict:
    return competition.search(query, page=page, category=category, page_size=page_size,
                              max_pages=max_pages)


@app.tool(description="Metadata and PDF link of one Competition Agency decision (id from competition_search, e.g. 'consumer:php537Lai', or its PDF URL). Text: pass pdf_url to pdf_get_text.")
def competition_get(decision_id: str) -> dict:
    return competition.get_decision(decision_id)


@app.tool(description="Public Defender (ombudsman) acts — advisory, NOT binding. section: recommendations, proposals, general_proposals, amicus_curiae (amicus curiae opinions filed with the Constitutional and common courts), special_reports, annual_reports (reports to Parliament); omit for all. query matches title + teaser and crawls up to max_pages listing pages per listing (12 items each; recommendations ≈ 23 pages). complete=true means every page was read and total is exact; truncated=true means max_pages stopped the crawl (raise it). Browsing without a query reads only the pages needed, so total is null.")
def ombudsman_search(query: str = "", section: str | None = None, page: int = 1,
                     max_pages: int = 30) -> dict:
    return ombudsman.search(query, page=page, section=section, max_pages=max_pages)


@app.tool(description="Text and attachments (PDF/DOCX) of one Public Defender act. Pass the url from ombudsman_search — a bare slug works but its section/type is only known if it was listed earlier in this session.")
def ombudsman_get(url: str) -> dict:
    return ombudsman.get_decision(url)


@app.tool(description="Public-procurement Dispute Resolution Council complaints and decisions (2011→, 50 per page, newest first). query: complaint no. (DIS…/DET…), tender no. (NAT…/SPA…) or an organisation name — a name is tried as procuring entity and, if it is unknown or has no complaints, as complainant (resolved_as says which). procuring_entity / complainant: organisation name, 9/11-digit identification code, or 'id:<n>'. If a name matches several organisations NOTHING is searched: the result has ambiguous=true and candidates — repeat with 'id:<n>' of the right one. status: 40 inadmissible, 50 pending, 60 upheld, 70 rejected, 80 partly upheld, 90 withdrawn, 95 not considered. Dates YYYY-MM-DD or DD.MM.YYYY (complaint date). simplified=true: complaints about simplified procurement / agreements. Result gives total_pages and has_more (no row count).")
def procurement_dispute_search(query: str = "", page: int = 1, status: int | None = None,
                               date_from: str = "", date_to: str = "", procuring_entity: str = "",
                               complainant: str = "", tender_number: str = "",
                               complaint_number: str = "", simplified: bool = False) -> dict:
    return procurement.search(query, page=page, status=status, date_from=date_from, date_to=date_to,
                              procuring_entity=procuring_entity, complainant=complainant,
                              tender_number=tender_number, complaint_number=complaint_number,
                              simplified=simplified)


@app.tool(description="One procurement complaint with the council's decision documents (PDF links) and the tender link. decision_id as returned by procurement_dispute_search ('65720:1'). Unknown ids return 'not found'.")
def procurement_dispute_get(decision_id: str) -> dict:
    return procurement.get_decision(decision_id)


@app.tool(description="Bar Association (GBA) ethics decisions on lawyers and the Supreme Court Disciplinary Chamber's rulings on them (anonymised PDFs), newest first. category: procedural_refusal, procedural_termination, review_warning, review_recommendation, review_acquittal, review_termination, plenary_warning, plenary_recommendation, plenary_acquittal, plenary_suspension, plenary_disbarment, plenary_termination, supreme_court (Supreme Court Disciplinary Chamber, authority_level 4, final), recommendations_written / recommendations_hotline / recommendations (the Ethics Commission's non-binding interpretive recommendations); omit for every disciplinary decision listing (Ethics Commission + Supreme Court). query matches case numbers ('077/25', 'დს-შ/02-26') across every page of those listings. total is exact; truncated=true only if you set max_pages. Browsing one category: page = the site's page (8 per page). Text: pass pdf_url to pdf_get_text.")
def bar_ethics_search(category: str | None = None, query: str = "", page: int = 1,
                      max_pages: int | None = None) -> dict:
    return bar_ethics.search(query, page=page, category=category, max_pages=max_pages)


# ── Regulators (authority_level 1) ───────────────────────────

@app.tool(description="Communications Commission (ComCom, comcom.ge) acts, newest first: section solutions (decisions, ~18,800 since 2000: licensing, numbering, spectrum, market analysis, disputes, sanctions), resolutions (~185 normative resolutions), commands (~360 orders, to 2018). query = words in the TITLE; full_text = words in the body; number e.g. 'გ-25-11 / 56'; date_from/date_to YYYY-MM-DD (adoption date, inclusive). page_size ≤ 50. total is exact. The site is slow (3-4 s per page).")
def comcom_search(query: str = "", section: str = "solutions", page: int = 1, page_size: int = 20,
                  date_from: str = "", date_to: str = "", full_text: str = "", number: str = "") -> dict:
    return comcom.search(query, page=page, page_size=page_size, date_from=date_from, date_to=date_to,
                         section=section, full_text=full_text, number=number)


@app.tool(description="Full text, number, adoption/publication date and PDF of one ComCom act (id from comcom_search, e.g. 'solutions/2025--25-11-56', or its URL).")
def comcom_get(decision_id: str) -> dict:
    return comcom.get_decision(decision_id)


@app.tool(description="National Bank of Georgia normative/legal acts in force (~330: banking, payment, insurance-adjacent, VASP, AML rules). query: keyword; category: category slug, e.g. 'string' (banking supervision) or 'vasps' (an unknown slug simply returns 0); recipient: recipient slug; status: acting (default) or standby; date_from/date_to YYYY-MM-DD (act date). Acts are PDF/DOCX — pass pdf_url to pdf_get_text. total is exact.")
def nbg_legal_acts_search(query: str = "", page: int = 1, page_size: int = 20, date_from: str = "",
                          date_to: str = "", category: str = "", recipient: str = "",
                          status: str = "acting") -> dict:
    return nbg_acts.search(query, page=page, page_size=page_size, date_from=date_from, date_to=date_to,
                           category=category, recipient=recipient, status=status)


@app.tool(description="National Bank of Georgia enforcement against supervised entities. source='aml': AML/CFT sanctions (fines on banks, exchange bureaus, MFOs, brokers, payment providers; ~580 since 2020; query, year, institution slug, date_from/date_to). source='measures': individual supervisory measures published since 2025 (monetary fines for banking, consumer-protection, credit-bureau and securities breaches; area = banking | consumer | credit_bureau | securities; query matches the entity name). Newest first; total exact unless truncated=true (narrow the date range).")
def nbg_sanctions_search(query: str = "", source: str = "aml", page: int = 1, page_size: int = 20,
                         date_from: str = "", date_to: str = "", year: str = "",
                         institution: str = "", area: str = "") -> dict:
    if source == "aml":
        return nbg_sanctions.search(query, page=page, page_size=page_size, date_from=date_from,
                                    date_to=date_to, year=year, institution=institution)
    if source == "measures":
        return nbg_measures.search(query, page=page, page_size=page_size, date_from=date_from,
                                   date_to=date_to, area=area)
    return {"error": "source must be 'aml' or 'measures'"}


@app.tool(description="One NBG sanction: an AML/CFT sanction slug (text of the decision + PDF) or a supervisory-measure PDF URL from nbg_sanctions_search. with_text=true extracts the PDF text of a supervisory measure (slower).")
def nbg_sanction_get(decision_id: str, with_text: bool = False) -> dict:
    if str(decision_id).startswith("https://nbg.gov.ge/fm/"):
        return nbg_measures.get_decision(decision_id, with_text=with_text)
    return nbg_sanctions.get_decision(decision_id)


@app.tool(description="National Bank of Georgia (NBG) public register: LICENSED COMMERCIAL BANKS — the official list from nbg.gov.ge/licensed-commercial-banks (title, licence number, release date, link; ~18 live). Reference data only (authority_level 1): cite the NBG source_url; an empty/error result is not proof that no licence exists. Read-only, one request.")
def nbg_commercial_banks() -> dict:
    return nbg_registers.licensed_banks()


@app.tool(description="National Bank of Georgia (NBG) public register: LICENSED MICROBANKS — the official list from nbg.gov.ge/licensed-microbanks (title, licence number, release date, link). Reference data only (authority_level 1): cite the NBG source_url.")
def nbg_microbanks() -> dict:
    return nbg_registers.licensed_microbanks()


@app.tool(description="National Bank of Georgia (NBG) public register: PAYMENT SERVICE PROVIDERS — the official list from nbg.gov.ge/payment-system/providers (registration number, title, legal form, identification code, date, director) plus links to NBG's provider files (registered / canceled / liquidated / agents, xlsx/pdf). Reference data only; cite the NBG source_url. Large lists are bounded by the site.")
def nbg_payment_providers() -> dict:
    return nbg_registers.payment_providers()


@app.tool(description="National Bank of Georgia (NBG) public register: SECURITIES-MARKET PARTICIPANTS — the official list from nbg.gov.ge/supervision/securities-market-supervision. Reference data only (authority_level 1); cite the NBG source_url.")
def nbg_securities_participants() -> dict:
    return nbg_registers.securities_participants()


@app.tool(description="National Bank of Georgia (NBG) non-bank register FILES: links to the official microfinance (MFO), loan-issuing entities, currency-exchange and credit-union register files published on NBG's non-bank institutions page (title, filename, format, category, url; xlsx vs legacy xls). probe=true adds size_bytes / last_modified without downloading the file. Only .xlsx files are parseable with nbg_register_xlsx_rows; legacy .xls (OLE) cannot be parsed with the standard library — return the link. Reference data only; cite the NBG source_url.")
def nbg_nonbank_register_files(language: str = "en", probe: bool = False) -> dict:
    return nbg_registers.nonbank_register_files(language=language, probe=probe)


@app.tool(description="Parse the NBG non-bank register XLSX (microfinance organisations register by default; max 5 MB; only nbg.gov.ge hosts) into headers + rows (shared strings, inline strings, merged two-row headers, Excel date serials). url = a specific NBG .xlsx URL from nbg_nonbank_register_files; empty url picks the MFO register from the English page (language='ka' page links only legacy .xls — use language='en' or pass url). max_rows bounds the returned rows; total_rows/truncated report the rest. Legacy .xls is refused with a structured error explaining it cannot be parsed.")
def nbg_register_xlsx_rows(url: str = "", language: str = "en",
                           max_rows: int | None = None) -> dict:
    return nbg_registers.parse_mfo_xlsx(url=url, language=language, max_rows=max_rows)


@app.tool(description="National Bank of Georgia (NBG) supervision directories and applications register (nbg.gov.ge/en/supervision/directories-and-applications): paginated list (total ~570; page_size up to 20) of public supervision entries with id, title, file/publicationDate references; optional id_number filters by identification number. Reference data only; cite source_url.")
def nbg_directories_applications(page: int = 1, page_size: int = 10, id_number: str = "") -> dict:
    return nbg_registers.directories_and_applications(page=page, page_size=page_size, id_number=id_number)


@app.tool(description="GNERC (energy & water regulator, gnerc.org) acts, newest first: tariff and licence decisions, resolutions (rules), orders, and redacted consumer-dispute decisions (~8,100 PDFs since 2003). query: keyword in title + text; title: words in the title; number e.g. '67/44'; sector: electricity | gas | water | irrigation | other; doc_type: law | resolution | decision | order | directive; year/month/day exact. date_from/date_to are accepted only if they describe ONE day, ONE calendar month or ONE calendar year (the site has no range filter). List rows carry no date unless a day is pinned — the year comes from the file path. total is exact. Acts are PDFs (pdf_get_text).")
def gnerc_search(query: str = "", page: int = 1, page_size: int = 20, date_from: str = "",
                 date_to: str = "", title: str = "", year: str = "", month: str = "", day: str = "",
                 number: str = "", sector: str = "", doc_type: str = "") -> dict:
    return gnerc.search(query, page=page, page_size=page_size, date_from=date_from, date_to=date_to,
                        title=title, year=year, month=month, day=day, number=number, sector=sector,
                        doc_type=doc_type)


@app.tool(description="One GNERC act (id from gnerc_search, e.g. 'gadawyvetilebebi/2026/67-44', or its PDF URL): verifies the PDF exists and returns title/number; with_text=true extracts the text.")
def gnerc_get(decision_id: str, with_text: bool = False) -> dict:
    return gnerc.get_decision(decision_id, with_text=with_text)


@app.tool(description="High Council of Justice (hcoj.gov.ge) acts: appointments, transfers, dismissals and disciplinary matters of judges, council resolutions, recommendations, nominations (~4,500 PDFs). WARNING: the public register was last updated 2023-06-02 (the site runs in test mode) — newer acts are not there. query: words in title/text; category: decision | order | resolution | resolution_consolidated | recommendation | nomination; number e.g. '1/62'; date_from/date_to YYYY-MM-DD. total exact. Acts are PDFs (pdf_get_text).")
def hcoj_search(query: str = "", page: int = 1, page_size: int = 20, date_from: str = "",
                date_to: str = "", category: str = "", number: str = "") -> dict:
    return hcoj.search(query, page=page, page_size=page_size, date_from=date_from, date_to=date_to,
                       category=category, number=number)


@app.tool(description="One High Council of Justice act by its upload path from hcoj_search (e.g. '2023/6/62-23.pdf') or PDF URL; with_text=true extracts the text. Title/date/number come from the search row (the site has no per-act page).")
def hcoj_get(decision_id: str, with_text: bool = False) -> dict:
    return hcoj.get_decision(decision_id, with_text=with_text)


@app.tool(description="Civil Service Bureau (csb.gov.ge) resource library: reports, guides/manuals, studies and the civil-service legal acts (~490 documents 2019-2025, newest first). Not decisions or legal opinions; for the legal acts prefer matsne. category: reports, guides, legal_acts, studies, events, public_sector_jobs, statements, trainings; query matches title + description; date_from/date_to = upload date. total exact.")
def csb_library_search(query: str = "", category: str | None = None, page: int = 1,
                       page_size: int = 20, date_from: str = "", date_to: str = "") -> dict:
    return csb.search(query, page=page, page_size=page_size, date_from=date_from, date_to=date_to,
                      category=category)


# ── Personal Data Protection Service + State Audit Office (sao_api.py) ──

@app.tool(description="""List documents of Georgia's Personal Data Protection Service (პერსონალურ მონაცემთა დაცვის სამსახური, pdp.sao.ge, formerly pdps.ge), newest first, 9 per page. authority_level 1 (administrative body; its decisions are appealable to court).

section:
- decisions: anonymised narrative summaries of the Service's decisions on complaints and inspections, about 100 since 2023. Get the full text with pdp_get. They are NOT the full administrative act - say so when citing.
- recommendations: non-binding guidance, incl. the "პრეცედენტული გადაწყვეტილებები" precedent compilation and the fine-setting methodology (PDFs).
- reports: activity reports and statistics.
- international_decisions: CJEU, ECtHR and foreign DPA decisions compiled by the Service (persuasive only).
- laws / bylaws: copies of normative acts (cite matsne.gov.ge for the in-force text).
- international_regulations, world_practice, proactive_info, campaigns, blog.

Each item has title, date (may be empty), url and either pdf_url (read it with pdf_get_text) or an id for pdp_get. Errors come back as {error}. Older material (before 2024) is in pdp_archive_posts / pdp_archive_documents.""")
def pdp_list(section: str = "decisions", page: int = 1) -> dict:
    return pdp.list(section, page)


@app.tool(description="""Search the Personal Data Protection Service site (pdp.sao.ge). Without section, or with decisions / campaigns / blog, it uses the site's full-text search (16 hits per page); that search also returns news items and foreign-DPA decision summaries that have no detail page (detail_available: false), and with section='decisions' the filtering is per page, so a page can show fewer than 16 decisions. With a PDF section (recommendations, reports, laws, ...) it matches titles across that whole section. Use Georgian stems, e.g. 'ვიდეოთვალთვალ', 'დასაქმებულ', 'ჯარიმ'. Items carry authority_level 1. Errors come back as {error}.""")
def pdp_search(query: str, section: str | None = None, page: int = 1) -> dict:
    return pdp.search(query, section=section, page=page)


@app.tool(description="""Full text of one Personal Data Protection Service decision summary, campaign or blog post. id is "980/8224" as returned by pdp_list / pdp_search, or the pdp.sao.ge URL. Returns title, date, url, text and attached files. Decisions are published only as anonymised narrative summaries, not as the full administrative act - say so when citing them. Items with detail_available: false have no detail page (error).""")
def pdp_get(id: str) -> dict:
    return pdp.get(id)


@app.tool(description="""Archive of the former Personal Data Protection Inspector / State Inspector's Service website (oldpdp.sao.ge, frozen March 2024). Covers press releases and statements 2012-2024 (about 860) and library posts 2016-2024. section: press, statements, stories, library, library_news, library_video. Without query it lists 10 per page, newest first. With query it matches titles locally over up to 30 list pages and reports whether every page was scanned (complete, pages_scanned) - an incomplete scan is not proof of absence. Use it for historical positions of the Inspector/Service that are not on pdp.sao.ge. Get the text with pdp_archive_get.""")
def pdp_archive_posts(section: str = "press", page: int = 1, query: str = "") -> dict:
    if query:
        return pdp_archive.search_posts(query, section=section, max_pages=30)
    return pdp_archive.list_posts(section, page)


@app.tool(description="Full text of an archived press release or library post of the former Personal Data Protection Inspector's website (post_id from pdp_archive_posts): title, exact date, attachments. A missing id returns an error.")
def pdp_archive_get(post_id: int | str) -> dict:
    return pdp_archive.get_post(post_id)


@app.tool(description="""Files on the archived Personal Data Protection Service site. section: 'reports' = annual activity reports 2013-2023 (the only online copies for 2013-2021), statistics, inspection plans and quarterly public-information reports, grouped by category; 'legislation' = laws, orders and forms (prefer matsne.gov.ge for the in-force text). query filters titles. Read the PDFs with pdf_get_text.""")
def pdp_archive_documents(section: str = "reports", query: str = "") -> dict:
    return pdp_archive.documents(section, query)


@app.tool(description="""Journal of Personal Data Protection Law (ISSN 2720-8761), published by the Personal Data Protection Service since 2023. It is doctrine (academic articles): persuasive, not binding. No arguments: lists the issues. issue ('current' or an issue id): lists its articles. query: searches titles, authors and abstracts across all issues. The site truncates listing text - use pdp_journal_article for the full abstract and the PDF.""")
def pdp_journal(issue: str | None = None, query: str = "") -> dict:
    if query:
        return pdp_journal_api.search(query)
    if issue:
        return pdp_journal_api.articles(issue)
    return pdp_journal_api.issues()


@app.tool(description="One article of the Journal of Personal Data Protection Law (article_id from pdp_journal): full title, authors, abstract, issue and pdf_url. Read the PDF with pdf_get_text. Doctrine, not binding.")
def pdp_journal_article(article_id: int | str) -> dict:
    return pdp_journal_api.get_article(article_id)


@app.tool(description="""Search the State Audit Office of Georgia (სახელმწიფო აუდიტის სამსახური, sao.ge) reports, newest first, 10 per page. audit=true (default) covers about 1,050 audit reports since 2010; audit=false covers budget reports (mostly opinions on draft state budgets). Filters: type_ids (6 financial, 7 compliance, 8 financial+compliance, 9 performance audit), sector_ids (e.g. 20 health, 22 education, 23 social protection) and office_ids (the audited body) - get the ids from sao_report_filters; periods = the audited years (not the publication year); date_from / date_to = publication date, YYYY-MM-DD; state_level_ids = budget reports only (3 central, 12 Adjara, 13 Abkhazia, 14 local). Returns title, date, sector, audit_type, audited_period and url; pass the url to sao_report_get. Only total_pages is known (no total count). authority_level 1: audit findings and recommendations are not binding court-style rulings.""")
def sao_report_search(query: str = "", audit: bool = True,
                      sector_ids: list[int | str] | None = None,
                      type_ids: list[int | str] | None = None,
                      office_ids: list[int | str] | None = None,
                      periods: list[int | str] | None = None,
                      date_from: str | None = None, date_to: str | None = None,
                      state_level_ids: list[int | str] | None = None, page: int = 1) -> dict:
    return sao.search_reports(query, page=page, audit=audit, sector_ids=sector_ids,
                              type_ids=type_ids, office_ids=office_ids, periods=periods,
                              date_from=date_from, date_to=date_to,
                              state_level_ids=state_level_ids)


@app.tool(description="Live id → name lists for the State Audit Office report filters of sao_report_search: sectors, audit types, about 230 audited bodies (ministries, municipalities, LEPLs), periods, and state levels for budget reports (audit=false).")
def sao_report_filters(audit: bool = True) -> dict:
    return sao.filters(audit=audit)


@app.tool(description="""One State Audit Office report (url from sao_report_search). Returns the summary text, the recommendations text (addressed to the audited entity; non-binding, with implementation monitored by the SAO), the full-report pdf_url and other documents such as recommendation letters. The PDF is the authoritative text: read it with pdf_get_text / pdf_search before quoting findings. pdf_url null = the report page has no PDF (not an error). audit_type is null here: the report page does not state it - take it from the sao_report_search row.""")
def sao_report_get(url: str) -> dict:
    return sao.get_report(url)


@app.tool(description="""PDF lists of the State Audit Office. section: presidium_decisions (decisions of the SAO Presidium, mostly on complaints by audited entities, with decision number and date parsed from the title; administrative acts, appealable to court; about 25 from 2015 on), recommendation_monitoring (annual statistics on implementation of SAO recommendations), municipal_summaries (two-year summaries of municipal audits), annual_audit_plan (the annual audit plan and its amendments). query matches titles across all pages. Read the PDFs with pdf_get_text.""")
def sao_documents(section: str = "presidium_decisions", page: int = 1, query: str = "") -> dict:
    return sao.documents(section, page, query)


@app.tool(description="""State Audit Office ANNUAL ACTIVITY REPORTS (sao.ge/ka/about-us/Annual-Reports; 2016–2025 PDFs): paginated list (10/page; total_pages known) with title, year (when parseable), list URL and entity-unescaped/percent-encoded `pdf_url`; query scans up to 10 pages locally by title/year (bounded). Read a report's findings with pdf_get_text/pdf_search before quoting; the PDF is authoritative. Reference copy; cite source_url.""")
def sao_annual_reports(page: int = 1, query: str = "") -> dict:
    return sao.annual_reports(page=page, query=query)


# ── Anti-corruption: asset declarations, political finance, FARA (anticorruption_api.py) ──

@app.tool(description="""Asset declarations of Georgian PUBLIC OFFICIALS (declaration.acb.gov.ge official JSON API): property, bank accounts, income, gifts, enterprises, family members. Officials only - this is not a general person search. Use only for a concrete legal question about a named official, as a single on-demand lookup: the site's robots.txt asks for slow crawling, so the wrapper paces itself at ONE request every 5 seconds (calls are slow) and has no bulk mode - never loop over many people.

At least one of last_name, key, organisation_ids or position_ids is required (years alone or a first name alone are rejected); key searches names and declared assets. A broad key downloads a large result (several MB) before the newest `limit` are kept. Ids for the filters: asset_declaration_lookup. Returns summaries, newest filing first, each with the official PDF; full=true returns the structured declarations.

NAMESAKES are common: confirm identity by organisation, position and year before attributing a declaration to anyone. The PDF is the official record. Mention family members or account details only if the legal question needs them, and relay the `warning`.""")
def asset_declaration_search(last_name: str = "", first_name: str = "", key: str = "",
                             organisation_ids: list[int | str] | None = None,
                             position_ids: list[int | str] | None = None,
                             years: list[int | str] | None = None, limit: int = 10,
                             full: bool = False) -> dict:
    return declarations.search(key=key, first_name=first_name, last_name=last_name,
                               organisation_ids=organisation_ids, position_ids=position_ids,
                               years=years, limit=limit, full=full)


@app.tool(description="""Structured contents, by section, of an asset declaration that asset_declaration_search found earlier in this session (declaration_id from its rows). The API has no by-id query, so for any other id only the official PDF URL is returned - read it with pdf_get_text. Officials only; on-demand single lookup (the wrapper paces requests at one per 5 s; the site's robots.txt asks for slow crawling). Namesakes: confirm identity by organisation, position and year. Relay the `warning`; mention family or account details only if the legal question needs them.""")
def asset_declaration_get(declaration_id: int | str) -> dict:
    return declarations.get(declaration_id)


@app.tool(description="""Ids for the asset_declaration_search filters. kind: 'organisation' (1,265 organisations; organisation_ids), 'position' (about 12,780 positions; position_ids) or 'year' (filing years 1998 to today; years). query filters the names (Georgian). The lists are read once from the declaration site's home page (3.7 MB, slow first call; the wrapper paces itself at one request per 5 s because the site's robots.txt asks for slow crawling). Officials' declarations only; single on-demand lookups.""")
def asset_declaration_lookup(kind: str = "organisation", query: str = "") -> dict:
    if kind == "organisation":
        return declarations.organisations(query)
    if kind == "position":
        return declarations.positions(query)
    if kind == "year":
        return declarations.years()
    return {"error": "kind must be 'organisation', 'position' or 'year'"}


@app.tool(description="""Donations to Georgian political parties and candidates, as published by the State Audit Office (monitoring.sao.ge). Each row: party, date, amount in GEL, donation type, donor name, donor ID number and legal form. Get party and type ids from political_finance_options; dates are YYYY-MM-DD (other formats are rejected); donor_id must be the full 9 or 11 digits; year filters donations only; order: date | amount | party, direction asc | desc; start/length page through the rows (length <= 100). donor_name matches text (namesakes: match by donor_id before attributing a donation to a person). Donor data is personal data: relay the `warning`, mention only what the legal question needs.""")
def political_finance_donations(party_ids: list[int | str] | None = None, donor_name: str = "",
                                donor_id: str = "", year: int | None = None,
                                date_from: str | None = None, date_to: str | None = None,
                                amount_from: float | None = None, amount_to: float | None = None,
                                donor_type: str = "all", type_ids: list[int | str] | None = None,
                                start: int = 0, length: int = 20, order: str = "date",
                                direction: str = "desc") -> dict:
    return political_finance.donations(
        donor_name=donor_name, donor_id=donor_id, party_ids=party_ids, type_ids=type_ids,
        year=year, date_from=date_from, date_to=date_to, amount_from=amount_from,
        amount_to=amount_to, donor_type=donor_type, start=start, length=length,
        order=order, direction=direction)


@app.tool(description="""Political advertising spend reported by Georgian parties (monitoring.sao.ge): TV, print, online, billboards, radio and others. Each row: date, type (often empty in the source), contractor, subject, period and cost. Filters: party_ids / type_ids (political_finance_options with table='advertisement'), contractor_name, contractor_id (full 9 or 11 digits), date_from / date_to (YYYY-MM-DD), amount range; order: date | amount | party, direction asc | desc; start/length page through the rows (length <= 100). Relay the `warning`.""")
def political_finance_advertising(party_ids: list[int | str] | None = None, contractor_name: str = "",
                                  contractor_id: str = "", type_ids: list[int | str] | None = None,
                                  date_from: str | None = None, date_to: str | None = None,
                                  amount_from: float | None = None, amount_to: float | None = None,
                                  start: int = 0, length: int = 20, order: str = "date",
                                  direction: str = "desc") -> dict:
    return political_finance.advertisement(
        contractor_name=contractor_name, contractor_id=contractor_id, party_ids=party_ids,
        type_ids=type_ids, date_from=date_from, date_to=date_to, amount_from=amount_from,
        amount_to=amount_to, start=start, length=length, order=order, direction=direction)


@app.tool(description="""Salaries paid by Georgian political parties (monitoring.sao.ge): party, position and amount. Employee names and ID numbers are returned ONLY with include_personal=true - set it only for a concrete legal question about that person; the name / id_number filters need it too (id_number must be the full 9 or 11 digits). Filters: party_ids (political_finance_options with table='salaries'), amount range; order: amount | party, direction asc | desc; start/length page through the rows (length <= 100). Personal data: relay the `warning`; a name is not an identity - confirm by id_number.""")
def political_finance_salaries(party_ids: list[int | str] | None = None,
                               amount_from: float | None = None, amount_to: float | None = None,
                               start: int = 0, length: int = 20, include_personal: bool = False,
                               name: str = "", id_number: str = "", order: str = "amount",
                               direction: str = "desc") -> dict:
    return political_finance.salaries(
        party_ids=party_ids, amount_from=amount_from, amount_to=amount_to, name=name,
        id_number=id_number, include_personal=include_personal, start=start, length=length,
        order=order, direction=direction)


@app.tool(description="Party/candidate and type ids for the political_finance_donations / _advertising / _salaries tools. table: donations (default) | advertisement | salaries; query filters party names.")
def political_finance_options(table: str = "donations", query: str = "") -> dict:
    return political_finance.filter_options(table, query)


@app.tool(description="""Index of political parties' financial declarations published by the State Audit Office (monitoring.sao.ge) - the parties' own official filings, as PDFs. section: annual (annual declarations, per year and turnover class; newest years on page 1) | parliamentary | local | presidential | midterm (election declarations by reporting period, interim declarations). Returns items {title, url}, page / last_page / has_more (the annual index has 2 pages). Open an item with political_finance_declaration_files(url); a year or election item usually leads to sub-pages first.""")
def political_finance_declarations(section: str = "annual", page: int = 1) -> dict:
    return political_finance.party_declarations(section, page)


@app.tool(description="""One page of the SAO party-declaration index (url from political_finance_declarations or from a previous call's subpages): files = one PDF per party / candidate {party, pdf_url, note?} - note is what the SAO printed next to it, e.g. that the party was given a deadline to remedy a defect - and subpages = further pages (reporting periods, turnover classes) to open the same way. The PDFs are the official record: read them with pdf_get_text / pdf_search. Only monitoring.sao.ge declaration pages are accepted.""")
def political_finance_declaration_files(url: str) -> dict:
    return political_finance.party_declaration_files(url)


@app.tool(description="""Georgia's register under the Foreign Agents Registration Act (FARA, fara.sao.ge). Modes: list_kind = 'registrants' | 'principals' | 'forms' lists them; term = full-text search of filings; registrant_name / registration_number / document_type / status (int) / start_date / end_date (YYYY-MM-DD) = filtered search. The public endpoints currently return NO records: the result says so explicitly, and an empty result is NOT proof that nobody is registered. Give list_kind, term or at least one filter.""")
def fara_search(term: str = "", registrant_name: str = "", registration_number: str = "",
                status: int | None = None, document_type: str = "",
                start_date: str | None = None, end_date: str | None = None,
                list_kind: str = "") -> dict:
    if list_kind:
        if list_kind == "registrants":
            return fara.registrants()
        if list_kind == "principals":
            return fara.principals()
        if list_kind in ("forms", "registration_forms"):
            return fara.registration_forms()
        return {"error": "list_kind must be 'registrants', 'principals' or 'forms'"}
    if registrant_name or registration_number or document_type or status is not None \
            or start_date or end_date:
        return fara.filter_search(registrant_name=registrant_name,
                                  registration_number=registration_number,
                                  document_type=document_type, status=status,
                                  start_date=start_date, end_date=end_date)
    if term:
        return fara.search(term)
    return {"error": "give term, list_kind or at least one filter"}


# ── Cross-source person search (person_search.py) ─────────

_PERSON_DEFAULT = ", ".join(k for k, m in PERSON_SOURCES.items() if not m["opt_in"])
_PERSON_OPT_IN = ", ".join(k for k, m in PERSON_SOURCES.items() if m["opt_in"])


@app.tool(description=(
    "Look up a person across Georgian public registries, court notices and "
    "political-donation records in ONE call, results grouped by source. Use only when the user's "
    "legal question needs it; never compile a general profile.\n\n"
    "TWO MODES (exactly one per call):\n"
    "- NAME mode: first_name AND last_name (Georgian or Latin letters; both required; no wildcards, "
    "digits or single words). Every hit is match='name_only' = a CANDIDATE, not the person "
    "(namesakes are common).\n"
    "- NUMBER mode: number = 11-digit personal number or 9-digit ID code. Hits from sources queried by "
    "number are match='id_confirmed'.\n\n"
    "WORKFLOW: run name mode first if you only have a name. Read `candidate_identities` (distinct "
    "personal numbers seen in name hits, with the sources they appeared in) and `namesakes`; ask the "
    "user which person is meant (or pick by context), then RE-RUN in number mode with that number. Only "
    "id_confirmed hits may be attributed to that person; never merge name_only hits into one profile.\n\n"
    f"DEFAULT SOURCES (queried when `sources` is omitted, those valid for the mode): {_PERSON_DEFAULT}. "
    f"OPT-IN (queried only when listed in `sources`): {_PERSON_OPT_IN} (asset declarations are paced "
    "5 s per robots crawl-delay; Sakpatenti is robots-restricted). Court sources (court_notices, "
    "insolvency, court_hearings), registries of professionals (lawyers, notaries, auditors, mediators), "
    "geostat_* and property_applications work in name mode only; movable_pledges in number mode only. "
    "Unknown or mode-invalid names in `sources` are listed in skipped_sources.\n\n"
    "OUTPUT: `results[source]` = {host, label, url (cite it), total, items[each with match], match}; "
    "`missing_sources` = [{source, host, reason}] for registries that failed, timed out or are not "
    "configured, and `partial: true` when any is missing — you MUST tell the user which registries were "
    "NOT checked. One page per source only (more_available=true means more rows exist). property_applications "
    "covers only the last 3 days; court_hearings only upcoming hearings (Tbilisi City Court); an empty "
    "result is not proof of absence.\n\n"
    "WARNING: every result carries a `warning` (ka/en/agent_instruction): relay it to the user. It contains "
    "personal data from registries; the official extract / court record prevails. The queried number is "
    "echoed masked.\n\n"
    "TIME: sources run in parallel (one request at a time per host); typically 5-20 s, up to ~45 s per "
    "slow source (naprweb, enreg) before it is reported as missing."))
def person_find(first_name: str = "", last_name: str = "", number: str = "",
                sources: list[str] | None = None) -> dict:
    return person_search.find(first_name=first_name, last_name=last_name, number=number, sources=sources)


# ── Business search (business_api.py) ─────────────────────

_BUSINESS_RELAY = (
    "RELAY: `missing_sources` = [{source, host, reason, error_code}] lists the sources that failed, were blocked "
    "or timed out, and `partial: true` is set when there is any - you MUST tell the user which sources were NOT "
    "checked. `skipped_sources` = sources that cannot answer this question (not a failure). An empty result is "
    "not proof that no such business exists. Every result carries a `warning` (ka / en / agent_instruction): "
    "relay it and cite `source_url` for every fact. PERSONAL DATA: business contacts only - sole proprietors' "
    "register rows are left out and an 11-digit personal number is never returned; follow the personal-data and "
    "direct-marketing rules before using a contact. ")
_BUSINESS_CACHE = (
    "CACHE: source answers are kept in a local TTL cache (registers 30 days, listings 7, details and websites "
    "14) so a repeated question costs no request: `cache: {hits, misses}`, `sources_checked[].cached`; "
    "refresh=true asks the sources again. Nothing about a company is stored - keep the result yourself. ")


@app.tool(description=(
    "Find businesses in Georgia by CATEGORY and / or NAME, optionally in one CITY, across public business "
    "directories and registers in ONE call; duplicates of the same company from different sources are merged "
    "into one record. For one known company use business_company; for sources and their limits business_sources.\n\n"
    "ARGUMENTS: category = free text in Georgian, English or Russian ('სასტუმრო', 'hotel', 'dental clinic') - "
    "resolved to a canonical category (`query_resolved.category`); text that is not a known category is sent to "
    "the sources as written and used as a name query. city = a city name in any of the three languages "
    "('ბათუმი', 'Batumi'). query = words of the business name. Give category or query - a city alone is refused "
    "(too broad). sources = source names (see business_sources); omitted = every default source; opt-in sources "
    "run only when named. page = page N of every source (one request per source per call); limit = 1..100 "
    "merged records returned (`truncated_by_limit` when more were found).\n\n"
    "OUTPUT: `items` - each with name, legal_name, id_code (9 digits, when a register or the listing gives it), "
    "legal_form, categories, nace, size, city, address, phones, emails, website, socials, director, "
    "`company_key` (pass it to business_company / business_contacts / business_dossier to get THIS item back), "
    "`identity_keys`, `sources` [{source, source_url, source_id}], "
    "`sources_count` and `merged_on` (the keys the records were joined on: a name+city merge is weaker than an "
    "ID-code, phone or domain merge; `shares_contact_with` = another company with the same contact but a "
    "different ID code). When sources DISAGREE on a scalar field (name, legal_name, address, city, website, "
    "nace, size, director, ...) the item keeps the chosen value and adds `source_values` {field: [{source, "
    "source_url, value}]} (distinct non-empty values, capped) and `differences` (field names); both are "
    "omitted when sources agree. A keyless listing gets a fallback `company_key` (`src:<source>:<source_id>` "
    "or `name:<key>|`, answered from the response cache). Also `conflicts` (same phone / domain / social on "
    "records with DIFFERENT ID codes - never merged), `total_returned`, `total_unique`, `source_counts` (raw "
    "rows per source), `sources_checked` (what each source really filtered on: applied / not_applied; "
    "`pages_fetched`, `incomplete` when Geostat pages held only excluded sole proprietors and more pages "
    "exist), `duplicates_merged`, `has_more` (a source has another page), `excluded_natural_persons`, "
    "`generic_keys` (shared phones such as a mall's number, not used for merging).\n\n"
    "A LISTING OFTEN LACKS CONTACTS: directory list pages may give only the name and address - call "
    "business_company or business_contacts for the company you need.\n\n"
    + _BUSINESS_RELAY + _BUSINESS_CACHE +
    "TIME: sources run in parallel, one request at a time per host; typically 3-15 s, up to 30 s per slow "
    "source before it is reported as missing; a cached answer is immediate."))
def business_search(category: str = "", city: str = "", query: str = "", sources: list[str] | None = None,
                    limit: int = 25, page: int = 1, refresh: bool = False) -> dict:
    return business.search(category=category, city=city, query=query, sources=sources, limit=limit,
                           page=page, refresh=refresh)


@app.tool(description=(
    "ONE company with everything the business sources give about it, merged into a single record with "
    "provenance. Three ways to ask (id_code wins when several are given):\n"
    "- id_code = the company's 9-digit identification code: the Geostat business register, companyinfo.ge and "
    "every directory that can be read by ID code are asked. An 11-digit number is a natural person's personal "
    "number and is refused.\n"
    "- company_key = the `company_key` of a business_search item or of a candidate - the RELIABLE way back to "
    "that item: 'id:…' is the ID lookup; 'phone:…' / 'domain:…' / 'social:…' / 'name:…' / "
    "'src:<source>:<source_id>' / the no-city fallback 'name:<key>|' are answered from the response cache with "
    "NO request (`match: company_key`; `error_code: not_found` once the cache entry is gone - then use name + "
    "city; several cached groups matching a fallback key return `ambiguous: true` + candidates).\n"
    "- name (+ city, recommended): the name may be given as listed ('სასტუმრო ერა პალასი', 'შპს ერა პალასი', "
    "'Era Palace Hotel') - the sources are asked for its distinctive words (`query.searched_as`), because a "
    "register never matches a generic word or a legal form; listings already in the response cache (e.g. from "
    "business_search) join without a request (`sources_checked[].via: response_cache`). When exactly one "
    "business matches, each source adds at most ONE detail request for it (`match`: exact_name | partial_name); "
    "an ID code found on the way brings in the registers. When several businesses match, NOTHING is guessed: "
    "`found: false, ambiguous: true` and `candidates` [{company_key, name, legal_name, id_code, city, address, "
    "website}] - ask the user or call again with a candidate's company_key or id_code.\n\n"
    "OUTPUT: `found`, `match`, the record (name, legal_name, id_code, legal_form, nace, size, city, address, "
    "phones, emails, website, socials, director, contact_person, categories), `company_key`, `identity_keys`, "
    "`sources` [{source, source_url, source_id}], `sources_checked` (with `found` per source). When sources "
    "disagree on a scalar field the answer adds `source_values` {field: [{source, source_url, value}]} and "
    "`differences` (omitted when they agree); `source_records` = one slim per-source row per member (source, "
    "source_url, source_id + non-empty name / legal_name / id_code / city / address / phones / emails / website "
    "/ socials / categories / director, bounded). `conflicts` reports same-contact different-ID-code records "
    "(including detail pages that reveal different ID codes for same-name listings - never combined). "
    "`similar_candidates` = other records with the same name that were NOT merged into the answer (another ID "
    "code or website, or no shared contact) - possibly the same business: check them, do not assume. A company "
    "listed under several names answers under the one asked for; `other_names` lists the rest. `id_code` "
    "is empty when no source that lists this business publishes it - not proof that it is unregistered. "
    "Registry facts "
    "(ID code, legal name / form, activity, size, director) come from a register first, contacts from the "
    "business's own listing first. A directory listing is not an official extract: for legal purposes use "
    "registry_company_search. `found: false` is not proof that the company does not exist.\n\n"
    + _BUSINESS_RELAY + _BUSINESS_CACHE +
    "TIME: 3-15 s by ID code; a name lookup makes two rounds (search, then details) - up to ~30 s."))
def business_company(id_code: str = "", name: str = "", city: str = "", refresh: bool = False,
                     company_key: str = "") -> dict:
    return business.company(id_code=id_code, name=name, city=city, refresh=refresh, company_key=company_key)


@app.tool(description=(
    "Contacts of ONE company, each with the source it came from: `contacts` = [{type: phone | email | website | "
    "social | contact_person | director, value, source, source_url, also_in (other sources giving the same "
    "value)}]. A contact_person (with role / phone / email) appears only where a source publishes that person as "
    "the BUSINESS contact; `director` is the register-published director of a legal entity.\n\n"
    "IDENTIFY THE COMPANY by one of: id_code (9 digits); company_key from business_search ('id:…' = ID lookup; "
    "'phone:…' / 'domain:…' / 'name:…' / 'social:…' / 'src:<source>:<source_id>' / no-city 'name:<key>|' = "
    "answered from the response cache while it lives - otherwise an error asking for name + city or website; "
    "an uncached 'domain:…' key is read as the website "
    "alone); name (+ city) - as in business_company, an ambiguous name returns `candidates` and no contacts; or "
    "website alone (no register lookup).\n\n"
    "probe_website (default true) reads the company's OWN website - the home page plus at most one contact page "
    "linked from it - and adds the mailto: / tel: links, e-mails in the text and Facebook / Instagram / LinkedIn "
    "company links found there (`source: 'website'`, source_url = the page). The site's robots.txt is honoured "
    "(`website_probe: {skipped: 'robots_disallowed'}`), private / internal addresses are refused "
    "(`error_code: non_public_host`), a block or CAPTCHA is reported and never worked around. `website` overrides "
    "the site found in the sources. A failed probe is listed in missing_sources as source 'website'.\n\n"
    + _BUSINESS_RELAY + _BUSINESS_CACHE +
    "TIME: as business_company plus 3-10 s for the website (three polite requests at most)."))
def business_contacts(id_code: str = "", company_key: str = "", name: str = "", city: str = "",
                      website: str = "", probe_website: bool = True, refresh: bool = False) -> dict:
    return business.contacts(id_code=id_code, company_key=company_key, name=name, city=city, website=website,
                             probe_website=probe_website, refresh=refresh)


@app.tool(description=(
    "The sources behind the business_* tools (no network request): for every source its name (the value for "
    "`sources=[…]`), label, host, kind (registry | directory), what it gives (`gives`), which filters it applies "
    "itself (`filters`: category / city / query), coverage and regions, access method, `limits` (robots.txt / "
    "terms facts as checked, pacing), tier (1 = default quality, 2 = use with caution), whether it runs by "
    "default or is opt-in, and whether it can be read by ID code (`id_lookup`) or has detail pages. Also "
    "`default_sources`, `opt_in_sources`, `not_wrapped` (sources deliberately NOT used, with the reason: robots "
    "ban, paid service, anti-bot challenge, HTTP 403 - none of these is worked around; entries such as bia.ge, "
    "tenders.ge, 08.ge and itrade.ge also carry `manual_url`, `licence_contact` and `access` so a researcher can "
    "open the site manually or request licensed/written-permission access - never turn these into automatic "
    "scraping), and the cache settings. "
    "Call it before choosing `sources`, and to tell the user where the data comes from; the result carries the "
    "`warning` to relay. Use business_health to see which sources answer right now."))
def business_sources() -> dict:
    return business.sources()


@app.tool(description=(
    "How the business tools decide that two records are the SAME company - and a way to dedupe your own list "
    "with the same rules. PURE: no network request, nothing stored.\n\n"
    "Without arguments: the identity-key kinds (id:<9-digit code>, phone:<9 digits>, domain:<host>, "
    "social:fb|ig:<handle>, name:<key>|<city>) with their strength, the merge rules, the non-merging "
    "company_key fallbacks (src:<source>:<source_id> / src:<source>:url:<hash> and no-city name:<key>|) "
    "and a small example.\n\n"
    "With records = up to 500 objects in the record shape (name, id_code, phones, emails, website, socials, "
    "city, address, legal_name …, e.g. rows of your own database or CRM; phones and websites are normalized, "
    "source / source_id are kept). FIELD NAMES MATTER: a field that is not a record field is NOT used for "
    "matching and is reported in `ignored_fields` [{field, records, did_you_mean}] - read it before trusting "
    "`groups: []`; the singular spellings phone / email / social / category, web and tax_id are accepted and "
    "listed in `field_aliases_applied`. Returns `groups` [{company_key, members (indexes into "
    "your list), merged_on, merged (the combined record, with `source_values` / `differences` when sources "
    "disagree)}], `singletons` [{index, company_key}], `conflicts` "
    "(the same phone / domain / social on records with DIFFERENT ID codes - never merged; they get "
    "`shares_contact_with`) and `generic_keys` (a phone or domain on 4+ differently named records: a call "
    "centre or mall number, not an identity). Store `company_key` next to your rows to recognise the company "
    "later; it is computed from the data, so it changes when a stronger key (an ID code) appears. A name+city "
    "merge is the weakest kind - check it before deleting anything. An 11-digit personal number is never "
    "returned. The result carries the `warning` to relay."))
def business_dedupe_plan(records: list[dict] | None = None) -> dict:
    return business.dedupe_plan(records=records)


@app.tool(description=(
    "Live check of the business sources: ONE cheap request per source (never cached), run in parallel with one "
    "request at a time per host. sources = names to check (see business_sources); omitted = every default "
    "source; opt-in sources only when named. Returns `sources` [{source, host, ok, http_status, records, "
    "elapsed_ms, error_code, error, sample}] and `summary` {checked, ok, failed, failed_sources}. error_code: "
    "blocked (HTTP 403), rate_limited (429), captcha_required, layout_changed (the page no longer parses), "
    "timeout, network_error, http_error, not_configured. A failed source is NOT worked around: tell the user it "
    "is currently unavailable, and expect it in `missing_sources` of the other business tools. Use it when a "
    "business_search answer is `partial`, or before a long job. The result carries the `warning` to relay. "
    "TIME: 2-15 s, up to 30 s per slow source."))
def business_health(sources: list[str] | None = None) -> dict:
    return business.health(sources=sources)


@app.tool(description=(
    "Technical / digital-readiness profile of ONE company's OWN website, read from its home page plus at most "
    "one contact page linked from it (three polite requests at most). Objective signals only, each backed by "
    "what was found in the page - no scores, no opinions.\n\n"
    "ARGUMENTS: website = the site's address ('example.ge' or 'https://example.ge'; a bare domain is tried as "
    "https, then once as http); a social-network or listing page is refused. refresh=true reads the site again "
    "instead of the cached profile.\n\n"
    "OUTPUT: `url`, `final_url`, `domain`, `reachable`, `http_status`, `redirected`, `https`, `title`, "
    "`meta_description`, `has_viewport` (mobile viewport meta tag), `html_lang`, `languages_detected` (subset of "
    "ka / en / ru), `cms_or_stack` (wordpress, woocommerce, wix, shopify, tilda, webflow, squarespace, drupal, "
    "joomla, opencart, bitrix, nextjs, nuxt, react, vue, laravel), `structured_data` {has_jsonld, jsonld_types, "
    "has_opengraph}, `features` {online_booking, online_payment, chat_or_messenger, analytics} - each "
    "{detected, evidence: [marker names]}, `contacts` [{type, value, source_url}] and `gaps` = factual codes: "
    "no_https, no_mobile_viewport, no_meta_description, no_structured_data, no_booking_detected, "
    "no_payment_detected, no_chat_widget, no_analytics, single_language_only.\n\n"
    "LIMITS - say them when you use a gap: only the home page and one contact page are read, as plain HTML "
    "without running JavaScript, so a widget loaded by a script or placed on another page is NOT seen; "
    "'not detected' means 'no marker on these pages', never 'the business has no such thing'. The site's "
    "robots.txt is honoured (`robots_disallowed: true`, gaps ['robots_disallowed'], nothing fetched); private / "
    "internal addresses are refused (`error_code: non_public_host`); a block or CAPTCHA page is reported "
    "(`captcha_required`, `blocked`) and never worked around. An error is not a profile: do not report gaps for "
    "a site that could not be read. An 11-digit personal number is never returned. The result carries a "
    "`warning` (ka / en / agent_instruction): relay it and cite `final_url`. "
    "CACHE: a successful profile is kept 14 days (`cached: true`); errors are never cached. TIME: 3-10 s."))
def business_web_profile(website: str, refresh: bool = False) -> dict:
    return business_dossier_api.web_profile(website=website, refresh=refresh)


@app.tool(description=(
    "DOSSIER of ONE company from public sources in one call: the company is resolved through the business "
    "sources (as business_company), then enriched IN PARALLEL from the registers. Facts only, each with its "
    "source - no rating and no conclusion.\n\n"
    "IDENTIFY THE COMPANY: id_code = the 9-digit identification code (best: every section works), or "
    "company_key = the key of a business_search item / candidate ('id:…' = the ID code; 'phone:…' / 'domain:…' "
    "/ 'social:…' / 'name:…' / 'src:<source>:<source_id>' are answered from the response cache, `error_code: "
    "not_found` once it is gone), or name (+ city). An ambiguous name "
    "returns `found: false, ambiguous: true` and `candidates` - NOTHING is guessed; ask the user or call again "
    "with a candidate's company_key or id_code. Without an ID code (a listing that publishes none) only "
    "`company`, the name-matched permits and `website_profile` are filled; `similar_candidates` then lists "
    "same-named records that were NOT merged (one of them may carry the ID code - check it, do not assume). "
    "An 11-digit number is a natural person's personal number and is refused.\n\n"
    "SECTIONS (switch one off with its flag):\n"
    "- `company`: the merged business record (name, legal_name, id_code, legal_form, nace, size, city, address, "
    "phones, emails, website, socials, director, sources).\n"
    "- `governance` (needs the ID code): `companyinfo` (status, registration date, address, current persons "
    "with role and share, shareholders, owned companies, `counts` of sanctions / procurement black- and "
    "warning-list entries / linked asset declarations / permits / financial reports) and `geostat` (legal form, "
    "active, size, NACE activity, addresses, director history, name / address history counts).\n"
    "- `accounting` (include_reportal): reportal.ge - reporting-entity `found`, size `category`, "
    "`filings_count`, `latest_year`, `auditor` (audit firm), `sanction_orders_total` and the newest SARAS "
    "orders (the fine amount is in the order PDF: reportal_sanction_order).\n"
    "- `procurement` (include_procurement): `tenders_total` + sample (tenders the supplier took part in), "
    "`cmr_total` + sample (simplified purchases), `blacklisted` / `whitelisted` (null = the list could not be "
    "read completely).\n"
    "- `permits` (include_permits): construction permits linked by ID code on companyinfo.ge, and tcsa.gov.ge "
    "cases found by the OBJECT NAME (`match: name_only` - not proof that the case is this company's).\n"
    "- `liens` (include_liens): current seizures / prohibitions / tax liens in the NAPR lien registry.\n"
    "- `website_profile` (probe_website): the business_web_profile of the company's own site, or "
    "{has_website: false, gaps: ['no_website']}.\n\n"
    "SUMMARY: `digital_gaps` (the website profile's gap codes), `activity_signals` (sorted names of the facts "
    "that are TRUE: has_id_code, is_active, has_website, has_phone, has_email, has_socials, "
    "saras_reporting_entity, saras_sanctions_present, active_procurement_supplier, procurement_blacklisted, "
    "procurement_whitelisted, has_liens, has_permits, possible_permits_name_match - an absent name means 'not "
    "established', not 'false'), `provenance` [{section, source, source_url}] and `sources_relied_on_count`.\n\n"
    "RELAY: `missing_sections` = [{section, source, reason, error_code}] are sources that failed, timed out or "
    "are not configured, and `partial: true` is set when there is any - you MUST tell the user what was NOT "
    "checked. `skipped_sections` = sections that do not apply (no ID code) or were switched off: not a failure. "
    "Register data is reference only: for legal purposes use an official extract. PERSONAL DATA: an 11-digit "
    "personal number is never returned; persons appear only by name in the role a register publishes. Every "
    "result carries a `warning` (ka / en / agent_instruction): relay it and cite the sources. "
    + _BUSINESS_CACHE +
    "TIME: 10-40 s (each source is asked politely, one request at a time per host); refresh=true asks the "
    "business sources and the website again."))
def business_dossier(id_code: str = "", name: str = "", city: str = "", include_procurement: bool = True,
                     include_permits: bool = True, include_liens: bool = True, include_reportal: bool = True,
                     probe_website: bool = True, refresh: bool = False, company_key: str = "") -> dict:
    return business_dossier_api.dossier(
        id_code=id_code, name=name, city=city, include_procurement=include_procurement,
        include_permits=include_permits, include_liens=include_liens, include_reportal=include_reportal,
        probe_website=probe_website, refresh=refresh, company_key=company_key)


# ── Prompts (legal workflows) ────────────────────────────────

_RULES = (
    "Rules: (1) Every legal statement needs a source with its URL. "
    "(2) Apply the law as in force when the facts happened — matsne_get_article with as_of_date; "
    "mention when the current text differs (matsne_compare_versions). "
    "(3) Confirm each act is in force (matsne_check_status). "
    "(4) Weigh practice by authority_level: 7 ECHR > 6 Constitutional Court > 5 Grand Chamber "
    "> 4 Supreme Court (incl. Supreme Court Disciplinary Chamber rows from bar_ethics_search) "
    "> 3 appeals > 2 first instance > 1 administrative bodies and regulators (reviewable by courts). "
    "(5) Run verify_citation (or verify_citations for several quotes of one source) on every quote "
    "before using it; never quote from memory. Use matched_text when the verdict is close; if it "
    "is mismatch, partial or not_found do NOT use the quote - read critical_differences, fix it "
    "from the source, or drop it. "
    "(6) If a source is unavailable, say so instead of guessing. A tool 'error' (rate limit, block, "
    "layout change, unreadable PDF, unverified act) is never 'no results' — say what failed. "
    "(7) Never state a procedural deadline from memory; use the deadline_* tools and warn "
    "the user that the start date and special rules must be checked by a lawyer. "
    "(8) The same for court state fees: fee_calculate / fee_get_rule, never from memory. "
    "(9) Registry, court-notice, insolvency, hearing, political-donation and asset-declaration "
    "data (registry_*, companyinfo_*, geostat_*, court_notices_*, insolvency_*, court_hearings_*, "
    "political_finance_*, asset_declaration_*) is reference only — relay the personal-data warning; "
    "the official extract prevails; search people by name only for the legal purpose at hand. A "
    "name match is not an identity match: only id_confirmed hits may be attributed to a person; "
    "confirm name_only hits by personal number and never merge name_only hits across sources. Use "
    "asset_declaration_* sparingly (single lookups, paced at 5 s). "
    "(10) Dates in tool arguments: DD/MM/YYYY (YYYY-MM-DD is also accepted); Parliament filters "
    "registered_from / registered_to take the same formats. "
    "Answer in the user's language (Georgian by default)."
)


@app.prompt(description="Legal memorandum: question → applicable law (correct version) → court practice → analysis → conclusion, with verified citations.")
def legal_memo(question: str, facts: str = "", facts_date: str = "") -> str:
    return (
        "Prepare a legal memorandum (იურიდიული მემორანდუმი) under Georgian law.\n\n"
        f"Question: {question}\n"
        f"Facts: {facts or '(none given — state the assumptions you make)'}\n"
        f"Date of the facts: {facts_date or '(not given — use the current law and say so)'}\n\n"
        "Steps: 1) identify the governing norms (matsne_suggest / matsne_search); "
        "2) read each article with matsne_get_article (as_of_date = date of the facts, "
        "DD/MM/YYYY); "
        "3) research_article for each key article — read its notes, partial / missing_sources "
        "and precision — then read the strongest decisions (constitutional_get_act, "
        "supreme_get_case, court_get_decision) and check supreme_grand_chamber and "
        "supreme_practice_search (generalizations, recommendations, explanations); "
        "4) Constitutional Court: constitutional_search_acts (intext / fullsearch) for rulings "
        "on the norm, and ECHR: echr_search (article / text) for Convention case-law "
        "(authority 7); for tax/competition/procurement matters also the administrative bodies "
        "(tax_dispute_search, …); "
        "5) pending changes: parliament_search_bills (use the word STEM — 'კოდექს', not "
        "'კოდექსი'; organic laws such as the Labour Code are amended by bill_type_id=11, so "
        "search types 1 and 11; pending_only=true), then parliament_get_bill for the stage, "
        "votes and files of each relevant bill; "
        "6) verify every quote with verify_citation / verify_citations; "
        "7) if a procedural step is involved, deadline_calculate — and relay its warning.\n\n"
        "Structure: Question · Short answer · Applicable law · Court practice (by authority) · "
        "Analysis · Risks and open points · Sources (URL for each).\n\n" + _RULES
    )


@app.prompt(description="Case analysis in IRAC form (Issue, Rule, Application, Conclusion) for a fact pattern under Georgian law.")
def case_analysis(facts: str, facts_date: str = "", side: str = "") -> str:
    return (
        f"Analyse this case under Georgian law using IRAC.\n\nFacts: {facts}\n"
        f"Date of the facts: {facts_date or '(not given)'}\n"
        f"Perspective: {side or 'neutral'}\n\n"
        "For each legal issue: Issue → Rule (matsne_get_article, correct version via as_of_date "
        "DD/MM/YYYY) → Application (compare with research_article practice and the Constitutional "
        "Court — constitutional_search_acts — and ECHR case-law — echr_search; distinguish "
        "unfavourable decisions) → Conclusion with likelihood. Finish with procedural notes: "
        "competent court, deadlines (deadline_calculate / deadline_get_rule — never from memory; "
        "relay the warning), state fee (fee_calculate) and evidence — for a company, property or "
        "debt-recovery question check the registries (registry_company_search, "
        "registry_property_parcel, registry_liens, registry_movable_pledges).\n\n"
        + _RULES
    )


@app.prompt(description="Full multi-source business or person investigation (OSINT-style): search every source, resolve the entity, build a dossier, cross-check registers, and report conflicting values with their sources.")
def business_investigation(
        name: str = "", id_code: str = "", city: str = "", category: str = "",
        person: str = "", question: str = "") -> str:
    target = (
        f"Business: {name or '(name not given)'}\nID code: {id_code or '(not given)'}\n"
        f"City: {city or '(any)'}\nCategory: {category or '(not given)'}\n"
        f"Person (director/owner/contact): {person or '(not given)'}\nQuestion: {question or '(gather everything and flag conflicts)'}"
    )
    return (
        "Investigate this business or person across EVERY Ordo source and report a source-attributed, "
        "conflict-aware picture.\n\n" + target + "\n\n"
        "Steps:\n"
        "0) business_sources first (which sources exist, which are opt-in, which are excluded and why) and "
        "business_health if you expect a long job.\n"
        "1) DISCOVER: business_search(category=…, city=…, query=…) in Georgian/English/Russian free text; "
        "the category/city inputs resolve in query_resolved. Include opt-in sources only when the question "
        "warrants (sources=[…]). Paginate only as far as needed. Read sources_checked, skipped_sources, "
        "missing_sources + partial, conflicts, excluded_natural_persons, generic_keys.\n"
        "2) RESOLVE: if you have a 9-digit id_code use it directly (business_company / business_dossier); "
        "otherwise business_company(name=…, city=…). If ambiguous, read candidates and ask the user or use "
        "a candidate's company_key/id_code — never guess. Inspect similar_candidates.\n"
        "3) ENRICH: for the resolved company call business_company(company_key=…) — read source_records, "
        "source_values/differences (every field on which sources disagree, with source_url), identity_keys, "
        "merged_on, conflicts; business_contacts(company_key=…) for contacts with per-value provenance and "
        "the website probe (robots/SSRF respected); business_dossier(id_code=… / company_key=…) for "
        "governance (companyinfo, geostat), SARAS/reportal accounting + sanctions, procurement (tenders, "
        "CMR, black/white lists), permits, liens and website profile. Report missing_sections/skipped_sections/partial.\n"
        "4) CROSS-CHECK REGISTERS: registry_company_search + registry_company_detail (official entity card, "
        "applications, document links; applicant personal data excluded), companyinfo_company, geostat_company, "
        "reportal_entity / reportal_sanction_orders, e-procurement supplier lookups, registry_liens, and the "
        "NBG register tools (nbg_commercial_banks, nbg_microbanks, nbg_payment_providers, "
        "nbg_securities_participants, nbg_nonbank_register_files / nbg_register_xlsx_rows) for financial "
        "institutions. For a person: person_find name mode first; read candidate_identities; re-run in number "
        "mode for the right person — only id_confirmed hits may be attributed. Use asset declarations / "
        "Sakpatenti only when the question needs them (opt-in).\n"
        "5) RECONCILE: prefer registers for legal name/form/ID/director/status/NACE/size and the business's "
        "own site/listings for contacts. When sources disagree, list each value with its source_url and say "
        "which you chose and why; never silently merge different 9-digit ID codes (conflicts / "
        "shares_contact_with). A directory listing is not an official extract; an empty result or an error "
        "is not proof of absence. Relay every warning and citation.\n"
        "6) SUBAGENTS: if the host supports them, split independent questions/source families across agents "
        "with the same identity + personal-data rules and merge cited findings (Ordo already fans out one "
        "request per host inside business_search/business_dossier). If you only need one company card, the "
        "legal workflows are legal_memo / case_analysis / law_change_review.\n\n" + _RULES
    )


@app.prompt(description="Anti-corruption tender / public-money investigation: official e-procurement records, tendermonitor risk analytics, bidder ownership and person links, asset declarations, party finance and a cited red-flag report. (tenders.ge private/corporate tenders are NOT scraped: ToS forbids it; use its manual link/licence contact and official sources.)")
def tender_investigation(
        tender_number: str = "", company: str = "", id_code: str = "", procurer: str = "",
        topic: str = "", person: str = "", question: str = "") -> str:
    target = (
        f"Tender / registration number: {tender_number or '(not given)'}\n"
        f"Company / bidder / winner: {company or '(not given)'}  ID code: {id_code or '(not given)'}\n"
        f"Procurer: {procurer or '(not given)'}\nTopic / keyword: {topic or '(not given)'}\n"
        f"Person (official/director/owner): {person or '(not given)'}\n"
        f"Question: {question or '(map the tender, the money and the people; flag anomalies with evidence)'}"
    )
    return (
        "Investigate public money / procurement for corruption red flags across EVERY legitimate Ordo source and "
        "report only sourced facts (never assert corruption as proven — report red flags that need explanation).\n\n"
        + target + "\n\n"
        "Source boundary: the official state system (procurement_*) and tendermonitor.ge (tendermonitor_*, Tier 2 "
        "analytics mirror with risk flags; verify in the official system) are wrapped. tenders.ge (private/corporate "
        "tenders) is an owner-authorized TIER 2 OPT-IN wrapper — tenders_ge_search / tenders_ge_get / tenders_ge_org "
        "(GET only, 50/page, no bulk loops, no attachment downloads; winner/bids/prices remain login-gated). Its ToS "
        "forbids copying/reproducing/reuse without the publisher's and Tenders.ge administration's agreement — use "
        "sparingly for public-interest research, relay the warning and cite source_url; info@tenders.ge, +995 322 47 88 77 "
        "for licensed/API permission or wider use. bia.ge is an owner-authorized TIER 2 opt-in business source "
        "(business_search sources=['bia'], bia_company, bia_catalog; ToS §2.1 warning, public anonymous fields only). "
        "Use sanctions_screen / sanctions_debarment_check (cached official sanctions + MDB debarment lists) for every "
        "bidder, winner, procurer and owner before concluding.\n\n"
        "Steps:\n"
        "1) OFFICIAL RECORD: procurement_tender_search(number=…, procuring_entity=…, supplier=…, …) then "
        "procurement_tender_get(tender=…), procurement_tender_bids, procurement_tender_results, "
        "procurement_tender_contract, procurement_tender_documents, procurement_tender_bidder_documents, "
        "procurement_tender_qa, procurement_bid_history. Modifications and other stages: procurement_cmr_search/get "
        "(contract modifications), procurement_con_search/get (contracts), procurement_smp_search/get "
        "(small-value purchases), procurement_plan_search/get (plans), procurement_org_find + "
        "procurement_org_profile (procurer/supplier), procurement_cpv_search; procurement_guidance for the rules.\n"
        "2) RISK ANALYTICS: tendermonitor_search(registration_number=…, risk_flags=…, sort='tender.flagsCount'), "
        "tendermonitor_tender(id), tendermonitor_organization(id) (bounded summary). Read risk flags (single bidder, "
        "high price decrease, newly established donor-linked company, etc.) but treat them as leads, not verdicts; "
        "one page at a time, no bulk loops; official records win on conflict.\n"
        "3) BIDDER / WINNER / PROCURER DUE DILIGENCE: registry_company_search + registry_company_detail "
        "(legal entity card, applications, document links), companyinfo_company + companyinfo_person / "
        "companyinfo_people_search (ownership & role graph, linked datasets: procurement blacklist/warning list, "
        "sanctions, asset declarations, financial reports), geostat_company (NACE, size, status, representatives), "
        "reportal_entity + reportal_sanction_orders, registry_liens + registry_movable_pledges, "
        "registry_procurement_search / registry_procurement_list(list_type='black' or 'white') / registry_procurement_get, "
        "rs_status_lists, insolvency_search, court_search_decisions / supreme_* when litigation matters, "
        "ip_trademark_search if brands matter. business_contacts(company_key=…) for shared phones/addresses/websites.\n"
        "4) PEOPLE & INFLUENCE: person_find name mode first → read candidate_identities → re-run in number mode for "
        "the right person (only id_confirmed may be attributed; never merge name_only hits). companyinfo_person for "
        "role history; asset_declaration_lookup/search/get for public officials; political_finance_donations, "
        "political_finance_advertising, political_finance_salaries, political_finance_declarations for party/campaign "
        "ties; parliament_* for the legislative context. Respect the personal-data rules and the RP warning: "
        "11-digit numbers are never returned; relay declarations/Sakpatenti warnings.\n"
        "5) TEST THESE RED FLAGS EXPLICITLY (evidence for each, or 'not observed in the sources checked'): "
        "single bidder / very few bidders relative to estimated value; identical or near-identical bids; award close "
        "to estimate with large claimed savings; contract amendments (CMR) growing value/scope; simplified / "
        "small-value / emergency / direct procedures; same supplier repeatedly winning at the same procurer; "
        "supplier registered shortly before the award or too small for the contract value; shared directors, owners, "
        "phones, addresses, e-mails or websites across bidders / procurer / officials (companyinfo graph, "
        "business_contacts, person_find); blacklisted / warning-list / whitelisted entries; sanctions (NBG reports "
        "tools where relevant); bidder documents missing or QA changes after the deadline; mismatch between "
        "tender result, contract and payments; consortium members / subcontractors (CON) and e-auctions.\n"
        "6) RECONCILE & REPORT: a table of findings with amount/date/actor and source_url for every row; distinguish "
        "official record vs tendermonitor analytics vs directory/profile; report conflicting values with both "
        "sources; list missing_sources/partial/empty results as 'not verified' (an empty result is not proof of "
        "absence); say which red flags are present, absent, or unknown; no allegation without evidence — write "
        "'red flag: … (needs explanation)'. Relay all warnings. For a company background card also call "
        "business_investigation rules; for a pure legal question use legal_memo / case_analysis.\n"
        "7) SUBAGENTS: if the host supports them, split independent questions across agents — (a) official tender "
        "documents/contracts/CMR, (b) tendermonitor risk analytics, (c) bidder registry + ownership + contacts, "
        "(d) persons/officials + asset declarations + party finance, (e) courts/insolvency/sanctions — then merge "
        "only cited facts and reconcile conflicts.\n\n" + _RULES
    )


@app.prompt(description="What changed in a law between two dates, and what is pending in Parliament.")
def law_change_review(law: str, from_date: str, to_date: str = "") -> str:
    return (
        f"Review changes to '{law}' between {from_date} and {to_date or 'today'}.\n\n"
        "Steps: 1) matsne_check_status and matsne_list_versions; 2) pick the versions in force on both "
        "dates (DD/MM/YYYY; matsne_get_article with as_of_date) and run matsne_compare_versions; "
        "3) list the amending acts in that period with their dates (matsne_list_versions gives each "
        "version's amending act, matsne_check_status the most recent ones); 4) Constitutional Court "
        "rulings affecting the law (constitutional_search_acts) and ECHR judgments against Georgia "
        "on it (echr_search); 5) pending changes: parliament_search_bills with the word STEM "
        "('კოდექს', not 'კოდექსი') and bill_type_id 1 AND 11 (organic laws such as the Labour Code "
        "are amended by type 11), pending_only=true, then parliament_get_bill for each bill's "
        "stage and parliament_package_bills for the accompanying amendments.\n\n"
        "Output: table of changed articles (old → new, one-line summary, amending act), "
        "practical impact, pending bills.\n\n" + _RULES
    )


# ── Resources ────────────────────────────────────────────────

@app.resource("matsne://document/{doc_id}",
              description="Legislative document (metadata + first 20,000 characters of text; no tree, comments or back-references). For a specific article use matsne_get_article.")
def document_resource(doc_id: int) -> str:
    return json.dumps(
        matsne.get_document(doc_id, include_tree=False, include_comments=False,
                            include_back_references=False, max_chars=20000),
        ensure_ascii=False, indent=2)


@app.resource("matsne://today",
              description="Legislative documents published today (publication date, Georgia UTC+4), or an error row if matsne could not be queried.")
def today_resource() -> str:
    return json.dumps(matsne.today_documents(), ensure_ascii=False, indent=2)


@app.resource("court://decision/{decision_document_id}/{instance_id}")
def court_decision_resource(decision_document_id: int, instance_id: int) -> str:
    return json.dumps(ecd.get_decision(decision_document_id, instance_id),
                      ensure_ascii=False, indent=2)


@app.resource("supreme://case/{case_id}/{palata}")
def supreme_case_resource(case_id: int, palata: int) -> str:
    return json.dumps(supreme.get_case(case_id, palata),
                      ensure_ascii=False, indent=2)


@app.resource("constitutional://act/{legal_id}")
def constitutional_act_resource(legal_id: int) -> str:
    return json.dumps(constcourt.get_act(legal_id), ensure_ascii=False, indent=2)


@app.resource("echr://case/{itemid}")
def echr_case_resource(itemid: str) -> str:
    return json.dumps(echr.get_case(itemid), ensure_ascii=False, indent=2)


def main():
    app.run()


if __name__ == "__main__":
    main()
