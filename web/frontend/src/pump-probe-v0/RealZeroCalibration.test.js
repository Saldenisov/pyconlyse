import { runRealZero } from './RealZeroCalibration';
import { loadRealZeroManifest } from './realZeroSettings';

const passes = ['coarse', 'refine', 'fine'].map((stage, index) => ({
  stage,
  sample_name: `water-${stage}`,
  settings: { point_count: index + 2, real_zero_ps: index - 470 },
  plan: { fingerprint: `scan-${stage}`, delays_ps: [0, 1] },
}));

function fixture({ badPlan = false } = {}) {
  let index = 0;
  const control = { stop: false };
  const calls = [];
  const request = async (path, options) => {
    const body = options?.body && JSON.parse(options.body);
    calls.push([path, body]);
    const pass = passes[index];
    if (path === '/real-zero/start') return { session: 'a', pending: pass };
    if (path === '/run/plan') {
      return { commissioned: true, fingerprint: `permit-${pass.stage}`,
        plan: { real_zero_session: 'a', scan_plan: { fingerprint: badPlan ? 'wrong' : pass.plan.fingerprint } } };
    }
    if (path === '/run' && body.running) {
      return { running: true, run: { status: 'running', sample_name: pass.sample_name } };
    }
    if (path === '/run') return { running: false, run: { status: 'idle' } };
    if (path === '/state') {
      return { running: false, run: { status: 'completed', sample_name: pass.sample_name,
        artifacts: { h5: `${pass.stage}.h5` } } };
    }
    if (path === '/real-zero/advance') {
      index += 1;
      return passes[index] ? { session: 'a', pending: passes[index] }
        : { session: 'a', pending: null, real_zero: { real_zero_ps: -468.3 } };
    }
    if (path === '/real-zero/stop') return { status: 'stopped' };
    throw new Error(`Unexpected request ${path}`);
  };
  const configure = jest.fn(async () => {});
  const onProgress = jest.fn();
  return { calls, configure, control, onProgress, request };
}

const common = { folder: 'E:/DATA_VD/demo', centerPs: 465, pollMs: 0 };

test('a saved calibration must be complete, numeric and safe for every active delay', () => {
  const manifest = { status: 'completed', real_zero: { real_zero_ps: -468.3 } };
  const current = { delayPointsPs: [-25, 2, 40] };
  expect(loadRealZeroManifest(manifest, current)).toBe(-468.3);
  expect(() => loadRealZeroManifest({ ...manifest, status: 'acquiring' }, current)).toThrow('completed');
  expect(() => loadRealZeroManifest({ ...manifest, real_zero: { real_zero_ps: null } }, current)).toThrow('finite');
  expect(() => loadRealZeroManifest(manifest, { delayPointsPs: [0, -1000] })).toThrow('stage limits');
});

test('executes all three ordinary authorized Tango H5 passes and restores the operator scan pending explicit save', async () => {
  const test = fixture();
  const result = await runRealZero({ ...common, ...test });
  expect(result.real_zero.real_zero_ps).toBe(-468.3);
  expect(test.configure.mock.calls.map(([settings]) => settings)).toEqual([
    ...passes.map(pass => pass.settings), {},
  ]);
  expect(test.calls.filter(([path]) => path === '/run').map(([, body]) => body)).toEqual(
    passes.map(pass => ({ running: true, run_action: 'new', sample_name: pass.sample_name,
      save_path: common.folder, real_zero_session: 'a', plan_fingerprint: `permit-${pass.stage}` })),
  );
  expect(test.calls.filter(([path]) => path === '/real-zero/advance').map(([, body]) => body.h5_path))
    .toEqual(['coarse.h5', 'refine.h5', 'fine.h5']);
});

test('aborts before motion if the ordinary V0 plan does not match the calibration pass', async () => {
  const test = fixture({ badPlan: true });
  await expect(runRealZero({ ...common, ...test })).rejects.toThrow('authorized V0 plan does not match');
  expect(test.calls.some(([path]) => path === '/run')).toBe(false);
  expect(test.configure).toHaveBeenLastCalledWith({});
});

test('cancels the owned pass and leaves the previous Real Zero unchanged', async () => {
  const test = fixture();
  const onProgress = progress => {
    if (progress.phase === 'Acquiring') test.control.stop = true;
  };
  const result = await runRealZero({ ...common, ...test, onProgress });
  expect(result.cancelled).toBe(true);
  expect(test.calls.filter(([path]) => path === '/run').map(([, body]) => body.running)).toEqual([true, false]);
  expect(test.calls.some(([path]) => path === '/real-zero/advance')).toBe(false);
  expect(test.calls).toContainEqual(['/real-zero/stop', { folder: common.folder, session: 'a' }]);
  expect(test.configure).toHaveBeenLastCalledWith({});
});
