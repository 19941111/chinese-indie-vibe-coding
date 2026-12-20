import unittest

from bot.judge import Verdict
from datetime import datetime, timezone
from unittest import mock

from bot.decide import Decision
from bot.github_api import GhError
from bot.parse import Entry
from bot.messages import MARKER_PREFIX, body_hash
from bot.run import (MAX_AUTO_ACCEPT, Evaluation, OpenedPr, apply_non_accept, evaluate_all,
                     evaluate_issue, has_pending_work, is_submission, pr_body, publish_accepted, resolve_grace,
                     settle_open_bot_prs)
from bot.web import FetchResult, fetch

FORM = """### 产品名

字剪

### 产品链接（能打开的网址 / 下载页 / 应用商店）

https://wordcut.example.com/

### 一句话介绍

录播客时一句话说了三遍，在文稿里挑出想保留的那一遍。

### 用了哪些 AI 编程工具（可选）

Codex

### 开源仓库链接（可选）

_No response_

### 当前状态

在运营

### 你是这个产品的开发者本人吗？

是，我本人做的

### 投稿自查

- [x] 是能打开、能用的产品（不是教程/资源合集/纯代码库）
- [x] 独立/个人开发者作品，且开发过程大量借助 AI 编程（Vibe Coding）
"""
OK_FETCH = FetchResult(True, 200, "页面文字", "")
GOOD_VERDICT = Verdict("yes", "none", "yes", "none", "high")


def issue(body=FORM, number=7, login="alice", created="2026-12-01T10:00:00Z"):
    return {"number": number, "title": "投稿: 字剪", "body": body, "author": {"login": login},
            "createdAt": created, "labels": [], "comments": []}


class EvaluateIssueTest(unittest.TestCase):
    def run_eval(self, it, fetch=OK_FETCH, verdict=GOOD_VERDICT, known=None):
        calls = {"judge": 0}

        def fake_judge(fields, page):
            calls["judge"] += 1
            return verdict

        result = evaluate_issue(it, known or {}, lambda url: fetch, fake_judge)
        return result, calls

    def test_accepts_good_submission_and_builds_entry(self):
        result, _ = self.run_eval(issue())
        self.assertEqual(result.decision.kind, "accept")
        self.assertEqual(result.month, "2026-12")
        self.assertEqual(result.entry.name, "字剪")

    def test_non_form_needs_info_and_skips_judge(self):
        result, calls = self.run_eval(issue(body="随便写"))
        self.assertEqual(result.decision.kind, "needs_info")
        self.assertEqual(calls["judge"], 0)

    def test_unreachable_link_needs_info(self):
        result, calls = self.run_eval(issue(), fetch=FetchResult(False, None, "", "URLError"))
        self.assertEqual(result.decision.codes, ("link_unreachable",))
        self.assertEqual(calls["judge"], 0)

    def test_duplicate_in_readme_is_rejected(self):
        result, _ = self.run_eval(issue(), known={"wordcut.example.com": "README"})
        self.assertEqual(result.decision.codes, ("duplicate",))

    def test_judge_failure_means_retry_later(self):
        result, _ = self.run_eval(issue(), verdict=None)
        self.assertEqual(result.decision.kind, "retry")

    def test_unsafe_author_login_goes_to_manual(self):
        result, _ = self.run_eval(issue(login="a](http://evil)"))
        self.assertEqual(result.decision.kind, "manual")

    def test_bot_accounts_use_issue_author_for_attribution(self):
        result, _ = self.run_eval(issue(login="Waynejoker-bot"))
        self.assertEqual(result.login, "Waynejoker-bot")


NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)
YOUNG, OLD = "2026-12-19T00:00:00Z", "2026-12-10T00:00:00Z"


def ev(kind, codes=()):
    return Evaluation(1, "u", "2026-12", "", Decision(kind, codes), None)


class GraceTest(unittest.TestCase):
    def test_recent_retry_stays_retry(self):
        self.assertEqual(resolve_grace(ev("retry"), YOUNG, NOW).decision.kind, "retry")

    def test_old_retry_escalates_to_manual(self):
        self.assertEqual(resolve_grace(ev("retry"), OLD, NOW).decision.kind, "manual")

    def test_recent_link_failure_is_silently_retried(self):
        out = resolve_grace(ev("needs_info", ("link_unreachable",)), YOUNG, NOW)
        self.assertEqual(out.decision.kind, "retry")

    def test_old_link_failure_is_reported(self):
        out = resolve_grace(ev("needs_info", ("link_unreachable",)), OLD, NOW)
        self.assertEqual(out.decision.kind, "needs_info")

    def test_other_decisions_untouched(self):
        e = ev("needs_info", ("url",))
        self.assertIs(resolve_grace(e, YOUNG, NOW), e)


class IsSubmissionTest(unittest.TestCase):
    def test_title_label_or_form_body_counts(self):
        self.assertTrue(is_submission({"title": "投稿: X", "labels": [], "body": ""}))
        self.assertTrue(is_submission({"title": "收录咨询：Y", "labels": [], "body": ""}))
        self.assertTrue(is_submission({"title": "hi", "labels": [{"name": "投稿"}], "body": ""}))
        self.assertTrue(is_submission({"title": "hi", "labels": [], "body": FORM}))

    def test_ordinary_issues_are_ignored(self):
        self.assertFalse(is_submission({"title": "README 有错别字", "labels": [{"name": "bug"}], "body": "typo"}))


class EvaluateAllTest(unittest.TestCase):
    def run_all(self, issues, fetch_fn, clock=lambda: 0.0, deadline=1200):
        return evaluate_all(issues, "", fetch_fn=fetch_fn, judge_fn=lambda f, p: GOOD_VERDICT,
                            clock=clock, deadline_seconds=deadline)

    def test_one_crashing_issue_does_not_stop_the_rest(self):
        def fetch_fn(url):
            if "bad" in url:
                raise ValueError("boom")
            return OK_FETCH
        bad = issue(body=FORM.replace("wordcut.example.com", "bad.example.com"), number=1)
        good = issue(body=FORM.replace("wordcut.example.com", "good.example.com"), number=2)
        report = self.run_all([bad, good], fetch_fn)
        self.assertEqual([e.number for e in report.results], [2])
        self.assertEqual([n for n, _ in report.errors], [1])

    def test_non_submission_issues_are_skipped(self):
        other = {**issue(body="只是个 bug 报告"), "title": "页面打不开", "labels": []}
        self.assertEqual(self.run_all([other], lambda u: OK_FETCH).results, [])

    def test_deadline_defers_remaining_issues(self):
        ticks = iter([0, 0, 5000, 5000, 5000])
        issues = [issue(body=FORM.replace("wordcut.example.com", f"s{n}.example.com"), number=n) for n in (1, 2)]
        report = self.run_all(issues, lambda u: OK_FETCH, clock=lambda: next(ticks))
        self.assertEqual(report.deferred, 1)

    def test_same_batch_duplicate_url_is_rejected_after_first_accept(self):
        report = self.run_all([issue(number=1), issue(number=2)], lambda u: OK_FETCH)
        self.assertEqual([e.decision.kind for e in report.results], ["accept", "reject"])

    def test_unaccepted_issue_does_not_block_a_later_one_with_same_url(self):
        broken = issue(body=FORM.replace("在运营", ""), number=1)  # 缺状态 → needs_info
        report = self.run_all([broken, issue(number=2)], lambda u: OK_FETCH)
        self.assertEqual([e.decision.kind for e in report.results], ["needs_info", "accept"])


class FakeGh:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *a: self.calls.append((name, *a))


class ApplyTest(unittest.TestCase):
    def test_reject_labels_then_closes_then_comments(self):
        gh = FakeGh()
        apply_non_accept(gh, Evaluation(5, "u", "2026-12", "b", Decision("reject", ("duplicate",)), None), set())
        self.assertEqual([c[0] for c in gh.calls], ["add_label", "close_not_planned", "comment"])

    def test_stale_labels_are_removed(self):
        gh = FakeGh()
        apply_non_accept(gh, Evaluation(5, "u", "2026-12", "b", Decision("manual", ()), None), {"待补充"})
        self.assertIn(("remove_label", 5, "待补充"), gh.calls)

    def test_pr_body_contains_only_issue_numbers(self):
        entry = Entry("Foo closes #1 @octocat", "https://a.com", "d", "", "", ":white_check_mark:")
        body = pr_body([Evaluation(7, "u", "2026-12", "", Decision("accept", ()), entry)])
        self.assertIn("Closes #7", body)
        self.assertNotIn("octocat", body)
        self.assertNotIn("#1", body)


class ScriptedGh:
    """记录调用，并可让指定方法抛 GhError。"""

    def __init__(self, open_prs=(), fail=(), closing=None):
        self.calls, self.open_prs, self.fail = [], list(open_prs), set(fail)
        self.closing = closing or {}

    def open_bot_prs(self):
        return self.open_prs

    def pr_closing_issues(self, number):
        return self.closing.get(number, [])

    def __getattr__(self, name):
        def call(*args):
            self.calls.append((name, *args))
            if name in self.fail:
                raise GhError(f"{name} 失败")
        return call


def accepted_eval(n):
    entry = Entry(f"P{n}", f"https://p{n}.example.com", "d", "", "", ":white_check_mark:")
    return Evaluation(n, f"u{n}", "2026-12", "b", Decision("accept", ()), entry)


class SettleOpenPrsTest(unittest.TestCase):
    def test_merges_leftover_bot_pr(self):
        gh, errors = ScriptedGh(open_prs=[{"number": 5, "headRefName": "bot/x"}]), []
        merged = settle_open_bot_prs(gh, errors)
        self.assertEqual(merged, 1)
        self.assertIn(("merge_pr", 5), gh.calls)
        self.assertEqual(errors, [])

    def test_failed_merge_closes_the_pr_so_it_cannot_block_future_runs(self):
        gh, errors = ScriptedGh(open_prs=[{"number": 5, "headRefName": "bot/x"}], fail={"merge_pr"}), []
        merged = settle_open_bot_prs(gh, errors)
        self.assertEqual(merged, 0)
        self.assertIn(("close_pr", 5), gh.calls)
        self.assertEqual([n for n, _ in errors], [5])

    def test_merged_leftover_pr_closes_its_linked_issues(self):
        gh = ScriptedGh(open_prs=[{"number": 5, "headRefName": "bot/x"}], closing={5: [76, 77]})
        settle_open_bot_prs(gh, [])
        self.assertIn(("close_completed", 76), gh.calls)
        self.assertIn(("close_completed", 77), gh.calls)
        self.assertIn(("remove_label", 76, "待合并"), gh.calls)

    def test_failed_merge_does_not_close_any_issue(self):
        gh = ScriptedGh(open_prs=[{"number": 5, "headRefName": "bot/x"}], fail={"merge_pr"}, closing={5: [76]})
        settle_open_bot_prs(gh, [])
        self.assertNotIn("close_completed", [c[0] for c in gh.calls])

    def test_nothing_to_do_without_open_prs(self):
        self.assertEqual(settle_open_bot_prs(ScriptedGh(), []), 0)


class PublishAcceptedTest(unittest.TestCase):
    def publish(self, accepted, gh, open_pr):
        errors = []
        labels = {e.number: set() for e in accepted}
        url = publish_accepted(gh, accepted, labels, "README.md", errors, open_pr=open_pr)
        return url, errors

    def test_merges_the_pr_then_comments_on_each_issue(self):
        gh = ScriptedGh()
        url, errors = self.publish([accepted_eval(1), accepted_eval(2)], gh,
                                   lambda g, acc, path: OpenedPr(9, "https://x/pull/9", "bot/b"))
        self.assertEqual(url, "https://x/pull/9")
        names = [c[0] for c in gh.calls]
        self.assertLess(names.index("merge_pr"), names.index("comment"))
        self.assertEqual(names.count("comment"), 2)
        self.assertEqual(names.count("close_completed"), 2)
        self.assertLess(names.index("comment"), names.index("close_completed"))
        self.assertEqual(errors, [])

    def test_failed_merge_closes_pr_and_leaves_issues_untouched(self):
        gh = ScriptedGh(fail={"merge_pr"})
        url, errors = self.publish([accepted_eval(1)], gh,
                                   lambda g, acc, path: OpenedPr(9, "https://x/pull/9", "bot/b"))
        self.assertIsNone(url)
        self.assertIn(("close_pr", 9), gh.calls)
        self.assertNotIn("comment", [c[0] for c in gh.calls])
        self.assertTrue(errors)

    def test_no_pr_opened_means_nothing_else_happens(self):
        gh = ScriptedGh()
        url, _ = self.publish([accepted_eval(1)], gh, lambda g, acc, path: None)
        self.assertIsNone(url)
        self.assertEqual(gh.calls, [])

    def test_auto_accept_is_capped_per_run(self):
        seen = {}

        def open_pr(g, acc, path):
            seen["count"] = len(acc)
            return OpenedPr(9, "https://x/pull/9", "bot/b")

        self.publish([accepted_eval(n) for n in range(1, MAX_AUTO_ACCEPT + 6)], ScriptedGh(), open_pr)
        self.assertEqual(seen["count"], MAX_AUTO_ACCEPT)


def bot_reply(body, created="2026-12-01T00:00:00Z", login="github-actions"):
    return {"body": f"x\n{MARKER_PREFIX}{body_hash(body)} -->", "createdAt": created, "author": {"login": login}}


class HasPendingWorkTest(unittest.TestCase):
    def work(self, issues, open_prs=False):
        return has_pending_work(issues, ("github-actions", "DevEloLin"), pending_pr_open=open_prs,
                                open_bot_pr=open_prs)

    def test_no_issues_means_no_work(self):
        self.assertFalse(self.work([]))

    def test_new_submission_means_work(self):
        self.assertTrue(self.work([issue()]))

    def test_already_answered_unchanged_submission_means_no_work(self):
        answered = {**issue(), "labels": [{"name": "待补充"}], "comments": [bot_reply(FORM)]}
        self.assertFalse(self.work([answered]))

    def test_edited_submission_means_work(self):
        edited = {**issue(body=FORM + "\n补充"), "labels": [{"name": "待补充"}], "comments": [bot_reply(FORM)]}
        self.assertTrue(self.work([edited]))

    def test_author_reply_after_bot_comment_means_work(self):
        reply = {"body": "补充了", "createdAt": "2026-12-02T00:00:00Z", "author": {"login": "alice"}}
        it = {**issue(), "labels": [{"name": "待补充"}], "comments": [bot_reply(FORM), reply]}
        self.assertTrue(self.work([it]))

    def test_ordinary_issues_never_mean_work(self):
        other = {**issue(body="只是 bug"), "title": "页面打不开", "labels": []}
        self.assertFalse(self.work([other]))

    def test_leftover_bot_pr_means_work(self):
        self.assertTrue(self.work([], open_prs=True))


class FetchRetryTest(unittest.TestCase):
    def test_retries_then_succeeds(self):
        results = [FetchResult(False, None, "", "TimeoutError"), FetchResult(True, 200, "ok", "")]
        with mock.patch("bot.web._fetch_once", side_effect=results) as once:
            self.assertTrue(fetch("https://a.com", attempts=3, sleep=lambda s: None).ok)
            self.assertEqual(once.call_count, 2)

    def test_gives_up_after_attempts(self):
        bad = FetchResult(False, None, "", "TimeoutError")
        with mock.patch("bot.web._fetch_once", return_value=bad) as once:
            self.assertFalse(fetch("https://a.com", attempts=3, sleep=lambda s: None).ok)
            self.assertEqual(once.call_count, 3)

    def test_does_not_retry_blocked_internal_address(self):
        blocked = FetchResult(False, None, "", "内网或无效地址，已跳过")
        with mock.patch("bot.web._fetch_once", return_value=blocked) as once:
            fetch("http://10.0.0.1", attempts=3, sleep=lambda s: None)
            self.assertEqual(once.call_count, 1)


if __name__ == "__main__":
    unittest.main()
