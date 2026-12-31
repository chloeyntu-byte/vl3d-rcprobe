// RCprobe's own window uses a copy of the viewer's UI kit.
import assert from 'node:assert/strict';
import test from 'node:test';
import { staleKit } from '../tools/sync_kit.mjs';

test('the kit of the window is the kit of the viewer', { skip: !process.env.VL3D_ROOT && 'set VL3D_ROOT to a viewer checkout' }, () => {
  assert.deepEqual(staleKit(process.env.VL3D_ROOT), [], 'run: node tools/sync_kit.mjs $VL3D_ROOT');
});
