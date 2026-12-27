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
import re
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

    @pytest.mark.parametrize("failed_step", ["fetch", "reset"])
    def test_failed_refresh_reports_unknown_freshness(self, tmp_path, origin, failed_step):
        home = tmp_path / "home"
        home.mkdir()
        run_hook(home, origin)
        manifest = home / ".claude-code-docs" / "paths_manifest.json"
        before = manifest.read_bytes()
        (origin / manifest.name).write_text(json.dumps({"pages": [{"id": "p1"}, {"id": "p2"}]}))
        _git("commit", "-qam", "two pages", cwd=origin)
        result = run_hook(home, origin, path=_git_logging_wrapper(tmp_path, fail_step=failed_step))
        assert result.returncode == 0
        message = context_of(result)
        assert "up-to-date" not in message and "updated" not in message, message
        assert f"git {failed_step}" in message and "local metadata" in message
        assert "freshness is unknown" in message.lower()
        assert manifest.read_bytes() == before
        calls = _git_calls(tmp_path)
        assert "fetch" in calls and "clone" not in calls
        assert ("reset" in calls) == (failed_step == "reset")
        assert "updated (2 pages indexed)" in context_of(run_hook(home, origin))

    def test_reclone_after_failed_fetch_restores_freshness(self, tmp_path, origin):
        home = tmp_path / "home"
        home.mkdir()
        run_hook(home, origin)
        manifest = home / ".claude-code-docs" / "paths_manifest.json"
        manifest.unlink()
        result = run_hook(home, origin, path=_git_logging_wrapper(tmp_path, fail_step="fetch"))
        calls = _git_calls(tmp_path)
        assert "reset" not in calls and "clone" in calls
        assert manifest.is_file() and result.returncode == 0
        assert "up-to-date" in context_of(result) or "updated" in context_of(result)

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
        assert "freshness is unknown" in context_of(r).lower()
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


def _tool_dir(tmp_path: Path, name: str, with_jq: bool) -> str:
    """A PATH dir of symlinks to the tools the hook runs, with or without jq."""
    d = tmp_path / name
    d.mkdir()
    tools = ["bash", "sh", "git", "find", "mkdir", "rmdir", "rm", "mv", "cat",
             "sleep", "timeout", "nohup", "kill", "env"]
    if with_jq:
        tools.append("jq")
    for tool in tools:
        src = shutil.which(tool)
        if src:
            (d / tool).symlink_to(src)
    assert (shutil.which("jq", path=str(d)) is not None) == with_jq
    return str(d)


def _make_home(tmp_path: Path, name: str) -> Path:
    home = tmp_path / "homes" / name
    try:
        home.mkdir(parents=True)
    except OSError as e:  # a filesystem that rejects control characters in names
        pytest.skip(f"cannot create {name!r}: {e}")
    return home


def _pasted_words(hint: str) -> list:
    """The words a POSIX shell sees when the hint is pasted."""
    r = subprocess.run(
        ["bash", "-c", 'set -f; eval "set -- $1"; printf "%s\\0" "$@"', "_", hint],
        capture_output=True, check=True,
    )
    return [w.decode("utf-8", "surrogateescape") for w in r.stdout.split(b"\0")[:-1]]


def _corrupt_install(home: Path, origin: Path) -> Path:
    run_hook(home, origin)
    docs = home / ".claude-code-docs"
    shutil.rmtree(docs / ".git")
    (docs / "paths_manifest.json").unlink()
    (docs / "courses").mkdir(exist_ok=True)
    (docs / "courses" / "c.html").write_text("course")
    return docs


UNUSUAL_HOMES = ["o'brien home", "tab\tdir", 'q"uote\\back', "dollar $HOME `x` *"]


class TestRecoveryHints:
    """The commands the hook tells the user to run must paste into a shell
    as-is, whatever the home path holds."""

    @pytest.mark.parametrize("name", UNUSUAL_HOMES)
    def test_clone_hint_pastes_into_home(self, tmp_path, origin, name):
        home = _make_home(tmp_path, name)
        fail_clone = TestFirstRunAndUpdate()._fake_git_clone(tmp_path, "none")
        r = run_hook(home, origin, path=fail_clone)
        ctx = context_of(r)
        assert ctx.startswith("Failed to clone Claude documentation. Run: "), ctx
        hint = ctx.split("Run: ", 1)[1]
        docs = home / ".claude-code-docs"
        assert _pasted_words(hint) == ["git", "clone", f"file://{origin}", str(docs)]
        env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
        pasted = subprocess.run(["bash", "-c", hint], env=env, capture_output=True, text=True)
        assert pasted.returncode == 0, pasted.stderr
        assert (docs / "paths_manifest.json").exists()

    @pytest.mark.parametrize("name", UNUSUAL_HOMES)
    def test_mv_hint_moves_the_docs_dir_aside(self, tmp_path, origin, name):
        home = _make_home(tmp_path, name)
        docs = _corrupt_install(home, origin)
        r = run_hook(home, tmp_path / "gone")
        ctx = context_of(r)
        assert "could not be repaired" in ctx, ctx
        hint = ctx.split("run: ", 1)[1]
        assert _pasted_words(hint) == ["mv", str(docs), f"{docs}.bak"]
        pasted = subprocess.run(["bash", "-c", hint], capture_output=True, text=True)
        assert pasted.returncode == 0, pasted.stderr
        assert not docs.exists()
        assert (home / ".claude-code-docs.bak" / "courses" / "c.html").read_text() == "course"

    def test_plain_paths_print_unquoted(self, tmp_path, origin):
        """A home path with nothing to quote prints exactly as before."""
        home = _make_home(tmp_path, "plain")
        fail_clone = TestFirstRunAndUpdate()._fake_git_clone(tmp_path, "none")
        ctx = context_of(run_hook(home, origin, path=fail_clone))
        assert ctx == (
            "Failed to clone Claude documentation. Run: "
            f"git clone file://{origin} {home}/.claude-code-docs"
        )


ALL_CONTROLS = "".join(chr(c) for c in range(1, 32)) + "\x7f"


class TestJsonWithoutJq:
    """Without jq the hook escapes the message itself (RFC 8259); its output
    must be the bytes jq would print, whatever the home path holds."""

    @pytest.mark.parametrize("name", [
        "a\\b", "tab\tdir", 'q"uote', "nl\ndir", f"ctl{ALL_CONTROLS}end",
        "Ana Lú  x", "plain",
    ])
    @pytest.mark.parametrize("state", ["first-run", "corrupt"])
    def test_fallback_output_matches_jq(self, tmp_path, origin, name, state):
        home = _make_home(tmp_path, name)
        if state == "corrupt":
            _corrupt_install(home, origin)
        gone = tmp_path / "gone"  # clone and repair both fail: HOME is in the message
        outputs = []
        for with_jq in (False, True):
            path = _tool_dir(tmp_path, f"bin-{with_jq}", with_jq)
            r = run_hook(home, gone, path=path)
            assert r.returncode == 0, r.stderr
            outputs.append(r.stdout)
        no_jq, with_jq_out = outputs
        assert no_jq == with_jq_out
        ctx = json.loads(no_jq)["hookSpecificOutput"]["additionalContext"]
        assert str(home) in ctx


def _git_logging_wrapper(tmp_path: Path, slow_clone: bool = False, fail_step: str = "") -> str:
    """A git that logs each subcommand; with slow_clone, a clone creates its
    directory at once and then waits 4s for the upstream, like a slow network."""
    real_git = shutil.which("git")
    fake = tmp_path / "logbin"
    fake.mkdir()
    log = tmp_path / "git.log"
    clone = (
        f'shift; exec "{real_git}" clone --upload-pack="sleep 4; {real_git} upload-pack" "$@"'
        if slow_clone else f'exec "{real_git}" "$@"'
    )
    (fake / "git").write_text(
        "#!/bin/bash\n"
        f'echo "$1" >> "{log}"\n'
        f'if [ "$1" = "{fail_step}" ]; then exit 128; fi\n'
        f'case "$1" in clone) {clone} ;; *) exec "{real_git}" "$@" ;; esac\n'
    )
    (fake / "git").chmod(0o755)
    return f"{fake}:{os.environ['PATH']}"


def _git_calls(tmp_path: Path) -> list:
    log = tmp_path / "git.log"
    return log.read_text().split() if log.exists() else []


def _hook_env(home: Path, origin: Path, path: str, budget="40"):
    return {
        **os.environ, "HOME": str(home), "PATH": path,
        "CLAUDE_DOCS_TEST": "1", "CLAUDE_DOCS_REPO_URL": f"file://{origin}",
        "CLAUDE_DOCS_HOOK_BUDGET": budget,
        "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
    }


INSTALLED_1 = "Claude documentation installed (1 pages indexed)."
NOT_FINISHED = (
    "Claude documentation install did not finish (another session may still be "
    "installing it); it will be completed on the next session start."
)


class TestFirstRunInstallLock:
    """A session that starts during another session's first-run clone waits
    for it: no fetch, reset or repair inside the unfinished clone."""

    def test_session_started_mid_clone_waits_for_it(self, tmp_path, origin):
        home = tmp_path / "home"
        home.mkdir()
        docs = home / ".claude-code-docs"
        path = _git_logging_wrapper(tmp_path, slow_clone=True)
        first = subprocess.Popen(
            ["bash", str(HOOK)], env=_hook_env(home, origin, path),
            stdout=subprocess.PIPE, text=True,
        )
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not (docs / ".git").exists():
            time.sleep(0.05)
        assert (docs / ".git").exists(), "the first clone never created its directory"
        assert not (docs / "paths_manifest.json").exists()
        second = subprocess.run(
            ["bash", str(HOOK)], env=_hook_env(home, origin, path),
            capture_output=True, text=True, timeout=60,
        )
        out, _ = first.communicate(timeout=60)
        assert json.loads(out)["hookSpecificOutput"]["additionalContext"].startswith(INSTALLED_1)
        assert context_of(second).startswith(INSTALLED_1), context_of(second)
        calls = _git_calls(tmp_path)
        assert "fetch" not in calls and "reset" not in calls, calls
        assert calls.count("clone") == 1, calls
        assert not (home / ".claude-code-docs.install.lock").exists()
        top = subprocess.run(["git", "-C", str(docs), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True).stdout.strip()
        assert Path(top).resolve() == docs.resolve()

    def test_first_run_waits_for_the_lock_holder(self, tmp_path, origin):
        """DOCS_DIR not created yet but the lock is taken: do not clone too."""
        home = tmp_path / "home"
        home.mkdir()
        docs = home / ".claude-code-docs"
        lock = home / ".claude-code-docs.install.lock"
        lock.mkdir()
        path = _git_logging_wrapper(tmp_path)
        sibling = subprocess.Popen(
            ["bash", "-c", f'sleep 3; git clone -q "file://{origin}" "{docs}"; rmdir "{lock}"'],
            env=_hook_env(home, origin, os.environ["PATH"]),
        )
        r = run_hook(home, origin, path=path)
        sibling.wait(timeout=30)
        assert context_of(r).startswith(INSTALLED_1), context_of(r)
        assert "clone" not in _git_calls(tmp_path)

    def test_lock_held_past_the_budget_reports_not_finished(self, tmp_path, origin):
        home = tmp_path / "home"
        home.mkdir()
        docs = home / ".claude-code-docs"
        subprocess.run(["git", "init", "-q", str(docs)], check=True)  # a clone in progress
        (home / ".claude-code-docs.install.lock").mkdir()
        path = _git_logging_wrapper(tmp_path)
        r = run_hook(home, origin, budget="3", path=path)
        assert r.returncode == 0
        assert context_of(r) == NOT_FINISHED
        assert _git_calls(tmp_path) == []
        assert not (docs / "paths_manifest.json").exists()  # left alone, not repaired

    def test_stale_lock_is_ignored_and_removed(self, tmp_path, origin):
        """A lock older than the whole hook budget belongs to a session that died."""
        home = tmp_path / "home"
        home.mkdir()
        run_hook(home, origin)
        lock = home / ".claude-code-docs.install.lock"
        lock.mkdir()
        old = time.time() - 3600
        os.utime(lock, (old, old))
        r = run_hook(home, origin)
        assert "up-to-date" in context_of(r), context_of(r)
        assert not lock.exists()

    def test_first_run_takes_over_a_stale_lock(self, tmp_path, origin):
        home = tmp_path / "home"
        home.mkdir()
        lock = home / ".claude-code-docs.install.lock"
        lock.mkdir()
        old = time.time() - 3600
        os.utime(lock, (old, old))
        r = run_hook(home, origin)
        assert context_of(r).startswith(INSTALLED_1), context_of(r)
        assert not lock.exists()

    @pytest.mark.parametrize("sibling", ["none", "hangs"])
    def test_lock_released_when_the_clone_fails(self, tmp_path, origin, sibling):
        home = tmp_path / "home"
        home.mkdir()
        path = TestFirstRunAndUpdate()._fake_git_clone(tmp_path, sibling)
        run_hook(home, origin, budget="3", path=path)
        assert not (home / ".claude-code-docs.install.lock").exists()

    def test_half_written_manifest_is_not_counted(self, tmp_path, origin):
        """A sibling's checkout can be caught mid-write: wait for a manifest
        that parses instead of reporting '? pages indexed'."""
        home = tmp_path / "home"
        home.mkdir()
        real_git = shutil.which("git")
        fake = tmp_path / "bin"
        fake.mkdir()
        (fake / "git").write_text(
            "#!/bin/bash\n"
            'case "$1" in clone)\n'
            '  target="${@: -1}"; mkdir -p "$target"\n'
            "  printf '%s' '{\"pages\":[{\"id\"' > \"$target/paths_manifest.json\"\n"
            "  (sleep 1; printf '%s' '{\"pages\":[{\"id\":\"p1\"},{\"id\":\"p2\"}]}'"
            ' > "$target/paths_manifest.json") >/dev/null 2>&1 & disown\n'
            "  exit 128 ;;\n"
            f'  *) exec "{real_git}" "$@" ;;\n'
            "esac\n"
        )
        (fake / "git").chmod(0o755)
        r = run_hook(home, origin, path=f"{fake}:{os.environ['PATH']}")
        ctx = context_of(r)
        assert ctx.startswith("Claude documentation installed (2 pages indexed)."), ctx

    def test_empty_manifest_from_a_killed_clone_is_not_installed(self, tmp_path, origin):
        """jq 1.6 accepts an empty file under -e, so a clone killed before git
        cleaned up was reported as installed with a blank page count."""
        home = tmp_path / "home"
        home.mkdir()
        real_git = shutil.which("git")
        fake = tmp_path / "bin"
        fake.mkdir()
        (fake / "git").write_text(
            "#!/bin/bash\n"
            'case "$1" in clone)\n'
            '  target="${@: -1}"; mkdir -p "$target/.git"; : > "$target/paths_manifest.json"; exit 137 ;;\n'
            f'  *) exec "{real_git}" "$@" ;;\n'
            "esac\n"
        )
        (fake / "git").chmod(0o755)
        r = run_hook(home, origin, budget="3", path=f"{fake}:{os.environ['PATH']}")
        assert r.returncode == 0
        assert context_of(r) == NOT_FINISHED

    def test_two_sessions_reaping_a_stale_lock_clone_once(self, tmp_path, origin):
        """A session that judged the lock stale must not remove the fresh lock a
        sibling took after that judgement. The find wrapper answers at call time
        and returns late, so each session acts on its answer a second apart; the
        first clone holds the lock about 5 s past the second session's mkdir."""
        home = tmp_path / "home"
        home.mkdir()
        lock = home / ".claude-code-docs.install.lock"
        lock.mkdir()
        old = time.time() - 600
        os.utime(lock, (old, old))
        bindir = tmp_path / "racebin"
        bindir.mkdir()
        log = tmp_path / "clones.log"
        (bindir / "find").write_text(
            "#!/bin/bash\n"
            f'out=$("{shutil.which("find")}" "$@"); rc=$?\n'
            'case "$*" in *install.lock*) sleep "$FIND_DELAY" ;; esac\n'
            '[ -n "$out" ] && printf \'%s\\n\' "$out"; exit $rc\n'
        )
        (bindir / "git").write_text(
            "#!/bin/bash\n"
            f'[ "$1" = clone ] && {{ echo clone >> "{log}"; sleep 9; }}\n'
            f'exec "{shutil.which("git")}" "$@"\n'
        )
        for tool in ("find", "git"):
            (bindir / tool).chmod(0o755)
        path = f"{bindir}:{os.environ['PATH']}"
        sessions = [
            subprocess.Popen(["bash", str(HOOK)], env={**_hook_env(home, origin, path), "FIND_DELAY": delay},
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            for delay in ("1", "2")
        ]
        outs = [s.communicate(timeout=90)[0] for s in sessions]
        assert log.read_text().split() == ["clone"]
        for out in outs:
            ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
            assert ctx.startswith(INSTALLED_1), ctx


REPAIRING = "Claude docs installation needs repair; another session is already repairing it."


class TestHealLock:
    """The repair lock: a stale one is reaped and the repair runs, and of two
    sessions that both judged it stale, only one repairs."""

    @staticmethod
    def _broken_clone_with_stale_lock(tmp_path, origin):
        home = tmp_path / "home"
        home.mkdir()
        run_hook(home, origin)
        docs = TestSelfHealSwap()._corrupt(home)
        lock = home / ".claude-code-docs.heal.lock"
        lock.mkdir()
        old = time.time() - 600
        os.utime(lock, (old, old))
        return home, docs, lock

    @staticmethod
    def _assert_healed(docs):
        top = _git_out("rev-parse", "--show-toplevel", cwd=docs)
        assert Path(top).resolve() == docs.resolve()
        assert (docs / "paths_manifest.json").exists()
        assert (docs / "courses" / "c.html").read_text() == "course"
        assert (docs / "cache" / "page.md").read_text() == "cached"

    def test_stale_lock_is_reaped_and_the_repair_runs(self, tmp_path, origin):
        home, docs, lock = self._broken_clone_with_stale_lock(tmp_path, origin)
        r = run_hook(home, origin)
        assert context_of(r).startswith("Claude docs updated (1 pages indexed)."), context_of(r)
        assert not lock.exists()
        self._assert_healed(docs)

    def test_two_sessions_reaping_a_stale_lock_repair_once(self, tmp_path, origin):
        """A session that judged the lock stale must not remove a sibling's fresh lock;
        the find wrapper answers at call time and returns a second or two late."""
        home, docs, lock = self._broken_clone_with_stale_lock(tmp_path, origin)
        bindir = tmp_path / "racebin"
        bindir.mkdir()
        log = tmp_path / "clones.log"
        (bindir / "find").write_text(
            "#!/bin/bash\n"
            f'out=$("{shutil.which("find")}" "$@"); rc=$?\n'
            'case "$*" in *heal.lock*) sleep "$FIND_DELAY" ;; esac\n'
            '[ -n "$out" ] && printf \'%s\\n\' "$out"; exit $rc\n'
        )
        (bindir / "git").write_text(
            "#!/bin/bash\n"
            f'[ "$1" = clone ] && {{ echo clone >> "{log}"; sleep 9; }}\n'
            f'exec "{shutil.which("git")}" "$@"\n'
        )
        for tool in ("find", "git"):
            (bindir / tool).chmod(0o755)
        path = f"{bindir}:{os.environ['PATH']}"
        sessions = [
            subprocess.Popen(["bash", str(HOOK)], env={**_hook_env(home, origin, path), "FIND_DELAY": delay},
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            for delay in ("1", "2")
        ]
        outs = [s.communicate(timeout=90)[0] for s in sessions]
        assert log.read_text().split() == ["clone"]
        contexts = sorted(json.loads(out)["hookSpecificOutput"]["additionalContext"] for out in outs)
        assert contexts[0].startswith(REPAIRING), contexts
        assert contexts[1].startswith("Claude docs updated (1 pages indexed)."), contexts
        assert not lock.exists()
        self._assert_healed(docs)


def test_only_the_reaper_and_the_holder_remove_the_heal_lock():
    """The repair block's reap runs after the orphan prune has reaped a stale
    lock in the same process, so no race test reaches it: pin it here."""
    lines = [line.strip() for line in HOOK.read_text().splitlines()]
    removals = [line for line in lines
                if re.search(r"\brm(dir)?\b", line) and re.search(r"heal\.lock|HEAL_LOCK", line)]
    assert removals == [], removals
    releases = [line for line in lines
                if re.search(r"release_hook_lock\b", line) and re.search(r"heal\.lock|HEAL_LOCK", line)]
    assert releases == ["trap 'release_hook_lock \"$HEAL_LOCK\"' EXIT"], releases
    reaps = [line for line in lines if re.match(r'clear_stale_lock "\$(DOCS_DIR\.heal\.lock|HEAL_LOCK)"$', line)]
    assert len(reaps) == 2, reaps


def _git_out(*args, cwd) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
        env={**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"},
    ).stdout.strip()


@pytest.fixture()
def dotfiles_home(tmp_path):
    """HOME is a git repo with its own origin and an uncommitted edit."""
    dot_origin, work, home = tmp_path / "dot-origin.git", tmp_path / "dot-work", tmp_path / "home"
    _git("init", "-q", "--bare", "-b", "main", str(dot_origin), cwd=tmp_path)
    _git("init", "-q", "-b", "main", str(work), cwd=tmp_path)
    (work / ".bashrc").write_text('alias ll="ls -l"  # from origin\n')
    _git("add", ".bashrc", cwd=work)
    _git("commit", "-qm", "origin", cwd=work)
    _git("push", "-q", str(dot_origin), "main", cwd=work)
    home.mkdir()
    _git("init", "-q", "-b", "main", cwd=home)
    (home / ".bashrc").write_text("export EDITOR=vi\n")
    _git("add", ".bashrc", cwd=home)
    _git("commit", "-qm", "home", cwd=home)
    _git("remote", "add", "origin", str(dot_origin), cwd=home)
    with (home / ".bashrc").open("a") as f:
        f.write("export PAGER=less\n")
    return home


def _home_repo_state(home: Path):
    return (_git_out("rev-parse", "HEAD", cwd=home), _git_out("status", "--porcelain", cwd=home),
            (home / ".bashrc").read_bytes())


class TestRepoEnvVars:
    """An exported GIT_DIR or GIT_WORK_TREE must not redirect the hook's git
    commands to another repository, such as a dotfiles HOME."""

    def _run(self, tmp_path, home, origin, var, value):
        env = _hook_env(home, origin, os.environ["PATH"])
        env[var] = value
        return subprocess.run(["bash", str(HOOK)], env=env, cwd=tmp_path,
                              capture_output=True, text=True, timeout=120)

    @pytest.mark.parametrize("var,docs_state", [
        ("GIT_DIR", "healthy"), ("GIT_DIR", "no-git"), ("GIT_WORK_TREE", "no-git"),
    ])
    def test_update_never_touches_the_repo_the_variable_names(
            self, tmp_path, origin, dotfiles_home, var, docs_state):
        home = dotfiles_home
        docs = home / ".claude-code-docs"
        _git("clone", "-q", f"file://{origin}", str(docs), cwd=tmp_path)
        if docs_state == "no-git":
            shutil.rmtree(docs / ".git")
        (docs / "courses").mkdir()
        (docs / "courses" / "c.html").write_text("course")
        (origin / "paths_manifest.json").write_text(json.dumps({"pages": [{"id": "p1"}, {"id": "p2"}]}))
        _git("commit", "-qam", "two pages", cwd=origin)
        before = _home_repo_state(home)
        value = str(home / ".git") if var == "GIT_DIR" else str(docs)
        r = self._run(tmp_path, home, origin, var, value)
        assert r.returncode == 0, r.stderr
        assert _home_repo_state(home) == before
        assert context_of(r).startswith("Claude docs updated (2 pages indexed)."), context_of(r)
        assert Path(_git_out("rev-parse", "--show-toplevel", cwd=docs)).resolve() == docs.resolve()
        assert _git_out("rev-parse", "HEAD", cwd=docs) == _git_out("rev-parse", "HEAD", cwd=origin)
        assert (docs / "courses" / "c.html").read_text() == "course"

    def test_first_run_clone_checks_out_into_the_docs_dir(self, tmp_path, origin):
        home = tmp_path / "home"
        home.mkdir()
        docs = home / ".claude-code-docs"
        elsewhere = tmp_path / "elsewhere"
        r = self._run(tmp_path, home, origin, "GIT_WORK_TREE", str(elsewhere))
        assert r.returncode == 0, r.stderr
        assert context_of(r).startswith(INSTALLED_1), context_of(r)
        assert (docs / "paths_manifest.json").exists()
        assert Path(_git_out("rev-parse", "--show-toplevel", cwd=docs)).resolve() == docs.resolve()
        assert not elsewhere.exists()

    @staticmethod
    def _env_config(env, *pairs):
        env["GIT_CONFIG_COUNT"] = str(len(pairs))
        for i, (key, value) in enumerate(pairs):
            env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"] = key, value
        return env

    @pytest.mark.parametrize("stage", ["first-run", "update"])
    def test_git_config_from_the_environment_still_applies(self, tmp_path, origin, stage):
        """A url.insteadOf mirror set through GIT_CONFIG_COUNT is user config, not
        a repository location: clearing it cut users off from their mirror."""
        home = tmp_path / "home"
        home.mkdir()
        docs = home / ".claude-code-docs"
        unreachable = "file:///nonexistent/upstream"
        if stage == "update":
            _git("clone", "-q", f"file://{origin}", str(docs), cwd=tmp_path)
            _git("remote", "set-url", "origin", unreachable, cwd=docs)
            (origin / "paths_manifest.json").write_text(json.dumps({"pages": [{"id": "p1"}, {"id": "p2"}]}))
            _git("commit", "-qam", "two pages", cwd=origin)
        env = self._env_config(_hook_env(home, origin, os.environ["PATH"]),
                               (f"url.file://{origin}.insteadOf", unreachable))
        env["CLAUDE_DOCS_REPO_URL"] = unreachable
        r = subprocess.run(["bash", str(HOOK)], env=env, cwd=tmp_path,
                           capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stderr
        expected = INSTALLED_1 if stage == "first-run" else "Claude docs updated (2 pages indexed)."
        assert context_of(r).startswith(expected), context_of(r)
        assert _git_out("rev-parse", "HEAD", cwd=docs) == _git_out("rev-parse", "HEAD", cwd=origin)

    def test_core_worktree_from_the_environment_does_not_move_the_update(self, tmp_path, origin):
        home = tmp_path / "home"
        home.mkdir()
        docs = home / ".claude-code-docs"
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        _git("clone", "-q", f"file://{origin}", str(docs), cwd=tmp_path)
        (origin / "paths_manifest.json").write_text(json.dumps({"pages": [{"id": "p1"}, {"id": "p2"}]}))
        _git("commit", "-qam", "two pages", cwd=origin)
        env = self._env_config(_hook_env(home, origin, os.environ["PATH"]),
                               ("core.worktree", str(elsewhere)))
        r = subprocess.run(["bash", str(HOOK)], env=env, cwd=tmp_path,
                           capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stderr
        assert context_of(r).startswith("Claude docs updated (2 pages indexed)."), context_of(r)
        assert list(elsewhere.iterdir()) == []
        assert json.loads((docs / "paths_manifest.json").read_text())["pages"][1] == {"id": "p2"}


def test_repo_env_loop_is_identical_in_the_hook_and_install_sh():
    install = HOOK.parent.parent.parent / "install.sh"
    loops = [next(line.strip() for line in path.read_text().splitlines() if "--local-env-vars" in line)
             for path in (HOOK, install)]
    assert loops[0] == loops[1], loops
    assert "grep -v '^GIT_CONFIG'" in loops[0]
