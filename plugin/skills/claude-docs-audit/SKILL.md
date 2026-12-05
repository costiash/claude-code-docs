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

## Step 1: Check that the docs are installed

Verify `~/.claude-code-docs/paths_manifest.json` exists. If not:
> Documentation not found. Run this in Claude Code to install:
> ```
> /plugin marketplace add costiash/claude-code-docs
> /plugin install live-docs@claude-code-docs
> ```

## Step 2: Discover the config files

Run the discovery script on the project directory (the current working
directory unless the user named another one). In a named path that is
exactly `~` or starts with `~/`, replace that `~` with `$HOME` before you use
it, because `~` does not expand inside quotes (a `~user` form is not
expanded: ask for the full path instead). If the user named a directory and
`[ -d "<project-dir>" ]` is false, say that it does not exist and stop: the
script would still list the user-level files, and the report would look as if
the project had been covered.

```bash
bash ~/.claude-code-docs/plugin/skills/claude-docs-audit/scripts/discover-config.sh "<project-dir>"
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
directory, while Claude Code can pick up more from outside it: memory files
in parent directories, agents and skills in parents up to the repository
root, and, in a repository subdirectory or a worktree, local settings and
other project files kept at the repository root or in the main checkout. When
the auditor mentions these, it cites the docs pages that describe them.

Always tell the user that any `CLAUDE.md` or `CLAUDE.local.md` in a parent
directory also loads and is not part of this audit. Then check the git
layout (an error means it is not a git repository):

```bash
git -C "<project-dir>" rev-parse --path-format=absolute --show-toplevel --git-dir --git-common-dir
```

Git older than 2.31 does not know `--path-format` and prints it back as an
extra first line: if the output has four lines, or its first line is
`--path-format=absolute`, skip the layout note and tell the user the layout
could not be checked. Otherwise the project directory is a subdirectory of a
repository when the first line differs from its physical path
(`cd "<project-dir>" && pwd -P`), and a linked worktree when the second line
differs from the third. A submodule or a repository with a separate git
directory is neither. In either case, also
tell the user that the repository's configuration above the project may
apply, and that they can audit the repository root (or the main checkout) as
its own project with `/docs audit <path>`.

If the discovery script printed nothing, tell the user that none of the
files this audit covers were found (name them, as listed above), and stop:
there is nothing to audit.

Then check which listed paths git tracks, so the auditor does not guess
whether a file is committed. Pass only the listed paths that sit inside the
project directory: user-level paths are outside the repository, and `git`
fails on a path outside it. If no listed path sits inside the project
directory, skip this check, because `ls-files` with no path lists every
tracked file. The check is read-only:

```bash
git -C "<project-dir>" ls-files -- "<path-1>" "<path-2>"
```

It prints each tracked path relative to the project directory, and a listed
directory is tracked when the output names a file under it. Mark every path
you passed as tracked or untracked. If it fails with "not a git
repository", the mark for all of them is "not a git repository"; if it
fails for another reason, mark them "tracked status unknown".

## Step 3: Delegate the audit

Delegate to the `live-docs:config-auditor` subagent. Hand it the path list
verbatim, one per line, then the marks from Step 2 on separate lines (each
project path with tracked, untracked, or "tracked status unknown", or "not
a git repository"), plus any config area the user named as a focus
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

Do not read the config files into this context yourself: the subagent reads
them, checks them against the docs, and returns the report.

## Step 4: Present the report

Relay the subagent's report. You may trim or reformat it, but never add a
claim the subagent did not cite, never change a finding's meaning, and
never drop a qualifier that narrows a claim. Keep
these parts: the one-line summary, the
`## Findings` section with its five categories (**Invalid**,
**Deprecated/superseded**, **Security**, **Missing recommended**, **Fine**),
each finding's citation and suggested diff, the `## Not covered by the docs`
section, and the `## Sources` list. Put any note of your own after the
report, marked as yours.
Keep every citation. Entries the docs do not cover are reported as such, not
as problems; say so plainly. If the report stops short (for example, it has
no `### Fine` section or no `## Sources` list), tell the user that the audit
stopped before it finished, so an empty problem section in it proves
nothing, and relay what it found.

The audit is meant never to change the user's files: the auditor has no
Write or Edit tool, and is instructed not to change them through Bash or any
other tool and not to run the hook commands, scripts, or MCP server commands
it finds in the config. The diffs are suggestions for the user to review;
apply one only if the user then asks for that specific edit.
