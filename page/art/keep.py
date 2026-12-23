"""The keep: the machine citadel in the middle of the page, modelled here and baked into src/keep.bin.

    blender -b -P art/keep.py          (from page/)

One of each repeated piece is written; the page turns copies of it round the middle. Every vertex carries the
light it can still see (ambient occlusion against the whole assembly), so the metal sits in its own shadow
without a shadow map. Blender is z-up; the file is y-up, the screen angle 90 degrees toward the viewer.
"""
import json
import math
import os
import random
import struct

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "keep.bin")
random.seed(7)


def at(u, v, theta, z):
    """Radial u and sideways v at screen angle theta (degrees), height z, in Blender coordinates."""
    a = math.radians(theta)
    x = u * math.cos(a) - v * math.sin(a)
    y = u * math.sin(a) + v * math.cos(a)
    return Vector((x, -y, z))


def new_object(name, verts, faces, bevel=0.0, segments=2):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(v) for v in verts], [], faces)
    mesh.update()
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    if bevel:
        sharp = [e for e in bm.edges if len(e.link_faces) == 2 and e.calc_face_angle(0) > math.radians(24)]
        bmesh.ops.bevel(bm, geom=sharp, offset=bevel, offset_type="OFFSET", segments=segments, profile=0.55, affect="EDGES", clamp_overlap=True)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def prism(name, bottom, top, z0, z1, theta=0.0, bevel=0.0, segments=2):
    """A solid from a plan (u, v) at z0 to another plan at z1: walls may lean, the corners count the same."""
    n = len(bottom)
    verts = [at(u, v, theta, z0) for u, v in bottom] + [at(u, v, theta, z1) for u, v in top]
    faces = [list(range(n - 1, -1, -1)), list(range(n, 2 * n))]
    faces += [[i, (i + 1) % n, n + (i + 1) % n, n + i] for i in range(n)]
    return new_object(name, verts, faces, bevel, segments)


def ring(name, outer, inner, z0, z1, sides=8, offset=22.5, bevel=0.0, outer_top=None, inner_top=None, span=360.0):
    """An octagonal (or n-sided) band between two radii, its corners at `offset` plus equal steps."""
    ot = outer if outer_top is None else outer_top
    it = inner if inner_top is None else inner_top
    step = span / sides
    closed = span >= 360
    count = sides if closed else sides + 1
    verts = []
    for i in range(count):
        th = offset + i * step
        verts += [at(outer, 0, th, z0), at(inner, 0, th, z0), at(ot, 0, th, z1), at(it, 0, th, z1)]
    faces = []
    for i in range(sides):
        a, b = 4 * i, 4 * ((i + 1) % count)
        faces += [[a, b, b + 2, a + 2], [a + 1, a + 3, b + 3, b + 1], [a + 2, b + 2, b + 3, a + 3], [a, a + 1, b + 1, b]]
    if not closed:
        faces += [[0, 2, 3, 1], [4 * sides, 4 * sides + 1, 4 * sides + 3, 4 * sides + 2]]
    return new_object(name, verts, faces, bevel)


def sphere_point(r, az, el, cz):
    a, e = math.radians(az), math.radians(el)
    return at(r * math.cos(e), 0, az, cz + r * math.sin(e))


def shell(name, r0, r1, el0, el1, half0, half1, theta, cz, bevel=0.0, na=8, ne=12, point=0.0):
    """A leaf of a dome: from radius r0 to r1, elevation el0 to el1, its half-width narrowing from half0 to half1
    degrees; `point` lets the middle of the top edge rise into a tip."""
    def grid(r):
        out = []
        for j in range(ne + 1):
            t = j / ne
            for i in range(na + 1):
                s = i / na * 2 - 1
                el = el0 + (el1 - el0) * t + point * (1 - abs(s)) * t ** 3
                half = half0 + (half1 - half0) * t ** 1.6
                out.append(sphere_point(r, theta + s * half, el, cz))
        return out

    outer, inner = grid(r1), grid(r0)
    m = len(outer)
    verts = outer + inner
    idx = lambda i, j: j * (na + 1) + i
    faces = []
    for j in range(ne):
        for i in range(na):
            q = [idx(i, j), idx(i + 1, j), idx(i + 1, j + 1), idx(i, j + 1)]
            faces.append(q)
            faces.append([k + m for k in reversed(q)])
    edge = ([idx(i, 0) for i in range(na + 1)] + [idx(na, j) for j in range(1, ne + 1)]
            + [idx(i, ne) for i in range(na - 1, -1, -1)] + [idx(0, j) for j in range(ne - 1, 0, -1)])
    for k, a in enumerate(edge):
        b = edge[(k + 1) % len(edge)]
        faces.append([a, b, b + m, a + m])
    return new_object(name, verts, faces, bevel, 1)


def box(name, u0, u1, v0, v1, z0, z1, theta=0.0, bevel=0.0):
    plan = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
    return prism(name, plan, plan, z0, z1, theta, bevel, 1)


def join(name, objs):
    bm = bmesh.new()
    for o in objs:
        bm.from_mesh(o.data)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    for o in objs:
        bpy.data.objects.remove(o)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


bpy.ops.wm.read_factory_settings(use_empty=True)

PARTS = []  # (name, object, instances, step degrees)


def part(name, obj, count=1, step=0.0):
    obj.name = name
    PARTS.append((name, obj, count, step))
    return obj


# ---- machining helpers --------------------------------------------------------------------------------
B = 22.5  # the bastions stand on the octagon's corners; 0 + 45i are its sides


def disc(r, cu, cv=0.0, sides=6, turn=0.0):
    return [(cu + r * math.cos(math.radians(turn + k * 360 / sides)), cv + r * math.sin(math.radians(turn + k * 360 / sides))) for k in range(sides)]


def bolts(name, spots, z, r=0.0085, h=0.006, theta=0.0):
    """Hex bolt heads at (u, v), standing on a face at height z."""
    out = []
    for k, (u, v) in enumerate(spots):
        out.append(prism(f"{name}w{k}", disc(r * 1.35, u, v, 10), disc(r * 1.3, u, v, 10), z - 0.001, z + h * 0.3, theta, 0.0))
        out.append(prism(f"{name}h{k}", disc(r, u, v, 6, 12), disc(r * 0.9, u, v, 6, 12), z, z + h, theta, 0.0014, 1))
    return out


def pipe(name, u0, u1, v, z, r, theta=0.0, sides=8):
    """A round bar lying along the radius."""
    ring_ = [(v + r * math.cos(2 * math.pi * k / sides), z + r * math.sin(2 * math.pi * k / sides)) for k in range(sides)]
    verts = [at(u0, a, theta, b) for a, b in ring_] + [at(u1, a, theta, b) for a, b in ring_]
    faces = [list(range(sides)), list(range(2 * sides - 1, sides - 1, -1))]
    faces += [[i, i + sides, (i + 1) % sides + sides, (i + 1) % sides] for i in range(sides)]
    return new_object(name, verts, faces)


def plate(name, theta, profile, gap, thick, bevel=0.008, na=6, inset=0.0, span=22.5):
    """An armour leaf in polar plan: `profile` is [(radius, top height)], its flanks a constant `gap` from the next."""
    def half(u):
        return span - math.degrees(math.atan((gap / 2 + inset) / u))

    top, low = [], []
    for u, z in profile:
        for i in range(na + 1):
            s = i / na * 2 - 1
            top.append(at(u, 0, theta + s * half(u), z))
            low.append(at(u, 0, theta + s * half(u), z - thick))
    m, n = len(top), len(profile)
    idx = lambda i, j: j * (na + 1) + i
    faces = []
    for j in range(n - 1):
        for i in range(na):
            q = [idx(i, j), idx(i + 1, j), idx(i + 1, j + 1), idx(i, j + 1)]
            faces.append(q)
            faces.append([k + m for k in reversed(q)])
    edge = ([idx(i, 0) for i in range(na + 1)] + [idx(na, j) for j in range(1, n)]
            + [idx(i, n - 1) for i in range(na - 1, -1, -1)] + [idx(0, j) for j in range(n - 2, 0, -1)])
    for k, a in enumerate(edge):
        b = edge[(k + 1) % len(edge)]
        faces.append([a, b, b + m, a + m])
    return new_object(name, top + low, faces, bevel, 2)


def shrink(plan, k, cu=None):
    cu = sum(u for u, _ in plan) / len(plan) if cu is None else cu
    return [(cu + (u - cu) * k, v * k) for u, v in plan]


# ---- the ground it stands on: two steps, a slit of light, and a deck of separate plates ------------------
part("plinth_low", ring("plinth_low", 1.145, 0.2, -0.17, -0.095, bevel=0.022, outer_top=1.118))
part("plinth", ring("plinth", 1.04, 0.2, -0.095, -0.004, bevel=0.018, outer_top=1.0))
part("slit", box("slit", 1.052, 1.062, -0.30, 0.30, -0.094, -0.084, theta=0), 8, 45)
part("studs", join("studs", [box(f"s{i}", 1.064, 1.094, v - 0.008, v + 0.008, -0.097, -0.081, theta=0, bevel=0.003) for i, v in enumerate((-0.385, -0.355, 0.355, 0.385))]), 8, 45)
part("deck", join("deck", [
    plate("d0", 0, [(0.815, 0.014), (0.975, 0.014)], 0.022, 0.02, 0.006, 4),
    plate("d1", 0, [(0.68, 0.022), (0.800, 0.022)], 0.022, 0.028, 0.006, 4),
]), 8, 45)
part("deck_steel", join("deck_steel", bolts("db", [(0.945, -0.33), (0.945, 0.33), (0.84, -0.29), (0.84, 0.29)], 0.014) + bolts("dc", [(0.70, -0.23), (0.70, 0.23)], 0.022)), 8, 45)
part("deck_dark", join("deck_dark", [box(f"gr{k}", 0.86, 0.945, v - 0.008, v + 0.008, 0.012, 0.0185, 0, 0.002) for k, v in enumerate((-0.11, -0.07, -0.03, 0.01, 0.05, 0.09))]), 8, 45)

# ---- eight bastions: a gunmetal body, two heavy leaves of armour over it with a gap between -----------------
body = [(0.655, -0.118), (0.86, -0.168), (1.085, 0), (0.86, 0.168), (0.655, 0.118)]
part("bastion_body", prism("bastion_body", body, shrink(body, 0.93), -0.004, 0.088, B, 0.012), 8, 45)
inner = [(0.668, -0.104), (0.792, -0.134), (0.792, 0.134), (0.668, 0.104)]
outer = [(0.818, -0.142), (0.875, -0.150), (1.062, 0), (0.875, 0.150), (0.818, 0.142)]
part("bastion", join("bastion", [
    prism("a0", inner, shrink(inner, 0.86), 0.100, 0.176, B, 0.022, 3),
    prism("a1", outer, [(0.828, -0.112), (0.868, -0.116), (1.0, 0), (0.868, 0.116), (0.828, 0.112)], 0.100, 0.158, B, 0.024, 3),
]), 8, 45)
part("bastion_gold", join("bastion_gold", [
    pipe("p0", 0.785, 0.825, -0.075, 0.128, 0.013, B), pipe("p1", 0.785, 0.825, 0.075, 0.128, 0.013, B),
    prism("nose", [(0.985, -0.020), (1.028, 0), (0.985, 0.020), (0.975, 0)], [(0.978, -0.012), (1.004, 0), (0.978, 0.012), (0.972, 0)], 0.128, 0.164, B, 0.003),
]), 8, 45)
part("bastion_steel", join("bastion_steel", bolts("bb", [(0.688, -0.060), (0.688, 0.060), (0.842, -0.090), (0.842, 0.090)], 0.170, theta=B)
                           + [pipe("p2", 0.770, 0.840, -0.075, 0.128, 0.0062, B), pipe("p3", 0.770, 0.840, 0.075, 0.128, 0.0062, B)]), 8, 45)
part("bastion_lamp", join("bastion_lamp", [box("l0", 0.862, 0.945, -0.006, 0.006, 0.155, 0.1615, B)]), 8, 45)


def side_vents():
    out = []
    for sign in (-1, 1):
        p, q = Vector((0.86, sign * 0.166)), Vector((1.07, sign * 0.012))
        d = (q - p).normalized()
        n = Vector((-d.y, d.x)) * (-sign)
        if n.dot(Vector((0.3, sign))) < 0:
            n = -n
        for k in range(6):
            c = p.lerp(q, 0.14 + k * 0.11)
            a, b = c - d * 0.009, c + d * 0.009
            lo = [a - n * 0.008, b - n * 0.008, b + n * 0.006, a + n * 0.006]
            hi = [v - n * 0.006 for v in lo]
            out.append(prism(f"v{sign}{k}", [(v.x, v.y) for v in lo], [(v.x, v.y) for v in hi], 0.016, 0.068, B, 0.002, 1))
    return join("vents", out)


part("bastion_vents", side_vents(), 8, 45)

# ---- eight curtains between them: windows, and the conduits that feed the housing ---------------------------
part("curtain", prism("curtain", [(0.64, -0.135), (0.805, -0.150), (0.805, 0.150), (0.64, 0.135)],
                      [(0.64, -0.118), (0.765, -0.130), (0.765, 0.130), (0.64, 0.118)], 0.02, 0.088, 0, 0.012), 8, 45)
part("curtain_cap", join("curtain_cap", [
    prism("cc", [(0.675, -0.074), (0.752, -0.086), (0.752, 0.086), (0.675, 0.074)], [(0.682, -0.064), (0.745, -0.074), (0.745, 0.074), (0.682, 0.064)], 0.092, 0.122, 0, 0.012, 3),
]), 8, 45)
part("conduit", join("conduit", [pipe(f"co{k}", 0.62, 0.79, v, 0.100, 0.0105) for k, v in enumerate((-0.108, 0.108))]
                     + [box(f"cl{k}", u, u + 0.018, v - 0.017, v + 0.017, 0.084, 0.116, 0, 0.003) for k, (u, v) in enumerate(((0.675, -0.108), (0.745, -0.108), (0.675, 0.108), (0.745, 0.108)))]), 8, 45)
part("curtain_gold", box("cg", 0.758, 0.768, -0.075, 0.075, 0.088, 0.098, 0, 0.002), 8, 45)
part("windows", join("windows", [
    prism(f"w{k}", [(0.801, v - 0.006), (0.8085, v - 0.006), (0.8085, v + 0.006), (0.801, v + 0.006)],
          [(0.775, v - 0.006), (0.7825, v - 0.006), (0.7825, v + 0.006), (0.775, v + 0.006)], 0.032, 0.072, 0, 0.0)
    for k, v in enumerate((-0.090, -0.060, -0.030, 0.0, 0.030, 0.060, 0.090))
]), 8, 45)

# ---- eight masts, one on each side: the towers that make it a citadel, a lit slot up each face ----------------
def square(u0, u1, half):
    return [(u0, -half), (u1, -half), (u1, half), (u0, half)]


# a shaft, over it a wider glazed cab under a flat cap: a control tower, eight times
part("mast", join("mast", [
    prism("m0", square(0.680, 0.782, 0.052), square(0.704, 0.752, 0.028), 0.09, 0.392, 0, 0.010),
    prism("m1", square(0.704, 0.752, 0.028), square(0.688, 0.770, 0.045), 0.392, 0.415, 0, 0.004),
    prism("m2", square(0.690, 0.766, 0.040), square(0.690, 0.766, 0.040), 0.415, 0.450, 0, 0.004),
    prism("m3", square(0.684, 0.772, 0.047), square(0.700, 0.756, 0.032), 0.450, 0.470, 0, 0.005),
    box("m4", 0.724, 0.732, -0.004, 0.004, 0.470, 0.525, 0, 0.0015),
]), 8, 45)
part("mast_gold", join("mast_gold", [box("mg", 0.695, 0.764, -0.038, 0.038, 0.381, 0.390, 0, 0.002), box("mh", 0.683, 0.774, -0.0485, 0.0485, 0.4485, 0.4535, 0, 0.001)]), 8, 45)
part("mast_lamp", join("mast_lamp", [
    prism("ml", square(0.7735, 0.783, 0.0065), square(0.7475, 0.757, 0.0065), 0.15, 0.352, 0, 0.0),
    box("mw", 0.6885, 0.7675, -0.0415, 0.0415, 0.4245, 0.4405, 0, 0.0),
    box("mt", 0.7235, 0.7325, -0.0055, 0.0055, 0.525, 0.536, 0, 0.001),
]), 8, 45)

# ---- the housing: a heavy ring the armour leaves ride on, finned where they meet ----------------------------
part("drum", ring("drum", 0.655, 0.515, -0.002, 0.175, bevel=0.018, outer_top=0.615))
part("drum_gold", ring("drum_gold", 0.612, 0.598, 0.170, 0.183, bevel=0.003))
part("fins", join("fins", [
    prism(f"f{k}", [(0.60, v - 0.0065), (0.688, v - 0.0065), (0.688, v + 0.0065), (0.60, v + 0.0065)],
          [(0.60, v - 0.0065), (0.636, v - 0.0065), (0.636, v + 0.0065), (0.60, v + 0.0065)], 0.05, 0.196, 0, 0.002, 1)
    for k, v in enumerate((-0.060, -0.036, -0.012, 0.012, 0.036, 0.060))
]), 8, 45)

# ---- eight armour leaves round the core: they ride out and up when a voice speaks ---------------------------
LEAF = [(0.362, 0.318), (0.385, 0.336), (0.46, 0.334), (0.528, 0.308)]
LIP = [(0.548, 0.292), (0.585, 0.268), (0.645, 0.214)]
part("petal", plate("petal", B, LEAF, 0.030, 0.052, 0.013, 6), 8, 45)
part("petal_plate", plate("petal_plate", B, LIP, 0.030, 0.046, 0.011, 6), 8, 45)
part("petal_rise", plate("petal_rise", B, [(0.405, 0.350), (0.47, 0.349), (0.505, 0.335)], 0.030, 0.022, 0.008, 4, inset=0.050), 8, 45)
part("petal_gold", join("petal_gold", [
    plate("g0", B, [(0.364, 0.3235), (0.376, 0.3365)], 0.030, 0.012, 0.0025, 6, inset=0.012),
]), 8, 45)
part("petal_steel", join("petal_steel",
     bolts("pa", [(0.402, -0.118), (0.402, 0.118), (0.500, -0.160), (0.500, 0.160)], 0.3335, 0.0082, theta=B)
     + [pipe(f"pp{k}", 0.522, 0.556, v, 0.270, 0.012, B) for k, v in enumerate((-0.10, 0.10))]), 8, 45)

# ---- the core: the reason the thing exists ------------------------------------------------------------------
# a seat for it, a ring of light under the armour, sixteen wound coils over a white floor, a hot ring, a jewel
part("underfloor", ring("underfloor", 0.515, 0.34, 0.0, 0.06, sides=32, offset=0, bevel=0.0))
part("under_glow", ring("under_glow", 0.505, 0.40, 0.058, 0.068, sides=32, offset=0))
part("under_ribs", join("under_ribs", [box(f"ur{k}", 0.385, 0.515, v - 0.011, v + 0.011, 0.06, 0.150, 0, 0.004) for k, v in enumerate((-0.074, 0.074))]), 8, 45)
part("core_ring", ring("core_ring", 0.362, 0.306, 0.04, 0.300, sides=32, offset=0, bevel=0.011, outer_top=0.352))
part("core_lip", ring("core_lip", 0.338, 0.322, 0.296, 0.312, sides=32, offset=0, bevel=0.003))
part("core_steel", join("core_steel", bolts("cr", [(0.345, 0)], 0.300, 0.0072, 0.006)), 24, 15)
part("core_floor", ring("core_floor", 0.308, 0.12, 0.10, 0.118, sides=32, offset=0))
part("coil_former", prism("coil_former", [(0.208, -0.0235), (0.298, -0.0345), (0.298, 0.0345), (0.208, 0.0235)],
                          [(0.208, -0.019), (0.298, -0.029), (0.298, 0.029), (0.208, 0.019)], 0.118, 0.188, 0, 0.005), 16, 22.5)
part("coil_wire", join("coil_wire", [
    box(f"cw{k}", u, u + 0.0095, -(0.021 + (u - 0.208) * 0.122), 0.021 + (u - 0.208) * 0.122, 0.128, 0.205, 0, 0.0035)
    for k, u in enumerate((0.214, 0.230, 0.246, 0.262, 0.278))
]), 16, 22.5)
part("spoke", join("spoke", [box("sp", 0.150, 0.330, -0.0095, 0.0095, 0.214, 0.232, 0, 0.004), box("sq", 0.296, 0.330, -0.019, 0.019, 0.22, 0.318, 0, 0.005)]), 8, 45)
part("spoke_gold", box("sg", 0.300, 0.326, -0.008, 0.008, 0.317, 0.326, 0, 0.002), 8, 45)
part("seat_out", ring("seat_out", 0.204, 0.180, 0.11, 0.224, sides=8, bevel=0.006))
part("hot_ring", ring("hot_ring", 0.180, 0.148, 0.18, 0.214, sides=8))
part("seat_in", ring("seat_in", 0.150, 0.130, 0.17, 0.236, sides=8, bevel=0.005))


def jewel():
    rings = [(0.130, 0.218, 22.5), (0.096, 0.258, 45.0), (0.052, 0.282, 22.5)]
    verts = []
    for r, z, off in rings:
        verts += [at(r, 0, off + k * 45, z) for k in range(8)]
    verts.append(at(0, 0, 0, 0.292))
    faces = []
    for j in range(2):
        a, b = 8 * j, 8 * (j + 1)
        lead = rings[j][2] < rings[j + 1][2]
        for k in range(8):
            n = (k + 1) % 8
            if lead:
                faces += [[a + k, a + n, b + k], [a + n, b + n, b + k]]
            else:
                p = (k - 1) % 8
                faces += [[a + k, a + n, b + k], [a + k, b + k, b + p]]
    top = 24
    faces += [[16 + k, 16 + (k + 1) % 8, top] for k in range(8)]
    return new_object("jewel", verts, faces)


part("jewel", jewel())

# ---- the dial at its foot: twenty-four pieces, lit as far as the voice's memory is full ------------------------
part("crown", ring("crown", 1.300, 1.262, -0.171, -0.156, sides=4, offset=1.6, span=11.8, bevel=0.003), 24, 15)


# ---- instances, so that each piece is shadowed by all the others --------------------------------------
def turned(obj, deg):
    copy = obj.copy()
    copy.data = obj.data
    copy.rotation_euler = (0, 0, math.radians(-deg))
    bpy.context.scene.collection.objects.link(copy)
    return copy


def triangles(obj, deg):
    a = math.radians(-deg)
    c, s = math.cos(a), math.sin(a)
    verts = [Vector((v.co.x * c - v.co.y * s, v.co.x * s + v.co.y * c, v.co.z)) for v in obj.data.vertices]
    obj.data.calc_loop_triangles()
    return verts, [tuple(t.vertices) for t in obj.data.loop_triangles]


def bvh_of(skip):
    verts, faces = [], []
    for name, obj, count, step in PARTS:
        if any(name.startswith(s) for s in skip):
            continue
        for i in range(count):
            v, f = triangles(obj, i * step)
            base = len(verts)
            verts += v
            faces += [tuple(base + k for k in t) for t in f]
    return BVHTree.FromPolygons(verts, faces)


NOT_AO = ["crown", "slit", "windows", "mast_lamp", "bastion_lamp", "under_glow", "core_floor", "hot_ring", "jewel"]
ALL = bvh_of(NOT_AO)
INSIDE = bvh_of(NOT_AO + ["petal"])  # what lies under the leaves is seen when they ride out


def hemisphere(n):
    out = []
    golden = math.pi * (3 - math.sqrt(5))
    for i in range(n):
        r = math.sqrt((i + 0.5) / n)
        a = i * golden
        out.append((r * math.cos(a), r * math.sin(a), math.sqrt(max(0, 1 - r * r))))
    return out


RAYS = hemisphere(40)
REACH = 0.30


def occlusion(tree, p, n):
    t = n.orthogonal().normalized()
    b = n.cross(t)
    origin = p + n * 0.004
    lost = 0.0
    for x, y, z in RAYS:
        d = t * x + b * y + n * z
        hit = tree.ray_cast(origin, d, REACH)
        if hit[0] is not None:
            lost += 1 - (hit[3] / REACH) * 0.75
    return max(0.0, 1 - lost / len(RAYS))


def baked(name, obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    weight = bm.faces.layers.float.new("weight")
    bm.faces.ensure_lookup_table()
    for f in bm.faces:
        f[weight] = f.calc_area()
    bmesh.ops.triangulate(bm, faces=bm.faces)
    longest = 0.055 if name not in ("plinth_low", "crown", "slit") else 0.12
    for _ in range(4):
        long = [e for e in bm.edges if e.calc_length() > longest]
        if not long:
            break
        bmesh.ops.subdivide_edges(bm, edges=long, cuts=1)
        bmesh.ops.triangulate(bm, faces=bm.faces)
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()
    tree = INSIDE if name.startswith("under") else ALL
    keen = 0.999 if name == "jewel" else 0.62  # the jewel keeps its facets
    seen = {}
    pos, nor, ao, idx = [], [], [], []
    cache = {}
    for f in bm.faces:
        fn = f.normal
        for loop in f.loops:
            v = loop.vert
            total = Vector((0, 0, 0))
            for g in v.link_faces:
                if g.normal.dot(fn) > keen:
                    total += g.normal * g[weight]
            n = total.normalized() if total.length > 1e-12 else fn.copy()
            key = (v.index, round(n.x, 2), round(n.y, 2), round(n.z, 2))
            if key not in seen:
                seen[key] = len(pos)
                pos.append(v.co.copy())
                nor.append(n)
                akey = (v.index, round(fn.x, 1), round(fn.y, 1), round(fn.z, 1))
                if akey not in cache:
                    cache[akey] = occlusion(tree, v.co, n)
                ao.append(cache[akey])
            idx.append(seen[key])
    bm.free()
    return pos, nor, ao, idx


header, blob = [], bytearray()


def put(data):
    while len(blob) % 4:
        blob.append(0)
    start = len(blob)
    blob.extend(data)
    return start


total_v = total_t = 0
for name, obj, count, step in PARTS:
    pos, nor, ao, idx = baked(name, obj)
    assert len(pos) < 65536, name
    scale = max(max(abs(p.x), abs(p.y), abs(p.z)) for p in pos)
    q = lambda v: max(-32767, min(32767, round(v / scale * 32767)))
    b = lambda v: max(-127, min(127, round(v * 127)))
    entry = {"name": name, "count": count, "step": step, "scale": scale, "nv": len(pos), "ni": len(idx)}
    entry["pos"] = put(struct.pack(f"<{len(pos) * 3}h", *[c for p in pos for c in (q(p.x), q(p.z), q(-p.y))]))
    entry["nor"] = put(struct.pack(f"<{len(nor) * 3}b", *[c for n in nor for c in (b(n.x), b(n.z), b(-n.y))]))
    entry["ao"] = put(struct.pack(f"<{len(ao)}B", *[round(a * 255) for a in ao]))
    entry["idx"] = put(struct.pack(f"<{len(idx)}H", *idx))
    header.append(entry)
    total_v += len(pos) * count
    total_t += len(idx) // 3 * count

head = json.dumps(header, separators=(",", ":")).encode()
while (4 + len(head)) % 4:
    head += b" "
with open(OUT, "wb") as f:
    f.write(struct.pack("<I", len(head)))
    f.write(head)
    f.write(blob)
print(f"KEEP {os.path.getsize(OUT)} bytes, {total_t} triangles drawn, {total_v} vertices drawn, {len(header)} pieces")
