'use strict'

// Checks lib/lightbox-extension.js with Antora's own Asciidoctor.js:
// block images get the `lightbox` role; linked images and `no-lightbox`
// ones do not. Run by `npm run check`.
const assert = require('assert')
const path = require('path')
const Asciidoctor = require('@asciidoctor/core')

const asciidoctor = Asciidoctor()
const registry = asciidoctor.Extensions.create()
require(path.join(__dirname, '..', 'lib', 'lightbox-extension.js')).call(registry)

const source = [
  'image::shot.png[A screenshot]',
  '',
  'image::linked.png[Linked,link=https://example.org]',
  '',
  '[.no-lightbox]',
  'image::logo.png[Logo]',
  '',
  'Inline image:icon.png[Icon] stays as it is.',
  '',
  '|===',
  'a|image::in-table.png[In a table]',
  '|===',
].join('\n')

const html = asciidoctor.convert(source, { extension_registry: registry, safe: 'safe' })

function blockClass (target) {
  const at = html.indexOf(`src="${target}"`)
  assert.ok(at >= 0, `${target} not rendered`)
  const start = html.lastIndexOf('<div class="imageblock', at)
  return html.slice(start, html.indexOf('>', start))
}

assert.match(blockClass('shot.png'), /(?:^|[ "])lightbox(?:[ "]|$)/, 'a block image gets the lightbox role')
assert.match(blockClass('in-table.png'), /(?:^|[ "])lightbox(?:[ "]|$)/, 'an image in an AsciiDoc table cell too')
assert.doesNotMatch(blockClass('linked.png'), /(?:^|[ "])lightbox(?:[ "]|$)/, 'a linked image keeps its link')
assert.doesNotMatch(blockClass('logo.png'), /(?:^|[ "])lightbox(?:[ "]|$)/, 'no-lightbox opts out')
assert.doesNotMatch(html.slice(html.indexOf('icon.png') - 80, html.indexOf('icon.png')), /lightbox/,
  'inline images are not marked')
console.log('lightbox extension: ok')
