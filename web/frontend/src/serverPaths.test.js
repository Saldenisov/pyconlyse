import { cleanServerPath, fluorescenceDatPath, sampleFluorescenceUrl, manifestTreatmentUrl, serverPathParent } from './serverPaths';

test('fluorescence opens the correct project-level map, including numbered runs and versions', () => {
  const sample = {folder:'E:\\test & water\\PS_2', measurements:[
    {phase:'FLUORESCENCE', selected:true, status:'completed'}
  ]};
  const params = new URL(sampleFluorescenceUrl(sample),'http://localhost').searchParams;
  expect(params.get('folder')).toBe('E:\\test & water');
  expect(params.get('dat')).toBe('E:\\test & water\\PS_2_fluorescence.dat');
  expect(fluorescenceDatPath('E:/test/PS/.versions/FLUORESCENCE/2/FLUORESCENCE.h5')).toBe('E:/test/PS_fluorescence_v2.dat');
  expect(fluorescenceDatPath('E:/test/PS/BRUIT.h5')).toBe('');
  sample.measurements[0].status = 'processing';
  expect(sampleFluorescenceUrl(sample)).toBe('');
});

test('Explorer quotes are removed without changing spaces, apostrophes or path identity',()=>{
  expect(cleanServerPath('  "E:\\DATA_VD2\\20261103\\vd2-manifest.json"  ')).toBe('E:\\DATA_VD2\\20261103\\vd2-manifest.json');
  expect(cleanServerPath('"E:\\DATA_VD2\\O\'Brien\\vd2-manifest.json"')).toBe('E:\\DATA_VD2\\O\'Brien\\vd2-manifest.json');
  expect(serverPathParent('"E:\\DATA_VD2\\20261103\\vd2-manifest.json"')).toBe('E:\\DATA_VD2\\20261103');
  expect(serverPathParent('E:\\file.json')).toBe('E:\\');
});

test('new-window manifest links preserve sample and path through URL encoding',()=>{
  const url=manifestTreatmentUrl('"E:\\DATA_VD2\\test & water\\vd2-manifest.json"','water sample');
  const query=new URL(url,'http://localhost').searchParams;
  expect(query.get('manifest')).toBe('E:\\DATA_VD2\\test & water\\vd2-manifest.json');
  expect(query.get('sample')).toBe('water sample');
});
