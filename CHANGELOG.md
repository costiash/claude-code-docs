# Changelog

All notable changes to claude-code-docs will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [3.0.0] - 2026-12-27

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
  removes a pre-3.0 install: refresh, delete the plugin's entry from any
  project's `.claude/settings.json` or `.claude/settings.local.json`, start
  a new session, then uninstall `live-docs`. Claude Code older than
  v2.1.193 ignores `renames`, so those users update Claude Code first.
  Claude Code rewrites the key in a project's committed
  `.claude/settings.json` too, and the team commits that change. Before you pull, save any local edits to `.claude/settings.json` in a private backup or a path-specific stash. Pull the team change, then reconcile your edits with the new `enabledPlugins` key. A
  test pins the name in both manifests, the map, and the absence
  of the old namespace and install string from the text files under
  `plugin/`, from `README.md`, `UNINSTALL.md`, `install.sh`, `uninstall.sh`,
  and `index.html`, and from `CONTRIBUTING.md`, `ARCHITECTURE.md`,
  `CLAUDE.md`, and the workflows under `.github/`. The social card
  (`og-image.png`) and the reinstall hint `uninstall.sh` prints show the new
  install command.

### Finding and checking an answer

- Start with [a single lookup](README.md#try-one-lookup) and follow it to the
  official page. A [feedback form](.github/ISSUE_TEMPLATE/docs-feedback.yml)
  accepts a short sanitized example.
- Search gives more weight to matching filename words. The [evaluation](EVALUATION.md)
  includes two dated indexes, misses and reproducible queries.
- The browser preview labels its snapshot, reports incomplete fetches and
  provides keyboard navigation and a retry after a failed load.
- The [weekly example](WEEKLY.md) shows the difference between a changed page
  and a dated product change. History checks surface missing baselines.
  Upgrade recommendations require both a documented date and a project location.
- Project search skips symlinks. A failed session refresh reports unknown
  freshness and a failed fetch no longer triggers a hard reset.
- Legacy hook removal uses a unique temporary file beside the settings target.

### Added
- **Four specialist agents, each bound to its own skill.** The plugin binds
  its agents the way the Claude Code docs describe: each agent has a hidden
  worker skill (`run-docs-researcher`, `run-config-auditor`,
  `run-feature-scout`, `run-migration-guide`) that sets `context: fork` and
  `agent: live-docs:<agent>`, with `user-invocable: false` and
  `background: false`. A visible skill invokes the worker, gets the agent's
  report back in the same turn, and writes your answer from it, so you never
  read a raw report. Each agent preloads the `docs-access` skill, which
  holds the commands for finding, reading, searching and citing pages, and
  the rule that a claim keeps the conditions of the line it cites.
- **`docs-researcher` and a delegation rule.** When a question needs more
  than three pages, spans the API and Claude Code, is a comparison, or asks
  for "everything about" a topic, the `claude-docs` skill hands it to the
  researcher; lookups that need at most three pages stay inline. The
  researcher searches for what the question wants done as well as for the
  mechanisms it names, lists the doc sections that name what each
  mechanism acts on, and reports its findings with the line each rests on,
  the parts the docs do not cover, and the searches behind every "only",
  count or gap. The skill answers in one sentence first, then sections, a
  "What the docs don't say" section and the sources.
- **`/docs audit` and the `config-auditor` agent.** A new
  `claude-docs-audit` skill lists which Claude Code config files exist
  (settings, memory, `.mcp.json`, project agents and skills) without opening
  them, marks which ones git tracks, and hands the list to the auditor. It
  checks each entry against the current docs and files it under Invalid,
  Deprecated/superseded, Security, Missing recommended, or Fine, each
  problem with a citation and a suggested diff, and anything the docs do not
  cover in its own section. The audit never changes your files or runs the
  commands it finds in your config; every fix is a diff for you to apply.
  Before discovery, the skill checks that the docs clone is not older than
  the installed plugin, and stops if it is. The auditor files a bare tool
  name, or a Bash rule that allows every subcommand such as `Bash(git *)`,
  in an allow list under Security even when the docs show the rule as an
  example, and greps each key in backticks, as the reference pages write it.
- **`/docs unlock` and the `feature-scout` agent.** A new
  `claude-docs-unlock` skill hands a description of work you do by hand, a
  script or project to read, or both, to the scout. You get at most seven
  ranked items, each pairing the manual step with a documented Claude Code
  or API feature, the one config line or command that sets it up, and a
  citation, plus what you already use well. The scout never runs your
  scripts or the commands it suggests.
- **`/docs upgrade-check` and the `migration-guide` agent.** A new
  `claude-docs-upgrade` skill diffs the docs manifest over a window
  (`--since`, default 30 days) and hands the diff to the checker. It surveys
  which Claude surfaces your project uses, reads the changelog and release
  notes dated inside the window and the changed pages in those categories,
  searches your project for every identifier the changes rename, remove or
  change, and returns a checklist of `file:line` locations, each with what
  changed, its date or version, a citation and a diff. Changes with no
  matching line are listed separately.
- **Two hooks check the agents' work against the docs before you see it.**
  Every finding in an agent's report quotes the docs line it rests on, as
  `filename:line` and the line's own words. `report-check.sh` runs on
  `SubagentStop` for the four agents and opens each cited page in the
  cache: it sends the report back once when a quote is not at its line, a
  finding has no quote, a section is missing, a link is not in the manifest,
  the researcher skipped its section search or made an "only", count or gap
  claim with no whole-cache search behind it, or the upgrade checker lists
  an identifier it never searched for. `answer-check.sh` runs as a `Stop`
  hook in the frontmatter of the four visible skills, with `once: true`.
  When a report came back that turn, it sends the answer back once if it
  cites a page the report did not, its first line is more than one sentence
  or over 40 words, a section is missing, or it runs past 1,000 words before
  the sources. Both need jq and let the work through on any error of their
  own.
- **A fact checker reads each answer against the docs before you see it.**
  The `fact-checker` agent, bound to the hidden `run-fact-checker` skill,
  takes the skill's draft answer and the report's quoted lines, rereads each
  line in the cache, and lists every claim that says more than its line.
  The skill fixes those before it answers, and `answer-check.sh` sends the
  answer back once if no fact check ran or a flagged claim is still in it.
- **`project-search.sh` is the upgrade check's way into your project.** It
  searches the files git would show (ignored files left out) inside the
  project folder, never `node_modules` or `.git`, and prints only the
  matching lines, so the checker reads those lines and the code around them,
  never a whole file.
- **`section-search.sh` lists the sections that name a thing.** It prints
  every page title and heading in the search index that contains a phrase,
  ignoring case, spacing and a plural `s`; a phrase of three or more words
  also matches by two neighbouring words. The researcher finds a feature
  the docs file under other words than the question's.
- **Agents get only the tools they use.** Each plugin agent sets
  `tools: Bash, Read, WebFetch` and lists Write, Edit, NotebookEdit, and
  Agent in `disallowedTools`, so none of them can use Claude Code's editing
  tools or start a nested subagent. Bash stays for the docs scripts, so
  keeping your files unchanged still rests on the agents' instructions;
  WebFetch stays for the fallback when a docs page cannot be fetched.
- **A landing page for the project.** `index.html`, which in 2.1.0 showed
  the install commands and redirected to the GitHub repository, is now the
  project's landing page, with an `og-image.png` social card for link
  previews. It shows live index statistics read from `paths_manifest.json`;
  opened from disk, offline, or without JavaScript, it marks its numbers as
  a snapshot dated 2026-09-21 instead. It searches `search_index.json` in
  the browser on each keystroke, with no debounce wait, and its hero
  animation stops drawing while it is off screen. It gives each specialist
  agent a card: what it is for, how to call it, and a short sample of its
  report, labelled illustrative. Its "Watch it work" hook demo was
  rewritten around an original guard script, in our own words, and cites
  the hooks guide. Its freshness example is labelled as an illustrative
  sample and shows no page count. On narrow windows and touch screens, its
  copy buttons, example chips, tabs, nav links, footer links and the hook
  demo's source links are at least 44 px tall. A test pins the agent cards, their call forms, the
  sample headings, and the citations.
- **Shellcheck in CI, and more shell tests on macOS.** The test workflow
  now lints the plugin and installer scripts at `--severity=warning`, the
  same gate contributors run locally. The macOS job, which runs the
  shell-script tests against BSD userland, now also runs the tests for the
  audit's config discovery, the commands the upgrade check quotes, the
  installer's and uninstaller's non-interactive output, the stderr of
  both search scripts, the SessionStart hook and its `hooks.json`, the
  docs-researcher fixture, and the router tests that run the lookup
  skill's example searches. The search-script tests find a `jq` installed
  outside `/usr/bin`, such as Homebrew's, instead of failing without it.
- **Tests for the agent binding, its hooks and the `/docs` router.** The
  tests check that each agent has exactly one worker skill bound by its
  `live-docs:` name, that one visible skill invokes each worker and checks
  its answer, that the `SubagentStop` matcher catches the four agents and
  nothing else, and that the headings each agent and skill are told to write
  are the ones the hooks demand. They feed both hooks the JSON Claude Code
  sends and run every command the `docs-access` skill gives the agents. The
  router's help block and its routes are checked for one-to-one parity.
- **Claude Code and Agent SDK pages follow code.claude.com's sitemap.** At
  most once every 10 minutes, `sync` reads `code.claude.com/docs/sitemap.xml`
  and downloads each of these pages whose `lastmod` there is newer than the
  manifest's. Once a change shows in the sitemap, the next sync that checks
  it downloads the page, without waiting for the 3-hourly manifest build. A
  sync that runs within 10 minutes of the last check skips it. If the
  sitemap date moves before upstream serves the new page, the download
  matches the cached copy and that page waits for the next manifest.
  `CLAUDE_DOCS_SITEMAP_MINUTES` sets the interval, and `0` turns the check
  off. A failed check keeps the previous sitemap table. The check starts
  once the cache holds a page. `platform.claude.com` pages publish no
  per-page date and still follow the manifest build.
- **Offline property test suites for historical bug fixes and invariants.**
  161 randomized offline property tests (`test_bug_history_python_properties.py`,
  `test_bug_history_shell_properties.py`, `test_bug_history_hooks_properties.py`,
  and `test_invariant_shell_properties.py`) lock down every active historical
  fix and cross-layer invariant across the Python fetcher, CI workflows, shell
  client, and hooks, and run on macOS Bash 3.2 in `test.yml`.
- **GitHub Pages `sitemap.xml` and `robots.txt`, plus community files.**
  Adds `sitemap.xml`, `robots.txt`, `CODE_OF_CONDUCT.md`, and
  `.github/PULL_REQUEST_TEMPLATE.md` at the repository root.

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
  cover the docs set growing from 838 to 1,220 pages (clone 4–8 MB, cache
  50–80 MB); it says the 1,220-page figures are what `du -h` prints. The
  README also gives
  the one-time download of the clone's full history that the first check of
  recent doc changes makes, and lists `/docs status` among the direct
  lookups.
- **`CLAUDE.md` covers the agents.** The maintainer notes list the new
  skills, the four agents, the worker skill that binds each one, and the two
  hooks that check their work.
- **Plugin metadata mentions the agents.** The `plugin.json` and
  `marketplace.json` descriptions say the plugin ships specialist agents,
  and the `/docs` router's description lists the skills behind the new
  routes.
- **More places give the pre-3.0 upgrade step.** `install.sh` tells anyone
  who had the plugin before 3.0 to run
  `/plugin marketplace update claude-code-docs` and then start a new Claude
  Code session, the `/docs uninstall` route points them to `UNINSTALL.md`,
  and the landing page's Teams section, which also names the install
  command each teammate runs, tells a team that committed the old
  `enabledPlugins` key that Claude Code rewrites it, so they commit the
  change. The README's troubleshooting row for a plugin reported as not
  cached after the rename follows the Claude Code docs: run
  `/reload-plugins`, and if that does not clear it, run
  `claude plugin install live-docs@claude-code-docs` in a terminal, then
  `/reload-plugins` again.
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
- **Content search ranks results differently, on purpose.** It ranks the
  page whose title or filename matches above long reference pages: each
  keyword weighs by how rare it is across the index, heading hits and term
  counts are saturated, term counts are normalised by page length, and a
  page that matches more of the query's keywords ranks higher. The query
  also drops the indexer's stop words and one-letter words, unless nothing
  else is left, but keeps `use`, which names features such as tool use.
  So the order and the scores for a query differ from 2.1.0: the query
  `anthropic version header`, for example, moves the API versioning page
  from outside the top 20 into the top two. Scores are rounded to two decimals.
  The output format (`filename<TAB>title<TAB>score`, top 20) is unchanged,
  fuzzy search ranks ordinary queries as before, and the lookup skill's
  semantic-search example shows the new output.
- **`manifest-diff.sh` names a `--since` value it does not recognise.** Git
  reads almost any text as some date, so a mistyped window ran silently. A
  value that is none of `<N>d`, `<N>h`, `YYYY-MM-DD` and `<N> days ago` (or
  another unit) now gets a warning on stderr naming the date git read it
  as; the JSON on stdout is unchanged.
- **`UNINSTALL.md` covers a plugin that a project's shared settings turn
  on.** For a project whose committed `.claude/settings.json` enables
  `live-docs`, it gives
  `claude plugin disable live-docs@claude-code-docs --scope local` to turn
  it off for you alone, and
  `claude plugin uninstall live-docs@claude-code-docs --scope project` to
  remove it for everyone, and says that `/plugin uninstall` in a session
  asks which of the two you want. It also says what to run when a pre-3.0
  uninstall from a terminal fails because a project entry was still in
  place when the new session started, and that deleting that entry from
  `.claude/settings.json` removes the plugin from the project for the whole
  team. The README's uninstall section and the
  `/docs uninstall` route send users in either situation to `UNINSTALL.md`.
- **`/docs status` counts `stale` from the page states.** `stale` now counts
  the cached pages that differ from the manifest, all of which `cached`
  includes. The old count read every sidecar on disk flagged as stale,
  including those of pages no longer in the manifest. The five lines and
  their labels are unchanged. The `/docs status` route tells the user that
  stale pages passed the download checks and are the copies Claude reads,
  and the `/docs sync` route passes on downloads that failed the checks.

- **`/docs audit` reports carry a Scope line.** It says whether the audited
  folder is a subdirectory of a git repository, with the root's path, and names
  the CLAUDE.md files in parent directories, which Claude Code also loads but
  the audit does not read. `discover-config.sh <dir> --parents` lists them.
- **`/docs what's new` prints every count it reports.** For each category
  the command itself prints the page count, how many titles it lists and how
  many more it leaves out, so Claude copies numbers instead of working them
  out.
- **Content search also looks up identifiers in the cached pages.** The
  index keeps 50 terms a page and no code, so an identifier typed whole
  (`UPPER_SNAKE`, `kebab-case`, `dotted.names`, `camelCase`), and any keyword
  the index matches on no page, is also counted in the cached copies. A table
  row or heading that names the identifier adds a capped bonus, so the page
  about it outranks a long reference page with one row for it. The lookup runs
  only when every page the index ranks for the query has a cache file, so a
  sync in progress leaves the index ranking as it was.
- **`LICENSE` holds the verbatim MIT License and `NOTICE` carries the Anthropic copyright notice.**
  Moving the documentation content disclaimer out of `LICENSE` into `NOTICE`
  allows GitHub and package tools to detect the `MIT` SPDX identifier cleanly.
  `README.md` also adds a four-bullet summary of the specialist workflows and
  links both files.
### Removed
- **Two worked examples no skill loaded.** `claude-docs-changelog/examples/changelog-report.md`
  and `claude-docs-course/examples/course-from-docs.md` were never named by their skills, so
  Claude never read them, and their dates and counts were made up.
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
  An empty manifest left by such a clone also counts as unfinished: under
  jq 1.6 the hook reported it as installed with a blank page count.
- **`install.sh` no longer hard-resets a git repository that encloses the
  docs folder.** When `~/.claude-code-docs` had lost its `.git` and the home
  folder was itself a git repository (a dotfiles setup), the script
  install's update fetched that repository's origin and ran
  `git reset --hard origin/main` on it, which moved its HEAD and discarded
  uncommitted edits, then reported success. The update now runs only when
  git sees the folder as the top of its own repository, after clearing
  git's repo-local variables such as an exported `GIT_DIR` (git config set
  through the environment, such as a `url.insteadOf` mirror in
  `GIT_CONFIG_COUNT`, still applies); otherwise the
  script exits 1 and prints a shell-quoted `mv` command that moves the
  folder aside.
- **`install.sh` no longer suggests `rm -rf` on the docs folder when an
  update fails.** The folder holds the user's generated `courses/`. The
  hint now says to check the network and re-run, then gives a shell-quoted
  `mv` command that moves the folder aside.
- **`install.sh` says so when git is missing.** Without git on the `PATH`,
  the script install printed `git: command not found` and then blamed the
  network for the failed clone, or told the user to delete the docs folder
  after a failed update. It now says that git is required and exits 1
  before running git.
- **A killed page fetch no longer fails the rest of the sync.** When one
  of the parallel fetches died from a signal, `fetch-docs.sh sync` stopped
  waiting for the others, counted pages that were still downloading as
  failed, and could report that every fetch failed. It now waits for
  every fetch and counts only the killed one as failed.
- **`uninstall.sh` leaves `settings.json` alone when it holds no legacy
  hook.** It rewrote the file through jq whenever `hooks.PreToolUse`
  existed, which re-indented the user's own hooks, and printed
  `Removed legacy hooks from settings.json` with nothing removed. It now
  edits the file only when a hook command names `claude-code-docs`. The
  cleanup `install.sh` offers interactively had the same flaw and has the
  same fix.
- **`uninstall.sh` keeps a symlinked `settings.json` a symlink.** Moving the
  rewritten file into place replaced a link into a dotfiles repository with
  a regular file and left the legacy hook in the link's target. It now
  rewrites the file at the end of the link chain and keeps that file's
  permissions, as does the interactive cleanup in `install.sh`. A read-only
  `settings.json` now gets a warning instead of being replaced.
- **The SessionStart hook no longer updates the repository an exported
  `GIT_DIR` or `GIT_WORK_TREE` names.** With `GIT_DIR` pointing at another
  repository, such as a dotfiles home, the hook fetched and hard-reset that
  repository, whether or not `~/.claude-code-docs` still had its `.git`, and
  reported the docs as updated. With `GIT_WORK_TREE` set, it did the same to
  the repository around a docs folder that had lost its `.git`, and a
  first-run clone did not check its files out into the docs folder and
  reported `? pages indexed`. Like `install.sh`, the hook now clears the
  variables `git rev-parse --local-env-vars` lists before its first-run
  clone and before any update, and keeps git config set through the
  environment.
- **`manifest-diff.sh` diffs the docs clone even with `GIT_DIR` exported.**
  It used to run every git command in the repository `GIT_DIR` named. The
  what's-new diff then listed every page as added, and the fetch meant to
  deepen a shallow docs clone deepened that other repository. Like
  `install.sh` and the SessionStart hook, it now clears git's repo-local
  variables first and keeps git config set through the environment.
- **The SessionStart hook's recovery commands paste correctly whatever the
  home path holds.** When an install or repair failed, the hook printed
  `git clone` and `mv` commands with the path inserted bare: a home with a
  space split it into extra words (`fatal: Too many arguments.`), and an
  apostrophe left a quote unclosed. A path that needs quoting is now
  single-quoted, with an apostrophe written as `'\''`; a path that needs
  none prints exactly as before. A test pastes both commands for homes
  holding an apostrophe, a tab, a double quote and a dollar sign, and
  checks that the clone lands in the home and that `mv` moves the docs
  folder aside.
- **Without jq, the SessionStart hook escapes every control character.**
  Its fallback escaped only the backslash and the double quote, so a home
  path with a tab or a newline made the hook print invalid JSON, which
  Claude Code treats as a parse failure and leaves out of the session. The
  fallback now escapes as RFC 8259 requires and, for UTF-8 paths, prints
  the same bytes as jq. A test compares the two outputs for homes holding
  every control character.
- **A session that starts during another session's first install no
  longer reports `updated` or `? pages indexed`.** It found the half-made
  clone and ran a fetch and a hard reset inside it while that clone was
  still running. The cloning session now holds
  `~/.claude-code-docs.install.lock` until its clone ends. A session that
  finds a lock younger than 2 minutes leaves the clone alone, waits a
  bounded time for the install, and reports it as installed or says it did
  not finish. A session that clears a lock older than that now checks its
  age and removes it in one `find` call instead of two steps, which a
  second session starting at the same moment could fall between and then
  clone as well. A test starts a second session in the middle of a slow clone
  and checks that it runs no fetch or reset and that both sessions report
  the install.
- **Two sessions that find a stale repair lock no longer both repair the
  docs clone.** The SessionStart hook checked the lock's age and removed it
  in two steps, so one session could remove the lock another had just taken,
  and both re-cloned and swapped the install. It now checks the age and
  removes the lock in one `find` call, as it does for the install lock.
- **An emptied or truncated cached page is fetched again.**
  `fetch-docs.sh` counted such a page as cached because its sidecar still
  named the current manifest hash, so `sync` never repaired it. `status`
  and `sync` now also check that each cached page still hashes to the
  `content_sha256` its sidecar recorded at fetch time; a page that hashes
  neither to that nor to the manifest's sha256 is pending until `sync`
  fetches it again. Both read every sidecar in one
  `jq` pass and hash the cache in one process, so `status` on a 1,220-page
  test cache takes 0.3 s instead of 19 s.
- **A read-only cache is reported as read-only.** `fetch-docs.sh sync` said
  another sync was already running and exited 0, and `get` blamed the
  network. Both now say the cache directory cannot be written and exit 1
  before any download. `get` still prints the page's source URL for the
  WebFetch fallback, and `status` still reads the cache.
- **A page that upstream redirects no longer stays pending forever.** When
  the manifest carries a page forward as `stale` and its URL now
  redirects, `sync` records the redirect in the page's sidecar, even an
  empty one, says so
  instead of blaming the network, and does not try the page again until
  its manifest entry changes, so `status` can reach 0 pending. The
  `/docs status` route explains why cached plus pending can then be lower
  than syncable. A page the manifest still lists as `ok` keeps being tried.
  `sync` no longer reports an HTTP error as being offline, it keeps its
  work files in its lock directory so a killed sync leaves nothing in
  `$TMPDIR`, and `prune` also removes sidecars whose page left the
  manifest. The lookup skill's rule for falling back to WebFetch now lists
  an HTTP error, a redirect and a read-only cache beside being offline.
- **A bad download no longer replaces a cached page.** `fetch-docs.sh` saved
  any body curl fetched without an error, so an empty body or an HTML error
  page served with HTTP 200 could replace a good cached page. The client
  still saves a download whose sha256 matches the manifest. It saves one
  that differs only if the server answered HTTP 200 without labelling the
  body as HTML, XML, JSON, zip, PDF, image, audio, video or font, and the
  body has at least 50 non-blank bytes, is not gzip-compressed, has no
  `<html` or `<!doctype` in its first 512 bytes, does not open with `<!`,
  `<?xml`, `<html`, `<head` or `<body` in those 512 bytes once blanks, BOM
  bytes and the HTML comments that close within them are skipped, is not the
  Page Not Found page and is not a short body with no heading that says
  not found, temporarily unavailable or under maintenance. A download that
  fails leaves the cached copy and its sidecar as they were and prints its
  source URL for the WebFetch fallback; a page that `sync` was downloading
  stays pending for the next `sync`. The lookup skill
  names that failure among those that fall back to WebFetch, and reads the
  cached copy instead when there is one.
- **CI checks a page's raw bytes before it hashes them.**
  `validate_markdown_content` now runs `body_problem`, the body rules
  `fetch-docs.sh` applies to a download that differs from the manifest: at
  least 50 non-blank bytes, no gzip, no `<html` or `<!doctype` in the first
  512 bytes, no `<!`, `<?xml`, `<html`, `<head` or `<body` start in those
  bytes after blanks, BOM bytes and the HTML comments that close within
  them, not the Page Not Found page, and not a short body with no
  heading that says not found, temporarily unavailable or under maintenance. It
  runs on the raw response bytes, for the changelog too, which before had
  only a 100-byte length check. The previous checks accepted a gzip body, an
  XML error, two BOM-prefixed HTML pages and the Page Not Found body. The
  new rules still reject every body the previous checks rejected as HTML;
  they also reject a page that names `<html` or `<!doctype` in its first
  512 bytes, even in inline code. A
  rejected page keeps its previous manifest entry, marked `stale`, and a
  parity test runs both rule sets on the same bodies.
- **A page that differs from the manifest is checked against the next
  manifest.** The README, `ARCHITECTURE.md` and the landing page promised
  sha256 integrity checks against the manifest, but the client kept a page
  whose hash differed, because Anthropic edits pages between manifest
  builds, and that page then stayed as it was until its own manifest entry
  changed. The client still keeps and reads such a page once it passes the
  download checks. Once a newer manifest is published, the page counts as
  matching when that manifest records its sha256, with no download, and
  `sync` downloads it again when it does not. A download identical to the
  cached copy after the manifest entry moved on leaves the page pending, so
  the next sync tries again, and `get` still exits 0 because the cached copy
  is readable. A matching page whose sidecar was lost gets a new sidecar
  without a download. Sidecars gain `manifest_generated_at` and
  `sitemap_lastmod`, so the first sync after this update downloads each page
  that differed from the manifest once. The README, `ARCHITECTURE.md` and
  the landing page now list the download checks, the page states and the
  sitemap check, and no longer say that every read gets the live page. The
  README's troubleshooting table no longer says that `/docs sync` forces an
  update: it downloads the pending pages, and a `platform.claude.com` page
  that changed after the last manifest build waits for the next manifest.
- **Content search no longer slows down by about 0.28 s per keyword.** It
  keeps the first 64 distinct keywords, scores them in one jq pass and
  sorts inside jq. In our test a 2,000-word query returned in 0.8 s on the
  index and in 4 s on the grep fallback, instead of running for minutes.
- **Content search reads every line of a multi-line argument.** It
  searched only the first line.
- **Fuzzy search treats a lone `--help` or `--version` as words to
  search.** It returned unrelated pages with awk warnings. It also keeps
  the first 64 words of a pasted query.
- **Skills and agents put what the user typed in single quotes.** Their
  command templates wrapped paths, search words and time windows in double
  quotes, where `$( )` and backticks still run. The templates now use
  single quotes and say how to write a `'` inside one.
- **Lookups read pages from `CLAUDE_DOCS_CACHE_DIR` when it is set.** The
  skills and their examples told Claude to read a page at a
  `~/.claude-code-docs/cache/...` path, which ignores that variable. None
  of them does now: the lookup skill prints the cache directory first and
  uses that absolute path for every read and test of a page, and the
  course and changelog skills and the examples do the same.
- **The lookup skill's examples no longer promise exact search output.**
  Their sample output names the manifest commit it came from, and no step
  depends on a count or a rank the index can change.
- **`/docs status` explains pending pages.** It reports each count exactly
  as the script printed it, and tells the user that pending pages are not
  an error and that `/docs sync` fetches them.
- **A request that names a changelog page goes to a page lookup.** The
  `/docs` router sent a request such as `claude code changelog` to the HTML
  changelog report; only `--report` and a request that begins with
  `changelog` or `docs report` go there now.
- **The README no longer promises team setup with no manual step.** The
  setting a team commits adds the marketplace but does not install the
  plugin, so each teammate runs
  `claude plugin install live-docs@claude-code-docs --scope project` once;
  the README and the landing page say so, and both Teams snippets list
  `enabledPlugins` first.
- **The README's CI claim matches the workflow.** It says CI tests the
  shell client on every push to `main` and every pull request into it,
  except the metadata commits the update workflow pushes with
  `GITHUB_TOKEN`, since GitHub starts no workflow run for a push made with
  that token.
- **Fetcher, CI, and client input guards stay in lockstep on edge cases.**
  `update-docs.yml` parses new manifests with `jq -rs` before checking
  transition floors, Expat sitemap parsing rejects DTD/entity declarations
  across UTF-16 and other encodings, Python and Bash enforce matching
  `https://` host allowlist, ASCII filename, Content-Type, and Markdown
  heading checks, and atomic file writes preserve `0644` permissions.
- **Shell locks, path validation, and hooks handle edge cases on Bash 3.2 and `mawk 1.3.4`.**
  `sync-docs.sh` uses PID-owned locks for install and heal and preserves live
  `.sync.lock` directories during rescue; `validate-paths.sh` enforces the
  host allowlist and NUL-safe `xargs`; and hook checks track CommonMark
  fences, quoted command substitutions, and bracketed permission rules without
  GNU `awk` or Bash 4+ extensions.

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
