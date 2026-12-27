#!/usr/bin/env bash
# Cache-only shortcut for recurring permission questions. Print complete
# heading blocks and manifest links, or nothing if normal lookup is needed.
set -eu
[ "$#" -eq 0 ] || exit 2
clone=${CLAUDE_DOCS_CLONE:-$HOME/.claude-code-docs}
cache=${CLAUDE_DOCS_CACHE_DIR:-$clone/cache}
manifest=$clone/paths_manifest.json
pages=(claude-code__permissions.md claude-code__settings-reference.md claude-code__memory.md)

fallback() { echo 'Permission evidence incomplete. Use individual docs lookups.' >&2; exit 1; }
unavailable() { echo 'Permission evidence unavailable. Stop and report the gap.' >&2; exit 3; }
for dir in "$clone" "$cache"; do
    [ ! -L "$dir" ] && [ -d "$dir" ] && [ -x "$dir" ] || unavailable
done
missing=0
require_file() {
    [ ! -L "$1" ] || unavailable
    if [ ! -e "$1" ]; then missing=1
    else [ -f "$1" ] && [ -r "$1" ] || unavailable
    fi
}
require_file "$manifest"
for file in "${pages[@]}"; do require_file "$cache/$file"; done
[ "$missing" -eq 0 ] || fallback
links=$(jq -ers '
    if length == 1 and (.[0].pages | type) == "array" then .[0].pages else error("bad manifest") end
    | $ARGS.positional[] as $name
    | map(select(.filename == $name))
    | if length == 1 and (.[0].url | test("^https://code[.]claude[.]com/[^[:space:]]+\\z"))
         and (.[0].title | type == "string" and length > 0)
      then .[0] | [.filename, .title, .url] | @tsv else error($name) end
' --args "${pages[@]}" < "$manifest") || unavailable
[ "${#links}" -le 1500 ] || fallback

# Match by heading rather than line number. Never truncate a qualification
# to fit the output budget or treat a heading inside a sample as a boundary.
# Prefix relative paths with ./ so CLAUDE_DOCS_CACHE_DIR="-" enters ./- instead of $OLDPWD.
case "$cache" in
    /*) cache_cd="$cache" ;;
    *)  cache_cd="./$cache" ;;
esac
CDPATH='' cd -- "$cache_cd" || unavailable
sections=$(LC_ALL=C awk '
    BEGIN {
        want[ARGV[1], "wildcard patterns"] = 1
        want[ARGV[1], "settings precedence"] = 1
        want[ARGV[1], "project allow rules and workspace trust"] = 1
        want[ARGV[2], "`permissions`"] = 1
        want[ARGV[2], "`permissions.allow`"] = 1
        want[ARGV[3], "how claude.md files load"] = 1
    }
    FNR == 1 { if (fence) exit 1; print FILENAME; section = "" }
    /^ ? ? ?(```|~~~)/ {
        line = $0
        sub(/^ +/, "", line)
        match(line, /^`+|^~+/)
        mark = substr(line, 1, RLENGTH)
        suffix = substr(line, RLENGTH + 1)
        if (!fence) {
            if (substr(mark, 1, 1) == "`" && index(suffix, "`")) exit 1
            fence = mark
        } else if (index(mark, fence) == 1 && suffix ~ /^[[:space:]]*$/) fence = ""
    }
    !fence && /^#+[[:space:]]/ {
        title = tolower($0)
        sub(/^#+[[:space:]]+/, "", title)
        sub(/[[:space:]]+$/, "", title)
        key = FILENAME SUBSEP title
        section = key in want ? key : ""
        if (section && ++seen[key] > 1) exit 1
    }
    section && NF {
        if ($0 !~ /^#+[[:space:]]/) body[section] = 1
        row = FNR ":" $0
        bytes += length(row) + 1
        if (bytes > 18000) exit 1
        print row
    }
    END {
        if (fence) exit 1
        for (key in want) if (!body[key]) exit 1
    }
' "${pages[@]}") || { [ "$?" -eq 1 ] && fallback; unavailable; }
printf '%s\n%s\n' "$links" "$sections"
