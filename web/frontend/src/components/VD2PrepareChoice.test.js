import {fireEvent, render, screen} from '@testing-library/react';
import VD2PrepareChoice from './VD2PrepareChoice';

const previous = global.fetch;
afterEach(() => { global.fetch = previous; });

test.each(['enabled', 'disabled', 'dark'])('WaveSurfer preparation %s', async mode => {
  const options = {camera_backend:'dcam', prepare_scope_available:true, dark_checkout_available:true};
  global.fetch = jest.fn(async () => ({ok:true, json:async () => ({success:true, options})}));
  const confirm = jest.fn();
  render(<VD2PrepareChoice onCancel={jest.fn()} onConfirm={confirm}/>);
  const toggle = await screen.findByRole('checkbox', {name:/Prepare WaveSurfer 10/});
  expect(toggle).toBeChecked();
  if (mode === 'disabled') fireEvent.click(toggle);
  if (mode === 'dark') {
    fireEvent.click(screen.getByRole('radio',{name:/Dark checkout/}));
    expect(screen.queryByRole('checkbox',{name:/Prepare WaveSurfer/})).toBeNull();
  }
  fireEvent.click(screen.getByRole('button',{name:'Prepare VD2'}));
  expect(confirm).toHaveBeenCalledTimes(1);
  expect(confirm.mock.calls[0][0].prepare_scope).toBe(mode === 'enabled' ? true : undefined);
});
