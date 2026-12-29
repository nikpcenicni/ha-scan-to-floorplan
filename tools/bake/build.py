"""Turns a scene into Blender geometry.

Scene space is Y-up (ARKit, glTF); Blender is Z-up, so (x, y, z) becomes (x, -z, y).
Rotation about the up axis has the same sign in both.
"""
import math

import bpy
from mathutils import Euler, Vector


def to_blender(p):
    return Vector((p[0], -p[2], p[1]))


def srgb_to_linear(hex_color):
    channels = [int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    return [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]


# --- materials -------------------------------------------------------------


def _mix_color(nodes, links, factor, dark, light):
    mix = nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.inputs[6].default_value = (*dark, 1)
    mix.inputs[7].default_value = (*light, 1)
    links.new(factor, mix.inputs[0])
    return mix.outputs[2]


def make_material(name, spec):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    base = srgb_to_linear(spec["color"])
    bsdf.inputs["Base Color"].default_value = (*base, 1)
    bsdf.inputs["Roughness"].default_value = spec.get("roughness", 0.6)
    bsdf.inputs["Metallic"].default_value = spec.get("metallic", 0)
    pattern = spec.get("pattern", "plain")
    if pattern == "plain":
        return mat

    shade = lambda k: [min(1, c * k) for c in base]
    coords = nodes.new("ShaderNodeTexCoord").outputs["Object"]

    if pattern in ("planks", "tiles"):
        brick = nodes.new("ShaderNodeTexBrick")
        links.new(coords, brick.inputs["Vector"])
        planks = pattern == "planks"
        settings = {
            "Scale": 1,
            "Brick Width": 1.5 if planks else 0.6,
            "Row Height": 0.16 if planks else 0.6,
            "Mortar Size": 0.0025 if planks else 0.006,
            "Mortar Smooth": 0.1,
            "Bias": 0,
        }
        for key, value in settings.items():
            brick.inputs[key].default_value = value
        brick.offset = 0.37 if planks else 0
        brick.inputs["Color1"].default_value = (*shade(0.72 if planks else 0.92), 1)
        brick.inputs["Color2"].default_value = (*shade(1.2 if planks else 1.06), 1)
        brick.inputs["Mortar"].default_value = (*shade(0.3 if planks else 0.55), 1)
        color = brick.outputs["Color"]
        if planks:
            color = _multiply(nodes, links, color, _grain(nodes, links, coords, 0.72))
        links.new(color, bsdf.inputs["Base Color"])
    elif pattern == "wood":
        grain = _grain(nodes, links, coords, 0.6)
        rgb = nodes.new("ShaderNodeRGB")
        rgb.outputs[0].default_value = (*shade(1.15), 1)
        links.new(_multiply(nodes, links, rgb.outputs[0], grain), bsdf.inputs["Base Color"])
    elif pattern == "fabric":
        noise = nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 90
        noise.inputs["Detail"].default_value = 3
        links.new(coords, noise.inputs["Vector"])
        links.new(_mix_color(nodes, links, noise.outputs[0], shade(0.7), shade(1.25)), bsdf.inputs["Base Color"])
    return mat


def _grain(nodes, links, coords, darkest):
    """Streaks along X."""
    mapping = nodes.new("ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = (1.2, 22, 22)
    links.new(coords, mapping.inputs["Vector"])
    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 1.6
    noise.inputs["Detail"].default_value = 5
    links.new(mapping.outputs[0], noise.inputs["Vector"])
    return _mix_color(nodes, links, noise.outputs[0], [darkest] * 3, [1.15] * 3)


def _multiply(nodes, links, a, b):
    mix = nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.inputs[0].default_value = 1
    links.new(a, mix.inputs[6])
    links.new(b, mix.inputs[7])
    return mix.outputs[2]


def make_emission(name, color=(1, 1, 1), strength=0.0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    nodes.clear()
    emission = nodes.new("ShaderNodeEmission")
    emission.inputs["Color"].default_value = (*color, 1)
    emission.inputs["Strength"].default_value = strength
    links.new(emission.outputs[0], nodes.new("ShaderNodeOutputMaterial").inputs[0])
    return mat


def set_emission(mat, strength, color=None):
    node = next(n for n in mat.node_tree.nodes if n.type == "EMISSION")
    node.inputs["Strength"].default_value = strength
    if color:
        node.inputs["Color"].default_value = (*color, 1)


# --- shapes ----------------------------------------------------------------


def camera_only(obj):
    """Seen by the camera, but takes no part in lighting."""
    for ray in ("diffuse", "glossy", "transmission", "volume_scatter", "shadow"):
        setattr(obj, f"visible_{ray}", False)


class Parts:
    """Places shapes in the local frame of an object standing at `origin`."""

    # Rounded edges narrower than a texture pixel can't be baked, so 3D models leave them out.
    min_bevel = 0.0

    def __init__(self, name, origin=(0, 0, 0), yaw=0.0):
        self.name, self.origin, self.yaw = name, Vector(origin), math.radians(yaw)

    def world(self, p):
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        return self.origin + Vector((p[0] * c + p[2] * s, p[1], -p[0] * s + p[2] * c))

    def _finish(self, obj, center, mat, bevel, segments, tilt=0.0):
        obj.name = self.name
        obj.location = to_blender(self.world(center))
        obj.rotation_euler = Euler((tilt, 0, self.yaw), "XYZ")
        obj.data.materials.append(mat)
        if bevel > self.min_bevel:
            mod = obj.modifiers.new("bevel", "BEVEL")
            mod.width, mod.segments = bevel, segments
            mod.limit_method = "ANGLE"
            for poly in obj.data.polygons:
                poly.use_smooth = True
            mod.harden_normals = True
        return obj

    def box(self, center, size, mat, bevel=0.006, segments=2, tilt=0.0):
        """`tilt` in degrees leans the top backwards."""
        x, y, z = (s / 2 for s in size)
        verts = [(sx * x, sy * z, sz * y) for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]
        faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
        mesh = bpy.data.meshes.new(self.name)
        mesh.from_pydata(verts, [], faces)
        obj = bpy.data.objects.new(self.name, mesh)
        bpy.context.collection.objects.link(obj)
        bevel = min(bevel, min(size) * 0.45)
        return self._finish(obj, center, mat, bevel, segments, math.radians(-tilt))

    def cylinder(self, center, radius, height, mat, top_radius=None, open_ends=False, bevel=0.0, sides=48):
        bpy.ops.mesh.primitive_cone_add(
            vertices=sides,
            radius1=radius,
            radius2=radius if top_radius is None else top_radius,
            depth=height,
            end_fill_type="NOTHING" if open_ends else "NGON",
        )
        obj = bpy.context.object
        for poly in obj.data.polygons:
            poly.use_smooth = len(poly.vertices) == 4
        return self._finish(obj, center, mat, bevel, 3)

    def ball(self, center, radii, mat, segments=32):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=segments, ring_count=segments // 2, radius=1)
        obj = bpy.context.object
        obj.scale = (radii[0], radii[2], radii[1])
        for poly in obj.data.polygons:
            poly.use_smooth = True
        return self._finish(obj, center, mat, 0, 0)


# --- furniture: generic models, scaled to the scanned size -----------------


def _sofa(p, size, mat, accent, seats=None, cushions=True):
    w, h, d = size
    arm = min(0.2, w * 0.17)
    seat_h = h * 0.52
    seats = seats or max(1, round((w - 2 * arm) / 0.75))
    p.box((0, seat_h * 0.38, 0), (w - 0.02, seat_h * 0.5, d - 0.04), mat, 0.03, 4)
    for side in (-1, 1):
        p.box((side * (w - arm) / 2, h * 0.4, 0), (arm, h * 0.62, d), mat, 0.05, 5)
    p.box((0, h * 0.52, -d / 2 + 0.1), (w - 2 * arm + 0.02, h * 0.92, 0.2), mat, 0.05, 5)
    seat_w = (w - 2 * arm) / seats
    for i in range(seats):
        x = -w / 2 + arm + seat_w * (i + 0.5)
        p.box((x, seat_h * 0.8, 0.09), (seat_w - 0.012, 0.17, d - 0.24), mat, 0.05, 5)
        p.box((x, h * 0.74, -d / 2 + 0.27), (seat_w - 0.02, h * 0.48, 0.17), mat, 0.07, 6, tilt=12)
    if cushions:
        for x in (-w / 2 + arm + 0.24, w / 2 - arm - 0.24):
            p.box((x, seat_h + 0.25, -d / 2 + 0.44), (0.42, 0.4, 0.13), accent, 0.06, 6, tilt=22)
    for sx in (-1, 1):
        for sz in (-1, 1):
            p.cylinder((sx * (w / 2 - 0.1), 0.03, sz * (d / 2 - 0.1)), 0.022, 0.06, accent)


def _table(p, size, mat, accent):
    w, h, d = size
    p.box((0, h - 0.02, 0), (w, 0.04, d), mat, 0.012, 3)
    for sx in (-1, 1):
        for sz in (-1, 1):
            p.box((sx * (w / 2 - 0.07), (h - 0.04) / 2, sz * (d / 2 - 0.07)), (0.05, h - 0.04, 0.05), mat)
    for sz in (-1, 1):
        p.box((0, h - 0.075, sz * (d / 2 - 0.07)), (w - 0.18, 0.07, 0.025), mat)


def _chair(p, size, mat, accent):
    w, h, d = size
    seat = 0.46
    p.box((0, seat - 0.02, 0), (w, 0.03, d), mat, 0.012, 3)
    p.box((0, seat + 0.012, 0.01), (w - 0.05, 0.045, d - 0.07), accent, 0.02, 4)
    for sx in (-1, 1):
        x = sx * (w / 2 - 0.025)
        p.box((x, (seat - 0.03) / 2, d / 2 - 0.03), (0.034, seat - 0.03, 0.034), mat)
        p.box((x, h / 2, -d / 2 + 0.03), (0.034, h, 0.034), mat)
    for y in (h - 0.05, h - 0.19):
        p.box((0, y, -d / 2 + 0.03), (w - 0.06, 0.08, 0.02), mat, 0.008, 3)


def _storage(p, size, mat, accent):
    w, h, d = size
    p.box((0, h / 2, -0.01), (w, h, d - 0.02), mat, 0.008)
    doors = max(1, round(w / 0.55))
    step = w / doors
    for i in range(doors):
        x = -w / 2 + step * (i + 0.5)
        p.box((x, h / 2, d / 2 - 0.01), (step - 0.012, h - 0.03, 0.02), mat, 0.004)


def _counter(p, size, mat, accent):
    w, h, d = size
    p.box((0, 0.05, -0.03), (w, 0.1, d - 0.08), mat, 0)
    base = Parts(p.name, p.world((0, 0.1, 0)), math.degrees(p.yaw))
    _storage(base, (w, h - 0.14, d - 0.02), mat, accent)
    doors = max(1, round(w / 0.55))
    for i in range(doors):
        x = -w / 2 + w / doors * (i + 0.5)
        p.box((x, h - 0.12, d / 2 + 0.005), (w / doors * 0.45, 0.012, 0.018), accent)
    p.box((0, h - 0.02, 0.005), (w + 0.01, 0.04, d + 0.01), accent, 0.006)


def _fridge(p, size, mat, accent):
    w, h, d = size
    split = h * 0.36
    p.box((0, h / 2, -0.03), (w, h, d - 0.06), mat, 0.012, 3)
    for y0, y1 in ((0.03, split), (split + 0.01, h)):
        p.box((0, (y0 + y1) / 2, d / 2 - 0.03), (w - 0.006, y1 - y0, 0.055), mat, 0.014, 4)
    for y in (split - 0.16, split + 0.24):
        p.box((-w / 2 + 0.07, y, d / 2 + 0.02), (0.018, 0.26, 0.024), mat, 0.008, 3)


def _television(p, size, mat, accent):
    p.box((0, size[1] / 2, 0), size, mat, 0.008, 3)


def _picture(p, size, mat, accent):
    w, h, d = size
    p.box((0, h / 2, 0), (w, h, d * 0.6), p.materials["black"], 0.003)
    p.box((0, h / 2, 0.0005), (w - 0.03, h - 0.03, d * 0.6), p.materials["wall"], 0)
    p.box((-w * 0.13, h * 0.5, d * 0.32), (w * 0.52, h * 0.76, 0.004), mat, 0)
    p.box((w * 0.29, h * 0.5, d * 0.32), (w * 0.26, h * 0.76, 0.004), accent, 0)


def _plant(p, size, mat, accent):
    w, h, d = size
    pot = h * 0.28
    p.cylinder((0, pot / 2, 0), w * 0.26, pot, accent, top_radius=w * 0.33, bevel=0.01)
    leaves = 34
    for i in range(leaves):
        t = i / (leaves - 1)
        angle = i * 2.39996
        reach = w * (0.42 - 0.3 * t) * (0.75 + 0.25 * math.sin(i * 1.7))
        y = pot + (h - pot) * (0.16 + 0.76 * t)
        leaf = p.ball((math.cos(angle) * reach, y, math.sin(angle) * reach), (0.13, 0.012, 0.055), mat, 16)
        leaf.rotation_euler = Euler((0.25 * math.sin(i), 0.55 - 1.1 * t, -angle), "XYZ")
    p.cylinder((0, pot + (h - pot) * 0.4, 0), 0.012, (h - pot) * 0.85, mat)


def _rug(p, size, mat, accent):
    p.box((0, size[1] / 2, 0), size, mat, 0.005)


def _sink(p, size, mat, accent):
    w, h, d = size
    p.box((0, 0.004, 0), (w, 0.012, d), mat, 0.004)
    p.box((0, 0.0105, 0.02), (w - 0.06, 0.003, d - 0.1), p.materials["black"], 0)
    p.cylinder((0, h / 2, -d / 2 + 0.03), 0.012, h, mat)
    p.box((0, h, -d / 2 + 0.11), (0.02, 0.02, 0.17), mat, 0.008, 3)


def _stove(p, size, mat, accent):
    w, h, d = size
    p.box((0, h / 2, 0), size, mat, 0.003)
    for sx in (-1, 1):
        for sz in (-1, 1):
            p.cylinder((sx * w * 0.23, h, sz * d * 0.23), 0.075, 0.002, p.materials["steel"])


def _block(p, size, mat, accent):
    p.box((0, size[1] / 2, 0), size, mat, 0.015, 3)


MODELS = {
    "sofa": _sofa,
    "chair_lounge": lambda p, s, m, a: _sofa(p, s, m, a, seats=1, cushions=False),
    "table": _table,
    "chair": _chair,
    "storage": _storage,
    "counter": _counter,
    "refrigerator": _fridge,
    "television": _television,
    "picture": _picture,
    "plant": _plant,
    "rug": _rug,
    "sink": _sink,
    "stove": _stove,
}


# --- walls -----------------------------------------------------------------


def _inside(point, polygon):
    x, z = point
    hit = False
    for (x0, z0), (x1, z1) in zip(polygon, polygon[1:] + polygon[:1]):
        if (z0 > z) != (z1 > z) and x < (x1 - x0) * (z - z0) / (z1 - z0) + x0:
            hit = not hit
    return hit


def hides_a_room(wall, rooms, to_camera):
    """True if a room lies directly behind the wall as seen from the camera."""
    (x0, z0), (x1, z1) = wall["from"], wall["to"]
    length = math.hypot(x1 - x0, z1 - z0)
    nx, nz = -(z1 - z0) / length, (x1 - x0) / length
    if nx * to_camera[0] + nz * to_camera[1] > 0:
        nx, nz = -nx, -nz
    return any(
        _inside((x0 + (x1 - x0) * t + nx * 0.3, z0 + (z1 - z0) * t + nz * 0.3), room["polygon"])
        for room in rooms
        for t in (0.25, 0.5, 0.75)
    )


def _distance_to_segment(p, a, b):
    ab, ap = Vector((b[0] - a[0], b[1] - a[1])), Vector((p[0] - a[0], p[1] - a[1]))
    t = min(1, max(0, ap.dot(ab) / ab.length_squared))
    return (ap - ab * t).length


def _angle_between(wall_a, wall_b):
    a, b = (Vector((w["to"][0] - w["from"][0], w["to"][1] - w["from"][1])).normalized() for w in (wall_a, wall_b))
    return math.acos(min(1, abs(a.dot(b))))


def _solid_pieces(start, end, height, openings):
    """Splits a wall around its openings into (s0, s1, y0, y1) rectangles."""
    pieces, cursor = [], start
    for o in sorted(openings, key=lambda o: o["offset"]):
        s0, s1, top = o["offset"], o["offset"] + o["width"], o["sill"] + o["height"]
        pieces.append((cursor, s0, 0, height))
        if o["sill"] > 0:
            pieces.append((s0, s1, 0, o["sill"]))
        if top < height:
            pieces.append((s0, s1, top, height))
        cursor = s1
    pieces.append((cursor, end, 0, height))
    return [p for p in pieces if p[1] - p[0] > 1e-4 and p[3] - p[2] > 1e-4]


class HomeBuilder:
    def __init__(self, scene, view):
        Parts.min_bevel = 0.0
        self.scene, self.view = scene, view
        self.floor = next(f for f in scene["floors"] if f["id"] == view["floor"])
        self.materials = {k: make_material(k, v) for k, v in scene["materials"].items()}
        self.trim = make_material("trim", {"color": "#f2efe9", "roughness": 0.5})
        self.metal = make_material("fixture", {"color": "#2b2a28", "roughness": 0.4, "metallic": 0.6})
        # These are drawn flat, so that cut edges stay readable whatever the lighting.
        self.cap = make_emission("cap")
        self.edge = make_emission("edge")
        self.pane = make_emission("pane")
        self.ceilings = []
        self.points = []
        self.lights = {}

    def on_floor(self, items):
        return [i for i in items if i["floor"] == self.floor["id"]]

    def build(self):
        azimuth = math.radians(self.view.get("azimuth", 30))
        to_camera = (math.sin(azimuth), math.cos(azimuth))
        self.rooms = self.on_floor(self.scene["rooms"])
        for room in self.rooms:
            self._room(room)
        self.walls = self.on_floor(self.scene["walls"])
        self.cut_walls = {w["id"] for w in self.walls if hides_a_room(w, self.rooms, to_camera)}
        for wall in self.walls:
            self._wall(wall, wall["id"] in self.cut_walls, to_camera)
        for obj in self.on_floor(self.scene["objects"]):
            self._object(obj)
        for light in self.on_floor(self.scene["lights"]):
            self._light(light)
        return self

    def _object(self, obj):
        parts = Parts(obj["id"], obj["position"], obj.get("yaw", 0))
        parts.materials = self.materials
        mat = self.materials[obj["material"]]
        accent = self.materials[obj["accent"]] if "accent" in obj else mat
        MODELS.get(obj["category"], _block)(parts, obj["size"], mat, accent)

    def _light(self, light):
        self.lights[light["id"]] = Fixture(light, self)

    def _slab(self, name, polygon, y, thickness, mat):
        n = len(polygon)
        verts = [to_blender((x, y + dy, z)) for dy in (0, -thickness) for x, z in polygon]
        faces = [tuple(range(n)), tuple(range(2 * n - 1, n - 1, -1))]
        faces += [(i, n + i, n + (i + 1) % n, (i + 1) % n) for i in range(n)]
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(verts, [], faces)
        mesh.materials.append(mat)
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.collection.objects.link(obj)
        return obj

    def _room(self, room):
        self._slab(room["id"], room["polygon"], 0, 0.1, self.materials[room["material"]])
        ceiling = self._slab(room["id"] + "_ceiling", room["polygon"], self.floor["height"] + 0.1, 0.1, self.trim)
        ceiling.visible_camera = False
        self.ceilings.append(ceiling)

    def _neighbours(self, wall, point):
        """Walls that `wall` meets at one of its ends."""
        return [
            w for w in self.walls
            if w is not wall
            and _distance_to_segment(point, w["from"], w["to"]) < 0.05
            and _angle_between(wall, w) > math.radians(20)
        ]

    def _wall(self, wall, cut, to_camera):
        (x0, z0), (x1, z1) = wall["from"], wall["to"]
        length, t = math.hypot(x1 - x0, z1 - z0), wall["thickness"]
        height = self.floor["height"]
        mat = self.materials[wall["material"]]
        # Local X runs along the wall. Corners: walls along X own them, the rest stop short.
        yaw = math.degrees(-math.atan2(z1 - z0, x1 - x0))
        along_x = abs(x1 - x0) >= abs(z1 - z0)
        joints = [self._neighbours(wall, wall[key]) for key in ("from", "to")]
        reach = [max((w["thickness"] / 2 for w in j), default=0) for j in joints]
        start, stop = (-reach[0], length + reach[1]) if along_x else (reach[0], length - reach[1])
        openings = [o for o in self.scene["openings"] if o["wall"] == wall["id"]]
        p = Parts(wall["id"], (x0, 0, z0), yaw)
        visible_top = self.view.get("cutHeight", 0.3) if cut else height

        for s0, s1, y0, y1 in _solid_pieces(start, stop, height, openings):
            mid, width = (s0 + s1) / 2, s1 - s0
            low = min(y1, visible_top)
            if low > y0:
                p.box((mid, (y0 + low) / 2, 0), (width, low - y0, t), mat, 0)
                if y1 >= visible_top:
                    camera_only(p.box((mid, low + 0.001, 0), (width, 0.002, t + (0.032 if cut else 0)), self.cap, 0))
                if y0 == 0:
                    p.box((mid, 0.04, 0), (width, 0.08, t + 0.024), self.trim, 0.003)
            if y1 > visible_top:
                base = max(y0, visible_top)
                hidden = p.box((mid, (base + y1) / 2, 0), (width, y1 - base, t), mat, 0)
                hidden.visible_camera = False
            for s in (s0, s1):
                self.points.append(to_blender(p.world((s, low, 0))))
                self.points.append(to_blender(p.world((s, -0.1, 0))))

        if cut:
            # No light reaches a surface that a hidden wall touches, so cover the join.
            for at, joint in ((reach[0] + 0.001, joints[0]), (length - reach[1] - 0.001, joints[1])):
                if any(w["id"] not in self.cut_walls for w in joint):
                    self._cross_section(p, at, visible_top, height, t)
            self._skirt(p, start, stop, t, visible_top, openings, to_camera)
        else:
            for at in (start - 0.001, stop + 0.001):
                self._cross_section(p, at, 0, height, t)
        for o in openings:
            if o["sill"] == 0 and o["type"] == "door":
                p.box(((o["offset"] * 2 + o["width"]) / 2, -0.046, 0), (o["width"], 0.1, t), self.trim, 0)
            self._opening(p, o, t, visible_top)

    def _cross_section(self, p, at, y0, y1, t):
        camera_only(p.box((at, (y0 + y1) / 2, 0), (0.002, y1 - y0, t), self.cap, 0))

    def _skirt(self, p, start, stop, t, top, openings, to_camera):
        """Covers the outside of a cut wall, which would otherwise glare in the sun."""
        side = 1 if (p.world((0, 0, 1)) - p.origin).dot(Vector((to_camera[0], 0, to_camera[1]))) > 0 else -1
        outside = p.world(((start + stop) / 2, 0, side * 0.3))
        if any(_inside((outside.x, outside.z), room["polygon"]) for room in self.rooms):
            return
        z = side * (t / 2 + 0.014)
        for s0, s1, y0, y1 in _solid_pieces(start - 0.016, stop + 0.016, top, [o for o in openings if o["sill"] < top]):
            y0 = -0.1 if y0 == 0 else y0
            camera_only(p.box(((s0 + s1) / 2, (y0 + y1) / 2, z), (s1 - s0, y1 - y0, 0.004), self.edge, 0))
        for o in openings:
            if o["sill"] == 0:
                mid = o["offset"] + o["width"] / 2
                camera_only(p.box((mid, -0.05, z), (o["width"], 0.1, 0.004), self.edge, 0))

    def _opening(self, p, o, t, visible_top):
        x0, x1, y0, y1 = o["offset"], o["offset"] + o["width"], o["sill"], o["sill"] + o["height"]
        mid = (x0 + x1) / 2
        if o["type"] == "door":
            # Doors are shown open, folded back into the opening's near side.
            self._cut_box(p, (x0 + 0.03, (y0 + y1) / 2, o["width"] / 2), (0.04, y1 - y0, o["width"] - 0.06), visible_top)
        if y0 >= visible_top or o["type"] == "opening":
            if o["type"] == "opening":
                return
            depth, bar = t + 0.03, 0.05
            for x in (x0, x1):
                p.box((x, (y0 + y1) / 2, 0), (bar, y1 - y0 + bar, depth), self.trim, 0.004)
            for y in (y0, y1):
                p.box((mid, y, 0), (o["width"] + bar, bar, depth), self.trim, 0.004)
            if y1 <= visible_top:
                p.box((mid, (y0 + y1) / 2, 0), (0.03, y1 - y0, 0.04), self.trim, 0.004)
                camera_only(p.box((mid, (y0 + y1) / 2, -0.03), (o["width"], y1 - y0, 0.004), self.pane, 0))
            else:
                for obj in bpy.context.collection.objects[-4:]:
                    obj.visible_camera = False

    def _cut_box(self, p, center, size, top):
        y0, y1 = center[1] - size[1] / 2, center[1] + size[1] / 2
        low = min(top, y1)
        p.box((center[0], (y0 + low) / 2, center[2]), (size[0], low - y0, size[2]), self.trim, 0)
        if y1 > top:
            camera_only(p.box((center[0], top + 0.001, center[2]), (size[0], 0.002, size[2]), self.cap, 0))
            p.box((center[0], (top + y1) / 2, center[2]), (size[0], y1 - top, size[2]), self.trim, 0).visible_camera = False


# --- lights ----------------------------------------------------------------


class Fixture:
    """A visible fitting, plus the lamps that do the lighting.

    The glowing surface is seen only by the camera. Keeping it separate from the lamps lets
    the fitting look right without having to be as bright as a real bulb.
    """

    def __init__(self, spec, home):
        self.spec, self.home = spec, home
        self.glow = make_emission(spec["id"] + "_glow")
        self.glow_strength = 2.2
        self.off = make_material(spec["id"] + "_off", {"color": "#efeae0", "roughness": 0.7})
        self.surfaces, self.lamps = [], []
        self.parts = Parts(spec["id"], spec["position"], spec.get("yaw", 0))
        self.power = spec.get("power", 1)
        getattr(self, "_" + spec["type"])()
        for surface in self.surfaces:
            surface.visible_shadow = False
        self.set_on(False)

    def set_on(self, on):
        set_emission(self.glow, self.glow_strength if on else 0)
        for surface in self.surfaces:
            surface.data.materials[0] = self.glow if on else self.off
        for lamp in self.lamps:
            lamp.hide_render = not on

    def _lamp(self, kind, offset, watts, direction=(0, -1, 0), **settings):
        data = bpy.data.lights.new(self.spec["id"], kind)
        data.energy = watts * self.power
        for key, value in settings.items():
            setattr(data, key, value)
        obj = bpy.data.objects.new(self.spec["id"], data)
        obj.location = to_blender(self.parts.world(offset))
        aim = to_blender(self.parts.world(direction)) - to_blender(self.parts.world((0, 0, 0)))
        obj.rotation_euler = aim.to_track_quat("-Z", "Y").to_euler()
        obj.visible_camera = False
        bpy.context.collection.objects.link(obj)
        self.lamps.append(obj)

    def _ceiling(self):
        self.surfaces.append(self.parts.cylinder((0, 0, 0), 0.19, 0.07, self.off, top_radius=0.21, bevel=0.02))
        self._lamp("AREA", (0, -0.05, 0), 75, shape="DISK", size=0.36)
        self._lamp("POINT", (0, -0.12, 0), 14, shadow_soft_size=0.1)

    def _pendant(self):
        height = self.home.floor["height"] - self.spec["position"][1]
        self.parts.cylinder((0, height / 2 + 0.1, 0), 0.006, height - 0.2, self.home.metal, sides=12)
        self.parts.cylinder((0, 0.06, 0), 0.23, 0.2, self.home.metal, top_radius=0.05, open_ends=True)
        self.surfaces.append(self.parts.ball((0, -0.01, 0), (0.09, 0.075, 0.09), self.off))
        self._lamp("SPOT", (0, -0.02, 0), 95, spot_size=math.radians(140), spot_blend=0.75, shadow_soft_size=0.07)
        self._lamp("POINT", (0, -0.1, 0), 5, shadow_soft_size=0.06)

    def _floor_lamp(self):
        y = self.spec["position"][1]
        self.parts.cylinder((0, 0.012 - y, 0), 0.15, 0.024, self.home.metal, bevel=0.005)
        self.parts.cylinder((0, -y / 2, 0), 0.011, y, self.home.metal, sides=16)
        self.surfaces.append(self.parts.cylinder((0, 0, 0), 0.19, 0.27, self.off, top_radius=0.15, open_ends=True))
        cone = {"spot_size": math.radians(125), "spot_blend": 0.6, "shadow_soft_size": 0.06}
        self._lamp("SPOT", (0, -0.03, 0), 30, (0, -1, 0), **cone)
        self._lamp("SPOT", (0, 0.03, 0), 15, (0, 1, 0), **cone)
        self._lamp("POINT", (0, 0, 0), 11, shadow_soft_size=0.15)

    def _strip(self):
        length = self.spec["length"]
        pitch = math.radians(self.spec.get("pitch", 0))
        aim = (0, math.sin(pitch), math.cos(pitch))
        if pitch <= -math.pi / 4:
            self.surfaces.append(self.parts.box((0, 0, 0), (length, 0.012, 0.025), self.off, 0))
        self._lamp("AREA", tuple(0.012 * a for a in aim), 11 * length, aim, shape="RECTANGLE", size=length, size_y=0.03)
