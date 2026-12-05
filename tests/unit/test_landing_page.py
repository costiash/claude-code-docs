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
"""

import html
import itertools
import json
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent.parent
INDEX_HTML = REPO_ROOT / "index.html"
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
# block, or the `@agent-<plugin>:<name>` mention the sub-agents page documents
# for plugin subagents.
CALLS = {
    "config-auditor": "/docs audit [path]",
    RESEARCHER: f"@agent-{NAMESPACE}:{RESEARCHER} <question>",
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


def _shipped_agents():
    return sorted(p.stem for p in AGENTS_DIR.glob("*.md"))


def _sample_html(name, card):
    pre = re.search(r"<pre>(.*?)</pre>", card, re.S)
    assert pre, f"{name}: card has no sample"
    return pre.group(1)


def _prompt_section(prompt, heading):
    m = re.search(rf"^{re.escape(heading)}\n(.*?)(?=^## |\Z)", prompt, re.M | re.S)
    return m.group(1) if m else None


def _prompt_categories(name):
    """The category names the prompt's Report categories section lists, in order."""
    categories = _prompt_section((AGENTS_DIR / f"{name}.md").read_text(), "## Report categories")
    return re.findall(r"^- `### ([^`]+)`", categories, re.M) if categories else []


def _prompt_headings(name):
    """The report headings the agent prompt's Output section names, in order."""
    prompt = (AGENTS_DIR / f"{name}.md").read_text()
    output = _prompt_section(prompt, "## Output")
    assert output, f"{name}: prompt has no ## Output section"
    order = []
    for heading in re.findall(r"`(#{2,3} [^`]+)`", output):
        if heading not in order:
            order.append(heading)
    # The auditor's prompt lists its category headings in a section of their
    # own and names the Output heading they go under.
    categories = _prompt_section(prompt, "## Report categories")
    if categories:
        parent = re.search(r"Under a `(## [^`]+)` heading", categories)
        assert parent and parent.group(1) in order, f"{name}: categories have no parent heading"
        at = order.index(parent.group(1)) + 1
        order[at:at] = re.findall(r"^- `(### [^`]+)`", categories, re.M)
    return order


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
    text = (SKILLS_DIR / skill / "SKILL.md").read_text()
    return set(re.findall(rf"`{NS}:([\w-]+)` subagent", text))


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
        if CALLS[name].startswith("/docs "):
            assert CALLS[name] in help_forms, f"{name}: {CALLS[name]!r} is not a help form"
            assert _route_agents(CALLS[name]) == {name}, f"{name}: the router does not send {CALLS[name]!r} here"
        else:
            assert RESEARCHER_SKILL in codes, f"{name}: card does not name the {RESEARCHER_SKILL} skill"
            assert _delegated_agents(RESEARCHER_SKILL) == {name}, f"{RESEARCHER_SKILL} does not hand off to {name}"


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


def test_feature_unlock_card_states_the_prompt_item_cap():
    output = _prompt_section((AGENTS_DIR / f"{SCOUT}.md").read_text(), "## Output")
    assert output, f"{SCOUT}: prompt has no ## Output section"
    caps = re.findall(r"\bat most (\d+) items\b", output)
    assert len(caps) == 1, f"{SCOUT}: prompt's Output section states {len(caps)} item caps, not one"
    cap = int(caps[0])
    assert cap < len(NUMBER_WORDS), f"{SCOUT}: no word for an item cap of {cap}; extend NUMBER_WORDS"
    stated = re.findall(r"\bat most (\w+)\b", _prose(_cards()[SCOUT]))
    assert stated, f"{SCOUT}: card prose states no item cap"
    for n in stated:
        assert n in (str(cap), NUMBER_WORDS[cap]), f"{SCOUT}: card says at most {n!r} items, prompt says {cap}"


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
