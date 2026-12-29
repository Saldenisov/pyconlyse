export const flashSweeps = ['1 ns','2 ns','5 ns','10 ns','20 ns','50 ns','100 ns','200 ns','500 ns','1 us','2 us','5 us'];
export const canFindPulse = v => v?.plan_sample_reference === true && flashSweeps.includes(v.time_range)
  && Number.isInteger(v.grating_index) && Number.isFinite(v.wavelength_nm);

export async function planReference(ctx, item, name) {
  const {values, request, check, ask, progress, setStop} = ctx;
  const token = Array.from(window.crypto.getRandomValues(new Uint8Array(16)),
    v => v.toString(16).padStart(2, '0')).join('');
  const spec = {output_root:ctx.folder, sample:name, mm:item.mm, gain:Number(item.gain),
    automatic:!!item.automatic, time_range:item.sweep, grating:values.grating_index,
    wavelength_nm:values.wavelength_nm, fluorescence:!ctx.paired};
  const path = 'spectral-reference/sample';
  const step = async (action, message) => {
    check();
    progress(message);
    const response = await request(path, {action, token, spec, operator_confirmed:true});
    check();
    return response;
  };
  await ask(name + ' · ' + item.sweep + ' · Close Faraday. Confirm it is safe to open both shutters for 5 Hz Live. '
    + 'Flash will be blocked for Cherenkov.', 'Faraday closed · Allow Live');
  setStop(() => ctx.cleanup(path + '/cancel', {token}));
  let reply = await step('dark', 'Flash blocked · Recording dark frames at II-Gain 20–30');
  for (let pass = 0; pass < 2; pass++) {
    if (reply.stage !== 'beam') throw new Error('Missing dark frames for Cherenkov.');
    await ask('Open Faraday for ' + name + ' · Keep probe light blocked.', 'Faraday open · Record Cherenkov');
    reply = await step('beam', 'Finding Cherenkov with flash blocked');
    if (reply.stage !== 'shift') break;
    if (pass) throw new Error('Verify E manually. Too few pre-pulse rows.');
    const {arrival_row, proposed_e_s} = reply.result;
    await ask('Pulse at row ' + arrival_row + '. Close Faraday. Set DG645 E to '
      + (Number(proposed_e_s) * 1e6).toFixed(6) + ' µs and repeat the dark measurement?',
      'Faraday closed · Adjust E');
    reply = await step('shift', 'Checking E readback and recording new dark frames');
  }
  if (reply.stage !== 'finish') throw new Error('No verified Cherenkov pulse.');
  const pulse = reply.result;
  await ask('Cherenkov · Row ' + pulse.arrival_row + ' · II-Gain ' + pulse.gain + '. Close Faraday. '
    + (ctx.paired ? 'Restore the probe path and allow a 5 Hz flash preview for spectral correction.'
      : 'The flash will stay blocked.'), ctx.paired ? 'Faraday closed · Allow flash preview' : 'Faraday closed · Save');
  reply = await step('finish', ctx.paired ? 'Checking lamp intensity and the pre-pulse band' : 'Saving Cherenkov');
  if (reply.stage === 'lamp_dark') reply = await step('lamp_dark', 'Flash blocked · Checking the selected gain');
  const result = reply.result;
  if (reply.stage !== 'ready' || !result?.path || !Number.isInteger(result.gain) || !result.key
      || result.time_range !== item.sweep || (!item.automatic && result.gain !== Number(item.gain))
      || !(result.pulse?.arrival_row >= 40) || (ctx.paired && !(result.reference?.monitor_rows
        - result.reference?.monitor_start === 30 && result.reference.monitor_rows <= result.pulse.arrival_row - 10)))
    throw new Error('No verified sample reference. Check the pulse and the optical path.');
  setStop(null);
  const band = result.reference;
  const caption = band ? ' · ' + (band.center_nm - band.half_width_nm).toFixed(1) + '–'
    + (band.center_nm + band.half_width_nm).toFixed(1) + ' nm · Rows ' + band.monitor_start + '–' + (band.monitor_rows-1) : '';
  const count = result.lamp_levels?.at(-1)?.counts;
  const reading = Number.isFinite(count) ? ' · P99 ' + Math.round(count).toLocaleString() + ' counts' : '';
  const timing = Number.isFinite(result.pulse.delay_e_s) ? ' · E ' + (result.pulse.delay_e_s*1e6).toFixed(6) + ' µs' : '';
  await ask(name + ' · ' + item.sweep + ' · II-Gain ' + result.gain + reading + timing + caption + '. Keep Faraday closed.',
    'Use these settings');
  check();
  return {...result, token};
}
