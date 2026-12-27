import test from 'node:test';
import assert from 'node:assert/strict';
import { FIELDS, GROUPS, MODEL_COMPARISON, PRESETS, number } from './traffic.js';

test('every preset supplies all six bounded traffic inputs', () => {
  for (const [name, preset] of Object.entries(PRESETS)) {
    for (const field of FIELDS) {
      assert.ok(Object.hasOwn(preset, field.key), `${name} is missing ${field.key}`);
      assert.ok(Number.isFinite(preset[field.key]), `${name} has invalid ${field.key}`);
      assert.ok(preset[field.key] >= field.min && preset[field.key] <= field.max,
        `${name} has out-of-range ${field.key}`);
    }
  }
});

test('traffic groups have display metadata for all expected classes', () => {
  assert.deepEqual(Object.keys(GROUPS).sort(),
    ['Free Flow', 'Moderate Congestion', 'Severe Congestion'].sort());
  for (const group of Object.values(GROUPS)) {
    assert.ok(group.label);
    assert.match(group.color, /^#[0-9a-f]{6}$/i);
  }
});

test('model comparison does not present unverified benchmark metrics as measured results', () => {
  assert.equal(MODEL_COMPARISON.length, 4);
  for (const model of MODEL_COMPARISON) {
    assert.match(model.metric, /validation pending/i);
    assert.ok(model.explanation.length > 30);
  }
});

test('number formatter handles missing values and rounds consistently', () => {
  assert.equal(number(null), '—');
  assert.equal(number(12.345, 2), '12.35');
  assert.equal(number(-0.0001, 2), '0');
});
