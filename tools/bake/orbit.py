"""Bakes light onto the surfaces of a 3D model, so that the view can be rotated.

The card draws `colour x mixed light`. Colour is one texture. Light is one lightmap per lamp, all
sharing the same layout, mixed on the GPU only when a light changes.

Everything stands at full height while baking. The model is split into groups so that the card can
hide whichever walls are in the way, and cover the cut edges.
"""
import contextlib
import math
import os
import sys
import time

import bmesh
import bpy
import numpy as np
from bpy_extras.mesh_utils import mesh_linked_uv_islands
from PIL import Image

from build import Fixture, HomeBuilder, Parts, _inside, _solid_pieces, to_blender
from denoise import denoise_lightmap
from output import linear_to_srgb
from studio import DAY, NIGHT, Studio

# Smallest side of a texture island, in metres: about 5 lightmap pixels in the sample home.
MIN_ISLAND = 0.1


class OrbitBuilder(HomeBuilder):
    def __init__(self, scene, view):
        super().__init__(scene, view)
        self.groups = []  # (description, objects)
        self.wall_info = []
        Parts.min_bevel = 0.012
        self.unseen = {}  # object name -> direction of faces to leave out

    @contextlib.contextmanager
    def group(self, **about):
        before = set(bpy.context.collection.objects)
        yield
        made = [o for o in bpy.context.collection.objects if o not in before and o.type == "MESH"]
        if made:
            self.groups.append((about, made))

    def _room(self, room):
        self._slab_group(room)
        ceiling = self._slab(room["id"] + "_ceiling", room["polygon"], self.floor["height"] + 0.1, 0.1, self.trim)
        self.ceilings.append(ceiling)

    def _slab_group(self, room):
        with self.group():
            # Only the top: the rest is never seen, and would waste texture.
            mesh = bpy.data.meshes.new(room["id"])
            corners = [to_blender((x, 0, z)) for x, z in room["polygon"]]
            mesh.from_pydata(corners, [], [tuple(range(len(corners)))])
            mesh.materials.append(self.materials[room["material"]])
            mesh.update()
            if mesh.polygons[0].normal.z < 0:
                mesh.flip_normals()
            floor = bpy.data.objects.new(room["id"], mesh)
            bpy.context.collection.objects.link(floor)

    def _object(self, obj):
        with self.group(**({"wall": obj["mountedOn"]} if "mountedOn" in obj else {})):
            super()._object(obj)

    def _light(self, light):
        mount = {"wall": light["mountedOn"]} if "mountedOn" in light else {}
        fixture = None
        with self.group(**mount):
            fixture = self.lights[light["id"]] = Fixture(light, self)
        # The glowing part is separate: the card brightens it with the light.
        if fixture.surfaces:
            about, made = self.groups[-1]
            self.groups[-1] = (about, [o for o in made if o not in fixture.surfaces])
            self.groups.append(({**mount, "light": light["id"]}, fixture.surfaces))

    def _wall(self, wall, cut, to_camera):
        (x0, z0), (x1, z1) = wall["from"], wall["to"]
        length, t = math.hypot(x1 - x0, z1 - z0), wall["thickness"]
        height, split = self.floor["height"], self.view.get("cutHeight", 0.3)
        mat, wid = self.materials[wall["material"]], wall["id"]
        yaw = math.degrees(-math.atan2(z1 - z0, x1 - x0))
        along_x = abs(x1 - x0) >= abs(z1 - z0)
        joints = [self._neighbours(wall, wall[key]) for key in ("from", "to")]
        reach = [max((w["thickness"] / 2 for w in j), default=0) for j in joints]
        start, stop = (-reach[0], length + reach[1]) if along_x else (reach[0], length - reach[1])
        openings = [o for o in self.scene["openings"] if o["wall"] == wid]
        p = Parts(wid, (x0, 0, z0), yaw)

        normal = p.world((0, 0, 1)) - p.origin
        rooms = [
            any(
                _inside((q.x, q.z), room["polygon"])
                for room in self.rooms
                for q in (p.world((length * f, 0, side * 0.3)) for f in (0.25, 0.5, 0.75))
            )
            for side in (1, -1)
        ]
        self.wall_info.append({"id": wid, "normal": [round(normal.x, 4), round(normal.z, 4)], "rooms": rooms})

        pieces = _solid_pieces(start, stop, height, openings)
        outside = [side for side, room in zip((1, -1), rooms) if not room]
        if outside:
            self.unseen[wid] = to_blender(normal * outside[0])
        with self.group():
            for s0, s1, y0, y1 in pieces:
                if y0 < split:
                    # Starts behind the top of the skirting, to leave no dark strip above it.
                    base = 0.074 if y0 == 0 else y0
                    p.box(((s0 + s1) / 2, (base + min(y1, split)) / 2, 0), (s1 - s0, min(y1, split) - base, t), mat, 0)
                for side in (1, -1):
                    if y0 == 0 and side not in outside:
                        p.box(((s0 + s1) / 2, 0.04, side * (t / 2 + 0.006)), (s1 - s0, 0.08, 0.012), self.trim, 0)
            for o in openings:
                if o["sill"] == 0 and o["type"] == "door":
                    p.box((o["offset"] + o["width"] / 2, -0.046, 0), (o["width"], 0.1, t), self.trim, 0)
        with self.group(wall=wid):
            for s0, s1, y0, y1 in pieces:
                if y1 > split:
                    base = max(y0, split)
                    p.box(((s0 + s1) / 2, (base + y1) / 2, 0), (s1 - s0, y1 - base, t), mat, 0)

        with self.group(flat="cap", unless=wid):
            for s0, s1, y0, y1 in pieces:
                if y0 < split <= y1:
                    p.box(((s0 + s1) / 2, split + 0.001, 0), (s1 - s0, 0.002, t + 0.04), self.cap, 0)
        with self.group(flat="cap", wall=wid):
            for s0, s1, y0, y1 in pieces:
                if y1 == height:
                    p.box(((s0 + s1) / 2, height + 0.001, 0), (s1 - s0, 0.002, t), self.cap, 0)
            for at in (start - 0.001, stop + 0.001):
                self._cross_section(p, at, 0, height, t)
        # Where a hidden wall touched one that is still showing.
        for at, joint in ((reach[0] + 0.001, joints[0]), (length - reach[1] - 0.001, joints[1])):
            for other in joint:
                with self.group(flat="cap", wall=other["id"], unless=wid):
                    self._cross_section(p, at, split, height, t + 0.04)

        for side in outside:
            with self.group(flat="edge"):
                self._outside(p, side * (t / 2 + 0.018), start, stop, split, openings)
            with self.group(flat="edge", wall=wid):
                for s0, s1, y0, y1 in pieces:
                    if y1 > split:
                        base = max(y0, split)
                        p.box(((s0 + s1) / 2, (base + y1) / 2, side * (t / 2 + 0.002)), (s1 - s0, y1 - base, 0.003), self.edge, 0)
        for o in openings:
            self._opening_3d(p, o, t, split, wid)

    def _outside(self, p, z, start, stop, top, openings):
        for s0, s1, y0, y1 in _solid_pieces(start - 0.02, stop + 0.02, top, [o for o in openings if o["sill"] < top]):
            y0 = -0.1 if y0 == 0 else y0
            p.box(((s0 + s1) / 2, (y0 + y1) / 2, z), (s1 - s0, y1 - y0, 0.004), self.edge, 0)
        for o in openings:
            if o["sill"] == 0:
                p.box((o["offset"] + o["width"] / 2, -0.05, z), (o["width"], 0.1, 0.004), self.edge, 0)

    def _opening_3d(self, p, o, t, split, wid):
        if o["type"] == "opening":
            return
        x0, x1, y0, y1 = o["offset"], o["offset"] + o["width"], o["sill"], o["sill"] + o["height"]
        mid = (x0 + x1) / 2
        if o["type"] == "door":
            leaf = (0.04, o["width"] - 0.06)
            center = (x0 + 0.03, o["width"] / 2)
            with self.group():
                p.box((center[0], (y0 + split) / 2 + 0.005, center[1]), (leaf[0], split - y0 - 0.01, leaf[1]), self.trim, 0)
            with self.group(flat="cap", unless=wid):
                p.box((center[0], split + 0.001, center[1]), (leaf[0], 0.002, leaf[1]), self.cap, 0)
            with self.group(wall=wid):
                p.box((center[0], (split + y1) / 2, center[1]), (leaf[0], y1 - split, leaf[1]), self.trim, 0)
            return
        with self.group(wall=wid):
            for x in (x0, x1):
                p.box((x, (y0 + y1) / 2, 0), (0.05, y1 - y0 + 0.05, t + 0.03), self.trim, 0.004)
            for y in (y0, y1):
                p.box((mid, y, 0), (x1 - x0 + 0.05, 0.05, t + 0.03), self.trim, 0.004)
            p.box((mid, (y0 + y1) / 2, 0), (0.03, y1 - y0, 0.04), self.trim, 0.004)
        with self.group(flat="pane", wall=wid):
            p.box((mid, (y0 + y1) / 2, 0), (x1 - x0, y1 - y0, 0.004), self.pane, 0)


class OrbitBaker(Studio):
    def __init__(self, scene, view, args):
        super().__init__(OrbitBuilder(scene, view), args.samples)
        self.view, self.size, self.texture_size = view, args.lightmap, args.texture
        self._flatten()

    def _set(self, **kwargs):
        super()._set(**kwargs)
        # Fittings are baked switched off; the card adds the glow.
        for fixture in self.home.lights.values():
            for surface in fixture.surfaces:
                surface.data.materials[0] = fixture.off

    # --- one mesh, one texture layout ---

    def _flatten(self):
        """Joins everything lit into one mesh with a shared, non-overlapping UV layout."""
        for mat in bpy.data.materials:
            for node in mat.node_tree.nodes:
                if node.type == "BSDF_PRINCIPLED":
                    # Mirror-like metal has no diffuse light to bake.
                    node.inputs["Metallic"].default_value = 0
        depsgraph = bpy.context.evaluated_depsgraph_get()
        lit, self.flat = [], []
        for index, (about, objects) in enumerate(self.home.groups):
            for obj in objects:
                if "flat" in about:
                    self.flat.append((index, *_triangles(obj, depsgraph)))
                    obj.hide_render = True
                    continue
                mesh = bpy.data.meshes.new_from_object(obj.evaluated_get(depsgraph))
                # Textures are placed in object space, so keep that before moving to world space.
                direction = self.home.unseen.get(obj.name.split(".")[0])
                if direction:
                    _drop_faces(mesh, obj.matrix_world.to_3x3().inverted() @ direction)
                co = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
                mesh.vertices.foreach_get("co", co)
                rest = mesh.attributes.new("rest", "FLOAT_VECTOR", "POINT")
                rest.data.foreach_set("vector", co)
                tag = mesh.attributes.new("group", "INT", "FACE")
                tag.data.foreach_set("value", [index] * len(mesh.polygons))
                new = bpy.data.objects.new("lit", mesh)
                new.matrix_world = obj.matrix_world
                new.visible_shadow = obj.visible_shadow
                bpy.context.collection.objects.link(new)
                floor = any(obj.name.startswith(r["id"]) for r in self.home.rooms)
                lit.append((new, 1.25 if floor else 1.0))
                obj.hide_render = True
        for mat in bpy.data.materials:
            _use_attribute_for_coordinates(mat, "rest")

        for obj, weight in lit:
            _unwrap(obj, weight)
        # Lamps sit inside their shades, so shades cast no shadows and need a mesh of their own.
        solid = [o for o, _ in lit if o.visible_shadow]
        shades = [o for o, _ in lit if not o.visible_shadow]
        self.meshes = []
        for objects in filter(None, (solid, shades)):
            _select(objects)
            bpy.ops.object.join()
            self.meshes.append(bpy.context.object)
        _select(self.meshes)
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.select_all(action="SELECT")
        bpy.ops.uv.pack_islands(rotate=True, margin_method="FRACTION", margin=0.0022, shape_method="AABB")
        bpy.ops.object.mode_set(mode="OBJECT")

    def _bake(self, size, **settings):
        image = bpy.data.images.new("bake", size, size, float_buffer=True, alpha=True)
        image.colorspace_settings.name = "Non-Color"
        for mesh in self.meshes:
            for mat in mesh.data.materials:
                nodes = mat.node_tree.nodes
                node = nodes.get("bake_target") or nodes.new("ShaderNodeTexImage")
                node.name, node.image = "bake_target", image
                nodes.active = node
        _select(self.meshes)
        with _quiet():
            bpy.ops.object.bake(margin=0, use_clear=True, **settings)
        pixels = np.empty(size * size * 4, dtype=np.float32)
        image.pixels.foreach_get(pixels)
        bpy.data.images.remove(image)
        return _pad(pixels.reshape(size, size, 4)[::-1], size // 64)

    def _shoot(self, name):
        started = time.time()
        pixels = self._bake(self.size, type="DIFFUSE", pass_filter={"DIRECT", "INDIRECT"})
        pixels[..., :3] = denoise_lightmap(pixels[..., :3])
        print(f"  {name}: {time.time() - started:.0f}s", flush=True)
        return pixels

    # --- model file ---

    def export(self, folder):
        """Writes the colour texture and the geometry, and describes both."""
        samples, self.render.cycles.samples = self.render.cycles.samples, 16
        color = self._bake(self.texture_size, type="DIFFUSE", pass_filter={"COLOR"})[..., :3]
        self.render.cycles.samples = samples
        encoded = (linear_to_srgb(color.clip(0, 1)) * 255 + 0.5).astype(np.uint8)
        Image.fromarray(encoded).save(folder / "color.webp", quality=90, method=6)

        chunks = {}
        for mesh in self.meshes:
            tags, triangles, uvs = _tagged_triangles(mesh)
            for index in np.unique(tags):
                chunks.setdefault(int(index), []).append((triangles[tags == index], uvs[tags == index]))
        for index, triangles in self.flat:
            chunks.setdefault(index, []).append((triangles, np.zeros((*triangles.shape[:2], 2), np.float32)))

        groups, vertices, indices, first = [], [], [], 0
        for index, parts in sorted(chunks.items()):
            xyz = np.concatenate([p[0] for p in parts]).reshape(-1, 3)
            uv = np.concatenate([p[1] for p in parts]).reshape(-1, 2)
            corners = np.concatenate([xyz, uv], axis=1).astype("<f4")
            unique, order = np.unique(corners.round(5), axis=0, return_inverse=True)
            base = sum(len(v) for v in vertices)
            vertices.append(unique)
            indices.append(order.reshape(-1) + base)
            groups.append({**self.home.groups[index][0], "first": first, "count": len(corners)})
            first += len(corners)
        vertices, indices = np.concatenate(vertices), np.concatenate(indices)
        (folder / "model.bin").write_bytes(vertices.astype("<f4").tobytes() + indices.astype("<u4").tobytes())
        print(f"  model: {len(indices) // 3} triangles", flush=True)

        low, high = vertices[:, :3].min(axis=0), vertices[:, :3].max(axis=0)
        return {
            "type": "orbit",
            "azimuth": self.view.get("azimuth", 30),
            "elevation": self.view.get("elevation", 42),
            "model": {"file": "model.bin", "vertices": len(vertices), "indices": len(indices)},
            "bounds": [[round(float(v), 3) for v in low], [round(float(v), 3) for v in high]],
            "color": "color.webp",
            "groups": groups,
            "walls": self.home.wall_info,
            "flat": {
                name: {when: [round(c * look[name][1], 4) for c in look[name][0]] for when, look in (("night", NIGHT), ("day", DAY))}
                for name in ("cap", "edge", "pane")
            },
        }


@contextlib.contextmanager
def _quiet():
    """Blender reports every bake on stdout."""
    sys.stdout.flush()
    saved, null = os.dup(1), os.open(os.devnull, os.O_WRONLY)
    os.dup2(null, 1)
    try:
        yield
    finally:
        os.dup2(saved, 1)
        os.close(saved)
        os.close(null)


def _pad(pixels, distance):
    """Extends each surface outwards, so that filtering at its edge doesn't pick up black.

    Blender can do this, but only per mesh, where one mesh's padding overwrites another.
    """
    color, known = pixels[..., :3].copy(), pixels[..., 3] > 0.5
    # Pixels on an edge are partly sampled from beyond it, which may be inside a wall.
    inner = known.copy()
    for axis in (0, 1):
        for step in (-1, 1):
            inner &= np.roll(known, step, axis)
    known = inner
    color[~known] = 0
    for _ in range(distance):
        total, count = np.zeros_like(color), np.zeros(known.shape, np.float32)
        for axis in (0, 1):
            for step in (-1, 1):
                near = np.roll(known, step, axis)
                total += np.roll(color, step, axis) * near[..., None]
                count += near
        fill = ~known & (count > 0)
        color[fill] = total[fill] / count[fill][:, None]
        known = known | fill
    return np.dstack([color, known.astype(np.float32)])


# --- mesh helpers ----------------------------------------------------------


def _select(objects):
    if bpy.context.object and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = objects[0]


def _drop_faces(mesh, direction):
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.delete(bm, geom=[f for f in bm.faces if f.normal.dot(direction) > 0.99], context="FACES")
    bm.to_mesh(mesh)
    bm.free()


def _use_attribute_for_coordinates(mat, name):
    tree = mat.node_tree
    for node in [n for n in tree.nodes if n.type == "TEX_COORD"]:
        attribute = tree.nodes.new("ShaderNodeAttribute")
        attribute.attribute_name = name
        for link in list(node.outputs["Object"].links):
            tree.links.new(attribute.outputs["Vector"], link.to_socket)


def _unwrap(obj, weight):
    """Unwraps at a consistent scale: one UV unit is one metre, times `weight`."""
    _select([obj])
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(60), island_margin=0, scale_to_bounds=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    mesh = obj.data
    _, triangles, uvs = _tagged_triangles(obj)
    edge = lambda t, a: t[:, a] - t[:, 0]
    area = np.linalg.norm(np.cross(edge(triangles, 1), edge(triangles, 2)), axis=1).sum()
    u, v = edge(uvs, 1), edge(uvs, 2)
    uv_area = np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]).sum()
    layer = mesh.uv_layers.active.uv
    flat = np.empty(len(layer) * 2, dtype=np.float32)
    layer.foreach_get("vector", flat)
    flat = flat.reshape(-1, 2) * math.sqrt(area / max(uv_area, 1e-12)) * weight
    # Edges are trimmed by a pixel after baking, so anything narrower would vanish.
    for island in mesh_linked_uv_islands(mesh):
        loops = np.concatenate([mesh.polygons[i].loop_indices for i in island])
        corner = flat[loops].min(axis=0)
        extent = flat[loops].max(axis=0) - corner
        flat[loops] = corner + (flat[loops] - corner) * np.maximum(1, MIN_ISLAND / np.maximum(extent, 1e-6))
    layer.foreach_set("vector", flat.astype(np.float32).reshape(-1))


def _corners(obj, mesh):
    mesh.calc_loop_triangles()
    n = len(mesh.loop_triangles)
    vertex, loop, polygon = np.empty(n * 3, np.int32), np.empty(n * 3, np.int32), np.empty(n, np.int32)
    mesh.loop_triangles.foreach_get("vertices", vertex)
    mesh.loop_triangles.foreach_get("loops", loop)
    mesh.loop_triangles.foreach_get("polygon_index", polygon)
    co = np.empty(len(mesh.vertices) * 3, np.float32)
    mesh.vertices.foreach_get("co", co)
    matrix = np.array(obj.matrix_world)
    co = co.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
    # Back from Blender's axes to the scene's.
    scene = np.stack([co[:, 0], co[:, 2], -co[:, 1]], axis=1)
    return scene[vertex].reshape(n, 3, 3), loop, polygon


def _triangles(obj, depsgraph):
    mesh = bpy.data.meshes.new_from_object(obj.evaluated_get(depsgraph))
    return (_corners(obj, mesh)[0],)


def _tagged_triangles(obj):
    mesh = obj.data
    triangles, loop, polygon = _corners(obj, mesh)
    tags = np.empty(len(mesh.polygons), np.int32)
    mesh.attributes["group"].data.foreach_get("value", tags)
    layer = mesh.uv_layers.active.uv
    uv = np.empty(len(layer) * 2, np.float32)
    layer.foreach_get("vector", uv)
    return tags[polygon], triangles, uv.reshape(-1, 2)[loop].reshape(-1, 3, 2)
