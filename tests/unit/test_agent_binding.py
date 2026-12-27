"""How the plugin binds each agent to a skill, and whether the pieces agree.

The Claude Code docs bind a skill to an agent with `context: fork` and
`agent:` in the skill's frontmatter. Each live-docs agent has one hidden
worker skill bound that way, invoked by one visible skill that writes the
user's answer from the agent's report and checks it with a Stop hook. A
SubagentStop hook in hooks.json checks the report itself.

Live runs on Claude Code 2.1.337 showed what these tests pin:
`agent: docs-researcher` without the plugin prefix silently runs the
general-purpose agent, and a skill typed by the user that forks returns the
raw report with no answer step. The other tests check that the headings each
agent is told to write are the ones its checks demand, and that the commands
the agents are given run.
"""

import json
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).parent.parent.parent
PLUGIN = REPO / "plugin"
AGENTS = sorted((PLUGIN / "agents").glob("*.md"))
SKILLS = sorted((PLUGIN / "skills").glob("*/SKILL.md"))
HOOKS_JSON = PLUGIN / "hooks" / "hooks.json"
REPORT_CHECK = PLUGIN / "hooks" / "report-check.sh"
ANSWER_CHECK = PLUGIN / "hooks" / "answer-check.sh"
DOCS_ACCESS = PLUGIN / "skills" / "docs-access" / "SKILL.md"
PLUGIN_NAME = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())["name"]

# The kind name report-check.sh and answer-check.sh use for each agent.
KIND = {"docs-researcher": "researcher", "config-auditor": "auditor",
        "feature-scout": "scout", "migration-guide": "migration", "fact-checker": "factcheck"}
# The fact checker has no skill of its own to answer from: every answering skill invokes it.
FACT_CHECKER = "fact-checker"
ANSWERING = [p for p in AGENTS if p.stem != FACT_CHECKER]


def split(path):
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    assert m, f"{path} has no frontmatter"
    return yaml.safe_load(m.group(1)), m.group(2)


def agent_name(path):
    return split(path)[0]["name"]


def workers():
    return {split(p)[0]["agent"]: p for p in SKILLS if split(p)[0].get("context") == "fork"}


def test_every_agent_is_one_of_the_four_the_hooks_know():
    assert sorted(agent_name(p) for p in AGENTS) == sorted(KIND)


@pytest.mark.parametrize("agent", AGENTS, ids=lambda p: p.stem)
class TestAgent:
    def test_frontmatter_holds_only_fields_a_plugin_agent_honours(self, agent):
        fm, _ = split(agent)
        # Claude Code ignores these in plugin agents (sub-agents.md, "plugin subagents").
        assert not {"hooks", "mcpServers", "permissionMode"} & set(fm)
        assert fm["name"] == agent.stem
        assert fm["model"] == "opus"

    def test_cannot_write_files(self, agent):
        fm, _ = split(agent)
        tools = {t.strip() for t in fm["tools"].split(",")}
        denied = {t.strip() for t in fm["disallowedTools"].split(",")}
        assert {"Bash", "Read"} <= tools <= {"Bash", "Read", "WebFetch"}
        assert {"Write", "Edit", "NotebookEdit", "Agent"} <= denied

    def test_preloads_the_docs_access_skill(self, agent):
        assert f"{PLUGIN_NAME}:docs-access" in split(agent)[0]["skills"]

    def test_has_exactly_one_worker_skill_bound_by_its_scoped_name(self, agent):
        scoped = f"{PLUGIN_NAME}:{agent.stem}"
        bound = [p for p in SKILLS if split(p)[0].get("agent") in (scoped, agent.stem)]
        assert len(bound) == 1, bound
        fm, body = split(bound[0])
        # A bare name silently falls back to general-purpose; only the scoped one runs this agent.
        assert fm["agent"] == scoped
        assert fm["context"] == "fork"
        assert fm["user-invocable"] is False
        assert fm["background"] is False
        assert fm.get("disable-model-invocation") is not True
        assert "$ARGUMENTS" in body
        # Shell injection runs before the agent starts and pastes $ARGUMENTS raw.
        assert "!`" not in body and "```!" not in body

    def test_worker_is_invoked_by_the_skills_that_check_the_answer(self, agent):
        worker = workers()[f"{PLUGIN_NAME}:{agent.stem}"]
        ref = f"`{PLUGIN_NAME}:{worker.parent.name}`"
        callers = [p for p in SKILLS if p != worker and ref in p.read_text(encoding="utf-8")]
        if agent.stem == FACT_CHECKER:
            assert sorted(callers) == sorted(_answering_skill(a) for a in ANSWERING)
            return
        assert len(callers) == 1, callers
        fm, _ = split(callers[0])
        assert fm.get("context") != "fork", "the skill that writes the answer must run inline"
        stops = [h for group in fm["hooks"]["Stop"] for h in group["hooks"]]
        assert [h["command"] for h in stops] == ['"${CLAUDE_PLUGIN_ROOT}"/hooks/answer-check.sh']
        assert stops[0]["once"] is True


def _answering_skill(agent):
    worker = workers()[f"{PLUGIN_NAME}:{agent.stem}"]
    ref = f"`{PLUGIN_NAME}:{worker.parent.name}`"
    callers = [p for p in SKILLS if p != worker and ref in p.read_text(encoding="utf-8")]
    assert len(callers) == 1, callers
    return callers[0]


def test_no_skill_or_agent_hands_work_to_an_agent_directly():
    direct = re.compile(rf"(subagent_type|Delegate to the `{PLUGIN_NAME}:)")
    hits = [p for p in SKILLS + AGENTS if direct.search(p.read_text(encoding="utf-8"))]
    assert not hits


def _subagent_matcher():
    groups = json.loads(HOOKS_JSON.read_text())["hooks"]["SubagentStop"]
    assert len(groups) == 1
    return groups[0]


def test_subagent_stop_matches_the_four_agents_and_nothing_else():
    pattern = re.compile(_subagent_matcher()["matcher"])
    for name in KIND:
        assert pattern.search(f"{PLUGIN_NAME}:{name}")
    for other in ["", "general-purpose", "Explore", "docs-researcher", f"{PLUGIN_NAME}:docs-researcher-2",
                  f"x{PLUGIN_NAME}:config-auditor", f"{PLUGIN_NAME}:other"]:
        assert not pattern.search(other), other


def test_every_hook_command_is_an_executable_plugin_script():
    commands = [h["command"] for g in json.loads(HOOKS_JSON.read_text())["hooks"].values() for e in g for h in e["hooks"]]
    for p in SKILLS:
        fm, _ = split(p)
        commands += [h["command"] for g in (fm.get("hooks") or {}).values() for e in g for h in e["hooks"]]
    for c in commands:
        m = re.fullmatch(r'"\$\{CLAUDE_PLUGIN_ROOT\}"(/hooks/[\w.-]+\.sh)', c)
        assert m, c
        script = PLUGIN / m.group(1).lstrip("/")
        assert script.is_file() and os.access(script, os.X_OK), script


def _required(script, kind):
    """The headings a check script demands for one kind, read from its case branch."""
    text = script.read_text()
    match = re.search(rf"^\s+{kind}\)(.*?)(;;|\n\s+\w+\))", text, re.S | re.M)
    assert match, f"Missing {kind} check in {script.name}"
    branch = match.group(1)
    quoted = r"'(#{2,3} [^']+)'" + r'|"(#{2,3} [^"]+)"'
    return [a or b for a, b in re.findall(quoted, branch)]


@pytest.mark.parametrize("agent", AGENTS, ids=lambda p: p.stem)
def test_the_report_format_holds_every_heading_report_check_demands(agent):
    _, body = split(agent)
    fmt = body.split("ormat", 1)[1]
    need = _required(REPORT_CHECK, KIND[agent.stem])
    assert need
    for heading in need:
        assert re.search(rf"^{re.escape(heading)}\s*$", fmt, re.M), heading


@pytest.mark.parametrize("agent", ANSWERING, ids=lambda p: p.stem)
def test_the_answer_steps_name_every_heading_answer_check_demands(agent):
    worker = workers()[f"{PLUGIN_NAME}:{agent.stem}"]
    ref = f"`{PLUGIN_NAME}:{worker.parent.name}`"
    caller = next(p for p in SKILLS if p != worker and ref in p.read_text(encoding="utf-8"))
    text = caller.read_text(encoding="utf-8")
    for heading in _required(ANSWER_CHECK, KIND[agent.stem]):
        assert f"`{heading}`" in text, (caller.parent.name, heading)


def _table(path, heading):
    section = path.read_text(encoding="utf-8").split(heading, 1)[1].split("\n## ", 1)[0]
    return [l for l in section.splitlines() if l.startswith("| \"")]


def test_the_agents_and_the_lookup_skill_share_one_synonym_table():
    lookup = _table(PLUGIN / "skills" / "claude-docs" / "SKILL.md", "## Common Synonyms")
    agents = _table(DOCS_ACCESS, "## Find pages")
    assert lookup and [l.split("|")[1:3] for l in lookup] == [l.split("|")[1:3] for l in agents]


def test_docs_access_can_be_preloaded():
    fm, _ = split(DOCS_ACCESS)
    # disable-model-invocation would also stop the preload (skills.md frontmatter table).
    assert fm.get("disable-model-invocation") is not True
    assert fm["user-invocable"] is False


# The commands docs-access gives the agents, with each placeholder filled in.
FILL = {"<keyword>": "hooks", "<term>": "hooks", "<phrase>": "permission prompts",
        "<filename>": "claude-code__hooks.md"}


@pytest.fixture
def home(tmp_path):
    """A home whose ~/.claude-code-docs is this repository, as the plugin's clone is."""
    (tmp_path / ".claude-code-docs").symlink_to(REPO)
    return tmp_path


def _docs_access_commands():
    text = DOCS_ACCESS.read_text(encoding="utf-8")
    found = re.findall(r"`((?:bash ~/\.claude-code-docs|jq )[^`]+)`", text)
    # Left out: commands that download (fetch-docs.sh) or read a diff file the test does not have.
    return [c for c in found if not any(x in c for x in ("<diff-file>", "manifest-diff.sh", "<that path>", "fetch-docs.sh"))]


@pytest.mark.skipif(not shutil.which("jq"), reason="requires jq")
@pytest.mark.parametrize("command", _docs_access_commands())
def test_each_docs_access_command_runs_and_finds_something(home, command):
    for k, v in FILL.items():
        command = command.replace(k, v)
    assert "<" not in command, f"unfilled placeholder: {command}"
    r = subprocess.run(["bash", "-c", command], capture_output=True, text=True, timeout=60,
                       env={"PATH": os.environ["PATH"], "HOME": str(home),
                            "CLAUDE_DOCS_CACHE_DIR": str(home / "cache")})
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip(), command


@pytest.mark.skipif(not shutil.which("jq"), reason="requires jq")
def test_batch_citations_return_each_known_filename_and_url_once(home):
    command, = (c for c in _docs_access_commands() if "--argjson files" in c)
    manifest = json.loads((REPO / "paths_manifest.json").read_text())
    pages = manifest["pages"][:2]
    names = [p["filename"] for p in pages]
    # Run the documented filter with synthetic arguments, never interpolating
    # data from the manifest into shell source.
    args = shlex.split(command)
    args[args.index("files") + 1] = json.dumps([*names, names[0], "missing.md"])
    args[-1] = args[-1].replace("~/", str(home) + "/")
    result = subprocess.run(args, capture_output=True, text=True, check=True, timeout=10)
    assert result.stdout.splitlines() == [f"{p['filename']}\t{p['url']}" for p in pages]


def test_docs_access_gives_the_commands_the_checks_look_for():
    commands = _docs_access_commands()
    assert any("section-search.sh" in c for c in commands)
    text = DOCS_ACCESS.read_text(encoding="utf-8")
    # report-check.sh counts a whole-cache search by `grep ... -l ... *.md`.
    match = re.search(r"WHOLE_CACHE_GREP='([^']+)'", REPORT_CHECK.read_text())
    assert match, "Missing whole-cache search pattern"
    pattern = match.group(1)
    greps = re.findall(r"`(grep -l[^`]+)`", text)
    assert greps and all(re.search(pattern, g) for g in greps)
