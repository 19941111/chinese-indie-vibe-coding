"""确定性规则：必填字段、去重、敏感关键词，以及「是否需要重新评估」。"""
import re
from typing import Dict, Optional, Tuple

from .messages import stored_hash, body_hash
from .parse import first_url, url_key

REQUIRED_FIELDS = ("name", "url", "desc", "status")
SKIP_LABELS = ("待合并",)
ENTRY_LINK = re.compile(r"^\* :[a-z0-9_]+: \[[^\]]*\]\((https?://[^)]+)\)", re.M)
TRUSTED_COMMENTERS = ("github-actions", "github-actions[bot]")
SENSITIVE = re.compile(
    r"盗版|破解|免费在线观看|在线观看|免费观看|cookie|会话凭据|session[\s_-]?token|"
    r"博彩|赌博|赌场|成人|色情|porn|crack", re.I)
# 页面正文里的 cookie 多半是隐私横幅，只用强关键词
SENSITIVE_PAGE = re.compile(r"盗版|破解版|博彩|赌博|赌场|色情|porn", re.I)
FIELD_KEYS = ("name", "desc", "url", "tools", "repo")


def check_fields(fields: dict) -> Tuple[str, ...]:
    if not fields:
        return ("form",)
    missing = [key for key in REQUIRED_FIELDS if not fields.get(key)]
    if "url" not in missing and not first_url(fields["url"]):
        missing.append("url")
    if not fields.get("checks_ok"):
        missing.append("checks")
    return tuple(missing)


def known_urls(readme: str) -> Dict[str, str]:
    return {url_key(url): "README" for url in ENTRY_LINK.findall(readme)}


def find_duplicate(url: str, known: Dict[str, str]) -> Optional[str]:
    return known.get(url_key(url))


def has_sensitive_hint(fields: dict, page_text: str = "") -> bool:
    text = " ".join(str(fields.get(key, "")) for key in FIELD_KEYS)
    return bool(SENSITIVE.search(text) or SENSITIVE_PAGE.search(page_text or ""))


def _label_names(issue: dict) -> set:
    return {label["name"] for label in issue.get("labels", [])}


def should_evaluate(issue: dict, trusted: Tuple[str, ...] = TRUSTED_COMMENTERS,
                    pending_pr_open: bool = True) -> bool:
    """新投稿要评估；已回复过的，只有正文被修改、或作者回复后才重评（需人工的只看正文是否被修改）。

    只认可信账号发的标记评论，避免他人伪造标记让投稿永远不被审核。
    「待合并」只在对应 PR 仍开着时才跳过；PR 被关闭未合并后会重新进入审核。
    """
    labels = _label_names(issue)
    if labels & set(SKIP_LABELS):
        return not pending_pr_open  # PR 已被关闭却没合并：重新审核
    comments = issue.get("comments", [])
    bot_comments = [c for c in comments if stored_hash(c.get("body", "")) is not None
                    and c.get("author", {}).get("login") in trusted]
    if not bot_comments:
        return True
    last = bot_comments[-1]
    if stored_hash(last["body"]) != body_hash(issue.get("body", "")):
        return True
    if "需人工" in labels:
        return False
    author = issue.get("author", {}).get("login")
    return any(c.get("author", {}).get("login") == author and c["createdAt"] > last["createdAt"]
               for c in comments)
