'use strict';

// Readings carried by a real-time notification (messageType DEVICE_REALTIME_STATUS). Field meanings
// from bluetti-community/bluetti-home-assistant, compared there with deviceStates.
// Not used: batterySoc (trails deviceStates), chgFullTime (held the time to empty), dcSwitch (null).

// Pushes arrive up to ~20 s after their timestamp; older or future ones cannot be placed in time.
const MAX_AGE_MS = 2 * 60000;
const MAX_AHEAD_MS = 10000;
const ZONE_STEP_MS = 15 * 60000;

// "2026-11-14 21:48:41" names no time zone (UTC+8 was seen, but not for every account). Zones are
// whole quarters of an hour, so the rest of the difference with this clock is the push's age.
function pushTime(timestamp, now) {
  const match = /^(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d)$/.exec(String(timestamp || ''));
  if (!match) return null;
  const [year, month, ...rest] = match.slice(1).map(Number);
  const difference = now - Date.UTC(year, month - 1, ...rest);
  const age = difference - Math.round(difference / ZONE_STEP_MS) * ZONE_STEP_MS;
  return age > MAX_AGE_MS || age < -MAX_AHEAD_MS ? null : now - age;
}

function toWatts(value) {
  if (value === undefined || value === null || value === '') return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

// { at, pvIn, gridIn, acOut, dcOut, ac } or null when the push cannot stand for a cloud read.
function parsePush(payload, now = Date.now()) {
  if (!payload || typeof payload !== 'object' || String(payload.allFieldIsNull) === 'true') return null;
  const [pvIn, gridIn, acOut, dcOut] = [payload.powerPvIn, payload.powerGridIn, payload.powerAcOut, payload.powerDcOut].map(toWatts);
  const at = pushTime(payload.timestamp, now);
  if (at === null || [pvIn, gridIn, acOut, dcOut].includes(null)) return null;
  const ac = { 0: false, 1: true }[String(payload.acSwitch)];
  return { at, pvIn, gridIn, acOut, dcOut, ac: ac === undefined ? null : ac };
}

module.exports = { parsePush };
