/*
 * Click-to-enlarge lightbox for block images marked by
 * lib/lightbox-extension.js (role `lightbox`).
 *
 * Click (or Enter/Space on) an image: it opens in an overlay at its native
 * resolution. The mouse wheel zooms around the pointer, a drag pans, double
 * click returns to native size, + / - / 0 zoom from the keyboard. Esc, the
 * close button or a click on the backdrop closes it and gives focus back.
 */
(function () {
  'use strict'

  var images = document.querySelectorAll('.imageblock.lightbox img')
  if (!images.length) return

  var MIN_SCALE = 0.1
  var MAX_SCALE = 16
  var STEP = 1.2

  var overlay, stage, picture, closeButton, hint
  var scale = 1
  var x = 0
  var y = 0
  var opener = null
  var drag = null
  var moved = false

  function build () {
    overlay = document.createElement('div')
    overlay.className = 'lightbox-overlay'
    overlay.setAttribute('role', 'dialog')
    overlay.setAttribute('aria-modal', 'true')
    overlay.hidden = true

    stage = document.createElement('div')
    stage.className = 'lightbox-stage'
    picture = document.createElement('img')
    picture.className = 'lightbox-image'
    picture.draggable = false
    stage.appendChild(picture)

    closeButton = document.createElement('button')
    closeButton.type = 'button'
    closeButton.className = 'lightbox-close'
    closeButton.setAttribute('aria-label', 'Close the enlarged image')
    closeButton.title = 'Close (Esc)'
    closeButton.textContent = '\u00d7'

    hint = document.createElement('div')
    hint.className = 'lightbox-hint'
    hint.textContent = 'Wheel to zoom \u00b7 drag to move \u00b7 double-click for actual size \u00b7 Esc to close'

    overlay.appendChild(stage)
    overlay.appendChild(closeButton)
    overlay.appendChild(hint)
    document.body.appendChild(overlay)

    closeButton.addEventListener('click', close)
    overlay.addEventListener('click', function (event) {
      // The click that ends a drag is not a request to close.
      if (moved) { moved = false; return }
      if (event.target === overlay || event.target === stage) close()
    })
    overlay.addEventListener('wheel', onWheel, { passive: false })
    picture.addEventListener('mousedown', onDown)
    picture.addEventListener('dblclick', function () { reset() })
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', function () { drag = null; overlay.classList.remove('is-dragging') })
    overlay.addEventListener('keydown', onKey)
  }

  function apply () {
    picture.style.transform = 'translate(' + x + 'px, ' + y + 'px) scale(' + scale + ')'
  }

  function naturalSize (source) {
    // An SVG can report no natural size; fall back to how big it is drawn.
    var w = source.naturalWidth
    var h = source.naturalHeight
    if (!w || !h) {
      var box = source.getBoundingClientRect()
      w = box.width
      h = box.height
    }
    return { w: w, h: h }
  }

  function reset () {
    scale = 1
    x = 0
    y = 0
    apply()
  }

  function zoomAt (factor, clientX, clientY) {
    var next = Math.min(MAX_SCALE, Math.max(MIN_SCALE, scale * factor))
    if (next === scale) return
    // Keep the point under the pointer fixed: the image's origin is its
    // centre, which sits at the viewport centre plus the pan offset.
    var cx = window.innerWidth / 2 + x
    var cy = window.innerHeight / 2 + y
    var ratio = next / scale
    x += (clientX - cx) * (1 - ratio)
    y += (clientY - cy) * (1 - ratio)
    scale = next
    apply()
  }

  function onWheel (event) {
    event.preventDefault()
    zoomAt(event.deltaY < 0 ? STEP : 1 / STEP, event.clientX, event.clientY)
  }

  function onDown (event) {
    if (event.button !== 0) return
    event.preventDefault()
    drag = { x: event.clientX - x, y: event.clientY - y, startX: event.clientX, startY: event.clientY }
    moved = false
    overlay.classList.add('is-dragging')
  }

  function onMove (event) {
    if (!drag) return
    if (Math.abs(event.clientX - drag.startX) + Math.abs(event.clientY - drag.startY) > 3) moved = true
    x = event.clientX - drag.x
    y = event.clientY - drag.y
    apply()
  }

  function onKey (event) {
    var centreX = window.innerWidth / 2
    var centreY = window.innerHeight / 2
    if (event.key === 'Escape') {
      event.preventDefault()
      close()
    } else if (event.key === '+' || event.key === '=') {
      zoomAt(STEP, centreX + x, centreY + y)
    } else if (event.key === '-') {
      zoomAt(1 / STEP, centreX + x, centreY + y)
    } else if (event.key === '0') {
      reset()
    } else if (event.key === 'Tab') {
      // The close button is the only control: keep focus in the dialog.
      event.preventDefault()
      closeButton.focus()
    }
  }

  function open (source) {
    if (!overlay) build()
    opener = source
    var size = naturalSize(source)
    picture.src = source.currentSrc || source.src
    picture.alt = source.alt || ''
    picture.style.width = size.w + 'px'
    picture.style.height = size.h + 'px'
    overlay.setAttribute('aria-label', source.alt ? 'Enlarged image: ' + source.alt : 'Enlarged image')
    moved = false
    reset()
    overlay.hidden = false
    document.documentElement.classList.add('lightbox-open')
    closeButton.focus()
  }

  function close () {
    if (!overlay || overlay.hidden) return
    overlay.hidden = true
    drag = null
    document.documentElement.classList.remove('lightbox-open')
    if (opener) opener.focus()
    opener = null
  }

  images.forEach(function (img) {
    img.setAttribute('tabindex', '0')
    img.setAttribute('role', 'button')
    img.setAttribute('title', 'Click to enlarge')
    img.addEventListener('click', function () { open(img) })
    img.addEventListener('keydown', function (event) {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault()
        open(img)
      }
    })
  })

  window.raptorLightbox = { open: open, close: close }
})()
