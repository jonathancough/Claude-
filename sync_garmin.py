#!/usr/bin/env python3
"""Pull your own Garmin data (activities + recovery) into AI-readable files.

Built on the open-source python-garminconnect library by cyberjunky:
https://github.com/cyberjunky/python-garminconnect

Read-only: this script never writes anything back to your Garmin account.

Security model:
- Your password is typed once into a hidden prompt (getpass), never stored,
  never placed in an environment variable, never printed back.
- The login step refuses to run anywhere the password cannot be hidden
  (no real terminal).
- The saved login token (~1 year) lives in a private folder and is never
  printed to the screen.

Usage:
  python sync_garmin.py --login              # one-time interactive login
  python sync_garmin.py --days 3 --dry-run   # test: print, write nothing
  python sync_garmin.py --days 7             # sync last 7 days to ./garmin
  python sync_garmin.py --export-ci-token    # bundle token for GitHub Actions
"""

import argparse
import base64
import datetime as dt
import getpass
import io
import json
import os
import re
import sys
import tarfile
from pathlib import Path

TOKENSTORE = Path(os.environ.get("GARMIN_TOKENSTORE", Path.home() / ".garminconnect"))
CI_TOKEN_ENV = "GARMIN_TOKEN_B64"
CI_TOKEN_FILE = "garmin-ci-token.txt"


# ---------------------------------------------------------------- login / auth
def _require_hidden_prompt():
    if not sys.stdin.isatty():
        sys.exit(
            "Refusing to log in: no real terminal detected, so your password "
            "could not be hidden while you type. Run this from Terminal "
            "(Mac/Linux) or PowerShell/cmd (Windows)."
        )


def do_login():
    from garminconnect import Garmin

    _require_hidden_prompt()
    email = input("Garmin email: ").strip()
    password = getpass.getpass("Garmin password (hidden, nothing will show): ")

    def prompt_mfa():
        return input("Garmin 2FA code (from your email/app): ").strip()

    garmin = Garmin(email=email, password=password, prompt_mfa=prompt_mfa)
    garmin.login()
    del password
    TOKENSTORE.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(TOKENSTORE, 0o700)
    except OSError:
        pass
    garmin.garth.dump(str(TOKENSTORE))
    print(f"Login OK. Token saved privately (valid ~1 year). Store: {TOKENSTORE}")


def export_ci_token():
    if not TOKENSTORE.exists():
        sys.exit("No token store found. Run --login first.")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        tar.add(TOKENSTORE, arcname=".")
    Path(CI_TOKEN_FILE).write_text(base64.b64encode(buf.getvalue()).decode())
    print(
        f"Wrote {CI_TOKEN_FILE}. Paste its contents into your GitHub secret "
        f"'{CI_TOKEN_ENV}', then DELETE the file. Never share or commit it."
    )


def _restore_ci_token():
    b64 = os.environ.get(CI_TOKEN_ENV)
    if not b64:
        return False
    TOKENSTORE.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(b64)), mode="r:gz") as tar:
        tar.extractall(TOKENSTORE)  # noqa: S202 - our own token archive
    return True


def get_client():
    from garminconnect import Garmin

    if not TOKENSTORE.exists() or not any(TOKENSTORE.iterdir()):
        if not _restore_ci_token():
            sys.exit("Not logged in. Run: python sync_garmin.py --login")
    garmin = Garmin()
    garmin.login(str(TOKENSTORE))
    return garmin


# ------------------------------------------------------------------- fetching
def _safe(fn, *args, default=None):
    try:
        return fn(*args)
    except Exception:
        return default


def fetch_wellness(garmin, day: str) -> dict:
    w = {"date": day}

    sleep = _safe(garmin.get_sleep_data, day, default={}) or {}
    daily = sleep.get("dailySleepDTO") or {}
    secs = daily.get("sleepTimeSeconds")
    w["sleep_hours"] = round(secs / 3600, 1) if secs else None
    score = daily.get("sleepScores") or {}
    w["sleep_score"] = (score.get("overall") or {}).get("value")

    hrv = _safe(garmin.get_hrv_data, day, default={}) or {}
    w["hrv_last_night_avg"] = (hrv.get("hrvSummary") or {}).get("lastNightAvg")
    w["hrv_status"] = (hrv.get("hrvSummary") or {}).get("status")

    rhr = _safe(garmin.get_rhr_day, day, default={}) or {}
    metrics = ((rhr.get("allMetrics") or {}).get("metricsMap") or {}).get(
        "WELLNESS_RESTING_HEART_RATE"
    ) or []
    w["resting_hr"] = metrics[0].get("value") if metrics else None

    bb = _safe(garmin.get_body_battery, day, default=[]) or []
    levels = []
    for entry in bb:
        for point in entry.get("bodyBatteryValuesArray") or []:
            if isinstance(point, (list, tuple)) and len(point) >= 2 and point[1] is not None:
                levels.append(point[1])
    w["body_battery_low"] = min(levels) if levels else None
    w["body_battery_high"] = max(levels) if levels else None

    stress = _safe(garmin.get_stress_data, day, default={}) or {}
    w["stress_avg"] = stress.get("avgStressLevel")

    summary = _safe(garmin.get_user_summary, day, default={}) or {}
    w["steps"] = summary.get("totalSteps")

    tr = _safe(garmin.get_training_readiness, day, default=None)
    if isinstance(tr, list):
        tr = tr[0] if tr else {}
    w["training_readiness"] = (tr or {}).get("score")
    return w


def fetch_activities(garmin, start: str, end: str) -> list:
    acts = _safe(garmin.get_activities_by_date, start, end, default=[]) or []
    out = []
    for a in acts:
        km = (a.get("distance") or 0) / 1000
        secs = a.get("duration") or 0
        out.append(
            {
                "id": a.get("activityId"),
                "date": (a.get("startTimeLocal") or "")[:10],
                "start": a.get("startTimeLocal"),
                "name": a.get("activityName"),
                "type": (a.get("activityType") or {}).get("typeKey"),
                "distance_km": round(km, 2),
                "duration_min": round(secs / 60, 1),
                "avg_hr": a.get("averageHR"),
                "max_hr": a.get("maxHR"),
                "calories": a.get("calories"),
                "elev_gain_m": a.get("elevationGain"),
                "avg_pace_min_per_km": round((secs / 60) / km, 2) if km > 0.05 else None,
            }
        )
    return out


# -------------------------------------------------------------------- writing
def _slug(text):
    return re.sub(r"[^a-z0-9]+", "-", (text or "activity").lower()).strip("-")[:40]


def wellness_md(w):
    fmt = lambda v, unit="": f"{v}{unit}" if v is not None else "no data"
    bb = (
        f"{w['body_battery_low']} -> {w['body_battery_high']}"
        if w.get("body_battery_low") is not None
        else "no data"
    )
    hrv = fmt(w.get("hrv_last_night_avg"), " ms")
    if w.get("hrv_status"):
        hrv += f" ({w['hrv_status'].lower()})"
    sleep = fmt(w.get("sleep_hours"), " h")
    if w.get("sleep_score") is not None:
        sleep += f" (score {w['sleep_score']})"
    return (
        f"# Garmin wellness {w['date']}\n"
        f"- Resting HR: {fmt(w.get('resting_hr'), ' bpm')}\n"
        f"- HRV (overnight): {hrv}\n"
        f"- Sleep: {sleep}\n"
        f"- Body battery: {bb}\n"
        f"- Stress (avg): {fmt(w.get('stress_avg'))}\n"
        f"- Steps: {fmt(w.get('steps'))}\n"
        f"- Training readiness: {fmt(w.get('training_readiness'))}\n"
    )


def activity_md(a):
    lines = [f"# {a['date']} {a.get('name') or a.get('type')}"]
    lines.append(f"- Type: {a.get('type')}")
    if a.get("distance_km"):
        lines.append(f"- Distance: {a['distance_km']} km")
    lines.append(f"- Duration: {a.get('duration_min')} min")
    if a.get("avg_pace_min_per_km"):
        lines.append(f"- Avg pace: {a['avg_pace_min_per_km']} min/km")
    if a.get("avg_hr"):
        lines.append(f"- Heart rate: avg {a['avg_hr']}, max {a.get('max_hr')}")
    if a.get("elev_gain_m"):
        lines.append(f"- Elevation gain: {round(a['elev_gain_m'])} m")
    if a.get("calories"):
        lines.append(f"- Calories: {a['calories']}")
    return "\n".join(lines) + "\n"


def write_files(out_dir: Path, wellness: list, activities: list):
    daily_dir = out_dir / "daily"
    act_dir = out_dir / "activities"
    daily_dir.mkdir(parents=True, exist_ok=True)
    act_dir.mkdir(parents=True, exist_ok=True)

    for w in wellness:
        (daily_dir / f"{w['date']}.md").write_text(wellness_md(w))
    for a in activities:
        (act_dir / f"{a['date']}-{_slug(a.get('name'))}-{a['id']}.md").write_text(activity_md(a))

    store_path = out_dir / "data.json"
    store = {"wellness": {}, "activities": {}}
    if store_path.exists():
        try:
            store = json.loads(store_path.read_text())
        except json.JSONDecodeError:
            pass
    for w in wellness:
        store.setdefault("wellness", {})[w["date"]] = w
    for a in activities:
        store.setdefault("activities", {})[str(a["id"])] = a
    store["last_sync"] = dt.datetime.now().isoformat(timespec="seconds")
    store_path.write_text(json.dumps(store, indent=2))


def post_to_endpoint(wellness, activities):
    import urllib.request

    url = os.environ.get("GARMIN_INGEST_URL")
    secret = os.environ.get("GARMIN_INGEST_SECRET")
    if not url:
        sys.exit("--sink supabase needs GARMIN_INGEST_URL (and a secret) set.")
    body = json.dumps({"wellness": wellness, "activities": activities}).encode()
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {secret}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        print(f"POST {url} -> {resp.status}")


# ----------------------------------------------------------------------- main
def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--login", action="store_true", help="one-time interactive Garmin login")
    p.add_argument("--export-ci-token", action="store_true", help="bundle token for GitHub Actions")
    p.add_argument("--days", type=int, default=3, help="how many days back to sync (default 3)")
    p.add_argument("--dry-run", action="store_true", help="print results, write nothing")
    p.add_argument("--sink", choices=["files", "supabase"], default="files")
    p.add_argument("--out", default="./garmin", help="output folder for --sink files")
    args = p.parse_args()

    if args.login:
        return do_login()
    if args.export_ci_token:
        return export_ci_token()

    garmin = get_client()
    today = dt.date.today()
    start = today - dt.timedelta(days=args.days - 1)
    days = [(start + dt.timedelta(days=i)).isoformat() for i in range(args.days)]

    print(f"Syncing {days[0]} .. {days[-1]} (read-only)")
    wellness = [fetch_wellness(garmin, d) for d in days]
    activities = fetch_activities(garmin, days[0], days[-1])

    if args.dry_run:
        for w in wellness:
            print("\n" + wellness_md(w))
        for a in activities:
            print("\n" + activity_md(a))
        print(f"\nDry run: {len(wellness)} wellness days, {len(activities)} activities. Nothing written.")
        return

    if args.sink == "files":
        out = Path(args.out)
        write_files(out, wellness, activities)
        print(f"Wrote {len(wellness)} daily notes and {len(activities)} activity notes to {out}/")
    else:
        post_to_endpoint(wellness, activities)


if __name__ == "__main__":
    main()
