from __future__ import annotations

import unittest

from farm.whitelist import TaskEntry, Whitelist, WhitelistError

from .helpers import DOUYIN_WHITELIST


class WhitelistTest(unittest.TestCase):
    def setUp(self):
        self.whitelist = Whitelist.load(DOUYIN_WHITELIST)

    def test_known_task_allowed(self):
        decision = self.whitelist.authorize("dy_watch_video")
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "ok")
        self.assertEqual(decision.task.name, "看视频赚钱")

    def test_task_outside_whitelist_rejected(self):
        decision = self.whitelist.authorize("dy_unknown_entry")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "not_in_whitelist")
        self.assertTrue(decision.is_unknown)
        self.assertIsNone(decision.task)

    def test_retired_task_rejected(self):
        self.whitelist.retire("dy_open_chest", "auto_retire")
        decision = self.whitelist.authorize("dy_open_chest")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "retired")
        self.assertNotIn("dy_open_chest", [t.id for t in self.whitelist.active_tasks()])

    def test_disabled_task_rejected(self):
        task = self.whitelist.get("dy_sign_in")
        assert task is not None
        task.enabled = False
        self.assertFalse(self.whitelist.authorize("dy_sign_in").allowed)

    def test_retire_unknown_task_raises(self):
        with self.assertRaises(WhitelistError):
            self.whitelist.retire("not_there", "x")

    def test_duplicate_ids_rejected(self):
        task = TaskEntry(
            id="dup",
            app="douyin",
            name="a",
            kind="sign_in",
            path=("首页",),
        )
        with self.assertRaises(WhitelistError):
            Whitelist("douyin", [task, task])

    def test_unknown_kind_rejected(self):
        with self.assertRaises(WhitelistError):
            TaskEntry.from_dict(
                "douyin",
                {"id": "x", "name": "x", "kind": "click_randomly", "path": ["首页"]},
            )

    def test_missing_path_rejected(self):
        with self.assertRaises(WhitelistError):
            TaskEntry.from_dict("douyin", {"id": "x", "name": "x", "kind": "sign_in"})

    def test_whitelist_has_no_auto_add_api(self):
        # 白名单只能人工维护；引擎不提供自动新增入口。
        self.assertFalse(hasattr(self.whitelist, "add"))
        self.assertFalse(hasattr(self.whitelist, "auto_add"))


if __name__ == "__main__":
    unittest.main()
