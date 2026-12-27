#!/usr/bin/env bash
# discover-config.sh — list the Claude Code config files present for an audit.
# Usage: discover-config.sh [project-dir [--parents [--status]]]   (default: the current
#        directory; other arguments are ignored)
#
# Existence checks only: never opens, reads, or prints file contents, and runs
# no external command. Prints every candidate that exists, one path per line,
# in a fixed order:
#   1. the configuration directory ($CLAUDE_CONFIG_DIR when set, else
#      ~/.claude): settings.json, then CLAUDE.md, with the home directory's own
#      .claude/settings.local.json between them (local scope for the home
#      directory as a project, not user-wide);
#   2. the project: .claude/settings.json, .claude/settings.local.json,
#      CLAUDE.md, .claude/CLAUDE.md, CLAUDE.local.md, .mcp.json, and the
#      .claude/agents and .claude/skills directories.
# Directories are made absolute when they can be entered, so the list can be
# handed to a reader in another working directory. A file reached a second
# way (the project directory can be $HOME itself, or a symlink to it) is
# printed once, under the spelling seen first.
# With --parents it prints instead the CLAUDE.md, .claude/CLAUDE.md and
# CLAUDE.local.md files in every folder above the project's physical path,
# nearest first: Claude Code loads those too, but the audit does not cover them.
# Append --status to --parents to distinguish an empty list from a failed
# walk. The final status line is separate from the absolute paths.
# Always exits 0. Without --status, a failed walk can yield an empty list.
# Note: one path per line means a path that itself contains a newline is
# split across two lines; such a path is not a supported config location.

set -euo pipefail
set -f         # no globbing: paths are data, and the dedupe loop splits on newlines
trap '' PIPE   # a reader that stops early must not turn into a non-zero exit

# canon <dir>: print <dir> as an absolute logical path (symlinks kept, as
# pwd prints them) without a trailing slash, so "/" prints "".
# A directory that is missing or cannot be entered is printed as given,
# minus a trailing slash.
canon() {
    local d="$1" p t
    # cd treats a bare "-" as $OLDPWD even after "--", so a relative name is
    # entered as "./name". That also keeps CDPATH out of play: cd ignores it
    # for absolute and "./" paths. An empty name stays empty.
    case $d in
        /*|'') t="$d" ;;
        *) t="./$d" ;;
    esac
    if [ -d "$t" ] && p=$(cd -- "$t" 2>/dev/null && pwd); then
        d="$p"
    fi
    # A leading "//" survives cd and pwd; collapse any run of leading slashes
    # to one so "//" behaves like "/".
    while :; do
        case $d in
            //*) d="${d#/}" ;;
            *) break ;;
        esac
    done
    printf '%s' "${d%/}"
}

nl='
'
printed=""

# emit <path>: print <path> unless the same file was printed already. Files
# are compared with -ef (same device and inode), not by spelling, so a path
# reached through a symlinked directory or a trailing slash, or a file that is
# itself a link to one already printed, is listed once. Every path reaching
# emit has passed -f or -d, so both sides of -ef exist.
emit() {
    local prev IFS="$nl"
    for prev in $printed; do
        if [ "$1" -ef "$prev" ]; then return 0; fi
    done
    printed="$printed$1$nl"
    printf '%s\n' "$1" 2>/dev/null || true
}
if_file() { if [ -f "$1" ]; then emit "$1"; fi; }
if_dir() { if [ -d "$1" ]; then emit "$1"; fi; }

# Each prefix ends in "/" so a root directory never yields "//".
home=""
if [ -n "${HOME:-}" ]; then
    home="$(canon "$HOME")/"
fi
cfg=""
if [ -n "${CLAUDE_CONFIG_DIR:-}" ]; then
    cfg="$(canon "$CLAUDE_CONFIG_DIR")/"
elif [ -n "$home" ]; then
    cfg="${home}.claude/"
fi
proj="$(canon "${1:-.}")/"

if [ "${2-}" = --parents ]; then
    parent_status() {
        if [ "$show_status" = --status ]; then
            printf 'parent discovery: %s\n' "$1" 2>/dev/null || true
        fi
    }
    show_status=${3-}
    # Physical path: the working directory as the kernel and git report it.
    case ${1:-.} in
        /*) t="${1:-.}" ;;
        *) t="./${1:-.}" ;;
    esac
    d=$(cd -- "$t" 2>/dev/null && pwd -P) || { parent_status unavailable; exit 0; }
    while :; do
        case $d in
            //*) d="${d#/}" ;;
            *) break ;;
        esac
    done
    d="${d%/}"
    status=complete
    while [ -n "$d" ]; do
        d="${d%/*}"
        # A failed existence test inside an unsearchable directory is inconclusive.
        if [ ! -x "${d:-/}" ] || { [ -d "$d/.claude" ] && [ ! -x "$d/.claude" ]; }; then
            status=incomplete
        fi
        for f in "$d/CLAUDE.md" "$d/.claude/CLAUDE.md" "$d/CLAUDE.local.md"; do
            [ -f "$f" ] || continue
            # The user memory file is listed by the main mode, not as a parent.
            if [ -n "$cfg" ] && [ "$f" -ef "${cfg}CLAUDE.md" ]; then continue; fi
            emit "$f"
        done
    done
    parent_status "$status"
    exit 0
fi

if [ -n "$cfg" ]; then if_file "${cfg}settings.json"; fi
if [ -n "$home" ]; then if_file "${home}.claude/settings.local.json"; fi
if [ -n "$cfg" ]; then if_file "${cfg}CLAUDE.md"; fi
if_file "${proj}.claude/settings.json"
if_file "${proj}.claude/settings.local.json"
if_file "${proj}CLAUDE.md"
if_file "${proj}.claude/CLAUDE.md"
if_file "${proj}CLAUDE.local.md"
if_file "${proj}.mcp.json"
if_dir "${proj}.claude/agents"
if_dir "${proj}.claude/skills"

exit 0
