"""Denoises lightmaps with the copy of Open Image Denoise that ships inside bpy.

Blender only denoises camera renders, not bakes. The library also has a filter made for
lightmaps, but Blender's build leaves its data out, so this uses the general HDR one.
"""
import ctypes as c
import sys
from pathlib import Path

import bpy
import numpy as np

_FLOAT3 = 3
_NAMES = {"linux": "libOpenImageDenoise.so.2", "darwin": "libOpenImageDenoise*.dylib", "win32": "OpenImageDenoise.dll"}


def _load():
    root = Path(bpy.utils.resource_path("LOCAL")).parent
    found = sorted(root.rglob(_NAMES.get(sys.platform, "libOpenImageDenoise*")))
    if not found:
        raise SystemExit("Could not find Open Image Denoise inside bpy")
    lib = c.CDLL(str(found[0]))
    p, s = c.c_void_p, c.c_size_t
    for name, result, args in (
        ("oidnNewDevice", p, [c.c_int]),
        ("oidnCommitDevice", None, [p]),
        ("oidnReleaseDevice", None, [p]),
        ("oidnGetDeviceError", c.c_int, [p, c.POINTER(c.c_char_p)]),
        ("oidnNewFilter", p, [p, c.c_char_p]),
        ("oidnSetSharedFilterImage", None, [p, c.c_char_p, p, c.c_int, s, s, s, s, s]),
        ("oidnSetFilterBool", None, [p, c.c_char_p, c.c_bool]),
        ("oidnCommitFilter", None, [p]),
        ("oidnExecuteFilter", None, [p]),
        ("oidnReleaseFilter", None, [p]),
    ):
        function = getattr(lib, name)
        function.restype, function.argtypes = result, args
    return lib


def denoise_lightmap(rgb):
    lib = _load()
    source = np.ascontiguousarray(rgb, dtype=np.float32)
    result = np.empty_like(source)
    height, width = source.shape[:2]
    device = lib.oidnNewDevice(1)  # CPU
    lib.oidnCommitDevice(device)
    task = lib.oidnNewFilter(device, b"RT")
    lib.oidnSetFilterBool(task, b"hdr", True)
    for name, image in ((b"color", source), (b"output", result)):
        lib.oidnSetSharedFilterImage(task, name, image.ctypes.data, _FLOAT3, width, height, 0, 0, 0)
    lib.oidnCommitFilter(task)
    lib.oidnExecuteFilter(task)
    message = c.c_char_p()
    failed = lib.oidnGetDeviceError(device, c.byref(message))
    reason = message.value.decode() if failed and message.value else ""
    lib.oidnReleaseFilter(task)
    lib.oidnReleaseDevice(device)
    if failed:
        raise RuntimeError(f"Denoising failed: {reason}")
    return result
