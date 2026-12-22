#!/usr/bin/env bash
# project-search.sh: search a user's project for fixed strings, the way the
# upgrade check needs it: only files git would show (ignored files left out
# when the project is in a git repository), never symlinks, node_modules or .git.
# Usage: project-search.sh '<project-dir>' '<term>' ['<term>' ...]
#        project-search.sh '<project-dir>' --list
# Output: <file>:<line>:<text> relative to the project directory, text cut to
# 200 characters; with --list, the files it would search. Exit 0 when something
# matched, 1 when nothing did, 2 on a usage error (as grep does).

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
in_git=0
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then in_git=1; fi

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

# The files to search, NUL-separated and sorted, relative to the project directory.
files() {
    if [ $in_git -eq 1 ]; then
        git ls-files -z --cached --others --exclude-standard -- . ':(exclude,glob)**/node_modules/**' \
            | regular_git_files
    else
        find . \( -name .git -o -name node_modules \) -prune -o -type f -print0
    fi | LC_ALL=C sort -z -u
}

if [ "$1" = "--list" ]; then
    files | tr '\0' '\n' | sed 's|^\./||'
    exit 0
fi

args=()
for t in "$@"; do
    [ -n "$t" ] && args+=(-e "$t")
done
[ ${#args[@]} -gt 0 ] || { echo "No search term given" >&2; exit 2; }

# /dev/null keeps grep off stdin on an empty list, without scanning the tree twice.
out=$(files | xargs -0 grep -n -I -F -H "${args[@]}" -- /dev/null 2>/dev/null | sed 's|^\./||' | cut -c1-260)
[ -n "$out" ] || exit 1
printf '%s\n' "$out"
exit 0
