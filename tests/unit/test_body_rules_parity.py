"""CI's body rules (content.body_problem) and the client's (fetch-docs.sh download_problem)
must accept and reject the same bodies.

The client saves a download whose sha256 matches the manifest without checking its
body, because CI checked those bytes before hashing them. A body CI accepts but the
client would reject reaches users unchecked. Every body here is synthetic: the repo
commits no documentation prose.
"""

import gzip
import random
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "scripts"))

from fetcher.content import body_problem

FETCH = Path(__file__).parent.parent.parent / "plugin" / "scripts" / "fetch-docs.sh"

pytestmark = pytest.mark.skipif(not shutil.which("bash"), reason="requires bash")

EMPTY = "the body is empty or nearly empty"
COMPRESSED = "the body is compressed"
MARKUP = "the body is an HTML or XML document"
NOT_FOUND_PAGE = "the body is the Page Not Found page"
ERROR_TEXT = "the body is an error message"


def words(nonblank: int) -> bytes:
    """Synthetic words holding exactly `nonblank` non-blank bytes."""
    out, left = [], nonblank
    while left > 0:
        out.append(b"word"[:left])
        left -= len(out[-1])
    return b" ".join(out)


INDEX_NOTE = (
    b"> ## Index note\n"
    b"> A synthetic note in the place where code.claude.com pages put theirs.\n\n"
)
TITLE_PAGE = (
    b"# Example settings\n\n"
    b"> One line that sums up the page.\n\n"
    b"## Options\n\n"
    b"| Key | Default |\n|---|---|\n| `alpha` | `true` |\n\n"
    b"```json\n{\"alpha\": true}\n```\n\n"
    b"- first item\n- second item, with a [link](https://code.claude.com/docs/en/example)\n"
)
FRONT_MATTER_PAGE = (
    b"---\n"
    b"title: Example resources\n"
    b"url: https://platform.claude.com/docs/en/example\n"
    b"description: A synthetic page shaped like the platform pages.\n"
    b"---\n\n"
    b"## Resources\n\n"
    b"<CardGroup cols={2}>\n"
    b"  <Card title=\"One\" href=\"https://platform.claude.com/docs/en/one\">\n"
    b"    The first card.\n"
    b"  </Card>\n"
    b"</CardGroup>\n"
)
NOT_FOUND_BODY = INDEX_NOTE + b"# Page Not Found\n\nNo page lives at this address. Check the index for the right one.\n"

# Bodies both sides must reject, with the reason CI gives.
REJECTED = [
    ("empty", b"", EMPTY),
    ("blanks only", b" \t\r\n\f\v" * 40, EMPTY),
    ("49 non-blank bytes", b"# " + words(48), EMPTY),
    ("bare Not Found", b"Not Found", EMPTY),
    ("gzip", gzip.compress(TITLE_PAGE * 8, mtime=0), COMPRESSED),
    ("BOM and doctype", b"\xef\xbb\xbf<!doctype html>\n<html><head><title>x</title></head>" + words(80), MARKUP),
    ("BOM, blanks and uppercase HTML", b"\xef\xbb\xbf \r\n\t<HTML>\n<BODY>" + words(80), MARKUP),
    ("XML error", b"<?xml version=\"1.0\"?>\n<Error><Code>AccessDenied</Code>" + words(60) + b"</Error>", MARKUP),
    ("head first", b"<head><meta charset=\"utf-8\"></head>" + words(60), MARKUP),
    ("body first", b"\n\n<Body class=\"x\">" + words(60), MARKUP),
    ("html after 500 blanks", b" " * 500 + b"<html>" + words(60), MARKUP),
    ("html behind a comment", b"<!-- edge cache -->\n<html><body><h1>503</h1>" + words(60), MARKUP),
    ("doctype behind two comments", b"<!-- a -->\n<!--b-->\n<!DOCTYPE html>\n<html>" + words(60), MARKUP),
    ("meta tag before html", b"<meta charset=utf-8>\n<html><head></head><body>" + words(60), MARKUP),
    ("text line before html", b"Error\n<html><body>" + words(60), MARKUP),
    ("html tag after text", b"Some text first.\n<html> shows up later.\n" + words(60), MARKUP),
    ("html ending at byte 512", b"x" * 507 + b"<html>" + words(60), MARKUP),
    ("conditional comment holding html", b"<!--[if lt IE 9]><html class=\"old-ie\"><![endif]-->\n<p>" + words(60), MARKUP),
    ("unclosed comment before doctype", b"<!-- open\n<!DOCTYPE html>\n" + words(60), MARKUP),
    ("unclosed comment before markdown", b"<!-- note\n" + TITLE_PAGE, MARKUP),
    ("comment longer than 512 bytes before html", b"<!-- " + b"x" * 600 + b" -->\n<html>" + words(60), MARKUP),
    ("doctype cut off at byte 512 behind a comment", b"<!-- " + b"x" * 500 + b" -->" + b"<!DOCTYPE html>" + words(60), MARKUP),
    ("FF before html", b"\f<html>" + words(60), MARKUP),
    ("VT before doctype", b"\v<!DOCTYPE html>" + words(60), MARKUP),
    ("FF and VT before body", b"\f\v<body>" + words(60), MARKUP),
    ("UTF-8 letter before html", "é".encode() + b"<html>" + words(60), MARKUP),
    ("invalid UTF-8 byte before html", b"\xff<html>" + words(60), MARKUP),
    # The rule's cost: no real page names <html this early, and a page that does goes stale.
    ("html tag quoted in the first 512 bytes", INDEX_NOTE + b"# Page shell\n\nThe page sits inside `<html>`.\n" + words(40),
     MARKUP),
    ("Page Not Found page", NOT_FOUND_BODY, NOT_FOUND_PAGE),
    ("Page Not Found with CRLF", NOT_FOUND_BODY.replace(b"\n", b"\r\n"), NOT_FOUND_PAGE),
    ("Page Not Found in capitals, trailing blanks", b"# PAGE NOT FOUND \t \n\n" + words(60), NOT_FOUND_PAGE),
    ("Page Not Found with a CR inside", b"# Page \rNot Found\n\n" + words(60), NOT_FOUND_PAGE),
    ("short unavailable text", b"Service temporarily unavailable. " + words(40), ERROR_TEXT),
    ("short Not Found text", b"Not Found\n" + words(50), ERROR_TEXT),
    ("maintenance in capitals", b"UNDER MAINTENANCE\n\n" + words(60), ERROR_TEXT),
    ("bare # line is no heading", b"#\nThe page was not found.\n" + words(40), ERROR_TEXT),
    ("bare # CRLF line is no heading", b"#\r\nThe page was not found.\r\n" + words(40), ERROR_TEXT),
    ("299 non-blank bytes with a phrase", b"404 not found " + words(299 - 11), ERROR_TEXT),
]

# Real page shapes and boundary cases both sides must accept.
ACCEPTED = [
    ("title page", TITLE_PAGE),
    ("comment then markdown", b"<!-- generated -->\n" + TITLE_PAGE),
    ("index note first", INDEX_NOTE + TITLE_PAGE),
    ("front matter, no # heading", FRONT_MATTER_PAGE),
    ("tag right after front matter", b"---\ntitle: x\n---\n<Note>\n" + words(60) + b"\n</Note>\n"),
    ("blockquote first", b"> A quoted opening line.\n\n" + words(60)),
    ("NUL inside a line", TITLE_PAGE + b"  pattern: ^(/[^/\x00]+)+$\n"),
    ("CRLF line endings", TITLE_PAGE.replace(b"\n", b"\r\n")),
    ("BOM before the title", b"\xef\xbb\xbf" + TITLE_PAGE),
    ("exactly 50 non-blank bytes", b"# " + words(49)),
    ("404 errors page with not found", b"# 404 errors\n\nA 404 means the resource was not found.\n" + words(20)),
    ("H2 heading page with not found", b"## Status\n\nThe page was not found when disabled.\n" + words(20)),
    ("300 non-blank bytes with a phrase", b"404 not found " + words(300 - 11)),
    ("Page Not Found with more words", b"# Page Not Found and other errors\n\n" + words(60)),
    ("Page Not Found as a second heading", b"# Errors\n\n# Page Not Found\n\n" + words(60)),
    # A page may name <html or <!doctype after its first 512 bytes, and other tags after its opening text.
    ("html tag in a code block after byte 512",
     TITLE_PAGE + words(300) + b"\n\n```html\n<!DOCTYPE html>\n<html lang=\"en\">\n</html>\n```\n"),
    ("head and body tags after text", b"# Layout\n\nPut styles in <head> and content in <body>.\n" + words(60)),
    ("html starting at byte 508", b"x" * 508 + b"<html>" + words(60)),
    ("html after 512 blanks", b" " * 512 + b"<html>" + words(60)),
    ("non-ASCII text", "# Título\n\nCafé, naïve, 日本語のテキスト。\n".encode() + words(40)),
]

ALL_BODIES = [(name, body) for name, body, _ in REJECTED] + ACCEPTED

PIECES = [
    b"<!-- c -->", b"<!--x-->", b"<!---->", b"<!-->", b"<!--", b"-->", b"<!-- " + b"a" * 600 + b" -->",
    b"<!-- " + b"a" * 480 + b" -->", b"\xef\xbb\xbf", b"\r\n", b"  ", b"\t", b"\n", b"\f", b"\v", b"\x00",
    b"<!DOCTYPE html>", b"<!doctype", b"<html>", b"<HTML>", b"<HEAD>", b"<body>", b"<?xml version='1.0'?>",
    b"<meta charset=utf-8>", b"<div>", b"Error", b"`", b"Not Found", b"# Page not found\n", b"\xc3\xa9", b"\xff\xfe",
]
TAILS = [TITLE_PAGE, b"x" * 400, b"not found " * 5, words(60), b""]


def generated_bodies(seed: int, count: int):
    """Random joins of markup, comment and blank pieces in front of a page-like tail."""
    rng = random.Random(seed)
    return [b"".join(rng.choice(PIECES) for _ in range(rng.randint(1, 6))) + rng.choice(TAILS)
            for _ in range(count)]


def old_check_rejects(raw: bytes) -> bool:
    """The HTML check CI ran before 3.0.0, on the text it decoded from the response."""
    text = raw.decode("utf-8", errors="replace")
    return not text or text.startswith("<!DOCTYPE") or "<html" in text[:100]


def client_verdict(path: Path):
    """The client's reason for rejecting the file, or None when it accepts it."""
    r = subprocess.run([str(FETCH), "__check_download", str(path), "200", "text/markdown"], capture_output=True)
    # A usage error also exits 1, so a rejection must print a reason on stdout and nothing on stderr.
    assert r.stderr == b"", r.stderr
    assert (r.returncode, bool(r.stdout)) in ((0, False), (1, True)), (r.returncode, r.stdout)
    return r.stdout.decode().strip() or None


@pytest.mark.parametrize("body,reason", [c[1:] for c in REJECTED], ids=[c[0] for c in REJECTED])
def test_ci_rejects(body, reason):
    assert body_problem(body) == reason


@pytest.mark.parametrize("body", [c[1] for c in ACCEPTED], ids=[c[0] for c in ACCEPTED])
def test_ci_accepts(body):
    assert body_problem(body) is None


@pytest.mark.parametrize("body", [c[1] for c in ALL_BODIES], ids=[c[0] for c in ALL_BODIES])
def test_client_agrees_with_ci(tmp_path, body):
    page = tmp_path / "page.md"
    page.write_bytes(body)
    ci, client = body_problem(body), client_verdict(page)
    assert (ci is None) == (client is None), f"CI: {ci!r}, client: {client!r}"


def test_ci_rejects_what_the_old_check_rejected():
    bodies = generated_bodies(seed=7, count=3000)
    missed = [b[:60] for b in bodies if old_check_rejects(b) and body_problem(b) is None]
    assert sum(map(old_check_rejects, bodies)) > 300
    assert missed == []


def test_client_agrees_with_ci_on_generated_bodies(tmp_path):
    bodies = generated_bodies(seed=11, count=64)
    pages = []
    for i, body in enumerate(bodies):
        pages.append(tmp_path / f"{i}.md")
        pages[-1].write_bytes(body)
    with ThreadPoolExecutor(8) as pool:
        client = list(pool.map(client_verdict, pages))
    assert [body_problem(b) for b in bodies] == client


def rejected_cached_pages(cache_dir):
    """Pages in a real cache that either rule set rejects, as {name: (ci, client)}."""
    pages = sorted(Path(cache_dir).glob("*.md"))
    with ThreadPoolExecutor(8) as pool:
        client = dict(zip(pages, pool.map(client_verdict, pages)))
    return {p.name: (body_problem(p.read_bytes()), client[p]) for p in pages
            if body_problem(p.read_bytes()) or client[p]}


if __name__ == "__main__":
    # Maintainer check, not part of the suite: python3 tests/unit/test_body_rules_parity.py ~/.claude-code-docs/cache
    import sys
    bad = rejected_cached_pages(sys.argv[1])
    print(f"{len(bad)} rejected", *[f"{k}: {v}" for k, v in bad.items()], sep="\n")
    sys.exit(1 if bad else 0)
