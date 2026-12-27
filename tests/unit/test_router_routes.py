"""Help block <-> routing parity for the /docs router (plugin/skills/docs/SKILL.md).

Every form advertised in the help block must have a route, and every route
must be advertised, so help and behaviour cannot drift apart. Every skill a
route hands off to must exist under that name.

The last tests cover the lookup skill the catch-all route hands off to: the
fetch-failure causes it lists, and its examples' printed search output.
"""

import json
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlparse

import pytest
import yaml

REPO_ROOT = Path(__file__).parent.parent.parent
SKILLS_DIR = REPO_ROOT / "plugin" / "skills"
ROUTER = SKILLS_DIR / "docs" / "SKILL.md"

HELP_LINE = re.compile(r"^> `/docs ([^`]*)`")
ROUTE_LINE = re.compile(r"^\*\*(.+?)\*\* \((.*)\):$")
NONCANONICAL_ROUTE = re.compile(r"^\s*(?:[-*+]\s+)?(?:\*\*|__)\S.*\(.*\):\s*$")
# Placeholder forms in the help block that the catch-all route serves.
PLACEHOLDERS = {"<topic>", "<question>"}


def _first_token(form: str) -> str:
    return form.split()[0]


def parse():
    text = ROUTER.read_text()
    routing = text.split("## Routing", 1)[1].split("\n## ", 1)[0]
    # The help block is the usage text of the "No arguments / help" route and
    # must live in that paragraph only: usage lines anywhere else (say, under
    # the catch-all route) would print on every lookup.
    paragraphs = routing.split("\n\n")
    help_par = next((p for p in paragraphs if p.startswith("**No arguments / help**")), "")
    assert help_par, "no 'No arguments / help' route paragraph"
    help_forms = [m.group(1) for m in (HELP_LINE.match(l) for l in help_par.splitlines()) if m]
    total = sum(1 for l in text.splitlines() if HELP_LINE.match(l))
    assert total == len(help_forms), f"{total - len(help_forms)} usage line(s) outside the help route"
    routes = {}
    for line in routing.splitlines():
        # Routes are bold headers only; a sub-heading in this section would be
        # a route the parity checks cannot see, so it is rejected outright.
        assert not re.match(r"^#{3,} ", line), f"unexpected heading in Routing: {line!r}"
        # A route-shaped line that is not a canonical column-0 `**Name** (…):`
        # header (list marker, indentation, __underscore__ bold) would be
        # skipped silently; reject it instead.
        assert not (NONCANONICAL_ROUTE.match(line) and not line.startswith("**")), (
            f"route header not in canonical position/shape: {line!r}"
        )
        if not line.startswith("**"):
            continue
        m = ROUTE_LINE.match(line)
        # Every bold line in the Routing section is a route header; one that
        # does not fit the `**Name** (`trigger`, ...):` shape would otherwise be
        # invisible to both parity checks.
        assert m, f"route header not in the expected shape: {line!r}"
        assert m.group(1) not in routes, f"duplicate route header: {m.group(1)!r}"
        routes[m.group(1)] = re.findall(r"`([^`]+)`", m.group(2))
    return help_forms, routes


def test_router_has_help_and_routes():
    help_forms, routes = parse()
    assert len(help_forms) >= 7
    assert "No arguments / help" in routes and "Everything else" in routes


def test_no_trigger_token_is_claimed_by_two_routes():
    """Two routes answering to the same first word would be ambiguous."""
    _, routes = parse()
    owners = {}
    for name, triggers in routes.items():
        for tok in {_first_token(t) for t in triggers}:
            assert tok not in owners, f"trigger {tok!r} claimed by {owners[tok]!r} and {name!r}"
            owners[tok] = name


def test_every_help_form_is_routed():
    help_forms, routes = parse()
    trigger_tokens = {_first_token(t) for ts in routes.values() for t in ts}
    for form in help_forms:
        tok = _first_token(form)
        if tok in PLACEHOLDERS:
            continue  # served by the catch-all route
        assert tok in trigger_tokens, f"help advertises `/docs {form}` but no route triggers on {tok!r}"


def test_every_route_is_advertised():
    help_forms, routes = parse()
    help_tokens = {_first_token(f) for f in help_forms}
    for name, triggers in routes.items():
        if name in ("No arguments / help", "Everything else"):
            continue
        assert any(_first_token(t) in help_tokens for t in triggers), (
            f"route {name!r} ({triggers}) is not listed in the help block"
        )


def _skill_name(skill: str):
    text = (SKILLS_DIR / skill / "SKILL.md").read_text()
    assert text.startswith("---\n"), f"{skill}/SKILL.md: no frontmatter"
    return yaml.safe_load(text.split("---\n", 2)[1])["name"]


def test_routed_skills_exist_and_match_the_description():
    """Every skill a route hands off to exists under that name, and the
    router's description lists exactly the skills the routes use."""
    text = ROUTER.read_text()
    routing = text.split("## Routing", 1)[1].split("\n## ", 1)[0]
    routed = set(re.findall(r"Use the `([a-z0-9-]+)` skill", routing))
    assert routed, "no route hands off to a skill"
    for skill in sorted(routed):
        assert (SKILLS_DIR / skill / "SKILL.md").is_file(), f"routed skill {skill!r} has no SKILL.md"
        assert _skill_name(skill) == skill, f"{skill}/SKILL.md frontmatter name differs from its directory"
    description = yaml.safe_load(text.split("---\n", 2)[1])["description"]
    m = re.search(r"Dispatches to the (.+?) skills\.", description)
    assert m, "router description has no 'Dispatches to the ... skills.' list"
    listed = {s for s in re.split(r",\s*(?:and\s+)?|\s+and\s+", m.group(1)) if s}
    assert listed == routed, f"description lists {sorted(listed)}, routes use {sorted(routed)}"


def _route(name):
    routing = ROUTER.read_text().split("## Routing", 1)[1].split("\n## ", 1)[0]
    par = next((p for p in routing.split("\n\n") if p.startswith(f"**{name}**")), "")
    assert par, f"no {name!r} route"
    return " ".join(par.split())


def test_status_route_tells_the_user_pending_is_not_an_error():
    """A live run showed the exit-2 Bash call as a failure and said nothing,
    so the route gives the model the sentence to say."""
    route = _route("Status")
    said = re.search(r'tell the user, in these words or close to them: "([^"]*)"', route)
    assert said, route
    assert re.search(r"not (an |a )?(error|failure|problem)", said.group(1), re.I)
    assert "`/docs sync`" in said.group(1)
    assert "do not report the command as failed" in route
    assert "each number exactly as printed" in route


def test_changelog_route_leaves_a_named_changelog_page_to_the_lookup():
    route = _route("Changelog report")
    assert "Only `--report` and a request that begins with `changelog` or `docs report` trigger this route." in route
    assert "such as `claude code changelog`, is a page lookup: route it to **Everything else**" in route


def test_status_route_explains_a_gap_below_syncable():
    """status counts a page upstream redirects as neither cached nor pending,
    and sync skips it, so a sync is the wrong advice for that gap."""
    route = _route("Status")
    assert "If cached plus pending is lower than syncable, explain the difference" in route
    assert "upstream redirected those pages when the cache last tried them" in route
    assert "Sync skips each one until its manifest entry changes" in route
    assert "do not suggest `/docs sync` for them" in route


def test_uninstall_route_covers_a_shared_project_settings_file():
    route = _route("Uninstall")
    assert "`/plugin uninstall live-docs@claude-code-docs`" in route
    assert ("If a project's shared `.claude/settings.json` turns the plugin on, or they installed it "
            "before 3.0") in route
    assert "https://github.com/costiash/claude-code-docs/blob/main/UNINSTALL.md" in route
    # The page it points to must give the project-scope step.
    uninstall_md = (REPO_ROOT / "UNINSTALL.md").read_text()
    assert "claude plugin uninstall live-docs@claude-code-docs --scope project" in uninstall_md


def _whats_new_program():
    route = _route("What's new")
    m = re.search(r"manifest-diff\.sh --since 7d --json \| jq -r '([^']+)'`", route)
    assert m, route
    return m.group(1)


def _run_whats_new(diff):
    r = subprocess.run(["jq", "-r", _whats_new_program()], input=json.dumps(diff),
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


COUNT_LINE = re.compile(r"(\d+) pages, (\d+) listed, (\d+) more not listed")


def test_whats_new_prints_every_number_the_answer_needs():
    """The answer copies numbers, so the pipeline itself must print, per category,
    the page count, how many titles it lists and how many it leaves out, and those
    must match the diff, also when two pages share a title."""
    if not shutil.which("jq"):
        pytest.skip("requires jq")

    def page(category, title):
        return {"category": category, "title": title, "filename": f"{title}.md"}

    big = [page("alpha", f"T{i:02d}") for i in range(1, 12)] + [page("alpha", "T01")]
    diff = {"added": [page("beta", "B1")], "removed": [], "changed": big + [page("beta", "B2")]}
    lines = _run_whats_new(diff)

    totals, counts, titles = {}, {}, {}
    for line in lines:
        fields = line.split("\t")
        if len(fields) == 2:
            totals[fields[0]] = int(fields[1].split()[0])
            continue
        m = COUNT_LINE.fullmatch(fields[2])
        if m:
            counts[(fields[0], fields[1])] = tuple(int(g) for g in m.groups())
        else:
            titles.setdefault((fields[0], fields[1]), []).append(fields[2])

    assert totals == {kind: len(pages) for kind, pages in diff.items()}
    assert set(counts) == {("added", "beta"), ("changed", "alpha"), ("changed", "beta")}
    for (kind, category), (n, listed, more) in counts.items():
        pages = [p for p in diff[kind] if p["category"] == category]
        shown = titles.get((kind, category), [])
        assert n == len(pages)
        assert listed == len(shown) == min(n, 8)
        assert more == n - listed
    assert counts[("changed", "alpha")] == (12, 8, 4)
    # The repeated title is printed twice, so no title is lost to de-duplication.
    assert titles[("changed", "alpha")].count("T01") == 2


def test_whats_new_keeps_each_kinds_lines_together():
    if not shutil.which("jq"):
        pytest.skip("requires jq")
    diff = {"added": [{"category": "a", "title": "A1"}, {"category": "b", "title": "B1"}],
            "removed": [{"category": "a", "title": "R1"}],
            "changed": [{"category": "c", "title": "C1"}]}
    lines = _run_whats_new(diff)
    kinds = [line.split("\t", 1)[0] for line in lines]
    assert [k for i, k in enumerate(kinds) if i == 0 or kinds[i - 1] != k] == ["added", "removed", "changed"]
    for kind in diff:
        assert lines[kinds.index(kind)] == f"{kind}\t{len(diff[kind])} pages"


LOOKUP_SKILL = SKILLS_DIR / "claude-docs" / "SKILL.md"
FETCH_DOCS = REPO_ROOT / "plugin" / "scripts" / "fetch-docs.sh"
# Words the lookup skill uses for a failed fetch, and the fetch-docs.sh message
# that prints `Source:` for it.
FETCH_FAILURES = {
    "offline": "(offline?)",
    "an HTTP error": "upstream answered with an HTTP error",
    "a redirect upstream": "upstream redirects",
    "a download that failed the download checks": "failed the download checks",
    "a cache it cannot write to": "cannot write to the cache directory",
}


def test_lookup_skill_names_every_fetch_failure_that_prints_the_source():
    section = LOOKUP_SKILL.read_text().split("## Reading a doc", 1)[1].split("\n## ", 1)[0]
    flat = " ".join(section.split())
    sources = [line for line in FETCH_DOCS.read_text().splitlines() if "Source: ${md_url}" in line]
    assert sources, "fetch-docs.sh prints no Source: line"
    for said, printed in FETCH_FAILURES.items():
        assert " ".join(said.split()) in flat, said
        assert any(printed in line for line in sources), printed
    # A write error (disk full) is the same cause as a cache it cannot write to.
    unlisted = [line.strip() for line in sources
                if not any(m in line for m in [*FETCH_FAILURES.values(), "disk full?"])]
    assert not unlisted, f"fetch-docs.sh prints Source: for a cause the skill does not name: {unlisted}"


EXAMPLES = sorted((SKILLS_DIR / "claude-docs" / "examples").glob("*.md"))
PAGE = re.compile(r"(?<![\w-])(?:claude-code|docs)__[\w.-]*?\.md\b")
FENCE = re.compile(r"^ *```(\w*)$")


def _blocks(text):
    """(language, lines, offset of the opening fence) per fenced block, indent removed."""
    blocks, lang, lines, offset, start = [], None, [], 0, 0
    for line in text.splitlines(keepends=True):
        m = FENCE.match(line.rstrip("\n"))
        if m and lang is None:
            lang, lines, start = m.group(1), [], offset
        elif m:
            blocks.append((lang, lines, start))
            lang = None
        elif lang is not None:
            lines.append(line.strip())
        offset += len(line)
    return blocks


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.name)
def test_example_reads_only_pages_its_own_output_shows(path):
    """Every page an example reads, fetches or looks up appears in output it
    printed (a plain fenced block or a results bullet). A stale example that
    still uses a page its new output lacks fails here."""
    text = path.read_text()
    shown = set()
    for lang, lines, _ in _blocks(text):
        if not lang:
            shown.update(PAGE.findall("\n".join(lines)))
    for line in text.splitlines():
        if re.match(r"^ +- `", line):
            shown.update(PAGE.findall(line))
    used = set(PAGE.findall(text))
    assert shown, f"{path.name} prints no output"
    assert used <= shown, f"{path.name} uses pages its output never shows: {sorted(used - shown)}"


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.name)
def test_example_search_output_is_tab_separated_and_ranked(path):
    for lang, lines, _ in _blocks(path.read_text()):
        if lang or not lines or "\t" not in lines[0]:
            continue
        rows = [line.split("\t") for line in lines]
        assert all(len(r) == 3 and PAGE.fullmatch(r[0]) for r in rows), rows
        scores = [float(r[2]) for r in rows]
        assert scores == sorted(scores, reverse=True), scores


MANIFEST = REPO_ROOT / "paths_manifest.json"
INDEX = REPO_ROOT / "search_index.json"
LABELS = dict(re.findall(r'^- `(\w+)` → "([^"]+)"$',
                         (SKILLS_DIR / "claude-docs" / "manifest-reference.md").read_text(), re.M))
COMMAND = re.compile(r"^\s*(?:\d+\. Run: `)?((?:bash \S+/scripts/|jq -r )[^`\n]+?)`?$", re.M)
RESULTS = re.compile(r"^\d+\. The results\b.*:$", re.M)
TOP_HIT = re.compile(r"[Tt]he top hit, `([^`]+)`")
CONTEXT_BULLET = re.compile(r"^ +- (.+) → \*\*(.+?)\*\* \(([\w.]+)\)$", re.M)
DOCS_LINK = re.compile(r"\]\((https://(?:code|platform)\.claude\.com/docs/[^)\s]+)\)")


def _prose(text):
    """The example without its fenced blocks."""
    return re.sub(r"^ *```\w*\n.*?^ *```$", "", text, flags=re.M | re.S)


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.name)
def test_example_claims_hold_on_the_committed_index(path, tmp_path):
    """Re-run each printed command on the repo-root index, which changes every 3 hours,
    and check only what the prose relies on, never a sample's scores, ranks or counts."""
    if not shutil.which("jq"):
        pytest.skip("requires jq")
    manifest = {p["filename"]: p for p in json.loads(MANIFEST.read_text())["pages"]}
    env = {**os.environ, "HOME": str(tmp_path), "CLAUDE_DOCS_INDEX": str(INDEX),
           "CLAUDE_DOCS_MANIFEST": str(MANIFEST), "CLAUDE_DOCS_CACHE_DIR": str(tmp_path / "cache")}

    def run(cmd):
        argv = shlex.split(cmd)
        if argv[0] == "bash":
            argv[1] = str(SKILLS_DIR / "claude-docs" / "scripts" / Path(argv[1]).name)
        else:
            argv[-1] = str(MANIFEST)
        r = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr
        return [line.split("\t")[0] for line in r.stdout.splitlines()]

    text = path.read_text()
    named = set(PAGE.findall(_prose(text)))
    assert named <= set(manifest), f"{path.name} names pages the manifest lacks: {sorted(named - set(manifest))}"
    commands = [(m.start(1), m.group(1)) for m in COMMAND.finditer(text)]

    def output_before(offset):
        cmd = [c for start, c in commands if start < offset][-1]
        return cmd, run(cmd)

    checked = 0
    for lang, lines, start in _blocks(text):
        if not lang:
            cmd, out = output_before(start)
            missing = ({line.split("\t")[0] for line in lines} & named) - set(out)
            assert not missing, f"{path.name}: `{cmd}` no longer prints {sorted(missing)}"
            checked += 1
    for m in RESULTS.finditer(text):
        cmd, out = output_before(m.start())
        missing = set(PAGE.findall(text[m.end():].split("\n3. ", 1)[0])) - set(out)
        assert not missing, f"{path.name}: `{cmd}` no longer lists {sorted(missing)}"
        checked += 1
    for m in TOP_HIT.finditer(text):
        cmd, out = output_before(m.start())
        assert out[:1] == [m.group(1)], f"{path.name}: `{cmd}` now ranks {out[:1]} first"
    contexts = []
    for pages, label, host in CONTEXT_BULLET.findall(text):
        for page in PAGE.findall(pages):
            entry = manifest[page]
            assert label in LABELS[entry["category"]], (page, label, entry["category"])
            assert urlparse(entry["url"]).hostname == host, (page, entry["url"])
        contexts.append(manifest[PAGE.findall(pages)[0]]["category"])
    assert len(contexts) == len(set(contexts)), f"{path.name}: two context bullets share a category"
    urls = {p["url"] for p in manifest.values()}
    stale = set(DOCS_LINK.findall(text)) - urls
    assert not stale, f"{path.name} links to URLs the manifest lacks: {sorted(stale)}"
    assert checked, f"{path.name} shows no command output to check"
