# Example: Cross-Context Disambiguation

## User Query
> /docs skills

## Skill Reasoning
- User names a specific topic: "skills"
- Strategy: Direct manifest lookup
- Multiple product contexts expected

## Actions
1. Query the manifest:
   ```bash
   jq -r '.pages[] | select(.filename | test("skills")) | [.filename, .category] | @tsv' ~/.claude-code-docs/paths_manifest.json
   ```
2. The results come from different product contexts on both doc hosts, among them:
   - `claude-code__skills.md` → **Claude Code** (code.claude.com)
   - `claude-code__agent-sdk__skills.md` → **Agent SDK** (code.claude.com)
   - `docs__en__api__beta__skills.md` and related → **Claude API** (platform.claude.com)
   - `docs__en__agents-and-tools__agent-skills__overview.md` and related → **Agents & Tools** (platform.claude.com)
   - `docs__en__build-with-claude__skills-guide.md` and `docs__en__managed-agents__skills.md` → **Claude Documentation** (platform.claude.com)
3. Different contexts → ASK the user

## Output Format
"Skills exist across several Claude products with different purposes:

1. **Claude Code**: create, manage, and share skills in the CLI
2. **Agent SDK**: control which skills an SDK session can invoke, and author skills for it
3. **Claude API**: endpoints that create, list, and delete skills and their versions
4. **Agents & Tools**: what Agent Skills are, a quickstart, and authoring best practices
5. **Claude Documentation**: using skills through the API, and attaching them to Managed Agents

Which are you working with?"

[After user selects, e.g., "1. Claude Code"]

→ Print the cache directory with `printf '%s\n' "${CLAUDE_DOCS_CACHE_DIR:-$HOME/.claude-code-docs/cache}"`,
Read `<that path>/claude-code__skills.md` (on a cache miss:
`~/.claude-code-docs/plugin/scripts/fetch-docs.sh get "claude-code__skills.md"` first),
synthesize, present with the manifest's source link
([Extend Claude with skills](https://code.claude.com/docs/en/skills)).

---

## User Query (with SDK context)
> /docs how do I create messages in Python?

## Skill Reasoning
- User mentions "Python" → SDK language disambiguation applies
- Topic: "messages" + "create" + Python client SDK

## Actions
1. Run: `bash ~/.claude-code-docs/plugin/skills/claude-docs/scripts/content-search.sh 'python' 'messages' 'create'`
   Sample output (its first 5 lines on the index of manifest commit 826b7c0e; scores and
   order change as the docs change):
   ```
   claude-code__agent-sdk__python.md	Agent SDK reference - Python	61.33
   docs__en__cli-sdks-libraries__sdks__python.md	Python	29.44
   docs__en__api__messages__batches__create.md	Create a Message Batch	29.14
   docs__en__api__beta__messages__batches__create.md	Create a Message Batch (Beta)	29.12
   docs__en__api__messages__create.md	Create a Message	29.09
   ```
   The top hit, `claude-code__agent-sdk__python.md`, is the Agent SDK's Python reference, a
   different product. The Python client SDK and the API reference for the endpoint come
   further down, among the message batch endpoints.
2. Fetch and read `docs__en__cli-sdks-libraries__sdks__python.md`, plus
   `docs__en__api__messages__create.md` for the endpoint parameters
3. Present the Python SDK example
4. Note: "TypeScript equivalent: [TypeScript SDK](https://platform.claude.com/docs/en/cli-sdks-libraries/sdks/typescript)"

Sources:
- [Python SDK](https://platform.claude.com/docs/en/cli-sdks-libraries/sdks/python)
- [Create a Message](https://platform.claude.com/docs/en/api/messages/create)
