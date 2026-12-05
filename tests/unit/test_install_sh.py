"""install.sh legacy-artifact detection (offline, fake HOME).

Every run sets HOME to a temporary directory that holds a ~/.claude
directory, so the script takes its plugin branch (prints the install
commands, checks for legacy artifacts) and never clones. stdin is not a
terminal, so it never prompts and never edits a file.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

INSTALL = Path(__file__).parent.parent.parent / "install.sh"
LEGACY = "Legacy script-install artifacts detected."

pytestmark = pytest.mark.skipif(
    not shutil.which("bash") or not shutil.which("jq"), reason="requires bash + jq"
)


def _path():
    return os.pathsep.join(["/usr/bin", "/bin", os.path.dirname(shutil.which("jq") or "/usr/bin/jq")])


def run_install(home: Path):
    return subprocess.run(
        ["bash", str(INSTALL)], env={"HOME": str(home), "PATH": _path()},
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
    )


@pytest.fixture()
def home(tmp_path):
    h = tmp_path / "home"
    (h / ".claude").mkdir(parents=True)
    return h


def write_settings(home: Path, settings) -> Path:
    path = home / ".claude" / "settings.json"
    path.write_text(json.dumps(settings) if not isinstance(settings, str) else settings)
    return path


def test_enabled_plugin_is_not_a_legacy_artifact(home):
    write_settings(home, {"enabledPlugins": {"live-docs@claude-code-docs": True},
                          "extraKnownMarketplaces": {"claude-code-docs": {}}})
    r = run_install(home)
    assert r.returncode == 0, r.stderr
    assert "/plugin install live-docs@claude-code-docs" in r.stdout
    assert LEGACY not in r.stdout


def test_pre_3_0_users_are_told_to_refresh_the_marketplace(home):
    r = run_install(home)
    assert r.returncode == 0, r.stderr
    out = r.stdout
    assert "before 3.0, when it was called claude-docs" in out
    update = out.index("/plugin marketplace update claude-code-docs")
    assert update < out.index("The plugin provides:")
    assert update < out.index("then start a new Claude Code session")
    assert "https://github.com/costiash/claude-code-docs#readme" in out


def test_legacy_pretooluse_hook_is_detected_and_left_alone(home):
    settings = {"hooks": {"PreToolUse": [{"matcher": "Read", "hooks": [
        {"type": "command", "command": "~/.claude-code-docs/claude-docs-helper.sh hook-check"}]}]}}
    path = write_settings(home, settings)
    before = path.read_text()
    r = run_install(home)
    assert r.returncode == 0, r.stderr
    assert LEGACY in r.stdout
    assert path.read_text() == before  # non-interactive: nothing is cleaned


def test_legacy_docs_command_is_detected(home):
    (home / ".claude" / "commands").mkdir()
    (home / ".claude" / "commands" / "docs.md").write_text("run claude-docs-helper.sh\n")
    r = run_install(home)
    assert r.returncode == 0, r.stderr
    assert LEGACY in r.stdout


@pytest.mark.parametrize("settings", ["not json", "[]", {"hooks": "x"},
                                      {"hooks": {"PreToolUse": ["s", {"hooks": "x"}]}}])
def test_malformed_settings_are_not_legacy(home, settings):
    write_settings(home, settings)
    r = run_install(home)
    assert r.returncode == 0, r.stderr
    assert LEGACY not in r.stdout
