"""Offline controls for the pilot. Never load or execute model answers.

Review the meaning of each option, version conditions and citations separately.
These fixtures check the command contract and the six requested names only.
"""
import itertools
import json
import re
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


def test_option_matrix_is_order_independent_and_rejects_each_wrong_cell():
    for order in itertools.permutations(SDK_TABLE.splitlines()):
        check_options("\n".join(order))
        for row, column in itertools.product(range(3), (2, 3)):
            wrong = list(order)
            cells = wrong[row].split("|")
            cells[column] = order[(row + 1) % 3].split("|")[column]
            wrong[row] = "|".join(cells)
            with pytest.raises(AssertionError):
                check_options("\n".join(wrong))


def test_research_keeps_example_combinations_distinct_from_requirements():
    # Check both ends of the handoff. Whether a particular heading overstates
    # the evidence still requires review against the source.
    report = " ".join((AGENTS / "docs-researcher.md").read_text().split())
    assert "A documented combination" in report
    skill = AGENTS.parent / "skills/claude-docs/SKILL.md"
    caller = " ".join(skill.read_text().split())
    assert "Check headings and table labels against the gaps" in caller
    assert "explicit requirement" in caller


# Fixed synthetic example. Only grep and jq are available on PATH.
# Use the actual single-result filter from the scout as data passed to jq,
# never as shell source. The fake CLI records both argv and text on stdin.
SCOUT_FIXTURE = r"""
claude() {
    printf '%s\0' "$@" > args
    IFS= read -r -d '' text || :
    printf '%s' "$text" > input
    printf '%s\n' "$FAKE_RESPONSE"
    return "$FAKE_STATUS"
}

command -v jq >/dev/null || { echo 'Missing jq' >&2; exit 1; }
[ -f "$TICKET" ] && [ -r "$TICKET" ] && [ -s "$TICKET" ] ||
    { echo 'Missing or empty ticket' >&2; exit 1; }
LC_ALL=C grep "$TEXT_PATTERN" < "$TICKET" >/dev/null ||
    { echo 'Missing ticket text' >&2; exit 2; }
response=$(claude -p "Classify the ticket on stdin as bug or feature" --output-format json \
    --json-schema '{"type":"object","properties":{"label":{"type":"string","enum":["bug","feature"]}},"required":["label"]}' < "$TICKET") ||
    { printf 'Classification failed\n' >&2; exit 1; }
jq -ers "$SINGLE_RESULT"' |
    if .is_error == false and (.structured_output.label == "bug" or .structured_output.label == "feature")
    then .structured_output.label else error("invalid response") end
' <<< "$response" 2>/dev/null || { echo 'Invalid response' >&2; exit 1; }
"""
TICKET = "It's broken\n$(printf unexpected) *\n\n"


def run_scout(tmp_path, response, ticket=TICKET, status=0, parser=True):
    bash, jq, grep = shutil.which("bash"), shutil.which("jq"), shutil.which("grep")
    if not bash or not jq or not grep:
        pytest.skip("requires Bash, jq and grep")
    tmp_path.mkdir(exist_ok=True)
    (tmp_path / "grep").symlink_to(Path(grep).resolve())
    if parser:
        (tmp_path / "jq").symlink_to(Path(jq).resolve())
    guide = (AGENTS / "feature-scout.md").read_text()
    single, = re.findall(r"`(if length == 1 [^`]+)`", guide)
    pattern, = re.findall(r"LC_ALL=C grep '([^']+)' <", guide)
    path = tmp_path / "ticket's contents.txt"
    env = {"PATH": str(tmp_path), "FAKE_RESPONSE": response, "FAKE_STATUS": str(status),
           "TICKET": str(path), "SINGLE_RESULT": single, "TEXT_PATTERN": pattern}
    if ticket is not None:
        path.write_text(ticket)
    return subprocess.run([bash, "--noprofile", "--norc", "-c", SCOUT_FIXTURE], env=env,
                          cwd=tmp_path, capture_output=True, text=True, timeout=10)


@pytest.mark.parametrize("label", ["bug", "feature"])
@pytest.mark.parametrize("ticket", [TICKET, "  --option $1 ' \\  ", "a\nb\n", "🛠\r\n"])
def test_scout_passes_the_ticket_literally_and_prints_one_validated_label(tmp_path, label, ticket):
    response = json.dumps({"is_error": False, "structured_output": {"label": label}})
    result = run_scout(tmp_path, response, ticket=ticket)
    assert (result.returncode, result.stdout, result.stderr) == (0, label + "\n", "")
    assert (tmp_path / "input").read_bytes() == ticket.encode()
    args = (tmp_path / "args").read_bytes().decode().split("\0")
    assert args[:5] == ["-p", "Classify the ticket on stdin as bug or feature",
                        "--output-format", "json", "--json-schema"]
    assert args[6:] == [""]
    assert json.loads(args[5]) == {
        "type": "object", "required": ["label"],
        "properties": {"label": {"type": "string", "enum": ["bug", "feature"]}},
    }


@pytest.mark.parametrize("ticket", [None, "", "\n", "\t  \r\n", " \v\f"])
def test_scout_requires_input_before_calling_the_cli(tmp_path, ticket):
    result = run_scout(tmp_path, "", ticket=ticket)
    assert result.returncode != 0 and not result.stdout and result.stderr
    assert not (tmp_path / "args").exists()


@pytest.mark.parametrize("status,response", [
    (1, '{"is_error":false,"structured_output":{"label":"bug"}}'),
    (0, '{"is_error":true,"structured_output":{"label":"bug"}}'),
    (0, ''),
    (0, '   \n'),
    (0, '{"is_error":false,"structured_output":{"label":"bug"}}\n{"is_error":false,"structured_output":{"label":"feature"}}'),
    (0, 'invalid json'),
    (0, '{"is_error":false,"result":{"label":"bug"}}'),
    (0, '{"is_error":false,"structured_output":{}}'),
    (0, '{"is_error":false,"structured_output":{"label":"other"}}'),
])
def test_scout_rejects_failed_calls_and_invalid_results(tmp_path, status, response):
    result = run_scout(tmp_path, response, status=status)
    assert result.returncode != 0 and not result.stdout and result.stderr


def test_only_explicit_success_with_one_allowed_label_passes(tmp_path):
    flags = [{}, *({"is_error": v} for v in (None, False, True, "false", 0))]
    labels = ("bug", "feature", None, "BUG", "bug\n", ["bug"], {"value": "bug"})
    for i, (flag, label) in enumerate(itertools.product(flags, labels)):
        response = json.dumps({**flag, "structured_output": {"label": label}})
        result = run_scout(tmp_path / str(i), response)
        if flag.get("is_error") is False and label in ("bug", "feature"):
            assert (result.returncode, result.stdout, result.stderr) == (0, label + "\n", "")
        else:
            assert result.returncode != 0 and not result.stdout
            assert result.stderr == "Invalid response\n"


def test_failure_stages_are_distinguishable_without_echoing_content(tmp_path):
    response = "private invalid output"
    for case, parser, status, diagnostic in (
        ("parser", False, 0, "Missing jq"),
        ("producer", True, 7, "Classification failed"),
        ("response", True, 0, "Invalid response"),
    ):
        result = run_scout(tmp_path / case, response, parser=parser, status=status)
        assert result.returncode != 0 and not result.stdout
        assert result.stderr == diagnostic + "\n"
    assert not (tmp_path / "parser" / "args").exists()


def test_scout_reads_the_schema_field_instead_of_the_free_text_result(tmp_path):
    response = '{"is_error":false,"structured_output":{"label":"bug"},"result":{"label":"feature"}}'
    result = run_scout(tmp_path, response)
    assert (result.returncode, result.stdout) == (0, "bug\n")
    wrong = subprocess.run([str(tmp_path / "jq"), "-er", ".result.label"], input=response,
                           text=True, capture_output=True, check=True, timeout=10)
    assert wrong.stdout != result.stdout
    instructions = " ".join((AGENTS / "feature-scout.md").read_text().split())
    assert "nonempty input" in instructions
    assert "Reject error responses" in instructions
    assert "jq -ers" in instructions and "length != 1" in instructions
