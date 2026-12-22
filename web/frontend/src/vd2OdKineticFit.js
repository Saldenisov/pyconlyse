// Gaussian response convolved with a causal exponential. Time is normalized
// to the mean sample spacing so the fit is independent of the display unit.
const normal = x => Math.exp(-0.5 * x * x) / Math.sqrt(2 * Math.PI);
const clip = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
const median = values => values.sort((a, b) => a - b)[Math.floor(values.length / 2)];

// f = exp(q²/2 - u q) Phi(u - q), u=(t-t0)/sigma, q=sigma/tau.
// Combine exponential factors before evaluating the small normal tail to avoid overflow.
function response(u, q) {
  const z = u - q;
  const k = 1 / (1 + 0.2316419 * Math.abs(z));
  const tail = normal(u) * k * (0.319381530 + k * (-0.356563782 +
    k * (1.781477937 + k * (-1.821255978 + k * 1.330274429))));
  return z < 0 ? tail : Math.exp(q * (0.5 * q - u)) - tail;
}

// Solve the five damped normal equations by elimination with partial pivoting.
function solve(matrix, damping) {
  for (let i = 0; i < 5; i++) matrix[i][i] *= 1 + damping;
  for (let i = 0; i < 5; i++) {
    let pivot = i;
    for (let j = i + 1; j < 5; j++) {
      if (Math.abs(matrix[j][i]) > Math.abs(matrix[pivot][i])) pivot = j;
    }
    [matrix[i], matrix[pivot]] = [matrix[pivot], matrix[i]];
    const d = matrix[i][i];
    if (Math.abs(d) < 1e-14) return null;
    for (let k = i; k <= 5; k++) matrix[i][k] /= d;
    for (let j = 0; j < 5; j++) {
      if (j === i) continue;
      const factor = matrix[j][i];
      for (let k = i; k <= 5; k++) matrix[j][k] -= factor * matrix[i][k];
    }
  }
  return matrix.map(row => row[5]);
}

function evaluate(points, [offset, amplitude, arrival, sigma, tau], tolerance, matrix) {
  const q = sigma / tau;
  let loss = 0;
  for (const {x, y} of points) {
    const u = (x - arrival) / sigma;
    const f = response(u, q);
    const residual = y - offset - amplitude * f;
    const weight = Math.min(1, tolerance / Math.abs(residual));
    // Huber loss limits the influence of isolated camera spikes.
    loss += Math.abs(residual) <= tolerance ? residual ** 2 : tolerance * (2 * Math.abs(residual) - tolerance);
    if (!matrix) continue;
    const density = normal(u);
    const du = amplitude * (density - q * f);
    const dq = amplitude * q * ((q - u) * f - density);
    const row = [1, f, -du / sigma, dq - u * du, -dq, residual];
    for (let i = 0; i < 5; i++) {
      const w = weight * row[i];
      for (let j = 0; j <= 5; j++) matrix[i][j] += w * row[j];
    }
  }
  return loss;
}

function optimize(points, initial, tolerance, span) {
  let params = initial;
  let damping = 0.01;
  for (let iteration = 0; iteration < 22; iteration++) {
    const matrix = Array.from({length: 5}, () => new Float64Array(6));
    const loss = evaluate(points, params, tolerance, matrix);
    const step = solve(matrix, damping);
    if (!step) return null;
    const [offset, amplitude, arrival, sigma, tau] = params;
    const next = [offset + step[0], clip(amplitude + step[1], 0.01, 30),
      clip(arrival + step[2], 0, span),
      clip(sigma * Math.exp(clip(step[3], -1, 1)), 0.55, span / 3),
      clip(tau * Math.exp(clip(step[4], -1, 1)), 0.55, span * 20)];
    const candidate = evaluate(points, next, tolerance);
    if (candidate < loss) {
      params = next;
      if (loss - candidate < 1e-8 * (1 + loss)) break;
      damping = Math.max(1e-7, damping / 3);
    } else {
      damping *= 8;
      if (damping > 1e5) break;
    }
  }
  return params;
}

export function fitOdKinetics(samples) {
  const valid = samples.filter(p => Number.isFinite(p.x) && Number.isFinite(p.y)).sort((a, b) => a.x - b.x);
  const n = valid.length;
  if (n < 12) return null;
  const start = valid[0].x;
  const span = n - 1;
  const dx = (valid[span].x - start) / span;
  if (!(dx > 0)) return null;
  const t = valid.map(p => (p.x - start) / dx);
  const y = valid.map(p => p.y);
  const noise = median(y.slice(1).map((v, i) => Math.abs(v - y[i]))) / 0.954;
  // A local median seeds the fit only. The regression uses the original samples.
  const seed = y.map((_, i) => median(y.slice(Math.max(0, i - 2), i + 3)));
  const max = Math.max(...seed);
  const index = seed.indexOf(max);
  if (!(max > 0) || index < 3 || index > n - 3) return null;
  const baseline = median(y.slice(0, Math.max(3, Math.floor(index / 3))));
  const height = max - baseline;
  if (!(height > 3 * noise)) return null;
  let half = index, low = index, tail = index;
  while (half > 0 && seed[half] > baseline + height * 0.5) half--;
  while (low > 0 && seed[low] > baseline + height * 0.15) low--;
  while (tail < span && seed[tail] > baseline + height / Math.E) tail++;
  const points = y.map((value, i) => ({x: t[i], y: (value - baseline) / height}));
  const width = Math.max(1, t[half] - t[low]);
  const decay = Math.max(1, t[tail] - t[index]);
  const params = optimize(points, [0, 1, t[half], width, decay], Math.max(0.025, 1.5 * noise / height), span);
  if (!params) return null;
  const [offset, amplitude, arrival, sigma, tau] = params;
  const q = sigma / tau;
  const model = x => offset + amplitude * response((x - arrival) / sigma, q);
  // Locate the continuous maximum, not the largest camera bin.
  let left = arrival, right = span;
  for (let i = 0; i < 32; i++) {
    const mid = (left + right) / 2;
    const u = (mid - arrival) / sigma;
    if (normal(u) > q * response(u, q)) left = mid;
    else right = mid;
  }
  const pos = (left + right) / 2;
  const top = model(pos);
  const peak = {x: start + dx * pos, y: baseline + height * top};
  const after = t.findIndex(x => x >= pos);
  if (!(peak.y > 0) || after < 3 || after > n - 2 || t[after] - t[after - 1] > 3 ||
      top - model(0) < 0.35 || top - model(span) < 0.03 || top > 1.8 ||
      Math.abs(pos - t[index]) > Math.max(4, 2 * sigma, 0.25 * decay)) return null;
  // Require improvement over a flat trace, limiting gross outliers.
  let error = 0, variation = 0;
  const level = median(points.map(p => p.y));
  for (const p of points) {
    error += Math.min(1, (p.y - model(p.x)) ** 2);
    variation += Math.min(1, (p.y - level) ** 2);
  }
  if (!(error < 0.75 * variation)) return null;
  const curve = valid.map((p, i) => ({x: p.x, y: baseline + height * model(t[i])}));
  curve.splice(after, 0, peak);
  return {curve, peak};
}
