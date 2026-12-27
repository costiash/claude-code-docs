"""Generalized property tests covering the bug history of verification hooks
(report-check.sh, answer-check.sh, lib-check.sh), hooks.json, and router/skill/agent
quoting, cache-dir, domain, and identity contracts.

Complements test_hook_properties.py, test_claim_properties.py, and
test_audit_properties.py using deterministic stdlib generative fuzzing
(random.Random) — zero third-party deps, zero network calls, fast execution.
"""

from __future__ import annotations

import calendar
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import random
import re
import shlex
import shutil
import subprocess

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGIN_DIR = REPO_ROOT / "plugin"
HOOKS_DIR = PLUGIN_DIR / "hooks"
HOOKS_JSON = HOOKS_DIR / "hooks.json"
LIB_CHECK = HOOKS_DIR / "lib-check.sh"
REPORT_CHECK = HOOKS_DIR / "report-check.sh"
ANSWER_CHECK = HOOKS_DIR / "answer-check.sh"
SYNC_DOCS = HOOKS_DIR / "sync-docs.sh"
SKILLS_DIR = PLUGIN_DIR / "skills"
AGENTS_DIR = PLUGIN_DIR / "agents"
PLUGIN_JSON = PLUGIN_DIR / ".claude-plugin" / "plugin.json"
MARKETPLACE_JSON = REPO_ROOT / ".claude-plugin" / "marketplace.json"

HAS_JQ = bool(shutil.which("jq"))
HAS_BASH = bool(shutil.which("bash"))

pytestmark = pytest.mark.skipif(not (HAS_BASH and HAS_JQ), reason="requires bash and jq")

HOOKS_URL = "https://code.claude.com/docs/en/hooks"
MEMORY_URL = "https://code.claude.com/docs/en/memory"
SDK_SESS_URL = "https://code.claude.com/docs/en/agent-sdk/sessions"
SDK_STORE_URL = "https://code.claude.com/docs/en/agent-sdk/session-storage"
API_URL = "https://platform.claude.com/docs/en/api/messages"

EV_LINE = "Exit code 2 blocks the tool call and shows stderr."
EV = f'`claude-code__hooks.md:4` "{EV_LINE}"'


def _hook_env(tmp_path: Path) -> tuple[dict[str, str], Path, Path, Path]:
    clone = tmp_path / "clone"
    clone.mkdir(parents=True, exist_ok=True)
    pages = [
        {"filename": "claude-code__hooks.md", "url": HOOKS_URL, "title": "Hooks reference"},
        {"filename": "claude-code__memory.md", "url": MEMORY_URL, "title": "Memory"},
        {"filename": "claude-code__sdk-sessions.md", "url": SDK_SESS_URL, "title": "SDK sessions"},
        {"filename": "claude-code__sdk-storage.md", "url": SDK_STORE_URL, "title": "SDK storage"},
        {"filename": "docs__en__api__messages.md", "url": API_URL, "title": "Messages API"},
    ]
    (clone / "paths_manifest.json").write_text(json.dumps({"pages": pages}), encoding="utf-8")
    cache = tmp_path / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "claude-code__hooks.md").write_text(
        f"# Hooks\n\n* [Command hooks](#cmd): run a **shell command** on events.\n{EV_LINE}\n",
        encoding="utf-8",
    )
    tmp = tmp_path / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "TMPDIR": str(tmp),
        "CLAUDE_DOCS_CLONE": str(clone),
        "CLAUDE_DOCS_CACHE_DIR": str(cache),
    }
    return env, clone, cache, tmp / f"live-docs-{os.getuid()}"


def _run_hook(script: Path, payload: dict | str, env: dict[str, str]) -> dict | None:
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    r = subprocess.run(["bash", str(script)], input=raw, env=env,
                       capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, f"{script.name} exited {r.returncode}: {r.stderr}"
    return json.loads(r.stdout) if r.stdout.strip() else None


def _make_tx(
    path: Path,
    commands: list[str],
    user_messages: list[str | list[dict]] | None = None,
    tool_results: list[str] | None = None,
) -> str:
    msgs = user_messages if user_messages is not None else ["Research hooks behavior"]
    lines = [{"type": "user", "message": {"content": m}} for m in msgs]
    for c in commands:
        lines.append({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": c}}
        ]}})
    for tr in (tool_results or []):
        lines.append({"type": "user", "message": {"content": [
            {"type": "tool_result", "content": tr}
        ]}})
    path.write_text("".join(json.dumps(l) + "\n" for l in lines), encoding="utf-8")
    return str(path)


# ---------------------------------------------------------------------------
# 1. lib-check.sh core primitive property tests
# ---------------------------------------------------------------------------


def test_prop_safe_id_containment_charset_and_length_cap(tmp_path):
    """Universal invariant: safe_id maps ANY session_id or agent_id (traversals,
    slashes, control chars, quotes, >200 chars, empty) into ^[A-Za-z0-9_-]{0,80}$
    and hook execution with adversarial IDs never creates files outside
    $TMPDIR/live-docs-<uid>/.

    Generalizes: v3.0.0 hook state isolation & safe_id sanitization (9de07e08).
    """
    rng = random.Random(5101)
    adversarial = [
        "",
        "..",
        "../../etc/passwd",
        "/tmp/escape",
        "a/b/c",
        "id with spaces\tand\nnewlines",
        "$(touch /tmp/pwn)",
        'quote"and\'tick`',
        "x" * 250,
        "unicode-é-日本語-id",
    ]
    chars = list("abcXYZ09_-. /\\\t\n'\"$`!@#%^&*()+={}[]|;:<>?,~")
    for _ in range(70):
        adversarial.append("".join(rng.choice(chars) for _ in range(rng.randint(1, 140))))

    cmd = (
        f'source {shlex.quote(str(LIB_CHECK))}\n'
        'for arg in "$@"; do printf "%s\\0" "$(safe_id "$arg")"; done\n'
    )
    r = subprocess.run(["bash", "-c", cmd, "_", *adversarial], capture_output=True, text=True, timeout=15)
    assert r.returncode == 0, r.stderr
    outs = r.stdout.split("\0")[:-1]
    assert len(outs) == len(adversarial)
    for raw, safe in zip(adversarial, outs):
        assert re.fullmatch(r"[A-Za-z0-9_-]{0,80}", safe), f"unsafe id for {raw!r}: {safe!r}"
        assert "/" not in safe and ".." not in safe

    # End-to-end containment: adversarial session_id/agent_id never escape state_dir
    env, _, _, state = _hook_env(tmp_path)
    tx = _make_tx(tmp_path / "tx.jsonl", ["section-search.sh 'hooks'"])
    for sid in ("../../outside", "../sibling/escape", "a/b\nc"):
        _run_hook(REPORT_CHECK, {
            "session_id": sid, "agent_id": "../agent/../../bad",
            "agent_type": "live-docs:docs-researcher",
            "last_assistant_message": " ", "agent_transcript_path": tx,
        }, env)
    created_in_tmp = list((tmp_path / "tmp").iterdir())
    assert created_in_tmp == [state], f"files created outside state dir: {created_in_tmp}"


def test_prop_quotes_not_in_pages_normalization_window_and_traversal_safety(tmp_path):
    """Universal invariant: quotes_not_in_pages accepts quotes within +-3 lines
    regardless of case, spacing, inline links, backticks, or emphasis; rejects
    quotes shifted >=4 lines away or with altered words; and EVIDENCE_ERE never
    matches filenames containing '/' (preventing cache escape).

    Generalizes: v3.0.0 cached-page evidence quote verification (9de07e08).
    """
    rng = random.Random(5102)
    cache = tmp_path / "cache"
    cache.mkdir()
    secret = tmp_path / "outside.md"
    secret.write_text("super secret outside line content\n")

    # Build a 40-line synthetic page with markdown formatting on every line
    words_pool = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "gamma", "hotel", "india", "juliet"]
    plain_lines = []
    md_lines = []
    for i in range(40):
        w = [f"{rng.choice(words_pool)}{i}" for _ in range(5)]
        plain_lines.append(" ".join(w))
        md_lines.append(f"* [{w[0].upper()}](#sec-{i}) **{w[1]}** `{w[2]}`   {w[3]} {w[4]}")
    (cache / "claude-code__synth.md").write_text("\n".join(md_lines) + "\n")

    # Generate 40 valid (within +-3) and invalid (>=4 away or wrong words) citations
    checks: list[tuple[str, bool, str]] = []
    for _ in range(20):
        line_no = rng.randint(5, 35)
        delta = rng.randint(-3, 3)
        cited_line = line_no + delta
        # Perturb case and internal whitespace of quote
        q = plain_lines[line_no - 1]
        q_mod = "  ".join(tok.upper() if rng.random() < 0.4 else tok for tok in q.split())
        ev = f'`claude-code__synth.md:{cited_line}` "{q_mod}"'
        checks.append((ev, True, f"valid-delta-{delta}"))

    for _ in range(15):
        line_no = rng.randint(10, 30)
        delta = rng.choice([-6, -5, -4, 4, 5, 6])
        q = plain_lines[line_no - 1]
        ev = f'`claude-code__synth.md:{line_no + delta}` "{q}"'
        checks.append((ev, False, f"far-delta-{delta}"))

    # Altered word at exact line must fail
    checks.append((f'`claude-code__synth.md:10` "{plain_lines[9]} FABRICATED"', False, "altered"))
    # Path traversal filename must NOT match EVIDENCE_ERE and never inspect outside.md
    checks.append(('`../outside.md:1` "wrong text that would fail if read"', True, "traversal-ignored"))

    script = (
        f'source {shlex.quote(str(LIB_CHECK))}\n'
        f'cache={shlex.quote(str(cache))}\n'
        'for ev in "$@"; do\n'
        '  out=$(printf "%s\\n" "$ev" | quotes_not_in_pages "$cache")\n'
        '  [ -z "$out" ] && echo OK || echo FAIL\n'
        'done\n'
    )
    r = subprocess.run(["bash", "-c", script, "_", *[c[0] for c in checks]],
                       capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stderr
    results = r.stdout.splitlines()
    assert len(results) == len(checks)
    for (ev, should_pass, label), got in zip(checks, results):
        assert (got == "OK") is should_pass, f"{label}: ev={ev!r} got={got}"


def test_prop_unknown_doc_links_anchor_stripping_and_host_scoping(tmp_path):
    """Universal invariant: unknown_doc_links returns the EXACT sorted set of
    unlisted (code|platform).claude.com base URLs (with #anchors stripped),
    never flags manifest URLs with arbitrary #anchors, and never flags third-party URLs.

    Generalizes: v3.0.0 manifest link verification (9de07e08).
    """
    rng = random.Random(5103)
    manifest_urls = [f"https://{rng.choice(['code', 'platform'])}.claude.com/docs/en/page-{i}" for i in range(15)]
    manifest = tmp_path / "paths_manifest.json"
    manifest.write_text(json.dumps({"pages": [{"url": u} for u in manifest_urls]}))

    for trial in range(25):
        doc_lines = []
        expected_bad: set[str] = set()
        # Add random known URLs with random anchors
        for u in rng.sample(manifest_urls, rng.randint(1, 5)):
            anchor = f"#sec-{rng.randint(1, 99)}" if rng.random() < 0.6 else ""
            doc_lines.append(f"- [Known]({u}{anchor})")
        # Add random unknown Claude docs URLs with random anchors
        for j in range(rng.randint(0, 4)):
            host = rng.choice(["code", "platform"])
            base = f"https://{host}.claude.com/docs/en/missing-{trial}-{j}"
            anchor = f"#a{j}" if rng.random() < 0.5 else ""
            doc_lines.append(f"- [Unknown]({base}{anchor})")
            expected_bad.add(base)
        # Add random third-party URLs (must always be ignored)
        for ext in ("https://github.com/anthropics/claude-code", "https://example.org/docs#h"):
            doc_lines.append(f"- [Ext]({ext})")

        cmd = f'source {shlex.quote(str(LIB_CHECK))} && unknown_doc_links {shlex.quote(str(manifest))}'
        r = subprocess.run(["bash", "-c", cmd], input="\n".join(doc_lines) + "\n",
                           capture_output=True, text=True, timeout=15)
        assert r.returncode == 0, r.stderr
        got = set(r.stdout.splitlines())
        assert got == expected_bad, f"trial {trial}: got={got} != expected={expected_bad}"


def test_prop_audit_summary_problems_counts_diffs_and_scope_layout(tmp_path):
    """Universal invariant: audit_summary_problems flags (1) any category whose
    explicit summary count disagrees with top-level non-None bullets (ignoring
    nested bullets and fenced code decoys), (2) any fenced diff block that
    duplicates a retained JSON array string (across indentation/commas/deletions,
    ignoring non-diff fences), and (3) any Scope: line lacking one of the 5
    canonical git layout phrases.

    Generalizes: v3.0.0+ audit count reconciliation, duplicate diff array values,
    and Scope git-layout preservation (4bf87b49, a7ac4f26).
    """
    rng = random.Random(5104)
    cats = ["Invalid", "Deprecated/superseded", "Security", "Missing recommended", "Fine"]
    layouts = [
        "the root of its git repository",
        "a subdirectory of the git repository at /repo",
        "a linked worktree",
        "not in a git repository",
        "a folder whose git layout was not checked",
    ]

    for trial in range(30):
        counts = {c: rng.randint(0, 4) for c in cats}
        bad_count_cat = rng.choice(cats) if trial % 3 == 1 else None
        has_dup_diff = (trial % 4 == 2)
        bad_scope = (trial % 5 == 3)

        summary_parts = []
        for c in cats:
            shown = counts[c] + (1 if c == bad_count_cat else 0)
            summary_parts.append(f"{shown} {c}")
        summary = "Summary: Audit found " + ", ".join(summary_parts) + "."
        scope = (
            "Scope: /project has parent memory files."
            if bad_scope
            else f"Scope: /project is {rng.choice(layouts)}. Parent memory files: none."
        )

        body_lines = [summary, scope, "", "## Findings"]
        for c in cats:
            body_lines.append(f"### {c}")
            if counts[c] == 0:
                body_lines.append(rng.choice(["None found.", "- None found.", "- none."]))
            else:
                for k in range(counts[c]):
                    body_lines.append(f"- **Item {k}** detail")
                    if rng.random() < 0.6:
                        body_lines.append("  - nested detail bullet (must not count)")
            # Inject decoy code block with fake headings and bullets
            fence = rng.choice(["```", "~~~"])
            body_lines.append(f"{fence}json\n### Security\n- fake bullet\n{fence}")

        # Inject a diff block (either valid replacement or duplicate retained string)
        rule = f"Bash(cmd{trial} info)"
        indent = rng.choice(["", "  ", "\t"])
        dfence = rng.choice(["```", "~~~"])
        if has_dup_diff:
            diff_block = [
                f"{indent}{dfence}diff",
                f'{indent}      "{rule}",',
                f'{indent}-     "removed-rule"',
                f'{indent}+     "{rule}"',
                f"{indent}{dfence}",
            ]
        else:
            diff_block = [
                f"{indent}{dfence}diff",
                f'{indent}-     "{rule}",',
                f'{indent}-     "removed-rule"',
                f'{indent}+     "{rule}"',
                f"{indent}{dfence}",
            ]
        body_lines.extend(diff_block)
        # Also include a non-diff fence with repeated quoted strings (must NEVER trigger duplicate!)
        body_lines.extend([
            "```json",
            '  "same-val",',
            '+ "same-val"',
            "```",
        ])

        cmd = f'source {shlex.quote(str(LIB_CHECK))} && audit_summary_problems'
        r = subprocess.run(["bash", "-c", cmd], input="\n".join(body_lines) + "\n",
                           capture_output=True, text=True, timeout=15)
        assert r.returncode == 0, r.stderr
        probs = r.stdout

        if bad_count_cat:
            assert f"The {bad_count_cat} total must match" in probs, f"trial {trial}: missed count mismatch: {probs!r}"
        else:
            assert "total must match" not in probs, f"trial {trial}: false count mismatch: {probs!r}"
        assert ("duplicate" in probs) is has_dup_diff, f"trial {trial}: dup={has_dup_diff} probs={probs!r}"
        assert ("layout" in probs) is bad_scope, f"trial {trial}: bad_scope={bad_scope} probs={probs!r}"


# ---------------------------------------------------------------------------
# 2. report-check.sh property tests
# ---------------------------------------------------------------------------


def test_prop_report_check_fail_open_and_single_retry_invariant(tmp_path):
    """Universal invariant: report-check.sh ALWAYS exits 0; malformed JSON,
    unknown agent_type, or missing jq NEVER emit a block decision; any single
    (session_id, agent_id) is blocked AT MOST ONCE; stop_hook_active=true is
    never blocked; a new agent_id gets a fresh retry budget.

    Generalizes: v3.0.0 fail-open & single-retry hook contract (9de07e08).
    """
    rng = random.Random(5105)
    env, _, _, _ = _hook_env(tmp_path)
    tx = _make_tx(tmp_path / "tx.jsonl", [])

    # 1. Malformed JSON payloads & random unknown agent_type values fail open
    _, _, _, state = _hook_env(tmp_path)
    state.mkdir(parents=True, exist_ok=True)
    fail_open_calls: list[dict | str] = ["", "   ", "{bad", "[]", "null", "123", '"str"']
    for i in range(15):
        unknown = rng.choice([
            "", "general-purpose", "docs-researcher", "other:docs-researcher",
            f"live-docs:unknown-{i}", f"live-docs:docs-researcher-{i}",
        ])
        fail_open_calls.append({
            "session_id": f"s{i}", "agent_id": f"a{i}", "agent_type": unknown,
            "last_assistant_message": "", "agent_transcript_path": tx,
        })

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda p: _run_hook(REPORT_CHECK, p, env), fail_open_calls))
    assert all(res is None for res in results), f"unexpected block on fail-open input: {results}"

    # 2. Single-retry invariant across all 5 known agents
    agents = [
        "live-docs:docs-researcher", "live-docs:config-auditor",
        "live-docs:feature-scout", "live-docs:migration-guide", "live-docs:fact-checker",
    ]

    def _check_retry(item):
        i, ag = item
        aid = f"retry-agent-{i}"
        first = _run_hook(REPORT_CHECK, {
            "session_id": f"sr{i}", "agent_id": aid, "agent_type": ag,
            "last_assistant_message": " ", "agent_transcript_path": tx, "stop_hook_active": False,
        }, env)
        assert first and first["decision"] == "block"
        second = _run_hook(REPORT_CHECK, {
            "session_id": f"sr{i}", "agent_id": aid, "agent_type": ag,
            "last_assistant_message": " ", "agent_transcript_path": tx, "stop_hook_active": False,
        }, env)
        assert second is None
        active = _run_hook(REPORT_CHECK, {
            "session_id": f"sr{i}", "agent_id": f"fresh-active-{i}", "agent_type": ag,
            "last_assistant_message": " ", "agent_transcript_path": tx, "stop_hook_active": True,
        }, env)
        assert active is None

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_check_retry, enumerate(agents)))


def test_prop_report_check_migration_utc_window_and_calendar_bounds(tmp_path):
    """Universal invariant: migration-guide checklist items pass check_change_dates
    IFF (a) Window UTC has valid lo <= hi matching any transcript Window UTC,
    (b) each non-None checklist bullet uses '- [ ] `file:line` [stamp]' (line>=1),
    and (c) stamp is a real ISO-8601 calendar date/timestamp whose full UTC span
    ([t, t+86399] for date-only, [t, t] for timestamp) lies inside [lo, hi].

    Generalizes: v3.0.0 UTC window bounds & calendar validation (9de07e08).
    """
    rng = random.Random(5106)
    env, _, _, _ = _hook_env(tmp_path)

    def make_report(win_line: str, item_line: str) -> str:
        return (
            f"Summary: 1 item\n{win_line}\n\n"
            f"## Checklist\n{item_line}\n\n"
            f"## Changes considered\nNone.\n\n"
            f"## Sources\n- [Hooks]({HOOKS_URL})\n"
        )

    # 1. Randomized valid windows + boundary timestamps & full-day date-only stamps
    _, _, _, state = _hook_env(tmp_path)
    state.mkdir(parents=True, exist_ok=True)
    trial_specs = []
    for trial in range(30):
        year = rng.choice([2024, 2026, 2028])  # includes leap (2024, 2028) & non-leap (2026)
        month = rng.randint(1, 11)
        day = rng.randint(1, 18)
        lo_hour = rng.choice([0, 6, 12, 18])
        lo = datetime(year, month, day, lo_hour, 0, 0, tzinfo=timezone.utc)
        hi = lo + timedelta(days=rng.randint(3, 10), hours=rng.choice([0, 5, 12]))
        lo_s = lo.strftime("%Y-%m-%dT%H:%M:%SZ")
        hi_s = hi.strftime("%Y-%m-%dT%H:%M:%SZ")
        win = f"Window UTC: {lo_s} to {hi_s}"
        tx = _make_tx(tmp_path / f"mtx_{trial}.jsonl", [], user_messages=[f"Check\n{win}\n"])

        mode = trial % 6
        if mode == 0:
            stamp = rng.choice([lo_s, hi_s])
            should_pass = True
        elif mode == 1:
            bad_dt = rng.choice([lo - timedelta(seconds=1), hi + timedelta(seconds=1)])
            stamp = bad_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            should_pass = False
        elif mode == 2:
            cand_day = (lo + timedelta(days=1)).date()
            d_lo = datetime(cand_day.year, cand_day.month, cand_day.day, 0, 0, 0, tzinfo=timezone.utc)
            d_hi = d_lo + timedelta(seconds=86399)
            stamp = cand_day.strftime("%Y-%m-%d")
            should_pass = (d_lo >= lo and d_hi <= hi)
        elif mode == 3:
            cand_day = lo.date() if lo.hour > 0 else hi.date()
            d_lo = datetime(cand_day.year, cand_day.month, cand_day.day, 0, 0, 0, tzinfo=timezone.utc)
            d_hi = d_lo + timedelta(seconds=86399)
            stamp = cand_day.strftime("%Y-%m-%d")
            should_pass = (d_lo >= lo and d_hi <= hi)
        elif mode == 4:
            stamp = rng.choice(["2026-02-29", "2026-04-31", "2026-13-01", "2026-00-10", "2026-06-32"])
            should_pass = False
        else:
            wider_lo = (lo - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
            win = f"Window UTC: {wider_lo} to {hi_s}"
            stamp = (lo + timedelta(days=1)).strftime("%Y-%m-%dT12:00:00Z")
            should_pass = False
        item = f"- [ ] `src/app.py:{rng.randint(1, 200)}` [{stamp}] Changed. [Hooks]({HOOKS_URL}), {EV}"
        trial_specs.append((trial, mode, win, stamp, item, tx, should_pass))

    def _run_win_trial(spec):
        trial, mode, win, stamp, item, tx, should_pass = spec
        out = _run_hook(REPORT_CHECK, {
            "session_id": f"ms{trial}", "agent_id": f"ma{trial}",
            "agent_type": "live-docs:migration-guide",
            "last_assistant_message": make_report(win, item),
            "agent_transcript_path": tx,
        }, env)
        if should_pass:
            assert out is None, f"trial {trial} (mode={mode}, win={win!r}, stamp={stamp!r}) wrongly blocked: {out}"
        else:
            assert out and "Window UTC" in out["reason"], (
                f"trial {trial} (mode={mode}, win={win!r}, stamp={stamp!r}) wrongly passed"
            )

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_run_win_trial, trial_specs))

    # 2. Leap day 2024-02-29 inside leap window IS valid; reversed window lo > hi is rejected
    leap_win = "Window UTC: 2024-02-28T00:00:00Z to 2024-03-02T00:00:00Z"
    tx_leap = _make_tx(tmp_path / "leap.jsonl", [], user_messages=[leap_win])
    leap_item = f"- [ ] `a.py:1` [2024-02-29] Leap change. [Hooks]({HOOKS_URL}), {EV}"
    assert _run_hook(REPORT_CHECK, {
        "session_id": "leap", "agent_id": "la1", "agent_type": "live-docs:migration-guide",
        "last_assistant_message": make_report(leap_win, leap_item), "agent_transcript_path": tx_leap,
    }, env) is None
    rev_win = "Window UTC: 2024-03-02T00:00:00Z to 2024-02-28T00:00:00Z"
    assert _run_hook(REPORT_CHECK, {
        "session_id": "rev", "agent_id": "ra1", "agent_type": "live-docs:migration-guide",
        "last_assistant_message": make_report(rev_win, leap_item),
        "agent_transcript_path": _make_tx(tmp_path / "rev.jsonl", [], user_messages=["Check"]),
    }, env) is not None


def test_prop_report_check_factcheck_nested_quotes_verdicts_and_draft_only(tmp_path):
    """Universal invariant: fact-checker reports with nested double quotes in
    claims record every claim intact iff Verdict arithmetic matches Checked +
    Changes exactly; [draft only] is accepted ONLY for exact '"<claim>" → remove.
    [draft only]' when <claim> appears in the FIRST user message (never in a
    later user message or tool_result); invalid attempts leave NO factcheck mark.

    Generalizes: v3.0.0+ nested quotes, verdict reconciliation, [draft only]
    first-message pinning, and invalid-attempt mark removal (4bf87b49).
    """
    rng = random.Random(5107)
    env, _, _, state = _hook_env(tmp_path)

    state.mkdir(parents=True, exist_ok=True)
    fc_specs = []
    for trial in range(20):
        n_changes = rng.randint(0, 4)
        n_passed = rng.randint(1, 5)
        total = n_changes + n_passed
        claims = [f'Option "{rng.choice(["fast", "strict", "auto"])}" step {trial}_{k} never writes' for k in range(n_changes)]
        draft_text = f"Draft: {claims[0]}" if claims else "Draft: clean"
        decoy_claim = f'Decoy "tool" claim {trial}'
        tx = _make_tx(
            tmp_path / f"fctx_{trial}.jsonl", [],
            user_messages=[draft_text, f"Followup: {decoy_claim}"],
            tool_results=[decoy_claim],
        )
        change_lines = []
        for k, c in enumerate(claims):
            if k == 0 and trial % 2 == 0:
                change_lines.append(f'- "{c}" → remove. [draft only]')
            else:
                change_lines.append(f'- "{c}" → remove. {EV}')
        changes_body = "\n".join(change_lines) if change_lines else "None."
        valid_report = (
            f"Verdict: {total} claims checked, {n_changes} to change\n"
            f"## Changes\n{changes_body}\n"
            f"## Checked\n- {n_passed} claims match their lines.\n"
        )
        bad_kind = trial % 4
        if bad_kind == 0:
            bad = valid_report.replace(f"{n_changes} to change", f"{n_changes + 1} to change")
        elif bad_kind == 1:
            bad = (
                f"Verdict: 2 claims checked, 1 to change\n"
                f'## Changes\n- "{decoy_claim}" → remove. [draft only]\n'
                f"## Checked\n- 1 claim matches.\n"
            )
        elif bad_kind == 2:
            target = claims[0] if claims else "Draft: clean"
            bad = (
                f"Verdict: 2 claims checked, 1 to change\n"
                f'## Changes\n- "{target}" → rewrite differently. [draft only]\n'
                f"## Checked\n- 1 claim matches.\n"
            )
        else:
            bad = "Verdict: 1 claim checked, 0 to change\n## Changes\n\n## Checked\n- 1 claim matches.\n"
        fc_specs.append((trial, claims, tx, valid_report, bad, bad_kind))

    def _run_fc_trial(spec):
        trial, claims, tx, valid_report, bad, bad_kind = spec
        sid = f"fc{trial}"
        out = _run_hook(REPORT_CHECK, {
            "session_id": sid, "agent_id": f"fca{trial}", "agent_type": "live-docs:fact-checker",
            "last_assistant_message": valid_report, "agent_transcript_path": tx,
        }, env)
        assert out is None, f"trial {trial}: valid factcheck blocked: {out}"
        mark = state / f"factcheck-{sid}"
        assert mark.exists()
        assert mark.read_text().splitlines() == claims
        out_bad = _run_hook(REPORT_CHECK, {
            "session_id": sid, "agent_id": f"fcb{trial}", "agent_type": "live-docs:fact-checker",
            "last_assistant_message": bad, "agent_transcript_path": tx,
        }, env)
        assert out_bad and out_bad["decision"] == "block", f"trial {trial} bad_kind={bad_kind} passed!"
        assert not mark.exists(), f"trial {trial}: stale factcheck mark survived invalid attempt!"

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_run_fc_trial, fc_specs))


def test_prop_report_check_migration_considered_identifiers_searched(tmp_path):
    """Universal invariant: for migration-guide reports with a readable transcript,
    every backticked identifier under '## Changes considered' must have been
    searched via project-search.sh or grep -e; unsearched identifiers are blocked
    and named individually while searched identifiers are never falsely flagged.

    Generalizes: v3.0.0 migration-guide considered-identifier transcript check (9de07e08).
    """
    rng = random.Random(5115)
    env, _, _, state = _hook_env(tmp_path)
    state.mkdir(parents=True, exist_ok=True)
    pool_ids = ["oldKey", "--legacy-flag", "CLAUDE_OLD_VAR", "api.v1_field", "deprecated_hook", "maxTokens"]

    specs = []
    for trial in range(16):
        chosen = rng.sample(pool_ids, rng.randint(2, 5))
        searched = set(rng.sample(chosen, rng.randint(0, len(chosen))))
        unsearched = set(chosen) - searched
        cmds = []
        for idx, cid in enumerate(sorted(searched)):
            if idx % 2 == 0:
                cmds.append(f"bash ~/.claude-code-docs/plugin/scripts/project-search.sh '/proj' '{cid}'")
            else:
                cmds.append(f"grep -rn -F -e '{cid}' '/proj'")
        if not cmds:
            cmds.append("bash ~/.claude-code-docs/plugin/scripts/project-search.sh '/proj' 'unrelated_term'")
        tx = _make_tx(tmp_path / f"idtx_{trial}.jsonl", cmds)
        considered = "\n".join(f"- `{cid}`: checked" for cid in chosen)
        report = (
            f"Summary: checked\n## Checklist\n- None.\n\n"
            f"## Changes considered\n{considered}\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
        )
        specs.append((trial, report, tx, searched, unsearched))

    def _run_id_trial(spec):
        trial, report, tx, searched, unsearched = spec
        out = _run_hook(REPORT_CHECK, {
            "session_id": f"mid{trial}", "agent_id": f"mida{trial}",
            "agent_type": "live-docs:migration-guide",
            "last_assistant_message": report, "agent_transcript_path": tx,
        }, env)
        if not unsearched:
            assert out is None, f"trial {trial}: all searched but blocked: {out}"
        else:
            assert out and "No project search ran for these identifiers" in out["reason"]
            listed = out["reason"].split("identifiers", 1)[1]
            for u in unsearched:
                assert u in listed, f"trial {trial}: missing unsearched id {u!r} in {listed!r}"
            for s in searched:
                assert f"  {s}\n" not in listed + "\n", f"trial {trial}: falsely flagged searched id {s!r}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_run_id_trial, specs))


def test_prop_report_check_researcher_closed_claims_word_cap_and_invalidation(tmp_path):
    """Universal invariant: researcher closed-set claims outside code fences,
    inline code, ## Searches, and ## Sources require a whole-cache grep in the
    transcript; reports exceeding 1000 words before ## Sources (including
    backticked commands) block; and a new researcher report invalidates any
    prior factcheck-<sid> on the same session.

    Generalizes: v3.0.0 closed-claim detection, backtick-inclusive word cap,
    and session-reuse factcheck invalidation (9de07e08, 4bf87b49).
    """
    rng = random.Random(5108)
    env, _, _, state = _hook_env(tmp_path)
    tx_no_wc = _make_tx(tmp_path / "nowc.jsonl", ["bash section-search.sh 'hooks'"])
    tx_with_wc = _make_tx(tmp_path / "withwc.jsonl", [
        "bash section-search.sh 'hooks'",
        "grep -l -i -F -e 'hook' '/cache'/*.md",
    ])

    closed_phrases = [
        "Hooks are the only way to run checks.",
        "This setting can only be set in JSON.",
        "There are exactly 3 hook events.",
        "There is no other mechanism for this.",
        "Timeout behavior is not documented.",
        "Claude Code supports three distinct ways to configure hooks.",
        "The docs do not mention custom exit codes.",
    ]

    state.mkdir(parents=True, exist_ok=True)

    def _check_closed(item):
        i, phrase = item
        rep = (
            f"Answer: Summary.\n\n## Findings\n- {phrase} [Hooks]({HOOKS_URL}), {EV}\n\n"
            f"## Gaps\nNone\n\n## Searches\n- `section-search.sh 'hooks'`\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
        )
        out = _run_hook(REPORT_CHECK, {
            "session_id": f"rc{i}", "agent_id": f"rca{i}", "agent_type": "live-docs:docs-researcher",
            "last_assistant_message": rep, "agent_transcript_path": tx_no_wc,
        }, env)
        assert out and "whole-cache search" in out["reason"], f"missed closed claim: {phrase!r}"
        assert _run_hook(REPORT_CHECK, {
            "session_id": f"rc{i}", "agent_id": f"rcb{i}", "agent_type": "live-docs:docs-researcher",
            "last_assistant_message": rep, "agent_transcript_path": tx_with_wc,
        }, env) is None
        decoy_rep = (
            f"Answer: Summary.\n\n## Findings\n- See `{phrase}` [Hooks]({HOOKS_URL}), {EV}\n"
            f"```text\n{phrase}\n```\n\n## Gaps\nNone\n\n"
            f"## Searches\n- {phrase}\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
        )
        assert _run_hook(REPORT_CHECK, {
            "session_id": f"rcd{i}", "agent_id": f"rcd{i}", "agent_type": "live-docs:docs-researcher",
            "last_assistant_message": decoy_rep, "agent_transcript_path": tx_no_wc,
        }, env) is None

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_check_closed, enumerate(closed_phrases)))

    # Word cap: <=1000 words before Sources passes; >1000 words (even inside backticks) blocks
    for count, should_pass in [(920, True), (1050, False)]:
        filler = " ".join(f"`w{k}`" if k % 3 == 0 else f"w{k}" for k in range(count))
        rep = (
            f"Answer: Short.\n\n## Findings\n- Check [Hooks]({HOOKS_URL}), {EV}\n\n"
            f"## Gaps\nNone\n\n## Searches\n- {filler}\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
        )
        out = _run_hook(REPORT_CHECK, {
            "session_id": f"wc{count}", "agent_id": f"wca{count}", "agent_type": "live-docs:docs-researcher",
            "last_assistant_message": rep, "agent_transcript_path": tx_with_wc,
        }, env)
        assert (out is None) is should_pass, f"word count={count} got {out}"

    # Session reuse: new specialist report deletes existing factcheck-<sid>
    state.mkdir(parents=True, exist_ok=True)
    fc_file = state / "factcheck-reused"
    fc_file.write_text("")
    good = (
        f"Answer: Short.\n\n## Findings\n- Check [Hooks]({HOOKS_URL}), {EV}\n\n"
        f"## Gaps\nNone\n\n## Searches\n- `section-search.sh 'hooks'`\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
    )
    assert _run_hook(REPORT_CHECK, {
        "session_id": "reused", "agent_id": "new1", "agent_type": "live-docs:docs-researcher",
        "last_assistant_message": good, "agent_transcript_path": tx_with_wc,
    }, env) is None
    assert not fc_file.exists() and (state / "answer-due-reused").exists()


# ---------------------------------------------------------------------------
# 3. answer-check.sh property tests
# ---------------------------------------------------------------------------


def test_prop_answer_check_opening_sentence_abbreviations_and_word_bounds(tmp_path):
    """Universal invariant: answer-check.sh blocks headings on line 1, blocks
    >40 words on line 1, allows single sentences containing abbreviations
    (e.g., i.e., vs., etc., approx.) and dotted inline code/links, blocks
    multi-sentence line 1 (. / ! / ? followed by text), and excludes fenced
    code blocks from the 1000-word body limit.

    Generalizes: v3.0.0 answer-check opening & word-cap rules (9de07e08).
    """
    rng = random.Random(5109)
    env, _, _, state = _hook_env(tmp_path)
    state.mkdir(parents=True, exist_ok=True)
    tail = (
        f"\n\n## Details\n- Uses hooks [Hooks]({HOOKS_URL}).\n\n"
        f"## What the docs don't say\n- None.\n\n"
        f"## Sources\n- [Hooks]({HOOKS_URL})\n"
    )

    def check(ans: str, sid: str) -> dict | None:
        (state / f"answer-due-{sid}").write_text(f"researcher\n{HOOKS_URL}\n")
        (state / f"factcheck-{sid}").write_text("")
        return _run_hook(ANSWER_CHECK, {"session_id": sid, "last_assistant_message": ans}, env)

    checks: list[tuple[str, str, str | None]] = []
    for n_words in (1, 15, 39, 40, 41, 55):
        opening = " ".join(f"w{k}" for k in range(n_words)) + "."
        checks.append((f"wc{n_words}", opening + tail, None if n_words <= 40 else "40 or fewer"))
    for i, abbr in enumerate(("e.g.", "i.e.", "vs.", "etc.", "approx.")):
        opening = f"Hooks run commands ({abbr} `v2.1.3` in [docs.md]({HOOKS_URL})) on lifecycle events."
        checks.append((f"ab{i}", opening + tail, None))
    for i, punct in enumerate((".", "!", "?", '."', ".)")):
        s1 = " ".join(f"alpha{k}" for k in range(rng.randint(2, 6)))
        s2 = " ".join(f"beta{k}" for k in range(rng.randint(2, 6)))
        checks.append((f"two{i}", f"{s1}{punct} {s2}." + tail, "more than one sentence"))
    for h in ("# Answer", "## Summary", "### Overview"):
        checks.append((f"hd{len(h)}", f"{h}\nOne sentence." + tail, "starts with a heading"))
    huge_code = "```json\n" + "\n".join(f'"k{i}": "one two three four five"' for i in range(300)) + "\n```"
    checks.append(("codeok", "One concise sentence.\n\n" + huge_code + tail, None))

    def _run_open(spec):
        sid, ans, expect_sub = spec
        out = check(ans, sid)
        if expect_sub is None:
            assert out is None, f"{sid} wrongly blocked: {out}"
        else:
            assert out and expect_sub in out["reason"], f"{sid} expected {expect_sub!r}, got {out}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_run_open, checks))


def test_prop_answer_check_surviving_claims_formatting_and_identifier_safety(tmp_path):
    """Universal invariant: ANY flagged claim (including nested quotes and
    identifiers) rendered into an answer with Markdown emphasis (**bold**,
    *italic*, _italic_, `code`), inline links, or line wrapping is caught by
    surviving_claims; internal underscores in snake_case identifiers are NOT
    stripped so distinct identifiers cannot falsely collide.

    Generalizes: v3.0.0+ surviving_claims formatting normalization (4bf87b49).
    """
    rng = random.Random(5110)
    env, _, _, state = _hook_env(tmp_path)
    state.mkdir(parents=True, exist_ok=True)

    sc_specs = []
    for trial in range(25):
        ident = f"max_retry_{trial}"
        claim = f'Setting "{ident}" always quietly disables hooks'
        # Randomly apply 1..3 formatting transformations to space-delimited words
        rendered = claim
        transforms = rng.sample(["bold", "code", "italic_star", "italic_under", "link", "wrap"], rng.randint(1, 3))
        for t in transforms:
            if t == "bold":
                rendered = rendered.replace("always", "**always**")
            elif t == "code":
                rendered = rendered.replace(ident, f"`{ident}`")
            elif t == "italic_star":
                rendered = rendered.replace("disables", "*disables*")
            elif t == "italic_under":
                rendered = rendered.replace("quietly", "_quietly_")
            elif t == "link":
                rendered = rendered.replace("Setting", f"[Setting]({HOOKS_URL})")
            elif t == "wrap":
                rendered = rendered.replace(" disables", "\n   disables")
        sc_specs.append((trial, ident, claim, rendered, transforms))

    def _run_sc(spec):
        trial, ident, claim, rendered, transforms = spec
        ans_hit = (
            f"Hooks run commands on events.\n\n## Notes\n- {rendered}.\n\n"
            f"## What the docs don't say\n- None.\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
        )
        sid = f"sc{trial}"
        (state / f"answer-due-{sid}").write_text(f"researcher\n{HOOKS_URL}\n")
        (state / f"factcheck-{sid}").write_text(claim + "\n")
        out = _run_hook(ANSWER_CHECK, {"session_id": sid, "last_assistant_message": ans_hit}, env)
        assert out and claim in out["reason"], f"trial {trial} transforms={transforms}: missed {rendered!r}"

        ans_diff = ans_hit.replace(ident, ident.replace("_", ""))
        sid2 = f"scd{trial}"
        (state / f"answer-due-{sid2}").write_text(f"researcher\n{HOOKS_URL}\n")
        (state / f"factcheck-{sid2}").write_text(claim + "\n")
        out2 = _run_hook(ANSWER_CHECK, {"session_id": sid2, "last_assistant_message": ans_diff}, env)
        assert out2 is None, f"trial {trial}: snake_case identifier collision: {out2}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_run_sc, sc_specs))


def test_prop_answer_check_sdk_host_restriction_negation_and_storage_scope(tmp_path):
    """Universal invariant: when a researcher report cites /agent-sdk/sessions
    or /agent-sdk/session-storage, answer-check.sh blocks ANY unfenced prose or
    table row asserting a session/resume/transcript host requirement WITHOUT a
    storage qualifier, EVEN when unrelated negative clauses appear on the same
    table row; allows storage-scoped, requirement-negated, fenced, or non-SDK answers.

    Generalizes: v3.0.0+ SDK host restriction storage-scope check and
    unrelated-negation row-bypass fix (4bf87b49, a7ac4f26).
    """
    rng = random.Random(5111)
    env, _, _, state = _hook_env(tmp_path)
    state.mkdir(parents=True, exist_ok=True)

    verbs = ["must exist on", "needs to run on", "has to be on", "requires", "runs only on"]
    locs = ["this host", "the current machine", "the same host", "the original computer", "**same machine**"]
    unrelated_negs = [
        "It does not have to be recent. ",
        "Not necessarily the latest, ",
        "Never uses remote auth. ",
        "No ID lookup is needed. ",
    ]
    storage_scopes = [
        "By default, ",
        "With default local storage, ",
        "Using local session files, ",
        "With file-backed storage, ",
        "Without a SessionStore adapter, ",
    ]
    negated_reqs = [
        "Session resumption does not require",
        "Sessions don't require",
        "Sessions don’t require",
        "No session file must exist on",
        "Sessions cannot only on",
    ]

    sdk_specs = []
    for trial in range(40):
        sdk = trial % 5 != 4
        link = rng.choice([SDK_SESS_URL, SDK_STORE_URL]) if sdk else HOOKS_URL
        verb = rng.choice(verbs)
        loc = rng.choice(locs)
        core = f"The session file {verb} {loc}."
        mode = trial % 4
        if mode == 0:
            pre = rng.choice(unrelated_negs)
            post = rng.choice(["", " The other flag does not change history."])
            body_line = f"| Resume | {pre}{core}{post} |"
            should_block = sdk
        elif mode == 1:
            body_line = f"{rng.choice(storage_scopes)}{core}"
            should_block = False
        elif mode == 2:
            body_line = f"{rng.choice(negated_reqs)} {loc}."
            should_block = False
        else:
            body_line = f"```text\n{core}\n```"
            should_block = False
        sdk_specs.append((trial, sdk, mode, link, body_line, should_block))

    def _run_sdk(spec):
        trial, sdk, mode, link, body_line, should_block = spec
        ans = (
            f"Resume sessions by passing their session ID.\n\n## Resume\n{body_line}\n\n"
            f"## What the docs don't say\n- None.\n\n## Sources\n- [Docs]({link})\n"
        )
        sid = f"sdk{trial}"
        (state / f"answer-due-{sid}").write_text(f"researcher\n{link}\n")
        (state / f"factcheck-{sid}").write_text("")
        out = _run_hook(ANSWER_CHECK, {"session_id": sid, "last_assistant_message": ans}, env)
        if should_block:
            assert out and "storage" in out["reason"], f"trial {trial} missed unscoped row: {body_line!r}"
        else:
            assert out is None, f"trial {trial} falsely blocked (sdk={sdk}, mode={mode}): {body_line!r} -> {out}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_run_sdk, sdk_specs))


def test_prop_answer_check_unread_links_stale_marks_and_scout_rules(tmp_path):
    """Universal invariant: answer-check.sh blocks any cited Claude docs URL not
    in the report's link list, ignores marks older than 20 minutes while cleaning
    them up, consumes marks on every run, and blocks scout answers with >7 items
    or any item missing a fenced setup block or citation link.

    Generalizes: v3.0.0 unread-page guard, 20-min mark expiry, and scout checks (9de07e08).
    """
    rng = random.Random(5112)
    env, _, _, state = _hook_env(tmp_path)
    state.mkdir(parents=True, exist_ok=True)
    manifest_urls = [HOOKS_URL, MEMORY_URL, SDK_SESS_URL, API_URL]

    # 1. Unread links: report cites subset; answer cites extra manifest URL -> BLOCK
    for trial in range(10):
        report_set = rng.sample(manifest_urls, rng.randint(1, 2))
        extra = [u for u in manifest_urls if u not in report_set][0]
        ans = (
            f"Summary sentence.\n\n## Notes\n- See [Extra]({extra}#frag).\n\n"
            f"## What the docs don't say\n- None.\n\n## Sources\n- [Rep]({report_set[0]})\n"
        )
        sid = f"unr{trial}"
        (state / f"answer-due-{sid}").write_text("\n".join(["researcher", *report_set]) + "\n")
        (state / f"factcheck-{sid}").write_text("")
        out = _run_hook(ANSWER_CHECK, {"session_id": sid, "last_assistant_message": ans}, env)
        assert out and "not in the report" in out["reason"] and extra in out["reason"]
        assert not (state / f"answer-due-{sid}").exists()
        assert not (state / f"factcheck-{sid}").exists()

    # 2. Stale (>20 min) answer-due mark is ignored and deleted
    due = state / "answer-due-stale"
    due.write_text(f"researcher\n{HOOKS_URL}\n")
    old = due.stat().st_mtime - 25 * 60
    os.utime(due, (old, old))
    assert _run_hook(ANSWER_CHECK, {"session_id": "stale", "last_assistant_message": "Bad. Two sentences."}, env) is None
    assert not due.exists()

    # 3. Scout answers: n in 1..9 items, optionally omitting fence or link
    scout_specs = [(n, defect) for n in range(1, 10) for defect in (None, "no_fence", "no_link")]

    def _run_scout(spec):
        n, defect = spec
        items = []
        for k in range(1, n + 1):
            link_part = "" if (defect == "no_link" and k == n) else f" [Hooks]({HOOKS_URL})"
            fence_part = "" if (defect == "no_fence" and k == n) else "\n   ```json\n   {}\n   ```"
            items.append(f"{k}. **Feature {k}**: saves time.{link_part}{fence_part}")
        ans = (
            "Hooks automate your manual check.\n\n## Features that replace manual work\n"
            + "\n".join(items)
            + f"\n\n## Already using well\nNothing found.\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
        )
        sid = f"sc_{n}_{defect}"
        (state / f"answer-due-{sid}").write_text(f"scout\n{HOOKS_URL}\n")
        (state / f"factcheck-{sid}").write_text("")
        out = _run_hook(ANSWER_CHECK, {"session_id": sid, "last_assistant_message": ans}, env)
        should_pass = (n <= 7 and defect is None)
        assert (out is None) is should_pass, f"n={n} defect={defect} got={out}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_run_scout, scout_specs))


# ---------------------------------------------------------------------------
# 4. hooks.json, router & skill/agent quoting contract properties
# ---------------------------------------------------------------------------


def test_prop_hooks_json_and_skill_stop_hooks_execute_from_adversarial_roots(tmp_path):
    """Universal invariant: EVERY hook command in hooks.json and skill frontmatter
    executes cleanly under sh and bash from arbitrary CLAUDE_PLUGIN_ROOT paths
    (spaces, quotes, $(), glob chars, unicode) with zero shell injection;
    plugin.json carries no duplicate hooks key; SessionStart timeout exceeds
    sync-docs.sh HOOK_BUDGET; SubagentStop matcher matches all 5 live-docs:*
    agents and rejects arbitrary non-matching agent names.

    Generalizes: v0.6.0 hooks.json schema & duplicate hooks fix (26902730,
    cb7a32bc), v2.0.1 timeout > budget (42a3e764), and v3.0.0 ${CLAUDE_PLUGIN_ROOT}
    space quoting & plugin rename (5dc45676, a3cd2858).
    """
    # 1. No duplicate hooks declaration in plugin.json; valid renames map
    pjson = json.loads(PLUGIN_JSON.read_text())
    mjson = json.loads(MARKETPLACE_JSON.read_text())
    assert "hooks" not in pjson, "plugin.json must not duplicate hooks/hooks.json"
    assert pjson["name"] == "live-docs"
    assert mjson["renames"] == {"claude-docs": "live-docs"}

    # 2. hooks.json schema & timeout > HOOK_BUDGET
    hdata = json.loads(HOOKS_JSON.read_text())["hooks"]
    budget = int(re.search(r'^HOOK_BUDGET="\$\{CLAUDE_DOCS_HOOK_BUDGET:-(\d+)\}"', SYNC_DOCS.read_text(), re.M).group(1))
    ss_hooks = [h for g in hdata["SessionStart"] for h in g["hooks"]]
    assert len(ss_hooks) == 1 and ss_hooks[0]["timeout"] > budget

    # 3. SubagentStop matcher exactness over 5 valid + 35 generated invalid names
    rng = random.Random(5113)
    matcher = re.compile(hdata["SubagentStop"][0]["matcher"])
    valid_agents = [
        "live-docs:docs-researcher", "live-docs:config-auditor",
        "live-docs:feature-scout", "live-docs:migration-guide", "live-docs:fact-checker",
    ]
    for a in valid_agents:
        assert matcher.search(a), f"matcher missed {a}"
    for i in range(35):
        bad = rng.choice([
            "", "general-purpose", "docs-researcher", "claude-docs:docs-researcher",
            f"prefix-{rng.choice(valid_agents)}", f"{rng.choice(valid_agents)}-extra",
            f"live-docs:other-{i}", f"other:agent-{i}",
        ])
        assert not matcher.search(bad), f"matcher falsely matched {bad!r}"

    # 4. Collect EVERY hook command from hooks.json + all skill frontmatters
    commands: list[str] = [h["command"] for g in hdata.values() for e in g for h in e["hooks"]]
    for sk in sorted(SKILLS_DIR.glob("*/SKILL.md")):
        m = re.match(r"^---\n(.*?)\n---\n", sk.read_text(), re.S)
        fm = yaml.safe_load(m.group(1))
        for g in (fm.get("hooks") or {}).values():
            for e in g:
                for h in e["hooks"]:
                    commands.append(h["command"])
    unique_cmds = sorted(set(commands))
    assert len(unique_cmds) >= 3

    canary = tmp_path / "HOOK_CANARY"
    root_names = [
        "plug dir",
        "two  spaces",
        "o'reilly's plugin",
        f"$(touch {canary})",
        "dollar$HOME",
        "glob*[a-z]",
        "paren(1)",
        "café plugin",
    ]
    for i, rname in enumerate(root_names):
        root = tmp_path / f"r{i}" / rname
        (root / "hooks").mkdir(parents=True)
        for cmd in unique_cmds:
            m = re.fullmatch(r'"\$\{CLAUDE_PLUGIN_ROOT\}"(/hooks/[\w.-]+\.sh)', cmd)
            assert m, f"unquoted or unexpected hook command: {cmd!r}"
            stub = root / m.group(1).lstrip("/")
            stub.write_text(f"#!/bin/sh\necho ok-{stub.name}\n")
            stub.chmod(0o755)
            for shell in ("sh", "bash"):
                r = subprocess.run(
                    [shell, "-c", cmd],
                    env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "CLAUDE_PLUGIN_ROOT": str(root)},
                    capture_output=True, text=True, timeout=15,
                )
                assert r.returncode == 0 and r.stdout == f"ok-{stub.name}\n", (
                    f"shell={shell} root={rname!r} cmd={cmd!r} rc={r.returncode} out={r.stdout!r} err={r.stderr!r}"
                )
    assert not canary.exists(), "command injection executed from CLAUDE_PLUGIN_ROOT!"


def test_prop_router_whats_new_jq_pipeline_conserves_counts(tmp_path):
    """Universal invariant: across arbitrary randomized manifest-diff JSON
    payloads (including empty kinds, 0..25 pages per category, and duplicate
    titles), the exact jq pipeline in plugin/skills/docs/SKILL.md conserves
    kind totals, prints listed == min(n, 8) and more == n - listed, preserves
    duplicate titles, and keeps kinds grouped in order.

    Generalizes: v3.0.0 narrowed What's new diff & printed count conservation (9de07e08).
    """
    router = (SKILLS_DIR / "docs" / "SKILL.md").read_text()
    m = re.search(r"manifest-diff\.sh --since 7d --json \| jq -r '([^']+)'`", router)
    assert m, "What's new jq program not found in router SKILL.md"
    jq_prog = m.group(1)
    count_re = re.compile(r"^(\d+) pages, (\d+) listed, (\d+) more not listed$")

    rng = random.Random(5114)
    categories = ["claude_code", "api_reference", "agent_sdk", "core_documentation", "release_notes"]
    for trial in range(25):
        diff = {}
        for kind in ("added", "removed", "changed"):
            rows = []
            for cat in rng.sample(categories, rng.randint(0, len(categories))):
                for j in range(rng.randint(1, 14)):
                    # Intentionally generate occasional duplicate titles
                    title = f"Title-{rng.randint(1, 4)}" if j % 3 == 0 else f"Page-{cat}-{j}"
                    rows.append({"category": cat, "title": title, "filename": f"{cat}__{j}.md"})
            rng.shuffle(rows)
            diff[kind] = rows

        r = subprocess.run(["jq", "-r", jq_prog], input=json.dumps(diff),
                           capture_output=True, text=True, timeout=15)
        assert r.returncode == 0, f"trial {trial}: {r.stderr}"
        lines = r.stdout.splitlines()

        totals = {}
        counts = {}
        titles: dict[tuple[str, str], list[str]] = {}
        kind_seq = []
        for line in lines:
            parts = line.split("\t")
            k = parts[0]
            if not kind_seq or kind_seq[-1] != k:
                kind_seq.append(k)
            if len(parts) == 2:
                totals[k] = int(parts[1].split()[0])
            else:
                cm = count_re.fullmatch(parts[2])
                if cm:
                    counts[(k, parts[1])] = tuple(int(g) for g in cm.groups())
                else:
                    titles.setdefault((k, parts[1]), []).append(parts[2])

        assert kind_seq == ["added", "removed", "changed"]
        assert totals == {k: len(v) for k, v in diff.items()}
        for k, rows in diff.items():
            by_cat: dict[str, list[str]] = {}
            for row in rows:
                by_cat.setdefault(row["category"], []).append(row["title"])
            for cat, cat_titles in by_cat.items():
                n, listed, more = counts[(k, cat)]
                shown = titles.get((k, cat), [])
                assert n == len(cat_titles)
                assert listed == len(shown) == min(n, 8)
                assert more == n - listed
                assert shown == sorted(cat_titles)[:8]


def test_prop_skills_and_agents_quoting_cache_dir_and_domain_invariants():
    """Universal invariant across EVERY shipped skill, example, reference, and
    agent markdown file under plugin/:
    1. User-typed shell placeholders (<keyword>, <query>, <term>, <phrase>,
       <project-dir>, <timeframe>, <window>, <fragment>, <path>, <value>) are
       NEVER double-quoted in command templates (preventing $() and `` expansion).
    2. No file hardcodes ~/.claude-code-docs/cache/<filename> page reads
       (all page reads honor $CLAUDE_DOCS_CACHE_DIR).
    3. No file references deprecated domains docs.anthropic.com or docs.claude.com.
    4. No forked worker skill contains shell-injection syntax (!` or ```!).
    5. Category-label table in claude-docs/SKILL.md matches manifest-reference.md.

    Generalizes: v0.6.0 broken domain fix (4e7b7c8f), v2.0.2 category-table
    convergence (2c08f75c), and v3.0.0 single-quote & CLAUDE_DOCS_CACHE_DIR
    fixes (9de07e08, 25b398a5).
    """
    user_placeholders = (
        "keyword", "keyword1", "keyword2", "query", "term", "phrase",
        "project-dir", "timeframe", "window", "fragment", "path", "value",
        "filename", "diff-file",
    )
    dq_re = re.compile(r'(?<!\[)(?<!,)(?<!=)"<(?:' + "|".join(user_placeholders) + r')>"')
    raw_jq_re = re.compile(r'select\(\.filename=="<filename>"\)')
    hardcoded_cache_read = re.compile(r"~/\.claude-code-docs/cache/(?:<|[a-z0-9_.-]+\.md)")
    old_domains = re.compile(r"\bdocs\.(?:anthropic|claude)\.com\b")

    md_files = sorted(PLUGIN_DIR.rglob("*.md"))
    assert len(md_files) >= 15
    for path in md_files:
        text = path.read_text(encoding="utf-8")
        assert not dq_re.search(text), f"{path.relative_to(REPO_ROOT)}: double-quoted placeholder: {dq_re.findall(text)}"
        # docs-access/SKILL.md's Quoting..Limits block is hash-pinned by evaluation/prepare.py
        # (and is single-quoted in bash); every other shipped file uses --arg.
        jq_check_text = text
        if path == SKILLS_DIR / "docs-access" / "SKILL.md":
            jq_check_text = text[:text.index("## Quoting")] + text[text.index("## Limits"):]
        assert not raw_jq_re.search(jq_check_text), f"{path.relative_to(REPO_ROOT)}: unparameterized jq interpolation"
        assert not hardcoded_cache_read.search(text), (
            f"{path.relative_to(REPO_ROOT)}: hardcoded ~/.claude-code-docs/cache/<file> read: {hardcoded_cache_read.findall(text)}"
        )
        assert not old_domains.search(text), (
            f"{path.relative_to(REPO_ROOT)}: legacy domain reference: {old_domains.findall(text)}"
        )

    # Forked worker skills must never use shell-injection syntax
    for sk in sorted(SKILLS_DIR.glob("run-*/SKILL.md")):
        body = sk.read_text(encoding="utf-8")
        assert "!`" not in body and "```!" not in body, f"{sk.name} uses shell injection"

    # Category label parity: manifest-reference.md <-> claude-docs/SKILL.md
    ref_labels = dict(re.findall(
        r'^- `(\w+)` → "([^"]+)"$',
        (SKILLS_DIR / "claude-docs" / "manifest-reference.md").read_text(encoding="utf-8"),
        re.M,
    ))
    skill_text = (SKILLS_DIR / "claude-docs" / "SKILL.md").read_text(encoding="utf-8")
    assert len(ref_labels) >= 10
    for cat, label in ref_labels.items():
        assert cat in skill_text and label in skill_text, f"missing category/label ({cat!r}, {label!r}) in claude-docs/SKILL.md"


# ---------------------------------------------------------------------------
# 5. Property tests locking down all confirmed hook audit counterexamples
# ---------------------------------------------------------------------------


def test_prop_state_dir_symlink_refusal_and_safe_id_injectivity(tmp_path):
    """Universal invariant: live_docs_state_dir() refuses any pre-existing symlink
    without modifying target permissions or writing state into it; safe_id() maps
    distinct IDs (punctuation variants, >64-char shared prefixes, clean vs '__')
    to distinct <=80-char safe names and keeps empty session_id isolated.

    Locks down: INV-HK-01 (state-dir symlink) and INV-HK-04 (safe_id collisions).
    """
    # 1. Symlink at $TMPDIR/live-docs-<uid> is refused without chmod or write
    victim = tmp_path / "victim"
    victim.mkdir()
    victim.chmod(0o755)
    tdir = tmp_path / "t"
    tdir.mkdir()
    (tdir / f"live-docs-{os.getuid()}").symlink_to(victim, target_is_directory=True)
    env, _, _, _ = _hook_env(tmp_path)
    env["TMPDIR"] = str(tdir)
    tx = _make_tx(tmp_path / "tx.jsonl", ["section-search.sh 'hooks'"])
    good = (
        f"Answer: ok.\n\n## Findings\n- Hooks run [Hooks]({HOOKS_URL}), {EV}\n\n"
        f"## Gaps\nNone\n\n## Searches\n- `section-search.sh 'hooks'`\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
    )
    assert _run_hook(REPORT_CHECK, {
        "session_id": "s1", "agent_id": "a1", "agent_type": "live-docs:docs-researcher",
        "last_assistant_message": good, "agent_transcript_path": tx,
    }, env) is None
    assert (victim.stat().st_mode & 0o777) == 0o755, "symlink target permissions were mutated!"
    assert list(victim.iterdir()) == [], f"wrote state files through symlink: {list(victim.iterdir())}"

    # 2. safe_id injectivity over 30 collision-prone distinct pairs + clean-ID preservation
    rng = random.Random(5201)
    distinct_ids = [
        "", "s1", "sess.1", "sess:1", "sess/1", "sess 1",
        "s" * 80 + "A", "s" * 80 + "B", "s" * 90 + "A",
        "clean_id", "clean__id", "a__0123456789abcdef",
    ]
    for i in range(20):
        sep = rng.choice([".", ":", "/", " ", "@", "+", "="])
        distinct_ids.append(f"p{i // 4}{sep}tail")
    distinct_ids = list(dict.fromkeys(distinct_ids))

    cmd = (
        f'source {shlex.quote(str(LIB_CHECK))}\n'
        'for arg in "$@"; do printf "%s\\0" "$(safe_id "$arg")"; done\n'
    )
    r = subprocess.run(["bash", "-c", cmd, "_", *distinct_ids], capture_output=True, text=True, timeout=15)
    assert r.returncode == 0, r.stderr
    mapped = r.stdout.split("\0")[:-1]
    assert len(mapped) == len(distinct_ids)
    assert len(set(mapped)) == len(distinct_ids), f"safe_id collision detected: {list(zip(distinct_ids, mapped))}"
    assert mapped[distinct_ids.index("s1")] == "s1"
    for safe in mapped:
        assert re.fullmatch(r"[A-Za-z0-9_-]{1,80}", safe), f"invalid safe_id: {safe!r}"

    # 3. End-to-end isolation: factcheck on sess:1 cannot authorize sess.1
    env2, _, _, state2 = _hook_env(tmp_path / "iso")
    verdict = "Verdict: 1 claim checked, 0 to change\n## Changes\nNone.\n## Checked\n- 1 claim matches.\n"
    assert _run_hook(REPORT_CHECK, {
        "session_id": "sess.1", "agent_id": "r1", "agent_type": "live-docs:docs-researcher",
        "last_assistant_message": good, "agent_transcript_path": tx,
    }, env2) is None
    assert _run_hook(REPORT_CHECK, {
        "session_id": "sess:1", "agent_id": "f1", "agent_type": "live-docs:fact-checker",
        "last_assistant_message": verdict, "agent_transcript_path": tx,
    }, env2) is None
    ans = (
        f"Hooks run shell commands.\n\n## Details\n- [Hooks]({HOOKS_URL}).\n\n"
        f"## What the docs don't say\n- None.\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
    )
    blocked = _run_hook(ANSWER_CHECK, {"session_id": "sess.1", "last_assistant_message": ans}, env2)
    assert blocked and "No fact check ran" in blocked["reason"]

    # 4. Empty session_id writes no shared state files
    assert _run_hook(REPORT_CHECK, {
        "session_id": "", "agent_id": "r-empty", "agent_type": "live-docs:docs-researcher",
        "last_assistant_message": good, "agent_transcript_path": tx,
    }, env2) is None
    assert not any("empty" in p.name for p in state2.iterdir())


def test_prop_quotes_nonvacuous_decimal_lines_and_markdown_norm(tmp_path):
    """Universal invariant: quotes_not_in_pages rejects whitespace/punctuation/1-char
    quotes (even for uncached files), parses leading-zero line numbers in base 10
    without crashing or skipping later lies, rejects line 0 / reversed ranges /
    huge overflows, normalizes _italic_ and parenthesized link URLs, and skips
    example citations inside fenced code blocks.

    Locks down: INV-HK-13, INV-HK-14, INV-HK-15, INV-HK-17.
    """
    cache = tmp_path / "cache"
    cache.mkdir()
    lines = [f"Line {i} placeholder text." for i in range(1, 20)]
    lines[3] = "This is _important_ and __critical__ with [API docs](https://example.com/a_(1)) here."
    lines[11] = "Target quote sitting cleanly on line twelve."
    (cache / "claude-code__page.md").write_text("\n".join(lines) + "\n")

    cases = [
        # Vacuous / trivial quotes must ALL be rejected (even for uncached files)
        ('`claude-code__page.md:1` " "', False, "space"),
        ('`claude-code__page.md:1` "***"', False, "stars"),
        ('`claude-code__page.md:1` "[](x)"', False, "empty-link"),
        ('`claude-code__page.md:1` "\\\\"', False, "backslashes"),
        ('`claude-code__page.md:1` "a"', False, "one-char"),
        ('`claude-code__missing.md:1` " "', False, "uncached-space"),
        # Leading-zero octal traps: 08/09 must NOT crash or skip subsequent lies; 010 == decimal 10
        ('`claude-code__page.md:08` "total lie" and `claude-code__page.md:4` "another lie"', False, "octal-08"),
        ('`claude-code__page.md:09` "total lie"', False, "octal-09"),
        ('`claude-code__page.md:010` "Target quote sitting cleanly on line twelve"', True, "octal-010-decimal"),
        # Line 0, reversed range, overflow must ALL be rejected
        ('`claude-code__page.md:0` "Line 1 placeholder text"', False, "line-0"),
        ('`claude-code__page.md:0-0` "Line 1 placeholder text"', False, "range-0-0"),
        ('`claude-code__page.md:10-1` "Line 7 placeholder text"', False, "reversed-range"),
        ('`claude-code__page.md:99999999999999999999` "Line 1 placeholder text"', False, "overflow"),
        # Underscore emphasis & parenthesized link URLs normalize cleanly
        ('`claude-code__page.md:4` "This is important and critical with API docs here"', True, "under-and-parens"),
        # Fenced code block example citation is skipped (no false positive)
        ('```md\n`claude-code__page.md:1` "fabricated example quote"\n```', True, "fenced-example"),
    ]
    script = (
        f'source {shlex.quote(str(LIB_CHECK))}\n'
        f'cache={shlex.quote(str(cache))}\n'
        'for ev in "$@"; do\n'
        '  out=$(printf "%s\\n" "$ev" | quotes_not_in_pages "$cache")\n'
        '  [ -z "$out" ] && echo OK || echo FAIL\n'
        'done\n'
    )
    r = subprocess.run(["bash", "-c", script, "_", *[c[0] for c in cases]],
                       capture_output=True, text=True, timeout=20)
    assert r.returncode == 0 and r.stderr == "", f"stderr={r.stderr!r}"
    outs = r.stdout.splitlines()
    for (ev, should_pass, label), got in zip(cases, outs):
        assert (got == "OK") is should_pass, f"{label}: expected pass={should_pass}, got {got} for {ev!r}"


def test_prop_commonmark_fences_section_body_word_cap_and_scout_fences(tmp_path):
    """Universal invariant: CommonMark fence tracking prevents inline ```code```
    from masking out-of-window dates and prevents nested ````md + ``` from
    exposing code as prose; YAML --- inside fences or Changes considered never
    truncates section_body; fenced ## Sources never bypasses the 1,000-word cap;
    scout setup check accepts ~~~ fences and rejects inline ```text```.

    Locks down: INV-HK-35, INV-HK-36, INV-HK-37, INV-HK-38.
    """
    env, _, _, state = _hook_env(tmp_path)
    state.mkdir(parents=True, exist_ok=True)
    tx_res = _make_tx(tmp_path / "res.jsonl", [
        "bash section-search.sh 'hooks'",
        "grep -l -i -F -e 'hook' '/c'/*.md",
    ])

    # 1. Paired inline ```note``` cannot hide out-of-window date in migration checklist (INV-HK-37)
    mig_rep = (
        "Summary: 1 item\nWindow UTC: 2026-12-01T00:00:00Z to 2026-12-08T00:00:00Z\n\n"
        "```note```\n## Checklist\n"
        f"- [ ] `a.py:1` [2020-01-01] old. [Hooks]({HOOKS_URL}), {EV}\n"
        "```end```\n## Changes considered\nNone.\n## Sources\n"
        f"- [Hooks]({HOOKS_URL})\n"
    )
    out = _run_hook(REPORT_CHECK, {
        "session_id": "f1", "agent_id": "fa1", "agent_type": "live-docs:migration-guide",
        "last_assistant_message": mig_rep, "agent_transcript_path": _make_tx(tmp_path / "m1.jsonl", []),
    }, env)
    assert out and "Window UTC" in out["reason"]

    # 2. Nested 4-backtick outer fence containing 3-backtick inner block stays code (INV-HK-37)
    nested_ans = (
        "Resume sessions by passing their ID.\n\n## Example\n"
        "````markdown\n```text\nThe session file must exist on the same host.\n```\n````\n\n"
        f"## What the docs don't say\n- None.\n\n## Sources\n- [SDK]({SDK_SESS_URL})\n"
    )
    (state / "answer-due-f2").write_text(f"researcher\n{SDK_SESS_URL}\n")
    (state / "factcheck-f2").write_text("")
    assert _run_hook(ANSWER_CHECK, {"session_id": "f2", "last_assistant_message": nested_ans}, env) is None

    # 3. Fenced ## Sources cannot bypass 1,000-word cap in report-check or answer-check (INV-HK-35)
    filler = " ".join(f"word{k}" for k in range(1100))
    fenced_sources = f"```markdown\n## Sources\n- [Hooks]({HOOKS_URL})\n```\n"
    big_rep = (
        f"Answer: Short.\n\n{fenced_sources}\n## Findings\n- {filler} [Hooks]({HOOKS_URL}), {EV}\n\n"
        f"## Gaps\nNone\n\n## Searches\n- `section-search.sh 'hooks'`\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
    )
    out_r = _run_hook(REPORT_CHECK, {
        "session_id": "f3", "agent_id": "fa3", "agent_type": "live-docs:docs-researcher",
        "last_assistant_message": big_rep, "agent_transcript_path": tx_res,
    }, env)
    assert out_r and "Keep it under 900" in out_r["reason"]

    big_ans = (
        f"Short sentence.\n\n{fenced_sources}\n## Details\n{filler} [Hooks]({HOOKS_URL}).\n\n"
        f"## What the docs don't say\n- None.\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
    )
    (state / "answer-due-f3").write_text(f"researcher\n{HOOKS_URL}\n")
    (state / "factcheck-f3").write_text("")
    out_a = _run_hook(ANSWER_CHECK, {"session_id": "f3", "last_assistant_message": big_ans}, env)
    assert out_a and "Keep it to 1000" in out_a["reason"]

    # 4. Scout 9 items with col-0 YAML --- inside item 1's fence still hits >7 cap (INV-HK-36)
    items_yaml = [f"1. **Skill 1**: setup. [Hooks]({HOOKS_URL}), {EV}\n```yaml\n---\nname: x\n---\n```"]
    for i in range(2, 10):
        items_yaml.append(f"{i}. **F{i}**: setup. [Hooks]({HOOKS_URL}), {EV}\n```json\n{{}}\n```")
    scout_9 = (
        "Hooks save time.\n\n## Features that replace manual work\n"
        + "\n".join(items_yaml)
        + f"\n\n## Already using well\nNothing.\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
    )
    out_sr = _run_hook(REPORT_CHECK, {
        "session_id": "f4", "agent_id": "fa4", "agent_type": "live-docs:feature-scout",
        "last_assistant_message": scout_9, "agent_transcript_path": _make_tx(tmp_path / "s4.jsonl", []),
    }, env)
    assert out_sr and "lists 9 features" in out_sr["reason"]
    (state / "answer-due-f4").write_text(f"scout\n{HOOKS_URL}\n")
    (state / "factcheck-f4").write_text("")
    out_sa = _run_hook(ANSWER_CHECK, {"session_id": "f4", "last_assistant_message": scout_9}, env)
    assert out_sa and "lists 9 features" in out_sa["reason"]

    # 5. Scout setup accepts ~~~json fence and rejects bare inline ```claude``` (INV-HK-38)
    for tag, body, should_pass in [
        ("tilde", f"1. **F1**: ok. [Hooks]({HOOKS_URL})\n~~~json\n{{}}\n~~~", True),
        ("inline", f"1. **F1**: run ```claude``` directly. [Hooks]({HOOKS_URL})", False),
    ]:
        ans_s = (
            f"Hooks save time.\n\n## Features that replace manual work\n{body}\n\n"
            f"## Already using well\nNothing.\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
        )
        (state / f"answer-due-{tag}").write_text(f"scout\n{HOOKS_URL}\n")
        (state / f"factcheck-{tag}").write_text("")
        res = _run_hook(ANSWER_CHECK, {"session_id": tag, "last_assistant_message": ans_s}, env)
        assert (res is None) is should_pass, f"tag={tag}: got {res}"


def test_prop_doc_links_titles_angle_brackets_http_and_fences(tmp_path):
    """Universal invariant: CommonMark link titles, <angle-bracket> URLs, and
    http:// Claude docs URLs cannot bypass unknown_doc_links or unread checks,
    while links inside fenced code blocks never trigger false positives.

    Locks down: INV-HK-19.
    """
    env, _, _, state = _hook_env(tmp_path)
    state.mkdir(parents=True, exist_ok=True)
    tx = _make_tx(tmp_path / "tx.jsonl", ["bash section-search.sh 'hooks'"])

    bypass_links = [
        '[Fake](https://code.claude.com/docs/en/made-up "Docs title")',
        "[Fake](<https://code.claude.com/docs/en/made-up>)",
        "<https://code.claude.com/docs/en/made-up>",
        "[Fake](http://code.claude.com/docs/en/made-up)",
        '[Unread](https://platform.claude.com/docs/en/api/messages "API")',
    ]
    for i, link_md in enumerate(bypass_links):
        # Test in answer-check (report only cited HOOKS_URL)
        ans = (
            f"Summary sentence.\n\n## Notes\n- See {link_md}.\n\n"
            f"## What the docs don't say\n- None.\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
        )
        sid = f"lk{i}"
        (state / f"answer-due-{sid}").write_text(f"researcher\n{HOOKS_URL}\n")
        (state / f"factcheck-{sid}").write_text("")
        out_a = _run_hook(ANSWER_CHECK, {"session_id": sid, "last_assistant_message": ans}, env)
        assert out_a and out_a["decision"] == "block", f"answer-check missed {link_md!r}"

        if i < 4:
            rep = (
                f"Answer: ok.\n\n## Findings\n- Uses {link_md}, {EV}\n\n"
                f"## Gaps\nNone\n\n## Searches\n- `section-search.sh 'hooks'`\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
            )
            out_r = _run_hook(REPORT_CHECK, {
                "session_id": f"lr{i}", "agent_id": f"lra{i}", "agent_type": "live-docs:docs-researcher",
                "last_assistant_message": rep, "agent_transcript_path": tx,
            }, env)
            assert out_r and "paths_manifest.json" in out_r["reason"], f"report-check missed {link_md!r}"

    # Fenced code-block link must NOT false-positive in either hook
    fenced_ans = (
        f"Summary sentence.\n\n## Notes\n```md\n[Example](https://code.claude.com/docs/en/example-only)\n```\n\n"
        f"## What the docs don't say\n- None.\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
    )
    (state / "answer-due-lcode").write_text(f"researcher\n{HOOKS_URL}\n")
    (state / "factcheck-lcode").write_text("")
    assert _run_hook(ANSWER_CHECK, {"session_id": "lcode", "last_assistant_message": fenced_ans}, env) is None


def test_prop_transcript_zero_bash_whole_cache_grep_gaps_and_multiline_search(tmp_path):
    """Universal invariant: readable transcripts with an assistant turn and 0 Bash
    calls enforce search rules; WHOLE_CACHE_GREP rejects subset globs and chained
    commands while accepting -e 'a|b' before -l and --files-with-matches; ## Gaps
    catches numbered/+/plain lines; migration accepts multiline \\-continued and
    double-quoted project-search.sh calls while rejecting && echo chaining;
    unbolded auditor findings and * researcher findings require evidence.

    Locks down: INV-HK-20, INV-HK-21, INV-HK-22, INV-HK-24, INV-HK-25.
    """
    env, _, _, _ = _hook_env(tmp_path)

    # 1. Valid transcript with assistant turn and 0 Bash calls -> blocks researcher & migration (INV-HK-20)
    tx_zero = tmp_path / "zero_bash.jsonl"
    tx_zero.write_text(
        json.dumps({"type": "user", "message": {"content": "Research hooks"}}) + "\n"
        + json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "Done"}]}}) + "\n"
    )
    closed_rep = (
        f"Answer: Hooks are the only way.\n\n## Findings\n- Hooks run [Hooks]({HOOKS_URL}), {EV}\n\n"
        f"## Gaps\nNone\n\n## Searches\n- none\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
    )
    out_z = _run_hook(REPORT_CHECK, {
        "session_id": "zb1", "agent_id": "zba1", "agent_type": "live-docs:docs-researcher",
        "last_assistant_message": closed_rep, "agent_transcript_path": str(tx_zero),
    }, env)
    assert out_z and "no section search" in out_z["reason"] and "whole-cache search" in out_z["reason"]

    mig_rep = (
        f"Summary: 0 items\n## Checklist\n- None.\n\n"
        f"## Changes considered\n- `oldKey`: none\n---\n- **`hiddenKey`**: none\n\n"
        f"## Sources\n- [Hooks]({HOOKS_URL})\n"
    )
    out_zm = _run_hook(REPORT_CHECK, {
        "session_id": "zb2", "agent_id": "zba2", "agent_type": "live-docs:migration-guide",
        "last_assistant_message": mig_rep, "agent_transcript_path": str(tx_zero),
    }, env)
    assert out_zm and "oldKey" in out_zm["reason"] and "hiddenKey" in out_zm["reason"]

    # 2. WHOLE_CACHE_GREP precision (INV-HK-21)
    wc_cases = [
        ("grep -l -i -F -e 'x' '/c/claude-code__*.md'", False, "subset-glob"),
        ("grep -l -i -F -e 'x' '/c/one.md'; echo '*.md'", False, "chained-echo"),
        ("grep -i -E -e 'a|b' -l '/c'/*.md", True, "pipe-in-pattern-before-l"),
        ("grep --files-with-matches -i -F -e 'x' '/c'/*.md", True, "long-flag"),
        ("(files=$(grep -l -i -F -e 'x' '/c'/*.md) || exit $?)", True, "subshell-wrapper"),
    ]
    for i, (cmd_s, should_pass, label) in enumerate(wc_cases):
        tx = _make_tx(tmp_path / f"wc_{i}.jsonl", ["bash section-search.sh 'hooks'", cmd_s])
        out = _run_hook(REPORT_CHECK, {
            "session_id": f"wcg{i}", "agent_id": f"wcga{i}", "agent_type": "live-docs:docs-researcher",
            "last_assistant_message": closed_rep, "agent_transcript_path": tx,
        }, env)
        assert (out is None) is should_pass, f"{label}: expected pass={should_pass}, got {out}"

    # 3. ## Gaps numbered, +, and plain text caught (INV-HK-22)
    tx_no_wc = _make_tx(tmp_path / "nowc.jsonl", ["bash section-search.sh 'hooks'"])
    for i, gap_line in enumerate(["1. Hook timeout limit.", "+ Retry policy.", "Concurrency semantics."]):
        grep_rep = (
            f"Answer: Hooks run commands.\n\n## Findings\n- Hooks run [Hooks]({HOOKS_URL}), {EV}\n\n"
            f"## Gaps\n{gap_line}\n\n## Searches\n- `section-search.sh 'hooks'`\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
        )
        out = _run_hook(REPORT_CHECK, {
            "session_id": f"gp{i}", "agent_id": f"gpa{i}", "agent_type": "live-docs:docs-researcher",
            "last_assistant_message": grep_rep, "agent_transcript_path": tx_no_wc,
        }, env)
        assert out and "whole-cache search" in out["reason"], f"missed gap {gap_line!r}"

    # 4. Migration multiline backslash continuation, double-quoted args, and && echo bypass (INV-HK-24)
    mig_cases = [
        ("bash project-search.sh '/proj' \\\n  'oldKey' \\\n  'hiddenKey'", True, "multiline-continuation"),
        ('bash project-search.sh "/proj" "oldKey" "hiddenKey"', True, "double-quoted"),
        ("bash project-search.sh '/proj' 'oldKey' && echo 'hiddenKey'", False, "chained-echo-bypass"),
    ]
    for i, (cmd_s, should_pass, label) in enumerate(mig_cases):
        tx = _make_tx(tmp_path / f"mc_{i}.jsonl", [cmd_s])
        out = _run_hook(REPORT_CHECK, {
            "session_id": f"migc{i}", "agent_id": f"migca{i}", "agent_type": "live-docs:migration-guide",
            "last_assistant_message": mig_rep, "agent_transcript_path": tx,
        }, env)
        assert (out is None) is should_pass, f"{label}: expected pass={should_pass}, got {out}"

    # 5. Unbolded auditor finding under Security and * researcher finding require evidence (INV-HK-25)
    unbold_audit = (
        "Summary: 0 invalid, 0 deprecated, 1 security, 0 missing, 0 fine\n"
        f"Scope: /p is the root of its git repository. Parent memory: none. [Memory]({MEMORY_URL})\n\n"
        "## Findings\n### Invalid\nNone found.\n### Deprecated/superseded\nNone found.\n"
        f"### Security\n- `.claude/settings.json:permissions.allow[0]`: bare Bash rule. [Hooks]({HOOKS_URL})\n"
        "### Missing recommended\nNone found.\n### Fine\nNone found.\n\n"
        f"## Not covered by the docs\nNone found.\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
    )
    out_ua = _run_hook(REPORT_CHECK, {
        "session_id": "ua1", "agent_id": "uaa1", "agent_type": "live-docs:config-auditor",
        "last_assistant_message": unbold_audit, "agent_transcript_path": _make_tx(tmp_path / "ua.jsonl", []),
    }, env)
    assert out_ua and "No quoted docs line" in out_ua["reason"]

    star_res = (
        f"Answer: Hooks run.\n\n## Findings\n* Uncited star bullet [Hooks]({HOOKS_URL})\n\n"
        f"## Gaps\nNone\n\n## Searches\n- `section-search.sh 'hooks'`\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
    )
    out_sr = _run_hook(REPORT_CHECK, {
        "session_id": "sr1", "agent_id": "sra1", "agent_type": "live-docs:docs-researcher",
        "last_assistant_message": star_res, "agent_transcript_path": tx_no_wc,
    }, env)
    assert out_sr and "No quoted docs line" in out_sr["reason"]


def test_prop_factcheck_rightmost_arrow_draft_only_and_surviving_emphasis(tmp_path):
    """Universal invariant: checked_claims splits on rightmost '" → ' so claims
    containing '" → "' are stored whole; [draft only] strips skill boilerplate
    and handles trailing whitespace; surviving_claims catches multi-word italics,
    __bold__, and punctuation-adjacent emphasis while preserving snake_case.

    Locks down: INV-HK-27, INV-HK-28, INV-HK-29 (LIVE-BUG-01).
    """
    env, _, _, state = _hook_env(tmp_path)
    state.mkdir(parents=True, exist_ok=True)
    tx_fc = _make_tx(
        tmp_path / "fc.jsonl", [],
        user_messages=[
            "Base directory for this skill: /x/plugin/skills/run-fact-checker\n\n"
            "Check each claim in the draft answer below against the docs line it rests\n"
            "on, and return your report:\n\n"
            "Draft aside to drop cleanly\n\n"
            "The text above contains a draft and its evidence, inline or grouped below."
        ],
    )

    # 1. Rightmost `" → ` preserves claim containing `" → "` (INV-HK-27)
    arrow_claim = 'Rename "old" → "new" everywhere'
    rep_arrow = (
        f'Verdict: 1 claim checked, 1 to change\n## Changes\n'
        f'- "{arrow_claim}" → "Only in POST". {EV}\n## Checked\n- 0 claims match.\n'
    )
    assert _run_hook(REPORT_CHECK, {
        "session_id": "arr", "agent_id": "arra", "agent_type": "live-docs:fact-checker",
        "last_assistant_message": rep_arrow, "agent_transcript_path": tx_fc,
    }, env) is None
    assert (state / "factcheck-arr").read_text().splitlines() == [arrow_claim]

    # 2. [draft only] rejects boilerplate & 1-char trivia, accepts real draft even with trailing spaces (INV-HK-28)
    for tag, line, should_pass in [
        ("boil1", '- "Base directory for this skill" → remove. [draft only]', False),
        ("boil2", '- "Check each claim in the draft" → remove. [draft only]', False),
        ("boil3", '- "The text above contains a draft" → remove. [draft only]', False),
        ("short", '- "a" → remove. [draft only]', False),
        ("trail", '- "Draft aside to drop cleanly" → remove. [draft only]   ', True),
    ]:
        rep = f"Verdict: 1 claim checked, 1 to change\n## Changes\n{line}\n## Checked\n- 0 claims match.\n"
        out = _run_hook(REPORT_CHECK, {
            "session_id": f"do_{tag}", "agent_id": f"doa_{tag}", "agent_type": "live-docs:fact-checker",
            "last_assistant_message": rep, "agent_transcript_path": tx_fc,
        }, env)
        assert (out is None) is should_pass, f"{tag}: expected pass={should_pass}, got {out}"

    # 3. surviving_claims catches multi-word italics, __bold__, and punctuated emphasis (INV-HK-29 / LIVE-BUG-01)
    claim = 'The "fast" mode never saves a session'
    variants = [
        'The "fast" mode never saves a _session_.',
        'The "fast" mode never saves a *session*.',
        'The "fast" mode *never saves* a session.',
        'The "fast" mode _never saves_ a session.',
        'The __"fast"__ mode never saves a session.',
        'The *"fast"* mode never saves a session!',
        '(*The* "fast" mode never saves a *session*!)',
        'The "fast" _mode_ never saves a session,',
    ]
    for i, rendered in enumerate(variants):
        ans = (
            f"Summary sentence.\n\n## Notes\n- {rendered}\n\n"
            f"## What the docs don't say\n- None.\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
        )
        sid = f"emp{i}"
        (state / f"answer-due-{sid}").write_text(f"researcher\n{HOOKS_URL}\n")
        (state / f"factcheck-{sid}").write_text(claim + "\n")
        out = _run_hook(ANSWER_CHECK, {"session_id": sid, "last_assistant_message": ans}, env)
        assert out and claim in out["reason"], f"surviving_claims missed variant: {rendered!r}"


def test_prop_sdk_host_audit_precision_and_opening_edge_cases(tmp_path):
    """Universal invariant: SDK host check catches 2-line wraps, _same_, [same](#x),
    'can only be resumed', and table rows with unrelated 'By default' while allowing
    valid negations; audit check ignores hyphenated '2 fine-grained', checks
    abbreviated counts, catches non-adjacent/trailing/escaped/uppercase DIFF
    duplicates, and requires Scope: before ## Findings; opening check catches
    leading-space headings, smart-quote and link-period splits, and allows E.g./U.S.

    Locks down: INV-HK-30, INV-HK-31, INV-HK-32, INV-HK-33, INV-HK-34.
    """
    env, _, _, state = _hook_env(tmp_path)
    state.mkdir(parents=True, exist_ok=True)

    # 1. SDK host edge cases (INV-HK-30)
    sdk_cases = [
        ("The session file must exist\non the same host.", True, "line-wrap"),
        ("The session file must exist on the _same_ host.", True, "underscore"),
        ("The session file must exist on the [same](#x) host.", True, "link-label"),
        ("Sessions can only be resumed on the same host.", True, "can-only-be-resumed"),
        ("| Resume | By default creates a new turn. | The session file must exist on the same host. |", True, "table-cell-leak"),
        ("Do not assume a session must run on the same host.", False, "do-not-assume"),
        ("A session must not run only on the same host.", False, "must-not-run-only-on"),
        ("Sessions don't strictly need to run on the same host.", False, "dont-strictly-need"),
    ]
    for i, (body, should_block, label) in enumerate(sdk_cases):
        ans = (
            f"Resume by ID.\n\n## Resume\n{body}\n\n"
            f"## What the docs don't say\n- None.\n\n## Sources\n- [SDK]({SDK_SESS_URL})\n"
        )
        sid = f"sdke{i}"
        (state / f"answer-due-{sid}").write_text(f"researcher\n{SDK_SESS_URL}\n")
        (state / f"factcheck-{sid}").write_text("")
        out = _run_hook(ANSWER_CHECK, {"session_id": sid, "last_assistant_message": ans}, env)
        assert bool(out) is should_block, f"SDK {label}: expected block={should_block}, got {out}"

    # 2. Audit precision: hyphenated prose, abbreviated counts, diff duplicates, Scope position (INV-HK-31/32/33)
    base_audit = (
        "Summary: Checked 2 fine-grained files: 0 Invalid, 0 Deprecated/superseded, 1 Security, 0 Missing recommended, 1 Fine.\n"
        f"Scope: /p is the root of its git repository. Parent memory: none. [Memory]({MEMORY_URL})\n\n"
        "## Findings\n### Invalid\nNone found.\n### Deprecated/superseded\nNone found.\n"
        f"### Security\n- **Rule 1**: broad. [Hooks]({HOOKS_URL}), {EV}\n"
        "### Missing recommended\nNone found.\n"
        f"### Fine\n- **Rule 2**: narrow. [Hooks]({HOOKS_URL}), {EV}\n\n"
        f"## Not covered by the docs\nNone found.\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
    )
    tx_a = _make_tx(tmp_path / "aud.jsonl", [])
    assert _run_hook(REPORT_CHECK, {
        "session_id": "ae0", "agent_id": "aea0", "agent_type": "live-docs:config-auditor",
        "last_assistant_message": base_audit, "agent_transcript_path": tx_a,
    }, env) is None

    # Abbreviated wrong count must block
    bad_abbr = base_audit.replace("0 Deprecated/superseded", "99 deprecated")
    out_ab = _run_hook(REPORT_CHECK, {
        "session_id": "ae1", "agent_id": "aea1", "agent_type": "live-docs:config-auditor",
        "last_assistant_message": bad_abbr, "agent_transcript_path": tx_a,
    }, env)
    assert out_ab and "Deprecated/superseded" in out_ab["reason"]

    # Duplicate diffs: separated context, trailing context, escaped quote, uppercase DIFF
    dup_hunks = [
        '```diff\n  "Read(a)",\n  "Edit(b)",\n- "old"\n+ "Read(a)"\n```',
        '```diff\n+ "Read(a)",\n  "Read(a)"\n```',
        '```diff\n  "Bash(echo \\"hi\\")",\n- "old"\n+ "Bash(echo \\"hi\\")"\n```',
        '```DIFF\n  "Read(a)",\n- "old"\n+ "Read(a)"\n```',
    ]
    for i, hunk in enumerate(dup_hunks):
        rep_d = base_audit.replace("### Missing recommended", f"{hunk}\n### Missing recommended")
        out_d = _run_hook(REPORT_CHECK, {
            "session_id": f"ad{i}", "agent_id": f"ada{i}", "agent_type": "live-docs:config-auditor",
            "last_assistant_message": rep_d, "agent_transcript_path": tx_a,
        }, env)
        assert out_d and "duplicate" in out_d["reason"], f"missed dup hunk {i}"

    # Scope placed inside ## Findings must block in report-check (INV-HK-33)
    bad_scope_pos = (
        base_audit.replace(f"Scope: /p is the root of its git repository. Parent memory: none. [Memory]({MEMORY_URL})\n\n", "")
        .replace("### Fine\n", "### Fine\nScope: /p (no layout phrase)\n")
    )
    out_sp = _run_hook(REPORT_CHECK, {
        "session_id": "asp", "agent_id": "aspa", "agent_type": "live-docs:config-auditor",
        "last_assistant_message": bad_scope_pos, "agent_transcript_path": tx_a,
    }, env)
    assert out_sp and "Scope: line is missing" in out_sp["reason"]

    # 3. Opening line edge cases (INV-HK-34)
    tail = f"\n\n## Details\n- [Hooks]({HOOKS_URL}).\n\n## What the docs don't say\n- None.\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
    open_cases = [
        ("  ## Leading space heading", True, "leading-space-heading"),
        ("He said “yes.” Another sentence follows.", True, "smart-quote-two-sentences"),
        (f"[First sentence.]({HOOKS_URL}) Second sentence.", True, "link-period-two-sentences"),
        ("E.g. hooks run commands on U.S. servers without blocking.", False, "capital-eg-and-us"),
    ]
    for i, (line1, should_block, label) in enumerate(open_cases):
        sid = f"op{i}"
        (state / f"answer-due-{sid}").write_text(f"researcher\n{HOOKS_URL}\n")
        (state / f"factcheck-{sid}").write_text("")
        out = _run_hook(ANSWER_CHECK, {"session_id": sid, "last_assistant_message": line1 + tail}, env)
        assert bool(out) is should_block, f"opening {label}: expected block={should_block}, got {out}"


def test_prop_verifier_hook_regressions_locked_down(tmp_path):
    """Lock down verifier catches #1, #3, #4, #5, #6, #10:
    - Bracketed JSON strings in audit diffs ("Read(app/[id]/page.tsx)") are checked and do not wipe prior kept rules
    - Fenced code blocks cannot satisfy evidence quotes or scout citation requirements
    - Whole-cache grep accepts quoted $(grep ...), for-do/if/!/env//usr/bin/grep forms
    - Storage-scoped Markdown tables ("| Default local storage | ... |") pass and violations emit once
    - safe_id hashes accented non-ASCII even under non-ASCII glob ranges + UTF-8 locale
    - Pre-cache quote check applies _emphasis_ stripping identically to cached checks
    """
    env, _, _, state = _hook_env(tmp_path)
    tx_a = _make_tx(tmp_path / "aud_v.jsonl", [])
    base_audit = (
        "Summary: Focused audit: 0 Invalid, 0 Deprecated/superseded, 1 Security, 0 Missing recommended, 1 Fine.\n"
        f"Scope: /p is the root of its git repository. Parent memory: none. [Memory]({MEMORY_URL})\n\n"
        "## Findings\n### Invalid\nNone found.\n### Deprecated/superseded\nNone found.\n"
        f"### Security\n- **Rule 1**: broad. [Hooks]({HOOKS_URL}), {EV}\n"
        "### Missing recommended\nNone found.\n"
        f"### Fine\n- **Rule 2**: narrow. [Hooks]({HOOKS_URL}), {EV}\n\n"
        f"## Not covered by the docs\nNone found.\n\n## Sources\n- [Hooks]({HOOKS_URL})\n"
    )

    # #1: Direct bracketed duplicate AND collateral non-wipe of earlier kept rule
    for i, hunk in enumerate((
        '```diff\n  "Read(app/[id]/page.tsx)",\n- "Edit(old)"\n+ "Read(app/[id]/page.tsx)"\n```',
        '```diff\n  "Bash(git status)",\n  "Read(app/[id]/page.tsx)",\n- "Bash(rm -rf /)"\n+ "Bash(git status)"\n```',
    )):
        rep = base_audit.replace("### Missing recommended", f"{hunk}\n### Missing recommended")
        out = _run_hook(REPORT_CHECK, {
            "session_id": f"vb{i}", "agent_id": f"vba{i}", "agent_type": "live-docs:config-auditor",
            "last_assistant_message": rep, "agent_transcript_path": tx_a,
        }, env)
        assert out and "duplicate" in out["reason"], f"missed bracketed dup {i}: {out}"

    # #3a: Fenced fabricated quote cannot satisfy items_without_evidence
    rep_fenced_ev = (
        "## Findings\n"
        "- Claim with fenced decoy:\n"
        "  ```md\n"
        f'  `claude-code__hooks.md:2` "FABRICATED QUOTE"\n'
        "  ```\n"
        f"## Gaps\nNone.\n## Searches\n- section-search.sh\n## Sources\n- [Hooks]({HOOKS_URL})\n"
    )
    tx_r = _make_tx(tmp_path / "res_v.jsonl", ["section-search.sh 'hooks'"])
    out_fe = _run_hook(REPORT_CHECK, {
        "session_id": "vfe", "agent_id": "vfea", "agent_type": "live-docs:docs-researcher",
        "last_assistant_message": rep_fenced_ev, "agent_transcript_path": tx_r,
    }, env)
    assert out_fe and "No quoted docs line" in out_fe["reason"], f"fenced quote bypassed: {out_fe}"

    # #3b: Fenced fake link cannot satisfy scout item citation
    scout_fenced_link = (
        "Add one hook to replace manual checks.\n\n"
        "## Features that replace manual work\n"
        "1. **Fake**: text\n"
        "```md\n"
        "[Fake](https://code.claude.com/docs/en/does-not-exist)\n"
        "```\n\n"
        "## Already using well\n- Nothing.\n\n"
        f"## Sources\n- [Hooks]({HOOKS_URL})\n"
    )
    (state / "answer-due-vsf").write_text(f"scout\n{HOOKS_URL}\n")
    (state / "factcheck-vsf").write_text("")
    out_sf = _run_hook(ANSWER_CHECK, {"session_id": "vsf", "last_assistant_message": scout_fenced_link}, env)
    assert out_sf and "citation" in out_sf["reason"], f"fenced scout link bypassed: {out_sf}"

    # #4: Valid whole-cache grep idioms in compound/quoted-substitution commands pass
    closed_rep = (
        f"## Findings\n- Hooks are the only option. {EV}\n"
        "## Gaps\nNone.\n## Searches\n- whole cache\n"
        f"## Sources\n- [Hooks]({HOOKS_URL})\n"
    )
    valid_greps = [
        "files=\"$(grep -l -i -F -e 'foo' '/cache'/*.md)\"",
        "for t in a b; do grep -l -i -F -e \"$t\" '/cache'/*.md; done",
        "if grep -l -i -F -e 'foo' '/cache'/*.md; then echo yes; fi",
        "! grep -l -i -F -e 'foo' '/cache'/*.md",
        "env LC_ALL=C grep -l -i -F -e 'foo' '/cache'/*.md",
        "/usr/bin/grep -l -i -F -e 'foo' '/cache'/*.md",
    ]
    for i, cmd in enumerate(valid_greps):
        tx_g = _make_tx(tmp_path / f"vg{i}.jsonl", ["section-search.sh 'hooks'", cmd])
        out_g = _run_hook(REPORT_CHECK, {
            "session_id": f"vg{i}", "agent_id": f"vga{i}", "agent_type": "live-docs:docs-researcher",
            "last_assistant_message": closed_rep, "agent_transcript_path": tx_g,
        }, env)
        assert out_g is None, f"valid grep #{i} ({cmd}) falsely blocked: {out_g}"

    # #5: Storage-scoped table row passes, and prose+table double violation emits message once
    sdk_url = "https://code.claude.com/docs/en/agent-sdk/sessions"
    mf_path = Path(env["CLAUDE_DOCS_CLONE"]) / "paths_manifest.json"
    mf = json.loads(mf_path.read_text())
    mf["pages"].append({"url": sdk_url, "filename": "sdk.md", "title": "SDK sessions"})
    mf_path.write_text(json.dumps(mf))

    scoped_tbl = (
        "Sessions resume by ID.\n\n"
        "## Storage\n"
        "| Default local storage | Sessions must be resumed on the same host |\n\n"
        "## What the docs don't say\n- None.\n\n"
        f"## Sources\n- [SDK]({sdk_url})\n"
    )
    (state / "answer-due-vst").write_text(f"researcher\n{sdk_url}\n")
    (state / "factcheck-vst").write_text("")
    assert _run_hook(ANSWER_CHECK, {"session_id": "vst", "last_assistant_message": scoped_tbl}, env) is None

    double_bad = (
        "Sessions resume by ID.\n\n"
        "## Storage\n"
        "The session file must exist on the same host.\n\n"
        "| Resume | Sessions must be resumed on the same host |\n\n"
        "## What the docs don't say\n- None.\n\n"
        f"## Sources\n- [SDK]({sdk_url})\n"
    )
    (state / "answer-due-vsd").write_text(f"researcher\n{sdk_url}\n")
    (state / "factcheck-vsd").write_text("")
    out_sd = _run_hook(ANSWER_CHECK, {"session_id": "vsd", "last_assistant_message": double_bad}, env)
    assert out_sd and out_sd["reason"].count("Scope the host requirement") == 1, f"duplicate reason: {out_sd}"

    # #6: safe_id strips/hashes accented UTF-8 even with non-ASCII glob ranges
    r_utf = subprocess.run(
        ["bash", "-c", f'shopt -u globasciiranges 2>/dev/null || true; source "{LIB_CHECK}"; safe_id "café"'],
        env={**os.environ, "LC_ALL": "C.UTF-8"},
        capture_output=True, text=True, timeout=10,
    )
    sid_out = r_utf.stdout.strip()
    assert r_utf.returncode == 0 and sid_out.isascii() and "__" in sid_out, f"bad safe_id: {sid_out!r}"

    # #10: Pre-cache quote check strips _emphasis_ identically to cached check
    uncached_rep = (
        '## Findings\n- Claim `claude-code__uncached_page.md:2` "_a_".\n'
        "## Gaps\nNone.\n## Searches\n- section-search.sh\n"
        f"## Sources\n- [Hooks]({HOOKS_URL})\n"
    )
    out_uc = _run_hook(REPORT_CHECK, {
        "session_id": "vuc", "agent_id": "vuca", "agent_type": "live-docs:docs-researcher",
        "last_assistant_message": uncached_rep, "agent_transcript_path": tx_r,
    }, env)
    assert out_uc and "not at the cited line" in out_uc["reason"], f"uncached _a_ bypassed: {out_uc}"

    # Round-2 #1: mawk 1.3.4 compatibility (no {m,n} interval quantifiers in awk regexes)
    mawk = shutil.which("mawk")
    if mawk:
        mbin = tmp_path / "mawk_bin"
        mbin.mkdir()
        (mbin / "awk").symlink_to(mawk)
        menv = {**env, "PATH": f"{mbin}{os.pathsep}{env['PATH']}"}
        good_rep = (
            f"## Findings\n- Hooks block edits. {EV}\n"
            "## Gaps\nNone.\n## Searches\n- section-search.sh\n"
            f"## Sources\n- [Hooks]({HOOKS_URL})\n"
        )
        assert _run_hook(REPORT_CHECK, {
            "session_id": "vmk", "agent_id": "vmka", "agent_type": "live-docs:docs-researcher",
            "last_assistant_message": good_rep, "agent_transcript_path": tx_r,
        }, menv) is None
        assert _run_hook(REPORT_CHECK, {
            "session_id": "vmkaud", "agent_id": "vmkauda", "agent_type": "live-docs:config-auditor",
            "last_assistant_message": base_audit, "agent_transcript_path": tx_a,
        }, menv) is None


