import { useContext, useEffect, useId, useState } from 'react';
import { VD2WorkspaceContext } from './VD2OperatorWorkspace';
import { DeskIcon } from './VD2DeskGraphics';

export default function VD2AcquisitionSection({ title, label = title, className = '', reveal = false, badge, children }) {
  const desk = Boolean(useContext(VD2WorkspaceContext));
  const [expanded, setExpanded] = useState(null);
  const open = expanded ?? (!desk || reveal);
  const contentId = useId();
  useEffect(() => {
    if (reveal) setExpanded(true);
  }, [reveal]);

  return <section className={`vd2-phase-protocol vd2-acquisition-section ${className}`} aria-label={label}>
    <header><h2><button data-help="Expand or collapse this section. Its settings are retained."
      type="button" className="vd2-project-toggle" aria-expanded={open} aria-controls={contentId}
      onClick={() => setExpanded(!open)}>{desk ? <DeskIcon name="roi" /> :
        <span aria-hidden="true">{open ? '▾' : '▸'}</span>} {title}</button></h2>
      {badge != null && <small className="vd2-section-count">{badge}</small>}
    </header>
    <div id={contentId} hidden={!open}>{children}</div>
  </section>;
}
