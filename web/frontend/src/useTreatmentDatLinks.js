import { useEffect, useMemo, useState } from 'react';
import { serverPathParent } from './serverPaths';

const key = path => String(path || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
const isH5 = file => /\.h(?:5|df5)$/i.test(file.name);
const nameOf = file => file.name.replace(/\.h(?:5|df5)$/i, '').toLowerCase();

// Old exports predate project provenance. Match whole names only, never sample prefixes.
function legacyTargets(dat, listing, cache) {
  const stem = dat.name.replace(/\.dat$/i, '').toLowerCase();
  const exact = listing.files.filter(file => isH5(file) && nameOf(file) === stem);
  if (exact.length === 1) return [exact[0].path];
  const base = stem.replace(/_(?:average|spectral|fluorescence|fluo)$/, '');
  const sample = base.replace(/_[\d.]+nm_g\d+(?:_blaze[\d.]+)?_[\d.]+(?:ps|ns|us|ms|s)_x\d+$/, '');
  const matches = listing.folders.filter(folder => [base, sample].includes(folder.name.toLowerCase()));
  if (matches.length !== 1) return [];
  const folder = matches[0].path;
  const children = cache[folder];
  if (!children) return [folder + '/']; // Reveal the folder before resolving its contents.
  const signals = children.files.filter(file => isH5(file) && !/^(?:bruit|noise|dark)$/i.test(nameOf(file)));
  if (/_(?:fluorescence|fluo)$/.test(stem)) {
    const fluo = signals.filter(file => nameOf(file) === 'fluorescence');
    return fluo.length === 1 ? [fluo[0].path] : [];
  }
  const paired = signals.filter(file => nameOf(file) === matches[0].name.toLowerCase() || /^paired-/.test(nameOf(file)));
  const phases = signals.filter(file => /^(?:abs|absorption|base)$/.test(nameOf(file)));
  if (paired.length === 1 && !phases.length) return [paired[0].path];
  if (!paired.length && phases.length === 2 && phases.some(file => nameOf(file) === 'base')) {
    return phases.map(file => file.path);
  }
  return [];
}

export function datLinks(path, cache, root) {
  const dat = key(path);
  const files = new Set(), folders = new Set(), expand = new Set();
  const links = { dat, files, folders, expand };
  if (!dat || !root || !dat.startsWith(key(root) + '/')) return links;
  const listings = new Map(Object.entries(cache).map(([dir, value]) => [key(dir), value]));
  const listing = listings.get(key(serverPathParent(path)));
  const result = listing?.files.find(file => key(file.path) === dat);
  if (!result) return links;
  const targets = result.source_h5_paths ?? legacyTargets(result, listing, cache);
  for (const target of targets) {
    const file = key(target);
    if (!file.startsWith(key(root) + '/')) continue;
    const pending = target.endsWith('/');
    const parent = pending ? file : key(serverPathParent(target));
    let dir = key(root);
    // Walk only directories returned by the browser. Preserve server spelling and separators.
    while (dir !== parent) {
      const child = listings.get(dir)?.folders.find(item => {
        const candidate = key(item.path);
        return candidate.length > dir.length && (parent === candidate || parent.startsWith(candidate + '/'));
      });
      if (!child) break;
      expand.add(child.path);
      dir = key(child.path);
    }
    if (pending || dir !== parent || !listings.get(parent)?.files.some(item => key(item.path) === file)) continue;
    files.add(file);
    folders.add(parent);
  }
  return links;
}

export default function useTreatmentDatLinks({ initialDat, cache, root, loadFolderTreeNode, setError }) {
  const [selected, select] = useState(initialDat || '');
  const [collapsed, setCollapsed] = useState(new Set());
  useEffect(() => { select(initialDat || ''); }, [initialDat]);
  const [reveal, setReveal] = useState(initialDat || '');
  const links = useMemo(() => datLinks(reveal, cache, root), [reveal, cache, root]);
  useEffect(() => {
    setCollapsed(new Set());
    // Avoid moving a DAT row between the two clicks of a double-click.
    const timer = window.setTimeout(() => setReveal(selected), 400);
    return () => window.clearTimeout(timer);
  }, [selected]);
  const autoOpen = path => links.expand.has(path) && !collapsed.has(path);
  useEffect(() => {
    if (reveal !== selected) return undefined;
    let active = true;
    for (const folder of links.expand) {
      if (!cache[folder] && !collapsed.has(folder)) {
        loadFolderTreeNode(folder).catch(error => { if (active) setError(error.message); });
      }
    }
    return () => { active = false; };
  }, [cache, collapsed, links, loadFolderTreeNode, reveal, selected, setError]);
  return {
    select, autoOpen,
    collapse: path => setCollapsed(previous => new Set(previous).add(path)),
    folderClass: path => selected === reveal && links.folders.has(key(path)) ? ' is-dat-source-folder' : '',
    fileClass: path => key(path) === key(selected) ? ' is-active-dat' :
      selected === reveal && links.files.has(key(path)) ? ' is-dat-source' : '',
  };
}
