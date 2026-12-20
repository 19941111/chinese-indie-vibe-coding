"""每日审核入口：评估投稿 → 回复 / 标记 / 生成收录 PR。

用法:
  python -m bot.run [--dry-run] [--issues-file issues.json] [--readme README.md]
环境变量: GITHUB_REPOSITORY。AI 判断用 GitHub Copilot CLI（需已登录或有 GITHUB_TOKEN）；不可用时需要 AI 判断的投稿暂缓，不会自动收录。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Tuple

from . import github_api
from .decide import Decision, RuleResult, decide
from .judge import Verdict, judge
from .messages import build_comment
from .parse import Entry, build_entry, first_url, parse_body, safe_login, url_key
from .readme import insert_entries
from .rules import (TRUSTED_COMMENTERS, check_fields, find_duplicate, has_sensitive_hint,
                    known_urls, should_evaluate)
from .web import FetchResult, fetch

DEFAULT_REPO = "DevEloLin/chinese-indie-vibe-coding"
LABEL_FOR_KIND = {"needs_info": "待补充", "manual": "需人工", "reject": "已拒绝", "accept": "待合并"}
MANAGED_LABELS = {"待补充", "需人工", "待合并", "已拒绝"}
SUBMISSION_LABEL = "投稿"
SUBMISSION_TITLE = re.compile(r"投稿|收录")
VALIDATE_SCRIPT = os.path.join("scripts", "validate_list.py")
VALIDATE_TIMEOUT_SECONDS = 900
MAX_AUTO_ACCEPT = 10  # 全自动合并时的兜底：单次最多收录这么多，其余留到下一次
GRACE_DAYS = 3  # 新投稿的链接打不开 / AI 暂不可用时，先静默重试几天再处理
DEADLINE_SECONDS = 20 * 60  # 评估阶段总预算，超出的留到明天（job 上限 30 分钟）


@dataclass(frozen=True)
class Evaluation:
    number: int
    login: str
    month: str
    body: str
    decision: Decision
    entry: Optional[Entry]


@dataclass(frozen=True)
class OpenedPr:
    number: int
    url: str
    branch: str


@dataclass(frozen=True)
class Report:
    results: List[Evaluation] = field(default_factory=list)
    errors: List[Tuple[int, str]] = field(default_factory=list)
    deferred: int = 0


def is_submission(issue: dict) -> bool:
    """只处理投稿类 Issue，普通 bug / 讨论不碰。"""
    labels = {label["name"] for label in issue.get("labels", [])}
    return (SUBMISSION_LABEL in labels
            or bool(SUBMISSION_TITLE.search(issue.get("title", "")))
            or bool(parse_body(issue.get("body"))))


def has_pending_work(issues: List[dict], trusted: Tuple[str, ...], pending_pr_open: bool,
                     open_bot_pr: bool) -> bool:
    """预检：只看 GitHub 上的状态，不抓网页、不调用 AI。没有活就不必启动完整流程。"""
    if open_bot_pr:
        return True
    return any(is_submission(issue) and should_evaluate(issue, trusted, pending_pr_open)
               for issue in issues)


def _write_output(name: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        open(path, "a", encoding="utf-8").write(f"{name}={value}\n")


def _rule_result(fields: dict, url: str, fetched: Optional[FetchResult], known: Dict[str, str]) -> RuleResult:
    return RuleResult(
        missing=check_fields(fields),
        link_ok=bool(fetched and fetched.ok) if url else True,
        duplicate_of=find_duplicate(url, known) if url else None,
        sensitive_hint=has_sensitive_hint(fields, fetched.text if fetched else ""),
    )


def evaluate_issue(issue: dict, known: Dict[str, str],
                   fetch_fn: Callable[[str], FetchResult],
                   judge_fn: Callable[[dict, str], Optional[Verdict]]) -> Evaluation:
    fields = parse_body(issue.get("body"))
    url = first_url(fields.get("url", ""))
    fetched = fetch_fn(url) if url and not check_fields(fields) else None
    rules = _rule_result(fields, url, fetched, known)
    needs_judge = not (rules.missing or not rules.link_ok or rules.duplicate_of or rules.sensitive_hint)
    verdict = judge_fn(fields, fetched.text if fetched else "") if needs_judge else None
    decision = decide(rules, verdict)
    login = issue["author"]["login"]
    entry = build_entry(fields) if decision.kind == "accept" else None
    if decision.kind == "accept" and (entry is None or not safe_login(login)):
        decision, entry = Decision("manual", ()), None
    return Evaluation(issue["number"], login, issue["createdAt"][:7], issue.get("body") or "", decision, entry)


def resolve_grace(e: Evaluation, created_at: str, now: datetime) -> Evaluation:
    """新投稿遇到暂时性问题先静默重试；超过宽限期再通知 / 转人工。"""
    created = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    young = (now - created).days < GRACE_DAYS
    if e.decision.kind == "retry" and not young:
        return replace(e, decision=Decision("manual", ()))
    if e.decision.codes == ("link_unreachable",) and young:
        return replace(e, decision=Decision("retry", ("link_unreachable",)))
    return e


def evaluate_all(issues: List[dict], readme: str, *,
                 trusted: Tuple[str, ...] = TRUSTED_COMMENTERS, pending_pr_open: bool = True,
                 fetch_fn: Callable[[str], FetchResult] = fetch,
                 judge_fn: Optional[Callable] = None,
                 clock: Callable[[], float] = time.monotonic,
                 deadline_seconds: float = DEADLINE_SECONDS) -> Report:
    judge_fn = judge_fn or judge
    known = known_urls(readme)
    start = clock()
    results: List[Evaluation] = []
    errors: List[Tuple[int, str]] = []
    deferred = 0
    for issue in sorted(issues, key=lambda i: i["number"]):
        if not is_submission(issue):
            continue
        labels = {label["name"] for label in issue.get("labels", [])}
        if not should_evaluate(issue, trusted, pending_pr_open):
            if "待合并" in labels:  # 已在等待合并的投稿，占住它的链接
                known = {**known, url_key(first_url(parse_body(issue.get("body")).get("url", ""))): f"#{issue['number']}"}
            continue
        if clock() - start > deadline_seconds:
            deferred += 1
            continue
        try:
            e = evaluate_issue(issue, known, fetch_fn, judge_fn)
        except Exception as exc:  # noqa: BLE001 - 单个投稿出错不能拖垮整批
            errors.append((issue["number"], type(exc).__name__))
            continue
        results.append(e)
        if e.decision.kind == "accept":
            known = {**known, url_key(e.entry.url): f"#{e.number}"}
    return Report(results, errors, deferred)


def pr_body(accepted: List[Evaluation]) -> str:
    """PR 正文只放 Issue 编号，不含任何投稿人写的文字（防止注入 closing keyword / @提及）。"""
    return "机器人按收录标准审核通过的投稿：\n\n" + "\n".join(f"- Closes #{e.number}" for e in accepted)


def _validate_readme() -> Tuple[bool, str]:
    try:
        done = subprocess.run([sys.executable, "-I", VALIDATE_SCRIPT], capture_output=True, text=True,
                              timeout=VALIDATE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return False, "validate_list.py 超时"
    return done.returncode == 0, (done.stdout + done.stderr)[-1500:]


def _git(*args: str, check: bool = True) -> None:
    subprocess.run(["git", *args], check=check)


def open_accept_pr(gh: github_api.GitHub, accepted: List[Evaluation], readme_path: str) -> Optional[OpenedPr]:
    """写入 README、校验、推分支并开 PR；任何一步失败都还原并清理，返回 None（明天重试）。"""
    original = open(readme_path, encoding="utf-8").read()
    items = [(e.login, e.month, e.entry) for e in sorted(accepted, key=lambda e: -e.number)]
    open(readme_path, "w", encoding="utf-8").write(insert_entries(original, items))
    ok, output = _validate_readme()
    if not ok:
        print(f"README 校验失败，本次不开 PR：\n{output}")
        open(readme_path, "w", encoding="utf-8").write(original)
        return None
    branch = f"bot/accept-{datetime.now(timezone.utc):%Y%m%d-%H%M}"
    try:
        _git("checkout", "-b", branch)
        _git("add", readme_path)
        _git("commit", "-m", f"docs: 收录 {len(accepted)} 个社区投稿")
        _git("push", "-u", "origin", branch)
        url = gh.create_pr(branch, f"docs: 收录 {len(accepted)} 个社区投稿", pr_body(accepted))
        return OpenedPr(int(url.rstrip("/").rsplit("/", 1)[-1]), url, branch)
    except (subprocess.CalledProcessError, github_api.GhError) as exc:
        print(f"创建收录 PR 失败，已清理分支：{exc}")
        _git("checkout", "-f", "main", check=False)
        _git("branch", "-D", branch, check=False)
        _git("push", "origin", "--delete", branch, check=False)
        return None


def apply_non_accept(gh: github_api.GitHub, e: Evaluation, previous_labels: set) -> None:
    """顺序：先标签、再关闭、最后评论。评论带有「已处理」标记，放最后才不会因中途失败而漏处理。"""
    target = LABEL_FOR_KIND[e.decision.kind]
    for stale in (previous_labels & MANAGED_LABELS) - {target}:
        gh.remove_label(e.number, stale)
    gh.add_label(e.number, target)
    if e.decision.kind == "reject":
        gh.close_not_planned(e.number)
    gh.comment(e.number, build_comment(e.decision.kind, e.decision.codes, e.body))


def mark_accepted(gh: github_api.GitHub, e: Evaluation, previous_labels: set) -> None:
    """PR 已合并：清掉旧标签并评论一次（Issue 由 PR 里的 Closes 自动关闭）。"""
    for stale in (previous_labels & MANAGED_LABELS):
        gh.remove_label(e.number, stale)
    gh.comment(e.number, build_comment("accept", (), e.body))
    gh.close_completed(e.number)  # 不依赖 GitHub 的 Closes 关键字（机器人合并时它不一定生效）


def settle_open_bot_prs(gh, errors: List[Tuple[int, str]]) -> int:
    """处理上次遗留的开放收录 PR：能合并就合并；合并失败就关掉，下次用最新 main 重建，避免卡死流程。"""
    merged = 0
    for pr in gh.open_bot_prs():
        try:
            gh.merge_pr(pr["number"])
            merged += 1
            _best_effort(gh.delete_branch, pr.get("headRefName", ""))
            _close_linked_issues(gh, pr["number"])
        except github_api.GhError as exc:
            errors.append((pr["number"], str(exc)[:120]))
            _best_effort(gh.close_pr, pr["number"])
    return merged


def _close_linked_issues(gh, pr_number: int) -> None:
    """遗留 PR 合并后，关闭它关联的 Issue 并清掉「待合并」标签。"""
    try:
        linked = gh.pr_closing_issues(pr_number)
    except github_api.GhError as exc:
        print(f"读取 PR #{pr_number} 关联 Issue 失败（忽略）：{exc}")
        return
    for number in linked:
        _best_effort(gh.remove_label, number, "待合并")
        _best_effort(gh.close_completed, number)


def _best_effort(fn, *args) -> None:
    try:
        fn(*args)
    except github_api.GhError as exc:
        print(f"清理失败（忽略）：{exc}")


def publish_accepted(gh, accepted: List[Evaluation], labels_by_number: Dict[int, set], readme_path: str,
                     errors: List[Tuple[int, str]], open_pr=open_accept_pr) -> Optional[str]:
    """开收录 PR 并立刻合并；合并失败则关闭 PR、不动 Issue，留到下一次。返回已合并 PR 的地址。"""
    batch = sorted(accepted, key=lambda e: e.number)[:MAX_AUTO_ACCEPT]
    opened = open_pr(gh, batch, readme_path) if batch else None
    if opened is None:
        return None
    try:
        gh.merge_pr(opened.number)
    except github_api.GhError as exc:
        errors.append((opened.number, str(exc)[:120]))
        _best_effort(gh.close_pr, opened.number)
        return None
    _best_effort(gh.delete_branch, opened.branch)
    for e in batch:
        try:
            mark_accepted(gh, e, labels_by_number[e.number])
        except github_api.GhError as exc:
            errors.append((e.number, str(exc)[:120]))
    return opened.url


def summarize(report: Report, pr_url: Optional[str], dry_run: bool, copilot_ok: bool) -> str:
    lines = [f"## 投稿审核{'（dry-run）' if dry_run else ''}", "", "| Issue | 结果 | 说明 |", "|---|---|---|"]
    for e in report.results:
        lines.append(f"| #{e.number} | {e.decision.kind} | {', '.join(e.decision.codes)} |")
    if not report.results:
        lines.append("| - | 没有需要处理的投稿 | |")
    retry = sum(1 for e in report.results if e.decision.kind == "retry")
    if retry and not copilot_ok:
        lines += ["", f"⚠️ 有 {retry} 个投稿需要 AI 判断，但找不到 `copilot` 命令，已暂缓。"]
    elif retry:
        lines += ["", f"⚠️ 有 {retry} 个投稿暂缓：链接暂时打不开，或 Copilot 没有返回合格结论（详见日志）。"]
    if report.deferred:
        lines += ["", f"⏱ 超出本次时间预算，{report.deferred} 个投稿留到下次。"]
    for number, name in report.errors:
        lines.append(f"\n❌ #{number} 处理出错：{name}")
    if pr_url:
        lines += ["", f"收录 PR：{pr_url}"]
    return "\n".join(lines)


def _bot_pr_open(gh: github_api.GitHub) -> bool:
    try:
        return gh.has_open_bot_pr()
    except github_api.GhError:
        return True  # 查不到时保守处理：不重新放行「待合并」的投稿


def _apply_all(gh, report: Report, labels_by_number: Dict[int, set], readme_path: str,
               errors: List[Tuple[int, str]]) -> Optional[str]:
    accepted = [e for e in report.results if e.decision.kind == "accept"]
    for e in report.results:
        if e.decision.kind in ("accept", "retry"):
            continue
        try:
            apply_non_accept(gh, e, labels_by_number[e.number])
        except github_api.GhError as exc:
            errors.append((e.number, str(exc)[:120]))
    return publish_accepted(gh, accepted, labels_by_number, readme_path, errors)


def _run_check(gh: github_api.GitHub, repo: str) -> int:
    trusted = (*TRUSTED_COMMENTERS, repo.split("/")[0])
    open_prs = gh.open_bot_prs()
    work = has_pending_work(gh.open_issues(), trusted, pending_pr_open=bool(open_prs),
                            open_bot_pr=bool(open_prs))
    _write_output("has_work", "true" if work else "false")
    message = "有待处理的投稿，继续完整流程" if work else "今天没有需要处理的投稿，已跳过"
    print(message)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8").write(f"## 投稿审核\n\n{message}\n")
    return 0


def _refresh_main() -> None:
    """有 PR 刚被合并时，把本地 main 更新到最新，再基于最新 README 工作。"""
    branch = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True).stdout.strip()
    if branch == "main":
        _git("pull", "--ff-only", "origin", "main")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--check", action="store_true", help="只预检有没有待处理的投稿，写入 has_work 后退出")
    parser.add_argument("--issues-file")
    parser.add_argument("--readme", default="README.md")
    args = parser.parse_args(argv)

    repo = os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPO)
    copilot_ok = shutil.which("copilot") is not None
    gh = github_api.GitHub(repo)
    if args.check:
        return _run_check(gh, repo)
    errors: List[Tuple[int, str]] = []
    if not args.dry_run and not args.issues_file and settle_open_bot_prs(gh, errors):
        _refresh_main()
    issues = json.load(open(args.issues_file, encoding="utf-8")) if args.issues_file else gh.open_issues()
    readme = open(args.readme, encoding="utf-8").read()

    trusted = (*TRUSTED_COMMENTERS, repo.split("/")[0])
    report = evaluate_all(issues, readme, trusted=trusted,
                          judge_fn=judge if copilot_ok else (lambda f, page: None),
                          pending_pr_open=_bot_pr_open(gh) if not args.issues_file else True)
    created = {i["number"]: i["createdAt"] for i in issues}
    now = datetime.now(timezone.utc)
    report = replace(report, results=[resolve_grace(e, created[e.number], now) for e in report.results])
    labels = {i["number"]: {l["name"] for l in i.get("labels", [])} for i in issues}

    errors.extend(report.errors)
    pr_url = None
    if not args.dry_run:
        gh.ensure_labels()
        pr_url = _apply_all(gh, report, labels, args.readme, errors)
    summary = summarize(replace(report, errors=errors), pr_url, args.dry_run, copilot_ok)
    print(summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8").write(summary + "\n")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
