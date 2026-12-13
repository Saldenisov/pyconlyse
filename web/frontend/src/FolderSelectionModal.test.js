import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import FolderSelectionModal from './FolderSelectionModal';

const file = { type: 'file', name: 'sample.dat' };
const folder = { type: 'folder', name: 'Measurements', path: '/fixtures/run', children: [file] };
const parent = { type: 'parent', name: 'Local fixtures', path: '/fixtures', children: [folder] };

test('renders nothing while closed', () => {
  render(<FolderSelectionModal isOpen={false} />);

  expect(screen.queryByRole('heading', { name: 'Select Folder' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Close' })).not.toBeInTheDocument();
});

test('expands nested folders, collapses their parent, and leaves selection untouched', () => {
  const onFolderSelect = jest.fn();
  render(<FolderSelectionModal isOpen initialFolderData={[parent]} onFolderSelect={onFolderSelect} />);

  expect(screen.getByRole('heading', { name: 'Select Folder' })).toBeVisible();
  expect(screen.queryByText('Measurements')).not.toBeInTheDocument();
  fireEvent.click(screen.getByText('▶'));
  expect(screen.getByText('Measurements')).toBeVisible();
  expect(screen.queryByText('sample.dat')).not.toBeInTheDocument();
  fireEvent.click(screen.getByText('▶'));
  expect(screen.getByText('sample.dat')).toBeVisible();

  fireEvent.click(screen.getByText('sample.dat'));
  expect(onFolderSelect).not.toHaveBeenCalled();
  fireEvent.click(screen.getAllByText('▼')[0]);
  expect(screen.queryByText('Measurements')).not.toBeInTheDocument();
  expect(screen.queryByText('sample.dat')).not.toBeInTheDocument();
});

test('passes exact folder and parent nodes to the caller and closes on request', () => {
  const onFolderSelect = jest.fn();
  const onClose = jest.fn();
  render(<FolderSelectionModal isOpen initialFolderData={[parent]} onFolderSelect={onFolderSelect} onClose={onClose} />);

  fireEvent.click(screen.getByText('Local fixtures'));
  fireEvent.click(screen.getByText('▶'));
  fireEvent.click(screen.getByText('Measurements'));
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));

  expect(onFolderSelect.mock.calls).toEqual([[parent], [folder]]);
  expect(onClose).toHaveBeenCalledTimes(1);
});

test('an empty folder can be expanded without adding a child listing', () => {
  render(<FolderSelectionModal isOpen initialFolderData={[{ ...folder, children: [] }]} />);

  fireEvent.click(screen.getByText('▶'));

  expect(screen.getByText('▼')).toBeVisible();
  expect(screen.getByRole('list')).toBeVisible();
  expect(screen.getAllByRole('listitem')).toHaveLength(1);
});
