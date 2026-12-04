"""Contract tests for the plugin's shipped subagents (plugin/agents/*.md).

Every agent must parse as YAML frontmatter + markdown body, use only the
frontmatter fields Claude Code supports for plugin agents, pin the model the
maintainer chose, and carry the docs-access, citation, and locality contract
that makes its answers grounded in the live documentation.
"""

from pathlib import Path

import pytest
import yaml

AGENTS_DIR = Path(__file__).parent.parent.parent / "plugin" / "agents"
CLAUDE_DOCS_SKILL = (
    Path(__file__).parent.parent.parent / "plugin" / "skills" / "claude-docs" / "SKILL.md"
)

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
}

# Per-agent turn budget from the spec (§2.2-2.5). Same two-way rule as
# REQUIRED_PHRASES: every shipped agent needs a row and every row an agent.
MAX_TURNS = {
    "docs-researcher": 25,
    "config-auditor": 30,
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
