"""Shared Blender helpers for the Last Hope Radio trailer scenes (all geometry is built from code)."""
import math
import random
import sys
from pathlib import Path

import bpy

HERE = Path(__file__).resolve().parent
TEX = HERE / "tex"


def args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []

    def arg(name, default=None, cast=str):
        return cast(argv[argv.index(name) + 1]) if name in argv else default
    return arg


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scn = bpy.context.scene
    col = bpy.data.collections.new("Scene")
    scn.collection.children.link(col)
    return scn, col


_COL = None


def use(col):
    global _COL
    _COL = col


def move(o):
    for c in list(o.users_collection):
        c.objects.unlink(o)
    _COL.objects.link(o)
    return o


def link(o):
    _COL.objects.link(o)
    return o


def mat(name, color=(0.5, 0.5, 0.5), rough=0.5, metal=0.0, emit=None, strength=0.0, tex=None, sheen=0.0,
        transmission=0.0, ior=1.45, bump=None, coat=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    if sheen:
        b.inputs["Sheen Weight"].default_value = sheen
    if coat:
        b.inputs["Coat Weight"].default_value = coat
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
    if bump:   # (scale, strength[, z-stretch])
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


def emission_strength(m):
    return m.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"]


def wood(name, base=(0.23, 0.12, 0.05)):
    m = mat(name, base, rough=0.45)
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    w = nt.nodes.new("ShaderNodeTexWave")
    w.inputs["Scale"].default_value = 3.0
    w.inputs["Distortion"].default_value = 6.0
    r = nt.nodes.new("ShaderNodeValToRGB")
    r.color_ramp.elements[0].color = (*[c * 0.6 for c in base], 1)
    r.color_ramp.elements[1].color = (*[min(1, c * 1.5) for c in base], 1)
    nt.links.new(w.outputs["Fac"], r.inputs["Fac"])
    nt.links.new(r.outputs["Color"], b.inputs["Base Color"])
    return m


def wet_ground(name, color=(0.03, 0.03, 0.035)):
    """Dark asphalt with glossy puddles (noise-driven roughness)."""
    m = mat(name, color, rough=0.5, bump=(60, 0.15))
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    n = nt.nodes.new("ShaderNodeTexNoise")
    n.inputs["Scale"].default_value = 1.2
    r = nt.nodes.new("ShaderNodeValToRGB")
    r.color_ramp.elements[0].position = 0.45
    r.color_ramp.elements[0].color = (0.04, 0.04, 0.04, 1)
    r.color_ramp.elements[1].position = 0.55
    r.color_ramp.elements[1].color = (0.6, 0.6, 0.6, 1)
    nt.links.new(n.outputs["Fac"], r.inputs["Fac"])
    nt.links.new(r.outputs["Color"], b.inputs["Roughness"])
    return m


def _obj(name, m):
    o = bpy.context.active_object
    o.name = name
    if m:
        o.data.materials.append(m)
    return move(o)


def box(name, size, loc, m, rot=(0, 0, 0), bevel=0.004):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc, rotation=rot)
    o = bpy.context.active_object
    o.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if bevel:
        mod = o.modifiers.new("bev", "BEVEL")
        mod.width = bevel
        mod.segments = 2
    return _obj(name, m)


def cyl(name, r, h, loc, m, rot=(0, 0, 0), verts=32):
    bpy.ops.mesh.primitive_cylinder_add(radius=r, depth=h, location=loc, rotation=rot, vertices=verts)
    bpy.ops.object.shade_smooth()
    return _obj(name, m)


def sphere(name, r, loc, m, scale=(1, 1, 1), rot=(0, 0, 0), seg=32):
    bpy.ops.mesh.primitive_uv_sphere_add(radius=r, location=loc, rotation=rot, segments=seg, ring_count=seg // 2)
    o = bpy.context.active_object
    o.scale = scale
    bpy.ops.object.shade_smooth()
    return _obj(name, m)


def plane(name, size, loc, m, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_plane_add(size=1, location=loc, rotation=rot)
    o = bpy.context.active_object
    o.scale = (size[0], size[1], 1)
    return _obj(name, m)


def torus(name, R, r, loc, m, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_torus_add(major_radius=R, minor_radius=r, location=loc, rotation=rot)
    bpy.ops.object.shade_smooth()
    return _obj(name, m)


def light(name, kind, loc, energy, color=(1, 1, 1), rot=(0, 0, 0), size=None, spot=None, camera=True):
    L = bpy.data.lights.new(name, kind)
    L.energy = energy
    L.color = color
    if size is not None:
        if kind == "AREA":
            L.size = size
        else:
            L.shadow_soft_size = size
    if spot:
        L.spot_size, L.spot_blend = spot
    o = link(bpy.data.objects.new(name, L))
    o.location = loc
    o.rotation_euler = rot
    if not camera:
        o.visible_camera = False
        o.visible_glossy = False
        o.visible_transmission = False
    return o


def key(obj_or_input, path, frame, value=None, interp=None):
    """Keyframe a property; works for objects (path='location' etc.) and node sockets (path='default_value')."""
    if value is not None:
        cur = getattr(obj_or_input, path)
        if hasattr(cur, "__len__") and not isinstance(value, (tuple, list)):
            raise ValueError("vector property needs a tuple")
        setattr(obj_or_input, path, value)
    obj_or_input.keyframe_insert(path, frame=frame)


def rain(n, xr, yr, zr, m, frames, speed=14.0, length=(0.07, 0.14), seed=5):
    """Falling rain streaks: thin emissive sticks that drop and wrap."""
    rng = random.Random(seed)
    for i in range(n):
        x, y = rng.uniform(*xr), rng.uniform(*yr)
        d = box(f"rain{i}", (0.0018, 0.0018, rng.uniform(*length)), (x, y, zr[1]), m, bevel=0)
        ph = rng.uniform(0, 1)
        prev = None
        for f in range(1, frames + 1):
            u = (ph + f / speed) % 1.0
            if prev is not None and u < prev:      # wrapped: hold invisible at the top for this frame
                pass
            d.location.z = zr[1] - u * (zr[1] - zr[0])
            d.keyframe_insert("location", index=2, frame=f)
            prev = u
        if d.animation_data and d.animation_data.action:
            for fc in iter_fcurves(d):
                for k in fc.keyframe_points:
                    k.interpolation = "LINEAR"


def iter_fcurves(o):
    a = o.animation_data.action if o.animation_data else None
    if not a:
        return []
    if hasattr(a, "fcurves"):
        return list(a.fcurves)
    out = []      # Blender 5 layered actions
    for layer in getattr(a, "layers", []):
        for strip in layer.strips:
            for cb in strip.channelbags:
                out += list(cb.fcurves)
    return out


def smooth_keys(o, kind="SINE"):
    for fc in iter_fcurves(o):
        for k in fc.keyframe_points:
            k.interpolation = kind


def world(scn, color=(0.004, 0.005, 0.01), haze=0.03):
    w = bpy.data.worlds.new("night")
    scn.world = w
    w.use_nodes = True
    w.node_tree.nodes["Background"].inputs["Color"].default_value = (*color, 1)
    if haze:
        vol = w.node_tree.nodes.new("ShaderNodeVolumePrincipled")
        vol.inputs["Density"].default_value = haze
        vol.inputs["Anisotropy"].default_value = 0.4
        w.node_tree.links.new(vol.outputs[0], w.node_tree.nodes["World Output"].inputs["Volume"])


def camera(loc, look_at, lens=35, fstop=2.8, focus=None):
    cam = bpy.data.cameras.new("cam")
    cam.lens = lens
    co = link(bpy.data.objects.new("cam", cam))
    bpy.context.scene.camera = co
    look = link(bpy.data.objects.new("look", None))
    look.location = look_at
    t = co.constraints.new("TRACK_TO")
    t.target = look
    t.track_axis = "TRACK_NEGATIVE_Z"
    t.up_axis = "UP_Y"
    co.location = loc
    if fstop:
        cam.dof.use_dof = True
        cam.dof.aperture_fstop = fstop
        f = link(bpy.data.objects.new("focus", None))
        f.location = focus or look_at
        cam.dof.focus_object = f
    return co, look


def render(scn, samples, out=None, anim=None, start=1, end=1, frame=1):
    scn.render.engine = "CYCLES"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    prefs.compute_device_type = "OPTIX"
    prefs.get_devices()
    for d in prefs.devices:
        d.use = d.type == "OPTIX"
    scn.cycles.device = "GPU"
    scn.cycles.samples = samples
    scn.cycles.use_denoising = True
    scn.cycles.volume_step_rate = 4
    scn.cycles.transparent_max_bounces = 128
    scn.cycles.max_bounces = 16
    scn.render.resolution_x, scn.render.resolution_y = 1920, 804
    scn.render.fps = 30
    scn.view_settings.view_transform = "AgX"
    scn.view_settings.look = "AgX - Medium High Contrast"
    scn.frame_start, scn.frame_end = start, end
    if anim:
        Path(anim).mkdir(parents=True, exist_ok=True)
        scn.render.filepath = str(Path(anim) / "f_")
        scn.render.image_settings.file_format = "PNG"
        bpy.ops.render.render(animation=True)
    else:
        scn.frame_set(frame)
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        scn.render.filepath = str(out)
        bpy.ops.render.render(write_still=True)
    print("rendered", anim or out)
