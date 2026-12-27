"""
Command-line interface for the v2 documentation fetcher.

Pipeline: discover (llms.txt ∪ sitemap) → fail-fast filename-collision check →
fetch each page's verbatim ``.md`` into an ephemeral scratch dir → hash →
carry forward pages that fail to fetch → safeguard the transition → write the
v2 manifest at the repo root.

The scratch dir (``.doc_fetch/`` by default, ``$DOCS_SCRATCH_DIR`` to override)
is gitignored and never committed — its only jobs are to hold content for
hashing and to feed the search-index builder. The tracked ``docs/`` tree is
never written, so a full run leaves ``git status docs/`` clean.

Set ``DOCS_FETCH_LIMIT=N`` for a fast local smoke run: it caps discovery to N
pages, skips the count-based safeguards, and writes a throwaway
``paths_manifest.preview.json`` inside the scratch dir instead of the real one.
"""

import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Tuple

import requests

from .config import (
    RATE_LIMIT_DELAY,
    SITEMAP_URLS,
    LLMS_TXT_URLS,
    DEFAULT_SCRATCH_DIR,
    logger,
)
from .discovery import discover_pages
from .paths import url_to_filename, page_id_from_filename, categorize_from_url
from .content import fetch_markdown, fetch_changelog, save_markdown_file, extract_title
from .manifest import (
    manifest_path,
    load_manifest,
    pages_by_url,
    build_manifest,
    save_manifest,
)
from .safeguards import validate_discovery_threshold, validate_manifest_transition

CHANGELOG_URL = "https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md"
CHANGELOG_MD_URL = "https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md"


def build_page_entry(
    raw: Dict, filename: str, session: requests.Session, scratch: Path, old_by_url: Dict
) -> Dict:
    """
    Build one v2 manifest entry: enrich the discovery record, fetch, hash.

    On fetch failure, carry forward the previous entry's hash/title with
    ``fetch_status: "stale"``; if there is no previous entry, mark ``"failed"``.
    Either way the page stays in the manifest (discovery result, not
    successful-fetches-only).
    """
    url = raw["url"]
    entry = {
        "id": page_id_from_filename(filename),
        "filename": filename,
        "url": url,
        "md_url": raw["md_url"],
        "title": raw.get("title"),
        "category": categorize_from_url(url),
        "sha256": None,
        "lastmod": raw.get("lastmod"),
        "fetch_status": "ok",
    }

    try:
        content = fetch_markdown(raw["md_url"], session, filename)
        entry["sha256"] = save_markdown_file(scratch, filename, content)
        if not entry["title"]:
            entry["title"] = extract_title(content)
        entry["fetch_status"] = "ok"
    except Exception as e:
        logger.warning(f"Fetch failed for {filename}: {e}")
        prev = old_by_url.get(url)
        if prev and prev.get("sha256"):
            entry["sha256"] = prev["sha256"]
            entry["title"] = entry["title"] or prev.get("title")
            # Preserve the lastmod paired with the carried-forward sha256 so
            # fetch-docs.sh's live sitemap freshness probe is never blinded.
            entry["lastmod"] = prev.get("lastmod")
            entry["fetch_status"] = "stale"
        else:
            entry["fetch_status"] = "failed"

    return entry


def build_changelog_entry(session: requests.Session, scratch: Path, old_by_url: Dict) -> Dict:
    """Build the changelog manifest entry (special-cased: GitHub raw md_url, no lastmod)."""
    entry = {
        "id": "changelog",
        "filename": "changelog.md",
        "url": CHANGELOG_URL,
        "md_url": CHANGELOG_MD_URL,
        "title": "Claude Code Changelog",
        "category": "release_notes",
        "sha256": None,
        "lastmod": None,
        "fetch_status": "ok",
    }
    try:
        _, content = fetch_changelog(session)
        entry["sha256"] = save_markdown_file(scratch, "changelog.md", content)
        entry["fetch_status"] = "ok"
    except Exception as e:
        logger.warning(f"Changelog fetch failed: {e}")
        prev = old_by_url.get(CHANGELOG_URL)
        if prev and prev.get("sha256"):
            entry["sha256"] = prev["sha256"]
            entry["fetch_status"] = "stale"
        else:
            entry["fetch_status"] = "failed"
    return entry


def map_pages_to_filenames(raw_pages: List[Dict]) -> List[Tuple[Dict, str]]:
    """
    Map every page to its filename; skip unmappable URLs, abort on collision.

    A single malformed discovery URL (e.g. an empty page slug from a bad upstream
    llms.txt line) is logged and skipped rather than crashing the whole 3-hourly
    run. A genuine *collision* (two URLs -> one filename) still raises, since
    silently dropping one would corrupt the manifest/cache.

    Returns:
        ``(raw, filename)`` pairs for the pages that map cleanly (parallel, aligned).

    Raises:
        ValueError: On the first filename collision.
    """
    seen: Dict[str, str] = {"changelog.md": CHANGELOG_URL}
    seen_ids: Dict[str, str] = {"changelog": CHANGELOG_URL}
    result: List[Tuple[Dict, str]] = []
    for raw in raw_pages:
        try:
            filename = url_to_filename(raw["url"])
        except ValueError as e:
            logger.warning(f"Skipping page with unmappable URL {raw['url']!r}: {e}")
            continue
        if filename in seen:
            raise ValueError(
                f"Filename collision: {filename!r} from {raw['url']} and {seen[filename]}"
            )
        page_id = page_id_from_filename(filename)
        if page_id in seen_ids:
            raise ValueError(
                f"Page ID collision: {page_id!r} from {raw['url']} and {seen_ids[page_id]}"
            )
        seen[filename] = raw["url"]
        seen_ids[page_id] = raw["url"]
        result.append((raw, filename))
    return result


def parse_fetch_limit(raw: str) -> int:
    """Parse ``DOCS_FETCH_LIMIT`` with a clear error instead of a raw traceback.

    Whitespace-only counts as unset, matching ``_parse_env_number`` in
    build_search_index.py. Negative values are rejected so they cannot silently
    enter preview mode and bypass safeguards.
    """
    raw = (raw or "").strip() or "0"
    try:
        value = int(raw)
        if value < 0:
            raise ValueError("negative")
        return value
    except ValueError:
        logger.error(
            f"Invalid DOCS_FETCH_LIMIT={raw!r}: must be a non-negative integer "
            f"(e.g. DOCS_FETCH_LIMIT=8 for a preview run, or unset for a full run)."
        )
        sys.exit(1)


def main():
    """Run the v2 fetch pipeline."""
    start_time = datetime.now()
    repo_root = Path(__file__).parent.parent.parent

    scratch = Path(os.environ.get("DOCS_SCRATCH_DIR", str(repo_root / DEFAULT_SCRATCH_DIR)))
    scratch.mkdir(parents=True, exist_ok=True)
    logger.info(f"Fetch scratch dir: {scratch}")

    limit = parse_fetch_limit(os.environ.get("DOCS_FETCH_LIMIT", "0"))

    manifest_file = manifest_path(repo_root)
    old_manifest = load_manifest(manifest_file)
    old_by_url = pages_by_url(old_manifest)

    stats = {"ok": 0, "stale": 0, "failed": 0}
    pages: List[Dict] = []

    with requests.Session() as session:
        raw_pages = discover_pages(session)

        if limit:
            raw_pages = raw_pages[:limit]
            logger.warning(
                f"DOCS_FETCH_LIMIT={limit}: preview mode — safeguards skipped, "
                f"writing throwaway manifest to scratch."
            )
        else:
            raw_pages = validate_discovery_threshold(raw_pages)

        page_pairs = map_pages_to_filenames(raw_pages)

        for i, (raw, filename) in enumerate(page_pairs, 1):
            logger.info(f"[{i}/{len(page_pairs)}] {filename}")
            entry = build_page_entry(raw, filename, session, scratch, old_by_url)
            stats[entry["fetch_status"]] = stats.get(entry["fetch_status"], 0) + 1
            pages.append(entry)
            if i < len(page_pairs):
                time.sleep(RATE_LIMIT_DELAY)

        changelog = build_changelog_entry(session, scratch, old_by_url)
        stats[changelog["fetch_status"]] = stats.get(changelog["fetch_status"], 0) + 1
        pages.append(changelog)

    sources = list(SITEMAP_URLS) + list(LLMS_TXT_URLS)
    manifest = build_manifest(pages, sources)

    if limit:
        out_path = scratch / "paths_manifest.preview.json"
    else:
        # Guard runs BEFORE the write: a failed run must never overwrite the
        # committed manifest. The fetch-success floor lives inside the
        # transition guard (changelog excluded) — single owner, no drift.
        validate_manifest_transition(
            old_manifest,
            pages,
            confirm_removals=os.environ.get("DOCS_CONFIRM_REMOVALS", "0") == "1",
        )
        out_path = manifest_file

    save_manifest(out_path, manifest)

    duration = datetime.now() - start_time
    logger.info("=" * 50)
    logger.info(f"Fetch completed in {duration}")
    logger.info(
        f"Pages: {len(pages)} | ok={stats['ok']} stale={stats['stale']} failed={stats['failed']}"
    )
    logger.info(f"Manifest: {out_path}")

    if stats["ok"] == 0:
        # Preview-mode backstop (full runs are guarded by
        # validate_manifest_transition's fetch-success floor before the write).
        logger.error("No pages were fetched successfully!")
        sys.exit(1)


if __name__ == "__main__":
    main()
