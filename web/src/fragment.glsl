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

// SDF edges experiment: views 4 and 5.
uniform float uSdfMaskDepth; // meters: the depth view 5 tests where nothing virtual is drawn
uniform bool uSdfOn; // off: the nearest depth pixel's answer (the stair-steps), to compare
uniform float uSdfSmoothing; // the Gaussian's sigma, depth pixels; 0 = the distance field alone
uniform float uSdfErode; // depth pixels the occluders shrink by (negative: grow)
uniform float uSdfBias; // meters the real depth must be closer by to occlude

// Depth filter experiment (see depthFilter.glsl): view 6, and the SDF test's input when on.
uniform sampler2D tFilteredDepth;
uniform bool uDepthFilterOn;

varying vec2 vUv;

// The virtual scene's depth in meters, or -1 where nothing virtual is drawn.
float getVirtualViewZ() {
  float d = texture2D(tVirtualDepth, vUv).r;
  return d < 1.0 ? -perspectiveDepthToViewZ(d, uCameraNear, uCameraFar) : -1.0;
}

// --- SDF edges ---------------------------------------------------------------------------------
// Whether the real depth hides a virtual fragment at depth z, with smooth but sharp outlines.
//
// The occlusion test, "is the real depth closer than z?", is a yes/no answer per depth pixel:
// cutting along those answers gives the stair-steps. Instead, around the fragment:
// 1. Take the 4 depth pixels it sits between (like bilinear filtering): its "corners".
// 2. For each corner, the signed distance to the nearest depth pixel with the other answer, in
//    depth pixels: negative if the corner occludes, positive if not. (Half a pixel off, so the
//    outline runs halfway between an occluding pixel and a free one.)
// 3. Blend the 4 distances bilinearly, and cut at 0: hidden where below. A distance field changes
//    smoothly along a staircase, so the cut is a straight line along a diagonal staircase and a
//    smooth curve along a round one, and it's still a hard, aliased cut, not a blur.
// The threshold is the fragment's own depth, so this works for any real object, at any depth,
// and for intersections (virtual content passing through a real object).
// Cutting at -erode instead of 0 moves the outline inward, against stereo depth's fattening.
// Cost: fragments whose corners (and their neighbors, when eroding) all agree return early;
// the others read up to (2 * reach + 2)^2 depth pixels.
//
// Its limit: the distance field's 0 line *is* the staircase, only straightened where the steps
// are 1 pixel (45° diagonals). Longer, shallower staircases need smoothing: see smoothedHidden().

const int MAX_RADIUS = 4; // the erosion's reach, at most
const int MAX_SMOOTHING_REACH = 8; // 2 sigma, at most

// Whether the real depth at depth pixel 'texel' occludes depth z. Unknown depth (0) never does.
// The filtered depth when the depth filter is on (same size and layout as tDepth).
bool occludesAt(vec2 texel, float z) {
  vec2 size = vec2(textureSize(tDepth, 0));
  texel = clamp(texel, vec2(0.0), size - 1.0);
  vec2 uv = (texel + 0.5) / size;
  float real = uDepthFilterOn ? texture2D(tFilteredDepth, uv).r : texture2D(tDepth, uv).r;
  return real > 0.0 && real + uSdfBias < z;
}

// A corner's signed distance, from its answer and the distance to the nearest other answer.
float cornerSdf(bool occludes, float toOther, float far) {
  float d = min(toOther, far);
  return occludes ? 0.5 - d : d - 0.5;
}

// Smoothing: the answers around the fragment, averaged with Gaussian weights (1 = occludes,
// 0 = not), still cut sharply. Where the average is above one half, more of the neighborhood
// occludes than not, so the cut follows the outline averaged over about 'sigma' pixels: long
// staircases become smooth curves. The cost of smoothness: corners round off, and features
// thinner than about sigma (fingers, gaps) shrink or vanish.
// Eroding: across a straight edge the average goes from 0 to 1 like the Gaussian's cumulative
// distribution, so cutting at its value at erode / sigma moves the outline by 'erode' pixels.
// Cost: every virtual fragment reads up to (2 * reach + 2)^2 depth pixels (no early out).
bool smoothedHidden(vec2 position, float z) {
  float sigma = uSdfSmoothing;
  int reach = min(int(ceil(2.0 * sigma)), MAX_SMOOTHING_REACH);
  vec2 base = floor(position);
  float sum = 0.0;
  float weights = 0.0;
  for (int y = -MAX_SMOOTHING_REACH; y <= MAX_SMOOTHING_REACH + 1; y++) {
    if (y < -reach || y > reach + 1) continue;
    for (int x = -MAX_SMOOTHING_REACH; x <= MAX_SMOOTHING_REACH + 1; x++) {
      if (x < -reach || x > reach + 1) continue;
      vec2 texel = base + vec2(x, y);
      vec2 offset = texel - position;
      float weight = exp(-dot(offset, offset) / (2.0 * sigma * sigma));
      sum += weight * (occludesAt(texel, z) ? 1.0 : 0.0);
      weights += weight;
    }
  }
  // The Gaussian's cumulative distribution at erode / sigma (a logistic approximation).
  float cut = 1.0 / (1.0 + exp(-1.702 * uSdfErode / sigma));
  return sum / weights > cut;
}

bool sdfHidden(float z) {
  vec2 size = vec2(textureSize(tDepth, 0));
  // This fragment among the depth pixels (their centers on whole numbers), in the depth's layout.
  vec2 position = vec2(vUv.x, 1.0 - vUv.y) * size - 0.5;
  vec2 base = floor(position);
  vec2 f = position - base;

  if (!uSdfOn) return occludesAt(floor(position + 0.5), z);
  if (uSdfSmoothing > 0.0) return smoothedHidden(position, z);

  bool c00 = occludesAt(base, z);
  bool c10 = occludesAt(base + vec2(1.0, 0.0), z);
  bool c01 = occludesAt(base + vec2(0.0, 1.0), z);
  bool c11 = occludesAt(base + vec2(1.0, 1.0), z);

  // Early out: the 4 corners agree, and so do their neighbors within the erosion's reach:
  // all 4 distances have the same sign (and are far enough from the cut), so does their blend.
  bool same = c00 == c10 && c00 == c01 && c00 == c11;
  int reach = int(ceil(abs(uSdfErode)));
  for (int y = -MAX_RADIUS; y <= MAX_RADIUS + 1; y++) {
    if (!same || reach == 0) break;
    if (y < -reach || y > reach + 1) continue;
    for (int x = -MAX_RADIUS; x <= MAX_RADIUS + 1; x++) {
      if (x < -reach || x > reach + 1) continue;
      if (occludesAt(base + vec2(x, y), z) != c00) { same = false; break; }
    }
  }
  // (The other answer is then more than reach + 1 pixels away: |distance| > |erode|.)
  if (same) return c00;

  // The distance from each corner to the nearest depth pixel with the other answer, all 4 from
  // one pass over the window covering every corner's radius. Only the distances near the cut
  // matter (1 or about 1.4 pixels), so the radius only needs to cover the erosion's reach.
  int radius = min(max(1, reach), MAX_RADIUS);
  float d00 = 1e9;
  float d10 = 1e9;
  float d01 = 1e9;
  float d11 = 1e9;
  for (int y = -MAX_RADIUS; y <= MAX_RADIUS + 1; y++) {
    if (y < -radius || y > radius + 1) continue;
    for (int x = -MAX_RADIUS; x <= MAX_RADIUS + 1; x++) {
      if (x < -radius || x > radius + 1) continue;
      vec2 offset = vec2(x, y);
      bool occludes = occludesAt(base + offset, z);
      if (occludes != c00) d00 = min(d00, length(offset));
      if (occludes != c10) d10 = min(d10, length(offset - vec2(1.0, 0.0)));
      if (occludes != c01) d01 = min(d01, length(offset - vec2(0.0, 1.0)));
      if (occludes != c11) d11 = min(d11, length(offset - vec2(1.0, 1.0)));
    }
  }
  float far = float(radius) + 1.0; // no other answer within reach
  float sdf = mix(
    mix(cornerSdf(c00, d00, far), cornerSdf(c10, d10, far), f.x),
    mix(cornerSdf(c01, d01, far), cornerSdf(c11, d11, far), f.x),
    f.y);
  return sdf < -uSdfErode;
}
// -----------------------------------------------------------------------------------------------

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
  } else if (uDebugView == 6.0) {
    // Filtered depth: the depth filter's raw output, mapped like "video depth" (on or off).
    float depth = texture2D(tFilteredDepth, vec2(vUv.x, 1.0 - vUv.y)).r;
    gl_FragColor = vec4(vec3(1.0 - clamp((depth - uDepthNear) / (uDepthFar - uDepthNear), 0.0, 1.0)), 1.0);
  } else if (uDebugView == 5.0) {
    // SDF mask: white where the real depth hides, black where it doesn't, with the same edges as
    // view 4. Tested at the virtual content's depth where it's drawn, else at uSdfMaskDepth.
    float z = getVirtualViewZ();
    if (z <= 0.0) z = uSdfMaskDepth;
    gl_FragColor = vec4(vec3(sdfHidden(z) ? 1.0 : 0.0), 1.0);
  } else if (uDebugView == 4.0) {
    // Composite with SDF edges
    float z = getVirtualViewZ();
    vec3 color = getColor();
    if (z > 0.0 && !sdfHidden(z)) color = getVirtualColor();
    gl_FragColor = vec4(color, 1.0);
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
