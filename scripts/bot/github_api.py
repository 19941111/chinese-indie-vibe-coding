"""对 gh CLI 的薄封装。所有写操作都集中在这里，方便 dry-run 时整体跳过。"""
import json
import subprocess
from typing import List

LABELS = {
    "投稿": ("5319e7", "投稿表单自动添加的标签"),
    "待补充": ("fbca04", "投稿信息不完整，等待投稿人补充"),
    "需人工": ("d93f0b", "机器人拿不准，等待维护者复核"),
    "待合并": ("0e8a16", "已通过审核，等待收录 PR 合并"),
    "已拒绝": ("b60205", "不符合收录标准"),
    "bot-accept": ("1d76db", "机器人生成的收录 PR"),
}
ISSUE_FIELDS = "number,title,author,body,labels,createdAt,comments"


class GhError(RuntimeError):
    pass


def _run(args: List[str], stdin: str = None) -> str:
    result = subprocess.run(["gh", *args], input=stdin, capture_output=True, text=True)
    if result.returncode != 0:
        raise GhError(f"gh {' '.join(args[:3])} 失败: {result.stderr.strip()[:200]}")
    return result.stdout


class GitHub:
    def __init__(self, repo: str):
        self.repo = repo

    def open_issues(self, limit: int = 300) -> list:
        out = _run(["issue", "list", "-R", self.repo, "--state", "open", "--limit", str(limit),
                    "--json", ISSUE_FIELDS])
        return json.loads(out)

    def ensure_labels(self) -> None:
        for name, (color, desc) in LABELS.items():
            _run(["label", "create", name, "-R", self.repo, "--color", color,
                  "--description", desc, "--force"])

    def comment(self, number: int, body: str) -> None:
        _run(["issue", "comment", str(number), "-R", self.repo, "--body-file", "-"], stdin=body)

    def add_label(self, number: int, label: str) -> None:
        _run(["issue", "edit", str(number), "-R", self.repo, "--add-label", label])

    def remove_label(self, number: int, label: str) -> None:
        _run(["issue", "edit", str(number), "-R", self.repo, "--remove-label", label])

    def close_not_planned(self, number: int) -> None:
        _run(["issue", "close", str(number), "-R", self.repo, "--reason", "not planned"])

    def open_bot_prs(self) -> List[dict]:
        out = _run(["pr", "list", "-R", self.repo, "--state", "open", "--label", "bot-accept",
                    "--json", "number,headRefName"])
        return json.loads(out)

    def has_open_bot_pr(self) -> bool:
        return bool(self.open_bot_prs())

    def close_completed(self, number: int) -> None:
        _run(["issue", "close", str(number), "-R", self.repo, "--reason", "completed"])

    def pr_closing_issues(self, number: int) -> List[int]:
        out = _run(["pr", "view", str(number), "-R", self.repo, "--json", "closingIssuesReferences"])
        return [ref["number"] for ref in json.loads(out)["closingIssuesReferences"]]

    def merge_pr(self, number: int) -> None:
        _run(["pr", "merge", str(number), "-R", self.repo, "--squash"])

    def close_pr(self, number: int) -> None:
        _run(["pr", "close", str(number), "-R", self.repo, "--delete-branch"])

    def delete_branch(self, branch: str) -> None:
        _run(["api", "-X", "DELETE", f"repos/{self.repo}/git/refs/heads/{branch}"])

    def create_pr(self, branch: str, title: str, body: str) -> str:
        return _run(["pr", "create", "-R", self.repo, "--head", branch, "--base", "main",
                     "--title", title, "--body-file", "-", "--label", "bot-accept"],
                    stdin=body).strip()
