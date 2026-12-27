---
name: docs-access
description: Reference for the live-docs agents on finding, reading and citing pages in the local Claude docs cache. Preloaded into each live-docs agent; not a task.
user-invocable: false
---

# Docs access

The docs index lives in `~/.claude-code-docs/` (`paths_manifest.json`,
`search_index.json`). Page bodies live in the cache. These commands are the
only way to find and read pages.

Before returning a report, resolve the filenames you cite against the
manifest using the command under Cite. A link inside a page may use a
different path. Use the manifest URL, including for secondary sources.
If a source cannot be resolved, omit its link and identify the evidence
gap rather than guessing a URL.

For multiple pages, resolve their URLs together. Replace the array with
the filenames you read, using the quoting rule below.
`jq -r --argjson files '["<filename>","<filename>"]' '.pages[] | select(.filename as $f | $files | index($f)) | [.filename, .url] | @tsv' ~/.claude-code-docs/paths_manifest.json`
Match rows by filename, regardless of order. A missing row is a gap.
Combine independent lookups in the same turn. Read each relevant section
once per agent, keeping the line numbers and conditions for all claims
it supports. Check each lookup for errors before relying on its output.
The auditor may use its cache-only `permission-evidence.sh` for numbered
sections and manifest URLs. Check uncovered claims as usual.

Search for the documented field or operation. Avoid unrelated executable
names, command examples and authentication details. Use numbered matches
only within selected pages. Never open saved tool output or transcripts.
On a permission denial stop that lookup and record the gap. Never retry
a denied lookup, even through a different command or tool.

For each whole-cache search below, replace `<grep>` with the filename-only
command. Check its status before limiting output to 8192 bytes.
`(files=$(<grep>) || exit $?; LC_ALL=C; if [ "${#files}" -ge 8192 ]; then echo "INCOMPLETE: narrow the search"; exit 3; fi; printf '%s\n' "$files")`
Only status 1 means no matches. Narrow terms only on overflow (3).
Treat denied searches as gaps. Never infer absence from partial results.

## Quoting

Put every keyword, phrase or path in single quotes, so the shell expands
nothing in it, and write a `'` inside one as `'\''`.

## Find pages

- Content search, for topics and questions. Prints `filename<TAB>title<TAB>score`, best first:
  `bash ~/.claude-code-docs/plugin/skills/claude-docs/scripts/content-search.sh '<keyword>' '<keyword>'`
- Fuzzy search, for a half-remembered page name. Prints ranked filenames:
  `bash ~/.claude-code-docs/plugin/skills/claude-docs/scripts/fuzzy-search.sh '<term>'`
- Section search, for every page title and section heading that contains a
  phrase. Prints `filename<TAB>heading`. Exit 1 means no heading matched:
  `bash ~/.claude-code-docs/plugin/scripts/section-search.sh '<phrase>' '<phrase>'`
- Pages in a category:
  `jq -r '.pages[] | select(.category=="claude_code") | .filename' ~/.claude-code-docs/paths_manifest.json`
  (categories: `cat ~/.claude-code-docs/plugin/skills/claude-docs/manifest-reference.md`)
- Pages that changed recently, narrowed by category, because the full diff
  can list more than a thousand pages:
  `(set -o pipefail; bash ~/.claude-code-docs/plugin/scripts/manifest-diff.sh --since 30d --json | jq -r 'to_entries[] | .key as $k | .value[] | select(.category=="claude_code") | [$k, .filename, .title] | @tsv')`
  If the pipeline fails, report that comparison history is unavailable.

The docs often name a feature with other words than a question uses. When a
search misses the topic in the first three results, keep the product name and retry once with these terms:

| Question says | Docs say |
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

## Read a page

1. Print the cache path once:
   `printf '%s\n' "${CLAUDE_DOCS_CACHE_DIR:-$HOME/.claude-code-docs/cache}"`
2. Read `<that path>/<filename>` with Read. Give Read that absolute path,
   never `~` or a variable.
3. If the file is not there, fetch it, then read it:
   `bash ~/.claude-code-docs/plugin/scripts/fetch-docs.sh get '<filename>'`
4. Only if that fetch fails, WebFetch the `.md` URL it prints on stderr after
   `Source:`. Never WebFetch a page the cache or `fetch-docs.sh` can give you.

For a long page, list its headings first:
`jq -r '.pages[] | select(.filename=="<filename>") | .title, (.headings[]|"  "+.text)' ~/.claude-code-docs/search_index.json`
Then find the part you need with `grep -n -e '<term>' '<that path>/<filename>'`
and read it with Read and an offset and limit, or with
`sed -n '<start>,<end>p' '<that path>/<filename>'`. Read the whole section a
claim rests on, not only the matching line.

## Search the whole cache

A claim that something is the only one of its kind, that there are exactly
N of something, or that the docs do not cover something rests on a search
of every cached page, not only the pages you read. Run both:

- the exact value: `grep -l -i -F -e '<value>' '<that path>'/*.md`
- the thing near the words for what it would do:
  `grep -l -i -E -e '<name>.{0,40}(<words>)|(<words>).{0,40}<name>' '<that path>'/*.md`

Keep each command on one line. Exit status 2 is an error, not an empty
result: fix the command and run it again. Read what matches. Make the claim
only when the search backs it; otherwise write it open ("include", "at
least").

## Cite

Cite each claim about Claude as `[page title](url)`, with the `url` copied
from `paths_manifest.json`, never built from a filename:
`jq -r '.pages[] | select(.filename=="<filename>") | .url' ~/.claude-code-docs/paths_manifest.json`

Back each claim with the line it rests on: its `filename:line` and 3 to 25
of its words, exactly as the page has them, in double quotes:
`` `claude-code__hooks.md:120` "exits with code 2 to block the tool call" ``.
Leave out any double quote inside the words. A check opens the cached page
and sends your report back if the words are not at that line.

A claim says what its cited line says, and no more. Keep the line's
conditions: its scope, mode, platform, event, version, each case it joins
with "or", and any mark that the feature is deprecated or limited to some
plans or users.

## Limits

- Bash is for the commands above and read-only checks the task names. Never
  create, change, or delete a file through Bash or any other tool. The
  commands above may update the docs clone and cache under
  `~/.claude-code-docs/`; that is the only change your work may cause.
- You run locally. Send no user file or config anywhere. Name a secret's key,
  never its value.
- When the docs do not cover something, say so. Never fill the gap from
  memory.
