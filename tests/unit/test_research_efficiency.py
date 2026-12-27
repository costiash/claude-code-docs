"""Guard the evidence requirements while shortening a delegated lookup."""

import shutil
from pathlib import Path

import pytest

import test_hook_checks as hooks


PLUGIN = Path(__file__).resolve().parents[2] / "plugin"
RESEARCHER = " ".join((PLUGIN / "agents/docs-researcher.md").read_text().split())
LOOKUP = " ".join((PLUGIN / "skills/claude-docs/SKILL.md").read_text().split())
TASK = " ".join((PLUGIN / "skills/run-docs-researcher/SKILL.md").read_text().split())
research_env = hooks.env


def test_direct_delegation_keeps_discovery_in_the_researcher():
    assert LOOKUP.index("delegate before searching") < LOOKUP.index("content-search.sh")
    assert "Single-page lookups stay inline" in LOOKUP
    assert "user's question verbatim" in LOOKUP
    assert "2 to 4 content searches" in RESEARCHER
    assert "Pick 3 to 15 pages" in RESEARCHER
    assert "section-search.sh" in RESEARCHER
    assert "whole-cache search" in RESEARCHER


def test_compact_handoff_still_checks_claims_and_conditions():
    assert "Back every finding" in RESEARCHER
    assert "List every page you read" in RESEARCHER
    handoff = LOOKUP.split("`live-docs:run-fact-checker`", 1)[1].split("## Reading a doc", 1)[0]
    assert "complete draft" in handoff
    assert "verbatim quotes" in handoff
    assert "conditions" in handoff
    assert "Apply every change" in handoff


def test_named_comparison_and_open_discovery_have_distinct_stopping_rules():
    assert "one finding per requested choice" in TASK
    assert "open-ended" in TASK and "all applicable" in TASK
    assert "requested dimensions" in RESEARCHER and "requested dimensions" in LOOKUP
    assert "one row per requested choice" in LOOKUP
    assert "Never turn an unasked combination into a gap" in RESEARCHER
    assert "promise" in RESEARCHER and "resolved value" in RESEARCHER
    assert "For Agent SDK sessions, read" not in TASK
    assert "product and all named choices" in TASK
    assert "section-search.sh" in TASK and "before drafting" in TASK
    assert "one short quote per language" in TASK
    assert "Do not count the options" in TASK and "Do not count the options" in LOOKUP
    for instructions in (LOOKUP, TASK):
        assert "Requested columns:" in instructions
        assert "unless explicitly requested and supported" in instructions


@pytest.mark.skipif(not shutil.which("jq"), reason="requires jq")
def test_focused_rows_still_need_evidence_and_open_questions_still_need_searches(
    research_env, tmp_path
):
    """A bounded comparison can finish after section search only if fully supported."""
    tx = hooks.transcript(tmp_path, hooks.FULL_RUN[:1])
    rows = [
        f"- Trigger | lifecycle event. [Hooks]({hooks.HOOKS_URL}), {hooks.EV}",
        f"- Exit code 2 | block. [Hooks]({hooks.HOOKS_URL}), {hooks.EV2}",
    ]
    report = ("Answer: Events trigger hooks and exit status controls blocking.\n\n"
              f"## Findings\n{rows[0]}\n{rows[1]}\n\n## Gaps\nNone\n\n"
              f"## Searches\n- `{hooks.FULL_RUN[0]}`\n\n## Sources\n- [Hooks]({hooks.HOOKS_URL})\n")
    assert hooks.report_check(research_env, report, tx) is None
    missing = hooks.transcript(tmp_path, ["grep -n -e 'events' 'hooks.md'"], name="no-section.jsonl")
    problem = hooks.report_check(research_env, report, missing, agent_id="missing-section")
    assert problem and "no section search" in problem["reason"]
    for count in ("three options", "2 ways", "the only method"):
        counted = report.replace("Events trigger hooks", f"The SDK has {count}")
        problem = hooks.report_check(research_env, counted, tx, agent_id=f"count-{count}")
        assert problem and "whole-cache search" in problem["reason"]
    for i, quote in enumerate((hooks.EV, hooks.EV2)):
        problem = hooks.report_check(research_env, report.replace(quote, ""), tx,
                                     agent_id=f"missing-{i}")
        assert problem and "No quoted docs line" in problem["reason"]
    for i, claim in enumerate(("- Unresolved execution order", "- No other options")):
        problem = hooks.report_check(research_env, report.replace("None", claim), tx,
                                     agent_id=f"gap-{i}")
        assert problem and "whole-cache search" in problem["reason"]
