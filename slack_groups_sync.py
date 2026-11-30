"""
Keep the Planning Center men's and women's lists in step with their Slack channels.

For each entry in slack_groups.json:
  - read the Planning Center People list (its people and their email addresses),
  - match each person to a Slack account by email,
  - invite anyone on the list who isn't in the channel yet.

Nobody is removed. Once a week (Mondays, or any manual run with REPORT=always) the
sync sends SLACK_REPORT_USER a private Slack message naming:
  - channel members who are no longer on the Planning Center list, and
  - list members who have no Slack account under any of their email addresses.

This repository is public and so are its Actions logs: the log only ever shows
counts, never names or email addresses. Names go only into the private Slack DM.

Secrets: PCO_APP_ID, PCO_SECRET (Planning Center personal access token),
SLACK_BOT_TOKEN (bot scopes: groups:read, groups:write, channels:read,
channels:manage, users:read, users:read.email, chat:write, im:write).
Variables: SLACK_REPORT_USER (Slack member ID that gets the weekly report),
DRY_RUN=1 to change nothing, REPORT=always|never|weekly (default weekly).

Run: python slack_groups_sync.py
"""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "slack_groups.json")
PCO_API = "https://api.planningcenteronline.com/people/v2"
SLACK_API = "https://slack.com/api/"


# --- pure logic (tested in test_slack_groups_sync.py) -----------------------

def people_from_list_page(page):
    """{person_id: {"name": str, "emails": [lowercase addresses, primary first]}}
    from one page of /lists/<id>/people?include=emails."""
    emails = {}
    for inc in page.get("included", []):
        if inc.get("type") != "Email":
            continue
        a = inc.get("attributes", {})
        addr = (a.get("address") or "").strip().lower()
        if addr:
            emails[inc["id"]] = (addr, bool(a.get("primary")))
    out = {}
    for p in page.get("data", []):
        a = p.get("attributes", {})
        name = a.get("name") or " ".join(
            x for x in (a.get("first_name"), a.get("last_name")) if x) or f"Person {p['id']}"
        refs = p.get("relationships", {}).get("emails", {}).get("data", []) or []
        found = [emails[r["id"]] for r in refs if r.get("id") in emails]
        found.sort(key=lambda e: not e[1])            # primary address first
        seen, addrs = set(), []
        for addr, _ in found:
            if addr not in seen:
                seen.add(addr)
                addrs.append(addr)
        out[p["id"]] = {"name": name, "emails": addrs}
    return out


def plan(people, slack_ids, members, ignore=()):
    """Work out what to do for one group.

    people:    {person_id: {"name", "emails"}} from Planning Center
    slack_ids: {person_id: slack_user_id or None}
    members:   set of Slack user IDs already in the channel
    ignore:    Slack user IDs never reported as extra (the bot, admins)

    Returns {"invite": [slack ids], "no_slack": [names], "extra": [slack ids]}.
    """
    wanted = {sid for sid in slack_ids.values() if sid}
    invite = sorted(wanted - set(members))
    no_slack = sorted(people[pid]["name"] for pid, sid in slack_ids.items() if not sid)
    extra = sorted(set(members) - wanted - set(ignore))
    return {"invite": invite, "no_slack": no_slack, "extra": extra}


def report_due(mode, now=None):
    mode = (mode or "weekly").lower()
    if mode == "always":
        return True
    if mode == "never":
        return False
    now = now or datetime.now(timezone.utc)
    return now.weekday() == 0                       # Monday


def report_text(results):
    """The private DM. results: [(group config, plan, {slack_id: display name})]."""
    lines = ["*Planning Center → Slack group sync*"]
    for g, p, names in results:
        lines.append(f"\n*#{g['slack_channel']}* (list “{g['pco_list_name']}”)")
        if p["invite"]:
            lines.append(f"• Added: {', '.join(names.get(s, s) for s in p['invite'])}")
        if p["extra"]:
            lines.append("• In the channel but not on the list (not removed): "
                         + ", ".join(names.get(s, s) for s in p["extra"]))
        if p["no_slack"]:
            lines.append("• On the list but no Slack account found for their email: "
                         + ", ".join(p["no_slack"]))
        if not (p["invite"] or p["extra"] or p["no_slack"]):
            lines.append("• All in step.")
    return "\n".join(lines)


# --- Planning Center ---------------------------------------------------------

def _pco_get(url):
    auth = base64.b64encode(f"{os.environ['PCO_APP_ID']}:{os.environ['PCO_SECRET']}".encode()).decode()
    req = urllib.request.Request(url, headers={"Authorization": f"Basic {auth}"})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 4:        # rate limit: 100 requests / 20 s
                time.sleep(int(e.headers.get("Retry-After", "5")))
                continue
            raise


def fetch_list_people(list_id):
    url = f"{PCO_API}/lists/{list_id}/people?include=emails&per_page=100"
    people = {}
    while url:
        page = _pco_get(url)
        people.update(people_from_list_page(page))
        url = page.get("links", {}).get("next")
    return people


# --- Slack -------------------------------------------------------------------

def slack(method, http="GET", **params):
    token = os.environ["SLACK_BOT_TOKEN"]
    headers = {"Authorization": f"Bearer {token}"}
    if http == "GET":
        req = urllib.request.Request(SLACK_API + method + "?" + urllib.parse.urlencode(params),
                                     headers=headers)
    else:
        headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(SLACK_API + method, data=json.dumps(params).encode(),
                                     headers=headers)
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 4:
                time.sleep(int(e.headers.get("Retry-After", "5")))
                continue
            raise


def find_channels(names):
    """{name: channel id} for the channels the bot can see."""
    found, cursor = {}, ""
    while True:
        r = slack("conversations.list", types="public_channel,private_channel",
                  exclude_archived="true", limit=200, cursor=cursor)
        if not r.get("ok"):
            raise SystemExit(f"Slack conversations.list failed: {r.get('error')}")
        for c in r["channels"]:
            if c["name"] in names:
                found[c["name"]] = c["id"]
        cursor = r.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            return found


def channel_members(channel_id):
    out, cursor = set(), ""
    while True:
        r = slack("conversations.members", channel=channel_id, limit=200, cursor=cursor)
        if not r.get("ok"):
            raise SystemExit(f"Slack conversations.members failed: {r.get('error')}")
        out.update(r["members"])
        cursor = r.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            return out


def slack_users():
    """({email: user id}, {user id: display name}, {ids of bots and deactivated users})."""
    by_email, names, skip, cursor = {}, {}, set(), ""
    while True:
        r = slack("users.list", limit=200, cursor=cursor)
        if not r.get("ok"):
            raise SystemExit(f"Slack users.list failed: {r.get('error')}")
        for u in r["members"]:
            prof = u.get("profile", {})
            names[u["id"]] = prof.get("real_name") or prof.get("display_name") or u.get("name", u["id"])
            if u.get("deleted") or u.get("is_bot") or u["id"] == "USLACKBOT":
                skip.add(u["id"])
                continue
            if prof.get("email"):
                by_email[prof["email"].lower()] = u["id"]
        cursor = r.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            return by_email, names, skip


def match(people, by_email):
    return {pid: next((by_email[e] for e in p["emails"] if e in by_email), None)
            for pid, p in people.items()}


# --- main --------------------------------------------------------------------

def main():
    missing = [k for k in ("PCO_APP_ID", "PCO_SECRET", "SLACK_BOT_TOKEN") if not os.environ.get(k)]
    if missing:
        print(f"Slack group sync: missing {', '.join(missing)}; nothing done.")
        return 0
    dry = os.environ.get("DRY_RUN", "").lower() in ("1", "true", "yes")
    groups = json.load(open(CONFIG))["groups"]

    channels = find_channels({g["slack_channel"] for g in groups})
    by_email, names, skip = slack_users()
    me = slack("auth.test").get("user_id")

    results, problems = [], 0
    for g in groups:
        label = f"#{g['slack_channel']}"
        cid = channels.get(g["slack_channel"])
        if not cid:
            print(f"{label}: channel not found. Is it spelled right, and is the bot in it?")
            problems += 1
            continue
        people = fetch_list_people(g["pco_list_id"])
        members = channel_members(cid)
        p = plan(people, match(people, by_email), members, ignore=skip | {me})
        # Counts only: the Actions log of this public repo is public.
        print(f"{label}: {len(people)} on the list, {len(members)} in the channel, "
              f"{len(p['invite'])} to invite, {len(p['no_slack'])} without Slack, "
              f"{len(p['extra'])} in the channel but not on the list")
        if p["invite"] and not dry:
            r = slack("conversations.invite", http="POST", channel=cid, users=",".join(p["invite"]))
            if r.get("ok"):
                print(f"{label}: invited {len(p['invite'])}")
            else:
                print(f"{label}: invite failed ({r.get('error')})")
                problems += 1
        results.append((g, p, names))

    report_to = os.environ.get("SLACK_REPORT_USER")
    anything = any(p["invite"] or p["extra"] or p["no_slack"] for _, p, _ in results)
    if report_to and results and report_due(os.environ.get("REPORT")) and (anything or os.environ.get("REPORT") == "always"):
        text = report_text(results)
        if dry:
            print("Dry run: report not sent.")
        else:
            im = slack("conversations.open", http="POST", users=report_to)
            r = slack("chat.postMessage", http="POST", channel=im.get("channel", {}).get("id", report_to),
                      text=text) if im.get("ok") else im
            print("Report sent." if r.get("ok") else f"Report not sent ({r.get('error')})")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
