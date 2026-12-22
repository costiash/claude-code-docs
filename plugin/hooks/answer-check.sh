#!/usr/bin/env bash
# Stop hook in the frontmatter of the live-docs skills that invoke an agent.
# When report-check.sh marked this session (a bound agent's report came back
# this turn), it checks the answer the skill wrote for the user and sends it
# back once. The skill declares it with `once: true`, so it runs once per use.
# It lets the answer through on any error of its own.

set -uo pipefail
command -v jq >/dev/null 2>&1 || exit 0
# shellcheck source=plugin/hooks/lib-check.sh
. "$(dirname "${BASH_SOURCE[0]:-$0}")/lib-check.sh" || exit 0

input=$(cat)
field() { printf '%s' "$input" | jq -r --arg k "$1" '.[$k] // empty' 2>/dev/null; }

state=$(live_docs_state_dir) || exit 0
due="$state/answer-due-$(safe_id "$(field session_id)")"
[ -f "$due" ] || exit 0
kind=$(head -n 1 "$due" 2>/dev/null)
report_links=$(tail -n +2 "$due" 2>/dev/null)
# The fact check runs between the report and the answer; an older mark is from
# an agent run whose answer this hook never saw.
stale=$(find "$due" -mmin +20 2>/dev/null)
rm -f "$due"
factcheck="${due%/*}/factcheck-${due##*/answer-due-}"
checked=""
if [ -f "$factcheck" ] && [ -z "$(find "$factcheck" -mmin +20 2>/dev/null)" ]; then
    checked=yes
    flagged=$(cat "$factcheck")
fi
rm -f "$factcheck"
[ -z "$stale" ] || exit 0
[ "$(field stop_hook_active)" != "true" ] || exit 0

answer=$(field last_assistant_message)
manifest="${CLAUDE_DOCS_CLONE:-$HOME/.claude-code-docs}/paths_manifest.json"
WORD_LIMIT=1000

problems=$(
    first=$(printf '%s\n' "$answer" | awk 'NF { print; exit }')
    case "$first" in
        '#'*) echo "The answer starts with a heading. Start with one sentence that answers the question." ;;
        *)
            # A full stop, ? or ! followed by more text is a second sentence.
            # Inline code, link targets and common abbreviations are left out first.
            if printf '%s\n' "$first" \
                | sed -E 's/`[^`]*`/x/g; s/\]\([^)]*\)/]/g; s/(e\.g|i\.e|vs|etc|approx)\./\1/g' \
                | grep -q -E '[.!?]["'"'"')*_]*[[:space:]]+[^[:space:]]'; then
                echo "The first line holds more than one sentence. Make it one sentence that answers every part of the question, and move the rest into the body."
            fi
            n=$(printf '%s\n' "$first" | count_words)
            [ "$n" -le 40 ] || echo "The first line has $n words. Keep it to 40 or fewer."
            ;;
    esac
    case $kind in
        researcher) printf '%s\n' "$answer" | missing_headings "## What the docs don't say" '## Sources' ;;
        auditor)
            printf '%s\n' "$answer" | missing_headings '## Findings' '### Invalid' '### Deprecated/superseded' '### Security' '### Missing recommended' '### Fine' '## Not covered by the docs' '## Sources'
            printf '%s\n' "$answer" | awk 'NF { n++ } n == 2 { print; exit }' | grep -q '^Scope: ' \
                || echo "The second line must be the report's Scope: line, word for word."
            ;;
        scout)
            printf '%s\n' "$answer" | missing_headings '## Features that replace manual work' '## Already using well' '## Sources'
            n=$(printf '%s\n' "$answer" | section_body '## Features that replace manual work' | grep -c -E '^[0-9]+\. ')
            [ "$n" -le 7 ] || echo "The answer lists $n features. Keep it to the report's top 7."
            printf '%s\n' "$answer" | FENCE='```' awk -v h='## Features that replace manual work' '
                function flush() { if (cur != "" && !(index(cur, ENVIRON["FENCE"]) && cur ~ /\]\(https?:/)) print first; cur = "" }
                { line = $0; sub(/[ \t]+$/, "", line) }
                /^[[:space:]]*(```|~~~)/ { fence = !fence; if (cur != "") cur = cur "\n" $0; next }
                !fence && line ~ /^## / { if (on) flush(); on = (line == h); next }
                !on { next }
                !fence && $0 ~ /^[0-9]+[.] / { flush(); cur = $0; first = $0; next }
                cur != "" { cur = cur "\n" $0 }
                END { if (on) flush() }' | head -n 3 | sed 's/^/This item needs its setup in a fenced code block and a [title](url) citation: /'
            ;;
        migration) printf '%s\n' "$answer" | missing_headings '## Checklist' '## Changes considered' '## Sources' ;;
    esac
    if ! printf '%s\n' "$answer" | section_body '## Sources' | grep -q -E '\]\(https?://'; then
        echo "The Sources list has no [title](url) link."
    fi
    bad=$(printf '%s\n' "$answer" | unknown_doc_links "$manifest" | head -n 5)
    if [ -n "$bad" ]; then
        echo "These links are not in paths_manifest.json. Use the urls the report cites:"
        printf '%s\n' "$bad" | sed 's/^/  /'
    fi
    # Every docs page the answer cites must be one the agent read and cited.
    unread=$(printf '%s\n' "$answer" | grep -o -E '\]\(https://(code|platform)\.claude\.com/[^) ]*\)' \
        | sed -E 's/^\]\(//; s/\)$//; s/#.*$//' | LC_ALL=C sort -u \
        | LC_ALL=C comm -23 - <(printf '%s\n' "$report_links" | LC_ALL=C sort -u) | head -n 5)
    if [ -n "$unread" ]; then
        echo "These pages are not in the report. Cite only pages the report cites, and drop any claim that rests on another page:"
        printf '%s\n' "$unread" | sed 's/^/  /'
    fi
    if [ -z "$checked" ]; then
        echo "No fact check ran on this answer. Invoke the live-docs:run-fact-checker skill with your draft and the report's findings, apply every change it lists, then write the whole answer again."
    elif [ -n "$flagged" ]; then
        # A claim the fact check flagged must not survive word for word.
        still=$(printf '%s\n' "$flagged" | while IFS= read -r claim; do
            [ -n "$claim" ] || continue
            printf '%s\n' "$answer" | tr -s '[:space:]' ' ' | grep -q -F -e "$(printf '%s' "$claim" | tr -s '[:space:]' ' ')" && printf '%s\n' "$claim"
        done | head -n 5)
        if [ -n "$still" ]; then
            echo "The fact check flagged these claims and they are still in the answer. Change or remove each as it said:"
            printf '%s\n' "$still" | sed 's/^/  /'
        fi
    fi
    body=$(printf '%s\n' "$answer" | awk 'NF && !seen { seen = 1; next } seen' | sed '/^## Sources[[:space:]]*$/,$d' | count_words)
    [ "$body" -le "$WORD_LIMIT" ] || echo "The answer runs to $body words before Sources. Keep it to $WORD_LIMIT: cut background the question did not ask for first."
)

if [ -n "$problems" ]; then
    jq -n --arg r "Before this answer reaches the user, fix these problems and write the whole answer again, changing nothing else:
$problems" '{decision: "block", reason: $r}'
fi
exit 0
