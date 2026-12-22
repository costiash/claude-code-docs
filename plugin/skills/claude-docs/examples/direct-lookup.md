# Example: Direct Lookup

## User Query
> /docs hooks

## Skill Reasoning
- User names a specific topic: "hooks"
- Strategy: Direct manifest lookup (exact topic named)
- No product context specified — search broadly

## Actions
1. Query the manifest:
   ```bash
   jq -r '.pages[] | select(.filename | test("hooks")) | .filename' ~/.claude-code-docs/paths_manifest.json
   ```
2. The results include:
   - `claude-code__hooks.md` (Claude Code CLI — "Hooks reference")
   - `claude-code__hooks-guide.md` (Claude Code CLI — "Automate actions with hooks")
   - `claude-code__agent-sdk__hooks.md` (Agent SDK — "Intercept and control agent behavior with hooks")
   - `docs__en__manage-claude__inference-hooks.md` and the other `inference-hooks` pages (Claude
     Documentation, such as "Configure Inference hooks")
   - `docs__en__api__beta__webhooks.md` and the other webhook pages (matched "hooks" inside
     "webhooks": irrelevant, drop them)
3. Print the cache directory with `printf '%s\n' "${CLAUDE_DOCS_CACHE_DIR:-$HOME/.claude-code-docs/cache}"`, then Read
   `<that path>/claude-code__hooks.md` and `<that path>/claude-code__hooks-guide.md`.
   On a cache miss, fetch first: `~/.claude-code-docs/plugin/scripts/fetch-docs.sh get "claude-code__hooks.md"`, then read.
4. Both CLI files are same context → synthesize
5. The Agent SDK file and the Inference hooks files are different contexts → note but include
   since "hooks" is unambiguous enough
6. Get exact source URLs from the manifest (never reconstruct from filenames):
   ```bash
   jq -r '.pages[] | select(.filename=="claude-code__hooks.md") | .url' ~/.claude-code-docs/paths_manifest.json
   ```

## Output Format
"Claude Code hooks allow you to run shell commands at specific points in Claude's workflow...

[Synthesized explanation from both CLI docs]

For Agent SDK hooks, see also the [Agent SDK hooks guide](https://code.claude.com/docs/en/agent-sdk/hooks).
For Inference hooks, see also [Inference hooks](https://platform.claude.com/docs/en/manage-claude/inference-hooks).

Sources:
- [Hooks reference](https://code.claude.com/docs/en/hooks)
- [Automate actions with hooks](https://code.claude.com/docs/en/hooks-guide)
- [Intercept and control agent behavior with hooks](https://code.claude.com/docs/en/agent-sdk/hooks)
- [Inference hooks](https://platform.claude.com/docs/en/manage-claude/inference-hooks)"
