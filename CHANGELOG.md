# Changelog

All notable changes to claude-code-docs will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [3.0.0] - 2026-12-05

The specialists release. Four plugin subagents take on jobs bigger than one
lookup: a docs researcher that Claude hands multi-page questions to, a
config auditor behind `/docs audit`, a feature scout behind `/docs unlock`,
and a migration guide behind `/docs upgrade-check`. The plugin is also
renamed from `claude-docs` to `live-docs`, which changes its install string
and every namespaced name, so existing installs need the one-time migration
described under Breaking Changes. That break is why this release is 3.0.0
rather than the 2.2 the 2.1.0 entry announced.

### Breaking Changes
- **The plugin is now called `live-docs`.** `claude plugin validate` refuses
  plugin names that start with `claude-`, so the plugin is renamed. The
  install string is `live-docs@claude-code-docs`, agents are addressed as
  `live-docs:<agent>`, and the router's full name is `/live-docs:docs`;
  skill names, the marketplace name, and `~/.claude-code-docs` are
  unchanged. Entries for earlier releases keep the old `claude-docs:` and
  `claude-docs@` names. `marketplace.json` gains a `renames` map from the
  old name to the new one, so Claude Code v2.1.193 or later carries an
  enabled `claude-docs@claude-code-docs` setting in user, project, or local
  settings over to the new name. Existing users run
  `/plugin marketplace update claude-code-docs` once and then start a new
  session, which loads `live-docs` and rewrites the key; no install command
  is needed. Background auto-update is off for this marketplace unless a
  user or an admin turns it on, so the old version keeps working until they
  refresh and start that new session. `UNINSTALL.md` gives the order that
  removes a pre-3.0 install: refresh, start a new session, then uninstall
  `live-docs`. Claude Code older than v2.1.193 ignores `renames`, so those
  users update Claude Code first. Claude Code rewrites the key in a
  project's committed `.claude/settings.json` too, and the team commits that
  change. A test pins the name in both manifests, the map, and the absence
  of the old namespace and install string from the text files under
  `plugin/`, from `README.md`, `UNINSTALL.md`, `install.sh`, `uninstall.sh`,
  and `index.html`, and from `CONTRIBUTING.md`, `ARCHITECTURE.md`,
  `CLAUDE.md`, and the workflows under `.github/`. The social card
  (`og-image.png`) and the reinstall hint `uninstall.sh` prints show the new
  install command.

### Added
- **`docs-researcher` agent and a delegation rule.** When a question needs
  more than three pages, spans the API and Claude Code, is a comparison, or
  asks for "everything about" a topic, the `claude-docs` skill hands it to
  the `live-docs:docs-researcher` subagent, which reads the pages in its
  own context and returns one cited synthesis with a "what the docs don't
  say" section. Lookups that need at most three pages and hit no other
  trigger stay inline.
- **`/docs audit` and the `config-auditor` agent.** A new
  `claude-docs-audit` skill lists which Claude Code config files exist
  (settings, memory, `.mcp.json`, project agents and skills) without opening
  them, then hands the list to the `live-docs:config-auditor`
  subagent. It checks each entry against the current docs and reports it as
  Invalid, Deprecated/superseded, Security, Missing recommended, or Fine:
  each problem with a citation and a suggested diff, each Fine entry with
  its citation, and anything the docs don't cover in its own section. The
  agent has no Write or Edit tool and is instructed never to change the
  user's files or run the commands it finds in their config; every fix is a
  diff for the user to apply.
- **`/docs unlock` and the `feature-scout` agent.** A new
  `claude-docs-unlock` skill hands a description of work you do by hand, a
  script or project to read, or both, to the `live-docs:feature-scout`
  subagent. It returns at most seven ranked items, each pairing the manual
  task with a documented Claude Code or API feature, the one config line or
  command that sets it up, and a citation, plus what you already use well.
  The agent has no Write or Edit tool and is instructed never to change your
  files.
- **`/docs upgrade-check` and the `migration-guide` agent.** A new
  `claude-docs-upgrade` skill diffs the docs manifest over a window
  (`--since`, default 30 days) and hands the diff to the
  `live-docs:migration-guide` subagent. It reads the changed pages that
  describe changes (changelogs, release notes, and deprecation, migration,
  upgrade, API versioning, and what's-new pages, at most six of those that
  do not date their entries), greps your project for the identifiers they
  rename, remove, or change (skipping `node_modules`, `.git`, and what the
  ignore rules of the project and of the git repository holding it
  exclude), and returns a checklist of `file:line` locations, each with
  what changed, a citation, and a suggested edit; when nothing is affected
  it says so and lists the changes it considered. The agent has no Write or
  Edit tool and is instructed never to change the user's files.
- **Agents get only the tools they use.** Each plugin agent sets
  `tools: Bash, Read, WebFetch` and lists Write, Edit,
  NotebookEdit, and Agent in `disallowedTools`, so none of them can use
  Claude Code's editing tools, start a nested subagent, or reach MCP,
  skill, search, messaging, or scheduling tools. Bash stays for the docs
  scripts, so keeping the user's files unchanged still rests on the
  agents' instructions; WebFetch stays for the fallback the agent prompts
  describe when a docs page cannot be fetched.
- **A landing page for the project.** `index.html`, which in 2.1.0 showed
  the install commands and redirected to the GitHub repository, is now the
  project's landing page, with an `og-image.png` social card for link
  previews. It shows live index statistics read from `paths_manifest.json`,
  searches `search_index.json` in the browser, and gives each specialist
  agent a card: what it is for, how to call it, and a short sample of its
  report, labelled illustrative. Its "Watch it work" hook demo was
  rewritten around an original guard script, in our own words, and cites
  the hooks guide. A test pins the agent cards, their call forms, the
  sample headings, and the citations.
- **Shellcheck in CI, and more shell tests on macOS.** The test workflow
  now lints the plugin and installer scripts at `--severity=warning`, the
  same gate contributors run locally. The macOS job, which runs the
  shell-script tests against BSD userland, now also runs the tests for the
  audit's config discovery, the commands the upgrade check quotes, the
  installer's and uninstaller's non-interactive output, and the stderr of
  both search scripts. The search-script tests find a `jq` installed outside
  `/usr/bin`, such as Homebrew's, instead of failing without it.
- **Contract tests for plugin agents and the `/docs` router.** Every agent
  under `plugin/agents/` must parse, use only the frontmatter fields Claude
  Code supports for plugin agents, pin `model: opus`, allow exactly
  Bash, Read, and WebFetch through `tools`, deny Write, Edit,
  NotebookEdit, and Agent, and carry the docs-access, citation, and
  locality contract; the
  router's help block and its routes are checked for one-to-one parity.
  Cross-checks confirm that every agent a skill delegates to exists and
  every agent is reached from some skill, and that every skill a route
  hands off to exists and the router's description lists exactly those
  skills. A six-page invented fixture runs every command the researcher
  prompt quotes, and an invented docs clone and project run the diff,
  page-filter, and project-search commands the upgrade check quotes.

### Changed
- **The README documents the specialist agents.** A new Specialist Agents
  section above Interactive Courses gives each agent a paragraph and its
  call forms, and says what the agents can change and where the files they
  read go; `What You Get` gains a bullet for them and the usage block lists
  the three new routes.
- **The README's architecture section no longer quotes a metadata size.**
  The manifest and search index grow with the documentation set, so a fixed
  size goes stale; the figures in that section's prose and comparison table
  are gone. The clean-machine measurements further down keep the page count
  they were taken at, and the cache and clone sizes are now ranges that
  cover the docs set growing from 838 to 1,220 pages (clone 4–7 MB, cache
  50–80 MB). The README also gives
  the one-time download of the clone's full history that the first check of
  recent doc changes makes, and lists `/docs status` among the direct
  lookups.
- **`CLAUDE.md` covers the agents.** The maintainer notes list the three
  new skills, the four agents, and the delegation rule.
- **Plugin metadata mentions the agents.** The `plugin.json` and
  `marketplace.json` descriptions say the plugin ships specialist agents,
  and the `/docs` router's description lists the skills behind the new
  routes.
- **More places give the pre-3.0 upgrade step.** `install.sh` tells anyone
  who had the plugin before 3.0 to run
  `/plugin marketplace update claude-code-docs` and then start a new Claude
  Code session, the `/docs uninstall` route points them to `UNINSTALL.md`,
  and the landing page's Teams snippet tells a team that committed the old
  `enabledPlugins` key that Claude Code rewrites it, so they commit the
  change.
- **`/docs what's new` and the changelog report read a narrowed diff.**
  What's new read the text form of `manifest-diff.sh`, a category, title,
  and URL for every page that changed, near 100 KB over a busy week; it
  now prints a total for each kind of change, a count for each category,
  and at most 8 pages per category (kind, category, title). The changelog
  report read the `--json` form, every field of every changed page, which
  over the same week runs to hundreds of KB; it now gets page counts per
  kind and category, then at most 5 pages for each kind and category
  (category, filename, title, URL).
- **The grep-fallback search test can fail.** The 2.1.0 test of the
  fallback search over the cache used 30 files, too few to fill a pipe,
  so it also passed against the script before that release's fix. It now
  uses 2,500 cache files and fails against that script.

### Removed
- **The `plugin/agents/.gitkeep` placeholder.** It kept the empty
  directory in 2.1.0; the four agent files live there now.

### Fixed
- **The SessionStart hook works when the plugin path has a space.**
  `hooks.json` now wraps `${CLAUDE_PLUGIN_ROOT}` in double quotes. Before,
  a plugin path containing a space split the command and the hook failed
  to start; it also cleared the `claude plugin validate` warning about the
  unquoted placeholder. The quoting changes none of the hook's messages. A
  test pins the quoted command, runs it from a path with a space, and
  checks that the hook's timeout exceeds the script's own time budget.
- **Broad fuzzy searches printed `sort: write failed: Broken pipe`.** The
  2.1.0 fix quieted the content search only; `fuzzy-search.sh` had the same
  sort feeding `head`, and now drops that sort's stderr too. A test runs a
  query that matches thousands of pages and checks that stderr is empty.
- **`install.sh` no longer calls plugin users' settings legacy.** It
  grepped the whole of `~/.claude/settings.json` for `claude-code-docs`,
  which also matched the plugin's own `enabledPlugins` entry, so anyone
  with the plugin enabled was told to clean up legacy artifacts. It now
  looks only for a `PreToolUse` hook whose command names
  `claude-code-docs`, the entry its cleanup removes.
- **The SessionStart hook no longer blames another session for an
  unfinished install.** When a first-run clone failed but its directory
  stayed behind, the hook said another session was installing the docs. A
  clone killed before git could clean up leaves the same directory with no
  other session involved, so the message now says the install did not
  finish and that another session may still be installing it. The next
  session start completes the install either way. A test ends a clone of
  the hook's own with the timeout's KILL, with no other session running,
  and checks that the message does not say another session is installing.

## [2.1.0] - 2026-09-17

A polish release from a clean-machine walkthrough of the install path. Three
small things a first-time user could hit are fixed, the `/docs` help block now
lists every route it can actually take, the README carries install numbers
that were measured rather than estimated, and the plugin gains an (empty for
now) `agents/` directory in preparation for the 2.2 specialist agents.

### Fixed
- **Two sessions starting at once no longer report a failed install.** When two
  first-run sessions raced, the second `git clone` aborted within milliseconds
  because the first had already created the directory, and the hook told the
  user the install had failed while it was in fact completing next door. The
  hook now recognises a surviving directory as a sibling's clone (git removes
  a directory it created itself when a clone fails), waits a bounded moment
  for the manifest inside the hook's time budget, and reports "installed" or
  "another session is installing" honestly. Verified with real concurrent
  runs; messages on every other path are byte-identical.
- **`uninstall.sh` told the truth only interactively.** Run without a terminal
  it keeps the local docs and prints a manual hint, but still ended with
  "Uninstall complete." The closing line now says what happened and where the
  docs were kept, and the manual `rm -rf` hint is shell-quoted so it is safe
  to paste whatever the home directory path contains.
- **Broad searches printed `sort: write failed: Broken pipe` on stderr.** The
  content search ignores SIGPIPE so it survives an early-closing reader, and
  child processes inherit that, so the sort feeding `head -20` complained on
  any query with more candidates than a pipe buffer. Both ranking pipelines
  are quiet now; genuine errors (no index and no cache, no keywords) still
  report on stderr with exit 1.

### Added
- **`/docs status`** runs `fetch-docs.sh status` and presents its five
  counts (manifest pages, syncable, cached, pending, stale), explaining that
  its exit code 2 means "pages pending" rather than an error.
- **`plugin/agents/`** scaffold, documented in the maintainer topology, ready
  for the auto-namespaced `claude-docs:*` agents that ship in 2.2.

### Changed
- **The `/docs` help block lists every route.** `--stats` and `uninstall` were
  routed but never advertised; they are now, alongside `status`.
- **README install numbers are measured.** Three fresh-machine runs against
  the 838-page manifest: first session ready in 1–2 s, full page cache in
  about 45–50 s, cache about 50 MB, metadata clone about 4–5 MB (the clone
  size in the comparison table moves from ~3 MB to ~4 MB accordingly).
- New offline tests cover the hook race, the uninstaller's non-interactive
  output, and the search script's stderr on both search strategies.

## [2.0.3] - 2026-09-17

Three CI workflows had been red for weeks without biting: the 3-hourly manifest
update wedged on an upstream reorganisation, the daily URL validation died on a
shell pipe race before checking anything, and the macOS harness pinned a page
filename that had moved. All three are fixed, and the manifest safeguards that
caused the wedge are reworked so an upstream move can no longer lock the
pipeline without an operator lever to unwedge it. Every guard was verified by
execution against the real committed manifest, on both jq 1.6 and 1.7.1.

### Fixed
- **Manifest update wedged since 2026-09-10.** Anthropic moved the Admin API
  reference (`api/admin/*` → `api/beta/organization/*`). The old pages failed
  to fetch, were carried forward as `stale`, then dropped out of discovery on
  the next run — 133 of 965 pages, 13.8%, over the 10% removal ceiling. Because
  the committed manifest never advanced, every later run re-tripped the same
  guard. Entries already `stale`/`failed` in the previous manifest no longer
  count as removals (their disappearance confirms an upstream removal rather
  than signalling a broken discovery source), and the ceiling is measured
  against the previously-live population so dead entries cannot pad it.
- **Daily validation died on `shuf | head`.** Under `set -o pipefail`, `head`
  closing the pipe after 30 lines gave `shuf` an EPIPE once the URL list passed
  the 64 KiB pipe buffer, killing the job before a single URL was checked. The
  sampler now uses `shuf -n 30`, samples only pages the manifest marks `ok`,
  and fails closed on an empty sample.
- **Search-quality harness expected a moved page.** `docs/en/about-claude/
  models/overview` is now `docs/en/models/overview`; the expectation follows.
- **Corrupt-manifest check was unreachable.** A v2 manifest holding a
  non-object page entry now fails closed in `load_manifest()` with the
  safeguard banner, instead of an incidental `AttributeError` in the first
  consumer. A legacy manifest with odd entries is still treated as empty.
- Quoted the two `$GITHUB_OUTPUT` redirects in `update-docs.yml` (actionlint
  SC2086).

### Added
- **Stale-share ceiling** (`MAX_STALE_PERCENT`, 25). A manifest with more than
  25% of its documentation pages carried forward as `stale`/`failed` is never
  committed. This closes the gap the stale-exclusion rule opens: a partial
  fetch outage can no longer commit a mostly-dead manifest that the next run
  could then drop "for free". Both bounds are per transition; the fetched-OK
  floor (250) and discovery floor (200) are the absolute backstops.
- **One-shot operator override.** The stale-exclusion rule only helps when
  upstream redirects a block one run before delisting it. If both land in the
  same deploy, those pages go `ok` → absent in a single run and the 10% guard
  trips every run thereafter. A manual `update-docs` dispatch now takes a
  `confirm_removals` input (`DOCS_CONFIRM_REMOVALS=1`) that allows that
  removal for one run, logging every removed URL; the stale-share ceiling and
  fetched-OK floor still apply, and scheduled runs never set it.
- **Full jq mirror of the transition guard in CI.** `update-docs.yml` now
  re-checks all three rules (fetched-OK floor, stale share, live removals
  against the `HEAD` manifest) before committing, so the workflow fails closed
  even if the Python guard is bypassed. Both sides share one definition of a
  live page, a dead URL (dead only when every row carrying it is stale/failed),
  and a corrupt manifest; the mirror honours the same override.
- **Parity and execution tests.** Each jq constant is pinned to
  `scripts/fetcher/config.py` by an integration test, and the safeguard step
  body is extracted from the workflow YAML and executed under `bash -eo pipefail` in a
  throwaway git repo across boundary, corruption, override, and first-run
  scenarios. The test workflow re-runs those tests under sha256-pinned jq 1.6
  and 1.7.1 release binaries, so the cross-version claim is enforced by CI
  rather than asserted. 200 → 241 tests.

### Changed
- `ARCHITECTURE.md` and `CLAUDE.md` safeguard sections describe the three
  rules, the shared semantics, the per-transition nature of the bounds, and
  the known residual with its lever.
- README no longer states a page count; upstream adds, moves, and prunes pages
  without notice, so any number is stale by the next run. The Awesome badge now
  links to the Awesome Claude Code list that mentions this project.

## [2.0.2] - 2026-08-04

Background-sync lock rework from issue #28 (PR #32), the search-index
stale-ratio ceiling from issue #29 (PR #34), and the low-severity backlog
from issue #30 (PR #34). Bot reviewers converged on approve with no
substantive findings; adversarially verified by execution.

### Added
- **Stale-ratio ceiling on the search index** (#29). Carry-forward keeps search
  usable through doc-site outages, but it also satisfied the content-share
  guard — so a standalone index build over a mostly-missing scratch dir could
  publish a largely-stale index silently. The build now refuses when more than
  half the records were carried forward from the committed index
  (`DOCS_INDEX_MAX_CARRY_SHARE`, default `0.5`; `1` disables). Carry-forward
  itself is unchanged.
- **Shell/Python host-allowlist parity test** (#30): `ALLOWED_HOSTS`
  (fetch-docs.sh) and `ALLOWED_DOMAINS` (fetcher config) are now locked
  together by a unit test, so the two spellings of the fetch-domain contract
  cannot drift silently.

### Changed
- **Sync uses a true worker pool** (#30): `xargs -0 -n1 -P` keeps all parallel
  slots busy instead of the old batch loop, where every batch waited on its
  slowest fetch. The lock heartbeat moved from the batch boundary to per-page.
- **`fuzzy-search.sh` rewritten as a single awk pass** (#30): ~17s per query
  (≈7,000 grep forks over 725 pages) down to ~0.03s, identical rankings (one
  provably-unreachable scoring branch dropped rather than ported). This
  unblocked wiring the `test-skills.sh` search-quality harness (64 checks,
  ~10 min before, ~12s now) into CI as part of the macOS shell job.
- **`prune` now clears orphaned `.tmp.*` files** (#30) older than an hour —
  a killed fetch's leftovers were previously invisible to the `*.md` glob.
- **`install.sh` keeps a still-shallow clone shallow** (#30): updates fetch
  with `--depth 1` unless manifest-diff.sh already deepened the clone, instead
  of unconditionally downloading every intermediate metadata commit.
- **Quick-validate sampling re-seeded per run** (#30): the awk shuffle mixes
  the PID into the seed, so two runs in the same second no longer sample
  identical pages.
- **CI dedupe** (#30): `coverage.yml` (a strict subset of `test.yml`, which
  already enforces the 50% floor) removed; ~180 lines of dead mirror-era
  sitemap discovery functions deleted; `pyproject.toml` version aligned with
  the plugin (2.0.1) and the requests pin/floor cross-referenced between
  `pyproject.toml` and `scripts/requirements.txt`.
- **Legacy-hook cleanup hardened** (#30): the settings.json jq filter in
  `install.sh`/`uninstall.sh` `tostring`-coerces a non-string `.command`
  instead of erroring the whole filter (the two copies are deliberately
  duplicated — both scripts run standalone — and now say so).

### Fixed
- **Sync is now single-flight for every caller.** The lock moved from the
  SessionStart hook into `fetch-docs.sh sync` itself, so direct CLI syncs and
  `--background` children are covered, not just the hook path. The lock is
  PID-owned (`cache/.sync.lock/pid`) with a per-batch mtime heartbeat.
- **A slow first sync can no longer lose its lock.** The blind 30-minute mtime
  reaper is gone; a held lock is reaped only on evidence — dead owner PID, a
  pidless lock older than a minute, or a 30-minute-idle mtime despite a "live"
  PID (recycled-PID backstop). Reaping goes through an atomic rename so two
  contenders cannot double-reap.
- **EXIT-trap cascade closed.** Lock release is owner-checked, so a sync whose
  lock was reaped and re-acquired by a successor can no longer remove the
  successor's lock on exit. A plain file left at the lock path is reaped
  instead of silently disabling every future sync.
- **Crash-cleanup rescue hardened.** A racing sync child's recreated cache
  scaffolding (`.meta/`, `.sync.lock/`) no longer defeats the rescue of a
  populated parked cache during self-heal; a disk-full lock backout reports a
  distinct error instead of "another sync is already running"; lock cleanup
  works on BSD userland (`rm -rf` cannot remove unreadable directories there).

## [2.0.1] - 2026-08-02

Deployment-hardening release: no new features, all fixes from an exhaustive
5-domain code review of v2.0.0 plus an adversarial re-review of the fixes.

### Fixed
- **macOS sync now works.** The page-fetch job pool no longer relies on `xargs -I`
  (BSD's 255-byte replacement limit made one page permanently unsyncable), the
  validator no longer uses `mapfile`/`shuf` (dead on stock macOS bash 3.2), and a
  new `shell-macos` CI job runs the shell suite under BSD userland on every PR.
- **Session-hook wedge fixed.** The SessionStart hook timeout (15s) was below its
  own 30s clone budget and could wedge installs forever; now 45s. The self-heal
  path re-clones a corrupt install, verifies git resolves to the docs directory
  itself (a lost `.git` under a git-managed `$HOME` previously risked
  hard-resetting the *user's* repo), preserves untracked `cache/` and `courses/`
  across the swap, and never nests a fresh clone inside a half-deleted one.
- **No more no-op updates every 3 hours.** The metadata workflow compares
  manifest/index against HEAD ignoring only the `generated_at` line, so a commit
  (and every user's session-hook update) happens only when content actually
  changed (~2,900 churn commits/year eliminated).
- **Search results no longer degrade during doc-site outages.** The search index
  carries forward the previous entry for pages whose fetch failed, guarded by a
  content-share floor; safeguard counts now use real per-run fetch successes
  (changelog excluded, single owner) and run before anything is written.
- **Security hardening.** Real DTD/ENTITY rejection over the full sitemap content
  (the previous 2 KB prefix check was bypassable with comment padding; before
  that, defusedxml kwargs passed to stdlib ElementTree were silently dead);
  manifest-filename traversal guard; `ALLOWED_DOMAINS` actually enforced;
  redirects uniformly treated as fetch failures across client, fetcher, and the
  daily reachability monitor.
- **Discovery is fail-closed with retries.** A dead discovery source (sitemap or
  llms.txt) aborts the run instead of silently dropping its pages; transient
  errors are retried with backoff first so a single CDN blip doesn't kill a run.
- **CI honesty.** Removed `|| true` around tests, the hardcoded fake coverage
  number, and deprecated upload actions; coverage gate now reflects reality;
  workflow actions SHA-pinned; PR workflows gated for forks; `manifest-diff.sh
  --since` no longer hangs; installer jq crash on partial hook entries fixed.

### Removed
- Dead v1 legacy layer (`scripts/claude-docs-helper.sh` + template and the tests
  pinning them) and the model-facing examples that still taught the v1 mirror
  workflow with fabricated URLs — regenerated from the live manifest.

## [2.0.0] - 2026-07-31

### Breaking Changes — v1 *mirror* → v2 *manifest + client fetch*
- **No documentation prose is committed anymore.** The repo now ships only metadata (`paths_manifest.json` + `search_index.json`); the actual `.md` pages are fetched at runtime from Anthropic's servers into a local cache at `~/.claude-code-docs/cache/`. See `ARCHITECTURE.md`.
- **One-time automatic re-sync on upgrade.** The SessionStart hook now runs `git reset --hard origin/main` (was `git pull --ff-only`). This absorbs the metadata-only cutover (and the later history rewrite), deletes the stale tracked `docs/*.md` left over from old mirror-era clones, and preserves your untracked `cache/` and `courses/`. Nothing to do — it happens automatically on your next session.

### Changed
- **`/docs` is now a Skill, not a flat command.** `plugin/commands/docs.md` → `plugin/skills/docs/SKILL.md` (`disable-model-invocation`, so it fires only on an explicit `/docs`; auto-discovery stays the `claude-docs` skill's job). Invocation is unchanged — bare `/docs …` still works, plus the namespaced `/claude-docs:docs`.

### Migration notes (only if you used the older *script* install)
- Remove the stale personal command so it can't shadow or conflict with the plugin's `/docs`: `rm -f ~/.claude/commands/docs.md` (or run `~/.claude-code-docs/uninstall.sh`, which also clears legacy hooks from `~/.claude/settings.json`).
- Then install the plugin: `/plugin marketplace add costiash/claude-code-docs` then `/plugin install claude-docs@claude-code-docs`.

## [1.1.0] - 2026-03-28

### Added
- **`claude-docs-course/` interactive course skill**: Generates self-contained HTML courses on any Claude documentation topic
  - 4-phase pipeline: Topic Discovery → Curriculum Design → Build (module by module) → Review & Open
  - **Obsidian & Amber design theme**: Dark obsidian backgrounds, warm amber accents, Instrument Serif + Outfit typography, grain textures, glass-morphism effects
  - `references/design-system.md` — Complete CSS design tokens for the Obsidian & Amber theme
  - `references/interactive-elements.md` — 18 interactive element patterns including Protocol Conversations, code translations, quizzes, data flow animations, glossary tooltips
  - `examples/course-from-docs.md` — Worked example for hooks course generation
  - Courses saved to `~/.claude-code-docs/courses/<topic-slug>.html`
- **`claude-docs-changelog/` report skill**: Generates HTML changelog reports of recent documentation changes
  - Discovers changes via git history, categorizes by doc type, summarizes key updates
  - Each entry includes a "Create Course" button that copies `/docs --course <topic>` to clipboard
  - Obsidian & Amber themed to match courses
  - `examples/changelog-report.md` — Worked example
- **Post-response course prompt**: After every docs response, an emphasized prompt invites users to generate an interactive course on the topic
- **`/docs --course <topic>`** route: Direct course generation via the `/docs` command
- **`/docs --report`** route: Generate HTML changelog with configurable timeframe (default: 7 days)

### Changed
- **`/docs` command** expanded: Now routes to 4 skills (search, validate, course, changelog) + inline git log
- **README.md**: Added "Interactive Courses" and "Changelog Reports" sections with usage examples
- **CLAUDE.md**: Updated plugin structure, routing table, and key files for new skills
- **CONTRIBUTING.md**: Updated for 4-skill architecture
- **`.gitignore`**: Added `codebase-to-course-main/` and generated HTML exclusions

## [1.0.0] - 2026-03-28

### Breaking Changes
- **Plugin is now the primary (and only recommended) install path** — `install.sh` is now a migration wrapper that guides users to plugin install
- **Legacy helper scripts no longer user-facing** — `claude-docs-helper.sh` and the Python lookup module are now CI-only; plugin skills handle all user-facing search

### Added
- **`claude-docs/` search skill**: Enhanced search with 4-tier strategy (direct lookup, scoped search, content search, fuzzy matching)
  - `scripts/content-search.sh` — Full-text keyword search using `.search_index.json` or grep fallback
  - `scripts/fuzzy-search.sh` — Token-based fuzzy filename matching
  - `examples/` — 3 worked examples (direct lookup, semantic search, cross-context disambiguation)
- **`claude-docs-validate/` health check skill**: Documentation freshness and URL reachability checks
  - `scripts/validate-paths.sh` — Parallel HTTP HEAD checks with `--quick` mode
  - `examples/` — Validation workflow example
- **Zero Python dependency for users** — All plugin features use shell scripts only; Python is CI-only

### Changed
- **`/docs` command** rewritten as lean router (~40 lines) delegating to skills
- **`install.sh`** rewritten as migration wrapper (~100 lines) routing to plugin install
- **`uninstall.sh`** simplified to plugin uninstall instructions
- **CLAUDE.md** streamlined — removed ~350 lines of search strategy (now lives in skill SKILL.md)
- **README.md** updated — plugin-first, script install moved to "Legacy" section
- **UNINSTALL.md** simplified to plugin-only primary path
- **CONTRIBUTING.md** updated for plugin-first development workflow

### Removed
- `plugin/skills/claude-docs-workspace/` — Stale Phase 2 eval artifacts (was gitignored, not in repo)
- User-facing Python search (replaced by shell scripts in plugin skills)
- Legacy install.sh functionality (779 lines → 100 lines)

## [0.6.0] - 2026-02-28

### Added
- **Native Claude Code Plugin**: New `plugin/` directory with full plugin structure
  - `/docs` slash command — AI-powered documentation search with intent classification
  - Auto-discovery Skill — Claude proactively searches docs for Claude-related questions without `/docs` prefix
  - SessionStart hook — automatically clones/updates documentation on each session start
  - Marketplace registration (`.claude-plugin/marketplace.json`)
- **Plugin installation method**: Two-command install via `/plugin marketplace add` + `/plugin install` — no Python, jq, or curl required
- **Scoped search strategy**: Skill instructions route queries to correct doc subcategories based on product context
- **No-results fallback**: Skill suggests synonyms and `/docs -t` when searches return empty
- **Expanded category taxonomy**: 11 documentation categories (up from 6) including `agent_sdk`, `agents_and_tools`, `about_claude`, `get_started`, `test_and_evaluate`
- **Skill quality evaluation suite**: 6 evals with grading, benchmarking, and HTML review viewer (dev artifacts, gitignored)

### Changed
- **README rewritten**: More inviting, plugin-first installation, comparison table showing value proposition
- **CLAUDE.md updated**: Added plugin files to structure/key files, fixed category labels table, added all 11 categories
- **Filename conventions documented**: Corrected URL mapping rules (`claude-code__` → `code.claude.com`, `docs__en__` → `platform.claude.com`)

### Fixed
- **Broken domain references**: All plugin instruction files now cite correct domains (`platform.claude.com`, `code.claude.com`) — never `docs.anthropic.com` or `docs.claude.com`
- **CLAUDE.md example URLs**: Fixed `docs.claude.com` → `platform.claude.com` in all code examples
- **URL mapping in Skill and /docs command**: Filename-to-URL conversion rules corrected for both CLI and platform docs

## [0.5.1] - 2026-02-27

### Fixed
- **Search index path resolution**: `load_search_index()` now resolves paths relative to `__file__` instead of relying on cwd, fixing content search failures when invoked from outside the repo root (fixes #15)
- **Manifest staging in CI**: `paths_manifest.json` is now included in the git commit step — manifest updates were silently lost on every 3-hour sync
- **Helper script cwd handling**: All Python calls wrapped in `(cd "$DOCS_PATH" && ...)` subshells for reliable execution from any directory
- **`TARGET_DOCS` in installer**: Upgrade summary now correctly displays installed doc count instead of blank
- **CI/CD `python3` consistency**: All workflow files use `python3 -m pip` (9 occurrences across 4 files)

### Added
- Search index auto-generated during CI sync with `continue-on-error` and log-visible failure messages
- Behavioral test `test_load_search_index_works_from_different_cwd` for cwd independence
- `test_no_deprecated_paths` reuses `url_to_safe_filename` from fetcher package instead of duplicating logic
- `test_internal_links_in_manifest` logs pass statistics for CI visibility
- Test count: 303 (up from 294)

### Changed
- **README.md rewritten**: 452 → ~120 lines — removed hardcoded counts, stale upgrade guide, redundant architecture section
- Replaced all hardcoded path/doc counts with dynamic values across CLAUDE.md, CONTRIBUTING.md, and helper script
- Plan documents moved to `.gitignore` (local development only)
- `test_python_calls_use_subshell_cd` uses regex assertion for specificity

### Updated
- **Paths manifest**: Regenerated from live sitemaps (573 fetchable paths retained; 199 unfetchable paths excluded)
- **Search index**: Rebuilt with 574 indexed files
- **`test_search_index_file_count`**: Now compares against `docs_manifest.json` instead of hardcoded count
- **Documentation content**: Synced latest from Anthropic sitemaps

## [0.5.0] - 2025-12-06

### Breaking Changes
- **Filename Convention Changed**: All Claude Code CLI docs renamed to use domain-based prefix
  - Old: `docs__en__<topic>.md` (e.g., `docs__en__hooks.md`)
  - New: `claude-code__<topic>.md` (e.g., `claude-code__hooks.md`)
  - Platform docs use: `docs__en__<path>.md`
- **Scripts Restructured**: Monolithic scripts replaced with modular packages
  - Added: `scripts/fetcher/` (8 modules for documentation fetching)
  - Added: `scripts/lookup/` (7 modules for search and validation)
  - Removed: `main.py`, `update_sitemap.py`, `extract_paths.py`, `clean_manifest.py`

### Added
- **2x Documentation Coverage**: 571 files (up from ~270)
- **573 Tracked Paths**: Comprehensive coverage across 6 categories
  - API Reference: 377 paths (65.8%)
  - Core Documentation: 82 paths (14.3%)
  - Prompt Library: 65 paths (11.3%)
  - Claude Code: 46 paths (8.0%)
  - Release Notes: 2 paths
  - Resources: 1 path
- **Safety Thresholds**: Prevent catastrophic deletion during automated sync
  - `MIN_DISCOVERY_THRESHOLD`: 200 paths minimum from sitemaps
  - `MAX_DELETION_PERCENT`: 10% maximum deletion per sync
  - `MIN_EXPECTED_FILES`: 250 minimum files required
- **Modular Architecture**: Better code organization and testability
  - `fetcher/` package: config, manifest, paths, sitemap, content, safeguards, cli
  - `lookup/` package: config, manifest, search, validation, formatting, cli
- **Domain-Based Naming**: Clear source identification in filenames
  - `claude-code__*.md` from code.claude.com
  - `docs__en__*.md` from platform.claude.com
- **Version-Aware Upgrades**: Installer detects existing version and shows upgrade info

### Changed
- **Manifest Structure**: `paths_manifest.json` now tracks 573 paths in 6 categories
- **Search Index**: Updated to cover all 571 documentation files
- **Python Packages**: Thin wrappers (`fetch_claude_docs.py`, `lookup_paths.py`) for backward compatibility

### Upgrade Notes
- **Seamless Upgrade**: Run `install.sh` again to upgrade from any v0.4.x version
- **No Data Loss**: All user configs remain in `~/.claude/`
- **Atomic Operation**: Installation uses temp directory, moves atomically
- The installer will show before/after comparison during upgrade

## [0.4.2] - 2025-11-25

### Fixed
- **Critical Auto-Update Bug**: Fixed issue where `/docs -t` would destroy the installation directory
  - Root cause: Running `install.sh` from within `~/.claude-code-docs` caused the script to delete its own working directory
  - Solution: Replaced full reinstall with lightweight script sync after `git pull`
- **Template Fallback**: Enhanced helper now gracefully degrades if template is missing instead of failing completely
- **Security: Path Traversal Protection**: Added realpath validation in fallback mode to ensure files stay within docs directory
  - Input sanitization removes special characters (already existed)
  - New: Resolved path validation ensures no escape from docs directory
- **Silent Failure Logging**: sync_helper_script() now logs failures to stderr for debugging
  - Previously errors were silently suppressed with `|| true`
  - Now provides feedback when copy or move operations fail

### Removed
- **Useless Hook**: Removed the PreToolUse hook that did nothing (just `exit 0`)
  - The hook fired on every Read tool use but provided no functionality
  - Updates now happen on-demand via `/docs -t` command

### Added
- **Post-Installation Verification**: Installer now validates all critical components after installation
  - Checks helper script, template, docs directory, and command file
  - Reports issues instead of silently failing
- **Lock File Mechanism**: Added lock file to prevent concurrent update operations
  - Prevents race conditions when multiple `/docs` commands run simultaneously
  - Automatically cleans up stale locks (older than 60 seconds)
- **Integration Tests**: Added 9 new tests for critical bug fix scenarios (627 tests total)
  - Tests for sync_helper_script() atomic copy behavior
  - Tests verifying update doesn't delete working directory
  - Tests for template fallback functionality
  - Tests for lock file mechanism
  - Tests for path traversal protection

### Changed
- **Documentation Accuracy**: Updated README and installer messages to clarify update behavior
  - Removed misleading "Auto-updates: Enabled" claims
  - Clarified that updates are on-demand via `/docs -t`
- **Test Suite**: Updated from 618 to 627 passing tests (78.7% coverage maintained)

## [0.4.1] - 2025-11-24

### Fixed
- **Version Alignment**: Updated all version strings from v0.3.4 to v0.4.1 to match git tag
- **Path Count Accuracy**: Corrected all documentation from outdated 268/270 to accurate 273 paths tracked
- **File Count Clarity**: Clarified distinction between paths tracked (273) vs files downloaded (~266-270)
- **Category Breakdown**: Updated all category counts to match current manifest:
  - Core Documentation: 80 paths (29.3%)
  - API Reference: 79 paths (28.9%)
  - Prompt Library: 65 paths (23.8%)
  - Claude Code: 45 paths (16.5%)
  - Release Notes: 2 paths
  - Resources: 1 path
  - Uncategorized: 1 path

### Changed
- **Architecture Documentation**: Replaced outdated "Dual-Mode" concept with accurate "Single Installation with Graceful Degradation"
- **Enhancement Documentation**: Updated all enhancement docs (FEATURES.md, CAPABILITIES.md, README.md) with accurate numbers
- **Install Messages**: Updated installer output to show accurate, consistent information

## [0.4.0] - 2025-11-24

**Note**: This tag was created but version strings in code were not updated (still showed v0.3.4). Fixed in v0.4.1.

## [0.3.4] - 2025-11-06

### Added
- **Dual-Mode Architecture**: Choose between standard (shell-only) or enhanced (Python-powered) modes during installation
- **Extended Documentation Coverage**: 449 documentation paths across 7 categories (vs 269 in standard mode)
- **Full-Text Search**: Search across all documentation content using `--search` flag
- **Validation Tools**: Verify documentation integrity with `--validate` command
- **Category Organization**: Documentation organized into core docs, API reference, Claude Code, prompt library, resources, release notes
- **Enhanced Directory**: Comprehensive feature documentation in `enhancements/` directory
  - `enhancements/README.md` - Overview and navigation
  - `enhancements/FEATURES.md` - Technical feature specifications
  - `enhancements/CAPABILITIES.md` - Detailed capability documentation
  - `enhancements/EXAMPLES.md` - Practical usage examples
- **Test Suite**: 566 tests with 81.41% code coverage (target: 82%)
- **Performance Benchmarks**: Documented search, fetch, and validation performance characteristics

### Changed
- **README.md**: Updated to version 0.3.4 with enhanced features section
- **CLAUDE.md**: Comprehensive instructions for dual-mode architecture
- **Repository Structure**: Reorganized for clearer separation between standard and enhanced modes

### Improved
- **Installation**: Installer now prompts for mode selection (standard vs enhanced)
- **Mode Detection**: Helper script automatically detects Python availability and routes commands appropriately
- **Documentation**: All documentation verified against actual fetched content (449 paths confirmed)
- **Graceful Degradation**: Enhanced features fall back to standard mode when Python unavailable

### Fixed
- **File Count Accuracy**: Corrected documentation references from outdated counts to actual values
- **Manifest Alignment**: docs_manifest.json now accurately reflects 269 documentation files
- **Category Counts**: All category counts verified against paths_manifest.json

### Removed
- **Temporary Tracking Files**: Removed 20+ intermediate development tracking files
  - Phase reports (PHASE*.md)
  - Task summaries (TASK*.md)
  - Migration tracking (MIGRATION_*.md)
  - Analysis artifacts (analysis/execution/)
  - Development artifacts (docs-dev/)

## [0.3.3] - Upstream Baseline

### Inherited from Upstream
- Claude Code changelog integration
- Full macOS compatibility
- Linux support (Ubuntu, Debian, Fedora)
- Improved installer
- Documentation updates via GitHub Actions (repository-side)
- `/docs` slash command integration

---

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines on contributing to this project.

For upstream contributions, see [ericbuess/claude-code-docs](https://github.com/ericbuess/claude-code-docs).
