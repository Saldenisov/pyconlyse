import { useEffect, useState } from 'react';

const eventName = 'pyconlyse:appearance';
const choices = ['classic', 'dark', 'light'];
const key = username => 'pyconlyse.appearance.v1.' + encodeURIComponent(username.toLowerCase());

export function readAppearance(username) {
  try {
    const saved = localStorage.getItem(key(username));
    if (choices.includes(saved)) return saved;
  } catch { /* The default remains usable when storage is disabled. */ }
  return username.toLowerCase() === 'jplarbre' ? 'light' : 'dark';
}

export function saveAppearance(username, theme) {
  if (!choices.includes(theme)) throw new Error('Invalid appearance');
  localStorage.setItem(key(username), theme);
  window.dispatchEvent(new CustomEvent(eventName, {detail: {username: username.toLowerCase(), theme}}));
}

export function useOperatorAppearance() {
  const [appearance, setAppearance] = useState(null);
  useEffect(() => {
    const controller = new AbortController();
    const changed = ({detail}) => setAppearance(prev => prev?.username === detail.username ? detail : prev);
    window.addEventListener(eventName, changed);
    async function read() {
      try {
        const response = await fetch('/api/status', {credentials:'include', cache:'no-store', signal:controller.signal});
        const account = response.ok && await response.json();
        if (controller.signal.aborted || account?.authenticated !== true ||
            typeof account.username !== 'string' || !account.username.trim()) return;
        const username = account.username.toLowerCase();
        setAppearance({username, theme:readAppearance(username)});
      } catch { /* Keep classic controls without an authenticated session. */ }
    }
    read();
    return () => { controller.abort(); window.removeEventListener(eventName, changed); };
  }, []);
  return appearance;
}
