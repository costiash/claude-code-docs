"""Exercise the shipped checks with generated valid answers and one mutation at a time."""

import json
import shutil
from pathlib import Path

import pytest

import test_hook_checks as hooks
from test_hook_checks import (
    AUDIT_REPORT, EV2, GOOD_ANSWER, GOOD_REPORT, answer_check, report_check,
    state_dir, transcript,
)

hook_env = hooks.env
pytestmark = pytest.mark.skipif(not shutil.which("jq"), reason="requires jq")
CHECKER = "live-docs:fact-checker"
AUDITOR = "live-docs:config-auditor"


def verdict(claims, passed=1):
    changes = "\n".join(f'- "{c}" → remove. {EV2}' for c in claims) or "None."
    return (f"Verdict: {len(claims) + passed} claims checked, {len(claims)} to change\n"
            f"## Changes\n{changes}\n## Checked\n- {passed} claims match their lines.\n")


def test_checked_total_and_changes_must_describe_the_same_set(hook_env, tmp_path):
    tx = transcript(tmp_path, [], worker="run-fact-checker")
    path = state_dir(hook_env) / "factcheck-s1"
    for n in range(4):
        claims = [f"Unverified extra {i}" for i in range(n)]
        valid = verdict(claims)
        assert report_check(hook_env, valid, tx, CHECKER, f"v{n}") is None
        assert path.read_text().splitlines() == claims
        for i, bad in enumerate((
            valid.replace(f"{n} to change", f"{n + 1} to change"),
            valid.replace("- 1 claims match", "- 0 claims match"),
            valid.replace(f"{n + 1} claims checked", "0 claims checked"),
        )):
            agent = f"bad{n}-{i}"
            result = report_check(hook_env, bad, tx, CHECKER, agent)
            assert result and "Verdict" in result["reason"]
            assert not path.exists()
            # A second malformed attempt consumes no further retry and
            # cannot stand in for a clean check, even after a valid one.
            assert report_check(hook_env, bad, tx, CHECKER, agent, active=True) is None
            assert not path.exists()


def test_flagged_text_survives_nested_quotes_and_presentation_changes(hook_env, tmp_path):
    tx = transcript(tmp_path, [], worker="run-fact-checker")
    claim = 'The "fast" mode never saves a session'
    for n, rendered in enumerate((
        claim, claim.replace("mode", "**mode**"), claim.replace("never", "`never`"),
        claim.replace("mode", "*mode*"), claim.replace("never", "_never_"),
        claim.replace(" saves", "\n    saves"), claim.replace("mode", "[mode](#mode)"),
    )):
        assert report_check(hook_env, verdict([claim]), tx, CHECKER, f"q{n}") is None
        assert (state_dir(hook_env) / "factcheck-s1").read_text().splitlines() == [claim]
        for word, survives in [("never", True), ("sometimes", False)]:
            text = GOOD_ANSWER.replace("## Interactive", rendered.replace("never", word) + ".\n## Interactive")
            result = answer_check(hook_env, text, flagged=claim + "\n")
            assert bool(result) is survives
            if result:
                assert claim in result["reason"]


def test_ambiguous_verdict_cannot_be_recorded_as_success(hook_env, tmp_path):
    tx = transcript(tmp_path, [], worker="run-fact-checker")
    change = f'- "Hidden error" → remove. {EV2}'
    for n, report in enumerate((
        verdict([" "]), verdict(["\t "]),
        verdict([]).replace("None.", f"None.\n## Other\n{change}"),
        verdict([]).replace("None.", f"None.\n## Changes\n{change}"),
        verdict([]).replace("None.", "None.\n## Changes"),
        verdict([]).replace("## Checked", "## Checked\n## Checked"),
    )):
        result = report_check(hook_env, report, tx, CHECKER, f"bad{n}")
        assert result and "Verdict" in result["reason"]
        assert not (state_dir(hook_env) / "factcheck-s1").exists()


def test_draft_evidence_allows_only_removing_actual_input(hook_env, tmp_path):
    tx = transcript(tmp_path, [], worker="run-fact-checker")
    report = verdict(["Research this"]).replace(EV2, "[draft only]")
    for n, bad in enumerate((
        report.replace("Research this", "Not in the input"),
        report.replace("remove.", "add a guarantee."),
        report.replace("[draft only]", "[draft only] Add another claim."),
    )):
        result = report_check(hook_env, bad, tx, CHECKER, f"bad{n}")
        assert result and "No quoted docs line" in result["reason"]
    assert report_check(hook_env, report, tx, CHECKER, "good") is None
    assert (state_dir(hook_env) / "factcheck-s1").read_text() == "Research this\n"


def test_audit_totals_ignore_code_nested_details_and_unrelated_lists(hook_env, tmp_path):
    tx = transcript(tmp_path, [], worker="run-config-auditor")
    for n in range(4):
        findings = "".join(f"- **Rule {i}** [Source](#source), {EV2}\n  - detail\n" for i in range(n))
        decoy = "```diff\n- old line\n### Security\n- more text\n```\n"
        report = AUDIT_REPORT.replace("1 fine", f"{n} Fine").replace(
            AUDIT_REPORT.split("### Fine\n")[1].split("\n\n")[0], findings + decoy)
        for j, category in enumerate(("Fine", "Security", "Invalid", "Missing recommended", "Deprecated/superseded")):
            if not j:
                assert report_check(hook_env, report, tx, AUDITOR, f"ok{n}") is None
                assert answer_check(hook_env, report, kind="auditor") is None
            wrong = f"Summary: Focused audit found {n + 4} {category}.\n" + report.partition("\n")[2]
            if n % 2:
                result = report_check(hook_env, wrong, tx, AUDITOR, f"wrong{n}-{j}")
            else:
                result = answer_check(hook_env, wrong, kind="auditor")
            assert result and category in result["reason"]


def test_audit_diff_must_not_add_a_rule_already_kept_as_context(hook_env, tmp_path):
    tx = transcript(tmp_path, [], worker="run-config-auditor")
    for i, rule in enumerate(("Bash(tool info)", "Read(src/**)", "Custom")):
        for j, prefix in enumerate(("  ", "\t")):
            lines = [f'       "{rule}",', '-      "other"', f'+      "{rule}"']
            hunk = "\n".join(prefix + line for line in ["```diff", *lines, "```"])
            bad = AUDIT_REPORT.replace("### Missing recommended", f"{hunk}\n### Missing recommended")
            good = bad.replace(lines[0], "-" + lines[0][1:])
            assert report_check(hook_env, good, tx, AUDITOR, f"valid{i}{j}") is None
            assert answer_check(hook_env, good, kind="auditor") is None
            for result in (report_check(hook_env, bad, tx, AUDITOR, f"duplicate{i}{j}"),
                           answer_check(hook_env, bad, kind="auditor")):
                assert result and "duplicate" in result["reason"]
                assert "Fine total" not in result["reason"]


def test_permission_scope_keeps_layout_even_with_parent_discovery(hook_env, tmp_path):
    tx = transcript(tmp_path, [], worker="run-config-auditor")
    for i, layout in enumerate((
        "the root of its git repository", "a subdirectory of the git repository at /x",
        "a linked worktree", "not in a git repository", "a folder whose git layout was not checked",
    )):
        report = AUDIT_REPORT.replace("the root of its git repository", layout)
        assert report_check(hook_env, report, tx, AUDITOR, f"layout{i}") is None
        assert answer_check(hook_env, report, kind="auditor") is None
        missing = report.replace(layout, "the project")
        for result in (report_check(hook_env, missing, tx, AUDITOR, f"lost{i}"),
                       answer_check(hook_env, missing, kind="auditor")):
            assert result and "layout" in result["reason"]


def test_new_report_invalidates_previous_check_even_when_the_session_is_reused(hook_env, tmp_path):
    tx = transcript(tmp_path, [])
    for n in range(2):
        assert report_check(hook_env, verdict([]), tx, CHECKER, f"old{n}") is None
        assert report_check(hook_env, GOOD_REPORT, tx, agent_id=f"new{n}") is None
        result = answer_check(hook_env, GOOD_ANSWER, mark=False)
        assert result and "No fact check ran" in result["reason"]
        assert answer_check(hook_env, GOOD_ANSWER, mark=False) is None


def test_host_restrictions_need_storage_scope_in_sdk_session_answers(hook_env):
    """A local lookup condition cannot become a requirement for all stores."""
    url = "https://code.claude.com/docs/en/agent-sdk/sessions"
    path = Path(hook_env["CLAUDE_DOCS_CLONE"]) / "paths_manifest.json"
    manifest = json.loads(path.read_text())
    manifest["pages"].append({"url": url, "filename": "sdk.md", "title": "SDK sessions"})
    path.write_text(json.dumps(manifest))
    state = state_dir(hook_env)
    state.mkdir()

    def check(statement, sdk=True):
        link = url if sdk else hooks.HOOKS_URL
        (state / "answer-due-s1").write_text(f"researcher\n{link}\n")
        (state / "factcheck-s1").write_text("")
        text = GOOD_ANSWER.replace(hooks.HOOKS_URL, link).replace(
            "## Interactive sessions", f"## Resume\n{statement}")
        return answer_check(hook_env, text, mark=False)

    for machine in ("current machine", "same host", "**original computer**"):
        absolute = f"The session file must exist on the {machine}."
        blocked = check(absolute)
        assert blocked and "storage" in blocked["reason"]
        # Unrelated negative clauses used to suppress the whole table row.
        for before, after in (
            ("It does not have to be recent. ", ""),
            ("Not necessarily the latest, but ", ""),
            ("", " No ID lookup is needed."),
            ("", " The other option does not affect history."),
        ):
            blocked = check(f"| Resume | {before}{absolute}{after} |")
            assert blocked and "storage" in blocked["reason"]
        for location in ("this machine", "that same host"):
            blocked = check(f"Resume by ID. The session file must exist on {location}.")
            assert blocked and "storage" in blocked["reason"]
        assert check("With default local storage, " + absolute) is None
        assert check("Resuming from local session files: " + absolute) is None
        assert check("Using local transcript files, " + absolute) is None
        assert check(absolute, sdk=False) is None
        for other in (
            f"Session resumption does not require the {machine}.",
            f"With a shared store, sessions do not need to run on the {machine}.",
            f"Sessions don't require the {machine}.",
            f"Sessions don’t require the {machine}.",
            f"No session file must exist on the {machine}.",
            f"The session does not have to run on the {machine}.",
            f"Sessions do not necessarily need to run on the {machine}.",
            f"Resuming a session does not always require the {machine}.",
            f"The session file need not be on the {machine}.",
            f"Without a SessionStore adapter, sessions need to run on the {machine}.",
            f"With file-backed storage, sessions need to run on the {machine}.",
            f"Only one session is active. The other project is on the {machine}.",
        ):
            assert check(other) is None
    assert check("The session ID determines which conversation receives new turns.") is None
    assert check("Moving a session to another host is possible.") is None
    assert check("```text\nSession file must be on the same host.\n```") is None
