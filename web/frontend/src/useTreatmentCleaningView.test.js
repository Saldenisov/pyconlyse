import { StrictMode, useState } from 'react';
import { act, renderHook, waitFor } from '@testing-library/react';
import { fetchCleaningView } from './api/treatmentClient';
import { useTreatmentCleaningView } from './useTreatmentCleaningView';

jest.mock('./api/treatmentClient', () => ({ fetchCleaningView: jest.fn() }));

function session(role = 'ABS') {
  return { active_data_type: role, paths: { ABS: 'a.h5', BASE: 'b.h5' } };
}

function mount() {
  return renderHook(
    ({ id = 's', tab = 'cleaning', source }) => useTreatmentCleaningView(id, tab, source),
    { initialProps: { source: session() }, wrapper: StrictMode }
  );
}

function mountWithActions() {
  return renderHook(function useSource() {
    const [source, setSource] = useState(session);
    const preview = useTreatmentCleaningView('s', 'cleaning', source);
    return {
      ...preview,
      apply(payload) {
        preview.applyCleaningResult(payload);
        setSource(payload.session);
      },
    };
  });
}

beforeEach(() => {
  fetchCleaningView.mockReset().mockResolvedValue({ cleaning_view: 'initial' });
});

test('one request per active source, independent of path object identity', async () => {
  const { result, rerender } = mount();
  await waitFor(() => expect(fetchCleaningView).toHaveBeenCalledTimes(1));
  expect(result.current.cleaningView).toBe('initial');
  rerender({ source: session() });
  rerender({ source: { paths: { ABS: 'a.h5', BASE: 'other.h5' } } });
  expect(fetchCleaningView).toHaveBeenCalledTimes(1);

  rerender({ source: session('BASE') });
  await waitFor(() => expect(fetchCleaningView).toHaveBeenCalledTimes(2));
  rerender({ source: session('BASE'), id: 's2' });
  await waitFor(() => expect(fetchCleaningView).toHaveBeenLastCalledWith('s2'));
  rerender({ source: session(), tab: 'files' });
  rerender({ source: { paths: {} } });
  expect(fetchCleaningView).toHaveBeenCalledTimes(3);
  expect(result.current.isCleaningViewLoading).toBe(false);
  expect(result.current.cleaningView).toBeNull();
});

test('a late response cannot replace a different selection or an analysis result', async () => {
  let first, second;
  fetchCleaningView
    .mockReturnValueOnce(new Promise(resolve => { first = resolve; }))
    .mockReturnValueOnce(new Promise(resolve => { second = resolve; }));
  const { result, rerender } = mount();
  await waitFor(() => expect(fetchCleaningView).toHaveBeenCalledTimes(1));
  rerender({ source: session('BASE') });
  await waitFor(() => expect(fetchCleaningView).toHaveBeenCalledTimes(2));
  await act(async () => first({ cleaning_view: 'old role' }));
  expect(result.current.cleaningView).toBeNull();
  expect(result.current.isCleaningViewLoading).toBe(true);
  await act(async () => result.current.applyCleaningResult({ cleaning_view: 'analyzed' }));
  await act(async () => second({ cleaning_view: 'before analysis' }));
  expect(result.current.cleaningView).toBe('analyzed');
  expect(result.current.isCleaningViewLoading).toBe(false);
  expect(fetchCleaningView).toHaveBeenCalledTimes(2);
});

test('restore reuses the supplied preview even if the cached local file changed', async () => {
  const { result } = mountWithActions();
  await waitFor(() => expect(fetchCleaningView).toHaveBeenCalledTimes(1));
  const source = { paths: { ABS: 'new.h5' }, path_sources: { ABS: 'smb://files/a.h5' } };
  await act(async () => {
    result.current.apply({ session: source, cleaning_view: 'restored' });
  });
  expect(result.current.cleaningView).toBe('restored');
  expect(fetchCleaningView).toHaveBeenCalledTimes(1);
});

test.each(['a.h5', 'converted.h5'])('save to %s refreshes once', async path => {
  const { result } = mountWithActions();
  await waitFor(() => expect(fetchCleaningView).toHaveBeenCalledTimes(1));
  const source = { paths: { ABS: path } };
  fetchCleaningView.mockResolvedValueOnce({ cleaning_view: 'saved' });
  await act(async () => {
    result.current.apply({ session: source });
  });
  expect(result.current.cleaningView).toBe('saved');
  expect(fetchCleaningView).toHaveBeenCalledTimes(2);
});
