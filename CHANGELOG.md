# Changelog

All notable changes to Ordo (`ordo-mcp`) are documented in this file.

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
