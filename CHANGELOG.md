# Changelog

All notable changes to the plugin are listed here, newest first. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the version numbers follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.7.0] - 2026-12-12

### Added

- The recap page's Graph tab lists the entity types with their counts in the panel beside the drawing, before anything
  is selected. Each type opens to the names of its entities, the most linked to papers first and at most 50, and a
  click selects one. A button on a selected entity, or a tap on the background, goes back to the list, which keeps
  the type you had open and leaves out the types the filter bar hides.
- The report that ends `read`'s extraction now names the new entities, grouped by type with one line per type, so you
  can check the extraction while the paper is fresh. The authors are given as a count, and a group of more than 8 is
  cut short; `graph.py list --paper PAPER --type TYPE` shows a group in full.
- `graph.py list` shows what the graph holds without a name to search for. Alone, it counts the entities of each type;
  `--type TYPE` lists those of a type, `--paper PAPER` lists what is linked to a paper, and the two can be combined.
  Each line has the id, the name, its other names and the number of papers it is linked to, the most linked first, cut
  after 50 lines unless `--all` is given. The `graph` skill now has Claude answer questions about the reading, such as
  "have we seen X?" or "which papers use Y?", from the graph before the web or memory.

### Changed

- `add` takes every link of the new entity in one command: `--link-to` and `--link-from` can be repeated and mixed, and
  each link takes its own `--source` and `--status`, in the order given. A link given twice is refused, and every link
  is checked first, so one refused link saves nothing.
- Adding an entity no longer asks about a similar name alone when the data already tells the two apart: an arXiv,
  Semantic Scholar, ORCID, GitHub or Hugging Face id that differs (for papers, only arXiv ids; never for authors, whom
  Semantic Scholar sometimes splits across two profiles), or, for a model, dataset, tool or method, names that differ
  only in a size or a version (`Llama-3.2-1B` and `Llama-3.2-8B`, `GPT-4` and `GPT-5`, `Mixtral-8x7B` and
  `Mixtral-8x22B`). A letter or a suffix (`GPT-4o`, `-Instruct`), a size written two ways (`8B` and `8.0B`) and a number
  before `shot` are still asked about. A tool that moved repository is now added as a new entity, and `dupes` doesn't
  list it, as it judges pairs by the same rules.
- Ids written another way, such as `S2:123`, a GitHub or DOI address, a link to a page of a repository or an arXiv id
  with its version, are one id. A link into a folder of a repository keeps the folder, and a link to a file keeps the
  file name, except a README, which is its folder, so two things in one repository are two ids.

### Fixed

- Stated preferences and ways of working are logged in `research/user-facts.md` whatever the session is about. Only
  questions about the plugin itself or its setup may be skipped; a session on debugging, testing the plugin or a
  release no longer counts as setup. The recap page also says when papers, pins or insights were added but no fact
  was logged for two days or more. The check that runs when Claude finishes a turn names the same gap when it asks
  Claude to log the session's facts.

## [0.6.3] - 2026-12-03

### Changed

- Searching and looking papers up no longer need a workspace.
- After extracting a paper, Claude goes through its tables and lists again, such as baselines, models, judges,
  tools and datasets, compares them with what is linked to the paper, and adds what is missing. Nothing in the graph
  can tell what a paper holds that it lacks, and a long text is easy to extract only in part.

### Fixed

- An arXiv search that finds nothing, because every plain word must appear, now says what to try: fewer words, or `OR`
  between alternatives in field syntax. The `arxiv` skill has an `OR` example, and a search already in field syntax gets
  no hint.
- After arXiv refuses a request (HTTP 403 or 429), the arXiv script sends nothing more to that host, from any workspace
  on the machine, for 15 minutes or for the wait arXiv asks for. Each refusal in a row doubles the wait, up to a day,
  and an answer from arXiv ends the run. The error says until when, so a session no longer keeps sending into a service
  that is down or has asked it to stop. The `arxiv` skill says to stop and tell you, and the `scholar` skill no longer
  sends Claude to arXiv when arXiv is the one refusing. A 429 is no longer retried. The record is kept in
  `~/.cache/paper-research/`, or in the workspace's `.cache` where a sandbox forbids that folder; to share it under the
  sandbox, allow that folder (see the security page).
- A command run outside the workspace could lead to a second, empty workspace, so that your lessons seemed lost. The
  lessons loaded at the start of a session now name the workspace, `init` prints the folder it sets up and refuses one
  inside another workspace, and the error for a missing workspace names the folder it looked in. The scripts and the
  debug log now tell a workspace the way the session does, by `research/user-facts.md`, so a project's own `research/`
  folder inside a workspace isn't taken for it.
- A search or lookup ended with a traceback when the folder that spaces requests (`.cache`, or
  `~/.cache/paper-research/` outside a workspace) couldn't be used. It now says which folder and why.
- A paper read or skimmed only in part, such as without its appendices, could be marked `done`. It is now marked
  `partial`, with the sections read in its summary.
- The artifact search could be skipped and reported as "not searched". That now needs something that stopped the
  search, such as a failed request.

## [0.5.0] - 2026-11-24

To update from 0.4.0: `arxiv.py paper` and `s2.py batch` now print `{"papers": [...]}`, so a `batch` file saved in
the old list form is refused by `graph.py standing`: run the batch again. A graph that holds one arXiv paper twice,
with and without a version, fails `validate` until the two entries are merged by hand; the
[troubleshooting page](docs/troubleshooting.md#the-knowledge-graph) has the steps.

### Added

- A paper status `partial`, for a paper read only in part, such as the abstract or a few sections, with the summary
  saying which. The recap lists a partial paper with nothing extracted under **Needs graph extraction**, and a paper
  still marked to read or skim, though things were extracted from it, under **Status out of date**.
- The recap's Activity tab counts the papers to skim and those read in part beside those to read.
- The `read` skill says what to do when there are more papers than a session can read in full: propose which to read
  in full and how to cover the rest, then say which were read how.
- `s2.py match TITLE` finds the paper whose title best matches. `graph.py standing` lists the papers it got no
  citation data for, and the recap skill looks each one up by title, since Semantic Scholar sometimes knows a paper
  under another id, such as ReAct (`ARXIV:2210.03629`). A paper it finds gets its Semantic Scholar id and counts, and
  its citation links at the next refresh. Without an API key, `match` reports a rate limit at once, like `search`.
- `plugin.json` declares the hosts the plugin's scripts contact under `network.hosts`: `arxiv.org`,
  `export.arxiv.org`, and `api.semanticscholar.org`. `claude plugin validate` lists them. The field doesn't allow or
  block anything, and a test keeps it equal to the hosts the scripts use.
- `SECURITY.md`, which says how to report a vulnerability privately and which versions get fixes. The security and
  troubleshooting pages link to it.

### Changed

- `arxiv.py paper` and `s2.py batch` print `{"papers": [...]}`, like `arxiv.py search`, instead of a bare list.
  `graph.py standing` reads that form. `s2.py paper` still prints its one record, with its citations and references.
- A failed command's debug event now says why: its `reason` is the first line of the error message, with quoted
  values, entity ids, paths, and query strings left out, as they can hold search text or your own words. A wrong
  flag is now recorded too, with its exit code 2. The debug dashboard lists failures by reason,
  counts `graph add`'s possible duplicates (exit 3) apart from failures, and points to the dashboards that show model
  calls, tokens, and cost.
- Error messages put the paths they name in quotes, so a path with spaces reads as one.
- The scripts take whole flags only: a shortened flag such as `--no` for `--note` is refused instead of guessed.
- `graph add` no longer holds a paper for a similar title when both papers have arXiv ids and they differ: an arXiv
  id names one work, so they are different papers. The same name, a shared id, or a different DOI still holds or
  refuses as before. An arXiv id is compared without its version, so `2401.12345v2` and `2401.12345` are refused
  as the same id. A graph that already holds one arXiv paper twice, with and without a version, now fails `validate`,
  and every graph command refuses it until the two entries are merged by hand in `research/graph/`: keep one entity,
  point the other's relations and any `distinct_from` mark that names it at the kept one, and drop a mark between
  the two. [Troubleshooting](docs/troubleshooting.md#the-knowledge-graph) has the steps.
- `graph add`'s debug event records how many possible duplicates it found and how many `--distinct` it was given, and
  the debug dashboard lists those adds under **Duplicate decisions by graph add**, so marking candidates in bulk
  can be seen.

### Fixed

- A paper no longer counts as extracted because another paper builds on it, uses it, compares with it, contradicts it,
  or relates to it: only links that start from a paper extract it. `graph.py islands` and the recap's **Needs graph
  extraction** list now show such a paper, and **Status out of date** no longer advises marking a paper nobody has
  opened as done.
- The recap's graph labels are larger and readable: they appear as you zoom in, instead of being drawn too small
  to read, and the selected entity and its neighbours are always labelled.
- `graph.py standing` and `cites` no longer stop with a traceback on a record whose `externalIds` isn't an object, or
  whose references or citations hold something other than papers, and a paper id or external id that isn't text is
  skipped, so one such record can't cost every other record in the file its counts. `s2.py match` says
  `unexpected response from the match endpoint` for an answer it can't read, and `match` with a blank title exits
  with a usage error.
- The debug dashboard's **Failed requests** no longer counts the two 404s that are answers: a title with no match
  (`s2.py match`) and a paper with no HTML version (`arxiv.py fetch`). Any other 404 still counts, as it more likely
  means a broken address. The **Hosts the plugin contacted** table lists every status. The telemetry page lists
  `graph add`'s `candidates` and `distinct` fields and the panel that shows them.
- The debug log now reaches a local telemetry stack from a Claude Code session. Claude Code removes every `OTEL_`
  variable from the commands and hooks it runs, so the plugin reads its own `PAPER_RESEARCH_OTLP_ENDPOINT`, set in
  the `env` block of `~/.claude/settings.json`; `OTEL_EXPORTER_OTLP_ENDPOINT` still works for scripts run in a
  terminal. Events go to `127.0.0.1` instead of `localhost`: the stack listens on IPv4 only, and on
  Windows `localhost` tried `::1` first and waited out the half-second timeout for each event.

## [0.4.0] - 2026-11-22

To update a workspace set up with 0.3.0 or earlier, delete the block between the `paper-research:begin` and
`paper-research:end` lines in `CLAUDE.md`, and the `permissions.ask` and `autoMode.soft_deny` entries that `init`
added to `.claude/settings.json`. Otherwise the old rules load as well.

### Added

- A `debug` skill and a debug log for finding out what the plugin did. `debuglog.py on` starts it and `off` stops it:
  it is off by default, and never turns itself off. While it is on, every script and hook records its commands,
  requests to arXiv and Semantic Scholar, and approval decisions in `research/.debug.log` (at most 4 MB, ignored by
  git), and sends the same events to a local OpenTelemetry collector when `OTEL_EXPORTER_OTLP_ENDPOINT` points at
  this machine. Events hold names, hosts, statuses, and timings, never notes or search text.
- A local telemetry stack for debugging: `telemetry/docker-compose.yml` runs Grafana with an OpenTelemetry
  collector on `127.0.0.1`, and [Telemetry](docs/telemetry.md) shows how to send Claude Code's events, metrics, and
  traces to it, and what to look for. It loads three Grafana dashboards: usage and security, service details, and
  the plugin's debug log.
- A `reported` status, for a claim checked against a source that only quotes another study, such as a survey's table
  of other papers' scores. It sits between `inferred` and `verified`: links, pins, and insights can carry it, a
  reported link's source names the document and the study it quotes, and the recap's Graph tab marks it as it marks an
  inferred link. Before, such a claim could only be marked `verified`.
- `graph.py link` upgrades an existing link given a stronger status, taking the new source, so a reported or
  inferred claim becomes verified once it is checked. A weaker or equal status changes nothing.
- [Graph schema](docs/graph-schema.md): the graph's exact format, with every entity field, relation, status, and rule
  `graph.py` enforces. A test checks it against the script. [Knowledge graph](docs/knowledge-graph.md) is shorter,
  and says each rule once.
- A `compared-with` relation between two works, for a baseline or a system a paper measures against, which used to
  become `related-to`.

### Changed

- Claude checks every number in a paper's analysis against the text before showing it, so a summary can't say "9 of
  12" when the table shows 8.
- `next` asks you to rate a few papers when none is rated, ranks by influential citations per month since publication
  instead of raw counts, and says when its candidates came from its own searches, which miss anything not on arXiv.
- Each version of a benchmark, dataset, or model is an entity of its own, never another version's alias. Claude decides
  each possible duplicate on its own and never marks a list of them distinct in one go.
- For a report with hundreds of authors, Claude links the lab as an organisation plus the leads or corresponding
  authors the report names.
- Setting up a workspace is one step that Claude runs: `/paper-research:init` creates the starter files in
  `research/` and `.gitignore` entries, and never touches `CLAUDE.md` or `.claude/`. There is no `!` command to run,
  and nothing to run after an update.
- The plugin's rules and `research/lessons.md` come from two `SessionStart` hooks, at the start of every session and
  after the conversation is compacted, in any folder with `research/user-facts.md`. They used to be a block in
  `CLAUDE.md`.
- Approval prompts come from a `PreToolUse` hook instead of ask rules in `.claude/settings.json`. It asks before an
  edit to `research/lessons.md` or `research/profile.md` of any workspace, matching the file itself rather than its
  spelling, and before a fetch from `arxiv.org`, `export.arxiv.org`, `api.semanticscholar.org`, `huggingface.co`,
  `github.com`, or `api.github.com`, reading the host the way a browser does. If it can't tell which file or address
  a call uses, it asks. It no longer covers `CLAUDE.md` and `.claude/`, which are left to Claude Code, and no
  auto-mode rules are written.

### Removed

- `init --dry-run` and `init --sandbox`. To use the sandbox, add the settings that the security page shows.

### Fixed

- After reading or skimming a paper, Claude sets its status to `done`. The `read` skill didn't say which status, so
  a finished paper could be set to `read`, which means still to read, and the recap counted it as to read. The
  `papers.md` template and the docs now say what each status means. In an existing workspace, a paper you finished
  that still says `read` counts as to read: set it to `done`.
- The recap's "Needs graph extraction" panel and the paper cards flag only finished papers with nothing extracted,
  and papers missing from the graph. They used to flag every paper only added to the reading list, whose extraction
  waits for `read`.
- A paper whose title breaks over two lines in arXiv's HTML, such as Reflexion (2303.11366), keeps its whole
  title as the first heading of the saved text and in the section list. It used to keep only the first line.

## [0.3.0] - 2026-11-17

### Added

- CI writes a complexity report to the job summary: for Python and JavaScript, the number of functions, the mean
  and highest cyclomatic and cognitive complexity, and the ten functions closest to the limits, so one that is creeping
  up is seen before it fails.
- A `Stop` hook (`hooks/hooks.json`) that checks the recap when Claude finishes a turn in a paper workspace. If a
  file the recap is built from changed since the page was last written, or the page was never written but the
  starter files were changed, it stops Claude once. Claude is told to log the session's questions and facts that are
  not yet in `research/user-facts.md`, including those from turns that changed no files, and to refresh the page
  with the `recap` skill. Before, both steps were rules in `CLAUDE.md` that a long chain of skills could drop. The
  command runs `recap.py --stop-hook` with `python3`, and falls back to `python`. It reads only the research files,
  writes nothing, and never asks twice in a turn.
- `arxiv.py search --until` limits results to papers submitted on or before a date, with `--since` for a range.
- `arxiv.py fetch --all-sections` lists every heading. By default `fetch` lists the title, the abstract, and the
  numbered sections, and says how many deeper headings there are, so a long paper's output stays short.
- `--brief` on `arxiv.py search` leaves out the abstracts, which are most of its output. `--out FILE` on `arxiv.py`
  `search` and `paper`, and on every `s2.py` command, saves the JSON to a file as UTF-8 and prints only its path.
  The file must be inside `research/`, or in a temporary folder outside the workspace (the system's, and `/tmp`
  outside Windows; a `.json` or `.txt` file there). It is never `CLAUDE.md`, `.mcp.json`, `lessons.md`, `profile.md`, or a file
  inside `.claude/` or `.git/`, in any letter case and in any project. `graph.py standing-due` follows the same rule
  for the file it writes.
- `graph.py link` refuses a relation between entity types it can't join, such as a concept `authored-by` an author,
  and says which types the relation joins. `graph.py validate` lists older links between the wrong types without
  blocking the graph.

### Changed

- The plugin is licensed under Apache 2.0 instead of MIT, with a `NOTICE` file. Versions 0.1.0 and 0.2.0,
  released under MIT, are also available under Apache 2.0.
- The docs gain `docs/architecture.md`, with a component diagram, what each part writes, the trust boundaries,
  and the design decisions. The README is shorter and shows the recap page's graph: the paper-to-graph diagram
  moved to `docs/knowledge-graph.md`, and the protections table and workspace layout to `docs/security.md` and
  `docs/workspace.md`. CONTRIBUTING says mutation tests run locally.
- The `read` skill extracts every dataset, model, method, tool, and concept with a role in the paper, including the
  baselines it compares against and the models it runs or uses as judges, and adds the paper's authors if they're
  missing. A name cited only in related work is still skipped. `graph.py validate` lists any paper with no
  `authored-by` link, and `read` runs it, so missing authors are caught in the same turn. A work with no author to
  record, such as an anonymous submission, says why with `graph.py update --no-authors`. `validate` shows each
  such reason, and the reason is dropped when the paper gets an author. In a graph with papers saved
  without authors, the first `read` adds the authors of all of them, which can take one longer turn.

- `arxiv.py` and `s2.py` remove invisible characters (tag characters, variation selectors outside the emoji range,
  zero-width spaces, direction marks and overrides, the deprecated format characters, interlinear annotation
  anchors, and the byte order mark) from every title, abstract, summary, author name, and field name they print or
  save with `--out`, in every command. The count goes to the error output, and the `arxiv` and `scholar` skills tell
  Claude to tell the user when tag characters or variation selectors were among them. Before, only `arxiv.py fetch`
  cleaned the text it saved. Both scripts use one function: `s2.py` now takes `write_output` from `arxiv.py`. Joiners
  and emoji selectors stay.
- `graph.py unlink` and `graph.py remove` warn about each entity other than a paper that they leave with no links.
  They still succeed, and `graph.py validate` lists any that are left.
- `graph.py add` saves an entity with its first link, given with `--link-from ENTITY REL` or `--link-to REL ENTITY`
  and `--source` and `--status`. Every type but a paper needs one, so an entity can no longer be left with no
  link when a later `link` is skipped or fails. `graph.py validate` lists any entity other than a paper with no
  links, and the `read` skill runs it after each extraction.
- The recap page's Activity tab lists every line of `user-facts.md` with its type, not only the questions. A question
  that was logged as an interest used to be missing from the page.
- With the sandbox on, `init` also stops sandboxed shell commands from writing anything in `.claude/`, where the
  settings and approval rules live. Run `init` again to add it to an existing sandbox. Claude Code's file tools were
  already covered by an approval prompt.
- Without an API key, the `scholar` skill says how to rank papers when `search` is refused: find candidates with
  `arxiv` `search`, look up their citation counts in one `batch` call, and say that the queries decided what could
  appear. It also says that a free API key gives a better answer, and that counts for recent papers show early
  traction, not influence.
- The `read` skill checks papers that came from a search or a ranking before reading them, stops to ask when a text is
  far longer than a paper or has chapters, reads a long work chapter by chapter, and says whether a Hugging Face
  download count is for all time or the last 30 days. The `next` skill checks each pick the same way.
- Without an API key, `s2.py search` reports an `HTTP 429` at once instead of retrying for up to 90 seconds, so
  the switch to arXiv search is quick. Other commands still retry.
- The `read` skill searches for code and data by the paper's title, says "not searched" for any place it couldn't
  search, and says which parts of the paper it read, marking claims from unread parts as unverified.
- The `add` skill keeps Semantic Scholar's spelling of an author's name, and adds arXiv's spelling as an alias.
- The `next` and `scholar` skills use a search with a year or date range for "similar papers from a period",
  because recommendations can't be limited to dates.

### Fixed

- The docs describe the current graph flow (each entity added with its first link, relation types checked,
  `validate` after each extraction), the `Stop` hook, and the invisible characters the scripts remove from what they
  print. Troubleshooting covers the new graph messages, and the test commands include `tools/test_*.py`.

## [0.2.0] - 2026-11-12

### Added

- Citation standing: a paper in the knowledge graph can keep its citation count, influential citations, venue,
  and year, with the date they were checked. The recap page shows them, how often a paper comes up in your own
  collection, and a menu to sort papers by reading status, most cited, most cited per year, or most connected.
- `s2.py batch --ids-file` sends any number of papers, 500 at a time, and keeps what it fetched if a later request
  fails.
- `s2.py batch --with-references` also fetches each paper's reference list. `graph.py standing` then saves the
  counts and adds a `cites` link from each paper to every paper in the graph that it cites, so reading a paper
  takes one Semantic Scholar request instead of three. `graph.py standing-due` lists the papers whose counts are
  missing or old.
- One table for every list of papers, with the columns `Published | Title | ID | Citations | Topic | Note`. Each
  paper from `arxiv.py` and `s2.py` comes with a ready `link` for the ID column, and the whole rule is in the
  workspace rules and in each skill that lists papers.
- `graph.py search` shows a paper's saved citation count and the date it was checked.
- `fetch` and `pdf` print a `next` reminder to follow the `read` skill, so a paper fetched any other way still
  reaches `research/papers.md` and the graph.
- `tools/run_mutation.py --workers N` tests N mutants at once.

### Changed

- `graph.py link` refuses a `verified` link whose source names no document, such as a reason in prose. Mark it
  `inferred` instead. `graph.py validate` lists older links that break the rule and exits with 1, without
  blocking the other commands.
- The `read` and `arxiv` skills name "analyze" and "review" as reasons to use `read`.
- The `read` skill chooses each link's status on its own, and reports a failed citation step in the same reply,
  with the error.
- The recap page says "nothing extracted yet" for a paper that was saved but never read.
- Every module is held at 0% surviving mutants.

### Fixed

- `tools/hooks/pre-commit` and `tools/gitleaks.py` are executable again. Git ignores a hook that isn't
  executable, so the secret scan didn't run for contributors on Linux and macOS.

## [0.1.0] - 2026-11-11

First release: the `arxiv`, `scholar`, `read`, `add`, `next`, `pin`, `insight`, `graph`, `recap`, and `init`
skills, with plain-file notes in the workspace, a knowledge graph with duplicate checks, and the recap page.

[Unreleased]: https://github.com/marfago-labs/paper-research/compare/v0.7.0...HEAD
[0.7.0]: https://github.com/marfago-labs/paper-research/compare/v0.6.3...v0.7.0
[0.6.3]: https://github.com/marfago-labs/paper-research/compare/v0.5.0...v0.6.3
[0.5.0]: https://github.com/marfago-labs/paper-research/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/marfago-labs/paper-research/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/marfago-labs/paper-research/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/marfago-labs/paper-research/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/marfago-labs/paper-research/releases/tag/v0.1.0
