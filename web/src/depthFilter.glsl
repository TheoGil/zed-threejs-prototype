// Depth filter experiment: an edge-preserving (bilateral) filter on the ZED depth, at depth
// resolution, before the occlusion test. Its output has the same layout as tDepth (top row first).
//
// Each depth pixel becomes the weighted average of its neighbors' depths. A neighbor's weight is
// the product of two Gaussians:
// - spatial: how far it is, in depth pixels (uSpatialSigma): how wide the smoothing reaches;
// - range: how different its depth is, in meters (uRangeSigma): neighbors much nearer or farther
//   (across an outline, e.g. a person in front of a wall) get almost no weight, so outlines don't
//   blur, while the noise within a surface (a few cm) is averaged out.
// Unknown (0) and too-far depths are left as they are, and never averaged in.

uniform sampler2D tDepth;
uniform float uSpatialSigma; // depth pixels; 0 = no filtering
uniform float uRangeSigma; // meters

varying vec2 vUv;

const int MAX_REACH = 6; // 2 spatial sigmas, at most
const float TOO_FAR = 60.0; // meters: beyond the ZED's range (sent as 65.535)

void main() {
  vec2 size = vec2(textureSize(tDepth, 0));
  vec2 texel = floor(vUv * size);
  float center = texture2D(tDepth, (texel + 0.5) / size).r;
  if (center <= 0.0 || center >= TOO_FAR || uSpatialSigma <= 0.0) {
    gl_FragColor = vec4(center, 0.0, 0.0, 1.0);
    return;
  }

  int reach = min(int(ceil(2.0 * uSpatialSigma)), MAX_REACH);
  float sum = 0.0;
  float weights = 0.0;
  for (int y = -MAX_REACH; y <= MAX_REACH; y++) {
    if (y < -reach || y > reach) continue;
    for (int x = -MAX_REACH; x <= MAX_REACH; x++) {
      if (x < -reach || x > reach) continue;
      vec2 neighbor = clamp(texel + vec2(x, y), vec2(0.0), size - 1.0);
      float depth = texture2D(tDepth, (neighbor + 0.5) / size).r;
      if (depth <= 0.0 || depth >= TOO_FAR) continue;
      float distance2 = float(x * x + y * y);
      float difference = depth - center;
      float weight = exp(
        -distance2 / (2.0 * uSpatialSigma * uSpatialSigma)
        - difference * difference / (2.0 * uRangeSigma * uRangeSigma)
      );
      sum += weight * depth;
      weights += weight;
    }
  }
  // The center itself always counts (weight 1), so weights > 0.
  gl_FragColor = vec4(sum / weights, 0.0, 0.0, 1.0);
}
