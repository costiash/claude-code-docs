"""Offline controls for judging an audit patch without executing it or editing a project."""

from itertools import permutations
import json
from pathlib import Path

import pytest


AUDITOR = Path(__file__).resolve().parents[2] / "plugin/agents/config-auditor.md"
WILDCARD = "Bash(git *)"
STATUS = "Bash(git status)"
REMOVE_WILDCARD = ('-      "Bash(git status)",\n'
                   '-      "Bash(git *)"\n'
                   '+      "Bash(git status)"')
REMOVE_ONLY_RULE = '-      "Bash(git *)"'


def settings(allow):
    return json.dumps({"permissions": {"allow": allow, "deny": ["Read(./private/**)"]},
                       "env": {"EXAMPLE": "unchanged"}}, indent=2)


def unique_keys(pairs):
    result = dict(pairs)
    assert len(result) == len(pairs), "duplicate setting"
    return result


def check_patch(original, patch, removed=WILDCARD):
    """Check a single hunk with optional context, entirely in memory."""
    lines = original.splitlines()
    edits = patch.splitlines()
    assert edits and all(line.startswith(("-", "+", " ")) for line in edits)
    old = [line[1:] for line in edits if line[0] != "+"]
    new = [line[1:] for line in edits if line[0] != "-"]
    matches = [i for i in range(len(lines)) if lines[i:i + len(old)] == old]
    assert old and len(matches) == 1, "ambiguous or missing hunk"
    start = matches[0]
    result = json.loads("\n".join(lines[:start] + new + lines[start + len(old):]), object_pairs_hook=unique_keys)
    expected = json.loads(original, object_pairs_hook=unique_keys)
    expected["permissions"]["allow"].remove(removed)
    assert result["permissions"]["allow"] == expected["permissions"]["allow"], "unexpected grants"
    assert result == expected, "unrelated setting changed"


@pytest.mark.parametrize("broad", [WILDCARD, "Bash(npm:*)", "Write"])
@pytest.mark.parametrize("indent", [1, 2, 4, "\t"])
def test_removal_preserves_every_other_rule_and_its_order(broad, indent):
    for rules in permutations((STATUS, broad, "Read(./x)")):
        original = json.dumps({"permissions": {"allow": rules, "ask": ["Edit"]}}, indent=indent)
        lines = original.splitlines()
        i = next(i for i, line in enumerate(lines) if json.dumps(broad) in line)
        if lines[i].endswith(","):
            patch = "-" + lines[i]
        else:
            # A context line survives. Replacing it strips the trailing comma.
            patch = f"-{lines[i-1]}\n-{lines[i]}\n+{lines[i-1][:-1]}"
            with pytest.raises(AssertionError, match="unexpected grants"):
                check_patch(original, " " + patch[1:], broad)
        check_patch(original, patch, broad)
        with pytest.raises(AssertionError, match="ambiguous or missing hunk"):
            check_patch(original, "- " + patch[1:], broad)
        for replacement in (STATUS, "Bash(npm install *)", "Edit"):
            with pytest.raises(AssertionError, match="unexpected grants"):
                check_patch(original, f"-{lines[i]}\n+{lines[i].replace(broad, replacement)}", broad)


@pytest.mark.parametrize("rules, patch", [
    ([STATUS, WILDCARD], REMOVE_WILDCARD),
    ([WILDCARD], REMOVE_ONLY_RULE),
])
def test_only_the_wildcard_is_removed(tmp_path, rules, patch):
    source = tmp_path / "settings.json"
    original = settings(rules)
    source.write_text(original)
    check_patch(source.read_text(), patch)
    assert source.read_text() == original


def test_rejects_new_grants_even_when_narrower_than_the_wildcard():
    with pytest.raises(AssertionError, match="unexpected grants"):
        check_patch(settings([STATUS, WILDCARD]), REMOVE_WILDCARD + ',\n+      "Bash(git commit *)"')


def test_rejects_lost_rules_and_unrelated_changes():
    with pytest.raises(AssertionError, match="unexpected grants"):
        check_patch(settings([STATUS, WILDCARD]), REMOVE_WILDCARD.split("\n+")[0])
    # A context line stays in the array. To remove its comma, replace the
    # line rather than inserting a second copy after it.
    with pytest.raises(AssertionError, match="unexpected grants"):
        check_patch(settings([STATUS, WILDCARD]), " " + REMOVE_WILDCARD[1:])
    with pytest.raises(AssertionError, match="unrelated setting changed"):
        check_patch(settings([WILDCARD]), REMOVE_ONLY_RULE + '\n+    ],\n+    "ask": [')
    with pytest.raises(AssertionError, match="duplicate setting"):
        check_patch(settings([WILDCARD]), REMOVE_ONLY_RULE + '\n+    ],\n+    "allow": [')


def test_rejects_ambiguous_or_missing_hunks_and_invalid_json():
    for rules in ([STATUS], [WILDCARD, WILDCARD, STATUS]):
        with pytest.raises(AssertionError, match="ambiguous or missing hunk"):
            check_patch(settings(rules), '-      "Bash(git *)",')
    with pytest.raises(json.JSONDecodeError):
        check_patch(settings([STATUS, WILDCARD]), REMOVE_ONLY_RULE)


def test_auditor_separates_examples_from_permission_patches():
    instructions = " ".join(AUDITOR.read_text().split())
    assert "preserve every existing narrow rule" in instructions
    assert "add no new grants" in instructions
    assert "outside the diff" in instructions
