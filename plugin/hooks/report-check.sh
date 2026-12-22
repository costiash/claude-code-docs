#!/usr/bin/env bash
# SubagentStop hook for the live-docs agents. Checks the agent's report before
# its skill reads it, sends the agent back once with the problems found, and
# then marks the session so the skill's Stop hook checks the answer built on it.
# It never blocks twice and lets the report through on any error of its own.

set -uo pipefail
command -v jq >/dev/null 2>&1 || exit 0
# shellcheck source=plugin/hooks/lib-check.sh
. "$(dirname "${BASH_SOURCE[0]:-$0}")/lib-check.sh" || exit 0

input=$(cat)
field() { printf '%s' "$input" | jq -r --arg k "$1" '.[$k] // empty' 2>/dev/null; }

agent_type=$(field agent_type)
case "$agent_type" in
    live-docs:docs-researcher) kind=researcher ;;
    live-docs:config-auditor) kind=auditor ;;
    live-docs:feature-scout) kind=scout ;;
    live-docs:migration-guide) kind=migration ;;
    live-docs:fact-checker) kind=factcheck ;;
    *) exit 0 ;;
esac

state=$(live_docs_state_dir) || exit 0
session=$(safe_id "$(field session_id)")
agent=$(safe_id "$(field agent_id)")
report=$(field last_assistant_message)
transcript=$(field agent_transcript_path)
manifest="${CLAUDE_DOCS_CLONE:-$HOME/.claude-code-docs}/paths_manifest.json"
cache="${CLAUDE_DOCS_CACHE_DIR:-$HOME/.claude-code-docs/cache}"

# The Bash commands the agent ran, one per line (empty when the transcript is not readable).
commands=""
if [ -n "$transcript" ] && [ -f "$transcript" ]; then
    commands=$(jq -r 'select(.type == "assistant") | .message.content[]? | select(.type == "tool_use" and .name == "Bash") | .input.command // empty' "$transcript" 2>/dev/null)
fi
ran() { printf '%s\n' "$commands" | grep -q -E -e "$1"; }
# A grep that lists files across every cached page.
WHOLE_CACHE_GREP='grep[^|;&]* -[A-Za-z]*l[A-Za-z]* .*\*\.md'

# Lines that close a set ("the only", "exactly N", "three ways") or say the docs
# are silent, outside the Searches and Sources lists. Every bullet under Gaps is a
# silence claim. Matching is done in awk on letters and digits only, so it needs
# no grep word boundaries, which BSD and GNU grep spell differently.
closed_claims() {
    strip_code_blocks | awk '
        /^## / { sec = $0; sub(/[ \t]+$/, "", sec); next }
        sec == "## Searches" || sec == "## Sources" { next }
        sec == "## Gaps" && /^[-*] / && tolower($0) !~ /^[-*] +none\.?[ \t]*$/ { print; next }
        {
            l = tolower($0); gsub(/`[^`]*`/, " ", l); gsub(/[^a-z0-9]+/, " ", l); l = " " l " "
            if (l ~ / the only / || l ~ / only (one|way|option|place|mechanism|method|tool) / || l ~ / can only / \
                || l ~ / exactly [a-z0-9]+ / || l ~ / no other / || l ~ / not documented / \
                || l ~ / (two|three|four|five|six|2|3|4|5|6) ((distinct|separate|different) )?(ways|options|mechanisms|methods|places|roles|approaches|kinds|types|modes) / \
                || l ~ / docs? (do not|does not|don t|doesn t) (say|mention|cover|document) /) print
        }'
}

# A manifest edit can surface years-old notes. Check each actionable line
# against the report bounds, also comparing the original task when available.
# A date without a time has to fit as a whole UTC day.
check_change_dates() {
    local requested=""
    if [ -n "$transcript" ] && [ -f "$transcript" ]; then
        requested=$(jq -r 'select(.type == "user") | .message.content
            | strings, (arrays[] | objects | select(.type == "text") | .text | strings)' "$transcript" 2>/dev/null \
            | sed -E 's/[[:space:]]+$//' | grep -E '^Window UTC: [0-9TZ:-]+ to [0-9TZ:-]+$' | head -n 1)
    fi
    strip_code_blocks | jq -Rrs --arg requested "$requested" '
        def stamp:
            . as $s | try (fromdateiso8601 | select(todateiso8601 == $s)) catch empty;
        def valid_item($lo; $hi):
            capture("^- \\[ \\] `[^`]+:[1-9][0-9]*` \\[(?<when>[^]]+)\\]") | .when
            | (length == 10) as $day
            | (if $day then . + "T00:00:00Z" else . end) | stamp
            | . >= $lo and (. + (if $day then 86399 else 0 end)) <= $hi;
        split("\n") as $lines
        | ([$lines[] | select(startswith("Window UTC: ")) | sub("\\s+$"; "")]) as $bounds
        | [ ("\n" + . | split("\n## ")[1:][]) | split("\n")
            | select(.[0] | test("^Checklist\\s*$")) | .[1:][]
            | select(test("^\\s*([-*+]|[0-9]+[.)])\\s+"))
            | select(test("^\\s*[-*+]\\s+none\\.?\\s*$"; "i") | not) ] as $items
        | if ($items | length) == 0 then empty
          elif ([ $bounds | select(length == 1) | .[0]
                  | select($requested == "" or . == $requested)
                  | capture("^Window UTC: (?<lo>\\S+) to (?<hi>\\S+)$")
                  | (.lo | stamp) as $lo | (.hi | stamp) as $hi
                  | select($lo <= $hi)
                  | all($items[]; [valid_item($lo; $hi)] == [true]) ] == [true])
          then empty
          else "Copy the requested Window UTC line. Start each checklist item with - [ ] `file:line` [YYYY-MM-DD] or an exact [YYYY-MM-DDTHH:MM:SSZ] in that window. Move older or uncertain changes to Changes considered."
          end'
}

# Parse the checker's small report once. A quote inside a claim is not its
# terminator. A partial or inconsistent verdict must never look like zero changes.
checked_claims() {
    strip_code_blocks | awk '
        /^Verdict: [0-9]+ claims? checked, [0-9]+ to change[.]?[ \t]*$/ {
            verdicts++; total = $2; changes = $5; next
        }
        /^## / { sub(/[ \t]+$/, ""); section = $0; headings[section]++; next }
        /^- "/ && section != "## Changes" { exit 1 }
        section == "## Changes" && NF {
            if ($0 ~ /^None[.]?[ \t]*$/) { none++; next }
            if ($0 !~ /^- "/ || !match($0, /" +→ +/) || RSTART <= 4) exit 1
            claim = substr($0, 4, RSTART-4)
            if (claim !~ /[^[:space:]]/) exit 1
            print claim
            found++
        }
        section == "## Checked" && /^- [0-9]+ claims? match(es)?([. ]|$)/ { counts++; passed = $2 }
        END {
            if (headings["## Changes"] != 1 || headings["## Checked"] != 1 ||
                verdicts != 1 || counts != 1 || total < 1 || found + 0 != changes + 0 ||
                passed + found != total || none + 0 != (found == 0)) exit 1
        }'
}

# Dropping an unsupported aside asserts nothing about the product. Require
# its exact text in the original task, never a tool result or later retry.
# Replacements still require a cited source.
unbacked_changes() {
    local item claim
    items_without_evidence '## Changes' '^- "' | while IFS= read -r item; do
        case $item in
            '- "'*'" → remove. [draft only]')
                claim=${item#'- "'}
                claim=${claim%'" → remove. [draft only]'}
                if [ -f "$transcript" ] && jq -ne --arg claim "$claim" '
                    first(inputs | select(.type == "user") | .message.content)
                    | if type == "array" then map(select(.type == "text") | .text) else [.] end
                    | any(.[]; strings | contains($claim))' "$transcript" >/dev/null 2>&1; then
                    continue
                fi ;;
        esac
        printf '%s\n' "$item"
    done
}

flags=""
invalid_check=""
if [ "$kind" = factcheck ]; then
    rm -f "$state/factcheck-$session"
    flags=$(printf '%s\n' "$report" | checked_claims) || invalid_check=yes
fi

problems=$(
    if [ -z "$(printf '%s' "$report" | tr -d '[:space:]')" ]; then
        echo "The report is empty."
        exit 0
    fi
    case $kind in
        researcher)
            printf '%s\n' "$report" | missing_headings '## Findings' '## Gaps' '## Searches' '## Sources'
            printf '%s\n' "$report" | items_without_evidence '## Findings' '^- ' | head -n 5 | sed 's/^/No quoted docs line backs this finding: /'
            # Every word outside code fences counts, commands in backticks included.
            n=$(printf '%s\n' "$report" | sed '/^## Sources[[:space:]]*$/,$d' | strip_code_blocks | wc -w | tr -d ' ')
            [ "$n" -le 1000 ] || echo "The report runs to $n words before Sources, commands in backticks included. Keep it under 900: drop findings the question did not ask about and shorten the Searches list."
            if [ -n "$commands" ] && ! ran 'section-search\.sh'; then
                echo "Step 4 did not run: no section search. Run section-search.sh with the docs' own words for what each mechanism acts on, read the sections it lists that your findings lack, and update the report."
            fi
            closed=$(printf '%s\n' "$report" | closed_claims | head -n 5)
            if [ -n "$closed" ] && [ -n "$commands" ] && ! ran "$WHOLE_CACHE_GREP"; then
                echo "These lines close a set or say the docs are silent, but no whole-cache search ran. Run the whole-cache search from docs-access for each, keep a line only if the search backs it, and otherwise write it open:"
                printf '%s\n' "$closed" | sed 's/^/  /'
            fi
            ;;
        auditor)
            printf '%s\n' "$report" | audit_summary_problems
            printf '%s\n' "$report" | missing_headings '## Findings' '### Invalid' '### Deprecated/superseded' '### Security' '### Missing recommended' '### Fine' '## Not covered by the docs' '## Sources'
            printf '%s\n' "$report" | items_without_evidence '## Findings' '^- [*][*]' | head -n 5 | sed 's/^/No quoted docs line backs this finding: /'
            printf '%s\n' "$report" | grep -q '^Scope: ' \
                || echo "The Scope: line is missing. Put it after the Summary line, with the layout and the parent memory files from your task word for word."
            ;;
        scout)
            printf '%s\n' "$report" | missing_headings '## Features that replace manual work' '## Already using well' '## Sources'
            printf '%s\n' "$report" | items_without_evidence '## Features that replace manual work' '^[0-9]+[.] ' | head -n 5 | sed 's/^/No quoted docs line backs this item: /'
            n=$(printf '%s\n' "$report" | section_body '## Features that replace manual work' | grep -c -E '^[0-9]+\. ')
            [ "$n" -le 7 ] || echo "The report lists $n features. Keep the 7 that remove the most manual work."
            ;;
        migration)
            printf '%s\n' "$report" | check_change_dates
            printf '%s\n' "$report" | missing_headings '## Checklist' '## Changes considered' '## Sources'
            printf '%s\n' "$report" | items_without_evidence '## Checklist' '^- \\[ \\]' | head -n 5 | sed 's/^/No quoted docs line backs this item: /'
            if [ -n "$commands" ]; then
                unsearched=$(printf '%s\n' "$report" | section_body '## Changes considered' \
                    | sed -n -E 's/^[-*] +`([^`]+)`.*/\1/p' | while IFS= read -r id; do
                        { printf '%s\n' "$commands" | grep -F 'project-search.sh' | grep -q -F -e "'$id'"; } \
                            || printf '%s\n' "$commands" | grep -q -F -e "-e '$id'" -e "-e \"$id\"" \
                            || printf '%s\n' "$id"
                    done)
                if [ -n "$unsearched" ]; then
                    echo "No project search ran for these identifiers. Run the project search with each as its own term, read the matches, and update the report:"
                    printf '%s\n' "$unsearched" | sed 's/^/  /'
                fi
            fi
            ;;
        factcheck)
            if [ -n "$invalid_check" ]; then
                echo 'Reconcile the Verdict totals with the Checked count and one - "claim" → correction line per change. Write None. for no changes.'
            fi
            printf '%s\n' "$report" | missing_headings '## Changes' '## Checked'
            printf '%s\n' "$report" | unbacked_changes | head -n 5 | sed 's/^/No quoted docs line backs this change: /'
            ;;
    esac
    if [ "$kind" != factcheck ] && ! printf '%s\n' "$report" | section_body '## Sources' | grep -q -E '\]\(https?://'; then
        echo "The Sources list has no [title](url) link."
    fi
    misquoted=$(printf '%s\n' "$report" | quotes_not_in_pages "$cache" | head -n 5)
    if [ -n "$misquoted" ]; then
        echo "These quoted words are not at the cited line of the cached page. Reread each line and quote it exactly, or correct the claim it backs:"
        printf '%s\n' "$misquoted" | sed 's/^/  /'
    fi
    bad=$(printf '%s\n' "$report" | unknown_doc_links "$manifest" | head -n 5)
    if [ -n "$bad" ]; then
        echo "These links are not in paths_manifest.json. Copy each url from the manifest:"
        printf '%s\n' "$bad" | sed 's/^/  /'
    fi
)

sent_back="$state/sent-back-$agent"
if [ -n "$problems" ] && [ "$(field stop_hook_active)" != "true" ] && [ ! -e "$sent_back" ]; then
    : > "$sent_back"
    jq -n --arg r "The live-docs report check found these problems. Fix them, then return the whole report again, not only what changed:
$problems" '{decision: "block", reason: $r}'
    exit 0
fi

# A fact check: record the claims it flagged, one per line, for the Stop hook to
# confirm they are gone from the answer.
if [ "$kind" = factcheck ]; then
    if [ -z "$problems" ]; then
        { [ -z "$flags" ] || printf '%s\n' "$flags"; } > "$state/factcheck-$session"
    fi
    rm -f "$sent_back"
    exit 0
fi
# The report goes to the skill that invoked the worker, which writes the user's
# answer this turn: mark the session for its Stop hook, with the report's links.
rm -f "$state/factcheck-$session"
{ printf '%s\n' "$kind"; printf '%s\n' "$report" | grep -o -E '\]\(https://[^) ]*\)' | sed -E 's/^\]\(//; s/\)$//; s/#.*$//' | LC_ALL=C sort -u; } > "$state/answer-due-$session"
rm -f "$sent_back"
exit 0
