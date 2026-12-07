#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = ["pyrekordbox>=0.4", "mutagen", "imageio-ffmpeg>=0.5"]
# ///
"""rekordbox 6/7 database tools (via pyrekordbox). Read commands work while rekordbox runs;
write commands need rekordbox AND its background agent fully quit.

  status [--db PATH]                          collection size, missing files, needs-analysis, playlists
  missing [--db PATH]                         list tracks whose file is gone
  bpm [--db PATH] [--folder TEXT]             BPM triage: near-whole BPMs that will drift vs real decimals
  map --old-root DIR --new-root DIR -o map.csv
                                              propose old->new file pairs for tracks under old-root
                                              (same genre subfolder, same core title/artist)
  plan --map map.csv -o plan.csv [--allow-shorter]
                                              classify each pair: repoint (identical audio: keeps cues/grid),
                                              swap (new audio: resets analysis + cues), merge (two entries
                                              -> one file), skip (new file shorter / missing)
  dedupe --library DIR -o dedupe.csv [--drop-radio] [--db PATH]
                                              read-only: find duplicate collection entries (same song, identical
                                              audio, or a dead path next to a live one; a second identical file
                                              in DIR) and plan one entry per song: keep the one with cues /
                                              oldest, point it into DIR, remove the rest (playlists merged).
                                              --drop-radio also removes a radio/short edit when the extended of
                                              the SAME mix is in DIR (different remixes are kept). Column
                                              `trash` = files the user may move to the Trash after approval.
  group --folder NAME --playlists "A;B;C" [--db PATH] [--yes]
                                              move playlists (by exact name) into playlist folder NAME, created at
                                              the top if missing, in the order given. Tracks and contents unchanged.
  apply --plan plan.csv [--db PATH] [--yes]   write it (repoint / swap / merge / remove). Backs up master.db first. --db = test on a COPY.
  add --folder DIR [--db PATH] [--yes] [--create-playlists] [--batch-playlist NAME]
                                              add every audio file under DIR that isn't in the collection yet,
                                              with title/artist/genre/year from its tags, and put it in the
                                              playlist named like its parent folder (e.g. ".../Tech House/x.flac"
                                              -> playlist "Tech House"; '&' = 'and'). BPM/key are left for
                                              rekordbox: the user just runs Analyze Track. Backs up master.db first.

Test first:  mkdir t && cp ~/Library/Pioneer/rekordbox/master.db* t/ && rb.py apply --plan plan.csv --db t/master.db
"""
import argparse, csv, datetime, hashlib, os, re, shutil, subprocess, sys, unicodedata
from difflib import SequenceMatcher

AUD = (".mp3", ".flac", ".wav", ".aiff", ".aif", ".m4a", ".ogg")
FILETYPE = {".mp3": 1, ".m4a": 4, ".flac": 5, ".wav": 11, ".aif": 12, ".aiff": 12}


def db_open(path=None):
    try:
        from pyrekordbox.masterdb import MasterDatabase as DB      # pyrekordbox >= 0.5
    except ImportError:
        from pyrekordbox import Rekordbox6Database as DB             # older releases
    return DB(path=path) if path else DB()


def db_dir():
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Pioneer/rekordbox")
    return os.path.join(os.environ.get("APPDATA", ""), "Pioneer", "rekordbox")


def rekordbox_running():
    """True if the rekordbox app or its background agent runs. Matches executable names only:
    `pgrep -if rekordbox` also matched this script's own path (skills/rekordbox-tools/...)."""
    try:
        if sys.platform == "win32":
            out = subprocess.run(["tasklist"], capture_output=True, text=True).stdout.lower()
            return "rekordbox" in out
        out = subprocess.run(["ps", "-axo", "comm="], capture_output=True, text=True).stdout
        return any(os.path.basename(l.strip()) in ("rekordbox", "rekordboxAgent") for l in out.splitlines())
    except Exception:
        return False


def norm(s):
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower())


def core(stem):
    """artist + title without bracketed mix info / ' - Mix' suffix."""
    artist, _, title = stem.partition(" - ")
    title = re.split(r"\s+-\s+", title)[0]
    title = re.sub(r"\s*[\(\[].*$", "", title)
    return norm(re.split(r",|&| x | feat", artist)[0]), norm(title)


def audio_md5(path, seconds=60):
    ff = shutil.which("ffmpeg") or __import__("imageio_ffmpeg").get_ffmpeg_exe()
    r = subprocess.run([ff, "-v", "quiet", "-t", str(seconds), "-i", path, "-f", "s16le", "-ac", "2", "-ar", "44100", "-"],
                       capture_output=True)
    return hashlib.md5(r.stdout).hexdigest() if r.stdout else None


def length(path):
    import mutagen
    m = mutagen.File(path)
    return float(m.info.length) if m else 0.0


# ---------------------------------------------------------------- read-only commands
def cmd_status(a):
    db = db_open(a.db)
    cs = db.get_content().all()
    roots = {}
    for c in cs:
        p = c.FolderPath or ""
        top = os.sep.join(p.split(os.sep)[:5]) if p else "(none)"
        roots[top] = roots.get(top, 0) + 1
    print(f"tracks: {len(cs)} | missing files: {sum(1 for c in cs if c.FolderPath and not os.path.exists(c.FolderPath))}"
          f" | needs analysis: {sum(1 for c in cs if not c.Analysed)}")
    print(f"playlists: {db.get_playlist().count()} | playlist entries: {db.get_playlist_songs().count()}")
    print("tracks by location:")
    for k, v in sorted(roots.items(), key=lambda kv: -kv[1])[:12]:
        print(f"  {v:5}  {k}")


def cmd_missing(a):
    db = db_open(a.db)
    for c in db.get_content().all():
        if c.FolderPath and not os.path.exists(c.FolderPath):
            print(f"{c.ID}\t{c.FolderPath}")


def cmd_bpm(a):
    db = db_open(a.db)
    whole, decimal = [], []
    for c in db.get_content().all():
        if not c.BPM or (a.folder and a.folder not in (c.FolderPath or "")):
            continue
        bpm = c.BPM / 100
        frac = abs(bpm - round(bpm))
        if frac == 0:
            continue
        (whole if frac <= 0.05 else decimal).append((bpm, c.Title or "", c.FolderPath or ""))
    print(f"## {len(whole)} near-whole BPMs (true tempo is the rounded value - the grid will drift; fix the grid)")
    for b, t, p in sorted(whole):
        print(f"  {b:7.2f} -> {round(b):3d}  {t[:60]}")
    print(f"\n## {len(decimal)} real decimal BPMs (often vinyl/tape-era or live-played; leave them, or warp in software)")
    for b, t, p in sorted(decimal):
        print(f"  {b:7.2f}         {t[:60]}")


# ---------------------------------------------------------------- map / plan / apply
def cmd_map(a):
    old_root = os.path.abspath(os.path.expanduser(a.old_root)).rstrip(os.sep) + os.sep
    new_root = os.path.abspath(os.path.expanduser(a.new_root)).rstrip(os.sep) + os.sep
    new = {}
    for r, _, ns in os.walk(new_root):
        for n in ns:
            if n.lower().endswith(AUD) and not n.startswith("."):
                rel_dir = os.path.relpath(r, new_root)
                new.setdefault(rel_dir, []).append(os.path.join(r, n))
    all_new = [p for v in new.values() for p in v]
    db = db_open(a.db)
    rows = []
    for c in db.get_content().all():
        p = c.FolderPath or ""
        if not p.startswith(old_root):          # trailing separator: "Lib 9.11" is not inside "Lib"
            continue
        rel_dir = os.path.relpath(os.path.dirname(p), old_root)
        ca, ct = core(os.path.splitext(os.path.basename(p))[0])
        best, bs = "", 0.0
        for pool in (new.get(rel_dir, []), all_new):
            for q in pool:
                na, nt = core(os.path.splitext(os.path.basename(q))[0])
                if not nt or not ct:
                    continue
                s = SequenceMatcher(None, ct, nt).ratio() + (0.2 if ca and ca == na else 0)
                if s > bs:
                    best, bs = q, s
            if bs >= 1.1:
                break
        rows.append(dict(id=c.ID, old=p, new=best if bs >= 1.0 else "", confidence=round(bs, 2), title=c.Title or ""))
    with open(a.o, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "title", "old", "new", "confidence"]); w.writeheader(); w.writerows(rows)
    print(f"{len(rows)} tracks under old root, {sum(1 for r in rows if r['new'])} mapped -> {a.o}")
    print("Review low-confidence rows (< 1.15) and fix 'new' by hand before planning. A curated list "
          "(e.g. upgrade-to-extended's matches) beats fuzzy matching.")


def cmd_plan(a):
    rows = [r for r in csv.DictReader(open(a.map)) if r.get("new")]
    by_new = {}
    for r in rows:
        by_new.setdefault(r["new"], []).append(r)
    out = []
    for new, rs in by_new.items():
        if not os.path.exists(new):
            out += [dict(action="skip", reason="new file missing", **r) for r in rs]; continue
        nmd5, nlen = audio_md5(new), length(new)
        info = []
        for r in rs:
            same = os.path.exists(r["old"]) and audio_md5(r["old"]) == nmd5
            info.append((r, same, length(r["old"]) if os.path.exists(r["old"]) else 0))
        info.sort(key=lambda x: not x[1])                                   # identical-audio entry wins
        primary, same, olen = info[0]
        if same:
            out.append(dict(action="repoint", reason="identical audio - keeps cues/grid", **primary))
        elif nlen + 1 < olen and not a.allow_shorter:
            out.append(dict(action="skip", reason=f"new file shorter ({nlen:.0f}s < {olen:.0f}s)", **primary))
        else:
            out.append(dict(action="swap", reason=f"new audio {olen:.0f}s -> {nlen:.0f}s: resets analysis + cues", **primary))
        for r, _, _ in info[1:]:
            out.append(dict(action="merge", reason=f"duplicate entry -> merged into {primary['id']}", into=primary["id"], **r))
    with open(a.o, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["action", "reason", "id", "title", "old", "new", "into", "confidence"], extrasaction="ignore")
        w.writeheader(); w.writerows(out)
    from collections import Counter
    print(dict(Counter(r["action"] for r in out)), "->", a.o)


def set_file(c, path):
    import mutagen
    m = mutagen.File(path); i = m.info
    c.FolderPath = path; c.FileNameL = os.path.basename(path); c.FileSize = os.path.getsize(path)
    c.FileType = FILETYPE.get(os.path.splitext(path)[1].lower(), c.FileType)
    c.Length = int(round(i.length))
    c.SampleRate = getattr(i, "sample_rate", c.SampleRate) or c.SampleRate
    c.BitDepth = getattr(i, "bits_per_sample", 0) or c.BitDepth
    c.BitRate = int(getattr(i, "bitrate", 0) / 1000) if path.lower().endswith((".mp3", ".m4a")) else 0


def cmd_apply(a):
    plan = list(csv.DictReader(open(a.plan)))
    work = [r for r in plan if r["action"] in ("repoint", "swap", "merge", "remove")]
    work.sort(key=lambda r: r["action"] == "remove")                    # repoints first, then removals in order
    if not a.db and rekordbox_running():
        sys.exit("rekordbox (or its agent) is running - quit it fully first.")
    print(f"{sum(r['action']=='repoint' for r in work)} repoint, {sum(r['action']=='swap' for r in work)} swap, "
          f"{sum(r['action']=='merge' for r in work)} merge, {sum(r['action']=='remove' for r in work)} remove" + (f"  [TEST COPY {a.db}]" if a.db else "  [LIVE DATABASE]"))
    if not a.yes:
        if input("type 'yes' to write: ").strip() != "yes":
            sys.exit("cancelled")
    if not a.db:
        bk = os.path.expanduser(f"~/.claude/dj-toolkit/backups/rekordbox-db-{datetime.datetime.now():%Y%m%d-%H%M%S}")
        os.makedirs(bk)
        for f in ("master.db", "master.db-wal", "master.db-shm"):
            if os.path.exists(os.path.join(db_dir(), f)):
                shutil.copy2(os.path.join(db_dir(), f), bk)
        shutil.copy2(a.plan, bk)
        print("backup:", bk)
    db = db_open(a.db)
    cues = 0
    for r in work:
        c = db.get_content(ID=r["id"])
        if c is None:
            print("  not found:", r["id"], r.get("old", "")); continue
        if r["action"] == "remove":
            remove_entry(db, c, r.get("into") or None); continue
        if r["action"] == "repoint":
            set_file(c, r["new"])
        elif r["action"] == "swap":
            set_file(c, r["new"])
            st = os.path.splitext(os.path.basename(r["new"]))[0]
            if " - " in st:
                c.Title = st.split(" - ", 1)[1]
            c.Analysed = 0; c.BPM = 0
            for cue in db.get_cue(ContentID=c.ID).all():
                db.delete(cue); cues += 1
        elif r["action"] == "merge":
            have = {sp.PlaylistID for sp in db.get_playlist_songs(ContentID=r["into"]).all()}
            for sp in db.get_playlist_songs(ContentID=c.ID).all():
                if sp.PlaylistID in have:
                    db.delete(sp)
                else:
                    sp.ContentID = r["into"]; have.add(sp.PlaylistID)
    db.commit()
    print(f"done. cues removed on swapped tracks: {cues}")
    print("In rekordbox: select the swapped tracks -> Reload Tag, then Analyze Track; re-set hot cues on tracks that had them.")


def _tags(path):
    from mutagen import File as MF
    t = {}
    try:
        a = MF(path, easy=True)
        if a is not None:
            for k in ("title", "artist", "album", "genre", "date", "comment"):
                v = a.get(k)
                if v and str(v[0]).strip():
                    t[k] = str(v[0]).strip()
            i = a.info
            t["_len"] = int(round(getattr(i, "length", 0) or 0))
            t["_sr"] = getattr(i, "sample_rate", 0) or 0
            t["_bits"] = getattr(i, "bits_per_sample", 0) or 0
            t["_br"] = int((getattr(i, "bitrate", 0) or 0) / 1000) if path.lower().endswith((".mp3", ".m4a")) else 0
    except Exception as e:
        print("  tag read failed:", path, repr(e)[:80])
    return t


def _pl_key(name):
    return re.sub(r"\s+", " ", (name or "").replace("&", "and").strip().lower())


def remove_entry(db, c, into=None):
    """Delete a collection entry. Its playlist rows move to `into` first (or are dropped if `into`
    is already in that playlist); rows in every table that references the track go with it."""
    from pyrekordbox.masterdb import models as M
    if into:
        have = {sp.PlaylistID for sp in db.get_playlist_songs(ContentID=into).all()}
        for sp in db.get_playlist_songs(ContentID=c.ID).all():
            if sp.PlaylistID in have:
                db.delete(sp)
            else:
                sp.ContentID = into; have.add(sp.PlaylistID)
    for name in ("DjmdSongPlaylist", "ContentActiveCensor", "ContentCue", "ContentFile", "DjmdActiveCensor", "DjmdCue",
                 "DjmdSongHistory", "DjmdSongHotCueBanklist", "DjmdMixerParam", "DjmdSongMyTag",
                 "DjmdSongRelatedTracks", "DjmdSongSampler", "DjmdSongTagList"):
        T = getattr(M, name, None)
        if T is not None and hasattr(T, "ContentID"):
            for row in db.session.query(T).filter(T.ContentID == c.ID).all():
                db.delete(row)
    db.delete(c)


GENERIC_VER = {"extended", "mix", "version", "original", "club", "edit", "radio", "cut", "the", "vocal", "12", "inch",
               "full", "length", "long", "orginal", "single", "main", "album", "klub", "short"}


def _version_words(stem):
    _, _, t = stem.partition(" - ")
    parts = re.findall(r"[\(\[]([^\)\]]*)[\)\]]", t) + re.split(r"\s+-\s+", t)[1:]
    parts = [p for p in parts if not re.match(r"\s*(feat|ft|with)\b", p, re.I)]      # credits, not versions
    v = re.sub(r"\d{4}|remaster(ed)?", " ", " ".join(parts), flags=re.I)
    return set(re.sub(r"[^a-z0-9]+", " ", v.lower()).split())


def cmd_dedupe(a):
    lib = os.path.abspath(os.path.expanduser(a.library))
    db = db_open(a.db)
    md5s = {}
    def md5(p):
        if p not in md5s:
            md5s[p] = audio_md5(p) if os.path.exists(p) else None
        return md5s[p]
    ents = []
    for c in db.get_content().all():
        p = c.FolderPath or ""
        if not p or "/rekordbox/Sampler/" in p:
            continue
        ents.append(dict(id=c.ID, path=p, len=c.Length or 0, live=os.path.exists(p), created=str(c.created_at),
                         cues=db.get_cue(ContentID=c.ID).count(), inlib=p.startswith(lib + os.sep),
                         key=core(os.path.splitext(os.path.basename(p))[0])))
    groups = {}
    for e in ents:
        groups.setdefault(e["key"], []).append(e)
    out, removed, final_of = [], set(), {}
    score = lambda e: (-e["cues"], not e["path"].lower().endswith((".flac", ".wav", ".aif", ".aiff")), e["created"])
    for key, es in groups.items():
        es.sort(key=lambda e: e["len"]); clusters, cur = [], [es[0]]
        for e in es[1:]:                                    # same song = within 3 s of each other
            if e["len"] - cur[-1]["len"] <= 3: cur.append(e)
            else: clusters.append(cur); cur = [e]
        clusters.append(cur)
        for cl in clusters:
            live = [e for e in cl if e["live"]]
            if len(cl) < 2 or not live:
                for e in cl: final_of[e["id"]] = e["path"]
                continue
            # same song = a dead path, identical audio, or (outside the library) another master of a song
            # that the library already holds within 3 s. Two different live files inside the library are
            # left alone unless their audio is identical.
            ref = sorted(live, key=score)[0]
            has_lib = any(e["inlib"] and e["live"] for e in cl)
            same = [e for e in cl if e is ref or not e["live"] or md5(e["path"]) == md5(ref["path"])
                    or (has_lib and not e["inlib"])]
            if len(same) < 2:
                continue
            keep = ref
            final = keep["path"]
            if not keep["inlib"]:
                twin = [e for e in same if e["inlib"] and e["live"] and md5(e["path"]) == md5(keep["path"])]
                if twin:
                    final = twin[0]["path"]
                    out.append(dict(action="repoint", id=keep["id"], new=final, old=keep["path"], reason="same audio: keeps cues/history"))
                else:
                    inlib = sorted([e for e in same if e["inlib"] and e["live"]], key=score)
                    if inlib: keep, final = inlib[0], inlib[0]["path"]
            final_of[keep["id"]] = final
            for e in same:
                if e is keep: continue
                tr = e["live"] and e["inlib"] and e["path"] != final
                out.append(dict(action="remove", id=e["id"], into=keep["id"], old=e["path"],
                                reason="dead path" if not e["live"] else "duplicate entry", trash=e["path"] if tr else ""))
                removed.add(e["id"])
    if a.drop_radio:
        cur = [e for e in ents if e["id"] not in removed and os.path.exists(final_of.get(e["id"], e["path"]))
               and final_of.get(e["id"], e["path"]).startswith(lib + os.sep)]
        by = {}
        for e in cur:
            e["fp"] = final_of.get(e["id"], e["path"]); stem = os.path.splitext(os.path.basename(e["fp"]))[0]
            w = _version_words(stem); e["remix"] = bool(w - GENERIC_VER)
            e["ext"] = bool(w & {"extended", "club", "klub", "12", "long", "full"}) or e["len"] >= 330
            by.setdefault(e["key"], []).append(e)
        for key, es in by.items():
            for s_ in es:
                if s_["ext"] or s_["remix"]: continue
                ext = [x for x in es if x["ext"] and not x["remix"] and x["len"] >= s_["len"] + 30]
                if ext:
                    out.append(dict(action="remove", id=s_["id"], into=ext[0]["id"], old=s_["fp"], review="yes",
                                    reason=f"radio/short edit; extended of the same mix kept: {os.path.basename(ext[0]['fp'])}",
                                    trash=s_["fp"] if s_["fp"].startswith(lib + os.sep) else ""))
    with open(a.o, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["action", "id", "into", "old", "new", "reason", "review", "trash"], extrasaction="ignore")
        w.writeheader(); w.writerows(out)
    from collections import Counter
    print(dict(Counter(r["action"] for r in out)), f"| radio edits to review: {sum(1 for r in out if r.get('review'))}",
          f"| files to trash: {sum(1 for r in out if r.get('trash'))}", "->", a.o)
    print("Check the plan (especially review=yes rows and the trash column) with the user, test apply on a COPY, "
          "then apply live and move the trash files to the Trash once the user agrees.")


def _folder(db, name, create=True):
    f = next((p for p in db.get_playlist().all() if p.Name == name and getattr(p, "Attribute", 0) == 1), None)
    return f or (db.create_playlist_folder(name) if create else None)


def cmd_group(a):
    if not a.db and rekordbox_running():
        sys.exit("rekordbox (or its agent) is running - quit it fully first.")
    db = db_open(a.db)
    names = [n.strip() for n in a.playlists.split(";") if n.strip()]
    pls = {p.Name: p for p in db.get_playlist().all() if getattr(p, "Attribute", 0) in (0, 4)}
    miss = [n for n in names if n not in pls]
    if miss:
        sys.exit(f"no playlist named: {miss}")
    print(f"move {len(names)} playlists into folder '{a.folder}'" + (f"  [TEST COPY {a.db}]" if a.db else "  [LIVE DATABASE]"))
    if not a.yes and input("type 'yes' to write: ").strip() != "yes":
        sys.exit("cancelled")
    if not a.db:
        bk = os.path.expanduser(f"~/.claude/dj-toolkit/backups/rekordbox-db-{datetime.datetime.now():%Y%m%d-%H%M%S}")
        os.makedirs(bk)
        for f in ("master.db", "master.db-wal", "master.db-shm"):
            if os.path.exists(os.path.join(db_dir(), f)):
                shutil.copy2(os.path.join(db_dir(), f), bk)
        print("backup:", bk)
    folder = _folder(db, a.folder)
    db.commit()
    for i, n in enumerate(names, 1):
        db.move_playlist(pls[n], folder, seq=i)
    db.commit()
    print("done")


def cmd_add(a):
    root = os.path.abspath(os.path.expanduser(a.folder))
    files = []
    for dp, dn, fn in os.walk(root):
        dn[:] = sorted(d for d in dn if not d.startswith(("_", ".")) and d != "Reports")
        files += [os.path.join(dp, f) for f in sorted(fn) if f.lower().endswith(AUD) and not f.startswith("._")]
    if not a.db and rekordbox_running():
        sys.exit("rekordbox (or its agent) is running - quit it fully first.")
    db = db_open(a.db)
    allc = db.get_content().all()
    have = {c.FolderPath for c in allc}
    new = [f for f in files if f not in have]
    # Same song already in the collection under another path (old library, moved file, renamed copy)?
    # Matching on path alone once added 31 duplicates. Same core name + length, then identical audio
    # (or a missing file) -> relink that entry instead (keeps cues/history); a second copy inside the
    # library -> don't add it, report it.
    idx = {}
    for c in allc:
        if c.FolderPath:
            idx.setdefault(core(os.path.splitext(os.path.basename(c.FolderPath))[0]), []).append(c)
    relink, dupes, used = [], [], set()
    for f in list(new):
        cands = [c for c in idx.get(core(os.path.splitext(os.path.basename(f))[0]), []) if c.ID not in used]
        if not cands:
            continue
        flen, fmd5 = length(f), None
        for c in cands:
            if abs((c.Length or 0) - flen) > 2:
                continue
            if os.path.exists(c.FolderPath):
                fmd5 = fmd5 or audio_md5(f)
                same = audio_md5(c.FolderPath) == fmd5
            else:
                same = abs((c.Length or 0) - flen) <= 1
            if not same:
                continue
            new.remove(f); used.add(c.ID)
            if c.FolderPath.startswith(root + os.sep) and os.path.exists(c.FolderPath):
                dupes.append((f, c.FolderPath))
            else:
                relink.append((c, f))
            break
    for c, f in relink:
        print(f"  relink (same audio): {c.FolderPath}  ->  {os.path.relpath(f, root)}")
    for f, other in dupes:
        print(f"  NOT added - duplicate file of {os.path.relpath(other, root)}:  {os.path.relpath(f, root)}")
    pls = {}
    for p in db.get_playlist().all():
        if getattr(p, "Attribute", 0) == 0:          # 0 = normal playlist (1 = folder, 4 = smart)
            pls.setdefault(_pl_key(p.Name), p)
    by_pl = {}
    for f in new:
        by_pl.setdefault(os.path.basename(os.path.dirname(f)), []).append(f)
    print(f"{len(files)} audio files under {root}; {len(files) - len(new) - len(relink) - len(dupes)} already in collection; "
          f"{len(relink)} relink; {len(dupes)} duplicate files skipped; {len(new)} to add"
          + (f"  [TEST COPY {a.db}]" if a.db else "  [LIVE DATABASE]"))
    for name, fs in sorted(by_pl.items()):
        tgt = pls.get(_pl_key(name))
        print(f"  {len(fs):4}  -> playlist '{tgt.Name}'" if tgt else
              f"  {len(fs):4}  -> no playlist named '{name}'" + (" (will create)" if a.create_playlists else " (collection only)"))
    if not new and not relink:
        return
    if not a.yes and input("type 'yes' to write: ").strip() != "yes":
        sys.exit("cancelled")
    if not a.db:
        bk = os.path.expanduser(f"~/.claude/dj-toolkit/backups/rekordbox-db-{datetime.datetime.now():%Y%m%d-%H%M%S}")
        os.makedirs(bk)
        for f in ("master.db", "master.db-wal", "master.db-shm"):
            if os.path.exists(os.path.join(db_dir(), f)):
                shutil.copy2(os.path.join(db_dir(), f), bk)
        print("backup:", bk)
    artists, genres, added, errs = {}, {}, 0, []
    batch = None
    if a.batch_playlist and new:                       # one playlist with just this batch: select all -> Analyze Track
        batch = next((p for p in db.get_playlist().all() if p.Name == a.batch_playlist and getattr(p, "Attribute", 0) == 0), None) \
            or db.create_playlist(a.batch_playlist)

    def ref(cache, getter, adder, name):
        if not name:
            return None
        if name not in cache:
            cache[name] = getter(Name=name).first() or adder(name)
        return cache[name].ID

    for f in new:
        t = _tags(f)
        try:
            kw = {"Title": t.get("title") or os.path.splitext(os.path.basename(f))[0],
                  "ArtistID": ref(artists, db.get_artist, db.add_artist, t.get("artist")),
                  "GenreID": ref(genres, db.get_genre, db.add_genre, t.get("genre")),
                  "Length": t.get("_len") or None, "SampleRate": t.get("_sr") or None,
                  "BitDepth": t.get("_bits") or None, "BitRate": t.get("_br") or None,
                  "Commnt": t.get("comment")}
            y = re.match(r"\d{4}", t.get("date", ""))
            if y:
                kw["ReleaseYear"] = int(y.group())
            c = db.add_content(f, **{k: v for k, v in kw.items() if v is not None})
            name = os.path.basename(os.path.dirname(f))
            pl = pls.get(_pl_key(name))
            if pl is None and a.create_playlists:
                pl = pls[_pl_key(name)] = db.create_playlist(name, parent=_folder(db, a.playlist_folder) if a.playlist_folder else None)
            if pl is not None:
                db.add_to_playlist(pl, c)
            if batch is not None:
                db.add_to_playlist(batch, c)
            added += 1
        except Exception as e:
            errs.append((f, repr(e)[:120]))
    for c, f in relink:
        set_file(c, f)
        pl = pls.get(_pl_key(os.path.basename(os.path.dirname(f))))
        if pl is not None and not db.get_playlist_songs(ContentID=c.ID, PlaylistID=pl.ID).first():
            db.add_to_playlist(pl, c)
    db.commit()
    print(f"added {added} tracks, relinked {len(relink)} existing entries" + (f"; {len(errs)} errors:" if errs else ""))
    for e in errs[:20]:
        print("  ", *e)
    print(f"In rekordbox: open playlist '{a.batch_playlist}', select all -> Analyze Track." if a.batch_playlist else
          "In rekordbox: open the collection, select the new tracks (sort by Date Added) -> Analyze Track.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("status", "missing", "bpm", "map", "plan", "apply", "add", "dedupe", "group"):
        p = sub.add_parser(name)
        p.add_argument("--db", default=None, help="path to a COPY of master.db (testing)")
        if name == "bpm": p.add_argument("--folder", default="")
        if name == "map":
            p.add_argument("--old-root", required=True); p.add_argument("--new-root", required=True); p.add_argument("-o", default="map.csv")
        if name == "plan":
            p.add_argument("--map", required=True); p.add_argument("-o", default="plan.csv"); p.add_argument("--allow-shorter", action="store_true")
        if name == "apply":
            p.add_argument("--plan", required=True); p.add_argument("--yes", action="store_true")
        if name == "group":
            p.add_argument("--folder", required=True); p.add_argument("--playlists", required=True); p.add_argument("--yes", action="store_true")
        if name == "dedupe":
            p.add_argument("--library", required=True); p.add_argument("-o", default="dedupe.csv")
            p.add_argument("--drop-radio", action="store_true", help="also drop radio edits whose same-mix extended is in the library")
        if name == "add":
            p.add_argument("--folder", required=True); p.add_argument("--yes", action="store_true")
            p.add_argument("--create-playlists", action="store_true", help="create a playlist when none matches the folder name")
            p.add_argument("--playlist-folder", default="", help="create missing genre playlists inside this playlist folder")
            p.add_argument("--batch-playlist", default="", help='also put the new tracks in this playlist, e.g. "New 2026-12-07"')
    a = ap.parse_args()
    globals()["cmd_" + a.cmd](a)


if __name__ == "__main__":
    main()
