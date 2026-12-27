#!/usr/bin/env bash
# manifest-diff.sh — what changed in the docs, from the manifest's git history.
# Usage: manifest-diff.sh [--since 7d|24h|<git-date>] [--json]
#
# Compares the committed paths_manifest.json at the start of the window against
# the current one and reports Added / Changed / Removed pages.
#
# "Changed" is keyed off sha256 deltas between manifest revisions — NOT lastmod,
# because platform.claude.com pages carry no lastmod (76% of the corpus), so a
# lastmod-based diff would silently miss most content changes.
#
# Replaces the mirror-era `git log -- docs/` for the what's-new / changelog features.

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
CLONE_ROOT="${CLAUDE_DOCS_CLONE:-$(cd "$SCRIPT_DIR/../.." && pwd)}"
MANIFEST_REL="paths_manifest.json"

since="7d"
as_json=false
usage() { echo "usage: manifest-diff.sh [--since 7d|24h|<git-date>] [--json]" >&2; }
while [ $# -gt 0 ]; do
    case "$1" in
        --since)
            # NB: with $#=1, `shift 2` shifts nothing (no -e here) -> infinite loop.
            [ $# -ge 2 ] || { echo "error: --since requires a value" >&2; usage; exit 2; }
            since="$2"; shift 2 ;;
        --json)  as_json=true; shift ;;
        -*)      echo "error: unknown option: $1" >&2; usage; exit 2 ;;
        *)       since="$1"; shift ;;  # bare positional = since value
    esac
done

command -v jq >/dev/null 2>&1 || { echo "jq is required" >&2; exit 1; }
# GIT_DIR and the other repo-local variables point git at another repository.
# GIT_CONFIG_* (user config, such as a url.insteadOf mirror) stay, as in install.sh.
for var in $(git rev-parse --local-env-vars 2>/dev/null | grep -v '^GIT_CONFIG'); do
    unset "$var"
done
cd "$CLONE_ROOT" || { echo "clone root not found: $CLONE_ROOT" >&2; exit 1; }
[ -f "$MANIFEST_REL" ] || { echo "manifest not found: $CLONE_ROOT/$MANIFEST_REL" >&2; exit 1; }

unavailable() { echo "manifest comparison unavailable: $1" >&2; exit 1; }

# Without its own .git, git finds an enclosing repo (e.g. a dotfiles $HOME) and
# git fetch --unshallow below would mutate it; only the clone's own top level passes.
[ "$(git rev-parse --show-toplevel 2>/dev/null)" = "$(pwd -P)" ] \
    || unavailable "clone root is not a git repository ($CLONE_ROOT)"

# Translate 7d / 24h into a git date expression.
is_count() { case "$1" in ''|*[!0-9]*) return 1 ;; esac; return 0; }
git_since="$since"; checked=false
case "$since" in
    *d) is_count "${since%d}" && { git_since="${since%d} days ago"; checked=true; } ;;
    *h) is_count "${since%h}" && { git_since="${since%h} hours ago"; checked=true; } ;;
    [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]|[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9][T\ ]*) checked=true ;;
    *' ago')
        n="${since%% *}"; unit="${since#"$n" }"; unit="${unit% ago}"; unit="${unit%s}"
        if is_count "$n"; then
            case "$unit" in second|minute|hour|day|week|month|year) checked=true ;; esac
        fi ;;
esac
# git reads almost any text as some date ("-x" as now), so an unchecked value
# still runs but is named on stderr with the date git chose; stdout stays JSON.
if [ "$checked" = false ]; then
    max_age=$(git rev-parse --since="$git_since" 2>/dev/null | sed -n 's/^--max-age=//p')
    shown=$(printf '%s' "$since" | LC_ALL=C tr -c '[:print:]' '?' | cut -c1-40)
    read_as=$(jq -rn --arg t "${max_age:-}" '$t | tonumber? // empty | todate' 2>/dev/null)
    echo "warning: --since '$shown' is not 7d, 24h, YYYY-MM-DD or 'N days ago'; git read it as ${read_as:-an unknown date}" >&2
fi

# SessionStart uses a shallow clone. Ask for history only if this window needs it.
baseline() { git rev-list -1 --before="$git_since" HEAD -- "$MANIFEST_REL"; }
base_rev=$(baseline) || unavailable "cannot read Git history"
if [ -z "$base_rev" ] && [ "$(git rev-parse --is-shallow-repository)" = true ]; then
    git fetch --unshallow --quiet 2>/dev/null || git fetch --deepen 500 --quiet 2>/dev/null || true
    base_rev=$(baseline) || unavailable "cannot read Git history after fetch"
fi

# --slurpfile avoids putting an entire manifest in a command-line argument.
old_f=$(mktemp) || unavailable "cannot create a temporary file"
trap 'rm -f "$old_f"' EXIT

if [ -n "$base_rev" ]; then
    git show "$base_rev:$MANIFEST_REL" > "$old_f" || unavailable "cannot read the snapshot at $base_rev"
else
    # A complete history starting inside the window is a real empty baseline.
    [ "$(git rev-parse --is-shallow-repository)" = false ] ||
        unavailable "history is shallow. Reconnect and retry or use a shorter window."
    git cat-file -e "HEAD:$MANIFEST_REL" || unavailable "no committed snapshot"
    echo '{"pages":[]}' > "$old_f" || unavailable "cannot write the empty baseline"
fi

# Reject incomplete, legacy or conflicting input before counting changes. Pages
# whose first fetch failed legitimately have a null sha256 in the manifest.
diff_json=$(jq -en --slurpfile old "$old_f" --slurpfile new "$MANIFEST_REL" '
    def nonempty: type == "string" and length > 0;
    def valid_page:
        (.id | nonempty) and ((.sha256 | nonempty) or
            (has("sha256") and .sha256 == null and .fetch_status == "failed"));
    def by_id:
        if length != 1 or (.[0].pages | type) != "array" then error("expected one manifest with pages")
        else .[0].pages end
        | if all(.[]; valid_page) then . else error("invalid manifest page") end
        | INDEX(.id) as $index
        | if length != ($index | length) then error("duplicate manifest ID") else $index end;
    ($old | by_id) as $o
    | ($new | by_id) as $n
    | if ($n | length) == 0 then error("empty current manifest") else . end
    | {
        added:   [ $n | to_entries[] | select($o[.key] == null) | .value ],
        removed: [ $o | to_entries[] | select($n[.key] == null) | .value ],
        changed: [ $n | to_entries[] | select(($o[.key] != null) and ($o[.key].sha256 != .value.sha256)) | .value ]
      }
') || unavailable "check the baseline and current snapshots"

if [ "$as_json" = true ]; then
    printf '%s\n' "$diff_json"
    exit 0
fi

section() {
    local key="$1" label="$2"
    local n; n=$(printf '%s' "$diff_json" | jq -r --arg k "$key" '.[$k] | length')
    echo "=== $label ($n) ==="
    printf '%s' "$diff_json" | jq -r --arg k "$key" \
        '.[$k] | sort_by(.category, .id)[] | "[\(.category)] \(.title // .id)\n    \(.url)"'
    echo ""
}

echo "Documentation changes since $since (baseline: ${base_rev:-<none>})"
echo ""
section added "Added"
section changed "Changed"
section removed "Removed"
