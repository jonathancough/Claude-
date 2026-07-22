# Garmin → Claude nightly check-in pipeline (Jon's 70.3 setup)

Goal: your watch's workouts AND recovery data (sleep, HRV, resting HR, body
battery, stress, training readiness) flow automatically to a private GitHub
repo every morning, where Claude's 10pm check-in reads them.

Pipeline: Garmin watch → Garmin Connect → GitHub Actions (this script, read-only)
→ private repo `garmin/` folder → Claude nightly check-in.

Built on the open-source python-garminconnect library by cyberjunky
(https://github.com/cyberjunky/python-garminconnect). Read-only — never writes
to your Garmin account.

## What's in this bundle

- `sync_garmin.py` — the sync script
- `requirements.txt` — its one dependency
- `garmin-sync.yml` — the GitHub Actions workflow (daily cloud run)

## Setup — do this on YOUR computer (needs a real terminal for the hidden password prompt)

The easy way: open Claude Code on your computer in a folder containing these
files and paste the prompt at the bottom of this README. It does everything and
only stops to ask for your Garmin login.

The manual way:

1. Create a PRIVATE GitHub repo (e.g. `garmin-ai`). Private matters — this is
   your health data.
2. Put `sync_garmin.py` and `requirements.txt` in the repo root, and
   `garmin-sync.yml` at `.github/workflows/garmin-sync.yml`.
3. On your computer: `pip install -r requirements.txt`
4. One-time login (only time you type your password, hidden prompt, 2FA
   supported): `python sync_garmin.py --login`
5. Test it: `python sync_garmin.py --days 3 --dry-run`
6. Bundle the login token for the cloud: `python sync_garmin.py --export-ci-token`
   → open `garmin-ci-token.txt`, copy its contents into a repo secret named
   `GARMIN_TOKEN_B64` (repo Settings → Secrets and variables → Actions), then
   DELETE the file.
7. Push everything, open the repo's Actions tab, run "garmin-sync" once
   manually, confirm it goes green and a `garmin/` folder appears in the repo.

## Connect it to Claude

Create a fine-grained personal access token that can ONLY read this one repo:
GitHub → Settings → Developer settings → Fine-grained tokens → Generate new
token → Repository access: "Only select repositories" → pick your garmin repo →
Permissions: Contents = Read-only. Set an expiry past Oct 17, 2026.

Then tell Claude (in the Cowork conversation) the repo name (username/repo) and
paste that token. Claude updates the nightly 10pm check-in to pull the latest
`garmin/` files before messaging you.

Security notes: the fine-grained token can read only this repo and nothing
else. Never share `garmin-ci-token.txt` or commit it — it is a ~1-year Garmin
login credential. If Garmin changes their login flow and the Action goes red:
`pip install -U garminconnect`, re-run `--login` and `--export-ci-token`, and
update the secret.

## Paste-this-into-Claude-Code prompt (on your computer)

I have a folder with sync_garmin.py, requirements.txt, garmin-sync.yml and this
README. Follow the README's manual steps for me end to end: create a private
GitHub repo called garmin-ai (use the gh CLI, help me install/authenticate it if
needed), put the files in place with the workflow at
.github/workflows/garmin-sync.yml, install the requirements, then stop and tell
me to run `python sync_garmin.py --login` myself in the terminal so my password
stays in a hidden prompt — never ask me to type my password into the chat. After
I confirm login worked, run the dry-run test and show me the output, run
--export-ci-token, add the file's contents as the GARMIN_TOKEN_B64 repo secret
(then delete the file), push everything, trigger the workflow once, and confirm
it's green. Finally, walk me through creating a fine-grained read-only GitHub
token for just this repo so I can hand it to my Claude coach in Cowork.
