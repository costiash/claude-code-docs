"""Offline upgrade rubric. A reviewer assigns scope to prose, including paraphrases.

The checks below compare those annotations to synthetic project and source evidence.
They do not infer meaning from keywords or run the suggested changes.
"""

from pathlib import Path

import pytest


PLUGIN = Path(__file__).resolve().parents[2] / "plugin"

# Input and result use the same field name. Only the DELETE result was renamed.
PROJECT = {
    "get.py:3": ("GET", "request", "beta-header"),
    "get.py:5": ("GET", "response", "id"),
    "delete.py:2": ("DELETE", "request", "id"),
    "delete.py:4": ("DELETE", "response", "id"),
    "dynamic.py:2": (None, "response", "id"),
}
CHANGES = {
    ("GET", "request", "beta-header"): "optional removal",
    ("DELETE", "response", "id"): "rename",
}


def check_edits(edits):
    for location, action in edits.items():
        scope = PROJECT[location]
        assert scope[0] is not None, "unresolved operation"
        assert CHANGES.get(scope) == action, "unsupported operation or direction"
    assert edits.get("get.py:3") == "optional removal", "lost independent header edit"


def test_only_the_applicable_response_changes_and_the_header_stays_optional():
    supported = {"get.py:3": "optional removal", "delete.py:4": "rename"}
    check_edits(supported)
    for wrong_location in ("get.py:5", "delete.py:2"):
        with pytest.raises(AssertionError, match="unsupported operation or direction"):
            check_edits({**supported, wrong_location: "rename"})
    with pytest.raises(AssertionError, match="unresolved operation"):
        check_edits({**supported, "dynamic.py:2": "rename"})
    with pytest.raises(AssertionError, match="lost independent header edit"):
        check_edits({"delete.py:4": "rename"})


@pytest.mark.parametrize("claimed_operations, supported", [
    pytest.param({"DELETE"}, True, id="Only DELETE responses rename id"),
    pytest.param({"GET", "DELETE"}, False, id="Every response renames id"),
    pytest.param({"GET", "DELETE"}, False, id="Read results use the new key too"),
])
def test_review_claims_even_in_changes_considered(claimed_operations, supported):
    documented = {method for (method, side, field), action in CHANGES.items()
                  if (side, field, action) == ("response", "id", "rename")}
    assert (claimed_operations <= documented) is supported


def test_upgrade_handoff_keeps_scope_and_evidence_for_both_sections():
    guide = " ".join((PLUGIN / "agents/migration-guide.md").read_text().split())
    skill = " ".join((PLUGIN / "skills/claude-docs-upgrade/SKILL.md").read_text().split())
    checker = " ".join((PLUGIN / "agents/fact-checker.md").read_text().split())
    assert "searched terms in Changes considered" in guide
    assert "resolve every cited URL" in guide and "paths_manifest.json" in guide
    assert "window and snapshot lines, the checklist and Changes considered" in skill
    assert "Separate fields with different conditions" in skill
    assert "no nested bullets" in guide
    assert "check both the checklist and Changes considered, including paraphrases" in checker
    for prompt in (guide, checker):
        assert "operation, the request or response, the field" in prompt or "operation, request or response, field" in prompt
