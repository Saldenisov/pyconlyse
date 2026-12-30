import HelpLink from '../operator-help/HelpLink';
import React from 'react';

export default function TreatmentError({ message }) {
  if (!message) return null;
  return (
    <p className="treatment-error" role="alert">
      {message}<HelpLink area="treatment" message={message} />
    </p>
  );
}
