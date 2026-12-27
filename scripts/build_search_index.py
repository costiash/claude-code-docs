#!/usr/bin/env python3
"""
Build the v2 search index (prose-free) from the fetch scratch dir + manifest.

Output: repo-root ``search_index.json``. Per page::

    { "filename": "claude-code__hooks.md", "id": "claude-code/hooks",
      "title": "Hooks", "category": "claude_code",
      "url": "https://code.claude.com/docs/en/hooks",
      "headings": [ {"text": "Configuration", "level": 2}, ... ],  # anchor = slugify(text), not stored
      "terms": { "hook": 12, "matcher": 5, ... },   # stemmed word -> frequency, capped
      "word_count": 1234 }

FORBIDDEN (spec): ``content_preview``, sentence fragments, token positions,
n-grams, or any absolute ``file_path`` — nothing from which prose can be
reconstructed. Only titles, headings, and a capped bag of stemmed word counts.

Title / category / url come from the manifest (the source of truth); headings /
terms / word_count come from the fetched ``.md`` content in the scratch dir. A
manifest page whose content is missing (fetch failed/stale) is still indexed by
title so it stays findable.

STEMMING CONTRACT (must be mirrored EXACTLY on the shell query side, B3):
strip the first matching suffix from the ordered list ("ing", "ed", "es", "s")
only if at least 3 characters remain; casefold first; applied AFTER stop-word
filtering. B6 cross-checks the Python and shell implementations over a word list.
"""

import json
import math
import os
import re
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
INDEX_SCHEMA_VERSION = 2
MAX_TERMS = 50
# Minimum fraction of indexed pages that must carry non-empty terms; below this
# the build refuses to overwrite the committed index (partial-outage guard).
DEFAULT_MIN_CONTENT_SHARE = 0.90
# Ceiling on the fraction of records carried forward from the committed index
# (issue #29). Carry-forward keeps search usable through doc-site outages, but
# it also satisfies the content-share guard above — so without a separate
# ceiling, a build over a mostly-missing scratch dir publishes a largely-stale
# index silently. Majority-fresh by default; DOCS_INDEX_MAX_CARRY_SHARE=1
# disables (a share can never exceed 1).
DEFAULT_MAX_CARRY_SHARE = 0.50

STOP_WORDS = {
    'a', 'an', 'and', 'are', 'as', 'at', 'be', 'by', 'for', 'from',
    'has', 'he', 'in', 'is', 'it', 'its', 'of', 'on', 'that', 'the',
    'to', 'was', 'will', 'with', 'or', 'but', 'not', 'can', 'this',
    'we', 'you', 'all', 'if', 'have', 'do', 'use', 'your', 'how',
    'when', 'which', 'what', 'they', 'their', 'them', 'these', 'those',
    'there', 'then', 'than', 'into', 'out', 'over', 'more', 'may',
}

_SUFFIXES = ("ing", "ed", "es", "s")
_MIN_STEM = 3


def stem(word: str) -> str:
    """Light suffix stemmer — see the STEMMING CONTRACT in the module docstring."""
    w = word.lower()
    for suffix in _SUFFIXES:
        if w.endswith(suffix) and len(w) - len(suffix) >= _MIN_STEM:
            return w[: -len(suffix)]
    return w


def slugify(text: str) -> str:
    """GitHub-style heading anchor: lowercase, non-alphanumerics → '-', collapsed."""
    s = text.lower()
    s = re.sub(r"[^a-z0-9\s-]", "", s)
    s = re.sub(r"[\s-]+", "-", s)
    return s.strip("-")


_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


def _strip_code_blocks(content: str) -> str:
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
                # CommonMark: backtick fence info strings cannot contain backticks
                # (prevents inline ```foo``` on one line from opening a multiline fence).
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


def extract_headings(content: str) -> List[Dict]:
    """
    Extract markdown headings (levels 1-6) as ``{text, level}``, excluding code blocks.

    Anchors are intentionally NOT stored: ``anchor == slugify(text)`` deterministically,
    so a consumer that needs a deep-link fragment recomputes it. Storing them doubled
    the heading payload (~435 KB on 725 pages) for zero added information.
    """
    body = _strip_code_blocks(content)
    headings = []
    for match in re.finditer(r"^(#{1,6})[ \t]+([^\r\n]+)\r?$", body, re.MULTILINE):
        text = re.sub(r"[ \t]+#+[ \t]*$", "", match.group(2)).strip()
        if not text or re.fullmatch(r"#+", text):
            continue
        headings.append({"text": text, "level": len(match.group(1))})
    return headings


def extract_terms(content: str, cap: int = MAX_TERMS) -> Dict[str, int]:
    """Extract a capped bag of stemmed word frequencies (stop-words removed)."""
    text = _strip_code_blocks(content)
    text = re.sub(r"`[^`]+`", " ", text)                       # inline code
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)       # links -> link text
    text = re.sub(r"[^a-zA-Z\s]", " ", text)                   # drop non-alpha

    counter: Counter = Counter()
    for raw in re.findall(r"\b[a-z]{3,}\b", text.lower()):
        if raw in STOP_WORDS:
            continue
        counter[stem(raw)] += 1
    return dict(counter.most_common(cap))


def index_page(entry: Dict, content: str) -> Dict:
    """Build one index record from a manifest entry + (possibly empty) content."""
    return {
        "filename": entry["filename"],
        "id": entry.get("id", entry["filename"]),
        "title": entry.get("title") or "Untitled",
        "category": entry.get("category", "core_documentation"),
        "url": entry.get("url", ""),
        "headings": extract_headings(content) if content else [],
        "terms": extract_terms(content) if content else {},
        "word_count": len(content.split()) if content else 0,
    }


def _record_has_content(record: Optional[Dict]) -> bool:
    """True if an old index record carries real search data worth preserving."""
    if not record:
        return False
    return bool(record.get("terms") or record.get("headings") or record.get("word_count"))


def load_existing_index(path: Path) -> Dict[str, Dict]:
    """
    Load the committed search index (if any) keyed by filename, for carry-forward.

    A missing or unreadable index yields ``{}`` — carry-forward is then simply
    unavailable (the content-share guard still protects the write).
    """
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
        return {p["filename"]: p for p in data.get("pages", []) if p.get("filename")}
    except Exception as e:
        print(f"  ! could not read existing index {path}: {e}", file=sys.stderr)
        return {}


def _safe_scratch_path(scratch_dir: Path, filename: str) -> Optional[Path]:
    """Resolve ``scratch_dir / filename`` strictly inside ``scratch_dir``, or None."""
    if not filename or "\x00" in filename or "/" in filename or "\\" in filename or ".." in filename:
        return None
    try:
        root = scratch_dir.resolve()
        candidate = (scratch_dir / filename).resolve()
    except (OSError, ValueError):
        return None
    if candidate.parent != root:
        return None
    return candidate


def build_index(
    manifest: Dict, scratch_dir: Path, old_pages: Optional[Dict[str, Dict]] = None
) -> "tuple[Dict, int]":
    """
    Build the full v2 index from a manifest and the scratch content dir.

    ``old_pages`` (filename -> old index record) enables carry-forward: a manifest
    page whose scratch ``.md`` is missing (fetch failed/stale this run) keeps its
    previous headings/terms/word_count instead of being silently erased to an
    empty record — the index-side mirror of the manifest's ``fetch_status: stale``
    carry-forward.

    Returns ``(index, carried)`` — the carried count feeds the carry-share
    ceiling (:func:`check_carry_share`), which cannot be recomputed from the
    index alone (a carried record is indistinguishable from a fresh one).
    """
    old_pages = old_pages or {}
    pages = []
    with_content = 0
    carried = 0
    for entry in manifest.get("pages", []):
        filename = entry["filename"]
        content = ""
        # Only read fresh scratch files when the manifest marks this run's fetch
        # as ok (defaulting to ok for synthetic manifests that omit fetch_status).
        # This ensures a reused scratch dir cannot mask stale pages from check_carry_share.
        if entry.get("fetch_status", "ok") == "ok":
            md_path = _safe_scratch_path(scratch_dir, filename)
            if md_path is None:
                print(
                    f"  ! refusing unsafe scratch filename {filename!r} (outside {scratch_dir})",
                    file=sys.stderr,
                )
            elif md_path.exists():
                try:
                    content = md_path.read_text(encoding="utf-8", errors="ignore")
                    with_content += 1
                except Exception as e:
                    print(f"  ! could not read {md_path}: {e}", file=sys.stderr)

        page = index_page(entry, content)
        if not content:
            old = old_pages.get(filename)
            if _record_has_content(old):
                # Carry forward the old search data; metadata stays manifest-fresh.
                page["headings"] = old.get("headings", [])
                page["terms"] = old.get("terms", {})
                page["word_count"] = old.get("word_count", 0)
                carried += 1
                print(f"  ~ carried forward search data for {filename} (scratch file missing)")
        pages.append(page)

    print(
        f"Indexed {len(pages)} pages ({with_content} with content, "
        f"{carried} carried forward) from {scratch_dir}"
    )
    index = {
        "schema_version": INDEX_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "pages": pages,
    }
    return index, carried


def check_content_share(index: Dict, min_share: float) -> None:
    """
    Guard: refuse an index where too few pages have real terms.

    Exits 1 if the fraction of pages with non-empty ``terms`` is below
    ``min_share`` — a mostly-empty index means a broken fetch run and must not
    overwrite the committed one. Set ``DOCS_INDEX_MIN_CONTENT_SHARE=0`` to disable.
    """
    pages = index.get("pages", [])
    total = len(pages)
    with_terms = sum(1 for p in pages if p.get("terms"))
    share = (with_terms / total) if total else 0.0
    if share < min_share:
        print(
            f"ERROR: only {with_terms}/{total} indexed pages ({share:.1%}) have search terms "
            f"(minimum {min_share:.0%}). Refusing to overwrite the committed index with a "
            f"mostly-empty one. Fix the fetch run, or set DOCS_INDEX_MIN_CONTENT_SHARE=0 "
            f"to force a partial build.",
            file=sys.stderr,
        )
        sys.exit(1)


def check_carry_share(carried: int, total: int, max_share: float) -> None:
    """
    Guard (issue #29): refuse an index where too many records were carried forward.

    Exits 1 if ``carried / total`` exceeds ``max_share``. Carry-forward is kept
    (search must not degrade during doc-site outages), but a build where most
    records come from the previous index rather than this run's scratch dir is
    a broken fetch, not an outage worth papering over. An empty index is left
    to the content-share guard. Set ``DOCS_INDEX_MAX_CARRY_SHARE=1`` to disable.
    """
    if total == 0:
        return
    share = carried / total
    if share > max_share:
        print(
            f"ERROR: {carried}/{total} indexed pages ({share:.1%}) were carried forward "
            f"from the committed index (ceiling {max_share:.0%}). A mostly-carried index "
            f"means this run's fetch barely produced content. Fix the fetch run, or set "
            f"DOCS_INDEX_MAX_CARRY_SHARE=1 to force the build.",
            file=sys.stderr,
        )
        sys.exit(1)


def _parse_env_number(
    name: str, default, cast, disable: str = "0", max_value: Optional[float] = None
):
    """
    Parse a numeric guard threshold from the environment with a clear error.

    An unset OR empty-string variable falls back to the default (the old
    ``or "0"`` idiom silently DISABLED the guard on empty values); a
    non-numeric, non-finite (nan/inf would silently disable the comparison),
    oversized (OverflowError), negative, or above-``max_value`` value exits
    with an actionable message instead of a raw traceback. ``disable`` is the
    value the error hint names as turning the guard off — ``0`` for the floor
    guards, ``1`` for the carry-share ceiling (where ``0`` is the strictest
    setting, not off).
    """
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = cast(raw)
        if not math.isfinite(value) or value < 0:
            raise ValueError
        if max_value is not None and value > max_value:
            raise ValueError
        return value
    except (ValueError, OverflowError):
        bound = f" in [0, {max_value}]" if max_value is not None else " (finite, non-negative)"
        print(
            f"ERROR: invalid {name}={raw!r}: must be a number{bound} "
            f"(e.g. {name}={default}; set {name}={disable} to disable the guard).",
            file=sys.stderr,
        )
        sys.exit(1)


def save_index(index: Dict, path: Path) -> None:
    payload = json.dumps(index, indent=2) + "\n"
    tmp_path: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            tmp_path = tmp.name
            tmp.write(payload)
            tmp.flush()
        mode = (path.stat().st_mode & 0o777) if path.exists() else 0o644
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except BaseException:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise
    size_kb = path.stat().st_size / 1024
    print(f"Wrote v2 search index: {len(index['pages'])} pages, {size_kb:.1f} KB -> {path}")


def main() -> None:
    scratch_dir = Path(
        os.environ.get("DOCS_SCRATCH_DIR", str(REPO_ROOT / ".doc_fetch"))
    )
    manifest_path = REPO_ROOT / "paths_manifest.json"
    index_path = REPO_ROOT / "search_index.json"
    # Floor guard: refuse to build over an empty/tiny scratch (fail loudly, don't
    # silently commit a content-less index). Set DOCS_INDEX_MIN_FILES=0 to disable.
    min_files = _parse_env_number(
        "DOCS_INDEX_MIN_FILES", default=250, cast=int
    )
    min_content_share = _parse_env_number(
        "DOCS_INDEX_MIN_CONTENT_SHARE",
        default=DEFAULT_MIN_CONTENT_SHARE,
        cast=float,
        max_value=1.0,
    )
    max_carry_share = _parse_env_number(
        "DOCS_INDEX_MAX_CARRY_SHARE",
        default=DEFAULT_MAX_CARRY_SHARE,
        cast=float,
        disable="1",
        max_value=1.0,
    )

    if not manifest_path.exists():
        print(f"ERROR: manifest not found at {manifest_path}", file=sys.stderr)
        sys.exit(1)

    manifest = json.loads(manifest_path.read_text())
    ok_doc_files = [
        p["filename"]
        for p in manifest.get("pages", [])
        if p.get("id") != "changelog"
        and p.get("fetch_status", "ok") == "ok"
        and isinstance(p.get("filename"), str)
    ]
    md_count = (
        sum(
            1
            for fn in ok_doc_files
            if (mp := _safe_scratch_path(scratch_dir, fn)) is not None and mp.exists()
        )
        if scratch_dir.exists()
        else 0
    )
    if md_count < min_files:
        print(
            f"ERROR: scratch dir {scratch_dir} has {md_count} fresh ok documentation .md files "
            f"(minimum {min_files}). Refusing to build a content-less index. "
            f"Run the fetcher first, or set DOCS_INDEX_MIN_FILES=0 for a partial build.",
            file=sys.stderr,
        )
        sys.exit(1)

    old_pages = load_existing_index(index_path)
    index, carried = build_index(manifest, scratch_dir, old_pages)
    check_content_share(index, min_content_share)
    check_carry_share(carried, len(index["pages"]), max_carry_share)
    save_index(index, index_path)


if __name__ == "__main__":
    main()
