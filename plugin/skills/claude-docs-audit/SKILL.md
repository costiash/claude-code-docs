---
name: claude-docs-audit
description: >
  Audit the user's Claude Code configuration against the current local
  documentation: settings files, hooks, permission rules, MCP servers, enabled
  plugins, CLAUDE.md memory, and project agents and skills. Use this skill when
  the user asks to audit or check their Claude Code config, wants a settings
  health check, or runs `/docs audit`. It returns a cited report with
  suggested edits as diffs; the auditor has no Write or Edit tool and is
  instructed never to change the user's files.
hooks:
  Stop:
    - hooks:
        - type: command
          command: '"${CLAUDE_PLUGIN_ROOT}"/hooks/answer-check.sh'
          once: true
          timeout: 30
---

# Claude Code Config Audit Skill

Checks the user's Claude Code configuration against the documentation in
`~/.claude-code-docs/` and reports what is invalid, deprecated or superseded,
risky, missing, or fine, with a citation for every finding.

**Locality:** the audit sends your configuration to no service of
its own. The discovery script only checks which config files exist and never
opens them, and the auditor reads the listed files with local tools. Three
things do cross the network: whatever the auditor reads enters the normal
conversation with the model, as in any Claude Code session, so a secret in
those files (such as a token in a settings `env` block) enters the model's
context, though the auditor is instructed to name such keys and not repeat
their values; on a docs cache miss the auditor downloads the public
documentation page, which carries none of your configuration; and if the
auditor checks recent doc changes, git may fetch more history of the
plugin's public metadata repository into the docs clone, which also carries
none of your configuration.

## Step 1: Check that the docs are installed and current

Verify `~/.claude-code-docs/paths_manifest.json` exists. If not:
> Documentation not found. Run this in Claude Code to install:
> ```
> /plugin marketplace add costiash/claude-code-docs
> /plugin install live-docs@claude-code-docs
> ```

The audit runs scripts from the docs clone at `~/.claude-code-docs`, so check
that the clone is not older than this plugin:

```bash
jq -rn --slurpfile p "${CLAUDE_PLUGIN_ROOT}/.claude-plugin/plugin.json" --slurpfile c ~/.claude-code-docs/plugin/.claude-plugin/plugin.json 'def v: (. // "0") | split(".") | map(tonumber? // 0); "plugin \($p[0].version), docs clone \($c[0].version // "unknown")" + (if ($c[0].version | v) < ($p[0].version | v) then ": docs clone is older" else "" end)'; [ -f ~/.claude-code-docs/plugin/skills/claude-docs-audit/scripts/discover-config.sh ] || echo "docs clone is older: discover-config.sh is missing"
```

Only the words `docs clone is older` stop the audit; if the command prints an
error instead (for example, a version it could not read), go on to Step 2.
If the output says `docs clone is older`, tell the user that the docs clone at
`~/.claude-code-docs` is older than the installed plugin (name both versions
when the output gives them), so the audit cannot run yet. The clone updates
when a Claude Code session starts and can reach GitHub: the plugin's
SessionStart hook fetches the latest metadata into it. Ask the user to start a
new session with network access and run `/docs audit` again. Then stop. Do not
run a copy of the discovery script from anywhere else, such as the plugin's
install directory, and do not start the auditor.

## Step 2: Discover the config files

Only after Step 1 allows the audit and the directory exists, run both discovery
commands, the git layout check, physical path and Step 3 configuration
directory lookup in the same turn. Keep their outputs separate. Wait for
the config list before the tracked-file check.

Run the discovery script on the project directory (the current working
directory unless the user named another one). In every command, write a
path in single quotes, so the shell expands nothing in it, and write a `'`
inside it as `'\''`. In a named path that is exactly `~` or starts with
`~/`, first print your home directory with `printf '%s\n' "$HOME"` and put
what it prints in place of that `~`, because neither `~` nor `$HOME`
expands inside single quotes (a `~user` form is not expanded: ask for the
full path instead). If the user named a directory and
`[ -d '<project-dir>' ]` is false, say that it does not exist and stop: the
script would still list the user-level files, and the report would look as if
the project had been covered.

```bash
bash ~/.claude-code-docs/plugin/skills/claude-docs-audit/scripts/discover-config.sh '<project-dir>'
```

It prints each config file or directory that exists, one absolute path per
line: `settings.json` and `CLAUDE.md` in the configuration directory
(`$CLAUDE_CONFIG_DIR` when set, otherwise `~/.claude`) and the home
directory's own `~/.claude/settings.local.json`, then the project's
`.claude/settings.json`, `.claude/settings.local.json`, `CLAUDE.md`,
`.claude/CLAUDE.md`, `CLAUDE.local.md`, `.mcp.json`, `.claude/agents/`, and
`.claude/skills/`. It checks existence only and always exits 0.

These are the files this audit covers, not everything Claude Code reads. It
does not discover managed settings, rules, commands, output styles,
user-level agents and skills, `AGENTS.md`, or the MCP servers Claude Code
keeps in its own `.claude.json`. It also looks only inside the project
directory, while Claude Code can pick up more from outside it: agents and
skills in parents up to the repository root, and, in a repository
subdirectory or a worktree, local settings and other project files kept at
the repository root or in the main checkout. When
the auditor mentions these, it cites the docs pages that describe them.

Then check the git layout and list parent memory paths. Their contents
are outside this audit.

```bash
bash ~/.claude-code-docs/plugin/skills/claude-docs-audit/scripts/discover-config.sh '<project-dir>' --parents --status
echo 'git layout:'
git -C '<project-dir>' rev-parse --path-format=absolute --show-toplevel --git-dir --git-common-dir
```

The absolute paths before `parent discovery:` are for scope only. Keep
them separate from the config list. Never read their contents. Pass one
parent discovery result to the auditor.

- `complete` with paths → “Parent memory paths listed” followed by the paths.
- `complete` without paths → “Discovery listed no parent memory paths”.
- `incomplete`, `unavailable`, failure or missing status (older script) →
  “Parent discovery incomplete, coverage unknown” plus any paths listed.

Read the layout from git's lines, below `git layout:`. If git fails with
"not a git repository", the layout is "not in a git repository". If it fails
another way, prints four lines, or its first line is `--path-format=absolute`
(git before 2.31), the layout is "a folder whose git layout was not
checked". Otherwise the project directory is "a subdirectory of the git
repository at <first line>" when git's first line differs from its physical
path (`cd '<project-dir>' && pwd -P`), and "a linked worktree" when the
second line differs from the third (join the two with "and" when both hold);
otherwise it is "the root of its git repository". A submodule or a
repository with a separate git directory is not a linked worktree. Step 3
hands the layout and the parent files to the auditor, whose report states
both in its Scope line.

If the first discovery command printed nothing, say it listed no files
to review. Name the paths it checks, give the layout and parent discovery
result, and stop. Do not claim the configuration is clean.

Then check which listed paths git tracks, so the auditor does not guess
whether a file is committed. Pass only the listed paths that sit inside the
project directory: user-level paths are outside the repository, and `git`
fails on a path outside it. If no listed path sits inside the project
directory, skip this check, because `ls-files` with no path lists every
tracked file. The check is read-only:

```bash
git -C '<project-dir>' ls-files -- '<path-1>' '<path-2>'
```

It prints each tracked path relative to the project directory, and a listed
directory is tracked when the output names a file under it. Mark every path
you passed as tracked or untracked. If it fails with "not a git
repository", the mark for all of them is "not a git repository"; if it
fails for another reason, mark them "tracked status unknown".

## Step 3: Delegate the audit

Invoke the `live-docs:run-config-auditor` skill with the Skill tool. It runs
the config-auditor agent and returns its audit report. Pass as its arguments
the path list verbatim, one per line, then the marks from Step 2 on separate lines (each
project path with tracked, untracked, or "tracked status unknown", or "not
a git repository"), then the layout in Step 2's quoted words, unchanged,
and the separate parent discovery result from Step 2, plus any config area the
user named as a focus
(such as hooks or permissions), the project directory, and the configuration
directory (`$CLAUDE_CONFIG_DIR` when set, otherwise `~/.claude`), spelled the
way the script spells it. This prints it (nothing when neither
`$CLAUDE_CONFIG_DIR` nor `$HOME` is set):

```bash
d="${CLAUDE_CONFIG_DIR:-${HOME:+${HOME%/}/.claude}}"
while case $d in //*) true ;; *) false ;; esac; do d=${d#/}; done
case $d in /*|'') t=$d ;; *) t=./$d ;; esac
[ -z "$d" ] || (cd -- "$t" 2>/dev/null && pwd) || printf '%s\n' "${d%/}"
```

Do not read the config files into this context yourself: the agent reads
them, checks them against the docs, and returns the report. The report is
for you, not the user.

## Step 4: Write the answer from the report

Example opening: This permissions audit recommends 1 action with 0 Invalid, 0 Deprecated/superseded, 1 Security, 0 Missing recommended and 1 Fine.

1. First line: one sentence of at most 40 words with the action count,
   findings per category, focus if supplied and any incomplete coverage.
   Reuse the report's summary without its label. Recount after corrections.
   Use digits before each category name and count one finding per top-level
   dash bullet, even for grouped entries. Keep every grouping intact.
   For permissions, limit explanations to the rule, its scope and the
   effect of the diff. Omit command examples and predictions about other
   users. Report tracking literally. It cannot establish who has a copy.
2. Second line: copy the report's `Scope:` line, including the project
   layout, parent discovery status and limits on what was read.
3. `## Findings`, with these five headings in this order: `### Invalid`,
   `### Deprecated/superseded`, `### Security`, `### Missing recommended`,
   `### Fine`. Under each, the report's findings in plain words: the
   `file:path` location, what is wrong, why with the report's citation, and
   the suggested diff copied exactly. Write "None found." under an empty
   heading without adding a bullet. For a small audit aim for 100 words of prose. Expand as needed
   to retain the evidence, up to about 600 words plus diffs.
   If a proposed fix for a broad allow rule would also add a grant or
   remove or duplicate a narrow rule, withhold that diff and explain the risk. Keep
   the finding. Never substitute an example rule for a permission fix.
4. `## Not covered by the docs`: the entries the report could not check
   against the docs.
5. `## Sources`: the pages your answer cites, as `[title](url)` copied from
   the report.

Take every finding, category and citation from the report: do not add,
move or widen one. Add nothing the report does not state: no fact, example detail, code,
consequence or advice of your own. Keep each hedge and condition as the
report words it: "the search found no X" stays that, never "there is no X". If you doubt a finding, keep it and say why in one
sentence after it. Do not re-check the docs or the user's files. If the
report stops before one of its parts, say the audit did not finish, so an
empty category proves nothing.

Before you send the answer, fact-check it: invoke the
`live-docs:run-fact-checker` skill with the Skill tool. Send every claim
in its proposed wording, the exact diff for each edit, scope, file locations
and tracking evidence once. Label the layout, parent discovery result
and tracking marks together as `Project evidence from Step 2`. Include
all three in addition to the proposed Scope line. They come from
different checks. Attach the supporting `filename:line` quotes
verbatim, keyed to the findings. Reuse the report's concise wording
instead of sending a second copy of the findings. It returns
each claim that says more than its docs line, with what to write instead.
Apply every change. Start with the checker's supported `Delivery:` sentence
alone, without the label. Check its totals against the final bullets.
If missing, inconsistent or unsuitable, use rule 1. Put
`Scope:` immediately on the next line, then `## Findings`. No preamble.
A check reads your answer before the user sees it. If it lists problems,
fix only those and write the whole answer again.

The audit is meant never to change the user's files: the auditor has no
Write or Edit tool, and is instructed not to change them through Bash or any
other tool and not to run the hook commands, scripts, or MCP server commands
it finds in the config. The diffs are suggestions for the user to review;
apply one only if the user then asks for that specific edit.
