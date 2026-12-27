"""Run the migration guide's compact manifest query on synthetic metadata."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[2] / "plugin"
GUIDE = PLUGIN / "agents/migration-guide.md"
CALLER = PLUGIN / "skills/claude-docs-upgrade/SKILL.md"


@pytest.mark.skipif(not shutil.which("jq"), reason="requires jq")
def test_diff_query_finds_changes_across_categories_and_handles_missing_titles():
    def page(filename, title, category="guide"):
        return {"filename": filename, "title": title, "category": category}

    diff = {
        "added": [page("a.md", "Versioning the API"), page("b.md", "Migration guide"),
                  page("c.md", "Unrelated"), page("d.md", "Overview", "release_notes")],
        "changed": [page("e.md", "Model deprecations"), page("f.md", "API versions"),
                    page("cli__changelog.md", None), page("g.md", "Upgrading the SDK")],
        "removed": [page("h.md", "Release notes"), page("i.md", None)],
    }
    query, = re.findall(r"`jq -r '([^`]+)' '<diff-file>'`", GUIDE.read_text())
    rows = subprocess.run(["jq", "-r", query], input=json.dumps(diff), text=True, timeout=10,
                          capture_output=True, check=True).stdout.splitlines()
    assert [row.split("\t")[:2] for row in rows] == [
        ["added", "a.md"], ["added", "b.md"], ["added", "d.md"],
        ["changed", "e.md"], ["changed", "f.md"], ["changed", "cli__changelog.md"],
        ["changed", "g.md"], ["removed", "h.md"], ["removed", "i.md"],
    ]


def test_upgrade_draft_keeps_evidence_without_duplicating_its_body():
    caller = " ".join(CALLER.read_text().split())
    assert "one copy of the draft" in caller
    assert "verbatim" in caller and "quoted lines" in caller
    assert "live-docs:run-fact-checker" in caller
    assert "one row per rename" in caller
    assert "old field → new field" in GUIDE.read_text()
