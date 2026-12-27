"""Prompt contracts for shorter specialist turns. Live timing is measured separately."""

from pathlib import Path

import pytest


PLUGIN = Path(__file__).resolve().parents[2] / "plugin"


def words(path):
    return " ".join((PLUGIN / path).read_text().split())


@pytest.mark.parametrize("task,artifact", [("audit", "diff"), ("unlock", "command")])
def test_compact_handoff_still_checks_every_claim_and_artifact(task, artifact):
    caller = words(f"skills/claude-docs-{task}/SKILL.md")
    handoff = caller.split("`live-docs:run-fact-checker`", 1)[1]
    assert f"the exact {artifact}" in handoff
    assert "every claim" in handoff and "verbatim" in handoff
    assert "once" in handoff


def test_audit_batches_only_independent_reads_and_keeps_scope():
    caller = words("skills/claude-docs-audit/SKILL.md")
    agent = words("agents/config-auditor.md")
    assert "after Step 1" in caller and "separate" in caller
    assert "still read every path" in agent
    assert "Never open them" in agent
    assert "one sentence" in agent and "40 words" in agent


def test_scout_keeps_errors_visible_even_in_a_single_command():
    agent = words("agents/feature-scout.md")
    assert "standard input" in agent and "file read" in agent
    assert "nonzero status" in agent and "length != 1" in agent
    assert "Never print raw input or output" in agent
    assert "length == 1" in agent
    assert "embedded Markdown links" in agent
