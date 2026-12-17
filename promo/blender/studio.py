"""Milo's studio at night, built entirely from code (no game assets).

blender -b --factory-startup -P studio.py -- --out OUT.png [--samples N] [--frame F] [--anim OUTDIR --start S --end E]
Picture is 1920x804 (the 2.39:1 area of the trailer); the trailer adds the letterbox bars.
"""
import math
import random
import sys
from pathlib import Path

import bpy
from mathutils import Vector

HERE = Path(__file__).resolve().parent
TEX = HERE / "tex"
argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def arg(name, default=None, cast=str):
    return cast(argv[argv.index(name) + 1]) if name in argv else default


OUT = arg("--out", str(HERE / "out" / "studio_hero.png"))
SAMPLES = arg("--samples", 160, int)
FRAME = arg("--frame", 1, int)
ANIM = arg("--anim", None)
SHOT = arg("--shot", "wide")
CAT_YAW = arg("--catyaw", 0.0, float)
CAT_DX = arg("--catdx", 0.195, float)
START, END = arg("--start", 1, int), arg("--end", 120, int)
random.seed(11)

# ---- reset -------------------------------------------------------------------------------------------------
bpy.ops.wm.read_factory_settings(use_empty=True)
scn = bpy.context.scene
C = bpy.data.collections.new("Studio")
scn.collection.children.link(C)


def link(o):
    C.objects.link(o)
    return o


# ---- materials ---------------------------------------------------------------------------------------------
def mat(name, color=(0.5, 0.5, 0.5), rough=0.5, metal=0.0, emit=None, strength=0.0, tex=None, sheen=0.0, alpha=None,
        transmission=0.0, ior=1.45, bump=None):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    if sheen:
        b.inputs["Sheen Weight"].default_value = sheen
    if transmission:
        b.inputs["Transmission Weight"].default_value = transmission
        b.inputs["IOR"].default_value = ior
    if tex:
        t = nt.nodes.new("ShaderNodeTexImage")
        t.image = bpy.data.images.load(str(tex))
        nt.links.new(t.outputs["Color"], b.inputs["Base Color"])
        if emit:
            nt.links.new(t.outputs["Color"], b.inputs["Emission Color"])
    elif emit:
        b.inputs["Emission Color"].default_value = (*emit, 1)
    if emit:
        b.inputs["Emission Strength"].default_value = strength
    if bump:   # (scale, strength, stretch_z)
        n = nt.nodes.new("ShaderNodeTexNoise")
        n.inputs["Scale"].default_value = bump[0]
        if len(bump) > 2:
            mp = nt.nodes.new("ShaderNodeMapping")
            mp.inputs["Scale"].default_value = (1, 1, bump[2])
            tc = nt.nodes.new("ShaderNodeTexCoord")
            nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
            nt.links.new(mp.outputs["Vector"], n.inputs["Vector"])
        bp = nt.nodes.new("ShaderNodeBump")
        bp.inputs["Strength"].default_value = bump[1]
        nt.links.new(n.outputs["Fac"], bp.inputs["Height"])
        nt.links.new(bp.outputs["Normal"], b.inputs["Normal"])
    return m


def wood(name, base=(0.23, 0.12, 0.05)):
    m = mat(name, base, rough=0.45)
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    w = nt.nodes.new("ShaderNodeTexWave")
    w.inputs["Scale"].default_value = 3.0
    w.inputs["Distortion"].default_value = 6.0
    w.inputs["Detail"].default_value = 3.0
    r = nt.nodes.new("ShaderNodeValToRGB")
    r.color_ramp.elements[0].color = (*[c * 0.6 for c in base], 1)
    r.color_ramp.elements[1].color = (*[min(1, c * 1.5) for c in base], 1)
    nt.links.new(w.outputs["Fac"], r.inputs["Fac"])
    nt.links.new(r.outputs["Color"], b.inputs["Base Color"])
    return m


# ---- primitives --------------------------------------------------------------------------------------------
def box(name, size, loc, m, rot=(0, 0, 0), bevel=0.004):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    o.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if bevel:
        mod = o.modifiers.new("bev", "BEVEL")
        mod.width = bevel
        mod.segments = 2
    o.data.materials.append(m)
    move(o)
    return o


def cyl(name, r, h, loc, m, rot=(0, 0, 0), verts=32):
    bpy.ops.mesh.primitive_cylinder_add(radius=r, depth=h, location=loc, rotation=rot, vertices=verts)
    o = bpy.context.active_object
    o.name = name
    o.data.materials.append(m)
    bpy.ops.object.shade_smooth()
    move(o)
    return o


def sphere(name, r, loc, m, scale=(1, 1, 1), rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_uv_sphere_add(radius=r, location=loc, rotation=rot, segments=48, ring_count=24)
    o = bpy.context.active_object
    o.name = name
    o.scale = scale
    o.data.materials.append(m)
    bpy.ops.object.shade_smooth()
    move(o)
    return o


def plane(name, size, loc, m, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_plane_add(size=1, location=loc, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    o.scale = (size[0], size[1], 1)
    o.data.materials.append(m)
    move(o)
    return o


def move(o):
    for c in list(o.users_collection):
        c.objects.unlink(o)
    C.objects.link(o)


# ---- materials used ----------------------------------------------------------------------------------------
M_WALL = mat("wall", (0.20, 0.22, 0.18), rough=0.9, bump=(40, 0.08))
M_FLOOR = wood("floor", (0.16, 0.10, 0.06))
M_DESK = wood("desk", (0.26, 0.14, 0.06))
M_CONSOLE = mat("console", (0.05, 0.055, 0.06), rough=0.35, metal=0.3)
M_PANEL = mat("panel", (0.42, 0.40, 0.36), rough=0.4, metal=0.6)
M_SLOT = mat("slot", (0.01, 0.01, 0.01), rough=0.6)
M_CAP = mat("cap", (0.85, 0.82, 0.75), rough=0.4)
M_CAP_R = mat("cap_r", (0.7, 0.12, 0.08), rough=0.4)
M_KNOB = mat("knob", (0.03, 0.03, 0.03), rough=0.3, metal=0.2)
M_CHROME = mat("chrome", (0.8, 0.8, 0.82), rough=0.15, metal=1.0)
M_RADIO = wood("radio", (0.30, 0.16, 0.07))
M_DIAL = mat("dial", rough=0.3, tex=TEX / "dial.png", emit=True, strength=0.6)
M_VU = mat("vu", rough=0.3, tex=TEX / "vu.png", emit=True, strength=1.4)
M_NEEDLE = mat("needle", (0.8, 0.05, 0.02), rough=0.4, emit=(1.0, 0.08, 0.02), strength=3.0)
M_BLACK = mat("black", (0.015, 0.015, 0.015), rough=0.5)
M_MIC = mat("mic", (0.08, 0.08, 0.09), rough=0.25, metal=0.8)
M_GRILLE = mat("grille", (0.35, 0.35, 0.36), rough=0.45, metal=1.0, bump=(400, 0.6))
M_SHADE = mat("shade", (0.10, 0.22, 0.12), rough=0.35, metal=0.4)
M_BULB = mat("bulb", (1, 0.8, 0.5), emit=(1.0, 0.72, 0.42), strength=30)
M_MUG = mat("mug", (0.62, 0.15, 0.1), rough=0.25)
M_ONAIR_BOX = mat("onair_box", (0.05, 0.02, 0.02), rough=0.4)
M_ONAIR = mat("onair", (1, 0.1, 0.05), emit=(1.0, 0.06, 0.03), strength=18)
M_GLASS = mat("glass", (0.8, 0.85, 0.9), rough=0.12, transmission=1.0, ior=1.33, bump=(26, 0.9, 0.08))
M_FRAME = mat("frame", (0.35, 0.33, 0.30), rough=0.6)
M_CAT = mat("cat", (0.42, 0.43, 0.45), rough=0.8, sheen=1.0)
M_CAT_DARK = mat("cat_dark", (0.2, 0.2, 0.21), rough=0.8, sheen=0.8)
M_OUT = mat("outside", (0.0, 0.0, 0.0), emit=(0.03, 0.05, 0.10), strength=1.0)
M_STREET = mat("streetlamp", (1, 0.7, 0.4), emit=(1.0, 0.62, 0.30), strength=60)
CASS = [mat(f"cass{i}", c, rough=0.35) for i, c in enumerate(
    [(0.08, 0.08, 0.09), (0.55, 0.52, 0.45), (0.12, 0.2, 0.35), (0.45, 0.12, 0.08), (0.06, 0.06, 0.06)])]
M_LABEL = mat("label", (0.85, 0.82, 0.70), rough=0.6)

# ---- room --------------------------------------------------------------------------------------------------
plane("floor", (8, 8), (0, 0, 0), M_FLOOR)
box("wall_back_l", (2.4, 0.12, 3.0), (-1.95, 1.26, 1.5), M_WALL, bevel=0)
box("wall_back_r", (2.4, 0.12, 3.0), (1.95, 1.26, 1.5), M_WALL, bevel=0)
box("wall_back_b", (1.5, 0.12, 1.1), (0, 1.26, 0.55), M_WALL, bevel=0)
box("wall_back_t", (1.5, 0.12, 0.85), (0, 1.26, 2.575), M_WALL, bevel=0)
box("wall_left", (0.12, 6, 3.0), (-2.6, -1.5, 1.5), M_WALL, bevel=0)
box("ceiling", (6, 6, 0.1), (0, -1.5, 3.0), M_WALL, bevel=0)
# window: frame, mullions, rain-streaked glass
for nm, s, l in [("wf_l", (0.06, 0.16, 1.05), (-0.72, 1.26, 1.625)), ("wf_r", (0.06, 0.16, 1.05), (0.72, 1.26, 1.625)),
                 ("wf_b", (1.5, 0.2, 0.06), (0, 1.22, 1.12)), ("wf_t", (1.5, 0.16, 0.06), (0, 1.26, 2.13)),
                 ("wf_m", (0.035, 0.1, 1.0), (0, 1.26, 1.625)), ("wf_h", (1.44, 0.1, 0.035), (0, 1.26, 1.63))]:
    box(nm, s, l, M_FRAME)
box("glass", (1.42, 0.01, 1.0), (0, 1.27, 1.625), M_GLASS, bevel=0)
# outside: night sky + a street lamp in the rain
plane("outside", (9, 5), (0, 5.5, 1.8), M_OUT, rot=(math.radians(90), 0, 0))
sphere("streetlamp", 0.07, (1.4, 4.6, 2.4), M_STREET)
M_FAR = [mat(f"far{i}", (0, 0, 0), emit=c, strength=st) for i, (c, st) in enumerate(
    [((1.0, 0.65, 0.3), 25), ((0.9, 0.75, 0.5), 12), ((0.5, 0.65, 1.0), 10)])]
for i in range(14):
    sphere(f"far{i}", random.uniform(0.03, 0.06), (random.uniform(-3.5, 3.5), random.uniform(5.0, 5.4),
           random.uniform(0.6, 2.6)), random.choice(M_FAR))
M_RAIN = mat("rain", (0.6, 0.7, 0.8), rough=0.1, emit=(0.55, 0.62, 0.75), strength=2.5)
rain = []
for i in range(260):
    x, y = random.uniform(-1.6, 2.2), random.uniform(1.6, 4.2)
    z0 = random.uniform(0, 3.4)
    d = box(f"rain{i}", (0.0018, 0.0018, random.uniform(0.07, 0.14)), (x, y, z0), M_RAIN, bevel=0)
    rain.append((d, z0))
pl = bpy.data.lights.new("street_l", "POINT")
pl.energy = 400
pl.color = (1.0, 0.62, 0.32)
pl.shadow_soft_size = 0.3
link(bpy.data.objects.new("street_l", pl)).location = (1.4, 4.4, 2.3)
# cool moonlight through the window
al = bpy.data.lights.new("moon", "AREA")
al.energy = 120
al.size = 1.4
al.color = (0.55, 0.68, 1.0)
mo = link(bpy.data.objects.new("moon", al))
mo.location = (0.3, 2.6, 2.4)
mo.rotation_euler = (math.radians(-62), 0, math.radians(8))
mo.visible_camera = False
mo.visible_glossy = False
mo.visible_transmission = False

# ---- desk --------------------------------------------------------------------------------------------------
box("desktop", (2.6, 0.85, 0.05), (0, 0.55, 0.75), M_DESK)
for x in (-1.25, 1.25):
    box(f"desk_side{x}", (0.05, 0.8, 0.73), (x, 0.55, 0.365), M_DESK)
box("desk_back", (2.6, 0.04, 0.6), (0, 0.95, 0.45), M_DESK)

# mixing console (slanted)
tilt = math.radians(8)
con = box("console", (1.05, 0.5, 0.07), (-0.25, 0.48, 0.81), M_CONSOLE, rot=(tilt, 0, 0))
box("console_panel", (1.0, 0.46, 0.005), (-0.25, 0.48, 0.848), M_PANEL, rot=(tilt, 0, 0))
for i in range(10):
    x = -0.68 + i * 0.095
    y0 = 0.36
    z0 = 0.852 + (y0 - 0.48) * math.tan(tilt)
    box(f"slot{i}", (0.008, 0.2, 0.004), (x, y0, z0), M_SLOT, rot=(tilt, 0, 0), bevel=0)
    fy = y0 + random.uniform(-0.07, 0.06)
    box(f"fader{i}", (0.03, 0.022, 0.022), (x, fy, 0.865 + (fy - 0.48) * math.tan(tilt)), M_CAP_R if i == 8 else M_CAP,
        rot=(tilt, 0, 0))
    for k in range(3):
        ky = 0.53 + k * 0.055
        cyl(f"knob{i}_{k}", 0.011, 0.02, (x, ky, 0.865 + (ky - 0.48) * math.tan(tilt)), M_KNOB, rot=(tilt, 0, 0),
            verts=16)
# VU meters on a raised bridge
box("bridge", (0.5, 0.06, 0.13), (-0.25, 0.75, 0.86), M_CONSOLE)
needles = []
for j, x in enumerate((-0.37, -0.13)):
    plane(f"vu{j}", (0.18, 0.11), (x, 0.718, 0.865), M_VU, rot=(math.radians(90), 0, 0))
    nd = box(f"vu_needle{j}", (0.002, 0.002, 0.085), (x, 0.716, 0.83), M_BLACK, bevel=0)
    for v in nd.data.vertices:      # pivot at the needle's base
        v.co.z += 0.0425
    nd.location.z = 0.83 - 0.0425
    nd.rotation_euler = (0, math.radians(-25 + j * 10), 0)
    needles.append(nd)

# vintage tuner/receiver, dial glowing on 100.4
rx, ry, rz = 0.72, 0.62, 0.775
box("radio_body", (0.62, 0.28, 0.2), (rx, ry, rz + 0.1), M_RADIO, bevel=0.012)
box("radio_face", (0.58, 0.01, 0.16), (rx, ry - 0.141, rz + 0.1), M_BLACK, bevel=0.003)
plane("radio_dial", (0.36, 0.07), (rx - 0.06, ry - 0.147, rz + 0.12), M_DIAL, rot=(math.radians(90), 0, 0))
dial_x = lambda f: (rx - 0.06) - 0.18 + 0.36 * (110 + (2048 - 220) * (f - 88) / 20) / 2048
needle = box("radio_needle", (0.003, 0.002, 0.062), (dial_x(100.4), ry - 0.149, rz + 0.12), M_NEEDLE, bevel=0)
for k, kx in enumerate((rx + 0.19, rx + 0.25)):
    cyl(f"radio_knob{k}", 0.024, 0.03, (kx, ry - 0.16, rz + 0.11), M_CHROME, rot=(math.radians(90), 0, 0))
dl = bpy.data.lights.new("dial_glow", "AREA")
dl.energy = 6
dl.size = 0.3
dl.color = (1.0, 0.7, 0.35)
dg = link(bpy.data.objects.new("dial_glow", dl))
dg.location = (rx - 0.06, ry - 0.2, rz + 0.12)
dg.rotation_euler = (math.radians(-90), 0, 0)

# microphone on a boom arm, from the left
cyl("boom_post", 0.012, 0.5, (-1.05, 0.8, 1.0), M_MIC)
boom = cyl("boom_arm", 0.009, 0.75, (-0.78, 0.55, 1.22), M_MIC, rot=(0, math.radians(70), math.radians(-40)))
mic = cyl("mic_body", 0.03, 0.16, (-0.48, 0.33, 1.1), M_MIC, rot=(math.radians(70), 0, math.radians(-35)))
sphere("mic_grille", 0.036, (-0.43, 0.25, 1.075), M_GRILLE, scale=(1, 1, 1.15), rot=(math.radians(70), 0, math.radians(-35)))

# cassette stacks
for s_, (sx, sy, n) in enumerate([(0.32, 0.3, 6), (0.42, 0.33, 4)]):
    for k in range(n):
        box(f"cass{s_}_{k}", (0.11, 0.07, 0.017), (sx + random.uniform(-0.006, 0.006), sy, 0.785 + k * 0.018),
            random.choice(CASS), rot=(0, 0, math.radians(random.uniform(-6, 6))), bevel=0.002)
        box(f"lab{s_}_{k}", (0.08, 0.002, 0.011), (sx, sy - 0.036, 0.785 + k * 0.018), M_LABEL, bevel=0)

# desk lamp (warm pool of light)
cyl("lamp_base", 0.07, 0.02, (-1.0, 0.75, 0.785), M_SHADE)
cyl("lamp_stem", 0.008, 0.42, (-1.0, 0.75, 0.99), M_CHROME)
bpy.ops.mesh.primitive_cone_add(radius1=0.11, radius2=0.04, depth=0.13, location=(-0.92, 0.66, 1.2),
                                rotation=(math.radians(-35), math.radians(25), 0))
shade = bpy.context.active_object
shade.data.materials.append(M_SHADE)
bpy.ops.object.shade_smooth()
move(shade)
sphere("lamp_bulb", 0.025, (-0.9, 0.64, 1.16), M_BULB)
sl = bpy.data.lights.new("lamp", "SPOT")
sl.energy = 160
sl.spot_size = math.radians(85)
sl.spot_blend = 0.6
sl.color = (1.0, 0.68, 0.38)
sl.shadow_soft_size = 0.05
lo_ = link(bpy.data.objects.new("lamp", sl))
lo_.location = (-0.9, 0.64, 1.15)
lo_.rotation_euler = (math.radians(30), math.radians(-25), 0)

# record shelf on the right: rows of LP sleeves
M_SHELF = wood("shelf", (0.2, 0.11, 0.05))
SLEEVES = [mat(f"sleeve{i}", c, rough=0.55) for i, c in enumerate(
    [(0.55, 0.12, 0.08), (0.12, 0.25, 0.45), (0.75, 0.62, 0.35), (0.15, 0.35, 0.2), (0.08, 0.08, 0.08),
     (0.6, 0.45, 0.15), (0.5, 0.5, 0.48), (0.35, 0.15, 0.35)])]
for row, z in enumerate((1.1, 1.5, 1.9)):
    box(f"shelf{row}", (0.95, 0.34, 0.025), (1.75, 1.03, z), M_SHELF)
    x = 1.3
    while x < 2.2:
        t_ = random.uniform(0.006, 0.012)
        lean = math.radians(random.uniform(-3, 3)) if random.random() < 0.85 else math.radians(random.uniform(-14, 14))
        box(f"lp{row}_{x:.3f}", (t_, 0.31, 0.31), (x, 1.03, z + 0.17), random.choice(SLEEVES), rot=(0, lean, 0), bevel=0.001)
        x += t_ + random.uniform(0.001, 0.004)
        if random.random() < 0.04:
            x += 0.08
# coffee mug
cyl("mug", 0.04, 0.1, (0.15, 0.25, 0.825), M_MUG)
bpy.ops.mesh.primitive_torus_add(major_radius=0.025, minor_radius=0.007, location=(0.195, 0.25, 0.83),
                                 rotation=(math.radians(90), 0, 0))
h = bpy.context.active_object
h.data.materials.append(M_MUG)
move(h)

# ON AIR sign on the wall
box("onair_box", (0.5, 0.06, 0.16), (-1.45, 1.18, 1.78), M_ONAIR_BOX)
bpy.ops.object.text_add(location=(-1.45, 1.145, 1.745), rotation=(math.radians(90), 0, 0))
tx = bpy.context.active_object
tx.data.body = "ON AIR"
tx.data.align_x = "CENTER"
tx.data.size = 0.11
tx.data.extrude = 0.004
tx.data.materials.append(M_ONAIR)
move(tx)
ol = bpy.data.lights.new("onair_l", "POINT")
ol.energy = 12
ol.color = (1, 0.1, 0.05)
link(bpy.data.objects.new("onair_l", ol)).location = (-1.45, 1.05, 1.78)

# Static the cat, asleep in a loaf on top of the warm receiver.
# Built from metaballs so the body, haunches, chest, paws and tail melt into one soft shape, then given fur.
cx, cy, cz = rx + 0.03, ry + 0.01, rz + 0.2
M_FUR = bpy.data.materials.new("cat_fur")
M_FUR.use_nodes = True
_nt = M_FUR.node_tree
_b = _nt.nodes["Principled BSDF"]
_b.inputs["Roughness"].default_value = 0.85
_b.inputs["Sheen Weight"].default_value = 1.0
_b.inputs["Sheen Roughness"].default_value = 0.35
_wv = _nt.nodes.new("ShaderNodeTexWave")            # soft grey tabby bands across the body
_wv.inputs["Scale"].default_value = 5.0
_wv.inputs["Distortion"].default_value = 14.0
_wv.inputs["Detail"].default_value = 3.0
_cr = _nt.nodes.new("ShaderNodeValToRGB")
_cr.color_ramp.elements[0].color = (0.22, 0.22, 0.23, 1)
_cr.color_ramp.elements[1].color = (0.36, 0.36, 0.37, 1)
_cr.color_ramp.elements[0].position = 0.35
_nt.links.new(_wv.outputs["Fac"], _cr.inputs["Fac"])
_nt.links.new(_cr.outputs["Color"], _b.inputs["Base Color"])
_nz = _nt.nodes.new("ShaderNodeTexNoise")          # fine fur grain
_nz.inputs["Scale"].default_value = 900
_bp = _nt.nodes.new("ShaderNodeBump")
_bp.inputs["Strength"].default_value = 0.25
_nt.links.new(_nz.outputs["Fac"], _bp.inputs["Height"])
_nt.links.new(_bp.outputs["Normal"], _b.inputs["Normal"])
M_CAT = M_FUR


def metacat(name, elems, threshold=0.6):
    mb = bpy.data.metaballs.new(name)
    mb.resolution = 0.004
    mb.render_resolution = 0.003
    mb.threshold = threshold
    for (kind, loc, r, size, rot) in elems:
        e = mb.elements.new()
        e.type = kind
        e.co = loc
        e.radius = r
        if kind == "ELLIPSOID":
            e.size_x, e.size_y, e.size_z = size
        if rot:
            from mathutils import Euler
            e.rotation = Euler(rot).to_quaternion()
    o = link(bpy.data.objects.new(name, mb))
    bpy.context.view_layer.objects.active = o
    for ob in bpy.context.selected_objects:
        ob.select_set(False)
    o.select_set(True)
    bpy.ops.object.convert(target="MESH")
    o = bpy.context.active_object
    o.name = name
    bpy.ops.object.shade_smooth()
    o.data.materials.append(M_FUR)
    return o


E = "ELLIPSOID"
B = "BALL"
body_el = [
    (E, (0.01, 0, 0.068), 0.15, (0.82, 0.55, 0.47), None),      # main loaf
    (B, (0.07, -0.045, 0.06), 0.07, None, None),                # haunches
    (B, (0.07, 0.045, 0.06), 0.07, None, None),
    (E, (-0.06, 0, 0.066), 0.07, (0.8, 0.95, 0.85), None),      # chest / shoulders
    (E, (-0.115, -0.03, 0.02), 0.034, (1.3, 0.6, 0.5), None),   # tucked front paws
    (E, (-0.115, 0.03, 0.02), 0.034, (1.3, 0.6, 0.5), None),
]
# tail: wraps from the rear around the near side to the front paws (dense, so it reads as one smooth tail)
for k in range(40):
    t = k / 39
    ang = math.radians(-10 - 205 * t)
    body_el.append((B, (0.0 + 0.135 * math.cos(ang), 0.0 + 0.105 * math.sin(ang), 0.024 - 0.004 * t),
                    0.03 - 0.006 * t, None, None))
body = metacat("cat_body", body_el)
body.location = (cx, cy, cz)

hx, hy, hz = cx - 0.155, cy - 0.025, cz + 0.098
head_el = [
    (E, (0, 0, 0), 0.075, (0.9, 1.05, 0.85), None),            # skull
    (B, (-0.02, -0.03, -0.02), 0.04, None, None),              # cheeks
    (B, (-0.025, 0.03, -0.02), 0.042, None, None),
    (E, (-0.05, 0, -0.026), 0.022, (0.9, 1.3, 0.75), None),     # short muzzle
]
head = metacat("cat_head", head_el, threshold=0.55)
head.location = (hx, hy, hz)
head_parts = [head]
M_NOSE = mat("cat_nose", (0.35, 0.18, 0.18), rough=0.4)
head_parts.append(sphere("cat_nose", 0.006, (hx - 0.07, hy, hz - 0.014), M_NOSE, scale=(0.6, 1.2, 0.6)))
M_EAR_IN = mat("cat_ear_in", (0.3, 0.2, 0.2), rough=0.7)
M_EYE = mat("cat_eye_open", (0.4, 0.5, 0.1), rough=0.2, emit=(0.75, 0.85, 0.25), strength=0.0)
eyes = []
for s_ in (-1, 1):
    # ears: thin, slightly cupped triangles leaning out
    bpy.ops.mesh.primitive_cone_add(radius1=0.025, radius2=0.002, depth=0.036, vertices=48,
                                    location=(hx + 0.012, hy + s_ * 0.036, hz + 0.058),
                                    rotation=(math.radians(s_ * -22), math.radians(12), 0))
    e = bpy.context.active_object
    e.scale = (0.3, 1.0, 1.0)
    bpy.ops.object.shade_smooth()
    e.data.materials.append(M_FUR)
    move(e)
    head_parts.append(e)
    ey = sphere(f"cat_eye{s_}", 0.0065, (hx - 0.061, hy + s_ * 0.026, hz + 0.006), M_EYE, scale=(0.35, 1.4, 0.2))
    head_parts.append(ey)
    eyes.append(ey)
pivot = link(bpy.data.objects.new("cat_head_pivot", None))
pivot.location = (cx - 0.1, cy - 0.025, cz + 0.07)
bpy.context.view_layer.update()
for hp in head_parts:
    hp.parent = pivot
    hp.matrix_parent_inverse = pivot.matrix_world.inverted()

# short fur on the body and head (hair particles); skipped quietly if this Blender lacks them
M_HAIR = bpy.data.materials.new("cat_hair")
M_HAIR.use_nodes = True
_hn = M_HAIR.node_tree
for n_ in list(_hn.nodes):
    if n_.type != "OUTPUT_MATERIAL":
        _hn.nodes.remove(n_)
_hb = _hn.nodes.new("ShaderNodeBsdfHairPrincipled")
_hb.parametrization = "MELANIN"
for _k, _v in (("Melanin", 0.55), ("Melanin Redness", 0.05), ("Roughness", 0.4)):
    if _k in _hb.inputs:
        _hb.inputs[_k].default_value = _v
_hn.links.new(_hb.outputs[0], _hn.nodes["Material Output"].inputs["Surface"])
import os
for o_, cnt in (((body, 60000), (head, 18000)) if os.environ.get("CAT_FUR") else ()):
    try:
        o_.data.materials.append(M_HAIR)
        mod = o_.modifiers.new("fur", "PARTICLE_SYSTEM")
        ps = mod.particle_system.settings
        ps.type = "HAIR"
        ps.count = cnt
        ps.hair_length = 0.011
        ps.material = 2
        ps.child_type = "NONE"
        ps.use_advanced_hair = False
        ps.normal_factor = 1.0
        ps.factor_random = 0.3
        ps.brownian_factor = 0.0
        ps.root_radius = 0.0012
        ps.tip_radius = 0.0
        ps.radius_scale = 0.35
        ps.display_step = 3
        ps.render_step = 3
    except Exception as ex:      # noqa: BLE001
        print("fur skipped:", ex)
tail = body

# Prefer the textured sleeping-tabby model if it is present (assets/cat/static_cat.blend, made with Meshy AI).
CAT_ASSET = HERE / "assets" / "cat" / "static_cat.blend"
cat_model = None
if CAT_ASSET.exists():
    for ob in [body] + head_parts:
        bpy.data.objects.remove(ob, do_unlink=True)
    head_parts, eyes = [], []
    with bpy.data.libraries.load(str(CAT_ASSET), link=False) as (src, dst):
        dst.objects = [n for n in src.objects if n == "Mesh_0"]
    cat_model = dst.objects[0]
    cat_model.name = "static_cat"
    link(cat_model)
    k = 0.43 / 1.855                        # about 43 cm nose to tail, curled
    cat_model.scale = (k, k, k)
    cat_model.rotation_euler = (0, 0, 0)
    # centred on the receiver; see below
    face_y = ry - 0.14
    # body underside (~9.3 cm below the model centre) rests on the top; the front paws (model y < -0.11,
    # ~11 cm down) sit past the front edge, so they hang just below the top in front of the dial
    cat_model.location = (rx + CAT_DX, face_y + 0.086, rz + 0.2 + 0.041)     # belly sunk ~5 cm into the top so he reads as lying on it

# ---- world: dark with a little haze ------------------------------------------------------------------------
w = bpy.data.worlds.new("night")
scn.world = w
w.use_nodes = True
w.node_tree.nodes["Background"].inputs["Color"].default_value = (0.004, 0.005, 0.01, 1)
vol = w.node_tree.nodes.new("ShaderNodeVolumePrincipled")
vol.inputs["Density"].default_value = 0.035
vol.inputs["Anisotropy"].default_value = 0.4
w.node_tree.links.new(vol.outputs[0], w.node_tree.nodes["World Output"].inputs["Volume"])

# ---- camera ------------------------------------------------------------------------------------------------
cam = bpy.data.cameras.new("cam")
cam.lens = 30
cam.dof.use_dof = True
cam.dof.aperture_fstop = 2.8
co = link(bpy.data.objects.new("cam", cam))
scn.camera = co
target = Vector((rx - 0.06, ry - 0.15, rz + 0.12))
tgt = link(bpy.data.objects.new("focus", None))
tgt.location = target
cam.dof.focus_object = tgt
trk = co.constraints.new("TRACK_TO")
look = link(bpy.data.objects.new("look", None))
look.location = (-0.05, 0.9, 1.3)
trk.target = look
trk.track_axis = "TRACK_NEGATIVE_Z"
trk.up_axis = "UP_Y"
# slow push-in over the animation range
co.location = (-0.45, -2.25, 1.55)
co.keyframe_insert("location", frame=1)
co.location = (-0.15, -1.75, 1.45)
co.keyframe_insert("location", frame=150)
for fc in co.animation_data.action.fcurves if hasattr(co.animation_data.action, "fcurves") else []:
    for k in fc.keyframe_points:
        k.interpolation = "SINE"
for d, z0 in rain:
    ph = random.uniform(0, 1)
    for f in range(1, 151):
        u = (ph + f / 14.0) % 1.0
        d.location.z = 3.4 - u * 3.4
        d.keyframe_insert("location", index=2, frame=f)
        if u > 0.93:   # wrap without a visible streak across the frame
            d.keyframe_points if False else None
# VU needles flicker with the music
for nd in needles:
    for f in range(1, 151, 3):
        nd.rotation_euler = (0, math.radians(random.uniform(-40, 25)), 0)
        nd.keyframe_insert("rotation_euler", frame=f)

# ---- shot variants -----------------------------------------------------------------------------------------
def emis(m):
    return m.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"]


def kv(sock, f, v):
    sock.default_value = v
    sock.keyframe_insert("default_value", frame=f)


def ke(data, f, v):
    data.energy = v
    data.keyframe_insert("energy", frame=f)


def constant(idb):
    ad = getattr(idb, "animation_data", None)
    a = ad.action if ad else None
    if not a:
        return
    fcs = list(a.fcurves) if hasattr(a, "fcurves") else [fc for L in a.layers for st in L.strips
                                                       for cb in st.channelbags for fc in cb.fcurves]
    for fc in fcs:
        for k in fc.keyframe_points:
            k.interpolation = "CONSTANT"


def set_cam(loc0, loc1, look_at, lens, fstop, focus, frames):
    co.animation_data_clear()
    cam.lens = lens
    cam.dof.aperture_fstop = fstop
    look.location = look_at
    tgt.location = focus
    co.location = loc0
    co.keyframe_insert("location", frame=1)
    co.location = loc1
    co.keyframe_insert("location", frame=frames)


if SHOT == "dial":        # close on the receiver: it warms up, the needle sweeps to 100.4
    set_cam((rx - 0.32, ry - 1.05, rz + 0.34), (rx - 0.24, ry - 0.85, rz + 0.28), (rx + 0.02, ry - 0.15, rz + 0.12),
            50, 2.0, (rx - 0.06, ry - 0.15, rz + 0.12), 123)
    d = emis(M_DIAL)
    kv(d, 1, 0.02); kv(d, 14, 0.15); kv(d, 26, 0.35)
    ke(dl, 1, 0.0); ke(dl, 26, 6)
    for f in range(1, 124):
        u = min(1.0, max(0.0, (f - 8) / 62))
        e_ = 1 - (1 - u) ** 3
        fq = 88.6 + (100.4 - 88.6) * e_ + (0.35 * math.sin(f * 1.7) * max(0, 1 - abs(f - 72) / 12) if f > 60 else 0)
        needle.location.x = dial_x(fq)
        needle.keyframe_insert("location", frame=f)
elif SHOT == "storm":     # lightning, then the power goes: only the dial keeps glowing
    set_cam((0.15, -1.45, 1.5), (0.1, -1.25, 1.48), (0.05, 1.2, 1.35), 30, 4.0, (0.05, 1.0, 1.3), 150)
    flash = bpy.data.lights.new("lightning", "AREA")
    flash.size = 6
    flash.color = (0.75, 0.82, 1.0)
    fo = link(bpy.data.objects.new("lightning", flash))
    fo.location = (0.5, 4.0, 4.0)
    fo.rotation_euler = (math.radians(-130), 0, 0)
    fo.visible_camera = False
    ob = emis(M_OUT)
    for f, v in [(1, 0), (24, 0), (25, 9000), (26, 1500), (27, 0), (31, 6000), (32, 0), (150, 0)]:
        ke(flash, f, v)
    for f, v in [(1, 1.0), (24, 1.0), (25, 30), (26, 8), (27, 1.0), (31, 22), (32, 1.0), (150, 1.0)]:
        kv(ob, f, v)
    off = [(1, 1), (86, 1), (87, 0), (88, 1), (90, 0), (91, 1), (95, 0), (150, 0)]   # flicker, then dark
    bulb, air, vu = emis(M_BULB), emis(M_ONAIR), emis(M_VU)
    for f, on in off:
        ke(sl, f, 160 * on); ke(ol, f, 12 * on)
        kv(bulb, f, 30 * on); kv(air, f, 18 * on); kv(vu, f, 1.4 * on)
    for idb in (flash, sl, ol, M_BULB.node_tree, M_ONAIR.node_tree, M_VU.node_tree, M_OUT.node_tree):
        constant(idb)
elif SHOT == "cat":       # Static wakes: lifts his head, eyes open
    if cat_model:
        set_cam((cx - 0.8, cy - 1.5, cz + 0.07), (cx - 0.7, cy - 1.35, cz + 0.07), (cx + 0.12, cy - 0.05, cz + 0.0),
                50, 2.8, (cx + 0.1, cy - 0.17, cz + 0.05), 84)
        cf = bpy.data.lights.new("cat_side_fill", "AREA")
        cf.energy = 1.2
        cf.size = 0.5
        cf.color = (1.0, 0.75, 0.5)
        cfo = link(bpy.data.objects.new("cat_side_fill", cf))
        cfo.location = (cx + 0.7, cy - 0.6, cz + 0.25)
        cfo.rotation_euler = (math.radians(70), 0, math.radians(50))
        cfo.visible_camera = False
        for f in range(1, 85, 3):          # slow breathing
            b_ = 1 + 0.012 * math.sin(f / 30 * 2 * math.pi / 2.6)
            k0 = cat_model.scale[0]
            cat_model.delta_scale = (1, 1 + 0.5 * (b_ - 1), b_)
            cat_model.keyframe_insert("delta_scale", frame=f)
    else:
        set_cam((cx - 1.0, cy - 1.05, cz + 0.2), (cx - 0.9, cy - 0.95, cz + 0.18), (cx - 0.05, cy, cz + 0.02),
                55, 2.4, (cx - 0.16, cy - 0.03, cz + 0.11), 84)
    fl = bpy.data.lights.new("cat_fill", "AREA")
    fl.energy = 0.8
    fl.size = 0.4
    fl.color = (1.0, 0.8, 0.6)
    fo = link(bpy.data.objects.new("cat_fill", fl))
    fo.location = (cx - 0.5, cy - 0.35, cz + 0.45)
    fo.rotation_euler = (math.radians(55), 0, math.radians(-50))
    fo.visible_camera = False
    for f, r in [(1, 0), (18, 0), (40, -24), (84, -22)]:
        pivot.rotation_euler = (0, math.radians(r), 0)
        pivot.keyframe_insert("rotation_euler", frame=f)
    for f, zz in [(1, 0), (18, 0), (40, 0.018), (84, 0.018)]:
        pivot.location.z = cz + 0.07 + zz
        pivot.keyframe_insert("location", frame=f)
    for ey in eyes:
        for f, sz in [(1, 0.18), (42, 0.18), (50, 1.0), (66, 1.0), (68, 0.15), (71, 1.0), (84, 1.0)]:
            ey.scale = (0.4, 1.5, sz)
            ey.keyframe_insert("scale", frame=f)
    e = emis(M_EYE)
    kv(e, 1, 0.0); kv(e, 42, 0.0); kv(e, 50, 0.3)

# ---- render settings ---------------------------------------------------------------------------------------
scn.render.engine = "CYCLES"
prefs = bpy.context.preferences.addons["cycles"].preferences
prefs.compute_device_type = "OPTIX"
prefs.get_devices()
for d in prefs.devices:
    d.use = d.type == "OPTIX"
scn.cycles.device = "GPU"
scn.cycles.samples = SAMPLES
scn.cycles.use_denoising = True
scn.cycles.volume_step_rate = 4
scn.render.resolution_x, scn.render.resolution_y = 1920, 804
scn.render.fps = 30
scn.view_settings.view_transform = "AgX"
scn.view_settings.look = "AgX - Medium High Contrast"
scn.frame_start, scn.frame_end = START, END
if ANIM:
    Path(ANIM).mkdir(parents=True, exist_ok=True)
    scn.render.filepath = str(Path(ANIM) / "f_")
    scn.render.image_settings.file_format = "PNG"
    bpy.ops.render.render(animation=True)
else:
    scn.frame_set(FRAME)
    Path(OUT).parent.mkdir(parents=True, exist_ok=True)
    scn.render.filepath = OUT
    bpy.ops.render.render(write_still=True)
print("rendered", OUT if not ANIM else ANIM)
