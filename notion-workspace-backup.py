#!/usr/bin/env python3
"""Notion workspace backup via internal export API (token_v2 + file_token).

Notion changed this flow around Jan 2025: getTasks no longer returns an
exportURL. Instead, after the task reaches state=="success" you have to poll
getNotificationLogV2 for an "export-completed" activity and read the
download link from there. Downloading that link requires a *different*
cookie (file_token), not token_v2.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

# --- Credentials ---
# Where token_v2/file_token come from: this file, or NOTION_TOKEN_V2 /
# NOTION_FILE_TOKEN env vars (env vars win if both are set).
CREDENTIALS_FILE = Path.home() / ".notion-workspace-backup.json"
ENV_VAR_TOKEN = "NOTION_TOKEN_V2"
ENV_VAR_FILETOKEN = "NOTION_FILE_TOKEN"

# --- Export options ---
# Match Notion's export dialog. EXPORT_TYPE: "markdown" or "html".
# COLLECTION_VIEW_EXPORT_TYPE: "currentView" or "all". INCLUDE_CONTENTS:
# "everything" or "no_files". CREATE_FOLDERS_FOR_SUBPAGES: True or False.
# TIME_ZONE/LOCALE: required but not in the dialog; any IANA zone name works.
EXPORT_TYPE = "markdown"
COLLECTION_VIEW_EXPORT_TYPE = "currentView"
INCLUDE_CONTENTS = "everything"
CREATE_FOLDERS_FOR_SUBPAGES = True
TIME_ZONE = "UTC"
LOCALE = "en"

# --- Backup destination ---
# BACKUP_DIR is always written. SYNC_DIR is an optional second copy, empty
# by default. See README Setup step 1 for path options.
WORK_DIR = Path(__file__).resolve().parent / "backups"
BACKUP_DIR = WORK_DIR / "latest"
SYNC_DIR = ""

# --- Logging ---
# One line per run in this file — OK or FAILED with the reason.
LOG_FILE = Path(__file__).resolve().parent / "backup-log.txt"

# --- Workspace ---
# Leave empty to auto-pick (works if you have exactly one workspace).
SPACE_ID = ""

# --- Internal tuning, not meant to be edited ---
API_BASE = "https://www.notion.so/api/v3"
POLL_INTERVAL_SECONDS = 10
POLL_TIMEOUT_SECONDS = 30 * 60 * 60  # Notion's own ceiling: exports can take up to 30 hours
NOTIFICATION_MAX_ATTEMPTS = 180
NOTIFICATION_POLL_INTERVAL_SECONDS = 60  # 3 hours total — a large export can be slow to show up here too
API_TIMEOUT_SECONDS = 30
DOWNLOAD_TIMEOUT_SECONDS = 60


def setup_hint() -> str:
    return (
        f'Create {CREDENTIALS_FILE} with content: {{"token_v2": "...", "file_token": "..."}}\n'
        "Both values come from Chrome DevTools > Application > Cookies > notion.so. On macOS/Linux "
        "this script refuses to run if that file is readable by anyone else (chmod 600 it); Windows "
        "has no equivalent check, so keep it somewhere only your account can read.\n"
        f"Alternatively set the {ENV_VAR_TOKEN} and {ENV_VAR_FILETOKEN} environment variables."
    )


def read_credentials() -> tuple[str, str]:
    """Env vars if both are set, otherwise the 0600 JSON file."""
    env_token = (os.environ.get(ENV_VAR_TOKEN) or "").strip()
    env_file_token = (os.environ.get(ENV_VAR_FILETOKEN) or "").strip()
    if env_token and env_file_token:
        return env_token, env_file_token

    if not CREDENTIALS_FILE.exists():
        sys.exit(f"[notion-workspace-backup] no credentials found.\n{setup_hint()}")

    # Refuse a secret accessible to group/other, the way ssh refuses a loose private key.
    if os.name == "posix" and (CREDENTIALS_FILE.stat().st_mode & 0o077):
        sys.exit(
            f"[notion-workspace-backup] {CREDENTIALS_FILE} is readable by other users. "
            f"Fix it with: chmod 600 {CREDENTIALS_FILE}"
        )

    try:
        data = json.loads(CREDENTIALS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        sys.exit(f"[notion-workspace-backup] could not read {CREDENTIALS_FILE}: {e}\n{setup_hint()}")

    token = str(data.get("token_v2") or "").strip()
    file_token = str(data.get("file_token") or "").strip()
    missing = [k for k, v in (("token_v2", token), ("file_token", file_token)) if not v]
    if missing:
        sys.exit(
            f"[notion-workspace-backup] {CREDENTIALS_FILE} is missing: {', '.join(missing)}\n{setup_hint()}"
        )
    return token, file_token


def api_post(path: str, token: str, body: dict) -> dict:
    # Always uses token_v2; file_token is only used by download_zip.
    req = urllib.request.Request(
        f"{API_BASE}/{path}",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Cookie": f"token_v2={token}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=API_TIMEOUT_SECONDS) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        if e.code == 401:
            sys.exit(
                "[notion-workspace-backup] 401 Unauthorized. token_v2 expired. Grab a fresh one from "
                "Chrome DevTools > Application > Cookies > notion.so and replace it in "
                f"{CREDENTIALS_FILE}."
            )
        sys.exit(f"[notion-workspace-backup] API error on {path}: {e.code} {e.read()[:500]}")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        # Covers a dead connection or a malformed credential (e.g. an embedded newline).
        sys.exit(f"[notion-workspace-backup] network error calling {path}: {e}")


def list_spaces(token: str) -> list[tuple[str, str | None]]:
    data = api_post("getSpaces", token, {})
    spaces = []
    try:
        for user_data in data.values():
            for space_id, entry in user_data.get("space", {}).items():
                name = None
                value = entry.get("value") if isinstance(entry, dict) else None
                if isinstance(value, dict):
                    inner = value.get("value", value)
                    name = inner.get("name")
                spaces.append((space_id, name))
    except (AttributeError, TypeError) as e:
        sys.exit(f"[notion-workspace-backup] unexpected getSpaces response shape: {e}")
    return spaces


def get_space_id(token: str) -> str:
    if SPACE_ID:
        return SPACE_ID
    spaces = list_spaces(token)
    if not spaces:
        sys.exit("[notion-workspace-backup] could not find any workspace in getSpaces response")
    if len(spaces) == 1:
        return spaces[0][0]
    width = max(len(name or "(unnamed)") for _, name in spaces)
    listing = "\n".join(f"  {(name or '(unnamed)'):<{width}}  {sid}" for sid, name in spaces)
    sys.exit(
        "[notion-workspace-backup] found more than one workspace on this account, and\n"
        "backing up the wrong one is the kind of mistake you notice far too late,\n"
        "so pick one explicitly:\n\n"
        f"{listing}\n\n"
        "Copy the id you want into the SPACE_ID line near the top of this script:\n\n"
        f"  {Path(__file__).resolve()}\n\n"
        "so it reads:\n\n"
        f"    SPACE_ID = {spaces[0][0]!r}\n\n"
        "then run this again."
    )


def enqueue_export(token: str, space_id: str) -> str:
    # Notion's own client also sends preferredViewMap/triggerSource/exportJobId; not needed here.
    body = {
        "task": {
            "eventName": "exportSpace",
            "request": {
                "spaceId": space_id,
                "exportOptions": {
                    "exportType": EXPORT_TYPE,
                    "timeZone": TIME_ZONE,
                    "locale": LOCALE,
                    "collectionViewExportType": COLLECTION_VIEW_EXPORT_TYPE,
                    "includeContents": INCLUDE_CONTENTS,
                    "flattenExportFiletree": not CREATE_FOLDERS_FOR_SUBPAGES,
                },
                "shouldExportComments": False,
            },
        }
    }
    result = api_post("enqueueTask", token, body)
    try:
        return result["taskId"]
    except (KeyError, TypeError) as e:
        sys.exit(f"[notion-workspace-backup] unexpected enqueueTask response shape: {e}")


def wait_for_task_success(token: str, task_id: str) -> None:
    deadline = time.time() + POLL_TIMEOUT_SECONDS
    while time.time() < deadline:
        data = api_post("getTasks", token, {"taskIds": [task_id]})
        results = data.get("results") or []
        if not results:
            time.sleep(POLL_INTERVAL_SECONDS)
            continue
        state = results[0].get("state")
        if state == "success":
            return
        if state == "failure":
            sys.exit(f"[notion-workspace-backup] export task failed: {results[0]}")
        time.sleep(POLL_INTERVAL_SECONDS)
    sys.exit(f"[notion-workspace-backup] export task timed out after {POLL_TIMEOUT_SECONDS}s")


def find_export_download_url(token: str, space_id: str, started_after_ms: int) -> str:
    body = {"spaceId": space_id, "size": 20, "type": "unread_and_read", "variant": "no_grouping"}
    for attempt in range(NOTIFICATION_MAX_ATTEMPTS):
        if attempt > 0:
            print(f"[notion-workspace-backup] waiting {NOTIFICATION_POLL_INTERVAL_SECONDS}s for export-completed notification...")
            time.sleep(NOTIFICATION_POLL_INTERVAL_SECONDS)

        data = api_post("getNotificationLogV2", token, body)
        record_map = data.get("recordMap") or {}
        activity_map = record_map.get("activity")
        activities = activity_map.values() if isinstance(activity_map, dict) else []

        matches = []
        for activity_entry in activities:
            if not isinstance(activity_entry, dict):
                continue
            value = activity_entry.get("value")
            value = value.get("value") if isinstance(value, dict) else None
            if not isinstance(value, dict) or value.get("type") != "export-completed":
                continue
            try:
                ts = int(value.get("start_time", 0))
            except (ValueError, TypeError):
                continue
            if ts >= started_after_ms - 5000:
                matches.append((ts, value))

        if matches:
            _, best = max(matches, key=lambda pair: pair[0])
            edits = best.get("edits") or []
            if isinstance(edits, list) and edits and isinstance(edits[0], dict) and edits[0].get("link"):
                return str(edits[0]["link"])

    sys.exit(
        "[notion-workspace-backup] no export-completed notification with a download link showed up "
        f"after {NOTIFICATION_MAX_ATTEMPTS} attempts"
    )


def download_zip(file_token: str, export_url: str, dest: Path) -> None:
    req = urllib.request.Request(export_url, headers={"Cookie": f"file_token={file_token}"})
    try:
        with urllib.request.urlopen(req, timeout=DOWNLOAD_TIMEOUT_SECONDS) as resp, open(dest, "wb") as f:
            while chunk := resp.read(1024 * 1024):
                f.write(chunk)
    except urllib.error.HTTPError as e:
        dest.unlink(missing_ok=True)
        if e.code == 401:
            sys.exit(
                "[notion-workspace-backup] 401 Unauthorized. file_token expired. Grab a fresh one from "
                "Chrome DevTools > Application > Cookies > notion.so and replace it in "
                f"{CREDENTIALS_FILE}."
            )
        sys.exit(f"[notion-workspace-backup] download failed: HTTP {e.code} {e.reason} {e.read()[:500]}")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        dest.unlink(missing_ok=True)
        sys.exit(f"[notion-workspace-backup] download failed: {e}")

    # Confirm it's actually a zip before trusting the download.
    if not zipfile.is_zipfile(dest):
        dest.unlink(missing_ok=True)
        sys.exit(f"[notion-workspace-backup] downloaded file at {dest} is not a valid zip, discarding it")


def clear_and_recreate(dir_path: Path, what: str) -> None:
    # Require the parent to already exist so an unmounted external drive or network
    # share fails loudly here instead of silently getting a fresh local directory tree.
    # Raises (not sys.exit) so each caller's own except OSError adds its own context —
    # sync_backup in particular needs to say the primary backup already succeeded.
    if not dir_path.parent.exists():
        raise FileNotFoundError(
            f"{what} parent directory {dir_path.parent} doesn't exist "
            f"— is the drive or network share mounted?"
        )
    if dir_path.exists():
        shutil.rmtree(dir_path)
    dir_path.mkdir(parents=True)


def stage_backup(zip_path: Path) -> Path:
    # BACKUP_DIR stays untouched until the new zip is validated — no partial file for a sync client to catch.
    try:
        clear_and_recreate(BACKUP_DIR, "BACKUP_DIR")
        staged = BACKUP_DIR / zip_path.name
        # shutil.move(), not Path.replace() — replace() fails across filesystems, a real risk once BACKUP_DIR points at an external drive.
        shutil.move(str(zip_path), str(staged))
    except OSError as e:
        sys.exit(f"[notion-workspace-backup] could not stage backup to {BACKUP_DIR}: {e}")
    return staged


def sync_backup(staged: Path) -> None:
    if not SYNC_DIR:
        return
    sync_dir = Path(SYNC_DIR)
    try:
        clear_and_recreate(sync_dir, "SYNC_DIR")
        # copy2, not move — BACKUP_DIR keeps its own copy; this is a duplicate.
        shutil.copy2(str(staged), str(sync_dir / staged.name))
    except OSError as e:
        sys.exit(
            f"[notion-workspace-backup] backup saved to {staged}, but copying "
            f"to SYNC_DIR ({sync_dir}) failed: {e}"
        )


def main() -> None:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    token, file_token = read_credentials()

    print("[notion-workspace-backup] resolving spaceId...")
    space_id = get_space_id(token)

    started_after_ms = int(time.time() * 1000)
    print(f"[notion-workspace-backup] spaceId={space_id}, enqueueing export...")
    task_id = enqueue_export(token, space_id)

    print(f"[notion-workspace-backup] taskId={task_id}, polling for task success...")
    wait_for_task_success(token, task_id)

    print("[notion-workspace-backup] task succeeded, waiting for export-completed notification...")
    export_url = find_export_download_url(token, space_id, started_after_ms)

    zip_path = WORK_DIR / f"notion-export-{datetime.now():%Y%m%d-%H%M%S}.zip"
    print(f"[notion-workspace-backup] downloading to {zip_path}...")
    download_zip(file_token, export_url, zip_path)

    staged = stage_backup(zip_path)
    print(f"[notion-workspace-backup] done. Backup at {staged}")

    sync_backup(staged)
    if SYNC_DIR:
        print(f"[notion-workspace-backup] also synced to {SYNC_DIR}")


if __name__ == "__main__":
    status = "FAILED — interrupted"
    try:
        main()
    except SystemExit as e:
        status = f"FAILED — {e.code}"
        raise
    except Exception as e:
        status = f"FAILED — {type(e).__name__}: {e}"
        raise
    else:
        status = "OK — " + ("local backup + sync done" if SYNC_DIR else "backup done")
    finally:
        # Some sys.exit() messages span multiple lines; keep this file one line per run.
        line = " ".join(str(status).split())
        with open(LOG_FILE, "a", encoding="utf-8") as log_file:
            log_file.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {line}\n")
