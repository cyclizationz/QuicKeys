"""Blender background workload used by the host handoff experiment."""
import os
import time
from pathlib import Path

import bpy

marker = Path(os.environ["QK_RENDER_READY"])
scene = bpy.context.scene
scene.render.resolution_x = 640
scene.render.resolution_y = 360
scene.render.resolution_percentage = 100


def rendering_started(*_):
    if not marker.exists():
        marker.write_text(str(time.monotonic_ns()))


bpy.app.handlers.render_pre.append(rendering_started)
while True:
    bpy.ops.render.render()
    scene.camera.rotation_euler.z += 0.01
