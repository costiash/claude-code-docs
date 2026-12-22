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


class TestQueryText:
    """The query used to go through a bare `xargs`, which ran /bin/echo on it:
    a lone --help or --version became echo's own output, and -e or -n vanished."""

    @pytest.fixture()
    def small(self, tmp_path):
        pages = [
            {"id": "claude-code/help-desk", "filename": "claude-code__help-desk.md",
             "title": "Help desk", "category": "claude_code"},
            {"id": "claude-code/lonely-sprocket", "filename": "claude-code__lonely-sprocket.md",
             "title": "Lonely sprocket", "category": "claude_code"},
            {"id": "claude-code/version-notes", "filename": "claude-code__version-notes.md",
             "title": "Version notes", "category": "claude_code"},
        ]
        manifest = tmp_path / "small_manifest.json"
        manifest.write_text(json.dumps({"schema_version": 2, "pages": pages}))
        return {"PATH": _path(), "CLAUDE_DOCS_MANIFEST": str(manifest)}

    @pytest.mark.parametrize("arg,page", [("--help", "claude-code__help-desk.md"),
                                          ("--version", "claude-code__version-notes.md")])
    def test_option_like_query_is_searched_as_text(self, small, arg, page):
        r = run_search(small, arg)
        assert r.returncode == 0 and r.stderr == "", r.stderr
        assert r.stdout.splitlines() == [page]

    def test_leading_dash_word_is_kept(self, small):
        r = run_search(small, "-n", "sprocket")
        assert r.returncode == 0 and r.stderr == ""
        assert r.stdout.splitlines()[0] == "claude-code__lonely-sprocket.md"

    @pytest.mark.parametrize("arg", ["-", "--", '"'])
    def test_nothing_searchable_is_rejected(self, small, arg):
        r = run_search(small, arg)
        assert r.returncode == 1 and r.stderr == "No valid query provided\n"

    def test_newlines_and_tabs_separate_words(self, small):
        r = run_search(small, "zzqq\nlonely\tsprocket")
        assert r.returncode == 0 and r.stderr == ""
        assert r.stdout.splitlines() == ["claude-code__lonely-sprocket.md"]

    def test_query_is_cut_to_64_words(self, small):
        filler = " ".join(f"zz{i:03d}" for i in range(64))
        r = run_search(small, f"{filler} sprocket")
        assert r.returncode == 0 and r.stderr == "" and r.stdout == ""
        r = run_search(small, " ".join(f"zz{i:03d}" for i in range(63)) + " sprocket")
        assert r.stdout.splitlines() == ["claude-code__lonely-sprocket.md"]


def test_harness_plugins_check_accepts_both_page_names(tmp_path):
    """Upstream split claude-code__plugins.md into plugins__*.md (fd58e8df);
    test-skills.sh must pass on the committed index and on the one users fetch."""
    import re

    harness = Path(__file__).parent.parent.parent / "test-skills.sh"
    line = next(x for x in harness.read_text().splitlines() if x.startswith('check "fuzzy: plugins"'))
    pattern = re.search(r"fuzzy-search\.sh\s+'([^']+)'", line).group(1)
    for name in ("claude-code__plugins.md", "claude-code__plugins__overview.md"):
        manifest = tmp_path / f"{name}.json"
        manifest.write_text(json.dumps({"schema_version": 2, "pages": [
            {"id": "x", "filename": name, "title": "Plugins", "category": "claude_code"}]}))
        out = run_search({"PATH": _path(), "CLAUDE_DOCS_MANIFEST": str(manifest)}, "plugins").stdout
        assert subprocess.run(["grep", "-q", pattern], input=out, text=True).returncode == 0, name
    assert subprocess.run(["grep", "-q", pattern], input="claude-code__plugins__install.md\n",
                          text=True).returncode == 1
