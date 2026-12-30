import './OperatorChecks.css';

// Use local section IDs only. Errors can contain sample names and server paths.
const routes = {
  vd2: [
    ['vd2-plan-check', /plan interrupted|interrupted plan|review (?:the )?plan|plan measurement|holder layout/i],
    ['vd2-folder-check', /folder|output.root|sample name|already exists|disk (?:space|full)/i],
    ['vd2-photodiode-check', /photodiode|wave.?surfer|oscilloscope|scope error|air calibration|waveform/i],
    ['vd2-simmer', /simmer|flash permit|lamp gate|arduino|lost glow/i],
    ['vd2-mirror', /mirror|zaber|lamp source/i],
    ['vd2-shutter', /shutter|focus mode/i],
    ['vd2-kymera', /kymera|spectrograph/i],
    ['vd2-timing', /dg645|power.up/i],
    ['vd2-dark-image', /no (?:current |live )?(?:image|frame)|dark image|no light/i],
    ['vd2-fluo-bruit', /fluorescence.*bruit|bruit.*fluorescence|no matching project bruit/i],
    ['vd2-fluo-record', /fluorescen/i],
    ['vd2-phases', /frames\s*\/\s*his|frames_per_his/i],
    ['vd2-background', /bruit|dark background|background.*match/i],
    ['vd2-reference-check', /spectral (?:reference|region)|reference.calibration|pre.pulse/i],
    ['vd2-disabled', /do measurement|target error|pair limit|pair count/i],
    ['vd2-connection', /tango|disconnect|offline|unavailable|connection|timed? ?out|failed to fetch/i],
  ],
  v0: [
    ['v0-owis', /owis|park|ownership.lock|device.?locked/i],
    ['v0-folder-check', /folder|sample name|save.path|directory|disk space/i],
    ['v0-resume', /resume|continu(?:e|ation)|interrupted|checkpoint/i],
    ['v0-scan-check', /scan.plan|pulses|delay|quality filter|threshold|point count|BG_level/i],
    ['v0-hardware', /andor|dg645|camera|tango|hardware|unavailable|connect|trigger/i],
  ],
  treatment: [
    ['treatment-access', /HTTP 401|unauthorized/i],
    ['treatment-path', /outside|allowed root|access denied|permission|directory|folder/i],
    ['treatment-input', /manifest|input changed|file changed|missing input|input file is missing/i],
    ['treatment-cleaning', /cleaning|mask|preview|threshold/i],
    ['treatment-reference', /reference|pre.pulse/i],
    ['treatment-output', /export|\.dat\b|save|overwrite/i],
    ['treatment-signal', /bruit|background|axes|shape|phase|noise|non.finite/i],
  ],
  elyse: [
    ['elyse-ledger', /VI_COMMAND_LEDGER_FULL|command history full/i],
    ['elyse-telemetry', /telemetry|telemetrie|télémétrie|stale|watchdog/i],
    ['elyse-ack', /\back\b|acknowledg|unconfirmed|unknown outcome|non résolue|timed? ?out/i],
  ],
};

const defaults = { vd2: 'vd2-faults', v0: 'v0-faults', treatment: 'treatment-problems', elyse: 'elyse-status' };

export function errorTopic(area, message, fallback) {
  const match = routes[area]?.find(([, pattern]) => pattern.test(String(message || '')));
  return match?.[0] || fallback || defaults[area] || 'help-start';
}

export default function HelpLink({ area, message, fallback, topic, label = 'Help', inGuide = false }) {
  const id = topic || errorTopic(area, message, fallback);
  if (inGuide) return <a className="operator-help-link" href={`#${id}`}
    data-help="Jump to the troubleshooting instructions for this example.">{label}</a>;
  return <a className="operator-help-link" href={`/help#${id}`} target="_blank" rel="noopener noreferrer"
    data-help="Open the related instructions in a new tab. Your current work stays open.">
    {label}<span aria-hidden="true"> ↗</span>
  </a>;
}
