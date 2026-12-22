import {readBankField} from './elyseLiveProjection';

// Native small and large arrows in frame 0 of the beamline VI. Phase is
// clamped at 180 by the VI, despite the old panel's 360-degree caption.
export function targetLimits(row) {
  const direct = row.commandLine === 'direct';
  if (direct && row.index === 1) return {min:0, max:120, small:0.1, step:1, wheel:5, digits:1};
  if (direct && row.index === 2) return {min:0, max:180, small:1, step:5, wheel:5, digits:0};
  const max = (direct ? [0,7,8] : [0,1,2,3,6]).includes(row.index) ? 16 : 5;
  return {min:-max, max, small:0.01, step:0.1, wheel:1, digits:2};
}

const epsilon = 1e-6;
const same = (a,b) => Math.abs(a-b) < epsilon;
export function wheelChoices(row) {
  const {step} = targetLimits(row);
  if (step === 5) return [1,5];
  if (step === 1) return [0.1,0.5,1,5];
  return [0.01,0.05,0.1,1];
}
export function validateTarget(row, value) {
  const {min,max,small} = targetLimits(row);
  if (!Number.isFinite(value) || value < min-epsilon || value > max+epsilon ||
    !same(Math.round(value / small) * small, value)) {
    throw new Error(`Use ${min} to ${max} ${row.unit} in increments of ${small}.`);
  }
}

export async function followElyseTarget({row, start, target, sequence, telemetry, checkpoint, range,
  onRange = () => {}, turn = work => work(), expectedSession,
  progress, now = Date.now, sleep = ms => new Promise(resolve => setTimeout(resolve, ms))}) {
  const {small, step} = targetLimits(row);
  validateTarget(row, start);
  validateTarget(row, target());
  const prefix = 'magnets.' + row.commandLine + '.' + row.index + '.';
  const session = await turn(async () => {
    checkpoint();
    return sequence([prefix + 'increase', prefix + 'decrease']);
  });
  if (expectedSession && expectedSession !== session) throw new Error('SuperVision session changed.');
  if (!session) throw new Error('SuperVision session unavailable.');
  let known = start, fine = null, verifyToggle = false;
  const read = async () => {
    checkpoint();
    const payload = await telemetry();
    checkpoint();
    const sample = readBankField(payload, row.consigne.bank, row.consigne.index, 'number');
    if (payload.server_state !== 'ON' || sample.quality !== 'FRESH') throw new Error('No fresh Elyse setpoint.');
    validateTarget(row, sample.value);
    return sample.value;
  };
  // A turn covers one VI event and its readback. Other targets get the next turn.
  const advance = async () => {
    if (!same(await read(), known)) throw new Error('Setpoint changed elsewhere. Check before continuing.');
    const goal = target();
    validateTarget(row, goal);
    if (same(known, goal)) return true;
    const direction = Math.sign(goal - known);
    const distance = Math.abs(goal - known);
    // The VI exposes a toggle, not an absolute range command. Infer its
    // position on a requested move that has room for either arrow size.
    const needsFine = distance + epsilon < step;
    if (fine === null && needsFine) {
      if (range?.session !== session || !same(range.at, known) || ![1,10].includes(range.mode)) {
        const error = new Error('Check X1/X10 in SuperVision. Select the current mode, then retry.');
        error.needsRange = true;
        throw error;
      }
      fine = range.mode === 1 ? small : step;
    }
    const toggle = needsFine && fine === step;
    const large = !verifyToggle && fine === small && !needsFine;
    const operation = prefix + (toggle ? 'range' : (direction > 0 ? 'increase' : 'decrease') + (large ? '_large' : ''));
    const retarget = new Error('Target changed');
    const guard = () => {
      checkpoint();
      if (!same(target(), goal)) throw retarget;
    };
    try {
      guard();
      await sequence([operation], session, guard);
    } catch (error) {
      if (error === retarget) return false;
      throw error;
    }
    if (toggle) {
      // DISPATCHED is not a readback. A range change must leave Consigne
      // unchanged. Check again and verify the next fine arrow before any >>.
      fine = small;
      verifyToggle = true;
      await sleep(175);
      return false;
    }
    const deadline = now() + 5000;
    while (true) {
      const observed = await read();
      const moved = direction * (observed - known);
      if (!same(moved, 0)) {
        const valid = fine === null ? same(moved, small) || same(moved, step) : same(moved, large ? step : fine);
        if (!valid) throw new Error('Unexpected change. Check setpoint and X1/X10.');
        if (fine === null) fine = same(moved, small) ? small : step;
        known = observed;
        verifyToggle = false;
        onRange({session, mode:fine === small ? 1 : 10, at:known});
        progress(known);
        break;
      }
      if (now() >= deadline) throw new Error('Click not confirmed. Check the setpoint before retrying.');
      await sleep(175);
    }
    return false;
  };
  while (true) {
    if (await turn(advance) && same(known, target())) return known;
  }
}
