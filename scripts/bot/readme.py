"""把通过审核的条目写入 README 时间线（纯函数：返回新文本，不改入参）。"""
import re
from collections import OrderedDict
from typing import Iterable, Tuple

from .parse import Entry

TIMELINE_HEADING = "## 🕒 作品清单 · 时间线"
MONTH_HEADING = re.compile(r"^### (\d{4}) 年 (\d{1,2}) 月[ \t]*$", re.M)
TIMELINE_END = re.compile(r"^(?:<sub>|<br/>)", re.M)

Item = Tuple[str, str, Entry]  # (作者登录名, "YYYY-MM", 条目)


def _month_key(year: str, month: str) -> str:
    return f"{int(year):04d}-{int(month):02d}"


def _author_header(login: str) -> str:
    return f"**[{login}](https://github.com/{login})**"


def _group(items: Iterable[Item]) -> "OrderedDict[str, OrderedDict[str, list]]":
    months: "OrderedDict[str, OrderedDict[str, list]]" = OrderedDict()
    for login, month, entry in items:
        months.setdefault(month, OrderedDict()).setdefault(login, []).append(entry.line())
    return months


def _author_blocks(authors: "OrderedDict[str, list]") -> str:
    return "".join(f"{_author_header(login)}\n\n" + "\n".join(lines) + "\n\n"
                   for login, lines in authors.items())


def _add_to_existing_month(block: str, authors: "OrderedDict[str, list]") -> str:
    """block 是某个月份标题之后、下一个标题之前的文本。"""
    for login, lines in reversed(list(authors.items())):
        found = re.search(re.escape(_author_header(login) + "\n\n"), block, re.I)
        if found:
            at = found.end()
            block = block[:at] + "\n".join(lines) + "\n" + block[at:]
        else:
            block = "\n\n" + _author_blocks(OrderedDict([(login, lines)])) + block.lstrip("\n")
    return block


def _insert_month(region: str, key: str, authors: "OrderedDict[str, list]") -> str:
    headings = [(_month_key(m.group(1), m.group(2)), m.start(), m.end())
                for m in MONTH_HEADING.finditer(region)]
    for idx, (existing, _start, end) in enumerate(headings):
        if existing == key:
            next_start = headings[idx + 1][1] if idx + 1 < len(headings) else len(region)
            block = _add_to_existing_month(region[end:next_start], authors)
            return region[:end] + block + region[next_start:]
    year, month = key.split("-")
    section = f"### {year} 年 {int(month)} 月\n\n" + _author_blocks(authors)
    for existing, start, _end in headings:
        if existing < key:
            return region[:start] + section + region[start:]
    return region.rstrip("\n") + "\n\n" + section


def insert_entries(readme: str, items: Iterable[Item]) -> str:
    grouped = _group(items)
    if not grouped:
        return readme
    start = readme.find(TIMELINE_HEADING)
    if start < 0:
        raise ValueError("README 中找不到「作品清单 · 时间线」标题")
    tail_match = TIMELINE_END.search(readme, start)
    end = tail_match.start() if tail_match else len(readme)
    region = readme[start:end]
    for key in grouped:
        region = _insert_month(region, key, grouped[key])
    return readme[:start] + region + readme[end:]
