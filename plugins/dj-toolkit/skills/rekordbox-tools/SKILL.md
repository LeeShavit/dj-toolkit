---
name: rekordbox-tools
description: Work directly with the rekordbox 6/7 database (via pyrekordbox) - collection status and missing files, repoint tracks/playlists to new or upgraded files without rebuilding playlists (keeps cues where audio is identical), merge duplicate entries, and BPM / beatgrid triage (near-whole BPMs that drift vs real decimals). Always backs up and tests on a copy first. Use when the user types /rekordbox-tools, asks "does rekordbox have a CLI / can you do it for me", wants playlists to point at new files, has missing tracks after moving files, has duplicate collection entries, or asks about wrong BPMs or drifting grids.
---

# rekordbox tools

`scripts/rb.py` uses **pyrekordbox**, an open-source library that reads and writes rekordbox's encrypted `master.db`. Run it with `uv run <skill>/scripts/rb.py <command>`. It handles its own dependencies, including SQLCipher.

**Read** commands work while rekordbox is open. **Write** commands need rekordbox *and its background agent* fully quit. pyrekordbox refuses to commit otherwise, even on a test copy.

## Commands
| Command | What it does |
|---|---|
| `status` | Track count, missing files, tracks needing analysis, playlists, where tracks live |
| `missing` | Lists tracks whose file is gone (they show "!" in rekordbox) |
| `bpm [--folder X]` | BPM triage (see below) |
| `map --old-root A --new-root B -o map.csv` | Proposes old → new file pairs for tracks under A (same genre subfolder, same core artist and title) |
| `plan --map map.csv -o plan.csv` | Classifies each pair: **repoint** (identical audio: keeps cues and grid), **swap** (different audio: resets analysis and deletes cues), **merge** (two entries → one file, playlists combined), **skip** (new file shorter or missing) |
| `apply --plan plan.csv [--db COPY]` | Writes it (repoint / swap / merge / remove; remove deletes the entry and its rows in every table that references it, after moving its playlist rows). Backs up `master.db`, `-wal` and `-shm` to `~/.claude/dj-toolkit/backups/` first |
| `add --folder DIR [--db COPY] [--create-playlists]` | Adds every audio file under DIR that isn't in the collection yet (title, artist, genre, year from tags) and puts it in the playlist named like its parent folder (`&` = `and`). BPM and key are left for rekordbox's **Analyze Track**. Backs up first. Replaces the XML import + drag-to-playlist routine. A song already in the collection under another path (old library, renamed copy, dead path) with identical audio is **relinked**, not added twice; a second identical file inside DIR is reported, not added. Read those lines in the dry run |
| `group --folder NAME --playlists "A;B;C"` | Moves playlists into a playlist folder (created if missing), in that order. Tracks unchanged. Use it to mirror the library's genre folders under one folder; config `rekordbox_playlist_folder` names it, and `add --create-playlists --playlist-folder NAME` creates new genre playlists inside it |
| `dedupe --library DIR -o dedupe.csv [--drop-radio]` | Read-only. Finds duplicate entries (same core name, within 3 s, identical audio or a dead path, or another master of a song the library already has) and plans one entry per song: keep the one with cues / the oldest (album, history), point it into DIR, **remove** the rest with playlists merged. `--drop-radio` (config `drop_radio_if_extended: yes`) also removes a radio/short edit when the extended of the **same mix** is in DIR; different remixes are kept. `trash` column = extra files in DIR. Feed the CSV to `apply` |

## Repointing playlists to new files (e.g. after upgrade-to-extended)
1. `status`, to see where the tracks live now.
2. `map`, then **review `map.csv` with the user**. Fuzzy matching is a starting point (it got 206 of 527 right on its own in a real run). A curated list beats it: upgrade-to-extended's matches, or the user's decisions. Ask about **different remixes**: in one run the user chose to skip 29 songs where the "new" file was a different remix.
3. `plan`, then show the counts and any "skip (new file shorter)" rows. **Only swap when the new file really is longer** (4 were rejected in a real run).
4. **Test on a copy.** Copy the raw files, since the DB is encrypted:
   `mkdir -p "$WORK/testdb" && cp ~/Library/Pioneer/rekordbox/master.db* "$WORK/testdb/"`
   then `rb.py apply --plan plan.csv --db "$WORK/testdb/master.db" --yes`, then `rb.py status --db "$WORK/testdb/master.db"`. Check the counts: tracks under the new root went up, missing files didn't, and playlist entries are unchanged (or down only by merges).
5. The user quits rekordbox fully. Then run `apply --plan plan.csv` on the live database. It refuses if rekordbox is running, and it asks for "yes" (pass `--yes` only after the user has approved in chat).
6. `status` again to verify. Then tell the user, in rekordbox: select the swapped tracks → **Reload Tag** → **Analyze Track**, and re-set hot cues on swapped tracks that had them. (`plan.csv` lists which tracks were swapped, and their cue points are gone.)

If the music folder is still changing (another session, a downloader, the user), wait until it has been stable for about 15 minutes and redo `map`. Matching against a moving folder caused a redo once.

## Duplicates in the collection
Symptom: the same song twice, one with an album name and one without, or "Radio Edit" vs "(Radio Edit)". Usual cause: entries left pointing at an old library folder or a dead path while the new folder's copy was added too.
1. `dedupe --library "<active library>" [--drop-radio] -o dedupe.csv`. Show the user the counts, every `review=yes` row (radio edits) and every file in `trash`. Ask about different remixes rather than assuming.
2. Test: `apply --plan dedupe.csv --db COPY --yes`, then check on the copy: no removed IDs left, no playlist rows pointing at missing tracks, the user's own set playlists unchanged in size.
3. User quits rekordbox (and its agent). `apply` live, then move the `trash` files to the Trash (Finder, never `rm`) once the user has said yes.
4. Finish with `add --folder "<library>"` as a dry run: it should report 0 to add, 0 relink, i.e. the folder and the collection match one to one.

## Retiring an old library folder
Before the user deletes an old library: (a) `status` shows no tracks under it (repoint/clone the stragglers into the active library first); (b) compare decoded audio: every song in the old folder has an identical file, or at least a version, in the active one; list the songs that would exist only as a different version; (c) update anything else that points there (Soulseek share, config `library_folders` / `protected_folders`). Then move it to the Trash. APFS clones share storage, so deleting a clone source frees little until the last copy goes.

## BPM / beatgrid triage
`rb.py bpm` reads the BPM rekordbox stored (`BPM/100`):
- **Near-whole** (within 0.05 of an integer, e.g. 127.99): the real tempo is the whole number, and the grid will drift over a long mix. Fix: set **Preferences → Analysis → Track Analysis Mode = Normal** (not Dynamic) and a BPM range that suits the genre (e.g. 128-175 for trance), then re-analyse. Or do it manually: Grid Edit → set the 1st beat → type the rounded BPM → lock.
- **Real decimals** (e.g. 141.85): common on vinyl and tape-era and live-played records. They're correct. Leave them, or mix those tracks with sync off.
Mixed In Key and Lexicon don't fix grids. Don't recommend paid tools for this.

## Missing files
`rb.py missing` lists them. If the files were moved, rekordbox's **File → Library → Display All Missing Files → Auto Relocate** (pointing at the new folder) usually fixes it. Or build a mapping and use `plan`/`apply` (repoint).

## Safety
- Always back up and test on a copy before any write.
- Never write while rekordbox runs.
- Never touch tracks in `protected_folders` beyond repointing *away* from them (and only when the user asked).
- Other DJ software: Serato stores data in `_Serato_` folders and file tags, Traktor in `collection.nml` (XML). Don't edit those with this tool. Explain the app's own relocate feature instead.
