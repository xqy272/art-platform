"""Executable practice recipes and useful failure conditions for local methods.

The input bytes are in-repository art with recorded provenance, or small PNGs
drawn here to make a production contract observable. No model is called and no
generated sample stands in for a model-quality acceptance case.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal

from PIL import Image, ImageDraw

from .errors import WorkbenchError
from .pipeline_common import fingerprint, png
from .pipeline_media import execute

Variant = Literal["normal", "revision", "negative"]
InputFactory = Callable[[Variant], tuple[dict[str, bytes], dict]]
SAMPLES = Path(__file__).with_name("data") / "samples"
GODOT_DOCS = "https://docs.godotengine.org/en/stable/classes/"
PILLOW_IMAGE = ("Pillow 图像操作", "https://pillow.readthedocs.io/en/stable/reference/Image.html")


@dataclass(frozen=True)
class Practice:
    id: str
    method: str
    title: str
    summary: str
    source: str
    good_for: str
    not_for: str
    instructions: tuple[str, ...]
    revision: str
    negative: str
    expected_error: str
    references: tuple[tuple[str, str], ...]
    factory: InputFactory

    def public(self):
        return {
            "id": self.id, "method": self.method, "title": self.title, "summary": self.summary,
            "source": self.source, "good_for": self.good_for, "not_for": self.not_for,
            "instructions": list(self.instructions), "revision": self.revision, "negative": self.negative,
            "expected_error": self.expected_error,
            "references": [{"title": title, "url": url} for title, url in self.references],
            "variants": ["normal", "revision", "negative"],
        }


@dataclass(frozen=True)
class ExampleRun:
    example: Practice
    variant: Variant
    inputs: dict[str, bytes]
    params: dict

    @property
    def id(self): return self.example.id
    @property
    def method(self): return self.example.method
    @property
    def title(self): return self.example.title
    @property
    def expected_error(self): return self.example.expected_error if self.variant == "negative" else None

    def public(self):
        return {**self.example.public(), "variant": self.variant, "params": self.params,
                "inputs": [{"key": key, "name": key if key.endswith(".png") else key + ".png",
                            "mime_type": "image/png", "bytes": len(data), "sha256": fingerprint(data)}
                           for key, data in self.inputs.items()], "expected_error": self.expected_error}


def _resize(v):
    target = (108, 200) if v == "normal" else (135, 250)
    return {"source": (SAMPLES / "lantern.png").read_bytes()}, {
        "width": 0 if v == "negative" else target[0], "height": target[1], "sampling": "lanczos",
    }


def _gem(fill="#4C8290", glow="#F7DC91", *, phase=0):
    im = Image.new("RGBA", (24, 24)); d = ImageDraw.Draw(im)
    y = 1 - phase
    d.polygon([(12, 2+y), (21, 8+y), (19, 16+y), (12, 22+y), (5, 16+y), (3, 8+y)], fill="#243444")
    d.polygon([(12, 4+y), (19, 9+y), (17, 15+y), (12, 20+y), (7, 15+y), (5, 9+y)], fill=fill)
    d.line([(9, 9+y), (12, 6+y), (15, 9+y), (12, 12+y), (9, 9+y)], fill=glow, width=2)
    return im


def _pixel(v):
    palette = ["#243444", "#4C8290", "#9EAD87", "#F7DC91"]
    if v == "revision": palette[1] = "#366781"
    if v == "negative": palette = []
    return {"source": png(_gem().resize((48, 48), Image.Resampling.NEAREST))}, {
        "width": 24, "height": 24, "palette": palette, "alpha_threshold": 128,
    }


def _mask(v):
    source = _gem()
    edited = _gem("#A97B85", "#FFF5C6" if v == "revision" else "#EFAB77")
    mask = Image.new("L", source.size)
    ImageDraw.Draw(mask).rectangle((7, 6, 17, 12), fill=255)
    if v == "negative": mask = mask.crop((1, 0, 24, 24))
    return {"source": png(source), "edited": png(edited), "mask": png(mask)}, {}


def _sequence(v):
    inputs = {f"f{i}": png(_gem(phase=dy)) for i, dy in enumerate((0, 2, 4, 1))}
    params = {"frames": list(inputs), "durations_ms": [100, 120, 100, 180], "target_duration_ms": 560,
              "anchor": [12, 23], "loop": True, "events": [{"name": "peak", "frame": 2}]}
    if v == "revision": params.update(select=[0, 2, 3], target_duration_ms=460)
    if v == "negative": params["select"] = [0, 2, 2, 3]
    return inputs, params


def _rig(v):
    body = Image.new("RGBA", (18, 22)); d = ImageDraw.Draw(body)
    d.rounded_rectangle((1, 1, 16, 21), radius=5, fill="#334557")
    d.rounded_rectangle((3, 3, 14, 16), radius=4, fill="#82949F")
    d.rectangle((6, 6, 11, 10), fill="#EEE09B")
    arm = Image.new("RGBA", (9, 21)); d = ImageDraw.Draw(arm)
    d.rectangle((2, 0, 6, 17), fill="#4C8290"); d.ellipse((0, 13, 8, 20), fill="#ECB572")
    params = {"width": 64, "height": 64, "bones": [
        {"id": "body", "input": "body", "x": 30, "y": 34, "pivot": [9, 11]},
        {"id": "arm", "parent": "body", "input": "arm", "x": 7, "y": -4, "pivot": [4, 2]},
    ], "tracks": {"arm": [{"frame": 0, "angle_deg": 0}, {"frame": 2, "angle_deg": -72},
                             {"frame": 4, "angle_deg": 0}]}, "frame_count": 5,
              "durations_ms": [100]*5, "sampling": "nearest", "anchor": [30, 45]}
    if v == "revision": params["tracks"]["arm"][1]["angle_deg"] = -92
    if v == "negative": params["bones"][0]["parent"] = "arm"
    return {"body": png(body), "arm": png(arm)}, params


def _vfx(v):
    phases = [{"id": "dust", "effect": "dust", "start_ms": 0, "duration_ms": 330, "seed": 27, "color": "#9A9479"},
              {"id": "hit", "effect": "hit", "start_ms": 220, "duration_ms": 490, "color": "#FFC873", "scale": 1.2},
              {"id": "light", "effect": "glow", "start_ms": 260, "duration_ms": 410, "color": "#FFC873", "blend": "add"}]
    if v == "revision": phases[1]["color"] = "#74C8F0"
    if v == "negative": phases[1]["id"] = "dust"
    return {}, {"width": 72, "height": 72, "fps": 24, "duration_ms": 720, "stages": phases,
                "events": [{"name": "hit", "frame": 7}]}


def _terrain(v):
    atlas = Image.new("RGBA", (17 * 16, 16))
    for index in range(17):
        mask = index if index < 16 else 6
        tile = Image.new("RGBA", (16, 16), "#52716A" if index < 16 else "#586F81")
        d = ImageDraw.Draw(tile)
        for bit, line in enumerate(((0, 0, 15, 0), (15, 0, 15, 15), (0, 15, 15, 15), (0, 0, 0, 15))):
            if not mask & (1 << bit): d.line(line, fill="#93A77E", width=2)
        d.point((8, 8), fill="#B6AF7E"); atlas.paste(tile, (index*16, 0))
    rule = {str(i): i for i in range(16)}
    if v == "revision": rule["6"] = 16
    if v == "negative": del rule["6"]
    return {"source": png(atlas)}, {"tile_width": 16, "tile_height": 16, "terrain_grid": [[0,0,0],[0,0,0]],
                                   "rule_tiles": {"0": rule}, "name": "practice tiles"}


def _parallax(v):
    sky = Image.new("RGBA", (240, 96), "#263A53"); d = ImageDraw.Draw(sky)
    d.ellipse((30, 9, 54, 34), fill="#F1D49A")
    d.polygon((0, 58, 45, 26, 75, 62, 121, 28, 160, 66, 209, 27, 240, 58, 240, 96, 0, 96), fill="#46647C")
    middle = Image.new("RGBA", (80, 96)); d = ImageDraw.Draw(middle)
    d.polygon((0, 64, 28, 46, 38, 70, 59, 37, 80, 64, 80, 96, 0, 96), fill="#344D54" if v == "revision" else "#527464")
    params = {"width": 160, "height": 96, "camera": [0,0], "camera_end": [50,0],
              "layers": [{"id": "sky", "input": "sky", "factor_x": 0.2},
                         {"id": "middle", "input": "mid", "factor_x": 0.55, "repeat_x": True}]}
    if v == "negative": params["layers"][1]["factor_x"] = -1
    return {"sky": png(sky), "mid": png(middle)}, params


def _ui(v):
    colors = {"normal": ("#39535E", "#95A49D"), "pressed": ("#304450", "#687C85"),
              "focus": ("#3E6179", "#FFF1BC" if v == "revision" else "#E6C27E"),
              "disabled": ("#4D5359", "#767D83")}
    inputs = {}
    for state, (fill, rim) in colors.items():
        im = Image.new("RGBA", (20, 16)); d = ImageDraw.Draw(im)
        d.rounded_rectangle((0, 0, 19, 15), radius=4, fill=rim)
        d.rounded_rectangle((2, 2, 17, 13), radius=3, fill=fill)
        inputs[state] = png(im)
    margins = [4,4,4,4] if v != "negative" else [11,4,11,4]
    return inputs, {"states": {name: name for name in inputs}, "margins": margins,
                    "sizes": [[38,18],[80,24],[120,30]], "content_margins": [5,3,5,3]}


_CASES = (
    Practice("lantern-resize", "local.resize@1", "透明提灯：交付两种尺寸",
             "用透明提灯原图测试按目标尺寸缩放，核对原件与透明通道。", "随项目提供的绘制样例。",
             "需要生成清楚的原比例缩略图或普通高分辨率资产下采样。", "原生像素放大需选 nearest；改变宽高比会拉伸。",
             ("打开源图确认透明和原尺寸 433×801。", "生成 108×200 候选，检查实用尺寸再决定采用。"),
             "仍从原图出发，只把目标规格改成 135×250；原 PNG 不变。", "把目标宽度改为 0，应拒绝。",
             "invalid_pipeline_input", (PILLOW_IMAGE,), _resize),
    Practice("native-gem-palette", "local.pixelize@1", "像素护符：按色板保持硬边",
             "从习作的二倍整数尺寸回到 24×24，限制可见色与透明级别。", "手绘几何像素 PNG，非模型生成。",
             "原生网格与少量颜色明确的图标、像素地块和调色。", "不能用这个操作替代原生像素绘制或修复不正确的轮廓。",
             ("检查 alpha 只有透明和全不透明。", "按 1× 与整数放大观察细边和高光，别用平滑预览判断。"),
             "只将色板的蓝色替换为深蓝，保持网格和高光。", "清空色板，应拒绝而不是猜色。",
             "invalid_pipeline_input", (("Pillow 采样与颜色概念", "https://pillow.readthedocs.io/en/stable/handbook/concepts.html"),), _pixel),
    Practice("gem-local-mask", "local.masked_composite@1", "只改护符上缘：蒙版外逐像素保持",
             "准备底图、替换候选和可写区，分别核对结果与原图。", "两张人工像素图和不透明灰度蒙版。",
             "模型或人工已有可投回原坐标的候选，只允许指定选择区改变。", "不同尺寸的重绘必须先显式配准；不能把观察区当成写入区。",
             ("黑色保持、白色写入，灰色只用于可控制的羽化。", "对照未合并的候选和完整 RGBA 文件，确认黑区内容相同。"),
             "再次改上缘高光，沿用同一底图和蒙版；不重新生成整图。", "蒙版向左裁去一列导致尺寸不符，应拒绝合成。",
             "invalid_pipeline_input", (PILLOW_IMAGE,), _mask),
    Practice("gem-held-peak", "sequence.edit@1", "护符脉冲：保留峰值事件并重定时",
             "四帧有序脉冲带峰值标记，按总时长重算帧延时。", "手工构造帧位置，提供真实 PNG 序列。",
             "已有帧需要删减、改时长或保留事件语义。", "不能创造缺失动作、自动纠正首尾缝或修复身份漂移。",
             ("按帧查看峰值标记，比较墙钟时间与帧表。", "检查导出的源帧字节没有变化。"),
             "去掉中间次要帧，保留峰值帧，将总时长改为 460ms；事件重新映射。", "同一帧索引重复，应拒绝含糊的顺序。",
             "invalid_pipeline_input", (("Godot SpriteFrames", GODOT_DOCS+"class_spriteframes.html"),), _sequence),
    Practice("clockwork-arm", "rig.cutout_bake@1", "切片机械臂：只改一处旋转关键帧",
             "从两个可编辑 PNG 部件、支点和父子关系烘焙已准备好的切片动作。", "两个手绘机械部件 PNG。",
             "具有明确支点、可接受刚性切片重复使用的角色或道具。", "不支持自动拆件、网格权重、IK 或遮挡区域补画。",
             ("确认部件锚点与绘制顺序。", "看烘焙帧和 rig.json 是否解释得出动作的变化。"),
             "只将手臂峰值从 -72°改到 -92°，其他部件和关键帧保持。", "让父子互指造成循环，应拒绝。",
             "invalid_pipeline_input", (("Godot 2D 骨骼层级概念", GODOT_DOCS+"class_skeleton2d.html"),), _rig),
    Practice("impact-shell", "vfx.procedural@1", "命中特效：飞尘、打击点和独立加色光",
             "三个实际渲染的阶段包含普通透明和加色、独立配色及事件。", "本地程序生成的确定性几何/柔光特效。",
             "需要快速做可返工的原型命中、尘和高光效果。", "预览合成不等于所有背景的加色实播；不是任意画风或复杂粒子编辑器。",
             ("播放预览，找到冲击和消散。", "在实际引擎用独立阶段文件与正确材料检查亮色。"),
             "仅改 hit 阶段的颜色；dust 和 light 的阶段 PNG 保持字节相同。", "让两个阶段同名，应拒绝。",
             "invalid_pipeline_input", (("Godot CanvasItemMaterial 混合语义", GODOT_DOCS+"class_canvasitemmaterial.html"),), _vfx),
    Practice("edge-road", "terrain.autotile@1", "四边地形：只换一种拼接片",
             "从同类地形的北东南西邻接掩码自动选片，输出实际 Tiled JSON 地图。", "手绘 16×16 规则图集。",
             "已有四边规则和切片，需在有限正交地图上验证地块拼接。", "混合角点、斜坡材质及复杂地图另验；四边规则不覆盖任意地形。",
             ("用 resolved_masks 确认每格选择，检查边缘和接缝。", "打开 Tiled 原生源继续布局，不需要重画全部图集。"),
             "只替换掩码 6 的图块，保持地图边数、其他图块和规则。", "删掉正在用的掩码 6，必须显式报缺规则。",
             "terrain_rule_missing", (("Tiled 地形与边角规则", "https://doc.mapeditor.org/en/stable/manual/terrain/"),), _terrain),
    Practice("night-ridge", "background.parallax@1", "远山与中景：两端位移和重铺",
             "在两个相机位置取景，并记录独立图层端点覆盖。", "人工夜景图层 PNG。",
             "角色会移动且需要保留美术分层与可复用视差参数。", "端点覆盖不保证中间每帧无接缝；要在实景检查。",
             ("对比 result.png 和 camera-end.png。", "切到中景单层，检查重复拼接边界和卷轴位移。"),
             "只改中景暗部，保留远山、相机和位移系数。", "给中景负位移系数，应拒绝超出支持范围的设置。",
             "invalid_pipeline_input", (("Godot Parallax2D", GODOT_DOCS+"class_parallax2d.html"),), _parallax),
    Practice("panel-focus", "ui.nine_slice@1", "按钮九宫格：只替换聚焦状态",
             "普通、按压、聚焦和禁用四张原图在三种实际尺寸伸缩。", "人工状态按钮 PNG 四张。",
             "目标需要保留边角、内容安全区和各状态的独立编辑源。", "几何预览不证明文字易读、键鼠焦点或游戏布局已经通过。",
             ("检查九宫格四角不拉伸及内容区留量。", "实际消费时用长文本和手柄/键盘重新验焦点可见。"),
             "只提亮 focus 的边框，其他状态和尺寸不动。", "把左右边距扩到超过源宽，应拒绝。",
             "invalid_pipeline_input", (("Godot StyleBoxTexture", GODOT_DOCS+"class_styleboxtexture.html"),), _ui),
)
_BY_ID = {case.id: case for case in _CASES}


def list_examples(method: str | None = None) -> list[dict]:
    """Public guide list; listing doesn't open or render source files."""
    return [case.public() for case in _CASES if method is None or case.method == method]


def load_example(id: str, variant: Variant = "normal") -> ExampleRun:
    if id not in _BY_ID:
        raise WorkbenchError(404, "example_not_found", "找不到该制作练习。")
    if variant not in ("normal", "revision", "negative"):
        raise WorkbenchError(422, "example_variant_invalid", "练习类型应为正常、局部返工或反例。")
    example = _BY_ID[id]
    inputs, params = example.factory(variant)
    return ExampleRun(example, variant, inputs, params)


def execute_example(id: str, variant: Variant = "normal"):
    """Run the same real pipeline registry used by the production worker."""
    example = load_example(id, variant)
    return execute(example.method, example.inputs, example.params)
