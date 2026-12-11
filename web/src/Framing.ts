import * as THREE from "three";
import type { Debug } from "./Debug";
import type { Feed } from "./Feed";
import type { ZedCamera } from "./ZedCamera";

// The aspect ratios the view can be cropped to (width / height). "video" keeps the video's own.
const ASPECTS = { "16:9": 16 / 9, "9:16": 9 / 16, "3:2": 3 / 2, "2:3": 2 / 3 };
type Aspect = "video" | keyof typeof ASPECTS;
const MAX_ZOOM = 4;

// The part of the video image shown, in image uv (0..1 from the top-left).
export interface ImageWindow {
  x: number;
  y: number;
  width: number;
  height: number;
}

// What part of the video the canvas shows: the largest centered window of the chosen aspect
// ratio, made smaller by the zoom. Everything follows it together, so virtual content stays
// aligned with the video: the camera projects onto that window, the video background shows it,
// and the shaders that read the video's textures (depth, matte, masks) at a screen pixel map
// that pixel into the image with uScreenToImage. It's rendered at the screen's resolution, so
// zooming costs nothing (the video itself is magnified, though).
// Controls (in the "Video" folder): aspect and zoom.
export class Framing {
  readonly params = { aspect: "video" as Aspect, zoom: 1 };
  // Screen uv (0..1 from the bottom-left) -> image uv (the same convention as the textures):
  // xy + screenUv * zw.
  readonly uniforms = { uScreenToImage: { value: new THREE.Vector4(0, 0, 1, 1) } };
  window: ImageWindow = { x: 0, y: 0, width: 1, height: 1 };
  aspect = 16 / 9; // of the canvas: the window's, in pixels
  private imageAspect = 16 / 9;

  constructor(
    private readonly camera: ZedCamera,
    private readonly feed: Feed,
    private readonly onChange: () => void, // the canvas must take the new aspect
  ) {}

  addControls(debug: Debug) {
    const ui = debug.folder("Video");
    if (!ui) return;
    ui.addBinding(this.params, "aspect", {
      options: { Video: "video", "16:9": "16:9", "9:16": "9:16", "3:2": "3:2", "2:3": "2:3" },
    }).on("change", () => this.update());
    ui.addBinding(this.params, "zoom", { min: 1, max: MAX_ZOOM, step: 0.01 }).on("change", () => this.update());
  }

  // Call with each info from the bridge: the video's size may have changed (orientation).
  setImageSize(width: number, height: number) {
    this.imageAspect = width / height;
    this.update();
  }

  private update() {
    const { aspect, zoom } = this.params;
    this.aspect = aspect === "video" ? this.imageAspect : ASPECTS[aspect];
    // The largest window of that aspect in the image (in uv, a width of 1 is imageAspect times
    // a height of 1), then zoomed in.
    let width = 1;
    let height = 1;
    if (this.aspect > this.imageAspect) height = this.imageAspect / this.aspect;
    else width = this.aspect / this.imageAspect;
    width /= zoom;
    height /= zoom;
    const x = (1 - width) / 2;
    const y = (1 - height) / 2;
    this.window = { x, y, width, height };

    this.uniforms.uScreenToImage.value.set(x, 1 - y - height, width, height);
    // The background draws the video texture with its offset and repeat (from the bottom-left).
    this.feed.video.offset.set(x, 1 - y - height);
    this.feed.video.repeat.set(width, height);
    this.camera.setWindow(this.window);
    this.onChange();
  }
}
