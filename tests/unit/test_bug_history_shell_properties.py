"""Generalized property tests covering the bug history of the shell client,
search scripts, validator, config discovery, SessionStart hook, and installer/uninstaller.

Uses deterministic stdlib generative fuzzing (random.Random) and combinators —
no third-party test generators, no network calls, fast offline execution.
Every property asserts a universal invariant over a generated input domain and
cites the historical commit SHA(s) and release(s) it generalizes.
"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import json
import os
import random
import re
import shlex
import shutil
import stat
import subprocess
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGIN_DIR = REPO_ROOT / "plugin"
FETCH_SH = PLUGIN_DIR / "scripts" / "fetch-docs.sh"
MANIFEST_DIFF_SH = PLUGIN_DIR / "scripts" / "manifest-diff.sh"
PROJECT_SEARCH_SH = PLUGIN_DIR / "scripts" / "project-search.sh"
SECTION_SEARCH_SH = PLUGIN_DIR / "scripts" / "section-search.sh"
CONTENT_SEARCH_SH = PLUGIN_DIR / "skills" / "claude-docs" / "scripts" / "content-search.sh"
FUZZY_SEARCH_SH = PLUGIN_DIR / "skills" / "claude-docs" / "scripts" / "fuzzy-search.sh"
VALIDATE_PATHS_SH = PLUGIN_DIR / "skills" / "claude-docs-validate" / "scripts" / "validate-paths.sh"
DISCOVER_CONFIG_SH = PLUGIN_DIR / "skills" / "claude-docs-audit" / "scripts" / "discover-config.sh"
SYNC_DOCS_SH = PLUGIN_DIR / "hooks" / "sync-docs.sh"
INSTALL_SH = REPO_ROOT / "install.sh"
UNINSTALL_SH = REPO_ROOT / "uninstall.sh"

HAS_JQ = bool(shutil.which("jq"))
HAS_GIT = bool(shutil.which("git"))
HAS_BASH = bool(shutil.which("bash"))

pytestmark = pytest.mark.skipif(not (HAS_BASH and HAS_JQ), reason="requires bash and jq")

# ---------------------------------------------------------------------------
# Shared helpers & mocks
# ---------------------------------------------------------------------------

def _sha256(data: bytes | str) -> str:
    raw = data.encode() if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _valid_md(rng: random.Random, tag: str = "doc") -> str:
    words = [f"{tag}{rng.randint(1, 9999)}" for _ in range(rng.randint(12, 24))]
    return f"# Title {tag}\n\n" + " ".join(words) + "\n"


def _git(*args: str, cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    base_env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "GIT_AUTHOR_NAME": "tester",
        "GIT_AUTHOR_EMAIL": "tester@example.invalid",
        "GIT_COMMITTER_NAME": "tester",
        "GIT_COMMITTER_EMAIL": "tester@example.invalid",
    }
    if env:
        base_env.update(env)
    return subprocess.run(
        ["git", *args], cwd=cwd, env=base_env, check=True, capture_output=True, text=True, timeout=30
    )


def _write_fake_curl(bindir: Path) -> Path:
    """Install a deterministic fake curl script supporting fetch-docs.sh and validate-paths.sh."""
    bindir.mkdir(parents=True, exist_ok=True)
    curl = bindir / "curl"
    curl.write_text(
        r'''#!/usr/bin/env python3
import base64, json, os, signal, sys

args = sys.argv[1:]
out = None
url = None
wfmt = None
head_only = False
i = 0
while i < len(args):
    a = args[i]
    if a in ("-o", "-w", "--max-time", "--max-redirs", "--proto", "--proto-redir"):
        if a == "-o":
            out = args[i + 1]
        elif a == "-w":
            wfmt = args[i + 1]
        i += 2
        continue
    if a.startswith("-") and not a.startswith("--") and "I" in a:
        head_only = True
        i += 1
        continue
    if a.startswith("-"):
        i += 1
        continue
    url = a
    i += 1

log_path = os.environ.get("FAKE_CURL_LOG")
if log_path:
    with open(log_path, "a") as fh:
        fh.write(json.dumps({"url": url, "args": args}) + "\n")

if os.environ.get("FAKE_CURL_OFFLINE") == "1":
    sys.exit(6)

kill_urls = set(filter(None, os.environ.get("FAKE_CURL_KILL_PARENT", "").split(",")))
if url in kill_urls:
    os.kill(os.getppid(), signal.SIGKILL)
    sys.exit(0)

status_map = json.loads(os.environ.get("FAKE_CURL_STATUS") or "{}")
if head_only:
    code = str(status_map.get(url, "200"))
    if code == "000":
        sys.exit(28)
    sys.stdout.write(code)
    sys.exit(0)

redirect_urls = set(filter(None, os.environ.get("FAKE_CURL_REDIRECT", "").split(",")))
if url in redirect_urls:
    sys.exit(47)

http_err_urls = set(filter(None, os.environ.get("FAKE_CURL_HTTP_ERROR", "").split(",")))
if url in http_err_urls:
    sys.exit(22)

content_map = json.loads(open(os.environ["FAKE_CURL_CONTENT"]).read()) if os.environ.get("FAKE_CURL_CONTENT") else {}
b64_map = json.loads(open(os.environ["FAKE_CURL_B64"]).read()) if os.environ.get("FAKE_CURL_B64") else {}
if url in b64_map:
    body = base64.b64decode(b64_map[url])
elif url in content_map:
    body = content_map[url].encode()
else:
    sys.exit(22)

status = int(status_map.get(url, 200))
if status >= 400:
    sys.exit(22)

ctype_map = json.loads(os.environ.get("FAKE_CURL_CTYPE") or "{}")
if url in ctype_map:
    ctype = ctype_map[url] or ""
elif url and url.endswith(".xml"):
    ctype = "application/xml"
elif url and url.endswith("/CHANGELOG.md"):
    ctype = "text/plain; charset=utf-8"
else:
    ctype = "text/markdown; charset=utf-8"

no_file = set(filter(None, os.environ.get("FAKE_CURL_NO_FILE", "").split(",")))
if out and url not in no_file:
    with open(out, "wb") as fh:
        fh.write(body)
elif not out:
    sys.stdout.buffer.write(body)

if wfmt:
    sys.stdout.write(f"{status}\t{ctype}")
sys.exit(0)
''',
        encoding="utf-8",
    )
    curl.chmod(0o755)
    return curl


def _fetch_env(
    tmp_path: Path,
    manifest_data: dict | str,
    content_map: dict[str, str] | None = None,
    b64_map: dict[str, str] | None = None,
    extra: dict[str, str] | None = None,
) -> tuple[dict[str, str], Path, Path, Path]:
    bindir = tmp_path / "bin"
    _write_fake_curl(bindir)
    manifest = tmp_path / "paths_manifest.json"
    if isinstance(manifest_data, str):
        manifest.write_text(manifest_data, encoding="utf-8")
    else:
        manifest.write_text(json.dumps(manifest_data), encoding="utf-8")
    cache = tmp_path / "cache"
    cmap = tmp_path / "content_map.json"
    cmap.write_text(json.dumps(content_map or {}), encoding="utf-8")
    bmap = tmp_path / "b64_map.json"
    bmap.write_text(json.dumps(b64_map or {}), encoding="utf-8")
    log = tmp_path / "curl.log"
    env = {
        **os.environ,
        "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
        "CLAUDE_DOCS_MANIFEST": str(manifest),
        "CLAUDE_DOCS_CACHE_DIR": str(cache),
        "CLAUDE_DOCS_SITEMAP_MINUTES": "0",
        "FAKE_CURL_CONTENT": str(cmap),
        "FAKE_CURL_B64": str(bmap),
        "FAKE_CURL_LOG": str(log),
    }
    if extra:
        env.update(extra)
    return env, manifest, cache, log


def _run_fetch(env: dict[str, str], *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(FETCH_SH), *args], env=env, capture_output=True, text=True, timeout=30
    )


def _curl_calls(log: Path) -> list[dict]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines() if line.strip()]


# ---------------------------------------------------------------------------
# 1. fetch-docs.sh property tests
# ---------------------------------------------------------------------------


def test_prop_fetch_filename_traversal_always_refused(tmp_path):
    """Universal invariant: ANY manifest filename containing '/', '..', or empty
    is refused before curl runs and never writes outside or inside cache.

    Generalizes: v0.4.2 path-traversal fix (a0443162, c5fd4228) and
    v2.0.1 manifest filename traversal guard (42a3e764).
    """
    rng = random.Random(4201)
    url = "https://code.claude.com/docs/en/hooks.md"
    # Empty filename is rejected upfront by require_manifest() before any fetch
    empty_env, _, empty_cache, empty_log = _fetch_env(
        tmp_path / "empty_fn",
        {"pages": [{"id": "id-empty", "filename": "", "md_url": url, "sha256": _sha256("x" * 80)}]},
        {url: _valid_md(rng)},
    )
    r_empty = _run_fetch(empty_env, "get", "id-empty")
    assert r_empty.returncode == 1
    assert "malformed .pages" in r_empty.stderr or "refusing invalid filename" in r_empty.stderr
    assert _curl_calls(empty_log) == []
    assert not empty_cache.exists() or not any(empty_cache.rglob("*.md"))

    bad_names = ["..", "../escape.md", "a/b.md", "/etc/passwd", "foo/../bar.md", "a..b.md", "..hidden.md"]
    for i in range(32):
        seg1 = f"seg{rng.randint(0, 99)}"
        seg2 = f"file{i}.md"
        variant = rng.choice([
            f"{seg1}/{seg2}",
            f"../{seg1}/{seg2}",
            f"{seg1}..{seg2}",
            f"/{seg1}/{seg2}",
            f"./{seg2}",
            f"{seg1}/../{seg2}",
        ])
        bad_names.append(variant)

    pages = [{"id": f"id-{i}", "filename": name, "md_url": url, "sha256": _sha256("x" * 80)}
             for i, name in enumerate(bad_names)]
    env, _, cache, log = _fetch_env(tmp_path, {"pages": pages}, {url: _valid_md(rng)})

    def _check_bad(item: tuple[int, str]) -> None:
        i, name = item
        r = _run_fetch(env, "get", f"id-{i}")
        assert r.returncode == 1, f"expected refusal for filename={name!r}, got rc={r.returncode}"
        assert "refusing invalid filename" in r.stderr, f"missing refusal message for {name!r}: {r.stderr!r}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_check_bad, enumerate(bad_names)))
    assert _curl_calls(log) == [], "curl must never be invoked for invalid filenames"
    assert not cache.exists() or not any(cache.rglob("*.md"))


def test_prop_fetch_scheme_host_allowlist_and_rawgithub_pin(tmp_path):
    """Universal invariant: fetch-docs.sh refuses EVERY non-HTTPS scheme, EVERY
    host outside {code.claude.com, platform.claude.com, raw.githubusercontent.com},
    and EVERY raw.githubusercontent.com URL other than the exact changelog pin,
    before touching curl; accepted URLs always pass --proto =https and --max-redirs 0.

    Generalizes: v2.0.0 HTTPS-only guard (63e8636d), redirect + raw-github
    allowlist bypass (00a967a1), and v2.0.2 host-allowlist parity (bbdac5d9).
    """
    rng = random.Random(4202)
    allowed_changelog = "https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md"
    disallowed_urls: list[str] = []

    # Non-HTTPS schemes on allowlisted hosts
    for scheme in ("http", "ftp", "file", "gopher", "ws", "HTTPS", "data"):
        host = rng.choice(["code.claude.com", "platform.claude.com"])
        disallowed_urls.append(f"{scheme}://{host}/docs/en/page-{rng.randint(1, 99)}.md")

    # Host spoofing / suffix / prefix / userinfo / port tricks
    spoof_hosts = [
        "evil.example.com",
        "code.claude.com.evil.example",
        "evilcode.claude.com",
        "sub.code.claude.com",
        "docs.anthropic.com",
        "docs.claude.com",
        "code.claude.com:443",
        "user@code.claude.com",
        "code.claude.com@evil.example",
        "platform.claude.com.attacker.test",
    ]
    for h in spoof_hosts:
        disallowed_urls.append(f"https://{h}/docs/en/hooks.md")
    for i in range(15):
        rand_host = f"h{rng.randint(10, 99)}.{rng.choice(['claude.com', 'anthropic.com', 'example.org'])}"
        disallowed_urls.append(f"https://{rand_host}/docs/en/p{i}.md")

    # raw.githubusercontent.com traversal / branch / query / fragment / case mutations
    raw_mutations = [
        "https://raw.githubusercontent.com/anthropics/claude-code/../../attacker/evil/main/x.md",
        "https://raw.githubusercontent.com/anthropics/claude-code/main/../evil/CHANGELOG.md",
        "https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md?raw=1",
        "https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md#top",
        "https://raw.githubusercontent.com/anthropics/claude-code/main/README.md",
        "https://raw.githubusercontent.com/anthropics/claude-code/dev/CHANGELOG.md",
        "https://raw.githubusercontent.com/attacker/claude-code/main/CHANGELOG.md",
        "https://raw.githubusercontent.com/anthropics/claude-code/main/changelog.md",
        "https://raw.githubusercontent.com/anthropics/claude-code/main//CHANGELOG.md",
    ]
    for i in range(10):
        raw_mutations.append(
            f"https://raw.githubusercontent.com/anthropics/claude-code/main/{'../' * rng.randint(1, 3)}evil{i}/CHANGELOG.md"
        )
    disallowed_urls.extend(raw_mutations)

    good_urls = [
        "https://code.claude.com/docs/en/hooks.md",
        "https://platform.claude.com/docs/en/api/messages.md",
        allowed_changelog,
    ]
    good_bodies = {u: _valid_md(rng, f"ok{i}") for i, u in enumerate(good_urls)}

    pages = []
    for i, u in enumerate(disallowed_urls):
        pages.append({"id": f"bad-{i}", "filename": f"bad_{i}.md", "md_url": u, "sha256": _sha256("x" * 80)})
    for i, u in enumerate(good_urls):
        pages.append({"id": f"good-{i}", "filename": f"good_{i}.md", "md_url": u, "sha256": _sha256(good_bodies[u])})

    env, _, _, log = _fetch_env(tmp_path, {"pages": pages}, good_bodies)

    def _check_disallowed(item: tuple[int, str]) -> None:
        i, u = item
        r = _run_fetch(env, "get", f"bad-{i}")
        assert r.returncode == 1, f"allowed disallowed URL {u!r}"
        assert "refusing" in r.stderr, f"missing refusal message for {u!r}: {r.stderr!r}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_check_disallowed, enumerate(disallowed_urls)))
    assert _curl_calls(log) == [], "curl must never be called for disallowed URLs"

    for i, u in enumerate(good_urls):
        r = _run_fetch(env, "get", f"good-{i}")
        assert r.returncode == 0, f"failed valid URL {u!r}: {r.stderr}"

    calls = _curl_calls(log)
    assert len(calls) == len(good_urls)
    for call in calls:
        a = call["args"]
        assert "--max-redirs" in a and a[a.index("--max-redirs") + 1] == "0", call
        assert "--proto" in a and a[a.index("--proto") + 1] == "=https", call
        assert "--proto-redir" in a and a[a.index("--proto-redir") + 1] == "=https", call


def test_prop_fetch_manifest_schema_guard_and_zero_page_prune(tmp_path):
    """Universal invariant: ANY non-object, missing-.pages, corrupt, empty,
    whitespace-only, or v1-schema manifest fails closed across all subcommands;
    an empty valid {"pages": []} manifest refuses prune without wiping cache.

    Generalizes: v2.0.0 jq 1.6 empty-input guard (4947cc9f) and
    fail-closed .pages / 0-page prune guards (eca9ab11).
    """
    rng = random.Random(4203)
    bad_manifests = [
        "",
        "   \n\t\n",
        "null",
        "[]",
        "true",
        "123",
        '"hello"',
        "{",
        "{}",
        '{"pages": null}',
        '{"pages": {}}',
        '{"pages": "x"}',
        '{"pages": 42}',
        '{"categories": {"a": []}, "metadata": {"total": 1}}',
        '{"pages": [}',
    ]
    for i in range(10):
        # Random non-array values for .pages or random non-object top-levels
        val = rng.choice([rng.randint(-100, 100), f"s{i}", True, False, None, {"k": i}])
        bad_manifests.append(json.dumps({"pages": val}) if i % 2 == 0 else json.dumps(val))

    def _check_bad_manifest(item: tuple[int, str]) -> None:
        i, raw = item
        case_dir = tmp_path / f"bad_{i}"
        case_dir.mkdir()
        env, _, _, _ = _fetch_env(case_dir, raw)
        for sub in ("status", "sync", "prune"):
            r = _run_fetch(env, sub)
            assert r.returncode == 1, f"subcommand {sub!r} accepted bad manifest {raw!r}: stdout={r.stdout!r}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_check_bad_manifest, enumerate(bad_manifests)))

    # Valid empty manifest: prune must refuse and preserve all cached files.
    empty_dir = tmp_path / "empty_pages"
    empty_dir.mkdir()
    env, _, cache, _ = _fetch_env(empty_dir, {"pages": []})
    cache.mkdir(parents=True)
    kept = []
    for i in range(5):
        p = cache / f"keep_{i}.md"
        p.write_text(f"# Keep {i}\n")
        kept.append(p)
    r = _run_fetch(env, "prune")
    assert r.returncode == 1 and "refusing to prune" in r.stderr
    assert all(p.exists() for p in kept)


def test_prop_fetch_download_problem_universal_classification(tmp_path):
    """Universal invariant: download_problem (__check_download) rejects EVERY
    non-200 status, disallowed Content-Type, <50 non-blank bytes, gzip payload,
    <html/<!doctype in first 512 bytes, BOM/comment-prefixed HTML/XML start,
    '# Page Not Found', and short heading-less error body; accepts valid Markdown.

    Generalizes: v3.0.0 client raw-bytes download validation (9de07e08).
    """
    rng = random.Random(4204)
    cases: list[tuple[bytes, str, str, bool, str]] = []

    # 1. Non-200 HTTP codes with otherwise valid markdown
    for code in ("201", "204", "301", "302", "304", "403", "404", "429", "500", "503"):
        cases.append((_valid_md(rng, f"c{code}").encode(), code, "text/markdown", False, f"http-{code}"))

    # 2. Disallowed Content-Types with mixed casing & parameters
    for ctype in (
        "text/html", "TEXT/HTML; charset=utf-8", "application/xhtml+xml",
        "application/xml", "text/xml", "application/json", "application/zip",
        "application/pdf", "image/png", "audio/mpeg", "video/mp4", "font/woff2",
    ):
        cases.append((_valid_md(rng, "ct").encode(), "200", ctype, False, f"ctype-{ctype}"))

    # 3. Empty / whitespace-padded < 50 non-blank bytes
    for n in (0, 1, 10, 49):
        pad = "".join(rng.choice(" \t\r\n") for _ in range(rng.randint(0, 80)))
        body = (pad + "a" * n + pad).encode()
        cases.append((body, "200", "text/markdown", False, f"short-{n}"))

    # 4. Gzip payloads (valid gzip and raw magic 1f8b)
    for i in range(5):
        cases.append((gzip.compress(_valid_md(rng, f"gz{i}").encode()), "200", "text/markdown", False, f"gzip-{i}"))
    cases.append((b"\x1f\x8b" + b"x" * 120, "200", "text/markdown", False, "gzip-magic"))

    # 5. <html or <!doctype anywhere in first 512 bytes (mixed case)
    for tag in ("<html", "<HTML", "<HtMl", "<!doctype", "<!DOCTYPE", "<!DocType"):
        prefix = "x" * rng.randint(0, 400)
        body = (prefix + tag + " lang='en'>" + "y" * 200).encode()
        cases.append((body, "200", "text/markdown", False, f"inline-{tag}"))

    # 6. BOM / whitespace / closed HTML comments preceding HTML/XML tags
    bom = b"\xef\xbb\xbf"
    for open_tag in (b"<?xml version='1.0'?>", b"<head>", b"<body>", b"<!ENTITY x>"):
        ws = b" \t\r\n" * rng.randint(0, 4)
        comments = b"".join(b"<!-- c" + str(k).encode() + b" -->" for k in range(rng.randint(0, 3)))
        body = (bom * rng.randint(0, 2)) + ws + comments + ws + open_tag + b"z" * 120
        cases.append((body, "200", "text/markdown", False, f"lead-{open_tag.decode()}"))
    # Unclosed HTML comment extending past byte 512
    cases.append((bom + b"<!-- " + b"a" * 600 + b" -->\n# Real Heading\n" + b"b" * 100, "200", "text/markdown", False, "unclosed-comment"))

    # 7. '# Page Not Found' H1 (random case, CR, trailing spaces)
    for h1 in ("# Page Not Found", "# PAGE NOT FOUND  ", "# page not found\r"):
        body = (f"intro\n{h1}\n" + "body words " * 20).encode()
        cases.append((body, "200", "text/markdown", False, "h1-pnf"))

    # 8. Short (<300 non-blank) heading-less error messages
    for phrase in ("page not found", "404 Not Found", "not found", "Temporarily Unavailable", "under maintenance"):
        body = (f"Sorry, this resource is {phrase}. " + "details " * 8).encode()
        cases.append((body, "200", "text/markdown", False, f"soft404-{phrase}"))

    # 9. Valid Markdown bodies (including >=50 non-blank, safe ctypes, NUL-free, valid headings,
    #    and error phrases WITH a real heading or >=300 non-blank bytes)
    for i in range(20):
        ctype = rng.choice(["text/markdown; charset=utf-8", "text/plain", ""])
        md = _valid_md(rng, f"valid{i}")
        if i % 4 == 0:
            md += "\nNote: 404 not found is handled by retry.\n"
        if i % 5 == 0:
            # <html after byte 512 is allowed
            md += ("filler " * 90) + "\n```html\n<html></html>\n```\n"
        cases.append((md.encode(), "200", ctype, True, f"good-{i}"))

    # Run all cases in a single bash loop invoking fetch-docs.sh __check_download for speed
    payload_dir = tmp_path / "bodies"
    payload_dir.mkdir()
    manifest_rows = []
    for i, (body, code, ctype, expected_ok, label) in enumerate(cases):
        p = payload_dir / f"b{i}.bin"
        p.write_bytes(body)
        manifest_rows.append((p, code, ctype, expected_ok, label))

    script = "\n".join(
        f'out=$({shlex.quote(str(FETCH_SH))} __check_download {shlex.quote(str(p))} {shlex.quote(code)} {shlex.quote(ctype)}); '
        f'printf "%s\\t%d\\t%s\\n" {shlex.quote(label)} $? "$out"'
        for p, code, ctype, _, label in manifest_rows
    )
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
    lines = r.stdout.splitlines()
    assert len(lines) == len(cases), f"output line mismatch: {len(lines)} vs {len(cases)}, stderr={r.stderr}"
    for line, (_, _, _, expected_ok, label) in zip(lines, manifest_rows):
        got_label, rc_s, reason = line.split("\t", 2)
        assert got_label == label
        rc = int(rc_s)
        if expected_ok:
            assert rc == 0 and reason == "", f"good case {label} falsely rejected: rc={rc} reason={reason!r}"
        else:
            assert rc == 1 and reason != "", f"bad case {label} falsely accepted: rc={rc}"


def test_prop_fetch_bad_download_preserves_cached_file_and_sidecar(tmp_path):
    """Universal invariant: when a differing download fails download_problem,
    the existing cached file and sidecar stay byte-for-byte identical and
    stderr includes 'Source: <md_url>'.

    Generalizes: v3.0.0 bad-download preservation (9de07e08).
    """
    rng = random.Random(4205)
    bad_payloads = [
        (b"", "200", "text/markdown"),
        (b"<html><body>502 Bad Gateway</body></html>" + b" " * 80, "200", "text/markdown"),
        (gzip.compress(b"# Compressed\n" + b"x" * 100), "200", "text/markdown"),
        (b"# Page Not Found\n" + b"word " * 30, "200", "text/markdown"),
        (b'{"error": "rate limited", "padding": "' + b"a" * 80 + b'"}', "200", "application/json"),
        (_valid_md(rng, "s201").encode(), "201", "text/markdown"),
    ]
    # Add 14 more random bad cases
    for i in range(14):
        kind = rng.choice(["short", "html", "xml", "ctype"])
        if kind == "short":
            bad_payloads.append((b"short" * rng.randint(0, 6), "200", "text/markdown"))
        elif kind == "html":
            bad_payloads.append((f"<!-- c{i} --><!DOCTYPE html>" + "x" * 100, "200", "text/markdown"))
            bad_payloads[-1] = (bad_payloads[-1][0].encode(), "200", "text/markdown")
        elif kind == "xml":
            bad_payloads.append((b"\xef\xbb\xbf<?xml version='1.0'?><err>" + b"e" * 80 + b"</err>", "200", "text/markdown"))
        else:
            bad_payloads.append((_valid_md(rng, f"ct{i}").encode(), "200", rng.choice(["text/html", "image/png", "application/pdf"])))

    pages = []
    b64_map = {}
    status_map = {}
    ctype_map = {}
    for i, (body, code, ctype) in enumerate(bad_payloads):
        url = f"https://code.claude.com/docs/en/p{i}.md"
        pages.append({"id": f"p{i}", "filename": f"claude-code__p{i}.md", "md_url": url, "sha256": _sha256(f"expected-{i}")})
        b64_map[url] = base64.b64encode(body).decode()
        status_map[url] = int(code)
        ctype_map[url] = ctype

    env, _, cache, _ = _fetch_env(
        tmp_path,
        {"generated_at": "2026-12-20T00:00:00Z", "pages": pages},
        b64_map=b64_map,
        extra={"FAKE_CURL_STATUS": json.dumps(status_map), "FAKE_CURL_CTYPE": json.dumps(ctype_map)},
    )
    (cache / ".meta").mkdir(parents=True)
    orig_files: dict[Path, bytes] = {}
    for i in range(len(bad_payloads)):
        fname = f"claude-code__p{i}.md"
        fp = cache / fname
        mp = cache / ".meta" / f"{fname}.json"
        content = _valid_md(rng, f"orig{i}").encode()
        fp.write_bytes(content)
        sidecar = json.dumps({
            "manifest_sha256": _sha256(f"old-{i}"),
            "content_sha256": _sha256(content),
            "manifest_generated_at": "2026-12-19T00:00:00Z",
            "sitemap_lastmod": "",
            "fetched_at": "2026-12-19T01:00:00Z",
            "stale_manifest": False,
        }).encode()
        mp.write_bytes(sidecar)
        orig_files[fp] = content
        orig_files[mp] = sidecar

    def _check_get(item):
        i, page = item
        r = _run_fetch(env, "get", page["filename"])
        assert r.returncode == 1, f"bad download {i} unexpectedly succeeded"
        assert f"Source: {page['md_url']}" in r.stderr, f"missing Source fallback URL for {i}: {r.stderr!r}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_check_get, enumerate(pages)))

    for path, before in orig_files.items():
        assert path.read_bytes() == before, f"{path.name} was modified by failed download"


def test_prop_fetch_state_machine_partition_and_status_accounting(tmp_path):
    """Universal invariant: plan_pages partitions EVERY syncable page into the
    exact state in {match, adopt, differs, gone, pending:missing|damaged|changed|recheck|probe},
    and status satisfies cached + pending + gone == syncable, stale == differs,
    and exit code == (2 if pending > 0 else 0).

    Generalizes: v3.0.0 content_sha256 damage detection, next-manifest recheck,
    redirected stale skip, lost-sidecar adopt, and sitemap probe (9de07e08).
    """
    rng = random.Random(4206)
    all_states = [
        "match", "adopt", "differs", "gone",
        "pending:missing", "pending:damaged", "pending:changed", "pending:recheck", "pending:probe",
    ]

    def _run_sm_trial(trial: int) -> None:
        trng = random.Random(4206 + trial)
        tdir = tmp_path / f"trial_{trial}"
        tdir.mkdir()
        gen = f"2026-12-{10 + (trial % 15):02d}T12:00:00Z"
        old_gen = "2026-12-01T00:00:00Z"
        cache = tdir / "cache"
        meta = cache / ".meta"
        meta.mkdir(parents=True)

        pages = []
        expected_state: dict[str, str] = {}
        sitemap_lines = []

        n_pages = trng.randint(10, 18)
        for i in range(n_pages):
            st = all_states[i] if i < len(all_states) else trng.choice(all_states)
            fname = f"claude-code__p{i}.md"
            url = f"https://code.claude.com/docs/en/p{i}"
            md_url = f"{url}.md"
            m_content = _valid_md(trng, f"m{trial}_{i}")
            m_sha = _sha256(m_content)
            other_content = _valid_md(trng, f"o{trial}_{i}")
            other_sha = _sha256(other_content)
            fetch_status = "ok"
            mlm = "2026-12-05"

            if st == "match":
                (cache / fname).write_text(m_content)
                (meta / f"{fname}.json").write_text(json.dumps({
                    "manifest_sha256": m_sha, "content_sha256": m_sha,
                    "manifest_generated_at": gen, "sitemap_lastmod": "",
                }))
            elif st == "adopt":
                (cache / fname).write_text(m_content)
                if trng.random() < 0.5:
                    (meta / f"{fname}.json").write_text("{corrupt")
            elif st == "differs":
                (cache / fname).write_text(other_content)
                (meta / f"{fname}.json").write_text(json.dumps({
                    "manifest_sha256": m_sha, "content_sha256": other_sha,
                    "manifest_generated_at": gen, "sitemap_lastmod": "",
                }))
            elif st == "gone":
                fetch_status = "stale"
                (meta / f"{fname}.json").write_text(json.dumps({
                    "manifest_sha256": "", "content_sha256": "",
                    "redirected_sha256": m_sha,
                }))
            elif st == "pending:missing":
                pass
            elif st == "pending:damaged":
                (cache / fname).write_text(trng.choice(["", "# trunc\n", other_content + "corrupted"]))
                (meta / f"{fname}.json").write_text(json.dumps({
                    "manifest_sha256": m_sha, "content_sha256": other_sha,
                    "manifest_generated_at": gen, "sitemap_lastmod": "",
                }))
            elif st == "pending:changed":
                (cache / fname).write_text(other_content)
                (meta / f"{fname}.json").write_text(json.dumps({
                    "manifest_sha256": _sha256(f"older-{i}"), "content_sha256": other_sha,
                    "manifest_generated_at": gen, "sitemap_lastmod": "",
                }))
            elif st == "pending:recheck":
                (cache / fname).write_text(other_content)
                (meta / f"{fname}.json").write_text(json.dumps({
                    "manifest_sha256": m_sha, "content_sha256": other_sha,
                    "manifest_generated_at": old_gen, "sitemap_lastmod": "",
                }))
            elif st == "pending:probe":
                (cache / fname).write_text(m_content)
                (meta / f"{fname}.json").write_text(json.dumps({
                    "manifest_sha256": m_sha, "content_sha256": m_sha,
                    "manifest_generated_at": gen, "sitemap_lastmod": "2026-12-06",
                }))
                sitemap_lines.append(f"{url}\t2026-12-18")

            pages.append({
                "id": f"id-{i}", "filename": fname, "url": url, "md_url": md_url,
                "sha256": m_sha, "fetch_status": fetch_status, "lastmod": mlm,
            })
            expected_state[fname] = st

        pages.append({
            "id": "failed-page", "filename": "claude-code__failed.md",
            "url": "https://code.claude.com/docs/en/failed",
            "md_url": "https://code.claude.com/docs/en/failed.md",
            "sha256": None, "fetch_status": "failed",
        })
        if sitemap_lines:
            (cache / ".code-sitemap.tsv").write_text("\n".join(sitemap_lines) + "\n")

        env, _, _, _ = _fetch_env(tdir, {"generated_at": gen, "pages": pages})
        plan_r = _run_fetch(env, "__plan")
        assert plan_r.returncode == 0, plan_r.stderr
        got_states = {}
        for line in plan_r.stdout.splitlines():
            parts = line.split("\t")
            got_states[parts[1]] = parts[0]
        assert got_states == expected_state, f"trial {trial}: mismatch {got_states} != {expected_state}"

        st_r = _run_fetch(env, "status")
        counts = {}
        for line in st_r.stdout.splitlines():
            k, v = line.split(":", 1)
            counts[k.strip()] = int(v.strip())
        exp_cached = sum(1 for s in expected_state.values() if s in ("match", "adopt", "differs"))
        exp_stale = sum(1 for s in expected_state.values() if s == "differs")
        exp_pending = sum(1 for s in expected_state.values() if s.startswith("pending:"))
        exp_gone = sum(1 for s in expected_state.values() if s == "gone")
        assert counts["manifest pages"] == n_pages + 1
        assert counts["syncable"] == n_pages
        assert counts["cached"] == exp_cached
        assert counts["pending"] == exp_pending
        assert counts["stale"] == exp_stale
        assert counts["cached"] + counts["pending"] + exp_gone == counts["syncable"]
        assert st_r.returncode == (2 if exp_pending > 0 else 0)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_run_sm_trial, range(15)))


def test_prop_fetch_parallel_sanitization_long_urls_and_killed_worker(tmp_path):
    """Universal invariant: arbitrary CLAUDE_DOCS_PARALLEL strings never stall or
    crash sync; >260-byte manifest lines (exceeding BSD xargs -I 255B cap) sync
    cleanly; a SIGKILLed parallel fetch does not fail sibling fetches.

    Generalizes: v2.0.1 portable worker pool + PARALLEL sanitization (42a3e764),
    v2.0.2 xargs -0 pool (bbdac5d9), and v3.0.0 killed-worker accounting (9de07e08).
    """
    rng = random.Random(4207)
    bad_parallels = ["", "0", "-5", "abc", " 4 ", "1;touch_x", "2.5", "3"]
    for idx, pval in enumerate(bad_parallels):
        cdir = tmp_path / f"par_{idx}"
        cdir.mkdir()
        # Construct a >260-byte URL line to break any BSD xargs -I 255-byte limit
        long_slug = "segment-" + ("a" * 180) + f"-{idx}"
        url = f"https://code.claude.com/docs/en/{long_slug}.md"
        body = _valid_md(rng, f"long{idx}")
        pages = [{"id": f"p{idx}", "filename": f"claude-code__long_{idx}.md", "md_url": url, "sha256": _sha256(body)}]
        env, _, cache, _ = _fetch_env(cdir, {"generated_at": "2026-12-20T00:00:00Z", "pages": pages}, {url: body},
                                      extra={"CLAUDE_DOCS_PARALLEL": pval})
        r = _run_fetch(env, "sync")
        assert r.returncode == 0, f"PARALLEL={pval!r} failed: {r.stderr}"
        assert (cache / f"claude-code__long_{idx}.md").read_text() == body

    # Killed worker accounting: 1 of 6 pages kills its child via SIGKILL
    kdir = tmp_path / "kill_case"
    kdir.mkdir()
    pages = []
    cmap = {}
    for i in range(6):
        u = f"https://code.claude.com/docs/en/k{i}.md"
        b = _valid_md(rng, f"k{i}")
        cmap[u] = b
        pages.append({"id": f"k{i}", "filename": f"claude-code__k{i}.md", "md_url": u, "sha256": _sha256(b)})
    env, _, cache, _ = _fetch_env(
        kdir, {"generated_at": "2026-12-20T00:00:00Z", "pages": pages}, cmap,
        extra={"CLAUDE_DOCS_PARALLEL": "3", "FAKE_CURL_KILL_PARENT": pages[2]["md_url"]},
    )
    r = _run_fetch(env, "sync")
    assert r.returncode == 0, r.stderr
    assert "(5/6 fetched)" in r.stdout, r.stdout
    for i in range(6):
        exists = (cache / f"claude-code__k{i}.md").exists()
        assert exists == (i != 2)


def test_prop_fetch_lock_reap_readonly_and_tmp_orphan_prune(tmp_path):
    """Universal invariant: dead-PID, stale-pidless, unreadable-000, and stale
    plain-file poison locks are reaped cleanly; a read-only cache exits 1 with
    read-only message (never fake contention); prune removes >60m .tmp.* orphans
    and keeps fresh ones; owner-checked release never deletes another PID's lock.

    Generalizes: v2.0.2 sync lock rework (cc38a05b, 5b586740, 3ce886ed, e590709a),
    v2.0.2 .tmp.* prune (bbdac5d9), and v3.0.0 read-only cache reporting (9de07e08).
    """
    rng = random.Random(4208)
    url = "https://code.claude.com/docs/en/lock.md"
    body = _valid_md(rng, "lock")
    manifest = {"generated_at": "2026-12-20T00:00:00Z", "pages": [
        {"id": "p1", "filename": "claude-code__lock.md", "md_url": url, "sha256": _sha256(body)}
    ]}

    for mode in ("dead_pid", "stale_pidless", "unreadable_dir", "stale_plain_file"):
        cdir = tmp_path / f"lock_{mode}"
        cdir.mkdir()
        env, _, cache, _ = _fetch_env(cdir, manifest, {url: body})
        cache.mkdir(parents=True)
        lock = cache / ".sync.lock"
        old_ts = time.time() - 3 * 3600
        if mode == "dead_pid":
            lock.mkdir()
            (lock / "pid").write_text("999999\n")
        elif mode == "stale_pidless":
            lock.mkdir()
            os.utime(lock, (old_ts, old_ts))
        elif mode == "unreadable_dir":
            lock.mkdir()
            os.utime(lock, (old_ts, old_ts))
            lock.chmod(0o000)
        elif mode == "stale_plain_file":
            lock.write_text("poison\n")
            os.utime(lock, (old_ts, old_ts))

        try:
            r = _run_fetch(env, "sync")
            assert r.returncode == 0, f"mode={mode}: rc={r.returncode} stderr={r.stderr}"
            assert (cache / "claude-code__lock.md").read_text() == body
            assert not lock.exists(), f"mode={mode}: lock leaked"
        finally:
            if lock.exists() and lock.is_dir():
                lock.chmod(0o700)

    # Read-only cache: sync and get report read-only (exit 1), status still reads (exit 2).
    if os.geteuid() != 0:
        rdir = tmp_path / "readonly"
        rdir.mkdir()
        env, _, cache, _ = _fetch_env(rdir, manifest, {url: body})
        (cache / ".meta").mkdir(parents=True)
        cache.chmod(0o555)
        try:
            rs = _run_fetch(env, "sync")
            assert rs.returncode == 1 and "cannot write to the cache directory" in rs.stderr
            assert "already running" not in rs.stdout
            rg = _run_fetch(env, "get", "claude-code__lock.md")
            assert rg.returncode == 1 and "cannot write to the cache directory" in rg.stderr and f"Source: {url}" in rg.stderr
            rst = _run_fetch(env, "status")
            assert rst.returncode == 2
        finally:
            cache.chmod(0o755)

    # Orphan .tmp.* prune: >60min removed, fresh preserved
    pdir = tmp_path / "prune_tmp"
    pdir.mkdir()
    env, _, cache, _ = _fetch_env(pdir, manifest, {url: body})
    (cache / ".meta").mkdir(parents=True)
    old_tmps = []
    fresh_tmps = []
    old_t = time.time() - 90 * 60
    for i in range(6):
        f_old = cache / f".tmp.old_{i}.123"
        f_old.write_text("stale")
        os.utime(f_old, (old_t, old_t))
        old_tmps.append(f_old)
        f_fresh = cache / f".tmp.fresh_{i}.456"
        f_fresh.write_text("inflight")
        fresh_tmps.append(f_fresh)
    r = _run_fetch(env, "prune")
    assert r.returncode == 0
    assert all(not p.exists() for p in old_tmps)
    assert all(p.exists() for p in fresh_tmps)

    # Owner-checked release: an evicted sync whose lock was replaced by a successor
    # must NOT remove the successor's lock when its EXIT trap fires.
    sdir = tmp_path / "stolen_lock"
    (sdir / ".sync.lock").mkdir(parents=True)
    (sdir / ".sync.lock" / "pid").write_text("12345678\n")
    rel_cmd = (
        f'CACHE_DIR={shlex.quote(str(sdir))}; LOCK_DIR="$CACHE_DIR/.sync.lock"; SYNC_LOCK_HELD=1\n'
        f'eval "$(sed -n "/^release_sync_lock()/,/^}}/p" {shlex.quote(str(FETCH_SH))})"\n'
        'release_sync_lock\n'
    )
    assert subprocess.run(["bash", "-c", rel_cmd], capture_output=True, timeout=10).returncode == 0
    assert (sdir / ".sync.lock" / "pid").read_text().strip() == "12345678"

    # Distinct rc=2 on pid-write backout (e.g. umask 0777 makes newly created dir unwritable)
    if os.geteuid() != 0:
        bdir = tmp_path / "backout"
        bdir.mkdir()
        bo_cmd = (
            f'CACHE_DIR={shlex.quote(str(bdir))}; LOCK_DIR="$CACHE_DIR/.sync.lock"; SYNC_LOCK_HELD=0\n'
            f'eval "$(sed -n "/^release_sync_lock()/,/^}}/p" {shlex.quote(str(FETCH_SH))})"\n'
            f'eval "$(sed -n "/^acquire_sync_lock()/,/^}}/p" {shlex.quote(str(FETCH_SH))})"\n'
            'umask 0777; acquire_sync_lock; rc=$?; umask 0022; echo "$rc"\n'
        )
        rb = subprocess.run(["bash", "-c", bo_cmd], capture_output=True, text=True, timeout=10)
        assert rb.stdout.strip() == "2", f"expected backout rc=2, got {rb.stdout!r} err={rb.stderr!r}"
        assert not (bdir / ".sync.lock").exists(), "pidless lock left behind after backout"


def test_prop_fetch_redirect_and_unchanged_recheck_invariants(tmp_path):
    """Universal invariant: redirected carried-forward (stale) pages record
    redirected_sha256 (even with empty sidecar) and stop being pending until
    manifest sha256 changes; ok pages stay pending; unchanged upstream copy
    after manifest advance exits 0 on get, stays pending, and isn't a failure.

    Generalizes: v3.0.0 redirected stale skip & unchanged-copy recheck (9de07e08).
    """
    rng = random.Random(4209)
    pages = []
    for i in range(6):
        status = "stale" if i < 3 else "ok"
        pages.append({
            "id": f"r{i}", "filename": f"claude-code__r{i}.md",
            "md_url": f"https://code.claude.com/docs/en/r{i}.md",
            "sha256": _sha256(f"sha-v1-{i}"), "fetch_status": status,
        })
    redir_csv = ",".join(p["md_url"] for p in pages)
    env, manifest_p, cache, _ = _fetch_env(
        tmp_path, {"generated_at": "2026-12-20T00:00:00Z", "pages": pages},
        extra={"FAKE_CURL_REDIRECT": redir_csv},
    )
    (cache / ".meta").mkdir(parents=True)
    # Seed page 0 with an empty sidecar and page 1 with a cached body that must survive
    (cache / ".meta" / "claude-code__r0.md.json").write_text("")
    kept_body = _valid_md(rng, "kept")
    (cache / "claude-code__r1.md").write_text(kept_body)

    _run_fetch(env, "sync")
    assert (cache / "claude-code__r1.md").read_text() == kept_body
    plan = dict(line.split("\t")[1::-1] for line in _run_fetch(env, "__plan").stdout.splitlines())
    for i in range(3):
        assert plan[f"claude-code__r{i}.md"] == "gone", f"stale page {i} should be gone"
    for i in range(3, 6):
        assert plan[f"claude-code__r{i}.md"].startswith("pending:"), f"ok page {i} must stay pending"

    # Once manifest sha256 changes on a gone page, it becomes pending again
    pages[0]["sha256"] = _sha256("sha-v2-0")
    manifest_p.write_text(json.dumps({"generated_at": "2026-12-21T00:00:00Z", "pages": pages}))
    plan2 = dict(line.split("\t")[1::-1] for line in _run_fetch(env, "__plan").stdout.splitlines())
    assert plan2["claude-code__r0.md"].startswith("pending:")

    # Unchanged copy when manifest moved on: get exits 0, stays pending, sync exits 0
    udir = tmp_path / "unchanged"
    udir.mkdir()
    u_url = "https://code.claude.com/docs/en/unch.md"
    old_body = _valid_md(rng, "old")
    old_sha = _sha256(old_body)
    new_sha = _sha256("newer-manifest-version")
    u_env, _, u_cache, _ = _fetch_env(
        udir,
        {"generated_at": "2026-12-21T00:00:00Z", "pages": [
            {"id": "u", "filename": "claude-code__unch.md", "md_url": u_url, "sha256": new_sha}
        ]},
        {u_url: old_body},
    )
    (u_cache / ".meta").mkdir(parents=True)
    (u_cache / "claude-code__unch.md").write_text(old_body)
    (u_cache / ".meta" / "claude-code__unch.md.json").write_text(json.dumps({
        "manifest_sha256": old_sha, "content_sha256": old_sha,
        "manifest_generated_at": "2026-12-20T00:00:00Z", "sitemap_lastmod": "",
    }))
    rg = _run_fetch(u_env, "get", "claude-code__unch.md")
    assert rg.returncode == 0
    rs = _run_fetch(u_env, "sync")
    assert rs.returncode == 0 and "still served upstream" in rs.stderr
    assert _run_fetch(u_env, "status").returncode == 2


def test_prop_fetch_sitemap_parse_sanitizes_and_preserves_table_on_bad_xml(tmp_path):
    """Universal invariant: parse_sitemap emits ONLY https://code.claude.com/docs/en/*
    URLs with lastmod restricted to [0-9A-Za-z:.+-]; invalid or <100-row sitemaps
    preserve the prior .code-sitemap.tsv untouched.

    Generalizes: v3.0.0 code.claude.com sitemap probe & timestamp sanitization (9de07e08).
    """
    rng = random.Random(4210)
    xml_parts = ['<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    expected = {}
    for i in range(40):
        good_host = i % 2 == 0
        url = (f"https://code.claude.com/docs/en/topic-{i}" if good_host
               else f"https://{rng.choice(['platform.claude.com', 'evil.example'])}/docs/en/topic-{i}")
        junk = rng.choice(["", '";$(id)', "\t\r", "  ", "'bad'"])
        raw_lm = f"2026-12-{(i % 28) + 1:02d}T01:02:03Z{junk}"
        xml_parts.append(f"<url><loc>{url}</loc><lastmod>{raw_lm}</lastmod></url>")
        if good_host:
            clean_lm = re.sub(r"[^0-9A-Za-z:.+-]", "", raw_lm)
            expected[url] = clean_lm
    xml_parts.append("</urlset>")
    xml_file = tmp_path / "sitemap.xml"
    xml_file.write_text("\n".join(xml_parts), encoding="utf-8")
    out_tsv = tmp_path / "out.tsv"

    fn_cmd = (
        f'eval "$(sed -n "/^parse_sitemap()/,/^}}/p" {shlex.quote(str(FETCH_SH))})"; '
        f'parse_sitemap {shlex.quote(str(xml_file))} {shlex.quote(str(out_tsv))}'
    )
    r = subprocess.run(["bash", "-c", fn_cmd], capture_output=True, text=True, timeout=10)
    assert r.returncode == 0, r.stderr
    got = {}
    for line in out_tsv.read_text().splitlines():
        u, lm = line.split("\t")
        assert u.startswith("https://code.claude.com/docs/en/")
        assert re.fullmatch(r"[0-9A-Za-z:.+-]+", lm), f"unsanitized lastmod: {lm!r}"
        got[u] = lm
    assert got == expected

    # Small (<100 row) sitemap via probe_code_sitemap preserves previous .code-sitemap.tsv
    url = "https://code.claude.com/docs/en/topic-0.md"
    body = _valid_md(rng, "sm")
    s_url = "https://code.claude.com/docs/sitemap.xml"
    env, _, cache, _ = _fetch_env(
        tmp_path / "sm_keep",
        {"generated_at": "2026-12-20T00:00:00Z", "pages": [
            {"id": "p0", "filename": "claude-code__t0.md", "url": "https://code.claude.com/docs/en/topic-0",
             "md_url": url, "sha256": _sha256(body)}
        ]},
        {url: body, s_url: xml_file.read_text()},
        extra={"CLAUDE_DOCS_SITEMAP_MINUTES": "10"},
    )
    (cache / ".meta").mkdir(parents=True)
    (cache / "claude-code__t0.md").write_text(body)
    prev_table = "https://code.claude.com/docs/en/topic-0\t2026-12-10\n"
    (cache / ".code-sitemap.tsv").write_text(prev_table)
    r = _run_fetch(env, "sync")
    assert r.returncode == 0
    assert (cache / ".code-sitemap.tsv").read_text() == prev_table


# ---------------------------------------------------------------------------
# 2. sync-docs.sh property tests
# ---------------------------------------------------------------------------


def test_prop_sync_json_escape_matches_jq_for_all_controls_and_utf8(tmp_path):
    """Universal invariant: sync-docs.sh's no-jq RFC-8259 json_escape matches jq's
    JSON string serialization byte-for-byte across all control bytes (0x01..0x1f,
    0x7f), quotes, backslashes, and UTF-8; and sync-docs.sh without jq outputs
    valid JSON for arbitrary weird $HOME paths.

    Generalizes: v0.6.0 JSON escaping (8420fc3f) and v3.0.0 RFC-8259 control
    character escaping without jq (9de07e08).
    """
    rng = random.Random(4211)
    # Every single control character 0x01..0x1f and 0x7f, plus 60 random combos
    samples: list[str] = [chr(c) for c in range(1, 32)] + ["\x7f", '"', "\\", 'a"b\\c', "café 日本語"]
    pool = [chr(c) for c in range(1, 32)] + ["\x7f", '"', "\\", "'", "$", "`", " ", "/", "a", "Z", "é"]
    for _ in range(60):
        # Avoid trailing newline so bash $() doesn't strip it (mirroring real $HOME/.claude-code-docs)
        s = "".join(rng.choice(pool) for _ in range(rng.randint(1, 25))) + "/end"
        samples.append(s)

    # Batch-compare in one bash process against Python/jq
    helper = tmp_path / "cmp.sh"
    helper.write_text(
        f'eval "$(sed -n "/^json_escape()/,/^}}/p" {shlex.quote(str(SYNC_DOCS_SH))})"\n'
        'for arg in "$@"; do\n'
        '  printf \'"%s"\\0\' "$(json_escape "$arg")"\n'
        'done\n',
        encoding="utf-8",
    )
    r = subprocess.run(["bash", str(helper), *samples], capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stderr
    sh_outs = r.stdout.split("\0")[:-1]
    assert len(sh_outs) == len(samples)

    for s, sh_json in zip(samples, sh_outs):
        # Verify valid JSON round-trip AND exact match with jq
        assert json.loads(sh_json) == s, f"JSON round-trip failed for {s!r}: got {sh_json!r}"
        jq_json = subprocess.run(
            ["jq", "-n", "--arg", "m", s, "$m"], capture_output=True, text=True, check=True
        ).stdout.strip()
        assert sh_json == jq_json, f"mismatch for {s!r}: sh={sh_json!r} != jq={jq_json!r}"


def test_prop_sync_shell_quote_roundtrips_with_zero_injection(tmp_path):
    """Universal invariant: shell_quote() leaves safe paths unquoted and for EVERY
    generated string (spaces, apostrophes, double quotes, $(), backticks, tabs,
    newlines, globs, semicolons, backslashes) produces a shell token that expands
    back to the exact original bytes with zero command execution.

    Generalizes: v3.0.0 single-quoted recovery hints for arbitrary $HOME (9de07e08).
    """
    rng = random.Random(4212)
    canary = tmp_path / "CANARY_EXEC"
    samples = [
        "",
        "/home/alice/.claude-code-docs",
        "safe_path-1.2+3@4%5=6:7,8/9",
        "/home/a b/c'd",
        "'''",
        f"$(touch {canary})",
        f"`touch {canary}`",
        f"a'; touch {canary}; echo 'b",
        "tab\there\nnewline",
        'quote"and\\slash',
        "glob*[a-z]?{1,2}",
    ]
    chars = list("abcXYZ09/_.- '\"\t\n$`\\;|&*?()[]{}<>!~#")
    for _ in range(70):
        samples.append("".join(rng.choice(chars) for _ in range(rng.randint(1, 30))))

    safe_re = re.compile(r"^[A-Za-z0-9_@%+=:,./-]+$")
    helper = tmp_path / "quote.sh"
    helper.write_text(
        f'eval "$(sed -n "/^shell_quote()/,/^}}/p" {shlex.quote(str(SYNC_DOCS_SH))})"\n'
        'for arg in "$@"; do\n'
        '  shell_quote "$arg"\n'
        '  printf "\\0"\n'
        'done\n',
        encoding="utf-8",
    )
    r = subprocess.run(["bash", str(helper), *samples], capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stderr
    quoted = r.stdout.split("\0")[:-1]
    assert len(quoted) == len(samples)

    # Evaluate every quoted token in one bash run and verify byte-exact round-trip
    eval_lines = [f"printf '%s\\0' {q}" for q in quoted]
    er = subprocess.run(["bash", "-c", "\n".join(eval_lines)], capture_output=True, text=True, timeout=20)
    assert er.returncode == 0, er.stderr
    assert not canary.exists(), "command injection executed through shell_quote!"
    decoded = er.stdout.split("\0")[:-1]
    assert len(decoded) == len(samples)
    for orig, q, dec in zip(samples, quoted, decoded):
        assert dec == orig, f"round-trip failed for {orig!r}: quoted={q!r}, decoded={dec!r}"
        if orig and safe_re.fullmatch(orig):
            assert q == orig, f"safe path unnecessarily quoted: {orig!r} -> {q!r}"


@pytest.mark.skipif(not HAS_GIT, reason="requires git")
def test_prop_sync_budget_sentinel_git_env_and_ancestor_protection(tmp_path):
    """Universal invariant: non-integer HOOK_BUDGET values never break arithmetic;
    CLAUDE_DOCS_REPO_URL is ignored without CLAUDE_DOCS_TEST=1; exported GIT_DIR /
    GIT_WORK_TREE / enclosing dotfiles $HOME/.git are never fetched or reset.

    Generalizes: v2.0.1 ancestor protection (298c4151), gated test seam (db2ae308),
    budget hardening (c28a6db7), and v3.0.0 repo-env clearing (9de07e08).
    """
    rng = random.Random(4213)
    origin = tmp_path / "origin"
    origin.mkdir()
    (origin / "paths_manifest.json").write_text(json.dumps({"pages": [{"id": "p1"}]}))
    _git("init", "-q", "-b", "main", cwd=origin)
    _git("add", ".", cwd=origin)
    _git("commit", "-qm", "init", cwd=origin)

    # 1. Junk HOOK_BUDGET values never error
    for i, budget in enumerate(("", "40s", "4.5", "-10", "abc", " 20 ", "0;echo_bad")):
        home = tmp_path / f"hb_{i}"
        home.mkdir()
        env = {
            **os.environ, "HOME": str(home), "CLAUDE_DOCS_TEST": "1",
            "CLAUDE_DOCS_REPO_URL": f"file://{origin}", "CLAUDE_DOCS_HOOK_BUDGET": budget,
            "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
        }
        r = subprocess.run(["bash", str(SYNC_DOCS_SH)], env=env, capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, f"budget={budget!r} stderr={r.stderr}"
        ctx = json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
        assert "installed" in ctx

    # 2. Exported GIT_DIR/GIT_WORK_TREE + enclosing dotfiles $HOME/.git never mutated
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    (decoy / "secret.txt").write_text("user-work-v1\n")
    _git("init", "-q", "-b", "main", cwd=decoy)
    _git("add", ".", cwd=decoy)
    _git("commit", "-qm", "decoy", cwd=decoy)
    (decoy / "secret.txt").write_text("uncommitted-user-edit\n")
    decoy_head = _git("rev-parse", "HEAD", cwd=decoy).stdout.strip()

    for trial in range(6):
        home = tmp_path / f"iso_{trial}"
        home.mkdir()
        if trial % 2 == 0:
            # Make $HOME itself a dotfiles git repo with uncommitted changes
            (home / ".bashrc").write_text("export FOO=1\n")
            _git("init", "-q", "-b", "main", cwd=home)
            _git("add", ".bashrc", cwd=home)
            _git("commit", "-qm", "dotfiles", cwd=home)
            (home / ".bashrc").write_text("export FOO=dirty\n")
            home_head = _git("rev-parse", "HEAD", cwd=home).stdout.strip()
        else:
            home_head = None

        env = {
            **os.environ, "HOME": str(home), "CLAUDE_DOCS_TEST": "1",
            "CLAUDE_DOCS_REPO_URL": f"file://{origin}",
            "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
        }
        if rng.random() < 0.8:
            env["GIT_DIR"] = str(decoy / ".git")
            env["GIT_WORK_TREE"] = str(decoy)
            env["GIT_INDEX_FILE"] = str(decoy / ".git" / "index")
        r = subprocess.run(["bash", str(SYNC_DOCS_SH)], env=env, capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stderr
        assert (home / ".claude-code-docs" / "paths_manifest.json").exists()
        assert _git("rev-parse", "HEAD", cwd=decoy).stdout.strip() == decoy_head
        assert (decoy / "secret.txt").read_text() == "uncommitted-user-edit\n"
        if home_head:
            assert _git("rev-parse", "HEAD", cwd=home).stdout.strip() == home_head
            assert (home / ".bashrc").read_text() == "export FOO=dirty\n"

    # 3. CLAUDE_DOCS_REPO_URL ignored without CLAUDE_DOCS_TEST=1
    log_file = tmp_path / "git_url.log"
    fake_bin = tmp_path / "fake_git_bin"
    fake_bin.mkdir()
    fake_git = fake_bin / "git"
    fake_git.write_text(
        f'#!/bin/sh\nif [ "$1" = clone ]; then printf "%s\\n" "$@" > {shlex.quote(str(log_file))}; exit 1; fi\n'
        f'exec {shlex.quote(shutil.which("git"))} "$@"\n'
    )
    fake_git.chmod(0o755)
    home_un = tmp_path / "untrusted"
    home_un.mkdir()
    env_un = {
        **os.environ, "HOME": str(home_un),
        "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
        "CLAUDE_DOCS_REPO_URL": "file:///evil/repo",
    }
    env_un.pop("CLAUDE_DOCS_TEST", None)
    r = subprocess.run(["bash", str(SYNC_DOCS_SH)], env=env_un, capture_output=True, text=True, timeout=20)
    assert r.returncode == 0
    assert "file:///evil/repo" not in log_file.read_text()
    assert "https://github.com/costiash/claude-code-docs.git" in log_file.read_text()


@pytest.mark.skipif(not HAS_GIT, reason="requires git")
def test_prop_sync_swap_orphan_filter_rescue_and_manifest_ready(tmp_path):
    """Universal invariant: prune_swap_orphans NEVER deletes non-numeric backup
    suffixes, NEVER deletes fresh live-PID orphans, rescues parked cache/courses
    over empty/scaffold-only dirs while never overwriting populated data; and
    manifest_ready rejects empty/malformed/non-array manifests.

    Generalizes: v2.0.1 swap-orphan safety (4c7784f2), v2.0.2 scaffold rescue
    (5b586740), and v3.0.0 empty-manifest clone check + single-step lock reap (9de07e08).
    """
    rng = random.Random(4214)
    origin = tmp_path / "origin"
    origin.mkdir()
    (origin / "paths_manifest.json").write_text(json.dumps({"pages": [{"id": "p1"}]}))
    _git("init", "-q", "-b", "main", cwd=origin)
    _git("add", ".", cwd=origin)
    _git("commit", "-qm", "init", cwd=origin)

    home = tmp_path / "home"
    home.mkdir()
    env = {
        **os.environ, "HOME": str(home), "CLAUDE_DOCS_TEST": "1",
        "CLAUDE_DOCS_REPO_URL": f"file://{origin}",
        "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
    }
    # First install
    assert subprocess.run(["bash", str(SYNC_DOCS_SH)], env=env, capture_output=True, timeout=30).returncode == 0
    docs = home / ".claude-code-docs"

    # Non-numeric backups must NEVER be touched
    non_numeric = [
        home / ".claude-code-docs.old.bak",
        home / ".claude-code-docs.new.keep",
        home / ".claude-code-docs.old.2026-12-01",
        home / ".claude-code-docs.new.123abc",
    ]
    for d in non_numeric:
        d.mkdir()
        (d / "marker.txt").write_text("keep")

    # Fresh live-PID orphan (our own PID) must survive
    live_orphan = home / f".claude-code-docs.old.{os.getpid()}"
    live_orphan.mkdir()

    # Dead-PID orphan with parked courses/ and cache/
    dead_orphan = home / ".claude-code-docs.new.999998"
    (dead_orphan / "courses").mkdir(parents=True)
    (dead_orphan / "courses" / "saved.html").write_text("<h1>course</h1>")
    (dead_orphan / "cache").mkdir(parents=True)
    (dead_orphan / "cache" / "page.md").write_text("# Rescued\n")

    # Seed install with stale/abandoned scaffold-only cache/ (.meta + >2m pidless .sync.lock)
    # so rescue must win (a fresh <1m pidless .sync.lock belongs to a live sync and is protected).
    old_t = time.time() - 5 * 60
    (docs / "cache" / ".meta").mkdir(parents=True)
    (docs / "cache" / ".sync.lock").mkdir(parents=True)
    os.utime(docs / "cache" / ".sync.lock", (old_t, old_t))

    # Stale >2min install & heal locks must be reaped
    for lk in (home / ".claude-code-docs.install.lock", home / ".claude-code-docs.heal.lock"):
        lk.mkdir()
        os.utime(lk, (old_t, old_t))

    r = subprocess.run(["bash", str(SYNC_DOCS_SH)], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    for d in non_numeric:
        assert (d / "marker.txt").exists(), f"non-numeric backup {d.name} was deleted!"
    assert live_orphan.exists(), "fresh live-PID orphan was prematurely deleted"
    assert not dead_orphan.exists(), "dead-PID orphan was not pruned"
    assert (docs / "courses" / "saved.html").read_text() == "<h1>course</h1>"
    assert (docs / "cache" / "page.md").read_text() == "# Rescued\n"
    assert not (home / ".claude-code-docs.install.lock").exists()
    assert not (home / ".claude-code-docs.heal.lock").exists()

    # Second dead-PID orphan must NOT overwrite populated courses/
    dead2 = home / ".claude-code-docs.old.999997"
    (dead2 / "courses").mkdir(parents=True)
    (dead2 / "courses" / "saved.html").write_text("<h1>OVERWRITE</h1>")
    assert subprocess.run(["bash", str(SYNC_DOCS_SH)], env=env, capture_output=True, timeout=30).returncode == 0
    assert (docs / "courses" / "saved.html").read_text() == "<h1>course</h1>"
    assert not dead2.exists()

    # manifest_ready rejects arbitrary empty/malformed/non-array manifests
    bad_manifests = ["", "   \n", "null", "[]", "{}", '{"pages": null}', '{"pages": {}}', "{bad"]
    for i in range(8):
        bad_manifests.append(json.dumps({"pages": rng.choice([0, "x", True, {}])}))
    check_cmd = (
        f'eval "$(sed -n "/^manifest_ready()/,/^}}/p" {shlex.quote(str(SYNC_DOCS_SH))})"\n'
        'for f in "$@"; do MANIFEST="$f"; manifest_ready && echo 1 || echo 0; done\n'
    )
    mfiles = []
    for i, text in enumerate(bad_manifests):
        p = tmp_path / f"mf_{i}.json"
        p.write_text(text)
        mfiles.append(str(p))
    good_mf = tmp_path / "mf_good.json"
    good_mf.write_text('{"pages": []}')
    mfiles.append(str(good_mf))
    mr = subprocess.run(["bash", "-c", check_cmd, "_", *mfiles], capture_output=True, text=True, timeout=15)
    outs = mr.stdout.splitlines()
    assert outs[:-1] == ["0"] * len(bad_manifests), f"bad manifest accepted: {outs}"
    assert outs[-1] == "1"


@pytest.mark.skipif(not HAS_GIT, reason="requires git")
def test_prop_sync_self_heal_watchdog_failed_refresh_and_no_jq_json(tmp_path):
    """Universal invariant: (1) rename-swap self-heal on corrupt clones preserves
    arbitrary cache/ and courses/ trees; (2) failed git fetch reports unknown
    freshness and does NOT run git reset --hard; (3) macOS watchdog fallback
    (no timeout(1)) kills a SIGTERM-trapping git via TERM->KILL escalation;
    (4) without jq, sync-docs.sh emits valid JSON for weird $HOME paths;
    (5) killed/partial clone directory without manifest reports unfinished install.

    Generalizes: v2.0.1 hook watchdog + rename-swap self-heal + KILL escalation
    (84b381c9, db2ae308, e60b827b), v2.1.0 first-run race (a87beaf3), and v3.0.0
    failed-refresh unknown freshness, no-jq JSON, and killed clone message
    (a3cd2858, 9de07e08).
    """
    rng = random.Random(4227)
    origin = tmp_path / "origin"
    origin.mkdir()
    (origin / "paths_manifest.json").write_text(json.dumps({"pages": [{"id": "p1"}]}))
    _git("init", "-q", "-b", "main", cwd=origin)
    _git("add", ".", cwd=origin)
    _git("commit", "-qm", "v1", cwd=origin)

    # 1. Corrupt clone self-heal preserves arbitrary generated courses/ and cache/
    home_heal = tmp_path / "heal_home"
    docs_heal = home_heal / ".claude-code-docs"
    (docs_heal / "courses").mkdir(parents=True)
    (docs_heal / "cache").mkdir(parents=True)
    expected_files = {}
    for i in range(6):
        cfile = docs_heal / "courses" / f"course_{i}.html"
        pfile = docs_heal / "cache" / f"page_{i}.md"
        cc = f"<h1>course {rng.randint(1, 9999)}</h1>"
        pc = f"# page {rng.randint(1, 9999)}\n"
        cfile.write_text(cc)
        pfile.write_text(pc)
        expected_files[cfile] = cc
        expected_files[pfile] = pc
    env_heal = {
        **os.environ, "HOME": str(home_heal), "CLAUDE_DOCS_TEST": "1",
        "CLAUDE_DOCS_REPO_URL": f"file://{origin}",
        "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
    }
    rh = subprocess.run(["bash", str(SYNC_DOCS_SH)], env=env_heal, capture_output=True, text=True, timeout=30)
    assert rh.returncode == 0, rh.stderr
    assert (docs_heal / "paths_manifest.json").exists()
    for p, content in expected_files.items():
        assert p.read_text() == content, f"self-heal lost user file {p.name}"

    # 2. Failed git fetch reports unknown freshness and NEVER runs git reset
    (origin / "paths_manifest.json").write_text(json.dumps({"pages": [{"id": "p1"}, {"id": "p2"}]}))
    _git("commit", "-qam", "v2", cwd=origin)
    fbin = tmp_path / "fail_fetch_bin"
    fbin.mkdir()
    glog = tmp_path / "fail_fetch.log"
    fgit = fbin / "git"
    fgit.write_text(
        f'#!/bin/sh\necho "$1" >> {shlex.quote(str(glog))}\n'
        'if [ "$1" = fetch ]; then exit 1; fi\n'
        f'exec {shlex.quote(shutil.which("git"))} "$@"\n'
    )
    fgit.chmod(0o755)
    rf = subprocess.run(
        ["bash", str(SYNC_DOCS_SH)],
        env={**env_heal, "PATH": f"{fbin}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True, text=True, timeout=20,
    )
    assert rf.returncode == 0
    ctx_f = json.loads(rf.stdout)["hookSpecificOutput"]["additionalContext"]
    assert "git fetch" in ctx_f and "freshness is unknown" in ctx_f.lower()
    assert "reset" not in glog.read_text().splitlines()

    # 3. macOS watchdog fallback (PATH without timeout(1)) kills SIGTERM-ignoring git
    wd_bin = tmp_path / "wd_bin"
    wd_bin.mkdir()
    for tool in ("bash", "sh", "sleep", "kill", "cat", "rm", "mkdir", "rmdir", "find", "tr", "sed", "grep", "jq"):
        p = shutil.which(tool)
        if p:
            (wd_bin / tool).symlink_to(p)
    stuck_git = wd_bin / "git"
    stuck_git.write_text(
        '#!/bin/bash\n'
        'if [ "$1" = clone ]; then trap "" TERM; sleep 30; exit 0; fi\n'
        f'exec {shlex.quote(shutil.which("git"))} "$@"\n'
    )
    stuck_git.chmod(0o755)
    wd_home = tmp_path / "wd_home"
    wd_home.mkdir()
    t0 = time.monotonic()
    rw = subprocess.run(
        ["bash", str(SYNC_DOCS_SH)],
        env={
            "HOME": str(wd_home), "PATH": str(wd_bin),
            "CLAUDE_DOCS_TEST": "1", "CLAUDE_DOCS_REPO_URL": f"file://{origin}",
            "CLAUDE_DOCS_HOOK_BUDGET": "1",
        },
        capture_output=True, text=True, timeout=15,
    )
    elapsed = time.monotonic() - t0
    assert rw.returncode == 0 and elapsed < 8.0, f"watchdog failed to escalate: rc={rw.returncode} elapsed={elapsed:.1f}s"
    assert "Failed to clone" in json.loads(rw.stdout)["hookSpecificOutput"]["additionalContext"]

    # 4. End-to-end no-jq fallback produces valid JSON on weird $HOME paths
    nojq_bin = tmp_path / "nojq_bin"
    nojq_bin.mkdir()
    for tool in ("bash", "sh", "cat", "rm", "mkdir", "rmdir", "find", "tr", "sed", "grep", "git", "sleep"):
        p = shutil.which(tool)
        if p:
            (nojq_bin / tool).symlink_to(p)
    for idx, weird in enumerate(["space\thome", "o'quote\"home", "ctrl\x07home"]):
        wh = tmp_path / f"nojq_{idx}" / weird
        wh.mkdir(parents=True)
        # Clone from nonexistent URL fails -> recovery hint embeds weird $HOME into JSON!
        rnj = subprocess.run(
            ["bash", str(SYNC_DOCS_SH)],
            env={
                "HOME": str(wh), "PATH": str(nojq_bin),
                "CLAUDE_DOCS_TEST": "1", "CLAUDE_DOCS_REPO_URL": "file:///nonexistent-repo-xyz",
                "CLAUDE_DOCS_HOOK_BUDGET": "5",
            },
            capture_output=True, text=True, timeout=15,
        )
        assert rnj.returncode == 0
        parsed = json.loads(rnj.stdout)
        assert "Failed to clone" in parsed["hookSpecificOutput"]["additionalContext"]

    # 5. Killed/partial clone directory without manifest reports unfinished install
    part_home = tmp_path / "partial_clone_home"
    (part_home / ".claude-code-docs").mkdir(parents=True)
    # Create an active .install.lock so sync-docs waits briefly (budget=1 -> wait cap 1s)
    (part_home / ".claude-code-docs.install.lock").mkdir()
    rp = subprocess.run(
        ["bash", str(SYNC_DOCS_SH)],
        env={**env_heal, "HOME": str(part_home), "CLAUDE_DOCS_HOOK_BUDGET": "1"},
        capture_output=True, text=True, timeout=15,
    )
    assert rp.returncode == 0
    ctx_p = json.loads(rp.stdout)["hookSpecificOutput"]["additionalContext"]
    assert "install did not finish" in ctx_p and "may still be installing" in ctx_p


# ---------------------------------------------------------------------------
# 3. install.sh & uninstall.sh property tests
# ---------------------------------------------------------------------------


def test_prop_legacy_hook_cleanup_across_random_and_malformed_settings(tmp_path):
    """Universal invariant: across arbitrary valid AND malformed settings.json
    documents (non-array PreToolUse, non-array .hooks, scalar elements, non-string
    .command, enabledPlugins mentioning claude-code-docs, legacy hooks at random
    slots): (1) docs with no legacy hook are left byte-for-byte identical; (2) docs
    with legacy hooks strip ONLY legacy commands (pruning emptied matcher groups),
    preserve all user hooks and malformed entries, and emit valid JSON.

    Generalizes: v2.0.1 jq crashes (42a3e764, fdd32bde, b7266355), v2.0.2 tostring
    guard (bbdac5d9), and v3.0.0 false-positive enabledPlugins & no-op rewrite fixes
    (a3cd2858, 9de07e08).
    """
    rng = random.Random(4215)
    legacy_cmds = [
        "~/.claude-code-docs/claude-docs-helper.sh hook-check",
        'if [[ $(jq -r .tool_input.file_path 2>/dev/null) == */docs/* ]]; then touch /tmp/.last_pull && git pull --quiet; fi',
    ]
    user_cmds = [
        "echo user-hook",
        "~/.claude/hooks/guard.sh",
        "bash /opt/claude-code-docs-custom/check.sh",
        12345,
        True,
        None,
        {"nested": "cmd"},
    ]

    for trial in range(40):
        home = tmp_path / f"cfg_{trial}"
        claude_dir = home / ".claude"
        claude_dir.mkdir(parents=True)
        settings = claude_dir / "settings.json"

        want_legacy = trial % 2 == 0
        # Always include enabledPlugins mentioning claude-code-docs to test false-positive resistance
        doc: dict = {
            "enabledPlugins": {
                "live-docs@claude-code-docs": True,
                "claude-docs@claude-code-docs": True,
            },
            "hooks": {},
        }

        if not want_legacy and trial % 6 == 1:
            # Non-array PreToolUse (scalar, dict, null, bool)
            doc["hooks"]["PreToolUse"] = rng.choice(["scalar", 42, None, True, {"matcher": "Read"}])
        else:
            entries = []
            inserted_legacy = False
            n_groups = rng.randint(1, 4)
            for g in range(n_groups):
                if rng.random() < 0.25 and (not want_legacy or inserted_legacy or g < n_groups - 1):
                    # Malformed entry inside PreToolUse array
                    entries.append(rng.choice(["raw-string", 99, None, {"matcher": "X", "hooks": "not-array"}, {"matcher": "Y"}]))
                    continue
                hooks_list = []
                n_user = rng.randint(0, 3)
                for _ in range(n_user):
                    hooks_list.append({"type": "command", "command": rng.choice(user_cmds)})
                if want_legacy and (not inserted_legacy or rng.random() < 0.5):
                    slot = rng.randint(0, len(hooks_list))
                    hooks_list.insert(slot, {"type": "command", "command": rng.choice(legacy_cmds)})
                    inserted_legacy = True
                if rng.random() < 0.2:
                    hooks_list.append("scalar-hook-item")
                entries.append({"matcher": f"Tool{g}", "hooks": hooks_list})
            doc["hooks"]["PreToolUse"] = entries

        # Deliberate quirky indentation to prove byte-identical preservation on no-op
        raw = json.dumps(doc, indent=rng.choice([None, 1, 4])) + "\n"
        settings.write_text(raw, encoding="utf-8")

        env = {**os.environ, "HOME": str(home)}
        # Test uninstall.sh (non-interactive)
        ru = subprocess.run(["bash", str(UNINSTALL_SH)], env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=20)
        assert ru.returncode == 0, f"trial {trial}: {ru.stderr}"
        after = settings.read_text(encoding="utf-8")

        if not want_legacy:
            assert after == raw, f"trial {trial}: no-op settings.json was rewritten!\nbefore={raw!r}\nafter={after!r}"
            assert "Removed legacy hooks" not in ru.stdout
            # Also verify install.sh does NOT falsely detect legacy artifacts
            ri = subprocess.run(["bash", str(INSTALL_SH)], env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=20)
            assert ri.returncode == 0
            assert "Legacy script-install artifacts detected" not in ri.stdout, (
                f"trial {trial}: install.sh false-positive legacy detection on {raw!r}"
            )
        else:
            assert "Removed legacy hooks from settings.json" in ru.stdout
            parsed = json.loads(after)
            assert parsed["enabledPlugins"] == doc["enabledPlugins"]
            # No legacy command survives anywhere
            for entry in parsed["hooks"]["PreToolUse"]:
                if isinstance(entry, dict) and isinstance(entry.get("hooks"), list):
                    for h in entry["hooks"]:
                        if isinstance(h, dict):
                            assert h.get("command") not in legacy_cmds
            # Legacy matcher groups have legacy cmds stripped (and dropped if emptied);
            # non-legacy matcher groups & malformed entries are preserved verbatim.
            orig_expected = []
            for entry in doc["hooks"]["PreToolUse"]:
                if isinstance(entry, dict) and isinstance(entry.get("hooks"), list):
                    has_leg = any(isinstance(h, dict) and h.get("command") in legacy_cmds for h in entry["hooks"])
                    if has_leg:
                        kept = [h for h in entry["hooks"] if not (isinstance(h, dict) and h.get("command") in legacy_cmds)]
                        if kept:
                            orig_expected.append({**entry, "hooks": kept})
                    else:
                        orig_expected.append(entry)
                else:
                    orig_expected.append(entry)
            assert parsed["hooks"]["PreToolUse"] == orig_expected


def test_prop_settings_symlink_chain_perms_and_readonly_warning(tmp_path):
    """Universal invariant: uninstall.sh resolves symlink chains of arbitrary depth
    (mixing relative and absolute links), keeps ~/.claude/settings.json a symlink,
    preserves the target file's permissions, leaves no .tmp.* siblings, and warns
    without failing when the target directory/file is read-only.

    Generalizes: v3.0.0 symlink preservation, unique mktemp sibling, and read-only
    warning in uninstall.sh & install.sh (9de07e08).
    """
    rng = random.Random(4216)
    legacy_doc = json.dumps({
        "hooks": {"PreToolUse": [{"matcher": "Read", "hooks": [
            {"type": "command", "command": "~/.claude-code-docs/claude-docs-helper.sh hook-check"},
            {"type": "command", "command": "echo keep"},
        ]}]}
    })

    for trial in range(15):
        home = tmp_path / f"sym_{trial}"
        (home / ".claude").mkdir(parents=True)
        store = tmp_path / f"dotfiles_{trial}"
        store.mkdir()
        target = store / "real-settings.json"
        target.write_text(legacy_doc, encoding="utf-8")
        mode = rng.choice([0o600, 0o640, 0o644])
        target.chmod(mode)

        depth = rng.randint(1, 4)
        cur = target
        for hop in range(depth - 1):
            nxt = store / f"hop_{hop}.json"
            if rng.random() < 0.5:
                nxt.symlink_to(cur.name)  # relative
            else:
                nxt.symlink_to(cur)  # absolute
            cur = nxt
        settings = home / ".claude" / "settings.json"
        settings.symlink_to(cur)

        r = subprocess.run(["bash", str(UNINSTALL_SH)], env={**os.environ, "HOME": str(home)},
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
        assert r.returncode == 0, r.stderr
        assert settings.is_symlink(), f"trial {trial}: settings.json symlink was replaced by a regular file!"
        assert settings.resolve() == target.resolve()
        assert stat.S_IMODE(target.stat().st_mode) == mode, f"trial {trial}: permissions drifted"
        assert not list(store.glob("*.tmp.*")), "temp sibling leaked"
        cleaned = json.loads(target.read_text())
        assert cleaned["hooks"]["PreToolUse"][0]["hooks"] == [{"type": "command", "command": "echo keep"}]

    # Read-only target directory: warns and exits 0 without replacing file
    if os.geteuid() != 0:
        ro_home = tmp_path / "ro_home"
        (ro_home / ".claude").mkdir(parents=True)
        ro_settings = ro_home / ".claude" / "settings.json"
        ro_settings.write_text(legacy_doc)
        ro_settings.chmod(0o444)
        (ro_home / ".claude").chmod(0o555)
        try:
            r = subprocess.run(["bash", str(UNINSTALL_SH)], env={**os.environ, "HOME": str(ro_home)},
                               stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
            assert r.returncode == 0
            assert "Warning: could not clean legacy hooks" in r.stdout
            assert ro_settings.read_text() == legacy_doc
        finally:
            (ro_home / ".claude").chmod(0o755)
            ro_settings.chmod(0o644)


@pytest.mark.skipif(not HAS_GIT, reason="requires git")
def test_prop_install_dotfiles_protection_missing_git_and_safe_mv_hint(tmp_path):
    """Universal invariant: install.sh without ~/.claude NEVER hard-resets an
    enclosing dotfiles git repo or exported GIT_DIR, NEVER suggests rm -rf,
    prints a shell-quoted mv hint that round-trips for arbitrary $HOME, and
    reports missing git cleanly.

    Generalizes: v0.4.2 dev-repo safety (16ae6711) and v3.0.0 enclosing dotfiles
    repo protection, missing git, and mv hint fixes (9de07e08).
    """
    rng = random.Random(4217)
    weird_homes = [
        "plain_home",
        "space home",
        "o'connor's home",
        "dollar$home",
        'quote"home',
        "semi;home",
    ]
    for i in range(6):
        weird_homes.append(f"h{i} " + rng.choice(["a'b", "c$d", "e[f]", "g&h"]))

    for idx, name in enumerate(weird_homes):
        home = tmp_path / f"inst_{idx}" / name
        home.mkdir(parents=True)
        # Make $HOME an enclosing git dotfiles repo with dirty edits
        (home / "dotfiles.rc").write_text("base\n")
        _git("init", "-q", "-b", "main", cwd=home)
        _git("add", "dotfiles.rc", cwd=home)
        _git("commit", "-qm", "dotfiles", cwd=home)
        (home / "dotfiles.rc").write_text("dirty-edit\n")
        head_before = _git("rev-parse", "HEAD", cwd=home).stdout.strip()

        # Damaged ~/.claude-code-docs (no .git of its own, holds courses/)
        install_dir = home / ".claude-code-docs"
        (install_dir / "courses").mkdir(parents=True)
        (install_dir / "courses" / "c.html").write_text("course")

        env = {
            **os.environ, "HOME": str(home),
            "GIT_DIR": str(home / ".git"), "GIT_WORK_TREE": str(home),
            "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
        }
        r = subprocess.run(["bash", str(INSTALL_SH)], env=env, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=20)
        assert r.returncode == 1, f"name={name!r}: expected rc=1, got {r.returncode}"
        assert "rm -rf" not in r.stdout and "rm -rf" not in r.stderr
        assert _git("rev-parse", "HEAD", cwd=home).stdout.strip() == head_before
        assert (home / "dotfiles.rc").read_text() == "dirty-edit\n"
        assert (install_dir / "courses" / "c.html").read_text() == "course"

        mv_lines = [l.strip() for l in r.stdout.splitlines() if l.strip().startswith("mv ")]
        assert len(mv_lines) == 1, r.stdout
        # Execute the suggested mv command in bash and confirm it moves install_dir -> install_dir.bak
        er = subprocess.run(["bash", "-c", mv_lines[0]], capture_output=True, text=True, timeout=10)
        assert er.returncode == 0, f"mv hint failed for {name!r}: cmd={mv_lines[0]!r} err={er.stderr}"
        assert not install_dir.exists()
        assert (home / ".claude-code-docs.bak" / "courses" / "c.html").read_text() == "course"

    # Missing git on PATH reports git is required before running git
    nogit_bin = tmp_path / "nogit_bin"
    nogit_bin.mkdir()
    for tool in ("bash", "mkdir", "rm"):
        p = shutil.which(tool)
        if p:
            (nogit_bin / tool).symlink_to(p)
    ng_home = tmp_path / "nogit_home"
    ng_home.mkdir()
    r = subprocess.run(["bash", str(INSTALL_SH)], env={"HOME": str(ng_home), "PATH": str(nogit_bin)},
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15)
    assert r.returncode == 1 and "git is required" in r.stdout

    # Shallow-vs-deepened clone preservation AND GIT_CONFIG_* url.insteadOf preservation
    orig = tmp_path / "orig_depth"
    orig.mkdir()
    _git("init", "-q", "-b", "main", cwd=orig)
    for k in range(3):
        (orig / "paths_manifest.json").write_text(json.dumps({"pages": [{"id": f"p{k}"}]}))
        _git("add", "paths_manifest.json", cwd=orig)
        _git("commit", "-qm", f"c{k}", cwd=orig)

    for is_shallow_pristine in (True, False):
        h = tmp_path / f"depth_{is_shallow_pristine}"
        h.mkdir()
        clone_args = ["clone", "--depth", "1"] if is_shallow_pristine else ["clone"]
        _git(*clone_args, f"file://{orig}", str(h / ".claude-code-docs"), cwd=h)
        # Advance origin by 1 commit and re-run install.sh with decoy GIT_DIR
        (orig / "paths_manifest.json").write_text(json.dumps({"pages": [{"id": f"latest-{is_shallow_pristine}"}]}))
        _git("commit", "-qam", f"upd-{is_shallow_pristine}", cwd=orig)
        env_d = {
            **os.environ, "HOME": str(h),
            "GIT_DIR": str(orig / ".git"), "GIT_WORK_TREE": str(orig),
            "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
        }
        rd = subprocess.run(["bash", str(INSTALL_SH)], env=env_d, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=20)
        assert rd.returncode == 0, rd.stderr
        count = int(_git("rev-list", "--count", "HEAD", cwd=h / ".claude-code-docs").stdout.strip())
        if is_shallow_pristine:
            assert count == 1, f"pristine shallow clone was deepened to {count} commits"
        else:
            assert count >= 4, f"deepened clone lost history (count={count})"


def test_prop_uninstall_noninteractive_closing_line_and_safe_quoted_hint(tmp_path):
    """Universal invariant: run non-interactively with local docs present,
    uninstall.sh never claims 'Uninstall complete.', reports where docs were
    kept, preserves them, and prints a shell-quoted rm -rf hint that targets
    ONLY $INSTALL_DIR with zero injection for arbitrary $HOME paths.

    Generalizes: v2.1.0 non-interactive uninstall honesty & %q quoting (cc161bf1).
    """
    rng = random.Random(4218)
    canary = tmp_path / "UNINST_CANARY"
    names = [
        "normal",
        "with spaces",
        "o'reilly",
        f"$(touch {canary})",
        "semi;colon",
        "glob*[0-9]",
        'double"quote',
    ]
    for i in range(15):
        names.append(f"u{i}_" + rng.choice(["a b", "c'd", "e$f", "g(h)", "i&j", "k;l"]))

    for idx, name in enumerate(names):
        home = tmp_path / f"uh_{idx}" / name
        docs = home / ".claude-code-docs"
        docs.mkdir(parents=True)
        (docs / "keep.txt").write_text("present")

        r = subprocess.run(["bash", str(UNINSTALL_SH)], env={**os.environ, "HOME": str(home)},
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15)
        assert r.returncode == 0, r.stderr
        assert "Uninstall complete." not in r.stdout
        assert f"local docs kept at {docs}" in r.stdout
        assert (docs / "keep.txt").exists()

        hint_lines = [l for l in r.stdout.splitlines() if "rm -rf " in l]
        assert len(hint_lines) == 1, r.stdout
        cmd = hint_lines[0].split("or: ", 1)[1]
        # Verify the command parses to exact target without executing any injection
        arg_expr = cmd[len("rm -rf "):]
        er = subprocess.run(["bash", "-c", f"printf '%s' {arg_expr}"], capture_output=True, text=True, timeout=10)
        assert er.returncode == 0, f"bad quote for {name!r}: {cmd!r}"
        assert er.stdout == str(docs), f"mismatch for {name!r}: {er.stdout!r} != {str(docs)!r}"
        assert not canary.exists()


# ---------------------------------------------------------------------------
# 4. manifest-diff.sh property tests
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not HAS_GIT, reason="requires git")
def test_prop_manifest_diff_exact_delta_and_git_env_isolation(tmp_path):
    """Universal invariant: manifest-diff.sh --json ignores exported repo-local
    GIT_DIR/GIT_WORK_TREE, keys 'changed' strictly off sha256 (never lastmod),
    and returns exact {added, removed, changed} sets across random transitions.

    Generalizes: v2.0.0 sha256 diffing (5507be2a) and v3.0.0 GIT_DIR clearing (9de07e08).
    """
    rng = random.Random(4219)
    decoy = tmp_path / "decoy_repo"
    decoy.mkdir()
    (decoy / "x.txt").write_text("decoy")
    _git("init", "-q", "-b", "main", cwd=decoy)
    _git("add", ".", cwd=decoy)
    _git("commit", "-qm", "decoy", cwd=decoy)

    for trial in range(15):
        repo = tmp_path / f"mdiff_{trial}"
        repo.mkdir()
        _git("init", "-q", "-b", "main", cwd=repo)

        n_base = rng.randint(4, 12)
        base_pages = {}
        for i in range(n_base):
            pid = f"p{i}"
            base_pages[pid] = {
                "id": pid, "filename": f"claude-code__{pid}.md",
                "title": f"Title {i}", "category": rng.choice(["claude_code", "api_reference"]),
                "url": f"https://code.claude.com/docs/en/{pid}",
                "sha256": _sha256(f"v1-{trial}-{i}"), "lastmod": "2026-11-01",
            }
        (repo / "paths_manifest.json").write_text(json.dumps({"pages": list(base_pages.values())}))
        _git("add", "paths_manifest.json", cwd=repo)
        _git("commit", "-qm", "base", cwd=repo,
             env={"GIT_AUTHOR_DATE": "2026-12-01T00:00:00Z", "GIT_COMMITTER_DATE": "2026-12-01T00:00:00Z"})

        new_pages = {}
        exp_removed, exp_changed, exp_added = set(), set(), set()
        for pid, row in base_pages.items():
            action = rng.choice(["keep", "lastmod_only", "change_sha", "remove"])
            if action == "remove":
                exp_removed.add(pid)
            elif action == "keep":
                new_pages[pid] = dict(row)
            elif action == "lastmod_only":
                # Changing lastmod without changing sha256 must NOT count as changed
                new_pages[pid] = {**row, "lastmod": "2026-12-15"}
            else:
                new_pages[pid] = {**row, "sha256": _sha256(f"v2-{trial}-{pid}")}
                exp_changed.add(pid)

        # Ensure current manifest is non-empty
        for j in range(rng.randint(1, 4)):
            pid = f"new_{j}"
            new_pages[pid] = {
                "id": pid, "filename": f"claude-code__{pid}.md",
                "title": f"New {j}", "category": "claude_code",
                "url": f"https://code.claude.com/docs/en/{pid}",
                "sha256": _sha256(f"add-{trial}-{j}"), "lastmod": "2026-12-15",
            }
            exp_added.add(pid)

        (repo / "paths_manifest.json").write_text(json.dumps({"pages": list(new_pages.values())}))
        _git("commit", "-qam", "head", cwd=repo,
             env={"GIT_AUTHOR_DATE": "2026-12-20T00:00:00Z", "GIT_COMMITTER_DATE": "2026-12-20T00:00:00Z"})

        env = {
            **os.environ,
            "CLAUDE_DOCS_CLONE": str(repo),
            "GIT_DIR": str(decoy / ".git"),
            "GIT_WORK_TREE": str(decoy),
            "GIT_INDEX_FILE": str(decoy / ".git" / "index"),
        }
        r = subprocess.run(["bash", str(MANIFEST_DIFF_SH), "--since", "2026-12-10", "--json"],
                           env=env, capture_output=True, text=True, timeout=20)
        assert r.returncode == 0, f"trial {trial}: {r.stderr}"
        assert r.stderr == "", f"recognized YYYY-MM-DD emitted stderr: {r.stderr!r}"
        diff = json.loads(r.stdout)
        assert {p["id"] for p in diff["added"]} == exp_added
        assert {p["id"] for p in diff["removed"]} == exp_removed
        assert {p["id"] for p in diff["changed"]} == exp_changed


@pytest.mark.skipif(not HAS_GIT, reason="requires git")
def test_prop_manifest_diff_since_warning_options_and_corrupt_fail_closed(tmp_path):
    """Universal invariant: recognized --since formats emit no stderr warning;
    unrecognized --since values emit a stderr warning while printing valid JSON;
    missing --since value and unknown options exit 2 (never loop); corrupt,
    legacy, duplicate-ID, or empty current manifests exit 1.

    Generalizes: v2.0.1 --since hang & unknown option fix (42a3e764) and
    v3.0.0 unrecognized --since warning & fail-closed validation (9de07e08).
    """
    rng = random.Random(4220)
    repo = tmp_path / "repo"
    repo.mkdir()
    _git("init", "-q", "-b", "main", cwd=repo)
    base = {"pages": [{"id": "a", "filename": "a.md", "sha256": _sha256("a"), "category": "c", "url": "https://code.claude.com/a"}]}
    (repo / "paths_manifest.json").write_text(json.dumps(base))
    _git("add", "paths_manifest.json", cwd=repo)
    _git("commit", "-qm", "c1", cwd=repo)
    env = {**os.environ, "CLAUDE_DOCS_CLONE": str(repo)}

    # Recognized --since forms: zero stderr warning
    good_since = [
        "1d", "7d", "30d", "24h", "48h", "2026-01-01", "2026-12-01T00:00:00Z",
        "1 day ago", "3 days ago", "2 hours ago", "1 week ago", "2 months ago", "1 year ago",
    ]
    for s in good_since:
        r = subprocess.run(["bash", str(MANIFEST_DIFF_SH), "--since", s, "--json"],
                           env=env, capture_output=True, text=True, timeout=15)
        assert r.returncode == 0 and r.stderr == "", f"--since {s!r}: rc={r.returncode} err={r.stderr!r}"
        json.loads(r.stdout)

    # Unrecognized --since forms: warning on stderr, valid JSON on stdout
    bad_since = ["yesterday", "last tuesday", "7days", "abc123", "d", "h", "10 fortnights ago", "2026/12/01", "foo\x07bar"]
    for i in range(6):
        bad_since.append(f"weird_{rng.randint(1, 999)}x")
    for s in bad_since:
        r = subprocess.run(["bash", str(MANIFEST_DIFF_SH), "--since", s, "--json"],
                           env=env, capture_output=True, text=True, timeout=15)
        assert r.returncode == 0, f"unrecognized --since {s!r} failed: {r.stderr}"
        assert "warning: --since" in r.stderr, f"no warning for {s!r}"
        json.loads(r.stdout)

    # Missing value for --since and unknown options exit 2 immediately
    for argv in (["--since"], ["--unknown"], ["-x"], ["--since=7d"], [f"--flag-{rng.randint(1, 99)}"]):
        r = subprocess.run(["bash", str(MANIFEST_DIFF_SH), *argv],
                           env=env, capture_output=True, text=True, timeout=10)
        assert r.returncode == 2, f"argv={argv!r}: expected rc=2, got {r.returncode}"

    # Corrupt / legacy / empty / duplicate-ID current manifests fail closed (exit 1)
    bad_docs = [
        "",
        "{}",
        '{"pages": []}',
        '{"categories": {}, "metadata": {}}',
        json.dumps({"pages": [{"id": "dup", "sha256": "aaa"}, {"id": "dup", "sha256": "bbb"}]}),
        json.dumps({"pages": [{"id": "", "sha256": "aaa"}]}),
        json.dumps({"pages": [{"id": "ok", "sha256": None, "fetch_status": "ok"}]}),
    ]
    for raw in bad_docs:
        (repo / "paths_manifest.json").write_text(raw)
        r = subprocess.run(["bash", str(MANIFEST_DIFF_SH), "--since", "7d", "--json"],
                           env=env, capture_output=True, text=True, timeout=15)
        assert r.returncode == 1, f"accepted corrupt manifest {raw!r}: stdout={r.stdout!r}"


# ---------------------------------------------------------------------------
# 5. project-search.sh property tests
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not HAS_GIT, reason="requires git")
def test_prop_project_search_symlinks_fixed_terms_and_env_isolation(tmp_path):
    """Universal invariant: across random git and non-git project trees,
    project-search.sh NEVER returns symlinks, replaced-directory symlinks,
    .git/, node_modules/, or gitignored files; --list equals the exact set of
    searchable regular files; search terms are literal fixed strings with zero
    execution; every output line is <= 260 chars; CDPATH & GIT_DIR cannot hijack.

    Generalizes: v3.0.0 symlink skipping, unusual names, CDPATH/GIT_DIR isolation
    (9de07e08, a7ac4f26).
    """
    rng = random.Random(4221)
    canary = tmp_path / "PS_CANARY"
    decoy = tmp_path / "decoy_git"
    decoy.mkdir()
    _git("init", "-q", "-b", "main", cwd=decoy)

    for trial in range(12):
        in_git = trial % 2 == 0
        root = tmp_path / f"ps_{trial}"
        proj = root / ("-dash-proj" if trial % 3 == 0 else "sub proj")
        proj.mkdir(parents=True)
        outside = tmp_path / f"outside_{trial}.txt"
        outside.write_text("SECRET_TOKEN a.b $(touch x)\n")

        expected_files: set[str] = set()
        # Regular files (including unusual names)
        names = [
            "app.py",
            "nested/config.json",
            f"dir space/file_{trial} 'q' [x].txt",
        ]
        token = f"TOK_{trial}_{rng.randint(100, 999)}"
        for idx, rel in enumerate(names):
            p = proj / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            line = f"{token} a.b $(touch {canary}) --help " + ("z" * (300 if idx == 0 else 5)) + "\n"
            p.write_text(line)
            expected_files.add(rel)

        # Excluded: node_modules, symlinks, ignored files
        nm = proj / "node_modules" / "pkg" / "index.js"
        nm.parent.mkdir(parents=True)
        nm.write_text(f"{token}\n")
        (proj / "file_link.txt").symlink_to(outside)
        dir_target = tmp_path / f"dir_target_{trial}"
        dir_target.mkdir()
        (dir_target / "inside.txt").write_text(f"{token}\n")
        (proj / "dir_link").symlink_to(dir_target, target_is_directory=True)

        if in_git:
            (root / ".gitignore").write_text("*.ignored\n")
            (proj / "secret.ignored").write_text(f"{token}\n")
            # Indexed path whose parent later becomes a symlink
            rep_dir = proj / "replaced"
            rep_dir.mkdir()
            (rep_dir / "escape.txt").write_text(f"{token}\n")
            _git("init", "-q", "-b", "main", cwd=root)
            _git("add", ".gitignore", cwd=root)
            _git("add", "--", str(proj.relative_to(root) / "app.py"),
                 str(proj.relative_to(root) / "file_link.txt"),
                 str(proj.relative_to(root) / "replaced" / "escape.txt"), cwd=root)
            moved = root / f"moved_{trial}"
            rep_dir.rename(moved)
            rep_dir.symlink_to(moved, target_is_directory=True)
        else:
            # Plain folder containing an unrelated .git/ dir (no HEAD/index/refs/config repo markers)
            dotgit = proj / ".git" / "ignored.txt"
            dotgit.parent.mkdir()
            dotgit.write_text(f"{token}\n")

        env = {
            **os.environ,
            "CDPATH": str(tmp_path),
            "GIT_DIR": str(decoy / ".git"),
            "GIT_WORK_TREE": str(decoy),
            "GIT_INDEX_FILE": str(decoy / ".git" / "index"),
        }
        rl = subprocess.run(["bash", str(PROJECT_SEARCH_SH), str(proj), "--list"],
                            env=env, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
        assert rl.returncode == 0, f"trial {trial}: {rl.stderr}"
        listed = set(rl.stdout.splitlines())
        assert listed == expected_files, f"trial {trial}: listed={listed} != expected={expected_files}"

        # Search for literal token, regex metachar 'a.b', shell injection, and '--help'
        rs = subprocess.run(
            ["bash", str(PROJECT_SEARCH_SH), str(proj), token, f"$(touch {canary})", "--help"],
            env=env, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL,
        )
        assert rs.returncode == 0
        assert not canary.exists(), "command injection in project-search term!"
        lines = rs.stdout.splitlines()
        matched_files = {l.split(":", 1)[0] for l in lines}
        assert matched_files == expected_files
        assert all(len(l) <= 260 for l in lines)
        # Regex metachar 'a.b' must NOT match 'axb'
        (proj / "regex_decoy.txt").write_text("axb\n")
        rr = subprocess.run(["bash", str(PROJECT_SEARCH_SH), str(proj), "a.b"],
                            env=env, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
        assert rr.returncode == 0
        assert all(not l.startswith("regex_decoy.txt:") for l in rr.stdout.splitlines())


@pytest.mark.skipif(not HAS_GIT, reason="requires git")
def test_prop_project_search_fail_closed_status2_empty_stdout(tmp_path):
    """Universal invariant: ANY damaged .git marker, git config error, git
    ls-files stderr warning (even on exit 0), or usage/pipeline error exits 2
    with completely empty stdout (never bypassing ignore rules).

    Generalizes: v3.0.0+ git diagnostic status-2 fail-closed (a7ac4f26).
    """
    modes = ["broken_config", "missing_head", "file_dotgit", "symlink_dotgit", "inside_dotgit", "ls_files_warning"]
    for idx, mode in enumerate(modes):
        root = tmp_path / f"fc_{idx}_{mode}"
        proj = root / "app"
        proj.mkdir(parents=True)
        (proj / "ok.txt").write_text("MATCH_ME\n")
        (proj / "secret.txt").write_text("MATCH_ME\n")
        env = {**os.environ}
        target = proj

        if mode == "broken_config":
            _git("init", "-q", cwd=root)
            bad_cfg = tmp_path / f"bad_{idx}.gitconfig"
            bad_cfg.write_text("[broken\n")
            env["GIT_CONFIG_GLOBAL"] = str(bad_cfg)
        elif mode == "missing_head":
            _git("init", "-q", cwd=root)
            (root / ".git" / "HEAD").unlink()
        elif mode == "file_dotgit":
            (root / ".git").write_text("gitdir: /nonexistent/path\n")
        elif mode == "symlink_dotgit":
            (root / ".git").symlink_to(tmp_path / "nowhere")
        elif mode == "inside_dotgit":
            _git("init", "-q", cwd=root)
            target = root / ".git"
            (target / "priv").write_text("MATCH_ME\n")
        elif mode == "ls_files_warning":
            _git("init", "-q", cwd=root)
            tools = tmp_path / f"tools_{idx}"
            tools.mkdir()
            gstub = tools / "git"
            gstub.write_text(
                '#!/bin/sh\nif [ "$1" = ls-files ]; then\n'
                '  printf "ok.txt\\0secret.txt\\0"\n'
                '  echo "warning: unable to access .gitignore" >&2\n'
                '  exit 0\nfi\n'
                f'exec {shlex.quote(shutil.which("git"))} "$@"\n'
            )
            gstub.chmod(0o755)
            env["PATH"] = f"{tools}{os.pathsep}{os.environ['PATH']}"

        for arg in ("--list", "MATCH_ME", "ABSENT"):
            r = subprocess.run(["bash", str(PROJECT_SEARCH_SH), str(target), arg],
                               env=env, capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
            assert r.returncode == 2 and r.stdout == "", (
                f"mode={mode} arg={arg}: expected (2, ''), got ({r.returncode}, {r.stdout!r})"
            )


# ---------------------------------------------------------------------------
# 6. section-search.sh, content-search.sh, fuzzy-search.sh property tests
# ---------------------------------------------------------------------------


def test_prop_section_search_normalization_bigrams_backslashes_and_cap(tmp_path):
    """Universal invariant: section-search.sh matches case/space-insensitively,
    handles singular/plural trailing 's' on >=4-char words, matches 3+-word
    phrases via adjacent non-stopword bigrams, keeps backslashes literal, caps
    output at 80 matches with a count note, and exits 0/1/2 cleanly.

    Generalizes: v3.0.0 section-search.sh contract (9de07e08).
    """
    rng = random.Random(4222)
    pages = []
    # 95 pages sharing "common heading" to test the 80-line cap, plus varied pages
    for i in range(95):
        pages.append({
            "filename": f"claude-code__p{i:03d}.md",
            "title": f"Common Heading {i}",
            "headings": [
                {"text": f"Relay permission prompts {i}"},
                {"text": r"Windows path C:\Users\demo" if i == 0 else f"Subtopic {i}"},
            ],
        })
    idx = tmp_path / "search_index.json"
    idx.write_text(json.dumps({"pages": pages}))
    env = {**os.environ, "CLAUDE_DOCS_INDEX": str(idx)}

    # 1. Cap at 80 + "(15 more matches not shown...)"
    rcap = subprocess.run(["bash", str(SECTION_SEARCH_SH), "common heading"],
                          env=env, capture_output=True, text=True, timeout=15)
    assert rcap.returncode == 0
    lines = rcap.stdout.splitlines()
    assert len(lines) == 81
    assert "(15 more matches not shown" in lines[-1]

    # 2. Random case/whitespace/plural/3-word-bigram queries
    for _ in range(20):
        ws = " " * rng.randint(1, 3) + rng.choice(["", "\t"])
        w1 = "".join(c.upper() if rng.random() < 0.5 else c for c in "permission")
        w2 = "".join(c.upper() if rng.random() < 0.5 else c for c in rng.choice(["prompt", "prompts"]))
        phrase = f"  {w1}{ws}{w2}{ws}tool  " if rng.random() < 0.5 else f"{w1}{ws}{w2}"
        r = subprocess.run(["bash", str(SECTION_SEARCH_SH), phrase], env=env, capture_output=True, text=True, timeout=15)
        assert r.returncode == 0, f"phrase={phrase!r} failed: {r.stderr}"
        assert any("Relay permission prompts" in l for l in r.stdout.splitlines())

    # 3. Literal backslashes stay literal (ENVIRON, not awk -v)
    rb = subprocess.run(["bash", str(SECTION_SEARCH_SH), r"c:\users\demo"], env=env, capture_output=True, text=True, timeout=15)
    assert rb.returncode == 0 and "claude-code__p000.md\tWindows path" in rb.stdout

    # 4. No match -> exit 1; bad index / no args -> exit 2
    assert subprocess.run(["bash", str(SECTION_SEARCH_SH), "zzznomatchzzz"], env=env, capture_output=True).returncode == 1
    assert subprocess.run(["bash", str(SECTION_SEARCH_SH)], env=env, capture_output=True).returncode == 2
    bad_idx = tmp_path / "bad.json"
    bad_idx.write_text("{}")
    assert subprocess.run(["bash", str(SECTION_SEARCH_SH), "x"],
                          env={**os.environ, "CLAUDE_DOCS_INDEX": str(bad_idx)}, capture_output=True).returncode == 2


def test_prop_content_search_multiline_64cap_null_title_identifiers_and_sigpipe(tmp_path):
    """Universal invariant: content-search.sh tokenizes all lines of multi-line
    args, caps at 64 distinct keywords, tolerates null titles, preserves 'use'
    while dropping stop-words (falling back if only stop-words), boosts cached
    identifiers in defining tables/headings, outputs <=20 sorted 3-column TSV
    rows, and emits zero stderr on SIGPIPE / broad queries in both strategies.

    Generalizes: v1.0.0 SIGPIPE (5ed73ef5), v2.0.0 null title + hyphen tokenizer
    (4947cc9f, eca9ab11), v2.1.0 broken-pipe quietness (78351626), and v3.0.0
    64-keyword cap, multi-line args, and identifier cache lookup (9de07e08).
    """
    rng = random.Random(4223)
    cache = tmp_path / "cache"
    cache.mkdir()
    pages = []
    for i in range(40):
        fname = f"claude-code__page_{i:02d}.md"
        title = None if i == 0 else f"Page {i} Tool Use Guide"
        terms = {"hook": rng.randint(1, 5), "agent": rng.randint(1, 3), "sdk": 1 if i % 2 == 0 else 0, "use": 2}
        pages.append({
            "filename": fname, "title": title, "word_count": rng.randint(100, 1000),
            "headings": [{"text": f"Section {i}"}], "terms": terms,
        })
        body = f"# Page {i}\n\nGeneral hook and agent content.\n"
        if i == 7:
            body += "\n| `CLAUDE_CUSTOM_FLAG` | Enables custom mode |\n"
        elif i == 12:
            body += "\nMentions CLAUDE_CUSTOM_FLAG in passing prose.\n"
        (cache / fname).write_text(body)
    idx = tmp_path / "index.json"
    idx.write_text(json.dumps({"pages": pages}))
    env = {**os.environ, "CLAUDE_DOCS_INDEX": str(idx), "CLAUDE_DOCS_CACHE_DIR": str(cache)}

    # 1. Multi-line arg + hyphenated compound + >64 distinct keywords + stop-words
    big_words = [f"kw{k}" for k in range(120)]
    queries = [
        ["the and of\nhook\nagent-sdk"],
        ["tool use"],
        ["the", "and", "of"],  # only stop-words -> falls back without crashing
        ["hook", *big_words],  # >64 keywords
        ["CLAUDE_CUSTOM_FLAG"],  # identifier lookup -> defining table row boosts page 07
    ]
    for q in queries:
        r = subprocess.run(["bash", str(CONTENT_SEARCH_SH), *q], env=env, capture_output=True, text=True, timeout=20)
        assert r.returncode == 0, f"query={q[:4]!r} stderr={r.stderr}"
        assert r.stderr == "", f"unexpected stderr for {q[:4]!r}: {r.stderr!r}"
        rows = [line.split("\t") for line in r.stdout.splitlines() if line]
        assert len(rows) <= 20
        for row in rows:
            assert len(row) == 3, f"expected 3 TSV cols, got {row!r}"
        scores = [float(row[2]) for row in rows]
        assert scores == sorted(scores, reverse=True), f"not sorted descending: {scores}"

    # Verify identifier defining-table bonus puts page_07 above page_12
    ri = subprocess.run(["bash", str(CONTENT_SEARCH_SH), "CLAUDE_CUSTOM_FLAG"], env=env, capture_output=True, text=True, timeout=15)
    top_files = [line.split("\t")[0] for line in ri.stdout.splitlines()]
    assert top_files[0] == "claude-code__page_07.md", f"expected defining table page first, got {top_files[:3]}"

    # 2. Broad query SIGPIPE silence on BOTH index strategy and grep-fallback strategy
    # Pipe directly to `head -n 1` with 1,500-page index and 1,500-file cache? Keep fast:
    # 1,500 index entries takes ~0.2s; pipe grep-fallback through closed reader too.
    big_idx = tmp_path / "big_index.json"
    big_pages = [{"filename": f"claude-code__b{i:04d}.md", "title": f"Broad {i}", "word_count": 200,
                  "headings": [], "terms": {"broad": 2}} for i in range(1500)]
    big_idx.write_text(json.dumps({"pages": big_pages}))
    pipe_cmd = f'bash {shlex.quote(str(CONTENT_SEARCH_SH))} broad | head -n 1'
    rp1 = subprocess.run(["bash", "-c", pipe_cmd],
                         env={**os.environ, "CLAUDE_DOCS_INDEX": str(big_idx), "CLAUDE_DOCS_CACHE_DIR": str(tmp_path / "no_cache")},
                         capture_output=True, text=True, timeout=20)
    assert rp1.stderr == "", f"index strategy leaked stderr on early pipe close: {rp1.stderr!r}"
    rp2 = subprocess.run(["bash", "-c", f'bash {shlex.quote(str(CONTENT_SEARCH_SH))} hook | head -n 1'],
                         env={**os.environ, "CLAUDE_DOCS_INDEX": str(tmp_path / "missing.json"), "CLAUDE_DOCS_CACHE_DIR": str(cache)},
                         capture_output=True, text=True, timeout=20)
    assert rp2.stderr == "", f"grep fallback leaked stderr on early pipe close: {rp2.stderr!r}"


def test_prop_fuzzy_search_flags_64cap_hyphens_sigpipe_and_manifest_guard(tmp_path):
    """Universal invariant: fuzzy-search.sh treats lone --help/--version/flags as
    ordinary words (never xargs/awk warnings), normalizes compound hyphens and
    multi-line input, caps to 64 words and top 10 deterministic results, emits
    zero stderr on broad queries (SIGPIPE), and fails closed on bad manifests.

    Generalizes: v1.0.0 DOCS_DIR & hyphen normalization (16cdda1f, f5348f87),
    v2.0.2 single-awk rewrite, manifest guard, tie-break (bbdac5d9, 9b0a0c8d),
    and v3.0.0 broken-pipe stderr, --help/--version, 64-word cap (a3cd2858, 9de07e08).
    """
    rng = random.Random(4224)
    pages = [
        {"filename": "claude-code__help-guide.md", "title": "Help and Version CLI"},
        {"filename": "claude-code__prompt-caching.md", "title": "Prompt Caching"},
        {"filename": "claude-code__agent-sdk-overview.md", "title": "Agent SDK"},
        {"filename": "docs__en__tie-a.md", "title": "Tie Topic"},
        {"filename": "docs__en__tie-b.md", "title": "Tie Topic"},
    ]
    # Add 2,500 pages matching "broad" to overflow pipe buffer against `head -10`
    for i in range(2500):
        pages.append({"filename": f"docs__en__broad-topic-{i:04d}.md", "title": f"Broad Topic {i}"})
    manifest = tmp_path / "paths_manifest.json"
    manifest.write_text(json.dumps({"pages": pages}))
    env = {**os.environ, "CLAUDE_DOCS_MANIFEST": str(manifest)}

    # 1. Lone flag-like queries + compound hyphens + multi-line + >64 words
    queries = [
        "--help", "--version", "-n", "-e", "-h", "--help --version",
        "prompt-caching", "prompt caching", "agent-sdk\noverview",
        " ".join(["prompt-caching"] + [f"w{i}" for i in range(100)]),
        "broad",
    ]
    for q in queries:
        r = subprocess.run(["bash", str(FUZZY_SEARCH_SH), q], env=env, capture_output=True, text=True, timeout=15)
        assert r.returncode == 0, f"query={q[:30]!r} failed: {r.stderr}"
        assert r.stderr == "", f"query={q[:30]!r} emitted stderr: {r.stderr!r}"
        out = r.stdout.splitlines()
        assert len(out) <= 10 and len(out) == len(set(out))

    # Compound hyphen matches filename with underscores/hyphens
    rh = subprocess.run(["bash", str(FUZZY_SEARCH_SH), "prompt-caching"], env=env, capture_output=True, text=True, timeout=15)
    assert rh.stdout.splitlines()[0] == "claude-code__prompt-caching.md"

    # Deterministic tie-breaking: repeated runs produce identical order
    t1 = subprocess.run(["bash", str(FUZZY_SEARCH_SH), "tie topic"], env=env, capture_output=True, text=True, timeout=15).stdout
    t2 = subprocess.run(["bash", str(FUZZY_SEARCH_SH), "tie topic"], env=env, capture_output=True, text=True, timeout=15).stdout
    assert t1 == t2 and t1.splitlines()[:2] == ["docs__en__tie-a.md", "docs__en__tie-b.md"]

    # Malformed / empty manifests fail closed with exit 1 BEFORE running pipeline
    for i, raw in enumerate(["", "  \n", "null", "[]", "{}", '{"pages": null}', "{bad"]):
        bm = tmp_path / f"bad_m_{i}.json"
        bm.write_text(raw)
        rb = subprocess.run(["bash", str(FUZZY_SEARCH_SH), "hooks"],
                            env={**os.environ, "CLAUDE_DOCS_MANIFEST": str(bm)},
                            capture_output=True, text=True, timeout=10)
        assert rb.returncode == 1, f"bad manifest {raw!r} did not fail closed"


# ---------------------------------------------------------------------------
# 7. validate-paths.sh & discover-config.sh property tests
# ---------------------------------------------------------------------------


def test_prop_validate_paths_status_accounting_and_bash32_portability(tmp_path):
    """Universal invariant: across random HTTP status matrices ({200, 301, 302,
    307, 308, 404, 500, 000}), validate-paths.sh counts Total == Reachable +
    Broken + Unreachable, counts ALL 301/302/307/308 as BOTH Redirected and
    Broken, passes --proto =https and NEVER -L to curl, exits 0 iff Broken==0
    and Unreachable==0, and contains no Bash-4-only mapfile/shuf constructs.

    Generalizes: v1.0.0 permanent redirects (3493d63d), v2.0.0 set-e exit &
    --proto guard (c0e27832, 00a967a1), v2.0.1 Bash 3.2 & 301/302/307/308/000
    accounting (42a3e764, fdd32bde, 5e2c88f2), and v2.0.2 PID shuffle seed (bbdac5d9).
    """
    # Static Bash 3.2 portability check (ignoring comments)
    code_lines = [l for l in VALIDATE_PATHS_SH.read_text().splitlines() if not l.lstrip().startswith("#")]
    code = "\n".join(code_lines)
    assert not re.search(r"\b(mapfile|readarray|shuf)\b", code)

    rng = random.Random(4225)
    bindir = tmp_path / "bin"
    _write_fake_curl(bindir)
    all_codes = ["200", "301", "302", "307", "308", "404", "500", "000"]

    for trial in range(15):
        n = rng.randint(3, 10)
        # Ensure first trial is all-200 so exit 0 path is verified alongside broken mixes
        codes = ["200"] * n if trial == 0 else [rng.choice(all_codes) for _ in range(n)]
        pages = []
        status_map = {}
        for i, c in enumerate(codes):
            u = f"https://code.claude.com/docs/en/v{trial}_{i}.md"
            pages.append({"filename": f"v{i}.md", "md_url": u})
            status_map[u] = c
        mf = tmp_path / f"mf_{trial}.json"
        mf.write_text(json.dumps({"pages": pages}))
        log = tmp_path / f"curl_{trial}.log"
        env = {
            **os.environ,
            "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
            "CLAUDE_DOCS_MANIFEST": str(mf),
            "FAKE_CURL_STATUS": json.dumps(status_map),
            "FAKE_CURL_LOG": str(log),
        }
        r = subprocess.run(["bash", str(VALIDATE_PATHS_SH)], env=env, capture_output=True, text=True, timeout=20)
        exp_ok = sum(1 for c in codes if c == "200")
        exp_redir = sum(1 for c in codes if c in ("301", "302", "307", "308"))
        exp_broken = sum(1 for c in codes if c not in ("200", "000"))
        exp_unreach = sum(1 for c in codes if c == "000")

        nums = {}
        for label in ("Total checked", "Reachable", "Redirected", "Broken", "Unreachable"):
            m = re.search(rf"^{label}:\s+(\d+)", r.stdout, re.M)
            assert m, f"missing {label} in output:\n{r.stdout}"
            nums[label] = int(m.group(1))
        assert nums["Total checked"] == n == nums["Reachable"] + nums["Broken"] + nums["Unreachable"]
        assert nums["Reachable"] == exp_ok
        assert nums["Redirected"] == exp_redir
        assert nums["Broken"] == exp_broken
        assert nums["Unreachable"] == exp_unreach
        assert r.returncode == (0 if (exp_broken == 0 and exp_unreach == 0) else 1)

        for call in _curl_calls(log):
            assert "-L" not in call["args"] and "--location" not in call["args"]
            assert "--proto" in call["args"] and call["args"][call["args"].index("--proto") + 1] == "=https"


def test_prop_discover_config_inode_dedupe_glob_safety_and_parents_status(tmp_path):
    """Universal invariant: discover-config.sh always exits 0, never reads file
    contents, deduplicates identical inodes across symlinks/HOME==proj/config_dir,
    handles leading '-', CDPATH, and glob characters safely, never doubles leading
    slashes, and reports exact --parents --status (complete/incomplete/unavailable)
    while excluding user CLAUDE.md.

    Generalizes: v3.0.0 config discovery (fa8a72e0, 9de07e08) and parent discovery
    --status reporting (47490bb6).
    """
    rng = random.Random(4226)
    for trial in range(18):
        base = tmp_path / f"dc_{trial}"
        home_name = rng.choice(["home", "home [glob]*", "home space"])
        home = base / home_name
        proj_name = rng.choice(["proj", "-dashproj", "proj space"])
        proj = home if trial % 4 == 0 else (base / "parent" / proj_name)
        (home / ".claude").mkdir(parents=True, exist_ok=True)
        (proj / ".claude").mkdir(parents=True, exist_ok=True)

        # Create random subset of unreadable (chmod 000) files to prove zero reads
        candidates = [
            home / ".claude" / "settings.json",
            home / ".claude" / "settings.local.json",
            home / ".claude" / "CLAUDE.md",
            proj / ".claude" / "settings.json",
            proj / ".claude" / "settings.local.json",
            proj / "CLAUDE.md",
            proj / ".claude" / "CLAUDE.md",
            proj / "CLAUDE.local.md",
            proj / ".mcp.json",
        ]
        created = []
        for p in candidates:
            if rng.random() < 0.6 and not p.exists():
                p.write_text("SECRET_NEVER_READ")
                if os.geteuid() != 0:
                    p.chmod(0o000)
                created.append(p)
        if rng.random() < 0.5:
            (proj / ".claude" / "agents").mkdir(exist_ok=True)

        # Optionally symlink project to home or point CLAUDE_CONFIG_DIR into project
        env = {**os.environ, "HOME": str(home), "CDPATH": str(tmp_path)}
        env.pop("CLAUDE_CONFIG_DIR", None)
        if trial % 3 == 1:
            env["CLAUDE_CONFIG_DIR"] = str(proj / ".claude")
        target = proj
        if trial % 5 == 0 and proj != home:
            sym = base / "sym_proj"
            sym.symlink_to(home, target_is_directory=True)
            target = sym

        try:
            r = subprocess.run(["bash", str(DISCOVER_CONFIG_SH), str(target)],
                               env=env, capture_output=True, text=True, timeout=15)
            assert r.returncode == 0, r.stderr
            lines = r.stdout.splitlines()
            inodes = set()
            for line in lines:
                assert not line.startswith("//"), f"doubled slash: {line!r}"
                st = os.stat(line)
                key = (st.st_dev, st.st_ino)
                assert key not in inodes, f"duplicate inode emitted: {line!r} in {lines}"
                inodes.add(key)
        finally:
            for p in created:
                if p.exists():
                    p.chmod(0o644)

    # --parents --status: complete, unavailable, and incomplete (unsearchable parent .claude)
    pbase = tmp_path / "parents_status"
    parent_dir = pbase / "org"
    child = parent_dir / "repo"
    child.mkdir(parents=True)
    (parent_dir / "CLAUDE.md").write_text("# Parent\n")
    home_p = pbase / "home"
    (home_p / ".claude").mkdir(parents=True)
    (home_p / ".claude" / "CLAUDE.md").write_text("# User\n")
    env_p = {**os.environ, "HOME": str(home_p)}
    env_p.pop("CLAUDE_CONFIG_DIR", None)

    rc = subprocess.run(["bash", str(DISCOVER_CONFIG_SH), str(child), "--parents", "--status"],
                        env=env_p, capture_output=True, text=True, timeout=15)
    assert rc.returncode == 0
    clines = rc.stdout.splitlines()
    assert clines[-1] == "parent discovery: complete"
    assert str(parent_dir / "CLAUDE.md") in clines
    assert str(home_p / ".claude" / "CLAUDE.md") not in clines

    ru = subprocess.run(["bash", str(DISCOVER_CONFIG_SH), str(pbase / "missing"), "--parents", "--status"],
                        env=env_p, capture_output=True, text=True, timeout=15)
    assert ru.returncode == 0 and ru.stdout.splitlines() == ["parent discovery: unavailable"]

    if os.geteuid() != 0:
        locked_claude = parent_dir / ".claude"
        locked_claude.mkdir()
        locked_claude.chmod(0o000)
        try:
            ri = subprocess.run(["bash", str(DISCOVER_CONFIG_SH), str(child), "--parents", "--status"],
                                env=env_p, capture_output=True, text=True, timeout=15)
            assert ri.returncode == 0
            assert ri.stdout.splitlines()[-1] == "parent discovery: incomplete"
            assert str(parent_dir / "CLAUDE.md") in ri.stdout.splitlines()
        finally:
            locked_claude.chmod(0o755)
