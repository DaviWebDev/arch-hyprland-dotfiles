#version 300 es

precision highp float;

in vec2 v_texcoord;
uniform sampler2D tex;
out vec4 fragColor;

const float saturation = 1.40;

void main() {
    vec4 color = texture(tex, v_texcoord);

    float luminance = dot(
        color.rgb,
        vec3(0.2126, 0.7152, 0.0722)
    );

    vec3 rgb = mix(
        vec3(luminance),
        color.rgb,
        saturation
    );

    fragColor = vec4(clamp(rgb, 0.0, 1.0), color.a);
}
