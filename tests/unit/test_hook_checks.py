"""Behaviour of the two cleaning hooks around the live-docs agents.

report-check.sh runs on SubagentStop: it reads the agent's report and its
transcript, sends the agent back once when the report breaks a rule, and marks
the session when a run-* worker skill started the agent. answer-check.sh runs
on Stop from the invoking skill: when the session is marked it checks the
answer the user will see, and sends it back once.

Each test feeds the script the JSON Claude Code sends on stdin and reads what
it prints, the way Claude Code would.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

HOOKS = Path(__file__).parent.parent.parent / "plugin" / "hooks"
REPORT_CHECK = HOOKS / "report-check.sh"
ANSWER_CHECK = HOOKS / "answer-check.sh"

pytestmark = pytest.mark.skipif(not shutil.which("jq"), reason="requires jq")

HOOKS_URL = "https://code.claude.com/docs/en/hooks"
MEMORY_URL = "https://code.claude.com/docs/en/memory"
# A cached page: line 3 carries a link and emphasis, as real pages do.
HOOKS_PAGE = """# Hooks reference

* [Command hooks](#command-hooks): run a **shell command** on lifecycle events
Exit code 2 blocks the tool call and shows stderr to Claude.
"""
EV = '`claude-code__hooks.md:3` "Command hooks: run a shell command on lifecycle events"'
EV2 = '`claude-code__hooks.md:4` "Exit code 2 blocks the tool call"'


@pytest.fixture
def env(tmp_path):
    clone = tmp_path / "clone"
    clone.mkdir()
    (clone / "paths_manifest.json").write_text(json.dumps({"pages": [
        {"filename": "claude-code__hooks.md", "url": HOOKS_URL, "title": "Hooks reference"},
        {"filename": "claude-code__memory.md", "url": MEMORY_URL, "title": "Memory"},
    ]}))
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "claude-code__hooks.md").write_text(HOOKS_PAGE)
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    return dict(os.environ, TMPDIR=str(tmp), CLAUDE_DOCS_CLONE=str(clone), CLAUDE_DOCS_CACHE_DIR=str(cache))


def state_dir(env):
    return Path(env["TMPDIR"]) / f"live-docs-{os.getuid()}"


def transcript(tmp_path, commands, worker="run-docs-researcher", name="tx.jsonl"):
    lines = [{"type": "user", "message": {"content":
              f"Base directory for this skill: /x/plugin/skills/{worker}\n\nResearch this"}}]
    lines += [{"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Bash", "input": {"command": c}}]}} for c in commands]
    path = tmp_path / name
    path.write_text("".join(json.dumps(l) + "\n" for l in lines))
    return str(path)


def run(script, payload, env):
    r = subprocess.run(["bash", str(script)], input=json.dumps(payload), env=env,
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout) if r.stdout.strip() else None


def report_check(env, report, tx, agent="live-docs:docs-researcher", agent_id="a1", active=False):
    return run(REPORT_CHECK, {"session_id": "s1", "agent_id": agent_id, "agent_type": agent,
                              "last_assistant_message": report, "agent_transcript_path": tx,
                              "stop_hook_active": active}, env)


GOOD_REPORT = f"""Answer: Hooks run shell commands on lifecycle events.

## Findings
- A hook runs a command on an event [Hooks reference]({HOOKS_URL}), {EV}

## Gaps
None

## Searches
- `grep -l -i -F -e 'only' '/c'/*.md`: 2 files

## Sources
- [Hooks reference]({HOOKS_URL})
"""
FULL_RUN = ["bash ~/.claude-code-docs/plugin/scripts/section-search.sh 'lifecycle events'",
            "grep -l -i -F -e 'hook' '/home/u/.claude-code-docs/cache'/*.md"]


def test_same_report_with_and_without_migration_guide(env, tmp_path):
    """Hold the text fixed, then follow the bound report through both real hooks."""
    tx = transcript(tmp_path, [], worker="run-migration-guide")
    report = (f"Summary: 1 item\nWindow UTC: 2026-12-15T12:00:00Z to 2026-12-22T12:00:00Z\n\n"
              f"## Checklist\n- [ ] `demo.sh:3` [2026-11-30] Check the exit code. [Hooks]({HOOKS_URL}), {EV2}\n\n"
              f"## Changes considered\nNone.\n\n## Sources\n- [Hooks]({HOOKS_URL})\n")
    due = state_dir(env) / "answer-due-s1"
    assert report_check(env, report, tx, agent="general-purpose") is None
    assert not due.exists()

    agent = "live-docs:migration-guide"
    out = report_check(env, report, tx, agent=agent)
    assert out is not None
    assert out["decision"] == "block" and "window" in out["reason"]
    assert not due.exists()

    # Use an independent first attempt so the one-retry limit cannot hide a bad control.
    valid = report.replace("2026-11-30", "2026-12-16")
    assert report_check(env, valid, tx, agent=agent, agent_id="a2") is None
    assert due.read_text().splitlines() == ["migration", HOOKS_URL]
    unchecked = answer_check(env, valid, mark=False)
    assert unchecked is not None and "No fact check ran" in unchecked["reason"]


class TestReportCheck:
    def test_a_good_report_passes_and_marks_the_answer_due(self, env, tmp_path):
        assert report_check(env, GOOD_REPORT, transcript(tmp_path, FULL_RUN)) is None
        assert (state_dir(env) / "answer-due-s1").read_text().splitlines()[0] == "researcher"

    def test_the_mark_holds_the_kind_and_every_link_the_report_cites(self, env, tmp_path):
        report_check(env, GOOD_REPORT, transcript(tmp_path, FULL_RUN))
        lines = (state_dir(env) / "answer-due-s1").read_text().splitlines()
        assert lines == ["researcher", HOOKS_URL]

    @pytest.mark.parametrize("agent", ["general-purpose", "", "docs-researcher", "other:docs-researcher"])
    def test_other_agents_are_left_alone(self, env, tmp_path, agent):
        assert report_check(env, "", transcript(tmp_path, []), agent=agent) is None
        assert not state_dir(env).exists() or not list(state_dir(env).iterdir())

    def test_an_empty_report_is_sent_back(self, env, tmp_path):
        out = report_check(env, "  \n", transcript(tmp_path, FULL_RUN))
        assert out["decision"] == "block" and "The report is empty." in out["reason"]

    def test_each_broken_rule_is_named_in_one_send_back(self, env, tmp_path):
        report = (GOOD_REPORT.replace("## Gaps\nNone\n\n", "")
                  .replace("Hooks run shell commands", "A hook is the only way to run commands")
                  .replace(f"]({HOOKS_URL})", f"]({HOOKS_URL}x)"))
        out = report_check(env, report, transcript(tmp_path, ["bash content-search.sh 'hooks'"]))
        reason = out["reason"]
        assert "The heading `## Gaps` is missing." in reason
        assert "no section search" in reason
        assert "A hook is the only way to run commands" in reason
        assert f"{HOOKS_URL}x" in reason
        assert "return the whole report again" in reason

    def test_the_agent_is_sent_back_only_once(self, env, tmp_path):
        tx = transcript(tmp_path, [])
        assert report_check(env, "", tx)["decision"] == "block"
        assert report_check(env, "", tx) is None
        # The next run of the same agent type starts afresh.
        assert report_check(env, "", tx, agent_id="a2")["decision"] == "block"

    def test_a_continuation_is_never_blocked(self, env, tmp_path):
        assert report_check(env, "", transcript(tmp_path, []), active=True) is None

    def test_a_closed_claim_passes_once_a_whole_cache_search_ran(self, env, tmp_path):
        report = GOOD_REPORT.replace("Hooks run shell commands", "Hooks are the only way to run commands")
        assert report_check(env, report, transcript(tmp_path, FULL_RUN)) is None

    @pytest.mark.parametrize("line", [
        "- Claude Code offers three ways to approve a tool call",
        "- An MCP server can only receive calls to its own tools",
        "- The docs don't say how long a hook may run",
        "- Exactly two settings control this",
    ])
    def test_closed_claims_need_a_whole_cache_search(self, env, tmp_path, line):
        report = GOOD_REPORT.replace("## Gaps", line + "\n\n## Gaps")
        searched_pages_only = ["bash section-search.sh 'x'", "grep -n -e 'x' '/c/claude-code__hooks.md'"]
        out = report_check(env, report, transcript(tmp_path, searched_pages_only))
        assert out and line[2:] in out["reason"]

    def test_a_gap_is_a_silence_claim(self, env, tmp_path):
        report = GOOD_REPORT.replace("## Gaps\nNone", "## Gaps\n- How long a hook may run")
        out = report_check(env, report, transcript(tmp_path, ["bash section-search.sh 'x'"]))
        assert "How long a hook may run" in out["reason"]

    def test_words_in_code_searches_and_sources_are_not_claims(self, env, tmp_path):
        report = GOOD_REPORT.replace("## Searches\n", "## Searches\n- `the only way`: 0 files\n") \
            .replace("- A hook runs", "- Set `only` to true; a hook runs")
        out = report_check(env, report, transcript(tmp_path, ["bash section-search.sh 'x'"]))
        assert out is None

    def test_an_unreadable_transcript_skips_the_transcript_rules(self, env, tmp_path):
        report = GOOD_REPORT.replace("Hooks run shell commands", "Hooks are the only way")
        assert report_check(env, report, str(tmp_path / "missing.jsonl")) is None

    def test_without_jq_the_report_passes(self, env, tmp_path):
        bindir = tmp_path / "bin"
        bindir.mkdir()
        for tool in ("bash", "cat", "dirname", "id", "mkdir", "chmod", "find", "rm"):
            (bindir / tool).symlink_to(shutil.which(tool))
        r = subprocess.run([shutil.which("bash"), str(REPORT_CHECK)], input="{}", capture_output=True,
                           text=True, env=dict(env, PATH=str(bindir)), timeout=30)
        assert r.returncode == 0 and r.stdout == ""


AUDIT_REPORT = f"""Summary: 0 invalid, 0 deprecated, 1 security, 0 missing, 1 fine
Scope: /p is the root of its git repository. CLAUDE.md files in parent directories also load when Claude Code starts in it, and this audit did not read them: none found. [Memory]({MEMORY_URL})

## Findings
### Invalid
None found.
### Deprecated/superseded
None found.
### Security
- **`.claude/settings.json:permissions.allow[0]`**: a bare Bash rule.
  Why: [Hooks reference]({HOOKS_URL}), {EV2}
### Missing recommended
None found.
### Fine
- `.claude/settings.json:model` [Hooks reference]({HOOKS_URL})

## Not covered by the docs
None found.

## Sources
- [Hooks reference]({HOOKS_URL})
"""


class TestReportCheckPerAgent:
    def test_an_audit_report_needs_every_category_and_the_scope_line(self, env, tmp_path):
        tx = transcript(tmp_path, [], worker="run-config-auditor")
        assert report_check(env, AUDIT_REPORT, tx, agent="live-docs:config-auditor") is None
        broken = AUDIT_REPORT.replace("### Fine\n", "").replace("Scope: ", "Coverage: ")
        out = report_check(env, broken, tx, agent="live-docs:config-auditor", agent_id="a2")
        assert "`### Fine` is missing" in out["reason"] and "Scope: line is missing" in out["reason"]

    def test_a_scout_report_keeps_to_seven_features(self, env, tmp_path):
        items = "".join(f"{i}. **F{i}**: replaces step {i}. [Hooks reference]({HOOKS_URL}), {EV}\n" for i in range(1, 9))
        report = (f"Summary: x\n\n## Features that replace manual work\n{items}\n"
                  f"## Already using well\nNothing found.\n\n## Sources\n- [Hooks reference]({HOOKS_URL})\n")
        tx = transcript(tmp_path, [], worker="run-feature-scout")
        out = report_check(env, report, tx, agent="live-docs:feature-scout")
        assert "lists 8 features" in out["reason"]
        assert report_check(env, report.replace(f"8. **F8**: replaces step 8. [Hooks reference]({HOOKS_URL}), {EV}\n", ""),
                            tx, agent="live-docs:feature-scout", agent_id="a2") is None

    @pytest.mark.parametrize("stamp,valid", [
        ("2026-12-01T15:00:00Z", True),  # exact lower boundary
        ("2026-12-08T15:00:00Z", True),  # exact upper boundary
        ("2026-12-05", True),
        ("2026-11-30", False),
        ("2026-12-01", False),  # date alone cannot place it after 15:00
        ("2026-12-01T14:59:59Z", False),
        ("2026-12-08T15:00:01Z", False),
        ("2026-11-31", False),
        ("v1.2.0", False),
        ("unknown", False),
    ])
    def test_upgrade_items_need_a_dated_change_in_the_requested_window(self, env, tmp_path, stamp, valid):
        window = "Window UTC: 2026-12-01T15:00:00Z to 2026-12-08T15:00:00Z"
        tx = transcript(tmp_path, [], worker="run-migration-guide")
        report = (f"Summary: 1 item\n{window}\n\n## Checklist\n"
                  f"- [ ] `a.json:2` [{stamp}] renamed in v1.2.0. [Hooks reference]({HOOKS_URL}), {EV2}\n"
                  f"\n## Changes considered\n\n## Sources\n- [Hooks reference]({HOOKS_URL})\n")
        out = report_check(env, report, tx, agent="live-docs:migration-guide")
        if valid:
            assert out is None
        else:
            assert "window" in out["reason"]

    def test_upgrade_rejects_missing_locations_and_unverifiable_bounds(self, env, tmp_path):
        tx = transcript(tmp_path, [], worker="run-migration-guide")
        report = (f"Summary: 1 item\nWindow UTC: 2026-12-01T00:00:00Z to 2026-12-08T00:00:00Z\n"
                  f"## Checklist\n- [ ] `a.json:2` [2026-12-02] change. [Hooks reference]({HOOKS_URL}), {EV2}\n"
                  f"## Changes considered\n## Sources\n- [Hooks reference]({HOOKS_URL})\n")
        for i, broken in enumerate((report.replace("a.json:2", "a.json"), report.replace("Window UTC:", "Dates:"),
                                    report.replace("2026-12-01T", "2026-12-09T"))):
            out = report_check(env, broken, tx, agent="live-docs:migration-guide", agent_id=str(i))
            assert "window" in out["reason"]

    @pytest.mark.parametrize("blocks", [False, True])
    def test_upgrade_compares_the_task_window_in_both_transcript_formats(self, env, tmp_path, blocks):
        window = "Window UTC: 2026-12-03T00:00:00Z to 2026-12-08T00:00:00Z"
        task = f"Check the project\n{window}  \r\nCounts"
        content = [{"type": "text", "text": task}] if blocks else task
        tx = tmp_path / "task.jsonl"
        tx.write_text(json.dumps({"type": "user", "message": {"content": content}}) + "\n")
        report = (f"Summary: 1 item\n{window}\n## Checklist\n"
                  f"- [ ] `a.json:2` [2026-12-04] change. [Hooks reference]({HOOKS_URL}), {EV2}\n"
                  f"## Changes considered\n## Sources\n- [Hooks reference]({HOOKS_URL})\n")
        assert report_check(env, report, str(tx), agent="live-docs:migration-guide") is None
        widened = report.replace("2026-12-03T", "2026-12-01T")
        out = report_check(env, widened, str(tx), agent="live-docs:migration-guide", agent_id="wider")
        assert out and "window" in out["reason"]

    @pytest.mark.parametrize("prefix", ["- [ ] ", "- ", "1. [ ] ", "* ", "- [x] "])
    def test_upgrade_cannot_skip_date_checks_by_changing_list_format(self, env, tmp_path, prefix):
        tx = transcript(tmp_path, [], worker="run-migration-guide")
        window = "Window UTC: 2026-12-01T00:00:00Z to 2026-12-08T00:00:00Z"
        preamble = "" if prefix == "- [ ] " else f"Summary: 1 item\n{window}\n"
        report = (f"{preamble}## Checklist\n"
                  f"{prefix}`a.json:2` [2026-11-01] update. [Hooks reference]({HOOKS_URL}), {EV2}\n"
                  f"## Changes considered\n## Sources\n- [Hooks reference]({HOOKS_URL})\n")
        out = report_check(env, report, tx, agent="live-docs:migration-guide")
        assert out and "window" in out["reason"]

    def test_upgrade_empty_checklist_does_not_validate_considered_items(self, env, tmp_path):
        tx = transcript(tmp_path, [], worker="run-migration-guide")
        report = ("Summary: no confirmed change\n## Checklist\n- None.\n"
                  "## Changes considered\n- `oldKey`: mentioned before the window\n"
                  f"## Sources\n- [Hooks reference]({HOOKS_URL})\n")
        assert report_check(env, report, tx, agent="live-docs:migration-guide") is None

    def test_every_considered_identifier_was_searched_in_the_project(self, env, tmp_path):
        report = (f"Summary: 1 item\nWindow UTC: 2026-12-01T00:00:00Z to 2026-12-08T00:00:00Z\n\n## Checklist\n- [ ] `a.json:2` [2026-12-05] renamed. [Hooks reference]({HOOKS_URL}), {EV2}\n\n"
                  "## Changes considered\n- `oldKey`: renamed, 1 match\n- `--old-flag`: removed, no match\n\n"
                  f"## Sources\n- [Hooks reference]({HOOKS_URL})\n")
        searched_one = ["grep -rn -F --exclude-dir=.git -e 'oldKey' '/p'"]
        tx = transcript(tmp_path, searched_one, worker="run-migration-guide")
        out = report_check(env, report, tx, agent="live-docs:migration-guide")
        assert "--old-flag" in out["reason"] and "oldKey" not in out["reason"].split("identifiers")[1]
        both = ["grep -rn -F --exclude-dir=.git -e 'oldKey' -e '--old-flag' '/p'"]
        tx2 = transcript(tmp_path, both, worker="run-migration-guide", name="tx2.jsonl")
        assert report_check(env, report, tx2, agent="live-docs:migration-guide", agent_id="a2") is None


def answer_check(env, answer, kind="researcher", mark=True, active=False, flagged=""):
    if mark:
        state_dir(env).mkdir(parents=True, exist_ok=True)
        (state_dir(env) / "answer-due-s1").write_text("\n".join([kind, HOOKS_URL, MEMORY_URL]) + "\n")
        (state_dir(env) / "factcheck-s1").write_text(flagged)
    return run(ANSWER_CHECK, {"session_id": "s1", "last_assistant_message": answer,
                              "stop_hook_active": active}, env)


GOOD_ANSWER = f"""Interactive sessions answer prompts through Remote Control, while `claude -p` runs need a prompt tool (e.g. an MCP tool, see v2.1.3).

## Interactive sessions
- Remote Control relays the prompt [Hooks reference]({HOOKS_URL}).

## What the docs don't say
- How long a prompt waits.

## Sources
- [Hooks reference]({HOOKS_URL})

---
> **Want to go deeper?** Ask for a course. It is one HTML file.
"""


class TestAnswerCheck:
    @pytest.mark.parametrize(("skill", "kind", "body"), [
        ("claude-docs", "researcher", GOOD_ANSWER.partition("\n")[2]),
        ("claude-docs-audit", "auditor", AUDIT_REPORT.partition("\n")[2]),
        ("claude-docs-unlock", "scout",
         f"## Features that replace manual work\n1. **Hooks** [Hooks]({HOOKS_URL})\n"
         "   ```json\n   {}\n   ```\n## Already using well\nNone.\n"
         f"## Sources\n- [Hooks]({HOOKS_URL})\n"),
        ("claude-docs-upgrade", "migration",
         "Window UTC: 2026-12-20T00:00:00Z to 2026-12-27T00:00:00Z\n"
         "Snapshot UTC: 2026-12-27T00:00:00Z (at window end)\n"
         f"## Checklist\nNone.\n## Changes considered\nNone.\n## Sources\n- [Hooks]({HOOKS_URL})\n"),
    ], ids=["lookup", "audit", "unlock", "upgrade"])
    def test_skill_openings_satisfy_the_actual_stop_hook(self, env, skill, kind, body):
        instructions = (HOOKS.parent / "skills" / skill / "SKILL.md").read_text()
        opening, = re.findall(r"^Example opening: (.+)$", instructions, re.M)
        assert "40 words" in instructions
        assert answer_check(env, opening + "\n" + body, kind=kind) is None
        missing = answer_check(env, opening + "\n" + body.replace("## Sources", ""), kind=kind)
        assert missing is not None and "Sources" in missing["reason"]

    def test_opening_limit_is_inclusive(self, env):
        body = GOOD_ANSWER.partition("\n")[2]
        assert answer_check(env, "word " * 39 + "end.\n" + body) is None
        too_long = answer_check(env, "word " * 40 + "end.\n" + body)
        assert too_long is not None and "41 words" in too_long["reason"]

    def test_a_good_answer_passes_and_uses_up_the_mark(self, env):
        assert answer_check(env, GOOD_ANSWER) is None
        assert not (state_dir(env) / "answer-due-s1").exists()

    def test_without_a_mark_any_answer_passes(self, env):
        assert answer_check(env, "Two sentences. On one line.", mark=False) is None

    def test_a_mark_from_an_earlier_turn_is_ignored(self, env):
        state_dir(env).mkdir(parents=True)
        due = state_dir(env) / "answer-due-s1"
        due.write_text("researcher\n")
        old = due.stat().st_mtime - 25 * 60
        os.utime(due, (old, old))
        assert run(ANSWER_CHECK, {"session_id": "s1", "last_assistant_message": "One. Two."}, env) is None
        assert not due.exists()

    @pytest.mark.parametrize("first", [
        "Remote Control relays prompts. In `claude -p` runs use a prompt tool.",
        "Use Remote Control! Or a channel.",
        "Is it possible? Yes, through Remote Control.",
    ])
    def test_a_second_sentence_on_the_first_line_is_sent_back(self, env, first):
        out = answer_check(env, GOOD_ANSWER.replace(GOOD_ANSWER.splitlines()[0], first))
        assert out["decision"] == "block" and "more than one sentence" in out["reason"]

    def test_a_heading_first_and_a_missing_section_are_named(self, env):
        answer = "## Answer\n" + GOOD_ANSWER.replace("## What the docs don't say\n", "")
        reason = answer_check(env, answer)["reason"]
        assert "starts with a heading" in reason
        assert "`## What the docs don't say` is missing" in reason

    def test_a_long_first_line_and_a_long_body_are_named(self, env):
        first = "Remote Control relays prompts " + "and more " * 20 + "today."
        body = "\n".join(f"- word {'x ' * 20}" for _ in range(60))
        answer = GOOD_ANSWER.replace(GOOD_ANSWER.splitlines()[0], first).replace("## What the docs", body + "\n\n## What the docs")
        reason = answer_check(env, answer)["reason"]
        assert "Keep it to 40 or fewer" in reason and "Keep it to 1000" in reason

    def test_code_blocks_do_not_count_toward_the_word_limit(self, env):
        code = "```json\n" + "\n".join('"key": "value value value value"' for _ in range(400)) + "\n```\n"
        assert answer_check(env, GOOD_ANSWER.replace("## What the docs", code + "\n## What the docs")) is None

    def test_a_link_outside_the_manifest_is_named(self, env):
        reason = answer_check(env, GOOD_ANSWER.replace(f"]({HOOKS_URL})", "](https://code.claude.com/docs/en/made-up)"))["reason"]
        assert "https://code.claude.com/docs/en/made-up" in reason

    def test_the_answer_is_sent_back_only_once(self, env):
        assert answer_check(env, "One. Two.", active=True) is None

    def test_an_audit_answer_keeps_the_scope_line_second(self, env):
        answer = AUDIT_REPORT.replace("Summary: ", "The audit found ")
        assert answer_check(env, answer, kind="auditor") is None
        lines = answer.splitlines()
        moved = "\n".join([lines[0], "", "Some intro.", lines[1]] + lines[2:])
        assert "Scope: line" in answer_check(env, moved, kind="auditor")["reason"]

    def test_a_scout_answer_keeps_to_seven_features(self, env):
        items = "".join(f"{i}. **F{i}**: replaces step {i}. [Hooks reference]({HOOKS_URL})\n" for i in range(1, 9))
        answer = (f"Hooks save the most time.\n\n## Features that replace manual work\n{items}\n"
                  f"## Already using well\nNothing found.\n\n## Sources\n- [Hooks reference]({HOOKS_URL})\n")
        assert "lists 8 features" in answer_check(env, answer, kind="scout")["reason"]

    def test_an_upgrade_answer_needs_its_three_sections(self, env):
        answer = (
            "Nothing needs to change.\n"
            "Window UTC: 2026-12-20T00:00:00Z to 2026-12-27T00:00:00Z\n"
            "Snapshot UTC: 2026-12-27T00:00:00Z (at window end)\n\n"
            f"## Checklist\nNothing.\n\n## Sources\n- [Hooks reference]({HOOKS_URL})\n"
        )
        assert "`## Changes considered` is missing" in answer_check(env, answer, kind="migration")["reason"]

    def test_an_upgrade_answer_keeps_window_and_snapshot_after_opening(self, env):
        good = (
            "This 7-day review found 0 items.\n"
            "Window UTC: 2026-12-20T00:00:00Z to 2026-12-27T00:00:00Z\n"
            "Snapshot UTC: 2026-12-27T00:00:00Z (at window end)\n\n"
            f"## Checklist\nNone.\n\n## Changes considered\nNone.\n\n## Sources\n- [Hooks reference]({HOOKS_URL})\n"
        )
        assert answer_check(env, good, kind="migration") is None
        leaked = "Fact check is done; here is the result.\n\n" + good
        reason = answer_check(env, leaked, kind="migration")["reason"]
        assert "process note about the fact check" in reason
        assert "Window UTC: line" in reason
        assert "Snapshot UTC: line" in reason

    @pytest.mark.parametrize("preamble", [
        "Fact check is done; here is the answer.",
        "The fact-checker found two edits, applied below.",
    ])
    def test_a_fact_check_preamble_is_blocked_on_any_specialist_answer(self, env, preamble):
        answer = preamble + "\n\n" + GOOD_ANSWER
        reason = answer_check(env, answer, kind="researcher")["reason"]
        assert "process note about the fact check" in reason


class TestDocsFaithfulness:
    """Each claim must quote the docs line it rests on, and the quote must be on that line of the real cached page."""

    def test_a_quote_that_is_not_on_the_cited_line_is_sent_back(self, env, tmp_path):
        made_up = EV.replace("run a shell command on lifecycle events", "hooks can never block a tool call")
        out = report_check(env, GOOD_REPORT.replace(EV, made_up), transcript(tmp_path, FULL_RUN))
        assert "not at the cited line" in out["reason"] and "can never block" in out["reason"]

    def test_a_quote_cited_far_from_its_line_is_sent_back(self, env, tmp_path):
        page = tmp_path / "cache" / "claude-code__hooks.md"
        page.write_text(HOOKS_PAGE + "\n" * 20 + "filler\n")
        moved = EV.replace("hooks.md:3`", "hooks.md:20`")
        assert "not at the cited line" in report_check(env, GOOD_REPORT.replace(EV, moved), transcript(tmp_path, FULL_RUN))["reason"]

    def test_link_markup_and_emphasis_in_the_page_do_not_matter(self, env, tmp_path):
        # Line 3 reads "* [Command hooks](#command-hooks): run a **shell command** ..."
        assert report_check(env, GOOD_REPORT, transcript(tmp_path, FULL_RUN)) is None

    def test_a_finding_without_a_quoted_line_is_sent_back(self, env, tmp_path):
        bare = GOOD_REPORT.replace(f", {EV}", "")
        out = report_check(env, bare, transcript(tmp_path, FULL_RUN))
        assert "No quoted docs line backs this finding: - A hook runs a command" in out["reason"]

    def test_a_page_missing_from_the_cache_is_not_judged(self, env, tmp_path):
        other = EV.replace("claude-code__hooks.md", "claude-code__absent.md")
        assert report_check(env, GOOD_REPORT.replace(EV, other), transcript(tmp_path, FULL_RUN)) is None

    def test_an_answer_may_cite_only_pages_the_report_cites(self, env):
        state_dir(env).mkdir(parents=True)
        (state_dir(env) / "answer-due-s1").write_text("researcher\n" + MEMORY_URL + "\n")
        out = run(ANSWER_CHECK, {"session_id": "s1", "last_assistant_message": GOOD_ANSWER}, env)
        assert "not in the report" in out["reason"] and HOOKS_URL in out["reason"]

    def test_a_long_research_report_is_sent_back(self, env, tmp_path):
        padded = GOOD_REPORT.replace("## Gaps", "".join(f"- point {i} " + "word " * 30 + f"{EV}\n" for i in range(40)) + "\n## Gaps")
        assert "Keep it under 900" in report_check(env, padded, transcript(tmp_path, FULL_RUN))["reason"]


REAL_TRANSCRIPT = Path(__file__).parent.parent / "fixtures" / "agent-transcript-2.1.337.jsonl"


def test_the_transcript_rules_read_a_real_claude_code_transcript(env, tmp_path):
    """Four lines of a docs-researcher transcript Claude Code 2.1.337 wrote, kept
    to the fields report-check reads. The docs give the transcript's path, not its
    format, so this pins the format the transcript rules were built on; the live
    harness repeats the check on every run's real transcript."""
    closed = GOOD_REPORT.replace("Hooks run shell commands", "Hooks are the only way to run commands")
    # The recorded run ran a section search and a whole-cache grep: both rules see them.
    assert report_check(env, closed, str(REAL_TRANSCRIPT)) is None
    # The recorded agent ran both in one Bash call. Without that line both rules
    # must notice, which shows they read the commands rather than letting an
    # unreadable file through.
    lines = [l for l in REAL_TRANSCRIPT.read_text().splitlines() if "section-search.sh" not in l]
    assert len(lines) == 3 and not any("grep -l" in l for l in lines)
    trimmed = tmp_path / "trimmed.jsonl"
    trimmed.write_text("\n".join(lines) + "\n")
    out = report_check(env, closed, str(trimmed), agent_id="a2")
    assert "no section search" in out["reason"]
    assert "Hooks are the only way" in out["reason"]


class TestFactCheck:
    def test_checker_handoff_keeps_verified_opening_out_of_flagged_claims(self, env, tmp_path):
        template = (HOOKS.parent / "agents/fact-checker.md").read_text()
        reminder, = re.findall(r"^Delivery: (.+)$", template, re.M)
        assert "one sentence" in reminder and "40 words" in reminder
        assert reminder.startswith("<")
        opening = "This audit found one broad permission."
        report = (f'Verdict: 1 claim checked, 1 to change\n\n## Changes\n'
                  f'- "All commands are approved" → remove. {EV2}\n\n'
                  f'## Checked\n- 0 claims match.\n\nDelivery: {opening}\n')
        tx = transcript(tmp_path, [], worker="run-fact-checker")
        assert report_check(env, report, tx, agent="live-docs:fact-checker") is None
        assert (state_dir(env) / "factcheck-s1").read_text() == "All commands are approved\n"

    def test_report_check_records_the_flagged_claims_and_no_answer_mark(self, env, tmp_path):
        report = (f'Verdict: 3 claims checked, 1 to change\n\n## Changes\n'
                  f'- "Hooks can block every tool" → "A PreToolUse hook can block a tool call". {EV2}\n\n'
                  '## Checked\n- 2 claims match their lines.\n')
        tx = transcript(tmp_path, [], worker="run-fact-checker")
        assert report_check(env, report, tx, agent="live-docs:fact-checker") is None
        assert (state_dir(env) / "factcheck-s1").read_text() == "Hooks can block every tool\n"
        assert not (state_dir(env) / "answer-due-s1").exists()

    def test_a_change_without_a_quoted_line_is_sent_back(self, env, tmp_path):
        report = 'Verdict: x\n\n## Changes\n- "Hooks can block every tool" → remove.\n\n## Checked\n- 0\n'
        out = report_check(env, report, transcript(tmp_path, [], worker="run-fact-checker"), agent="live-docs:fact-checker")
        assert "No quoted docs line backs this change" in out["reason"]

    def test_an_answer_with_no_fact_check_is_sent_back(self, env):
        state_dir(env).mkdir(parents=True)
        (state_dir(env) / "answer-due-s1").write_text(f"researcher\n{HOOKS_URL}\n")
        out = run(ANSWER_CHECK, {"session_id": "s1", "last_assistant_message": GOOD_ANSWER}, env)
        assert "No fact check ran" in out["reason"]

    def test_a_flagged_claim_left_in_the_answer_is_sent_back(self, env):
        claim = "Remote Control relays the prompt"
        out = answer_check(env, GOOD_ANSWER, flagged=claim + "\n")
        assert "still in the answer" in out["reason"] and claim in out["reason"]

    def test_an_answer_with_the_flagged_claims_fixed_passes(self, env):
        assert answer_check(env, GOOD_ANSWER, flagged="A claim the draft had and the answer dropped\n") is None


class TestTargetedRound:
    def test_report_words_count_commands_in_backticks(self, env, tmp_path):
        # 30 searches of 30 backticked words each: about 900 words the old count folded into 30.
        searches = "".join("- `" + " ".join(f"w{j}" for j in range(30)) + "`: 1 file\n" for _ in range(35))
        report = GOOD_REPORT.replace("## Searches\n", "## Searches\n" + searches)
        assert "commands in backticks included" in report_check(env, report, transcript(tmp_path, FULL_RUN))["reason"]

    def test_an_unlock_item_needs_a_code_block_and_a_citation(self, env):
        good = f"1. **Hooks**: replaces checking by hand. [Hooks reference]({HOOKS_URL})\n   ```json\n   {{\"hooks\": {{}}}}\n   ```\n"
        bare = "2. **Routines**: replaces the cron job. Set one up in the app.\n"
        answer = (f"Hooks save the most time.\n\n## Features that replace manual work\n{good}{bare}\n"
                  f"## Already using well\nNothing found.\n\n## Sources\n- [Hooks reference]({HOOKS_URL})\n")
        reason = answer_check(env, answer, kind="scout")["reason"]
        assert "needs its setup in a fenced code block" in reason and "2. **Routines**" in reason
        assert "1. **Hooks**" not in reason
