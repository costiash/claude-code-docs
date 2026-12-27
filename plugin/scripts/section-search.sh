#!/usr/bin/env bash
# section-search.sh: list every page title and section heading in the docs index
# that contains one of the given phrases.
# Usage: section-search.sh '<phrase>' ['<phrase>' ...]
# Output: filename<TAB>heading, one per line, sorted. Exit 0 when something
# matched, 1 when nothing did, 2 on a usage or index error (as grep does).
#
# Matching ignores case and runs of spaces, and a phrase also matches with or
# without a trailing "s" ("permission prompts" finds "Relay permission prompt").
# A phrase of three or more words also matches by any two neighbouring words
# that are not filler words, since headings are short ("permission prompt
# tool" finds "Relay permission prompts" through "permission prompt").
# It reads search_index.json, not the cache, so it sees every page.

set -uo pipefail
trap '' PIPE

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
CLONE_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
INDEX="${CLAUDE_DOCS_INDEX:-$CLONE_ROOT/search_index.json}"
MAX_LINES=80

if [ $# -eq 0 ]; then
    echo "Usage: section-search.sh '<phrase>' ['<phrase>' ...]" >&2
    exit 2
fi
command -v jq >/dev/null 2>&1 || { echo "jq is required" >&2; exit 2; }
[ -f "$INDEX" ] || { echo "Search index not found: $INDEX" >&2; exit 2; }
[ "$(jq -rs '
    if length == 1 and (.[0] | type) == "object" and (.[0].pages | type) == "array"
       and all(.[0].pages[];
           type == "object"
           and (.filename | type == "string")
           and ((.headings == null) or ((.headings | type) == "array" and all(.headings[]; type == "object"))))
    then "ok" else "bad" end
' "$INDEX" 2>/dev/null)" = "ok" ] \
    || { echo "Search index has no valid .pages array (malformed?): $INDEX" >&2; exit 2; }

# One phrase per line, lowercased, spaces collapsed, a trailing "s" dropped from
# words of four letters or more so singular and plural both match.
phrases=$(for p in "$@"; do printf '%s\n' "$p"; done \
    | LC_ALL=C tr 'A-Z\t\r' 'a-z  ' \
    | LC_ALL=C sed 's/  */ /g; s/^ //; s/ $//' \
    | awk 'BEGIN { split("a an and are as at be by can do does for from how i in into is it of on or the this to use using what when where which with you your", w, " "); for (i in w) stop[w[i]] = 1 }
        NF { print; if (NF >= 3) for (i = 1; i < NF; i++) if (!($i in stop) && !($(i + 1) in stop)) print $i " " $(i + 1) }' \
    | LC_ALL=C sed 's/\([a-z0-9]\{3,\}\)s$/\1/' \
    | grep -v '^$' | LC_ALL=C sort -u)
[ -n "$phrases" ] || { echo "No phrase given" >&2; exit 2; }

# ENVIRON, not awk -v, so a backslash in a phrase stays literal.
entries=$(jq -r '.pages[] | .filename as $f | (.title, (.headings[]?.text)) | select(type == "string") | $f + "\t" + .' "$INDEX" 2>/dev/null) \
    || { echo "Failed to read search index: $INDEX" >&2; exit 2; }
[ -n "$entries" ] || exit 1
matches=$(printf '%s\n' "$entries" \
    | PHRASES="$phrases" LC_ALL=C awk -F '\t' '
        BEGIN { n = split(ENVIRON["PHRASES"], p, "\n") }
        {
            h = tolower($2); gsub(/[ \t]+/, " ", h)
            for (i = 1; i <= n; i++) if (p[i] != "" && index(h, p[i])) { print; next }
        }' \
    | LC_ALL=C sort -u)

[ -n "$matches" ] || exit 1
total=$(printf '%s\n' "$matches" | wc -l | tr -d ' ')
printf '%s\n' "$matches" 2>/dev/null | head -n "$MAX_LINES"
if [ "$total" -gt "$MAX_LINES" ]; then
    printf '(%s more matches not shown: use a longer phrase)\n' "$((total - MAX_LINES))"
fi
exit 0
