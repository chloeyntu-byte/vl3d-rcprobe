// Static 3D overlay pieces shared by the modes: links between two layout points, end dots.
// Everything is built once per result (no per-frame work) and lives in an api.overlay group the host
// removes when the mode ends.

/** Scale of overlay geometry: a fraction of the layout diagonal, in world units (≈ µm in x/y). */
export function overlayScale(api) {
  const info = api.layout.info();
  if (!info || !info.bounds) return 1;
  const b = info.bounds;
  return Math.hypot(b.maxX - b.minX, b.maxY - b.minY) || 1;
}

/** A cylinder from p0 to p1 (world Vector3s). */
export function segment(THREE, p0, p1, radius, material) {
  const dir = new THREE.Vector3().subVectors(p1, p0);
  const len = Math.max(dir.length(), 1e-6);
  const geo = new THREE.CylinderGeometry(radius, radius, len, 8, 1, false);
  const mesh = new THREE.Mesh(geo, material);
  mesh.position.copy(p0).addScaledVector(dir, 0.5);
  mesh.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), dir.normalize());
  return mesh;
}

export function dot(THREE, p, radius, material) {
  const mesh = new THREE.Mesh(new THREE.SphereGeometry(radius, 12, 8), material);
  mesh.position.copy(p);
  return mesh;
}

export function overlayMaterial(THREE, color, opacity = 0.95) {
  return new THREE.MeshBasicMaterial({ color, transparent: true, opacity, depthTest: true, depthWrite: false });
}

/** Remove and dispose every child of a group. */
export function clearGroup(group) {
  for (const child of [...group.children]) {
    group.remove(child);
    child.traverse((n) => {
      if (n.geometry) n.geometry.dispose();
      if (n.material) (Array.isArray(n.material) ? n.material : [n.material]).forEach((m) => m.dispose());
    });
  }
}

/**
 * Links between point pairs: [{ a:{x,y,zUm}, b:{x,y,zUm}, color, weight (0..1) }] -> meshes in `group`.
 * Width follows `weight` (thin .. 3x thin).
 */
export function drawLinks(api, group, links, { base = 0.0015 } = {}) {
  const THREE = api.THREE;
  clearGroup(group);
  const diag = overlayScale(api);
  const r0 = Math.max(diag * base, 0.02);
  for (const l of links) {
    const p0 = api.stack.toWorld(l.a.x, l.a.y, l.a.zUm);
    const p1 = api.stack.toWorld(l.b.x, l.b.y, l.b.zUm);
    const mat = overlayMaterial(THREE, l.color);
    const r = r0 * (1 + 2 * Math.max(0, Math.min(1, l.weight == null ? 0.5 : l.weight)));
    group.add(segment(THREE, p0, p1, r, mat));
    group.add(dot(THREE, p0, r * 1.9, mat));
    group.add(dot(THREE, p1, r * 1.9, mat));
  }
  api.requestRender();
}

const FAR = 36;                      // px

/**
 * How far to move labels up so that none covers another (pure; tested). `boxes`: [{ x, y, w, h }] with the point a label
 * belongs to at (x, y), y down, the label above it. Returns pixels up, one per label; earlier labels keep their place. `taken`: boxes
 * of other things to keep clear of where a small step does it, y at their lower edge.
 */
export function spreadUp(boxes, gap = 4, taken = []) {
  const placed = [];
  const others = taken.map(({ x, y, w, h }) => ({ x, bottom: y, w, h }));
  // from the lowest up: each label in the way is passed once, whatever the rounding
  const lift = (box, around) => {
    let bottom = box.y;
    for (const other of around.filter((o) => Math.abs(o.x - box.x) < (o.w + box.w) / 2 + gap).sort((a, b) => b.bottom - a.bottom)) {
      if (bottom > other.bottom - other.h - gap && bottom - box.h < other.bottom + gap) bottom = other.bottom - other.h - gap;
    }
    return bottom;
  };
  return boxes.map((box) => {
    const own = lift(box, placed);
    const clear = lift(box, [...placed, ...others]);
    // a label far from its place says less than one that covers a name
    const bottom = own - clear > FAR ? own : clear;
    placed.push({ x: box.x, bottom, w: box.w, h: box.h });
    return box.y - bottom;
  });
}

const ABOVE = 8;                     // a label ends this far above its point, where its pointer is

/** Lines from labels that had to move to the points they belong to: [{ x, y, up, color? }] in pixels of the picture (pure; tested). */
export const leaders = (boxes, ups) => boxes.map((box, i) => ({ x: box.x, y: box.y, up: ups[i], color: box.color })).filter(({ up }) => up > 3);

/**
 * Labels at 3D points that stay apart: placed when they are set and again when the camera comes to rest. A label that had to give way
 * keeps a line to its point, with a dot where that is. `set(list)` with [{ at, text, kind, color? }].
 */
export function createLabels(api, prefix) {
  let shown = [];
  let count = 0;
  let timer = 0;
  let sheet = null;                    // the lines; gone while the camera moves, since they are placed for one view
  const drawLeaders = (lines) => {
    sheet?.remove();
    sheet = null;
    const host = document.getElementById('viewport');
    if (!lines.length || !host) return;
    const node = (name, attributes) => { const made = document.createElementNS('http://www.w3.org/2000/svg', name); for (const [key, value] of Object.entries(attributes)) made.setAttribute(key, value); return made; };
    sheet = node('svg', { class: 'rcp-leaders', 'aria-hidden': 'true' });
    for (const { x, y, up, color } of lines) sheet.append(node('line', { x1: x, y1: y, x2: x, y2: y - up - ABOVE, ...(color ? { stroke: color } : {}) }), node('circle', { cx: x, cy: y, r: 3, ...(color ? { fill: color } : {}) }));
    host.append(sheet);
  };
  const place = () => {
    const camera = api.camera.object();
    const view = document.getElementById('scene')?.getBoundingClientRect();
    const boxes = shown.map(({ at, text, color }) => {
      const lines = text.split('\n');
      const p = api.stack.toWorld(at.x, at.y, at.zUm).project(camera);
      return { x: (p.x + 1) / 2 * (view?.width || 1000), y: (1 - p.y) / 2 * (view?.height || 600), w: 7 * Math.max(...lines.map((line) => line.length)) + 18, h: 15 * lines.length + 12, color };
    });
    // the viewer's names of modules and pins
    const taken = [...document.querySelectorAll('.screen-label')].map((node) => node.getBoundingClientRect()).filter((r) => r.width)
      .map((r) => ({ x: r.left - (view?.left || 0) + r.width / 2, y: r.bottom - (view?.top || 0) + ABOVE, w: r.width, h: r.height }));
    const ups = spreadUp(boxes, 4, taken);
    ups.forEach((up, i) => { const { color, ...label } = shown[i]; api.overlay.label(`${prefix}${i}`, { ...label, offsetPx: [0, -up] }); });
    drawLeaders(leaders(boxes, ups));
  };
  const off = api.on('camera:changed', () => { if (shown.length < 2) return; drawLeaders([]); clearTimeout(timer); timer = setTimeout(place, 250); });
  return {
    set(list) {
      shown = list;
      place();
      for (let i = shown.length; i < count; i += 1) api.overlay.remove(`${prefix}${i}`);
      count = shown.length;
    },
    destroy() { clearTimeout(timer); off(); drawLeaders([]); },
  };
}
