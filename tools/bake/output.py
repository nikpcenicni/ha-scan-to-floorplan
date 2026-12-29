"""Encodes linear renders as WebP."""
import numpy as np
from PIL import Image


def linear_to_srgb(v):
    return np.where(v <= 0.0031308, v * 12.92, 1.055 * np.power(np.maximum(v, 0.0031308), 1 / 2.4) - 0.055)


def halve(rgb):
    h, w = rgb.shape[0] // 2 * 2, rgb.shape[1] // 2 * 2
    return rgb[:h, :w].reshape(h // 2, 2, w // 2, 2, 3).mean(axis=(1, 3))


def save_layer(rgb, path, quality, crop=False, half=False):
    """Writes an sRGB-encoded image normalised by `scale`; the card multiplies it back."""
    height, width = rgb.shape[:2]
    peak = rgb.max(axis=2)
    scale = max(float(np.percentile(peak[peak > 0], 99.7)) if (peak > 0).any() else 1.0, 1e-6)
    x0, y0, x1, y1 = 0, 0, width, height
    if crop:
        ys, xs = np.nonzero(peak > scale / 1500)
        if len(xs):
            x0, y0 = int(xs.min()) // 2 * 2, int(ys.min()) // 2 * 2
            x1, y1 = min(width, int(xs.max()) + 2), min(height, int(ys.max()) + 2)
    region = rgb[y0:y1, x0:x1]
    if half:
        region = halve(region)
        x1, y1 = x0 + region.shape[1] * 2, y0 + region.shape[0] * 2
    encoded = linear_to_srgb(np.clip(region / scale, 0, 1)) * 255
    noise = np.random.default_rng(1).random(encoded.shape[:2])[..., None] - 0.5
    encoded = np.clip(np.where(encoded > 0.25, encoded + noise, encoded) + 0.5, 0, 255).astype(np.uint8)
    Image.fromarray(encoded).save(path, quality=quality, method=6)
    rect = [x0 / width, y0 / height, (x1 - x0) / width, (y1 - y0) / height]
    return {
        "file": path.name,
        "scale": round(scale, 6),
        "rect": [round(v, 6) for v in rect],
        "size": [region.shape[1], region.shape[0]],
    }


def mask_file(alpha, path):
    Image.fromarray((alpha.clip(0, 1) * 255 + 0.5).astype(np.uint8)).save(path, quality=90)
