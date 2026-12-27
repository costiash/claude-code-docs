"""
Content fetching and validation functionality.

This module handles:
- Fetching markdown content from documentation URLs
- Validating markdown content
- Saving markdown files
- Fetching the Claude Code changelog
"""

from collections.abc import Mapping
import hashlib
import os
import random
import re
import tempfile
import time
from pathlib import Path
from typing import List, Optional, Tuple, Union

import requests

from .config import (
    HEADERS,
    MAX_RETRIES,
    RETRY_DELAY,
    MAX_RETRY_DELAY,
    logger,
)

# Retry-After handling: default when the header is absent/unparseable, and a hard
# cap so a hostile/buggy header can never stall the pipeline for hours.
DEFAULT_RETRY_AFTER = 60
MAX_RETRY_AFTER = 300


def _retry_after_seconds(response) -> int:
    """
    Parse a 429 response's Retry-After header defensively.

    HTTP allows either delta-seconds or an HTTP-date; a bare ``int()`` raises
    ValueError on the date form (killing the page for the run via the wrong
    handler). Unparseable/absent values fall back to ``DEFAULT_RETRY_AFTER``;
    the result is clamped to ``[0, MAX_RETRY_AFTER]``.
    """
    raw = response.headers.get('Retry-After', DEFAULT_RETRY_AFTER)
    try:
        seconds = int(raw)
    except (TypeError, ValueError):
        logger.warning(f"Unparseable Retry-After header {raw!r}; defaulting to {DEFAULT_RETRY_AFTER}s")
        seconds = DEFAULT_RETRY_AFTER
    return max(0, min(seconds, MAX_RETRY_AFTER))


def discovery_get(session: requests.Session, url: str) -> requests.Response:
    """
    GET a discovery source (llms.txt / sitemap) with the same retry/backoff
    budget page fetches get.

    Discovery is fail-closed by design — a dead source aborts the whole run —
    so a single un-retried transient (one CDN 503 blip) must not be what pulls
    that trigger. Retries here, hard failure after; the caller still raises.

    Returns:
        The successful (2xx) response.

    Raises:
        requests.exceptions.RequestException: after MAX_RETRIES failures.
    """
    last_error: Exception = requests.exceptions.RequestException("no attempts made")
    for attempt in range(MAX_RETRIES):
        try:
            # No redirects here either: a discovery source that starts
            # redirecting has moved — that must surface as a loud failure
            # (fail-closed), not be silently followed to who-knows-where.
            response = session.get(url, headers=HEADERS, timeout=30, allow_redirects=False)
            if 300 <= response.status_code < 400:
                raise requests.exceptions.RequestException(
                    f"redirect {response.status_code} to "
                    f"{response.headers.get('Location', '?')!r} — discovery sources "
                    f"must not redirect (update the URL in config.py)"
                )
            if response.status_code == 429:
                last_error = requests.exceptions.RequestException(
                    f"rate limited (429) on all {MAX_RETRIES} attempts"
                )
                if attempt < MAX_RETRIES - 1:  # no pointless sleep after the last try
                    wait_time = _retry_after_seconds(response)
                    logger.warning(f"Discovery {url}: rate limited, waiting {wait_time}s...")
                    time.sleep(wait_time)
                continue
            response.raise_for_status()
            return response
        except requests.exceptions.RequestException as e:
            last_error = e
            logger.warning(f"Discovery attempt {attempt + 1}/{MAX_RETRIES} failed for {url}: {e}")
            if attempt < MAX_RETRIES - 1:
                delay = min(RETRY_DELAY * (2 ** attempt), MAX_RETRY_DELAY)
                time.sleep(delay * random.uniform(0.5, 1.0))
    raise last_error


def _reject_redirect(response, label: str) -> None:
    """
    Treat any 3xx as a fetch failure (raises RequestException).

    The shell client fetches with ``--max-redirs 0``, so a redirecting URL is
    unfetchable client-side; publishing it as ok would create permanently
    unfetchable manifest entries. Failing routes it through the normal
    retry/carry-forward path instead.
    """
    if 300 <= response.status_code < 400:
        location = response.headers.get('Location', '<no Location header>')
        logger.warning(
            f"{label}: HTTP {response.status_code} redirect -> {location} "
            f"(treated as fetch failure; client uses --max-redirs 0)"
        )
        raise requests.exceptions.RequestException(
            f"redirect {response.status_code} to {location}"
        )


_BLANKS = b" \t\r\n\f\v"
# Blanks and the three UTF-8 BOM bytes, removed from the lead before the markup test.
_LEAD_SKIP = _BLANKS + b"\xef\xbb\xbf"
# "<!" also catches a comment still open at byte 512, and a doctype cut off there.
_MARKUP_STARTS = (b"<!", b"<?xml", b"<html", b"<head", b"<body")
# Matched anywhere, so text or a tag before the document does not hide it.
_HTML_ANYWHERE = (b"<html", b"<!doctype")
_ERROR_PHRASES = (
    b"page not found", b"404 not found", b"not found",
    b"temporarily unavailable", b"under maintenance",
)
_FIRST_H1 = re.compile(rb"^# [^\n]*", re.MULTILINE)
# Match ATX headings (# through ###### followed by space or tab, never bare #\r\n).
_ANY_HEADING = re.compile(rb"^#{1,6}[ \t]", re.MULTILINE)


def body_problem(raw: bytes) -> Optional[str]:
    """
    Return why a fetched body is not a documentation page, or None.

    These are the body rules of ``download_problem`` in plugin/scripts/fetch-docs.sh,
    in the same order and on the same raw bytes. The client skips them for a download
    whose sha256 matches the manifest, because CI has already applied them here.
    tests/unit/test_body_rules_parity.py runs both on the same bodies.
    """
    nonblank = len(raw.translate(None, _BLANKS))
    if nonblank < 50:
        return "the body is empty or nearly empty"
    if raw[:2] == b"\x1f\x8b":
        return "the body is compressed"
    top = raw[:512].lower()
    if any(token in top for token in _HTML_ANYWHERE):
        return "the body is an HTML or XML document"
    lead = raw[:512].translate(None, _LEAD_SKIP).lower()
    # Leading HTML comments are skipped, so a page that opens with one is still caught.
    while lead.startswith(b"<!--") and b"-->" in lead:
        lead = lead[lead.index(b"-->") + 3:]
    if lead.startswith(_MARKUP_STARTS):
        return "the body is an HTML or XML document"
    h1 = _FIRST_H1.search(raw)
    if h1 and h1.group(0).replace(b"\r", b"").rstrip(_BLANKS).lower() == b"# page not found":
        return "the body is the Page Not Found page"
    # A short error string saved here would match its own sha256 and skip the client's checks.
    if nonblank < 300 and not _ANY_HEADING.search(raw):
        lowered = raw.lower()
        if any(phrase in lowered for phrase in _ERROR_PHRASES):
            return "the body is an error message"
    return None


def validate_markdown_content(content: Union[str, bytes], filename: str) -> None:
    """
    Validate a fetched page before its sha256 enters the manifest.

    Args:
        content: The raw response bytes (a str is checked as its UTF-8 encoding)
        filename: The filename (for warnings)

    Raises:
        ValueError: With :func:`body_problem`'s reason when the body is not a
            documentation page. The caller carries the previous entry forward.
    """
    raw = content.encode('utf-8') if isinstance(content, str) else content
    problem = body_problem(raw)
    if problem:
        raise ValueError(problem)
    content = raw.decode('utf-8', errors='replace')

    # Check for common markdown elements
    lines = content.split('\n')
    markdown_indicators = [
        '# ',      # Headers
        '## ',
        '### ',
        '```',     # Code blocks
        '- ',      # Lists
        '* ',
        '1. ',
        '[',       # Links
        '**',      # Bold
        '_',       # Italic
        '> ',      # Quotes
    ]

    # Count markdown indicators
    indicator_count = 0
    for line in lines[:50]:  # Check first 50 lines
        for indicator in markdown_indicators:
            if line.strip().startswith(indicator) or indicator in line:
                indicator_count += 1
                break

    # The .md endpoint returns authoritative markdown; HTML and too-short content
    # are already hard-rejected above. A low indicator count only means the page is
    # sparse (e.g. a stub "overview" that is mostly links/cards) — warn, don't reject,
    # or we drop valid pages every single run.
    if indicator_count < 3:
        logger.warning(
            f"{filename}: only {indicator_count} markdown indicator(s) — sparse page, accepting"
        )

    # Check for common documentation patterns
    doc_patterns = ['installation', 'usage', 'example', 'api', 'configuration', 'claude', 'code']
    content_lower = content.lower()
    pattern_found = any(pattern in content_lower for pattern in doc_patterns)

    if not pattern_found:
        logger.warning(f"Content for {filename} doesn't contain expected documentation patterns")


_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_DISALLOWED_CTYPE_SUBSTRINGS = ("html", "xml", "json", "zip", "pdf")
_DISALLOWED_CTYPE_PREFIXES = ("image/", "audio/", "video/", "font/")


def _content_type(response) -> str:
    """Return the response's Content-Type header (case-insensitive), or empty string."""
    headers = getattr(response, "headers", None)
    if not isinstance(headers, Mapping):
        return ""
    for key, val in headers.items():
        if isinstance(key, str) and key.lower() == "content-type" and isinstance(val, str):
            return val
    return ""


def _validate_response_meta(response) -> None:
    """Require HTTP 200 and non-HTML/XML/JSON/binary Content-Type (parity with fetch-docs.sh)."""
    if response.status_code != 200:
        raise ValueError(f"upstream answered HTTP {response.status_code}")
    ctype = _content_type(response)
    ctype_lower = ctype.strip().lower()
    if any(tok in ctype_lower for tok in _DISALLOWED_CTYPE_SUBSTRINGS) or ctype_lower.startswith(
        _DISALLOWED_CTYPE_PREFIXES
    ):
        clean = re.sub(r"[\x00-\x1f\x7f]", "", ctype)
        raise ValueError(f"upstream sent {clean}")


def _strip_fenced_code_blocks(content: str) -> str:
    """Remove CommonMark fenced code blocks (3+ backticks or tildes, nesting-aware)."""
    out: List[str] = []
    fence_char: Optional[str] = None
    fence_len = 0
    for line in content.splitlines(keepends=True):
        stripped = line.rstrip("\r\n")
        if fence_char is None:
            m = _FENCE_OPEN_RE.match(stripped)
            if m:
                marker, info = m.group(1), m.group(2)
                if marker[0] == "`" and "`" in info:
                    out.append(line)
                else:
                    fence_char = marker[0]
                    fence_len = len(marker)
                    out.append("\n")
            else:
                out.append(line)
        else:
            close_re = rf"^ {{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$"
            if re.match(close_re, stripped):
                fence_char = None
                fence_len = 0
            out.append("\n")
    return "".join(out)


def extract_title(content: Union[str, bytes]) -> str:
    """Extract the page title from markdown (first ``# `` heading outside code fences), else ``"Untitled"``."""
    if isinstance(content, bytes):
        content = content.decode('utf-8', errors='replace')
    body = _strip_fenced_code_blocks(content)
    for match in re.finditer(r'^#[ \t]+([^\r\n]+)\r?$', body, re.MULTILINE):
        text = re.sub(r'[ \t]+#+[ \t]*$', '', match.group(1)).strip()
        if text and not re.fullmatch(r'#+', text):
            return text
    return "Untitled"


def fetch_markdown(md_url: str, session: requests.Session, label: str = "") -> bytes:
    """
    Fetch a markdown page from its verbatim ``.md`` URL.

    URLs are stored verbatim in the v2 manifest (correct host preserved), so this
    fetches exactly what discovery recorded — no base-URL reconstruction.

    Returns the RAW RESPONSE BYTES: the sha256 in the manifest must be computed
    over exactly the bytes the client's own raw fetch hashes, regardless of any
    Content-Type charset the server declares. The body rules run on these bytes;
    the text-only warnings and title extraction decode a UTF-8 copy with
    errors="replace". Redirects are NOT followed: see :func:`_reject_redirect`.

    Args:
        md_url: The verbatim ``.md`` URL to fetch.
        session: Requests session.
        label: Human-readable label for logs (usually the filename).

    Returns:
        The validated markdown content as raw bytes.

    Raises:
        Exception: On network failure after retries.
        ValueError: If the response is not valid markdown.
    """
    label = label or md_url

    for attempt in range(MAX_RETRIES):
        try:
            response = session.get(md_url, headers=HEADERS, timeout=30, allow_redirects=False)

            if response.status_code == 429:  # Rate limited
                if attempt < MAX_RETRIES - 1:  # no pointless sleep after the last try
                    wait_time = _retry_after_seconds(response)
                    logger.warning(f"Rate limited. Waiting {wait_time} seconds...")
                    time.sleep(wait_time)
                continue

            _reject_redirect(response, label)
            response.raise_for_status()
            _validate_response_meta(response)

            raw = response.content
            validate_markdown_content(raw, label)
            logger.info(f"Fetched and validated {label} ({len(raw)} bytes)")
            return raw

        except requests.exceptions.RequestException as e:
            logger.warning(f"Attempt {attempt + 1}/{MAX_RETRIES} failed for {label}: {e}")
            if attempt < MAX_RETRIES - 1:
                delay = min(RETRY_DELAY * (2 ** attempt), MAX_RETRY_DELAY)
                jittered_delay = delay * random.uniform(0.5, 1.0)
                time.sleep(jittered_delay)
            else:
                raise Exception(f"Failed to fetch {label} after {MAX_RETRIES} attempts: {e}")

        except ValueError as e:
            logger.error(f"Content validation failed for {label}: {e}")
            raise

    # Only reachable if every attempt returned HTTP 429 (rate limited).
    raise Exception(f"Exhausted all {MAX_RETRIES} attempts (rate limited) for {label}")


def fetch_changelog(session: requests.Session) -> Tuple[str, bytes]:
    """
    Fetch Claude Code changelog from GitHub repository.

    Args:
        session: Requests session

    Returns:
        Tuple of (filename, raw content bytes)
    """
    changelog_url = "https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md"
    filename = "changelog.md"

    logger.info(f"Fetching Claude Code changelog: {changelog_url}")

    for attempt in range(MAX_RETRIES):
        try:
            response = session.get(changelog_url, headers=HEADERS, timeout=30, allow_redirects=False)

            if response.status_code == 429:  # Rate limited
                if attempt < MAX_RETRIES - 1:  # no pointless sleep after the last try
                    wait_time = _retry_after_seconds(response)
                    logger.warning(f"Rate limited. Waiting {wait_time} seconds...")
                    time.sleep(wait_time)
                continue

            _reject_redirect(response, filename)
            response.raise_for_status()
            _validate_response_meta(response)

            content = response.content

            # v2: store the changelog VERBATIM — the exact raw bytes the client fetches
            # from the raw URL — so its manifest sha256 matches the client's and it never
            # shows as permanently "stale". Source attribution lives in the manifest's
            # url field.

            # Basic validation
            if len(content.strip()) < 100:
                raise ValueError(f"Changelog content too short ({len(content)} bytes)")
            validate_markdown_content(content, filename)

            logger.info(f"Successfully fetched changelog ({len(content)} bytes)")
            return filename, content

        except requests.exceptions.RequestException as e:
            logger.warning(f"Attempt {attempt + 1}/{MAX_RETRIES} failed for changelog: {e}")
            if attempt < MAX_RETRIES - 1:
                delay = min(RETRY_DELAY * (2 ** attempt), MAX_RETRY_DELAY)
                jittered_delay = delay * random.uniform(0.5, 1.0)
                logger.info(f"Retrying in {jittered_delay:.1f} seconds...")
                time.sleep(jittered_delay)
            else:
                raise Exception(f"Failed to fetch changelog after {MAX_RETRIES} attempts: {e}")

        except ValueError as e:
            logger.error(f"Changelog validation failed: {e}")
            raise

    # Only reachable if every attempt returned HTTP 429 (rate limited).
    raise Exception(f"Exhausted all {MAX_RETRIES} attempts (rate limited) for changelog")


def save_markdown_file(docs_dir: Path, filename: str, content: Union[str, bytes]) -> str:
    """
    Save markdown content (binary, byte-exact) and return its sha256.

    The file is written with the EXACT bytes that are hashed, so the manifest
    sha256 always matches what a client hashing its own raw download computes —
    no text-mode/charset re-encoding in between. str input (legacy callers/tests)
    is encoded as UTF-8 first.

    Args:
        docs_dir: Directory to save the file in
        filename: Name of the file
        content: Raw bytes to write (or str, encoded as UTF-8)

    Returns:
        SHA256 hash of the written bytes
    """
    file_path = docs_dir / filename
    data = content.encode('utf-8') if isinstance(content, str) else content

    tmp_path: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=file_path.parent,
            prefix=f".{file_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            tmp_path = tmp.name
            tmp.write(data)
            tmp.flush()
        mode = (file_path.stat().st_mode & 0o777) if file_path.exists() else 0o644
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, file_path)
        content_hash = hashlib.sha256(data).hexdigest()
        logger.info(f"Saved: {filename}")
        return content_hash
    except BaseException as e:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        logger.error(f"Failed to save {filename}: {e}")
        raise


def content_has_changed(content: Union[str, bytes], old_hash: str) -> bool:
    """
    Check if content has changed based on hash.

    Args:
        content: New content to check (raw bytes, or str encoded as UTF-8)
        old_hash: Previous content hash

    Returns:
        True if content has changed, False otherwise
    """
    data = content.encode('utf-8') if isinstance(content, str) else content
    new_hash = hashlib.sha256(data).hexdigest()
    return new_hash != old_hash
