# 投稿自动审核 bot

每天 20:00（UTC+4）由 GitHub Actions 运行 `.github/workflows/review-submissions.yml`，审核投稿类 Issue（标题含「投稿 / 收录」、带「投稿」标签或是表单格式）。**只处理 Issue 投稿；PR 投稿不经过机器人，由维护者人工校验合并。** 收录条目的署名是提交该 Issue 的 GitHub 账号。面向投稿人的说明见 [投稿指南](../../CONTRIBUTING.md#投稿后会发生什么)。

## 流程

每天先做一个几秒钟的**预检**（`python -m bot.run --check`）：只看 GitHub 上有没有新投稿、被修改或被回复的投稿、等待重试的投稿、遗留的收录 PR，**不装 Node / Copilot、不调用 AI**。没有就直接结束；有才继续下面的完整流程。手动触发时可用 `force` 开关模拟定时任务的行为。

1. **规则检查（代码）**：是否表单格式、必填字段、自查是否勾选、链接能否打开（失败重试 3 次）、与 README / 其他投稿是否重复、敏感关键词。
2. **AI 判断（GitHub Copilot CLI，只返回枚举值）**：是否成品、是否属于不收类型、是否明确面向中文用户、是否敏感、把握程度。
3. **决定**：

| 结果 | 动作 |
|---|---|
| `accept` | 汇总成一个 PR 写入 README，**机器人自己立刻合并**，Issue 随 PR 的 `Closes` 自动关闭并评论一次（全程无需人工） |
| `needs_info` | 评论缺什么，打「待补充」；投稿人修改正文或回复后下次自动重评 |
| `reject` | 评论原因并关闭，打「已拒绝」 |
| `manual` | 打「需人工」，等维护者处理；不自动收录 |
| `retry` | 链接暂时打不开 / AI 暂不可用：静默跳过，明天再试；超过 3 天仍如此：链接问题会评论通知，AI 问题转人工 |

## 安全设计

- 投稿内容是外部输入，可能夹带提示词注入：Copilot 以非交互模式运行并**关闭全部工具**（`--available-tools ""`），只接受严格的枚举结论，**评论和 README 条目都由代码按固定模板生成，不使用模型的任何文字**。Copilot CLI 没有按 schema 强制输出的功能，所以输出格式靠代码校验，不合格就丢弃。
- **全程自动，没有人工合并这一步**，所以靠这些兜底：只有 AI 高置信度、规则全部通过、`validate_list.py` 通过的才会收录；单次最多自动收录 10 个，其余留到下一次；合并失败会关闭 PR 并第二天重建，不会卡死；所有改动都是普通提交，出问题可以 `git revert`。残余风险：产品链接本身由投稿人提供，bot 只能确认它能打开、不是敏感类别，无法保证链接背后的内容永远可靠，建议偶尔浏览一下新收录的条目。
- 敏感类别（盗版、账号凭据、博彩、成人）和 AI 把握不高的，一律转人工，不会自动收录。Copilot 不可用或输出不合格时只暂缓，不会误标「需人工」。
- 只处理投稿类 Issue（标题含「投稿 / 收录」、带「投稿」标签或是表单格式），普通 bug 和讨论不碰。
- 评估阶段有 20 分钟总预算，超出的留到下次；单个投稿出错只记录、不影响其他投稿，整体以非 0 退出码提醒。
- 只认可信账号（`github-actions` 和仓库所有者）发的标记评论，防止他人伪造标记让投稿永不被审核。
- 收录 PR 的正文只含 `Closes #编号`，不含任何投稿人写的文字；PR 创建或合并失败时会清理 / 关闭并留到明天重试。每次运行开始会先处理上次遗留的开放 PR。
- 机器人用 `GITHUB_TOKEN` 开的 PR **不会触发其他 workflow**，且 main 目前没有分支保护；若以后给 main 加了必需检查或审批，bot 的自动合并会失败，需要相应调整。
- 链接抓取只放行全局可路由地址（拒绝私网 / 回环 / 链路本地 / CGNAT / 组播），每一跳重定向都会重新检查；README 条目对名称、介绍、链接做清洗，只放行 http(s) 链接和 GitHub 仓库链接。
- 同一投稿只在正文被修改或作者回复后才重评，评论里的隐藏标记记录了正文哈希，避免重复评论。
- 写入 README 后必须通过 `scripts/validate_list.py`，否则还原、不开 PR。

## 本地运行

```bash
# 单元测试
PYTHONPATH=scripts python3 -m unittest discover -s tests

# 只审核、不写任何东西（需要 gh 已登录；已登录 Copilot CLI 时会做 AI 判断，否则暂缓）
PYTHONPATH=scripts python3 -m bot.run --dry-run
```

## 需要的仓库配置

- Settings → Actions → General → Workflow permissions：**Allow GitHub Actions to create and approve pull requests**。
- 不需要任何额外密钥：AI 判断用 Copilot CLI，在 Actions 里凭 `GITHUB_TOKEN` + `copilot-requests: write` 调用，计入仓库所有者的 Copilot 额度（Copilot Free 即可）。
