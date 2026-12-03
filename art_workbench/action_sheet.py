"""Turn a requested four-by-two action sheet into an inspectable first clip."""
from io import BytesIO

from PIL import Image

from .errors import WorkbenchError
from .pipeline_common import PipelineResult, sequence_files


def prepare_prompt(goal, style):
    return (goal + ("\nProject style guide:\n" + style[:4000] if style.strip() else "") +
            "\nDraw exactly eight distinct, chronological poses in a rigid 4-column, 2-row grid. "
            "Read left to right across each row. One consistent 2D game character, full body and equipment entirely inside each cell. "
            "Include stance, anticipation, main motion, follow-through and recovery where relevant. "
            "Use a flat pure green (#00FF00) background everywhere, with no green on the figure, no floor shadow, characters, labels or grid lines outside the eight poses. "
            "Keep the feet at consistent height, all camera and character proportions fixed, and leave wide margins.")


def sequence_candidate(rendered, fps, count=8):
    from .pipeline_media import execute

    clean = execute("local.chroma@1", {"source": rendered}, {"key": "green", "threshold": 42, "softness": 43, "despill": 1})
    transparent = clean.files[clean.metadata["primary_file"]]
    with Image.open(BytesIO(transparent)) as image:
        width, height = image.size
    cell_width, cell_height = (width + 3) // 4, (height + 1) // 2
    if width != cell_width * 4 or height != cell_height * 2:
        aligned = execute("local.canvas@1", {"source": transparent}, {"width": cell_width * 4, "height": cell_height * 2, "fit": "pad"})
        transparent = aligned.files[aligned.metadata["primary_file"]]
    timings = [round((index + 1) * 1000 / fps) - round(index * 1000 / fps) for index in range(count)]
    split = execute("sequence.sheet@1", {"source": transparent}, {
        "cell_width": cell_width, "cell_height": cell_height, "count": count, "columns": 4,
        "durations_ms": timings, "loop": False, "anchor": [cell_width // 2, cell_height],
    })
    frames = split.metadata["frames"]
    bounds = []
    for frame in frames:
        with Image.open(BytesIO(split.files[frame["file"]])) as picture:
            box = picture.getchannel("A").point(lambda value: 255 if value >= 40 else 0).getbbox()
        if not box or min(box[0], box[1], cell_width - box[2], cell_height - box[3]) < 2:
            break
        bounds.append(box)
    layout = "uniform_grid"
    if len(bounds) != count:
        split, bounds = split_at_clear_gaps(clean.files[clean.metadata["primary_file"]], timings)
        frames = split.metadata["frames"]
        cell_width = split.metadata["width"]
        layout = "transparent_cell_boundaries"
    if len({frame["sha256"] for frame in frames}) < min(6,count):
        raise WorkbenchError(422, "action_sheet_no_motion", "这张表的独立姿态不足。原精灵表可打开检查。")
    # The drawing baseline is measured from returned feet. The original pose and
    # sprite dimensions are retained so review can spot actual drifting feet.
    baseline = sorted(box[3] for box in bounds)[len(bounds) // 2]
    split.metadata.update(anchor=[cell_width // 2, baseline], action_sheet={
        "frame_bounds": bounds, "grid": [4, 2], "count": count, "layout": layout, "frame_selection": "row_major", "fps": fps,
        "visual_review": "pending", "source_file": "provider-sheet.png"})
    # Keep the workbench's own method provenance in addition to the provider recipe.
    if "recipe.json" in split.files:
        split.files["local-split-recipe.json"] = split.files.pop("recipe.json")
    split.files["provider-sheet.png"] = rendered
    return split


def clear_boundaries(projection, divisions):
    length = len(projection)
    cuts = [0]
    for index in range(1, divisions):
        expected = round(length * index / divisions)
        radius = max(2, length // divisions // 6)
        possible = [coordinate for coordinate in range(max(2, expected-radius), min(length-2, expected+radius+1))
                    if not any(projection[coordinate-2:coordinate+2])]
        if not possible:
            raise WorkbenchError(422, "action_sheet_frame_margin", "相邻姿态之间没有透明分隔。请检查原精灵表。")
        cuts.append(min(possible, key=lambda coordinate:abs(coordinate-expected)))
    cuts.append(length)
    return cuts


def split_at_clear_gaps(transparent, timings):
    with Image.open(BytesIO(transparent)) as sheet:
        rgba = sheet.convert("RGBA")
    mask = rgba.getchannel("A").point(lambda value:255 if value >= 40 else 0)
    width,height = rgba.size
    y_cuts = clear_boundaries(mask.getprojection()[1],2)
    poses = []
    for row,(y0,y1) in enumerate(zip(y_cuts,y_cuts[1:])):
        band = mask.crop((0,y0,width,y1))
        x_cuts = clear_boundaries(band.getprojection()[0],4)
        for column,(x0,x1) in enumerate(zip(x_cuts,x_cuts[1:])):
            if row*4+column >= len(timings):
                break
            box = mask.crop((x0,y0,x1,y1)).getbbox()
            if not box or min(box[0],box[1],x1-x0-box[2],y1-y0-box[3]) < 2:
                raise WorkbenchError(422, "action_sheet_frame_margin", "一格为空，或有姿态贴到源图边缘。请检查原精灵表。")
            actual = (x0+box[0]-1,y0+box[1]-1,x0+box[2]+1,y0+box[3]+1)
            nominal = (round((column+.5)*width/4), round(row*height/2))
            poses.append((rgba.crop(actual), actual[0]-nominal[0], actual[1]-nominal[1]))
    left=min(x for _,x,_ in poses)-2
    top=min(0,min(y for _,_,y in poses))-2
    right=max(x+pose.width for pose,x,_ in poses)+2
    bottom=max(y+pose.height for pose,_,y in poses)+2
    span=max(-left,right)
    aligned=[]
    bounds=[]
    for pose,x,y in poses:
        canvas=Image.new("RGBA",(2*span,bottom-top))
        canvas.paste(pose,(x+span,y-top))
        aligned.append(canvas)
        bounds.append(canvas.getchannel("A").point(lambda value:255 if value>=40 else 0).getbbox())
    files,meta=sequence_files(aligned,timings,loop=False)
    return PipelineResult(files,meta), bounds


def prepare_existing(inputs, params):
    from .pipeline_common import fields, integer
    fields(params, ("fps", "count"))
    result = sequence_candidate(inputs["source"], integer(params.get("fps",12),"帧率",1,60),
                                integer(params.get("count",8),"帧数",5,8))
    return result.files, result.metadata
