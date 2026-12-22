import {zeroElyseMagnets} from './vd2ElyseZero';

function setup() {
  const bank = name => ({ stale: false, age_seconds: 0.1, error: { status: false, code: 0 },
    lv_type: { type: 'Cluster', name, fields: Array(10).fill({ type: 'DBL' }) }, data: Array(10).fill(0) });
  const c6 = bank('C6NI6703'), c7 = bank('C7NI6703');
  c6.data[8] = 0.23;  // H5
  const telemetry = jest.fn(async () => ({server_state:'ON',snapshot:{publications:{C6NI6703:c6, C7NI6703:c7}}}));
  const moves = [];
  let time = 0;
  const command = jest.fn();
  const run = () => zeroElyseMagnets({
    telemetry, report:jest.fn(), checkpoint:jest.fn(), now:() => time, sleep:async ms => {time += ms;},
    sequence:async (operations,session) => {
      if (!session) return 'session-1';
      expect(session).toBe('session-1');
      moves.push(operations[0]);
      return command(operations[0]);
    },
  });
  return {c6, c7, run, command, telemetry, moves};
}

test('ramps both lines toward zero in turns, then sends one 0 V for small residuals only', async () => {
  const {c6,c7,run,command,moves} = setup();
  c6.data[2] = -2.29;
  c7.data[6] = 2.25;
  c7.data[5] = 19;
  command.mockImplementation(async op => {
    if (op === 'magnets.direct.1.decrease_large') c7.data[5] = Math.max(0, c7.data[5] - 10);
    else if (op === 'magnets.direct.5.increase_large') c6.data[2] += 1;
    else if (op === 'magnets.deviated.0.decrease_large') c7.data[6] -= 1;
    else if (op === 'magnets.zero') {
      expect(Math.abs(c6.data[2])).toBeLessThan(1);
      expect(c7.data[6]).toBeLessThan(1);
      expect(c7.data[5]).toBe(0);
      c6.data[2] = c7.data[6] = 0;
    } else throw new Error('Unexpected operation: ' + op);
  });
  await run();
  const pass = ['magnets.direct.1.decrease_large', 'magnets.direct.5.increase_large', 'magnets.deviated.0.decrease_large'];
  expect(moves).toEqual([...pass, ...pass, 'magnets.zero']);
  expect(c6.data[8]).toBe(0.23);
  expect(c7.data[5]).toBe(0);
});

test.each([true, false])('Focale X1 switches once and checks next arrow, toggle works %s', async works => {
  const {c7,run,command,moves} = setup();
  c7.data[5] = 24;
  let step = 1;
  command.mockImplementation(async op => {
    if (op === 'magnets.direct.1.decrease_large') c7.data[5] = Math.max(0, c7.data[5] - step);
    if (op === 'magnets.direct.1.range' && works) step = 10;
  });
  if (works) {
    await run();
    expect(c7.data[5]).toBe(0);
    expect(moves.at(-1)).toBe('magnets.zero');
  } else {
    await expect(run()).rejects.toThrow(/unexpected step/);
    expect(moves).not.toContain('magnets.zero');
  }
  expect(moves.filter(op => op.endsWith('.range'))).toHaveLength(1);
});

test('no further commands on stale input, unconfirmed click or change on another line', async () => {
  const stale = setup();
  stale.c6.stale = true;
  await expect(stale.run()).rejects.toThrow(/stale/);
  expect(stale.moves).toHaveLength(0);
  const stalled = setup();
  stalled.c7.data[4] = 1.1;
  await expect(stalled.run()).rejects.toThrow(/step not confirmed/);
  expect(stalled.moves).toEqual(['magnets.deviated.3.decrease_large']);
  const drift = setup();
  drift.c7.data[4] = 1.1;
  drift.command.mockImplementation(async () => { drift.c6.data[3] = 0.3; });
  await expect(drift.run()).rejects.toThrow(/Another Elyse/);
  expect(drift.moves).toEqual(['magnets.deviated.3.decrease_large']);
});

test('pre-existing zeros need no dispatch and a missing final confirmation never repeats 0 V', async () => {
  const {c6,run,moves} = setup();
  await run();
  expect(moves).toEqual([]);
  c6.data[7] = -0.07;
  await expect(run()).rejects.toThrow(/could not be verified/);
  expect(moves).toEqual(['magnets.zero']);
});
