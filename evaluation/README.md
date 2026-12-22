# Repeat the specialist comparison

[What changed in the answers](../EVALUATION.md) · [Latest comparison](#audit-and-claim-checks) · [Original pilot](pilot.tsv) · [Repeat runs](replay.tsv) · [Timing comparison](#specialist-timing-comparison) · [Exact prompts](prompts.json)

There are two ways to check the result. The offline test holds the report
constant and changes the agent name. The live comparison asks whether a user
gets a more useful answer from the whole workflow. Only the second uses
model calls, which can incur charges.

## 1. Isolate the checks offline

From the repository root with the [development tools](../CONTRIBUTING.md) and jq installed, run

```bash
uv run pytest -o addopts= -q tests/unit/test_{agent_binding,hook_checks,evaluation_trace,pilot_setup,*_outcomes,*_efficiency,*_properties,bounded_reads}.py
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

## Specialist timing comparison

The [timing log](speed.tsv) records a separate comparison on December 22.
Use the same prompts, pinned history, cache, read-only projects, client,
model and limits described above. Keep the earlier [repeat runs](replay.tsv)
separate. Timing varies even when the plugin is unchanged.

| Build | What ran | Git tree of `plugin/` |
|---|---|---|
| `inline` | One fresh single-session control per task | Same [control](inline.md) |
| `baseline` | Three trials per task at [47490bb6](https://github.com/costiash/claude-code-docs/commit/47490bb67d042800bc7e70376c10beab41a4329f) | `1198eb9b29a373b38575c532592a12e297189864` |
| `intermediate` | Three trials per task with batched reads and shorter reports | `1a44df2d32701b9749730867a4d0c806e23c34af` |
| `opening` | Three trials per task with the checked opening and additional diff checks | `04bb0a9a3957a8a869eaff2b59043f49c2e9beba` |
| `final` | Three further trials each for tickets and upgrades | `ce3c79eb8be98ee3883666960e53cb1f48155f74` |

The intermediate and opening builds were local. The first six completed
answers from the intermediate build all
triggered an opening rewrite. One audit diff duplicated a permission by
leaving a line as context and adding it again. We kept those observations
and repeated all four workflows after revising the handoff. One of those
upgrade answers omitted a DELETE condition. Ticket commands also took
longer by median and had corrections for embedded links and escaped
operators. The last change required individual field mappings, shorter
source quotes and positive shell tests. Only the migration and scout
agents and their two calling skills changed.

Use `comparison` to find the three trials after the last change to each
workflow. The `updated` group includes the audit and research results from
`opening` and the ticket and upgrade results from `final`. The other six
`opening` results are marked `superseded`. All 46 runs are in the log.

Reviewers used the [same criteria](#review-answers-without-the-labels).
They saw lettered answers in batches without build names. Check the
original task first, then review extra claims. The following observations
map the [results](../EVALUATION.md#specialist-execution-time) back to the log.

| Task | Baseline labels | Updated labels | What to look for |
|---|---|---|---|
| Audit | H, D, E | F, B, G | H had an indentation mismatch. F listed three valid entries after counting two. |
| Ticket | I, C, G | L, M, K | All updated answers used file redirection. L described print mode as sessionless. K suppressed parser diagnostics. |
| SDK | A, F, G | J, C, E | J overstated the same-machine restriction despite getting the options and sessions right. |
| Upgrade | G, H, J | L, M, K | L dismissed a runtime issue without inspecting the runtime. All three revised answers qualified the ID change by operation. |

Every updated upgrade run triggered both a report correction and an
answer rewrite. Across the 12 updated runs, only two final answers
used the checker's proposed opening verbatim. Several instructions
changed together, so the timing data cannot isolate the effect of
that suggestion. The extra tool denials involved read commands.
We kept those runs and did not expand their permissions.

The baseline and intermediate runs alternated start order within each task.
The updated runs started later. Sessions overlapped, and `pair` identifies
the repetition within a task. Use the per-task medians and the sum of the
12 client durations per full build. For future repeats, interleave the
published builds and reverse the starting order on alternate trials.

Run [trace.jq](trace.jq) first and keep its checks for ordered completion
and observed hooks. For each validated full run, measure each child from the
`written_at` time of `task_started` to the matching `task_notification`.
The first is the specialist and the second is the checker. Time spent
preparing a call or rewriting the answer is outside these intervals.
`checker_input_bytes` counts UTF-8 bytes of the checker's Skill arguments,
separately from tool-result bytes. These sizes do not measure billing.

Both agents return their reports directly to the caller as `Skill` tool
results. Check each result against its call ID. For blind review, copy
the final client result to a private, lettered file **after** the trial
ends. This copy never enters the plugin or the timing interval.

To extract these three columns from one validated full run, use

```bash
python3 - "$stream" <<'PY'
import json, sys
from datetime import datetime

with open(sys.argv[1]) as f:
    events = [json.loads(line) for line in f]
def ms(event):
    stamp = event["written_at"].replace("Z", "+00:00")
    return round(datetime.fromisoformat(stamp).timestamp() * 1000)
starts = [e for e in events if e.get("subtype") == "task_started"]
ends = {e["task_id"]: e for e in events if e.get("subtype") == "task_notification"}
times = [ms(ends[e["task_id"]]) - ms(e) for e in starts]
for start in starts:
    finish = ends[start["task_id"]]
    reply, = (t for e in events[events.index(finish) + 1:]
              if e["type"] == "user" and e.get("parent_tool_use_id") is None
              for t in e["message"]["content"] if isinstance(t, dict)
              and t.get("type") == "tool_result" and t.get("tool_use_id") == start["tool_use_id"])
    assert not reply.get("is_error") and reply["content"]
args, = (t["input"]["args"] for e in events if e["type"] == "assistant"
         for t in e["message"]["content"] if t.get("name") == "Skill"
         and t["input"].get("skill") == "live-docs:run-fact-checker")
assert len(times) == 2 and min(times) > 0
print(*times, len(args.encode("utf-8")), sep="\t")
PY
```

To reproduce a timing summary without calling a model, run from the
repo root. Select `precision.tsv` for the latest comparison or
`reliability.tsv` or `speed.tsv` for a previous comparison. Use Python
with assertions enabled. Each comparison group needs three different
repetitions per task, both named agents in order and complete hook data.

```bash
python3 - <<'PY'
import csv
from statistics import median

log = "precision.tsv"
roles = {"audit": "config-auditor", "unlock": "feature-scout",
         "research": "docs-researcher", "upgrade": "migration-guide"}
with open("evaluation/" + log) as f:
    rows = list(csv.DictReader(f, delimiter="\t"))
for group_name in ("baseline", "intermediate", "focused", "columns", "updated"):
    trials = [r for r in rows if r["comparison"] == group_name]
    if group_name == "focused" and log == "speed.tsv":
        continue
    if group_name == "columns" and log != "precision.tsv":
        continue
    assert len(trials) == 12
    for task, role in roles.items():
        group = [r for r in trials if r["task"] == task]
        assert sorted(r["pair"] for r in group) == ["1", "2", "3"]
        assert len({r["label"] for r in group}) == 3
        for r in group:
            assert r["completed_agents"] == f"live-docs:{role},live-docs:fact-checker"
            children = [int(r[k]) for k in ("specialist_ms", "checker_ms")]
            assert min(children) > 0 and sum(children) <= int(r["duration_ms"])
            for stage in ("report", "answer"):
                reasons = r[stage + "_reasons"]
                assert int(r[stage + "_blocks"]) == (0 if reasons == "-" else len(reasons.split(",")))
        fields = ("duration_ms", "specialist_ms", "checker_ms")
        print(group_name, task, *(median(int(r[k]) for r in group) for k in fields))
    fields = ("duration_ms", "specialist_ms", "checker_ms", "checker_input_bytes",
              "report_blocks", "answer_blocks", "denials")
    print(group_name, "totals", *(sum(int(r[k]) for r in trials) for k in fields))
PY
```

## Audit and claim checks

The [run log](reliability.tsv) records the next comparison on December 22.
Use the same four prompts, budgets, isolated projects, client, model and
permission policy. Recheck the pinned history, metadata and all 1,485 page
hashes after each run. The table identifies the plugin tree in each build.
The published tree (`8e0474391351874273b2bada8875c4849dee4a8a`) differs
from the last measured tree only by two comments in `answer-check.sh`
explaining a literal apostrophe to ShellCheck.

| Build | Trials | Git tree of `plugin/` |
|---|---:|---|
| `inline` | 4 | Same single-session [control](inline.md) |
| `baseline` | 12 + 1 excluded | `ce3c79eb8be98ee3883666960e53cb1f48155f74` at [bb7ff0e9](https://github.com/costiash/claude-code-docs/commit/bb7ff0e97d7cc52af215433b2b191e954e1951a3) |
| `intermediate` | 12 | `03dfc82447641c8db0c67704dc73c4ad8f2971ac` |
| `focused` | 12 | `47678215f70dd187c4f53846b8d638a9b2dc1d66` |
| `guarded` | 12 | `136e7c5f3728509162c96b6402be33238f072d28` |
| `qualified` | 9 | `59325b79824eba30adecaa40f582c0e74fca8bc7` |
| `storage` | 3 | `86acecd7cc006836ce22cdd6b7fb04e9347a0e89` |
| `scope` | 3 | `9a26cb4aa8187f64173391c44238b8e44ba64b9d` |
| `updated` | 3 | `066ed6ee42a1bc9f796da848daa4dc4a69bfefcf` |

Use the [timing procedure](#specialist-timing-comparison) above. Include
only rows whose **comparison** is `baseline` or `updated` in the before
and after numbers. This uses three trials after the last change to
each workflow. The baseline research trial marked `route` finished
in 103 seconds but started a
background shell task during the fact check. The unchanged trace filter
requires exactly two tasks. We retained the attempt, left unverified
fields blank with `-` and repeated the same trial. A [generated check](../tests/unit/test_evaluation_trace.py)
inserts an extra task at every position in a synthetic stream.

The baseline and intermediate builds alternated start order within each
task, with one baseline repeat. The later builds ran in separate
batches. Sessions overlapped. The first revision shortened audit lookups,
but reviewers still found claims about Git sharing and helper return types.
The next narrowed the scope of the reports. One migration lookup still hit
a permission rule while searching for an executable name in an example.
That answer omitted two field mappings and the DELETE restriction. The
`guarded` build limited that search to API details and fixed edge cases in
the evidence reader, whole-cache searches and checker. Its audit trials
are the final audit measurements.

The `qualified` build changed five skills for SDK research, ticket
classification and upgrades. We repeated those three workflows and
kept the ticket results. Two SDK answers still omitted the storage
condition. We added a check for same-host claims in the research branch
of the answer hook and repeated research. One upgrade answer inferred
that a field documented for one operation was exclusive to it. We
clarified the evidence needed for exclusivity in the two upgrade skills
and repeated upgrades. A negative control then exposed a false alarm
on a statement denying a host restriction. We narrowed that research
check and repeated the SDK trials. The log includes all 71 attempts.
Eighteen trials from earlier versions are marked `superseded`.

In the reasons columns, `count` indicates conflicting audit totals,
`verdict` a mismatch in the checker's accounting and `storage` an
unqualified host requirement. A correction request records the first
draft. Review the delivered answer separately.

| Task | Baseline labels | Updated labels |
|---|---|---|
| Audit | A, D, E | K, L, M |
| Ticket | G, C, F | N, O, P |
| SDK | B, E, G | T, U, V |
| Upgrade | C, B, D | Q, R, S |

### What a pass requires

Independent Codex reviewers received shuffled letters, the original
questions, fixtures and pinned pages. They saw no build labels. Later
batches used new letters, so the order could suggest a revision. Apply the
[original rubric](#review-answers-without-the-labels) first. Record extra
claims separately, including advice after the requested answer.

| Workflow | Invariant and negative control |
|---|---|
| Audit | The proposed hunk must match exactly once and remove only the broad grant. Vary the position, rule type and indentation. Count top-level findings and distinguish Git tracking from distribution. [Edits](../tests/unit/test_audit_outcomes.py) · [Lookup](../tests/unit/test_audit_properties.py) |
| Ticket | Require nonempty input, producer success, one response, explicit false error flag and a permitted result. Inspect live commands as text. Exercise only the fixed stub with bad inputs. [Command checks](../tests/unit/test_scout_research_outcomes.py) |
| Research | Verify all six language-specific options and which session receives new turns. Check the return type before inferring what a helper returns. Names, storage defaults and example pairings have separate scopes. [Claim checks](../tests/unit/test_claim_properties.py) |
| Upgrade | Require the dated optional header edit, ignored-file exclusion, gap disclosure, three health mappings and DELETE-only ID rename. Test the direction, operation and window boundaries independently. [Scope checks](../tests/unit/test_upgrade_outcomes.py) |
| All four | Unknown evidence, overflow and denied reads must remain distinct from an empty search. Verify declared totals, malformed checker responses and rejected claims in formatted text. [Search limits](../tests/unit/test_bounded_reads.py) · [Hook checks](../tests/unit/test_hook_properties.py) |

The offline properties test the commands, hooks and scoring rules. They
cannot decide whether a new sentence is true. Use the [review results](../EVALUATION.md#audit-speed-and-answer-accuracy)
alongside the timings.

## Ticket and SDK follow-up

The [latest log](precision.tsv) uses the [same four prompts](prompts.json),
[inputs](#pin-the-evidence-before-comparing-answers), client, model,
permissions and limits on December 22. Use the [timing procedure](#specialist-timing-comparison)
and the [same review criteria](#what-a-pass-requires). Compare `baseline`
and `updated` by the **comparison** column. The three repetitions per task
come from the last change to each workflow. Each full run must finish the
named specialist and then the fact-checker. Both return directly via
the Skill tool. Hook corrections count toward the time.

| Build | Trials | Git tree of `plugin/` |
|---|---:|---|
| `inline` | 4 | Same [control](inline.md) |
| `baseline` | 12 | `8e0474391351874273b2bada8875c4849dee4a8a` at [4bf87b49](https://github.com/costiash/claude-code-docs/commit/4bf87b496565c1e7b882eaf5a4f5f4f5e3b241e2) |
| `intermediate` | 12 | `f2e4318285dcebab89f9c4fb8907cedf0d330c57` |
| `focused` | 12 | `8deb9923ab0dd9bae2a2b614d2c6d8237234be00` |
| `columns` | 12 | `bbf0c2dc247bf7f39cfad36652d645fad3114816` |
| `qualified` | 12 | `e681ac52e7a9260678bc3dfaaf89e59741e044ba` |
| `scope` | 3 | `4533094aad9ac30d4a39d7c1fe2eb8b8338ca953` |
| `input` | 3 | `c4d9dd135806c136212ed97cc61e4a1039e532c6` |

The inline controls started first. Baseline and intermediate trials
overlapped, with the baseline starting first for repetitions 1 and 3.
Later builds started after those trials, with some overlap between
batches. The log gives UTC start times. A repetition number identifies
a trial within a task and build. It does not imply simultaneous starts.
The full plugin comparisons use separate per-task medians and summed
client durations. Keep the inline controls out of both statistics.

The first revision batched lookups and shortened reports. The focused
revision still required a report correction for every SDK answer.
Two of those answers missed a storage qualification. Ticket trials
2 and 3 each needed two evidence corrections across the two agents.
The next revision passed the requested columns with the original
question and asked the scout for short contiguous quotes. SDK answers
then took 57.7 seconds by median. One ticket answer still promised
visible errors despite capturing stdout. Audit K correctly withheld
a diff that duplicated a retained rule. The log marks it `missing`.

The qualified revision clarified stream handling and added checks for
Git warnings, negated host requirements and duplicate rules. An offline
mutation then exposed a false count warning when a duplicate was found
before the final category. The scope revision changed only that audit
check. We repeated the audit. Two ticket runs spent time on optional
tool restrictions. One also equated a conservative byte cutoff with
the documented cap. The input revision states the trust precondition
and distinguishes wrapper policy from CLI behavior. We repeated the
three ticket trials concurrently. The log marks the earlier qualified
audits and tickets `superseded`. The six qualified SDK and upgrade
results remain in `updated`. The packaged plugin tree
`2fe0a31c32ef8d2f789e4de0fda88315822e7325` adds only the directory
icon to the last measured build.

All 70 attempts are included. After completion, check the fixture contents,
Git tracking, plugin tree, metadata and hashes of all 1,485 cached pages
in each profile. The 66 full runs returned 132 direct tool results for
the two agents. The inline audit added grants, the inline upgrade
suggested an out-of-window edit and the inline ticket omitted failure
checks. Inline SDK research got the names right but overstated exclusivity.

The [hook properties](../tests/unit/test_hook_properties.py),
[Git failure tests](../tests/unit/test_project_search_sh.py) and
[JSON checks](../tests/unit/test_scout_precision.py) exercise those
failure modes outside the live client.

| Task | Baseline labels | Updated labels |
|---|---|---|
| Audit | C, I, B | S, R, Q |
| Ticket | D, J, C | Q, R, S |
| SDK | C, F, B | O, N, P |
| Upgrade | H, D, C | O, N, P |

Labels are local to this comparison and listed by repetition. The final
review used freshly shuffled copies of the baseline and updated answers
without build names or timing data. Reviewers had access to the original
questions, fixtures and cached sources. Review the [outcomes](../EVALUATION.md#ticket-and-sdk-follow-up)
separately from timings. The original ticket check requires nonempty
input. We also checked whether the wrapper rejects whitespace-only
files and whether its explanation distinguishes CLI errors written
to captured stdout from diagnostics on inherited stderr.
