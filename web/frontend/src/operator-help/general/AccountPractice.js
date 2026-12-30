import { useState } from 'react';

// Only scenario identifiers ever enter the demo. There are no text fields,
// credentials, native form submissions, storage writes or account requests.
const examples = {
  first: ['Sign in', 'Replace password', 'Sign in again', 'Home'],
  returning: ['Sign in', 'Account', 'Change password', 'Sign in again', 'Home'],
};

function Sample({ label, children, onEdit }) {
  return <label>{label}
    <select data-help="Choose a sample value. Never enter a real password in this exercise." onChange={onEdit} defaultValue="correct">
      {children}
    </select>
  </label>;
}

function LoginExample({ temporary, saved, onNext }) {
  const [wrong, setWrong] = useState(false);
  const [error, setError] = useState('');
  return <>
    <h4>Pyconlyse</h4>
    {saved && <p className="account-demo-success">Password changed. Sign in with your new password.</p>}
    <div className="account-demo-user">Username <strong>demo.operator</strong></div>
    <Sample label="Password" onEdit={event => {
      setWrong(event.target.value === 'wrong');
      setError('');
    }}>
      <option value="correct">{temporary ? 'Temporary password' : saved ? 'New password' : 'Current password'}</option>
      <option value="wrong">{saved ? 'Old password' : 'Incorrect password'}</option>
    </Sample>
    {error && <p role="alert">{error}</p>}
    <button data-help="Try the selected example credentials without accessing a real account."
      type="button" className="account-demo-primary" onClick={() => {
      if (wrong) setError('Bad username or password. Check which password you selected.');
      else onNext();
    }}>Sign in</button>
  </>;
}

function PasswordExample({ temporary, onSave }) {
  const [choices, setChoices] = useState({});
  const [error, setError] = useState('');
  function choose(field) {
    return event => {
      setChoices({ ...choices, [field]: event.target.value });
      setError('');
    };
  }
  function save() {
    if (choices.current === 'wrong') setError('The current password is incorrect.');
    else if (choices.next === 'reuse') setError('Choose a different password.');
    else if (choices.next === 'short' || choices.confirm === 'different') {
      setError('Use 12–128 characters and enter the same new password twice.');
    } else onSave();
  }

  return <>
    <h4>Change password</h4>
    <Sample label={temporary ? 'Temporary password' : 'Current password'} onEdit={choose('current')}>
      <option value="correct">{temporary ? 'Temporary password from administrator' : 'Current password for this account'}</option>
      <option value="wrong">Incorrect password</option>
    </Sample>
    <Sample label="New password (12–128 characters)" onEdit={choose('next')}>
      <option value="correct">Different password · 16 characters</option>
      <option value="short">Short password · 8 characters</option>
      <option value="reuse">Same as before</option>
    </Sample>
    <Sample label="Confirm new password" onEdit={choose('confirm')}>
      <option value="correct">Same new password</option>
      <option value="different">Different entry</option>
    </Sample>
    {error && <p role="alert">{error}</p>}
    <button data-help="Check the example password choices. This leaves your real password unchanged."
      type="button" className="account-demo-primary" onClick={save}>Save password</button>
  </>;
}

export default function AccountPractice() {
  const [scenario, setScenario] = useState('first');
  const [screen, setScreen] = useState('login');
  const [round, setRound] = useState(0);
  const first = scenario === 'first';
  const steps = examples[scenario];
  const index = {
    login: 0, home: 1, account: 1, password: steps.length - 3,
    again: steps.length - 2, done: steps.length - 1,
  }[screen];
  const instructions = {
    login: first ? 'Use the temporary password the administrator sent you.' : 'Use your current password to open Home.',
    home: 'Click your username at the right of the navigation bar.',
    account: 'Choose Change password in the account window.',
    password: 'Choose a different password and confirm it. To try an error, select Different entry.',
    again: 'The old session ended. Use the new password to continue.',
    done: 'Check the username in the navigation bar. Click Sign out to end the practice session.',
    out: 'Signed out. In Web, wait for the sign-in page before leaving a shared computer.',
  };
  function reset(next) {
    setScenario(next);
    setRound(value => value + 1);
    setScreen('login');
  }
  function openAccount() {
    setScenario('returning');
    setScreen('account');
  }

  return <div id="general-practice" className="account-demo" role="group" aria-label="Account practice">
    <div className="account-demo-head">
      <strong>Practice only</strong>
      <span>Use the sample choices. No account is accessed.</span>
      <button data-help="Restart this practice scenario." type="button" onClick={() => reset(scenario)}>Start over</button>
    </div>
    <div className="account-demo-grid">
      <div>
        <div className="account-demo-tabs" role="group" aria-label="Practice scenario">
          <button data-help="Practice signing in with a temporary password."
            type="button" aria-pressed={first} onClick={() => reset('first')}>First sign-in</button>
          <button data-help="Practice changing a password for an existing account."
            type="button" aria-pressed={!first} onClick={() => reset('returning')}>Existing account</button>
        </div>
        <ol className="account-demo-path" aria-label="Account steps">
          {steps.map((step, position) => <li key={step} aria-current={index === position ? 'step' : undefined}
            className={index > position || screen === 'out' ? 'is-past' : ''}>
            <span aria-hidden="true">{index > position || screen === 'out' ? '✓' : position + 1}</span>{step}
          </li>)}
        </ol>
        <p role="status">{instructions[screen]}</p>
      </div>
      <div className="account-demo-screen" key={scenario + screen + round}>
        {(screen === 'login' || screen === 'again') &&
          <LoginExample temporary={first && screen === 'login'} saved={screen === 'again'}
            onNext={() => setScreen(screen === 'again' ? 'done' : first ? 'password' : 'home')} />}
        {screen === 'password' && <PasswordExample temporary={first} onSave={() => setScreen('again')} />}
        {(screen === 'home' || screen === 'done') && <>
          <div className="account-demo-bar">
            <strong>Home</strong>
            <button data-help="Open the example account menu." type="button" className="account-demo-link" onClick={openAccount}>demo.operator</button>
            <button data-help="Sign out of the practice session only." type="button" onClick={() => setScreen('out')}>Sign out</button>
          </div>
          <p className="account-demo-success">{screen === 'done' ? 'New password accepted in this example.' : 'Signed in to the example account.'}</p>
        </>}
        {screen === 'account' && <>
          <h4>demo.operator</h4>
          <span>Appearance</span>
          <div className="account-demo-appearance" aria-hidden="true">
            <span>Classic</span><span>New dark</span><span>New light</span>
          </div>
          <div className="account-demo-bar">
            <button data-help="Practice changing the example password."
              type="button" className="account-demo-link" onClick={() => setScreen('password')}>Change password</button>
            <button data-help="Return to the simulated home page." type="button" onClick={() => setScreen('home')}>Cancel</button>
          </div>
        </>}
        {screen === 'out' && <>
          <h4>Practice complete</h4>
          <button data-help="Restart the exercise with an existing example account."
            type="button" className="account-demo-primary" onClick={() => reset('returning')}>Practice an existing account</button>
        </>}
      </div>
    </div>
  </div>;
}
