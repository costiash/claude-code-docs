#!/bin/bash
set -euo pipefail

# Claude Code Docs — Uninstaller v3.0.0

echo "Claude Code Docs — Uninstaller v3.0.0"
echo "====================================="
echo ""

INSTALL_DIR="$HOME/.claude-code-docs"
# Set when stdin is not a terminal and the docs directory is left in place:
# the closing line must then say what happened, not "Uninstall complete."
KEPT_NONINTERACTIVE=0

# Legacy hooks: PreToolUse entries holding a hook command install.sh wrote before 0.4.2.
# install.sh and uninstall.sh carry this block word for word; a unit test compares them.
LEGACY_HOOK_JQ='def legacy_command: (.command? // "" | tostring) as $c
    | $c == "~/.claude-code-docs/claude-docs-helper.sh hook-check"
    # 0.1 and 0.2 inlined the clone path, which can be any folder, so only fixed parts count.
    or ($c | startswith("if [[ $(jq -r .tool_input.file_path 2>/dev/null) == *")
        and contains("/.last_pull") and contains("git pull --quiet"));
def legacy_entry: [(.hooks? // null) | if type == "array" then .[] else empty end | legacy_command] | any;'
has_legacy_hooks() {
    # Compared with "true" rather than tested with jq -e, which jq 1.6 answers with 0 on empty input.
    [ "$(jq "$LEGACY_HOOK_JQ"' [(try .hooks.PreToolUse catch null) | if type == "array" then .[] else empty end | legacy_entry] | any' "$1" 2>/dev/null)" = "true" ]
}
# Rewrites the file at the end of any symlink chain, so a dotfiles link stays a
# link; cp -p first so the rewritten file keeps the original's permissions.
# Only the legacy commands go; their matcher group goes too once it holds no other hook.
remove_legacy_hooks() {
    local target="$1" link tmp
    while [ -L "$target" ]; do
        link=$(readlink "$target") || return 1
        case "$link" in
            /*) target=$link ;;
            *) target=$(dirname "$target")/$link ;;
        esac
    done
    # Reserve our own sibling so an existing file or symlink stays untouched.
    tmp=$(mktemp "$target.tmp.XXXXXX") || return 1
    if cp -p "$target" "$tmp" \
        && jq "$LEGACY_HOOK_JQ"' .hooks.PreToolUse = (if (.hooks.PreToolUse | type) == "array" then [.hooks.PreToolUse[] | if legacy_entry then (.hooks |= map(select(legacy_command | not))) | select(.hooks != []) else . end] else .hooks.PreToolUse end)' \
            "$target" > "$tmp" \
        && mv "$tmp" "$target"; then
        return 0
    fi
    rm -f "$tmp"
    return 1
}

echo "To uninstall the plugin, run inside Claude Code:"
echo ""
echo "  /plugin uninstall live-docs@claude-code-docs"
echo ""
echo "Installed it before 3.0, when it was called claude-docs? See"
echo "https://github.com/costiash/claude-code-docs/blob/main/UNINSTALL.md"
echo ""

if [ -d "$INSTALL_DIR" ]; then
    echo "Local documentation found at: $INSTALL_DIR"
    echo ""

    if [ -t 0 ]; then
        REPLY=""
        read -p "Remove local documentation? (y/N): " -n 1 -r || REPLY=""
        echo
        if [[ $REPLY =~ ^[Yy]$ ]]; then
            rm -rf "$INSTALL_DIR"
            echo "Removed $INSTALL_DIR"
        else
            echo "Kept $INSTALL_DIR (documentation files still available locally)"
        fi
    else
        # %q shell-quotes the path so the hint is copy-paste safe whatever
        # characters the home directory contains.
        printf 'Run interactively to remove, or: rm -rf %q\n' "$INSTALL_DIR"
        KEPT_NONINTERACTIVE=1
    fi
fi

# Clean up any legacy artifacts
if [ -f "$HOME/.claude/commands/docs.md" ]; then
    if grep -q "claude-docs-helper" "$HOME/.claude/commands/docs.md" 2>/dev/null; then
        if rm -f "$HOME/.claude/commands/docs.md" 2>/dev/null; then
            echo "Removed legacy /docs command"
        else
            echo "Warning: could not remove legacy /docs command ($HOME/.claude/commands/docs.md)"
        fi
    fi
fi

# settings.json is rewritten only when a legacy hook matched, so a user's own
# hooks and formatting stay byte for byte; a failure is a warning, not an exit.
if [ -f "$HOME/.claude/settings.json" ] && command -v jq >/dev/null 2>&1 \
    && has_legacy_hooks "$HOME/.claude/settings.json"; then
    if remove_legacy_hooks "$HOME/.claude/settings.json"; then
        echo "Removed legacy hooks from settings.json"
    else
        echo "Warning: could not clean legacy hooks from settings.json"
    fi
fi

echo ""
if [ "$KEPT_NONINTERACTIVE" -eq 1 ]; then
    echo "Plugin uninstall instructions printed; local docs kept at $INSTALL_DIR"
else
    echo "Uninstall complete."
fi
echo "To reinstall: /plugin marketplace add costiash/claude-code-docs, then /plugin install live-docs@claude-code-docs"
