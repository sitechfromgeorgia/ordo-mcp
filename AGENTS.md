# AGENTS.md — Ordo (Georgian public-data research MCP)

## What this is

Python wrappers for Georgia's public data — legislation and courts, registries, accounting / audit
supervision, public procurement, municipal platforms — plus a single MCP server exposing everything as
tools/resources/prompts for AI agents that assist lawyers, analysts and researchers (the server is
built for *other people's* agents — keep tool descriptions self-explanatory and outputs citeable).

**Scope rule (owner, 2026-12-03):** wrap every anonymous capability of a source (searches with all
their filters incl. city / municipality, calculators, statistics, classifiers, news, document lists);
never drop a source or a page for "low legal value". The hard limits stay: no CAPTCHA / login /
access-control bypass, polite pacing, no bulk / "all pages" helpers, personal-data rules below.

Modules:

- **`matsne_api.py`** — matsne.gov.ge legislation (საკანონმდებლო მაცნე)
- **`matsne_reconstruct.py`** — unofficial "current wording of one article" for paywalled subordinate acts:
  parses the free amending acts' instructions and applies the unambiguous ones (pure text, no HTTP;
  `MatsneAPI.reconstruct_article` fetches)
- **`court_api.py`** — court practice: `EcdCourtAPI` (ecd.court.ge common courts) +
  `SupremeCourtAPI` (supremecourt.ge cassation + Grand Chamber + hearing schedule); also the shared
  `_BaseAPI` core and the SSRF guard
- **`court_registers_api.py`** — party-searchable court registers: ecd public notices (CPC art. 78),
  ecourt.ge insolvency filings, Tbilisi City Court hearing schedule
- **`higher_courts_api.py`** — apex courts: `ConstitutionalCourtAPI` (constcourt.ge) +
  `EchrAPI` (HUDOC case law + HUDOC-EXEC execution supervision)
- **`parliament_api.py`** — `ParliamentAPI` (info.parliament.ge): bills and their legislative history
- **`research.py`** — `LegalResearch`: cross-source citation verification + article practice search
  (takes the wrapper instances; no HTTP of its own)
- **`supreme_practice_api.py`** — `SupremePracticeAPI`: Supreme Court analytics (generalizations,
  recommendations, explanations, decision collections, ECHR translations, journal)
- **`agencies_api.py`** — administrative bodies: MoF tax dispute council, Revenue Service disputes
  + guidance (InfoHub API), competition agency, Public Defender, procurement disputes, Bar ethics
- **`regulators_api.py`** — regulators: ComCom, National Bank (legal acts, AML/CFT sanctions,
  supervisory measures), GNERC, High Council of Justice, Civil Service Bureau library
- **`nbg_registers_api.py`** — `NbgRegistersAPI`: NBG public registers (licensed commercial banks,
  microbanks, payment service providers, securities-market participants), non-bank register file links
  + stdlib XLSX parser for the microfinance register, and the supervision directories/applications
  register (`__NEXT_DATA__` / gateway API; 1 h per-instance cache)
- **`sao_api.py`** — State Audit Office reports/documents + the Personal Data Protection Service
  (pdp.sao.ge) with its archive (oldpdp.sao.ge) and journal (journalpdp.sao.ge)
- **`anticorruption_api.py`** — officials' asset declarations (with 200-HTML WAF/blocked detection
  and IDFI XLSX/FOI fallback notes), political finance monitoring (donations, advertising, salaries,
  party declarations), FARA register
- **`anticorruption_registers_api.py`** — `FitrAPI` (Foreign Influence Subjects Registry
  fitreg.napr.gov.ge: entities, applications, entity/application detail, explicit annex PDF text),
  `NbePublicNoticesAPI` (nbe.gov.ge public notices — metadata + PDF link only; PDFs contain debtor
  name/home address/11-digit number and are NEVER auto-fetched), `ComcomRegistryAPI`
  (registry.comcom.ge public licences + seizures; `/Organisation.aspx` and other tabs are compromised
  cloaked spam and are blocklisted/never requested)
- **`fiscal_budget_api.py`** — `FiscalBudgetAPI` (fiscal.ge open budget data, CC BY 4.0: dataset
  catalogue, annual national expenditure 2004–2026, ministry/major-programme series, municipal
  expenditure 2015–2025) and `MofBudgetAPI` (mof.ge official municipal XLSX list/parse + annual
  functional-classification XLSX; one workbook per call, unit/verified flags, stdlib XLSX parser)
- **`public_money_registers_api.py`** — `NasapSOEAPI` (NASP 92 state-shareholding enterprises XLSX,
  share normalization), `RdaCoopAPI` (RDA 287 agricultural cooperatives XLSX, sparse-cell safe),
  `InnovationStatusAPI` (innovation-status awarded companies, 21 live, no grant amounts); all Tier 2
  opt-in with link-out fallbacks
- **`sanctions_api.py`** — `SanctionsAPI`: cached screening of official sanctions lists (US OFAC SDN,
  UK FCDO/OFSI, EU consolidated, UN Security Council) + MDB debarment (World Bank, EBRD, IDB);
  streaming/cached downloads under state_dir; `screen`, `debarment`, `list_status`, `refresh`;
  name matches `name_only`, 9-digit registration-code matches `id_confirmed`, cross-debarment groups
- **`ip_api.py`** — `SakpatentiAPI`: trademarks, patents, industrial designs (single lookups only)
- **`registries_api.py`** — public registries (anonymous endpoints only): companies, real estate,
  liens, movable pledges, lawyers, law bureaus, notaries, procurement supplier lists, mediators,
  insolvency practitioners / private enforcers (NBE), auditors (SARAS), GIAC arbitrators, Revenue
  Service special-status lists, plus companyinfo.ge (Transparency International's company/people
  graph) and the Geostat business register. `CompanyRegistryAPI.company_detail` /
  `company_detail_by_id_code` read the enreg public entity card, application history and document
  links (CAPTCHA removed; `show_app` applicant PII deliberately excluded; 11-digit numbers scrubbed).
  `CompanyInfoAPI` covers 14 read endpoints: advanced filter-only company search (23 statuses,
  address/email/legal_form/registration date range), single-word people search + nationality/address
  filters, entity typeahead (`company/{q}`, `person/{q}`), connections graph (`relationship-graph`
  levels 1–4, `graph-card-flags`), metadata/countries, `person_info`/`company_info`; `company()` keeps
  beneficiaries (state-programme beneficiaries — NOT beneficial owners), privatization counts/lists,
  manufactured_in_georgia, report `file_id`/`pdf_url` (`/reportal/` allowed, `/uploads/` robots-
  disallowed & scrubbed), row-level nationality/sanction/declaration flags; 11-digit PNs withheld.
  `InsolvencyAPI.get` reads the InsolvencyInner detail + attachment links (optionally bounded PDF text);
  `StateAuditAPI.annual_reports` adds SAO annual activity reports 2016–2025; `KutaisiDocumentsAPI`
  adds council sessions/detail (agenda + host-locked PDF links)
- **`saras_api.py`** — SARAS (saras.gov.ge) beyond the auditor registers: `SarasRegistersAPI` (public
  notices served by publication, certified accountants, AML/CFT registers of accountants and accounting
  firms) and `SarasGuidanceAPI` (FAQ, document / list pages, news)
- **`reportal_api.py`** — `ReportalAPI`: reportal.ge (SARAS reporting portal), anonymous content only:
  SARAS orders with the parsed order PDF, the reporting-entity register (search, autocomplete,
  per-entity audit and group tabs, slow profile), the public-interest-entity list, disclosure
  statistics, form option lists, news / pages / site search / static documents, `size_category` from
  the LIVE law (matsne 3311504)
- **`tenders_ge_api.py`** — `TendersGeAPI` (OWNER-AUTHORIZED Tier 2 opt-in tenders.ge private/corporate
  tenders: GET-only search with strict exact-date filters, tender detail with deadline UTC+4 and
  link-only attachments, selected company/group pages; login-gated proposal/result tabs never touched;
  every result carries the ToS warning)
- **`municipal_api.py`** — MSDA platforms on api.municipal.gov.ge: `TbilisiComplaintDecisionsAPI`
  (decisions.tbilisi.gov.ge), `MsdaSiteAPI` (msda.ge CMS + service centres), `MunicipalCalendarAPI`
  (calendar.ms.gov.ge events), `MunicipalInfrastructureAPI` (build.municipal.gov.ge works, tenders,
  contractors, **advanced search, work types/classificators, category tree, regions/districts,
  municipality JSON selector, public file URLs**), `MunicipalPetitionsAPI` (idea.municipal.gov.ge petitions)
- **`msmaps_api.py`** — `MsMapsAPI` (ms.gov.ge/msmap, the national municipal map: what is at a point /
  cadastral code, text search, layer catalogue + metadata, public WFS layer features incl. Tbilisi
  Architecture construction permits, object details, parcel geometry, result geometry, permits/application
  layer) and `MsApplicationsAPI` (letters.ms.gov.ge public register of applications: multi-municipality /
  all municipalities + exact number + sort, category catalogue, one case with the municipality's answers,
  decoded status/result labels and attached drawings)
- **`tbilisi_api.py`** — `TbilisiArchitectureAPI` (docs.tbilisi.gov.ge/architect: permits, approvals,
  GAP, decision PDFs), `TbilisiCouncilAPI` (tbsakrebulo.gov.ge ordinances, resolutions, drafts,
  sessions), `TbilisiPropertyAuctionAPI` (auction.tbilisi.gov.ge finished auctions, lots, agency orders)
- **`property_permits_api.py`** — `EAuctionAPI` (eauction.ge state / municipal property lots),
  `TcsaAPI` (tcsa.gov.ge permits for special-importance objects + register of high-risk technical
  objects), `KutaisiDocumentsAPI` (kutaisi.gov.ge document register), `PotiDocumentsAPI` (poti.gov.ge)
- **`procurement_api.py`** — public procurement: `ProcurementAgencySiteAPI` (procurement.gov.ge news,
  market-research notices, document pages), `DrcSiteAPI` (Dispute Resolution Council e-library + news),
  `ConstructionPricesAPI` (cpp.procurement.gov.ge reference prices), `EProcurementAPI`
  (tenders.procurement.gov.ge guest view: tenders, bids, results, contracts + payments, CMR, CON, SMP,
  ePLAN, market research, organisations, CPV)
- **`tendermonitor_api.py`** — `TenderMonitorAPI`: tendermonitor.ge public tender analytics (CSRF
  session bootstrap; tender search with filters/sort, one tender, bounded organization summary;
  independent Tier 2 mirror of the official e-procurement system with risk flags)
- **`person_search.py`** — `PersonSearch`: one cross-registry person lookup (pure aggregation over
  the wrapper instances; no HTTP of its own)
- **`business_common.py`** — shared contract for Georgian business search: normalized `record()`,
  phone/email/domain/social/name/city normalization, identity keys, 30 canonical categories and 25 cities
  (ka/en/ru), `BusinessSource` base class (fixed `OrdoMCP/0.5` UA, >= 1.3s pacing, structured errors)
- **`business_api.py`** — `BusinessSearch`: parallel fan-out across registers + directories/catalogues,
  union-find dedupe, SQLite TTL response cache (`state_dir()/business_cache.db`, `ORDO_BUSINESS_CACHE=off`),
  SSRF- and robots-guarded `probe_website`, pure `dedupe_plan`, and live `health`
- **`business_directories_api.py`** — directory adapters (`YellSource`, `BiznesebiSource`, `City24Source`,
  `MadlobaSource`; `SOURCES`)
- **`business_catalogs_api.py`** — catalogue and association adapters (`GoBatumiAPI`, `TradeWithGeorgiaAPI`,
  `CompaniaAPI`, `BagAPI`, `IccaAPI`, `EugbcAPI`, `AmchamAPI`; `SOURCES`)
- **`business_extra_dirs_api.py`** — additional regional & national directory adapters (`InfoAjaraSource`,
  `PhonebookSource`, `KompasSource`, `IbnSource`; `SOURCES`)
- **`business_verticals_api.py`** — vertical sector adapters (`Doc100Source`, `MedicardSource`, `KorterSource`,
  `WineGovSource`, `GetWineSource`, `FixupSource`; `SOURCES`)
- **`business_new_dirs_api.py`** — 1020.ge (`P1020Source`: SSR categories + `/ajax/get-businesses.php`
  search + detail; 9-digit ID codes, legal names; 11-digit sole-proprietor codes withheld) and dentos.ge
  (`DentosSource`: dental-clinic vertical, SSR listings + text/address search + `*.dentos.ge` profile
  subdomains treated as source profiles, never as the clinic's own website; `SOURCES`)
- **`business_catalogs_more_api.py`** — `ExpertClubSource` (Tier 1: 67k places, 39 cities, SSR
  city/category browse + JSON-LD detail; JS-only search), `LariSource` (Tier 2 opt-in: SSR category /
  `/search/12/<q>` catalogue, ToS republication restriction) and `MarketSource` (Tier 2 opt-in: legacy
  static 57-category catalogue, robots 404, no search/details); `SOURCES`
- **`business_dossier.py`** — `BusinessDossier` + `analyze_website_html`: one-call public-data company
  dossier (registers, governance, reportal, procurement, permits, liens, SSRF+robots-guarded website
  tech/digital-readiness profile, objective `digital_gaps` / `activity_signals`, provenance)
- **`deadlines.py`** — `DeadlineCalculator`: procedural deadlines computed from the LIVE norms
- **`state_fee.py`** — `FeeCalculator`: court state fees (სახელმწიფო ბაჟი) from the LIVE CPC art. 39
- **`pdf_text.py`** — PDF text extraction/search with legacy Georgian font repair

**Files:** the modules above, `SKILL.md` (reference docs), `mcp_server.py` (MCP server),
`smoke_offline.py`, `tests/` (offline suite + `fixtures/`), `pyproject.toml`, `uv.lock`, `AGENTS.md`,
`README.md`, `CHANGELOG.md`, `LICENSE`

## Key facts

- **Dependencies only where they buy real capability.** The site wrappers are stdlib-only and
  should stay so (they are plain HTTP + parsing). `pdf_text.py` needs `pypdfium2` (Apache/BSD,
  prebuilt wheels) — imported lazily, so every other module imports without it. Adding a
  dependency is fine when a feature needs it; prefer permissive licenses (the project is MIT —
  AGPL libraries such as pymupdf are out).
- **MCP:** `mcp>=1.0.0,<2.0.0` — the `<2.0.0` pin is required: mcp 2.x removed `mcp.server.fastmcp`.
- **Tests:** an offline suite (no network, fixtures under `tests/fixtures/`) — 1096 tests in 40 files (+ `tests/conftest.py`, which points `ORDO_STATE_DIR` at a temp dir per test and sets `ORDO_CREDENTIAL_STORE=off`) —
  plus `smoke_offline.py` (7 checks). There is no CI/CD. Live behaviour is checked by each wrapper's
  `__main__` test (hits the real internet; HUDOC and supremecourt.ge rate-limit if run repeatedly).
  Run the offline suite before and after every change.
- **Layout:** flat modules, no build-system / packaging config in `pyproject.toml` (run from the
  repo root with `uv run`; modules are not installed as a package). `[project.optional-dependencies]
  dev` holds pytest.
- **Git:** remote `https://github.com/sitechfromgeorgia/ordo-mcp.git`, branch `master`. Author identity
  `Sitech From Georgia <sitechfromgeorgia@example.com>` is set in repo-local config. `docs/` and
  `index.html` are unrelated untracked scratch files — stage files explicitly, never `git add -A`.
- **Work directly on `master` (owner's rule).** Do not create feature branches or pull requests for
  this repo: commit to `master` and push `master`. If the checkout is on another branch, move the
  work to `master` first. Installed copies (the owner's opencode clone, other users) update with
  `git pull` on `master`, so anything left on a branch never reaches them.

## Commands

```sh
# offline (no network)
uv run --no-project --with pytest --with "mcp>=1.0.0,<2.0.0" --with pypdfium2 python -m pytest -q tests
uv run python tests/test_courts.py          # every tests/test_*.py also runs as a plain script
uv run python smoke_offline.py              # 7 import/parse checks, no network
uv run python -c "from mcp_server import *" # verify imports

# live (real internet)
python matsne_api.py                        # live test: matsne legislation
python matsne_api.py --login                # USER ONLY, interactive: one sign-in, saves the session cookie (never the
                                            # password) outside the repo; prints non-secret diagnostics on failure.
                                            # An agent never runs it, types or asks for the password
python matsne_api.py --login-gui            # USER ONLY: the same sign-in in a window (tool matsne_login_window opens it)
python matsne_api.py --logout               # end the saved session on matsne + delete the file
python matsne_api.py --auth-check           # live test: signed-in (paid) access; uses the --login session or
                                            # MATSNE_USERNAME / MATSNE_PASSWORD in the USER's own shell - prints no secrets
python court_api.py                         # live test: ecd + supreme + grand chamber
python court_registers_api.py               # live test: court notices, insolvency, hearings
python higher_courts_api.py                 # live test: constcourt + echr (HUDOC) + HUDOC-EXEC
python parliament_api.py                    # live test: parliament bills
python research.py                          # live test: verify_citation + research_article
python supreme_practice_api.py              # live test: Supreme Court analytics (~30 requests)
python agencies_api.py                      # live test: all administrative bodies
python regulators_api.py                    # live test: regulators (~10 min; comcom.ge is slow)
python sao_api.py                           # live test: State Audit Office + PDP service + archives
python anticorruption_api.py                # live test: declarations (paced 5 s), political finance, FARA
python ip_api.py                            # live test: Sakpatenti (paced 3 s)
python deadlines.py                         # live test: deadline calculations
python state_fee.py                         # live test: state-fee calculations
python registries_api.py                    # live test: all registries (prints CHECK lines; exit 1 on failure)
python saras_api.py                         # live test: SARAS notices, registers, FAQ, documents, news (paced 1 s, ~45 s)
uv run --no-project --with pypdfium2 python reportal_api.py  # live test: reportal.ge (~20 requests; the order PDF needs pypdfium2)
python municipal_api.py                     # live test: MSDA platforms (decisions, msda.ge, calendar, build, idea)
python procurement_api.py                   # live test: procurement site, DRC, cpp, e-procurement (paced 1.5 s)
python person_search.py                     # live test: person_find fan-out
python business_api.py                      # live smoke: all 29 business sources + Batumi hotels dedupe + cache check
python business_bia_api.py                  # live check: BIA categories/listing/search/detail
python tenders_ge_api.py                    # live check: tenders.ge search/detail/org (opt-in Tier 2)
python fiscal_budget_api.py                 # live check: fiscal.ge + MOF XLSX
python public_money_registers_api.py        # live check: NASP SOE, RDA coops, innovation status
python anticorruption_registers_api.py      # live check: FITR, NBE notices, ComCom registry
python sanctions_api.py                     # live check: sanctions/debarment cache screen
python business_directories_api.py          # live test: yell, biznesebi, city24, madloba
python business_catalogs_api.py             # live test: gobatumi, tradewithgeorgia, compania, associations
python business_extra_dirs_api.py           # live test: infoajara, phonebook, kompas, ibn
python business_verticals_api.py             # live test: 100doc, medicard, korter, wine_gov, getwine, fixup
python business_new_dirs_api.py             # live test: 1020.ge + dentos.ge
python business_catalogs_more_api.py        # live test: expertclub, lari, market (opt-in sources)
python nbg_registers_api.py                 # live test: NBG registers, MFS XLSX, directories/applications
python tendermonitor_api.py                 # live test: tendermonitor.ge search, tender, organization
python business_dossier.py                  # live test: full public-data company dossier + web profile
uv run python pdf_text.py                   # live test: PDF extraction (needs pypdfium2)
uv run mcp_server.py                        # start MCP server (stdio transport)
```

On Windows the `__main__` tests print Georgian. Most of them reconfigure stdout to UTF-8; if one
raises `UnicodeEncodeError` (e.g. `matsne_api.py`), run `$env:PYTHONIOENCODING="utf-8"; python <file>`.

Offline test files: `test_parsers`, `test_matsne_search`, `test_matsne_text`, `test_matsne_auth` (20;
login / paywall / `changes`), `test_parliament`,
`test_research`, `test_matsne_reconstruct` (33; parser patterns, statuses / confidence, law ground
truth, disk cache + incremental refresh, per-call cap, consolidated short-circuit, nothing written in the repo),
`test_courts` (71), `test_deadlines_fees` (37), `test_agencies` (38; agencies, regulators,
SAO report page), `test_registries` (43; incl. the supplier-list `q=` path), `test_saras` (22),
`test_reportal` (29), `test_municipal` (47), `test_msmaps` (24), `test_tbilisi` (34), `test_property_permits` (33), `test_procurement` (31), `test_person_search`
(22 sources), `test_business` (46; core, merge, cache, fan-out, probe_website, MCP tools, search → name / company_key
round trip, website normalization, structured errors),
`test_business_catalogs` (31; gobatumi, tradewithgeorgia, compania, 4 associations),
`test_business_directories` (20; yell, biznesebi, city24, madloba), `test_business_extra_dirs` (10;
infoajara, phonebook, kompas, ibn), `test_business_verticals` (31; 100doc, medicard, korter, wine_gov,
getwine, fixup), `test_business_dossier` (22;
website tech analyzer, SSRF/robots web_profile, parallel dossier assembly, privacy scrubbing),
`test_party_declarations`,
`test_ssrf_guard`, `test_mcp_registry` (tool registry + wrapper-signature binding: every tool
argument must exist on the wrapper method it calls). `tests/_harness.py` is the tiny runner that
lets each file run without pytest. Fixtures under `tests/fixtures/` are verbatim captured pages /
JSON (deadline norms in `fixtures/deadlines/norms.json` — rebuild with a script calling
`DeadlineCalculator._article` if a norm is renumbered). The `saras`, `reportal`, `municipal`,
`procurement` and `business` fixtures have personal numbers, private names, e-mails and phones
replaced by synthetic values (tests enforce it for `municipal` and `business`) — keep it that way
when re-capturing.

### Claude Desktop config

```json
{
  "mcpServers": {
    "ordo": {
      "command": "uv",
      "args": ["--directory", "PATH_TO_REPO", "run", "mcp_server.py"]
    }
  }
}
```

### opencode config

`~/.config/opencode/opencode.jsonc` (or a project `opencode.json`). `command` is ONE array and the
key is `mcp`, not `mcpServers`; the first start resolves dependencies, so keep a generous `timeout`:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "ordo": {
      "type": "local",
      "command": ["uv", "--directory", "PATH_TO_REPO", "run", "mcp_server.py"],
      "enabled": true,
      "timeout": 60000
    }
  }
}
```

Optional paid matsne account (the user's OWN): easiest, the agent calls `matsne_login_window` (with the user's
consent) and the user signs in in the window on their screen; or the user runs
`uv --directory PATH_TO_REPO run python matsne_api.py --login` once in a terminal (no restart, no password in any
config; the session file `%APPDATA%\ordo-mcp\matsne_session.json` / `~/.config/ordo-mcp/` is a credential while the
session lives). Alternative: add `"env": {"MATSNE_USERNAME": "…", "MATSNE_PASSWORD": "…"}`
to the Claude Desktop entry, or `"environment": {…}` to the opencode entry. Never put credentials in the
repo, a test, a log or a chat message; an agent must not type or ask for the password.

The owner's opencode runs a separate clone (`C:\Users\Louie\ordo-mcp`), not this working directory:
after pushing `master`, run `git pull` there or opencode keeps serving the old tool set. Restarting the OpenCode
window is NOT enough: the MCP servers are children of the background service `opencode-cli.exe serve --service`,
which survives the window (seen 2026-12-01: ordo still ran the 12:24 code after a 13:21 window restart). Check with
`Get-CimInstance Win32_Process | ? CommandLine -match mcp_server` and stop that service (or reboot / sign out) to load new code.

## Architecture

### Legislation wrapper (`matsne_api.py`)

- `MatsneAPI` class — wraps 12+ undocumented JSON endpoints reverse-engineered from Drupal JS
- `DocumentMeta` dataclass — structured container for document metadata
- Rate limit: 0.3s between requests (configurable), exponential backoff on retries (2 retries)
- Cookie tracking for session persistence across requests
- **Access Denied handling:** matsne answers bot detection AND unknown / restricted ids, parts and
  publications with the same 840-byte HTML page, HTTP 200. Every JSON method reports
  `{"error": ..., "blocked": True}` (lists: `[{"error"...}]`) — never `[]` or "Invalid JSON". The two
  causes cannot be told apart; a genuine `[]` from back references means no citers (or an unknown id)
- **Search:** default `query_target=title` (titles only; `text` = inside bodies, `all` = extended).
  Form fields: `query_target`, `type` (main/all), `group`, `issuer`, `label` (18 topics), `number`,
  `signing_date_*`, `registration_code`, `publishing_date_*`, `status` (active/expired/toBeActivated),
  `sort` (8 values), `limit` (any 1..200; >200 clamped), `page` (the wrapper is 0-based, the site 1-based).
  `additional_status` (normative/informative) is NOT wrapped. Panel colour = status (success active,
  danger expired, info toBeActivated). The exact total (`with_total`) exists only in the non-ajax page;
  the ajax answer has pagination links only (`has_more`, last page)
- **Text pipeline:** `_body_html` (body ends before `document-changes-bottom` / `<!--dialogs-->`),
  `_split_articles` (candidate sources + end rules; superscripts: any digit-only `<sup>` /
  `vertical-align:super` span → ¹²³, zero-width characters stripped), keys always `N` / `N^S`.
  `get_document` pages its text (`max_chars` / `offset` / `next_offset`) and has `include_*` flags;
  `list_articles` / `get_articles` (ranges, 30 cap) share the same splitter, so every listed key can
  be fetched. `compare_versions.modified` is a key list, the diffs are in `diffs` (`max_articles`)
- **Paid access / login (optional):** matsne sells the consolidated versions of SUBORDINATE acts (orders,
  resolutions); signed out it answers EVERY `?publication=N` of such an act with the ORIGINAL text (HTTP 200)
  plus the notice "… კონსოლიდირებული ვარიანტის ნახვა ფასიანია". `_access_fields()` puts `authenticated` on
  every text-bearing result and `paywalled` / `text_version: "original"` / `access_warning` on a paywalled
  one; `compare_versions` refuses a paywalled act (`error_code: "paywalled"`). Session sources, in order:
  (1) the file saved by `--login` (`session_file_path()`: `$ORDO_STATE_DIR`, `%APPDATA%\ordo-mcp`,
  `~/.config/ordo-mcp`; session cookies + `saved_at` only), checked once per file version with `GET /ka/user`
  (`_activate_saved_session`; signed out → `saved_session_expired` + `login_command()`, never looped; a new
  file is picked up without restart); (2) `MATSNE_USERNAME` / `MATSNE_PASSWORD` (read at login time, never
  stored / logged / returned). Neither → anonymous, no extra request. Paywalled anonymous results and
  `account_status().how_to_enable` tell the agent to OFFER the paid mode: tool `matsne_login_window`
  (`open_login_window()` → a separate `--login-gui` tkinter process, never on the MCP stdio pipes) first, then
  this install's terminal command, then the env variables. The window's **Remember password** keeps the account in the
  Windows Credential Manager (`ordo-mcp/matsne.gov.ge`; never a file) and the server then re-logs in by itself;
  `--logout` forgets it; `ORDO_CREDENTIAL_STORE=off` disables it. An agent never reads that store.
  `_login_post` follows redirects by hand (≤ 5 hops, GET only, https + matsne host), records `_login_trace`
  (status, masked path, cookie NAMES); `_store_cookies` drops deleted / expired cookies; `_login_diagnose`
  → `login_diagnostics()` is what `--login` prints on failure.
  `get_document_html` → `_auth_refetch` signs in lazily (first paywalled or denied page), `_login` submits
  the Drupal form ONCE; `LOGIN_FATAL` codes (bad_credentials, captcha_required, account_blocked, …) are never
  resubmitted in the process, network errors twice at most (5 min apart), an expired session (signed-out
  `<body class="not-logged-in">` while state `ok`) is renewed once, not within 5 min of the last login.
  A login CAPTCHA is reported, never worked around. `account_status()` = tool `matsne_account_status`
- **`changes()`** (tool `matsne_law_changes`): versions picked by index or date (default previous → current);
  modes `article_diff` (key lists + per-article diff, new `text`, `amended_by`), `amending_acts_only` (paywalled:
  the amending acts' own text, which is free), `text_diff`, `no_change`, `no_versions`
- **Unofficial article reconstruction** (`matsne_reconstruct.py`, tool `matsne_reconstruct_article`): for a
  paywalled act, `reconstruct_article(article, doc_id|law, part)` returns the original article, every amending-act
  instruction touching it (verbatim, chronological, `status` applied / not_applied + reason / unparsed) and
  `reconstructed_text` from the unambiguous ones only (whole article / numbered part / sub-point replaced, added or
  repealed - repeal = `(ამოღებულია - dd.mm.yyyy, №N)` keeping the old `;`/`.`; title, note; exact word replacement
  when the words occur once in the unit). `confidence` high = all relevant applied and no unattributed instruction
  in the act's history; else partial / none. Entry-into-force clauses are quoted (`future_dates_in_entry_into_force`)
  but never evaluated. Not paywalled (law, subscriber) → `mode: "consolidated"`, the real article. Index:
  `amendment_index()` keeps each amending act's PLAIN TEXT (parsed on load, `PARSER_VERSION`) in `_RECON_MEM` and in
  `state_dir()/amendment_index/<doc>.json.gz`; missing acts (vs the current page's list) are fetched oldest first,
  `max_fetch` per call (default 20, cap `RECON_MAX_FETCH_CAP` 60), `complete` / `acts_indexed` / `acts_total`.
  Parser: amending act split into its own articles (quote-aware); the intro line is cut after the act citation
  (`)`, `შეტანილ იქნეს ცვლილება და`, act words); a citation whose last `№N` differs from the target's, or a quoted
  „… ცვლილების შეტანის …“ title, is another act (`other_act`); `N. 28-ე მუხლის:` / `ა) მე-5 პუნქტის:` lines are
  context for the items below; `თავი` / `კარი` additions are split into per-article instructions. Measured on laws
  (old publication + amending laws vs matsne's consolidated article, 4 codes, 182 changed articles): 52 of 54 `high` results matched matsne's consolidated text exactly (the 2 misses: typos matsne fixed silently, in no amending act); 100 of 122 `partial` and 0 of 6 `none` matched.
  Main failure patterns: renumbering (an "added" article that already exists), tables, Constitutional Court judgments,
  chapters named by words, editorial corrections. Article notes: a "შენიშვნა" is owned by the sub-point ("ამ
  ქვეპუნქტ…", or ends with ';'), the part ("ეს ნაწილი…", or mid-article) or is the article's final note; punctuation
  is never invented. CHECKED AGAINST THE PAID consolidated text (owner's session, 2026-12-01): Resolution №257 - 74
  `high`, all identical or cosmetic, 1 `partial` (correct); Order №996 (402 acts, 231 articles) - 205 `high` (132
  identical, 64 cosmetic, 8 differ only by matsne's own typo fixes / source junk, 1 not yet in force), 26 `partial`.
  Details and the patterns this added (amending act rewritten by a later act, word ordinals, examples, embedded
  forms, unclosed quotes …) in SKILL.md. The original article comes from `split_articles_text` + `article_map`
  (plain text; for an order the approved instruction's articles), not the markup splitter. Fixtures:
  `tests/fixtures/matsne/reconstruct/` (free amending-act texts only - NEVER commit paid consolidated text)
- `check_status` statuses: active / active_until (future expiry) / expired / unknown; `checked_on` =
  Georgia date. Publication feed: `published_on()`, `has_today()`, `today_documents()` use the
  PUBLICATION date and the Georgia date (UTC+4), not the signing date

### Court practice wrapper (`court_api.py`)

- `_BaseAPI` — shared rate-limit (0.3s), cookie tracking, retry, UTF-8 JSON/HTML handling.
  **This is the shared core** — `higher_courts_api.py` and the agency / registry / SAO modules import
  `_BaseAPI` + `_html_to_text` from here, so don't rename/move them without updating those imports.
  Optional members: `NO_RETRY_STATUSES` (empty = old behaviour), `last_status` / `last_headers`.
  Helpers: `_parse_date_input`, `_convert_date`, `DATE_FORMATS_HELP`, `_norm_article_key`
- **SSRF guard:** every "fetch a caller-supplied URL" path (`pdf_text.download_pdf`,
  `supreme_practice` get/verify) uses `_check_public_url(url, allowed_hosts)` + `_safe_opener(allowed_hosts)`.
  The opener connects through `_guarded_create_connection`: it resolves the host ONCE, refuses any
  non-public address and connects to the checked IP (closes the DNS-rebinding gap); TLS still verifies
  the hostname; environment proxies are bypassed; redirects into non-public hosts are refused
  (`tests/test_ssrf_guard.py`)
- `EcdCourtAPI` — ecd.court.ge (ASP.NET): POST+JSON endpoints for classifiers, decision search,
  full-text, court-act verification (barcode; returns `verified`)
- `SupremeCourtAPI` — supremecourt.ge (Laravel-style): GET+HTML endpoints for cassation search,
  full text, download, category/kind codes (POST `/ka/caseGetCategory`: form `_token`, `sKind`,
  `sCategory`, `palata`, `val` 1|2; the token is inline JS on `/ka/cases`), hearing schedule
  (`/ka/schedule`, cards per chamber tab) and Grand Chamber (PDF lists). Rate limiter, ban hold
  and cache are CLASS-level, so every instance in the process (research.py's included) shares them
- **`authority_level`** on every result: 5=Grand Chamber (binding), 4=Supreme cassation,
  3=appeals, 2=first instance — agents weigh precedent by this
- Search behaviour: dates accepted in any common format and sent as `YYYY/MM/DD`; 30 results/page with
  unstable ordering across pages (duplicates removed); an empty body is an error. Grand Chamber items
  carry year/date/case_number; the archive ends 2017 (civil), 2014 (criminal), 2009 (admin)

### Court registers (`court_registers_api.py`)

- `PublicNotificationAPI` (ecd.court.ge `/PublicNotification/*`, POST+JSON; currently published notices
  only, ~4 months, not an archive), `InsolvencyAPI` (ecourt.ge `/Insolvency/InsolvencyDocs`, HTML,
  20 rows/page, `dataCount` = total), `HearingScheduleAPI` (tcc.court.ge `POST /ka/Sessions/Search`,
  Tbilisi City Court only; add a court to `COURTS` only after verifying that endpoint on its host)
- Input dates `YYYY-MM-DD` / `DD/MM/YYYY` / `DD.MM.YYYY` converted per site (ecd ISO, ecourt
  `DD.MM.YYYY`, tcc `MM/DD/YYYY`); output ISO. Party text >= 3 chars required; no date-only dumps
- Personal data: matching is by NAME TEXT only (`match: "name_only"`; none of these sources shows a
  personal number); every result carries a bilingual `warning` + `agent_instruction`. No bulk helpers

### Higher Courts Wrapper (`higher_courts_api.py`)

- `ConstitutionalCourtAPI` — constcourt.ge (Laravel + DataTables): GET+HTML search of judicial
  acts (`/ka/judicial-acts`), results link to `?legal={id}` detail pages. Filters `judge[]` /
  `collegium[]` / `defendant[]` / `result[]` / `type[]` take numeric ids from the form
  (`constitutional_filters`); pagination via `page` (last page from the pager links); detail pages
  carry the source `.doc(x)` link and a "ციტირება" string
- `EchrAPI` — HUDOC (hudoc.echr.coe.int): GET+JSON metadata search (`/app/query/results`) +
  full text (`/app/conversion/docx/html/body?library=ECHR&id={itemid}`); default delay 0.5s.
  HUDOC-EXEC (`hudoc.exec.coe.int/app/query/results`, `contentsitename:EXEC`) gives the Committee of
  Ministers' execution status (`EchrAPI.execution_status()`, tool `echr_execution_status`)
- **`authority_level`**: 7=ECHR (supranational, binding on Georgia), 6=Constitutional Court
  (can strike down laws) — above all the domestic court levels in `court_api.py`

### Parliament Wrapper (`parliament_api.py`)

- `ParliamentAPI(_BaseAPI)` — info.parliament.ge is an ExtJS app; its REST endpoints
  (`/law/1/bill`, `/law/1/bill/{id}/billReview`, `/law/1/billReview/{id}/billReviewContent`,
  `/file/1/BillReviewContent/{file_id}`) return JSON/files to plain urllib (no Cloudflare block)
- `search_bills()` newest first, `get_bill()` = stages + votes + committees + file URLs +
  `review_procedure`, `bill_note`, `session_number`, `bureau_number`, `resolution`;
  `get_package_bills()`, `bill_types()`
- Optional egress proxy: info.parliament.ge answers HTTP 403 to datacenter IPs. `_BaseAPI._opener()` is a
  hook (None = direct `urlopen`); only `ParliamentAPI` overrides it, reading an HTTP proxy from
  `ORDO_PARLIAMENT_PROXY` or `~/.config/ordo/egress.json` (`{"parliament_proxy": …}`). Unset = direct

### Research (`research.py`)

- `verify_quote(text, quote)` — normalized exact match at word boundaries, else candidate windows
  seeded from the quote's rarest words + char/word alignment; verdicts `exact` / `close` / `mismatch`
  / `partial` / `not_found`. `mismatch` = a critical token (digit, number word, negation,
  modal/obligation word, time unit, month, article/part reference, list label, only/except/or)
  differs between the quote and the matched span IN EITHER DIRECTION; `differences` /
  `critical_differences` always returned; `matched_text` is whole words only
- `LegalResearch.verify_citation()` — validates ids per source BEFORE any request, fetches the cited
  source (matsne article/document/version, ecd, supreme, constitutional, echr, pdf) and runs
  `verify_quote`; `verify_citations()` = up to 20 quotes, one fetch
- `LegalResearch.research_article()` — article text + Constitutional Court / Supreme Court /
  ecd full-text hits (`article_phrase()` builds the Georgian ordinal: `პირველი`, `მე-2`…`მე-20`,
  `მე-40`, `21-ე`, `361-ე`, `151¹`). Core codes use `"<law genitive> <N>-ე მუხლ"`; non-core laws use the
  formal citation `„<title>“ საქართველოს [ორგანული ]კანონის <N>-ე მუხლ` (type from matsne
  `doc_type`) with `precision: "low"`; `LAW_CONTEXT` maps core codes to the genitive name and Supreme
  Court chamber. Constitutional + ecd hits are fetched and verified (`verified_mentions`,
  `unverified_dropped`); `total_is_page_cap` / `total_approximate`; HTTP 429 is retried (3 s, 8 s),
  then `missing_sources` + `partial: true`. ECHR is not searched here

### Supreme Court analytics (`supreme_practice_api.py`)

- New site lists load via `POST /get-analitics` (`cat=<id>`, CSRF `_token` from the page's inline
  JS + session cookie); cat ids 29, 30, 32, 10, 12, 13, 23 carry data (a global `alldoc`/`searchT`
  search seems to exist but is not wrapped)
- Decision collections: static `/decisions/{civil|criminal|admin|disciplinary|qualification}` pages
- `old.supremecourt.ge`: its PAGES return empty bodies, but ~17 PDFs (2021–24 disciplinary, 2022
  digests) exist ONLY there; its recommendations / explanations / publications indexes are embedded
  as `LEGACY_CATALOG` (from Wayback). `_norm_url` keeps the linked host and items carry `alt_url`;
  `available: null` = not checked (`get(url, verify=True)` probes both hosts). Early-year collection
  links are mostly dead upstream
- Authority: analytical guidance / explanations / collections = 4 with `binding: False` (Grand
  Chamber 5 prevails); ECHR translations = 7 (unofficial translation); research/journal = 1

### Administrative bodies (`agencies_api.py`)

- `authority_level = 1` for all (reviewable by courts), `kind` = administrative / advisory /
  self-regulatory body, `binding` note per item. `_AgencyBase._fetch` keeps the first 300 chars of a
  4xx/5xx body in the error and does not retry 4xx (except 408/429)
- InfoHub (`infohubapi.rs.ge`, header `languageCode: ka` mandatory, `take` < 99): type 16 MoF
  council, 15 RS disputes, 2/4/17 guidance, 5/44/45 individual acts & methodological guidance, 8 laws,
  9 treaties (incl. DTAs), 10 subordinate acts, 83/85/87 municipal resolutions, 12 Constitutional
  Court, 13 CJEU. `receiptDateFrom/To` = decision date (inclusive); `fromDate/toDate` = upload date
  (toDate exclusive). Several types = repeated `types=` (a comma list is HTTP 422). Missing id = HTTP
  204 empty body. `number` is exact and some stored numbers carry a leading space (the wrapper tries
  both). `/api/documents/{id}` is 401 — use `/details`; search rows have no `outcome`
- gcca.gov.ge (10/page; a page past the end re-serves the last page — the pager's active number shows
  it; consumer layout has a commented-out `sm_title`, strip comments before parsing). ombudsman.ge
  (12/page, slugs are global — section only from listings; amicus curiae / special / annual report
  listings). tenders.procurement.gov.ge dispute engine (PHP session: POST filter then GET pages;
  ambiguous organisation names return candidates; free-text org names are ignored — resolve via
  `find_organization`). gba.ge (8/page, Laravel pager gives the last page; Supreme Court Disciplinary
  Chamber + recommendations listings; Disciplinary Chamber rows are `authority_level` 4)
- The Personal Data Protection Service moved to the State Audit Office (`sao_api.py`)

### Regulators (`regulators_api.py`)

All subclass `_AgencyBase`; `authority_level 1`; `search()` returns `{total, page, page_size, items,
complete, truncated, total_note}`, errors are `{"error": ...}` (never an empty list for an unparsed page).

| Body | Class | Source |
|---|---|---|
| ComCom / GNCC | `ComComAPI` | comcom.ge (HTML; filters = base64(JSON) in the URL path) |
| NBG legal acts | `NbgLegalActsAPI` | nbg.gov.ge `/gw/api/pg` (JSON) |
| NBG AML/CFT sanctions | `NbgSanctionsAPI` | same gateway |
| NBG supervisory measures | `NbgSupervisoryMeasuresAPI` | same gateway (HTML in JSON + PDFs, since 2025) |
| GNERC | `GnercAPI` | gnerc.org (HTML + PDF) |
| High Council of Justice | `HcojAPI` | hcoj.gov.ge (HTML + PDF; register frozen at 2023-06-02) |
| Civil Service Bureau library | `CivilServiceBureauAPI` | csb.gov.ge (JSON; a document library, not decisions) |

NOT implemented: CEC (cesko.ge), Labour Inspection (labour.gov.ge → moh.gov.ge) — Cloudflare managed
challenge (`Cf-Mitigated: challenge`), an access control, not bypassed; sis.gov.ge (unreachable);
nasp.gov.ge (no decisions published); NBG Financial Ombudsman (no published decisions); HCOJ
disciplinary decisions as a separate corpus (none — they are inside the council acts).

### State Audit Office and Personal Data Protection (`sao_api.py`)

- `_StrictBase(_AgencyBase)`: a definitive HTTP status (401/403/404/500) is returned at once; only
  network errors and 429/502/503/504 are retried. `anticorruption_api` classes use it too
- `DataProtectionAPI` (pdp.sao.ge, Laravel; the old pdps.ge at a new address): `list(section, page)`
  9/page; detail sections decisions(980) / campaigns(987) / blog(1075), PDF sections recommendations(984)
  / reports(988) / international_decisions(1080) / laws(1063) / bylaws(1064) /
  international_regulations(993) / world_practice(986) / proactive_info(1065); `get("980/8224")`
- `StateAuditAPI` (www.sao.ge, ASP.NET Core): `search_reports` (10/page, server-side filters;
  `filters()` = live option lists; only `total_pages` is known), `get_report(url)` (labels are read from the
  report's OWN header only - the page continues with cards of other reports; the page states the period but NOT
  the audit type, so `audit_type` is None + `audit_type_note`), `documents(section)`
  (presidium_decisions, recommendation_monitoring, municipal_summaries, annual_audit_plan)
- `OldPdpArchiveAPI` (oldpdp.sao.ge, frozen 2024): press/statements/library; its own search is HTTP
  500, so `search_posts` matches titles locally over <= 30 pages and reports `complete` /
  `pages_scanned`; annual reports 2013–2021 exist ONLY here. `PdpJournalAPI` (journalpdp.sao.ge):
  doctrine, PDF links rewritten from the dead journal.pdps.ge host
- Every item: `authority_level=1`, `kind`, `binding`, `doc_type`, citeable `url` / `pdf_url`

### Anti-corruption sources (`anticorruption_api.py`)

- Every result carries `warning` (ka/en/agent_instruction), `source`, `authority_level=1`,
  `kind="public_register"`, `binding`
- `AssetDeclarationsAPI` (declaration.acb.gov.ge, official JSON API `/Api/Declarations`, no paging,
  bare array of FULL declarations, up to several MB): at least one real filter required (years alone or a
  first name alone are rejected — an unfiltered query hangs). `MIN_INTERVAL = 5.0` s; in-process cache;
  no bulk helpers (robots.txt `Crawl-delay: 480` — single on-demand lookups only). `get(id)` only
  works for records seen earlier in the session (the API has no by-id query), otherwise the PDF URL
- `PoliticalFinanceAPI` (monitoring.sao.ge, DataTables): `donations`, `advertisement`, `salaries`
  (names / ID numbers only with `include_personal=True`), `filter_options`, `donation_years`;
  dates must be `YYYY-MM-DD` (dd/mm/yyyy is silently ignored → the wrapper rejects it); ID numbers
  must be full 9/11 digits (the server matches substrings); `y` works on donations only.
  `party_declarations(section, page)` / `party_declaration_files(url)` read the STATIC pages
  `/ka/declarations/annual` and `/ka/elections/<type>` (parliamentary, local, presidential, midterm):
  take the MAIN column (`gr-9`) only — the `gr-3@sm` sidebar repeats every link; PDFs sit under
  `/files/<n>/...`; `party_declaration_files` accepts only declaration pages
- `FaraAPI` (fara-api.sao.ge): `registrants`, `principals`, `registration_forms`, `search`,
  `filter_search`; all anonymous but currently return 0 records (explicit note: NOT proof that nobody
  is registered). GetFaraByID, GeteFilesByRegistrantID, GetOrgNameByUserID answer 401 — not wrapped

### Sakpatenti (`ip_api.py`)

- `SakpatentiAPI`: `search_trademarks` / `search_patents` / `search_designs` / `get_record(kind, id)`
  over `/ka/search_engine/tmsearch_get_data/{N}/` (N: 1 patent, 3 trademark, 4 design) and
  `/ka/search_engine/view/{id}/{N}/`; 20 rows/page
- **robots.txt disallows `/ka/search_engine`.** The project owner decided to include it for ON-DEMAND
  SINGLE LOOKUPS only: one call = one page = one request, >= 3 s pacing, 1 h cache (128 entries), no
  UA tricks, no bulk/"all pages"/export helpers; if a CAPTCHA/login appears, return a structured
  error and do NOT work around it. Georgian-script patent searches often return 0 (use Latin or the
  number). Inventor/designer names and private addresses are omitted

### Deadlines (`deadlines.py`)

- **No durations stored.** `PROCEDURES` maps a procedure to (doc_id, article, part, `near` selector);
  the period is extracted at runtime from the article text (version in force on the start date)
  and returned with the quoted sentence. Ambiguous → `not_computed`, never a guess. 30 procedures;
  `part` may be a superscript string (`"2^1"`); an entry may carry a `special_regime` flag
- Counting regimes (CPC 60–61, CrPC 86, GAC 15, CC 121–127, plus `tax_code` (Tax Code art. 3) and
  `arbitration_law` (art. 7), both days only — `REGIMES[...]["units"]`) and holidays (Labour Code
  "უქმე დღეები" article, found by heading; Orthodox Easter computed) are also read live and
  regex-checked. Holidays for a calculation = Labour Code version at the start date, re-read at the end
  date (end version wins); `as_of_date` pins; before the first Labour Code version = current list
  flagged `conservative`; a transient fetch error → `not_computed`. `holidays(year)` (1900–2099) uses
  the version in force during that year (`changed_during_year`, `uncertain_dates`)
- Contract: every public method returns `{"error", "warning"}` on invalid input (bad `as_of_date` /
  `extra_holidays` are errors, never dropped; day-first formats); `calculate_custom` value is an int
  >= 1 with `MAX_PERIOD` caps; arithmetic overflow → `not_computed` + error
- `admin_*` results carry `special_regime_warning` (live read of APC 21¹⁰⁶(1) / 21¹⁰⁷(1)); criminal results
  get an `interpretation_notes` entry when the last day is non-working. Cache: failures are never
  cached; current-text entries expire after 1 h (`_CURRENT_TTL`)
- Every result carries `warning` (ka/en + agent instruction) that the agent must relay

### State fee (`state_fee.py`)

- **No amounts stored.** `FEE_TYPES` maps a fee type to a CPC art. 39(1) sub-point letter + a
  keyword that must appear in it (renumbering tripwire); percentage/minimum/fixed amounts, the
  per-instance ceilings for individuals/legal entities (39(3)), the magistrate halving (39(2)) and
  the settlement reductions (49(1)–(2)) are read live and regex-checked. Superscript sub-points
  (`ა³`, `ე¹`) are keyed as `ა3`, `ე1`; zero-width spaces are stripped
- `additional_fee_if_mediation_fails` is read live from 39(1)(ა³) (`not_computed` when unparseable);
  `claim_value` must be finite >= 0; `administrative=True` only adds APC 9 to `related_norms`
- Reuses `DeadlineCalculator._article` (shared page cache); exemptions (CPC 46–48, APC 9) are
  returned as `related_norms`, never applied automatically. Warning on every result

### Public registries (`registries_api.py`)

- `_RegistryBase(_AgencyBase)` + `_post_json`; every result has `warning` (personal data, reference
  only, official extract prevails). Inputs are validated: `_ident()` = 9-digit company code or
  11-digit personal number, `_cadastral()` = dotted cadastral code
- **Person search by name** is supported wherever the source supports names (enreg participations and
  applicants: exact first + last name; naprlmr liens: words in any order; naprlmr/naprweb application
  books; companyinfo people; Geostat head/partner; gba / notaries / mediators / NBE / GIAC / SARAS
  lists). Every person-capable hit carries `match: id_confirmed | name_only`; name results add
  `identity_warning`; the WARNING says a name match is not an identity match. Cross-source lookup is
  `person_search.py`
- `CompanyRegistryAPI` — enreg.reestri.gov.ge `/_dea/main.php` (form POST, PHP session: GET
  `?m=new_index` first; pages = re-POST `p=N` after the filter): `find_legal_persons` (+ legal-form /
  e-mail filters `s_legal_person_form`, `s_legal_person_email`; the address field returns HTTP 500),
  `find_participations2` (name fields `s_participants_firstname/lastname/citizenship`),
  `search_applicants` (`m=search_people`: `s_people_idnumber/firstname/lastname`; `s_people_orgname`
  is dead), `search_app` (`APP_TYPES` mirrors the live form incl. 66 state-forced deregistration,
  40/41 dissolution, 48 conformity)
- `PropertyRegistryAPI` — maps.gov.ge `/map/portal/search` → `/lr/bo/mg/getinfo.alpha?lbl=…`
  (parcel card: owners + document list with `bs.napr.gov.ge/GetBlob` PDF extracts, readable by
  pdf_text); naprweb.reestri.gov.ge `/api/search` JSON (dates `DD-MM-YYYY`)
- `LienRegistryAPI` — naprlmr.reestri.gov.ge `/api/searchlien` (`flType` 1 seizure / 3 prohibition /
  7 registration prohibition / 2 tax lien; `flObjectType: "3"` + `flObject` = cadastral code PREFIX;
  `flIdnumber` = ID code; `flName` = AND of word substrings, order-independent); `applications()` =
  `/api/searchapp` (`flPerson` = ordered phrase or ID code; `flSubjectType` list required).
  `MovablePledgeAPI` — mmr.reestri.gov.ge (form POST + `c=mortgage&m=show_lien_details&app_id=`;
  owner/debtor + item serial only — NO creditor search; the site returns all rows at once → paged
  locally; `new_registrations()` = `m=search_app`, 5/page)
- `LawyerRegistryAPI` — gba.ge `ajax/employers/ka-<hash>.json` (hash read from the members-list
  page, known URL as fallback, cached per instance); `LawBureauRegistryAPI` (gba.ge inline `var data`);
  `NotaryAPI` — api.my.gov.ge `NotaryBureaus/*` (headers `Content-Language: ka-ge`, `DeviceTypeId: 1`;
  regions: თბილისი / აჭარა / რაიონები; `offset` up to the region size returns all bureaus in one call;
  the `address` / `phoneNumber` keys no longer exist); `ProcurementListsAPI` — procurement.gov.ge
  `/ka/News/List?category=4|3|5` (black/white/warned; pager gives total_pages, pages past the end repeat
  the last page). `search()` uses the site's server-side `q=` first for queries of 3+ characters
  (`search_mode: "server"`, <= 20 result pages; "ვერ მოიძებნა" = a real "not listed") and scans every
  page (`"scan"`) only for shorter queries or when the q request failed / was ignored; hits carry
  `matched_in` (title | text) and `match`
- `MediatorRegistryAPI` (mediators.ge HTML), `InsolvencyPractitionerAPI` (`api.nbe.gov.ge/api/public-info/insolvent`
  and `/private-executor`, header `locale: ka`), `AuditorRegistryAPI` (saras.gov.ge auditors / audit
  firms with all filters and detail tabs — see the SARAS section), `ArbitratorRosterAPI` (giac.ge/arbitrators),
  `RevenueServiceListsAPI` (rs.ge jsGrid `RsGe.Module/<Controller>/<Action>` with the page's own
  `__RequestVerificationToken`; individuals' rows are returned without name / personal number)
- `CompanyInfoAPI` — api.companyinfo.ge `/api/*` JSON (TI Georgia, monthly NAPR mirror +
  sanctions, blacklists, declarations, reportal, permits): `corporations/search`,
  `getcorporation/{idCode}` → `corporations/{id}` + `company-info/{id}` +
  `corporation-person-info/{id}`, `people/search`, `people/{id}`. Full name required for name search,
  namesakes flagged, home address dropped; `owns` is capped at `history_limit` like the role history
  (`owns_total`, `owns_truncated`); personal numbers returned in full (public data) so the agent
  can confirm identity and cross-check other registries
- `GeostatRegisterAPI` — br-api.geostat.ge `/api/documents` (filters `identificationNumber`,
  `organizationName`, `activityCode` without section letter, `legalAddressRegion`, `legalForm`,
  `size`, `isActive`, head / partner name), `/representatives`, `/full-name-web`, `/address-web`,
  `/activities`, `/locations/regions`; license: cite საქსტატი

### SARAS (`registries_api.AuditorRegistryAPI` + `saras_api.py`)

- saras.gov.ge is ASP.NET MVC 4.8: server-side GET filters, 10 rows/page (PagedList pager; `_last_page`
  ignores the «/first links), unknown detail ids → HTTP 500 (YSOD → "not found"). Downloads send the FILE
  NAME as Content-Type — check `%PDF`. Sanction and notice files are scanned PDFs (no text layer). Pacing 1 s
- `AuditorRegistryAPI`: `/ka/Auditors` filters `LastName`, `WorkingPlace`, `CityId`, `Statutory`,
  `NonStatutory`, `IsIndividual`, `WorkingProcess`, `HasQualityControl`; `/ka/Companies`: `IdCode`, `Name`,
  `CityId`, `Statutory`, `NonStatutory`, `HasQaulityControl` (sic), `WorkingProcess`, `IsAuthority` (PIE
  audit authority). Checkboxes: send `X=true` only. `cities()` reads the live form (60 cities, 1 h cache).
  Detail tabs are HTML fragments: `/ka/Auditors/{PersonalInfo,WorkPlace,Connection,Registration,
  ProfOrganisation,Quality,Sanctions}/{id}` (`auditor()`; addresses reduced to the city) and
  `/ka/Companies/{Info,EmployedAuditors,Owners,Insurance,Incomes,Employee,Quality,Sanctions}/{id}`
  (`firm(detail_id, sections)`; default `info,sanctions` = the old shape; Incomes has unclosed `<tr>` —
  `_tables` splits on `<tr`). Quality modals `/ka/Companies/DealPartners?companyQualityId=N` and
  `DealPartnersAuthority?companyQualityId=N`, capped at 5 per call. Old positional order is kept
  (`auditors(last_name, page)`, `firms(id_code, name, page)`)
- `SarasRegistersAPI`: notices `/ka/Message?SearchName&SearchIDCode&SelectedMessageType=1..4&page`
  (`SearchIDCode` = SUBSTRING of the SARAS reg no SARAS-A-/F-, not a company code; no total; ~20 live
  rows, removed ids → 500 — NOT an archive), detail `/ka/Message/Details/{id}`, file
  `/ka/Message/Download/{id}`. Served date = publication + 10 days = Law on Accounting, Reporting and
  Auditing (matsne 3311504) art. 22¹(4); art. 22¹(7) is the same rule for reportal.ge. Certified
  accountants `/ka/CertifiedAccountant?Firstname&Lastname&WorkplaceName&CertificateNumber&page` (no total,
  ~99 pages), detail `/ka/CertifiedAccountant/DetailsFully/{id}` (phones withheld). AML registers
  `/ka/Aml?Lastname&Firstname&RegNumber` and `/ka/AmlFirms?RegNumber&IdentificationNumber&Name`
  ("ყველა ჩანაწერი : N" = total). `/ka/Aml/DetailsInfo` (private e-mail) is NEVER fetched.
  `/ka/AmlFirms/DetailsInfo/{id}` shows managers' / partners' personal numbers → field
  `id_number_as_published`. Owner decision (2026-12-03): numbers a public register PUBLISHES are
  returned unmasked (researchers / journalists need them to confirm identity);
  `SarasRegistersAPI.MASK_PERSONAL_NUMBERS` stays `False`
- `SarasGuidanceAPI` (`authority_level 1`, `kind: regulator`): FAQ `/ka/Faq` (the page repeats its 4
  tabs 4 times — deduped by panel id, 63 Q&A; local word search, 1 h cache); news
  `/ka/News/AllNews?str=&page=` (GET, 6/page, no total; `/ka/News` is 404; an unknown detail id answers
  200 with no title); `documents(section)` over 25 sections (`sections()`): `/ka/Home/*`, `/ka/FinAudit`
  → `/ka/FinAudit/Pdf/{id}`, `/ka/Ifrs` → `/ka/Ifrs/Pdf/{id}`, `/ka/CertificateProgram`,
  `/ka/ExaminationProcess`, `/ka/ContinuingEducation?year=` (rows carry `data-year`; other years are
  hidden by JS and dropped), `/ka/Vacancy`, `/ka/PublicInfo` → `/ka/PublicInfo/FilesList/{n}` →
  `/ka/PublicInfo/ShowFiles/{id}`. IFRS / ISA translations carry a copyright notice: links only
- Not wrapped: `/ms/` (contact form), `saras.gov.ge/app`, `/company`, `/aml`, `/amlfirms` (login /
  registration portals)
- **robots.txt:** `*` is allowed, but named AI agents are disallowed (ClaudeBot, anthropic-ai, GPTBot,
  ChatGPT-User …). Owner decision (2026-12-03): keep wrapping it — Ordo uses its own UA for on-demand
  single lookups: pacing, cache, no bulk helpers, tab fan-out only for the sections asked

### reportal.ge (`reportal_api.py`)

- `ReportalAPI(_RegistryBase)`, one `_http`, paced 1 s; errors `{error, error_code, warning}` with
  `bad_input` / `not_found` / `timeout` / `http_error` / `network_error` / `layout_changed` / `pdf_error`
  / `dependency_missing`. robots.txt is 404
- Orders: `GET /ka/PublicInfo/PublicOrders?searchName=&searchCode=&reportYear=&actionTypeId=&pageNumber=
  &pageSize=` (HTML; total in "მოიძებნა : N", last page in "Page X of Y"; no match = one "შედეგი არ
  მოიძებნა" row). `actionTypeId` 100 deficiency, 200 warning, 300 fine, 400 double fine, 600 five-fold
  fine (missing from the dropdown; 500 = nothing). `pageSize` 10/20/50/100. "Served" = published + 10 days
  as the page states. PDF `GET /ka/PublicInfo/DownloadPdf?orderId=N` is a text PDF (`sanction_order()`
  → `parse_order_text()`: number, date, fine GEL, legal basis, deadline clauses, appeal); unknown id = 404
- Entity register: `POST /ka/Reports/List` JSON `{orgName, year, catgoryId[] (sic), naceCodes[],
  legalFormId[], emitent, page}` → HTML, 20 rows/page, pager window of 10 pages and NO total; no match and
  a page past the end are both 14 bytes of CRLF; `year` = filed for that year; the category shown is the
  current one; the wrapper requires a filter (query or issuer, or two structured filters; category / NACE
  need a year). Autocomplete `POST /ka/Reports/Search {"q"}` → JSON, <= 10 rows. There is NO region /
  city / auditor filter (`filters().no_filter_for`)
- Entity page: `GET /ka/Reports/OrgReports?q=ID` (year buttons `data-year`), `GET
  /ka/Reports/OrgReportsByYear?q=ID&year=Y` (`#table-audit`, `#reports-group-tbody`; the group table
  repeats rows — deduped; shares use a decimal comma; a year without a filing returns the same empty
  template; an unknown entity's `/ka/Reports/Report?q=` is 404). `entity()` returns `chain` hints for
  `registry_auditor_search`
- Profile `GET /ka/Reports/GetProfileData?q=ID` (JSON; ~1 s for a bank, 40+ s or no answer for small
  companies → 20 s timeout, `error_code: timeout`, never "not found"); `directors` / `govern_boards` and
  any 11-digit number are dropped
- PIE list `POST /ka/Pie/List {Page, Sid, Name, PieTypeId[]}` (10/page, ~147 entities); stats `GET
  /ka/Stats/List?year=Y`; news `GET /ka/News/List?page=N` (9/page; the NewsList page is a JS shell);
  site search `GET /ka/Base/Search?q=&page=` (the form's anti-forgery POST only redirects to it); static
  pages `/ka/page/<slug>`, `/ka/VideoBlog`, rms.reportal.ge home (filing rules PDF, form templates)
- `size_category()` — **no thresholds stored**: reads art. 2(1)(ტ)–(ქ) and art. 3(11), (12), (14), (15),
  (18) of matsne 3311504 via `MatsneAPI.get_article` (1 h cache), regex-checks them ("at least two"
  criteria; ≤ for IV/III/II, > for I; IV < III < II) and returns `not_computed` on any mismatch;
  the two-period rule compares each period's classification with `previous_category` (`needs_input`
  when the previous period is missing). The site's `/ka/Calculator` JS (dated 2020) is NOT copied
- Login-only, NOT wrapped: the report FILES (financial / management statements, audit reports — the
  "sign in" tab and the SMS-code `/ka/Reports/RequestCode` + `/ka/Reports/DownloadReport`),
  `/ka/Reports/GetNbgProfile`, rms.reportal.ge filing, sign-up (CAPTCHA) and login. A "user's own free
  account" mode is an open owner decision — not built

### MSDA municipal platforms (`municipal_api.py`)

- Shared base `_MunicipalBase(_AgencyBase)`: api.municipal.gov.ge, one request at a time >= 1 s apart,
  the calling site's Origin / Referer; 4xx never retried, network errors and 429/502/503/504 once. API
  errors arrive as `{"errors":[{"keyword"}]}` also inside HTTP 200 → `api_error` + `api_keyword`. The
  API's `page.number` is junk (total/size) — totals are recomputed. Search endpoints (msda, calendar)
  return every match regardless of paging → paged locally, cached 30 min. `error_code` ∈ `bad_input`,
  `http_error`, `network_error`, `api_error`, `layout_changed`, `not_found`
- Municipality ids: `calendar.ms.gov.ge/assets/files/municipalities.json` (64 clientIds shared by
  calendar / build / idea: Tbilisi 41, Kutaisi 110, Rustavi 2748) — this is the city filter
- `TbilisiComplaintDecisionsAPI` (decisions.tbilisi.gov.ge, "MS DECISIONS"): `POST /ad/public/all` body
  `{"data":{} | {"typeList":["CONSTRUCTION","OTHER","ADMINISTRATIVE"]},"paging":{"page":N,"size":M},
  "sort":[{"property":"createDate"|"orderDate","direction"}]}` → Spring Page in `result.data`; `GET
  /ad/public/search?code=&caseNo=` (both required; a miss = `data: []`, HTTP 200). The server does not
  cap `size` (wrapper: 50); unknown `data` keys are silently ignored (no case-number / date filter); bad
  `typeList` → 400 `WRONG_OBJECT_TYPE`; dates are UTC → Georgia dates; ~2,760 rows visible, rows are
  removed over time (not an archive). Deemed service is computed ONLY per the site's stated rule and
  returned with the quote + norm: construction = 7th day (Spatial Planning, Architecture and Construction
  Code, matsne 4276845, art. 128(1¹), (1⁴); the later of site / web posting counts), other = 30th day
  (Code of Administrative Offences art. 268²(3)); for the TTUDA type the site names no norm ("PROBABLE").
  The type → issuing body link is only the site's label (`site_notice_heading`); the lookup code is
  masked everywhere. NOT wrapped by decision: the document gate (`/ad/public/check-pass?id=&code=` →
  `/storage/downstream/main/{fileId}`), which releases the text only against the complainant's number
- `MsdaSiteAPI` (msda.ge): `POST /msda/web/item/find?page=<0-based>&size=` `{"data":{"type":T}}` (LEGALACT,
  PUBLICINFO, REPORT, NEWS, PRODUCT, SERVICE, VACANCY, PROJECT), `GET /msda/web/item/{id}` (unknown →
  `data:null` → `not_found`), `POST /msda/web/item/search {"data":{"term"}}` (UTF-8 body). Files
  `/storage/download/promise/main/{fileId}`; `fileMeta.name` is mojibake — the readable name is in
  `fileName` / `oldMedia`. Service centres exist only in a route JS chunk: read LIVE (home → main.*.js →
  runtime.*.js → chunk; 6 h cache; `layout_changed` if a pattern is gone; never embedded)
- `MunicipalCalendarAPI` (calendar.ms.gov.ge): `POST /guest/calendar/events/find?page&size`
  `{"data":{"flowStatus":"PUBLISHED","municipalities":[ids],"eventDateRange":{start,end}}}` —
  `municipalities` is REQUIRED (total 0 without it); `GET /guest/calendar/event/{id}` (unknown → HTTP
  500 → `not_found`); NEVER POST that path (it increments the view counter); pins are EPSG:3857 → lat/lon
- `MunicipalInfrastructureAPI` (build.municipal.gov.ge): **verified live 2026-12-23**:
  `POST /build/guest/projects/?size&page&clientId` (status PLANNED | IN_PROGRESS | FINISHED + legacy
  PLANNING; filters categoryId, subCategoryId, regionIds, districtIds, classificatorId, address,
  startDate/endDate = active-stage end date, startPrice/endPrice — backend accepts for all but wrapper
  keeps finished-only per UI), `GET /build/guest/project/{id}?clientId` (tender, contractor/executorCompany,
  CPV, mapObjectId/mapCategoryId, shapeFileId/Name, wktGeometriesList; unknown → 400
  `PROJECT_NOT_FOUND`), `POST /build/guest/project/categories/statistic` (site’s 3 statuses),
  `POST /build/guest/projects/advanced-search?clientId` (`{data,paging,sort}`, optional status incl.
  PLANNING, classificatorId/address/withoutTender; only id/status sorts; ignores category/region/date/price),
  `POST /build/guest/project/categories?clientId` (tree, 100/page, max 4 pages; parentIds/includeSubCategories),
  `POST /build/guest/classificators?clientId` (onlyUsed=true 263 work types; `{}` 1,614 CPV; clientId query
  required), `POST /build/guest/regions?clientId` (parentIds=[] top regions; parentIds=[id] districts),
  `POST /build/guest/customers?clientId`, and static `GET /assets/data/municipalities/municipalities.json`
  (65 entries). Files are public at `API/storage/download/promise/main/{24-hex}` (shapefile ZIP/images/PDF;
  `/fs/file/{id}` is 403 anonymously). Excluded/not wrapped: `/build/member/*` (auth), address suggestions
  (`/api/addresses` 404 on API, SPA fallback on site), `/build/categories/projects/count` (404),
  `/v3/session/public` (403). Tender numbers can carry a leading tab
- `MunicipalPetitionsAPI` (idea.municipal.gov.ge): `POST /ideas?clientId` `{"data":{statusIds, categoryId,
  keyword, id, startDate/endDate (epoch ms, end exclusive)}, "paging", "sort":[{property:
  id|signerQuantity, direction}]}`; status tabs / labels copied from the bundle (`IDEA_TABS`,
  `IDEA_STATUS_TEXT`; negative id = overdue). `data.employeeId` = the author filter (the site's
  `/author-details/{id}` page); `POST /idea/employees/count?clientId` `{"data":{statusIds, categoryId}}`
  = the public "ავტორები" list `[{id, firstName, lastName, count}]`, the whole list in one answer
  (Tbilisi: 701 authors) → `authors()` pages / filters it locally, 6 h cache
- **Personal data:** the anonymous calendar and petition APIs return publishers' / contact persons' /
  authors' personal numbers, birth dates, phones and e-mails. The parsers WHITELIST fields (never pass
  rows through); contractor mail / phone / address are dropped and an 11-digit contractor idNumber is
  withheld. Petition signer lists are not wrapped. Petition AUTHORS: the site itself shows the
  author's name and links the author page, so items carry `author {id, first_name, last_name, name,
  url, match: "name_only"}` and `ms_idea_authors` lists authors with petition counts (owner request
  2026-12-03, for repeat-author / coordination research); `author.id` (`employeeId`) is the "same
  account" key. The API's `authorPid` / `authorBirthDate` / `authorPhone` / `authorEmail` /
  `authorAddress` are NOT displayed by the site: dropped by default, the first four returned only on
  `ms_idea_search(include_personal=True)` (owner decision 2026-12-03; `personal_data_origin` +
  `personal_data_warning`: internal analysis only, never printed for publication); the address is
  never returned
- Not wrappable (login / CAPTCHA / personal identifier): parking.tbilisi.gov.ge (fines by plate),
  taxi.tbilisi.gov.ge, consultant.tbilisi.gov.ge (403; the anonymous fee calculator depends on the
  login-only map), chargers.tbilisi.gov.ge, **letters.ms.gov.ge PRIVATE routes** (public
  `/public/document-list`, `/public/document-details/:id` and `/ms/public/*` ARE wrapped), **ms.gov.ge
  SSO/admin/3D/oblique routes** (public `/msmap`, core-api search/layers/WFS ARE wrapped), msda.ge
  contact / vacancy forms (reCAPTCHA); maps.municipal.gov.ge is a GIS viewer, not a search. Not researched:
  culture.tbilisi.gov.ge, my.tbilisi.gov.ge, goriparking.ge

### Construction, maps and municipal property (`msmaps_api.py`, `tbilisi_api.py`, `property_permits_api.py`)

Owner decisions (2026-12-03): object data always; a private applicant's / owner's / seller's name and
personal number ONLY with `include_personal=True` (+ `personal_data_warning`); phones, e-mails, home
addresses, identity documents and powers of attorney never; permit lists by area are allowed with every
filter, paged and capped (no "all pages" helper); auction.tbilisi.gov.ge (`Disallow: /`) = on-demand
single lookups like tenders / Sakpatenti. Each module's docstrings hold the full endpoint notes.

- **FORBIDDEN endpoint:** `docs.tbilisi.gov.ge/architect/dwr` `UserMethods.*` (e.g.
  `getUserDocumentLastMotion`) answers anonymously with applicants' and officials' credentials and
  personal data. Ordo calls ONLY `__System.generateId`, `DocumentManager.getDocsForPublicInfo` and
  `Administration.getNomenklatureCases`; a test checks the source for it. Never add another DWR method
- `MsMapsAPI` (ms.gov.ge `core-api/v1`, GeoServer `geoserver1.ms.gov.ge/geoserver/ms_maps_main`): ONE
  national layer tree (`/layers-tree/`, **709 live layers 2026-12-23**: 647 MS_MAPS, 38
  UNIVERSAL_INTEGRATION, 17 TBILISI_ARCHITECTURE, 6 EXTERNAL_SYSTEM_WMS, 1 NAPR; body UTF-8, cached 6 h);
  `POST /search/search-by-xy {lrIds, x, y, zoom}` (EPSG:4326; chunks of ~170 ids PER data-source type —
  mixed types or too many ids answer HTTP 500; WFS `INTERSECTS` fallback); `POST /search/unified-search
  {searchText}` (cadastral code, letters document number, Tbilisi AR number, street); application groups
  parsed from `filterGeneratedSql` (32 kinds: 12505 construction permit, 12509 GAP, 12526 legalisation,
  12908 outdoor advertising, 12525 commissioning, 12527 fine …). **New public methods (2026-12-23):**
  `parcel_geometry(cadastral_code)` (WKT/bbox/centre from public unified-search — NAPR geometry controller
  is 401), `layer_info(layer_id)` (`GET /layers/layer-meta-info/{id}`), `layer_datasource(lr_ds_id)`
  (`GET /lr-ds/{id}`, `/fields`, `/geometry-types`; external Tbilisi/NAPR fields → 500 → partial),
  `distinct_values(lr_ds_id, field)` (`/field-distinct-values?fieldName=`, scrubbed), `layer_features(
  layer_id, bbox, polygon, field, value, page/limit)` (WFS query on `msm_z__gis_data_*` / letters table
  for MS_MAPS+UNIVERSAL_INTEGRATION, and city WFS `https://geosrv1.tbilisi.gov.ge/geoserv/cite/wfs`
  `cite:ARCHITECTURE_LR` with layer filter `ARCH_LR_ID=1007` for TBILISI_ARCHITECTURE; city GeoJSON is
  lat,lon order, wrapper normalises; NAPR/external WMS → `not_supported`), `object_details(layer_id,
  obj_pk)` (`POST /search/search-object-by-lr-id-and-obj-pk`, scrubbed, geometry/attachments dropped; TAS
  layer returns null), `search_result_geometry(result)` (`/search/unified-search-result-geometry`;
  MS_MAPS shapes only). Construction-permit layers: **261644** `მშენებლობის ნებართვები` /
  Construction Permits (TBILISI_ARCHITECTURE, `ARCH_LR_ID=1007`, city WFS statuses DOCUMENT_STATUS_ID 1
  თანხმობა/approved, 2 უარყოფა/refused, 7 შუალედური; TAS WFS has geometry+status but no AR numbers) and
  **423446** `მშენებლობის ნებართვა` / Construction Permit (UNIVERSAL_INTEGRATION, group 12505, letters
  table; open with `object_details` → `ms_application_get`). `permits_search` = WFS GetFeature on
  `msm_z__uni_integration_item_letters` (not in GetCapabilities but public map draws it; owner approved):
  CQL axis order lat,lon while GeoJSON lon,lat; `resultType=hits` = total; `client_object_parent_id` =
  letters case id; old rows lack cadastral code/date. Map client id differs from platform id (Batumi 2715
  ↔ 296639, Tbilisi 41 ↔ 264054), resolved from data. Batumi has no zoning layer. MS_MAPS attribute text
  is Latin-keyboard Georgian (`to_georgian`). **401/auth-gated, never wrapped:** `/thematic-maps/`,
  `/layer-groups/`, `/layers-tree-nodes/lr/`, `/layers/`, `/fields-config/*`, `/objects-config/*`,
  `/lr45degree/*`, `/msda-apps-clients/`, `/apps/`, `/data-lib/`, `/uni-integration-group/`, `/napr-controller/*`,
  `/search/search-letters-by-polygon`, `/search/search-architecture-by-polygon`,
  `/search/tbilisi-roads-maintenance`, `/zonal-parking/*`, `/private-parking-lots/`, object attachments,
  file-manager, 3D/oblique views
- **Construction-permit retrieval recipe (researcher request 2026-12-23):** for a parcel (e.g.
  `01.15.03.005.003` at the example `#C=44.7828073-41.7117439@Z=19`) call `parcel_geometry` →
  `layer_features(261644, polygon=<parcel WKT>)` (optionally `field="DOCUMENT_STATUS_ID", value=1` for
  approved; live 3 intersecting TAS permit features, approved OBJ_ID 196472; the point itself missed all
  permit polygons because it lies outside them) → `tbilisi_architecture_search(cadastral_code=...)` /
  `tbilisi_architecture_decision` for AR number/address/decision text. For non-Tbilisi municipal permits
  use `layer_features(423446, polygon/bbox=...)` or `permits_search(kind="მშენებლობის ნებართვა", ...)` →
  `object_details(423446, obj_pk)` → `ms_application_get(case_id)`. Broader Tbilisi area:
  `layer_features(261644, bbox="lon_min,lat_min,lon_max,lat_max", page=...)` paged/capped (no bulk
  all-pages helper); cross-check with `tbilisi_architecture_search` for decisions. Reference map/status
  only — the official permit/decision prevails.
- `MsApplicationsAPI` (api.municipal.gov.ge `/ms/public`, public `/public/document-list` and
  `/public/document-details/:caseId`): `POST /case/applications?page&size` body `{"data":{}, "sort":[...]}`
  — verified live 2026-12-23: `clientIds` single/union/omitted (= all municipalities 308,208),
  exact `documentNo`, `page/size`, sort registrationDate ASC/DESC; undocumented filters
  (status/date/category/fullTextQuery) are IGNORED by the public endpoint → not offered. New methods:
  `list(municipality_ids='all'|list, sort='asc'|'desc')`, `categories(municipality_id, parent_id=0,
  is_docflow=1)` (`GET /ms/categories/flat?clientId&isDocflow&parentId`; 52 Tbilisi top-level; children
  via `categoryTemplateId`), `get(..., document_no=...)` to pick a chain document by number. Decoded label
  maps (from SPA lazy chunk + live cases): `DOCUMENT_STATUS_LABELS/CODES` (0 draft, 1 in_progress, 3
  rejected, 5 cancelled, 7 completed, 8 awaiting_signature, 10 deleted), `RESULT_TYPE_LABELS/CODES`
  (1 approval … 23 invalidated), `CASE_STATUS_LABELS/CODES`, `INCOMING_TYPES` (2 application, 4/12
  municipal answer, 13 municipal decision, 16 applicant letter, 20 bundle-only). `get` returns
  incoming_type/direction_group/status+result labels and parent ids; old `direction` preserved.
  `/case/{id}/documents`, `/case/{id}/document/{docId}` (form fields, `mapInfos`, files; unknown case 400
  `INVALID_CASE_Id`; wrong doc 400 `INVALID documentId`), labels from `POST /translations/load-all`
  (20,041 `DOCFLOW_…` keys), files `/storage/download/promise/main/{fileId}`. Private names/PIDs only
  with include_personal=True; orgCode only 9-digit exposed; answerDocumentValues HTML never returned;
  `/ms/applications`, `/ms/case/applications`, `/ms/fieldset/search`, `/v3/session/public` are 403
  anonymous (excluded). A case registered today can be on the map before its public page exists
  (`found: false`)
- `TbilisiArchitectureAPI`: DWR 3 plaincall (text/plain body with `httpSessionId=`; the session id comes
  from the `handleNewScriptSession("…")` in the `generateId` reply; the answer is JavaScript parsed by
  `parse_dwr_reply`, never executed). `applicationId:2`; "all" sends the 14 public statuses (without
  it drafts come back); building class works only as `caseId:1, categoryTypeId:1, classId:2|3|4`; no
  sort; ~496,000 public rows. Decision PDF `GET /NewArchitectureResponse?documentId=N` (HTTP 500 = no
  decision / unknown id → `not_found`); `mask_decision_text` hides natural persons' names, personal
  numbers and home addresses unless `include_personal`. The XLS export is not wrapped
- `TbilisiCouncilAPI`: each list is ONE page (`index.php?m=501&service2_id=333|330|430`), fetched once
  (1 h cache), filtered locally; all PDFs are scans (no text layer); robots: `/pcms/`, `/cgi-bin/` off
- `TbilisiPropertyAuctionAPI`: ASP.NET WebForms; finished-auction pager works for pages 1–11 only; lot
  paging through `fldPagerRefresh` / `cmdPagerRefresh`; bids keep time + amount only (aliases dropped).
  Not wrapped: winner protocols, ownership certificates, category / district search
- `EAuctionAPI`: `GET /Home/Search/<base64(compact JSON [{key,value}])>/<page>`, 20 lots/page; the list
  must carry `CategoryID` ("0" = all) or the site answers HTTP 500, and end with `ViewInResult:false,
  DeepSearch:true`; cadastral code / address go through the quick search (current + finished lots).
  Sellers: Kutaisi 9231, Batumi 11747, Adjara MoF 27, NASP 46 (`filters()` reads them live). Lot card
  `/Home/EntityView/{id}` gives the disposing order number + files (`/Home/DownloadFile/?flId=`).
  The FINAL price and bids are not visible anonymously. This is the only working Batumi / Adjara
  property channel (batumi.gov.ge refuses connections, adjara.gov.ge has an expired certificate)
- `TcsaAPI`: `POST /api/GetAllCasePublic` (`CreteByExpert:false` = agency answers, public list starts
  2026; `MoveCaseToAgencyRegisterByExpert:true` = object register); only LEAF `permitTypeId`s filter;
  dictionaries `GetAllDictionary?DictionaryTypeId=3|4`. `case_decisions` lists ONLY agency-issued files
  (`internal` true, `documentType` non-zero, not secret) — the list endpoint also carries applicants'
  identity documents and powers of attorney, which are never listed (only counted)
- `KutaisiDocumentsAPI` (16 rows/page, no total, no working free-text search), `PotiDocumentsAPI`
  (WordPress REST `wp/v2/media?mime_type=application/pdf&search=`, total in `X-WP-Total`)
- `MunicipalInfrastructureAPI.project` now returns `documents` (stage files: contract, estimates, defect
  act, form 2, acceptance act, shapefile), `geometry_wkt`, `work_types`; `statistics()` = counts per
  category and status (Batumi: zeros — it does not use MS BUILD)
- Not reachable / not found (2026-12-03): batumi.gov.ge, batumicc.ge (connection refused);
  adjara.gov.ge, zugdidi / telavi `.mun.gov.ge` (expired certificates — not bypassed); telavi.gov.ge
  (403); privatization.ge (WAF); no anonymous source for tree-cutting, street-trade or municipal
  inspection data; rustavi / zugdidi / gori sites are static pages only

### Public procurement (`procurement_api.py`)

- All classes subclass `sao_api._StrictBase`; `authority_level 1`; errors `{error, error_code}`:
  `bad_input`, `not_found`, `ambiguous` (+ `candidates`), `layout_changed`, `site_error`, `blocked`,
  `captcha_required`, `login_required`, `http_error`, `network_error`, `session_lost`, `rate_limited`
- **ROBOTS POLICY — tenders.procurement.gov.ge (`User-agent: * / Disallow: /`).** The owner approved it
  (2026-12-03) for ON-DEMAND SINGLE LOOKUPS only, as for Sakpatenti: one call = one page = one request
  (plus the session GET, the filter POST + page GET for page N, and one autocomplete request for a
  name → id lookup); pacing >= 1.5 s CLASS-level (`_SpaSession`); 1 h cache (256 entries); no UA tricks;
  no bulk / "all pages" / export helpers; a CAPTCHA / login / block is returned as a structured error and
  never worked around. The existing `ProcurementDisputeAPI` (`/dispute`) lives on the same host
- `EProcurementAPI` mechanics: session `GET /public/?lang=ge` → `SPALITE` cookie; AJAX needs
  `X-Requested-With`; searches are a filter POST then `GET ?action=<list>&page|ssp_page|smp_page|
  splan_page=N` under a lock (the session holds the filter); the pager "N ჩანაწერი (გვერდი: p/P)" gives
  the exact total; page sizes are FIXED (tenders 4, CMR 5, CON 4, SMP 5, plans 10, MRS 5); dates
  `dd.mm.yyyy` (ISO is silently ignored → everything; the wrapper converts); end dates: tenders
  (`app_date_tlll` — the site's typo), SMP and MRS EXCLUSIVE, CMR (CONTRACT date) and CON inclusive — the
  wrapper always takes an inclusive period; the plan date filter is broken on the site (not offered);
  `app_reg_id` matches digits only (prefix filtered locally); inline PHP / ORA / TinyButStrong errors are
  stripped (`_strip_noise`); SMP pages hold an image captcha for POSTING comments — not a block; an unknown
  tender id answers a card with number "N/A" → `not_found`. There is NO region / city filter
- Modules: tenders (`action=search_app`, tabs `app_main` / `app_docs` / `app_bids` / `agency_docs` /
  `agr_docs`, `view_bid`, `app_tdocs`, `show_qa`), CMR simplified purchases (`ssp_controller.php`), CON
  consolidated-tender contracts (`con_controller.php`, sums of contract amounts and payments), SMP consent
  requests (`smp_controller.php`), ePLAN (`splan_controller.php`), MRS market research
  (`qep_controller.php`), organisations (`library/list_org.php` → `id|name|code`, `action=profile`), CPV
  (`library/cpv/cpv_search.php`, words only), `classifiers(module)` (option lists + 273 CPV divisions),
  `lastevents`. File links `library/files.php?mode=…`, `contract.php`, `getnbsfile.php` download
  anonymously (readable with pdf_text)
- Organisation filters take a name, a 9/11-digit code or `id:N`; ambiguous names → `candidates`, nothing
  searched. CMR / SMP supplier names resolve through `library/ssp/list_org_by_name.php` (`match:
  name_only`); a code is used as is (`id_confirmed`)
- Personal data: CMR rows of individual suppliers carry `supplier_personal_number` + `supplier_kind:
  natural_person_or_ie` + WARNING. DROPPED: officials' names (who recorded / edited a notice, uploaded a
  document, edited a plan line), organisation phone / fax / e-mail / contact persons; lines with an
  e-mail or mobile number in documentation / Q&A / SMP texts become `[contact details omitted]`
- `ProcurementAgencySiteAPI`: `/ka/News/List?page=&category=&q=` (category 1 news, 2 market-research
  notices; `q` >= 3 chars = server-side search over titles AND bodies; "სიახლეები ვერ მოიძებნა" = empty;
  a page past the end re-serves the last page); document pages `/ka/page/<slug>` (32 sections in
  `guidance_sections()`; files `/Files/ShowFiles?id=<GUID>`)
- `DrcSiteAPI` (drc.gov.ge): e-library `/e-library/<slug>` (5 categories; "generalized practice" and
  "FAQ" are empty on the site), news `/posts` (`/posts/page/N` re-served page 1 on 2026-12-03 →
  `posts(2)` errors instead of returning duplicates). drc.gov.ge does NOT replace the dispute engine
- `ConstructionPricesAPI` (cpp.procurement.gov.ge): JSON `/reference-tables/search?q=&per_page=&page=`
  (no total, `next_page_url`), tables `/tables/<uuid>?page=&q=`; export not wrapped
- Not wrappable / dead (2026-12-03): ctd.cpb.gov.ge (login); opendata.spa.ge, charts.procurement.gov.ge,
  emarket.spa.ge (connection timeout); stats.spa.ge (503 maintenance); vod.spa.ge (revoked TLS
  certificate); procurement.gov.ge/ka/rss (404); `today_bids` (Facebook login). Not verified live:
  `tender_qa` parsing, CON payment rows, SMP comments with an Agency answer; `supplier_result="won"`
  sends code 200 = "contract concluded"

### Person search (`person_search.py`)

- `PersonSearch.find(first_name, last_name, number, sources, timeout)` → MCP tool `person_find`.
  **Name mode** needs first AND last name (letters only, no wildcards/digits); **number mode** takes an
  11-digit personal number or 9-digit ID code; exactly one mode per call
- `PERSON_SOURCES` (22 sources; the saras.gov.ge host group holds `auditors`, `certified_accountants`,
  `aml_accountants`, `saras_notices` — name mode, run one at a time) maps source → modes / host /
  `opt_in` / label. Defaults = every non-opt-in source valid
  for the mode; `asset_declarations` (paced 5 s) and `sakpatenti` (robots-restricted) are OPT-IN (only
  when listed in `sources`). Court sources, professional lists, geostat and property applications are
  name mode only; `movable_pledges` number mode only; invalid names go to `skipped_sources`
- Concurrency: sources are grouped by HOST — one request at a time per host (one worker per host
  group), groups in parallel; per-source timeout `DEFAULT_TIMEOUT` = 45 s. A failed / late / unconfigured
  source is listed in `missing_sources` and sets `partial: true` — never dropped silently
- Hits are grouped by source and tagged `match`: `id_confirmed` (queried by number) or `name_only`.
  `name_only` hits are NEVER merged; personal numbers seen in name hits are surfaced as
  `candidate_identities` (+ `namesakes`) so the agent re-runs in number mode. The queried number is
  masked in the output (`_scrub`). `WARNING` extends `registries_api.WARNING`

### Business search (`business_common.py`, `business_api.py`, `business_directories_api.py`, `business_catalogs_api.py`, `business_extra_dirs_api.py`, `business_verticals_api.py`, `business_new_dirs_api.py`, `business_catalogs_more_api.py`, `business_dossier.py`)

- Pure search/research layer (no CRM writes, no persistent company database). SQLite TTL cache at
  `state_dir()/business_cache.db` caches raw adapter responses only (`registry` 30d, `listing` 7d,
  `detail`/`website` 14d; `ORDO_BUSINESS_CACHE=off` disables it; errors, partials and not_applicable
  never cached). The cache key is `call|<source>|<method>|<sha256 of raw args>`, so distinct 11-digit
  queries never collide and case-sensitive `source_id` keeps its case while no personal number is ever
  written to the SQLite file.
- **29 sources**: 2 registers (`geostat`, `companyinfo`); directories `yell`, `biznesebi`, `city24`,
  `madloba`, `infoajara`, `phonebook`, `kompas`, `ibn`, `1020` (1020.ge SSR categories + AJAX name/city
  search + detail), `dentos` (dental-clinic vertical; `*.dentos.ge` profile subdomains are profiles,
  never the clinic's own `website`/domain key), `expertclub` (67k places, 39 cities, SSR browse +
  JSON-LD; JS-only search); catalogues `gobatumi`, `tradewithgeorgia`, `compania` [opt-in], `lari`
  [opt-in, ToS republication restriction, SSR category + `/search/12/<q>`], `market` [opt-in, legacy
  static 57-category catalogue]; verticals `doc100`, `medicard`, `korter`, `wine_gov`, `getwine`,
  `fixup`; associations `bag`, `icca`, `eugbc`, `amcham` [opt-in]. **`bia` (`business_bia_api.py`,
  BIA/bia.ge) is an owner-authorized Tier 2 opt-in directory** (public profile fields only; ToS §2.1
  automated-browsing ban noted; 2 s pacing, 10/page, no bulk; `bia_company`/`bia_catalog` expose its
  extras/taxonomy; city filter honestly `not_applicable` — only login-gated advanced search has it).
  Defaults: every `DEFAULT=True` source (21, incl. 2 registers); opt-in: `bia`, `compania`, `lari`,
  `market`, `bag`, `icca`, `eugbc`, `amcham`.
- **Deliberately not wrapped (`NOT_WRAPPED` carries the exact reason, shown by `business_sources`; entries
  for `08.ge`, `itrade.ge` also carry `manual_url`, `licence_contact` and `access` for manual browser
  follow-up or licensed/written-permission access — never scraping):**
  `gcci.ge`, `08.ge`, `infoshop.ge`, `2gis.ge`, `georgiayp.com` (ToS), `finfo.ge` (FAQ bans scraping),
  `itrade.ge` (PII/small), `statsnet.co` (ToS), `opencorporates.com`, `kompass.com/z/ge`,
  `opensanctions.org`, `data.gov.ge`, `data.mepa.gov.ge`, `info-tbilisi.com` (expired TLS),
  `creditinfo.ge`, `dnb.com`, `google.com/maps`, `linkedin.com`. (`bia.ge` and `tenders.ge` moved out
  of this list: BIA is the opt-in Tier 2 `bia` business source; tenders.ge is opt-in Tier 2
  `tenders_ge_*` tools — both carry strong legal/ToS warnings and are never bulk-scraped.)
- Union-find dedupe over `id` / `phone` / `domain` / `social` / `name+city` keys (never merges distinct
  9-digit ID codes; generic phones/domains on 4+ differently named records excluded from merge keys -
  spellings of one name, where one contains another, count once: `_name_count`). The name+city merge is
  vetoed by different own websites, except domains one typo apart (`_near`: a misspelt register website).
  `business_common.SHARED_HOSTS` (hotel-chain sites) are kept as `website` but give no `domain:` key.
  `norm_website` lowercases scheme + host and drops the trailing slash (`_combine` re-normalizes cached rows).
  `norm_city` also recognises Georgian case-inflected city forms (`ბათუმში`, `ბათუმის`, `თბილისში`)
  through the shared `mentions_city` helper; `name_core` / `name_key` drop punctuated legal forms
  (`ი/მ`, `ი.მ.`, `ა(ა)იპ`, `სსიპ`, …) before punctuation splitting; `social_key` covers `fb.me`;
  `resolve_category("dental clinic") → dental` (explicit dental phrases).
- **Cross-source discrepancies (owner requirement):** `_combine` keeps the chosen value AND reports
  `source_values` = `{field: [{source, source_url, value}]}` only for scalar fields whose sources
  disagree (distinct non-empty values, max 4/field, ~200 chars) plus `differences` = those field names
  (both absent when all agree). `business_search` exposes `conflicts` (same contact, different ID
  codes) and `incomplete_sources` (Geostat page-budget exhaustion); `business_company` (`_one`) adds
  `source_records` = bounded per-source rows (source, source_url, source_id + name, legal_name, id_code,
  city, address, phones, emails, website, socials, categories, director; max 12 rows, list fields capped 8)
  so a caller can collect every source's version and reconcile conflicting facts with provenance.
  `business_contacts` keeps per-value `source` / `source_url` / `also_in`.
- **Name lookup** (`BusinessSearch._company`): the sources are asked for `name_core(name)` (legal forms and
  generic words dropped - a register never matches "სასტუმრო …"), the name as written only as a second try
  (`query.searched_as`). The live rows are pooled with response-cache records (`_cache_related`: the same
  name in the city + two hops over identity keys, keys on > `FOLLOW_MAX` records not followed; NO request) -
  the only way to reach the listing-only directories (yell, city24, phonebook, kompas, madloba) by name.
  Pools are ordered by source (`_pool`, as `search` builds them) and merged with `same_listing=True` (one
  source + source_id = a list row and its own detail page). Match tiers (`_tier`): 0 written the same, 1 same
  name key, 2 / 3 partial; several groups in the best tier = `ambiguous` + `candidates`, never a guess; after
  the detail round the same-named groups are re-merged, the rest are `similar_candidates`. `_details`: one
  detail request per source, and a second round by ID code when a detail page revealed it. When details of
  same-named records reveal DIFFERENT non-empty ID codes they are never kept in one company: `_company`
  re-merges via the merge rules, keeps one group, and reports the other group(s) in `similar_candidates` /
  `conflicts`.
- `company_key` (`_by_key`): accepted by `business_company`, `business_contacts`, `business_dossier`.
  Strongest identity key first (`id:` = the ID lookup + cached listings of that company; `phone:` /
  `domain:` / `social:` / `name:<key>|<city>` answered from the response cache while it lives); a
  keyless record gets a resolvable fallback `src:<source>:<source_id>` (or the no-city `name:<key>|`,
  resolved by scanning cached names); ambiguous candidate keys are made distinct/resolvable. Cache loss
  → `error_code: not_found` → call again with name + city / website / id_code. Every public method is
  wrapped by `_guarded` (an exception becomes `{"error", "error_code": "internal_error"}`).
  `dedupe_plan` reports `ignored_fields` / `field_aliases_applied`.
- **Geostat page 1 exclusion (fixed):** the Geostat API orders by ID code ascending and page 1 of a
  category+region query is often 100% individual entrepreneurs, which the business layer excludes.
  `GeostatSource.search` now advances up to 5 pages while a page yields only excluded sole proprietors
  and `has_more`, accumulates kept rows and sets `raw_rows` / `excluded_natural_persons` /
  `pages_fetched`; if the budget ends with 0 kept rows and more pages left, the source entry carries
  `incomplete: true` and the result lists `incomplete_sources` — never silently a complete empty answer.
- **Website probe:** `_probe_cached` keys on the full normalized site URL (scheme + host + path + query),
  not just domain + area, so two pages on one host (e.g. a chain hotel page) cannot leak contacts.
  `_fetch_public` returns a `_Fetched` tuple subclass carrying `.headers`; `business_dossier`
  passes those headers to `analyze_website_html` so header-based CMS/stack detection (Drupal
  `X-Generator`, Laravel `Set-Cookie`) fires live. SSRF + robots.txt still guard every fetch.
- Personal data: business contacts only; **11-digit personal numbers are never returned** — contiguous
  AND spaced/dashed forms (`0100 1000 001`, `010-010-000-01`) are scrubbed from every string (`_scrub`)
  and by the adapters, and sole-proprietor register rows are excluded (`excluded_natural_persons`);
  `probe_website` uses `_check_public_url` + `_safe_opener()` and honours each host's `robots.txt`.

### PDFs (`pdf_text.py`)

- pypdfium2 (best Georgian layout, fastest); `￾` soft hyphens stripped; legacy fonts
  (AcadNusx, LitNusx, AcadMtavr, LitMtavrPS, SakarMtavr, …) converted per font run; overprinted
  "bold" lines deduped; scanned pages detected (`scanned`, noise OCR layers discarded — no OCR);
  glyph-index fonts (ABA* publications) → `unreadable: true`, text withheld (`search_pdf` then
  returns `total: null`, not 0 hits). `extract_pdf_text` pages via `offset_chars` / `max_chars`
- 40 MB cap, in-process cache (32 PDFs), PDFium calls serialized by a lock; `download_pdf` goes
  through the SSRF guard (refuses non-public hosts and redirects into them)

### MCP Server (`mcp_server.py`)

- Imports every module above — wrappers untouched, MCP is a pure transport layer
- **326 tools**, by prefix: 21 `matsne_*` (incl. `matsne_login_window`, `matsne_reconstruct_article`); 8 `court_*` (decisions, article, get, classifiers,
  verify_act, notices_search, notice_types, hearings_search) + 3 `insolvency_*`; 10 `supreme_*`
  (6 court tools: search, get_case, classifiers, case_categories, grand_chamber, hearing_schedule +
  4 `supreme_practice_*`); 3 `constitutional_*`; 3 `echr_*`; 4 `parliament_*`; 2 `verify_*`
  (`verify_citation`, `verify_citations`) + `research_article`; 5 `deadline_*`; 3 `fee_*`; 2 `pdf_*`;
  29 `registry_*` (incl. `registry_company_detail`, `registry_auditor_get`, `registry_certified_accountants` (+ `_get`),
  `registry_aml_accountants`, `registry_aml_firm_get`); 7 `saras_*` (cities, public_notices (+ `_get`),
  faq_search, documents, news (+ `_get`)); 15 `reportal_*`; public procurement: 29 `procurement_*`
  (news, market_research_notices, entry, guidance_sections, guidance, 9 tender tools, cmr / con / smp /
  plan / market_research search + get, org_find, org_profile, cpv_search, classifiers, latest_events),
  3 `drc_*`, 3 `construction_prices_*`, 3 `tendermonitor_*` (search, tender, organization — Tier 2
  mirror of the official e-procurement system), 3 `tenders_ge_*` (opt-in Tier 2 private tenders —
  search, get, org; ToS warning on every result); fiscal/MOF budget: 4 `fiscal_*` (dataset_info,
  national_expenditure, ministries, municipal_expenditure), 4 `mof_*` (municipal/functional list+get);
  public money: 2 `nasp_*` (SOE list/sources), 1 `rda_cooperatives`, 2 `innovation_status_*`, 1
  `sao_annual_reports`; municipal: 2 `tbilisi_complaint_*`, 4 `msda_*`, 5
  `ms_calendar_*`, 11 `ms_infrastructure_*` (projects/project/statistics/filters + work_types,
  category_tree, regions, districts, projects_advanced, municipalities, file_url), 3 `ms_idea_*`;
  construction / property: 11 `ms_map_*` (point_info, search, layers, views + parcel_geometry,
  layer_info, layer_datasource, distinct_values, layer_features, object_details, result_geometry),
  `ms_permits_search`, 4 `ms_application_*` (kinds, list, categories, get), 3 `tbilisi_architecture_*`, 2
  `tbilisi_council_*`, 4 `tbilisi_property_*`, 3 `eauction_*`, 5 `tcsa_*`, 4 `kutaisi_*` (documents +
  council sessions/session), `poti_documents`; 7 `companyinfo_*` (search, company, people_search,
  person, lookup, graph, meta); 5 `geostat_*`; 4 `ip_*`;
  administrative bodies: 4 `tax_*`
  (`tax_dispute_*`, `tax_guidance_*`), 3 `rs_*` (`rs_dispute_*` x2 + `rs_status_lists`), 2
  `competition_*`, 2 `ombudsman_*`, 2 `procurement_dispute_*`, 1 `bar_ethics_search`; regulators: 4
  `comcom_*` (2 acts + 2 public registry licences/seizures), 10 `nbg_*` (3 legal acts/sanctions/supervisory measures + 7 public registers:
  `nbg_commercial_banks`, `nbg_microbanks`, `nbg_payment_providers`, `nbg_securities_participants`,
  `nbg_nonbank_register_files`, `nbg_register_xlsx_rows`, `nbg_directories_applications`), 2 `gnerc_*`,
  2 `hcoj_*`, 1 `csb_library_search`; 8 `pdp_*`; 4 `sao_*`;
  3 `asset_declaration_*`; 6 `political_finance_*`; 1 `fara_search`; 5 `fitr_*` (entities,
  applications, entity, application, attachment_text); 1 `nbe_public_notices` (metadata only);
  4 `sanctions_*` (screen, debarment_check, list_status, refresh — cached official sanctions/MDB
  debarment lists); 1 `person_find` (22 sources);
  8 `business_*` (`business_search`, `business_company`, `business_contacts`, `business_sources`,
  `business_dedupe_plan`, `business_health`, `business_web_profile`, `business_dossier` — 29 sources
  + dossier), 2 `bia_*` (`bia_company` full public BIA extras; `bia_catalog` taxonomy — `BiaSource`
  in `business_bia_api.py` is the owner-authorized Tier 2 opt-in directory, KEY="bia", DEFAULT=False,
  2 s pacing, city queries honestly `not_applicable`)
- 5 prompts: `legal_memo`, `case_analysis` (IRAC), `law_change_review`, `business_investigation`
  (multi-source business/person OSINT sweep, reconciliation, subagent split), `tender_investigation`
  (anti-corruption tender/public-money investigation: official e-procurement, tendermonitor risk
  flags, opt-in tenders.ge, bidder sanctions/debarment + ownership, officials/declarations/party
  finance, budget/SOE/subsidy cross-checks, red-flag report) — they share `_RULES`
- 6 resources: `matsne://today` (concrete) + 5 templates `matsne://document/{doc_id}`,
  `court://decision/{decision_document_id}/{instance_id}`, `supreme://case/{case_id}/{palata}`,
  `constitutional://act/{legal_id}`, `echr://case/{itemid}`
- `_RULES` (every prompt): sources with URLs; as_of_date for the facts; check_status; authority order
  (7 ECHR > 6 Constitutional > 5 Grand Chamber > 4 Supreme (incl. Disciplinary Chamber rows) > 3 > 2 > 1
  bodies and regulators); verify every quote with `verify_citation` / `verify_citations` — `mismatch` /
  `partial` / `not_found` means do NOT use the quote; an error is never "no results"; deadlines and fees
  never from memory; registry / court-notice / declaration data is reference only and a name match is not an
  identity match (only `id_confirmed` hits may be attributed; use declarations sparingly); date formats.
  The prompts also tell the agent to check the Constitutional Court (`constitutional_search_acts`) and
  ECHR (`echr_search`) and to search parliament with the word STEM and bill types 1 AND 11
- Tools prefixed by source to avoid namespace conflicts. `tests/test_mcp_registry.py` pins the
  registry and checks each tool's arguments against the wrapper method signature — run it after
  adding/renaming a tool or a wrapper parameter

## Using Ordo — request routing and investigation playbooks

Ordo is built for *other people's* agents. Route by what the question needs, cite `source_url` for every fact, relay the `warning`, and never turn an error, a skipped source or an empty source into "does not exist".

### Which tool for which question

| Question | Start with | Then |
|---|---|---|
| Law text / version in force / amendments | `matsne_search_documents` | `matsne_get_article` / `matsne_list_articles` with `as_of_date`; `matsne_check_status`; `matsne_law_changes`; if `paywalled`, relay the notice and use `matsne_reconstruct_article` (unofficial, confidence) or offer the user their own paid login (`matsne_login_window`) |
| Court practice / precedent | `court_*`, `supreme_*` (cassation, Grand Chamber), `constitutional_*`, `echr_*` | weigh by `authority_level`; verify every quote with `verify_citation` / `verify_citations`; `research_article` for one article's practice |
| Company legal identity, status, filings | `registry_company_search` | `registry_company_detail` (entity card, applications, document links); `companyinfo_company_search`/`companyinfo_company` (advanced filters, role history, ownership graph, flags, report links); `companyinfo_lookup` + `companyinfo_graph` (connections levels 1–4 + badges); `companyinfo_meta`; `geostat_company` (NACE, size, status, representatives); `registry_property_*`, `registry_liens`, `registry_movable_pledges`; `insolvency_search` → `insolvency_get` |
| Accounting / audit supervision | `reportal_*` (reporting entities, size category, sanction orders), `saras_*` | `reportal_sanction_order` for fine details |
| Procurement | `procurement_*`, e-procurement supplier/contract tools, `procurement_lists_*`, `drc_*`, `construction_prices_*` | `tendermonitor_*` (official-system analytics/risk flags); `tenders_ge_*` only for private/corporate tenders (opt-in Tier 2, ToS warning); `sanctions_debarment_check` for suppliers |
| Sanctions / debarment / foreign influence / media regulators | `sanctions_screen` (official OFAC/UK/EU/UN + World Bank/EBRD/IDB; start with `sanctions_list_status` to see cache) | `sanctions_debarment_check`; `fitr_entities`/`fitr_applications` + detail (foreign funding registry), `nbe_public_notices` (metadata only), `comcom_registry_licences`/`comcom_registry_seizures` (media licences/seizures) |
| Public budgets, SOEs, subsidies | `fiscal_dataset_info`, `fiscal_national_expenditure`/`fiscal_ministries`/`fiscal_municipal_expenditure` (CC BY 4.0); `mof_municipal_budget_list` → `mof_municipal_budget`; `mof_functional_budget_list` → `mof_functional_budget` | `nasp_soe_list` (92 state enterprises, state share/board/status), `rda_cooperatives` (287 cooperatives), `innovation_status_companies`/`_company`, `kutaisi_council_sessions`/`_session`, `sao_report_search`/`sao_annual_reports`, `matsne_search` local council acts; join by 9-digit ID code to `procurement_*`/`companyinfo_*`/`business_dossier` |
| Regulated financial institutions | `nbg_commercial_banks`, `nbg_microbanks`, `nbg_payment_providers`, `nbg_securities_participants`, `nbg_nonbank_register_files` / `nbg_register_xlsx_rows` | `nbg_legal_acts_search`, `nbg_sanctions_search` (AML + supervisory measures), `nbg_sanction_get`; `sanctions_screen` for OFAC/UK/EU/UN named entities |
| Business discovery, contacts, OSINT | `business_search` | `business_company` → `business_contacts` → `business_dossier`; `business_web_profile`; `business_sources`; `business_health`; `business_dedupe_plan` |
| A specific person | `person_find` name mode (`first_name` + `last_name`) | read `candidate_identities`, ask/decide who is meant, re-run in number mode (11-digit personal number or 9-digit code); only `id_confirmed` hits may be attributed |
| Maps, permits, municipal property | `ms_map_point_info`, `ms_map_parcel_geometry`, `ms_map_layer_features` (Tbilisi construction permits 261644; municipal 423446), `ms_permits_search`, `ms_map_object_details`, `ms_application_*`, `tbilisi_architecture_*`, `tbilisi_council_*`, `eauction_*`, `tcsa_*`, `kutaisi_*`, `poti_documents` | cross-check with `registry_property_*` and the company dossier; `ms_map_layer_info`/`layer_datasource`/`distinct_values` to discover layers/fields; `ms_map_result_geometry` for search-object shapes; `ms_application_categories` for document categories |
| Infrastructure works / municipal projects | `ms_infrastructure_municipalities` → `ms_infrastructure_projects` or `ms_infrastructure_projects_advanced` | `ms_infrastructure_project` (contractor/CPV/docs/geometry); filters `work_types`, `category_tree`, `regions`/`districts`; `ms_infrastructure_file_url` for files; confirm tender on `procurement_*` |
| Deadlines / state fees | `deadline_calculate` / `deadline_get_rule`; `fee_calculate` / `fee_get_rule` | never from memory; relay the warning and quoted norm |
| PDF text | `pdf_get_text` / `pdf_search` | an `unreadable` PDF is reported, never quoted |

### Business investigation playbook (one company, or e.g. "restaurants in Batumi")

Goal: gather everything the public sources say, keep every fact tied to its source, and show cross-source disagreements instead of flattening them.

1. **Discover.** `business_search(category="restaurant", city="batumi", limit=25)` fans out across every default source (registers + directories + verticals) in parallel, one request per host. `category`/`city` accept Georgian/English/Russian text (`query_resolved` shows the canonical slugs; an unknown category is passed as written and used as a name query). Read `sources_checked` (each source's `applied` / `not_applied` / `records` / `total`), `skipped_sources` (inapplicable — not a failure), `missing_sources` + `partial` (failed/unchecked — MUST be reported), `source_counts`, `duplicates_merged`, `excluded_natural_persons`, `generic_keys`, `conflicts`. Use `sources=[…]` only to narrow the sweep or to include an opt-in source; paginate with `page` only as far as the question needs (no bulk scraping).
2. **Resolve a name.** `business_company(name=…, city=…)`: sources are asked for the distinctive words (`name_core` — legal forms/generic words dropped) and the name as written only as a second try; cached listings join without a request. `found: false, ambiguous: true` + `candidates` means nothing was guessed — ask the user or re-call with a candidate's `company_key` / `id_code`. `similar_candidates` are same-named records kept apart (different ID code/website/no shared contact) — inspect them, never assume.
3. **Every candidate.** With the 9-digit `id_code` or a `company_key`:
   - `business_company(…, company_key=…)` — merged card with `source_records` (each source's own facts) and `source_values` / `differences` (every scalar field on which sources disagree, with `source_url`), `identity_keys`, `merged_on`, `other_names`, `similar_candidates`, `conflicts`.
   - `business_contacts(company_key=…)` — contacts with per-value provenance (`source`, `source_url`, `also_in`), `director`/`contact_person` only as published; probes the company's own website (home + at most one contact page; robots.txt + SSRF guarded; an 11-digit personal number is never returned).
   - `business_dossier(id_code=… / company_key=… / name+city)` — one call combining company + governance (`companyinfo`, `geostat`), SARAS/reportal accounting and sanctions, procurement (tenders, CMR, black/white lists), construction permits, liens and website profile, with `provenance`, `activity_signals`, `digital_gaps`, `missing_sections`, `skipped_sections`, `partial`.
4. **Cross-check the registers** (the dossier does not replace everything): `registry_company_search` + `registry_company_detail` (official legal entity card, applications, document links; applicant personal data excluded), `companyinfo_company`, `geostat_company`, `reportal_entity` / `reportal_sanction_orders`, e-procurement supplier lookups, lien registry, NBG registers for financial institutions, and `person_find` for directors/founders (name mode → `candidate_identities` → number mode; never merge `name_only` hits). Check other business tools for the same person when the question needs it; use declarations/Sakpatenti only when relevant (opt-in).
5. **Reconcile and report.** Prefer registers for legal name/form/ID/director/status/NACE/size and the business's own site/listings for contacts. When sources disagree, report each value with its source (`source_values` / `source_records`) and say which one you chose and why; never silently merge different 9-digit ID codes (`conflicts` / `shares_contact_with`) or attribute a `name_only`/`partial_name` match without evidence. Cite `source_url` for every fact, list `missing_sources`/`partial`/`skipped_sources`, and state `id_code: ""` as "no source listing this business publishes it — not proof it is unregistered". An empty result is not proof of absence; a directory listing is not an official extract.
6. **Several independent questions?** If the host supports subagents, give each an independent question or source family (e.g. one for directory/vertical sites, one for registers + person searches, one for procurement/permits) with the same company identity and the personal-data rules, then merge only cited facts. Ordo itself already runs one request per host in parallel inside `business_search` / `business_dossier`; subagents are for splitting *different* research questions, not for repeating the same call.

### Personal-data rules (hard)

- An **11-digit number is a natural person's personal number**: it is never returned (`[withheld]` / `id_code_withheld`; spaced and dashed forms are scrubbed too) and sole-proprietor register rows are excluded from the business layer.
- `business_*` returns **business contacts only** (published by the business or a register entry of it); directors/contact persons as published, with the source named. Follow the personal-data and direct-marketing rules before using contacts.
- `person_find`: name hits are `name_only` candidates, only number-mode hits are `id_confirmed`; declarations (paced 5 s) and Sakpatenti are opt-in; never compile a general profile.
- Court-notice / insolvency / hearing / declaration data is personal data with its own `warning` — relay it; no bulk helpers.

### MCP prompts

`legal_memo`, `case_analysis`, `law_change_review`, `business_investigation` and
`tender_investigation` are ready-made workflows; they share the same rules (sources cited, errors are
not "no results", quotes verified, personal data respected). For anti-corruption research chain the
tools in "Anti-corruption & public-money investigation playbook" above (sanctions/debarment → tender →
ownership graph → people/declarations/party finance → budget/SOE/subsidies → enforcement).

### Tender & public-money investigation playbook (anti-corruption)

Goal: map a tender, the money and the people, with every claim tied to a source; report **red flags
that need explanation**, never an unsupported allegation.

1. **Official record first:** `procurement_tender_search(number=…, procuring_entity=…, supplier=…)` →
   `procurement_tender_get`, `procurement_tender_bids`, `procurement_tender_results`,
   `procurement_tender_contract`, `procurement_tender_documents`, `procurement_tender_bidder_documents`,
   `procurement_tender_qa`, `procurement_bid_history`; then `procurement_cmr_search/get` (contract
   modifications), `procurement_con_search/get` (contracts), `procurement_smp_search/get`
   (small-value purchases), `procurement_plan_search/get` (plans), `procurement_org_find` /
   `procurement_org_profile` (procurer/supplier), `procurement_cpv_search`, `procurement_guidance`.
2. **Risk analytics (Tier 2):** `tendermonitor_search(registration_number=…, risk_flags=…,
   sort="tender.flagsCount")` → `tendermonitor_tender`, `tendermonitor_organization`; risk flags
   (single bidder, high price decrease, newly established/donor-linked company, …) are leads — verify
   against the official record; one page at a time, never bulk. **tenders.ge (private/corporate
   tenders)** is now an owner-authorized **Tier 2 opt-in** wrapper: `tenders_ge_search` (GET only,
   50/page, keyword/tag/buyer/status/type/CPV/exact dates — no ranges, no bulk loop),
   `tenders_ge_get` (detail; winner/bids/prices remain login-gated and are never bypassed),
   `tenders_ge_org` (selected company/group pages). Its ToS forbids copying/reproducing/reuse without
   the publisher+Tenders.ge administration's agreement — use sparingly for public-interest research,
   relay the warning on every result, cite source_url; contact info@tenders.ge (+995 322 47 88 77)
   for licensed/API permission or any wider use. Never download attachment ZIPs/individual files.
3. **Bidder / winner / procurer due diligence:** `sanctions_screen` / `sanctions_debarment_check`
   (OFAC/UK/EU/UN + World Bank/EBRD/IDB; cached official lists; name-only hits are candidates,
   id_confirmed only on exact 9-digit code; cross-debarment groups) and `sanctions_list_status`;
   `registry_company_search` + `registry_company_detail`,
   `companyinfo_company` + `companyinfo_person` / `companyinfo_people_search` (ownership & role graph,
   linked datasets: procurement blacklist/warning, sanctions, asset declarations, financial reports),
   `geostat_company`, `reportal_entity` + `reportal_sanction_orders`, `registry_liens` +
   `registry_movable_pledges`, `registry_procurement_search` / `registry_procurement_list(list_type=
   "black"|"white")` / `registry_procurement_get`, `rs_status_lists`, `insolvency_search`,
   `court_search_decisions` / `supreme_*`, `business_contacts` (shared phones/addresses/websites).
4. **People & influence:** `person_find` name mode → `candidate_identities` → number mode (only
   `id_confirmed` attributable); `companyinfo_person`; `asset_declaration_lookup/search/get`;
   `political_finance_donations` / `_advertising` / `_salaries` / `_declarations`; `parliament_*`.
5. **Red flags to test explicitly** (evidence for each or "not observed in sources checked"): single
   bidder / few bidders; identical/near-identical bids; award near estimate with large claimed savings;
   contract amendments (CMR) growing value/scope; simplified / small-value / emergency / direct
   procedures; same supplier repeatedly winning at one procurer; supplier registered shortly before
   award or too small for the contract; shared directors/owners/phones/addresses/e-mails/websites
   across bidders, procurer or officials; blacklisted / warning-list / whitelisted entries; sanctions;
   missing bidder documents or QA changes after deadline; mismatch between result, contract and
   payments; consortium/subcontractors (CON) and e-auctions.
6. **Report:** findings table (amount, date, actor, `source_url`); distinguish official record vs
   tendermonitor analytics vs directory/profile; show conflicting values with both sources; list
   `missing_sources`/`partial`/empty as "not verified" (not proof of absence); present red flags as
   present / absent / unknown; relay all warnings; never return 11-digit personal numbers. If the host
   supports subagents, split official documents/CMR, tendermonitor risk, bidder registry/ownership,
   persons/officials/party finance, courts/insolvency/sanctions, then merge cited facts.

### Anti-corruption & public-money investigation playbook (thinking like both investigator and corrupt minister)

Corrupt actors move money through public tenders, subsidies/grants, state-owned enterprises, municipal budgets,
reserve funds, party finance and opaque ownership. Every scheme below has a public-data footprint in Ordo:

| Scheme (what a corrupt minister/agency head does) | Public-data footprint / Ordo tools |
|---|---|
| Tailored specs, split contracts, single bidder, repeat winner, inflating contract via amendments | `procurement_tender_search` → `tender_get`/`bids`/`results`/`contract`/`documents`/`bidder_documents`/`qa`/`bid_history`; `procurement_cmr_search/get` (modifications), `procurement_smp_search/get` (small-value), `procurement_plan_search/get`; `tendermonitor_search` (`risk_flags`, sort flags) + `tendermonitor_tender`/`organization`; private/corporate tenders: `tenders_ge_search/get/org` (opt-in Tier 2, ToS warning); `procurement_org_find`/`org_profile`; `procurement_guidance` rules |
| Winner is a shell / debarred firm rebranded / sanctioned beneficiary | `sanctions_screen` + `sanctions_debarment_check` (OFAC SDN, UK FCDO/OFSI, EU, UN, World Bank/EBRD/IDB; cross-debarment groups; 9-digit ID matches id_confirmed); `registry_procurement_list/search/get` black/white/warning lists; `companyinfo_company_search` + `companyinfo_company` flags; `registry_company_detail`; `registry_company_search`; `geostat_company`; `companyinfo_graph`/`companyinfo_lookup`; `business_dossier`; `business_contacts` (shared phones/addresses/websites) |
| Hidden owners / relatives / nominees / PEP ties | `companyinfo_graph` (levels 1–4 + badges), `companyinfo_lookup`, `companyinfo_company` (current/former directors, partners, shares, nationality, linked-official declarations, sanctions flags), `companyinfo_person`/`companyinfo_people_search`; `registry_company_detail` + `registry_company_participations`; `registry_liens` + `registry_movable_pledges` + `registry_property_*`; `person_find` name→candidates→number; `asset_declaration_search/get/lookup` (WAF-`blocked` if geo-blocked, 5 s pacing, IDFI yearly XLSX fallback note); `political_finance_donations/advertising/salaries/declarations` |
| Party capture / buying influence / donations from state contractors | `political_finance_donations` (company/person donors) + `_advertising` + `_salaries` + `_declarations`; `procurement_*`/`tendermonitor_*` for same company wins; `companyinfo_person`/`companyinfo_company` for donor-official links; `parliament_*` and `parliament_package_bills`; `fara_search`; `fitr_entities`/`fitr_applications`/`fitr_entity`/`fitr_application` (foreign-influence registry: funded NGOs/media; statuses, annex links) |
| Subsidy/grant capture (Innovation, RDA cooperatives, agriculture) | `innovation_status_companies` + `innovation_status_company` (status awardees, 9-digit ID codes, no amounts), `rda_cooperatives` (287 cooperatives with ID codes/members/regions/test-mode banner), `nasp_soe_list` (state-shareholding SOEs), `fiscal_municipal_expenditure` (subsidies line by municipality/year) joined by 9-digit ID/name to `procurement_*`, `companyinfo_company`, `business_dossier`, `asset_declaration_*` |
| State-owned enterprise patronage / board opacity / asset stripping | `nasp_soe_list` (92 enterprises: state share raw/normalized, board yes/no, operating vs non-operating 71/21) + `nasp_soe_sources` (link-out only); `companyinfo_company` (state SOEs by ID code, linked officials), `procurement_tender_search` (supplier = SOE id/name), `tendermonitor_organization`, `sao_report_search`/`sao_documents`/`sao_annual_reports`, `eauction_*` (privatisation lots), `registry_company_detail`/`registry_property_*`; `matsne_search` for the MoF SOE sectorisation registry order (e.g. query “სექტორიზაციის რეესტრის”, doc_type ბრძანება) |
| Municipal budgets, transfers, reserve funds, council amendments | `fiscal_dataset_info` + `fiscal_municipal_expenditure` (CC BY 4.0, 2015–2025, functional categories, totals); `mof_municipal_budget_list` + `mof_municipal_budget` (official XLSX 2016–2026 incl. subsidies/capital; unit flag) + `mof_functional_budget_list/functional_budget`; `matsne_search` with `doc_type=თვითმმართველობის დადგენილება|გადაწყვეტილება` + `issuer` city (Batumi/Kutaisi 2026 budgets + amendments verified — no new wrapper needed); `kutaisi_council_sessions`/`kutaisi_council_session` (agenda+PDF links), `kutaisi_documents`; `sao_report_search` (municipal audits), `sao_annual_reports` |
| Enforcement/insolvency used to hide assets or punish rivals | `insolvency_search` → `insolvency_get` (case, court, judge, parties, attachment links; optional bounded PDF text); `nbe_public_notices` (metadata + PDF link only — never auto-parse PDFs with debtor PII/11-digit ID); `registry_liens`, `registry_movable_pledges`, `registry_property_*`; `court_search_decisions`, `supreme_*`, `constitutional_*`, `echr_*`; `eauction_*` (seized assets) |
| Media ownership / regulatory capture / licence seizures | `comcom_registry_licences` (broadcaster licences: ownership kind, holder, tax code, decision link; compromised detail pages never fetched) + `comcom_registry_seizures` (licence prohibitions, applicant/status); `comcom_search`/`comcom_get` legal acts; `fitr_entities/applications` for media entities with foreign funding; `companyinfo_graph`/`companyinfo_company` owners; `political_finance_advertising` |
| Sanctioned persons doing business via relatives/shells | `sanctions_screen` (aliases/nationality/DOB; 9-digit code exact) → `person_find` → `companyinfo_people_search`/`companyinfo_company` roles (current+former) → `procurement_*`/`tendermonitor_*` wins/contracts → `business_dossier` same-address/contact clusters → `asset_declaration_*`; never attribute a `name_only` hit without confirming identity |

Reconciliation and ethics: cite `source_url` + `source_date` for every claim; list failures/missing lists (sanctions
`lists_failed`; budget `layout_changed`; WAF `blocked`) — an empty result or blocked portal is not proof of absence.
Cross-check `companyinfo` flags with the underlying source (its `beneficiaries` flag means state-programme
beneficiaries, NOT beneficial owners/LBO). There is no public Georgian beneficial-ownership register, no public
vehicle-owner lookup, and no named appointment/salary table (documented negatives; use declarations, Matsne, budgets).
11-digit personal numbers are always withheld; names are `name_only` unless id-confirmed. Avoid bulk/all-pages,
never bypass login/CAPTCHA/WAF. Deliberately not wrapped (documented negatives/exclusions): asset declarations are wrapped
but may return `blocked` under a WAF (IDFI yearly XLSX/FOI fallback); OpenSanctions (CC BY-NC, key, robots), OCCRP Aleph
(robots Disallow /, sign-in), ADB debarment (MSAL login + Cloudflare), UNGM vendor sanctions (401 key), EU EDES (429/restricted),
Australia DFAT (unreachable), UK Companies House (free key required), ICIJ Offshore Leaks bulk (73 MB zip / 1 GB database —
not wrapped), Enterprise Georgia (TLS unreachable here; no beneficiary list found), privatization.ge (robots Disallow /),
no public beneficial-ownership register, no public vehicle-owner lookup, and no named appointment/salary table.

## Gotchas

### Legislation (matsne)

- **`DocumentPart`** in the tree response can be a **single object `{}` OR an array `[]`** — always type-check
- **HTML page fetch** (`/ka/document/view/{id}`) is **intermittently blocked** by bot detection —
  `get_document()` auto-falls back to `get_text_via_linked()` which always works via API
- **`linked/{id}/document`** returns the whole current document text via the API — the bot-proof fallback for
  `get_text_via_linked()` and `get_article()`
- **Tree:** the second URL segment is the PUBLICATION number. The old wrapper default 0 (original text) gave
  stale anchors and failed for 16426/30346/28216; the current-publication tree matches the live page
  anchors (Tax Code art. 1 = `part_503`) EXCEPT that repealed articles share one anchor and some headings
  have no anchor or class (Labour Code), so anchors alone are not an article list. `linked/{id}/{anchor}`
  mostly agrees with those anchors but can return `""`, `{"html": false}`, an empty body, the whole
  document or a neighbouring article — use `get_article` for citations, never a tree/linked anchor
- **Historical versions** (`?publication=N`, 0 = original) exist only on the view page; a version's date is the
  amending act's *adoption* date, not entry into force — `version_for_date()` returns the amending act +
  a caveat
- **Pending amendments:** the current-version page shows a not-yet-in-force amendment as a second
  bracketed block `[მუხლი N. … (ამოქმედდეს <date>)]` with the SAME number (`get_article` returns
  `other_matches_detail` + `warning`); `_split_articles` returns the in-force block first
- **Article keys**: `"361"`, `"1507^1"` (input also `1507¹`); core codes resolve offline via
  `MatsneAPI.CORE_LAWS`; `resolve_law` accepts English abbreviations (CrPC, CPC = CIVIL, APC, GAC)
- **Old publications** (pre-2010) use unquoted attributes, numeric entities, U+FFFD indent junk and have no
  anchors (parsed now; U+FFFD inside text = source corruption, a warning is returned). Word conditional
  comments are stripped
- **English translations** (`/en/document/view/{id}`) have no `part_N` anchors — articles are split on
  `Article N –` headings (`_ARTICLE_HEAD`); PDF at `/en/document/download/{id}/{publication}/en/pdf`.
  Untranslated docs serve the Georgian text on the `/en/` URL — `get_article(lang="en")` reports that
- **Dates:** search filters accept `DD/MM/YYYY`, `DD-MM-YYYY`, `DD.MM.YYYY`, `YYYY-MM-DD` and normalise to
  `DD-MM-YYYY`; the site honours ONLY `DD-MM-YYYY` (datepicker `dd-mm-yy`) and silently ignores
  anything else (unfiltered results) — the wrapper rejects invalid dates. Signing date = `signing_date_fr/to[date]`,
  publication date = `publishing_date_fr/to[date]`
- **Comments:** default part is `DOCUMENT`; `part_id=0` is the per-part index; the comment `rating` field
  is a voters' user-id list and `mail` / `uid` / `login` are private — dropped; comments are unmoderated
  opinions (`authoritative=false`)
- **Back references:** part 0 = distinct citing documents over all parts (61 for the Civil Code),
  `DOCUMENT` = documents citing the act as a whole (53); the page's "101" counts links
- **Suggest** caps at 50 rows (`suggest_search().truncated`); `<` and `'` are stripped (firewall)
- **Voice server** uses `XZCookie` + `document.ZXKey` anti-bot — not bypassable without browser JS
- Search with `query` param returns different HTML structure than plain search (panel-based vs link-based)
- Titles may contain `<b>` tags from keyword highlighting — strip HTML

### Parliament

- **`registrationDate1/2` honour ONLY `DD-MM-YYYY`** — other formats are silently ignored (wrapper converts)
- **Advanced-search params are ignored together with `searchItem`**: query + filters uses `billName`;
  `billTypeId` is ignored together with `searchItem`, but `billName`, `packageName`, `billDescription`,
  `initiator`, `registrationDate1/2` DO combine with it — `search_bills()` gets name matches
  server-side, then scans "related" bills (query only in the package) in parallel (6 workers, 0.3 s
  spacing) only when needed (`scan_related`; refused with filters)
- **`searchItem` also matches the package name**, so sibling bills show up — `name_match` flags bills
  whose own name contains the query. Nominative queries are stemmed (`query_used`: "კოდექსი" → "კოდექს")
- `registrationNumber` is exact; no stage filter exists (`pending_only` is client-side over the newest 600)
- **limit 1..50, page >= 1 are validated by the wrapper** (a limit > 50 returns an empty body from the site;
  limit <= 0 used to hang 93 s); an unknown bill id answers `[null]`
- PDF `size` is the pre-stamp size (`listed_size`); older "adopted law" / vote files are scans (no OCR)
- The server spends ~0.1 s per returned row, but serves concurrent requests in parallel
- **Sort by `billPackage.registrationDate`** — sorting by `id` is string-ordered server-side
- Codes that are **organic laws** (e.g. Labour Code since 2013, Election Code) are amended by
  `bill_type_id=11`, not 1

### Court practice gotchas

- **ecd.court.ge only holds decisions dated 2018-01 … 2020-04** (~44k) — tell users when practice
  outside that window is needed (use the Supreme Court search instead). No other public source of
  post-2020 first-instance / appeal decisions exists: publication stopped when the Constitutional
  Court's 2019 data-protection ruling took effect (1 May 2020); Organic Law on Common Courts
  art. 13(3¹) (in force 2024) requires depersonalized publication but is not implemented
- **ecd `Texts` semantics:** one word = substring; several words = exact phrase of whole adjacent
  words; list items = AND; no wildcards/OR; a hyphen splits words; take > 50 → HTTP 500.
  `search_decisions` cleans texts and expands `word*` into case forms (`expand_forms`) merged by
  `search_any`; `search_article` (phrase / cooccur / classifier modes) is the article-level entry
- **ecd paging window:** skip+take > 10,000 is refused (Elasticsearch window; the server silently
  answers 0); case numbers are 18 digits, exact match only; an unknown decision id → HTTP 500 (mapped
  to `not_found`, no retry); `litigation_types` is cut at 10,000 rows and ×3 duplicated per instance;
  `verify_act` returns `verified` (`data: null` = not found) and needs BOTH barcode and case number
- **ecd LitigationTypes classifier** has article codes for criminal (Criminal Code "177 2 ა", "189 (1) 4"
  = 189¹ part 4) and administrative-offence cases, but the DATA uses them almost only for first-instance
  criminal decisions (appeals/supreme criminal: none; admin offences: none) — classifier counts are
  lower bounds; civil has ~90 dispute categories only
- **ecd.court.ge** is ASP.NET POST+JSON — always send `Content-Type: application/json; charset=utf-8`; dates
  are `YYYY-MM-DD` (or `null`); decision dates come back as C# `/Date(ms)/` (use `_parse_csharp_date`)
- **supremecourt.ge is rate limited — 10 requests/minute on `/ka/*`** (`x-ratelimit-limit: 10`, then 429
  + `retry-after`) — and bans bots: `403 "Blocked for bot activity"`. This IP was banned on 2026-11-20
  for hours on `/ka/cases`, `/ka/getCases`, `/ka/fullcase` while `/ka/schedule`, the Grand Chamber pages
  and PDFs still answered. `SupremeCourtAPI` paces `/ka/*` at 7 s (class-level state), honours
  Retry-After (waits once if <= 20 s), holds `/ka/*` for 60 s when remaining=0 and for 15 min after a
  bot ban, never retries 4xx/5xx, caches 1 h, and returns `error_code` ∈ {`rate_limited`,
  `blocked_for_bot_activity`, `not_found`, `http_error`, `network_error`, `empty_response`,
  `layout_changed`, `bad_input`}. `empty_response` / `layout_changed` are NOT "no results". **Do not work
  around a block** (no proxy / UA / header tricks, no parallel loops); call `supreme_*` tools sequentially
  and give the user https://www.supremecourt.ge/ka/cases
- **supremecourt.ge** is GET+HTML — Georgian full-text must be URL-encoded (`urllib.parse.urlencode`);
  dates are `YYYY/MM/DD`; `supreme_api_token` is decorative (ignored); category codes apply to palata 0/1 only
- **Grand Chamber decisions are NOT in `/ka/cases` search** — they live on static `/decisions-grand-chamber/...`
  pages as PDFs; `grand_chamber()` scrapes their titles + PDF URLs
- **Grand Chamber 'norms' category** (`didi-palatis-gadatsyvetilebebshi-gamoyenebul-normata-ganmartebebi`) is a
  single PDF of compiled binding norm interpretations — the highest authority below the Constitution/law
- **court registers:** notices are not an archive (~4 months); hearings only upcoming; tcc has no total count
  (a search needs name text >= 3 chars); other courts' hosts have no `/ka/Sessions/Search`
- **Constitutional Court:** the site needs `YYYY-MM-DD` dates (DD/MM/YYYY gave 404; the wrapper converts);
  a bare `/ka/judicial-acts` returns "record not found" — pass `fullsearch`/`intext`/`number`; full-text
  search needs `intext` + `intextsearch=intextsearch` (the wrapper adds it); intext search is
  NON-DETERMINISTIC (results flagged `results_unstable`); detail pages use `?legal={id}` and the act text
  lives in `id="printablePageContent"` (balanced-div walk)
- **HUDOC rate-limits bursts** (empty/404 answers) — `EchrAPI` defaults to 0.5s delay, agents call
  `echr_*` sequentially. HUDOC query must include `contentsitename:ECHR` and exclude `doctype:PR`; free text
  is a bare `("…")` term (`text:` is not a field); doctypes HEJUD / HEDEC / HECOM / CLIN, translations
  `HJUD<LANG>` / `HDEC<LANG>` (Georgian: HJUDGEO / HDECGEO); `judgementdate` is `DD/MM/YYYY hh:mm:ss`;
  date filter `kpdate>="YYYY-MM-DDT00:00:00.0Z"`; a burst WITHOUT a `sort` parameter answered 404 — keep
  `sort`; itemids look like `001-57574`; an unknown itemid gives an empty body (now an error); full text is
  an HTML body with numeric entities — run through `_html_to_text`. No Cloudflare challenge was seen
  from the wrapper's browser-consistent headers (~20 requests, 2026-11-20); if a 403 appears check the
  `Cf-Mitigated` response header before blaming the endpoint (the wrapper retries once as plain `curl/<version>`)
- **HUDOC-EXEC** fields (lowercase): `execstate`, `execappno`, `execisclosed`, `execsupervision`
  (STAND / ENH), `exectype` (L leading / R repetitive), `execdocumenttypecollection` (CEC = case record;
  acr/… = documents), `execjudgmentdate`
- **PDF fetching** refuses non-public hosts (SSRF guard); most pre-2010 supremecourt.ge PDFs use legacy Georgian
  fonts — without `pdf_text`'s conversion every library returns Latin gibberish ("saqarTvelos")
- **`court_verify_act` requires BOTH barcode and case number** — one alone returns an error page

### Registry gotchas

- **CAPTCHA / login-protected endpoints are deliberately NOT wrapped — do not add them, do not solve or
  bypass them:** enreg `show_app` (applicant personal data; deliberately excluded) and paid extracts
  (order via napr.gov.ge / my.gov.ge); the old CAPTCHA on `show_legal_person` was REMOVED upstream
  (live 2026-12-21: the site's JS sends constant `enteredCaptcha=1`, old flow commented out), so
  `CompanyRegistryAPI.company_detail` / `company_detail_by_id_code` now wrap the anonymous entity card,
  application history and `GetBlob` document links (no download helper; 11-digit numbers scrubbed; a
  re-enabled CAPTCHA is reported as `captcha_required`); naprweb and naprlmr
  `/api/app/{id}`; the NBE debtors registry and execution-proceedings search (my.gov.ge services 38/41,
  reCAPTCHA v3); rs.ge `TaxPayersRegistry` (taxpayer / VAT-payer / lien check, reCAPTCHA); reportal.ge
  report FILES (financial / management statements, audit reports: login or an SMS code — everything
  else on reportal.ge is wrapped in `reportal_api.py`); the MS DECISIONS document gate (complainant's
  personal number); MSDA parking / taxi / consultant portals; ctd.cpb.gov.ge (login); saras.gov.ge
  `/app`, `/company`, `/aml` portals; my.gov.ge personal services (login); eservices.rs.ge (login); FARA
  `GetFaraByID` / `GeteFilesByRegistrantID` / `GetOrgNameByUserID` (401); cesko.ge, labour.gov.ge,
  moh.gov.ge (Cloudflare managed challenge); companyinfo individual-entrepreneur pages and `/uploads/`
  (robots); Sakpatenti and tenders.procurement.gov.ge are allowed only for single lookups (robots
  policies above); declaration.acb robots
  `Crawl-delay: 480` → 5 s pacing, never bulk
- **Exclusive end dates:** enreg `s_app_to_date`, mmr `s_app_to_date`, naprweb `dateto`, naprlmr `flTdate` are all
  EXCLUSIVE — the wrappers send end+1 day and report the inclusive period
- enreg `find_legal_persons` / `find_participations2`: names < 4 characters and e-mails without "@" are
  silently ignored; pages >= 15 of a large result wrap to page 1 (wrapper errors); `s_app_regnumber` is
  case-sensitive (wrapper uppercases); enreg application rows show only the applicant, not the subject
  company — use `company_detail` (the old CAPTCHA note is stale); applicant PII (`show_app`) is never returned
- naprweb: `regno` 6 digits = sequence part in every year, "abc" = whole table (validated); an unknown
  cadastral code → 1132 junk rows or the whole table (wrapper → `found=false`); 60 s gateway cut, ID
  windows <= 92 days, organisation names in `person` always time out; ID-code (`person`) searches without a
  date range time out — default 90 days; name/address searches default to 3 days (max 7)
- mmr: no creditor-side search; `show_lien_details` for a bad id is an empty template (marker
  "უფლების რეგისტრაციის თარიღი"); `see_details` (full item text) returns an empty body anonymously
- `maps.napr.gov.ge` fails TLS (hostname mismatch) — use `maps.gov.ge`
- **companyinfo.ge robots.txt** disallows individual-entrepreneur pages (legalForm 1 — excluded), three
  listed corporations and `/uploads/` on the API host (links scrubbed from
  `corporationAffiliations[].document_link`, `ownership[].documentLink`, `affiliations[].documentLink`). The
  www site (SSR Angular) hangs; use the API at ~1 req/s. Junk duplicate rows exist (`idCode` with a leading
  space) — deduped. Role labels can be dirty; `getcorporation/<unknown>` = empty body,
  `corporations/<unknown>` = all-null shell, `people/<unknown>` = HTTP 500; `status` is an exact-text filter;
  affiliations are newest first
- **Geostat API:** `X-RateLimit-Limit` 300 per 60 s on entity endpoints, 600 on lookups — 0.4 s spacing;
  it returns directors' personal numbers and phones (public; `head_id_number`, `phone`); `size=4` (unknown) and
  `isActive=false` are no-ops; `/representatives` has no paging (BoG: 475 rows)
- procurement list titles of individual entrepreneurs include personal numbers; the supplier-list
  `q=` search also matches entry BODIES (`matched_in: "text"` = the query is only mentioned there)
- e-procurement date ends differ per module and ISO dates are silently ignored (see the Public
  procurement section); tender search returns 4 rows per page — a supplier's full history is many
  calls, never loop over all pages
- reportal.ge / saras.gov.ge "served" dates (publication + 10 days) and the MS DECISIONS deemed-service
  dates are the SITE's statements: return them with the note / norm, never as certain

### Administrative bodies and regulators gotchas

- InfoHub semantics (types, `receiptDate*` vs `fromDate/toDate`, repeated `types=`, 204 for a missing id,
  leading-space numbers) are in the Administrative bodies section. `fromDate/toDate` do NOT filter the decision date
- Procurement dispute engine ignores free-text org names — resolve via `find_organization`
- comcom.ge: filters are base64(JSON) in the URL path (`/ge/legal-acts/{section}/{b64}/{offset}`), 3–4 s per
  request; total = last pager offset + rows on the last page
- nbg.gov.ge: gateway `/gw/api/pg/...` needs `Accept-Language: ka`; AML sanction details only by slug (numeric
  id → 204); the supervisory-measures list is HTML inside six CMS pages. Public registers
  (`nbg_registers_api.py`): banks/microbanks/PSP/securities pages are Next.js `__NEXT_DATA__` (some
  fields null/dirty records skipped explicitly); NBG pages carry `language` quirks — the wrapper sends
  `ka` where English returns blank titles; non-bank register `.xls` files are legacy OLE (not
  stdlib-parsable; link only), the MFO register is `.xlsx` (stdlib zip+XLSX parser, ≤5 MB); docs
  `directories_and_applications` returns 5–10 items/page with total=573; robots.txt disallows only
  `/generate-structure-pdf/`. `nbg.gov.ge` pages for registers are citeable reference data only
  (authority_level 1); no CAPTCHA/login.
- gnerc.org: the list needs `formsubmit=1`; no dates in rows (the year comes from the file path); a missing PDF
  = HTTP 500; dates accepted only for ONE day / month / year
- hcoj.gov.ge: register frozen at 2023-06-02; no separate disciplinary corpus
- **PDP / SAO:** PDPS full decisions are NOT published — type 980 holds anonymised narrative summaries of ~100
  decisions from 2023; before that only the precedent compilation PDF; PDPS news (978) and foreign-DPA decisions
  (1068) appear in the site search but their detail pages 404 (`detail_available: false`); `search(section="decisions")`
  filters the mixed search page PER PAGE (`total` is site-wide); the site search does not exist for PDF
  sections (local title match over <= 7 list pages). oldpdp's `/ka/decisions`, `/recommendations`,
  `/organization` and `/api/search` return HTTP 500 — individual decisions and inspection results from before
  2023 are not published anywhere online. Some PDF cards are undated
- SAO: `search_reports` knows only `total_pages`; report pages without a PDF give `pdf_url: None` (not an error);
  the `documents` list can repeat a title (two versions = distinct PDFs). `/api/stats` (charts) returns 500
- Declarations: the API has no paging — a broad `key` downloads the whole result (several MB, up to ~7 s) before
  the newest `limit` are kept; field names keep the API's typos (`OwnerLatsName`, `Enterprice`);
  `DeclarationHistory` shape is unverified. Political finance: advertisement `ad_type` is often "-" ("" returned)
- FARA: no positive sample exists, so record parsing beyond pass-through is untested

### PDF / analytics gotchas

- **matsne PDF downloads need a real publication number** — `/download/{id}/0/...` → Access Denied
- supremecourt.ge `get-analitics` needs a fresh CSRF token; a stale one gives HTTP 405
- Procedural-deadline limits: start-date choice is the user's; no CPC 201 / 259¹ / enforcement / Constitutional
  Court terms; special APC chapters carry shorter terms (`special_regime_warning`); criminal results on a
  non-working day need an intake check

### Person data and ethics

- Registry, court-notice, insolvency, hearing, donation and declaration data is personal data. Keep the
  `warning` in every result; never turn a `name_only` hit into a statement about a person; use declarations
  and `include_personal` only for a concrete legal question

## PRO access

Verified 2026-12-01 (matsne help page `/ka/node/206` + live pages); the earlier note that the JSON API
"bypasses the paywall" was wrong.

- **Free for everybody:** every document's original text; consolidated current and historical versions of
  LAWS and codes (`?publication=N`, `linked/{id}/document`); version lists, amending-act lists, the amending
  acts themselves; the article diff (`compare_versions`, `changes`)
- **Paid (39 GEL/month per user, or 4 GEL per act):** consolidated versions of SUBORDINATE normative acts.
  Signed out, the view page AND `linked/{id}/document` return the ORIGINAL text for any publication, HTTP 200,
  with only a notice in the page — e.g. MoF Order №996 (1167887): 402 amending acts, anonymous text = 2011.
  The wrapper flags this (`paywalled`) instead of passing the original off as current; nothing bypasses it.
  Free alternative for ONE article: `matsne_reconstruct_article` (unofficial, from the free amending acts only)
- **With the user's own account** (`--login` saved session, or `MATSNE_USERNAME` / `MATSNE_PASSWORD`): the server signs in and reads what
  that subscription covers. Confirmed 2026-12-01 in a browser session the account owner signed in to (doc
  4578118 and 1167887): every page has `<body class="… logged-in …">`; `/ka/user` shows no login form; the
  current page is the latest publication (notice block = "კონსოლიდირებული ვერსია (საბოლოო)", tree URL
  `/tree/{id}/31`, PDF `/download/{id}/31/ge/pdf`); `?publication=30` and `=0` serve exactly that version
  (notice "ყურადღება! ვერსია … არ წარმოადგენს დოკუმენტის ბოლო რედაქციას"); `linked/{id}/document` returns the
  CONSOLIDATED text; laws look the same as signed out. Still unverified: the wrapper's own form POST end to end
  (`--login` diagnostics, 2026-12-01: `POST /ka/user` → 302 `/ka` setting `SSESS…`, `Drupal.visitor.login_history`,
  `XZCookie`, `TS…`; the HOME PAGE `/ka` has NO `<body>` state class, which the wrapper had misread as
  `login_unconfirmed` - it now confirms such a login with one `GET /ka/user`. VERIFIED end to end 2026-12-01:
  `--login` → OK, act 4578118 consolidated; a fresh process with no env credentials → `session_source:
  saved_file`, `--auth-check` RESULT OK with an `article_diff` of the paid act), the page a wrong password gets, and the
  notice for an account without a right to the act — those offline fixtures are synthetic
- Accounts are personal: each user configures their own; do not ship or share one account
- **Access Denied documents** (e.g. 6382847, 6427001) answer the generic denial page on every endpoint, also for
  a signed-in subscriber; `suggest` still lists them — keep them in results with metadata only

## Reference

Full endpoint documentation in `SKILL.md` — read it before modifying API methods.
