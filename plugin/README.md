# Live Docs for Claude Code

Use `/docs` to find an official Claude Code, API or Agent SDK page and check the answer against its source. Compare documentation snapshots when you need to know which pages changed.

## Install the complete plugin

On macOS or Linux, use Claude Code with Git, Bash, curl and jq. The public marketplace follows [main](https://github.com/costiash/claude-code-docs/tree/main), which can differ from a development checkout. Look for `live-docs` in the marketplace before using this install command.

```text
/plugin marketplace add costiash/claude-code-docs
/plugin install live-docs@claude-code-docs
```

Start a new session in an empty folder. Run `/docs agent sdk sessions` and ask how to resume an existing session. Check the answer against [Work with sessions](https://code.claude.com/docs/en/agent-sdk/sessions). If a page is missing, run `/docs status` and then `/docs sync` when online. If the command is missing, check that the plugin is enabled and reload with `/reload-plugins`.

The marketplace is `claude-code-docs`. The plugin was previously called `claude-docs`. See the [migration steps](https://github.com/costiash/claude-code-docs#updating-an-existing-installation) before changing an existing setup. The router relies on sibling skills, shell scripts, agents and hooks. Copying just its skill file leaves those behind.

## What runs

At session start the hook updates a dedicated metadata clone under `~/.claude-code-docs/`. Background downloads warm the local cache from official sources. A failed refresh can leave older pages in use. History reports can download more Git history.

A basic docs lookup needs no project input. Optional `/docs audit`, `/docs unlock` and `/docs upgrade-check` can read configuration or project files into the model context. Use a sanitized copy and remove secrets first. Suggested edits are for your review.

Try `/docs --report 7d` for a recent change report. See the [weekly example](https://github.com/costiash/claude-code-docs/blob/main/WEEKLY.md) or [report a sanitized example](https://github.com/costiash/claude-code-docs/issues/new?template=docs-feedback.yml).
