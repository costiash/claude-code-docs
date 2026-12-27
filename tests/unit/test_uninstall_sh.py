"""Contract tests for uninstall.sh (offline, non-interactive stdin).

Without a terminal the script never deletes the docs directory. It does remove
legacy hooks from settings.json, so those runs use a temporary HOME too.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

UNINSTALL = Path(__file__).parent.parent.parent / "uninstall.sh"

pytestmark = pytest.mark.skipif(not shutil.which("bash"), reason="requires bash")
needs_jq = pytest.mark.skipif(not shutil.which("jq"), reason="requires jq")


def _path():
    return os.pathsep.join(["/usr/bin", "/bin", os.path.dirname(shutil.which("jq") or "/usr/bin/jq")])


def run(home: Path):
    return subprocess.run(
        ["bash", str(UNINSTALL)],
        env={"HOME": str(home), "PATH": _path()},
        stdin=subprocess.DEVNULL,  # not a tty: the script must not prompt
        capture_output=True,
        text=True,
        timeout=30,
    )


class TestClosingLine:
    def test_kept_docs_noninteractive_is_named_not_completed(self, tmp_path):
        home = tmp_path / "home"
        docs = home / ".claude-code-docs"
        docs.mkdir(parents=True)
        (docs / "paths_manifest.json").write_text("{}")
        r = run(home)
        assert r.returncode == 0, r.stderr
        lines = r.stdout.splitlines()
        assert f"Plugin uninstall instructions printed; local docs kept at {docs}" in lines
        # The manual-removal hint must be copy-paste safe for any path.
        quoted = subprocess.run(
            ["bash", "-c", 'printf %q "$1"', "_", str(docs)], capture_output=True, text=True
        ).stdout
        assert f"Run interactively to remove, or: rm -rf {quoted}" in lines
        assert "Uninstall complete." not in lines
        assert lines[-1].startswith("To reinstall:")
        assert docs.is_dir() and (docs / "paths_manifest.json").exists()

    def test_hint_is_paste_safe_with_awkward_home(self, tmp_path):
        home = tmp_path / 'we"ird home'
        docs = home / ".claude-code-docs"
        docs.mkdir(parents=True)
        r = run(home)
        assert r.returncode == 0, r.stderr
        hint = next(l for l in r.stdout.splitlines() if l.startswith("Run interactively"))
        quoted = hint.split("rm -rf ", 1)[1]
        # Round-trip the quoted form through bash: it must name the same path.
        back = subprocess.run(
            ["bash", "-c", f"printf %s {quoted}"], capture_output=True, text=True
        ).stdout
        assert back == str(docs)

    def test_nothing_to_keep_reports_complete(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        r = run(home)
        assert r.returncode == 0, r.stderr
        lines = r.stdout.splitlines()
        assert "Uninstall complete." in lines
        assert not any(line.startswith("Plugin uninstall instructions printed") for line in lines)
        assert lines[-1].startswith("To reinstall:")


OWN_HOOK = {"matcher": "Bash", "hooks": [{"type": "command", "command": "~/bin/guard.sh"}]}
LEGACY_HOOK = {"matcher": "Read", "hooks": [
    {"type": "command", "command": "~/.claude-code-docs/claude-docs-helper.sh hook-check"}]}
REMOVED = "Removed legacy hooks from settings.json"


def settings_path(home: Path) -> Path:
    (home / ".claude").mkdir(parents=True, exist_ok=True)
    return home / ".claude" / "settings.json"


@needs_jq
class TestLegacyHooks:
    def test_own_hooks_only_leave_the_file_byte_identical(self, tmp_path):
        home = tmp_path / "home"
        path = settings_path(home)
        # 4-space indent: any jq rewrite would turn it into 2 spaces.
        path.write_text(json.dumps({"hooks": {"PreToolUse": [OWN_HOOK]}}, indent=4) + "\n")
        before = path.read_bytes()
        r = run(home)
        assert r.returncode == 0, r.stderr
        assert path.read_bytes() == before
        assert REMOVED not in r.stdout

    def test_legacy_entry_is_removed_and_own_hook_kept(self, tmp_path):
        home = tmp_path / "home"
        path = settings_path(home)
        path.write_text(json.dumps({"hooks": {"PreToolUse": [LEGACY_HOOK, OWN_HOOK]}}, indent=4))
        r = run(home)
        assert r.returncode == 0, r.stderr
        assert REMOVED in r.stdout.splitlines()
        assert json.loads(path.read_text())["hooks"]["PreToolUse"] == [OWN_HOOK]

    def test_symlinked_settings_without_legacy_hooks_are_untouched(self, tmp_path):
        home = tmp_path / "home"
        dotfiles = home / "dotfiles"
        dotfiles.mkdir(parents=True)
        target = dotfiles / "claude-settings.json"
        target.write_text(json.dumps({"enabledPlugins": {"live-docs@claude-code-docs": True},
                                      "hooks": {"PreToolUse": [OWN_HOOK]}}, indent=2) + "\n")
        before = target.read_bytes()
        link = settings_path(home)
        link.symlink_to(Path("..") / "dotfiles" / "claude-settings.json")
        r = run(home)
        assert r.returncode == 0, r.stderr
        assert link.is_symlink()
        assert target.read_bytes() == before
        assert REMOVED not in r.stdout

    @pytest.mark.parametrize("kind", ["relative", "absolute", "chain"])
    def test_legacy_hooks_are_removed_through_the_symlink(self, tmp_path, kind):
        home = tmp_path / "home"
        dotfiles = home / "dotfiles"
        dotfiles.mkdir(parents=True)
        target = dotfiles / "claude-settings.json"
        target.write_text(json.dumps({"hooks": {"PreToolUse": [LEGACY_HOOK, OWN_HOOK]}}))
        target.chmod(0o600)
        link = settings_path(home)
        if kind == "relative":
            link.symlink_to(Path("..") / "dotfiles" / "claude-settings.json")
        elif kind == "absolute":
            link.symlink_to(target)
        else:
            hop = dotfiles / "hop.json"
            hop.symlink_to("claude-settings.json")
            link.symlink_to(hop)
        r = run(home)
        assert r.returncode == 0, r.stderr
        assert REMOVED in r.stdout.splitlines()
        assert link.is_symlink()
        if kind == "chain":
            assert (dotfiles / "hop.json").is_symlink()
        assert json.loads(target.read_text())["hooks"]["PreToolUse"] == [OWN_HOOK]
        assert target.stat().st_mode & 0o777 == 0o600
        assert not list(dotfiles.glob("*.tmp*")) and not list((home / ".claude").glob("*.tmp*"))

    def test_cleanup_preserves_existing_tmp_symlink(self, tmp_path):
        home = tmp_path / "home"
        settings = settings_path(home)
        settings.write_text(json.dumps({"hooks": {"PreToolUse": [LEGACY_HOOK, OWN_HOOK]}}))
        other = home / "unrelated"
        other.write_bytes(b"keep me")
        sibling = settings.with_suffix(".json.tmp")
        sibling.symlink_to(other)
        r = run(home)
        assert r.returncode == 0, r.stderr
        assert REMOVED in r.stdout.splitlines()
        assert other.read_bytes() == b"keep me"
        assert sibling.is_symlink() and sibling.resolve() == other
        assert not settings.is_symlink()
        assert json.loads(settings.read_text())["hooks"]["PreToolUse"] == [OWN_HOOK]
        assert not list(settings.parent.glob("*.tmp.*"))

    @pytest.mark.parametrize("content", [
        "not json", "[]", '{"hooks": "x"}', '{"hooks": {"PreToolUse": "x"}}',
        '{"hooks": {"PreToolUse": ["s", {"hooks": "x"}, {"hooks": [{"command": 7}]}]}}',
    ])
    def test_malformed_settings_are_left_alone(self, tmp_path, content):
        home = tmp_path / "home"
        path = settings_path(home)
        path.write_text(content)
        r = run(home)
        assert r.returncode == 0, r.stderr
        assert path.read_text() == content
        assert REMOVED not in r.stdout and "Warning" not in r.stdout

    @pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root can write a 0444 file")
    def test_read_only_settings_get_a_warning_not_a_rewrite(self, tmp_path):
        home = tmp_path / "home"
        path = settings_path(home)
        path.write_text(json.dumps({"hooks": {"PreToolUse": [LEGACY_HOOK, OWN_HOOK]}}))
        path.chmod(0o444)
        before = path.read_bytes()
        r = run(home)
        assert r.returncode == 0, r.stderr
        assert "Warning: could not clean legacy hooks from settings.json" in r.stdout.splitlines()
        assert REMOVED not in r.stdout
        assert path.read_bytes() == before
        assert path.stat().st_mode & 0o777 == 0o444
        assert not list((home / ".claude").glob("*.tmp*"))


# Every PreToolUse command install.sh wrote before 0.4.2, as it rendered them for a clone
# at /Users/sam/claude-code-docs. Each hash is the commit that introduced the form.
CLONE = "/Users/sam/claude-code-docs"
LEGACY_COMMANDS = {
    # 0.3 to 0.4.1 (3b19bc5a).
    "helper": "~/.claude-code-docs/claude-docs-helper.sh hook-check",
    # 0.1, macOS (e93bb22f).
    "inline-date-j": (
        'if [[ $(jq -r .tool_input.file_path 2>/dev/null) == */Users/sam/claude-code-docs/* ]]; then '
        'LAST_PULL="/Users/sam/claude-code-docs/.last_pull" && NOW=$(date +%s) && '
        'GITHUB_TS=$(jq -r .last_updated "/Users/sam/claude-code-docs/docs/docs_manifest.json" 2>/dev/null | cut -d. -f1) && '
        'GITHUB_UNIX=$(date -j -u -f "%Y-%m-%dT%H:%M:%S" "$GITHUB_TS" "+%s" 2>/dev/null || echo 0) && '
        'if [[ -f "$LAST_PULL" ]]; then LAST=$(cat "$LAST_PULL"); if [[ $GITHUB_UNIX -gt $LAST ]]; then '
        'echo "🔄 Updating docs to latest version..." >&2 && (cd /Users/sam/claude-code-docs && git pull --quiet) && '
        'echo $NOW > "$LAST_PULL"; fi; else echo "🔄 Syncing docs for the first time..." >&2 && '
        '(cd /Users/sam/claude-code-docs && git pull --quiet) && echo $NOW > "$LAST_PULL"; fi; fi'
    ),
    # 0.1, Linux (4930f13d).
    "inline-date-d": (
        'if [[ $(jq -r .tool_input.file_path 2>/dev/null) == */Users/sam/claude-code-docs/* ]]; then '
        'LAST_PULL="/Users/sam/claude-code-docs/.last_pull" && NOW=$(date +%s) && '
        'GITHUB_TS=$(jq -r .last_updated "/Users/sam/claude-code-docs/docs/docs_manifest.json" 2>/dev/null | cut -d. -f1) && '
        'GITHUB_UNIX=$(date -u -d "$GITHUB_TS" "+%s" 2>/dev/null || echo 0) && '
        'if [[ -f "$LAST_PULL" ]]; then LAST=$(cat "$LAST_PULL"); if [[ $GITHUB_UNIX -gt $LAST ]]; then '
        'echo "🔄 Updating docs to latest version..." >&2 && (cd /Users/sam/claude-code-docs && git pull --quiet) && '
        'echo $NOW > "$LAST_PULL"; fi; else echo "🔄 Syncing docs for the first time..." >&2 && '
        '(cd /Users/sam/claude-code-docs && git pull --quiet) && echo $NOW > "$LAST_PULL"; fi; fi'
    ),
    # 0.1, git fetch every three hours (9a7124c6).
    "inline-fetch": (
        'if [[ $(jq -r .tool_input.file_path 2>/dev/null) == */Users/sam/claude-code-docs/* ]]; then '
        'LAST_CHECK="/Users/sam/claude-code-docs/.last_check" && LAST_PULL="/Users/sam/claude-code-docs/.last_pull" && '
        'NOW=$(date +%s) && CHECK_INTERVAL=10800 && SHOULD_CHECK=0 && if [[ -f "$LAST_CHECK" ]]; then '
        'LAST_CHECK_TIME=$(cat "$LAST_CHECK"); if [[ $((NOW - LAST_CHECK_TIME)) -gt $CHECK_INTERVAL ]]; then '
        'SHOULD_CHECK=1; fi; else SHOULD_CHECK=1; fi && if [[ $SHOULD_CHECK -eq 1 ]]; then echo $NOW > "$LAST_CHECK" && '
        '(cd /Users/sam/claude-code-docs && git fetch --quiet origin main 2>/dev/null && '
        'LOCAL=$(git rev-parse HEAD 2>/dev/null) && REMOTE=$(git rev-parse origin/main 2>/dev/null) && '
        'if [[ "$LOCAL" != "$REMOTE" ]]; then echo "🔄 Updating docs to latest version..." >&2 && '
        'git pull --quiet origin main && echo $NOW > "$LAST_PULL"; fi) || true; fi; fi'
    ),
    # 0.2, which also re-ran install.sh after a pull (caaaae5b).
    "inline-fetch-reinstall": (
        'if [[ $(jq -r .tool_input.file_path 2>/dev/null) == */Users/sam/claude-code-docs/* ]]; then '
        'LAST_CHECK="/Users/sam/claude-code-docs/.last_check" && LAST_PULL="/Users/sam/claude-code-docs/.last_pull" && '
        'NOW=$(date +%s) && CHECK_INTERVAL=10800 && SHOULD_CHECK=0 && if [[ -f "$LAST_CHECK" ]]; then '
        'LAST_CHECK_TIME=$(cat "$LAST_CHECK"); if [[ $((NOW - LAST_CHECK_TIME)) -gt $CHECK_INTERVAL ]]; then '
        'SHOULD_CHECK=1; fi; else SHOULD_CHECK=1; fi && if [[ $SHOULD_CHECK -eq 1 ]]; then echo $NOW > "$LAST_CHECK" && '
        '(cd /Users/sam/claude-code-docs && git fetch --quiet origin main 2>/dev/null && '
        'LOCAL=$(git rev-parse HEAD 2>/dev/null) && REMOTE=$(git rev-parse origin/main 2>/dev/null) && '
        'if [[ "$LOCAL" != "$REMOTE" ]]; then echo "🔄 Updating docs to latest version..." >&2 && '
        'git pull --quiet origin main && echo $NOW > "$LAST_PULL" && '
        'INSTALLER_VERSION=$(jq -r .installer_version "/Users/sam/claude-code-docs/docs/docs_manifest.json" 2>/dev/null || echo 0.1) && '
        'if (( $(echo "$INSTALLER_VERSION > 0.2" | bc -l) )); then echo "🔧 Updating Claude Code Docs installer..." >&2 && '
        '(cd /Users/sam/claude-code-docs && ./install.sh >/dev/null 2>&1 || true); fi; fi) || true; fi; fi'
    ),
}
# The 0.1 and 0.2 installers used whatever folder held the clone; printf %q escaped its spaces.
LEGACY_COMMANDS["inline-any-folder"] = LEGACY_COMMANDS["inline-fetch-reinstall"].replace(
    CLONE, "/Users/sam/my\\ docs/ccd")

# A user's own hooks that share a path or a phrase with the legacy ones.
LOOKALIKE_COMMANDS = [
    "$HOME/src/claude-code-docs/scripts/guard.sh",
    "~/.claude-code-docs/my-read-check.sh",
    "cd ~/src/claude-code-docs && git pull --quiet",
    'if [[ $(jq -r .tool_input.file_path 2>/dev/null) == */secrets/* ]]; then exit 2; fi',
]


def hook_entry(command: str, matcher: str = "Read") -> dict:
    return {"matcher": matcher, "hooks": [{"type": "command", "command": command}]}


@needs_jq
class TestLegacyHookForms:
    @pytest.mark.parametrize("form", sorted(LEGACY_COMMANDS))
    def test_each_command_install_sh_wrote_is_removed(self, tmp_path, form):
        home = tmp_path / "home"
        path = settings_path(home)
        path.write_text(json.dumps({"hooks": {"PreToolUse": [hook_entry(LEGACY_COMMANDS[form]), OWN_HOOK]}}))
        r = run(home)
        assert r.returncode == 0, r.stderr
        assert REMOVED in r.stdout.splitlines()
        assert json.loads(path.read_text())["hooks"]["PreToolUse"] == [OWN_HOOK]

    @pytest.mark.parametrize("command", LOOKALIKE_COMMANDS)
    def test_a_users_lookalike_hook_is_kept_byte_for_byte(self, tmp_path, command):
        home = tmp_path / "home"
        path = settings_path(home)
        path.write_text(json.dumps({"hooks": {"PreToolUse": [hook_entry(command, "Bash"), OWN_HOOK]}},
                                   indent=4) + "\n")
        before = path.read_bytes()
        r = run(home)
        assert r.returncode == 0, r.stderr
        assert path.read_bytes() == before
        assert "legacy hooks" not in r.stdout

    def test_only_the_legacy_hooks_leave_a_mixed_file(self, tmp_path):
        home = tmp_path / "home"
        path = settings_path(home)
        users = [hook_entry(command, "Bash") for command in LOOKALIKE_COMMANDS]
        legacy = [hook_entry(LEGACY_COMMANDS["helper"]), hook_entry(LEGACY_COMMANDS["inline-date-j"])]
        path.write_text(json.dumps({"hooks": {"PreToolUse": [legacy[0], *users, legacy[1]]}}))
        r = run(home)
        assert r.returncode == 0, r.stderr
        assert REMOVED in r.stdout.splitlines()
        assert json.loads(path.read_text())["hooks"]["PreToolUse"] == users

    def test_a_users_hook_sharing_a_matcher_group_with_a_legacy_one_stays(self, tmp_path):
        home = tmp_path / "home"
        path = settings_path(home)
        guard = {"type": "command", "command": LOOKALIKE_COMMANDS[0]}
        legacy = [{"type": "command", "command": LEGACY_COMMANDS[form]} for form in ("helper", "inline-fetch")]
        malformed = ["s", {"hooks": "x"}, {"hooks": [{"command": 7}]}]
        path.write_text(json.dumps({"hooks": {"PreToolUse": [
            {"matcher": "Read", "hooks": [legacy[0], guard, legacy[1]]}, *malformed]}}))
        r = run(home)
        assert r.returncode == 0, r.stderr
        assert REMOVED in r.stdout.splitlines()
        assert json.loads(path.read_text())["hooks"]["PreToolUse"] == [
            {"matcher": "Read", "hooks": [guard]}, *malformed]
