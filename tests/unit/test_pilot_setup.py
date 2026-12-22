"""Offline preparation must be repeatable, isolated and fail on changed inputs."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SETUP = ROOT / "evaluation/prepare.py"


def prepare(*args, script=SETUP, **env):
    return subprocess.run([sys.executable, str(script), *map(str, args)], capture_output=True,
                          text=True, timeout=30, env=dict(os.environ, **env))


def test_dry_run_matches_two_isolated_builds(tmp_path):
    lab = tmp_path / "lab"
    dry = prepare()
    (tmp_path / "git").mkdir()
    (tmp_path / "git/ignore").write_text(".claude/\n*.py\n")
    kept = prepare("--output", lab, XDG_CONFIG_HOME=str(tmp_path),
                   GIT_DIR=str(tmp_path / "foreign"), GIT_INDEX_FILE=str(tmp_path / "index"))
    assert dry.returncode == kept.returncode == 0, dry.stderr + kept.stderr
    assert dry.stdout == kept.stdout and "offline" in dry.stdout
    assert not (tmp_path / "foreign").exists() and not (tmp_path / "index").exists()
    trials = json.loads((lab / "trials.json").read_text())
    assert set(trials) == {f"{task}-{arm}" for task in ("upgrade", "research", "unlock", "audit")
                           for arm in ("full", "inline")}
    for task in ("upgrade", "research", "unlock", "audit"):
        assert trials[task + "-inline"] == trials[task + "-full"]
        for arm in ("inline", "full"):
            assert (lab / f"{task}-{arm}" / "demo").is_dir()
    project = lab / "upgrade-inline/demo"
    assert "telemetry-destinations-" in (project / "client.sh").read_text().splitlines()[2]
    assert subprocess.check_output(["git", "-C", project, "ls-files"], text=True).splitlines() == [
        ".gitignore", "client.sh", "legacy.py"]
    (project / "client.sh").write_text("edited")
    assert (lab / "upgrade-full/demo/client.sh").read_text() != "edited"
    assert prepare("--output", lab).returncode != 0
    assert (project / "client.sh").read_text() == "edited"


@pytest.mark.parametrize("source", ["prompts.json", "inline.md"])
def test_changed_inputs_stop_preparation(tmp_path, source):
    copy = tmp_path / "repo"
    shutil.copytree(ROOT / "evaluation", copy / "evaluation")
    (copy / "plugin").symlink_to(ROOT / "plugin", target_is_directory=True)
    with (copy / "evaluation" / source).open("a") as file:
        file.write("\n")
    result = prepare(script=copy / "evaluation/prepare.py")
    assert result.returncode != 0 and "digest" in result.stderr


def test_unrelated_history_cannot_score_the_historical_fixture(tmp_path):
    result = prepare("--live-inputs", tmp_path, tmp_path)
    assert result.returncode != 0 and ("window" in result.stderr or "manifest" in result.stderr)
