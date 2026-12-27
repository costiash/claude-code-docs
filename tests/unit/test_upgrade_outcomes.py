"""Offline upgrade rubric. A reviewer assigns scope to prose, including paraphrases.

The checks below compare those annotations to synthetic project and source evidence.
They do not infer meaning from keywords or run the suggested changes.
"""

import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta
from itertools import product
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
    # Exhaust all combinations of omitted, renamed and removed project lines.
    # A valid header edit must survive even when a rename is left unresolved.
    supported = [{"get.py:3": "optional removal"},
                 {"get.py:3": "optional removal", "delete.py:4": "rename"}]
    for actions in product((None, "optional removal", "mandatory removal", "rename"),
                           repeat=len(PROJECT)):
        edits = {key: action for key, action in zip(PROJECT, actions) if action}
        if edits in supported:
            check_edits(edits)
        else:
            with pytest.raises(AssertionError):
                check_edits(edits)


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
    assert "one operation does not prove exclusivity" in skill
    assert "consumers that use the changed fields" in skill
    assert "no nested bullets" in guide
    assert "check both the checklist and Changes considered, including paraphrases" in checker
    for prompt in (guide, checker):
        assert "operation, the request or response, the field" in prompt or "operation, request or response, field" in prompt


@pytest.mark.skipif(not shutil.which("jq"), reason="requires jq")
@pytest.mark.parametrize("end", ["2024-03-01T00:00:00Z", "2027-01-01T00:00:00Z"])
def test_snapshot_coverage_tracks_both_window_edges_and_rejects_impossible_dates(end):
    """Exercise the actual Step 3 command with fixed UTC inputs, offline."""
    skill = (PLUGIN / "skills/claude-docs-upgrade/SKILL.md").read_text()
    query, = re.findall(r"--slurpfile m \S+ '(.*?)' \"\$f\"", skill, re.S)
    stamp = "%Y-%m-%dT%H:%M:%SZ"
    start = datetime.strptime(end, stamp) - timedelta(days=7)
    bounds = f"{start.strftime(stamp)} to {end}"
    diff = json.dumps({"added": [], "changed": [{}], "removed": []})

    def snapshot(generated):
        manifest = json.dumps([{"generated_at": generated, "pages": [{}]}])
        result = subprocess.run(["jq", "-ern", "--arg", "bounds", bounds,
                                 "--argjson", "m", manifest, query],
                                input=diff, text=True, capture_output=True, check=True, timeout=10)
        return result.stdout.splitlines()[-1]

    duration = 7 * 86400
    for offset, expected in [(-1, "before window start"), (0, "before window end"),
                             (1, "before window end"), (duration - 1, "before window end"),
                             (duration, "at window end"), (duration + 1, "after window end")]:
        when = (start + timedelta(seconds=offset)).strftime(stamp)
        assert snapshot(when) == f"Snapshot UTC: {when} ({expected})"
    for invalid in (None, "", "2025-02-29T01:00:00Z", "2025-12-01"):
        assert snapshot(invalid) == "Snapshot UTC: unavailable"
