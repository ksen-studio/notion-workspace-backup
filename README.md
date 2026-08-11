# notion-workspace-backup

This tool replaces Notion's manual workspace export with a command you run
yourself. Every export setting available in that UI dialog has a matching
parameter here. Combined with launchd (see Scheduling below), it backs up on a
schedule and saves each export to a local folder. One Python file,
using only the standard library. Developed and tested on macOS only.

## Credit

Notion has no scheduled backup. I keep things that matter in it but don't
reliably remember to back them up. Looking for a fix, I found [Shayan's post
on automating Notion
backups](https://blog.shayan.eu/automate-your-notion-backups) and his Go tool
[5hay/notionbackup](https://github.com/5hay/notionbackup). His method drives
Notion's internal export API from cron and pushes the result into an
encrypted rclone remote. See his post for the full method.

## What's different

Testing his method, I found parts of it no longer worked. I also wanted a
different export scope, so this ended up different enough from the original
to be its own repository:

- `getTasks` no longer returns a download URL when the export succeeds. The
  link now arrives through the notification feed instead: poll
  `getNotificationLogV2` for an `export-completed` entry and read the link
  from `edits[0].link`.
- That link needs a `file_token` cookie to download, not `token_v2`. It's a
  separate, non-interchangeable cookie from the one used to queue the export.
- The original downloads one page at a time, recursively. I'm used to
  backing up the whole workspace in one go, so this tool exports the whole
  workspace (`eventName: "exportSpace"`) instead of one page at a time
  (`exportBlock`), the same call Notion's own "Export all workspace
  content" button makes.
- This method isn't encrypted. One more password to remember felt like
  too much hassle, so I left it out.

## Security

Read this part before you copy any cookies.

`token_v2` is a session credential, not an API key. Anyone holding it is signed
into your Notion account as you, without your password and without your second
factor. `file_token` is narrower but opens the files in your workspace.

Treat both the way you treat a password:

- Do not commit them.
- Do not paste them into a chat, an issue, or a support ticket.
- Do not hand them to a third party service that offers to validate them.
- Do not put them on a machine you share.

Logging out of Notion should invalidate both. That's also how you'd
revoke them if a value ends up somewhere it should not be.

This script keeps both values in one `0600` file in your home directory
and reads it at runtime. `0600` means only your account can read or write
it, and on macOS and Linux the script refuses to start if that's not
the case. Windows has no equivalent permission bit, so that check is
skipped there. Put the file somewhere only your account can read, and
consider the environment variable route instead. The credentials never
go near this repository.

## Setup

**1. Pick where the backup lands.**

`BACKUP_DIR` at the top of `notion-workspace-backup.py` defaults to
`backups/latest/` right next to the script. Everything this tool produces
stays in its own folder, nothing scattered elsewhere on disk. This copy is
always written; there's no way to turn it off.

This script also has a second, optional path for an extra copy. Point
`SYNC_DIR` at wherever you want that copy to land: an external drive, a
mounted network server, or a folder already synced by iCloud or Google
Drive for a remote backup. Whatever you point it at, it gets the same
clear-then-replace treatment as `BACKUP_DIR`: one current copy, not an
accumulating pile. Empty by default; `BACKUP_DIR` alone is enough for most
personal use.

**2. Both cookies.**

Log into notion.so in Chrome. Right-click anywhere on the page and choose
**Inspect** to open DevTools (or press Cmd+Option+I on Mac, F12 on
Windows/Linux). In the panel that opens, go to the **Application** tab, then
**Cookies** in the left sidebar, then click `https://app.notion.com`. That
shows a table of cookies. Find the rows named `token_v2` and `file_token` and
copy their values from the Value column.

If `file_token` isn't there yet, open any page and export it (top-right
**···** menu → **Export**). That's enough to make it appear. Reload
(DevTools' cookie panel doesn't auto-refresh) to see it.

**3. Put them in a credentials file.**

The credentials file does **not** live in this folder. It goes in your home
directory, and its name starts with a dot. Two changes from the template's
name, both easy to skim past, so spelled out:

| | Template, shipped in this repo | Real file you create |
|---|---|---|
| Where | this folder | your home directory (`~`) |
| Name | `notion-workspace-backup.json.example` | `.notion-workspace-backup.json` |
| Leading dot | no | **yes** |

Copy it into place and lock the permissions down. This one command does both
the move and the rename:

```
cp notion-workspace-backup.json.example ~/.notion-workspace-backup.json
chmod 600 ~/.notion-workspace-backup.json
```

Then open `~/.notion-workspace-backup.json` and replace the two placeholder
values with the cookies you copied:

```json
{"token_v2": "...", "file_token": "..."}
```

Finder hides dotfiles by default. Press Cmd+Shift+. to show them, or open the
path directly from your editor.

Keeping the credentials file outside the project folder means copying,
zipping, or sharing this folder can never carry it along. When the cookies
expire, replace both values in this same file.

If you would rather not keep a file, set `NOTION_TOKEN_V2` and
`NOTION_FILE_TOKEN` as environment variables instead. When both are set they
take precedence over the file.

**4. Export options.**

Notion's export dialog exposes four choices. They map to four constants at
the top of the file:

| Dialog control | Constant | Notion UI options | Value here |
|---|---|---|---|
| Export format | `EXPORT_TYPE` | Markdown & CSV, HTML | `"markdown"`, `"html"` |
| Database views | `COLLECTION_VIEW_EXPORT_TYPE` | Current view, Default view | `"currentView"`, `"all"` |
| Page content | `INCLUDE_CONTENTS` | Everything, Exclude files and images | `"everything"`, `"no_files"` |
| Create folders for subpages | `CREATE_FOLDERS_FOR_SUBPAGES` | On, Off | `True`, `False` |

Two more constants, `TIME_ZONE` and `LOCALE`, sit just above those four.
Notion's web client normally fills these in from your account settings,
not from the export dialog. This script has to supply them itself, so
they can't be left empty.

They only affect date formatting inside the exported files, not what gets
exported. The neutral defaults (`"UTC"`, `"en"`) are fine to leave as-is;
set them to your own if you want locally-formatted dates.

**5. Pick the workspace.**

`SPACE_ID` picks which workspace gets exported. Leave it empty and run the
script once. With a single workspace it just picks that one and carries
on. With more than one it lists them and stops:

```
[notion-workspace-backup] found more than one workspace on this account, and
backing up the wrong one is the kind of mistake you notice far too late,
so pick one explicitly:

  Acme Inc  3f29b7a1-...
  Personal  7d84e210-...

Copy the id you want into the SPACE_ID line near the top of this script:

  /path/to/notion-workspace-backup.py

so it reads:

    SPACE_ID = '3f29b7a1-...'

then run this again.
```

(Illustrative. Real output shows full, untruncated ids.)

Copy the id you want into `SPACE_ID` and run it again. Nothing is exported on
this first run. It stops before queueing anything.

## Running it

### The backup script

Run the script directly:

```
python3 notion-workspace-backup.py
```

Each run downloads a dated zip into `backups/`, verifies the zip opens,
then empties `BACKUP_DIR` (`backups/latest/` by default) and moves the
new zip in. Nothing is cleared until the replacement is ready, so if the
run is interrupted before then (network drops, laptop sleeps, whatever)
the existing backup in `BACKUP_DIR` is untouched. If `SYNC_DIR` is set,
the same file is then copied there too, clearing it first the same way.

It also appends one line to `backup-log.txt` next to the script on every
run, `OK` or `FAILED` with the reason.

`backups/` is gitignored, so nothing you download ends up tracked.

### The test script

`test-notion-workspace-backup.py` is a small, optional check for the
same credentials file you just set up:

- Env vars take priority over the file when both are set.
- A correctly set up file works.
- No credentials file at all causes it to stop.
- Permissions that are too loose get rejected on macOS and Linux.
  Windows has no permission bit to check, so this one doesn't apply
  there.
- A missing key gets rejected.
- Invalid JSON gets rejected.

All fake values. It never touches your real account. Run it with
`python3 test-notion-workspace-backup.py`. `6/6 passed` means
everything's handled correctly.

## Scheduling

This script only handles the backup. Scheduling uses launchd, the
scheduler built into macOS.

If the Mac is asleep at the scheduled backup time, launchd runs the
backup as soon as it wakes. But if the Mac is fully shut down at that
time, the backup is skipped, and the next one runs on its regular
schedule.

Open a terminal and `cd` into this folder, the one holding
`notion-workspace-backup.py`. Paste this whole block. It writes the
schedule to `~/Library/LaunchAgents/`, the folder macOS reads per-user
background jobs from:

```bash
cat > ~/Library/LaunchAgents/local.notion-workspace-backup.plist << EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key>
	<string>local.notion-workspace-backup</string>
	<key>ProgramArguments</key>
	<array>
		<string>/usr/bin/python3</string>
		<string>$(pwd)/notion-workspace-backup.py</string>
	</array>
	<key>StartCalendarInterval</key>
	<dict>
		<key>Weekday</key>
		<integer>1</integer>
		<key>Hour</key>
		<integer>12</integer>
		<key>Minute</key>
		<integer>0</integer>
	</dict>
	<key>StandardErrorPath</key>
	<string>$(pwd)/launchd-error.log</string>
</dict>
</plist>
EOF
```

No path to fill in. `$(pwd)` is replaced with this folder's real location
as the command runs, which is why the `cd` has to come first.

`Weekday` runs `0`–`7`, with both `0` and `7` meaning Sunday and `1`
meaning Monday. `Hour` and `Minute` are 24-hour and read against the
machine's own system clock. The example above fires every Monday at
noon. Change these three values to reschedule.

Load it:

```
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.notion-workspace-backup.plist
```

This registers the job and starts watching for the next matching time.
There's no separate "activate" step. If it prints "Bootstrap failed: 5:
Input/output error," that message is misleading on its own; the job can
still be correctly registered. Confirm either way with:

```
launchctl print gui/$(id -u)/local.notion-workspace-backup
```

and look for an `event triggers` block showing the schedule you set.

`backup-log.txt`, described under Running it, gets its line regardless
of anything in the plist above, so there's nothing to remember to
redirect. Check it every so often, and check that the file in
`BACKUP_DIR` (or, if you set `SYNC_DIR`, the copy there) carries a
recent date.

## Known limitations

- This script relies on Notion's undocumented internal API, which can
  change without notice.
- Exports are always full workspace exports. Notion's own docs say these
  can take up to 30 hours for large ones.
- If your backup holds anything sensitive, use `rclone` instead.
- Both cookies expire eventually. The script tells you when it happens
  and what to replace.
- No version history. If you delete something and missed the backup
  window, the next backup won't have it either.

## License

MIT
