'use strict'

/**
 * Mark block images for the click-to-enlarge lightbox.
 *
 * Screenshots in the guide are scaled down to fit the text column, so their
 * labels can be hard to read. This tree processor adds the `lightbox` role
 * to every block image; the UI's `js/lightbox.js` makes a marked image open
 * in an overlay at its native resolution, where the mouse wheel zooms and a
 * drag pans.
 *
 * An image is left alone when it is already a link (`link=` or an `xref`):
 * a click must still follow it. Add the `no-lightbox` role to opt one out:
 *
 *   [.no-lightbox]
 *   image::logo.png[RAPTOR Studio]
 */
module.exports = function () {
  this.treeProcessor(function () {
    this.process(function (doc) {
      doc.findBy({ context: 'image', traverse_documents: true }).forEach(function (block) {
        if (block.hasRole('no-lightbox') || block.hasRole('lightbox')) return
        if (block.getAttribute('link')) return
        block.addRole('lightbox')
      })
      return doc
    })
  })
}
