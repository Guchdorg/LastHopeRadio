"""Non-studio trailer shots, all procedural.

  --shot street     rainy street at night, a lone figure shuffling under the streetlight
  --shot doug       Big Doug, the generator, rattling under a bare bulb out back
  --shot car        car dashboard at night: radio glowing on 100.4, wipers going

Run: blender -b --factory-startup -P outdoor.py -- --shot street --out out/x.png --frame 40
     blender -b --factory-startup -P outdoor.py -- --shot street --anim out/frames --start 1 --end 90
"""
import math
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
from bl_common import (TEX, args, box, camera, cyl, emission_strength, light, link, mat, move, plane, rain,  # noqa: E402
                       iter_fcurves, render, reset, smooth_keys, sphere, torus, use, wet_ground, wood, world)

HERE_TEX = TEX
arg = args()
SHOT = arg("--shot", "street")
OUT = arg("--out", f"out/{SHOT}.png")
ANIM = arg("--anim", None)
START, END = arg("--start", 1, int), arg("--end", 90, int)
FRAME = arg("--frame", 40, int)
SAMPLES = arg("--samples", 64, int)
random.seed(11)

scn, col = reset()
use(col)
M_BLACK = mat("black", (0.02, 0.02, 0.02), rough=0.5)
M_RAIN = mat("rain", (0.6, 0.7, 0.8), rough=0.1, emit=(0.55, 0.62, 0.75), strength=0.7)


def rig_part(name, parent, pivot_world):
    e = link(bpy.data.objects.new(name, None))
    e.location = pivot_world
    if parent:
        bpy.context.view_layer.update()
        e.parent = parent
        e.matrix_parent_inverse = parent.matrix_world.inverted()
    return e


def attach(objs, parent):
    bpy.context.view_layer.update()
    for o in objs:
        o.parent = parent
        o.matrix_parent_inverse = parent.matrix_world.inverted()


# ===========================================================================================================
if SHOT == "street":
    world(scn, (0.003, 0.004, 0.008), haze=0.06)
    road = wet_ground("asphalt")
    plane("road", (40, 40), (0, 0, 0), road)
    M_CURB = mat("curb", (0.18, 0.18, 0.17), rough=0.8)
    box("curb_n", (40, 0.25, 0.15), (0, 4.0, 0.075), M_CURB)
    box("curb_s", (40, 0.25, 0.15), (0, -4.0, 0.075), M_CURB)
    box("walk_n", (40, 2.5, 0.14), (0, 5.4, 0.07), M_CURB)
    # houses along the far side: siding boxes with dark (one lit) windows and pitched roofs
    SIDING = [mat(f"siding{i}", c, rough=0.7) for i, c in enumerate(
        [(0.35, 0.33, 0.3), (0.25, 0.3, 0.33), (0.4, 0.36, 0.28), (0.3, 0.28, 0.3)])]
    M_ROOF = mat("roof", (0.06, 0.06, 0.07), rough=0.6)
    M_WIN_DARK = mat("win_dark", (0.01, 0.012, 0.015), rough=0.05)
    M_WIN_LIT = mat("win_lit", (0, 0, 0), emit=(1.0, 0.62, 0.3), strength=4.0)
    for i, x in enumerate(range(-14, 16, 7)):
        w_, d_, h_ = 5.5, 6, 3.2
        y = 10.5
        box(f"house{i}", (w_, d_, h_), (x, y, h_ / 2), SIDING[i % 4], bevel=0.02)
        bpy.ops.mesh.primitive_cone_add(vertices=4, radius1=w_ * 0.78, depth=1.8, location=(x, y, h_ + 0.9),
                                        rotation=(0, 0, math.radians(45)))
        r = bpy.context.active_object
        r.scale = (1, 1.1, 1)
        r.data.materials.append(M_ROOF)
        move(r)
        for wx in (-1.6, 1.6):
            lit = (i == 1 and wx > 0)
            box(f"win{i}{wx}", (1.0, 0.05, 1.1), (x + wx, y - d_ / 2 - 0.02, 1.7), M_WIN_LIT if lit else M_WIN_DARK)
        box(f"door{i}", (0.9, 0.05, 2.0), (x, y - d_ / 2 - 0.02, 1.0), M_BLACK)
    # street lamp: pole + head + spot into the haze
    M_POLE = mat("pole", (0.1, 0.1, 0.1), rough=0.4, metal=0.8)
    M_LAMP = mat("lamp_head", (1, 0.8, 0.5), emit=(1.0, 0.65, 0.3), strength=40)
    for li, (lx, en) in enumerate(((-9.0, 1800), (-3.5, 2600), (1.5, 2000))):   # lamps behind the walkers
        cyl(f"lamp_pole{li}", 0.08, 6.0, (lx, 6.6, 3.0), M_POLE)
        box(f"lamp_arm{li}", (0.08, 1.4, 0.08), (lx, 5.95, 5.95), M_POLE)
        box(f"lamp_head{li}", (0.35, 0.55, 0.12), (lx, 5.3, 5.88), M_LAMP)
        light(f"lamp_spot{li}", "SPOT", (lx, 5.3, 5.75), en, (1.0, 0.62, 0.3), size=0.25,
              spot=(math.radians(80), 0.5))
    # cold moonlight from behind, so the figure reads as a silhouette with a rim
    light("moon", "AREA", (-6, 18, 12), 900, (0.45, 0.6, 1.0), rot=(math.radians(-120), 0, math.radians(15)), size=6)
    # a parked, dead car
    M_CAR = mat("car", (0.18, 0.05, 0.04), rough=0.25, coat=1.0)
    box("car_body", (4.2, 1.7, 0.7), (-4.8, 3.0, 0.62), M_CAR, bevel=0.12)
    box("car_cab", (2.2, 1.55, 0.6), (-5.0, 3.0, 1.2), M_CAR, bevel=0.12)
    for wx in (-6.1, -3.5):
        for wy in (2.2, 3.8):
            cyl("tire", 0.33, 0.22, (wx, wy, 0.33), M_BLACK, rot=(math.radians(90), 0, 0))
    # the horde: black silhouette cards (CC0 walk-cycle sprites, see tex/zombie_walk/SOURCE.md)
    N = 90
    ZW = HERE_TEX / "zombie_walk"
    seq = bpy.data.images.load(str(ZW / "w_0001.png"))
    seq.source = "SEQUENCE"
    NF = len(list(ZW.glob("w_*.png")))
    CARD_H = 3.0                       # figure is ~1.6 m tall inside a 3.0 m card
    FEET = 0.80                        # card centre sits this far above the feet
    rng = random.Random(4)

    def zombie(i, x, y, scale, speed, flip=False):
        m = bpy.data.materials.new(f"zmb{i}")
        m.use_nodes = True
        m.blend_method = "HASHED" if hasattr(m, "blend_method") else None
        nt = m.node_tree
        for n_ in list(nt.nodes):
            nt.nodes.remove(n_)
        tx = nt.nodes.new("ShaderNodeTexImage")
        tx.image = seq
        iu = tx.image_user
        iu.frame_duration = NF
        iu.frame_start = 1
        iu.frame_offset = rng.randrange(NF - N - 2)      # stay inside the sequence for the whole shot
        iu.use_cyclic = False
        iu.use_auto_refresh = True
        tx.interpolation = "Linear"
        bs = nt.nodes.new("ShaderNodeBsdfDiffuse")
        bs.inputs["Color"].default_value = (0.004, 0.004, 0.005, 1)
        tr = nt.nodes.new("ShaderNodeBsdfTransparent")
        mx = nt.nodes.new("ShaderNodeMixShader")
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(tx.outputs["Alpha"], mx.inputs["Fac"])
        nt.links.new(tr.outputs[0], mx.inputs[1])
        nt.links.new(bs.outputs[0], mx.inputs[2])
        nt.links.new(mx.outputs[0], out.inputs["Surface"])
        h = CARD_H * scale
        card = plane(f"zombie{i}", (h * 4 / 3 * (-1 if flip else 1), h), (x, y, FEET * scale), m,
                     rot=(math.radians(90), 0, 0))
        card.visible_shadow = True
        d = -1 if flip else 1
        card.keyframe_insert("location", frame=1)
        card.location.x = x + d * speed * (N - 1) / 30
        card.keyframe_insert("location", frame=N)
        for fc in iter_fcurves(card):
            for k in fc.keyframe_points:
                k.interpolation = "LINEAR"
        return card

    # a loose horde coming down the street toward the light, plus one close, out-of-focus walker
    i = 0
    for row_y, cnt in ((1.2, 6), (2.6, 7), (4.6, 5), (6.4, 4)):
        for k in range(cnt):
            zombie(i, rng.uniform(-11, 3.5), row_y + rng.uniform(-0.5, 0.5), rng.uniform(0.92, 1.08),
                   rng.uniform(0.25, 0.45), flip=rng.random() < 0.12)
            i += 1
    zombie(i, -3.4, -2.2, 1.0, 0.4)
    rain(260, (-8, 5), (-4, 7), (0, 7), M_RAIN, N, speed=12, length=(0.15, 0.3))
    # camera: across the street at head height, slow pan following the walkers
    co, look = camera((-4.5, -8.5, 1.9), (-2.5, 3.0, 1.2), lens=35, fstop=2.8, focus=(-1.5, 2.6, 1.2))
    co.keyframe_insert("location", frame=1)
    look.keyframe_insert("location", frame=1)
    co.location = (-2.9, -8.5, 1.85)
    look.location = (-0.6, 3.0, 1.2)
    co.keyframe_insert("location", frame=N)
    look.keyframe_insert("location", frame=N)
    smooth_keys(co)
    smooth_keys(look)

# ===========================================================================================================
elif SHOT == "doug":
    world(scn, (0.002, 0.002, 0.003), haze=0.04)
    M_CONC = mat("concrete", (0.22, 0.21, 0.2), rough=0.85, bump=(40, 0.25))
    plane("floor", (12, 12), (0, 0, 0), M_CONC)
    M_BLOCK = mat("block", (0.16, 0.155, 0.15), rough=0.9, bump=(9, 0.5, 3))
    box("wall_back", (8, 0.2, 4), (0, 1.6, 2), M_BLOCK, bevel=0)
    box("wall_side", (0.2, 8, 4), (-2.2, 0, 2), M_BLOCK, bevel=0)
    # Big Doug: tubular frame, engine, red tank with hand-painted name
    M_FRAMEP = mat("gen_frame", (0.05, 0.05, 0.05), rough=0.35, metal=0.7)
    M_ENGINE = mat("engine", (0.12, 0.12, 0.12), rough=0.45, metal=0.6)
    M_TANK = mat("tank", (0.55, 0.06, 0.03), rough=0.3, coat=0.6)
    M_PAINT = mat("paint", (0.85, 0.82, 0.72), rough=0.7)
    gen = link(bpy.data.objects.new("doug", None))
    gen.location = (0, 0.4, 0)
    parts = []
    W, D, H = 1.1, 0.7, 0.75
    for sx in (-1, 1):
        for sy in (-1, 1):
            parts.append(cyl("post", 0.025, H, (sx * W / 2, 0.4 + sy * D / 2, H / 2 + 0.05), M_FRAMEP))
        parts.append(cyl("rail", 0.025, D, (sx * W / 2, 0.4, H + 0.05), M_FRAMEP, rot=(math.radians(90), 0, 0)))
        parts.append(cyl("skid", 0.03, D, (sx * W / 2, 0.4, 0.05), M_FRAMEP, rot=(math.radians(90), 0, 0)))
    for sy in (-1, 1):
        parts.append(cyl("top", 0.025, W, (0, 0.4 + sy * D / 2, H + 0.05), M_FRAMEP, rot=(0, math.radians(90), 0)))
    parts.append(box("engine", (0.55, 0.45, 0.42), (-0.18, 0.4, 0.33), M_ENGINE, bevel=0.03))
    parts.append(cyl("alternator", 0.17, 0.38, (0.3, 0.4, 0.3), M_ENGINE, rot=(0, math.radians(90), 0)))
    parts.append(cyl("muffler", 0.06, 0.3, (0.05, 0.12, 0.5), M_FRAMEP, rot=(0, math.radians(90), 0)))
    parts.append(box("tank", (0.85, 0.5, 0.2), (0, 0.4, H + 0.17), M_TANK, bevel=0.06))
    parts.append(cyl("cap", 0.04, 0.04, (0.28, 0.4, H + 0.29), M_FRAMEP))
    bpy.ops.object.text_add(location=(-0.33, 0.144, H + 0.13), rotation=(math.radians(90), 0, 0))
    t = bpy.context.active_object
    t.data.body = "BIG DOUG"
    t.data.size = 0.11
    t.data.extrude = 0.002
    t.data.materials.append(M_PAINT)
    move(t)
    t.rotation_euler = (math.radians(90), math.radians(-3), 0)
    parts.append(t)
    attach(parts, gen)
    # extension cords snaking away
    M_CORD = mat("cord", (0.75, 0.5, 0.05), rough=0.5)
    for k in range(2):
        bpy.ops.curve.primitive_bezier_curve_add(location=(0, 0, 0))
        c = bpy.context.active_object
        sp = c.data.splines[0]
        sp.bezier_points.add(2)
        pts = [(0.55, 0.3 + k * 0.1, 0.25), (1.2, -0.3 + k * 0.3, 0.015), (2.6, -1.2 + k * 0.6, 0.015),
               (3.2, 0.5 + k * 0.4, 0.015)]
        for bp, p in zip(sp.bezier_points, pts):
            bp.co = p
            bp.handle_left_type = bp.handle_right_type = "AUTO"
        c.data.bevel_depth = 0.008
        c.data.materials.append(M_CORD)
        move(c)
    M_CAN = mat("gascan", (0.6, 0.05, 0.03), rough=0.35)
    box("can1", (0.3, 0.18, 0.38), (-1.3, 0.9, 0.19), M_CAN, bevel=0.03)
    box("can2", (0.3, 0.18, 0.38), (-1.75, 0.7, 0.19), M_CAN, rot=(0, 0, math.radians(20)), bevel=0.03)
    box("crate", (0.6, 0.45, 0.4), (1.5, 1.1, 0.2), mat("crate", (0.2, 0.13, 0.07), rough=0.8))
    # bare bulb on a cord, swinging a little; it flickers with the engine
    bulb_piv = link(bpy.data.objects.new("bulb_pivot", None))
    bulb_piv.location = (0.2, 0.2, 3.9)
    cord = cyl("bulb_cord", 0.006, 2.0, (0.2, 0.2, 2.9), M_BLACK)
    M_BULB = mat("bulb", (1, 0.85, 0.6), emit=(1.0, 0.7, 0.38), strength=60)
    bulb = sphere("bulb", 0.05, (0.2, 0.2, 1.85), M_BULB, scale=(1, 1, 1.3))
    bl = light("bulb_l", "POINT", (0.2, 0.2, 1.8), 55, (1.0, 0.66, 0.35), size=0.05)
    attach([cord, bulb, bl], bulb_piv)
    N = 90
    es = emission_strength(M_BULB)
    for f in range(1, N + 1):
        bulb_piv.rotation_euler = (math.radians(3.5 * math.sin(f / 30 * 2 * math.pi * 0.55)),
                                   math.radians(2.0 * math.sin(f / 30 * 2 * math.pi * 0.4 + 1)), 0)
        bulb_piv.keyframe_insert("rotation_euler", frame=f)
        gen.location = (random.uniform(-1, 1) * 0.004, 0.4 + random.uniform(-1, 1) * 0.003, abs(random.gauss(0, 0.003)))
        gen.keyframe_insert("location", frame=f)
        k = 1.0 - (0.25 if random.random() < 0.12 else 0) - random.uniform(0, 0.06)
        bl.data.energy = 55 * k
        bl.data.keyframe_insert("energy", frame=f)
        es.default_value = 60 * k
        es.keyframe_insert("default_value", frame=f)
    # rain through the open door on the right, lit cold
    light("door_spill", "AREA", (2.8, -1.5, 2.2), 60, (0.45, 0.55, 0.9), rot=(math.radians(70), 0, math.radians(60)), size=2,
          camera=False)
    co, look = camera((-1.2, -3.3, 0.85), (0.1, 0.4, 0.95), lens=24, fstop=3.2, focus=(-0.1, 0.15, 0.85))
    co.keyframe_insert("location", frame=1)
    co.location = (-0.95, -2.9, 0.82)
    co.keyframe_insert("location", frame=N)
    smooth_keys(co)

# ===========================================================================================================
elif SHOT == "car":
    # CC0 "Red SUV - PSX Car" by som_natalino (https://som-natalino.itch.io/red-suv), interior version
    world(scn, (0.002, 0.003, 0.006), haze=0.012)
    N = 111
    bpy.ops.import_scene.gltf(filepath=str(HERE_TEX.parent / "assets" / "car" / "src" / "suvinterior.glb"))
    car = link(bpy.data.objects.new("car_root", None))
    for o in list(bpy.context.selected_objects):
        if o.parent is None:
            o.parent = car
    car.rotation_euler = (0, 0, math.radians(180))      # model faces -Y; our road runs +Y
    car.scale = (1.4, 1.4, 1.4)
    M_WIND = mat("windshield", (0.8, 0.85, 0.9), rough=0.08, transmission=1.0, ior=1.33, bump=(30, 0.7, 0.2))
    for m_ in bpy.data.materials:
        if m_.node_tree:
            for n_ in m_.node_tree.nodes:
                if n_.type == "TEX_IMAGE":
                    n_.interpolation = "Linear"     # soften the pixel-art textures a little
    for o in bpy.data.objects:
        if o.type == "MESH":
            for slot in o.material_slots:
                if slot.material and slot.material.name.startswith("Windows"):
                    slot.material = M_WIND
    # the radio, fitted into the centre slot of the dash (faces the cabin, tilted up 27 degrees)
    M_RDIAL = mat("rdial", rough=0.3, tex=TEX / "dial.png", emit=True, strength=1.6)
    rot = (math.radians(63), 0, 0)
    nrm = (0, -0.89, 0.45)
    c0 = (0.05, 0.681, 1.051)

    def on_dash(off, d=0.0):
        return (c0[0] + off, c0[1] + nrm[1] * d, c0[2] + nrm[2] * d)
    box("radio_bezel", (0.27, 0.085, 0.012), on_dash(0, 0.004), M_BLACK, rot=rot, bevel=0.004)
    plane("radio_dial", (0.19, 0.038), on_dash(0, 0.011), M_RDIAL, rot=rot)
    dx = -0.095 + 0.19 * (110 + (2048 - 220) * (100.4 - 88) / 20) / 2048
    box("radio_needle", (0.002, 0.03, 0.001), on_dash(dx, 0.012),
        mat("rneedle", (1, 0.1, 0.03), emit=(1, 0.1, 0.03), strength=4), rot=rot, bevel=0)
    M_CHROME = mat("chrome", (0.8, 0.8, 0.82), rough=0.15, metal=1.0)
    for kx in (-0.115, 0.115):
        cyl("rknob", 0.013, 0.02, on_dash(kx, 0.014), M_CHROME, rot=rot)
    light("radio_glow", "AREA", on_dash(0, 0.08), 1.5, (1.0, 0.7, 0.35), rot=(math.radians(-117), 0, 0), size=0.2,
          camera=False)
    light("gauge_glow", "POINT", (-0.46, 0.62, 1.1), 0.6, (1.0, 0.55, 0.2), size=0.05, camera=False)
    light("dash_fill", "AREA", (0.0, 0.2, 1.9), 14, (0.5, 0.6, 0.9), size=1.0, camera=False)
    # the road outside: lane dashes and roadside lamps rushing past
    road = wet_ground("road")
    plane("road", (14, 200), (0, 90, 0), road)
    M_LINE = mat("line", (0.8, 0.75, 0.5), rough=0.5, emit=(0.3, 0.28, 0.18), strength=0.6)
    dashes = [box(f"dash{i}", (0.12, 2.0, 0.01), (-0.9, 4 + i * 8, 0.01), M_LINE, bevel=0) for i in range(12)]
    M_SLAMP = mat("slamp", (1, 0.8, 0.5), emit=(1.0, 0.6, 0.25), strength=50)
    lamps = [sphere(f"slamp{i}", 0.25, (4.0, 10 + i * 30, 5.5), M_SLAMP) for i in range(4)]
    light("headlights", "SPOT", (0, 3.0, 0.8), 9000, (1.0, 0.92, 0.8), rot=(math.radians(80), 0, 0), size=0.3,
          spot=(math.radians(50), 0.6), camera=False)
    speed = 0.6      # m/frame (~65 km/h)
    for f in range(1, N + 1):
        for i, d in enumerate(dashes):
            d.location.y = 4 + ((i * 8 - f * speed) % 96)
            d.keyframe_insert("location", frame=f)
        for i, lp in enumerate(lamps):
            lp.location.y = 6 + ((i * 30 - f * speed) % 120)
            lp.keyframe_insert("location", frame=f)
    for o in dashes + lamps:
        for fc in iter_fcurves(o):
            for k in fc.keyframe_points:
                k.interpolation = "LINEAR"
    # moonlit sky glow on the horizon
    plane("sky", (200, 40), (0, 120, 10), mat("skyglow", (0, 0, 0), emit=(0.05, 0.08, 0.16), strength=2.0),
          rot=(math.radians(90), 0, 0))
    co, look = camera((0.32, -0.8, 1.38), (0.0, 2.0, 0.92), lens=24, fstop=2.4, focus=(0.05, 0.69, 1.06))
    co.keyframe_insert("location", frame=1)
    co.location = (0.26, -0.68, 1.36)
    co.keyframe_insert("location", frame=N)
    smooth_keys(co)

render(scn, SAMPLES, out=OUT, anim=ANIM, start=START, end=END, frame=FRAME)
