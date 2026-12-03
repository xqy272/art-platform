"""Two playable art acceptance projects with original drawn assets and editable media."""
from __future__ import annotations

import math
import random
from io import BytesIO

from PIL import Image, ImageDraw, ImageFilter

from .pipeline_common import png

SIDE = ("#191d2c", "#29414f", "#3d6972", "#6b9a95", "#c5b189", "#f1bc75", "#fff1c6")
PIX = ("#151e2c", "#233133", "#34504b", "#4b6f58", "#709578", "#d0a86e", "#f1d398", "#fff0bb")

# Poses are hand-authored joint endpoints relative to the feet. They alter
# silhouette and attachments; no pose is a translated copy of a still.
POSES = {
    "idle": [(-8, -2, 7, -1, -10, -22, 11, -18, 0), (-8, -2, 7, -1, -11, -23, 12, -20, -1)],
    "run": [(-16, -3, 14, -7, 7, -23, -11, -16, -1), (-7, -7, 8, -1, 0, -27, -1, -19, -3),
            (13, -1, -13, -5, -10, -17, 10, -23, -1), (4, -5, -8, -1, -3, -20, 5, -24, -3)],
    "jump": [(-12, -7, 11, -11, -9, -34, 15, -27, -5), (-8, -10, 13, -11, -3, -34, 19, -30, -10),
             (10, -4, -10, -1, 4, -25, 21, -22, -6), (-8, -1, 10, -1, -11, -23, 12, -18, 1)],
    "hit": [(-10, -1, 9, -2, -13, -25, 6, -16, -1), (-13, -2, 9, -4, -16, -29, 0, -14, 1),
            (-14, -2, 9, -1, -16, -28, 7, -16, 0), (-12, -1, 7, -2, -12, -26, 9, -16, 0),
            (-11, -1, 8, -1, -11, -24, 10, -17, 0), (-8, -1, 7, -1, -10, -22, 11, -18, 0)],
    "attack": [(-8, -1, 11, -1, -14, -27, 11, -22, 0), (-7, -1, 14, -3, -9, -35, 21, -21, -1),
               (-6, -2, 17, -1, 18, -32, 25, -23, -2), (-10, -1, 11, -1, 8, -23, 15, -16, 0)],
}


def hero(action, frame, direction="right", *, pixel=False):
    size, factor, center, floor = (32, 1, 16, 29) if pixel else (128, 2, 64, 110)
    im = Image.new("RGBA", (size * factor, size * factor))
    draw = ImageDraw.Draw(im)
    colors = PIX if pixel else SIDE
    ink, shadow, coat, seam, leather, amber = colors[:6]
    scale = .46 if pixel else 1.95
    basis = POSES[action][frame % len(POSES[action])]
    vx, vy = {"right": (1, 0), "south": (0, 1), "north": (0, -1), "east": (1, 0), "west": (-1, 0),
              "northeast": (.7, -.7), "southeast": (.7, .7), "northwest": (-.7, -.7), "southwest": (-.7, .7)}[direction]
    side = vx if pixel else 1
    lx, ly, rx, ry, ax, ay, hx, hy, shift = basis
    lean = (3 if action in ("run", "attack") else -3 if action == "hit" else 0) * (side or 1)
    upper = -24 + shift
    def pt(x, y):
        return tuple(round(v * factor) for v in (center + x * scale, floor + y * scale))
    def line(points, color, width):
        draw.line([pt(*p) for p in points], fill=color, width=max(1, round(width * scale * factor)), joint="curve")
    def poly(points, color, outline=None):
        draw.polygon([pt(*p) for p in points], fill=color, outline=outline)
    def oval(x, y, w, h, color, outline=None):
        draw.ellipse([pt(x - w / 2, y - h / 2), pt(x + w / 2, y + h / 2)], fill=color, outline=outline)
    # Cape, arms and legs are redrawn at the named contact positions.
    drift = int(3 * math.sin(frame + 1)) + (6 if action == "run" else 0)
    poly([(lean - 6, upper - 5), (lean + 3, upper - 6), (-10 - drift, -7 + shift), (-13 - drift, -9 + shift)], shadow, ink)
    line([(-3, -15 + shift), (lx * .6, (ly - 11) / 2), (lx, ly)], ink, 4)
    line([(3, -15 + shift), (rx * .6, (ry - 11) / 2), (rx, ry)], shadow, 4)
    line([(lx - 2, ly), (lx + 3, ly)], leather, 2)
    line([(rx - 2, ry), (rx + 3, ry)], leather, 2)
    poly([(lean - 7, upper - 7), (lean + 6, upper - 7), (6, -13 + shift), (-7, -13 + shift)], coat, ink)
    poly([(lean + 1, upper - 6), (lean + 6, upper - 6), (6, -14 + shift), (1, -14 + shift)], seam)
    line([(-6, -17 + shift), (6, -17 + shift)], leather, 1.5)
    oval(lean, upper - 10, 11, 12, coat, ink)
    if vy >= 0:
        poly([(lean + side * 1, upper - 12), (lean + 5, upper - 11), (lean + 4, upper - 6),
              (lean - 2, upper - 8)], leather, ink)
        oval(lean + 3, upper - 10.5, 1.7, 1.7, amber)
    else:
        poly([(lean - 6, upper - 4), (lean + 5, upper - 4), (lean + 4, upper + 5), (lean - 5, upper + 6)], shadow, ink)
        line([(lean - 3, upper - 3), (lean + 2, upper + 3)], seam, 1.2)
    line([(lean - 5, upper - 5), (lean, upper - 3), (lean + 4, upper - 5)], amber, 1.7)
    # Lantern is on the same hand in all directions, with an asymmetrical scarf knot.
    arm_x = hx * (side if side else (-1 if vy < 0 else 1))
    hand_y = hy + shift
    line([(lean - 4, upper - 5), (ax * .55, (ay + upper) / 2), (ax * .72, ay)], shadow, 3.4)
    line([(lean + 3, upper - 4), (arm_x * .55, (hand_y + upper) / 2), (arm_x, hand_y)], coat, 3.6)
    oval(arm_x, hand_y, 2.7, 2.7, leather)
    line([(arm_x, hand_y), (arm_x, hand_y + 3)], amber, 1)
    oval(arm_x, hand_y + 6, 6.5, 6.5, amber, ink)
    oval(arm_x + .6, hand_y + 5.4, 3, 3.9, "#fff0bb")
    line([(arm_x - 2, hand_y + 8), (arm_x + 2, hand_y + 8)], leather, 1)
    if not pixel:
        halo = Image.new("RGBA", im.size)
        x, y = pt(arm_x, hand_y + 6)
        ImageDraw.Draw(halo).ellipse((x - 19, y - 19, x + 19, y + 19), fill=(255, 163, 68, 74))
        halo = halo.filter(ImageFilter.GaussianBlur(14))
        im = Image.alpha_composite(halo, im).resize((size, size), Image.Resampling.LANCZOS)
    return png(im)


def station_sky(w, h):
    im = Image.new("RGBA", (w, h))
    d = ImageDraw.Draw(im)
    for y in range(h):
        t = y / h
        color = tuple(round(a + (b - a) * t) for a, b in zip((19, 27, 59), (85, 111, 127)))
        d.line((0, y, w, y), fill=(*color, 255))
    rng = random.Random(2107)
    for _ in range(95):
        x, y = rng.randrange(w), rng.randrange(h // 2)
        d.point((x, y), fill=rng.choice(("#526882", "#90a4bd", "#c0b096", "#d8c6a5")))
    moon_x, moon_y = int(w * .56), int(h * .27)
    for rr in range(39, 1, -1):
        d.ellipse((moon_x - rr, moon_y - rr, moon_x + rr, moon_y + rr),
                  fill=("#d2c39f" if rr <= 24 else (54 + (39 - rr) * 2, 75 + (39 - rr) * 3, 98 + (39 - rr) * 2)))
    for layer, color in enumerate(("#3e5269", "#34465a", "#27394c")):
        y = 180 + layer * 44
        points = [(x, y + rng.randrange(12, 78)) for x in range(-45, w + 90, 46)]
        d.polygon([(0, h), *points, (w, h)], fill=color)
    return png(im)


def station_layer(w, h):
    im = Image.new("RGBA", (w, h))
    d = ImageDraw.Draw(im)
    for x in range(18, w, 107):
        top = 178 - ((x * 17) % 70)
        d.line((x + 18, top, x + 18, h), fill="#172937", width=10)
        d.polygon(((x - 19, top + 55), (x + 17, top - 3), (x + 59, top + 55)), fill="#213443")
        d.rectangle((x - 7, top + 55, x + 44, h), fill="#223446", outline="#152838", width=2)
        d.rectangle((x + 12, top + 65, x + 22, top + 85), fill="#594d4c")
        d.rectangle((x + 14, top + 67, x + 20, top + 83), fill="#e6a757")
        d.rectangle((x - 11, h - 76, x + 52, h - 72), fill="#162936")
    return png(im)


def ward_ground(w=128, h=64):
    image = Image.new("RGBA", (w, h))
    draw = ImageDraw.Draw(image)
    for i in range(w // h):
        x = i * h
        draw.rectangle((x, 0, x + h - 1, h - 1), fill="#213342")
        draw.rectangle((x, 0, x + h - 1, 9), fill="#8ba29c")
        draw.line([(x, 13), (x + h - 1, 13)], fill="#536d6f", width=2)
        for row in range(3):
            for column in range(5):
                left = x + column * 14 - (row % 2) * 5
                draw.rectangle((max(x, left), 19 + row * 14, min(x + h - 1, left + 9), 28 + row * 14),
                               fill=("#304955", "#273e4c", "#394e54")[(column * (i + 1) + row) % 3])
    return png(image)


def moss_atlas():
    im = Image.new("RGBA", (64, 16))
    draw = ImageDraw.Draw(im)
    for tile, color in enumerate(("#34504b", "#4b6f58", "#233133", "#385265")):
        x = tile * 16
        draw.rectangle((x, 0, x + 15, 15), fill=color)
        if tile == 2:
            draw.rectangle((x, 0, x + 15, 6), fill="#709578")
            draw.line((x + 1, 8, x + 14, 8), fill="#151e2c")
        for p in range(9):
            xx, yy = x + (p * 13 + tile * 9) % 16, (p * 7 + tile * 3) % 16
            draw.line((xx, yy, min(x + 15, xx + 1), yy), fill=("#385265" if tile == 3 else PIX[3 if tile == 0 else 2]))
        if tile == 1:
            draw.point((x + 6, 8), fill="#d0a86e")
    return png(im)


def moss_backdrop(w, h):
    """A native pixel pond and a separate lamp reflection layer."""
    water = Image.new("RGBA", (w, h), "#1c303b")
    reflections = Image.new("RGBA", (w, h))
    ground, lights = ImageDraw.Draw(water), ImageDraw.Draw(reflections)
    for row in range(0, h, 6):
        for x in range((row * 5) % 19, w, 23):
            ground.line((x, row, min(w - 1, x + 9), row), fill="#294652")
            if (x + row) % 5 == 0:
                lights.line((x + 1, row + 1, min(w - 1, x + 5), row + 1), fill="#b6a46e")
    return png(water), png(reflections)


def moss_sample_scene():
    """An illustrated level study made from the sample's native sprites and palette."""
    width, height = 320, 176
    scene = Image.new('RGBA', (width, height))
    draw = ImageDraw.Draw(scene)
    rng = random.Random(314)
    for y in range(height):
        draw.line((0, y, width, y), fill=(15 + y // 9, 27 + y // 6, 39 + y // 8))
    for _ in range(49):
        x, y = rng.randrange(width), rng.randrange(84)
        draw.point((x, y), fill=rng.choice(('#314955', '#526165', '#8a886b')))
    moon = (242, 43)
    for r, color in ((28, '#213742'), (23, '#2b4249'), (19, '#475552'), (15, '#d9c89b')):
        draw.ellipse((moon[0] - r, moon[1] - r, moon[0] + r, moon[1] + r), fill=color)
    for y, color, trunk in ((71, '#263f45', '#26383f'), (89, '#20363e', '#1c2d36'), (102, '#1a2d36', '#172731')):
        draw.polygon([(0, height), *((x, y + rng.randrange(-6, 7)) for x in range(0, width + 10, 8)), (width, height)], fill=color)
        for x in range(-6, width + 12, 12):
            x += rng.randrange(-3, 4)
            top = y - rng.randrange(12, 37)
            draw.line((x, top, x, y + 8), fill=trunk, width=2)
            for level in range(4):
                branch = top + level * 5
                draw.polygon(((x, branch), (x - 3 - level, branch + 9), (x + 4 + level, branch + 9)), fill=trunk)
    draw.polygon(((0, 130), (320, 119), (320, 176), (0, 176)), fill='#1b323b')
    for _ in range(158):
        x, y = rng.randrange(width), rng.randrange(130, height)
        draw.line((x, y, x + rng.randrange(2, 10), y), fill=rng.choice(('#254550', '#31535a', '#456464')))
    for y in range(125, 158, 3):
        x = 242 + rng.randrange(-10, 10)
        draw.line((x, y, x + rng.randrange(3, 10), y), fill='#7d7960')
    path = [(0, 148), (38, 141), (79, 141), (108, 130), (162, 128), (190, 120), (278, 120), (320, 129)]
    draw.polygon([*path, (320, 153), (275, 143), (192, 142), (164, 151), (108, 152), (80, 162), (0, 169)], fill='#2a3d3c')
    draw.line(path, fill='#547363', width=3)
    for y in range(131, 161, 5):
        for x in range((y * 3) % 18, 320, 19):
            if scene.getpixel((x, y))[:3] == (42, 61, 60):
                draw.rectangle((x, y, x + 9, y + 2), fill=rng.choice(('#3d5850', '#486155', '#324944')))
    for x, y in ((37, 141), (76, 141), (113, 130), (208, 120), (257, 120), (293, 124)):
        draw.line((x, y - 12, x, y + 6), fill='#172a2e', width=3)
        draw.line((x, y - 13, x, y - 6), fill='#698477', width=2)
    for x, y in ((165, 123), (257, 121)):
        halo = Image.new('RGBA', scene.size)
        light = ImageDraw.Draw(halo)
        light.ellipse((x - 15, y - 24, x + 15, y + 6), fill=(249, 171, 75, 76))
        scene.alpha_composite(halo.filter(ImageFilter.GaussianBlur(8)))
    with Image.open(BytesIO(hero('idle', 0, 'east', pixel=True))) as sprite:
        scene.alpha_composite(sprite, (149, 97))
    with Image.open(BytesIO(signal_prop(True))) as sprite:
        scene.alpha_composite(sprite, (245, 100))
    for edge in (0, width - 1):
        for i in range(15):
            x = edge + rng.randrange(-20, 21)
            y = 163 + rng.randrange(-13, 12)
            draw.polygon(((x, 176), (x + rng.randrange(-5, 6), y), (x + 3, 176)), fill='#14262d')
    return scene


def plate(pixel, color, glow):
    dim = (20, 20) if pixel else (48, 30)
    im = Image.new("RGBA", dim)
    draw = ImageDraw.Draw(im)
    x, y = dim[0] - 1, dim[1] - 1
    radius = 2 if pixel else 6
    draw.rounded_rectangle((0, 0, x, y), radius=radius, fill="#10202b", outline=glow)
    draw.rounded_rectangle((2, 2, x - 2, y - 2), radius=radius, fill=color)
    draw.line((5, 3, x - 5, 3), fill=glow)
    return png(im)


def signal_prop(pixel):
    size = 24 if pixel else 64
    img = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(img)
    def box(x0, y0, x1, y1):
        return tuple(round(v * (size - 1)) for v in (x0, y0, x1, y1))
    draw.ellipse(box(.19, .83, .8, .98), fill=(14, 23, 35, 130))
    draw.rounded_rectangle(box(.35, .48, .64, .91), radius=max(1, size // 14), fill="#22384b", outline="#688a8d")
    draw.polygon((box(.21, .49, .35, .22)[:2], box(.35, .22, .65, .22)[:2],
                  box(.65, .22, .80, .49)[:2], box(.80, .49, .21, .49)[:2]), fill="#2e4453", outline="#798a89")
    draw.rectangle(box(.40, .34, .60, .60), fill="#e8a95a", outline="#171d35")
    draw.rectangle(box(.44, .38, .56, .54), fill="#fff1bf")
    draw.line(box(.51, .59, .51, .86), fill="#a8a18b", width=max(1, size // 19))
    return png(img)


def demo(pixel):
    ident, title = ("moss-signal", "Moss Signal") if pixel else ("lantern-station", "Lantern Station")
    w, h = (320, 240) if pixel else (768, 432)
    directions = ("north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest") if pixel else ("right",)
    actions = ("idle", "run", "hit", "attack") if pixel else ("idle", "run", "jump", "hit", "attack")
    assets, clips, ports = {}, [], {}
    for direction in directions:
        for action in actions:
            count = len(POSES[action])
            names = []
            for frame in range(count):
                name = f"{action}_{direction}_{frame}"
                assets[name] = hero(action, frame, direction, pixel=pixel)
                names.append(name); ports[name] = name
            clips.append({"id": action + "_" + direction, "action": action, "direction": direction, "frames": names,
                          "durations_ms": ([175, 240] if action == "idle" else [80, 100, 80, 120] if action == "run"
                                           else [60, 75, 90, 95, 125, 150] if action == "hit" else [85, 105, 90, 185]),
                          "loop": action in ("idle", "run"), "anchor": [16, 29] if pixel else [64, 110],
                          "events": [{"name": "signal" if action == "attack" else "land", "frame": 2}]
                          if action in ("attack", "jump") else []})
    assets["surface"] = moss_atlas() if pixel else ward_ground()
    assets["sky"] = station_sky(w + 80, h)
    assets["horizon"] = station_layer(w + 80, h)
    if pixel:
        assets["sky"], assets["horizon"] = moss_backdrop(w + 80, h)
    assets["beacon"] = signal_prop(pixel)
    for state, color, glow in (("normal", "#2f4d57", "#80a496"), ("focus", "#416063", "#fabf72"),
                               ("pressed", "#354762", "#d5a673"), ("disabled", "#23333d", "#567080")):
        assets["panel_" + state] = plate(pixel, color, glow)
    steps = [{"id": "hero", "method": "character.clips@1", "inputs": ports, "params":
              {"identity": "Lamp keeper", "clips": clips, "required_actions": list(actions), "required_directions": list(directions),
               "asymmetric": True}}]
    dimensions = 16 if pixel else 64
    if pixel:
        grid = [[2 if x in (0, 19) or y in (0, 14) or (x in (7, 13) and 3 <= y <= 10 and y not in (5, 9))
                 else 3 if x > 15 and y < 6 else 1 if (x * 11 + y * 7) % 9 < 3 else 0
                 for x in range(20)] for y in range(15)]
        for y in range(7, 11):
            for x in range(2, 5):
                grid[y][x] = -1
    else:
        grid = [[0 if i % 3 else 1 for i in range(12)], [0] * 12]
    steps += [
        {"id": "terrain", "method": "terrain.map@1", "inputs": {"source": "surface"},
         "params": {"tile_width": dimensions, "tile_height": dimensions, "grid": grid, "collision_ids": [2] if pixel else [0, 1]}},
        {"id": "backdrop", "method": "background.parallax@1", "inputs": {"far": "sky", "mid": "horizon"},
         "params": {"width": w, "height": h, "camera_end": [62, 0], "layers": [
             {"id": "far", "input": "far", "factor_x": .18, "repeat_x": True},
             {"id": "lamps", "input": "mid", "factor_x": .58, "repeat_x": True},
         ]}},
        {"id": "effect", "method": "vfx.procedural@1", "inputs": {},
         "params": {"width": 40 if pixel else 112, "height": 40 if pixel else 112, "fps": 20, "duration_ms": 520, "loop": False,
                    "stages": [{"id": "smoke", "effect": "dust" if pixel else "smoke", "color": "#7b9e9b", "duration_ms": 460},
                               {"id": "flash", "effect": "hit" if pixel else "glow", "blend": "add", "color": "#ffd88f",
                                "start_ms": 50, "duration_ms": 320}],
                    "events": [{"name": "signal", "frame": 2}]}},
        {"id": "hud", "method": "ui.nine_slice@1", "inputs": {s: "panel_" + s for s in ("normal", "focus", "pressed", "disabled")},
         "params": {"states": {s: s for s in ("normal", "focus", "pressed", "disabled")}, "margins": [5, 5, 5, 5],
                    "sizes": [[100, 26], [140, 31], [220, 38]], "content_margins": [8, 6, 8, 6],
                    "sampling": "nearest" if pixel else "lanczos"}},
    ]
    steps.extend([{"id": "hero2", "base": "hero", "method": "local.refine@1", "inputs": {},
                   "params": {"operation": "adjust", "scope": {"kind": "clip", "clip_id": "hit_north" if pixel else "jump_right",
                              "first": 3 if pixel else 2, "last": 6 if pixel else 3}, "settings": {"brightness": 1.16}}},
                  {"id": "backdrop2", "base": "backdrop", "method": "local.refine@1", "inputs": {},
                   "params": {"operation": "adjust", "scope": {"kind": "layer", "layer_id": "lamps"},
                              "settings": {"brightness": .85, "saturation": .7}}},
                  {"id": "hud2", "base": "hud", "method": "local.refine@1", "inputs": {},
                   "params": {"operation": "adjust", "scope": {"kind": "state", "state": "focus"},
                              "settings": {"brightness": 1.16}}}])
    return {"id": ident, "name": title, "width": w, "height": h, "pixel": pixel, "inputs": assets, "steps": steps,
            "source": "Original pose coordinates, individually drawn silhouettes and authored backgrounds; no model media requests.",
            "engine_slots": {"backdrop": "backdrop2", "terrain": "terrain", "actor": "hero2", "effect": "effect", "hud": "hud2"},
            "placements": {"backdrop": [0, 0], "terrain": [0, 0 if pixel else 358], "actor": [56, 58],
                           "effect": [0, 0], "hud": [12, 10]}}
