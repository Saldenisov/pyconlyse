import { fireEvent, render, screen, within } from '@testing-library/react';
import GeneralHelp from './GeneralHelp';

const practice = () => within(screen.getByRole('group', { name: 'Account practice' }));
const click = name => fireEvent.click(practice().getByRole('button', { name }));
const select = (name, value) => fireEvent.change(practice().getByRole('combobox', { name }), { target: { value } });

test('first sign-in requires a password change and a second sign-in using the new example', () => {
  render(<GeneralHelp />);
  click('Sign in');
  expect(practice().getByRole('combobox', { name: 'Temporary password' })).toBeVisible();
  click('Save password');
  expect(practice().getByText(/Password changed/)).toBeVisible();
  select('Password', 'wrong');
  click('Sign in');
  expect(practice().getByRole('alert')).toHaveTextContent('Bad username or password');
  select('Password', 'correct');
  click('Sign in');
  expect(practice().getByRole('button', { name: 'demo.operator' })).toBeVisible();
  click('Sign out');
  expect(practice().getByText('Practice complete')).toBeVisible();
  click('Start over');
  expect(practice().getByRole('button', { name: 'Sign in' })).toBeVisible();
});

test('existing account uses the username menu with validation and reset', () => {
  render(<GeneralHelp />);
  click('Existing account');
  click('Sign in');
  click('demo.operator');
  click('Cancel');
  click('demo.operator');
  click('Change password');
  select('Current password', 'wrong');
  click('Save password');
  expect(practice().getByRole('alert')).toHaveTextContent('current password is incorrect');
  select('Current password', 'correct');
  select(/New password \(/, 'reuse');
  click('Save password');
  expect(practice().getByRole('alert')).toHaveTextContent('Choose a different password');
  select(/New password \(/, 'short');
  click('Save password');
  expect(practice().getByRole('alert')).toHaveTextContent('12–128 characters');
  select(/New password \(/, 'correct');
  select('Confirm new password', 'different');
  click('Save password');
  expect(practice().getByRole('alert')).toHaveTextContent('same new password twice');
  select('Confirm new password', 'correct');
  click('Save password');
  click('Sign in');
  expect(practice().getByText('New password accepted in this example.')).toBeVisible();
  click('First sign-in');
  expect(practice().getByRole('button', { name: 'First sign-in' })).toHaveAttribute('aria-pressed', 'true');
});

test('sample screens cannot accept credentials, submit requests or write to browser storage', () => {
  const original = global.fetch;
  global.fetch = jest.fn();
  const storage = jest.spyOn(Storage.prototype, 'setItem');
  try {
    render(<GeneralHelp />);
    for (const button of ['Sign in', 'Save password', 'Sign in', 'demo.operator', 'Change password', 'Save password', 'Sign in', 'Sign out']) {
      expect(practice().queryByRole('textbox')).not.toBeInTheDocument();
      expect(practice().queryByRole('form')).not.toBeInTheDocument();
      for (const field of practice().queryAllByLabelText(/password/i)) expect(field.tagName).toBe('SELECT');
      for (const action of practice().getAllByRole('button')) expect(action).toHaveAttribute('type', 'button');
      click(button);
    }
    const preview = within(screen.getByRole('group', { name: 'Navigation preview' }));
    fireEvent.click(preview.getByRole('button', { name: 'Data Treatment' }));
    expect(screen.getByText(/Open a folder or project manifest/)).toBeVisible();
    expect(global.fetch).not.toHaveBeenCalled();
    expect(storage).not.toHaveBeenCalled();
  } finally {
    storage.mockRestore();
    global.fetch = original;
  }
});

test('contents links and searchable steps include account help and recovery', () => {
  render(<GeneralHelp />);
  for (const id of ['help-general', 'general-login', 'general-password', 'general-navigation', 'general-problems']) {
    expect(screen.getByText((_, element) => element.id === id)).toBeVisible();
  }
  const problem = screen.getByText('Too many login attempts');
  fireEvent.click(problem);
  expect(screen.getByText(/15 minutes/)).toBeVisible();
  for (const item of screen.getAllByRole('group').filter(group => group.tagName === 'DETAILS')) {
    expect(item).toHaveClass('experiment-help-step');
    expect(within(item).getByText((_, element) => element.tagName === 'SUMMARY')).toBeVisible();
  }
});
