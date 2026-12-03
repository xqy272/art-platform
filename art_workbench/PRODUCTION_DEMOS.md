# 两份可玩美术验证项目

这次交付包含两个从独立工作区制作的 Godot 美术小项目。几何轮廓、姿态坐标、像素、背景与配方由仓库源码创作，逐帧重新绘制关节及附件，没有用移动单张静图代替全部动作，也没有新增图像或视频模型请求。这些是可操作的成套技术样本；独立美术评审、真实隔日续作和生产质量对照仍按[验收台账](DEEPENING_ACCEPTANCE.md)分别登记。

| 项目 | 内容 | 固定返工与保持检查 |
| --- | --- | --- |
| Lantern Station | 非像素横版，128×128 角色，idle/run/jump/hit/attack 五动作，地形、两层背景、信标道具、烟尘/发光与多状态界面。 | 只改 jump_right 第 2–3 帧；其它 18 帧源字节相同；只改 lamps 背景层和 focus 状态，其余 12 份状态/尺寸图保持。 |
| Moss Signal | 原生 32×32 像素角色，八方向×四动作共 32 段、128 帧，苔地/墙体/水面、信标、分层特效与界面；引擎采用最近邻和整数缩放。 | 只改 hit_north 第 3–6 帧；其余 124 帧源字节相同；同样只改 lamps 和 focus，其余状态图保持。方向由绘制规则分别出图，不使用镜像补齐槽位。 |

使用已安装的 Godot **4.7.2.stable.official.ed1daf0bf** 复核。打开解压后的 `project.godot` 并按 F5；方向键移动，靠近三处信标时按 Enter；横版用 Up 跳跃；R 重开。`verify_playable.gd` 是可重跑的引擎检查，实际验证动作资源数、物理移动、碰撞层、界面焦点、三次信号事件及特效重新触发。没有把命令成功或静态截图当作实际引擎执行。

本项目的复测产物位于验收目录。重建时选择新的输出目录：

- `lantern-station/lantern-station-godot.zip`、`moss-signal/moss-signal-godot.zip`：可打开的小项目与逐帧/分层源、配方。
- 同目录的 `*-workbench.zip`：完整项目移交包，包含原件、基底与候选、两次会话、制作记录、技术审阅、采用与五份固定交付。
- `report.json`、`godot.log`：实际项目/工作/版本/交付 ID、输入与输出 SHA-256 和引擎回执。已将项目导入 `transferred/`，整库备份恢复到 `restored/`，核对固定交付字节相同且无队列自动派发。
- `godot-render.png`、`render.log`：从各自已交付 ZIP 解压后，用实际 Godot OpenGL 兼容渲染器截取的游戏画面；隐藏屏外窗口执行，没有用合成预览冒充引擎截图。像素/非像素画面分别为 320×240 和 768×432，均已检查。

可重建命令（输出目录必须是新的，避免覆盖已有证据）：

```powershell
& .\.venv-art\Scripts\python.exe -X utf8 -m art_workbench.verify_production_demos `
  --output .verification/my-production-demos `
  --godot C:/tools/Godot_v4.7.2-stable_win64_console.exe
```

[源画幅、姿态和场景配方](production_demos.py)、[实际游戏场景逻辑](demo_game.gd)、[制作、返工和恢复验证器](verify_production_demos.py)均随代码提交。历史森林/提灯夹具仍保留用于回归，不与这两个新样本混计。

技术采用仅表示此验证器核对过文件和引擎合同，不表示两名独立评审已经批准美术。两次会话在同次运行中重开数据库，没有改变系统时钟或冒称经过自然日。当前人工输入设备、长期使用、更多风格/地图源扩展和复杂骨骼仍保留各自未验状态；这些 ZIP 不是商业发行成品。
