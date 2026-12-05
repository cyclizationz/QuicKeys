"""Blender entry point after sponza_view.py. Time completed 1080p EEVEE draws."""
import csv
import json
import os
from pathlib import Path
import resource
import time

import bpy

out = Path(os.environ["QK_DRAW_OUT"])
out.mkdir(exist_ok=False, parents=True)
scene = bpy.context.scene
scene.render.resolution_x = 1920
scene.render.resolution_y = 1080
scene.render.resolution_percentage = 100
count = int(os.environ.get("QK_DRAWS", "3"))
if count < 2:
    raise ValueError("need at least one first draw and one subsequent draw")
meta = dict(width=1920, height=1080, blender=bpy.app.version_string, engine=scene.render.engine,
            target_hz=60, cpu_affinity=sorted(os.sched_getaffinity(0)),
            software_requested=os.environ.get("LIBGL_ALWAYS_SOFTWARE"),
            render_samples=getattr(scene.eevee, "taa_render_samples", None),
            scene="Khronos Crytek Sponza", jobs=count)
(out / "profile.json").write_text(json.dumps(meta, indent=2) + "\n")
with (out / "draws.csv").open("x", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(["job", "start_ns", "finish_ns", "cpu_ns", "peak_rss_kib"])
    f.flush()
    for index in range(count):
        scene.camera.rotation_euler.z += 0.01
        start_cpu = time.process_time_ns()
        start = time.monotonic_ns()
        bpy.ops.render.render()
        finish = time.monotonic_ns()
        writer.writerow([index, start, finish, time.process_time_ns() - start_cpu,
                         resource.getrusage(resource.RUSAGE_SELF).ru_maxrss])
        f.flush()
        if index == 0 and os.environ.get("QK_SAVE_FIRST"):
            bpy.data.images["Render Result"].save_render(os.environ["QK_SAVE_FIRST"])
