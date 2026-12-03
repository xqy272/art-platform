"""Editable layers, bounded procedural effects, map and UI production."""
from __future__ import annotations

from io import BytesIO
import math
import random
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .pipeline_common import (
    bad, color, fields, fingerprint, image, integer, json_bytes, number, png,
    sequence_files, size, slug, text,
)


def layers(inputs, params):
    fields(params, ("width", "height", "layers", "background"), ("layers",))
    width, height = size(params)
    entries = params["layers"]
    if not isinstance(entries, list) or not 1 <= len(entries) <= 32:
        bad("合层需要1至32个有序图层。")
    canvas = Image.new("RGBA", (width, height), color(params.get("background", "#00000000")))
    manifest, files = [], {}
    for index, entry in enumerate(entries):
        fields(entry, ("input", "x", "y", "opacity", "blend", "name"), ("input",))
        source = image(inputs, entry["input"])
        x = integer(entry.get("x", 0), "图层X", -4096, 4096)
        y = integer(entry.get("y", 0), "图层Y", -4096, 4096)
        opacity = number(entry.get("opacity", 1), "图层不透明度", 0, 1)
        blend = entry.get("blend", "normal")
        if blend != "normal":
            bad("静态合层仅支持普通透明；加色特效应保留分层混合语义。")
        layer = source.copy()
        if opacity != 1:
            layer.putalpha(layer.getchannel("A").point(lambda a: round(a*opacity)))
        canvas.alpha_composite(layer, (x, y))
        name = f"layers/{index:02d}.png"
        files[name] = inputs[entry["input"]]
        manifest.append({"file": name, "name": entry.get("name", entry["input"]), "x": x, "y": y,
                         "opacity": opacity, "blend": blend})
    files["result.png"] = png(canvas)
    files["layers.json"] = json_bytes(manifest)
    return files, {"kind": "layers", "width": width, "height": height, "primary_file": "result.png", "layers": manifest}


def _vfx_frame(stage, index, count, dimensions):
    w, h = dimensions
    frame = Image.new("RGBA", dimensions)
    draw = ImageDraw.Draw(frame)
    kind = stage["effect"]
    rgba = color(stage.get("color", "#FFC56A"))
    rng = random.Random(stage.get("seed", 0))
    t = index / max(1, count-1)
    x = number(stage.get("x", .5), "特效横坐标", 0, 1)*w
    y = number(stage.get("y", .5), "特效纵坐标", 0, 1)*h
    scale = number(stage.get("scale", 1), "特效尺寸", .1, 3)
    peak = number(stage.get("peak", .25), "峰值位置", .05, .95)
    envelope = max(0, min(t/peak, (1-t)/(1-peak)))
    if kind in ("hit", "slash", "dust"):
        alpha = round(rgba[3]*envelope)
        radius = max(1, round(min(w, h)*(.04+.23*t)*scale))
        if kind == "hit":
            points = []
            for n in range(16):
                angle = n*math.pi/8
                r = radius if n % 2 == 0 else radius*.28
                points.append((round(x+math.cos(angle)*r), round(y+math.sin(angle)*r)))
            draw.polygon(points, fill=(*rgba[:3], alpha))
        elif kind == "slash":
            thickness = max(1, round(radius*(1-t)*.35))
            draw.arc((round(x-radius), round(y-radius), round(x+radius), round(y+radius)),
                     round(-130+80*t), round(30+80*t), fill=(*rgba[:3], alpha), width=thickness)
        else:
            for n in range(9):
                dx, dy = (rng.random()-.5)*w*.6, -rng.random()*h*.25
                r = max(1, round(radius*(.1+rng.random()*.15)))
                px, py = round(x+dx*t), round(y+dy*t)
                draw.rectangle((px-r, py-r, px+r, py+r), fill=(*rgba[:3], alpha))
    elif kind in ("smoke", "glow", "embers"):
        if kind == "embers":
            for n in range(18):
                dx, dy = (rng.random()-.5)*w*.7, -rng.random()*h*.5
                r = max(1, round(min(w, h)*.01*scale))
                px, py = x+dx*t, y+dy*t
                draw.ellipse((px-r, py-r, px+r, py+r), fill=(*rgba[:3], round(rgba[3]*envelope)))
            alpha = frame.getchannel("A").filter(ImageFilter.GaussianBlur(max(.5, min(w,h)/180)))
            frame = Image.new("RGBA",dimensions,rgba);frame.putalpha(alpha)
        else:
            radius = min(w, h)*(.03+.23*t)*scale
            shift = -h*.15*t if kind == "smoke" else 0
            draw.ellipse((x-radius, y+shift-radius, x+radius, y+shift+radius),
                         fill=(*rgba[:3], round(rgba[3]*envelope)))
            alpha = frame.getchannel("A").filter(ImageFilter.GaussianBlur(max(.5, radius*.3)))
            frame = Image.new("RGBA",dimensions,rgba);frame.putalpha(alpha)
    else:
        bad("特效类型支持hit、slash、dust、smoke、glow或embers。")
    return frame


def vfx(inputs, params):
    fields(params, ("width", "height", "fps", "duration_ms", "stages", "loop", "anchor", "events"), ("stages",))
    w, h = size(params, (128, 128))
    fps = integer(params.get("fps", 20), "帧率", 1, 60)
    duration = integer(params.get("duration_ms", 800), "总时长", 50, 10000)
    count = max(1, round(duration*fps/1000))
    if count > 240 or count*w*h > 64_000_000:
        bad("特效最多240帧、总像素6400万。")
    stages = params["stages"]
    if not isinstance(stages, list) or not 1 <= len(stages) <= 6:
        bad("特效需要1至6个独立阶段。")
    outputs = [Image.new("RGBA", (w, h)) for _ in range(count)]
    files, stage_meta, ids = {}, [], set()
    stage_pixels=0
    additive = False
    for stage in stages:
        fields(stage, ("id", "effect", "start_ms", "duration_ms", "blend", "seed", "color", "x", "y", "scale", "peak"),
               ("id", "effect"))
        sid = slug(stage["id"], "阶段ID")
        if sid in ids:
            bad("特效阶段ID不得重复。")
        ids.add(sid)
        start_ms = integer(stage.get("start_ms", 0), "阶段起点", 0, duration-1)
        span = integer(stage.get("duration_ms", duration-start_ms), "阶段时长", 1, duration-start_ms)
        start = min(count-1, round(start_ms*count/duration))
        length = max(1, min(count-start, round(span*count/duration)))
        stage_pixels+=length*w*h
        if stage_pixels>64_000_000: bad("独立阶段总计不得超过6400万像素。")
        blend = stage.get("blend", "normal")
        if blend not in ("normal", "add"):
            bad("特效混合仅支持normal和add；折射不能等价烘焙。")
        if stage["effect"] not in ("hit", "slash", "dust", "smoke", "glow", "embers"):
            bad("未知程序特效类型。")
        if "seed" in stage:
            integer(stage["seed"], "特效种子", 0, 2147483647)
        stage_names = []
        for index in range(length):
            frame = _vfx_frame(stage, index, length, (w, h))
            name = f"stages/{sid}/{index:04d}.png"
            stage_names.append(name)
            files[name] = png(frame)
            if blend == "normal":
                outputs[start+index].alpha_composite(frame)
            else:
                # Display a black-background additive approximation only. The
                # actual layer and blend flag are retained for engine playback.
                alpha = frame.getchannel("A")
                rgb = ImageChops.multiply(frame.convert("RGB"), Image.merge("RGB", (alpha, alpha, alpha)))
                base = outputs[start+index]
                added = ImageChops.add(base.convert("RGB"), rgb)
                added.putalpha(ImageChops.lighter(base.getchannel("A"), alpha))
                outputs[start+index] = added
                additive = True
        stage_meta.append({**stage, "start_frame": start, "frame_count": length, "frames": stage_names,
                           "blend": blend, "hashes": [fingerprint(files[n]) for n in stage_names]})
    # Cumulative boundaries avoid rounding the duration independently per frame.
    durations = [round((i+1)*duration/count)-round(i*duration/count) for i in range(count)]
    seq, metadata = sequence_files(outputs, durations, loop=params.get("loop", False), anchor=params.get("anchor"),
                                   event_list=params.get("events"))
    files.update(seq)
    metadata.update(kind="effect", stages=stage_meta, renderer="bounded-pillow-vfx@1", pixel_effects=["hit","slash","dust"],
                    preview_background="black approximation" if additive else "transparent",
                    limitations=(["加色层必须按stages混合；合成预览不等价于所有背景下的普通alpha。"] if additive else [])
                    + ["程序几何特效属于明确的小范围方法，不等同于Effekseer完整创作或任意画风生成。"])
    return files, metadata


def tilemap(inputs, params):
    fields(params, ("tile_width", "tile_height", "grid", "collision_ids", "collision_polygons", "overlays", "objects",
                    "edges", "require_complete_masks", "masks", "name"),
           ("tile_width", "tile_height", "grid"))
    atlas = image(inputs)
    tw, th = integer(params["tile_width"], "地块宽", 1, 512), integer(params["tile_height"], "地块高", 1, 512)
    if atlas.width % tw or atlas.height % th:
        bad("地块图集必须与单元尺寸整除。")
    cols, count = atlas.width//tw, (atlas.width//tw)*(atlas.height//th)
    grid = params["grid"]
    if not isinstance(grid, list) or not grid or len(grid) > 256 or not isinstance(grid[0], list) or not grid[0] or len(grid[0]) > 256:
        bad("地图需要最多256×256的矩形地块索引表。")
    width = len(grid[0])
    if any(not isinstance(row, list) or len(row) != width for row in grid):
        bad("地图行宽必须一致。")
    if width*tw*len(grid)*th > 16_000_000 or max(width*tw, len(grid)*th) > 8192:
        bad("地图预览超过8192边长或1600万像素。")
    for row in grid:
        for tile in row:
            integer(tile, "地块索引（-1为空）", -1, count-1)
    edge_def = params.get("edges", {})
    if not isinstance(edge_def, dict):
        bad("邻接规则必须是地块ID到北东南西四边的对象。")
    edge_map = {}
    for key, edges in edge_def.items():
        try:
            tile = int(key)
        except (ValueError, TypeError):
            bad("邻接规则的地块ID必须是数字。")
        integer(tile, "邻接地块ID", 0, count-1)
        if not isinstance(edges, list) or len(edges) != 4 or any(type(v) not in (str,int) for v in edges):
            bad("每项邻接规则需要北、东、南、西四条边。")
        edge_map[tile] = edges
    mismatches = []
    for y, row in enumerate(grid):
        for x, tile in enumerate(row):
            if tile < 0 or tile not in edge_map:
                continue
            for dx,dy,a,b in ((1,0,1,3),(0,1,2,0)):
                if x+dx < width and y+dy < len(grid):
                    other = grid[y+dy][x+dx]
                    if other in edge_map and edge_map[tile][a] != edge_map[other][b]:
                        mismatches.append({"at":[x,y], "neighbor":[x+dx,y+dy], "tiles":[tile,other]})
    if mismatches:
        bad("地图包含不匹配的地块邻边，请修改规则或布局。", "terrain_adjacency_conflict")
    masks = params.get("masks", {})
    if not isinstance(masks, dict) or any(not str(k).isdigit() for k in masks):
        bad("地形覆盖表使用0至15的四边掩码作为键。")
    for mask, tile in masks.items():
        integer(int(mask), "邻边掩码", 0, 15)
        integer(tile, "邻边地块ID", 0, count-1)
    missing = sorted(set(range(16))-set(map(int,masks)))
    if params.get("require_complete_masks", False) and missing:
        bad("四边地形规则未覆盖全部16种邻接。", "terrain_coverage_incomplete")
    collision_ids = params.get("collision_ids", [])
    if not isinstance(collision_ids, list):
        bad("碰撞地块ID需要列表。")
    for tile in collision_ids:
        integer(tile, "碰撞地块ID", 0, count-1)
    collision_polygons=params.get("collision_polygons",{})
    if not isinstance(collision_polygons,dict) or len(collision_polygons)>256:
        bad("按地块保存的碰撞多边形最多256项。")
    for key,polygon in collision_polygons.items():
        if not isinstance(key,str) or not key.isascii() or not key.isdecimal(): bad("碰撞地块索引应写成十进制。")
        integer(int(key),"碰撞地块索引",0,count-1)
        if not isinstance(polygon,list) or not 3<=len(polygon)<=16:bad("碰撞多边形需要3至16个顶点。")
        for point in polygon:
            if not isinstance(point,list) or len(point)!=2:bad("碰撞顶点需要[x,y]。")
            number(point[0],"矩形内横坐标",0,tw);number(point[1],"矩形内纵坐标",0,th)
        crosses=[]
        for i,(ax,ay) in enumerate(polygon):
            bx,by=polygon[(i+1)%len(polygon)];cx,cy=polygon[(i+2)%len(polygon)]
            crosses.append((bx-ax)*(cy-by)-(by-ay)*(cx-bx))
        if not (all(c>0 for c in crosses) or all(c<0 for c in crosses)):
            bad("碰撞多边形应为不交叉、非退化的凸多边形。")
    overlays=params.get("overlays",[])
    if not isinstance(overlays,list) or len(overlays)>8 or len(grid)*width*(1+len(overlays))>131_072:
        bad("地图叠层不得超过8层或131072个总单元。")
    extra=[];unique={"terrain"}
    for entry in overlays:
        fields(entry,("id","grid","opacity","visible"),("id","grid"))
        mid=slug(entry["id"],"地图层名")
        if mid in unique:bad("地图层名不得重复。")
        unique.add(mid);overlay=entry["grid"]
        if not isinstance(overlay,list) or len(overlay)!=len(grid) or any(not isinstance(row,list) or len(row)!=width for row in overlay):
            bad("叠层应与地形层使用同样的地图网格。")
        for row in overlay:
            for tile in row:integer(tile,"叠层地块索引",-1,count-1)
        visible=entry.get("visible",True)
        if type(visible) is not bool:bad("地图层可见性需要布尔值。")
        extra.append({"id":mid,"grid":overlay,"opacity":number(entry.get("opacity",1),"地图层不透明度",0,1),"visible":visible})
    objects=params.get("objects",[])
    if not isinstance(objects,list) or len(objects)>256:bad("地图需要最多256个标记或对象。")
    object_items=[]
    for index,item in enumerate(objects,1):
        fields(item,("name","role","x","y","width","height"),("name","x","y"))
        name=text(item["name"],"对象名");role=text(item.get("role","marker"),"对象用途")
        x=number(item["x"],"地图对象X",-8192,8192);y=number(item["y"],"地图对象Y",-8192,8192)
        ow=number(item.get("width",0),"地图对象宽度",0,8192);oh=number(item.get("height",0),"地图对象高度",0,8192)
        object_items.append({"id":index,"name":name,"type":role,"x":x,"y":y,"width":ow,"height":oh,"rotation":0,
                             "visible":True,**({"point":True} if not ow and not oh else {})})
    preview = Image.new("RGBA", (width*tw, len(grid)*th))
    layer_specs=[{"id":"terrain","grid":grid,"opacity":1.0,"visible":True}]+extra
    for entry in layer_specs:
        if not entry["visible"]:continue
        for y,row in enumerate(entry["grid"]):
            for x,tile in enumerate(row):
                if tile>=0:
                    sprite=atlas.crop(((tile%cols)*tw,(tile//cols)*th,(tile%cols+1)*tw,(tile//cols+1)*th))
                    if entry["opacity"]!=1:sprite.putalpha(sprite.getchannel("A").point(lambda a:round(a*entry["opacity"])))
                    preview.alpha_composite(sprite,(x*tw,y*th))
    tiles=[]
    for tile in sorted(set(collision_ids)|set(map(int,collision_polygons))):
        polygon=collision_polygons.get(str(tile))
        shape={"id":1,"name":"collision","type":"","visible":True,"x":0,"y":0,"width":tw,"height":th,"rotation":0}
        if polygon:shape.update(polygon=[{"x":x,"y":y} for x,y in polygon],width=0,height=0)
        tiles.append({"id":tile,"objectgroup":{"type":"objectgroup","objects":[shape]}})
    tsj = {"type":"tileset", "version":"1.10", "tiledversion":"1.12.2", "name":params.get("name","terrain"),
           "tilewidth":tw,"tileheight":th,"tilecount":count,"columns":cols,"spacing":0,"margin":0,
           "image":"tiles.png","imagewidth":atlas.width,"imageheight":atlas.height,"tiles":tiles,
           "properties":[{"name":"art_workbench_edge_rules","type":"string","value":json_bytes(edge_def).decode().strip()}]}
    map_layers=[{"id":index,"type":"tilelayer","name":entry["id"],"x":0,"y":0,"width":width,"height":len(grid),
                 "opacity":entry["opacity"],"visible":entry["visible"],"data":[tile+1 for row in entry["grid"] for tile in row]}
                for index,entry in enumerate(layer_specs,1)]
    if object_items:map_layers.append({"id":len(map_layers)+1,"type":"objectgroup","name":"markers","opacity":1,"visible":True,
                                       "x":0,"y":0,"objects":object_items})
    tmj = {"type":"map","version":"1.10","tiledversion":"1.12.2","orientation":"orthogonal","renderorder":"right-down",
           "width":width,"height":len(grid),"tilewidth":tw,"tileheight":th,"infinite":False,
           "nextlayerid":len(map_layers)+1,"nextobjectid":len(object_items)+1,"layers":map_layers,
           "tilesets":[{"firstgid":1,"source":"terrain.tsj"}]}
    files = {"result.png":png(preview), "tiled/tiles.png":inputs["source"], "tiled/terrain.tsj":json_bytes(tsj),
             "tiled/map.tmj":json_bytes(tmj), "terrain-rules.json":json_bytes({"edges":edge_def,"masks":masks})}
    return files, {"kind":"tilemap","width":preview.width,"height":preview.height,"primary_file":"result.png",
                   "tile_size":[tw,th],"grid":grid,"tile_columns":cols,"collision_ids":collision_ids,
                   "collision_polygons":collision_polygons,"map_layers":layer_specs,"map_objects":object_items,
                   "edge_rules":edge_def,"missing_edge_masks":missing,"tiled_map":"tiled/map.tmj",
                   "limitations":["邻接只校验已提供规则；画面接缝、坡角和实际通行仍须实景审阅。"]}


def autotile(inputs,params):
    fields(params,("tile_width","tile_height","terrain_grid","rule_tiles","collision_ids","name"),
           ("tile_width","tile_height","terrain_grid","rule_tiles"))
    terrain=params["terrain_grid"];rules=params["rule_tiles"]
    if not isinstance(terrain,list) or not terrain or not isinstance(terrain[0],list) or not terrain[0] or not isinstance(rules,dict):
        bad("自动铺图需要地形矩形和每种地形的四边掩码映射。")
    width=len(terrain[0])
    if width>256 or len(terrain)>256 or any(not isinstance(row,list) or len(row)!=width for row in terrain):
        bad("地形地图必须是最多256×256的矩形。")
    for row in terrain:
        for value in row: integer(value,"地形类型",0,255)
    output=[];used=[]
    for y,row in enumerate(terrain):
        resolved=[]
        for x,kind in enumerate(row):
            mask=0
            for bit,(dx,dy) in enumerate(((0,-1),(1,0),(0,1),(-1,0))):
                if 0<=x+dx<width and 0<=y+dy<len(terrain) and terrain[y+dy][x+dx]==kind: mask|=1<<bit
            rule=rules.get(str(kind),{})
            if not isinstance(rule,dict) or str(mask) not in rule:
                bad(f"地形{kind}缺少邻接掩码{mask}，未发布不完整地图。", "terrain_rule_missing")
            resolved.append(integer(rule[str(mask)],"规则地块ID",0,65535));used.append({"at":[x,y],"terrain":kind,"mask":mask})
        output.append(resolved)
    result,meta=tilemap(inputs,{"tile_width":params["tile_width"],"tile_height":params["tile_height"],"grid":output,
                               "collision_ids":params.get("collision_ids",[]),"name":params.get("name","terrain")})
    result["terrain-rules.json"]=json_bytes({"terrain_grid":terrain,"rule_tiles":rules,"resolved":used,"mask_order":"north,east,south,west"})
    meta.update(terrain_grid=terrain,rule_tiles=rules,resolved_masks=used,autotile_model="four-edge-same-terrain@1")
    return result,meta


def parallax(inputs, params):
    fields(params, ("width", "height", "layers", "camera", "camera_end", "background"), ("layers",))
    w,h = size(params)
    entries = params["layers"]
    if not isinstance(entries,list) or not 1 <= len(entries) <= 16:
        bad("视差需要1至16层明确素材。")
    camera = params.get("camera", [0,0])
    end = params.get("camera_end", camera)
    for v in (camera,end):
        if not isinstance(v,list) or len(v)!=2:
            bad("相机位置需要[x,y]。")
        for coordinate in v:
            number(coordinate,"相机坐标",-100000,100000)
    backgrounds, infos, files = [], [], {}
    for entry in entries:
        fields(entry,("id","input","x","y","factor_x","factor_y","repeat_x","repeat_y"),("id","input"))
        sid=slug(entry["id"],"视差层ID")
        if any(info["id"]==sid for info in infos): bad("视差层ID不能重复。")
        im=image(inputs,entry["input"])
        x=number(entry.get("x",0),"图层X")
        y=number(entry.get("y",0),"图层Y")
        fx=number(entry.get("factor_x",1),"横向视差",0,4)
        fy=number(entry.get("factor_y",1),"纵向视差",0,4)
        rx,ry=entry.get("repeat_x",False),entry.get("repeat_y",False)
        if type(rx) is not bool or type(ry) is not bool: bad("重复设置需要布尔值。")
        uncovered=[]
        for position in (camera,end):
            dx,dy=round(x-position[0]*fx),round(y-position[1]*fy)
            if (not rx and (dx>0 or dx+im.width<w)) or (not ry and (dy>0 or dy+im.height<h)):
                uncovered.append(position)
        name=f"layers/{sid}.png"; files[name]=inputs[entry["input"]]
        infos.append({**entry,"file":name,"factor_x":fx,"factor_y":fy,"repeat_x":rx,"repeat_y":ry,"uncovered_camera_endpoints":uncovered})
        backgrounds.append((im,x,y,fx,fy,rx,ry))
    for which,position in (("result.png",camera),("camera-end.png",end)):
        canvas=Image.new("RGBA",(w,h),color(params.get("background","#00000000")))
        for im,x,y,fx,fy,rx,ry in backgrounds:
            dx,dy=round(x-position[0]*fx),round(y-position[1]*fy)
            xs=range(dx%im.width-im.width,w,im.width) if rx else [dx]
            ys=range(dy%im.height-im.height,h,im.height) if ry else [dy]
            for yy in ys:
                for xx in xs: canvas.alpha_composite(im,(xx,yy))
        files[which]=png(canvas)
    return files,{"kind":"parallax","width":w,"height":h,"primary_file":"result.png","layers":infos,
                  "camera":camera,"camera_end":end,"endpoint_coverage_ok":not any(i["uncovered_camera_endpoints"] for i in infos)}


def _nine_patch(source, margins, dimensions, sampling):
    left,top,right,bottom=margins
    w,h=dimensions
    if w < left+right+1 or h < top+bottom+1:
        bad("目标大小小于九宫格边框及中心。")
    srcx=[0,left,source.width-right,source.width]; srcy=[0,top,source.height-bottom,source.height]
    dstx=[0,left,w-right,w]; dsty=[0,top,h-bottom,h]
    canvas=Image.new("RGBA",(w,h))
    for yi in range(3):
        for xi in range(3):
            rect=(srcx[xi],srcy[yi],srcx[xi+1],srcy[yi+1])
            tw,th=dstx[xi+1]-dstx[xi],dsty[yi+1]-dsty[yi]
            if rect[2]>rect[0] and rect[3]>rect[1] and tw and th:
                part=source.crop(rect)
                if part.size!=(tw,th): part=part.resize((tw,th),sampling)
                canvas.paste(part,(dstx[xi],dsty[yi]))
    return canvas


def nine_slice(inputs,params):
    fields(params,("states","margins","sizes","sampling","content_margins"),("states","margins","sizes"))
    states=params["states"]
    if not isinstance(states,dict) or not 1<=len(states)<=12: bad("UI状态需要1至12项状态与输入键映射。")
    margins=params["margins"]
    if not isinstance(margins,list) or len(margins)!=4: bad("九宫格边距顺序为[left,top,right,bottom]。")
    margins=[integer(v,"九宫格边距",0,1024) for v in margins]
    content=params.get("content_margins",margins)
    if not isinstance(content,list) or len(content)!=4: bad("内容边距需要四项。")
    content=[integer(v,"内容边距",0,1024) for v in content]
    sizes=params["sizes"]
    if not isinstance(sizes,list) or not 1<=len(sizes)<=12: bad("需要1至12个目标尺寸。")
    for s in sizes:
        if not isinstance(s,list) or len(s)!=2: bad("目标尺寸需要[width,height]。")
        for v in s: integer(v,"目标尺寸",1,2048)
        if s[0]<=content[0]+content[2] or s[1]<=content[1]+content[3]: bad("UI内容边距没有留下可用内容区。")
    nearest=params.get("sampling","nearest")
    if nearest not in ("nearest","lanczos"): bad("采样必须为nearest或lanczos。")
    files,meta={},[]; first=None
    for state,key in states.items():
        slug(state,"状态名")
        source=image(inputs,key)
        if source.width<=margins[0]+margins[2] or source.height<=margins[1]+margins[3]: bad("九宫格边距超出源尺寸。")
        name=f"states/{state}.png";files[name]=inputs[key]
        examples=[]
        for w,h in sizes:
            result=_nine_patch(source,margins,(w,h),Image.Resampling.NEAREST if nearest=="nearest" else Image.Resampling.LANCZOS)
            target=f"previews/{state}-{w}x{h}.png";files[target]=png(result);examples.append(target)
            if first is None: first=result
        meta.append({"state":state,"file":name,"previews":examples,"source_size":list(source.size)})
    files["result.png"]=png(first)
    spec={"states":meta,"texture_margins":margins,"content_margins":content,"target_sizes":sizes,"sampling":nearest}
    files["ui-spec.json"]=json_bytes(spec)
    return files,{"kind":"ui","width":first.width,"height":first.height,"primary_file":"result.png",**spec,
                  "limitations":["边角与内容几何已检查；文字、对比度、焦点和手柄操作须在消费端验证。"]}


_SCENE={
    "local.layers@1":("图层合成",["layers..."],layers),
    "vfx.procedural@1":("可编辑程序特效",[],vfx),
    "terrain.map@1":("地块规则与Tiled地图",["source"],tilemap),
    "terrain.autotile@1":("四边规则自动铺图",["source"],autotile),
    "background.parallax@1":("分层背景与视差端点",["layers..."],parallax),
    "ui.nine_slice@1":("UI状态与九宫格",["states..."],nine_slice),
}


def scene_methods():
    return [{"id":key,"title":title,"input_roles":roles,"available":True,"execution":"local","generative":False}
            for key,(title,roles,fn) in _SCENE.items()]


def scene_dispatch(method,inputs,params):
    return _SCENE[method][2](inputs,params) if method in _SCENE else None
