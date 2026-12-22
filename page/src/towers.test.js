// The towers' hit test: what hover and click find.
import { expect, test } from 'bun:test';
import * as THREE from 'three';
import { kindOf, Towers } from './towers.js';

// An element that takes whatever the towers write on their tags.
const el = () => ({ style: { setProperty() {} }, classList: { toggle() {}, add() {}, remove() {} }, children: [{}, {}, {}, {}], append() {}, remove() {}, setAttribute() {}, querySelector: () => el(), offsetWidth: 10, offsetHeight: 10 });

test('a ray hits a tower that appeared after a frame with none', () => {
  globalThis.document = { createElement: el };
  const towers = new Towers(el());
  const view = { w: 1000, h: 800, project: () => ({ x: 500, y: 400, back: false }), free: () => ({ x0: 0, y0: 0, x1: 1000, y1: 800 }) };
  const hit = () => {
    const at = towers.top('here:alpha') ?? new THREE.Vector3();
    const ray = new THREE.Raycaster(new THREE.Vector3(at.x, 100, at.z), new THREE.Vector3(0, -1, 0));
    return towers.idAt(ray.intersectObject(towers.mesh)[0]?.instanceId);
  };
  expect(hit()).toBe(null);
  towers.sync({ rows: new Map([['here:alpha', { id: 'here:alpha', machine: 'here', name: 'alpha', state: 'idle', last: 100, work: 1000 }]]), failures: new Map(), watches: new Set(), unheard: new Map(), point: null }, 100, 100);
  towers.update(1, 1, 1, view, 100, null);
  expect(hit()).toBe('here:alpha');
  delete globalThis.document;
});

test('a quiet chat is drawn as a kind of its own', () => {
  expect(['idle', 'working', 'blocked', 'dead', 'quiet'].map(kindOf)).toEqual([0, 1, 2, 3, 4]);
});
