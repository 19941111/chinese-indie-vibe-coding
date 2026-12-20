import unittest

from bot.parse import Entry
from bot.readme import insert_entries

README = """# 标题

## 🕒 作品清单 · 时间线

> 社区投稿，**最新在上**。

### 2026 年 7 月

**[EloLin](https://github.com/DevEloLin)**

* :white_check_mark: [A](https://a.com)：旧条目

<sub>👆 首批为示例</sub>

<br/>

## 后面的章节
"""


def entry(name: str) -> Entry:
    return Entry(name=name, url=f"https://{name.lower()}.com", desc="介绍", tools="", repo="", mark=":white_check_mark:")


class InsertEntriesTest(unittest.TestCase):
    def test_new_month_goes_above_older_months(self):
        out = insert_entries(README, [("alice", "2026-09", entry("B"))])
        self.assertLess(out.index("### 2026 年 9 月"), out.index("### 2026 年 7 月"))
        self.assertIn("**[alice](https://github.com/alice)**\n\n* :white_check_mark: [B](https://b.com)：介绍", out)

    def test_months_stay_in_descending_order(self):
        out = insert_entries(README, [("a", "2026-11", entry("N")), ("b", "2026-09", entry("S"))])
        idx = [out.index(f"### 2026 年 {m} 月") for m in (11, 9, 7)]
        self.assertEqual(idx, sorted(idx))

    def test_existing_month_new_author_goes_on_top(self):
        out = insert_entries(README, [("bob", "2026-07", entry("C"))])
        self.assertLess(out.index("[bob]"), out.index("[EloLin]"))
        self.assertEqual(out.count("### 2026 年 7 月"), 1)

    def test_existing_author_entry_goes_on_top_of_their_list(self):
        out = insert_entries(README, [("DevEloLin", "2026-07", entry("D"))])
        self.assertEqual(out.count("**[DevEloLin]"), 1)

    def test_same_author_two_entries_share_one_block(self):
        out = insert_entries(README, [("zed", "2026-10", entry("E")), ("zed", "2026-10", entry("F"))])
        self.assertEqual(out.count("**[zed](https://github.com/zed)**"), 1)
        self.assertIn("[E]", out)
        self.assertIn("[F]", out)

    def test_new_author_in_existing_month_is_separated_by_blank_line(self):
        out = insert_entries(README, [("bob", "2026-07", entry("C"))])
        self.assertIn("### 2026 年 7 月\n\n**[bob]", out)

    def test_author_login_match_is_case_insensitive(self):
        out = insert_entries(README, [("develolin", "2026-07", entry("D"))])
        self.assertEqual(out.lower().count("**[develolin]"), 1)

    def test_footer_and_following_sections_untouched(self):
        out = insert_entries(README, [("alice", "2026-09", entry("B"))])
        self.assertTrue(out.endswith("<sub>👆 首批为示例</sub>\n\n<br/>\n\n## 后面的章节\n"))

    def test_no_items_returns_same_text(self):
        self.assertEqual(insert_entries(README, []), README)

    def test_missing_timeline_heading_raises(self):
        with self.assertRaises(ValueError):
            insert_entries("# 没有时间线\n", [("a", "2026-09", entry("B"))])


if __name__ == "__main__":
    unittest.main()
