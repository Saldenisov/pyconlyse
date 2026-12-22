import { useOperatorAppearance } from './operatorAppearance';

// Only the signed-in operator's own display preference applies.
export function isAlignmentLight(account) {
  return account?.theme === 'light' || (account?.theme === 'classic' && account.username === 'jplarbre');
}

export default function useAlignmentLightTheme() {
  return isAlignmentLight(useOperatorAppearance());
}

