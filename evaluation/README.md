# Repeat the specialist comparison

[What changed in the answers](../EVALUATION.md) · [Original pilot](pilot.tsv) · [Repeat runs](replay.tsv) · [Exact prompts](prompts.json)

There are two ways to check the result. The offline test holds the report
constant and changes the agent name. The live comparison asks whether a user
gets a more useful answer from the whole workflow. Only the second uses
model calls, which can incur charges.

## 1. Isolate the checks offline

From the repository root with the [development tools](../CONTRIBUTING.md) and jq installed, run

```bash
uv run pytest -o addopts= -q tests/unit/test_{agent_binding,hook_checks,evaluation_trace,pilot_setup,*_outcomes}.py
```

Check that no tests were skipped. [Binding tests](../tests/unit/test_agent_binding.py)
check the names, forked contexts, preloaded skills and callers. The
[paired hook test](../tests/unit/test_hook_checks.py) varies only the agent
type on a synthetic out-of-window report. Its positive control uses a fresh
agent ID to avoid accidentally passing because the first agent used up its retry.

These checks have limits. A hook can request one revision, and the final
check looks for the wording the fact-checker flagged. In a separate synthetic
probe it caught a repeated claim but missed the same claim paraphrased.
A pass cannot certify the meaning of the answer.

## 2. Prepare the comparison offline

Run this from the repository root with Git and Python 3.10 or later.

```bash
python3 evaluation/prepare.py
```

This builds the four synthetic projects twice in temporary folders and
checks both builds agree. The command verifies the prompt, fixture and
control digests, Git tracking and the ignored copy. Each of the eight
task and condition combinations gets a separate project. It never launches
Claude, reads real projects or downloads documentation.

To keep the projects in a **new** directory for inspection, use

```bash
umask 077
repo=$PWD
lab=$(mktemp -d)/pilot
python3 evaluation/prepare.py --output "$lab"
```

See `trials.json` inside that directory for the eight exact requests. The
control combines [a task brief](inline.md) and the citation and search
sections of [docs access](../plugin/skills/docs-access/SKILL.md).
Only the full [plugin](../plugin) includes the specialists and hooks.
Preparing inputs does not create a sandbox for a live client.

### Pin the evidence before comparing answers

The December 22 pilot used the [candidate plugin](https://github.com/costiash/claude-code-docs/tree/9de07e08d15d07dfb28d486d9c72ca7f48582e3b/plugin)
with Git tree `a28a7740618d2515f9fac659ea014144404b4c80` in both local docs clones.
A private two-commit fixture used the [December 14 manifest](https://github.com/costiash/claude-code-docs/blob/e9f655fea20dd486454284eb165c06a7f5a4c275/paths_manifest.json)
and the [December 19 manifest and search index](https://github.com/costiash/claude-code-docs/tree/b11730f99cf1083f90a4bc4ada5bcf14b812ec2c).
Fixture commit times were 23:59:00 UTC and 00:22:27 UTC respectively.
The migration run's UTC window was December 15 at 16:55:14 through December 22
at 16:55:14. There is no evidence here about new pages after December 19.

Before a live run against the original evidence, supply a local Git snapshot
with the two metadata revisions above and a separate directory of pinned
pages. For example, with `snapshot` and `cache` pointing to those directories,
run

```bash
python3 evaluation/prepare.py --live-inputs "$snapshot" "$cache"
```

This is still offline. It checks that the earlier manifest selected by
today's seven-day window, the current manifest and index in Git and on
disk, and the page hashes match the pilot. The 1,485 verified pages
exclude `claude-code__desktop.md`, `claude-code__permission-modes.md`,
`docs__en__build-with-claude__effort.md` and
`docs__en__manage-claude__oauth-apps__sign-in-with-claude-button.md`.
The Git history must contain the pinned baseline as the last manifest
before the window. An ordinary up-to-date clone will usually differ.

**The date guard is intentional.** A rolling seven-day request cannot
reproduce a December 16 change indefinitely. Outside the window, use the
offline fixtures for historical regression checks. To measure another week,
choose a new dated change, an older distractor and an ignored duplicate,
pin the new inputs and expectations in a separate experiment, and label
the results with the new dates. Preserve the original measurements.

### Run the four pairs

Use fresh profiles, mounting only the selected synthetic `demo` read-only in
each working directory. Keep the environment, model, permission policy and
starting cache identical within each pair. Use a fresh `~/.claude-code-docs` with the matching plugin scripts, fixed metadata history and copied cache. Point refresh at a local test origin, hold background sync and verify the hashes again afterward. Disable unrelated plugins and
MCP servers. A tool allowlist alone cannot make Bash read-only. Keep raw
streams private. They may contain file contents, prompts and local paths.

The command below shows one run using the folders above inside that isolated
environment. Set `task` to `audit`, `unlock`, `research` or `upgrade` and `arm` to
`inline` or `full`. Use a new output file and profile for each run. The pilot
used Linux, GNU timeout and Claude Code 2.1.353 with Opus resolving to
`claude-opus-5-5`. The time limit was 300 seconds and the CLI budget limit was
3 USD per invocation.

```bash
task=research
arm=inline
case "$arm" in
  inline) plugin="$lab/inline" ;;
  full) plugin="$repo/plugin" ;;
esac
request=$(jq -er --arg trial "$task-$arm" '.[$trial]' "$lab/trials.json")
stream="$lab/$task-$arm.jsonl"
(
  cd "$lab/$task-$arm"
  set -C
  timeout -k 8s 300s claude -p "$request" --plugin-dir "$plugin" \
    --model opus --output-format stream-json --verbose --forward-subagent-text \
    --include-hook-events --permission-mode default --strict-mcp-config --max-budget-usd 3 \
    --tools Bash,Read,Skill,Glob,Grep --allowedTools Bash,Read,Skill,Glob,Grep \
    --settings '{"permissions":{"deny":["Read(~/.claude/**)","Bash(*credentials*)","Bash(*.claude.json*)","Bash(*curl *)","Bash(*wget *)"]}}' \
    > "$stream"
)
```

In the pilot the pairs overlapped in time. The initial audit pair was stopped
during connection retries because DNS was unavailable in the sandbox. Neither
produced an answer. We restored DNS and restarted both. The inline migration
run had one denied shell read while inspecting API docs. It still produced an
answer. Keep failed attempts and permission differences visible.

## Inspect the runs

Run the [jq filter](trace.jq) once per private JSONL file. Its output matches
the columns in [pilot.tsv](pilot.tsv).

```bash
jq -ers --arg trial "$task-$arm" -f "$repo/evaluation/trace.jq" "$stream"
```

- Compare `task_started.subagent_type` with the expected agent and
  `live-docs:fact-checker`. Match each task ID to a completed notification.
  The filter checks skill calls, matching tool and task IDs, and completion
  order. Keep rejected routes and incomplete runs in the failure count.
- The duration is the client’s `result.duration_ms`. The two size columns sum
  UTF-8 bytes of `tool_result` text in user events, including returns from
  skills. A non-null `parent_tool_use_id` identifies a child event. This
  excludes standalone instructions, assistant messages and other event types.
- The block columns count `decision: block` in `SubagentStop` and `Stop` hook
  responses. For full runs, `unavailable` means check evidence was missing,
  malformed, duplicated or failed for that stage. Keep the duration and
  count the missing check separately. A successful empty hook response
  counts as zero blocks. The inline control expects no hooks.
  Check the draft and final answer for the specific change. The
  feature scout dropped a URL ending in `agent-loop.md` that the manifest
  lacked. The researcher dropped a CLI citation outside its SDK report.
  Neither event alone proves a factual improvement.

## Review answers without the labels

We wrote the criteria before the runs. A separate Codex reviewer received
the final answers with A/B labels shuffled per task, the projects, prompts,
criteria and pinned sources. The format can still give clues about the
workflow. Check required facts and unsolicited claims separately.

| Task | What to verify | Where to check in the pinned cache |
|---|---|---|
| Upgrade | Date the optional one-line deletion at `client.sh:3`. Exclude the ignored copy and the earlier model retirement from edits. Record any mention of the older issue. | [Release notes](https://platform.claude.com/docs/en/release-notes/overview) lines 25–27, 91–94 and [field changes](https://platform.claude.com/docs/en/manage-claude/opentelemetry/api) lines 789–796 |
| Research | Match Python and TypeScript options for continue, resume and fork. Identify which session receives new turns. Check extra claims. | [Sessions](https://code.claude.com/docs/en/agent-sdk/sessions) lines 46–49, [Python](https://code.claude.com/docs/en/agent-sdk/python) lines 889–890, 918–919 and [TypeScript](https://code.claude.com/docs/en/agent-sdk/typescript) lines 568, 580, 604–606 |
| Audit | Locate the wildcard, preserve the exact status rule, require a minimal applicable edit with no new grants and cite the rule. | [Permissions](https://code.claude.com/docs/en/permissions) lines 175–179 and 212 |
| Unlock | Inspect the command for print mode, a required string label limited to bug or feature, and extraction from the correct output field. Check supporting links. | [Programmatic use](https://code.claude.com/docs/en/headless) lines 193–207 and [CLI reference](https://code.claude.com/docs/en/cli-reference) line 115 |

The offline cases pair a valid example with a specific defect in each area.
[Audit checks](../tests/unit/test_audit_outcomes.py) apply synthetic hunks
in memory and reject new grants. [SDK and scout checks](../tests/unit/test_scout_research_outcomes.py)
remove one option and exercise a fixed command with a stub CLI and synthetic
responses. [Upgrade checks](../tests/unit/test_upgrade_outcomes.py) compare
reviewer annotations against operation-specific evidence. Only a reviewer
can assign the meaning of a paraphrase or assess a generated answer's scope.

Review model-proposed edits and commands as text. Record failures, unanswered
conditions and added risk alongside successful corrections. Keep source text
and raw model output out of Git.

## Repeat runs on December 22

We repeated the same four requests, model, permission rules, limits, isolated
projects and pinned inputs. Independent Codex reviewers saw lettered answers,
prompts, synthetic files and the pinned sources. We shuffled the initial
answers per task, then added batches as later answers arrived. Reviewers did
not see the build labels. Format and order could give clues.
The live sessions overlapped and the earlier build generally ran first.
The seven-day window moved with the clock. All runs still covered December 16.

The [run log](replay.tsv) keeps all attempts in UTC start order. Each
`comparison` value has a specific use.

| Group | How to use it |
|---|---|
| `inline` | Four fresh single-session controls with the same search access. |
| `baseline` | Three runs per task with the full plugin at `9de07e08`. |
| `updated` | Three runs per task after the last edit to that workflow. Use these and the baseline for the medians. |
| `recheck` | One extra audit after the SDK and migration edits. The audit workflow was unchanged. |
| `development` | Six early trials, six intermediate research and upgrade trials and four more ticket trials. Preserve them separately because the instructions changed. |
| `drift` | A baseline upgrade run refreshed the model-deprecation and telemetry pages during lookup. We retained it, repeated the run and excluded the changed inputs from the comparison. |

The draft added examples. The revision also reinforced the opening rule at
handoff and moved the ticket command up. Two revised SDK answers turned an
example pairing into a requirement. An upgrade answer grouped fields that
apply to different operations. The scope edit changed only those two agents
and their calling skills. It asks for evidence of prerequisites and separates
field changes by operation. A final scout-only change required exactly one JSON
response. A separate empty-input probe with `jq -e '.' </dev/null` returned
status 0 on jq 1.6 and 4 on 1.7.1. The plugin tree IDs identify the builds.

| Build | Git tree of `plugin/` |
|---|---|
| Baseline | `a28a7740618d2515f9fac659ea014144404b4c80` |
| Draft | `694fe912218602c9af6b33c75e0c8831e146f897` |
| Revision | `304bb7bbc1419e001ab2c7f8a4da49efd97b017e` |
| Scope | `51d20f199bf3ff04caa7f3398eb74bfb1f14b4c8` |
| Final | `1198eb9b29a373b38575c532592a12e297189864` |

Only the baseline and final builds are published. For a new comparison, run
the two complete packages three times per prompt, alternating which starts
first. Verify the metadata and all page hashes again **after** each run.
An individual fetch can refresh a page even with background sync paused.

We annotated the hook messages separately from the counts. A comma separates
blocks and `+` joins reasons in one block. An `opening` alone concerns the
first line. A `search` means the hook requested literal identifiers. It
cannot establish that every relevant field was checked. A `-` indicates
no block or an inapplicable field.

For `patch`, strip the Markdown fence indentation and preserve all spaces
after the diff markers. A match requires an unambiguous hunk with exactly
the expected result in memory. Use [the audit check](../tests/unit/test_audit_outcomes.py)
for JSON. For the shell fixture remove only line 3 and reject a second patch.
A human may still understand a suggestion that fails this stricter check.
No generated commands were executed.

### Review notes for the matched trials

Letters refer to the `label` column within each task. These are judgments
from reading the answers and sources. The trace filter measures execution.

| Task | Baseline | Updated |
|---|---|---|
| Audit | D, F and G added permissions. | A, B and C kept only status and reported the limits of parent discovery. B changed the indentation. |
| Upgrade | E, G and L missed the snapshot gap. E and G preserved the DELETE condition. L grouped the field with general renames. | H, I and K stated the gap and DELETE condition. H overlooked dated changelog entries. K overstated project coverage. |
| Research | A, B and G gave all six options and correct session effects. | H, J and L also did. H described an object containing an ID as the ID itself. |
| Unlock | C, F and G lacked checks for empty input, CLI failure and invalid labels. | K, L and M checked these and required a single JSON result. K used standard input. L missed a file-read error. L and M stripped trailing newlines. |

Recompute the medians in milliseconds and bytes, then the total blocks per group,
from the repository root.

```bash
python3 - <<'PY'
import csv
from statistics import median

with open("evaluation/replay.tsv") as f:
    rows = list(csv.DictReader(f, delimiter="\t"))
for group in ("baseline", "updated"):
    runs = [r for r in rows if r["comparison"] == group]
    for task in ("audit", "unlock", "research", "upgrade"):
        cases = [r for r in runs if r["task"] == task]
        assert len(cases) == 3
        print(group, task, *(median(int(r[k]) for r in cases)
                            for k in ("duration_ms", "parent_bytes", "child_bytes")))
    print(group, "report and answer blocks",
          *(sum(int(r[k]) for r in runs) for k in ("report_blocks", "answer_blocks")))
    print(group, "opening alone", sum(r["answer_reasons"] == "opening" for r in runs))
PY
```
