# Before / after: plain word diff vs arabdiff

Corpus: 300 invented pairs, 176 with one known real error, 124 with cosmetic variants only. See sample/truth.json.

| measure | plain word diff | arabdiff |
|---|---|---|
| real errors caught (recall) | 100% | 100% |
| clean pairs wrongly flagged | 118 of 124 | 0 of 124 |
| rows a reviewer reads, per 100 pairs | 322 | 59 |

A plain diff cannot tell a fixed hamza from a changed price, so it flags both. 
arabdiff filed 808 cosmetic variants separately and 45 letter variants (ي/ى, ه/ة) for review, where a reviewer can ignore them or check them last.

Method: examples/before_after.py. Data: invented, examples/make_sample.py (seed 20261202).
