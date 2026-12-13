import { getCLS, getFID, getFCP, getLCP, getTTFB } from 'web-vitals';
import reportWebVitals from './reportWebVitals';

jest.mock('web-vitals', () => ({
  getCLS: jest.fn(),
  getFID: jest.fn(),
  getFCP: jest.fn(),
  getLCP: jest.fn(),
  getTTFB: jest.fn(),
}));

const registrars = { getCLS, getFID, getFCP, getLCP, getTTFB };

beforeEach(() => jest.resetAllMocks());

test('registers the caller callback with each metric collector', async () => {
  const onMetric = () => {};
  const registration = new Promise((resolve) => getTTFB.mockImplementationOnce(resolve));
  reportWebVitals(onMetric);
  await registration;

  for (const register of Object.values(registrars)) {
    expect(register.mock.calls).toEqual([[onMetric]]);
  }
});

test.each([undefined, null, 'invalid callback', {}])(
  'skips metric registration for %p',
  async (callback) => {
    reportWebVitals(callback);
    await new Promise((resolve) => setTimeout(resolve, 0));

    for (const register of Object.values(registrars)) {
      expect(register).not.toHaveBeenCalled();
    }
  },
);
