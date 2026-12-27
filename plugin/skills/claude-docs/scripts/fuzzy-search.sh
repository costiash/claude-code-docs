#!/usr/bin/env bash
# fuzzy-search.sh — fuzzy filename/title matching over the v2 manifest.
# Usage: fuzzy-search.sh <query>
#
# Reads filenames + titles from paths_manifest.json (not the cache), so it works
# before any page is fetched. Output: ranked filenames (top 10), one per line.

set -uo pipefail
trap '' PIPE

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
CLONE_ROOT="$(cd "$SCRIPT_DIR/../../../.." && pwd)"
MANIFEST="${CLAUDE_DOCS_MANIFEST:-$CLONE_ROOT/paths_manifest.json}"

if [ $# -eq 0 ]; then
    echo "Usage: fuzzy-search.sh <query>" >&2
    exit 1
fi

# Whitespace (newlines included) becomes one space, hyphens at a word's edge go,
# and the query keeps its first 64 words. No xargs: it ran echo, which read a
# lone --help as its own option.
query=$(printf '%s' "$*" | LC_ALL=C tr 'A-Z\t\r\n' 'a-z   ' \
    | LC_ALL=C sed 's/[^a-z0-9 -]//g; s/^/ /; s/$/ /; s/ --*/ /g; s/--* / /g; s/   */ /g; s/^ //; s/ $//' \
    | cut -d' ' -f1-64)
[ -n "$query" ] || { echo "No valid query provided" >&2; exit 1; }
[ -f "$MANIFEST" ] || { echo "Manifest not found: $MANIFEST" >&2; exit 1; }
command -v jq >/dev/null 2>&1 || { echo "jq is required" >&2; exit 1; }
# Validate the manifest BEFORE the pipeline: a malformed/truncated manifest must
# fail loudly here, not surface as "no results, exit 0". (jq -e alone is not
# enough — jq 1.6 exits 0 on empty input; the type test rejects that too.)
[ "$(jq -rs '
    if length == 1 and (.[0] | type) == "object" and (.[0].pages | type) == "array"
       and all(.[0].pages[];
           type == "object"
           and ((.filename == null) or (.filename | type == "string"))
           and ((.title == null) or (.title | type == "string")))
    then "ok" else "bad" end
' "$MANIFEST" 2>/dev/null)" = "ok" ] \
    || { echo "Manifest has no valid .pages array (malformed?): $MANIFEST" >&2; exit 1; }

# Single awk pass over the whole manifest. The old per-page shell loop forked
# grep up to ~10 times per page (~7,000 processes, ~17s per query); awk's
# index() gives the same fixed-substring semantics (the query is sanitized to
# [a-z0-9 -] above, so the old grep patterns had no live regex metacharacters)
# in one process. Scoring is unchanged: query in filename +100, space-normalized
# hyphen variant +90, query in title +80, per-token +15/+10 (>=6 chars scores
# 15), all-tokens bonus +50. (The old loop also scored a hyphenated variant of
# the query against the filename, but the filename haystack has every hyphen
# converted to a space, so that branch could never match — dropped, not ported.)
jq -r '.pages[] | [.filename, (.title // "")] | @tsv' "$MANIFEST" \
| awk -F'\t' -v query="$query" '
    BEGIN {
        ntok = split(query, tok, " ")
        qs = query; gsub(/-/, " ", qs)
    }
    $1 != "" {
        fname = $1
        title = tolower($2)
        base = fname; sub(/\.md$/, "", base)
        fl = tolower(base); gsub(/[_-]/, " ", fl)

        score = 0
        if (index(fl, query)) score += 100
        if (qs != query && index(fl, qs)) score += 90
        if (title != "" && index(title, query)) score += 80

        matched = 0
        for (i = 1; i <= ntok; i++) {
            t = tok[i]
            ts = t; gsub(/-/, " ", ts)
            if (index(fl, t) || index(fl, ts) || (title != "" && index(title, t))) {
                score += (length(t) >= 6 ? 15 : 10)
                matched++
            }
        }
        if (matched == ntok && ntok > 1) score += 50

        if (score > 0) printf "%d\t%s\n", score, fname
    }' \
| sort -t$'\t' -k1,1nr -k2,2 2>/dev/null | head -10 | cut -f2
# exit 0 is deliberate: with pipefail, `head -10` closing the pipe early makes
# sort exit 2 (EPIPE under our `trap '' PIPE`) whenever there are >10 matches —
# a benign race, not a failure. sort inherits the ignored SIGPIPE, so it also
# prints "write failed: Broken pipe" on stderr when the candidate list is
# larger than a pipe buffer; its stderr is dropped for that reason, as in
# content-search.sh. Real input errors fail loudly at the manifest validation
# above, before this pipeline runs.
exit 0
