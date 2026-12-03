# 外部 Agent 接入

先启动新版美术服务，再把 MCP stdio 进程注册到外部 Agent。它直接调用同一份制作服务；无需页面，也不会让内置 Agent 再规划一遍。

以下为通用 MCP 客户端配置示例，替换本机仓库绝对路径及端口：

```json
{
  "mcpServers": {
    "local-art": {
      "command": "C:/path/to/repo/.venv-art/Scripts/python.exe",
      "args": ["-X", "utf8", "-m", "art_workbench", "mcp", "--port", "8877"],
      "cwd": "C:/path/to/repo"
    }
  }
}
```

MCP 进程只连接本机服务；它不保存模型密钥、执行任意 shell 或访问用户指定的任意路径。原件通过 art_import_png 的 base64 参数导入；其它受支持工序引用同工作区的稳定资产/版本 ID。项目内可选的 [local-art-workbench Skill](skill/local-art-workbench/SKILL.md) 提供制作、参考、审阅和返工方式，安装由用户的 Agent 环境决定。

用 art_workspace 先读取 workspace_epoch，再用 art_projects / art_project / art_snapshot 定位对象。art_methods 给出真实方法和输入条件；art_submit 直接提交该方法，art_work 随后读取持久状态。成品用 art_version 读清单及源文件链接，art_adopt 显式采用，art_export 固定版本交付。通用静态裁切也可直接用 art_crop。

每个写工具必须提供 command_key 和 workspace_epoch。同一提交回执未知时沿用原键和相同内容；工作区变化则先重新读取，不能重放旧提交。采用需要从 snapshot 观察的 expected_rev，冲突时重新比较，不能自动覆盖。生成等付费请求返回计划/提案后，只有用户明确同意该具体提案时才可调用 art_approve，带 proposal_hash 与 user_confirmed=true；服务器仍核对预算、提案及原连接。普通讨论或“帮我做图”不是任意增加费用的批准。

art_control 支持 stop、resume、steer，steer 需看到的 seen_plan_rev 和新参数。已受理远端请求仍按原身份核对，停止不冒称撤销收费。MCP 的 notifications/cancelled 只取消该协议请求的等待和回执；持久制作要用 art_control 明确停止。关闭 MCP 不会删任务或产生第二笔请求。

实现使用 UTF-8 单行 JSON-RPC，stdout 只有协议消息，错误日志走 stderr。协议兼容：

- [2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning)：每请求的 _meta 提供版本和客户端能力，server/discover 可发现版本；返回结果带 resultType。
- [2025-11-25 生命周期](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle)及 2025-06-18：initialize 之后发 notifications/initialized，再调用 tools/list 与 tools/call。
- 工具提供 [结构化结果及同内容文本](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)，执行错误用 isError；协议形状或未知工具是 JSON-RPC 错误。
- [stdio 取消](https://modelcontextprotocol.io/specification/2026-07-28/basic/patterns/cancellation)不会伪造本地工作“已停止”，初始化、通知和取消均有测试。

验收：test_mcp_server.py 用真实子进程 stdin/stdout，连接临时 HTTP 服务导入和裁切 PNG，验证同一 snapshot、重复提交、版本采用冲突、冻结交付、过期工作区、现代与初始化两种协议。测试不使用商业模型或付费服务。

按项目查阶段方法用 `art_method_stage`：先传 `project_id/query` 得摘要，再传准确 `pack_id/version/phase`；`art_review` 登记确切候选和范围，不自动采用。角色局部工序为 `local.refine@1`，例如 `scope={"kind":"clip","clip_id":"hit_north","first":3,"last":6}`，帧从 1 计且包含末帧；参数及动作 ID 以该版本的实际清单为准。

`art_workspace` 和 `art_version` 可选 `detail=summary`。版本摘要省略逐帧和完整文件表，保留版本、文件数、动作/方向/帧数与技术证据；检查源/时序时再用 `detail=full`。省略该字段仍按原完整合同返回，旧客户端继续可用。避免每一轮把所有文件链接重新发给模型。

从审阅页复制工作说明后，使用 `art_handoff(handoff_id)` 查看确切版本、批注、方法和项目风格，再用 `art_submit_handoff(handoff_id, params, command_key, workspace_epoch)` 提交。使用 `art_work` 查询同一个工单，产物就绪后返回具体候选链接。CLI 提供 `project-art`、`handoff` 和 `submit-handoff`。宿主可把当前游戏工程绝对路径交给 `art_projects_at` 核对关联，同一路径有多个项目时返回每个候选。

外部编辑器改完多张帧时，先把返回的 PNG 登记在同项目，然后在 `local.refine@1` 使用 `operation=replace` 和原动作的确切帧范围。把输入按帧号命名，例如用 `refs` 中的 `edited_3`、`edited_4` 引用第 3、4 帧的版本。每张返回图与原画布尺寸一致，范围和 `refs` 必须齐全。

本机已用安装的 **codex-cli 0.164.0** 实测：合成角色同一基底定点修改、退出重连、原工作技术审阅及固定版本导出；再在 Edge 打开对应动作/帧，显式技术采用，CLI 导出 ZIP 的 SHA-256 相同。内置入口为确定性模型替身，外部入口为真实 Codex；不由此推断两个入口的模型艺术质量相同。原成功/失败和哈希见深化台账 S08。

`verify_codex_host.py --codex <本机exe> --output <新目录> --authorized` 是显式启用的真实主机验收，会消耗该 Codex 登录的模型额度；只开放列明的美术工具，并保留客户端自动审批。随后 `--output <同目录> --review-existing` 不调模型，用实际 Edge 和 CLI 验证已有产物。没有把此程序放入常规自动回归；不会重复付费验证。
