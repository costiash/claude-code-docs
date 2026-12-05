"""The /docs upgrade-check skill and the commands its migration-guide agent quotes.

The skill diffs the docs manifest over a window, saves the JSON to a file, and
hands that file to the agent, which slices it with jq and greps the user's
project. Every command below is extracted from the shipped markdown and run
as written (placeholders filled in) against a two-commit docs clone under a
fake $HOME, the same pattern as test_manifest_diff_sh.py, and against a fake
project tree. Page titles and file contents are invented placeholders.
"""

import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent.parent
SKILL = ROOT / "plugin" / "skills" / "claude-docs-upgrade" / "SKILL.md"
AGENT = ROOT / "plugin" / "agents" / "migration-guide.md"

_NOW = datetime.now(timezone.utc)
# Explicit +0000 offset: without it git reads the timestamp as local time.
OLD_DATE = (_NOW - timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%S+0000")  # inside 30d, outside 7d
RECENT_DATE = (_NOW - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%S+0000")

IDENTIFIER = "widget_legacy_mode"  # an invented "old identifier"

pytestmark = pytest.mark.skipif(
    not shutil.which("jq") or not shutil.which("git") or not shutil.which("bash"),
    reason="requires jq + git + bash",
)


def page(pid, sha, title, category):
    return {"id": pid, "filename": pid.replace("/", "__") + ".md",
            "url": f"https://example.invalid/{pid}", "md_url": f"https://example.invalid/{pid}.md",
            "title": title, "category": category, "sha256": sha,
            "lastmod": None, "fetch_status": "ok"}


V1 = [
    page("claude-code/widget-changelog", "c1", "Widget changelog", "release_notes"),
    page("claude-code/widget-settings", "s1", "Widget settings", "claude_code"),
    page("claude-code/gadget-overview", "g1", "Gadget overview", "claude_code"),
    page("docs/en/api/sprocket", "p1", "Sprocket API", "api_reference"),
]
V2 = [
    page("claude-code/widget-changelog", "c2", "Widget changelog", "release_notes"),  # changed
    page("claude-code/widget-settings", "s2", "Widget settings", "claude_code"),      # changed
    page("docs/en/api/sprocket", "p1", "Sprocket API", "api_reference"),             # unchanged
    page("docs/en/build/migrating-gadgets", "m1", "Migrating from gadgets", "core_documentation"),
    page("claude-code/widget-notices", "n1", "Widget DEPRECATIONS", "claude_code"),
    page("docs/en/build/untitled", "u1", None, "core_documentation"),  # a null title
    page("docs/en/release-notes/system-prompts/placeholder-model", "sp1", "Placeholder model",
         "release_notes"),  # app system prompts: the agent's filter skips these
    page("docs/en/models/placeholder-9/whats-new-placeholder-9", "w1", "What's new",
         "core_documentation"),  # the filter matches its filename only
    page("docs/en/about/widget-versions", "v1", "Upgrade between widget versions",
         "about_claude"),  # the filter matches its title only
    page("docs/en/build/migration-notes", "mn1", "Moving notes",
         "core_documentation"),  # the filter matches its filename only
    page("docs/en/build/upgrading-sprockets", "us1", "Sprocket moves",
         "core_documentation"),  # the filter matches its filename only
    page("docs/en/api/sprocket-versioning", "sv1", "Sprocket timeline",
         "api_reference"),  # the filter matches its filename only
]  # gadget-overview removed

NEW_IN_V2 = {"docs/en/build/migrating-gadgets", "claude-code/widget-notices", "docs/en/build/untitled",
             "docs/en/release-notes/system-prompts/placeholder-model",
             "docs/en/models/placeholder-9/whats-new-placeholder-9", "docs/en/about/widget-versions",
             "docs/en/build/migration-notes", "docs/en/build/upgrading-sprockets",
             "docs/en/api/sprocket-versioning"}


def base_env(home: Path, tmp: Path):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("CLAUDE_DOCS_", "GIT_")) and k != "XDG_CONFIG_HOME"}
    env.update({"HOME": str(home), "TMPDIR": str(tmp), "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
    return env


def git(cwd, env, *args, date=None):
    env = dict(env)
    if date:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = date
    subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True)


@pytest.fixture
def home(tmp_path):
    """A fake $HOME whose ~/.claude-code-docs is a two-commit metadata clone."""
    h = tmp_path / "home"
    clone = h / ".claude-code-docs"
    clone.mkdir(parents=True)
    (tmp_path / "tmp").mkdir()
    env = base_env(h, tmp_path / "tmp")
    git(clone, env, "init", "-q")
    for pages, date in ((V1, OLD_DATE), (V2, RECENT_DATE)):
        (clone / "paths_manifest.json").write_text(json.dumps({"schema_version": 2, "pages": pages}))
        git(clone, env, "add", "paths_manifest.json")
        git(clone, env, "commit", "-qm", "manifest", date=date)
    (clone / "plugin").symlink_to(ROOT / "plugin")  # untracked, as in an installed clone
    return h


def skill_command():
    blocks = re.findall(r"```bash\n(f=\$\(mktemp\).*?manifest-diff\.sh.*?)\n```", SKILL.read_text(), re.S)
    assert len(blocks) == 1, blocks
    assert "--json" in blocks[0] and '--since "<window>"' in blocks[0]
    return blocks[0]


@pytest.fixture
def run_skill(home):
    """Runs the skill's diff command for a window, then removes every diff
    file it printed (the skill promises no location for it)."""
    made = []

    def run(window):
        cmd = skill_command().replace('"<window>"', f'"{window}"')
        r = subprocess.run(["bash", "-c", cmd], env=base_env(home, home.parent / "tmp"),
                           cwd=home.parent, capture_output=True, text=True, timeout=60)
        if r.stdout:
            made.append(Path(r.stdout.splitlines()[0]))
        return r

    yield run
    for path in made:
        path.unlink(missing_ok=True)


def ids(entries):
    return {e["id"] for e in entries}


COUNTS = re.compile(r"^added (\d+), changed (\d+), removed (\d+), manifest pages (\d+)$")


def history_guard_trips(counts_line):
    """The skill's stop rule for a diff with no earlier manifest to compare
    against: nothing changed or removed, and every manifest page added."""
    m = COUNTS.match(counts_line)
    assert m, counts_line
    added, changed, removed, pages = map(int, m.groups())
    return changed == 0 and removed == 0 and added == pages


class TestSkillDiffCommand:
    def test_writes_the_diff_json_and_prints_the_counts(self, run_skill):
        r = run_skill("7d")
        assert r.returncode == 0, r.stderr
        path, counts = r.stdout.splitlines()
        data = json.loads(Path(path).read_text())
        assert set(data) == {"added", "changed", "removed"}
        assert ids(data["added"]) == NEW_IN_V2
        assert ids(data["changed"]) == {"claude-code/widget-changelog", "claude-code/widget-settings"}
        assert ids(data["removed"]) == {"claude-code/gadget-overview"}
        assert counts == f"added {len(NEW_IN_V2)}, changed 2, removed 1, manifest pages {len(V2)}"
        assert not history_guard_trips(counts)

    def test_a_window_older_than_the_history_trips_the_guard(self, run_skill):
        """The default window is 30d; the fixture's first commit is 10 days
        old, so the diff has no baseline, every page reads as added, and the
        skill must stop instead of passing that on as real changes."""
        text = " ".join(SKILL.read_text().split())
        assert "without `--since` it is `30d`" in text
        assert "If changed and removed are both 0 and added equals the number of manifest pages" in text
        r = run_skill("30d")
        assert r.returncode == 0, r.stderr
        path, counts = r.stdout.splitlines()
        data = json.loads(Path(path).read_text())
        assert ids(data["added"]) == {p["id"] for p in V2}
        assert counts == f"added {len(V2)}, changed 0, removed 0, manifest pages {len(V2)}"
        assert history_guard_trips(counts)

    def test_a_failed_diff_still_prints_the_file_to_remove(self, home, run_skill):
        (home / ".claude-code-docs" / "paths_manifest.json").unlink()
        r = run_skill("7d")
        assert r.returncode != 0
        assert "manifest not found" in r.stderr
        lines = r.stdout.splitlines()
        assert len(lines) == 1 and Path(lines[0]).is_file()

    def test_a_corrupt_manifest_prints_no_counts_and_fails(self, home, run_skill):
        """manifest-diff.sh exits 0 with an empty line when its own jq fails;
        the count step must then fail instead of printing nothing."""
        (home / ".claude-code-docs" / "paths_manifest.json").write_text("{")
        r = run_skill("7d")
        assert r.returncode != 0
        lines = r.stdout.splitlines()
        assert len(lines) == 1 and Path(lines[0]).is_file()

    def test_a_corrupt_baseline_prints_no_counts_and_fails(self, home, run_skill):
        """With a valid current manifest, only the count step's `input` can
        catch the empty line manifest-diff.sh prints when its jq fails on a
        corrupt baseline revision."""
        clone = home / ".claude-code-docs"
        env = base_env(home, home.parent / "tmp")
        shutil.rmtree(clone / ".git")
        git(clone, env, "init", "-q")
        for text, date in (("{", OLD_DATE), (json.dumps({"schema_version": 2, "pages": V2}), RECENT_DATE)):
            (clone / "paths_manifest.json").write_text(text)
            git(clone, env, "add", "paths_manifest.json")
            git(clone, env, "commit", "-qm", "manifest", date=date)
        r = run_skill("7d")
        assert r.returncode != 0
        lines = r.stdout.splitlines()
        assert len(lines) == 1 and Path(lines[0]).is_file()
        assert Path(lines[0]).read_text() == "\n"  # what the count step was given

    def test_an_unparsable_window_reads_as_no_changes(self, run_skill):
        """Why the skill refuses every form but <N>d or <N>h, a date included:
        it cannot check other values, and the diff script takes one it cannot
        read without an error and reports nothing changed."""
        text = " ".join(SKILL.read_text().split())
        assert "a whole number followed by `d` (days) or `h` (hours)" in text
        assert "a date included" in text
        r = run_skill("not-a-window")
        assert r.returncode == 0, r.stderr
        assert r.stdout.splitlines()[1] == f"added 0, changed 0, removed 0, manifest pages {len(V2)}"


@pytest.fixture
def shallow_home(home, tmp_path):
    """The fixture clone moved out to serve as upstream, and a depth-1 clone of
    it in its place, as after a fresh install."""
    upstream = tmp_path / "upstream"
    (home / ".claude-code-docs").rename(upstream)
    (upstream / "plugin").unlink()
    env = base_env(home, tmp_path / "tmp")
    git(home, env, "clone", "-q", "--depth", "1", f"file://{upstream}", ".claude-code-docs")
    (home / ".claude-code-docs" / "plugin").symlink_to(ROOT / "plugin")
    return home, upstream


def test_counts_follow_claude_docs_clone(home, tmp_path):
    """With CLAUDE_DOCS_CLONE set, the diff reads that clone, so the page count
    the history guard compares against must come from it too."""
    other = tmp_path / "other-home"
    (other / ".claude-code-docs").mkdir(parents=True)
    (other / ".claude-code-docs" / "plugin").symlink_to(ROOT / "plugin")
    (other / ".claude-code-docs" / "paths_manifest.json").write_text(
        json.dumps({"schema_version": 2, "pages": V1[:1]}))
    env = base_env(other, tmp_path / "tmp")
    env["CLAUDE_DOCS_CLONE"] = str(home / ".claude-code-docs")
    cmd = skill_command().replace('"<window>"', '"7d"')
    r = subprocess.run(["bash", "-c", cmd], env=env, cwd=tmp_path, capture_output=True, text=True, timeout=60)
    try:
        assert r.returncode == 0, r.stderr
        assert r.stdout.splitlines()[1].endswith(f"manifest pages {len(V2)}"), r.stdout
    finally:
        if r.stdout:
            Path(r.stdout.splitlines()[0]).unlink(missing_ok=True)


class TestSkillHistoryGuard:
    """A shallow clone the diff can deepen yields a real diff; one it cannot
    deepen has no baseline, and the counts trip the skill's guard."""

    @pytest.mark.usefixtures("shallow_home")
    def test_a_clone_deepened_by_the_diff_passes(self, run_skill):
        r = run_skill("7d")
        assert r.returncode == 0, r.stderr
        counts = r.stdout.splitlines()[1]
        assert counts == f"added {len(NEW_IN_V2)}, changed 2, removed 1, manifest pages {len(V2)}"
        assert not history_guard_trips(counts)

    def test_a_shallow_clone_that_cannot_fetch_is_caught(self, shallow_home, run_skill, tmp_path):
        """With the upstream gone (no network), the diff cannot deepen the
        clone, finds no baseline, and reports every page as added."""
        _, upstream = shallow_home
        upstream.rename(tmp_path / "gone")
        r = run_skill("7d")
        assert r.returncode == 0, r.stderr
        assert history_guard_trips(r.stdout.splitlines()[1])


class TestAgentDiffFilter:
    def test_selects_the_pages_that_describe_changes(self, run_skill):
        r = run_skill("7d")
        path = r.stdout.splitlines()[0]
        cmds = re.findall(r"`(jq -r '\(\(\.added \+ \.changed\)[^`]*)`", AGENT.read_text())
        assert len(cmds) == 1, cmds
        cmd = cmds[0].replace('"<diff-file>"', '"$1"')
        out = subprocess.run(["bash", "-c", cmd, "_", path], capture_output=True, text=True, timeout=30)
        assert out.returncode == 0, out.stderr  # a null title must not stop the filter
        rows = [line.split("\t") for line in out.stdout.splitlines()]
        read = [row for row in rows if row[0] == "read"]
        removed = [row for row in rows if row[0] == "removed"]
        assert len(read) + len(removed) == len(rows), rows
        assert {row[2] for row in read} == {
            "claude-code__widget-changelog.md",                             # category release_notes
            "docs__en__build__migrating-gadgets.md",                        # title matches "migrat"
            "claude-code__widget-notices.md",                               # title matches "deprecat", any case
            "docs__en__models__placeholder-9__whats-new-placeholder-9.md",  # filename matches "whats-new"
            "docs__en__about__widget-versions.md",                          # title matches "upgrad"
            "docs__en__build__migration-notes.md",                          # filename matches "migrat"
            "docs__en__build__upgrading-sprockets.md",                      # filename matches "upgrad"
            "docs__en__api__sprocket-versioning.md",                        # filename matches "versioning"
        }  # not docs__en__release-notes__system-prompts__placeholder-model.md
        assert all(len(row) == 5 and row[4].startswith("https://") for row in read)
        # Removed pages are listed by title, with no URL to cite.
        assert removed == [["removed", "claude_code", "claude-code__gadget-overview.md", "Gadget overview"]]


@pytest.fixture
def project(tmp_path):
    """A project, in a directory whose name has a space, with the old
    identifier in a tracked file, an untracked file, an ignored build
    directory, node_modules, and a binary file (the git-repository test adds
    a commit message); plus a CLI flag and a near miss for a dotted
    identifier."""
    p = tmp_path / "my project"
    files = {
        "src/app.cfg": f"{IDENTIFIER} = on\n",
        "notes/todo.txt": f"remember {IDENTIFIER}\n",
        "build/out.txt": f"{IDENTIFIER}\n",
        "node_modules/pkg/index.js": f"// {IDENTIFIER}\n",
        "lib/node_modules/dep/x.js": f"// {IDENTIFIER}\n",
        "scripts/run.sh": "placeholder-tool --legacy-flag on\n",
        "notes/versions.txt": "sprocketXv2\n",
        ".gitignore": "build/\n",
    }
    for rel, text in files.items():
        (p / rel).parent.mkdir(parents=True, exist_ok=True)
        (p / rel).write_text(text)
    (p / "assets").mkdir()
    (p / "assets" / "blob.bin").write_bytes(b"\x00" + IDENTIFIER.encode() + b"\n")  # skipped by -I
    return p


ABSENT = "placeholder_absent_name"


def agent_grep(project_dir, home, identifier=IDENTIFIER, second=ABSENT, ceiling=None, quoted=False):
    """Runs the agent's project search with two identifiers filled in. With
    quoted, fills the first one in the prompt's single-quote form instead of
    passing it as a shell argument."""
    cmds = re.findall(r"`(set -o pipefail; git -c core\.excludesFile=/dev/null -C \"<project-dir>\" grep [^`]*)`",
                      AGENT.read_text())
    assert len(cmds) == 1, cmds
    assert cmds[0].endswith(" | cut -b 1-300"), cmds[0]
    cmd = (cmds[0].replace('"<project-dir>"', '"$1"')
           .replace("'<identifier-1>'", '"$2"').replace("'<identifier-2>'", '"$3"'))
    if quoted:
        # The prompt's rule: single quotes, and a ' inside written as '\''.
        cmd = cmd.replace('"$2"', "'" + identifier.replace("'", "'\\''") + "'")
    assert "<" not in cmd, cmd  # every placeholder filled in
    env = base_env(home, home.parent / "tmp")
    if ceiling:
        env["GIT_CEILING_DIRECTORIES"] = str(ceiling)
    return subprocess.run(["bash", "-c", cmd, "_", str(project_dir), identifier, second],
                          env=env, capture_output=True, text=True, timeout=30)


class TestAgentProjectGrep:
    EXPECTED = {f"src/app.cfg:1:{IDENTIFIER} = on", f"notes/todo.txt:1:remember {IDENTIFIER}"}

    def test_in_a_git_repository(self, project, home):
        env = base_env(home, home.parent / "tmp")
        git(project, env, "init", "-q")
        git(project, env, "add", ".gitignore", "src")
        git(project, env, "commit", "-qm", f"placeholder {IDENTIFIER}")  # lands in .git/
        r = agent_grep(project, home)
        assert r.returncode == 0, r.stderr
        assert set(r.stdout.splitlines()) == self.EXPECTED

    def test_outside_a_git_repository(self, project, home, tmp_path):
        r = agent_grep(project, home, ceiling=tmp_path)
        assert r.returncode == 0, r.stderr
        assert set(r.stdout.splitlines()) == self.EXPECTED

    def test_no_match_exits_1(self, project, home, tmp_path):
        r = agent_grep(project, home, identifier=ABSENT, ceiling=tmp_path)
        assert (r.returncode, r.stdout) == (1, "")

    def test_a_git_error_is_not_read_as_no_match(self, home, tmp_path):
        """The pipe into cut must not hide git's own exit status: a failed
        search exits neither 0 nor 1."""
        r = agent_grep(tmp_path / "no such project", home, ceiling=tmp_path)
        assert r.returncode not in (0, 1), (r.returncode, r.stderr)
        assert r.stdout == ""

    def test_a_long_line_is_cut_and_other_matches_survive(self, project, home, tmp_path):
        """A match inside a minified file prints at most 300 bytes, so it
        cannot crowd the other matches out of the agent's output limit."""
        filler = "var a=1;" * 25000  # about 200 KB on one line
        (project / "dist").mkdir()
        (project / "dist" / "bundle.min.js").write_text(f"{filler}{IDENTIFIER}{filler}\n")
        r = agent_grep(project, home, ceiling=tmp_path)
        assert r.returncode == 0, r.stderr
        lines = r.stdout.splitlines()
        assert all(len(line.encode()) <= 300 for line in lines), [len(line) for line in lines]
        assert self.EXPECTED <= set(lines)
        assert [line for line in lines if line.startswith("dist/bundle.min.js:1:")]

    def test_an_enclosing_repository_applies_its_ignore_rules(self, project, home, tmp_path):
        """What the agent's prose states: the ignore rules of a git repository
        that starts above the project directory apply too, so a home directory
        kept as a repository that ignores `*` hides the whole project, and a
        repository root .gitignore can hide part of a project inside it."""
        text = " ".join(AGENT.read_text().split())
        assert ("the ignore rules (`.gitignore` files and `.git/info/exclude`) of the project "
                "and of the git repository holding it exclude, even when that repository starts "
                "above the project directory") in text
        env = base_env(home, home.parent / "tmp")
        holder = project.parent
        git(holder, env, "init", "-q")
        (holder / ".gitignore").write_text("*\n!.bashrc\n")
        r = agent_grep(project, home, ceiling=tmp_path.parent)
        assert (r.returncode, r.stdout) == (1, ""), r.stderr
        # The prompt never searches ignored files; when the search finds
        # nothing it checks for a repository above the project instead.
        assert "Never search ignored files." in text
        checks = re.findall(r'`(git -C "<project-dir>" rev-parse --show-toplevel)`', AGENT.read_text())
        assert len(checks) == 1, checks
        top = subprocess.run(["bash", "-c", checks[0].replace('"<project-dir>"', '"$1"'), "_", str(project)],
                             env=dict(env, GIT_CEILING_DIRECTORIES=str(tmp_path.parent)),
                             capture_output=True, text=True, timeout=30)
        assert top.returncode == 0, top.stderr
        assert top.stdout.strip() == str(holder.resolve()) != str(project.resolve())
        (holder / ".gitignore").write_text(f"{project.name}/notes/\n")
        r = agent_grep(project, home, ceiling=tmp_path.parent)
        assert r.returncode == 0, r.stderr
        assert set(r.stdout.splitlines()) == {f"src/app.cfg:1:{IDENTIFIER} = on"}

    def test_single_quote_rule_survives_an_apostrophe(self, project, home, tmp_path):
        """An identifier holding a ' still searches as one fixed string when
        written the prompt's way ('it'\''s')."""
        (project / "src" / "quote.cfg").write_text("set placeholder's-flag on\n")
        r = agent_grep(project, home, identifier="placeholder's-flag", ceiling=tmp_path, quoted=True)
        assert r.returncode == 0, r.stderr
        assert r.stdout.splitlines() == ["src/quote.cfg:1:set placeholder's-flag on"]

    def test_one_command_matches_any_of_its_identifiers(self, project, home, tmp_path):
        r = agent_grep(project, home, second="--legacy-flag", ceiling=tmp_path)
        assert r.returncode == 0, r.stderr
        assert set(r.stdout.splitlines()) == self.EXPECTED | {"scripts/run.sh:1:placeholder-tool --legacy-flag on"}

    @pytest.mark.parametrize("in_repo", [True, False], ids=["git-repo", "no-repo"])
    def test_the_global_excludes_file_is_not_applied(self, project, home, tmp_path, in_repo):
        """The user's global ignore rules do not apply: a global excludes file
        (here git's default one under the fake $HOME) listing a project's
        local settings file must not hide it from the search, while the
        project's .gitignore and .git/info/exclude still apply."""
        (home / ".config" / "git").mkdir(parents=True)
        (home / ".config" / "git" / "ignore").write_text("**/.claude/settings.local.json\n")
        (project / ".claude").mkdir()
        (project / ".claude" / "settings.local.json").write_text(f'{{"{IDENTIFIER}": true}}\n')
        (project / "private.txt").write_text(f"{IDENTIFIER}\n")
        if in_repo:
            git(project, base_env(home, home.parent / "tmp"), "init", "-q")
            (project / ".git" / "info" / "exclude").write_text("private.txt\n")
        else:
            (project / ".gitignore").write_text("build/\nprivate.txt\n")
        r = agent_grep(project, home, ceiling=None if in_repo else tmp_path)
        assert r.returncode == 0, r.stderr
        assert set(r.stdout.splitlines()) == self.EXPECTED | {
            f'.claude/settings.local.json:1:{{"{IDENTIFIER}": true}}'}

    @pytest.mark.parametrize("identifier, expected", [
        ("--legacy-flag", {"scripts/run.sh:1:placeholder-tool --legacy-flag on"}),  # an option without -e
        ("sprocket.v2", set()),  # a regex matching sprocketXv2 without -F
    ])
    def test_identifier_is_a_fixed_string(self, project, home, tmp_path, identifier, expected):
        r = agent_grep(project, home, identifier=identifier, ceiling=tmp_path)
        assert (r.returncode, set(r.stdout.splitlines())) == (0 if expected else 1, expected), r.stderr


class TestSkillWiring:
    def test_skill_hands_the_diff_file_to_the_shipped_agent(self):
        text = SKILL.read_text()
        assert text.startswith("---\nname: claude-docs-upgrade\n")
        assert "`claude-docs:migration-guide`" in text
        # The agent's summary line reports the diff counts, which the skill hands over.
        assert "the counts line from Step 3" in " ".join(text.split())
        assert "the numbers of pages the file lists as added, changed, and removed" in " ".join(
            AGENT.read_text().split())
        assert AGENT.exists()
        assert 'rm -f "<diff-file>"' in text  # the skill, not the agent, removes the file

    def test_skill_and_agent_agree_every_item_keeps_its_edit(self):
        skill = " ".join(SKILL.read_text().split())
        agent = " ".join(AGENT.read_text().split())
        assert "every item keeps its suggested edit" in skill
        assert "never drop an item's suggested edit" in agent
        assert "without one" not in skill

    def test_a_bare_window_stops(self):
        assert "tell the user to write `--since` before it and stop" in " ".join(SKILL.read_text().split())

    def test_project_directory_rules(self):
        """A named `~` path is rewritten and a missing directory stops the check."""
        for path in (SKILL, AGENT):
            assert "exactly `~` or starts with `~/`" in " ".join(path.read_text().split()), path.name
        assert '[ -d "<project-dir>" ]' in SKILL.read_text()
