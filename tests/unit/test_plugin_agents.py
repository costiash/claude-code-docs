"""Contract tests for the plugin's shipped subagents (plugin/agents/*.md).

Every agent must parse as YAML frontmatter + markdown body, use only the
frontmatter fields Claude Code supports for plugin agents, pin the model the
maintainer chose, and carry the docs-access, citation, and locality contract
that makes its answers grounded in the live documentation.

The plugin-identity tests near the end pin the plugin name both manifests
carry, a marketplace entry description that cannot differ from plugin.json's,
the marketplace `renames` map that carries the old name's enabled setting over,
and the absence of the old namespace and install string from the text files
under plugin/, the five user-facing files, and the maintainer docs and CI
workflows listed below. The last tests pin that both manifest descriptions
mention the specialist agents, that the README's Specialist Agents section sits
directly above Interactive Courses and names every agent as live-docs:<name>,
and that one What You Get bullet, directly after the /docs skill bullet, names
every agent and links to that section.
"""

import json
import re
import shutil
import subprocess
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
# A live run guessed a home directory behind `~`, so each agent prints the
# cache's absolute path once and reads under it.
CACHE_PATH_LINE = """`printf '%s\\n' "${CLAUDE_DOCS_CACHE_DIR:-$HOME/.claude-code-docs/cache}"`"""
LONG_PAGE_RULES = (
    "`grep -n -e '<term>' \"<that path>/<filename>\"`",
    "`sed -n '<start>,<end>p' \"<that path>/<filename>\"`",
    "Read the whole section a claim rests on, not only the matching line.",
)
ABSENCE_CHECK = (
    'Before you write that the docs do not cover something, in any wording '
    '("no page I read mentions it", or "Not documented" in a table), that '
    'something is the only way to do a thing, or that there are exactly N '
    'ways, search the whole cache, not only the pages you read. Grep for '
    'the exact value (`grep -l -i -F -e \'<value>\' "<that path>"/*.md`) and '
    "for the mechanism's name near the words for what it would do (`grep -l "
    '-i -E -e \'<name>.{0,40}(<words>)|(<words>).{0,40}<name>\' "<that '
    'path>"/*.md`, with words such as `permission|approv|deny|block`), then '
    'read the matching sections, including any page a passage you read '
    "points to. Put each value in single quotes, writing a `'` inside one "
    "as `'\\''`, and escape regex characters in `<name>`. Exit status 2 is "
    'an error, not an empty result: fix the command and run it again. When '
    'the search finds a match, read it and correct the claim; make the '
    'claim only when the search finds nothing. If you cannot confirm a '
    'count this way, write "at least N ways". Do not swap the search for a '
    'softer wording such as "in the pages I read".'
)

# Per-agent contract phrases. The set of rows must equal the set of shipped
# agents: a new agent without a row, or a row whose agent was removed, fails
# test_every_agent_is_registered.
REQUIRED_PHRASES = {
    "docs-researcher": [
        "What the docs don't say",
        "3 to 15 pages",
        "both hosts",
        "Use Bash only for the docs primitives",
        "The docs primitives may update the plugin's own docs clone",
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
        "of the user's files through Bash, PowerShell, or any other tool",
        "own docs clone under `~/.claude-code-docs/` and its docs cache",
        "Never execute a hook command,",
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
        "own docs clone under `~/.claude-code-docs/` and its docs cache",
        "`<redacted>`",
        "Note: page-level diffs are out of scope.",
        "`.prev/`",
    ],
}

# Per-agent turn budget from the spec (§2.2-2.5). Same two-way rule as
# REQUIRED_PHRASES: every shipped agent needs a row and every row an agent.
# The only tools a plugin agent may use (see test_frontmatter_fields).
AGENT_TOOLS = {"Bash", "Read", "WebFetch"}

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
        # Forbidden first, so a field Claude Code ignores for plugin agents gets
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
        # An allowlist, not a growing denylist: the agents get exactly the tools
        # their prompts use (Bash for the docs scripts and their grep, Read to read,
        # WebFetch for the documented fallback), so MCP, skill, search,
        # messaging, scheduling, and worktree tools never reach them, whatever
        # names a given Claude Code version or environment adds.
        raw_tools = meta.get("tools", "")
        tools = {str(t).strip() for t in (raw_tools if isinstance(raw_tools, list) else str(raw_tools).split(","))}
        assert tools == AGENT_TOOLS, f"{path.name}: tools {sorted(tools)} != {sorted(AGENT_TOOLS)}"
        # A specifier entry such as Bash(rm *) removes the whole tool, and every
        # agent needs Bash for the docs primitives and WebFetch for the
        # fallback their prompts describe.
        assert "Bash" not in disallowed, disallowed
        assert "WebFetch" not in disallowed, disallowed
        assert not any("(" in t for t in disallowed), disallowed

    def test_docs_access_contract(self, path):
        _, body = load_agent(path)
        for primitive in PRIMITIVES:
            assert primitive in body, f"{path.name} does not name {primitive}"
        assert CACHE_PATH_LINE in body  # reads the local cache first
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
        assert "live-docs:docs-researcher" in rule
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


def _flat(text):
    return " ".join(text.split())


@pytest.mark.parametrize("path", _params)
class TestCacheReads:
    """A live run read another user's home after guessing the path behind `~`,
    so each agent prints the cache path first and reads long pages in parts."""

    def test_prints_the_cache_path_and_reads_no_tilde_path(self, path):
        _, body = load_agent(path)
        assert CACHE_PATH_LINE in body
        assert "Read `~/" not in body
        for rule in LONG_PAGE_RULES:
            assert rule in _flat(body), rule

    def test_absence_check_follows_the_shared_core(self, path):
        _, body = load_agent(path)
        paragraphs = _section(body, "## Failure honesty").split("\n\n")
        assert _flat(paragraphs[2]) == ABSENCE_CHECK

    def test_bash_rule_allows_the_cache_reads(self, path):
        _, body = load_agent(path)
        rule = next(p for p in body.split("\n\n") if "Use Bash only for" in p)
        for part in ("`grep -n`", "`grep -l -i`", "`sed -n`", "under the cache path"):
            assert part in _flat(rule), part


# Each skill that calls an agent: the section that relays its answer, and the
# report parts that section must keep.
RELAY_SECTIONS = {
    "claude-docs": ("## Delegation", ("`## What the docs don't say`", "`## Sources`")),
    "claude-docs-audit": ("## Step 4: Present the report", ("`## Findings`", "`## Sources`")),
    "claude-docs-unlock": ("## Step 4: Present the result", ("`## Already using well`", "`## Sources`")),
    "claude-docs-upgrade": ("## Step 5: Present the result", ("`## Checklist`", "`## Sources`")),
}


@pytest.mark.parametrize("skill", sorted(RELAY_SECTIONS))
def test_skill_relays_without_uncited_additions(skill):
    heading, parts = RELAY_SECTIONS[skill]
    section = _flat(_section((SKILLS_DIR / skill / "SKILL.md").read_text(), heading))
    assert "You may trim or reformat" in section
    assert "never add a claim the subagent did not cite" in section
    assert "as it is" not in section
    for part in parts:
        assert part in section, part
    if skill == "claude-docs":
        assert "do not add the answer you expect or a conclusion" in section
    else:
        assert "never change a finding's meaning" in section
        assert "marked as yours" in section


AUDIT_SKILL = SKILLS_DIR / "claude-docs-audit" / "SKILL.md"
MIGRATION_GUIDE = AGENTS_DIR / "migration-guide.md"


def _git(*args, cwd):
    env = {"PATH": "/usr/bin:/bin", "HOME": str(cwd), "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=30)


@pytest.mark.skipif(not shutil.which("git", path="/usr/bin:/bin"), reason="requires git")
class TestAuditTrackedStatus:
    """The audit skill marks which project paths git tracks, so the auditor
    does not call an ignored file committed."""

    def command(self):
        lines = re.findall(r'^(git -C "<project-dir>" ls-files -- .*)$', AUDIT_SKILL.read_text(), re.M)
        assert len(lines) == 1, lines
        assert lines[0].endswith('"<path-1>" "<path-2>"'), lines[0]
        return lines[0].replace('"<project-dir>"', '"$1"').replace('"<path-1>" "<path-2>"', '"${@:2}"')

    def run(self, project, *paths):
        return subprocess.run(["bash", "-c", self.command(), "_", str(project), *map(str, paths)],
                              env={"PATH": "/usr/bin:/bin", "HOME": str(project.parent), "GIT_CONFIG_NOSYSTEM": "1",
                                   "GIT_CEILING_DIRECTORIES": str(project.parent)},
                              capture_output=True, text=True, timeout=30)

    def test_tracked_and_untracked_paths(self, tmp_path):
        repo = tmp_path / "repo"
        (repo / ".claude" / "agents").mkdir(parents=True)
        for rel in (".claude/settings.json", ".claude/settings.local.json", ".claude/agents/a.md", "CLAUDE.md"):
            (repo / rel).write_text("{}\n")
        _git("init", "-q", cwd=repo)
        _git("add", ".claude/settings.json", cwd=repo)
        r = self.run(repo, repo / ".claude/settings.json", repo / ".claude/settings.local.json",
                     repo / ".claude/agents", repo / "CLAUDE.md")
        assert (r.returncode, r.stdout) == (0, ".claude/settings.json\n"), r.stderr

    def test_not_a_git_repository(self, tmp_path):
        project = tmp_path / "plain"
        project.mkdir()
        (project / "CLAUDE.md").write_text("x\n")
        r = self.run(project, project / "CLAUDE.md")
        assert r.returncode != 0 and "not a git repository" in r.stderr

    def test_this_repository_reports_its_ignored_claude_dir_untracked(self):
        if not (REPO_ROOT / ".git").exists():
            pytest.skip("not a git checkout")
        r = self.run(REPO_ROOT, REPO_ROOT / ".claude" / "settings.json", REPO_ROOT / "CLAUDE.md")
        assert (r.returncode, r.stdout) == (0, "CLAUDE.md\n"), r.stderr


class TestMigrationGuideSearch:
    """Every identifier the report lists is searched, and a gitignored
    `.claude/` folder is disclosed instead of read as nothing affected."""

    def test_every_listed_identifier_is_an_e_term(self):
        text = _flat(MIGRATION_GUIDE.read_text())
        assert "Every identifier you list under `## Changes considered` must be one of these `-e` terms." in text
        assert "`-e '\"agent\"'`" in text
        assert "even when its identifier is a common word such as `agent` or `model`" in text

    def test_discloses_a_gitignored_claude_folder(self):
        text = _flat(MIGRATION_GUIDE.read_text())
        assert "say that those files are gitignored and were not searched" in text

    @pytest.mark.skipif(not shutil.which("git", path="/usr/bin:/bin"), reason="requires git")
    def test_ignored_files_command(self, tmp_path):
        lines = re.findall(r'`(\[ -d "<project-dir>/\.claude" \] && git [^`]*ls-files --others --cached --ignored[^`]*)`',
                           MIGRATION_GUIDE.read_text())
        assert len(lines) == 1, lines
        cmd = lines[0].replace('"<project-dir>', '"$1')

        def run(project):
            return subprocess.run(["bash", "-c", cmd, "_", str(project)],
                                  env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1",
                                       "GIT_CEILING_DIRECTORIES": str(tmp_path)},
                                  capture_output=True, text=True, timeout=30)

        # A whole ignored folder, one ignored file beside a searched one, a
        # pattern on the folder's contents, a tracked file inside an ignored
        # folder, nothing ignored, and no repository.
        cases = {"folder": ".claude/\n", "one-file": ".claude/settings.local.json\n",
                 "contents": ".claude/*\n", "forced": ".claude/\n", "plain": None}
        for name, ignore in cases.items():
            project = tmp_path / name
            (project / ".claude").mkdir(parents=True)
            (project / ".claude" / "settings.json").write_text("{}")
            (project / ".claude" / "settings.local.json").write_text("{}")
            _git("init", "-q", cwd=project)
            if ignore:
                (project / ".gitignore").write_text(ignore)
        _git("add", "-f", ".claude/settings.json", cwd=tmp_path / "forced")
        assert set(run(tmp_path / "folder").stdout.split()) == {".claude/settings.json", ".claude/settings.local.json"}
        assert run(tmp_path / "one-file").stdout.split() == [".claude/settings.local.json"]
        assert set(run(tmp_path / "contents").stdout.split()) == {".claude/settings.json", ".claude/settings.local.json"}
        assert set(run(tmp_path / "forced").stdout.split()) == {".claude/settings.json", ".claude/settings.local.json"}
        plain = run(tmp_path / "plain")
        assert plain.returncode == 0 and plain.stdout == ""
        bare = tmp_path / "bare"
        (bare / ".claude").mkdir(parents=True)
        assert run(bare).returncode not in (0, 1)


# Plugin identity. Claude Code namespaces every skill and agent under the
# plugin name, and users type it in `/plugin install <name>@<marketplace>`.
# The name changed from `claude-docs` to `live-docs` in 3.0 because
# `claude plugin validate` rejects names that start with `claude-`.
REPO_ROOT = PLUGIN_DIR.parent
MARKETPLACE_JSON = REPO_ROOT / ".claude-plugin" / "marketplace.json"
PLUGIN_NAME = "live-docs"
OLD_PLUGIN_NAME = "claude-docs"
MARKETPLACE_NAME = "claude-code-docs"
INSTALL_STRING = f"{PLUGIN_NAME}@{MARKETPLACE_NAME}"
# The old install string, or the old namespace in front of a component
# (`claude-docs:<component>`, `/claude-docs:docs`). A namespace has no space
# after its colon, so prose such as "claude-docs: the lookup skill", which
# names the skill that keeps the name, does not match.
OLD_NAME_PATTERN = re.compile(
    rf"{re.escape(OLD_PLUGIN_NAME)}@|(?<![\w-])/?{re.escape(OLD_PLUGIN_NAME)}:(?=\S)"
)


@pytest.mark.parametrize("text,old", [
    ("call claude-docs:config-auditor", True),
    ("auto-namespaced `claude-docs:<name>`", True),
    ("every `claude-docs:*` agent", True),
    ("run /claude-docs:docs", True),
    ("/plugin install claude-docs@claude-code-docs", True),
    ("the claude-docs: lookup skill", False),
    ('"claude-docs": "live-docs"', False),
    ("the `claude-docs` skill and claude-docs-audit", False),
])
def test_old_name_pattern(text, old):
    assert bool(OLD_NAME_PATTERN.search(text)) is old
# Text files outside plugin/ that tell users how to install, call, or remove
# it. og-image.png also shows the install command, but these tests do not
# read images.
USER_FACING_FILES = ["README.md", "UNINSTALL.md", "install.sh", "uninstall.sh", "index.html"]
# Maintainer docs and CI workflows. They need not carry the install string,
# so only the old-name scan reads them.
MAINTAINER_FILES = ["CONTRIBUTING.md", "ARCHITECTURE.md", "CLAUDE.md"]
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"


def _marketplace():
    return json.loads(MARKETPLACE_JSON.read_text())


def _plugin_entry():
    entries = [e for e in _marketplace()["plugins"] if e.get("source") == "./plugin"]
    assert len(entries) == 1, f"expected one marketplace entry with source ./plugin, got {entries}"
    return entries[0]


def _files_scanned_for_old_name():
    files = sorted(p for p in PLUGIN_DIR.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    workflows = sorted(p for p in WORKFLOWS_DIR.glob("*.yml") if p.is_file())
    return (files + [REPO_ROOT / name for name in USER_FACING_FILES + MAINTAINER_FILES]
            + workflows)


def _resolve_rename(renames, old):
    # Follow `old` through every name that is itself renamed and return where
    # the chain ends. A cycle fails, the same rule `claude plugin validate`
    # applies, so a cyclic map cannot hang the test.
    seen, name = {old}, renames[old]
    while name in renames:
        assert name not in seen, f"renames.{old}: chain does not resolve (cycle)"
        seen.add(name)
        name = renames[name]
    return name


class TestPluginIdentity:
    def test_plugin_json_and_marketplace_entry_agree(self):
        assert _plugin_name() == PLUGIN_NAME
        assert _plugin_entry()["name"] == PLUGIN_NAME

    def test_marketplace_entry_description_cannot_differ(self):
        # plugin.json carries the description; an entry description, if
        # present, must equal plugin.json's.
        description = json.loads(PLUGIN_JSON.read_text())["description"]
        assert _plugin_entry().get("description", description) == description

    def test_marketplace_keeps_its_own_name(self):
        # Users type the marketplace name after `@`; only the plugin was renamed.
        assert _marketplace()["name"] == MARKETPLACE_NAME

    def test_renames_map_moves_the_old_name(self):
        # The map is append-only history: a later rename adds a second entry,
        # so only the end of the chain from the old name is pinned.
        renames = _marketplace().get("renames")
        assert isinstance(renames, dict), "marketplace.json has no top-level renames map"
        assert OLD_PLUGIN_NAME in renames, f"renames has no {OLD_PLUGIN_NAME!r} entry"
        assert _resolve_rename(renames, OLD_PLUGIN_NAME) == PLUGIN_NAME

    def test_every_rename_chain_resolves(self):
        # Each chain must end at a listed plugin or at null.
        renames = _marketplace()["renames"]
        listed = {e["name"] for e in _marketplace()["plugins"]}
        for old in renames:
            end = _resolve_rename(renames, old)
            assert end is None or end in listed, f"renames.{old}: chain does not resolve"

    @pytest.mark.parametrize("path", _files_scanned_for_old_name(),
                             ids=lambda p: str(p.relative_to(REPO_ROOT)))
    def test_no_old_namespace_or_install_string(self, path):
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            pytest.skip("not a text file")
        hits = [n for n, line in enumerate(text.splitlines(), 1) if OLD_NAME_PATTERN.search(line)]
        assert not hits, f"{path.name} still uses the old namespace or install string on lines {hits}"

    def test_scan_reaches_the_workflows(self):
        # The workflow glob must not pass the scan above by matching nothing.
        assert list(WORKFLOWS_DIR.glob("*.yml")), f"no workflows found under {WORKFLOWS_DIR}"

    @pytest.mark.parametrize("name", USER_FACING_FILES + ["plugin/skills/docs/SKILL.md"])
    def test_install_string_is_the_new_one(self, name):
        # Guards the scan above: it must not pass because the files went quiet.
        assert INSTALL_STRING in (REPO_ROOT / name).read_text(encoding="utf-8")


# Where users first hear about the agents: the README section and its
# What You Get bullet, and the plugin and marketplace descriptions (spec 2.6).
README = REPO_ROOT / "README.md"
AGENTS_HEADING = "## Specialist Agents"


def _agents_bullets():
    section = _section(README.read_text(encoding="utf-8"), "## What You Get")
    return [line for line in section.splitlines() if line.startswith("- **Specialist agents**")]


class TestSpecialistAgentsListing:
    def test_descriptions_mention_the_agents(self):
        assert "specialist agents" in json.loads(PLUGIN_JSON.read_text())["description"].lower()
        # Top-level or metadata.description: the wording is pinned, not where it sits.
        marketplace = _marketplace()
        description = marketplace.get("description") or marketplace.get("metadata", {}).get(
            "description", ""
        )
        assert "specialist agents" in description.lower()

    def test_readme_section_sits_directly_above_interactive_courses(self):
        lines = README.read_text(encoding="utf-8").splitlines()
        assert AGENTS_HEADING in lines, f"README has no {AGENTS_HEADING!r} heading"
        start = lines.index(AGENTS_HEADING) + 1
        following = [line for line in lines[start:] if line.startswith("## ")]
        assert following and following[0].startswith("## Interactive Courses"), (
            f"the heading after {AGENTS_HEADING!r} is {following[:1]}, not '## Interactive Courses'"
        )

    @pytest.mark.parametrize("path", _params)
    def test_readme_section_names_the_agent(self, path):
        section = _section(README.read_text(encoding="utf-8"), AGENTS_HEADING)
        assert f"live-docs:{path.stem}" in section

    def test_what_you_get_bullet_links_to_the_section(self):
        bullets = _agents_bullets()
        assert len(bullets) == 1, "What You Get needs one Specialist agents bullet"
        # GitHub's anchor for the heading above.
        assert "(#specialist-agents)" in bullets[0]

    def test_what_you_get_bullet_follows_the_docs_bullet(self):
        lines = _section(README.read_text(encoding="utf-8"), "## What You Get").splitlines()
        starts = [i for i, line in enumerate(lines) if line.startswith("- **Specialist agents**")]
        assert starts, "What You Get has no Specialist agents bullet"
        before = lines[starts[0] - 1]
        assert before.startswith("- **`/docs` skill**"), (
            f"the line before the Specialist agents bullet is {before!r}"
        )

    @pytest.mark.parametrize("path", _params)
    def test_what_you_get_bullet_names_the_agent(self, path):
        bullets = _agents_bullets()
        assert bullets, "What You Get has no Specialist agents bullet"
        assert f"`{path.stem}`" in bullets[0]


# Each phrase guards one prompt rule; removing the rule fails this test.
LIVE_RERUN_RULES = {
    AGENTS_DIR / "config-auditor.md": (
        "naming the entries that no page in the cache documents",
        "Treat a Bash rule whose `*` or `:*` comes right after the program or a "
        "command group, such as `Bash(git *)` or `Bash(gh pr:*)`, the same way: it "
        "allows every subcommand, including ones that write.",
        "JSON array indexes are zero-based, as in jq",
        "`jq -c '.permissions.allow // [] | to_entries[]' \"<file>\"`",
        "repository unless the caller marked it tracked",
    ),
    AGENTS_DIR / "feature-scout.md": (
        "If the page says the command needs a permission mode or allow rule to run "
        "unattended, put that flag in the item's one command.",
    ),
    MIGRATION_GUIDE: (
        "(\\\\\\[[^]]*\\] |[^ ]+ )?([^:]*: )?(Removed|Renamed|Deprecated|Changed|Dropped)",
        "If your turns run out first, name the line range you did not read under "
        "`## Changes considered`.",
        "If the tool saves the picked lines to a file instead of showing them, Read "
        "that file in parts with offset and limit; do not narrow the pattern.",
        "compare that list with your `-e` terms and search any identifier you left out",
        "such as `-e 'agent:'`",
        "| awk -F: '$1 >= <start> && $1 <= <end>'",
    ),
    SKILLS_DIR / "claude-docs" / "SKILL.md": (
        'never turn "at least" or "such as" into a fixed count',
        "never drop a qualifier that narrows a claim",
        "Put any note of your own after the synthesis, marked as yours.",
    ),
    SKILLS_DIR / "claude-docs-audit" / "SKILL.md": (
        "never drop a qualifier that narrows a claim",
        "then the marks from Step 2 on separate lines",
    ),
    SKILLS_DIR / "claude-docs-unlock" / "SKILL.md": ("never drop a qualifier that narrows a claim",),
    SKILLS_DIR / "claude-docs-upgrade" / "SKILL.md": ("never drop a qualifier that narrows a claim",),
}


@pytest.mark.parametrize("path", sorted(LIVE_RERUN_RULES), ids=lambda p: f"{p.parent.name}/{p.name}")
def test_live_rerun_rules_are_present(path):
    text = _flat(path.read_text())
    for phrase in LIVE_RERUN_RULES[path]:
        assert phrase in text, phrase


@pytest.mark.parametrize("path", _params)
def test_read_gets_the_absolute_cache_path(path):
    _, body = load_agent(path)
    assert "Give Read the cache's absolute path, never `~` or a variable." in _flat(body)


@pytest.mark.parametrize("path", _params)
def test_manifest_reference_is_read_with_cat(path):
    _, body = load_agent(path)
    assert "`cat ~/.claude-code-docs/plugin/skills/claude-docs/manifest-reference.md`" in body


@pytest.mark.skipif(not shutil.which("grep", path="/usr/bin:/bin"), reason="requires grep")
def test_changelog_pick_pattern_matches_each_line_shape():
    m = re.search(r"`grep -n -i -E '([^']+)' \"<that path>/<filename>\"", MIGRATION_GUIDE.read_text())
    assert m, "migration-guide.md has no changelog pick command"
    picked = [
        "* Removed the foo flag",
        "* Windows Removed the bar flag",
        "* **Breaking** Deprecated baz",
        "* \\[VSCode] Renamed qux",
        "* \\[Claude Tag] Changed a channel switch",
        "* Self-hosted runner: Changed the default",
        "* Dropped support for old shells",
        "* The flag no longer applies",
        "* No longer prints a banner",
        "* Use --new instead of --old",
        "* The setting was replaced by another",
    ]
    skipped = ["* Fixed a crash", "* Added a flag", "plain text"]
    run = subprocess.run(["grep", "-i", "-E", m.group(1)], input="\n".join(picked + skipped) + "\n",
                         env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=30)
    assert run.stdout.splitlines() == picked


def test_rename_steps_need_no_install_and_a_new_session():
    readme = _flat((REPO_ROOT / "README.md").read_text())
    assert "no install command is needed" in readme
    assert "start a new Claude Code session" in readme
    uninstall = _flat((REPO_ROOT / "UNINSTALL.md").read_text())
    new_session = uninstall.index("start a new Claude Code session")
    assert new_session < uninstall.index("run `/plugin uninstall live-docs@claude-code-docs`")
    assert "/plugin install live-docs@claude-code-docs\n/plugin uninstall" not in (REPO_ROOT / "UNINSTALL.md").read_text()
    assert "does not stick" in uninstall


@pytest.mark.parametrize("path", _params)
def test_whole_cache_greps_stay_on_one_line(path):
    # The agent copies a command from one code span; a line break inside it
    # turns the file list into a second command.
    _, body = load_agent(path)
    assert "`grep -l -i -F -e '<value>' \"<that path>\"/*.md`" in body
    assert "`grep -l -i -E -e '<name>.{0,40}(<words>)|(<words>).{0,40}<name>' \"<that path>\"/*.md`" in body


def test_uninstall_updates_old_claude_code_first_and_names_the_terminal_form():
    text = _flat((REPO_ROOT / "UNINSTALL.md").read_text())
    assert text.index("older than v2.1.193") < text.index("/plugin marketplace update claude-code-docs")
    assert "`claude plugin uninstall live-docs@claude-code-docs` in a terminal" in text


def test_landing_page_says_when_claude_code_rewrites_a_project_key():
    text = _flat((REPO_ROOT / "index.html").read_text())
    assert "the first time you start a session in the project after a marketplace refresh" in text
