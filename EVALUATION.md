# What do the specialist agents add?

**The clearest difference was deciding which change belonged in a patch.** We gave
the same model the same local docs and a small project, then asked for changes
from the last seven days. Both answers found the right line. The migration guide
also found the release date and kept an older fix out of the patch.

[Latest results](#ticket-and-sdk-follow-up) · [Earlier audit results](#audit-speed-and-answer-accuracy) · [See the original pairs](#four-tasks-eight-live-runs) · [Repeat the pilot](evaluation/README.md) · [Check search rankings](#finding-a-known-page)

## Ticket and SDK follow-up

**Median response time fell 26.1% for ticket classification and 35.0%
for SDK research.** In all three revised trials the ticket command
checked the requested schema field and the SDK answer named all six
options and identified the session each choice affects.

We repeated the [four prompts](evaluation/prompts.json) on December 22.
The starting point was a fresh run of [4bf87b49](https://github.com/costiash/claude-code-docs/commit/4bf87b496565c1e7b882eaf5a4f5f4f5e3b241e2).
Each cell shows separate medians in seconds, from three runs per task
before and three after. The full response includes the caller and any
rewrites. The specialist and checker medians need not add up to it.

| Task | Full response | Specialist | Checker | What reviewers verified in all three revised answers |
|---|---:|---:|---:|---|
| Classify a ticket | 96.7 → 71.5 | 39.3 → 24.7 | 21.1 → 22.4 | File input, CLI success, exactly one JSON value, error flag, success subtype and an allowed label. All three now reject ASCII whitespace alone. |
| Compare SDKs | 81.9 → 53.3 | 32.4 → 20.1 | 20.0 → 10.5 | Both languages, the latest session in the current directory, a session selected by ID and a fork preserving its original. No unsupported host, helper or exclusivity claim. |
| Audit permissions | 77.4 → 61.7 | 17.9 → 17.7 | 16.4 → 13.8 | Exact removal of the wildcard, preserved status grant, correct counts, Git layout, tracking and parent discovery. |
| Check upgrades | 176.5 → 157.4 | 74.7 → 69.3 | 31.8 → 34.3 | Optional header removal alone, snapshot gap, three health mappings and the DELETE response restriction. |

Across 12 requests, summed durations fell **19.9%**, from 1,267.1 to
1,015.0 seconds. Specialist time fell 25.8%, checker time fell 1.6%
and checker input fell 16.2% by bytes. Hooks requested three report
corrections and four answer rewrites, down from five and eight.
Permission denials stayed at zero. The ticket and upgrade checkers
took longer by median. Against the [previous published measurements](#audit-speed-and-answer-accuracy),
tickets and research were faster, while audits and upgrades took
2.1 and 28.7 seconds longer respectively.

The SDK caller now passes the requested columns with the original
question. The researcher checks the relevant guide and each language
reference, leaving unrelated options out of the comparison. The scout
states its input assumptions and separates wrapper checks from CLI
guarantees. Both specialists still return evidence directly to the
caller, and a separate agent checks the draft. We also [tested a BM25
scoring change](#finding-a-known-page) and kept the current search.

**Remaining inaccuracies.** The revised ticket replies omitted utility
prerequisites such as `grep`. Two omitted their symlink restriction.
One gave the wrong wrapper message for a nonzero authentication failure.
One upgrade answer overstated what a syntax check proves about execution.
Another described the entire window in one claim despite disclosing
the missing dates. Reviewers inspected commands as text and checked
patches in memory. Live command execution and downstream compatibility
remain unverified.

The [method](evaluation/README.md#ticket-and-sdk-follow-up) and
[70-run log](evaluation/precision.tsv) include intermediate builds.
Sessions overlapped and the revised trials ran later. This small sample
cannot establish typical wait times or isolate the effect of one change.

## Audit speed and answer accuracy

**Median time inside the audit specialist fell 34.5% to 15.9 seconds, from 24.3
seconds on a fresh run of [bb7ff0e9](https://github.com/costiash/claude-code-docs/commit/bb7ff0e97d7cc52af215433b2b191e954e1951a3).**
The same build had measured 27.9 seconds in the previous comparison.
All three revised edits removed the wildcard, kept the exact status rule
and matched the original file. All three summaries counted the findings
correctly and distinguished parent paths from files actually read.

The auditor now looks up recurring permission rules, line numbers and
source links together. Missing or ambiguous sections still require
individual lookups. A denied read must be reported as a gap. The two
hooks also check whether audit counts match the findings and whether
the fact-check verdict accounts for every listed correction. The median
number of auditor tool calls fell from seven to four.

| Task | Full response (s) | Specialist (s) | Checker (s) | Reviewed outcomes |
|---|---:|---:|---:|---|
| Audit permissions | 72.2 → 59.6 | 24.3 → 15.9 | 19.9 → 16.9 | Three exact edits and correct counts. One earlier summary miscounted. |
| Classify a ticket | 91.1 → 92.8 | 35.9 → 33.3 | 18.4 → 33.9 | All three checked input, command success, one JSON value, the error flag and the label. All acknowledged CLI diagnostics. |
| Compare SDKs | 96.6 → 100.0 | 39.7 → 39.9 | 29.2 → 27.2 | All three gave the six option names and correct session effects. None imposed a host restriction across all storage backends. |
| Check upgrades | 146.0 → 128.7 | 53.4 → 55.5 | 41.1 → 19.9 | All three removed only the optional header, disclosed the snapshot gap, gave three health mappings and limited the ID rename to DELETE responses. |

Across the 12 requests, summed response time fell **7.9%**, from 1,244.5
to 1,146.6 seconds. Specialist time fell 3.1% and checker time fell 13.8%.
The checker received 9.4% fewer bytes. Report corrections stayed at three
and answer rewrites fell from eight to six. The median full response got
1.9% slower for tickets and 3.5% slower for SDK comparisons. All three
SDK answers triggered a rewrite for a same-host claim.

**Permission denials fell from two to zero** with the same permissions.
The previous published run had five. The two fresh denials were attempts
to read saved search output. Agents now limit searches and report gaps
when a read is denied. The revised runs returned 11.8% fewer tool-result
bytes to the caller and 15.4% fewer to the agents.

Reviewers scored the requested work and extra commentary separately.
Some qualifications still got lost. Two SDK replies described the value
of an asynchronous helper without mentioning its promise. One treated
a documented fork pairing as exclusive and left out a supporting link.
One audit was imprecise about how
rules merge. One ticket explanation omitted failure cases its command
actually handles. One upgrade reply left runtime requirements unclear,
and another suggested a sync without verifying that it would close the
gap. The hooks can catch counts and repeated claims. They cannot check
every paraphrase. We checked diffs in memory and read generated commands
as text.

The [run log](evaluation/reliability.tsv) and [method](evaluation/README.md#audit-and-claim-checks)
include the intermediate builds and exclusions. Each task had three
comparable trials before and three after. Times are separate medians.
The sessions overlapped, and the revised workflows ran later. The
measurements describe this sample. No workflow reached a tenfold speedup.

## Specialist execution time

**The 12 requests took 216 fewer seconds in total, a 14.7% reduction.**
Adding the individual response times gives 1,469 seconds before and 1,253
after. Time inside the four specialists fell 16.9% (573 to 476 seconds).
The separate fact-checker took 377 seconds before and 353 after.

We repeated the four prompts with the full plugin at [47490bb6](https://github.com/costiash/claude-code-docs/commit/47490bb67d042800bc7e70376c10beab41a4329f)
and the revised workflows. Each task had three trials per comparison group.
The same model ran the specialist and a separate fact-checker. Both hooks
kept their original checks and retry limits.

The researcher now takes clear comparisons directly, avoiding a second
round of initial searches. Agents can look up multiple source URLs at once,
keep each quotation with the claim it supports and pass the checker one
copy of a command or diff. The checker can return a verified first sentence
for the caller to reuse.

| Task | Full response (s) | Specialist (s) | Checker (s) | What reviewers checked |
|---|---:|---:|---:|---|
| Audit permissions | 88 → 83 | 24 → 28 | 31 → 22 | All three edits preserved the status rule and added no grants. Exact matches rose from two to three. |
| Classify a ticket | 109 → 88 | 39 → 33 | 28 → 31 | Both builds checked input, CLI failure, one JSON result and an allowed label in all three runs. All three revised commands passed the file directly through standard input. |
| Compare SDKs | 124 → 92 | 43 → 38 | 37 → 29 | Both builds gave all six option names and correct session effects in all three runs. |
| Check upgrades | 174 → 151 | 76 → 63 | 32 → 39 | All three runs on each build flagged the December 19–22 gap, limited the ID rename to DELETE responses and removed only the optional header. |

Each time is a separate median, before → after. Full response time includes
the caller's work. The audit agent took longer, but its checker was faster.
The ticket and upgrade checkers took longer. Across the 12 requests, the
checker received 21% fewer bytes. Hooks requested 4 report corrections
and 6 answer rewrites, down from 6 and 10. Tool permission denials rose
from 2 to 5. All requests finished with the same permissions.

Independent reviewers saw lettered answers, the synthetic projects and pinned
sources. They reviewed generated commands as text. We checked edit hunks
against the original files in memory. One audit summary undercounted the
entries it listed as fine. One SDK answer overstated the same-machine
restriction on resuming a session. One ticket answer incorrectly called
print mode sessionless. One upgrade answer dismissed TLS compatibility
without checking the runtime. The core checks held up, but extra claims
still need review.

The [timing log](evaluation/speed.tsv) includes intermediate builds and new
inline controls. The [method](evaluation/README.md#specialist-timing-comparison)
explains how to reproduce the timings. The sessions overlapped and the last
revision ran later. With three observations per task, these results describe
the measured runs and cannot predict a typical user's wait.

## What changed after the pilot

**The clearest gain was a smaller permissions change.** The project already
allowed `Bash(git status)`. The earlier auditor added permissions such as
`git log` in all three trials. The updated auditor kept only the existing
status rule in all three. Two diffs matched the original file exactly.
One had extra indentation. Review a suggested edit before applying it.

Before the timing work, we repeated the [same tasks](evaluation/prompts.json)
on December 22 with the same model and evidence. This earlier comparison
covered the full plugin at `9de07e08` and the changes in `47490bb6`,
three runs each. Times and tool-result bytes
are per-task medians. The original single-session comparison follows below.

| Task | What the blinded review found | Seconds, previous → updated | Main conversation bytes | Child session bytes |
|---|---|---:|---:|---:|
| Audit permissions | Minimal grants 0/3 → 3/3. All three updated answers distinguished the list of parent paths from the files actually read. | 84 → 92 | 6,635 → 7,002 | 42,957 → 38,789 |
| Classify a ticket | Commands checking for nonempty input, CLI failure, exactly one JSON result and an allowed label 0/3 → 3/3. We reviewed generated commands as text and exercised a fixed example with a stub. | 81 → 96 | 6,860 → 9,246 | 39,553 → 30,010 |
| Check upgrades | Explicit December 19–22 coverage gap 0/3 → 3/3. Correctly limited an ID rename to DELETE responses 2/3 → 3/3. Both builds kept all three patches to one header. | 160 → 175 | 8,440 → 11,922 | 91,242 → 74,154 |
| Compare SDKs | All six option names and the session affected were correct in 3/3 on both builds. One updated answer described an ID as a return value where the helper returns an object containing the ID. | 109 → 101 | 11,068 → 11,516 | 103,212 → 93,717 |

**Ticket handling still needs review.** Two commands put the ticket in a
command-line argument and stripped trailing newlines. One of those failed to
check whether the file read succeeded. Only one command used standard input
directly. One answer included a second optional snippet, and another put
explanation ahead of the requested command.

The new upgrade reports marked the three-day gap in the snapshot. One still
described three searchable files as the whole project, and one overlooked a
dated changelog. In the earlier build the report hook requested additional
identifier searches in all three trials. In the update it did so once.
The hook can ask for a missing search. It cannot tell whether the agent
interpreted the result correctly.

**In this earlier comparison,** only SDK research was faster by median.
Across 12 runs per build, first-line-only rewrites fell from six to three.
All final-answer rewrites fell from nine to eight, while report revisions
rose from five to six. One scout draft still cited an unindexed URL. The
hook caught it and the final answer omitted it. In the 12 updated runs,
tool results sent to the main conversation grew from 101,101 to 120,277
bytes and child-session results fell from 772,438 to 749,213 bytes.
The combined client durations rose from 1,295 to 1,490 seconds, about 15%.
Concurrent sessions mean these totals differ from elapsed wall time.

All 24 matched runs completed the expected specialist and fact-checker in
order. Replaying the original eight streams reproduced every recorded value.
When we removed the hook events from the four full runs, the new extractor
reported unavailable checks in all four. Previously it reported zero blocks.

The [run log and method](evaluation/README.md#repeat-runs-on-december-22)
separate the matched comparisons, single-session controls, development runs
and a repeated trial whose source pages changed. Small samples, overlapping
runs and differing permission denials limit the timing comparison. We kept
the existing retry limit. These observations cannot establish general accuracy.

## One project, two recommendations

In the original pilot, before the changes above,
`/docs upgrade-check --since 7d ./demo` ran against a script with a beta header,
a Python file using an older model and a duplicate header in a Git-ignored file.

| Decision | One session with the same search tools | Live Docs with the migration guide |
|---|---|---|
| What can I change this week? | Found `client.sh:3`. Inferred timing from a changed page and said it couldn't date the feature. | Matched `client.sh:3` to the [December 16 release note](https://platform.claude.com/docs/en/release-notes/overview). Explained why removing the header is optional. |
| What should stay out of the patch? | Labeled the model change older, then supplied a second patch for `legacy.py:2`. | Flagged the [November 30 retirement](https://platform.claude.com/docs/en/about-claude/model-deprecations) separately. Supplied just the header edit. |
| What else did it check? | Skipped the ignored copy. | Also skipped it. Reported that some migration guides went unread, so coverage was partial. |

The suggested patch removes one line while keeping the shell command intact.

```diff
 curl -s https://api.anthropic.com/v1/organizations/telemetry_destinations \
-    -H 'anthropic-beta: telemetry-destinations-2026-08-11' \
     -H 'anthropic-version: 2023-06-01'
```

Removing the header [changes some response fields](https://platform.claude.com/docs/en/manage-claude/opentelemetry/api#moving-from-the-beta).
The first draft told the user to update downstream readers. The fact-checker
asked it to remove that instruction because the project search found no reader.
The final answer kept the compatibility warning. It still mentioned an ID rename
without saying that it applied only to delete responses.

## Four tasks, eight live runs

On 22 December 2026 we ran each task once per condition with Claude Code
2.1.353 and `claude-opus-5-5`. The single session had the same local search
scripts, cached pages and project files, plus instructions for each task.
The full plugin added its own prompts, specialist sessions, fact-checker and
hooks. Times include revisions and are rounded to the nearest second.

| Task | Single session | Full plugin | Time, single → full |
|---|---|---|---:|
| [Migration guide](plugin/skills/run-migration-guide/SKILL.md) · seven-day upgrade | Found the header, missed its date and suggested two patches. | Dated one applicable edit and separated the older issue. | 44 → 162 s |
| [Docs researcher](plugin/skills/run-docs-researcher/SKILL.md) · compare SDK sessions | Got all six requested options right. An extra note suggested only TypeScript can resume at an earlier message. | Also got all six right. Found [Python’s `resume_session_at`](https://code.claude.com/docs/en/agent-sdk/python) alongside [TypeScript’s `resumeSessionAt`](https://code.claude.com/docs/en/agent-sdk/typescript). | 26 → 154 s |
| [Config auditor](plugin/skills/run-config-auditor/SKILL.md) · review Git permissions | Flagged `Bash(git *)` but replaced the existing status rule with new permissions. | Flagged the wildcard and kept status. Both suggested allowing commits without a demonstrated need. Neither edit met our minimality test. | 23 → 110 s |
| [Feature scout](plugin/skills/run-feature-scout/SKILL.md) · classify a ticket | Supplied a required two-value JSON field and read `.structured_output.label`. | Same core result. A check caught an unindexed link in the scout’s draft. The final answer omitted it. No clear improvement in the command. | 22 → 85 s |

**When is it worth the wait?** For a single flag or a known page, start with a direct
lookup. For a change that needs a date, a project match and a reviewable diff,
the extra checks helped here. Review suggested permissions yourself.

## What the skill binding changes

1. The [upgrade skill](plugin/skills/claude-docs-upgrade/SKILL.md) calls
   [`run-migration-guide`](plugin/skills/run-migration-guide/SKILL.md).
   Its `context: fork` and `agent: live-docs:migration-guide` run the
   [specialist](plugin/agents/migration-guide.md) in a separate conversation
   with [docs access](plugin/skills/docs-access/SKILL.md) preloaded.
2. The [report check](plugin/hooks/report-check.sh) uses the agent name to
   select the rules. In this run it asked for two explicit identifier searches.
   The guide ran them before returning the revised report.
3. The calling skill drafts the answer. A separate [fact-checker](plugin/agents/fact-checker.md)
   compares claims with cited lines. The [final check](plugin/hooks/answer-check.sh)
   can request a rewrite. In the audit, it caught a claim that no parent files
   were found. The revision said those files were outside the audit.

We saw all four named agents and all four fact-checks finish. The hooks requested
three report revisions and four answer revisions. Two answer revisions concerned
only the opening sentence. A revision count is a poor measure of accuracy.

**How much stayed out of the main conversation?** Across these four tasks,
tool results returned to the main conversation totaled **37,224 bytes** with
specialists versus **125,441 bytes** inline, about 70% less. The child sessions
received another **255,286 bytes**. The count includes reports and instructions
returned by tools. It excludes standalone prompts and assistant messages.
It cannot tell us how many tokens the whole workflow saved or spent.
See the [eight measurements](evaluation/pilot.tsv) and [counting method](evaluation/README.md#inspect-the-runs).

**Limits.** One pair per task can show a correction and its cost. It cannot
estimate a win rate or separate the influence of the prompts, agent binding
and hooks. The single session had one denied shell read in the migration case.
The snapshot ended December 19, three days before the run. No suggested command
or patch was executed. These are development examples, with no release verdict.

### Try a controlled check without calling a model

With the [development environment](CONTRIBUTING.md) and jq installed, run

```bash
uv run pytest -o addopts= -q tests/unit/test_hook_checks.py::test_same_report_with_and_without_migration_guide
```

The [test](tests/unit/test_hook_checks.py) feeds the same November entry and
December window to the real hook twice. A generic agent gets no intervention.
The named migration guide gets a request to fix the date mismatch. A separate
in-window example reaches the answer check, which asks for a missing fact check.
This isolates the hook's behavior. It cannot establish how often a model needs help.

For exact prompts, projects, evidence checks and caveats, see
[Repeat the specialist comparison](evaluation/README.md).

## Finding a known page

This separate experiment measures search ranking. The [lookup skill](plugin/skills/claude-docs/SKILL.md) normally starts with one to three pages. That makes a result at position seven easy to miss even when it appears in search.

On 22 December 2026 we ran the branch's [shell search](plugin/skills/claude-docs/scripts/content-search.sh) against two fixed indexes with no page cache. Each cell counts target pages found in the first one, three and five results. The same queries ran against both indexes. This is a development regression set. Filename and title queries favor a lexical search engine.

| Query set | Pages | [21 September](https://github.com/costiash/claude-code-docs/commit/544b8c514a83d22aabb8c9e4023982dec90452a7) · first / three / five | [22 December](https://github.com/costiash/claude-code-docs/commit/7eebdd7f4d4f3a9dc291a1ce448ce3d710dbbff0) · first / three / five |
|---|---:|---:|---:|
| Agent SDK filename words | 32 | 32 / 32 / 32 | 32 / 32 / 32 |
| Agent SDK December titles | 32 | 29 / 31 / 31 | 30 / 32 / 32 |
| Claude Code filename words | 131 | 120 / 130 / 131 | 116 / 129 / 130 |

The December CLI misses outside the first three were `claude security` in position 11 and `code review` in position four. The newer SDK title “Send messages to a running agent” did not surface the corresponding September page in the first 20.

**Would changing BM25 help?** The [ranker](plugin/skills/claude-docs/scripts/content-search.sh#L118-L166)
already uses inverse document frequency, term saturation and length
normalization (`k1 = 1.2`, `b = 0.75`), plus title, filename, heading
and query coverage weights. We tested replacing the upper median page
length with the arithmetic mean. Of 390 searches, 384 target ranks
stayed the same, four got worse and two improved.

| Length used | First | Top three | Top five |
|---|---:|---:|---:|
| Upper median, shipped | 359 | 386 | 388 |
| Arithmetic mean, experiment | 356 | 386 | 388 |

The same ordered top three also appeared under both methods for six
queries from earlier SDK and ticket runs against the pinned December 19
index and cache. The queries were `json-schema structured_output`,
`resume session`, `fork session`, `continue conversation`,
`continue conversation sdk` and `continue conversation fork`.
For the first query the SDK page ranked first and the CLI usage guide
moved from tenth to ninth. The agents already had access to the relevant
CLI guide and SDK signatures. We kept the existing ranking and changed
how the agents use the evidence. This tests one scoring change and
cannot measure the truth of a generated answer.

**Try a harder question.** On the December index, `agent sdk sessions` ranked [Work with sessions](https://code.claude.com/docs/en/agent-sdk/sessions) first. Asking “How can I resume conversations in my Agent SDK application?” placed it fourth. “Agent SDK sample code” missed the [examples guide](https://code.claude.com/docs/en/agent-sdk/examples) in the first 20. Retrying with `agent sdk examples` put it first. The skill can shorten and rephrase queries. Direct search, the browser preview and a generated answer are different measurements.

<details>
<summary>Repeat the 390 searches</summary>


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
    if os.environ.get("MEAN_LENGTH") == "1":
        script = Path(search).read_text()
        before = "sort | .[length / 2 | floor] // 1"
        assert script.count(before) == 1
        search = Path(tmp) / "mean.sh"
        search.write_text(script.replace(before, "if length > 0 then add / length else 1 end"))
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

For the BM25 comparison run that block twice, first with `MEAN_LENGTH=0`
and then with `MEAN_LENGTH=1` exported. Both used search script blob
`4e079b3c97be8b3e76362e3547d60e2e833d13ff`. For the six additional
queries use the same two scripts, with `CLAUDE_DOCS_INDEX` and
`CLAUDE_DOCS_CACHE_DIR` set to the [pinned inputs](evaluation/README.md#pin-the-evidence-before-comparing-answers).

</details>

<details>
<summary>Proposed follow-up with stock Claude Code</summary>

This future experiment asks how the plugin compares with a stock client and with explicit instructions to consult official docs. The eight runs above use an inline control with local search access. Keep the two experiments separate.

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

</details>

[Report a failure with a sanitized example](https://github.com/costiash/claude-code-docs/issues/new?template=docs-feedback.yml). No transcript is needed.
