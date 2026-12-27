"""Generalized property tests locking down all 20 shell client & installer invariants.

Offline only (fake curl shims, local file:// Git repos, temporary HOME/cache
directories) and zero external Python test dependencies (stdlib random.Random +
combinators + pytest).
"""

import hashlib
import json
import os
import pty
import random
import select
import shutil
import string
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FETCH = ROOT / "plugin" / "scripts" / "fetch-docs.sh"
DIFF = ROOT / "plugin" / "scripts" / "manifest-diff.sh"
SECTION = ROOT / "plugin" / "scripts" / "section-search.sh"
SYNC_HOOK = ROOT / "plugin" / "hooks" / "sync-docs.sh"
CONTENT_SEARCH = ROOT / "plugin" / "skills" / "claude-docs" / "scripts" / "content-search.sh"
FUZZY_SEARCH = ROOT / "plugin" / "skills" / "claude-docs" / "scripts" / "fuzzy-search.sh"
VALIDATE = ROOT / "plugin" / "skills" / "claude-docs-validate" / "scripts" / "validate-paths.sh"
PERM_EVIDENCE = ROOT / "plugin" / "skills" / "claude-docs-audit" / "scripts" / "permission-evidence.sh"
INSTALL = ROOT / "install.sh"
UNINSTALL = ROOT / "uninstall.sh"

CHANGELOG_URL = "https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md"
ALLOWED_DOC_HOSTS = ("code.claude.com", "platform.claude.com")

pytestmark = pytest.mark.skipif(
    not shutil.which("bash") or not shutil.which("jq") or not shutil.which("git"),
    reason="requires bash + jq + git",
)

NOT_ROOT = pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root ignores directory permission bits",
)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _base_path() -> str:
    parts = [os.path.dirname(shutil.which("jq") or "/usr/bin/jq"), "/usr/bin", "/bin"]
    return os.pathsep.join(dict.fromkeys(parts))


def _write_fake_validate_curl(bindir: Path, log_file: Path, status_map: dict, fail_urls=()):
    """Fake curl for validate-paths.sh that records raw argv and answers per URL."""
    script = bindir / "curl"
    status_file = bindir / "status_map.json"
    status_file.write_text(json.dumps({"status": status_map, "fail": list(fail_urls)}))
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"log = {str(log_file)!r}\n"
        f"cfg = json.load(open({str(status_file)!r}))\n"
        "args = sys.argv[1:]\n"
        "with open(log, 'a') as f:\n"
        "    f.write(json.dumps(args) + '\\n')\n"
        "url = args[-1] if args else ''\n"
        "if url in cfg['fail']:\n"
        "    sys.stdout.write('000')\n"
        "    sys.exit(28)\n"
        "code = cfg['status'].get(url, 200)\n"
        "sys.stdout.write(str(code))\n"
        "sys.exit(0)\n"
    )
    script.chmod(0o755)


def _write_fake_fetch_curl(bindir: Path, content_map: dict, log_file: Path):
    """Fake curl for fetch-docs.sh honoring -o, -w, --, -g, CURL_BLOCK_FILE, CURL_REDIRECT."""
    cmap_file = bindir / "content_map.json"
    cmap_file.write_text(json.dumps(content_map))
    script = bindir / "curl"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys, time\n"
        "blk = os.environ.get('CURL_BLOCK_FILE', '')\n"
        "while blk and os.path.exists(blk):\n"
        "    time.sleep(0.02)\n"
        "args = sys.argv[1:]\n"
        f"with open({str(log_file)!r}, 'a') as f:\n"
        "    f.write(json.dumps(args) + '\\n')\n"
        "out = None; wfmt = None; url = None\n"
        "i = 0; end_opts = False\n"
        "while i < len(args):\n"
        "    a = args[i]\n"
        "    if not end_opts and a == '--':\n"
        "        end_opts = True; i += 1; continue\n"
        "    if not end_opts and a in ('-o', '-w', '--max-time', '--max-redirs', '--proto', '--proto-redir'):\n"
        "        if a == '-o': out = args[i + 1]\n"
        "        if a == '-w': wfmt = args[i + 1]\n"
        "        i += 2; continue\n"
        "    if not end_opts and a.startswith('-'):\n"
        "        i += 1; continue\n"
        "    url = a; i += 1\n"
        "if url and url in os.environ.get('CURL_REDIRECT', '').split(','):\n"
        "    sys.exit(47)\n"
        f"cmap = json.load(open({str(cmap_file)!r}))\n"
        "if url not in cmap:\n"
        "    sys.exit(22)\n"
        "data = cmap[url].encode()\n"
        "if out:\n"
        "    open(out, 'wb').write(data)\n"
        "else:\n"
        "    sys.stdout.buffer.write(data)\n"
        "if wfmt:\n"
        "    sys.stdout.write('200\\ttext/markdown; charset=utf-8')\n"
        "sys.exit(0)\n"
    )
    script.chmod(0o755)
    return cmap_file


def _git(*args, cwd, extra_env=None):
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
        **(extra_env or {}),
    }
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
    ).stdout


def _rand_slug(rng: random.Random, lo: int = 4, hi: int = 12) -> str:
    alphabet = string.ascii_lowercase + string.digits
    return "".join(rng.choice(alphabet) for _ in range(rng.randint(lo, hi)))


# ---------------------------------------------------------------------------
# INV-SH-04, INV-SH-48, INV-SH-49: validate-paths.sh
# ---------------------------------------------------------------------------


class TestValidatePathsProperties:
    def test_malformed_and_concatenated_manifests_fail_closed(self, tmp_path):
        """INV-SH-48: invalid, empty, wrong-shape, non-object .pages, concatenated,
        or control-char manifests fail closed before curl is ever invoked."""
        bindir = tmp_path / "bin"
        bindir.mkdir()
        log = tmp_path / "curl.log"
        _write_fake_validate_curl(bindir, log, {})
        env = {"PATH": f"{bindir}{os.pathsep}{_base_path()}"}

        good_obj = '{"pages":[{"md_url":"https://code.claude.com/docs/en/ok.md"}]}'
        bad_manifests = [
            "",
            "   \n\t  ",
            "{}",
            '{"categories":{}}',
            '{"pages":123}',
            '{"pages":[123]}',
            '{"pages":["https://code.claude.com/docs/en/ok.md"]}',
            '{"pages":[{"md_url":123}]}',
            f"{good_obj}\n{good_obj}\n",
            f"{good_obj}\n{{TRUNCATED_GARBAGE\n",
            '{"pages":[{"md_url":"https://code.claude.com/docs/en/a\\nb.md"}]}',
            '{"pages":[{"md_url":"https://code.claude.com/docs/en/a\\rb.md"}]}',
        ]
        for idx, raw in enumerate(bad_manifests):
            m = tmp_path / f"bad_{idx}.json"
            m.write_text(raw)
            r = subprocess.run(
                ["bash", str(VALIDATE)],
                env={**env, "CLAUDE_DOCS_MANIFEST": str(m)},
                capture_output=True, text=True, timeout=30,
            )
            assert r.returncode != 0, (idx, raw, r.stdout, r.stderr)
            assert not log.exists(), f"curl invoked on malformed manifest #{idx}"

    def test_disallowed_urls_and_option_injection_never_reach_curl(self, tmp_path):
        """INV-SH-04: option-like md_urls, non-HTTPS schemes, disallowed hosts,
        space-joined hosts, and non-changelog raw.githubusercontent URLs are rejected
        with exit 1 and zero curl invocations."""
        rng = random.Random(404)
        bindir = tmp_path / "bin"
        bindir.mkdir()
        log = tmp_path / "curl.log"
        _write_fake_validate_curl(bindir, log, {})
        env = {"PATH": f"{bindir}{os.pathsep}{_base_path()}"}

        adversarial = [
            "--config=/etc/passwd",
            "-K/etc/passwd",
            "--proto=all",
            "-o/tmp/out",
            "-",
            "http://code.claude.com/docs/en/hooks.md",
            "file:///etc/passwd",
            "ftp://platform.claude.com/docs/en/x.md",
            "https://evil.example/docs/en/x.md",
            "https://code.claude.com.evil.example/docs/en/x.md",
            "https://user@code.claude.com/docs/en/x.md",
            "https://code.claude.com:443/docs/en/x.md",
            "https://code.claude.com platform.claude.com/x.md",
            "https://code.claude.com/docs/en/a b.md",
            "https://raw.githubusercontent.com/anthropics/claude-code/main/README.md",
            "https://raw.githubusercontent.com/anthropics/claude-code/../../evil/repo/main/CHANGELOG.md",
            f"{CHANGELOG_URL}?extra=1",
        ]
        for _ in range(10):
            adversarial.append(f"https://{_rand_slug(rng)}.example.invalid/{_rand_slug(rng)}.md")

        manifest = tmp_path / "adv.json"
        manifest.write_text(json.dumps({"pages": [{"md_url": u} for u in adversarial]}))
        r = subprocess.run(
            ["bash", str(VALIDATE)],
            env={**env, "CLAUDE_DOCS_MANIFEST": str(manifest)},
            capture_output=True, text=True, timeout=30,
        )
        assert r.returncode == 1, r.stdout + r.stderr
        assert f"Total checked: {len(adversarial)}" in r.stdout
        assert f"Broken:        {len(adversarial)}" in r.stdout
        assert not log.exists(), f"disallowed URLs reached curl: {log.read_text()}"

    def test_nul_dispatch_handles_quotes_long_urls_globs_and_failures(self, tmp_path):
        """INV-SH-04 & INV-SH-49: URLs with quotes, backslashes, curl globs, and
        >255-byte lengths pass verbatim through NUL xargs with -g and --; failures
        and timeouts always exit 1 (never 000000 or silent exit 0)."""
        rng = random.Random(4904)
        urls = [
            "https://code.claude.com/docs/en/a'b.md",
            'https://code.claude.com/docs/en/a"b.md',
            "https://platform.claude.com/docs/en/a\\b.md",
            "https://code.claude.com/docs/en/{a,b}[1-9].md",
            "https://code.claude.com/docs/en/" + "long-segment-" * 25 + ".md",
            CHANGELOG_URL,
        ]
        for _ in range(8):
            host = rng.choice(ALLOWED_DOC_HOSTS)
            urls.append(f"https://{host}/docs/en/{_rand_slug(rng, 20, 40)}/'q'\"d\".md")

        assert any(len(u) > 300 for u in urls)

        bindir = tmp_path / "bin"
        bindir.mkdir()
        log = tmp_path / "curl.log"
        _write_fake_validate_curl(bindir, log, {u: 200 for u in urls})
        env = {"PATH": f"{bindir}{os.pathsep}{_base_path()}"}
        manifest = tmp_path / "good.json"
        manifest.write_text(json.dumps({"pages": [{"md_url": u} for u in urls]}))

        r = subprocess.run(
            ["bash", str(VALIDATE)],
            env={**env, "CLAUDE_DOCS_MANIFEST": str(manifest)},
            capture_output=True, text=True, timeout=30,
        )
        assert r.returncode == 0, r.stdout + r.stderr
        assert f"Total checked: {len(urls)}" in r.stdout
        assert f"Reachable:     {len(urls)}" in r.stdout

        calls = [json.loads(line) for line in log.read_text().splitlines()]
        assert len(calls) == len(urls)
        seen_urls = set()
        for argv in calls:
            assert "--" in argv, argv
            dash_idx = argv.index("--")
            assert dash_idx == len(argv) - 2, argv
            seen_urls.add(argv[-1])
            assert any(a == "-g" or (a.startswith("-") and not a.startswith("--") and "g" in a) for a in argv[:dash_idx])
            assert "--proto" in argv and "=https" in argv
            assert "--max-redirs" in argv and "0" in argv
        assert seen_urls == set(urls)

        # Now fail one URL with curl timeout (printing 000 + rc=28) and redirect another:
        log2 = tmp_path / "curl2.log"
        _write_fake_validate_curl(
            bindir, log2,
            {u: (301 if i == 1 else 200) for i, u in enumerate(urls)},
            fail_urls=[urls[0]],
        )
        r2 = subprocess.run(
            ["bash", str(VALIDATE)],
            env={**env, "CLAUDE_DOCS_MANIFEST": str(manifest)},
            capture_output=True, text=True, timeout=30,
        )
        assert r2.returncode == 1
        assert "Unreachable:   1" in r2.stdout
        assert "Redirected:    1" in r2.stdout
        assert "000000" not in r2.stdout


# ---------------------------------------------------------------------------
# INV-SH-02, 05, 21, 30, 31, 32, 36, 49: fetch-docs.sh
# ---------------------------------------------------------------------------


class TestFetchDocsProperties:
    def _env(self, tmp_path, pages, content_map=None, generated_at="2026-01-01T00:00:00Z"):
        bindir = tmp_path / "bin"
        bindir.mkdir(parents=True, exist_ok=True)
        log = tmp_path / "curl.log"
        cmap_file = _write_fake_fetch_curl(bindir, content_map or {}, log)
        manifest = tmp_path / "paths_manifest.json"
        manifest.write_text(json.dumps({
            "schema_version": 2,
            "generated_at": generated_at,
            "pages": pages,
        }))
        cache = tmp_path / "cache"
        env = {
            **os.environ,
            "PATH": f"{bindir}{os.pathsep}{_base_path()}",
            "CLAUDE_DOCS_MANIFEST": str(manifest),
            "CLAUDE_DOCS_CACHE_DIR": str(cache),
            "CLAUDE_DOCS_SITEMAP_MINUTES": "0",
        }
        return env, cache, manifest, log, cmap_file

    def test_host_allowlist_rejects_whitespace_joined_hosts_and_uses_globoff(self, tmp_path):
        """INV-SH-02: space/tab/newline-joined allowed hosts are refused before curl,
        and valid allowed fetches always pass -g and -- to curl."""
        bad_urls = [
            "https://code.claude.com platform.claude.com/x.md",
            "https://platform.claude.com raw.githubusercontent.com/x.md",
            "https://code.claude.com\tplatform.claude.com/x.md",
            "https://code.claude.com\nhttps://platform.claude.com/x.md",
            "https://code.claude.com:443/docs/en/x.md",
            "https://user@code.claude.com/docs/en/x.md",
        ]
        good_url = "https://code.claude.com/docs/en/glob[1-9].md"
        good_body = "# Glob page\n\nSynthetic body content long enough to pass body checks.\n"
        pages = [
            {"id": f"bad-{i}", "filename": f"bad_{i}.md", "md_url": u, "sha256": sha256_text(good_body)}
            for i, u in enumerate(bad_urls)
        ] + [
            {"id": "good", "filename": "good.md", "md_url": good_url, "sha256": sha256_text(good_body)}
        ]
        env, cache, _, log, _ = self._env(tmp_path, pages, {good_url: good_body})

        for i in range(len(bad_urls)):
            r = subprocess.run(["bash", str(FETCH), "get", f"bad-{i}"], env=env, capture_output=True, text=True)
            assert r.returncode == 1
            assert "disallowed host" in r.stderr, (bad_urls[i], r.stderr)
            assert not (cache / f"bad_{i}.md").exists()
        assert not log.exists()

        r_ok = subprocess.run(["bash", str(FETCH), "get", "good"], env=env, capture_output=True, text=True)
        assert r_ok.returncode == 0, r_ok.stderr
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        assert len(calls) == 1
        argv = calls[0]
        assert "--" in argv and argv[-1] == good_url
        assert any(a == "-g" or (a.startswith("-") and not a.startswith("--") and "g" in a) for a in argv[:argv.index("--")])

    def test_filename_guard_and_safe_prune(self, tmp_path):
        """INV-SH-05: leading -, leading ., /, .., \\, whitespace, and control chars
        in manifest filename are refused before touching disk; prune passes -e/-- to grep."""
        good_body = "# Legit page\n\nSynthetic body text that is long enough to pass checks.\n"
        good_url = "https://code.claude.com/docs/en/legit.md"
        bad_names = [
            "-x.md", "-f/etc/passwd.md", "--help.md", "-",
            ".", "..", ".code-sitemap.tsv", ".meta", ".sync.lock", ".hidden.md",
            "sub/page.md", "/etc/passwd", "a..b.md", "a\\b.md",
            "has space.md", "has\ttab.md", "has\nnewline.md", "has\x07bell.md",
        ]
        pages = [
            {"id": f"p{i}", "filename": fn, "md_url": good_url, "sha256": sha256_text(good_body)}
            for i, fn in enumerate(bad_names)
        ] + [
            {"id": "legit", "filename": "claude-code__legit.md", "md_url": good_url, "sha256": sha256_text(good_body)}
        ]
        env, cache, _, log, _ = self._env(tmp_path, pages, {good_url: good_body})
        cache.mkdir(parents=True, exist_ok=True)
        sentinel = cache / ".code-sitemap.tsv"
        sentinel.write_text("https://code.claude.com/docs/en/legit\t2026-01-01T00:00:00Z\n")

        for i, fn in enumerate(bad_names):
            r = subprocess.run(["bash", str(FETCH), "get", f"p{i}"], env=env, capture_output=True, text=True)
            assert r.returncode == 1, (fn, r.stdout, r.stderr)
            assert "refusing invalid filename" in r.stderr, (fn, r.stderr)
        assert not log.exists()
        assert sentinel.read_text().startswith("https://code.claude.com/docs/en/legit\t")

        # Prune safety with dash-prefixed files in cache:
        r_get = subprocess.run(["bash", str(FETCH), "get", "legit"], env=env, capture_output=True, text=True)
        assert r_get.returncode == 0, r_get.stderr
        (cache / "-x.md").write_text("tracked-by-bad-manifest")
        (cache / "-orphan.md").write_text("unlisted")
        (cache / ".meta" / "-orphan.md.json").write_text("{}")
        r_prune = subprocess.run(["bash", str(FETCH), "prune"], env=env, capture_output=True, text=True)
        assert r_prune.returncode == 0, r_prune.stderr
        assert "invalid option" not in r_prune.stderr
        assert (cache / "claude-code__legit.md").exists()
        assert (cache / "-x.md").exists()  # listed in manifest, NOT deleted by grep flag error
        assert not (cache / "-orphan.md").exists()
        assert not (cache / ".meta" / "-orphan.md.json").exists()

    def test_sync_lock_reaps_symlinks_and_non_positive_pids(self, tmp_path):
        """INV-SH-21: dangling symlinks, live symlinks (without touching target),
        and non-positive/invalid PIDs at .sync.lock are reaped cleanly."""
        body = "# Lock test\n\nSynthetic body content long enough to pass body checks.\n"
        url = "https://code.claude.com/docs/en/lock.md"
        pages = [{"id": "lock", "filename": "lock.md", "md_url": url, "sha256": sha256_text(body)}]

        # 1. Dangling symlink
        env, cache, _, _, _ = self._env(tmp_path / "dangling", pages, {url: body})
        cache.mkdir(parents=True)
        (cache / ".sync.lock").symlink_to(tmp_path / "does_not_exist")
        r = subprocess.run(["bash", str(FETCH), "sync"], env=env, capture_output=True, text=True)
        assert r.returncode == 0 and "(1/1 fetched)" in r.stdout, r.stdout + r.stderr
        assert (cache / "lock.md").read_text() == body

        # 2. Symlink to a real directory: target directory & canary must stay intact!
        env2, cache2, _, _, _ = self._env(tmp_path / "live_link", pages, {url: body})
        cache2.mkdir(parents=True)
        victim = tmp_path / "victim_dir"
        victim.mkdir()
        canary = victim / "keep.txt"
        canary.write_text("precious")
        (cache2 / ".sync.lock").symlink_to(victim)
        r2 = subprocess.run(["bash", str(FETCH), "sync"], env=env2, capture_output=True, text=True)
        assert r2.returncode == 0 and "(1/1 fetched)" in r2.stdout, r2.stdout + r2.stderr
        assert canary.read_text() == "precious"

        # 3. Non-positive and corrupt PIDs
        for idx, bad_pid in enumerate(["0", "-1", "-42", "00", "0123", "not-a-pid", "1;echo"]):
            env3, cache3, _, _, _ = self._env(tmp_path / f"pid_{idx}", pages, {url: body})
            lock = cache3 / ".sync.lock"
            lock.mkdir(parents=True)
            (lock / "pid").write_text(f"{bad_pid}\n")
            r3 = subprocess.run(["bash", str(FETCH), "sync"], env=env3, capture_output=True, text=True)
            assert r3.returncode == 0 and "(1/1 fetched)" in r3.stdout, (bad_pid, r3.stdout, r3.stderr)
            assert not lock.exists()

    @NOT_ROOT
    def test_readonly_meta_on_adopt_only_sync_fails_cleanly(self, tmp_path):
        """INV-SH-30: read-only .meta on an adopt-only sync exits 1 with clean stderr
        and zero raw Bash redirection Permission denied errors."""
        body = "# Adopt\n\nSynthetic body content long enough to pass body checks.\n"
        url = "https://code.claude.com/docs/en/adopt.md"
        pages = [{"id": "a", "filename": "a.md", "md_url": url, "sha256": sha256_text(body)}]
        env, cache, _, _, _ = self._env(tmp_path, pages, {url: body})
        meta = cache / ".meta"
        meta.mkdir(parents=True)
        (cache / "a.md").write_text(body)  # matches manifest sha, no sidecar -> adopt
        meta.chmod(0o555)
        try:
            r = subprocess.run(["bash", str(FETCH), "sync"], env=env, capture_output=True, text=True)
            assert r.returncode == 1, r.stdout + r.stderr
            assert "up to date" not in r.stdout
            assert "could not write" in r.stderr
            assert "Permission denied" not in r.stderr
        finally:
            meta.chmod(0o755)

    def test_empty_cache_has_no_phantom_dash_and_corrupt_manifest_fails_closed(self, tmp_path):
        """INV-SH-31 & INV-SH-49: empty cache never emits hash['-'], and corrupt
        .pages entries fail closed across status/sync/get/prune without wiping cache."""
        empty_sha = sha256_text("")
        url = "https://code.claude.com/docs/en/empty.md"
        pages = [{"id": "e", "filename": "empty.md", "md_url": url, "sha256": empty_sha}]
        env, cache, manifest, _, _ = self._env(tmp_path, pages, {})
        cache.mkdir(parents=True)
        # Also test a cache containing only a symlink (find -type f matches 0 files):
        external = tmp_path / "outside.md"
        external.write_text("")
        (cache / "link.md").symlink_to(external)

        r_plan = subprocess.run(["bash", str(FETCH), "__plan"], env=env, capture_output=True, text=True)
        assert r_plan.returncode == 0
        assert r_plan.stdout.startswith("pending:missing\tempty.md\t"), r_plan.stdout

        # Corrupt manifests must fail closed on status, sync, get, and prune (preserving cache!)
        (cache / "keep.md").write_text("# Keep\n")
        corrupt = [
            '{"pages":[123]}',
            '{"pages":["a.md"]}',
            '{"pages":[{"filename":null}]}',
            '{"pages":[{"filename":""}]}',
            '{"pages":[{"filename":42}]}',
            '{"pages":[{"filename":"a.md","sha256":123}]}',
            '{"pages":[]}\n{"pages":[]}\n',
            '{"pages":[{"filename":"a.md"}]}\n{TRUNCATED',
        ]
        for raw in corrupt:
            manifest.write_text(raw)
            for cmd in (["status"], ["sync"], ["get", "a.md"], ["prune"]):
                r = subprocess.run(["bash", str(FETCH), *cmd], env=env, capture_output=True, text=True)
                assert r.returncode == 1, (raw, cmd, r.stdout, r.stderr)
            assert (cache / "keep.md").exists(), f"prune wiped cache on {raw!r}"

    def test_adopt_converges_sidecar_and_preserves_rollback_retry(self, tmp_path):
        """INV-SH-32: differing page whose cached bytes match a newer manifest must
        adopt (updating manifest_sha256 without downloading) so a subsequent rollback
        while upstream lags stays pending (rc=8) instead of settling as differs."""
        rng = random.Random(3232)
        for trial in range(4):
            body_a = f"# Page A {trial}\n\n" + _rand_slug(rng, 60, 80) + "\n"
            body_b = f"# Page B {trial}\n\n" + _rand_slug(rng, 60, 80) + "\n"
            assert body_a != body_b
            url = f"https://code.claude.com/docs/en/p{trial}.md"
            fn = f"p{trial}.md"
            tdir = tmp_path / f"trial_{trial}"

            # Step 1: m1 expects A, upstream serves B -> cached B, msha=A, differs.
            pages = [{"id": f"p{trial}", "filename": fn, "md_url": url, "sha256": sha256_text(body_a), "fetch_status": "ok"}]
            env, cache, manifest, log, cmap_file = self._env(
                tdir, pages, {url: body_b}, generated_at="2026-01-01T00:00:00Z"
            )
            r1 = subprocess.run(["bash", str(FETCH), "sync"], env=env, capture_output=True, text=True)
            assert r1.returncode == 0, r1.stderr
            meta1 = json.loads((cache / ".meta" / f"{fn}.json").read_text())
            assert meta1["manifest_sha256"] == sha256_text(body_a)
            assert meta1["content_sha256"] == sha256_text(body_b)
            assert meta1["stale_manifest"] is True

            # Step 2: m2 catches up to B -> plan MUST be adopt; sync updates sidecar with 0 downloads!
            log.unlink()
            manifest.write_text(json.dumps({
                "schema_version": 2,
                "generated_at": "2026-01-02T00:00:00Z",
                "pages": [{"id": f"p{trial}", "filename": fn, "md_url": url, "sha256": sha256_text(body_b), "fetch_status": "ok"}],
            }))
            r_plan2 = subprocess.run(["bash", str(FETCH), "__plan"], env=env, capture_output=True, text=True)
            assert r_plan2.stdout.startswith(f"adopt\t{fn}\t"), r_plan2.stdout
            r2 = subprocess.run(["bash", str(FETCH), "sync"], env=env, capture_output=True, text=True)
            assert r2.returncode == 0 and not log.exists(), r2.stdout + r2.stderr
            meta2 = json.loads((cache / ".meta" / f"{fn}.json").read_text())
            assert meta2["manifest_sha256"] == sha256_text(body_b)
            assert meta2["content_sha256"] == sha256_text(body_b)
            assert meta2["stale_manifest"] is False
            r_plan2_after = subprocess.run(["bash", str(FETCH), "__plan"], env=env, capture_output=True, text=True)
            assert r_plan2_after.stdout.startswith(f"match\t{fn}\t"), r_plan2_after.stdout

            # Step 3: m3 rolls back to A while upstream still lags serving B -> MUST stay pending!
            manifest.write_text(json.dumps({
                "schema_version": 2,
                "generated_at": "2026-01-03T00:00:00Z",
                "pages": [{"id": f"p{trial}", "filename": fn, "md_url": url, "sha256": sha256_text(body_a), "fetch_status": "ok"}],
            }))
            r_plan3 = subprocess.run(["bash", str(FETCH), "__plan"], env=env, capture_output=True, text=True)
            assert r_plan3.stdout.startswith(f"pending:changed\t{fn}\t"), r_plan3.stdout
            r3 = subprocess.run(["bash", str(FETCH), "sync"], env=env, capture_output=True, text=True)
            assert r3.returncode == 0
            assert "still served upstream in the cached version" in r3.stderr
            r_stat3 = subprocess.run(["bash", str(FETCH), "status"], env=env, capture_output=True, text=True)
            assert r_stat3.returncode == 2, r_stat3.stdout  # still pending!

            # Step 4: upstream finally serves A -> sync converges cleanly.
            cmap_file.write_text(json.dumps({url: body_a}))
            r4 = subprocess.run(["bash", str(FETCH), "sync"], env=env, capture_output=True, text=True)
            assert r4.returncode == 0 and "(1/1 fetched)" in r4.stdout
            assert subprocess.run(["bash", str(FETCH), "status"], env=env, capture_output=True, text=True).returncode == 0

    def test_sidecar_json_valid_under_arbitrary_manifest_sha256(self, tmp_path):
        """INV-SH-36: arbitrary characters in manifest sha256 never produce corrupt JSON
        in write_sidecar or mark_redirected, and never loop pending:damaged."""
        body = "# Sidecar\n\nSynthetic body content long enough to pass download checks.\n"
        # First, verify sync does not enter an infinite pending:damaged loop on quote-bearing sha256.
        for idx, qsha in enumerate(['bad"json', 'brace}{"injected":true', "single'quote"]):
            url = f"https://code.claude.com/docs/en/q{idx}.md"
            fn = f"q{idx}.md"
            pages = [{"id": f"q{idx}", "filename": fn, "md_url": url, "sha256": qsha, "fetch_status": "ok"}]
            env, cache, _, _, _ = self._env(tmp_path / f"sync_{idx}", pages, {url: body})
            r = subprocess.run(["bash", str(FETCH), "sync"], env=env, capture_output=True, text=True)
            assert r.returncode == 0, r.stderr
            meta = json.loads((cache / ".meta" / f"{fn}.json").read_text())
            assert meta["manifest_sha256"] == qsha
            assert meta["content_sha256"] == sha256_text(body)
            # Next status must settle as differs (pending == 0), NOT pending:damaged!
            r_stat = subprocess.run(["bash", str(FETCH), "status"], env=env, capture_output=True, text=True)
            assert r_stat.returncode == 0, (qsha, r_stat.stdout, r_stat.stderr)

        # Also verify both write_sidecar and mark_redirected always emit valid single-line JSON
        # even when manifest sha256 contains backslashes, quotes, tabs, or shell metacharacters.
        weird_shas = [
            'bad"json',
            'slash\\quote\\"end',
            'brace}{"injected":true',
            'tab\tand$(id)`x`',
            "single'quote",
        ]
        for idx, wsha in enumerate(weird_shas):
            url = f"https://code.claude.com/docs/en/w{idx}.md"
            fn = f"w{idx}.md"
            pages = [{"id": f"w{idx}", "filename": fn, "md_url": url, "sha256": wsha, "fetch_status": "stale"}]

            env, cache, _, _, _ = self._env(tmp_path / f"ws_{idx}", pages, {url: body})
            r = subprocess.run(["bash", str(FETCH), "get", fn], env=env, capture_output=True, text=True)
            assert r.returncode == 0, r.stderr
            raw_ws = (cache / ".meta" / f"{fn}.json").read_text()
            assert len(raw_ws.splitlines()) == 1
            meta = json.loads(raw_ws)
            assert isinstance(meta["manifest_sha256"], str) and meta["manifest_sha256"]
            assert meta["content_sha256"] == sha256_text(body)

            env_r, cache_r, _, _, _ = self._env(tmp_path / f"mr_{idx}", pages, {url: body})
            r_red = subprocess.run(
                ["bash", str(FETCH), "get", fn],
                env={**env_r, "CURL_REDIRECT": url},
                capture_output=True, text=True,
            )
            assert r_red.returncode == 1
            raw_mr = (cache_r / ".meta" / f"{fn}.json").read_text()
            assert len(raw_mr.splitlines()) == 1
            meta_r = json.loads(raw_mr)
            assert isinstance(meta_r["redirected_sha256"], str) and meta_r["redirected_sha256"]


# ---------------------------------------------------------------------------
# INV-SH-15: manifest-diff.sh
# ---------------------------------------------------------------------------


class TestManifestDiffEnclosingRepo:
    @pytest.mark.parametrize("rel_clone", [".claude-code-docs", "nested/sub/docs"])
    @pytest.mark.parametrize("as_json", [False, True])
    def test_missing_git_never_mutates_enclosing_shallow_repo(self, tmp_path, rel_clone, as_json):
        """INV-SH-15: when CLAUDE_DOCS_CLONE lacks its own .git inside a shallow
        enclosing repo (e.g. $HOME dotfiles), manifest-diff.sh fails cleanly without
        running git fetch --unshallow on the enclosing repo."""
        origin = tmp_path / "origin"
        origin.mkdir()
        _git("init", "-q", "-b", "main", cwd=origin)
        for v in ("v1", "v2"):
            (origin / "dotfile").write_text(v + "\n")
            _git("add", ".", cwd=origin)
            _git("commit", "-qm", v, cwd=origin)

        home = tmp_path / "home"
        _git("clone", "--depth", "1", "-q", f"file://{origin}", str(home), cwd=tmp_path)
        assert _git("rev-parse", "--is-shallow-repository", cwd=home).strip() == "true"

        clone_dir = home / rel_clone
        clone_dir.mkdir(parents=True)
        (clone_dir / "paths_manifest.json").write_text(
            json.dumps({"schema_version": 2, "pages": [{"id": "a", "sha256": "111"}]})
        )
        head_before = _git("rev-parse", "HEAD", cwd=home).strip()

        args = ["bash", str(DIFF), "--since", "7d"] + (["--json"] if as_json else [])
        r = subprocess.run(
            args,
            env={**os.environ, "CLAUDE_DOCS_CLONE": str(clone_dir)},
            capture_output=True, text=True, timeout=30,
        )
        assert r.returncode == 1
        assert r.stdout == ""
        assert "not a git repository" in r.stderr.lower()
        assert _git("rev-parse", "--is-shallow-repository", cwd=home).strip() == "true"
        assert _git("rev-parse", "HEAD", cwd=home).strip() == head_before


# ---------------------------------------------------------------------------
# INV-SH-22, INV-SH-23, INV-SH-26: sync-docs.sh
# ---------------------------------------------------------------------------


class TestSyncDocsHookProperties:
    def _make_origin(self, tmp_path: Path) -> Path:
        origin = tmp_path / "origin"
        origin.mkdir(parents=True, exist_ok=True)
        (origin / "paths_manifest.json").write_text(json.dumps({"pages": [{"id": "p1"}]}))
        _git("init", "-q", "-b", "main", cwd=origin)
        _git("add", ".", cwd=origin)
        _git("commit", "-qm", "init", cwd=origin)
        return origin

    def _hook_env(self, home: Path, origin: Path, extra=None):
        env = {
            **os.environ,
            "HOME": str(home),
            "CLAUDE_DOCS_TEST": "1",
            "CLAUDE_DOCS_REPO_URL": f"file://{origin}",
            "CLAUDE_DOCS_HOOK_BUDGET": "40",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
        }
        if extra:
            env.update(extra)
        return env

    @pytest.mark.parametrize("budget", ["08", "09", "008", "009", "010", "00", "0000"])
    def test_leading_zero_hook_budget_parsed_base_10(self, tmp_path, budget):
        """INV-SH-26: leading zeros in CLAUDE_DOCS_HOOK_BUDGET never trigger Bash
        octal arithmetic errors."""
        origin = self._make_origin(tmp_path / f"orig_{budget}")
        home = tmp_path / f"home_{budget}"
        home.mkdir()
        r = subprocess.run(
            ["bash", str(SYNC_HOOK)],
            env=self._hook_env(home, origin, {"CLAUDE_DOCS_HOOK_BUDGET": budget}),
            capture_output=True, text=True, timeout=60,
        )
        assert r.returncode == 0
        assert r.stderr == "", r.stderr
        assert "installed" in json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]

    @pytest.mark.parametrize("populated", [True, False], ids=["populated-cache", "scaffold-only-cache"])
    def test_rescue_preserves_live_fetch_sync_lock(self, tmp_path, populated):
        """INV-SH-22: pruning dead swap orphans never deletes a live fetch-docs.sh
        .sync.lock (preserving its plan/pending/results work files)."""
        origin = self._make_origin(tmp_path)
        home = tmp_path / "home"
        home.mkdir()
        subprocess.run(["bash", str(SYNC_HOOK)], env=self._hook_env(home, origin), check=True, capture_output=True)
        docs = home / ".claude-code-docs"
        cache = docs / "cache"
        cache.mkdir(exist_ok=True)
        if populated:
            (cache / "existing.md").write_text("# Existing\n")

        # Dead orphan with parked cache/
        orphan = home / ".claude-code-docs.old.4194301"
        (orphan / "cache").mkdir(parents=True)
        (orphan / "cache" / "parked.md").write_text("# Parked\n")

        # Start a REAL fetch-docs.sh sync held open on CURL_BLOCK_FILE
        bindir = tmp_path / "bin"
        bindir.mkdir()
        url = "https://code.claude.com/docs/en/live.md"
        body = "# Live\n\nSynthetic body content long enough to pass body checks.\n"
        log = tmp_path / "curl.log"
        _write_fake_fetch_curl(bindir, {url: body}, log)
        manifest = tmp_path / "sync_manifest.json"
        manifest.write_text(json.dumps({
            "schema_version": 2,
            "generated_at": "2026-01-01T00:00:00Z",
            "pages": [{"id": "live", "filename": "live.md", "md_url": url, "sha256": sha256_text(body)}],
        }))
        block = tmp_path / "curl.block"
        block.write_text("")
        fetch_env = {
            **os.environ,
            "PATH": f"{bindir}{os.pathsep}{_base_path()}",
            "CLAUDE_DOCS_MANIFEST": str(manifest),
            "CLAUDE_DOCS_CACHE_DIR": str(cache),
            "CLAUDE_DOCS_SITEMAP_MINUTES": "0",
            "CURL_BLOCK_FILE": str(block),
        }
        sync_proc = subprocess.Popen(
            ["bash", str(FETCH), "sync"], env=fetch_env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        lock = cache / ".sync.lock"
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and not (lock / "pending").exists():
                time.sleep(0.02)
            assert (lock / "pending").exists(), "live fetch-docs.sh sync never reached fetch pool"

            # Run sync-docs.sh while live fetch-docs.sh holds .sync.lock
            r_hook = subprocess.run(
                ["bash", str(SYNC_HOOK)], env=self._hook_env(home, origin),
                capture_output=True, text=True, timeout=60,
            )
            assert r_hook.returncode == 0
            assert (lock / "pid").exists() and (lock / "results").exists()
            if populated:
                assert (cache / "existing.md").exists()
                assert not orphan.exists()  # install won by design, orphan pruned
            else:
                assert orphan.exists()  # orphan preserved while live sync finishes
        finally:
            block.unlink(missing_ok=True)
            out, err = sync_proc.communicate(timeout=30)
        assert sync_proc.returncode == 0, out + err
        assert (cache / "live.md").read_text() == body

    def test_delayed_heal_session_never_deletes_successor_heal_lock(self, tmp_path):
        """INV-SH-23 (HEAL_LOCK): a delayed Session A whose stale heal lock was reaped
        and replaced by Session B never removes Session B's live lock on EXIT."""
        origin = self._make_origin(tmp_path)
        home = tmp_path / "home"
        home.mkdir()
        subprocess.run(["bash", str(SYNC_HOOK)], env=self._hook_env(home, origin), check=True, capture_output=True)
        docs = home / ".claude-code-docs"
        shutil.rmtree(docs / ".git")
        (docs / "paths_manifest.json").unlink()

        pause = tmp_path / "pause"
        pause.write_text("")
        heal_lock = home / ".claude-code-docs.heal.lock"
        proc_a = subprocess.Popen(
            ["bash", str(SYNC_HOOK)],
            env=self._hook_env(home, origin, {"CLAUDE_DOCS_TEST_PAUSE_BEFORE_SWAP_IN": str(pause)}),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and (docs.exists() or not (heal_lock / "pid").exists()):
                time.sleep(0.05)
            assert (heal_lock / "pid").read_text().strip() == str(proc_a.pid)

            # Simulate >2 min pause: Session B reaps A's stale lock and creates its own.
            shutil.rmtree(heal_lock)
            heal_lock.mkdir()
            (heal_lock / "pid").write_text(f"{os.getpid()}\n")
            (heal_lock / "owner").write_text("session_B")
        finally:
            pause.unlink(missing_ok=True)
            proc_a.communicate(timeout=30)

        assert proc_a.returncode == 0
        assert heal_lock.is_dir(), "Session A deleted Session B's fresh HEAL_LOCK!"
        assert (heal_lock / "owner").read_text() == "session_B"
        assert (heal_lock / "pid").read_text().strip() == str(os.getpid())

    def test_delayed_install_session_never_deletes_successor_install_lock(self, tmp_path):
        """INV-SH-23 (INSTALL_LOCK): a delayed first-run clone whose stale install lock
        was reaped and replaced by Session B never removes Session B's live lock."""
        origin = self._make_origin(tmp_path)
        home = tmp_path / "home"
        home.mkdir()
        block = tmp_path / "clone.block"
        block.write_text("")

        bindir = tmp_path / "bin"
        bindir.mkdir()
        real_git = shutil.which("git")
        (bindir / "git").write_text(
            "#!/bin/bash\n"
            f'if [ "$1" = clone ]; then while [ -e "{block}" ]; do sleep 0.05; done; fi\n'
            f'exec "{real_git}" "$@"\n'
        )
        (bindir / "git").chmod(0o755)

        install_lock = home / ".claude-code-docs.install.lock"
        proc_a = subprocess.Popen(
            ["bash", str(SYNC_HOOK)],
            env=self._hook_env(home, origin, {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"}),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and not (install_lock / "pid").exists():
                time.sleep(0.05)
            assert (install_lock / "pid").read_text().strip() == str(proc_a.pid)

            # Simulate >2 min pause: Session B reaps and owns a fresh INSTALL_LOCK.
            shutil.rmtree(install_lock)
            install_lock.mkdir()
            (install_lock / "pid").write_text(f"{os.getpid()}\n")
            (install_lock / "owner").write_text("session_B")
        finally:
            block.unlink(missing_ok=True)
            proc_a.communicate(timeout=30)

        assert proc_a.returncode == 0
        assert install_lock.is_dir(), "Session A deleted Session B's fresh INSTALL_LOCK!"
        assert (install_lock / "owner").read_text() == "session_B"


# ---------------------------------------------------------------------------
# INV-SH-12: install.sh and uninstall.sh
# ---------------------------------------------------------------------------


LEGACY_SETTINGS = {
    "hooks": {
        "PreToolUse": [
            {"matcher": "Read", "hooks": [{"type": "command", "command": "~/.claude-code-docs/claude-docs-helper.sh hook-check"}]},
            {"matcher": "Bash", "hooks": [{"type": "command", "command": "~/bin/keep.sh"}]},
        ]
    }
}


def _run_pty_script(script: Path, home: Path, send_bytes=None):
    master, slave = pty.openpty()
    try:
        proc = subprocess.Popen(
            ["bash", str(script)],
            env={"HOME": str(home), "PATH": _base_path()},
            stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        os.close(slave)
        err, deadline = b"", time.monotonic() + 15
        while b"(y/N): " not in err and proc.poll() is None and time.monotonic() < deadline:
            if select.select([proc.stderr], [], [], 0.1)[0]:
                chunk = os.read(proc.stderr.fileno(), 4096)
                if not chunk:
                    break
                err += chunk
        if send_bytes is None:
            os.close(master)
            master = -1
        else:
            os.write(master, send_bytes)
        # Drain pty master alongside stdout/stderr: on macOS/BSD, bash 3.2's
        # read -n 1 restore calls tcsetattr(0, TCSADRAIN, ...), which blocks
        # until echoed bytes are read from the master fd.
        out = b""
        master_open = master >= 0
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
        if master >= 0:
            os.close(master)
    return proc.returncode, (out + rest_out).decode(), (err + rest_err).decode()


class TestInstallerResilience:
    @NOT_ROOT
    def test_readonly_commands_dir_warns_and_still_cleans_settings(self, tmp_path):
        """INV-SH-12: read-only ~/.claude/commands warns cleanly and still cleans
        legacy hooks from settings.json in both uninstall.sh and install.sh."""
        for name, script, interactive in [
            ("uninstall", UNINSTALL, False),
            ("install", INSTALL, True),
        ]:
            home = tmp_path / name
            cmd_dir = home / ".claude" / "commands"
            cmd_dir.mkdir(parents=True)
            (cmd_dir / "docs.md").write_text("claude-docs-helper\n")
            settings = home / ".claude" / "settings.json"
            settings.write_text(json.dumps(LEGACY_SETTINGS))
            cmd_dir.chmod(0o555)
            try:
                if interactive:
                    rc, out, err = _run_pty_script(script, home, send_bytes=b"y\n")
                else:
                    r = subprocess.run(
                        ["bash", str(script)],
                        env={"HOME": str(home), "PATH": _base_path()},
                        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
                    )
                    rc, out, err = r.returncode, r.stdout, r.stderr
                assert rc == 0, (name, out, err)
                assert "Warning: could not remove legacy /docs command" in out, out
                hooks = json.loads(settings.read_text())["hooks"]["PreToolUse"]
                assert hooks == [LEGACY_SETTINGS["hooks"]["PreToolUse"][1]], hooks
            finally:
                cmd_dir.chmod(0o755)

    def test_interactive_pty_eof_does_not_abort_before_cleanup(self, tmp_path):
        """INV-SH-12: EOF on interactive read -n 1 exits 0 cleanly; uninstall.sh still
        cleans legacy settings.json and prints closing instructions."""
        home_u = tmp_path / "u_eof"
        (home_u / ".claude-code-docs").mkdir(parents=True)
        (home_u / ".claude").mkdir(parents=True)
        settings_u = home_u / ".claude" / "settings.json"
        settings_u.write_text(json.dumps(LEGACY_SETTINGS))
        rc_u, out_u, err_u = _run_pty_script(UNINSTALL, home_u, send_bytes=None)
        assert rc_u == 0, err_u
        assert (home_u / ".claude-code-docs").is_dir()
        assert json.loads(settings_u.read_text())["hooks"]["PreToolUse"] == [LEGACY_SETTINGS["hooks"]["PreToolUse"][1]]
        assert "Uninstall complete." in out_u

        home_i = tmp_path / "i_eof"
        (home_i / ".claude").mkdir(parents=True)
        settings_i = home_i / ".claude" / "settings.json"
        settings_i.write_text(json.dumps(LEGACY_SETTINGS))
        rc_i, out_i, err_i = _run_pty_script(INSTALL, home_i, send_bytes=None)
        assert rc_i == 0, err_i
        assert "After installing the plugin" in out_i


# ---------------------------------------------------------------------------
# INV-SH-42, INV-SH-43: section-search.sh
# ---------------------------------------------------------------------------


class TestSectionSearchProperties:
    def test_broad_query_silences_broken_pipe_stderr(self, tmp_path):
        """INV-SH-42: >64KB match set piped into head -n 80 emits zero stderr."""
        pages = [
            {
                "filename": f"page_{i:04d}.md",
                "title": f"Alpha topic {i:04d} " + "padding " * 15,
                "headings": [{"text": f"Alpha section {i:04d} " + "detail " * 12, "level": 2}],
            }
            for i in range(600)
        ]
        idx = tmp_path / "search_index.json"
        idx.write_text(json.dumps({"pages": pages}))
        r = subprocess.run(
            ["bash", str(SECTION), "alpha"],
            env={"PATH": _base_path(), "CLAUDE_DOCS_INDEX": str(idx)},
            capture_output=True, text=True, timeout=30,
        )
        assert r.returncode == 0
        assert r.stderr == "", r.stderr
        lines = r.stdout.splitlines()
        assert len(lines) == 81 and "more matches not shown" in lines[-1]

    @pytest.mark.parametrize("raw", [
        "",
        "{}",
        '{"pages":[123]}',
        '{"pages":[{"filename":"a.md","title":"Alpha"},123]}',
        '{"pages":[{"filename":"a.md","headings":[123]}]}',
        '{"pages":[{"filename":"a.md","headings":"bad"}]}',
        '{"pages":[{"filename":42,"title":"Alpha"}]}',
        '{"pages":[{"filename":"a.md","title":"Alpha"}]}\n{"pages":[]}\n',
        '{"pages":[{"filename":"a.md","title":"Alpha"}]}\n{TRUNCATED',
    ])
    def test_corrupt_index_always_exits_2_without_raw_jq_stderr(self, tmp_path, raw):
        """INV-SH-43: any corrupt index exits 2 with empty stdout and clean stderr."""
        idx = tmp_path / "bad_index.json"
        idx.write_text(raw)
        r = subprocess.run(
            ["bash", str(SECTION), "alpha"],
            env={"PATH": _base_path(), "CLAUDE_DOCS_INDEX": str(idx)},
            capture_output=True, text=True, timeout=30,
        )
        assert r.returncode == 2, (raw, r.stdout, r.stderr)
        assert r.stdout == ""
        assert "jq: error" not in r.stderr


# ---------------------------------------------------------------------------
# INV-SH-44: content-search.sh
# ---------------------------------------------------------------------------


class TestContentSearchProperties:
    def test_valid_index_zero_matches_without_cache_exits_0(self, tmp_path):
        """INV-SH-44: valid search_index.json + missing cache + 0 matches exits 0
        quietly; missing/corrupt index + missing cache still exits 1 with error."""
        rng = random.Random(4401)
        idx = tmp_path / "search_index.json"
        idx.write_text(json.dumps({
            "schema_version": 2,
            "pages": [{
                "filename": "claude-code__alpha.md",
                "id": "claude-code/alpha",
                "title": "Alpha guide",
                "headings": [{"text": "Alpha", "level": 1}],
                "terms": {"alpha": 3},
                "word_count": 50,
            }],
        }))
        absent_cache = tmp_path / "no_such_cache"
        env = {
            "PATH": _base_path(),
            "CLAUDE_DOCS_INDEX": str(idx),
            "CLAUDE_DOCS_CACHE_DIR": str(absent_cache),
        }
        for _ in range(8):
            q = "zzz" + _rand_slug(rng, 8, 14)
            r = subprocess.run(["bash", str(CONTENT_SEARCH), q], env=env, capture_output=True, text=True, timeout=30)
            assert (r.returncode, r.stdout, r.stderr) == (0, "", ""), (q, r)

        # Corrupt or missing index + missing cache STILL fails with exit 1
        for bad in (None, "", '{"pages":[123]}'):
            bad_idx = tmp_path / "missing_or_bad.json"
            if bad is None:
                bad_idx.unlink(missing_ok=True)
            else:
                bad_idx.write_text(bad)
            r_bad = subprocess.run(
                ["bash", str(CONTENT_SEARCH), "alpha"],
                env={**env, "CLAUDE_DOCS_INDEX": str(bad_idx)},
                capture_output=True, text=True, timeout=30,
            )
            assert r_bad.returncode == 1
            assert "No search index or cache found" in r_bad.stderr

    def test_cache_hits_preserves_defining_line_boost_for_spaced_filenames(self, tmp_path):
        """INV-SH-44: cached filenames containing spaces keep the defining-line boost."""
        cache = tmp_path / "cache"
        cache.mkdir()
        body = "# Page with `MY_SPECIAL_VAR`\n\n| `MY_SPECIAL_VAR` | Configures the feature |\n"
        pages = []
        for fn in ("no_space.md", "has space.md", "two  spaces.md"):
            (cache / fn).write_text(body)
            pages.append({
                "filename": fn,
                "id": fn[:-3],
                "title": "Identical title",
                "headings": [{"text": "Identical title", "level": 1}],
                "terms": {"identical": 2},
                "word_count": 100,
            })
        # Filler pages so IDF > 0
        for i in range(15):
            fn = f"filler_{i:02d}.md"
            (cache / fn).write_text("unrelated filler content\n")
            pages.append({
                "filename": fn,
                "id": fn[:-3],
                "title": f"Filler {i}",
                "headings": [{"text": f"Filler {i}", "level": 1}],
                "terms": {"filler": 2},
                "word_count": 100,
            })
        idx = tmp_path / "search_index.json"
        idx.write_text(json.dumps({"schema_version": 2, "pages": pages}))
        r = subprocess.run(
            ["bash", str(CONTENT_SEARCH), "MY_SPECIAL_VAR"],
            env={
                "PATH": _base_path(),
                "CLAUDE_DOCS_INDEX": str(idx),
                "CLAUDE_DOCS_CACHE_DIR": str(cache),
            },
            capture_output=True, text=True, timeout=30,
        )
        assert r.returncode == 0 and r.stderr == "", r.stderr
        scores = {line.split("\t")[0]: float(line.split("\t")[2]) for line in r.stdout.splitlines()}
        assert scores["has space.md"] == scores["no_space.md"], scores
        assert scores["two  spaces.md"] == scores["no_space.md"], scores
        assert scores["has space.md"] > 0.5, scores  # boosted, not unboosted


# ---------------------------------------------------------------------------
# INV-SH-45: fuzzy-search.sh
# ---------------------------------------------------------------------------


class TestFuzzySearchProperties:
    @pytest.mark.parametrize("raw", [
        "",
        "{}",
        '{"pages":[123]}',
        '{"pages":[{"filename":"hooks.md","title":"Hooks"},123]}',
        '{"pages":[{"filename":123,"title":"Hooks"}]}',
        '{"pages":[{"filename":"hooks.md","title":123}]}',
        '{"pages":[{"filename":"hooks.md","title":"Hooks"}]}\n{"pages":[]}\n',
        '{"pages":[{"filename":"hooks.md","title":"Hooks"}]}\n{TRUNCATED',
    ])
    def test_corrupt_manifest_exits_1_cleanly(self, tmp_path, raw):
        """INV-SH-45: corrupt manifests exit 1 with empty stdout and no raw jq stderr."""
        m = tmp_path / "bad_manifest.json"
        m.write_text(raw)
        r = subprocess.run(
            ["bash", str(FUZZY_SEARCH), "hooks"],
            env={"PATH": _base_path(), "CLAUDE_DOCS_MANIFEST": str(m)},
            capture_output=True, text=True, timeout=30,
        )
        assert r.returncode == 1, (raw, r.stdout, r.stderr)
        assert r.stdout == ""
        assert "jq: error" not in r.stderr


# ---------------------------------------------------------------------------
# INV-SH-47: permission-evidence.sh
# ---------------------------------------------------------------------------


class TestPermissionEvidenceProperties:
    HEADINGS = {
        "permissions": ["Wildcard patterns", "Settings precedence", "Project allow rules and workspace trust"],
        "settings-reference": ["`permissions`", "`permissions.allow`"],
        "memory": ["How CLAUDE.md files load"],
    }

    def _build_fixture(self, clone: Path, cache: Path, permissions_extra: str = ""):
        clone.mkdir(parents=True, exist_ok=True)
        cache.mkdir(parents=True, exist_ok=True)
        rows = []
        for i, (key, headings) in enumerate(self.HEADINGS.items()):
            fn = f"claude-code__{key}.md"
            lines = ["# Top", "Intro"]
            for h in headings:
                lines.append(f"## {h}")
                if key == "permissions" and h == "Wildcard patterns" and permissions_extra:
                    lines.append(permissions_extra)
                lines.extend([f"evidence for {h}", "CRITICAL QUALIFICATION", "## Other", "unrelated"])
            (cache / fn).write_text("\n".join(lines) + "\n")
            rows.append({
                "filename": fn,
                "url": f"https://code.claude.com/docs/en/topic-{i}",
                "title": key,
            })
        (clone / "paths_manifest.json").write_text(json.dumps({"pages": rows}))

    @pytest.mark.parametrize("fence", ["```", "~~~"])
    @pytest.mark.parametrize("inner_indent", ["    ", "     ", "        ", "\t"])
    def test_four_plus_space_or_tab_fence_cannot_prematurely_close_block(self, tmp_path, fence, inner_indent):
        """INV-SH-47: per CommonMark, a closing fence indented 4+ spaces or a tab
        inside a fenced code block does NOT close the fence, so a following # comment
        never truncates the wanted section."""
        clone = tmp_path / "clone"
        cache = tmp_path / "cache"
        sample = (
            f"{fence}markdown\n"
            f"{inner_indent}{fence}\n"
            "# Shell comment inside sample\n"
            "QUALIFIER_INSIDE_SAMPLE\n"
            f"{fence}\n"
        )
        self._build_fixture(clone, cache, permissions_extra=sample)
        r = subprocess.run(
            ["bash", str(PERM_EVIDENCE)],
            env={**os.environ, "CLAUDE_DOCS_CLONE": str(clone), "CLAUDE_DOCS_CACHE_DIR": str(cache)},
            capture_output=True, text=True, timeout=10,
        )
        assert r.returncode == 0, r.stderr
        assert "QUALIFIER_INSIDE_SAMPLE" in r.stdout
        assert r.stdout.count("CRITICAL QUALIFICATION") == 6

    @pytest.mark.parametrize("indent", ["", " ", "  ", "   "])
    def test_zero_to_three_space_fences_still_protect_embedded_headings(self, tmp_path, indent):
        """INV-SH-47: CommonMark 0..3-space fences still open and close normally."""
        clone = tmp_path / "clone"
        cache = tmp_path / "cache"
        sample = f"{indent}```text\n## Other\n{indent}```\n"
        self._build_fixture(clone, cache, permissions_extra=sample)
        r = subprocess.run(
            ["bash", str(PERM_EVIDENCE)],
            env={**os.environ, "CLAUDE_DOCS_CLONE": str(clone), "CLAUDE_DOCS_CACHE_DIR": str(cache)},
            capture_output=True, text=True, timeout=10,
        )
        assert r.returncode == 0, r.stderr
        assert r.stdout.count("CRITICAL QUALIFICATION") == 6

    def test_cache_dir_named_dash_enters_dot_slash_dash_not_oldpwd(self, tmp_path):
        """INV-SH-47: CLAUDE_DOCS_CACHE_DIR='-' enters ./- cleanly without jumping to
        OLDPWD or leaking OLDPWD onto stdout."""
        work = tmp_path / "work"
        oldpwd = tmp_path / "oldpwd_decoy"
        oldpwd.mkdir()
        clone = tmp_path / "clone"
        dash_cache = work / "-"
        self._build_fixture(clone, dash_cache)
        r = subprocess.run(
            ["bash", str(PERM_EVIDENCE)],
            cwd=work,
            env={
                **os.environ,
                "CLAUDE_DOCS_CLONE": str(clone),
                "CLAUDE_DOCS_CACHE_DIR": "-",
                "OLDPWD": str(oldpwd),
            },
            capture_output=True, text=True, timeout=10,
        )
        assert r.returncode == 0, r.stderr
        assert str(oldpwd) not in r.stdout
        assert r.stdout.count("CRITICAL QUALIFICATION") == 6

    @pytest.mark.skipif(not shutil.which("mawk"), reason="requires mawk")
    @pytest.mark.parametrize("indent", ["", " ", "  ", "   "])
    def test_mawk_zero_to_three_space_fences_protect_embedded_headings(self, tmp_path, indent):
        """Verifier #2: mawk 1.3.4 must strip all 2- and 3-space fence indents cleanly."""
        clone = tmp_path / "clone"
        cache = tmp_path / "cache"
        sample = f"{indent}```text\n## Other\n{indent}```\n"
        self._build_fixture(clone, cache, permissions_extra=sample)
        bindir = tmp_path / "bin"
        bindir.mkdir()
        (bindir / "awk").symlink_to(shutil.which("mawk"))
        r = subprocess.run(
            ["bash", str(PERM_EVIDENCE)],
            env={
                **os.environ,
                "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
                "CLAUDE_DOCS_CLONE": str(clone),
                "CLAUDE_DOCS_CACHE_DIR": str(cache),
            },
            capture_output=True, text=True, timeout=10,
        )
        assert r.returncode == 0, r.stderr
        assert r.stdout.count("CRITICAL QUALIFICATION") == 6

