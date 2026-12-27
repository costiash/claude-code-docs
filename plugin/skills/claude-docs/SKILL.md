---
name: claude-docs
description: >
  Search and read locally-stored Claude documentation covering Claude Code CLI,
  Claude API (Messages, tool use, vision, streaming, batch), Agent SDK (Python and
  TypeScript), prompt engineering, and all Anthropic platform docs. Use this skill
  whenever the user asks about Claude Code features (hooks, MCP servers, skills,
  plugins, settings, permissions, keybindings, sub-agents), the Anthropic API or
  any of its SDKs (Python, TypeScript, Go, Java), the Agent SDK (sessions, hooks,
  custom tools, MCP), model capabilities (context windows, extended thinking,
  pricing, rate limits, vision), prompt engineering best practices, or
  troubleshooting any Claude-related error. This skill provides instant access to
  official documentation files without web searches — always prefer it over
  web lookups for Claude and Anthropic topics. Comparisons and questions that
  need more than three pages start here too: this skill hands them to the
  docs-researcher agent and writes the answer from its report.
hooks:
  Stop:
    - hooks:
        - type: command
          command: '"${CLAUDE_PLUGIN_ROOT}"/hooks/answer-check.sh'
          once: true
          timeout: 30
---

# Claude Documentation Search Skill

Claude's official documentation is indexed locally. The clone at `~/.claude-code-docs/`
holds only metadata:
- `paths_manifest.json` — every page's filename, id, title, category, and source URL
- `search_index.json` — per-page titles, headings, and stemmed term counts

The actual `.md` pages are cached at `~/.claude-code-docs/cache/` (override:
`$CLAUDE_DOCS_CACHE_DIR`). A background sync keeps the cache current; any page not
yet cached is fetched on demand — see **Reading a doc** below.

## When to Use This Skill

Activate when the user asks about:
- Claude Code features: hooks, skills, MCP, plugins, settings, slash commands, sub-agents
- Claude API: messages, tool use, streaming, batch processing
- Agent SDK: Python/TypeScript SDK, sessions, custom tools, subagents
- Prompt engineering: best practices, system prompts, chain of thought
- Any topic covered by platform.claude.com or code.claude.com

## Search Strategy

If the question already meets a Delegation trigger below, delegate before
searching. The researcher runs the searches. Clarify ambiguous product
requests first.

The search scripts read the manifest + index, so they see **every** page whether or
not it is cached yet. Prefer them over globbing the cache. Put each search word in
single quotes, as the commands below do, so the shell expands nothing the user
typed, and write a `'` inside one as `'\''`.

### 1. Content search (default — questions and topics)

```bash
bash ~/.claude-code-docs/plugin/skills/claude-docs/scripts/content-search.sh '<keyword1>' '<keyword2>'
```

Output is `filename<TAB>title<TAB>score`, best first. **Keyword extraction:** strip filler,
keep domain terms — "how do I configure streaming" → `streaming configure`; "where do
hook settings live" → `hooks settings`. Take the top 1-3 filenames and read them (next
section). If the answer needs more than 3 pages, or the question is a comparison, spans
the API and Claude Code, or asks for "everything about", do not read them here: see
Delegation below.

### 2. Fuzzy search (approximate name)

User says "that caching doc", "something about checkpoint":

```bash
bash ~/.claude-code-docs/plugin/skills/claude-docs/scripts/fuzzy-search.sh '<query>'
```

Output is ranked filenames. Read the top match.

### 3. Direct manifest lookup (exact category/topic)

To list pages in a category or matching a filename fragment, query the manifest:

```bash
jq -r --arg f '<fragment>' '.pages[] | select(.filename | test($f)) | .filename' ~/.claude-code-docs/paths_manifest.json
jq -r '.pages[] | select(.category=="claude_code") | .filename' ~/.claude-code-docs/paths_manifest.json
```

## Delegation

Single-page lookups stay inline: search, read the one page, answer. Hand
the question to the docs-researcher agent instead of reading pages into this
context when **any** of these hold:

- the answer needs more than 3 pages;
- the question spans the API and Claude Code (platform.claude.com and
  code.claude.com pages together);
- it is a comparison ("hooks vs MCP", "Python SDK vs TypeScript SDK");
- it asks for "everything about" a topic.

The second trigger is about the *question*, not the search results: delegate
when the user deliberately asks across both products. If it is merely unclear
which product the user means, ask first (see "Different Product Contexts"
under Synthesis Rules) and delegate only if the answer is "both".

To delegate, invoke the `live-docs:run-docs-researcher` skill with the
Skill tool. Pass as its arguments the user's question verbatim, then, on new
lines, any filenames your search already found. For a comparison of named
choices with specific dimensions, append a final line
`Requested columns: <dimensions copied from the request>`.
This lists the fields to fill, with no proposed values. Skip it for
open-ended questions. Add no expected answer or
conclusion. The skill runs the docs-researcher agent and returns its research
report: findings with citations, the gaps, and the searches behind them. The
report is for you, not the user.

### Write the answer from the report

Example opening: Use a project setting for a shared default and a local setting for a personal override.

1. First line: one sentence of at most 40 words that answers the question,
   with nothing above it. For a question with several parts, cover every
   part in that sentence, or answer the main part and open the body with
   the rest. Never put a second sentence on that line. Put option lists in the body.
2. Then headings that follow the question's parts. For named comparisons,
   use one row per requested choice and columns for the requested dimensions.
   Copy the exact names in each language, effects, targets and conditions
   from the corresponding findings. Keep qualifications in their cells.
   Go directly from this table to the gaps heading. Drop unasked details
   before checking the draft, even if the researcher included them.
   Do not count the options or assert exclusivity in a named comparison
   unless explicitly requested and supported by the whole-cache searches.
   For option names and effects, omit helper calls, retrieval mechanics,
   storage, version history and other clients unless explicitly requested
   or necessary to qualify a requested effect. Distinguish which object
   changes from where or how the SDK can find it. Keep those lookup
   details out of a question about the target alone.
   Aim for 150 words plus sources. For broader questions expand up to
   600 words as needed for evidence and alternatives.
3. Take every claim from the report's findings, with its citation and the
   conditions it carries (scope, mode, platform, version). Do not widen a
   claim, join two the report keeps apart, or state one the report does not
   hold. Write "the only", "never" or a count only where the report's
   searches back it. A code example uses only the names, fields and
   signatures the report states. Keep the documented alternatives and
   interactions that change the answer, including the conditions on each.
4. `## What the docs don't say`: unresolved parts of the request in plain
   words. When fully covered, write “No gaps for this question.”
   Skip guesses about other combinations. Check headings and
   table labels against the gaps. If alternatives are unknown, describe the
   documented pairing ("use A with B"). Reserve "A requires B" for an
   explicit requirement in the cited lines.
5. `## Sources`: each page your answer cites, as `[title](url)` copied from
   the report.
6. Do not redo the research: make no new searches or page reads. When the
   report leaves part of the question open, say so under the gaps heading.

Add nothing the report does not state: no fact, example detail, code,
consequence or advice of your own. Keep each hedge and condition as the
report words it: "the search found no X" stays that, never "there is no X".

Before sending, invoke `live-docs:run-fact-checker` with the Skill tool.
Pass the complete draft followed by its supporting findings. Map each
claim to the report's `filename:line` and verbatim quotes, retaining all
conditions and search evidence for gaps and exclusive claims. Reference
draft rows by name instead of repeating their text. Include each shared
quote once. Send just the evidence supporting the draft, omitting unrelated
findings. Apply every change the checker lists. Start with its supported
`Delivery:` sentence alone, without the label. If missing or unsuitable,
use rule 1. Put the first body heading on a new line. Keep the course
prompt below. If the answer check lists problems,
fix only those and write the whole answer again.

## Reading a doc (cache-miss rule)

A search returns a **filename** (e.g. `claude-code__hooks.md`). Pages live in the
cache directory: `$CLAUDE_DOCS_CACHE_DIR` when it is set, otherwise
`~/.claude-code-docs/cache`. Print that directory once first, and use the absolute
path it prints wherever you read or test a page (Read, `[ -f ]`, `grep`, `sed`),
never `~` or a variable; in a command, quote it, since it can contain spaces:

```bash
printf '%s\n' "${CLAUDE_DOCS_CACHE_DIR:-$HOME/.claude-code-docs/cache}"
```

1. Read `<that path>/<filename>`.
2. **If it is not there** (not fetched yet), fetch it first, then read:
   ```bash
   ~/.claude-code-docs/plugin/scripts/fetch-docs.sh get '<filename>'
   ```
   then Read `<that path>/<filename>`: the script saves the page in that same
   directory.
3. If the fetch fails (offline, an HTTP error or a redirect upstream, a download that
   failed the download checks, or a cache it cannot write to), the script prints the
   page's `.md` URL on stderr after `Source:`. A failed fetch never removes a cached
   copy: read the page from the cache if it is there, and fall back to WebFetch on that
   URL only if it is not. When `get` exits 0 but says upstream still serves the cached
   copy, that copy is readable.

**To save context, prefer previewing large pages before reading them.** Pull a page's
structure from the index (title + headings) first — often the headings alone answer the
question and you skip loading a multi-KB body:
```bash
jq -r --arg f '<filename>' '.pages[] | select(.filename == $f) | .title, (.headings[]|"  "+.text)' ~/.claude-code-docs/search_index.json
```

## Synthesis Rules

### Same Product Context → SYNTHESIZE
When all matching docs share one product (all Claude Code, all Agent SDK, ...):
read them silently (up to 3 pages; more goes to the researcher, see Delegation), extract
relevant sections, present one unified answer, cite sources.

### Different Product Contexts → ASK
When matches span products (CLI + API + Agent SDK) and it is unclear which the user
means, ask. If the question itself deliberately spans them ("how does X in the API
relate to Y in Claude Code"), do not ask: delegate to the researcher (see Delegation).
Labels (see `manifest-reference.md`) map from `category`:

| category | Say to user |
|---|---|
| `claude_code` | **Claude Code CLI** |
| `agent_sdk` | **Claude Agent SDK** |
| `api_reference` | **Claude API** |
| `core_documentation` | **Claude Documentation** |
| `agents_and_tools` | **Agents & Tools** |
| `about_claude` | **About Claude** |
| `get_started` | **Getting Started** |
| `test_and_evaluate` | **Testing & Evaluation** |
| `release_notes` | **Release Notes** |
| `resources` | **Resources** |
| `prompt_library` | **Prompt Library** |

After selection → treat it as Same Product Context above: up to 3 pages inline, more
goes to the researcher (see Delegation).

### SDK Language Disambiguation
When the user names a language, narrow API/SDK results (e.g. `agent-sdk__python`,
`agent-sdk__typescript`, `api__go`, `api__java`). If none named but the query is about SDK
methods, present **Python** first and note TypeScript equivalents exist.

## URL Generation

Always cite source links. Get the **exact** URL from the manifest — never reconstruct it
from the filename (filenames are lossy; the manifest stores the verbatim URL):

```bash
jq -r --arg f '<filename>' '.pages[] | select(.filename == $f) | .url' ~/.claude-code-docs/paths_manifest.json
```

Example: `claude-code__hooks.md` → `https://code.claude.com/docs/en/hooks`.

## Common Synonyms

If the first three hits miss the requested topic, retry once with the product name and a shorter synonym from this table. Keep the product qualifier, for example `agent sdk examples` for Agent SDK sample code.

| User says | Search for |
|---|---|
| "sample code", "sample projects" | "examples" |
| "continue a conversation" | "resume", "sessions" |
| "function calling" | "tool use", "tool-use" |
| "system instructions" | "system prompt" |
| "JSON mode" | "structured outputs" |
| "thinking" | "extended thinking", "adaptive thinking" |
| "caching" | "prompt caching", "prompt-caching" |
| "files API" | "files", "pdf support" |
| "sub-agents" | "subagents", "sub-agents" |
| "environment variables" | "settings", "configuration" |
| "CI/CD" | "github actions", "gitlab" |

## No Results

If all strategies return nothing: try synonyms; try broader/narrower keywords; suggest
`/docs -t` to check freshness; note the topic may not be in the index.

## Post-Response Course Prompt

After presenting documentation, always append this block at the bottom:

---
> **Want to go deeper?** I can create an interactive course on this topic — visual explanations, animated diagrams, and hands-on quizzes in a single HTML file you can open in your browser.
> Just say **"create a course on [topic]"** or run `/docs --course [topic]`.

Replace `[topic]` with the actual topic the user asked about.

## Reference Files

- `manifest-reference.md` — Category-to-label mapping (single source of truth)
- `examples/direct-lookup.md` — Example: topic → search → synthesize
- `examples/semantic-search.md` — Example: question → content-search.sh → synthesize
- `examples/cross-context.md` — Example: ambiguous → ask context → synthesize
