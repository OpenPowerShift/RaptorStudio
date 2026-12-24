# PDF manual: quality plan

The PDF manual is one book made from the User Guide, the Reference Manual, the
formulas and the shortcut list. This plan says what a good technical manual
must do, where the manual fell short, what changes, and how each point is kept
true by a check. The criteria follow the themes of IEC/IEEE 82079-1
(information for use) and ISO/IEC/IEEE 26514 (user documentation). They are a
working list, not a claim of conformity.

## What the manual must do

| # | Requirement | How it is checked |
|---|---|---|
| 1 | The reader can find any topic: contents, part openers, index, bookmarks, page numbers on cross-references | `tools/check_manual_pdf.py` |
| 2 | The edition is identified on the cover, on an edition page and in every footer | `test_pdf_manual.py`, checker |
| 3 | It says who it is for, what the software is for, and the limits of its results | front matter |
| 4 | It moves from learning, to how things work, to looking things up, and each part says how it follows from the last | part openers |
| 5 | Every entry has the same shape, and its facts stay together on one page | theme extension |
| 6 | Text is comfortable to read: space between paragraphs, lists and tables; no walls of text | theme; `test_pdf_manual.py` (paragraph length) |
| 7 | Tables follow scientific practice: numbers right-aligned or aligned on the decimal point, headings over their numbers, text to the left | theme extension |
| 8 | Nothing from the build shows: no raw HTML, markup, unresolved reference or web-only instruction | checker |
| 9 | Pages are well used: no page with a stray line, no heading at the foot of a page | checker |
| 10 | Formulas are correct, legible and explained | review |

## What was wrong (baseline: 714 pages)

- A blank line ended the document header early, so the manual had no contents
  list and the cover had no version.
- The theme set no space after paragraphs, lists, tables or figures.
- 45 short reference chapters sat in one part; two parts held one chapter each.
- Part pages listed nothing; cross-references gave no page.
- Facts blocks split across pages. Numbers were left-aligned.
- "Reading results" was six pages of unbroken text with stray `+` signs.
- The web page's copyright footer was printed as HTML in the formulas chapter.
- `P_sys` was typeset as P with subscript s, then "ys".

## Work

- [x] Document header, contents, edition page, front matter
- [x] Theme: spacing, sizes, chapter and part openers, facts panel
- [x] Extension: numeric columns, page references, index
- [x] Builder: parts in reading order, web-only blocks removed, excerpt builds
- [x] Content: Reading results, other long paragraphs, formulas
- [x] Numeric alignment on the documentation site (the application's own tables
  follow in a separate change)
- [x] Checker, tests, README, CI
- [x] Full build, page-by-page review
