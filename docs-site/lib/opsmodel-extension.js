'use strict'

/**
 * Port of new_docs/tools/ops_adoc_ext.rb for the Antora/Asciidoctor.js build.
 *
 * `opsmodel:Name[]` is the in-app Help macro that opens a companion model in
 * RAPTOR Studio.  On the public documentation site there is no application
 * scheme to hand the file to, so the same macro becomes a normal download
 * link.  The Antora content builder normally rewrites these macros to the
 * site's own attachment resource ID (`media:attachment$models/Name.rbds`);
 * this extension is the fallback for a page that is converted directly from
 * the canonical docs without that step.
 */
module.exports = function () {
  this.inlineMacro(function () {
    this.named('opsmodel')
    this.positionalAttributes('caption')
    this.process(function (parent, target) {
      const stem = target.replace(/\.(rbds|rbd)$/, '')
      const href = `https://github.com/OpenPowerShift/RaptorStudio/raw/main/new_docs/models/${stem}.rbds`
      const label = `Download ${stem}.rbds`
      return this.createInline(parent, 'anchor', label, { type: 'link', target: href })
    })
  })
}
