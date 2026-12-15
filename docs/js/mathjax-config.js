// MathJax 3, configured for the AsciiMath that Asciidoctor emits
// (stem:[...] and [stem] blocks -> \$...\$), running from the local copy in
// ./mathjax so every STEM page typesets with no network connection.
window.MathJax = {
  loader: { load: ['input/asciimath', 'output/chtml'] },
  asciimath: { delimiters: [['\\$', '\\$']] },
  chtml: { scale: 1.0, mtextInheritFont: true }
};
