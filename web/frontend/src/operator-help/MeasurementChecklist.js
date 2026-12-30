import HelpLink from './HelpLink';

// This form review never authorizes or starts a hardware operation.
export default function MeasurementChecklist({ mode, checks, children }) {
  const rows = checks.filter(Boolean);
  const issues = rows.filter(row => row.issue);
  return <details className="operator-checklist">
    <summary data-help="Review the current form and reported status. Opening this list sends no equipment commands.">
      <strong>Before measurement</strong>
      <span className={issues.length ? 'has-issues' : ''}>
        {issues.length ? `${issues.length} to review` : 'Review setup'}
      </span>
    </summary>
    <div className="operator-check-body">
      <strong>{mode}</strong>
      <ul>
        {rows.map(({ label, issue, value, topic }) =>
          <li key={label} className={issue ? 'has-issues' : ''}>
            <span className="operator-check-mark" aria-hidden="true">{issue ? '!' : '✓'}</span>
            <span><b>{label}</b> · {issue || value}
              {issue && <HelpLink topic={topic} label={`Help for ${label}`} />}</span>
          </li>)}
      </ul>
      <div className="operator-check-note">{children}</div>
    </div>
  </details>;
}

export function destinationChecks(folder, sample, topic) {
  return [
    { label: 'Folder', issue: !folder?.trim() && 'Select a destination on the server.', value: folder, topic },
    { label: 'Sample', issue: !sample?.trim() && 'Enter a sample name.', value: sample, topic },
  ];
}
