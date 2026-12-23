// Export the same practice components and media as /help, without an app server.
const path = require('node:path');
const webpack = require('webpack');
const TerserPlugin = require('terser-webpack-plugin');

const filename = 'Pyconlyse-Web-Help.html';
const output = path.resolve(__dirname, '../../../output/operator-guide');

function standalonePage(compiler) {
  compiler.hooks.thisCompilation.tap('OperatorGuide', compilation => {
    compilation.hooks.processAssets.tap({
      name: 'OperatorGuide',
      stage: webpack.Compilation.PROCESS_ASSETS_STAGE_SUMMARIZE,
    }, () => {
      const assets = compilation.getAssets();
      if (assets.length !== 1 || assets[0].name !== 'guide.js') {
        throw new Error('All chapters and media must be embedded in guide.js');
      }
      const script = assets[0].source.source().toString().replace(/<\/script/gi, '<\\/script');
      const html = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\';',
        'script-src \'unsafe-inline\'; style-src \'unsafe-inline\'; img-src data: blob:;',
        'media-src data: blob:; font-src data:; connect-src \'none\'; form-action \'none\'; base-uri \'none\'">',
        '<title>Pyconlyse Web · Operator guide</title></head>',
        '<body><div id="root"></div><script>', script, '</script></body></html>',
      ].join('\n');
      compilation.deleteAsset('guide.js');
      compilation.emitAsset(filename, new webpack.sources.RawSource(html));
    });
  });
}

webpack({
  mode: 'production',
  context: path.resolve(__dirname, '..'),
  entry: path.join(__dirname, 'operatorHelpEntry.js'),
  output: { path: output, filename: 'guide.js', publicPath: '' },
  devtool: false,
  module: {
    rules: [
      {
        test: /\.js$/, exclude: /node_modules/,
        use: { loader: 'babel-loader', options: { presets: [['@babel/preset-react', { runtime: 'automatic' }]] } },
      },
      { test: /\.css$/, use: ['style-loader', 'css-loader'] },
      { test: /\.(png|jpe?g|webm|svg|woff2?)$/i, type: 'asset/inline' },
    ],
  },
  optimization: { minimizer: [new TerserPlugin({ extractComments: false })] },
  plugins: [{ apply: standalonePage }],
  performance: { hints: false },
}, (error, stats) => {
  if (error || stats.hasErrors()) {
    console.error(error || stats.toString({ all: false, errors: true }));
    process.exitCode = 1;
    return;
  }
  console.log(path.join(output, filename));
});
