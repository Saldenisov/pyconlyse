import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import ElyseStop from './ElyseStop';

const original = global.fetch;
const state = { status: 'idle', steps: ['Lower HT', 'Stop pulses', 'Stop HT'], job_id: '', step: -1 };
const answer = body => Promise.resolve({ ok: true, json: async () => body });
// jsdom does not implement native modal visibility.
beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', ''); };
  HTMLDialogElement.prototype.close = function () { this.removeAttribute('open'); };
});
afterAll(() => {
  delete HTMLDialogElement.prototype.showModal;
  delete HTMLDialogElement.prototype.close;
});
afterEach(() => { global.fetch = original; });

test('opening the procedure is read-only and starting requires explicit review and password', async () => {
  global.fetch = jest.fn().mockImplementationOnce(() => answer(state))
    .mockImplementationOnce(() => answer({ ...state, step: 0, job_id: 'a', status: 'running' }));
  render(<ElyseStop onClose={jest.fn()} />);
  const button = await screen.findByText('Start STOP ELYSE');
  expect(button).toBeDisabled();
  fireEvent.click(screen.getByRole('checkbox'));
  fireEvent.click(button);
  expect(global.fetch).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByLabelText('Shutdown password'), { target: { value: 'test-secret' } });
  fireEvent.click(button);
  await screen.findByText('Cancel sequence');
  expect(JSON.parse(global.fetch.mock.calls[1][1].body)).toEqual({
    action: 'start', password: 'test-secret', confirmed: true, job_id: '',
  });
  expect(document.body.textContent).not.toContain('test-secret');
});

test('lost response only reads status and never posts twice', async () => {
  global.fetch = jest.fn().mockImplementationOnce(() => answer(state))
    .mockRejectedValueOnce(new Error('Lost connection'))
    .mockImplementationOnce(() => answer({ ...state, status: 'running', job_id: 'a', step: 1, prompt: 'pulses' }));
  render(<ElyseStop onClose={jest.fn()} />);
  fireEvent.click(await screen.findByRole('checkbox'));
  fireEvent.change(screen.getByLabelText('Shutdown password'), { target: { value: 'test-secret' } });
  fireEvent.click(screen.getByText('Start STOP ELYSE'));
  await waitFor(() => expect(screen.getByText('Pulses stopped · stop HT')).toBeInTheDocument());
  expect(global.fetch.mock.calls.map(([, options]) => options.method || 'GET')).toEqual(['GET', 'POST', 'GET']);
});

