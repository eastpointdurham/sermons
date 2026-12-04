"""
Tests for weekly_email.py: the Sunday date, the staff message doc, the setlist from a
Planning Center plan, song links, the special Sunday name, and both renderings.
No network.

Run: python test_weekly_email.py
"""
import sys
from datetime import date

import weekly_email as we

PASS = FAIL = 0


def check(name, got, want):
    global PASS, FAIL
    if got == want:
        PASS += 1
        print(f"ok   {name}")
    else:
        FAIL += 1
        print(f"FAIL {name}: got {got!r}, want {want!r}")


# --- dates
check("friday -> sunday", we.next_sunday(date(2026, 12, 4)), date(2026, 12, 6))
check("sunday stays", we.next_sunday(date(2026, 12, 6)), date(2026, 12, 6))
check("monday -> next sunday", we.next_sunday(date(2026, 12, 7)), date(2026, 12, 13))

# --- staff message
doc = we.MESSAGE_TEMPLATE + "Hey Eastpoint Family!\n\nAdvent is here.\nSee https://example.org/a.\n\n\nWith real hope,\nPeter\n"
check("message under the line", we.parse_message(doc),
      ["Hey Eastpoint Family!", "Advent is here.\nSee https://example.org/a.", "With real hope,\nPeter"])
check("empty template -> no message", we.parse_message(we.MESSAGE_TEMPLATE), [])
check("no line -> whole doc", we.parse_message("Just this."), ["Just this."])
html = we.message_html("See https://example.org/a. <b>x</b>\nnext")
check("link made, trailing dot kept out", 'href="https://example.org/a"' in html and "a</a>." in html, True)
check("html escaped", "&lt;b&gt;" in html and "<b>" not in html, True)
check("line break kept", html.endswith("<br>next"), True)

# --- plan and setlist
plans = {"data": [
    {"id": "p2", "attributes": {"sort_date": "2026-12-13T15:00:00Z"}},
    {"id": "eve", "attributes": {"sort_date": "2026-12-24T22:00:00Z"}},
    {"id": "p1", "attributes": {"sort_date": "2026-12-06T15:00:00Z"}},
]}
check("plan for this sunday", we.pick_plan(plans, date(2026, 12, 6)), "p1")
check("christmas eve skipped for a sunday", we.pick_plan(plans, date(2026, 12, 20)), None)
check("next sunday plan when none today", we.pick_plan(plans, date(2026, 12, 7)), "p2")

items = {"data": [
    {"id": "i3", "attributes": {"item_type": "song", "title": "Second", "sequence": 9},
     "relationships": {"song": {"data": {"type": "Song", "id": "s2"}}}},
    {"id": "i1", "attributes": {"item_type": "header", "title": "Opening", "sequence": 1}},
    {"id": "i2", "attributes": {"item_type": "song", "title": "first (item title)", "sequence": 2},
     "relationships": {"song": {"data": {"type": "Song", "id": "s1"}}}},
    {"id": "i4", "attributes": {"item_type": "item", "title": "Message", "sequence": 5}},
], "included": [
    {"type": "Song", "id": "s1", "attributes": {"title": "First", "author": "A Writer"}},
    {"type": "Song", "id": "s2", "attributes": {"title": "Second", "author": ""}},
]}
songs = we.songs_from_items(items)
check("songs in order, song titles", [s["title"] for s in songs], ["First", "Second"])

cache = {"s1": {"url": "https://www.youtube.com/watch?v=cached"}}
changed = we.link_songs(songs, cache, api_key=None)
check("cached link used", songs[0]["url"], "https://www.youtube.com/watch?v=cached")
check("unknown song -> youtube search", songs[1]["url"].startswith("https://www.youtube.com/results?search_query=Second"), True)
check("no api key, cache unchanged", changed, False)

# --- special sunday and events
events = [
    {"name": "Advent Begins - Sunday Celebration", "starts_at": "2026-11-29T15:00:00Z",
     "ends_at": "2026-11-29T16:15:00Z", "url": "https://cc/1"},
    {"name": "Men's Discipleship Gathering", "starts_at": "2026-12-04T11:00:00Z",
     "ends_at": "2026-12-04T12:30:00Z", "url": "https://cc/2"},
]
special, rest = we.split_sunday(events, date(2026, 11, 29))
check("special sunday name", special, "Advent Begins")
check("special sunday not listed again", [e["name"] for e in rest], ["Men's Discipleship Gathering"])
check("plain week has no special", we.split_sunday(events, date(2026, 12, 6))[0], None)

# --- links from links.json
config = {"featured": {"url": "https://visit"}, "links": [
    {"label": "Give", "url": "https://give"}, {"label": "Submit a prayer request", "url": "https://pray"}]}
check("site links", we.site_links(config), {"visit": "https://visit", "give": "https://give", "prayer": "https://pray"})
check("latest public sermon", we.latest_sermon([
    {"id": "a", "date": "2026-11-23", "url": "u1", "privacy": "public"},
    {"id": "b", "date": "2026-11-30", "url": "u2", "privacy": "private"}])["id"], "a")

# --- rendering
sermon = {"id": "vid123", "title": "Jesus & Us", "scripture": "Mark 4", "preacher": "Peter Frey",
          "url": "https://www.youtube.com/watch?v=vid123"}
d = we.build_email(date(2026, 11, 29), ["Hello <friends>"], sermon, songs, events, config)
check("subject uses special", d["subject"], "Advent Begins This Sunday at Eastpoint")
full, simple = we.render_designed(d), we.render_simple(d)
for label, page in (("designed", full), ("simple", simple)):
    check(f"{label}: sermon link", "https://www.youtube.com/watch?v=vid123" in page, True)
    check(f"{label}: title escaped", "Jesus &amp; Us" in page, True)
    check(f"{label}: message escaped", "Hello &lt;friends&gt;" in page, True)
    check(f"{label}: song link", "watch?v=cached" in page, True)
    check(f"{label}: event link", "https://cc/2" in page, True)
    check(f"{label}: give link", "https://give" in page, True)
    check(f"{label}: prayer link", "https://pray" in page, True)
    check(f"{label}: no placeholder", we.PLACEHOLDER[:20] in page, False)
check("designed: hero is the special name", "Advent Begins</h1>" in full, True)

blank = we.build_email(date(2026, 12, 6), [], None, [], [], config)
check("placeholder when no message", "Weekly Email Message" in we.render_designed(blank), True)
check("no setlist section without songs", "SETLIST" in we.render_simple(blank), False)

check("subject fits a phone", all(len(we.subject_line(date(2026, 12, 6), None, [{"name": "x" * 60}])) <= 50 for _ in [0]), True)
check("subject names the first event", we.subject_line(date(2026, 12, 6), None, [{"name": "Youth Christmas Party"}]),
      "This Sunday + Youth Christmas Party")
check("preheader adds to subject", we.preheader_line(sermon, songs, rest),
      "Catch up on \u201cJesus & Us\u201d, hear Sunday's songs and see 1 thing coming up.")
check("reply invitation", "Just reply to this email" in simple and "Just reply to this email" in full, True)

text = we.render_text(d)
check("text: no html tags", "<p" not in text and "<a " not in text and "&amp;" not in text, True)
check("text: title as written", "Jesus & Us" in text, True)
check("text: links spelled out", all(u in text for u in ("watch?v=vid123", "watch?v=cached", "https://cc/2", "https://give", "https://pray", "https://visit")), True)
check("text: message kept as typed", "Hello <friends>" in text, True)
check("text: placeholder when no message", "[Staff message" in we.render_text(blank), True)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
