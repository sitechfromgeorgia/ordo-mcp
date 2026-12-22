# Changelog

All notable changes to Ordo (`ordo-mcp`) are documented in this file.

## [Unreleased] — 2026-12-23

### Added — deep audit of MS MAPS, MS Infrastructure and letters.ms.gov.ge (2026-12-23)

- **Tool count: 326** (was 311), 5 prompts, 6 resources, **1096 offline tests in 40 files** (was 1061 in 39), smoke 7/7.
- **MS MAPS (`msmaps_api.py`, 7 new tools + richer layer tree):** `ms_map_parcel_geometry` (public unified-search WKT/bbox/centre), `ms_map_layer_info` (`layer-meta-info/{id}`), `ms_map_layer_datasource` (`/lr-ds/{id}` + fields/geometry types), `ms_map_distinct_values`, `ms_map_layer_features` (bounded public WFS query by bbox/simple polygon/field+value for `MS_MAPS`, `UNIVERSAL_INTEGRATION` and Tbilisi `TBILISI_ARCHITECTURE` layers via city WFS `cite:ARCHITECTURE_LR`), `ms_map_object_details` (`/search/search-object-by-lr-id-and-obj-pk`, scrubbed), `ms_map_result_geometry` (`unified-search-result-geometry`). Construction-permit layers identified: **261644** `მშენებლობის ნებართვები` / Construction Permits (TAS, `ARCH_LR_ID=1007`, statuses 1 თანხმობა / 2 უარყოფა / 7 შუალედური) and **423446** `მშენებლობის ნებართვა` / Construction Permit (municipal letters, group 12505). Live audit at example parcel `01.15.03.005.003`: point alone misses permit polygons; parcel polygon intersects 3 TAS permits including approved `OBJ_ID 196472`. 401/auth-gated endpoints (thematic maps, layer-groups, fields/objects config, napr-controller, polygon search, parking, attachments, 3D) documented and excluded.
- **letters.ms.gov.ge (`MsApplicationsAPI`):** `list` accepts `municipality_ids='all'|list` (server-side union; all ~308,208) and `sort=asc|desc`; new `categories(municipality_id, parent_id=0, is_docflow=1)` (`/ms/categories/flat`, Tbilisi 52 top-level); `get(..., document_no=...)` picks a chain document by number; decoded labels/codes from the site bundle + live cases (`DOCUMENT_STATUS_LABELS/CODES`, `RESULT_TYPE_LABELS/CODES`, `CASE_STATUS_LABELS/CODES`, `INCOMING_TYPES`); document metadata now includes incoming/direction group, parent id, deadline, action document id; orgCode exposed only when 9 digits; `answerDocumentValues` HTML never returned; answered filter labels remain server-limited (status/date/category/fullText ignored by the public endpoint, 403 on signed-in `/ms/case/applications`).
- **MS Infrastructure (`MunicipalInfrastructureAPI`, build.municipal.gov.ge):** `projects` adds `subcategory_id`, `district_ids`, `classificator_id` and legacy `planning`; new `work_types` (263 used / 1,614 full CPV; clientId query required), `category_tree`, `regions`, `districts`, `projects_advanced` (status optional, classificator/address/withoutTender, id/status sorts only), `municipalities` (65 from static JSON), `file_url`; project details expose executor company, map ids, shapefile, document names. Anonymous file downloads `/storage/download/promise/main/{24-hex}`; `/build/member/*` (auth), `/api/addresses`, `/build/categories/projects/count` (404) and `/v3/session/public` (403) excluded.
- **Tests/fixtures/docs:** 10 build fixtures + 15 tests, 14 msmap fixtures + 11 tests, 7 letters fixtures + 8 tests (total +34 tests); AGENTS/SKILL/README updated with construction-permit retrieval recipe, decoded labels, privacy boundaries and exclusions. Live verification used REA browser/network captures plus curated fixture captures; full offline suite 1096 passed.

## [Unreleased] — 2026-12-21

### Added — anti-corruption/public-money sources, company graph & opt-in BIA/tenders.ge (2026-12-21)

- **Tool count: 311** (was 274), **5 prompts**, **6 resources**, **1061 offline tests in 39 files** (was 918 in 32), smoke 7/7.
- **companyinfo.ge expanded to 7 tools:** `companyinfo_company_search` filters (status/address/email/legal form/date range), `companyinfo_people_search` (single-word names, filters, comp_count/company_id; home address never returned), `companyinfo_lookup` typeahead, `companyinfo_graph` (merged company/person relationship graphs + graph-card flags, bounded), `companyinfo_meta`; `companyinfo_company` adds state-programme beneficiaries (NOT beneficial owners), privatization and financial-report links; `/ka/dbs` download shelf deliberately not wrapped (static bulk historical files, personal data).
- **BIA (`business_bia_api.py`) added as owner-authorized Tier 2 opt-in business source:** 29 business sources now (was 28, default count unchanged); category/subcategory listings, anonymous cookie-jar search, full public detail fields (trademarks, registration, NACE, branches, tender history, contacts), `bia_company`/`bia_catalog`; ToS §2.1 warning, 2 s pacing, no city filter (login-gated upstream), paid tabs never touched.
- **tenders.ge opt-in wrapper (`tenders_ge_api.py`, 3 tools):** `tenders_ge_search/get/org` for private/corporate tenders; GET only, 50/page, exact dates only, no bulk/attachments/winner/bids (login-gated); ToS warning on every result, explicit contact for licensed/API permission. Official e-procurement and tendermonitor remain unchanged.
- **Anti-corruption & public-money sources (new tools):** `sanctions_screen` / `sanctions_debarment_check` / `sanctions_list_status` / `sanctions_refresh` — cached official OFAC SDN, UK FCDO/OFSI, EU consolidated, UN SC lists + World Bank/EBRD/IDB debarment lists (TTL 24 h, 11-digit numbers scrubbed, `name_only` vs `id_confirmed`, cross-debarment flags); FITR Foreign Influence Subjects Registry (`fitr_*`, 5 tools); `nbe_public_notices` (metadata/link only, PDFs never auto-fetched); ComCom registry licences/seizures (2 tools, cloaked-spam tabs blocklisted); `fiscal_*` + `mof_*` budgets (8 tools, fiscal.ge CC BY 4.0, MoF XLSX with `unit_verified`); `nasp_soe_list`/`nasp_soe_sources`, `rda_cooperatives`, `innovation_status_companies`/`company` (5 tools); `sao_annual_reports`; `kutaisi_council_sessions`/`session`; `insolvency_get` (detail + link-only attachments, optional bounded PDF text; participants names only).
- **Asset declarations:** `error_code="blocked"` on portal WAF pages with documented IDFI yearly XLSX / FOI fallback (never bypass); 5 s pacing retained.
- **Docs/playbooks:** `AGENTS.md`, `SKILL.md` and `README.md` updated — corruption-scheme → source matrix (procurement, debarment/sanctions, hidden owners/PEP links, party capture, subsidies/SOE/municipal budgets, asset hiding/enforcement, media/regulatory capture), privacy boundaries and documented negatives/exclusions; `tender_investigation` prompt updated for opt-in tenders.ge, BIA and sanctions screening.
- **Tests/fixtures:** scoring, pagination, XLSX/CSV/XML parsers, cache integrity/TTL, privacy scrubbing, ToS warnings, error paths and mock-HTTP/live-guarded smoke scripts for every new module.

### Fixed — live audit of every business source (2026-12-21)

- **Yell.ge:** category ids/names returned by `categories()` now resolve exactly (numeric rub id or
  live name) before canonical synonyms — `3457`/`აბაზანის ავეჯი - ვაჭრობა` no longer route to rub 3 or
  `not_applicable`; a page past `total_pages` returns an empty page instead of repeating the last page;
  `company()` unions every phone from the detail page and strips ` |` from categories; `restaurant`
  explains that yell.ge keeps restaurants in the unwrapped `resto.php` section.
- **City24:** removed three cities that do not exist live (`borjomi`, `mtskheta`, `zestaponi` → now
  `not_applicable`), added the three missing live top-level categories (`communications-media`,
  `religion`, `pets`), page-past-end is an empty page with unknown total instead of a false zero.
- **Madloba:** city-specific categories returned by `categories(city)` resolve by exact id/name before
  synonym mapping; `company()` derives categories from detail breadcrumbs/city categories.
- **Biznesebi:** deduplicated detail categories; `GIVES` no longer claims `legal_name` (not published).
- **GoBatumi:** name search accepts 3-character queries (`rio`), Russian place and category names
  resolve (ka/en/ru), full description is parsed (not truncated `og:description`), query+category is
  reported `not_applicable` instead of silently emptied; TripAdvisor no longer claimed as social.
- **TradeWithGeorgia / BAG / ICCA / EUGBC / AMCHAM / Compania:** unsupported city/category filters
  return `not_applicable`; EUGBC lists all 121 unique members (name-only cards, logo-link websites);
  BAG reads `<div>` descriptions; AMCHAM parses double-quoted links; Compania treats HTTP 404 past
  page 1 as an empty page.
- **InfoAjara:** query-only searches all five endpoints; websites validated (e-mails, prose and
  multi-URL strings no longer become `website`, e-mail goes to `emails`); trailing-comma coordinates
  parsed; Russian municipality names resolve.
- **Phonebook:** `company()` separates city (`addressLocality`) from region (`addressRegion`); the 11
  Tbilisi district slugs map to Tbilisi so Tbilisi queries keep them; listing now returns website.
- **Kompas:** city map covers all 18 live cities (Rustavi, Zugdidi, Mtskheta, Sighnaghi, Mestia,
  Samtredia, Poti, Kazbegi/Stepantsminda); **IBN:** a city filter now returns `not_applicable` instead
  of rows silently emptied by the local filter.
- **100doc.ge:** all 21 live city clinic lists supported; **medicard.ge:** `მესტია`,
  `დედოფლისწყარო`, `Clinics and doctors`/`clinics` and `სხვა`/`Other` labels accepted;
  **wine.gov.ge:** e-mail-in-website links go to `emails` (website empty), query searches derive
  `total_pages`; **getwine.ge:** coverage count updated to 684.
- **Core (`business_api`/`business_common`/`business_dossier`):**
  - Geostat page 1 (often 100% excluded sole proprietors) no longer hides legal entities: bounded page
    advance (up to 5 pages) + `incomplete: true`/`incomplete_sources` when the budget is exhausted.
  - Detail pages revealing different non-empty 9-digit ID codes are never merged; the other group is
    reported in `similar_candidates`/`conflicts` (no mixed phones/emails).
  - 11-digit personal numbers in spaced/dashed formats are scrubbed everywhere.
  - Website-probe cache key includes the full site URL path/query; response headers pass to
    `analyze_website_html` (Drupal/Laravel stack detection works live).
  - Cache key is a SHA-256 of raw args (no collision between distinct 11-digit queries; source_id case
    preserved).
  - `resolve_category("dental clinic") → dental`; punctuated legal forms (`ი/მ`, `ი.მ.`, `ა(ა)იპ`, …)
    dropped from `name_core`/`name_key`; Georgian case-inflected city forms (`ბათუმში`, …) recognised;
    `fb.me` social keys supported.
  - Keyless `company_key` rows now get resolvable fallbacks (`src:<source>:<source_id>` / no-city
    `name:<key>|`), and ambiguous candidate keys are distinct.
  - **Cross-source discrepancies preserved (owner request):** merged items carry `source_values` and
    `differences` for scalar fields where sources disagree; `business_search` exposes `conflicts`;
    `business_company` returns bounded `source_records` (each source's own facts + URL).

### Added — 5 business directory/catalogue sources (23 → 28)

- **`1020` (`1020.ge`)** — Tier 1 default: SSR categories + `/ajax/get-businesses.php` name/city
  search + detail; 9-digit ID codes, legal names, contacts; 11-digit sole-proprietor codes withheld.
- **`dentos` (`dentos.ge`)** — Tier 1 default dental vertical: 230 clinics, SSR listings + text/address
  search; `*.dentos.ge` subdomains are source profiles (never the clinic's own website/domain key).
- **`expertclub` (`expertclub.ge`)** — Tier 1 default: 67,312 places across 39 cities, SSR
  city/category browse + JSON-LD detail (coords/hours/website; JS-only search; no phone/email/ID).
- **`lari` (`www.lari.ge`)** — Tier 2 opt-in: 126 categories, 20/page, query search `/search/12/<q>`;
  ToS republication restriction; no detail pages.
- **`market` (`market.ge`)** — Tier 2 opt-in: legacy static 57-category catalogue (no search/details).
- New modules `business_new_dirs_api.py`, `business_catalogs_more_api.py`; `business_sources` now lists
  28 sources (21 default, 7 opt-in). Stale robots exclusions for `1020.ge`/`dentos.ge` removed.
- **Verified exclusions updated in `NOT_WRAPPED`:** `bia.ge` (public basics exist, but ToS §2.1 forbids
  automated browsing/downloading; deeper fields paid), `georgiayp.com` (ToS forbids automated access;
  old HTTP-403 note stale), `08.ge` (duplicate `*` robots groups + operator intent + AI crawlers),
  plus newly evaluated `finfo.ge`, `tenders.ge`, `itrade.ge`, `statsnet.co`, `opencorporates.com`,
  `kompass.com/z/ge`, `opensanctions.org`, `data.gov.ge`, `data.mepa.gov.ge`, `info-tbilisi.com`
  (expired TLS), `creditinfo.ge`, `dnb.com`, `google.com/maps`, `linkedin.com`.

### Added — NBG public registers, enreg entity detail, tendermonitor

- **`nbg_registers_api.py` + 7 MCP tools** — official NBG licensed commercial banks, microbanks,
  payment service providers, securities-market participants, non-bank register file links, stdlib
  XLSX parser for the microfinance register, and the supervision directories/applications register.
- **`registry_company_detail`** (`CompanyRegistryAPI.company_detail` / `company_detail_by_id_code`) —
  the enreg public entity card, application history and `GetBlob` document links are anonymous (the old
  CAPTCHA was removed upstream); applicant personal data (`show_app`) is deliberately excluded and all
  output strings are scrubbed of 11-digit numbers.
- **`tendermonitor_api.py` + 3 MCP tools** — tendermonitor.ge public tender analytics (CSRF session
  handled): `tendermonitor_search`, `tendermonitor_tender`, `tendermonitor_organization` (bounded
  summary from a ~7 MB page); bulk archives/export not wrapped; Tier 2 mirror, verify in official tools.

### Added — documentation & investigation workflow

- New MCP prompt **`business_investigation`** (multi-source business/person sweep: discover → resolve →
  enrich → cross-check registers → reconcile disagreements → subagent split). All prompts share `_RULES`.
- New MCP prompt **`tender_investigation`** (anti-corruption tender/public-money investigation: official
  e-procurement first, `tendermonitor_*` risk analytics, bidder registry/ownership, person links, asset
  declarations & party finance, explicit red-flag report; tenders.ge notified in `NOT_WRAPPED`: its
  ToS forbids copying/reuse without agreement — never scraped; manual_url/licence_contact supplied).
- `business_sources().not_wrapped` entries for **bia.ge**, **tenders.ge**, **08.ge** and **itrade.ge**
  now carry `manual_url`, `licence_contact` and `access` (human follow-up or licensed/written-permission
  access only; e.g. tenders.ge info@tenders.ge, +995 322 47 88 77; bia.ge sales@bia.ge / info@bia.ge,
  +995 32 219 55 55); the tool never automates those sites. `AGENTS.md`/`SKILL.md` gained a tender &
  public-money anti-corruption playbook and the routing table points to it.
- **`AGENTS.md`:** new "Using Ordo — request routing and investigation playbooks" section (business,
  person, legal routing; reconciliation; subagent guidance; hard personal-data rules); business
  architecture and gotchas updated (enreg CAPTCHA note was stale, now corrected; NBG registers).
- **`SKILL.md`:** new "Business search and directories" reference (28 sources, contracts, discrepancies,
  playbook) + NBG / enreg-detail / tendermonitor sections; `README.md` business source table, tool
  list and counts updated.
- Counts: **274 tools** (was 263), **5 prompts** (was 3), **918 offline tests in 32 files** (was 805 in
  28), 7 smoke checks. New live test scripts: `business_new_dirs_api`, `business_catalogs_more_api`,
  `nbg_registers_api`, `tendermonitor_api`.

## [Unreleased] — 2026-12-16

### Fixed — Business name lookup, ID code and website normalization (found in live sales use)

- **A `business_search` item now resolves back by name + city.** `business_company`, `business_contacts`
  and `business_dossier` asked the sources for the name exactly as listed, so `სასტუმრო ერა პალასი`
  never matched the register's `შპს ერა პალასი` (`found: false`, no candidates). The sources are now
  asked for the distinctive words (`name_core`: legal forms and generic words dropped;
  `query.searched_as`), the name as written only as a second try.
- **Listings already in the response cache join a lookup without a request** (`_cache_related`,
  `sources_checked[].via: "response_cache"`): the listing-only directories (yell, city24, phonebook,
  kompas, madloba) cannot be searched by name, so a name lookup used to lose them - and the ID code
  they publish.
- **A name lookup keeps the ID code and the registry layer:** when a detail page reveals the ID code,
  the registers are asked once by that code (`_details`, second round).
- **`company_key` is accepted by `business_company` and `business_dossier`** (as by
  `business_contacts`): `id:…` = the ID lookup, other keys from the response cache with no request.
- **New output:** `similar_candidates` + `similar_note` (same-named records that were NOT merged into
  the answer), `other_names`; an ambiguous name still returns `candidates` and guesses nothing.
- **Websites are normalized** (`norm_website`: lowercase scheme and host, no trailing slash; Geostat
  gave `https://WWW.EXAMPLE.GE`); `domain:` keys are unchanged; `business_contacts` lists
  `http` / `https` / `www.` variants of one site once.
- **Merge rules:** domains a single typo apart no longer block a name+city merge (`_near`); hotel-chain
  hosts (`SHARED_HOSTS`: marriott.com, hilton.com …) give no `domain:` key - two hotels of one chain
  were merged on it; spellings of one name no longer turn its phone into a "generic" key
  (`_name_count`); accented Latin letters are folded in name keys (`Méridien` = `Meridien`).
- **`business_dedupe_plan`** reports unknown record fields (`ignored_fields` with `did_you_mean`,
  `fields_note`) and accepts `phone` / `email` / `social` / `category` / `web` / `tax_id`
  (`field_aliases_applied`) - `phone` instead of `phones` used to give `groups: []` silently.
- **Errors:** every `business_*` method returns `{"error", "error_code"}`; an unexpected exception
  becomes `error_code: "internal_error"` (`_guarded`); a non-list `sources` is `bad_input`.
- **Tests:** 11 new offline tests (round trip by name + city with the ID code kept, lookup without the
  cache, `company_key`, the detail-page ID code, website normalization, merge rules, dedupe field
  warnings, structured errors); total offline suite: **805 tests** across 28 files. Tool list
  unchanged (263).

### Added — 10 Additional Georgian Business Sources (13 -> 23 live sources)

- **`business_extra_dirs_api.py`** (4 general & regional directories):
  - `infoajara` (`infoajara.com` — official Adjara Tourism Agency REST JSON API, ~2,439 entries across
    13 municipalities: hotels, restaurants, travel agencies, entertainments, transports);
  - `phonebook` (`phonebook.ge` — national B2B directory by NACE category × 83 municipalities, with
    9-digit ID codes and `LocalBusiness` JSON-LD);
  - `kompas` (`kompas.ge` — national city × category business portal with JSON-LD details);
  - `ibn` (`ibn.ge` — curated Georgian business catalogue across 45 categories).
- **`business_verticals_api.py`** (6 vertical sector portals, returning `not_applicable` with 0 HTTP
  requests for unrelated categories):
  - `doc100` (`100doc.ge` — ~1,222 medical & dental clinics);
  - `medicard` (`medicard.ge` — clinics, dental, beauty & fitness via `/api/book/` allowed by `robots.txt`);
  - `korter` (`korter.ge` — real estate & construction developers across Tbilisi, Batumi, Kutaisi, etc.);
  - `wine_gov` (`wine.gov.ge` — National Wine Agency wineries register with 9-digit ID codes; natural
    persons excluded);
  - `getwine` (`getwine.ge` — 681 Georgian wineries; `robots.txt` sets `search=yes, ai-input=yes`);
  - `fixup` (`fixup.ge` — auto services listing).
- **Tests & fixtures**: 41 new offline tests across `tests/test_business_extra_dirs.py` (10) and
  `tests/test_business_verticals.py` (31) backed by 29 new sanitized synthetic fixtures (total offline
  suite: **794 tests** across 28 files).
- **Deliberately not wrapped (verified `robots.txt`):** `08.ge`, `1020.ge`, `dentos.ge` (trailing
  `User-agent: * / Disallow: /`).

### Added — Business Dossier & Website Tech Profile (Phase 2, 2 MCP tools, 261 -> 263)

- **`business_dossier.py`**: `BusinessDossier` and pure `analyze_website_html`:
  - `business_web_profile`: SSRF-guarded, `robots.txt`-respecting website digital-readiness profiler
    (HTTPS/redirect detection, mobile viewport, CMS/stack detection, Schema.org JSON-LD & OpenGraph,
    languages `ka`/`en`/`ru`, online booking/payment/chat/analytics widgets, on-site contact extraction,
    factual `gaps`, 14-day TTL cache).
  - `business_dossier`: one-call parallel public-data dossier aggregating `business.company`,
    governance (`companyinfo` + `geostat`), SARAS `reportal` size category & sanction orders,
    public procurement (`eproc` tenders + CMR + black/white lists), construction permits (`companyinfo`
    + `tcsa` name-only fallback), liens (`lien_registry`), and `web_profile`, returning objective
    `digital_gaps`, `activity_signals`, `provenance`, `sources_relied_on_count`, `missing_sections`,
    `skipped_sections`, and `partial` with recursive 11-digit personal-number scrubbing.
- **`tests/test_business_dossier.py`**: 21 offline tests (total offline suite: **753 tests** across
  26 files; **263 MCP tools**).

### Added — Business Search Layer (MVP, 6 MCP tools, 255 -> 261)

- **`business_common.py`**: unified normalized company record schema (`record()`), Georgian/English/Russian
  category taxonomy (30 canonical categories with NACE prefixes) and city dictionary (25 cities), phone /
  e-mail / website / social / name normalization, identity-key extraction, and the stdlib-only
  `BusinessSource` adapter base class (fixed `OrdoMCP/0.5` User-Agent, `>= 1.3 s/host` pacing, structured
  error codes, no CAPTCHA/403/429 workarounds).
- **`business_api.py`**: `BusinessSearch` aggregator over 13 public sources (2 registers + 11 directory /
  catalogue / association adapters) with:
  - parallel per-host fan-out, structured `missing_sources` / `partial` and `skipped_sources` semantics;
  - union-find cross-source deduplication (`id` / `phone` / `domain` / `social` / `name+city`, conflict
    protection for distinct 9-digit ID codes, generic-number detection);
  - polite SQLite TTL response cache at `<state dir>/business_cache.db` (`registry` 30d, `listing` 7d,
    `detail`/`website` 14d; `ORDO_BUSINESS_CACHE=off` to disable; errors/partial never cached);
  - SSRF-guarded (`_check_public_url` + `_safe_opener`) and `robots.txt`-respecting `probe_website`;
  - strict personal-data hygiene: 11-digit personal numbers are never returned and sole-proprietor
    register rows are excluded (`excluded_natural_persons`).
- **`business_directories_api.py`**: adapters for `yell.ge`, `biznesebi.ge`, `city24.ge` (Tier 1) and
  `madloba.info` (Tier 2, page 1 + direct detail only per `robots.txt`).
- **`business_catalogs_api.py`**: adapters for `gobatumi.com` (Adjara JSON API), `tradewithgeorgia.com`
  (exporters + published `contact_person`), `compania.ge` (opt-in per ToS; 11-digit IE pages never
  requested), and association member lists `bag.ge`, `icca.ge`, `eugbc.net`, `amcham.ge` (opt-in).
- **`mcp_server.py`**: 6 new MCP tools (`business_search`, `business_company`, `business_contacts`,
  `business_sources`, `business_dedupe_plan`, `business_health`). Total: **261 tools, 3 prompts, 6 resources**.
- **Offline tests & fixtures**: 87 new offline tests across `tests/test_business.py` (36),
  `tests/test_business_catalogs.py` (31), and `tests/test_business_directories.py` (20) backed by 36
  sanitized synthetic fixtures under `tests/fixtures/business/` (total offline suite: **732 tests**).
- **Documentation**: updated `README.md`, `AGENTS.md`, `SKILL.md`, and `smoke_offline.py` (`255 -> 261`).

### Deliberately Not Wrapped

- `gcci.ge` (`robots.txt: Disallow: /`), `bia.ge` and `infoshop.ge` (paid subscriptions), `2gis.ge`
  (anti-bot challenge / paid API), `georgiayp.com` (HTTP 403).
