# RAPTOR Studio brand pack

![Brand sheet: logos, colours and type](png/brand-sheet.png)

The bird at dawn is the brand. The wordmark and the diagram line beside it are drawn to belong to this project alone.

Everything in `svg/` and `png/` is generated. Change `build_brand.py`, then run:

```
python brand/build_brand.py
```

It also writes the splash image, `raptor/gui/resources/raptor_logo.png`. After changing the bird scene, run
`python manual/theme/make_cover.py` too, because the manual's cover emblem is cropped from that image.

## Which file to use

| File (`svg/`, most also in `png/`) | Use |
|---|---|
| `logo-square` | Splash screen, avatars; has its own Midnight background |
| `logo-stacked-dark`, `logo-stacked-light` | Posters, title slides; transparent |
| `logo-horizontal-dark`, `logo-horizontal-light` | Web headers, documents, slides; transparent |
| `wordmark-dark`, `wordmark-light` | Where the bird is already nearby |
| `logo-mono-black`, `logo-mono-white` | One-colour print, engraving |
| `emblem` | The bird scene without words |
| `app-icon` | Square vector redraw of the application icon |
| `social-preview` | Repository and link previews, 1280 × 640 |
| `brand-sheet` | The one-page summary above |

`-dark` means *for dark backgrounds*, `-light` *for light ones*. The lettering is outlined, so no file needs a font
installed.

## The logo

- **Bird.** A geometric raptor in silhouette against sunrise, inside an open ring. Its shape and position do not change.
- **Wordmark.** "Raptor Studio" on one line in title case: "Raptor" in Space Grotesk Bold, "Studio" in Regular with
  the dawn gradient.
- **Diagram line.** A small reliability block diagram: two redundant blocks, then one in series. It says what the
  software does, and may be used alone as a divider.
- **Endorsement.** "from OpenPowerShift", with the three-wave mark unaltered from OpenPowerShift's own brand pack.

Keep clear space around the logo equal to the height of the "R". Below 240 px wide for the horizontal logo or 160 px
for the stacked one, use the wordmark or the app icon: the diagram line and endorsement stop being readable.

**Do not** set "Raptor" in wide, slanted, slashed or stencilled capitals; use vehicle or motorsport imagery;
recolour, stretch or add effects to the logo; or put the `-light` files on a dark background, or the reverse.

## The name

In text, write **RAPTOR Studio**, as the application and manual do. Title case belongs to the logo only. Do not
shorten the name to "Raptor" when you mean this product: that could be Raptor 7, or something else entirely.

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
| Midnight | `#05051A` | Logo background, bird |
| Dusk | `#4F1561` | Upper sky, large dark areas |
| Magenta | `#EA316C` | Start of the dawn gradient |
| Ember | `#F65943` | Middle of the dawn gradient |
| Tangerine | `#FB923C` | Accent shared with OpenPowerShift |
| Sun | `#FFD04A` | Small highlights only |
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
