# Swallowtail brand pack

![Brand sheet: logos, colours and type](png/brand-sheet.png)

One swallow near, others arriving behind it at dusk. The picture is the old saying, "one swallow does not make a
summer": one good run proves nothing, so Swallowtail simulates thousands.

Everything in `svg/` and `png/` is generated. Change `build_brand.py`, then run:

```
python brand/build_brand.py
```

It also writes the splash image and the application icon, `raptor_logo.png` and `raptor_icon.png` in
`raptor/gui/resources/`. After changing the scene, run `python manual/theme/make_cover.py` too, because the manual's
cover emblem is cropped from the splash image. After changing the icon, run `python installer/make_icons.py`.

## Which file to use

| File (`svg/`, most also in `png/`) | Use |
|---|---|
| `logo-square` | Splash screen, avatars; has its own Midnight background |
| `logo-stacked-dark`, `logo-stacked-light` | Posters, title slides; transparent |
| `logo-horizontal-dark`, `logo-horizontal-light` | Web headers, documents, slides; transparent |
| `wordmark-dark`, `wordmark-light` | Where the swallows are already nearby |
| `logo-mono-black`, `logo-mono-white` | One-colour print, engraving |
| `emblem` | The scene without words |
| `app-icon` | The application icon |
| `social-preview` | Repository and link previews, 1280 × 640 |
| `brand-sheet` | The one-page summary above |

`-dark` means *for dark backgrounds*, `-light` *for light ones*. The lettering is outlined, so no file needs a font
installed.

## The logo

- **Swallows.** A barn swallow in silhouette, banking over the hills, with five small ones following. The birds are
  plain silhouettes: no diagrams, symbols or eyes inside them.
- **Wordmark.** "Swallowtail" as one word: "Swallow" in Space Grotesk Bold, "tail" in Regular with the dawn gradient.
- **Endorsement.** "from OpenPowerShift", with the three-wave mark unaltered from OpenPowerShift's own brand pack. Flush
  right under the wordmark in the horizontal logo, centred in the square and stacked ones.
- **Application icon.** The near swallow alone, filling a square of faded dawn colours, with no sun or hills. The tail
  streamers are thicker, so the fork shows at small sizes.

Keep clear space around the logo equal to the height of the "S". Below 240 px wide for the horizontal logo or 160 px
for the stacked one, use the wordmark or the app icon: the flock and the endorsement stop being readable.

**Do not** recolour, stretch or add effects to the logo, rearrange the birds, or put the `-light` files on a dark
background, or the reverse.

## The name

Write **Swallowtail**: one word, one capital. Not "SwallowTail", "Swallow Tail" or "SWALLOWTAIL".

"Raptor 7" and "RAPTOR" refer to the original program from ARINC and Booz Allen Hamilton, which Swallowtail is ported from.

## Fonts

All are under the SIL Open Font Licence 1.1, so they can be used commercially, embedded and redistributed. The files
and licences are in `fonts/`.

| Font | Use | Why |
|---|---|---|
| **Space Grotesk** Bold, Medium, Regular | Logo, headings, large numbers | Technical and distinctive; already the manual's heading face |
| **IBM Plex Sans** Regular, SemiBold | Body text, tables, captions | Clear at small sizes, with distinct I, l and 1 |
| **IBM Plex Mono** Regular | Code, commands, file names | Matches Plex Sans |

If these cannot be installed, use Arial and Consolas. Never use a fallback to redraw the logo; use the files here.

## Colours

`tokens.css` has these as CSS variables.

| Name | Hex | Use |
|---|---|---|
| Midnight | `#05051A` | Logo background, swallows |
| Dusk | `#4F1561` | Upper sky, large dark areas |
| Magenta | `#EA316C` | Start of the dawn gradient |
| Ember | `#F65943` | Middle of the dawn gradient |
| Tangerine | `#FB923C` | Accent shared with OpenPowerShift |
| Sun | `#FFB457` | The sun; small highlights only |
| Navy | `#0B2340` | Text and headings on light, application chrome |
| Blue | `#1371BB` | Links and buttons |
| Mist | `#EDF2F7` | Light panels |

The logo's dawn gradient runs `#EA316C` → `#F65943` → `#FA923D`. On white it is darkened to `#C2185B` → `#C8372B` →
`#B45309`, where every stop has at least 4.5:1 contrast. Tangerine on white is only 2.3:1, so never use it for text
there.

Navy, Blue, Mist and Tangerine are the application's own colours
(`raptor/gui/resources/design_tokens.py`). The simulation-state colours in the application carry meaning and are not
brand colours.

## Marketing copy

See [MESSAGING.md](MESSAGING.md).
