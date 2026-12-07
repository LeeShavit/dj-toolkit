# Changelog

## 0.4.0 (2026-12-07)
- rekordbox-tools: `group` command (playlists into a playlist folder) and `add --playlist-folder`.
- Download-to-library workflow: get-songs `batch_folder` (collect a run's songs in one folder) and `after_download: organize-when-complete`; organize-library `new_batches_go_to: library` (merge into existing genre folders); `rb.py add --batch-playlist NAME` (one playlist per batch → select all → Analyze Track).
- rekordbox-tools: new `dedupe` command (duplicate entries, dead-path twins, extra identical files, optional radio edits with a same-mix extended) and a `remove` action in `apply`. New skill sections: duplicates in the collection, retiring an old library folder.
- organize-library: optional `drop_radio_if_extended` setting - drops a radio edit when the extended version of the same mix is in the library.
- `rb.py add`: no longer adds a second entry when the same song is already in the collection under another path (old library, missing file). Same name + length + identical audio relinks the existing entry instead (keeps cues/history); a second copy inside the library folder is reported, not added.
- rekordbox-tools: new `add` command - adds new library files straight into the collection and into the playlist named like their genre folder (no XML import, no dragging); user just runs Analyze Track. organize-library uses it when `rekordbox_auto_add: yes`.
- rekordbox-tools: the "rekordbox is running" check matches executable names only (it used to match its own script path and refuse to write).

## 0.3.0 (2026-11-22)
- First full test pass on a real library: setup, get-songs via Offline DJ, audio-quality, organize-library scan + BPM/key, setlist-id, upgrade-to-extended matching, rekordbox repoint (on a DB copy).
- organize-library: `analyze_audio.py` and `enrich.py` read the same `PROTECTED` setting as `scan.py` (no more hardcoded folder names).
- README: Claude Desktop install steps; MIT license.

## 0.2.1
- setlist-id: cache and tracklists live outside the plugin folder (`SETLIST_ID_HOME`, `SETLIST_ID_OUT`), so plugin updates don't wipe them.

## 0.2.0
- Renamed get-songs → dj-toolkit. Added setlist-id, organize-library, audio-quality, upgrade-to-extended, rekordbox-tools, dj-troubleshooting.

## 0.1.0
- get-songs with Offline DJ (Telegram), Soulseek, streamrip, Beatport, Bandcamp and yt-dlp platform skills.
