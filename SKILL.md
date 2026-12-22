---
name: ordo-georgian-legal-apis
description: >
  Reference for the wrappers behind Ordo, a Georgian legal-research MCP server: matsne.gov.ge
  legislation, common/Supreme/Constitutional courts, ECHR (HUDOC + HUDOC-EXEC), Parliament bills,
  Supreme Court analytics, administrative bodies and regulators, State Audit Office / Personal Data
  Protection Service, anti-corruption registers, Sakpatenti, public registries, court registers,
  deadlines, state fees, PDFs and cross-source person search. Reverse-engineered undocumented
  endpoints, rate limits, formats and what is deliberately not wrapped.
---

# Ordo — Georgian public-data API Reference (legal, registries, procurement, municipal)

## Overview

Every module is a stdlib-only wrapper (except `pdf_text.py`, which needs `pypdfium2`) over sites that have no
official API. `mcp_server.py` exposes them as **326 tools, 5 prompts and 6 resources**. Run it with
`uv run mcp_server.py`. Everything below was reverse-engineered; endpoints can change, so every wrapper
returns `{"error": ...}` (never a silent empty result) when a page does not parse. **An `error` is never "no
results".** Offline tests: `uv run --no-project --with pytest --with "mcp>=1.0.0,<2.0.0" --with pypdfium2 python -m pytest -q tests`.

| Module | Sources |
|---|---|
| `matsne_api.py` | matsne.gov.ge legislation |
| `court_api.py` | ecd.court.ge (common courts), supremecourt.ge (cassation, Grand Chamber, schedule) |
| `court_registers_api.py` | ecd public notices, ecourt.ge insolvency, Tbilisi City Court hearings |
| `higher_courts_api.py` | constcourt.ge, HUDOC (ECHR), HUDOC-EXEC |
| `parliament_api.py` | info.parliament.ge bills |
| `research.py` | citation verification, article practice research |
| `supreme_practice_api.py` | Supreme Court analytics |
| `agencies_api.py` | InfoHub (MoF council, RS disputes, guidance), gcca.gov.ge, ombudsman.ge, procurement disputes, gba.ge ethics |
| `regulators_api.py` | ComCom, National Bank, GNERC, High Council of Justice, Civil Service Bureau |
| `sao_api.py` | State Audit Office, Personal Data Protection Service (+ archive, journal) |
| `anticorruption_api.py` | asset declarations, political finance, FARA |
| `ip_api.py` | Sakpatenti trademarks, patents, designs |
| `registries_api.py` | NAPR registries, lawyers, notaries, procurement lists, companyinfo.ge, Geostat, NBE, SARAS, GIAC, rs.ge lists |
| `person_search.py` | `person_find` fan-out |
| `deadlines.py`, `state_fee.py` | procedural deadlines, court state fees (read live from matsne) |
| `pdf_text.py` | PDF text + search with legacy Georgian font repair |

`authority_level` (attached to every court / body result): 7 ECHR, 6 Constitutional Court, 5 Supreme Court Grand
Chamber (binding), 4 Supreme cassation (also its Disciplinary Chamber rows and analytical guidance — the latter
non-binding), 3 appeals, 2 first instance, 1 administrative bodies, regulators and public registers (reviewable
by courts).

---

# Legislation — matsne.gov.ge (`matsne_api.py`)

matsne.gov.ge is Georgia's official legislative database (საკანონმდებლო მაცნე), a Drupal site with no
official API; its JavaScript exposes **12+ internal JSON endpoints** that are more reliable than HTML scraping.

```python
from matsne_api import MatsneAPI
api = MatsneAPI()
api.suggest_search("პერსონალური")                 # {results, count, truncated, query_used}
api.search(query="შრომის", limit=10, query_target="title", status="active")
api.get_article("361", law="სამოქალაქო კოდექსი", part=2, as_of_date="2015-03-01")
api.published_on("18/11/2026")                    # "what is new" feed (publication date)
```

## Endpoint catalog (no auth)

| # | Endpoint | Method | Response | Description |
|---|----------|--------|----------|-------------|
| 1 | `/document/suggest` | POST | `[{id, state, title}]` | Autocomplete over TITLES, cap 50 rows; `<` and `'` stripped (firewall) |
| 2 | `/ka/document/search?...&is-ajax=1` | GET | `{documents_list, pagination}` | Search results (parsed into `{id, title, date, doc_type, organ, number, status}`) |
| 3 | `/ka/document/tree/{id}/{publication}` | GET | `{Title, Anchor, DocumentPart}` | Structure tree. **Second segment = PUBLICATION number** |
| 4 | `/ka/document/backReferences/{id}?part_id=X` | GET | `[{ref}]` or `[]` | Citing documents |
| 5 | `/ka/document/comment/{id}/read?part_id=X` | GET | `[{comment}]` or `[]` | Visitor comments |
| 6 | `/ka/document/linked/{id}/{anchor}` | GET | `{html}` | Inline fragment (`anchor=document` = whole current text) |
| 7 | `/annotation/api/search?uri=...` | GET | `{total, rows}` | Annotations |
| — | `/ka/document/view/{id}?publication=N` | GET | HTML | Consolidated version N (0 = original); intermittently bot-blocked |

Authenticated endpoints (comments create/update/remove/rate, highlights, favorites) and the voice server
(`speech.matsne.gov.ge`, `XZCookie` + `document.ZXKey` anti-bot) are not wrapped.

Headers: browser `User-Agent`, `Accept: application/json` + `X-Requested-With: XMLHttpRequest` for JSON endpoints,
`Accept-Language: ka,en;q=0.9`. The wrapper waits 0.3 s between requests.

## Search (`GET /ka/document/search?is-ajax=1`)

- `query` (max 128 chars; `<` `'` removed) with **`query_target`**: `title` (default, titles only), `text`
  (inside the documents), `all` (extended search — thousands of hits).
- `page` (the wrapper is 0-based; the site is 1-based), `limit` any 1..200 (>200 clamped), `sort` one of
  `signingDate_desc|asc`, `publishDate_desc|asc`, `typeName_desc|asc`, `issuerName_desc|asc`.
- Filters: `issuer`, `group` (document type; the wrapper maps `doc_type='კანონი'` to the id), `type` (`main` =
  consolidated only | `all` — NOT the document type), `number`, `registration_code`, `label` (one of 18 subject
  classifiers), `status` (`active` | `expired` | `toBeActivated`). `additional_status` (normative/informative)
  is not wrapped.
- **Dates:** the wrapper accepts `DD/MM/YYYY`, `DD-MM-YYYY`, `DD.MM.YYYY`, `YYYY-MM-DD` and normalises to
  `DD-MM-YYYY`. The site honours ONLY `DD-MM-YYYY` (the datepicker is `dd-mm-yy`) and silently ignores anything
  else (unfiltered results) — invalid dates are errors. Signing date: `signing_date_fr[date]` / `signing_date_to[date]`;
  publication date: `publishing_date_fr[date]` / `publishing_date_to[date]` (use these for "what is new").
- `lang='en'` searches the English translations.
- Panel colour = status (`panel-success` active, `panel-danger` expired, `panel-info` toBeActivated). The result
  carries `applied_filters` (check it), `has_more`, `total_pages`; the exact total ("სულ მოიძებნა: N") exists
  only in the non-ajax page (`with_total=True` spends one extra request).

```html
<div class="panel panel-success document-search-result-item">
  <div class="panel-heading"><p><a href="/ka/document/view/{id}">Title</a></p></div>
  <div class="panel-body"><ul class="list-inline">
    <li><small>დოკუმენტის ტიპი</small></li><li><small>ორგანო</small></li><li><small>DD/MM/YYYY</small></li>
  </ul></div>
</div>
```

## Document, versions, articles, status

View pages carry everything needed for "which text applied when":

| Data | Where on `/ka/document/view/{id}` | Parsed by |
|---|---|---|
| Consolidated versions | sidebar `<a href="...?publication=N" class="list-group-item">DD/MM/YYYY</a>`; current has `class="active list-group-item"` | `_parse_versions()`, `_active_version()` |
| Amending acts | `#changesModal` rows (index, adoption/publication dates, number, title) | `_parse_amendments()` |
| Expiry | metadata row `ძალის დაკარგვის თარიღი` (absent while in force) | `parse_document_meta()` → `status`, `expiry_date` |
| Articles | `<a name="part_N">მუხლი 361. …</a>`; superscripts `მუხლი 1507<sup>1</sup>` | `_split_articles()` |

- **Version date = adoption date of the amending act**, not entry into force (`version_for_date()` returns the
  amending act + a caveat so transitional provisions can be checked).
- **Article keys:** `"361"`, `"1507^1"` (input also `1507¹`); a superscript is any digit-only `<sup>` /
  `vertical-align:super` span. `list_articles()` returns every key (+ label, heading, size) parsed by the same
  splitter as `get_article()`, so every listed key can be fetched; `keys_with_other_matches` names articles that
  also have a bracketed not-yet-in-force block.
- **`get_article(article, law, doc_id, part, publication, as_of_date, lang)`**: `part` as `2`, `"2"`, `"2¹"` or
  `"2^1"` (exact: part 2 never contains 2¹; an article without numbered parts gives `part_error`); returns
  `text`, `amendment_notes`, a citeable `url`, `publication`/`version_date`, `other_matches_detail` + `warning`
  when a bracketed pending block with the same number exists (read it before relying on `text`), and a U+FFFD
  warning when matsne's own text is mangled.
- **`get_articles(articles, ...)`**: a list of keys or a range string `'361-365'` (inclusive, document order, superscripts
  in between included; items may be ranges, e.g. `['40', '67^1-70']`); max 30 per call; `missing` lists absent keys.
- **`get_document(doc_id, publication, as_of_date, include_tree, include_comments, include_back_references,
  include_amendments, max_chars, offset)`**: the text is paged (`max_chars` default 20000 in the MCP tool, 0 =
  everything; `text_offset`, `text_total_chars`, `text_truncated`, `next_offset`); no amendment list or footer inside the
  text; tree / comments / back-references are OFF by default and always current; failed sub-requests are listed
  in `errors`. `get_full_text(doc_id, publication)` returns the complete text.
- **`compare_versions(doc_id, from_publication, to_publication, article, max_articles)`**: COMPLETE `added` /
  `removed` / `modified` key lists, `modified_count`, unified diffs in `diffs` for the first `max_articles` (default
  30; 0 = all) with `diffs_shown` / `diffs_omitted` / `truncated`; pending bracketed amendments are not compared.
  A paid act (see "Paid access") is refused with `error_code: "paywalled"` instead of a false "nothing changed".
- **`changes(doc_id, law, from_date, to_date, from_publication, to_publication, article, max_articles, max_chars,
  max_amending_acts)`** (tool `matsne_law_changes`): "the act was amended - what changed?" in one call. Versions
  are picked by index or by date (the text ON `from_date` vs the text ON `to_date`; default = previous version →
  current). Always returns `from`, `to`, `amending_acts` (in between), `summary`, `caveat` and a `mode`:
  `article_diff` (complete `added` / `removed` / `modified` + per article `change`, `diff`, `text` = consolidated
  wording in the "to" version, `amended_by` = new amendment footnotes, `url`), `amending_acts_only` (paid act not
  served: the newest `max_amending_acts` amending acts' own TEXT + `access_warning`), `text_diff` (no articles),
  `no_change`, `no_versions`.
- **`check_status(doc_id)`**: `in_force` true/false/null; `status` `active` | `active_until` (a FUTURE expiry date)
  | `expired` | `unknown` (page unavailable: bot-block, PRO-restricted or non-existent id); `checked_on` = Georgia date
  (UTC+4); `back_references_count` = distinct citing documents (`back_references_basis`).
- **English:** `lang="en"` reads `/en/document/view/{id}` (no `part_N` anchors — articles split on `Article N –`
  headings), returns `pdf_url` = `/en/document/download/{id}/{pub}/en/pdf` plus a `translation_caveat` (unofficial;
  Georgian is authentic). Untranslated documents serve Georgian text on the English URL → error "No English
  translation". `lang` is validated (`ka` | `en`).
- **Core codes** resolve offline via `MatsneAPI.CORE_LAWS` (civil 31702, civil procedure 29962, criminal 16426,
  criminal procedure 90034, general administrative 16270, administrative procedure 16492, administrative offences 28216,
  tax 1043717, labour 1155567, constitution 30346). `resolve_law` also accepts English abbreviations: CrPC, CPC
  (= CIVIL procedure), APC, GAC; other names go through `suggest()`.
- **Publication feed:** `published_on(date_from, date_to)` pages through ALL results (max 2000; `complete=false` +
  note if capped); `has_today()` / `today_documents()` use the publication filter and the Georgia date.

## Paid access (optional signed-in session)

- **What is paid** (matsne help page `/ka/node/206`, verified 2026-12-01): laws and codes are consolidated for
  everybody. For SUBORDINATE normative acts (ministerial orders, government resolutions …) a signed-out visitor
  gets the ORIGINAL text for EVERY `?publication=N` (HTTP 200, no error), with the notice "თქვენ უყურებთ დოკუმენტის
  პირველად სახეს … კონსოლიდირებული ვარიანტის ნახვა ფასიანია" in the `<!-- document alerts -->` block; the version
  sidebar marks publication 0 as active and `linked/{id}/document` also returns the original text. Example: MoF
  Order №996 (1167887) has 402 amending acts and anonymously still shows its 2011 text. The version list, the
  amending-act list and every amending act's own text stay free. Prices: 39 GEL/month per user, 4 GEL per act.
- **Detection:** `_paywall(html)` (the notice) or a requested publication > 0 answered with active publication 0.
  Every text-bearing result carries `authenticated`; a paywalled one adds `paywalled: true`, `text_version:
  "original"`, `access_warning`, `matsne_notice` (+ `login_error` when a configured login failed).
- **Saved session (recommended):** the user runs `python matsne_api.py --login` (or `uv --directory <repo> run
  python matsne_api.py --login`; `login_command()` builds it from the module path) ONCE in their own terminal:
  username via `input()`, password via `getpass` (never echoed, stored or printed), one `_login()`. On success ONLY
  the session cookies (`SESS…` / `SSESS…`) + `saved_at` + `cookie_expires` go to `session_file_path()` =
  `$ORDO_STATE_DIR/matsne_session.json`, else `%APPDATA%\ordo-mcp\` (Windows) / `$XDG_CONFIG_HOME` or
  `~/.config/ordo-mcp/` - outside the repo, POSIX mode 0600 in a 0700 dir, atomic replace. The file is a
  CREDENTIAL while the session lives. `--logout` GETs `/ka/user/logout` with it (ends the session on matsne, best
  effort) and deletes the file. The server (`_activate_saved_session`) loads it lazily at the moment it would log
  in (first paywalled / denied view page, or `account_status(check=True)`), checks it ONCE with `GET /ka/user`
  (signed in = body `logged-in` and no login form) → `state ok`, `session_source: "saved_file"`. Signed out →
  `error_code: saved_session_expired` + the exact re-login command, cookies dropped, that file version (mtime)
  never tried again; a NEW file (the user re-ran `--login`) is picked up without a restart. A session that ends
  while in use is reported the same way, once. Then the environment login below is the fallback.
- **Sign-in window (no terminal):** `python matsne_api.py --login-gui` (`_gui_login`, tkinter, stdlib) - the same
  one sign-in as `--login` (`_login_attempt_text` wraps `_cli_login`; text from the RESULT line, scrubbed) in a small
  window: password field masked and cleared after each attempt, Sign in disabled while running (one POST per click),
  exit code 3 = no display / no tkinter. MCP tool `matsne_login_window` → `open_login_window()`: starts it as a
  SEPARATE process (stdin/stdout/stderr = DEVNULL, never the MCP stdio pipes; `CREATE_NO_WINDOW` on Windows), one
  window at a time, returns at once (`opened`; exit within 4 s → `opened: false` + `terminal_command` /
  `alternative`). The agent then calls `account_status(check=True)`. Paywalled results / `how_to_enable` name it first.
  The window closes itself 10 s after a successful sign-in. **Remember password** (Windows only): after a SUCCESSFUL
  sign-in, username + password go to the Windows Credential Manager (`_WinCredentialStore`, advapi32 via ctypes,
  generic credential `ordo-mcp/matsne.gov.ge`, persist LOCAL_MACHINE = this user on this computer); unticked =
  deleted; never stored on a failure. `_credentials()` order: constructor arguments > `MATSNE_*` env > remembered,
  so the server re-logs in by itself after the saved session ends (`session_source` / `credential_source` =
  `windows_credential_manager`). `--logout` forgets them too. `ORDO_CREDENTIAL_STORE=off` disables the store (tests).
- **Credentials (alternative):** the environment variables `MATSNE_USERNAME` / `MATSNE_PASSWORD` (the user's OWN
  account, set in the MCP client's `env` block), read at login time; never stored on disk, logged or returned.
  With neither a saved session nor these variables nothing changes (anonymous, no `/ka/user` request).
- **Login diagnostics:** `_login_post` follows redirects BY HAND (opener that never follows; at most 5 hops, GET
  only, https + matsne host only) so the cookies of every answer, the 302 included, are in the jar before the next
  request. `_store_cookies` removes deleted cookies (`=deleted`, empty value, `Max-Age=0`, past `Expires`) instead of
  keeping "deleted" as a value. Each hop goes to `_login_trace` (method, status, masked path - digits → `N`, query
  values dropped - and cookie NAMES); `_login_diagnose` adds cookies held before the POST, session cookie
  received / held, final status / title (a profile page title is withheld) / body state / login form / site
  message (scrubbed) / Access Denied / CAPTCHA marker. Live 2026-12-01: a successful login answers 302 → `/ka` (home
  page) and that page has NO `<body>` state class - so a login whose final page state is unknown, with a session
  cookie and no form, is confirmed by ONE `GET /ka/user` (`_user_page_signed_in`: no login form, not signed-out,
  not Access Denied; recorded as `confirm_probe`). The saved-session check uses the same rule. `--login` prints all of it on failure; the error text of
  `login_unconfirmed` carries a one-line summary.
- **Login:** the Drupal form `POST /ka/user` (`name`, `pass`, `form_build_id`, `form_id=user_login`, `op`), lazily on
  the first paywalled / denied view page (`_auth_refetch` inside `get_document_html`) or via
  `account_status(check=True)`. Signed-in vs signed-out is read from the `<body>` class (`logged-in` /
  `not-logged-in`). ONE submission per attempt, redirects followed by hand on the same host only. `bad_credentials`,
  `captcha_required`, `account_blocked`, `login_unconfirmed`, `layout_changed`, `misconfigured` are FATAL for the
  process (never resubmitted → no lock-out; Drupal blocks an account after 5 failures); `network_error` /
  `blocked_by_firewall` are retried after 5 min, twice at most. An expired session (signed-out page while state
  `ok`) triggers one re-login, never sooner than 5 min after the last one. A CAPTCHA is reported, not solved.
- **`account_status(check=False)`** (tool `matsne_account_status`): `configured`, `authenticated`, `state`
  (`anonymous` | `ok` | `failed` | `expired`), `session_source`, `error_code`, `error`, `logged_in_at`,
  `saved_session` {file, present, state}, `login_command`, `how_to_enable` (tells the agent to OFFER the paid mode
  with the exact command; the password is typed only in the terminal, never in chat). A paywalled anonymous
  result's `access_warning` says the same.
- **Live check:** the user signs in with `--login` (or sets the two variables in their own terminal) and runs
  `python matsne_api.py --auth-check [doc_id]` - it prints states and counts only.
- **Signed-in pages** (confirmed 2026-12-01 in the account owner's browser session): `<body class="… logged-in …">`;
  `/ka/user` without the login form; the current page of a paid act = its latest publication with the notice block
  "კონსოლიდირებული ვერსია (საბოლოო)"; `?publication=N` serves exactly N (older ones with "ყურადღება! ვერსია … არ
  წარმოადგენს დოკუმენტის ბოლო რედაქციას"); `linked/{id}/document` returns the consolidated text. Not captured: the
  page for a wrong password and the notice for an account without a right to the act (synthetic fixtures).

## Unofficial article reconstruction (no subscription)

`MatsneAPI.reconstruct_article(article, doc_id=0, law="", part=None, max_fetch=20, max_chars=6000)` (tool
`matsne_reconstruct_article`; parser and applier in `matsne_reconstruct.py`, stdlib, no HTTP).

- **Not paywalled** (laws, codes, a signed-in subscriber): `mode: "consolidated"`, matsne's real article - no
  amending act is fetched.
- **Paywalled:** `amendment_index(doc_id, max_fetch)` reads the amending acts listed on the current page, oldest
  first, at most `max_fetch` per call (cap 60), sequentially at the normal rate limit; their plain text is kept in
  memory and in `state_dir()/amendment_index/<doc_id>.json.gz` (outside the repo; parsed on load, so a parser change
  never refetches). Until `complete` the result carries `acts_indexed` / `acts_total`, `next_step` and no text.
  Doc 4578118 (31 acts): 2 calls, ~13 s, anonymous.
- **Result:** `original_text`, `instructions` (every instruction touching the article, chronological: amending act
  number / date / publication / url, `op` replace | add | delete | replace_words | delete_words | add_words |
  replace_attached | unparsed, `unit`, `target`, verbatim `instruction`, `new_text`, `status` applied /
  not_applied + `reason` / unparsed, `note`), `reconstructed_text` (+ `reconstructed_part_text`), `confidence`
  (`high` = every relevant instruction applied and no instruction in the act's history left unattributed; `partial`;
  `none`), `text_complete`, `entry_into_force` / `other_provisions` of the touching acts (quoted, not evaluated;
  `future_dates_in_entry_into_force` lists dates after today), `unattributed_instructions` / `unattributed_sample`,
  `warning` (UNOFFICIAL; the official consolidated version prevails), `notes`.
- **Instruction patterns** (catalogued from the 31 amending acts of Resolution №257 / doc 4578118, 34 of the 402 of
  Order №996 / doc 1167887 and 70 amending laws of four codes): `N. <target> ჩამოყალიბდეს შემდეგი რედაქციით:` + a
  quoted block „…“. or „…“; (quotes nest; `,,` opens too; `”` closes too); `… დაემატოს შემდეგი შინაარსის <unit>:`,
  optionally `<sibling>-ის შემდეგ|შემდგომ`; `… ამოღებულ იქნეს`; `… ჩამოყალიბდეს / დაემატოს თანდართული რედაქციით`
  (attachment, not inline -> not_applied); targets `პირველი | მე-N | N-ე | N¹ მუხლი / პუნქტი / ნაწილი`, sub-points
  „ა“, „ა.ბ“, „ჰ⁴“, ranges „ბ - დ“, „კ“ − „მ“; units `სათაური`, `შენიშვნა`, `თავი` / `კარი` (an added chapter is
  split into its articles), `დანართი`, `მაგალითი`, `ცხრილი`. Context lines (`2. 36-ე მუხლის:`, `ა) მე-2 პუნქტის:`,
  or the intro `… შეტანილ იქნეს ცვლილება და დადგენილების 50-ე მუხლის მე-2 პუნქტის:`) apply to the items below. The
  intro line is cut after the act citation; another act's citation (last `№N` differs, or a quoted
  „… ცვლილების შეტანის …“ title) makes its instructions `other_act` (never applied). Acts that are not amending
  instruments (e.g. a Constitutional Court judgment in the list) are one `unparsed` entry, relevant when they
  mention the article.
- **Measured accuracy** (2026-12-01, laws, no account: Tax Code 1043717 from publication 228, Civil Code 31702 from
  120, Labour Code 1155567 from 14, General Administrative Code 16270 from 30; every article whose text changed
  since, rebuilt from the old article + the amending laws and compared with matsne's current consolidated article
  after normalising footnotes, quotes, dashes, spaces and repeal markers; 9 articles excluded because matsne's text
  holds a bracketed not-yet-in-force block): 52 of 54 `high` results matched matsne's consolidated text exactly (the 2 misses: typos matsne fixed silently, in no amending act); 100 of 122 `partial` and 0 of 6 `none` matched. Overall 152 of 182 exact.
  By code: Tax Code 29 high / 29 exact (+2 partial); GAC 23 of 25 high exact; Civil Code and Labour Code are all
  `partial` because one instruction in their history is unattributable (Civil Code: a chapter named in words,
  "მესამე წიგნის … მეთერთმეტე თავი"; Labour Code: the 2020 overhaul re-structuring კარი / თავი with renumbering).
  Failure patterns: renumbering (an "added" article that already exists, 26 instructions), tables (`ცხრილის …
  გრაფა`), Constitutional Court judgments, editorial corrections matsne makes without an amending act, moved
  entry-into-force dates.
- **Checked against the PAID consolidated text** (2026-12-01, the account owner's own saved session; every article
  of both acts, reconstructed anonymously from the original text + all amending acts; "cosmetic" = equal once
  spaces and punctuation are ignored):
  - Resolution №257 (doc 4578118, 31 acts, 75 articles): 74 `high` - 64 identical, 10 cosmetic (matsne writes
    "მ ³", turns a closing '.' into ';'); 1 `partial`, correctly: two acts both add a part numbered "1¹" to art. 32.
  - MoF Order №996 (doc 1167887, 402 acts, 231 articles): 205 `high` - 132 identical, 64 cosmetic, 1 not yet in
    force (matsne shows both wordings), 8 that differ only where matsne itself fixed a typo or the source has junk
    (art. 11¹, 18, 30¹ heading "მუხლის", 33³ layout, 75¹³, 79¹ "ა _ არაყი", 86¹) - no `high` article differs in
    wording; 26 `partial` (5 of them match anyway), flagged with the instructions that could not be applied.
  - Patterns this comparison added: a later act rewriting an earlier AMENDING act's item before it took effect
    (№16/2021 over №331/2020 -> `as_amended_by`); ordinals in words ("მეორე პუნქტი"); "მუხლი 75⁷ ამოღებულ იქნეს";
    a verb given once for a list ("1. 33-ე მუხლის შემდეგ დაემატოს:" / "ბ) … 33¹ და 33² მუხლები:"); "80². …" without
    "მუხლი" for an announced article; list labels "2 ."; new text without its opening „ or opened by an ASCII ";
    inner quotation marks never closed (a block ends at the next numbered instruction / the act's next article);
    "შედეგი რედაქციით" typo; examples (მაგალითი N) and part / sub-point notes as their own units; a replaced
    part keeps its examples but loses its notes; a new last part goes before the closing block of examples; forms
    (დანართი) printed inside an article are skipped; the order's own articles 1-4 vs the approved instruction's
    1-N (the plain-text splitter takes the instruction).
  - Still `partial` on №996 (the result says why): examples' "შეფასება" sub-units, notes of notes, parts named in
    an order the source does not follow, annex texts given only as attachments.

## Tree, back references, comments, linked

- **Tree:** `get_tree(doc_id, publication=None)` = the CURRENT publication (0 = original, not for every document).
  The anchors match the live page for the current publication (Tax Code art. 1 = `part_503`) except that repealed
  articles share one anchor and some headings have no anchor/class (Labour Code). `DocumentPart` can be an object or
  an array. The old default publication 0 gave stale anchors and failed for 16426 / 30346 / 28216.
- **`linked/{id}/{anchor}`** mostly agrees with the page anchors but can return `""`, `{"html": false}`, an empty body,
  the WHOLE document (default `anchor=document`, 700,000+ chars) or a neighbouring article; the result's `warning` says
  when. Use `get_article` for citations. `get_text_via_linked()` is the bot-proof text fallback.
- **Back references** `part_id`: `0` (default) = distinct documents citing the act or any part (61 for the Civil Code);
  `DOCUMENT` = citing the act as a whole (53); `N` / `part_N` = citing that part. Returns `[{id, title, group,
  groupOriginal, isExplanation, links}]`; `[]` = nobody cites it (or the id is unknown — indistinguishable).
- **Comments** `part_id`: `DOCUMENT` (default), `N` / `part_N`, or `0` / `index` = the list of parts that have comments.
  Comments are unmoderated opinions (`authoritative=false`); `rating` is the voters' user-id list and `mail` /
  `uid` / `login` are private — dropped.
- **Access Denied:** matsne answers bot detection AND unknown/restricted ids, parts and publications with the same
  840-byte HTML page with HTTP 200. Every JSON method reports `{"error": ..., "blocked": True}` (lists:
  `[{"error"...}]`), never `[]` / "Invalid JSON". Bot block vs missing vs PRO cannot be told apart.

## Anti-bot summary

- `/ka/document/view/{id}` is INTERMITTENTLY blocked (`get_document()` falls back to the linked endpoint — no
  historical versions then, `?publication=N` exists only on the view page); `/ka/document/recent` is consistently
  blocked; direct `/ka/search?text=` URLs are blocked. The JSON endpoints (suggest, search with `is-ajax=1`, tree,
  backReferences, comment read, linked, annotation search) work reliably. No explicit rate limit was observed.
- A few documents (e.g. 6382847, 6427001) answer the generic Access Denied page on every endpoint — only their
  metadata / suggest rows exist; a signed-in subscriber gets the same page (checked 2026-12-01). This is unrelated
  to the paid consolidated versions above, which answer HTTP 200.
- Pre-2010 publications: unquoted attributes, numeric entities, U+FFFD indent junk, no anchors (parsed; a U+FFFD
  inside text = source corruption). Word conditional comments are stripped.
- Pitfalls: `DocumentPart` object-or-array; titles can contain `<b>` (keyword highlight) — strip HTML; the homepage
  "ცვლილებების მაცნე" sidebar shows OLD content.

## Drupal.settings API map (`Drupal.settings.document_view.api`)

`document` `/ka/document/view/`; `backReferences` `/ka/document/backReferences/{id}?part_id=%`; `tree`
`/ka/document/tree/{id}/{part}`; `comments.read|create|update|remove|rate` under `/ka/document/comment/`;
`highlights.*` under `/ka/document/highlight/` and `/ka/annotation/api/`; `voiceServer`
`https://speech.matsne.gov.ge:443/voice/big`.

## MCP tools (19)

`matsne_suggest`, `matsne_search`, `matsne_get_document`, `matsne_get_article`, `matsne_list_articles`,
`matsne_get_articles`, `matsne_list_versions`, `matsne_compare_versions`, `matsne_law_changes`,
`matsne_reconstruct_article`, `matsne_account_status`, `matsne_check_status`, `matsne_get_tree`,
`matsne_get_back_references`, `matsne_get_comments`, `matsne_get_linked`, `matsne_search_by_keyword`,
`matsne_has_today`, `matsne_today_documents`, `matsne_published`. Resources: `matsne://document/{doc_id}`
(first 20,000 chars, no tree/comments/back-references), `matsne://today`.

---

# Common courts and Supreme Court (`court_api.py`)

`_BaseAPI` is the shared core (rate limit 0.3 s, cookies, retry, UTF-8 JSON/HTML). Optional members:
`NO_RETRY_STATUSES`, `last_status`, `last_headers`. Date helpers accept `YYYY-MM-DD`, `DD/MM/YYYY`, `DD.MM.YYYY` and convert
per site. SSRF guard: caller-supplied URLs go through `_check_public_url` + `_safe_opener`, which resolves the host once,
refuses non-public addresses, connects to the checked IP (TLS still verifies the hostname; env proxies bypassed) and
refuses redirects into non-public hosts.

## EcdCourtAPI — ecd.court.ge

ASP.NET, **POST + JSON** (`Content-Type: application/json; charset=utf-8`). **Holds only decisions dated 2018-01 …
2020-04** (~44k); nothing newer is published anywhere (publication stopped 1 May 2020).

| Method | Endpoint | Returns |
|--------|----------|---------|
| `get_instances()` / `get_courts(instance_id)` / `get_case_categories(...)` / `get_litigation_types(...)` / `get_decision_types(...)` | `/Classifiers/*` | classifier lists (litigation types cut at 10,000 rows, ×3 duplicated per instance; `dedupe`) |
| `search_decisions(...)` | `/Decision/DecisionDocuments` | `{total, items, has_more}` |
| `search_article(article, law, mode, ...)` | same | decisions citing one article (`auto` / `phrase` / `cooccur` / `classifier`; `total` is a lower bound unless `total_exact`) |
| `get_decision(decision_document_id, instance_id)` | `/Decision/DecisionDocumentText` | `{text, pdf_url}` (unknown id → HTTP 500 → `not_found`) |
| `verify_act(barcode, case_no)` | `/FinalDocument/FinalDecisionDocument` | `verified` true/false (`data: null` = not found); BOTH arguments required |

- `Texts`: one word = substring; several words = exact phrase of whole adjacent words; list items = AND; no wildcards/OR;
  a hyphen splits words; `take` > 50 → HTTP 500; `word*` expands to case forms (`expand_forms`, merged by `search_any`).
- **skip+take must stay <= 10,000** (Elasticsearch window; the server silently answers 0 — the wrapper refuses).
  Case numbers are 18 digits, exact match. Dates `YYYY-MM-DD`; results come back as C# `/Date(ms)/`.
- The litigation-type classifier has article codes for criminal ("177 2 ა", "189 (1) 4" = 189¹ part 4) and
  administrative-offence cases, but the data uses them almost only for first-instance criminal decisions — counts are
  lower bounds; civil has ~90 dispute categories only.

## SupremeCourtAPI — supremecourt.ge

Laravel, **GET + HTML** (Georgian parameters URL-encoded).

| Method | Endpoint | Returns |
|--------|----------|---------|
| `search_cases(...)` | `/ka/getCases` | `{total, total_pages, has_more, cases}` — 30 per page, unstable ordering (duplicates removed) |
| `get_case(case_id, palata)` | `/ka/fullcase/{id}/{palata}` | full text |
| categories | POST `/ka/caseGetCategory` (form `_token`, `sKind`, `sCategory`, `palata`, `val` 1\|2; the token is inline JS on `/ka/cases`) | category / kind codes (palata 0/1 only) |
| schedule | `/ka/schedule` | upcoming oral hearings (cards per chamber tab) |
| `grand_chamber(category)` | `/decisions-grand-chamber/{slug}` | PDFs: title, year, date, case_number |

`search_cases` params: `palata` (0 administrative, 1 civil, 2 criminal), `page`, `texts` (up to 6, ANDed), `case_number`,
`date_from`/`date_to` (any common format, sent as `YYYY/MM/DD`), `judge` (>= 3 chars), `result`, `appeal_type`, `category`,
`kind`. Grand Chamber categories: `civil`, `criminal`, `admin`, `norms` (the single compiled PDF of binding norm
interpretations). The static archive ends 2017 (civil), 2014 (criminal), 2009 (admin); Grand Chamber rulings are NOT in `/ka/cases`.

**Rate limit and bans.** `/ka/*` allows **10 requests per minute** (`x-ratelimit-limit: 10`, then 429 + `retry-after`) and
answers bots with `403 "Blocked for bot activity"` (this IP was banned for hours on `/ka/cases`, `/ka/getCases`,
`/ka/fullcase` while `/ka/schedule`, Grand Chamber pages and PDFs still answered). `SupremeCourtAPI` paces `/ka/*` at 7 s
with class-level state (shared by every instance), honours Retry-After (waits once if <= 20 s), holds `/ka/*` for 60 s when
remaining = 0 and for 15 min after a bot ban, never retries 4xx/5xx, caches 1 h, and returns `error_code` in
`rate_limited`, `blocked_for_bot_activity`, `not_found`, `http_error`, `network_error`, `empty_response`, `layout_changed`,
`bad_input`. `empty_response` / `layout_changed` are NOT "no results". Do not work around a block; call sequentially.

MCP tools: `court_search_decisions`, `court_search_article`, `court_get_decision`, `court_classifiers`, `court_verify_act`,
`supreme_search`, `supreme_get_case`, `supreme_classifiers`, `supreme_case_categories`, `supreme_grand_chamber`,
`supreme_hearing_schedule`. Resources: `court://decision/{decision_document_id}/{instance_id}`, `supreme://case/{case_id}/{palata}`.

---

# Court registers (`court_registers_api.py`)

Party-searchable by NAME TEXT only — every item is `match: "name_only"` with a bilingual `warning` (no personal number
is exposed; a notice / hearing / filing is not a judgment). Input dates `YYYY-MM-DD` / `DD/MM/YYYY` / `DD.MM.YYYY`; output ISO. >= 1.0 s
between requests.

| Class | Endpoint | Notes |
|---|---|---|
| `PublicNotificationAPI` | POST `ecd.court.ge/PublicNotification/PublicNotificationData` (+ `PublicNotificationType`) | notices served by publication (CPC art. 78); only currently published ones (~4 months, NOT an archive); `take` clamped to 50; requires party (>= 3 chars), case no. or dates |
| `InsolvencyAPI` | GET `ecourt.ge/Insolvency/InsolvencyDocs?FromDate&ToDate&CaseNo&CouCode&JudgeId&Partator&PageNumber` | HTML, 20 rows/page, hidden `dataCount` = total (back to ~2017); 5 courts (Tbilisi, Kutaisi, Rustavi, Gori, Zestafoni) |
| `HearingScheduleAPI` | POST `tcc.court.ge/ka/Sessions/Search` (form, JSON) | Tbilisi City Court only; party/judge text >= 3 chars; `page` 0-based, no total count; other courts have no Sessions endpoint |

MCP tools: `court_notices_search`, `court_notice_types`, `insolvency_search`, `insolvency_courts`, `court_hearings_search`;
Supreme Court hearings: `supreme_hearing_schedule`.

---

# Higher Courts (`higher_courts_api.py`)

## ConstitutionalCourtAPI — constcourt.ge (authority 6)

Laravel + DataTables, GET + HTML; results render server-side only when a search is performed (a bare `/ka/judicial-acts` = "record not found").

| Method | Endpoint | Returns |
|--------|----------|---------|
| `search_acts(...)` | `/ka/judicial-acts` | `{items, count, total_pages, has_more}` (act_type, number, date ISO, collegium, judges, defendants, result) |
| `get_act(legal_id)` | `/ka/judicial-acts?legal={id}` | text from `id="printablePageContent"` + `source_file_url` (.doc/.docx), `citation` ("ციტირება"), `related_acts` |
| `filter_options()` | the form | `[{id, name}]` for judge / collegium / defendant / result / act_type |

Params: `fullsearch` (title/number/result), `intext` (+ `intextsearch=intextsearch`, added by the wrapper; `phrase=True` for exact),
`number`, `name`, `date_from`/`date_to` (**the site needs `YYYY-MM-DD`**; DD/MM/YYYY gave 404, the wrapper converts), `quantity`
(10/20/50/100), `sort`, `page`, and filters `judge[]`/`collegium[]`/`defendant[]`/`result[]`/`type[]` (numeric ids or unique names; an
ambiguous name is an error listing candidates). **The intext search is non-deterministic**: results are flagged `results_unstable`.

## EchrAPI — HUDOC (authority 7)

GET + JSON, default delay 0.5 s; bursts return empty/404 — call sequentially and retry once. Query parts built by the wrapper:
`contentsitename:ECHR` and exclusion of press releases (`doctype:PR`, `HFCOMOLD`, `HECOMOLD`). itemids look like `001-57574`.

| Method | Endpoint | Returns |
|--------|----------|---------|
| `search(...)` | `/app/query/results?query=...&select=...` | `{total, items}` |
| `get_case(itemid)` | `/app/conversion/docx/html/body?library=ECHR&id={itemid}` | `{itemid, text, url}` (an unknown id → error `not_found`) |
| `execution_status(appno, text, respondent, ...)` | `hudoc.exec.coe.int/app/query/results` (`contentsitename:EXEC`) | `cases` (status pending/closed, supervision standard/enhanced, type leading/repetitive, judgment date) + `documents` |

`search` params: `respondent` (`GEO`), `article` (`6`, `6-1`, `8`, `P1-1`), `appno`, `text` (a bare `("…")` term — `text:` is not a field), `language`
(`ENG`/`FRE` originals; `GEO` = Georgian translations/summaries, mostly by the Supreme Court's Human Rights Centre, unofficial; `''` any),
`doc_type` (judgment | decision | communicated | legal_summary → HEJUD/HEDEC/HECOM/CLIN; Georgian translations `HJUDGEO`/`HDECGEO`),
`importance` (1 key … 4), `key_cases_only`, `date_from`/`date_to` (`kpdate>="YYYY-MM-DDT00:00:00.0Z"`), `start`/`length` (<= 500), `sort`
(default `kpdate Descending`; keep a sort — a burst without one answered 404). `judgementdate` is `DD/MM/YYYY hh:mm:ss`. HUDOC-EXEC fields:
`execstate`, `execappno`, `execisclosed`, `execsupervision` (STAND/ENH), `exectype` (L/R), `execdocumenttypecollection` (CEC = case record),
`execjudgmentdate`. No Cloudflare challenge was seen (~20 requests, 2026-11-20); the wrapper sends browser-consistent headers and retries once
as plain `curl/<version>` — check the `Cf-Mitigated` header before blaming the endpoint.

MCP tools: `constitutional_search_acts`, `constitutional_get_act`, `constitutional_filters`, `echr_search`, `echr_get_case`, `echr_execution_status`.
Resources: `constitutional://act/{legal_id}`, `echr://case/{itemid}`.

---

# Parliament (`parliament_api.py`)

info.parliament.ge is an ExtJS app (reverse-engineered 2026-10-29); plain urllib works.

| Method | Endpoint | Returns |
|--------|----------|---------|
| `search_bills(query, bill_type_id, page, limit, ...)` | `GET /law/1/bill?searchItem=&billTypeId=&...` | `{total, total_at_least, has_more, bills}` |
| `get_bill(id)` | `GET /law/1/bill/{id}` + `/billReview` | bill + `stages` (+ votes, committees, files; `with_files=False` skips them) |
| (per stage) | `/law/1/billReview/{id}/billReviewContent`, `/billCommittee` | files → `/file/1/BillReviewContent/{file_id}`; committees |
| `get_package_bills(package_id)` | `GET /law/1/billPackage/{id}/bill` | bills of one package |
| `bill_types()` | `GET /law/lib/1/billType` | 51 types (1 law, 11 ORGANIC, 12 constitutional, 2 resolution) |

- **Filters:** `registered_from` / `registered_to` (`registrationDate1/2`: the site honours ONLY `DD-MM-YYYY`; other formats are silently ignored — the
  wrapper converts), `initiator` (substring), `registration_number` (exact), `pending_only` (client-side over the newest 600 matches — no stage
  filter exists; old never-decided bills count as pending), `exact_query`, `scan_related`.
- Advanced fields (`billName`, `packageName`, `billDescription`, `initiator`, dates) combine with `billTypeId` but are ignored together with
  `searchItem`; `search_bills()` takes name matches server-side, then scans "related" bills (query only in the package) in parallel only when needed
  (refused with filters). `name_match=False` = the hit came from a sibling bill of the same package.
- **Nominative queries are stemmed** (the last word: "კოდექსი" → "კოდექს"; `query_original` / `query_used`).
  Codes that are organic laws (Labour Code since 2013, Election Code) are amended by `bill_type_id=11`, not 1 — search both.
- `limit` 1..50 and `page >= 1` are validated (the site returns an empty body above 50; `limit <= 0` once hung 93 s). An unknown bill id answers `[null]` →
  error "Bill N not found". File `listed_size` = size before stamping (PDFs download ~10% larger). New bill fields: `review_procedure`, `bill_note`,
  `session_number`, `bureau_number`, `resolution`. Stages: initiated version → I/II/III hearing (+ resolution) → law; abstentions are not published.
- Older adopted-law / vote files are scans (no text layer; not OCR'd). Sort is by `billPackage.registrationDate` (sorting by `id` is string-ordered).

MCP tools: `parliament_search_bills`, `parliament_get_bill`, `parliament_package_bills`, `parliament_bill_types`.

---

# Research helpers (`research.py`)

- `verify_quote(text, quote)` → `{verdict, similarity, matched_text, differences, critical_differences, context}`. Matching ignores case, quote marks,
  dashes and spacing and works on whole words: exact match at word boundaries, else candidate windows seeded from the quote's rarest words + char/word
  alignment. **Verdicts:** `exact`; `close` (small wording differences, no critical token changed — cite `matched_text`); **`mismatch`** (matches a passage but a
  critical token differs IN EITHER DIRECTION: digit, number word, negation, modal/obligation word, time unit, month, article/part reference, list label,
  only/except/or — DO NOT USE the quote); `partial` (related passage — do not cite); `not_found`. Also `source_unavailable` (missing id, source down) and
  `invalid_quote` (< 10 chars).
- `LegalResearch.verify_citation(quote, source, **ids)`: `source` = `matsne` (law/doc_id, article, part, as_of_date), `ecd` (decision_document_id + instance_id),
  `supreme` (case_id, palata), `constitutional` (legal_id), `echr` (itemid), `pdf` (url). Ids are validated per source before any request.
  `verify_citations(quotes, source, ...)` = up to 20 quotes against ONE source with a single fetch (`summary`, `all_exact`).
- `LegalResearch.research_article(article, law, doc_id, as_of_date, max_results, verify_hits)`: article text + practice. Core codes search
  `"<law genitive> <N>-ე მუხლ"`; other laws `„<title>“ საქართველოს [ორგანული ]კანონის <N>-ე მუხლ` (type from matsne `doc_type`; `precision: "low"`). Constitutional
  Court + ecd hits are fetched and kept only if the article is cited next to the law name (`verified_mentions`, `unverified_dropped`); Constitutional
  `total_is_page_cap`, Supreme `total_approximate`, ecd lower bound (2018-01..2020-04). A failed source (HTTP 429 retried after 3 s and 8 s, outage, block)
  is listed in `missing_sources` with `partial: true`. ECHR is not searched; Grand Chamber PDFs are not searchable here. Takes 20–40 s.
- `article_phrase(key)`: 1 → `პირველი მუხლ`, 2–20 and multiples of 20 → `მე-N მუხლ`, others → `N-ე მუხლ`, superscripts → `151¹ მუხლ`.

MCP tools: `verify_citation`, `verify_citations`, `research_article`.

---

# Supreme Court analytics (`supreme_practice_api.py`)

| Category key | Source | Items | Authority |
|---|---|---|---|
| `generalizations` | `/get-analitics` cat 29 | 53 (2005–2022) | 4, analytical_guidance, non-binding |
| `generalizations_legacy` | old site (embedded catalog) | 15 (2011–2014) | 4 |
| `recommendations_{civil,admin,criminal,magistrate}` | old site | 5 / 3 / 2 / 2 | 4 |
| `explanations` | old site `/ganmartebebi` | 99 (2010–2021) | 4, case_digest |
| `publications_legacy` | old site `/publications/` | 91 | 4 |
| `research`, `research_publications` | cat 30, 32 | 25, 10 | 1 (4 if title is practice/guidance) |
| `human_rights_center` | cat 10 | 75 | 7 for ECHR material, else 1 |
| `echr_vs_georgia`, `echr_key_judgments` | cat 12, 13 | 152, 25 | 7 (unofficial translation) |
| `international_acts` | cat 23 | 37 | 1 |
| `digest_{civil,criminal,admin,disciplinary,qualification}` | `/decisions/...` | 318/188/319/65/17 | 4, decision_collection |
| `journal` | `/journal/ka/issues` | 78 (2006–2026) | 1 |

`POST https://www.supremecourt.ge/get-analitics` with `cat`, `searchT`, `collectin`, `alldoc`, `_token` (CSRF from the page's inline JS + session cookie; a stale
token = HTTP 405). A global `alldoc`/`searchT` search seems to exist but is not wrapped. Methods: `list_categories()`, `list_materials(category, query, year, limit)`
(`skipped_undated` with `year`), `search_materials(query, categories, limit)` (empty query = error), `get_material(url, max_chars, verify)`, `check_available(url)`.
`old.supremecourt.ge` PAGES return empty bodies, but ~17 PDFs (2021–24 disciplinary, 2022 digests) exist ONLY there: `_norm_url` keeps the linked host, items carry
`alt_url`, `available: null` = not checked, `verify=True` probes both hosts (`resolved_url`, "dead link on both hosts"). Early-year (2000–2007) collection links are
mostly dead. Only supremecourt.ge URLs are accepted (SSRF guard).

MCP tools: `supreme_practice_categories`, `supreme_practice_list`, `supreme_practice_search`, `supreme_practice_get`.

---

# Administrative bodies (`agencies_api.py`)

All items: `authority_level 1`, `kind`, `binding`, `doc_type`. `_AgencyBase._fetch` keeps the first 300 chars of a 4xx/5xx body in the error and does not retry 4xx
(except 408/429).

| Class | Source | Coverage |
|---|---|---|
| `TaxDisputeCouncilAPI` | InfoHub type 16 | MoF Dispute Resolution Council, ~4,800, decided 2018→ (most 2022→), full text |
| `RevenueServiceDisputeAPI` | InfoHub type 15 | RS dispute-council orders, ~6,800, decided 2016→; numbers reused across years |
| `TaxGuidanceAPI` | InfoHub many types | public rulings, situational guides, methodological guidance, individual acts, subordinate acts, treaties incl. DTAs, municipal resolutions, laws, Constitutional Court / CJEU, tax court decisions, dispute bundles |
| `CompetitionAgencyAPI` | gcca.gov.ge | 9 categories (consumer ~650), PDFs |
| `PublicDefenderAPI` | ombudsman.ge | recommendations, proposals, general proposals, amicus curiae, special reports, annual reports |
| `ProcurementDisputeAPI` | tenders.procurement.gov.ge dispute engine | complaints 2011→ |
| `BarEthicsAPI` | gba.ge | ethics decisions (anonymised PDFs), Supreme Court Disciplinary Chamber (authority 4), recommendations |

**InfoHub** (`https://infohubapi.rs.ge/api/documents/search?q=&types=&skip=&take=…`, header `languageCode: ka` mandatory, `take` < 99; `/api/documents/{id}/details`,
`/export/pdf`; `/api/documents/{id}` is 401): type 16 MoF council, 15 RS disputes, 2/4/17 guidance, 5/44/45 individual acts & methodological guidance, 8 laws, 9 treaties
(incl. DTAs), 10 subordinate acts, 83/85/87 municipal resolutions, 12 Constitutional Court, 13 CJEU. **`receiptDateFrom/To` = decision date (inclusive);
`fromDate/toDate` = upload date (toDate exclusive)** — they do NOT filter the decision date. Several types = repeated `types=` (a comma list is HTTP 422). A missing id =
HTTP 204 with an empty body. `number` is exact and some stored numbers carry a leading space (the wrapper tries both). Search rows have no `outcome`; `get` fills it
(1 upheld, 2 rejected, 3 partly upheld, 4 left without consideration, 5 procedural ruling).

- gcca.gov.ge: 10/page; a page past the end re-serves the last page (the pager's active number shows it); the consumer layout has a commented-out `sm_title` (strip comments).
- ombudsman.ge: 12/page; slugs are global (the section is known only from listings).
- Procurement disputes: PHP session (POST filter then GET pages); free-text org names are ignored — `find_organization` resolves them; an ambiguous name returns
  `ambiguous=true` + `candidates` and nothing is searched; status codes 40 inadmissible … 95 not considered; 50 per page.
- gba.ge: 8/page, the Laravel pager gives the last page.
- The Personal Data Protection Service moved to the State Audit Office (see `sao_api.py`).

MCP tools: `tax_dispute_search`, `tax_dispute_get`, `rs_dispute_search`, `rs_dispute_get`, `tax_guidance_search`, `tax_guidance_get`, `competition_search`,
`competition_get`, `ombudsman_search`, `ombudsman_get`, `procurement_dispute_search`, `procurement_dispute_get`, `bar_ethics_search`.

---

# Regulators (`regulators_api.py`)

Same conventions (`authority_level 1`). `search()` → `{total, page, page_size, items, complete, truncated, total_note}`; errors `{"error"}`. robots.txt checked 2026-11-20
(comcom.ge, hcoj.gov.ge, csb.gov.ge: none; nbg.gov.ge disallows only `/generate-structure-pdf/`; gnerc.org only asset/admin paths).

| Class | Source | Notes |
|---|---|---|
| `ComComAPI` | comcom.ge | solutions (~18,800 since 2000), resolutions (~185), commands (~360, to 2018). Filters are base64(JSON) in the URL path `/ge/legal-acts/{section}/{b64}/{offset}`; 3–4 s per request; total = last pager offset + rows on the last page |
| `NbgLegalActsAPI` | nbg.gov.ge `/gw/api/pg` (JSON, `Accept-Language: ka`) | ~330 acts in force; PDF/DOCX |
| `NbgSanctionsAPI` | same gateway | AML/CFT sanctions (~580 since 2020); details only by slug (numeric id → 204) |
| `NbgSupervisoryMeasuresAPI` | same gateway | individual measures published since 2025; list is HTML inside six CMS pages; `with_text` extracts the PDF |
| `NbgRegistersAPI` (`nbg_registers_api.py`) | nbg.gov.ge `__NEXT_DATA__` pages for `/licensed-commercial-banks`, `/licensed-microbanks`, `/payment-system/providers`, `/supervision/securities-market-supervision`; gateway `/gw/api/pg/...` for directories/applications; non-bank page links + XLSX download | licensed banks (18), microbanks (2), payment providers (41 + file links), securities participants (11); non-bank register links (2 xlsx + 2 legacy xls; legacy OLE is link-only, MFO `.xlsx` parsed with stdlib zip+XML, ≤5 MB); directories & applications (total ~573, 10/page; `Accept-Language: ka`; optional id_number); 1 h per-instance cache; authority_level 1 reference data |
| `GnercAPI` | gnerc.org | ~8,100 PDFs since 2003; list needs `formsubmit=1`; no dates in rows (year from the path; dates accepted only for ONE day/month/year); missing PDF = HTTP 500 |
| `HcojAPI` | hcoj.gov.ge | ~4,500 PDFs; **register frozen at 2023-06-02**; no separate disciplinary corpus |
| `CivilServiceBureauAPI` | csb.gov.ge (JSON) | ~490 documents 2019–2025 (library, NOT decisions); legal acts duplicate matsne |

NOT implemented: CEC cesko.ge and labour.gov.ge / moh.gov.ge (Cloudflare managed challenge `Cf-Mitigated: challenge`), sis.gov.ge (unreachable), nasp.gov.ge
(no decisions), NBG Financial Ombudsman (none published).

MCP tools: `comcom_search`, `comcom_get`, `nbg_legal_acts_search`, `nbg_sanctions_search`, `nbg_sanction_get`, `nbg_commercial_banks`,
`nbg_microbanks`, `nbg_payment_providers`, `nbg_securities_participants`, `nbg_nonbank_register_files`, `nbg_register_xlsx_rows`,
`nbg_directories_applications`, `gnerc_search`, `gnerc_get`, `hcoj_search`, `hcoj_get`, `csb_library_search`.

---

# State Audit Office and Personal Data Protection (`sao_api.py`)

`_StrictBase`: definitive HTTP statuses (401/403/404/500) are returned at once; only network errors and 429/502/503/504 are retried. All items carry
`authority_level=1`, `kind`, `binding`, `doc_type`, citeable `url`/`pdf_url` (percent-encoded, HEAD-verified).

- **`DataProtectionAPI`** (pdp.sao.ge, Laravel; the old pdps.ge at a new address): `list(section, page)` (9/page), `search(query, section, page, page_size)`, `get("980/8224" | url)`.
  Detail sections: decisions (980), campaigns (987), blog (1075). PDF sections: recommendations (984), reports (988), international_decisions (1080), laws (1063), bylaws (1064),
  international_regulations (993), world_practice (986), proactive_info (1065). Decisions are anonymised narrative summaries (~100, from 2023), NOT the full administrative act;
  news (978) and foreign-DPA decisions (1068) show up in search but their detail pages 404 (`detail_available: false`); `section="decisions"` filters the mixed search PER PAGE;
  PDF sections have only a local title match (<= 7 list pages).
- **`StateAuditAPI`** (www.sao.ge): `search_reports(query, page, audit, sector_ids, type_ids, office_ids, periods, date_from, date_to, state_level_ids)` (10/page, only `total_pages`),
  `filters(audit)` (sectors 10, types 4, offices ~231, periods), `get_report(url)` (summary, recommendations, `pdf_url`, `documents`), `documents(section, page, query)`
  (presidium_decisions, recommendation_monitoring, municipal_summaries, annual_audit_plan). `audit=False` = budget reports. A report page without a PDF gives `pdf_url: None`.
- **`OldPdpArchiveAPI`** (oldpdp.sao.ge, frozen March 2024): `list_posts`, `search_posts` (local title match over <= 30 pages; reports `complete`/`pages_scanned`; its own search is HTTP 500),
  `get_post(id)`, `documents("reports"|"legislation")`. Annual reports 2013–2021 exist ONLY here. `/ka/decisions`, `/recommendations`, `/organization`, `/api/search` all return HTTP 500;
  pre-2023 individual decisions are not published anywhere online.
- **`PdpJournalAPI`** (journalpdp.sao.ge): `issues()`, `articles(issue)`, `get_article(id)`, `search(query)`; doctrine (ISSN 2720-8761), PDF links rewritten from the dead journal.pdps.ge host.

MCP tools: `pdp_list`, `pdp_search`, `pdp_get`, `pdp_archive_posts`, `pdp_archive_get`, `pdp_archive_documents`, `pdp_journal`, `pdp_journal_article`, `sao_report_search`,
`sao_report_filters`, `sao_report_get`, `sao_documents`.

---

# Anti-corruption registers (`anticorruption_api.py`)

Every result carries `warning` (ka/en/agent_instruction), `source`, `authority_level=1`, `kind="public_register"`, `binding`.

- **`AssetDeclarationsAPI`** — declaration.acb.gov.ge official JSON API: `GET /Api/Declarations?Key=&Firstname=&Lastname=&OrganisationIds=&PositionIds=&YearSelectedValues=`
  (repeatable ids/years) → bare array of FULL declarations, no paging (several MB); `GET /Home/DownloadPdf/{Id}` = the PDF (official record). **At least one real filter** is
  required (years alone or a first name alone are rejected; an unfiltered query hangs). Ids come from the home page `<select>`s (3.7 MB, read once): 1,265 organisations, ~12,780
  positions, years 1998→. robots.txt `Crawl-delay: 480` → `MIN_INTERVAL = 5.0` s, in-process cache, no bulk helpers. `get(id)` returns the structured record only if it was seen earlier
  in the session, otherwise the PDF URL. Sections: family_members, real_estate, movable_property, securities, bank_accounts, cash, paid_work, contracts, gifts, income_and_expenses,
  enterprises, linked_enterprises, history; field names keep the API's typos.
- **`PoliticalFinanceAPI`** — monitoring.sao.ge (Laravel DataTables): `GET /ka/{donations|advertisement|salaries}` with `X-Requested-With: XMLHttpRequest` and the FULL `columns[]` spec
  (else 500); `start`/`length` <= 100; filters `p[]` party ids, `f[]` type ids, `y` year (donations only), `from`/`to` **`YYYY-MM-DD` only** (dd/mm/yyyy is silently ignored — rejected),
  `af`/`at` amount range, `l` legal form, `n` name, `i` id number (LIKE match → the wrapper requires the full 9/11 digits). `salaries` return names / ids only with `include_personal=True`.
  `filter_options(table, query)`, `donation_years()`. **Party declarations:** `party_declarations(section, page)` and `party_declaration_files(url)` read STATIC CMS pages
  `/ka/declarations/annual` and `/ka/elections/<parliamentary|local|presidential|midterm>` — only the main column (`gr-9`; the `gr-3@sm` sidebar repeats every link); PDFs under `/files/<n>/...`;
  an item may lead to sub-pages (reporting periods, turnover classes) first; a `note` is whatever the SAO printed beside a party's file. `/api/stats` returns HTTP 500.
- **`FaraAPI`** — fara-api.sao.ge: `GET /api/Fara/GetActiveRegistrants | GetActivePrincipals | GetActiveRegistrationForms | SearchFull/{term}`, `POST SearchWithFilter`. Anonymous, but every call returns 0 records
  today (explicit note: NOT proof that nobody is registered); no positive sample exists. `GetFaraByID`, `GeteFilesByRegistrantID`, `GetOrgNameByUserID` are 401 — not wrapped.

MCP tools: `asset_declaration_search`, `asset_declaration_get`, `asset_declaration_lookup`, `political_finance_donations`, `political_finance_advertising`, `political_finance_salaries`,
`political_finance_options`, `political_finance_declarations`, `political_finance_declaration_files`, `fara_search`.

---

# Sakpatenti (`ip_api.py`)

Trademarks, patents (inventions / utility models) and industrial designs at sakpatenti.gov.ge. **robots.txt disallows `/ka/search_engine` and `/en/search_engine`** — the owner chose to
include it for ON-DEMAND SINGLE LOOKUPS only: one call = one page (20 rows) = one request, >= 3 s pacing, 1 h cache (128 entries), the shared User-Agent unchanged, no crawling / bulk / export helpers.
If a CAPTCHA or login appears the wrapper returns a structured error and it must NOT be worked around.

- `GET /ka/search_engine/tmsearch_get_data/{N}/?filter0=<field>&filterval0=<text>&filter0_extra=0&filter0_extra=<contains|identical|fuzzy|pattern>&filter_max_no=0&search_type_val=advanced&page=<n>&search-target=everywhere&selected_rows={}&sm=0&src=frm`
  (N: 1 patent, 3 trademark, 4 design; 7 geographical indication and 8 plant variety exist but are not wrapped; extra filters filter1… with `filter_max_no=1…`, ANDed).
- `GET /ka/search_engine/view/{id}/{N}/` — full record (labelled rows). Header "რეზულტატი a-b / სულ: N".
- Methods: `search_trademarks`, `search_patents`, `search_designs` (`owner`, `name`, `number`, `application_number`, `page`, `match`), `get_record(kind, id)`. Number searches are exact.
  Georgian-script patent searches often return 0 (use Latin or the number). Inventor/designer names and private addresses are omitted. Statuses can lag — confirm in an official extract.

MCP tools: `ip_trademark_search`, `ip_patent_search`, `ip_design_search`, `ip_get_record`.

---

# Deadlines (`deadlines.py`) and state fees (`state_fee.py`)

**Deadlines.** `DeadlineCalculator().calculate_deadline(procedure, start_date, as_of_date="", extra_holidays=None)` → `status` (computed / conservative / not_computed), `end_date`, `steps`,
`period.quoted_sentence`, `url`, `counting_rules`, `holidays_source`, `holidays_basis`, `related_norms`, `version_caveat`, `warning`. **30 procedures** (`list_procedures()`): civil appeal / cassation /
private complaint / default-judgment objection, reopening or annulment of a judgment (CPC 426), administrative appeal / cassation / private complaint / lawsuits (individual act, normative act, refusal),
GAC complaints, criminal appeal / cassation / restoration motion, labour dismissal claims, civil limitation periods incl. tort (Civil Code 1008), setting aside an arbitral award (Law on Arbitration 42),
tax disputes (Tax Code 299, 305). No periods are stored — read live. `calculate_custom(start_date, value, unit, regime, law, article, part, ...)`: regimes `civil_procedure`, `administrative_procedure`,
`criminal_procedure`, `general_administrative`, `civil_code`, `tax_code` (days only), `arbitration_law` (days only); `part` may be a superscript string (`"2^1"`); value is an int >= 1 with caps (days 36500,
weeks 5200, months 1200, years 100, working_days 10000); a cited norm is fetched and a mismatch is flagged. `holidays(year, as_of_date="")` (1900–2099): version in force during that year (read at 1 Jan and
31 Dec; `changed_during_year`, `uncertain_dates`), error when no version exists. Holidays for a calculation: Labour Code version at the start date, re-read at the end date (end version wins); `as_of_date`
pins; before the first version = `conservative`; fetch error = `not_computed`. Dates are day-first (`YYYY-MM-DD`, `DD/MM/YYYY`, `DD.MM.YYYY`, `DD-MM-YYYY`); an invalid `as_of_date` or ANY invalid
`extra_holidays` item is an error. Every error is `{"error", "warning"}`. `admin_*` results carry `special_regime_warning` (shorter special APC terms, e.g. art. 21¹⁰⁷); criminal results on a non-working day carry an
interpretation note (CrPC 86). Known limits: start-date choice, suspension (CPC 62), government-decreed holidays (pass `extra_holidays`), GAC month periods (`conservative`), no CPC 201 / 259¹ / enforcement /
Constitutional Court terms, terms in hours.

**State fee.** `FeeCalculator().calculate_fee(fee_type, claim_value=None, party_type="", magistrate=False, filing_date="", settlement="", administrative=False)` → `status` (computed / conservative / needs_input /
not_computed), `amount_gel`, `steps`, `quoted_subpoint`, `rule`, `ceilings`, `url`, `version_date`, `notes`, `related_norms`, `warning`. Fee types (`list_fee_types()`) are read from CPC art. 39(1): property claim /
appeal / cassation (percent + minimum, ceiling by party type from 39(3)), non-property, private complaint, claim security, reopening, annulment, bill of exchange, uncontested proceedings, arbitration and mediation
applications. `claim_value` must be finite >= 0. `settlement`: `at_main_hearing` (half, 49(1)) / `before_main_hearing` (waived, 49(2)). `court_mediation_claim` adds `additional_fee_if_mediation_fails`.
`administrative=True` only adds APC 9 to `related_norms`; an administrative-act annulment claim is `claim_non_property`. Exemptions (CPC 46–48, APC 9) are never applied automatically.

MCP tools: `deadline_list_procedures`, `deadline_get_rule`, `deadline_calculate`, `deadline_calculate_custom`, `deadline_holidays`, `fee_list_types`, `fee_get_rule`, `fee_calculate`.

---

# Public registries (`registries_api.py`)

Read-only, anonymous, no CAPTCHA; every result carries `warning` (personal data, reference only, the official extract prevails). Inputs are validated (`_ident`: 9-digit company code or 11-digit personal
number; `_cadastral`: dotted code). **Person-capable hits carry `match: id_confirmed | name_only`**; name results add `identity_warning`. **Exclusive end dates:** enreg `s_app_to_date`, mmr `s_app_to_date`, naprweb
`dateto`, naprlmr `flTdate` are EXCLUSIVE — the wrappers send end+1 and report the inclusive period.

| Class.method | Endpoint | Notes |
|---|---|---|
| `CompanyRegistryAPI.search_companies` | POST enreg `/_dea/main.php` `m=find_legal_persons` (GET `?m=new_index` first for the session) | id_code / name (>= 4 chars) / legal form / e-mail (needs "@"); pages >= 15 wrap to page 1 (wrapper errors) |
| `.find_participations` | `m=find_participations2` | `s_participants_orgname` / `_idnumber`, or person `_firstname` / `_lastname` / `_citizenship` (exact whole names) |
| `.search_applications` | `m=search_app` (`s_app_from_date` / `s_app_to_date` `DD.MM.YYYY`, `s_app_tr_type`) | `APP_TYPES` mirrors the live form (incl. 66 state-forced deregistration, 40/41 dissolution, 48 conformity); `s_app_regnumber` is case-sensitive |
| `.search_applicants` | `m=search_people` (`s_people_idnumber`, `_firstname`, `_lastname`) | filings BY applicant; `s_people_orgname` is dead; subject company is available from `.company_detail` (the old CAPTCHA note is stale) |
| `.company_detail` / `.company_detail_by_id_code` | `m=new_index` session → `c=app&m=show_legal_person&legal_code_id=<registry_id>` | anonymous public entity card (name, legal form, registration number/date, status, single-person-enterprise info, charter/law-compliance), `applications` (bounded, app_id/reg_number/service/status/date/link — links are NOT fetched) and `documents` (`bs.napr.gov.ge/GetBlob` links, no download helper); the enreg CAPTCHA was removed upstream (site JS sends `enteredCaptcha=1`); `show_app` applicant PII is deliberately excluded; all output strings are scrubbed of 11-digit personal numbers; a re-enabled CAPTCHA returns `captcha_required` |
| `PropertyRegistryAPI.parcel` | POST maps.gov.ge `/map/portal/search` → GET `/lr/bo/mg/getinfo.alpha?lbl=` | owners + documents (`bs.napr.gov.ge/GetBlob` PDF extracts); only 5-segment parcel codes have a card; `maps.napr.gov.ge` fails TLS |
| `.applications` | POST naprweb `/api/search` JSON (dates `DD-MM-YYYY`) | `regno` 6 digits = sequence in every year; ID windows <= 92 days (default 90), name/address default 3 days (max 7); 60 s gateway cut — organisation names in `person` time out; unknown cadastral → `found=false` |
| `LienRegistryAPI.search` / `.applications` | naprlmr `/api/searchlien`, `/api/searchapp` | `flType` 1 seizure / 3 prohibition / 7 registration prohibition / 2 tax lien; `flObject` = cadastral PREFIX; `flName` = AND of word substrings (any order); `flPerson` = ordered phrase or ID code; `flSubjectType` required |
| `MovablePledgeAPI.search` / `.get_pledge` / `.new_registrations` | mmr `/_dea/main.php`, `show_lien_details`, `m=search_app` | owner/debtor + item serial only (NO creditor search); all rows at once → paged locally; feed 5/page; `see_details` is empty anonymously |
| `LawyerRegistryAPI.search` | gba.ge `ajax/employers/ka-<hash>.json` | hash read from the members page (fallback snapshot flagged `data_source`); suspension not shown |
| `LawBureauRegistryAPI` | gba.ge inline `var data` | ~430 bureaus |
| `NotaryAPI.search` | api.my.gov.ge `NotaryBureaus/*` (`Content-Language: ka-ge`, `DeviceTypeId: 1`) | regions თბილისი / აჭარა / რაიონები; no addresses / phones any more |
| `ProcurementListsAPI` | procurement.gov.ge `/ka/News/List?category=4\|3\|5` | black / white / warned; pager gives total_pages, pages past the end repeat the last page |
| `MediatorRegistryAPI`, `ArbitratorRosterAPI` | mediators.ge HTML; giac.ge/arbitrators | not state registers (~330 mediators, ~94 GIAC arbitrators) |
| `InsolvencyPractitionerAPI` | `api.nbe.gov.ge/api/public-info/insolvent` and `/private-executor` (header `locale: ka`) | ~16 practitioners, ~21 private enforcers |
| `AuditorRegistryAPI` | saras.gov.ge `/ka/Auditors`, `/ka/Companies`, `/Info/{id}`, `/Sanctions/{id}` | firms by id code, auditors by last name; sanctions list |
| `RevenueServiceListsAPI` | rs.ge jsGrid `RsGe.Module/<Controller>/<Action>` + the page's `__RequestVerificationToken` | special-status lists only (NOT the VAT/taxpayer check); individuals' rows have no name / number |
| `CompanyInfoAPI.search_companies` / `.company` / `.search_people` / `.person` | api.companyinfo.ge `corporations/search`, `getcorporation/{idCode}` → `corporations/{id}` + `company-info/{id}` + `corporation-person-info/{id}`, `people/search?name=\|idNumber=`, `people/{id}` | TI Georgia monthly NAPR mirror; ~1 req/s; individual entrepreneurs excluded and `/uploads/` links scrubbed (robots); unknown ids: empty body / null shell / HTTP 500; full personal numbers returned; `status` is an exact-text filter |
| `GeostatRegisterAPI.search` / `.company` / `.activity_codes` / `.regions` / `.legal_forms` | br-api.geostat.ge `/api/documents`, `/representatives`, `/full-name-web`, `/address-web`, `/activities`, `/locations/regions` | `X-RateLimit-Limit` 300 per 60 s on entity endpoints, 600 on lookups — 0.4 s spacing; filters `identificationNumber`, `organizationName`, `activityCode` (no section letter), `legalAddressRegion`, `legalForm`, `size`, `isActive`, head / partner name; `size=4` and `isActive=false` are no-ops; `/representatives` has no paging; cite საქსტატი |

**Deliberately NOT wrapped (CAPTCHA / login / Cloudflare / robots):** enreg `show_app` (applicant PII; `show_legal_person` is now wrapped anonymously as `.company_detail`, the old CAPTCHA note is stale) and paid extracts; naprweb and naprlmr `/api/app/{id}`; the NBE debtors registry and execution search (reCAPTCHA v3);
rs.ge `TaxPayersRegistry` (reCAPTCHA); reportal.ge (login); my.gov.ge personal services and eservices.rs.ge (login); FARA `GetFaraByID` etc. (401); cesko.ge, labour.gov.ge, moh.gov.ge (Cloudflare challenge);
companyinfo individual-entrepreneur pages and `/uploads/`.

MCP tools: 24 `registry_*` (company_search, company_detail, company_participations, company_applications, company_applicants, property_parcel, property_applications, liens, lien_applications, movable_pledges,
movable_pledge_feed, movable_pledge_get, lawyer_search, notary_search, procurement_list, procurement_search, procurement_get, law_bureau_search, mediator_search, mediator_get,
enforcement_professionals, auditor_search, audit_firm, arbitrator_search), `rs_status_lists`, `companyinfo_company_search`, `companyinfo_company`, `companyinfo_people_search`, `companyinfo_person`,
`geostat_search`, `geostat_company`, `geostat_activity_codes`, `geostat_regions`, `geostat_legal_forms`.

---

# SARAS (`registries_api.AuditorRegistryAPI` + `saras_api.py`)

saras.gov.ge — ASP.NET MVC, server-side GET filters, 10 rows/page, unknown detail id → HTTP 500 (mapped to "not found"). Pacing 1 s. robots.txt allows `*` but names AI agents as disallowed: on-demand single
lookups only, no bulk helpers. Downloads send the file name as Content-Type (check `%PDF`); sanction / notice PDFs are scans (no text).

| What | Endpoint | Notes |
|---|---|---|
| Auditors | `GET /ka/Auditors?LastName&WorkingPlace&CityId&Statutory&NonStatutory&IsIndividual&WorkingProcess&HasQualityControl&page` | checkboxes: send `X=true` only; total + pager |
| Audit firms | `GET /ka/Companies?IdCode&Name&CityId&Statutory&NonStatutory&HasQaulityControl&WorkingProcess&IsAuthority&page` | `HasQaulityControl` is the site's spelling; `IsAuthority` = PIE audit authority |
| Auditor tabs | `/ka/Auditors/{PersonalInfo,WorkPlace,Connection,Registration,ProfOrganisation,Quality,Sanctions}/{id}` | addresses reduced to the city |
| Firm tabs | `/ka/Companies/{Info,EmployedAuditors,Owners,Insurance,Incomes,Employee,Quality,Sanctions}/{id}` | quality modals `/ka/Companies/DealPartners?companyQualityId=N`, `DealPartnersAuthority?companyQualityId=N` (cap 5) |
| Cities | the `CityId` select of the search form | 60 cities, cached 1 h |
| Public notices | `GET /ka/Message?SearchName&SearchIDCode&SelectedMessageType=1..4&page`; `/ka/Message/Details/{id}`; `/ka/Message/Download/{fileId}` | 1 fine, 2 warning, 3 letter, 4 order; `SearchIDCode` = substring of the SARAS reg no; ~20 live rows, NOT an archive; served = published + 10 days (Law on Accounting, Reporting and Auditing art. 22¹(4)) |
| Certified accountants | `GET /ka/CertifiedAccountant?Firstname&Lastname&WorkplaceName&CertificateNumber&page`; `/ka/CertifiedAccountant/DetailsFully/{id}` | no total (last page from the pager) |
| AML accountants / firms | `GET /ka/Aml?Lastname&Firstname&RegNumber&page`; `GET /ka/AmlFirms?RegNumber&IdentificationNumber&Name&page`; `/ka/AmlFirms/DetailsInfo/{id}` | "ყველა ჩანაწერი : N" = total; `/ka/Aml/DetailsInfo` (private e-mail) is never fetched; firm detail → `id_number_as_published` (`MASK_PERSONAL_NUMBERS` switch) |
| FAQ | `GET /ka/Faq` | one big page repeating 4 tabs 4 times → 63 Q&A after dedupe; local search; cached 1 h |
| News | `GET /ka/News/AllNews?str=&page=`; `/ka/News/Detail/{id}` | 6/page, no total; unknown id = HTTP 200 with no title |
| Documents | `/ka/Home/*`, `/ka/FinAudit` (`/ka/FinAudit/Pdf/{id}`), `/ka/Ifrs` (`/ka/Ifrs/Pdf/{id}`), `/ka/CertificateProgram`, `/ka/ExaminationProcess`, `/ka/ContinuingEducation?year=`, `/ka/Vacancy`, `/ka/PublicInfo` → `/ka/PublicInfo/FilesList/{n}` → `/ka/PublicInfo/ShowFiles/{id}` | 25 sections (`sections()`); ISA / IFRS translations are copyrighted — links only |

To check sanctions call `registry_audit_firm` / `registry_auditor_get` (sanctions) AND `saras_public_notices`; `served_on` drives the appeal deadline, the act itself prevails.

MCP tools: `registry_auditor_search` (filters), `registry_audit_firm` (`sections`), `registry_auditor_get`, `saras_cities`, `saras_public_notices`, `saras_public_notice_get`, `registry_certified_accountants`,
`registry_certified_accountant_get`, `registry_aml_accountants`, `registry_aml_firm_get`, `saras_faq_search`, `saras_documents`, `saras_news`, `saras_news_get`.

---

# reportal.ge (`reportal_api.py`)

`ReportalAPI` — anonymous content of SARAS's reporting portal; paced 1 s; no robots.txt. The report FILES (financial / management statements, audit reports) need a login or an SMS code and are NOT wrapped.

| What | Endpoint | Notes |
|---|---|---|
| SARAS orders | `GET /ka/PublicInfo/PublicOrders?searchName=&searchCode=&reportYear=&actionTypeId=&pageNumber=&pageSize=` | `actionTypeId` 100 deficiency, 200 warning, 300 fine, 400 double fine, 600 five-fold fine (hidden); `pageSize` 10/20/50/100; total in "მოიძებნა : N"; served = published + 10 days |
| Order PDF | `GET /ka/PublicInfo/DownloadPdf?orderId=N` | text PDF → number, date, fine GEL, legal basis, deadlines, appeal clause; unknown id = 404 |
| Entity register | `POST /ka/Reports/List` JSON `{orgName, year, catgoryId[], naceCodes[], legalFormId[], emitent, page}` | 20 rows/page, no total; no match / past the end = 14 bytes of CRLF; category 10–40 = I–IV, 50 = PIE, 60–90 = groups; a filter is required; no region / city / auditor filter |
| Autocomplete | `POST /ka/Reports/Search {"q"}` | JSON, <= 10 rows, >= 3 chars |
| Entity | `GET /ka/Reports/OrgReports?q=ID`; `GET /ka/Reports/OrgReportsByYear?q=ID&year=Y` | filing years; audit tab (partner, firm, PIE authority) and group structure (deduped; decimal comma) |
| Profile | `GET /ka/Reports/GetProfileData?q=ID` | slow (20 s timeout → `error_code: timeout`); directors dropped |
| PIE list | `POST /ka/Pie/List {Page, Sid, Name, PieTypeId[]}` | 10/page, ~147 entities, types 1–9 |
| Statistics | `GET /ka/Stats/List?year=Y` | filers and published / in-publication reports per category |
| News / pages / search | `GET /ka/News/List?page=N` (9/page); `/ka/News/<slug>`, `/ka/page/<slug>`; `GET /ka/Base/Search?q=&page=` | site search covers news and pages, not companies |
| Size category | live matsne 3311504 art. 2(1)(ტ)–(ქ), art. 3(11)–(12) | no thresholds stored; `status` computed / needs_input / not_computed; quotes the norms |

MCP tools: `reportal_sanction_orders`, `reportal_sanction_order`, `reportal_entity_search`, `reportal_entity_suggest`, `reportal_entity`, `reportal_entity_profile`, `reportal_pie_list`, `reportal_pie_types`,
`reportal_disclosure_stats`, `reportal_filters`, `reportal_size_category`, `reportal_news`, `reportal_page`, `reportal_site_search`, `reportal_documents`.

---

# MSDA municipal platforms (`municipal_api.py`)

Backend `https://api.municipal.gov.ge` (send the calling site's Origin / Referer); paced 1 s; `page.number` in answers is junk (recomputed); API errors are `{"errors":[{"keyword"}]}` also inside HTTP 200.
Municipality ids (clientId: Tbilisi 41, Kutaisi 110, Rustavi 2748; 64 in all) come from `https://calendar.ms.gov.ge/assets/files/municipalities.json` and are the city filter of calendar / build / idea.

| Platform | Endpoint | Notes |
|---|---|---|
| decisions.tbilisi.gov.ge | `POST /ad/public/all` body `{"data":{"typeList":[CONSTRUCTION|OTHER|ADMINISTRATIVE]},"paging":{"page":N,"size":M},"sort":[{"property":"createDate"|"orderDate","direction"}]}`; `GET /ad/public/search?code=&caseNo=` | size uncapped by the server (wrapper 50); unknown `data` keys ignored; ~2,760 rows, not an archive; deemed service 7 days (construction, Spatial Planning Code art. 128(1¹),(1⁴)) / 30 days (Code of Administrative Offences art. 268²(3)) as the site states; the document gate is not wrapped |
| msda.ge | `POST /msda/web/item/find?page=&size=` `{"data":{"type":T}}`; `GET /msda/web/item/{id}`; `POST /msda/web/item/search {"data":{"term"}}`; files `/storage/download/promise/main/{fileId}` | types LEGALACT, PUBLICINFO, REPORT, NEWS, PRODUCT, SERVICE, VACANCY, PROJECT; search returns all matches (paged locally); service centres read live from a JS chunk |
| calendar.ms.gov.ge | `POST /guest/calendar/events/find?page&size` `{"data":{"flowStatus":"PUBLISHED","municipalities":[ids],"eventDateRange":{start,end}}}`; `GET /guest/calendar/event/{id}` | `municipalities` required; never POST the event path (view counter); unknown id = HTTP 500; samples: all 414, Kutaisi 17, Rustavi 73 |
| build.municipal.gov.ge | `POST /build/guest/projects/?size&page&clientId` `{"data":{clientId, status, categoryId, subCategoryId, regionIds, districtIds, classificatorId, address, startDate, endDate, startPrice, endPrice}}`; `GET /build/guest/project/{id}?clientId`; `/project/categories/statistic`, `/project/categories`, `/classificators?clientId=`, `/regions`, `/customers`, `/projects/advanced-search?clientId=`; static `/assets/data/municipalities/municipalities.json` | status required on list (PLANNED/IN_PROGRESS/FINISHED + legacy PLANNING); dates filter active-stage end date; prices finished-only in wrapper; advanced-search supports status/classificatorId/address/withoutTender, sort id/status only, ignores category/region/date/price; work types 263 used / 1,614 full; files `/storage/download/promise/main/{24-hex}`; `/build/member/*` auth excluded; `/api/addresses` + `/build/categories/projects/count` 404, `/v3/session/public` 403; Tbilisi finished 2,956, in progress 212, planned 3 |
| idea.municipal.gov.ge | `POST /ideas?clientId` `{"data":{statusIds, categoryId, keyword, id, startDate, endDate}, "paging", "sort"}` | epoch-ms dates, end exclusive; negative status id = overdue; Tbilisi: 1,070 public petitions; `data.employeeId` = author filter |
| idea.municipal.gov.ge | `POST /idea/employees/count?clientId` `{"data":{statusIds, categoryId}}` | the public "ავტორები" list: `[{id, firstName, lastName, count}]`, all authors in one answer (Tbilisi 701) |

Personal data: calendar and petition rows carry publishers' / authors' personal numbers, birth dates, phones and e-mails upstream — the parsers whitelist fields and return none of it; contractor contacts are dropped. A petition author's name and author id ARE returned (`author`), because the site publishes them (petition page, author page, authors list); `include_personal=True` adds the author's personal number, birth date, phone and e-mail (API-only, not displayed by the site; never the address).
Not wrappable: parking / taxi / consultant / chargers; **letters.ms.gov.ge private routes** (public `/public/*` + `/ms/public/*` ARE wrapped); **ms.gov.ge SSO/admin/3D/oblique routes** (public `/msmap` + core-api/WFS ARE wrapped); msda.ge contact/vacancy forms (CAPTCHA); maps.municipal.gov.ge (GIS viewer).

MCP tools: `tbilisi_complaint_decisions`, `tbilisi_complaint_decision_lookup`, `msda_content`, `msda_search`, `msda_item`, `msda_service_centres`, `ms_calendar_municipalities`, `ms_calendar_categories`,
`ms_calendar_events`, `ms_calendar_search`, `ms_calendar_event`, `ms_infrastructure_projects`, `ms_infrastructure_project`, `ms_infrastructure_filters`, `ms_infrastructure_statistics`, `ms_infrastructure_work_types`, `ms_infrastructure_category_tree`, `ms_infrastructure_regions`, `ms_infrastructure_districts`, `ms_infrastructure_projects_advanced`, `ms_infrastructure_municipalities`, `ms_infrastructure_file_url`, `ms_idea_search`, `ms_idea_authors`, `ms_idea_categories`.

---

# Public procurement (`procurement_api.py`)

**tenders.procurement.gov.ge has `robots.txt: Disallow: /`** — owner-approved (2026-12-03) for single on-demand lookups only: one call = one page, pacing >= 1.5 s (class-level), 1 h cache, no bulk / "all pages" /
export helpers, a CAPTCHA / login / block is a structured error and is never worked around.

E-procurement (`EProcurementAPI`, base `https://tenders.procurement.gov.ge/public/`): session `GET /public/?lang=ge` (`SPALITE` cookie), AJAX header `X-Requested-With: XMLHttpRequest`, HTML fragments. A search is a
filter POST followed by `GET ...?action=<list>&page=N`; the pager "N ჩანაწერი (გვერდი: p/P)" gives the exact total. Dates `dd.mm.yyyy` (ISO is silently ignored). No region / city filter exists.

| Module | Endpoint | Page | Notes |
|---|---|---|---|
| Tenders | POST `library/controller.php` `action=search_app` (`app_reg_id`, `app_shems_id`, `app_monac_id`, `app_particip_status_id`, `app_status`, `app_agr_status`, `app_type`, `app_basecode`, `app_codes`, `app_donor_id`, `app_date_type`, `app_date_from`, `app_date_tlll`, `app_amount_from/to`, `app_pricelist`) | 4 | end date exclusive (`app_date_tlll` — the site's typo); `app_reg_id` matches digits only |
| Tender tabs | `action=app_main | app_docs | app_bids | agency_docs | agr_docs&app_id=`, `view_bid`, `app_tdocs`, `show_qa` | – | card, documentation + Q&A, bids + history, commission results, contract + payments; deep link `/public/?go=<app_id>&lang=ge` |
| CMR (simplified purchases) | POST `library/ssp/ssp_controller.php` `action=ssp_list&search=yez`; `?action=view&ssp_id=` | 5 | filters the CONTRACT date, end inclusive; individual suppliers' personal numbers appear |
| CON (consolidated-tender contracts) | POST `library/con/con_controller.php` `action=search_con&search=yez&con_type=1`; `?action=application&con_agr_id=` | 4 | sums of contract amounts and payments |
| SMP (consent requests) | POST `library/smp/smp_controller.php` `action=smp_list&search=yez`; `?action=view&smp_id=` | 5 | status 50 consent, 100 refusal; basis 100 exclusive, 200 emergency, 500 events |
| ePLAN (annual plans) | POST `library/splan/splan_controller.php` `action=splan_list&search=yez&searchmode=1`; `action=get_plan_details&plan_id=` | 10 | the date filter is broken on the site — use `year` |
| MRS (market research) | POST `library/qep/qep_controller.php` `action=search_qep&search=yez`; `?action=application&app_id=` | 5 | procedure 1 / 2 / 3 |
| Organisations | `library/list_org.php?q=&orgtype=1|3&limit=50` → `id|name|code|`; `action=profile&org_id=` | – | name or code, >= 3 chars; contacts dropped |
| CPV | `library/cpv/cpv_search.php?q=&limit=` → `code|name|id|parent|root|level|leaf|` | – | words only; 273 division ids in `classifiers()` |
| Files | `library/files.php?mode=app|que|tdoc|ssp|smp|contract&file=N&code=N`, `library/contract.php?go=`, `library/getnbsfile.php?file_path=` | – | anonymous PDFs, readable with `pdf_get_text` |

Other hosts: procurement.gov.ge `GET /ka/News/List?page=&category=&q=` (1 news, 2 market-research notices, 4 / 3 / 5 black / white / warned lists; `q` >= 3 chars searches titles and bodies), entries `/ka/n/...`,
document pages `/ka/page/<slug>` (32 sections; files `/Files/ShowFiles?id=<GUID>`); drc.gov.ge `/e-library/<slug>` (5 categories), `/posts`, `/post/<slug>`; cpp.procurement.gov.ge JSON
`/reference-tables/search?q=&per_page=&page=` and `/tables/<uuid>?page=&q=` (export not wrapped). Dead / login (2026-12-03): opendata.spa.ge, charts.procurement.gov.ge, emarket.spa.ge (timeouts), stats.spa.ge
(503), ctd.cpb.gov.ge (login), `/ka/rss` (404).

Personal data: officials' names, organisation phones / e-mails / contact persons are dropped; CMR individual suppliers come with `supplier_personal_number` + `match` + the registry warning.

MCP tools: `procurement_news`, `procurement_market_research_notices`, `procurement_entry`, `procurement_guidance_sections`, `procurement_guidance`, `drc_library`, `drc_news`, `drc_news_get`,
`construction_prices_catalogue`, `construction_prices_search`, `construction_prices_table`, `procurement_tender_search`, `procurement_tender_get`, `procurement_tender_bids`, `procurement_bid_history`,
`procurement_tender_bidder_documents`, `procurement_tender_documents`, `procurement_tender_qa`, `procurement_tender_results`, `procurement_tender_contract`, `procurement_cmr_search`, `procurement_cmr_get`,
`procurement_con_search`, `procurement_con_get`, `procurement_smp_search`, `procurement_smp_get`, `procurement_plan_search`, `procurement_plan_get`, `procurement_market_research_search`,
`procurement_market_research_get`, `procurement_org_find`, `procurement_org_profile`, `procurement_cpv_search`, `procurement_classifiers`, `procurement_latest_events`; `registry_procurement_search` now uses the
server-side `q=` first (`search_mode`).

Tendermonitor (`tendermonitor_api.py`, Tier 2 analytics mirror of the official e-procurement system — robots allow all, no ToS page found; verify important facts in the official tools): session/CSRF bootstrap from `/` (`PHPSESSID` +
`tender_search[_token]`), SSR search `/ge/search/tenders` (10 rows/page, exact total, filters registration number, keyword, tender type/status, procurer/supplier ids, risk flags, announcement dates, value range, sort),
tender detail `/ge/tender/{id}`, bounded organization summary `/ge/organization/{id}` (live page ~7 MB; only summary + 10 sample rows read; natural-person profiles withhold id code/contacts). Intermittent 502 bursts →
one 2 s retry then structured error. Bulk archives/export (`main_all.zip`, `_format=xlsx`) are NOT wrapped and supplier/procurer filtered searches were 500 live (omitted).
MCP tools: `tendermonitor_search`, `tendermonitor_tender`, `tendermonitor_organization`.

---

# Person search (`person_search.py`, tool `person_find`)

`PersonSearch(...).find(first_name, last_name, number, sources, timeout)`: **name mode** = first AND last name (letters only; no wildcards/digits/single words); **number mode** = 11-digit personal number or 9-digit ID code;
exactly one mode per call. Default sources = every non-opt-in source valid for the mode (`PERSON_SOURCES`: company_participations, company_applicants, liens, lien_applications, movable_pledges (number only),
property_applications (name, last 3 days), companyinfo_people, geostat_directors, geostat_partners, political_donations, court_notices, insolvency, court_hearings, lawyers, notaries, auditors, certified_accountants, aml_accountants, saras_notices, mediators — 22 sources with the two opt-in ones);
**opt-in** (only when listed in `sources`): `asset_declarations` (paced 5 s) and `sakpatenti` (robots-restricted). One request at a time per host (sources grouped by host, groups in parallel), 45 s per source;
a failed/late source is in `missing_sources` with `partial: true`. Hits are tagged `match` = `id_confirmed` (queried by number) | `name_only`; name_only hits are never merged; personal numbers in name hits become
`candidate_identities` (+ `namesakes`) — re-run in number mode with the chosen number. The queried number is echoed masked. `results[source]` = `{host, label, url, total, items, match}`; `skipped_sources` for invalid
names.

---

# PDF text (`pdf_text.py`)

`extract_pdf_text(url_or_bytes, max_pages=None, include_pages=False, offset_chars=0, max_chars=0)` → `text, pages, method (pdfium | pdfium+legacy-font-map), legacy_font_fixed, legacy_fonts, scanned, scanned_pages, unreadable,
pages_truncated, text_truncated, note`. Legacy fonts (AcadNusx, LitNusx, *Mtavr…) are converted per font run; scanned pages are flagged (no OCR); **glyph-index fonts (some Supreme Court "ABA" publications) →
`unreadable: true`, text withheld, never quote junk**. `search_pdf(url_or_bytes, query, max_results=20, context=200, fuzzy=True)` → matches with page numbers (+ `fuzzy_match` via `research.verify_quote`); for an unreadable
PDF `total: null` + error (NOT 0 hits). `download_pdf()`: 40 MB cap, retries, `%PDF-` check, SSRF guard (public http(s) only; redirects into non-public hosts refused), 32-PDF in-process cache.
pypdfium2 gave the best Georgian layout on 66 real PDFs (pypdf joins lines, pdfminer misorders justified text, pymupdf drops spaces and is AGPL). matsne PDF downloads need a real publication number
(`/download/{id}/0/...` → Access Denied).

MCP tools: `pdf_get_text`, `pdf_search`.

---

## Construction, maps and municipal property (`msmaps_api.py`, `tbilisi_api.py`, `property_permits_api.py`)

| Source | Endpoint | Notes |
|---|---|---|
| ms.gov.ge/msmap | `GET /core-api/v1/layers-tree/`; `POST /core-api/v1/search/search-by-xy {lrIds,x,y,zoom}`; `POST /core-api/v1/search/unified-search {searchText}`; `GET /layers/layer-meta-info/{id}`, `/lr-ds/`, `/lr-ds/{id}` + `/fields` + `/geometry-types` + `/field-distinct-values?fieldName=`; `POST /search/search-object-by-lr-id-and-obj-pk`, `/search/unified-search-result-geometry` | 709 layers (647 MS_MAPS, 38 UNIVERSAL_INTEGRATION, 17 TBILISI_ARCHITECTURE, 6 EXTERNAL_SYSTEM_WMS, 1 NAPR); <= ~170 layer ids/call/per source; EPSG:4326; construction layers **261644** (Tbilisi, `ARCH_LR_ID=1007`) and **423446** (municipal group 12505); 401 excluded: thematic-maps, layer-groups, layers-tree-nodes, layers, fields/objects-config, lr45degree, msda-apps-clients, apps, data-lib, uni-integration-group, napr-controller, polygon-search endpoints, tbilisi-roads-maintenance, zonal/private parking, attachments |
| geoserver1.ms.gov.ge + geosrv1.tbilisi.gov.ge | WFS `ms_maps_main:msm_z__uni_integration_item_letters` / `msm_z__gis_data_*`; city WFS `cite:ARCHITECTURE_LR` (`ARCH_LR_ID=1007`) | permits / applications of every municipality; CQL axis lat,lon; `client_object_parent_id` = letters case id; Tbilisi city GeoJSON is lat,lon (swapped) and normalised; city permit statuses DOCUMENT_STATUS_ID 1 თანხმობა / 2 უარყოფა / 7 შუალედური, no AR numbers (use TAS search) |
| letters.ms.gov.ge | `POST api.municipal.gov.ge/ms/public/case/applications?page&size`, `/case/{id}/documents`, `/case/{id}/document/{docId}`; `GET /ms/categories/flat?clientId&isDocflow&parentId=` | clientIds single/union/omitted = all (308,208), exact documentNo, sort ASC/DESC only (other filters ignored); categories 52 Tbilisi top-level, children via categoryTemplateId; files `/storage/download/promise/main/{fileId}`; decoded `DOCUMENT_STATUS_*`, `RESULT_TYPE_*`, `CASE_STATUS_*`, `INCOMING_TYPES`; private names/PIDs opt-in only; answerDocumentValues never returned |
| docs.tbilisi.gov.ge/architect | DWR `DocumentManager.getDocsForPublicInfo`; `GET /NewArchitectureResponse?documentId=` | ONLY these + `generateId` + `getNomenklatureCases`; `UserMethods.*` is forbidden (leaks credentials) |
| tbsakrebulo.gov.ge | `index.php?m=501&service2_id=333|330|430`, `m=327&service1_id=247|412` | one page per list; PDFs are scans |
| auction.tbilisi.gov.ge | `Pages/Sold/SoldAuction.aspx`, `Pages/Auctions/Lots.aspx`, `Lot.aspx` | robots `Disallow: /` → single lookups only |
| eauction.ge | `GET /Home/Search/<base64 JSON>/<page>`, `/Home/EntityView/{id}`, `/Home/DownloadFile/?flId=` | `CategoryID` required; final price not public |
| tcsa.gov.ge | `POST /api/GetAllCasePublic`, `GET /api/GetPermitTypeTree`, `/api/GetAllCaseSharedFileByCaseID` | leaf permit types only; agency-issued files only |
| kutaisi.gov.ge | `GET /documents/searchDocument?document_type=&document_mimgebi=&gancxadebis_nomeri=&migebis_tarigi=&page=` | 16 rows/page, no total |
| poti.gov.ge | `GET /wp-json/wp/v2/media?mime_type=application/pdf&search=` | `X-WP-Total` |

Personal data: a private applicant's / owner's / seller's name and personal number only with `include_personal=True`; phones, e-mails, home addresses, identity documents and powers of attorney never.

MCP tools: `ms_map_point_info`, `ms_map_search`, `ms_map_layers`, `ms_map_views`, `ms_map_parcel_geometry`, `ms_map_layer_info`, `ms_map_layer_datasource`, `ms_map_distinct_values`, `ms_map_layer_features`, `ms_map_object_details`, `ms_map_result_geometry`, `ms_application_kinds`, `ms_permits_search`, `ms_application_list`, `ms_application_categories`, `ms_application_get`, `tbilisi_architecture_search`, `tbilisi_architecture_decision`, `tbilisi_architecture_filters`, `tbilisi_council_acts`, `tbilisi_council_sessions`, `tbilisi_property_sold_auctions`, `tbilisi_property_auction_lots`, `tbilisi_property_lot`, `tbilisi_property_documents`, `eauction_search`, `eauction_lot`, `eauction_filters`, `tcsa_permits_search`, `tcsa_object_register`, `tcsa_permit_types`, `tcsa_regions`, `tcsa_case_decisions`, `kutaisi_documents`, `kutaisi_document_types`, `poti_documents` + `kutaisi_council_sessions`/`kutaisi_council_session`.

---

# Business search and directories (`business_common.py`, `business_api.py`, `business_*_api.py`, `business_dossier.py`)

The business layer is a SEARCH / RESEARCH layer for Georgian companies (no CRM writes, no company database): `business_search` fans one question out to **29 sources** in parallel (one
worker per host, one request at a time, >=1.3 s/host pacing, fixed honest UA `OrdoMCP/0.5`), dedupes with union-find, and returns source-attributed records; `business_company` resolves one company by
9-digit ID code, `company_key` or name (+ city); `business_contacts` lists contacts with per-value provenance and probes the company's own site; `business_dossier` aggregates the public-data dossier.
All outputs cite `source_url`; `missing_sources` + `partial` mean "NOT checked", `skipped_sources` means "this source cannot answer this question", `error` is never "no results".

| Group | Source keys | What they give / limits |
|---|---|---|
| Registers | `geostat`, `companyinfo` | Geostat business register (ID code, legal name/form, NACE, size, address, contacts, director; page 1 often all sole proprietors — the adapter advances up to 5 pages and reports `incomplete` if still 0 kept); companyinfo.ge monthly NAPR mirror (name/ID lookup only; individuals excluded) |
| Directories | `yell`, `biznesebi`, `city24`, `madloba`, `infoajara`, `phonebook`, `kompas`, `ibn`, `1020`, `dentos`, `expertclub`, `bia` [opt-in] | yell.ge category+city (978 categories; exact id/name resolved before synonyms; no free-text search — robots disallows search.php; restaurants live in resto.php, not wrapped; detail adds legal name+ID code+all phones); biznesebi.ge `/dzieba` category/city/text 20/page; city24.ge 19 cities + `georgia`, 25 categories, JS-only search (→ `not_applicable`), past-end page empty not false zero; madloba.info Tier 2 page-1-only (robots disallows page/query), city-specific category ids resolved from the city list/breadcrumbs; infoajara.com Adjara JSON API (5 endpoints, query-only searches all 5, 13 municipalities ka/en/ru, validated websites, trailing-comma coords); phonebook.ge NACE × municipality 30/page (9-digit ID, listing website; 11 Tbilisi district slugs mapped to Tbilisi; detail city=locality, region separate); kompas.ge 13 categories × 18 cities page 1 only (site has no pagination); ibn.ge 45 curated categories (no city/address → city queries are `not_applicable`); 1020.ge SSR categories 24/page + `/ajax/get-businesses.php` name/city search + detail (9-digit ID/legal name; 11-digit sole-proprietor codes withheld); dentos.ge dental vertical 230 clinics 24/page + text/address search; `*.dentos.ge` profile subdomains are profiles, never the clinic's own website/domain key; expertclub.ge 67k places 39 cities 30/page path pagination + JSON-LD detail (coords/hours/website; no phone/email/ID; search JS-only); **bia.ge (`business_bia_api.py`) owner-authorized Tier 2 opt-in** (BIA: 28 top categories/1,463 subcategories, ~80k companies; category-wide POST + subcategory GET listings 10/page; anonymous cookie-jar POST search by name/keyword/9-digit ID (GET page 1 too); city filter only in login-gated advanced search → `not_applicable`; detail parses public fields incl. trademarks, legal form, 9-digit ID, registration data, NACE 2004/2016, working hours, products/services, branches/service centres, tender status/history, contacts/socials, description; paid tabs NEVER touched; 2 s pacing, no bulk; `bia_company` adds bounded `extra`, `bia_catalog` taxonomy) |
| Catalogues | `gobatumi`, `tradewithgeorgia`, `compania` [opt-in], `lari` [opt-in], `market` [opt-in] | gobatumi.com Adjara JSON API (24 categories/20 places, ka/en/ru names; short name queries allowed; query+category → `not_applicable`; full description); tradewithgeorgia.com exporters (50 sectors, 12/page, detail contacts + published contact_person; no city filter → `not_applicable`); compania.ge [opt-in ToS] 20/page with ID codes/director/coords (11-digit IE pages never requested; past-end 404 → empty); lari.ge [opt-in Tier 2, ToS republication restriction] SSR category 20/page + `/search/12/<q>` (126 categories, inline contacts, no details); market.ge [opt-in Tier 2] legacy static 57-category catalogue (no search/details/pagination, robots 404, low freshness) |
| Verticals | `doc100`, `medicard`, `korter`, `wine_gov`, `getwine`, `fixup` | 100doc.ge 21 cities / dental-clinic 24/page; medicard.ge `/api/book/businesses` clinics/dental/beauty/fitness (14 categories incl. CLINIC/OTHER labels; towns incl. მესტია/დედოფლისწყარო); korter.ge developers by city; wine.gov.ge 40/page official wineries (9-digit ID, natural persons excluded; e-mail-in-website handled; search pager total_pages); getwine.ge 684 wineries by region; fixup.ge auto services 24 cards (JS-only city shell) |
| Associations | `bag`, `icca`, `eugbc`, `amcham` [all opt-in] | member lists filtered locally by `query` only (city/category → `not_applicable`); eugbc 121 unique; bag `<div>` descriptions; amcham single/double-quoted links |

**Deliberately not wrapped** (`business_sources().not_wrapped` carries exact reasons): `gcci.ge`, `08.ge` (duplicate `*` robots groups + operator intent + named AI crawlers blocked),
`infoshop.ge`, `2gis.ge`, `georgiayp.com` (ToS forbids automated access; emails paid/sign-in), `finfo.ge` (FAQ bans scraping; API paid), `itrade.ge` (tiny, API embeds 11-digit personal numbers),
`statsnet.co` (ToS forbids scraping/AI access), `opencorporates.com` (ToS/API key/403), `kompass.com/z/ge` (DataDome 403 + paid licence), `opensanctions.org` (CC BY-NC, stale snapshot, robots),
`data.gov.ge`, `data.mepa.gov.ge`, `info-tbilisi.com` (expired TLS), `creditinfo.ge`, `dnb.com`, `google.com/maps`, `linkedin.com`. Entries for `08.ge` and `itrade.ge` carry `manual_url`,
`licence_contact` and `access` for manual/licensed follow-up. (`bia.ge` is now the opt-in Tier 2 `bia` business source; `tenders.ge` is opt-in Tier 2 `tenders_ge_*` tools — both carry strong legal/ToS warnings,
are never bulk-scraped, and their paid/login-gated parts remain untouched.)

Tools (8 + 2 BIA): `business_search(category, city, query, sources, limit=25, page=1, refresh)`; `business_company(id_code, company_key, name, city, refresh)`; `business_contacts(id_code, company_key, name, city, website, probe_website=True, refresh)`;
`business_sources()`; `business_dedupe_plan(records=None)`; `business_health(sources=None)`; `business_web_profile(website, refresh)`; `business_dossier(id_code, name, city, company_key, include_procurement, include_permits, include_liens, include_reportal, probe_website, refresh)`;
`bia_company(company_id)` (full public BIA profile + `extra`: trademarks, registration data, status, working hours, products/services, NACE lists, branches/service centres/tender history capped with totals, last_updated, logo, suspended),
`bia_catalog(category_id="", lang="ka")` (28 top categories or a category's subcategories).

- **Category / city resolution:** free text in ka/en/ru (`resolve_category`, `norm_city`); `query_resolved` echoes canonical slugs; unknown category is sent as written and used as a name query where the source
  has no such category; canonical 30 categories and 25 cities (Georgian inflected forms `ბათუმში`/`თბილისში` are recognised; `resolve_category("dental clinic") == "dental"`).
- **Name lookup:** sources are asked for `name_core(name)` (legal forms/generic words dropped); the name as written only as a second try (`query.searched_as`). Cached listing rows join without a request
  (`sources_checked[].via: response_cache`). `ambiguous` + `candidates` = nothing guessed; `similar_candidates` = same-named records NOT merged. Detail pages revealing different non-empty ID codes are never
  merged (`similar_candidates` / `conflicts`).
- **Company key:** pass `company_key` to `business_company` / `business_contacts` / `business_dossier` to get the item back: `id:` = ID lookup; `phone:`/`domain:`/`social:`/`name:<key>|<city>` from the response
  cache; keyless records get `src:<source>:<source_id>` (or no-city `name:<key>|` resolved by scanning cached names); cache loss → `error_code: not_found` → use name+city / website / id_code.
  `business_dedupe_plan` reports `ignored_fields` + `field_aliases_applied` and uses the same merge rules (up to 500 records, pure).
- **Cross-source disagreements:** merged items carry `source_values` = `{field: [{source, source_url, value}]}` for scalar fields whose sources disagree + `differences` (only when they disagree);
  `business_search` exposes `conflicts`; `business_company` (`_one`) adds `source_records` (bounded per-source rows with all fields) so agents can gather each source's version and reconcile them.
  Registers win for legal facts; the business's own listings/site win for contacts.
- **Merging:** union-find over `id`, `phone`, `domain`, `social`, `name+city`; never merges distinct 9-digit ID codes; generic phones/domains (4+ differently named records) are not identity keys; different own
  websites veto a name+city merge (one-typo domains `_near` excepted); `SHARED_HOSTS` (hotel chains) give no `domain:` key; `norm_website` lowercases scheme+host, drops trailing slash, rejects socials/aggregators.
- **Cache:** SQLite TTL under `state_dir()/business_cache.db` (`registry` 30d, `listing` 7d, `detail`/`website` 14d; `ORDO_BUSINESS_CACHE=off`); key = `call|<source>|<method>|<sha256(raw args)>`; only
  complete error-free answers cached; `refresh=true` asks again; cache failure degrades to no cache.
- **Website probe:** SSRF-guarded (`_check_public_url` + `_safe_opener`, refuses non-public hosts/redirects), robots.txt honoured, home page + at most one contact page; cache key includes the full normalized site
  URL (path/query); response headers are passed to `analyze_website_html` for CMS detection; errors go to `missing_sources` (source `website`).
- **Geostat note:** page 1 of category+region results is often all sole-proprietor rows (excluded by policy); the adapter advances up to 5 pages while a page yields 0 kept rows and `has_more`, and reports
  `incomplete: true` / `incomplete_sources` if the budget ends with 0 kept and more pages left.
- **Personal data (hard):** 11-digit numbers are never returned — contiguous and spaced/dashed forms are scrubbed everywhere (`[withheld]` / `id_code_withheld`); sole-proprietor rows are excluded from the business
  layer; contacts are business contacts only with source provenance; `person_find` is separate (name hits `name_only`, only number-mode hits `id_confirmed`).

## Business & person investigation playbook

1. **Discover:** `business_search(category="restaurant", city="batumi", limit=25)` (all default sources fan out in parallel); read `sources_checked`, `skipped_sources`, `missing_sources` + `partial`, `conflicts`.
2. **Resolve:** `business_company(name=…, city=…)`; on `ambiguous`/`similar_candidates` ask or use a candidate's `company_key`/`id_code` — never guess. Prefer `id_code` when known.
3. **Enrich every candidate:** `business_company(company_key=…)` → `source_records`, `source_values`/`differences`; `business_contacts(company_key=…)`; `business_dossier(id_code=… / company_key=…)` (governance,
   accounting/sanctions, procurement, permits, liens, website profile; report `missing_sections`/`partial`).
4. **Cross-check registers:** `registry_company_search` → `registry_company_detail` (entity card, applications, document links — no applicant PII), `companyinfo_company`, `geostat_company`, `reportal_entity` /
   `reportal_sanction_orders`, e-procurement supplier lookups, `registry_liens`, NBG register tools for financial institutions; for persons `person_find` name mode → `candidate_identities` → number mode.
5. **Reconcile & report:** show each disagreeing value with its `source_url` and why you chose one; never merge different ID codes; never attribute `name_only`/`partial_name` matches without evidence; cite
   `source_url`, relay `warning`, list missing/skipped sources; an empty result is not proof of absence, a directory is not an official extract.
6. **Subagents:** if the host supports them, split *independent questions / source families* (e.g. directory/vertical sites vs registers+persons vs procurement/permits) with the same identity and personal-data
   rules, then merge only cited facts. Ordo already parallelises one request per host internally; the prompt `business_investigation` encodes this workflow. The full version of these playbooks lives in
   `AGENTS.md` ("Using Ordo — request routing and investigation playbooks").

## Tender & anti-corruption investigation playbook

`tender_investigation` prompt encodes it: start from the **official** e-procurement record (`procurement_tender_search` → `procurement_tender_get` / `bids` / `results` / `contract` /
`documents` / `bidder_documents` / `qa` / `bid_history`; `procurement_cmr_*` contract modifications, `procurement_con_*` contracts, `procurement_smp_*` small-value, `procurement_plan_*`,
`procurement_org_find` / `_profile`, `procurement_guidance`); add Tier 2 analytics (`tendermonitor_search` with `risk_flags`/`sort="tender.flagsCount"`, `tendermonitor_tender`,
`tendermonitor_organization` — verify against the official record, never bulk); due-diligence winners/bidders/procurers via `registry_company_search` + `registry_company_detail`,
`companyinfo_company`/`companyinfo_person`/`companyinfo_people_search`, `geostat_company`, `reportal_entity` + `reportal_sanction_orders`, `registry_liens`, `registry_movable_pledges`,
`registry_procurement_list/search/get` (black/white lists), `rs_status_lists`, `insolvency_search`, `court_search_decisions`/`supreme_*`, `business_contacts`; people via `person_find`
(name mode → `candidate_identities` → number mode), `asset_declaration_*`, `political_finance_*`, `parliament_*`. Test the red-flag list explicitly (single/few bidders, near-identical bids,
large price decrease, amendments growing value, simplified/small-value/direct awards, repeat winners, newly registered or under-sized suppliers, shared directors/owners/phones/addresses/websites,
blacklist/warning/whitelist, sanctions, missing bidder documents, result/contract/payment mismatch, CON consortium/subcontractors) and report each as present / absent / unknown with `source_url`
— never an unsupported allegation. **tenders.ge** (private/corporate tenders) is an owner-authorized **Tier 2 opt-in** wrapper: `tenders_ge_search(query, tag, buyer, status, tender_type, cpv, announcement_date, deadline_date, page=1)` (GET only,
50/page, exact dates only — ranges rejected, no bulk loop, no unsupported city/region/value/sort), `tenders_ge_get(tender_id, lang="ka", include_description=True, include_attachments=True, max_description_chars=20000)`
(detail; winner/bids/prices remain login-gated and are never bypassed; attachments/archive are link-only), `tenders_ge_org(alias, keyword="", page=1)` (selected company/group pages only). Every result/error carries
the ToS warning (`opt_in: true`, `tier: 2`); ToS forbids copying/reproducing/reuse without the publisher + Tenders.ge administration's agreement — use sparingly for public-interest research, cite `source_url`,
contact `info@tenders.ge`, +995 322 47 88 77 for licensed/API permission. Before concluding, screen every bidder/winner/procurer via `sanctions_screen` / `sanctions_debarment_check` and cross-check the
company/ownership/budget/SOE angle in the Anti-corruption section below. `tender_investigation` prompt encodes the red-flag workflow; `AGENTS.md` has both full playbooks.

# Anti-corruption, public money & integrity sources

- **Sanctions/debarment screening (`sanctions_api.py`, 4 tools):** `sanctions_screen(name, id_code, first_name, last_name, nationality, birth_date, lists, limit=50, refresh=False)` covers
  **OFAC SDN** (XML), **UK FCDO/OFSI** CSV, **EU consolidated** CSV, **UN Security Council** XML, **World Bank** ineligible firms JSON, **EBRD** ineligible entities CSV, **IDB** sanctioned firms CKAN JSON;
  `sanctions_debarment_check(name, id_code, limit, refresh)` covers MDB lists + cross-debarment groups; `sanctions_list_status()` shows cache dates/counts/TTL (no network); `sanctions_refresh(lists)` forces
  conditional downloads. Files cached under `state_dir()/sanctions` (TTL 24 h; large UK/EU/OFAC 30–50 MB on first use — check status first, prefer `lists=[...]`). Hits: `name_only` candidates vs
  `id_confirmed` (exact 9-digit registration code); 11-digit numbers scrubbed; individual addresses reduced; `lists_failed` reported per list; firm/entity hits carry programs, dates, active/indefinite,
  reason/grounds excerpt, source_url/source_date; cross-debarment flags when the same normalized name hits ≥2 MDB lists. Excluded/restricted not wrapped: OpenSanctions (CC BY-NC/key/robots), OCCRP
  Aleph (robots Disallow /, sign-in), ADB (MSAL login + Cloudflare), UNGM (401 key), EU EDES (429/restricted), DFAT (unreachable), UK Companies House (free key), ICIJ Offshore Leaks bulk (73 MB zip/1 GB db),
  AfDB/SECO/Canada optional not implemented, GeorgiLeaks/PII leaks not a structured source.
- **Foreign influence / enforcement / media registers (`anticorruption_registers_api.py`, 8 tools):** `fitr_entities(legal_number, legal_name, legal_form, page)` / `fitr_applications(app_id, reg_num,
  date_from, date_to, page)` / `fitr_entity(entity_id, roa, with_text=False)` / `fitr_application(app_id, roa, with_text=False)` / `fitr_attachment_text(url, max_pages)` — Foreign Influence Subjects
  Registry (398 entities/467 applications live; 8/page; cookie-jar POST filtered pagination; per-row `roa` tokens; annex PDFs bs.napr.gov.ge links only, explicit single fetch only; entities are legal
  persons but documents may name natural persons). `nbe_public_notices(page, locale)` — NBE public notices **metadata only** (~6,877, 10/page; PDFs contain debtor full name/home address/11-digit personal
  number and are NEVER auto-fetched/parsed). `comcom_registry_licences(lic_type, page, filters)` + `comcom_registry_seizures(page)` — Communications Commission public licence/seizure registry
  (20 rows/page, WebForms postback state preserved, 10 min cache; `/Organisation.aspx` and other tabs are compromised cloaked spam → never requested/blocklisted; 11-digit numbers withheld).
- **Public budgets (`fiscal_budget_api.py`, 8 tools):** `fiscal_dataset_info()`, `fiscal_national_expenditure(year, category, limit, offset)`, `fiscal_ministries(year, query, programme, limit, offset)`,
  `fiscal_municipal_expenditure(entity, year, category, functional_code, basis, limit, offset)` — fiscal.ge open data **CC BY 4.0** (state annual 2004–2026 incl. 2026 approved plan; 64 municipalities 2015–2025;
  no monthly/quarterly/projects/beneficiaries; exclusions 05/42/43/46/64; totals before pagination; attribute fiscal.ge). `mof_municipal_budget_list()` → `mof_municipal_budget(municipality|url)` (71 official
  XLSX, 2016–2026 actual/plan incl. subsidies/capital/liabilities; one workbook per call; 20 MB cap; unit/unit_verified flags; Georgian sheet labels; deduped links), `mof_functional_budget_list()` →
  `mof_functional_budget(year|url)` (6 annual files 2020–2025; explicit thousand GEL). Local council acts: `matsne_search(doc_type="თვითმმართველობის დადგენილება|გადაწყვეტილება", issuer="ბათუმის"…)`
  verified for Batumi/Kutaisi 2026 budgets+amendments (no new wrapper). `kutaisi_council_sessions(page)` / `kutaisi_council_session(session_id)` (19 pages; agenda + host-locked PDF links); `kutaisi_documents`.
- **SOEs, subsidies, SAO (`public_money_registers_api.py` + extensions, 8 new tools):** `nasp_soe_list(query, status, has_board, limit)` + `nasp_soe_sources()` — NASP state-shareholding enterprises
  (92 live: 9-digit ID code, raw+normalized state share with ambiguity flag, activity, address, board yes/no 15/77, operating 71/21; Google XLSX export cached 1 h, link-out fallback); `rda_cooperatives(query,
  region, municipality, status, limit)` — RDA 287 agricultural cooperatives (sparse-cell-safe XLSX; chairperson personal-data warning; test-mode banner); `innovation_status_companies(query, status)` +
  `innovation_status_company(awarded_id)` — 21 status awardees, no amounts (Cloudflare reference-use Content-Signal); `sao_annual_reports(page, query)` — SAO annual activity reports 2016–2025 PDFs (10/page +
  bounded query scan 1–10 pages). `rda`/`nasp`/`innovation` are Tier 2 opt-in with warnings. `insolvency_get(doc_id, instance_id, with_text=False, max_chars=6000)` (detail + attachment links; optional bounded
  PDF text ≤2 attachments; participants names only) extends `insolvency_search` (`doc_id`/`instance_id` already in list items). `asset_declaration_*` now returns `error_code="blocked"` on the portal WAF
  page (do not retry/bypass; IDFI yearly XLSX 2017–2024 + FOI fallback documented; still 5 s pacing/crawl-delay).
- **companyinfo.ge (7 tools + adapter/dossier fields):** `companyinfo_company_search` now takes name, id_code, status (23 live statuses pass-through; aliases), page, address, email, legal_form ('1'..'10'),
  registered_after/before (YYYY-MM-DD) — any filter-only combination works; `companyinfo_people_search(name (single word ok), id_number, page, address, nationality)` adds comp_count/legal_form/company_id
  (home address never returned); `companyinfo_lookup(query, kind='company'|'person')` typeahead (person id_number 11-digit withheld); `companyinfo_graph(company_ids, person_ids, level=1..4, max_nodes=200,
  max_edges=500, include_flags=True)` merges up to 5+5 seed relationship graphs + `/graph-card-flags` badges; `companyinfo_meta(include_countries)` metadata freshness + 268 countries; `companyinfo_company`
  adds beneficiaries (state-programme — NOT beneficial owners), manufactured_in_georgia, privatization/direct_privatization counts+lists, financial report `file_id`/`pdf_url` (`/reportal/` allowed;
  `/uploads/` robots-disallowed and scrubbed), row-level nationality/sanctions/declarations; `companyinfo_person` adds person_legal_form/company_id + extended flags. The site's `/ka/dbs` download shelf
  (13 Excel/ZIP files: declarations, privatizations, permits, agro beneficiaries, Produce in Georgia, mining licences, political donors, government orders, procurement black/warning lists) is **not wrapped**
  — static bulk historical files, some with personal data, no API.
- **Scheme → source matrix** (also in `AGENTS.md`): procurement flags/amendments/private tenders → `procurement_*` + `tendermonitor_*` + `tenders_ge_*` (opt-in); debarred/sanctioned suppliers →
  `sanctions_screen`/`sanctions_debarment_check` + `registry_procurement_list` + `companyinfo_*` + `registry_company_detail`; hidden owners/PEP links → `companyinfo_graph`/`lookup`/`company`/`person` +
  `registry_company_participations` + `registry_liens`/`movable_pledges` + `person_find` + `asset_declaration_*` + `political_finance_*`; party capture → `political_finance_*` + `parliament_*` +
  `fitr_*`/`fara_search`; subsidies/SOE/municipal budgets → `fiscal_*` + `mof_*` + `nasp_soe_list` + `rda_cooperatives` + `innovation_status_*` + `sao_*` + `kutaisi_council_*` + Matsne municipal acts
  joined by 9-digit IDs to `companyinfo_*`/`procurement_*`/`business_dossier`; asset hiding/enforcement → `insolvency_search`/`insolvency_get`, `nbe_public_notices` (metadata only), liens/pledges/property,
  `eauction_*`; media/regulatory capture → `comcom_registry_licences`/`seizures` + `comcom_*` + `fitr_*` + `companyinfo_graph`. Cite `source_url`+`source_date`, show conflicting values, mark missing/blocked as
  not-verified, 11-digit numbers withheld, never attribute `name_only` hits.

---

# MCP server (`mcp_server.py`)

**326 tools** (incl. 326 total: 21 matsne, 8 court + 3 insolvency, 10 supreme [6 + 4 supreme_practice], 3 constitutional, 3 echr, 4 parliament, 2 verify + research_article, 5 deadline, 3 fee, 2 pdf, 29 registry, 7 saras, 15 reportal, 29 procurement + 3 drc + 3 construction_prices + 3 tendermonitor + 3 tenders_ge, 8 fiscal/MOF budget + 6 public money + 4 sanctions + 5 fitr + 1 nbe + 2 comcom registry, 2 tbilisi_complaint, 4 msda, 5 ms_calendar, 11 ms_infrastructure, 3 ms_idea, 11 ms_map + ms_permits_search + 4 ms_application, 3 tbilisi_architecture, 2 tbilisi_council, 4 tbilisi_property, 3 eauction, 5 tcsa, 4 kutaisi + 2 kutaisi_council, 1 poti, 7 companyinfo,
5 geostat, 4 ip, 4 tax, 3 rs, 2 competition, 2 ombudsman, 2 procurement_dispute, 1 bar_ethics, 4 comcom, 10 nbg, 2 gnerc, 2 hcoj, 1 csb, 8 pdp, 5 sao, 3 asset_declaration, 6 political_finance, 1 fara, 1 person_find, 8 business + 2 bia),
**5 prompts** (`legal_memo`, `case_analysis`, `law_change_review`, `business_investigation`, `tender_investigation`; they share `_RULES`) and **6 resources** (`matsne://today` + templates `matsne://document/{doc_id}`, `court://decision/{decision_document_id}/{instance_id}`,
`supreme://case/{case_id}/{palata}`, `constitutional://act/{legal_id}`, `echr://case/{itemid}`). Server instructions and `_RULES` tell agents: sources with URLs; apply the law as of the facts; check status; weigh by
`authority_level`; verify every quote (`mismatch` / `partial` / `not_found` = do not use); an error is never "no results"; deadlines and fees never from memory; registry data is reference only and a name match is not an
identity match; declarations sparingly; check the Constitutional Court and ECHR; dates `DD/MM/YYYY`.

Run: `uv run mcp_server.py` (stdio). Files: `SKILL.md` (this file), `AGENTS.md` (instructions for agents working on the repo), `README.md`.
