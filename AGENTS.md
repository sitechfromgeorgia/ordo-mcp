# AGENTS.md — Ordo (Georgian legal research MCP)

## What this is

Python wrappers for Georgia's legal ecosystem, plus a single MCP server exposing everything as
tools/resources/prompts for AI agents that assist lawyers (the server is built for *other people's*
agents — keep tool descriptions self-explanatory and outputs citeable):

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
- **`sao_api.py`** — State Audit Office reports/documents + the Personal Data Protection Service
  (pdp.sao.ge) with its archive (oldpdp.sao.ge) and journal (journalpdp.sao.ge)
- **`anticorruption_api.py`** — officials' asset declarations, political finance monitoring
  (donations, advertising, salaries, party declarations), FARA register
- **`ip_api.py`** — `SakpatentiAPI`: trademarks, patents, industrial designs (single lookups only)
- **`registries_api.py`** — public registries (anonymous endpoints only): companies, real estate,
  liens, movable pledges, lawyers, law bureaus, notaries, procurement supplier lists, mediators,
  insolvency practitioners / private enforcers (NBE), auditors (SARAS), GIAC arbitrators, Revenue
  Service special-status lists, plus companyinfo.ge (Transparency International's company/people
  graph) and the Geostat business register
- **`person_search.py`** — `PersonSearch`: one cross-registry person lookup (pure aggregation over
  the wrapper instances; no HTTP of its own)
- **`deadlines.py`** — `DeadlineCalculator`: procedural deadlines computed from the LIVE norms
- **`state_fee.py`** — `FeeCalculator`: court state fees (სახელმწიფო ბაჟი) from the LIVE CPC art. 39
- **`pdf_text.py`** — PDF text extraction/search with legacy Georgian font repair

**Files:** the modules above, `SKILL.md` (reference docs), `mcp_server.py` (MCP server),
`smoke_offline.py`, `tests/` (offline suite + `fixtures/`), `pyproject.toml`, `uv.lock`, `AGENTS.md`,
`README.md`, `LICENSE`

## Key facts

- **Dependencies only where they buy real capability.** The site wrappers are stdlib-only and
  should stay so (they are plain HTTP + parsing). `pdf_text.py` needs `pypdfium2` (Apache/BSD,
  prebuilt wheels) — imported lazily, so every other module imports without it. Adding a
  dependency is fine when a feature needs it; prefer permissive licenses (the project is MIT —
  AGPL libraries such as pymupdf are out).
- **MCP:** `mcp>=1.0.0,<2.0.0` — the `<2.0.0` pin is required: mcp 2.x removed `mcp.server.fastmcp`.
- **Tests:** an offline suite (no network, fixtures under `tests/fixtures/`) — 420 tests in 15 files (+ `tests/conftest.py`, which points `ORDO_STATE_DIR` at a temp dir per test and sets `ORDO_CREDENTIAL_STORE=off`) —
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
python person_search.py                     # live test: person_find fan-out
uv run python pdf_text.py                   # live test: PDF extraction (needs pypdfium2)
uv run mcp_server.py                        # start MCP server (stdio transport)
```

On Windows the `__main__` tests print Georgian. Most of them reconfigure stdout to UTF-8; if one
raises `UnicodeEncodeError` (e.g. `matsne_api.py`), run `$env:PYTHONIOENCODING="utf-8"; python <file>`.

Offline test files: `test_parsers`, `test_matsne_search`, `test_matsne_text`, `test_matsne_auth` (20;
login / paywall / `changes`), `test_parliament`,
`test_research`, `test_matsne_reconstruct` (33; parser patterns, statuses / confidence, law ground
truth, disk cache + incremental refresh, per-call cap, consolidated short-circuit, nothing written in the repo),
`test_courts` (71), `test_deadlines_fees` (37), `test_agencies` (38; agencies, regulators, SAO report +
header), `test_registries` (38), `test_person_search`, `test_party_declarations`,
`test_ssrf_guard`, `test_mcp_registry` (tool registry + wrapper-signature binding: every tool
argument must exist on the wrapper method it calls). `tests/_harness.py` is the tiny runner that
lets each file run without pytest. Fixtures under `tests/fixtures/` are verbatim captured pages /
JSON (deadline norms in `fixtures/deadlines/norms.json` — rebuild with a script calling
`DeadlineCalculator._article` if a norm is renumbered).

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
  the last page)
- `MediatorRegistryAPI` (mediators.ge HTML), `InsolvencyPractitionerAPI` (`api.nbe.gov.ge/api/public-info/insolvent`
  and `/private-executor`, header `locale: ka`), `AuditorRegistryAPI` (saras.gov.ge `/ka/Auditors`,
  `/ka/Companies`, `/Info/{id}`, `/Sanctions/{id}`), `ArbitratorRosterAPI` (giac.ge/arbitrators),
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

### Person search (`person_search.py`)

- `PersonSearch.find(first_name, last_name, number, sources, timeout)` → MCP tool `person_find`.
  **Name mode** needs first AND last name (letters only, no wildcards/digits); **number mode** takes an
  11-digit personal number or 9-digit ID code; exactly one mode per call
- `PERSON_SOURCES` maps source → modes / host / `opt_in` / label. Defaults = every non-opt-in source valid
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
- **147 tools**, by prefix: 21 `matsne_*` (incl. `matsne_login_window`, `matsne_reconstruct_article`); 8 `court_*` (decisions, article, get, classifiers,
  verify_act, notices_search, notice_types, hearings_search) + 2 `insolvency_*`; 10 `supreme_*`
  (6 court tools: search, get_case, classifiers, case_categories, grand_chamber, hearing_schedule +
  4 `supreme_practice_*`); 3 `constitutional_*`; 3 `echr_*`; 4 `parliament_*`; 2 `verify_*`
  (`verify_citation`, `verify_citations`) + `research_article`; 5 `deadline_*`; 3 `fee_*`; 2 `pdf_*`;
  23 `registry_*`; 4 `companyinfo_*`; 5 `geostat_*`; 4 `ip_*`; administrative bodies: 4 `tax_*`
  (`tax_dispute_*`, `tax_guidance_*`), 3 `rs_*` (`rs_dispute_*` x2 + `rs_status_lists`), 2
  `competition_*`, 2 `ombudsman_*`, 2 `procurement_dispute_*`, 1 `bar_ethics_search`; regulators: 2
  `comcom_*`, 3 `nbg_*`, 2 `gnerc_*`, 2 `hcoj_*`, 1 `csb_library_search`; 8 `pdp_*`; 4 `sao_*`;
  3 `asset_declaration_*`; 6 `political_finance_*`; 1 `fara_search`; 1 `person_find`
- 3 prompts: `legal_memo`, `case_analysis` (IRAC), `law_change_review` — they share `_RULES`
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
  bypass them:** enreg `show_legal_person` / `show_app` / extracts (`enteredCaptcha`); naprweb and naprlmr
  `/api/app/{id}`; the NBE debtors registry and execution-proceedings search (my.gov.ge services 38/41,
  reCAPTCHA v3); rs.ge `TaxPayersRegistry` (taxpayer / VAT-payer / lien check, reCAPTCHA); reportal.ge
  financial statements (login); my.gov.ge personal services (login); eservices.rs.ge (login); FARA
  `GetFaraByID` / `GeteFilesByRegistrantID` / `GetOrgNameByUserID` (401); cesko.ge, labour.gov.ge,
  moh.gov.ge (Cloudflare managed challenge); companyinfo individual-entrepreneur pages and `/uploads/`
  (robots); Sakpatenti is allowed only for single lookups (robots policy above); declaration.acb robots
  `Crawl-delay: 480` → 5 s pacing, never bulk
- **Exclusive end dates:** enreg `s_app_to_date`, mmr `s_app_to_date`, naprweb `dateto`, naprlmr `flTdate` are all
  EXCLUSIVE — the wrappers send end+1 day and report the inclusive period
- enreg `find_legal_persons` / `find_participations2`: names < 4 characters and e-mails without "@" are
  silently ignored; pages >= 15 of a large result wrap to page 1 (wrapper errors); `s_app_regnumber` is
  case-sensitive (wrapper uppercases); enreg application rows show only the applicant, not the subject
  company (that is on the CAPTCHA page)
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
- procurement list titles of individual entrepreneurs include personal numbers

### Administrative bodies and regulators gotchas

- InfoHub semantics (types, `receiptDate*` vs `fromDate/toDate`, repeated `types=`, 204 for a missing id,
  leading-space numbers) are in the Administrative bodies section. `fromDate/toDate` do NOT filter the decision date
- Procurement dispute engine ignores free-text org names — resolve via `find_organization`
- comcom.ge: filters are base64(JSON) in the URL path (`/ge/legal-acts/{section}/{b64}/{offset}`), 3–4 s per
  request; total = last pager offset + rows on the last page
- nbg.gov.ge: gateway `/gw/api/pg/...` needs `Accept-Language: ka`; AML sanction details only by slug (numeric
  id → 204); the supervisory-measures list is HTML inside six CMS pages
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
