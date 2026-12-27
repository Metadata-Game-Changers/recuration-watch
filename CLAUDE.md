# CLAUDE.md

Guidance for working in this repository.

## What this is

Static, single-file web apps for Metadata Game Changers, deployed via GitHub Pages
(deploy from a branch — `main` / root; no build step, no Actions). Each app is one
self-contained HTML file with inline CSS + vanilla JS — no framework, no bundler.

- `index.html` — the **site homepage**: the one-page tools overview (formerly `tools.html`;
  that filename is now a redirect stub kept for old links).
- `recurationWatch.html` — **Re-Curation Watch** (the original tool; lived at `index.html`
  until July 2026 — the DOI 10.60872/recurationWatch should resolve here).
- `completeness.html` — **Metadata Completeness**: scores a DataCite repository against
  MGC FAIR/DataCite/Project use cases. Runs MGC's `jq` queries **in the browser** via
  jq-web (jq compiled to WASM) and fetches live DOIs from `api.datacite.org`.
- `repo-activity.html` — repository activity view.
- `metadataConnectivity.html` — **Metadata Connectivity**: measures identifier connectivity
  (ORCID/ROR/funder/publisher/rights identifiers) for a DataCite repository; bar drill-downs
  hand names identified < 100% to the retrievers (affiliations/funders/publishers → ROR
  Retriever, people → ORCID Retriever). Same **Metadata view** as Completeness
  (`?view=original|enriched|compare`, same fetch helpers): Compare draws an original and an
  enriched bar per connector with the gain; drill-downs mark identifiers that exist only in the
  enriched view, and the retriever handoffs send only what is still unidentified after
  enrichment.
- `enrichedMetadata.html` — **Enriched Metadata**: the local "About enriched metadata" page the two
  tools' hero links open — what the Original / Enriched / Compare view does, the caveats (accuracy ≠
  FAIRness, listed ≠ applied, random vs sequential samples, view not record, uneven coverage, separate
  series), a table of enrichments seen so far, and a prominent link to DataCite's own page. Update it
  when the enrichment program or the tools' view behaviour changes.
- `rorRetriever.html` — **ROR Retriever**: browser port of `RORRetriever.py`
  (Metadata-Game-Changers/RORRetriever) — matches affiliation strings via the ROR affiliation
  API. Keep the core affiliation-strategy logic (chosen/`--noacronyms`/`--max` semantics, TSV
  columns and file naming) faithful to the Python; web-side enhancements (e.g. the QUERY
  keyword-search fallback, source-dataset strip) are fine and candidates to port back.
  Accepts handoffs via localStorage key `ror-retriever-input` (`?input=stored`) or
  `#affiliations=…`, with `auto=1` to run.
- `orcidRetriever.html` — **ORCID Retriever**: browser port of the name→ORCID flow in
  `getORCIDs.py` (Metadata-Game-Changers/ORCID-Tools) — searches the public ORCID API by
  parsed family/given name and shows each candidate iD with its most recent employment and
  journal for disambiguation. Anonymous API (no token). Accepts handoffs via localStorage
  key `orcid-retriever-input` (`?input=stored`) or `#names=…`, with `auto=1` to run.
- `repositoryHistory.html` — **Repository History** (prototype): samples each **registered
  year** (min–max, auto-detected via two `sort=created` requests — the API ignores
  `sort=registered` and returns no facets), scores every year with the completeness engine,
  and plots use-case lines over time. Scores are **cohort** views (records as they are
  *today*, incl. re-curation) — keep that caveat in any copy. Unlike completeness.html it
  **fetches** `FAIR_spirals.json` at boot instead of embedding it; its scoring functions
  are ports from completeness.html — keep them in sync.
- `FAIR_spirals.json` — readable catalog of the use cases (also **embedded** inside
  `completeness.html`; keep the two in sync).
- `crossrefConnectivity.html` / `crossrefCompleteness.html` — **Crossref ports** (prototypes,
  unadvertised): targets are journal ISSN / `member:ID` / `ror:…` / DOI / `crossref.all`
  (unadvertised sentinel); a work→DataCite-record transform (`crToRecord`) lets the engines
  and jq queries run verbatim; all API calls go through `crFetch` (polite pool `mailto=` +
  retries — Crossref's anonymous pool intermittently drops CORS headers). **Grant records**
  (type `grant`, registered by funders) keep everything under `project[]` (title, description,
  lead-/co-lead-/investigator, `funding[].funder`) plus a top-level `award`; `crToRecord` folds
  them in. `project`/`award` are not `select`-able on `/works`, so every fetch peeks with
  `facet=type-name:*` and drops `select=` when the selection contains grants (`crHasGrants`). Completeness embeds
  a **reduced catalog** (3 FAIR use cases, 28 Crossref-expressible concepts, filtered from
  `FAIR_spirals.json` with a per-use-case exclusions note; Connections also carries References
  from the Relations catalog and Rights URL = the DataCite Rights URI concept from Contacts,
  scored via `rightsUri` ← `license[].URL`) — regenerate that embed when the catalog changes;
  its About tab documents every concept's Crossref field and the three approximations. Crossref scores are **not comparable** to DataCite scores.
- `crossrefHistory.html` — **Crossref History** (prototype): the Crossref port of
  `repositoryHistory.html`. Samples each **deposit year** (Crossref `created`, the analog of
  DataCite registered; `?by=published` groups by publication year instead — for backfiles the
  two differ by decades), bounds via `sort=created|published` asc/desc probes (auto-detected
  ranges clip to the latest 30 years), per-period `from-/until-created-date` or `-pub-date`
  filters. Embeds the **same reduced catalog** as `crossrefCompleteness.html` (regenerate both
  together) and `crToRecord` verbatim; codes FAIR_Text/Identifiers/Connections (+ Extras). Each
  year's raw works go to both Crossref tools via the mailbox keys `crossref-completeness-input` /
  `crossref-connectivity-input` (`?input=stored`); Completeness's receiver is `loadSharedSample`.
- `crossrefParticipation.py` — bulk harvester of Crossref Participation Reports (stdlib
  only): one tidy CSV of the `coverage-type` blocks (era × content type × fourteen checks)
  for many members at once (`--member`/`--file`/`--search`).
- `prepBoxes.py` — plots the `--all` harvest: box plots of the per-member Average by
  content type, one figure per era, quartiles + upper whiskers labeled, MGC house
  distribution style (needs matplotlib, unlike the other scripts).
- `comparePrepConnectivity.py` — desktop companion to the Crossref tools (stdlib only, no
  jq): samples members' works and writes one CSV comparing, per member × era, Crossref's
  Participation Report coverage (`PReP_*`), the sampled record-level/completeness counting
  (`Record_*`), and the occurrence-level/connectivity counting (`Occurrence_*`). Eras use
  the PReP definition (current = published in the current or two previous calendar years) —
  keep its `era_filter` in sync with the pages' `eraFilter`. Grant-aware like the pages
  (`grant_parts`, facet peek drops `select=`) — PReP counts `project[].funding`, so the sample must too.
- `batchConnectivity.py` — batch companion to BOTH web Connectivity tools (stdlib only, no
  jq — connectivity is counted in Python, not scored). For a list of DataCite client ids or
  Crossref members/ISSNs/RORs it samples records, normalizes both registries to one record
  shape, and writes one tidy CSV (one row per target × connector) with the full bar model:
  occurrence share (identified ÷ all) plus the distinct-entity view (complete/partial/missing,
  quick wins). Connectors mirror the web bars — per person type: ORCID, affiliation presence,
  affiliation ROR — then funder ids, and (DataCite only) publisher ROR and rights.
  `--registry datacite|crossref` (inferred from
  the flags); `--era` is Crossref-only. `--view original|enriched|compare` (DataCite only) mirrors
  the web Metadata view — Compare re-fetches the same DOIs enriched (`query=id:(…)&enriched=true`,
  batches of 100) and writes an original and an enriched block per target; `Metadata_View` and
  `Enriched_Records` columns, resume key includes the view. Polite pool via `CROSSREF_MAILTO` /
  `--mailto` (not hardcoded). Resumable like `comparePrepConnectivity.py`. Reuses
  the DataCite sampling from metrics-watch's `scoreRepository.py` and the Crossref sampling /
  `crToRecord` shape from the pages — keep the normalizers faithful to those.
- `plotConnectivity.py` — plots the `batchConnectivity.py` CSV as stacked
  Complete/Partial/Missing (green/gold/magenta) horizontal bars (needs matplotlib). Two views:
  `--institution TARGET` (all connectors for one target) and `--connector NAME` (one connector
  across all targets, ranked best-at-bottom), plus `--all-institutions` / `--all-connectors`
  loops. Bars are the distinct-entity distribution as a percent; `--era` selects when the CSV
  holds several; `--view original|enriched` likewise when the CSV came from a Compare run
  (enriched figures get an `_enriched` suffix).
- `batchCrossrefCompleteness.py` — batch companion to `crossrefCompleteness.html` (stdlib +
  a local `jq` binary). For a list of journals (ISSN) / members / RORs (`--issn`/`--member`/
  `--ror`/`--file`) it samples works exactly as the page does, ports `crToRecord` to Python,
  and scores the page's reduced catalog with the jq queries **verbatim** (same `countExpr`
  dedup + combined program as `scoreAllSpirals`). The catalog is **read from
  `crossrefCompleteness.html`'s `spirals-data` block** at run time, so there is no second copy
  to sync. One summary CSV (row per target × type × era: FAIR Total + every use-case average),
  `--concepts` for a per-concept CSV (the radar values), `--reports DIR` for per-target JSON in
  the page's `useCaseReport` format. Resumable like the other batch scripts. Verified to match
  the page concept-for-concept on a fully-fetched target (`ror:03yrm5c26`); keep the Python
  `cr_to_record` in step with the page's JS (a node diff of the two on the same raw works is a
  quick check). Polite pool via `CROSSREF_MAILTO` / `--mailto` (not hardcoded).
- `tips.html` / `tips.es.html` — **generated** collections of every tool's while-you-wait
  tips (English / Spanish). Never edit by hand: edit the tips array in the tool page (and
  its Spanish text in `tipsTranslations.es.json`, keyed by tool file + English label), then
  `python3 makeTipsPage.py` (use `--check` to detect drift or missing translations).
- `COMPLETENESS_HANDOFF.md`, `REPO_ACTIVITY_HANDOFF.md` — design/handoff notes; read the
  relevant one before deep work on that tool.

## Running / previewing locally

`file://` blocks the DataCite fetch — **always serve over http**:

```
python3 -m http.server 8000
# open http://localhost:8000/completeness.html
```

Example repository to test with: client ID `sjyq.oozvia` (Metadata Game Changers).
`.claude/launch.json` (untracked) configures the preview server. Don't commit `.DS_Store`.

## Use cases (the `completeness.html` catalog)

- **Source of truth is `spirals.py`** in the private `Metadata-Game-Changers/DataCiteRepositories`
  methodology (locally cloned at `~/GitRepositories/spirals/spirals/spirals.py`). Port query
  strings **verbatim** — do not hand-write or "improve" them.
- To add a use case: extract `{title, code, dialect, description, items:[{concept, jq_query}]}`
  from `spirals.py`, append to the embedded `<script id="spirals-data">` JSON in
  `completeness.html` **and** to `FAIR_spirals.json`, then add a color in `SPIRAL_COLORS`.
- **Validate every `jq_query` before embedding.** Run it under local `jq` (jq-1.6 is a good
  proxy for jq-web's stricter engine) against edge-case records (empty arrays, missing
  attributes, non-array/string values). Two known gotchas the lenient Python jq hides:
  1. Bare `count: if … end` fails to parse → wrap as `count: (if … end)`.
  2. Unguarded `has()` on a non-object throws and aborts the stream → lead with
     `(.x | type == "object") and (.x | has("…"))`.

## Scoring & UI model (completeness.html)

- Completeness per concept = admitted records / analyzed records (capped at 1).
- Use cases are grouped into four tabs: **FAIR** (feeds the headline Total), **Projects**,
  **SHARE** (five `SHARE_*` use cases built from existing items, sharescore.org framework),
  **Extras**. `TOTAL_CODES` defines which feed the repository Total. `weightedTotal(byCode,
  codes)` is the concept-count-weighted average; FAIR, Projects, and SHARE each show their
  own total, Extras shows none.
- DataCite API: send `&affiliation=true&publisher=true` (without them, publisher/affiliation
  concepts silently under-count). Optional `&resource-type-id=` and `&query=` filters.
- **Metadata view** (`?view=original|enriched|compare`, hero "Metadata" select): *Enriched* adds
  `&enriched=true` to the sample fetch (DataCite applies its metadata enrichments on the fly; the
  deposited record is unchanged, applied ids sit under `relationships.enrichments`). *Compare*
  fetches the sample as usual, then the enriched view of the SAME DOIs — `ids=` rejects
  `enriched=true` (HTTP 400), so batches of 100 go as `query=id:("a" OR "b" …)&enriched=true` —
  scores both, and shows original → enriched + gain everywhere (chips, table, dashed radar
  polygon, reports). The selection strip's "changed: resource type (n)" link opens the
  enrichment-detail modal (`enrichmentDiff`: leaf-level diff of original vs enriched attributes,
  arrays aligned by index → element · name · original · new · count · records; related-identifier rows have no
  enclosing name, so their name is the receiving record's DOI, linked to `?doi=…&view=compare`; same code in
  Connectivity). Both diff through `canonAttrs`, which cancels the enriched view's re-serialization
  quirks (coordinate strings → numbers, self-DOI dropped from `identifiers`, language eng → en,
  `schemaVersion` filled in, `contentUrl` null vs [], the `xml` serialization, DataCite's citation/usage counters) —
  extend it if a new non-enrichment difference shows up. Reports carry `metadataView`; the CSV summary writes two rows in Compare.
  Random sampling fires multiple draws and dedups by DOI id; it falls back to deterministic
  most-recent fetch when the matching total ≤ Max.
- Reports: JSON (mirrors `FAIR_spirals.json` structure + run stats) and self-contained HTML
  (plots + tables, `page-break-inside:avoid` for clean PDF printing). Filenames:
  `{repository-id}_useCaseReport__{YYYY-MM-DDThh}.{json|html}`. Raw metadata downloads as
  `{repository-id}__{YYYYMMDDThh}.json`.

## Verifying changes

Behavior (jq init, DataCite fetch, scoring, plots) can't be checked by reading code alone —
**serve the page and exercise it** (the browser-preview MCP works well). After editing the
loader, fetch, queries, or scoring, re-run against `sjyq.oozvia` and confirm the numbers.

## Git / PRs

- Branch off `main` for changes; keep PRs scoped to one logical change.
- This environment has **no GitHub credentials** (no `gh`, HTTPS prompts fail, SSH keys not
  registered). Commit locally; the maintainer pushes and opens/merges PRs via GitHub Desktop.
  Provide the push command + a `compare/main...<branch>` URL and a suggested PR title/body.
- End commit messages with: `Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>`
- Don't commit `.claude/` or `.DS_Store`.
