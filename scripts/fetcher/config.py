"""
Configuration constants for the documentation fetcher.

This module contains all configuration values, URLs, and thresholds
used throughout the fetcher package.
"""

import logging
from typing import Optional
from urllib.parse import urlparse

# =============================================================================
# LOGGING CONFIGURATION
# =============================================================================
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger(__name__)


# =============================================================================
# SITEMAP URLS - Documentation sources (verified live 2026-07-31)
# =============================================================================
# platform.claude.com and code.claude.com are the two canonical doc domains.
# docs.claude.com and docs.anthropic.com are LEGACY ALIASES that now 301-redirect
# here (by content type: CLI pages -> code.claude.com, everything else ->
# platform.claude.com). Discover from the canonical hosts, never the aliases — a
# stored 301 URL would drift both the host and the sha256. (They returned 500/401
# back in Dec 2025; they now redirect. Either way they are not discovery sources.)
SITEMAP_URLS = [
    "https://platform.claude.com/sitemap.xml",   # API, Agent SDK, Core docs, Prompt Library
    "https://code.claude.com/docs/sitemap.xml",  # Claude Code CLI documentation
]
# NOT discovery sources: docs.claude.com, docs.anthropic.com (301 redirect aliases)

# llms.txt sources — markdown lists of "title + .md URL + description" per page.
# Used together with the sitemaps (union discovery): llms.txt supplies titles,
# descriptions, and coverage the sitemap-only path (e.g. agent-sdk) fetch missed;
# the sitemap supplies <lastmod>. See scripts/fetcher/discovery.py.
LLMS_TXT_URLS = [
    "https://code.claude.com/docs/llms.txt",     # Claude Code + Agent SDK (on code.claude.com)
    "https://platform.claude.com/llms.txt",      # Platform API, guides, prompt library
]


# =============================================================================
# FILE CONFIGURATION
# =============================================================================
MANIFEST_FILE = "docs_manifest.json"  # legacy v1 manifest (docs/); removed in cutover

# v2 manifest (repo root, single source of truth) — see scripts/fetcher/manifest.py
MANIFEST_SCHEMA_VERSION = 2
PATHS_MANIFEST_FILE = "paths_manifest.json"

# Ephemeral scratch dir the v2 fetcher writes .md into (to hash + feed the index).
# Never committed; overridable so Verify runs don't churn the tracked docs/ tree.
DEFAULT_SCRATCH_DIR = ".doc_fetch"

# Domains the fetcher (and the client fetch layer, B1) are allowed to request.
ALLOWED_DOMAINS = (
    "code.claude.com",
    "platform.claude.com",
    "raw.githubusercontent.com",  # changelog.md source
)

# Exact raw GitHub URL pinned for the changelog (matches plugin/scripts/fetch-docs.sh).
# Multi-tenant raw.githubusercontent.com must never accept arbitrary repos/paths.
CHANGELOG_RAW_MD_URL = "https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md"
_CHANGELOG_RAW_BASE_URL = CHANGELOG_RAW_MD_URL[:-3]


def is_allowed_url(url: Optional[str], *, is_md_url: bool = False) -> bool:
    """True iff ``url`` is HTTPS on an exact allowlisted host (no port/userinfo/uppercase drift).

    ``raw.githubusercontent.com`` is multi-tenant and pinned strictly to the
    Claude Code changelog URL (``CHANGELOG_RAW_MD_URL`` for ``md_url``, or its
    ``.md``-stripped canonical twin for ``url``), matching ``fetch-docs.sh``.
    """
    if not url or not isinstance(url, str):
        return False
    if any(ord(c) <= 0x20 or ord(c) == 0x7F for c in url):
        return False
    if not url.startswith("https://"):
        return False
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.netloc not in ALLOWED_DOMAINS:
        return False
    if parsed.netloc == "raw.githubusercontent.com":
        if is_md_url:
            return url == CHANGELOG_RAW_MD_URL
        return url in (CHANGELOG_RAW_MD_URL, _CHANGELOG_RAW_BASE_URL)
    return True


def is_allowed_discovery_record(url: Optional[str], md_url: Optional[str]) -> bool:
    """True iff both ``url`` and ``md_url`` pass the allowlist and raw-GitHub pin."""
    return is_allowed_url(url, is_md_url=False) and is_allowed_url(md_url, is_md_url=True)


# =============================================================================
# HTTP REQUEST CONFIGURATION
# =============================================================================
# Headers to bypass caching and identify the script
HEADERS = {
    'User-Agent': 'Claude-Code-Docs-Fetcher/3.0',
    'Cache-Control': 'no-cache, no-store, must-revalidate',
    'Pragma': 'no-cache',
    'Expires': '0'
}


# =============================================================================
# RETRY CONFIGURATION
# =============================================================================
MAX_RETRIES = 3
RETRY_DELAY = 2  # initial delay in seconds
MAX_RETRY_DELAY = 30  # maximum delay in seconds
RATE_LIMIT_DELAY = 0.5  # seconds between requests


# =============================================================================
# SAFETY THRESHOLDS - Prevent catastrophic deletion from sitemap failures
# =============================================================================
MIN_DISCOVERY_THRESHOLD = 200      # Refuse to proceed if < 200 paths discovered
MAX_DELETION_PERCENT = 10          # Never drop > 10% of previously-live pages per run
MIN_EXPECTED_FILES = 250           # Minimum expected file count after fetch
MAX_STALE_PERCENT = 25             # Never commit a manifest > 25% stale/failed
