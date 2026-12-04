'use strict'

/**
 * Render `[mermaid]` blocks on the public site.
 *
 * The engine-design pages use AsciiDoc's `[mermaid]` block style.  Antora's
 * Asciidoctor.js has no Mermaid block processor built in, so this extension
 * turns the block into a `<div class="mermaid">` that the UI's Mermaid
 * script renders in the browser.  The alternative would be a build-time
 * Kroki/Diagram service; keeping it client-side means the site still works
 * when the build machine has no diagram tooling or network access.
 */
module.exports = function () {
  this.block(function () {
    this.named('mermaid')
    this.onContext(['listing', 'literal'])
    this.process(function (parent, reader) {
      const source = reader.read()
      return this.createBlock(parent, 'pass', `<div class="mermaid">\n${source}\n</div>`)
    })
  })
}
