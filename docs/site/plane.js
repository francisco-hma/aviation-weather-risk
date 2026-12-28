/* The airliner of the project page: a small mesh built here from its real proportions (metres, about the size of an A320; no airline, no brand) and one WebGL shader.
   AWR_PLANE(canvas) returns draw({ heading, roll, pitch, elev, shade, alt }) in radians, or null when the browser has no WebGL2. */
window.AWR_PLANE = (canvas) => {
  const gl = canvas.getContext("webgl2", { alpha: true, antialias: true, premultipliedAlpha: true }); if (!gl) return null;
  const V = [], I = []; // x forward, y starboard, z up · per vertex: position 3, normal 3, material 1, chord or lip position 1
  function grid(nu, nv, f, mat, wrap) {
    const base = V.length / 8, P = [], N = [], cols = wrap ? nv : nv + 1, at = (i, j) => i * cols + (wrap ? j % nv : j);
    for (let i = 0; i <= nu; i++) for (let j = 0; j < cols; j++) { P.push(f(i / nu, j / nv)); N.push([0, 0, 0]); }
    for (let i = 0; i < nu; i++) for (let j = 0; j < nv; j++) for (const t of [[at(i, j), at(i + 1, j), at(i, j + 1)], [at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)]]) {
      const [a, b, c] = t.map((k) => P[k]), u = [0, 1, 2].map((k) => b[k] - a[k]), v = [0, 1, 2].map((k) => c[k] - a[k]), n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
      for (const k of t) for (let q = 0; q < 3; q++) N[k][q] += n[q]; I.push(...t.map((k) => k + base));
    }
    P.forEach((p, k) => { const n = N[k], l = Math.hypot(...n) || 1; V.push(p[0], p[1], p[2], n[0] / l, n[1] / l, n[2] / l, mat, p[3] || 0); });
  }
  const mix = (a, b, t) => a + (b - a) * t, TAU = Math.PI * 2;
  const along = (S, u) => { const k = Math.min(S.length - 2, Math.floor(u * (S.length - 1))), t = u * (S.length - 1) - k; return S[k].map((a, i) => mix(a, S[k + 1][i], t)); };
  // body: nose at +17.5, tail at -19.5
  grid(72, 40, (u, v) => {
    const e = u < .4 ? .5 * (u / .4) ** 2 : u, x = u < .4 ? 17.5 - 11 * (u / .4) ** 1.8 : mix(6.5, -19.5, (u - .4) / .6), a = v * TAU; let r = 1.98, z = 0;
    const d = 17.5 - x; if (d < 6) { const q = 1 - d / 6; r *= Math.max(0, 1 - q ** 2.3) ** .56; z = -.55 * q * q; }
    if (x < -7) { const q = (-7 - x) / 12.5; r *= 1 - .9 * q ** 1.55; z = 1.25 * q ** 1.45; }
    return [x, r * Math.sin(a), z + r * 1.03 * Math.cos(a), e];
  }, 0, true);
  // wing-like parts: stations [leading edge x, y, z, chord, thickness, normal y, normal z]
  const foil = (S, mat, n, side) => grid(n, 26, (u, v) => {
    const [x, y, z, c, t, ny, nz] = along(S, u), w = Math.abs(v * 2 - 1), q = 1 - (1 - w) ** 1.9, k = w * w * .6 + q * .4, h = 5 * t * c * (.2969 * Math.sqrt(k) - .126 * k - .3516 * k * k + .2843 * k ** 3 - .1036 * k ** 4) * (v < .5 ? 1 : -.8);
    return [x - k * c, side * (y + ny * h), z + nz * h, k];
  }, mat, false);
  for (const s of [1, -1]) {
    foil([[6, 0, -1.15, 7.6, .13, 0, 1], [5.5, 1.9, -1.0, 7.0, .13, 0, 1], [3.2, 6.4, -.62, 4.2, .12, 0, 1], [.7, 11.4, -.12, 2.9, .11, 0, 1], [-1.85, 16.4, .42, 1.6, .1, 0, 1], [-2.2, 17.05, .8, 1.35, .1, -.6, .8], [-3.2, 17.5, 2.7, .6, .09, -1, .1]], 1, 42, s);
    foil([[-13.6, .2, 1.0, 3.9, .1, 0, 1], [-14, .9, 1.05, 3.6, .1, 0, 1], [-17.1, 6.2, 1.5, 1.35, .09, 0, 1]], 2, 14, s);
    const ring = (R, mat) => grid(R.length * 3, 28, (u, v) => { const [x, r] = along(R, u), a = v * TAU; return [x, s * 5.75 + r * Math.sin(a), -2.15 + r * Math.cos(a), u]; }, mat, true);
    ring([[5.75, 1.02], [5.85, 1.1], [5.5, 1.22], [4.2, 1.3], [2.8, 1.2], [1.5, .92]], 4); ring([[5.75, 1.02], [5.0, .98], [4.8, .96], [4.8, .3], [5.2, .02]], 5); ring([[1.6, .84], [1.0, .62], [.3, .5], [-.5, .06]], 6);
    foil([[4.3, 5.75, -1.2, 5.2, .07, 1, 0], [3.2, 5.75, -.55, 4.2, .07, 1, 0]], 2, 2, s);
  }
  foil([[-9.2, 0, 1.55, 8.6, .05, 1, 0], [-11.6, 0, 2.3, 6.1, .09, 1, 0], [-16.7, 0, 7.8, 2.2, .09, 1, 0]], 3, 18, 1);

  const vs = `#version 300 es
  in vec3 p, n; in vec2 m; uniform mat3 R; uniform float el, flat_, alt; out vec3 q, N; out vec2 M; out float D;
  void main() { vec3 w = R * p; if (flat_ > .5) w.z = -alt; float s = sin(el), c = cos(el); vec3 v = vec3(w.x, w.y * s + w.z * c, w.z * s - w.y * c), a = R * n;
    N = vec3(a.x, a.y * s + a.z * c, a.z * s - a.y * c); q = p; M = m; D = v.z; float k = 1. / (27. * (1. - v.z * .007)); gl_Position = vec4(v.xy * k, -v.z / 90., 1.); }`;
  const fs = `#version 300 es
  precision highp float; in vec3 q, N; in vec2 M; in float D; uniform float flat_, shade; out vec4 o;
  float line(float d, float w) { float f = fwidth(d); return 1. - smoothstep(w, w + f * 1.2, abs(d)); }
  float box(vec2 d, vec2 h, float r) { vec2 k = abs(d) - h + r; return length(max(k, 0.)) + min(max(k.x, k.y), 0.) - r; }
  float fill(float d) { return 1. - smoothstep(-fwidth(d), fwidth(d), d); }
  void main() {
    if (flat_ > .5) { o = vec4(0., 0., 0., shade); return; }
    vec3 n = normalize(N), c = vec3(.93, .945, .96), blue = vec3(.05, .27, .47), sky = vec3(.34, .71, .91), glow = vec3(0.); if (n.z < 0.) n = -n; float gl = .35, m = floor(M.x + .5), ay = abs(q.y);
    if (m < .5) {
      c = mix(vec3(.60, .66, .72), c, smoothstep(-1.12, -.98, q.z)); float t = q.x + q.z * 1.25; c = mix(c, sky, fill(t + 9.2) ); c = mix(c, blue, fill(t + 10.1));
      if (q.x > -11.4 && q.x < 12.3) { float x = mod(q.x, .74) - .37; c = mix(c, vec3(.05, .08, .13), fill(box(vec2(x, q.z - .5), vec2(.15, .23), .13)) * step(1., ay)); }
      for (int i = 0; i < 2; i++) { float d = box(vec2(q.x - (i == 0 ? 13.1 : -12.6), q.z - .32), vec2(.42, .92), .14); c = mix(c, vec3(.42, .48, .55), line(d, .025) * step(.8, ay)); }
      float up = q.z - (.42 + (16.2 - q.x) * .12), k = fill(box(vec2(q.x - 15.15, up - .28), vec2(.82, .3), .12)); k *= 1. - line(ay - .04, .035); k *= 1. - line(ay - .78, .04); k *= 1. - line(q.x - 14.9, .04) * step(.9, ay); c = mix(c, vec3(.03, .05, .09), k); gl = mix(gl, .9, k);
    } else if (m < 2.5) {
      c = vec3(.74, .78, .82); float w = m < 1.5 ? 1. : 0.; c = mix(vec3(.95), c, smoothstep(.04, .07, M.y)); gl = M.y < .06 ? .8 : .3;
      float f = line(M.y - .72, .006); if (w > .5) { f = max(f, step(.72, M.y) * max(line(ay - 6.4, .04), max(line(ay - 12.2, .04), line(ay - 15.8, .04)))); f = max(f, .5 * line(M.y - .17, .004)); f = max(f, step(.55, M.y) * step(M.y, .72) * .6 * max(line(ay - 8.3, .03), line(ay - 10.2, .03))); }
      c = mix(c, vec3(.36, .41, .47), f * .85); if (w > .5 && ay > 16.75) c = mix(c, blue, smoothstep(16.75, 16.85, ay)); if (w > .5 && ay > 16.3 && ay < 17.3 && M.y < .16) glow = q.y > 0. ? vec3(.1, .95, .45) : vec3(1., .16, .12);
    } else if (m < 3.5) { c = blue; float t = q.x + q.z * .62; c = mix(c, sky, fill(abs(t + 11.4) - .55)); c = mix(c, vec3(.93), fill(abs(t + 13.1) - .22)); c = mix(c, c * .6, line(M.y - .7, .006)); }
    else if (m < 4.5) { c = mix(vec3(.86, .89, .92), blue, smoothstep(.27, .29, M.y)); c = mix(c, sky, fill(abs(M.y - .8) - .025)); gl = .6; }
    else if (m < 5.5) { c = vec3(.07, .09, .12) + .10 * step(.6, M.y) * step(.5, fract(atan(q.z + 2.15, ay - 5.75) * 3.5)); gl = .1; } else { c = vec3(.42, .43, .45); gl = .8; }
    vec3 L = normalize(vec3(-.5, .62, .72)), H = normalize(L + vec3(0., 0., 1.)); float d = max(dot(n, L), 0.), fr = pow(1. - n.z, 3.);
    vec3 a = mix(vec3(.17, .22, .31), vec3(.44, .53, .64), n.y * .5 + .5); vec3 k = c * (a * .85 + vec3(1.04, .99, .92) * d * .72); k += gl * (pow(max(dot(n, H), 0.), 60.) * .9 + fr * vec3(.30, .42, .55) * .7); o = vec4(k + glow, 1.);
  }`;
  const sh = (t, s) => { const x = gl.createShader(t); gl.shaderSource(x, s); gl.compileShader(x); if (!gl.getShaderParameter(x, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(x)); return x; }, pr = gl.createProgram();
  gl.attachShader(pr, sh(gl.VERTEX_SHADER, vs)); gl.attachShader(pr, sh(gl.FRAGMENT_SHADER, fs)); gl.linkProgram(pr); gl.useProgram(pr);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(V), gl.STATIC_DRAW); gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(I), gl.STATIC_DRAW);
  [["p", 3, 0], ["n", 3, 12], ["m", 2, 24]].forEach(([k, s, o]) => { const a = gl.getAttribLocation(pr, k); gl.enableVertexAttribArray(a); gl.vertexAttribPointer(a, s, gl.FLOAT, false, 32, o); });
  const U = Object.fromEntries(["R", "el", "flat_", "alt", "shade"].map((k) => [k, gl.getUniformLocation(pr, k)])); gl.enable(gl.DEPTH_TEST); gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
  return ({ heading, roll = 0, pitch = 0, elev, shade = 0, alt = 0 }) => {
    const [ch, sn, cr, sr, cp, sp] = [Math.cos(heading), Math.sin(heading), Math.cos(roll), Math.sin(roll), Math.cos(pitch), Math.sin(pitch)];
    // columns: where the nose, the right wing and the fin point (roll > 0 lowers the right wing)
    const f = [ch * cp, sn * cp, sp], r0 = [sn, -ch, 0], u0 = [-ch * sp, -sn * sp, cp], r = r0.map((x, i) => x * cr - u0[i] * sr), u = u0.map((x, i) => x * cr + r0[i] * sr);
    gl.viewport(0, 0, canvas.width, canvas.height); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT); gl.uniformMatrix3fv(U.R, false, [...f, ...r, ...u]); gl.uniform1f(U.el, elev);
    if (shade > .01) { gl.uniform1f(U.flat_, 1); gl.uniform1f(U.shade, shade); gl.uniform1f(U.alt, alt); gl.drawElements(gl.TRIANGLES, I.length, gl.UNSIGNED_SHORT, 0); gl.clear(gl.DEPTH_BUFFER_BIT); }
    gl.uniform1f(U.flat_, 0); gl.drawElements(gl.TRIANGLES, I.length, gl.UNSIGNED_SHORT, 0);
  };
};
