// The SuperVision deviated line exposes arrows and an X1/X10 toggle.
// Frame 0 of the beam-line VI defines these ranges and 0.01/0.1/1 A steps.
const channels = [
  { id: 0, name: 'Quadrupole 1', limit: 16 },
  { id: 1, name: 'Quadrupole 2', limit: 16 },
  { id: 2, name: 'Triplet 2-1', limit: 16 },
  { id: 3, name: 'Triplet 2-2', limit: 16 },
  { id: 5, name: 'V4', limit: 5 },
];
const tolerance = 0.000001;
const equal = (first, second) => Math.abs(first - second) <= tolerance;
const actions = ['increase', 'decrease', 'increase_large', 'decrease_large', 'range'];
export const elyseOperation = (id, action) => `magnets.deviated.${id}.${action}`;
export const elyseOperations = channels.flatMap(({ id }) => actions.map(action => elyseOperation(id, action)));

export function makeElyseRestorePlan(saved, current) {
  if (!Array.isArray(saved) || !Array.isArray(current) || saved.length !== channels.length || current.length !== channels.length) {
    throw new Error('Five Elyse magnet setpoints are required.');
  }
  return channels.map(({ id, name, limit }) => {
    const target = saved.find(point => point.id === id);
    const start = current.find(point => point.id === id);
    if (target?.name !== name || start?.name !== name || ![target.value, start.value]
      .every(value => Number.isFinite(value) && Math.abs(value) <= limit + tolerance)) {
      throw new Error(`${name} setpoint or channel identity is invalid.`);
    }
    const delta = target.value - start.value;
    if (!equal(delta, Math.round(delta * 100) / 100)) {
      throw new Error(`${name} cannot reach the saved setpoint with 0.01 A steps.`);
    }
    return { id, name, limit, start: start.value, target: target.value };
  });
}

export async function restoreElyseSetpoints({ plan, read, command, checkpoint, report, now = Date.now,
  sleep = ms => new Promise(resolve => setTimeout(resolve, ms)) }) {
  const known = plan.map(({ start }) => start);
  const readValues = async () => {
    checkpoint();
    const actual = await read();
    checkpoint();
    return plan.map(({ id, name, limit }) => {
      const observed = actual.find(point => point.id === id && point.name === name)?.value;
      if (!Number.isFinite(observed) || Math.abs(observed) > limit + tolerance) {
        throw new Error(`${name} Elyse readback is unavailable.`);
      }
      return observed;
    });
  };
  const verify = async () => {
    if ((await readValues()).some((value, index) => !equal(value, known[index]))) {
      throw new Error('Elyse setpoints changed outside this restore.');
    }
  };

  const click = async (id, action) => {
    await verify();
    checkpoint();
    const operation = elyseOperation(id, action);
    try {
      await command(operation);
    } catch (error) {
      // Only a positively rejected admission can be resubmitted. A slow
      // physical response or a lost transport reply is never a rejection.
      if (error.notSubmitted !== true || error.uncertain) throw error;
      await sleep(250);
      await verify();
      checkpoint();
      await command(operation);
    }
  };
  const arrow = async (index, direction, coarse, expectedStep) => {
    const { id, name } = plan[index];
    const prior = known[index];
    await click(id, `${direction > 0 ? 'increase' : 'decrease'}${coarse ? '_large' : ''}`);
    const deadline = now() + 5000;
    do {
      const observed = await readValues();
      if (observed.some((value, row) => row !== index && !equal(value, known[row]))) {
        throw new Error('Another Elyse setpoint changed during restore.');
      }
      const moved = direction * (observed[index] - prior);
      if (!equal(moved, 0)) {
        const valid = expectedStep == null ? [0.01, 0.1].some(step => equal(moved, step)) : equal(moved, expectedStep);
        if (!valid) throw new Error(`${name} changed by an unexpected amount. Check X1/X10 and the current setpoint.`);
        known[index] = observed[index];
        return moved;
      }
      await sleep(180);
    } while (now() < deadline);
    throw new Error(`${name} did not confirm the arrow command. Check the current setpoint before retrying.`);
  };

  const pending = plan.map(({ target }, index) => !equal(known[index], target));
  const multipliers = plan.map(() => null);
  while (pending.some(Boolean)) {
    for (const [index, { id, name, limit, target }] of plan.entries()) {
      if (!pending[index]) continue;
      report(`Restoring Elyse · ${name}`);
      // Infer the unpublished multiplier from a fine arrow with room for either step.
      if (multipliers[index] === null) {
        const remaining = target - known[index];
        const direction = Math.sign(remaining);
        const room = limit - direction * known[index];
        const reverseRoom = limit + direction * known[index];
        const reverse = room < 0.1 - tolerance
          || (Math.abs(remaining) <= 0.1 + tolerance && reverseRoom >= 0.1 - tolerance);
        multipliers[index] = equal(await arrow(index, reverse ? -direction : direction, false, null), 0.1) ? 10 : 1;
        continue;
      }
      if (equal(known[index], target)) {
        if (multipliers[index] === 10) await click(id, 'range');
        pending[index] = false;
        continue;
      }
      const error = target - known[index];
      const magnitude = Math.abs(error);
      const mode = magnitude >= 1 - tolerance ? 10 : 1;
      if (multipliers[index] !== mode) {
        await click(id, 'range');
        multipliers[index] = mode;
        continue;
      }
      const coarse = magnitude >= 0.1 - tolerance;
      await arrow(index, Math.sign(error), coarse, (coarse ? 0.1 : 0.01) * mode);
    }
  }
  await verify();
}
