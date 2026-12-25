'use strict';

const test = require('node:test');
const assert = require('node:assert');
const Module = require('module');
const { parsePush } = require('../lib/push');

// The device class needs only the base class from Homey.
const load = Module._load;
Module._load = function homeyStub(request, ...rest) {
  return request === 'homey' ? { Device: class {}, env: {} } : load.call(this, request, ...rest);
};
const PowerStationDevice = require('../drivers/power_station/device');

Module._load = load;

const NOW = Date.UTC(2026, 11, 25, 20, 0, 0);
const stamp = (ms, zoneHours = 8) => new Date(ms + zoneHours * 3600000).toISOString().slice(0, 19).replace('T', ' ');
const payload = (at, extra = {}) => ({
  allFieldIsNull: false, timestamp: stamp(at), powerPvIn: '0', powerGridIn: '176', powerAcOut: '173', powerDcOut: '0', acSwitch: '1', ...extra,
});

test('reads the powers and the age of a push in any time zone', () => {
  for (const zone of [8, -3, 0, 5.75]) {
    const push = parsePush(payload(NOW, { timestamp: stamp(NOW - 5000, zone) }), NOW);
    assert.deepStrictEqual(push, { at: NOW - 5000, pvIn: 0, gridIn: 176, acOut: 173, dcOut: 0, ac: true });
  }
});

test('a push that is incomplete or cannot be placed in time is not used', () => {
  assert.strictEqual(parsePush(null, NOW), null);
  assert.strictEqual(parsePush(payload(NOW, { allFieldIsNull: true }), NOW), null);
  assert.strictEqual(parsePush(payload(NOW, { powerAcOut: null }), NOW), null);
  assert.strictEqual(parsePush(payload(NOW, { timestamp: undefined }), NOW), null);
  assert.strictEqual(parsePush(payload(NOW - 5 * 60000), NOW), null);
  assert.strictEqual(parsePush(payload(NOW + 60000), NOW), null);
  assert.strictEqual(parsePush(payload(NOW, { acSwitch: null }), NOW).ac, null);
});

// A device that has just read the cloud, on node's mocked clock.
function newDevice(t) {
  t.mock.timers.enable({ apis: ['setTimeout', 'Date'], now: NOW });
  const values = {
    'measure_power': 0, 'measure_power.pv_in': 0, 'measure_power.grid_in': 100, 'measure_power.ac_out': 100, 'measure_power.dc_out': 0, 'onoff.ac': true,
  };
  const device = Object.assign(new PowerStationDevice(), {
    homey: { setTimeout, clearTimeout, app: { outputChangedTrigger: { trigger: async () => {} } } },
    log: () => {},
    error: (err) => { throw err; },
    getSetting: () => null,
    hasCapability: (id) => id in values,
    getCapabilityValue: (id) => values[id],
    setCapabilityValue: async (id, value) => { values[id] = value; },
    polls: 0,
    restartPolling() { this.polls += 1; this._lastPollStart = Date.now(); },
    _online: true,
    _lastPollStart: NOW,
    _reportedFnCodes: new Set(['PVAllTotalPower', 'GridAllTotalPower', 'ACLoadAllTotalPower', 'DCLoadAllTotalPower']),
  });
  device._resetStats();
  // In steps: inside one big tick, Date already shows its end to every timer that fires.
  const tick = (ms) => { for (let left = ms; left > 0; left -= 500) t.mock.timers.tick(Math.min(500, left)); };
  return { device, values, tick };
}
const settle = () => new Promise((r) => setImmediate(r));

test('shows the powers of a push at once and reads the cloud once a minute', async (t) => {
  const { device, values, tick } = newDevice(t);
  tick(3000); // pushes are never exactly in step with the cloud reads
  for (let i = 0; i < 12; i++) {
    tick(10000);
    device.onCloudNotification(payload(Date.now() - 1000, { powerGridIn: String(200 + i) }));
    await settle();
    assert.strictEqual(values['measure_power.grid_in'], 200 + i);
  }
  assert.strictEqual(values.measure_power, 211 - 173);
  assert.ok(device.polls >= 1 && device.polls <= 2, `${device.polls} reads in two minutes`);
});

test('a notification without readings still reads the cloud right away', (t) => {
  const { device, tick } = newDevice(t);
  tick(10000);
  device.onCloudNotification(payload(Date.now() - 1000));
  device.onCloudNotification(null);
  tick(2000);
  assert.strictEqual(device.polls, 1);
});

test('late pushes and an unexpected 0 W are not shown', async (t) => {
  const { device, values, tick } = newDevice(t);
  tick(5000);
  device.onCloudNotification(payload(NOW - 8000));
  await settle();
  assert.strictEqual(values['measure_power.grid_in'], 100);
  assert.strictEqual(device.polls, 0);
  device.onCloudNotification(payload(Date.now(), { powerGridIn: '0', powerAcOut: '0' }));
  await settle();
  assert.strictEqual(values['measure_power.grid_in'], 100);
  tick(2000);
  assert.strictEqual(device.polls, 1); // the cloud decides
});

test('the AC switch follows a push, but not one from around a command', async (t) => {
  const { device, values, tick } = newDevice(t);
  tick(10000);
  device._lastCommandAt = Date.now();
  tick(2000);
  device.onCloudNotification(payload(Date.now(), { acSwitch: '0' }));
  await settle();
  assert.strictEqual(values['onoff.ac'], true);
  tick(10000);
  device.onCloudNotification(payload(Date.now(), { acSwitch: '0' }));
  await settle();
  assert.strictEqual(values['onoff.ac'], false);
});

test('a model whose powers do not come from deviceStates keeps reading right away', async (t) => {
  const { device, values, tick } = newDevice(t);
  device._reportedFnCodes = new Set(['SOC']);
  tick(10000);
  device.onCloudNotification(payload(Date.now()));
  await settle();
  assert.strictEqual(values['measure_power.grid_in'], 100);
  tick(2000);
  assert.strictEqual(device.polls, 1);
});
