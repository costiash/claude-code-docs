"""install.sh contract tests (offline, every HOME a temporary directory).

With ~/.claude present the script takes its plugin branch and checks for
legacy artifacts; it prompts and edits files only when stdin is a pty. The
git-fallback tests have no ~/.claude and use local repositories only: a
pre-created ~/.claude-code-docs keeps the script from cloning GitHub.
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


# The hook command 0.3 to 0.4.1 wrote, and the 0.1 one as its installer (e93bb22f) rendered
# it for a clone at /Users/sam/claude-code-docs. test_uninstall_sh.py covers every form.
HELPER_CMD = "~/.claude-code-docs/claude-docs-helper.sh hook-check"
INLINE_CMD = (
    'if [[ $(jq -r .tool_input.file_path 2>/dev/null) == */Users/sam/claude-code-docs/* ]]; then '
    'LAST_PULL="/Users/sam/claude-code-docs/.last_pull" && NOW=$(date +%s) && '
    'GITHUB_TS=$(jq -r .last_updated "/Users/sam/claude-code-docs/docs/docs_manifest.json" 2>/dev/null | cut -d. -f1) && '
    'GITHUB_UNIX=$(date -j -u -f "%Y-%m-%dT%H:%M:%S" "$GITHUB_TS" "+%s" 2>/dev/null || echo 0) && '
    'if [[ -f "$LAST_PULL" ]]; then LAST=$(cat "$LAST_PULL"); if [[ $GITHUB_UNIX -gt $LAST ]]; then '
    'echo "🔄 Updating docs to latest version..." >&2 && (cd /Users/sam/claude-code-docs && git pull --quiet) && '
    'echo $NOW > "$LAST_PULL"; fi; else echo "🔄 Syncing docs for the first time..." >&2 && '
    '(cd /Users/sam/claude-code-docs && git pull --quiet) && echo $NOW > "$LAST_PULL"; fi; fi'
)
USER_GUARD_CMD = "$HOME/src/claude-code-docs/scripts/guard.sh"


@pytest.mark.parametrize("command", [HELPER_CMD, INLINE_CMD], ids=["helper", "inline"])
def test_legacy_pretooluse_hook_is_detected_and_left_alone(home, command):
    settings = {"hooks": {"PreToolUse": [{"matcher": "Read", "hooks": [
        {"type": "command", "command": command}]}]}}
    path = write_settings(home, settings)
    before = path.read_text()
    r = run_install(home)
    assert r.returncode == 0, r.stderr
    assert LEGACY in r.stdout
    assert path.read_text() == before  # non-interactive: nothing is cleaned


@pytest.mark.parametrize("command", [USER_GUARD_CMD, "~/.claude-code-docs/my-read-check.sh"])
def test_a_users_hook_naming_claude_code_docs_is_not_legacy(home, command):
    write_settings(home, {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
        {"type": "command", "command": command}]}]}})
    r = run_install(home)
    assert r.returncode == 0, r.stderr
    assert LEGACY not in r.stdout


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


# The legacy-hook block shared with uninstall.sh.

UNINSTALL = INSTALL.parent / "uninstall.sh"


def _legacy_block(script: Path) -> str:
    text = script.read_text()
    start = text.index("# Legacy hooks: PreToolUse entries")
    end = text.index("\n}\n", text.index("remove_legacy_hooks() {")) + 3
    return text[start:end]


def test_legacy_hook_block_is_identical_in_both_scripts():
    # Each script runs standalone (curl | bash), so the block is copied, not sourced.
    assert _legacy_block(INSTALL) == _legacy_block(UNINSTALL)


# Interactive cleanup: needs a terminal on stdin.

OWN_HOOK = {"matcher": "Bash", "hooks": [{"type": "command", "command": "~/bin/guard.sh"}]}
LEGACY_HOOK = {"matcher": "Read", "hooks": [{"type": "command", "command": HELPER_CMD}]}


def run_install_tty(home: Path, answer: bytes = b"y\n"):
    """Run install.sh with a pty on stdin, so its [ -t 0 ] prompt branch runs."""
    import pty
    import select
    import time

    master, slave = pty.openpty()
    try:
        proc = subprocess.Popen(
            ["bash", str(INSTALL)], env={"HOME": str(home), "PATH": _path()},
            stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        os.close(slave)
        # read -p writes its prompt to stderr; answer only once it is waiting.
        err, deadline = b"", time.monotonic() + 30
        while b"(y/N): " not in err and proc.poll() is None and time.monotonic() < deadline:
            if select.select([proc.stderr], [], [], 0.1)[0]:
                chunk = os.read(proc.stderr.fileno(), 4096)
                if not chunk:
                    break
                err += chunk
        os.write(master, answer)
        # Drain pty master alongside stdout/stderr: on macOS/BSD, bash 3.2's
        # read -n 1 restore calls tcsetattr(0, TCSADRAIN, ...), which blocks
        # until echoed bytes are read from the master fd.
        out = b""
        master_open = True
        drain_deadline = time.monotonic() + 30
        while proc.poll() is None and time.monotonic() < drain_deadline:
            fds = [proc.stdout.fileno(), proc.stderr.fileno()]
            if master_open:
                fds.append(master)
            ready, _, _ = select.select(fds, [], [], 0.05)
            for fd in ready:
                try:
                    chunk = os.read(fd, 4096)
                except OSError:
                    chunk = b""
                if fd == master:
                    if not chunk:
                        master_open = False
                elif fd == proc.stdout.fileno():
                    out += chunk
                else:
                    err += chunk
        rest_out, rest_err = proc.communicate(timeout=30)
    finally:
        os.close(master)
    return proc.returncode, (out + rest_out).decode(), (err + rest_err).decode()


def test_cleanup_leaves_settings_alone_when_only_the_docs_command_is_legacy(home):
    (home / ".claude" / "commands").mkdir()
    docs_cmd = home / ".claude" / "commands" / "docs.md"
    docs_cmd.write_text("run claude-docs-helper.sh\n")
    path = write_settings(home, json.dumps({"hooks": {"PreToolUse": [OWN_HOOK]}}, indent=4) + "\n")
    before = path.read_bytes()
    rc, out, err = run_install_tty(home)
    assert rc == 0, err
    assert "Removed legacy /docs command" in out
    assert not docs_cmd.exists()
    assert path.read_bytes() == before
    assert "legacy hooks" not in out


@pytest.mark.parametrize("link", ["relative", "absolute", "chain"])
def test_cleanup_writes_through_a_symlinked_settings_file(home, link):
    dotfiles = home / "dotfiles"
    dotfiles.mkdir()
    target = dotfiles / "claude-settings.json"
    target.write_text(json.dumps({"hooks": {"PreToolUse": [LEGACY_HOOK, OWN_HOOK]}}, indent=2))
    target.chmod(0o600)
    settings = home / ".claude" / "settings.json"
    if link == "relative":
        settings.symlink_to(Path("..") / "dotfiles" / "claude-settings.json")
    elif link == "absolute":
        settings.symlink_to(target)
    else:
        hop = dotfiles / "hop.json"
        hop.symlink_to("claude-settings.json")
        settings.symlink_to(hop)
    rc, out, err = run_install_tty(home)
    assert rc == 0, err
    assert "Cleaned legacy hooks from settings.json" in out
    assert settings.is_symlink()
    if link == "chain":
        assert (dotfiles / "hop.json").is_symlink()
    assert json.loads(target.read_text())["hooks"]["PreToolUse"] == [OWN_HOOK]
    assert target.stat().st_mode & 0o777 == 0o600
    assert not list(dotfiles.glob("*.tmp*")) and not list((home / ".claude").glob("*.tmp*"))


def test_cleanup_preserves_existing_tmp_sibling(home):
    settings = write_settings(home, {"hooks": {"PreToolUse": [LEGACY_HOOK, OWN_HOOK]}})
    sibling = settings.with_suffix(".json.tmp")
    sibling.write_bytes(b"work in progress")
    rc, out, err = run_install_tty(home)
    assert rc == 0, err
    assert "Cleaned legacy hooks from settings.json" in out
    assert json.loads(settings.read_text())["hooks"]["PreToolUse"] == [OWN_HOOK]
    assert sibling.read_bytes() == b"work in progress"
    assert not list(settings.parent.glob("*.tmp.*"))


def test_cleanup_keeps_a_users_hook_under_a_claude_code_docs_folder(home):
    guard = {"type": "command", "command": USER_GUARD_CMD}
    users = {"matcher": "Bash", "hooks": [guard]}
    inline = {"matcher": "Read", "hooks": [{"type": "command", "command": INLINE_CMD}]}
    # The same guard sharing a matcher group with a legacy hook stays, and so does the group.
    shared = {"matcher": "Read", "hooks": [guard, *LEGACY_HOOK["hooks"]]}
    path = write_settings(home, {"hooks": {"PreToolUse": [LEGACY_HOOK, users, inline, shared]}})
    rc, out, err = run_install_tty(home)
    assert rc == 0, err
    assert "Cleaned legacy hooks from settings.json" in out
    assert json.loads(path.read_text())["hooks"]["PreToolUse"] == [users, {"matcher": "Read", "hooks": [guard]}]


# Git fallback (no ~/.claude): never reset a repo that is not the docs clone.

needs_git = pytest.mark.skipif(not shutil.which("git"), reason="requires git")


def _git_env(home: Path) -> dict:
    return {"HOME": str(home), "PATH": _path(), "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}


def git(cwd: Path, *args: str, home: Path) -> str:
    return subprocess.run(["git", "-C", str(cwd), "-c", "commit.gpgsign=false", *args],
                          env=_git_env(home), check=True, capture_output=True, text=True).stdout


def run_fallback(home: Path, **extra_env):
    return subprocess.run(
        ["bash", str(INSTALL)], env={"HOME": str(home), "PATH": _path(), **extra_env},
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
    )


@pytest.fixture()
def dotfiles_home(tmp_path):
    """HOME is a git repo with an origin and an uncommitted edit; the docs dir has no .git."""
    home = tmp_path / "home"
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin), home=tmp_path)
    git(tmp_path, "init", "-q", "-b", "main", str(work), home=tmp_path)
    (work / ".bashrc").write_text('alias ll="ls -l"  # from origin\n')
    git(work, "add", ".bashrc", home=tmp_path)
    git(work, "commit", "-qm", "origin", home=tmp_path)
    git(work, "push", "-q", str(origin), "main", home=tmp_path)
    home.mkdir()
    git(home, "init", "-q", "-b", "main", home=tmp_path)
    (home / ".bashrc").write_text("export EDITOR=vi\n")
    git(home, "add", ".bashrc", home=tmp_path)
    git(home, "commit", "-qm", "home", home=tmp_path)
    git(home, "remote", "add", "origin", str(origin), home=tmp_path)
    with (home / ".bashrc").open("a") as f:
        f.write("export PAGER=less\n")
    courses = home / ".claude-code-docs" / "courses"
    courses.mkdir(parents=True)
    (courses / "c.html").write_text("<p>mine</p>\n")
    return home


def _repo_state(home: Path):
    return (git(home, "rev-parse", "HEAD", home=home), git(home, "status", "--porcelain", home=home),
            (home / ".bashrc").read_bytes())


@needs_git
@pytest.mark.parametrize("git_dir_exported", [False, True])
def test_docs_dir_without_git_never_resets_the_home_repo(dotfiles_home, git_dir_exported):
    home = dotfiles_home
    docs = home / ".claude-code-docs"
    before = _repo_state(home)
    extra = {"GIT_DIR": str(home / ".git")} if git_dir_exported else {}
    r = run_fallback(home, **extra)
    assert _repo_state(home) == before
    assert r.returncode == 1
    assert f"Cannot update {docs}: it is not a working git clone" in r.stdout
    assert "rm -rf" not in r.stdout
    hint = next(line for line in r.stdout.splitlines() if line.startswith("  mv "))
    back = subprocess.run(["bash", "-c", f'printf "%s\\n" {hint.strip()[3:]}'],
                          capture_output=True, text=True).stdout.splitlines()
    assert back == [str(docs), f"{docs}.bak"]
    assert (docs / "courses" / "c.html").exists()


@needs_git
@pytest.mark.parametrize("symlinked_home", [False, True])
def test_healthy_clone_still_updates(tmp_path, symlinked_home):
    upstream, seed = tmp_path / "upstream.git", tmp_path / "seed"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(upstream), home=tmp_path)
    git(tmp_path, "init", "-q", "-b", "main", str(seed), home=tmp_path)
    (seed / "paths_manifest.json").write_text(json.dumps({"pages": {"a": {}}}))
    git(seed, "add", ".", home=tmp_path)
    git(seed, "commit", "-qm", "one", home=tmp_path)
    git(seed, "push", "-q", str(upstream), "main", home=tmp_path)
    real_home = tmp_path / "real-home"
    real_home.mkdir()
    docs = real_home / ".claude-code-docs"
    git(tmp_path, "clone", "-q", "--depth", "1", upstream.as_uri(), str(docs), home=tmp_path)
    (docs / "courses").mkdir()
    (docs / "courses" / "c.html").write_text("<p>mine</p>\n")
    (seed / "paths_manifest.json").write_text(json.dumps({"pages": {"a": {}, "b": {}}}))
    git(seed, "commit", "-qam", "two", home=tmp_path)
    git(seed, "push", "-q", str(upstream), "main", home=tmp_path)
    new_head = git(seed, "rev-parse", "HEAD", home=tmp_path)
    home = real_home
    if symlinked_home:
        home = tmp_path / "link-home"
        home.symlink_to(real_home)
    r = run_fallback(home)
    assert r.returncode == 0, r.stdout + r.stderr
    assert git(docs, "rev-parse", "HEAD", home=tmp_path) == new_head
    assert "Documentation installed: 2 pages indexed" in r.stdout
    assert (docs / "courses" / "c.html").exists()


@needs_git
def test_failed_update_suggests_moving_the_folder_never_deleting_it(tmp_path):
    seed, home = tmp_path / "seed", tmp_path / "home"
    git(tmp_path, "init", "-q", "-b", "main", str(seed), home=tmp_path)
    (seed / "paths_manifest.json").write_text(json.dumps({"pages": {"a": {}}}))
    git(seed, "add", ".", home=tmp_path)
    git(seed, "commit", "-qm", "one", home=tmp_path)
    docs = home / ".claude-code-docs"
    git(tmp_path, "clone", "-q", str(seed), str(docs), home=tmp_path)
    git(docs, "remote", "set-url", "origin", str(tmp_path / "gone.git"), home=tmp_path)
    head = git(docs, "rev-parse", "HEAD", home=tmp_path)
    r = run_fallback(home)
    assert r.returncode == 1
    assert "Update failed. Check your network connection and re-run this script." in r.stdout
    assert "rm -rf" not in r.stdout
    hint = next(line for line in r.stdout.splitlines() if line.startswith("  mv "))
    assert hint.split()[1:] == [str(docs), f"{docs}.bak"]
    assert git(docs, "rev-parse", "HEAD", home=tmp_path) == head


def _upstream_with_two_commits(tmp_path: Path):
    """A bare upstream, a depth-1 clone of its first commit, and its new head."""
    upstream, seed = tmp_path / "upstream.git", tmp_path / "seed"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(upstream), home=tmp_path)
    git(tmp_path, "init", "-q", "-b", "main", str(seed), home=tmp_path)
    (seed / "paths_manifest.json").write_text(json.dumps({"pages": {"a": {}}}))
    git(seed, "add", ".", home=tmp_path)
    git(seed, "commit", "-qm", "one", home=tmp_path)
    git(seed, "push", "-q", str(upstream), "main", home=tmp_path)
    home = tmp_path / "home"
    docs = home / ".claude-code-docs"
    git(tmp_path, "clone", "-q", "--depth", "1", upstream.as_uri(), str(docs), home=tmp_path)
    (seed / "paths_manifest.json").write_text(json.dumps({"pages": {"a": {}, "b": {}}}))
    git(seed, "commit", "-qam", "two", home=tmp_path)
    git(seed, "push", "-q", str(upstream), "main", home=tmp_path)
    return upstream, home, docs, git(seed, "rev-parse", "HEAD", home=tmp_path)


@needs_git
def test_git_config_from_the_environment_still_applies(tmp_path):
    # A url.insteadOf mirror set through GIT_CONFIG_COUNT is user config, not a
    # repository location; clearing it cut the update off from the mirror.
    upstream, home, docs, new_head = _upstream_with_two_commits(tmp_path)
    unreachable = "file:///nonexistent/upstream"
    git(docs, "remote", "set-url", "origin", unreachable, home=tmp_path)
    r = run_fallback(home, GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0=f"url.{upstream.as_uri()}.insteadOf",
                     GIT_CONFIG_VALUE_0=unreachable)
    assert r.returncode == 0, r.stdout + r.stderr
    assert git(docs, "rev-parse", "HEAD", home=tmp_path) == new_head


@needs_git
def test_missing_git_is_named(tmp_path):
    _, home, docs, _ = _upstream_with_two_commits(tmp_path)
    head = git(docs, "rev-parse", "HEAD", home=tmp_path)
    nogit = tmp_path / "nogit"
    nogit.mkdir()
    for d in _path().split(os.pathsep):
        for tool in Path(d).iterdir():
            dst = nogit / tool.name
            if not tool.name.startswith("git") and not os.path.lexists(dst):
                dst.symlink_to(tool)
    r = subprocess.run(["bash", str(INSTALL)], env={"HOME": str(home), "PATH": str(nogit)},
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    assert r.returncode == 1
    assert "git is required for this install, and it was not found." in r.stdout, r.stdout
    assert "not a working git clone" not in r.stdout
    assert "network" not in r.stdout
    assert git(docs, "rev-parse", "HEAD", home=tmp_path) == head
