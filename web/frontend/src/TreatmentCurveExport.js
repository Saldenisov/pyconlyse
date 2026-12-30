import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

function curveTable(traces, xTitle, units) {
  const header = (axis, trace, title) =>
    `${axis} · ${trace.name} · ${title}`.replace(/[\t\r\n]/g, ' ');
  const cell = value => Number.isFinite(value) ? String(value) : '';
  const headings = traces.flatMap(trace => [
    header('X', trace, xTitle),
    header('Y', trace, units[trace.yaxis]),
  ]);
  const rowCount = Math.max(...traces.map(trace => trace.x.length));
  const rows = [headings.join('\t')];
  for (let index = 0; index < rowCount; index += 1) {
    rows.push(traces.flatMap(trace => [
      cell(trace.x[index]),
      index < trace.x.length ? cell(trace.y[index]) : '',
    ]).join('\t'));
  }
  return rows.join('\r\n') + '\r\n';
}

function downloadTable(filename, table) {
  const url = URL.createObjectURL(new Blob([table], { type: 'text/tab-separated-values;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.append(link);
  try {
    link.click();
  } finally {
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}

async function copyTable(table) {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(table);
      return true;
    }
  } catch {
    // A browser may deny the asynchronous clipboard API.
  }

  // Keep the user-initiated copy available on lab clients using plain HTTP.
  if (!document.execCommand) return false;
  const previousFocus = document.activeElement;
  const textarea = document.createElement('textarea');
  textarea.value = table;
  textarea.readOnly = true;
  Object.assign(textarea.style, { position: 'fixed', inset: '0 auto auto 0', opacity: '0' });
  document.body.append(textarea);
  try {
    textarea.focus();
    textarea.select();
    return document.execCommand('copy');
  } catch {
    return false;
  } finally {
    textarea.remove();
    previousFocus?.focus();
  }
}

export default function TreatmentCurveExport({ kind, title, position, traces, xTitle, units, currentRange, savedTraces, onDismiss }) {
  const popup = useRef(null);
  const choice = useRef(null);
  const manual = useRef(null);
  const [scope, setScope] = useState('all');
  const [copying, setCopying] = useState(false);
  const [feedback, setFeedback] = useState('');
  const [manualText, setManualText] = useState('');
  const selectedScope = !savedTraces.length && ['latest', 'saved'].includes(scope) ? 'all' : scope;

  useLayoutEffect(() => {
    const node = popup.current;
    const edge = 8;
    node.style.left = `${Math.max(edge, Math.min(position.x, window.innerWidth - node.offsetWidth - edge))}px`;
    node.style.top = `${Math.max(edge, Math.min(position.y, window.innerHeight - node.offsetHeight - edge))}px`;
  }, [position, feedback, manualText]);

  useEffect(() => {
    choice.current.focus();
    const dismissOutside = event => {
      if (!popup.current?.contains(event.target)) onDismiss();
    };
    document.addEventListener('pointerdown', dismissOutside);
    window.addEventListener('resize', onDismiss);
    return () => {
      document.removeEventListener('pointerdown', dismissOutside);
      window.removeEventListener('resize', onDismiss);
    };
  }, [onDismiss]);

  useEffect(() => {
    if (manualText) {
      manual.current.focus();
      manual.current.select();
    }
  }, [manualText]);

  function getTable() {
    if (selectedScope === 'latest') return curveTable(savedTraces.slice(-1), xTitle, units);
    if (selectedScope === 'saved') return curveTable(savedTraces, xTitle, units);
    const [current, ...others] = traces;
    const name = [current.name, currentRange].filter(Boolean).join(' · ');
    const selection = [{ ...current, name }];
    if (selectedScope === 'all') selection.push(...others);
    return curveTable(selection, xTitle, units);
  }

  async function copy() {
    const table = getTable();
    setCopying(true);
    setFeedback('');
    setManualText('');
    // Leave the active button focusable while the clipboard operation completes.
    const copied = await copyTable(table);
    setManualText(copied ? '' : table);
    setFeedback(copied ? 'Copied to clipboard.' : 'Clipboard unavailable. Press Ctrl+C to copy the selected data.');
    setCopying(false);
  }

  function download() {
    setManualText('');
    try {
      downloadTable(`${kind}.tsv`, getTable());
      setFeedback('Download started.');
    } catch {
      setFeedback('Could not download the table. Try Copy to clipboard.');
    }
  }

  return createPortal(
    <div ref={popup} className="treatment-curve-export" role="dialog" aria-label={`Export ${title}`}
      onKeyDown={event => {
        if (event.key === 'Escape') {
          event.preventDefault();
          event.stopPropagation();
          onDismiss(true);
        }
      }}>
      <label>Curves
        <select data-help="Choose which curves to include in this export." ref={choice} value={selectedScope} disabled={copying} onChange={event => {
          setScope(event.target.value);
          setFeedback('');
          setManualText('');
        }}>
          <option value="all">All plotted curves</option>
          <option value="current">Current curve</option>
          {savedTraces.length > 0 && <>
            <option value="saved">Saved curves on chart</option>
            <option value="latest">Latest saved curve on chart</option>
          </>}
        </select>
      </label>
      <button data-help="Download the selected curves as tab-separated columns."
        type="button" disabled={copying} onClick={download}>Export to file (.tsv)</button>
      <button data-help="Copy tab-separated curve data for a spreadsheet."
        type="button" aria-disabled={copying} onClick={() => { if (!copying) copy(); }}>
        Copy to clipboard
      </button>
      {feedback && <span role="status">{feedback}</span>}
      {manualText && <textarea data-help="Select and copy the exported text manually if clipboard access is unavailable."
        ref={manual} aria-label="Exported tab-separated data" readOnly value={manualText} />}
    </div>,
    document.body,
  );
}
