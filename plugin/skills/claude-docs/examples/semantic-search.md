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
   the index of manifest commit 712aaa08; scores and order change as the docs change):
   ```
   docs__en__build-with-claude__extended-thinking__reference.md	Extended thinking reference	128.55
   docs__en__build-with-claude__extended-thinking.md	Overview	72.92
   docs__en__build-with-claude__extended-thinking__troubleshooting.md	Troubleshooting	71.57
   docs__en__build-with-claude__extended-thinking__migration.md	Migration	67.51
   docs__en__build-with-claude__thinking__interleaved.md	Interleaved thinking	46.28
   ```
3. The top hits are the extended-thinking pages, which note that manual extended thinking is a
   legacy mode and point to adaptive thinking instead. When the current thinking overview
   (`docs__en__build-with-claude__thinking.md`) is not among the top hits, list the current
   thinking pages by filename (direct manifest lookup):
   ```bash
   jq -r --arg f 'build-with-claude__thinking' '.pages[] | select(.filename | test($f)) | .filename' ~/.claude-code-docs/paths_manifest.json
   ```
   On manifest commit 712aaa08 it included:
   ```
   docs__en__build-with-claude__thinking.md
   docs__en__build-with-claude__thinking-troubleshooting.md
   docs__en__build-with-claude__thinking__adaptive.md
   docs__en__build-with-claude__thinking__pricing.md
   ```
4. Read three platform pages: the current overview, Adaptive thinking, and the extended-thinking
   overview (so you can cover both adaptive thinking and legacy `budget_tokens` guidance).
   Print the cache directory with
   `printf '%s\n' "${CLAUDE_DOCS_CACHE_DIR:-$HOME/.claude-code-docs/cache}"` and read
   `docs__en__build-with-claude__thinking.md`,
   `docs__en__build-with-claude__thinking__adaptive.md` and
   `docs__en__build-with-claude__extended-thinking.md` from `<that path>/<filename>`; on a cache
   miss, fetch first:
   `~/.claude-code-docs/plugin/scripts/fetch-docs.sh get 'docs__en__build-with-claude__thinking.md'`
5. Lead with the current overview, and cite the legacy page as legacy
6. Get exact URLs from the manifest:
   ```bash
   jq -r --arg f 'docs__en__build-with-claude__thinking.md' '.pages[] | select(.filename == $f) | .url' ~/.claude-code-docs/paths_manifest.json
   ```

## Output Format
"Extended thinking with a fixed `budget_tokens` budget is a legacy feature, and the docs
recommend adaptive thinking instead...

[Synthesized best practices from the overview and Adaptive thinking]

Sources:
- [Thinking overview](https://platform.claude.com/docs/en/build-with-claude/thinking)
- [Adaptive thinking](https://platform.claude.com/docs/en/build-with-claude/thinking/adaptive)
- [Extended thinking (legacy)](https://platform.claude.com/docs/en/build-with-claude/extended-thinking)"
