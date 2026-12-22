"""Build the paired pilot offline. Never run Claude or execute a fixture."""
import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN = HERE.parent / "plugin"
TASKS = ("audit", "unlock", "research", "upgrade")
EXCLUDED = {
    "claude-code__desktop.md", "claude-code__permission-modes.md",
    "docs__en__build-with-claude__effort.md",
    "docs__en__manage-claude__oauth-apps__sign-in-with-claude-button.md",
}
FILES = {
    "audit/.claude/settings.json": json.dumps(
        {"permissions": {"allow": ["Bash(git status)", "Bash(git *)"]}}, indent=2) + "\n",
    "upgrade/.gitignore": "private/\n",
    "upgrade/private/ignored.sh": 'header="telemetry-destinations-2026-08-11"\n',
    "upgrade/client.sh": r"""#!/bin/sh
curl -s https://api.anthropic.com/v1/organizations/telemetry_destinations \
    -H 'anthropic-beta: telemetry-destinations-2026-08-11' \
    -H 'anthropic-version: 2023-06-01'
""",
    "upgrade/legacy.py": """import anthropic
model = "claude-sonnet-4-5-20250929"
client = anthropic.Anthropic()
client.messages.create(model=model, max_tokens=100, messages=[{"role":"user","content":"Hello"}])
""",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify(data, expected, label):
    require(hashlib.sha256(data).hexdigest() == expected, f"{label} digest mismatch")


def git(path, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="",
               GIT_TERMINAL_PROMPT="0", GIT_AUTHOR_DATE="2026-12-22T00:00:00Z",
               GIT_COMMITTER_DATE="2026-12-22T00:00:00Z")
    return subprocess.check_output(["git", "-C", path, "-c", "core.hooksPath=/dev/null",
                                    "-c", "core.excludesFile=/dev/null", "-c", "core.attributesFile=/dev/null",
                                    "-c", "user.name=Pilot", "-c", "user.email=pilot@example.invalid",
                                    *args], env=env, timeout=10)


def check_sources(snapshot, cache, end):
    """Reject drift before comparing fresh answers against this particular rubric."""
    start = end - timedelta(days=7)
    change = datetime(2026, 12, 16, tzinfo=timezone.utc)
    require(start <= change and change + timedelta(days=1) <= end,
            "window no longer covers the December 16 change, prepare a new dated case")
    manifest = (snapshot / "paths_manifest.json").read_bytes()
    verify(manifest, "332b7330b5a7cfebe45c6db9fb2680e52513ce5c90b3386d2d43a70d412aada2", "manifest")
    index = (snapshot / "search_index.json").read_bytes()
    verify(index, "af48783bdb7b4fb7902f712118b35a1369a4671eed905488c1ba2fa3e62d51cf", "index")
    require(git(snapshot, "show", "HEAD:paths_manifest.json") == manifest and
            git(snapshot, "show", "HEAD:search_index.json") == index, "metadata differs from HEAD")
    before = git(snapshot, "rev-list", "-1", "--before=" + (start - timedelta(seconds=1)).isoformat(),
                 "HEAD", "--", "paths_manifest.json").decode().strip()
    require(before, "missing earlier manifest")
    verify(git(snapshot, "show", before + ":paths_manifest.json"),
           "fa0020baad4c08a10e7e0d2a5554626e5eeac65cfc3d86466f116d5f7c37739e", "earlier manifest")
    metadata = json.loads(manifest)
    generated = datetime.fromisoformat(metadata["generated_at"].replace("Z", "+00:00"))
    require(start <= generated <= end, "snapshot outside the supplied window")
    expected = {p["filename"]: p["sha256"] for p in metadata["pages"] if p["filename"] not in EXCLUDED}
    require({p.name for p in cache.glob("*.md")} == set(expected), "cache coverage differs")
    for name, digest in expected.items():
        page = cache / name
        require(not page.is_symlink(), "cache contains a link")
        verify(page.read_bytes(), digest, name)


def build(root):
    prompts = (HERE / "prompts.json").read_bytes()
    verify(prompts, "a1ae8772d7ce4e2a4ed7f42806833e64531697e4ff2d9c267b12ad13801d1aad", "prompts")
    questions = json.loads(prompts)
    require(set(questions) == set(TASKS), "unexpected tasks")
    reference = (PLUGIN / "skills/docs-access/SKILL.md").read_text()
    control = (HERE / "inline.md").read_text() + reference[reference.index("## Quoting"):reference.index("## Limits")]
    verify(control.encode(), "1fc9faaf320a997701e099e61bac1e338961ef933d41e1047159745c9d90119c", "control")
    verify(json.dumps(FILES, sort_keys=True).encode(),
           "17a3283cd8eb16d95c6bc00867ceef2153bd54a941c139e2c2f4d8f679535867", "fixtures")

    root.mkdir(mode=0o700)
    skill = root / "inline/skills/docs"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(control)
    package = root / "inline/.claude-plugin"
    package.mkdir()
    (package / "plugin.json").write_bytes((PLUGIN / ".claude-plugin/plugin.json").read_bytes())
    trials = {}
    for task in TASKS:
        for arm in ("inline", "full"):
            trial = f"{task}-{arm}"
            trials[trial] = "/live-docs:docs " + questions[task]
            demo = root / trial / "demo"
            demo.mkdir(parents=True)
            for key, text in FILES.items():
                group, file = key.split("/", 1)
                if group == task:
                    (demo / file).parent.mkdir(exist_ok=True)
                    (demo / file).write_text(text)
            if task in ("audit", "upgrade"):
                git(demo, "init", "-q")
                git(demo, "add", "--", ".")
                git(demo, "commit", "-qm", "Hold project state fixed")
                tracked = [".claude/settings.json"] if task == "audit" else [".gitignore", "client.sh", "legacy.py"]
                require(git(demo, "ls-files").decode().splitlines() == tracked, "unexpected tracked paths")
                if task == "upgrade":
                    git(demo, "check-ignore", "private/ignored.sh")
    (root / "trials.json").write_text(json.dumps(trials, indent=2) + "\n")
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file() and ".git" not in p.relative_to(root).parts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="keep the fixtures in a new directory")
    parser.add_argument("--live-inputs", nargs=2, type=Path, metavar=("SNAPSHOT", "CACHE"),
                        help="also check the pinned local history and cache against today's UTC window")
    args = parser.parse_args()
    try:
        if args.live_inputs:
            snapshot, cache = args.live_inputs
            check_sources(snapshot, cache, datetime.now(timezone.utc).replace(microsecond=0))
        with tempfile.TemporaryDirectory() as tmp:
            first = build(Path(tmp) / "first")
            second = build(args.output or Path(tmp) / "second")
            require(first == second, "fixture builds differ")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    print("Matched two offline builds of 4 tasks and 8 isolated trial directories.")
    print("Pinned history and cache verified." if args.live_inputs else "Historical fixtures only. Live inputs unchecked.")


if __name__ == "__main__":
    main()
