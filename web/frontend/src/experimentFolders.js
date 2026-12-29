import { fetchWithCsrfToken } from './api/csrfRequest';
import { cleanServerPath } from './serverPaths';

const VD2_FOLDERS = '/api/pump-probe-vd2/protocol/folders';
const V0_DATA = '/api/pump-probe-v0/data';

export async function listExperimentFolders(experiment, value, kind = 'folder', signal) {
  const path = cleanServerPath(value);
  const v0 = experiment === 'v0';
  const query = new URLSearchParams({ [v0 ? 'path' : 'folder']: path });
  if (kind === 'manifest') query.set('kind', kind);
  const response = await fetchWithCsrfToken(`${v0 ? V0_DATA + '/list' : VD2_FOLDERS}?${query}`, signal ? {signal} : undefined);
  const data = await response.json();
  if (response.status === 404 && (data.code === 'FOLDER_MISSING' || data.error === 'Folder does not exist')) {
    return { missing: true, folder: data.path || data.folder || path, root: data.root };
  }
  if (!response.ok || !data.success) throw new Error(data.error || `Could not open folder (HTTP ${response.status})`);
  if (!v0) return data;
  return { folder: data.path, parent: data.parent === data.path ? null : data.parent, root: data.root,
    folders: (data.entries || []).filter(entry => entry.is_dir) };
}

export async function createExperimentFolder(experiment, value) {
  const path = cleanServerPath(value);
  const v0 = experiment === 'v0';
  const response = await fetchWithCsrfToken(v0 ? V0_DATA + '/folder' : VD2_FOLDERS, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(v0 ? { path } : { folder: path }),
  });
  const data = await response.json();
  if (!response.ok || !data.success) throw new Error(data.error || `Could not create folder (HTTP ${response.status})`);
  return v0 ? data.path : data.folder;
}

export async function confirmExperimentFolder(experiment, value, signal) {
  if (!cleanServerPath(value)) throw new Error('Enter a folder path or choose a folder.');
  const listing = await listExperimentFolders(experiment, value, 'folder', signal);
  if (signal?.aborted) throw new Error('Plan stopped.');
  if (!listing.missing) return listing.folder;
  if (!window.confirm(`Create folder “${listing.folder}”? Cancel to choose an existing folder.`)) return null;
  return createExperimentFolder(experiment, listing.folder);
}
