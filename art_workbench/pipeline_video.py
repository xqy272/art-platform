"""Offline video supply with decoder PTS evidence and bounded PNG extraction."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from .pipeline_common import bad, fields, image, integer, number, sequence_files
from .installation import installation_root


def ffmpeg_executable():
    if configured := os.getenv("ART_WORKBENCH_FFMPEG"):
        executable = Path(configured).expanduser()
        return executable.resolve() if executable.is_absolute() and executable.is_file() else None
    bundled = installation_root() / "tools" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if bundled.is_file():
        return bundled
    found = shutil.which("ffmpeg")
    return Path(found).resolve() if found else None


def video_method():
    executable=ffmpeg_executable()
    return {"id":"video.extract@1","title":"供片抽帧与原流PTS","input_roles":["source"],
            "available":bool(executable),"execution":"local","generative":False,
            "reason":"已找到FFmpeg" if executable else "未安装FFmpeg"}


def extract(inputs,params):
    fields(params,("start_ms","duration_ms","fps","max_width","max_height","loop","anchor","events"))
    source=inputs.get("source")
    if not isinstance(source,bytes) or not 12<=len(source)<=96*1024*1024:
        bad("供片需要不超过96MiB的MP4或WebM文件。")
    if source[4:8]==b"ftyp": container="mov"
    elif source[:4]==b"\x1aE\xdf\xa3": container="matroska"
    else: bad("供片仅接受有可辨识容器的MP4或WebM。")
    exe=ffmpeg_executable()
    if not exe: bad("未找到FFmpeg；可先导入现成PNG帧。", "dependency_unavailable")
    start=integer(params.get("start_ms",0),"片段起点",0,120000)
    duration=integer(params.get("duration_ms",1000),"片段时长",100,10000)
    fps=number(params.get("fps",12),"抽帧频率",1,30)
    width=integer(params.get("max_width",1024),"最大输出宽",16,2048)
    height=integer(params.get("max_height",1024),"最大输出高",16,2048)
    if duration*fps/1000>240: bad("选择的片段超过240帧。")
    # Select retains the decoded frame's PTS; unlike an fps filter it does not
    # invent a regular-grid timestamp and call it source evidence.
    expression=(f"select='gte(t,{start/1000})*lt(t,{(start+duration)/1000})*"
                f"if(isnan(prev_selected_t),1,gte(t-prev_selected_t,{1/fps-1e-8}))',"
                "showinfo,"+f"scale=w='min(iw,{width})':h='min(ih,{height})':force_original_aspect_ratio=decrease")
    with tempfile.TemporaryDirectory(prefix="art-video-") as tmp:
        folder=Path(tmp); source_file=folder/"input.video";source_file.write_bytes(source)
        target=folder/"frame_%04d.png"
        args=[str(exe),"-nostdin","-hide_banner","-loglevel","info","-copyts","-threads","1","-max_alloc","67108864",
              "-protocol_whitelist","file,pipe","-f",container,"-i",str(source_file),"-map","0:v:0","-an",
              "-vf",expression,"-fps_mode","passthrough","-frames:v","241",str(target)]
        try:
            process=subprocess.run(args,capture_output=True,timeout=75,creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0)
        except (OSError,subprocess.TimeoutExpired): bad("供片抽帧未完成。请缩短片段或检查FFmpeg。", "video_decode_failed")
        stderr=process.stderr.decode("utf-8",errors="replace")
        if process.returncode: bad("FFmpeg无法解码这份供片或该区间。", "video_decode_failed")
        names=sorted(folder.glob("frame_*.png"))
        stamps=[]
        for line in stderr.splitlines():
            if "Parsed_showinfo" not in line or " pts:" not in line: continue
            match=re.search(r"\bn:\s*(\d+).*?\bpts:\s*(-?\d+).*?\bpts_time:([-0-9.eE+]+)",line)
            if match: stamps.append({"decoded_output_index":int(match[1]),"source_pts":int(match[2]),"source_time_seconds":float(match[3])})
        base=re.search(r"config in time_base:\s*(\d+)/(\d+)",stderr)
        if not names or len(names)>240 or len(stamps)!=len(names) or base is None:
            bad("未得到完整原流时间证据，无法发布为可追溯帧序列。", "video_pts_incomplete")
        raw={f"decoded/{index:04d}.png":path.read_bytes() for index,path in enumerate(names)}
        images=[image(raw,name) for name in raw]
        durations=[]
        for index,item in enumerate(stamps):
            delta=(stamps[index+1]["source_time_seconds"]-item["source_time_seconds"])*1000 if index+1<len(stamps) else 1000/fps
            durations.append(max(11,round(delta)))
        files,metadata=sequence_files(images,durations,loop=params.get("loop",True),anchor=params.get("anchor"),event_list=params.get("events"))
        metadata.update(source_video_time_base=[int(base[1]),int(base[2])],source_video_frames=stamps,
                        extraction={"start_ms":start,"duration_ms":duration,"fps_limit":fps,"actual_pts":True},
                        limitations=["末帧时长用抽帧间隔估计；其它帧间时长来自保留的源流PTS。",
                                     "抽帧并不保证动作相位、角色身份或循环成立，需另行选帧和审阅。"])
        for frame,stamp in zip(metadata["frames"],stamps): frame.update(stamp)
        return files,metadata
