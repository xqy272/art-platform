"""Reuse the existing pinned, offline Effekseer browser renderer."""
from __future__ import annotations

import json
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import struct
import tempfile

from .pipeline_common import bad, color, fields, fingerprint, image, integer, json_bytes, number, sequence_files, size, slug
from .installation import installation_root

PROJECT = installation_root()
WORKER = PROJECT / "effect_worker"


def runtime_directory(lock):
    if configured := os.getenv("ART_WORKBENCH_EFFEKSEER_RUNTIME"):
        return Path(configured).expanduser()
    return PROJECT / "tools" / lock["renderer"]


def _lock():
    try:
        return json.loads((WORKER/"runtime.lock.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def available():
    lock=_lock()
    if not lock or not shutil.which("node") or not (WORKER/"node_modules/playwright-core/package.json").is_file():
        return False
    runtime = runtime_directory(lock)
    return runtime.is_absolute() and all((runtime/name).is_file() for group in ("release","materials") for name in lock[group]["files"]) and \
           all((WORKER/name).is_file() for name in lock["sheets"])


def method():
    lock=_lock()
    return {"id":"vfx.effekseer@1","title":"固定Effekseer特效与阶段返工","input_roles":[],"available":available(),
            "execution":"local","generative":False,"presets":lock.get("presets",{}) if lock else {},
            "reason":"固定本地运行时已安装" if available() else "需已有Effekseer 1.70e、Node和浏览器渲染依赖"}


def _native_job(folder, lock, overrides):
    """Use pinned renderer code with an isolated, rehashed data-only allowlist."""
    from copy import deepcopy
    work_dir = folder / "effect_worker"
    work_dir.mkdir()
    host = folder / "tools" / lock["renderer"]
    paths = {*lock["materials"]["files"], *lock["release"]["files"]}
    for name in paths:
        target = host / name
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = overrides[name] if name in overrides else (runtime_directory(lock) / name).read_bytes()
        target.write_bytes(payload)
    recipe_lock = deepcopy(lock)
    for name, raw in overrides.items():
        if name not in lock["materials"]["files"]:
            bad("原生导回只能替换签出的特效和依赖。")
        if len(raw) > 16 * 1024 * 1024:
            bad("单份原生特效依赖最多16MiB。")
        suffix = Path(name).suffix.lower()
        if suffix == ".efkefc":
            _validate_native_dependencies(name, raw, lock["materials"]["files"])
        if suffix == ".png":
            with image({"source": raw}):
                pass
        recipe_lock["materials"]["files"][name] = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
    (work_dir / "render.cjs").write_bytes((WORKER / "render.cjs").read_bytes())
    (work_dir / "runtime.lock.json").write_bytes(json_bytes(recipe_lock))
    for name in recipe_lock["sheets"]:
        destination = work_dir / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes((WORKER / name).read_bytes())
    return work_dir / "render.cjs", recipe_lock


def _validate_native_dependencies(name, raw, allowed):
    from pathlib import PurePosixPath
    from .pipeline_common import portable
    if raw[:4] != b"EFKE" or raw[8:12] != b"INFO":
        bad("需要 Effekseer 原生可编辑 .efkefc 文件。", "invalid_effekseer_source")
    try:
        size, version, count = struct.unpack_from("<III", raw, 12)
        if size < 8 or size + 16 > len(raw) or version != 1710 or count > 256:
            raise ValueError()
        offset = 24
        for _ in range(count):
            _, _, length = struct.unpack_from("<III", raw, offset)
            offset += 12
            if not 1 <= length <= 320 or offset + length * 2 > size + 16:
                raise ValueError()
            value = raw[offset:offset + length * 2].decode("utf-16-le").removesuffix("\0")
            offset += length * 2
            relative = portable(value.replace("\\", "/"))
            if str(PurePosixPath(name).parent / relative) not in allowed:
                bad("原生效应引用未签出的依赖；请保留已登记贴图、材质和模型。", "source_dependency_missing")
        if offset != size + 16:
            raise ValueError()
    except (struct.error, ValueError, UnicodeError):
        bad("此 .efkefc 依赖表不属于已验证的 1.70e 结构。", "invalid_effekseer_source")


def render(inputs,params,*,reuse=None,native_overrides=None):
    fields(params,("width","height","fps","stages","loop","anchor","events"),("stages",))
    if not available(): bad("固定Effekseer运行时不完整，可先使用程序特效或导入既有源。", "dependency_unavailable")
    lock=_lock();w,h=size(params,(128,128));fps=integer(params.get("fps",20),"特效帧率",12,30)
    stages=params["stages"]
    if not isinstance(stages,list) or not 1<=len(stages)<=6: bad("Effekseer配方需要1至6个阶段。")
    normalized=[];names=set();count=0;durations=[]
    for s in stages:
        fields(s,("id","preset","duration_ms","source_start_ms","source_duration_ms","fade_out_ms","x_from","y_from","x_to","y_to","scale","rotation_deg","tint","seed"),
               ("id","preset","duration_ms"))
        sid=slug(s["id"],"阶段ID")
        if sid in names: bad("特效阶段ID不能重复。")
        names.add(sid)
        if s["preset"] not in lock["presets"]: bad("未登记的Effekseer预设。")
        duration=integer(s["duration_ms"],"阶段时长",100,3000)
        n=max(1,round(duration*fps/1000))
        defaults=lock["presets"][s["preset"]].get("defaults",{})
        stage={"x_from":0,"y_from":0,"x_to":s.get("x_from",0),"y_to":s.get("y_from",0),"scale":1,
               "rotation_deg":0,"seed":0,"source_start_ms":0,"source_duration_ms":duration,"fade_out_ms":0,
               **defaults,**s,"tint":s.get("tint","#FFFFFF").upper(),"count":n,"offset":count}
        for key in ("x_from","y_from","x_to","y_to"): number(stage[key],key,-.45,.45)
        number(stage["scale"],"尺寸",.15,2);number(stage["rotation_deg"],"角度",-180,180)
        integer(stage["seed"],"种子",0,2147483647)
        integer(stage["source_start_ms"],"源区间起点",0,6000)
        integer(stage["source_duration_ms"],"源区间时长",100,4000)
        integer(stage["fade_out_ms"],"淡出时长",0,duration-1)
        if stage["source_start_ms"]+stage["source_duration_ms"]>8000: bad("源预设区间终点不得超过8000ms。")
        if len(stage["tint"])!=7: bad("乘色需要#RRGGBB。")
        color(stage["tint"])
        normalized.append(stage);count+=n
        durations.extend([round((i+1)*duration/n)-round(i*duration/n) for i in range(n)])
    if count>240 or count*w*h>64_000_000: bad("特效超过240帧或6400万像素。")
    reused={}
    renders=[]
    for stage in normalized:
        supplied=(reuse or {}).get(stage["id"])
        if supplied is not None:
            if len(supplied)!=stage["count"]: bad("原阶段帧数与配方不一致。")
            for index,content in enumerate(supplied): reused[f"frames/{stage['offset']+index:04d}.png"]=content
        else: renders.append(stage)
    with tempfile.TemporaryDirectory(prefix="art-effekseer-") as tmp:
        folder=Path(tmp);job=folder/"job.json"
        job.write_bytes(json_bytes({"width":w,"height":h,"stages":renders}))
        env={k:v for k,v in os.environ.items() if k.upper() in ("SYSTEMROOT","WINDIR","PATH","PATHEXT","TEMP","TMP","COMSPEC","LOCALAPPDATA","PROGRAMFILES","PROGRAMFILES(X86)","PROGRAMW6432","PROGRAMDATA")}
        channel="msedge" if os.name=="nt" else "chrome"
        runner = WORKER / "render.cjs"
        if native_overrides:
            runner, lock = _native_job(folder, lock, native_overrides)
            env["NODE_PATH"] = str(WORKER / "node_modules")
        else:
            env["ART_WORKBENCH_EFFEKSEER_RUNTIME"] = str(runtime_directory(lock))
        if renders:
            try:
                process=subprocess.run([shutil.which("node"),str(runner),str(job),str(folder),channel],
                                       capture_output=True,timeout=90,env=env,creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0)
            except (OSError,subprocess.TimeoutExpired): bad("本地特效渲染器未完成输出。", "effect_render_failed")
            if process.returncode: bad("本地Effekseer未完成渲染，请检查固定依赖与浏览器。", "effect_render_failed")
        raw={f"frames/{i:04d}.png":reused[f"frames/{i:04d}.png"] if f"frames/{i:04d}.png" in reused else
             (folder/f"frame_{i:04d}.png").read_bytes() for i in range(count)}
        frames=[image(raw,key) for key in raw]
    files,metadata=sequence_files(frames,durations,loop=params.get("loop",False),anchor=params.get("anchor"),event_list=params.get("events"))
    for frame in metadata["frames"]:
        files[frame["file"]]=raw[frame["file"]]
        frame["sha256"]=fingerprint(raw[frame["file"]])
    runtime = runtime_directory(lock)
    for name in lock["materials"]["files"]:
        files["effekseer/"+name]=(native_overrides or {}).get(name, (runtime/name).read_bytes())
    for name in lock["sheets"]: files["effekseer/"+name]=(WORKER/name).read_bytes()
    for name in ("NOTICE.md","EFFEKSEER_LICENSE"):
        files["effekseer/"+name]=(WORKER/name).read_bytes()
    files["effekseer/runtime.lock.json"]=json_bytes(lock)
    files["effect-recipe.json"]=json_bytes({"renderer":lock["renderer"],"width":w,"height":h,"fps":fps,"stages":normalized})
    editable = sorted({lock["presets"][s["preset"]]["file"] for s in normalized if not lock["presets"][s["preset"]].get("sheet")})
    metadata.update(kind="effect",renderer=lock["renderer"],stages=normalized,effect_recipe_file="effect-recipe.json",
                    native_effect_files=["effekseer/" + name for name in editable],
                    source_notices=["effekseer/NOTICE.md","effekseer/EFFEKSEER_LICENSE"],
                    preserved_stage_ids=sorted((reuse or {}).keys()),
                    limitations=["固定浏览器渲染器烘焙透明预览；原生材质、折射及加色在引擎中的等价性需另验。"])
    for frame in metadata["frames"]:
        index=int(Path(frame["file"]).stem)
        frame["stage_id"]=next(s["id"] for s in normalized if s["offset"]<=index<s["offset"]+s["count"])
    return files,metadata


def revise(inputs,params):
    fields(params,("changes",),("changes",))
    try:
        recipe=json.loads(inputs["effect-recipe.json"])
        manifest=json.loads(inputs["manifest.json"])
    except (KeyError,ValueError,UnicodeError): bad("返工需要原效果配方、清单和帧文件。")
    if recipe.get("renderer")!=(_lock() or {}).get("renderer") or not isinstance(recipe.get("stages"),list):
        bad("原效果不是当前固定Effekseer配方。")
    changes=params["changes"]
    if not isinstance(changes,list) or not changes: bad("至少指定一个需要修改的阶段。")
    known={s["id"] for s in recipe["stages"]}
    patches={}
    for patch in changes:
        if not isinstance(patch,dict) or patch.get("id") not in known or patch["id"] in patches:
            bad("返工阶段ID未知或重复。")
        patches[patch["id"]]=patch
    stages=[];reuse={}
    for original in recipe["stages"]:
        clean={k:v for k,v in original.items() if k not in ("count","offset")}
        patch=patches.get(original["id"],{})
        stage={**clean,**patch}
        stages.append(stage)
        if stage==clean:
            group=[f for f in manifest.get("frames",[]) if f.get("stage_id")==original["id"]]
            contents=[]
            for frame in group:
                if frame.get("file") not in inputs or fingerprint(inputs[frame["file"]])!=frame.get("sha256"):
                    bad("未修改阶段的帧缺失或指纹已变化。", "source_version_changed")
                contents.append(inputs[frame["file"]])
            if len(contents)!=original["count"]: bad("原阶段帧数不完整。")
            reuse[original["id"]]=contents
    if len(reuse)==len(stages): bad("此次修改没有改变任何阶段参数。")
    offsets={};offset=0
    for stage in stages:
        count=max(1,round(stage["duration_ms"]*recipe["fps"]/1000))
        offsets[stage["id"]]=(offset,count);offset+=count
    mapped=[]
    for marker in manifest.get("events",[]):
        original=next((s for s in recipe["stages"] if s["offset"]<=marker["frame"]<s["offset"]+s["count"]),None)
        if original is None: bad("原事件不属于任何阶段。")
        start,count=offsets[original["id"]];local=marker["frame"]-original["offset"]
        if local>=count: bad("新阶段缩短后不再包含原事件帧，请先调整事件位置。", "effect_event_outside_stage")
        mapped.append({k:v for k,v in {**marker,"frame":start+local}.items() if k!="time_ms"})
    lock = _lock()
    runtime = runtime_directory(lock)
    overrides = {name: inputs["effekseer/" + name] for name in lock["materials"]["files"]
                 if "effekseer/" + name in inputs and inputs["effekseer/" + name] != (runtime / name).read_bytes()}
    files,metadata=render(inputs,{"width":recipe["width"],"height":recipe["height"],"fps":recipe["fps"],"stages":stages,
                                "loop":manifest.get("playback")=="loop","anchor":manifest.get("anchor"),"events":mapped},
                          reuse=reuse,native_overrides=overrides)
    metadata["event_time_changes"]=[{"name":before["name"],"from_ms":before.get("time_ms"),"to_ms":after["time_ms"]}
                                    for before,after in zip(manifest.get("events",[]),metadata["events"])
                                    if before.get("time_ms")!=after["time_ms"]]
    return files,metadata


def return_native(inputs, original):
    from .pipeline_common import finish
    lock = _lock()
    if not lock or not isinstance(original, dict):
        bad("原生特效渲染环境不可用。", "dependency_unavailable")
    try:
        recipe = json.loads(inputs["effect-recipe.json"])
    except (KeyError, ValueError, UnicodeError):
        bad("原生导回缺少签出时的效果配方。", "source_dependency_missing")
    runtime = runtime_directory(lock)
    overrides = {name: inputs["effekseer/" + name] for name in lock["materials"]["files"]
                 if inputs.get("effekseer/" + name) is not None and inputs["effekseer/" + name] != (runtime / name).read_bytes()}
    if not overrides:
        bad("未检测到原生特效或依赖的变化。", "effekseer_unchanged")
    stages = [{k: v for k, v in s.items() if k not in ("count", "offset")} for s in recipe["stages"]]
    timing = [{k: v for k, v in item.items() if k != "time_ms"} for item in original.get("events", [])]
    params = {"width": recipe["width"], "height": recipe["height"], "fps": recipe["fps"], "stages": stages,
              "loop": original.get("playback") == "loop", "anchor": original.get("anchor"), "events": timing}
    files, metadata = render(inputs, params, native_overrides=overrides)
    metadata["native_roundtrip"] = {"source_overrides": {k: fingerprint(v) for k, v in overrides.items()},
                                   "renderer": lock["renderer"], "baked_preview": True}
    return finish("vfx.effekseer_native_return@1", {}, params, files, metadata)
