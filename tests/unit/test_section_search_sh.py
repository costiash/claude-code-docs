"""Behaviour of plugin/scripts/section-search.sh, the agents' heading search.

It must find a section under the docs' own phrase whatever the case, spacing
or plural, accept several phrases, cap long output, report misses and errors
by exit code as grep does, and treat the phrases as text, never as code.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent.parent / "plugin" / "scripts" / "section-search.sh"

pytestmark = pytest.mark.skipif(not shutil.which("jq"), reason="requires jq")


@pytest.fixture
def index(tmp_path):
    pages = [
        {"filename": "channels.md", "title": "Channels reference",
         "headings": [{"text": "Relay permission prompts", "level": 2}, {"text": "Reply tool", "level": 2}]},
        {"filename": "hooks.md", "title": "Hooks reference",
         "headings": [{"text": "PreToolUse", "level": 3}, {"text": "Auto-approve  specific Permission Prompt", "level": 2}]},
        {"filename": "many.md", "title": "Many", "headings": [{"text": f"Retry delay {i}", "level": 3} for i in range(90)]},
        {"filename": "odd.md", "title": "Odd", "headings": [{"text": "a\\nb", "level": 2}, {"text": None, "level": 2}]},
    ]
    path = tmp_path / "search_index.json"
    path.write_text(json.dumps({"pages": pages}))
    return path


def search(index, *phrases):
    r = subprocess.run(["bash", str(SCRIPT), *phrases], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin:/usr/local/bin", "CLAUDE_DOCS_INDEX": str(index)})
    return r.returncode, r.stdout.splitlines(), r.stderr


def test_finds_a_section_by_the_docs_phrase(index):
    rc, lines, _ = search(index, "permission prompts")
    assert rc == 0
    assert lines == ["channels.md\tRelay permission prompts",
                     "hooks.md\tAuto-approve  specific Permission Prompt"]


@pytest.mark.parametrize("phrase", ["PERMISSION PROMPT", "  permission   prompts ", "Permission Prompts"])
def test_case_spacing_and_plural_do_not_matter(index, phrase):
    rc, lines, _ = search(index, phrase)
    assert rc == 0 and "channels.md\tRelay permission prompts" in lines


def test_page_titles_are_searched_too(index):
    assert search(index, "channels reference")[1] == ["channels.md\tChannels reference"]


def test_several_phrases_are_alternatives(index):
    _, lines, _ = search(index, "reply tool", "pretooluse")
    assert lines == ["channels.md\tReply tool", "hooks.md\tPreToolUse"]


def test_no_match_exits_1_with_no_output(index):
    assert search(index, "nothing like this") == (1, [], "")


def test_long_output_is_capped_and_says_how_much_is_left(index):
    rc, lines, _ = search(index, "retry delay")
    assert rc == 0 and len(lines) == 81
    assert lines[-1] == "(10 more matches not shown: use a longer phrase)"


@pytest.mark.parametrize("phrases", [[], [""], ["   "]])
def test_no_phrase_is_a_usage_error(index, phrases):
    assert search(index, *phrases)[0] == 2


def test_a_missing_or_broken_index_is_an_error(tmp_path):
    assert search(tmp_path / "absent.json", "x")[0] == 2
    bad = tmp_path / "bad.json"
    bad.write_text('{"pages": 3}')
    assert search(bad, "x")[0] == 2


def test_phrases_are_text_not_code(index, tmp_path):
    canary = tmp_path / "ran"
    for phrase in [f"$(touch {canary})", f"`touch {canary}`", "a\\nb", "'; touch x; '", "--help"]:
        rc, _, err = search(index, phrase)
        assert rc in (0, 1), err
    assert not canary.exists()
    # A backslash stays a backslash: "a\nb" matches the heading with a literal backslash.
    assert search(index, "a\\nb")[1] == ["odd.md\ta\\nb"]


def test_a_long_phrase_also_matches_by_two_neighbouring_words(index):
    # "permission prompt tool" is not in "Relay permission prompts", but "permission prompt" is.
    rc, lines, _ = search(index, "permission prompt tool")
    assert rc == 0 and "channels.md\tRelay permission prompts" in lines


def test_filler_words_never_form_a_pair(index, tmp_path):
    path = tmp_path / "filler.json"
    path.write_text(json.dumps({"pages": [{"filename": "f.md", "title": "How to",
                                           "headings": [{"text": "to the", "level": 2}]}]}))
    assert search(path, "how to the hooks")[0] == 1
