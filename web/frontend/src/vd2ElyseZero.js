import workspace from './elyseSupervisionWorkspace.json';
import { readBankField } from './elyseLiveProjection';

// ZERO_V_SETPOINTS plus Focale, which needs separate VI arrows before 0 V.
const zeroBanks = {
  C6NI6703: [0, 1, 2, 3, 4, 5, 6, 7, 9],
  C7NI6703: [0, 1, 3, 4, 5, 6, 7, 8, 9],
};
const rows = Object.entries(workspace.lines).flatMap(([line, definition]) => definition.rows
  .filter(({consigne}) => zeroBanks[consigne.bank]?.includes(consigne.index))
  .map(({consigne, index, label}) => ({
    ...consigne, label, prefix: `magnets.${line}.${index}`, focale: line === 'direct' && index === 1,
    limit: consigne.bank === 'C6NI6703' ? 5 : 16,
  })));
const epsilon = 1e-6;
const equal = (a, b) => Math.abs(a - b) <= epsilon;
const needsStep = (value, i) => Math.abs(value) > (rows[i].focale ? 0 : 1) + epsilon;

export async function zeroElyseMagnets({telemetry, sequence, checkpoint, report, now = Date.now,
  sleep = ms => new Promise(resolve => setTimeout(resolve, ms))}) {
  if (new Set(rows.map(row => row.bank + '/' + row.index)).size !== 18 || rows.length !== 18
    || !rows.some(row => row.focale && row.bank === 'C7NI6703' && row.index === 5)) {
    throw new Error('Invalid Elyse 0 V channel map.');
  }
  const read = async () => {
    checkpoint();
    const payload = await telemetry();
    checkpoint();
    if (payload.server_state !== 'ON') throw new Error('Elyse telemetry unavailable.');
    return rows.map(({bank, index, label, limit, focale}) => {
      const {quality, value} = readBankField(payload, bank, index, 'number');
      if (quality !== 'FRESH' || !Number.isFinite(value)
        || (focale ? value < -epsilon || value > 120 + epsilon : Math.abs(value) > limit + epsilon)) {
        throw new Error(`${label} setpoint unavailable, stale or out of range.`);
      }
      return value;
    });
  };
  const known = await read();
  if (known.every(value => equal(value, 0))) return;
  const operations = ['magnets.zero'];
  const directions = known.map((value, i) => rows[i].prefix + (value > 0 ? '.decrease' : '.increase'));
  known.forEach((value, i) => {
    if (needsStep(value, i)) operations.push(directions[i] + '_large', rows[i].prefix + '.range');
  });
  const session = await sequence(operations);
  if (!session) throw new Error('SuperVision session unavailable.');
  const send = async operation => {
    const actual = await read();
    if (actual.some((value, i) => !equal(value, known[i]))) {
      throw new Error('Elyse setpoints changed outside zeroing. Check both lines.');
    }
    checkpoint();
    await sequence([operation], session, checkpoint);
  };
  // VI accepts one button event at a time. Interleave channels and confirm each
  // event before advancing. Only switch X1 to X10 after observing the small step.
  const started = new Set();
  while (known.some(needsStep)) {
    for (const [i, row] of rows.entries()) {
      if (!needsStep(known[i], i)) continue;
      report(`Elyse · ${row.label} · ${known[i].toFixed(2)} A → 0 A`);
      const step = row.focale ? 10 : 1;
      await send(directions[i] + '_large');
      const deadline = now() + 5000;
      while (true) {
        const actual = await read();
        if (actual.some((value, j) => j !== i && !equal(value, known[j]))) {
          throw new Error('Another Elyse setpoint changed during zeroing.');
        }
        const delta = Math.sign(known[i]) * (known[i] - actual[i]);
        if (!equal(delta, 0)) {
          const small = !equal(delta, Math.min(step, Math.abs(known[i])));
          if (small && (started.has(i) || !equal(delta, step / 10))) {
            throw new Error(`${row.label} unexpected step. Check X1/X10 and setpoint.`);
          }
          known[i] = actual[i];
          started.add(i);
          if (small && needsStep(known[i], i) && Math.abs(known[i]) > step / 10 + epsilon) {
            await send(row.prefix + '.range');
            await sleep(200);
          }
          break;
        }
        if (now() >= deadline) throw new Error(`${row.label} step not confirmed. Check setpoint before retrying.`);
        await sleep(200);
      }
    }
  }
  // A final native event handles residuals <= 1 A without crossing zero.
  report('Verifying Elyse 0 V · both lines');
  await send('magnets.zero');
  const deadline = now() + 10000;
  while (true) {
    const actual = await read();
    if (actual.every(value => equal(value, 0))) return;
    if (actual.some((value, i) => !equal(value, 0) && !equal(value, known[i]))) {
      throw new Error('Unexpected change after Elyse 0 V. Check both lines.');
    }
    if (now() >= deadline) throw new Error('Elyse 0 V dispatched. Zero setpoints could not be verified.');
    await sleep(250);
  }
}
