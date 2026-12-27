# shellcheck shell=bash
# Shared by report-check.sh and answer-check.sh. Source it; it defines functions only.
# Every function reads the text to check on stdin and prints one problem per line.

# Private state for the checks: who was sent back, and which answer is due a check.
# Never follows a pre-existing symlink at $d.
live_docs_state_dir() {
    local d="${TMPDIR:-/tmp}"
    d="${d%/}/live-docs-$(id -u)"
    [ ! -L "$d" ] || return 1
    if [ ! -e "$d" ]; then
        mkdir -p "${d%/*}" 2>/dev/null || return 1
        mkdir -m 700 "$d" 2>/dev/null || [ -d "$d" ] || return 1
    fi
    [ ! -L "$d" ] && [ -d "$d" ] && chmod 700 "$d" 2>/dev/null || return 1
    # Files from sessions that ended long ago.
    find "$d" -type f -mmin +1440 -exec rm -f {} + 2>/dev/null
    printf '%s\n' "$d"
}

# Portable 16-hex short hash (Linux sha256sum, macOS shasum, POSIX cksum fallback).
_short_hash() {
    if command -v sha256sum >/dev/null 2>&1; then
        printf '%s' "$1" | sha256sum | cut -c1-16
    elif command -v shasum >/dev/null 2>&1; then
        printf '%s' "$1" | shasum -a 256 | cut -c1-16
    else
        printf '%s' "$1" | cksum | awk '{printf "%08x%08x", $1, $2}'
    fi
}

# A session or agent id as a safe, collision-resistant file-name part (<=80 chars).
# Clean short IDs (1..64 chars of [A-Za-z0-9_-] without "__") stay verbatim; all
# other IDs (punctuation, >64 chars, "__", or empty) include a deterministic hash
# separated by "__" so clean and hashed spaces are disjoint.
safe_id() {
    local LC_ALL=C raw="$1" clean h
    if [ -n "$raw" ] && [ "${#raw}" -le 64 ]; then
        case "$raw" in
            *__*|*[!A-Za-z0-9_-]*) ;;
            *) printf '%s\n' "$raw"; return 0 ;;
        esac
    fi
    clean=$(printf '%s' "$raw" | LC_ALL=C tr -c 'A-Za-z0-9_-' '_' | sed 's/__*/_/g' | cut -c1-56)
    h=$(_short_hash "$raw")
    printf '%s__%s\n' "${clean:-empty}" "$h"
}

# Text with CommonMark fenced code blocks (3+ backticks or tildes) removed.
# Matches fence character and minimum closing length; ignores inline ```code``` spans.
strip_code_blocks() {
    awk '
        {
            line = $0
            sub(/^[[:space:]]*/, "", line)
            if (!fence) {
                if (line ~ /^```+/ || line ~ /^~~~+/) {
                    match(line, /^(`+|~+)/)
                    mark = substr(line, 1, RLENGTH)
                    rest = substr(line, RLENGTH + 1)
                    if (substr(mark, 1, 1) == "`" && index(rest, "`") > 0) {
                        print
                        next
                    }
                    fence = mark
                    fchar = substr(mark, 1, 1)
                    flen = length(mark)
                    next
                }
                print
                next
            }
            if (substr(line, 1, 1) == fchar) {
                match(line, /^(`+|~+)/)
                mark = substr(line, 1, RLENGTH)
                rest = substr(line, RLENGTH + 1)
                if (length(mark) >= flen && rest ~ /^[[:space:]]*$/) {
                    fence = ""
                }
            }
        }'
}

# The caller supplies fixed layout phrases. Parent discovery alone does
# not identify the project being audited. Count each top-level finding
# once and compare only explicit numeric category totals.
audit_summary_problems() {
    awk '
        function clear_hunk() { delete kept; delete added_vals }
        BEGIN {
            split("Invalid|Deprecated/superseded|Security|Missing recommended|Fine", names, /[|]/)
            for (i in names) headings["### " names[i]] = i
            alias[1] = "invalid"
            alias[2] = "deprecated(/superseded)?"
            alias[3] = "security"
            alias[4] = "missing recommended"
            alias[5] = "fine"
        }
        {
            trimmed = $0
            sub(/^[[:space:]]*/, "", trimmed)
        }
        !fence && (trimmed ~ /^```+/ || trimmed ~ /^~~~+/) {
            match(trimmed, /^(`+|~+)/)
            mark = substr(trimmed, 1, RLENGTH)
            rest = substr(trimmed, RLENGTH + 1)
            if (!(substr(mark, 1, 1) == "`" && index(rest, "`") > 0)) {
                fence = mark
                fchar = substr(mark, 1, 1)
                flen = length(mark)
                sub(/^[[:space:]]*/, "", rest)
                diff = (tolower(rest) ~ /^diff([[:space:]]|$)/)
                clear_hunk()
                next
            }
        }
        fence {
            if (substr(trimmed, 1, 1) == fchar) {
                match(trimmed, /^(`+|~+)/)
                mark = substr(trimmed, 1, RLENGTH)
                rest = substr(trimmed, RLENGTH + 1)
                if (length(mark) >= flen && rest ~ /^[[:space:]]*$/) {
                    fence = ""
                    diff = 0
                    clear_hunk()
                    next
                }
            }
            # A context line survives deletion of another array entry.
            # Adding it back (with or without comma) would duplicate the rule.
            if (diff) {
                line = trimmed
                if (line ~ /^@@/) { clear_hunk(); next }
                if (line ~ /^-/) next
                added = sub(/^[+][[:space:]]*/, "", line)
                cand = line
                sub(/,?[[:space:]]*$/, "", cand)
                if (cand ~ /^"([^"\\]|\\.)+"$/) {
                    if (added) {
                        added_vals[cand] = 1
                        if (cand in kept) duplicate = 1
                    } else {
                        kept[cand] = 1
                        if (cand in added_vals) duplicate = 1
                    }
                } else if (line ~ /[][]/) {
                    # Structural array/object boundaries separate distinct JSON arrays.
                    clear_hunk()
                }
            }
            next
        }
        !summary && NF {
            summary = tolower($0)
            gsub(/`[^`]*`/, "", summary); gsub(/[*]/, "", summary)
        }
        /^Scope: / && !findings && !scope {
            scope = tolower($0)
            if (scope !~ /(root of its git repository|subdirectory of the git repository|linked worktree|not in a git repository|git layout was not checked)/)
                print "Restore the supplied git layout on the Scope: line alongside parent discovery."
        }
        /^## / { findings = ($0 ~ /^## Findings[ \t]*$/); category = ""; next }
        findings && /^### / { sub(/[ \t]+$/, ""); category = headings[$0]; next }
        findings && category && /^[-*] +/ && tolower($0) !~ /^[-*] +none( found)?[.]?[ \t]*$/ { n[category]++ }
        END {
            if (duplicate)
                print "The diff would duplicate a retained value. To remove a trailing comma, mark the original comma-bearing line with - before adding its replacement."
            for (i in names) {
                # Check all matches in summary; reject hyphenated compounds like "2 fine-grained".
                rem = summary
                pattern = "(^|[ ,(])([0-9]+) +" alias[i] "([^a-z-]|$)"
                matched_any = 0
                mismatch = 0
                while (match(rem, pattern)) {
                    matched_any = 1
                    field = substr(rem, RSTART, RLENGTH)
                    sub(/^[^0-9]+/, "", field)
                    if (field + 0 != n[i] + 0) mismatch = 1
                    rem = substr(rem, RSTART + RLENGTH)
                }
                # Also accept abbreviated "N missing" when followed by punctuation, end, or conjunction.
                if (i == 4 && !matched_any) {
                    rem = summary
                    short_pat = "(^|[ ,(])([0-9]+) +missing([] ,.;:)]|$| +(and|or|findings?)([^a-z-]|$))"
                    while (match(rem, short_pat)) {
                        field = substr(rem, RSTART, RLENGTH)
                        sub(/^[^0-9]+/, "", field)
                        if (field + 0 != n[i] + 0) mismatch = 1
                        rem = substr(rem, RSTART + RLENGTH)
                    }
                }
                if (mismatch)
                    print "The " names[i] " total must match its " (n[i]+0) " top-level findings."
            }
        }'
}

# Each heading in $@ that is missing as a line of its own.
missing_headings() {
    local text h
    text=$(cat)
    for h in "$@"; do
        printf '%s\n' "$text" | strip_code_blocks | awk -v h="$h" '{ sub(/[ \t]+$/, "") } $0 == h { f = 1 } END { exit !f }' \
            || printf 'The heading `%s` is missing.\n' "$h"
    done
}

# Lines of the section under heading $1, up to the next top-level heading of level 2
# (or a top-level `---` rule when $1 is "## Sources"), ignoring fenced code blocks.
section_body() {
    awk -v h="$1" '
        {
            raw = $0
            line = $0; sub(/[ \t]+$/, "", line)
            trimmed = $0; sub(/^[[:space:]]*/, "", trimmed)
            if (!fence) {
                if (trimmed ~ /^```+/ || trimmed ~ /^~~~+/) {
                    match(trimmed, /^(`+|~+)/)
                    mark = substr(trimmed, 1, RLENGTH)
                    rest = substr(trimmed, RLENGTH + 1)
                    if (!(substr(mark, 1, 1) == "`" && index(rest, "`") > 0)) {
                        fence = mark; fchar = substr(mark, 1, 1); flen = length(mark)
                        if (on) print raw
                        next
                    }
                }
            } else {
                if (on) print raw
                if (substr(trimmed, 1, 1) == fchar) {
                    match(trimmed, /^(`+|~+)/)
                    mark = substr(trimmed, 1, RLENGTH)
                    rest = substr(trimmed, RLENGTH + 1)
                    if (length(mark) >= flen && rest ~ /^[[:space:]]*$/) fence = ""
                }
                next
            }
            if (on && (line ~ /^## / || (h == "## Sources" && line ~ /^---+$/))) exit
            if (on) print raw
            if (line == h) on = 1
        }'
}

# Base URLs (anchors stripped) of Claude docs links outside fenced code blocks.
# Handles CommonMark link titles, <angle-bracket> destinations, and http:// links.
extract_doc_links() {
    strip_code_blocks \
        | grep -o -E '(\]\(<?|<)https?://(code|platform)\.claude\.com/[^)>"[:space:]]*' \
        | sed -E 's/^\]\(<?//; s/^<//; s/#.*$//' \
        | LC_ALL=C sort -u
}

# Links to the two docs hosts whose URL (without its #anchor) is not in the manifest.
unknown_doc_links() {
    local manifest="$1" urls known
    [ -f "$manifest" ] || return 0
    urls=$(extract_doc_links)
    [ -n "$urls" ] || return 0
    known=$(mktemp) || return 0
    jq -r '.pages[].url' "$manifest" 2>/dev/null | LC_ALL=C sort -u > "$known"
    # An unreadable manifest lists nothing; flag no link then.
    [ -s "$known" ] && printf '%s\n' "$urls" | LC_ALL=C comm -23 - "$known"
    rm -f "$known"
}

# Prose words in the text: code blocks, inline code and link targets left out.
count_words() {
    strip_code_blocks | sed -E 's/`[^`]*`/x/g; s/\]\([^)]*\)/]/g' | wc -w | tr -d ' '
}

# Evidence a report gives for a claim: `file.md:line` (or `file.md:start-end`) then
# 3 to 25 of the line's words in double quotes. Shared by the two checks below.
# No {0,8} quantifier: mawk 1.3.4 (default /usr/bin/awk on Debian/Ubuntu) matches {m,n} literally.
EVIDENCE_ERE='`[A-Za-z0-9_.-]+[.]md:[0-9]+(-[0-9]+)?`[^"`]?[^"`]?[^"`]?[^"`]?[^"`]?[^"`]?[^"`]?[^"`]?"[^"]+"'

# Evidence whose quoted words are not at the cited lines of the cached page (within
# three lines either side). Case, spacing, markdown emphasis, backticks, brackets
# and link targets (including parenthesized URLs) are ignored. Empty/trivial quotes,
# line 0, and reversed ranges are rejected; fenced code blocks are skipped.
# A page missing from the cache is not judged for line content.
quotes_not_in_pages() {
    local cache="$1" ev file range quote start end start_n end_n lo hi
    strip_code_blocks | grep -o -E "$EVIDENCE_ERE" | while IFS= read -r ev; do
        file=$(printf '%s' "$ev" | sed -E 's/^`([^:`]+):.*/\1/')
        range=$(printf '%s' "$ev" | sed -E 's/^`[^:`]+:([0-9]+(-[0-9]+)?)`.*/\1/')
        quote=$(printf '%s' "$ev" | sed -E 's/^[^"]*"(.*)"$/\1/')
        start=${range%%-*}; end=${range##*-}
        # Parse strictly in base 10; reject overflow (>9 digits), line 0, or reversed ranges.
        if [ "${#start}" -gt 9 ] || [ "${#end}" -gt 9 ]; then
            printf '%s\n' "$ev"
            continue
        fi
        start_n=$((10#$start))
        end_n=$((10#$end))
        if [ "$start_n" -lt 1 ] || [ "$end_n" -lt "$start_n" ]; then
            printf '%s\n' "$ev"
            continue
        fi
        # Reject empty or 1-char normalized quotes (" ", "***", "[](x)", "\\", "a", "_a_") even before cache lookup.
        if ! QUOTE="$quote" awk '
            function strip_links(s, pre, post, depth, k, ch) {
                while (match(s, /\]\(/)) {
                    pre = substr(s, 1, RSTART - 1)
                    post = substr(s, RSTART + 2)
                    depth = 1; k = 1
                    while (k <= length(post) && depth > 0) {
                        ch = substr(post, k, 1)
                        if (ch == "(") depth++
                        else if (ch == ")") depth--
                        k++
                    }
                    if (depth == 0) s = pre substr(post, k)
                    else break
                }
                return s
            }
            function strip_under_emph(s, pre, inner, post, k) {
                while (match(s, /(^|[^a-z0-9_])__[^_]([^_]|_[^_])*__([^a-z0-9_]|$)/)) {
                    pre = substr(s, 1, RSTART - 1)
                    inner = substr(s, RSTART, RLENGTH)
                    post = substr(s, RSTART + RLENGTH)
                    sub(/__/, "", inner)
                    k = length(inner) - 1
                    while (k >= 1 && substr(inner, k, 2) != "__") k--
                    if (k >= 1) inner = substr(inner, 1, k - 1) substr(inner, k + 2)
                    s = pre inner post
                }
                while (match(s, /(^|[^a-z0-9_])_[^_ ]([^_]*[^_ ])?_([^a-z0-9_]|$)/)) {
                    pre = substr(s, 1, RSTART - 1)
                    inner = substr(s, RSTART, RLENGTH)
                    post = substr(s, RSTART + RLENGTH)
                    sub(/_/, "", inner)
                    k = length(inner)
                    while (k >= 1 && substr(inner, k, 1) != "_") k--
                    if (k >= 1) inner = substr(inner, 1, k - 1) substr(inner, k + 1)
                    s = pre inner post
                }
                return s
            }
            function norm(s) {
                s = tolower(s); s = strip_links(s); gsub(/[][*`\\]/, "", s)
                s = strip_under_emph(s)
                gsub(/[ \t]+/, " ", s); sub(/^ /, "", s); sub(/ $/, "", s); return s
            }
            BEGIN { nq = norm(ENVIRON["QUOTE"]); exit !(length(nq) >= 2) }'; then
            printf '%s\n' "$ev"
            continue
        fi
        [ -f "$cache/$file" ] || continue
        lo=$((start_n > 3 ? start_n - 3 : 1)); hi=$((end_n + 3))
        sed -n "${lo},${hi}p" "$cache/$file" | QUOTE="$quote" awk '
            function strip_links(s, pre, post, depth, k, ch) {
                while (match(s, /\]\(/)) {
                    pre = substr(s, 1, RSTART - 1)
                    post = substr(s, RSTART + 2)
                    depth = 1; k = 1
                    while (k <= length(post) && depth > 0) {
                        ch = substr(post, k, 1)
                        if (ch == "(") depth++
                        else if (ch == ")") depth--
                        k++
                    }
                    if (depth == 0) s = pre substr(post, k)
                    else break
                }
                return s
            }
            function strip_under_emph(s, pre, inner, post, k) {
                while (match(s, /(^|[^a-z0-9_])__[^_]([^_]|_[^_])*__([^a-z0-9_]|$)/)) {
                    pre = substr(s, 1, RSTART - 1)
                    inner = substr(s, RSTART, RLENGTH)
                    post = substr(s, RSTART + RLENGTH)
                    sub(/__/, "", inner)
                    k = length(inner) - 1
                    while (k >= 1 && substr(inner, k, 2) != "__") k--
                    if (k >= 1) inner = substr(inner, 1, k - 1) substr(inner, k + 2)
                    s = pre inner post
                }
                while (match(s, /(^|[^a-z0-9_])_[^_ ]([^_]*[^_ ])?_([^a-z0-9_]|$)/)) {
                    pre = substr(s, 1, RSTART - 1)
                    inner = substr(s, RSTART, RLENGTH)
                    post = substr(s, RSTART + RLENGTH)
                    sub(/_/, "", inner)
                    k = length(inner)
                    while (k >= 1 && substr(inner, k, 1) != "_") k--
                    if (k >= 1) inner = substr(inner, 1, k - 1) substr(inner, k + 1)
                    s = pre inner post
                }
                return s
            }
            function norm(s) {
                s = tolower(s); s = strip_links(s); gsub(/[][*`\\]/, "", s)
                s = strip_under_emph(s)
                gsub(/[ \t]+/, " ", s); sub(/^ /, "", s); sub(/ $/, "", s); return s
            }
            { buf = buf " " $0 }
            END { nq = norm(ENVIRON["QUOTE"]); exit !(length(nq) >= 2 && index(norm(buf), nq) > 0) }' || printf '%s\n' "$ev"
    done
}

# The first line of each item under section $1 (a "## " heading) that starts with
# ERE $2 and carries no evidence, in it or its continuation lines.
items_without_evidence() {
    EV="$EVIDENCE_ERE" awk -v h="$1" -v item="$2" '
        function flush() { if (cur != "" && cur !~ ENVIRON["EV"]) print first; cur = ""; first = "" }
        {
            line = $0; sub(/[ \t]+$/, "", line)
            trimmed = $0; sub(/^[[:space:]]*/, "", trimmed)
        }
        !fence && (trimmed ~ /^```+/ || trimmed ~ /^~~~+/) {
            match(trimmed, /^(`+|~+)/)
            mark = substr(trimmed, 1, RLENGTH)
            rest = substr(trimmed, RLENGTH + 1)
            if (!(substr(mark, 1, 1) == "`" && index(rest, "`") > 0)) {
                fence = mark; fchar = substr(mark, 1, 1); flen = length(mark)
                next
            }
        }
        fence {
            if (substr(trimmed, 1, 1) == fchar) {
                match(trimmed, /^(`+|~+)/)
                mark = substr(trimmed, 1, RLENGTH)
                rest = substr(trimmed, RLENGTH + 1)
                if (length(mark) >= flen && rest ~ /^[[:space:]]*$/) fence = ""
            }
            next
        }
        line ~ /^## / { if (on) flush(); on = (line == h); next }
        !on { next }
        line ~ /^### / { flush(); next }
        $0 ~ item { flush(); cur = $0; first = line; next }
        cur != "" { cur = cur "\n" $0 }
        END { if (on) flush() }'
}
