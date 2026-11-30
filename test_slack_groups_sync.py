"""
Tests for slack_groups_sync.py: reading a Planning Center list page, deciding who
to invite, and the weekly report. No network.

Run: python test_slack_groups_sync.py
"""
import sys
from datetime import datetime, timezone

from slack_groups_sync import people_from_list_page, plan, report_due, report_text, match

PASS = FAIL = 0


def check(name, got, want):
    global PASS, FAIL
    if got == want:
        PASS += 1
        print(f"ok   {name}")
    else:
        FAIL += 1
        print(f"FAIL {name}: got {got!r}, want {want!r}")


page = {
    "data": [
        {"id": "1", "attributes": {"name": "Ann Example"},
         "relationships": {"emails": {"data": [{"id": "e2"}, {"id": "e1"}]}}},
        {"id": "2", "attributes": {"first_name": "Bo", "last_name": "Test"},
         "relationships": {"emails": {"data": []}}},
        {"id": "3", "attributes": {"name": "Cy Sample"},
         "relationships": {"emails": {"data": [{"id": "e3"}]}}},
    ],
    "included": [
        {"type": "Email", "id": "e1", "attributes": {"address": " Ann@Home.example ", "primary": True}},
        {"type": "Email", "id": "e2", "attributes": {"address": "ann@work.example", "primary": False}},
        {"type": "Email", "id": "e3", "attributes": {"address": "cy@x.example", "primary": True}},
        {"type": "PhoneNumber", "id": "p1", "attributes": {"number": "555"}},
    ],
}
people = people_from_list_page(page)
check("emails lowercased and trimmed, primary first",
      people["1"]["emails"], ["ann@home.example", "ann@work.example"])
check("name built from first/last", people["2"]["name"], "Bo Test")
check("no emails -> empty list", people["2"]["emails"], [])

by_email = {"ann@work.example": "UANN", "cy@x.example": "UCY"}
ids = match(people, by_email)
check("matched on a secondary address", ids["1"], "UANN")
check("unmatched person -> None", ids["2"], None)

p = plan(people, ids, members={"UCY", "UOLD", "UBOT"}, ignore={"UBOT"})
check("invite only those not in the channel", p["invite"], ["UANN"])
check("no Slack account reported by name", p["no_slack"], ["Bo Test"])
check("leavers reported, bot ignored, nobody removed", p["extra"], ["UOLD"])

p2 = plan(people, {"1": "UANN", "3": "UCY"}, members={"UANN", "UCY"})
check("in step -> nothing to do", (p2["invite"], p2["extra"]), ([], []))

monday = datetime(2026, 11, 30, tzinfo=timezone.utc)
tuesday = datetime(2026, 12, 1, tzinfo=timezone.utc)
check("weekly report on Monday", report_due("weekly", monday), True)
check("no weekly report on Tuesday", report_due(None, tuesday), False)
check("always", report_due("always", tuesday), True)
check("never", report_due("never", monday), False)

g = {"slack_channel": "men-at-eastpoint", "pco_list_name": "Eastpoint Men"}
text = report_text([(g, p, {"UANN": "Ann Example", "UOLD": "Old Member"})])
check("report names the channel", "#men-at-eastpoint" in text, True)
check("report uses display names", "Old Member" in text and "UOLD" not in text, True)
check("report says nobody was removed", "not removed" in text, True)
check("in-step group says so",
      "All in step." in report_text([(g, {"invite": [], "extra": [], "no_slack": []}, {})]), True)

if __name__ == "__main__":
    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)
