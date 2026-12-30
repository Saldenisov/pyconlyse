import React, { useRef, useState } from 'react';
import { readAppearance, saveAppearance } from './operatorAppearance';
import './AccountAppearance.css';

export default function AccountAppearance({account}) {
  const dialog = useRef(null);
  const [theme, setTheme] = useState(() => readAppearance(account.username));
  const [error, setError] = useState(false);
  const open = () => {
    setError(false);
    setTheme(readAppearance(account.username));
    dialog.current.showModal();
  };
  const apply = () => {
    try { saveAppearance(account.username, theme); }
    catch { setError(true); return; }
    dialog.current.close();
  };
  return <>
    <button data-help="Open appearance preferences for this account."
      className="account-name" type="button" aria-haspopup="dialog" aria-label={`Account: ${account.username}`}
      onClick={open}>{account.username}</button>
    <dialog className="account-display" ref={dialog} aria-labelledby="account-display-heading">
      <h2 id="account-display-heading">{account.username}</h2>
      <fieldset><legend>Appearance</legend>
        {['classic','dark','light'].map((value, i) => <label key={value} data-theme={value}>
          <span className="account-preview" aria-hidden="true"><i/><i/><i/></span>
          <input data-help="Select a theme for VD2 and V0 alignment. Apply saves it in this browser."
            type="radio" name="operator-appearance" checked={theme === value} onChange={() => setTheme(value)} />
          {['Classic','New dark','New light'][i]}
        </label>)}
      </fieldset>
      <p>VD2 workspace and V0 alignment controls. Saved for this account in this browser.</p>
      {error && <p role="alert">Cannot save appearance. Check browser storage.</p>}
      <div className="account-display-actions">
        {account.account_url && <a data-help="Open the password page for this account." href={account.account_url}>Change password</a>}
        <button data-help="Discard the pending theme selection." type="button" onClick={() => dialog.current.close()}>Cancel</button>
        <button data-help="Save this theme for the current account in this browser." type="button" onClick={apply}>Apply</button>
      </div>
    </dialog>
  </>;
}
