#!/usr/bin/env python3
"""
Upload a chosen reel to YouTube as a private Short.

The reels workflow leaves 2-3 draft reels a week in Drive "Social Drafts/<date>
<title>", with a Shorts title and description for each in plan.json. Once a
person has picked one, this uploads that reel, as is, to YouTube as a PRIVATE
video (a vertical video under 3 minutes is a Short), for a human to review and
publish in YouTube Studio. Nothing is ever made public here.

    python3 upload_short.py 2026-12-13 1        # reel 1 of that Sunday
    python3 upload_short.py 2026-12-13 1,2      # two of them
    python3 upload_short.py latest 2            # the newest drafts folder

"Full message: link in bio" in the description becomes the full sermon's link
when its draft is on record (uploaded_sermons.json). The Short's id goes back
into plan.json, so the same reel is not uploaded twice (SHORT_FORCE=1 to do it
anyway).

Required: GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET, GOOGLE_DRIVE_REFRESH_TOKEN,
GOOGLE_YOUTUBE_REFRESH_TOKEN.
"""

import json
import os
import re
import sys
import tempfile
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_TITLE = 100                                  # YouTube's limit
MAX_SHORT_SECONDS = 180                          # longer than this is not a Short


def pick_folder(folders, when):
    """The drafts folder for a Sunday ("2026-12-13 The God Who Provides"), or the
    newest one for "latest". None if there is none."""
    dated = sorted((f for f in folders if re.match(r"\d{4}-\d{2}-\d{2}\b", f["name"])),
                   key=lambda f: f["name"])
    if when == "latest":
        return dated[-1] if dated else None
    return next((f for f in reversed(dated) if f["name"].startswith(when)), None)


def parse_reels(text):
    """"1", "1,3", "1 3" -> [1, 3]."""
    nums = [int(n) for n in re.findall(r"\d+", text or "")]
    if not nums:
        raise SystemExit("Name the reel number(s) to upload, e.g. 1 or 1,2")
    return sorted(set(nums))


def sermon_link(service_date, state=None):
    """https://youtu.be/<id> for that Sunday's full sermon, or ""."""
    if state is None:
        try:
            with open(os.path.join(HERE, "uploaded_sermons.json"), encoding="utf-8") as f:
                state = json.load(f)
        except (OSError, ValueError):
            state = []
    rec = next((r for r in reversed(state) if r.get("service_date") == service_date), None)
    return f"https://youtu.be/{rec['video_id']}" if rec and rec.get("video_id") else ""


def short_metadata(clip, link):
    """(title, description, tags) for one reel's Short, from its plan entry."""
    title = (clip.get("youtube_title") or clip.get("hook") or "Eastpoint Church").strip()
    if "#shorts" not in title.lower():
        title = f"{title} #shorts"
    if len(title) > MAX_TITLE:                   # keep #shorts, shorten the words
        title = title[:MAX_TITLE - len(" #shorts")].rsplit(" ", 1)[0].rstrip(" ,.:;-") + " #shorts"
    desc = (clip.get("youtube_description") or "").strip()
    if link:
        desc = re.sub(r"(?i)link in bio", link, desc)
        if link not in desc:
            desc = (desc + f"\n\nFull message: {link}").strip()
    from upload_sermon import description_footer
    desc = f"{desc}\n\n{description_footer(clip.get('scripture', ''))}".strip()
    tags = ["shorts", "Eastpoint Church", "Durham NC", "sermon", "Jesus"]
    if clip.get("scripture"):
        tags.append(clip["scripture"])
    return title, desc[:4900], tags


def reel_file(clip, files):
    """The reel's video in the drafts folder (the bold version), or None."""
    names = list((clip.get("files") or {}).values()) + [clip.get("file")]
    by_name = {f["name"]: f for f in files}
    return next((by_name[n] for n in names if n and n in by_name), None)


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    when, reels = argv[1].strip(), parse_reels(argv[2])
    if when != "latest":
        date.fromisoformat(when)                 # a clear error for a mistyped date
    force = os.environ.get("SHORT_FORCE", "").lower() in ("1", "true", "yes")

    import social_clips as sc
    import upload_sermon as U
    drive = sc.drive_service()
    parent = os.environ.get("SOCIAL_DRAFTS_FOLDER_ID")
    if not parent:
        sermons_parent = drive.files().get(
            fileId=os.environ.get("SERMON_FOLDER_ID", "1SCMlaqWua24gPPU-Z7yF19pisehp3xu_"),
            fields="parents", supportsAllDrives=True).execute()["parents"][0]
        parent = sc.ensure_folder(drive, "Social Drafts", sermons_parent)
    folders = [f for f in sc.list_folder(drive, parent)
               if f["mimeType"] == "application/vnd.google-apps.folder"]
    folder = pick_folder(folders, when)
    if not folder:
        raise SystemExit(f"No Social Drafts folder for {when}.")
    files = sc.list_folder(drive, folder["id"])
    plan_file = next((f for f in files if f["name"] == "plan.json"), None)
    if not plan_file:
        raise SystemExit(f"{folder['name']} has no plan.json.")

    with tempfile.TemporaryDirectory() as tmp:
        plan_path = os.path.join(tmp, "plan.json")
        sc.download(drive, plan_file["id"], plan_path)
        plan = json.load(open(plan_path, encoding="utf-8"))
        service_date = plan.get("service_date") or folder["name"][:10]
        link = sermon_link(service_date)
        print(f"{folder['name']}: reel(s) {', '.join(map(str, reels))}"
              f"{'' if link else ' (full sermon not on record yet: description keeps link in bio)'}")

        youtube, uploaded = U.youtube_service(), 0
        for n in reels:
            clip = next((c for c in plan.get("clips", []) if c.get("n") == n), None)
            if not clip:
                print(f"  ! there is no reel {n} in {folder['name']}")
                continue
            if clip.get("youtube_short_id") and not force:
                print(f"  reel {n} is already a Short: https://studio.youtube.com/video/"
                      f"{clip['youtube_short_id']}/edit (SHORT_FORCE=1 to upload again)")
                continue
            f = reel_file(clip, files)
            if not f:
                print(f"  ! reel {n}'s video is not in {folder['name']}")
                continue
            secs = (clip.get("tight") or {}).get("seconds") or 0
            if secs > MAX_SHORT_SECONDS:
                print(f"  ! reel {n} is {secs:.0f} s; a Short is at most {MAX_SHORT_SECONDS} s")
                continue
            title, desc, tags = short_metadata(clip, link)
            path = os.path.join(tmp, f"reel{n}.mp4")
            print(f"  reel {n}: {f['name']}")
            sc.download(drive, f["id"], path)
            vid = U.upload_to_youtube(youtube, path, title, desc, tags)
            clip["youtube_short_id"] = vid
            uploaded += 1
            print(f"  Short (private): https://studio.youtube.com/video/{vid}/edit")
            print(f"    title: {title}")
            os.remove(path)

        if uploaded:
            json.dump(plan, open(plan_path, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
            sc.upload(drive, plan_path, "plan.json", folder["id"], "application/json")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
