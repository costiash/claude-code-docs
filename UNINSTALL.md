# Uninstalling Claude Code Docs

## Plugin Uninstall (Recommended)

If you installed via the Claude Code plugin:

```bash
/plugin uninstall live-docs@claude-code-docs
```

Releases before 3.0 called the plugin `claude-docs`. If you installed it before 3.0,
or are not sure when, run these commands instead (the first refreshes the
marketplace so it knows the new name):

```bash
/plugin marketplace update claude-code-docs
/plugin install live-docs@claude-code-docs
/plugin uninstall live-docs@claude-code-docs
```

On a Claude Code older than v2.1.193, also delete the old name's entry from
`enabledPlugins` in your settings yourself, or update Claude Code first. If a
project's committed `.claude/settings.json` enables the plugin under either
name, remove that entry there too and commit the change.

To also remove the local documentation files:
```bash
rm -rf ~/.claude-code-docs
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
