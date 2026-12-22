# shellcheck shell=bash
# Shared by report-check.sh and answer-check.sh. Source it; it defines functions only.
# Every function reads the text to check on stdin and prints one problem per line.

# Private state for the checks: who was sent back, and which answer is due a check.
live_docs_state_dir() {
    local d="${TMPDIR:-/tmp}"
    d="${d%/}/live-docs-$(id -u)"
    mkdir -p "$d" 2>/dev/null && chmod 700 "$d" 2>/dev/null || return 1
    # Files from sessions that ended long ago.
    find "$d" -type f -mmin +1440 -exec rm -f {} + 2>/dev/null
    printf '%s\n' "$d"
}

# A session or agent id as a safe file-name part.
safe_id() {
    printf '%s' "$1" | LC_ALL=C tr -c 'A-Za-z0-9_-' '_' | cut -c1-80
}

# Text with fenced code blocks removed.
strip_code_blocks() {
    awk '/^[[:space:]]*(```|~~~)/ { inside = !inside; next } !inside'
}

# A grouped audit finding is one top-level bullet. Check only explicit
# numeric category counts, never digits in a rule, diff or project path.
audit_count_problems() {
    strip_code_blocks | awk '
        BEGIN {
            split("Invalid|Deprecated/superseded|Security|Missing recommended|Fine", names, /[|]/)
            for (i in names) headings["### " names[i]] = i
        }
        !summary && NF {
            summary = tolower($0)
            gsub(/`[^`]*`/, "", summary); gsub(/[*]/, "", summary)
        }
        /^## / { findings = ($0 ~ /^## Findings[ \t]*$/); category = ""; next }
        findings && /^### / { sub(/[ \t]+$/, ""); category = headings[$0]; next }
        findings && category && /^- +/ && tolower($0) !~ /^- +none( found)?[.]?[ \t]*$/ { n[category]++ }
        END {
            for (i in names) {
                pattern = "(^|[ ,(])([0-9]+) +" tolower(names[i]) "([^a-z]|$)"
                if (match(summary, pattern)) {
                    field = substr(summary, RSTART, RLENGTH)
                    sub(/^[^0-9]+/, "", field)
                    if (field + 0 != n[i] + 0)
                        print "The " names[i] " total must match its " (n[i]+0) " top-level findings."
                }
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

# Lines of the section under heading $1, up to the next heading of level 2 or a `---` rule.
section_body() {
    awk -v h="$1" '
        { line = $0; sub(/[ \t]+$/, "", line) }
        on && (line ~ /^## / || line ~ /^---+$/) { exit }
        on { print }
        line == h { on = 1 }'
}

# Links to the two docs hosts whose URL (without its #anchor) is not in the manifest.
unknown_doc_links() {
    local manifest="$1" urls known
    [ -f "$manifest" ] || return 0
    urls=$(grep -o -E '\]\(https://(code|platform)\.claude\.com/[^) ]*\)' | sed -E 's/^\]\(//; s/\)$//; s/#.*$//' | LC_ALL=C sort -u)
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
EVIDENCE_ERE='`[A-Za-z0-9_.-]+[.]md:[0-9]+(-[0-9]+)?`[^"`]{0,8}"[^"]+"'

# Evidence whose quoted words are not at the cited lines of the cached page (within
# three lines either side). Case, spacing, markdown emphasis, backticks, brackets
# and link targets are ignored. A page missing from the cache is not judged.
quotes_not_in_pages() {
    local cache="$1" ev file range quote start end lo hi
    grep -o -E "$EVIDENCE_ERE" | while IFS= read -r ev; do
        file=$(printf '%s' "$ev" | sed -E 's/^`([^:`]+):.*/\1/')
        range=$(printf '%s' "$ev" | sed -E 's/^`[^:`]+:([0-9]+(-[0-9]+)?)`.*/\1/')
        quote=$(printf '%s' "$ev" | sed -E 's/^[^"]*"(.*)"$/\1/')
        start=${range%%-*}; end=${range##*-}
        [ -f "$cache/$file" ] || continue
        lo=$((start > 3 ? start - 3 : 1)); hi=$((end + 3))
        sed -n "${lo},${hi}p" "$cache/$file" | QUOTE="$quote" awk '
            function norm(s) {
                s = tolower(s); gsub(/\]\([^)]*\)/, "", s); gsub(/[][*`\\]/, "", s)
                gsub(/[ \t]+/, " ", s); sub(/^ /, "", s); sub(/ $/, "", s); return s
            }
            { buf = buf " " $0 }
            END { exit !(index(norm(buf), norm(ENVIRON["QUOTE"])) > 0) }' || printf '%s\n' "$ev"
    done
}

# The first line of each item under section $1 (a "## " heading) that starts with
# ERE $2 and carries no evidence, in it or its continuation lines.
items_without_evidence() {
    EV="$EVIDENCE_ERE" awk -v h="$1" -v item="$2" '
        function flush() { if (cur != "" && cur !~ ENVIRON["EV"]) print first; cur = ""; first = "" }
        { line = $0; sub(/[ \t]+$/, "", line) }
        /^[[:space:]]*(```|~~~)/ { fence = !fence }
        !fence && line ~ /^## / { if (on) flush(); on = (line == h); next }
        !on { next }
        !fence && line ~ /^### / { flush(); next }
        !fence && $0 ~ item { flush(); cur = $0; first = $0; next }
        cur != "" { cur = cur "\n" $0 }
        END { if (on) flush() }'
}
