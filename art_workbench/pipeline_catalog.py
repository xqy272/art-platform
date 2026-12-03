"""Public JSON schemas for the deterministic pipeline registry."""
from __future__ import annotations

I={"type":"integer","minimum":0,"maximum":4096}
POS={"type":"integer","minimum":1,"maximum":4096}
TIME={"type":"integer","minimum":0,"maximum":120000}
SPAN={"type":"integer","minimum":1,"maximum":30000}
SEED={"type":"integer","minimum":0,"maximum":2147483647}
S={"type":"string","minLength":1,"maxLength":120}
N={"type":"number"}
B={"type":"boolean"}
COLOR={"type":"string","pattern":"^#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?$"}
ANCHOR={"type":"array","items":N,"minItems":2,"maxItems":2}
FRAMES={"type":"array","items":S,"minItems":1,"maxItems":240}
DURATIONS={"type":"array","items":{"type":"integer","minimum":11,"maximum":30000},"minItems":1,"maxItems":240}


def obj(properties,required=()):
    return {"type":"object","properties":properties,"required":list(required),"additionalProperties":False}


def arr(items,minimum=0,maximum=64):
    return {"type":"array","items":items,"minItems":minimum,"maxItems":maximum}


EVENTS=arr(obj({"name":S,"frame":I,"payload":{}},("name","frame")),maximum=100)

SCHEMAS={
    "local.refine@1": obj({"operation": {"type":"string","enum":["adjust","replace","retime","crop","resize","chroma","pixelize","stage_recipe","paint_cells"]},
                         "scope": {"type":"object"}, "settings": {"type":"object"}}, ("operation","scope","settings")),
    "local.resize@1":obj({"width":POS,"height":POS,"sampling":{"enum":["nearest","lanczos"]}},("width","height")),
    "local.canvas@1":obj({"width":POS,"height":POS,"fit":{"type":"string","enum":["contain","pad"]}},("width","height")),
    "local.adjust@1":obj({"brightness":N,"contrast":N,"saturation":N,"tint":COLOR,"replace":{"type":"object","additionalProperties":COLOR}}),
    "local.masked_composite@1":obj({}),
    "local.pixelize@1":obj({"width":POS,"height":POS,"palette":arr(COLOR,1,256),"alpha_threshold":{"type":"integer","minimum":0,"maximum":255}},("width","height","palette")),
    "local.chroma@1":obj({"key":{"enum":["green","white"]},"threshold":I,"softness":I,"despill":N}),
    "sequence.edit@1":obj({"frames":FRAMES,"durations_ms":DURATIONS,"target_duration_ms":SPAN,"select":arr(I,1,240),"loop":B,"anchor":ANCHOR,"events":EVENTS},("frames","durations_ms")),
    "sequence.sheet@1":obj({"cell_width":POS,"cell_height":POS,"count":POS,"durations_ms":DURATIONS,"columns":POS,"loop":B,"anchor":ANCHOR,"events":EVENTS,"frames":FRAMES}),
    "sequence.action_sheet@1":obj({"fps":{"type":"integer","minimum":1,"maximum":60}, "count":{"type":"integer","minimum":5,"maximum":8}}),
    "local.layers@1":obj({"width":POS,"height":POS,"background":COLOR,"layers":arr(obj({"input":S,"name":S,"x":N,"y":N,"opacity":N,"blend":{"enum":["normal"]}},("input",)),1,32)},("layers",)),
    "vfx.procedural@1":obj({"width":POS,"height":POS,"fps":POS,"duration_ms":SPAN,"loop":B,"anchor":ANCHOR,"events":EVENTS,
                           "stages":arr(obj({"id":S,"effect":{"enum":["hit","slash","dust","smoke","glow","embers"]},"start_ms":TIME,"duration_ms":SPAN,"blend":{"enum":["normal","add"]},"seed":SEED,"color":COLOR,"x":N,"y":N,"scale":N,"peak":N},("id","effect")),1,6)},("stages",)),
    "terrain.map@1":obj({"tile_width":POS,"tile_height":POS,"grid":arr(arr({"type":"integer","minimum":-1},1,256),1,256),
                          "collision_ids":arr(I,0,256),"collision_polygons":{"type":"object","additionalProperties":arr(ANCHOR,3,16)},
                          "overlays":arr(obj({"id":S,"grid":arr(arr({"type":"integer","minimum":-1},1,256),1,256),"opacity":N,"visible":B},("id","grid")),0,8),
                          "objects":arr(obj({"name":S,"role":S,"x":N,"y":N,"width":N,"height":N},("name","x","y")),0,256),
                          "edges":{"type":"object","additionalProperties":arr({"type":["string","integer"]},4,4)},"require_complete_masks":B,"masks":{"type":"object","additionalProperties":I},"name":S},("tile_width","tile_height","grid")),
    "terrain.autotile@1":obj({"tile_width":POS,"tile_height":POS,"terrain_grid":arr(arr(I,1,256),1,256),"rule_tiles":{"type":"object","additionalProperties":{"type":"object","additionalProperties":I}},"collision_ids":arr(I),"name":S},("tile_width","tile_height","terrain_grid","rule_tiles")),
    "background.parallax@1":obj({"width":POS,"height":POS,"camera":ANCHOR,"camera_end":ANCHOR,"background":COLOR,"layers":arr(obj({"id":S,"input":S,"x":N,"y":N,"factor_x":N,"factor_y":N,"repeat_x":B,"repeat_y":B},("id","input")),1,16)},("layers",)),
    "ui.nine_slice@1":obj({"states":{"type":"object","additionalProperties":S},"margins":arr(I,4,4),"content_margins":arr(I,4,4),"sizes":arr(arr(POS,2,2),1,12),"sampling":{"enum":["nearest","lanczos"]}},("states","margins","sizes")),
    "rig.cutout_bake@1":obj({"width":POS,"height":POS,"bones":arr(obj({"id":S,"parent":{"type":["string","null"]},"input":S,"pivot":ANCHOR,"x":N,"y":N,"angle_deg":N,"scale":N},("id",)),1,48),"tracks":{"type":"object","additionalProperties":arr(obj({"frame":I,"x":N,"y":N,"angle_deg":N},("frame",)),1,240)},"frame_count":POS,"durations_ms":DURATIONS,"loop":B,"anchor":ANCHOR,"events":EVENTS,"sampling":{"enum":["nearest","bicubic"]},"root_motion":{"enum":["in_place","data"]}},("bones","frame_count","durations_ms")),
    "character.clips@1":obj({"identity":S,"clips":arr(obj({"id":S,"action":S,"direction":S,"frames":FRAMES,"durations_ms":DURATIONS,"anchor":ANCHOR,"events":EVENTS,"loop":B,"root_motion":{"enum":["in_place","data"]},"source_note":S},("id","action","direction","frames","durations_ms")),1,64),"required_actions":arr(S),"required_directions":arr(S),"asymmetric":B},("identity","clips")),
    "source.checkout@1":obj({"manifest":{"type":"object"},"tool":S,"expected_hashes":{"type":"object","additionalProperties":S}}),
    "source.verify_return@1":obj({"checkout":{"type":"object"},"preserve":arr(S,0,260)},("checkout",)),
    "source.aseprite_import@1":obj({"required_tags":arr(S),"required_slices":arr(S),"required_palette":arr(COLOR,1,256),"anchor_slice":S}),
    "source.aseprite_export@1":obj({"width":POS,"height":POS,"layers":arr(obj({"name":S,"visible":B,"opacity":I},("name",)),1,48),
                     "frames":arr(obj({"duration_ms":SPAN,"cels":arr(obj({"layer":I,"input":S,"x":N,"y":N,"opacity":I},("layer","input")),0,48)},("duration_ms","cels")),1,240),
                     "palette":arr(COLOR,1,256),"tags":arr(obj({"name":S,"from":I,"to":I,"repeat":SPAN,"direction":I},("name","from","to"))),
                     "slices":arr(obj({"name":S,"keys":arr(obj({"frame":I,"bounds":arr(N,4,4),"center":arr(N,4,4),"pivot":ANCHOR},("frame","bounds")),1,240)},("name","keys")))},("layers","frames")),
    "source.tiled_import@1":obj({"map_key":{"type":"string","maxLength":200},"tileset_key":{"type":"string","maxLength":200},
                                 "atlas_key":{"type":"string","maxLength":200},"expected_unchanged":{"type":"object","additionalProperties":S}}),
    "export.godot@1":obj({"manifest":{"type":"object"},"name":S,"pixel":B}),
    "video.extract@1":obj({"start_ms":TIME,"duration_ms":SPAN,"fps":N,"max_width":POS,"max_height":POS,"loop":B,"anchor":ANCHOR,"events":EVENTS}),
    "vfx.effekseer@1":obj({"width":POS,"height":POS,"fps":POS,"loop":B,"anchor":ANCHOR,"events":EVENTS,"stages":arr(obj({"id":S,"preset":S,"duration_ms":SPAN,"source_start_ms":TIME,"source_duration_ms":SPAN,"fade_out_ms":TIME,"x_from":N,"y_from":N,"x_to":N,"y_to":N,"scale":N,"rotation_deg":N,"tint":COLOR,"seed":SEED},("id","preset","duration_ms")),1,6)},("stages",)),
}

SCHEMAS["vfx.effekseer_revise@1"]=obj({"changes":arr(obj(SCHEMAS["vfx.effekseer@1"]["properties"]["stages"]["items"]["properties"],("id",)),1,6)},("changes",))

DESCRIPTIONS={
    "local.refine@1":"固定版本上的原坐标选区、帧段、动作/方向、UI状态、图层、阶段与单元精修；生成候选并核对未修改文件。",
    "local.resize@1":"用明确采样缩放原图，原件字节随候选保留。",
    "local.canvas@1":"保持人物比例，缩小适配并补透明留白，或只扩展画布；原件保留，不拉伸或裁掉内容。",
    "local.adjust@1":"调整亮度、对比、饱和或精确色映射；未替换颜色时保留原alpha。",
    "local.masked_composite@1":"将实际重绘候选按灰度可写蒙版合回底图，黑区RGBA逐像素保持。",
    "local.pixelize@1":"显式最近邻分辨率和色板映射，不冒充原生像素生成。",
    "local.chroma@1":"绿/白底颜色键与去溢色，真实同色必须由protect蒙版保护。",
    "sequence.edit@1":"严格有序选帧、累积时长重定时、事件映射，未改帧保留原字节。",
    "sequence.sheet@1":"按明确网格拆精灵表，或将等画布PNG帧打包为表与时序清单。",
    "sequence.action_sheet@1":"对四列两行绿底动作表去底、按透明间隙拆分，输出指定帧数的候选和原表。",
    "local.layers@1":"按明确位置、不透明度和层序合成，源图层和配方独立保留。",
    "vfx.procedural@1":"参数化像素命中/斩击/尘土和柔光烟雾/闪光/余烬，独立阶段和混合语义可重开。",
    "terrain.map@1":"从地块图集与布局生成Tiled可编辑地图，检查明确邻接规则和碰撞地块。",
    "terrain.autotile@1":"根据同类地形的北东南西四边掩码选图集地块，缺规则就停止，不冒用不匹配边角。",
    "background.parallax@1":"分层视差和相机端点预览，报告非重复图层的漏底范围。",
    "ui.nine_slice@1":"为实际UI状态在多尺寸生成九宫格预览，保存边框和文字安全区。",
    "rig.cutout_bake@1":"对已经准备好的部件、支点和层级做刚性切片动画烘焙；无自动拆件、mesh、IK。",
    "character.clips@1":"按角色、动作和方向槽位组织真实帧，检查所要求组合，禁止自动镜像不对称外观。",
    "source.checkout@1":"按当前源指纹签出可编辑副本和依赖，生成可检查的往返清单。",
    "source.verify_return@1":"检查改稿缺依赖与保持范围，输出新候选包而不覆盖原版。",
    "source.aseprite_import@1":"读取普通RGBA、灰度和索引ASE逐帧图块、动作标签、色板、切片及支点；拒绝不能正确预览的特性。",
    "source.aseprite_export@1":"将显式图层、帧、标签、色板和切片写成可编辑的原生ASE二进制源。",
    "source.tiled_import@1":"导回有限正交Tiled JSON地图、单一PNG图集、多地块层、碰撞和标记，并保留原生改稿。",
    "export.godot@1":"确定性Godot静态/动画/九宫格资源与可信预览工程；事件可读，实际引擎验收单独记录。",
    "video.extract@1":"本地FFmpeg对MP4/WebM供片选帧，保存真实源PTS与时间基准，不把请求fps伪装源时刻。",
    "vfx.effekseer@1":"复用旧工作台锁定的Effekseer 1.70e与本地资源，保留阶段配方、源效果、贴图与许可。",
    "vfx.effekseer_revise@1":"仅重渲染明确变更的阶段；原配方中未变阶段按指纹复用已有PNG字节。",
}


def schema_for(method):
    return SCHEMAS[method]


def validate_params(method,params):
    """Validate the registry's JSON-schema subset before allocating images."""
    import math
    import re
    from .pipeline_common import bad
    def check(value,schema,path,depth=0):
        if depth>24: bad("参数嵌套超过24层。")
        types=schema.get("type",[])
        if isinstance(types,str): types=[types]
        predicates={"object":lambda:type(value) is dict,"array":lambda:type(value) is list,
                    "integer":lambda:type(value) is int,"number":lambda:type(value) is int or (type(value) is float and math.isfinite(value)),
                    "string":lambda:type(value) is str,"boolean":lambda:type(value) is bool,"null":lambda:value is None}
        if types and not any(predicates[k]() for k in types): bad(f"{path}类型不符合制作方法。")
        if "enum" in schema and value not in schema["enum"]: bad(f"{path}不在该方法支持的选项中。")
        if isinstance(value,dict):
            props=schema.get("properties",{})
            if set(schema.get("required",[]))-set(value): bad(f"{path}缺少必需字段。")
            for key,item in value.items():
                if not isinstance(key,str): bad("参数对象的键必须是字符串。")
                if key in props: check(item,props[key],path+"."+key,depth+1)
                elif schema.get("additionalProperties") is False: bad(f"{path}含未知字段：{key}")
                elif isinstance(schema.get("additionalProperties"),dict): check(item,schema["additionalProperties"],path+"."+key,depth+1)
        elif isinstance(value,list):
            if not schema.get("minItems",0)<=len(value)<=schema.get("maxItems",1024): bad(f"{path}数量超出方法范围。")
            for index,item in enumerate(value): check(item,schema.get("items",{}),path+f"[{index}]",depth+1)
        elif type(value) in (int,float):
            if (type(value) is float and not math.isfinite(value)) or value<schema.get("minimum",-math.inf) or value>schema.get("maximum",math.inf): bad(f"{path}数值超出方法范围。")
        elif isinstance(value,str):
            if any(0xD800<=ord(c)<=0xDFFF for c in value): bad(f"{path}包含不可编码字符。")
            if not schema.get("minLength",0)<=len(value)<=schema.get("maxLength",1000000): bad(f"{path}文字长度超出方法范围。")
            if "pattern" in schema and not re.fullmatch(schema["pattern"],value): bad(f"{path}文字格式不符合方法。")
    if method not in SCHEMAS: bad("该媒体制作方法不存在。", "method_unavailable")
    check(params,SCHEMAS[method],"params")
