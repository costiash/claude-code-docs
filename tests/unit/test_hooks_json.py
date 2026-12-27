"""plugin/hooks/hooks.json: the SessionStart command and its timeout (offline).

The command quotes ${CLAUDE_PLUGIN_ROOT} so a plugin path with a space stays
one word, and the timeout leaves the hook script's own time budget room to
finish. The command is run against a stub script in a directory whose name
has a space; the real hook never runs here.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PLUGIN_DIR = Path(__file__).parent.parent.parent / "plugin"
HOOKS_JSON = PLUGIN_DIR / "hooks" / "hooks.json"
SYNC_DOCS = PLUGIN_DIR / "hooks" / "sync-docs.sh"
COMMAND = '"${CLAUDE_PLUGIN_ROOT}"/hooks/sync-docs.sh'


def _session_start_hooks():
    entries = json.loads(HOOKS_JSON.read_text())["hooks"]["SessionStart"]
    return [hook for entry in entries for hook in entry["hooks"]]


def _default_budget():
    m = re.search(r'^HOOK_BUDGET="\$\{CLAUDE_DOCS_HOOK_BUDGET:-(\d+)\}"', SYNC_DOCS.read_text(), re.M)
    assert m, "sync-docs.sh no longer sets HOOK_BUDGET from CLAUDE_DOCS_HOOK_BUDGET"
    return int(m.group(1))


def test_session_start_command_quotes_the_plugin_root():
    hooks = _session_start_hooks()
    assert len(hooks) == 1, hooks
    assert hooks[0]["type"] == "command"
    assert hooks[0]["command"] == COMMAND


def test_timeout_exceeds_the_script_budget():
    timeout = _session_start_hooks()[0]["timeout"]
    assert type(timeout) is int
    assert timeout > _default_budget(), (
        f"hooks.json timeout {timeout}s does not exceed the script's {_default_budget()}s budget"
    )


@pytest.mark.parametrize("shell", ["sh", "bash"])
def test_command_runs_from_a_path_with_a_space(tmp_path, shell):
    if not shutil.which(shell):
        pytest.skip(f"requires {shell}")
    root = tmp_path / "plug dir"
    (root / "hooks").mkdir(parents=True)
    stub = root / "hooks" / "sync-docs.sh"
    stub.write_text("#!/bin/sh\necho ran-ok\n")
    stub.chmod(0o755)
    r = subprocess.run(
        [shell, "-c", _session_start_hooks()[0]["command"]],
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "CLAUDE_PLUGIN_ROOT": str(root)},
        capture_output=True, text=True, timeout=30,
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout == "ran-ok\n"
