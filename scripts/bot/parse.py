"""解析投稿 Issue 表单，并把外部输入清洗成可以安全写进 README 的条目。"""
import re
import urllib.parse
from dataclasses import dataclass
from typing import Optional

NO_RESPONSE = "_No response_"
MAX_DESC = 110
MAX_NAME = 40
MAX_TOOLS = 30
FIELD_LABELS = {
    "产品名": "name",
    "产品链接": "url",
    "一句话介绍": "desc",
    "用了哪些 AI 编程工具": "tools",
    "开源仓库链接": "repo",
    "当前状态": "status",
    "你是这个产品的开发者本人吗": "is_author",
    "投稿自查": "checks",
}
TRACKING_PARAM = re.compile(r"^(utm_|src$|via$|from$|ref$)", re.I)
URL_IN_TEXT = re.compile(r"https?://[^\s)>\]）】]+")
SAFE_URL = re.compile(r"^https?://[^\s<>\"'`\\]+$")
SAFE_LOGIN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
GITHUB_REPO = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
HTML_TAG = re.compile(r"<[^>]*>")
MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
BARE_URL = re.compile(r"https?://\S+")
# 字段之间会被拼成同一行，单个字段里残留的 < > " @ 可能跨字段组成 HTML 或 @提及，统一丢弃
UNSAFE_CHARS = re.compile(r'[<>"@`\[\]]')
SENTENCE_END = "。；"


@dataclass(frozen=True)
class Entry:
    name: str
    url: str
    desc: str
    tools: str
    repo: str
    mark: str

    def line(self) -> str:
        text = f"* {self.mark} [{self.name}]({self.url})：{self.desc}"
        if self.tools:
            text += f"。🛠 {self.tools}"
        if self.repo:
            text += f" · [仓库]({self.repo})"
        return text


def parse_body(body: Optional[str]) -> dict:
    """解析表单字段；不是表单格式时返回空字典。"""
    text = body or ""
    if "\n" not in text and "\\n" in text:
        text = text.replace("\\n", "\n")
    parts = re.split(r"^### ", text, flags=re.M)
    fields = {}
    for part in parts[1:]:
        head, _, rest = part.partition("\n")
        for label, key in FIELD_LABELS.items():
            if head.startswith(label):
                value = rest.strip()
                fields[key] = "" if value == NO_RESPONSE else value
    if fields:
        fields["checks_ok"] = bool(fields.get("checks")) and "- [ ]" not in fields["checks"]
    return fields


def first_url(text: str) -> str:
    match = URL_IN_TEXT.search(text or "")
    return match.group(0) if match else ""


def clean_url(url: str) -> str:
    parts = urllib.parse.urlsplit(url.strip())
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
             if not TRACKING_PARAM.match(k)]
    return urllib.parse.urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(query), ""))


def normalize_url(url: str) -> str:
    value = url.strip().lower()
    value = re.sub(r"^https?://", "", value)
    value = re.sub(r"^www\.", "", value)
    return re.sub(r"/+$", "", value)


def url_key(url: str) -> str:
    """去重用的键：去掉追踪参数、片段、协议、www 和末尾斜杠。"""
    return normalize_url(clean_url(url))


def safe_url(url: str) -> Optional[str]:
    """只放行 http(s) 链接，拒绝带空白、引号、用户信息的值；括号转义以免破坏 Markdown。"""
    if not url or not SAFE_URL.match(url):
        return None
    if "@" in urllib.parse.urlsplit(url).netloc:
        return None
    return url.replace("(", "%28").replace(")", "%29")


def safe_login(login: str) -> bool:
    return bool(SAFE_LOGIN.match(login or ""))


def sanitize_text(text: str, max_len: int) -> str:
    """去掉 HTML 和 Markdown 链接、折叠空白，超长时在句末截断。"""
    value = HTML_TAG.sub("", text or "")
    value = MD_LINK.sub(r"\1", value)
    value = BARE_URL.sub("", value)
    value = UNSAFE_CHARS.sub("", value)
    value = re.sub(r"\s+", " ", value).strip()
    if len(value) <= max_len:
        return value.rstrip("。")
    cut = value[:max_len]
    idx = max(cut.rfind(ch) for ch in SENTENCE_END)
    return (cut[:idx] if idx > 20 else cut).rstrip("，。； ")


def _first_segment(text: str, max_len: int) -> str:
    segment = re.split(r"[。，,;；\n]", (text or "").strip())[0]
    return sanitize_text(segment, max_len)


def build_entry(fields: dict) -> Optional[Entry]:
    """由表单字段生成 README 条目；字段缺失或链接不安全时返回 None。"""
    url = safe_url(clean_url(first_url(fields.get("url", "")))) if first_url(fields.get("url", "")) else None
    name = sanitize_text(re.sub(r"\s*[（(].*$", "", fields.get("name", "")), MAX_NAME)
    desc = sanitize_text(re.split(r"\n\s*\n", fields.get("desc", "").strip())[0], MAX_DESC)
    if not (url and name and desc):
        return None
    repo_url = first_url(fields.get("repo", ""))
    repo = repo_url if GITHUB_REPO.match(repo_url) else ""
    mark = ":clock8:" if fields.get("status", "").startswith("开发中") else ":white_check_mark:"
    return Entry(name=name, url=url, desc=desc,
                 tools=_first_segment(fields.get("tools", ""), MAX_TOOLS), repo=repo, mark=mark)
