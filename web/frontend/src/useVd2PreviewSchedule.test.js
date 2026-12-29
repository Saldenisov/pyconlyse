import { act, renderHook } from '@testing-library/react';
import useVd2PreviewSchedule from './useVd2PreviewSchedule';

let hidden;
beforeEach(() => {
  jest.useFakeTimers();
  hidden = jest.spyOn(document, 'hidden', 'get').mockReturnValue(false);
});
afterEach(() => {
  jest.restoreAllMocks();
  jest.useRealTimers();
});

function changeVisibility(value) {
  act(() => {
    hidden.mockReturnValue(!value);
    document.dispatchEvent(new Event('visibilitychange'));
  });
}

function setup(overrides = {}) {
  const options = {
    allowed: true, polling: true, period: 100, direct: true, odView: false,
    tab: 'acquisition', alignmentRunning: false, loadPreview: jest.fn(async () => false),
    controller: { current: { abort: jest.fn() } }, setClock: jest.fn(),
    ...overrides,
  };
  return { ...renderHook(useVd2PreviewSchedule, { initialProps: options }), options };
}

test.each([[true, false], [true, true], [false, false]])(
  'no passive preview or clock ticks in a hidden page (direct %s, OD %s)', async (direct, odView) => {
    const { options, unmount } = setup({ direct, odView });
    await Promise.resolve();
    changeVisibility(false);
    expect(options.controller.current.abort).toHaveBeenCalledTimes(1);
    options.setClock.mockClear();
    act(() => jest.advanceTimersByTime(60000));
    expect(options.loadPreview).toHaveBeenCalledTimes(1);
    expect(options.setClock).not.toHaveBeenCalled();
    changeVisibility(true);
    expect(options.loadPreview).toHaveBeenCalledTimes(2);
    expect(options.setClock).toHaveBeenLastCalledWith(performance.now());
    unmount();
    await Promise.resolve();
    expect(jest.getTimerCount()).toBe(0);
  },
);

test('a passive snapshot waits for visibility when mounted in the background', () => {
  hidden.mockReturnValue(true);
  const { options } = setup({ polling: false });
  expect(options.loadPreview).not.toHaveBeenCalled();
  changeVisibility(true);
  expect(options.loadPreview).toHaveBeenCalledTimes(1);
});

test('running Alignment keeps its measurement feed until the action finishes', async () => {
  const { options, rerender, result } = setup({ tab: 'alignment', alignmentRunning: true });
  await Promise.resolve();
  changeVisibility(false);
  expect(result.current).toBe(true);
  act(() => jest.advanceTimersByTime(100));
  await Promise.resolve();
  expect(options.loadPreview).toHaveBeenCalledTimes(2);
  expect(options.controller.current.abort).not.toHaveBeenCalled();
  rerender({ ...options, alignmentRunning: false });
  expect(result.current).toBe(false);
  act(() => jest.advanceTimersByTime(1000));
  expect(options.loadPreview).toHaveBeenCalledTimes(2);
  expect(options.controller.current.abort).toHaveBeenCalledTimes(1);
});
