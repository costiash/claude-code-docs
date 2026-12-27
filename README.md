<div align="center">

<p align="center">
  <a href="https://costiash.github.io/claude-code-docs/">
    <img src="og-image.png" alt="Live Docs for Claude Code — local documentation index, specialist agents, and install commands" width="820">
  </a>
</p>

<p align="center">
  <a href="https://costiash.github.io/claude-code-docs/">
    <img src="https://img.shields.io/badge/Live_Docs_Web_Page-Try_Browser_Search_%26_v3.0_Interactive_Lab-f5a623?style=for-the-badge&labelColor=12131b&logo=githubpages&logoColor=f5a623" alt="Live Docs Web Page — Try Browser Search and v3.0 Interactive Lab">
  </a>
</p>

<p align="center">
  <a href="https://github.com/costiash/claude-code-docs/commits/main"><img src="https://img.shields.io/github/last-commit/costiash/claude-code-docs/main.svg?label=last%20commit" alt="Last Update"></a>
  <a href="https://github.com/costiash/claude-code-docs/actions"><img src="https://github.com/costiash/claude-code-docs/actions/workflows/test.yml/badge.svg" alt="Tests"></a>
  <a href="https://github.com/costiash/claude-code-docs"><img src="https://img.shields.io/badge/platform-macOS%20%7C%20Linux-lightgrey" alt="Platform"></a>
  <a href="https://github.com/hesreallyhim/awesome-claude-code"><img src="https://awesome.re/mentioned-badge.svg" alt="Mentioned in Awesome Claude Code"></a>
  <a href="https://www.claudepluginhub.com/plugins/costiash-claude-docs-plugin?ref=badge"><img src="https://www.claudepluginhub.com/badge/costiash-claude-docs-plugin" alt="Listed on ClaudePluginHub"></a>
  <a href="https://deepwiki.com/costiash/claude-code-docs"><img src="https://img.shields.io/badge/Ask-DeepWiki-blue" alt="Ask DeepWiki"></a>
</p>

</div>

---

# Live Docs for Claude Code

Find the official page behind a Claude Code, API or Agent SDK answer. Use `/docs` for a cited lookup, then compare recent documentation changes against the settings and flags your project actually uses.

[Try search in your browser](https://costiash.github.io/claude-code-docs/) · [See a sample report](WEEKLY.md) · [What the specialists add](EVALUATION.md) · [Report a missed lookup](https://github.com/costiash/claude-code-docs/issues/new?template=docs-feedback.yml)

- **Audit your Claude Code config** (`/docs audit`) — checks settings, hooks, permissions, memory, and `.mcp.json` against current official docs and returns reviewable diffs.
- **Scan your repo for doc/API changes** (`/docs upgrade-check --since 7d`) — matches dated changelog and migration updates against `file:line` references in your project.
- **Replace manual workflows** (`/docs unlock <what you do>`) — pairs hand-run scripts or steps with documented Claude Code and API features.
- **Cited cross-product lookups, changelogs & courses** (`/docs`, `/docs --report`, `/docs --course <topic>`) — searches a local prose-free index across `code.claude.com` and `platform.claude.com`.

## Try one lookup

For a quick question about Claude Code, [ask its built-in guide](https://code.claude.com/docs/en/how-claude-code-works#ask-claude-code-for-help). Live Docs adds a searchable local index across products, links you can check and reports that compare documentation snapshots.

Use Claude Code on macOS or Linux with Git, Bash, curl and jq. No separate API key, Python environment or MCP server is required by the plugin. The public marketplace follows [main](https://github.com/costiash/claude-code-docs/tree/main). A development branch can be ahead of it. Use the commands below when the marketplace lists `live-docs`.

```text
/plugin marketplace add costiash/claude-code-docs
/plugin install live-docs@claude-code-docs
```

Start a new session in an empty folder. Try this question before giving any agent project files.

```text
/docs agent sdk sessions
```

Ask how to resume a session. Look for [Work with sessions](https://code.claude.com/docs/en/agent-sdk/sessions) and check the cited instructions. If the results miss the topic, keep the product name and try a shorter phrase such as `/docs agent sdk examples` for sample code. If the page is missing, run `/docs status`. Pending pages can still be downloading. Run `/docs sync` when online or see [troubleshooting](#troubleshooting).

## What the plugin reads

The repository stores a manifest and a search index. A session-start hook refreshes a dedicated clone in `~/.claude-code-docs/` from GitHub and starts background downloads from Anthropic's sites and repository. Keep personal files out of that clone. Claude reads a local cache, so an older page can remain in use after an interrupted update. Metadata refreshes are scheduled every three hours. A new session does not guarantee the source has been rechecked.

An ordinary lookup needs no project input. Optional project checks can send local file content to the model as part of your conversation. Remove secrets first and review the [scope of each agent](#specialist-agents). A redaction instruction cannot guarantee that sensitive content stays private.

## Updating an existing installation

The marketplace remains `claude-code-docs`. The plugin changed from `claude-docs` to `live-docs`. When that rename is available on your marketplace, update Claude Code to v2.1.193 or later, run `/plugin marketplace update claude-code-docs` and start a new session. Claude Code can then follow the [marketplace rename](https://code.claude.com/docs/en/plugins/host-marketplace) and rewrite the enabled key without reinstalling. Background marketplace updates are optional.

If your team tracks `.claude/settings.json`, commit the rewritten key once. A teammate may already have a local rewrite that blocks the pull. Before you pull, save any local edits to `.claude/settings.json` in a private backup or a path-specific stash. Pull the team change, then reconcile your edits with the new `enabledPlugins` key.

## What you can do next

- **Look up a topic.** Ask naturally or use `/docs` to request a lookup explicitly. Single questions usually start with the first one to three search results.
- **Follow changes.** Run `/docs --report 7d` for a current report on demand. This [fixed example](WEEKLY.md) follows three new Desktop SSH guides from one week in December.
- **Check a project.** Try `/docs upgrade-check --since 7d` on a sanitized copy. A changed page alone does not establish that you need to change your code.

For scale, in three historical runs with 838 pages the first session was ready in 1–2 seconds and downloads finished in 45–50 seconds. Across 838 to 1,220 pages, the cache used 50–80 MB and the clone 4–8 MB. These are `du -h` measurements (1,024 KiB per MB). A different network or a larger index can change both time and space requirements.

## Specialist Agents

In the [latest four-task comparison](EVALUATION.md#ticket-and-sdk-follow-up), all three permission audits removed an overly broad Git rule without adding grants. All three SDK comparisons gave the six requested option names and their effects. Median response time fell from 82 to 53 seconds for SDK comparisons and from 97 to 71 seconds for ticket classification. The [review notes](EVALUATION.md#ticket-and-sdk-follow-up) cover the small sample and remaining errors in extra advice.

Four specialists handle questions that span many pages or require project evidence. A fifth agent checks the draft against its cited lines. Two hooks can ask for a correction when a quote is missing, an answer adds a new source or a section is lost. Each can send the work back once. If a check cannot run, the response can still reach you. Verify the evidence before applying an edit.

**Docs researcher** (`live-docs:docs-researcher`). When a question needs more than three pages, spans the API and Claude Code, compares two things, or asks for "everything about" a topic, the `claude-docs` skill hands it to this agent; single-page lookups stay in your conversation. The researcher reads 3 to 15 pages, from both doc sites when the question touches both, and Claude answers from its findings with a section on what the docs don't say. Ask as you would any question:

```text
/docs compare hooks and MCP for intercepting tool calls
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

**Upgrade check** (`/docs upgrade-check [--since 7d|30d] [path]`). Asks whether recent doc changes touch your project. The skill diffs the docs manifest over a window (30 days unless `--since` gives days or hours, such as `7d` or `24h`), and the `live-docs:migration-guide` agent reads the new and changed pages that record changes, such as changelogs and migration or deprecation pages. It then searches your project for the settings, flags, model IDs, and other identifiers those pages rename, remove, or change, skipping symbolic links, `node_modules`, `.git`, and the files git's ignore rules exclude (the project's own, and those of any repository it sits in). You get a checklist of `file:line` locations, each with what changed, a citation, and a suggested edit, or a summary of the changes considered and any remaining uncertainty. It sees which pages changed, not what changed inside them, so a recommendation requires a documented date in the window and a current project match. Undated changes stay under Changes considered.

```bash
/docs upgrade-check                        # last 30 days, this project
/docs upgrade-check --since 7d ../app      # last 7 days, another project
```

**What the agents can change.** None of the four has a Write or Edit tool, and all four are also instructed never to change your files, so their fixes come back as diffs, config lines, and commands for you to review and apply.

**Where your files go.** The plugin sends your files to no service of its own. What an agent reads, such as your config files, the script or project you point the scout at, or the lines the upgrade check's project search finds, goes to the model as part of the agent's normal conversation, as with any file Claude reads in a session; the three agents that read your files are instructed not to repeat secret values in their answers. On a docs cache miss the agent downloads the public documentation page, and a check of recent doc changes can fetch more of this repository's public history into the docs clone (the first such check downloads the full metadata history once, about 25 MB); neither download carries your files.

## Interactive Courses — Learn Claude by Doing

Ask for a self-contained HTML course with diagrams, quizzes and worked examples. Open the generated file in your browser and check its source links.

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

### Changelog reports

Compare two versions of the page manifest.

```bash
/docs --report          # Last 7 days of changes
/docs --report 24h      # Last 24 hours
/docs --report 30d      # Last 30 days
```

The report groups additions, changes and removals by category. It can show a subset of the entries. A changed hash tells you that the page content changed. Read the linked page to learn what the change means. See [a worked example](WEEKLY.md).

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

Open the cited pages to verify that the answer applies to your version.

### Or Just Ask (Auto-Discovery)

A documentation question can also trigger lookup automatically.

> "How do I set up MCP servers in Claude Code?"

If Claude skips the lookup, use `/docs` explicitly and ask for the supporting page.

## Documentation Coverage

The index discovers pages on **platform.claude.com** and **code.claude.com**, including these topics.

- **API Reference** — Messages API, Admin API, multi-language SDKs (Python, TypeScript, Go, Java, Ruby, C#, PHP)
- **Claude Code** — CLI docs: hooks, skills, MCP, plugins, settings, sub-agents
- **Core Documentation** — Guides, tutorials, prompt engineering, extended thinking
- **Agents & Tools** — MCP connectors, tool use patterns, agent capabilities
- **Agent SDK** — Python and TypeScript SDK guides, sessions, hooks, custom tools
- **About Claude** — Model capabilities, context windows, pricing
- **Testing & Evaluation** — Eval frameworks, testing guides
- **Release Notes** — Version history and changelogs

## Team / Organization Adoption

Give every team member the marketplace and turn the plugin on for the project by adding this to your project's `.claude/settings.json`:

```json
{
  "enabledPlugins": {
    "live-docs@claude-code-docs": true
  },
  "extraKnownMarketplaces": {
    "claude-code-docs": {
      "source": {
        "source": "github",
        "repo": "costiash/claude-code-docs"
      }
    }
  }
}
```

Commit this file to your repository. When a team member trusts the project folder, Claude Code adds the marketplace, but the setting does not install the plugin. Each team member runs `claude plugin install live-docs@claude-code-docs --scope project` once, in a terminal from the project, then starts a new Claude Code session or runs `/reload-plugins`.

## How Updates Work

1. At session start the hook attempts to refresh its dedicated clone with `git reset --hard origin/main`. If the refresh fails, the hook reports unknown freshness and can use previous local metadata. It runs the scripts from that clone. A background sync downloads missing, damaged or changed pages. For Claude Code and Agent SDK pages, it also checks `code.claude.com/docs/sitemap.xml` at most once every 10 minutes and fetches pages whose `lastmod` has advanced.
2. GitHub Actions schedules an index refresh every three hours. Discovery and manifest checks can delay publication during an outage or a large upstream reorganization.
3. Run `/docs sync` to fetch updates now or `/docs -t` to check freshness. A download that fails the client checks leaves any previous cached copy in place.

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
| Plugin missing, disabled, or reported as not cached after the rename | On a Claude Code older than v2.1.193, update Claude Code first. Then run `/plugin marketplace update claude-code-docs` and start a new Claude Code session, which moves the old `claude-docs` setting to `live-docs`. If Claude Code still reports the plugin as not cached, run `/reload-plugins` in the session; if that does not clear it, run `claude plugin install live-docs@claude-code-docs` in a terminal, then `/reload-plugins` again |
| `jq` missing | `brew install jq` (macOS) or `sudo apt install jq` (Debian/Ubuntu) — the only dependency not preinstalled everywhere |
| Docs seem outdated | Start a new session: it pulls the newest manifest, then syncs. `/docs sync` downloads every pending page now: missing, damaged, changed in your current manifest, or dated newer in the `code.claude.com` sitemap. A `platform.claude.com` page that Anthropic changed after the last manifest build waits for the next manifest. `/docs -t` only checks freshness |
| Plugin not working | Run `/plugin list` to verify installation |
| Script install fails | Install the plugin instead: `/plugin install live-docs@claude-code-docs` |

## Uninstalling

**Plugin:**
```bash
/plugin uninstall live-docs@claude-code-docs
```

Installed it before 3.0, when it was called `claude-docs`, or turned it on in a project's shared `.claude/settings.json`? [UNINSTALL.md](UNINSTALL.md) covers both cases.

**Script install:**
```bash
~/.claude-code-docs/uninstall.sh
```

## Security

- **Fetched pages stay out of Git.** CI builds a manifest and a lossy index. The client downloads the pages into your cache.
- The client fetch layer requests pages only over HTTPS, only from a **domain allowlist** (`code.claude.com`, `platform.claude.com`, and on `raw.githubusercontent.com` only the Claude Code `CHANGELOG.md`), and never follows a redirect. It writes each page atomically, under a filename that cannot leave the cache directory. The manifest's sha256 detects changed pages: when a page's entry changes, `sync` downloads the page again
- The client compares every download with the sha256 in the manifest, which CI computed over its own download after checking the body. It saves a download with that sha256 as matching the manifest. It saves a download that differs only if curl finished without an error, the server answered HTTP 200 without labelling the body as HTML, XML, JSON, zip, PDF, image, audio, video or font, and the body has at least 50 non-blank bytes, is not gzip-compressed, has no `<html` or `<!doctype` in its first 512 bytes (so a page that quotes `<html>` that early fails too), does not open with `<!`, `<?xml`, `<html`, `<head` or `<body` in those 512 bytes once blanks, UTF-8 BOM bytes and the HTML comments that close within them are skipped (a comment still open at byte 512 counts as `<!`), is not the Page Not Found page and is not a short body (under 300 non-blank bytes, with no heading) that says not found, temporarily unavailable or under maintenance. These are rules about shape, so a short error that starts with a heading, or a body the server cut off under HTTP 200, still passes them; the page is then checked again when the next manifest is published. A download that fails these checks never replaces the cached copy or its sidecar: the script prints the reason, and a page that `sync` was downloading stays pending for the next `sync`
- A page can differ from the manifest because Anthropic changed it after the manifest was built. The client keeps that page, Claude reads it, and `/docs status` counts it as `stale` as well as `cached`. When a newer manifest is published, the page counts as matching if that manifest records its sha256, with no download, and `sync` downloads it again if it does not. For Claude Code and Agent SDK pages, `sync` also follows the `lastmod` dates in `code.claude.com/docs/sitemap.xml`, and those downloads go through the same checks
- `sync` and `status` hash every cached page and compare it with the sha256 it was saved with, so `sync` downloads an emptied, truncated or edited page again. No hash protects you from a tampered manifest, which supplies the URL as well as the sha256: HTTPS, the host allowlist, the redirect ban and the filename checks limit what any manifest can make the client fetch
- CI checks include discovery floors, manifest transition guards (removal share, stale share, fetched-OK floor), index carry-forward ceilings, and an independent jq re-check of all three transition rules before any commit — pinned to the Python constants by tests and executed, not just read
- The shell client is tested on both Linux and macOS (BSD userland, bash 3.2) on pushes to `main` and pull requests targeting it. The metadata bot uses `GITHUB_TOKEN`, so its pushes do not trigger this workflow. A daily run checks for upstream drift.
- 1,400+ automated tests, including a mocked-curl harness that exercises the client's security guards directly, an integration harness that executes the CI safeguard step against synthetic manifests, and property test suites covering historical fixes and cross-layer invariants

## Contributing

[Share one sanitized example](https://github.com/costiash/claude-code-docs/issues/new?template=docs-feedback.yml) if a lookup or install went wrong. A question and the source you expected are enough. Leave out transcripts and private configuration.

See [CONTRIBUTING.md](CONTRIBUTING.md) for architecture overview, development setup, testing requirements, and PR guidelines.

## Acknowledgments

- **[Eric Buess](https://github.com/ericbuess)** — Creator of the [original claude-code-docs](https://github.com/ericbuess/claude-code-docs), the project that pioneered `/docs` in Claude Code and the foundation this tool grew from
- **[zarazhangrui/codebase-to-course](https://github.com/zarazhangrui/codebase-to-course)** — Inspiration for the interactive course generator skill
- **[Anthropic](https://www.anthropic.com/)** — For Claude Code and the documentation

## License

MIT License. Documentation content belongs to Anthropic — see [NOTICE](NOTICE). Tool code is open source — see [LICENSE](LICENSE).
