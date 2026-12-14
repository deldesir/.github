import datetime as dt
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

import project_inbox as pi  # noqa: E402


def person(login):
    return {"__typename": "User", "login": login}


def bot(login):
    return {"__typename": "Bot", "login": login}


def thread(author="alice", state="OPEN", comments=(), reviews=(), created="2026-01-01T00:00:00Z"):
    return {
        "state": state,
        "createdAt": created,
        "author": person(author),
        "comments": {"nodes": [{"createdAt": w, "author": a} for w, a in comments]},
        "reviews": {"nodes": [{"submittedAt": w, "author": a} for w, a in reviews]},
    }


class LastHuman(unittest.TestCase):
    def test_opener_when_nobody_answered(self):
        self.assertEqual(pi.last_human(thread("alice")), "alice")

    def test_latest_comment_wins(self):
        t = thread("alice", comments=[("2026-01-02T00:00:00Z", person("owner")),
                                      ("2026-01-03T00:00:00Z", person("bob"))])
        self.assertEqual(pi.last_human(t), "bob")

    def test_review_counts_as_a_word(self):
        t = thread("alice", comments=[("2026-01-02T00:00:00Z", person("bob"))],
                   reviews=[("2026-01-04T00:00:00Z", person("owner"))])
        self.assertEqual(pi.last_human(t), "owner")

    def test_bots_and_deleted_accounts_are_skipped(self):
        t = thread("alice", comments=[("2026-01-02T00:00:00Z", person("owner")),
                                      ("2026-01-03T00:00:00Z", bot("github-actions")),
                                      ("2026-01-04T00:00:00Z", {"login": "dependabot[bot]"}),
                                      ("2026-01-05T00:00:00Z", None)])
        self.assertEqual(pi.last_human(t), "owner")


class WaitsOn(unittest.TestCase):
    def test_someone_else_spoke_last(self):
        t = thread("alice", comments=[("2026-01-02T00:00:00Z", person("Owner"))])
        self.assertFalse(pi.waits_on(t, "owner"))
        t["comments"]["nodes"].append({"createdAt": "2026-01-03T00:00:00Z", "author": person("bob")})
        self.assertTrue(pi.waits_on(t, "owner"))

    def test_closed_threads_never_wait(self):
        self.assertFalse(pi.waits_on(thread("alice", state="CLOSED"), "owner"))
        self.assertFalse(pi.waits_on(thread("alice", state="MERGED"), "owner"))


class OptionId(unittest.TestCase):
    OPTIONS = [{"id": "1", "name": "🆕 New"}, {"id": "2", "name": "👀 In review"},
               {"id": "3", "name": "Review request"}, {"id": "4", "name": "🏔 High"}]

    def test_matches_the_end_of_the_name(self):
        self.assertEqual(pi.option_id(self.OPTIONS, "New"), "1")
        self.assertEqual(pi.option_id(self.OPTIONS, "Review request"), "3")
        self.assertEqual(pi.option_id(self.OPTIONS, "high"), "4")

    def test_todo_is_found_by_name(self):
        options = [{"id": "7", "name": "📝 Todo"}, *self.OPTIONS]
        self.assertEqual(pi.option_id(options, pi.NEW_STATUS), "7")

    def test_todo_falls_back_to_new(self):
        self.assertEqual(pi.option_id(self.OPTIONS, pi.NEW_STATUS), "1")

    def test_unknown_option_is_an_error(self):
        with self.assertRaises(KeyError):
            pi.option_id(self.OPTIONS, "Urgent")


class PlanItem(unittest.TestCase):
    def test_new_item_gets_kind_status_and_priority(self):
        steps = pi.plan_item({"archived": False}, pi.REVIEW, "High")
        self.assertEqual(steps, [("set", "Kind", pi.REVIEW), ("set", "Status", "Todo"),
                                 ("set", "Priority", "High")])

    def test_values_set_by_hand_are_kept(self):
        item = {"archived": False, "kind": pi.MENTION, "status": "🏗 In progress", "priority": "🏕 Medium"}
        self.assertEqual(pi.plan_item(item, pi.REVIEW, "High"), [])

    def test_archived_item_comes_back(self):
        item = {"archived": True, "kind": pi.MENTION, "status": "🆕 New", "priority": "🏕 Medium"}
        self.assertEqual(pi.plan_item(item, pi.MENTION, "Medium"), [("unarchive",)])

    def test_done_by_hand_means_dismissed(self):
        item = {"archived": True, "kind": pi.MENTION, "status": "✅ Done", "priority": None}
        self.assertEqual(pi.plan_item(item, pi.MENTION, "Medium"), [])


class ClosedLongAgo(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 8, tzinfo=dt.timezone.utc)

    def test_open_or_recently_closed_stays(self):
        self.assertFalse(pi.closed_long_ago({"closedAt": None}, self.NOW, 14))
        self.assertFalse(pi.closed_long_ago({"closedAt": "2026-12-01T00:00:00Z"}, self.NOW, 14))
        self.assertFalse(pi.closed_long_ago(None, self.NOW, 14))

    def test_closed_past_the_limit_is_archived(self):
        self.assertTrue(pi.closed_long_ago({"closedAt": "2026-11-20T00:00:00Z"}, self.NOW, 14))


class ShouldArchive(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 14, tzinfo=dt.timezone.utc)

    def thread(self, **kw):
        t = thread("alice", **kw)
        t.update(id="T1", closedAt=None)
        return t

    def archive(self, kind, t, keep=(), requested=()):
        return pi.should_archive(kind, t, set(keep), set(requested), "owner", self.NOW, 14)

    def test_review_given_then_answered_by_others_stays(self):
        t = self.thread(reviews=[("2026-12-08T20:00:00Z", person("owner"))],
                        comments=[("2026-12-11T23:00:00Z", person("bob"))])
        self.assertFalse(self.archive(pi.REVIEW, t))

    def test_review_given_with_the_last_word_is_archived(self):
        t = self.thread(reviews=[("2026-12-08T20:00:00Z", person("owner"))])
        self.assertTrue(self.archive(pi.REVIEW, t))

    def test_review_still_requested_stays(self):
        self.assertFalse(self.archive(pi.REVIEW, self.thread(), requested={"T1"}))

    def test_mention_follows_the_last_word(self):
        self.assertFalse(self.archive(pi.MENTION, self.thread(
            comments=[("2026-12-10T00:00:00Z", person("bob"))])))
        self.assertTrue(self.archive(pi.MENTION, self.thread(
            comments=[("2026-12-10T00:00:00Z", person("owner"))])))

    def test_found_in_this_run_stays(self):
        t = self.thread(comments=[("2026-12-10T00:00:00Z", person("owner"))])
        self.assertFalse(self.archive(pi.MENTION, t, keep={"T1"}))

    def test_own_items_stay_while_open(self):
        self.assertFalse(self.archive("Own issue", self.thread()))

    def test_closed_past_the_limit_is_archived_whatever_the_kind(self):
        t = self.thread(state="CLOSED")
        t["closedAt"] = "2026-11-20T00:00:00Z"
        self.assertTrue(self.archive("Own issue", t))
        t["closedAt"] = "2026-12-10T00:00:00Z"
        self.assertFalse(self.archive(pi.REVIEW, t))


class NoToken(unittest.TestCase):
    def test_exits_cleanly_without_a_token(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"GH_TOKEN": ""}, clear=False):
            self.assertEqual(pi.main(), 0)


if __name__ == "__main__":
    unittest.main()
