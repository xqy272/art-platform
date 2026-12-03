"""Small native ASE reader/writer for editable ordinary pixel cels.

See the official format description: aseprite/aseprite docs/ase-file-specs.md.
The bridge refuses features it cannot honestly preview (groups, non-normal
blend modes, tilemap cels, external palettes and color-managed profiles).
"""
from __future__ import annotations

import struct
import zlib
from PIL import Image

from .pipeline_common import bad, color, fields, image, integer, json_bytes, png, sequence_files, size, text

LAYER,CEL,PROFILE,TAGS,PALETTE,SLICE=0x2004,0x2005,0x2007,0x2018,0x2019,0x2022


class Reader:
    def __init__(self,data): self.data=memoryview(data);self.offset=0
    def take(self,count):
        end=self.offset+count
        if count<0 or end>len(self.data): bad("ASE 文件结构截断。", "invalid_aseprite_source")
        result=self.data[self.offset:end];self.offset=end;return result
    def read(self,fmt): return struct.unpack("<"+fmt,self.take(struct.calcsize("<"+fmt)))
    def string(self):
        length,=self.read("H")
        try: return self.take(length).tobytes().decode("utf-8")
        except UnicodeError: bad("ASE 文件名或标签编码不受支持。")
    def finish(self):
        if self.offset!=len(self.data): bad("ASE 文件包含未解码字段。", "unsupported_aseprite_feature")


def _str(value):
    content=text(value,"ASE标识").encode("utf-8")
    return struct.pack("<H",len(content))+content


def _chunk(kind,data): return struct.pack("<IH",len(data)+6,kind)+data


def _inflate(value,expected):
    try:
        decoder=zlib.decompressobj();data=decoder.decompress(value,max_length=expected+1)
    except zlib.error: bad("ASE像素数据不能解压。", "invalid_aseprite_source")
    if len(data)!=expected or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        bad("ASE像素长度与帧声明不符。", "invalid_aseprite_source")
    return data


def _palette_hex(rgba): return "#"+bytes(rgba).hex().upper()


def unpack_source(data):
    reader=Reader(data)
    header=Reader(reader.take(128))
    declared,magic,count,w,h,depth,flags,default_delay=header.read("IHHHHHIH")
    header.take(8);transparent,=header.read("B");header.take(3)
    colors,=header.read("H")
    if declared!=len(data) or magic!=0xA5E0 or depth not in (8,16,32): bad("不是可读取的ASE动画。", "invalid_aseprite_source")
    if not 1<=count<=240 or min(w,h)<1 or max(w,h)>4096 or w*h*count>64_000_000:
        bad("ASE尺寸、帧数或总像素超限。")
    layers=[];frames=[];palette=[(0,0,0,255)]*(colors or 256);tags=[];slices=[];unknown=set();cel_pixels=0
    if len(palette)>256: bad("ASE色板超过256色。")
    for frame_index in range(count):
        byte_count,magic,n_old,delay=reader.read("IHHH");reader.take(2);n_new,=reader.read("I")
        if magic!=0xF1FA or not 16<=byte_count<=len(data): bad("ASE帧头已损坏。")
        frame=Reader(reader.take(byte_count-16));cels={};new_palette_seen=False
        for _ in range(n_new or n_old):
            length,kind=frame.read("IH")
            chunk=Reader(frame.take(length-6))
            if kind==LAYER:
                props,layer_type,level,_,_,blend,opacity=chunk.read("HHHHHHB");chunk.take(3);name=chunk.string()
                if flags&4: chunk.take(16)
                if layer_type!=0 or level or blend or props&64: bad("ASE分组、特殊混合、参考或Tilemap图层需专业工具导出。", "unsupported_aseprite_feature")
                if len(layers)>=48 or frame_index!=0: bad("ASE 图层范围不受支持。")
                layers.append({"name":name,"visible":bool(props&1),"is_background":bool(props&8),"opacity":opacity if flags&1 else 255})
            elif kind==CEL:
                layer,x,y,opacity,cel_type,z=chunk.read("HhhBHh");chunk.take(5)
                if layer>=len(layers) or layer in cels or z!=0: bad("ASE图层/绘制顺序不受支持。", "unsupported_aseprite_feature")
                if cel_type==1:
                    source,=chunk.read("H")
                    if source>=frame_index or layer not in frames[source]["cels"]: bad("ASE链接帧不能回查。")
                    old=frames[source]["cels"][layer];pixels=old["pixels"];cw,ch=old["size"]
                elif cel_type in (0,2):
                    cw,ch=chunk.read("HH")
                    if min(cw,ch)<1 or max(cw,ch)>4096 or cw*ch>16_000_000: bad("ASE图块尺寸超限。")
                    expected=cw*ch*(depth//8);cel_pixels+=cw*ch
                    if cel_pixels>64_000_000: bad("ASE图块总像素超过6400万。")
                    pixels=chunk.take(expected).tobytes() if cel_type==0 else _inflate(chunk.take(len(chunk.data)-chunk.offset),expected)
                else: bad("ASE Tilemap图块不支持直接预览；请保留源并另用专业工具导出。", "unsupported_aseprite_feature")
                cels[layer]={"pixels":pixels,"size":(cw,ch),"x":x,"y":y,"opacity":opacity}
            elif kind==PALETTE:
                new_palette_seen=True;total,first,last=chunk.read("III");chunk.take(8)
                if not 0<=first<=last<total<=256: bad("ASE色板索引无效。")
                palette=(palette+[(0,0,0,255)]*total)[:total]
                for index in range(first,last+1):
                    entry,*rgba=chunk.read("HBBBB");palette[index]=tuple(rgba)
                    if entry&1: chunk.string()
            elif kind in (4,17):
                if new_palette_seen: continue
                packet_count,=chunk.read("H"); index=0
                for _ in range(packet_count):
                    skip,length=chunk.read("BB");index+=skip
                    for _ in range(length or 256):
                        if index>=len(palette): bad("ASE旧色板索引无效。")
                        rgb=chunk.read("BBB");palette[index]=(*(round(c*255/63) for c in rgb),255) if kind==17 else (*rgb,255);index+=1
            elif kind==TAGS:
                amount,=chunk.read("H");chunk.take(8)
                if amount>64: bad("ASE最多64个动作标签。")
                for _ in range(amount):
                    begin,end,direction,repeat=chunk.read("HHBH");chunk.take(10);name=chunk.string()
                    if not 0<=begin<=end<count or direction>3: bad("ASE动作标签区间无效。")
                    tags.append({"name":name,"from":begin,"to":end,"direction":direction,"repeat":repeat})
            elif kind==SLICE:
                amount,style,_=chunk.read("III");name=chunk.string();keys=[]
                if amount>240 or len(slices)>=64 or style&~3: bad("ASE切片键超出支持范围。")
                for _ in range(amount):
                    n,x,y,sw,sh=chunk.read("IiiII");key={"frame":n,"bounds":[x,y,sw,sh]}
                    if n>=count: bad("ASE切片帧超范围。")
                    if style&1: key["center"]=list(chunk.read("iiII"))
                    if style&2: key["pivot"]=list(chunk.read("ii"))
                    keys.append(key)
                slices.append({"name":name,"keys":keys})
            elif kind==PROFILE:
                profile,gamma=chunk.read("HH");chunk.take(12)
                if profile not in (0,1) or gamma: bad("ASE嵌入色彩配置需在专业编辑器导出到普通sRGB。", "unsupported_aseprite_feature")
            elif kind in (0x2006,0x2008,0x2023):
                bad("ASE外部文件、精确变换或Tileset需用专业工具往返。", "unsupported_aseprite_feature")
            else:
                unknown.add(f"0x{kind:04x}");continue
            chunk.finish()
        frame.finish()
        frames.append({"cels":cels,"duration":delay or default_delay or 100,"palette":list(palette)})
    reader.finish()
    if not layers: bad("ASE没有可预览图层。")
    images=[];separate={};structure=[]
    for index,frame in enumerate(frames):
        canvas=Image.new("RGBA",(w,h));cels=[]
        for layer_index,layer in enumerate(layers):
            cel=frame["cels"].get(layer_index)
            if cel is None: continue
            cmode={8:"P",16:"LA",32:"RGBA"}[depth]
            part=Image.frombytes(cmode,cel["size"],cel["pixels"])
            if depth==8:
                colors=list(frame["palette"])
                if not layer["is_background"] and transparent<len(colors): colors[transparent]=(*colors[transparent][:3],0)
                if part.getextrema()[1]>=len(colors): bad("ASE像素引用了不存在的色板颜色。")
                part.putpalette(bytes(v for c in colors for v in c),"RGBA")
            part=part.convert("RGBA")
            destination=f"aseprite/layer_{layer_index:02d}/cel_{index:04d}.png";separate[destination]=png(part)
            cels.append({"layer":layer_index,"file":destination,"x":cel["x"],"y":cel["y"],"opacity":cel["opacity"]})
            if layer["visible"]:
                op=layer["opacity"]*cel["opacity"]/(255*255)
                if op!=1: part.putalpha(part.getchannel("A").point(lambda a:round(a*op)))
                canvas.alpha_composite(part,(cel["x"],cel["y"]))
        images.append(canvas);structure.append({"duration_ms":frame["duration"],"cels":cels})
    spec={"width":w,"height":h,"depth":depth,"layers":layers,"frames":structure,"tags":tags,"slices":slices,
          "palette":[_palette_hex(v) for v in frames[0]["palette"]],"opaque_chunks_preserved":sorted(unknown)}
    return images,separate,spec


def build_source(inputs,params):
    fields(params,("width","height","layers","frames","palette","tags","slices"),("layers","frames"))
    w,h=size(params,(32,32));layers=params["layers"];frames=params["frames"]
    if not isinstance(layers,list) or not 1<=len(layers)<=48 or not isinstance(frames,list) or not 1<=len(frames)<=240 or w*h*len(frames)>64_000_000:
        bad("ASE普通帧图层/帧数/总像素超限。")
    parts=[];names=[]
    for layer in layers:
        fields(layer,("name","visible","opacity"),("name",))
        names.append(layer["name"]);flags=2+(1 if layer.get("visible",True) else 0)
        parts.append(_chunk(LAYER,struct.pack("<HHHHHHB",flags,0,0,0,0,0,integer(layer.get("opacity",255),"不透明度",0,255))+bytes(3)+_str(layer["name"])))
    palette=params.get("palette",["#00000000","#FFFFFFFF"])
    if not isinstance(palette,list) or not 1<=len(palette)<=256: bad("ASE 色板需要1至256种颜色。")
    colors=[color(v) for v in palette]
    parts.append(_chunk(PALETTE,struct.pack("<III",len(colors),0,len(colors)-1)+bytes(8)+b"".join(struct.pack("<HBBBB",0,*c) for c in colors)))
    tags=params.get("tags",[])
    if not isinstance(tags,list) or len(tags)>64: bad("ASE最多64个动作标签。")
    if tags:
        body=struct.pack("<H",len(tags))+bytes(8)
        for tag in tags:
            fields(tag,("name","from","to","direction","repeat"),("name","from","to"))
            start=integer(tag["from"],"标签开始帧",0,len(frames)-1);end=integer(tag["to"],"标签结束帧",start,len(frames)-1)
            direction=integer(tag.get("direction",0),"播放方向",0,3);repeat=integer(tag.get("repeat",0),"循环次数",0,65535)
            body+=struct.pack("<HHBH",start,end,direction,repeat)+bytes(10)+_str(tag["name"])
        parts.append(_chunk(TAGS,body))
    slices=params.get("slices",[])
    if not isinstance(slices,list) or len(slices)>64: bad("ASE最多64个切片。")
    for entry in slices:
        fields(entry,("name","keys"),("name","keys"))
        keys=entry["keys"]
        if not isinstance(keys,list) or not 1<=len(keys)<=240: bad("切片需要切片键。")
        style=(1 if "center" in keys[0] else 0)|(2 if "pivot" in keys[0] else 0)
        body=struct.pack("<III",len(keys),style,0)+_str(entry["name"])
        for key in keys:
            fields(key,("frame","bounds","center","pivot"),("frame","bounds",*( ["center"] if style&1 else []),*(["pivot"] if style&2 else [])))
            n=integer(key["frame"],"切片帧",0,len(frames)-1)
            bounds=key["bounds"]
            if not isinstance(bounds,list) or len(bounds)!=4:bad("切片范围需要[x,y,w,h]。")
            x,y,sw,sh=[integer(v,"切片范围",-32768 if j<2 else 0,32767) for j,v in enumerate(bounds)]
            body+=struct.pack("<IiiII",n,x,y,sw,sh)
            for bit,name,fmt,length in ((1,"center","iiII",4),(2,"pivot","ii",2)):
                if style&bit:
                    entry=key[name]
                    if not isinstance(entry,list) or len(entry)!=length:bad("切片中心或支点规格无效。")
                    body+=struct.pack("<"+fmt,*(integer(v,"切片参数",-32768 if j<2 else 0,32767) for j,v in enumerate(entry)))
        parts.append(_chunk(SLICE,body))
    output=[];pixel_total=0
    for index,frame in enumerate(frames):
        fields(frame,("duration_ms","cels"),("duration_ms","cels"))
        duration=integer(frame["duration_ms"],"ASE帧时长",11,30000)
        if not isinstance(frame["cels"],list) or len(frame["cels"])>len(layers):bad("ASE帧的图块数超过图层数。")
        frame_parts=list(parts) if index==0 else [];seen=set()
        for cel in frame["cels"]:
            fields(cel,("layer","input","x","y","opacity"),("layer","input"))
            layer=integer(cel["layer"],"ASE图层号",0,len(layers)-1)
            if layer in seen:bad("每个ASE帧和图层最多一个图块。")
            seen.add(layer)
            x=integer(cel.get("x",0),"图块位置",-32768,32767);y=integer(cel.get("y",0),"图块位置",-32768,32767)
            with image(inputs,cel["input"]) as part:
                pixel_total+=part.width*part.height
                if pixel_total>64_000_000 or max(part.size)>4096:bad("ASE图块像素超限。")
                body=struct.pack("<HhhBHh",layer,x,y,integer(cel.get("opacity",255),"图块不透明度",0,255),2,0)+bytes(5)
                body+=struct.pack("<HH",*part.size)+zlib.compress(part.tobytes())
                frame_parts.append(_chunk(CEL,body))
        payload=b"".join(frame_parts)
        output.append(struct.pack("<IHHH2xI",len(payload)+16,0xF1FA,len(frame_parts),duration,0)+payload)
    payload=b"".join(output)
    header=struct.pack("<IHHHHHIHII B3xHBBhhHH",len(payload)+128,0xA5E0,len(frames),w,h,32,1,100,0,0,0,len(colors),1,1,0,0,0,0)
    return header+bytes(128-len(header))+payload


def tag_views(spec, frames, *, anchor_slice=None):
    """Expose native playback order and frame pivots without re-encoding the editable scene."""
    if anchor_slice is None:
        pivot_slice = next((s for s in spec["slices"] if s["name"].lower() in ("pivot", "anchor", "origin")
                            and any("pivot" in k for k in s["keys"])), None)
        if pivot_slice is None:
            pivots = [s for s in spec["slices"] if any("pivot" in k for k in s["keys"])]
            pivot_slice = pivots[0] if len(pivots) == 1 else None
    else:
        pivot_slice = next((s for s in spec["slices"] if s["name"] == anchor_slice and any("pivot" in k for k in s["keys"])), None)
        if pivot_slice is None:
            bad("指定的 ASE 切片没有可用支点。", "aseprite_pivot_missing")
    keys = sorted(pivot_slice["keys"], key=lambda k: k["frame"]) if pivot_slice else []
    def anchor_at(index):
        defined = next((key for key in reversed(keys) if key["frame"] <= index and "pivot" in key), None)
        if not defined:
            return [spec["width"] / 2, spec["height"]]
        return [defined["bounds"][i] + defined["pivot"][i] for i in range(2)]
    for index, frame in enumerate(frames):
        frame.update(source_index=index, anchor=anchor_at(index), native_duration_ms=spec["frames"][index]["duration_ms"])
    views = []
    for index, tag in enumerate(spec["tags"]):
        first, last, order = tag["from"], tag["to"], tag["direction"]
        selected = list(range(first, last + 1))
        if order in (1, 3):
            selected.reverse()
        if order in (2, 3):
            selected.extend(selected[-2:0:-1])
        views.append({"id": f"ase_tag_{index + 1}", "name": tag["name"], "source_indices": selected,
                      "native_from": first, "native_to": last, "native_direction": order, "repeat": tag["repeat"],
                      "playback": "loop" if tag["repeat"] != 1 else "single", "frames": [frames[i].copy() for i in selected],
                      "anchor": anchor_at(selected[0]), "events": [],
                      "width": spec["width"], "height": spec["height"]})
    return views, anchor_at(0), pivot_slice["name"] if pivot_slice else None


def import_aseprite(inputs,params):
    fields(params,("required_tags","required_slices","required_palette","anchor_slice"))
    data=inputs.get("source")
    if not isinstance(data,bytes) or len(data)>96*1024*1024:bad("导回需要不超过96MiB的原ASE文件。")
    frames,layers,spec=unpack_source(data)
    for key,kind in (("required_tags","tags"),("required_slices","slices")):
        expected=params.get(key,[])
        if not isinstance(expected,list) or set(expected)-{v["name"] for v in spec[kind]}:
            bad("导回缺少应保留的标签或切片。", "aseprite_metadata_changed")
    if "required_palette" in params and [_palette_hex(color(v)) for v in params["required_palette"]]!=spec["palette"]:
        bad("导回的色板与声明保持项不符。", "aseprite_metadata_changed")
    durations=[max(11,f["duration_ms"]) for f in spec["frames"]]
    files,meta=sequence_files(frames,durations)
    views, anchor, pivot_slice = tag_views(spec, meta["frames"], anchor_slice=params.get("anchor_slice"))
    files.update(layers);files["editable.aseprite"]=data;files["aseprite/source-structure.json"]=json_bytes(spec)
    meta.update(kind="sequence",professional_source="editable.aseprite",aseprite=spec, native_clips=views,
                anchor=anchor, native_anchor_slice=pivot_slice, full_frame_view=True,
                limitations=["图层、图块、时长、标签、色板和切片已解析；未支持的非视觉chunk只逐字节保留在ASE源中。",
                             "小于11ms的原生帧时长在浏览器预览被钳制，ASE结构保留原时长。"])
    return files,meta


def export_aseprite(inputs,params):
    data=build_source(inputs,params)
    return import_aseprite({"source":data},{})
