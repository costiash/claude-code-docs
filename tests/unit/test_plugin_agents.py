"""Contract tests for the plugin's shipped subagents (plugin/agents/*.md).

Every agent must parse as YAML frontmatter + markdown body, use only the
frontmatter fields Claude Code supports for plugin agents, pin the model the
maintainer chose, and carry the docs-access, citation, and locality contract
that makes its answers grounded in the live documentation.
"""

import json
import re
from pathlib import Path

import pytest
import yaml

PLUGIN_DIR = Path(__file__).parent.parent.parent / "plugin"
AGENTS_DIR = PLUGIN_DIR / "agents"
SKILLS_DIR = PLUGIN_DIR / "skills"
PLUGIN_JSON = PLUGIN_DIR / ".claude-plugin" / "plugin.json"
CLAUDE_DOCS_SKILL = SKILLS_DIR / "claude-docs" / "SKILL.md"
UNLOCK_SKILL = SKILLS_DIR / "claude-docs-unlock" / "SKILL.md"

ALLOWED_FIELDS = {
    "name", "description", "model", "effort", "maxTurns", "tools", "disallowedTools",
    "skills", "memory", "background", "omitClaudeMd", "isolation",
}
FORBIDDEN_FIELDS = {"hooks", "mcpServers", "permissionMode"}
PINNED_MODEL = "opus"

# The docs-access primitives every agent must name (spec 0.2).
PRIMITIVES = [
    "plugin/skills/claude-docs/scripts/content-search.sh",
    "plugin/skills/claude-docs/scripts/fuzzy-search.sh",
    "plugin/scripts/fetch-docs.sh get",
    "plugin/scripts/manifest-diff.sh",
    "paths_manifest.json",
]
LOCALITY_SENTENCE = "You run locally."
SOURCES_HEADING = "## Sources"

# Per-agent contract phrases. The set of rows must equal the set of shipped
# agents: a new agent without a row, or a row whose agent was removed, fails
# test_every_agent_is_registered.
REQUIRED_PHRASES = {
    "docs-researcher": [
        "What the docs don't say",
        "3 to 15 pages",
        "both hosts",
    ],
    "config-auditor": [
        # The five report categories, named exactly, as report headings.
        "### Invalid",
        "### Deprecated/superseded",
        "### Security",
        "### Missing recommended",
        "### Fine",
        "This section is never empty",
        "file:path",
        "```diff",
        "You never apply edits.",
        "must not change any of the user's files through Bash",
        "`<redacted>`",
        "If the list is empty",
        "If the caller gave no path list at all",
        "If the caller names a focus area",
        "## Findings",
        "## Not covered by the docs",
    ],
    "feature-scout": [
        # The item cap, the item shape, and the per-item citation contract.
        "List at most 7 items",
        "seven is a limit",
        "by hand → Claude Code has",
        "Every item cites the page that documents its feature.",
        "never an item",
        "## Already using well",
        "of the user's files through Bash, PowerShell, or any other tool",
        "own docs clone under `~/.claude-code-docs/` and its docs cache",
        "`<redacted>`",
        "never run it",
    ],
    "migration-guide": [
        # The diff handoff, the grep-the-project step and what it skips, the
        # checklist shape, the nothing-affected rule, the word-limit order,
        # and the scope note.
        "slice it with `jq`",
        "If the caller handed you no diff file",
        "Read at most six `read` pages that",
        "step 2's limit of six left unread",
        "Grep the project for each identifier",
        "one `-e` per identifier",
        "`'\\''`",
        "If step 3 found no identifier, skip this step",
        "git -c core.excludesFile=/dev/null -C \"<project-dir>\" grep --no-index --exclude-standard",
        "`.gitignore`",
        "`.git/info/exclude`",
        "`node_modules`",
        "count a removal only when a page you read states it",
        "`file:line`",
        "## Checklist",
        "Nothing in this project is affected.",
        "If nothing is affected, say so",
        "## Changes considered",
        "were not searched",
        "each page's line under `## Changes considered` down to its citation",
        "never drop an item's suggested edit",
        "rev-parse --show-toplevel",
        "is never a checklist item",
        "of the user's files through Bash, PowerShell, or any other tool",
        "`<redacted>`",
        "Note: page-level diffs are out of scope.",
        "`.prev/`",
    ],
}

# Per-agent turn budget from the spec (§2.2-2.5). Same two-way rule as
# REQUIRED_PHRASES: every shipped agent needs a row and every row an agent.
MAX_TURNS = {
    "docs-researcher": 25,
    "config-auditor": 30,
    "feature-scout": 20,
    "migration-guide": 30,
}


def _agent_files():
    if not AGENTS_DIR.is_dir():
        return []
    return sorted(p for p in AGENTS_DIR.glob("*.md"))


def load_agent(path: Path):
    text = path.read_text()
    assert text.startswith("---\n"), f"{path.name}: no frontmatter"
    _, front, body = text.split("---\n", 2)
    meta = yaml.safe_load(front)
    assert isinstance(meta, dict), f"{path.name}: frontmatter is not a mapping"
    return meta, body


AGENTS = _agent_files()
_params = [pytest.param(p, id=p.stem) for p in AGENTS] or [
    pytest.param(None, id="none", marks=pytest.mark.skip(reason="no agents shipped yet"))
]


def test_agents_dir_is_scaffolded():
    assert AGENTS_DIR.is_dir()


def test_every_agent_is_registered():
    shipped = {p.stem for p in AGENTS}
    unregistered = shipped - set(REQUIRED_PHRASES)
    assert not unregistered, f"agents without a REQUIRED_PHRASES row: {unregistered}"
    orphaned = set(REQUIRED_PHRASES) - shipped
    assert not orphaned, f"REQUIRED_PHRASES rows without an agent file: {orphaned}"
    assert set(MAX_TURNS) == shipped, (
        f"MAX_TURNS rows {sorted(MAX_TURNS)} differ from shipped agents {sorted(shipped)}"
    )


@pytest.mark.parametrize("path", _params)
class TestAgentContract:
    def test_frontmatter_fields(self, path):
        meta, _ = load_agent(path)
        assert meta["name"] == path.stem
        assert meta.get("description", "").strip()
        assert meta.get("model") == PINNED_MODEL
        # Forbidden first, so a field Claude Code rejects for plugin agents gets
        # its own message; anything else outside the supported set fails next.
        assert not (set(meta) & FORBIDDEN_FIELDS), (
            f"unsupported for plugin agents: {set(meta) & FORBIDDEN_FIELDS}"
        )
        assert set(meta) <= ALLOWED_FIELDS, f"unknown fields: {set(meta) - ALLOWED_FIELDS}"
        # type() not isinstance(): bool is an int subclass and must not pass.
        assert type(meta.get("maxTurns")) is int and meta["maxTurns"] > 0
        assert meta["maxTurns"] == MAX_TURNS.get(path.stem), (
            f"{path.name}: maxTurns {meta['maxTurns']} != spec {MAX_TURNS.get(path.stem)}"
        )
        raw = meta.get("disallowedTools", "")
        # Comma-separated string is the documented form; a YAML list is tolerated.
        disallowed = {str(t).strip() for t in (raw if isinstance(raw, list) else str(raw).split(","))}
        assert {"Write", "Edit", "NotebookEdit"} <= disallowed
        # Without Agent in the list, an agent could spawn a nested subagent that
        # inherits every tool, Write and Edit included.
        assert "Agent" in disallowed, disallowed
        # A specifier entry such as Bash(rm *) removes the whole tool, and every
        # agent needs Bash for the docs primitives.
        assert "Bash" not in disallowed, disallowed
        assert not any("(" in t for t in disallowed), disallowed

    def test_docs_access_contract(self, path):
        _, body = load_agent(path)
        for primitive in PRIMITIVES:
            assert primitive in body, f"{path.name} does not name {primitive}"
        assert "cache/" in body  # reads the local cache first
        assert "WebFetch" in body  # the never-WebFetch-a-manifest-page rule
        assert SOURCES_HEADING in body
        assert LOCALITY_SENTENCE in body
        assert "unverified" in body  # failure-honesty flag

    def test_agent_specific_phrases(self, path):
        _, body = load_agent(path)
        if path.stem not in REQUIRED_PHRASES:
            pytest.fail(f"{path.name} has no REQUIRED_PHRASES row")
        for phrase in REQUIRED_PHRASES[path.stem]:
            assert phrase in body, f"{path.name} lacks required phrase {phrase!r}"


class TestDelegationRule:
    """The claude-docs skill delegates multi-page work to docs-researcher."""

    @pytest.mark.skipif(
        not (AGENTS_DIR / "docs-researcher.md").exists(), reason="docs-researcher not shipped yet"
    )
    def test_skill_documents_the_heuristic(self):
        text = CLAUDE_DOCS_SKILL.read_text()
        section = text.split("## Delegation", 1)
        assert len(section) == 2, "claude-docs SKILL.md has no ## Delegation section"
        rule = section[1].split("\n## ", 1)[0]
        assert "claude-docs:docs-researcher" in rule
        for trigger in ("3 pages", "API", "comparison", "everything about"):
            assert trigger in rule, f"delegation rule lacks trigger {trigger!r}"


class TestConfigAuditorReport:
    """Where the config-auditor's report parts sit, not only that they exist."""

    @pytest.fixture()
    def body(self):
        # Loaded per test, not at class definition, so a malformed agent file
        # fails these tests instead of interrupting collection of the module.
        path = AGENTS_DIR / "config-auditor.md"
        assert path.exists(), "config-auditor.md missing"
        return load_agent(path)[1]

    @staticmethod
    def section(body, heading):
        start = body.index(f"\n{heading}\n")
        nxt = body.find("\n## ", start + len(heading) + 2)
        return body[start: nxt if nxt != -1 else len(body)]

    def test_categories_are_in_spec_order(self, body):
        order = ["### Invalid", "### Deprecated/superseded", "### Security", "### Missing recommended", "### Fine"]
        positions = [body.index(h) for h in order]
        assert positions == sorted(positions), dict(zip(order, positions))

    def test_output_section_lays_out_the_report(self, body):
        output = self.section(body, "## Output")
        parts = ("`## Findings`", "`## Not covered by the docs`", "`## Sources` last")
        for part in parts:
            assert part in output, part
        positions = [output.index(p) for p in parts]
        assert positions == sorted(positions), dict(zip(parts, positions))


class TestFeatureScoutReport:
    """Where the feature-scout's report parts sit, and that its item cap agrees
    everywhere the cap is stated."""

    @pytest.fixture()
    def agent(self):
        path = AGENTS_DIR / "feature-scout.md"
        assert path.exists(), "feature-scout.md missing"
        return load_agent(path)

    def test_output_section_lays_out_the_report(self, agent):
        output = _section(agent[1], "## Output")
        parts = (
            "`## Features that replace manual work`",
            "List at most 7 items",
            "`## Already using well`",
            "`## Sources` last",
        )
        for part in parts:
            assert part in output, part
        positions = [output.index(p) for p in parts]
        assert positions == sorted(positions), dict(zip(parts, positions))

    def test_item_cap_agrees_in_agent_and_skill(self, agent):
        meta, _ = agent
        assert "at most 7" in meta["description"], "agent description"
        assert UNLOCK_SKILL.exists(), "claude-docs-unlock SKILL.md missing"
        skill_meta, skill_body = load_agent(UNLOCK_SKILL)
        assert "at most 7" in skill_meta["description"], "skill description"
        assert "at most 7" in _section(skill_body, "## Step 4: Present the result"), "skill Step 4"


def _plugin_name():
    return json.loads(PLUGIN_JSON.read_text())["name"]


def _delegation_ref():
    # The namespace comes from plugin.json, so a rename cannot leave the regex
    # matching nothing. The lookbehind skips skill invocations such as
    # `/<plugin>:docs`; the optional prefix accepts the `@agent-<plugin>:<name>`
    # mention form. Names are captured in any case and compared exactly below:
    # the docs do not say scoped names match case-insensitively.
    return re.compile(r"(?<![/\w-])(?:@agent-)?" + re.escape(_plugin_name()) + r":([\w-]+)")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("the `{p}:feature-scout` subagent", ["feature-scout"]),
        ("@{p}:config-auditor", ["config-auditor"]),
        ("@agent-{p}:feature-scout", ["feature-scout"]),
        ("`{p}:Feature-Scout`", ["Feature-Scout"]),
        ("run `/{p}:docs sync`", []),
    ],
)
def test_delegation_ref_forms(text, expected):
    assert _delegation_ref().findall(text.format(p=_plugin_name())) == expected


def test_every_agent_a_skill_delegates_to_exists():
    """A skill that names `<plugin>:<agent>` hands work to that agent, so the
    agent must exist; and every shipped agent must be reached from a skill."""
    ref = _delegation_ref()
    shipped = {p.stem for p in AGENTS}
    named = {}
    for skill in sorted(SKILLS_DIR.glob("*/SKILL.md")):
        for agent in ref.findall(skill.read_text()):
            named.setdefault(agent, []).append(skill.parent.name)
    assert named, "no skill delegates to a plugin agent"
    for agent, skills in sorted(named.items()):
        # Set membership, not is_file(): a case-insensitive filesystem would
        # report Feature-Scout.md as present.
        assert agent in shipped, (
            f"{skills} delegate to {_plugin_name()}:{agent}, but no shipped agent "
            f"is named {agent!r} (shipped: {sorted(shipped)})"
        )
    unreached = shipped - set(named)
    assert not unreached, f"agents no skill delegates to: {sorted(unreached)}"


SHARED_SECTIONS = ("## Docs access", "## Citations", "## Locality")


def _section(body, heading):
    start = body.index(f"\n{heading}\n")
    nxt = body.find("\n## ", start + len(heading) + 2)
    return body[start: nxt if nxt != -1 else len(body)].strip()


@pytest.mark.skipif(len(AGENTS) < 2, reason="needs two agents to compare")
@pytest.mark.parametrize("heading", SHARED_SECTIONS)
def test_shared_contract_sections_are_identical(heading):
    """The common prompt contract (spec 2.1) is one block reused verbatim."""
    texts = {p.stem: _section(load_agent(p)[1], heading) for p in AGENTS}
    first = next(iter(texts.values()))
    differing = sorted(name for name, text in texts.items() if text != first)
    assert not differing, f"{heading} differs in {differing}"


@pytest.mark.skipif(len(AGENTS) < 2, reason="needs two agents to compare")
def test_failure_honesty_core_is_shared():
    """Agents may add to Failure honesty, but its first paragraph is shared."""
    firsts = {p.stem: _section(load_agent(p)[1], "## Failure honesty").split("\n\n")[1].strip()
              for p in AGENTS}
    first = next(iter(firsts.values()))
    differing = sorted(name for name, text in firsts.items() if text != first)
    assert not differing, f"Failure honesty core differs in {differing}"
