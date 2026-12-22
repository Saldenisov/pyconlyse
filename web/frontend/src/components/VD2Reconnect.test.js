import {fireEvent,render,screen} from '@testing-library/react';
import VD2Reconnect from './VD2Reconnect';

test.each([['spectrograph','Kymera'],['timing','DG645'],['camera','Streak camera'],['arduino','Arduino']])(
  'Reconnect %s runs only on click when idle', async(instrument,name)=>{
    const onReconnect=jest.fn().mockResolvedValue({reconnection:{message:'Link verified'}});
    const props={instrument,onReconnect};
    const {rerender}=render(<VD2Reconnect {...props} disabled/>);
    const button=screen.getByRole('button',{name:'Reconnect '+name});
    expect(button).toBeDisabled();
    expect(onReconnect).not.toHaveBeenCalled();
    rerender(<VD2Reconnect {...props}/>);
    fireEvent.click(button);
    expect(button).toBeDisabled();
    expect(await screen.findByText('Link verified')).toBeVisible();
    expect(onReconnect).toHaveBeenCalledWith(instrument);
    expect(onReconnect).toHaveBeenCalledTimes(1);
  });

test('shows an incomplete reconnect instead of silently reporting ready',async()=>{
  render(<VD2Reconnect instrument="spectrograph" onReconnect={async()=>({reconnection:{
    message:'Kymera',warning:'Zero order. Set the central wavelength before measuring.'}})}/>);
  fireEvent.click(screen.getByRole('button'));
  expect(await screen.findByRole('alert')).toHaveTextContent('Zero order');
});
