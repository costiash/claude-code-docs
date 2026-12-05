---
name: claude-docs-unlock
description: >
  Find documented Claude Code and Claude API features that replace work the
  user does by hand. Use this skill only when the user runs `/docs unlock`
  (or one of its `/docs` aliases) or explicitly asks for a ranked scout of
  their manual routine. It returns at most 7 ranked items, each with the one
  config line or command and a citation, plus what the user already uses
  well; the scout has no Write or Edit tool and is instructed never to change
  the user's files.
---

# Claude Docs Unlock Skill

Turns work the user does by hand, described in words, shown in a script or
project, or both, into the features the documentation in
`~/.claude-code-docs/` describes for it, ranked, each with how to set it up
and a citation.

**Locality:** the plugin sends your description and files to no service of
its own. Three things do cross the network: whatever the scout reads (your
description, and the file or directory you name) enters the normal
conversation with the model, as in any Claude Code session, so a secret in
those files (such as an API key in a script) enters the model's context,
though the scout is instructed not to repeat secret values in its answer;
on a docs cache miss the scout downloads the public documentation page,
which carries none of your files; and if the scout checks recent doc
changes, git may fetch more history of the plugin's public metadata
repository into the docs clone, which also carries none of your files.

## Step 1: Check that the docs are installed

Verify `~/.claude-code-docs/paths_manifest.json` exists. If not:
> Documentation not found. Run this in Claude Code to install:
> ```
> /plugin marketplace add costiash/claude-code-docs
> /plugin install live-docs@claude-code-docs
> ```

## Step 2: Read the request

The request is a description of work the user does by hand, one file or
directory for the scout to read (such as a script the user runs or a
project), or both. Take as that path only a file or directory the user
offers for reading, not a path that is merely part of the description. If
the user offers more than one path, ask which one the scout should read,
and stop.

If the path is exactly `~` or starts with `~/`, replace that `~` with
`$HOME` before you use it, because `~` does not expand inside quotes (a
`~user` form is not expanded: ask for the full path instead). If
`[ -e "<path>" ]` is false, tell the user that the path does not exist and
stop.

If the request has neither a description nor a path, ask the user what work
they do by hand, and stop.

## Step 3: Delegate to the scout

Delegate to the `live-docs:feature-scout` subagent. Hand it what the
request holds: the user's description verbatim, the path from Step 2, or
both. Do not read the path into this context yourself: the subagent reads
it, checks the docs, and returns the result.

## Step 4: Present the result

Relay the subagent's answer. You may trim or reformat it, but never add a
claim the subagent did not cite, never change a finding's meaning, and
never drop a qualifier that narrows a claim. Keep
these parts: the one-line summary, the ranked items
(at most 7), each with its config line or command and its citation, the
`## Already using well` section, and the `## Sources` list. Put any note of
your own after the answer, marked as yours. Keep every
citation. If the subagent reports that no documented feature fits, say so
plainly and do not add features of your own. If the answer stops short
(for example, it has no `## Sources` list), tell the user that the scout
stopped before it finished, and relay what it found.

The scout is meant never to change the user's files: it has no Write or
Edit tool and is instructed not to change them through Bash or any other
tool, and not to run what it suggests. Its config lines and commands are
suggestions for the user to review; apply or run one only if the user then
asks for that specific change.
