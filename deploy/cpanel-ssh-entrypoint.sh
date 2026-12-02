#!/usr/bin/env bash
set -euo pipefail

deny() {
  printf '%s\n' 'This SSH key is restricted to LandGroup deployments.' >&2
  exit 1
}

[[ $# -eq 2 ]] || deny
app_dir=$1
app_python=$2
request=${SSH_ORIGINAL_COMMAND:-}

if [[ "$request" == 'landgroup-ci-check' ]]; then
  printf '%s\n' 'LandGroup deployment key is authorized.'
  exit 0
fi

# Match the workflow command as data. The SSH client cannot supply the script
# the server executes or change either of the configured application paths.
IFS=' ' read -r _ _ _ sha_arg _ _ version_arg _ <<< "$request"
commit=${sha_arg//\'/}
django_version=${version_arg//\'/}
[[ "$request" == "bash -s -- '$commit' '$app_dir' '$app_python' '$django_version'" ]] || deny
[[ "$commit" =~ ^[a-f0-9]{40}$ && "$django_version" =~ ^5\.2\.[0-9]+$ ]] || deny

cd -- "$app_dir"
export GIT_TERMINAL_PROMPT=0
git fetch --no-tags origin refs/heads/main:refs/remotes/origin/main </dev/null
git merge-base --is-ancestor "$commit" refs/remotes/origin/main || deny
git show "$commit:deploy/cpanel.sh" | /bin/bash -s -- "$commit" "$app_dir" "$app_python" "$django_version"
