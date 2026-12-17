#!/usr/bin/env node
// Render AsciiMath formulas to standalone SVG using the vendored MathJax
// node package (mathjax-full).  Read a JSON request on stdin and write a
// JSON response on stdout:
//   {"formulas": [{"expr": "...", "display": false, "max_width": 430}]}
//   {"results": [{"ok": true, "svg": "<svg ...>", "width": 123.4, "height": 22.1}, ...]}
const fs = require('fs');

function readStdin() {
  return fs.readFileSync(0, 'utf8');
}

function cleanSvg(raw, widthPt, heightPt) {
  let svg = raw.trim();
  const vbMatch = svg.match(/viewBox="([^"]+)"/);
  const viewBox = vbMatch ? vbMatch[1] : '0 0 1000 1000';
  // Replace MathJax's ex-based root element with explicit point dimensions
  // Prawn SVG can place reliably.  Keep the viewBox coordinate system.
  svg = svg.replace(/^<svg\b[^>]*>/, () =>
    `<svg xmlns="http://www.w3.org/2000/svg" width="${widthPt.toFixed(2)}pt" ` +
    `height="${heightPt.toFixed(2)}pt" viewBox="${viewBox}">`);
  // MathJax emits fill/stroke="currentColor" and a zero-width stroke group;
  // Prawn SVG has no currentColor, so resolve it to the manual's ink colour
  // and drop the no-op stroke attributes.
  svg = svg.replace(/ stroke="currentColor"/g, '')
           .replace(/ stroke-width="0"/g, '')
           .replace(/currentColor/g, '#0B2340')
           .replace(/\s+data-(?:mml-node|c)="[^"]*"/g, '');
  return svg;
}

function main() {
  const req = JSON.parse(readStdin());
  const formulas = req.formulas || [];
  const {mathjax} = require('mathjax-full/js/mathjax.js');
  const {AsciiMath} = require('mathjax-full/js/input/asciimath.js');
  const {SVG} = require('mathjax-full/js/output/svg.js');
  const {liteAdaptor} = require('mathjax-full/js/adaptors/liteAdaptor.js');
  const {RegisterHTMLHandler} = require('mathjax-full/js/handlers/html.js');
  const adaptor = liteAdaptor();
  RegisterHTMLHandler(adaptor);
  const input = new AsciiMath({});
  const output = new SVG({fontCache: 'none'});
  const html = mathjax.document('', {InputJax: input, OutputJax: output});
  const results = [];
  for (const item of formulas) {
    try {
      const display = !!item.display;
      const fontPt = display ? 11.5 : 10.8;
      const expr = String(item.expr || '').replace(/\r?\n/g, ' ');
      const node = html.convert(expr, {
        display, em: 16, ex: 8, containerWidth: 100000,
      });
      let raw = adaptor.innerHTML(node);
      const vb = raw.match(/viewBox="([^"]+)"/);
      if (!vb) throw new Error('MathJax produced SVG without a viewBox');
      const parts = vb[1].trim().split(/\s+/).map(Number);
      if (parts.length !== 4 || parts.some(Number.isNaN)) {
        throw new Error('invalid MathJax viewBox');
      }
      let [, , vbW, vbH] = parts;
      let width = (vbW / 1000.0) * fontPt;
      let height = (vbH / 1000.0) * fontPt;
      const maxWidth = Number(item.max_width || 0);
      if (maxWidth > 0 && width > maxWidth) {
        const scale = maxWidth / width;
        width *= scale;
        height *= scale;
      }
      const svg = cleanSvg(raw, width, height);
      results.push({ok: true, svg, width, height});
    } catch (err) {
      results.push({ok: false, error: String(err && err.message ? err.message : err)});
    }
  }
  process.stdout.write(JSON.stringify({results}));
}

try {
  main();
} catch (err) {
  process.stderr.write((err && err.stack ? err.stack : String(err)) + '\n');
  process.exit(1);
}
