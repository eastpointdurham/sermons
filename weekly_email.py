#!/usr/bin/env python3
"""
The weekly email, rebuilt every Friday by weekly_email.yml.

What fills itself in
  - This Sunday: the date, plus the special name if that Sunday has one in
    Planning Center Calendar ("Advent Begins - Sunday Celebration").
  - The staff message: whatever is under the dashed line in the Google Doc
    "Weekly Email Message" (Drive folder "Weekly Emails", next to "Sermons").
    Staff rewrite it each week. The script creates the doc the first time.
  - Last week's message: the newest public sermon in sermons.json, with its
    YouTube link and thumbnail.
  - Sunday's setlist: the songs in the next Sunday Service plan in Planning
    Center Services. Each song links to YouTube: song_links.json remembers
    the video for each song (edit a "url" there to pick a different one), and
    a song seen for the first time is looked up with the YouTube Data API.
  - Upcoming events: published Church Center events for the next six weeks,
    the same ones the links page shows (links_page.pick_events).
  - Prayer, plan your visit and giving: the buttons in links.json.

What it makes, in Drive "Weekly Emails"
  - "<date> Weekly Email": a Google Doc of the plain version. Open it, copy
    everything, and paste it into a Planning Center email: the bold text and
    links carry over.
  - "<date> Weekly Email.html": the designed version, for Mailchimp or any
    tool that takes HTML.
  - "<date> Weekly Email.txt": a plain-text version with no HTML at all (links
    spelled out), for a text-only send or the plain-text part of an email.
  Nothing is ever sent. The staff message and event details stay in Drive,
  never in this public repo.

Local preview (no Drive, no Planning Center):
  WEEKLY_EMAIL_OUT=out python3 weekly_email.py
  writes both versions to out/, with the saved events.json and placeholders.
"""
import base64
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from html import escape

import links_page
from links_page import LOCAL_TZ, _ts, when

SERVICE_TYPE_ID = os.environ.get("PCO_SERVICE_TYPE_ID", "1670376")   # "Sunday Service"
SERMON_FOLDER_ID = os.environ.get("SERMON_FOLDER_ID", "1SCMlaqWua24gPPU-Z7yF19pisehp3xu_")
FOLDER_NAME = "Weekly Emails"
MESSAGE_DOC = "Weekly Email Message"
SONG_LINKS_FILE = "song_links.json"
SERMONS_FILE = "sermons.json"
EVENT_DAYS = 42
MAX_EVENTS = 5          # church email guides: keep announcements to a scannable handful
SUBJECT_MAX = 50       # longer subjects get cut off on phones

SUNDAY_TIME = "10am"
SUNDAY_PLACE = "Oak Grove Elementary"
SUNDAY_ADDRESS = "3810 Wake Forest Hwy, Durham"
SITE = "https://eastpointdurham.com"
# Official horizontal lockup (off-white), served by GitHub Pages from email/ in this repo.
LOGO_URL = "https://eastpointdurham.github.io/sermons/email/logo-horizontal-offwhite.png"
# Brand guide: Oakes Grotesk (licensed, never hosted here) for anyone who has it installed,
# then Archivo (the web fallback in brand.json), then system sans.
FONT = "'Oakes Grotesk', Archivo, Helvetica, Arial, sans-serif"
GIVE_LINE = ("Eastpoint runs on the generosity of people who believe a hurting world "
             "needs real hope. Join the mission with us.")

MESSAGE_TEMPLATE = """\
Write this week's message below the dashed line. It goes at the top of the weekly email,
which is rebuilt every Friday morning (Drive folder "Weekly Emails").
Leave a blank line between paragraphs. Links you type out (https://...) become links.
Bold and other formatting aren't kept. Sign it however you like.
------------------------------------------------------------
"""

PCO = "https://api.planningcenteronline.com"


# --- dates ------------------------------------------------------------------

def next_sunday(today):
    """Today if it is Sunday, otherwise the coming Sunday."""
    return today + timedelta(days=(6 - today.weekday()) % 7)


def long_day(d):
    return f"{d:%A}, {d:%B} {d.day}"


def short_day(d):
    return f"{d:%b} {d.day}"


# --- staff message ----------------------------------------------------------

def parse_message(text):
    """Paragraphs under the dashed line; [] when nothing has been written yet."""
    text = (text or "").replace("\r\n", "\n").replace("﻿", "")
    parts = re.split(r"^\s*-{3,}\s*$", text, maxsplit=1, flags=re.M)
    body = parts[1] if len(parts) == 2 else text
    paras = [re.sub(r"\s*\n\s*", "\n", p).strip() for p in re.split(r"\n\s*\n", body)]
    return [p for p in paras if p]


_URL = re.compile(r"https?://[^\s<>\"]+[^\s<>\".,;:!?)]")


def message_html(para):
    """One paragraph: escaped, bare links made clickable, line breaks kept."""
    out, last = [], 0
    for m in _URL.finditer(para):
        out.append(escape(para[last:m.start()]))
        url = m.group(0)
        out.append(f'<a href="{escape(url, quote=True)}" style="color:#1a1a1a;">{escape(url)}</a>')
        last = m.end()
    out.append(escape(para[last:]))
    return "".join(out).replace("\n", "<br>")


# --- Planning Center --------------------------------------------------------

def pco_get(path):
    app_id, secret = os.environ.get("PCO_APP_ID"), os.environ.get("PCO_SECRET")
    if not app_id or not secret:
        return None
    auth = base64.b64encode(f"{app_id}:{secret}".encode()).decode()
    req = urllib.request.Request(PCO + path, headers={"Authorization": f"Basic {auth}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def pick_plan(plans_json, sunday):
    """The plan for this Sunday, else the next plan on a Sunday."""
    plans = []
    for p in plans_json.get("data", []):
        sd = (p.get("attributes") or {}).get("sort_date")
        if sd:
            d = _ts(sd).astimezone(LOCAL_TZ).date()
            plans.append((d, p["id"]))
    plans.sort()
    for d, pid in plans:
        if d == sunday:
            return pid
    for d, pid in plans:
        if d >= sunday and d.weekday() == 6:
            return pid
    return None


def songs_from_items(items_json):
    """[{id, title, author}] for the song items, in plan order."""
    songs_by_id = {s["id"]: s.get("attributes") or {}
                   for s in items_json.get("included", []) if s.get("type") == "Song"}
    items = sorted(items_json.get("data", []),
                   key=lambda i: (i.get("attributes") or {}).get("sequence") or 0)
    out = []
    for it in items:
        a = it.get("attributes") or {}
        if a.get("item_type") != "song":
            continue
        sid = ((((it.get("relationships") or {}).get("song") or {}).get("data")) or {}).get("id")
        song = songs_by_id.get(sid, {})
        title = (song.get("title") or a.get("title") or "").strip()
        if title:
            out.append({"id": sid or title, "title": title, "author": (song.get("author") or "").strip()})
    return out


def fetch_setlist(sunday):
    try:
        plans = pco_get(f"/services/v2/service_types/{SERVICE_TYPE_ID}/plans"
                        "?filter=future&order=sort_date&per_page=5")
        if plans is None:
            print("Setlist: no PCO_APP_ID/PCO_SECRET")
            return None
        pid = pick_plan(plans, sunday)
        if not pid:
            print("Setlist: no plan for this Sunday yet")
            return []
        items = pco_get(f"/services/v2/service_types/{SERVICE_TYPE_ID}/plans/{pid}"
                        "/items?include=song&per_page=100")
        return songs_from_items(items)
    except Exception as e:
        print(f"Setlist: Planning Center not reachable ({type(e).__name__})")
        return None


def fetch_events(now):
    try:
        data = pco_get(links_page.PCO_URL.replace(PCO, ""))
        if data is None:
            return None
        return links_page.pick_events(data, now=now, limit=MAX_EVENTS, horizon_days=EVENT_DAYS)
    except Exception as e:
        print(f"Events: Planning Center not reachable ({type(e).__name__})")
        return None


def split_sunday(events, sunday):
    """(special name for this Sunday or None, the other events)."""
    special, rest = None, []
    for e in events:
        s = _ts(e["starts_at"]).astimezone(LOCAL_TZ)
        if s.date() == sunday and "sunday" in e["name"].lower() and 9 <= s.hour <= 11:
            special = re.sub(r"\s*[-–—|]\s*Sunday Celebration\s*$", "", e["name"], flags=re.I).strip()
            continue
        rest.append(e)
    return special, rest


# --- YouTube links for songs ------------------------------------------------

def youtube_search_url(song):
    q = " ".join(x for x in (song["title"], song.get("author", "")) if x)
    return "https://www.youtube.com/results?" + urllib.parse.urlencode({"search_query": q})


def lookup_video(song, api_key):
    """Top YouTube music video for the song, or None."""
    q = " ".join(x for x in (song["title"], song.get("author", "")) if x)
    url = "https://www.googleapis.com/youtube/v3/search?" + urllib.parse.urlencode({
        "part": "snippet", "type": "video", "videoCategoryId": "10", "maxResults": 1,
        "q": q, "key": api_key})
    with urllib.request.urlopen(url, timeout=20) as r:
        items = json.load(r).get("items") or []
    if not items:
        return None
    vid = items[0]["id"]["videoId"]
    return {"url": f"https://www.youtube.com/watch?v={vid}",
            "video_title": items[0]["snippet"].get("title", "")}


def link_songs(songs, cache, api_key=None):
    """Add a 'url' to each song from the cache, looking up new ones. Returns
    True when the cache gained entries."""
    changed = False
    for s in songs:
        key = str(s["id"])
        hit = cache.get(key)
        if not hit and api_key:
            try:
                found = lookup_video(s, api_key)
            except Exception as e:
                print(f"Setlist: YouTube lookup failed ({type(e).__name__})")
                found = None
            if found:
                cache[key] = hit = {"title": s["title"], **found}
                changed = True
        s["url"] = (hit or {}).get("url") or youtube_search_url(s)
    return changed


# --- rendering --------------------------------------------------------------

def _a(url, text, style="color:#1a1a1a; font-weight:bold;"):
    return f'<a href="{escape(url, quote=True)}" style="{style}">{escape(text)}</a>'


def _event_line(e):
    return escape(when(e))


def subject_line(sunday, special, events=()):
    """Specific beats generic, and it must fit on a phone (under SUBJECT_MAX)."""
    options = []
    if special:
        options += [f"{special} This Sunday at Eastpoint", f"{special} This Sunday"]
    for e in list(events)[:1]:
        options += [f"This Sunday + {e['name']}"]
    options += [f"This Week at Eastpoint · {short_day(sunday)}"]
    return next(o for o in options if len(o) <= SUBJECT_MAX)


def preheader_line(sermon, songs, events):
    """The inbox preview: adds to the subject instead of repeating it."""
    bits = []
    if sermon:
        bits.append(f"Catch up on \u201c{sermon['title']}\u201d")
    if songs:
        bits.append("hear Sunday's songs")
    if events:
        bits.append(f"see {len(events)} thing{'s' if len(events) != 1 else ''} coming up")
    if not bits:
        return f"Sundays at {SUNDAY_TIME}, {SUNDAY_PLACE}."
    text = ", ".join(bits[:-1]) + (" and " if len(bits) > 1 else "") + bits[-1]
    return text[0].upper() + text[1:] + "."


PLACEHOLDER = ("[Staff message: write this week's message in the \"Weekly Email Message\" "
               "doc in Drive, folder \"Weekly Emails\". This email rebuilds itself every Friday morning.]")


def render_designed(d):
    """Table-based HTML with inline styles: works in Gmail, Outlook and Apple Mail."""
    sunday, special = d["sunday"], d.get("special")
    msg = d.get("message") or []
    p = 'style="margin:0 0 16px;"'
    msg_html = ("".join(f"<p {p}>{message_html(x)}</p>" for x in msg) if msg else
                f'<p {p}><span style="background:#fff3b0;">{escape(PLACEHOLDER)}</span></p>')

    sermon_html = ""
    s = d.get("sermon")
    if s:
        # maxresdefault is true 16:9 (hqdefault has black bars). Sermons go up in HD and
        # are a week old by now, so it exists. The thumbnail carries the title and
        # scripture, so only the link goes underneath; the alt text names it for
        # anyone whose images are off.
        thumb = f"https://i.ytimg.com/vi/{escape(s['id'], quote=True)}/maxresdefault.jpg"
        meta = " · ".join(x for x in (s.get("scripture"), s.get("preacher")) if x)
        alt = f"{s['title']}" + (f" ({meta})" if meta else "")
        sermon_html = f"""
  <tr><td class="pad" style="padding:8px 40px 28px;">
    <p style="margin:0 0 10px; color:#778472; font-size:12px; letter-spacing:2px;">LAST WEEK'S MESSAGE</p>
    <a href="{escape(s['url'], quote=True)}" style="text-decoration:none; color:#1a1a1a;">
      <img src="{thumb}" width="520" alt="{escape(alt, quote=True)}" style="display:block; width:100%; max-width:520px; height:auto; border:0; font-size:18px; font-weight:bold;">
    </a>
    <p style="margin:14px 0 0;">{_a(s['url'], 'Watch on YouTube →', 'color:#1a1a1a; font-size:16px; font-weight:bold;')}</p>
  </td></tr>"""

    songs = d.get("songs") or []
    songs_html = ""
    if songs:
        rows = "".join(
            f'<tr><td style="padding:10px 0; border-top:1px solid #e6e6e6; font-size:16px;">'
            f'<span style="color:#8e4a49; font-weight:bold; display:inline-block; width:26px;">{i}</span>'
            f'{_a(x["url"], x["title"], "color:#1a1a1a; text-decoration:none; font-weight:bold;")}'
            f'</td></tr>'
            for i, x in enumerate(songs, 1))
        songs_html = f"""
  <tr><td class="pad" style="padding:0 40px 28px;">
    <p style="margin:0 0 6px; color:#778472; font-size:12px; letter-spacing:2px; border-top:1px solid #d9d9d9; padding-top:28px;">SUNDAY'S SETLIST</p>
    <p style="margin:0 0 8px; color:#43433f; font-size:14px;">Listen ahead and come ready to sing. Tap a song to hear it.</p>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0">{rows}</table>
  </td></tr>"""

    events = d.get("events") or []
    events_html = ""
    if events:
        rows = "".join(
            f'<tr><td valign="top" width="128" style="padding:12px 0; border-top:1px solid #e6e6e6; '
            f'color:#8e4a49; font-size:13px; font-weight:bold;">{_event_line(e)}</td>'
            f'<td valign="top" style="padding:12px 0 12px 8px; border-top:1px solid #e6e6e6; font-size:16px;">'
            f'{_a(e["url"], e["name"], "color:#1a1a1a; font-weight:bold;")}</td></tr>'
            for e in events)
        events_html = f"""
  <tr><td class="pad" style="padding:0 40px 28px;">
    <p style="margin:0 0 6px; color:#778472; font-size:12px; letter-spacing:2px; border-top:1px solid #d9d9d9; padding-top:28px;">COMING UP</p>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0">{rows}</table>
  </td></tr>"""

    links = d["links"]
    hero_title = special or "Join us this Sunday"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light only">
<meta name="supported-color-schemes" content="light">
<link href="https://fonts.googleapis.com/css2?family=Archivo:wght@400;600;700&display=swap" rel="stylesheet">
<title>{escape(d['subject'])}</title>
<style>
  @media only screen and (max-width: 620px) {{
    .wrap {{ width: 100% !important; }}
    .pad {{ padding-left: 20px !important; padding-right: 20px !important; }}
    .hero h1 {{ font-size: 30px !important; }}
  }}
</style>
</head>
<body style="margin:0; padding:0; background:#f2e8da;">
<div style="display:none; max-height:0; overflow:hidden;">{escape(d['preheader'])}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f2e8da;">
<tr><td align="center" style="padding:24px 12px;">
<table role="presentation" class="wrap" width="600" cellpadding="0" cellspacing="0" style="width:600px; background:#f5f5f5; font-family:{FONT}; color:#1a1a1a;">

  <tr><td class="pad" style="background:#1a1a1a; padding:22px 40px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
      <td><a href="{SITE}"><img src="{LOGO_URL}" width="240" height="32" alt="Eastpoint Church" style="display:block; width:240px; max-width:100%; height:auto; border:0; color:#f5f5f5; font-size:18px; font-weight:600;"></a></td>
      <td align="right" style="color:#d3b27e; font-size:12px; letter-spacing:2px; white-space:nowrap;">THIS WEEK · {escape(short_day(sunday).upper())}</td>
    </tr></table>
  </td></tr>

  <tr><td class="pad hero" style="background:#778472; padding:40px 40px 36px;">
    <p style="margin:0 0 10px; color:#f2e8da; font-size:12px; letter-spacing:2px;">THIS SUNDAY · {escape(long_day(sunday).split(', ')[1].upper())}</p>
    <h1 style="margin:0 0 12px; color:#f5f5f5; font-size:34px; line-height:1.1; font-weight:700; text-transform:uppercase; letter-spacing:.5px;">{escape(hero_title)}</h1>
    <p style="margin:0 0 24px; color:#f5f5f5; font-size:16px; line-height:1.5;">{SUNDAY_TIME} · {escape(SUNDAY_PLACE)}<br>{escape(SUNDAY_ADDRESS)}</p>
    {_a(links['visit'], 'Plan your visit', 'display:inline-block; background:#1a1a1a; color:#f5f5f5; text-decoration:none; font-size:14px; font-weight:bold; padding:12px 22px;')}
  </td></tr>

  <tr><td class="pad" style="padding:36px 40px 12px; font-size:16px; line-height:1.6;">
    {msg_html}
  </td></tr>
{sermon_html}{songs_html}{events_html}
  <tr><td class="pad" style="padding:0 40px 32px; font-size:15px; line-height:1.6;">
    <p style="margin:0; border-top:1px solid #d9d9d9; padding-top:28px;"><strong>How can we pray for you?</strong> Our prayer team and staff would love to pray for you. Requests stay private.
    {_a(links['prayer'], 'Share a prayer request →')}</p>
    <p style="margin:16px 0 0;">Have a question, or something to share? Just reply to this email.</p>
  </td></tr>

  <tr><td class="pad" style="background:#1a1a1a; padding:32px 40px;">
    <p style="margin:0 0 6px; color:#d3b27e; font-size:12px; letter-spacing:2px;">GIVE</p>
    <p style="margin:0 0 18px; color:#f5f5f5; font-size:16px; line-height:1.6;">{escape(GIVE_LINE)}</p>
    {_a(links['give'], 'Give online', 'display:inline-block; background:#d3b27e; color:#1a1a1a; text-decoration:none; font-size:14px; font-weight:bold; padding:12px 22px;')}
  </td></tr>

  <tr><td class="pad" align="center" style="background:#f2e8da; padding:24px 40px; color:#43433f; font-size:12px; line-height:1.7;">
    Eastpoint Church · Sundays at {SUNDAY_TIME} · {escape(SUNDAY_PLACE)}<br>{escape(SUNDAY_ADDRESS)}, NC 27703<br>
    {_a(SITE, 'eastpointdurham.com', 'color:#1a1a1a;')}
  </td></tr>

</table>
</td></tr>
</table>
</body>
</html>
"""


def render_simple(d):
    """Plain version for pasting into a Planning Center email (and the Google Doc)."""
    sunday, special = d["sunday"], d.get("special")
    out = [f'<p><strong>{escape("Subject: " + d["subject"])}</strong></p><hr>']
    msg = d.get("message") or []
    out += [f"<p>{message_html(x)}</p>" for x in msg] or [
        f'<p><span style="background-color:#fff3b0;">{escape(PLACEHOLDER)}</span></p>']
    title = f"{special} · " if special else ""
    out.append(f"<p><strong>THIS SUNDAY · {escape(title)}{escape(long_day(sunday))} · {SUNDAY_TIME}<br>"
               f"{escape(SUNDAY_PLACE)} · {escape(SUNDAY_ADDRESS)}</strong></p>")
    s = d.get("sermon")
    if s:
        meta = " · ".join(x for x in (s.get("scripture"), s.get("preacher")) if x)
        out.append(f"<p><strong>LAST WEEK'S MESSAGE</strong><br>"
                   f'<a href="{escape(s["url"], quote=True)}"><strong>{escape(s["title"])}</strong></a> · {escape(meta)}</p>')
    if d.get("songs"):
        out.append("<p><strong>SUNDAY'S SETLIST</strong><br>Listen ahead and come ready to sing.<br>"
                   + "<br>".join(f'{i}. <a href="{escape(x["url"], quote=True)}">{escape(x["title"])}</a>'
                                 for i, x in enumerate(d["songs"], 1)) + "</p>")
    if d.get("events"):
        out.append("<p><strong>COMING UP</strong><br>"
                   + "<br>".join(f'<a href="{escape(e["url"], quote=True)}"><strong>{escape(e["name"])}</strong></a>'
                                 f" · {_event_line(e)}" for e in d["events"]) + "</p>")
    L = d["links"]
    out.append(f'<p><strong>How can we pray for you?</strong> Our prayer team and staff would love to pray '
               f'for you. Requests stay private. <a href="{escape(L["prayer"], quote=True)}"><strong>'
               f'Share a prayer request</strong></a></p>')
    out.append("<p>Have a question, or something to share? Just reply to this email.</p>")
    out.append(f'<p><strong>New to Eastpoint, or been meaning to come back?</strong> '
               f'<a href="{escape(L["visit"], quote=True)}"><strong>Plan your visit</strong></a></p>')
    out.append(f'<p><em>{escape(GIVE_LINE)} -&gt;</em> <a href="{escape(L["give"], quote=True)}">'
               f'<strong>Give online</strong></a></p>')
    body = "\n".join(out)
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>{escape(d["subject"])}</title>'
            '<style>body{font-family:Helvetica,Arial,sans-serif;font-size:16px;line-height:1.55;'
            'color:#1a1a1a;max-width:600px;margin:32px auto;padding:0 16px}a{color:#1a1a1a}</style>'
            f"</head><body>\n{body}\n</body></html>\n")


TEXT_PLACEHOLDER = ("[Staff message: write this week's message in the \"Weekly Email Message\" "
                    "doc in Drive, folder \"Weekly Emails\".]")


def render_text(d):
    """No HTML at all: plain paragraphs, links spelled out on their own lines."""
    sunday, special = d["sunday"], d.get("special")
    L = d["links"]
    out = [f"Subject: {d['subject']}", ""]
    out += [p + "\n" for p in (d.get("message") or [TEXT_PLACEHOLDER])]

    title = f"{special} · " if special else ""
    out += ["THIS SUNDAY",
            f"{title}{long_day(sunday)} · {SUNDAY_TIME}",
            f"{SUNDAY_PLACE} · {SUNDAY_ADDRESS}",
            f"Plan your visit: {L['visit']}", ""]

    s = d.get("sermon")
    if s:
        meta = " · ".join(x for x in (s.get("scripture"), s.get("preacher")) if x)
        out += ["LAST WEEK'S MESSAGE", s["title"] + (f" · {meta}" if meta else ""),
                f"Watch: {s['url']}", ""]

    if d.get("songs"):
        out += ["SUNDAY'S SETLIST", "Listen ahead and come ready to sing."]
        for i, x in enumerate(d["songs"], 1):
            out += [f"{i}. {x['title']}", f"   {x['url']}"]
        out.append("")

    if d.get("events"):
        out.append("COMING UP")
        for e in d["events"]:
            out += [f"{e['name']} · {when(e)}", f"   {e['url']}"]
        out.append("")

    out += ["HOW CAN WE PRAY FOR YOU?",
            "Our prayer team and staff would love to pray for you. Requests stay private.",
            L["prayer"], "",
            "Have a question, or something to share? Just reply to this email.", "",
            "GIVE", GIVE_LINE, L["give"], "",
            f"Eastpoint Church · Sundays at {SUNDAY_TIME} · {SUNDAY_PLACE}",
            f"{SUNDAY_ADDRESS}, NC 27703 · eastpointdurham.com", ""]
    return "\n".join(out)


# --- assembling -------------------------------------------------------------

def site_links(config):
    """Prayer, give and visit URLs from links.json, by button label."""
    by_label = {l.get("label", "").lower(): l.get("url") for l in config.get("links") or []}

    def find(*words, default):
        for label, url in by_label.items():
            if url and any(w in label for w in words):
                return url
        return default
    return {
        "visit": (config.get("featured") or {}).get("url") or f"{SITE}/visit",
        "give": find("give", default=f"{SITE}/give"),
        "prayer": find("prayer", default=SITE),
    }


def latest_sermon(sermons):
    public = [s for s in sermons if s.get("privacy", "public") == "public" and s.get("url")]
    return max(public, key=lambda s: s.get("date", "")) if public else None


def build_email(sunday, message, sermon, songs, events, config):
    special, events = split_sunday(events or [], sunday)
    d = {"sunday": sunday, "special": special, "message": message, "sermon": sermon,
         "songs": songs or [], "events": events, "links": site_links(config)}
    # Name an event still ahead when people read it (the email goes out Friday or Saturday).
    later = [e for e in events if _ts(e["starts_at"]).astimezone(LOCAL_TZ).date() >= sunday - timedelta(days=1)]
    d["subject"] = subject_line(sunday, special, later)
    d["preheader"] = preheader_line(sermon, d["songs"], events)
    return d


# --- Drive ------------------------------------------------------------------

def drive_service():
    cid, secret = os.environ.get("GOOGLE_CLIENT_ID"), os.environ.get("GOOGLE_CLIENT_SECRET")
    token = os.environ.get("GOOGLE_DRIVE_REFRESH_TOKEN") or os.environ.get("GOOGLE_REFRESH_TOKEN")
    if not all([cid, secret, token]):
        return None
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    creds = Credentials(token=None, refresh_token=token, client_id=cid, client_secret=secret,
                        token_uri="https://oauth2.googleapis.com/token",
                        scopes=["https://www.googleapis.com/auth/drive"])
    creds.refresh(Request())
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def _q(s):
    return s.replace("\\", "\\\\").replace("'", "\\'")


def _find(drive, name, parent, mime=None):
    q = f"name = '{_q(name)}' and '{parent}' in parents and trashed = false"
    if mime:
        q += f" and mimeType = '{mime}'"
    files = drive.files().list(q=q, fields="files(id, webViewLink)", supportsAllDrives=True,
                               includeItemsFromAllDrives=True).execute(num_retries=3).get("files", [])
    return files[0] if files else None


DOC = "application/vnd.google-apps.document"
FOLDER = "application/vnd.google-apps.folder"


def ensure_folder(drive):
    if os.environ.get("WEEKLY_EMAIL_FOLDER_ID"):
        return os.environ["WEEKLY_EMAIL_FOLDER_ID"]
    parent = drive.files().get(fileId=SERMON_FOLDER_ID, fields="parents",
                               supportsAllDrives=True).execute(num_retries=3)["parents"][0]
    found = _find(drive, FOLDER_NAME, parent, FOLDER)
    if found:
        return found["id"]
    return drive.files().create(body={"name": FOLDER_NAME, "mimeType": FOLDER, "parents": [parent]},
                                fields="id", supportsAllDrives=True).execute(num_retries=3)["id"]


def read_message(drive, folder):
    """The staff message doc's text; creates the doc (with instructions) if missing."""
    from googleapiclient.http import MediaInMemoryUpload
    doc = _find(drive, MESSAGE_DOC, folder, DOC)
    if not doc:
        drive.files().create(
            body={"name": MESSAGE_DOC, "mimeType": DOC, "parents": [folder]},
            media_body=MediaInMemoryUpload(MESSAGE_TEMPLATE.encode(), mimetype="text/plain"),
            fields="id", supportsAllDrives=True).execute(num_retries=3)
        print(f"Created the '{MESSAGE_DOC}' doc in '{FOLDER_NAME}'")
        return ""
    data = drive.files().export(fileId=doc["id"], mimeType="text/plain").execute(num_retries=3)
    return data.decode("utf-8") if isinstance(data, bytes) else data


def save(drive, folder, name, content, mime, as_doc=False):
    """Create or replace (new version, same link) a file in the folder."""
    from googleapiclient.http import MediaInMemoryUpload
    media = MediaInMemoryUpload(content.encode("utf-8"), mimetype=mime, resumable=False)
    existing = _find(drive, name, folder, DOC if as_doc else None)
    if existing:
        f = drive.files().update(fileId=existing["id"], media_body=media, fields="id, webViewLink",
                                 supportsAllDrives=True).execute(num_retries=3)
    else:
        body = {"name": name, "parents": [folder]}
        if as_doc:
            body["mimeType"] = DOC
        f = drive.files().create(body=body, media_body=media, fields="id, webViewLink",
                                 supportsAllDrives=True).execute(num_retries=3)
    return f.get("webViewLink")


# --- main -------------------------------------------------------------------

def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def main():
    now = datetime.now(timezone.utc)
    sunday = next_sunday(now.astimezone(LOCAL_TZ).date())
    config = _load(links_page.LINKS_CONFIG, {})
    sermon = latest_sermon(_load(SERMONS_FILE, []))

    songs = fetch_setlist(sunday) or []
    cache = _load(SONG_LINKS_FILE, {})
    if link_songs(songs, cache, os.environ.get("YOUTUBE_API_KEY")):
        with open(SONG_LINKS_FILE, "w", encoding="utf-8") as f:
            json.dump(cache, f, indent=2, ensure_ascii=False)
            f.write("\n")

    events = fetch_events(now)
    if events is None:
        events = [e for e in _load(links_page.EVENTS_FILE, []) if _ts(e["ends_at"]) >= now]

    out_dir = os.environ.get("WEEKLY_EMAIL_OUT")
    drive = None if out_dir else drive_service()
    folder = message = None
    if drive:
        folder = ensure_folder(drive)
        message = parse_message(read_message(drive, folder))

    d = build_email(sunday, message or [], sermon, songs, events, config)
    designed, simple, text = render_designed(d), render_simple(d), render_text(d)
    name = f"{sunday:%Y-%m-%d} Weekly Email"
    print(f"Weekly email for {sunday}: message {'yes' if message else 'placeholder'}, "
          f"{len(d['songs'])} song(s), {len(d['events'])} event(s)")

    if drive:
        doc = save(drive, folder, name, simple, "text/html", as_doc=True)
        save(drive, folder, f"{name}.html", designed, "text/html")
        save(drive, folder, f"{name}.txt", text, "text/plain")
        print(f"Saved to Drive '{FOLDER_NAME}': {doc}")
    else:
        out_dir = out_dir or "weekly_email_out"
        os.makedirs(out_dir, exist_ok=True)
        for suffix, content in ((".html", designed), (" (paste).html", simple), (".txt", text)):
            with open(os.path.join(out_dir, name + suffix), "w", encoding="utf-8") as f:
                f.write(content)
        print(f"Wrote {out_dir}/{name}.html, (paste).html and .txt")


if __name__ == "__main__":
    main()
