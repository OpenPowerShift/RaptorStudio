'use strict'

/**
 * Lines up columns of numbers in tables.
 *
 * A column whose cells are all numbers is right-aligned, with its heading over
 * it.  Where the cells have the same unit and a few decimals, the shorter ones
 * are padded so that the decimal points stand under each other.  The PDF manual
 * follows the same rules (manual/theme/table_numbers.rb): change both together,
 * tests/unit/test_pdf_manual.py compares them.
 */
const FIGURE_SPACE = '\u2007' // as wide as a digit
const PUNCTUATION_SPACE = '\u2008' // as wide as a full stop
const UNIT = '%|‰|×|x|s|min|h|hours?|days?|weeks?|months?|years?|k|M|kW|MW|MWh|GWh|kV|km|m|mm|pt|px|kB|MB|GB'
const NUMBER = new RegExp(
  '^([~≈<>≤≥±+\\-−–]?[$€£]?)(\\d{1,3}(?:[,\\u202f\\u00a0]\\d{3})+|\\d+)(?:\\.(\\d+))?(\\s*(?:' + UNIT + '))?$'
)
const EMPTY = ['', '-', '–', '—', '…', 'n/a', 'none']
const MAX_PAD = 4

const plain = (text) =>
  text
    .replace(/<\/?(?:strong|em)[^>]*>/g, '')
    .replace(/&#8201;/g, ' ')
    .replace(/&#8211;/g, '–')
    .replace(/&#8212;/g, '—')
    .replace(/[\u200b]/g, '')
    .trim()

const parse = (text) => NUMBER.exec(plain(text))

function matchesOf (texts) {
  const values = texts.filter((it) => !EMPTY.includes(plain(it).toLowerCase()))
  if (values.length < 2) return null
  const matches = values.map(parse)
  return matches.every(Boolean) ? matches : null
}

function padding (fraction, longest) {
  const missing = longest - (fraction || '').length
  if (!longest || !missing) return ''
  return (fraction ? '' : PUNCTUATION_SPACE) + FIGURE_SPACE.repeat(missing)
}

const span = (cell, name) => {
  const value = cell[name]
  return typeof value === 'number' ? value : 1
}

function alignTable (table) {
  const rows = table.getRows()
  const body = rows.getBody().concat(rows.getFoot())
  const head = rows.getHead()
  if (!body.length) return
  if (![...body, ...head].every((row) => row.every((c) => span(c, 'colspan') === 1 && span(c, 'rowspan') === 1))) return
  table.getColumns().forEach((_, index) => {
    const cells = body.map((row) => row[index]).filter(Boolean)
    if (cells.some((c) => ['asciidoc', 'literal'].includes(String(c.style)) || c.getAttribute('halign') !== 'left')) return
    const texts = cells.map((c) => c.getText())
    const matches = matchesOf(texts)
    if (!matches) return
    let longest = Math.max(...matches.map((m) => (m[3] || '').length))
    if (longest > MAX_PAD || new Set(matches.map((m) => (m[4] || '').trim())).size > 1) longest = 0
    cells.forEach((cell, i) => {
      cell.setAttribute('halign', 'right')
      const match = parse(texts[i])
      const pad = match && padding(match[3], longest)
      if (!pad) return
      const number = match[3] ? `${match[2]}.${match[3]}` : match[2]
      const padded = texts[i].replace(number, () => number + pad)
      cell.$text = () => padded
      cell.$content = () => [padded]
    })
    head.forEach((row) => row[index] && row[index].setAttribute('halign', 'right'))
  })
}

module.exports = function () {
  this.treeProcessor(function () {
    this.process(function (doc) {
      doc.findBy({ context: 'table' }).forEach(alignTable)
      return doc
    })
  })
}
module.exports.isNumeric = (texts) => Boolean(matchesOf(texts))
module.exports.alignTable = alignTable
