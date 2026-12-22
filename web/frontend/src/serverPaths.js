export function cleanServerPath(value) {
  let path=String(value||'').trim();
  while(path.length>=2&&['"',"'"].includes(path[0])&&path.at(-1)===path[0])path=path.slice(1,-1).trim();
  return path;
}

export function serverPathParent(value) {
  const path=cleanServerPath(value).replace(/[\\/]+$/,'');
  const position=Math.max(path.lastIndexOf('\\'),path.lastIndexOf('/'));
  if(position===2&&path[1]===':')return path.slice(0,3);
  return position===0?'/':position>0?path.slice(0,position):'';
}

export function resolveServerFolder(value, parent) {
  const path = cleanServerPath(value);
  if (!path || !parent || /^(?:[a-z]:|[\\/]|smb:\/\/)/i.test(path)) return path;
  const separator = parent.includes('\\') ? '\\' : '/';
  return parent.replace(/[\\/]+$/, '') + separator + path;
}

export function manifestTreatmentUrl(manifest,sample='') {
  const query=new URLSearchParams({profile:'VD2',manifest:cleanServerPath(manifest)});
  if(sample)query.set('sample',sample);
  return `/datatreatment?${query}`;
}

export function fluorescenceDatPath(h5) {
  if (!/[\\/]FLUORESCENCE\.h5$/i.test(h5 || '')) return '';
  const dir = serverPathParent(h5);
  const version = dir.match(/[\\/]\.versions[\\/]FLUORESCENCE[\\/](\d+)$/i);
  const folder = version ? dir.slice(0, version.index) : dir;
  const sample = folder.split(/[\\/]/).at(-1);
  const suffix = version ? '_v' + version[1] : '';
  return resolveServerFolder(sample + '_fluorescence' + suffix + '.dat', serverPathParent(folder));
}

export function fluorescenceTreatmentUrl(h5, exported) {
  const dat = exported || fluorescenceDatPath(h5);
  return dat ? '/datatreatment?' + new URLSearchParams({profile:'VD2', folder:serverPathParent(dat), dat}) : '';
}

export function sampleFluorescenceUrl(sample) {
  const signal = sample.measurements?.find(m => m.phase === 'FLUORESCENCE' && m.selected && m.status === 'completed');
  if (!signal || !sample.folder || signal.treatment_warning) return '';
  return fluorescenceTreatmentUrl(signal.h5_path || resolveServerFolder('FLUORESCENCE.h5', sample.folder), signal.dat_path);
}
