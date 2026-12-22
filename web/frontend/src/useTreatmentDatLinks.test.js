import { datLinks } from './useTreatmentDatLinks';

const root = 'E:\\Data', folder = root + '\\PS';
function resolve(name, signals, fields = {}) {
  const path = root + '\\' + name;
  return datLinks(path, {
    [root]: {folders:[{name:'PS',path:folder}],files:[{path,name,...fields}]},
    [folder]: {folders:[], files:signals.map(name => ({name,path:folder+'\\'+name}))},
  }, root);
}

test('legacy exports resolve only unambiguous signal containers', () => {
  for (const file of ['PS_fluorescence.dat','PS_500nm_G3_Blaze500_50ns_X35_fluo.dat']) {
    const links = resolve(file,['BRUIT.h5','FLUORESCENCE.h5']);
    expect([...links.files]).toEqual(['e:/data/ps/fluorescence.h5']);
    expect([...links.folders]).toEqual(['e:/data/ps']);
  }
  expect(resolve('PS_average.dat',['PS.h5','BRUIT.h5']).files.size).toBe(1);
  expect(resolve('PS_spectral.dat',['ABS.h5','BASE.h5','BRUIT.h5']).files.size).toBe(2);
  expect(resolve('PS_spectral.dat',['PAIRED-a.h5','PAIRED-b.h5']).files.size).toBe(0);
  expect(resolve('PS_2_spectral.dat',['PS.h5']).files.size).toBe(0);
  expect(resolve('PS_average.dat',['PS.h5'],{source_h5_paths:[]}).files.size).toBe(0);
});

test('same-folder DAT links to a same-stem H5 and missing sources remain unhighlighted', () => {
  const path = root + '\\PS.dat';
  const cache = { [root]:{folders:[],files:[{path,name:'PS.dat'},{path:root+'\\PS.h5',name:'PS.h5'}]} };
  expect([...datLinks(path,cache,root).files]).toEqual(['e:/data/ps.h5']);
  expect(resolve('PS_average.dat',['PS.h5'],{source_h5_paths:[folder+'\\missing.h5']}).files.size).toBe(0);
});
