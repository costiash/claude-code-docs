## Summary

- What changed and why:

## Checklist

- [ ] No Anthropic documentation prose is staged (`docs/`, `.doc_fetch/`, `cache/` remain gitignored and untracked)
- [ ] `uv run pytest tests/ -q --no-cov` passes
- [ ] `uv run shellcheck --severity=warning plugin/hooks/*.sh plugin/scripts/*.sh plugin/skills/*/scripts/*.sh install.sh uninstall.sh` passes
- [ ] `./test-skills.sh` passes
- [ ] Shell changes stay compatible with macOS Bash 3.2, BSD userland, `mawk`, and `jq` 1.6 / 1.7.1
