"""The landing page's specialist-agents section agrees with what ships.

index.html shows each plugin agent with the command that calls it and an
illustrative sample of its report. These tests keep that section in step with
plugin/: every agent has a card, each card's call form is one the router lists
and routes (through a skill) to that card's agent, every sample is labelled as
illustrative, opens with its call and a TL;DR line, and shows its agent's
report headings in the order the prompt defines them. A card that names its
agent's report categories names them as the prompt does, and the feature-unlock
card states the item cap its prompt sets. Every citation and docs link in the
section points at a manifest page, and every link goes where it says. The
section keeps the page's honest wording: it does not claim that nothing leaves
the machine or that the agents are read-only. The nav links to the section.

The tests after the agents section pin claims that the 3.0 release audit
measured and found wrong, on the page and in the user docs it links to: the
saved snapshot is marked as one, search runs on each keystroke, controls on
small screens are 44px tall, team setup names its install step, the uninstall
steps run in the order that works, and the README's CI claims match test.yml.
The docs describe the download checks fetch-docs.sh runs, with its thresholds,
sitemap interval and status labels, and make no false claim about the manifest
sha256: that a download must match it, or that it stops a tampered manifest.
"""

import html
import itertools
import json
import re
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).parent.parent.parent
INDEX_HTML = REPO_ROOT / "index.html"
README_MD = REPO_ROOT / "README.md"
CHANGELOG_MD = REPO_ROOT / "CHANGELOG.md"
ARCHITECTURE_MD = REPO_ROOT / "ARCHITECTURE.md"
UNINSTALL_MD = REPO_ROOT / "UNINSTALL.md"
TEST_YML = REPO_ROOT / ".github" / "workflows" / "test.yml"
MANIFEST = REPO_ROOT / "paths_manifest.json"
AGENTS_DIR = REPO_ROOT / "plugin" / "agents"
SKILLS_DIR = REPO_ROOT / "plugin" / "skills"
ROUTER = SKILLS_DIR / "docs" / "SKILL.md"
# Read from plugin.json, so a rename cannot leave the page on the old name.
NAMESPACE = json.loads((REPO_ROOT / "plugin" / ".claude-plugin" / "plugin.json").read_text())["name"]
NS = re.escape(NAMESPACE)

HELP_LINE = re.compile(r"^> `(/docs [^`]*)`", re.M)
# Claims the section must not make: the agents' reads reach the model, and
# "no Write or Edit tool" is not the same as read-only. The pattern covers
# common wordings of those claims, not every possible one.
UNSAID = re.compile(
    r"nothing leaves|never leaves|doesn['\u2019]?t leave|does not leave"
    r"|(?:stays?|kept|remains?) (?:on|in) your (?:machine|computer)"
    r"|(?:never|not) (?:sent|transmitted|uploaded)"
    r"|read[-\u2011 ]?only"
)
CITATION = re.compile(r"\[([^\]\n]+)\]\((https://[^)\s]+)\)")
DOCS_HOSTS = ("https://code.claude.com/", "https://platform.claude.com/")
LINK = re.compile(r'<a\b[^>]*\bhref="([^"]*)"[^>]*>(.*?)</a>', re.S)

RESEARCHER = "docs-researcher"
SCOUT = "feature-scout"
NUMBER_WORDS = (
    "zero", "one", "two", "three", "four", "five", "six",
    "seven", "eight", "nine", "ten", "eleven", "twelve",
)
# The skill the researcher card says hands questions to it.
RESEARCHER_SKILL = "claude-docs"
# How each card says to call its agent: a /docs form from the router's help
# block. Every agent runs through the skill bound to it, never by a direct
# @agent- mention, which would skip the skill that writes the user's answer.
CALLS = {
    "config-auditor": "/docs audit [path]",
    RESEARCHER: "/docs <question>",
    SCOUT: "/docs unlock <what you do>",
    "migration-guide": "/docs upgrade-check [--since 7d|30d] [path]",
}


def _section():
    text = INDEX_HTML.read_text()
    m = re.search(r'<section id="agents"[^>]*>(.*?)</section>', text, re.S)
    assert m, 'index.html has no <section id="agents">'
    return m.group(1)


def _text(fragment):
    return html.unescape(re.sub(r"<[^>]+>", "", fragment))


def _unsaid(fragment):
    """The first claim UNSAID finds in fragment, or None.

    Both the markup and its text are checked, with entities decoded,
    whitespace collapsed and case folded: the markup so an aria-label or title
    cannot carry the claim, the text so a tag inside the claim cannot hide it.
    """
    for source in (fragment, _text(fragment)):
        found = UNSAID.search(re.sub(r"\s+", " ", html.unescape(source)).lower())
        if found:
            return found.group(0)
    return None


def _prose(card):
    """The card's paragraphs as one line of text."""
    return re.sub(r"\s+", " ", " ".join(_text(p) for p in re.findall(r"<p>(.*?)</p>", card, re.S)))


def _cards():
    cards = re.findall(r'<article class="card ag[^"]*"[^>]*>(.*?)</article>', _section(), re.S)
    assert cards, "the agents section has no cards"
    out = {}
    for card in cards:
        m = re.search(rf'class="ag-where">agent: {NS}:([a-z0-9-]+)<', card)
        assert m, "a card does not name its agent"
        assert m.group(1) not in out, f"two cards for {m.group(1)}"
        out[m.group(1)] = card
    return out


# The fact checker has no command of its own: it runs inside every agent-backed answer,
# so the page lists the four agents a user calls.
INTERNAL_AGENTS = {"fact-checker"}


def _shipped_agents():
    return sorted(p.stem for p in AGENTS_DIR.glob("*.md") if p.stem not in INTERNAL_AGENTS)


def _sample_html(name, card):
    pre = re.search(r"<pre>(.*?)</pre>", card, re.S)
    assert pre, f"{name}: card has no sample"
    return pre.group(1)


ANSWER_CHECK = REPO_ROOT / "plugin" / "hooks" / "answer-check.sh"
KIND = {"docs-researcher": "researcher", "config-auditor": "auditor",
        "feature-scout": "scout", "migration-guide": "migration"}


def _answer_check_branch(name):
    """The case branch answer-check.sh runs on the answer built from this agent's report."""
    text = ANSWER_CHECK.read_text()
    m = re.search(rf"^\s+{KIND[name]}\)(.*?)(;;|\n\s+\w+\))", text, re.S | re.M)
    assert m, f"answer-check.sh has no branch for {name}"
    return m.group(1)


def _answer_skill(name):
    """The skill that invokes this agent's worker and writes the user's answer."""
    for skill in SKILLS_DIR.glob("*/SKILL.md"):
        if _delegated_agents(skill.parent.name) == {name}:
            return skill.read_text()
    raise AssertionError(f"no skill writes the answer for {name}")


def _prompt_categories(name):
    """The category headings answer-check.sh requires in the answer, in order."""
    return [h[4:] for h in _prompt_headings(name) if h.startswith("### ")]


def _prompt_headings(name):
    """The headings answer-check.sh requires in the user's answer, in the order the skill writes them."""
    branch = _answer_check_branch(name)
    required = [a or b for a, b in re.findall(r"'(#{2,3} [^']+)'" + r'|"(#{2,3} [^"]+)"', branch)]
    assert required, f"{name}: answer-check.sh requires no heading"
    skill = _answer_skill(name)
    return sorted(dict.fromkeys(required), key=lambda h: skill.index(f"`{h}`"))


def _sample_headings(name, sample, order):
    """The headings a sample shows, in order, with its ellipsis lines expanded.

    A line that starts with an ellipsis names the headings the sample leaves
    out; "A to B" there stands for every heading from A to B in the prompt.
    """
    headings = []
    for line in sample.splitlines():
        if re.match(r"#{2,3} ", line):
            headings.append(line.strip())
        elif line.startswith("⋯"):
            for part in re.split(r", | and ", line):
                names = re.findall(r"#{2,3} .+?(?= to |$)", part)
                if " to " not in part:
                    headings += names
                    continue
                assert len(names) == 2 and all(n in order for n in names), f"{name}: bad range {part!r}"
                headings += order[order.index(names[0]) : order.index(names[1]) + 1]
    return headings


def _route_agents(form):
    """The agents the router sends a /docs form to, through the skill it names."""
    word = form.split()[1]
    route = re.search(
        r"^\*\*[^*\n]+\*\* \(`" + re.escape(word) + r"[ `][^\n]*\n→ Use the `([\w-]+)` skill",
        ROUTER.read_text(),
        re.M,
    )
    assert route, f"the router has no route for {word!r}"
    return _delegated_agents(route.group(1))


def _delegated_agents(skill):
    """The agents a skill runs: each `<plugin>:run-*` worker it invokes, through the agent that worker binds."""
    text = (SKILLS_DIR / skill / "SKILL.md").read_text()
    agents = set()
    for worker in re.findall(rf"`{NS}:(run-[\w-]+)`", text):
        fm = yaml.safe_load((SKILLS_DIR / worker / "SKILL.md").read_text().split("---")[1])
        assert fm["context"] == "fork", worker
        agents.add(fm["agent"].split(":", 1)[1])
    return agents - INTERNAL_AGENTS


def test_every_shipped_agent_has_a_card_and_no_other():
    assert sorted(_cards()) == _shipped_agents()


def test_agent_mentions_name_shipped_agents():
    for name in re.findall(rf"{NS}:([a-z0-9-]+)", _text(_section())):
        assert (AGENTS_DIR / f"{name}.md").is_file(), f"{NAMESPACE}:{name} is not a shipped agent"


def test_docs_forms_shown_are_router_help_forms():
    help_forms = set(HELP_LINE.findall(ROUTER.read_text()))
    shown = [_text(c) for c in re.findall(r"<code>(/docs [^<]*)</code>", _section())]
    assert shown, "the agents section shows no /docs command"
    for form in shown:
        assert form in help_forms, f"{form!r} is not a form in the router's help block"


def test_every_card_says_how_to_call_its_agent():
    help_forms = set(HELP_LINE.findall(ROUTER.read_text()))
    for name, card in _cards().items():
        assert name in CALLS, f"{name}: no call form pinned for this agent"
        call = re.search(r'<p class="ag-call">(.*?)</p>', card, re.S)
        assert call, f"{name}: card has no how-to-call line"
        codes = [_text(c) for c in re.findall(r"<code>(.*?)</code>", call.group(1))]
        forms = [c for c in codes if c.startswith(("/docs ", "@agent-"))]
        assert forms == [CALLS[name]], f"{name}: card shows {forms}, not {CALLS[name]!r}"
        assert CALLS[name] in help_forms, f"{name}: {CALLS[name]!r} is not a help form"
        if name == RESEARCHER:
            # A question goes to the router's catch-all route, the lookup skill.
            assert RESEARCHER_SKILL in codes, f"{name}: card does not name the {RESEARCHER_SKILL} skill"
            assert _delegated_agents(RESEARCHER_SKILL) == {name}, f"{RESEARCHER_SKILL} does not hand off to {name}"
        else:
            assert _route_agents(CALLS[name]) == {name}, f"{name}: the router does not send {CALLS[name]!r} here"


def test_every_sample_is_labelled_illustrative():
    for name, card in _cards().items():
        caption = re.search(r"<figcaption[^>]*>(.*?)</figcaption>", card, re.S)
        assert caption and "illustrative" in _text(caption.group(1)), f"{name}: sample not labelled"
        figure = re.search(r'<figure[^>]*aria-label="([^"]*)"', card)
        assert figure and "Illustrative" in figure.group(1), f"{name}: figure label missing"


def test_every_sample_opens_with_its_call_and_a_tldr():
    for name, card in _cards().items():
        lines = _text(_sample_html(name, card)).splitlines()
        command = re.split(r" [\[<]", CALLS[name])[0]
        assert re.match(rf"› {re.escape(command)}(?: |$)", lines[0]), f"{name}: sample does not run {command!r}"
        assert lines[1].startswith("TL;DR: "), f"{name}: second line is not a TL;DR"


def test_sample_headings_follow_the_agent_prompt():
    for name, card in _cards().items():
        order = _prompt_headings(name)
        assert order, f"{name}: prompt's Output section names no heading"
        headings = _sample_headings(name, _text(_sample_html(name, card)), order)
        assert len(set(headings)) == len(headings), f"{name}: sample repeats a heading: {headings}"
        if name == RESEARCHER:
            # The researcher picks its own headings ahead of the fixed ones.
            remaining = iter(headings)
            assert all(h in remaining for h in order), f"{name}: sample lacks {order} in order"
            assert headings[-1] == order[-1], f"{name}: sample does not end with {order[-1]!r}"
        else:
            assert headings == order, f"{name}: sample shows {headings}, prompt defines {order}"


def test_card_prose_and_tldr_name_the_prompt_categories():
    checked = 0
    for name, card in _cards().items():
        categories = _prompt_categories(name)
        if not categories:
            continue
        checked += 1
        listed = ", ".join(categories[:-1]) + ", and " + categories[-1]
        assert re.search(rf"\b{re.escape(listed)}\b", _prose(card)), (
            f"{name}: card prose does not list the prompt's categories as {listed!r}"
        )
        lines = _text(_sample_html(name, card)).splitlines()[1:]
        tldr = " ".join(itertools.takewhile(lambda line: not line.startswith("#"), lines))
        counts = r"\b" + ", ".join(rf"\d+ {re.escape(c)}" for c in categories) + r"\b"
        assert re.search(counts, tldr), f"{name}: TL;DR {tldr!r} does not count {categories} in order"
    assert checked, "no agent prompt has a Report categories section"


def test_feature_unlock_card_states_the_answer_item_cap():
    caps = re.findall(r'\[ "\$n" -le (\d+) \]', _answer_check_branch(SCOUT))
    assert len(caps) == 1, f"answer-check.sh states {len(caps)} item caps for {SCOUT}, not one"
    cap = int(caps[0])
    assert cap < len(NUMBER_WORDS), f"{SCOUT}: no word for an item cap of {cap}; extend NUMBER_WORDS"
    stated = re.findall(r"\bat most (\w+)\b", _prose(_cards()[SCOUT]))
    assert stated, f"{SCOUT}: card prose states no item cap"
    for n in stated:
        assert n in (str(cap), NUMBER_WORDS[cap]), f"{SCOUT}: card says at most {n!r} items, the answer check allows {cap}"


def test_section_citations_are_manifest_pages():
    """Each sample cites a page, and every citation and docs link in the
    section points at a manifest page.

    Cited titles are not compared with the manifest's: the manifest is
    regenerated from upstream every few hours, so a rename there would fail
    the next test run with no change to this repository's code. A page
    removed or moved upstream still fails this test, in whichever run first
    sees the new manifest; when it does, fix the citation in index.html.
    """
    urls = {page["url"] for page in json.loads(MANIFEST.read_text())["pages"]}
    for name, card in _cards().items():
        assert CITATION.search(_text(_sample_html(name, card))), f"{name}: sample cites no page"
    for _, url in CITATION.findall(_text(_section())):
        assert url in urls, (
            f"{url} is not a manifest page; fix the citation in index.html "
            "(a manifest update may have removed the page)"
        )
    for href, _ in LINK.findall(_section()):
        url = html.unescape(href)
        if url.startswith(DOCS_HOSTS):
            assert url in urls, f"the agents section links {url}, which is not a manifest page"


def test_section_links_go_where_they_say():
    # A sample link wraps the url of a [title](url) citation, so it shows its target.
    for name, card in _cards().items():
        for _, label in LINK.findall(_sample_html(name, card)):
            assert _text(label).startswith("https://"), f"{name}: sample link {_text(label)!r} shows no url"
    for href, label in LINK.findall(_section()):
        shown = _text(label).strip()
        if shown.startswith(("http://", "https://")):
            assert html.unescape(href) == shown, f"a link shows {shown!r}, goes to {href!r}"


def test_section_keeps_the_honest_wording():
    found = _unsaid(_section())
    assert not found, f"the agents section says {found!r}"


@pytest.mark.parametrize(
    "claim",
    [
        "Nothing leaves your machine.",
        "Nothing <em>leaves</em> your machine.",
        '<figure aria-label="Nothing leaves your machine">',
        "Your code never\n  leaves your laptop.",
        "Your project doesn't leave this computer.",
        "Your project doesn&rsquo;t leave this computer.",
        "Your config does not leave the machine.",
        "Your files stay on your machine; what an agent reads goes to the model.",
        "Everything is kept in your computer.",
        "What it reads remains on your machine.",
        "Your files are never sent anywhere.",
        "Your code is not uploaded.",
        "What an agent reads is not transmitted.",
        "READ-ONLY agents.",
        "read&nbsp;only agents",
        "read\u2011only agents",
        "readonly agents",
    ],
)
def test_honest_wording_guard_catches_the_claim(claim):
    assert _unsaid(claim), f"the honest-wording guard misses {claim!r}"


def test_nav_links_to_the_section():
    nav = re.search(r'<nav class="nav-links"[^>]*>(.*?)</nav>', INDEX_HTML.read_text(), re.S)
    assert nav, "index.html has no nav-links block"
    assert re.search(r'<a\b[^>]*\bhref="#agents"', nav.group(1)), "the nav has no link to #agents"


def _static(text, element_id):
    """The text the HTML itself puts in an element, before any script runs."""
    m = re.search(rf'id="{element_id}"[^>]*>([^<]*)<', text)
    assert m, f"index.html has no #{element_id}"
    return html.unescape(m.group(1))


def _script(text):
    return max(re.findall(r"<script>(.*?)</script>", text, re.S), key=len)


def test_static_stats_are_a_dated_snapshot():
    # Opened from disk, with the manifest missing, or with JavaScript off, the
    # page shows the numbers in its HTML, so they must read as a dated snapshot.
    text = INDEX_HTML.read_text()
    date = _static(text, "st-updated")
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", date), f"#st-updated shows {date!r}, not the snapshot's date"
    assert "snapshot" in _static(text, "st-updated-lbl")
    stats = re.search(r'<div class="stats[^"]*"[^>]*aria-label="([^"]*)"', text)
    assert stats and "snapshot" in stats.group(1) and "live" not in stats.group(1).lower()
    for element_id in ("cov-src", "foot-generated"):
        shown = _static(text, element_id)
        assert "snapshot" in shown and date in shown, f"#{element_id} reads {shown!r}"


def test_static_page_count_matches_the_static_coverage():
    text = INDEX_HTML.read_text()
    counts = [int(n) for n in re.findall(r'<span class="cnt">(\d+) pages?</span>', text)]
    assert counts, "the coverage section has no static counts"
    assert int(_static(text, "st-pages").replace(",", "")) == sum(counts)
    stale, failed = map(int, re.findall(r"\d+", _static(text, "st-problems")))
    assert int(_static(text, "st-ok").replace(",", "")) + stale + failed == sum(counts)


def test_first_lookup_has_a_verifiable_source_and_recovery():
    text = INDEX_HTML.read_text()
    hero = text.split('class="hero"', 1)[1].split("</section>", 1)[0]
    assert 'href="#search"' in hero and 'data-q="agent sdk sessions"' in hero
    assert "/docs agent sdk sessions" in hero and "/docs status" in hero
    source = "https://code.claude.com/docs/en/agent-sdk/sessions"
    assert source in {page["url"] for page in json.loads(MANIFEST.read_text())["pages"]}
    assert source in text and "ranking" in text
    assert "built-in help" in text and "public marketplace follows" in text
    assert "Your local cache may differ" in text
    for claim in ("always live", "nobody else", "guesses from training", "just correct", "100% fetched"):
        for content in (_body_line(), *_descriptions().values()):
            assert claim not in content.lower()


def test_preview_uses_fixed_metadata_urls_and_renders_text():
    script = _script(INDEX_HTML.read_text())
    assert re.findall(r'\bmetadata\("([^"]+)"\)', script) == ["paths_manifest.json", "search_index.json"]
    preview = script.split("function usablePage(", 1)[1].split("/* ---------- session replay", 1)[0]
    assert ".innerHTML" not in preview
    assert "textContent" in preview
    assert "sendBeacon" not in script and "localStorage" not in script
    assert 'id="results" tabindex="-1"' in INDEX_HTML.read_text()


def test_fetched_numbers_replace_every_snapshot_marker():
    script = _script(INDEX_HTML.read_text())
    stats = script.split("function renderStats(", 1)[1].split("function renderCoverage(", 1)[0]
    for marker in ("st-pages", "st-ok", "st-problems", "st-updated", "st-updated-lbl", "foot-generated", "cov-src"):
        assert f'"#{marker}"' in stats
    assert "Math.round" not in stats and "Upstream fetch statistics" in stats


def test_search_runs_on_each_keystroke():
    # A 120 ms debounce put input-to-results at about 130 ms (p95); ranking takes a few ms.
    listener = re.search(r'^\s*q\.addEventListener\("input", (.*)\);$', _script(INDEX_HTML.read_text()), re.M)
    assert listener, "the search box has no input listener"
    assert "setTimeout" not in listener.group(1)


def test_small_screen_controls_are_44px_tall():
    block = re.search(r"@media \(max-width: 900px\), \(pointer: coarse\) \{(.*?)\n    \}", INDEX_HTML.read_text(), re.S)
    assert block, "index.html has no small-screen tap-target rule"
    rules = re.findall(r"([^{}]+)\{([^}]*)\}", block.group(1))
    for selector in (".copy", ".chip", ".tab", ".replay", ".nav-links a", "footer li a", ".search input",
                     ".wk-final .src a"):
        assert any(selector in sel and "min-height: 44px" in body for sel, body in rules), f"{selector} can be under 44px"


def test_freshness_sample_is_labelled_and_states_no_counts():
    pane = re.search(r'<div class="pane" id="pane-4"[^>]*>(.*?)</div>', INDEX_HTML.read_text(), re.S)
    assert pane, "index.html has no freshness pane"
    text = _text(pane.group(1))
    assert "illustrative sample" in text
    # The tiles above show live counts; a fixed count here would contradict them.
    assert not re.search(r"\d+ / \d+|:\s+\d+\s*$", text, re.M), f"the freshness sample states a count: {text!r}"


TEAM_INSTALL = "claude plugin install live-docs@claude-code-docs --scope project"
NO_SETUP = re.compile(r"no manual setup|auto-prompt|prompt(?:s|ed)? (?:them |you )?to install", re.I)


@pytest.mark.parametrize("path", [INDEX_HTML, README_MD], ids=lambda p: p.name)
def test_team_setup_names_the_install_step(path):
    # Project settings enable the plugin but do not install it (plugins/org.md,
    # "Require plugins per repository"); a fresh teammate measured the same.
    text = path.read_text()
    text = " ".join((_text(text) if path.suffix == ".html" else text).split())
    assert TEAM_INSTALL in text
    found = NO_SETUP.search(text)
    assert not found, f"{path.name} still says {found.group(0)!r}"


@pytest.mark.parametrize("path", [INDEX_HTML, README_MD, CHANGELOG_MD], ids=lambda p: p.name)
def test_rename_note_covers_the_teammates_pull(path):
    text = " ".join(_text(path.read_text()).replace("`", "").split())
    assert "git checkout -- .claude/settings.json" not in text
    assert ("Before you pull, save any local edits to .claude/settings.json in a private backup "
            "or a path-specific stash. Pull the team change, then reconcile your edits with the "
            "new enabledPlugins key.") in text


def test_pre_3_uninstall_clears_project_entries_before_the_session():
    # On Claude Code 2.1.337, a session that starts while a project still enables
    # the plugin leaves an install that the user-scope uninstall cannot remove.
    text = " ".join(UNINSTALL_MD.read_text().split())
    clear = text.index("delete that entry")
    session = text.index("start a new Claude Code session")
    uninstall = text.index("run `/plugin uninstall live-docs@claude-code-docs`")
    assert clear < session < uninstall


def test_uninstall_covers_shared_project_settings():
    text = UNINSTALL_MD.read_text()
    assert "claude plugin disable live-docs@claude-code-docs --scope local" in text
    assert "claude plugin uninstall live-docs@claude-code-docs --scope project" in text


def test_uninstall_failures_are_the_measured_terminal_ones():
    # Only the terminal command was measured failing; in a session, /plugin uninstall
    # asks instead (plugins/install.md, "Uninstall a plugin the project enables").
    text = " ".join(UNINSTALL_MD.read_text().split())
    assert "`/plugin uninstall` refuses" not in text
    assert "the uninstall fails" not in text
    assert text.count("uninstalling from a terminal fails") == 2
    assert ("In a session, `/plugin uninstall live-docs@claude-code-docs` asks whether to disable "
            "the plugin for you or uninstall it for everyone") in text
    assert "so agree it with them first" in text


def _triggers():
    # YAML 1.1 reads the bare key `on` as the boolean true.
    on = yaml.safe_load(TEST_YML.read_text())[True]
    return {event: spec.get("branches") if isinstance(spec, dict) else None for event, spec in on.items()}


def test_readme_ci_claim_matches_the_triggers():
    triggers = _triggers()
    line = next(line for line in README_MD.read_text().splitlines() if "tested on both Linux and macOS" in line)
    claim = line[line.index("tested on both Linux and macOS"):]
    pushes = re.findall(r"every push to `([^`]+)`", claim)
    assert "every push" not in claim or pushes or triggers.get("push", "absent") is None, (
        "README says every push, but test.yml runs on pushes to some branches only"
    )
    for branch in pushes:
        assert "push" in triggers and (triggers["push"] is None or branch in triggers["push"])
        if "every pull request into it" in claim:
            assert "pull_request" in triggers
            assert triggers["pull_request"] is None or branch in triggers["pull_request"]


MACOS_STEP = "Run shell-script tests (BSD userland)"
# These run shipped scripts through commands quoted from the skills and agents,
# so the path check in the test below may not find them.
QUOTED_COMMAND_SUITES = {"test_router_routes.py", "test_agent_binding.py"}


def test_every_shell_suite_runs_on_macos():
    jobs = yaml.safe_load(TEST_YML.read_text())["jobs"]
    steps = [step for job in jobs.values() for step in job.get("steps", []) if step.get("name") == MACOS_STEP]
    assert len(steps) == 1, f"test.yml has {len(steps)} steps named {MACOS_STEP!r}"
    listed = set(re.findall(r"tests/unit/(test_\w+\.py)", steps[0]["run"]))
    unit = REPO_ROOT / "tests" / "unit"
    assert all((unit / name).is_file() for name in listed), f"the macOS step lists a missing file: {sorted(listed)}"
    runners = set(QUOTED_COMMAND_SUITES)
    for path in unit.glob("test_*.py"):
        source = path.read_text()
        if re.search(r"subprocess\.(?:run|Popen|check_output)", source) and re.search(r'/ "[\w.-]+\.sh"', source):
            runners.add(path.name)
    assert not runners - listed, f"the macOS job does not run {sorted(runners - listed)}"


def test_readme_sizes_state_their_unit():
    line = next(line for line in README_MD.read_text().splitlines() if "838 pages" in line)
    assert "du -h" in line and "1,024 KiB" in line
    # A depth-1 clone of the 1,220-page tree measured 7,304 KiB, which du -h prints as 7.2M.
    assert "the clone 4–8 MB." in line


def test_not_cached_advice_follows_the_docs():
    # plugins/host-marketplace.md gives /reload-plugins for a renamed plugin;
    # plugins/troubleshooting.md installs from the shell, then reloads.
    row = next(line for line in README_MD.read_text().splitlines() if "not cached" in line)
    assert row.index("/reload-plugins") < row.index("`claude plugin install live-docs@claude-code-docs` in a terminal")
    assert "`/plugin install" not in row


def _team_snippets():
    text = INDEX_HTML.read_text()
    page = re.search(r'<pre id="team-json">(.*?)</pre>', text, re.S)
    assert page, "index.html has no Teams snippet"
    section = re.search(r"^## Team / Organization Adoption\n(.*?)^## ", README_MD.read_text(), re.M | re.S)
    assert section, "README.md has no Team / Organization Adoption section"
    block = re.search(r"```json\n(.*?)```", section.group(1), re.S)
    assert block, "the README's team section has no JSON block"
    return {"index.html": json.loads(_text(page.group(1))), "README.md": json.loads(block.group(1))}


def test_team_snippets_agree_and_list_enabled_plugins_first():
    # On Claude Code 2.1.337, `claude plugin install --scope project` rewrites the
    # file with enabledPlugins first; a snippet already in that order stays clean.
    snippets = _team_snippets()
    assert snippets["index.html"] == snippets["README.md"]
    for name, snippet in snippets.items():
        assert list(snippet)[0] == "enabledPlugins", f"{name}: the Teams snippet does not start with enabledPlugins"


# fetch-docs.sh saves a download that differs from the manifest sha256 once it passes the
# download checks, since Anthropic edits pages between manifest builds; no hash covers the manifest.
SHA_INTEGRITY = re.compile(
    r"sha-?256\W.{0,120}?\bintegrity\b|\bintegrity\b.{0,120}?\Wsha-?256"
    r"|(?:must|has to) (?:get|match|have|equal) the (?:same|manifest(?:'s)?) (?:hash|sha-?256)",
    re.I,
)
SHA_DETECTOR = re.compile(r"sha-?256\W.{0,120}?\b(?:change detector|detects? change)", re.I)
TAMPERED = re.compile(r"\b(?:tampered|compromised|forged|malicious)\b[^.]{0,40}?\bmanifest\b", re.I)
DENIAL = re.compile(r"\b(?:no|not|cannot|can't|never|nothing)\b", re.I)
KEPT_ON_FAILURE = re.compile(
    r"download that fails (?:these|the|the client's) checks never replaces (?:the|a) cached (?:copy|page)", re.I
)
FETCH_DOCS = REPO_ROOT / "plugin" / "scripts" / "fetch-docs.sh"


def _one_line(path):
    text = path.read_text()
    return " ".join((_text(text) if path.suffix == ".html" else text).split())


def _body_line():
    """The body of index.html, separate from social metadata."""
    body = re.search(r"<body\b.*</body>", INDEX_HTML.read_text(), re.S)
    assert body, "index.html has no <body>"
    return " ".join(_text(body.group(0)).split())


def _tamper_claims(text):
    """Sentences that name a tampered manifest without denying that a hash stops it."""
    return [s for s in re.split(r"(?<=[.!?])\s+", text) if TAMPERED.search(s) and not DENIAL.search(s)]


@pytest.mark.parametrize("path", [README_MD, ARCHITECTURE_MD, INDEX_HTML], ids=lambda p: p.name)
def test_docs_say_sha256_detects_changes_and_make_no_false_hash_claim(path):
    text = _one_line(path)
    found = SHA_INTEGRITY.search(text)
    assert not found, f"{path.name} still says {found.group(0)!r}"
    assert SHA_DETECTOR.search(text), f"{path.name} does not say the sha256 detects changes"
    assert not _tamper_claims(text), f"{path.name} says a hash stops a tampered manifest"


@pytest.mark.parametrize("path", [README_MD, ARCHITECTURE_MD], ids=lambda p: p.name)
def test_docs_say_no_hash_defends_a_tampered_manifest(path):
    assert any(TAMPERED.search(s) for s in re.split(r"(?<=[.!?])\s+", _one_line(path))), \
        f"{path.name} does not say what a tampered manifest can do"


@pytest.mark.parametrize(
    "claim",
    [
        "atomic writes, sha256 integrity checks, and filename path-traversal protection",
        "`sha256` is the hash of the fetched page. It is the client's change-detector and"
        " integrity check: the client re-fetches and must get the same hash.",
        "Integrity: every page is verified against its SHA-256.",
        "a fetched page must match the manifest sha256",
        "a download must equal the manifest's sha256",
    ],
)
def test_sha256_integrity_guard_catches_the_claim(claim):
    assert SHA_INTEGRITY.search(" ".join(claim.split())), f"the sha256 guard misses {claim!r}"


@pytest.mark.parametrize(
    "claim",
    [
        "The manifest sha256 also protects you from a tampered manifest.",
        "Hashes defend the cache against a compromised manifest.",
    ],
)
def test_tamper_guard_catches_the_claim(claim):
    assert _tamper_claims(claim), f"the tamper guard misses {claim!r}"


@pytest.mark.parametrize(
    "sentence",
    [
        "No hash protects you from a tampered manifest, which supplies the URL as well as the"
        " sha256: HTTPS, the host allowlist, the redirect ban and the filename checks limit"
        " what any manifest can make the client fetch.",
        "The hash cannot protect against a tampered manifest, which supplies the URL as well as the hash.",
    ],
)
def test_hash_guards_pass_the_true_sentence(sentence):
    assert not _tamper_claims(sentence)
    assert not SHA_INTEGRITY.search(sentence)


@pytest.mark.parametrize("path", [README_MD, ARCHITECTURE_MD, INDEX_HTML], ids=lambda p: p.name)
def test_docs_say_a_failed_download_keeps_the_cached_copy(path):
    text = _body_line() if path == INDEX_HTML else _one_line(path)
    assert KEPT_ON_FAILURE.search(text), f"{path.name} does not say a failed download keeps the cached copy"


def test_docs_give_the_thresholds_the_script_uses():
    script = FETCH_DOCS.read_text()
    floor = re.search(r'\[ "\$nonblank" -ge (\d+) \]', script)
    short = re.search(r'\[ "\$nonblank" -lt (\d+) \]', script)
    assert floor and short, "fetch-docs.sh has no non-blank byte thresholds"
    for path in (README_MD, ARCHITECTURE_MD):
        assert f"at least {floor.group(1)} non-blank bytes" in _one_line(path), path.name
    assert f"under {short.group(1)} non-blank bytes" in _one_line(ARCHITECTURE_MD)


def test_docs_give_the_sitemap_interval_the_script_uses():
    minutes = re.search(r"CLAUDE_DOCS_SITEMAP_MINUTES:-(\d+)", FETCH_DOCS.read_text())
    assert minutes, "fetch-docs.sh has no default sitemap interval"
    said = f"at most once every {minutes.group(1)} minutes"
    for name, text in (("README.md", _one_line(README_MD)), ("ARCHITECTURE.md", _one_line(ARCHITECTURE_MD)),
                       ("index.html", _body_line())):
        assert said in text, f"{name} does not say {said!r}"
    assert "`CLAUDE_DOCS_SITEMAP_MINUTES`" in _one_line(ARCHITECTURE_MD)


# A page is read from a cache that the session-start sync updates, not live on every read.
LIVE_READ = ("Live page, every read", "actual current page", "real, current page", "always comes fresh",
             "cannot corrupt your docs", "never a stale", "live copy", "fetches each page live")


def _descriptions():
    """The page descriptions in the head of index.html."""
    text = INDEX_HTML.read_text()
    found = {name: re.search(rf'<meta (?:name|property)="{name}" content="([^"]*)"', text)
             for name in ("description", "og:description", "twitter:description")}
    found["JSON-LD"] = re.search(r'"@type": "SoftwareApplication".*?"description": "([^"]*)"', text, re.S)
    assert all(found.values()), f"index.html lacks a description: {[k for k, v in found.items() if not v]}"
    return {name: html.unescape(match.group(1)) for name, match in found.items()}


@pytest.mark.parametrize("phrase", LIVE_READ)
def test_user_docs_make_no_live_read_claim(phrase):
    assert phrase not in _one_line(README_MD)
    assert phrase not in _body_line()
    for name, text in _descriptions().items():
        assert phrase not in text, f"index.html {name}"


def _status_route():
    routing = ROUTER.read_text().split("## Routing", 1)[1].split("\n## ", 1)[0]
    par = next((p for p in routing.split("\n\n") if p.startswith("**Status**")), "")
    assert par, "the router has no Status route"
    return " ".join(par.split())


def test_status_labels_agree_with_the_script():
    labels = re.findall(r'^\s*echo "([a-z][a-z ]*[a-z]) +: \$', FETCH_DOCS.read_text(), re.M)
    assert labels[:2] == ["manifest pages", "syncable"], labels
    assert f"({', '.join(labels)})" in _status_route()
    counts = " / ".join(labels[2:])
    help_line = next(line for line in ROUTER.read_text().splitlines() if line.startswith("> `/docs status`"))
    pane = re.search(r'<div class="pane" id="pane-4"[^>]*>(.*?)</div>', INDEX_HTML.read_text(), re.S)
    for name, text in (("README.md", README_MD.read_text()), ("the router help", help_line),
                       ("index.html", _text(pane.group(1)))):
        assert counts in text, f"{name} does not list the status counts as {counts!r}"


def test_status_route_says_stale_pages_are_in_use():
    route = _status_route()
    assert "When stale is above 0" in route
    assert "differ from the sha256" in route and "the copies Claude reads" in route
