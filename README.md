<h1 align="center">Ordo</h1>

<p align="center">
  <strong><em>Ordo ab chao</em> — order out of legal chaos</strong><br>
  <em>წესრიგი სამართლის ქაოსიდან: კანონმდებლობა, სასამართლოები, ECHR, რეესტრები და სახელმწიფო ორგანოები — ნებისმიერი AI ასისტენტიდან</em><br>
  <sub>Georgian public-data research MCP server · legislation · courts · ECHR · parliament · regulators · registries · procurement · anti-corruption · budgets · municipal platforms · deadlines & fees</sub>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/MCP-326%20tools-6E56CF?style=for-the-badge" alt="326 MCP tools">
  <img src="https://img.shields.io/badge/tests-1096%20passing-2F855A?style=for-the-badge" alt="1096 offline tests">
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/MCP-1.x-6E56CF?style=for-the-badge" alt="MCP 1.x">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-007EC6?style=for-the-badge" alt="MIT License"></a>
</p>

<p align="center">
  <a href="#one-click-setup--copy-this-to-claude">Quick start</a> ·
  <a href="#ქართულად">ქართულად</a> ·
  <a href="#english">English</a> ·
  <a href="#platforms--sources-at-a-glance">Platforms &amp; sources</a> ·
  <a href="#tools-326">Tools (326)</a> ·
  <a href="#quick-install">Install</a> ·
  <a href="#development-and-tests">Tests</a>
</p>

<p align="center"><strong><code>შექმნილია სიყვარულით ბათუმიდან, საქართველო — Made with love from Batumi, Georgia</code></strong></p>

> **Research aid, not legal advice.** Every result carries its `source_url`; an `error` means “not checked” — never “nothing exists”. Verify against the official document before relying on it.

---

## როგორ მუშაობს — How it works

```text
AI assistant / agent ── MCP (stdio) ──▶ Ordo · 326 tools · 5 prompts · 6 resources
                                          ├─ live public official sources (polite pacing + cache)
                                          ├─ no CAPTCHA / login / WAF bypass
                                          └─ structured JSON: source_url · warning · authority_level
```

**ბათუმიდან — მთელ საქართველოზე.** Ordo აერთიანებს საჯარო სამართლებრივ და სახელმწიფო მონაცემებს ერთ MCP სერვერში და აძლევს AI ასისტენტს წყაროს მითითებით მუშაობის, შეცდომის გამჭვირვალედ წარმოჩენისა და პირადი მონაცემების დაცვის წესებს.

### Platforms & sources at a glance

| Direction | What you can research | Representative tools |
|---|---|---|
| **Legislation & Parliament** | matsne.gov.ge laws with historical versions, article-level changes, draft bills, Parliament packages | `matsne_*`, `parliament_*` |
| **Courts & ECHR** | common courts, Supreme Court (cassation + Grand Chamber), Constitutional Court, ECHR / HUDOC, insolvency, court notices, hearings | `court_*`, `insolvency_*`, `supreme_*`, `constitutional_*`, `echr_*` |
| **Public procurement & anti-corruption** | tenders, bids, contracts, payments, simplified purchases, plans, CPV, risk analytics, sanctions/debarment, asset declarations, party finance, foreign-influence registry | `procurement_*`, `tendermonitor_*`, `tenders_ge_*`, `sanctions_*`, `asset_declaration_*`, `political_finance_*`, `fitr_*` |
| **Public money & regulators** | state/SOE budgets, municipal budgets, subsidies, State Audit Office, NBG, SARAS/reportal, GNERC, ComCom, Public Defender | `fiscal_*`, `mof_*`, `nasp_soe_*`, `rda_cooperatives`, `sao_*`, `reportal_*`, `nbg_*`, `saras_*` |
| **Registries, companies & business** | company registry, companyinfo.ge graph, Geostat, liens, pledges, property, auditors, notaries, business directories (29 sources) | `registry_*`, `companyinfo_*`, `geostat_*`, `business_*`, `person_find` |
| **Municipal & construction** | MS MAPS layers, parcel geometry, issued construction permits (Tbilisi + municipalities), letters.ms.gov.ge applications, MS Infrastructure works, Tbilisi Architecture Service, auctions | `ms_map_*`, `ms_permits_search`, `ms_application_*`, `ms_infrastructure_*`, `tbilisi_architecture_*`, `eauction_*` |
| **Research tools** | citation verification, PDF text search, deadline/state-fee calculators, multi-source investigation prompts | `verify_citation`, `pdf_*`, `deadline_*`, `fee_*` |

### Highlights

- **326 tools · 5 prompts · 6 resources** across dozens of official Georgian public sources.
- **Construction permits:** parcel geometry → permit polygons intersecting the parcel (Tbilisi Architecture Service + municipal LETTERS layers), not just a point lookup.
- **Anti-corruption stack:** procurement red flags, sanctions/debarment screening, budgets, SOEs/subsidies, party finance, foreign influence and media licences in one place.
- **Evidence-first by design:** every result cites its URL, distinguishes `error` from “no results”, and marks personal-data matches `name_only` vs `id_confirmed`.
- **1096 offline tests** run without network; live smoke checks scripted per wrapper.

---

## One-click setup — copy this to Claude

> **Non-technical?** Copy the box below, paste it to Claude or any AI assistant, and it will walk you through download, install, configuration and a test.

<pre>
I want to use Ordo — the Georgian legal research MCP server — from https://github.com/sitechfromgeorgia/ordo-mcp

Please help me set it up. Here's what I need you to do:

1. Check if Python 3.10+ is installed — if not, tell me to download it from https://www.python.org/downloads/
2. Check if `uv` is installed — if not:
   - Windows (PowerShell): `powershell -c "irm https://astral.sh/uv/install.ps1 | iex"`
   - Mac/Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`
3. Download the project:
   - If git is installed: `git clone https://github.com/sitechfromgeorgia/ordo-mcp`
   - Otherwise: download the ZIP from the GitHub page and extract it
4. Navigate to the project folder and run: `uv run mcp_server.py`
5. Tell me the full folder path so I can configure Claude Desktop
6. Tell me to:
   - Open Claude Desktop → Settings → Developer → Edit Config
   - Add this (replace PATH with my actual folder path):
```json
{
  "mcpServers": {
    "ordo": {
      "command": "uv",
      "args": ["--directory", "PATH", "run", "mcp_server.py"]
    }
  }
}
```
7. Restart Claude Desktop and verify the tools icon appears

Please walk me through each step and check as we go.
</pre>

---

## ქართულად

**Ordo** (ლათ. „წესრიგი“) არის **MCP (Model Context Protocol) სერვერი**, რომელიც AI ასისტენტს (Claude Desktop, VS Code, Cursor, Windsurf) აძლევს საშუალებას, ერთ სივრცეში მოძებნოს, წაიკითხოს და გადაამოწმოს ქართული სამართლის წყაროები: [matsne.gov.ge](https://matsne.gov.ge)-ის კანონმდებლობა რედაქციებით, საერთო სასამართლოების, უზენაესისა და საკონსტიტუციო სასამართლოს პრაქტიკა, ECHR (HUDOC), პარლამენტის კანონპროექტები, ადმინისტრაციული ორგანოები და მარეგულირებლები, სახელმწიფო აუდიტის სამსახური და პერსონალურ მონაცემთა დაცვის სამსახური, ანტიკორუფციული რეესტრები, საქპატენტი, საჯარო რეესტრები, სასამართლო შეტყობინებები და გადახდისუუნარობის საქმეები. ასევე — საპროცესო ვადებისა და სახელმწიფო ბაჟის გამოთვლა კანონის ცოცხალი ტექსტიდან და ციტატების გადამოწმება.

**ახალი მიმართულებები (არა მხოლოდ იურისტებისთვის — ანალიტიკოსებისა და მკვლევრებისთვისაც):** სახელმწიფო შესყიდვები (ტენდერები, პრეტენდენტები, ხელშეკრულებები და ფაქტობრივი გადახდები, გამარტივებული შესყიდვები, სააგენტოსთან შეთანხმების მოთხოვნები, წლიური გეგმები, CPV, სამშენებლო ფასების პორტალი, დავების საბჭოს ბიბლიოთეკა), ბუღალტრული აღრიცხვისა და აუდიტის ზედამხედველობა (saras.gov.ge: საჯარო გამოქვეყნებები, აუდიტორები, სერტიფიცირებული ბუღალტრები, AML რეესტრები, კითხვა-პასუხი, დოკუმენტები; reportal.ge: სანქციების ბრძანებები, ანგარიშვალდებული სუბიექტები, აუდიტი და ჯგუფის სტრუქტურა, სდპ-ების სია, სტატისტიკა, ზომის კატეგორიის კალკულატორი ცოცხალი კანონიდან) და მუნიციპალური პლატფორმები (თბილისის ადმინისტრაციულ საჩივრებზე გადაწყვეტილებები, ინფრასტრუქტურული სამუშაოები, პეტიციები, ღონისძიებების კალენდარი, msda.ge) — მუნიციპალიტეტის მიხედვით ძიებით.

**ინსტრუმენტების სრული სია** (326 ინსტრუმენტი, 5 შაბლონი, 6 რესურსი) იხილეთ ქვემოთ, ინგლისურ ნაწილში. მნიშვნელოვანი პრინციპები:

- ყოველ სასამართლო/ორგანოს შედეგს აქვს `authority_level` (7 ECHR → 6 საკონსტიტუციო → 5 უზენაესის დიდი პალატა → 4 უზენაესი → 3 სააპელაციო → 2 პირველი ინსტანცია → 1 ადმინისტრაციული ორგანოები და რეესტრები).
- **შეცდომა არ ნიშნავს „შედეგი არ არის“.** ინსტრუმენტები ცალკე აბრუნებენ `error`-ს; AI-მ უნდა თქვას, რა ვერ შესრულდა.
- ვადები და ბაჟი **არასდროს მეხსიერებიდან** — მხოლოდ `deadline_*` და `fee_*` ინსტრუმენტებით, გაფრთხილებით.
- პერსონალური მონაცემები (რეესტრები, სასამართლო შეტყობინებები, დეკლარაციები, შემოწირულობები): სახელის დამთხვევა არ არის პიროვნების იდენტიფიკაცია — მხოლოდ `id_confirmed` ჩანაწერი შეიძლება მიეწეროს პირს.
- არ არის მოცემული CAPTCHA-თი დაცული ან ავტორიზაციის მომთხოვნი წყაროები (ერთადერთი გამონაკლისი — მომხმარებლის საკუთარი მაცნეს ანგარიში, იხ. ქვემოთ).
- **„კანონი შეიცვალა — რა შეიცვალა?“** — `matsne_law_changes`: ერთი გამოძახებით აბრუნებს პერიოდში მიღებულ ცვლილების აქტებს, შეცვლილ მუხლებს, განსხვავებას და ახალ რედაქციას.
- **ერთი მუხლის მიმდინარე რედაქცია გამოწერის გარეშე (არაოფიციალური)** — `matsne_reconstruct_article`: ფასიანი კანონქვემდებარე აქტისთვის აბრუნებს მუხლის პირველად ტექსტს, ამ მუხლის შემცვლელ ყველა დანაწესს ცვლილების აქტებიდან (სიტყვასიტყვით, ქრონოლოგიურად) და პროგრამულად აღდგენილ ტექსტს, რომელშიც მხოლოდ ცალსახად შესრულებადი ცვლილებებია ასახული (მუხლის / პუნქტის / ქვეპუნქტის ახალი რედაქცია, დამატება, ამოღება; სიტყვების შეცვლა, თუ სიტყვები ერთხელ გვხვდება). თითოეულ დანაწესს აქვს სტატუსი, მთელ შედეგს — სანდოობა (`high` მხოლოდ მაშინ, როცა ყველა დანაწესი აისახა). ამოქმედების ვადები ციტირდება, მაგრამ არ ფასდება; ოფიციალური კონსოლიდირებული ვერსია უპირატესია. დიდი აქტი (მაგ. 402 ცვლილება) რამდენიმე გამოძახებით ინდექსირდება და ინახება მომხმარებლის საქაღალდეში — მეორედ აღარ იტვირთება. შედარდა მაცნეს ფასიან კონსოლიდირებულ ტექსტთან (№257 დადგენილება და №996 ბრძანება — 402 ცვლილებით) და კანონებთან: `high` სანდოობით აღდგენილ არცერთ მუხლში შინაარსობრივი სხვაობა არ აღმოჩნდა (განსხვავება მხოლოდ სასვენ ნიშნებში, ჰარებში ან მაცნეს მიერ თავად გასწორებულ კორექტურულ შეცდომებში იყო); `partial` შედეგი ასახელებს, რომელი დანაწესი ვერ აისახა.
- **მაცნეს ფასიანი გამოწერა (არასავალდებულო).** კანონებისა და კოდექსების კონსოლიდირებული ტექსტი ყველასთვის ღიაა. **კანონქვემდებარე აქტების** (ბრძანება, დადგენილება) კონსოლიდირებული ვერსია მაცნეზე ფასიანია: გამოწერის გარეშე მაცნე აბრუნებს აქტის **პირველად ტექსტს**, და Ordo ამას ნიშნავს (`paywalled: true` + გაფრთხილება), ხოლო ცვლილებებს ცვლილების აქტების ტექსტით აჩვენებს. თუ გაქვთ **საკუთარი** ფასიანი ანგარიში, **უმარტივესი გზა — შესვლის ფანჯარა**: როცა Ordo ფასიან აქტს წააწყდება, აგენტი შემოგთავაზებთ ფასიანი რეჟიმის ჩართვას; თანხმობის შემდეგ თქვენს ეკრანზე გაიხსნება matsne.gov.ge-ს პატარა შესვლის ფორმა (`matsne_login_window`). მომხმარებელს და პაროლს **ამ ფანჯარაში** შეიყვანთ — ჩატში არასდროს. წარმატების შემდეგ ფანჯარა 10 წამში თავად იხურება. თუ მონიშნავთ „დაიმახსოვრე პაროლი“, პაროლი შეინახება Windows Credential Manager-ში (Windows-ის დაშიფრული საცავი, მხოლოდ თქვენი მომხმარებლისთვის) და როცა მაცნე სესიას დახურავს, სერვერი თავად შევა ხელახლა — ფანჯრის გარეშე; `--logout` მას შლის. მონიშვნის გარეშე პაროლი არსად ინახება; ინახება მხოლოდ სესია მომხმარებლის საქაღალდეში (`%APPDATA%\ordo-mcp\matsne_session.json`, რეპოზიტორიის გარეთ) და სერვერი მას გადატვირთვის გარეშე იყენებს. ჯერ გამოდით matsne.gov.ge-დან ბრაუზერში. ეს ფაილი, სანამ სესია ცოცხალია, **პაროლის ტოლფასია** — არავის გაუზიაროთ. როცა მაცნე სესიას დახურავს, აგენტი ფანჯარას ხელახლა შემოგთავაზებთ. **ალტერნატივები:** (1) MCP კლიენტის კონფიგურაციაში `MATSNE_USERNAME` და `MATSNE_PASSWORD` (იხ. „Paid matsne account“ ქვემოთ) — სერვერი თავად შედის, მაგრამ პაროლი იმ ფაილში ღია ტექსტადაა, ამიტომ მაცნესთვის ცალკე პაროლი გამოიყენეთ; (2) ტერმინალში `uv --directory <Ordo-ს საქაღალდე> run python matsne_api.py --login` (გასვლა: `--logout`). პაროლი არასდროს იწერება ჩატში, ლოგში ან პასუხში. ანგარიში პერსონალურია: ყველა მომხმარებელი საკუთარს იყენებს.

ინსტალაცია — იხ. „Install" ქვემოთ (`uv run mcp_server.py`; Claude Desktop-ის კონფიგურაცია იგივეა).

---

## English

### What is this?

**Ordo** (Latin *order*) is an **MCP server** that gives AI assistants one place to research Georgian law and public data — for lawyers, analysts and researchers alike: [matsne.gov.ge](https://matsne.gov.ge) legislation with historical versions, common courts, the Supreme Court, the Constitutional Court and the ECHR, Parliament bills, administrative bodies and regulators, the State Audit Office and Personal Data Protection Service, anti-corruption registers, Sakpatenti, public registries, court notices and insolvency filings, accounting / audit supervision (SARAS and reportal.ge), public procurement (tenders, bids, contracts and payments, simplified purchases, plans, reference prices), municipal platforms (Tbilisi complaint decisions, infrastructure works, petitions, event calendar) and Georgian business directories — plus deadline, court-fee and enterprise size-category calculation from the live norms and quote verification. It exposes **263 tools, 3 prompts and 6 resources**.

All data comes from public pages and undocumented endpoints of the official sites; there is no affiliation with any of them. Sources that sit behind a CAPTCHA, a login or a bot challenge are deliberately not wrapped. Results are research aids, not legal advice: verify against the official source before relying on them.

How the tools behave:

- Every court / body result carries `authority_level` (7 ECHR, 6 Constitutional Court, 5 Supreme Court Grand Chamber, 4 Supreme Court, 3 appeals, 2 first instance, 1 administrative bodies, regulators and public registers).
- A tool `error` (rate limit, block, layout change, unreadable PDF) is never "no results".
- Deadlines and state fees are computed from the live text of the law (quoted, with a warning) and never come from stored numbers.
- Person data: a name match is not an identity match. Registry-type tools tag hits `id_confirmed` or `name_only`, and every such result carries a personal-data warning.

### Tools (326)

#### Legislation — matsne.gov.ge (21)

| Tool | Purpose |
|---|---|
| `matsne_suggest` | Fast title lookup (autocomplete, up to 50) |
| `matsne_search` | Search with filters: title / full text, status, signing and publication dates, type, issuer, subject label, sort, paging |
| `matsne_get_document` | Document metadata + paged text; optional tree, comments, back-references, amendments; any historical version |
| `matsne_get_article` | One article by citation (optional part), as in force on a given date; amendment notes; pending-amendment warning; English translation |
| `matsne_list_articles` | Table of contents: every article key, label and heading |
| `matsne_get_articles` | Several articles of one law in one call (list or range, max 30) |
| `matsne_list_versions` | All consolidated versions and the amending acts |
| `matsne_compare_versions` | Article-level diff between two versions |
| `matsne_law_changes` | "The act was amended — what changed?" in one call: amending acts in a period + per-article diff and new wording (or the amending acts' text when the consolidated version is paid) |
| `matsne_reconstruct_article` | Current wording of ONE article of a paywalled subordinate act without a subscription: original text + every amending-act instruction touching it (verbatim) + an UNOFFICIAL reconstructed text with per-instruction status and a confidence level; a law returns its real consolidated article |
| `matsne_account_status` | Whether the server is signed in with the user's own (paid) matsne account |
| `matsne_login_window` | Opens a matsne.gov.ge sign-in form on the user's screen (paid mode without a terminal; the password is typed only there, only the session is saved) |
| `matsne_check_status` | In force or not, expiry, latest amendments |
| `matsne_get_tree` | Structure tree (chapters, articles, anchors) |
| `matsne_get_back_references` | Documents citing an act or one of its parts |
| `matsne_get_comments` | Visitor comments (unmoderated, never authoritative) |
| `matsne_get_linked` | Low-level fragment endpoint (not for citation) |
| `matsne_search_by_keyword` | Quick title lookup, in-force only by default |
| `matsne_has_today` | Whether anything was published today (Georgia time) |
| `matsne_today_documents` | Documents published today |
| `matsne_published` | Everything published between two dates |

#### Courts (22)

| Tool | Purpose |
|---|---|
| `court_search_decisions` | Common-court decisions (ecd.court.ge, only 2018-01 to 2020-04) |
| `court_search_article` | Common-court decisions citing one article |
| `court_get_decision` | Full text of a common-court decision |
| `court_classifiers` | Courts, categories, litigation types and other filter dictionaries |
| `court_verify_act` | Verify a court act by barcode + case number |
| `court_notices_search` | Court notices served by publication (CPC art. 78), by party name, case number or dates |
| `court_notice_types` | Notice type codes |
| `court_hearings_search` | Tbilisi City Court hearing schedule by party or judge name |
| `insolvency_search` | Insolvency filings (ecourt.ge) by party, case number, dates, court |
| `insolvency_get` | One insolvency filing in full: participants (names only), published attachments; optional bounded PDF text for at most 2 attachments |
| `insolvency_courts` | Court codes for the insolvency search |
| `supreme_search` | Supreme Court cassation decisions |
| `supreme_get_case` | Full text of a cassation decision |
| `supreme_classifiers` | Result and appeal-type codes |
| `supreme_case_categories` | Category / kind codes |
| `supreme_grand_chamber` | Grand Chamber decisions and compiled norm interpretations (binding) |
| `supreme_hearing_schedule` | Supreme Court published oral-hearing schedule |
| `constitutional_search_acts` | Constitutional Court acts (name, number, full text, judge / collegium / defendant / result filters) |
| `constitutional_get_act` | Full text of a Constitutional Court act with citation string and source file |
| `constitutional_filters` | Option lists for the Constitutional Court filters |
| `echr_search` | ECHR case law (HUDOC), incl. Georgian translations |
| `echr_get_case` | Full text of an ECHR decision |

The Supreme Court (supremecourt.ge) allows 10 requests per minute and bans bots; the server paces itself and reports `rate_limited` / `blocked_for_bot_activity` errors instead of working around them.

#### Parliament (4)

| Tool | Purpose |
|---|---|
| `parliament_search_bills` | Bills, newest first (query stemming, type, date, initiator, number, pending-only filters) |
| `parliament_get_bill` | Full legislative history: stages, votes, committees, files |
| `parliament_package_bills` | All bills of one legislative package |
| `parliament_bill_types` | Bill type ids |

#### Research, citation checks, ECHR execution, Supreme Court analytics, PDFs (10)

| Tool | Purpose |
|---|---|
| `verify_citation` | Does a quote really appear in the cited source? Verdicts `exact`, `close`, `mismatch`, `partial`, `not_found` |
| `verify_citations` | Up to 20 quotes against one source in one call |
| `research_article` | One law article plus the practice citing it (Constitutional Court, Supreme Court, ecd), verified and ranked by authority |
| `echr_execution_status` | Execution status of ECHR judgments against Georgia (HUDOC-EXEC) |
| `supreme_practice_categories` | Supreme Court analytics categories |
| `supreme_practice_list` | Materials of one category (generalizations, recommendations, explanations, decision collections, journal) |
| `supreme_practice_search` | Search titles across the analytics categories |
| `supreme_practice_get` | Open one material or verify a PDF link |
| `pdf_get_text` | Extract text from a PDF (legacy Georgian fonts repaired; scanned and unreadable PDFs flagged) |
| `pdf_search` | Find a phrase in a PDF with page numbers |

#### Deadlines and state fees (8)

| Tool | Purpose |
|---|---|
| `deadline_list_procedures` | The 30 procedural-deadline types and their source articles |
| `deadline_get_rule` | Live text of the norm that sets a deadline |
| `deadline_calculate` | Last day of a procedural term from the live norm and holiday rules |
| `deadline_calculate_custom` | Any other period under a chosen counting regime |
| `deadline_holidays` | Public holidays of a year read from the Labour Code |
| `fee_list_types` | Court state-fee types |
| `fee_get_rule` | Live text of the CPC art. 39 sub-point for a fee type |
| `fee_calculate` | State fee in GEL from the live norm |

#### Administrative bodies (13)

| Tool | Purpose |
|---|---|
| `tax_dispute_search` | Ministry of Finance Dispute Resolution Council decisions |
| `tax_dispute_get` | Full text of one council decision |
| `rs_dispute_search` | Revenue Service dispute-council orders |
| `rs_dispute_get` | Full text of one order |
| `tax_guidance_search` | InfoHub: public rulings, guides, treaties incl. double-tax agreements, subordinate and municipal acts, tax court decisions |
| `tax_guidance_get` | Full text of any InfoHub document |
| `competition_search` | Competition and Consumer Protection Agency decisions |
| `competition_get` | One decision with its PDF link |
| `ombudsman_search` | Public Defender recommendations, proposals, amicus curiae, special and annual reports |
| `ombudsman_get` | One Public Defender act |
| `procurement_dispute_search` | Procurement Dispute Resolution Council complaints and decisions |
| `procurement_dispute_get` | One complaint with the decision documents |
| `bar_ethics_search` | Bar Association ethics decisions and Supreme Court Disciplinary Chamber rulings on lawyers |

#### Regulators (19)

| Tool | Purpose |
|---|---|
| `comcom_search` | Communications Commission acts |
| `comcom_get` | One ComCom act with text and PDF |
| `comcom_registry_licences` | Communications Commission public licence registry (20 rows/page, WebForms postbacks, 11-digit numbers withheld) |
| `comcom_registry_seizures` | Communications Commission public seizure registry (metadata only; cloaked-spam tabs blocklisted and never requested) |
| `nbg_legal_acts_search` | National Bank of Georgia legal acts in force |
| `nbg_sanctions_search` | NBG AML/CFT sanctions and supervisory measures |
| `nbg_sanction_get` | One NBG sanction |
| `nbg_commercial_banks` | NBG registered list of licensed commercial banks |
| `nbg_microbanks` | NBG licensed microbanks |
| `nbg_payment_providers` | NBG payment service providers + register file links |
| `nbg_securities_participants` | NBG securities-market participants |
| `nbg_nonbank_register_files` | NBG non-bank register file links (MFO xlsx, legacy xls: loan-issuing, currency exchange, credit unions) |
| `nbg_register_xlsx_rows` | Parse the NBG MFO register XLSX (stdlib; ≤5 MB; other NBG `.xlsx` URLs accepted) |
| `nbg_directories_applications` | NBG supervision directories & applications register (paginated, optional ID filter) |
| `gnerc_search` | Energy and water regulator (GNERC) acts |
| `gnerc_get` | One GNERC act |
| `hcoj_search` | High Council of Justice acts (public register last updated 2023-06) |
| `hcoj_get` | One High Council of Justice act |
| `csb_library_search` | Civil Service Bureau resource library (documents, not decisions) |

#### State Audit Office and Personal Data Protection Service (13)

| Tool | Purpose |
|---|---|
| `sao_report_search` | State Audit Office audit and budget reports |
| `sao_report_filters` | Id lists for the report filters |
| `sao_report_get` | One report: summary, recommendations, PDF |
| `sao_documents` | Presidium decisions, recommendation monitoring, municipal summaries, annual audit plan |
| `sao_annual_reports` | SAO annual activity reports 2016–2025 (10/page + bounded query scan 1–10 pages) |
| `pdp_list` | Personal Data Protection Service documents by section |
| `pdp_search` | Search the Service's site |
| `pdp_get` | One decision summary, campaign or blog post |
| `pdp_archive_posts` | Archive of the former Inspector's Service website (2012–2024) |
| `pdp_archive_get` | One archived post |
| `pdp_archive_documents` | Archived reports (2013–2023) and legislation files |
| `pdp_journal` | Journal of Personal Data Protection Law (issues, search) |
| `pdp_journal_article` | One journal article |

#### Anti-corruption sources (20)

| Tool | Purpose |
|---|---|
| `asset_declaration_search` | Asset declarations of public officials (one filter required; paced at one request per 5 s) |
| `asset_declaration_get` | Structured declaration seen earlier in the session, or the official PDF |
| `asset_declaration_lookup` | Organisation, position and year ids for the declaration filters |
| `political_finance_donations` | Donations to parties and candidates |
| `political_finance_advertising` | Party advertising spend |
| `political_finance_salaries` | Party salaries (names only with explicit opt-in) |
| `political_finance_options` | Party and type ids for the political-finance tools |
| `political_finance_declarations` | Index of parties' financial declarations (annual and election) |
| `political_finance_declaration_files` | The declaration PDFs of one index page |
| `fara_search` | Foreign Agents Registration Act register (currently returns no records) |
| `fitr_entities` | Foreign Influence Subjects Registry entities by legal number, name, legal form (8/page, per-row `roa` tokens) |
| `fitr_applications` | Foreign Influence Subjects Registry applications by id, registration number or date range |
| `fitr_entity` | One registry entity with optional explicit annex PDF text (link-only by default) |
| `fitr_application` | One application with optional explicit annex PDF text (link-only by default) |
| `fitr_attachment_text` | Explicit bounded PDF text extraction for one FITR annex URL (never auto-fetched) |
| `nbe_public_notices` | NBE public notices: metadata and PDF link only; PDFs contain debtor name/address/11-digit number and are NEVER auto-fetched |
| `sanctions_screen` | Screen cached official sanctions/debarment lists: OFAC SDN XML, UK FCDO/OFSI CSV, EU consolidated CSV, UN SC XML, World Bank/EBRD/IDB debarment lists; `name_only` vs `id_confirmed`, canonical authorities and cross-debarment flags |
| `sanctions_debarment_check` | Screen MDB debarment lists only (World Bank, EBRD, IDB) with cross-debarment groups and list summaries |
| `sanctions_list_status` | Cache metadata only for each sanctions/debarment list (source date, counts, TTL) — no network |
| `sanctions_refresh` | Force conditional refresh of selected cached lists (large UK/EU/OFAC downloads — explicit opt-in) |

#### Intellectual property — Sakpatenti (4)

| Tool | Purpose |
|---|---|
| `ip_trademark_search` | Trademarks by owner, name, number |
| `ip_patent_search` | Patents and utility models |
| `ip_design_search` | Industrial designs |
| `ip_get_record` | Full record of one trademark, patent or design |

Sakpatenti's robots.txt disallows automated access to its search path. Ordo performs single on-demand lookups only (one page per call, 3 s pacing, cached) and has no bulk mode.

#### Public registries (30)

| Tool | Purpose |
|---|---|
| `registry_company_search` | Company registry: entity by ID code, name, legal form, e-mail (returns `registry_id`) |
| `registry_company_detail` | Anonymous enreg entity detail: public company card, applications and `GetBlob` document links by `registry_id` or ID code; applicant PII excluded, 11-digit numbers scrubbed |
| `registry_company_participations` | Entities where someone is founder / partner (by code, organisation or exact person name) |
| `registry_company_applications` | Company-registry filings in a period (liquidation, insolvency, share pledge, ...) |
| `registry_company_applicants` | Filings made by a company or person |
| `registry_property_parcel` | Real-estate parcel card by cadastral code with extract PDFs |
| `registry_property_applications` | Real-estate application book |
| `registry_liens` | Current seizures, prohibitions and tax liens |
| `registry_lien_applications` | Lien-registry application book |
| `registry_movable_pledges` | Movable-property pledges and leasing (owner / debtor side only) |
| `registry_movable_pledge_feed` | Feed of pledge / leasing filings for a period |
| `registry_movable_pledge_get` | One pledge / leasing record |
| `registry_lawyer_search` | Bar Association members list |
| `registry_law_bureau_search` | Bar Association law bureaus |
| `registry_notary_search` | Notary directory |
| `registry_mediator_search` | Mediators Association list |
| `registry_mediator_get` | One mediator profile |
| `registry_enforcement_professionals` | Insolvency practitioners and private enforcers (National Bureau of Enforcement) |
| `registry_auditor_search` | Audit firms and statutory auditors (SARAS), with city, workplace, authority and monitoring filters |
| `registry_audit_firm` | One audit firm profile with sanctions; optional sections: employed auditors, owners, liability insurance, income, headcount, quality monitoring |
| `registry_auditor_get` | One statutory auditor: workplaces, links to firms, sanctions |
| `registry_certified_accountants` | Register of certified accountants |
| `registry_certified_accountant_get` | One certified accountant: professional body, certificate, workplaces, continuing education |
| `registry_aml_accountants` | AML/CFT registers of accountants and accounting firms |
| `registry_aml_firm_get` | One AML-registered accounting firm with managers and partners |
| `registry_arbitrator_search` | Georgian International Arbitration Centre roster |
| `registry_procurement_list` | Procurement black / white / warned supplier lists |
| `registry_procurement_search` | Search a supplier list by ID code or name (the site's own search first, full scan as fallback) |
| `registry_procurement_get` | One supplier-list entry |
| `rs_status_lists` | Revenue Service special-status lists (not the VAT / taxpayer check) |

#### Accounting and audit supervision — SARAS and reportal.ge (22)

| Tool | Purpose |
|---|---|
| `saras_public_notices` | SARAS fines, warnings, letters and orders served by publication, with the deemed-service date |
| `saras_public_notice_get` | One published notice with its files |
| `saras_cities` | City ids for the auditor / audit-firm city filter |
| `saras_faq_search` | Official SARAS questions and answers (audit, reporting, accountants, AML/CFT) |
| `saras_documents` | SARAS document and list pages: rules, standards, manuals, annual reports, programmes, public information |
| `saras_news` | SARAS news with the site's search |
| `saras_news_get` | One SARAS news item |
| `reportal_sanction_orders` | SARAS orders against reporting entities (deficiency, warning, fine, double and five-fold fine) |
| `reportal_sanction_order` | One order PDF parsed: number, date, fine, legal basis, deadlines, appeal clause |
| `reportal_entity_search` | Entities that file with SARAS: by name / ID code, year, size category, legal form, sector, issuer |
| `reportal_entity_suggest` | Fast name / ID-code autocomplete |
| `reportal_entity` | One entity: filing years, auditor and audit firm, group structure |
| `reportal_entity_profile` | SARAS's registry snapshot of an entity (issuer code, regulator, liquidation flags) |
| `reportal_pie_list` | Official list of public-interest entities with the legal ground of each |
| `reportal_pie_types` | Public-interest-entity grounds |
| `reportal_disclosure_stats` | Filing and publication statistics per reporting year and category |
| `reportal_filters` | Live option lists of the reportal.ge search forms |
| `reportal_size_category` | Calculator: enterprise / group size category (I–IV) from the live law |
| `reportal_news` | reportal.ge news |
| `reportal_page` | One reportal.ge news item or static page |
| `reportal_site_search` | reportal.ge site search (news and pages) |
| `reportal_documents` | Standards, filing rules, form templates, video guides |

The report files themselves (financial statements, management and audit reports) need a reportal.ge login and are not available. saras.gov.ge's robots.txt names AI agents as disallowed; Ordo makes single on-demand lookups only.

#### Public procurement (41)

| Tool | Purpose |
|---|---|
| `procurement_tender_search` | Tenders by number, procuring entity, supplier, status, type, CPV, donor, dates, amount |
| `procurement_tender_get` | One tender's main card |
| `procurement_tender_bids` | Bidders with first and last offers |
| `procurement_bid_history` | Every offer of one bidder |
| `procurement_tender_bidder_documents` | Documents uploaded by the bidders |
| `procurement_tender_documents` | Tender documentation, attachments and clarification threads |
| `procurement_tender_qa` | One clarification question and answer |
| `procurement_tender_results` | Commission protocols and disqualification decisions |
| `procurement_tender_contract` | Contract, amendments, acceptance acts and actual payments |
| `procurement_cmr_search` | Simplified / direct purchases and reported contracts |
| `procurement_cmr_get` | One simplified purchase with its legal basis and contract file |
| `procurement_con_search` | Contracts under consolidated tenders, with totals |
| `procurement_con_get` | One consolidated-tender contract |
| `procurement_smp_search` | Requests for the Agency's consent to a simplified purchase and the answer |
| `procurement_smp_get` | One consent request with justification and files |
| `procurement_plan_search` | Annual procurement plans |
| `procurement_plan_get` | Every line of one plan |
| `procurement_market_research_search` | Market-research notices of the e-procurement system |
| `procurement_market_research_get` | One market-research notice |
| `procurement_org_find` | Suppliers and procuring entities by name or code |
| `procurement_org_profile` | Organisation profile |
| `procurement_cpv_search` | CPV codes by word |
| `procurement_classifiers` | Option lists of the search forms and CPV divisions |
| `procurement_latest_events` | Latest tender status changes |
| `procurement_news` | State Procurement Agency news |
| `procurement_market_research_notices` | Donor-funded market-research and expression-of-interest notices |
| `procurement_entry` | One procurement.gov.ge entry |
| `procurement_guidance_sections` | Catalogue of the Agency's document pages |
| `procurement_guidance` | Legal acts, methodological guidance, manuals, reports on one page |
| `drc_library` | Dispute Resolution Council e-library |
| `drc_news` | Dispute Resolution Council news |
| `drc_news_get` | One Council news post |
| `construction_prices_catalogue` | Construction reference-price tables |
| `construction_prices_search` | Search the reference-price rows |
| `construction_prices_table` | One reference-price table |
| `tendermonitor_search` | tendermonitor.ge tender search (filters, risk flags, sort; Tier 2 analytics mirror; CSRF session handled) |
| `tendermonitor_tender` | One tendermonitor.ge tender with documents, dates, CPV and official procurement URL |
| `tendermonitor_organization` | Bounded organization summary on tendermonitor.ge (counts, values, savings, risk stats, tender sample; huge page read bounded) |
| `tenders_ge_search` | tenders.ge private/corporate tender search — owner-authorized Tier 2 opt-in, GET only, 50/page, exact dates only; ToS warning on every response |
| `tenders_ge_get` | One tenders.ge tender detail (winner/bids/prices remain login-gated; attachments/archive link-only; ToS warning) |
| `tenders_ge_org` | Selected tenders.ge company/group pages (bounded keyword filter; ToS warning) |

The e-procurement system's robots.txt disallows automated access. Ordo performs single on-demand lookups only (one page per call, 1.5 s pacing, cached) and has no bulk mode. The system has no region or city filter; tender search returns 4 rows per page with an exact total. tenders.ge is an owner-authorized Tier 2 opt-in wrapper: its ToS forbids copying/reproducing/reuse without the publisher's and Tenders.ge administration's agreement; use sparingly for public-interest research, relay the warning and cite `source_url`, and contact info@tenders.ge / +995 322 47 88 77 for licensed/API access. Winner/bids/prices are login-gated and never bypassed.

#### Municipal platforms — MSDA (25)

| Tool | Purpose |
|---|---|
| `tbilisi_complaint_decisions` | Published Tbilisi decisions on administrative complaints with the deemed-service date |
| `tbilisi_complaint_decision_lookup` | One complaint by its number and the complainant's code |
| `ms_infrastructure_projects` | A municipality's infrastructure works by status (planned / in_progress / finished / legacy planning), category/subcategory, region/district, work type/classificator, address, end dates, price (finished only) |
| `ms_infrastructure_project` | One project: tender, contract/estimated price, contractor/executor, CPV, map ids, shapefile, documents, geometry |
| `ms_infrastructure_filters` | Categories with counts, top-level regions and customers |
| `ms_infrastructure_work_types` | CPV work types/classificators (used-only 263 or full 1,614) |
| `ms_infrastructure_category_tree` | Nested project category tree (include inactive option) |
| `ms_infrastructure_regions` / `ms_infrastructure_districts` | Top-level regions and child districts with pagination |
| `ms_infrastructure_projects_advanced` | Advanced search: all/optional status, work type, address, without_tender, sort |
| `ms_infrastructure_municipalities` | 65 municipality/client entries from the site's public JSON |
| `ms_infrastructure_file_url` | Public storage download URL for a 24-hex file id (documents/images/shapefiles) |
| `ms_idea_search` | Citizens' petitions with status, signature counts and the author as the site shows it (name + author id); filter by author |
| `ms_idea_authors` | Petition authors of a municipality with their petition counts (repeat authors) |
| `ms_idea_categories` | Petition categories |
| `ms_infrastructure_statistics` | Project counts per category and status |
| `ms_calendar_events` | Municipal events by municipality and date |
| `ms_calendar_search` | Full-text search over events |
| `ms_calendar_event` | One event |
| `ms_calendar_municipalities` | Municipality ids (the city filter of these tools) |
| `ms_calendar_categories` | Event categories |
| `msda_content` | msda.ge sections: legal acts, public information, news, products, vacancies |
| `msda_search` | msda.ge site search |
| `msda_item` | One msda.ge item with files |
| `msda_service_centres` | MSDA service centres in Tbilisi |

#### Construction, maps and municipal property (38)

| Tool | Purpose |
|---|---|
| `ms_map_point_info` | What is at a point or cadastral code: parcel, zoning, permits, restriction zones |
| `ms_map_search` | Cadastral code, permit number or street on the national municipal map |
| `ms_map_layers` / `ms_map_views` | Layer catalogue (709 layers) and saved map views |
| `ms_map_parcel_geometry` | Registered parcel WKT geometry, bbox and centre from public unified search |
| `ms_map_layer_info` / `ms_map_layer_datasource` | One layer's metadata + datasource fields/geometry types |
| `ms_map_distinct_values` | Distinct values of one datasource column (for layer feature filters) |
| `ms_map_layer_features` | Public WFS features of one layer by bbox/simple polygon/field+value; Tbilisi construction-permit layer 261644 (city WFS) and municipal permit layer 423446 |
| `ms_map_object_details` | One layer object by layer_id + obj_pk (scrubbed attributes, no geometry/attachments) |
| `ms_map_result_geometry` | WKT geometry/bbox for one unified-search map object |
| `ms_application_kinds` | The 32 kinds of municipal applications (permit, GAP, legalisation, advertising …) |
| `ms_permits_search` | Permits and applications of any municipality by city, cadastral code, area, street, dates |
| `ms_application_list` | Public register of applications: one/several/all municipalities, exact number, sort desc/asc, decoded status/result labels |
| `ms_application_categories` | Municipality application category catalogue (top-level or children via categoryTemplateId) |
| `ms_application_get` | One case: decoded status/result labels, document chain, answer, drawings, files; pick document by id or number |
| `tbilisi_architecture_search` | Tbilisi Architecture Service: permits, approvals, GAP by number, cadastral code, applicant, architect, dates |
| `tbilisi_architecture_decision` | Text of the decision PDF (personal data masked by default) |
| `tbilisi_architecture_filters` | Status and case-kind lists |
| `tbilisi_council_acts` / `tbilisi_council_sessions` | Tbilisi City Council ordinances, resolutions, drafts, agendas, minutes |
| `tbilisi_property_sold_auctions` / `_auction_lots` / `_lot` / `_documents` | Tbilisi municipal property auctions and agency orders |
| `eauction_search` / `eauction_lot` / `eauction_filters` | eauction.ge lots (Batumi, Kutaisi, Adjara, state property) |
| `tcsa_permits_search` / `tcsa_object_register` / `tcsa_permit_types` / `tcsa_regions` / `tcsa_case_decisions` | Construction supervision agency: special-importance permits, technical objects |
| `kutaisi_documents` / `kutaisi_document_types` | Kutaisi City Hall and Council documents |
| `kutaisi_council_sessions` / `kutaisi_council_session` | Kutaisi City Council session agendas with host-locked PDF links |
| `poti_documents` | Poti municipality documents |

**Construction permits at a parcel (verified 2026-12-23):** for a cadastral code call `ms_map_parcel_geometry` → `ms_map_layer_features(261644, polygon=<WKT>)` for Tbilisi Architecture Service construction permits (approved = `DOCUMENT_STATUS_ID=1`; city public WFS; no AR numbers — follow with `tbilisi_architecture_search`/`tbilisi_architecture_decision`), or `ms_map_layer_features(423446, polygon=...)` / `ms_permits_search(kind="მშენებლობის ნებართვა", ...)` for non-Tbilisi municipal permits → `ms_map_object_details(423446, obj_pk)` → `ms_application_get(case_id)`. Example parcel `01.15.03.005.003` had 3 Tbilisi permit features intersecting the parcel polygon, one approved.

#### Company intelligence (12)

| Tool | Purpose |
|---|---|
| `companyinfo_company_search` | companyinfo.ge company search: name, ID code, status, address, email, legal form, registered date range |
| `companyinfo_company` | Full company card: directors, partners, history, sanctions, blacklists, declarations, state-programme beneficiaries, privatization, financial-report link |
| `companyinfo_people_search` | Persons by full name (single word ok) or personal number with filters (home address never returned) |
| `companyinfo_person` | Person card (business roles only, extended flags) |
| `companyinfo_lookup` | Typeahead lookup by company or person (person 11-digit id withheld) |
| `companyinfo_graph` | Merged company/person relationship graph + graph-card flags (bounded nodes/edges) |
| `companyinfo_meta` | Metadata freshness and country list |
| `geostat_search` | Geostat business register search and filters |
| `geostat_company` | Geostat entity by ID code |
| `geostat_activity_codes` | NACE rev.2 activity codes |
| `geostat_regions` | Region codes |
| `geostat_legal_forms` | Legal-form, ownership and size lookups |

#### Cross-source person search (1)

| Tool | Purpose |
|---|---|
| `person_find` | One call across registries, professional registers (auditors, accountants), court notices, hearings and political donations. Name mode (first + last name) or number mode (11-digit personal number / 9-digit ID code). Name hits are `name_only` candidates with `candidate_identities`; number hits are `id_confirmed`. Lists `missing_sources` when a registry failed. Asset declarations and Sakpatenti are opt-in only |

#### Business search (10)

Cross-source discovery, contact lookup, website digital-readiness profiling and full public-data dossiers for Georgian businesses (stdlib-only, polite pacing `>= 1.3 s/host`, honest `OrdoMCP/0.5` User-Agent, local SQLite TTL response cache at `<state dir>/business_cache.db`, no persistent CRM/company database).

| Tool | Purpose |
|---|---|
| `business_search` | Search Georgian businesses by category and/or name (optionally in one city) in parallel across public directories and registers (29 sources); merges duplicates and reports `source_counts`, `sources_checked`, `missing_sources`, `skipped_sources`, `partial`, `conflicts`, `incomplete_sources`, `cache`, plus `source_values`/`differences` where sources disagree |
| `business_company` | Single normalized company card by 9-digit ID code, by a `company_key` from `business_search` (incl. `src:` fallbacks for keyless rows), or by name (+ city), combining registers, detail pages and cached listings; `source_records` (per-source facts), `source_values`/`differences`, `conflicts`, `similar_candidates` |
| `business_contacts` | Business contacts only (`phone`, `email`, `website`, `social`, `contact_person`, `director`) with per-contact provenance; optional SSRF-guarded, robots.txt-respecting single-site `probe_website` |
| `business_sources` | Full catalogue of business sources: fields, filters, coverage, robots.txt/ToS limits, tier, default vs opt-in, and deliberately excluded sources |
| `business_dedupe_plan` | Pure identity-key rules and union-find deduplication plan for caller-supplied company records (up to 500 per call, no network, no writes); unknown record fields are reported in `ignored_fields` (with `did_you_mean`), singular spellings such as `phone` are accepted (`field_aliases_applied`) |
| `business_health` | Live check (one cheap uncached request per source) reporting HTTP status, record count, latency and `error_code` (`blocked`, `rate_limited`, `captcha_required`, `layout_changed`) |
| `business_web_profile` | Objective technical & digital-readiness profile of one website (HTTPS, mobile viewport, CMS/stack, Schema.org/OpenGraph, languages, booking/payment/chat/analytics widgets, on-site contacts, factual `gaps`; SSRF-guarded, robots.txt-respecting, cached 14d) |
| `business_dossier` | One-call public-data company dossier combining registers & contacts, governance (`companyinfo` + `geostat`), SARAS `reportal` size category/sanctions, public procurement (tenders, CMR, black/white lists), construction permits, liens and `business_web_profile`, plus objective `digital_gaps` / `activity_signals` and provenance; takes `id_code`, `company_key` or name (+ city) |
| `bia_company` | Full public BIA company profile + extra fields (trademarks, registration data, status, working hours, products/services, NACE, branches, tender status/history) with Tier 2 ToS warning |
| `bia_catalog` | BIA taxonomy: 28 top categories or one category's subcategories |

**Name lookup — getting a `business_search` item back.** Every item carries a `company_key`; pass it to `business_company`, `business_contacts` or `business_dossier` and you get that item again (`id:…` = the ID lookup, any other key is answered from the response cache with no request). A lookup by `name` (+ `city`) works with the name exactly as listed:

- **Generic words and legal forms are not sent to the sources.** `სასტუმრო ერა პალასი`, `შპს „ერა პალასი“` and `Era Palace Hotel LLC` are searched as their distinctive words (`query.searched_as: ["ერა პალასი"]`) — a register holds `შპს ერა პალასი` and never matches `სასტუმრო …`. The name as written is tried second, only if the first try found nothing.
- **Listings already in the response cache join without a request** (`sources_checked[].via: "response_cache"`): several directories (`yell`, `city24`, `phonebook`, `kompas`, `madloba` …) have category listings only and cannot be searched by name, so the rows a previous `business_search` returned are what links the name to them — and to the ID code they publish.
- **The ID code is kept.** When a detail page reveals the ID code the listing lacked, the registers are asked once by that code, so a name lookup returns the same registry layer (legal name / form, NACE, size, director) as an ID lookup. `id_code: ""` means that no source listing this business publishes it — not that it is unregistered.
- **Nothing is guessed.** Several matching businesses → `found: false, ambiguous: true` + `candidates` (each with its `company_key`). One match plus same-named records the merge rules kept apart (another ID code, another website, no shared contact) → the match and `similar_candidates`. A company listed under several names answers under the one asked for (`other_names` lists the rest).
- **Merge rules worth knowing:** two domains a single typo apart are not "different websites" (a misspelt website in a register does not split a company); a page on a hotel-chain site (`marriott.com`, `hilton.com` …) is kept as the `website` but is never an identity key; spellings of one name do not make a shared phone a "generic" number. Websites are returned with a lowercased scheme and host and no trailing slash; `domain:` keys are unchanged. Detail pages revealing different non-empty 9-digit ID codes are never merged (`similar_candidates`/`conflicts`).
- **Sources may disagree — and you can see it.** Merged items carry `source_values` = `{field: [{source, source_url, value}]}` only for scalar fields whose sources disagree and `differences` lists those fields; `business_company` adds `source_records` (per-source rows: name, legal name, ID code, city, address, phones, emails, website, socials, categories, director). Report each value with its source and say which one you chose (registers win for legal facts, the business's own site/listings for contacts).
- **Investigation playbook & subagents.** For a company/person query run `business_search` → `business_company` → `business_contacts` + `business_dossier`, then cross-check `registry_company_search` + `registry_company_detail`, `companyinfo`, `geostat`, `reportal`, procurement, liens, NBG registers and `person_find` (name mode → candidate identities → number mode). If the host allows subagents, split independent questions/source families and merge cited findings. The MCP prompt `business_investigation` encodes this workflow; the full playbook is in `AGENTS.md` and `SKILL.md`.
- **Errors are data.** Every `business_*` tool returns `{"error", "error_code"}` (`bad_input`, `not_found`, `internal_error` …) instead of raising. 11-digit personal numbers are never returned — including spaced/dashed forms.

**Sources and limits:**

| Source | Tier / Mode | Access | Gives | Key limits |
|---|---|---|---|---|
| `geostat` (`br-api.geostat.ge`) | Tier 1 (default) | JSON API | ID code, legal name/form, NACE, size, address, phone, email, website, director | Region-only filter upstream (city matched locally); 11-digit sole proprietors excluded; cite Geostat |
| `companyinfo` (`api.companyinfo.ge`) | Tier 1 (default) | JSON API | ID code, legal name/form, address, email, director | Name / ID-code lookup only; monthly NAPR mirror; sole proprietors excluded |
| `yell` (`www.yell.ge`) | Tier 1 (default) | HTML + JSON-LD | Name, city, address, phones, email, website, socials; detail adds ID code & legal name | `robots.txt` disallows `/search.php` and `sort=`/`filter=`/`ubani=` — category listings only |
| `biznesebi` (`biznesebi.ge`) | Tier 1 (default) | HTML + JSON-LD | Name, category, city, address, phone, coords; detail adds email, website, socials | `robots.txt` disallows `/api/` and `/paneli/` (never requested); no ID code |
| `city24` (`city24.ge`) | Tier 1 (default) | HTML | Name, city, address, description; detail adds phones, email, website, socials | 19 cities + `georgia`; 25 categories; site search is JS-only (category listings only); past-end page is an empty page, not a false zero; no ID code |
| `gobatumi` (`gobatumi.com`) | Tier 1 (default) | JSON API + HTML | Name, phone, email, website, socials, address, coords | Region-bound: Adjara only (24 tourism / HoReCa categories); no ID code |
| `tradewithgeorgia` (`tradewithgeorgia.com`) | Tier 1 (default) | HTML | Exporters: name, sector, region; detail adds contacts & published `contact_person` | Exporters' sectors only (~1,290 companies); no city filter, no ID code |
| `madloba` (`madloba.info`) | Tier 2 (default) | HTML + JSON-LD | Name, city, address, phones; detail adds website, socials, coords | `robots.txt` disallows `/search/*` and `?page=` — page 1 (16 items) & direct detail URLs only |
| `compania` (`compania.ge`) | Tier 2 (opt-in) | HTML + JSON-LD | ID code, legal form, director, phone, email, website, coords | ToS restricts commercial scraping (opt-in); no city filter; no lookup by ID code alone; 11-digit IE pages never requested |
| `infoajara` (`infoajara.com`) | Tier 1 (default) | JSON API | Name, phone, mobile, email, website, manager, address, coords | Adjara only (13 municipalities, ~2,439 entries: hotels, restaurants, agencies, entertainments, transports); no ID code |
| `phonebook` (`phonebook.ge`) | Tier 1 (default) | HTML + JSON-LD | 9-digit ID code, legal name, phone, email, website, socials, address | `robots.txt` disallows `/search`; NACE category × 83 municipalities; 11 Tbilisi district slugs map to Tbilisi (national list + local filter); detail separates city (locality) from region; listing carries website |
| `kompas` (`kompas.ge`) | Tier 1 (default) | HTML + JSON-LD | Name, category, city, address, phone, email, website, socials, coords | `robots.txt` disallows `/search` and `/api/`; 18 city pages (incl. Rustavi, Zugdidi, Mtskheta, Sighnaghi, Mestia, Samtredia, Poti, Kazbegi), page 1 per city × category |
| `ibn` (`ibn.ge`) | Tier 2 (default) | HTML | Curated list across 45 categories (name, website, description) | `robots.txt` disallows `/search/` and `/wp-json/`; no city filter, no phones or ID codes |
| `doc100` (`100doc.ge`) | Tier 1 (default) | HTML + JSON-LD | ~1,222 medical & dental clinics (address, detail adds phone/email) | Medical & dental only; nationwide list is page 1 only; city lists paginate |
| `medicard` (`medicard.ge`) | Tier 1 (default) | JSON API + HTML | Clinics, dental, beauty & fitness (phone, coords, detail adds email/site) | Uses `/api/book/` explicitly allowed by `robots.txt`; medical/dental/beauty/fitness only |
| `korter` (`korter.ge`) | Tier 1 (default) | HTML | Real estate & construction developers (detail adds website & sales phone) | Developers only (city-based: Tbilisi, Batumi, Kutaisi, etc.) |
| `wine_gov` (`wine.gov.ge`) | Tier 1 (default) | HTML | Official National Wine Agency wineries (9-digit ID code, legal form, address) | Wineries only; natural persons excluded (`excluded_natural_persons`); no `robots.txt` (404) |
| `getwine` (`getwine.ge`) | Tier 1 (default) | HTML | 684 Georgian wineries (region, detail adds website) | Wineries only; `robots.txt` explicitly sets `search=yes, ai-input=yes`; regions rather than towns |
| `fixup` (`fixup.ge`) | Tier 1 (default) | HTML | Auto services (first 24 cards of `/services` or one site category) | Auto services only; `/city/*` and `/service/*` are JS-only shells (no city filter or detail page) |
| `1020` (`1020.ge`) | Tier 1 (default) | HTML + JSON + JSON-LD | Name, legal name, 9-digit ID code, phones, email, website, address, categories, description, coords (sole-proprietor 11-digit codes withheld) | SSR categories 24/page + `/ajax/get-businesses.php` name/city search (non-paginated) + detail; `robots.txt` allows with `Content-Signal search=yes,ai-train=no,use=reference` |
| `dentos` (`dentos.ge`) | Tier 1 (default) | HTML + JSON-LD | Dental-clinic vertical: name, address/city, phones, hours, doctors/services, socials, map coords | 230 clinics, 24/page + text/address search; profile lives on `*.dentos.ge` (treated as the source profile, never the clinic's own website/domain key); robots allow `/` |
| `expertclub` (`expertclub.ge`) | Tier 1 (default) | HTML + JSON-LD | 67,312 places, 39 cities: name, address, district, coords, hours, website, categories | SSR city/category browse 30/page; search is JS-only (→ `not_applicable`); no phone/email/ID codes; robots disallows `/x/na` and `/x/no/` (website read from JSON-LD) |
| `bia` (`bia.ge`) | Tier 2 (opt-in) | HTML | Name, legal form, 9-digit ID, registration data, NACE, contacts, address, working hours, products/services, branches, tender status/history | Owner-authorized opt-in; ToS §2.1 warns on automated access; 28 top/1,463 subcategories, 10/page, 2 s pacing, paid tabs login/paid never touched; city filter login-gated → `not_applicable`; `bia_company`/`bia_catalog` extras |
| `lari` (`www.lari.ge`) | Tier 2 (opt-in) | HTML | Name, address, phones, email, website, categories (internal catalogue ID; no legal name/ID code/coords) | ToS forbids republication without sanction; 126 categories, 20/page `/page/N`, query search `/search/12/<q>`; no detail pages, no city filter (local filter on address), legacy/stale data |
| `market` (`market.ge`) | Tier 2 (opt-in) | HTML | Name, specialty, address, phones, email, website, working hours (57 static categories) | robots 404; no ToS page; single static page per category, no pagination/search/details, legacy listings with no IDs/update dates |
| `bag`, `icca`, `eugbc`, `amcham` | Tier 2 (opt-in) | HTML / WP JSON | Business association member lists (names, websites, descriptions) | One static list page filtered locally by name; no city/category filters (`not_applicable`); no phones/emails/ID codes |

Source notes (verified 2026-12-21): `yell.ge` resolves exact numeric rub ids/category names before synonym matching (978 live categories; `restaurant` points to the unwrapped `resto.php` section); `madloba.info` resolves city-specific category ids/names from the city's own list or detail breadcrumbs; `infoajara.com` validates websites (no e-mails/prose), parses trailing-comma coordinates and searches all 5 endpoints on query-only; `gobatumi.com` accepts 3-char queries, Russian place/category names, returns the full description, and rejects query+category (search rows carry no categories); `tradewithgeorgia.com` and the member lists return `not_applicable` for filters they cannot apply instead of being silently emptied; `compania.ge` treats HTTP 404 past page 1 as an empty page; `eugbc.net` returns all 121 unique members (logo-link websites, name-only cards); `amcham.ge` parses single- and double-quoted member links; `bag.ge` reads `<div>` descriptions; `100doc.ge` covers all 21 live city lists; `medicard.ge` accepts living towns like მესტია/დედოფლისწყარო and the site's CLINIC/OTHER labels; `wine.gov.ge` classifies e-mail-in-website links as e-mail and derives `total_pages` for query searches; `getwine.ge` lists 684 wineries.

**Deliberately not wrapped** (`business_sources().not_wrapped` has the exact wording): `gcci.ge` (robots Disallow /), `08.ge` (duplicate `*` robots groups + operator intent + named AI crawlers), `infoshop.ge` (paid), `2gis.ge` (licensing/paid API), `georgiayp.com` (ToS forbids automated access except search engines; e-mail paid/sign-in), `finfo.ge` (FAQ bans scraping; API paid), `itrade.ge` (tiny; API embeds 11-digit personal numbers), `statsnet.co` (ToS bans scraping/AI access), `opencorporates.com` (ToS/API key/403), `kompass.com/z/ge` (DataDome 403 + paid licence; not `kompas.ge`), `opensanctions.org` (CC BY-NC, stale snapshot, robots), `data.gov.ge`, `data.mepa.gov.ge`, `info-tbilisi.com` (expired TLS), `creditinfo.ge`, `dnb.com`, `google.com/maps`, `linkedin.com`. Entries for **08.ge** and **itrade.ge** also carry `manual_url`, `licence_contact` and `access` — a researcher can open the site manually or ask for licensed/written-permission access. **bia.ge** is now an opt-in Tier 2 business source (`bia`; `bia_company`/`bia_catalog`) and **tenders.ge** is an opt-in Tier 2 procurement wrapper (`tenders_ge_*`): both carry strong ToS warnings, 2 s / 1.3 s pacing, no bulk loops, and never touch paid/login-gated areas. BIA contact: sales@bia.ge / info@bia.ge, +995 32 219 55 55; tenders.ge: info@tenders.ge, +995 599 60 40 30. Personal data: business contacts only; 11-digit personal numbers are never returned (spaced/dashed forms scrubbed too). 1020.ge and dentos.ge were moved out of this list into wrapped default sources in December 2026. Disable the local TTL cache with `ORDO_BUSINESS_CACHE=off`.

#### Public budgets, SOEs and subsidies (13)

| Tool | Purpose |
|---|---|
| `fiscal_dataset_info` | fiscal.ge dataset catalogue (CC BY 4.0) and coverage |
| `fiscal_national_expenditure` | National annual expenditure 2004–2026 (pagination + totals before pagination) |
| `fiscal_ministries` | Ministry / major-programme expenditure series |
| `fiscal_municipal_expenditure` | 64 municipalities 2015–2025 expenditure by category/functional code/basis |
| `mof_municipal_budget_list` / `mof_municipal_budget` | 71 official MoF municipal budget workbooks (2016–2026 actual/plan; subsidies, capital, liabilities; one workbook per call) |
| `mof_functional_budget_list` / `mof_functional_budget` | Annual functional budget workbooks (2020–2025; explicit thousand GEL) |
| `nasp_soe_list` / `nasp_soe_sources` | NASP state-shareholding enterprises (92 live: ID, state share with ambiguity flag, activity, address, board yes/no) |
| `rda_cooperatives` | RDA 287 agricultural cooperatives (sparse XLSX; chairperson personal-data warning) |
| `innovation_status_companies` / `innovation_status_company` | Innovation status awardees (21 live, no amounts; Cloudflare reference-use warning) |

Fiscal data is CC BY 4.0 — attribute fiscal.ge; MoF XLSX rows carry `unit_verified` because Georgian sheets use mixed units; NASP/RDA/Innovation are Tier 2 opt-in with warnings. Local council acts are searchable through `matsne_search` (municipal ordinances/resolutions); Kutaisi sessions through `kutaisi_council_*`.

Total: **326** tools (adds msmap parcel/layer/datasource/feature/object/geometry tools, letters multi-municipality/categories/document number/label decoding and 7 MS Infrastructure tools; previous 311 included companyinfo graph/lookup/meta, opt-in BIA, opt-in tenders.ge, insolvency_get, FITR/NBE/ComCom registers, sanctions/debarment screening, fiscal/MoF budgets, NASP/RDA/Innovation public money, SAO annual reports and Kutaisi council sessions).

#### Prompts (5)

`legal_memo` (memorandum with verified citations), `case_analysis` (IRAC), `law_change_review` (what changed between two dates and what is pending in Parliament), `business_investigation` (full multi-source business/person investigation: discover, resolve, enrich, cross-check registers, reconcile disagreements, split independent questions across subagents), `tender_investigation` (anti-corruption tender/public-money investigation: official e-procurement records, tendermonitor risk analytics, opt-in tenders.ge, bidder ownership and persons, sanctions/debarment screening, asset declarations and party finance, budgets/SOEs/subsidies, explicit red-flag report with source URLs). All share the same rules: sources with URLs, law as of the date of the facts, status check, authority ordering, quote verification, errors are not "no results", deadlines and fees never from memory, personal-data care.

#### Resources (6)

`matsne://today`, `matsne://document/{doc_id}`, `court://decision/{decision_document_id}/{instance_id}`, `supreme://case/{case_id}/{palata}`, `constitutional://act/{legal_id}`, `echr://case/{itemid}`.

### Quick install

```sh
pip install uv  # or install from https://docs.astral.sh/uv/
git clone https://github.com/sitechfromgeorgia/ordo-mcp
cd ordo-mcp
uv run mcp_server.py
```

Then add to Claude Desktop (Settings → Developer → Edit Config):

```json
{
  "mcpServers": {
    "ordo": {
      "command": "uv",
      "args": ["--directory", "/path/to/ordo-mcp", "run", "mcp_server.py"]
    }
  }
}
```

For [opencode](https://opencode.ai), add this to `~/.config/opencode/opencode.jsonc` instead (the key is `mcp` and `command` is a single array):

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "ordo": {
      "type": "local",
      "command": ["uv", "--directory", "/path/to/ordo-mcp", "run", "mcp_server.py"],
      "enabled": true,
      "timeout": 60000
    }
  }
}
```

#### Paid matsne account (optional)

Laws and codes are consolidated for everybody and need no account. matsne.gov.ge sells the **consolidated versions of subordinate acts** (ministerial orders, government resolutions): without an account it serves their *original* text, which Ordo flags (`paywalled: true`, `access_warning`) and for which `matsne_law_changes` returns the amending acts' own text.

**Without an account — one article, unofficially:** `matsne_reconstruct_article` takes the original article and applies the amending acts' instructions itself, but only those it can apply unambiguously (a whole article, numbered part or sub-point replaced, added or repealed; words replaced when they occur exactly once). Every instruction that touches the article is returned verbatim with a status (`applied`, `not_applied` + reason, `unparsed`), and `confidence` is `high` only when all of them were applied. Entry-into-force and transitional clauses are quoted, not evaluated, and the official consolidated version prevails. A large act is indexed over several calls (`complete: false`, `acts_indexed` / `acts_total`) and cached per user (`<state dir>/amendment_index/`), so each amending act is read once. Checked against matsne's paid consolidated text (Resolution №257; MoF Order №996 with 402 amending acts - no `high` article differed in wording: only punctuation, spacing or typos matsne fixed itself) and on laws, where the truth is public (4 codes, 182 changed articles): 52 of 54 `high` results matched matsne's consolidated text exactly (the 2 misses: typos matsne fixed silently, in no amending act); 100 of 122 `partial` and 0 of 6 `none` matched. Weak spots: renumbered articles, tables, Constitutional Court judgments, chapters named by words.

If you have **your own** paid matsne account:

**Easiest — the sign-in window** (no terminal, no password in any file): when a result is paywalled, the agent offers paid mode; once you agree it calls `matsne_login_window`, and a small matsne.gov.ge sign-in form opens on your screen. Type the username and password **into that window** — never into the chat; after a successful sign-in it closes itself in 10 s. Tick **Remember password** (Windows only) to keep the password in the Windows Credential Manager (encrypted by Windows for your user account, never in a file): the server then signs in again by itself whenever matsne ends the session, and the window opens prefilled; `--logout` deletes it. Without the tick it saves only the session (same file and rules as `--login` below), and the running server uses it right away. This needs the server to run on your own computer (Claude Desktop, opencode); on a remote server the tool returns the terminal command instead.

**Terminal — the same sign-in without a window** (works the same for Claude Desktop, opencode and any other client; no password in any config file):

```sh
uv --directory /path/to/ordo-mcp run python matsne_api.py --login
```

First sign out of matsne.gov.ge in every browser (matsne may refuse a second simultaneous session). The command asks the username and the password **in the terminal** (the password is not shown and is never stored) and saves only the session cookie to a per-user file outside the repo — `%APPDATA%\ordo-mcp\matsne_session.json` on Windows, `~/.config/ordo-mcp/matsne_session.json` elsewhere (override the folder with `ORDO_STATE_DIR`). The running server picks it up on its next request, no restart needed. **That file is a credential for as long as the session lives** — don't share or commit it. When matsne ends the session, the tools say `saved_session_expired` with the command to run again. Sign out (ends the session on matsne and deletes the file):

```sh
uv --directory /path/to/ordo-mcp run python matsne_api.py --logout
```

If the sign-in fails, the command prints non-secret diagnostics (redirect chain, cookie *names*, page state) that are safe to paste into an issue. A wrong password is never retried automatically.

**Alternative — environment variables** in the client configuration (the server then signs in itself on first need and again whenever the session ends; used as a fallback when no valid saved session exists). The password then sits in that file in plain text — use a password you use nowhere else and don't share the file. Never put the password in the chat. If you configured this before and `--login` now works, you can remove the password from the client config:

```json
{
  "mcpServers": {
    "ordo": {
      "command": "uv",
      "args": ["--directory", "/path/to/ordo-mcp", "run", "mcp_server.py"],
      "env": { "MATSNE_USERNAME": "your-matsne-user", "MATSNE_PASSWORD": "your-matsne-password" }
    }
  }
}
```

In opencode the block is called `environment`:

```json
"ordo": {
  "type": "local",
  "command": ["uv", "--directory", "/path/to/ordo-mcp", "run", "mcp_server.py"],
  "environment": { "MATSNE_USERNAME": "your-matsne-user", "MATSNE_PASSWORD": "your-matsne-password" },
  "enabled": true,
  "timeout": 60000
}
```

With environment variables the server signs in on first need, keeps that session in memory only, and never writes the credentials to disk, logs or tool output. A rejected login is reported once (`matsne_account_status`) and never retried, so the account cannot be locked; a CAPTCHA is reported, not worked around. Each user configures their own account — sharing one account between people may breach matsne's terms. Check it from a terminal (prints no secrets):

```sh
# after --login (or with the variables set in this terminal):
uv run python matsne_api.py --auth-check
```

On Windows use a path such as `C:\\Users\\you\\ordo-mcp`. Restart Claude Desktop; the Ordo tools should appear. Run the server with `uv run mcp_server.py`, not `python mcp_server.py` (the dependencies are managed by `uv`).

### Example prompts

- _"What did Article 361 of the Civil Code say on 1 January 2010, and what changed since?"_
- _"Find Supreme Court cassation decisions on Article 1008 of the Civil Code and verify the quote before you cite it."_
- _"By when must I appeal this judgment, delivered on 3 March 2026? Use the live norm."_
- _"What state fee applies to a 50,000 GEL property claim in the first instance?"_
- _"Is there a pending bill amending the Labour Code, and what stage is it at?"_
- _"Check company 204445555: status, directors, liens and procurement lists."_
- _"What did the State Audit Office find about this ministry in its latest audit?"_

### Troubleshooting

| Problem | Fix |
|---|---|
| "uv is not recognized" | Install `uv` (step above) and restart the terminal |
| "Python not found" | Install Python 3.10+ and tick "Add to PATH" |
| "No module named mcp" | Run `uv run mcp_server.py` (not `python mcp_server.py`) |
| Tools do not appear in Claude | Check the path in the JSON config and restart Claude Desktop |
| "Access Denied" from matsne | matsne's bot protection (or a restricted / missing id); the API-based tools usually still work |
| Supreme Court `rate_limited` / `blocked_for_bot_activity` | supremecourt.ge allows 10 requests/minute and bans bots; wait, or use https://www.supremecourt.ge/ka/cases directly |
| HUDOC returns empty | HUDOC throttles bursts; call `echr_*` tools one at a time and retry once |

### Parliament (info.parliament.ge) behind a WAF

`info.parliament.ge` returns **HTTP 403** to datacenter IPs while the same request from a Georgian
residential IP returns 200. If you have such an egress exposed as an **HTTP proxy**, point Ordo at it —
only `ParliamentAPI` traffic is routed through it, every other source stays direct:

```sh
export ORDO_PARLIAMENT_PROXY=http://127.0.0.1:8080      # or:
mkdir -p ~/.config/ordo && printf '{"parliament_proxy":"http://127.0.0.1:8080"}' > ~/.config/ordo/egress.json
```

Unset means direct requests (and the 403 stays). Any SOCKS5-only egress can be bridged to HTTP in
~100 lines of stdlib (see the `socks-http-bridge` pattern); no dependency is added to Ordo itself.

### Development and tests

```sh
# offline suite (no network): 1096 tests + 7 smoke checks
uv run --no-project --with pytest --with "mcp>=1.0.0,<2.0.0" --with pypdfium2 python -m pytest -q tests
uv run python tests/test_courts.py     # every tests/test_*.py also runs as a plain script
uv run python smoke_offline.py

# live checks hit the real sites; each wrapper has one, e.g.
python matsne_api.py
python court_api.py
python business_api.py                 # live smoke across all 29 business sources
python business_bia_api.py             # live check: opt-in BIA source (ToS warning)
python business_new_dirs_api.py        # live check: 1020.ge, dentos.ge
python business_catalogs_more_api.py   # live check: expertclub, lari, market
python nbg_registers_api.py            # live check: NBG registers + MFS XLSX + directories
python tendermonitor_api.py            # live check: tendermonitor.ge
python tenders_ge_api.py               # live check: opt-in tenders.ge (ToS warning)
python sanctions_api.py                # live check: cached sanctions/debarment screening
python fiscal_budget_api.py            # live check: fiscal.ge + MoF budget workbooks
python public_money_registers_api.py   # live check: NASP SOEs, RDA, innovation status
python anticorruption_registers_api.py # live check: FITR, NBE notices, ComCom registry
python business_dossier.py             # live company dossier + website tech profile smoke
python regulators_api.py               # about 10 minutes
```

`pytest` is also available as the `dev` extra in `pyproject.toml`. The modules are flat files run from the repository root; there is no installable package. See `AGENTS.md` for architecture and gotchas and `SKILL.md` for the endpoint reference.

---

## License

[MIT](LICENSE) — use freely, share, improve.

---

<p align="center">
  <strong><code>შექმნილია სიყვარულით ბათუმიდან, საქართველო — Made with love from Batumi, Georgia</code></strong>
</p>
