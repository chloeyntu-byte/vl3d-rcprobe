// Numbers as text for the detail area, the 3D labels and tooltips, with the rules of the tables (kit/format.js: units
// aF/fF/pF, mΩ/Ω/kΩ, nm/µm/mm, four significant digits), and small things every view uses.
import { cap, ohm, percent, text, um } from '../kit/format.js';

export { cap as fmtCap, ohm as fmtOhm, um as fmtUm };
export const capText = (fF) => text(cap(fF));
export const ohmText = (value) => text(ohm(value));
export const umText = (value) => text(um(value));
export const pctText = (share) => text(percent(share));

/** "RCP-E2005: terminals lie on …" */
export const errorText = (error) => `${error.code ? `${error.code}: ` : ''}${error.message}`;

/** Eight categorical colours that stay distinct on dark and light backgrounds. */
export const CATEGORICAL = ['#4e9bd4', '#f28e2b', '#59a14f', '#e15759', '#76b7b2', '#edc948', '#b07aa1', '#ff9da7'];

export function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
}
