"""Synthetic NV21 camera frames: smooth shading, fine netting, glare and sensor noise."""
import numpy as np

from recognizer import ROW_STRIDE, SENSOR_H, SENSOR_W


def make_frame(rng):
    v, u = np.mgrid[:SENSOR_H, :SENSOR_W].astype(np.float32)
    a, b, c, d = rng.uniform(0.4, 1.6, 4)
    netting = np.sign(np.sin(a * u + b * v)) * np.sign(np.sin(c * u - d * v))
    shade = np.sin(u / rng.uniform(60, 200) + rng.uniform(0, 6)) * np.cos(v / rng.uniform(60, 200))
    patch = np.hypot(u - rng.uniform(0, SENSOR_W), v - rng.uniform(0, SENSOR_H)) < rng.uniform(150, 500)
    y = 120 + 60 * shade + np.where(patch, 80 * netting, 0) + rng.normal(0, 5, u.shape)
    chroma = [128 + 90 * np.sin(u[::2, ::2] / rng.uniform(20, 90) + rng.uniform(0, 6)) + rng.normal(0, 8, u[::2, ::2].shape)
              for _ in range(2)]
    # row padding is whatever was in the buffer
    y_plane = rng.integers(0, 256, (SENSOR_H, ROW_STRIDE), np.uint8)
    vu_plane = rng.integers(0, 256, (SENSOR_H // 2, ROW_STRIDE), np.uint8)
    y_plane[:, :SENSOR_W] = np.clip(y, 0, 255)
    vu_plane[:, 0:SENSOR_W:2], vu_plane[:, 1:SENSOR_W:2] = (np.clip(c, 0, 255) for c in chroma)
    return y_plane, vu_plane
