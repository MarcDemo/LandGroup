#!/usr/bin/env bash
set -euo pipefail

fail() {
  printf '%s\n' "$*" >&2
  exit 1
}

[[ $# -eq 4 ]] || fail 'Expected the tested commit SHA, application directory, virtualenv Python, and tested Django version.'
commit=$1
app_dir=$2
app_python=$3
tested_django=$4
[[ "$commit" =~ ^[a-f0-9]{40}$ ]] || fail 'Invalid deployment commit SHA.'
[[ "$tested_django" =~ ^5\.2\.[0-9]+$ ]] || fail 'Invalid tested Django version.'
[[ "$app_dir" == /* && -d "$app_dir" ]] || fail 'The application directory must exist.'
[[ "$app_python" == /* && -x "$app_python" ]] || fail 'The Passenger virtualenv interpreter must exist.'

cd -- "$app_dir"
git_root=$(git rev-parse --show-toplevel) || fail 'The application directory must be a Git checkout.'
[[ "$git_root" == "$(pwd -P)" ]] || fail 'The application directory must be the Git root.'
command -v flock >/dev/null || fail 'The cPanel server needs flock to serialize deployments.'
mkdir -p tmp
exec 9>tmp/deployment.lock
flock -w 60 9 || fail 'Another deployment is still running.'
[[ "$(git symbolic-ref --quiet --short HEAD)" == main ]] || fail 'The server must be on the main branch.'
checkout_status=$(git status --porcelain --untracked-files=normal)
[[ -z "$checkout_status" ]] || fail 'The production checkout has local changes.'
[[ -f .env ]] || fail 'The production .env file is missing.'

export GIT_TERMINAL_PROMPT=0
git fetch --no-tags origin refs/heads/main:refs/remotes/origin/main
git merge-base --is-ancestor "$commit" refs/remotes/origin/main ||
  fail 'The tested commit is no longer on origin/main.'
git merge-base --is-ancestor HEAD refs/remotes/origin/main ||
  fail 'The server has commits that are not on origin/main.'
if [[ "$(git rev-parse HEAD)" != "$commit" ]] && git merge-base --is-ancestor "$commit" HEAD; then
  printf '%s\n' 'This run is older than the server checkout. Skipping.'
  exit 0
fi
git merge-base --is-ancestor HEAD "$commit" || fail 'The server checkout cannot fast-forward to the tested commit.'

backup_dir="$HOME/landgroup-db-backups"
deployment_umask=$(umask)
umask 077
mkdir -p -m 700 -- "$backup_dir"
LDG_BACKUP_DIR="$backup_dir" "$app_python" - <<'PY'
from datetime import datetime, timezone
from pathlib import Path
import os
import sqlite3
import tempfile

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "landgroup.settings")
from django.conf import settings

if settings.DEBUG or not settings.SECRET_KEY or settings.SECRET_KEY == "development-only-change-me":
    raise SystemExit("Configure the production secret key and disable Django debug before deploying.")

database = settings.DATABASES["default"]
source_path = Path(database["NAME"]).resolve()
if database["ENGINE"] != "django.db.backends.sqlite3" or not source_path.is_file():
    raise SystemExit("Expected the existing LandGroup SQLite database.")

stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
with tempfile.NamedTemporaryFile(
    prefix=f"landgroup-{stamp}-", suffix=".sqlite3", dir=os.environ["LDG_BACKUP_DIR"], delete=False
) as backup:
    backup_path = Path(backup.name)
try:
    with sqlite3.connect(source_path.as_uri() + "?mode=ro", uri=True, timeout=30) as source:
        with sqlite3.connect(backup_path) as target:
            source.backup(target)
except BaseException:
    backup_path.unlink(missing_ok=True)
    raise
print(f"SQLite backup created at {backup_path}")
PY
umask "$deployment_umask"

git merge --ff-only "$commit"
"$app_python" -m pip install --no-input -r requirements-deploy.txt "Django==$tested_django"
"$app_python" manage.py check --deploy
"$app_python" manage.py migrate --noinput
"$app_python" manage.py collectstatic --noinput
touch tmp/restart.txt
printf 'Passenger restart requested for %s\n' "$commit"
