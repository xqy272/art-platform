"""Typed character clip sets and editable rigid cut-out animation.

The rig method is deliberately bounded: it accepts prepared PNG parts, pivots,
an explicit hierarchy and keyframes. It does not pretend to infer missing body
parts, do mesh skinning, or replace a professional skeleton editor.
"""
from __future__ import annotations

import math
from PIL import Image

from .pipeline_common import (
    bad, fields, fingerprint, image, integer, json_bytes, number, sequence_files,
    size, slug, text, validate_sequence,
)


def multiply(a,b):
    aa,ab,ac,ad,ae,af=a;ba,bb,bc,bd,be,bf=b
    return (aa*ba+ab*bd,aa*bb+ab*be,aa*bc+ab*bf+ac,
            ad*ba+ae*bd,ad*bb+ae*be,ad*bc+ae*bf+af)


def transform(x,y,angle,scale=1):
    angle=math.radians(angle)
    c,s=math.cos(angle)*scale,math.sin(angle)*scale
    return (c,-s,x,s,c,y)


def inverse(a):
    aa,ab,ac,ad,ae,af=a
    determinant=aa*ae-ab*ad
    if abs(determinant)<1e-9: bad("骨骼变换不可逆。")
    return (ae/determinant,-ab/determinant,(ab*af-ae*ac)/determinant,
            -ad/determinant,aa/determinant,(ad*ac-aa*af)/determinant)


def _track_at(track,frame):
    if not track: return {}
    if frame<=track[0]["frame"]: return {k:v for k,v in track[0].items() if k!="frame"}
    if frame>=track[-1]["frame"]: return {k:v for k,v in track[-1].items() if k!="frame"}
    for left,right in zip(track,track[1:]):
        if left["frame"]<=frame<=right["frame"]:
            t=(frame-left["frame"])/(right["frame"]-left["frame"])
            return {key:left.get(key,0)+(right.get(key,0)-left.get(key,0))*t for key in ("x","y","angle_deg")}
    return {}


def rig_bake(inputs,params):
    fields(params,("width","height","bones","tracks","frame_count","durations_ms","loop","anchor","events","sampling","root_motion"),
           ("bones","frame_count","durations_ms"))
    w,h=size(params)
    count=integer(params["frame_count"],"烘焙帧数",1,240)
    if w*h*count>64_000_000: bad("骨骼烘焙超过6400万总像素。")
    bones=params["bones"]
    if not isinstance(bones,list) or not 1<=len(bones)<=48: bad("切片骨骼需要1至48个准备好的部件/节点。")
    by_id,parts,tracks={}, {},params.get("tracks",{})
    if not isinstance(tracks,dict): bad("骨骼轨道需要以骨骼ID为键。")
    for bone in bones:
        fields(bone,("id","parent","input","pivot","x","y","angle_deg","scale"),("id",))
        bid=slug(bone["id"],"骨骼ID")
        if bid in by_id: bad("骨骼ID不得重复。")
        number(bone.get("x",0),"骨骼X")
        number(bone.get("y",0),"骨骼Y")
        number(bone.get("angle_deg",0),"骨骼角度",-3600,3600)
        number(bone.get("scale",1),"骨骼缩放",.05,8)
        if bone.get("input"):
            part=image(inputs,bone["input"])
            pivot=bone.get("pivot",[part.width/2,part.height/2])
            if not isinstance(pivot,list) or len(pivot)!=2: bad("部件支点需要[x,y]。")
            for v in pivot: number(v,"部件支点")
            parts[bid]=(part,pivot)
        by_id[bid]=bone
    if set(tracks)-set(by_id): bad("动作轨道引用了不存在的骨骼。")
    for bid,track in tracks.items():
        if not isinstance(track,list) or not 1<=len(track)<=240: bad("每条轨道需要1至240个关键帧。")
        last=-1
        for key in track:
            fields(key,("frame","x","y","angle_deg"),("frame",))
            f=integer(key["frame"],"关键帧",0,count-1)
            if f<=last: bad("轨道关键帧必须严格递增。")
            last=f
            for k,v in key.items():
                if k!="frame": number(v,"轨道变换",-10000,10000)
    ordered=[]; visiting=set(); visited=set()
    def visit(bid):
        if bid in visiting: bad("骨骼层级存在循环。")
        if bid in visited: return
        visiting.add(bid)
        parent=by_id[bid].get("parent")
        if parent:
            if parent not in by_id: bad("骨骼父节点不存在。")
            visit(parent)
        visiting.remove(bid);visited.add(bid);ordered.append(bid)
    for bid in by_id: visit(bid)
    sampling=params.get("sampling","bicubic")
    if sampling not in ("nearest","bicubic"): bad("骨骼采样仅支持nearest或bicubic。")
    root_motion=params.get("root_motion","in_place")
    if root_motion not in ("in_place","data"): bad("根运动需要in_place或data。")
    durations=params["durations_ms"]
    validate_sequence([Image.new("RGBA",(w,h))]*count,durations)
    frames,root_positions=[],[]
    for frame_number in range(count):
        transforms={}
        for bid in ordered:
            bone=by_id[bid]; offset=_track_at(tracks.get(bid,[]),frame_number)
            own=transform(bone.get("x",0)+offset.get("x",0),bone.get("y",0)+offset.get("y",0),
                          bone.get("angle_deg",0)+offset.get("angle_deg",0),bone.get("scale",1))
            parent=bone.get("parent")
            transforms[bid]=multiply(transforms[parent],own) if parent else own
        canvas=Image.new("RGBA",(w,h))
        for bone in bones:
            bid=bone["id"]
            if bid not in parts: continue
            part,pivot=parts[bid]
            matrix=multiply(transforms[bid],transform(-pivot[0],-pivot[1],0))
            layer=part.transform((w,h),Image.Transform.AFFINE,inverse(matrix),
                                 Image.Resampling.NEAREST if sampling=="nearest" else Image.Resampling.BICUBIC)
            canvas.alpha_composite(layer)
        frames.append(canvas)
        root=next(bid for bid in ordered if not by_id[bid].get("parent"))
        root_positions.append([transforms[root][2],transforms[root][5]])
    files,metadata=sequence_files(frames,durations,loop=params.get("loop",True),anchor=params.get("anchor"),event_list=params.get("events"))
    files["rig.json"]=json_bytes(params)
    metadata.update(kind="rig",rig_file="rig.json",renderer="rigid-cutout@1",sampling=sampling,
                    bone_order=[bone["id"] for bone in bones],root_motion=root_motion,root_positions=root_positions,
                    limitations=["仅显式部件、父子变换和线性位置/角度轨道；无网格权重、自动拆件、IK或自动补画。",
                                 "足底、遮挡和换装的画面质量须实播审阅；rig.json和原部件均保留以便修改。"])
    return files,metadata


def character_set(inputs,params):
    fields(params,("identity","clips","required_actions","required_directions","asymmetric"),("identity","clips"))
    identity=text(params["identity"],"角色身份")
    clips=params["clips"]
    if not isinstance(clips,list) or not 1<=len(clips)<=64: bad("角色组需要1至64项动作/方向。")
    infos,files,seen=[],{},set()
    total_pixels=0
    for clip in clips:
        fields(clip,("id","action","direction","frames","durations_ms","anchor","events","loop","root_motion","source_note"),
               ("id","action","direction","frames","durations_ms"))
        cid=slug(clip["id"],"动作槽位ID")
        action=slug(clip["action"],"动作名");direction=slug(clip["direction"],"方向名")
        if cid in seen or any(c["action"]==action and c["direction"]==direction for c in infos): bad("角色动作/方向或槽位ID重复。")
        seen.add(cid)
        names=clip["frames"]
        if not isinstance(names,list) or not names or len(names)>240: bad("每个动作需要1至240帧。")
        images=[image(inputs,n) for n in names]
        total_pixels+=sum(im.width*im.height for im in images)
        if total_pixels>64_000_000: bad("角色组超过6400万总像素。")
        outputs,meta=sequence_files(images,clip["durations_ms"],loop=clip.get("loop",True),anchor=clip.get("anchor"),
                                    event_list=clip.get("events"),prefix=f"clips/{cid}/")
        for frame,original in zip(meta["frames"],names):
            outputs[frame["file"]]=inputs[original]
            frame["sha256"]=fingerprint(inputs[original])
        files.update(outputs)
        infos.append({**meta,"id":cid,"action":action,"direction":direction,"root_motion":clip.get("root_motion","in_place"),
                      "source_note":clip.get("source_note","")})
    actions=params.get("required_actions",[]);directions=params.get("required_directions",[])
    if not isinstance(actions,list) or not isinstance(directions,list): bad("必需动作和方向需要列表。")
    for name in actions+directions: slug(name,"必需槽位")
    missing=[{"action":a,"direction":d} for a in actions for d in directions if not any(i["action"]==a and i["direction"]==d for i in infos)]
    if missing: bad("角色组缺少必需动作/方向，不能作为完整组交付。", "character_slots_missing")
    files["character.json"]=json_bytes({"identity":identity,"clips":infos,"asymmetric":params.get("asymmetric",True)})
    files["result.png"]=files[infos[0]["primary_file"]]
    return files,{"kind":"character","width":infos[0]["width"],"height":infos[0]["height"],"primary_file":"result.png",
                  "identity":identity,"clips":infos,"asymmetric":params.get("asymmetric",True),
                  "limitations":["没有自动镜像方向或自动保证身份一致；不对称手持、脸部和动作语义须人审。"]}


_RIG={"character.clips@1":("角色动作与方向组",["frames..."],character_set),
      "rig.cutout_bake@1":("可编辑切片骨骼烘焙",["parts..."],rig_bake)}


def rig_methods():
    return [{"id":key,"title":title,"input_roles":roles,"available":True,"execution":"local","generative":False}
            for key,(title,roles,fn) in _RIG.items()]


def rig_dispatch(method,inputs,params):
    return _RIG[method][2](inputs,params) if method in _RIG else None
