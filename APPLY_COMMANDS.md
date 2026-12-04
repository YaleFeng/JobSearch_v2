# Apply CLI 常用命令

本文档适用于在 WSL / Ubuntu 终端中运行本项目。自动申请使用 Windows Python
环境，因此浏览器会显示在 Windows 桌面。

## 进入项目目录

每次打开新终端后先执行：

```bash
cd "/path/to/job-search"
```

确认当前目录：

```bash
pwd
```

预期输出：

```text
/path/to/job-search
```

## 1. 自动处理 Notion 中的申请队列

```bash
.venv-win/Scripts/python.exe apply.py --auto
```

行为：

- 从 Notion 获取 `Recommendation = Priority Apply` 的可申请岗位。
- 处理状态为空、`Pending` 或满足冷却条件的 `Retry` 岗位。
- LinkedIn Easy Apply 标记为 `Easy Apply`，留给人工处理。
- 当前阶段只自动填写 Workday；其他 ATS 会标记为不支持。
- 到 Workday Review 页面停止。
- 不会自动点击最终 Submit。
- 每个有未解决语义问题的页面会调用当前 `LLM_PROVIDER`；不需要也不存在
  `--llm-assist` 开关。
- LLM 只映射页面问题到 `apply_config.yaml` 已有的 `qa` key，实际答案不会发送给 LLM。
- 可见、启用且明确 required 的空字段会立即停止该岗位并写为 `Incomplete`，脚本不会点击
  `Save and Continue`。

## 2. 每次只处理一个岗位

```bash
.venv-win/Scripts/python.exe apply.py --auto --limit 1
```

适合测试新逻辑。`--limit 1` 限制的是进入处理队列后的岗位数量。

## 3. 按岗位名称或公司筛选

```bash
.venv-win/Scripts/python.exe apply.py --auto --match "Data Scientist"
```

也可以匹配公司或 URL：

```bash
.venv-win/Scripts/python.exe apply.py --auto --match "TD"
```

```bash
.venv-win/Scripts/python.exe apply.py --auto --match "1011"
```

## 4. 恢复一个 Incomplete / Ready for Review 岗位

`--resume` 必须和 `--match` 一起使用，并且一次只恢复一个岗位：

```bash
.venv-win/Scripts/python.exe apply.py --resume --match "Applied Machine Learning Scientist II" --auto
```

恢复模式始终是 review-only，即使同时传入 `--submit` 也不会提交。

## 5. 只检查链接，不打开申请表

```bash
.venv-win/Scripts/python.exe apply.py --dry-run
```

限制检查数量：

```bash
.venv-win/Scripts/python.exe apply.py --dry-run --limit 5
```

筛选特定岗位：

```bash
.venv-win/Scripts/python.exe apply.py --dry-run --match "BMO"
```

Dry-run 会读取 Notion 和 LinkedIn，但不会打开 Workday 申请表，也不会修改 Notion。

## 6. 显式重试 Failed 岗位

```bash
.venv-win/Scripts/python.exe apply.py --auto --retry-failed
```

普通运行不会自动选择 legacy `Failed` 岗位。

## 7. 允许最终提交

```bash
.venv-win/Scripts/python.exe apply.py --auto --submit --limit 1
```

注意：

- `--submit` 只是授予提交能力，不代表无确认提交。
- 到 Review 页面后，终端仍会要求输入 `y` 确认。
- 未输入 `y` 时不会提交。
- `--resume` 模式禁止提交。

日常使用建议不要添加 `--submit`，先在 Review 页面人工检查。

## 8. LinkedIn 首次登录

如果终端显示 LinkedIn 登录暂停：

1. 在自动打开的 Windows Chrome 中完成 LinkedIn 登录。
2. 确认已经进入 LinkedIn feed 或登录后的页面。
3. 不要关闭 Chrome。
4. 回到终端按 Enter。

登录 session 保存在 Windows persistent browser profile 中，正常情况下后续运行会复用。

## 9. Workday 人工暂停

如果终端显示：

```text
[PAUSE] Sign in or create an account ...
```

说明自动登录没有被代码确认成功。只有在浏览器已经进入第一个真实申请页面，通常是
`My Information`，并能看到 `Save and Continue` 后，才应回终端按 Enter。

在登录页或错误页直接按 Enter 会让填表逻辑运行在错误页面。

### Workday draft 安全规则

Workday 会自动保存到达 `My Information` 的未完成申请。为了避免一个空白 draft 污染以后
的 `Use My Last Application`，脚本现在执行以下限制：

- 登录只点击一次同一 form 内可见的 Workday Sign In 控件。
- 登录没有发生已验证跳转时，不再连续尝试 Enter 或隐藏 submit button。
- 出现 `Something went wrong` 时不自动 refresh，也不自动重新提交登录表单。
- `Use My Last Application` 未出现时，不自动降级到 `Apply Manually`。
- 已经位于真实 application step 时，不会再次点击 Apply 或再次选择 application method。

如果某个此前测试的岗位已经出现错误或空白经历：

1. 停止脚本，不要反复 refresh 或重新点击 Apply。
2. 在该公司 Workday Candidate Home 查看 `My Draft Applications`。
3. 打开对应 draft，确认经历是否完整；如果页面提供删除/撤回操作，由你手动决定是否使用。
4. 如果 Last Application 的来源已经变成空白 draft，下一份申请使用 Resume 或人工方式完成
   一次正确申请，重新建立完整的最近申请记录。
5. 不要让脚本自动删除或撤回 draft；这是不可逆的账号数据操作。

## 10. 安全停止

在终端按：

```text
Ctrl+C
```

程序会将当前岗位保留为 `Incomplete`，防止下次普通运行自动从头重复申请。之后使用
`--resume --match "岗位标题" --auto` 显式恢复。

## 推荐的日常命令

先小批量运行：

```bash
.venv-win/Scripts/python.exe apply.py --auto --limit 1
```

确认流程稳定后再处理完整队列：

```bash
.venv-win/Scripts/python.exe apply.py --auto
```

## 新岗位出现后的第一轮真实测试

先只处理一个新岗位，并保持最终提交关闭：

```bash
.venv-win/Scripts/python.exe apply.py --auto --limit 1
```

观察终端里的 `semantic mappings` 与 `required blockers`。如果结果为 `Incomplete`，查看
Notion 的 `Apply Notes` 和浏览器当前页；不要手动把空 required 字段页面推进过去。确认首个
新岗位能够安全到达 Review 后，再运行不带 `--limit 1` 的正常队列命令。
