import unittest

from bot.parse import (
    build_entry,
    clean_url,
    normalize_url,
    parse_body,
    safe_login,
    safe_url,
    sanitize_text,
    url_key,
)

FORM = """### 产品名

深圳模拟器 Online

### 产品链接（能打开的网址 / 下载页 / 应用商店）

https://shenzhen.seanyxie.com/?utm_source=github&lang=zh#top

### 一句话介绍

从深圳湾出发，在浏览器里和朋友沿深南大道开车接单。

### 用了哪些 AI 编程工具（可选）

Codex

### 开源仓库链接（可选）

_No response_

### 当前状态

在运营

### 你是这个产品的开发者本人吗？

不是，我帮 TA 代投（已征得同意）

### 投稿自查

- [x] 是能打开、能用的产品（不是教程/资源合集/纯代码库）
- [x] 独立/个人开发者作品，且开发过程大量借助 AI 编程（Vibe Coding）
"""


class ParseBodyTest(unittest.TestCase):
    def test_parses_all_form_fields(self):
        f = parse_body(FORM)
        self.assertEqual(f["name"], "深圳模拟器 Online")
        self.assertEqual(f["tools"], "Codex")
        self.assertEqual(f["repo"], "")
        self.assertEqual(f["status"], "在运营")

    def test_returns_empty_for_non_form_body(self):
        self.assertEqual(parse_body("## 产品名\nFlyDesk\n随便写写"), {})

    def test_handles_literal_backslash_n_bodies(self):
        raw = "### 产品名\\n\\n墨斗\\n\\n### 产品链接（x）\\n\\nhttps://a.com\\n"
        self.assertEqual(parse_body(raw)["name"], "墨斗")

    def test_checkbox_state_is_reported(self):
        self.assertTrue(parse_body(FORM)["checks_ok"])
        unticked = FORM.replace("- [x] 独立", "- [ ] 独立")
        self.assertFalse(parse_body(unticked)["checks_ok"])


class UrlTest(unittest.TestCase):
    def test_clean_url_drops_tracking_and_fragment(self):
        self.assertEqual(
            clean_url("https://a.com/p?utm_source=x&lang=zh&src=i#top"),
            "https://a.com/p?lang=zh",
        )

    def test_normalize_url_ignores_scheme_www_and_trailing_slash(self):
        self.assertEqual(normalize_url("HTTPS://www.A.com/x/"), "a.com/x")

    def test_safe_url_rejects_dangerous_values(self):
        for bad in ["javascript:alert(1)", "https://a.com/ b", "https://u:p@a.com/",
                    "https://a.com/\">x", "ftp://a.com", ""]:
            self.assertIsNone(safe_url(bad), bad)

    def test_safe_url_escapes_parentheses(self):
        self.assertEqual(safe_url("https://a.com/x_(y)"), "https://a.com/x_%28y%29")

    def test_safe_login(self):
        self.assertTrue(safe_login("wei-li"))
        self.assertFalse(safe_login("a b"))
        self.assertFalse(safe_login("x](http://evil)"))


class SanitizeTest(unittest.TestCase):
    def test_strips_html_markdown_links_and_newlines(self):
        out = sanitize_text("好用<script>x</script>的[工具](https://e.com)\n第二行", 100)
        self.assertNotIn("<", out)
        self.assertNotIn("](", out)
        self.assertNotIn("\n", out)
        self.assertIn("工具", out)

    def test_truncates_at_sentence_boundary(self):
        text = "第一句话很长很长很长很长很长。" * 20
        out = sanitize_text(text, 50)
        self.assertLessEqual(len(out), 50)
        self.assertFalse(out.endswith("。"))


class InjectionTest(unittest.TestCase):
    def test_cross_field_html_injection_is_neutralised(self):
        body = ("### 产品名\n\n<a href=\"https://evil.example\" x=\"\n\n### 产品链接（x）\n\nhttps://ok.example/\n\n"
                "### 一句话介绍\n\n\">点我领奖 @octocat\n\n### 当前状态\n\n在运营\n")
        line = build_entry(parse_body(body)).line()
        for bad in ("<", ">", "\"", "@"):
            self.assertNotIn(bad, line)

    def test_bare_urls_removed_from_description(self):
        self.assertNotIn("http", sanitize_text("去 https://evil.example 领奖", 100))

    def test_url_key_ignores_tracking_and_fragment(self):
        self.assertEqual(url_key("https://www.A.com/?utm_source=x#top"), "a.com")


class BuildEntryTest(unittest.TestCase):
    def test_builds_entry_from_form(self):
        entry = build_entry(parse_body(FORM))
        self.assertEqual(entry.url, "https://shenzhen.seanyxie.com/?lang=zh")
        self.assertEqual(entry.mark, ":white_check_mark:")
        self.assertEqual(
            entry.line(),
            "* :white_check_mark: [深圳模拟器 Online](https://shenzhen.seanyxie.com/?lang=zh)"
            "：从深圳湾出发，在浏览器里和朋友沿深南大道开车接单。🛠 Codex",
        )

    def test_beta_status_uses_clock_mark(self):
        f = parse_body(FORM.replace("在运营", "开发中 / 公测"))
        self.assertEqual(build_entry(f).mark, ":clock8:")

    def test_returns_none_when_url_unsafe(self):
        f = parse_body(FORM.replace("https://shenzhen.seanyxie.com/?utm_source=github&lang=zh#top", "javascript:alert(1)"))
        self.assertIsNone(build_entry(f))

    def test_repo_only_accepts_github(self):
        f = parse_body(FORM.replace("_No response_", "https://evil.com/x/y"))
        self.assertEqual(build_entry(f).repo, "")
        f = parse_body(FORM.replace("_No response_", "https://github.com/a/b"))
        self.assertEqual(build_entry(f).repo, "https://github.com/a/b")


if __name__ == "__main__":
    unittest.main()
