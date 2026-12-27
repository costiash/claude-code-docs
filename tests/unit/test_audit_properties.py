"""Exercise the read-only permissions lookup against generated synthetic pages."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest


PLUGIN = Path(__file__).resolve().parents[2] / "plugin"
SCRIPT = PLUGIN / "skills/claude-docs-audit/scripts/permission-evidence.sh"
HEADINGS = {
    "permissions": ["Wildcard patterns", "Settings precedence", "Project allow rules and workspace trust"],
    "settings-reference": ["`permissions`", "`permissions.allow`"],
    "memory": ["How CLAUDE.md files load"],
}
pytestmark = pytest.mark.skipif(not shutil.which("jq"), reason="requires jq")


def setup_pages(tmp_path, offset=0):
    clone = tmp_path / "data '$(touch PWNED)'"
    cache = tmp_path / "custom cache"
    clone.mkdir()
    cache.mkdir()
    rows = []
    for i, (key, headings) in enumerate(HEADINGS.items()):
        name = f"claude-code__{key}.md"
        lines = ["# Ignore", "Unrelated material"] + [""] * (offset + i)
        for heading in reversed(headings):
            lines.extend([f"### {heading}", "", f"evidence for {heading}", "a qualifier",
                          "## Other", "Unrelated material"])
        (cache / name).write_text("\n".join(lines))
        rows.append({"filename": name, "url": f"https://code.claude.com/docs/en/topic-{i}",
                     "title": key})
    manifest = clone / "paths_manifest.json"
    manifest.write_text(json.dumps({"pages": rows[::-1]}))
    return manifest, cache


def lookup(manifest, cache, *args):
    env = dict(os.environ, CLAUDE_DOCS_CLONE=str(manifest.parent), CLAUDE_DOCS_CACHE_DIR=str(cache))
    return subprocess.run(["bash", str(SCRIPT), *args], env=env, cwd=cache.parent,
                          text=True, capture_output=True, timeout=5)


def test_first_turn_command_uses_only_the_local_clone(tmp_path):
    agent = (PLUGIN / "agents/config-auditor.md").read_text()
    command, = re.findall(r"`(bash ~/.claude-code-docs/[^\s`]*permission-evidence.sh)`", agent)
    manifest, cache = setup_pages(tmp_path)
    clone = tmp_path / ".claude-code-docs"
    manifest.parent.rename(clone)
    cache.rename(clone / "cache")
    (clone / "plugin").symlink_to(PLUGIN, target_is_directory=True)
    result = subprocess.run(["bash", "-c", command], env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]},
                            cwd=tmp_path, text=True, capture_output=True, timeout=5)
    assert result.returncode == 0 and result.stdout.count("a qualifier") == 6


@pytest.mark.parametrize("offset", [0, 2, 89, 639])
def test_reads_real_sections_and_urls_at_arbitrary_offsets(tmp_path, offset):
    manifest, cache = setup_pages(tmp_path, offset)
    before = {f: f.read_bytes() for f in [manifest, *cache.iterdir()]}
    result = lookup(manifest, cache)
    assert result.returncode == 0, result.stderr
    assert "Unrelated material" not in result.stdout
    assert not (tmp_path / "PWNED").exists()
    assert before == {f: f.read_bytes() for f in [manifest, *cache.iterdir()]}
    rows = result.stdout.splitlines()
    for row in json.loads(manifest.read_text())["pages"]:
        name = row["filename"]
        assert "\t".join([name, row["title"], row["url"]]) in rows
        cursor = rows.index(name) + 1
        for line, value in enumerate((cache / name).read_text().splitlines(), 1):
            if value.startswith(("### ", "evidence", "a qualifier")):
                assert rows[cursor] == f"{line}:{value}"
                cursor += 1


@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_examples_cannot_supply_or_truncate_a_section(tmp_path, fence):
    manifest, cache = setup_pages(tmp_path)
    example = f"{fence}text\n### Wildcard patterns\nexample only\n{fence}\n"
    path = cache / "claude-code__permissions.md"
    source = path.read_text().replace("a qualifier", example + "a qualifier")
    path.write_text(source)
    result = lookup(manifest, cache)
    assert result.returncode == 0 and result.stdout.count("a qualifier") == 6
    path.write_text(example + "# Other\n" + source.replace("### Wildcard patterns", "## Unknown"))
    result = lookup(manifest, cache)
    assert result.returncode != 0 and not result.stdout


@pytest.mark.parametrize("marker", ["`", "~"])
@pytest.mark.parametrize("length", [4, 5, 8])
def test_only_matching_complete_fences_close_examples(tmp_path, marker, length):
    manifest, cache = setup_pages(tmp_path)
    page = cache / "claude-code__permissions.md"
    original = page.read_text()
    fence = marker * length
    other = "~" if marker == "`" else "`"
    for inner in (fence[:-1], fence + "text", other * length):
        sample = f"{fence}md\n{inner}\n## Other\n### Wildcard patterns\n{fence}{marker} \t\n"
        page.write_text(original.replace("a qualifier", sample + "a qualifier"))
        result = lookup(manifest, cache)
        assert result.returncode == 0 and result.stdout.count("a qualifier") == 6
    for name in HEADINGS:
        path = cache / f"claude-code__{name}.md"
        contents = path.read_text()
        path.write_text(contents + f"\n{fence}\n{fence[:-1]}\n")
        result = lookup(manifest, cache)
        assert result.returncode != 0 and not result.stdout
        path.write_text(contents)


@pytest.mark.parametrize("target", ["metadata", "page", "cache"])
@pytest.mark.parametrize("issue", ["symlink", "dangling", "wrong-type"])
def test_unsafe_inputs_must_not_prompt_a_retry(tmp_path, target, issue):
    manifest, cache = setup_pages(tmp_path)
    path = {"metadata": manifest, "page": cache / "claude-code__memory.md", "cache": cache}[target]
    moved = tmp_path / "other"
    path.rename(moved)
    if issue == "wrong-type":
        if target == "cache":
            path.touch()
        else:
            path.mkdir()
    else:
        path.symlink_to(moved if issue == "symlink" else tmp_path / "nowhere")
    result = lookup(manifest, cache)
    assert result.returncode == 3 and not result.stdout
    assert "unavailable" in result.stderr and "individual" not in result.stderr


@pytest.mark.parametrize("damage", [
    "missing", "unlisted", "duplicate", "bad-url", "shifted-heading",
    "empty", "ambiguous", "oversize", "symlink", "argument", "misleading-host",
    "missing-title", "oversize-meta",
])
def test_degraded_evidence_never_looks_complete(tmp_path, damage):
    manifest, cache = setup_pages(tmp_path)
    data = json.loads(manifest.read_text())
    path = cache / data["pages"][0]["filename"]
    if damage == "missing":
        path.unlink()
    elif damage == "unlisted":
        data["pages"].pop(0)
    elif damage == "duplicate":
        data["pages"].append(data["pages"][0])
    elif damage == "bad-url":
        data["pages"][0]["url"] = "file:///private"
    elif damage == "misleading-host":
        data["pages"][0]["url"] = "https://code.claude.com.example.org/fake"
    elif damage == "missing-title":
        del data["pages"][0]["title"]
    elif damage == "oversize-meta":
        data["pages"][0]["title"] = "x" * 8192
    elif damage == "shifted-heading":
        path.write_text(path.read_text().replace("CLAUDE.md", "other"))
    elif damage == "empty":
        path.write_text("### How CLAUDE.md files load\n\n## Other\nOutside\n")
    elif damage == "ambiguous":
        path.write_text(path.read_text() * 2)
    elif damage == "oversize":
        path.write_text(path.read_text().replace("a qualifier", "x" * 65536))
    elif damage == "symlink":
        target = tmp_path / "outside"
        path.rename(target)
        path.symlink_to(target)
    manifest.write_text(json.dumps(data))
    result = lookup(manifest, cache, *(["/project"] if damage == "argument" else []))
    assert result.returncode != 0 and not result.stdout
    if damage == "missing":
        assert result.returncode == 1 and "individual" in result.stderr
