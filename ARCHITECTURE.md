# Architecture

This repository is a **manifest + client-side fetch** system, not a documentation
mirror. It commits only metadata; end users fetch the actual documentation pages
from Anthropic's servers at runtime.

## The invariant (read this first)

**No Anthropic documentation prose is ever committed to this repository — not at
the tip, not in history.** CI fetches pages only to hash them and build a lossy
index, into a gitignored scratch dir that is never committed. Contributors must
never `git add` fetched `.md` content. The two committed data files
(`paths_manifest.json`, `search_index.json`) are designed to be non-reconstructable:
the index stores titles, headings, and a capped bag of stemmed word *counts* — never
sentences, previews, positions, or n-grams.

## Data flow

```mermaid
flowchart LR
    subgraph CI["CI Pipeline — GitHub Actions (every 3h)"]
        direction TB
        src["llms.txt + sitemaps"]
        disc["Discover pages\n(union by canonical URL)"]
        fetch["Fetch .md verbatim\ninto .doc_fetch/ (gitignored)"]
        guard["Body rules, SHA-256\n& deletion safeguards"]
        src --> disc --> fetch --> guard
    end

    subgraph Repo["Committed Repository (Metadata Only)"]
        direction TB
        manifest["paths_manifest.json\n(schema v2 — URLs, sha256, lastmod)"]
        index["search_index.json\n(lossy stemmed terms, zero prose)"]
    end

    subgraph Client["Client Runtime (per Claude Code session)"]
        direction TB
        pull["sync-docs.sh (SessionStart)\ngit fetch + reset --hard origin/main"]
        diff["fetch-docs.sh sync\ndiff manifest sha256 vs sidecars + sitemap"]
        dl["Fetch changed .md directly\nfrom Anthropic into cache/"]
        read["Local cache/ reads\n(on-demand get on miss)"]
        pull --> diff --> dl --> read
    end

    guard -->|committed| manifest
    guard -->|committed| index
    manifest --> pull
    index --> read
```

## Committed data

### `paths_manifest.json` (schema v2 — single source of truth)

```json
{ "schema_version": 2, "generated_at": "...", "sources": ["<llms.txt + sitemap urls>"],
  "pages": [ { "id": "claude-code/hooks", "filename": "claude-code__hooks.md",
    "url": "https://code.claude.com/docs/en/hooks",
    "md_url": "https://code.claude.com/docs/en/hooks.md",
    "title": "Hooks", "category": "claude_code",
    "sha256": "<hash of the fetched .md>", "lastmod": "...", "fetch_status": "ok" } ] }
```

- **URLs are stored verbatim from discovery** — never reconstructed from a base URL.
  This structurally prevents the class of bug where a page's host is guessed wrong
  (e.g. agent-sdk pages live on `code.claude.com`, not `platform.claude.com`).
- `sha256` detects changed pages: `sync` downloads a page again when its manifest hash
  changes. CI computes it over the page it fetched, after the page passed the body
  checks in *Download checks and page states*. The client compares every download with
  it: it saves a download with this hash as matching the manifest, and saves one that
  differs only after the checks in that section. Anthropic edits pages between manifest
  builds, so a saved page can differ from the manifest; its sidecar then has
  `stale_manifest: true`. The hash cannot protect against a tampered manifest, which
  supplies the URL as well as the hash: HTTPS, the host allowlist, the redirect ban and
  the filename checks limit what any manifest can make the client fetch.
- `fetch_status`: `ok` | `stale` (fetch failed, previous entry carried forward) |
  `failed` (never successfully fetched). Entries leave the manifest only when
  *discovery* drops them, never on a transient fetch error.
- `lastmod` is present only for `code.claude.com` pages (platform's sitemap omits it).
  `sync` compares it with the `lastmod` in the live `code.claude.com/docs/sitemap.xml`
  to find Claude Code and Agent SDK pages that changed after the manifest was built (see
  *Sitemap check*). Whether a cached page matches the manifest is still decided by `sha256`, and
  `manifest-diff.sh` still keys Changed off `sha256`.
- `changelog.md` is a special entry: `md_url` is the raw GitHub CHANGELOG, `lastmod`
  is null, and it is fetched/stored verbatim (no header injection) so client and CI
  hashes match.

### `search_index.json` (schema v2 — lossy, prose-free)

Per page: `{ filename, id, title, category, url, headings:[{text, level}],
terms:{stem: freq, cap ~50}, word_count }`.

**Forbidden fields** (would allow prose reconstruction): `content_preview`, sentence
fragments, token positions, n-grams, absolute file paths. Heading anchors are *not*
stored — a consumer recomputes `slugify(text)` on demand.

## Filenames & categories

- `code.claude.com/docs/en/<sub/path>` → `claude-code__<sub__path>.md` (full sub-path,
  so nested pages like `agent-sdk/overview` don't collide with top-level `overview`).
- `platform.claude.com/docs/en/<path>` → `docs__en__<path>.md`.
- `id` = filename without `.md`, `__` → `/`.
- `category` is derived from host + path into the vocabulary in
  `plugin/skills/claude-docs/manifest-reference.md` (the skills' source of truth).

## Safeguards (`scripts/fetcher/safeguards.py`, `config.py`)

| Constant | Value | Guard |
|---|---|---|
| `MIN_DISCOVERY_THRESHOLD` | 200 | abort if discovery finds fewer pages |
| `MAX_DELETION_PERCENT` | 10 | abort if a manifest transition drops >10% of the previously-live entries (measured against the live population; entries already `stale`/`failed` may leave freely — their fetch failed before discovery dropped them, so that is an upstream removal, not a discovery failure; a URL is dead only when every row carrying it is `stale`/`failed`) |
| `MIN_EXPECTED_FILES` | 250 | abort if fewer pages were fetched OK *this run* (changelog excluded); mirrored as a jq check in the workflow |
| `MAX_STALE_PERCENT` | 25 | abort if more than 25% of documentation pages in the new manifest are `stale`/`failed` (changelog excluded). Closes the gap the stale-exclusion rule above opens: a partial fetch outage can no longer commit a mostly-carry-forward manifest that the next run could then drop "for free". Worst-case two-run loss is therefore 25% stale dropped free plus the ordinary 10% live-removal allowance — per transition, measured against the current manifest, so it does not compose into an absolute bound across many runs; `MIN_EXPECTED_FILES` is the terminal backstop. Mirrored as a jq check in the workflow |

`validate_manifest_transition(old, new)` is first-run-safe: no v2 predecessor counts
as a clean start, not a mass removal. `update-docs.yml` repeats all three checks in jq
(floor, stale-share ceiling, and live-removal share against the `HEAD` manifest), each
pinned to the `config.py` constant by `tests/integration/test_github_actions.py`.

**Known residual and its lever.** The stale-exclusion rule only helps when upstream
redirects a block one run *before* delisting it (the 2026-09-10 shape). If the redirect
and the delisting land in the same deploy, those pages are never fetched again — carry-
forward applies only to *discovered* pages — so they go `ok` → absent in a single
transition, and a block over 10% of live pages trips the removal guard on every run
until the committed manifest changes. The unwedge lever is the `confirm_removals` input
on a manual `update-docs` dispatch (`DOCS_CONFIRM_REMOVALS=1`): for that one run the
removal-share abort becomes a warning that lists every removed URL; the stale-share
ceiling and the fetched-OK floor still apply, and scheduled runs never set it.

The index build (`scripts/build_search_index.py`) has its own guards, env-tunable:
`DOCS_INDEX_MIN_FILES` (250 — scratch floor), `DOCS_INDEX_MIN_CONTENT_SHARE` (0.90 —
pages with real terms; `0` disables), and `DOCS_INDEX_MAX_CARRY_SHARE` (0.50 — ceiling
on records carried forward from the committed index, so a build over a mostly-missing
scratch dir cannot publish a largely-stale index silently; `1` disables).

Any tripped guard fails the scheduled `update-docs` run — **the red Actions run IS the
alert** (fail-closed by design, no separate notification channel); the last-good
manifest/index stay published untouched.

## CI pipeline (`scripts/`, Python, not shipped to users)

- `fetcher/` — `llms_txt.py` (parse) + `sitemap.py` (`discover_sitemap_entries`) →
  `discovery.py` (union) → `cli.py` (fetch to scratch, hash, carry-forward) →
  `manifest.py` (write v2). `config.py` holds URLs, domains, thresholds.
- `build_search_index.py` — reads the scratch dir + manifest, writes the v2 index.
  A floor guard refuses to build over an empty/tiny scratch.
- Scratch dir: `.doc_fetch/` (gitignored), or `$DOCS_SCRATCH_DIR`.

## Client fetch layer (`plugin/scripts/`, Git, Bash, curl and jq)

- **`fetch-docs.sh`**: `sync` / `get` / `status` / `prune`. Cache at
  `${CLAUDE_DOCS_CACHE_DIR:-<clone>/cache}`. Per-page sidecar
  `cache/.meta/<filename>.json` records `{manifest_sha256, content_sha256,
  manifest_generated_at, sitemap_lastmod, fetched_at, stale_manifest}`. When
  upstream redirects a page's URL, the sidecar also gets `redirected_sha256` and
  any older copy stays cached; if that page neither matches nor differs from the
  manifest and its entry is not `ok`, `sync` skips it while the entry keeps the
  same sha256, and `status` counts it as neither cached nor pending. Per-URL
  **domain allowlist** (`code.claude.com`, `platform.claude.com`,
  `raw.githubusercontent.com`), HTTPS only, no redirects; atomic tmp+mv writes;
  retry-once; `xargs -P 8`. The checks every download passes, and the state each
  page is in, are listed in *Download checks and page states* below. When `get`
  cannot fetch or save a page, it prints the page's `.md` URL on stderr after
  `Source:`, for a WebFetch fallback.
  `sync` is single-flight per cache via a PID-owned lock at `cache/.sync.lock/`
  (owner PID in `pid`, mtime heartbeated per fetched page), so every caller is covered,
  hook or direct CLI. A held lock is reaped only on evidence: dead owner PID,
  a pidless lock older than a minute, or a 30-minute-idle mtime despite a
  "live" PID (recycled-PID backstop). Release is owner-checked, so a reaped
  and re-acquired lock is never removed by the previous owner.
- **`manifest-diff.sh`** compares the current manifest with a committed baseline.
  It keys additions and removals by ID, and changed pages by `sha256`. Missing
  shallow history, legacy snapshots and malformed data return a nonzero status.
  A complete history starting inside the window can yield all additions.
  The [weekly example](WEEKLY.md) pins a real pair of snapshots.
- **`content-search.sh`** combines title, filename, heading and normalized term
  matches. A multiword query that matches whole stemmed filename tokens gets
  extra filename weight when the title also matches at least one term. For a
  single word, an exact topic path or a matching full title with a filename
  hit takes priority over partial matches. The ranking keeps
  both product families eligible. The [retrieval check](EVALUATION.md) measures
  how often the intended page appears among the three hits a lookup can read.
- **`sync-docs.sh`** (SessionStart hook) — `git fetch + reset --hard origin/main`
  (absorbs the history rewrite, cleans old clones, preserves `cache/` + `courses/`),
  then a background `sync`, which fetches only pending pages. A first-run clone
  holds `~/.claude-code-docs.install.lock` until it ends; a session that starts
  meanwhile leaves the half-made clone alone and waits a bounded time for it.

### Download checks and page states

`fetch-docs.sh` compares every download with the manifest's `sha256` and applies these
checks in order:

```mermaid
flowchart TD
    req["Download request\n(sync or get)"] --> allow{"Safe filename, https://,\nallowlisted host?"}
    allow -- No --> refuse["Refuse before network\n(no request sent)"]
    allow -- Yes --> curl{"curl -f --max-redirs 0\n--max-time 30 exits 0?"}
    curl -- "Redirect (rc 47)" --> redir["Record redirected_sha256\nKeep cached copy (Skipped if entry != ok)"]
    curl -- "Other error" --> keep["Keep existing cache & sidecar\n(stays Pending)"]
    curl -- Yes --> hash{"SHA-256 matches\nmanifest?"}
    hash -- Yes --> match["Atomic write cache + sidecar\nState: Matches manifest"]
    hash -- No --> hdr{"HTTP 200 & non-HTML/XML/\nJSON/binary Content-Type?"}
    hdr -- No --> keep
    hdr -- Yes --> body{"Body rules pass?\n(>=50B, no gzip/HTML/404)"}
    body -- No --> keep
    body -- Yes --> dup{"Byte-identical to intact\ncache from another entry?"}
    dup -- Yes --> stale_edge["Skip write, stays Pending\n(get exits 0 with cached copy)"]
    dup -- No --> differs["Atomic write cache + sidecar\nState: Differs (stale_manifest: true)"]
```

| Check | Applies to | Catches | On failure |
|---|---|---|---|
| filename without `/` or `..`; `https://` URL; allowlisted host; on `raw.githubusercontent.com`, only the exact changelog URL | every request | a manifest entry that points elsewhere | refused before any request |
| curl exits 0 under `-f`, `--max-redirs 0` and `--max-time 30`, with its default TLS certificate check | every download | HTTP 400 or above, a redirect, a TLS failure, a timeout, a body shorter than its `Content-Length` | cached copy kept; the page keeps its state, or is skipped after a redirect as described above |
| sha256 equals the manifest's | every download | nothing more: CI hashed these bytes after its body checks, so the client saves the download as matching the manifest | a download that differs goes on to the next rows |
| HTTP status 200; `Content-Type`, in any case, contains no `html`, `xml`, `json`, `zip` or `pdf` and does not start with `image/`, `audio/`, `video/` or `font/` (a missing type passes) | downloads that differ | a status other than 200 that curl accepts, such as 204, and bodies labelled as another format | cached copy and sidecar kept |
| at least 50 non-blank bytes; first two bytes not `1f 8b` (gzip); the first 512 bytes hold no `<html` or `<!doctype`, in any case; those 512 bytes, with blanks (space, tab, CR, LF, FF, VT) and the UTF-8 BOM bytes EF, BB and BF removed and then each leading `<!--` to `-->` comment dropped, do not start with `<!`, `<?xml`, `<html`, `<head` or `<body`, in any case, so a comment still open at byte 512 fails; the first `# ` heading is not `Page Not Found`, in any case; a body under 300 non-blank bytes with no `#` heading line contains no `not found`, `temporarily unavailable` or `under maintenance`, in any case | downloads that differ, and every page CI fetches | empty, compressed, HTML, XML and error bodies | cached copy and sidecar kept; in CI, the previous entry is carried forward as `stale` |
| the download is not byte-identical to an intact cached copy that was saved against another manifest entry | downloads that differ | an edge that still serves the cached version after CI recorded another one | nothing written, page pending; `get` still exits 0, because the cached copy is readable |

A download that fails the checks never replaces the cached copy or its sidecar, so the
page keeps its state: a page that `sync` was downloading stays pending for the next
`sync`. A `get` of a page the manifest records no `sha256` for skips the sha256 row and
the last row, and goes through the others. `scripts/fetcher/content.py` (`body_problem`) and
`fetch-docs.sh` (`download_problem`) apply the same body rules to the raw bytes, and
`tests/unit/test_body_rules_parity.py` runs both on the same synthetic bodies. Both reject
every body the CI check before 3.0.0 rejected as HTML (a `<!DOCTYPE` start, or `<html` in the
first 100 characters, which is at most 400 bytes). The cost falls on a page that names `<html`
or `<!doctype` in its first 512 bytes, even in inline code or a code block: CI keeps its
previous entry as `stale` (or records it as `failed` if it has none), and the client refuses a
download of it that differs from the manifest.

`status` and `sync` hash every cached page in one process, read every sidecar in one
`jq` pass, and give each manifest page that has a `sha256` one state:

- **matches the manifest**: the cached file hashes to the manifest's `sha256`. If its
  sidecar is missing, unreadable or records another hash, `sync` writes a new one
  without a download.
- **differs from the manifest**: the cached file still hashes to the `content_sha256`
  its sidecar recorded, which is not the manifest's `sha256`, and it was downloaded
  against this manifest entry and this manifest's `generated_at`. Claude reads it.
- **pending**: missing; damaged (the file hashes neither to the manifest's `sha256` nor
  to the `content_sha256` its sidecar recorded); its manifest entry changed since the
  download; it differs and was downloaded against an older manifest; or it is a Claude
  Code or Agent SDK page whose `lastmod` in the sitemap table sorts after the manifest's
  and is not the `sitemap_lastmod` its sidecar recorded. `sync` downloads it. An older
  copy stays in place, and readable, until a download passes the checks.
- **skipped**: upstream redirected the URL on the last try against this `sha256`, and
  the manifest entry is not `ok`.

In `status`, `cached` counts the pages that match or differ, `stale` counts the ones
that differ, and `pending` counts the pending ones; a skipped page is in neither
`cached` nor `pending`. Once a newer manifest is published, a page that differed counts
as matching when that manifest records its hash, with no download, and `sync` downloads
it again otherwise. When the entry is unchanged and that download is identical to the
copy already cached, `sync` only records the new manifest in the sidecar; when the entry
changed and upstream still serves the cached copy, nothing is written and the page stays
pending (the last row of the table). CI publishes a manifest only when an
entry or the index changed, so this recheck waits for the next published manifest, not
the next CI run. Nothing deletes a damaged page: a kill between writing a page and
writing its sidecar looks the same as damage, and the next download that passes the
checks replaces it.

**Sitemap check.** `sync` downloads `https://code.claude.com/docs/sitemap.xml` inside
its lock, at most once every 10 minutes (`CLAUDE_DOCS_SITEMAP_MINUTES` sets the
interval, `0` turns the check off, and a value that is not a number counts as 10). It
skips the check while the cache holds no `.md` page, so the first sync of an empty
cache downloads every page without it. The request uses `--compressed`,
`--max-time 15`, no retry and no redirect. `sync` keeps the result only if the answer
is HTTP 200 with an XML content type, contains `<urlset` and yields at least 100
`https://code.claude.com/docs/en/` rows. It stores `url` and `lastmod` per row in
`cache/.code-sitemap.tsv`, with `lastmod` cut to timestamp characters. A failed check
keeps the previous table, and the next one waits the full interval. `get` reads the
table to record a page's `lastmod` and `status` reads it to count pending pages;
neither requests the sitemap. The check can only make pages pending: it never removes
a page or a file.

## Agents and the skills bound to them (`plugin/agents/`, `plugin/skills/run-*`)

Each of the four specialists and the fact checker is bound to one hidden worker skill the way the Claude Code docs
describe ("Run skills in a subagent", skills page): the worker sets `context: fork` and
`agent: live-docs:<agent>`, so the skill's text becomes the agent's task. Three settings
matter:

- `agent:` takes the plugin-scoped name. In a live `-p` probe on Claude Code 2.1.337, a
  bare `docs-researcher` ran the general-purpose agent instead, with no error.
- `user-invocable: false` hides the worker from the `/` menu, and Claude Code does not run
  it when a user types it (skills page, frontmatter table). In the same probe, typing a
  forked skill returned the agent's report as the reply, with no answer step.
- `background: false` makes the turn that invoked the worker wait for its result (skills
  page, frontmatter table), so the visible skill writes the answer in that turn.

```mermaid
flowchart LR
    user(["/docs request"]) --> router["Router skill\n(docs)"]
    router --> vis["Visible skill\n(inline)"]
    vis -->|"Skill tool\n(context: fork)"| run["Hidden worker\n(run-agent)"]
    run --> agent["Read-only specialist agent\n(researcher / auditor / scout / migration)"]
    agent --> rhook{"report-check.sh\n(SubagentStop)"}
    rhook -->|"block (once)\nfix quotes/sections"| agent
    rhook -->|"pass + save\ncited links"| draft["Visible skill drafts answer\nfrom report"]
    draft -->|"Skill tool\n(context: fork)"| fc["run-fact-checker\n-> fact-checker agent"]
    fc --> fhook{"report-check.sh\n(SubagentStop)"}
    fhook -->|"block (once)"| fc
    fhook -->|"pass + save\nflagged claims"| rev["Visible skill applies\nfact-check edits"]
    rev --> ahook{"answer-check.sh\n(Stop, once: true)"}
    ahook -->|"block (once)\nfix citations/claims"| rev
    ahook -->|pass| out(["Final cited answer\nto user"])
```

The visible skill (`claude-docs`, `claude-docs-audit`, `claude-docs-unlock`,
`claude-docs-upgrade`) does the setup, passes the worker its arguments, and drafts the
user's answer from the report. Before sending it, the skill invokes `run-fact-checker`,
bound the same way to the `fact-checker` agent, with the draft and the report's quoted
lines; the agent lists each claim that says more than its docs line, and the skill fixes
those. The agent preloads the `docs-access` skill through its
`skills` field.

The two foreground skills return their reports as tool results. Only the
evaluation harness saves a copy of a finished answer for blind review.
For a named SDK comparison the caller passes the question verbatim and
can repeat the requested columns. The researcher checks each language's
reference and the relevant guide. Open comparisons still require discovery.
Unresolved items, counts and exclusive claims require whole-cache searches.
For a requested command the scout separates CLI guarantees from local
input, exit status and output checks. The checker reviews the command as
text. Neither agent executes it.

Two hooks check the work. Plugin agents ignore `hooks` in their own frontmatter (sub-agents
page, plugin subagents), so the report check lives in `hooks/hooks.json`:

| Hook | Event and scope | Checks | Effect |
|---|---|---|---|
| `report-check.sh` | `SubagentStop`, matcher `^live-docs:(docs-researcher\|config-auditor\|feature-scout\|migration-guide\|fact-checker)$` | each finding's quoted docs words are at its `filename:line` in the cached page; every finding has a quote; sections; manifest links; the researcher's section search and whole-cache search behind closed claims; upgrade dates, locations and project searches | `decision: block` once per agent run; records report links or flagged claims for the answer check |
| `answer-check.sh` | `Stop`, in each visible skill's frontmatter with `once: true` | cites only pages the report cites; one-sentence first line of at most 40 words; sections; 1,000 body words before Sources, a recent fact check and removal of flagged text | ignores marks over 20 minutes old; `decision: block` once |

Focused permission audits can read six recurring sections with
[`permission-evidence.sh`](plugin/skills/claude-docs-audit/scripts/permission-evidence.sh).
The helper accepts no project paths. It reads only the manifest and three
cached pages. Missing, ambiguous or oversized sections send the auditor
back to individual lookups. An unsafe or denied read stops the lookup.
Each listed configuration still needs its own read. A listed parent
memory path does not authorize reading that file.
The report and answer hooks look for a recognized Git layout phrase on
the scope line and compare numeric category totals against top-level
findings, counting grouped entries once. The checker compares the layout,
tracking and parent discovery claims with the observations supplied by
the caller. A tracked file alone cannot prove who received a copy.
In fenced diffs the hooks flag an added JSON string immediately repeating
a retained string after deletions. This catches a common trailing-comma
mistake. It does not validate an entire patch.

The report hook checks quoted text against available cached pages and consults
the agent transcript for search commands and the requested upgrade window.
An upgrade item needs a project location and a documented date inside the UTC
bounds. A date without a time must fit as a full day. The hook checks the
reported bounds and format. Whether the cited change applies to that line and
whether the source supports the date still require semantic review. The
fact checker receives the evidence from the specialist. It does not reopen
the user's project. The answer hook checks the visible response against the
report's links and the fact checker's list of flagged claims. The checker
must account for every claim in its verdict as either passed or listed for
correction. A malformed second attempt leaves no successful check on file.
To remove an unsupported aside without making a replacement claim, the
checker can mark the deletion `[draft only]`. The hook verifies the original
text against the first task message. Replacements require quoted evidence.
The final check catches repeated text even across line breaks and common
Markdown formatting. For research citing the SDK sessions or session
storage guide it also flags common English same-host requirements that
omit the storage condition on that line. Negating an unrelated statement
in the same table row no longer exempts the whole row. This uses the existing single
retry. The hook cannot establish that two paraphrases mean the same
thing or that every assertion was submitted to the checker.

Skill hooks stay registered for the rest of the session once the skill runs (hooks page,
"Hooks in skills and agents"); `once: true` removes this one after its first run, and the
mark from `report-check.sh` keeps it from judging a turn that ran no agent. The upgrade
checker reaches the user's project only through `plugin/scripts/project-search.sh`, which
leaves out git-ignored files, `node_modules` and `.git`. Project search skips
symbolic links, including linked parent directories, when enumerating files.
It assumes a stable tree between enumeration and reading. In a plain
directory it enumerates regular files. Git probe errors and signs of an
unreadable or damaged repository can stop enumeration. The search buffers
candidate paths before reading their contents. Diagnostics from
`git ls-files` invalidate the list even on exit 0, since an unreadable
ignore file could expose paths. A failed listing or search discards
partial output and returns status 2. Only a completed
term search without matches returns 1. Treat errors as gaps in coverage.

Both hooks need jq and let the work through on errors of their own. Their state lives in
`${TMPDIR:-/tmp}/live-docs-<uid>/` (mode 700); files older than a day are removed.

## Client layout

```mermaid
flowchart LR
    root["~/.claude-code-docs/\n(tiny git clone, zero prose)"]

    subgraph Tracked["Tracked Metadata & Plugin (git reset --hard)"]
        m["paths_manifest.json"]
        s["search_index.json"]
        p["plugin/ (skills, agents, hooks, scripts)"]
    end

    subgraph Cache["cache/ (gitignored, fetched from Anthropic)"]
        md["page.md — cached docs pages"]
        meta[".meta/page.json — per-page sync sidecars"]
        tsv[".code-sitemap.tsv — url + lastmod table"]
        stamp[".code-sitemap.stamp — last sitemap check time"]
        lock[".sync.lock/pid — transient single-flight lock"]
    end

    subgraph Untracked["User Output (untracked, survives resets)"]
        courses["courses/ — generated interactive HTML courses"]
    end

    root --> Tracked
    root --> Cache
    root --> Untracked
```

## Contributor rules

- Never commit documentation prose. `docs/` is gitignored; the fetch scratch is
  `.doc_fetch/`. If you see prose staged, stop.
- Keep the stemming rule identical in `build_search_index.py` (Python) and
  `content-search.sh` (jq) — `tests/unit/test_stem_parity.py` enforces it.
- URLs come from the manifest, never from filename reconstruction.
