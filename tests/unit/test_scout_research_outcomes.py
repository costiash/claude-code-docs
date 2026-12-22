"""Offline controls for the pilot. Never load or execute model answers.

Review the meaning of each option, version conditions and citations separately.
These fixtures check the command contract and the six requested names only.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

AGENTS = Path(__file__).resolve().parents[2] / "plugin/agents"
SDK_TABLE = """\
| Continue | continue_conversation | continue |
| Resume | resume | resume |
| Fork | fork_session | forkSession |
"""


def check_options(table):
    rows = [tuple(cell.strip() for cell in line.strip("|").split("|")) for line in table.splitlines()]
    assert len(rows) == 3
    for action, python, typescript in rows:
        assert python, f"missing Python option for {action}"
        assert typescript, f"missing TypeScript option for {action}"
    assert set(rows) == {
        ("Continue", "continue_conversation", "continue"),
        ("Resume", "resume", "resume"),
        ("Fork", "fork_session", "forkSession"),
    }


def test_research_checks_each_language_independently():
    check_options(SDK_TABLE)
    with pytest.raises(AssertionError, match="missing Python option for Fork"):
        check_options(SDK_TABLE.replace("fork_session", ""))
    instructions = " ".join((AGENTS / "docs-researcher.md").read_text().split())
    assert "check each option in each language's reference" in instructions


def test_research_keeps_example_combinations_distinct_from_requirements():
    # Check both ends of the handoff. Whether a particular heading overstates
    # the evidence still requires review against the source.
    report = " ".join((AGENTS / "docs-researcher.md").read_text().split())
    assert "A documented combination" in report
    skill = AGENTS.parent / "skills/claude-docs/SKILL.md"
    caller = " ".join(skill.read_text().split())
    assert "Check headings and table labels against the gaps" in caller
    assert "explicit requirement" in caller


# Both the fake CLI and the example below are fixed test code. Bash only sees a
# single jq binary on PATH, with no user configuration or executable CLI.
SCOUT_FIXTURE = r"""
claude() {
    printf '%s\0' "$@" > args
    printf '%s\n' "$FAKE_RESPONSE"
    return "$FAKE_STATUS"
}

: "${TICKET:?supply a nonempty ticket}"
response=$(claude -p "Classify this ticket as bug or feature: $TICKET" --output-format json \
    --json-schema '{"type":"object","properties":{"label":{"type":"string","enum":["bug","feature"]}},"required":["label"]}') ||
    { printf 'Classification failed\n' >&2; exit 1; }
jq -ers '
    if length != 1 or .[0].is_error then error("invalid response")
    else .[0].structured_output.label
        | if . == "bug" or . == "feature" then . else error("invalid label") end
    end
' <<< "$response"
"""
TICKET = "It's broken\n$(printf unexpected) *"


def run_scout(tmp_path, response, ticket=TICKET, status=0):
    bash, jq = shutil.which("bash"), shutil.which("jq")
    if not bash or not jq:
        pytest.skip("requires Bash and jq")
    (tmp_path / "jq").symlink_to(Path(jq).resolve())
    env = {"PATH": str(tmp_path), "FAKE_RESPONSE": response, "FAKE_STATUS": str(status)}
    if ticket is not None:
        env["TICKET"] = ticket
    return subprocess.run([bash, "--noprofile", "--norc", "-c", SCOUT_FIXTURE], env=env,
                          cwd=tmp_path, capture_output=True, text=True, timeout=10)


@pytest.mark.parametrize("label", ["bug", "feature"])
def test_scout_passes_the_ticket_literally_and_prints_one_validated_label(tmp_path, label):
    response = json.dumps({"structured_output": {"label": label}})
    result = run_scout(tmp_path, response)
    assert (result.returncode, result.stdout, result.stderr) == (0, label + "\n", "")
    args = (tmp_path / "args").read_bytes().decode().split("\0")
    assert args[:5] == ["-p", f"Classify this ticket as bug or feature: {TICKET}",
                        "--output-format", "json", "--json-schema"]
    assert args[6:] == [""]
    assert json.loads(args[5]) == {
        "type": "object", "required": ["label"],
        "properties": {"label": {"type": "string", "enum": ["bug", "feature"]}},
    }


@pytest.mark.parametrize("ticket", [None, ""])
def test_scout_requires_input_before_calling_the_cli(tmp_path, ticket):
    result = run_scout(tmp_path, "", ticket=ticket)
    assert result.returncode != 0 and not result.stdout and result.stderr
    assert not (tmp_path / "args").exists()


@pytest.mark.parametrize("status,response", [
    (1, '{"structured_output":{"label":"bug"}}'),
    (0, '{"is_error":true,"structured_output":{"label":"bug"}}'),
    (0, ''),
    (0, '   \n'),
    (0, '{"structured_output":{"label":"bug"}}\n{"structured_output":{"label":"feature"}}'),
    (0, 'invalid json'),
    (0, '{"result":{"label":"bug"}}'),
    (0, '{"structured_output":{}}'),
    (0, '{"structured_output":{"label":"other"}}'),
])
def test_scout_rejects_failed_calls_and_invalid_results(tmp_path, status, response):
    result = run_scout(tmp_path, response, status=status)
    assert result.returncode != 0 and not result.stdout and result.stderr


def test_scout_reads_the_schema_field_instead_of_the_free_text_result(tmp_path):
    response = '{"structured_output":{"label":"bug"},"result":{"label":"feature"}}'
    result = run_scout(tmp_path, response)
    assert (result.returncode, result.stdout) == (0, "bug\n")
    wrong = subprocess.run([str(tmp_path / "jq"), "-er", ".result.label"], input=response,
                           text=True, capture_output=True, check=True, timeout=10)
    assert wrong.stdout != result.stdout
    instructions = " ".join((AGENTS / "feature-scout.md").read_text().split())
    assert "nonempty input" in instructions
    assert "Reject error responses" in instructions
    assert "jq -ers" in instructions and "length != 1" in instructions
