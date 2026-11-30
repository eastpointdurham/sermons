#!/usr/bin/env python3
"""
Upload new sermon recordings from Google Drive to YouTube as private drafts,
and drop a podcast-ready MP3 back into Drive.

One download feeds both outputs. Nothing is ever published: every upload is
privacyStatus=private for a human to review in YouTube Studio.

Once the draft exists on the channel, the hourly update_sermons.yml job picks it
up (it lists private uploads via OAuth), transcribes it, and files the transcript
in Drive — so the description can be enriched before anyone hits publish.

Environment:
  GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET      OAuth client
  GOOGLE_DRIVE_REFRESH_TOKEN                   Drive + Docs read/write
  GOOGLE_YOUTUBE_REFRESH_TOKEN                 YouTube upload
  SERMON_FOLDER_ID / PODCAST_FOLDER_ID / PLANNING_DOC_ID
  PLANNING_DOC_START_YEAR                      year of the doc's first dated line (default 2025)
  MAX_PER_RUN                                  default 1
  DRY_RUN                                      "1" to plan without uploading
  REPAIR_DATE                                  YYYY-MM-DD: that Sunday's missing MP3, title
                                               from the planning doc, and thumbnail; the
                                               video itself is kept
"""

import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import date, datetime, timezone

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

STATE_FILE = "uploaded_sermons.json"
SEEN_FILE = "seen_sermons.json"     # first sighting of recordings with a wrong camera clock

CLIENT_ID     = os.environ.get("GOOGLE_CLIENT_ID")
CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET")
DRIVE_TOKEN   = os.environ.get("GOOGLE_DRIVE_REFRESH_TOKEN")
YT_TOKEN      = os.environ.get("GOOGLE_YOUTUBE_REFRESH_TOKEN")

SERMON_FOLDER_ID  = os.environ.get("SERMON_FOLDER_ID", "1SCMlaqWua24gPPU-Z7yF19pisehp3xu_")
PODCAST_FOLDER_ID = os.environ.get("PODCAST_FOLDER_ID", "1azEoTNVdrd1oLnBAsCMZqNby4T4417qz")
PLANNING_DOC_ID   = os.environ.get("PLANNING_DOC_ID", "1LZDGqW9G9uNWCCwMjv8u3kwQHlE6azpLQz96ynHOM6o")
START_YEAR        = int(os.environ.get("PLANNING_DOC_START_YEAR", "2025"))
MAX_PER_RUN       = int(os.environ.get("MAX_PER_RUN", "1"))
DRY_RUN           = os.environ.get("DRY_RUN") == "1"
# Custom thumbnails (thumbnail.py). Off: the team designs its own. Set the
# AUTO_THUMBNAILS repository variable to "1" to turn them back on.
AUTO_THUMBNAILS   = os.environ.get("AUTO_THUMBNAILS") == "1"
# Recordings dated before this are ignored, so turning the uploader on does not
# re-upload sermons that already went to YouTube by hand. YYYY-MM-DD.
UPLOAD_SINCE      = os.environ.get("UPLOAD_SINCE", "")
# A new recording waits this long for its soundboard audio (board_audio.py)
BOARD_WAIT_HOURS  = float(os.environ.get("BOARD_WAIT_HOURS", "2"))
# Re-make one Sunday's draft (e.g. after changing the trim): the new draft and
# MP3 replace the old ones, which are deleted / trashed only once the new are up.
REPLACE_DATE      = os.environ.get("REPLACE_DATE", "").strip()
REPAIR_DATE       = os.environ.get("REPAIR_DATE", "").strip()
NET_RETRIES       = 5          # dropped connections (e.g. SSLEOFError) retry with backoff

CHURCH_NAME = "Eastpoint Church"
DEFAULT_PREACHER = "Peter Frey"
YOUTUBE_CATEGORY_ID = "29"   # Nonprofits & Activism

DRIVE_SCOPES = [
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/documents.readonly",
]
YOUTUBE_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}


# --------------------------------------------------------------------------
# auth
# --------------------------------------------------------------------------

def creds(refresh_token, scopes, label):
    if not all([CLIENT_ID, CLIENT_SECRET, refresh_token]):
        raise SystemExit(
            f"Missing OAuth credentials for {label}. Needs GOOGLE_CLIENT_ID, "
            f"GOOGLE_CLIENT_SECRET and the {label} refresh token."
        )
    return Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        scopes=scopes,
    )


def drive_service():
    return build("drive", "v3", credentials=creds(DRIVE_TOKEN, DRIVE_SCOPES, "Drive"),
                 cache_discovery=False)


def docs_service():
    return build("docs", "v1", credentials=creds(DRIVE_TOKEN, DRIVE_SCOPES, "Drive"),
                 cache_discovery=False)


def youtube_service():
    return build("youtube", "v3", credentials=creds(YT_TOKEN, YOUTUBE_SCOPES, "YouTube"),
                 cache_discovery=False)


# --------------------------------------------------------------------------
# filename + planning doc parsing
# (ported from the Apps Script prototype, same test cases)
# --------------------------------------------------------------------------

def parse_date_from_filename(name):
    base = re.sub(r"\.[A-Za-z0-9]+$", "", name)
    m = re.search(r"(?:^|[^0-9])(\d{1,2})[-._/](\d{1,2})[-._/](\d{2,4})(?![0-9])", base)
    if not m:
        return None
    mo, da, yr = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if yr < 100:
        yr += 2000
    try:
        return date(yr, mo, da)
    except ValueError:
        return None


def is_sermon_video(name, mime_type):
    if not (mime_type or "").startswith("video/"):
        return False
    if re.match(r"^copy of ", name, re.I):
        return False
    if re.search(r"\breels?\b", name, re.I):
        return False
    if re.search(r"\b(clip|short|promo|invite|teaser|trailer|bumper)\b", name, re.I):
        return False
    # No \b around "sermon": "Sermon_08-09-26" uses underscores, which are word chars.
    if not re.search(r"sermon", name, re.I):
        return False
    return parse_date_from_filename(name) is not None


def on_or_after_cutoff(service_date, since):
    """True when there is no cutoff, or the service date is on/after it."""
    if not since:
        return True
    try:
        return service_date >= date.fromisoformat(since)
    except ValueError:
        raise SystemExit(f"UPLOAD_SINCE must be YYYY-MM-DD, got {since!r}")


def match_doc_date_line(text):
    m = re.match(
        r"^\**\s*(?:(?:Sun|Mon|Tue|Wed|Thu|Fri|Sat)[a-z]*\.?,?\s+)?"   # "Sun, Nov 29"
        r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s*\**\s*(\d{1,2})\b",
        text.strip(), re.I)
    if not m:
        return None
    month = MONTHS.get(m.group(1).lower())
    if not month:
        return None
    return month, int(m.group(2)), len(m.group(0))


SCRIPTURE_RE = re.compile(
    r"((?:[1-3]\s*)?(?:[A-Z][a-z]+)\.?\s+\d+(?::\d+(?:\s*[-–—]\s*\d+(?::\d+)?)?)?(?:\s*[-–—]\s*\d+:\d+)?)")

GUEST_RE = re.compile(
    r"(?:guest\s+preacher\s*[-–—:]?\s*|(\b[A-Z][a-z]+\s+[A-Z][a-z]+\b)\s+preaching)",
    re.I)


def extract_preacher(raw_line):
    """Pull a guest preacher's name out of a planning-doc line, if named.

    Handles 'Guest Preacher - Chris Hankins', 'Kevin Preaching',
    '(Peter out, Kevin Preaching)'. Returns the default preacher otherwise.
    """
    text = raw_line.replace("*", "")

    m = re.search(r"guest\s+preacher\s*[-–—:(]*\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)", text, re.I)
    if m:
        return m.group(1).strip()

    m = re.search(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\s+[Pp]reaching\b", text)
    if m:
        return m.group(1).strip()

    return DEFAULT_PREACHER


def is_guest(raw_line):
    """A guest week, as the planning doc marks it ("Guest Preacher Riley Davis").
    A staff fill-in ("Kevin Preaching") is not one."""
    return bool(re.search(r"\bguest\b", raw_line.replace("*", ""), re.I))


def normalise_scripture(s):
    """Match the archive's existing convention: en-dash in verse ranges."""
    return re.sub(r"(\d)\s*-\s*(\d)", "\\1\u2013\\2", s).strip()


def split_entry(rest):
    s = re.sub(r"\*+", "", rest)
    s = re.sub(r"^[\s\-–—:·]+", "", s).strip()             # "Thu, Dec 24 · Christmas Eve"
    s = re.sub(r"\b(NIV|ESV|NLT|MSG|KJV|NASB|CSB)\b", "", s).strip()

    scripture = ""
    m = SCRIPTURE_RE.search(s)
    if m and m.group(1).split()[0].rstrip(".").lower() not in MONTHS:
        scripture = re.sub(r"\s+", " ", m.group(1)).strip()
        s = s[:m.start(1)] + " " + s[m.end(1):]

    # who is preaching is not part of the title (extract_preacher reads it)
    s = re.sub(r"guest\s+preacher\s*[-–—:]*\s*(\([^)]*\)|[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)?",
               " ", s, flags=re.I)
    s = re.sub(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\s+[Pp]reaching\b", " ", s)

    title = re.sub(r"\([^)]*\)", " ", s)
    title = title.replace("\u201c", "").replace("\u201d", "").replace('"', "")
    title = re.sub(r"\s*[-–—]\s*", " - ", title)
    title = re.sub(r"(\s-\s*)+-", " -", title)              # "a - - b" left by removals
    title = re.sub(r"^[\s\-–—:]+|[\s\-–—:]+$", "", title)
    title = re.sub(r"\s{2,}", " ", title).strip()
    title = re.sub(r"(?<!\.)\.$", "", title)                  # "Asked For." but keep "..."
    return title, normalise_scripture(scripture)


def read_planning_doc(docs, doc_id=None):
    """Return {date: {title, scripture, series, preacher}} for every dated line.

    Years are implicit in the doc, so we walk it in order and roll forward each
    time the month goes backwards. START_YEAR anchors the first dated line; a
    line that is only a year (the doc's "**2025**" heading) resets it, since
    newer series are added at the top of the doc.
    """
    doc = docs.documents().get(documentId=doc_id or PLANNING_DOC_ID).execute()

    entries, year, prev_month, series = {}, START_YEAR, None, ""

    for element in doc.get("body", {}).get("content", []):
        para = element.get("paragraph")
        if not para:
            continue
        runs = para.get("elements", [])
        text = "".join(r.get("textRun", {}).get("content", "") for r in runs).strip()
        if not text:
            continue

        heading = re.fullmatch(r"(20\d\d)", text.replace("*", "").strip())
        if heading:
            year, prev_month = int(heading.group(1)), None
            continue

        # Several weeks can share one paragraph, split by soft line breaks (the
        # Advent block): each dated line is an entry, and the lines under it
        # can supply its scripture ("El Roi, ... (Gen 16:13; Luke 1:48).").
        lines = [l.strip() for l in text.split("\x0b") if l.strip()]
        if not match_doc_date_line(lines[0]):
            bold = [r.get("textRun", {}).get("textStyle", {}).get("bold")
                    for r in runs if r.get("textRun", {}).get("content", "").strip()]
            named = re.match(r"^[\w\s]*\bSeries\s*[-–—:]\s*(\S.*)$", text.replace("*", ""), re.I)
            if bold and all(bold) and 5 < len(text) < 200:
                series = re.sub(r"\([^)]*\)", " ", text.replace("*", ""))
                series = re.sub(r"\s{2,}", " ", series).strip(" :-–—")
            elif named and len(text) < 120:               # "Advent Series - The God Who..."
                series = named.group(1).strip()
            continue

        last = None
        for line in lines:
            hit = match_doc_date_line(line)
            if not hit:
                if last is not None and not entries[last]["scripture"]:
                    _, found = split_entry(line)
                    entries[last]["scripture"] = found
                continue
            last = None
            month, day, consumed = hit
            if prev_month is not None and month < prev_month:
                year += 1
            prev_month = month

            title, scripture = split_entry(line[consumed:])
            # Advent weeks lead with the candle theme: "Hope – The God Who Sees."
            title = re.sub(r"^(Hope|Peace|Joy|Love)\s+-\s+(?=\S)", "", title)
            try:
                key = date(year, month, day)
            except ValueError:
                continue
            if key not in entries:
                entries[key] = {
                    "title": title,
                    "scripture": scripture,
                    # "(standalone)" on the line: a one-off inside a series' run
                    "series": "" if re.search(r"\bstand-?\s?alone\b", line, re.I) else series,
                    "preacher": extract_preacher(line),
                    "guest": is_guest(line),
                }
                last = key
    return entries


# --------------------------------------------------------------------------
# metadata
# --------------------------------------------------------------------------

TITLE_SUFFIX = "Eastpoint Church Durham"
MAX_TITLE = 100                      # YouTube's limit
# When a title runs long, the church name gives way a word at a time before
# the sermon title is shortened.
SUFFIX_FALLBACKS = ("Eastpoint Church Durham", "Eastpoint Church", "Eastpoint", None)


def build_title(entry, service_date):
    """`Title | Scripture | Preacher | Eastpoint Church Durham`. build_site.py
    parses the first three segments. Over 100 characters, drop "Durham", then
    "Church", then "Eastpoint", and only then shorten the sermon title."""
    if entry and entry["title"]:
        head = entry["title"]
    else:       # not the scripture: it is already the next segment
        head = "Sunday Service " + service_date.strftime("%B %-d, %Y")

    # Always emit the three segments build_site.py reads. It takes parts[1] as
    # the scripture and parts[2] as the preacher; with only two segments it would
    # take the preacher's name as the scripture reference and then fall back to
    # the default preacher — wrong on both counts.
    scripture = entry["scripture"] if entry and entry["scripture"] else ""
    parts = [head, scripture, entry["preacher"] if entry else DEFAULT_PREACHER]

    for suffix in SUFFIX_FALLBACKS:
        title = " | ".join(parts + ([suffix] if suffix else []))
        if len(title) <= MAX_TITLE:
            return title

    # Still too long with no church name: trim the sermon title only.
    room = MAX_TITLE - (len(title) - len(head)) - 1
    parts[0] = head[:max(room, 10)].rstrip()
    return " | ".join(parts)[:MAX_TITLE]


VISIT_URL = "https://www.eastpointdurham.com/visit"
INSTAGRAM_URL = "https://instagram.com/eastpointdurham"


def description_footer(scripture=""):
    """The same close on every sermon description: when and where we meet, how
    to visit, where to follow, and hashtags (YouTube shows the first three
    above the title)."""
    tags = ["#EastpointChurch", "#DurhamNC"]
    book = re.match(r"((?:[1-3]\s)?[A-Za-z]+)", scripture or "")
    if book:
        tags.append("#" + book.group(1).replace(" ", ""))
    return "\n".join([
        f"{CHURCH_NAME} · Sundays at 10am · Oak Grove Elementary, Durham, NC",
        f"Plan a visit: {VISIT_URL}",
        f"Follow on Instagram: {INSTAGRAM_URL}",
        "Subscribe for a new sermon every week.",
        "",
        " ".join(tags),
    ])


NOTES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "description_notes.json")


def description_note(service_date=None, video_id=None):
    """A line for one Sunday's description, kept in description_notes.json by
    service date ("2026-11-29": "Artwork used with permission from ..."): an
    artwork credit, say. Public text only: this repo is public. Looked up by
    video id through uploaded_sermons.json when the date is not to hand."""
    try:
        with open(NOTES_FILE, encoding="utf-8") as f:
            notes = json.load(f)
    except (OSError, ValueError):
        return ""
    if service_date is None and video_id:
        try:
            with open(os.path.join(os.path.dirname(NOTES_FILE), STATE_FILE), encoding="utf-8") as f:
                state = json.load(f)
        except (OSError, ValueError):
            state = []
        service_date = next((r["service_date"] for r in state if r.get("video_id") == video_id), None)
    if service_date is None:
        return ""
    key = service_date.isoformat() if hasattr(service_date, "isoformat") else str(service_date)[:10]
    return str(notes.get(key) or "").strip()


def with_note(description, note):
    """The description with the note added just above the closing footer
    (once: a description that already carries it is returned unchanged)."""
    if not note or note in description:
        return description
    footer = f"{CHURCH_NAME} · Sundays"
    at = description.find(footer)
    if at < 0:
        return description.rstrip() + "\n\n" + note
    return description[:at].rstrip() + "\n\n" + note + "\n\n" + description[at:]


def build_description(entry, service_date):
    pretty = service_date.strftime("%B %-d, %Y")
    lines = []
    if entry and entry["title"]:
        lines.append(entry["title"])
    lines.append(f"Preached {pretty} at {CHURCH_NAME} in Durham, NC.")
    lines.append("")
    if entry and entry["scripture"]:
        lines.append(f"Scripture: {entry['scripture']}")
    if entry and entry["series"]:
        lines.append(f"Series: {entry['series']}")
    note = description_note(service_date)
    if note:
        lines += ["", note]
    lines += ["", description_footer(entry["scripture"] if entry else "")]
    return "\n".join(lines)[:4900]


def build_tags(entry):
    tags = ["sermon", CHURCH_NAME, "Durham NC", "church", "Christian"]
    if entry:
        if entry["series"]:
            tags.append(re.sub(r'["\']', "", entry["series"])[:40])
        if entry["scripture"]:
            tags.append(entry["scripture"])
            book = re.match(r"((?:[1-3]\s*)?[A-Z][a-z]+)", entry["scripture"])
            if book:
                tags.append(book.group(1))
    out, seen, total = [], set(), 0
    for t in tags:
        t = t.replace(",", " ").strip()[:60]
        if not t or t.lower() in seen or total + len(t) + 1 > 480:
            continue
        seen.add(t.lower())
        out.append(t)
        total += len(t) + 1
    return out


# --------------------------------------------------------------------------
# drive + youtube io
# --------------------------------------------------------------------------

def list_folder(drive, folder_id):
    out, token = [], None
    while True:
        resp = drive.files().list(
            q=f"'{folder_id}' in parents and trashed = false",
            fields="nextPageToken, files(id,name,mimeType,size,createdTime)",
            pageSize=200, supportsAllDrives=True, includeItemsFromAllDrives=True,
            pageToken=token,
        ).execute()
        out.extend(resp.get("files", []))
        token = resp.get("nextPageToken")
        if not token:
            return out


def download(drive, file_id, dest):
    req = drive.files().get_media(fileId=file_id, supportsAllDrives=True)
    with open(dest, "wb") as fh:
        dl = MediaIoBaseDownload(fh, req, chunksize=64 * 1024 * 1024)
        done, last = False, -1
        while not done:
            status, done = dl.next_chunk(num_retries=NET_RETRIES)
            if status:
                pct = int(status.progress() * 100)
                if pct >= last + 20:
                    print(f"    download {pct}%", flush=True)
                    last = pct


def upload_to_youtube(youtube, path, title, description, tags):
    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": YOUTUBE_CATEGORY_ID,
        },
        "status": {
            "privacyStatus": "private",          # draft, for human review
            "selfDeclaredMadeForKids": False,
            "embeddable": True,
        },
    }
    media = MediaFileUpload(path, chunksize=32 * 1024 * 1024, resumable=True,
                            mimetype="video/*")
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    response, last = None, -1
    while response is None:
        status, response = request.next_chunk(num_retries=NET_RETRIES)
        if status:
            pct = int(status.progress() * 100)
            if pct >= last + 20:
                print(f"    upload {pct}%", flush=True)
                last = pct
    return response["id"]


VIDEO_RE = re.compile(r"\.(mp4|mov|m4v)$", re.I)
BUMPER_HOLD = 1.0       # seconds the bumper's last frame holds before it fades
BUMPER_FADE = 1.0       # seconds it takes to dissolve into the sermon


def pick_bumper(files, series):
    """The series' bumper video in Series Graphics ("All In bumper.mp4"), or None."""
    import thumbnail
    hits = [f for f in files if VIDEO_RE.search(f["name"]) and "bumper" in f["name"].lower()
            and thumbnail.matches_series(re.sub(r"(?i)\s*bumper", "", f["name"]), series)]
    return min(hits, key=lambda f: (len(f["name"]), f["name"])) if hits else None


def series_bumper(drive, entry, tmp):
    """Download this Sunday's series bumper, if the series has one. SERMON_BUMPER=off
    skips it. Never raises: the sermon goes up without it."""
    if os.environ.get("SERMON_BUMPER", "on").lower() in ("off", "0", "no"):
        return None
    series = (entry or {}).get("series") or ""
    if not series:
        return None
    try:
        import thumbnail
        folder = thumbnail._folder(drive, "SERIES_GRAPHICS_FOLDER_ID", "Series Graphics",
                                   SERMON_FOLDER_ID)
        f = pick_bumper(list_folder(drive, folder), series)
        if not f:
            print(f"  no bumper for {thumbnail.series_key(series)!r} in Series Graphics", flush=True)
            return None
        path = os.path.join(tmp, "bumper" + os.path.splitext(f["name"])[1])
        download(drive, f["id"], path)
        print(f"  bumper: {f['name']}", flush=True)
        return path
    except Exception as e:
        print(f"  ! bumper unavailable ({e}); uploading without it", flush=True)
        return None


def bumper_graph(base_filter, bumper_len, width, height, fps):
    """filter_complex that lays the bumper over the opening of the sermon (whose
    sound plays underneath), holds its last frame, then dissolves into the video."""
    fade_at = bumper_len + BUMPER_HOLD
    base = f"[0:v]{base_filter + ',' if base_filter else ''}format=yuv420p[base]"
    bump = (f"[1:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps={fps},format=yuva420p,"
            f"tpad=stop_mode=clone:stop_duration={BUMPER_HOLD + BUMPER_FADE},"
            f"fade=t=out:st={fade_at:.2f}:d={BUMPER_FADE}:alpha=1[bump]")
    return f"{base};{bump};[base][bump]overlay=eof_action=pass,format=yuv420p[v]"


def _video_shape(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,r_frame_rate", "-of", "csv=p=0", path],
                         capture_output=True, text=True, check=True).stdout.strip().split(",")
    return int(out[0]), int(out[1]), out[2]


def finish_video(video_path, workdir, bumper=None):
    """(path, notes, audio_cleaned): the sermon as it goes to YouTube, with
      - the picture graded like the reels (grade.py: white balance, levels, a
        gentle filmic look, measured once over the whole sermon so nothing
        flickers), re-encoded near-lossless (SERMON_GRADE=off skips it), and
      - the sound cleaned like the podcast and reels (audio.py: rumble and hiss
        out, pauses kept from swelling) and levelled to YouTube's -14 LUFS
        (SERMON_AUDIO=off skips it).
    Both in one encode, near-lossless (see below); the board recording, when
    there is one, was already swapped in (board_audio.py) before this. Grading costs about real time on the runner (a 40 min
    sermon, ~40 min); the sound alone is quick. The original path comes back
    when both are off or the encode fails. Never raises."""
    off = ("off", "0", "no")
    do_grade = os.environ.get("SERMON_GRADE", "on").lower() not in off
    do_audio = os.environ.get("SERMON_AUDIO", "on").lower() not in off
    notes, lut, clean = [], "", None
    try:
        if do_grade:
            import grade
            import trim_start
            dur = trim_start.duration(video_path)
            lut, info = grade.grade_filter(video_path, 0.0, dur, workdir, "sermon_grade")
            notes.append(f"colour: {info}" if lut else f"colour: left as shot ({info.get('grade')})")
        if do_audio:
            import audio
            clean, info = audio.filters(video_path)
            notes.append(f"sound: {info}")
        if bumper:
            notes.append("bumper over the opening")
        if not lut and clean is None and not bumper:
            return video_path, notes, False
        chain = ",".join(f for f in (clean, "loudnorm=I=-14:TP=-1.5:LRA=11",
                                     "aresample=48000") if f)
        out = os.path.join(workdir, "finished.mov")
        # quality: CRF 12 is visually lossless with headroom (measured: an
        # identity grade at CRF 12 is within 1.5 dB of a lossless 8-bit 4:2:0
        # copy, which is what YouTube streams anyway); same size and frame rate
        # as shot; the sound stays uncompressed (24-bit PCM) for YouTube to encode
        x264 = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-profile:v", "high"]
        sound = (["-af", chain, "-c:a", "pcm_s24le"] if clean is not None
                 else ["-c:a", "copy"])
        if bumper:
            import trim_start
            w, h, fps = _video_shape(video_path)
            graph = bumper_graph(lut, trim_start.duration(bumper), w, h, fps)
            cmd = (["ffmpeg", "-v", "error", "-y", "-i", video_path, "-i", bumper,
                    "-filter_complex", graph, "-map", "[v]", "-map", "0:a?"] + x264 + sound + [out])
        else:
            video = (["-vf", f"{lut},format=yuv420p"] + x264) if lut else ["-c:v", "copy"]
            cmd = (["ffmpeg", "-v", "error", "-y", "-i", video_path,
                    "-map", "0:v:0", "-map", "0:a?"] + video + sound + [out])
        subprocess.run(cmd, check=True)
        return out, notes, clean is not None
    except Exception as e:                       # the sermon as shot beats no sermon
        if bumper:                               # try again without the bumper first
            print(f"  ! bumper overlay failed ({e}); finishing without it", flush=True)
            return finish_video(video_path, workdir, None)
        return video_path, notes + [f"finishing failed ({e}); uploading as shot"], False


def extract_audio(video_path, mp3_path, clean_first=True):
    """Podcast MP3: hiss and rumble cleaned (audio.py) unless the video's sound
    already was (finish_video), then podcast loudness (-16 LUFS, -1.5 dBTP),
    mono 96 kbps."""
    clean = ""
    if clean_first:
        import audio
        clean, info = audio.filters(video_path)
        print(f"  audio: {info}", flush=True)
    chain = ",".join(f for f in (clean, "loudnorm=I=-16:TP=-1.5:LRA=11", "aresample=44100") if f)
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", video_path, "-vn", "-af", chain, "-ac", "1", "-b:a", "96k",
        "-codec:a", "libmp3lame", mp3_path,
    ], check=True)


def upload_file(drive, path, name, folder_id, mime):
    return drive.files().create(
        body={"name": name, "parents": [folder_id]},
        media_body=MediaFileUpload(path, mimetype=mime, resumable=True),
        fields="id,webViewLink", supportsAllDrives=True,
    ).execute(num_retries=NET_RETRIES)


# --------------------------------------------------------------------------

def prepare_source(drive, video, entry, service_date, video_path, tmp):
    """Download the recording, swap in the board audio and trim to the
    scripture reading: the source for both the YouTube video and the MP3."""
    print("  downloading from Drive…", flush=True)
    download(drive, video["id"], video_path)
    import board_audio
    synced, note = board_audio.from_drive(drive, SERMON_FOLDER_ID, video_path,
                                          service_date, tmp, list_folder, download,
                                          parse_date_from_filename)
    if note:
        print(f"  {note}", flush=True)
    if synced != video_path:
        os.remove(video_path)          # runners only have so much disk
        video_path = synced

    import trim_start
    trimmed, note = trim_start.to_scripture(
        video_path, entry["scripture"] if entry else "", tmp)
    if note:
        print(f"  {note}", flush=True)
    if trimmed != video_path:
        os.remove(video_path)
        video_path = trimmed
    return video_path


def repair(drive, state, videos):
    """REPAIR_DATE: for a Sunday already on YouTube, make a missing podcast MP3,
    retitle the draft from the planning doc if its line changed (e.g. a title
    added after the upload), and remake the thumbnail. The video itself is
    left alone; an MP3 already in Drive is kept."""
    record = next((s for s in reversed(state) if s["service_date"] == REPAIR_DATE), None)
    if not record:
        print(f"No uploaded draft on record for {REPAIR_DATE}; nothing to repair.")
        return 1
    video = next((v for v in videos if v["id"] == record["drive_file_id"]), None)
    if not video:
        print(f"{record['drive_file_name']} is no longer in the Sermons folder.")
        return 1
    service_date = date.fromisoformat(REPAIR_DATE)
    entry = read_planning_doc(docs_service()).get(service_date)
    stem = f"Sermon {service_date.isoformat()}"
    print(f"Repairing {REPAIR_DATE}: {record['title']} "
          f"(draft {record['video_id']} kept as it is)")

    if any(f["name"] == f"{stem}.mp3" for f in list_folder(drive, PODCAST_FOLDER_ID)):
        print(f"  {stem}.mp3 is already in Drive; kept")
    elif DRY_RUN:
        print(f"  [dry run] would make {stem}.mp3")
    else:
        with tempfile.TemporaryDirectory() as tmp:
            ext = os.path.splitext(video["name"])[1] or ".mp4"
            video_path = prepare_source(drive, video, entry, service_date,
                                        os.path.join(tmp, "input" + ext), tmp)
            mp3_path = os.path.join(tmp, f"{stem}.mp3")
            print("  extracting audio…", flush=True)
            extract_audio(video_path, mp3_path, clean_first=True)
            print(f"  audio {os.path.getsize(mp3_path) / 1e6:.1f} MB", flush=True)
            os.remove(video_path)
            up = upload_file(drive, mp3_path, f"{stem}.mp3", PODCAST_FOLDER_ID, "audio/mpeg")
            print(f"  mp3 in Drive: {up.get('webViewLink')}")

    title = build_title(entry, service_date)
    note = description_note(service_date)
    if title == record["title"]:
        print("  title already matches the planning doc")
    if DRY_RUN:
        if title != record["title"]:
            print(f"  [dry run] would retitle the draft: {title}")
        if note:
            print(f"  [dry run] would add to the description: {note}")
    elif title != record["title"] or note:
        changed = retitle(youtube_service(), record["video_id"], title, note)
        if title != record["title"]:
            record["title"] = title
            save_state(state)
            print(f"  draft retitled: {title}")
        if note:
            print(f"  description note {'added' if changed else 'already there'}: {note}")

    if AUTO_THUMBNAILS and not DRY_RUN:
        import thumbnail                       # never raises; logs and moves on
        thumbnail.add_thumbnail(drive, youtube_service(), entry, service_date,
                                record["video_id"], SERMON_FOLDER_ID)
    return 0


def retitle(youtube, video_id, title, note=""):
    """Set a draft's title (and add a description note, if any), keeping the rest
    of its description, tags, category and privacy (videos.update replaces the
    whole snippet, so the rest is sent back). True if the note was added."""
    snip = youtube.videos().list(part="snippet", id=video_id).execute()["items"][0]["snippet"]
    old = snip.get("description", "")
    description = with_note(old, note)
    if title == snip.get("title") and description == old:
        return False
    youtube.videos().update(part="snippet", body={"id": video_id, "snippet": {
        "title": title,
        "categoryId": snip.get("categoryId", YOUTUBE_CATEGORY_ID),
        "description": description,
        "tags": snip.get("tags", []),
        "defaultLanguage": snip.get("defaultLanguage", "en"),
    }}).execute(num_retries=NET_RETRIES)
    return description != old


def added_time(video, seen, now):
    """When the recording reached Drive. Its createdTime comes from the camera's
    clock, so one in the future (a camera set to 2034) is not trusted: then it
    is when this script first saw the file (seen: drive id -> ISO time, kept in
    SEEN_FILE and filled in here)."""
    try:
        made = datetime.fromisoformat(video["createdTime"].replace("Z", "+00:00"))
        if (made - now).total_seconds() <= 3600:
            return made
    except (KeyError, ValueError, AttributeError):
        pass
    first = seen.setdefault(video.get("id", video["name"]), now.isoformat())
    return datetime.fromisoformat(first)


def waits_for_board(video, files, now=None, seen=None):
    """True while a new recording should wait for its soundboard audio."""
    import board_audio
    if BOARD_WAIT_HOURS <= 0 or board_audio.find_board(
            files, parse_date_from_filename(video["name"]), parse_date_from_filename):
        return False
    now = now or datetime.now(timezone.utc)
    made = added_time(video, {} if seen is None else seen, now)
    return (now - made).total_seconds() < BOARD_WAIT_HOURS * 3600


def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_seen(seen):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(seen, f, indent=2, sort_keys=True)
        f.write("\n")


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    return []


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def replace_old(drive, youtube, old, stem, keep_mp3_id):
    """Delete the drafts and trash the MP3s that a re-upload replaces."""
    from googleapiclient.errors import HttpError
    for o in old:
        try:
            youtube.videos().delete(id=o["video_id"]).execute()
            print(f"  replaced draft {o['video_id']} deleted")
        except HttpError as e:
            if e.resp.status != 404:
                raise
            print(f"  replaced draft {o['video_id']} was already gone")
    for f in list_folder(drive, PODCAST_FOLDER_ID):
        if f["name"] == f"{stem}.mp3" and f["id"] != keep_mp3_id:
            drive.files().update(fileId=f["id"], body={"trashed": True},
                                 supportsAllDrives=True).execute()
            print(f"  replaced mp3 {f['id']} moved to Drive trash")


def main():
    state = load_state()
    done_ids = {s["drive_file_id"] for s in state}

    drive = drive_service()
    files = list_folder(drive, SERMON_FOLDER_ID)
    videos = [f for f in files if is_sermon_video(f["name"], f.get("mimeType"))]
    now, seen = datetime.now(timezone.utc), load_seen()
    videos.sort(key=lambda f: (parse_date_from_filename(f["name"]), added_time(f, seen, now)))
    live = {v["id"] for v in videos} - done_ids
    seen = {k: t for k, t in seen.items() if k in live}    # forget uploaded / removed files
    save_seen(seen)

    if REPAIR_DATE:
        return repair(drive, state, videos)

    todo = [v for v in videos if v["id"] not in done_ids
            and on_or_after_cutoff(parse_date_from_filename(v["name"]), UPLOAD_SINCE)]
    replaced = []
    if REPLACE_DATE:
        # one recording only: the newest for that Sunday, and only its own old
        # record(s) go (a re-exported file has a new id: then the date's records)
        same_day = [v for v in videos
                    if parse_date_from_filename(v["name"]) == date.fromisoformat(REPLACE_DATE)]
        todo = same_day[-1:]
        if todo:
            replaced = ([s for s in state if s["drive_file_id"] == todo[0]["id"]]
                        or [s for s in state if s["service_date"] == REPLACE_DATE])
        print(f"Re-making the {REPLACE_DATE} draft"
              + (f" (replaces {', '.join(s['video_id'] for s in replaced)})" if replaced else ""))
    waiting = [v for v in todo if waits_for_board(v, files, now, seen)]
    for v in waiting:
        print(f"{v['name']}: no soundboard audio yet — waiting up to {BOARD_WAIT_HOURS:g} h")
    todo = [v for v in todo if v not in waiting]
    if not todo:
        print("No new sermon videos.")
        return 0

    print(f"{len(todo)} new sermon video(s); processing up to {MAX_PER_RUN}.")
    plan = read_planning_doc(docs_service())
    print(f"Planning doc: {len(plan)} dated entries.")

    youtube = None if DRY_RUN else youtube_service()

    for video in todo[:MAX_PER_RUN]:
        service_date = parse_date_from_filename(video["name"])
        entry = plan.get(service_date)
        if not entry:
            print(f"  ! No planning-doc line for {service_date} — generic title. "
                  f"Fix it in YouTube Studio before publishing.")
        elif not entry["scripture"]:
            print(f"  ! No scripture reference for {service_date}; the title will "
                  f"have an empty middle segment. Fix in Studio before publishing.")
        if entry and not entry["title"]:
            print(f"  ! No sermon title in the planning doc for {service_date}; using "
                  f"\"Sunday Service ...\". Fix in Studio before publishing.")

        title = build_title(entry, service_date)
        description = build_description(entry, service_date)
        tags = build_tags(entry)
        size_gb = int(video.get("size", 0)) / 1e9

        print(f"\n=== {video['name']} ({size_gb:.2f} GB)")
        print(f"    title: {title}")
        print(f"    tags:  {', '.join(tags)}")

        if DRY_RUN:
            print("    [dry run — nothing uploaded]")
            print("    description:")
            for line in description.splitlines():
                print("      " + line)
            continue

        stem = f"Sermon {service_date.isoformat()}"
        with tempfile.TemporaryDirectory() as tmp:
            ext = os.path.splitext(video["name"])[1] or ".mp4"
            video_path = os.path.join(tmp, "input" + ext)
            mp3_path = os.path.join(tmp, f"{stem}.mp3")

            video_path = prepare_source(drive, video, entry, service_date, video_path, tmp)

            print("  colour and sound…", flush=True)
            finished, notes, sound_cleaned = finish_video(
                video_path, tmp, series_bumper(drive, entry, tmp))
            for note in notes:
                print(f"  {note}", flush=True)
            if finished != video_path:
                os.remove(video_path)
                video_path = finished

            print("  uploading to YouTube (private)…", flush=True)
            video_id = upload_to_youtube(youtube, video_path, title, description, tags)
            print(f"  draft: https://studio.youtube.com/video/{video_id}/edit")
            state = [s for s in state if s not in replaced]
            state.append({                     # on record now, whatever fails next
                "drive_file_id": video["id"],
                "drive_file_name": video["name"],
                "service_date": service_date.isoformat(),
                "video_id": video_id,
                "title": title,
            })
            save_state(state)

            print("  extracting audio…", flush=True)
            extract_audio(video_path, mp3_path, clean_first=not sound_cleaned)
            print(f"  audio {os.path.getsize(mp3_path) / 1e6:.1f} MB", flush=True)
            os.remove(video_path)          # runners only have so much disk

            up = upload_file(drive, mp3_path, f"{stem}.mp3", PODCAST_FOLDER_ID, "audio/mpeg")
            print(f"  mp3 in Drive: {up.get('webViewLink')}")

        if AUTO_THUMBNAILS:                    # paused: the team makes its own
            import thumbnail                   # never raises; logs and moves on
            thumbnail.add_thumbnail(drive, youtube, entry, service_date, video_id,
                                    SERMON_FOLDER_ID)

        if replaced:                           # last: the new draft is on record first
            replace_old(drive, youtube, replaced, stem, up["id"])

    remaining = len(todo) - min(len(todo), MAX_PER_RUN)
    if remaining:
        print(f"\n{remaining} still pending; the next run picks them up.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
