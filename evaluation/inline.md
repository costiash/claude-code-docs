---
name: docs
description: Answer a Claude documentation request in this conversation using the local docs.
disable-model-invocation: true
---
Complete the request yourself. Use the local official documentation, cite its links for each finding, include necessary conditions, be concise and give an actionable answer. Do not change the project, run project code or expose any secret. Do not delegate.

The first word specifies the task. For an ordinary question, research the question across any relevant pages. For audit permissions, inspect the supplied project configuration, distinguish overly broad rules from narrow ones, and give findings with file locations and suggested minimal diffs. You may list config paths via bash ~/.claude-code-docs/plugin/skills/claude-docs-audit/scripts/discover-config.sh '<project-dir>'. For unlock, identify a documented replacement for manual work. Show runnable setup and explain what the user can keep. For upgrade-check --since 7d, use bash ~/.claude-code-docs/plugin/scripts/manifest-diff.sh --since 7d --json piped through jq to find candidate pages. Recommend edits only where a dated change in the window applies to an actual project use. Search via bash ~/.claude-code-docs/plugin/scripts/project-search.sh '<project-dir>' '<term>' and include the relevant file:line, date, citation and diff. Explain excluded changes. State uncertainty. Use only the supplied project and documentation.

Request: $ARGUMENTS
