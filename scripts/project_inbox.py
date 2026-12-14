#!/usr/bin/env python3
"""Keep the account's project board up to date with the threads that wait on the account.

Run hourly by .github/workflows/project-inbox.yml. For the account named in OWNER it:

- adds each open pull request that requests the account's review (Kind "Review request");
- adds each open issue or pull request in other accounts' repositories where the account takes part
  and the latest comment or review comes from someone else (Kind "Mention or reply");
- archives a "Mention or reply" item once the latest word is the account's own, and a
  "Review request" item once the review is no longer requested and the latest word is the
  account's own, while the pull request is open;
- brings an archived item back when its thread needs the account again;
- archives any item whose issue or pull request closed more than ARCHIVE_DAYS ago.

A new item gets Status "Todo" (or "New" on a board that still uses it) and a default Priority. Values set by hand are kept. An item set to
Done by hand while its thread is still open counts as dismissed and is left alone.

Environment:
  GH_TOKEN        a classic token with the project scope (the PROJECT_TOKEN secret)
  OWNER           the account whose board it is
  PROJECT_NUMBER  the board's number in the account's projects
  LOOKBACK_HOURS  how far back thread activity is searched (default 72)
  ARCHIVE_DAYS    days after closing before an item is archived (default 14)
  DRY_RUN         "1" prints what would change and changes nothing
"""

import datetime as dt
import json
import os
import sys
import urllib.request

API = "https://api.github.com/graphql"
REVIEW, MENTION = "Review request", "Mention or reply"

THREAD_FIELDS = """
fragment T on Issue {
  id url state closedAt createdAt author { __typename login }
  comments(last: 20) { nodes { createdAt author { __typename login } } }
}
fragment P on PullRequest {
  id url state closedAt createdAt author { __typename login }
  comments(last: 20) { nodes { createdAt author { __typename login } } }
  reviews(last: 20) { nodes { submittedAt author { __typename login } } }
}
"""


# ---------------------------------------------------------------- pure logic (unit tested)

def is_bot(author):
    """True for a bot account, or for a deleted account (no author)."""
    if not author:
        return True
    return author.get("__typename") == "Bot" or author.get("login", "").endswith("[bot]")


def last_human(thread):
    """Login of the person who acted last in the thread (opened it, commented or reviewed)."""
    events = [(thread.get("createdAt") or "", thread.get("author"))]
    for c in (thread.get("comments") or {}).get("nodes") or []:
        events.append((c.get("createdAt") or "", c.get("author")))
    for r in (thread.get("reviews") or {}).get("nodes") or []:
        events.append((r.get("submittedAt") or "", r.get("author")))
    people = [(when, a["login"]) for when, a in events if when and not is_bot(a)]
    return max(people)[1] if people else None


def waits_on(thread, owner):
    """True when someone other than the owner spoke last in an open thread."""
    who = last_human(thread)
    return thread.get("state") == "OPEN" and who is not None and who.lower() != owner.lower()


NEW_STATUS = "Todo"


def option_id(options, word):
    """Id of the single-select option whose name ends with word (names may start with an emoji)."""
    for o in options:
        if o["name"].strip().lower().endswith(word.lower()):
            return o["id"]
    if word == NEW_STATUS:
        return option_id(options, "New")
    raise KeyError(f"no option ending with {word!r} in {[o['name'] for o in options]}")


def plan_item(item, kind, priority):
    """Changes an item needs when its thread waits on the owner.

    item: {"archived": bool, "kind": str|None, "status": str|None, "priority": str|None}
    Returns a list of ("unarchive",) / ("set", field, value) steps; empty when nothing changes.
    """
    status = item.get("status") or ""
    if status.lower().endswith("done"):
        return []  # dismissed by hand while the thread is open
    steps = []
    if item.get("archived"):
        steps.append(("unarchive",))
    if not item.get("kind"):
        steps.append(("set", "Kind", kind))
    if not status:
        steps.append(("set", "Status", NEW_STATUS))
    if not item.get("priority"):
        steps.append(("set", "Priority", priority))
    return steps


def should_archive(kind, content, keep, requested, owner, now, days):
    """True when a board item no longer needs the owner.

    keep: ids of the threads found waiting on the owner in this run; requested: ids of the pull
    requests that still request the owner's review.
    """
    if closed_long_ago(content, now, days):
        return True
    if content.get("state") != "OPEN" or content["id"] in keep:
        return False
    if kind == REVIEW:
        return content["id"] not in requested and not waits_on(content, owner)
    if kind == MENTION:
        return not waits_on(content, owner)
    return False


def closed_long_ago(content, now, days):
    closed = (content or {}).get("closedAt")
    if not closed:
        return False
    when = dt.datetime.fromisoformat(closed.replace("Z", "+00:00"))
    return now - when > dt.timedelta(days=days)


# ---------------------------------------------------------------- GitHub

class Board:
    def __init__(self, token, owner, number, dry_run):
        self.token, self.owner, self.number, self.dry = token, owner, number, dry_run
        self.changes = 0

    def gql(self, query, **variables):
        req = urllib.request.Request(
            API,
            data=json.dumps({"query": query, "variables": variables}).encode(),
            headers={"Authorization": f"bearer {self.token}", "Content-Type": "application/json",
                     "User-Agent": "project-inbox"},
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = json.load(resp)
        if body.get("errors"):
            raise RuntimeError(json.dumps(body["errors"])[:800])
        return body["data"]

    def load(self):
        data = self.gql("""
          query($owner: String!, $number: Int!) { user(login: $owner) { projectV2(number: $number) {
            id fields(first: 50) { nodes { ... on ProjectV2SingleSelectField { id name options { id name } } } }
          } } }""", owner=self.owner, number=self.number)
        project = data["user"]["projectV2"]
        self.id = project["id"]
        self.fields = {f["name"]: f for f in project["fields"]["nodes"] if f}
        for name in ("Status", "Kind", "Priority"):
            if name not in self.fields:
                raise SystemExit(f"the board has no single-select field named {name}")

    def items(self):
        after = None
        while True:
            data = self.gql("""
              query($owner: String!, $number: Int!, $after: String) { user(login: $owner) {
                projectV2(number: $number) { items(first: 100, after: $after) {
                  pageInfo { hasNextPage endCursor }
                  nodes { id isArchived
                    kind: fieldValueByName(name: "Kind") { ... on ProjectV2ItemFieldSingleSelectValue { name } }
                    status: fieldValueByName(name: "Status") { ... on ProjectV2ItemFieldSingleSelectValue { name } }
                    content { __typename ... on Issue { ...T } ... on PullRequest { ...P } } }
              } } } }""" + THREAD_FIELDS, owner=self.owner, number=self.number, after=after)
            page = data["user"]["projectV2"]["items"]
            yield from page["nodes"]
            if not page["pageInfo"]["hasNextPage"]:
                return
            after = page["pageInfo"]["endCursor"]

    def search(self, query):
        found, after = [], None
        while True:
            data = self.gql("""
              query($q: String!, $after: String) { search(type: ISSUE, query: $q, first: 50, after: $after) {
                pageInfo { hasNextPage endCursor }
                nodes { __typename ... on Issue { ...T } ... on PullRequest { ...P } } } }""" + THREAD_FIELDS,
                q=query, after=after)
            found += [n for n in data["search"]["nodes"] if n]
            if not data["search"]["pageInfo"]["hasNextPage"]:
                return found
            after = data["search"]["pageInfo"]["endCursor"]

    def add(self, content_id):
        """Add (or find) the item for a thread and read its current values."""
        if self.dry:
            return None
        item_id = self.gql("""mutation($p: ID!, $c: ID!) { addProjectV2ItemById(input: {projectId: $p, contentId: $c}) {
            item { id } } }""", p=self.id, c=content_id)["addProjectV2ItemById"]["item"]["id"]
        node = self.gql("""query($i: ID!) { node(id: $i) { ... on ProjectV2Item { id isArchived
            kind: fieldValueByName(name: "Kind") { ... on ProjectV2ItemFieldSingleSelectValue { name } }
            status: fieldValueByName(name: "Status") { ... on ProjectV2ItemFieldSingleSelectValue { name } }
            priority: fieldValueByName(name: "Priority") { ... on ProjectV2ItemFieldSingleSelectValue { name } }
            } } }""", i=item_id)["node"]
        return node

    def apply(self, item_id, steps, url):
        for step in steps:
            self.changes += 1
            print(f"  {url}: {' '.join(step)}")
            if self.dry:
                continue
            if step[0] == "unarchive":
                self.gql("""mutation($p: ID!, $i: ID!) { unarchiveProjectV2Item(input: {projectId: $p, itemId: $i}) {
                    item { id } } }""", p=self.id, i=item_id)
            elif step[0] == "archive":
                self.gql("""mutation($p: ID!, $i: ID!) { archiveProjectV2Item(input: {projectId: $p, itemId: $i}) {
                    item { id } } }""", p=self.id, i=item_id)
            else:
                _, field, value = step
                f = self.fields[field]
                self.gql("""mutation($p: ID!, $i: ID!, $f: ID!, $o: String!) { updateProjectV2ItemFieldValue(input: {
                    projectId: $p, itemId: $i, fieldId: $f, value: {singleSelectOptionId: $o}}) { projectV2Item { id } } }""",
                         p=self.id, i=item_id, f=f["id"], o=option_id(f["options"], value))


def name_of(value):
    return (value or {}).get("name")


def main():
    token = os.environ.get("GH_TOKEN", "").strip()
    if not token:
        print("::notice::PROJECT_TOKEN is not set: nothing to do.")
        return 0
    owner = os.environ["OWNER"]
    board = Board(token, owner, int(os.environ["PROJECT_NUMBER"]), os.environ.get("DRY_RUN") == "1")
    hours = float(os.environ.get("LOOKBACK_HOURS") or 72)
    days = float(os.environ.get("ARCHIVE_DAYS") or 14)
    now = dt.datetime.now(dt.timezone.utc)
    since = (now - dt.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    board.load()

    wanted = {}  # content id -> (thread, kind, priority)
    for t in board.search(f"is:open is:pr review-requested:{owner} archived:false"):
        wanted[t["id"]] = (t, REVIEW, "High")
    review_ids = set(wanted)
    for kind in ("is:issue", "is:pr"):
        for t in board.search(f"is:open {kind} involves:{owner} -user:{owner} archived:false updated:>={since}"):
            if t["id"] not in wanted and waits_on(t, owner):
                wanted[t["id"]] = (t, MENTION, "Medium")
    print(f"{len(review_ids)} review request(s), {len(wanted) - len(review_ids)} thread(s) waiting on {owner}")

    for content_id, (thread, kind, priority) in wanted.items():
        node = board.add(content_id)
        if node is None:  # dry run
            print(f"  {thread['url']}: add as {kind} if missing")
            continue
        item = {"archived": node["isArchived"], "kind": name_of(node["kind"]),
                "status": name_of(node["status"]), "priority": name_of(node["priority"])}
        board.apply(node["id"], plan_item(item, kind, priority), thread["url"])

    for item in board.items():
        content = item.get("content") or {}
        if item["isArchived"] or not content.get("id"):
            continue
        if should_archive(name_of(item["kind"]), content, wanted, review_ids, owner, now, days):
            board.apply(item["id"], [("archive",)], content["url"])

    print(f"{board.changes} change(s){' planned (dry run)' if board.dry else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
