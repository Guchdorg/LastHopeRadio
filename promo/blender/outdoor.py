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
    world(scn, (0.003, 0.004, 0.008), haze=0.045)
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
    cyl("lamp_pole", 0.08, 6.0, (1.0, 4.4, 3.0), M_POLE)
    box("lamp_arm", (0.08, 1.4, 0.08), (1.0, 3.75, 5.95), M_POLE)
    M_LAMP = mat("lamp_head", (1, 0.8, 0.5), emit=(1.0, 0.65, 0.3), strength=40)
    box("lamp_head", (0.35, 0.55, 0.12), (1.0, 3.1, 5.88), M_LAMP)
    light("lamp_spot", "SPOT", (1.0, 3.1, 5.75), 2200, (1.0, 0.62, 0.3), size=0.25, spot=(math.radians(75), 0.45))
    # cold moonlight from behind, so the figure reads as a silhouette with a rim
    light("moon", "AREA", (-6, 18, 12), 900, (0.45, 0.6, 1.0), rot=(math.radians(-120), 0, math.radians(15)), size=6)
    # a parked, dead car
    M_CAR = mat("car", (0.18, 0.05, 0.04), rough=0.25, coat=1.0)
    box("car_body", (4.2, 1.7, 0.7), (-4.8, 3.0, 0.62), M_CAR, bevel=0.12)
    box("car_cab", (2.2, 1.55, 0.6), (-5.0, 3.0, 1.2), M_CAR, bevel=0.12)
    for wx in (-6.1, -3.5):
        for wy in (2.2, 3.8):
            cyl("tire", 0.33, 0.22, (wx, wy, 0.33), M_BLACK, rot=(math.radians(90), 0, 0))
    # the figure: shuffling, one leg dragging, arms low; walks toward the lamp's pool of light
    M_FIG = mat("fig", (0.05, 0.045, 0.045), rough=0.8)
    hips = link(bpy.data.objects.new("hips", None))
    hips.location = (-2.6, 2.6, 0.95)
    torso = box("torso", (0.32, 0.22, 0.6), (-2.6, 2.6, 1.3), M_FIG, bevel=0.08)
    head = sphere("head", 0.11, (-2.6, 2.58, 1.72), M_FIG, scale=(0.9, 1, 1.1))
    attach([torso, head], hips)
    limbs = {}
    for nm, px, pz, ln, r_ in (("legL", -0.09, 0.95, 0.9, 0.065), ("legR", 0.09, 0.95, 0.9, 0.065),
                               ("armL", -0.21, 1.55, 0.7, 0.05), ("armR", 0.21, 1.55, 0.7, 0.05)):
        piv = rig_part(nm, hips, (-2.6 + px, 2.6, pz))
        seg = cyl(nm + "_m", r_, ln, (-2.6 + px, 2.6, pz - ln / 2), M_FIG)
        attach([seg], piv)
        limbs[nm] = piv
    hips.rotation_euler = (0, 0, math.radians(-90))     # facing +x, across the street
    N = 90
    for f in range(1, N + 1):
        t = f / 30.0
        ph = t * 2 * math.pi * 0.7
        hips.location = (-2.6 + 0.45 * t, 2.6, 0.95 + 0.03 * abs(math.sin(ph)))
        hips.rotation_euler = (math.radians(4 + 3 * math.sin(ph)), math.radians(8), math.radians(-90 + 6 * math.sin(ph / 2)))
        hips.keyframe_insert("location", frame=f)
        hips.rotation_euler.x = math.radians(10)          # hunched forward
        hips.keyframe_insert("rotation_euler", frame=f)
        limbs["legL"].rotation_euler = (math.radians(22 * math.sin(ph)), 0, 0)
        limbs["legR"].rotation_euler = (math.radians(-10 * math.sin(ph) - 6), 0, math.radians(4))   # the dragging leg
        limbs["armL"].rotation_euler = (math.radians(-25 + 6 * math.sin(ph + 1)), 0, math.radians(-6))
        limbs["armR"].rotation_euler = (math.radians(-10 + 4 * math.sin(ph)), 0, math.radians(8))
        for lb in limbs.values():
            lb.keyframe_insert("rotation_euler", frame=f)
    rain(260, (-6, 5), (-2, 7), (0, 7), M_RAIN, N, speed=12, length=(0.15, 0.3))
    # camera: from a second-floor window across the street, slow drift; window frame soft in the foreground
    M_FRAME = mat("frame", (0.5, 0.48, 0.44), rough=0.6)
    co, look = camera((-9.5, -4.5, 3.2), (0.2, 3.0, 1.2), lens=45, fstop=2.8, focus=(-2.0, 2.6, 1.2))
    co.keyframe_insert("location", frame=1)
    co.location = (-9.0, -4.7, 3.1)
    co.keyframe_insert("location", frame=N)
    smooth_keys(co)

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
    world(scn, (0.002, 0.003, 0.006), haze=0.012)
    N = 111
    M_DASH = mat("dash", (0.03, 0.03, 0.032), rough=0.6, bump=(120, 0.08))
    box("dash", (1.9, 0.6, 0.18), (0, 0.5, 0.92), M_DASH, rot=(math.radians(-8), 0, 0), bevel=0.05)
    box("dash_face", (1.9, 0.08, 0.32), (0, 0.24, 0.76), M_DASH, bevel=0.03)
    box("console", (0.42, 0.5, 0.5), (0.0, 0.05, 0.45), M_DASH, bevel=0.04)
    # car radio: small dial using the same texture, needle on 100.4
    M_RDIAL = mat("rdial", rough=0.3, tex=TEX / "dial.png", emit=True, strength=1.6)
    box("radio_bezel", (0.3, 0.02, 0.09), (0, 0.198, 0.74), M_BLACK, bevel=0.005)
    plane("radio_dial", (0.2, 0.04), (0, 0.186, 0.745), M_RDIAL, rot=(math.radians(90), 0, 0))
    dx = -0.1 + 0.2 * (110 + (2048 - 220) * (100.4 - 88) / 20) / 2048
    box("radio_needle", (0.002, 0.001, 0.034), (dx, 0.184, 0.745), mat("rneedle", (1, 0.1, 0.03), emit=(1, 0.1, 0.03),
                                                                       strength=4), bevel=0)
    M_CHROME = mat("chrome", (0.8, 0.8, 0.82), rough=0.15, metal=1.0)
    for kx in (-0.13, 0.13):
        cyl("rknob", 0.014, 0.02, (kx, 0.18, 0.745), M_CHROME, rot=(math.radians(90), 0, 0))
    light("radio_glow", "AREA", (0, 0.12, 0.76), 2.0, (1.0, 0.7, 0.35), rot=(math.radians(-90), 0, 0), size=0.2, camera=False)
    light("dash_fill", "AREA", (0.2, 0.4, 1.7), 18, (0.5, 0.6, 0.9), size=1.2, camera=False)
    # gauges, green
    M_GAUGE = mat("gauge", (0, 0, 0), emit=(0.25, 1.0, 0.45), strength=4)
    for gx in (-0.62, -0.38):
        cyl("gauge", 0.09, 0.01, (gx, 0.2, 0.86), M_GAUGE, rot=(math.radians(90), 0, 0))
        cyl("gauge_hood", 0.1, 0.06, (gx, 0.18, 0.86), M_DASH, rot=(math.radians(90), 0, 0))
    torus("wheel", 0.19, 0.02, (-0.5, -0.05, 0.82), mat("wheel", (0.02, 0.02, 0.02), rough=0.4),
          rot=(math.radians(70), 0, 0))
    # windshield with rain bump, frame pillars
    M_WIND = mat("windshield", (0.8, 0.85, 0.9), rough=0.1, transmission=1.0, ior=1.33, bump=(30, 0.7, 0.2))
    plane("windshield", (2.0, 0.9), (0, 0.95, 1.35), M_WIND, rot=(math.radians(55), 0, 0))
    box("pillarL", (0.06, 0.06, 1.0), (-1.0, 0.95, 1.35), M_DASH, rot=(math.radians(-35), 0, 0))
    box("pillarR", (0.06, 0.06, 1.0), (1.0, 0.95, 1.35), M_DASH, rot=(math.radians(-35), 0, 0))
    box("roof", (2.1, 0.8, 0.05), (0, 0.9, 1.75), M_DASH)
    # wiper sweeping across the glass
    wpiv = link(bpy.data.objects.new("wiper_piv", None))      # lies in the glass plane
    wpiv.location = (0.4, 0.62, 1.04)
    wpiv.rotation_euler = (math.radians(55), 0, 0)
    wspin = link(bpy.data.objects.new("wiper_spin", None))
    wspin.parent = wpiv
    wip = box("wiper", (0.85, 0.014, 0.014), (-0.43, 0, 0.01), M_BLACK, bevel=0)
    wip.parent = wspin
    for f, a in [(1, 0), (14, -160), (28, 0), (52, 0), (66, -160), (80, 0), (104, 0), (111, -70)]:
        wspin.rotation_euler = (0, 0, math.radians(a))
        wspin.keyframe_insert("rotation_euler", frame=f)
    wpiv = wspin
    smooth_keys(wpiv)
    # the road outside: lane dashes and roadside lamps rushing past
    road = wet_ground("road")
    plane("road", (14, 200), (0, 90, 0), road)
    M_LINE = mat("line", (0.8, 0.75, 0.5), rough=0.5, emit=(0.3, 0.28, 0.18), strength=0.6)
    dashes = [box(f"dash{i}", (0.12, 2.0, 0.01), (-0.9, 4 + i * 8, 0.01), M_LINE, bevel=0) for i in range(12)]
    M_SLAMP = mat("slamp", (1, 0.8, 0.5), emit=(1.0, 0.6, 0.25), strength=50)
    lamps = [sphere(f"slamp{i}", 0.25, (4.0, 10 + i * 30, 5.5), M_SLAMP) for i in range(4)]
    light("headlights", "SPOT", (0, 2.2, 0.7), 6000, (1.0, 0.92, 0.8), rot=(math.radians(80), 0, 0), size=0.3,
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
    co, look = camera((0.42, -0.75, 1.22), (-0.05, 1.2, 0.75), lens=22, fstop=2.2, focus=(0, 0.19, 0.745))
    co.keyframe_insert("location", frame=1)
    co.location = (0.36, -0.6, 1.2)
    co.keyframe_insert("location", frame=N)
    smooth_keys(co)

render(scn, SAMPLES, out=OUT, anim=ANIM, start=START, end=END, frame=FRAME)
