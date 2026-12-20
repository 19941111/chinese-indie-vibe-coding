import unittest

from bot.messages import MARKER_PREFIX, body_hash, build_comment, stored_hash
from bot.rules import check_fields, find_duplicate, has_sensitive_hint, known_urls, should_evaluate

GOOD = {"name": "A", "url": "https://a.com", "desc": "介绍", "status": "在运营", "checks_ok": True}


class CheckFieldsTest(unittest.TestCase):
    def test_complete_form_has_no_missing(self):
        self.assertEqual(check_fields(GOOD), ())

    def test_non_form_body_reports_form(self):
        self.assertEqual(check_fields({}), ("form",))

    def test_reports_each_empty_required_field(self):
        self.assertEqual(check_fields({**GOOD, "url": "", "desc": ""}), ("url", "desc"))

    def test_url_field_without_real_url_is_missing(self):
        self.assertEqual(check_fields({**GOOD, "url": "见简介"}), ("url",))

    def test_unticked_checks_reported(self):
        self.assertEqual(check_fields({**GOOD, "checks_ok": False}), ("checks",))


class DuplicateTest(unittest.TestCase):
    def test_known_urls_extracts_entry_links_only(self):
        urls = known_urls("* :white_check_mark: [A](https://www.A.com/)：x\n* :clock8: [B](https://b.com/p)：y\n"
                          "[仓库](https://github.com/a/b) 页脚 [x](https://c.com)")
        self.assertEqual(urls, {"a.com": "README", "b.com/p": "README"})

    def test_finds_duplicate_in_readme(self):
        self.assertEqual(find_duplicate("https://A.com/", {"a.com": "README"}), "README")

    def test_duplicate_detection_ignores_tracking_params(self):
        self.assertEqual(find_duplicate("https://a.com/?utm_source=x#t", {"a.com": "README"}), "README")

    def test_no_duplicate_returns_none(self):
        self.assertIsNone(find_duplicate("https://c.com", {"a.com": "README"}))


class SensitiveTest(unittest.TestCase):
    def test_flags_piracy_and_credential_keywords(self):
        self.assertTrue(has_sensitive_hint({"name": "x", "desc": "免费在线观看动漫"}))
        self.assertTrue(has_sensitive_hint({"name": "x", "desc": "把会话凭据转成 Cookie"}))

    def test_flags_keywords_in_tools_and_page_text(self):
        self.assertTrue(has_sensitive_hint({"name": "x", "desc": "y", "tools": "破解版"}))
        self.assertTrue(has_sensitive_hint({"name": "x", "desc": "y"}, "这里提供盗版资源"))

    def test_cookie_banner_text_alone_is_not_flagged(self):
        self.assertFalse(has_sensitive_hint({"name": "x", "desc": "y"}, "We use cookie to improve"))

    def test_plain_submission_is_clean(self):
        self.assertFalse(has_sensitive_hint({"name": "字剪", "desc": "播客剪辑"}))


def issue(body="b", labels=(), comments=()):
    return {"body": body, "labels": [{"name": n} for n in labels], "comments": list(comments),
            "author": {"login": "u"}}


def bot_comment(body, created="2026-12-01T00:00:00Z"):
    return {"body": f"hi\n{MARKER_PREFIX}{body_hash(body)} -->", "createdAt": created,
            "author": {"login": "github-actions"}}


class ShouldEvaluateTest(unittest.TestCase):
    def test_new_issue_is_evaluated(self):
        self.assertTrue(should_evaluate(issue()))

    def test_pending_merge_is_skipped(self):
        self.assertFalse(should_evaluate(issue(labels=["待合并"])))

    def test_unchanged_after_bot_comment_is_skipped(self):
        self.assertFalse(should_evaluate(issue("b", ["待补充"], [bot_comment("b")])))

    def test_edited_body_triggers_reevaluation(self):
        self.assertTrue(should_evaluate(issue("b2", ["待补充"], [bot_comment("b")])))

    def test_author_reply_after_bot_comment_triggers_reevaluation(self):
        reply = {"body": "补充了", "createdAt": "2026-12-02T00:00:00Z", "author": {"login": "u"}}
        self.assertTrue(should_evaluate(issue("b", ["待补充"], [bot_comment("b"), reply])))

    def test_forged_marker_from_untrusted_user_is_ignored(self):
        forged = {**bot_comment("b"), "author": {"login": "mallory"}}
        self.assertTrue(should_evaluate(issue("b", [], [forged])))

    def test_pending_merge_is_reevaluated_once_the_pr_is_gone(self):
        self.assertTrue(should_evaluate(issue("b", ["待合并"], [bot_comment("b")]), pending_pr_open=False))

    def test_author_reply_does_not_reopen_manual_review(self):
        reply = {"body": "补充了", "createdAt": "2026-12-02T00:00:00Z", "author": {"login": "u"}}
        self.assertFalse(should_evaluate(issue("b", ["需人工"], [bot_comment("b"), reply])))


class MessagesTest(unittest.TestCase):
    def test_comment_embeds_hash_marker(self):
        text = build_comment("needs_info", ("url",), "正文")
        self.assertEqual(stored_hash(text), body_hash("正文"))

    def test_needs_info_lists_each_missing_item_and_criteria(self):
        text = build_comment("needs_info", ("url", "no_chinese_audience"), "x")
        self.assertIn("产品链接", text)
        self.assertIn("中文", text)
        self.assertIn("收录标准", text)

    def test_reject_mentions_excluded_type(self):
        self.assertIn("API", build_comment("reject", ("excluded:api_only",), "x"))

    def test_accept_comment_says_merged_not_pending(self):
        text = build_comment("accept", (), "x")
        self.assertIn("已收录", text)
        self.assertNotIn("将随下一个 PR", text)

    def test_unknown_code_falls_back_without_raising(self):
        self.assertIn("收录标准", build_comment("needs_info", ("zzz",), "x"))

    def test_comment_never_contains_model_free_text(self):
        # 评论只由固定模板和枚举码生成
        self.assertNotIn("ignore", build_comment("reject", ("excluded:template",), "x"))


if __name__ == "__main__":
    unittest.main()
