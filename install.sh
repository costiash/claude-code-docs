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
    echo "before the install command; the README covers the rest of the move:"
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

    # Only a PreToolUse hook whose command names claude-code-docs counts: the
    # same match the cleanup below removes. Grepping the whole file also hit
    # the plugin's own enabledPlugins entry, so every plugin user was told to
    # clean up. The result is compared with "true" rather than tested with
    # jq -e, which jq 1.6 answers with 0 on empty input. Without jq the
    # cleanup cannot edit settings.json, so settings are not checked.
    if [ -f "$HOME/.claude/settings.json" ] && command -v jq >/dev/null 2>&1; then
        if [ "$(jq '[(try .hooks.PreToolUse catch null) | if type == "array" then .[] else empty end | (.hooks? // null) | if type == "array" then .[] else empty end | (.command? // "" | tostring)] | any(contains("claude-code-docs"))' "$HOME/.claude/settings.json" 2>/dev/null)" = "true" ]; then
            legacy_found=true
        fi
    fi

    if [ "$legacy_found" = true ]; then
        echo "Legacy script-install artifacts detected."
        echo ""

        if [ -t 0 ]; then
            read -p "Clean up legacy artifacts? (y/N): " -n 1 -r
            echo
            if [[ $REPLY =~ ^[Yy]$ ]]; then
                # Remove legacy /docs command if it references the helper script
                if [ -f "$HOME/.claude/commands/docs.md" ]; then
                    if grep -q "claude-docs-helper" "$HOME/.claude/commands/docs.md" 2>/dev/null; then
                        rm -f "$HOME/.claude/commands/docs.md"
                        echo "  Removed legacy /docs command"
                    fi
                fi

                # Remove legacy hooks from settings.json (non-fatal: a malformed
                # entry must not abort the installer under set -e). Fully
                # type-safe: a non-array PreToolUse passes through untouched,
                # malformed entries are kept, every hook command in an entry is
                # checked (not just .[0]), and a non-string .command is tostring-
                # coerced so contains() can never error the whole filter.
                # NOTE: this jq filter is deliberately duplicated in uninstall.sh —
                # both scripts must stay runnable standalone (curl | bash), so
                # there is no shared file to source. Edit both in lockstep.
                if [ -f "$HOME/.claude/settings.json" ] && command -v jq >/dev/null 2>&1; then
                    if jq -e '.hooks.PreToolUse' "$HOME/.claude/settings.json" >/dev/null 2>&1; then
                        if jq '.hooks.PreToolUse = (if (.hooks.PreToolUse | type) == "array" then [.hooks.PreToolUse[] | select(([((.hooks? // null) | if type == "array" then .[] else empty end | (.command? // "" | tostring))] | any(contains("claude-code-docs"))) | not)] else .hooks.PreToolUse end)' \
                            "$HOME/.claude/settings.json" > "$HOME/.claude/settings.json.tmp" && \
                            mv "$HOME/.claude/settings.json.tmp" "$HOME/.claude/settings.json"; then
                            echo "  Cleaned legacy hooks from settings.json"
                        else
                            rm -f "$HOME/.claude/settings.json.tmp"
                            echo "  Warning: could not clean legacy hooks from settings.json"
                        fi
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
        # reset --hard (not pull --ff-only) so a history rewrite is absorbed cleanly.
        cd "$INSTALL_DIR" && fetch_update && git reset --hard origin/main || {
            echo "Update failed. Try: rm -rf $INSTALL_DIR && re-run this script"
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
