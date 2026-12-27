"""Behaviour of plugin/scripts/project-search.sh, the upgrade check's only way
into a user's project.

It must search what git would show (untracked files included, ignored ones
left out) when the project sits in a git repository, skip node_modules and
.git everywhere, print paths relative to the project, and treat the terms as
fixed text. The upgrade skill tells users the checker reads only the lines its
search finds, so what this script leaves out never reaches the model.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent.parent / "plugin" / "scripts" / "project-search.sh"

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="requires git")


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def search(project, *args):
    r = subprocess.run(["bash", str(SCRIPT), str(project), *args], capture_output=True, text=True,
                       timeout=30, stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout.splitlines()


@pytest.fixture
def repo(tmp_path):
    """A project folder inside a git repository whose ignore rules sit at the root."""
    root = tmp_path / "repo"
    proj = root / "app"
    put(root / ".gitignore", "secrets.local.json\nnode_modules/\n")
    put(proj / "settings.json", '{"oldKey": true}\n')
    put(proj / "untracked.yml", "model: old-model\n")
    put(proj / "secrets.local.json", '{"oldKey": "s3cret"}\n')
    put(proj / "node_modules" / "dep" / "x.json", '{"oldKey": 1}\n')
    put(root / "outside.txt", "oldKey\n")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", ".gitignore", "app/settings.json"], check=True)
    return proj


def test_in_git_it_searches_tracked_and_untracked_files_but_not_ignored_ones(repo):
    rc, lines = search(repo, "oldKey", "old-model")
    assert rc == 0
    assert lines == ['settings.json:1:{"oldKey": true}', "untracked.yml:1:model: old-model"]


def test_in_git_it_stays_inside_the_project_folder(repo):
    assert not any("outside" in l for l in search(repo, "oldKey")[1])


def test_list_shows_exactly_the_files_it_searches(repo):
    assert sorted(search(repo, "--list")[1]) == ["settings.json", "untracked.yml"]


def test_migration_field_family_search_needs_concrete_terms(repo):
    put(repo / "client.py", "print(response.delivery_health.last_error)\n")
    put(repo / "secrets.local.json", "delivery_health.last_success_at\n")
    found = (0, ["client.py:1:print(response.delivery_health.last_error)"])
    assert search(repo, "delivery_health.*") == (1, [])
    assert search(repo, "delivery_health.") == found
    assert search(repo, "delivery_health.last_error", "delivery_health.last_success_at") == found
    assert search(repo, "delivery_health.last_success_at") == (1, [])


def test_git_skips_tracked_and_untracked_symlinks_and_their_contents(repo):
    (repo / "shortcut.txt").symlink_to(repo.parent / "outside.txt")
    subprocess.run(["git", "-C", str(repo), "add", "shortcut.txt"], check=True)
    (repo / "another link").symlink_to("secrets.local.json")
    assert search(repo, "--list") == (0, ["settings.json", "untracked.yml"])
    assert search(repo, "oldKey") == (0, ['settings.json:1:{"oldKey": true}'])


def test_git_skips_indexed_paths_below_a_replaced_directory(repo):
    folder = repo / "project files"
    put(folder / "deeper" / "file.txt", "outside only\n")
    subprocess.run(["git", "-C", str(repo), "add", folder.name], check=True)
    moved = repo.parent / "elsewhere"
    folder.rename(moved)
    folder.symlink_to(moved, target_is_directory=True)
    assert search(repo, "outside only") == (1, [])
    assert search(repo, "--list") == (0, ["settings.json", "untracked.yml"])


def test_git_skips_deleted_and_nonregular_files(repo):
    put(repo / "fifo", "initial\n")
    subprocess.run(["git", "-C", str(repo), "add", "fifo"], check=True)
    (repo / "fifo").unlink()
    os.mkfifo(repo / "fifo")
    (repo / "settings.json").unlink()
    assert search(repo, "--list") == (0, ["untracked.yml"])


def test_git_preserves_unusual_names_across_the_candidate_filter(repo):
    name = "a\tb 'quoted' \\ glob[*] "
    put(repo / "dir with spaces" / name, "match here\n")
    assert search(repo, "match here") == (0, [f"dir with spaces/{name}:1:match here"])
    assert f"dir with spaces/{name}" in search(repo, "--list")[1]


def test_cdpath_cannot_redirect_a_relative_project(repo, tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    put(elsewhere / "app" / "decoy.txt", "wrong project\n")
    monkeypatch.chdir(repo.parent)
    monkeypatch.setenv("CDPATH", str(elsewhere))
    assert search("app", "wrong project") == (1, [])
    assert search("app", "--list") == (0, ["settings.json", "untracked.yml"])


def test_exported_git_paths_cannot_change_the_project_ignore_rules(repo, tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    subprocess.run(["git", "init", "-q", str(elsewhere)], check=True)
    monkeypatch.setenv("GIT_DIR", str(elsewhere / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(elsewhere))
    monkeypatch.setenv("GIT_INDEX_FILE", str(elsewhere / ".git" / "index"))
    assert search(repo, "--list") == (0, ["settings.json", "untracked.yml"])
    assert search(repo, "oldKey") == (0, ['settings.json:1:{"oldKey": true}'])


def test_outside_git_it_skips_node_modules_and_dot_git(tmp_path):
    put(tmp_path / "a.txt", "oldKey here\n")
    put(tmp_path / "node_modules" / "b.txt", "oldKey\n")
    put(tmp_path / ".git" / "c.txt", "oldKey\n")
    assert search(tmp_path, "oldKey") == (0, ["a.txt:1:oldKey here"])


def test_no_match_exits_1_and_an_empty_project_does_not_wait_on_stdin(tmp_path):
    put(tmp_path / "a.txt", "nothing\n")
    assert search(tmp_path, "oldKey") == (1, [])
    empty = tmp_path / "empty"
    empty.mkdir()
    assert search(empty, "oldKey") == (1, [])


@pytest.mark.parametrize("args", [[], ["only-dir-no-term"], ["", ""]])
def test_usage_errors_exit_2(tmp_path, args):
    rc, _ = search(tmp_path, *args[1:]) if args == ["only-dir-no-term"] else search(tmp_path, *args)
    assert rc == 2


def test_a_missing_folder_exits_2(tmp_path):
    assert search(tmp_path / "absent", "x")[0] == 2


def test_terms_are_fixed_text_and_never_run(tmp_path):
    canary = tmp_path / "ran"
    put(tmp_path / "a.txt", "price $(touch x) and a.b\n")
    rc, lines = search(tmp_path, f"$(touch {canary})", "a.b", "--help")
    assert not canary.exists()
    assert rc == 0 and lines == ["a.txt:1:price $(touch x) and a.b"]
    # "a.b" is not a regex: "axb" must not match.
    put(tmp_path / "b.txt", "axb\n")
    assert all(not l.startswith("b.txt") for l in search(tmp_path, "a.b")[1])


def test_long_lines_are_cut(tmp_path):
    put(tmp_path / "a.txt", "oldKey " + "x" * 1000 + "\n")
    line = search(tmp_path, "oldKey")[1][0]
    assert line.startswith("a.txt:1:oldKey") and len(line) == len("a.txt:1:") + 200


def test_long_nested_path_keeps_full_path_and_line_number(tmp_path):
    deep = Path(*("segment_" + str(i).zfill(2) + "_padding" for i in range(16))) / "config.json"
    assert len(str(deep)) > 260
    put(tmp_path / deep, "oldKey " + "y" * 500 + "\n")
    rc, lines = search(tmp_path, "oldKey")
    assert rc == 0 and len(lines) == 1
    prefix = f"{deep}:1:"
    assert lines[0].startswith(prefix + "oldKey ")
    assert len(lines[0]) == len(prefix) + 200


@pytest.mark.parametrize("partial", [False, True])
def test_incomplete_search_is_never_an_empty_or_successful_search(repo, tmp_path, monkeypatch, partial):
    """A late failure can leave plausible filenames or results on stdout."""
    tools = tmp_path / "tools"
    tools.mkdir()
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    for command in ("sort", "grep"):
        real = shutil.which(command)
        stub = tools / command
        # Preserve Git environment discovery. Fail only the search pipeline.
        stub.write_text(
            f'#!/bin/sh\nif [ "$1" = "-v" ]; then exec "{real}" "$@"; fi\n'
            + (f'"{real}" "$@"\n' if partial else "") + "exit 2\n"
        )
        stub.chmod(0o755)
        for term in ("oldKey", "absent"):
            assert search(repo, term) == (2, [])
        if command == "sort":
            assert search(repo, "--list") == (2, [])
        stub.unlink()


@pytest.mark.parametrize("mode", ["config", "marker", "worktree"])
def test_unknown_git_state_cannot_expose_ignored_paths(repo, tmp_path, monkeypatch, mode):
    """Only a genuine non-repository may fall back to filesystem enumeration."""
    if mode == "config":
        broken = tmp_path / "bad-config"
        broken.write_text("[invalid\n")
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(broken))
    elif mode == "marker":
        # A corrupt .git directory can yield the same diagnostic as no repository.
        (repo.parent / ".git" / "HEAD").unlink()
    else:
        repo = repo.parent / ".git"
        put(repo / "private", "oldKey\n")
    for arg in ("--list", "oldKey", "absent"):
        assert search(repo, arg) == (2, [])


def test_successful_git_listing_with_a_warning_is_not_safe_to_search(repo, tmp_path, monkeypatch):
    """An unreadable ignore file can leave a zero status and unfiltered paths."""
    tools = tmp_path / "tools"
    tools.mkdir()
    searched = tmp_path / "searched"
    git = tools / "git"
    git.write_text(
        '#!/bin/sh\nif [ "$1" = ls-files ]; then\n'
        "    printf 'settings.json\\0secrets.local.json\\0'\n"
        "    echo 'warning: unable to access .gitignore' >&2\n"
        '    exit 0\nfi\n'
        f'exec "{shutil.which("git")}" "$@"\n'
    )
    grep = tools / "grep"
    grep.write_text(
        f'#!/bin/sh\nif [ "$1" = -n ]; then touch "{searched}"; fi\n'
        f'exec "{shutil.which("grep")}" "$@"\n'
    )
    git.chmod(0o755)
    grep.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    for arg in ("--list", "oldKey", "absent"):
        assert search(repo, arg) == (2, [])
        assert not searched.exists()
