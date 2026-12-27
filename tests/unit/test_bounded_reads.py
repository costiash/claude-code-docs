"""Exercise the documented whole-cache commands with synthetic cached pages."""

import re
import shlex
import subprocess
from pathlib import Path

import pytest


SKILLS = Path(__file__).resolve().parents[2] / "plugin/skills"
ACCESS = (SKILLS / "docs-access/SKILL.md").read_text()


def search(cache, term, *, denied_after=None, proximity=False):
    """Exercise both filename searches in the preloaded skill."""
    wrapper, = re.findall(r"`(\([^\n`]*<grep>[^\n`]+)`", ACCESS)
    if proximity:
        query, = re.findall(r"`(grep -l -i -E [^`]+)`", ACCESS)
        query = query.replace("<name>", "field").replace("<words>", term)
    else:
        query, = re.findall(r"`(grep -l -i -F [^`]+)`", ACCESS)
        query = query.replace("'<value>'", shlex.quote(term))
    command = wrapper.replace("<grep>", query.replace("'<that path>'", shlex.quote(str(cache))))
    if denied_after is not None:
        command = f"grep() {{ printf '%*s\\n' {denied_after} x; return 2; }}; " + command
    return subprocess.run(["bash", "--noprofile", "--norc", "-c", command],
                          cwd=cache.parent, capture_output=True, timeout=10)


@pytest.mark.parametrize("term", ["-e", ".*", "a' b", "$(touch injected)", "a;b", "α"])
def test_search_returns_filenames_only_and_quotes_literal_data(tmp_path, term):
    cache = tmp_path / "a user's cache"
    cache.mkdir()
    match = cache / "hit.md"
    match.write_text(term + " unneeded text" * 5000)
    (cache / "miss.md").write_text("unrelated")
    r = search(cache, term)
    assert (r.returncode, r.stdout) == (0, f"{match}\n".encode())
    assert not (tmp_path / "injected").exists()


@pytest.mark.parametrize("proximity", [False, True])
def test_output_never_silently_truncates_a_search(tmp_path, proximity):
    cache = tmp_path / "cache"
    cache.mkdir()
    size = 0
    for i in range(160):
        path = cache / f"{i:03}-{'x' * 80}.md"
        path.write_text("field near needle")
        size += len(f"{path}\n".encode())
        if i in (0, 5, 19, 79, 159):
            r = search(cache, "needle", proximity=proximity)
            if size <= 8192:
                assert r.returncode == 0 and len(r.stdout) == size
            else:
                assert r.returncode == 3 and b"INCOMPLETE" in r.stdout
                assert len(r.stdout) <= 8192 + 64


@pytest.mark.parametrize("proximity", [False, True])
def test_no_matches_are_distinct_from_unavailable_or_denied(tmp_path, proximity):
    cache = tmp_path / "cache"
    assert search(cache, "needle", proximity=proximity).returncode == 2
    cache.mkdir()
    (cache / "page.md").write_text("unrelated")
    assert search(cache, "needle", proximity=proximity).returncode == 1
    for size in (9000, 8192, 8191, 1):
        result = search(cache, "needle", denied_after=size, proximity=proximity)
        assert result.returncode == 2 and not result.stdout
