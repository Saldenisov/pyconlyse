// Navbar.js
import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';

const Navbar = () => {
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
        <li><Link to="/">Home</Link></li>
        <li><Link to="/equipment">Equipment</Link></li>
        <li><Link to="/elyse">Elyse</Link></li>
        <li><Link to="/datatreatment">Data Treatment</Link></li>
        <li><Link to="/pump-probe-v0">Pump-Probe V0</Link></li>
        <li><Link to="/pump-probe-vd2">Pump-Probe VD2</Link></li>
        <li><Link to="/experiment-preparation">Prepare Experiment</Link></li>
        <li><Link to="/help">Help</Link></li>
      </ul>
      {account && (
        <div className="navbar-account">
          {account.account_url ? (
            <a href={account.account_url} aria-label={`Account: ${account.username}`}>{account.username}</a>
          ) : <span>{account.username}</span>}
          <button type="button" onClick={signOut} disabled={signingOut}>Sign out</button>
          {signOutError && <span className="navbar-account-error" role="alert">{signOutError}</span>}
        </div>
      )}
    </nav>
  );
};

export default Navbar;
