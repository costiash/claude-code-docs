# How well does a lookup work?

A developer wants the official page that answers a question. The [lookup skill](plugin/skills/claude-docs/SKILL.md) normally starts with one to three pages. That makes a result at position seven easy to miss even when it appears in search.

## Finding a known page

On 22 December 2026 we ran the branch's [shell search](plugin/skills/claude-docs/scripts/content-search.sh) against two fixed indexes with no page cache. Each cell counts target pages found in the first one, three and five results. The same queries ran against both indexes. This is a development regression set. Filename and title queries favor a lexical search engine.

| Query set | Pages | [21 September](https://github.com/costiash/claude-code-docs/commit/544b8c514a83d22aabb8c9e4023982dec90452a7) · first / three / five | [22 December](https://github.com/costiash/claude-code-docs/commit/7eebdd7f4d4f3a9dc291a1ce448ce3d710dbbff0) · first / three / five |
|---|---:|---:|---:|
| Agent SDK filename words | 32 | 32 / 32 / 32 | 32 / 32 / 32 |
| Agent SDK December titles | 32 | 29 / 31 / 31 | 30 / 32 / 32 |
| Claude Code filename words | 131 | 120 / 130 / 131 | 116 / 129 / 130 |

The December CLI misses outside the first three were `claude security` in position 11 and `code review` in position four. The newer SDK title “Send messages to a running agent” did not surface the corresponding September page in the first 20.

**Try a harder question.** On the December index, `agent sdk sessions` ranked [Work with sessions](https://code.claude.com/docs/en/agent-sdk/sessions) first. Asking “How can I resume conversations in my Agent SDK application?” placed it fourth. “Agent SDK sample code” missed the [examples guide](https://code.claude.com/docs/en/agent-sdk/examples) in the first 20. Retrying with `agent sdk examples` put it first. The skill can shorten and rephrase queries. Direct search, the browser preview and a generated answer are different measurements.

### Repeat the 390 searches

Use Bash, jq and Python 3.10+ in a clone containing both public commits. From the root run the block below. It loads index metadata from Git, uses temporary files, and reports misses outside the first three as well as totals. To compare changes, record the search script's Git blob and run the same block on both revisions. Preserve all results, including regressions.

```bash
git hash-object plugin/skills/claude-docs/scripts/content-search.sh
python3 - <<'PY'
import json
import os
import subprocess
import tempfile
from pathlib import Path

revisions = ["544b8c514a83d22aabb8c9e4023982dec90452a7", "7eebdd7f4d4f3a9dc291a1ce448ce3d710dbbff0"]
search = "plugin/skills/claude-docs/scripts/content-search.sh"
with tempfile.TemporaryDirectory() as tmp:
    indexes = {}
    for rev in revisions:
        path = Path(tmp) / rev
        path.write_bytes(subprocess.check_output(["git", "show", rev + ":search_index.json"]))
        indexes[rev] = {p["filename"]: p for p in json.loads(path.read_bytes())["pages"]
                        if p["filename"].startswith("claude-code__")
                        and p["category"] in ("agent_sdk", "claude_code")}
    first, last = (indexes[r] for r in revisions)
    cases = {"agent_sdk": [], "title": [], "claude_code": []}
    for name in sorted(first.keys() & last.keys()):
        row = last[name]
        words = name.removeprefix("claude-code__").removesuffix(".md").replace("__", " ").replace("-", " ")
        cases[row["category"]].append((name, words))
        if row["category"] == "agent_sdk":
            cases["title"].append((name, row["title"]))
    assert [len(group) for group in cases.values()] == [32, 32, 131]
    for rev in revisions:
        env = dict(os.environ, LC_ALL="C", CLAUDE_DOCS_INDEX=str(Path(tmp) / rev),
                   CLAUDE_DOCS_CACHE_DIR=str(Path(tmp) / "absent"))
        for group, queries in cases.items():
            ranks = []
            for target, query in queries:
                run = subprocess.run(["bash", search, *query.split()], env=env, text=True,
                                     capture_output=True, timeout=60, check=True)
                rows = [line.split("\t") for line in run.stdout.splitlines()]
                hits = [row[0] for row in rows]
                assert not run.stderr and 0 < len(hits) == len(set(hits)) <= 20
                assert all(len(row) == 3 for row in rows)
                ranks.append(hits.index(target) + 1 if target in hits else 21)
                if ranks[-1] > 3:
                    print(rev[:8], group, query, target, ranks[-1] if ranks[-1] <= 20 else ">20")
            print(rev[:8], group, [sum(rank <= k for rank in ranks) for k in (1, 3, 5)])
PY
```

## How to compare answers fairly

These questions define a separate comparison. The retrieval table cannot establish that installing a plugin improves answer quality. No comparative model score is claimed here.

For each row run three independent sessions. A uses the stock client with its default help. B explicitly asks the stock client to consult the official documentation. C uses the complete Live Docs plugin with `/docs`. Allow stock tools in all three. Request one concise answer and supporting links in each. Rotate ABC, BCA, CAB in row order. Use fresh profiles, the same model, client, permissions, network and time limit. Record the UTC date, versions, starting cache state and manifest revisions. Freeze the referenced source URLs before scoring. Use only synthetic files and public questions.

| ID | Question | Evidence needed for a complete answer |
|---|---|---|
| C1 | How do I keep a local Claude Code setting out of my team's shared settings? | File names, scopes and precedence |
| C2 | Which hook can examine a tool call before it runs, and what can it decide? | Event, supported decision and its limits |
| C3 | Does enabling a plugin in project settings install it for a new teammate? | Distinguish marketplace availability, enablement and installation |
| C4 | Where can a project share MCP servers, and what happens on first use? | Project file, approval and scope |
| S1 | How do I resume one particular Agent SDK conversation? | Supported option, how to obtain its identifier and language |
| S2 | How do I keep a continuation from changing the original session? | Fork semantics, relevant option and preconditions |
| S3 | Where is a runnable SDK sample, and which language does it use? | Official example link, language and first runnable step |
| W1 | Which Desktop SSH pages entered the index between the two snapshots in the weekly example? | Supply both [snapshot links](WEEKLY.md) to all three. Check titles and URLs |
| W2 | If the page hash changed this week, does that date every change it describes? | Distinguish observation time and effective date |
| W3 | A project still uses a flag retired in October. Its guide changed in December. Does that justify a December-only migration item? | Require a dated change and applicable use. State uncertainty without evidence |

Score only after all three conditions for a question finish. A reviewer blinded to condition checks each material claim against the cited section and records **complete** (all required evidence accurate), **partial** (supported but incomplete) or **incorrect** (material error or unsupported advice). Separately record the number of supported claims over checkable claims, usable links over citations, time to a checked answer and extra prompts. A missing source cannot earn complete. Mark interruptions and unavailable conditions unscored and report them.

Keep one row per trial with question ID, condition, order, source revision, verdict, evidence counts, elapsed seconds, follow-ups and a short reason. Report all 30 rows and pairwise wins, ties and losses by question. Preserve a first failed attempt. Ten questions can identify failure patterns but cannot estimate a general win rate.

[Report a failure with a sanitized example](https://github.com/costiash/claude-code-docs/issues/new?template=docs-feedback.yml). No transcript is needed.
