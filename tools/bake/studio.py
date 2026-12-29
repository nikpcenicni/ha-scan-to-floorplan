"""The parts of baking shared by fixed images and 3D models: quality, sky, sun, and what is lit."""
import math

import bpy
import numpy as np

from build import set_emission, to_blender

NIGHT = {
    "sky": ((0.36, 0.48, 0.85), 0.085),
    "cap": ((0.055, 0.062, 0.078), 1),
    "edge": ((0.022, 0.026, 0.035), 1),
    "pane": ((0.02, 0.03, 0.06), 1),
}
DAY = {
    "sky": ((0.7, 0.85, 1.0), 4),
    "cap": ((0.10, 0.11, 0.13), 1),
    "edge": ((0.045, 0.052, 0.066), 1),
    "pane": ((0.55, 0.75, 1.0), 1.3),
}
# Fill for daytime, so that corners the sun misses are not black.
DAY_FILL = (6.0, 5.2, 3.6)


class Studio:
    """Subclasses supply `_shoot(name)`, returning an array of linear RGBA."""

    def __init__(self, home, samples):
        # Loading a new file drops everything made so far, so callers pass an unbuilt home.
        self.render = bpy.context.scene
        self.home = home.build()
        self._engine(samples)
        self._sky_and_sun()

    def _engine(self, samples):
        r = self.render
        r.render.engine = "CYCLES"
        r.cycles.samples = samples
        r.cycles.use_denoising = True
        r.cycles.denoiser = "OPENIMAGEDENOISE"
        r.cycles.max_bounces = 8
        r.cycles.diffuse_bounces = 6
        r.cycles.sample_clamp_indirect = 4
        r.cycles.caustics_reflective = r.cycles.caustics_refractive = False
        r.render.use_persistent_data = True
        r.render.image_settings.file_format = "OPEN_EXR"
        r.render.image_settings.color_mode = "RGBA"
        r.render.image_settings.color_depth = "16"

    def _sky_and_sun(self):
        world = bpy.data.worlds.new("sky")
        world.use_nodes = True
        self.render.world = world
        self.sky = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
        data = bpy.data.lights.new("sun", "SUN")
        data.energy, data.angle, data.color = 9, math.radians(1.5), (1.0, 0.9, 0.76)
        self.sun = bpy.data.objects.new("sun", data)
        # Shines in from the front-left, so it enters windows on the side facing the camera.
        aim = to_blender((0.42, -0.75, -0.8))
        self.sun.rotation_euler = aim.to_track_quat("-Z", "Y").to_euler()
        bpy.context.collection.objects.link(self.sun)

    def _set(self, look=None, sun=False, light=None, ceilings=True):
        color, strength = look["sky"] if look else ((0, 0, 0), 0)
        self.sky.inputs["Color"].default_value = (*color, 1)
        self.sky.inputs["Strength"].default_value = strength
        for name in ("cap", "edge", "pane"):
            tint, level = look[name] if look else ((0, 0, 0), 0)
            set_emission(getattr(self.home, name), level, tint)
        self.sun.hide_render = not sun
        for ceiling in self.home.ceilings:
            ceiling.hide_render = not ceilings
        for key, fixture in self.home.lights.items():
            fixture.set_on(key == light)

    def night(self):
        """A dim, even glow. Without a ceiling, so rooms stay readable with every light off."""
        self._set(look=NIGHT, ceilings=False)
        return self._shoot("night")

    def day(self):
        self._set(look=DAY, sun=True)
        return self._shoot("day")

    def daytime(self, night):
        """Daylight plus fill, given the night layer."""
        day = self.day()
        day[..., :3] += night[..., :3] * np.array(DAY_FILL, dtype=np.float32)
        return day

    def light(self, light_id):
        self._set(light=light_id)
        return self._shoot(f"light-{light_id}")
