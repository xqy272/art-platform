# 2D 游戏美术工作台

工作台用同一份本地数据库管理项目、素材版本、制作记录、审阅和固定交付。Windows 桌面端、CLI 和 MCP 都能打开这些记录。拆帧、局部修订、变速和打包可以离线完成。

## Windows 桌面版

双击 `start.cmd` 或 `desktop-app/ArtWorkbench.exe` 打开原生窗口。从源码安装时需要 Python，再执行下面两条命令。项目和素材默认保存在 `workspace/`，也可设置 `ART_PLATFORM_DATA_ROOT` 或传入 `--data-root`。若本机端口 8877 已有同一工作区服务，桌面端会直接连接该实例。

```powershell
.\setup.ps1 -DesktopOnly
.\start.cmd
```

Windows 打包用 `.\build-desktop.ps1`。将输出的 `ArtWorkbench` 目录连同其中的运行库拷贝使用。已有浏览器客户端可另用 `start-web.cmd`。

运行本地工序用 `.\.venv-art\Scripts\python.exe -m art_workbench cli methods` 查看输入和依赖。外部 Agent 可用同一目录下的 [MCP 接入说明](art_workbench/MCP.md)和[共用 Skill](art_workbench/skill/local-art-workbench/SKILL.md)。

| 可选工具 | 配置 |
| --- | --- |
| FFmpeg | 项目内可用 `tools/ffmpeg.exe`，也可放在 `PATH`，或用 `ART_WORKBENCH_FFMPEG` 指定绝对路径 |
| Effekseer 1.70e | 执行 `.\setup.ps1 -WithEffekseer`，或通过 `ART_WORKBENCH_EFFEKSEER_RUNTIME` 指定已安装并符合锁定哈希的运行时目录 |
| Godot 4 | 用于实际加载导出的工程。运行仓内引擎回归时，把 `ART_WORKBENCH_GODOT` 设为程序路径 |

## 样例与旧资料

- 首页「打开离线样例」进入 Moss Signal 项目。作品库含场景、地形图集、提灯和四帧行走。可从「待审候选」播放或逐帧查看，也可用「拆分样例精灵表」对原表重新处理。[管线方法与例题](art_workbench/PIPELINE_METHODS.md)
- 从[绘制样例](art_workbench/data/samples)导入透明提灯，可离线练习裁切和缩放。
- [Moss Signal 与 Lantern Station](art_workbench/PRODUCTION_DEMOS.md)可由源码重建，包含 Godot 工程和工作台移交包。
- 旧工作区先备份，再向新工作区导入项目包或恢复备份。「设置」中的旧档案预检需要显式选择旧宿主目录。外部连接在新的环境中配置。[导入与备份](art_workbench/LIFECYCLE.md)

普通工作从项目概况列需求，从作品导入并归类，到制作里选择方法。用「描述一个新动作」从文字发起首版。工作台展示本次图像请求，确认后返回候选。四列两行的精灵表通过逐格检查后可直接播放。工作台在画面超边或帧数不合格时保留原表和具体原因。

桌面作品库支持网格与列表。单击查看版本和来源，双击进入精修，选中后用空格快速预览。审阅可联动双画幅，缩放、平移和底色独立于界面主题。动画时间轴显示实际帧数和时长。

## 工程验证

```powershell
& .\.venv-art\Scripts\python.exe -X utf8 -m unittest discover -s art_workbench -p 'test_*.py' -t . -v
npm.cmd --prefix art_workbench/web test
```

[实施与验收记录](实施与验收.md)
