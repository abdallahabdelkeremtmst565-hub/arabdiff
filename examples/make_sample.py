#!/usr/bin/env python3
"""Make the invented sample corpus: about 300 original/copy pairs with known truth.

Every text is invented for this corpus. Each pair gets some cosmetic variants
(diacritics, tatweel, letter forms, digit script, number grouping, punctuation
style) and maybe one real error (changed word, missing words, extra words,
changed number, word order). sample/truth.json records what was done, and
before_after.py measures arabdiff against it.

Run: python3 examples/make_sample.py
"""
import json
import os
import random

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "sample")
random.seed(20261202)

SUBJ = ["المهندس", "المدرس", "الطبيب", "المحاسب", "الكاتب", "السائق", "الخباز", "الرسام"]
VERB = ["كتب", "قرأ", "راجع", "وقع", "أرسل", "سلم", "فتح", "أغلق"]
OBJ = ["التقرير", "العقد", "الخطاب", "الملف", "الحساب", "الطلب", "الكتاب", "الباب"]
TIME = ["صباحا", "مساء", "اليوم", "غدا", "الأسبوع الماضي", "في الموعد", "قبل الظهر", "بعد العصر"]
PLACE = ["في المكتب", "في المستشفى", "في المدرسة", "في المخبز", "عند العميل", "في الورشة"]

TASHKEEL = ["ً", "ُ", "ِ", "َّ", "ْ", "ٌ", "ٍ", "ّ"]
HAMZA = {"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه"}
AR_DIG = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
AR_PUNCT = {",": "،", ";": "؛", "?": "؟"}


def add_tashkeel(word):
    return "".join(ch + (random.choice(TASHKEEL) if random.random() < 0.25 and ch.isalpha() else "") for ch in word)


def cosmetic(word, applied):
    w = word
    r = random.random()
    if r < 0.25:
        w2 = add_tashkeel(w)
        if w2 != w:
            applied.add("diacritics")
            w = w2
    elif r < 0.35 and len(w) > 3:
        w = w[:2] + "ـ" + w[2:]
        applied.add("tatweel")
    else:
        for a, b in HAMZA.items():
            if a in w and random.random() < 0.5:
                w = w.replace(a, b, 1)
                applied.add("letter_forms")
                break
    return w


def cosmetic_number(n, applied):
    r = random.random()
    if r < 0.4:
        applied.add("digit_script")
        return n.translate(AR_DIG)
    if r < 0.7 and len(n) > 3:
        applied.add("number_grouping")
        return f"{int(n):,}"
    return n


def make_pair(i):
    words = [random.choice(SUBJ), random.choice(VERB), random.choice(OBJ),
             random.choice(PLACE), random.choice(TIME)]
    number = str(random.randint(50, 99999))
    punc = random.choice([",", ";", "?"])
    a_tokens = words + [number]
    b_tokens = list(a_tokens)
    applied = set()
    real = []

    if random.random() < 0.6:
        kind = random.choice(["word", "number", "missing", "extra", "word_order"])
        real.append(kind)
        if kind == "word":
            j = random.randrange(5)
            pool = [w for w in SUBJ + VERB + OBJ if w != a_tokens[j]]
            b_tokens[j] = random.choice(pool)
        elif kind == "number":
            b_tokens[5] = str(int(number) + random.randint(1, 900))
        elif kind == "missing":
            del b_tokens[random.randrange(1, 5)]
        elif kind == "extra":
            b_tokens.insert(random.randrange(1, 5), random.choice(["جدا", "فعلا", "اليوم", "هناك"]))
        else:
            j = random.randrange(0, 3)
            b_tokens[j], b_tokens[j + 1] = b_tokens[j + 1], b_tokens[j]

    b_tokens = [cosmetic(w, applied) if not w.isdigit() else cosmetic_number(w, applied) for w in b_tokens]
    if random.random() < 0.5:
        p2 = AR_PUNCT.get(punc, punc)
        if p2 != punc:
            applied.add("punctuation_style")
    else:
        p2 = punc

    a_text = " ".join(a_tokens) + punc + "\n"
    b_text = " ".join(b_tokens) + p2 + "\n"
    return f"doc{i:03d}.txt", a_text, b_text, {"real": real, "cosmetic": sorted(applied)}


def main():
    da, db = os.path.join(OUT, "a"), os.path.join(OUT, "b")
    os.makedirs(da, exist_ok=True)
    os.makedirs(db, exist_ok=True)
    truth = {}
    for i in range(300):
        name, ta, tb, t = make_pair(i)
        with open(os.path.join(da, name), "w", encoding="utf-8") as f:
            f.write(ta)
        with open(os.path.join(db, name), "w", encoding="utf-8") as f:
            f.write(tb)
        truth[name] = t
    # one file that exists on one side only, to show the unpaired listing
    with open(os.path.join(da, "extra-only-in-a.txt"), "w", encoding="utf-8") as f:
        f.write("نص بلا مقابل.\n")
    with open(os.path.join(OUT, "truth.json"), "w", encoding="utf-8") as f:
        json.dump(truth, f, ensure_ascii=False, indent=1)
    n_real = sum(1 for t in truth.values() if t["real"])
    print(f"wrote 300 pairs to {OUT}/a and {OUT}/b ({n_real} pairs with a real error), plus truth.json")


if __name__ == "__main__":
    main()
