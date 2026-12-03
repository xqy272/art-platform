# 确定性媒体管线与交付接口

这些方法接收实际文件字节，产生可检查的候选、源文件和配方。它们不包含模型生成，也不会自动采用结果。平台服务负责项目权限、版本、工作状态、预算、调用和候选登记；本模块不改数据库，也不读取模型凭据。

```python
from art_workbench.pipeline_media import methods, execute

catalog = methods()
result = execute("local.resize@1", {"source": source_png_bytes},
                 {"width": 128, "height": 192, "sampling": "lanczos"})
primary_png = result.files["primary.png"]
metadata = result.metadata
```

`methods()` 每项有 `id/name/description/input_roles/params_schema/status/available`。执行接口是 `execute(method: str, inputs: dict[str, bytes], params: dict) -> PipelineResult`；失败返回有业务错误码的 `WorkbenchError`。所有文件名是可在 Windows 解压的相对路径，无盘符、跳出路径或设备名。输入最多1024项、256MiB，静态图使用原有解码上限；序列最多240帧、6400万总像素、30秒。

每份结果包含：

- `primary.png`：静态主图或序列的一帧，适合资产登记；其像素与对应的实际输出相同。
- `manifest.json` 与 `metadata`：`kind/media_kind`、尺寸、帧及其时长、事件、锚点和类型专用合同。序列通常还含 `preview.png` 动画预览；播放必须按 `frames` 清单，不能把 APNG 在不同解码器中的合并帧数当作来源帧数。
- `recipe.json`：版本化方法ID、实际参数、原输入键及指纹。每个输入的原字节保存在 `source/<输入键指纹>/content.*`，以免跨系统文件夹与文件重名。输出、预览和原件分别保存，重开方法不需要猜最新文件。
- 类型所需的图层、部件、状态、规则及专业源。合流时应把**所有 files**登记为版本的受管文件，不能只保留主图。

## 方法与输入

| 方法 | 输入键和主要参数 | 实际结果与边界 |
| --- | --- | --- |
| `local.resize@1` | `source` PNG；`width/height`，`sampling=nearest/lanczos` | 明确尺寸缩放，原图不变。像素放大应选 nearest。 |
| `local.adjust@1` | `source`；`brightness/contrast/saturation/tint/replace` | 亮度、对比、饱和、乘色或准确 RGBA 色映射。未换色时原 alpha 保持。 |
| `local.masked_composite@1` | `source/edited/mask`；无额外参数 | 同画布的灰度可写蒙版，黑=保持完整RGBA、白=重绘、灰=混合。源、未合成候选和蒙版分别保留；它不是图像生成器。 |
| `local.pixelize@1` | `source`；`width/height/palette`，`alpha_threshold` | 整数网格、nearest和显式色板映射，输出 palette.json。不能冒称原生像素画生成或人工轮廓质量。 |
| `local.chroma@1` | `source`，可选 `protect`；`key=green/white, threshold, softness, despill` | 去底并消除绿溢色，保护蒙版非零处完整原像素不变。无法凭颜色区分合法绿物体和绿幕，必须显式保护。 |
| `local.layers@1` | 图层PNG键；`width/height/layers[{input,x,y,opacity,name}]` | 普通alpha分层合成、独立原图层和位置配方。加色不经普通合层冒认等价。 |
| `sequence.edit@1` | 帧PNG键；`frames`有序键表，`durations_ms`；可选 `select/target_duration_ms/loop/anchor/events` | 帧字节保持；有序选帧、累积取整时长、原帧事件映射。删除的事件单列 `omitted_events`，不偷偷挪到另一帧。 |
| `sequence.sheet@1` | `source`精灵表或 `frames`对应PNG键 | 按 `cell_width/cell_height/count`拆表；或 `frames/durations_ms/columns`打包。保留各帧、sheet.png、APNG、锚点和事件。 |
| `video.extract@1` | `source` MP4/WebM；`start_ms/duration_ms/fps/max_width/max_height` | 复用现有本地FFmpeg，抽帧前保留源PTS，经 `select` 后读取showinfo。保存原时间基准及每帧PTS；末帧时长估计另有说明。不是视频模型。 |
| `character.clips@1` | 所有动作帧PNG键；`identity/clips[]/required_actions/required_directions` | 分动作、方向、锚点和事件的组；缺必需组合即拒绝完整交付。没有自动镜像不对称外观，未修改帧逐字节复用。 |
| `rig.cutout_bake@1` | 已准备的部件PNG键；`bones/tracks/frame_count/durations_ms` | 显式父子层级、支点、绘制顺序和线性关键帧，rig.json可重开，部件可替换。仅刚性切片；没有mesh、IK、自动拆件、补画或自动足底锁定。 |
| `vfx.procedural@1` | 可无图片输入；`width/height/fps/duration_ms/stages[]` | 程序像素 hit/slash/dust 与柔光 smoke/glow/embers；每阶段PNG和混合语义独立保留。相同阶段配方有相同输出。 |
| `vfx.effekseer@1` | 可无图片输入；明确 `stages[{id,preset,duration_ms,...}]` | 复用旧平台已固定的Effekseer 1.70e运行时、预设和哈希检查；返回实际帧、源 .efkefc、所需纹理和许可。材质/加色的跨引擎等价性另验。 |
| `vfx.effekseer_revise@1` | 上次生产的配方、清单及帧文件；`changes[{id,...}]` | 仅重渲染变更阶段，未变阶段按原指纹复用PNG；若缩短使事件落出阶段则拒绝。事件整体时间变化明确记录。 |
| `terrain.map@1` | `source`图集；`tile_width/tile_height/grid`，可选`collision_ids/collision_polygons/overlays/objects/edges/masks` | 实际多层地图预览、Tiled .tmj/.tsj、对象标记和矩形/凸多边形碰撞。显式邻接冲突拒绝，四边覆盖缺项可报告。 |
| `terrain.autotile@1` | 同图集；`terrain_grid/rule_tiles`与tile尺寸 | 同类地形北、东、南、西依次为bit0–3；用邻边掩码选择地块，缺规则拒绝。复杂角/混合地形需要另一个方法家族，不能假称全覆盖。 |
| `background.parallax@1` | 图层PNG键；`layers[{id,input,factor_x,factor_y,repeat_x,repeat_y,...}]/camera/camera_end` | 分层源、两个相机端点图及漏底提示。不把未覆盖相机路径说成已验证。 |
| `ui.nine_slice@1` | 各状态PNG键；`states/margins/sizes/content_margins` | 每状态多尺寸九宫格，保留边角和内容安全区。文字可读、焦点对比及真实输入需消费端验证。 |
| `source.checkout@1` | 明确源文件和依赖；可选`expected_hashes/tool/manifest` | 当前源签出 ZIP、逐字节原件和checkout清单；不冒称已经在未安装的专业编辑器打开。 |
| `source.verify_return@1` | 编辑后的完整源及依赖；`checkout/preserve` | 缺依赖、旧基底变化或“保持”文件变化则拒绝；其余回为新源候选，报告changed/added文件。 |
| `source.aseprite_import@1` / `source.aseprite_export@1` | 原生ASE字节，或明确 `layers/frames/palette/tags/slices` 与PNG图块 | 读写原生普通ASE图层、帧、动作标签、色板、九宫格切片和支点，导回检查指定留存项。分组、复杂混合与Tilemap需专业工具。 |
| `source.tiled_import@1` | `tiled/map.tmj`、`tiled/terrain.tsj`、`tiled/tiles.png`，可显式指定键和未改依赖哈希 | 有限正交单图集，导回多个数据层、矩形/凸坡角碰撞及点/矩形标记。保留改稿三件套；无限地图、图层偏移、图像层和旋转/翻转不支持。 |
| `export.godot@1` | 已完成生产的所有 files；`manifest`及可选`name/pixel` | 固定版本 Godot 4 工程、资源和ZIP；动画SpriteFrames与事件信号、原生TileMapLayer与碰撞、Parallax2D、UI各状态StyleBoxTexture。使用固定受审脚本，不运行上传的游戏代码。 |

所有返回的限制在 `metadata.limitations`，依赖未安装通过发现接口说明。生成接口、专业编辑器运行、视觉质量和实际游戏用途分别验收。

## 调用例

硬保留合成的 `mask` 是不透明灰度 PNG，所有零值位置保存源 RGBA，包括原来透明像素内的 RGB：

```python
result = execute("local.masked_composite@1", {
    "source": original_png, "edited": actual_model_output_png, "mask": writable_mask_png,
}, {})
```

动画与事件，选帧中的 `events.frame` 使用原帧表索引，方法会把仍存在的事件映到新表：

```python
clip = execute("sequence.edit@1", {"f0": frame0, "f1": frame1, "f2": frame2}, {
    "frames": ["f0", "f1", "f2"], "durations_ms": [80, 120, 160],
    "target_duration_ms": 540, "loop": False, "anchor": [16, 32],
    "events": [{"name": "impact", "frame": 1}],
})
engine = execute("export.godot@1", clip.files, {"manifest": clip.metadata, "pixel": True})
zip_bytes = engine.files["godot-project.zip"]
```

## 验证依据

[测试](test_pipeline_media.py)覆盖真实提灯原图变换、硬保留完整RGBA、色板/透明、合法绿保护、帧字节与时序、角色槽位、rig层级、独立VFX阶段、邻边与自动铺图、视差漏底、九宫格边角及源往返不变量。安装工具的集成测试还实际执行：

- FFmpeg 7.1：真实MP4解码得到0、0.2、0.4、0.6、0.8秒五个源PTS。
- 固定Effekseer 1.70e：可见hit.spark序列及两阶段返工，检查未变flight阶段的字节相同。
- Godot 4.7.2：在新临时目录导入并运行可信动画/事件脚本、原生地图/碰撞、视差和九宫格/状态资源。该证据是资源导入和运行，不能替代成片审美或整游戏实装审片。

[两个组合案例](pipeline_project_cases.py)从历史森林素材及原生人工像素帧出发，每题包含角色、视差、地形、特效、UI，并仅更改一个动作帧、一个背景层和一个UI状态。由[同场景测试](test_pipeline_project_cases.py)检查未变文件、原生碰撞和坡角、叠层/标记、动作事件、混合材质、多尺寸UI和焦点。未新增调用模型生成；森林角色动作使用历史图的技术占位帧，不能当作原画分镜通过。

接口格式参照 [Tiled官方JSON说明](https://doc.mapeditor.org/en/stable/reference/json-map-format/) 和 [Aseprite官方二进制格式](https://github.com/aseprite/aseprite/blob/main/docs/ase-file-specs.md)，动画和九宫格分别按 [SpriteFrames](https://docs.godotengine.org/en/stable/classes/class_spriteframes.html) 与 [StyleBoxTexture](https://docs.godotengine.org/en/stable/classes/class_styleboxtexture.html) 的资源语义交付。复杂源格式的编辑器内往返、真实角色身份和整体画风，以及未提供的角地形/mesh骨骼等保持独立未验范围。
### 深化后的原生往返

- ASE 保留原始全幅帧，同时输出各标签的真实帧顺序、时长、循环次数及支点。优先取名为 pivot/anchor/origin 的切片，或为导入明确指定切片。播放器与 Godot 使用同一映射；LibreSprite 1.3 的标签输出和平台帧做 RGBA 对照，切片支点由平台独立验证。
- Tiled 单地图集的原生 Wang 八邻位及图集依赖原样保留。单套可确定中心色的角、边或混合规则进入 Godot 地形；多套/多颜色中心不确定时保留源，并标明未投影规则及原地图的指定冲突格。
- Effekseer 1.70e 固定预设可签出原生 .efkefc 及其贴图、材质和模型。保留目录结构，用原生编辑器另存，再导回整个签出 ZIP。适配器只允许签出的依赖，校验 INFO 结构并重烘焙。原生可编辑源、运行时另导出的 .efk 与浏览器预览不是同一种产物。见 [Effekseer 专业源和命令行](https://effekseer.github.io/Helps/18x/Tool/en/ToolReference/index.html)。

### 成套源与精修

`local.refine@1` 固定原版本、类型范围和具体配方；指定角色段只改对应 `clip_id` 的含末帧区间，其余槽位及原文件保留。原生源不再匹配本地修订投影时，明确标为原始依据而不伪称已更新原生文件。

每工序仍有 256 MiB 素材上限，文件数上限为 4096，显式引用最多 260 项。该范围容纳本次八向四动作角色及返工/导出的逐帧源；更大工程需分组，不无限放开素材输入。Godot 的单次分层特效提供 `restart_effect()`，游戏事件可重新触发而不只能播放启动时的一次。

当前随产品提供 11 份阶段包，增加角色、像素、视差、精修及成套 Godot 交付。新增包保留实际参数 schema、适用边界和本机证据；不覆盖旧包 blob，不改既有默认指针。两份完整可玩样本的源码、运行和证据见 [PRODUCTION_DEMOS](PRODUCTION_DEMOS.md)。
