"""Guard the evidence requirements while shortening a delegated lookup."""

from pathlib import Path


PLUGIN = Path(__file__).resolve().parents[2] / "plugin"
RESEARCHER = " ".join((PLUGIN / "agents/docs-researcher.md").read_text().split())
LOOKUP = " ".join((PLUGIN / "skills/claude-docs/SKILL.md").read_text().split())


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
