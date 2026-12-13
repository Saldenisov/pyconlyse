import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import reportWebVitals from './reportWebVitals';

jest.mock('react-dom/client', () => ({
  createRoot: jest.fn(),
}));
jest.mock('./App', () => jest.fn(() => null));
jest.mock('./reportWebVitals', () => jest.fn());

test('mounts the app under StrictMode without enabling metrics collection', () => {
  const host = document.createElement('div');
  host.id = 'root';
  document.body.appendChild(host);
  const render = jest.fn();
  ReactDOM.createRoot.mockReturnValue({ render });

  try {
    require('./index');

    expect(ReactDOM.createRoot).toHaveBeenCalledTimes(1);
    expect(ReactDOM.createRoot).toHaveBeenCalledWith(host);
    expect(render).toHaveBeenCalledTimes(1);
    expect(render).toHaveBeenCalledWith(
      expect.objectContaining({
        type: React.StrictMode,
        props: { children: expect.objectContaining({ type: App }) },
      }),
    );
    expect(reportWebVitals.mock.calls).toEqual([[]]);
  } finally {
    host.remove();
  }
});
