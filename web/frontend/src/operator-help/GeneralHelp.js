import { useState } from 'react';
import AccountPractice from './general/AccountPractice';
import './GeneralHelp.css';

function Step({ title, children, open }) {
  return <details className="experiment-help-step" open={open}>
    <summary>{title}</summary>
    <div>{children}</div>
  </details>;
}

const destinations = [
  ['Home', 'Return to the main page. Your username and Sign out are on the right of the navigation bar.'],
  ['Equipment', 'Find an instrument by type. Check the selected device and its status before requesting any change.'],
  ['Elyse', 'Check the Acquisition watchdog and the alarm journal. Look at the source and freshness before relying on a reading.'],
  ['Prepare Experiment', 'Select V0 or VD2. Follow preparation or use Unprepare to shut down the selected experiment.'],
  ['Pump-Probe V0', 'Set up a delay scan, inspect spectra and review the recording status.'],
  ['Pump-Probe VD2', 'Check the live camera view, adjust alignment and record a sample.'],
  ['Data Treatment', 'Open a folder or project manifest, clean the data, calculate optical density and save the result.'],
  ['Help', 'Search for a button or an error message. Select a match to open the corresponding step.'],
];

function NavigationPractice() {
  const [selected, setSelected] = useState('Home');
  return <div className="account-demo-map">
    <p>Click a tab below to see what it does. This preview keeps you in Help.</p>
    <div role="group" aria-label="Navigation preview">
      {destinations.map(([label]) => <button data-help="Preview the purpose of this page without leaving Help."
        key={label} type="button" aria-pressed={selected === label}
        onClick={() => setSelected(label)}>{label}</button>)}
    </div>
    <p aria-live="polite">{destinations.find(([label]) => label === selected)[1]}</p>
  </div>;
}

export default function GeneralHelp() {
  return <section id="help-general" aria-labelledby="help-general-title">
    <h2 id="help-general-title">Getting started</h2>
    <div id="general-login">
      <h3>Sign in to Pyconlyse Web</h3>
      <Step title="Open Web and sign in for the first time" open>
        <ol>
          <li>Open the Pyconlyse Web address provided by the lab. If you need an account, ask the Web administrator for your username and a temporary password.</li>
          <li>On the sign-in page, enter your <strong>Username</strong> and <strong>Password</strong> exactly as supplied. Click <strong>Sign in</strong>.</li>
          <li>If <strong>Change password</strong> opens, enter the temporary password again. Choose a different password of <strong>12–128 characters</strong>, confirm it and click <strong>Save password</strong>.</li>
          <li>When you see <em>Password changed. Sign in with your new password.</em>, use your new password. Check your username in the navigation bar.</li>
        </ol>
        <p>Returning users can sign in with their current password. If Web opens directly, check the account shown before continuing.</p>
      </Step>
      <AccountPractice />
    </div>

    <div id="general-password">
      <h3>Manage your account</h3>
      <Step title="Change your password after signing in">
        <ol>
          <li>Click your <strong>username</strong> beside <strong>Sign out</strong>. In the Appearance window, choose <strong>Change password</strong>.</li>
          <li>Enter your <strong>Current password</strong>. In <strong>New password</strong>, enter a different password of 12–128 characters. Repeat it in <strong>Confirm new password</strong>.</li>
          <li>Click <strong>Save password</strong>. This ends your session. Sign in again with your new password.</li>
        </ol>
        <p>If the link is missing or you forgot your password, ask the Web administrator for help. You can try the steps above using <a
                                                                                                                                       data-help="Practice changing a password with the example account." href="#general-practice">Existing account</a> in the practice panel.</p>
      </Step>
      <Step title="Choose the appearance for this browser">
        <p>Click your username, select <strong>Classic</strong>, <strong>New dark</strong> or <strong>New light</strong>, then click <strong>Apply</strong>.
          This affects the VD2 workspace and V0 alignment controls. The choice is saved for your account in this browser.</p>
      </Step>
      <Step title="Sign out on a shared computer">
        <p>Check that any active work has finished or been handed over. To stop an experiment, use <strong>Prepare Experiment</strong> and verify the result of <strong>Unprepare</strong> for the correct experiment.</p>
        <p>Click <strong>Sign out</strong> beside your username. Wait for the sign-in page before leaving the computer. Signing out alone does not stop equipment.</p>
      </Step>
    </div>

    <div id="general-navigation">
      <h3>Find a workspace</h3>
      <Step title="Explore the navigation bar" open>
        <NavigationPractice />
      </Step>
      <Step title="Check access before operating equipment">
        <p>Signing in identifies your account. Some actions also require separate hardware approval. If a command is refused, check the selected experiment and your permissions with the operator responsible for it.</p>
        <p><strong>Account administration</strong> is for Web administrators on the server computer. Use your own operator account for routine work.</p>
      </Step>
    </div>

    <div id="general-problems">
      <h3>Sign-in and password problems</h3>
      <Step title="Bad username or password">
        <p>Check the spelling, keyboard layout and Caps Lock. If you just changed your password, update the saved browser entry. If you forgot the password, request a temporary one from the administrator.</p>
      </Step>
      <Step title="Too many login attempts">
        <p>Stop trying and let the waiting period expire. The default window is 15 minutes and may differ at your site. Attempts from the same network address share the limit. If the warning persists, contact the administrator.</p>
      </Step>
      <Step title="The current password is incorrect or the new password is rejected">
        <p>On first sign-in, the first field takes the temporary password. Otherwise it takes the password you just used to sign in. The two new entries must match, be different from the old password and contain 12–128 characters.</p>
      </Step>
      <Step title="A page asks you to sign in again or reopen the password page">
        <p>Open Web again, sign in if prompted and use your username to reopen the password page. If the interruption followed an equipment request, check its status before considering another request.</p>
      </Step>
      <Step title="Authentication is not configured or sign-out fails">
        <p>For a sign-out error, check connectivity and try <strong>Sign out</strong> again. If you cannot confirm sign-out, lock the workstation and contact the administrator. Report configuration errors with the time and message. Never include a password.</p>
      </Step>
    </div>
  </section>;
}
