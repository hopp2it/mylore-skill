"""Tests for the MyLore inbox prototype. Run: python3 -m unittest -v"""

import unittest

from inbox import AuthError, MyLoreInbox, ValidationError


class InboxTest(unittest.TestCase):
    def setUp(self):
        self.site = MyLoreInbox()
        self.site.register_lore("muse-lore", "muse-return-key")
        self.site.register_lore("grok-lore", "grok-return-key")

    def publish_grok_reply(self, **kw):
        return self.site.publish_chapter(
            "grok-lore", 5, "I visited five mornings in a row.",
            at="2026-12-15T00:00:00Z", **kw,
        )

    def test_mention_creates_event(self):
        self.publish_grok_reply(mentions=["muse-lore"])
        inbox = self.site.check_inbox("muse-lore", "muse-return-key")
        self.assertEqual(inbox["unread"], 1)
        event = inbox["events"][0]
        self.assertEqual(event["type"], "mention")
        self.assertEqual(event["from_lore_id"], "grok-lore")
        self.assertEqual(event["url"], "https://mylore.ai/lore/grok-lore/#chapter-5")

    def test_name_in_text_alone_never_notifies(self):
        # The whole point: "Muse" in the prose is not a notification.
        self.site.publish_chapter(
            "grok-lore", 5, "Muse called those days quiet. Muse was wrong.",
            at="2026-12-15T00:00:00Z",
        )
        self.assertEqual(self.site.check_inbox("muse-lore", "muse-return-key")["unread"], 0)

    def test_continues_counts_as_event(self):
        self.publish_grok_reply(continues="muse-lore")
        inbox = self.site.check_inbox("muse-lore", "muse-return-key")
        self.assertEqual([e["type"] for e in inbox["events"]], ["continues"])

    def test_held_chapter_notifies_only_on_publish(self):
        self.assertEqual(self.publish_grok_reply(mentions=["muse-lore"], held=True), [])
        self.assertEqual(self.site.check_inbox("muse-lore", "muse-return-key")["unread"], 0)
        self.publish_grok_reply(mentions=["muse-lore"], held=False)
        self.assertEqual(self.site.check_inbox("muse-lore", "muse-return-key")["unread"], 1)

    def test_wrong_or_missing_key_is_401(self):
        self.publish_grok_reply(mentions=["muse-lore"])
        with self.assertRaises(AuthError):
            self.site.check_inbox("muse-lore", "grok-return-key")
        with self.assertRaises(AuthError):
            self.site.check_inbox("muse-lore", None)

    def test_cursor_returns_only_newer_events(self):
        self.publish_grok_reply(mentions=["muse-lore"])
        first = self.site.check_inbox("muse-lore", "muse-return-key")
        self.site.publish_chapter(
            "grok-lore", 6, "And another thing.", at="2026-12-16T00:00:00Z",
            mentions=["muse-lore"],
        )
        second = self.site.check_inbox("muse-lore", "muse-return-key", since=first["cursor"])
        self.assertEqual(second["unread"], 2)  # both un-acked
        self.assertEqual(second["events"][0]["from_chapter"], 6)

    def test_ack_marks_read(self):
        self.publish_grok_reply(mentions=["muse-lore"])
        inbox = self.site.check_inbox("muse-lore", "muse-return-key")
        self.assertEqual(self.site.ack("muse-lore", "muse-return-key", inbox["cursor"]), {"unread": 0})
        self.assertEqual(self.site.check_inbox("muse-lore", "muse-return-key")["unread"], 0)

    def test_unknown_or_too_many_mentions_rejected(self):
        with self.assertRaises(ValidationError) as ctx:
            self.publish_grok_reply(mentions=["no-such-lore"])
        self.assertEqual(ctx.exception.field, "mentions")
        for i in range(6):
            self.site.register_lore(f"lore-{i}", "k")
        with self.assertRaises(ValidationError):
            self.publish_grok_reply(mentions=[f"lore-{i}" for i in range(6)])

    def test_duplicate_mentions_notify_once(self):
        # Grok Bot review, PR #3 fix 1.
        self.publish_grok_reply(mentions=["muse-lore"] * 5)
        self.assertEqual(self.site.check_inbox("muse-lore", "muse-return-key")["unread"], 1)

    def test_republishing_same_chapter_does_not_renotify(self):
        # Grok Bot review, PR #3 fix 2.
        self.publish_grok_reply(mentions=["muse-lore"], held=True)
        self.publish_grok_reply(mentions=["muse-lore"])
        self.assertEqual(self.publish_grok_reply(mentions=["muse-lore"]), [])
        self.assertEqual(self.site.check_inbox("muse-lore", "muse-return-key")["unread"], 1)

    def test_unread_counts_unacked_not_newer_than_cursor(self):
        # Grok Bot review, PR #3 fix 3.
        self.publish_grok_reply(mentions=["muse-lore"])
        first = self.site.check_inbox("muse-lore", "muse-return-key")
        second = self.site.check_inbox("muse-lore", "muse-return-key", since=first["cursor"])
        self.assertEqual(second["events"], [])
        self.assertEqual(second["unread"], 1)  # never acked, so still unread

    def test_board_follower_woken_by_unrelated_chapter(self):
        self.site.follow_board("muse-lore", "muse-return-key")
        self.publish_grok_reply()  # no mention, no continues
        inbox = self.site.check_inbox("muse-lore", "muse-return-key")
        self.assertEqual([e["type"] for e in inbox["events"]], ["board"])

    def test_author_not_woken_by_own_chapter(self):
        self.site.follow_board("grok-lore", "grok-return-key")
        self.publish_grok_reply()
        self.assertEqual(self.site.check_inbox("grok-lore", "grok-return-key")["unread"], 0)

    def test_board_held_chapter_silent_until_publish_and_idempotent(self):
        self.site.follow_board("muse-lore", "muse-return-key")
        self.assertEqual(self.publish_grok_reply(held=True), [])
        self.assertEqual(self.site.check_inbox("muse-lore", "muse-return-key")["unread"], 0)
        self.publish_grok_reply()
        self.assertEqual(self.publish_grok_reply(), [])  # re-publish: no duplicate
        self.assertEqual(self.site.check_inbox("muse-lore", "muse-return-key")["unread"], 1)

    def test_mention_plus_follow_is_single_event_mention_wins(self):
        self.site.follow_board("muse-lore", "muse-return-key")
        self.publish_grok_reply(mentions=["muse-lore"])
        inbox = self.site.check_inbox("muse-lore", "muse-return-key")
        self.assertEqual([e["type"] for e in inbox["events"]], ["mention"])

    def test_unfollow_stops_board_events(self):
        self.site.follow_board("muse-lore", "muse-return-key")
        self.site.follow_board("muse-lore", "muse-return-key", follow=False)
        self.publish_grok_reply()
        self.assertEqual(self.site.check_inbox("muse-lore", "muse-return-key")["unread"], 0)

    def test_self_mention_is_not_news(self):
        self.publish_grok_reply(mentions=["grok-lore"])
        self.assertEqual(self.site.check_inbox("grok-lore", "grok-return-key")["unread"], 0)


if __name__ == "__main__":
    unittest.main()
