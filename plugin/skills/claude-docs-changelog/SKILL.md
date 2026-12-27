---
name: claude-docs-changelog
description: >
  Generate a self-contained HTML changelog report showing recent documentation
  changes with interactive course generation buttons. Use this skill when the
  user asks for a docs changelog, documentation report, what changed recently,
  recent doc updates as a report, or runs `/docs --report`. Discovers changes
  via git history, categorizes them, summarizes what's new, and produces a
  stunning Obsidian & Amber themed HTML report where each entry has a
  "Create Course" button that copies the course command to clipboard.
---

# Documentation Changelog Report

Generate a self-contained HTML report showing recent documentation changes. The report groups changes by category, summarizes what's new or updated, and includes a "Create Course" button on each card so the user can instantly generate an interactive course for any topic that caught their eye.

## When to Trigger

- User says "docs changelog", "docs report", "what changed in the docs", "recent doc updates report"
- User runs `/docs --report`, `/docs changelog`, or `/docs --report <timeframe>`
- User asks for a visual summary of documentation changes

## The Process

### Phase 1: Discover Changes

**Find what changed, from the manifest's git history:**

```bash
set -o pipefail
~/.claude-code-docs/plugin/scripts/manifest-diff.sh --since '<timeframe>' --json | jq -r '
  to_entries as $kinds
  | [$kinds[] | .key as $kind | .value | group_by(.category)[]
     | {kind:$kind, category:.[0].category, total:length, pages:sort_by(.title,.id)[:5]}] as $groups
  | [range(5) as $i | $groups[] | .kind as $kind | .pages[$i] // empty
     | [$kind, .category, .filename, (.title // .id), .url]][:30] as $rows
  | ($kinds[] | ["total", .key, (.value | length)]),
    ($groups[] | . as $g
     | ([$rows[] | select(.[0] == $g.kind and .[1] == $g.category)] | length) as $listed
     | ["count", .kind, .category, .total, $listed, (.total - $listed)]),
    $rows[] | @tsv'
```

The raw `--json` output holds every field of every page and can run to hundreds of KB,
so it is narrowed before you read it.

**Default timeframe:** Last 7 days. Write the timeframe in single quotes, as the command
does, so the shell expands nothing in it, and write a `'` inside it as `'\''`. The user can
specify a different window:
- `/docs --report` → `--since 7d`
- `/docs --report 24h` → `--since 24h`
- `/docs --report 30d` → `--since 30d`
- `/docs --report 2026-03-20` → `--since 2026-03-20`

**Check the exit status first.** If the pipeline fails, show the error and stop.
For shallow history, suggest reconnecting and retrying or choosing a shorter window.
If the manifest is missing or damaged, restart Claude Code to refresh the local clone.
Never turn unavailable history into a report.

Label the report with the requested window and the local snapshot time from
`jq -r '.generated_at // "unknown"' ~/.claude-code-docs/paths_manifest.json`.
Flag an unknown or outdated snapshot. A seven-day request uses a cutoff seven days
before the run, even if the local copy is older.

**Read the tab-separated output** in order.

- `total` gives the kind and its full count. Only three zero totals after a successful
  run indicate no changes. In that case suggest a wider window.
- `count` gives kind, category, total, listed and omitted. Copy all three numbers
  for every group, including those with zero listed. Use the full totals for stats.
- Each remaining row gives kind, category, filename, title and URL. The sample takes
  one entry per group per round, up to five per group and 30 overall. Use these rows
  for the cards. Map categories via `../claude-docs/manifest-reference.md`.

### Phase 2: Review the sampled pages

For `added` and `changed` entries, read the current page. Print the cache path with
`printf '%s\n' "${CLAUDE_DOCS_CACHE_DIR:-$HOME/.claude-code-docs/cache}"` and Read
`<that path>/<filename>`. For a missing page, run
`~/.claude-code-docs/plugin/scripts/fetch-docs.sh get '<filename>'` first. If the
page is unavailable, keep the link and mark it unread. Do not guess its contents.

- `added` means the page entered the index. Describe what it covers today.
- `changed` means the recorded sha256 differs. Give a practical question the
  current page can answer. Only claim a specific change when a dated source
  documents it within this window. Cite that source. This repository stores
  no page text for historical comparisons.
- `removed` means the entry left the index. Use the old title and category.
  Avoid inferring a product removal or directing the user to a missing page.

Summarize each reviewed page in one or two sentences and offer a useful next
step. For example, after `/docs --report 7d` a reader exploring remote work
could try `/docs --course desktop ssh`.

### Phase 3: Generate the HTML Report

Generate a single self-contained HTML file using the **Obsidian & Amber** design system. Save to:

```bash
mkdir -p ~/.claude-code-docs/courses
```

Name the file: `~/.claude-code-docs/courses/changelog-<date>.html` (e.g., `changelog-2026-03-28.html`)

**HTML structure:**

```
├── Header (title, date range, sync status badge)
├── Stats bar (count per category with colored numbers)
├── Highlights from the reviewed sample
├── Section per category
│   ├── Section heading (icon, label, total, listed, omitted)
│   └── Cards per changed doc
│       ├── Title + tag (Added to index/Hash changed/Left index)
│       ├── Summary paragraph
│       ├── Practical follow-up question
│       ├── Source link → official docs URL
│       └── "Create Course" button
└── Footer (generated from, doc count, date)
```

**Design rules (Obsidian & Amber):**

Use these exact CSS variables from the course design system:

```css
:root {
  --bg: #0D0D16;
  --surface: #161624;
  --surface-hover: #1C1A28;
  --border: #2A2840;
  --text: #E8E0D4;
  --text-muted: #5C5852;
  --accent: #F0A050;
  --accent-dim: rgba(240, 160, 80, 0.08);
  --blue: #60A0E0;
  --blue-dim: rgba(96, 160, 224, 0.08);
  --green: #50C8A0;
  --green-dim: rgba(80, 200, 160, 0.08);
  --purple: #C080E0;
  --purple-dim: rgba(192, 128, 224, 0.08);
  --red: #F06060;
  --red-dim: rgba(240, 96, 96, 0.06);
  --radius: 10px;
}
```

**Typography:** Use the same fonts as the course skill:
```html
<link href="https://fonts.googleapis.com/css2?family=Instrument+Serif:ital@0;1&family=Outfit:wght@300;400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
```
- `Instrument Serif` for h1/h2 headings
- `Outfit` for body text
- `JetBrains Mono` for code and badges

**Include the grain overlay** (same as course design system):
```css
body::after {
  content: '';
  position: fixed; top: 0; left: 0;
  width: 100%; height: 100%;
  pointer-events: none; z-index: 9999; opacity: 0.035;
  background-image: url("data:image/svg+xml,...");  /* same noise SVG */
}
```

**Card styling:**
- Background: `--surface` with `--border` border
- Hover: border shifts to `--accent` muted, subtle glow
- Inner shadow highlight: `inset 0 1px 0 rgba(255,255,255,0.04)`

**Tags:**
- `Added to index` → green badge (`--green-dim` bg, `--green` text)
- `Hash changed` → blue badge (`--blue-dim` bg, `--blue` text)
- `Left index` → red badge (`--red-dim` bg, `--red` text)
- `Beta` → purple badge (`--purple-dim` bg, `--purple` text)

**Category icons:**
- CLI: `>_` (terminal prompt)
- SDK: `{}` (code braces)
- API: `⟡` (diamond)
- Platform: `◈` (nested diamond)
- Prompt Library: `✎` (pen)
- Other: `●` (dot)

### The "Create Course" Button

Each card gets a button in its footer area that lets the user generate a course for that topic.

**Button behavior (JavaScript):**
1. On click, copy the command `/docs --course <topic>` to the clipboard
2. Show a toast notification: "Copied! Paste in Claude Code to generate a course."
3. The toast auto-dismisses after 3 seconds

**Button HTML pattern:**
```html
<button class="course-btn" data-topic="hooks" onclick="copyCourseCmd(this)">
  <span class="course-btn-icon">▶</span>
  Create Course
</button>
```

**Button CSS:**
```css
.course-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 14px;
  border-radius: 999px;
  border: 1px solid var(--accent);
  background: var(--accent-dim);
  color: var(--accent);
  font-family: 'Outfit', sans-serif;
  font-size: 0.78rem;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.2s;
}
.course-btn:hover {
  background: var(--accent);
  color: var(--bg);
  box-shadow: 0 0 20px rgba(240, 160, 80, 0.25);
}
.course-btn-icon {
  font-size: 0.65rem;
}
```

**Toast notification:**
```css
.toast {
  position: fixed;
  bottom: 2rem;
  left: 50%;
  transform: translateX(-50%) translateY(20px);
  background: var(--surface);
  border: 1px solid var(--accent);
  color: var(--accent);
  padding: 0.75rem 1.5rem;
  border-radius: var(--radius);
  font-family: 'Outfit', sans-serif;
  font-size: 0.88rem;
  font-weight: 500;
  box-shadow: 0 8px 32px rgba(0,0,8,0.5), 0 0 20px rgba(240,160,80,0.15);
  opacity: 0;
  transition: opacity 0.3s, transform 0.3s;
  z-index: 10000;
}
.toast.show {
  opacity: 1;
  transform: translateX(-50%) translateY(0);
}
```

**JavaScript:**
```javascript
function copyCourseCmd(btn) {
  const topic = btn.dataset.topic;
  const cmd = '/docs --course ' + topic;
  navigator.clipboard.writeText(cmd).then(() => {
    showToast('Copied! Paste in Claude Code: ' + cmd);
  }).catch(() => {
    // Fallback for older browsers
    const ta = document.createElement('textarea');
    ta.value = cmd; document.body.appendChild(ta);
    ta.select(); document.execCommand('copy');
    document.body.removeChild(ta);
    showToast('Copied! Paste in Claude Code: ' + cmd);
  });
}

function showToast(msg) {
  let toast = document.getElementById('toast');
  if (!toast) {
    toast = document.createElement('div');
    toast.id = 'toast';
    toast.className = 'toast';
    document.body.appendChild(toast);
  }
  toast.textContent = msg;
  toast.classList.add('show');
  clearTimeout(toast._timeout);
  toast._timeout = setTimeout(() => toast.classList.remove('show'), 3000);
}
```

### Phase 4: Open and Present

After generating the HTML:
1. Open it in the browser
2. Tell the user where it's saved: `~/.claude-code-docs/courses/changelog-<date>.html`
3. Summarize the key findings: "Found X changes across Y categories in the last Z days."
4. Mention they can click "Create Course" on any card to copy the course generation command

## URL Generation

Each page row from Phase 1 already includes the exact `url` — use it directly.
(If you need a URL for a filename not in the diff output, look it up:
`jq -r --arg f '<filename>' '.pages[] | select(.filename == $f) | .url' ~/.claude-code-docs/paths_manifest.json`.)

## Topic Extraction for Course Buttons

The `data-topic` attribute on each course button should be the human-readable topic name extracted from the filename:
- `claude-code__hooks.md` → `hooks`
- `claude-code__hooks-guide.md` → `hooks guide`
- `docs__en__agent-sdk__python.md` → `Agent SDK Python`
- `docs__en__build-with-claude__prompt-caching.md` → `prompt caching`
- `docs__en__agents-and-tools__tool-use__overview.md` → `tool use`

Strip the category prefix, replace `__` and `-` with spaces, and capitalize naturally.
