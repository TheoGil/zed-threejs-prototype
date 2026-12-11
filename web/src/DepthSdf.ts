import * as THREE from "three";

// Experiment: smooth, sharp occlusion edges from a signed distance field of the real depth.
//
// 1. Foreground mask: a depth pixel is foreground if its depth is known and closer than `threshold`.
// 2. Jump flooding (JFA): for every depth pixel, the nearest foreground pixel and the nearest
//    background pixel, in log2(MAX_STEP) + 1 passes.
// 3. SDF: R = signed distance to the mask's outline, in depth pixels (negative inside),
//    G = the depth of the nearest foreground pixel, B = the depth of the nearest background pixel.
// 4. Optional Gaussian blur of R only (separable, 2 passes): rounds off small bumps and corners.
//
// The composite samples R bilinearly at screen resolution and cuts at 0, so the outline is a
// smooth curve, and sharp. Inside it, the real depth is the foreground's (G); outside, the
// background's (B): a stair-step pixel never pokes out of the smooth outline.
// Everything is at depth resolution, in the depth texture's layout (top row first).

const MAX_STEP = 16; // the JFA's first step, in depth pixels: distances are exact up to about twice this
const MAX_BLUR = 8; // the blur kernel's reach, in depth pixels (radius * 2, at most)

const VERTEX = /* glsl */ `
  varying vec2 vUv;
  void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }`;

const COMMON = /* glsl */ `
  uniform sampler2D tDepth;
  uniform vec2 uSize; // depth size, in pixels
  uniform float uThreshold; // meters
  varying vec2 vUv;

  // The depth at a depth pixel (integer coordinates), in meters (0 = unknown).
  float depthAt(vec2 texel) { return texture2D(tDepth, (texel + 0.5) / uSize).r; }
  bool isForeground(float depth) { return depth > 0.0 && depth < uThreshold; }
  bool inside(vec2 texel) { return all(greaterThanEqual(texel, vec2(0.0))) && all(lessThan(texel, uSize)); }`;

// Seeds: RG = this pixel if foreground, BA = this pixel if background; -1 = none.
const SEED = /* glsl */ `
  ${COMMON}
  void main() {
    vec2 texel = floor(vUv * uSize);
    gl_FragColor = isForeground(depthAt(texel)) ? vec4(texel, -1.0, -1.0) : vec4(-1.0, -1.0, texel);
  }`;

// One JFA step: the nearest foreground and background seeds among the 9 pixels uStep away.
const JUMP = /* glsl */ `
  ${COMMON}
  uniform sampler2D tSeeds;
  uniform float uStep;
  void main() {
    vec2 texel = floor(vUv * uSize);
    vec4 best = vec4(-1.0);
    float bestForeground = 1e9;
    float bestBackground = 1e9;
    for (int y = -1; y <= 1; y++) {
      for (int x = -1; x <= 1; x++) {
        vec2 neighbor = texel + vec2(x, y) * uStep;
        if (!inside(neighbor)) continue;
        vec4 seeds = texture2D(tSeeds, (neighbor + 0.5) / uSize);
        if (seeds.x >= 0.0) {
          float d = distance(seeds.xy, texel);
          if (d < bestForeground) { bestForeground = d; best.xy = seeds.xy; }
        }
        if (seeds.z >= 0.0) {
          float d = distance(seeds.zw, texel);
          if (d < bestBackground) { bestBackground = d; best.zw = seeds.zw; }
        }
      }
    }
    gl_FragColor = best;
  }`;

// R = signed distance (depth pixels, negative inside), G = foreground depth, B = background depth.
const SDF = /* glsl */ `
  ${COMMON}
  uniform sampler2D tSeeds;
  const float FAR_AWAY = ${(MAX_STEP * 2).toFixed(1)}; // no seed found within the JFA's reach
  void main() {
    vec2 texel = floor(vUv * uSize);
    vec4 seeds = texture2D(tSeeds, vUv);
    float toForeground = seeds.x >= 0.0 ? distance(seeds.xy, texel) : FAR_AWAY;
    float toBackground = seeds.z >= 0.0 ? distance(seeds.zw, texel) : FAR_AWAY;
    // The outline runs halfway between a foreground pixel's center and a background pixel's.
    float sdf = toForeground == 0.0 ? 0.5 - toBackground : toForeground - 0.5;
    float foreground = seeds.x >= 0.0 ? depthAt(seeds.xy) : 0.0;
    float background = seeds.z >= 0.0 ? depthAt(seeds.zw) : 0.0;
    gl_FragColor = vec4(sdf, foreground, background, 1.0);
  }`;

// Gaussian blur of R along uDirection; G and B pass through.
const BLUR = /* glsl */ `
  ${COMMON}
  uniform sampler2D tSdf;
  uniform vec2 uDirection;
  uniform float uRadius; // the Gaussian's sigma, in depth pixels
  void main() {
    vec4 center = texture2D(tSdf, vUv);
    if (uRadius <= 0.0) { gl_FragColor = center; return; }
    vec2 texel = floor(vUv * uSize);
    float sum = 0.0;
    float weights = 0.0;
    for (int i = -${MAX_BLUR}; i <= ${MAX_BLUR}; i++) {
      float offset = float(i);
      vec2 neighbor = clamp(texel + uDirection * offset, vec2(0.0), uSize - 1.0);
      float weight = exp(-0.5 * offset * offset / (uRadius * uRadius));
      sum += weight * texture2D(tSdf, (neighbor + 0.5) / uSize).r;
      weights += weight;
    }
    gl_FragColor = vec4(sum / weights, center.gba);
  }`;

export class DepthSdf {
  readonly params = { threshold: 3, blur: 1 }; // meters, depth pixels
  private readonly uniforms = {
    tDepth: new THREE.Uniform<THREE.Texture | null>(null),
    uSize: new THREE.Uniform(new THREE.Vector2(1, 1)),
    uThreshold: new THREE.Uniform(this.params.threshold),
  };
  private readonly seed = this.pass(SEED, {});
  private readonly jump = this.pass(JUMP, { tSeeds: new THREE.Uniform(null), uStep: new THREE.Uniform(1) });
  private readonly sdf = this.pass(SDF, { tSeeds: new THREE.Uniform(null) });
  private readonly blur = this.pass(BLUR, {
    tSdf: new THREE.Uniform(null),
    uDirection: new THREE.Uniform(new THREE.Vector2()),
    uRadius: new THREE.Uniform(0),
  });
  private readonly scene = new THREE.Scene();
  private readonly camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
  private readonly quad = new THREE.Mesh(new THREE.PlaneGeometry(2, 2));
  // Ping-pong targets: each pass reads one and writes the other.
  private targets = [this.target(1, 1), this.target(1, 1)];

  constructor() {
    this.quad.frustumCulled = false;
    this.scene.add(this.quad);
  }

  // The depth size.
  setSize(width: number, height: number) {
    this.targets.forEach((target) => target.setSize(width, height));
    this.uniforms.uSize.value.set(width, height);
  }

  // Runs every pass on `depth` (meters, top row first). Returns the SDF texture (see above).
  render(renderer: THREE.WebGLRenderer, depth: THREE.Texture): THREE.Texture {
    this.uniforms.tDepth.value = depth;
    this.uniforms.uThreshold.value = this.params.threshold;
    let [read, write] = this.targets;
    const run = (material: THREE.ShaderMaterial) => {
      this.quad.material = material;
      renderer.setRenderTarget(write);
      renderer.render(this.scene, this.camera);
      [read, write] = [write, read];
    };

    run(this.seed);
    for (let step = MAX_STEP; step >= 1; step /= 2) {
      this.jump.uniforms.tSeeds.value = read.texture;
      this.jump.uniforms.uStep.value = step;
      run(this.jump);
    }
    this.sdf.uniforms.tSeeds.value = read.texture;
    run(this.sdf);
    this.blur.uniforms.uRadius.value = Math.min(this.params.blur, MAX_BLUR / 2);
    for (const direction of [new THREE.Vector2(1, 0), new THREE.Vector2(0, 1)]) {
      this.blur.uniforms.tSdf.value = read.texture;
      this.blur.uniforms.uDirection.value = direction;
      run(this.blur);
    }
    renderer.setRenderTarget(null);
    return read.texture;
  }

  private pass(fragmentShader: string, uniforms: Record<string, THREE.IUniform>) {
    return new THREE.ShaderMaterial({
      vertexShader: VERTEX,
      fragmentShader,
      uniforms: { ...this.uniforms, ...uniforms },
      depthTest: false,
      depthWrite: false,
    });
  }

  private target(width: number, height: number) {
    return new THREE.WebGLRenderTarget(width, height, {
      type: THREE.FloatType,
      format: THREE.RGBAFormat,
      minFilter: THREE.NearestFilter,
      magFilter: THREE.NearestFilter,
      depthBuffer: false,
    });
  }
}
