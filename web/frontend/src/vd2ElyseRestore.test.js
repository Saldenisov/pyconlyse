import { makeElyseRestorePlan, restoreElyseSetpoints } from './vd2ElyseRestore';

const start = [0, 1, 2, 3, 5].map((id, index) => ({
  id, name: ['Quadrupole 1', 'Quadrupole 2', 'Triplet 2-1', 'Triplet 2-2', 'V4'][index], value: 0,
}));

function simulation(targets, mode = 1, initial = start) {
  const current = initial.map(row => ({ ...row }));
  const multiplier = new Map(current.map(({ id }) => [id, mode]));
  const plan = makeElyseRestorePlan(targets, current);
  const read = async () => current.map(row => ({ ...row }));
  const command = jest.fn(async operation => {
    const [,, idText, action] = operation.split('.');
    const id = Number(idText);
    const factor = multiplier.get(id);
    const row = current.find(point => point.id === id);
    if (action === 'range') {
      multiplier.set(id, factor === 1 ? 10 : 1);
      return;
    }
    const direction = action.startsWith('increase') ? 1 : -1;
    const step = action.endsWith('large') ? 0.1 : 0.01;
    const limit = id === 5 ? 5 : 16;
    row.value = Math.max(-limit, Math.min(limit, Math.round((row.value + direction * step * factor) * 100) / 100));
  });
  let time = 0;
  const run = () => restoreElyseSetpoints({ plan, read, command, report: () => {}, checkpoint: () => {},
    now: () => time, sleep: async ms => { time += ms; } });
  return { current, multiplier, command, run };
}

test.each([1, 10])('restores signed targets with native coarse/fine clicks from X%s', async mode => {
  const targets = start.map((row, i) => ({ ...row, value: [3.27, -2.13, 0, 0, 0.12][i] }));
  const sim = simulation(targets, mode);
  await sim.run();
  expect(sim.current).toEqual(targets);
  for (const id of [0, 1, 5]) expect(sim.multiplier.get(id)).toBe(1);
  expect(sim.command.mock.calls.slice(0, 3).map(([operation]) => operation.split('.')[2])).toEqual(['0', '1', '5']);
  expect(sim.command).toHaveBeenCalledWith('magnets.deviated.0.increase_large');
  expect(sim.command).toHaveBeenCalledWith('magnets.deviated.0.range');
  expect(sim.command.mock.calls.flat().every(operation => !operation.endsWith('.toggle'))).toBe(true);
});

test('a fine probe near the clamp and a 0.01 A remainder both converge', async () => {
  const initial = start.map(row => row.id === 5 ? { ...row, value: 4.99 } : row);
  const targets = start.map(row => row.id === 5 ? { ...row, value: 5 } : row);
  const sim = simulation(targets, 10, initial);
  await sim.run();
  expect(sim.current).toEqual(targets);
  expect(sim.command.mock.calls[0][0]).toBe('magnets.deviated.5.decrease');
});

test('a missing acknowledgement stops the series after one command', async () => {
  const sim = simulation(start.map(row => ({ ...row, value: 1 })));
  sim.command.mockImplementation(async () => {});
  await expect(sim.run()).rejects.toThrow('did not confirm');
  expect(sim.command).toHaveBeenCalledTimes(1);
});

test('an unreachable saved target is rejected while planning', () => {
  expect(() => makeElyseRestorePlan(start.map(row => ({ ...row, value: 1.001 })), start))
    .toThrow('0.01 A steps');
});

test('retry a rejected admission once only after reverifying all setpoints',async()=>{
  const sim=simulation(start.map((row,i)=>i===0?{...row,value:0.2}:row));
  const rejected=Object.assign(new Error('not admitted'),{notSubmitted:true});
  sim.command.mockRejectedValueOnce(rejected).mockRejectedValueOnce(rejected);
  await expect(sim.run()).rejects.toThrow('not admitted');
  expect(sim.command).toHaveBeenCalledTimes(2);
  const conflict=simulation(start.map((row,i)=>i===1?{...row,value:0.2}:row));
  conflict.command.mockImplementationOnce(async()=>{conflict.current[0].value=1;throw rejected;});
  await expect(conflict.run()).rejects.toThrow('changed outside');
  expect(conflict.command).toHaveBeenCalledTimes(1);
});
