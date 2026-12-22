# Uninstalling Claude Code Docs

## Plugin Uninstall (Recommended)

If you installed via the Claude Code plugin:

```bash
/plugin uninstall live-docs@claude-code-docs
```

Releases before 3.0 called the plugin `claude-docs`. If you installed it before 3.0,
or are not sure when, first update Claude Code if it is older than v2.1.193.
Then refresh the marketplace:

```bash
/plugin marketplace update claude-code-docs
```

Next, if a project's `.claude/settings.json` or `.claude/settings.local.json`
turns the plugin on under either name, delete that entry and commit the change
to `.claude/settings.json`. That file is shared: once the commit reaches your
team, the project no longer turns the plugin on for any of them, so agree it
with them first. Do this before the session in the next step: if the entry is
still there when that session starts, uninstalling from a terminal fails.
Then start a new Claude Code session, which moves the plugin to `live-docs`.
After that, run `/plugin uninstall live-docs@claude-code-docs`, or
`claude plugin uninstall live-docs@claude-code-docs` in a terminal.
Installing and uninstalling `live-docs` before the new session does not stick:
the old name stays enabled in your settings, and the next session start brings
`live-docs` back.

If that session started with the project entry still in place, uninstalling
from a terminal fails and names the project or local scope, or says the
plugin is not installed in user scope. Delete the entry,
and commit if it was in `.claude/settings.json`. Then, in a terminal from that
project, run
`claude plugin uninstall live-docs@claude-code-docs --scope project`, or
`--scope local` for an entry in `.claude/settings.local.json`. Start one more
session, and run the uninstall again.

To also remove the local documentation files:
```bash
rm -rf ~/.claude-code-docs
```

## Enabled in a Project's Shared Settings

If a project's committed `.claude/settings.json` turns `live-docs` on, for
example because your team set it up with `--scope project`, that file is
shared with your team. In a session,
`/plugin uninstall live-docs@claude-code-docs` asks whether to disable the
plugin for you or uninstall it for everyone
([Uninstall a plugin the project enables](https://code.claude.com/docs/en/plugins/install#uninstall-a-plugin-the-project-enables)).
In a terminal, `claude plugin uninstall live-docs@claude-code-docs` refuses
and names that file. From that project, turn the plugin off only for
yourself:

```bash
claude plugin disable live-docs@claude-code-docs --scope local
```

Or remove it for everyone. This also deletes the entry from
`.claude/settings.json`, so commit that change afterwards:

```bash
claude plugin uninstall live-docs@claude-code-docs --scope project
```

## Legacy Script Uninstall

If you have an older script-based installation (v0.6.0 or earlier):

```bash
~/.claude-code-docs/uninstall.sh
```

This removes:
1. Legacy `/docs` command from `~/.claude/commands/docs.md` (if present)
2. Legacy hooks from `~/.claude/settings.json` (if present)
3. Optionally, the `~/.claude-code-docs/` directory

## Manual Cleanup

```bash
# Remove legacy command (if present)
rm -f ~/.claude/commands/docs.md

# Remove local documentation
rm -rf ~/.claude-code-docs
```

## Reinstalling

```bash
/plugin marketplace add costiash/claude-code-docs
/plugin install live-docs@claude-code-docs
```
