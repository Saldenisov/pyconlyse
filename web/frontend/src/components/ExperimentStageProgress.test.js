import { render, screen, within } from '@testing-library/react';
import ExperimentStageProgress, { lifecycleProgress } from './ExperimentStageProgress';

test.each(['V0', 'VD2'])('shows persisted completed, current and pending stages for %s', experiment => {
  render(<ExperimentStageProgress experiment={experiment} job={{status: 'running', steps: [], progress: {
    completed: 1, total: 3, checked: 12, passed: 12, failed: 0,
    stages: [{index: 0, label: 'Power supplies', status: 'completed'},
      {index: 1, label: 'Controllers', status: 'running'},
      {index: 2, label: 'Final readiness', status: 'pending'}],
  }}} />);
  expect(screen.getByText('Stages completed: 1 / 3')).toBeInTheDocument();
  expect(screen.getByText('Checks: 12 passed · 12 checked')).toBeInTheDocument();
  expect(screen.getByLabelText('completed')).toHaveTextContent('✓');
  const currentStage = screen.getByRole('listitem', { current: 'step' });
  expect(currentStage).toContainElement(screen.getByLabelText('running'));
  expect(within(currentStage).getByText('Controllers')).toBeInTheDocument();
  expect(screen.getByLabelText('pending')).toHaveTextContent('○');
});

test('a failed operation retains passed stages and exposes the original failed check', () => {
  render(<ExperimentStageProgress experiment="V0" job={{status:'failed', steps:[{step:'DG645',ok:false,detail:'Output 2 remains OFF'}],
    progress:{completed:1,total:3,checked:9,passed:8,failed:1,stages:[
      {index:0,label:'Power supplies',status:'failed'}, {index:1,label:'Axes',status:'completed'},
      {index:2,label:'Synchronization',status:'failed'}]}}} />);
  expect(screen.getByText('Stages completed: 1 / 3')).toBeInTheDocument();
  expect(screen.getByText('1 failed checks')).toBeInTheDocument();
  expect(screen.getByText('Output 2 remains OFF')).toBeInTheDocument();
});

test('legacy completed jobs with failed checks never acquire green checkmarks', () => {
  const progress = lifecycleProgress({status:'completed',steps:[{ok:false,status:'failed'}]}, 'V0');
  expect(progress.completed).toBe(0);
  expect(progress.stages.every(stage => stage.status !== 'completed')).toBe(true);
});

test('legacy failed jobs do not invent a passed earlier stage', () => {
  const progress = lifecycleProgress({status:'failed',stage:2,steps:[{ok:false,status:'failed'}]}, 'VD2');
  expect(progress.stages.map(s => s.status)).toEqual(['pending','pending','failed']);
});
