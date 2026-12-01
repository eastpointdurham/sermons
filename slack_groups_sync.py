"""
Keep the Planning Center men's and women's lists in step with their Slack channels.

For each entry in slack_groups.json:
  - read the Planning Center People list (its people and their email addresses),
  - match each person to a Slack account by email, then by phone number (a phone
    match also needs the first name to agree, since households share numbers),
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

def norm_phone(number):
    """Last 10 digits of a US phone number, or None if it is too short to trust."""
    digits = "".join(ch for ch in (number or "") if ch.isdigit())
    return digits[-10:] if len(digits) >= 10 else None


def _first(word):
    return "".join(ch for ch in (word or "").split(" ")[0].lower() if ch.isalpha())


def people_from_list_page(page):
    """{person_id: {"name", "emails", "phones", "first_names"}} from one page of
    /lists/<id>/people?include=emails,phone_numbers. Emails are lowercase and
    phones are 10 digits, primary first."""
    found = {"Email": {}, "PhoneNumber": {}}
    for inc in page.get("included", []):
        a = inc.get("attributes", {})
        if inc.get("type") == "Email":
            value = (a.get("address") or "").strip().lower() or None
        elif inc.get("type") == "PhoneNumber":
            value = norm_phone(a.get("number"))
        else:
            continue
        if value:
            found[inc["type"]][inc["id"]] = (value, bool(a.get("primary")))

    def values(p, rel, kind):
        refs = p.get("relationships", {}).get(rel, {}).get("data", []) or []
        hits = sorted((found[kind][r["id"]] for r in refs if r.get("id") in found[kind]),
                      key=lambda v: not v[1])          # primary first
        out = []
        for v, _ in hits:
            if v not in out:
                out.append(v)
        return out

    out = {}
    for p in page.get("data", []):
        a = p.get("attributes", {})
        name = a.get("name") or " ".join(
            x for x in (a.get("first_name"), a.get("last_name")) if x) or f"Person {p['id']}"
        firsts = {_first(a.get(k)) for k in ("first_name", "nickname", "given_name")} | {_first(name)}
        out[p["id"]] = {"name": name,
                        "emails": values(p, "emails", "Email"),
                        "phones": values(p, "phone_numbers", "PhoneNumber"),
                        "first_names": firsts - {""}}
    return out


def match(people, by_email, by_phone=None, slack_firsts=None):
    """Match each Planning Center person to a Slack account.

    Email first. Then phone, but only when the Slack account's first name agrees
    with the person's first name or nickname: households often share a number,
    and a phone match alone could put a husband in the women's channel.

    Returns ({person_id: slack id or None}, [(person name, slack id)] phone
    matches whose names disagree: reported, never added)."""
    by_phone, slack_firsts = by_phone or {}, slack_firsts or {}
    ids, maybes = {}, []
    for pid, p in people.items():
        sid = next((by_email[e] for e in p["emails"] if e in by_email), None)
        if not sid:
            for ph in p.get("phones", []):
                cand = by_phone.get(ph)
                if not cand:
                    continue
                if p.get("first_names", set()) & slack_firsts.get(cand, set()):
                    sid = cand
                    break
                if (p["name"], cand) not in maybes:
                    maybes.append((p["name"], cand))
        ids[pid] = sid
    taken = {s for s in ids.values() if s}
    return ids, [m for m in maybes if m[1] not in taken]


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
            lines.append("• On the list but no Slack account found by email or phone: "
                         + ", ".join(p["no_slack"]))
        if p.get("maybe"):
            lines.append("• Same phone number but a different first name (not added; add the "
                         "person's email to Slack or Planning Center to link them): "
                         + ", ".join(f"{n} → {names.get(s, s)}" for n, s in p["maybe"]))
        if not (p["invite"] or p["extra"] or p["no_slack"] or p.get("maybe")):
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
    url = f"{PCO_API}/lists/{list_id}/people?include=emails,phone_numbers&per_page=100"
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
    """{"by_email", "by_phone", "firsts", "names", "skip"} for the workspace.
    A phone number on more than one Slack account is dropped (can't tell whose)."""
    by_email, phones, firsts, names, skip, cursor = {}, {}, {}, {}, set(), ""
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
            ph = norm_phone(prof.get("phone"))
            if ph:
                phones.setdefault(ph, set()).add(u["id"])
            firsts[u["id"]] = {_first(prof.get(k)) for k in
                               ("first_name", "real_name", "display_name")} - {""}
        cursor = r.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            by_phone = {ph: next(iter(ids)) for ph, ids in phones.items() if len(ids) == 1}
            return {"by_email": by_email, "by_phone": by_phone, "firsts": firsts,
                    "names": names, "skip": skip}


# --- main --------------------------------------------------------------------

def main():
    missing = [k for k in ("PCO_APP_ID", "PCO_SECRET", "SLACK_BOT_TOKEN") if not os.environ.get(k)]
    if missing:
        print(f"Slack group sync: missing {', '.join(missing)}; nothing done.")
        return 0
    dry = os.environ.get("DRY_RUN", "").lower() in ("1", "true", "yes")
    groups = json.load(open(CONFIG))["groups"]

    channels = find_channels({g["slack_channel"] for g in groups})
    users = slack_users()
    names, skip = users["names"], users["skip"]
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
        ids, maybes = match(people, users["by_email"], users["by_phone"], users["firsts"])
        p = plan(people, ids, members, ignore=skip | {me})
        p["maybe"] = maybes
        # Counts only: the Actions log of this public repo is public.
        print(f"{label}: {len(people)} on the list, {len(members)} in the channel, "
              f"{len(p['invite'])} to invite, {len(p['no_slack'])} without Slack, "
              f"{len(maybes)} phone matches with a different first name (not added), "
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
    anything = any(p["invite"] or p["extra"] or p["no_slack"] or p["maybe"] for _, p, _ in results)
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
