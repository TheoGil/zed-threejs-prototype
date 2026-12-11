#include <packing>

uniform sampler2D tColor;
uniform sampler2D tDepth;
uniform sampler2D tVirtualColor;
uniform sampler2D tVirtualDepth;


uniform float uCameraNear;
uniform float uCameraFar;
uniform float uDepthNear;
uniform float uDepthFar;
uniform float uDebugView;

// SDF experiment (see DepthSdf.ts): R = signed distance (depth pixels, negative inside the
// foreground), G = foreground depth, B = background depth. Depth size, top row first.
uniform sampler2D tSdf;
uniform vec2 uSdfSize;

varying vec2 vUv;

// The SDF's signed distance at this pixel, and the foreground or background depth on that side of
// the outline, in meters, all bilinearly interpolated (the texture is nearest-filtered). Safe for
// the depths: G only ever holds foreground depths, B background ones, so a blend never mixes a
// person with the wall behind them. Within the foreground, the depth is then a continuous surface,
// and where virtual content passes through it, the intersection is a smooth line too.
float getSdf(out float realDepth) {
  vec2 uv = vec2(vUv.x, 1.0 - vUv.y); // the depth layout
  vec2 position = uv * uSdfSize - 0.5;
  vec2 base = floor(position);
  vec2 f = position - base;
  vec2 last = uSdfSize - 1.0;
  vec4 s00 = texture2D(tSdf, (clamp(base, vec2(0.0), last) + 0.5) / uSdfSize);
  vec4 s10 = texture2D(tSdf, (clamp(base + vec2(1.0, 0.0), vec2(0.0), last) + 0.5) / uSdfSize);
  vec4 s01 = texture2D(tSdf, (clamp(base + vec2(0.0, 1.0), vec2(0.0), last) + 0.5) / uSdfSize);
  vec4 s11 = texture2D(tSdf, (clamp(base + vec2(1.0, 1.0), vec2(0.0), last) + 0.5) / uSdfSize);
  vec4 blended = mix(mix(s00, s10, f.x), mix(s01, s11, f.x), f.y);
  float sdf = blended.r;
  // Blending with an unknown depth (0) would give a false, nearer one: use the nearest pixel there.
  vec4 smallest = min(min(s00, s10), min(s01, s11));
  vec4 nearest = texture2D(tSdf, uv);
  if (sdf < 0.0) realDepth = smallest.g > 0.0 ? blended.g : nearest.g;
  else realDepth = smallest.b > 0.0 ? blended.b : nearest.b;
  return sdf;
}

// The virtual scene's depth in meters, or -1 where nothing virtual is drawn.
float getVirtualViewZ() {
  float d = texture2D(tVirtualDepth, vUv).r;
  return d < 1.0 ? -perspectiveDepthToViewZ(d, uCameraNear, uCameraFar) : -1.0;
}

vec3 getColor() {
  return texture2D(tColor, vUv).rgb;
}

float getDepth() {
  // tDepth is flipped vertically
  vec2 flippedUVs = vec2(vUv.x, 1.0 - vUv.y);

  // tDepth is in RedFormat, only need to sample red channel
  float depth = texture2D(tDepth, flippedUVs).r;
  
  // depth is in meters, remap to desired range [uDepthNear, uDepthFar] clamped between [0, 1]
  depth = clamp((depth - uDepthNear) / (uDepthFar - uDepthNear), 0.0, 1.0);
  
  return 1.0 - depth;
}

vec3 getVirtualColor() {
  return texture2D(tVirtualColor, vUv).rgb;
}

float getVirtualDepth() {
  float d = texture2D(tVirtualDepth, vUv).r;
  float viewZ = -perspectiveDepthToViewZ(d, uCameraNear, uCameraFar); // meters, positive

  return 1.0 - clamp((viewZ - uDepthNear) / (uDepthFar - uDepthNear), 0.0, 1.0);
}

void main() {
  if (uDebugView == 1.0) {
    // Video color
    gl_FragColor = vec4(getColor(), 1.0);
  } else if (uDebugView == 2.0) {
    // Video depth
    gl_FragColor = vec4(vec3(getDepth()), 1.0);
  } else if (uDebugView == 3.0) {
    // Composite depth
    gl_FragColor = vec4(vec3(max(getDepth(), getVirtualDepth())), 1.0);
  } else if (uDebugView == 4.0) {
    // Composite, SDF edges: hidden where the real depth on this side of the outline is closer.
    float realDepth;
    getSdf(realDepth);
    float virtualZ = getVirtualViewZ();
    bool hidden = realDepth > 0.0 && realDepth < virtualZ;
    gl_FragColor = vec4(virtualZ > 0.0 && !hidden ? getVirtualColor() : getColor(), 1.0);
  } else if (uDebugView == 5.0) {
    // SDF mask: the foreground (closer than the threshold) tinted red over the video.
    float realDepth;
    float sdf = getSdf(realDepth);
    gl_FragColor = vec4(mix(getColor(), vec3(1.0, 0.0, 0.0), sdf < 0.0 ? 0.5 : 0.0), 1.0);
  } else {
    // Composite
    float depth = getDepth(); 
    float virtualDepth = getVirtualDepth(); 
    vec3 color = getColor();
    
    if (virtualDepth >= depth) {
      color = getVirtualColor();
    }

    gl_FragColor = vec4(color, 1.0);
  }
}
