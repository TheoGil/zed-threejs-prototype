import * as THREE from "three";

// The bridge's address; override with ?ws=ws://host:port in the page URL.
const WS_URL =
  new URLSearchParams(location.search).get("ws") ?? "ws://localhost:8765";

const NEAR = 0.05; // meters
const FAR = 50;
const VIDEO_DISTANCE = FAR * 0.9; // the video plane sits just inside the far plane

// The info the bridge sends on connect and after each scene or settings change (see bridge.py).
// Only the fields used here.
interface StreamInfo {
  width: number; // color image size, in pixels
  height: number;
  depthWidth: number; // depth map size, in pixels
  depthHeight: number;
  fx: number; // intrinsics of the color image, in pixels
  fy: number;
  cx: number;
  cy: number;
}

// Binary frame message (see bridge.py): [kind: uint8][flags: uint8][position: uint32]
// [depth: uint16 mm, depthWidth * depthHeight] then optional blocks, each [length: uint32][bytes],
// in this order: objects, object masks, matte (by flag), then the color JPEG until the end.
const HEADER_BYTES = 6;
const HAS_MATTE = 1;
const HAS_OBJECTS = 2;
const HAS_OBJECT_MASKS = 4;
const NO_POSITION = 0xffffffff; // a live camera's frames have no SVO position

import VERTEX_SHADER from "./vertex.glsl?raw";
import FRAGMENT_SHADER from "./fragment.glsl?raw";
import DEPTH_FILTER_SHADER from "./depthFilter.glsl?raw";
import { Pane } from "tweakpane";

// const SETTINGS = {
//   view: 0,
// };

// Minimal test case: the ZED color video, full screen, seen through a camera matching the ZED's
// left lens, and the ZED depth as a texture (meters, 0 = unknown, 65.535 = too far).
export class App {
  private readonly renderer = new THREE.WebGLRenderer({ antialias: true });
  private readonly scene = new THREE.Scene();
  private readonly camera = new THREE.PerspectiveCamera();
  private readonly colorTexture = new THREE.Texture();
  private depthTexture: THREE.DataTexture | null = null; // replaced when the depth size changes
  private readonly videoPlane: THREE.Mesh<THREE.PlaneGeometry, THREE.Material>;
  private info: StreamInfo | null = null;
  // The latest frame received, uploaded to the textures by the render loop.
  private pending: { image: HTMLImageElement; depthMm: Uint16Array } | null =
    null;
  private decoding = false;

  private socket: WebSocket | null = null;
  // frame: the SVO frame shown (-1 for a live camera). goTo: the frame "Go to frame" seeks to.
  private readonly playback = { playing: true, frame: -1, goTo: 0 };

  private virtualScene = new THREE.Scene();
  private virtualRenderTarget = new THREE.WebGLRenderTarget(1, 1, {
    depthTexture: new THREE.DepthTexture(),
    samples: 4,
  });

  private tweakpane = new Pane();

  // Depth filter experiment (see depthFilter.glsl): one full-screen pass at depth resolution.
  private depthFilterTarget = new THREE.WebGLRenderTarget(1, 1, {
    type: THREE.FloatType,
    format: THREE.RedFormat,
    minFilter: THREE.NearestFilter,
    magFilter: THREE.NearestFilter,
    depthBuffer: false,
  });
  private depthFilterMaterial = new THREE.ShaderMaterial({
    vertexShader: VERTEX_SHADER,
    fragmentShader: DEPTH_FILTER_SHADER,
    uniforms: {
      tDepth: new THREE.Uniform<THREE.Texture | null>(null),
      uSpatialSigma: new THREE.Uniform(2),
      uRangeSigma: new THREE.Uniform(0.05),
    },
  });
  private depthFilterScene = new THREE.Scene().add(
    new THREE.Mesh(new THREE.PlaneGeometry(2, 2), this.depthFilterMaterial),
  );
  private depthFilterCamera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);

  private shaderMaterial = new THREE.ShaderMaterial({
    fragmentShader: FRAGMENT_SHADER,
    vertexShader: VERTEX_SHADER,
    uniforms: {
      tColor: new THREE.Uniform(this.colorTexture),
      tDepth: new THREE.Uniform(this.depthTexture),
      uCameraNear: new THREE.Uniform(NEAR),
      uCameraFar: new THREE.Uniform(FAR),
      uDepthNear: new THREE.Uniform(0.5),
      uDepthFar: new THREE.Uniform(7.0),
      uDebugView: new THREE.Uniform(0.0),
      tVirtualColor: new THREE.Uniform(this.virtualRenderTarget.texture),
      tVirtualDepth: new THREE.Uniform(this.virtualRenderTarget.depthTexture),
      // SDF edges experiment (view 4, see fragment.glsl).
      uSdfOn: new THREE.Uniform(true),
      uSdfSmoothing: new THREE.Uniform(0),
      uSdfErode: new THREE.Uniform(0),
      uSdfBias: new THREE.Uniform(0.05),
      uSdfMaskDepth: new THREE.Uniform(3),
      // Depth filter experiment (view 6, and the SDF test's input when on).
      tFilteredDepth: new THREE.Uniform(this.depthFilterTarget.texture),
      uDepthFilterOn: new THREE.Uniform(false),
    },
  });

  constructor() {
    this.renderer.setPixelRatio(window.devicePixelRatio);
    document.body.appendChild(this.renderer.domElement);

    // this.colorTexture.colorSpace = THREE.SRGBColorSpace;
    this.videoPlane = new THREE.Mesh(
      new THREE.PlaneGeometry(1, 1),
      this.shaderMaterial,
    );
    this.videoPlane.renderOrder = -1; // behind everything
    this.videoPlane.visible = false; // until the first info
    this.camera.add(this.videoPlane); // follows the camera, filling its view
    this.scene.add(this.camera);

    this.connect();
    window.addEventListener("resize", () => this.resize());
    this.resize();
    this.renderer.setAnimationLoop(() => this.render());

    // Setup virtual scene
    [
      {
        matrix: [
          0.99998, 0.00599, 0.00025, 0, 0, 0.04219, -0.99902, 0, -0.006, 0.999,
          0.04219, 0, -2.5593, -1.46703, -3.66858, 1,
        ],
        width: 3.13706,
        height: 3.43222,
        thickness: 0.02,
        color: "#3fff54",
      },
      {
        matrix: [
          0.99998, 0.006, 0.00018, 0, 0, 0.02909, -1.00002, 0, -0.006, 1,
          0.02909, 0, 1.45201, -1.26035, -3.33551, 1,
        ],
        width: 4.62407,
        height: 3.00472,
        thickness: 0.02,
        color: "#ff2f2f",
      },
    ].forEach((plane) => {
      const geometry = new THREE.BoxGeometry(
        plane.width,
        plane.height,
        plane.thickness,
      ).translate(0, 0, 1);

      const material = new THREE.MeshBasicMaterial({
        color: new THREE.Color().setStyle(plane.color),
      });

      const mesh = new THREE.Mesh(geometry, material);
      mesh.matrixAutoUpdate = false;
      mesh.matrix.fromArray(plane.matrix);

      this.virtualScene.add(mesh);
    });

    const size = new THREE.Vector2();
    this.renderer.getDrawingBufferSize(size);
    this.virtualRenderTarget.setSize(size.x, size.y);

    const viewFolder = this.tweakpane.addFolder({ title: "🖼️ View" });
    viewFolder
      .addBinding(
        {
          view: 0,
        },
        "view",
        {
          options: {
            composite: 0,
            "composite (SDF edges)": 4,
            "SDF mask": 5,
            "video rgb": 1,
            "video depth": 2,
            "filtered depth": 6,
            "composite depth": 3,
          },
        },
      )
      .on("change", (e) => {
        this.shaderMaterial.uniforms.uDebugView.value = e.value;
      });

    // SDF edges experiment (views 4 and 5, see fragment.glsl).
    const { uSdfOn, uSdfSmoothing, uSdfErode, uSdfBias, uSdfMaskDepth } =
      this.shaderMaterial.uniforms;
    const sdfFolder = this.tweakpane.addFolder({ title: "🧪 SDF edges" });
    sdfFolder.addBinding(uSdfOn, "value", { label: "smooth edges" });
    // 0: the distance field alone. Up to 4 (the shader's MAX_SMOOTHING_REACH is 2 sigma).
    sdfFolder.addBinding(uSdfSmoothing, "value", {
      label: "smoothing (px)",
      min: 0,
      max: 4,
      step: 0.1,
    });
    sdfFolder.addBinding(uSdfErode, "value", {
      label: "erode (px)",
      min: -2,
      max: 3,
      step: 0.1,
    });
    sdfFolder.addBinding(uSdfBias, "value", {
      label: "bias (m)",
      min: 0,
      max: 0.5,
    });
    // The SDF mask view's depth where nothing virtual is drawn: white = real things closer.
    sdfFolder.addBinding(uSdfMaskDepth, "value", {
      label: "mask depth (m)",
      min: 0.5,
      max: 10,
    });

    // Depth filter experiment (see depthFilter.glsl).
    const depthFilterFolder = this.tweakpane.addFolder({
      title: "🧪 Depth filter",
    });
    depthFilterFolder.addBinding(
      this.shaderMaterial.uniforms.uDepthFilterOn,
      "value",
      { label: "filter (SDF edges)" },
    );
    depthFilterFolder.addBinding(
      this.depthFilterMaterial.uniforms.uSpatialSigma,
      "value",
      { label: "spatial (px)", min: 0, max: 3, step: 0.1 },
    );
    depthFilterFolder.addBinding(
      this.depthFilterMaterial.uniforms.uRangeSigma,
      "value",
      { label: "range (m)", min: 0.005, max: 0.5 },
    );

    // Playback: the bridge plays the SVO; the page tells it to pause, play, or show a frame.
    const playbackFolder = this.tweakpane.addFolder({ title: "⏩ Playback" });
    const playButton = playbackFolder
      .addButton({ title: "Pause" })
      .on("click", () => {
        this.playback.playing = !this.playback.playing;
        playButton.title = this.playback.playing ? "Pause" : "Play";
        this.sendControl();
        // The bridge may already have sent the next frame: show the one on screen again.
        if (!this.playback.playing && this.playback.frame >= 0)
          this.send({ type: "seek", position: this.playback.frame });
      });
    playbackFolder.addBinding(this.playback, "frame", {
      readonly: true,
      format: (v) => v.toFixed(0),
    });
    playbackFolder.addBinding(this.playback, "goTo", {
      label: "go to",
      min: 0,
      step: 1,
    });
    playbackFolder
      .addButton({ title: "Go to frame" })
      .on("click", () =>
        this.send({ type: "seek", position: this.playback.goTo }),
      );
  }

  // Sends a message to the bridge, if connected.
  private send(message: object) {
    if (this.socket?.readyState === WebSocket.OPEN)
      this.socket.send(JSON.stringify(message));
  }

  private sendControl() {
    this.send({ type: "control", playing: this.playback.playing, speed: 1 });
  }

  private connect() {
    const socket = new WebSocket(WS_URL);
    this.socket = socket;
    socket.binaryType = "arraybuffer";
    socket.onopen = () => this.sendControl(); // the page decides play / pause
    socket.onmessage = (e) => {
      if (typeof e.data === "string") {
        const message = JSON.parse(e.data);
        if (!("type" in message)) this.onInfo(message); // other text messages are replies
      } else if (this.info) {
        this.onFrame(e.data);
      }
    };
    socket.onclose = () => setTimeout(() => this.connect(), 1000);
  }

  // Projection from the intrinsics, video plane fitted to it, depth texture at the depth size.
  private onInfo(info: StreamInfo) {
    this.info = info;
    const { width: w, height: h, fx, fy, cx, cy } = info;

    // Pinhole projection matching the rectified ZED image (OpenGL convention).
    // prettier-ignore
    this.camera.projectionMatrix.set(
      (2 * fx) / w, 0,            1 - (2 * cx) / w,             0,
      0,            (2 * fy) / h, (2 * cy) / h - 1,             0,
      0,            0,            -(FAR + NEAR) / (FAR - NEAR), (-2 * FAR * NEAR) / (FAR - NEAR),
      0,            0,            -1,                           0,
    );
    this.camera.projectionMatrixInverse
      .copy(this.camera.projectionMatrix)
      .invert();

    // The image at VIDEO_DISTANCE: pixel (u, v) is at x = (u - cx) * d / fx, y = -(v - cy) * d / fy.
    const d = VIDEO_DISTANCE;
    this.videoPlane.scale.set((w * d) / fx, (h * d) / fy, 1);
    this.videoPlane.position.set(
      ((w / 2 - cx) * d) / fx,
      (-(h / 2 - cy) * d) / fy,
      -d,
    );
    this.videoPlane.visible = true;

    const { depthWidth, depthHeight } = info;
    if (
      this.depthTexture?.image.width !== depthWidth ||
      this.depthTexture?.image.height !== depthHeight
    ) {
      this.depthTexture?.dispose();
      const data = new Float32Array(depthWidth * depthHeight);
      this.depthTexture = new THREE.DataTexture(
        data,
        depthWidth,
        depthHeight,
        THREE.RedFormat,
        THREE.FloatType,
      );
      this.depthTexture.minFilter = this.depthTexture.magFilter =
        THREE.NearestFilter;
      this.shaderMaterial.uniforms.tDepth.value = this.depthTexture;
      this.depthFilterMaterial.uniforms.tDepth.value = this.depthTexture;
      this.depthFilterTarget.setSize(depthWidth, depthHeight);
      this.pending = null; // a frame at the old size
    }
    this.resize();
  }

  // Decodes a frame message; drops frames that arrive while the previous one is still decoding.
  private async onFrame(buffer: ArrayBuffer) {
    if (this.decoding) return;
    const { depthWidth, depthHeight } = this.info!;
    const flags = new Uint8Array(buffer, 1, 1)[0];
    const position = new DataView(buffer, 2, 4).getUint32(0, true);
    const depthCount = depthWidth * depthHeight;
    const depthMm = new Uint16Array(buffer, HEADER_BYTES, depthCount);
    let offset = HEADER_BYTES + depthCount * 2;
    for (const flag of [HAS_OBJECTS, HAS_OBJECT_MASKS, HAS_MATTE]) {
      if (flags & flag)
        offset += 4 + new DataView(buffer, offset, 4).getUint32(0, true);
    }
    const url = URL.createObjectURL(
      new Blob([new Uint8Array(buffer, offset)], { type: "image/jpeg" }),
    );
    const image = new Image();
    image.src = url;
    this.decoding = true;
    try {
      await image.decode();
      this.pending = { image, depthMm };
      this.playback.frame = position === NO_POSITION ? -1 : position;
    } catch {
      // a broken image: skip the frame
    } finally {
      URL.revokeObjectURL(url);
      this.decoding = false;
    }
  }

  // Fits the canvas to the window while keeping the video's aspect ratio.
  private resize() {
    const aspect = this.info ? this.info.width / this.info.height : 16 / 9;
    const width = Math.min(window.innerWidth, window.innerHeight * aspect);
    this.renderer.setSize(Math.floor(width), Math.floor(width / aspect));

    const size = new THREE.Vector2();
    this.renderer.getDrawingBufferSize(size);
    this.virtualRenderTarget.setSize(size.x, size.y);
  }

  private render() {
    this.renderer.setRenderTarget(this.virtualRenderTarget);
    this.renderer.render(this.virtualScene, this.camera);
    this.renderer.setRenderTarget(null);

    const frame = this.pending;
    if (
      frame &&
      this.depthTexture &&
      frame.depthMm.length === this.depthTexture.image.data!.length
    ) {
      this.pending = null;
      this.colorTexture.image = frame.image;
      this.colorTexture.needsUpdate = true;
      const depth = this.depthTexture.image.data as Float32Array;
      for (let i = 0; i < depth.length; i++)
        depth[i] = frame.depthMm[i] * 0.001;
      this.depthTexture.needsUpdate = true;
    }

    // Every frame, even paused, so the filter's controls apply live.
    if (this.depthTexture) {
      this.renderer.setRenderTarget(this.depthFilterTarget);
      this.renderer.render(this.depthFilterScene, this.depthFilterCamera);
      this.renderer.setRenderTarget(null);
    }

    this.renderer.render(this.scene, this.camera);
  }
}
