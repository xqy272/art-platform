"""Read back a bounded, editable Tiled JSON map/tileset with local atlas.

Only data chunks are read. No remote linked tilesets, templates, compressed
layers, custom executable extensions, or implicit transform bits are loaded.
The exact edited source and dependencies accompany the verified projection.
"""
from __future__ import annotations

import json
from pathlib import PurePosixPath

from .pipeline_common import bad, fields, fingerprint, integer, portable, slug, text
from .pipeline_scene import tilemap

WANG_ORDER = ["top", "top_right", "right", "bottom_right", "bottom", "bottom_left", "left", "top_left"]


def wang_projection(tileset, layers, w, h):
    """Preserve all native rules and publish explicit runtime representability."""
    native = tileset.get("wangsets", [])
    if not native:
        return {"sets": [], "order": WANG_ORDER, "runtime_status": "not_present", "overlap_conflicts": []}
    if not isinstance(native, list) or len(native) > 32:
        bad("Tiled Wang 地形集超出支持范围。")
    result, conflicts = [], []
    for index, item in enumerate(native):
        if not isinstance(item, dict):
            bad("Tiled Wang 地形集记录损坏。")
        mode, colors, rows = item.get("type", "mixed"), item.get("colors", []), item.get("wangtiles", [])
        if (not isinstance(colors, list) or len(colors) > 128 or not all(isinstance(c, dict) for c in colors)
                or not isinstance(rows, list) or len(rows) > 65535):
            bad("Tiled Wang 色表或地块表无效。")
        patterns, represented = {}, True
        used_bits = {"corner": (1, 3, 5, 7), "edge": (0, 2, 4, 6), "mixed": tuple(range(8))}.get(mode)
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("wangid"), list) or len(row["wangid"]) != 8:
                bad("Tiled Wang 匹配需要原生八元数组。")
            tile = integer(row.get("tileid"), "Wang tile ID", 0, tileset["tilecount"] - 1)
            key = str(tile)
            if key in patterns:
                bad("同一个 Wang 集内地块不得重复。")
            pattern = [integer(c, "Wang 颜色编号", 0, len(colors)) for c in row["wangid"]]
            members = set(pattern) - {0}
            center = next(iter(members)) if len(members) == 1 else None
            patterns[key] = {"peers": pattern, "center": center}
            represented &= bool(used_bits) and len(members) > 0 and center is not None and all(
                not v for i, v in enumerate(pattern) if i not in (used_bits or ()))
        # Compare only assigned tiles. Missing patterns mean 'no claim', not
        # a fallback to a visually similar tile or an invented color.
        for layer in layers:
            for y in range(h):
                for x in range(w):
                    left = patterns.get(str(layer["grid"][y][x]))
                    if not left:
                        continue
                    for dx, dy, a, b in ((1, 0, (1, 2, 3), (7, 6, 5)), (0, 1, (5, 4, 3), (7, 0, 1))):
                        if x + dx >= w or y + dy >= h:
                            continue
                        right = patterns.get(str(layer["grid"][y + dy][x + dx]))
                        if right and any(left["peers"][i] != right["peers"][j] for i, j in zip(a, b)) and len(conflicts) < 200:
                            conflicts.append({"set": index, "layer": layer["id"], "cell": [x, y], "other": [x + dx, y + dy]})
        result.append({"name": item.get("name", "Wang"), "mode": mode, "colors": colors, "patterns": patterns,
                       "runtime_supported": bool(patterns) and represented,
                       "unsupported_reason": None if patterns and represented else "混合多颜色中心或未知格型无法无损推断；保留原生规则。"})
    return {"sets": result, "order": WANG_ORDER, "overlap_conflicts": conflicts,
            "runtime_status": "projected" if len(result) == 1 and result[0]["runtime_supported"] else "source_preserved_partial"}


def _read(inputs,key):
    data=inputs.get(key)
    if not isinstance(data,bytes) or len(data)>8*1024*1024:
        bad("Tiled地图或图集描述文件缺失或过大。", "source_dependency_missing")
    try: value=json.loads(data)
    except (ValueError,UnicodeError,RecursionError): bad("Tiled JSON源无法读取。")
    if not isinstance(value,dict):bad("Tiled源需要JSON对象。")
    return value


def import_tiled(inputs,params):
    fields(params,("map_key","tileset_key","atlas_key","expected_unchanged"))
    map_key=portable(params.get("map_key","tiled/map.tmj"))
    ts_key=portable(params.get("tileset_key","tiled/terrain.tsj"))
    atlas_key=portable(params.get("atlas_key","tiled/tiles.png"))
    spec=_read(inputs,map_key);tileset=_read(inputs,ts_key)
    if atlas_key not in inputs:bad("Tiled 图集PNG缺失。", "source_dependency_missing")
    if spec.get("type")!="map" or spec.get("orientation")!="orthogonal" or spec.get("infinite") or tileset.get("type")!="tileset":
        bad("目前导回有限正交Tiled JSON地图；无限地图、六角格和嵌入图集请使用专业工具。", "unsupported_tiled_feature")
    sets=spec.get("tilesets",[])
    if (not isinstance(sets,list) or len(sets)!=1 or not isinstance(sets[0],dict)
            or sets[0].get("firstgid")!=1 or sets[0].get("source")!=PurePosixPath(ts_key).name
            or tileset.get("image")!=PurePosixPath(atlas_key).name):
        bad("Tiled地图需要同目录、单一且明确关联的图集三件套。", "unsupported_tiled_feature")
    if tileset.get("margin",0) or tileset.get("spacing",0):bad("带margin/spacing的Tiled图集需原工具回流。", "unsupported_tiled_feature")
    w=integer(spec.get("width"),"地图宽",1,256);h=integer(spec.get("height"),"地图高",1,256)
    tw=integer(spec.get("tilewidth"),"地块宽",1,512);th=integer(spec.get("tileheight"),"地块高",1,512)
    if (tileset.get("tilewidth"),tileset.get("tileheight"))!=(tw,th):bad("地块尺寸不一致。")
    source_layers=spec.get("layers")
    if not isinstance(source_layers,list) or not 1<=len(source_layers)<=10:bad("Tiled图层超范围。")
    layers=[];objects=[]
    for layer in source_layers:
        if not isinstance(layer,dict) or any(layer.get(k,0) for k in ("offsetx","offsety","x","y")):
            bad("当前导回不支持位移图层。", "unsupported_tiled_feature")
        if layer.get("type")=="tilelayer":
            data=layer.get("data")
            if not isinstance(data,list) or len(data)!=w*h:bad("需要未压缩的等尺寸Tiled数组层。", "unsupported_tiled_feature")
            tile_count=integer(tileset.get("tilecount"),"地块总数",1,65535)
            grid=[[integer(tile,"不含旋转/翻转位的图块ID",0,tile_count)-1 for tile in data[y*w:(y+1)*w]] for y in range(h)]
            layer_id=layer.get("name","terrain")
            if not isinstance(layer_id,str) or not layer_id:bad("Tiled图层缺名称。")
            layers.append({"id":f"layer_{len(layers)}","name":layer_id,"grid":grid,
                           "opacity":layer.get("opacity",1),"visible":layer.get("visible",True)})
        elif layer.get("type")=="objectgroup":
            candidates=layer.get("objects",[])
            if not isinstance(candidates,list):bad("Tiled对象层无法读取。")
            for item in candidates:
                if not isinstance(item,dict) or item.get("rotation",0) or any(k in item for k in ("gid","template","polygon","polyline","ellipse","text")):
                    bad("仅支持Tiled无旋转矩形与点标记；特殊对象仅能用专业工具。", "unsupported_tiled_feature")
                objects.append({"name":item.get("name") or str(item.get("id","marker")),"role":item.get("type") or item.get("class") or "marker",
                                "x":item.get("x",0),"y":item.get("y",0),"width":item.get("width",0),"height":item.get("height",0)})
        else:bad("Tiled分组、图像层或其它复杂图层不受支持。", "unsupported_tiled_feature")
    if not layers:bad("Tiled地图没有可验证的地块层。")
    rectangles=[];polygons={}
    tiles=tileset.get("tiles",[])
    if not isinstance(tiles,list):bad("Tiled碰撞地块表损坏。")
    for tile in tiles:
        if not isinstance(tile,dict):bad("Tiled地块记录损坏。")
        if "objectgroup" not in tile:continue
        candidates=tile.get("objectgroup",{}).get("objects",[])
        if not isinstance(candidates,list) or len(candidates)!=1 or not isinstance(candidates[0],dict):
            bad("每个Tiled地块只支持一个碰撞形状。", "unsupported_tiled_feature")
        item=candidates[0];idx=integer(tile.get("id"),"碰撞地块索引",0,65534)
        if item.get("rotation",0):bad("当前碰撞导回不支持旋转。")
        x,y=item.get("x",0),item.get("y",0)
        if "polygon" in item:
            pts=item["polygon"]
            if not isinstance(pts,list) or any(not isinstance(p,dict) for p in pts):bad("Tiled碰撞多边形损坏。")
            polygons[str(idx)]=[[p.get("x",0)+x,p.get("y",0)+y] for p in pts]
        else:
            wide,high=item.get("width",0),item.get("height",0)
            if (x,y,wide,high)==(0,0,tw,th):rectangles.append(idx)
            else:polygons[str(idx)]=[[x,y],[x+wide,y],[x+wide,y+high],[x,y+high]]
    expected=params.get("expected_unchanged",{})
    if not isinstance(expected,dict):bad("Tiled指纹保持条件需要对象。")
    for key,digest in expected.items():
        if key not in inputs or fingerprint(inputs[key])!=digest:bad("应保留的Tiled依赖发生变化。", "source_preserve_changed")
    overlay=[{k:v for k,v in entry.items() if k!="name"} for entry in layers[1:]]
    if layers[0]["opacity"]!=1 or not layers[0]["visible"]:bad("当前基础地形层必须可见且不透明。", "unsupported_tiled_feature")
    edge_props=[item.get("value") for item in tileset.get("properties",[]) if isinstance(item,dict)
                and item.get("name")=="art_workbench_edge_rules"]
    if edge_props:
        try: edges=json.loads(edge_props[0])
        except (TypeError,ValueError,RecursionError):bad("Tiled地形边规则损坏。")
    else: edges={}
    files,meta=tilemap({"source":inputs[atlas_key]}, {"grid":layers[0]["grid"],"tile_width":tw,"tile_height":th,
                       "overlays":overlay,"objects":objects,"collision_ids":rectangles,"collision_polygons":polygons,
                       "edges":edges})
    for key in (map_key,ts_key,atlas_key):files["editable-tiled/"+PurePosixPath(key).name]=inputs[key]
    projection = wang_projection(tileset, layers, w, h)
    generated_ts = json.loads(files["tiled/terrain.tsj"])
    if tileset.get("wangsets"):
        generated_ts["wangsets"] = tileset["wangsets"]
        from .pipeline_common import json_bytes
        files["tiled/terrain.tsj"] = json_bytes(generated_ts)
        files["terrain-wang-projection.json"] = json_bytes(projection)
    meta.update(tiled_source_layers=[entry["name"] for entry in layers],professional_source="editable-tiled/"+PurePosixPath(map_key).name,
                wang_projection=projection,
                original_source_hashes={key:fingerprint(inputs[key]) for key in (map_key,ts_key,atlas_key)})
    if projection["runtime_status"] == "source_preserved_partial":
        meta["limitations"].append("多套规则或无法确定中心色的 Wang 组合保留原生源，不自动作为引擎地形启用。")
    if projection["overlap_conflicts"]:
        meta["limitations"].append("这份已铺地图有原生 Wang 邻接冲突；检查清单中的具体单元，平台没有自动换瓦片。")
    return files,meta
