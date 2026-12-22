"""Contract tests for plugin/skills/claude-docs/scripts/content-search.sh (offline).

The fixture index is invented: titles, headings and terms are placeholder words
written for this test, never documentation text.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SEARCH = (
    Path(__file__).parent.parent.parent
    / "plugin" / "skills" / "claude-docs" / "scripts" / "content-search.sh"
)

pytestmark = pytest.mark.skipif(
    not shutil.which("jq") or not shutil.which("bash"), reason="requires jq + bash"
)


def _path():
    # The system directories come first, so bash and sort are the system ones
    # (bash 3.2 and BSD sort on macOS); jq's own directory is appended for a
    # jq that lives elsewhere, such as Homebrew's.
    return os.pathsep.join(["/usr/bin", "/bin", os.path.dirname(shutil.which("jq") or "/usr/bin/jq")])


def test_header_gives_identifier_shapes_not_real_names():
    # The header names the identifier shapes the code keeps, never a real setting.
    text = SEARCH.read_text()
    header = " ".join(line.lstrip("# ") for line in text.split("\nset -uo pipefail")[0].splitlines())
    examples = re.search(r"an identifier typed whole \(([^)]*)\)", header).group(1).split(", ")
    kept = re.search(r"\n# Identifiers are also kept whole, lowercased, for the cache search below:"
                     r"\n# (.*), without edge punctuation\.", text).group(1)
    assert examples and set(examples) <= set(re.split(r", | and ", kept)), (examples, kept)


def _page(i: int, title: str, terms: dict) -> dict:
    return {
        "filename": f"claude-code__fixture-page-{i:04d}.md",
        "id": f"claude-code/fixture-page-{i:04d}",
        "title": title,
        "category": "claude_code",
        "url": f"https://code.claude.com/docs/en/fixture-page-{i:04d}",
        "headings": [{"text": title, "level": 1}],
        "terms": terms,
        "word_count": 100,
    }


@pytest.fixture()
def env(tmp_path):
    """A big index: every page matches the query, and the candidate list the
    inner sort emits is far larger than a pipe buffer, so `head -20` closes
    the pipe long before sort has finished writing."""
    pages = [
        _page(i, f"Widget gadget {i:04d} " + "filler " * 12, {"widget": 5, "gadget": 2})
        for i in range(1500)
    ]
    pages.append(_page(9999, "Lonely sprocket page", {"sprocket": 3}))
    index = tmp_path / "search_index.json"
    index.write_text(json.dumps({"schema_version": 2, "pages": pages}))
    cache = tmp_path / "cache"  # absent: strategy 1 only
    return {
        "PATH": _path(),
        "CLAUDE_DOCS_INDEX": str(index),
        "CLAUDE_DOCS_CACHE_DIR": str(cache),
    }


def run_search(env, *args):
    return subprocess.run(
        ["bash", str(SEARCH), *args], env=env, capture_output=True, text=True, timeout=60
    )


class TestQuietPipelines:
    def test_broad_query_emits_no_stderr(self, env):
        r = run_search(env, "widget")
        assert r.returncode == 0
        assert r.stderr == "", r.stderr
        lines = r.stdout.splitlines()
        assert len(lines) == 20
        assert all(line.count("\t") == 2 for line in lines)
        assert len(set(_ranked(r))) == len(lines)

    def test_reader_closing_early_emits_no_stderr(self, env, tmp_path):
        err = tmp_path / "stderr.txt"
        r = subprocess.run(
            ["bash", "-c", f'"$0" widget 2>"{err}" | head -c 1 >/dev/null; echo "${{PIPESTATUS[0]}}"',
             str(SEARCH)],
            env=env, capture_output=True, text=True, timeout=60,
        )
        assert r.stdout.strip() == "0", r.stdout
        assert err.read_text() == "", err.read_text()

    def test_narrow_query_still_finds_the_page(self, env):
        r = run_search(env, "sprocket")
        assert r.returncode == 0 and r.stderr == ""
        assert r.stdout.splitlines() == [
            "claude-code__fixture-page-9999.md\tLonely sprocket page\t"
            + r.stdout.splitlines()[0].split("\t")[2]
        ]


class TestGrepFallback:
    def test_fallback_over_cache_is_quiet(self, tmp_path):
        """Every cached page matches, and the ranked list the second sort
        emits (one count and full path per page) is far larger than a pipe
        buffer, so `head -20` closes the pipe long before that sort has
        finished writing. The names stay short enough that the script's
        `*.md` glob fits within macOS's argument-size limit."""
        cache = tmp_path / "cache"
        cache.mkdir()
        for i in range(2500):
            (cache / f"claude-code__fixture-placeholder-widget-page-{i:05d}.md").write_text(
                "placeholder line about widgets\n"
            )
        env = {
            "PATH": _path(),
            "CLAUDE_DOCS_INDEX": str(tmp_path / "missing.json"),
            "CLAUDE_DOCS_CACHE_DIR": str(cache),
        }
        r = run_search(env, "widgets")
        assert r.returncode == 0
        assert r.stderr == "", r.stderr
        lines = r.stdout.splitlines()
        assert len(lines) == 20 and all(line.split("\t")[1] == "" for line in lines)


def _index(tmp_path, pages):
    index = tmp_path / "ranking_index.json"
    index.write_text(json.dumps({"schema_version": 2, "pages": pages}))
    return {"PATH": _path(), "CLAUDE_DOCS_INDEX": str(index),
            "CLAUDE_DOCS_CACHE_DIR": str(tmp_path / "no-cache")}


def _ranked(r):
    return [line.split("\t")[0] for line in r.stdout.splitlines()]


class TestRanking:
    @pytest.mark.parametrize(("topic", "stem"), [("sessions", "session"), ("examples", "exampl")])
    def test_specific_guide_beats_broad_sdk_references(self, tmp_path, topic, stem):
        """The inline skill reads at most three hits. Several references mention
        the topic frequently, but only the guide names it in its path."""
        guide = _page(1, f"Working with {topic}", {"agent": 1, "sdk": 1})
        guide.update(filename=f"claude-code__agent-sdk__{topic}.md", category="agent_sdk")
        pages = [guide]
        for i in range(2, 8):
            ref = _page(i, f"Agent SDK reference {i}", {"agent": 300, "sdk": 200, stem: 250})
            ref.update(filename=f"claude-code__agent-sdk__reference-{i}.md", category="agent_sdk",
                       headings=[{"text": f"Agent SDK {topic}", "level": 2}] * 20)
            pages.append(ref)
        env = _index(tmp_path, pages)
        result = run_search(env, "agent", "sdk", topic)
        assert result.returncode == 0 and result.stderr == ""
        assert guide["filename"] in _ranked(result)[:3]
        assert run_search(env, topic, "SDK", "agent", topic).stdout == result.stdout

    def test_path_match_uses_complete_words_and_keeps_other_products(self, tmp_path):
        guide = _page(1, "Calendar guide", {"calendar": 3})
        guide.update(filename="docs__en__team-kit__calendar.md", category="core_documentation")
        near = _page(2, "Team kit", {"calendar": 4, "kit": 5, "team": 6})
        near["filename"] = "claude-code__team-kitchen__calendar.md"
        env = _index(tmp_path, [near, guide])
        assert _ranked(run_search(env, "team", "kit", "calendar")) == [guide["filename"], near["filename"]]

    @pytest.mark.parametrize("filename,title", [
        ("claude-code__calendar.md", "Plan your week"),
        ("docs__en__calendar.md", "Plan your week"),
        ("docs__en__tools__calendar.md", "Calendar"),
    ])
    def test_single_topic_survives_many_compound_names(self, tmp_path, filename, title):
        guide = _page(1, title, {"calendar": 3})
        guide["filename"] = filename
        pages = [guide]
        for i in range(2, 25):
            ref = _page(i, "Calendar integrations", {"calendar": 300})
            ref["filename"] = f"docs__en__api__calendar-integrations-{i}.md"
            ref["headings"] = [{"text": "Calendar", "level": 2}] * 10
            pages.append(ref)
        assert _ranked(run_search(_index(tmp_path, pages), "calendar"))[0] == filename

    def test_cross_product_query_keeps_both_guides(self, tmp_path):
        cli = _page(1, "CLI hooks", {"hook": 3})
        cli["filename"] = "claude-code__hooks.md"
        sdk = _page(2, "Agent SDK hooks", {"hook": 3})
        sdk.update(filename="claude-code__agent-sdk__hooks.md", category="agent_sdk")
        others = [_page(i, "Hook reference", {"hook": 20}) for i in range(3, 8)]
        env = _index(tmp_path, [cli, sdk, *others])
        assert set(_ranked(run_search(env, "cli", "agent", "sdk", "hooks"))[:3]) >= {
            cli["filename"], sdk["filename"]
        }

    def test_unrelated_title_does_not_get_the_full_path_bonus(self, tmp_path):
        guide = _page(1, "Configure your team", {"team": 2, "configure": 2})
        guide["filename"] = "docs__en__team__configuration.md"
        stale = _page(2, "Signing in", {"team": 2})
        stale["filename"] = "docs__en__teams__hosted__configure.md"
        env = _index(tmp_path, [stale, guide])
        assert _ranked(run_search(env, "Configure your team"))[0] == guide["filename"]

    def test_question_can_match_the_heading_without_naming_the_page(self, tmp_path):
        guide = _page(1, "Conversations", {"chat": 3})
        guide["headings"] = [{"text": "Resume an earlier chat", "level": 2}]
        noise = _page(2, "Chat formats", {"chat": 20})
        env = _index(tmp_path, [noise, guide])
        assert _ranked(run_search(env, "How do I resume a chat?"))[0] == guide["filename"]

    def test_title_page_outranks_a_long_page_with_more_hits(self, tmp_path):
        """The old scorer added sqrt(term count) x2 with no length limit, so a
        500,000-word page that says "rotor" 900 times beat the page titled
        "Rotor tuning". Term counts are now saturated and length-normalised."""
        short = _page(1, "Rotor tuning", {"rotor": 6, "blade": 2})
        short["word_count"] = 400
        long_page = _page(2, "Assembly reference", {"rotor": 900, "bolt": 800})
        long_page["word_count"] = 500000
        long_page["headings"] = [{"text": f"Part {i}", "level": 3} for i in range(2000)]
        others = [_page(10 + i, f"Spare part {i}", {"bolt": 3}) for i in range(40)]
        r = run_search(_index(tmp_path, [long_page, short, *others]), "rotor")
        assert r.returncode == 0 and r.stderr == "", r.stderr
        assert _ranked(r)[:2] == ["claude-code__fixture-page-0001.md", "claude-code__fixture-page-0002.md"]

    def test_page_matching_every_keyword_comes_first(self, tmp_path):
        both = _page(1, "Gear ratio", {"gear": 2, "ratio": 2})
        one = _page(2, "Gear gear gear", {"gear": 40})
        r = run_search(_index(tmp_path, [one, both]), "gear", "ratio")
        assert _ranked(r)[0] == "claude-code__fixture-page-0001.md"

    def test_scores_are_sorted_rounded_and_ties_break_on_filename(self, tmp_path):
        pages = [_page(i, "Same sprocket", {"sprocket": 3}) for i in (3, 1, 2)]
        r = run_search(_index(tmp_path, pages), "sprocket")
        lines = [line.split("\t") for line in r.stdout.splitlines()]
        assert [f for f, _, _ in lines] == [f"claude-code__fixture-page-{i:04d}.md" for i in (1, 2, 3)]
        assert len({s for _, _, s in lines}) == 1
        assert all(len(s.partition(".")[2]) <= 2 for _, _, s in lines)
        assert lines[0][1] == "Same sprocket"  # titles keep their case


class TestQueryParsing:
    def test_every_line_of_a_multi_line_argument_is_searched(self, env):
        """`read -ra` used to keep only the first line of each argument."""
        r = run_search(env, "zzqq\nsprocket")
        assert r.returncode == 0 and r.stderr == ""
        assert _ranked(r) == ["claude-code__fixture-page-9999.md"]

    def test_stop_words_are_dropped_when_other_words_remain(self, tmp_path):
        target = _page(1, "Lonely sprocket page", {"sprocket": 3})
        noise = _page(2, "Notes on the widget", {"widget": 3})
        r = run_search(_index(tmp_path, [noise, target]), "how", "do", "the", "sprocket")
        assert _ranked(r) == ["claude-code__fixture-page-0001.md"]

    def test_use_is_kept_as_a_keyword(self, tmp_path):
        tools = _page(1, "Tools reference", {"tool": 3})
        tool_use = _page(2, "Tool use overview", {"tool": 3})
        r = run_search(_index(tmp_path, [tools, tool_use]), "tool", "use")
        assert _ranked(r)[0] == "claude-code__fixture-page-0002.md"

    def test_a_query_of_only_stop_words_still_searches(self, tmp_path):
        page = _page(1, "Notes on the widget", {"widget": 3})
        r = run_search(_index(tmp_path, [page]), "the")
        assert _ranked(r) == ["claude-code__fixture-page-0001.md"]

    def test_only_the_first_64_distinct_keywords_are_used(self, env):
        """A pasted log is cut to 64 distinct keywords, so its cost stays bounded."""
        filler = [f"zz{i:03d}" for i in range(63)]
        assert _ranked(run_search(env, *filler, "zz000", "sprocket")) == [
            "claude-code__fixture-page-9999.md"]  # repeats do not use up the cap
        r = run_search(env, *filler, "zzlast", "sprocket")
        assert r.returncode == 1 and "No search index or cache found" in r.stderr

    def test_stop_words_match_the_indexer(self):
        import re
        import sys
        sys.path.insert(0, str(SEARCH.parents[4] / "scripts"))
        import build_search_index as bsi

        text = SEARCH.read_text()
        listed = re.search(r'split\("(.*?)", s, " "\)', text, re.S).group(1)
        words = set(re.sub(r'"\s*\\\s*"', " ", listed).split())
        assert "use" not in words  # kept on purpose: "tool use", "computer use"
        assert words | {"use"} == bsi.STOP_WORDS


class TestGrepFallbackQueries:
    def _env(self, tmp_path):
        cache = tmp_path / "cache"
        cache.mkdir()
        (cache / "claude-code__alpha.md").write_text("placeholder sprocket line\n")
        (cache / "claude-code__beta.md").write_text("placeholder widget line\n")
        return {"PATH": _path(), "CLAUDE_DOCS_INDEX": str(tmp_path / "missing.json"),
                "CLAUDE_DOCS_CACHE_DIR": str(cache)}

    def test_fallback_searches_every_line(self, tmp_path):
        r = run_search(self._env(tmp_path), "zzqq\nsprocket")
        assert r.returncode == 0 and r.stderr == ""
        assert _ranked(r) == ["claude-code__alpha.md"]

    def test_fallback_uses_the_same_keyword_cap(self, tmp_path):
        filler = [f"zz{i:03d}" for i in range(64)]
        r = run_search(self._env(tmp_path), *filler, "sprocket")
        assert r.returncode == 0 and r.stdout == "" and r.stderr == ""


class TestCacheLookup:
    """The index keeps 50 terms a page and drops code, so an identifier such as
    ZORBLAX_FLIM_FLAG is in no term list. Words the index matches nowhere, and
    identifiers typed whole, are counted in the cached pages instead."""

    def _root(self, tmp_path, cache=True):
        tmp_path.mkdir(parents=True, exist_ok=True)
        ref = _page(1, "Gizmo reference", {"gizmo": 50, "flag": 12})
        ref["word_count"] = 20000
        log = _page(40, "Gizmo changelog", {"gizmo": 5})
        log["word_count"] = 50000
        short = [_page(i, f"Flag basics {i}", {"flag": 3}) for i in range(2, 31)]
        numbers = [_page(50, "Status notes", {"status": 2}), _page(51, "Error notes", {"error": 2})]
        env = _index(tmp_path, [ref, log, *short, *numbers])
        if cache:
            root = tmp_path / "cache"
            root.mkdir()
            pages = {
                1: "| `ZORBLAX_FLIM_FLAG` | Turns the gizmo off |\nSet ZORBLAX_FLIM_FLAG to skip zorblax checks.\n"
                   "| `--wobble-depth` | Sets the wobble |\n| `--zap-count <n>` | Sets the zaps |\n"
                   "### `gizmo.sprocketLimit`\n### `zorblaxMode`\n",
                # The last line is a decoy: a row for gizmo.sprocketLimit if the dot matched any character.
                40: "Fixed ZORBLAX_FLIM_FLAG, --wobble-depth, --zap-count, gizmo.sprocketLimit and zorblaxMode.\n" * 5
                    + "| `gizmoXsprocketLimit` | Decoy row |\n",
                50: "status 429 returned\n",
                51: "error 14290 logged\n",
            }
            for i in range(2, 31):
                pages[i] = "placeholder flag line\n"
            for i, text in pages.items():
                (root / f"claude-code__fixture-page-{i:04d}.md").write_text(text)
            (root / "claude-code__fixture-stray.md").write_text("ZORBLAX_FLIM_FLAG\n" * 9)
            env["CLAUDE_DOCS_CACHE_DIR"] = str(root)
        return env

    def _logged_grep(self, tmp_path, env):
        """Put a grep first on PATH that logs each call, then runs the real one."""
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        stub = bin_dir / "grep"
        stub.write_text(f'#!/bin/sh\necho "$*" >> "$GREP_LOG"\nexec {shutil.which("grep")} "$@"\n')
        stub.chmod(0o755)
        log = tmp_path / "grep.log"
        return dict(env, PATH=f"{bin_dir}{os.pathsep}{env['PATH']}", GREP_LOG=str(log)), log

    def test_identifier_missing_from_the_index_is_found_through_the_cache(self, tmp_path):
        r = run_search(self._root(tmp_path), "ZORBLAX_FLIM_FLAG")
        assert r.returncode == 0 and r.stderr == "", r.stderr
        ranked = _ranked(r)
        # The page whose table row defines it beats the page that only mentions it.
        assert ranked[:2] == ["claude-code__fixture-page-0001.md", "claude-code__fixture-page-0040.md"]
        assert "claude-code__fixture-stray.md" not in ranked  # not in the index
        assert r.stdout.splitlines()[0].split("\t")[1] == "Gizmo reference"

        no_cache = run_search(self._root(tmp_path / "bare", cache=False), "ZORBLAX_FLIM_FLAG")
        assert no_cache.returncode == 0 and no_cache.stderr == ""
        assert _ranked(no_cache)[0] != "claude-code__fixture-page-0001.md"

    @pytest.mark.parametrize("query", ["--wobble-depth", "--zap-count", "gizmo.sprocketLimit", "zorblaxMode"])
    def test_kebab_dotted_and_camel_case_identifiers_are_kept_whole(self, tmp_path, query):
        r = run_search(self._root(tmp_path), query)
        assert r.returncode == 0 and r.stderr == "", r.stderr
        assert _ranked(r)[:2] == ["claude-code__fixture-page-0001.md", "claude-code__fixture-page-0040.md"]
        bare = run_search(self._root(tmp_path / "bare", cache=False), query)
        assert r.stdout != bare.stdout  # the cache path ran

    def test_an_empty_cache_leaves_the_index_ranking_as_it_is(self, tmp_path):
        """A first session, before the cache has synced, ranks from the index alone."""
        empty = self._root(tmp_path / "empty", cache=False)
        (tmp_path / "empty" / "cache").mkdir()
        empty["CLAUDE_DOCS_CACHE_DIR"] = str(tmp_path / "empty" / "cache")
        bare = self._root(tmp_path / "bare", cache=False)
        for query in (["ZORBLAX_FLIM_FLAG"], ["zorblax", "flag"]):
            a, b = run_search(empty, *query), run_search(bare, *query)
            assert a.returncode == b.returncode == 0 and a.stderr == b.stderr == ""
            assert a.stdout == b.stdout and a.stdout

    def test_a_word_missing_from_the_index_is_found_through_the_cache(self, tmp_path):
        r = run_search(self._root(tmp_path), "zorblax", "flag")
        assert r.returncode == 0 and r.stderr == ""
        assert _ranked(r)[0] == "claude-code__fixture-page-0001.md"

    def test_short_or_numeric_words_match_whole_words_only(self, tmp_path):
        r = run_search(self._root(tmp_path), "429")
        assert r.returncode == 0 and r.stderr == ""
        assert _ranked(r) == ["claude-code__fixture-page-0050.md"]

    def test_index_only_path_is_unchanged_when_every_keyword_is_indexed(self, tmp_path):
        with_cache, log = self._logged_grep(tmp_path, self._root(tmp_path))
        bare = self._root(tmp_path / "bare", cache=False)
        a = run_search(with_cache, "gizmo", "flag")
        b = run_search(bare, "gizmo", "flag")
        assert a.returncode == b.returncode == 0 and a.stderr == b.stderr == ""
        assert a.stdout == b.stdout and len(a.stdout.splitlines()) == 20
        assert not log.exists(), log.read_text()  # grep never ran

        run_search(with_cache, "ZORBLAX_FLIM_FLAG")
        assert "zorblax_flim_flag" in log.read_text()

    def test_only_the_first_four_cache_words_are_searched(self, tmp_path):
        env = self._root(tmp_path)
        decoys = [f"QQ_DECOY_{c}" for c in "abcd"]
        first = run_search(env, "ZORBLAX_FLIM_FLAG", *decoys)
        assert _ranked(first)[0] == "claude-code__fixture-page-0001.md"
        last = run_search(env, *decoys, "ZORBLAX_FLIM_FLAG")
        assert last.returncode == 0 and last.stderr == ""
        assert _ranked(last)[0] != "claude-code__fixture-page-0001.md"

    def test_reader_closing_early_on_the_cache_path_is_quiet(self, tmp_path):
        env, log = self._logged_grep(tmp_path, self._root(tmp_path))
        err, first = tmp_path / "stderr.txt", tmp_path / "first.txt"
        for reader in ("head -c 1 >/dev/null", f'head -n 1 >"{first}"'):
            log.unlink(missing_ok=True)
            r = subprocess.run(
                ["bash", "-c", f'"$0" ZORBLAX_FLIM_FLAG 2>"{err}" | {reader}; echo "${{PIPESTATUS[0]}}"',
                 str(SEARCH)],
                env=env, capture_output=True, text=True, timeout=60,
            )
            assert r.stdout.strip() == "0", r.stdout
            assert err.read_text() == "", err.read_text()
            assert "zorblax_flim_flag" in log.read_text()  # the cache was searched
        # The index alone ranks another page first, so this line came from the cache path.
        assert first.read_text().split("\t")[0] == "claude-code__fixture-page-0001.md"

    @pytest.mark.parametrize("mode", [0o000, 0o644])
    def test_a_cache_dir_without_search_permission_is_quiet(self, tmp_path, mode):
        env = self._root(tmp_path)
        cache = Path(env["CLAUDE_DOCS_CACHE_DIR"])
        cache.chmod(mode)
        try:
            for query in ("ZORBLAX_FLIM_FLAG", "QQ_ZIP_ZAP"):  # the second has no index hit
                r = run_search(env, query)
                assert r.returncode == 0 and r.stderr == "", (query, r.stderr)
        finally:
            cache.chmod(0o755)


def _site(tmp_path, pages, texts):
    """The index of `pages`, and a cache holding `texts` ({page number: text})."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    env = _index(tmp_path, pages)
    root = tmp_path / "cache"
    root.mkdir()
    for i, text in texts.items():
        (root / f"claude-code__fixture-page-{i:04d}.md").write_text(text)
    env["CLAUDE_DOCS_CACHE_DIR"] = str(root)
    return env


def _name(i):
    return f"claude-code__fixture-page-{i:04d}.md"


class TestCacheScoring:
    """How cache hits weigh against the index. Identifiers are invented."""

    def test_a_row_listing_the_identifier_among_others_does_not_define_it(self, tmp_path):
        """A row that names it beside other names, or follows it with words, is
        not its definition and cannot outrank a page that uses it on every line."""
        pages = [_page(i, f"Plain notes {i}", {"quibble": 2, "mode": 2}) for i in (1, 2, 3)]
        others = [_page(i, f"Other notes {i}", {"other": 2}) for i in range(4, 24)]
        texts = {1: "| `QUIBBLE_MODE`, `OTHER_MODE` and `THIRD_MODE` | Several modes |\n",
                 2: "| `QUIBBLE_MODE` and its friends | One mode |\n",
                 3: "Set QUIBBLE_MODE to quibble.\n" * 12}
        texts.update({i: "placeholder line\n" for i in range(4, 24)})
        r = run_search(_site(tmp_path, [*pages, *others], texts), "QUIBBLE_MODE")
        assert r.returncode == 0 and r.stderr == "", r.stderr
        assert _ranked(r)[0] == _name(3)

    def test_one_defining_row_does_not_outrank_the_page_about_the_identifier(self, tmp_path):
        """A defining row is a bounded bonus: a long reference page with one row
        for the identifier stays below the page titled after it that uses it often."""
        about = _page(1, "Quibble notes", {"quibble": 2})
        ref = _page(2, "Settings reference", {"setting": 40, "mode": 3})
        ref["word_count"] = 20000
        others = [_page(i, f"Mode notes {i}", {"mode": 2}) for i in range(3, 30)]
        texts = {1: "Set QUIBBLE_MODE before you start.\n" * 30,
                 2: "| `QUIBBLE_MODE` | Turns quibbles on |\n"}
        texts.update({i: "placeholder mode line\n" for i in range(3, 30)})
        r = run_search(_site(tmp_path, [about, ref, *others], texts), "QUIBBLE_MODE")
        assert r.returncode == 0 and r.stderr == "", r.stderr
        assert _ranked(r)[:2] == [_name(1), _name(2)]

    def test_an_identifier_on_most_pages_leaves_the_index_ranking_on_top(self, tmp_path):
        """A header name in every request sample is boilerplate. Its lines count in
        its own column only, so they cannot lift the sample pages over the page the
        index ranks first for its words, even when that page never writes it."""
        target = _page(1, "Api versions", {"version": 5})
        samples = [_page(i, f"Endpoint {i}", {"endpoint": 4}) for i in range(2, 22)]
        others = [_page(i, f"Other notes {i}", {"other": 2}) for i in range(22, 42)]
        texts = {1: "Pick a version with the request header.\n"}
        texts.update({i: "curl -H 'zonk-version: 7'\n" * 3 for i in range(2, 22)})
        texts.update({i: "placeholder line\n" for i in range(22, 42)})
        env = _site(tmp_path, [target, *samples, *others], texts)
        r = run_search(env, "zonk-version")
        assert r.returncode == 0 and r.stderr == "", r.stderr
        assert _ranked(r)[0] == _name(1)
        assert _name(2) in _ranked(r)  # found only in the cache

    def test_an_identifier_weighs_as_much_as_the_words_it_splits_into(self, tmp_path):
        """The page that uses ZIP_ZAP_LIMIT beats pages titled with one of its words."""
        target = _page(1, "Environment reference", {"environment": 9, "zip": 2})
        target["word_count"] = 3000
        noise = [_page(i, f"Limit styles {i}", {"limit": 4}) for i in range(2, 8)]
        others = [_page(i, f"Other notes {i}", {"other": 2}) for i in range(8, 28)]
        texts = {1: "Set ZIP_ZAP_LIMIT=4.\nUse ZIP_ZAP_LIMIT to cap zaps.\n"}
        texts.update({i: "placeholder line\n" for i in range(2, 28)})
        r = run_search(_site(tmp_path, [target, *noise, *others], texts), "ZIP_ZAP_LIMIT")
        assert r.returncode == 0 and r.stderr == "", r.stderr
        assert _ranked(r)[0] == _name(1)

    def test_a_ranked_page_missing_from_the_cache_keeps_the_index_ranking(self, tmp_path):
        """A sync still running, or a page that failed to download, leaves a page
        the index ranks with no cache file. That query keeps the index ranking;
        a query whose ranked pages are all cached still searches the cache."""
        guide = _page(1, "Quibble guide", {"quibble": 5})
        notes = _page(2, "Mode notes", {"mode": 2})
        others = [_page(i, f"Other notes {i}", {"other": 2}) for i in range(3, 20)]
        texts = {2: "Set QUIBBLE_MODE here.\nThe zorbo line.\n"}
        texts.update({i: "placeholder line\n" for i in range(3, 20)})
        env = _site(tmp_path / "partial", [guide, notes, *others], texts)
        bare = dict(env, CLAUDE_DOCS_CACHE_DIR=str(tmp_path / "no-cache"))
        a, b = run_search(env, "QUIBBLE_MODE"), run_search(bare, "QUIBBLE_MODE")
        assert a.returncode == b.returncode == 0 and a.stderr == b.stderr == ""
        assert a.stdout == b.stdout and _ranked(a)[0] == _name(1)

        r = run_search(env, "zorbo")  # the index ranks no page for it
        assert r.returncode == 0 and r.stderr == ""
        assert r.stdout.split("\t")[:2] == [_name(2), "Mode notes"]  # a title: not the grep fallback
