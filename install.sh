#!/bin/bash
set -euo pipefail

# Claude Code Docs Installer v3.0.0
# Migration wrapper: routes to plugin install when possible,
# falls back to git clone for environments without plugin support.

echo "Claude Code Docs v3.0.0"
echo "======================="
echo ""

INSTALL_DIR="$HOME/.claude-code-docs"
REPO_URL="https://github.com/costiash/claude-code-docs.git"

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

# Check if Claude Code is available
if [ -d "$HOME/.claude" ]; then
    echo "Claude Code detected."
    echo ""
    echo "The recommended installation method is the Claude Code plugin."
    echo "Run these two commands inside Claude Code:"
    echo ""
    echo "  /plugin marketplace add costiash/claude-code-docs"
    echo "  /plugin install live-docs@claude-code-docs"
    echo ""
    echo "Had it before 3.0, when it was called claude-docs? Run"
    echo "  /plugin marketplace update claude-code-docs"
    echo "then start a new Claude Code session; the README covers the rest:"
    echo "https://github.com/costiash/claude-code-docs#readme"
    echo ""
    echo "The plugin provides:"
    echo "  - /docs command for documentation lookups"
    echo "  - Auto-discovery Skill (Claude reads docs automatically)"
    echo "  - Session-start auto-updates"
    echo "  - Content search and fuzzy matching"
    echo "  - Specialist agents: /docs audit, /docs unlock, /docs upgrade-check"
    echo ""

    # Check for legacy script-install artifacts
    legacy_found=false

    if [ -f "$HOME/.claude/commands/docs.md" ]; then
        # Check if the command references claude-docs-helper.sh (legacy indicator)
        if grep -q "claude-docs-helper" "$HOME/.claude/commands/docs.md" 2>/dev/null; then
            legacy_found=true
        fi
    fi

    # A legacy hook counts, not the plugin's own enabledPlugins entry. Without
    # jq the cleanup cannot edit settings.json, so settings are not checked.
    legacy_hooks=false
    if [ -f "$HOME/.claude/settings.json" ] && command -v jq >/dev/null 2>&1 \
        && has_legacy_hooks "$HOME/.claude/settings.json"; then
        legacy_hooks=true
        legacy_found=true
    fi

    if [ "$legacy_found" = true ]; then
        echo "Legacy script-install artifacts detected."
        echo ""

        if [ -t 0 ]; then
            REPLY=""
            read -p "Clean up legacy artifacts? (y/N): " -n 1 -r || REPLY=""
            echo
            if [[ $REPLY =~ ^[Yy]$ ]]; then
                # Remove legacy /docs command if it references the helper script
                if [ -f "$HOME/.claude/commands/docs.md" ]; then
                    if grep -q "claude-docs-helper" "$HOME/.claude/commands/docs.md" 2>/dev/null; then
                        if rm -f "$HOME/.claude/commands/docs.md" 2>/dev/null; then
                            echo "  Removed legacy /docs command"
                        else
                            echo "  Warning: could not remove legacy /docs command ($HOME/.claude/commands/docs.md)"
                        fi
                    fi
                fi

                # settings.json is rewritten only when a legacy hook matched, and a
                # failure there is a warning, not an exit under set -e.
                if [ "$legacy_hooks" = true ]; then
                    if remove_legacy_hooks "$HOME/.claude/settings.json"; then
                        echo "  Cleaned legacy hooks from settings.json"
                    else
                        echo "  Warning: could not clean legacy hooks from settings.json"
                    fi
                fi

                echo ""
                echo "Legacy artifacts cleaned up."
            fi
        else
            echo "Run this script interactively to clean up, or install the plugin to replace them."
        fi
    fi

    echo ""
    echo "After installing the plugin, restart Claude Code."

else
    echo "Claude Code not detected (no ~/.claude directory)."
    echo ""
    echo "Falling back to git clone..."
    echo "NOTE: Plugin install is recommended when Claude Code is available."
    echo ""

    if ! command -v git >/dev/null 2>&1; then
        echo "git is required for this install, and it was not found. Install git, then re-run this script."
        exit 1
    fi
    # GIT_DIR and the other repo-local variables point git at another repository.
    # GIT_CONFIG_* (user config, such as a url.insteadOf mirror) stay; the hook matches.
    for var in $(git rev-parse --local-env-vars 2>/dev/null | grep -v '^GIT_CONFIG'); do
        unset "$var"
    done
    # Never advise rm -rf: the folder holds the user's generated courses/.
    print_move_aside() {
        printf '  mv %q %q\n' "$INSTALL_DIR" "$INSTALL_DIR.bak"
    }

    if [ -d "$INSTALL_DIR" ]; then
        echo "Updating existing installation..."
        # A pristine depth-1 clone keeps --depth 1 (a plain fetch would download
        # every intermediate metadata commit for nothing); anything with more
        # history keeps it. Shallowness alone is NOT the signal: manifest-diff.sh's
        # --deepen 500 fallback leaves the repo shallow but deep, and re-shallowing
        # it would destroy the history the what's-new / changelog features use.
        # A function (not an array/unquoted var): "${arr[@]}" on an empty array
        # errors under set -u on bash 3.2 — the macOS bash this script runs on.
        fetch_update() {
            if [ "$(git rev-parse --is-shallow-repository 2>/dev/null)" = "true" ] \
                && [ "$(git rev-list --count HEAD 2>/dev/null)" = "1" ]; then
                git fetch --depth 1 origin main
            else
                git fetch origin main
            fi
        }
        # Without its own .git, git finds an enclosing repo (a dotfiles HOME) and
        # the reset below would hit that repo; only the clone's own top level passes.
        if ! cd "$INSTALL_DIR" || [ "$(git rev-parse --show-toplevel 2>/dev/null)" != "$(pwd -P)" ]; then
            echo "Cannot update $INSTALL_DIR: it is not a working git clone (its .git is missing or damaged)."
            echo "Move it aside (your courses/ go with it) and re-run this script:"
            print_move_aside
            exit 1
        fi
        # reset --hard (not pull --ff-only) so a history rewrite is absorbed cleanly.
        fetch_update && git reset --hard origin/main || {
            echo "Update failed. Check your network connection and re-run this script."
            echo "If it keeps failing, move the folder aside (your courses/ go with it) and re-run:"
            print_move_aside
            exit 1
        }
    else
        git clone --depth 1 "$REPO_URL" "$INSTALL_DIR" || {
            echo "Clone failed. Check your network connection."
            exit 1
        }
    fi

    # v2: the clone holds only metadata; fetch the actual pages into the cache.
    if [ -x "$INSTALL_DIR/plugin/scripts/fetch-docs.sh" ]; then
        echo "Fetching documentation pages into the cache (this can take a minute)..."
        "$INSTALL_DIR/plugin/scripts/fetch-docs.sh" sync || echo "Cache sync incomplete — pages fetch on demand."
    fi

    if command -v jq >/dev/null 2>&1; then
        DOC_COUNT=$(jq '.pages | length' "$INSTALL_DIR/paths_manifest.json" 2>/dev/null || echo "?")
    else
        DOC_COUNT="?"
    fi
    echo ""
    echo "Documentation installed: $DOC_COUNT pages indexed at $INSTALL_DIR (pages cached in $INSTALL_DIR/cache/)"
    echo ""
    echo "To use with Claude Code later, install the plugin:"
    echo "  /plugin marketplace add costiash/claude-code-docs"
    echo "  /plugin install live-docs@claude-code-docs"
fi

echo ""
echo "Documentation: https://github.com/costiash/claude-code-docs"
