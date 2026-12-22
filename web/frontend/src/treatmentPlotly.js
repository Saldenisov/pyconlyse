import Plotly from 'plotly.js-dist';

export function safePlot(plotNode, traces, layout, config) {
  if (!plotNode?.isConnected) {
    return Promise.resolve();
  }
  return Plotly.react(plotNode, traces, layout, config).catch(() => undefined);
}

export async function safeResize(plotNode) {
  if (!plotNode?.isConnected || !plotNode._fullLayout) {
    return;
  }
  try {
    await Plotly.Plots.resize(plotNode);
  } catch (_error) {
    // Plotly can briefly lose internal layout while React/hot reload redraws.
  }
}

export function safePurge(plotNode) {
  if (!plotNode) {
    return;
  }
  try {
    Plotly.purge(plotNode);
  } catch (_error) {
    // Ignore Plotly teardown races.
  }
}
