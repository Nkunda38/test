"""Server-side produce recognizer. The accuracy numbers were signed off on this path."""
import numpy as np
from PIL import Image

SENSOR_W, SENSOR_H = 960, 720   # the tablet's camera, landscape
ROW_STRIDE = 1024               # bytes per plane row; anything past SENSOR_W is padding
SIZE = 224
CLASSES = 48
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)
STAGES = ((16, 32), (32, 48), (48, 64), (64, 96))
BN_EPS = 1e-3

UPRIGHT = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}


def to_photo(y, vu, rotation):
    """NV21 planes, uint8 (SENSOR_H, ROW_STRIDE) and (SENSOR_H / 2, ROW_STRIDE), to an upright RGB photo.

    rotation: clockwise degrees that bring the sensor image upright (0, 90, 180 or 270).
    """
    vu = vu[:, :SENSOR_W].repeat(2, axis=0)
    cr, cb = vu[:, 0::2].repeat(2, axis=1), vu[:, 1::2].repeat(2, axis=1)
    ycc = np.stack([y[:, :SENSOR_W], cb, cr], axis=-1)
    photo = Image.fromarray(ycc, "YCbCr").convert("RGB")
    return photo.transpose(UPRIGHT[rotation]) if rotation else photo


def model_input(photo, box):
    """Crop (left, top, right, bottom) in upright photo pixels, scaled to uint8 (SIZE, SIZE, 3)."""
    return np.asarray(photo.crop(tuple(int(v) for v in box)).resize((SIZE, SIZE), Image.Resampling.BICUBIC))


def conv(x, w, stride=1, depthwise=False):
    """x (C, H, W); 3x3 kernels use padding 1, 1x1 kernels none."""
    k = w.shape[-1]
    x = np.pad(x, ((0, 0), (k // 2, k // 2), (k // 2, k // 2)))
    win = np.lib.stride_tricks.sliding_window_view(x, (k, k), axis=(1, 2))[:, ::stride, ::stride]
    if depthwise:
        return np.einsum("chwij,cij->chw", win, w[:, 0], optimize=True)
    return np.einsum("chwij,ocij->ohw", win, w, optimize=True)


def norm_act(x, p, name):
    x = (x - p[name + ".mean"][:, None, None]) / np.sqrt(p[name + ".var"][:, None, None] + np.float32(BN_EPS))
    x = x * p[name + ".scale"][:, None, None] + p[name + ".shift"][:, None, None]
    return x * np.clip(x / 6 + np.float32(0.5), 0, 1)


def classify(pixels, p):
    x = ((pixels.astype(np.float32) / 255 - MEAN) / STD).transpose(2, 0, 1)
    x = norm_act(conv(x, p["stem.w"], 2), p, "stem.bn")
    for i in range(len(STAGES)):
        x = norm_act(conv(x, p[f"s{i}.dw"], 2, depthwise=True), p, f"s{i}.bn1")
        x = norm_act(conv(x, p[f"s{i}.pw"]), p, f"s{i}.bn2")
    return x.mean((1, 2)) @ p["head.w"] + p["head.b"]


def load_params(path):
    """The shipped model is the averaged copy of the weights, not the last training step."""
    with np.load(path) as z:
        return {k[len("ema/"):]: z[k] for k in z.files if k.startswith("ema/")}


def recognize(y, vu, rotation, box, p):
    return classify(model_input(to_photo(y, vu, rotation), box), p)
