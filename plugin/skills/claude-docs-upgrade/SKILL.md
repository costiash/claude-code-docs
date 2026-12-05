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
In a named path that is exactly `~` or starts with `~/`, replace that `~`
with `$HOME` before you use it, because `~` does not expand inside quotes
(a `~user` form is not expanded: ask for the full path instead). If
`[ -d "<project-dir>" ]` is false, tell the user that the directory does not
exist and stop.

## Step 3: Diff the docs

Run the diff for the window, saving its JSON to a temporary file:

```bash
f=$(mktemp) && printf '%s\n' "$f" && bash ~/.claude-code-docs/plugin/scripts/manifest-diff.sh --since "<window>" --json > "$f" && jq -rn --slurpfile m "${CLAUDE_DOCS_CLONE:-$HOME/.claude-code-docs}/paths_manifest.json" 'input | "added \(.added | length), changed \(.changed | length), removed \(.removed | length), manifest pages \($m[0].pages | length)"' "$f"
```

The first line it prints is the path of the diff file; the second gives the
number of pages added, changed, and removed, and the number of pages in the
current manifest. Do not read the file into this context: it can hold more
than a thousand entries. If the command fails, or prints no second line,
show the user its error, remove the diff file (`rm -f "<diff-file>"`), and
stop.

If added, changed, and removed are all 0, tell the user that no
documentation page changed in the window, remove the diff file, and stop.

If changed and removed are both 0 and added equals the number of manifest
pages, the diff found no earlier manifest it could compare against: the
window starts before the history the docs clone holds (before the first
manifest revision, or further back than the diff could fetch into a shallow
clone, often because there is no network), or before the manifest's
current format (the diff reads a revision in the older format as empty),
so every page reads as added. Tell the user that, remove the diff file, and
stop.

## Step 4: Delegate the check

Delegate to the `live-docs:migration-guide` subagent. Hand it the path of
the diff file, the window, the counts line from Step 3, and the project
directory. Do not search the project yourself: the subagent reads the
changed pages, searches the project, and returns the checklist.

## Step 5: Present the result

Relay the subagent's answer. You may trim or reformat it, but never add a
claim the subagent did not cite, never change a finding's meaning, and
never drop a qualifier that narrows a claim. Keep
these parts: the one-line summary, the
`## Checklist` with each item's `file:line`, citation, and suggested edit
(every item keeps its suggested edit), the `## Changes considered` section,
and the `## Sources` list. Put any note of your own after the answer,
marked as yours. Keep every citation. If the subagent reports that
nothing in the project is affected, say so plainly and relay the changes it
considered. If the answer stops short (for example, it has no `## Sources`
list), tell the user that the check stopped before it finished, and relay
what it found.

Remove the diff file only after the subagent has returned its answer, not
before, because the subagent reads it: `rm -f "<diff-file>"`. If the
subagent is stopped or fails, still remove the file.

The checker is meant never to change the user's files: it has no Write or
Edit tool and is instructed not to change them through Bash or any other
tool. Its suggested edits are for the user to review; apply one only if the
user then asks for that specific edit.
