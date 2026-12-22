import {fitOdKinetics} from './vd2OdKineticFit';

// Independent numerical quadrature of the convolution with a normalized Gaussian.
function trace(sigma, tau) {
  return Array.from({length: 170}, (_, i) => {
    const x = i - 40;
    let y = -2;
    for (let j = 0; j < 2000; j++) {
      const t = (j + 0.5) / 10;
      y += 8 * Math.exp(-t / tau - 0.5 * ((x - t) / sigma) ** 2) / (Math.sqrt(2 * Math.PI) * sigma);
    }
    return {x, y};
  });
}

test.each([[3, 18], [6, 48], [5, 5], [2, 180]])('recovers the peak for sigma %s and tau %s', (sigma, tau) => {
  const data = trace(sigma, tau);
  const best = data.reduce((a,b) => a.y > b.y ? a : b);
  const fit = fitOdKinetics(data);
  expect(Math.abs(fit.peak.x - best.x)).toBeLessThan(0.6);
  expect(Math.abs(fit.peak.y - best.y)).toBeLessThan(0.4);
  expect(fit.peak.y).toBe(Math.max(...fit.curve.map(p => p.y)));
  const reversed = data.map(p => ({x: p.x / 1000, y:p.y})).reverse();
  expect(fitOdKinetics(reversed).peak.x * 1000).toBeCloseTo(fit.peak.x, 3);
});

test('rejects flat, unresolved, missing and edge-only data', () => {
  for (const fn of [x=>0, x=>5, x=>x, x=>x===50?500:0, x=>x%3, x=>null, x=>-5]) {
    expect(fitOdKinetics(Array.from({length:100},(_,x)=>({x,y:fn(x)})))).toBeNull();
  }
  expect(fitOdKinetics(trace(3,18).filter(p=>p.x < -5 || p.x > 12))).toBeNull();
});

test('suppresses peak jitter across independent noisy traces without averaging frames', () => {
  const data = trace(4,28);
  let seed = 42;
  function noise() {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return (seed / 4294967296 - 0.5) * 10;
  }
  const raw = [], fitted = [];
  for (let n = 0; n < 25; n++) {
    const frame = data.map(({x,y})=>({x,y:y+noise()}));
    raw.push(frame.reduce((a,b)=>a.y>b.y?a:b));
    fitted.push(fitOdKinetics(frame).peak);
  }
  function variance(points, field) {
    const mean = points.reduce((sum,p)=>sum+p[field],0) / points.length;
    return points.reduce((sum,p)=>sum+(p[field]-mean)**2,0) / points.length;
  }
  for (const field of ['x','y']) expect(variance(fitted,field)).toBeLessThan(variance(raw,field));
});
