"""Contract tests for plugin/hooks/sync-docs.sh (offline: file:// fixture origin).

Covers issue #27: hook time budget, macOS run_with_timeout watchdog fallback,
rename-swap self-heal, and dead-PID swap-orphan pruning with user-data rescue.

The anti-nesting guard's concurrent-recreate branch IS covered
deterministically via the CLAUDE_DOCS_TEST_PAUSE_BEFORE_SWAP_IN sync-point
seam (test_concurrent_recreate_defers_and_next_session_recovers).

Deliberately NOT unit-covered (need sub-check interleaving no seam can pin,
verified by the adversarial verifier instead): the post-swap nest-detection
branch and the recycled-own-PID rescue-fail deferral.
"""

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

HOOK = Path(__file__).parent.parent.parent / "plugin" / "hooks" / "sync-docs.sh"

pytestmark = pytest.mark.skipif(
    not shutil.which("jq") or not shutil.which("bash") or not shutil.which("git"),
    reason="requires jq + bash + git",
)


def _git(*args, cwd):
    subprocess.run(
        ["git", *args], cwd=cwd, check=True,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        env={**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
             "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"},
    )


@pytest.fixture()
def origin(tmp_path):
    """A local 'upstream' repo with a manifest, cloneable via file://."""
    repo = tmp_path / "origin"
    repo.mkdir()
    (repo / "paths_manifest.json").write_text(json.dumps({"pages": [{"id": "p1"}]}))
    _git("init", "-q", "-b", "main", cwd=repo)
    _git("add", ".", cwd=repo)
    _git("commit", "-qm", "init", cwd=repo)
    return repo


def run_hook(home: Path, origin: Path, budget="40", extra_env=None, path=None):
    env = {
        **os.environ,
        "HOME": str(home),
        "CLAUDE_DOCS_TEST": "1",  # sentinel: REPO_URL override is honored only with it
        "CLAUDE_DOCS_REPO_URL": f"file://{origin}",
        "CLAUDE_DOCS_HOOK_BUDGET": budget,
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
    }
    if path is not None:
        env["PATH"] = path
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        ["bash", str(HOOK)], env=env, capture_output=True, text=True, timeout=120
    )


def context_of(result) -> str:
    return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]


class TestFirstRunAndUpdate:
    def test_first_run_installs(self, tmp_path, origin):
        home = tmp_path / "home"
        home.mkdir()
        r = run_hook(home, origin)
        assert r.returncode == 0
        assert "installed" in context_of(r)
        assert (home / ".claude-code-docs" / "paths_manifest.json").exists()

    def test_healthy_clone_reports_up_to_date(self, tmp_path, origin):
        home = tmp_path / "home"
        home.mkdir()
        run_hook(home, origin)
        r = run_hook(home, origin)
        assert "up-to-date" in context_of(r) or "updated" in context_of(r)

    def _fake_git_clone(self, tmp_path, sibling: str):
        """A git whose `clone` fails the way the loser of a first-run race
        does: the target dir already exists (a sibling session's clone got
        there first), so it exits at once. `sibling` models that sibling:
        "lands" creates the dir and writes the manifest ~1s LATER, in the
        background, the way a real checkout finishes after the loser has
        already failed; "hangs" creates the dir and never finishes; "dies"
        creates the dir and removes it ~1s later (its own clone failed and
        git cleaned up); "none" means no sibling at all (plain failure,
        nothing left behind). "killed" has no sibling either: our own clone
        creates the dir, ignores TERM and hangs, so the timeout's KILL
        escalation ends it before it can clean up, the way a real git
        killed mid-clone leaves its directory behind.
        Every other subcommand goes to the real git."""
        real_git = shutil.which("git")
        fake = tmp_path / "bin"
        fake.mkdir()
        manifest = "'{\"pages\":[{\"id\":\"p1\"},{\"id\":\"p2\"}]}'"
        if sibling == "lands":
            plant = (
                'target="${@: -1}"; mkdir -p "$target"; '
                f"(sleep 1; printf '%s' {manifest} > \"$target/paths_manifest.json\") "
                ">/dev/null 2>&1 & disown; "
            )
        elif sibling == "hangs":
            plant = 'target="${@: -1}"; mkdir -p "$target"; '
        elif sibling == "killed":
            plant = 'target="${@: -1}"; mkdir -p "$target/.git"; trap \'\' TERM; exec sleep 60; '
        elif sibling == "dies":
            plant = (
                'target="${@: -1}"; mkdir -p "$target"; '
                '(sleep 1; rm -rf "$target") >/dev/null 2>&1 & disown; '
            )
        else:
            plant = ""
        (fake / "git").write_text(
            "#!/bin/bash\n"
            f'case "$1" in clone) {plant}exit 128 ;; *) exec "{real_git}" "$@" ;; esac\n'
        )
        (fake / "git").chmod(0o755)
        return f"{fake}:{os.environ['PATH']}"

    def test_first_run_clone_lost_race_reports_success(self, tmp_path, origin):
        """Two first-run sessions start together; the sibling's clone wins.
        Ours fails instantly on the existing target while the sibling is
        still checking out — the hook must wait for the manifest and report
        the install, not 'Failed to clone'."""
        home = tmp_path / "home"
        home.mkdir()
        r = run_hook(home, origin, path=self._fake_git_clone(tmp_path, "lands"))
        assert r.returncode == 0
        ctx = context_of(r)
        assert ctx.startswith("Claude documentation installed (2 pages indexed)."), ctx
        assert "Failed to clone" not in ctx

    def test_first_run_unfinished_install_is_reported(self, tmp_path, origin):
        """The directory outlives our bounded wait with no manifest: a
        sibling may still be checking out, or our own clone was killed
        before git could clean up. Say the install did not finish, without
        blaming a sibling that may not exist, and claim neither failure nor
        success."""
        home = tmp_path / "home"
        home.mkdir()
        r = run_hook(home, origin, budget="3", path=self._fake_git_clone(tmp_path, "hangs"))
        assert r.returncode == 0
        ctx = context_of(r)
        assert ctx == (
            "Claude documentation install did not finish (another session may still be "
            "installing it); it will be completed on the next session start."
        ), ctx

    def test_first_run_own_killed_clone_does_not_blame_a_sibling(self, tmp_path, origin):
        """No other session exists: our own clone was killed before git could
        remove its directory. The message must not claim another session is
        installing, and the leftover directory stays for the next session
        start to repair."""
        home = tmp_path / "home"
        home.mkdir()
        r = run_hook(home, origin, budget="3", path=self._fake_git_clone(tmp_path, "killed"))
        assert r.returncode == 0
        ctx = context_of(r)
        assert "Another session is installing" not in ctx, ctx
        assert ctx == (
            "Claude documentation install did not finish (another session may still be "
            "installing it); it will be completed on the next session start."
        ), ctx
        assert (home / ".claude-code-docs" / ".git").is_dir()

    def test_first_run_sibling_clone_dies_reports_failure(self, tmp_path, origin):
        """The sibling's clone fails after creating the dir (git removes it):
        stop waiting as soon as the dir is gone and report the failure."""
        home = tmp_path / "home"
        home.mkdir()
        r = run_hook(home, origin, budget="8", path=self._fake_git_clone(tmp_path, "dies"))
        assert r.returncode == 0
        assert context_of(r).startswith("Failed to clone Claude documentation."), context_of(r)
        assert not (home / ".claude-code-docs").exists()

    def test_first_run_clone_failure_still_reported(self, tmp_path, origin):
        """A clone that fails and leaves nothing behind is still a failure."""
        home = tmp_path / "home"
        home.mkdir()
        r = run_hook(home, origin, path=self._fake_git_clone(tmp_path, "none"))
        assert r.returncode == 0
        assert context_of(r).startswith("Failed to clone Claude documentation.")
        assert not (home / ".claude-code-docs").exists()


class TestSyncLockDelegation:
    def test_hook_cleans_legacy_lock_and_still_syncs(self, tmp_path, origin):
        """Issue #28: locking moved into fetch-docs.sh cmd_sync. The hook no
        longer takes its own lock — a leftover hook-era .sync.lock (bare dir)
        must be cleaned up and must not suppress the background sync."""
        home = tmp_path / "home"
        home.mkdir()
        # The fixture origin has no plugin/; ship a stub fetch-docs.sh so the
        # hook's [ -x "$FETCH" ] gate passes and the launch path is exercised.
        scripts = origin / "plugin" / "scripts"
        scripts.mkdir(parents=True)
        stub = scripts / "fetch-docs.sh"
        stub.write_text("#!/bin/bash\nexit 0\n")
        stub.chmod(0o755)
        _git("add", ".", cwd=origin)
        _git("commit", "-qm", "stub fetch script", cwd=origin)
        run_hook(home, origin)
        legacy = home / ".claude-code-docs" / ".sync.lock"
        legacy.mkdir()  # hook-era lock: bare dir, no pid file
        old = time.time() - 3600
        os.utime(legacy, (old, old))  # stale: no pre-#28 session still owns it
        r = run_hook(home, origin)
        assert r.returncode == 0
        assert "Syncing changed pages" in context_of(r), context_of(r)
        assert not legacy.exists()

    def test_hook_preserves_fresh_legacy_lock(self, tmp_path, origin):
        """A FRESH hook-era lock may belong to a still-running pre-#28
        session's sync child — blind removal would double-sync during the
        upgrade window. The new-caller sync still launches (its own lock is
        elsewhere), but the legacy dir is left alone until stale."""
        home = tmp_path / "home"
        home.mkdir()
        scripts = origin / "plugin" / "scripts"
        scripts.mkdir(parents=True)
        stub = scripts / "fetch-docs.sh"
        stub.write_text("#!/bin/bash\nexit 0\n")
        stub.chmod(0o755)
        _git("add", ".", cwd=origin)
        _git("commit", "-qm", "stub fetch script", cwd=origin)
        run_hook(home, origin)
        legacy = home / ".claude-code-docs" / ".sync.lock"
        legacy.mkdir()  # fresh: possibly live pre-#28 owner
        r = run_hook(home, origin)
        assert r.returncode == 0
        assert "Syncing changed pages" in context_of(r), context_of(r)
        assert legacy.is_dir()


class TestRepoUrlSentinel:
    def test_override_ignored_without_sentinel(self, tmp_path, origin):
        """A stray CLAUDE_DOCS_REPO_URL alone must never repoint a real install."""
        home = tmp_path / "home"
        home.mkdir()
        log = tmp_path / "git-args.log"
        fake = tmp_path / "bin"
        fake.mkdir()
        (fake / "git").write_text(
            "#!/bin/bash\n" f'echo "$@" >> "{log}"\n' "exit 1\n"
        )
        (fake / "git").chmod(0o755)
        r = run_hook(
            home, origin,
            extra_env={"CLAUDE_DOCS_TEST": ""},  # sentinel absent
            path=f"{fake}:{os.environ['PATH']}",
        )
        assert r.returncode == 0
        assert "github.com/costiash/claude-code-docs" in log.read_text()
        assert str(origin) not in log.read_text()


class TestBudget:
    def test_hung_git_cannot_exceed_budget(self, tmp_path, origin):
        """A git that hangs forever must be killed within the budget — even
        without timeout(1) on PATH (the macOS case, via the watchdog)."""
        home = tmp_path / "home"
        home.mkdir()
        run_hook(home, origin)  # healthy install
        # Fake bin dir: git hangs on fetch/reset, real binaries otherwise.
        fake = tmp_path / "bin"
        fake.mkdir()
        real_git = shutil.which("git")
        (fake / "git").write_text(
            "#!/bin/bash\n"
            f'case "$1" in fetch|reset|clone) sleep 300 ;; *) exec "{real_git}" "$@" ;; esac\n'
        )
        (fake / "git").chmod(0o755)
        # PATH without timeout(1): shim dir + a minimal dir set that lacks it.
        stripped = tmp_path / "noto"
        stripped.mkdir()
        for tool in ("bash", "jq", "sleep", "kill", "mv", "rm", "mkdir", "find", "cat", "nohup", "sh", "dirname", "basename", "grep", "pwd", "env"):
            src = shutil.which(tool)
            if src:
                (stripped / tool).symlink_to(src)
        assert shutil.which("timeout", path=str(stripped)) is None
        start = time.monotonic()
        r = run_hook(home, origin, budget="4", path=f"{fake}:{stripped}")
        elapsed = time.monotonic() - start
        assert r.returncode == 0
        # budget 4s + watchdog granularity + interpreter overhead << 300s hang
        assert elapsed < 30, f"hook ran {elapsed:.1f}s — watchdog did not fire"

    def test_sigterm_trapping_git_killed_by_escalation(self, tmp_path, origin):
        """A command that ignores SIGTERM must still die: TERM -> 2s grace -> KILL."""
        home = tmp_path / "home"
        home.mkdir()
        run_hook(home, origin)
        fake = tmp_path / "bin"
        fake.mkdir()
        real_git = shutil.which("git")
        (fake / "git").write_text(
            "#!/bin/bash\n"
            'case "$1" in\n'
            "  fetch|reset|clone) trap '' TERM; sleep 300 ;;\n"
            f'  *) exec "{real_git}" "$@" ;;\n'
            "esac\n"
        )
        (fake / "git").chmod(0o755)
        stripped = tmp_path / "noto"
        stripped.mkdir()
        for tool in ("bash", "jq", "sleep", "kill", "mv", "rm", "mkdir", "find", "cat", "nohup", "sh", "grep", "pwd", "env", "rmdir", "chmod"):
            src = shutil.which(tool)
            if src:
                (stripped / tool).symlink_to(src)
        assert shutil.which("timeout", path=str(stripped)) is None
        start = time.monotonic()
        r = run_hook(home, origin, budget="4", path=f"{fake}:{stripped}")
        elapsed = time.monotonic() - start
        assert r.returncode == 0
        assert elapsed < 40, f"hook ran {elapsed:.1f}s — KILL escalation did not fire"

    def test_remaining_never_reaches_zero(self, tmp_path, origin):
        """Budget already exhausted -> caps clamp to 1s, script still completes."""
        home = tmp_path / "home"
        home.mkdir()
        run_hook(home, origin)
        r = run_hook(home, origin, budget="0")
        assert r.returncode == 0
        assert "pages indexed" in context_of(r)


class TestSelfHealSwap:
    def _corrupt(self, home: Path):
        docs = home / ".claude-code-docs"
        shutil.rmtree(docs / ".git")
        (docs / "paths_manifest.json").unlink()
        (docs / "cache").mkdir(exist_ok=True)
        (docs / "cache" / "page.md").write_text("cached")
        (docs / "courses").mkdir(exist_ok=True)
        (docs / "courses" / "c.html").write_text("course")
        return docs

    def test_rename_swap_heals_and_preserves_user_data(self, tmp_path, origin):
        home = tmp_path / "home"
        home.mkdir()
        run_hook(home, origin)
        docs = self._corrupt(home)
        r = run_hook(home, origin)
        assert r.returncode == 0
        assert (docs / "paths_manifest.json").exists()
        assert (docs / ".git").exists()
        assert (docs / "cache" / "page.md").read_text() == "cached"
        assert (docs / "courses" / "c.html").read_text() == "course"
        leftovers = list(home.glob(".claude-code-docs.new.*")) + list(home.glob(".claude-code-docs.old.*"))
        assert leftovers == []
        # Healed dir must be a valid git toplevel itself — never a nested clone.
        top = subprocess.run(
            ["git", "-C", str(docs), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True,
        ).stdout.strip()
        assert Path(top).resolve() == docs.resolve()
        assert not list(docs.glob(".claude-code-docs.new.*"))

    def test_concurrent_recreate_defers_and_next_session_recovers(self, tmp_path, origin):
        """Drive the anti-nesting guard deterministically via the sync-point
        seam: pause the healer with DOCS_DIR moved aside, recreate DOCS_DIR
        (as a concurrent first-run clone would), unblock — the healer must
        defer without nesting, and the next session must rescue the parked
        user data."""
        home = tmp_path / "home"
        home.mkdir()
        run_hook(home, origin)
        docs = self._corrupt(home)
        pause = tmp_path / "pause"
        pause.write_text("")
        env = {
            **os.environ,
            "HOME": str(home),
            "CLAUDE_DOCS_TEST": "1",
            "CLAUDE_DOCS_REPO_URL": f"file://{origin}",
            "CLAUDE_DOCS_HOOK_BUDGET": "40",
            "CLAUDE_DOCS_TEST_PAUSE_BEFORE_SWAP_IN": str(pause),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
        }
        proc = subprocess.Popen(
            ["bash", str(HOOK)], env=env, stdout=subprocess.PIPE, text=True
        )
        # Wait until the healer parks DOCS_DIR aside (paused at the seam).
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and docs.exists():
            time.sleep(0.05)
        assert not docs.exists(), "healer never reached the seam"
        docs.mkdir()  # the concurrent recreate
        pause.unlink()  # unblock
        out, _ = proc.communicate(timeout=60)
        assert proc.returncode == 0
        assert "concurrent session" in json.loads(out)["hookSpecificOutput"]["additionalContext"]
        # Nothing nested inside the recreated dir.
        assert not list(docs.glob(".claude-code-docs.new.*"))
        # Parked user data survives in the orphans.
        orphans = list(home.glob(".claude-code-docs.new.*")) + list(home.glob(".claude-code-docs.old.*"))
        assert orphans, "expected parked swap dirs"
        # Next session (fresh PID): heals and rescues.
        shutil.rmtree(docs)  # the fake recreate was an empty stub dir
        r = run_hook(home, origin)
        assert r.returncode == 0
        assert (docs / "paths_manifest.json").exists()
        assert (docs / "courses" / "c.html").read_text() == "course"
        assert not list(home.glob(".claude-code-docs.new.*"))
        assert not list(home.glob(".claude-code-docs.old.*"))

    def test_failed_heal_offline_keeps_old_dir(self, tmp_path, origin):
        home = tmp_path / "home"
        home.mkdir()
        run_hook(home, origin)
        docs = self._corrupt(home)
        bad_origin = tmp_path / "gone"
        r = run_hook(home, bad_origin)
        assert r.returncode == 0
        assert "could not be repaired" in context_of(r)
        # Old dir untouched: user data still in place.
        assert (docs / "cache" / "page.md").exists()
        assert (docs / "courses" / "c.html").exists()


class TestOrphanPrune:
    def test_dead_pid_orphan_pruned_and_data_rescued(self, tmp_path, origin):
        home = tmp_path / "home"
        home.mkdir()
        run_hook(home, origin)
        docs = home / ".claude-code-docs"
        # PID 4194304 is above kernel default pid_max on Linux; certainly dead.
        orphan = home / ".claude-code-docs.new.4194304"
        (orphan / "courses").mkdir(parents=True)
        (orphan / "courses" / "rescued.html").write_text("rescued")
        old_orphan = home / ".claude-code-docs.old.4194303"
        old_orphan.mkdir()
        (old_orphan / "junk").write_text("x")
        r = run_hook(home, origin)
        assert r.returncode == 0
        assert not orphan.exists()
        assert not old_orphan.exists()
        assert (docs / "courses" / "rescued.html").read_text() == "rescued"

    def test_live_pid_orphan_left_alone(self, tmp_path, origin):
        home = tmp_path / "home"
        home.mkdir()
        run_hook(home, origin)
        live = home / f".claude-code-docs.new.{os.getpid()}"
        live.mkdir()
        (live / "marker").write_text("x")
        r = run_hook(home, origin)
        assert r.returncode == 0
        assert (live / "marker").exists()  # concurrent session's swap untouched

    def test_nonnumeric_suffix_never_touched(self, tmp_path, origin):
        """A user backup like ~/.claude-code-docs.old.bak must never be eaten."""
        home = tmp_path / "home"
        home.mkdir()
        run_hook(home, origin)
        backup = home / ".claude-code-docs.old.bak"
        (backup / "courses").mkdir(parents=True)
        (backup / "courses" / "precious.html").write_text("precious")
        r = run_hook(home, origin)
        assert r.returncode == 0
        assert (backup / "courses" / "precious.html").read_text() == "precious"

    def test_stale_live_pid_orphan_pruned_by_age_backstop(self, tmp_path, origin):
        """kill -0 can lie (recycled PID): dirs older than ~60 min prune anyway."""
        home = tmp_path / "home"
        home.mkdir()
        run_hook(home, origin)
        docs = home / ".claude-code-docs"
        stale = home / f".claude-code-docs.new.{os.getpid()}"  # 'alive' PID
        (stale / "courses").mkdir(parents=True)
        (stale / "courses" / "old-session.html").write_text("rescued")
        two_hours_ago = time.time() - 7200
        os.utime(stale, (two_hours_ago, two_hours_ago))
        r = run_hook(home, origin)
        assert r.returncode == 0
        assert not stale.exists()
        assert (docs / "courses" / "old-session.html").read_text() == "rescued"

    def test_empty_recreated_dir_does_not_block_rescue(self, tmp_path, origin):
        """A background fetch's empty mkdir must not beat a populated parked cache."""
        home = tmp_path / "home"
        home.mkdir()
        run_hook(home, origin)
        docs = home / ".claude-code-docs"
        (docs / "cache").mkdir()  # empty — recreated by a racing background fetch
        orphan = home / ".claude-code-docs.new.4194301"
        (orphan / "cache").mkdir(parents=True)
        (orphan / "cache" / "page.md").write_text("full corpus")
        r = run_hook(home, origin)
        assert r.returncode == 0
        assert (docs / "cache" / "page.md").read_text() == "full corpus"
        assert not orphan.exists()

    def test_scaffold_only_recreated_cache_does_not_block_rescue(self, tmp_path, origin):
        """Issue #28 review: a racing sync child recreates cache/ with .meta/
        and .sync.lock/ scaffolding (ensure_dirs runs before the lock gate) —
        never with a bare empty dir. Scaffolding-only cache must still count
        as empty, or a populated parked corpus is silently discarded."""
        home = tmp_path / "home"
        home.mkdir()
        run_hook(home, origin)
        docs = home / ".claude-code-docs"
        (docs / "cache" / ".meta").mkdir(parents=True)  # ensure_dirs artifact
        (docs / "cache" / ".sync.lock").mkdir()
        (docs / "cache" / ".sync.lock" / "pid").write_text("4194302\n")
        orphan = home / ".claude-code-docs.new.4194301"
        (orphan / "cache").mkdir(parents=True)
        (orphan / "cache" / "page.md").write_text("full corpus")
        r = run_hook(home, origin)
        assert r.returncode == 0
        assert (docs / "cache" / "page.md").read_text() == "full corpus"
        assert not orphan.exists()

    def test_junk_budget_override_falls_back_to_default(self, tmp_path, origin):
        home = tmp_path / "home"
        home.mkdir()
        r = run_hook(home, origin, budget="40s")  # non-integer: must not break $((...))
        assert r.returncode == 0
        assert "installed" in context_of(r)

    def test_first_run_defers_during_active_heal(self, tmp_path, origin):
        """DOCS_DIR absent + fresh heal lock = another session mid-swap: a
        first-run clone into the gap would make the healer's rename nest."""
        home = tmp_path / "home"
        home.mkdir()
        (home / ".claude-code-docs.heal.lock").mkdir()
        r = run_hook(home, origin)
        assert r.returncode == 0
        assert "being repaired" in context_of(r)
        assert not (home / ".claude-code-docs").exists()  # no clone into the gap

    def test_heal_lock_defers_concurrent_repair(self, tmp_path, origin):
        home = tmp_path / "home"
        home.mkdir()
        run_hook(home, origin)
        docs = home / ".claude-code-docs"
        shutil.rmtree(docs / ".git")
        (docs / "paths_manifest.json").unlink()
        (home / ".claude-code-docs.heal.lock").mkdir()  # fresh: other session healing
        r = run_hook(home, origin)
        assert r.returncode == 0
        assert "another session" in context_of(r)
        assert not (docs / ".git").exists()  # untouched — deferred, not healed

    def test_rescue_never_overwrites_existing_data(self, tmp_path, origin):
        home = tmp_path / "home"
        home.mkdir()
        run_hook(home, origin)
        docs = home / ".claude-code-docs"
        (docs / "courses").mkdir()
        (docs / "courses" / "mine.html").write_text("current")
        orphan = home / ".claude-code-docs.old.4194302"
        (orphan / "courses").mkdir(parents=True)
        (orphan / "courses" / "stale.html").write_text("stale")
        r = run_hook(home, origin)
        assert r.returncode == 0
        assert (docs / "courses" / "mine.html").read_text() == "current"
        assert not (docs / "courses" / "stale.html").exists()
        assert not orphan.exists()
