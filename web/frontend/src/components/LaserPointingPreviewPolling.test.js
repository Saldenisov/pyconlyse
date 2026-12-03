import React from 'react';
import { act, render } from '@testing-library/react';
import { CameraPreview } from './LaserPointingController';

test('slow preview reads stay bounded at two, and unmount aborts every pending read', async () => {
  jest.useFakeTimers();
  const originalFetch = global.fetch;
  const pendingSignals = [];
  let imageCalls = 0;
  global.fetch = jest.fn((url, options = {}) => {
    if (url.endsWith('/info')) return Promise.resolve({ ok: true, json: async () => ({ success: true, camera_info: {} }) });
    imageCalls += 1;
    pendingSignals.push(options.signal);
    return new Promise((resolve, reject) => options.signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError'))));
  });
  try {
    const view = render(<CameraPreview camera="manip/V0/Cam1_V0" enabled />);
    await act(async () => { jest.advanceTimersByTime(1000); });
    expect(imageCalls).toBe(2);
    expect(pendingSignals.every(signal => !signal.aborted)).toBe(true);
    view.unmount();
    await act(async () => { jest.advanceTimersByTime(1000); });
    expect(pendingSignals.every(signal => signal.aborted)).toBe(true);
    expect(imageCalls).toBe(2);
  } finally {
    global.fetch = originalFetch;
    jest.useRealTimers();
  }
});
