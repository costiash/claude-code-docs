"""Generalized property tests for the full Python pipeline & CI bug history.

Every test here generalizes one or more historical bugs from CHANGELOG.md
(v0.3.3 -> v3.0.0) and git history across ``scripts/`` and ``.github/workflows/``
into universal invariants exercised over deterministic pseudo-random and
combinatorial domains (stdlib ``random.Random`` + ``pytest.mark.parametrize``).

Offline only: no live network calls, isolated ``tmp_path`` workspaces, and fast
execution.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import time
from unittest.mock import MagicMock
from urllib.parse import urlparse

import pytest
import requests
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
WORKFLOWS_DIR = PROJECT_ROOT / ".github" / "workflows"
FETCH_SH = PROJECT_ROOT / "plugin" / "scripts" / "fetch-docs.sh"
CONTENT_SEARCH_SH = (
    PROJECT_ROOT / "plugin" / "skills" / "claude-docs" / "scripts" / "content-search.sh"
)

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import build_search_index as bsi
from fetcher.cli import (
    CHANGELOG_MD_URL,
    CHANGELOG_URL,
    build_changelog_entry,
    build_page_entry,
    map_pages_to_filenames,
    parse_fetch_limit,
)
from fetcher.config import (
    ALLOWED_DOMAINS,
    LLMS_TXT_URLS,
    MAX_DELETION_PERCENT,
    MAX_RETRIES,
    MAX_STALE_PERCENT,
    MIN_DISCOVERY_THRESHOLD,
    MIN_EXPECTED_FILES,
    SITEMAP_URLS,
)
from fetcher.content import (
    DEFAULT_RETRY_AFTER,
    MAX_RETRY_AFTER,
    _retry_after_seconds,
    body_problem,
    content_has_changed,
    discovery_get,
    fetch_changelog,
    fetch_markdown,
    save_markdown_file,
    validate_markdown_content,
)
from fetcher.discovery import discover_pages, merge_discovery
from fetcher.llms_txt import discover_from_llms_txt, parse_llms_txt
from fetcher.manifest import (
    build_manifest,
    has_url,
    load_manifest,
    pages_by_url,
    save_manifest,
)
from fetcher.paths import categorize_from_url, page_id_from_filename, url_to_filename
from fetcher.safeguards import (
    count_doc_pages,
    count_ok_doc_pages,
    validate_discovery_threshold,
    validate_manifest_transition,
)
from fetcher.sitemap import _parse_xml_safely, discover_sitemap_entries

CATEGORY_VOCAB = {
    "claude_code",
    "agent_sdk",
    "api_reference",
    "agents_and_tools",
    "about_claude",
    "core_documentation",
    "get_started",
    "test_and_evaluate",
    "prompt_library",
    "resources",
    "release_notes",
}

ALLOWED_INDEX_KEYS = {
    "filename",
    "id",
    "title",
    "category",
    "url",
    "headings",
    "terms",
    "word_count",
}
FORBIDDEN_INDEX_KEYS = {
    "content_preview",
    "preview",
    "file_path",
    "keywords",
    "positions",
    "ngrams",
}

LEGACY_ALIAS_HOSTS = ("docs.claude.com", "docs.anthropic.com")

_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]+\.md$")


def _nonblank_words(count: int, seed: int = 0) -> bytes:
    """Build ASCII words holding exactly ``count`` non-blank bytes."""
    rng = random.Random(seed)
    chunks = []
    remaining = count
    alphabet = b"abcdefghijklmnopqrstuvwxyz"
    while remaining > 0:
        n = min(remaining, rng.randint(3, 7))
        chunks.append(bytes(rng.choice(alphabet) for _ in range(n)))
        remaining -= n
    return b" ".join(chunks)


def _mock_response(
    status: int = 200, content: bytes = b"", headers: dict | None = None
) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status
    resp.content = content
    resp.text = content.decode("utf-8", errors="replace")
    resp.headers = headers or {}
    if status >= 400:
        resp.raise_for_status.side_effect = requests.HTTPError(f"HTTP {status}")
    else:
        resp.raise_for_status.return_value = None
    return resp


def _old_html_check_rejects(raw: bytes) -> bool:
    """Pre-3.0.0 decoded-text HTML check (must be strictly subsumed by body_problem)."""
    text = raw.decode("utf-8", errors="replace")
    return not text or text.startswith("<!DOCTYPE") or "<html" in text[:100]


def _extract_workflow_step(workflow_name: str, name_prefix: str) -> str:
    wf = yaml.safe_load((WORKFLOWS_DIR / workflow_name).read_text())
    jobs = wf["jobs"]
    matches = [
        step["run"]
        for job in jobs.values()
        for step in job.get("steps", [])
        if step.get("name", "").startswith(name_prefix)
    ]
    assert len(matches) == 1, f"Expected 1 step matching {name_prefix!r} in {workflow_name}"
    return matches[0]


# =============================================================================
# 1. URL -> Filename, Page ID, Categorization & Collision Properties
# =============================================================================


class TestUrlFilenameAndCategorizationProperties:
    """Generalizes BUG-PY-05, BUG-PY-06, BUG-PY-10, BUG-PY-19."""

    def test_prop_url_to_filename_sanitization_and_path_safety(self, tmp_path):
        """BUG-PY-06 (8e4975e8, v0.4.0): every URL either raises ValueError or
        produces a strictly whitelisted ``[A-Za-z0-9._-]+\\.md`` filename that
        cannot escape the target directory.
        """
        rng = random.Random(101)
        hosts = ["code.claude.com", "platform.claude.com", "example.invalid"]
        attack_fragments = [
            "../",
            "..\\..\\",
            "<script>alert(1)</script>",
            "'; DROP TABLE docs;--",
            "`id`",
            "$(whoami)",
            ";rm -rf /",
            "|cat /etc/passwd",
            "&echo hi",
            "\x00null",
            "\u202eevil",
            "\r\nX-Injected: 1",
            "<>:\"|?*",
            "   ",
            "hooks",
            "agent-sdk/python",
            "api/messages_v2",
            "page.md",
            ".md",
            "/",
        ]
        for case_idx in range(200):
            host = rng.choice(hosts)
            prefix = rng.choice(["/docs/en/", "/en/", "/"])
            n_parts = rng.randint(0, 4)
            slug = "".join(rng.choice(attack_fragments) for _ in range(n_parts))
            query = rng.choice(["", "?a=1&b=../x", "#frag"])
            url = f"https://{host}{prefix}{slug}{query}"
            try:
                fn = url_to_filename(url)
            except ValueError:
                continue
            assert _SAFE_FILENAME_RE.match(fn), (
                f"case {case_idx}: unsafe filename {fn!r} from {url!r}"
            )
            assert fn not in ("", ".md", ".", ".."), (
                f"case {case_idx}: degenerate filename {fn!r} from {url!r}"
            )
            assert "/" not in fn and "\\" not in fn, (
                f"case {case_idx}: separator survived in {fn!r} from {url!r}"
            )
            assert ".." not in fn, (
                f"case {case_idx}: INV-PY-08 '..' survived in {fn!r} from {url!r} (fetch-docs.sh rejects *..*)"
            )
            resolved = (tmp_path / fn).resolve()
            assert resolved.parent == tmp_path.resolve(), (
                f"case {case_idx}: path traversal escape {resolved} from {url!r}"
            )

        # Explicit INV-PY-08 dot-segment & multi-dot URLs: must either raise or emit no "..".
        dot_urls = [
            "https://code.claude.com/docs/en/foo..bar",
            "https://platform.claude.com/docs/en/a/../b",
            "https://platform.claude.com/docs/en/foo.",
            "https://platform.claude.com/..md",
            "https://platform.claude.com/..",
            "https://code.claude.com/docs/en/a...b",
            "https://code.claude.com/docs/en/hooks..md",
        ]
        for u in dot_urls:
            try:
                fn = url_to_filename(u)
            except ValueError:
                continue
            assert ".." not in fn and _SAFE_FILENAME_RE.match(fn), f"{u} -> {fn!r}"

    def test_prop_domain_prefix_injectivity_and_id_roundtrip(self):
        """BUG-PY-05 (6c8a842c v0.3.4, b0ab797c v0.5.0, 78dbeed4 v2.0.0):
        domain-based filename mapping separates ``code.claude.com`` from
        ``platform.claude.com``, preserves nested sub-paths without flat-vs-nested
        collisions, ignores trailing slashes, and yields injective page IDs.
        """
        rng = random.Random(102)
        words = [
            "hooks", "overview", "mcp", "python", "typescript", "settings",
            "models", "messages", "batch", "vision", "tools", "quickstart",
            "cli-reference", "sub-agents", "permissions",
        ]
        for case_idx in range(150):
            seg_a = rng.choice(words)
            seg_b = rng.choice(words)
            sub = rng.choice(["agent-sdk", "guides", "reference", "api"])

            code_flat = f"https://code.claude.com/docs/en/{seg_a}"
            code_nested = f"https://code.claude.com/docs/en/{sub}/{seg_a}"
            plat_same = f"https://platform.claude.com/docs/en/{seg_a}"
            plat_nested = f"https://platform.claude.com/docs/en/{sub}/{seg_b}"

            fn_cf = url_to_filename(code_flat)
            fn_cn = url_to_filename(code_nested)
            fn_ps = url_to_filename(plat_same)
            fn_pn = url_to_filename(plat_nested)

            assert fn_cf.startswith("claude-code__") and fn_cf.endswith(".md"), (
                f"case {case_idx}: {code_flat} -> {fn_cf}"
            )
            assert fn_cn.startswith("claude-code__") and fn_cn.endswith(".md"), (
                f"case {case_idx}: {code_nested} -> {fn_cn}"
            )
            assert fn_ps.startswith("docs__en__") and fn_ps.endswith(".md"), (
                f"case {case_idx}: {plat_same} -> {fn_ps}"
            )
            assert fn_pn.startswith("docs__en__") and fn_pn.endswith(".md"), (
                f"case {case_idx}: {plat_nested} -> {fn_pn}"
            )

            # No collision across host boundary or flat vs nested path.
            assert fn_cf != fn_cn, f"case {case_idx}: flat/nested collision {fn_cf}"
            assert fn_cf != fn_ps, f"case {case_idx}: cross-domain collision {fn_cf}"
            assert fn_cn != fn_pn, f"case {case_idx}: nested cross-domain collision {fn_cn}"

            # Trailing-slash invariance.
            for u, fn in (
                (code_flat, fn_cf),
                (code_nested, fn_cn),
                (plat_same, fn_ps),
                (plat_nested, fn_pn),
            ):
                assert url_to_filename(u + "/") == fn, (
                    f"case {case_idx}: trailing slash drift on {u}"
                )
                assert url_to_filename(u + "///") == fn, (
                    f"case {case_idx}: multi-slash drift on {u}"
                )

            # Page ID bijection on distinct filenames.
            fns = {fn_cf, fn_cn, fn_ps, fn_pn}
            ids = {page_id_from_filename(f) for f in fns}
            assert len(ids) == len(fns), f"case {case_idx}: page_id collision {fns} -> {ids}"
            for f in fns:
                pid = page_id_from_filename(f)
                assert not pid.endswith(".md") and "__" not in pid, (
                    f"case {case_idx}: malformed page_id {pid!r} from {f!r}"
                )

    def test_prop_categorize_from_url_closed_vocabulary_and_prefix_normalization(self):
        """BUG-PY-10 (38e5d1c5 v0.5.0, b0ab797c v0.5.0, 78dbeed4 v2.0.0):
        every URL maps into the closed 11-category vocabulary; ``/docs/en/``
        and ``/en/`` prefixes normalize identically; host/section routing obeys
        the manifest-reference taxonomy.
        """
        rng = random.Random(103)
        platform_routes = [
            ("/api/", "api_reference"),
            ("/agent-sdk/", "agent_sdk"),
            ("/agents-and-tools/", "agents_and_tools"),
            ("/about-claude/", "about_claude"),
            ("/test-and-evaluate/", "test_and_evaluate"),
            ("/resources/prompt-library/", "prompt_library"),
            ("/resources/", "resources"),
            ("/release-notes/", "release_notes"),
            ("/get-started", "get_started"),
            ("/build-with-claude/", "core_documentation"),
            ("/misc-section/", "core_documentation"),
        ]
        slugs = ["overview", "alpha", "beta-2", "sub/page", "deep/a/b"]

        for case_idx in range(200):
            slug = rng.choice(slugs)
            if rng.random() < 0.35:
                # code.claude.com
                if rng.random() < 0.4:
                    rel = f"/agent-sdk/{slug}"
                    expected = "agent_sdk"
                else:
                    rel = f"/{slug}"
                    expected = "claude_code"
                host = "code.claude.com"
            else:
                # platform.claude.com
                route, expected = rng.choice(platform_routes)
                if route == "/get-started":
                    rel = rng.choice(["/get-started", f"/get-started/{slug}"])
                elif route == "/resources/":
                    # Avoid accidentally starting with /resources/prompt-library/
                    rel = f"/resources/{slug}"
                else:
                    rel = f"{route}{slug}"
                host = "platform.claude.com"

            u_docs_en = f"https://{host}/docs/en{rel}"
            u_en = f"https://{host}/en{rel}"
            u_bare = f"https://{host}{rel}"

            cat_docs_en = categorize_from_url(u_docs_en)
            cat_en = categorize_from_url(u_en)
            cat_bare = categorize_from_url(u_bare)

            assert cat_docs_en in CATEGORY_VOCAB, f"case {case_idx}: {u_docs_en} -> {cat_docs_en}"
            assert cat_docs_en == expected, (
                f"case {case_idx}: {u_docs_en} expected {expected!r}, got {cat_docs_en!r}"
            )
            assert cat_docs_en == cat_en == cat_bare, (
                f"case {case_idx}: prefix drift {u_docs_en} ({cat_docs_en}) vs "
                f"{u_en} ({cat_en}) vs {u_bare} ({cat_bare})"
            )
            if host == "platform.claude.com":
                assert cat_docs_en != "claude_code", (
                    f"case {case_idx}: platform URL mis-categorized as claude_code: {u_docs_en}"
                )

    def test_prop_map_pages_to_filenames_skips_unmappable_aborts_collision(self):
        """BUG-PY-19 (eca9ab11 v2.0.0): single unmappable URLs are skipped
        without crashing the run, while any filename collision aborts loudly.
        """
        rng = random.Random(104)
        bad_urls = [
            "https://code.claude.com/docs/en/",
            "https://code.claude.com/docs/en",
            "https://platform.claude.com/",
            "https://platform.claude.com/???",
            "https://platform.claude.com/.md",
        ]
        for case_idx in range(80):
            n_good = rng.randint(2, 12)
            good = [
                {
                    "url": f"https://{'code' if i % 2 == 0 else 'platform'}.claude.com/docs/en/p{case_idx}_{i}"
                }
                for i in range(n_good)
            ]
            n_bad = rng.randint(0, 4)
            mixed = list(good) + [{"url": rng.choice(bad_urls)} for _ in range(n_bad)]
            rng.shuffle(mixed)

            pairs = map_pages_to_filenames(mixed)
            assert len(pairs) == n_good, (
                f"case {case_idx}: expected {n_good} mapped pages, got {len(pairs)}"
            )
            fns = [fn for _, fn in pairs]
            assert len(fns) == len(set(fns)), f"case {case_idx}: duplicate filenames {fns}"
            assert [r["url"] for r, _ in pairs] == [
                r["url"] for r in mixed if r in good
            ], f"case {case_idx}: order not preserved"

            # Inject a collision (either exact duplicate URL or trailing-slash twin).
            victim = rng.choice(good)["url"]
            twin = victim + ("/" if rng.random() < 0.5 else "")
            colliding = list(mixed) + [{"url": twin}]
            rng.shuffle(colliding)
            with pytest.raises(ValueError, match="collision"):
                map_pages_to_filenames(colliding)

        # INV-PY-09: reserved changelog.md / id="changelog" cannot be clobbered by discovery.
        for cl_url in (
            "https://platform.claude.com/changelog",
            "https://platform.claude.com/changelog.md",
            "https://platform.claude.com/changelog/",
        ):
            with pytest.raises(ValueError, match="collision"):
                map_pages_to_filenames(
                    [{"url": "https://code.claude.com/docs/en/hooks"}, {"url": cl_url}]
                )


# =============================================================================
# 2. Manifest Loader, has_url, UTC generated_at & Round-Trip Properties
# =============================================================================


class TestManifestLoaderAndContractProperties:
    """Generalizes BUG-PY-03, BUG-PY-17, BUG-PY-18, BUG-PY-36."""

    def test_prop_load_manifest_fails_closed_on_corrupt_json_and_non_object_top_level(
        self, tmp_path
    ):
        """BUG-PY-18 (eca9ab11 v2.0.0, 8e4975e8 v0.4.0): ANY existing manifest
        that is unparseable, empty/whitespace, truncated, concatenated, or
        non-object JSON MUST raise SystemExit (never silently return clean-start).
        """
        rng = random.Random(201)
        valid_sample = json.dumps(
            {
                "schema_version": 2,
                "generated_at": "2026-09-17T00:00:00Z",
                "pages": [{"id": f"p{i}", "url": f"https://code.claude.com/docs/en/p{i}"} for i in range(5)],
            }
        )
        non_objects = [
            "[]",
            "[1, 2, 3]",
            '[{"url": "x"}]',
            "null",
            "true",
            "false",
            "0",
            "42",
            "-3.14",
            '"a string"',
            "{} {}",
            '{"schema_version": 2, "pages": []} {"extra": 1}',
            "",
            "   \n\t  ",
        ]
        payloads = list(non_objects)
        # Generate random truncations of valid JSON + random garbage strings.
        for _ in range(50):
            cut = rng.randint(1, len(valid_sample) - 1)
            payloads.append(valid_sample[:cut])
        for _ in range(36):
            garbage = "".join(rng.choice("{}[]\",:abc0123 \n\t") for _ in range(rng.randint(1, 30)))
            try:
                parsed = json.loads(garbage)
                if isinstance(parsed, dict):
                    garbage = "{" + garbage
            except Exception:
                pass
            payloads.append(garbage)

        manifest_file = tmp_path / "paths_manifest.json"
        for idx, raw in enumerate(payloads):
            manifest_file.write_text(raw, encoding="utf-8")
            with pytest.raises(SystemExit) as exc:
                load_manifest(manifest_file)
            assert exc.value.code != 0, f"case {idx}: exited 0 on corrupt manifest {raw!r}"

    def test_prop_load_manifest_v2_non_object_page_entry_fails_closed_vs_legacy_empty(
        self, tmp_path
    ):
        """BUG-PY-36 (e38795be v2.0.3): v2 manifests containing ANY non-dict
        element in ``pages`` must fail closed inside ``load_manifest()``,
        whereas valid-JSON non-v2/legacy manifests yield clean-start empty v2.
        """
        rng = random.Random(202)
        non_dicts = [None, 0, 42, -1, 3.14, True, False, "page", "", [], ["url"]]
        manifest_file = tmp_path / "paths_manifest.json"

        # 80 corrupt v2 manifests with non-object entries at random positions.
        for case_idx in range(80):
            n_good = rng.randint(0, 10)
            pages = [
                {"id": f"p{i}", "url": f"https://code.claude.com/docs/en/p{i}"}
                for i in range(n_good)
            ]
            n_bad = rng.randint(1, 3)
            for _ in range(n_bad):
                pos = rng.randint(0, len(pages))
                pages.insert(pos, rng.choice(non_dicts))
            manifest_file.write_text(json.dumps({"schema_version": 2, "pages": pages}))
            with pytest.raises(SystemExit) as exc:
                load_manifest(manifest_file)
            assert exc.value.code != 0, f"v2 corrupt case {case_idx} did not fail closed"

        # 80 legacy / non-v2 manifests (including odd entries or non-list pages) -> empty v2.
        non_v2_versions = [None, 0, 1, 3, "2", "1.0", False]
        for case_idx in range(80):
            if rng.random() < 0.5:
                doc = {
                    "schema_version": rng.choice(non_v2_versions),
                    "pages": [rng.choice(non_dicts), {"url": "https://code.claude.com/docs/en/x"}],
                }
            elif rng.random() < 0.5:
                doc = {"metadata": {"version": 1}, "categories": {"core": ["/en/docs/x"]}}
            else:
                # schema_version == 2 but pages is not a list
                doc = {"schema_version": 2, "pages": rng.choice([None, {}, "nope", 123])}
            manifest_file.write_text(json.dumps(doc))
            loaded = load_manifest(manifest_file)
            assert loaded == {"schema_version": 2, "pages": []}, (
                f"legacy case {case_idx}: {doc!r} -> {loaded!r}"
            )

    def test_prop_has_url_and_pages_by_url_handle_arbitrary_corrupt_url_types(self):
        """BUG-PY-36 (a6ecd3a0 v2.0.3): ``has_url()`` accepts ONLY non-empty
        strings, and ``pages_by_url()`` never crashes on unhashable values
        (lists, dicts) and indexes exactly the pages passing ``has_url()``.
        """
        rng = random.Random(203)
        bad_urls = [None, "", 0, 42, 3.14, True, False, [], ["https://a"], {"u": "x"}]

        for case_idx in range(100):
            pages = []
            expected_urls = set()
            for i in range(rng.randint(1, 20)):
                kind = rng.random()
                if kind < 0.5:
                    u = f"https://code.claude.com/docs/en/p{case_idx}_{i}"
                    entry = {"id": f"p{i}", "url": u}
                    assert has_url(entry) is True, f"case {case_idx}: valid url rejected: {entry}"
                    expected_urls.add(u)
                elif kind < 0.85:
                    entry = {"id": f"b{i}", "url": rng.choice(bad_urls)}
                    assert has_url(entry) is False, f"case {case_idx}: bad url accepted: {entry}"
                else:
                    entry = {"id": f"m{i}"}  # missing url key
                    assert has_url(entry) is False, f"case {case_idx}: missing url accepted"
                pages.append(entry)

            indexed = pages_by_url({"schema_version": 2, "pages": pages})
            assert set(indexed.keys()) == expected_urls, (
                f"case {case_idx}: indexed keys mismatch {set(indexed.keys())} != {expected_urls}"
            )

    @pytest.mark.parametrize(
        "tz_name",
        [
            "UTC",
            "America/New_York",
            "America/Los_Angeles",
            "Asia/Tokyo",
            "Asia/Kolkata",
            "Pacific/Auckland",
            "Etc/GMT+12",
            "Etc/GMT-14",
        ],
    )
    def test_prop_build_manifest_utc_generated_at_and_deterministic_sort(
        self, tmp_path, tz_name
    ):
        """BUG-PY-17 & BUG-PY-03 (4947cc9f v2.0.0, 9eb16d0): ``generated_at`` is
        true UTC (not local wall time mislabeled 'Z') across every timezone,
        pages are deterministically sorted by ``id``, and save/load round-trips.
        """
        rng = random.Random(hash(tz_name) & 0xFFFF)
        old_tz = os.environ.get("TZ")
        try:
            os.environ["TZ"] = tz_name
            if hasattr(time, "tzset"):
                time.tzset()

            for trial in range(8):
                before = datetime.now(timezone.utc)
                n = rng.randint(2, 15)
                ids = [f"cat/page-{rng.randint(100, 999)}-{i}" for i in range(n)]
                pages = [
                    {
                        "id": pid,
                        "filename": pid.replace("/", "__") + ".md",
                        "url": f"https://code.claude.com/docs/en/{pid}",
                        "md_url": f"https://code.claude.com/docs/en/{pid}.md",
                        "title": f"Title {pid}",
                        "category": "claude_code",
                        "sha256": hashlib.sha256(pid.encode()).hexdigest(),
                        "lastmod": None,
                        "fetch_status": "ok",
                    }
                    for pid in ids
                ]
                shuffled = list(pages)
                rng.shuffle(shuffled)

                m1 = build_manifest(pages, sources=["https://code.claude.com/docs/llms.txt"])
                m2 = build_manifest(shuffled, sources=["https://code.claude.com/docs/llms.txt"])
                after = datetime.now(timezone.utc)

                ts = m1["generated_at"]
                assert ts.endswith("Z"), f"TZ={tz_name} trial={trial}: missing Z in {ts!r}"
                parsed = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                assert before <= parsed <= after, (
                    f"TZ={tz_name} trial={trial}: generated_at {ts!r} outside UTC "
                    f"[{before.isoformat()}, {after.isoformat()}] — local time leaked!"
                )
                assert [p["id"] for p in m1["pages"]] == sorted(ids)
                assert m1["pages"] == m2["pages"], (
                    f"TZ={tz_name} trial={trial}: non-deterministic page ordering"
                )

                out = tmp_path / f"m_{trial}.json"
                save_manifest(out, m1)
                assert load_manifest(out) == m1
        finally:
            if old_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old_tz
            if hasattr(time, "tzset"):
                time.tzset()


# =============================================================================
# 3. Discovery (llms.txt, Sitemap, XXE, Union, Allowlist, Retries) Properties
# =============================================================================


class TestDiscoveryLlmsSitemapAndAllowlistProperties:
    """Generalizes BUG-PY-01, BUG-PY-02, BUG-PY-07, BUG-PY-08, BUG-PY-09,
    BUG-PY-13, BUG-PY-21, BUG-PY-25, BUG-PY-26, BUG-PY-27, BUG-PY-31.
    """

    def test_prop_parse_llms_txt_roundtrip_and_preamble_rejection(self):
        """BUG-PY-08 & BUG-PY-13 (78dbeed4 v2.0.0): ``parse_llms_txt`` recovers
        every valid ``.md`` link (both ``:`` and ``-`` separators, or no desc,
        ``-`` and ``*`` bullets) and ignores arbitrary non-link / non-``.md`` noise.
        """
        rng = random.Random(301)
        noise_lines = [
            "# Documentation Index",
            "## Available Languages",
            "> Official docs preamble",
            "---",
            "https://platform.claude.com",
            "- English (en) - 549 pages - /docs - Content included below",
            "- [HTML Link](https://code.claude.com/docs/en/hooks)",
            "- [PDF](https://code.claude.com/docs/en/guide.pdf)",
            "- [Broken link](not-a-url.md)",
            "Plain text with [inline](https://code.claude.com/docs/en/x.md) link",
            "",
        ]
        hosts = ["code.claude.com", "platform.claude.com"]
        for case_idx in range(100):
            expected = []
            lines = []
            n_items = rng.randint(1, 15)
            for i in range(n_items):
                if rng.random() < 0.6:
                    lines.append(rng.choice(noise_lines))
                host = rng.choice(hosts)
                slug = f"sec-{i}/page-{rng.randint(1, 99)}"
                url = f"https://{host}/docs/en/{slug}"
                md_url = url + ".md"
                title = f"Page Title {case_idx} {i}"
                bullet = rng.choice(["-", "*", "  -", "  *"])
                desc_kind = rng.choice(["colon", "dash", "none", "trailing_space"])
                if desc_kind == "colon":
                    desc = f"Desc for page {i}"
                    line = f"{bullet} [{title}]({md_url}): {desc}"
                elif desc_kind == "dash":
                    desc = f"Agent guide {i}"
                    line = f"{bullet} [{title}]({md_url}) - {desc}"
                elif desc_kind == "trailing_space":
                    desc = None
                    line = f"{bullet} [{title}]({md_url})   "
                else:
                    desc = None
                    line = f"{bullet} [{title}]({md_url})"
                lines.append(line)
                expected.append(
                    {"url": url, "md_url": md_url, "title": title, "description": desc}
                )
            lines.append(rng.choice(noise_lines))

            parsed = parse_llms_txt("\n".join(lines))
            assert parsed == expected, f"case {case_idx}: mismatch {parsed!r} != {expected!r}"

    def test_prop_merge_discovery_enforces_https_and_allowed_domains_choke_point(self):
        """BUG-PY-07, BUG-PY-08, BUG-PY-13, BUG-PY-21 (6c47dc33, 78dbeed4,
        00a967a1, 0aee8a56): ``merge_discovery`` is the single allowlist choke
        point — non-HTTPS or disallowed-host records (in EITHER ``url`` or
        ``md_url``) are always dropped; canonical config sources never contain
        legacy aliases; allowed records merge title + lastmod cleanly and sort.
        """
        # Config sources invariant: canonical hosts only, never legacy redirect aliases.
        for src in list(SITEMAP_URLS) + list(LLMS_TXT_URLS):
            parsed = urlparse(src)
            assert parsed.scheme == "https", f"non-https discovery source: {src}"
            assert parsed.hostname in ALLOWED_DOMAINS, f"disallowed source: {src}"
            assert parsed.hostname not in LEGACY_ALIAS_HOSTS, f"legacy alias source: {src}"

        rng = random.Random(302)
        good_hosts = ["code.claude.com", "platform.claude.com"]
        bad_hosts = [
            "docs.claude.com",
            "docs.anthropic.com",
            "evil.example",
            "code.claude.com.evil.com",
            "notcode.claude.com",
            "localhost",
            "127.0.0.1",
            "anthropic.com",
        ]
        bad_schemes = ["http", "ftp", "file", "javascript", "data"]

        for case_idx in range(150):
            llms_records = []
            sitemap_entries = []
            expected_allowed_urls = set()
            expected_titles = {}
            expected_lastmods = {}

            # Allowed records (some in both, some llms-only, some sitemap-only).
            for i in range(rng.randint(1, 8)):
                host = rng.choice(good_hosts)
                canonical = f"https://{host}/docs/en/p{case_idx}_{i}"
                expected_allowed_urls.add(canonical)
                in_llms = rng.random() < 0.7
                in_sm = rng.random() < 0.7 or not in_llms
                if in_llms:
                    title = f"Title {i}"
                    slash = "/" if rng.random() < 0.4 else ""
                    llms_records.append(
                        {"url": canonical + slash, "md_url": canonical + ".md", "title": title}
                    )
                    expected_titles[canonical] = title
                if in_sm:
                    lm = f"2026-07-{(i % 28) + 1:02d}T00:00:00Z" if rng.random() < 0.6 else None
                    slash = "/" if rng.random() < 0.4 else ""
                    sitemap_entries.append({"url": canonical + slash, "lastmod": lm})
                    expected_lastmods[canonical] = lm

            # Adversarial / disallowed records (must ALL be dropped).
            for j in range(rng.randint(1, 6)):
                attack_kind = rng.choice(
                    ["bad_host_llms", "bad_scheme_llms", "split_md_url", "bad_host_sm", "bad_scheme_sm"]
                )
                if attack_kind == "bad_host_llms":
                    u = f"https://{rng.choice(bad_hosts)}/docs/en/bad{j}"
                    llms_records.append({"url": u, "md_url": u + ".md", "title": "Evil"})
                elif attack_kind == "bad_scheme_llms":
                    u = f"{rng.choice(bad_schemes)}://{rng.choice(good_hosts)}/docs/en/bad{j}"
                    llms_records.append({"url": u, "md_url": u + ".md", "title": "Downgrade"})
                elif attack_kind == "split_md_url":
                    good_u = f"https://{rng.choice(good_hosts)}/docs/en/poison{j}"
                    evil_md = f"https://{rng.choice(bad_hosts)}/docs/en/poison{j}.md"
                    llms_records.append({"url": good_u, "md_url": evil_md, "title": "Poison"})
                elif attack_kind == "bad_host_sm":
                    u = f"https://{rng.choice(bad_hosts)}/docs/en/smbad{j}"
                    sitemap_entries.append({"url": u, "lastmod": "2026-07-01"})
                else:
                    u = f"{rng.choice(bad_schemes)}://{rng.choice(good_hosts)}/docs/en/smbad{j}"
                    sitemap_entries.append({"url": u, "lastmod": "2026-07-01"})

            # INV-PY-10 & INV-PY-11: multi-tenant raw.githubusercontent.com non-changelog,
            # uppercase hosts, explicit ports, and userinfo must ALWAYS be dropped.
            extra_evil = [
                f"https://raw.githubusercontent.com/attacker/r{case_idx}/main/evil",
                f"https://raw.githubusercontent.com/anthropics/claude-code/main/../../attacker/p{case_idx}",
                "https://CODE.CLAUDE.COM/docs/en/hooks",
                "https://code.claude.com:443/docs/en/hooks",
                "https://code.claude.com:8443/docs/en/hooks",
                "https://user:pass@code.claude.com/docs/en/hooks",
            ]
            for eu in rng.sample(extra_evil, 3):
                llms_records.append({"url": eu, "md_url": eu + ".md", "title": "Bypass"})
                sitemap_entries.append({"url": eu, "lastmod": "2026-07-01"})

            merged = merge_discovery(llms_records, sitemap_entries)
            merged_urls = [p["url"] for p in merged]

            assert merged_urls == sorted(expected_allowed_urls), (
                f"case {case_idx}: merged URLs {merged_urls} != {sorted(expected_allowed_urls)}"
            )
            for p in merged:
                for field in ("url", "md_url"):
                    pr = urlparse(p[field])
                    assert pr.scheme == "https" and pr.netloc in ALLOWED_DOMAINS, (
                        f"case {case_idx}: disallowed {field}={p[field]!r} escaped choke point"
                    )
                assert p["title"] == expected_titles.get(p["url"])
                assert p["lastmod"] == expected_lastmods.get(p["url"])

        # INV-PY-13 cross-source poisoning: bad md_url in llms.txt must not drop clean sitemap page.
        poisoned_llms = [
            {
                "url": "https://code.claude.com/docs/en/hooks",
                "md_url": "https://evil.example/hooks.md",
                "title": "Poison",
            }
        ]
        clean_sm = [{"url": "https://code.claude.com/docs/en/hooks", "lastmod": "2026-09-01"}]
        rescued = merge_discovery(poisoned_llms, clean_sm)
        assert rescued == [
            {
                "url": "https://code.claude.com/docs/en/hooks",
                "md_url": "https://code.claude.com/docs/en/hooks.md",
                "title": None,
                "lastmod": "2026-09-01",
            }
        ]

    def test_prop_xml_parser_rejects_dtd_entity_at_any_offset_and_case(self):
        """BUG-PY-01, BUG-PY-02 & INV-PY-12 (b62e320, 0aee8a56, 298c4151, fdd32bde):
        ``_parse_xml_safely`` parses valid namespaced/plain XML without
        ``XMLParser`` kwargs errors and rejects any document containing
        ``<!DOCTYPE`` or ``<!ENTITY`` across UTF-8 AND UTF-16 (BOM, LE, BE)
        regardless of case or comment padding length.
        """
        rng = random.Random(303)

        def rand_case(word: str) -> bytes:
            return "".join(c.upper() if rng.random() < 0.5 else c.lower() for c in word).encode()

        # 120 UTF-8 XXE / DTD payloads with randomized padding (0..16 KB) and casing.
        for case_idx in range(120):
            pad_len = rng.choice([0, 10, 512, 2048, 2049, 4096, 8192, 16384])
            pad_comment = b"<!-- " + (b"x" * pad_len) + b" -->" if pad_len else b""
            decl = rand_case("doctype") if rng.random() < 0.5 else rand_case("entity")
            if decl.lower() == b"doctype":
                attack = b"<!" + decl + b' x [<!ENTITY a "b">]>'
            else:
                attack = b"<!" + decl + b' xxe SYSTEM "file:///etc/passwd">'
            xml = b'<?xml version="1.0"?>' + pad_comment + attack + b"<urlset/>"
            with pytest.raises(ValueError, match="DTD/ENTITY"):
                _parse_xml_safely(xml)

        # INV-PY-12: 60 UTF-16 (BOM, LE, BE) DTD/ENTITY payloads must ALL be rejected.
        for case_idx in range(60):
            enc = rng.choice(["utf-16", "utf-16-le", "utf-16-be"])
            pad = "<!-- " + ("p" * rng.choice([0, 64, 3000])) + " -->"
            xml_str = (
                '<?xml version="1.0" encoding="UTF-16"?>'
                + pad
                + '<!DOCTYPE lolz [<!ENTITY e "EXPANDED">]>'
                + '<urlset><url><loc>https://code.claude.com/docs/en/&e;</loc></url></urlset>'
            )
            with pytest.raises(ValueError, match="DTD/ENTITY"):
                _parse_xml_safely(xml_str.encode(enc))

        # Valid UTF-16 sitemaps WITHOUT DTDs still parse cleanly.
        for enc in ("utf-16", "utf-16-le", "utf-16-be"):
            clean_u16 = (
                '<?xml version="1.0" encoding="UTF-16"?>'
                '<urlset><url><loc>https://code.claude.com/docs/en/hooks</loc></url></urlset>'
            ).encode(enc)
            assert _parse_xml_safely(clean_u16).tag.endswith("urlset")

        # 60 valid namespaced and plain UTF-8 XML sitemaps parse cleanly.
        for case_idx in range(60):
            ns_attr = (
                ' xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
                if rng.random() < 0.5
                else ""
            )
            n_urls = rng.randint(1, 10)
            items = "".join(
                f"<url><loc>https://code.claude.com/docs/en/p{case_idx}_{i}</loc></url>"
                for i in range(n_urls)
            )
            comment = f"<!-- generated {case_idx} -->" if rng.random() < 0.5 else ""
            raw = f'<?xml version="1.0" encoding="UTF-8"?>{comment}<urlset{ns_attr}>{items}</urlset>'.encode()
            root = _parse_xml_safely(raw)
            assert root.tag.endswith("urlset"), f"case {case_idx}: unexpected root {root.tag}"

    def test_prop_discovery_utf8_trailing_sep_and_disallowed_source_fail_closed(
        self, monkeypatch
    ):
        """INV-PY-13, INV-PY-14 & trailing-separator fix:
        - ``parse_llms_txt`` preserves entries with trailing ``:``/``-`` and blank desc.
        - ``discover_from_llms_txt`` decodes UTF-8 bytes even when ``requests``
          defaults ``response.encoding`` to ISO-8859-1 on ``text/plain``.
        - Both ``discover_from_llms_txt`` and ``discover_sitemap_entries`` abort
          per source when ALL entries have disallowed scheme/host.
        """
        monkeypatch.setattr("fetcher.content.time.sleep", lambda *_: None)
        rng = random.Random(307)

        # 1. Trailing ":" / "-" with empty description is accepted as description=None.
        for i in range(50):
            sep = rng.choice([":", "-", " :", " -"])
            ws = " " * rng.randint(0, 5)
            u = f"https://code.claude.com/docs/en/t{i}"
            line = f"- [Title {i}]({u}.md){sep}{ws}"
            recs = parse_llms_txt(line)
            assert recs == [{"url": u, "md_url": u + ".md", "title": f"Title {i}", "description": None}], (
                f"trailing-sep case {i}: {line!r} -> {recs!r}"
            )

        # 2. INV-PY-14: UTF-8 bytes decoded faithfully even when .text is ISO-8859-1 mojibake.
        utf8_titles = ["Hooks — Overview", "Café Guide", "日本語ドキュメント", "Smart “Quotes”"]
        for i, title in enumerate(utf8_titles):
            raw = f"- [{title}](https://code.claude.com/docs/en/u{i}.md): résumé\n".encode("utf-8")
            resp = MagicMock()
            resp.status_code = 200
            resp.content = raw
            resp.text = raw.decode("iso-8859-1")  # simulates requests default on text/plain
            resp.raise_for_status.return_value = None
            session = MagicMock()
            session.get.return_value = resp
            recs = discover_from_llms_txt(session, urls=["https://code.claude.com/docs/llms.txt"])
            assert recs[0]["title"] == title, f"UTF-8 mojibake: got {recs[0]['title']!r}, expected {title!r}"

        # 3. INV-PY-13: source emitting ONLY disallowed URLs aborts per source.
        disallowed_llms = [
            b"- [API](http://platform.claude.com/docs/en/api.md): http downgrade\n",
            b"- [Legacy](https://docs.anthropic.com/docs/en/api.md): alias\n",
            b"- [Evil](https://raw.githubusercontent.com/attacker/repo/main/x.md): multi-tenant\n",
        ]
        for body in disallowed_llms:
            session = MagicMock()
            session.get.return_value = _mock_response(200, body)
            with pytest.raises(RuntimeError, match="0 allowed entries"):
                discover_from_llms_txt(session, urls=["https://code.claude.com/docs/llms.txt"])

        disallowed_sitemaps = [
            b'<?xml version="1.0"?><urlset><url><loc>https://docs.anthropic.com/docs/en/api</loc></url></urlset>',
            b'<?xml version="1.0"?><urlset><url><loc>http://code.claude.com/docs/en/hooks</loc></url></urlset>',
            b'<?xml version="1.0"?><urlset><url><loc>https://CODE.CLAUDE.COM/docs/en/hooks</loc></url></urlset>',
        ]
        for body in disallowed_sitemaps:
            session = MagicMock()
            session.get.return_value = _mock_response(200, body)
            with pytest.raises(RuntimeError, match="zero English"):
                discover_sitemap_entries(session, urls=["https://code.claude.com/docs/sitemap.xml"])

    def test_prop_discover_sitemap_filters_english_strips_html_and_merges_lastmod(
        self, monkeypatch
    ):
        """BUG-PY-09 (235ff4ff v0.4.0, 78dbeed4 v2.0.0): sitemap discovery
        keeps only English non-``/examples/`` non-``/legacy/`` URLs, strips
        ``.html`` and trailing slashes, deduplicates, prefers non-None
        ``lastmod`` over ``None``, and returns sorted entries.
        """
        monkeypatch.setattr("fetcher.content.time.sleep", lambda *_: None)
        rng = random.Random(304)

        for case_idx in range(60):
            ns = ' xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"' if rng.random() < 0.5 else ""
            url_elems = []
            expected: dict[str, str | None] = {}

            # Valid English entries (with random .html, trailing /, duplicate lastmod).
            for i in range(rng.randint(2, 10)):
                host = rng.choice(["code.claude.com", "platform.claude.com"])
                prefix = rng.choice(["/docs/en/", "/en/"])
                base_path = f"{prefix}sec/p{case_idx}_{i}"
                canonical = f"https://{host}{base_path}"
                suffix = rng.choice(["", "/", ".html"])
                lm = f"2026-08-{(i % 28) + 1:02d}T00:00:00Z" if rng.random() < 0.5 else None

                # Emit optional duplicate without lastmod first to test lastmod preference.
                if rng.random() < 0.35:
                    url_elems.append(f"<url><loc>{canonical}</loc></url>")
                    expected.setdefault(canonical, None)

                lm_xml = f"<lastmod>{lm}</lastmod>" if lm else ""
                url_elems.append(f"<url><loc>{canonical}{suffix}</loc>{lm_xml}</url>")
                if canonical not in expected or (expected[canonical] is None and lm):
                    expected[canonical] = lm

            # Filtered-out entries: non-English, /examples/, /legacy/, non-doc, empty loc.
            excluded_locs = [
                f"https://code.claude.com/docs/de/p{case_idx}",
                f"https://code.claude.com/docs/fr/p{case_idx}",
                f"https://platform.claude.com/ja/p{case_idx}",
                f"https://code.claude.com/docs/en/examples/demo{case_idx}",
                f"https://platform.claude.com/docs/en/legacy/old{case_idx}",
                "https://code.claude.com/pricing",
            ]
            for loc in rng.sample(excluded_locs, rng.randint(1, len(excluded_locs))):
                url_elems.append(f"<url><loc>{loc}</loc></url>")
            url_elems.append("<url><loc></loc></url>")
            rng.shuffle(url_elems)

            xml = f'<?xml version="1.0"?><urlset{ns}>{"".join(url_elems)}</urlset>'.encode()
            session = MagicMock()
            session.get.return_value = _mock_response(200, xml)

            result = discover_sitemap_entries(session, urls=["https://code.claude.com/docs/sitemap.xml"])
            expected_list = [{"url": u, "lastmod": expected[u]} for u in sorted(expected)]
            assert result == expected_list, (
                f"case {case_idx}: sitemap output mismatch {result!r} != {expected_list!r}"
            )

    def test_prop_discovery_fail_closed_with_retries_and_redirect_rejection(
        self, monkeypatch
    ):
        """BUG-PY-25, BUG-PY-26, BUG-PY-27 (0aee8a56, 298c4151, fdd32bde,
        5e2c88f2 v2.0.1): discovery retries transient blips before failing
        closed, aborts if ANY source fails/redirects/returns 0 entries, always
        sets ``allow_redirects=False``, and never sleeps after its final 429 try.
        """
        rng = random.Random(305)
        good_llms = b"- [Hooks](https://code.claude.com/docs/en/hooks.md): Hook guide\n"
        good_sm = (
            b'<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            b"<url><loc>https://code.claude.com/docs/en/hooks</loc></url></urlset>"
        )

        # 1. Transient blips (1..MAX_RETRIES-1 failures followed by 200) always recover.
        for fail_count in range(1, MAX_RETRIES):
            for fail_kind in ("conn", "503", "429"):
                sleeps = []
                monkeypatch.setattr("fetcher.content.time.sleep", sleeps.append)
                outcomes = []
                for _ in range(fail_count):
                    if fail_kind == "conn":
                        outcomes.append(requests.ConnectionError("transient"))
                    elif fail_kind == "503":
                        outcomes.append(_mock_response(503, b"busy"))
                    else:
                        outcomes.append(_mock_response(429, b"slow", {"Retry-After": "7"}))
                outcomes.append(_mock_response(200, good_llms))

                session = MagicMock()
                session.get.side_effect = outcomes
                recs = discover_from_llms_txt(session, urls=["https://code.claude.com/docs/llms.txt"])
                assert len(recs) == 1
                assert len(sleeps) == fail_count
                assert all(
                    call.kwargs.get("allow_redirects") is False
                    for call in session.get.call_args_list
                )

        # 2. All-429 discovery_get sleeps MAX_RETRIES - 1 times (NEVER after final attempt!).
        for retry_after in ("0", "5", "120", "9999", "Wed, 21 Oct 2026 07:28:00 GMT"):
            sleeps = []
            monkeypatch.setattr("fetcher.content.time.sleep", sleeps.append)
            session = MagicMock()
            session.get.return_value = _mock_response(429, b"", {"Retry-After": retry_after})
            with pytest.raises(requests.exceptions.RequestException, match="429"):
                discovery_get(session, "https://code.claude.com/docs/llms.txt")
            assert len(sleeps) == MAX_RETRIES - 1, (
                f"Retry-After={retry_after!r}: expected {MAX_RETRIES - 1} sleeps, got {sleeps}"
            )

        # 3. Every 3xx redirect status (sampled across 300..399) fails closed on discovery_get.
        monkeypatch.setattr("fetcher.content.time.sleep", lambda *_: None)
        redirect_codes = sorted({300, 301, 302, 303, 307, 308} | {rng.randint(300, 399) for _ in range(24)})
        for code in redirect_codes:
            session = MagicMock()
            session.get.return_value = _mock_response(
                code, b"", {"Location": "https://evil.example/moved"}
            )
            with pytest.raises(requests.exceptions.RequestException, match=f"redirect {code}"):
                discovery_get(session, "https://code.claude.com/docs/sitemap.xml")
            assert session.get.call_args.kwargs.get("allow_redirects") is False

        # 4. Partial source failure (1 good + 1 dead/empty/format-drifted) always aborts.
        for bad_kind in ("http500", "redirect301", "empty_body", "no_links"):
            session = MagicMock()

            def side_effect(url, **kwargs):
                if "good" in url:
                    return _mock_response(200, good_llms if "llms" in url else good_sm)
                if bad_kind == "http500":
                    return _mock_response(500, b"boom")
                if bad_kind == "redirect301":
                    return _mock_response(301, b"", {"Location": "https://other.example"})
                if bad_kind == "empty_body":
                    return _mock_response(200, b"")
                return _mock_response(200, b"# Heading\nno markdown links here " * 20)

            session.get.side_effect = side_effect
            with pytest.raises(RuntimeError, match="Discovery source failed"):
                discover_from_llms_txt(
                    session, urls=["https://good.example/llms.txt", "https://bad.example/llms.txt"]
                )
            with pytest.raises(RuntimeError, match="Discovery source failed"):
                discover_sitemap_entries(
                    session, urls=["https://good.example/sitemap.xml", "https://bad.example/sitemap.xml"]
                )

        # 5. discover_pages propagates failure from EITHER source (never degrades silently).
        import fetcher.discovery as discovery_mod

        for fail_side in ("llms", "sitemap"):
            if fail_side == "llms":
                monkeypatch.setattr(
                    discovery_mod,
                    "discover_from_llms_txt",
                    lambda _s: (_ for _ in ()).throw(RuntimeError("llms down")),
                )
                monkeypatch.setattr(
                    discovery_mod,
                    "discover_sitemap_entries",
                    lambda _s: [{"url": "https://code.claude.com/docs/en/hooks", "lastmod": None}],
                )
            else:
                monkeypatch.setattr(
                    discovery_mod,
                    "discover_from_llms_txt",
                    lambda _s: parse_llms_txt(good_llms.decode()),
                )
                monkeypatch.setattr(
                    discovery_mod,
                    "discover_sitemap_entries",
                    lambda _s: (_ for _ in ()).throw(RuntimeError("sitemap down")),
                )
            with pytest.raises(RuntimeError, match="down"):
                discover_pages(MagicMock())

    @pytest.mark.skipif(not shutil.which("bash") or not shutil.which("jq"), reason="requires bash and jq")
    def test_prop_python_shell_host_allowlist_and_changelog_url_parity(self, tmp_path):
        """BUG-PY-21 & BUG-PY-31 (00a967a1 v2.0.0, bbdac5d9 v2.0.2): Python
        ``ALLOWED_DOMAINS`` == shell ``ALLOWED_HOSTS``; changelog raw URL is
        byte-identical across ``cli.py``, ``content.py``, and ``fetch-docs.sh``;
        and generated ``raw.githubusercontent.com`` path-traversal / alternate-repo
        URLs are universally rejected by ``fetch-docs.sh`` before touching curl.
        """
        sh_text = FETCH_SH.read_text()
        m_hosts = re.search(r'^ALLOWED_HOSTS="([^"]+)"', sh_text, re.MULTILINE)
        assert m_hosts, "ALLOWED_HOSTS not found in fetch-docs.sh"
        assert tuple(m_hosts.group(1).split()) == ALLOWED_DOMAINS, (
            f"Host allowlist drift: shell={m_hosts.group(1).split()} vs python={ALLOWED_DOMAINS}"
        )

        # Changelog raw URL exact parity across cli.py, content.py, and fetch-docs.sh.
        content_py = (SCRIPTS_DIR / "fetcher" / "content.py").read_text()
        assert CHANGELOG_MD_URL in content_py, "content.py drifted from cli.CHANGELOG_MD_URL"
        assert f'!= "{CHANGELOG_MD_URL}"' in sh_text, (
            "fetch-docs.sh raw.githubusercontent.com pin drifted from CHANGELOG_MD_URL"
        )

        # Generate 50 adversarial raw.githubusercontent.com / non-https / disallowed-host URLs
        # and verify fetch-docs.sh rejects EVERY ONE before invoking curl.
        rng = random.Random(306)
        evil_urls = []
        base = "https://raw.githubusercontent.com/anthropics/claude-code/main"
        for i in range(50):
            kind = i % 5
            if kind == 0:
                # Dot-segment traversal off the anthropics prefix (00a967a1 regression class)
                depth = "../" * rng.randint(1, 4)
                evil_urls.append(f"{base}/{depth}attacker/repo/main/p{i}.md")
            elif kind == 1:
                evil_urls.append(f"{base}/CHANGELOG.md?evil={i}")
            elif kind == 2:
                evil_urls.append(f"https://raw.githubusercontent.com/attacker/r{i}/main/CHANGELOG.md")
            elif kind == 3:
                evil_urls.append(f"http://code.claude.com/docs/en/p{i}.md")
            else:
                evil_urls.append(f"https://evil-{i}.example/docs/en/p{i}.md")

        # Install a canary curl stub that fails loudly with code 99 if ever invoked.
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        curl_stub = bin_dir / "curl"
        curl_stub.write_text("#!/usr/bin/env bash\necho 'CANARY_CURL_CALLED' >&2\nexit 99\n")
        curl_stub.chmod(0o755)

        cache_dir = tmp_path / "cache"
        cache_dir.mkdir()
        manifest_path = tmp_path / "paths_manifest.json"
        pages = [
            {
                "id": f"e{i}",
                "filename": f"e{i}.md",
                "url": u,
                "md_url": u,
                "title": f"E{i}",
                "category": "claude_code",
                "sha256": "0" * 64,
                "lastmod": None,
                "fetch_status": "ok",
            }
            for i, u in enumerate(evil_urls)
        ]
        manifest_path.write_text(json.dumps({"schema_version": 2, "pages": pages}))

        env = {
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "CLAUDE_DOCS_MANIFEST": str(manifest_path),
            "CLAUDE_DOCS_CACHE_DIR": str(cache_dir),
        }

        def check_one(idx: int):
            r = subprocess.run(
                [str(FETCH_SH), "get", f"e{idx}.md"],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            return idx, r.returncode, r.stderr

        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(check_one, range(len(evil_urls))))

        for idx, rc, stderr in results:
            assert rc == 1, f"case {idx} ({evil_urls[idx]}): expected rc=1, got {rc} ({stderr})"
            assert "CANARY_CURL_CALLED" not in stderr, (
                f"case {idx} ({evil_urls[idx]}): curl was invoked despite allowlist guard!"
            )
            assert "refusing" in stderr, f"case {idx}: unexpected stderr {stderr!r}"


# =============================================================================
# 4. Content Validation, Raw-Bytes body_problem, Hashing & Retry Properties
# =============================================================================


class TestContentValidationFetchingAndBodyParityProperties:
    """Generalizes BUG-PY-03, BUG-PY-04, BUG-PY-16, BUG-PY-20, BUG-PY-24,
    BUG-PY-25, BUG-PY-26, BUG-PY-37.
    """

    def test_prop_body_problem_raw_bytes_rules_and_invariants(self):
        """BUG-PY-16, BUG-PY-20, BUG-PY-37 (78dbeed4, eca9ab11, 9de07e08):
        universal invariants for every rejection class and acceptance boundary
        in ``body_problem()`` and ``validate_markdown_content()``.
        """
        rng = random.Random(401)
        blanks = [b" ", b"\t", b"\r", b"\n", b"\f", b"\v"]

        # (a) Any body with <50 non-blank bytes is rejected regardless of whitespace padding.
        for i in range(50):
            nb = rng.randint(0, 49)
            pad_l = b"".join(rng.choice(blanks) for _ in range(rng.randint(0, 60)))
            pad_r = b"".join(rng.choice(blanks) for _ in range(rng.randint(0, 60)))
            body = pad_l + _nonblank_words(nb, seed=i) + pad_r
            assert body_problem(body) == "the body is empty or nearly empty", (
                f"nb={nb}: expected empty rejection"
            )

        # (b) Any gzip-compressed >=50-nonblank body is rejected as compressed.
        for i in range(30):
            raw_doc = b"# Title\n\n" + _nonblank_words(rng.randint(120, 400), seed=100 + i)
            gz = gzip.compress(raw_doc, mtime=0)
            if len(gz.translate(None, b" \t\r\n\f\v")) >= 50:
                assert body_problem(gz) == "the body is compressed", f"gzip case {i} accepted"

        # (c) <html or <!doctype (any case) anywhere ending within first 512 bytes is rejected.
        for i in range(60):
            tok = rng.choice([b"<html", b"<HTML", b"<HtMl", b"<!doctype", b"<!DOCTYPE", b"<!DocType"])
            offset = rng.randint(0, 512 - len(tok))
            prefix = rng.choice([b"a", b" ", b"\xff", b"\xc3\xa9", b"\f", b"\v"])
            lead = (prefix * ((offset // len(prefix)) + 1))[:offset]
            body = lead + tok + b"> " + _nonblank_words(80, seed=200 + i)
            assert body_problem(body) == "the body is an HTML or XML document", (
                f"case {i}: offset={offset}, tok={tok!r} was not rejected"
            )

        # (d) Blanks + BOM + 0..4 closed comments before markup start, OR open comment at 512.
        starts = [b"<?xml version='1.0'?>", b"<head>", b"<HEAD>", b"<body>", b"<Body>", b"<!foo>"]
        for i in range(60):
            lead = b"".join(rng.choice(blanks + [b"\xef\xbb\xbf"]) for _ in range(rng.randint(1, 8)))
            comments = b"".join(
                b"<!-- c" + str(k).encode() + b" -->" + rng.choice(blanks)
                for k in range(rng.randint(0, 4))
            )
            if i % 3 == 0:
                # Comment still open past byte 512.
                body = lead + b"<!-- " + b"a" * rng.randint(515, 700) + b" -->\n# Real\n" + _nonblank_words(80, i)
            else:
                body = lead + comments + rng.choice(starts) + _nonblank_words(80, seed=300 + i)
            assert body_problem(body) == "the body is an HTML or XML document", (
                f"markup-start case {i} not rejected: {body[:80]!r}"
            )

        # (e) First H1 == "# page not found" (case/CR/trailing-blanks invariant) -> rejected;
        # second H1 or extra words -> accepted.
        for i in range(40):
            note = b"> note line\n\n" if rng.random() < 0.5 else b""
            heading = rng.choice(
                [b"# Page Not Found", b"# PAGE NOT FOUND", b"# page not found", b"# Page \rNot Found"]
            )
            trail = b"".join(rng.choice([b" ", b"\t", b"\r"]) for _ in range(rng.randint(0, 5)))
            body = note + heading + trail + b"\n\n" + _nonblank_words(70, seed=400 + i)
            assert body_problem(body) == "the body is the Page Not Found page", (
                f"pnf case {i}: {body[:80]!r}"
            )
            # As second H1 -> accepted.
            second = b"# Real Errors\n\n" + body
            assert body_problem(second) is None, f"second-h1 case {i} falsely rejected"

        # (f) <300 non-blank bytes with no heading + error phrase -> rejected;
        # >=300 non-blank OR with real heading -> accepted (even sparse <3 indicators).
        phrases = [
            b"Page Not Found",
            b"404 Not Found",
            b"not found",
            b"Temporarily Unavailable",
            b"UNDER MAINTENANCE",
        ]
        for i in range(50):
            phrase = rng.choice(phrases)
            bare_hash = b"#\n" if rng.random() < 0.5 else b""
            phrase_nb = len(phrase.translate(None, b" \t\r\n\f\v"))
            extra_nb = rng.randint(max(0, 50 - phrase_nb), 299 - phrase_nb - (1 if bare_hash else 0))
            short_err = bare_hash + phrase + b" " + _nonblank_words(extra_nb, seed=500 + i)
            short_nb = len(short_err.translate(None, b" \t\r\n\f\v"))
            assert body_problem(short_err) == "the body is an error message", (
                f"short-err case {i}: nb={short_nb}"
            )
            # Adding a real heading makes it a valid docs page (e.g. "404 errors").
            with_heading = b"# Status Codes\n\n" + short_err
            assert body_problem(with_heading) is None, f"with-heading case {i} falsely rejected"
            validate_markdown_content(with_heading, "sparse.md")  # must not raise even if sparse

            # Reaching >=300 non-blank bytes without a heading also passes.
            long_body = phrase + b" " + _nonblank_words(300 - phrase_nb + rng.randint(0, 30), seed=600 + i)
            assert body_problem(long_body) is None, f"long-body case {i} falsely rejected"

    @pytest.mark.skipif(not shutil.which("bash"), reason="requires bash")
    def test_prop_body_problem_strict_superset_of_legacy_html_check_and_shell_parity(
        self, tmp_path
    ):
        """BUG-PY-37 (9de07e08 v3.0.0): ``body_problem`` strictly subsumes the
        pre-3.0.0 HTML check across 500 generated bodies AND matches
        ``fetch-docs.sh __check_download`` byte-for-byte on verdict and reason
        across 72 adversarial generated bodies.
        """
        rng = random.Random(402)
        pieces = [
            b"<!-- c -->", b"<!-->", b"<!--", b"-->", b"<!-- " + b"a" * 520 + b" -->",
            b"\xef\xbb\xbf", b"\r\n", b"  ", b"\t", b"\n", b"\f", b"\v", b"\x00",
            b"<!DOCTYPE html>", b"<!doctype", b"<html>", b"<HTML>", b"<HEAD>",
            b"<body>", b"<?xml version='1.0'?>", b"<meta charset=utf-8>", b"Error\n",
            b"Not Found", b"# Page not found\n", b"#\n", b"# Docs\n\n", b"\xc3\xa9", b"\xff",
        ]
        tails = [
            b"# Valid Page\n\n" + _nonblank_words(80, seed=1),
            _nonblank_words(310, seed=2),
            b"temporarily unavailable " + _nonblank_words(60, seed=3),
            _nonblank_words(45, seed=4),
            b"",
        ]
        bodies = [
            b"".join(rng.choice(pieces) for _ in range(rng.randint(1, 6))) + rng.choice(tails)
            for _ in range(500)
        ]

        # Strict superset of pre-3.0.0 HTML check over all 500 bodies.
        legacy_hits = 0
        for idx, b in enumerate(bodies):
            if _old_html_check_rejects(b):
                legacy_hits += 1
                assert body_problem(b) is not None, (
                    f"case {idx}: body_problem accepted what legacy HTML check rejected: {b[:80]!r}"
                )
        assert legacy_hits > 50, "generator did not produce enough legacy-rejected bodies"

        # Exact CI <-> shell parity on 72 diverse bodies (including explicit boundary & gzip cases).
        parity_bodies = bodies[:60] + [
            gzip.compress(b"# Page\n\n" + _nonblank_words(200, seed=9), mtime=0),
            b"# " + _nonblank_words(48, seed=10),
            b"# " + _nonblank_words(49, seed=11),
            b"x" * 507 + b"<html>" + _nonblank_words(60, seed=12),
            b"x" * 508 + b"<html>" + _nonblank_words(60, seed=13),
            b" " * 512 + b"<html>" + _nonblank_words(60, seed=14),
            b"not found " + _nonblank_words(290, seed=15),
            b"not found " + _nonblank_words(291, seed=16),
            b"not found " + _nonblank_words(292, seed=17),
            b"#\r\nnot found " + _nonblank_words(60, seed=18),
            b"# Page Not Found\x00\n" + _nonblank_words(60, seed=19),
            b"# Page \rNot Found \t\n\n" + _nonblank_words(60, seed=20),
        ]
        paths = []
        for idx, body in enumerate(parity_bodies):
            p = tmp_path / f"b{idx}.md"
            p.write_bytes(body)
            paths.append(p)

        def run_shell(p: Path):
            r = subprocess.run(
                [str(FETCH_SH), "__check_download", str(p), "200", "text/markdown"],
                capture_output=True,
                timeout=15,
            )
            assert r.stderr == b"", f"unexpected stderr for {p.name}: {r.stderr!r}"
            assert (r.returncode, bool(r.stdout)) in ((0, False), (1, True))
            return r.stdout.decode().strip() or None

        with ThreadPoolExecutor(8) as pool:
            sh_verdicts = list(pool.map(run_shell, paths))

        for idx, (body, sh_v) in enumerate(zip(parity_bodies, sh_verdicts)):
            py_v = body_problem(body)
            assert py_v == sh_v, (
                f"parity mismatch on case {idx}: py={py_v!r} vs shell={sh_v!r}, body={body[:80]!r}"
            )

    def test_prop_raw_bytes_verbatim_hashing_for_pages_and_changelog(
        self, tmp_path, monkeypatch
    ):
        """BUG-PY-03, BUG-PY-04, BUG-PY-24, BUG-PY-25, BUG-PY-37 (9eb16d0,
        ce4a0e6, c0e27832, 0aee8a56, 9de07e08): ``fetch_markdown`` and
        ``fetch_changelog`` return exact raw response bytes verbatim (never
        prepending headers or re-encoding), reject all 3xx redirects with
        ``allow_redirects=False``, reject bad bodies on changelog too, and
        ``save_markdown_file``/``content_has_changed`` hash exact raw bytes.
        """
        monkeypatch.setattr("fetcher.content.time.sleep", lambda *_: None)
        rng = random.Random(403)

        for case_idx in range(60):
            ending = rng.choice([b"\n", b"\r\n"])
            non_ascii = rng.choice([b"caf\xc3\xa9", b"\xe6\x97\xa5\xe6\x9c\xac\xe8\xaa\x9e", b"ascii"])
            # Include occasional raw non-UTF-8 byte to prove no UTF-8 roundtrip mangling.
            raw_extra = b" \x80" if case_idx % 5 == 0 else b""
            raw = (
                b"# Release " + str(case_idx).encode() + ending * 2
                + non_ascii + raw_extra + b" " + _nonblank_words(120, seed=case_idx) + ending
            )
            expected_sha = hashlib.sha256(raw).hexdigest()

            session = MagicMock()
            session.get.return_value = _mock_response(200, raw)
            fetched = fetch_markdown("https://code.claude.com/docs/en/x.md", session, "x.md")
            assert fetched == raw, f"case {case_idx}: fetch_markdown altered raw bytes"
            assert session.get.call_args.kwargs.get("allow_redirects") is False

            cl_name, cl_bytes = fetch_changelog(session)
            assert cl_name == "changelog.md"
            assert cl_bytes == raw, f"case {case_idx}: fetch_changelog altered/prepended bytes"
            assert session.get.call_args.kwargs.get("allow_redirects") is False

            saved_sha = save_markdown_file(tmp_path, f"f{case_idx}.md", raw)
            assert saved_sha == expected_sha
            assert (tmp_path / f"f{case_idx}.md").read_bytes() == raw
            assert content_has_changed(raw, expected_sha) is False
            assert content_has_changed(raw + b"!", expected_sha) is True

        # Redirect rejection across 3xx codes for both fetch_markdown and fetch_changelog.
        for code in (300, 301, 302, 303, 307, 308, 399):
            session = MagicMock()
            session.get.return_value = _mock_response(code, b"", {"Location": "https://x.example/y"})
            with pytest.raises(Exception, match=f"redirect {code}"):
                fetch_markdown("https://code.claude.com/docs/en/x.md", session, "x.md")
            with pytest.raises(Exception, match=f"redirect {code}"):
                fetch_changelog(session)

        # Changelog rejects bad bodies even when >= 100 bytes (BUG-PY-37).
        bad_changelogs = [
            b"<!DOCTYPE html><html><body>" + b"Rate limited. " * 20 + b"</body></html>",
            gzip.compress(b"# Changelog\n\n" + _nonblank_words(200, seed=77), mtime=0),
            b'<?xml version="1.0"?><Error>' + b"denied " * 25 + b"</Error>",
            b"# Page Not Found\n\n" + _nonblank_words(120, seed=78),
            b"# Short\n\n" + _nonblank_words(60, seed=79),  # >=50 but <100 changelog floor
        ]
        for idx, bad in enumerate(bad_changelogs):
            session = MagicMock()
            session.get.return_value = _mock_response(200, bad)
            with pytest.raises(ValueError):
                fetch_changelog(session)

    def test_prop_retry_after_parsing_always_bounded_and_crash_free(self):
        """BUG-PY-26 (0aee8a56 v2.0.1): ``_retry_after_seconds`` never raises
        on any header value and always returns an ``int`` clamped to
        ``[0, MAX_RETRY_AFTER]`` (defaulting to ``DEFAULT_RETRY_AFTER``).
        """
        rng = random.Random(404)
        samples = [
            {},
            {"Retry-After": ""},
            {"Retry-After": "   "},
            {"Retry-After": None},
            {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"},
            {"Retry-After": "nan"},
            {"Retry-After": "inf"},
            {"Retry-After": "12.5"},
            {"Retry-After": "garbage"},
            {"Retry-After": "0"},
            {"Retry-After": "-0"},
            {"Retry-After": str(MAX_RETRY_AFTER)},
            {"Retry-After": str(MAX_RETRY_AFTER + 1)},
        ]
        for _ in range(140):
            kind = rng.choice(["neg", "in_range", "huge", "junk", "date"])
            if kind == "neg":
                samples.append({"Retry-After": str(-rng.randint(1, 10**6))})
            elif kind == "in_range":
                samples.append({"Retry-After": str(rng.randint(0, MAX_RETRY_AFTER))})
            elif kind == "huge":
                samples.append({"Retry-After": str(rng.randint(MAX_RETRY_AFTER + 1, 10**12))})
            elif kind == "date":
                samples.append({"Retry-After": f"Fri, {rng.randint(1,28):02d} Jan 2027 00:00:00 GMT"})
            else:
                junk = "".join(rng.choice("abcXYZ!@# \t") for _ in range(rng.randint(1, 12)))
                samples.append({"Retry-After": junk})

        for idx, headers in enumerate(samples):
            resp = MagicMock()
            resp.headers = headers
            val = _retry_after_seconds(resp)
            assert isinstance(val, int), f"case {idx}: non-int {val!r} for {headers!r}"
            assert 0 <= val <= MAX_RETRY_AFTER, (
                f"case {idx}: out of bounds {val} for {headers!r}"
            )
            raw = headers.get("Retry-After", DEFAULT_RETRY_AFTER)
            try:
                expected = max(0, min(int(raw), MAX_RETRY_AFTER))
            except (TypeError, ValueError):
                expected = DEFAULT_RETRY_AFTER
            assert val == expected, f"case {idx}: got {val}, expected {expected} for {headers!r}"

    def test_prop_carry_forward_never_overwrites_on_bad_body_or_error(
        self, tmp_path, monkeypatch
    ):
        """BUG-PY-20 & BUG-PY-37 (eca9ab11, 9de07e08): failed fetches and bad
        bodies never write to scratch; with previous ``sha256`` they carry
        forward as ``stale`` preserving previous hash/title; without previous
        ``sha256`` they become ``failed`` with ``sha256=None``.
        """
        monkeypatch.setattr("fetcher.content.time.sleep", lambda *_: None)
        rng = random.Random(405)
        bad_bodies = [
            b"",
            b"<html><body>502 Bad Gateway " + b"x" * 100 + b"</body></html>",
            gzip.compress(b"# Page\n\n" + _nonblank_words(200, seed=1), mtime=0),
            b"# Page Not Found\n\n" + _nonblank_words(80, seed=2),
            b"Service temporarily unavailable. " + _nonblank_words(40, seed=3),
        ]

        for case_idx in range(60):
            scratch = tmp_path / f"s{case_idx}"
            scratch.mkdir()
            url = f"https://code.claude.com/docs/en/p{case_idx}"
            fn = f"claude-code__p{case_idx}.md"
            raw_rec = {
                "url": url,
                "md_url": url + ".md",
                "title": None if rng.random() < 0.5 else f"New Title {case_idx}",
                "lastmod": f"2026-09-{(case_idx % 20) + 10:02d}T12:00:00Z",
            }
            failure_mode = rng.choice(["http500", "redirect302", "bad_body", "conn_err"])
            session = MagicMock()
            if failure_mode == "http500":
                session.get.return_value = _mock_response(500, b"err")
            elif failure_mode == "redirect302":
                session.get.return_value = _mock_response(302, b"", {"Location": "https://x.example"})
            elif failure_mode == "bad_body":
                session.get.return_value = _mock_response(200, rng.choice(bad_bodies))
            else:
                session.get.side_effect = requests.ConnectionError("down")

            has_prev_sha = rng.random() < 0.6
            prev_lastmod = f"2026-08-{(case_idx % 28) + 1:02d}T00:00:00Z" if case_idx % 3 else None
            if has_prev_sha:
                old_sha = hashlib.sha256(f"old-{case_idx}".encode()).hexdigest()
                old_by_url = {
                    url: {"sha256": old_sha, "title": f"Old Title {case_idx}", "lastmod": prev_lastmod}
                }
            else:
                old_sha = None
                old_by_url = {} if rng.random() < 0.5 else {url: {"sha256": None, "title": "Old"}}

            entry = build_page_entry(raw_rec, fn, session, scratch, old_by_url)
            assert not (scratch / fn).exists(), (
                f"case {case_idx}: failed/bad fetch wrote scratch file!"
            )
            if has_prev_sha:
                assert entry["fetch_status"] == "stale"
                assert entry["sha256"] == old_sha
                assert entry["title"] == (raw_rec["title"] or f"Old Title {case_idx}")
                # INV-PY-35: lastmod must stay paired with carried-forward sha256, never overwritten.
                assert entry["lastmod"] == prev_lastmod, (
                    f"case {case_idx}: stale carry-forward overwrote lastmod {prev_lastmod!r} -> {entry['lastmod']!r}"
                )
            else:
                assert entry["fetch_status"] == "failed"
                assert entry["sha256"] is None

        # Same contract for build_changelog_entry on bad body.
        cl_scratch = tmp_path / "cl_s"
        cl_scratch.mkdir()
        session = MagicMock()
        session.get.return_value = _mock_response(200, bad_bodies[1])
        cl_entry = build_changelog_entry(session, cl_scratch, {CHANGELOG_URL: {"sha256": "OLDCL"}})
        assert (cl_entry["fetch_status"], cl_entry["sha256"]) == ("stale", "OLDCL")
        assert not (cl_scratch / "changelog.md").exists()

    def test_prop_fetch_response_meta_and_no_final_429_sleep(self, monkeypatch):
        """INV-PY-32 & 429 dead-sleep fix: ``fetch_markdown`` and ``fetch_changelog``
        require HTTP 200, reject disallowed ``Content-Type`` headers (matching
        ``fetch-docs.sh``), and never sleep after the final 429 attempt.
        """
        good_body = b"# Release Notes\n\n" + _nonblank_words(140, seed=406)

        # 1. Non-200 2xx statuses (201, 204, 206) rejected by both fetchers.
        for code in (201, 202, 204, 206):
            session = MagicMock()
            session.get.return_value = _mock_response(code, good_body, {"Content-Type": "text/markdown"})
            with pytest.raises(ValueError, match=f"HTTP {code}"):
                fetch_markdown("https://code.claude.com/docs/en/x.md", session, "x.md")
            with pytest.raises(ValueError, match=f"HTTP {code}"):
                fetch_changelog(session)

        # 2. Disallowed Content-Types rejected even on HTTP 200 with valid-looking body.
        bad_ctypes = [
            "text/html",
            "text/html; charset=utf-8",
            "application/xhtml+xml",
            "application/xml",
            "text/xml; charset=UTF-8",
            "application/json",
            "application/problem+json",
            "application/zip",
            "application/pdf",
            "image/png",
            "IMAGE/SVG+XML",
            "audio/mpeg",
            "video/mp4",
            "font/woff2",
        ]
        for ct in bad_ctypes:
            for hdr_name in ("Content-Type", "content-type"):
                session = MagicMock()
                session.get.return_value = _mock_response(200, good_body, {hdr_name: ct})
                with pytest.raises(ValueError, match="upstream sent"):
                    fetch_markdown("https://code.claude.com/docs/en/x.md", session, "x.md")
                with pytest.raises(ValueError, match="upstream sent"):
                    fetch_changelog(session)

        # Allowed or missing Content-Type on HTTP 200 succeeds.
        for headers in ({}, {"Content-Type": "text/markdown; charset=utf-8"}, {"Content-Type": "text/plain"}):
            session = MagicMock()
            session.get.return_value = _mock_response(200, good_body, headers)
            assert fetch_markdown("https://code.claude.com/docs/en/x.md", session, "x.md") == good_body
            assert fetch_changelog(session) == ("changelog.md", good_body)

        # 3. All-429 fetches sleep MAX_RETRIES - 1 times (never after final attempt).
        for retry_after in ("0", "15", "120", "9999", "Wed, 21 Oct 2026 07:28:00 GMT"):
            for name, fn in (
                ("fetch_markdown", lambda s: fetch_markdown("https://code.claude.com/docs/en/x.md", s, "x.md")),
                ("fetch_changelog", lambda s: fetch_changelog(s)),
            ):
                sleeps = []
                monkeypatch.setattr("fetcher.content.time.sleep", sleeps.append)
                session = MagicMock()
                session.get.return_value = _mock_response(429, b"", {"Retry-After": retry_after})
                with pytest.raises(Exception, match="rate limited"):
                    fn(session)
                assert len(sleeps) == MAX_RETRIES - 1, (
                    f"{name} Retry-After={retry_after!r}: expected {MAX_RETRIES - 1} sleeps, got {sleeps}"
                )

    def test_prop_atomic_writes_replace_inode_and_preserve_on_error(self, tmp_path, monkeypatch):
        """INV-PY-36: ``save_manifest``, ``save_index``, and ``save_markdown_file``
        write via atomic sibling temp + ``os.replace()`` (new inode, no leftover
        ``.tmp`` files, original preserved intact on replace error).
        """
        m_path = tmp_path / "paths_manifest.json"
        i_path = tmp_path / "search_index.json"
        md_name = "claude-code__hooks.md"
        md_path = tmp_path / md_name

        m_v1 = {"schema_version": 2, "generated_at": "2026-08-01T00:00:00Z", "sources": [], "pages": []}
        m_v2 = {"schema_version": 2, "generated_at": "2026-08-02T00:00:00Z", "sources": ["s"], "pages": []}
        i_v1 = {"schema_version": 2, "generated_at": "2026-08-01T00:00:00Z", "pages": []}
        i_v2 = {"schema_version": 2, "generated_at": "2026-08-02T00:00:00Z", "pages": [{"id": "a"}]}

        save_manifest(m_path, m_v1)
        save_index_path = i_path
        bsi.save_index(i_v1, save_index_path)
        save_markdown_file(tmp_path, md_name, b"# Old\n")

        # Keep open file descriptors so the OS cannot immediately reuse the old inode.
        with open(m_path, "rb") as f_m, open(i_path, "rb") as f_i, open(md_path, "rb") as f_md:
            ino_m1, ino_i1, ino_md1 = os.fstat(f_m.fileno()).st_ino, os.fstat(f_i.fileno()).st_ino, os.fstat(f_md.fileno()).st_ino
            save_manifest(m_path, m_v2)
            bsi.save_index(i_v2, i_path)
            save_markdown_file(tmp_path, md_name, b"# New\n")
            assert m_path.stat().st_ino != ino_m1, "save_manifest did in-place O_TRUNC instead of atomic replace"
            assert i_path.stat().st_ino != ino_i1, "save_index did in-place O_TRUNC instead of atomic replace"
            assert md_path.stat().st_ino != ino_md1, "save_markdown_file did in-place O_TRUNC instead of atomic replace"

        # No .tmp leftovers in directory.
        assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]

        # On os.replace failure, original file bytes remain intact and temp file is cleaned up.
        orig_m, orig_i, orig_md = m_path.read_bytes(), i_path.read_bytes(), md_path.read_bytes()
        monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("ENOSPC")))
        with pytest.raises(OSError):
            save_manifest(m_path, m_v1)
        with pytest.raises(OSError):
            bsi.save_index(i_v1, i_path)
        with pytest.raises(OSError):
            save_markdown_file(tmp_path, md_name, b"# Broken\n")
        assert m_path.read_bytes() == orig_m
        assert i_path.read_bytes() == orig_i
        assert md_path.read_bytes() == orig_md
        assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


# =============================================================================
# 5. Safeguards & Python <-> Workflow jq Mirror Properties
# =============================================================================


def _spec_transition_allowed(
    old_manifest: dict, new_pages: list[dict], confirm_removals: bool
) -> bool:
    """Closed-form specification of ``validate_manifest_transition``."""
    old_pages = [p for p in old_manifest.get("pages", []) if has_url(p)]
    old_urls = {p["url"] for p in old_pages}
    new_urls = {p["url"] for p in new_pages if has_url(p)}

    if old_urls:
        live_urls = {
            p["url"] for p in old_pages if p.get("fetch_status") not in ("stale", "failed")
        }
        removed_live = live_urls - new_urls
        old_live = len(live_urls)
        if old_live > 0 and (len(removed_live) * 100 > old_live * MAX_DELETION_PERCENT):
            if not confirm_removals:
                return False

    ok_docs = count_ok_doc_pages(new_pages)
    if ok_docs < MIN_EXPECTED_FILES:
        return False

    doc_count = count_doc_pages(new_pages)
    not_ok = doc_count - ok_docs
    if doc_count > 0 and (not_ok * 100 > doc_count * MAX_STALE_PERCENT):
        return False

    return True


def _generate_transition(rng: random.Random, case_idx: int, mode: str):
    """Stratified generator producing transitions across all guard regimes."""
    base_live = rng.randint(250, 340)
    old_pages = [
        {"id": f"p{i}", "url": f"https://code.claude.com/docs/en/p{i}", "fetch_status": "ok"}
        for i in range(base_live)
    ]
    # Optionally drop fetch_status on some old entries (must still count as live).
    for i in rng.sample(range(base_live), rng.randint(0, 10)):
        del old_pages[i]["fetch_status"]
    # Add already-dead entries (stale/failed, including multi-row dead URLs).
    n_dead = rng.randint(0, 90)
    for j in range(n_dead):
        st = rng.choice(["stale", "failed"])
        old_pages.append(
            {"id": f"d{j}", "url": f"https://code.claude.com/docs/en/d{j}", "fetch_status": st}
        )
        if rng.random() < 0.25:
            old_pages.append(
                {
                    "id": f"d{j}_dup",
                    "url": f"https://code.claude.com/docs/en/d{j}",
                    "fetch_status": "failed" if st == "stale" else "stale",
                }
            )
    # Add mixed duplicate rows for live URLs (one ok + one stale -> MUST stay live!).
    for i in rng.sample(range(base_live), rng.randint(0, 8)):
        old_pages.append(
            {
                "id": f"p{i}_dup_dead",
                "url": f"https://code.claude.com/docs/en/p{i}",
                "fetch_status": rng.choice(["stale", "failed"]),
            }
        )
    # Inject unusable URLs (must be ignored by both Python and jq).
    for bad_u in rng.sample([None, "", 42, ["x"]], rng.randint(0, 3)):
        old_pages.append({"id": f"bad_{case_idx}", "url": bad_u, "fetch_status": "ok"})

    confirm = False
    if mode == "clean_pass":
        drop = rng.randint(0, base_live * MAX_DELETION_PERCENT // 100)
        # Ensure we have enough kept urls and stay within stale ceiling.
        new_pages = [
            {"id": f"p{i}", "url": f"https://code.claude.com/docs/en/p{i}", "fetch_status": "ok", "sha256": "a"}
            for i in range(drop, base_live)
        ]
        while len(new_pages) < MIN_EXPECTED_FILES:
            k = len(new_pages) + 1000
            new_pages.append(
                {"id": f"n{k}", "url": f"https://code.claude.com/docs/en/n{k}", "fetch_status": "ok", "sha256": "a"}
            )
        max_stale = (len(new_pages) * MAX_STALE_PERCENT) // (100 - MAX_STALE_PERCENT)
        for s in range(rng.randint(0, min(max_stale, 50))):
            new_pages.append(
                {"id": f"s{s}", "url": f"https://code.claude.com/docs/en/s{s}", "fetch_status": "stale", "sha256": "b"}
            )
    elif mode == "exact_removal_boundary":
        old_live_exact = rng.choice([250, 260, 280, 300, 320])
        old_pages = [
            {"id": f"p{i}", "url": f"https://code.claude.com/docs/en/p{i}", "fetch_status": "ok"}
            for i in range(old_live_exact)
        ] + [
            {"id": f"d{j}", "url": f"https://code.claude.com/docs/en/d{j}", "fetch_status": "stale"}
            for j in range(40)
        ]
        exact_drop = old_live_exact // 10
        over = rng.choice([0, 1])  # 0 = exact 10% (pass), 1 = >10% (fail)
        drop = exact_drop + over
        new_pages = [
            {"id": f"p{i}", "url": f"https://code.claude.com/docs/en/p{i}", "fetch_status": "ok", "sha256": "a"}
            for i in range(drop, old_live_exact)
        ] + [
            {"id": f"add{k}", "url": f"https://code.claude.com/docs/en/add{k}", "fetch_status": "ok", "sha256": "a"}
            for k in range(30)
        ]
    elif mode == "exact_stale_boundary":
        ok_n = rng.choice([252, 270, 300, 315])
        exact_stale = ok_n // 3  # 25% of (ok_n + ok_n/3)
        over = rng.choice([0, 1])
        old_pages = []
        new_pages = [
            {"id": f"p{i}", "url": f"https://code.claude.com/docs/en/p{i}", "fetch_status": "ok", "sha256": "a"}
            for i in range(ok_n)
        ] + [
            {"id": f"s{i}", "url": f"https://code.claude.com/docs/en/s{i}", "fetch_status": "stale", "sha256": "b"}
            for i in range(exact_stale + over)
        ]
    elif mode == "changelog_floor_boundary":
        ok_n = rng.choice([249, 250])
        old_pages = []
        new_pages = [
            {"id": f"p{i}", "url": f"https://code.claude.com/docs/en/p{i}", "fetch_status": "ok", "sha256": "a"}
            for i in range(ok_n)
        ] + [
            {"id": "changelog", "url": CHANGELOG_URL, "fetch_status": "ok", "sha256": "c"}
        ]
    elif mode == "confirm_override":
        confirm = True
        drop = (base_live * MAX_DELETION_PERCENT // 100) + rng.randint(5, 35)
        new_pages = [
            {"id": f"p{i}", "url": f"https://code.claude.com/docs/en/p{i}", "fetch_status": "ok", "sha256": "a"}
            for i in range(drop, base_live)
        ]
        # Half the time keep >=250 ok (should pass); half stay <250 ok (override must NOT bypass floor).
        if case_idx % 2 == 0:
            while len(new_pages) < MIN_EXPECTED_FILES + 5:
                k = len(new_pages) + 2000
                new_pages.append(
                    {"id": f"n{k}", "url": f"https://code.claude.com/docs/en/n{k}", "fetch_status": "ok", "sha256": "a"}
                )
        else:
            new_pages = new_pages[: MIN_EXPECTED_FILES - rng.randint(1, 10)]
    else:  # "random_mixed"
        confirm = rng.random() < 0.25
        drop = rng.randint(0, int(base_live * 0.25))
        new_pages = []
        for i in range(drop, base_live):
            st = rng.choice(["ok", "ok", "ok", "ok", "stale", "failed"])
            new_pages.append(
                {
                    "id": f"p{i}",
                    "url": f"https://code.claude.com/docs/en/p{i}",
                    "fetch_status": st,
                    "sha256": "a" if st != "failed" else None,
                }
            )
        if rng.random() < 0.5:
            new_pages.append(
                {
                    "id": "changelog",
                    "url": CHANGELOG_URL,
                    "fetch_status": rng.choice(["ok", "stale"]),
                    "sha256": "c",
                }
            )

    return {"schema_version": 2, "pages": old_pages}, new_pages, confirm


class TestSafeguardsAndCiJqMirrorProperties:
    """Generalizes BUG-PY-11, BUG-PY-23, BUG-PY-29, BUG-PY-32, BUG-PY-33,
    BUG-PY-34, BUG-PY-35, BUG-CI-15, BUG-CI-19.
    """

    def test_prop_discovery_threshold_exact_boundary(self):
        """BUG-PY-11 (0b7d80dc v0.5.0): ``validate_discovery_threshold`` aborts
        iff ``len(pages) < MIN_DISCOVERY_THRESHOLD``, else returns the exact list.
        """
        rng = random.Random(501)
        counts = list(range(MIN_DISCOVERY_THRESHOLD - 15, MIN_DISCOVERY_THRESHOLD + 16))
        counts += [0, 1, 50, 500, 1500] + [rng.randint(0, 1000) for _ in range(40)]
        for n in counts:
            pages = [{"url": f"u{i}"} for i in range(n)]
            if n < MIN_DISCOVERY_THRESHOLD:
                with pytest.raises(SystemExit):
                    validate_discovery_threshold(pages)
            else:
                assert validate_discovery_threshold(pages) is pages

    def test_prop_manifest_transition_exact_mathematical_specification(self):
        """BUG-PY-11, BUG-PY-23, BUG-PY-32, BUG-PY-33, BUG-PY-34, BUG-PY-35
        (0b7d80dc, 0aee8a56, 3fad0222, 5038c667, e38795be, 124edfe7, a6ecd3a0):
        over 200 stratified generated transitions, ``validate_manifest_transition``
        agrees 100% with the exact closed-form specification (previously-live
        denominator, multi-row conservative liveness, stale ceiling, OK floor
        excluding changelog, and scoped ``confirm_removals`` override).
        """
        rng = random.Random(502)
        modes = [
            "clean_pass",
            "exact_removal_boundary",
            "exact_stale_boundary",
            "changelog_floor_boundary",
            "confirm_override",
            "random_mixed",
        ]
        passed_count = 0
        failed_count = 0
        for idx in range(200):
            mode = modes[idx % len(modes)]
            old_m, new_pages, confirm = _generate_transition(rng, idx, mode)
            expected_ok = _spec_transition_allowed(old_m, new_pages, confirm)
            try:
                validate_manifest_transition(old_m, new_pages, confirm_removals=confirm)
                actual_ok = True
            except SystemExit:
                actual_ok = False

            assert actual_ok == expected_ok, (
                f"case {idx} (mode={mode}, confirm={confirm}): actual={actual_ok} "
                f"!= expected={expected_ok}"
            )
            if actual_ok:
                passed_count += 1
            else:
                failed_count += 1

        assert passed_count > 40 and failed_count > 40, (
            f"generator unbalanced: passed={passed_count}, failed={failed_count}"
        )

    @pytest.mark.skipif(
        not shutil.which("bash") or not shutil.which("jq") or not shutil.which("git"),
        reason="requires bash, jq, and git",
    )
    def test_prop_python_vs_workflow_jq_safeguard_differential_parity(self, tmp_path):
        """BUG-CI-15 & BUG-CI-19 (5038c667, e38795be, 124edfe7, a6ecd3a0,
        9de07e08): execute the REAL Safeguard step extracted from
        ``.github/workflows/update-docs.yml`` under ``bash --noprofile --norc
        -eo pipefail`` across 36 stratified transitions + corrupt/legacy/missing
        HEAD scenarios; assert 100% parity with Python ``load_manifest`` +
        ``validate_manifest_transition``, exact override URL listing count, and
        zero leaked ``TMPDIR`` files.
        """
        step_body = _extract_workflow_step("update-docs.yml", "Safeguard")
        rng = random.Random(503)

        # Build 26 normal/boundary/override transitions + 10 HEAD-corruption/clean-start cases.
        modes = [
            "clean_pass",
            "exact_removal_boundary",
            "exact_stale_boundary",
            "changelog_floor_boundary",
            "confirm_override",
            "random_mixed",
        ]
        jobs = []
        for idx in range(26):
            mode = modes[idx % len(modes)]
            old_m, new_pages, confirm = _generate_transition(rng, idx, mode)
            jobs.append((f"trans_{idx}_{mode}", json.dumps(old_m), True, new_pages, confirm))

        good_new = [
            {"id": f"p{i}", "url": f"https://code.claude.com/docs/en/p{i}", "fetch_status": "ok", "sha256": "a"}
            for i in range(260)
        ]
        head_edge_cases = [
            ("missing_head", None, False),
            ("legacy_v1", json.dumps({"metadata": {}, "categories": {}}), True),
            ("legacy_odd_entry", json.dumps({"schema_version": 1, "pages": [None]}), True),
            ("empty_file", "", True),
            ("truncated_json", '{"schema_version": 2, "pages": [', True),
            ("array_top", "[]", True),
            ("null_top", "null", True),
            ("scalar_top", "42", True),
            ("concat_objects", "{} {}", True),
            ("v2_non_object_entry", json.dumps({"schema_version": 2, "pages": good_new + [None]}), True),
        ]
        for label, raw_head, commit_old in head_edge_cases:
            jobs.append((label, raw_head, commit_old, good_new, False))

        def run_case(job):
            label, old_raw, commit_old, new_pages, confirm = job
            case_dir = tmp_path / label
            repo = case_dir / "repo"
            priv_tmp = case_dir / "tmp dir"  # space tests quoting too
            repo.mkdir(parents=True)
            priv_tmp.mkdir(parents=True)

            # Python ground truth
            py_old_path = case_dir / "py_old.json"
            if commit_old:
                py_old_path.write_text(old_raw)
            try:
                loaded_old = load_manifest(py_old_path)
                validate_manifest_transition(loaded_old, new_pages, confirm_removals=confirm)
                py_ok = True
            except SystemExit:
                py_ok = False
                loaded_old = None

            # Expected removed live URLs when override triggers on a valid v2 HEAD
            expected_removed_live = None
            if py_ok and confirm and loaded_old and loaded_old.get("pages"):
                old_valid = [p for p in loaded_old["pages"] if has_url(p)]
                live = {p["url"] for p in old_valid if p.get("fetch_status") not in ("stale", "failed")}
                new_u = {p["url"] for p in new_pages if has_url(p)}
                rem = sorted(live - new_u)
                if live and len(rem) * 100 > len(live) * MAX_DELETION_PERCENT:
                    expected_removed_live = rem

            # Workflow bash+jq execution
            env = {
                "PATH": os.environ["PATH"],
                "HOME": str(case_dir),
                "TMPDIR": str(priv_tmp),
                "DOCS_CONFIRM_REMOVALS": "1" if confirm else "0",
            }
            git = lambda *a: subprocess.run(
                ["git", *a], cwd=repo, env=env, check=True, capture_output=True
            )
            git("init", "-q")
            git("config", "user.email", "t@example.com")
            git("config", "user.name", "t")
            if commit_old:
                (repo / "paths_manifest.json").write_text(old_raw)
                git("add", "paths_manifest.json")
                git("commit", "-q", "-m", "old")
            else:
                (repo / ".keep").write_text("")
                git("add", ".keep")
                git("commit", "-q", "-m", "empty")
            (repo / "paths_manifest.json").write_text(
                json.dumps({"schema_version": 2, "pages": new_pages})
            )

            res = subprocess.run(
                ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step_body],
                cwd=repo,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            leaked = list(priv_tmp.iterdir())
            return label, py_ok, res.returncode == 0, expected_removed_live, res.stdout, res.stderr, leaked

        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(run_case, jobs))

        for label, py_ok, jq_ok, exp_rem, stdout, stderr, leaked in results:
            assert py_ok == jq_ok, (
                f"{label}: Python={py_ok} vs jq={jq_ok}\nstdout={stdout}\nstderr={stderr}"
            )
            assert leaked == [], f"{label}: safeguard step leaked temp files: {leaked}"
            if exp_rem is not None:
                listed = [
                    line[len("  removed: ") :]
                    for line in stdout.splitlines()
                    if line.startswith("  removed: ")
                ]
                assert listed == exp_rem, (
                    f"{label}: override listed {len(listed)} URLs != Python {len(exp_rem)}"
                )

    @pytest.mark.skipif(
        not shutil.which("bash") or not shutil.which("jq") or not shutil.which("git"),
        reason="requires bash, jq, and git",
    )
    def test_prop_workflow_safeguard_rejects_corrupt_new_manifest_and_git_errors(self, tmp_path):
        """INV-PY-19 (critical) & INV-PY-20 (medium): the ``update-docs.yml``
        Safeguard step MUST fail closed on ANY malformed/empty/concatenated/
        wrong-schema/non-object-entry NEW ``paths_manifest.json`` (including
        under ``DOCS_CONFIRM_REMOVALS=1`` and clean/legacy HEAD), AND MUST fail
        closed on unexpected git errors when inspecting HEAD.
        """
        step_body = _extract_workflow_step("update-docs.yml", "Safeguard")
        ok300 = [
            {"id": f"p{i}", "url": f"https://code.claude.com/docs/en/p{i}", "fetch_status": "ok", "sha256": "a"}
            for i in range(300)
        ]
        stale300 = [dict(p, fetch_status="stale") for p in ok300]
        head_v2 = json.dumps({"schema_version": 2, "pages": ok300})
        head_v1 = json.dumps({"metadata": {"version": 1}, "categories": {}})

        rng = random.Random(506)
        non_obj_entries = [None, 42, "str", [], True]
        cases = [
            ("concat_stale_empty", head_v2, True, json.dumps({"schema_version": 2, "pages": stale300}) + '\n{"pages":[]}', "0"),
            ("concat_empty_override", head_v2, True, '{"schema_version":2,"pages":[]} {"schema_version":2,"pages":[]}', "1"),
            ("empty_on_clean_head", None, False, "", "0"),
            ("empty_on_v1_head", head_v1, True, "", "0"),
            ("ws_only_new", None, False, "   \n\t  ", "0"),
            ("wrong_schema_v1", head_v2, True, json.dumps({"schema_version": 1, "pages": ok300}), "0"),
            ("wrong_schema_999", head_v2, True, json.dumps({"schema_version": 999, "pages": ok300}), "0"),
            ("pages_not_array", head_v2, True, json.dumps({"schema_version": 2, "pages": {}}), "0"),
            ("top_array", head_v2, True, "[]", "0"),
            ("top_null", head_v2, True, "null", "0"),
            ("truncated_new", head_v2, True, head_v2[:120], "0"),
        ]
        for idx, bad_elem in enumerate(non_obj_entries):
            pages_bad = list(ok300)
            pages_bad.insert(rng.randint(0, len(pages_bad)), bad_elem)
            cases.append((f"non_obj_entry_{idx}", head_v2, True, json.dumps({"schema_version": 2, "pages": pages_bad}), "0"))

        def run_bad_new(item):
            label, old_raw, commit_old, new_raw, confirm_val = item
            d = tmp_path / label
            repo = d / "repo"
            priv = d / "tmp"
            repo.mkdir(parents=True)
            priv.mkdir()
            env = {"PATH": os.environ["PATH"], "HOME": str(d), "TMPDIR": str(priv), "DOCS_CONFIRM_REMOVALS": confirm_val}
            git = lambda *a: subprocess.run(["git", *a], cwd=repo, env=env, check=True, capture_output=True)
            git("init", "-q"); git("config", "user.email", "t@e.com"); git("config", "user.name", "t")
            if commit_old:
                (repo / "paths_manifest.json").write_text(old_raw)
                git("add", "paths_manifest.json"); git("commit", "-q", "-m", "old")
            else:
                (repo / ".keep").write_text("")
                git("add", ".keep"); git("commit", "-q", "-m", "empty")
            (repo / "paths_manifest.json").write_text(new_raw)
            r = subprocess.run(
                ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step_body],
                cwd=repo, env=env, capture_output=True, text=True, timeout=30,
            )
            return label, r.returncode, r.stdout, r.stderr, list(priv.iterdir())

        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(run_bad_new, cases))

        for label, rc, stdout, stderr, leaked in results:
            assert rc != 0, f"INV-PY-19 bypass on {label}!\nstdout={stdout}\nstderr={stderr}"
            assert leaked == [], f"{label} leaked temp files: {leaked}"

        # INV-PY-20: non-git directory (git ls-tree fails) must abort instead of reading as missing.
        no_git = tmp_path / "no_git_dir"
        no_git.mkdir()
        (no_git / "paths_manifest.json").write_text(head_v2)
        r_git = subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step_body],
            cwd=no_git,
            env={"PATH": os.environ["PATH"], "HOME": str(tmp_path)},
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert r_git.returncode != 0, f"INV-PY-20: git failure treated as clean start!\n{r_git.stdout}"

    def test_prop_parse_fetch_limit_whitespace_and_invalid_handling(self):
        """BUG-PY-29 (0aee8a56, 239a1310 v2.0.1): unset, empty, or
        whitespace-only ``DOCS_FETCH_LIMIT`` returns ``0``; valid integers
        parse cleanly; non-integer garbage exits cleanly with ``SystemExit``.
        """
        rng = random.Random(504)
        ws_chars = [" ", "\t", "\n", "\r", "\f", "\v"]
        for _ in range(30):
            ws = "".join(rng.choice(ws_chars) for _ in range(rng.randint(0, 8)))
            assert parse_fetch_limit(ws) == 0, f"whitespace {ws!r} did not parse to 0"
        assert parse_fetch_limit(None) == 0

        for _ in range(30):
            n = rng.randint(0, 10000)
            pad_l = "".join(rng.choice(ws_chars[:2]) for _ in range(rng.randint(0, 3)))
            pad_r = "".join(rng.choice(ws_chars[:2]) for _ in range(rng.randint(0, 3)))
            assert parse_fetch_limit(f"{pad_l}{n}{pad_r}") == n

        for bad in ("eight", "1.5", "nan", "inf", "10px", "true", "0x10", "1_0_a", "--5"):
            with pytest.raises(SystemExit):
                parse_fetch_limit(bad)

        # INV-PY-26: negative integers must be rejected (never enter preview mode).
        for _ in range(30):
            neg = -rng.randint(1, 10000)
            with pytest.raises(SystemExit):
                parse_fetch_limit(f" {neg} ")

    def test_prop_cli_guard_runs_before_save_and_preview_isolates_manifest(
        self, tmp_path, monkeypatch
    ):
        """BUG-PY-23 (0aee8a56, 3fad0222 v2.0.1): ``cli.main()`` runs the
        transition safeguard BEFORE ``save_manifest()`` so an outage/mass-drop
        never overwrites the committed manifest, and ``DOCS_FETCH_LIMIT > 0``
        writes only to ``scratch/paths_manifest.preview.json`` without touching
        the repo manifest.
        """
        import fetcher.cli as cli_mod

        rng = random.Random(505)
        for case_idx in range(12):
            repo_root = tmp_path / f"repo_{case_idx}"
            scratch = tmp_path / f"scratch_{case_idx}"
            repo_root.mkdir()
            committed = repo_root / "paths_manifest.json"
            original_manifest = {
                "schema_version": 2,
                "generated_at": "2026-08-01T00:00:00Z",
                "sources": [],
                "pages": [
                    {
                        "id": f"claude-code/p{i}",
                        "filename": f"claude-code__p{i}.md",
                        "url": f"https://code.claude.com/docs/en/p{i}",
                        "md_url": f"https://code.claude.com/docs/en/p{i}.md",
                        "title": f"P{i}",
                        "category": "claude_code",
                        "sha256": f"{i:064x}",
                        "lastmod": None,
                        "fetch_status": "ok",
                    }
                    for i in range(260)
                ],
            }
            original_text = json.dumps(original_manifest, indent=2) + "\n"
            committed.write_text(original_text)

            discovered = [
                {
                    "url": f"https://code.claude.com/docs/en/p{i}",
                    "md_url": f"https://code.claude.com/docs/en/p{i}.md",
                    "title": f"P{i}",
                    "lastmod": None,
                }
                for i in range(260)
            ]

            monkeypatch.setattr(cli_mod, "RATE_LIMIT_DELAY", 0)
            monkeypatch.setattr(cli_mod, "manifest_path", lambda _root, c=committed: c)
            monkeypatch.setattr(cli_mod, "discover_pages", lambda _sess, d=discovered: list(d))
            monkeypatch.setenv("DOCS_SCRATCH_DIR", str(scratch))

            if case_idx % 2 == 0:
                # Outage run (all doc fetches fail, changelog succeeds): must abort BEFORE overwriting committed manifest!
                monkeypatch.setenv("DOCS_FETCH_LIMIT", "0")
                monkeypatch.setattr(
                    cli_mod,
                    "fetch_markdown",
                    lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("site outage")),
                )
                good_cl = b"# Changelog\n\n" + _nonblank_words(120, seed=case_idx)
                monkeypatch.setattr(cli_mod, "fetch_changelog", lambda _s, b=good_cl: ("changelog.md", b))
                with pytest.raises(SystemExit):
                    cli_mod.main()
                assert committed.read_text() == original_text, (
                    f"case {case_idx}: failed transition overwrote committed manifest!"
                )
            else:
                # Preview run (DOCS_FETCH_LIMIT=N): writes preview manifest in scratch, leaves committed untouched!
                lim = rng.randint(1, 4)
                monkeypatch.setenv("DOCS_FETCH_LIMIT", str(lim))
                good_md = b"# Page\n\n" + _nonblank_words(120, seed=case_idx)
                monkeypatch.setattr(cli_mod, "fetch_markdown", lambda *a, b=good_md, **kw: b)
                monkeypatch.setattr(cli_mod, "fetch_changelog", lambda _s, b=good_md: ("changelog.md", b))
                cli_mod.main()
                assert committed.read_text() == original_text, (
                    f"case {case_idx}: preview run mutated committed manifest!"
                )
                preview = scratch / "paths_manifest.preview.json"
                assert preview.is_file()
                loaded = json.loads(preview.read_text())
                assert len(loaded["pages"]) == lim + 1  # lim docs + changelog


# =============================================================================
# 6. Search Index: Prose-Free Contract, Stemming, Carry-Forward & Guards
# =============================================================================


class TestSearchIndexBuildCarryForwardAndGuardsProperties:
    """Generalizes BUG-PY-12, BUG-PY-14, BUG-PY-15, BUG-PY-17, BUG-PY-22,
    BUG-PY-28, BUG-PY-30.
    """

    def test_prop_prose_free_index_contract_and_code_stopword_exclusion(
        self, tmp_path, monkeypatch
    ):
        """BUG-PY-12, BUG-PY-14, BUG-PY-17 (8f65f12c, 78dbeed4, 4947cc9f):
        every indexed page holds ONLY the 8 prose-free keys, zero forbidden
        keys, heading records without ``anchor``, no leaked fenced/inline code
        tokens or fenced headings, <= ``MAX_TERMS`` positive-int terms, valid
        UTC ``generated_at``, and cwd-independent ``REPO_ROOT``.
        """
        # BUG-PY-12: REPO_ROOT stays anchored to the repository regardless of cwd.
        monkeypatch.chdir(tmp_path)
        assert bsi.REPO_ROOT == PROJECT_ROOT

        rng = random.Random(601)
        vocab = [f"tok{chr(97 + (i % 26))}{chr(97 + ((i // 26) % 26))}word" for i in range(120)]
        stop_list = sorted(bsi.STOP_WORDS)

        for case_idx in range(80):
            code_sentinel = f"zzfenced{case_idx}sentinel"
            inline_sentinel = f"zzinline{case_idx}sentinel"
            heading_inside_code = f"FakeHeading{case_idx}"
            real_heading = f"Real Heading {case_idx}"

            body_words = [rng.choice(vocab) for _ in range(rng.randint(30, 140))]
            body_stops = [rng.choice(stop_list) for _ in range(rng.randint(10, 30))]
            mixed = body_words + body_stops
            rng.shuffle(mixed)

            md = (
                f"# {real_heading}\n\n"
                + " ".join(mixed[: len(mixed) // 2])
                + f"\n\nInline `{inline_sentinel}` and [linklabel](https://example.com/secreturl).\n\n"
                + f"```python\n# {heading_inside_code}\n{code_sentinel} = 1\n```\n\n"
                + f"## Sub {case_idx}\n\n"
                + " ".join(mixed[len(mixed) // 2 :])
                + "\n"
            )
            entry = {
                "id": f"claude-code/p{case_idx}",
                "filename": f"claude-code__p{case_idx}.md",
                "url": f"https://code.claude.com/docs/en/p{case_idx}",
                "title": f"Page {case_idx}",
                "category": "claude_code",
            }
            rec = bsi.index_page(entry, md)

            assert set(rec.keys()) == ALLOWED_INDEX_KEYS
            assert not (set(rec.keys()) & FORBIDDEN_INDEX_KEYS)
            assert len(rec["terms"]) <= bsi.MAX_TERMS
            assert all(isinstance(v, int) and v > 0 for v in rec["terms"].values())
            assert code_sentinel not in rec["terms"]
            assert inline_sentinel not in rec["terms"]
            assert "secreturl" not in rec["terms"]

            heading_texts = [h["text"] for h in rec["headings"]]
            assert real_heading in heading_texts
            assert heading_inside_code not in heading_texts
            for h in rec["headings"]:
                assert set(h.keys()) == {"text", "level"}
                assert 1 <= h["level"] <= 6

        # UTC generated_at invariant under non-UTC timezone.
        old_tz = os.environ.get("TZ")
        try:
            os.environ["TZ"] = "America/New_York"
            if hasattr(time, "tzset"):
                time.tzset()
            before = datetime.now(timezone.utc)
            idx, carried = bsi.build_index({"pages": []}, tmp_path)
            after = datetime.now(timezone.utc)
            ts = idx["generated_at"]
            assert ts.endswith("Z")
            parsed = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            assert before <= parsed <= after, f"index generated_at {ts!r} leaked local time"
            assert carried == 0
        finally:
            if old_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old_tz
            if hasattr(time, "tzset"):
                time.tzset()

    @pytest.mark.skipif(not shutil.which("jq"), reason="requires jq")
    def test_prop_stem_contract_and_python_jq_parity(self):
        """BUG-PY-15 (78dbeed4 v2.0.0): over 250 randomized words (mixed case,
        short lengths, stacked suffixes), ``bsi.stem`` obeys the ordered suffix
        contract and matches ``content-search.sh``'s shipped jq ``def stem:``.
        """
        rng = random.Random(602)
        alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"
        suffixes = ["", "s", "es", "ed", "ing", "ings", "eds", "eses", "ss", "ING", "ED", "ES", "S"]
        words = [
            "es", "ed", "ing", "s", "use", "uses", "used", "using", "class", "classes",
            "hooks", "running", "watched", "box", "boxes", "a", "ab", "abc",
        ]
        for _ in range(250):
            base = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 8)))
            words.append(base + rng.choice(suffixes))

        # Reference contract check on Python stemmer.
        py_stems = []
        for w in words:
            got = bsi.stem(w)
            wl = w.lower()
            expected = wl
            for suf in ("ing", "ed", "es", "s"):
                if wl.endswith(suf) and len(wl) - len(suf) >= 3:
                    expected = wl[: -len(suf)]
                    break
            assert got == expected, f"stem({w!r}) = {got!r}, expected {expected!r}"
            py_stems.append(got)

        # Differential check against shipped jq def stem: in content-search.sh.
        src = CONTENT_SEARCH_SH.read_text()
        start = src.index("def stem:")
        program = src[start : src.index(";", start) + 1] + "\n.[] | stem"
        out = subprocess.run(
            ["jq", "-r", program],
            input=json.dumps(words),
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        jq_stems = out.stdout.splitlines()
        assert len(jq_stems) == len(py_stems)
        mismatches = [(w, p, j) for w, p, j in zip(words, py_stems, jq_stems) if p != j]
        assert not mismatches, f"Python/jq stemmer drift on {len(mismatches)} words: {mismatches[:5]}"

    def test_prop_index_carry_forward_and_share_guards(self, tmp_path):
        """BUG-PY-22 & BUG-PY-30 (0aee8a56 v2.0.1, bbdac5d9 v2.0.2): carry-forward
        preserves search data only when scratch is missing and old record is
        non-empty, keeps manifest metadata fresh, never overrides fresh content,
        and both ``check_content_share`` and ``check_carry_share`` obey their
        exact thresholds.
        """
        rng = random.Random(603)

        for case_idx in range(60):
            scratch = tmp_path / f"sc{case_idx}"
            scratch.mkdir()
            n_pages = rng.randint(4, 20)
            manifest_pages = []
            old_pages = {}
            expected_carried = 0
            expected_with_terms = 0

            for i in range(n_pages):
                fn = f"claude-code__p{i}.md"
                entry = {
                    "id": f"claude-code/p{i}",
                    "filename": fn,
                    "url": f"https://code.claude.com/docs/en/p{i}",
                    "title": f"Fresh Title {case_idx}_{i}",
                    "category": "claude_code",
                }
                manifest_pages.append(entry)

                state = rng.choice(["fresh", "carry_nonempty", "carry_empty_old", "missing_no_old"])
                if state == "fresh":
                    (scratch / fn).write_text(f"# Fresh {i}\n\nalpha beta gamma delta epsilon\n")
                    old_pages[fn] = {
                        "filename": fn,
                        "title": "Stale Title",
                        "headings": [{"text": "Old", "level": 1}],
                        "terms": {"staleold": 99},
                        "word_count": 999,
                    }
                    expected_with_terms += 1
                elif state == "carry_nonempty":
                    old_pages[fn] = {
                        "filename": fn,
                        "title": "Stale Title",
                        "headings": [{"text": f"Carried {i}", "level": 2}],
                        "terms": {f"carried{i}": 5},
                        "word_count": 42,
                    }
                    expected_carried += 1
                    expected_with_terms += 1
                elif state == "carry_empty_old":
                    old_pages[fn] = {
                        "filename": fn,
                        "title": "Empty Old",
                        "headings": [],
                        "terms": {},
                        "word_count": 0,
                    }

            index, carried = bsi.build_index({"pages": manifest_pages}, scratch, old_pages)
            assert carried == expected_carried, (
                f"case {case_idx}: carried={carried} != expected={expected_carried}"
            )
            assert len(index["pages"]) == n_pages
            for page in index["pages"]:
                assert page["title"].startswith(f"Fresh Title {case_idx}_"), (
                    f"case {case_idx}: stale metadata overwrote fresh manifest title"
                )
                assert set(page.keys()) == ALLOWED_INDEX_KEYS
                if (scratch / page["filename"]).exists():
                    assert "staleold" not in page["terms"], (
                        f"case {case_idx}: old record beat fresh scratch content"
                    )

            # Verify check_content_share exact threshold behavior.
            for min_share in (0.0, 0.5, 0.9, 1.0):
                share = expected_with_terms / n_pages
                if share < min_share:
                    with pytest.raises(SystemExit):
                        bsi.check_content_share(index, min_share)
                else:
                    bsi.check_content_share(index, min_share)

            # Verify check_carry_share exact threshold behavior.
            for max_share in (0.0, 0.25, 0.5, 1.0):
                c_share = carried / n_pages
                if c_share > max_share:
                    with pytest.raises(SystemExit):
                        bsi.check_carry_share(carried, n_pages, max_share)
                else:
                    bsi.check_carry_share(carried, n_pages, max_share)

        # Empty index boundary: content-share trips (>0), carry-share defers.
        with pytest.raises(SystemExit):
            bsi.check_content_share({"pages": []}, 0.9)
        bsi.check_carry_share(0, 0, 0.5)

    def test_prop_parse_env_number_rejects_nan_inf_negative_defaults_blank(
        self, monkeypatch
    ):
        """BUG-PY-28 (3fad0222, b7266355 v2.0.1): unset or blank env vars fall
        back to default (never silently disable guard); finite non-negative
        values parse cleanly; ``nan``, ``inf``, ``-inf``, overflow, negative,
        and non-numeric values ALWAYS exit with ``SystemExit(1)``.
        """
        rng = random.Random(604)
        var = "TEST_PROP_GUARD_THRESHOLD"

        # Unset or whitespace-only -> default.
        monkeypatch.delenv(var, raising=False)
        assert bsi._parse_env_number(var, 0.9, float) == 0.9
        assert bsi._parse_env_number(var, 250, int) == 250
        for ws in ("", " ", "\t", "\n", "  \t\r\n  "):
            monkeypatch.setenv(var, ws)
            assert bsi._parse_env_number(var, 0.5, float) == 0.5
            assert bsi._parse_env_number(var, 250, int) == 250

        # Valid finite non-negative ints & floats.
        for _ in range(40):
            iv = rng.randint(0, 10000)
            monkeypatch.setenv(var, str(iv))
            assert bsi._parse_env_number(var, 250, int) == iv
            fv = round(rng.uniform(0.0, 10.0), 4)
            monkeypatch.setenv(var, str(fv))
            assert bsi._parse_env_number(var, 0.5, float) == pytest.approx(fv)

        # Non-finite, negative, and garbage -> ALWAYS SystemExit.
        bad_float_vals = [
            "nan", "NaN", "NAN", "-nan", "+nan",
            "inf", "Inf", "INF", "+inf", "-inf", "Infinity", "-Infinity",
            "1e309", "-1e309", "-0.0001", "-1", "-999", "abc", "0.5%", "true",
        ]
        bad_float_vals += [str(-round(rng.uniform(0.001, 100.0), 3)) for _ in range(25)]
        for raw in bad_float_vals:
            monkeypatch.setenv(var, raw)
            with pytest.raises(SystemExit):
                bsi._parse_env_number(var, 0.5, float)

        bad_int_vals = ["-1", "-100", "nan", "inf", "1.5", "abc", "0x10", "1" + "0" * 400] + [
            str(-rng.randint(1, 1000)) for _ in range(20)
        ]
        for raw in bad_int_vals:
            monkeypatch.setenv(var, raw)
            with pytest.raises(SystemExit):
                bsi._parse_env_number(var, 250, int)

        # INV-PY-27: share bounds (max_value=1.0) reject mis-scaled percent values > 1.0.
        for valid_share in ("0", "0.0", "0.5", "0.9", "1", "1.0"):
            monkeypatch.setenv(var, valid_share)
            val = bsi._parse_env_number(var, 0.5, float, disable="1", max_value=1.0)
            assert 0.0 <= val <= 1.0
        for over_share in ("1.0001", "1.5", "2", "50", "90", "100"):
            monkeypatch.setenv(var, over_share)
            with pytest.raises(SystemExit):
                bsi._parse_env_number(var, 0.5, float, disable="1", max_value=1.0)

    def test_prop_commonmark_fences_and_atx_headings_no_prose_leak(self):
        """INV-PY-02: ATX headings require horizontal whitespace ``[ \\t]+`` (never
        capturing prose across ``\\n``), preserve trailing ``#`` without space
        (``# Using C#``), and ``_strip_code_blocks`` / ``extract_title`` strip
        3+ backtick, 3+ tilde, and nested 4-backtick fences while keeping inline
        triple-backtick spans intact.
        """
        from fetcher.content import extract_title

        rng = random.Random(605)
        for case_idx in range(60):
            secret_prose = f"SecretProseSentence{case_idx}MustNotLeak"
            tilde_token = f"zztilde{case_idx}secret"
            nested_token = f"zznested{case_idx}secret"
            real_h1 = f"Guide {case_idx} for C#"
            real_h2 = f"Section {case_idx} Title"
            md = (
                f"#\n{secret_prose}\n\n"
                f"## \t\n{secret_prose}Two\n\n"
                f"~~~python\n# TildeCodeHeading{case_idx}\n{tilde_token} = 1\n~~~\n\n"
                f"````markdown\n```python\n# NestedCodeHeading{case_idx}\n{nested_token} = 2\n```\n````\n\n"
                f"Inline ```code{case_idx}``` text.\n\n"
                f"# {real_h1}\n\n"
                f"## {real_h2} ###  \n\n"
                f"### ###\n"
            )
            headings = bsi.extract_headings(md)
            texts = [h["text"] for h in headings]
            assert texts == [real_h1, real_h2], (
                f"case {case_idx}: unexpected headings {texts!r}"
            )
            terms = bsi.extract_terms(md)
            assert tilde_token not in terms, f"case {case_idx}: tilde fence leaked into terms"
            assert nested_token not in terms, f"case {case_idx}: 4-backtick fence leaked into terms"
            assert extract_title(md) == real_h1, (
                f"case {case_idx}: extract_title={extract_title(md)!r} != {real_h1!r}"
            )

        # Bare "#\nprose" with no real H1 must yield "Untitled" (never prose).
        assert extract_title("#\nThis body sentence is not a heading.\n") == "Untitled"
        assert extract_title("```bash\n# Install\necho hi\n```\n") == "Untitled"

    def test_prop_index_build_status_gating_and_scratch_containment(self, tmp_path, monkeypatch):
        """INV-PY-28: ``build_index`` ignores leftover scratch files for non-``ok``
        pages (so reused scratch dirs cannot bypass ``check_carry_share``),
        blocks path-traversal / symlink escapes outside ``scratch_dir``, and
        ``bsi.main()`` counts only fresh ``ok`` non-changelog manifest files.
        """
        rng = random.Random(606)
        secret_file = tmp_path / "secret.md"
        secret_file.write_text("# TopSecretHeading\n\nconfidentialsecretword alpha beta\n")

        for case_idx in range(30):
            scratch = tmp_path / f"reused_{case_idx}"
            scratch.mkdir()
            n_ok = rng.randint(2, 8)
            n_stale = rng.randint(2, 8)
            pages = []
            old_pages = {}
            for i in range(n_ok):
                fn = f"claude-code__ok{i}.md"
                (scratch / fn).write_text(f"# Fresh Ok {i}\n\nfreshword{i} docs content\n")
                pages.append({"id": f"claude-code/ok{i}", "filename": fn, "url": f"u{i}", "title": f"Ok{i}", "fetch_status": "ok"})
            for j in range(n_stale):
                fn = f"claude-code__st{j}.md"
                # Leftover file from a previous run exists on disk, but manifest says stale/failed!
                (scratch / fn).write_text(f"# Leftover {j}\n\nleftoverword{j} should not be read\n")
                st = "stale" if j % 2 == 0 else "failed"
                pages.append({"id": f"claude-code/st{j}", "filename": fn, "url": f"s{j}", "title": f"St{j}", "fetch_status": st})
                old_pages[fn] = {"filename": fn, "headings": [{"text": f"Old{j}", "level": 1}], "terms": {f"oldterm{j}": 3}, "word_count": 20}

            # Add path-traversal and external-symlink entries.
            link_path = scratch / "escape_link.md"
            link_path.symlink_to(secret_file)
            pages.append({"id": "trav", "filename": "../secret.md", "url": "t1", "title": "Trav", "fetch_status": "ok"})
            pages.append({"id": "sym", "filename": "escape_link.md", "url": "t2", "title": "Sym", "fetch_status": "ok"})

            idx, carried = bsi.build_index({"pages": pages}, scratch, old_pages)
            assert carried == n_stale, (
                f"case {case_idx}: stale pages with leftover files must still count as carried "
                f"(got {carried}, expected {n_stale})"
            )
            by_fn = {p["filename"]: p for p in idx["pages"]}
            for j in range(n_stale):
                fn = f"claude-code__st{j}.md"
                assert f"leftoverword{j}" not in by_fn[fn]["terms"]
                assert f"oldterm{j}" in by_fn[fn]["terms"]
            for bad_fn in ("../secret.md", "escape_link.md"):
                assert by_fn[bad_fn]["terms"] == {}, f"case {case_idx}: {bad_fn} leaked external file!"
                assert by_fn[bad_fn]["headings"] == []

        # main() DOCS_INDEX_MIN_FILES excludes changelog.md and orphaned .md files.
        repo = tmp_path / "main_repo"
        sc = repo / ".doc_fetch"
        sc.mkdir(parents=True)
        m_pages = []
        for i in range(4):
            fn = f"claude-code__p{i}.md"
            (sc / fn).write_text("# Doc\n\nalpha beta gamma delta\n")
            m_pages.append({"id": f"claude-code/p{i}", "filename": fn, "url": f"u{i}", "title": f"P{i}", "fetch_status": "ok"})
        # Add changelog.md + 10 orphan .md files + 5 stale leftover files -> must NOT satisfy min_files=5.
        (sc / "changelog.md").write_text("# Changelog\n\nrelease notes\n")
        m_pages.append({"id": "changelog", "filename": "changelog.md", "url": CHANGELOG_URL, "title": "CL", "fetch_status": "ok"})
        for k in range(10):
            (sc / f"orphan_{k}.md").write_text("# Orphan\n\norphan content\n")
        (repo / "paths_manifest.json").write_text(json.dumps({"schema_version": 2, "pages": m_pages}))
        monkeypatch.setattr(bsi, "REPO_ROOT", repo)
        monkeypatch.setenv("DOCS_SCRATCH_DIR", str(sc))
        monkeypatch.setenv("DOCS_INDEX_MIN_FILES", "5")
        monkeypatch.setenv("DOCS_INDEX_MIN_CONTENT_SHARE", "0")
        monkeypatch.setenv("DOCS_INDEX_MAX_CARRY_SHARE", "1")
        with pytest.raises(SystemExit):
            bsi.main()


# =============================================================================
# 7. GitHub Actions Workflow Execution & Security Hygiene Properties
# =============================================================================


class TestWorkflowSafetyAndCiHardeningProperties:
    """Generalizes BUG-CI-01 through BUG-CI-19."""

    @pytest.mark.skipif(
        not shutil.which("bash") or not shutil.which("git"),
        reason="requires bash and git",
    )
    def test_prop_update_docs_change_detection_ignores_only_generated_at(self, tmp_path):
        """BUG-CI-13 (0866b4af, 298c4151 v2.0.1): execute the REAL
        ``Check for changes`` step from ``update-docs.yml`` over 24 randomized
        mutations. Changing ONLY ``generated_at`` MUST yield ``changed=false``;
        changing ANY real manifest or index content (or first run) MUST yield
        ``changed=true``.
        """
        step_body = _extract_workflow_step("update-docs.yml", "Check for changes")
        rng = random.Random(701)

        def make_pair(ts: str, sha: str, term_n: int, extra_page: bool = False):
            pages = [
                {
                    "id": "claude-code/hooks",
                    "filename": "claude-code__hooks.md",
                    "url": "https://code.claude.com/docs/en/hooks",
                    "sha256": sha,
                    "fetch_status": "ok",
                }
            ]
            if extra_page:
                pages.append(
                    {
                        "id": "claude-code/mcp",
                        "filename": "claude-code__mcp.md",
                        "url": "https://code.claude.com/docs/en/mcp",
                        "sha256": "b" * 64,
                        "fetch_status": "ok",
                    }
                )
            m = {"schema_version": 2, "generated_at": ts, "pages": pages}
            idx = {
                "schema_version": 2,
                "generated_at": ts,
                "pages": [
                    {
                        "filename": "claude-code__hooks.md",
                        "id": "claude-code/hooks",
                        "title": "Hooks",
                        "category": "claude_code",
                        "url": "https://code.claude.com/docs/en/hooks",
                        "headings": [],
                        "terms": {"hook": term_n},
                        "word_count": 100,
                    }
                ],
            }
            return json.dumps(m, indent=2) + "\n", json.dumps(idx, indent=2) + "\n"

        cases = []
        for i in range(24):
            kind = ("ts_only", "manifest_sha", "manifest_add", "index_term", "first_run")[i % 5]
            cases.append((i, kind, f"2026-09-{(i % 28) + 1:02d}T{i % 24:02d}:00:00Z"))

        def run_case(item):
            i, kind, new_ts = item
            case_dir = tmp_path / f"chg_{i}"
            repo = case_dir / "repo"
            repo.mkdir(parents=True)
            gh_out = case_dir / "gh_out.txt"
            gh_out.write_text("")
            env = {
                "PATH": os.environ["PATH"],
                "HOME": str(case_dir),
                "GITHUB_OUTPUT": str(gh_out),
            }
            git = lambda *a: subprocess.run(
                ["git", *a], cwd=repo, env=env, check=True, capture_output=True
            )
            git("init", "-q")
            git("config", "user.email", "t@example.com")
            git("config", "user.name", "t")

            old_m, old_idx = make_pair("2026-08-01T00:00:00Z", "a" * 64, 10, False)
            if kind == "first_run":
                (repo / ".keep").write_text("")
                git("add", ".keep")
                git("commit", "-q", "-m", "init")
                new_m, new_idx = old_m, old_idx
                expected = "true"
            else:
                (repo / "paths_manifest.json").write_text(old_m)
                (repo / "search_index.json").write_text(old_idx)
                git("add", "paths_manifest.json", "search_index.json")
                git("commit", "-q", "-m", "base")
                if kind == "ts_only":
                    new_m, new_idx = make_pair(new_ts, "a" * 64, 10, False)
                    expected = "false"
                elif kind == "manifest_sha":
                    new_m, new_idx = make_pair(new_ts, f"{i:064x}", 10, False)
                    expected = "true"
                elif kind == "manifest_add":
                    new_m, new_idx = make_pair(new_ts, "a" * 64, 10, True)
                    expected = "true"
                else:  # index_term
                    new_m, new_idx = make_pair(new_ts, "a" * 64, 11 + i, False)
                    expected = "true"

            (repo / "paths_manifest.json").write_text(new_m)
            (repo / "search_index.json").write_text(new_idx)
            r = subprocess.run(
                ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step_body],
                cwd=repo,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            return i, kind, expected, r.returncode, gh_out.read_text().strip(), r.stderr

        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(run_case, cases))

        for i, kind, expected, rc, out, stderr in results:
            assert rc == 0, f"case {i} ({kind}) failed rc={rc}: {stderr}"
            assert out == f"changed={expected}", (
                f"case {i} ({kind}): got {out!r}, expected 'changed={expected}'"
            )

    @pytest.mark.skipif(
        not shutil.which("bash") or not shutil.which("jq") or not shutil.which("shuf"),
        reason="requires bash, jq, and shuf",
    )
    def test_prop_validate_yml_sampler_ok_only_and_empty_fail_closed(self, tmp_path):
        """BUG-CI-09 & BUG-CI-16 (00a967a1, 3fad0222, 5038c667): ``validate.yml``
        uses ``shuf -n 30`` (never ``shuf | head`` which EPIPE-dies past 64 KiB),
        never uses ``-L`` (enforcing ``--max-redirs 0 --proto '=https'``),
        samples ONLY ``fetch_status == "ok"`` pages with non-null ``md_url``,
        and fails closed on an empty sample.
        """
        step_body = _extract_workflow_step("validate.yml", "Validate sampled manifest URLs")

        # Structural security/reliability guarantees on the live step (code lines only).
        code_lines = [ln.split("#", 1)[0] for ln in step_body.splitlines()]
        code_text = "\n".join(code_lines)
        assert "shuf -n 30" in code_text
        assert not re.search(r"shuf\b[^|\n]*\|\s*head", code_text), "shuf | head EPIPE bug returned!"
        assert "--max-redirs 0" in code_text
        assert "--proto '=https'" in code_text
        curl_lines = [ln for ln in code_lines if "curl " in ln]
        assert curl_lines and all(" -L" not in ln for ln in curl_lines), (
            f"validate.yml curl must not use -L: {curl_lines}"
        )

        # Extract the exact SAMPLE=$(...) assignment from validate.yml.
        m_sample = re.search(r"^(SAMPLE=\$\(.+\))$", step_body, re.MULTILINE)
        assert m_sample, "SAMPLE=$(...) line not found in validate.yml"
        sample_cmd = m_sample.group(1)

        # Exercise the extracted sampler + empty-sample guard over 25 manifests,
        # including >1500-page manifests (>100 KiB URL output > 64 KiB Linux pipe buffer!).
        harness = f"""set -euo pipefail
{sample_cmd}
TOTAL=0
while IFS= read -r url; do
  [ -z "$url" ] && continue
  TOTAL=$((TOTAL + 1))
  printf '%s\\n' "$url"
done <<< "$SAMPLE"
if [ "$TOTAL" -eq 0 ]; then
  exit 1
fi
"""
        rng = random.Random(702)
        manifests = [
            # Large manifest (>100 KiB of URLs) specifically exceeding 64 KiB pipe buffer.
            ("huge_epipe_guard", 1600, 100, 10),
            ("zero_ok_only_stale", 0, 80, 0),
            ("zero_ok_null_md", 0, 0, 50),
            ("empty_manifest", 0, 0, 0),
            ("small_ok_12", 12, 20, 5),
            ("exact_30_ok", 30, 15, 5),
        ]
        for i in range(19):
            manifests.append((f"rand_{i}", rng.randint(0, 120), rng.randint(0, 50), rng.randint(0, 10)))

        def run_sample(spec):
            label, n_ok, n_dead, n_null = spec
            d = tmp_path / label
            d.mkdir()
            ok_urls = {f"https://code.claude.com/docs/en/ok-page-{label}-{k:04d}.md" for k in range(n_ok)}
            pages = [
                {"id": f"ok{k}", "fetch_status": "ok", "md_url": u}
                for k, u in enumerate(sorted(ok_urls))
            ]
            pages += [
                {
                    "id": f"d{k}",
                    "fetch_status": "stale" if k % 2 == 0 else "failed",
                    "md_url": f"https://code.claude.com/docs/en/dead-{k}.md",
                }
                for k in range(n_dead)
            ]
            pages += [
                {"id": f"n{k}", "fetch_status": "ok", "md_url": None}
                for k in range(n_null)
            ]
            (d / "paths_manifest.json").write_text(json.dumps({"schema_version": 2, "pages": pages}))
            r = subprocess.run(
                ["bash", "--noprofile", "--norc", "-c", harness],
                cwd=d,
                capture_output=True,
                text=True,
                timeout=20,
            )
            return label, ok_urls, r.returncode, r.stdout.splitlines(), r.stderr

        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(run_sample, manifests))

        for label, ok_urls, rc, lines, stderr in results:
            if not ok_urls:
                assert rc != 0, f"{label}: empty sample did not fail closed!"
            else:
                assert rc == 0, f"{label}: sampler failed rc={rc}: {stderr}"
                assert len(lines) == min(30, len(ok_urls)), (
                    f"{label}: got {len(lines)} samples, expected {min(30, len(ok_urls))}"
                )
                assert set(lines) <= ok_urls, (
                    f"{label}: sampled non-ok or null URL: {set(lines) - ok_urls}"
                )

        # INV-PY-25: curl transport failure prints clean "000" (not "000000"), and
        # small manifests (TOTAL <= 5) fail closed at 100% failure instead of exiting 0.
        assert '|| echo "000"' not in code_text, "validate.yml double-prints 000000 on curl error!"
        bin_dir = tmp_path / "fail_curl_bin"
        bin_dir.mkdir()
        stub = bin_dir / "curl"
        # Mimic real curl -w '%{http_code}' on connection failure: prints "000" and exits 7.
        stub.write_text("#!/usr/bin/env bash\nprintf '000'\nexit 7\n")
        stub.chmod(0o755)
        small_dir = tmp_path / "small_manifest"
        small_dir.mkdir()
        (small_dir / "paths_manifest.json").write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "pages": [
                        {"id": f"p{k}", "fetch_status": "ok", "md_url": f"https://code.claude.com/docs/en/p{k}.md"}
                        for k in range(3)
                    ],
                }
            )
        )
        r_small = subprocess.run(
            ["bash", "--noprofile", "--norc", "-c", step_body],
            cwd=small_dir,
            env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert r_small.returncode != 0, f"small 3/3 failed manifest exited 0!\n{r_small.stdout}"
        assert "HTTP 000000" not in r_small.stdout, f"double-printed 000000 in: {r_small.stdout}"
        assert "HTTP 000 " in r_small.stdout, f"expected clean HTTP 000 warning in: {r_small.stdout}"

    def test_prop_all_workflows_security_and_hygiene_invariants(self):
        """BUG-CI-01..08, BUG-CI-10..12, BUG-CI-14, BUG-CI-15, BUG-CI-17..19:
        universal hygiene, security, pinning, and config-parity invariants
        across EVERY ``.github/workflows/*.yml`` file + ``pyproject.toml`` +
        ``scripts/requirements.txt``.
        """
        wf_files = sorted(WORKFLOWS_DIR.glob("*.yml"))
        assert len(wf_files) >= 5, f"unexpected workflow set: {wf_files}"
        assert not (WORKFLOWS_DIR / "coverage.yml").exists(), "duplicate coverage.yml re-appeared"

        parsed = {}
        for wf_path in wf_files:
            raw = wf_path.read_text()
            data = yaml.safe_load(raw)
            assert isinstance(data, dict) and "jobs" in data, f"invalid YAML: {wf_path.name}"
            parsed[wf_path.name] = (raw, data)

            # Universal checks across every workflow file.
            top_perms = data.get("permissions")
            for job_name, job in data["jobs"].items():
                assert top_perms or job.get("permissions"), (
                    f"{wf_path.name}:{job_name} lacks explicit permissions:"
                )
                for step in job.get("steps", []):
                    uses = step.get("uses", "")
                    assert "actions/upload-artifact@v3" not in uses, (
                        f"{wf_path.name}: deprecated upload-artifact@v3"
                    )
                    assert "actions/setup-python@v4" not in uses, (
                        f"{wf_path.name}: deprecated setup-python@v4"
                    )
                    if uses.startswith("anthropics/claude-code-action@"):
                        ref = uses.split("@", 1)[1]
                        assert re.fullmatch(r"[0-9a-f]{40}", ref), (
                            f"{wf_path.name}: claude-code-action not SHA-pinned: {uses}"
                        )
                    run_cmd = step.get("run", "")
                    if run_cmd:
                        # No bare `pip install` (must use `python3 -m pip`), no `pip install -e`.
                        for line in run_cmd.splitlines():
                            code = line.split("#", 1)[0]
                            assert not re.search(r"(^|[;&|]\s*)pip3?\s+install\b", code), (
                                f"{wf_path.name}: bare pip install in {line!r}"
                            )
                            assert "pip install -e" not in code, (
                                f"{wf_path.name}: editable pip install in {line!r}"
                            )
                            # No unquoted shell redirection like `requests>=2.33.0`.
                            assert not re.search(r"pip\s+install\s+[^'\"]*requests>=", code), (
                                f"{wf_path.name}: unquoted requests>= redirection in {line!r}"
                            )
                            # No `|| true` masking pytest failures.
                            assert not re.search(r"\bpytest\b.*\|\|\s*true", code), (
                                f"{wf_path.name}: pytest masked by || true in {line!r}"
                            )
                            # No unquoted `$GITHUB_OUTPUT` redirect (SC2086).
                            assert not re.search(r">>\s*\$GITHUB_OUTPUT\b", code), (
                                f"{wf_path.name}: unquoted $GITHUB_OUTPUT in {line!r}"
                            )
                        assert "/tmp/old_manifest" not in run_cmd, (
                            f"{wf_path.name}: shared racy /tmp/old_manifest path"
                        )

            # Python version floor >= 3.10 everywhere.
            for py_ver in re.findall(r"python-version:\s*['\"]?(\d+\.\d+)", raw):
                major, minor = (int(x) for x in py_ver.split("."))
                assert (major, minor) >= (3, 10), f"{wf_path.name}: EOL Python {py_ver}"

        # update-docs.yml invariants.
        ud_raw, ud_data = parsed["update-docs.yml"]
        assert "concurrency" in ud_data
        assert "git add paths_manifest.json search_index.json" in ud_raw
        assert "build_search_index.py" in ud_raw
        assert "git pull --rebase" in ud_raw
        # Every DOCS_CONFIRM_REMOVALS env expression must use boolean `inputs.confirm_removals`,
        # never string-typed `github.event.inputs.*`.
        ud_steps = ud_data["jobs"]["update-docs"]["steps"]
        confirm_exprs = [
            s["env"]["DOCS_CONFIRM_REMOVALS"]
            for s in ud_steps
            if "DOCS_CONFIRM_REMOVALS" in s.get("env", {})
        ]
        assert len(confirm_exprs) == 2
        for expr in confirm_exprs:
            assert "inputs.confirm_removals" in expr and "github.event.inputs" not in expr, (
                f"must use boolean inputs.confirm_removals, got {expr!r}"
            )
        # Constant parity with scripts/fetcher/config.py.
        assert int(re.search(r'"\$OK_DOCS"\s+-lt\s+(\d+)', ud_raw).group(1)) == MIN_EXPECTED_FILES
        assert int(re.search(r"\$\(\(DOCS\s*\*\s*(\d+)\)\)", ud_raw).group(1)) == MAX_STALE_PERCENT
        assert int(re.search(r"\$\(\(OLD_LIVE\s*\*\s*(\d+)\)\)", ud_raw).group(1)) == MAX_DELETION_PERCENT
        # Both HEAD-manifest readers must use mktemp + trap cleanup.
        readers = [
            s["run"]
            for s in ud_data["jobs"]["update-docs"]["steps"]
            if "git show HEAD:paths_manifest.json" in s.get("run", "")
        ]
        assert len(readers) == 2
        for script in readers:
            assert "mktemp" in script and "trap " in script

        # test.yml invariants.
        t_raw, t_data = parsed["test.yml"]
        assert "shellcheck --severity=warning" in t_raw
        assert "coverage report --fail-under=50" in t_raw
        t_on = t_data.get("on") or t_data.get(True)
        assert "schedule" in t_on, "test.yml must have daily schedule for GITHUB_TOKEN bot commits"
        jq_step = _extract_workflow_step("test.yml", "Safeguard step tests under pinned jq")
        assert "--fail" in jq_step or "-fsSL" in jq_step
        assert "--proto '=https'" in jq_step
        assert "--retry-all-errors" in jq_step
        assert "sha256sum -c" in jq_step
        assert jq_step.index("sha256sum -c") < jq_step.index("chmod +x"), (
            "chmod +x must come strictly AFTER sha256sum verification"
        )
        assert "rm -f" in jq_step, "failed jq download must be removed before retry/exit"
        macos_steps = t_data["jobs"]["shell-macos"]["steps"]
        macos_install = next(s["run"] for s in macos_steps if s.get("name") == "Install dependencies")
        assert "pytest-cov" in macos_install, "shell-macos must install pytest-cov for pyproject addopts"
        bash32_step = next(s["run"] for s in macos_steps if "bash 3.2" in s.get("name", ""))
        assert r"\b" not in bash32_step, "BSD grep does not reliably support GNU \\b"
        assert "grep -vE" in bash32_step, "bash-3.2 lint must exclude comment lines"

        # claude-code-review.yml & claude.yml invariants.
        cr_raw, cr_data = parsed["claude-code-review.yml"]
        cr_job = cr_data["jobs"]["claude-review"]
        assert cr_job.get("timeout-minutes", 0) > 0
        assert "changed_files <= 50" in cr_job["if"]
        assert "head.repo.full_name == github.repository" in cr_job["if"]
        assert cr_job["permissions"]["pull-requests"] == "write"
        assert cr_job["permissions"]["issues"] == "write"
        assert not any(s.get("continue-on-error") for s in cr_job["steps"])
        review_prompts = [
            s.get("with", {}).get("prompt", "") for s in cr_job["steps"] if s.get("with")
        ]
        assert review_prompts and all("CLAUDE.md" not in p for p in review_prompts), (
            "review prompt must not tell Claude to read CLAUDE.md without Read tool"
        )

        cl_raw, cl_data = parsed["claude.yml"]
        cl_job = cl_data["jobs"]["claude"]
        assert cl_job["permissions"]["pull-requests"] == "write"
        assert cl_job["permissions"]["issues"] == "write"
        assert "author_association" in cl_job["if"]
        assert cl_job["if"].count("author_association") == 4, (
            "all 4 trigger branches in claude.yml must gate on author_association"
        )

        # pyproject.toml <-> scripts/requirements.txt lockstep invariants.
        pyproj = (PROJECT_ROOT / "pyproject.toml").read_text()
        reqs = (SCRIPTS_DIR / "requirements.txt").read_text()
        assert "packages = []" in pyproj
        assert "relative_files = true" in pyproj
        assert 'requires-python = ">=3.10"' in pyproj
        m_pin = re.search(r"^requests==([0-9.]+)", reqs, re.MULTILINE)
        m_floor = re.search(r'"requests>=([0-9.]+)"', pyproj)
        assert m_pin and m_floor, "requests pin/floor missing"
        assert m_pin.group(1) == m_floor.group(1), (
            f"requests version drift: requirements.txt=={m_pin.group(1)} vs pyproject.toml>={m_floor.group(1)}"
        )


def test_prop_verifier_url_whitespace_filename_ascii_nul_and_tab_fences(tmp_path):
    """Lock down verifier catches #7, #8, #9:
    - is_allowed_url rejects ANY URL containing whitespace or control chars (\\n, \\r, \\t, space, \\x7f)
    - url_to_filename emits strictly ASCII filenames with no leading '-' or '.' (matching fetch-docs.sh)
    - _safe_scratch_path returns None (never raises) on NUL bytes
    - Python fence stripping treats tab-indented ``` as code, not a closing fence
    """
    from build_search_index import _safe_scratch_path, extract_headings
    from fetcher.config import is_allowed_url
    from fetcher.content import extract_title
    from fetcher.paths import url_to_filename

    # 1. URL whitespace/control and uppercase-scheme rejection
    for bad_url in (
        "https://code.claude.com\n/docs/en/hooks",
        "https://code.claude.com\t/docs/en/hooks",
        "https://code.claude.com\r/docs/en/hooks",
        " https://code.claude.com/docs/en/hooks",
        "https://code.claude.com/docs/en/a b",
        "https://code.claude.com/docs/en/a\nb",
        "https://code.claude.com/docs/en/a\x7fb",
        "https://code.claude.com/docs/en/a\x00b",
        "HTTPS://code.claude.com/docs/en/hooks",
        "Https://platform.claude.com/docs/en/api",
    ):
        assert not is_allowed_url(bad_url), f"should reject {bad_url!r}"

    # 1b. Atomic Python writes create world-readable 0644 files (not 0600)
    from build_search_index import save_index
    from fetcher.content import save_markdown_file
    from fetcher.manifest import save_manifest

    mf_out = tmp_path / "m.json"
    idx_out = tmp_path / "i.json"
    save_manifest(mf_out, {"schema_version": 2, "pages": []})
    save_index({"pages": []}, idx_out)
    save_markdown_file(tmp_path, "p.md", b"# Hello\n\n" + b"word " * 20)
    for written in (mf_out, idx_out, tmp_path / "p.md"):
        assert (written.stat().st_mode & 0o777) == 0o644, f"{written.name} mode={oct(written.stat().st_mode)}"

    # 2. ASCII-only filenames with no leading '-' or '.'
    for raw_url, expected in (
        ("https://platform.claude.com/-foo", "foo.md"),
        ("https://platform.claude.com/.foo", "foo.md"),
        ("https://platform.claude.com/...foo", "foo.md"),
        ("https://platform.claude.com/---..bar", "bar.md"),
        ("https://platform.claude.com/docs/en/café", "docs__en__caf.md"),
    ):
        fn = url_to_filename(raw_url)
        assert fn == expected
        assert fn.isascii() and fn[0] not in ".-" and ".." not in fn

    for empty_url in (
        "https://platform.claude.com/---",
        "https://platform.claude.com/...",
        "https://platform.claude.com/.-.md",
        "https://platform.claude.com/ééé",
    ):
        with pytest.raises(ValueError):
            url_to_filename(empty_url)

    # 3. _safe_scratch_path returns None on NUL bytes without raising
    for bad_fn in ("foo\x00bar.md", "\x00", "a.md\x00"):
        assert _safe_scratch_path(tmp_path, bad_fn) is None

    # 4. Tab-indented ``` inside a fenced block must NOT close the fence (CommonMark ^ {0,3})
    md = "```markdown\n\t```\n# Comment inside fence\n```\n\n# Real Title\n"
    assert extract_headings(md) == [{"text": "Real Title", "level": 1}]
    assert extract_title(md) == "Real Title"

