"""B6: manifest-diff.sh against a synthetic 2-commit repo (offline)."""

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

_NOW = datetime.now(timezone.utc)
# Explicit +0000 offset — without it git reads the timestamp as local time and skews the window.
OLD_DATE = (_NOW - timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%S+0000")   # before any window
RECENT_DATE = (_NOW - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%S+0000")  # within 1h/7d

DIFF = Path(__file__).parent.parent.parent / "plugin" / "scripts" / "manifest-diff.sh"

pytestmark = pytest.mark.skipif(
    not shutil.which("jq") or not shutil.which("git") or not shutil.which("bash"),
    reason="requires jq + git + bash",
)


def page(pid, sha, title=None, category="claude_code"):
    return {"id": pid, "filename": pid.replace("/", "__") + ".md",
            "url": f"https://code.claude.com/docs/en/{pid.split('/')[-1]}",
            "md_url": f"https://code.claude.com/docs/en/{pid.split('/')[-1]}.md",
            "title": title or pid, "category": category, "sha256": sha,
            "lastmod": None, "fetch_status": "ok"}


def git(repo, *args, date=None):
    env = os.environ.copy()
    env.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
    if date:
        env["GIT_AUTHOR_DATE"] = date
        env["GIT_COMMITTER_DATE"] = date
    subprocess.run(["git", *args], cwd=repo, env=env, check=True,
                   capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "clone"; r.mkdir()
    git(r, "init", "-q")
    manifest = r / "paths_manifest.json"

    # Commit 1 (10 days ago): pages A, B, C.
    v1 = {"schema_version": 2, "pages": [
        page("claude-code/a", "sha_a1", "Alpha"),
        page("claude-code/b", "sha_b1", "Bravo"),
        page("claude-code/c", "sha_c1", "Charlie"),
    ]}
    manifest.write_text(json.dumps(v1))
    git(r, "add", "-A")
    git(r, "commit", "-qm", "v1", date=OLD_DATE)

    # Commit 2 (now): A changed (sha), B removed, C same, D added.
    v2 = {"schema_version": 2, "pages": [
        page("claude-code/a", "sha_a2", "Alpha"),   # changed
        page("claude-code/c", "sha_c1", "Charlie"),  # unchanged
        page("claude-code/d", "sha_d1", "Delta"),    # added
    ]}
    manifest.write_text(json.dumps(v2))
    git(r, "add", "-A")
    git(r, "commit", "-qm", "v2", date=RECENT_DATE)
    return r


def run_diff(repo, *args, env=None):
    full_env = os.environ.copy()
    full_env["CLAUDE_DOCS_CLONE"] = str(repo)
    full_env.update(env or {})
    return subprocess.run([str(DIFF), *args], env=full_env, capture_output=True, text=True)


def test_json_diff_added_changed_removed(repo):
    r = run_diff(repo, "--since", "7d", "--json")
    assert r.returncode == 0, r.stderr
    d = json.loads(r.stdout)
    assert {p["id"] for p in d["added"]} == {"claude-code/d"}
    assert {p["id"] for p in d["changed"]} == {"claude-code/a"}
    assert {p["id"] for p in d["removed"]} == {"claude-code/b"}


def test_changed_keys_off_sha_not_lastmod(repo):
    # C is unchanged (same sha) -> must NOT appear in changed even though lastmod is null.
    r = run_diff(repo, "--since", "7d", "--json")
    d = json.loads(r.stdout)
    assert "claude-code/c" not in {p["id"] for p in d["changed"]}


def test_human_output_has_sections(repo):
    r = run_diff(repo, "--since", "7d")
    assert r.returncode == 0, r.stderr
    assert "=== Added (1) ===" in r.stdout
    assert "=== Changed (1) ===" in r.stdout
    assert "=== Removed (1) ===" in r.stdout
    assert "Delta" in r.stdout


def test_short_window_still_uses_prior_snapshot(repo):
    assert_v1_to_v2(run_diff(repo, "--since", "1h", "--json"))


def test_window_predating_complete_history_is_all_added(repo):
    r = run_diff(repo, "--since", "30d", "--json")
    assert r.returncode == 0 and r.stderr == ""
    assert json.loads(r.stdout) == {
        "added": json.loads((repo / "paths_manifest.json").read_text())["pages"],
        "changed": [], "removed": [],
    }


def assert_unavailable(repo):
    r = run_diff(repo, "--since", "7d", "--json")
    assert r.returncode != 0 and r.stdout == ""
    assert "manifest" in r.stderr.lower()


def test_no_git_history_is_not_an_empty_baseline(tmp_path):
    (tmp_path / "paths_manifest.json").write_text('{"schema_version":2,"pages":[]}')
    assert_unavailable(tmp_path)


@pytest.mark.parametrize("snapshot", [
    "", "{", "{}", '{"pages":null}', '{"pages":{}}', '{"pages":[{}]}',
    '{"pages":[]}', '{"pages":[{"id":"a","sha256":""}]}',
    '{"pages":[{"id":"a","sha256":"x"},{"id":"a","sha256":"y"}]}',
    '{"pages":[]} {"pages":[]}',
])
def test_corrupt_current_snapshot_never_reports_mass_removal(repo, snapshot):
    (repo / "paths_manifest.json").write_text(snapshot)
    assert_unavailable(repo)


@pytest.mark.parametrize("snapshot", [None, "{", '{"schema_version":2}'])
def test_missing_or_corrupt_comparison_snapshot_never_reports_mass_addition(repo, snapshot):
    manifest = repo / "paths_manifest.json"
    current = manifest.read_text()
    if snapshot is None:
        manifest.unlink()
    else:
        manifest.write_text(snapshot)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "bad baseline", date=OLD_DATE)
    manifest.write_text(current)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "restored", date=RECENT_DATE)
    assert_unavailable(repo)


def test_unavailable_current_manifest(repo):
    (repo / "paths_manifest.json").unlink()
    assert_unavailable(repo)


def test_explicit_empty_baseline_is_valid(repo):
    manifest = repo / "paths_manifest.json"
    current = manifest.read_text()
    manifest.write_text('{"schema_version":2,"pages":[]}')
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "empty", date=OLD_DATE)
    manifest.write_text(current)
    r = run_diff(repo, "--since", "7d", "--json")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["added"] == json.loads(current)["pages"]


def test_failed_fetch_with_null_hash_still_counts_as_an_index_entry(repo):
    manifest = repo / "paths_manifest.json"
    current = json.loads(manifest.read_text())
    current["pages"].append({**page("unavailable", None), "fetch_status": "failed"})
    manifest.write_text(json.dumps(current))
    r = run_diff(repo, "--since", "7d", "--json")
    assert r.returncode == 0, r.stderr
    assert [p["id"] for p in json.loads(r.stdout)["added"]] == ["claude-code/d", "unavailable"]


@pytest.mark.parametrize("value", ["$(touch S4)", "1d;touch S4", "-x", "--json", "", "a" * 5000, "7d\nrm"])
def test_unchecked_since_value_warns_but_still_returns_json(repo, value):
    """git reads almost any text as some date ("-x" as now), so a garbage window
    used to return a quiet, meaningless diff. It now names the value on stderr."""
    r = run_diff(repo, "--since", value, "--json")
    assert r.returncode == 0
    assert set(json.loads(r.stdout)) == {"added", "changed", "removed"}
    assert r.stderr.startswith("warning: --since '") and "git read it as" in r.stderr
    assert len(r.stderr.splitlines()) == 1
    assert not (repo / "S4").exists()


@pytest.mark.parametrize("value", ["7d", "24h", "30d", "2026-11-01", "2026-11-01T10:00:00+0200",
                                   "2 days ago", "1 week ago"])
def test_checked_since_forms_stay_quiet(repo, value):
    r = run_diff(repo, "--since", value, "--json")
    assert r.returncode == 0 and r.stderr == ""
    assert set(json.loads(r.stdout)) == {"added", "changed", "removed"}


def test_letters_before_d_are_not_read_as_days(repo):
    # "abcd" used to become "abc days ago"; it now goes to git as given, with a warning.
    r = run_diff(repo, "--since", "abcd", "--json")
    assert r.returncode == 0 and "warning: --since 'abcd'" in r.stderr


def shallow_clone(src, dest):
    # A plain path ignores --depth; a file:// URL honours it.
    git(dest.parent, "clone", "-q", "--depth", "1", f"file://{src}", str(dest))
    return dest


def is_shallow(repo):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "--is-shallow-repository"],
                          env=env, capture_output=True, text=True).stdout.strip() == "true"


def test_unreachable_shallow_history_is_not_an_empty_baseline(repo, tmp_path):
    docs = shallow_clone(repo, tmp_path / "docs")
    git(docs, "remote", "set-url", "origin", "file:///nonexistent/upstream")
    assert_unavailable(docs)
    assert is_shallow(docs)


def test_shallow_clone_with_an_available_baseline_works_offline(repo, tmp_path):
    docs = shallow_clone(repo, tmp_path / "docs")
    git(docs, "remote", "set-url", "origin", "file:///nonexistent/upstream")
    assert is_shallow(docs)
    # HEAD itself predates this window, so even a single commit suffices.
    r = run_diff(docs, "--since", "5 minutes ago", "--json")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"added": [], "changed": [], "removed": []}


def assert_v1_to_v2(r):
    assert r.returncode == 0, r.stderr
    d = json.loads(r.stdout)
    assert {p["id"] for p in d["added"]} == {"claude-code/d"}
    assert {p["id"] for p in d["changed"]} == {"claude-code/a"}
    assert {p["id"] for p in d["removed"]} == {"claude-code/b"}


@pytest.fixture
def other_repo(tmp_path):
    """A shallow clone of an unrelated repository that has no manifest."""
    up = tmp_path / "other-up"; up.mkdir()
    git(up, "init", "-q")
    for n in ("1", "2"):
        (up / "f").write_text(n)
        git(up, "add", "-A")
        git(up, "commit", "-qm", n)
    return shallow_clone(up, tmp_path / "other")


def test_exported_git_dir_does_not_redirect_the_diff(repo, other_repo, tmp_path):
    """With GIT_DIR exported, every git call went to that repository: the diff
    listed every page as added and the fetch deepened the wrong clone."""
    docs = shallow_clone(repo, tmp_path / "docs")
    assert is_shallow(docs) and is_shallow(other_repo)
    r = run_diff(docs, "--since", "7d", "--json", env={"GIT_DIR": str(other_repo / ".git")})
    assert_v1_to_v2(r)
    assert not is_shallow(docs)
    assert is_shallow(other_repo)


def test_git_config_from_the_environment_still_reaches_the_fetch(repo, tmp_path):
    """Guard: only repository locations are cleared. A url.insteadOf mirror set
    through GIT_CONFIG_COUNT still serves the fetch that deepens the clone."""
    docs = shallow_clone(repo, tmp_path / "docs")
    unreachable = "file:///nonexistent/upstream"
    git(docs, "remote", "set-url", "origin", unreachable)
    r = run_diff(docs, "--since", "7d", "--json", env={
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": f"url.file://{repo}.insteadOf",
        "GIT_CONFIG_VALUE_0": unreachable,
    })
    assert_v1_to_v2(r)
    assert not is_shallow(docs)


def test_repo_env_loop_matches_install_sh():
    install = DIFF.parent.parent.parent / "install.sh"
    loops = [next(line.strip() for line in path.read_text().splitlines() if "--local-env-vars" in line)
             for path in (DIFF, install)]
    assert loops[0] == loops[1], loops


def test_changelog_example_accounts_for_every_omitted_page():
    """Exercise the shipped jq filter, including both the per-group and overall caps."""
    skill = DIFF.parents[1] / "skills" / "claude-docs-changelog" / "SKILL.md"
    command = skill.read_text().split("```bash\n", 1)[1].split("\n```", 1)[0]
    program = command.split("--json | jq -r '", 1)[1].rsplit("'", 1)[0]
    diff = {"added": [], "changed": [], "removed": []}
    for i in range(8):
        diff["changed"].extend(page(f"{i}/{j}", "abc", category=str(i)) for j in range(7))
    diff["added"].append(page("a", "abc"))
    output = subprocess.run(["jq", "-r", program], input=json.dumps(diff),
                            check=True, capture_output=True, text=True).stdout
    rows = [line.split("\t") for line in output.splitlines()]
    samples = [r for r in rows if r[0] in diff]
    assert len(samples) == 30
    assert ["total", "added", "1"] in rows
    assert ["total", "removed", "0"] in rows
    assert ["total", "changed", "56"] in rows
    counts = [r for r in rows if r[0] == "count"]
    assert len(counts) == 9
    for _, kind, category, total, listed, omitted in counts:
        actual = [r for r in samples if r[:2] == [kind, category]]
        assert int(listed) == len(actual) <= 5
        assert int(omitted) == int(total) - len(actual)
    assert sum(int(r[-1]) for r in counts) == 27


def run_upgrade_step(repo, tmp_path, window, end=None):
    # Execute the skill verbatim. Its scripts live in the installed package,
    # while an override can point at a different checkout of the metadata.
    home = tmp_path / "home with spaces"
    home.mkdir()
    (home / ".claude-code-docs").symlink_to(DIFF.parents[2])
    skill = DIFF.parents[1] / "skills/claude-docs-upgrade/SKILL.md"
    step = skill.read_text().split("## Step 3:", 1)[1].split("## Step 4:", 1)[0]
    command = step.split("```bash\n", 1)[1].split("```", 1)[0].replace("<window>", window)
    if end is not None:
        command = command.replace("(now | floor)", str(int(end.timestamp())))
    result = subprocess.run(["bash", "-c", command], cwd=home, capture_output=True,
                            text=True, timeout=15, env=dict(os.environ, HOME=str(home),
                            CLAUDE_DOCS_CLONE=str(repo), TMPDIR=str(home)))
    lines = result.stdout.splitlines()
    diff = Path(lines[0])
    assert diff.is_file() and diff.parent == home
    assert len(lines) >= 2, result.stderr
    return result, step, lines, diff


@pytest.mark.parametrize("window,hours", [("7d", 168), ("24h", 24), ("30d", 720), ("1h", 1)])
@pytest.mark.parametrize("broken", [False, True])
def test_installed_upgrade_command_uses_one_window_and_the_requested_clone(repo, tmp_path, window, hours, broken):
    # Freeze the clock for 1h so the second commit lands exactly on the lower endpoint.
    commit_time = datetime.strptime(RECENT_DATE, "%Y-%m-%dT%H:%M:%S%z")
    if broken:
        (repo / "paths_manifest.json").write_text("{}")
    result, step, lines, diff = run_upgrade_step(
        repo, tmp_path, window, commit_time + timedelta(hours=1) if hours == 1 else None)
    start, end = lines[1].removeprefix("Window UTC: ").split(" to ")
    stamps = [datetime.strptime(t, "%Y-%m-%dT%H:%M:%SZ") for t in (start, end)]
    assert stamps[1] - stamps[0] == timedelta(hours=hours)
    if hours == 1:
        assert start == commit_time.strftime("%Y-%m-%dT%H:%M:%SZ")
    if broken:
        assert result.returncode != 0 and result.stderr and len(lines) == 2
        assert not diff.read_text()
    elif hours == 720:
        # This complete repository starts only ten days ago. The skill stops here.
        assert result.returncode == 0, result.stderr
        assert lines[2:] == ["added 3, changed 0, removed 0, manifest pages 3", "Snapshot UTC: unavailable"]
        assert "no usable earlier page set" in step
    else:
        assert result.returncode == 0, result.stderr
        assert lines[2:] == ["added 1, changed 1, removed 1, manifest pages 3", "Snapshot UTC: unavailable"]
        assert json.loads(diff.read_text())["added"][0]["id"] == "claude-code/d"
    assert 'rm -f "<diff-file>"' in step
    diff.unlink()


@pytest.mark.parametrize("stamp,expected", [
    ("2026-12-22T16:55:14Z", "2026-12-22T16:55:14Z (at window end)"),
    ("2026-12-19T00:22:23.200274Z", "2026-12-19T00:22:23Z (before window end)"),
    ("2026-12-10T00:00:00Z", "2026-12-10T00:00:00Z (before window start)"),
    ("2026-12-23T03:04:05Z", "2026-12-23T03:04:05Z (after window end)"),
    ("2026-02-31T00:00:00Z", "unavailable"),
    ("invalid\nnot a timestamp", "unavailable"),
    (None, "unavailable"),
])
def test_upgrade_reports_the_manifest_timestamp_separately_from_the_requested_window(repo, tmp_path, stamp, expected):
    manifest = repo / "paths_manifest.json"
    manifest.write_text(json.dumps(dict(json.loads(manifest.read_text()), generated_at=stamp)))
    end = datetime(2026, 12, 22, 16, 55, 14, tzinfo=timezone.utc)
    result, _, lines, _ = run_upgrade_step(repo, tmp_path, "7d", end)
    assert result.returncode == 0, result.stderr
    assert lines[1] == "Window UTC: 2026-12-15T16:55:14Z to 2026-12-22T16:55:14Z"
    assert lines[3:] == [f"Snapshot UTC: {expected}"]
