import React from 'react';
import './Practice.css';

export function Practice({ id, title, labels, index, reset, children }) {
  return <div id={id} role="group" aria-label={title} className="oh-lab">
    <div className="oh-lab-top">
      <strong>{title}</strong>
      <span>Practice only · No devices or files</span>
      <button data-help="Reset this exercise without touching any devices or files." type="button" onClick={reset}>Reset demo</button>
    </div>
    <ol className="oh-lab-flow" aria-label="Workflow">
      {labels.map((label, step) => <li key={label} aria-current={index === step ? 'step' : undefined}
        className={index > step ? 'oh-lab-done' : undefined}>
        <span aria-hidden="true">{index > step ? '✓' : step + 1}</span> {label}
      </li>)}
    </ol>
    {children}
  </div>;
}

export function Instruction({ title, children, action, onAction, disabled, alternative }) {
  return <>
    <div className="oh-lab-copy" role="status" aria-atomic="true">
      <strong>{title}</strong>
      <p>{children}</p>
    </div>
    <div className="oh-lab-actions">
      <button data-help="Try this step using the example data only."
        type="button" className="oh-lab-primary" disabled={disabled} onClick={onAction}>{action}</button>
      {alternative}
    </div>
  </>;
}

export function GuideEntry({ id, title, children, open }) {
  return <details id={id} className="experiment-help-step" open={open}>
    <summary>{title}</summary><div>{children}</div>
  </details>;
}
