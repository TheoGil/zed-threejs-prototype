"""ZED -> WebSocket bridge.

Grabs the left color image + depth map from a ZED camera (or an .svo recording)
and streams them to the browser. The page can switch between scenes.

    python bridge.py                      # every .svo / .svo2 next to this script (live camera if none)
    python bridge.py a.svo b.svo          # these recordings (wildcards like *.svo work)
    python bridge.py --live               # add the live camera to the scenes

Protocol (ws://localhost:8765):
  1. On connect, and again after each scene switch or depth, matting or detection settings
     change, one JSON text message with the image and depth sizes, intrinsics, the list of
     scenes, the current scene, its frame rate (null for a live camera), and the depth,
     matting and detection settings. With a portrait orientation (see ORIENTATIONS), every
     size, image, intrinsic and 3D value sent is already turned upright.
  2. Binary messages, each starting with a 2-byte header [kind, flags]:
       kind 0, a frame (one per frame):
         [position: uint32 little-endian, the frame's number in the SVO, NO_POSITION for a
                    live camera]
         [depth: depthWidth*depthHeight uint16 little-endian, millimeters,
                 0 = unknown, 65535 = too far (beyond the ZED's range)]
         if flags & HAS_OBJECTS: [objects length: uint32 little-endian]
                                 [objects detected: UTF-8 JSON list, see object_info()]
         if flags & HAS_OBJECT_MASKS: [masks length: uint32 little-endian]
                                      [objects' masks: grayscale PNG, video size, each pixel
                                       1 + the index in the objects list of the object there,
                                       0 = none]
         if flags & HAS_MATTE: [matte length: uint32 little-endian]
                               [people's alpha matte: grayscale JPEG, video size, 255 = person]
         [color: JPEG bytes, until end of message]
  3. After a floor request, one JSON text message: {"type": "floor", "plane": {...} or null,
     "error": str or null}, the plane as ZedSource.find_floor() returns it.
  Browser -> bridge:
     {"type": "control", "playing": bool, "speed": float}
       (speed only applies to SVO sources; a live camera runs at its own rate)
     {"type": "scene", "name": str}
     {"type": "seek", "position": int}      show this SVO frame (playing on from it, if playing)
     {"type": "depth", "settings": {...}}   any subset of DEPTH_SETTINGS
     {"type": "matting", "settings": {...}}  any subset of MATTING_SETTINGS
     {"type": "detection", "settings": {...}}  any subset of DETECTION_SETTINGS
     {"type": "floor"}                      detect the floor plane in the current frame
"""

import asyncio
import glob
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import websockets

from matting import Matting

PORT = 8765
# The scene opened first, when there (and without --live, which opens the live camera first).
DEFAULT_SCENE = "HD720_SN30983530_09-54-01"
LIVE_SCENE = "Live camera"  # the live camera's scene name
IMG_W, IMG_H = 1280, 720
JPEG_QUALITY = 85

# ZED SDK depth settings, which the page can change. Most apply from the next frame;
# REOPEN_SETTINGS only apply when the camera opens, so changing them reopens it
# (a second or two, at the same SVO frame; minutes the first time a depth mode is used).
DEPTH_SETTINGS = dict(
    mode="NEURAL",  # one of DEPTH_MODES
    stabilization=30,  # 0-100, smooths depth over time where the scene is static
    confidence=95,  # 1-100, lower drops more uncertain pixels (mostly along edges)
    textureConfidence=100,  # 1-100, lower drops more pixels in plain, textureless areas
    fill=True,  # fill every hole: no invalid pixels, but guessed depth there
    removeSaturated=True,  # drop pixels in over-exposed areas
    resolution="640x360",  # depth map size sent to the page, one of DEPTH_RESOLUTIONS
    orientation="landscape",  # how the camera is mounted, one of ORIENTATIONS
    # Live camera only: what it captures (the video sent is always IMG_W x IMG_H). Depth is
    # computed at this resolution: higher is sharper, and slower.
    cameraResolution="HD720",  # one of CAMERA_FPS
    cameraFps=30,  # one of CAMERA_FPS[cameraResolution]
)
REOPEN_SETTINGS = {"mode", "stabilization"}
LIVE_REOPEN_SETTINGS = {"cameraResolution", "cameraFps"}  # reopen a live camera only
# The ZED 2i's capture resolutions and the frame rates each allows.
CAMERA_FPS = {"HD2K": [15], "HD1080": [15, 30], "HD720": [15, 30, 60], "VGA": [15, 30, 60, 100]}
DEPTH_MODES = ["NEURAL_LIGHT", "NEURAL", "NEURAL_PLUS"]  # fastest to sharpest
DEPTH_RESOLUTIONS = {"640x360": (640, 360), "1280x720": (1280, 720)}
# The ZED SDK only knows landscape. For a camera turned a quarter turn (portrait), the bridge
# turns the images upright, by the rotation given here, and everything else it sends with them
# (intrinsics, sizes, 3D points, 2D boxes): the page gets a portrait stream. See Orientation.
ORIENTATIONS = {
    "landscape": None,
    "portraitCw": cv2.ROTATE_90_CLOCKWISE,  # the image is turned clockwise
    "portraitCcw": cv2.ROTATE_90_COUNTERCLOCKWISE,
}

# People matting (see matting.py), which the page can change; applies from the next frame.
MATTING_SETTINGS = dict(
    enabled=False,
    input="640x360",  # the size of the image RVM gets, one of MATTING_INPUTS: smaller is faster, softer edges
    ratio=0.5,  # the share of that size RVM works at internally: higher finds smaller people, slower
)
MATTING_INPUTS = {"640x360": (640, 360), "1280x720": (1280, 720)}
MATTE_JPEG_QUALITY = 90

# ZED SDK object detection (built-in models), which the page can change. The confidence applies
# from the next frame; changing the model or masks takes about a second (minutes the first time
# a model is used: the SDK optimizes it for the GPU, then caches it).
DETECTION_SETTINGS = dict(
    enabled=False,
    model="MULTI_CLASS_BOX_FAST",  # one of DETECTION_MODELS
    confidence=50,  # 1-99, objects detected with less are dropped
    masks=False,  # each object's mask (the SDK's segmentation), about 15 ms more per frame
)
DETECTION_MODELS = [
    "MULTI_CLASS_BOX_FAST", "MULTI_CLASS_BOX_MEDIUM", "MULTI_CLASS_BOX_ACCURATE",  # people, vehicles, bags...
    "PERSON_HEAD_BOX_FAST", "PERSON_HEAD_BOX_ACCURATE",  # heads only, for crowds
]

# Floor detection: it needs positional tracking ready, which can take a few frames (live).
FLOOR_ATTEMPTS = 30

# Binary message kinds (the first byte of the 2-byte header), and flags (the second).
FRAME = 0
HAS_MATTE, HAS_OBJECTS, HAS_OBJECT_MASKS = 1, 2, 4
NO_POSITION = 0xFFFFFFFF  # a live camera's frames have no SVO position
# Depth beyond the ZED's range (+inf from the SDK), sent as the largest uint16: "nothing within
# range here" never occludes, unlike an unknown pixel (0). The page reads it as 65.535 m.
TOO_FAR_MM = 65535


def encode_frame(position, bgr, depth_m, matte=None, objects=None, object_masks=None):
    """position: the frame's number in the SVO, or None (live camera), bgr: HxWx3 uint8, depth_m: float32 meters
    (+inf = too far, NaN/-inf/0 = unknown), matte: HxW uint8 or None,
    objects: a list of object_info() or None (detection off),
    object_masks: HxW uint8 (see ZedSource.detect) or None."""
    mm = np.nan_to_num(depth_m, nan=0.0, posinf=TOO_FAR_MM / 1000, neginf=0.0) * 1000.0
    mm = np.clip(mm, 0, TOO_FAR_MM).astype("<u2")
    ok, jpeg = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    # 6 bytes before the depth keep it aligned for a Uint16Array on the page.
    flags = 0
    parts = [(NO_POSITION if position is None else position).to_bytes(4, "little"), mm.tobytes()]
    if objects is not None:
        flags |= HAS_OBJECTS
        data = json.dumps(objects, separators=(",", ":")).encode()
        parts += [len(data).to_bytes(4, "little"), data]
    if object_masks is not None:
        flags |= HAS_OBJECT_MASKS
        # Lossless, unlike the matte: the values are object indices. Mostly empty, so it stays small.
        ok, png = cv2.imencode(".png", object_masks, [cv2.IMWRITE_PNG_COMPRESSION, 1])
        parts += [len(png).to_bytes(4, "little"), png.tobytes()]
    if matte is not None:
        flags |= HAS_MATTE
        # A grayscale JPEG: a few dozen KB instead of about 900 KB raw, without the cost of compressing it losslessly.
        ok, matte_jpeg = cv2.imencode(".jpg", matte, [cv2.IMWRITE_JPEG_QUALITY, MATTE_JPEG_QUALITY])
        parts += [len(matte_jpeg).to_bytes(4, "little"), matte_jpeg.tobytes()]
    return bytes([FRAME, flags]) + b"".join(parts) + jpeg.tobytes()


def json_values(values, digits=3):
    """A (nested) list for JSON: rounded, with None where unknown (JSON has no NaN)."""
    a = np.asarray(values, dtype=np.float64).round(digits)
    return np.where(np.isfinite(a), a, None).tolist()


class Orientation:
    """How the camera is mounted (one of ORIENTATIONS): turns what the ZED SDK gives, in the
    sensor's landscape frame, into the upright frame of the images sent.

    Turning the image a quarter turn about the optical axis turns the camera's frame with it:
    clockwise, the image's old "up" becomes its "right", so (x, y, z) -> (y, -x, z);
    counterclockwise, (x, y, z) -> (-y, x, z). Depth (along z) is unchanged."""

    def __init__(self, name):
        self.name = name
        self.rotation = ORIENTATIONS[name]

    def size(self, width, height):
        """The (width, height) of a sensor-size image once turned."""
        return (width, height) if self.rotation is None else (height, width)

    def image(self, a):
        """An image (HxW or HxWxC) turned upright."""
        return a if self.rotation is None else cv2.rotate(a, self.rotation)

    def intrinsics(self, fx, fy, cx, cy):
        """The intrinsics of the IMG_W x IMG_H image once turned (pixel-index convention, as the SDK's)."""
        if self.rotation == cv2.ROTATE_90_CLOCKWISE:  # (u, v) -> (IMG_H - 1 - v, u)
            return dict(fx=fy, fy=fx, cx=IMG_H - 1 - cy, cy=cx)
        if self.rotation == cv2.ROTATE_90_COUNTERCLOCKWISE:  # (u, v) -> (v, IMG_W - 1 - u)
            return dict(fx=fy, fy=fx, cx=cy, cy=IMG_W - 1 - cx)
        return dict(fx=fx, fy=fy, cx=cx, cy=cy)

    def points(self, values):
        """3D points or vectors (..., 3), from the sensor's frame to the turned image's."""
        a = np.asarray(values, dtype=np.float64)
        if self.rotation is None or a.size == 0:
            return a
        x, y, z = a[..., 0], a[..., 1], a[..., 2]
        if self.rotation == cv2.ROTATE_90_CLOCKWISE:
            return np.stack([y, -x, z], axis=-1)
        return np.stack([-y, x, z], axis=-1)

    def box2d(self, corners):
        """A 2D box's 4 corners (4, 2), in pixels of the IMG_W x IMG_H image, clockwise from the
        top-left: the same in the turned image (each corner moves, and so does the top-left one)."""
        a = np.asarray(corners, dtype=np.float64)
        if self.rotation is None or len(a) != 4:
            return a
        u, v = a[:, 0], a[:, 1]
        if self.rotation == cv2.ROTATE_90_CLOCKWISE:  # the old bottom-left corner is the new top-left
            return np.roll(np.stack([IMG_H - v, u], axis=-1), 1, axis=0)
        return np.roll(np.stack([v, IMG_W - u], axis=-1), -1, axis=0)  # the old top-right corner


def object_info(obj, box_scale, orientation):
    """One object the ZED SDK detected, for the page. 3D values in meters, in the camera's
    frame (the page's); box2d in pixels of the image sent. Both turned by `orientation`."""
    return dict(
        id=obj.id,  # stable while the object is tracked
        label=obj.label.name,  # PERSON, VEHICLE, BAG, ANIMAL, ELECTRONICS, FRUIT_VEGETABLE, SPORT
        sublabel=obj.sublabel.name,  # finer: CAR, BUS, BICYCLE, BACKPACK, PERSON_HEAD...
        confidence=round(obj.confidence),  # 0-100
        tracking=obj.tracking_state.name,  # OK, OFF, SEARCHING (lost for now), TERMINATE
        moving=obj.action_state.name == "MOVING",
        position=json_values(orientation.points(obj.position)),
        velocity=json_values(orientation.points(obj.velocity)),  # meters per second
        dimensions=json_values(obj.dimensions),  # width, height, length, as the SDK measures them
        # 8 corners: 0-3 one horizontal face, 4-7 the other, corner i above or below i+4.
        box3d=json_values(orientation.points(obj.bounding_box)),
        # 4 corners, clockwise from the top-left, at the recording's native resolution: scaled.
        box2d=json_values(
            orientation.box2d(np.asarray(obj.bounding_box_2d, dtype=np.float64).reshape(-1, 2) * box_scale), 1
        ),
    )


def update_matting_settings(settings, changes):
    """`settings` with the valid entries of `changes` (from the page) applied."""
    settings = dict(settings)
    if "enabled" in changes:
        settings["enabled"] = bool(changes["enabled"])
    if "ratio" in changes:
        settings["ratio"] = min(max(float(changes["ratio"]), 0.1), 1.0)
    if changes.get("input") in MATTING_INPUTS:
        settings["input"] = changes["input"]
    return settings


def update_detection_settings(settings, changes):
    """`settings` with the valid entries of `changes` (from the page) applied."""
    settings = dict(settings)
    if "enabled" in changes:
        settings["enabled"] = bool(changes["enabled"])
    if "confidence" in changes:
        settings["confidence"] = min(max(int(changes["confidence"]), 1), 99)
    if changes.get("model") in DETECTION_MODELS:
        settings["model"] = changes["model"]
    if "masks" in changes:
        settings["masks"] = bool(changes["masks"])
    return settings


def update_depth_settings(settings, changes):
    """`settings` with the valid entries of `changes` (from the page) applied."""
    settings = dict(settings)
    for key, value in changes.items():
        if key in ("fill", "removeSaturated"):
            settings[key] = bool(value)
        elif key in ("confidence", "textureConfidence"):
            settings[key] = min(max(int(value), 1), 100)
        elif key == "stabilization":
            settings[key] = min(max(int(value), 0), 100)
        elif key == "mode" and value in DEPTH_MODES:
            settings[key] = value
        elif key == "resolution" and value in DEPTH_RESOLUTIONS:
            settings[key] = value
        elif key == "orientation" and value in ORIENTATIONS:
            settings[key] = value
        elif key == "cameraResolution" and value in CAMERA_FPS:
            settings[key] = value
        elif key == "cameraFps" and isinstance(value, int):
            settings[key] = value
    # A frame rate the resolution allows: the closest one.
    allowed = CAMERA_FPS[settings["cameraResolution"]]
    settings["cameraFps"] = min(allowed, key=lambda fps: abs(fps - settings["cameraFps"]))
    return settings


class ZedSource:
    def __init__(self, svo_path, depth_settings):
        import pyzed.sl as sl

        self.sl = sl
        self.svo = bool(svo_path)
        init = sl.InitParameters()
        if svo_path:
            init.set_from_svo_file(svo_path)
            init.svo_real_time_mode = False  # we pace playback ourselves, see main()
        else:
            init.camera_resolution = getattr(sl.RESOLUTION, depth_settings["cameraResolution"])
            init.camera_fps = depth_settings["cameraFps"]
        init.depth_mode = getattr(sl.DEPTH_MODE, depth_settings["mode"])
        init.depth_stabilization = depth_settings["stabilization"]
        init.coordinate_units = sl.UNIT.METER
        init.coordinate_system = sl.COORDINATE_SYSTEM.RIGHT_HANDED_Y_UP  # same as three.js

        self.cam = sl.Camera()
        err = self.cam.open(init)
        if err != sl.ERROR_CODE.SUCCESS:
            raise RuntimeError(f"Could not open {svo_path or 'the ZED camera'}: {err}")

        # Intrinsics of the rectified left image, at the resolution we send (before turning it).
        info = self.cam.get_camera_information(sl.Resolution(IMG_W, IMG_H))
        left = info.camera_configuration.calibration_parameters.left_cam
        self.sensor_intrinsics = (left.fx, left.fy, left.cx, left.cy)
        # Recorded frame rate, used to pace SVO playback. A live camera paces itself.
        self.fps = info.camera_configuration.fps if svo_path else None

        self.runtime = sl.RuntimeParameters()
        # Detected objects in the camera's frame (the page's), not the world's: with the IMU,
        # positional tracking would align the world with gravity.
        self.runtime.measure3D_reference_frame = sl.REFERENCE_FRAME.CAMERA
        self.image = sl.Mat()
        self.depth = sl.Mat()
        self.set_depth_settings(depth_settings)

        self.detection = None  # (model, masks) enabled, None when detection is off
        self.detection_runtime = sl.ObjectDetectionRuntimeParameters()
        self.objects = sl.Objects()
        native = info.camera_configuration.resolution
        self.native_size = (native.width, native.height)  # of the 2D boxes and masks
        self.box_scale = (IMG_W / native.width, IMG_H / native.height)

    def set_depth_settings(self, settings):
        """Applies the settings that don't need a reopen, from the next grab."""
        self.runtime.confidence_threshold = settings["confidence"]
        self.runtime.texture_confidence_threshold = settings["textureConfidence"]
        self.runtime.enable_fill_mode = settings["fill"]
        self.runtime.remove_saturated_areas = settings["removeSaturated"]
        self.depth_size = DEPTH_RESOLUTIONS[settings["resolution"]]  # as the SDK computes it
        self.orientation = Orientation(settings["orientation"])

    # What the page gets: the images, their sizes and intrinsics, turned by the orientation.
    @property
    def image_size(self):
        return self.orientation.size(IMG_W, IMG_H)

    @property
    def sent_depth_size(self):
        return self.orientation.size(*self.depth_size)

    @property
    def intrinsics(self):
        return self.orientation.intrinsics(*self.sensor_intrinsics)

    def set_detection(self, settings):
        """Enables, changes or disables object detection, from the next grab.
        Returns None, or why detection couldn't start."""
        sl = self.sl
        self.detection_runtime.detection_confidence_threshold = settings["confidence"]
        detection = (settings["model"], settings["masks"]) if settings["enabled"] else None
        if detection == self.detection:
            return None
        if self.detection:
            self.cam.disable_object_detection()
            self.detection = None
        if not detection:
            return None
        model, masks = detection
        # Tracking objects across frames (stable ids, velocity) needs positional tracking.
        error = self.enable_tracking()
        if error:
            return error
        params = sl.ObjectDetectionParameters()
        params.detection_model = getattr(sl.OBJECT_DETECTION_MODEL, model)
        params.enable_tracking = True
        params.enable_segmentation = masks
        err = self.cam.enable_object_detection(params)
        if err != sl.ERROR_CODE.SUCCESS:
            return str(err)
        self.detection = detection
        return None

    def enable_tracking(self):
        """Positional tracking, which object tracking and floor detection need.
        Returns None, or why it couldn't start."""
        sl = self.sl
        if self.cam.is_positional_tracking_enabled():
            return None
        tracking = sl.PositionalTrackingParameters()
        tracking.set_as_static = True  # the camera doesn't move
        err = self.cam.enable_positional_tracking(tracking)
        return None if err == sl.ERROR_CODE.SUCCESS else f"positional tracking: {err}"

    def find_floor(self):
        """(plane, None) for the floor seen in the frame last grabbed, or (None, why not).
        plane: normal (unit, facing the camera), center, and bounds (the outline of the floor
        seen, a list of points), in meters in the camera's frame: like everything the SDK
        measures here, as runtime.measure3D_reference_frame is CAMERA."""
        sl = self.sl
        error = self.enable_tracking()
        if error:
            return None, error
        plane = sl.Plane()
        err = self.cam.find_floor_plane(plane, sl.Transform())
        if err != sl.ERROR_CODE.SUCCESS:
            return None, str(err)
        normal, center = plane.get_normal(), plane.get_center()
        if np.dot(normal, center) > 0:  # face the camera, at the origin
            normal = -normal
        turn = self.orientation.points
        return dict(
            normal=json_values(turn(normal)), center=json_values(turn(center)), bounds=json_values(turn(plane.get_bounds()))
        ), None

    def detect(self):
        """(objects, masks) for the frame last grabbed. objects: the objects detected (see
        object_info), None when detection is off. masks, with masks on: a video-size uint8 image,
        each pixel 1 + the index in `objects` of the object there (0 = none; where objects
        overlap, the later one), else None."""
        if not self.detection:
            return None, None
        self.cam.retrieve_objects(self.objects, self.detection_runtime)
        object_list = self.objects.object_list
        objects = [object_info(obj, self.box_scale, self.orientation) for obj in object_list]
        if not self.detection[1]:
            return objects, None
        width, height = self.native_size
        masks = np.zeros((height, width), np.uint8)
        for i, obj in enumerate(object_list[:255]):
            box = np.asarray(obj.bounding_box_2d, dtype=int).reshape(-1, 2)
            if not obj.mask.is_init() or len(box) != 4:
                continue
            # The mask covers the object's 2D box, from its top-left corner, at native resolution.
            mask = obj.mask.get_data()
            x, y = np.maximum(box[0], 0)
            h, w = min(mask.shape[0], height - y), min(mask.shape[1], width - x)
            if h > 0 and w > 0:
                masks[y:y + h, x:x + w][mask[:h, :w] > 0] = i + 1
        return objects, self.orientation.image(cv2.resize(masks, (IMG_W, IMG_H), interpolation=cv2.INTER_NEAREST))

    # The SVO frame last grabbed (None for a live camera), and going back to it:
    # the next grab returns the frame at the position set.
    def svo_position(self):
        return self.cam.get_svo_position() if self.svo else None

    def seek(self, position):
        if self.svo and position is not None:
            self.cam.set_svo_position(min(max(position, 0), self.cam.get_svo_number_of_frames() - 1))

    def regrab(self):
        """The last frame again (a new one for a live camera), e.g. with new settings while paused."""
        self.seek(self.svo_position())
        return self.grab()

    def grab(self):
        """(bgr, depth_m) of the next frame, turned upright, or None. In landscape, both are views
        into buffers the next grab reuses."""
        sl = self.sl
        err = self.cam.grab(self.runtime)
        if err == sl.ERROR_CODE.END_OF_SVOFILE_REACHED:
            self.cam.set_svo_position(0)
            return None
        if err != sl.ERROR_CODE.SUCCESS:
            return None
        self.cam.retrieve_image(self.image, sl.VIEW.LEFT, sl.MEM.CPU, sl.Resolution(IMG_W, IMG_H))
        self.cam.retrieve_measure(self.depth, sl.MEASURE.DEPTH, sl.MEM.CPU, sl.Resolution(*self.depth_size))
        bgr = self.image.get_data()[:, :, :3]  # BGRA -> BGR
        return self.orientation.image(bgr), self.orientation.image(self.depth.get_data())

    def close(self):
        self.cam.close()


def find_scenes(args):
    """Scene name -> function(depth_settings) that opens it, from the command-line arguments."""
    paths = []
    for arg in (a for a in args if not a.startswith("--")):
        paths += sorted(glob.glob(arg)) or [arg]  # PowerShell doesn't expand wildcards itself
    if not paths and "--live" not in args:
        # .svo2: what recent ZED SDKs record.
        paths = sorted(str(p) for pattern in ("*.svo", "*.svo2") for p in Path(__file__).parent.glob(pattern))
    scenes = {Path(p).stem: (lambda settings, p=p: ZedSource(p, settings)) for p in paths}
    if "--live" in args or not scenes:
        scenes = {LIVE_SCENE: lambda settings: ZedSource(None, settings), **scenes}
    return scenes


async def main():
    scenes = find_scenes(sys.argv[1:])
    print("Scenes:", ", ".join(scenes))
    scene = DEFAULT_SCENE if DEFAULT_SCENE in scenes and "--live" not in sys.argv else next(iter(scenes))
    depth_settings = dict(DEPTH_SETTINGS)
    detection_settings = dict(DETECTION_SETTINGS)
    detection_error = None  # why detection couldn't start, if it couldn't

    def open_source(name, settings):
        nonlocal detection_error
        opened = scenes[name](settings)
        detection_error = opened.set_detection(detection_settings)
        if detection_error:
            print(f"Object detection unavailable: {detection_error}")
        return opened

    source = open_source(scene, depth_settings)
    try:
        matting = Matting()
    except RuntimeError as e:
        print(f"People matting unavailable: {e}")
        matting = None
    matting_settings = dict(MATTING_SETTINGS)

    def make_info():
        width, height = source.image_size
        depth_w, depth_h = source.sent_depth_size
        return json.dumps(dict(
            width=width, height=height, depthWidth=depth_w, depthHeight=depth_h, **source.intrinsics,
            scenes=list(scenes), scene=scene, live=not source.svo, fps=source.fps, depth=depth_settings,
            matting=dict(available=matting is not None, **matting_settings),
            detection=dict(error=detection_error, **detection_settings),
        ))

    info = make_info()
    clients = set()
    playback = dict(playing=True, speed=1.0)
    # Changes asked by the page, applied between frames by the main loop.
    requested_scene = None
    requested_depth = None
    requested_detection = None
    requested_seek = None  # SVO frame
    requested_floor = False

    async def handler(ws):
        nonlocal requested_scene, requested_depth, requested_detection, requested_seek, requested_floor
        nonlocal matting_settings, info
        # Queued without waiting, like the frames: awaiting a send waits for the connection to
        # drain, which the frames broadcast meanwhile can keep from ever happening, and then this
        # handler would never read the page's messages. The page gets the info before any frame.
        websockets.broadcast([ws], info)
        clients.add(ws)
        try:
            async for message in ws:
                msg = json.loads(message)
                if msg.get("type") == "control":
                    playback["playing"] = bool(msg.get("playing", True))
                    playback["speed"] = min(max(float(msg.get("speed", 1.0)), 0.05), 4.0)
                elif msg.get("type") == "scene" and msg.get("name") in scenes:
                    requested_scene = msg["name"]
                elif msg.get("type") == "seek":
                    requested_seek = int(msg.get("position", 0))
                elif msg.get("type") == "floor":
                    requested_floor = True
                elif msg.get("type") == "depth":
                    requested_depth = update_depth_settings(
                        requested_depth or depth_settings, msg.get("settings", {})
                    )
                elif msg.get("type") == "matting":
                    matting_settings = update_matting_settings(matting_settings, msg.get("settings", {}))
                    send_info()
                elif msg.get("type") == "detection":
                    requested_detection = update_detection_settings(
                        requested_detection or detection_settings, msg.get("settings", {})
                    )
        finally:
            clients.discard(ws)

    matting_time = 0.0  # seconds spent matting, since the last stats

    def send_frame(frame):
        nonlocal matting_time
        if frame:
            bgr, depth_m = frame
            # Detection itself runs in grab(); this only reads its results.
            objects, object_masks = source.detect()
            matte = None
            if matting and matting_settings["enabled"]:
                start = time.perf_counter()
                # RVM gets the upright image: it finds people standing, not lying on their side.
                image_size = source.image_size
                size = source.orientation.size(*MATTING_INPUTS[matting_settings["input"]])
                small = bgr if size == image_size else cv2.resize(bgr, size, interpolation=cv2.INTER_AREA)
                matte = matting.run(small, matting_settings["ratio"])
                if size != image_size:
                    matte = cv2.resize(matte, image_size, interpolation=cv2.INTER_LINEAR)
                matting_time += time.perf_counter() - start
            message = encode_frame(source.svo_position(), bgr, depth_m, matte, objects, object_masks)
            # Skip pages that haven't taken the previous frame yet (e.g. a hidden tab):
            # queuing frames for them slows the bridge down for everyone.
            ready = [ws for ws in clients if ws.transport.get_write_buffer_size() < len(message)]
            websockets.broadcast(ready, message)

    def send_info():
        nonlocal info
        info = make_info()
        websockets.broadcast(clients, info)

    # No per-message compression: it's on by default, and deflating every frame cost about
    # 25 ms on this thread, for data that barely compresses (JPEG, noisy depth).
    async with websockets.serve(handler, "localhost", PORT, max_size=None, compression=None):
        print(f"Streaming {scene} on ws://localhost:{PORT}")
        frames, work, stats_start = 0, 0.0, time.perf_counter()
        next_frame = time.perf_counter()
        while True:
            if requested_scene is not None or requested_depth is not None:
                name = requested_scene or scene
                settings = requested_depth or depth_settings
                requested_scene = requested_depth = None
                reopen_keys = REOPEN_SETTINGS | (set() if source.svo else LIVE_REOPEN_SETTINGS)
                reopen = name != scene or any(settings[k] != depth_settings[k] for k in reopen_keys)
                if reopen:
                    camera = f", {settings['cameraResolution']} at {settings['cameraFps']} fps" if name == LIVE_SCENE else ""
                    print(f"Opening {name} ({settings['mode']}, stabilization {settings['stabilization']}{camera})...")
                    # Same scene: come back to the same frame, to compare settings.
                    position = source.svo_position() if name == scene else None
                    source.close()
                    try:
                        source, scene, depth_settings = open_source(name, settings), name, settings
                    except RuntimeError as e:
                        print(e)
                        source = open_source(scene, depth_settings)  # fall back to what we had
                    source.seek(position)
                    if matting:
                        matting.reset()
                else:
                    source.set_depth_settings(settings)
                    depth_settings = settings
                # New intrinsics or depth size: the page re-aligns its camera and resizes its textures.
                send_info()
                send_frame(source.regrab())  # show the change right away, even when paused
                next_frame = time.perf_counter()
                await asyncio.sleep(0)

            if requested_seek is not None:
                source.seek(requested_seek)
                requested_seek = None
                if matting:
                    matting.reset()  # its memory of past frames is from elsewhere in the video
                send_frame(source.grab())  # the frame sought, even when paused
                next_frame = time.perf_counter()
                await asyncio.sleep(0)

            if requested_floor:
                requested_floor = False
                plane, error = source.find_floor()
                frame = None
                # Tracking may not be ready yet: try on the next frames (the same one when paused).
                for _ in range(FLOOR_ATTEMPTS):
                    if plane:
                        break
                    frame = source.regrab() if not playback["playing"] else source.grab()
                    plane, error = source.find_floor()
                print("Floor plane found." if plane else f"Floor plane not found: {error}")
                websockets.broadcast(clients, json.dumps(dict(type="floor", plane=plane, error=error)))
                if frame:
                    send_frame(frame)
                next_frame = time.perf_counter()
                await asyncio.sleep(0)

            if requested_detection is not None:
                detection_settings, requested_detection = requested_detection, None
                wanted = (detection_settings["model"], detection_settings["masks"])
                if detection_settings["enabled"] and wanted != source.detection:
                    masks = " with masks" if detection_settings["masks"] else ""
                    print(f"Enabling object detection ({detection_settings['model']}{masks})...")
                detection_error = source.set_detection(detection_settings)
                if detection_error:
                    print(f"Object detection unavailable: {detection_error}")
                send_info()
                send_frame(source.regrab())
                next_frame = time.perf_counter()
                await asyncio.sleep(0)

            if not playback["playing"]:
                await asyncio.sleep(0.05)
                next_frame = time.perf_counter()
                continue
            start = time.perf_counter()
            # Grabbing on the event-loop thread is deliberate: from a worker thread,
            # pyzed ran about 40% slower here. Messages are handled between frames.
            frame = source.grab()
            send_frame(frame)
            await asyncio.sleep(0)  # let the event loop send frames and read messages

            frames += 1
            work += time.perf_counter() - start
            if time.perf_counter() - stats_start >= 5:
                elapsed = time.perf_counter() - stats_start
                print(
                    f"{frames / elapsed:.1f} fps sent, {work / frames * 1000:.0f} ms per frame of work"
                    f" (matting {matting_time / frames * 1000:.0f} ms)"
                )
                frames, work, stats_start = 0, 0.0, time.perf_counter()
                matting_time = 0.0

            if source.fps:
                # Pace against a fixed schedule rather than sleeping "the rest of this frame":
                # Windows sleeps overshoot by up to ~15 ms, and the schedule absorbs that.
                # If depth computation is slower than the schedule, playback runs as fast as it can.
                period = 1 / (source.fps * playback["speed"])
                next_frame += period
                now = time.perf_counter()
                if next_frame > now:
                    await asyncio.sleep(next_frame - now)
                elif now - next_frame > period:
                    next_frame = now  # too far behind: don't try to catch up in a burst


if __name__ == "__main__":
    asyncio.run(main())
