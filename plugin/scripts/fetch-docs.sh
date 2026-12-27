#!/usr/bin/env bash
# fetch-docs.sh — client-side documentation fetcher (v2).
#
# The repo commits only metadata (paths_manifest.json + search_index.json). This
# script fetches the actual .md pages directly from Anthropic's servers into a
# local cache, on demand or in bulk. No Python required — bash + curl + jq.
#
# Subcommands:
#   sync [--background]   Fetch every page that is pending: missing, damaged, changed in
#                         the manifest, differing from a newer manifest, or newer in
#                         code.claude.com's sitemap. Parallel, retry-once.
#                         --background forks and returns immediately.
#   get <filename|id>     Fetch a single page on demand (used on cache miss).
#   status                Print cached / pending / stale counts; stale counts the cached
#                         pages that differ from the manifest.
#   prune                 Delete cached files and sidecars no longer in the manifest.
#
# Layout (resolved relative to this script's clone, overridable by env):
#   manifest : $CLAUDE_DOCS_MANIFEST      (default <clone>/paths_manifest.json)
#   cache    : $CLAUDE_DOCS_CACHE_DIR     (default <clone>/cache)
#   sidecars : <cache>/.meta/<filename>.json  {manifest_sha256, content_sha256,
#              manifest_generated_at, sitemap_lastmod, fetched_at, stale_manifest,
#              redirected_sha256 (set only after upstream redirected the URL)}
#   sitemap  : <cache>/.code-sitemap.tsv (url, lastmod) and .code-sitemap.stamp (last check)
#
# Cache filenames match the manifest's flattened convention (claude-code__hooks.md),
# so the search skills' globs work unchanged.

set -uo pipefail
trap '' PIPE

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
CLONE_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
SELF="$SCRIPT_DIR/fetch-docs.sh"

MANIFEST="${CLAUDE_DOCS_MANIFEST:-$CLONE_ROOT/paths_manifest.json}"
CACHE_DIR="${CLAUDE_DOCS_CACHE_DIR:-$CLONE_ROOT/cache}"
META_DIR="$CACHE_DIR/.meta"
PARALLEL="${CLAUDE_DOCS_PARALLEL:-8}"
# Sanitize: non-numeric or empty -> default; 0 would stall the job pool -> floor at 1.
case "$PARALLEL" in ''|*[!0-9]*) PARALLEL=8 ;; esac
[ "$PARALLEL" -ge 1 ] || PARALLEL=1

# Only these hosts may be requested. Checked per-URL before every fetch.
ALLOWED_HOSTS="code.claude.com platform.claude.com raw.githubusercontent.com"

SITEMAP_URL="https://code.claude.com/docs/sitemap.xml"
SITEMAP_TABLE="$CACHE_DIR/.code-sitemap.tsv"
SITEMAP_STAMP="$CACHE_DIR/.code-sitemap.stamp"
TAB=$(printf '\t')
FETCH_META=""

# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

die() { echo "fetch-docs: $*" >&2; exit 1; }

have_jq() { command -v jq >/dev/null 2>&1; }

# Guard used by every subcommand: jq present, manifest exists, parses to a JSON
# object AND has a `.pages` array. A truncated/empty/whitespace/wrong-shape (e.g. a
# legacy v1 {categories,metadata}) manifest must fail loudly here, not read as
# "0 pages / up to date" downstream. NB: `jq -e .` is NOT enough — jq 1.6 exits 0 on
# empty/whitespace input; the type tests reject those (and the v1 shape) while still
# accepting an empty {"pages":[]}.
require_manifest() {
    have_jq || die "jq is required"
    [ -f "$MANIFEST" ] || die "manifest not found: $MANIFEST"
    [ "$(jq -rs '
        if length == 1 and (.[0] | type) == "object" and (.[0].pages | type) == "array"
           and all(.[0].pages[];
               type == "object"
               and (.filename | type == "string" and length > 0)
               and ((.md_url == null) or (.md_url | type == "string"))
               and ((.sha256 == null) or (.sha256 | type == "string")))
        then "ok" else "bad" end
    ' "$MANIFEST" 2>/dev/null)" = "ok" ] || die "manifest is invalid or has malformed .pages entries: $MANIFEST"
}

valid_filename() {
    case "$1" in
        ""|.*|-*|*/*|*..*|*\\*|*[[:space:][:cntrl:]]*) return 1 ;;
        *) return 0 ;;
    esac
}

url_host() { printf '%s' "$1" | sed -E 's#^https?://([^/]+).*#\1#'; }

host_allowed() {
    local candidate="$1" h
    [ -n "$candidate" ] || return 1
    case "$candidate" in
        *[[:space:][:cntrl:]]*) return 1 ;;
    esac
    for h in $ALLOWED_HOSTS; do
        [ "$candidate" = "$h" ] && return 0
    done
    return 1
}

is_positive_pid() {
    case "$1" in
        ''|0*|*[!0-9]*) return 1 ;;
        *) return 0 ;;
    esac
}

sha256_of() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | awk '{print $1}'
    else
        shasum -a 256 "$1" | awk '{print $1}'
    fi
}

ensure_dirs() { mkdir -p "$CACHE_DIR" "$META_DIR" 2>/dev/null; }

# A read-only cache must be reported as such, not as "offline" or as a running sync.
cache_writable() { ensure_dirs && [ -w "$CACHE_DIR" ] && [ -w "$META_DIR" ]; }

# --------------------------------------------------------------------------
# sync lock (issue #28)
# --------------------------------------------------------------------------
# One sync per cache, whichever the caller (SessionStart hook, direct CLI,
# --background child): mkdir is the atomic gate, the owner's PID lives in
# $LOCK_DIR/pid, and a running sync heartbeats the lock mtime per fetched page.
# Reaping is evidence-based, never blind-mtime — the old hook-side 30-minute
# reaper could steal the lock from a legitimately slow first sync, and its
# unconditional EXIT trap then removed the successor's lock, cascading.
# Assumes a local filesystem on a single host: mkdir atomicity and kill -0
# PID checks are not meaningful across NFS/shared caches.
LOCK_DIR="$CACHE_DIR/.sync.lock"
SYNC_LOCK_HELD=0

release_sync_lock() {
    [ "$SYNC_LOCK_HELD" = 1 ] || return 0
    # Remove only a lock we still own: if a reaper replaced it, rmdir'ing the
    # successor's lock here is exactly the #28 cascade. The cat->rm gap is a
    # benign TOCTOU: worst case a reaper moved the dir aside between the two
    # and the rm removes nothing.
    if [ "$(cat "$LOCK_DIR/pid" 2>/dev/null)" = "$$" ]; then
        rm -rf "$LOCK_DIR"
    fi
}

# True when $1 exists (or is a symlink) and its mtime is strictly older than $2 minutes.
# Uses stat(1) (lstat) instead of `find "$path" -maxdepth 0 -mmin`, because BSD find
# fails with EACCES and prints nothing when "$path" is an unreadable (000) directory.
path_older_than_mins() {
    local path="$1" mins="$2" mtime now
    mtime=$(stat -c %Y -- "$path" 2>/dev/null || stat -f %m -- "$path" 2>/dev/null) || return 1
    case "$mtime" in ''|*[!0-9]*) return 1 ;; esac
    now=$(date +%s)
    [ "$((now - mtime))" -gt "$((mins * 60))" ]
}

# 0 = acquired (release trap installed); 1 = another sync owns the cache;
# 2 = backout, ownership could not be recorded (disk full?) — an error the
# caller must not report as contention; 3 = the cache directory is not
# writable, also an error.
acquire_sync_lock() {
    local attempts=0 pid
    while [ "$attempts" -lt 10 ]; do  # spin cap: livelock insurance, never hit in practice
        attempts=$((attempts + 1))
        if mkdir "$LOCK_DIR" 2>/dev/null; then
            if ! { echo "$$" > "$LOCK_DIR/pid"; } 2>/dev/null; then
                # Ownership not recorded (disk full?): a pidless lock can
                # never pass release's cat-guard and invites a live-owner
                # reap after a minute — back out. Distinct rc: this is an
                # error, not contention, and the caller must not report it
                # as "another sync is already running". rmdir first: BSD
                # rm -rf refuses an unreadable (e.g. umask-created 000) dir,
                # while rmdir needs only parent perms; chmod is the belt for
                # the non-empty ENOSPC case.
                rmdir "$LOCK_DIR" 2>/dev/null \
                    || { chmod -R u+rwx "$LOCK_DIR" 2>/dev/null; rm -rf "$LOCK_DIR"; }
                return 2
            fi
            SYNC_LOCK_HELD=1
            # EXIT only, deliberately: a signal death that skips the trap
            # leaves a dead-PID lock, which the evidence-based reap clears.
            trap release_sync_lock EXIT
            return 0
        fi
        pid=$(cat "$LOCK_DIR/pid" 2>/dev/null)
        # Lock vanished between the failed mkdir and the read (owner released,
        # or a contender's reap landed): retry the mkdir — returning 1 here
        # would skip the sync on a false "already running". Check -L alongside
        # -e so a dangling symlink at the lock path falls through to the mv reap
        # instead of spinning forever, and a plain FILE also reaches the reap.
        # With no lock in the way, an unwritable cache is why mkdir failed.
        [ -e "$LOCK_DIR" ] || [ -L "$LOCK_DIR" ] || [ -w "$CACHE_DIR" ] || return 3
        [ -e "$LOCK_DIR" ] || [ -L "$LOCK_DIR" ] || continue
        if [ -L "$LOCK_DIR" ]; then
            :  # acquire_sync_lock never creates a symlink; reap it via mv below.
        elif is_positive_pid "$pid" && kill -0 "$pid" 2>/dev/null; then
            # Live owner wins — unless the lock mtime is ancient: a running
            # sync heartbeats per fetched page (each bounded by curl
            # --max-time, far under 30 min), so 30+ idle minutes means the
            # PID was recycled by an unrelated process (kill -0 lies alive).
            if ! path_older_than_mins "$LOCK_DIR" 30; then
                [ -e "$LOCK_DIR" ] || [ -L "$LOCK_DIR" ] || continue  # vanished mid-check
                return 1
            fi
        elif [ -z "$pid" ]; then
            # Pidless: the owner may be inside its mkdir->pid-write window.
            # Fresh (<1 min) = treat as live; older = crashed mid-acquire.
            if ! path_older_than_mins "$LOCK_DIR" 1; then
                [ -e "$LOCK_DIR" ] || [ -L "$LOCK_DIR" ] || continue  # vanished mid-check
                return 1
            fi
        fi
        # Stale by evidence (dead/invalid PID, symlink, recycled-PID backstop, or old pidless).
        # Reap via rename: only one contender wins the mv, losers loop and
        # re-evaluate the fresh lock. Known ceiling: the read->mv gap is a
        # microsecond TOCTOU; worst case is one duplicate sync writing
        # atomically to the same cache, not corruption or lock loss.
        if mv "$LOCK_DIR" "$LOCK_DIR.reap.$$" 2>/dev/null; then
            # Never chmod -R through a symlink; otherwise keep the BSD-rm
            # rmdir-first + chmod fallback for unreadable dirs.
            if [ -L "$LOCK_DIR.reap.$$" ]; then
                rm -f "$LOCK_DIR.reap.$$"
            else
                rmdir "$LOCK_DIR.reap.$$" 2>/dev/null \
                    || { chmod -R u+rwx "$LOCK_DIR.reap.$$" 2>/dev/null; rm -rf "$LOCK_DIR.reap.$$"; }
            fi
        fi
        # Brief backoff so multi-contender reaping isn't a tight CPU spin
        # (fractional sleep is non-POSIX; fall back to a whole second).
        sleep 0.1 2>/dev/null || sleep 1
    done
    # Spin-cap exhausted: reported as contention (rc 1) deliberately — ten
    # failed rounds means someone keeps holding/recreating the lock, and
    # the next sync attempt retries from scratch anyway. A stale lock we could
    # not reap because the cache is read-only is not contention.
    [ -w "$CACHE_DIR" ] || return 3
    return 1
}

# Fetch a URL to a file, retrying once. Returns curl's exit status; 47 (a redirect,
# refused by --max-redirs 0) and 23 (a local write error) skip the retry. FETCH_META
# gets the successful call's "<http_code>\t<content_type>".
fetch_url() {
    local url="$1" out="$2" rc
    FETCH_META=$(curl -fsSLg --proto '=https' --proto-redir '=https' --max-redirs 0 --max-time 30 \
        -w '%{http_code}\t%{content_type}' -o "$out" -- "$url" 2>/dev/null) && return 0
    rc=$?
    case "$rc" in 23|47) return "$rc" ;; esac
    sleep 1
    FETCH_META=$(curl -fsSLg --proto '=https' --proto-redir '=https' --max-redirs 0 --max-time 30 \
        -w '%{http_code}\t%{content_type}' -o "$out" -- "$url" 2>/dev/null) && return 0
    return $?
}

# Timestamp characters only: these values come from the manifest or a remote sitemap
# and end up in printf-built JSON and in TSV rows.
ts_chars() { printf '%s' "$1" | LC_ALL=C tr -cd '0-9A-Za-z:.+-'; }

# The manifest's generated_at, cut like plan_pages cuts it. sync exports it for its workers.
manifest_gen() {
    if [ -n "${FETCH_DOCS_GEN+set}" ]; then
        ts_chars "$FETCH_DOCS_GEN"
    else
        ts_chars "$(jq -r '.generated_at // "" | tostring' "$MANIFEST" 2>/dev/null)"
    fi
}

# The sidecar records the manifest entry and generation a download was saved against, apart
# from its content hash, so plan_pages can tell a differing page from an outdated or damaged one.
# Args: filename, manifest_sha, content_sha, generated_at, sitemap_lastmod, stale (true|false).
write_sidecar() {
    local filename="$1" manifest_sha="$2" content_sha="$3" gen="$4" lastmod="$5" stale="$6"
    # Atomic like the content write: temp file in the same dir, then rename.
    # Build JSON with jq so arbitrary manifest sha256 values cannot corrupt JSON.
    local tmp="$META_DIR/.tmp.$filename.json.$$" now stale_json="false"
    now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
    [ "$stale" = "true" ] && stale_json="true"
    { jq -cn \
        --arg msha "$manifest_sha" \
        --arg csha "$content_sha" \
        --arg gen "$gen" \
        --arg lastmod "$lastmod" \
        --arg now "$now" \
        --argjson stale "$stale_json" \
        '{manifest_sha256:$msha,content_sha256:$csha,manifest_generated_at:$gen,sitemap_lastmod:$lastmod,fetched_at:$now,stale_manifest:$stale}' \
        > "$tmp"; } 2>/dev/null \
        && [ -s "$tmp" ] \
        && mv -f "$tmp" "$META_DIR/$filename.json" 2>/dev/null && return 0
    rm -f "$tmp" 2>/dev/null
    return 1
}

# Record that upstream redirected <filename> while the manifest said <sha>,
# keeping the rest of the sidecar and any cached copy as they were.
mark_redirected() {
    local filename="$1" sha="$2" meta="$META_DIR/$1.json"
    local tmp="$META_DIR/.tmp.$filename.json.$$"
    # jq exits 0 with no output on an empty sidecar, so an empty result also gets the new record.
    if ! { [ -f "$meta" ] && { jq -c --arg s "$sha" 'if type == "object" then . + {redirected_sha256: $s} else error("not object") end' "$meta" > "$tmp"; } 2>/dev/null \
        && [ -s "$tmp" ]; }; then
        { jq -cn --arg s "$sha" \
            '{manifest_sha256:"",content_sha256:"",fetched_at:"",stale_manifest:false,redirected_sha256:$s}' \
            > "$tmp"; } 2>/dev/null && [ -s "$tmp" ] || { rm -f "$tmp" 2>/dev/null; return 1; }
    fi
    mv -f "$tmp" "$meta" 2>/dev/null || { rm -f "$tmp" 2>/dev/null; return 1; }
}

# "<sha256>  ./<name>" for every file in the cache dir, from one hashing process. No name
# filter: a manifest filename need not end in .md, and sync fetches an unhashed page every time.
# Uses POSIX find -exec ... + so an empty cache runs the hasher 0 times on both GNU and BSD
# (GNU xargs -0 without -r would otherwise invoke sha256sum on /dev/null as "-").
hash_cached_pages() {
    [ -d "$CACHE_DIR" ] || return 0
    local hasher="sha256sum"
    command -v sha256sum >/dev/null 2>&1 || hasher="shasum -a 256"
    # shellcheck disable=SC2086  # $hasher is a command plus its flags
    (cd "$CACHE_DIR" && find . -maxdepth 1 -type f -exec $hasher {} +) 2>/dev/null
}

# "./<name>\t<manifest_sha256>\t<content_sha256>\t<redirected_sha256>\t<manifest_generated_at>
# \t<sitemap_lastmod>" per sidecar, from one jq; a corrupt sidecar yields empty fields.
sidecar_rows() {
    [ -d "$META_DIR" ] || return 0
    # awk tags each line with its file, as jq -R would join a sidecar cut off mid-line to the next
    # file's first line. Paths stay relative: a tab in the cache path would split the first field.
    # shellcheck disable=SC2016  # $0 belongs to the awk program
    (cd "$META_DIR" >/dev/null && find . -maxdepth 1 -type f -name '*.json' \
        -exec awk '{ print FILENAME "\t" $0 }' {} +) 2>/dev/null \
        | jq -R -r 'split("\t") as $f | ($f[1:] | join("\t") | fromjson? // null)
            | (if type == "object" then . else null end) as $m
            | [$f[0], ($m.manifest_sha256 // "" | tostring),
               ($m.content_sha256 // "" | tostring), ($m.redirected_sha256 // "" | tostring),
               ($m.manifest_generated_at // "" | tostring | gsub("[^0-9A-Za-z:.+-]"; "")),
               ($m.sitemap_lastmod // "" | tostring | gsub("[^0-9A-Za-z:.+-]"; ""))] | @tsv' 2>/dev/null
}

# One line per manifest page that has a sha256:
# "<state>\t<filename>\t<md_url>\t<sha256>\t<sitemap lastmod of its url, or empty>".
#   match    the file hashes to the manifest sha256 and its sidecar records that hash
#   adopt    the same, but the sidecar is missing, unreadable or records another hash
#   differs  the file still has the hash its sidecar recorded, not the manifest's, and
#            was saved against this manifest entry and this manifest's generated_at
#   gone     upstream redirected the URL on our last try against this sha256,
#            and the manifest entry is not "ok" either (CI could not fetch it
#            and carried it forward), so sync waits for the entry to change
#   pending:missing|damaged|changed|recheck|probe  sync fetches it; probe means the
#            sitemap lastmod sorts after the manifest's and is not the one already recorded
plan_pages() {
    {
        hash_cached_pages | awk '{ print "H\t" $0 }'
        sidecar_rows | awk '{ print "M\t" $0 }'
        [ -f "$SITEMAP_TABLE" ] && awk -F '\t' 'NF == 2 { print "L\t" $1 "\t" $2 }' "$SITEMAP_TABLE"
        jq -r '(["G", (.generated_at // "" | tostring | gsub("[^0-9A-Za-z:.+-]"; ""))] | @tsv),
            (.pages[] | select(.sha256 != null)
            | ["P", .filename, .md_url, .sha256, (.fetch_status // "ok"), (.url // ""),
               (.lastmod // "" | tostring | gsub("[^0-9A-Za-z:.+-]"; ""))] | @tsv)' "$MANIFEST"
    } | LC_ALL=C awk -F '\t' '
        # Every value is forced to a string, so all comparisons below are byte order:
        # two all-digit values would otherwise compare as numbers.
        $1 == "H" { n = substr($2, 67); sub(/^\.\//, "", n); hash[n] = substr($2, 1, 64); next }
        $1 == "M" { n = $2; sub(/.*\//, "", n); sub(/\.json$/, "", n)
                    msha[n] = $3 ""; csha[n] = $4 ""; rsha[n] = $5 ""; mgen[n] = $6 ""; seen[n] = $7 ""; next }
        $1 == "L" { v = $3 ""; gsub(/[^0-9A-Za-z:.+-]/, "", v); live[$2] = v; next }
        $1 == "G" { gen = $2 ""; next }
        $1 == "P" {
            f = $2; e = $4 ""; mlm = $7 ""; lm = (($6 in live) ? live[$6] : "")
            have = (f in hash)
            intact = have && (f in csha) && csha[f] != "" && hash[f] == csha[f]
            if (have && hash[f] == e) s = ((f in csha) && csha[f] == hash[f] && msha[f] == e) ? "match" : "adopt"
            else if (intact && msha[f] == e && mgen[f] == gen) s = "differs"
            else if ((f in rsha) && rsha[f] == e && $5 != "ok") s = "gone"
            else if (!have) s = "pending:missing"
            else if (!intact) s = "pending:damaged"
            else if (msha[f] != e) s = "pending:changed"
            else s = "pending:recheck"
            if ((s == "match" || s == "adopt" || s == "differs") && lm != "" && lm > mlm && lm != (seen[f] ""))
                s = "pending:probe"
            print s "\t" f "\t" $3 "\t" e "\t" lm
        }'
}

# Prints why a download that differs from the manifest must not replace a cached page and
# returns 0, or returns 1. Args: file, HTTP status, Content-Type. CI applies the same body
# rules (scripts/fetcher/content.py body_problem) before a sha256 enters the manifest.
download_problem() {
    local file="$1" code="$2" ctype nonblank top lead h1
    ctype=$(printf '%s' "$3" | LC_ALL=C tr 'A-Z' 'a-z')
    [ "$code" = 200 ] || { echo "upstream answered HTTP $code"; return 0; }
    case "$ctype" in
        *html*|*xml*|*json*|*zip*|*pdf*|image/*|audio/*|video/*|font/*)
            echo "upstream sent $(printf '%s' "$3" | LC_ALL=C tr -d '\000-\037\177')"; return 0 ;;
    esac
    nonblank=$(LC_ALL=C tr -d ' \t\r\n\f\v' < "$file" | wc -c | tr -d ' ')
    [ "$nonblank" -ge 50 ] || { echo "the body is empty or nearly empty"; return 0; }
    [ "$(od -An -tx1 -N 2 "$file" | tr -d ' \n')" != 1f8b ] || { echo "the body is compressed"; return 0; }
    # NUL becomes \001 here: a command substitution would drop it, and CI keeps it.
    top=$(head -c 512 "$file" | LC_ALL=C tr '\000A-Z' '\001a-z')
    # Matched anywhere, so text or a tag before the document does not hide it.
    case "$top" in
        *'<html'*|*'<!doctype'*) echo "the body is an HTML or XML document"; return 0 ;;
    esac
    lead=$(head -c 512 "$file" | LC_ALL=C tr -d ' \t\r\n\f\v\357\273\277' | LC_ALL=C tr '\000A-Z' '\001a-z')
    # Leading HTML comments are skipped, so a page that opens with one is still caught.
    while [ "${lead#<!--}" != "$lead" ] && [ "${lead#*-->}" != "$lead" ]; do
        lead=${lead#*-->}
    done
    # '<!' also catches a comment still open at byte 512, and a doctype cut off there.
    case "$lead" in
        '<!'*|'<?xml'*|'<html'*|'<head'*|'<body'*) echo "the body is an HTML or XML document"; return 0 ;;
    esac
    h1=$(LC_ALL=C grep -a -m1 '^# ' "$file" | LC_ALL=C tr -d '\r' | LC_ALL=C tr '\000A-Z' '\001a-z' \
        | LC_ALL=C sed 's/[[:space:]]*$//')
    [ "$h1" != '# page not found' ] || { echo "the body is the Page Not Found page"; return 0; }
    if [ "$nonblank" -lt 300 ] && ! LC_ALL=C grep -aqE '^#{1,6}[ 	]' "$file" \
        && LC_ALL=C grep -aqiE 'page not found|404 not found|not found|temporarily unavailable|under maintenance' "$file"; then
        echo "the body is an error message"; return 0
    fi
    return 1
}

# "url\tlastmod" for each code.claude.com/docs/en/ page in a sitemap, lastmod cut like
# ts_chars. Args: sitemap file, output file.
parse_sitemap() {
    LC_ALL=C grep -o -E '<loc>[^<]*</loc>|<lastmod>[^<]*</lastmod>' "$1" | LC_ALL=C awk '
        /^<loc>/ { sub(/^<loc>/, ""); sub(/<\/loc>$/, ""); loc = $0; next }
        /^<lastmod>/ { sub(/^<lastmod>/, ""); sub(/<\/lastmod>$/, ""); gsub(/[^0-9A-Za-z:.+-]/, "")
                       if (loc ~ /^https:\/\/code\.claude\.com\/docs\/en\/[^ \t]+$/ && $0 != "") print loc "\t" $0
                       loc = "" }' > "$2"
}

# Refresh $SITEMAP_TABLE from code.claude.com's sitemap, at most once every
# $CLAUDE_DOCS_SITEMAP_MINUTES minutes (default 10; 0 turns it off), inside the sync lock.
# A failed check keeps the previous table and still waits the full interval.
probe_code_sitemap() {
    local minutes="${CLAUDE_DOCS_SITEMAP_MINUTES:-10}" page meta code ctype
    case "$minutes" in ''|*[!0-9]*) minutes=10 ;; esac
    [ "$minutes" -gt 0 ] 2>/dev/null || return 0
    # sync-docs.sh rescues a parked cache over one that holds only .meta/ and .sync.lock/,
    # so no stamp before the first page; that sync downloads every page anyway.
    for page in "$CACHE_DIR"/*.md; do [ -e "$page" ] || return 0; break; done
    [ -z "$(find "$SITEMAP_STAMP" -maxdepth 0 -mmin -"$minutes" 2>/dev/null)" ] || return 0
    touch "$SITEMAP_STAMP" 2>/dev/null || return 0
    local xml="$LOCK_DIR/sitemap.xml" rows="$LOCK_DIR/sitemap.tsv"
    if meta=$(curl -fsSg --compressed --proto '=https' --max-redirs 0 --max-time 15 \
            -w '%{http_code}\t%{content_type}' -o "$xml" -- "$SITEMAP_URL" 2>/dev/null); then
        code=${meta%%"$TAB"*}
        ctype=$(printf '%s' "${meta#*"$TAB"}" | LC_ALL=C tr 'A-Z' 'a-z')
        case "$code:$ctype" in
            200:*xml*)
                if LC_ALL=C grep -q '<urlset' "$xml" 2>/dev/null && parse_sitemap "$xml" "$rows" \
                    && [ "$(wc -l < "$rows" | tr -d ' ')" -ge 100 ]; then
                    mv -f "$rows" "$SITEMAP_TABLE" 2>/dev/null
                fi ;;
        esac
    fi
    rm -f "$xml" "$rows"
    return 0
}

# Core single-page fetch. Args: filename, md_url, expected_sha ("" or "null" to skip the
# comparison), sitemap lastmod known for the page ("" when none).
# Returns 0 saved (or already cached), 1 refused by a guard below, 3 no response (offline?),
# 4 upstream redirected the URL, 5 could not write to the cache,
# 6 upstream answered with an HTTP error, 7 the download failed the download checks,
# 8 upstream still serves the cached copy after the manifest entry moved on.
fetch_one() {
    local filename="$1" md_url="$2" expected="$3" live="${4:-}"
    # Filename comes from the manifest and is used to build cache/sidecar paths.
    # Reject anything that could escape the cache dir, collide with internal
    # dotfiles (.meta, .sync.lock, .code-sitemap.*), inject CLI options (leading
    # -), or break TSV/hasher output (\, whitespace, control characters).
    if ! valid_filename "$filename"; then
        echo "fetch-docs: refusing invalid filename '$filename'" >&2
        return 1
    fi
    # https-only: reject any non-https scheme before touching the network (defense in depth beside the host allowlist)
    case "$md_url" in
        https://*) ;;
        *) echo "fetch-docs: refusing non-https URL for $filename" >&2; return 1 ;;
    esac
    local host; host=$(url_host "$md_url")
    if ! host_allowed "$host"; then
        echo "fetch-docs: refusing disallowed host '$host' for $filename" >&2
        return 1
    fi
    # raw.githubusercontent.com is multi-tenant, and a prefix glob is bypassable: curl
    # squashes ../ dot-segments before sending, so ".../claude-code/../../attacker/x"
    # passes a prefix check yet fetches a third-party repo. The client fetches exactly
    # ONE file from this host (the anthropics changelog) — match it exactly.
    if [ "$host" = "raw.githubusercontent.com" ] \
        && [ "$md_url" != "https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md" ]; then
        echo "fetch-docs: refusing non-changelog raw.githubusercontent.com URL for $filename" >&2
        return 1
    fi
    if ! cache_writable; then
        echo "fetch-docs: cannot write to the cache directory $CACHE_DIR (read-only?), so $filename was not fetched. Source: ${md_url}" >&2
        return 5
    fi
    local tmp="$CACHE_DIR/.tmp.$filename.$$" rc=0
    fetch_url "$md_url" "$tmp" || rc=$?
    if [ "$rc" -ne 0 ]; then
        rm -f "$tmp"
        case "$rc" in
            47) mark_redirected "$filename" "$expected"
                echo "fetch-docs: upstream redirects $filename away from its manifest URL, so it was not fetched. Source: ${md_url}" >&2
                return 4 ;;
            23) echo "fetch-docs: could not write $filename to the cache (disk full?). Source: ${md_url}" >&2
                return 5 ;;
            22) echo "fetch-docs: could not fetch $filename: upstream answered with an HTTP error. Source: ${md_url}" >&2
                return 6 ;;
            *)  echo "fetch-docs: could not fetch $filename (offline?). Source: ${md_url}" >&2
                return 3 ;;
        esac
    fi
    # curl writes no file for an empty body; an empty file fails the checks below.
    if [ ! -f "$tmp" ] && ! { : > "$tmp"; } 2>/dev/null; then
        echo "fetch-docs: could not write $filename to the cache (disk full?). Source: ${md_url}" >&2
        return 5
    fi
    local cached="$CACHE_DIR/$filename" gen got held="" stale=false
    local code="${FETCH_META%%"$TAB"*}" ctype=""
    case "$FETCH_META" in *"$TAB"*) ctype=${FETCH_META#*"$TAB"} ;; esac
    gen=$(manifest_gen)
    live=$(ts_chars "$live")
    got=$(sha256_of "$tmp")
    if [ -n "$expected" ] && [ "$expected" != "null" ]; then
        if [ "$got" = "$expected" ]; then
            # CI passed these exact bytes through the body checks.
            if [ -f "$cached" ] && [ "$(sha256_of "$cached")" = "$got" ]; then
                rm -f "$tmp"
            elif ! mv -f "$tmp" "$cached" 2>/dev/null; then
                rm -f "$tmp"
                echo "fetch-docs: could not write $filename to the cache (disk full?). Source: ${md_url}" >&2
                return 5
            fi
            write_sidecar "$filename" "$expected" "$got" "$gen" "$live" false && return 0
            echo "fetch-docs: could not write $filename to the cache (disk full?). Source: ${md_url}" >&2
            return 5
        fi
        # The manifest hash is a change detector: upstream pages change between
        # manifest builds, so a newer page that passes the checks is kept and flagged.
        stale=true
    fi
    local reason
    if reason=$(download_problem "$tmp" "$code" "$ctype"); then
        rm -f "$tmp"
        echo "fetch-docs: $filename failed the download checks ($reason), so it was not saved; any cached copy was kept. Source: ${md_url}" >&2
        return 7
    fi
    [ -f "$cached" ] && held=$(sha256_of "$cached")
    if [ -n "$held" ] && [ "$got" = "$held" ]; then
        local msha="" csha="" row
        row=$(jq -r '[(.manifest_sha256 // "" | tostring), (.content_sha256 // "" | tostring)] | @tsv' \
            "$META_DIR/$filename.json" 2>/dev/null)
        case "$row" in *"$TAB"*) msha=${row%%"$TAB"*}; csha=${row#*"$TAB"} ;; esac
        if [ "$csha" = "$held" ]; then
            rm -f "$tmp"
            if [ "$msha" = "$expected" ] || [ -z "$expected" ] || [ "$expected" = null ]; then
                # The same copy again for this entry, or for one with no sha256 (a recheck, or a sitemap
                # lastmod that moved without a content change): record the new manifest and lastmod.
                write_sidecar "$filename" "$expected" "$held" "$gen" "$live" "$stale" && return 0
                echo "fetch-docs: could not write $filename to the cache (disk full?). Source: ${md_url}" >&2
                return 5
            fi
            echo "fetch-docs: upstream still serves the cached copy of $filename, not the version the manifest records; the next sync tries again" >&2
            return 8
        fi
    fi
    if ! mv -f "$tmp" "$cached" 2>/dev/null \
        || ! write_sidecar "$filename" "$expected" "$got" "$gen" "$live" "$stale"; then
        rm -f "$tmp"
        echo "fetch-docs: could not write $filename to the cache (disk full?). Source: ${md_url}" >&2
        return 5
    fi
    return 0
}

# Look up a page by filename OR id in the manifest -> "filename<TAB>md_url<TAB>sha256<TAB>url".
lookup_page() {
    jq -r --arg k "$1" 'first(.pages[] | select(.filename == $k or .id == $k))
        | [.filename, .md_url, (.sha256 // "null"), (.url // "")] | @tsv' "$MANIFEST" 2>/dev/null
}

# The lastmod $SITEMAP_TABLE holds for a page url, or nothing.
table_lastmod() {
    [ -f "$SITEMAP_TABLE" ] || return 0
    u="$1" awk -F '\t' 'NF == 2 && $1 == ENVIRON["u"] { v = $2 } END { printf "%s", v }' "$SITEMAP_TABLE"
}

# --------------------------------------------------------------------------
# subcommands
# --------------------------------------------------------------------------

cmd_get() {
    [ -n "${1:-}" ] || die "usage: get <filename|id>"
    require_manifest
    unset FETCH_DOCS_GEN
    local page_ref="$1" row filename md_url sha url rc=0
    row=$(lookup_page "$page_ref")
    [ -n "$row" ] || die "no manifest entry for '$page_ref'"
    filename=$(printf '%s' "$row" | cut -f1)
    md_url=$(printf '%s' "$row" | cut -f2)
    sha=$(printf '%s' "$row" | cut -f3)
    url=$(printf '%s' "$row" | cut -f4)
    fetch_one "$filename" "$md_url" "$sha" "$(table_lastmod "$url")" || rc=$?
    # 8: upstream still serves the copy already cached, which stays readable.
    [ "$rc" -eq 0 ] || [ "$rc" -eq 8 ] || return 1
}

cmd_sync() {
    local background=0
    [ "${1:-}" = "--background" ] && background=1
    require_manifest

    if [ "$background" = 1 ]; then
        nohup "$SELF" sync >/dev/null 2>&1 &
        echo "fetch-docs: background sync started (pid $!)"
        return 0
    fi

    ensure_dirs
    acquire_sync_lock
    case $? in
        1)  # contention: someone else is (or appears to be) syncing — benign
            echo "fetch-docs: another sync is already running (lock: $LOCK_DIR)"
            return 0 ;;
        2)  # backout: lock init failed (disk full?) — an error, not contention
            echo "fetch-docs: could not record sync-lock ownership (disk full?) — sync skipped" >&2
            return 1 ;;
        3)  echo "fetch-docs: cannot write to the cache directory $CACHE_DIR (read-only?), so the sync was skipped" >&2
            return 1 ;;
    esac
    probe_code_sitemap
    unset FETCH_DOCS_GEN
    FETCH_DOCS_GEN=$(manifest_gen)
    export FETCH_DOCS_GEN
    # Work files live in the lock dir, so releasing the lock (or reaping the
    # lock of a killed sync) removes them.
    local plan="$LOCK_DIR/plan" pending="$LOCK_DIR/pending" results="$LOCK_DIR/results"
    # Only pages with a real sha256 are syncable (failed pages have null).
    if ! plan_pages 2>/dev/null > "$plan" \
        || ! awk -F '\t' 'index($1, "pending") == 1 { print $2 "\t" $3 "\t" $4 "\t" $5 }' "$plan" 2>/dev/null > "$pending" \
        || ! { : > "$results"; } 2>/dev/null; then
        echo "fetch-docs: could not write the sync's work list to $LOCK_DIR (disk full?), so the sync was skipped" >&2
        return 1
    fi

    # A page that already matches the manifest needs only a new sidecar.
    local adopt="$LOCK_DIR/adopt" adopted=0 adopt_failed=0 file sha live
    awk -F '\t' '$1 == "adopt" { print $2 "\t" $4 "\t" $5 }' "$plan" 2>/dev/null > "$adopt"
    while IFS="$TAB" read -r file sha live; do
        if [ "$(sha256_of "$CACHE_DIR/$file")" = "$sha" ]; then
            if write_sidecar "$file" "$sha" "$sha" "$FETCH_DOCS_GEN" "$(ts_chars "$live")" false; then
                adopted=$((adopted + 1))
            else
                adopt_failed=$((adopt_failed + 1))
            fi
        fi
    done < "$adopt"
    rm -f "$plan" "$adopt"
    if [ "$adopted" -gt 0 ]; then
        echo "fetch-docs: $adopted page(s) match the manifest; their sidecars were rewritten without a download"
    fi

    local count; count=$(wc -l < "$pending" | tr -d ' ')
    if [ "$count" -eq 0 ]; then
        rm -f "$pending" "$results"
        if [ "$adopt_failed" -gt 0 ]; then
            echo "fetch-docs: could not write $adopt_failed sidecar(s) to $META_DIR (disk full or read-only?)" >&2
            return 1
        fi
        echo "fetch-docs: cache up to date (0 fetches)"
        return 0
    fi
    echo "fetch-docs: fetching $count page(s)..."

    # Parallel fetch: re-invoke self per line (line = filename\tmd_url\tsha\tlastmod) via
    # a true worker pool — xargs keeps $PARALLEL children busy continuously,
    # unlike the old batch loop where every batch waited on its slowest fetch
    # (idling up to PARALLEL-1 slots). NUL-delimited with -n1, NOT -I: BSD xargs
    # caps -I replacement at 255 bytes (real manifest lines exceed that, so no
    # page would ever sync on macOS) and does quote processing on input; -0
    # passes each line verbatim as one argument. retry-once lives inside
    # fetch_one; each child appends its fetch_one status to $results.
    # The lock heartbeat moved into cmd_fetch_line — with no batch boundary in
    # the parent, each child touches the lock after its fetch instead.
    # sh absorbs a child killed by a signal: xargs would stop at once, before the
    # other fetches report, and the tally below would count them as failed.
    # shellcheck disable=SC2016  # $0 and $1 belong to the sh -c script
    tr '\n' '\0' < "$pending" \
        | FETCH_DOCS_RESULTS="$results" xargs -0 -n1 -P "$PARALLEL" sh -c '"$0" __fetch_line "$1" || :' "$SELF"

    # Tally by outcome so the summary names the real cause, and exit nonzero on
    # a total failure: a silent 'sync complete' after 0 fetches (e.g. offline)
    # is otherwise indistinguishable from success to the hook. A child that
    # died without reporting counts as failed.
    local fetched redirected unwritable offline refused unchanged failed
    read -r fetched redirected unwritable offline refused unchanged <<< "$(awk -F '\t' '{ n[$1]++ }
        END { printf "%d %d %d %d %d %d\n", n["0"], n["4"], n["5"], n["3"], n["7"], n["8"] }' "$results")"
    rm -f "$pending" "$results"
    # A page upstream still serves in the cached version is not a failure: it stays
    # readable and pending.
    failed=$((count - fetched - redirected - unwritable - unchanged))

    echo "fetch-docs: sync complete ($fetched/$count fetched)"
    if [ "$redirected" -gt 0 ]; then
        echo "fetch-docs: $redirected page(s) skipped because upstream redirects them away from their manifest URL" >&2
    fi
    if [ "$refused" -gt 0 ]; then
        echo "fetch-docs: $refused download(s) failed the download checks; any cached copies were kept (reasons above)" >&2
    fi
    if [ "$unchanged" -gt 0 ]; then
        echo "fetch-docs: $unchanged page(s) are still served upstream in the cached version; the next sync tries again" >&2
    fi
    if [ "$unwritable" -gt 0 ]; then
        echo "fetch-docs: could not write $unwritable page(s) to the cache (disk full or read-only?)" >&2
        return 1
    fi
    if [ "$adopt_failed" -gt 0 ]; then
        echo "fetch-docs: could not write $adopt_failed sidecar(s) to $META_DIR (disk full or read-only?)" >&2
        return 1
    fi
    if [ "$fetched" -eq 0 ] && [ "$failed" -gt 0 ]; then
        if [ "$offline" -eq "$failed" ]; then
            echo "fetch-docs: all $failed fetch(es) failed (offline?)" >&2
        else
            echo "fetch-docs: all $failed fetch(es) failed (reasons above)" >&2
        fi
        return 1
    fi
    return 0
}

# Internal: fetch one tab-separated line (used by the sync worker pool).
cmd_fetch_line() {
    local line="${1:-}"
    [ -n "$line" ] || return 0
    local filename md_url sha live
    filename=$(printf '%s' "$line" | cut -f1)
    md_url=$(printf '%s' "$line" | cut -f2)
    sha=$(printf '%s' "$line" | cut -f3)
    live=$(printf '%s' "$line" | cut -f4)  # empty on a three-field line
    local rc=0
    fetch_one "$filename" "$md_url" "$sha" "$live" || rc=$?  # skip failures, don't abort the pool
    if [ -n "${FETCH_DOCS_RESULTS:-}" ]; then
        printf '%s\t%s\n' "$rc" "$filename" 2>/dev/null >> "$FETCH_DOCS_RESULTS"
    fi
    # Heartbeat for the recycled-PID reap (per page, since the pool parent has
    # no batch boundary to fire it from). Dir-guarded: after a lock removal
    # races us, an unguarded touch would recreate the path as a plain FILE and
    # poison future acquisitions.
    [ -d "$LOCK_DIR" ] && touch "$LOCK_DIR" 2>/dev/null
    return 0
}

# Internal: run the download checks on a file. Prints the reason and exits 1 when they
# reject it. Args: file, HTTP status, Content-Type. Needs no manifest and no cache.
cmd_check_download() {
    local reason
    [ -f "${1:-}" ] || die "usage: __check_download <file> <http_code> <content_type>"
    if reason=$(download_problem "$1" "${2:-}" "${3:-}"); then
        echo "$reason"
        return 1
    fi
    return 0
}

cmd_status() {
    require_manifest
    local total syncable cached pending stale
    total=$(jq '.pages | length' "$MANIFEST")
    syncable=$(jq '[.pages[] | select(.sha256 != null)] | length' "$MANIFEST")
    # A "gone" page (upstream redirects it) is neither cached nor pending, so
    # cached + pending can be lower than syncable; the sync that first meets the
    # redirect names the page, and so does get. stale counts the cached pages
    # that differ from the manifest.
    read -r cached pending stale <<< "$(plan_pages | awk -F '\t' '
        $1 == "match" || $1 == "adopt" { c++ } $1 == "differs" { c++; d++ } index($1, "pending") == 1 { p++ }
        END { printf "%d %d %d\n", c, p, d }')"

    echo "manifest pages : $total"
    echo "syncable       : $syncable"
    echo "cached         : $cached"
    echo "pending        : $pending"
    echo "stale          : $stale"
    # Exit 2 signals "work pending" for the hook (0 = nothing to do).
    [ "$pending" -eq 0 ] || return 2
}

cmd_prune() {
    require_manifest
    [ -d "$CACHE_DIR" ] || { echo "fetch-docs: no cache to prune"; return 0; }
    local keep; keep=$(mktemp)
    jq -r '.pages[].filename' "$MANIFEST" | sort > "$keep"
    if [ ! -s "$keep" ]; then
        rm -f "$keep"
        die "manifest lists 0 pages — refusing to prune (would wipe the entire cache)"
    fi
    local removed=0
    for f in "$CACHE_DIR"/*.md; do
        [ -e "$f" ] || continue
        local base; base=$(basename "$f")
        if ! grep -qxF -e "$base" -- "$keep"; then
            rm -f -- "$f" "$META_DIR/$base.json"
            removed=$((removed + 1))
        fi
    done
    # A sidecar can outlive its page: a redirect record has no cached file.
    local side
    for f in "$META_DIR"/*.json; do
        [ -e "$f" ] || continue
        side=${f##*/}
        if ! grep -qxF -e "${side%.json}" -- "$keep"; then
            rm -f -- "$f"
            removed=$((removed + 1))
        fi
    done
    rm -f "$keep"
    # A killed fetch leaves .tmp.* files the *.md glob above never sees. Only
    # old ones (60+ min) — a live sync's in-flight temp files must survive.
    find "$CACHE_DIR" "$META_DIR" -maxdepth 1 -name '.tmp.*' -mmin +60 -exec rm -f {} + 2>/dev/null
    echo "fetch-docs: pruned $removed file(s) not in manifest"
}

# --------------------------------------------------------------------------
# dispatch
# --------------------------------------------------------------------------

main() {
    local cmd="${1:-}"; shift || true
    case "$cmd" in
        sync)         cmd_sync "$@" ;;
        get)          cmd_get "$@" ;;
        status)       cmd_status "$@" ;;
        prune)        cmd_prune "$@" ;;
        __fetch_line) cmd_fetch_line "$@" ;;  # internal (sync job pool)
        __check_download) cmd_check_download "$@" ;;  # internal (CI parity test)
        __plan)       require_manifest; plan_pages ;;  # internal (tests, timing)
        ""|-h|--help)
            echo "usage: fetch-docs.sh {sync [--background]|get <filename|id>|status|prune}" ;;
        *) die "unknown subcommand: $cmd" ;;
    esac
}

main "$@"
