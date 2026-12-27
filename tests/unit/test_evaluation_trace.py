"""Check that the public pilot extractor can distinguish a clean run from missing evidence."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(not shutil.which("jq"), reason="requires jq")
FILTER = Path(__file__).resolve().parents[2] / "evaluation/trace.jq"
RESULT = {"type": "result", "subtype": "success", "is_error": False, "duration_ms": 12,
          "permission_denials": []}


def measure(events, trial="upgrade-full"):
    return subprocess.run(["jq", "-ers", "--arg", "trial", trial, "-f", str(FILTER)],
                          input="".join(json.dumps(row) + "\n" for row in events),
                          capture_output=True, text=True, timeout=10)


def hook(name, event="SubagentStop", block=False):
    meta = {"type": "system", "hook_event": event, "hook_id": name}
    yield dict(meta, subtype="hook_started")
    output = json.dumps({"decision": "block", "reason": "private"}) if block else ""
    yield dict(meta, subtype="hook_response", outcome="success", exit_code=0, output=output)


def route(retry=False):
    for agent in ("migration-guide", "fact-checker"):
        call_id = f"private-call-{agent}"
        call = {"type": "tool_use", "name": "Skill", "id": call_id, "input": {"skill": f"live-docs:run-{agent}"}}
        yield {"type": "assistant", "message": {"content": [call]}}
        task = {"type": "system", "task_id": f"private-task-{agent}", "tool_use_id": call_id}
        yield dict(task, subtype="task_started", subagent_type=f"live-docs:{agent}")
        if retry and agent == "migration-guide":
            yield from hook("initial", block=True)
        yield from hook(agent)
        yield dict(task, subtype="task_notification", status="completed")
    yield from hook("answer", "Stop")


def test_reports_only_aggregate_tool_text_bytes_and_completed_agents():
    parent = {"type": "tool_result", "content": "é"}
    child = {"type": "tool_result", "content": [{"type": "text", "text": "private"}]}
    events = [{"type": "user", "message": {"content": [parent]}},
              {"type": "user", "parent_tool_use_id": "x", "message": {"content": [child]}},
              *route(retry=True), RESULT]
    result = measure(events)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "upgrade-full\t12\t2\t7\t0\t1\t0\tlive-docs:migration-guide,live-docs:fact-checker\n"
    assert not result.stderr


def test_rejects_incomplete_measurements_and_fallbacks():
    events = list(route())
    assert measure([RESULT], "upgrade-inline").stdout == "upgrade-inline\t12\t0\t0\t0\t0\t0\t-\n"
    for stream in ([RESULT], [*events, {"type": "result", "subtype": "success"}],
                   [*events[1:], RESULT], [*events[:-3], RESULT], [*events, RESULT, RESULT]):
        result = measure(stream)
        assert result.returncode != 0 and not result.stdout
    assert measure([*events, RESULT], "research-full").returncode != 0
    assert measure([*events, RESULT], "upgrade-inline").returncode != 0
    for event_name in ("Stop", "SubagentStop"):
        contaminated = [*hook("private-hook", event_name), RESULT]
        result = measure(contaminated, "upgrade-inline")
        assert result.returncode != 0 and not result.stdout and "private" not in result.stderr


def test_an_extra_background_command_cannot_be_timed_as_a_specialist():
    """The SDK trial spawned a third task during its fact check."""
    extra = {"type": "system", "task_id": "private-shell", "tool_use_id": "private-id",
             "task_type": "local_bash"}
    start = dict(extra, subtype="task_started")
    end = dict(extra, subtype="task_notification", status="completed")
    events = list(route())
    for pos in range(len(events) + 1):
        result = measure([*events[:pos], start, end, *events[pos:], RESULT])
        assert result.returncode != 0 and not result.stdout and "private" not in result.stderr


@pytest.mark.parametrize("first,second", [(0, 1), (1, 4), (4, 5), (4, 9), (9, 12)])
def test_rejects_out_of_order_calls_starts_completions_and_results(first, second):
    events = [*route(), RESULT]
    events[first], events[second] = events[second], events[first]
    result = measure(events)
    assert result.returncode != 0 and not result.stdout and "private" not in result.stderr


@pytest.mark.parametrize("field", ["task_id", "tool_use_id", "status"])
def test_rejects_mismatched_or_failed_completion(field):
    events = [*route(), RESULT]
    events[4][field] = "private-other"
    result = measure(events)
    assert result.returncode != 0 and not result.stdout and "private" not in result.stderr


def check_counts(events, reports, answers):
    result = measure([*events, RESULT])
    assert result.returncode == 0, result.stderr
    assert result.stdout == (
        f"upgrade-full\t12\t0\t0\t0\t{reports}\t{answers}\tlive-docs:migration-guide,live-docs:fact-checker\n"
    )
    assert not result.stderr


def test_empty_success_is_evidence_and_each_stage_is_required():
    events = list(route())
    check_counts(events, 0, 0)
    check_counts([e for e in events if "hook_event" not in e], "unavailable", "unavailable")
    for agent in ("migration-guide", "fact-checker"):
        check_counts([e for e in events if e.get("hook_id") != agent], "unavailable", 0)
    check_counts(events[:-2], 0, "unavailable")
    check_counts([*events[:-2], *hook("rewrite", "Stop", block=True), *events[-2:]], 0, 1)


@pytest.mark.parametrize("bad", [
    {"output": "private-invalid-json"}, {"output": '{"other":"private"}'}, {"output": None},
    {"output": '{"decision":"block"}'}, {"output": '{"decision":"block","reason":"  "}'},
    {"outcome": "error"}, {"exit_code": 1}, {"hook_id": "private-wrong"},
])
def test_invalid_hook_evidence_keeps_timing_and_other_count(bad):
    events = list(route())
    events[-1].update(bad)
    check_counts(events, 0, "unavailable")
    events = list(route(retry=True))
    events[3].update(bad)
    check_counts(events, "unavailable", 0)


def test_incomplete_or_misplaced_hook_pairs_cannot_cover_another_task():
    events = list(route())
    check_counts(events[:3] + events[4:], "unavailable", 0)
    check_counts(events[:2] + events[4:7] + events[2:4] + events[7:], "unavailable", 0)
    check_counts(events[:9] + events[10:] + events[9:10], 0, "unavailable")
    check_counts(events[:7] + events[2:4] + events[9:], "unavailable", 0)
