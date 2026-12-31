// "RCprobe's own settings": stored per browser, exported / imported as JSON, overridden by the
// options `rcprobe ui` was started with. Pure functions (tested in node).

export const SETTINGS_SCHEMA = 'rcprobe.ui-settings.v1';

export const DEFAULT_SETTINGS = Object.freeze({
  deviceMode: 'ideal',
  devicePatterns: '',
  convention: 'physical',
  mergeSubstrate: false,
  virtualConnect: 'all',
  floatingMetal: 'together',
  groundPatterns: '',
  powerPatterns: '',
  accuracy: 'coarse',
  autoR: true,
  rMaxRects: 0,                          // 0: the default of the backend
  cacheDir: '',
  viewerUrl: '',
  layerMap: '',
});

const list = (s) => String(s || '').split(/[\s,]+/).filter(Boolean);

/** Keep known keys with the right types; unknown keys and bad values fall back to the defaults. */
export function sanitize(input) {
  const out = Object.assign({}, DEFAULT_SETTINGS);
  const src = input && typeof input === 'object' ? (input.settings || input) : {};
  for (const [k, d] of Object.entries(DEFAULT_SETTINGS)) {
    if (!(k in src)) continue;
    const v = src[k];
    if (typeof d === 'boolean') out[k] = Boolean(v);
    else if (typeof d === 'number') { const n = Number(v); if (Number.isFinite(n) && n > 0) out[k] = n; }
    else if (Array.isArray(v)) out[k] = v.join(', ');
    else if (v != null) out[k] = String(v);
  }
  if (!['ideal', 'exclude', 'conductor'].includes(out.deviceMode)) out.deviceMode = 'ideal';
  if (!['physical', 'signoff'].includes(out.convention)) out.convention = 'physical';
  if (!['all', 'none'].includes(out.virtualConnect)) out.virtualConnect = 'all';
  if (!['together', 'separate'].includes(out.floatingMetal)) out.floatingMetal = 'together';
  if (!['coarse', 'fine'].includes(out.accuracy)) out.accuracy = 'coarse';
  return out;
}

/** Command-line options (from /ui-api/config) win over the stored settings. */
export function withCli(settings, config) {
  const s = Object.assign({}, settings);
  const o = (config && config.options) || {};
  const locked = [];
  if (o.deviceMode) { s.deviceMode = o.deviceMode; locked.push('deviceMode'); }
  if (o.devicePatterns) { s.devicePatterns = [].concat(o.devicePatterns).join(', '); locked.push('devicePatterns'); }
  if (o.virtualConnect != null && typeof o.virtualConnect === 'boolean') { s.virtualConnect = o.virtualConnect ? 'all' : 'none'; locked.push('virtualConnect'); }
  if (o.convention) { s.convention = o.convention; locked.push('convention'); }
  if (o.floatingMetal) { s.floatingMetal = o.floatingMetal; locked.push('floatingMetal'); }
  if (o['layerMap'] && typeof o['layerMap'] === 'string') { s['layerMap'] = o['layerMap']; locked.push('layerMap'); }
  if (config && config.cacheDir) { s.cacheDir = config.cacheDir; locked.push('cacheDir'); }
  if (config && config.viewer && config.viewer.mode === 'url' && config.viewer.url) { s.viewerUrl = config.viewer.url; locked.push('viewerUrl'); }
  return { settings: sanitize(s), locked };
}

/** Session options for POST /session (they change the indexed connectivity). */
export function sessionOptions(s, base) {
  const o = Object.assign({}, base || {});
  o.deviceMode = s.deviceMode;
  const pats = list(s.devicePatterns);
  if (pats.length) o.devicePatterns = pats; else delete o.devicePatterns;
  o.virtualConnect = s.virtualConnect !== 'none';
  if (s.convention === 'signoff') o.convention = 'signoff'; else delete o.convention;
  if (s.floatingMetal === 'separate') o.floatingMetal = 'separate'; else delete o.floatingMetal;
  if (s['layerMap']) o['layerMap'] = s['layerMap']; else delete o['layerMap'];
  return o;
}

/** Table options for POST /table (they change only the electrical evaluation / presentation). */
export function tableOptions(s) {
  const o = { accuracy: s.accuracy, autoR: !!s.autoR };
  if (Number(s.rMaxRects) > 0) o.rMaxRects = Number(s.rMaxRects);
  const classes = {};
  if (list(s.groundPatterns).length) classes.ground = list(s.groundPatterns);
  if (list(s.powerPatterns).length) classes.power = list(s.powerPatterns);
  if (Object.keys(classes).length) o.classes = classes;
  if (s.mergeSubstrate) o.mergeSubstrate = true;
  if (s.cacheDir) o.cacheDir = s.cacheDir;
  return o;
}

export function exportSettings(s) {
  return JSON.stringify({ schema: SETTINGS_SCHEMA, settings: sanitize(s) }, null, 2);
}

export function importSettings(textValue) {
  const doc = JSON.parse(textValue);
  if (doc && doc.schema && doc.schema !== SETTINGS_SCHEMA) throw new Error(`not an RCprobe settings file (schema ${doc.schema})`);
  return sanitize(doc);
}

/** One-line description of the conventions in force (detail notes, summary). */
export function describe(s) {
  return [
    `device interiors: ${s.deviceMode}${list(s.devicePatterns).length ? ` (+ cells ${list(s.devicePatterns).join(', ')})` : ''}`,
    `substrate: ${s.mergeSubstrate ? 'merged into ground' : 'reported separately'}`,
    `same-named pieces: ${s.virtualConnect === 'none' ? 'separate nets' : 'joined (virtual connect)'}`,
    ...(s.convention === 'signoff' ? ['counted as sign-off extractors do'] : []),
    ...(s.floatingMetal === 'separate' ? ['fill metal: every piece is a net of its own'] : []),
    `precision: ${s.accuracy}`,
    'gate regions (poly over diffusion) count as part of the device: channel capacitance is left to the device model, coupling of other wiring to the gate is included',
  ].concat(s['layerMap'] ? [`layer map: ${s['layerMap']}`] : []);
}
