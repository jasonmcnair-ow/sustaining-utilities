#!/usr/bin/env bash
#
# git-repo-audit.sh
#
# Recursively scans a folder for git repositories and writes a YAML report with,
# for each repository:
#   - full path on disk
#   - remotes (name + url)
#   - uncommitted changes (git status --porcelain)
#   - stashes
#   - local branches with commits that have not been pushed
#
# Compatible with Git Bash (Windows) and the stock macOS bash 3.2.
#
# Usage: git-repo-audit.sh <folder> [output.yaml]
#   output.yaml defaults to ./git-repo-audit-<timestamp>.yaml

set -u

usage() {
    echo "Usage: $(basename "$0") <folder> [output.yaml]" >&2
    exit 1
}

[ $# -ge 1 ] && [ $# -le 2 ] || usage
[ -d "$1" ] || { echo "Error: '$1' is not a directory" >&2; exit 1; }
command -v git >/dev/null 2>&1 || { echo "Error: git not found in PATH" >&2; exit 1; }

# Resolve to an absolute path so every reported repo path is a full path.
ROOT=$(cd "$1" && pwd -P) || exit 1

OUT=${2:-"git-repo-audit-$(date +%Y%m%d-%H%M%S).yaml"}

# Emit a value as a YAML single-quoted scalar (only ' needs escaping).
yq() {
    local s=$1
    s=${s//\'/\'\'}
    printf "'%s'" "$s"
}

# Emit "<indent>- '<line>'" for each non-empty stdin line, or "[]" marker handling
# is done by the caller via the returned count.
emit_list() {
    local key=$1 data=$2 line
    if [ -z "$data" ]; then
        printf '  %s: []\n' "$key" >> "$OUT"
        return
    fi
    printf '  %s:\n' "$key" >> "$OUT"
    while IFS= read -r line; do
        line=${line%$'\r'}
        [ -z "$line" ] && continue
        printf '    - %s\n' "$(yq "$line")" >> "$OUT"
    done <<EOF
$data
EOF
}

audit_repo() {
    local repo=$1

    printf -- '- path: %s\n' "$(yq "$repo")" >> "$OUT"

    # Remotes (name and fetch url)
    local remotes
    remotes=$(git -C "$repo" remote -v 2>/dev/null | awk '$3=="(fetch)"{print $1"\t"$2}')
    if [ -z "$remotes" ]; then
        printf '  remotes: []\n' >> "$OUT"
    else
        printf '  remotes:\n' >> "$OUT"
        local name url
        while IFS=$'\t' read -r name url; do
            printf '    - name: %s\n      url: %s\n' "$(yq "$name")" "$(yq "${url%$'\r'}")" >> "$OUT"
        done <<EOF
$remotes
EOF
    fi

    # Uncommitted changes (staged, unstaged, untracked)
    emit_list uncommitted_changes "$(git -C "$repo" status --porcelain 2>/dev/null)"

    # Stashes
    emit_list stashes "$(git -C "$repo" stash list 2>/dev/null)"

    # Branches with unpushed commits
    local unpushed="" branch upstream track count
    while IFS='|' read -r branch upstream track; do
        [ -z "$branch" ] && continue
        if [ -z "$upstream" ]; then
            # No upstream: unpushed if it has commits not on any remote branch.
            count=$(git -C "$repo" rev-list --count "refs/heads/$branch" --not --remotes 2>/dev/null)
            if [ "${count:-0}" -gt 0 ]; then
                unpushed="${unpushed:+$unpushed$'\n'}$branch (no upstream, $count commits not on any remote)"
            fi
        else
            case $track in
                *ahead*) unpushed="${unpushed:+$unpushed$'\n'}$branch $track" ;;
            esac
        fi
    done < <(git -C "$repo" for-each-ref --format='%(refname:short)|%(upstream:short)|%(upstream:track)' refs/heads 2>/dev/null)
    emit_list unpushed_branches "$unpushed"
}

: > "$OUT"

count=0
# .git may be a directory (normal repo) or a file (worktree/submodule).
# -prune stops find from descending into .git itself; working trees are still
# searched, so nested repos are found too.
while IFS= read -r -d '' gitpath; do
    repo=$(dirname "$gitpath")
    git -C "$repo" rev-parse --is-inside-work-tree >/dev/null 2>&1 || continue
    echo "Auditing: $repo" >&2
    audit_repo "$repo"
    count=$((count + 1))
done < <(find "$ROOT" -name .git -prune -print0 2>/dev/null)

# No repos found: emit a valid empty YAML document.
[ "$count" -eq 0 ] && echo '[]' > "$OUT"

echo "Done. $count repositories written to $OUT" >&2
