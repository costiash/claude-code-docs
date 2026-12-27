"""The plugin package and the repo must offer the same first lookup and recovery path."""
import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
FEEDBACK = ".github/ISSUE_TEMPLATE/docs-feedback.yml"
ISSUE_LINK = "https://github.com/costiash/claude-code-docs/issues/new?template=docs-feedback.yml"


@pytest.mark.parametrize("source", ["README.md", "plugin/README.md"])
def test_first_lookup_uses_installed_package_and_an_indexed_source(source):
    marketplace = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
    plugin = json.loads((ROOT / "plugin/.claude-plugin/plugin.json").read_text())
    readme = (ROOT / source).read_text()
    install = f"/plugin install {plugin['name']}@{marketplace['name']}"
    target = "https://code.claude.com/docs/en/agent-sdk/sessions"
    pages = json.loads((ROOT / "paths_manifest.json").read_text())["pages"]
    assert any(p["url"] == target for p in pages)
    assert readme.index("/plugin marketplace add costiash/claude-code-docs") < readme.index(install)
    assert readme.index(install) < readme.index("/docs agent sdk sessions") < readme.index(target)
    assert "/docs status" in readme and "new session" in readme.lower()
    assert all(tool in readme.lower() for tool in ("git", "bash", "curl", "jq", "cache", "model"))
    assert ISSUE_LINK in readme


def test_public_report_requests_a_small_redacted_example():
    assert ISSUE_LINK in (ROOT / "CONTRIBUTING.md").read_text()
    form = yaml.safe_load((ROOT / FEEDBACK).read_text())
    fields = {field["id"]: field for field in form["body"] if "id" in field}
    assert {"symptom", "question", "expected", "observed", "privacy"} <= fields.keys()
    assert fields["privacy"]["attributes"]["options"][0]["required"] is True
    assert "secrets" in fields["privacy"]["attributes"]["options"][0]["label"]
    assert len(fields["symptom"]["attributes"]["options"]) >= 4


def test_package_metadata_sets_realistic_expectations():
    package = json.loads((ROOT / "plugin/.claude-plugin/plugin.json").read_text())
    marketplace = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
    for description in (package["description"], marketplace["metadata"]["description"]):
        assert "cache" in description.lower()
        assert "always" not in description.lower()
