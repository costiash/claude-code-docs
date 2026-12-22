# This week in the Claude docs · 15–22 December 2026

**Can I work on a remote project from Claude Desktop?** Three Desktop SSH
guides entered the index this week. Try them in the order you need them.

1. Start with [Desktop SSH](https://code.claude.com/docs/en/desktop-ssh) to
   check what you need on the remote machine.
2. For a team rollout, ask whoever manages your environment to review
   [the administrator guide](https://code.claude.com/docs/en/desktop-ssh-admin).
3. If a connection fails, use [troubleshooting](https://code.claude.com/docs/en/desktop-ssh-troubleshooting)
   to narrow down where it failed.

Run `/docs --report 7d` for your latest week, then `/docs --course desktop ssh`.
A useful follow-up is `/docs When I use Desktop SSH, where does my code run?`

## What the snapshots show

Between [15 December](https://github.com/costiash/claude-code-docs/blob/c3ac1a2fbb729089ef0331e76b9aaf03729ec798/paths_manifest.json)
and [22 December](https://github.com/costiash/claude-code-docs/blob/7eebdd7f4d4f3a9dc291a1ce448ce3d710dbbff0/paths_manifest.json)
the index grew from 1,383 to 1,570 entries. This selection covers three of 196
additions. It leaves out 193 other additions, nine removals and 1,014 entries
whose recorded hashes changed. Index dates tell us when a guide appeared here.
A hash alone cannot tell us which passage changed or when a feature shipped.

## Reproduce this comparison

Run in a clone containing both commits. The rolling seven-day report moves
with today's date. The two revisions below keep this example reproducible.

```bash
set -o pipefail
before=c3ac1a2fbb729089ef0331e76b9aaf03729ec798
after=7eebdd7f4d4f3a9dc291a1ce448ce3d710dbbff0
git show "$before:paths_manifest.json" "$after:paths_manifest.json" | jq -es '
  if length != 2 then error("need both snapshots") else . end
  | map(.pages | INDEX(.id) as $index
        | if length == 0 or length != ($index | length) then error("check page IDs")
          else $index end)
  | .[0] as $a | .[1] as $b
  | (($b|keys) - ($a|keys)) as $added
  | {before: ($a|length), after: ($b|length),
     added: ($added|length), removed: ((($a|keys) - ($b|keys))|length),
     changed: ([$b|keys[] | select($a[.] and $a[.].sha256 != $b[.].sha256)]|length),
     guides: [$added[] | select(startswith("claude-code/desktop-ssh")) | $b[.].url]}'
```

## Maintainer check for next week

1. Choose two successful snapshots about seven days apart. Pin both commits,
   verify their `generated_at` times and compare the totals above with those
   from the three `manifest-diff.sh` sections for the same window.
2. Pick one task and review three relevant links on the original sites.
   Check the new snapshot's fetch status and verify any release claim against
   a dated source. Skip the issue if the comparison or the links cannot be verified.
3. Give the dates, totals, selection and omissions. Write an original question
   and one next step. Keep source text and generated reports out of Git.
