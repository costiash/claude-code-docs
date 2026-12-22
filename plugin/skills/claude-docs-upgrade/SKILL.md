---
name: claude-docs-upgrade
description: >
  Check whether recent changes in the Claude documentation affect the user's
  project. Use this skill only when the user runs `/docs upgrade-check` (or
  one of its `/docs` aliases) or explicitly asks whether recent doc changes
  break or affect their project. It diffs the docs manifest over a window
  (default 30 days), hands the diff to a checker that searches the project
  for the identifiers the changes rename, remove, or change, and returns a
  cited checklist of `file:line` locations with suggested edits; the checker
  has no Write or Edit tool and is instructed never to change the user's
  files.
hooks:
  Stop:
    - hooks:
        - type: command
          command: '"${CLAUDE_PLUGIN_ROOT}"/hooks/answer-check.sh'
          once: true
          timeout: 30
---

# Claude Docs Upgrade Check Skill

Finds the documentation pages in `~/.claude-code-docs/` that changed over a
recent window and checks whether the changes they describe touch the user's
project, with a citation for every item.

**Locality:** the plugin sends your project to no service of its own. Three
things do cross the network: whatever the checker reads (the lines its
search finds in your project, and the code around them) enters the normal
conversation with the model, as in any Claude Code session, so a secret on
such a line enters the model's context, though the checker is instructed
not to repeat secret values in its answer; on a docs cache miss the checker
downloads the public documentation page, which carries none of your files;
and when the docs clone is shallow (as it is after a fresh install), the
diff in Step 3 fetches more history of the plugin's public metadata
repository into it, which also carries none of your files.

## Step 1: Check that the docs are installed

Verify `~/.claude-code-docs/paths_manifest.json` exists. If not:
> Documentation not found. Run this in Claude Code to install:
> ```
> /plugin marketplace add costiash/claude-code-docs
> /plugin install live-docs@claude-code-docs
> ```

## Step 2: Read the request

The request may hold `--since <window>` and a project directory, in either
order. The window is a whole number followed by `d` (days) or `h` (hours),
such as `7d`, `30d`, or `24h`; without `--since` it is `30d`. These are
the only forms this skill accepts. If the value after `--since` has any
other form, a date included, tell the user the accepted forms and stop:
the skill cannot check that another value is one the diff script can
read, and the script does not reject a value it cannot read (such a value
typically reads as a window with no changes). Only `--since` sets the
window: if the request holds a bare window such as `7d` with no `--since`
before it, tell the user to write `--since` before it and stop.

The project directory is the current working directory unless the request
names one. A directory is named by a path: anything that starts with `/`,
`.`, or `~`, or contains a `/`; other words in the request do not name it.
In a command, write the path in single quotes, so the shell expands nothing
in it, and write a `'` inside it as `'\''`. In a named path that is exactly
`~` or starts with `~/`, first print your home directory with
`printf '%s\n' "$HOME"` and put what it prints in place of that `~`,
because neither `~` nor `$HOME` expands inside single quotes (a `~user`
form is not expanded: ask for the full path instead). If
`[ -d '<project-dir>' ]` is false, tell the user that the directory does not
exist and stop.

## Step 3: Diff the docs

Use the same UTC bounds for the history query and the recommendations. Replace
`<window>` with the validated duration. The first output line gives the temporary
path, the second the exact window, and the third the counts. Git includes
commits at the comparison instant in the baseline, so compare against the
preceding second to keep changes at the start of the window.

```bash
f=$(mktemp) && printf '%s\n' "$f" &&
bounds=$(jq -ern --arg w '<window>' '
    (now | floor) as $until_ts
    | (($w[:-1] | tonumber) * (if $w[-1:] == "h" then 3600 else 86400 end)) as $duration
    | "\($until_ts - $duration | todate) to \($until_ts | todate)"') &&
printf 'Window UTC: %s\n' "$bounds" &&
baseline=$(jq -ern --arg start "${bounds%% *}" '$start | fromdate - 1 | todate') &&
bash ~/.claude-code-docs/plugin/scripts/manifest-diff.sh --since "$baseline" --json > "$f" &&
jq -rn --slurpfile m "${CLAUDE_DOCS_CLONE:-$HOME/.claude-code-docs}/paths_manifest.json" 'input | "added \(.added | length), changed \(.changed | length), removed \(.removed | length), manifest pages \($m[0].pages | length)"' "$f"
```

If the command fails or prints fewer than three lines, show the error. A missing
or unreadable baseline means the window could not be assessed. Remove the
temporary file if one was created (`rm -f "<diff-file>"`) and stop. Leave the
large JSON file for the checker to query.

If added, changed, and removed are all 0, tell the user that no
page changes appeared between the available snapshots, remove the diff file, and stop.

If changed and removed are both 0 and added equals the number of manifest
pages, there is no usable earlier page set. Explain that the window
may predate the first manifest, remove the diff file and stop.

## Step 4: Run the checker

Invoke the `live-docs:run-migration-guide` skill with the Skill tool. It
runs the migration-guide agent and returns its checklist report. Pass as its
arguments the path of the diff file, the duration, the exact
`Window UTC:` line from Step 3 on its own line, the counts line and the project directory. Do not search the project yourself. The
report is for you, not the user.

Once the skill returns, or if it fails, remove the diff file:
`rm -f "<diff-file>"`. After that, make no tool call other than the fact
check in Step 5.

## Step 5: Write the answer from the report

1. First line: one sentence with the window, the number of checklist
   items and the change that matters most, or that the review found no confirmed
   change for the window. State if the review was incomplete.
2. `## Checklist`: the report's items, each with its location, bracketed
   date, change, citation and exact diff. First compare its window with
   Step 3. If they differ, stop and say the window could not be verified.
   Keep any item lacking an in-window date or a current applicable use in
   `## Changes considered` instead, without a suggested edit.
3. `## Changes considered`: the changes the report checked, with what its
   search found for each.
4. `## Sources`: the pages your answer cites, as `[title](url)` copied from
   the report.

Preserve all supported items, diffs and citations from the report. Add nothing the report does not state: no fact, example detail, code,
consequence or advice of your own. Keep each hedge and condition as the
report words it: "the search found no X" stays that, never "there is no X".
Keep uncertain changes under Changes considered and explain the uncertainty.
If the report stops before one of its parts, say the check did not finish.

Before you send the answer, fact-check it: invoke the
`live-docs:run-fact-checker` skill with the Skill tool, passing your draft
followed by the Window UTC line and the report's findings with their quoted docs lines. It returns
each claim that says more than its docs line, with what to write instead.
Apply every change it lists, then send the answer. A check reads your answer before the user sees it; if it lists problems,
fix only those and write the whole answer again.

The checker is meant never to change the user's files: it has no Write or
Edit tool and is instructed not to change them through Bash or any other
tool. Its suggested edits are for the user to review; apply one only if the
user then asks for that specific edit.
