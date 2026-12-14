"""
Tests for upload_sermon.py metadata generation, run against the real filenames
in the Drive folder and the real lines in the sermon planning doc.

The title format matters: build_site.py parses `Title | Scripture | Preacher`,
so a malformed title silently drops the sermon from the archive.

Run: python test_upload_sermon.py
"""
import sys
from datetime import date

import upload_sermon as U

PASS = FAIL = 0


def check(label, got, want):
    global PASS, FAIL
    if got == want:
        PASS += 1
    else:
        FAIL += 1
        print(f"FAIL {label}\n   got:  {got!r}\n   want: {want!r}")


# --- filenames actually in the Sermons folder ------------------------------

for name, want_date, want_is in [
    ("Sermon_08-09-26.mp4",              date(2026, 8, 9),  True),
    ("Sermon 07-26-26.mp4",              date(2026, 7, 26), True),
    ("Sermon 6-21-26.mp4",               date(2026, 6, 21), True),
    ("Sermon_05-24-26.mp4",              date(2026, 5, 24), True),
    ("Sermon 5-3-26.mp4",                date(2026, 5, 3),  True),
    ("Copy of Sermon 5-10-26.mp4",       date(2026, 5, 10), False),
    ("Copy of sermon-3-15-26.mov",       date(2026, 3, 15), False),
    ("Sermon Reel 08-09-26.mp4",         date(2026, 8, 9),  False),
    ("Copy of 2-8-26 Baptisms.mp4",      date(2026, 2, 8),  False),
    ("Easter Invite 2026.mov",           None,              False),
    ("Carol Funeral.mp4",                None,              False),
    ("Messy Olympics 2026.mp4",          None,              False),
]:
    check(f"date({name})", U.parse_date_from_filename(name), want_date)
    mime = "video/quicktime" if name.lower().endswith(".mov") else "video/mp4"
    check(f"is_sermon({name})", U.is_sermon_video(name, mime), want_is)

check("non-video rejected", U.is_sermon_video("Sermon 8.9.26.proplaylist", "application/x-zip"), False)


# --- planning-doc line parsing ---------------------------------------------

for line, want_title, want_scripture in [
    ("Aug 9 - Ephesians 3:14-21 - Praying for Immeasurably More",
     "Praying for Immeasurably More", "Ephesians 3:14–21"),
    ("Oct. 19 -  John 4 - Living Water", "Living Water", "John 4"),
    ("Sept. 28 - “The Source of Real Life” – John 1:1-14",
     "The Source of Real Life", "John 1:1–14"),
    ("Mar. 29 - Palm Sunday - Luke 19:28-42", "Palm Sunday", "Luke 19:28–42"),
    ("Nov. 30 - Advent - Hope in the Midst of Darkness  - Isaiah 9:1-7 NIV",
     "Advent - Hope in the Midst of Darkness", "Isaiah 9:1–7"),
    # who is preaching stays out of the title
    ("Oct. 4 - Guest Preacher - Brentley Wright- Acts 3:1-10 - \u201cMore Than What I Asked For.\u201d ",
     "More Than What I Asked For", "Acts 3:1–10"),
    ("May 3 - Isaiah 43 - Guest Preacher (Brentley Wright) The God who Redeems",
     "The God who Redeems", "Isaiah 43"),
    ("Mar. 22 - - Kevin Preaching - Colossians 4:7-18 - Christ in Community",
     "Christ in Community", "Colossians 4:7–18"),
    ("June 14 - James 1:5-7 – “Hearing From God” (Guest Preacher - Chris Hankins)",
     "Hearing From God", "James 1:5–7"),
    ("Oct. 11 - Mark 1:21-34 - ", "", "Mark 1:21–34"),
    # ranges across chapters, with or without spaces
    ("Nov. 8 - Mark 2:18 - 3:6 - ", "", "Mark 2:18–3:6"),
    ("Nov. 8 - Mark 2:18 - 3:6 - A Title", "A Title", "Mark 2:18–3:6"),
    ("Feb 15 - Colossians 1:21-2:5 - What Jesus means for you",
     "What Jesus means for you", "Colossians 1:21–2:5"),
]:
    hit = U.match_doc_date_line(line)
    assert hit, line
    title, scripture = U.split_entry(line[hit[2]:])
    check(f"title({line[:24]})", title, want_title)
    check(f"scripture({line[:24]})", scripture, want_scripture)

# En-dash normalisation matches the existing archive ('Luke 18:1–8').
check("scripture uses en-dash", U.normalise_scripture("Luke 18:1-8"), "Luke 18:1–8")
check("en-dash left alone", U.normalise_scripture("Luke 18:1–8"), "Luke 18:1–8")


# --- guest preachers, which the old Apps Script version got wrong ----------
check("guest week marked", U.is_guest("Nov. 1 - Mark 2:13-17 - You Can't Restrict the Healer - Guest Preacher Riley Davis"), True)
check("staff fill-in is not a guest week", U.is_guest("Sept. 13 - (Peter out, Kevin Preaching) - John 15 - How do I grow"), False)
check("an ordinary week is not a guest week", U.is_guest("Oct. 18 - Mark 1:35-45 - Jesus Goes Viral"), False)

for line, want in [
    ("June 14 - James 1:5-7 – “Hearing From God” (Guest Preacher - Chris Hankins)", "Chris Hankins"),
    ("July 19 - Daniel 9:1-19 (Check with Ben for Reading) Guest Preacher - Ben Uthe", "Ben Uthe"),
    ("May 3 - Isaiah 43 - Guest Preacher (Brentley Wright) The God who Redeems", "Brentley Wright"),
    ("Mar. 22 - - Kevin Preaching - Colossians 4:7-18 - Christ in Community", "Kevin"),
    ("Sept. 13 - (Peter out, Kevin Preaching) - John 15 - How do I grow?", "Kevin"),
    ("Aug 9 - Ephesians 3:14-21 - Praying for Immeasurably More", "Peter Frey"),
    ("Oct. 19 -  John 4 - Living Water", "Peter Frey"),
]:
    check(f"preacher({line[:26]})", U.extract_preacher(line), want)


# --- assembled titles -------------------------------------------------------

entry = {"title": "Praying for Immeasurably More", "scripture": "Ephesians 3:14–21",
         "series": '"Teach us to Pray"', "preacher": "Peter Frey"}
title = U.build_title(entry, date(2026, 8, 9))
check("title format",
      title, "Praying for Immeasurably More | Ephesians 3:14–21 | Peter Frey | Eastpoint Church Durham")
check("four segments", title.count("|"), 3)
check("within YouTube limit", len(title) <= 100, True)

guest = {"title": "Hearing From God", "scripture": "James 1:5–7",
         "series": "", "preacher": "Chris Hankins"}
check("guest preacher in title",
      U.build_title(guest, date(2026, 6, 14)),
      "Hearing From God | James 1:5–7 | Chris Hankins | Eastpoint Church Durham")

# A very long title must still keep all three segments, or build_site.py drops it.
longy = {"title": "A" * 140, "scripture": "Luke 18:1–8", "series": "", "preacher": "Peter Frey"}
lt = U.build_title(longy, date(2026, 8, 16))
check("long title truncated", len(lt) <= 100, True)
check("long title keeps the parser's segments", lt.count("|"), 2)
check("church name goes before the sermon title is cut", "Eastpoint" in lt, False)

# The church name shortens a word at a time: Durham, then Church, then Eastpoint.
def _t(n):
    return U.build_title({"title": "T" * n, "scripture": "Luke 18:1–8", "series": "",
                          "preacher": "Peter Frey"}, date(2026, 8, 16))
check("fits: full church name", _t(40).endswith("| Eastpoint Church Durham"), True)
check("drops Durham first", _t(50).endswith("| Eastpoint Church"), True)
check("then Church", _t(58).endswith("| Eastpoint"), True)
check("then Eastpoint", _t(70).endswith("| Peter Frey"), True)
check("sermon title never cut while the name can give way", _t(70).startswith("T" * 70), True)
check("every length within 100", all(len(_t(n)) <= 100 for n in range(0, 160)), True)

# A planning-doc line with scripture but no sermon title yet.
untitled = U.build_title({"title": "", "scripture": "Mark 1:21–34", "series": "",
                          "preacher": "Peter Frey"}, date(2026, 10, 11))
check("untitled uses the date, not the scripture twice", untitled,
      "Sunday Service October 11, 2026 | Mark 1:21–34 | Peter Frey | Eastpoint Church Durham")

# No planning-doc entry at all.
none_title = U.build_title(None, date(2026, 9, 6))
check("fallback keeps all segments", none_title.count("|"), 3)
check("fallback names preacher", none_title.split(" | ")[2], "Peter Frey")


# --- round-trip through build_site.py's parser ------------------------------
# The real check: does what we generate survive what the archive reads?

import os                                    # noqa: E402
os.environ.setdefault("YOUTUBE_API_KEY", "unused")
from test_privacy_handling import FakeYouTube, item        # noqa: E402
from build_site import get_channel_videos                  # noqa: E402

generated = [
    U.build_title(entry, date(2026, 8, 9)),
    U.build_title(guest, date(2026, 6, 14)),
    lt,
    none_title,
]
fake = FakeYouTube([item(f"v{i}", t, "private") for i, t in enumerate(generated)], "x")
_, parsed = get_channel_videos(fake, None)

check("every generated title survives the parser", len(parsed), len(generated))
check("parsed title", parsed[0]["title"], "Praying for Immeasurably More")
check("parsed scripture", parsed[0]["scripture"], "Ephesians 3:14–21")
check("parsed preacher", parsed[0]["preacher"], "Peter Frey")
check("parsed guest preacher", parsed[1]["preacher"], "Chris Hankins")


# --- description and tags ---------------------------------------------------

desc = U.build_description(entry, date(2026, 8, 9))
check("description mentions the date", "August 9, 2026" in desc, True)
check("description carries scripture", "Scripture: Ephesians 3:14–21" in desc, True)
check("description within limit", len(desc) <= 4900, True)
check("description links to plan a visit", "https://www.eastpointdurham.com/visit" in desc, True)
check("description links Instagram", "https://instagram.com/eastpointdurham" in desc, True)
check("description ends with hashtags", desc.splitlines()[-1], "#EastpointChurch #DurhamNC #Ephesians")
check("numbered book hashtag", U.description_footer("1 Corinthians 15:1–6").splitlines()[-1].split()[-1],
      "#1Corinthians")
check("no scripture, no book hashtag", U.description_footer("").splitlines()[-1],
      "#EastpointChurch #DurhamNC")

tags = U.build_tags(entry)
check("tags include scripture", "Ephesians 3:14–21" in tags, True)
check("tags include book", "Ephesians" in tags, True)
check("tags no duplicates", len(tags), len(set(t.lower() for t in tags)))
check("tags within YouTube 500-char budget", len(",".join(tags)) <= 500, True)

# upload cutoff
from datetime import date as _d
check("no cutoff allows all", U.on_or_after_cutoff(_d(2026, 8, 9), ""), True)
check("before cutoff skipped", U.on_or_after_cutoff(_d(2026, 9, 27), "2026-10-04"), False)
check("on cutoff kept", U.on_or_after_cutoff(_d(2026, 10, 4), "2026-10-04"), True)
check("after cutoff kept", U.on_or_after_cutoff(_d(2026, 10, 11), "2026-10-04"), True)

# Planning doc with the newest series on top and a bare "2025" heading above the
# older ones (the doc's layout since Aug 2026).
class _FakeDocs:
    def __init__(self, paras):
        self.paras = paras
    def documents(self):
        return self
    def get(self, documentId):
        return self
    def execute(self):
        content = [{"paragraph": {"elements": [{"textRun": {"content": t + "\n",
                    "textStyle": {"bold": b}}}]}} for t, b in self.paras]
        return {"body": {"content": content}}

_start = U.START_YEAR
U.START_YEAR = 2026
plan = U.read_planning_doc(_FakeDocs([
    ("ALL IN: Following Jesus in the Gospel of Mark", True),
    ("Sept 27 - Mark 1:14-20 - Are you all in?", False),
    ("Dec. 27 - New Years Message", False),
    ("2025", True),
    ("Real Life Jesus", True),
    ("Sept. 28 - “The Source of Real Life” – John 1:1-14", False),
    ("Jan. 4 - Multiplying Disciples Together - Matthew 28:18-20", False),
    ("Aug 16 - Luke 18:1-8  Don’t Lose Heart", False),
]), "x")
U.START_YEAR = _start
check("top section is 2026", plan.get(date(2026, 9, 27), {}).get("title"), "Are you all in?")
check("top section scripture", plan.get(date(2026, 9, 27), {}).get("scripture"), "Mark 1:14–20")
check("top section series", plan.get(date(2026, 9, 27), {}).get("series"),
      "ALL IN: Following Jesus in the Gospel of Mark")
check("year heading resets to 2025", date(2025, 9, 28) in plan, True)
check("rolls into 2026 after heading", date(2026, 1, 4) in plan, True)
check("no stray 2027 dates", any(d.year == 2027 for d in plan), False)

# A one-off sermon inside a series' run is marked "(standalone)" in the doc.
plan2 = U.read_planning_doc(_FakeDocs([
    ("ALL IN: Following Jesus in the Gospel of Mark", True),
    ("Sept 27 - Mark 1:14-20 - Are you all in?", False),
    ("Oct. 4 - Guest Preacher - Brentley Wright- Acts 3:1-10 - \u201cMore Than What I Asked For.\u201d (standalone)", False),
    ("Oct. 11 - Mark 1:21-34 - Authority", False),
]), "x")
check("standalone has no series", plan2[date(2025, 10, 4)]["series"], "")
check("standalone title unchanged", plan2[date(2025, 10, 4)]["title"], "More Than What I Asked For")
check("series resumes after a standalone", plan2[date(2025, 10, 11)]["series"],
      "ALL IN: Following Jesus in the Gospel of Mark")
check("standalone description has no series line",
      "Series:" in U.build_description(plan2[date(2025, 10, 4)], date(2026, 10, 4)), False)

# The Advent block (2026): weekday before the date, every week in one paragraph
# split by soft line breaks, scripture on the line under each title, and a
# plain (not bold) "Advent Series - ..." line naming the series.
plan3 = U.read_planning_doc(_FakeDocs([
    ("ALL IN: Following Jesus in the Gospel of Mark", True),
    ("Nov. 22 - Mark 3:20-35 - Jesus Makes Us Family", False),
    ("Advent Series - The God Who\u2026", False),
    ("Sun, Nov 29 \u2013 Hope \u2013 El Roi: The God who Sees. \x0b\t\tEl Roi, \"the God who sees\" "
     "(Gen 16:13; Luke 1:48).\x0b\t\tFor anyone who's felt overlooked.\x0b\x0b"
     "Sun, Dec 6  \u2013 Peace \u2013 The God Who Brings Peace. \x0b\t\tYahweh Shalom, \"the LORD is peace\" "
     "(Judg 6:24; Isa 9:6; Luke 2:14). \x0b\t\tFor anyone running on anxiety.\x0b*** New Member "
     "Presentations + Corporate Communion***\x0b"
     "Thu, Dec 24 \u00b7 Christmas Eve \u2013 The God Who Comes Near. \x0b\t\tImmanuel (Isa 7:14; Matt 1:21\u201323).", False),
    ("Dec. 27 - New Years \u2013 Testimonies", False),
]), "x")
_nov29 = plan3.get(date(2025, 11, 29), {})
check("weekday-led date line read", bool(_nov29), True)
check("advent title, theme word dropped", _nov29.get("title"), "El Roi: The God who Sees")
check("advent scripture from the line below", _nov29.get("scripture"), "Gen 16:13")
check("plain 'Advent Series -' line names the series", _nov29.get("series"), "The God Who\u2026")
check("second week in the same paragraph", plan3.get(date(2025, 12, 6), {}).get("title"), "The God Who Brings Peace")
check("second week scripture", plan3.get(date(2025, 12, 6), {}).get("scripture"), "Judg 6:24")
check("Christmas Eve read", plan3.get(date(2025, 12, 24), {}).get("title"), "Christmas Eve - The God Who Comes Near")
check("week after the block keeps the year", date(2025, 12, 27) in plan3, True)
check("week before the block keeps its series", plan3[date(2025, 11, 22)]["series"],
      "ALL IN: Following Jesus in the Gospel of Mark")

# Description notes (an artwork credit) and hand-made thumbnails -----------
_credit = "Artwork used with permission from Scott Erickson (@Scottthepainter)."
check("note for a dated Sunday", U.description_note(date(2026, 11, 29)), _credit)
check("no note for other Sundays", U.description_note(date(2026, 11, 22)), "")
_vid = next(r["video_id"] for r in __import__("json").load(open(U.STATE_FILE)) if r["service_date"] == "2026-11-29")
check("note found by video id", U.description_note(video_id=_vid), _credit)
check("no note for an unknown video", U.description_note(video_id="nope"), "")
_desc = U.build_description({"title": "The God who Sees", "scripture": "Gen 16:13", "series": "The God Who\u2026",
                             "preacher": "Peter Frey", "guest": False}, date(2026, 11, 29))
check("credit in the upload description", _credit in _desc, True)
check("credit sits above the footer", _desc.index(_credit) < _desc.index("Eastpoint Church · Sundays"), True)
_plain = "Words.\n\nEastpoint Church · Sundays at 10am\nPlan a visit"
_noted = U.with_note(_plain, _credit)
check("note added above the footer", _noted, "Words.\n\n" + _credit + "\n\nEastpoint Church · Sundays at 10am\nPlan a visit")
check("note added once", U.with_note(_noted, _credit), _noted)
check("no footer: note goes at the end", U.with_note("Words.", "N"), "Words.\n\nN")
check("empty note changes nothing", U.with_note(_plain, ""), _plain)

import thumbnail as TH                                         # noqa: E402
_th = [{"name": "Thumbnail 2026-11-29.jpg"}, {"name": "Thumbnail 2026-11-29 (community option 1).jpg"},
       {"name": "Thumbnail 2026-11-29 (custom).JPG"}, {"name": "Thumbnail 2026-11-22 (custom).png"}]
check("custom thumbnail found by date", (TH.custom_name(_th, date(2026, 11, 29)) or {}).get("name"),
      "Thumbnail 2026-11-29 (custom).JPG")
check("no custom thumbnail, none picked", TH.custom_name(_th[:2], date(2026, 11, 29)), None)
import tempfile as _tf, os as _os                              # noqa: E402
from PIL import Image as _Im                                   # noqa: E402
with _tf.TemporaryDirectory() as _d:
    _src = _os.path.join(_d, "in.png")
    _Im.new("RGB", (1920, 1080), (200, 180, 90)).save(_src)
    _out = TH.fit_for_youtube(_src, _os.path.join(_d, "out.jpg"))
    check("custom thumbnail sized for YouTube", _Im.open(_out).size, (1280, 720))
    check("custom thumbnail under 2 MB", _os.path.getsize(_out) < 2_000_000, True)

# YouTube Shorts from a chosen reel (upload_short.py) ----------------------
import upload_short as US                                       # noqa: E402
_fold = [{"name": "2026-12-06 The God Who Brings Peace"}, {"name": "2026-12-13 Sermon"},
         {"name": "notes"}, {"name": "2026-11-29 The God who Sees"}]
check("short: drafts folder by date", US.pick_folder(_fold, "2026-12-06")["name"], "2026-12-06 The God Who Brings Peace")
check("short: latest drafts folder", US.pick_folder(_fold, "latest")["name"], "2026-12-13 Sermon")
check("short: no folder for that date", US.pick_folder(_fold, "2026-12-20"), None)
check("short: reel numbers", US.parse_reels("1, 3 3"), [1, 3])
_st = [{"service_date": "2026-12-13", "video_id": "abc123"}]
check("short: full sermon link", US.sermon_link("2026-12-13", _st), "https://youtu.be/abc123")
check("short: no sermon on record", US.sermon_link("2026-12-20", _st), "")
_clip = {"n": 1, "hook": "Hook", "youtube_title": "What if your grip is costing you joy? #shorts",
         "youtube_description": "Two sentences. Full message: link in bio", "scripture": "Gen 22:14"}
_t, _d, _tg = US.short_metadata(_clip, "https://youtu.be/abc123")
check("short: title from the plan", _t, "What if your grip is costing you joy? #shorts")
check("short: link in bio becomes the sermon link", "Full message: https://youtu.be/abc123" in _d and "link in bio" not in _d, True)
check("short: church footer", "Plan a visit" in _d, True)
_t2, _d2, _ = US.short_metadata({"hook": "A hook", "youtube_description": "Words."}, "https://youtu.be/x")
check("short: #shorts added when missing", _t2, "A hook #shorts")
check("short: link added when the plan has none", _d2.startswith("Words.\n\nFull message: https://youtu.be/x"), True)
_t3, _d3, _ = US.short_metadata({"youtube_title": "word " * 40, "youtube_description": "Full message: link in bio"}, "")
check("short: long title kept under 100 with #shorts", len(_t3) <= 100 and _t3.endswith(" #shorts"), True)
check("short: no sermon yet, link in bio stays", "link in bio" in _d3, True)
check("short: the bold reel file", US.reel_file({"files": {"bold": "r1.mp4"}, "file": "r1.mp4"},
      [{"name": "plan.json"}, {"name": "r1.mp4", "id": "f"}])["id"], "f")
check("short: missing reel file", US.reel_file({"files": {"bold": "r9.mp4"}}, [{"name": "r1.mp4"}]), None)
_wf = open(os.path.join(os.path.dirname(os.path.abspath(U.__file__)), ".github/workflows/upload_short.yml")).read()
check("short workflow never makes anything public", "public" not in _wf.replace("made public", "").replace("nothing is\n# made", ""), True)
check("short upload is private", "\"privacyStatus\": \"private\"" in open(U.__file__).read(), True)

# soundboard audio ---------------------------------------------------------
import board_audio as BA                                       # noqa: E402
from datetime import datetime as _dt, timezone as _tz          # noqa: E402
_files = [{"name": "Sermon 10-11-26.mp4", "mimeType": "video/mp4", "createdTime": "2026-10-11T17:00:00Z"},
          {"name": "Board 10-11-26.wav", "mimeType": "audio/wav", "createdTime": "2026-10-11T17:05:00Z"},
          {"name": "Board 10-04-26.wav", "mimeType": "audio/wav"},
          {"name": "Copy of Board 10-11-26.wav", "mimeType": "audio/wav"},
          {"name": "notes 10-11-26.txt", "mimeType": "text/plain"}]
check("board audio found by date", BA.find_board(_files, date(2026, 10, 11), U.parse_date_from_filename)["name"],
      "Board 10-11-26.wav")
check("no board audio for another week", BA.find_board(_files, date(2026, 9, 27), U.parse_date_from_filename), None)
check("audio by extension", BA.is_board_audio("Sunday 10-11-26.M4A"), True)
check("video is not board audio", BA.is_board_audio("Sermon 10-11-26.mp4", "video/mp4"), False)
from datetime import timedelta as _td                            # noqa: E402
_new = {"name": "Sermon 10-18-26.mp4", "createdTime": "2026-10-18T17:00:00Z"}
_soon, _later = _dt(2026, 10, 18, 18, 0, tzinfo=_tz.utc), _dt(2026, 10, 18, 20, 0, tzinfo=_tz.utc)
check("fresh recording waits for its board audio", U.waits_for_board(_new, [_new], _soon), True)
check("waits no longer than BOARD_WAIT_HOURS", U.waits_for_board(_new, [_new], _later), False)
_future = {"id": "f18", "name": "Sermon 10-18-26.mov", "createdTime": "2034-03-26T11:21:18.600Z"}
_seen = {}
check("a wrong camera clock (created in 2034) still waits, from when it was first seen",
      U.waits_for_board(_future, [_future], _soon, _seen), True)
check("...and the first sighting is remembered", _seen, {"f18": _soon.isoformat()})
check("...so it stops waiting BOARD_WAIT_HOURS later",
      U.waits_for_board(_future, [_future], _soon + _td(hours=2, minutes=1), _seen), False)
check("a believable created time is used as it is",
      U.added_time(_new, {}, _soon).isoformat(), "2026-10-18T17:00:00+00:00")
_old = {"id": "f11", "name": "Sermon 10-11-26.mov", "createdTime": "2034-03-27T05:33:34Z"}
_reexport = {"id": "r18", "name": "Sermon 10-18-26 edit.mov", "createdTime": "2026-10-19T09:00:00Z"}
_seen = {}
_order = sorted([_future, _reexport, _old],
                key=lambda f: (U.parse_date_from_filename(f["name"]), U.added_time(f, _seen, _soon)))
check("recordings go in Sunday order whatever the camera clock says, and a re-export "
      "counts as newer than the camera file", [f["id"] for f in _order], ["f11", "f18", "r18"])
check("no wait once the board audio is there",
      U.waits_for_board(_files[0], _files, _dt(2026, 10, 11, 17, 30, tzinfo=_tz.utc)), False)

# trimming to the scripture reading -----------------------------------------
import trim_start as TS                                         # noqa: E402
_segs = [{"start": 0.0, "text": "Good morning"}, {"start": 95.4, "text": "Turn with me to Acts 3."},
         {"start": 101.0, "text": "One day Peter and John..."}]
check("segment number parsed", TS.parse_index("1", 3), 1)
check("not found", TS.parse_index("-1", 3), None)
check("out of range", TS.parse_index("7", 3), None)
check("no number", TS.parse_index("I can't tell", 3), None)
check("cut just before the lead-in", round(TS.cut_point(_segs, 1), 2), 95.0)
_amen = [{"start": 0.0, "end": 60.0, "text": "In Jesus' name. Amen."},
         {"start": 60.2, "end": 63.0, "text": "Now hear from the Gospel of Mark."}]
check("never cut back into the prayer", TS.cut_point(_amen, 1), 60.0)
_w = [{"w": w, "s": float(i), "e": i + 0.5} for i, w in
      enumerate("be to you. Amen. Now hear from the Gospel of Mark.".split())]
check("sentences split at Amen.", [x["text"] for x in TS.sentences(_w)],
      ["be to you.", "Amen.", "Now hear from the Gospel of Mark."])
_close = [{"start": 2000.0, "end": 2004.0, "text": "In Jesus' name, Amen."},
          {"start": 2004.5, "end": 2010.0, "text": "Let's stand and sing."}]
check("end just after the Amen", TS.end_point(_close, 0, 2300.0), 2004.5)
check("a few seconds after the Amen still go", TS.end_point(_close, 0, 2010.0), 2004.5)
check("Amen at the very end: no cut", TS.end_point(_close[:1], 0, 2005.5), None)
check("no Amen found: no cut", TS.end_point(_close, None, 2300.0), None)
check("snap to the keyframe nearest the cut", TS.snap_start(60.0, 59.8, 60.6, [50.0, 60.5, 70.0]), 60.5)
check("no keyframe in the gap: re-encode", TS.snap_start(60.0, 59.8, 60.6, [50.0, 70.0]), None)
check("gospel reading phrase", TS.book_phrase("Mark 1:21-28"), "the Gospel of Mark")
check("other book phrase", TS.book_phrase("Acts 3:1–10"), "the book of Acts")
check("numbered book phrase", TS.book_phrase("1 Corinthians 13"), "the book of 1 Corinthians")
check("no scripture", TS.book_phrase(""), "the [book of the Bible]")
check("sentence start time", TS.sentences(_w)[2]["start"], 4.0)
check("reading at the very start: no cut", TS.cut_point(_segs, 0), None)
check("nothing found: no cut", TS.cut_point(_segs, None), None)

# re-making a Sunday's draft ---------------------------------------------------
class _Call:
    def __init__(self, log, what): self.log, self.what = log, what
    def execute(self): self.log.append(self.what); return {}
class _YT:
    def __init__(self, log): self.log = log
    def videos(self): return self
    def delete(self, id): return _Call(self.log, ("delete", id))
class _Drive:
    def __init__(self, log): self.log = log
    def files(self): return self
    def update(self, fileId, body, supportsAllDrives): return _Call(self.log, ("trash", fileId))
_log, _orig = [], U.list_folder
U.list_folder = lambda d, f: [{"id": "old", "name": "Sermon 2026-10-11.mp3"},
                              {"id": "new", "name": "Sermon 2026-10-11.mp3"},
                              {"id": "x", "name": "Sermon 2026-10-04.mp3"}]
U.replace_old(_Drive(_log), _YT(_log), [{"video_id": "fTG0lckbwLE"}], "Sermon 2026-10-11", "new")
U.list_folder = _orig
check("replace deletes the old draft and trashes only the old MP3", _log,
      [("delete", "fTG0lckbwLE"), ("trash", "old")])

# colour and sound for YouTube ---------------------------------------------
import os as _os                                                 # noqa: E402
_os.environ["SERMON_GRADE"], _os.environ["SERMON_AUDIO"] = "off", "off"
check("finishing off: the video goes up as shot", U.finish_video("x.mov", "."), ("x.mov", [], False))
_os.environ["SERMON_GRADE"], _os.environ["SERMON_AUDIO"] = "on", "off"
_p, _n, _c = U.finish_video("/nonexistent/x.mov", ".")
check("a finishing failure never loses the sermon", (_p, _c), ("/nonexistent/x.mov", False))
check("...and says why", any("as shot" in n or "skipped" in n for n in _n), True)
del _os.environ["SERMON_GRADE"], _os.environ["SERMON_AUDIO"]

# repairing a Sunday whose run died after the YouTube upload -----------------
import sys as _sys                                              # noqa: E402
import types as _types                                          # noqa: E402
_calls = []
_podcast = []
_rec = {"drive_file_id": "vid18", "drive_file_name": "Sermon 10-18-26.mov",
        "service_date": "2026-10-18", "video_id": "R860yNxB8Q8", "title": "Jesus Goes Viral"}
_vids = [{"id": "vid18", "name": "Sermon 10-18-26.mov"}]


def _up(drive, path, name, folder, mime):
    _calls.append("upload " + name)
    return {"webViewLink": "link"}


def _prep(drive, video, entry, d, path, tmp):
    _calls.append("prepare " + video["id"])
    open(path, "w").close()
    return path


def _mp3(src, dst, clean_first=True):
    _calls.append(f"mp3 clean={clean_first}")
    open(dst, "w").write("x")


_saved = {k: getattr(U, k) for k in ("prepare_source", "extract_audio", "upload_file",
                                      "list_folder", "read_planning_doc", "docs_service",
                                      "youtube_service", "retitle", "save_state",
                                      "AUTO_THUMBNAILS", "REPAIR_DATE")}
_plan = {date(2026, 10, 18): {"title": "Jesus Goes Viral", "scripture": "Mark 1:35–45",
                              "series": "", "preacher": "Peter Frey"}}
_rec["title"] = U.build_title(_plan[date(2026, 10, 18)], date(2026, 10, 18))
_sys.modules["thumbnail"] = _types.SimpleNamespace(
    add_thumbnail=lambda drive, yt, entry, d, vid, folder: _calls.append("thumbnail " + vid))
U.prepare_source, U.extract_audio, U.upload_file = _prep, _mp3, _up
U.list_folder = lambda drive, folder: list(_podcast)
U.read_planning_doc, U.docs_service, U.youtube_service = (lambda docs: _plan), (lambda: None), (lambda: None)
U.retitle = lambda yt, vid, title, note="": _calls.append(f"retitle {vid}: {title.split(' | ')[0]}") or bool(note)
U.save_state = lambda state: None
U.AUTO_THUMBNAILS, U.REPAIR_DATE = True, "2026-10-18"

check("repair makes the missing MP3 and thumbnail, never a new draft",
      (U.repair(None, [_rec], _vids), _calls),
      (0, ["prepare vid18", "mp3 clean=True", "upload Sermon 2026-10-18.mp3",
           "thumbnail R860yNxB8Q8"]))
_calls.clear()
_podcast.append({"name": "Sermon 2026-10-18.mp3"})
check("repair keeps an MP3 already in Drive", (U.repair(None, [_rec], _vids), _calls),
      (0, ["thumbnail R860yNxB8Q8"]))
_calls.clear()
_plan[date(2026, 10, 18)]["title"] = "A Title Added Later"
check("repair retitles the draft when the planning doc's line changed",
      (U.repair(None, [_rec], _vids), _calls),
      (0, ["retitle R860yNxB8Q8: A Title Added Later", "thumbnail R860yNxB8Q8"]))
check("...and records the new title", _rec["title"].split(" | ")[0], "A Title Added Later")
_calls.clear()
U.REPAIR_DATE = "2026-10-25"
check("repair with no draft on record does nothing", (U.repair(None, [_rec], _vids), _calls), (1, []))
for _k, _v in _saved.items():
    setattr(U, _k, _v)
del _sys.modules["thumbnail"]

import thumbnail as _TH
_ph = [{"name": "Peter Frey 2026-05-24 a.jpg"}, {"name": "Peter Frey 2026-05-24 b.jpg"}, {"name": "notes.txt"}]
check("thumbnail: photo chosen by name", _TH.named_photo(_ph, "Peter Frey 2026-05-24 b")["name"], "Peter Frey 2026-05-24 b.jpg")
check("thumbnail: unknown name falls back", _TH.named_photo(_ph, "Someone Else"), None)

# series bumper over the opening of the YouTube video
_bf = [{"name": "All in Ver. 2.png", "id": "a"}, {"name": "All In bumper.mp4", "id": "b"},
       {"name": "All In bumper old.mp4", "id": "c"}, {"name": "Real Life bumper.mov", "id": "d"}]
check("bumper: the series' own", (U.pick_bumper(_bf, "ALL IN: Following Jesus in the Gospel of Mark") or {}).get("id"), "b")
check("bumper: none for another series", U.pick_bumper(_bf, "Advent Series - The God Who"), None)
check("bumper: none without a series", U.pick_bumper(_bf, ""), None)
check("bumper: no series, nothing fetched", U.series_bumper(None, {"series": ""}, "."), None)
_g = U.bumper_graph("lut3d=x.cube", 10.0, 1920, 1080, "30000/1001")
check("bumper: graded base under it", _g.startswith("[0:v]lut3d=x.cube,format=yuv420p[base]"), True)
check("bumper: holds then dissolves", "stop_duration=2.0" in _g and "fade=t=out:st=11.00:d=1.0:alpha=1" in _g, True)
check("bumper: ungraded base", U.bumper_graph("", 10.0, 1280, 720, "30/1").startswith("[0:v]format=yuv420p"), True)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
