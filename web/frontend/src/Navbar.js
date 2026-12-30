// Navbar.js
import React, { useEffect, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import AccountAppearance from './components/AccountAppearance';

const guideTopics = {
  '/pump-probe-vd2': ['vd2-record', 'VD2 recording'],
  '/pump-probe-vd2/arduino': ['vd2-faults', 'VD2 troubleshooting'],
  '/pump-probe-v0': ['v0-record', 'V0 scans'],
  '/experiment-preparation': ['help-prepare', 'experiment preparation'],
  '/datatreatment': ['treatment-load', 'Data Treatment'],
  '/elyse': ['help-elyse', 'ELYSE status'],
};

const Navbar = () => {
  const { pathname } = useLocation();
  const topic = guideTopics[pathname];
  const [account, setAccount] = useState(null);
  const [signingOut, setSigningOut] = useState(false);
  const [signOutError, setSignOutError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    const loadAccount = async () => {
      try {
        const response = await fetch('/api/status', {
          cache: 'no-store',
          signal: controller.signal,
        });
        if (!response.ok) return;
        const session = await response.json();
        if (!controller.signal.aborted && session.authenticated === true && session.username) {
          setAccount(session);
        }
      } catch {
        // Local installations can run without browser authentication.
      }
    };
    loadAccount();
    return () => controller.abort();
  }, []);

  const signOut = async () => {
    setSigningOut(true);
    setSignOutError('');
    try {
      const response = await fetch('/api/logout', { method: 'POST' });
      if (!response.ok) throw new Error('Sign out failed');
      window.location.replace('/login');
    } catch {
      setSignOutError('Could not sign out. Try again.');
      setSigningOut(false);
    }
  };

  return (
    <nav className="navbar-container" aria-label="Main navigation">
      <ul className="navbar-list">
        <li><Link data-help="Return to the Pyconlyse home page." to="/">Home</Link></li>
        <li><Link to="/equipment" data-help="Find individual device controls and inspect their connection status.">Equipment</Link></li>
        <li><Link to="/elyse" data-help="View accelerator telemetry and the journal. Check the displayed source and data age.">Elyse</Link></li>
        <li><Link to="/datatreatment" data-help="Open saved recordings, review cleaning and calculate or export results.">Data Treatment</Link></li>
        <li><Link to="/pump-probe-v0" data-help="Open the direct-line spectrometer workspace for alignment and delay scans.">Pump-Probe V0</Link></li>
        <li><Link to="/pump-probe-vd2" data-help="Open the streak-camera workspace for Live, alignment and sample recording.">Pump-Probe VD2</Link></li>
        <li><Link to="/experiment-preparation" data-help="Choose an experiment and review startup, shutdown and device checks.">Prepare Experiment</Link></li>
        <li>{topic
          ? <Link to={`/help#${topic[0]}`} target="_blank" rel="noopener noreferrer"
              data-help={`Open the ${topic[1]} guide in a new tab. Your current workspace stays open.`}>Help<span aria-hidden="true"> ↗</span></Link>
          : <Link to="/help" data-help="Search procedures and error messages or try a practice recording.">Help</Link>}</li>
      </ul>
      {account && (
        <div className="navbar-account">
          <AccountAppearance account={account} />
          <button type="button" data-help="End your Web session and return to the sign-in page." onClick={signOut} disabled={signingOut}>Sign out</button>
          {signOutError && <span className="navbar-account-error" role="alert">{signOutError}</span>}
        </div>
      )}
    </nav>
  );
};

export default Navbar;
