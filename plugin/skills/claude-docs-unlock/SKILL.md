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
hooks:
  Stop:
    - hooks:
        - type: command
          command: '"${CLAUDE_PLUGIN_ROOT}"/hooks/answer-check.sh'
          once: true
          timeout: 30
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

In a command, write the path in single quotes, so the shell expands nothing
in it, and write a `'` inside it as `'\''`. If the path is exactly `~` or
starts with `~/`, first print your home directory with
`printf '%s\n' "$HOME"` and put what it prints in place of that `~`,
because neither `~` nor `$HOME` expands inside single quotes (a `~user`
form is not expanded: ask for the full path instead). If `[ -e '<path>' ]`
is false, tell the user that the path does not exist and stop.

If the request has neither a description nor a path, ask the user what work
they do by hand, and stop.

## Step 3: Run the scout

Invoke the `live-docs:run-feature-scout` skill with the Skill tool. It runs
the feature-scout agent and returns its scout report. Pass as its arguments
what the request holds: the user's description verbatim, the path from
Step 2, or both. Do not read the path into this context yourself. The
report is for you, not the user.

## Step 4: Write the answer from the report

Use the scout's report as the draft. Keep its numbering and citations.

Example opening: A formatting hook can replace the manual step after each edit.

1. First line: one sentence of at most 40 words naming the biggest saving.
   For one command, aim for 15 words. Put the command, result field,
   prerequisites and any note about execution under the first heading.
2. `## Features that replace manual work`: the report's items in its rank
   order, numbered, at most 7. Copy each setup exactly in a fenced code
   block. For a request for one command, start item 1 with the input and
   the command. Keep prerequisites, exact input limits and the report's
   `[title](url)` citation. Follow the command with just two lines unless
   more detail was requested. Give the result path and success output,
   then the outcome of any failed guard, including exit status and how
   child stderr is handled. With captured stdout, state that errors on
   stdout can be hidden. Never promise a visible CLI error, a specific number
   of diagnostics or a side-effect-free run. Let the code show the checks.
   Keep input trust requirements. Skip discussions of unrequested flags
   and API comparisons. Preserve the source's units and scope. A wrapper's
   chosen byte limit is a separate constraint.
   Skip diagnostic catalogs, retry details and validator internals unless
   requested. Preserve every applicable condition. For other requests,
   give the manual step replaced, feature, citation and where to use the
   setup for each item. Never run the command.
3. `## Already using well`: name the observed feature with its citation,
   or write "Nothing found." Omit inferred benefits and session behavior.
4. `## Sources`: the pages your answer cites, as `[title](url)` copied from
   the report.

Do not add facts or widen the report's claims. Preserve uncertainty.
Do not re-check the docs or the user's files. If part of the report is
missing, say the scout did not finish.

Before you send the answer, fact-check it: invoke the
`live-docs:run-fact-checker` skill with the Skill tool. Send every claim
in its proposed wording, including the opening, Already using well,
conditions and the exact command or config for each item once. Leave
the supporting `filename:line` quotes verbatim beside their claims.
For a single command, use the same input, result and failure lines in
the checker draft and final answer. Cite each once. Do not repeat the
setup in prose. For Already using well include `User observation:` followed by the
relevant phrase from the request, omitting any sensitive data.
Keep shell safeguards distinct from documented product behavior. Send
no second copy, commentary or tool transcript. It returns
each claim that says more than its docs line, with what to write instead.
Apply every change. Start with the checker's supported `Delivery:` sentence
alone, without the label. If missing or unsuitable, use rule 1. End
the line at the first sentence. The next nonblank line must be
`## Features that replace manual work`. Keep the
corrected draft intact. Drop unsupported extras even if paraphrased.
Omit internal drafts, checker feedback and explanations of corrections.
A check reads your answer before the user sees it. If it lists problems,
fix only those and write the whole answer again.

The scout is meant never to change the user's files: it has no Write or
Edit tool and is instructed not to change them through Bash or any other
tool, and not to run what it suggests. Its config lines and commands are
suggestions for the user to review; apply or run one only if the user then
asks for that specific change.
