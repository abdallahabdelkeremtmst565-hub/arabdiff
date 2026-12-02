# arabdiff reference

## Kinds

| severity | kind | meaning |
|---|---|---|
| real | number | a number changed |
| real | word | one word replaced by another |
| real | missing | words in A not in B |
| real | extra | words in B not in A |
| real | word_order | same words, different order (moves up to 6 words) |
| real | changed_words | a block of words replaced by a different block |
| real | punctuation | a punctuation mark added, removed or replaced |
| review | ambiguous_letters | same text after normalising, but ي/ى or ه/ة can change the word: look at it |
| cosmetic | diacritics, tatweel, persian_letters, letter_forms, latin_case, digit_script, number_grouping, punctuation_style | same text after normalising |

## report.csv columns
pair, severity, kind, a_line, b_line, a_text, b_text, context (the four words before the difference in A).

## Skipped pairs
A pair is skipped, not compared, when any of these fires, and is listed in summary.md and report.html under
"Skipped as too complex to compare safely". Other pairs are unaffected.
- its pre-spawn estimate passes WORK_CAP (300000 matcher steps; counts only tokens that are not junk) and the
  two texts are not identical or near-identical (95% token overlap, which matches in one pass);
- its worker process runs past PAIR_DEADLINE_S (10 seconds) and is terminate()d, reclaiming CPU and memory;
- the whole run runs past RUN_DEADLINE_S (2 hours), which skips the pairs not yet compared.
A skipped pair is unverified: with --fail-on-real the run exits 1. Matching runs in a child process, so a
terminated pair leaves no threads, memory or CPU behind in the parent. On Linux the worker sets
PR_SET_PDEATHSIG so it dies with the parent; elsewhere a force-killed parent can leave one worker running until
its match finishes.

## Exit codes
0 done (or done with real differences unless --fail-on-real), 1 real differences or skipped pairs with
--fail-on-real (a skipped pair is unverified, so the run fails closed), 2 input error.

## Normalising
Removes tashkeel and tatweel; folds أ إ آ ٱ to ا, ى to ي, ئ to ي, ؤ to و, ة to ه; maps Persian ی ک ھ ہ to Arabic forms;
converts Arabic-Indic and Persian digits to ASCII; drops thousands commas; maps Arabic punctuation and quotes to Latin
for comparison; lowercases Latin; ignores zero-width and direction marks (not ZWNJ or ZWJ).
