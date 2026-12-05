# Claude Code Documentation Tool

**Website:** [costiash.github.io/claude-code-docs](https://costiash.github.io/claude-code-docs/) — live index stats, try the search in your browser, and watch a grounded hook build step by step.

[![Last Update](https://img.shields.io/github/last-commit/costiash/claude-code-docs/main.svg?label=docs%20updated)](https://github.com/costiash/claude-code-docs/commits/main)
[![Tests](https://github.com/costiash/claude-code-docs/actions/workflows/test.yml/badge.svg)](https://github.com/costiash/claude-code-docs/actions)
[![Platform](https://img.shields.io/badge/platform-macOS%20%7C%20Linux-lightgrey)](https://github.com/costiash/claude-code-docs)
[![Mentioned in Awesome Claude Code](https://awesome.re/mentioned-badge.svg)](https://github.com/hesreallyhim/awesome-claude-code)
[![Listed on ClaudePluginHub](https://www.claudepluginhub.com/badge/costiash-claude-docs-plugin)](https://www.claudepluginhub.com/plugins/costiash-claude-docs-plugin?ref=badge)

**Every official Claude doc page, always live, never redistributed.** Every page across `platform.claude.com` and `code.claude.com`, re-indexed every 3 hours — and your Claude reads the actual current page, not a stale copy or a guess from training data.

```bash
/plugin marketplace add costiash/claude-code-docs
/plugin install live-docs@claude-code-docs
```

Two commands. No Python, no MCP server, no API keys — the client is pure `bash` + `curl` + `jq`.

> **Had the plugin under its old name, `claude-docs`?** It is now `live-docs`, because `claude plugin validate` refuses plugin names that begin with `claude-`. This marketplace is pulled from a git repository, so Claude Code needs the new name installed once: in any session, run `/plugin marketplace update claude-code-docs`, then `/plugin install live-docs@claude-code-docs`. The marketplace also carries a `renames` entry, which lets Claude Code v2.1.193 or later move an enabled setting in your user, project, or local settings over to the new name; on an older Claude Code, also delete the old name's entry from `enabledPlugins` yourself, or update Claude Code. If your project's committed `.claude/settings.json` enables the plugin under its old name, change that key to `live-docs@claude-code-docs` and commit it. Background: [Host and maintain a marketplace](https://code.claude.com/docs/en/plugins/host-marketplace).

## The Architecture Nobody Else Uses

Most documentation tools pick one of two designs: **mirror the docs** into a repo (instantly stale between syncs, redistributes content that isn't theirs, ~100 MB clones) or **serve them through an MCP server** (another process to run, network round-trips per query, answers that flood your context window).

This tool does neither. The repository commits **only metadata** — a page manifest and a prose-free search index. Your machine fetches each `.md` page **directly from Anthropic's servers, on demand**, into a local cache. Claude searches the index first and reads only the pages it needs.

| | Web search | Docs mirrors | MCP docs servers | **This tool** |
|---|---|---|---|---|
| Freshness | Search-engine lag | Stale between syncs | Usually current | **Live page, every read** |
| Claude docs coverage | Hit-or-miss | Often partial | Generic libraries | **Every page, both sites** |
| Runtime dependencies | None | git + disk | MCP server + config | **bash, curl, jq** |
| Context cost per answer | Whole pages of noise | Full file reads | Large tool payloads | **Index hit → one targeted page** |
| Redistributes Anthropic's docs | No | **Yes, wholesale** | Varies | **Never — you fetch from the source** |

The compliance point is not a footnote: this repo contains **zero documentation prose — not at the tip, not anywhere in its history**. What you install is a map; the territory always comes fresh from Anthropic.

| Without claude-code-docs | With claude-code-docs |
|---|---|
| Claude guesses from training data | Claude reads the latest official docs |
| Broken or outdated URLs in answers | Correct `platform.claude.com` / `code.claude.com` links |
| "I think the API works like..." | "According to the documentation..." |
| You verify answers manually | Answers cite specific doc pages |

## What You Get

- **Auto-discovery** — ask anything about Claude Code, the API, SDKs, or prompt engineering and Claude reads the relevant docs before answering. No prefix, no command. This is the feature you'll forget is running — your answers are just correct.
- **`/docs` skill** — explicit lookups when you want them: `/docs hooks`, `/docs extended thinking`, `/docs Agent SDK sessions`
- **Specialist agents** — four subagents for jobs bigger than one lookup: Claude hands `docs-researcher` the questions that need more than three pages, compare two things, span the API and Claude Code, or ask for everything about a topic; `config-auditor` runs behind `/docs audit`, `feature-scout` behind `/docs unlock`, and `migration-guide` behind `/docs upgrade-check` ([details below](#specialist-agents))
- **Interactive Courses** — turn any topic into a self-contained animated HTML course (below — this one's unique)
- **Changelog Reports** — visual HTML reports of what changed in the docs, with one-click course generation per entry
- **Token-efficient by design** — search runs in shell against a prose-free index; Claude's context only ever pays for the specific pages it reads
- **Session-start auto-updates** — metadata syncs and changed pages re-fetch in the background every session. No cron jobs, no manual pulls.

On your first session after install, Claude clones the metadata repo to `~/.claude-code-docs/`, warms the page cache in the background, and activates the skills. That's the whole setup.

Measured on a clean machine (three runs, 838 pages): the first session is ready in 1–2 s and the full page cache lands in about 45–50 s. The cache and the metadata clone grow with the docs set: the cache takes 50–80 MB on disk (about 50 MB at 838 pages, 75–80 MB at 1,220) and the clone 4–7 MB.

## Specialist Agents

Some questions need many pages, and some checks need a look at your own files, before there is anything useful to say. The plugin ships four subagents for those jobs. Each works in its own context window and is instructed to search and read the docs with the same scripts the skills use, cite a docs page for every claim it makes about Claude, close with a Sources list, and say so when the docs don't cover something. Only its answer comes back to your conversation.

**Docs researcher** (`live-docs:docs-researcher`). When a question needs more than three pages, spans the API and Claude Code, compares two things, or asks for "everything about" a topic, the `claude-docs` skill has Claude hand it to this agent; single-page lookups stay in your conversation. The researcher reads 3 to 15 pages, from both doc sites when the question touches both, and returns one cited answer with a section on what the docs don't say. You can also call it by name:

```text
@agent-live-docs:docs-researcher compare hooks and MCP for intercepting tool calls
```

**Config audit** (`/docs audit [path]`). Checks your Claude Code configuration against the current docs. An area word after `audit` (only `hooks`, `permissions`, `mcp`, `plugins`, `memory`, or `settings`) sets the audit's focus, and a path names the project directory to audit. A small script lists which config files exist without opening them (your user settings and `CLAUDE.md`, the home directory's `~/.claude/settings.local.json`, plus the project's settings, `CLAUDE.md` and `CLAUDE.local.md` files, `.mcp.json`, agents, and skills), and the `live-docs:config-auditor` agent reads them, hooks and permission rules included. It sorts what it finds into Invalid, Deprecated/superseded, Security, Missing recommended, and Fine, each with a citation and each problem with a suggested diff; entries no docs page covers get a section of their own. Managed settings, rules, commands, output styles, `AGENTS.md`, MCP servers kept in `~/.claude.json`, user-level agents and skills, and files above the project directory are outside the audit.

```bash
/docs audit                  # this project and your user config
/docs audit hooks            # only the hooks
/docs audit ../other-repo    # another project
```

**Feature unlock** (`/docs unlock <what you do>`). Describe something you do by hand, point at a script or project that shows it, or both, and the `live-docs:feature-scout` agent looks for documented Claude Code or Claude API features that would do it for you. You get at most seven ranked items, each pairing the manual step with the feature, the one config line or command that sets it up, and a citation, plus a section on what you already use well. The scout is instructed to read only inside the path you name and not to run anything there.

```bash
/docs unlock I rerun claude in a bash loop until the tests pass
/docs unlock ./scripts/release.sh
```

**Upgrade check** (`/docs upgrade-check [--since 7d|30d] [path]`). Asks whether recent doc changes touch your project. The skill diffs the docs manifest over a window (30 days unless `--since` gives days or hours, such as `7d` or `24h`), and the `live-docs:migration-guide` agent reads the new and changed pages that record changes, such as changelogs and migration or deprecation pages. It then searches your project for the settings, flags, model IDs, and other identifiers those pages rename, remove, or change, skipping `node_modules`, `.git`, and the files git's ignore rules exclude (the project's own, and those of any repository it sits in). You get a checklist of `file:line` locations, each with what changed, a citation, and a suggested edit, or a plain statement that nothing is affected, with the changes it considered. It sees which pages changed, not what changed inside them, so it counts only a change that a page it reads states.

```bash
/docs upgrade-check                        # last 30 days, this project
/docs upgrade-check --since 7d ../app      # last 7 days, another project
```

**What the agents can change.** None of the four has a Write or Edit tool, and all four are also instructed never to change your files, so their fixes come back as diffs, config lines, and commands for you to review and apply.

**Where your files go.** The plugin sends your files to no service of its own. What an agent reads, such as your config files, the script or project you point the scout at, or the lines the upgrade check's project search finds, goes to the model as part of the agent's normal conversation, as with any file Claude reads in a session; the three agents that read your files are instructed not to repeat secret values in their answers. On a docs cache miss the agent downloads the public documentation page, and a check of recent doc changes can fetch more of this repository's public history into the docs clone (the first such check downloads the full metadata history once, about 25 MB); neither download carries your files.

## Interactive Courses — Learn Claude by Doing

> **No other docs tool does this.** Ask about any Claude topic and get a beautifully crafted, interactive HTML course — animated protocol diagrams, hands-on quizzes, code-with-English translations, in a dark Obsidian & Amber theme. One self-contained file, zero setup, opens right in your browser.

```bash
/docs --course hooks          # Generate a course on Claude Code hooks
/docs --course tool use       # Deep dive into the Tool Use API
/docs --course prompt caching # Master caching with visual explanations
```

Or just ask naturally after any docs response — Claude will offer to create a course on whatever you just looked up.

https://github.com/user-attachments/assets/e36ae4c1-2ee6-4932-b0a5-3463cd20e012

**What's inside a course:**
- **4-7 scroll-based modules** with a progressive learning arc
- **Protocol Conversations** — animated chat-style visualizations of how Client, API, Claude, and tools actually exchange messages
- **Code translations** — real API examples from the docs with line-by-line plain-English explanations
- **Quizzes that test application** — "What would you use for this scenario?", not "Define this term"
- **Glossary tooltips** on every Claude-specific term
- **Obsidian & Amber theme** — Instrument Serif headings, warm amber accents, grain textures, glass effects. Not your typical tutorial.

Courses are saved to `~/.claude-code-docs/courses/` so you can revisit them or share them with your team.

### Changelog Reports — the Docs→Learning Loop

Anthropic's documentation changes daily. Stay ahead of it:

```bash
/docs --report          # Last 7 days of changes
/docs --report 24h      # Last 24 hours
/docs --report 30d      # Last 30 days
```

You get a visual HTML report of recent added, changed, and removed pages — grouped by category, with counts for every category and summaries. And each entry carries a **"Create Course"** button: click, paste into Claude Code, and deep-dive into whatever just changed. Docs monitoring and learning in one loop.

## Usage

### Direct Lookups

```bash
/docs hooks                  # Claude Code hooks
/docs mcp                    # MCP server configuration
/docs agent sdk python       # Agent SDK Python guide
/docs --course hooks         # Generate an interactive course on hooks
/docs --report               # HTML changelog of recent doc changes
/docs -t                     # Check freshness (read-only)
/docs status                 # Cache status: cached / pending / stale pages
/docs what's new             # Recent documentation changes
/docs audit                  # Audit your Claude Code config against the docs
/docs unlock <what you do>   # Find documented features that replace manual work
/docs upgrade-check          # Check whether recent doc changes affect your project
```

### Natural Language Queries

The `/docs` skill understands intent — ask questions in plain English:

```bash
/docs what are the best practices for Agent SDK in Python?
/docs explain the differences between hooks and MCP
/docs how do I configure extended thinking for the API?
/docs show me all Agent SDK pages
```

Claude finds the right docs, reads them, and synthesizes a clear answer with source links.

### Or Just Ask (Auto-Discovery)

With the plugin installed you don't need `/docs` at all:

> "How do I set up MCP servers in Claude Code?"

Claude recognizes a documentation question and reads the relevant docs before answering — grounded answers with real URLs, every time.

## Documentation Coverage

The full Claude documentation set — every page on **platform.claude.com** and **code.claude.com**:

- **API Reference** — Messages API, Admin API, multi-language SDKs (Python, TypeScript, Go, Java, Ruby, C#, PHP)
- **Claude Code** — CLI docs: hooks, skills, MCP, plugins, settings, sub-agents
- **Core Documentation** — Guides, tutorials, prompt engineering, extended thinking
- **Agents & Tools** — MCP connectors, tool use patterns, agent capabilities
- **Agent SDK** — Python and TypeScript SDK guides, sessions, hooks, custom tools
- **About Claude** — Model capabilities, context windows, pricing
- **Testing & Evaluation** — Eval frameworks, testing guides
- **Release Notes** — Version history and changelogs

## Team / Organization Adoption

Auto-prompt every team member to install the plugin by adding this to your project's `.claude/settings.json`:

```json
{
  "extraKnownMarketplaces": {
    "claude-code-docs": {
      "source": {
        "source": "github",
        "repo": "costiash/claude-code-docs"
      }
    }
  },
  "enabledPlugins": {
    "live-docs@claude-code-docs": true
  }
}
```

Commit this file to your repository. When a team member trusts the project folder, they'll be prompted to install the marketplace and plugin automatically — no manual setup needed.

## How Updates Work

1. **Automatic (Plugin)** — Each session the metadata syncs (`git reset --hard origin/main`) and a background fetch updates only changed pages in the local cache
2. **Automatic (CI/CD)** — GitHub Actions regenerates the manifest + index from Anthropic's `llms.txt` + sitemaps every 3 hours
3. **On-Demand** — `/docs sync` fetches changed pages now; `/docs -t` checks freshness
4. **Safe** — Layered fail-closed safeguards: discovery floors, removal ceilings that distinguish a genuine upstream reorganisation from a broken discovery source, a cap on how much of the manifest may be carried forward through an outage, and an independent re-check of every rule in CI before any commit. A bad upstream day can delay an update; it cannot corrupt your docs — and it can no longer wedge the pipeline permanently: an upstream reorganisation is cleared by a single manual dispatch, and a persistent fetch outage simply holds the last good manifest until it passes.

## Legacy: Script Install (Migration)

For environments without plugin support:

```bash
curl -fsSL https://raw.githubusercontent.com/costiash/claude-code-docs/main/install.sh | bash
```

If Claude Code is detected, the script will guide you to install the plugin instead. Without Claude Code, it sets up the same metadata clone + on-demand fetching for basic documentation access.

> **Upgrading from a v1 (mirror) install?** Nothing to do — your next session auto-migrates. The SessionStart hook hard-syncs to the metadata-only v2 layout (removing the old committed `docs/`, preserving your cache and courses), then fetches pages on demand.

## Troubleshooting

| Problem | Solution |
|---------|----------|
| `/docs` not found | Restart Claude Code so the plugin loads; for a script install, check `ls ~/.claude-code-docs/` |
| Plugin missing, disabled, or reported as not cached after the rename | Run `/plugin marketplace update claude-code-docs`, then `/plugin install live-docs@claude-code-docs` (the plugin used to be called `claude-docs`). On a Claude Code older than v2.1.193, also delete the old name's entry from `enabledPlugins`; a project's committed `.claude/settings.json` needs its key changed to `live-docs@claude-code-docs` |
| `jq` missing | `brew install jq` (macOS) or `sudo apt install jq` (Debian/Ubuntu) — the only dependency not preinstalled everywhere |
| Docs seem outdated | `/docs sync` (or the SessionStart hook, which hard-syncs each session) forces an update; `/docs -t` only checks freshness |
| Plugin not working | Run `/plugin list` to verify installation |
| Script install fails | Install the plugin instead: `/plugin install live-docs@claude-code-docs` |

## Uninstalling

**Plugin:**
```bash
/plugin uninstall live-docs@claude-code-docs
```

Installed it before 3.0, when it was called `claude-docs`? [UNINSTALL.md](UNINSTALL.md) covers that case.

**Script install:**
```bash
~/.claude-code-docs/uninstall.sh
```

## Security

- **No documentation prose is committed** — the repo holds only metadata (manifest + lossy, non-reconstructible index), verified by tests on every CI run
- The client fetch layer enforces a **domain allowlist** (`code.claude.com`, `platform.claude.com`, `raw.githubusercontent.com`), HTTPS-only with no redirect following, atomic writes, sha256 integrity checks, and filename path-traversal protection
- The CI pipeline is **fail-closed at every layer**: discovery floors, manifest transition guards (removal share, stale share, fetched-OK floor), index carry-forward ceilings, and an independent jq re-check of all three transition rules before any commit — pinned to the Python constants by tests and executed, not just read
- Third-party CI actions are SHA-pinned; workflows run with least-privilege tokens; the shell client is tested on both Linux and macOS (BSD userland, bash 3.2) on every push
- 450+ automated tests, including a mocked-curl harness that exercises the client's security guards directly and an integration harness that executes the CI safeguard step against synthetic manifests

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for architecture overview, development setup, testing requirements, and PR guidelines.

## Acknowledgments

- **[Eric Buess](https://github.com/ericbuess)** — Creator of the [original claude-code-docs](https://github.com/ericbuess/claude-code-docs), the project that pioneered `/docs` in Claude Code and the foundation this tool grew from
- **[zarazhangrui/codebase-to-course](https://github.com/zarazhangrui/codebase-to-course)** — Inspiration for the interactive course generator skill
- **[Anthropic](https://www.anthropic.com/)** — For Claude Code and the documentation

## License

MIT License. Documentation content belongs to Anthropic. Tool code is open source — see [LICENSE](LICENSE).
