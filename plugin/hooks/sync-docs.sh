#!/bin/bash
# Claude Code Docs — SessionStart sync hook (v2, manifest + client fetch).
#
# Keeps the tiny metadata clone (~/.claude-code-docs: manifest + index + plugin,
# no prose) current, then triggers a background fetch of any changed pages into
# the local cache. The clone update uses `git reset --hard origin/main` so it:
#   - absorbs the Phase-D history rewrite (non-fast-forward) without breaking,
#   - deletes stale tracked docs/*.md left over from old mirror-era clones,
#   - preserves untracked cache/ and courses/.

DOCS_DIR="$HOME/.claude-code-docs"
# The clone source ships executable plugin scripts, so the test seam is gated
# behind an explicit sentinel: a stray inherited CLAUDE_DOCS_REPO_URL alone can
# never repoint a real install.
if [ "${CLAUDE_DOCS_TEST:-}" = "1" ] && [ -n "${CLAUDE_DOCS_REPO_URL:-}" ]; then
    REPO_URL="$CLAUDE_DOCS_REPO_URL"
else
    REPO_URL="https://github.com/costiash/claude-code-docs.git"
fi
FETCH="$DOCS_DIR/plugin/scripts/fetch-docs.sh"
MANIFEST="$DOCS_DIR/paths_manifest.json"
# Held by the session whose first-run clone is writing DOCS_DIR.
INSTALL_LOCK="$DOCS_DIR.install.lock"
INSTALLED_NOTE="Pages download to the local cache in the background; /docs works immediately (missing pages fetch on demand)."

# Total time budget for this hook (seconds). hooks.json kills us at 45s; keep a
# margin so we always exit cleanly on our own terms instead of mid-operation.
# Bash's SECONDS counts wall-clock since shell start, so `remaining` shrinks as
# operations run — later steps get whatever the earlier ones left over, and the
# worst-case chain (fetch + reset + self-heal clone) can no longer exceed the
# harness timeout. Overridable only for tests.
HOOK_BUDGET="${CLAUDE_DOCS_HOOK_BUDGET:-40}"
# Non-integer override ("40s", "4.5") would blow up every $((...)) below.
# Force base 10 so leading zeros ("08", "09") are never parsed as octal.
case "$HOOK_BUDGET" in
    ''|*[!0-9]*) HOOK_BUDGET=40 ;;
    *) HOOK_BUDGET=$((10#$HOOK_BUDGET)) ;;
esac

# Seconds left in the budget, never below 1 (a 0 would mean "no timeout" to
# timeout(1) and "sleep forever" to the watchdog fallback).
remaining() {
    local left=$((HOOK_BUDGET - SECONDS))
    [ "$left" -lt 1 ] && left=1
    echo "$left"
}

# Cap: min(preferred, remaining budget).
cap() {
    local want="$1" left
    left=$(remaining)
    [ "$want" -lt "$left" ] && echo "$want" || echo "$left"
}

# NOTE: on expiry the fallback returns 143 (128+SIGTERM), or 137 (128+SIGKILL)
# when the escalation had to fire, where timeout(1) returns 124 — no caller
# branches on the rc today; keep it that way or normalize here first.
run_with_timeout() {
    local secs="$1"; shift
    if command -v timeout >/dev/null 2>&1; then
        # -k gives timeout(1) the same TERM -> KILL escalation the fallback
        # has: without it a TERM-ignoring git overruns $secs and the 45s
        # harness SIGKILL lands mid-operation — on the PRIMARY platform.
        # Probed once: busybox timeout has no -k.
        if [ -z "${TIMEOUT_HAS_K+x}" ]; then
            if timeout -k 1 1 true >/dev/null 2>&1; then TIMEOUT_HAS_K=1; else TIMEOUT_HAS_K=""; fi
        fi
        if [ -n "$TIMEOUT_HAS_K" ]; then
            timeout -k 2 "$secs" "$@"
        else
            timeout "$secs" "$@"
        fi
        return $?
    fi
    # Stock macOS has no timeout(1) — previously this branch ran UNBOUNDED and
    # the harness SIGKILL could land mid-clone/mid-swap. Portable watchdog:
    # run the command in the background, TERM it when the clock runs out, and
    # escalate to KILL after a 2s grace so a TERM-trapping/stuck command can't
    # block `wait` past the budget. Caveats (parity with bare timeout(1), which
    # also signals only its direct child): helper grandchildren (e.g.
    # git-remote-https) may briefly outlive the kill — the manifest check after
    # each clone keeps a partial NEW_DIR from ever being swapped in — and the
    # watchdog's own sleep may linger detached; both are harmless. setsid for a
    # group-kill is not portable to macOS, which is the platform this fallback
    # exists for. On fast completion, killing the watchdog subshell means its
    # pending kill statements never fire — only the reparented sleep lingers
    # (inert; it signals nothing). PID-reuse exposure is therefore limited to
    # the expiry path's own TERM/KILL pair racing a just-exited command.
    # CALLERS MUST REDIRECT (>/dev/null 2>&1): the lingering sleep inherits
    # this function's fds, and an unredirected call would leave it holding the
    # SessionStart stdout pipe open for up to $secs after the hook exits.
    "$@" &
    local cmd_pid=$!
    local wd_pid
    # Disown the watchdog immediately so Bash 3.2 (macOS) does not print
    # "Terminated: 15" to stderr when we kill it after fast command completion.
    { ( sleep "$secs"; kill "$cmd_pid" 2>/dev/null; sleep 2; kill -9 "$cmd_pid" 2>/dev/null ) & wd_pid=$!; disown "$wd_pid"; } 2>/dev/null
    local rc=0
    { wait "$cmd_pid"; } 2>/dev/null || rc=$?
    kill "$wd_pid" 2>/dev/null || true
    return $rc
}

# RFC 8259 string escaping for the no-jq fallback, matching jq's output for
# UTF-8 text: \" \\ \b \t \n \f \r, and \u00XX for other controls and DEL.
json_escape() {
    local s="$1" out="" c code i=0
    while [ "$i" -lt "${#s}" ]; do
        c="${s:$i:1}"
        case "$c" in
            \"|\\) c="\\$c" ;;
            *)
                printf -v code '%d' "'$c"
                if { [ "$code" -ge 0 ] && [ "$code" -lt 32 ]; } || [ "$code" -eq 127 ]; then
                    case "$code" in
                        8) c='\b' ;;
                        9) c='\t' ;;
                        10) c='\n' ;;
                        12) c='\f' ;;
                        13) c='\r' ;;
                        *) printf -v c '\\u%04x' "$code" ;;
                    esac
                fi
                ;;
        esac
        out="$out$c"
        i=$((i + 1))
    done
    printf '%s' "$out"
}

output_context() {
    local msg="$1"
    # Prefer jq (correct escaping for any content); fall back to manual escaping.
    if command -v jq >/dev/null 2>&1; then
        jq -n --arg msg "$msg" \
            '{hookSpecificOutput: {hookEventName: "SessionStart", additionalContext: $msg}}'
        return 0
    fi
    msg=$(json_escape "$msg")
    cat <<EOF
{
  "hookSpecificOutput": {
    "hookEventName": "SessionStart",
    "additionalContext": "$msg"
  }
}
EOF
}

doc_count() {
    if command -v jq >/dev/null 2>&1 && [ -f "$MANIFEST" ]; then
        jq '.pages | length' "$MANIFEST" 2>/dev/null || echo "?"
    else
        echo "?"
    fi
}

# A value for a command the user is told to paste: unchanged when every
# character is shell-safe, else single-quoted with ' written as '\''.
shell_quote() {
    local q="'\\''"
    case "$1" in
        ''|*[![:alnum:]_@%+=:,./-]*) printf "'%s'" "${1//\'/$q}" ;;
        *) printf '%s' "$1" ;;
    esac
}

# Recovery hints are pasted into a shell, so quote the values they interpolate.
# Call only right before the hook exits: DOCS_DIR is no longer a usable path.
quote_for_hint() {
    REPO_URL=$(shell_quote "$REPO_URL")
    DOCS_DIR=$(shell_quote "$DOCS_DIR")
}

# GIT_DIR and the other repo-local variables point git at another repository.
# GIT_CONFIG_* (user config, such as a url.insteadOf mirror) stay; install.sh matches.
unset_repo_env() {
    local var
    for var in $(git rev-parse --local-env-vars 2>/dev/null | grep -v '^GIT_CONFIG'); do
        unset "$var"
    done
}

# Kick off a background cache sync. We launch unconditionally rather than gating on a
# foreground `status` scan: status is O(pages) and a large cache blew the 5s timeout
# (exit 124, not 2), silently stranding pending updates. `sync` has its own cheap
# 0-fetch fast path, so an already-current cache just no-ops in the background.
# Concurrency control lives inside `fetch-docs.sh sync` itself (issue #28: a
# PID-owned lock in the cache dir covers EVERY caller, not just this hook), so
# the child is a cheap no-op when another session is already syncing — the
# unconditional fork per session is deliberate, not a missing gate. The
# hook-era lock at $DOCS_DIR/.sync.lock is legacy — remove it so a dir left by
# a crashed pre-#28 session doesn't linger forever (bare dir, rmdir suffices).
maybe_background_sync() {
    [ -x "$FETCH" ] || return 1
    # Stale-only: a FRESH legacy lock can still belong to a live pre-#28
    # session's sync child (which took no other lock) — blind removal would
    # double-sync during the one-time upgrade window.
    if [ -d "$DOCS_DIR/.sync.lock" ] \
        && [ -n "$(find "$DOCS_DIR/.sync.lock" -maxdepth 0 -mmin +30 2>/dev/null)" ]; then
        rmdir "$DOCS_DIR/.sync.lock" 2>/dev/null || true
    fi
    nohup "$FETCH" sync >/dev/null 2>&1 &
    return 0
}

# True when $1 holds nothing beyond empty .meta/ and .sync.lock/ scaffolding
# (what a racing ensure_dirs / sync-lock probe creates before any page lands).
cache_is_scaffold_only() {
    local dir="$1" entry meta_entry
    for entry in "$dir"/* "$dir"/.[!.]* "$dir"/..?*; do
        [ -e "$entry" ] || [ -L "$entry" ] || continue
        case "${entry##*/}" in
            .meta)
                [ -d "$entry" ] && [ ! -L "$entry" ] || return 1
                for meta_entry in "$entry"/* "$entry"/.[!.]* "$entry"/..?*; do
                    [ -e "$meta_entry" ] || [ -L "$meta_entry" ] || continue
                    return 1
                done ;;
            .sync.lock) ;;
            *) return 1 ;;
        esac
    done
    return 0
}

# True when $1 (.sync.lock) appears to belong to a live fetch-docs.sh sync.
sync_lock_live() {
    local lock="$1" pid
    [ -d "$lock" ] && [ ! -L "$lock" ] || return 1
    pid=$(cat "$lock/pid" 2>/dev/null)
    case "$pid" in
        ''|0*|*[!0-9]*)
            [ -z "$pid" ] && [ -z "$(find "$lock" -maxdepth 0 -mmin +1 2>/dev/null)" ] && return 0
            return 1 ;;
        *)
            kill -0 "$pid" 2>/dev/null && [ -z "$(find "$lock" -maxdepth 0 -mmin +30 2>/dev/null)" ] && return 0
            return 1 ;;
    esac
}

# Rescue cache/ and courses/ from a swap dir into the install. Existing
# NON-EMPTY data in the install always wins (never overwritten); an EMPTY
# recreated dir (a background fetch's mkdir -p racing the swap) is cleared
# first so a fully-populated parked copy isn't discarded in favor of nothing.
# Returns 1 if any rescue mv actually failed — callers must then KEEP the
# source dir (deleting it would destroy the data the rescue just failed on).
rescue_user_data() {
    local src="$1" sub failed=0
    for sub in cache courses; do
        [ -d "$src/$sub" ] || continue
        # A racing sync child recreates cache/ with scaffolding — an empty
        # .meta/ (ensure_dirs) and possibly a .sync.lock/ — never bare-empty.
        # Only clear scaffolding when cache/ holds NO real content AND no live
        # fetch-docs.sh sync owns .sync.lock (deleting a live .sync.lock wipes
        # its plan/pending/results work files and aborts the running sync).
        if [ "$sub" = "cache" ] && [ -d "$DOCS_DIR/$sub" ]; then
            if cache_is_scaffold_only "$DOCS_DIR/$sub"; then
                if sync_lock_live "$DOCS_DIR/$sub/.sync.lock"; then
                    failed=1
                    continue
                fi
                rmdir "$DOCS_DIR/$sub/.meta" 2>/dev/null || true  # empty .meta only
                rm -rf "$DOCS_DIR/$sub/.sync.lock" 2>/dev/null || true
            fi
        fi
        rmdir "$DOCS_DIR/$sub" 2>/dev/null || true  # only removes an EMPTY dir
        # Real data present: install wins BY DESIGN — a second parked copy in
        # another orphan is consciously discarded, not merged.
        [ -e "$DOCS_DIR/$sub" ] && continue
        mv "$src/$sub" "$DOCS_DIR/$sub" 2>/dev/null || failed=1
    done
    return $failed
}

# Reap orphaned swap dirs (.new.<pid>/.old.<pid>) left by a session that was
# killed mid-self-heal, rescuing any parked cache/ + courses/ first. Touched
# only when the suffix is ALL-NUMERIC (a user's ~/.claude-code-docs.old.bak
# must never be eaten) AND the owner looks gone: PID dead, or — since kill -0
# can lie in both directions (recycled PID reads alive forever, another user's
# live PID reads EPERM=dead) — an age backstop: dirs older than ~60 minutes
# belong to no live session regardless of what kill -0 says. A failed rescue
# keeps the orphan for the next session instead of deleting the data with it.
prune_swap_orphans() {
    [ -d "$DOCS_DIR" ] || return 0
    # Also reap a stale heal lock a crashed healer left behind (both readers
    # of the lock are staleness-aware, so this is hygiene, not correctness).
    clear_stale_lock "$DOCS_DIR.heal.lock"
    local d pid
    for d in "$DOCS_DIR".new.* "$DOCS_DIR".old.*; do
        [ -e "$d" ] || continue
        pid="${d##*.}"
        case "$pid" in
            ''|*[!0-9]*) continue ;;  # non-numeric suffix: not ours — never touch
        esac
        if kill -0 "$pid" 2>/dev/null; then
            [ -n "$(find "$d" -maxdepth 0 -mmin +60 2>/dev/null)" ] || continue
        fi
        if rescue_user_data "$d"; then
            run_with_timeout "$(cap 10)" rm -rf "$d" >/dev/null 2>&1 || true
        fi
    done
    clear_stale_lock "$INSTALL_LOCK"
}

# Fresh = its holder may still be at work. The hook's whole budget is under a
# minute, so a lock older than 2 minutes was left by a session that died.
lock_busy() {
    [ -d "$1" ] && [ -z "$(find "$1" -maxdepth 0 -mmin +2 2>/dev/null)" ]
}

install_lock_busy() {
    lock_busy "$INSTALL_LOCK"
}

# Reap a stale hook lock (>2 min) in a single find step: find checks -mmin +2
# and renames the entry aside via mv so two racing sessions cannot judge the
# same lock stale and delete a successor's fresh lock (and non-empty PID-owned
# lock dirs are reaped cleanly on both GNU and BSD).
clear_stale_lock() {
    local lock="$1" reap="$1.reap.$$"
    [ -e "$lock" ] || [ -L "$lock" ] || return 0
    find "$lock" -maxdepth 0 -mmin +2 -exec mv -- {} "$reap" \; 2>/dev/null
    if [ -L "$reap" ]; then
        rm -f "$reap" 2>/dev/null
    elif [ -e "$reap" ]; then
        rmdir "$reap" 2>/dev/null \
            || { chmod -R u+rwx "$reap" 2>/dev/null; rm -rf "$reap" 2>/dev/null; }
    fi
}

# Acquire a PID-owned hook lock dir ($INSTALL_LOCK or $HEAL_LOCK).
acquire_hook_lock() {
    local lock="$1"
    mkdir "$lock" 2>/dev/null || return 1
    if ! { echo "$$" > "$lock/pid"; } 2>/dev/null; then
        rmdir "$lock" 2>/dev/null \
            || { chmod -R u+rwx "$lock" 2>/dev/null; rm -rf "$lock" 2>/dev/null; }
        return 1
    fi
    return 0
}

# Release a hook lock only if this session still owns it ($lock/pid == $$),
# preventing a delayed/reaped session from removing a successor's live lock.
release_hook_lock() {
    local lock="$1"
    if [ "$(cat "$lock/pid" 2>/dev/null)" = "$$" ]; then
        rm -rf "$lock" 2>/dev/null || true
    fi
}

# A checkout may still be writing the manifest: it must be non-empty and, with
# jq, hold a pages array (jq 1.6 exits 0 on an empty file, so -e misses it).
manifest_ready() {
    [ -s "$MANIFEST" ] || return 1
    command -v jq >/dev/null 2>&1 || return 0
    [ "$(jq -r '.pages | type' "$MANIFEST" 2>/dev/null)" = "array" ]
}

# A sibling's clone holds the lock or left DOCS_DIR without a manifest, or ours
# was killed before git cleaned up. Wait a bounded moment, then report the state.
await_install() {
    local wait_secs waited=0
    wait_secs=$(cap 10)
    while [ "$waited" -lt "$wait_secs" ]; do
        if ! install_lock_busy; then
            manifest_ready && break
            [ -d "$DOCS_DIR" ] || break
        fi
        sleep 1; waited=$((waited + 1))
    done
    if ! install_lock_busy && manifest_ready; then
        prune_swap_orphans
        maybe_background_sync
        output_context "Claude documentation installed ($(doc_count) pages indexed). $INSTALLED_NOTE"
    elif [ -d "$DOCS_DIR" ] || install_lock_busy; then
        output_context "Claude documentation install did not finish (another session may still be installing it); it will be completed on the next session start."
    else
        quote_for_hint
        output_context "Failed to clone Claude documentation. Run: git clone $REPO_URL $DOCS_DIR"
    fi
}

# First run: shallow-clone the tiny metadata repo, then bulk-fetch in background.
if [ ! -d "$DOCS_DIR" ]; then
    # A missing DOCS_DIR can also mean another session is mid-heal (its swap
    # briefly leaves DOCS_DIR absent). Cloning into that gap would recreate
    # DOCS_DIR inside the healer's check-then-mv window and make its final
    # rename nest silently. A fresh heal lock = defer; the healer finishes.
    if [ -d "$DOCS_DIR.heal.lock" ] && [ -z "$(find "$DOCS_DIR.heal.lock" -maxdepth 0 -mmin +2 2>/dev/null)" ]; then
        output_context "Claude docs is being repaired by another session; it will be ready on the next session start."
        exit 0
    fi
    # Only the lock holder clones. git clone accepts an existing empty
    # directory, so two racing clones could otherwise write the same one.
    clear_stale_lock "$INSTALL_LOCK"
    if acquire_hook_lock "$INSTALL_LOCK"; then
        trap 'release_hook_lock "$INSTALL_LOCK"' EXIT
        unset_repo_env
        run_with_timeout "$(cap 30)" git clone --depth 1 "$REPO_URL" "$DOCS_DIR" >/dev/null 2>&1
        clone_rc=$?
        # Untrap on release: a later session may take a new lock at this path.
        release_hook_lock "$INSTALL_LOCK"; trap - EXIT
        if [ "$clone_rc" -eq 0 ]; then
            prune_swap_orphans
            maybe_background_sync
            output_context "Claude documentation installed ($(doc_count) pages indexed). $INSTALLED_NOTE"
            exit 0
        fi
        if [ ! -d "$DOCS_DIR" ]; then
            quote_for_hint
            output_context "Failed to clone Claude documentation. Run: git clone $REPO_URL $DOCS_DIR"
            exit 0
        fi
    fi
    await_install
    exit 0
fi

# A sibling's first-run clone is still writing DOCS_DIR: a fetch, reset or
# repair in there would race its checkout.
if install_lock_busy; then
    await_install
    exit 0
fi

unset_repo_env
prune_swap_orphans

cd "$DOCS_DIR" || { output_context "Claude docs directory missing. Re-run /docs -t to reinstall."; exit 0; }

# The clone is healthy only if git resolves to THIS directory as its toplevel.
# A bare `rev-parse --git-dir` is satisfied by git's upward repo discovery: with
# ~/.claude-code-docs/.git lost but $HOME itself under version control (dotfiles
# repos), git would resolve to the ancestor repo — and the unscoped fetch/reset
# below would then hard-reset the USER'S repo. Compare physical paths (pwd -P)
# so a symlinked $HOME doesn't produce a false mismatch.
REFRESH_FAILURE=""
if [ "$(git rev-parse --show-toplevel 2>/dev/null)" = "$(pwd -P)" ]; then
    BEFORE=$(git rev-parse HEAD 2>/dev/null)
    # Hard-sync to origin/main: fast, survives history rewrites, cleans stale tracked files.
    # No --depth here: it would re-shallow a clone that manifest-diff.sh deepened for the
    # what's-new / changelog features (the first-run clone above stays shallow for speed).
    # Never reset to an old remote-tracking ref after a failed or timed-out fetch.
    if ! run_with_timeout "$(cap 10)" git fetch origin main >/dev/null 2>&1; then
        REFRESH_FAILURE="git fetch"
    elif ! run_with_timeout "$(cap 10)" git reset --hard origin/main >/dev/null 2>&1; then
        REFRESH_FAILURE="git reset"
    fi
    AFTER=$(git rev-parse HEAD 2>/dev/null)
else
    BEFORE=""; AFTER=""
fi

# Self-heal: if the clone is corrupt (git absent, or resolving to an ancestor
# repo) or the manifest is still missing after the update attempt, every
# downstream feature is broken. Re-clone into a sibling temp dir and swap it
# in — the corrupt dir is removed ONLY after the fresh clone succeeded, so an
# offline session keeps whatever it had.
#
# State map — {DOCS_DIR, NEW_DIR (.new.$$), OLD_DIR (.old.$$), heal.lock} and
# who cleans up what:
#   lock busy (fresh)          -> defer (other session heals)
#   leftover .new/.old ($$)    -> rescue+rm; if either survives -> defer
#   budget < 5s                -> defer (doomed clone not attempted)
#   clone fails                -> rm NEW (no user data yet), keep DOCS_DIR
#   carry fails                -> defer; DOCS_DIR intact, NEW = orphan
#   mv DOCS_DIR->OLD fails     -> defer; NEW (carried data) = orphan
#   DOCS_DIR recreated pre-mv  -> defer; NEW+OLD = orphans
#   final mv nests (TOCTOU)    -> un-nest to NEW orphan, defer
#   success                    -> rm OLD (capped); orphans: none
# Every defer exits 0; the EXIT trap releases the lock; dead-PID orphans are
# rescued+pruned by the next session's prune_swap_orphans.
if [ "$(git -C "$DOCS_DIR" rev-parse --show-toplevel 2>/dev/null)" != "$(pwd -P)" ] || [ ! -f "$MANIFEST" ]; then
    # Inter-session heal lock (sibling of DOCS_DIR — the dir itself gets moved
    # during the swap). Two sessions healing the same corrupt clone could
    # otherwise leapfrog each other's swaps and rm -rf a freshly-healed
    # install, courses/ included. Blind 2-minute mtime staleness is fine HERE
    # (unlike the sync lock, now PID-owned in fetch-docs.sh, issue #28): a
    # repair is budget-bounded to well under a minute, so anything older is a
    # crashed heal — and every
    # extra minute of a stuck lock is a minute of every session reporting
    # "another session is repairing" while docs stay broken.
    HEAL_LOCK="$DOCS_DIR.heal.lock"
    clear_stale_lock "$HEAL_LOCK"
    if ! acquire_hook_lock "$HEAL_LOCK"; then
        output_context "Claude docs installation needs repair; another session is already repairing it. It will be ready on the next session start."
        exit 0
    fi
    trap 'release_hook_lock "$HEAL_LOCK"' EXIT

    NEW_DIR="$DOCS_DIR.new.$$"
    OLD_DIR="$DOCS_DIR.old.$$"
    # Stale leftovers under OUR pid (recycled from a dead session — kill -0
    # necessarily called them alive, so prune skipped them): rescue any parked
    # user data before clearing, never blind-delete. If either the rescue or
    # the removal fails, the dir may still hold user data — and proceeding
    # would end in the clone-failed branch's rm -rf of NEW_DIR deleting it
    # blind. Defer the repair instead; the next session retries with a fresh
    # PID (and prune's age backstop eventually clears the orphan).
    for d in "$NEW_DIR" "$OLD_DIR"; do
        if [ -e "$d" ]; then
            if rescue_user_data "$d"; then
                # Capped like every other cleanup: a huge leftover on slow
                # disk must not burn the budget before the doomed-clone check.
                run_with_timeout "$(cap 10)" rm -rf "$d" >/dev/null 2>&1 || true
            fi
            if [ -e "$d" ]; then
                output_context "Claude docs installation needs repair, but a leftover directory ($d) could not be cleared safely. Repair will be retried on the next session start."
                exit 0
            fi
        fi
    done

    # A clone squeezed into a near-exhausted budget is doomed and just churns
    # the network — defer the repair to the next session instead.
    if [ "$(remaining)" -lt 5 ]; then
        output_context "Claude docs installation needs repair but this session's time budget is exhausted (slow network?). Repair will be retried on the next session start."
        exit 0
    fi

    if run_with_timeout "$(cap 30)" git clone --depth 1 "$REPO_URL" "$NEW_DIR" >/dev/null 2>&1 \
        && [ -f "$NEW_DIR/paths_manifest.json" ]; then
        # Carry the untracked user data into the replacement before the swap:
        # cache/ (all fetched pages — re-downloadable but expensive) and
        # courses/ (user-generated HTML — irreplaceable). If a kill lands
        # after this point, prune_swap_orphans rescues them from the temp dir
        # on the next session. A FAILED carry must defer the whole repair:
        # the un-carried data would otherwise ride DOCS_DIR into OLD_DIR and
        # be rm -rf'd on the success path — the one asymmetry against the
        # keep-source-on-failed-move invariant the rest of this file enforces.
        CARRY_OK=1
        for d in cache courses; do
            if [ -d "$DOCS_DIR/$d" ]; then
                mv "$DOCS_DIR/$d" "$NEW_DIR/$d" 2>/dev/null || CARRY_OK=0
            fi
        done
        if [ "$CARRY_OK" != "1" ]; then
            # DOCS_DIR keeps the item that would not move; NEW_DIR (holding
            # whatever DID carry) outlives us as a .new.<pid> orphan and the
            # next session's guarded prune rescues it.
            output_context "Claude docs installation needs repair, but user data could not be moved safely this session. Repair will be retried on the next session start (your courses/ and cache/ are preserved)."
            exit 0
        fi
        cd / || true  # leave the directory we are about to move aside
        # Rename-swap instead of rm-then-mv: both renames are atomic sibling
        # moves, so there is no window where a kill deletes the install — the
        # worst interruption leaves DOCS_DIR absent with the data parked in
        # .old.<pid>/.new.<pid>, which the next session re-clones + rescues.
        # It also sidesteps the old failure mode where a partially-failed
        # rm -rf left survivors and mv nested the fresh clone inside them.
        if ! mv "$DOCS_DIR" "$OLD_DIR" 2>/dev/null; then
            # Could not move the corrupt dir aside (exotic: FS error, busy).
            # Do NOT try to hand-restore here — leave NEW_DIR (which now holds
            # the carried user data) as a .new.<pid> orphan; this process is
            # about to exit, its PID dies, and the next session's prune
            # rescues with the guarded logic instead of a race-prone loop.
            output_context "Claude docs installation looks corrupted and could not be replaced ($DOCS_DIR resists being moved aside). Repair will be retried on the next session start; your courses/ and cache/ are preserved."
            exit 0
        fi
        # Test-only sync point (double-gated like the REPO_URL seam): blocks
        # while the named file exists — DOCS_DIR is absent here, so the suite
        # can inject a concurrent recreate and deterministically drive the
        # anti-nesting guard below plus the next-session recovery.
        if [ "${CLAUDE_DOCS_TEST:-}" = "1" ] && [ -n "${CLAUDE_DOCS_TEST_PAUSE_BEFORE_SWAP_IN:-}" ]; then
            while [ -e "$CLAUDE_DOCS_TEST_PAUSE_BEFORE_SWAP_IN" ]; do sleep 0.1; done
        fi
        # Anti-nesting guard: DOCS_DIR must still be absent. A concurrent
        # first-run clone or a background fetch's mkdir -p can recreate it
        # between the two renames — mv would then nest the fresh clone (and
        # the carried courses/) INSIDE it, exit 0, and a later heal would
        # rm -rf the lot. Defer instead: both temp dirs outlive this process
        # as dead-PID orphans and the next session rescues the data.
        if [ -e "$DOCS_DIR" ]; then
            output_context "Claude docs repair was interrupted by a concurrent session; it will finish on the next session start (your courses/ and cache/ are preserved)."
            exit 0
        fi
        mv "$NEW_DIR" "$DOCS_DIR" 2>/dev/null || {
            output_context "Claude docs repair could not complete; it will be retried on the next session start (your courses/ and cache/ are preserved)."
            exit 0
        }
        # Post-swap sanity: the [ -e ] check and the mv above are not atomic —
        # the first-run branch now defers on a fresh heal lock, but a
        # microsecond recreate (e.g. a background fetch's mkdir -p) could
        # still make the mv "succeed" by NESTING NEW_DIR inside a recreated
        # DOCS_DIR. Detect that (mv-as-nest leaves the clone one level down)
        # and un-nest by parking the clone back as an orphan for next session.
        if [ -d "$DOCS_DIR/${NEW_DIR##*/}" ]; then
            mv "$DOCS_DIR/${NEW_DIR##*/}" "$NEW_DIR" 2>/dev/null || true
            output_context "Claude docs repair was interrupted by a concurrent session; it will finish on the next session start (your courses/ and cache/ are preserved)."
            exit 0
        fi
        # Best-effort cleanup of the corrupt old dir (capped: a huge mirror-era
        # dir on slow disk must not eat the remaining budget); a failure just
        # leaves a dead-PID orphan for the next session's prune.
        run_with_timeout "$(cap 10)" rm -rf "$OLD_DIR" >/dev/null 2>&1 || true
        cd "$DOCS_DIR" || { output_context "Claude docs directory missing. Re-run /docs -t to reinstall."; exit 0; }
        AFTER=$(git rev-parse HEAD 2>/dev/null)
        REFRESH_FAILURE=""  # The replacement clone succeeded despite any earlier failure.
    else
        # Clone failed BEFORE any user data was carried — NEW_DIR holds at
        # most a partial clone, safe to delete blind. DOCS_DIR still contains
        # the user's courses/ and cache/: never advise deleting it.
        run_with_timeout "$(cap 10)" rm -rf "$NEW_DIR" >/dev/null 2>&1 || true
        quote_for_hint
        output_context "Claude docs installation looks corrupted and could not be repaired (offline?). It will be retried on the next session start. Your courses/ and cache/ remain in $DOCS_DIR — do not delete it; to force a fresh install run: mv $DOCS_DIR $DOCS_DIR.bak"
        exit 0
    fi
fi

if maybe_background_sync; then
    SYNC_NOTE=" Syncing changed pages to the cache in the background."
else
    SYNC_NOTE=""
fi

if [ -n "$REFRESH_FAILURE" ]; then
    output_context "Claude docs refresh failed ($REFRESH_FAILURE). Using local metadata from a previous session ($(doc_count) pages indexed). Freshness is unknown.${SYNC_NOTE} Start a new session to retry."
elif [ "$BEFORE" != "$AFTER" ]; then
    output_context "Claude docs updated ($(doc_count) pages indexed).${SYNC_NOTE} Use /docs to search."
else
    output_context "Claude docs up-to-date ($(doc_count) pages indexed).${SYNC_NOTE} Use /docs to search."
fi

exit 0
