import { ProfilePlot, RoiProfiles } from '../PumpProbeVD2.API_BASE';

function PairedProfile({ title, profile, coordinate, axis, color, error }) {
  const points = profile?.od_mod?.map((y, index) => ({
    x: profile[coordinate][index], y, error: profile.se_mod?.[index],
  }));
  if (!points?.some(point => Number.isFinite(point.y))) return null;
  const summary = Number.isFinite(error) ? `Max SE ${error.toFixed(2)} mOD` : undefined;
  return <ProfilePlot title={title} pane={coordinate === 'time' ? 'kinetics' : 'spectrum'} summary={summary} axis={axis} yAxis="ΔOD (mOD)" hideLegend zoomable scale={1}
    series={[{ id: 'od', index: 0, color, points }]} />;
}

export default function VD2AcquisitionProfiles({ preview, rois, selectedId, run, live, odView, background }) {
  const pairedProfiles = run?.kinetics?.od_mod?.some(Number.isFinite) || run?.spectrum?.od_mod?.some(Number.isFinite);
  const showPaired = pairedProfiles && (!live || (run.active && !rois.length));
  const showBackground = !odView && live && rois.length > 0 && !run?.active && preview?.profileQuery;
  const timeUnit = run?.time_scale === 'us' ? 'µs' : run?.time_scale;
  return <section className="vd2-acquisition-profiles" aria-label="Acquisition OD profiles">
    {showPaired ? <div className="vd2-paired-profiles" key={run.job_id}>
      <PairedProfile title="OD kinetics" profile={run.kinetics} coordinate="time"
        axis={timeUnit ? `Time (${timeUnit})` : 'Time'} color="#4c98da"
        error={run.kinetics_error_mod ?? (run.method !== 'pair_cubic_pool' ? run.error_mod : null)} />
      <PairedProfile title="OD spectrum" profile={run.spectrum} coordinate="wavelength_nm"
        axis="Wavelength (nm)" color="#63cb90" error={run.spectrum_error_mod} />
    </div> : <RoiProfiles preview={preview} rois={rois} selectedId={selectedId} calibratedAxes odView acquisition />}
    {showBackground && <div className="vd2-od-profile-background">
      {background.pending ? <small role="status">Measuring background…</small> : <>
        {['measure_flash','pause_flash'].includes(background.stage) && <button type="button" onClick={background.retry}>Pause flash for 10 dark frames</button>}
        {background.stage === 'block_light' && <>
          <small>Block the probe light to measure background.</small>
          <button type="button" onClick={background.confirmDark}>Light is blocked</button>
        </>}
        {background.stage === 'restore_light' && <button type="button" onClick={background.confirmLight}>Light is restored</button>}
      </>}
      {background.error && <small role="alert">{background.error}</small>}
    </div>}
  </section>;
}
