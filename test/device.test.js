'use strict';

const test = require('node:test');
const assert = require('node:assert');
const Module = require('module');

// The driver extends Homey.Device, which only exists on Homey.
const realLoad = Module._load;
Module._load = function load(request, ...rest) {
  if (request === 'homey') return { Device: class {}, env: { BLUETTI_CLIENT_SECRET: 's', BLUETTI_APP_KEY: 'k' } };
  return realLoad.call(this, request, ...rest);
};
const HomeBatteryDevice = require('../drivers/home_battery/device');

Module._load = realLoad;

// Runs _applyLastAlive on a stand-in device and returns what it set.
async function applyLastAlive(data) {
  const set = {};
  const backups = [];
  const device = {
    detailedLog: false,
    log() {},
    async _set(capability, value) { set[capability] = value; },
    async _updateBackup(args) { backups.push(args); },
    getCapabilityValue(capability) { return set[capability] ?? null; },
  };
  await HomeBatteryDevice.prototype._applyLastAlive.call(device, data);
  return { set, backups };
}

test('EP760 last report: battery power is PV + grid - AC out, powerFeedBack (a copy of the grid power) is not subtracted', async () => {
  // Shape of the EP760 report: powerFeedBack repeats powerGridIn.
  const { set, backups } = await applyLastAlive({
    timestamp: 1766000000000,
    allFieldIsNull: false,
    batterySoc: 64,
    powerPvIn: '1200',
    powerGridIn: '800',
    powerAcOut: '450',
    powerDcOut: null,
    powerFeedBack: '800',
    batteryVoltage: '52.1',
    batterySoh: '100',
    pvTotalEnergy: '1234.5',
  });
  assert.strictEqual(set.measure_power, 1200 + 800 - 450);
  assert.strictEqual(set['measure_power.grid_in'], 800);
  assert.strictEqual(set.measure_battery, 64);
  assert.deepStrictEqual(backups, [{ soc: 64, load: 450, onBattery: false, bluettiMinutes: null }]);
});

test('last report: DC output is subtracted when reported, discharging is negative', async () => {
  const { set, backups } = await applyLastAlive({
    batterySoc: 40, powerPvIn: 0, powerGridIn: 0, powerAcOut: 300, powerDcOut: 20, powerFeedBack: 0,
  });
  assert.strictEqual(set.measure_power, -320);
  assert.strictEqual(set['measure_power.dc_out'], 20);
  assert.strictEqual(backups[0].onBattery, true);
});
