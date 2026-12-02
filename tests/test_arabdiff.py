#!/usr/bin/env python3
"""Tests for arabdiff. Run: python3 -W error -m unittest discover -s tests -v"""
import csv
import os
import sys
import tempfile
import time
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import arabdiff  # noqa: E402

T = tempfile.mkdtemp


def rd(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def write(path, text, encoding="utf-8"):
    with open(path, "w", encoding=encoding, newline="") as f:
        f.write(text)
    return path


def kinds(diffs):
    return {d["kind"] for d in diffs}


def run_cli(args):
    return arabdiff.main(["compare", *args])


def make_xlsx(path, rows):
    def esc(s):
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    body = ""
    for i, row in enumerate(rows, 1):
        cells = "".join(f'<c r="{chr(64 + j)}{i}" t="inlineStr"><is><t>{esc(str(v))}</t></is></c>'
                        for j, v in enumerate(row, 1))
        body += f'<row r="{i}">{cells}</row>'
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
             + body + "</sheetData></worksheet>")
    ct = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/xl/worksheets/sheet1.xml" '
          'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("xl/worksheets/sheet1.xml", sheet)


class TestCosmeticKinds(unittest.TestCase):
    def one(self, a, b):
        diffs, _, _ = arabdiff.compare(a, b)
        self.assertTrue(diffs, f"no diff found for {a!r} vs {b!r}")
        for d in diffs:
            self.assertEqual(d["severity"], "cosmetic", d)
        return diffs

    def test_diacritics(self):
        self.assertIn("diacritics", kinds(self.one("قال المهندس", "قال المُهَندِس")))

    def test_tatweel(self):
        self.assertIn("tatweel", kinds(self.one("المشروع", "المــشروع")))

    def test_letter_forms(self):
        self.assertIn("letter_forms", kinds(self.one("إن النتيجة", "ان النتيجة")))

    def test_persian_letters(self):
        self.assertIn("persian_letters", kinds(self.one("کتاب", "كتاب")))

    def test_latin_case(self):
        self.assertIn("latin_case", kinds(self.one("Cairo", "caIro")))

    def test_digit_script(self):
        self.assertIn("digit_script", kinds(self.one("123", "١٢٣")))

    def test_number_grouping(self):
        self.assertIn("number_grouping", kinds(self.one("1,234", "1234")))

    def test_punctuation_style(self):
        self.assertIn("punctuation_style", kinds(self.one("جاء, ذهب", "جاء، ذهب")))

    def test_identical_text_has_no_diffs(self):
        diffs, _, _ = arabdiff.compare("نص واحد تماما 123", "نص واحد تماما 123")
        self.assertEqual(diffs, [])


class TestRealKinds(unittest.TestCase):
    def real(self, a, b):
        diffs, _, _ = arabdiff.compare(a, b)
        self.assertTrue(diffs)
        for d in diffs:
            self.assertEqual(d["severity"], "real", d)
        return diffs

    def test_number_change(self):
        self.assertIn("number", kinds(self.real("السعر 500 جنيه", "السعر 750 جنيه")))

    def test_word_change(self):
        self.assertIn("word", kinds(self.real("العقد القديم", "العقد الجديد")))

    def test_missing_words(self):
        self.assertIn("missing", kinds(self.real("قرأ المهندس التقرير كاملا", "قرأ التقرير كاملا")))

    def test_extra_words(self):
        self.assertIn("extra", kinds(self.real("قرأ التقرير", "قرأ المهندس التقرير")))

    def test_word_order(self):
        self.assertIn("word_order", kinds(self.real("x y z w", "y x z w")))

    def test_moved_word_far_apart_stays_missing_extra(self):
        d = self.real("a b c d e f g h i j", "b c d e f g h i j a")
        self.assertTrue(kinds(d) & {"missing", "extra", "word_order"})

    def test_punctuation_added_is_real(self):
        self.assertIn("punctuation", kinds(self.real("جاء ذهب", "جاء، ذهب")))

    def test_changed_words_block(self):
        d = self.real("one two three four five", "one seven eight nine five")
        self.assertTrue(kinds(d) & {"changed_words", "word"})


class TestStrictAndExitCodes(unittest.TestCase):
    def test_strict_promotes_cosmetic_to_real(self):
        diffs, _, _ = arabdiff.compare("إن", "ان", strict=("letter_forms",))
        self.assertEqual(diffs[0]["severity"], "real")

    def test_strict_unknown_kind_rejected(self):
        d = T()
        a = write(os.path.join(d, "a.txt"), "إن")
        b = write(os.path.join(d, "b.txt"), "ان")
        self.assertEqual(run_cli(["--a", a, "--b", b, "--out", os.path.join(d, "o"), "--strict", "bogus"]), 2)

    def test_fail_on_real_exit_codes(self):
        d = T()
        real_a = write(os.path.join(d, "ra.txt"), "السعر 500")
        real_b = write(os.path.join(d, "rb.txt"), "السعر 750")
        cos_a = write(os.path.join(d, "ca.txt"), "المهندس")
        cos_b = write(os.path.join(d, "cb.txt"), "المُهندس")
        self.assertEqual(run_cli(["--a", real_a, "--b", real_b, "--out", os.path.join(d, "o1"), "--fail-on-real"]), 1)
        self.assertEqual(run_cli(["--a", cos_a, "--b", cos_b, "--out", os.path.join(d, "o2"), "--fail-on-real"]), 0)

    def test_missing_file_exits_2(self):
        d = T()
        self.assertEqual(run_cli(["--a", os.path.join(d, "nope.txt"), "--b", os.path.join(d, "no.txt"),
                                  "--out", os.path.join(d, "o")]), 2)


class TestOutputs(unittest.TestCase):
    def test_writes_three_files(self):
        d = T()
        a = write(os.path.join(d, "a.txt"), "السعر 500 جنيه")
        b = write(os.path.join(d, "b.txt"), "السعر 750 جنيه")
        out = os.path.join(d, "out")
        self.assertEqual(run_cli(["--a", a, "--b", b, "--out", out]), 0)
        for name in ("report.csv", "report.html", "summary.md"):
            self.assertTrue(os.path.exists(os.path.join(out, name)), name)

    def test_html_escapes_script(self):
        d = T()
        a = write(os.path.join(d, "a.txt"), "نص عادي")
        b = write(os.path.join(d, "b.txt"), "<script>alert(1)</script> تماما")
        out = os.path.join(d, "out")
        run_cli(["--a", a, "--b", b, "--out", out])
        html = rd(os.path.join(out, "report.html"))
        self.assertNotIn("<script>", html)
        self.assertIn("&lt; script &gt;", html)

    def test_formula_guard_and_raw(self):
        d = T()
        a = write(os.path.join(d, "a.txt"), "كلمة")
        b = write(os.path.join(d, "b.txt"), "=HYPERLINK(\"http://evil\")")
        out = os.path.join(d, "out")
        run_cli(["--a", a, "--b", b, "--out", out])
        with open(os.path.join(out, "report.csv"), encoding="utf-8-sig") as f:
            cells = [c for row in csv.reader(f) for c in row]
        self.assertTrue(any(c.startswith("'= HYPERLINK") for c in cells), cells)
        out2 = os.path.join(d, "out2")
        run_cli(["--a", a, "--b", b, "--out", out2, "--raw"])
        with open(os.path.join(out2, "report.csv"), encoding="utf-8-sig") as f:
            cells = [c for row in csv.reader(f) for c in row]
        self.assertTrue(any(c.startswith("= HYPERLINK") for c in cells))

    def test_bidi_isolates_stripped_from_pair_names(self):
        d = T()
        da, db = os.path.join(d, "a"), os.path.join(d, "b")
        os.makedirs(da)
        os.makedirs(db)
        name = "doc\u2067RLO.txt"
        write(os.path.join(da, name), "السعر 100")
        write(os.path.join(db, name), "السعر 200")
        write(os.path.join(da, "alone\u202e.txt"), "بلا مقابل")
        out = os.path.join(d, "out")
        self.assertEqual(run_cli(["--a-dir", da, "--b-dir", db, "--out", out]), 0)
        html = rd(os.path.join(out, "report.html"))
        summary = rd(os.path.join(out, "summary.md"))
        with open(os.path.join(out, "report.csv"), encoding="utf-8-sig") as f:
            csv_text = f.read()
        for text in (html, summary, csv_text):
            self.assertNotIn("\u2067", text)
            self.assertNotIn("\u202e", text)
        self.assertIn("alone.txt (only in --a-dir)", summary)

    def test_bidi_marks_stripped_from_pair_names(self):
        d = T()
        da, db = os.path.join(d, "a"), os.path.join(d, "b")
        os.makedirs(da)
        os.makedirs(db)
        write(os.path.join(da, "doc\u202etxt.txt"), "السعر 100")
        write(os.path.join(db, "doc\u202etxt.txt"), "السعر 200")
        out = os.path.join(d, "out")
        self.assertEqual(run_cli(["--a-dir", da, "--b-dir", db, "--out", out]), 0)
        html = rd(os.path.join(out, "report.html"))
        summary = rd(os.path.join(out, "summary.md"))
        with open(os.path.join(out, "report.csv"), encoding="utf-8-sig") as f:
            csv_text = f.read()
        for text in (html, summary, csv_text):
            self.assertNotIn("\u202e", text)
            self.assertIn("doctxt.txt", text)

    def test_invisible_characters_ignored(self):
        diffs, ia, ib = arabdiff.compare("كلمة واحدة", "كلمة\u200b واحدة")
        self.assertEqual(diffs, [])
        self.assertEqual(ia + ib, 1)


class TestBatchAndCsv(unittest.TestCase):
    def test_dir_pairing_and_unpaired_listing(self):
        d = T()
        da, db = os.path.join(d, "a"), os.path.join(d, "b")
        os.makedirs(da)
        os.makedirs(db)
        write(os.path.join(da, "one.txt"), "السعر 100")
        write(os.path.join(db, "one.txt"), "السعر 200")
        write(os.path.join(da, "two.txt"), "المهندس")
        write(os.path.join(db, "two.txt"), "المُهندس")
        write(os.path.join(da, "alone.txt"), "بلا مقابل")
        out = os.path.join(d, "out")
        self.assertEqual(run_cli(["--a-dir", da, "--b-dir", db, "--out", out]), 0)
        summary = rd(os.path.join(out, "summary.md"))
        self.assertIn("alone.txt (only in --a-dir)", summary)
        with open(os.path.join(out, "report.csv"), encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual({r["pair"] for r in rows}, {"one.txt", "two.txt"})

    def test_csv_mode_with_id_col(self):
        d = T()
        p = write(os.path.join(d, "pairs.csv"), "id,original,copy\nr1,السعر 100,السعر 200\nr2,المهندس,المُهندس\n")
        out = os.path.join(d, "out")
        self.assertEqual(run_cli(["--csv", p, "--a-col", "original", "--b-col", "copy", "--id-col", "id",
                                  "--out", out]), 0)
        with open(os.path.join(out, "report.csv"), encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual({r["pair"] for r in rows}, {"r1", "r2"})

    def test_xlsx_mode(self):
        d = T()
        p = os.path.join(d, "pairs.xlsx")
        make_xlsx(p, [["original", "copy"], ["السعر 100", "السعر 200"], ["نص", "نص"]])
        out = os.path.join(d, "out")
        self.assertEqual(run_cli(["--csv", p, "--a-col", "original", "--b-col", "copy", "--out", out]), 0)
        with open(os.path.join(out, "report.csv"), encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "number")

    def test_missing_column_error(self):
        d = T()
        p = write(os.path.join(d, "pairs.csv"), "original,copy\na,b\n")
        self.assertEqual(run_cli(["--csv", p, "--a-col", "nope", "--b-col", "copy", "--out",
                                  os.path.join(d, "out")]), 2)


class TestCaps(unittest.TestCase):
    def test_token_cap(self):
        old = arabdiff.MAX_TOKENS
        arabdiff.MAX_TOKENS = 5
        try:
            with self.assertRaises(arabdiff.UserError):
                arabdiff.Doc("one two three four five six")
        finally:
            arabdiff.MAX_TOKENS = old

    def test_pair_cap(self):
        old = arabdiff.MAX_PAIRS
        arabdiff.MAX_PAIRS = 1
        try:
            d = T()
            da, db = os.path.join(d, "a"), os.path.join(d, "b")
            os.makedirs(da)
            os.makedirs(db)
            for n in ("x.txt", "y.txt"):
                write(os.path.join(da, n), "a")
                write(os.path.join(db, n), "b")
            out = os.path.join(d, "out")
            self.assertEqual(run_cli(["--a-dir", da, "--b-dir", db, "--out", out]), 2)
        finally:
            arabdiff.MAX_PAIRS = old


class TestReaderEdges(unittest.TestCase):
    def test_duplicate_header_refused(self):
        d = T()
        p = write(os.path.join(d, "x.csv"), "a,a\n1,2\n")
        with self.assertRaises(arabdiff.UserError):
            arabdiff.read_table(p)

    def test_blank_headers_refused(self):
        d = T()
        p = write(os.path.join(d, "x.csv"), "a,,\n1,2,3\n")
        with self.assertRaises(arabdiff.UserError):
            arabdiff.read_table(p)

    def test_nul_headed_file_refused(self):
        d = T()
        p = os.path.join(d, "x.csv")
        with open(p, "wb") as f:
            f.write(b"a\x00b,c\n1,2\n")
        with self.assertRaises(arabdiff.UserError):
            arabdiff.read_table(p)

    def test_cp1256_csv_decodes(self):
        d = T()
        p = os.path.join(d, "x.csv")
        with open(p, "w", encoding="cp1256", newline="") as f:
            f.write("النص,المقابل\nقال,قال\n")
        header, rows = arabdiff.read_table(p)
        self.assertEqual(header, ["النص", "المقابل"])
        self.assertEqual(rows[0]["النص"], "قال")

    def test_utf16_text_decodes(self):
        d = T()
        p = write(os.path.join(d, "x.txt"), "نص عربي\n", encoding="utf-16")
        self.assertEqual(arabdiff.read_text(p).strip(), "نص عربي")

    def test_row_number_key_survives_user_columns(self):
        d = T()
        p = write(os.path.join(d, "x.csv"), "a\x00b,c\n1,2\n".replace("\x00", ""))
        _, rows = arabdiff.read_table(p)
        self.assertEqual(rows[0]["\x00row"], 2)


class TestOutputIsInput(unittest.TestCase):
    def test_summary_md_as_input_a_refused_untouched(self):
        d = T()
        out = os.path.join(d, "out"); os.makedirs(out)
        a = write(os.path.join(out, "summary.md"), "السعر 100\n")
        b = write(os.path.join(d, "b.txt"), "السعر 200\n")
        self.assertEqual(run_cli(["--a", a, "--b", b, "--out", out]), 2)
        self.assertEqual(rd(a), "السعر 100\n")
        self.assertFalse(os.path.exists(os.path.join(out, "report.csv")))

    def test_report_csv_as_input_csv_refused_untouched(self):
        d = T()
        out = os.path.join(d, "o6"); os.makedirs(out)
        p = write(os.path.join(out, "report.csv"), "id,original,copy\nr1,السعر 100,السعر 200\n")
        self.assertEqual(run_cli(["--csv", p, "--a-col", "original", "--b-col", "copy", "--out", out]), 2)
        self.assertIn("السعر 100", rd(p))

    def test_dir_mode_and_relative_path_alias_refused(self):
        d = T()
        da = os.path.join(d, "a"); os.makedirs(da)
        write(os.path.join(da, "report.html"), "السعر 100")
        db = os.path.join(d, "b"); os.makedirs(db)
        write(os.path.join(db, "report.html"), "السعر 200")
        self.assertEqual(run_cli(["--a-dir", da, "--b-dir", db, "--out", da + "/../a"]), 2)
        self.assertEqual(rd(os.path.join(da, "report.html")), "السعر 100")


class TestOutputGuards(unittest.TestCase):
    def _pair(self, d):
        a = write(os.path.join(d, "a.txt"), "السعر 100\n")
        b = write(os.path.join(d, "b.txt"), "السعر 200\n")
        return a, b

    def test_symlink_output_refused_and_target_untouched(self):
        d = T(); a, b = self._pair(d)
        out = os.path.join(d, "out"); os.makedirs(out)
        victim = write(os.path.join(d, "victim.txt"), "keep")
        os.symlink(victim, os.path.join(out, "report.csv"))
        self.assertEqual(run_cli(["--a", a, "--b", b, "--out", out]), 2)
        self.assertEqual(rd(victim), "keep")

    def test_hardlink_output_refused(self):
        d = T(); a, b = self._pair(d)
        out = os.path.join(d, "out"); os.makedirs(out)
        victim = write(os.path.join(d, "victim.txt"), "keep")
        os.link(victim, os.path.join(out, "summary.md"))
        self.assertEqual(run_cli(["--a", a, "--b", b, "--out", out]), 2)
        self.assertEqual(rd(victim), "keep")

    def test_nul_byte_in_csv_is_clean_refusal_not_traceback(self):
        d = T()
        p = write(os.path.join(d, "pairs.csv"), "id,original,copy\nr1,abc\x00 100,abc 200\n")
        out = os.path.join(d, "out")
        self.assertEqual(run_cli(["--csv", p, "--a-col", "original", "--b-col", "copy", "--out", out]), 2)

    def test_corrupt_deflate_xlsx_is_clean_error(self):
        d = T()
        p = os.path.join(d, "bad.xlsx")
        make_xlsx(p, [["original", "copy"], ["x " * 400, "y " * 400]])
        raw = bytearray(open(p, "rb").read())
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("xl/worksheets/sheet1.xml", "<worksheet xmlns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'><sheetData>" + "<row r='1'><c r='A1' t='inlineStr'><is><t>hello world</t></is></c></row>" * 50 + "</sheetData></worksheet>")
        raw = bytearray(open(p, "rb").read())
        for i in range(60, 120):
            raw[i] ^= 0xFF
        open(p, "wb").write(bytes(raw))
        out = os.path.join(d, "out")
        self.assertEqual(run_cli(["--csv", p, "--a-col", "original", "--b-col", "copy", "--out", out]), 2)


class TestRound4(unittest.TestCase):
    def test_ya_vs_alef_maksura_goes_to_review_not_cosmetic(self):
        diffs, _, _ = arabdiff.compare("سافر على", "سافر علي")
        self.assertEqual([(d["kind"], d["severity"]) for d in diffs], [("ambiguous_letters", "review")])
        diffs, _, _ = arabdiff.compare("المدرسة", "المدرسه")
        self.assertEqual(diffs[0]["severity"], "review")

    def test_hamza_only_stays_cosmetic_and_strict_promotes_review(self):
        diffs, _, _ = arabdiff.compare("إن", "ان")
        self.assertEqual(diffs[0]["severity"], "cosmetic")
        diffs, _, _ = arabdiff.compare("على", "علي", strict=("ambiguous_letters",))
        self.assertEqual(diffs[0]["severity"], "real")

    def test_review_counted_in_summary_and_fail_on_real(self):
        d = T()
        a = write(os.path.join(d, "a.txt"), "سافر على\n"); b = write(os.path.join(d, "b.txt"), "سافر علي\n")
        out = os.path.join(d, "o")
        self.assertEqual(run_cli(["--a", a, "--b", b, "--out", out, "--fail-on-real"]), 1)
        self.assertIn("To review", rd(os.path.join(out, "summary.md")))

    def _book(self, d, first_rid_target, with_formula=False):
        ns = "xmlns='http://schemas.openxmlformats.org/spreadsheetml/2006/main' xmlns:r='http://schemas.openxmlformats.org/officeDocument/2006/relationships'"
        def sh(a, b):
            return (f"<worksheet {ns}><sheetData><row r='1'><c r='A1' t='inlineStr'><is><t>original</t></is></c><c r='B1' t='inlineStr'><is><t>copy</t></is></c></row>"
                    f"<row r='2'><c r='A2' t='inlineStr'><is><t>{a}</t></is></c>" + ("<c r='B2'><f>1+1</f></c>" if with_formula else f"<c r='B2' t='inlineStr'><is><t>{b}</t></is></c>") + "</row></sheetData></worksheet>")
        p = os.path.join(d, "w.xlsx")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("xl/workbook.xml", f"<workbook {ns}><sheets><sheet name='First' sheetId='1' r:id='rId5'/></sheets></workbook>")
            z.writestr("xl/_rels/workbook.xml.rels", "<Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'><Relationship Id='rId5' Target='%s'/></Relationships>" % first_rid_target)
            z.writestr("xl/worksheets/sheet1.xml", sh("wrong tab text", "wrong tab text"))
            z.writestr("xl/worksheets/sheet2.xml", sh("السعر 100", "السعر 200"))
        return p

    def test_first_tab_follows_workbook_order(self):
        d = T(); p = self._book(d, "worksheets/sheet2.xml")
        out = os.path.join(d, "o")
        self.assertEqual(run_cli(["--csv", p, "--a-col", "original", "--b-col", "copy", "--out", out]), 0)
        rows = list(csv.DictReader(open(os.path.join(out, "report.csv"), encoding="utf-8-sig")))
        self.assertEqual([r["kind"] for r in rows], ["number"])

    def test_dangling_first_tab_is_refused(self):
        d = T(); p = self._book(d, "worksheets/sheet9.xml")
        self.assertEqual(run_cli(["--csv", p, "--a-col", "original", "--b-col", "copy", "--out", os.path.join(d, "o")]), 2)

    def test_uncached_formula_warns(self):
        d = T(); p = self._book(d, "worksheets/sheet2.xml", with_formula=True)
        out = os.path.join(d, "o")
        run_cli(["--csv", p, "--a-col", "original", "--b-col", "copy", "--out", out])
        self.assertIn("no saved result", rd(os.path.join(out, "summary.md")))

    def test_no_worker_processes_falls_back_in_process(self):
        keep = arabdiff._WORKERS
        arabdiff._WORKERS = False
        try:
            diffs, _, _ = arabdiff.compare("السعر 100", "السعر 200")
            self.assertEqual([d["kind"] for d in diffs], ["number"])
        finally:
            arabdiff._WORKERS = keep

    def test_semaphore_permission_error_is_detected(self):
        keep, orig = arabdiff._WORKERS, arabdiff.multiprocessing.Queue
        def boom(*a, **k):
            raise PermissionError("no semaphores")
        arabdiff._WORKERS = None
        arabdiff.multiprocessing.Queue = boom
        try:
            self.assertFalse(arabdiff.workers_available())
        finally:
            arabdiff.multiprocessing.Queue = orig
            arabdiff._WORKERS = keep


class TestFallbackLimits(unittest.TestCase):
    def _slow_pair(self, connectors):
        a = []
        for i in range(connectors):
            a.append("c%d" % i)
            a.extend("n%d_%d" % (i, k) for k in range(11))
        b = ["c%d" % i for i in range(connectors)] * arabdiff.JUNK_AFTER
        return " ".join(a), " ".join(b)

    @unittest.skipUnless(hasattr(__import__("signal"), "setitimer"), "needs SIGALRM")
    def test_fallback_has_a_time_limit(self):
        a, b = self._slow_pair(3000)   # cyber's shape: 13 s without a limit
        keep = arabdiff._WORKERS
        arabdiff._WORKERS = False
        try:
            t0 = time.monotonic()
            with self.assertRaises(arabdiff.TooComplex):
                arabdiff.compare(a, b, deadline=1)
            self.assertLess(time.monotonic() - t0, 6)
        finally:
            arabdiff._WORKERS = keep

    def test_fallback_without_timer_refuses_by_size(self):
        a, b = self._slow_pair(3000)
        keep, keep_alarm, keep_cap = arabdiff._WORKERS, arabdiff._alarm_ok, arabdiff.FALLBACK_PRODUCT_CAP
        arabdiff._WORKERS = False
        arabdiff._alarm_ok = lambda: False
        try:
            with self.assertRaises(arabdiff.TooComplex):
                arabdiff.compare(a, b)
            # a normal pair is still compared
            diffs, _, _ = arabdiff.compare("السعر 100", "السعر 200")
            self.assertEqual([d["kind"] for d in diffs], ["number"])
        finally:
            arabdiff._WORKERS, arabdiff._alarm_ok, arabdiff.FALLBACK_PRODUCT_CAP = keep, keep_alarm, keep_cap

    def test_alarm_is_cleared_after_a_normal_fallback_compare(self):
        import signal
        keep = arabdiff._WORKERS
        arabdiff._WORKERS = False
        try:
            arabdiff.compare("السعر 100", "السعر 200")
            if hasattr(signal, "getitimer"):
                self.assertEqual(signal.getitimer(signal.ITIMER_REAL)[0], 0.0)
        finally:
            arabdiff._WORKERS = keep


class TestTiming(unittest.TestCase):
    def test_large_repetitive_texts(self):
        a = " ".join(["الكلمة"] * 20000) + " 100"
        b = " ".join(["الكلمة"] * 20000) + " 200"
        t0 = time.monotonic()
        diffs, _, _ = arabdiff.compare(a, b)
        elapsed = time.monotonic() - t0
        self.assertEqual([d["kind"] for d in diffs], ["number"])
        self.assertLess(elapsed, 15, f"compare took {elapsed:.1f}s")

    def test_many_distinct_tokens_each_repeated(self):
        # Security regression: 30000 tokens, each repeated 200x, one side reversed.
        # difflib's own junk rule misses this shape and matching is quadratic (97s+).
        toks = [f"w{i:03d}" for i in range(150)] * 200
        a = " ".join(toks)
        b = " ".join(reversed(toks))
        t0 = time.monotonic()
        arabdiff.compare(a, b)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 30, f"compare took {elapsed:.1f}s")

    def test_boundary_shape_64_repeats_reversed(self):
        # Exact cyber repro: 60000 tokens/side, token i = "w"+str(i % 938), B reversed.
        # Was 29.8s quadratic CPU; a token repeated > JUNK_AFTER times is now background.
        toks = ["w" + str(i % 938) for i in range(60000)]
        t0 = time.monotonic()
        arabdiff.compare(" ".join(toks), " ".join(reversed(toks)))
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 30, f"compare took {elapsed:.1f}s")

    def test_boundary_shape_30000(self):
        # Smaller cyber repro: 30000 tokens, i % 469, B reversed (was 10.2s).
        toks = ["w" + str(i % 469) for i in range(30000)]
        t0 = time.monotonic()
        arabdiff.compare(" ".join(toks), " ".join(reversed(toks)))
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 15, f"compare took {elapsed:.1f}s")

    def _slow_pair(self, connectors=5000, noise=11):
        """Cyber's defeating shape, scaled: connectors each appear exactly JUNK_AFTER times in B,
        so nothing is junk, and unique noise tokens in A force one scan per matching block."""
        a = []
        for i in range(connectors):
            a.append("c%d" % i)
            a.extend("n%d_%d" % (i, k) for k in range(noise))
        b = ["c%d" % i for i in range(connectors)] * arabdiff.JUNK_AFTER
        return " ".join(a), " ".join(b)

    @unittest.skipUnless(arabdiff.workers_available(), "needs worker processes (POSIX semaphores)")
    def test_deadline_skips_slow_pair(self):
        a, b = self._slow_pair()
        t0 = time.monotonic()
        with self.assertRaises(arabdiff.TooComplex):
            arabdiff.compare(a, b, deadline=0.01)
        self.assertLess(time.monotonic() - t0, 20)

    @unittest.skipUnless(arabdiff.workers_available(), "needs worker processes (POSIX semaphores)")
    def test_skipped_pair_in_all_outputs(self):
        d = T()
        da, db = os.path.join(d, "a"), os.path.join(d, "b")
        os.makedirs(da)
        os.makedirs(db)
        slow_a, slow_b = self._slow_pair()
        write(os.path.join(da, "slow.txt"), slow_a)
        write(os.path.join(db, "slow.txt"), slow_b)
        write(os.path.join(da, "ok.txt"), "السعر 100")
        write(os.path.join(db, "ok.txt"), "السعر 100")
        out = os.path.join(d, "out")
        old = arabdiff.PAIR_DEADLINE_S
        arabdiff.PAIR_DEADLINE_S = 0.01   # far below worker start-up, so the skip never depends on CPU speed
        try:
            self.assertEqual(run_cli(["--a-dir", da, "--b-dir", db, "--out", out]), 0)
            out2 = os.path.join(d, "out2")
            # a skipped pair is unverified: --fail-on-real fails closed
            self.assertEqual(run_cli(["--a-dir", da, "--b-dir", db, "--out", out2, "--fail-on-real"]), 1)
        finally:
            arabdiff.PAIR_DEADLINE_S = old
        summary = rd(os.path.join(out, "summary.md"))
        html = rd(os.path.join(out, "report.html"))
        self.assertIn("Skipped as too complex", summary)
        self.assertIn("slow.txt", summary)
        self.assertIn("Skipped as too complex", html)
        self.assertIn("slow.txt", html)
        with open(os.path.join(out, "report.csv"), encoding="utf-8-sig") as f:
            self.assertNotIn("slow.txt", f.read())

    def test_identical_repetitive_docs_not_refused(self):
        # Estimator false positive regression: identical sides built from a 7000-token clause block
        # repeated 8x estimate 448000 > WORK_CAP but match in one pass.
        block = " ".join("c%d" % i for i in range(7000))
        a = " ".join([block] * 8)
        t0 = time.monotonic()
        diffs, _, _ = arabdiff.compare(a, a)
        self.assertEqual(diffs, [])
        self.assertLess(time.monotonic() - t0, 30)

    def test_near_identical_repetitive_docs_not_refused(self):
        block = " ".join("c%d" % i for i in range(7000))
        toks = [block] * 8
        a = " ".join(toks)
        toks_b = list(toks)
        toks_b[3] = toks_b[3] + " extraword"
        diffs, _, _ = arabdiff.compare(a, " ".join(toks_b))
        self.assertEqual([d["kind"] for d in diffs], ["extra"])

    def test_estimator_rejects_repetitive_shape(self):
        # 60000 tokens, 7500 distinct each exactly JUNK_AFTER times: estimate 480000 > WORK_CAP,
        # so TooComplex comes back before any worker process is spawned.
        # High estimate with low token overlap (10% replaced), so the similarity bypass does not apply.
        toks = ["w" + str(i) for i in range(7500)] * arabdiff.JUNK_AFTER
        b_toks = list(toks)
        for i in range(0, len(b_toks), 10):
            b_toks[i] = "x%d" % i
        t0 = time.monotonic()
        with self.assertRaises(arabdiff.TooComplex):
            arabdiff.compare(" ".join(toks), " ".join(b_toks))
        self.assertLess(time.monotonic() - t0, 10)

    def test_run_deadline_skips_remaining_pairs(self):
        d = T()
        da, db = os.path.join(d, "a"), os.path.join(d, "b")
        os.makedirs(da)
        os.makedirs(db)
        for n in ("p1.txt", "p2.txt", "p3.txt"):
            write(os.path.join(da, n), "السعر 100")
            write(os.path.join(db, n), "السعر 100")
        old = arabdiff.RUN_DEADLINE_S
        arabdiff.RUN_DEADLINE_S = 0
        try:
            out = os.path.join(d, "out")
            self.assertEqual(run_cli(["--a-dir", da, "--b-dir", db, "--out", out]), 0)
            out2 = os.path.join(d, "out2")
            self.assertEqual(run_cli(["--a-dir", da, "--b-dir", db, "--out", out2, "--fail-on-real"]), 1)
        finally:
            arabdiff.RUN_DEADLINE_S = old
        summary = rd(os.path.join(out, "summary.md"))
        self.assertIn("Stopped early", summary)
        self.assertIn("Skipped as too complex to compare safely (3)", summary)

    @unittest.skipUnless(arabdiff.workers_available(), "needs worker processes (POSIX semaphores)")
    def test_many_crafted_pairs_stay_bounded(self):
        import multiprocessing

        def rss_mb():
            try:
                with open("/proc/self/status") as f:
                    for line in f:
                        if line.startswith("VmRSS"):
                            return int(line.split()[1]) / 1024
            except OSError:
                return None

        d = T()
        da, db = os.path.join(d, "a"), os.path.join(d, "b")
        os.makedirs(da)
        os.makedirs(db)
        for i in range(5):
            slow_a, slow_b = self._slow_pair(connectors=1000)
            write(os.path.join(da, f"slow{i}.txt"), slow_a)
            write(os.path.join(db, f"slow{i}.txt"), slow_b)
        old = arabdiff.PAIR_DEADLINE_S
        arabdiff.PAIR_DEADLINE_S = 0.01   # far below worker start-up, so the skip never depends on CPU speed
        before = rss_mb()
        t0 = time.monotonic()
        try:
            out = os.path.join(d, "out")
            self.assertEqual(run_cli(["--a-dir", da, "--b-dir", db, "--out", out]), 0)
        finally:
            arabdiff.PAIR_DEADLINE_S = old
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 40, f"5 crafted pairs took {elapsed:.1f}s")
        self.assertEqual(multiprocessing.active_children(), [])
        after = rss_mb()
        if before is not None and after is not None:
            self.assertLess(after - before, 100, f"parent RSS grew {after - before:.0f} MB")
        summary = rd(os.path.join(out, "summary.md"))
        self.assertIn("Skipped as too complex to compare safely (5)", summary)

    def test_206a_and_2800_stripped_from_names(self):
        d = T()
        da, db = os.path.join(d, "a"), os.path.join(d, "b")
        os.makedirs(da)
        os.makedirs(db)
        name = "doc\u206a\u2800x.txt"
        write(os.path.join(da, name), "السعر 100")
        write(os.path.join(db, name), "السعر 200")
        out = os.path.join(d, "out")
        self.assertEqual(run_cli(["--a-dir", da, "--b-dir", db, "--out", out]), 0)
        html = rd(os.path.join(out, "report.html"))
        summary = rd(os.path.join(out, "summary.md"))
        self.assertNotIn("\u206a", html + summary)
        self.assertNotIn("\u2800", html + summary)
        self.assertIn("docx.txt", html)


if __name__ == "__main__":
    unittest.main()
