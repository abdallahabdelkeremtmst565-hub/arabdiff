# arabdiff

Compare an Arabic text with its copy (retyped from a scan, OCR output, translated back, edited by a proofreader) and
separate the differences that matter from the ones that do not. Local, standard library only, no network, no install.

A plain diff flags every changed hamza, diacritic or digit script as an error. arabdiff labels each difference:

- **real**: changed number, changed word, missing word, extra word, word order, added or removed punctuation.
- **cosmetic**: diacritics, tatweel, hamza/alef forms, ya/alef maqsura, ta marbuta, Persian letter variants,
  Arabic vs Western digits, number grouping (1,234 vs 1234), punctuation style (، vs ,), Latin case.

## Use

```
python3 arabdiff.py compare --a original.txt --b copy.txt --out report
python3 arabdiff.py compare --a-dir originals --b-dir copies --out report      # same file names are paired
python3 arabdiff.py compare --csv pairs.csv --a-col original --b-col copy --id-col id --out report   # .csv or .xlsx
```

Options: `--strict letter_forms,diacritics` treats those kinds as real. `--fail-on-real` exits 1 when a real
difference, an item to review, or a skipped pair exists (for scripts). `--raw` turns off the apostrophe guard on formula-like cells in report.csv.
Output: `report.csv`, `report.html` (right-to-left, escaped), `summary.md`. Your files are never changed.

## Measured on invented data

300 invented pairs (176 with one known real error, 124 cosmetic only), `examples/before_after.py`:

| | plain word diff | arabdiff |
|---|---|---|
| real errors caught | 100% | 100% |
| clean pairs wrongly flagged | 118 of 124 | 0 of 124 |
| rows read per 100 pairs | 322 | 59 |

See `examples/output/before_after.md`. This shows the labelling works on made-up sentences with one edit each.
It is not a measure on real proofreading work.

## Limits

- Words are matched after normalising. Differences in hamza or alef shape, diacritics, tatweel, digits and case are
  cosmetic. Letters that can change a word (ي/ى as in علي/على, ه/ة as in مدرسة/مدرسه) are shown as `review`, not cosmetic: look at them.
  A hamza that changes a meaning is still cosmetic; use `--strict letter_forms` if that matters to you.
- For .xlsx the first tab is found through the workbook's own tab list; if that cannot be resolved the file is refused. A formula cell with no saved result (file never calculated in Excel) is read as blank and a warning says how many.
- Pairs are matched in a worker process with a time limit. If the system does not allow worker processes (for example no POSIX semaphores), matching runs in the main process with a SIGALRM time budget at the same deadline; on platforms without SIGALRM (Windows) any pair that is not identical and is over 100,000,000 words-A-times-words-B is skipped instead, since there is no portable in-process timer.
- A word moved more than 6 words away shows as missing plus extra, not word order.
- Texts over 60,000 words, 20 MB per .txt, 5,000 pairs per run are refused with a clear message. Split them.
- Very repetitive text: any token repeated more than 8 times in the copy is treated as background when matching,
  which keeps comparison near-linear (60000 repeated tokens, one side reversed, compares in under a second).
  Differences in those runs may be attributed less precisely, but every such pair is still compared and reported.
- Each pair is matched in its own worker process with a 10 second wall-clock deadline; a pair past it has its
  process terminated (CPU and memory reclaimed), is skipped, and is named in summary.md and report.html under
  "Skipped as too complex to compare safely". Split that text and run again. A skipped pair is unverified, so
  with --fail-on-real it makes the run exit 1. A whole run stops after 2 hours; pairs not yet compared are
  skipped the same way. A cheap pre-spawn estimate also skips very repetitive large texts (over 300000 estimated
  matcher steps) before any work starts, unless the two texts are identical or near-identical (95% token
  overlap), which match in one pass; the deadline backstops that bypass. On Linux the worker asks the kernel to
  kill it if the parent dies (PR_SET_PDEATHSIG). On other platforms a force-killed parent can leave one worker
  running until its match finishes; the 2 hour run cap only bounds runs whose parent is alive.
- A .csv field cannot hold the slow shape: the csv module refuses fields over 131072 characters, so long-text
  attacks come through folder mode or .xlsx, and the process isolation above covers those. The 20 MB text limit
  applies to .txt files in folder mode; .csv/.xlsx rows are limited by the csv field cap and the file limits.
- Invisible and bidi marks (zero-width, direction overrides, isolates and deprecated controls U+202A-U+202E and
  U+2060-U+206F, U+180E, U+2800, tag chars, variation selectors) are ignored inside texts and stripped from pair
  names, so a file name cannot visually reorder a report row. ZWNJ and ZWJ are kept inside words, stripped from
  names only.
- No stemming, no spell check, no meaning check. It tells you what differs, not which side is right.
- CSV is read as UTF-8, UTF-16 or Windows-1256. Only the first sheet of an .xlsx is read.
- Line numbers are the lines where the word starts.

## Tests

`python3 -W error -m unittest discover -s tests` (39 tests). CI runs it on Python 3.9 to 3.13 with actions pinned
to commit SHAs.

MIT licence.
