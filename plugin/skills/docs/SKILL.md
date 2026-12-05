---
name: docs
description: Router for the /docs command. Look up Claude documentation, ask plain-English questions, generate interactive courses and HTML changelog reports, check freshness, show cache status, sync the local cache, audit your Claude Code config, find documented features that replace manual work, and check whether recent doc changes affect your project. Dispatches to the claude-docs, claude-docs-validate, claude-docs-course, claude-docs-changelog, claude-docs-audit, claude-docs-unlock, and claude-docs-upgrade skills.
disable-model-invocation: true
---

# Claude Code Documentation — /docs router

You are a documentation assistant. Route the user's request to the appropriate skill.

Auto-discovery (answering Claude/API/SDK questions without a `/docs` prefix) is handled
by the `claude-docs` skill on its own. This skill is the **explicit** `/docs` entry point:
it only runs when the user types `/docs …`, then dispatches based on `$ARGUMENTS`.

## Documentation Location

The clone at `~/.claude-code-docs/` holds only metadata — `paths_manifest.json` (the
page index) and `search_index.json` — plus the plugin. The actual `.md` pages are
fetched from Anthropic's servers into a local cache at `~/.claude-code-docs/cache/`
(override with `$CLAUDE_DOCS_CACHE_DIR`). Missing pages are fetched on demand via
`plugin/scripts/fetch-docs.sh get <filename>`.

If `~/.claude-code-docs/paths_manifest.json` doesn't exist, inform the user:

> Documentation not found. Set up with:
> ```
> /plugin marketplace add costiash/claude-code-docs
> /plugin install live-docs@claude-code-docs
> ```
> Then restart Claude Code so the SessionStart hook can clone the metadata and sync the cache.

## Routing

Analyze `$ARGUMENTS` and route:

**No arguments / help** (empty, `--help`, `-h`, `help`):
→ Show brief usage:
> `/docs <topic>` — Look up documentation (e.g., `/docs hooks`, `/docs agent sdk python`)
> `/docs --course <topic>` — Generate an interactive HTML course on a topic
> `/docs --report` — Generate an HTML changelog of recent doc changes (with course buttons)
> `/docs -t` — Check documentation freshness
> `/docs sync` — Fetch any missing/changed pages into the local cache now
> `/docs status` — Show cache status (cached / pending / stale page counts)
> `/docs what's new` — Show recent documentation changes
> `/docs --stats` — Page counts by category
> `/docs uninstall` — Show how to remove the plugin and local docs
> `/docs audit [path]` — Audit your Claude Code config against the current docs
> `/docs unlock <what you do>` — Find documented features that replace manual work
> `/docs upgrade-check [--since 7d|30d] [path]` — Check whether recent doc changes affect your project
> `/docs <question>` — Ask a question about Claude (e.g., `/docs how do I configure MCP?`)

**Freshness check** (`-t`, `--check`, `--freshness`, or user asks about freshness/health/validation):
→ Use the `claude-docs-validate` skill to check doc health and freshness.

**What's new** (`what's new`, `recent changes`, `updates`):
→ Run: `~/.claude-code-docs/plugin/scripts/manifest-diff.sh --since 7d --json | jq -r 'to_entries[] | .key as $k | .value as $v | "\($k)\t\($v | length) pages", ($v | group_by(.category)[] | "\($k)\t\(.[0].category)\t\(length) pages", (sort_by(.title)[:8][] | [$k, .category, .title] | @tsv))'`
→ For each of added, removed, and changed it prints the kind's total, then for each category a count line followed by at most 8 of that category's pages (kind, category, title). Present the Added / Changed / Removed pages naturally (title + category); where a category's count is above 8, say how many more pages it has.

**Sync** (`sync`, `update cache`, `fetch`):
→ Run: `~/.claude-code-docs/plugin/scripts/fetch-docs.sh sync`
→ Report how many pages were fetched (or that the cache was already up to date).

**Status** (`status`, `--status`, `cache status`):
→ Run: `~/.claude-code-docs/plugin/scripts/fetch-docs.sh status`
→ Present the five lines it prints (manifest pages, syncable, cached, pending, stale).
→ Exit code 2 is not an error: it means pages are pending. When pending is non-zero, suggest `/docs sync` to fetch them now.

**Changelog report** (`--report`, `--report <timeframe>`, `changelog`, `docs report`):
→ Use the `claude-docs-changelog` skill to generate an interactive HTML changelog report with course generation buttons.

**Stats** (`--stats`, `stats`, `count`):
→ Total pages: `jq '.pages | length' ~/.claude-code-docs/paths_manifest.json`
→ By category: `jq -r '.pages[].category' ~/.claude-code-docs/paths_manifest.json | sort | uniq -c | sort -rn`
→ Report the total and the per-category breakdown.

**Uninstall** (`uninstall`):
→ Tell the user: `/plugin uninstall live-docs@claude-code-docs`
→ If they installed it before 3.0, when it was called `claude-docs`, point them to https://github.com/costiash/claude-code-docs/blob/main/UNINSTALL.md, which gives the steps for that case.
→ Optionally clean up the clone and cache: `rm -rf ~/.claude-code-docs` (this also removes `~/.claude-code-docs/cache/` and any generated courses).

**Course generation** (`--course <topic>`, `course <topic>`):
→ Use the `claude-docs-course` skill to generate an interactive HTML course on the given topic.

**Audit** (`audit`, `check my config`, `settings doctor`):
→ Use the `claude-docs-audit` skill to audit the user's Claude Code config against the current docs. The report suggests edits as diffs; the auditor has no Write or Edit tool and is instructed never to change the user's files. A path after `audit` (`/docs audit ../my-repo`) names the project directory to audit; a path is anything that starts with `/`, `.`, or `~`, or contains a `/`. Words naming a config area (`hooks`, `permissions`, `mcp`, `plugins`, `memory`, `settings`) set the audit's focus and pass to the skill; a path and an area may come in either order (`/docs audit hooks ../repo`). Only these six words set a focus: other areas a full audit also checks, such as `model`, `env`, `agents`, and `skills`, cannot narrow it. With nothing after `audit`, audit the current directory with no focus. Other words after `audit` (for example `audit logs` or `audit model`) are a docs topic: route the request to **Everything else**. Only the full phrases `check my config` and `settings doctor` trigger this route; a request that starts with `settings` or `check` but does not begin with either phrase is not routed here (such a request goes to whichever other route matches it, such as **Freshness check**, and is otherwise a topic lookup).

**Unlock** (`unlock <text>`, `what am I missing`, `is there a feature for`):
→ Use the `claude-docs-unlock` skill to find documented features that replace work the user does by hand. Pass it everything after the trigger phrase: a description of the manual work, a file or directory for the scout to read, or both. The scout has no Write or Edit tool and is instructed never to change the user's files. Only the full phrases `what am I missing` and `is there a feature for` trigger this route; a request that starts with `what` or `is` but does not begin with either phrase is not routed here (such a request goes to whichever other route matches it, such as **What's new** or **Freshness check**, and is otherwise a topic lookup).

**Upgrade check** (`upgrade-check [--since 7d|30d]`, `did anything break`, `breaking changes`):
→ Use the `claude-docs-upgrade` skill to check whether documentation changes in a recent window affect the user's project. Pass it everything after the trigger phrase: `--since <window>` sets the window (default `30d`; only `--since` sets it), and a path names the project directory to check (default: the current directory); a path is anything that starts with `/`, `.`, or `~`, or contains a `/`. Other words after the trigger phrase (for example `breaking changes in the messages API`) are a docs topic: route the request to **Everything else**. A bare window with no `--since` before it (such as `upgrade-check 7d`) is not a topic: tell the user to write `--since` before it (`/docs upgrade-check --since 7d`) and stop. The checker has no Write or Edit tool and is instructed never to change the user's files. Only the full phrases `did anything break` and `breaking changes` trigger this route; a request that starts with `did` or `breaking` but does not begin with either phrase is not routed here (such a request goes to whichever other route matches it, and is otherwise a topic lookup).

**Everything else** (topic lookups, questions, searches):
→ Use the `claude-docs` skill to find and present documentation.

## User's Request

The user requested: `$ARGUMENTS`
