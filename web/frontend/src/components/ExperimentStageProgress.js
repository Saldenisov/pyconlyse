import React from 'react';
import HelpLink from '../operator-help/HelpLink';

const LABELS = {
  V0: ['Power supplies', 'Controllers and axes', 'Newton / Shamrock and synchronization'],
  VD2: ['Power supplies', 'Controllers and optics', 'Camera and software readiness'],
};
const SYMBOLS = { completed: '✓', failed: '✕', interrupted: '!', warning: '!', running: '●', pending: '○' };

export function lifecycleProgress(job, experiment) {
  if (job?.progress?.stages?.length) return job.progress;
  const checks = job?.steps || [];
  const failed = checks.filter(check => check.ok === false || ['failed', 'skipped'].includes(check.status)).length;
  const complete = job?.status === 'completed' && !failed;
  const labels = job?.operation === 'shutdown'
    ? experiment === 'V0' ? ['Stop triggers and park stage', 'Warm CCD and release SDK', 'Verify supplies OFF']
      : ['Stop acquisition and release SDK', 'Verify stages stopped', 'Verify supplies OFF']
    : LABELS[experiment];
  const stages = labels.map((label, index) => ({
    index, label, status: complete ? 'completed' : index === job?.stage
      ? ['failed', 'interrupted'].includes(job.status) ? 'failed' : job.status === 'running' ? 'running' : 'pending'
      : 'pending',
  }));
  return { stages, total: stages.length, completed: complete ? stages.length : 0,
    checked: checks.length, passed: checks.length - failed, failed };
}

export default function ExperimentStageProgress({ job, experiment, inGuide = false }) {
  if (!job || job.status === 'idle') return null;
  const progress = lifecycleProgress(job, experiment);
  const failedChecks = (job.steps || []).filter(check => check.ok === false || ['failed', 'skipped'].includes(check.status));
  return <section className="experiment-stage-progress" aria-label={`${experiment} operation stages`}>
    <div className="experiment-progress-counts">
      <strong>Stages completed: {progress.completed} / {progress.total}</strong>
      <span>Checks: {progress.passed} passed · {progress.checked} checked
        {progress.failed > 0 ? ` · ${progress.failed} failed` : ''}</span>
    </div>
    <ol className="experiment-stages">
      {progress.stages.map((stage, index) => <li key={stage.index} className={`is-${stage.status}`}
        aria-current={stage.status === 'running' ? 'step' : undefined}>
        <span className="experiment-stage-symbol" aria-label={stage.status}>{SYMBOLS[stage.status] || '○'}</span>
        <span><small>Stage {index + 1} / {progress.total}</small>{stage.label}</span>
      </li>)}
    </ol>
    {failedChecks.length > 0 && <details className="experiment-failed-checks">
      <summary data-help="Inspect each failed check and open the relevant troubleshooting instructions.">{failedChecks.length} failed checks</summary>
      <ul>{failedChecks.map((check, index) => <li key={index}><strong>{check.step || check.label}</strong>
        <div>{check.detail || check.status}
          <HelpLink inGuide={inGuide} area={experiment.toLowerCase()} message={[check.step, check.label, check.detail].join(' ')}
            fallback="prepare-failed" />
        </div></li>)}</ul>
    </details>}
  </section>;
}
