import * as THREE from "three";
import type { StreamInfo } from "./Bridge";
import type { ImageWindow } from "./Framing";

const NEAR = 0.05;
const FAR = 50;

// The ZED's left lens: at the origin, looking down -Z. The bridge uses a right-handed,
// Y-up frame in meters, same as three.js. All recordings share this camera.
// It shows a window of the image (see Framing): the whole image by default.
export class ZedCamera extends THREE.PerspectiveCamera {
  private info: StreamInfo | null = null;
  private window: ImageWindow = { x: 0, y: 0, width: 1, height: 1 };

  setIntrinsics(info: StreamInfo) {
    this.info = info;
    this.updateProjection();
  }

  setWindow(window: ImageWindow) {
    this.window = window;
    if (this.info) this.updateProjection();
  }

  // Pinhole projection matching the rectified ZED image (OpenGL convention), onto the window:
  // the window's edges are the canvas's.
  private updateProjection() {
    const { width, height, fx, fy, cx, cy } = this.info!;
    // The window, in image pixels.
    const x = this.window.x * width;
    const y = this.window.y * height;
    const w = this.window.width * width;
    const h = this.window.height * height;
    // prettier-ignore
    this.projectionMatrix.set(
      (2 * fx) / w, 0,            1 - (2 * (cx - x)) / w,       0,
      0,            (2 * fy) / h, (2 * (cy - y)) / h - 1,       0,
      0,            0,            -(FAR + NEAR) / (FAR - NEAR), (-2 * FAR * NEAR) / (FAR - NEAR),
      0,            0,            -1,                           0,
    );
    this.projectionMatrixInverse.copy(this.projectionMatrix).invert();
    // Not used for projection (the matrix above is), but TransformControls sizes its gizmo from it.
    this.fov = THREE.MathUtils.radToDeg(2 * Math.atan(h / (2 * fy)));
  }

  // The image uv (0..1 from the top-left) shown at screen uv (u, v) (0..1 from the top-left).
  screenToImage(u: number, v: number): [number, number] {
    const { x, y, width, height } = this.window;
    return [x + u * width, y + v * height];
  }

  // The point in the camera frame seen at image uv (u, v) (0..1 from the top-left), `depth` meters away.
  pixelToPoint(u: number, v: number, depth: number): THREE.Vector3 {
    const { width, height, fx, fy, cx, cy } = this.info!;
    const x = ((u * width - cx) * depth) / fx;
    const y = (-(v * height - cy) * depth) / fy;
    return new THREE.Vector3(x, y, -depth);
  }
}
