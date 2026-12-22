"""The plugin's identity: the name both manifests carry, the marketplace
`renames` map that moves the old `claude-docs` name's enabled setting to
`live-docs`, and the absence of the old namespace and install string from the
shipped plugin, the user-facing files, the maintainer docs and CI workflows."""

import json
import re
import struct
from pathlib import Path

import pytest

PLUGIN_DIR = Path(__file__).parent.parent.parent / "plugin"
PLUGIN_JSON = PLUGIN_DIR / ".claude-plugin" / "plugin.json"
PLUGIN_ICON = PLUGIN_JSON.with_name("icon.png")


def _plugin_name():
    return json.loads(PLUGIN_JSON.read_text())["name"]


# Plugin identity. Claude Code namespaces every skill and agent under the
# plugin name, and users type it in `/plugin install <name>@<marketplace>`.
# The name changed from `claude-docs` to `live-docs` in 3.0 because
# `claude plugin validate` rejects names that start with `claude-`.
REPO_ROOT = PLUGIN_DIR.parent
MARKETPLACE_JSON = REPO_ROOT / ".claude-plugin" / "marketplace.json"
PLUGIN_NAME = "live-docs"
OLD_PLUGIN_NAME = "claude-docs"
MARKETPLACE_NAME = "claude-code-docs"
INSTALL_STRING = f"{PLUGIN_NAME}@{MARKETPLACE_NAME}"
# The old install string, or the old namespace in front of a component
# (`claude-docs:<component>`, `/claude-docs:docs`, `@agent-claude-docs:<agent>`).
# A namespace has no space after its colon, so prose such as "claude-docs: the
# lookup skill", which names the skill that keeps the name, does not match.
OLD_NAME_PATTERN = re.compile(
    rf"{re.escape(OLD_PLUGIN_NAME)}@|(?:(?<![\w-])/?|(?<=@agent-)){re.escape(OLD_PLUGIN_NAME)}:(?=\S)"
)


@pytest.mark.parametrize("text,old", [
    ("call claude-docs:config-auditor", True),
    ("auto-namespaced `claude-docs:<name>`", True),
    ("every `claude-docs:*` agent", True),
    ("run /claude-docs:docs", True),
    ("/plugin install claude-docs@claude-code-docs", True),
    ("ask @agent-claude-docs:docs-researcher", True),
    ("@agent-claude-docs-audit:x", False),
    ("the claude-docs: lookup skill", False),
    ('"claude-docs": "live-docs"', False),
    ("the `claude-docs` skill and claude-docs-audit", False),
])
def test_old_name_pattern(text, old):
    assert bool(OLD_NAME_PATTERN.search(text)) is old
# Text files outside plugin/ that tell users how to install, call, or remove
# it. og-image.png also shows the install command, but these tests do not
# read images.
USER_FACING_FILES = ["README.md", "UNINSTALL.md", "install.sh", "uninstall.sh", "index.html"]
# Maintainer docs and CI workflows. They need not carry the install string,
# so only the old-name scan reads them.
MAINTAINER_FILES = ["CONTRIBUTING.md", "ARCHITECTURE.md", "CLAUDE.md"]
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"


def _marketplace():
    return json.loads(MARKETPLACE_JSON.read_text())


def _plugin_entry():
    entries = [e for e in _marketplace()["plugins"] if e.get("source") == "./plugin"]
    assert len(entries) == 1, f"expected one marketplace entry with source ./plugin, got {entries}"
    return entries[0]


def _files_scanned_for_old_name():
    files = sorted(p for p in PLUGIN_DIR.rglob("*")
                   if p.is_file() and p != PLUGIN_ICON and "__pycache__" not in p.parts)
    workflows = sorted(p for p in WORKFLOWS_DIR.glob("*.yml") if p.is_file())
    return (files + [REPO_ROOT / name for name in USER_FACING_FILES + MAINTAINER_FILES]
            + workflows)


def _resolve_rename(renames, old):
    # Follow `old` through every name that is itself renamed and return where
    # the chain ends. A cycle fails, the same rule `claude plugin validate`
    # applies, so a cyclic map cannot hang the test.
    seen, name = {old}, renames[old]
    while name in renames:
        assert name not in seen, f"renames.{old}: chain does not resolve (cycle)"
        seen.add(name)
        name = renames[name]
    return name


class TestPluginIdentity:
    def test_directory_icon_is_a_square_png_in_the_package(self):
        assert not PLUGIN_ICON.is_symlink()
        assert PLUGIN_ICON.stat().st_size < 2_000_000
        with PLUGIN_ICON.open("rb") as icon:
            assert icon.read(16) == b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
            width, height = struct.unpack(">II", icon.read(8))
        assert 512 <= width == height <= 2048

    def test_plugin_json_and_marketplace_entry_agree(self):
        assert _plugin_name() == PLUGIN_NAME
        assert _plugin_entry()["name"] == PLUGIN_NAME

    def test_marketplace_entry_description_cannot_differ(self):
        # plugin.json carries the description; an entry description, if
        # present, must equal plugin.json's.
        description = json.loads(PLUGIN_JSON.read_text())["description"]
        assert _plugin_entry().get("description", description) == description

    def test_marketplace_keeps_its_own_name(self):
        # Users type the marketplace name after `@`; only the plugin was renamed.
        assert _marketplace()["name"] == MARKETPLACE_NAME

    def test_renames_map_moves_the_old_name(self):
        # The map is append-only history: a later rename adds a second entry,
        # so only the end of the chain from the old name is pinned.
        renames = _marketplace().get("renames")
        assert isinstance(renames, dict), "marketplace.json has no top-level renames map"
        assert OLD_PLUGIN_NAME in renames, f"renames has no {OLD_PLUGIN_NAME!r} entry"
        assert _resolve_rename(renames, OLD_PLUGIN_NAME) == PLUGIN_NAME

    def test_every_rename_chain_resolves(self):
        # Each chain must end at a listed plugin or at null.
        renames = _marketplace()["renames"]
        listed = {e["name"] for e in _marketplace()["plugins"]}
        for old in renames:
            end = _resolve_rename(renames, old)
            assert end is None or end in listed, f"renames.{old}: chain does not resolve"

    @pytest.mark.parametrize("path", _files_scanned_for_old_name(),
                             ids=lambda p: str(p.relative_to(REPO_ROOT)))
    def test_no_old_namespace_or_install_string(self, path):
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            pytest.skip("not a text file")
        hits = [n for n, line in enumerate(text.splitlines(), 1) if OLD_NAME_PATTERN.search(line)]
        assert not hits, f"{path.name} still uses the old namespace or install string on lines {hits}"

    def test_scan_reaches_the_workflows(self):
        # The workflow glob must not pass the scan above by matching nothing.
        assert list(WORKFLOWS_DIR.glob("*.yml")), f"no workflows found under {WORKFLOWS_DIR}"

    @pytest.mark.parametrize("name", USER_FACING_FILES + ["plugin/skills/docs/SKILL.md"])
    def test_install_string_is_the_new_one(self, name):
        # Guards the scan above: it must not pass because the files went quiet.
        assert INSTALL_STRING in (REPO_ROOT / name).read_text(encoding="utf-8")
