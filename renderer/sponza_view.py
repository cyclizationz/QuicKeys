"""Blender entry point: blender --factory-startup --python sponza_view.py -- SCENE.gltf"""
import math
import os
from pathlib import Path
import sys
import time

import bpy
from mathutils import Vector


def prepare(path):
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    bpy.ops.import_scene.gltf(filepath=str(path))
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    corners = [obj.matrix_world @ Vector(v) for obj in meshes for v in obj.bound_box]
    low, high = (Vector([fn(p[i] for p in corners) for i in range(3)]) for fn in (min, max))
    span = high - low
    forward = Vector((1, 0, 0)) if span.x >= span.y else Vector((0, 1, 0))
    center = (low + high) * 0.5
    center.z = low.z + 0.13 * span.z
    length = max(span.x, span.y)
    scene = bpy.context.scene
    # Render engines are registered dynamically in some Blender builds.
    try:
        scene.render.engine = "BLENDER_EEVEE_NEXT"
    except TypeError:
        scene.render.engine = "BLENDER_EEVEE"
    bpy.ops.object.camera_add(location=center - forward * (0.27 * length))
    camera = bpy.context.object
    scene.camera = camera
    camera.rotation_euler = forward.to_track_quat("-Z", "Y").to_euler()
    camera.data.lens = 22
    camera.data.passepartout_alpha = 1.0
    camera.data.clip_start = length * 0.0001
    camera.data.clip_end = length * 5
    bpy.ops.object.light_add(type="SUN")
    bpy.context.object.rotation_euler = (0.55, -0.4, 0.4)
    bpy.context.object.data.energy = 3.0
    bpy.ops.object.light_add(type="POINT", location=center + Vector((0, 0, 0.22 * span.z)))
    lamp = bpy.context.object
    lamp.data.energy = 1800 * (length / 30) ** 2
    lamp.data.shadow_soft_size = length / 100
    scene.world.use_nodes = True
    scene.world.node_tree.nodes.get("Background").inputs[0].default_value = (0.35, 0.4, 0.5, 1)
    scene.view_settings.view_transform = "AgX"
    print(f"QuicKeys: {len(meshes)} mesh objects, bounds {tuple(span)}, engine {scene.render.engine}", flush=True)
    return camera, lamp, length


class FlyCamera(bpy.types.Operator):
    bl_idname = "view3d.quickeys_camera"
    bl_label = "QuicKeys camera"

    def invoke(self, context, event):
        self.keys = set()
        self.observer = None
        if directory := os.environ.get("QK_CAMERA_TRIAL_DIR"):
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from camera_observer import CameraObserver, MotionObserver
            self.observer = (MotionObserver(directory) if os.environ.get("QK_MOTION") == "1"
                             else CameraObserver(directory))
        self.start = self.last = time.monotonic()
        self.lamp_x = LAMP.location.x
        self.timer = context.window_manager.event_timer_add(1 / 60, window=context.window)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type == "ESC":
            context.window_manager.event_timer_remove(self.timer)
            return {"FINISHED"}
        if event.type == "WINDOW_DEACTIVATE":
            if self.observer and (self.observer.held or self.observer.phase != "idle"):
                self.observer.fail("window lost focus during the trial")
            self.keys.clear()
        if event.type in {"W", "A", "S", "D", "Q", "E", "R"}:
            if self.observer and event.value in {"PRESS", "RELEASE"}:
                self.observer.event(event.type, event.value, CAMERA.location)
            if event.value == "PRESS":
                self.keys.add(event.type)
                if event.type == "R":
                    CAMERA.matrix_world = HOME.copy()
            elif event.value == "RELEASE":
                self.keys.discard(event.type)
            return {"RUNNING_MODAL"}
        if event.type == "TIMER":
            timing = getattr(self.observer, "finish_tick", None)
            if timing:
                tick_start, cpu_start = time.monotonic_ns(), time.thread_time_ns()
            if self.observer:
                self.observer.poll(context.window)
                before = CAMERA.location.copy()
            now = time.monotonic()
            dt = min(now - self.last, 0.1)
            self.last = now
            CAMERA.rotation_euler.z += dt * (("Q" in self.keys) - ("E" in self.keys))
            local = Vector((("D" in self.keys) - ("A" in self.keys), 0,
                            ("S" in self.keys) - ("W" in self.keys)))
            if local.length_squared:
                CAMERA.location += CAMERA.rotation_euler.to_quaternion() @ local.normalized() * (dt * LENGTH / 12)
            if self.observer:
                forward = CAMERA.rotation_euler.to_quaternion() @ Vector((0, 0, -1))
                self.observer.tick(before, CAMERA.location, forward, self.keys)
            # Keep lighting and shadow work active even between input trials.
            LAMP.location.x = self.lamp_x + LENGTH * 0.06 * math.sin((now - self.start) * 0.7)
            context.area.tag_redraw()
            if timing:
                timing(tick_start, cpu_start, self.keys)
        return {"PASS_THROUGH"}


def start_view():
    import gpu
    print(f"QuicKeys: viewport GPU {gpu.platform.vendor_get()} / {gpu.platform.renderer_get()}", flush=True)
    window = bpy.context.window_manager.windows[0]
    area = next(a for a in window.screen.areas if a.type == "VIEW_3D")
    region = next(r for r in area.regions if r.type == "WINDOW")
    with bpy.context.temp_override(window=window, area=area, region=region):
        space = area.spaces.active
        space.shading.type = "RENDERED"
        space.overlay.show_overlays = False
        space.show_gizmo = False
        space.region_3d.view_perspective = "CAMERA"
        space.region_3d.view_camera_zoom = 18
        result = bpy.ops.view3d.quickeys_camera("INVOKE_DEFAULT")
        if "RUNNING_MODAL" in result:
            print("QuicKeys: camera controls active", flush=True)
    return None


scene_path = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
CAMERA, LAMP, LENGTH = prepare(scene_path)
HOME = CAMERA.matrix_world.copy()
if not bpy.app.background:
    bpy.utils.register_class(FlyCamera)
    bpy.app.timers.register(start_view, first_interval=0.5)
