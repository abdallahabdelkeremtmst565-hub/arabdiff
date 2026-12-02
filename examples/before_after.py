#!/usr/bin/env python3
"""Before/after: a plain word diff vs arabdiff on the invented sample corpus.

Before: difflib.SequenceMatcher over raw words. Every changed word is a flag,
so a copy that only fixed diacritics or digit script looks full of errors.

After: arabdiff. Cosmetic variants are labelled cosmetic; only real changes
(changed or missing words, changed numbers, word order) count as real.

Measures, against sample/truth.json:
  - recall: pairs with a known real error where arabdiff found >= 1 real diff
  - false flags: pairs with NO real error where the tool still says "real"
  - flags per 100 pairs: how many rows a reviewer must read

Run: python3 examples/make_sample.py && python3 examples/before_after.py
Writes examples/output/before_after.md and .json.
"""
import difflib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import arabdiff  # noqa: E402

OUT = os.path.join(HERE, "output")
SAMPLE = os.path.join(HERE, "..", "sample")


def naive_flags(a_text, b_text):
    """Plain word diff: every non-equal opcode is one flag, all 'real'."""
    sm = difflib.SequenceMatcher(None, a_text.split(), b_text.split(), autojunk=True)
    return sum(max(i2 - i1, j2 - j1) for op, i1, i2, j1, j2 in sm.get_opcodes() if op != "equal")


def main():
    with open(os.path.join(SAMPLE, "truth.json"), encoding="utf-8") as f:
        truth = json.load(f)
    rows = []
    for name, t in sorted(truth.items()):
        with open(os.path.join(SAMPLE, "a", name), encoding="utf-8") as f:
            ta = f.read()
        with open(os.path.join(SAMPLE, "b", name), encoding="utf-8") as f:
            tb = f.read()
        diffs, _, _ = arabdiff.compare(ta, tb)
        real = sum(1 for d in diffs if d["severity"] == "real")
        rows.append({"pair": name, "has_real": bool(t["real"]), "naive": naive_flags(ta, tb),
                     "ad_real": real, "ad_review": sum(1 for d in diffs if d["severity"] == "review"),
                     "ad_cosmetic": sum(1 for d in diffs if d["severity"] == "cosmetic")})

    real_pairs = [r for r in rows if r["has_real"]]
    clean_pairs = [r for r in rows if not r["has_real"]]
    n = len(rows)

    def stat(tool_rows_key, flag_key):
        recall = sum(1 for r in real_pairs if r[flag_key] > 0) / max(1, len(real_pairs))
        false = sum(1 for r in clean_pairs if r[flag_key] > 0)
        flags = sum(r[tool_rows_key] for r in rows)
        return recall, false, flags * 100 / n

    n_recall, n_false, n_per100 = stat("naive", "naive")
    a_recall, a_false, a_per100 = stat("ad_real", "ad_real")

    result = {
        "pairs": n,
        "pairs_with_real_error": len(real_pairs),
        "before_plain_diff": {"recall": round(n_recall, 4), "false_flag_pairs": n_false,
                              "flags_per_100_pairs": round(n_per100, 1)},
        "after_arabdiff": {"recall": round(a_recall, 4), "false_flag_pairs": a_false,
                           "real_flags_per_100_pairs": round(a_per100, 1),
                           "cosmetic_rows": sum(r["ad_cosmetic"] for r in rows),
                           "review_rows": sum(r["ad_review"] for r in rows)},
    }
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "before_after.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)

    md = [
        "# Before / after: plain word diff vs arabdiff",
        "",
        f"Corpus: {n} invented pairs, {len(real_pairs)} with one known real error, "
        f"{n - len(real_pairs)} with cosmetic variants only. See sample/truth.json.",
        "",
        "| measure | plain word diff | arabdiff |",
        "|---|---|---|",
        f"| real errors caught (recall) | {n_recall:.0%} | {a_recall:.0%} |",
        f"| clean pairs wrongly flagged | {n_false} of {len(clean_pairs)} | {a_false} of {len(clean_pairs)} |",
        f"| rows a reviewer reads, per 100 pairs | {n_per100:.0f} | {a_per100:.0f} |",
        "",
        "A plain diff cannot tell a fixed hamza from a changed price, so it flags both. ",
        f"arabdiff filed {sum(r['ad_cosmetic'] for r in rows)} cosmetic variants separately and {sum(r['ad_review'] for r in rows)} letter variants (ي/ى, ه/ة) for review, "
        "where a reviewer can ignore them or check them last.",
        "",
        "Method: examples/before_after.py. Data: invented, examples/make_sample.py (seed 20261202).",
        "",
    ]
    with open(os.path.join(OUT, "before_after.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md))
    print("\n".join(md))


if __name__ == "__main__":
    main()
