"""Exercise the scout's example filters on synthetic CLI responses only."""

import itertools
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[2] / "plugin"


def test_command_delivery_preserves_user_evidence_and_distinguishes_diagnostics():
    caller = " ".join((PLUGIN / "skills/claude-docs-unlock/SKILL.md").read_text().split())
    scout = " ".join((PLUGIN / "agents/feature-scout.md").read_text().split())
    assert "User observation:" in caller
    assert "captured stdout" in caller and "captured stdout" in scout
    assert "non-whitespace" in scout
    assert "parser exit codes" in scout
    assert "without ellipses" in scout
    assert "trusted input" in scout and "untrusted" in scout
    assert "wrapper policy" in scout
    assert "unrequested flags" in caller


@pytest.mark.skipif(not shutil.which("jq"), reason="requires jq")
def test_single_object_gate_never_emits_an_error_or_a_second_result():
    guide = (PLUGIN / "agents/feature-scout.md").read_text()
    single, = re.findall(r"`(if length == 1 [^`]+)`", guide)
    guard, = re.findall(r"`(select\(\.is_error [^`]+)`", guide)
    # The caller narrows the resulting object to the requested field and values.
    program = f'{single} | {guard} | .category | select(. == "A" or . == "B")'
    success = {"category": "A"}
    flags = [{}, *({"is_error": v} for v in (False, True, "false", 0, None))]
    subtypes = [{}, {"subtype": "success"}, {"subtype": "error"}, {"subtype": None}]
    objects = [success, {"category": "B"}, {"category": "C"}, {}, [success], None]
    for flag, subtype, obj in itertools.product(flags, subtypes, objects):
        payload = {"result": success, **flag, **subtype, "structured_output": obj}
        result = subprocess.run(["jq", "-ers", program], input=json.dumps(payload),
                                capture_output=True, text=True, timeout=5)
        if (flag.get("is_error") is False and subtype.get("subtype") == "success"
                and isinstance(obj, dict) and obj.get("category") in ("A", "B")):
            assert (result.returncode, result.stdout) == (0, obj["category"] + "\n")
        else:
            assert result.returncode != 0 and not result.stdout, payload
    valid = json.dumps({"is_error": False, "subtype": "success", "structured_output": success})
    for raw in ("", "not JSON", valid + "\n" + valid, valid + "\nnull"):
        result = subprocess.run(["jq", "-ers", program], input=raw, capture_output=True,
                                text=True, timeout=5)
        assert result.returncode != 0 and not result.stdout
