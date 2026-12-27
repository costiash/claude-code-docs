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
raw_session=$(field session_id)
raw_agent=$(field agent_id)
report=$(field last_assistant_message)
transcript=$(field agent_transcript_path)
session=$(safe_id "$raw_session")
agent=$(safe_id "${raw_agent:-anon:${raw_session}:${agent_type}:${transcript}}")
manifest="${CLAUDE_DOCS_CLONE:-$HOME/.claude-code-docs}/paths_manifest.json"
cache="${CLAUDE_DOCS_CACHE_DIR:-$HOME/.claude-code-docs/cache}"

# The Bash commands the agent ran, one per line (empty when the transcript is not readable).
# has_transcript_run is non-empty when the transcript is readable and contains at least one
# assistant turn, so an agent that ran 0 Bash calls still faces the transcript checks.
commands=""
has_transcript_run=""
if [ -n "$transcript" ] && [ -f "$transcript" ]; then
    has_transcript_run=$(jq -r 'select(.type == "assistant") | "1"' "$transcript" 2>/dev/null | head -n 1)
    commands=$(jq -r 'select(.type == "assistant") | .message.content[]? | select(.type == "tool_use" and .name == "Bash") | .input.command // empty' "$transcript" 2>/dev/null)
fi

# Split a Bash command stream into individual simple commands (joining `\` line
# continuations and splitting on ;, &&, ||, |, &, newlines outside quotes).
# Also unwraps `var=$(cmd ...)` and `(cmd ...)` wrappers.
split_simple_commands() {
    awk '
        {
            # Join trailing backslash line continuations.
            while (sub(/\\$/, "")) {
                if ((getline nxt) > 0) $0 = $0 " " nxt
                else break
            }
            s = $0
            n = length(s)
            sq = 0; dq = 0; esc = 0; depth = 0; cur = ""
            for (i = 1; i <= n; i++) {
                ch = substr(s, i, 1)
                if (esc) { cur = cur ch; esc = 0; continue }
                if (!sq && ch == "\\") { cur = cur ch; esc = 1; continue }
                if (!sq && ch == "$" && substr(s, i + 1, 1) == "(") {
                    if (cur ~ /[^[:space:]]/) print cur
                    cur = ""
                    qstack[++depth] = dq
                    dq = 0
                    i++
                    continue
                }
                if (!dq && ch == "\047") { sq = !sq; cur = cur ch; continue }
                if (!sq && ch == "\"") { dq = !dq; cur = cur ch; continue }
                if (!sq && !dq) {
                    if (ch == ";" || ch == "|" || ch == "&" || ch == "\n") {
                        if (cur ~ /[^[:space:]]/) print cur
                        cur = ""
                        continue
                    }
                    if (ch == "(") {
                        if (cur ~ /[^[:space:]]/) print cur
                        cur = ""
                        continue
                    }
                    if (ch == ")") {
                        if (cur ~ /[^[:space:]]/) print cur
                        cur = ""
                        if (depth > 0) dq = qstack[depth--]
                        continue
                    }
                }
                cur = cur ch
            }
            if (cur ~ /[^[:space:]]/) print cur
        }'
}

simple_commands=""
if [ -n "$commands" ]; then
    simple_commands=$(printf '%s\n' "$commands" | split_simple_commands)
fi

ran() { printf '%s\n' "$simple_commands" | grep -q -E -e "$1"; }
# A grep that lists files across every cached page (pinned by test_agent_binding.py).
# shellcheck disable=SC2034
WHOLE_CACHE_GREP='grep .*(-[A-Za-z]*l[A-Za-z]*|--files-with-matches) .*([ \t/])\*\.md'

# True when any individual simple command invokes grep with -l / --files-with-matches
# against a whole-cache *.md glob (not a filename-prefix subset glob like claude-code__*.md).
ran_whole_cache_grep() {
    [ -n "$simple_commands" ] || return 1
    printf '%s\n' "$simple_commands" | awk '
        {
            s = $0
            sub(/^[[:space:]]*/, "", s)
            # Strip leading compound-command prefixes, env/command wrappers, and VAR=val assignments.
            changed = 1
            while (changed) {
                changed = 0
                if (sub(/^[[:space:]]+/, "", s)) changed = 1
                if (sub(/^(if|elif|then|else|do|while|until|!|\{)[[:space:]]+/, "", s)) changed = 1
                if (sub(/^[A-Za-z_][A-Za-z0-9_]*=[^[:space:]]+[[:space:]]+/, "", s)) changed = 1
                if (sub(/^command[[:space:]]+/, "", s)) changed = 1
                if (sub(/^env([[:space:]]+-[A-Za-z0-9]+)*[[:space:]]+/, "", s)) changed = 1
            }
            if (s !~ /^([^[:space:]]*\/)?grep([[:space:]]|$)/) next
            # Require -l (standalone or bundled short flag) or --files-with-matches.
            if (s !~ /[[:space:]](-[A-Za-z]*l[A-Za-z]*|--files-with-matches)([[:space:]]|$)/) next
            # Require a whole-cache *.md glob (preceded by whitespace or /; not prefix__*.md).
            if (s ~ /(^|[[:space:]\/])\*\.md([[:space:]\047"]|$)/) { found = 1; exit }
        }
        END { exit !found }'
}

# Lines that close a set ("the only", "exactly N", "three ways") or say the docs
# are silent, outside the Searches and Sources lists. Every non-None entry under
# Gaps (bulleted, numbered, or plain text) is a silence claim.
closed_claims() {
    strip_code_blocks | awk '
        /^## / { sec = $0; sub(/[ \t]+$/, "", sec); next }
        sec == "## Searches" || sec == "## Sources" { next }
        sec == "## Gaps" && NF && tolower($0) !~ /^[ \t]*([-*+]|[0-9]+[.)])?[ \t]*none\.?[ \t]*$/ { print; next }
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

# Parse the checker's small report once. Uses the rightmost `" → ` separator so
# claims containing `" → "` are not truncated. A partial or inconsistent verdict
# must never look like zero changes.
checked_claims() {
    strip_code_blocks | awk '
        /^Verdict: [0-9]+ claims? checked, [0-9]+ to change[.]?[ \t]*$/ {
            verdicts++; total = $2; changes = $5; next
        }
        /^## / { sub(/[ \t]+$/, ""); section = $0; headings[section]++; next }
        /^- "/ && section != "## Changes" { exit 1 }
        section == "## Changes" && NF {
            if ($0 ~ /^None[.]?[ \t]*$/) { none++; next }
            pos = 0; off = 1; rem = $0
            while (match(rem, /" +→ +/)) {
                pos = off + RSTART - 1
                off = pos + RLENGTH
                rem = substr($0, off)
            }
            if ($0 !~ /^- "/ || pos <= 4) exit 1
            claim = substr($0, 4, pos - 4)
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
# its exact text (>=3 non-space chars) in the draft arguments of the original
# task (stripping skill boilerplate), never a tool result or later retry.
# Replacements still require a cited source.
unbacked_changes() {
    local item trimmed claim nonspace
    items_without_evidence '## Changes' '^- "' | while IFS= read -r item; do
        trimmed=$(printf '%s' "$item" | sed -E 's/[[:space:]]+$//')
        case $trimmed in
            '- "'*'" → remove. [draft only]')
                claim=${trimmed#'- "'}
                claim=${claim%'" → remove. [draft only]'}
                nonspace=$(printf '%s' "$claim" | tr -d '[:space:]' | wc -c | tr -d ' ')
                if [ "$nonspace" -ge 3 ] && [ -f "$transcript" ] && jq -ne --arg claim "$claim" '
                    first(inputs | select(.type == "user") | .message.content)
                    | if type == "array" then map(select(.type == "text") | .text) else [.] end
                    | map(strings
                          | sub("^Base directory for this skill:[^\\n]*\\n+"; "")
                          | sub("^Check each claim in the draft answer below against the docs line it rests\\non, and return your report:\\n+"; "")
                          | sub("\\n+The text above contains a draft and its evidence,[\\s\\S]*$"; ""))
                    | any(.[]; contains($claim))' "$transcript" >/dev/null 2>&1; then
                    continue
                fi ;;
        esac
        printf '%s\n' "$item"
    done
}

# Audit findings missing evidence: every non-None top-level bullet under Invalid,
# Deprecated/superseded, Security, or Missing recommended (bolded or unbolded),
# plus bolded bullets under Fine.
audit_items_without_evidence() {
    EV="$EVIDENCE_ERE" awk '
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
        line ~ /^## / { if (on) flush(); on = (line == "## Findings"); sub_cat = ""; next }
        !on { next }
        line ~ /^### / { flush(); sub_cat = line; next }
        sub_cat == "### Fine" && $0 ~ /^[-*] \*\*/ { flush(); cur = $0; first = line; next }
        sub_cat != "" && sub_cat != "### Fine" && $0 ~ /^[-*] +/ && tolower($0) !~ /^[-*] +none( found)?[.]?[ \t]*$/ {
            flush(); cur = $0; first = line; next
        }
        cur != "" { cur = cur "\n" $0 }
        END { if (on) flush() }'
}

# True when any simple command searched for $1 via project-search.sh or grep -e.
identifier_searched() {
    local id="$1"
    [ -n "$simple_commands" ] || return 1
    ID="$id" awk '
        BEGIN {
            id = ENVIRON["ID"]
            sq = "\047" id "\047"
            dq = "\"" id "\""
        }
        {
            if (index($0, "project-search.sh") > 0 && (index($0, sq) > 0 || index($0, dq) > 0)) {
                found = 1; exit
            }
            if ($0 ~ /(^|[[:space:]])grep([[:space:]]|$)/ && (index($0, "-e " sq) > 0 || index($0, "-e " dq) > 0)) {
                found = 1; exit
            }
        }
        END { exit !found }' <<EOF
$simple_commands
EOF
}

flags=""
invalid_check=""
if [ "$kind" = factcheck ]; then
    [ -n "$raw_session" ] && rm -f "$state/factcheck-$session"
    flags=$(printf '%s\n' "$report" | checked_claims) || invalid_check=yes
fi

# Bash 3.2 (stock macOS) breaks when `case` appears directly inside `$(...)`.
collect_problems() {
    if [ -z "$(printf '%s' "$report" | tr -d '[:space:]')" ]; then
        echo "The report is empty."
        return 0
    fi
    case $kind in
        researcher)
            printf '%s\n' "$report" | missing_headings '## Findings' '## Gaps' '## Searches' '## Sources'
            printf '%s\n' "$report" | items_without_evidence '## Findings' '^[-*] ' | head -n 5 | sed 's/^/No quoted docs line backs this finding: /'
            # Strip code fences BEFORE cutting at ## Sources so a fenced ## Sources cannot bypass the cap.
            n=$(printf '%s\n' "$report" | strip_code_blocks | sed '/^## Sources[[:space:]]*$/,$d' | wc -w | tr -d ' ')
            [ "$n" -le 1000 ] || echo "The report runs to $n words before Sources, commands in backticks included. Keep it under 900: drop findings the question did not ask about and shorten the Searches list."
            if [ -n "$has_transcript_run" ] && ! ran 'section-search\.sh'; then
                echo "Step 4 did not run: no section search. Run section-search.sh with the docs' own words for what each mechanism acts on, read the sections it lists that your findings lack, and update the report."
            fi
            closed=$(printf '%s\n' "$report" | closed_claims | head -n 5)
            if [ -n "$closed" ] && [ -n "$has_transcript_run" ] && ! ran_whole_cache_grep; then
                echo "These lines close a set or say the docs are silent, but no whole-cache search ran. Run the whole-cache search from docs-access for each, keep a line only if the search backs it, and otherwise write it open:"
                printf '%s\n' "$closed" | sed 's/^/  /'
            fi
            ;;
        auditor)
            printf '%s\n' "$report" | audit_summary_problems
            printf '%s\n' "$report" | missing_headings '## Findings' '### Invalid' '### Deprecated/superseded' '### Security' '### Missing recommended' '### Fine' '## Not covered by the docs' '## Sources'
            printf '%s\n' "$report" | audit_items_without_evidence | head -n 5 | sed 's/^/No quoted docs line backs this finding: /'
            printf '%s\n' "$report" | strip_code_blocks | awk '/^## Findings[ \t]*$/ { exit 1 } /^Scope: / { f = 1; exit 0 } END { exit !f }' \
                || echo "The Scope: line is missing. Put it after the Summary line, with the layout and the parent memory files from your task word for word."
            ;;
        scout)
            printf '%s\n' "$report" | missing_headings '## Features that replace manual work' '## Already using well' '## Sources'
            printf '%s\n' "$report" | items_without_evidence '## Features that replace manual work' '^[0-9]+[.] ' | head -n 5 | sed 's/^/No quoted docs line backs this item: /'
            n=$(printf '%s\n' "$report" | section_body '## Features that replace manual work' | strip_code_blocks | grep -c -E '^[0-9]+\. ')
            [ "$n" -le 7 ] || echo "The report lists $n features. Keep the 7 that remove the most manual work."
            ;;
        migration)
            printf '%s\n' "$report" | check_change_dates
            printf '%s\n' "$report" | missing_headings '## Checklist' '## Changes considered' '## Sources'
            printf '%s\n' "$report" | items_without_evidence '## Checklist' '^- \\[ \\]' | head -n 5 | sed 's/^/No quoted docs line backs this item: /'
            if [ -n "$has_transcript_run" ]; then
                unsearched=$(printf '%s\n' "$report" | section_body '## Changes considered' | strip_code_blocks \
                    | sed -n -E 's/^[-*+] +(\*\*)?`([^`]+)`(\*\*)?.*/\2/p' | while IFS= read -r id; do
                        identifier_searched "$id" || printf '%s\n' "$id"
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
    if [ "$kind" != factcheck ] && ! printf '%s\n' "$report" | section_body '## Sources' | strip_code_blocks | grep -q -E '\]\(<?https?://'; then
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
}

problems=$(collect_problems)

sent_back="$state/sent-back-$agent"
if [ -n "$problems" ] && [ "$(field stop_hook_active)" != "true" ] && [ ! -e "$sent_back" ]; then
    : > "$sent_back"
    jq -n --arg r "The live-docs report check found these problems. Fix them, then return the whole report again, not only what changed:
$problems" '{decision: "block", reason: $r}'
    exit 0
fi

# Without a session_id, do not write shared cross-session state files.
if [ -z "$raw_session" ]; then
    rm -f "$sent_back"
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
{ printf '%s\n' "$kind"; printf '%s\n' "$report" | extract_doc_links; } > "$state/answer-due-$session"
rm -f "$sent_back"
exit 0
