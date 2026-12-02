# LandGroup safe cPanel deployment

The SQLite database, uploaded media, generated static files, environment secrets, logs, virtual environment, and Passenger restart file are excluded from Git. Never use `git clean`, `git reset --hard`, `flush`, or copy a development database over production.

## Initial development push

```bash
git init
git add .
git commit -m "LandGroup safe deployment baseline"
git branch -M main
git remote add origin https://github.com/MarcDemo/LandGroup.git
git push -u origin main
```

## One-time setup for the existing cPanel application

The workflow expects the existing application directory to be a clean Git checkout on `main`, with `origin` pointing to this repository. Verify these in cPanel Terminal.

```bash
cd /home/farmsnva/Landgroup
git status --short
git branch --show-current
git remote get-url origin
GIT_TERMINAL_PROMPT=0 git ls-remote origin refs/heads/main
```

If the directory is not already Git-managed, back up the database, media, and server configuration before attaching it to the repository. Resolve any cPanel-managed changes to tracked files before enabling automation. Keep production settings in the existing `.env` with `DJANGO_DEBUG=False`, a production secret key, and the actual database and static paths. Confirm the virtualenv interpreter in **Setup Python App**. CI uses Python 3.11.

## Enable automatic deployment

1. Confirm that cPanel SSH accepts connections from GitHub-hosted runners. Authorize a dedicated deployment public key for the cPanel application user. Disable SSH agent, port, X11, and PTY forwarding for that key where hosting permits.
2. In GitHub, go to **Settings → Environments** and create `production`. Allow deployments from `main`. Leave required reviewers disabled if deploys should run unattended.
3. Add these **Environment secrets** in `production`.

   | Secret | Value |
   | --- | --- |
   | `CPANEL_SSH_KEY` | Dedicated private key for GitHub Actions to log into cPanel. It must support unattended authentication. |
   | `CPANEL_SSH_KNOWN_HOSTS` | OpenSSH `known_hosts` entry verified against the host fingerprint supplied by your hosting provider. Use `[hostname]:port` as the host field for a nonstandard port. |

4. Add these **Environment variables** in `production`.

   | Variable | Value |
   | --- | --- |
   | `CPANEL_SSH_HOST` | SSH hostname supplied by the hosting provider. |
   | `CPANEL_SSH_USER` | cPanel application account, typically `farmsnva`. |
   | `CPANEL_SSH_PORT` | SSH port, defaults to `22`. |
   | `CPANEL_APP_DIR` | Application checkout at `/home/farmsnva/Landgroup`. |
   | `CPANEL_PYTHON` | Passenger's virtualenv interpreter at `/home/farmsnva/virtualenv/Landgroup/3.11/bin/python`. |

5. If the repository is private, give cPanel a separate [read-only GitHub deploy key](https://docs.github.com/en/authentication/connecting-to-github-with-ssh/managing-deploy-keys) for its `origin` remote. Verify that the server can fetch without prompting.
6. Push the workflow and app files to `main`. In **Actions → Test and deploy LandGroup**, confirm that the tests pass and the deploy job requests a Passenger restart. Use **Run workflow** from `main` to retry.

## Deployment and recovery

The LandGroup Actions key uses a forced SSH command installed as `~/.ssh/landgroup_ci_entrypoint` on cPanel. Its source is `deploy/cpanel-ssh-entrypoint.sh`. The entrypoint accepts only the configured LandGroup target and runs the deployment script from a commit reachable from `origin/main`. Keep the server copy in sync if the workflow's SSH command changes.

The deploy job uses SSH to back up the configured SQLite database to `$HOME/landgroup-db-backups` and fast-forward the server to the commit that passed CI. It installs the web dependencies from `requirements-deploy.txt` with the Django 5.2 version tested in CI, runs Django deployment checks and migrations, collects static files, and touches `tmp/restart.txt` to reload Passenger. The server needs outbound access to GitHub and PyPI. Review available disk space and keep the database backups private.

Deployment runs in place. If a command fails, subsequent steps stop. Earlier steps may already have updated the checkout, installed dependencies, or applied migrations. Review the failed step before rerunning the workflow. For a code rollback, use a revert commit after checking migration compatibility.

After the first successful run, open the live website and confirm that the Treasurer and member screens load. The pipeline performs server-side checks but does not make an authenticated request to the public site.

## Automatic fine schedule

Configure a daily cPanel cron job after deploying the automatic-fine feature. Use the same virtual environment and application path as the web application:

```bash
cd /home/farmsnva/Landgroup && /home/farmsnva/virtualenv/Landgroup/3.11/bin/python manage.py reconcile_automatic_fines
```

Running it daily shortly after the configured weekly cutoff is sufficient. The command is idempotent, and Fine Management also reconciles when the Treasurer opens the page. On its first run, automation starts with the weekly period containing that run and does not create older historical candidates.
