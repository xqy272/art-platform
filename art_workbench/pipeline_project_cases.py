"""Two local acceptance cases using authored art fixtures.

These are repeatable production inputs, not new model imagery or art approval.
They exercise two stage-specific corrections and verify unchanged slots.
"""
from __future__ import annotations

from io import BytesIO
from PIL import Image, ImageDraw, ImageEnhance

from .pipeline_common import json_bytes, png
from .pipeline_media import execute
from .production_demos import hero, station_sky


def _button(size,bg,line,highlight):
    im=Image.new("RGBA",size)
    d=ImageDraw.Draw(im)
    w,h=size
    d.rounded_rectangle((0,0,w-1,h-1),radius=max(1,min(w,h)//5),fill=line)
    d.rounded_rectangle((2,2,w-3,h-3),radius=max(1,min(w,h)//6),fill=bg)
    d.line((max(3,w//6),3,w-max(4,w//6),3),fill=highlight)
    return png(im)


def _terrain_atlas(pixel):
    u=16 if pixel else 40
    variants=32 if pixel else 16
    im=Image.new("RGBA",(u*variants,u))
    for i in range(variants):
        mask=i%16;edge=(117,143,83,255)
        tile=Image.new("RGBA",(u,u),(41,67,59,255) if i>=16 else (38,77,66,255));d=ImageDraw.Draw(tile)
        d.rectangle((1,3,u-2,u-2),fill=(71,82,65,255) if i>=16 else (57,103,74,255))
        if not mask&1:d.line((0,0,u,0),fill=edge,width=1 if pixel else 3)
        if not mask&2:d.line((u-1,0,u-1,u),fill=edge,width=1 if pixel else 3)
        if not mask&4:d.line((0,u-1,u,u-1),fill=edge,width=1 if pixel else 3)
        if not mask&8:d.line((0,0,0,u),fill=edge,width=1 if pixel else 3)
        d.point((u//2,u//2),fill=(79,118,78,255))
        im.paste(tile,(i*u,0))
    return png(im)


def _foxcels(inputs):
    with Image.open(BytesIO(hero("idle", 0))) as src:
        fox = src.crop(src.getbbox())
        fox.thumbnail((86, 80), Image.Resampling.LANCZOS)
    # This fixture moves one silhouette to exercise playback and anchors.
    foxes={"idle":[(22,15),(22,13)],"run":[(10,15),(35,12),(53,15)],"jump":[(20,19),(41,0),(65,19)],
            "hit":[(24,14),(18,18)],"attack":[(15,15),(47,14)],"jump_adjusted":[(20,19),(41,-5),(65,19)]}
    for action,positions in foxes.items():
        for index,point in enumerate(positions):
            cell=Image.new("RGBA",(160,100));cell.alpha_composite(fox,point)
            inputs[f"fox-{action}-{index}"]=png(cell)
    return foxes


def _pixel_character(direction,action,phase,revision=False):
    im=Image.new("RGBA",(32,32));d=ImageDraw.Draw(im)
    ink="#1C2638";coat="#537887";cloth="#759A8D";face="#F1BC86";bright="#FFD477";shade="#AD7354"
    y=6 if action!="walk" or phase==0 else 5
    leg=4 if action=="walk" and phase else 2
    d.rectangle((10,y+7,21,y+18),fill=ink);d.rectangle((11,y+8,20,y+17),fill=coat)
    d.rectangle((12,y+17,14,y+20+leg),fill=ink);d.rectangle((17,y+17,19,y+22-leg//2),fill=ink)
    d.rectangle((10,y,21,y+9),fill=ink);d.rectangle((11,y+2,20,y+8),fill=face if direction!="north" else cloth)
    eyepoints={"south":[13,18],"east":[18,20],"west":[11,13],"north":[]}[direction]
    for x in eyepoints: d.point((x,y+5),fill=ink)
    d.rectangle((12,y,19,y+2),fill=cloth)
    arm={"north":10,"south":21,"east":22,"west":9}[direction]
    if action=="interact" and phase:arm+=2 if direction in ("south","east") else -2
    if revision and phase:arm-=2
    d.line((15,y+11,arm,y+13),fill=shade,width=2)
    d.rectangle((arm-2,y+12,arm+2,y+17),fill=ink);d.rectangle((arm-1,y+13,arm+1,y+16),fill=bright)
    return png(im)


def _horizontal():
    inputs={"landscape":station_sky(800, 440),
            "tiles":_terrain_atlas(False),"normal":_button((32,24),"#203642","#A6AA75","#CFBC83"),
            "focus":_button((32,24),"#34505C","#E6C17B","#FFE7AF"),
            "focus2":_button((32,24),"#34505C","#FFD188","#FFF0BA"),
            "pressed":_button((32,24),"#192D3A","#AF8650","#CAB179"),
            "disabled":_button((32,24),"#303846","#626673","#8B817D")}
    mid = Image.new("RGBA", (184, 220))
    draw = ImageDraw.Draw(mid)
    draw.rectangle((76, 79, 113, 215), fill="#354747")
    draw.rounded_rectangle((16, 9, 165, 131), radius=54, fill="#43666A")
    draw.ellipse((40, 60, 105, 133), fill="#527779")
    inputs["middle"] = png(mid)
    inputs["middle2"] = png(ImageEnhance.Brightness(mid).enhance(.78))
    foxes=_foxcels(inputs)
    def character(revision):
        names=[];refs={}
        for action in ("idle","run","jump","hit","attack"):
            provided="jump_adjusted" if revision and action=="jump" else action
            frames=[f"fox-{provided}-{i}" for i in range(len(foxes[provided]))]
            refs.update({f:f for f in frames})
            names.append({"id":action+"_right","action":action,"direction":"right","frames":frames,
                          "durations_ms":[110]*len(frames),"loop":action in ("idle","run"),"anchor":[80,92],
                          "events":[{"name":"land" if action=="jump" else "impact","frame":len(frames)-1}] if action in ("jump","attack") else [],
                          "source_note":"使用绘制的静态剪影测试时序和位移。"})
        return {"id":"actor2" if revision else "actor","base":"actor" if revision else None,"method":"character.clips@1","inputs":refs,
                "params":{"identity":"森林旅人","clips":names,"required_actions":["idle","run","jump","hit","attack"],"required_directions":["right"]}}
    def background(revision):
        return {"id":"background2" if revision else "background","base":"background" if revision else None,"method":"background.parallax@1",
                "inputs":{"sky":"landscape","mid":"middle2" if revision else "middle"},
                "params":{"width":704,"height":396,"camera_end":[96,0],"layers":[{"id":"far","input":"sky","factor_x":.18},
                          {"id":"middle","input":"mid","x":375,"y":105,"factor_x":.65}]}}
    def ui(revision):
        return {"id":"hud2" if revision else "hud","base":"hud" if revision else None,"method":"ui.nine_slice@1",
                "inputs":{"normal":"normal","focus":"focus2" if revision else "focus","pressed":"pressed","disabled":"disabled"},
                "params":{"states":{"normal":"normal","focus":"focus","pressed":"pressed","disabled":"disabled"},
                          "margins":[6,6,6,6],"sizes":[[72,30],[96,36],[144,42]],"content_margins":[8,6,8,6],"sampling":"lanczos"}}
    grid=[[0]*17,[0]*17]
    terrain={"id":"terrain","base":None,"method":"terrain.map@1","inputs":{"source":"tiles"},
             "params":{"tile_width":40,"tile_height":40,"grid":[[1]+grid[0][1:],grid[1]],"collision_ids":[0],"name":"forest floor",
                       "collision_polygons":{"1":[[0,40],[40,0],[40,40]]},
                       "overlays":[{"id":"grass_detail","grid":[[-1]*17,[-1]*9+[15]+[-1]*7],"opacity":0.7}],
                       "objects":[{"name":"forest entry","role":"spawn","x":45,"y":0}]}}
    vfx={"id":"vfx","base":None,"method":"vfx.procedural@1","inputs":{},"params":{"width":96,"height":96,"duration_ms":650,
         "fps":20,"stages":[{"id":"smoke","effect":"smoke","color":"#889B9E"},
           {"id":"flash","effect":"glow","start_ms":100,"duration_ms":300,"blend":"add","color":"#FFD474"},
           {"id":"embers","effect":"embers","start_ms":175,"duration_ms":400,"blend":"add","seed":9}],"events":[{"name":"impact","frame":4}]}}
    return {"id":"forest-sideview","name":"森林横版 · 引擎验证","width":704,"height":396,"pixel":False,
            "source":"按代码绘制的背景、角色剪影、特效、地块和 UI，用于验证引擎和返工。",
            "inputs":inputs,"steps":[character(False),background(False),terrain,vfx,ui(False),character(True),background(True),ui(True)],
            "engine_slots":{"backdrop":"background2","terrain":"terrain","actor":"actor2","effect":"vfx","hud":"hud2"},
            "placements":{"backdrop":[0,0],"terrain":[0,316],"actor":[170,154],"effect":[294,157],"hud":[516,-15]}}


def _topdown():
    inputs={"tiles":_terrain_atlas(True),"normal":_button((16,16),"#37495A","#758E8B","#A4B291"),
            "focus":_button((16,16),"#4B6170","#D9BA70","#FFE194"),"focus2":_button((16,16),"#4B6170","#EBCB7D","#FFE8AA"),
            "pressed":_button((16,16),"#283C4B","#A98552","#CFA76D"),"disabled":_button((16,16),"#3B454C","#697267","#828576")}
    for key,shadow in (("woods",False),("woods2",True)):
        background=Image.new("RGBA",(64,64),(27,53,58,255) if shadow else (41,72,66,255));d=ImageDraw.Draw(background)
        for x,y in ((7,8),(28,12),(47,19),(8,36),(30,39),(49,52),(21,56)):
            d.rectangle((x-2,y-2,x+2,y+2),fill="#476B58" if shadow else "#5E8469")
        inputs[key]=png(background)
    for direction in ("north","east","south","west"):
        for action in ("idle","walk","interact"):
            for phase in (0,1):
                inputs[f"{action}-{direction}-{phase}"]=_pixel_character(direction,action,phase)
    inputs["interact-north-corrected"]=_pixel_character("north","interact",1,True)
    def character(revision):
        refs={};clips=[]
        for direction in ("north","east","south","west"):
            for action in ("idle","walk","interact"):
                frames=[f"{action}-{direction}-0", "interact-north-corrected" if revision and action=="interact" and direction=="north" else f"{action}-{direction}-1"]
                refs.update({key:key for key in frames})
                clips.append({"id":action+"_"+direction,"action":action,"direction":direction,"frames":frames,
                              "durations_ms":[120,180],"anchor":[16,29],"loop":action!="interact",
                              "events":[{"name":"interact","frame":1}] if action=="interact" else []})
        return {"id":"actor2" if revision else "actor","base":"actor" if revision else None,"method":"character.clips@1","inputs":refs,
                "params":{"identity":"像素提灯旅人","clips":clips,"required_actions":["idle","walk","interact"],
                          "required_directions":["north","east","south","west"],"asymmetric":True}}
    def background(revision):
        return {"id":"background2" if revision else "background","base":"background" if revision else None,
                "method":"background.parallax@1","inputs":{"mid":"woods2" if revision else "woods"},
                "params":{"width":320,"height":240,"camera_end":[16,8],"layers":[{"id":"mid","input":"mid","factor_x":.5,
                                                                  "factor_y":.25,"repeat_x":True,"repeat_y":True}]}}
    def ui(revision):
        return {"id":"hud2" if revision else "hud","base":"hud" if revision else None,"method":"ui.nine_slice@1",
                "inputs":{"normal":"normal","focus":"focus2" if revision else "focus","pressed":"pressed","disabled":"disabled"},
                "params":{"states":{"normal":"normal","focus":"focus","pressed":"pressed","disabled":"disabled"},
                          "margins":[4,4,4,4],"sizes":[[50,20],[62,22],[82,26]],"content_margins":[5,3,5,3]}}
    grid=[[1 if x in (0,13) or y in (0,6) else 0 for x in range(14)] for y in range(7)]
    terrain={"id":"terrain","base":None,"method":"terrain.autotile@1","inputs":{"source":"tiles"},
             "params":{"tile_width":16,"tile_height":16,"terrain_grid":grid,
                       "rule_tiles":{"0":{str(i):i for i in range(16)},"1":{str(i):16+i for i in range(16)}},
                       "collision_ids":list(range(16,32)),"name":"woodland path"}}
    vfx={"id":"vfx","base":None,"method":"vfx.procedural@1","inputs":{},"params":{"width":40,"height":40,"duration_ms":600,
         "fps":20,"stages":[{"id":"dust","effect":"dust","color":"#B9BD8B","duration_ms":320,"seed":4},
                             {"id":"spark","effect":"hit","start_ms":220,"duration_ms":380,"color":"#FFD477"}],
         "events":[{"frame":5,"name":"interact"}]}}
    return {"id":"pixel-topdown","name":"像素俯视 · 提灯旅人","width":320,"height":240,"pixel":True,
            "source":"人工像素夹具；原生32×32、不对称装备、四方向三动作，不冒称生成或最终美术。",
            "inputs":inputs,"steps":[character(False),background(False),terrain,vfx,ui(False),character(True),background(True),ui(True)],
            "engine_slots":{"backdrop":"background2","terrain":"terrain","actor":"actor2","effect":"vfx","hud":"hud2"},
            "placements":{"backdrop":[0,0],"terrain":[12,80],"actor":[-26,3],"effect":[-7,32],"hud":[207,-12]}}


def project_cases():
    """Return two independent source/steps recipes, with stable local IDs.

    Each step.inputs maps its input role to a key in case.inputs; step.base
    names a previous candidate to revise, or None for a new workpiece.
    """
    return [_horizontal(),_topdown()]


def combined_project(case,results):
    """Assemble one Godot scene from *selected versions’* production outputs."""
    from .pipeline_export import _zip
    entries=[];files={}
    for slot,key in case["engine_slots"].items():
        result=results[key]
        export=execute("export.godot@1",result.files,{"manifest":result.metadata,"pixel":case["pixel"]})
        from io import BytesIO
        from zipfile import ZipFile
        with ZipFile(BytesIO(export.files["godot-project.zip"])) as archive:
            for name in archive.namelist():
                if name in ("project.godot","export-manifest.json"):continue
                data=archive.read(name)
                if name in ("preview.tscn","event_player.gd","terrain_player.gd","parallax_player.gd","effect_player.gd","animation.tres") or name.startswith("ui/") and name.endswith(".tres"):
                    data=data.replace(b"res://",f"res://sets/{slot}/".encode())
                files[f"sets/{slot}/{name}"]=data
        entries.append((slot,f"res://sets/{slot}/preview.tscn"))
    ident=case["id"];w=case["width"];h=case["height"]
    scene=f'[gd_scene load_steps={len(entries)+1} format=3]\n\n'
    for i,(slot,ref) in enumerate(entries,1):scene+=f'[ext_resource type="PackedScene" path="{ref}" id="{i}"]\n'
    scene+='\n[node name="ProjectAcceptance" type="Node2D"]\n'
    if case["pixel"]:scene+='texture_filter = 1\n'
    for i,(slot,ref) in enumerate(entries,1):
        x,y=case["placements"][slot]
        if slot=="hud":
            scene+=f'\n[node name="hud" parent="." instance=ExtResource("{i}")]\noffset_left = {float(x)}\noffset_top = {float(y)}\n'
        else:
            scene+=f'\n[node name="{slot}" type="Node2D" parent="."]\nposition = Vector2({x}, {y})\n\n[node name="AssetScene" parent="{slot}" instance=ExtResource("{i}")]\n'
    files["acceptance.tscn"]=scene.encode()
    files["project.godot"]=(f'config_version=5\n\n[application]\nconfig/name="{ident}"\nrun/main_scene="res://acceptance.tscn"\n'+
        f'\n[display]\nwindow/size/viewport_width={w}\nwindow/size/viewport_height={h}\n'+
        '\n[rendering]\nrenderer/rendering_method="gl_compatibility"\nrenderer/rendering_method.mobile="gl_compatibility"\n').encode()
    files["fixture-manifest.json"]=json_bytes({"id":ident,"source":case["source"],"pixel":case["pixel"],"slots":case["engine_slots"]})
    return _zip(files)
