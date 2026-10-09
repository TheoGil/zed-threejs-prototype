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

varying vec2 vUv;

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
