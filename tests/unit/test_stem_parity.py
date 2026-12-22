"""Guard the stemming contract: Python (index build) and jq (query) must agree.

If these drift, search degrades silently — a query term stemmed one way in the
index and another way at query time simply stops matching. This runs both
implementations over a fixed word list and asserts equality.
"""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "scripts"))
import build_search_index as bsi

pytestmark = pytest.mark.skipif(not shutil.which("jq"), reason="requires jq")

SEARCH = Path(__file__).resolve().parents[2] / "plugin/skills/claude-docs/scripts/content-search.sh"

WORDS = [
    "hooks", "matcher", "matchers", "running", "uses", "used", "classes", "class",
    "es", "settings", "streaming", "messages", "agents", "sub", "mcp", "caching",
    "thinking", "batch", "processing", "images", "styles", "commands", "tools",
    "servers", "webhooks", "process", "sessions", "examples", "s", "a", "the", "index",
    "indexes", "boxes", "watched", "played", "sing", "ring", "bed", "bes",
]


def jq_stem_all(words):
    # Exercise the shipped stemmer so edits to it cannot silently bypass parity.
    source = SEARCH.read_text()
    start = source.index("def stem:")
    program = source[start:source.index(";", start) + 1] + "\n.[] | stem"
    payload = "[" + ",".join(f'"{w}"' for w in words) + "]"
    out = subprocess.run(
        ["jq", "-r", program], input=payload, capture_output=True, text=True, check=True
    )
    return out.stdout.splitlines()


def test_python_and_jq_stem_agree():
    py = [bsi.stem(w) for w in WORDS]
    jq = jq_stem_all(WORDS)
    assert len(jq) == len(py)
    mismatches = [(w, p, j) for w, p, j in zip(WORDS, py, jq) if p != j]
    assert not mismatches, f"stem parity broken: {mismatches}"
