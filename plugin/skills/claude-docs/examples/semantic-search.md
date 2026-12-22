# Example: Semantic Search

## User Query
> /docs best practices for extended thinking in the API

## Skill Reasoning
- User asks a question with no exact filename match for "best practices for extended thinking"
- Strategy: Content search (default for questions and topics)
- **Keyword extraction:** Strip filler words → `"extended"` `"thinking"`
- "In the API" names the product: keep the platform docs and set other products' pages aside
- Check synonym table: "thinking" → also try "extended thinking", "adaptive thinking"

## Actions
1. Run:
   ```bash
   bash ~/.claude-code-docs/plugin/skills/claude-docs/scripts/content-search.sh 'extended' 'thinking'
   ```
2. Output is `filename<TAB>title<TAB>score`, best first. Sample output (its first 5 lines on
   the index of manifest commit 826b7c0e; scores and order change as the docs change):
   ```
   docs__en__build-with-claude__extended-thinking.md	Extended thinking (legacy)	95.7
   docs__en__build-with-claude__thinking-troubleshooting.md	Troubleshooting	39.04
   docs__en__api__errors.md	Errors	22.38
   claude-code__model-config.md	Model configuration	19.77
   docs__en__build-with-claude__compaction-thinking-blocks.md	Keep thinking blocks valid	19.49
   ```
3. The top hit, `docs__en__build-with-claude__extended-thinking.md`, is the legacy page: it opens
   with a warning that extended thinking is a legacy feature and links to adaptive thinking
   instead. The current overview, `docs__en__build-with-claude__thinking.md`, ranked 7th on that
   index, which kept no "extend" term for it. When the overview is not among the top hits, list
   the current thinking pages by filename (direct manifest lookup):
   ```bash
   jq -r --arg f 'build-with-claude__thinking' '.pages[] | select(.filename | test($f)) | .filename' ~/.claude-code-docs/paths_manifest.json
   ```
   On manifest commit 826b7c0e it printed:
   ```
   docs__en__build-with-claude__thinking.md
   docs__en__build-with-claude__thinking-steering-and-cost.md
   docs__en__build-with-claude__thinking-tool-workflows.md
   docs__en__build-with-claude__thinking-troubleshooting.md
   ```
4. `claude-code__model-config.md`, also in the results, is a Claude Code page, and the user
   asked about the API, so set it aside. Read three platform pages: the current overview,
   Steering and cost control (the page the legacy warning links to for adaptive thinking), and
   the legacy page.
   Print the cache directory with
   `printf '%s\n' "${CLAUDE_DOCS_CACHE_DIR:-$HOME/.claude-code-docs/cache}"` and read
   `docs__en__build-with-claude__thinking.md`,
   `docs__en__build-with-claude__thinking-steering-and-cost.md` and
   `docs__en__build-with-claude__extended-thinking.md` from `<that path>/<filename>`; on a cache
   miss, fetch first:
   `~/.claude-code-docs/plugin/scripts/fetch-docs.sh get "docs__en__build-with-claude__thinking.md"`
5. Lead with the current overview, and cite the legacy page as legacy
6. Get exact URLs from the manifest:
   ```bash
   jq -r '.pages[] | select(.filename=="docs__en__build-with-claude__thinking.md") | .url' ~/.claude-code-docs/paths_manifest.json
   ```

## Output Format
"Extended thinking with a fixed `budget_tokens` budget is a legacy feature, and the docs
recommend adaptive thinking instead...

[Synthesized best practices from the overview and Steering and cost control]

Sources:
- [Thinking overview](https://platform.claude.com/docs/en/build-with-claude/thinking)
- [Steering and cost control](https://platform.claude.com/docs/en/build-with-claude/thinking-steering-and-cost)
- [Extended thinking (legacy)](https://platform.claude.com/docs/en/build-with-claude/extended-thinking)"
