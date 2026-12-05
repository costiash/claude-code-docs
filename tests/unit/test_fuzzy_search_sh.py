"""Contract tests for plugin/skills/claude-docs/scripts/fuzzy-search.sh (offline).

The fixture manifest is invented: filenames and titles are placeholder words
written for this test, never documentation text.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SEARCH = (
    Path(__file__).parent.parent.parent
    / "plugin" / "skills" / "claude-docs" / "scripts" / "fuzzy-search.sh"
)

pytestmark = pytest.mark.skipif(
    not shutil.which("jq") or not shutil.which("bash"), reason="requires jq + bash"
)


def _path():
    # The system directories come first, so bash and sort are the system ones
    # (bash 3.2 and BSD sort on macOS); jq's own directory is appended for a
    # jq that lives elsewhere, such as Homebrew's.
    return os.pathsep.join(["/usr/bin", "/bin", os.path.dirname(shutil.which("jq") or "/usr/bin/jq")])


@pytest.fixture()
def env(tmp_path):
    """A big manifest: every page matches the query, and the scored list the
    sort emits is far larger than a pipe buffer, so `head -10` closes the pipe
    long before sort has finished writing."""
    pages = [
        {
            "id": f"claude-code/widget-fixture-page-{i:04d}",
            "filename": f"claude-code__widget-fixture-page-{i:04d}.md",
            "title": f"Widget fixture page {i:04d}",
            "category": "claude_code",
        }
        for i in range(3000)
    ]
    pages.append({"id": "claude-code/lonely-sprocket", "filename": "claude-code__lonely-sprocket.md",
                  "title": "Lonely sprocket", "category": "claude_code"})
    manifest = tmp_path / "paths_manifest.json"
    manifest.write_text(json.dumps({"schema_version": 2, "pages": pages}))
    return {"PATH": _path(), "CLAUDE_DOCS_MANIFEST": str(manifest)}


def run_search(env, *args):
    return subprocess.run(
        ["bash", str(SEARCH), *args], env=env, capture_output=True, text=True, timeout=60
    )


class TestQuietPipeline:
    def test_broad_query_emits_no_stderr(self, env):
        r = run_search(env, "widget")
        assert r.returncode == 0
        assert r.stderr == "", r.stderr
        lines = r.stdout.splitlines()
        assert len(lines) == 10
        assert all(line.startswith("claude-code__widget-fixture-page-") for line in lines)

    def test_narrow_query_still_finds_the_page(self, env):
        r = run_search(env, "sprocket")
        assert r.returncode == 0 and r.stderr == ""
        assert r.stdout.splitlines() == ["claude-code__lonely-sprocket.md"]

    def test_malformed_manifest_still_fails_loudly(self, env, tmp_path):
        bad = tmp_path / "bad.json"
        bad.write_text("{}")
        r = run_search({**env, "CLAUDE_DOCS_MANIFEST": str(bad)}, "widget")
        assert r.returncode == 1
        assert "malformed" in r.stderr
