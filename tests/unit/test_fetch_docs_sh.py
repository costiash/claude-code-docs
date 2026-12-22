"""Contract tests for plugin/scripts/fetch-docs.sh using a fake curl on PATH (offline)."""

import base64
import gzip
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

FETCH = Path(__file__).parent.parent.parent / "plugin" / "scripts" / "fetch-docs.sh"

pytestmark = pytest.mark.skipif(
    not shutil.which("jq") or not shutil.which("bash"),
    reason="requires jq + bash",
)


def sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


# filename -> (md_url, content)  — all allowed hosts.
PAGES = {
    "claude-code__hooks.md": ("https://code.claude.com/docs/en/hooks.md", "# Hooks\n\ncontent about hooks\n"),
    "docs__en__api__messages.md": ("https://platform.claude.com/docs/en/api/messages.md", "# Messages\n\napi content\n"),
    "changelog.md": ("https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md", "# Changelog\n\nchanges\n"),
}
# A page whose manifest sha256 is deliberately WRONG (hash-mismatch / stale test).
# Its body has at least 50 non-blank bytes, so the download checks keep it.
STALE = ("docs__en__stale.md", "https://platform.claude.com/docs/en/stale.md",
         "# Stale\n\nlive content that changed upstream after the manifest was built\n")
# A page on a disallowed host (allowlist test only).
EVIL = ("evil.md", "https://evil.example.com/docs/en/evil.md", "# Evil\n")
# A page on an ALLOWED host but with an insecure http:// scheme (https-only guard test).
INSECURE = ("insecure.md", "http://code.claude.com/docs/en/insecure.md", "# Insecure\n")
# A raw-github URL a naive prefix-glob ALLOWS (curl squashes the ../ before sending) but
# the exact-match pin must refuse — the traversal bypass that fetched a third-party repo.
RAWEVIL = ("rawevil.md", "https://raw.githubusercontent.com/anthropics/claude-code/../../attacker/evil/main/x.md", "# RawEvil\n")

FAKE_CURL = r'''#!/usr/bin/env python3
import base64, sys, os, json, time
# Deterministic hold-open: block while the sentinel file exists (lock tests).
_blk = os.environ.get("CURL_BLOCK_FILE", "")
while _blk and os.path.exists(_blk):
    time.sleep(0.02)
args = sys.argv[1:]
out = None; url = None; wfmt = None
i = 0
while i < len(args):
    a = args[i]
    if a in ("-o", "-w", "--max-time", "--max-redirs", "--proto", "--proto-redir"):
        if a == "-o":
            out = args[i + 1]
        if a == "-w":
            wfmt = args[i + 1]
        i += 2; continue
    if a.startswith("-"):
        i += 1; continue
    url = a; i += 1

if os.environ.get("CURL_LOG"):
    with open(os.environ["CURL_LOG"], "a") as log:
        log.write(url + "\t" + " ".join(a for a in args if a != url) + "\n")
# Exit statuses of the real curl under -f --max-redirs 0.
if url and url in os.environ.get("CURL_REDIRECT", "").split(","):
    sys.exit(47)  # a 3xx, refused by --max-redirs 0
if url and url in os.environ.get("CURL_HTTP_ERROR", "").split(","):
    sys.exit(22)  # HTTP status >= 400
if os.environ.get("CURL_OFFLINE"):
    sys.exit(6)  # could not resolve host
if url and url == os.environ.get("CURL_KILL_PARENT"):
    import signal
    os.kill(os.getppid(), signal.SIGKILL)  # the fetch child dies mid-fetch
    sys.exit(0)
if url and url in os.environ.get("CURL_SLOW", "").split(","):
    time.sleep(1)

cmap = json.load(open(os.environ["CONTENT_MAP"]))
fail_once = os.environ.get("CURL_FAIL_ONCE", "")
if url and url in fail_once.split(","):
    marker = os.path.join(os.environ["FAIL_DIR"], url.replace("/", "_"))
    if not os.path.exists(marker):
        open(marker, "w").close()
        sys.exit(7)

b64 = json.load(open(os.environ["CONTENT_B64"])) if os.environ.get("CONTENT_B64") else {}
if url in b64:
    content = base64.b64decode(b64[url])
elif url in cmap:
    content = cmap[url].encode()
else:
    sys.exit(22)  # 404
status = json.loads(os.environ.get("CURL_STATUS") or "{}").get(url, 200)
if status >= 400:
    sys.exit(22)  # -f
ctypes = json.loads(os.environ.get("CURL_CTYPE") or "{}")
if url in ctypes:
    ctype = ctypes[url] or ""  # null: the response has no Content-Type
elif url.endswith("/CHANGELOG.md"):
    ctype = "text/plain; charset=utf-8"
elif url.endswith(".xml"):
    ctype = "text/xml"
else:
    ctype = "text/markdown; charset=utf-8"
if not out:
    sys.stdout.buffer.write(content)
elif url not in os.environ.get("CURL_NO_FILE", "").split(","):
    open(out, "wb").write(content)
if wfmt:
    sys.stdout.write(f"{status}\t{ctype}")
sys.exit(0)
'''


def _entry(filename, url, content, manifest_sha=None, category="claude_code"):
    return {"id": filename[:-3].replace("__", "/"), "filename": filename, "url": url[:-3],
            "md_url": url, "title": filename, "category": category,
            "sha256": manifest_sha if manifest_sha is not None else sha(content),
            "lastmod": None, "fetch_status": "ok"}


@pytest.fixture
def harness(tmp_path):
    clone = tmp_path / "clone"; clone.mkdir()
    cache = tmp_path / "cache"
    faildir = tmp_path / "fail"; faildir.mkdir()

    pages = [_entry(fn, url, c) for fn, (url, c) in PAGES.items()]
    content_map = {url: c for _, (url, c) in PAGES.items()}
    # stale page: manifest sha != content sha
    sfn, surl, sc = STALE
    pages.append(_entry(sfn, surl, sc, manifest_sha="0" * 64, category="core_documentation"))
    content_map[surl] = sc
    # evil content available too (used only when a test adds the evil page to the manifest)
    content_map[EVIL[1]] = EVIL[2]
    # insecure http page available too — the guard must block BEFORE curl is ever reached
    content_map[INSECURE[1]] = INSECURE[2]
    # non-anthropic raw-github page available too (the raw-github pin must block it)
    content_map[RAWEVIL[1]] = RAWEVIL[2]

    manifest_path = clone / "paths_manifest.json"
    manifest_path.write_text(json.dumps({"schema_version": 2, "pages": pages}))

    bindir = tmp_path / "bin"; bindir.mkdir()
    (bindir / "curl").write_text(FAKE_CURL)
    (bindir / "curl").chmod(0o755)
    cmap_file = tmp_path / "content_map.json"
    cmap_file.write_text(json.dumps(content_map))
    b64_file = tmp_path / "content_b64.json"
    b64_file.write_text("{}")

    env = os.environ.copy()
    for name in ("CURL_STATUS", "CURL_CTYPE", "CURL_NO_FILE", "CURL_LOG", "FETCH_DOCS_GEN"):
        env.pop(name, None)
    env["PATH"] = f"{bindir}{os.pathsep}{env['PATH']}"
    env["CLAUDE_DOCS_MANIFEST"] = str(manifest_path)
    env["CLAUDE_DOCS_CACHE_DIR"] = str(cache)
    env["CONTENT_MAP"] = str(cmap_file)
    env["CONTENT_B64"] = str(b64_file)
    env["FAIL_DIR"] = str(faildir)
    # No sitemap request unless a test asks for one (TestSitemapProbe).
    env["CLAUDE_DOCS_SITEMAP_MINUTES"] = "0"
    return env, cache, manifest_path


def run(env, *args):
    return subprocess.run([str(FETCH), *args], env=env, capture_output=True, text=True)


def add_evil(manifest_path):
    data = json.loads(manifest_path.read_text())
    data["pages"].append(_entry(EVIL[0], EVIL[1], EVIL[2], category="core_documentation"))
    manifest_path.write_text(json.dumps(data))


def add_insecure(manifest_path):
    data = json.loads(manifest_path.read_text())
    data["pages"].append(_entry(INSECURE[0], INSECURE[1], INSECURE[2], category="core_documentation"))
    manifest_path.write_text(json.dumps(data))


def add_rawevil(manifest_path):
    data = json.loads(manifest_path.read_text())
    data["pages"].append(_entry(RAWEVIL[0], RAWEVIL[1], RAWEVIL[2], category="core_documentation"))
    manifest_path.write_text(json.dumps(data))


class TestSync:
    def test_fresh_sync_fetches_all_syncable(self, harness):
        env, cache, _ = harness
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        for fn in list(PAGES) + [STALE[0]]:
            assert (cache / fn).exists(), fn

    def test_second_sync_is_noop(self, harness):
        env, cache, _ = harness
        run(env, "sync")
        r = run(env, "sync")
        assert r.returncode == 0
        assert "0 fetches" in r.stdout or "up to date" in r.stdout, r.stdout

    def test_hash_mismatch_marks_stale_not_failure(self, harness):
        env, cache, _ = harness
        run(env, "sync")
        meta = json.loads((cache / ".meta" / "docs__en__stale.md.json").read_text())
        assert meta["stale_manifest"] is True
        assert (cache / "docs__en__stale.md").exists()

    def test_stale_page_not_refetched_next_sync(self, harness):
        env, cache, _ = harness
        run(env, "sync")
        r = run(env, "sync")  # stale page must NOT re-fetch (synced against same manifest sha)
        assert "0 fetches" in r.stdout or "up to date" in r.stdout, r.stdout

    def test_good_page_not_stale(self, harness):
        env, cache, _ = harness
        run(env, "sync")
        meta = json.loads((cache / ".meta" / "claude-code__hooks.md.json").read_text())
        assert meta["stale_manifest"] is False

    @pytest.mark.parametrize("name", ["ca\tche", "ca che", "ca'che"])
    def test_cache_path_characters_keep_pages_cached(self, harness, tmp_path, name):
        # A tab in the path once shifted the sidecar rows, so every sync refetched everything.
        env, _, _ = harness
        env = dict(env, CLAUDE_DOCS_CACHE_DIR=str(tmp_path / name))
        assert "(4/4 fetched)" in run(env, "sync").stdout
        r = run(env, "sync")
        assert "up to date" in r.stdout, r.stdout + r.stderr
        r = run(env, "status")
        assert r.returncode == 0, r.stdout
        assert status_counts(r.stdout)["cached"] == 4


class TestSyncLock:
    """Issue #28: cmd_sync must lock (every caller), reap only dead owners,
    and never remove a lock it no longer owns (the EXIT-trap cascade)."""

    @staticmethod
    def lock_dir(cache: Path) -> Path:
        return cache / ".sync.lock"

    def make_lock(self, cache: Path, pid=None, age_secs=0):
        cache.mkdir(parents=True, exist_ok=True)
        lock = self.lock_dir(cache)
        lock.mkdir()
        if pid is not None:
            (lock / "pid").write_text(f"{pid}\n")
        if age_secs:
            old = time.time() - age_secs
            os.utime(lock, (old, old))
        return lock

    def test_sync_defers_when_lock_held_by_live_process(self, harness):
        env, cache, _ = harness
        self.make_lock(cache, pid=os.getpid())  # pytest itself: definitely alive
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        assert "already running" in r.stdout, r.stdout
        assert not list(cache.glob("*.md"))  # nothing fetched
        assert self.lock_dir(cache).is_dir()  # foreign lock untouched

    def test_sync_defers_on_fresh_pidless_lock(self, harness):
        # A pidless lock can be an owner inside its mkdir->pid-write window:
        # fresh means live, do not reap.
        env, cache, _ = harness
        self.make_lock(cache)
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        assert "already running" in r.stdout, r.stdout
        assert not list(cache.glob("*.md"))
        assert self.lock_dir(cache).is_dir()

    def test_sync_reaps_dead_owner_lock(self, harness):
        env, cache, _ = harness
        p = subprocess.Popen(["true"], stdout=subprocess.DEVNULL)
        p.wait()  # reaped: kill -0 on this pid now fails
        self.make_lock(cache, pid=p.pid)
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        for fn in list(PAGES) + [STALE[0]]:
            assert (cache / fn).exists(), fn
        assert not self.lock_dir(cache).exists()  # released its own lock

    def test_sync_reaps_ancient_lock_despite_live_pid(self, harness):
        # Recycled-PID backstop: a live sync refreshes the lock mtime per
        # fetched page, so a lock untouched for 30+ minutes belongs to no live
        # sync even when kill -0 says otherwise.
        env, cache, _ = harness
        self.make_lock(cache, pid=os.getpid(), age_secs=3600)
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        for fn in list(PAGES) + [STALE[0]]:
            assert (cache / fn).exists(), fn
        assert not self.lock_dir(cache).exists()

    def test_sync_reaps_stale_plain_file_at_lock_path(self, harness):
        # Poison-file regression: a heartbeat racing a lock removal can leave
        # a plain FILE at the lock path. Treating non-dir as "vanished"
        # forever would silently disable sync permanently — a stale file must
        # be reaped like any stale lock.
        env, cache, _ = harness
        cache.mkdir(parents=True, exist_ok=True)
        poison = self.lock_dir(cache)
        poison.write_text("")
        old = time.time() - 7200
        os.utime(poison, (old, old))
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        for fn in list(PAGES) + [STALE[0]]:
            assert (cache / fn).exists(), fn
        assert not poison.exists()

    def test_sync_defers_on_fresh_plain_file_at_lock_path(self, harness):
        # Fresh non-dir obstruction: same grace as a fresh pidless lock.
        env, cache, _ = harness
        cache.mkdir(parents=True, exist_ok=True)
        poison = self.lock_dir(cache)
        poison.write_text("")
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        assert "already running" in r.stdout, r.stdout
        assert not list(cache.glob("*.md"))
        assert poison.exists()

    def test_sync_removes_own_lock_on_completion(self, harness):
        env, cache, _ = harness
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        assert not self.lock_dir(cache).exists()

    def test_concurrent_syncs_exactly_one_wins(self, harness):
        # Two real cmd_sync invocations racing the actual mkdir gate (not a
        # fabricated lock): the winner holds through a sentinel-blocked fetch
        # while the loser defers against the live lock; the winner completes.
        env, cache, manifest_path = harness
        env = dict(env)
        block = manifest_path.parent / "curl.block2"
        block.write_text("")
        env["CURL_BLOCK_FILE"] = str(block)
        a = subprocess.Popen([str(FETCH), "sync"], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             text=True)
        lock = self.lock_dir(cache)
        deadline = time.time() + 10
        while time.time() < deadline and not (lock / "pid").exists():
            time.sleep(0.02)
        assert (lock / "pid").exists(), "winner never took the lock"
        rb = run(env, "sync")  # loser: real acquire path against the live winner
        assert rb.returncode == 0
        assert "already running" in rb.stdout, rb.stdout
        block.unlink()
        out, _ = a.communicate(timeout=60)
        assert a.returncode == 0
        assert "sync complete" in out, out
        for fn in list(PAGES) + [STALE[0]]:
            assert (cache / fn).exists(), fn
        assert not lock.exists()

    def test_pid_write_failure_reports_distinct_error(self, harness):
        # Disk-full backout must not masquerade as lock contention: umask 0777
        # makes mkdir create the lock dir unwritable, so the pid write fails
        # and the acquire backs out — the message must say so, not "another
        # sync is already running", and the exit code must be nonzero.
        env, cache, _ = harness
        cache.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(
            ["bash", "-c", f'umask 0777; exec "{FETCH}" sync'],
            env=env, capture_output=True, text=True,
        )
        # ensure_dirs ran under umask 0777: reopen the 000-perm .meta so
        # pytest's tmpdir teardown can remove it (same BSD/GNU rm issue).
        meta = cache / ".meta"
        if meta.exists():
            meta.chmod(0o700)
        assert r.returncode != 0
        assert "already running" not in r.stdout + r.stderr
        assert "sync-lock ownership" in r.stderr, r.stderr
        assert not self.lock_dir(cache).exists()  # backed out cleanly

    def test_fetch_line_child_does_not_release_parent_lock(self, harness):
        # The sync job pool re-invokes self as __fetch_line children; they
        # never install the release trap, so a child exiting must leave the
        # parent's lock alone — load-bearing for the cascade fix.
        env, cache, _ = harness
        lock = self.make_lock(cache, pid=os.getpid())
        url, content = PAGES["claude-code__hooks.md"]
        line = f"claude-code__hooks.md\t{url}\t{sha(content)}"
        r = run(env, "__fetch_line", line)
        assert r.returncode == 0, r.stderr
        assert (cache / "claude-code__hooks.md").exists()
        assert lock.is_dir() and (lock / "pid").exists()

    def test_finishing_sync_leaves_stolen_lock_alone(self, harness):
        # The #28 cascade: sync A's EXIT trap must not rmdir a lock that was
        # (wrongly or rightly) reaped and re-acquired by a successor. The
        # fake curl blocks on a sentinel file, so the steal happens inside a
        # deterministically held-open window (no sleeps, no timing).
        env, cache, manifest_path = harness
        env = dict(env)
        block = manifest_path.parent / "curl.block"
        block.write_text("")
        env["CURL_BLOCK_FILE"] = str(block)
        a = subprocess.Popen([str(FETCH), "sync"], env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        lock = self.lock_dir(cache)
        deadline = time.time() + 10
        while time.time() < deadline and not (lock / "pid").exists():
            time.sleep(0.02)
        assert (lock / "pid").exists(), "sync A never took the lock"
        # Steal the lock mid-sync (simulates the mtime reaper of a second session).
        shutil.rmtree(lock)
        self.make_lock(cache, pid=os.getpid())
        block.unlink()  # release the held-open fetches; A finishes
        a.wait(timeout=60)
        assert lock.is_dir(), "finishing sync removed a lock it no longer owns"
        assert (lock / "pid").read_text().strip() == str(os.getpid())


class TestGet:
    def test_get_by_filename(self, harness):
        env, cache, _ = harness
        r = run(env, "get", "claude-code__hooks.md")
        assert r.returncode == 0, r.stderr
        assert (cache / "claude-code__hooks.md").exists()

    def test_get_by_id(self, harness):
        env, cache, _ = harness
        r = run(env, "get", "claude-code/hooks")
        assert r.returncode == 0, r.stderr
        assert (cache / "claude-code__hooks.md").exists()

    def test_get_unknown_key_exits_1(self, harness, tmp_path):
        env, cache, _ = harness
        log = tmp_path / "curl.log"
        r = run(dict(env, CURL_LOG=str(log)), "get", "claude-code/no-such-page")
        assert r.returncode == 1
        assert "no manifest entry for 'claude-code/no-such-page'" in r.stderr
        assert not log.exists()

    def test_get_disallowed_host_refused(self, harness):
        env, cache, manifest_path = harness
        add_evil(manifest_path)
        r = run(env, "get", "evil.md")
        assert r.returncode != 0
        assert "disallowed host" in r.stderr
        assert not (cache / "evil.md").exists()

    def test_get_non_https_refused(self, harness):
        env, cache, manifest_path = harness
        add_insecure(manifest_path)
        r = run(env, "get", "insecure.md")
        assert r.returncode != 0
        assert "non-https" in r.stderr
        assert not (cache / "insecure.md").exists()

    def test_get_non_changelog_rawgithub_refused(self, harness):
        # raw.githubusercontent.com serves exactly one file to the client (the anthropics
        # changelog); a ../ traversal URL that a prefix glob would allow must be refused.
        env, cache, manifest_path = harness
        add_rawevil(manifest_path)
        r = run(env, "get", "rawevil.md")
        assert r.returncode != 0
        assert "non-changelog raw.githubusercontent.com" in r.stderr
        assert not (cache / "rawevil.md").exists()


class TestRetry:
    def test_retry_once_then_succeeds(self, harness):
        env, cache, _ = harness
        env = dict(env)
        env["CURL_FAIL_ONCE"] = "https://code.claude.com/docs/en/hooks.md"
        r = run(env, "get", "claude-code__hooks.md")
        assert r.returncode == 0, r.stderr
        assert (cache / "claude-code__hooks.md").exists()


class TestStatusPrune:
    def test_status_exit_codes(self, harness):
        env, _, _ = harness
        r = run(env, "status")
        assert r.returncode == 2  # pending before sync
        run(env, "sync")
        r2 = run(env, "status")
        assert r2.returncode == 0  # nothing pending after sync
        assert "cached" in r2.stdout

    def test_prune_removes_unlisted(self, harness):
        env, cache, _ = harness
        run(env, "sync")
        (cache / "orphan.md").write_text("not in manifest")
        r = run(env, "prune")
        assert r.returncode == 0
        assert not (cache / "orphan.md").exists()
        assert (cache / "claude-code__hooks.md").exists()

    def test_prune_removes_old_tmp_orphans_keeps_fresh(self, harness):
        """A killed fetch leaves .tmp.* files the *.md glob never matched; prune
        must clear old ones but never a live sync's in-flight temp files."""
        env, cache, _ = harness
        run(env, "sync")
        meta = cache / ".meta"
        old_tmp = cache / ".tmp.dead.md.999"
        old_meta_tmp = meta / ".tmp.dead.md.json.999"
        fresh_tmp = cache / ".tmp.live.md.111"
        for f in (old_tmp, old_meta_tmp, fresh_tmp):
            f.write_text("partial")
        two_hours_ago = time.time() - 7200
        os.utime(old_tmp, (two_hours_ago, two_hours_ago))
        os.utime(old_meta_tmp, (two_hours_ago, two_hours_ago))
        r = run(env, "prune")
        assert r.returncode == 0
        assert not old_tmp.exists()
        assert not old_meta_tmp.exists()
        assert fresh_tmp.exists()


HOOKS = "claude-code__hooks.md"
STATUS_LABELS = ["manifest pages", "syncable", "cached", "pending", "stale"]
# A page upstream now answers with a 307 (curl exits 47 under --max-redirs 0).
REDIRECTED = ("claude-code__claude-tag.md", "https://code.claude.com/docs/en/claude-tag.md")


def status_counts(stdout):
    lines = stdout.splitlines()
    assert [line.split(":")[0].strip() for line in lines] == STATUS_LABELS, stdout
    return {line.split(":")[0].strip(): int(line.split(":")[1]) for line in lines}


def add_redirected(manifest_path, fetch_status="stale", manifest_sha="7" * 64):
    data = json.loads(manifest_path.read_text())
    entry = _entry(REDIRECTED[0], REDIRECTED[1], "", manifest_sha=manifest_sha)
    entry["fetch_status"] = fetch_status
    data["pages"].append(entry)
    manifest_path.write_text(json.dumps(data))


def set_manifest(manifest_path, filename, **fields):
    data = json.loads(manifest_path.read_text())
    for page in data["pages"]:
        if page["filename"] == filename:
            page.update(fields)
    manifest_path.write_text(json.dumps(data))


class TestDamagedCache:
    """A cached page is up to date only while it still hashes to the
    content_sha256 its sidecar recorded at fetch time."""

    @pytest.mark.parametrize("damage", ["empty", "truncated", "same-size-altered"])
    def test_damaged_page_is_pending_and_sync_refetches(self, harness, damage):
        env, cache, _ = harness
        run(env, "sync")
        page = cache / HOOKS
        good = page.read_text()
        bad = {"empty": "", "truncated": good[:5], "same-size-altered": good.upper()}[damage]
        page.write_text(bad)
        r = run(env, "status")
        assert r.returncode == 2
        assert status_counts(r.stdout)["pending"] == 1
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        assert "(1/1 fetched)" in r.stdout, r.stdout
        assert page.read_text() == good
        assert run(env, "status").returncode == 0

    @pytest.mark.parametrize("sidecar_text", ['{"manifest_sha256":', None], ids=["corrupt", "missing"])
    def test_lost_sidecar_over_a_matching_page_is_rewritten_without_a_download(
            self, harness, tmp_path, sidecar_text):
        env, cache, _ = harness
        run(env, "sync")
        sidecar = cache / ".meta" / f"{HOOKS}.json"
        if sidecar_text is None:
            sidecar.unlink()
        else:
            sidecar.write_text(sidecar_text)
        r = run(env, "status")
        assert r.returncode == 0, r.stdout
        counts = status_counts(r.stdout)
        assert counts["cached"] == 4 and counts["pending"] == 0 and counts["stale"] == 1
        log = tmp_path / "curl.log"
        r = run(dict(env, CURL_LOG=str(log)), "sync")
        assert r.returncode == 0, r.stderr
        assert "1 page(s) match the manifest; their sidecars were rewritten without a download" in r.stdout
        assert "up to date" in r.stdout, r.stdout
        assert not log.exists()
        meta = json.loads(sidecar.read_text())
        assert meta["content_sha256"] == meta["manifest_sha256"] == sha(PAGES[HOOKS][1])
        assert meta["stale_manifest"] is False

    def test_corrupt_sidecar_over_a_differing_page_is_pending_and_sync_refetches(self, harness, tmp_path):
        env, cache, _ = harness
        run(env, "sync")
        sidecar = cache / ".meta" / f"{STALE[0]}.json"
        sidecar.write_text('{"manifest_sha256":')
        r = run(env, "status")
        assert r.returncode == 2
        assert status_counts(r.stdout)["pending"] == 1
        log = tmp_path / "curl.log"
        r = run(dict(env, CURL_LOG=str(log)), "sync")
        assert r.returncode == 0, r.stderr
        assert log.read_text().count(STALE[1]) == 1
        assert json.loads(sidecar.read_text())["content_sha256"] == sha(STALE[2])


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0,
                    reason="root ignores the permission bits these tests set")
class TestReadOnlyCache:
    @pytest.fixture
    def read_only(self, harness):
        env, cache, manifest_path = harness
        run(env, "sync")
        (cache / HOOKS).unlink()  # one page left to fetch
        meta = cache / ".meta"
        meta.chmod(0o555)
        cache.chmod(0o555)
        yield env, cache, manifest_path
        cache.chmod(0o755)
        meta.chmod(0o755)

    def test_sync_reports_read_only_cache_not_contention(self, read_only):
        env, cache, _ = read_only
        r = run(env, "sync")
        assert r.returncode == 1
        assert "cannot write to the cache directory" in r.stderr, r.stderr
        assert "already running" not in r.stdout + r.stderr
        assert not (cache / ".sync.lock").exists()

    def test_get_reports_read_only_cache_not_offline(self, read_only, tmp_path):
        env, _, _ = read_only
        env = dict(env, CURL_LOG=str(tmp_path / "curl.log"))
        r = run(env, "get", HOOKS)
        assert r.returncode == 1
        assert "cannot write to the cache directory" in r.stderr, r.stderr
        assert "offline" not in r.stderr
        assert f"Source: {PAGES[HOOKS][0]}" in r.stderr  # the skills' WebFetch fallback
        assert not (tmp_path / "curl.log").exists()  # no download it could not keep

    def test_status_still_reads_a_read_only_cache(self, read_only):
        env, _, _ = read_only
        r = run(env, "status")
        assert r.returncode == 2
        assert status_counts(r.stdout)["pending"] == 1


class TestRedirectedPage:
    """A manifest entry CI carried forward as stale whose URL upstream now
    redirects must not stay pending forever or be blamed on the network."""

    def test_carried_forward_redirect_stops_counting_pending(self, harness):
        env, _, manifest_path = harness
        add_redirected(manifest_path)
        env = dict(env, CURL_REDIRECT=REDIRECTED[1])
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        assert "offline" not in r.stderr
        assert f"redirects {REDIRECTED[0]}" in r.stderr, r.stderr
        r = run(env, "status")
        assert r.returncode == 0, r.stdout + r.stderr
        counts = status_counts(r.stdout)  # still exactly five lines
        assert counts["syncable"] == 5 and counts["cached"] == 4 and counts["pending"] == 0
        assert r.stderr == ""

    def test_redirect_is_not_retried_until_the_manifest_entry_changes(self, harness, tmp_path):
        env, _, manifest_path = harness
        add_redirected(manifest_path)
        log = tmp_path / "curl.log"
        env = dict(env, CURL_REDIRECT=REDIRECTED[1], CURL_LOG=str(log))
        run(env, "sync")
        assert log.read_text().count(REDIRECTED[1]) == 1  # a redirect is final: no retry
        log.unlink()
        r = run(env, "sync")
        assert r.returncode == 0
        assert "up to date" in r.stdout, r.stdout
        assert not log.exists()
        set_manifest(manifest_path, REDIRECTED[0], sha256="8" * 64)
        r = run(env, "status")
        assert r.returncode == 2
        assert status_counts(r.stdout)["pending"] == 1

    def test_redirect_of_an_ok_entry_stays_pending(self, harness):
        # CI fetched it at the last build, so the redirect may be newer than the
        # manifest: keep trying until the next build records it.
        env, _, manifest_path = harness
        add_redirected(manifest_path, fetch_status="ok")
        env = dict(env, CURL_REDIRECT=REDIRECTED[1])
        run(env, "sync")
        r = run(env, "status")
        assert r.returncode == 2
        assert status_counts(r.stdout)["pending"] == 1
        r = run(env, "sync")
        assert "fetching 1 page(s)" in r.stdout
        assert r.returncode == 0, r.stderr
        assert "offline" not in r.stderr

    def test_redirect_keeps_the_cached_copy(self, harness):
        env, cache, manifest_path = harness
        old = "# Claude tag\n\nold content\n"
        cmap = json.loads(Path(env["CONTENT_MAP"]).read_text())
        cmap[REDIRECTED[1]] = old
        Path(env["CONTENT_MAP"]).write_text(json.dumps(cmap))
        add_redirected(manifest_path, fetch_status="ok", manifest_sha=sha(old))
        run(env, "sync")
        set_manifest(manifest_path, REDIRECTED[0], sha256="8" * 64, fetch_status="stale")
        env = dict(env, CURL_REDIRECT=REDIRECTED[1])
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        assert (cache / REDIRECTED[0]).read_text() == old
        assert run(env, "status").returncode == 0

    def test_empty_sidecar_still_records_the_redirect(self, harness):
        # jq exits 0 with no output on an empty file, which left the sidecar empty
        # and the page pending forever.
        env, cache, manifest_path = harness
        run(env, "sync")
        add_redirected(manifest_path)
        sidecar = cache / ".meta" / f"{REDIRECTED[0]}.json"
        sidecar.write_text("")
        env = dict(env, CURL_REDIRECT=REDIRECTED[1])
        run(env, "sync")
        assert json.loads(sidecar.read_text())["redirected_sha256"] == "7" * 64
        r = run(env, "sync")
        assert "up to date" in r.stdout, r.stdout + r.stderr
        assert status_counts(run(env, "status").stdout)["pending"] == 0

    def test_get_of_a_redirected_page_prints_its_source(self, harness):
        env, cache, manifest_path = harness
        add_redirected(manifest_path)
        r = run(dict(env, CURL_REDIRECT=REDIRECTED[1]), "get", REDIRECTED[0])
        assert r.returncode == 1
        assert "offline" not in r.stderr
        assert f"Source: {REDIRECTED[1]}" in r.stderr
        assert not (cache / REDIRECTED[0]).exists()


class TestSyncSummary:
    def test_all_fetches_offline_blames_the_network(self, harness):
        env, _, _ = harness
        r = run(dict(env, CURL_OFFLINE="1"), "sync")
        assert r.returncode == 1
        assert "all 4 fetch(es) failed (offline?)" in r.stderr, r.stderr

    def test_http_errors_are_not_called_offline(self, harness):
        env, _, _ = harness
        urls = [url for url, _ in PAGES.values()] + [STALE[1]]
        r = run(dict(env, CURL_HTTP_ERROR=",".join(urls)), "sync")
        assert r.returncode == 1
        assert "offline" not in r.stderr
        assert "upstream answered with an HTTP error" in r.stderr, r.stderr

    def test_killed_sync_leaves_no_work_files(self, harness, tmp_path):
        # A sync killed mid-run used to leave its page list in $TMPDIR; the work
        # files now sit in the lock dir, which the next sync's reap removes.
        env, cache, _ = harness
        tmpdir = tmp_path / "tmpdir"
        tmpdir.mkdir()
        block = tmp_path / "curl.block"
        block.write_text("")
        env = dict(env, TMPDIR=str(tmpdir))
        a = subprocess.Popen([str(FETCH), "sync"], env=dict(env, CURL_BLOCK_FILE=str(block)),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        lock = cache / ".sync.lock"
        deadline = time.time() + 10
        while time.time() < deadline and not (list(tmpdir.iterdir()) or (lock / "pending").exists()):
            time.sleep(0.02)
        os.killpg(a.pid, signal.SIGKILL)
        a.wait(timeout=10)
        block.unlink()
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        assert not list(tmpdir.iterdir())
        assert not lock.exists()

    def test_a_killed_fetch_does_not_fail_the_others(self, harness):
        # xargs stopped as soon as one child died by a signal, so the pages still
        # downloading were tallied as failed and the sync exited 1.
        env, cache, _ = harness
        killed = PAGES[HOOKS][0]
        others = [url for url, _ in PAGES.values() if url != killed] + [STALE[1]]
        r = run(dict(env, CURL_KILL_PARENT=killed, CURL_SLOW=",".join(others)), "sync")
        assert r.returncode == 0, r.stderr
        assert "sync complete (3/4 fetched)" in r.stdout, r.stdout + r.stderr
        assert "failed" not in r.stderr
        assert not (cache / HOOKS).exists()

    def test_prune_removes_a_sidecar_whose_page_left_the_manifest(self, harness):
        env, cache, _ = harness
        run(env, "sync")
        orphan = cache / ".meta" / "claude-code__gone.md.json"
        orphan.write_text('{"redirected_sha256":"0"}\n')
        r = run(env, "prune")
        assert r.returncode == 0, r.stderr
        assert not orphan.exists()
        assert (cache / ".meta" / f"{HOOKS}.json").exists()


MISSING = object()
GOOD_BODY = "# Hooks\n\nA newer synthetic page body with enough words to pass the checks.\n"
G1, G2, G3 = "2026-12-05T18:15:00.000000Z", "2026-12-05T21:14:59.671726Z", "2026-12-06T00:15:00.000000Z"


def serve(env, url, body=None, status=None, ctype=MISSING, no_file=False):
    """Make the fake curl answer <url> with these bytes, HTTP status and Content-Type (None: no header)."""
    env = dict(env)
    if body is not None:
        raw = body.encode() if isinstance(body, str) else body
        path = Path(env["CONTENT_B64"])
        served = json.loads(path.read_text())
        served[url] = base64.b64encode(raw).decode()
        path.write_text(json.dumps(served))
    if status is not None:
        codes = json.loads(env.get("CURL_STATUS") or "{}")
        codes[url] = status
        env["CURL_STATUS"] = json.dumps(codes)
    if ctype is not MISSING:
        types = json.loads(env.get("CURL_CTYPE") or "{}")
        types[url] = ctype
        env["CURL_CTYPE"] = json.dumps(types)
    if no_file:
        env["CURL_NO_FILE"] = ",".join(filter(None, [env.get("CURL_NO_FILE"), url]))
    return env


def set_generated_at(manifest_path, value):
    data = json.loads(manifest_path.read_text())
    data["generated_at"] = value
    manifest_path.write_text(json.dumps(data))


def requested(log):
    return [line.split("\t")[0] for line in log.read_text().splitlines()] if log.exists() else []


def age(path, seconds):
    old = time.time() - seconds
    os.utime(path, (old, old))


BAD_DOWNLOADS = [  # body, HTTP status, Content-Type, no output file, reason
    pytest.param(GOOD_BODY, None, "text/html; charset=utf-8", False, "upstream sent text/html; charset=utf-8",
                 id="html-content-type"),
    pytest.param(b"\xef\xbb\xbf\n  <!DOCTYPE html><html><head><title>Synthetic</title></head>"
                 b"<body>synthetic</body></html>\n", None, MISSING, False,
                 "the body is an HTML or XML document", id="bom-doctype"),
    pytest.param("\n\n   <HTML><BODY>synthetic error page body text here</BODY></HTML>\n", None, MISSING, False,
                 "the body is an HTML or XML document", id="uppercase-html-after-blanks"),
    pytest.param('<?xml version="1.0" encoding="UTF-8"?>\n<Error><Code>NoSuchKey</Code>'
                 "<Message>synthetic</Message></Error>\n", None, MISSING, False,
                 "the body is an HTML or XML document", id="xml-error"),
    pytest.param("Error\n<html><body>synthetic error page body text here</body></html>\n", None, MISSING, False,
                 "the body is an HTML or XML document", id="text-line-before-html"),
    pytest.param("<!-- " + "x" * 600 + " -->\n<html><body>synthetic error page body</body></html>\n", None, MISSING,
                 False, "the body is an HTML or XML document", id="comment-longer-than-512-bytes"),
    pytest.param(gzip.compress("".join(f"synthetic line {i} of a compressed body\n" for i in range(40)).encode(),
                               mtime=0), None, MISSING, False, "the body is compressed", id="gzip"),
    pytest.param("# " + "a" * 48 + "\n", None, MISSING, False, "the body is empty or nearly empty",
                 id="49-non-blank-bytes"),
    pytest.param("# Page Not Found\n\nThe synthetic page you asked for is not at this address.\n", None, MISSING,
                 False, "the body is the Page Not Found page", id="page-not-found"),
    pytest.param(b"", 204, MISSING, True, "upstream answered HTTP 204", id="http-204-empty"),
    pytest.param(GOOD_BODY, 203, MISSING, False, "upstream answered HTTP 203", id="http-203"),
    pytest.param("Service temporarily unavailable. The synthetic server is down for planned work.\n", None,
                 "text/plain", False, "the body is an error message", id="temporarily-unavailable"),
    pytest.param(GOOD_BODY, None, MISSING, True, "the body is empty or nearly empty", id="no-output-file"),
]

ACCEPTED_DOWNLOADS = [  # body, Content-Type
    pytest.param("# " + "a" * 49 + "\n", MISSING, id="exactly-50-non-blank-bytes"),
    pytest.param("# 404 errors\n\nHow the synthetic API reports a 404 not found error to its clients.\n", MISSING,
                 id="404-errors-title"),
    pytest.param(b"# Nul\n\nA synthetic line with a \x00 byte inside it, long enough to pass.\n", MISSING,
                 id="nul-inside-a-line"),
    pytest.param("---\ntitle: Synthetic\n---\n\n# Synthetic\n\nBody text that is long enough to pass the checks.\n",
                 MISSING, id="front-matter-first"),
    pytest.param("> Note: a synthetic pointer to the docs index.\n\n# Synthetic\n\nBody text long enough to pass.\n",
                 MISSING, id="blockquote-first"),
    pytest.param("---\ntitle: Synthetic\n---\n<Note>synthetic tag body</Note>\n\nMore body text to reach the length.\n",
                 MISSING, id="tag-after-front-matter"),
    pytest.param("# Synthetic\n\n" + "Body text long enough to pass the checks. " * 13 + "\n\n```html\n<!DOCTYPE html>\n<html>\n```\n",
                 MISSING, id="html-tag-after-byte-512"),
    pytest.param(GOOD_BODY, None, id="no-content-type"),
    pytest.param(GOOD_BODY, "application/octet-stream", id="octet-stream"),
]


class TestDownloadChecks:
    """A download that differs from the manifest sha256 replaces nothing until it passes the checks."""

    @pytest.mark.parametrize("cached", [True, False], ids=["cached", "uncached"])
    @pytest.mark.parametrize("body,status,ctype,no_file,reason", BAD_DOWNLOADS)
    def test_bad_differing_download_is_not_saved(self, harness, body, status, ctype, no_file, reason, cached):
        env, cache, manifest_path = harness
        url = PAGES[HOOKS][0]
        page, sidecar = cache / HOOKS, cache / ".meta" / f"{HOOKS}.json"
        if cached:
            run(env, "sync")
            before = (page.read_bytes(), sidecar.read_bytes())
        set_manifest(manifest_path, HOOKS, sha256="8" * 64)
        env = serve(env, url, body, status, ctype, no_file)
        r = run(env, "sync")
        # With a cached copy this page is the sync's only work, and it failed.
        assert r.returncode == (1 if cached else 0), r.stdout + r.stderr
        assert (f"fetch-docs: {HOOKS} failed the download checks ({reason}), so it was not saved;"
                f" any cached copy was kept. Source: {url}") in r.stderr, r.stderr
        assert ("fetch-docs: 1 download(s) failed the download checks; any cached copies were kept"
                " (reasons above)") in r.stderr
        if cached:
            assert (page.read_bytes(), sidecar.read_bytes()) == before
        else:
            assert not page.exists() and not sidecar.exists()
        assert not list(cache.glob(".tmp.*")) and not list((cache / ".meta").glob(".tmp.*"))
        r = run(env, "status")
        assert r.returncode == 2
        assert status_counts(r.stdout)["pending"] == 1

    @pytest.mark.parametrize("body,ctype", ACCEPTED_DOWNLOADS)
    def test_good_differing_download_is_saved(self, harness, body, ctype):
        env, cache, manifest_path = harness
        set_manifest(manifest_path, HOOKS, sha256="8" * 64)
        env = serve(env, PAGES[HOOKS][0], body, ctype=ctype)
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        assert "failed" not in r.stderr, r.stderr
        raw = body.encode() if isinstance(body, str) else body
        assert (cache / HOOKS).read_bytes() == raw
        meta = json.loads((cache / ".meta" / f"{HOOKS}.json").read_text())
        assert meta["content_sha256"] == hashlib.sha256(raw).hexdigest()
        assert meta["stale_manifest"] is True
        counts = status_counts(run(env, "status").stdout)
        assert counts["cached"] == 4 and counts["stale"] == 2 and counts["pending"] == 0

    def test_matching_download_skips_the_body_checks(self, harness):
        # CI already passed these exact bytes through the body checks.
        env, cache, manifest_path = harness
        body = "# Twenty bytes page\n"
        assert len(body) == 20
        set_manifest(manifest_path, HOOKS, sha256=sha(body))
        env = serve(env, PAGES[HOOKS][0], body, status=203, ctype="text/html")
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        assert (cache / HOOKS).read_text() == body
        assert json.loads((cache / ".meta" / f"{HOOKS}.json").read_text())["stale_manifest"] is False
        counts = status_counts(run(env, "status").stdout)
        assert counts["cached"] == 4 and counts["stale"] == 1 and counts["pending"] == 0

    def test_get_on_a_failed_check_exits_1_and_prints_the_source(self, harness):
        env, cache, manifest_path = harness
        url = PAGES[HOOKS][0]
        set_manifest(manifest_path, HOOKS, sha256="8" * 64)
        env = serve(env, url, "<html><body>a synthetic error page that is long enough</body></html>\n")
        r = run(env, "get", HOOKS)
        assert r.returncode == 1
        assert f"{HOOKS} failed the download checks (the body is an HTML or XML document)" in r.stderr
        assert f"Source: {url}" in r.stderr
        assert not (cache / HOOKS).exists()

    def test_get_of_an_entry_without_a_sha256_keeps_an_identical_copy_quietly(self, harness):
        # The manifest records no version here, so the lagging message would be false.
        env, cache, manifest_path = harness
        set_manifest(manifest_path, HOOKS, sha256=sha(GOOD_BODY))
        env = serve(env, PAGES[HOOKS][0], GOOD_BODY)
        run(env, "sync")
        page, sidecar = cache / HOOKS, cache / ".meta" / f"{HOOKS}.json"
        age(page, 3600)
        mtime = page.stat().st_mtime
        set_manifest(manifest_path, HOOKS, sha256=None, fetch_status="failed")
        r = run(env, "get", HOOKS)
        assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
        assert page.read_text() == GOOD_BODY and page.stat().st_mtime == mtime
        meta = json.loads(sidecar.read_text())
        assert meta["content_sha256"] == sha(GOOD_BODY) and meta["stale_manifest"] is False

    def test_get_of_a_lagging_copy_exits_0_without_a_source_line(self, harness):
        # The cached copy is readable, so the WebFetch fallback must not fire.
        env, cache, manifest_path = harness
        set_manifest(manifest_path, HOOKS, sha256=sha(GOOD_BODY))
        env = serve(env, PAGES[HOOKS][0], GOOD_BODY)
        run(env, "sync")
        before = (cache / HOOKS).read_bytes()
        set_manifest(manifest_path, HOOKS, sha256=sha("# Hooks\n\nthe version CI recorded\n"))
        r = run(env, "get", HOOKS)
        assert r.returncode == 0, r.stderr
        assert (f"fetch-docs: upstream still serves the cached copy of {HOOKS}, not the version the manifest"
                " records; the next sync tries again") in r.stderr
        assert "Source:" not in r.stderr
        assert (cache / HOOKS).read_bytes() == before


class TestCheckDownloadSubcommand:
    """__check_download runs the body rules alone, for the CI parity test."""

    @pytest.fixture
    def bare_env(self, tmp_path):
        return dict(os.environ, CLAUDE_DOCS_MANIFEST=str(tmp_path / "none.json"),
                    CLAUDE_DOCS_CACHE_DIR=str(tmp_path / "no-cache"))

    @pytest.mark.parametrize("body,status,ctype,no_file,reason", BAD_DOWNLOADS)
    def test_rejects_with_the_reason(self, bare_env, tmp_path, body, status, ctype, no_file, reason):
        f = tmp_path / "body.md"
        f.write_bytes(b"" if no_file else (body.encode() if isinstance(body, str) else body))
        ctype = "text/markdown" if ctype is MISSING else (ctype or "")
        r = run(bare_env, "__check_download", str(f), str(status or 200), ctype)
        assert r.returncode == 1, r.stdout + r.stderr
        assert r.stdout == reason + "\n"
        assert r.stderr == ""
        assert not (tmp_path / "no-cache").exists()

    @pytest.mark.parametrize("body,ctype", ACCEPTED_DOWNLOADS)
    def test_accepts(self, bare_env, tmp_path, body, ctype):
        f = tmp_path / "body.md"
        f.write_bytes(body.encode() if isinstance(body, str) else body)
        ctype = "text/markdown" if ctype is MISSING else (ctype or "")
        r = run(bare_env, "__check_download", str(f), "200", ctype)
        assert (r.returncode, r.stdout, r.stderr) == (0, "", "")

    def test_nul_bytes_in_the_lead_and_heading_print_no_warning(self, bare_env, tmp_path):
        # bash 4.4+ warns when a command substitution drops a NUL byte. A doctype anywhere in
        # the first 512 bytes counts, so a NUL ahead of it hides nothing.
        f = tmp_path / "body.md"
        f.write_bytes(b"\x00<!doctype html>\n# Page Not Found\x00\n\nsynthetic text after the heading, long enough.\n")
        r = run(bare_env, "__check_download", str(f), "200", "text/markdown")
        assert (r.returncode, r.stdout, r.stderr) == (1, "the body is an HTML or XML document\n", "")
        # The NULs stay significant: the lead starts with a NUL, not <body, and the heading is not Page Not Found.
        f.write_bytes(b"\x00<body>\n# Page Not Found\x00\n\nsynthetic text after the heading, long enough.\n")
        r = run(bare_env, "__check_download", str(f), "200", "text/markdown")
        assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def build_plan_cases(root):
    """The judge's 18 plan cases (judge/proto/mkcases.py), with the sidecar field named sitemap_lastmod."""
    cache = root / "cache"
    meta = cache / ".meta"
    meta.mkdir(parents=True)
    pages, live = [], []

    def page(fn, body_manifest, file_body=None, sidecar=None, status="ok", code=False, live_lm=None):
        url = ("https://code.claude.com/docs/en/" if code else "https://platform.claude.com/docs/en/") + fn[:-3]
        pages.append({"filename": fn, "md_url": url + ".md", "url": url, "sha256": sha(body_manifest),
                      "fetch_status": status, "lastmod": LASTMOD if code else None})
        if file_body is not None:
            (cache / fn).write_text(file_body)
        if sidecar is not None:
            (meta / f"{fn}.json").write_text(sidecar if isinstance(sidecar, str) else json.dumps(sidecar))
        if live_lm:
            live.append(f"{url}\t{live_lm}")

    def sc(m, c, gen=None, seen=None, red=None):
        d = {"manifest_sha256": m, "content_sha256": c, "fetched_at": "x", "stale_manifest": m != c}
        for key, value in (("manifest_generated_at", gen), ("sitemap_lastmod", seen), ("redirected_sha256", red)):
            if value is not None:
                d[key] = value
        return d

    v1, v2 = "# P\n\nversion one\n", "# P\n\nversion two\n"
    page("A_match.md", v1, v1, sc(sha(v1), sha(v1), G2))
    page("B_adopt.md", v2, v2, sc(sha(v1), sha(v2), G1))
    page("C_nosidecar.md", v1, v1, None)
    page("D_differs.md", v1, v2, sc(sha(v1), sha(v2), G2))
    page("E_recheck.md", v1, v2, sc(sha(v1), sha(v2), G1))
    page("F_legacy.md", v1, v2, {"manifest_sha256": sha(v1), "content_sha256": sha(v2), "fetched_at": "x",
                                 "stale_manifest": True})
    page("G_changed.md", v2, v1, sc(sha(v1), sha(v1), G1))
    page("H_damaged.md", v1, "# P\n\nversion o", sc(sha(v1), sha(v1), G2))
    page("I_missing.md", v1, None, None)
    page("J_corrupt.md", v1, v2, '{"manifest_sha256":"' + sha(v1) + '","content_sha')
    page("K_gone.md", v1, None, sc("", "", None, None, sha(v1)), status="stale")
    page("K2_gone_match.md", v1, v1, sc("", "", None, None, sha(v1)), status="stale")
    page("L1_probe.md", v1, v1, sc(sha(v1), sha(v1), G2), code=True, live_lm=NEWER)
    page("L2_probe_seen.md", v1, v1, sc(sha(v1), sha(v1), G2, NEWER), code=True, live_lm=NEWER)
    page("L3_stale_table.md", v1, v1, sc(sha(v1), sha(v1), G2), code=True, live_lm=OLDER)
    page("L4_probe_differs.md", v1, v2, sc(sha(v1), sha(v2), G2), code=True, live_lm=NEWER)
    page("L5_probe_equal.md", v1, v1, sc(sha(v1), sha(v1), G2), code=True, live_lm=LASTMOD)
    page("N_inject.md", v1, v1, sc(sha(v1), sha(v1), "2026\t\nX$(id)"), code=True,
         live_lm="2026-12-07T00:00:00Z\tEVIL")
    (root / "m.json").write_text(json.dumps({"schema_version": 2, "generated_at": G2, "pages": pages}))
    (root / "m_nogen.json").write_text(json.dumps({"schema_version": 2, "pages": pages}))
    (cache / ".code-sitemap.tsv").write_text("\n".join(live) + "\n")
    return cache


PLAN_STATES = {  # filename: (state under a manifest with generated_at, state under one without)
    "A_match.md": ("match", "match"),
    "B_adopt.md": ("match", "match"),
    "C_nosidecar.md": ("adopt", "adopt"),
    "D_differs.md": ("differs", "pending:recheck"),
    "E_recheck.md": ("pending:recheck", "pending:recheck"),
    "F_legacy.md": ("pending:recheck", "differs"),
    "G_changed.md": ("pending:changed", "pending:changed"),
    "H_damaged.md": ("pending:damaged", "pending:damaged"),
    "I_missing.md": ("pending:missing", "pending:missing"),
    "J_corrupt.md": ("pending:damaged", "pending:damaged"),
    "K_gone.md": ("gone", "gone"),
    "K2_gone_match.md": ("adopt", "adopt"),
    "L1_probe.md": ("pending:probe", "pending:probe"),
    "L2_probe_seen.md": ("match", "match"),
    "L3_stale_table.md": ("match", "match"),
    "L4_probe_differs.md": ("pending:probe", "pending:recheck"),
    "L5_probe_equal.md": ("match", "match"),
    "N_inject.md": ("match", "match"),
}


class TestPageStates:
    @pytest.mark.parametrize("manifest,column", [("m.json", 0), ("m_nogen.json", 1)], ids=["generated_at", "none"])
    def test_plan_gives_each_page_its_state(self, tmp_path, manifest, column):
        cache = build_plan_cases(tmp_path)
        # The real curl is on PATH here, so a status that read the sitemap must not reach the network.
        env = dict(os.environ, CLAUDE_DOCS_MANIFEST=str(tmp_path / manifest), CLAUDE_DOCS_CACHE_DIR=str(cache),
                   CLAUDE_DOCS_SITEMAP_MINUTES="0")
        r = run(env, "__plan")
        assert r.returncode == 0, r.stderr
        rows = [line.split("\t") for line in r.stdout.splitlines()]
        assert all(len(row) == 5 for row in rows), r.stdout
        assert {row[1]: row[0] for row in rows} == {f: states[column] for f, states in PLAN_STATES.items()}
        assert {row[1]: row[4] for row in rows}["L1_probe.md"] == NEWER
        r = run(env, "status")
        states = [states[column] for states in PLAN_STATES.values()]
        cached = sum(s in ("match", "adopt", "differs") for s in states)
        pending = sum(s.startswith("pending") for s in states)
        assert r.returncode == 2
        assert status_counts(r.stdout) == {"manifest pages": 18, "syncable": 18, "cached": cached,
                                           "pending": pending, "stale": states.count("differs")}

    def test_differing_page_is_kept_and_not_fetched_again(self, harness, tmp_path):
        env, _, _ = harness
        run(env, "sync")
        r = run(env, "status")
        assert r.returncode == 0
        assert status_counts(r.stdout) == {"manifest pages": 4, "syncable": 4, "cached": 4, "pending": 0, "stale": 1}
        log = tmp_path / "curl.log"
        r = run(dict(env, CURL_LOG=str(log)), "sync")
        assert "up to date" in r.stdout, r.stdout
        assert not log.exists()

    def test_page_whose_filename_does_not_end_in_md_is_fetched_once(self, harness, tmp_path):
        # Only a hand-edited manifest has such a name: scripts/fetcher/paths.py appends .md.
        env, cache, manifest_path = harness
        name, url = "claude-code__x.txt", "https://code.claude.com/docs/en/x.md"
        data = json.loads(manifest_path.read_text())
        data["pages"].append(_entry(name, url, GOOD_BODY))
        manifest_path.write_text(json.dumps(data))
        env = serve(env, url, GOOD_BODY)
        run(env, "sync")
        assert (cache / name).read_text() == GOOD_BODY
        log = tmp_path / "curl.log"
        r = run(dict(env, CURL_LOG=str(log)), "sync")
        assert "up to date" in r.stdout, r.stdout + r.stderr
        assert requested(log) == []
        assert status_counts(run(env, "status").stdout)["cached"] == 5

    @pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root reads a mode-000 file")
    def test_other_files_in_the_cache_dir_change_no_state(self, harness, tmp_path):
        # The hasher reads every file there; one it cannot read stands in for a temp file that vanished.
        env, cache, _ = harness
        run(env, "sync")
        (cache / ".code-sitemap.stamp").write_text("")
        (cache / f".tmp.{HOOKS}.999").write_text("half a download")
        unreadable = cache / ".tmp.gone.md.998"
        unreadable.write_text("x")
        unreadable.chmod(0)
        try:
            r = run(env, "status")
            assert r.returncode == 0, r.stdout + r.stderr
            assert status_counts(r.stdout) == {"manifest pages": 4, "syncable": 4, "cached": 4, "pending": 0,
                                               "stale": 1}
            log = tmp_path / "curl.log"
            r = run(dict(env, CURL_LOG=str(log)), "sync")
            assert "up to date" in r.stdout, r.stdout + r.stderr
            assert requested(log) == []
        finally:
            unreadable.chmod(0o644)

    def test_newer_manifest_with_the_cached_hash_needs_no_download(self, harness, tmp_path):
        env, _, manifest_path = harness
        set_generated_at(manifest_path, G1)
        run(env, "sync")
        set_manifest(manifest_path, STALE[0], sha256=sha(STALE[2]))
        set_generated_at(manifest_path, G2)
        r = run(env, "status")
        assert r.returncode == 0, r.stdout
        assert status_counts(r.stdout) == {"manifest pages": 4, "syncable": 4, "cached": 4, "pending": 0, "stale": 0}
        log = tmp_path / "curl.log"
        r = run(dict(env, CURL_LOG=str(log)), "sync")
        assert "up to date" in r.stdout, r.stdout
        assert not log.exists()

    def test_newer_manifest_rechecks_a_differing_page(self, harness, tmp_path):
        env, cache, manifest_path = harness
        recorded = "# Stale\n\nthe version the manifest records, also long enough to pass\n"
        set_manifest(manifest_path, STALE[0], sha256=sha(recorded))
        set_generated_at(manifest_path, G1)
        run(env, "sync")
        page, sidecar = cache / STALE[0], cache / ".meta" / f"{STALE[0]}.json"
        age(page, 3600)
        mtime = page.stat().st_mtime
        set_generated_at(manifest_path, G2)
        r = run(env, "status")
        assert r.returncode == 2
        assert status_counts(r.stdout)["pending"] == 1
        log = tmp_path / "curl.log"
        r = run(dict(env, CURL_LOG=str(log)), "sync")
        assert r.returncode == 0, r.stderr
        assert requested(log) == [STALE[1]]
        assert page.stat().st_mtime == mtime  # same bytes: the file is left alone
        meta = json.loads(sidecar.read_text())
        assert meta["manifest_generated_at"] == G2 and meta["stale_manifest"] is True
        counts = status_counts(run(env, "status").stdout)
        assert counts["pending"] == 0 and counts["stale"] == 1
        # The next manifest; upstream now serves the bytes it records.
        set_generated_at(manifest_path, G3)
        env = serve(env, STALE[1], recorded)
        r = run(env, "sync")
        assert "(1/1 fetched)" in r.stdout, r.stdout + r.stderr
        assert page.read_text() == recorded
        counts = status_counts(run(env, "status").stdout)
        assert counts["cached"] == 4 and counts["pending"] == 0 and counts["stale"] == 0

    def test_lagging_copy_is_left_alone_and_tried_again(self, harness, tmp_path):
        env, cache, manifest_path = harness
        set_manifest(manifest_path, HOOKS, sha256=sha(GOOD_BODY))
        env = serve(env, PAGES[HOOKS][0], GOOD_BODY)
        run(env, "sync")
        page, sidecar = cache / HOOKS, cache / ".meta" / f"{HOOKS}.json"
        before = (page.read_bytes(), sidecar.read_bytes(), page.stat().st_mtime)
        set_manifest(manifest_path, HOOKS, sha256=sha("# Hooks\n\nthe version CI recorded\n"))
        log = tmp_path / "curl.log"
        env = dict(env, CURL_LOG=str(log))
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        assert (f"fetch-docs: upstream still serves the cached copy of {HOOKS}, not the version the manifest"
                " records; the next sync tries again") in r.stderr
        assert "fetch-docs: 1 page(s) are still served upstream in the cached version; the next sync tries again" \
            in r.stderr
        assert "Source:" not in r.stderr
        assert (page.read_bytes(), sidecar.read_bytes(), page.stat().st_mtime) == before
        r = run(env, "status")
        assert r.returncode == 2 and status_counts(r.stdout)["pending"] == 1
        log.unlink()
        run(env, "sync")
        assert requested(log) == [PAGES[HOOKS][0]]

    def test_sidecars_from_before_this_change(self, harness, tmp_path):
        # A matching page needs nothing; a differing page is downloaded once against the
        # manifest's generated_at, then left alone.
        env, cache, manifest_path = harness
        run(env, "sync")
        for f in (cache / ".meta").glob("*.json"):
            m = json.loads(f.read_text())
            f.write_text(json.dumps({k: m[k] for k in ("manifest_sha256", "content_sha256", "fetched_at",
                                                        "stale_manifest")}) + "\n")
        set_generated_at(manifest_path, G1)
        log = tmp_path / "curl.log"
        env = dict(env, CURL_LOG=str(log))
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        assert requested(log) == [STALE[1]]
        log.unlink()
        r = run(env, "sync")
        assert "up to date" in r.stdout, r.stdout
        assert not log.exists()

    def test_generated_at_with_a_quote_and_backslash_keeps_sidecars_valid(self, harness):
        env, cache, manifest_path = harness
        set_generated_at(manifest_path, 'G"1\\x\t2')
        run(env, "sync")
        sidecars = list((cache / ".meta").glob("*.json"))
        assert len(sidecars) == 4
        for f in sidecars:
            assert json.loads(f.read_text())["manifest_generated_at"] == "G1x2"
        r = run(env, "status")
        assert r.returncode == 0 and status_counts(r.stdout)["pending"] == 0


SITEMAP_URL = "https://code.claude.com/docs/sitemap.xml"
HOOKS_URL = PAGES[HOOKS][0][:-3]
LASTMOD, NEWER, OLDER = "2026-12-05T20:55:41.923Z", "2026-12-06T00:53:24.970Z", "2026-12-04T10:00:00.000Z"


def sitemap(hooks_lastmod, rows=110, extra=(), root="urlset"):
    """A synthetic code.claude.com sitemap: filler /docs/en/ rows, the hooks row, a /docs/de/ row."""
    locs = [(f"https://code.claude.com/docs/en/filler-{i}", "2026-11-01T00:00:00.000Z") for i in range(rows)]
    locs += [(HOOKS_URL, hooks_lastmod), ("https://code.claude.com/docs/de/hooks", "2026-12-09T00:00:00.000Z")]
    locs += list(extra)
    body = "".join(f"  <url>\n    <loc>{loc}</loc>\n    <lastmod>{lm}</lastmod>\n"
                   f'    <xhtml:link rel="alternate" hreflang="de" href="{loc}"/>\n  </url>\n' for loc, lm in locs)
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<{root} xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
            f' xmlns:xhtml="http://www.w3.org/1999/xhtml">\n{body}</{root}>\n')


class TestSitemapProbe:
    @pytest.fixture
    def probe(self, harness, tmp_path):
        """A synced cache whose hooks page carries a manifest lastmod; sync reads the sitemap."""
        env, cache, manifest_path = harness
        set_manifest(manifest_path, HOOKS, lastmod=LASTMOD)
        run(env, "sync")
        log = tmp_path / "curl.log"
        return dict(env, CLAUDE_DOCS_SITEMAP_MINUTES="10", CURL_LOG=str(log)), cache, manifest_path, log

    def test_newer_lastmod_downloads_the_page_once(self, probe):
        env, cache, _, log = probe
        env = serve(serve(env, SITEMAP_URL, sitemap(NEWER)), PAGES[HOOKS][0], GOOD_BODY)
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        assert requested(log) == [SITEMAP_URL, PAGES[HOOKS][0]]
        assert (cache / HOOKS).read_text() == GOOD_BODY
        assert json.loads((cache / ".meta" / f"{HOOKS}.json").read_text())["sitemap_lastmod"] == NEWER
        counts = status_counts(run(env, "status").stdout)
        assert counts["pending"] == 0 and counts["stale"] == 2
        log.unlink()
        r = run(env, "sync")
        assert "up to date" in r.stdout, r.stdout
        assert requested(log) == []

    @pytest.mark.parametrize("lastmod", [LASTMOD, OLDER], ids=["equal", "older"])
    def test_equal_or_older_lastmod_queues_nothing(self, probe, lastmod):
        env, cache, _, log = probe
        r = run(serve(env, SITEMAP_URL, sitemap(lastmod)), "sync")
        assert "up to date" in r.stdout, r.stdout + r.stderr
        assert requested(log) == [SITEMAP_URL]
        assert f"{HOOKS_URL}\t{lastmod}\n" in (cache / ".code-sitemap.tsv").read_text()

    @pytest.mark.parametrize("differing", [False, True], ids=["matching", "differing"])
    def test_newer_lastmod_with_unchanged_content_is_recorded(self, harness, tmp_path, differing):
        env, cache, manifest_path = harness
        set_manifest(manifest_path, HOOKS, lastmod=LASTMOD, sha256="0" * 64 if differing else sha(GOOD_BODY))
        env = serve(env, PAGES[HOOKS][0], GOOD_BODY)
        run(env, "sync")
        page, sidecar = cache / HOOKS, cache / ".meta" / f"{HOOKS}.json"
        age(page, 3600)
        mtime = page.stat().st_mtime
        log = tmp_path / "curl.log"
        env = serve(dict(env, CLAUDE_DOCS_SITEMAP_MINUTES="10", CURL_LOG=str(log)), SITEMAP_URL, sitemap(NEWER))
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        assert requested(log) == [SITEMAP_URL, PAGES[HOOKS][0]]
        assert page.stat().st_mtime == mtime
        meta = json.loads(sidecar.read_text())
        assert meta["sitemap_lastmod"] == NEWER and meta["stale_manifest"] is differing
        counts = status_counts(run(env, "status").stdout)
        assert counts["pending"] == 0 and counts["stale"] == (2 if differing else 1)
        age(cache / ".code-sitemap.stamp", 1200)
        log.unlink()
        run(env, "sync")
        assert requested(log) == [SITEMAP_URL]

    @pytest.mark.parametrize("answer", [
        {"status": 404}, {"ctype": "text/html"}, {"body": sitemap(NEWER, rows=98)},
        {"body": sitemap(NEWER, root="sitemapindex")},
    ], ids=["http-404", "html", "99-rows", "no-urlset"])
    def test_unusable_sitemap_changes_nothing(self, probe, answer):
        env, cache, _, log = probe
        run(serve(env, SITEMAP_URL, sitemap(LASTMOD)), "sync")
        table, stamp = cache / ".code-sitemap.tsv", cache / ".code-sitemap.stamp"
        kept = table.read_bytes()
        pages = sorted(p.name for p in cache.glob("*.md"))
        age(stamp, 1200)
        log.unlink()
        env = serve(env, SITEMAP_URL, answer.get("body", sitemap(NEWER)), answer.get("status"),
                    answer.get("ctype", MISSING))
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        assert "up to date" in r.stdout, r.stdout
        assert requested(log) == [SITEMAP_URL]
        assert table.read_bytes() == kept
        assert sorted(p.name for p in cache.glob("*.md")) == pages
        log.unlink()
        run(env, "sync")
        assert requested(log) == []  # a failed check also waits the full interval

    def test_lastmod_outside_the_timestamp_characters_is_cut(self, probe):
        env, cache, _, log = probe
        r = run(serve(env, SITEMAP_URL, sitemap('2026-12-07T00:00:00Z\t"\\$(id)')), "sync")
        assert r.returncode == 0, r.stderr
        assert requested(log) == [SITEMAP_URL, PAGES[HOOKS][0]]
        meta = json.loads((cache / ".meta" / f"{HOOKS}.json").read_text())
        assert meta["sitemap_lastmod"] == "2026-12-07T00:00:00Zid"
        for line in (cache / ".code-sitemap.tsv").read_text().splitlines():
            fields = line.split("\t")
            assert len(fields) == 2 and re.fullmatch(r"[0-9A-Za-z:.+-]+", fields[1]), line

    @pytest.mark.parametrize("stamp_age", [None, 1200], ids=["no-stamp", "aged-stamp"])
    def test_status_never_requests_the_sitemap(self, probe, stamp_age):
        env, cache, _, log = probe
        stamp = cache / ".code-sitemap.stamp"
        if stamp_age:
            stamp.write_text("")
            age(stamp, stamp_age)
        before = stamp.stat().st_mtime if stamp.exists() else None
        r = run(serve(env, SITEMAP_URL, sitemap(NEWER)), "status")
        assert r.returncode == 0, r.stdout
        assert requested(log) == []
        assert (stamp.stat().st_mtime if stamp.exists() else None) == before
        assert not (cache / ".code-sitemap.tsv").exists()

    def test_table_row_with_extra_fields_is_ignored(self, probe):
        env, cache, _, _ = probe
        (cache / ".code-sitemap.tsv").write_text(f"{HOOKS_URL}\t{NEWER}\tEXTRA\n")
        r = run(env, "status")
        assert r.returncode == 0 and status_counts(r.stdout)["pending"] == 0

    def test_minutes_setting(self, probe):
        env, _, _, log = probe
        env = serve(env, SITEMAP_URL, sitemap(LASTMOD))
        run(dict(env, CLAUDE_DOCS_SITEMAP_MINUTES="0"), "sync")
        assert requested(log) == []
        env = dict(env, CLAUDE_DOCS_SITEMAP_MINUTES="soon")  # not a number: 10 minutes
        run(env, "sync")
        assert requested(log) == [SITEMAP_URL]
        run(env, "sync")
        assert requested(log) == [SITEMAP_URL]

    def test_request_flags_and_pages_it_never_queues(self, probe):
        env, _, manifest_path, log = probe
        urls = {p["filename"]: p["url"] for p in json.loads(manifest_path.read_text())["pages"]}
        extra = [(urls["docs__en__api__messages.md"], NEWER), (urls["changelog.md"], NEWER),
                 (f"{HOOKS_URL} x", "2026-12-08T00:00:00.000Z")]
        r = run(serve(env, SITEMAP_URL, sitemap(LASTMOD, extra=extra)), "sync")
        assert "up to date" in r.stdout, r.stdout + r.stderr
        assert requested(log) == [SITEMAP_URL]
        args = log.read_text().split("\t", 1)[1]
        assert "--compressed" in args.split() and "--max-time 15" in args

    def test_get_records_the_table_lastmod(self, probe):
        env, cache, _, log = probe
        (cache / HOOKS).unlink()
        (cache / ".code-sitemap.tsv").write_text(f"{HOOKS_URL}\t{NEWER}\n")
        r = run(env, "get", HOOKS)
        assert r.returncode == 0, r.stderr
        assert requested(log) == [PAGES[HOOKS][0]]  # get never reads the sitemap
        assert json.loads((cache / ".meta" / f"{HOOKS}.json").read_text())["sitemap_lastmod"] == NEWER

    def test_empty_cache_skips_the_check(self, harness, tmp_path):
        # The hook treats a cache holding only .meta/ and .sync.lock/ as empty when it
        # rescues a parked cache, so the first sync writes nothing else before a page.
        env, cache, manifest_path = harness
        set_manifest(manifest_path, HOOKS, lastmod=LASTMOD)
        log = tmp_path / "curl.log"
        env = serve(dict(env, CLAUDE_DOCS_SITEMAP_MINUTES="10", CURL_LOG=str(log)), SITEMAP_URL, sitemap(LASTMOD))
        run(env, "sync")
        assert SITEMAP_URL not in requested(log)
        assert not (cache / ".code-sitemap.stamp").exists()
        log.unlink()
        run(env, "sync")
        assert requested(log) == [SITEMAP_URL]

    def test_killed_sync_during_the_check_leaves_no_temp_file(self, probe, tmp_path):
        env, cache, _, _ = probe
        block = tmp_path / "curl.block"
        block.write_text("")
        env = serve(env, SITEMAP_URL, sitemap(LASTMOD))
        a = subprocess.Popen([str(FETCH), "sync"], env=dict(env, CURL_BLOCK_FILE=str(block)),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        stamp = cache / ".code-sitemap.stamp"
        deadline = time.time() + 10
        while time.time() < deadline and not stamp.exists():
            time.sleep(0.02)
        assert stamp.exists(), "sync never started the sitemap check"
        time.sleep(0.3)
        os.killpg(a.pid, signal.SIGKILL)
        a.wait(timeout=10)
        block.unlink()
        assert {p.name for p in cache.iterdir() if p.suffix != ".md"} <= {".meta", ".sync.lock", stamp.name}
        r = run(env, "sync")
        assert r.returncode == 0, r.stderr
        assert not (cache / ".sync.lock").exists()
        assert not [p for p in cache.rglob("*sitemap*") if p != stamp]


def test_changelog_pin_agrees_across_files():
    """The raw.githubusercontent.com changelog URL is hardcoded as the client exact-match
    pin (fetch-docs.sh) and in the CI fetcher (cli.py, content.py). They MUST stay byte-
    identical: a drift (e.g. a CI-side branch/repo rename) would silently stop the client
    from fetching the changelog with no other test failing."""
    import re
    root = Path(__file__).resolve().parents[2]
    pat = re.compile(r'https://raw\.githubusercontent\.com/[^\s"\')]*CHANGELOG\.md')
    urls = set()
    for rel in ("plugin/scripts/fetch-docs.sh", "scripts/fetcher/cli.py", "scripts/fetcher/content.py"):
        found = pat.findall((root / rel).read_text())
        assert found, f"no raw-github CHANGELOG URL found in {rel}"
        urls.update(found)
    assert len(urls) == 1, f"changelog pin drifted across files: {sorted(urls)}"


def test_host_allowlist_agrees_with_python_domains():
    """ALLOWED_HOSTS (shell client) and ALLOWED_DOMAINS (CI fetcher config) are two
    spellings of the same contract with no shared source. A host added to one but
    not the other drifts silently: CI would fetch (and manifest) pages the client
    then refuses, or vice versa. Lock them together like the changelog pin above."""
    import importlib.util
    import re
    root = Path(__file__).resolve().parents[2]
    m = re.search(r'^ALLOWED_HOSTS="([^"]+)"', (root / "plugin/scripts/fetch-docs.sh").read_text(), re.M)
    assert m, "ALLOWED_HOSTS not found in fetch-docs.sh"
    shell_hosts = set(m.group(1).split())
    # Load config.py directly by path — no sys.path mutation to leak into other tests.
    spec = importlib.util.spec_from_file_location(
        "fetcher_config_parity", root / "scripts" / "fetcher" / "config.py"
    )
    assert spec is not None and spec.loader is not None
    config = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(config)
    assert shell_hosts == set(config.ALLOWED_DOMAINS)
