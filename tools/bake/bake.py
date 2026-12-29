"""Renders a scene into the layers the dashboard card mixes.

    python tools/bake/bake.py schema/samples/two-room.json out/

Each light gets its own render at full white, with everything else off. Light adds up, so the
card can rebuild any combination of brightness and colour from these. See docs/PLAN.md, 4.3.
"""
import argparse
import json
import math
import sys
import time
from pathlib import Path

import bpy
import jsonschema
import numpy as np
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).parent))
from build import HomeBuilder, to_blender  # noqa: E402
from orbit import OrbitBaker  # noqa: E402
from output import mask_file, save_layer  # noqa: E402
from studio import Studio  # noqa: E402

SCHEMA = Path(__file__).parents[2] / "schema" / "scene.schema.json"
def check_references(scene):
    """What the schema can't express."""
    floors, walls = {f["id"] for f in scene["floors"]}, {w["id"] for w in scene["walls"]}
    for kind in ("walls", "rooms", "objects", "lights", "views"):
        ids = [i["id"] for i in scene[kind]]
        if len(ids) != len(set(ids)):
            raise SystemExit(f"Duplicate id in {kind}")
        for item in scene[kind]:
            if item["floor"] not in floors:
                raise SystemExit(f"{kind}/{item['id']}: unknown floor {item['floor']!r}")
            for key in ("material", "accent"):
                if key in item and item[key] not in scene["materials"]:
                    raise SystemExit(f"{kind}/{item['id']}: unknown material {item[key]!r}")
            if item.get("mountedOn", next(iter(walls), None)) not in walls:
                raise SystemExit(f"{kind}/{item['id']}: unknown wall {item['mountedOn']!r}")
    for o in scene["openings"]:
        if o["wall"] not in walls:
            raise SystemExit(f"openings/{o['id']}: unknown wall {o['wall']!r}")
    for light in scene["lights"]:
        if light["type"] == "strip" and "length" not in light:
            raise SystemExit(f"lights/{light['id']}: a strip needs a length")


class ImageBaker(Studio):
    """Renders each layer from one fixed camera."""

    def __init__(self, scene, view, args, scratch):
        self.width, self.scratch = args.width, scratch
        super().__init__(HomeBuilder(scene, view), args.samples)
        self.render.render.film_transparent = True
        self._camera(view)

    def _camera(self, view):
        if view["type"] != "angled":
            raise SystemExit(f"views/{view['id']}: only angled views can be rendered so far")
        azimuth, elevation = math.radians(view.get("azimuth", 30)), math.radians(view.get("elevation", 42))
        data = bpy.data.cameras.new("camera")
        data.angle = math.radians(20)
        cam = bpy.data.objects.new("camera", data)
        bpy.context.collection.objects.link(cam)
        self.render.camera = cam
        back = Vector((math.sin(azimuth) * math.cos(elevation), math.sin(elevation), math.cos(azimuth) * math.cos(elevation)))
        cam.rotation_euler = to_blender(back).to_track_quat("Z", "Y").to_euler()

        r = self.render.render
        r.resolution_x = r.resolution_y = 1000
        points = self.home.points
        bpy.context.view_layer.update()
        location, _ = cam.camera_fit_coords(bpy.context.evaluated_depsgraph_get(), [c for p in points for c in p])
        cam.location = location
        bpy.context.view_layer.update()

        # Render a tight crop of the square frame, with a small margin.
        seen = [world_to_camera_view(self.render, cam, p) for p in points]
        margin = 0.012
        u0, u1 = min(p.x for p in seen) - margin, max(p.x for p in seen) + margin
        v0, v1 = min(p.y for p in seen) - margin, max(p.y for p in seen) + margin
        cam.location += to_blender(back) * (cam.location.length * 0.04)
        bpy.context.view_layer.update()
        seen = [world_to_camera_view(self.render, cam, p) for p in points]
        u0, u1 = min(p.x for p in seen) - margin, max(p.x for p in seen) + margin
        v0, v1 = min(p.y for p in seen) - margin, max(p.y for p in seen) + margin
        r.resolution_x = r.resolution_y = round(self.width / (u1 - u0))
        r.use_border = r.use_crop_to_border = True
        r.border_min_x, r.border_max_x, r.border_min_y, r.border_max_y = u0, u1, v0, v1
        self.camera, self.window = cam, (u0, u1, v0, v1)

    def anchor(self, light):
        """Where a light appears in the image, as fractions from the top left."""
        u0, u1, v0, v1 = self.window
        p = world_to_camera_view(self.render, self.camera, to_blender(light["position"]))
        return [round((p.x - u0) / (u1 - u0), 4), round(1 - (p.y - v0) / (v1 - v0), 4)]

    def _shoot(self, name):
        path = self.scratch / f"{name}.exr"
        self.render.render.filepath = str(path)
        started = time.time()
        bpy.ops.render.render(write_still=True)
        image = bpy.data.images.load(str(path), check_existing=False)
        width, height = image.size
        pixels = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(pixels)
        bpy.data.images.remove(image)
        print(f"  {name}: {time.time() - started:.0f}s", flush=True)
        return pixels.reshape(height, width, 4)[::-1].copy()

def bake_image(scene, view, args, folder, scratch):
    baker = ImageBaker(scene, view, args, scratch)
    night = baker.night()
    day = baker.daytime(night)
    height, width = night.shape[:2]
    mask_file(night[..., 3], folder / "mask.webp")
    entry = {
        "type": "image", "size": [width, height], "mask": "mask.webp",
        "night": save_layer(night[..., :3], folder / "night.webp", args.quality),
        "day": save_layer(day[..., :3], folder / "day.webp", args.quality),
        "lights": {},
    }
    for light in baker.home.on_floor(scene["lights"]):
        pixels = baker.light(light["id"])[..., :3]
        layer = save_layer(pixels, folder / f"light-{light['id']}.webp", args.quality, crop=True, half=args.half)
        entry["lights"][light["id"]] = {"anchor": baker.anchor(light), **layer}
    return entry


def bake_orbit(scene, view, args, folder, scratch):
    baker = OrbitBaker(scene, view, args)
    entry = baker.export(folder)
    night = baker.night()
    day = baker.daytime(night)
    entry["night"] = save_layer(night[..., :3], folder / "night.webp", args.quality)
    entry["day"] = save_layer(day[..., :3], folder / "day.webp", args.quality)
    entry["lights"] = {}
    for light in baker.home.on_floor(scene["lights"]):
        layer = save_layer(baker.light(light["id"])[..., :3], folder / f"light-{light['id']}.webp", args.quality)
        entry["lights"][light["id"]] = {"position": light["position"], **layer}
    return entry


def bake(args):
    scene = json.loads(args.scene.read_text())
    jsonschema.validate(scene, json.loads(SCHEMA.read_text()))
    check_references(scene)
    scratch = args.out / ".exr"
    scratch.mkdir(parents=True, exist_ok=True)
    manifest = {"schemaVersion": 1, "name": scene["name"], "floors": scene["floors"], "lights": [], "views": []}
    manifest["lights"] = [
        {k: light[k] for k in ("id", "name", "entityId") if k in light} for light in scene["lights"]
    ]

    unknown = set(args.view or []) - {v["id"] for v in scene["views"]}
    if unknown:
        raise SystemExit(f"Unknown view: {', '.join(sorted(unknown))}")
    # Rendering one view keeps the others from last time.
    saved = args.out / "manifest.json"
    earlier = {v["id"]: v for v in json.loads(saved.read_text())["views"]} if saved.exists() else {}

    for view in scene["views"]:
        if args.view and view["id"] not in args.view:
            if view["id"] in earlier:
                manifest["views"].append(earlier[view["id"]])
            continue
        print(f"View {view['id']}", flush=True)
        folder = args.out / "views" / view["id"]
        folder.mkdir(parents=True, exist_ok=True)
        entry = {"id": view["id"], "name": view["name"], "floor": view["floor"], "path": f"views/{view['id']}/"}
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bake_view = bake_orbit if view["type"] == "orbit" else bake_image
        manifest["views"].append({**entry, **bake_view(scene, view, args, folder, scratch)})
    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    total = sum(f.stat().st_size for f in args.out.glob("views/*/*.webp"))
    print(f"Wrote {args.out} ({total / 1e6:.1f} MB)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scene", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--width", type=int, default=1600, help="fixed views: pixels (default 1600)")
    parser.add_argument("--samples", type=int, default=256, help="per pixel (default 256)")
    parser.add_argument("--quality", type=int, default=88, help="WebP quality (default 88)")
    parser.add_argument("--view", action="append", help="only this view (repeatable)")
    parser.add_argument("--lightmap", type=int, default=1024, help="3D views: lightmap pixels (default 1024)")
    parser.add_argument("--texture", type=int, default=2048, help="3D views: surface colour pixels (default 2048)")
    parser.add_argument("--half", action="store_true", help="fixed views: store light layers at half resolution")
    bake(parser.parse_args())
