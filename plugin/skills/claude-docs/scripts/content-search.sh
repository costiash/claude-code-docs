#!/usr/bin/env bash
# content-search.sh — full-text keyword search over the v2 search index.
# Usage: content-search.sh <keyword> [keyword2 ...]
#
# Scores each page in one jq pass, BM25-style: per keyword, its IDF times
# (title match x4 + filename match x6 + saturated heading hits x2 + saturated,
# length-normalised term frequency x1), then times the share of keywords the
# page matched. Double the filename weight if every word in a multiword
# query matches a whole filename token after stemming and the title matches
# at least one. A single topic matching the entire path after its source
# prefix, or the whole title with a filename hit, gets x18. This keeps
# focused guides visible among many similarly named API entries.
# A keyword the index matches on no page, and an identifier
# typed whole (UPPER_SNAKE, kebab-case, dotted.names, camelCase), is also counted
# in the cached pages and scored like one more term, if every page the index
# ranks is cached. Falls back to grep over the cache when the index or jq is
# unavailable. Uniform output on BOTH paths: filename<TAB>title<TAB>score,
# sorted by score descending (top 20).
#
# STEMMING must match scripts/build_search_index.py exactly (strip first of
# ing/ed/es/s if >=3 chars remain). See tests/unit/test_stem_parity.py.

set -uo pipefail
# Ignoring SIGPIPE keeps this script alive when its reader closes early
# (`| head`). Child processes inherit the ignore, so a sort feeding `head -20`
# gets EPIPE instead of a quiet death and would print "write failed: Broken
# pipe" on a broad query; every such writer below has its stderr silenced.
trap '' PIPE

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
CLONE_ROOT="$(cd "$SCRIPT_DIR/../../../.." && pwd)"
INDEX="${CLAUDE_DOCS_INDEX:-$CLONE_ROOT/search_index.json}"
CACHE_DIR="${CLAUDE_DOCS_CACHE_DIR:-${DOCS_DIR:-$CLONE_ROOT/cache}}"
# Each keyword costs a few ms on the index and one grep on the fallback, so a
# pasted log is cut to its first 64 distinct keywords.
MAX_KEYWORDS=64
# Each word looked up in the cache costs a grep over every cached page.
MAX_CACHE_WORDS=4

if [ $# -eq 0 ]; then
    echo "Usage: content-search.sh <keyword> [keyword2 ...]" >&2
    exit 1
fi

# Tokenize like the Python indexer: split every argument, newlines included, on
# each non-alphanumeric char ("agent-sdk" -> "agent" "sdk"). Repeats are dropped;
# so are the indexer's STOP_WORDS and 1-char tokens, unless nothing else is left.
# "use" stays: here it names features ("tool use", "computer use").
keywords=()
while IFS= read -r w; do
    keywords+=("$w")
done < <(printf '%s\n' "$@" | LC_ALL=C tr 'A-Z' 'a-z' | LC_ALL=C tr -cs 'a-z0-9' '\n' \
    | awk -v max="$MAX_KEYWORDS" '
        BEGIN {
            n = split("a an and are as at be by for from has he in is it its of on that the " \
                      "to was will with or but not can this we you all if have do your how " \
                      "when which what they their them these those there then than into out " \
                      "over more may", s, " ")
            for (i = 1; i <= n; i++) stop[s[i]] = 1
        }
        $0 == "" || seen[$0]++ { next }
        { all[++na] = $0; if (!($0 in stop) && length($0) > 1) keep[++nk] = $0 }
        END {
            if (nk) { for (i = 1; i <= nk && i <= max; i++) print keep[i] }
            else    { for (i = 1; i <= na && i <= max; i++) print all[i] }
        }')
if [ ${#keywords[@]} -eq 0 ]; then
    echo "No valid keywords provided" >&2
    exit 1
fi

# Identifiers are also kept whole, lowercased, for the cache search below:
# UPPER_SNAKE, kebab-case, dotted.names and camelCase, without edge punctuation.
wholes=()
while IFS= read -r w; do
    wholes+=("$w")
done < <(printf '%s\n' "$@" | LC_ALL=C tr -cs 'A-Za-z0-9._-' '\n' | LC_ALL=C awk '
        { sub(/^[._-]+/, ""); sub(/[._-]+$/, "") }
        /[a-z][A-Z]/ || /[A-Za-z0-9][._-][A-Za-z0-9]/ {
            w = tolower($0); if (length(w) >= 4 && !seen[w]++) print w
        }')

# Prints [word, file, lines, kind] for each cached page that holds word $1:
# kind 0 for a word the index missed, 1 for an identifier ($2 = 1), and 2 for
# its defining lines: a table row whose first cell holds just the identifier
# in code, perhaps with an argument (| `SOME_VAR` |, | `--some-flag <n>` |), or
# a heading naming it in code (### `someKey`). A word under 4 characters or all
# digits matches whole words only, so "429" skips "14290".
cache_hits() {
    local w=$1 flag=-F hits re f
    local files=()
    case $w in *[!0-9]*) [ ${#w} -ge 4 ] || flag=-Fw ;; *) flag=-Fw ;; esac
    hits=$(cd "$CACHE_DIR" 2>/dev/null && LC_ALL=C grep -c -H -i "$flag" -e "$w" -- *.md 2>/dev/null \
        | grep -v ':0$')
    [ -n "$hits" ] || return 0
    printf '%s\n' "$hits" | json_rows "$w" "$2"
    [ "$2" = 1 ] || return 0
    while IFS= read -r f; do
        [ -n "$f" ] && files+=("$f")
    done < <(printf '%s\n' "$hits" | sed 's/:[0-9]*$//')
    [ "${#files[@]}" -gt 0 ] || return 0
    re=${w//./\\.}
    (cd "$CACHE_DIR" 2>/dev/null && LC_ALL=C grep -c -H -i -E \
        -e "^ {0,3}([|] *\`(--)?$re( [<[][^\`]*)?\` *[|]|#+ .*\`(--)?$re\`)" -- "${files[@]}" 2>/dev/null) \
        | grep -v ':0$' | json_rows "$w" 2
}
json_rows() {
    awk -F: -v w="$1" -v kind="$2" '{
        f = substr($0, 1, length($0) - length($NF) - 1); gsub(/[\\"]/, "", f)
        printf "[\"%s\",\"%s\",%d,%d]\n", w, f, $NF, kind }'
}

# Strategy 1: v2 index + jq (BM25-style scoring, stemming mirrored from Python).
# Each page's headings are joined and lowercased once, so a keyword costs a few
# substring tests per page; sorting and the top 20 happen inside jq.
#
# rank: input [{f, t, c}], where c holds a page's weight per keyword before IDF.
# The score is the IDF-weighted sum times the share of the $k keywords matched.
# shellcheck disable=SC2016 # a jq program, expanded by jq
JQ_DEFS='
    def stem:
      ascii_downcase as $w
      | if   ($w|endswith("ing")) and (($w|length) >= 6) then $w[0:-3]
        elif ($w|endswith("ed"))  and (($w|length) >= 5) then $w[0:-2]
        elif ($w|endswith("es"))  and (($w|length) >= 5) then $w[0:-2]
        elif ($w|endswith("s"))   and (($w|length) >= 4) then $w[0:-1]
        else $w end;
    def sat: . * 2.2 / (. + 1.2);
    def rank($n; $k):
      . as $p
      | [ range(0; $p[0].c | length) as $j | [ $p[] | select(.c[$j] > 0) ] | length
          | ($n - . + 0.5) / (. + 0.5) + 1 | log ] as $idf
      | [ $p[]
          | [ range(0; $idf | length) as $j | [.c[$j], $idf[$j]] ] as $f
          | (([ $f[] | .[0] * .[1] ] | add) * ([ $f[] | select(.[0] > 0) ] | length) / $k) as $s
          | {f, t, s: ((($s * 100 + 0.5) | floor) / 100)} ]
      | sort_by(-.s, .f) | .[0:20][] | [.f, .t, .s] | @tsv;'
if [ -f "$INDEX" ] && command -v jq >/dev/null 2>&1; then
    has_cache=""
    [ -d "$CACHE_DIR" ] && has_cache=1
    jq_rc=0
    results=$(jq -rs --arg cache "$has_cache" --arg wholes "${wholes[*]-}" --args "$JQ_DEFS"'
        if length != 1 or (.[0] | type) != "object" or (.[0].pages | type) != "array"
           or (all(.[0].pages[]; type == "object") | not)
        then error("invalid index") else .[0] end
        | def hit: .[0] or .[1] or .[2] > 0 or .[3] > 0;
        ($ARGS.positional | map(stem) | unique) as $q
        | ($q | length) as $k
        | (.pages | length) as $n
        | ([.pages[] | .word_count // 0] | sort | .[length / 2 | floor] // 1
           | if . > 0 then . else 1 end) as $mid
        | [ .pages[]
            | (.title // "") as $title
            | ($title | ascii_downcase) as $ti
            | (.filename | ascii_downcase | rtrimstr(".md")) as $fn
            | ([.headings[]?.text] | join("\n") | ascii_downcase) as $hb
            | (.terms // {}) as $tm
            | [ $q[] as $t
                | [ ($ti | contains($t)), ($fn | contains($t)),
                    ($hb | indices($t) | length), ($tm[$t] // 0) ] ] as $x
            | select(any($x[]; hit))
            | (if $k == 1 and $x[0][1] and
                  (($fn | ltrimstr("claude-code__") | ltrimstr("docs__en__") | stem) == $q[0]
                   or ($ti | stem) == $q[0])
               then 18
               elif $k > 1 and all($x[]; .[1]) and any($x[]; .[0])
                  and (($q - [$fn | scan("[a-z0-9]+") | stem]) == [])
               then 12 else 6 end) as $name_weight
            | (0.25 + 0.75 * (.word_count // 0) / $mid) as $norm
            | {f: .filename, t: $title,
               c: [ $x[] as [$in_title, $in_name, $hd, $tf]
                    | (if $in_title then 4 else 0 end) + (if $in_name then $name_weight else 0 end)
                      + ($hd | sat) * 2 + $tf * 2.2 / ($tf + 1.2 * $norm) ]} ] as $hits
        | [ range(0; $k) as $j | select(all($hits[]; .c[$j] == 0)) | $q[$j] ] as $missing
        | if $cache == "" or ($wholes == "" and ($missing | length) == 0) then
            $hits | rank($n; $k)
          else
            "#cache\t" + ($missing - ($wholes | split(" ")
                | map(., (split("_")[] | split("-")[] | split(".")[]) | stem)) | join(" ")),
            ({n: $n, q: $q, hits: $hits, pages: [.pages[] | [.filename, (.title // "")]]} | tojson),
            ($hits | rank($n; $k))
          end
    ' "${keywords[@]}" < "$INDEX" 2>/dev/null) || jq_rc=$?

    if [ "$jq_rc" -eq 0 ]; then
        # The index keeps each page's top 50 terms and no code, so keywords it
        # matches on no page, and identifiers kept whole, are counted in the cache.
        # A line scores like a saturated term hit, unnormalised: a missed word's x3,
        # an identifier's x1 and a defining line's x3. An identifier's column stands
        # in for the words it splits into (times their number, under its own IDF),
        # so those words are not looked up on their own.
        case $results in
        '#cache'*)
            missing=$(printf '%s\n' "$results" | awk -F '\t' 'NR == 1 { print $2 }')
            plain=$(printf '%s\n' "$results" | awk 'NR > 2')
            # A page the index ranks with no cache file yet (a sync still running, a
            # failed download) would lose to cached pages, so the index ranking is printed.
            uncached=$(printf '%s\n' "$plain" | cut -f1 | while IFS= read -r f; do
                [ -z "$f" ] || [ -f "$CACHE_DIR/$f" ] || echo "$f"; done)
            if [ -n "$uncached" ]; then
                results=$plain
            else
                # shellcheck disable=SC2086 # $missing is a space-separated word list
                results=$({ printf '%s\n' "$results" | awk 'NR == 2'
                    { printf '%s 1\n' ${wholes[@]+"${wholes[@]}"}; printf '%s 0\n' $missing; } \
                        | awk -v max="$MAX_CACHE_WORDS" 'NF == 2 && ++n <= max' \
                        | while read -r w whole; do cache_hits "$w" "$whole"; done
                    } | jq -n -r "$JQ_DEFS"'
                        input as $d
                        | [inputs] as $g
                        | ($d.q | length) as $k
                        | ($d.q + ([$g[] | select(.[3] > 0) | .[0]] | unique - $d.q)) as $words
                        | (reduce range(0; $words | length) as $j ({}; .[$words[$j]] = $j)) as $slot
                        | (reduce $d.hits[] as $h ({}; .[$h.f] = $h.c)) as $ci
                        | (reduce $g[] as [$w, $f, $lines, $kind] ({};
                             (if $kind == 0 then 3
                              else ([$w | split("_")[] | split("-")[] | split(".")[] | select(length > 0)]
                                    | length) * (if $kind == 2 then 3 else 1 end) end) as $weight
                             | .[$f][$slot[$w] | tostring] += $weight * ($lines | sat))) as $cc
                        | [ $d.pages[] as [$f, $t]
                            | select($ci[$f] or $cc[$f])
                            | ($ci[$f] // []) as $base
                            | {f: $f, t: $t,
                               c: [ range(0; $words | length) as $j
                                    | ($base[$j] // 0) + ($cc[$f][$j | tostring] // 0) ]} ] as $p
                        | ($k + ([ range($k; $words | length) as $j
                                   | select(any($p[]; .c[$j] > 0)) ] | length)) as $kk
                        | $p | rank($d.n; $kk)
                    ' 2>/dev/null)
            fi
            ;;
        esac

        if [ -n "$results" ]; then
            printf '%s\n' "$results" 2>/dev/null || true
        fi
        exit 0
    fi
fi

# Strategy 2: grep fallback over the cache (uniform 3-column output, empty title).
if [ -d "$CACHE_DIR" ]; then
    tmp=$(mktemp); trap 'rm -f "$tmp"' EXIT
    for kw in "${keywords[@]}"; do
        grep -rli -- "$kw" "$CACHE_DIR"/*.md 2>/dev/null || true
    done | sort | uniq -c | sort -rn 2>/dev/null | head -20 \
        | while read -r count filepath; do
            printf '%s\t\t%s\n' "$(basename "$filepath")" "$count"
        done > "$tmp"
    cat "$tmp" 2>/dev/null || true
    exit 0
fi

echo "No search index or cache found (expected $INDEX or $CACHE_DIR)" >&2
echo "Run: fetch-docs.sh sync" >&2
exit 1
