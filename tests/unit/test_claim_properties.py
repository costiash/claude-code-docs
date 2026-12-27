"""Inject rejected extras into a corrected answer, one location at a time.

The checker verdict is synthetic. These tests check its effect on the actual
hooks. Deciding whether the wording overstates the evidence needs review.
"""

import shutil

import pytest

import test_hook_checks as hooks

pytestmark = pytest.mark.skipif(not shutil.which("jq"), reason="requires jq")
claim_env = hooks.env


def test_rejected_extras_cannot_survive_in_supplementary_text(claim_env, tmp_path):
    examples = [
        ("Print mode runs without sessions", "Print mode runs without interaction"),
        ("Resume always needs the original machine", "Check session availability"),
        ("The runtime meets the TLS requirement", "Runtime version unverified"),
        ("Schema support starts in the fix release", "The fix changes invalid input handling"),
        ("The example pairing is mandatory", "The example uses both options"),
        ("The helper returns an ID", "The returned object contains an ID"),
        ("The tracked file affects all collaborators", "The file is tracked"),
        ("A configuration flag runs a program", "The wildcard grants all subcommands"),
        ("The rename affects every response", "Only responses containing this field change"),
        ("The wrapper hides all diagnostics", "The parser error uses a fixed message"),
        ("Only list results have this field", "The list response includes this field"),
        ("Every consumer must change", "Check consumers that read the renamed fields"),
        ("The request will succeed", "The header is optional"),
        ("Sync will fill the gap", "Check the snapshot after syncing"),
    ]
    changes = "".join(f'- "{claim}" → remove. {hooks.EV2}\n' for claim, _ in examples)
    verdict = (f"Verdict: {len(examples)} claims checked, {len(examples)} to change\n"
               f"\n## Changes\n{changes}\n## Checked\n- 0 claims match their lines.\n"
               f"\nDelivery: {examples[0][1]}.\n")
    template = ("{}.\n\n## {}\n- {}\n| Schema | {} |\n"
                "## What the docs don't say\n- {}\n- {}\n"
                "## Notes\n- {}\n- {}\n- {}\n- {}\n"
                "## Changes considered\n| {} | {} |\n- {}\n- {}\n"
                f"## Sources\n- [Reference]({hooks.HOOKS_URL})\n")
    report_tx = hooks.transcript(tmp_path, hooks.FULL_RUN)
    check_tx = hooks.transcript(tmp_path, [], worker="run-fact-checker", name="check.jsonl")
    for defect in [None, *range(len(examples))]:
        assert hooks.report_check(claim_env, hooks.GOOD_REPORT, report_tx, agent_id=f"r{defect}") is None
        assert hooks.report_check(claim_env, verdict, check_tx, agent="live-docs:fact-checker",
                                  agent_id=f"c{defect}") is None
        answer = template.format(*(bad if i == defect else good
                                   for i, (bad, good) in enumerate(examples)))
        result = hooks.answer_check(claim_env, answer, mark=False)
        if defect is None:
            assert result is None
        else:
            assert result and result["decision"] == "block"
            assert examples[defect][0] in result["reason"]
