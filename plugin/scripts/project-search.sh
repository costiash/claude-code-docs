#!/usr/bin/env bash
# project-search.sh: search a user's project for fixed strings, the way the
# upgrade check needs it: only files git would show (ignored files left out
# when the project is in a git repository), never symlinks, node_modules or .git.
# Usage: project-search.sh '<project-dir>' '<term>' ['<term>' ...]
#        project-search.sh '<project-dir>' --list
# Output: <file>:<line>:<text> relative to the project directory, text cut to
# 200 characters; with --list, the files it would search. Exit 0 when something
# matched, 1 when nothing did, 2 on a usage or search error.

set -uo pipefail
trap '' PIPE

[ $# -ge 2 ] || { echo "Usage: project-search.sh '<project-dir>' '<term>'... | --list" >&2; exit 2; }
dir=$1; shift
[ -d "$dir" ] || { echo "Not a directory: $dir" >&2; exit 2; }
unset CDPATH
case "$dir" in -*) dir="./$dir" ;; esac
cd -P -- "$dir" 2>/dev/null || { echo "Cannot enter: $dir" >&2; exit 2; }

# An enclosing Git hook can export another project's repository and index.
for var in $(git rev-parse --local-env-vars 2>/dev/null | grep -v '^GIT_CONFIG'); do
    unset "$var"
done
if probe=$(LC_ALL=C git rev-parse --is-inside-work-tree 2>&1); then
    [ "$probe" = true ] || exit 2
    in_git=1
else
    # A config or ownership error must not silently bypass ignore rules.
    case "$probe" in
        "fatal: not a git repository ("*) ;;
        *) exit 2 ;;
    esac
    # A damaged repository can produce the same diagnostic as a plain folder.
    parent=$PWD
    while :; do
        marker=$parent/.git
        if [[ -L "$marker" || -f "$marker" || -e "$marker/HEAD" ||
              -e "$marker/index" || -e "$marker/refs" || -e "$marker/config" ||
              ( -d "$marker" && ! -x "$marker" ) ]]; then
            exit 2
        fi
        [ "$parent" != / ] || break
        parent=${parent%/*}
        parent=${parent:-/}
    done
    in_git=0
fi

# Unlike find -type f, git lists symlinks and paths from the index even when
# their parent has since become a symlink. Check from the project root down.
regular_git_files() {
    local file prefix rest
    while IFS= read -r -d '' file; do
        prefix=""
        rest=$file
        while [[ $rest == */* ]]; do
            prefix=$prefix${rest%%/*}
            [[ -L $prefix ]] && continue 2
            prefix=$prefix/
            rest=${rest#*/}
        done
        [[ ! -L $file && -f $file ]] || continue
        # The prefix also keeps a file named "-" from meaning stdin to grep.
        printf './%s\0' "$file"
    done
}

# Git can warn about unreadable ignore files and still exit successfully.
# FD 3 carries only NUL-separated names. Capture diagnostics separately.
git_candidates() {
    local warning
    warning=$(git ls-files -z --cached --others --exclude-standard -- . \
        ':(exclude,glob)**/node_modules/**' 2>&1 >&3) || return 2
    [ -z "$warning" ]
}

# The files to search, NUL-separated and sorted, relative to the project directory.
files() {
    if [ $in_git -eq 1 ]; then
        git_candidates 3>&1 | regular_git_files
    else
        find . \( -name .git -o -name node_modules \) -prune -o -type f -print0
    fi | LC_ALL=C sort -z -u
}

if [ "$1" = "--list" ]; then
    out=$(files | tr '\0' '\n' | sed 's|^\./||') || exit 2
    if [ -n "$out" ]; then printf '%s\n' "$out"; fi
    exit 0
fi

args=()
for t in "$@"; do
    [ -n "$t" ] && args+=(-e "$t")
done
[ ${#args[@]} -gt 0 ] || { echo "No search term given" >&2; exit 2; }

# Only release names to grep once enumeration succeeded. The empty
# pathname is an end marker. A failed producer closes the pipe without it.
search_files() {
    local file
    local paths=()
    while IFS= read -r -d '' file; do
        if [ -z "$file" ]; then
            [ ${#paths[@]} -gt 0 ] || return 0
            # xargs collapses grep statuses 1 and 2. Accept a no-match
            # batch in the child. Terms and paths are separate arguments.
            printf '%s\0' "${paths[@]}" | xargs -0 sh -c \
                'grep -n -I -F -H "$@" || [ "$?" -eq 1 ]' grep "${args[@]}" --
            return $?
        fi
        paths+=("$file")
    done < <(files && printf '\0')
    return 2
}

# Discard partial results on any pipeline failure. Preserve full <file>:<line>:
# and truncate only the matched <text> to 200 characters.
out=$(search_files 2>/dev/null | awk '
    {
        sub(/^\.\//, "")
        if (match($0, /:[0-9]+:/)) {
            head = substr($0, 1, RSTART + RLENGTH - 1)
            text = substr($0, RSTART + RLENGTH)
            if (length(text) > 200) text = substr(text, 1, 200)
            print head text
        } else {
            print substr($0, 1, 260)
        }
    }') || exit 2
[ -n "$out" ] || exit 1
printf '%s\n' "$out"
exit 0
