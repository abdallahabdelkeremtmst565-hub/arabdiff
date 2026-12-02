#!/usr/bin/env python3
"""arabdiff: compare an Arabic text with its copy (typed from a scan, translated back, OCR output) and separate the
differences that matter from the ones that do not. Standard library only, local, no network.

  arabdiff.py compare --a ORIGINAL.txt --b COPY.txt --out DIR
  arabdiff.py compare --a-dir ORIGINALS --b-dir COPIES --out DIR        (files with the same name are paired)
  arabdiff.py compare --csv FILE --a-col COL --b-col COL --out DIR      (one pair per row; .csv or .xlsx)

A = the original, B = the copy you are checking. Each difference is labelled real (a number, a word, a missing or
extra word, word order, punctuation) or cosmetic (diacritics, tatweel, hamza/alef forms, ya, ta marbuta, Arabic digits,
number grouping, punctuation style, Latin case). Writes report.csv, report.html and summary.md. It never changes
your files.
"""
import argparse, bisect, contextlib, csv, html, io, multiprocessing, os, posixpath, queue, re, signal, sys, threading, time, zipfile, zlib
import xml.etree.ElementTree as ET
from difflib import SequenceMatcher

__version__ = "0.1.9"
AR = str.maketrans("٠١٢٣٤٥٦٧٨٩٫٬", "0123456789.,")
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
WARNINGS = []   # notes about the file just read (shown on screen and in summary.md)
META_MAX_MB = 2  # workbook.xml and its relationships are tiny; anything bigger is refused, never read


class UserError(Exception):
    pass


def clip(v, n=200):
    """Shorten an untrusted value for messages and finding details; flatten control characters."""
    v = re.sub(r"[\x00-\x1f\x7f]+", " ", str(v))
    return v if len(v) <= n else v[:n] + f"... ({len(v) - n} more characters)"


# ---------- reading ----------
# Limits. Tests and users can change them on the module (arabdiff.MAX_ROWS = ...).
MAX_FILE_MB = 50        # size of the file on disk
MAX_PART_MB = 100       # decompressed size of any one part inside an .xlsx
MAX_ROWS = 200000       # data rows per file
MAX_CELLS = 5000000     # rows x columns
MAX_COLS = 1000
MAX_SHARED_STRINGS = 1000000


def _limit(n_mb):
    return int(n_mb * 1024 * 1024)


class _Capped:
    """File-like wrapper that refuses to hand out more than `cap` bytes."""

    def __init__(self, f, cap, label):
        self.f, self.left, self.label, self.tail = f, cap, label, b""

    def read(self, n=-1):
        data = self.f.read(65536 if n is None or n < 0 else min(n, 65536))
        window = self.tail + data
        if b"<!DOCTYPE" in window or b"<!ENTITY" in window:
            raise UserError(f"{self.label}: contains a DOCTYPE/entity declaration, refusing to read it")
        self.tail = window[-16:]
        self.left -= len(data)
        if self.left < 0:
            raise UserError(f"{self.label}: more than {MAX_PART_MB} MB after unzipping, refusing to read it")
        return data

    def close(self):
        self.f.close()


def _col(ref):
    m = re.match(r"[A-Z]+", ref or "")
    if not m or len(m.group(0)) > 3:
        raise ValueError("bad cell reference")
    n = 0
    for ch in m.group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


def _xml_stream(z, name, path):
    info = z.getinfo(name)
    if info.file_size > _limit(MAX_PART_MB):
        raise UserError(f"{path}: part {name} is {info.file_size // 1048576} MB after unzipping (limit {MAX_PART_MB} MB)")
    with z.open(name) as head:  # quick refusal; the stream wrapper checks every byte as well
        if b"<!DOCTYPE" in head.read(65536):
            raise UserError(f"{path}: part {name} contains a DOCTYPE declaration, refusing to read it")
    return _Capped(z.open(name), _limit(MAX_PART_MB), f"{path}:{name}")


def _read_meta(z, name, path):
    """Read a small workbook metadata part: declared size and real bytes capped, DOCTYPE/entity refused."""
    cap = _limit(META_MAX_MB)
    if z.getinfo(name).file_size > cap:
        raise UserError(f"{clip(path)}: part {name} is larger than {META_MAX_MB} MB after unzipping, refusing to read it")
    buf, total = [], 0
    with z.open(name) as f:
        while True:
            c = f.read(65536)
            if not c:
                break
            total += len(c)
            if total > cap:
                raise UserError(f"{clip(path)}: part {name} is larger than {META_MAX_MB} MB after unzipping, refusing to read it")
            buf.append(c)
    data = b"".join(buf)
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise UserError(f"{clip(path)}: part {name} contains a DOCTYPE/entity declaration, refusing to read it")
    return data


def _first_sheet(z, names, path):
    """The workbook's first tab, found through workbook.xml and its relationships. If that cannot be resolved
    the file is refused: guessing by file name can read the wrong tab and compare the wrong text."""
    sheets = [n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n)]
    if not sheets:
        raise UserError(f"{clip(path)}: no worksheet found")
    if "xl/workbook.xml" not in names:
        if len(sheets) == 1:
            return sheets[0]
        raise UserError(f"{clip(path)}: the workbook has no tab list and several sheets, so the first tab cannot be told. Save it again as .xlsx or CSV")
    why = "tab list not found"
    try:
        wb = ET.fromstring(_read_meta(z, "xl/workbook.xml", path))
        first = wb.find("m:sheets/m:sheet", NS)
        rid = first.get("{%s}id" % NS["r"]) if first is not None else None
        if rid:
            rels = ET.fromstring(_read_meta(z, "xl/_rels/workbook.xml.rels", path))
            for rel in rels:
                if rel.get("Id") == rid:
                    t = posixpath.normpath((rel.get("Target") or "").lstrip("/"))
                    if not t.startswith("xl/"):
                        t = posixpath.normpath("xl/" + t)
                    if t in names:
                        return t
            why = "the first tab points to a sheet that is not in the file"
    except (ET.ParseError, OSError, KeyError, zipfile.BadZipFile, zlib.error, AttributeError) as e:
        why = f"workbook metadata unreadable ({type(e).__name__})"
    raise UserError(f"{clip(path)}: cannot tell which sheet is the first tab ({why}). Save it again as .xlsx or CSV rather than risk reading the wrong sheet")


def iter_xlsx(path):
    """Yield rows (lists of str) from the first sheet, with size caps and clean errors."""
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        raise UserError(f"{path}: not a valid .xlsx file")
    nof = 0
    try:
        with z:
            names = z.namelist()
            ss = []
            if "xl/sharedStrings.xml" in names:
                cur = None
                with contextlib.closing(_xml_stream(z, "xl/sharedStrings.xml", path)) as src:
                    for ev, el in ET.iterparse(src, events=("start", "end")):
                        if ev == "start" and el.tag == "{%s}si" % NS["m"]:
                            cur = []
                        elif ev == "end" and el.tag == "{%s}t" % NS["m"] and cur is not None:
                            cur.append(el.text or "")
                        elif ev == "end" and el.tag == "{%s}si" % NS["m"]:
                            ss.append("".join(cur or []))
                            cur = None
                            el.clear()
                            if len(ss) > MAX_SHARED_STRINGS:
                                raise UserError(f"{path}: more than {MAX_SHARED_STRINGS} shared strings")
            first_sheet = _first_sheet(z, names, path)
            with contextlib.closing(_xml_stream(z, first_sheet, path)) as src:
                for ev, r in ET.iterparse(src, events=("end",)):
                    if r.tag != "{%s}row" % NS["m"]:
                        continue
                    row, pos = [], 0
                    for c in r.findall("m:c", NS):
                        i = _col(c.get("r")) if c.get("r") else pos
                        if i >= MAX_COLS:
                            raise UserError(f"{path}: more than {MAX_COLS} columns")
                        row.extend([""] * (i - len(row)))
                        t, v = c.get("t"), c.find("m:v", NS)
                        if t == "inlineStr":
                            val = "".join(x.text or "" for x in c.iter("{%s}t" % NS["m"]))
                        elif v is None:
                            val = ""
                            if c.find("m:f", NS) is not None:
                                nof += 1   # a formula the file never calculated: its value is unknown, not empty
                        elif t == "s":
                            idx = int(v.text)
                            if idx < 0 or idx >= len(ss):
                                raise ValueError("shared string index out of range")
                            val = ss[idx]
                        else:
                            val = v.text or ""
                        if i < len(row):
                            row[i] = val
                        else:
                            row.append(val)
                        pos = i + 1
                    r.clear()
                    yield row
            if nof and (msg := f"{clip(path, 80)}: {nof} formula cell(s) have no saved result (the file was never calculated in Excel), so they are blank here and their value is unknown. Open the file in Excel, save it, and run again.") not in WARNINGS:
                WARNINGS.append(msg)
    except UserError:
        raise
    except (ET.ParseError, ValueError, KeyError, IndexError, TypeError, AttributeError,
            zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError, zlib.error, EOFError) as e:
        raise UserError(f"{clip(path)}: damaged or unsupported .xlsx ({type(e).__name__}: {clip(e)})")


def _sniff_encoding(path):
    with open(path, "rb") as f:
        head = f.read(65536)
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return ["utf-16"]
    if b"\x00" in head:
        raise UserError(f"{path}: looks like a binary or UTF-16 file without a BOM. Save it as CSV UTF-8 and try again")
    import codecs
    dec = codecs.getincrementaldecoder("utf-8-sig")()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                dec.decode(chunk)
            dec.decode(b"", final=True)
        return ["utf-8-sig"]
    except UnicodeDecodeError:
        return ["cp1256"]


def iter_csv(path):
    encs = _sniff_encoding(path)
    for k, enc in enumerate(encs):
        try:
            with open(path, "r", encoding=enc, errors="strict", newline="") as f:
                sample = f.read(4096)
                f.seek(0)
                try:
                    dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
                except csv.Error:
                    dialect = csv.excel
                for row in csv.reader(f, dialect):
                    yield row
                return
        except UnicodeDecodeError:
            if k == len(encs) - 1:
                raise UserError(f"{path}: cannot decode the file text")
            continue
        except csv.Error as e:
            raise UserError(f"{clip(path)}: CSV problem ({clip(e)})")


def iter_rows(path):
    if not os.path.exists(path):
        raise UserError(f"file not found: {path}")
    if os.path.getsize(path) > _limit(MAX_FILE_MB):
        raise UserError(f"{path}: file is larger than {MAX_FILE_MB} MB, split it first")
    return iter_xlsx(path) if path.lower().endswith(".xlsx") else iter_csv(path)


def read_table(path):
    """Return (header, list of dict rows). Row numbers count the rows that have data, header = row 1. Empty rows are skipped, so a number can be lower than the Excel row."""
    header, out, cells, seen = None, [], 0, 0
    # A cp1256 retry restarts the generator, so collect afresh each time it is created.
    for r in iter_rows(path):
        if not any(c.strip() for c in r):
            continue
        if header is None:
            header = [h.strip() for h in r]
            if len(header) > MAX_COLS:
                raise UserError(f"{path}: more than {MAX_COLS} columns")
            if header.count("") > 1:
                raise UserError(f"{clip(path)}: more than one column has no name in the header; name them so no data is lost")
            names = [h for h in header if h]
            dup = sorted({h for h in names if names.count(h) > 1})
            if dup:
                raise UserError(f"{clip(path)}: the column name \"{clip(dup[0], 80)}\" appears more than once; rename one so no data is lost")
            seen = 1
            continue
        seen += 1
        if len(out) >= MAX_ROWS:
            raise UserError(f"{path}: more than {MAX_ROWS} rows, split the file")
        cells += len(header)
        if cells > MAX_CELLS:
            raise UserError(f"{path}: more than {MAX_CELLS} cells, split the file")
        r = list(r) + [""] * (len(header) - len(r))
        d = dict(zip(header, (c.strip() for c in r)))
        d["\x00row"] = seen
        out.append(d)
    if header is None:
        raise UserError(f"{path}: file is empty")
    return header, out


def read_header(path):
    for r in iter_rows(path):
        if any(c.strip() for c in r):
            return [h.strip() for h in r]
    raise UserError(f"{path}: file is empty")


def need(header, name, what, path):
    if name not in header:
        raise UserError(f'{clip(path)}: column "{clip(name, 80)}" ({what}) not found. Columns present: {clip(", ".join(header), 400)}')


SAFE_CELLS = True  # --raw turns this off
_NUMLIKE = re.compile(r"^[-+]?[\d.,]+$")


def safe_cell(v):
    """Stop spreadsheets from running a cell as a formula: prefix an apostrophe when
    it starts with = + - @ (or tab / CR) and is not a plain number."""
    if isinstance(v, str) and v and v[0] in "=+-@\t\r" and not _NUMLIKE.match(v.translate(AR)):
        return "'" + v
    return v


def _open_out(path, encoding="utf-8", newline=None):
    """Open an output file for writing. Refuses a symlink or a file with other hard links (it could be
    one of your input files), and never follows a symlink."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        st = None
    if st is not None:
        import stat
        if stat.S_ISLNK(st.st_mode):
            raise UserError(f"{clip(path)}: a symlink already exists there; refusing to write through it")
        if st.st_nlink > 1:
            raise UserError(f"{clip(path)}: is a hard link to another file; choose a different --out folder")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags, 0o666)
    except OSError as e:
        raise UserError(f"{clip(path)}: cannot write ({clip(e)})")
    return os.fdopen(fd, "w", newline=newline, encoding=encoding)


def write_csv(path, header, rows):
    try:
        with _open_out(path, "utf-8-sig", "") as f:
            w = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
            w.writeheader()
            for r in rows:
                w.writerow({k: (safe_cell(v) if SAFE_CELLS else v) for k, v in r.items()})
    except csv.Error as e:
        raise UserError(f"{clip(path)}: could not write CSV ({clip(e)})")







# ---------- text reading ----------
MAX_TEXT_MB = 20          # one .txt file
MAX_TOKENS = 60000        # tokens per text; longer texts must be split
MAX_PAIRS = 5000          # pairs in one run
MAX_DIFFS_TOTAL = 200000  # rows in report.csv
JUNK_AFTER = 8            # a token repeated more than this in the copy is background when matching
PAIR_DEADLINE_S = 10      # wall-clock seconds to match one pair; over it the worker process is terminated
RUN_DEADLINE_S = 7200     # wall-clock seconds for the whole run; later pairs are then skipped, not matched
FALLBACK_PRODUCT_CAP = 100_000_000  # in-process fallback without a timer: words in A x words in B over this is skipped
WORK_CAP = 300000         # pre-spawn estimate of matcher steps; over it the pair is skipped without spawning
HTML_PER_PAIR = 200       # differences shown per pair in report.html
_INVISIBLE = re.compile("[\u200b\u200e\u200f\u202a-\u202e\u180e\u2060-\u206f\u2800\ufeff\u00ad\ufe00-\ufe0f\U000e0000-\U000e007f]")  # not ZWNJ/ZWJ: they belong to words


class TooComplex(Exception):
    """One pair could not be matched inside its limits; it is skipped, not matched."""


_WORKERS = None


def workers_available():
    """True when worker processes (and the semaphores they need) can be created here. Checked once."""
    global _WORKERS
    if _WORKERS is None:
        try:
            q = multiprocessing.Queue()
            q.close()
            q.join_thread()
            _WORKERS = True
        except (OSError, ImportError, NotImplementedError, PermissionError):
            _WORKERS = False
    return _WORKERS


def _alarm_ok():
    """A real time limit in this process needs SIGALRM timers on the main thread (Linux, macOS)."""
    return hasattr(signal, "setitimer") and threading.current_thread() is threading.main_thread()


def _compare_in_process(a_text, b_text, strict, deadline, n_a, n_b, same):
    """Fallback when worker processes are not allowed. With SIGALRM the pair gets the same wall-clock limit as
    a worker would; without it a size limit (words in A x words in B) refuses pairs that could run for long."""
    if _alarm_ok():
        def on_alarm(signum, frame):
            raise TooComplex(f"matching took longer than {deadline} seconds; pair skipped")
        old = signal.signal(signal.SIGALRM, on_alarm)
        signal.setitimer(signal.ITIMER_REAL, deadline)
        try:
            return _compare(a_text, b_text, strict)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, old)
    if not same and n_a * n_b > FALLBACK_PRODUCT_CAP:
        raise TooComplex(f"too large to compare safely without worker processes ({n_a} x {n_b} words); pair skipped")
    return _compare(a_text, b_text, strict)


def _estimate(a_text, b_text):
    """Cheap pre-spawn estimate of matcher work: sum over A tokens of how often the token appears in B,
    capped at JUNK_AFTER per token (junk tokens sit outside the match index and cost the matcher nothing).
    Also returns both normalised token streams so compare() can spot (near-)identical inputs."""
    norm_a = [norm_token(m.group(0)) for m in _TOKEN.finditer(a_text)]
    norm_b = [norm_token(m.group(0)) for m in _TOKEN.finditer(b_text)]
    b_count = {}
    for t in norm_b:
        b_count[t] = b_count.get(t, 0) + 1
    total = sum(c for t in norm_a if (c := b_count.get(t, 0)) <= JUNK_AFTER)
    return total, norm_a, norm_b


def _match_worker(q, a_text, b_text, strict):
    # Linux only: ask the kernel to SIGKILL this worker if the parent dies, so an orphaned worker
    # cannot keep a core busy. Other platforms: see README, a killed parent can leave a worker running
    # until its match finishes.
    try:
        import ctypes
        ctypes.CDLL(None).prctl(1, 9, 0, 0, 0)  # PR_SET_PDEATHSIG, SIGKILL
        if os.getppid() == 1:  # parent already dead before prctl ran
            os._exit(1)
    except (AttributeError, OSError):
        pass
    try:
        q.put(("ok", _compare(a_text, b_text, strict)))
    except BaseException as e:  # carried back to the parent as (type name, message)
        q.put(("err", type(e).__name__, str(e)))


def read_text(path):
    if not os.path.exists(path):
        raise UserError(f"file not found: {clip(path)}")
    if os.path.getsize(path) > MAX_TEXT_MB * 1024 * 1024:
        raise UserError(f"{clip(path)}: file is larger than {MAX_TEXT_MB} MB, split it first")
    encs = _sniff_encoding(path)
    for enc in encs:
        try:
            with open(path, "r", encoding=enc, errors="strict", newline="") as f:
                return f.read()
        except UnicodeDecodeError:
            continue
    raise UserError(f"{clip(path)}: cannot decode the file text")


# ---------- tokens and normalisation ----------
_MARKS = "\u064b-\u065f\u0670\u06d6-\u06ed"
_TOKEN = re.compile(r"\d+(?:[.,\u066b\u066c]\d+)*|[^\W\d_][\w" + _MARKS + r"]*|[^\s]", re.UNICODE)
_TASHKEEL = re.compile("[" + _MARKS + "]")
_TATWEEL = "\u0640"
_LETTERS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ئ": "ي", "ؤ": "و", "ة": "ه"})
_HAMZA_ONLY = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ئ": "ي", "ؤ": "و"})  # hamza seats: spelling variants
_PERSIAN = str.maketrans({"ی": "ي", "ې": "ي", "ک": "ك", "ھ": "ه", "ہ": "ه", "ۀ": "ه"})
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫٬", "01234567890123456789.,")
_PUNCT = str.maketrans({"،": ",", "؛": ";", "؟": "?", "«": '"', "»": '"', "“": '"', "”": '"', "„": '"', "‘": "'",
                        "’": "'", "–": "-", "—": "-", "−": "-", "٪": "%", "…": "."})
_NUMTOK = re.compile(r"\d+(?:[.,\u066b\u066c]\d+)*$")
_GROUPED = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?$")


def is_word(t):
    return bool(t) and (t[0].isalpha())


def is_number(t):
    return bool(_NUMTOK.match(t))


def num_norm(t):
    """ASCII digits; commas that group thousands are dropped, so 1,234 and 1234 are the same number."""
    t = t.translate(_DIGITS)
    return t.replace(",", "") if _GROUPED.match(t) else t


def norm_token(t):
    if is_number(t):
        return num_norm(t)
    if is_word(t):
        return _TASHKEEL.sub("", t.replace(_TATWEEL, "")).translate(_PERSIAN).translate(_LETTERS).lower()
    return t.translate(_PUNCT)


def cosmetic_kinds(a, b):
    """Why two tokens that normalise equal still differ. Returns a sorted list of labels."""
    out = []
    if is_number(a) and is_number(b):
        if a.translate(_DIGITS) != b.translate(_DIGITS):
            out.append("number_grouping")
        if any(c in a + b for c in "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹"):
            out.append("digit_script")
    elif is_word(a) and is_word(b):
        if _TASHKEEL.sub("", a) != a or _TASHKEEL.sub("", b) != b:
            out.append("diacritics")
        if _TATWEEL in a + b:
            out.append("tatweel")
        a2 = _TASHKEEL.sub("", a.replace(_TATWEEL, ""))
        b2 = _TASHKEEL.sub("", b.replace(_TATWEEL, ""))
        if a2 != b2:
            a3, b3 = a2.translate(_PERSIAN), b2.translate(_PERSIAN)
            if a3 != b3:
                if a3.translate(_LETTERS) == b3.translate(_LETTERS):
                    if a3.translate(_HAMZA_ONLY) == b3.translate(_HAMZA_ONLY):
                        out.append("letter_forms")  # hamza and alef variants only
                    else:
                        out.append("ambiguous_letters")  # ya/alef maqsura or ta marbuta/ha: can change the word (على/علي)
                elif a3.translate(_LETTERS).lower() == b3.translate(_LETTERS).lower():
                    out.append("latin_case")
            else:
                out.append("persian_letters")
    else:
        out.append("punctuation_style")
    return sorted(set(out)) or ["cosmetic"]


class Doc:
    """Tokens of one text with the line each token starts on."""

    def __init__(self, text):
        self.invisible = len(_INVISIBLE.findall(text))
        text = _INVISIBLE.sub("", text)
        self.tokens, self.lines = [], []
        starts = [0] + [m.end() for m in re.finditer(r"\r\n|\n|\r", text)]
        for m in _TOKEN.finditer(text):
            self.tokens.append(m.group(0))
            self.lines.append(bisect.bisect_right(starts, m.start()))
            if len(self.tokens) > MAX_TOKENS:
                raise UserError(f"text has more than {MAX_TOKENS} words and marks, split it into parts")
        self.norm = [norm_token(t) for t in self.tokens]


# ---------- comparison ----------
REAL = ("number", "word", "missing", "extra", "word_order", "changed_words", "punctuation")
COSMETIC = ("diacritics", "tatweel", "persian_letters", "letter_forms", "latin_case", "digit_script", "number_grouping",
            "punctuation_style", "cosmetic")
REVIEW = ("ambiguous_letters",)   # same text after normalising, but the letters can change the meaning: look at it
ORDER = {k: i for i, k in enumerate(REAL + REVIEW + COSMETIC)}
SEV_ORDER = {"real": 0, "review": 1, "cosmetic": 2}


def _join(toks):
    return " ".join(toks)


def compare(a_text, b_text, strict=(), deadline=None):
    """Return (diffs, invisible_a, invisible_b). A diff is a dict with kind, severity, a_line, b_line, a_text,
    b_text, context. Matching runs in a worker process with a wall-clock deadline (PAIR_DEADLINE_S); a pair past
    it is terminate()d, which reclaims its CPU and memory, and TooComplex is raised. A pair whose pre-spawn
    estimate passes WORK_CAP raises TooComplex without spawning."""
    if deadline is None:
        deadline = PAIR_DEADLINE_S
    work, norm_a, norm_b = _estimate(a_text, b_text)
    if work > WORK_CAP and norm_a != norm_b:
        # A high estimate on (near-)identical streams is a false positive: they match in one pass.
        # Bypass the cap and let the per-pair deadline backstop it.
        if SequenceMatcher(None, norm_a, norm_b, autojunk=False).quick_ratio() < 0.95:
            raise TooComplex(f"too complex to compare safely (estimated {work} matcher steps over {WORK_CAP}); pair skipped")
    if not workers_available():
        # No worker processes here (for example a sandbox that forbids POSIX semaphores). Match in this
        # process: the work estimate above still refuses pairs that are too heavy, but there is no time limit.
        return _compare_in_process(a_text, b_text, strict, deadline, len(norm_a), len(norm_b), norm_a == norm_b)
    q = multiprocessing.Queue()
    proc = multiprocessing.Process(target=_match_worker, args=(q, a_text, b_text, strict), daemon=True)
    proc.start()
    ends_at = time.monotonic() + deadline
    # Read the result BEFORE joining: a child cannot fully exit while its queue buffer is unread,
    # so join-first can deadlock. Poll the queue until the result arrives or the deadline passes.
    while True:
        remaining = ends_at - time.monotonic()
        if remaining <= 0:
            proc.terminate()
            proc.join()
            raise TooComplex(f"matching took longer than {deadline} seconds; pair skipped")
        try:
            status, *payload = q.get(timeout=min(remaining, 0.2))
            break
        except queue.Empty:
            if not proc.is_alive():
                proc.join()
                raise UserError(f"comparison worker failed unexpectedly (exit code {proc.exitcode})")
    proc.join(5)
    if proc.is_alive():
        proc.terminate()
        proc.join()
    if status == "ok":
        return payload[0]
    name, message = payload
    if name == "UserError":
        raise UserError(message)
    if name == "TooComplex":
        raise TooComplex(message)
    raise RuntimeError(f"worker {name}: {message}")


def _compare(a_text, b_text, strict=()):
    A, B = Doc(a_text), Doc(b_text)
    # difflib's own junk rule (over 1% of tokens) misses texts where every token repeats under 1%,
    # which makes matching quadratic. Treat any token repeated more than JUNK_AFTER times in B as junk.
    b_count = {}
    for t in B.norm:
        b_count[t] = b_count.get(t, 0) + 1
    sm = SequenceMatcher(lambda t: b_count.get(t, 0) > JUNK_AFTER, A.norm, B.norm, autojunk=False)
    diffs = []

    def ctx(i):
        return _join(A.tokens[max(0, i - 4):i])

    def add(kind, i1, i2, j1, j2, severity=None):
        sev = severity or ("real" if kind in REAL else "review" if kind in REVIEW else "cosmetic")
        diffs.append({"kind": kind, "severity": sev, "a_line": A.lines[i1] if i1 < len(A.lines) else (A.lines[-1] if A.lines else 1),
                      "b_line": B.lines[j1] if j1 < len(B.lines) else (B.lines[-1] if B.lines else 1),
                      "a_text": _join(A.tokens[i1:i2]), "b_text": _join(B.tokens[j1:j2]), "context": ctx(i1)})

    ops = sm.get_opcodes()
    # A moved word shows up as a delete here and an insert there. Pair them up as word_order.
    moved, dels = set(), []
    for k, (op, i1, i2, j1, j2) in enumerate(ops):
        if op == "delete" and any(is_word(t) or is_number(t) for t in A.tokens[i1:i2]):
            dels.append(k)
    for k, (op, i1, i2, j1, j2) in enumerate(ops):
        if op != "insert":
            continue
        for d in dels:
            if d in moved:
                continue
            _, di1, di2, dj1, _ = ops[d]
            if A.norm[di1:di2] == B.norm[j1:j2] and abs(di1 - j1) <= 6:
                moved.update((d, k))
                add("word_order", di1, di2, j1, j2)
                break
    for k, (op, i1, i2, j1, j2) in enumerate(ops):
        if k in moved:
            continue
        if op == "equal":
            for k in range(i2 - i1):
                a, b = A.tokens[i1 + k], B.tokens[j1 + k]
                if a != b:
                    for kind in cosmetic_kinds(a, b):
                        add(kind, i1 + k, i1 + k + 1, j1 + k, j1 + k + 1)
            continue
        na, nb = A.norm[i1:i2], B.norm[j1:j2]
        if op == "delete":
            kind = "punctuation" if all(not is_word(t) and not is_number(t) for t in A.tokens[i1:i2]) else "missing"
            add(kind, i1, i2, j1, j1)
        elif op == "insert":
            kind = "punctuation" if all(not is_word(t) and not is_number(t) for t in B.tokens[j1:j2]) else "extra"
            add(kind, i1, i1, j1, j2)
        elif len(na) == len(nb):
            if sorted(na) == sorted(nb) and len(na) > 1:
                add("word_order", i1, i2, j1, j2)
            else:
                for k in range(len(na)):
                    ta, tb = A.tokens[i1 + k], B.tokens[j1 + k]
                    if is_number(ta) and is_number(tb):
                        kind = "number"
                    elif not is_word(ta) and not is_number(ta) and not is_word(tb) and not is_number(tb):
                        kind = "punctuation"
                    else:
                        kind = "word"
                    add(kind, i1 + k, i1 + k + 1, j1 + k, j1 + k + 1)
        elif sorted(na) == sorted(nb):
            add("word_order", i1, i2, j1, j2)
        else:
            add("changed_words", i1, i2, j1, j2)
    for d in diffs:
        if d["severity"] in ("cosmetic", "review") and d["kind"] in strict:
            d["severity"] = "real"
    diffs.sort(key=lambda d: (SEV_ORDER[d["severity"]], ORDER.get(d["kind"], 99), d["a_line"], d["b_line"]))
    return diffs, A.invisible, B.invisible


# ---------- pairs ----------
_NAME_INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u180e\u2060-\u206f\u2800\ufeff\u00ad\ufe00-\ufe0f\U000e0000-\U000e007f]")


def clean_name(name):
    """Pair names go into csv/html/md; strip invisible and bidi marks so they cannot reorder text."""
    return _NAME_INVISIBLE.sub("", name) or "pair"


def pairs_from_args(a):
    if a.a and a.b:
        return [(clean_name(os.path.basename(a.a)), read_text(a.a), read_text(a.b))], []
    if a.a_dir and a.b_dir:
        for d in (a.a_dir, a.b_dir):
            if not os.path.isdir(d):
                raise UserError(f"folder not found: {clip(d)}")
        fa = {f for f in os.listdir(a.a_dir) if f.lower().endswith(".txt")}
        fb = {f for f in os.listdir(a.b_dir) if f.lower().endswith(".txt")}
        both = sorted(fa & fb)
        if len(both) > MAX_PAIRS:
            raise UserError(f"more than {MAX_PAIRS} pairs, split the folders")
        unpaired = ([f"{clean_name(f)} (only in --a-dir)" for f in sorted(fa - fb)]
                    + [f"{clean_name(f)} (only in --b-dir)" for f in sorted(fb - fa)])
        return [(clean_name(f), read_text(os.path.join(a.a_dir, f)), read_text(os.path.join(a.b_dir, f))) for f in both], unpaired
    if a.csv:
        if not (a.a_col and a.b_col):
            raise UserError("--csv needs --a-col and --b-col")
        header, rows = read_table(a.csv)
        need(header, a.a_col, "original text", a.csv)
        need(header, a.b_col, "copy text", a.csv)
        if len(rows) > MAX_PAIRS:
            raise UserError(f"more than {MAX_PAIRS} rows, split the file")
        idc = a.id_col
        if idc:
            need(header, idc, "id", a.csv)
        def label(r):
            return clean_name(clip(r[idc], 60)) if idc and r[idc] else "row " + str(r["\x00row"])
        return [(label(r), r[a.a_col], r[a.b_col]) for r in rows], []
    raise UserError("give --a and --b, or --a-dir and --b-dir, or --csv with --a-col and --b-col")


def _input_paths(a):
    paths = [x for x in (a.a, a.b, a.csv) if x]
    for d in (a.a_dir, a.b_dir):
        if d and os.path.isdir(d):
            paths.extend(os.path.join(d, f) for f in os.listdir(d))
    return paths


def check_outputs(a, outputs):
    """Refuse before anything is written if any output file is one of the input files (same path,
    or the same file through a link). All checks come first so nothing is half written."""
    inputs = _input_paths(a)
    for out in outputs:
        for inp in inputs:
            same = os.path.normcase(os.path.realpath(out)) == os.path.normcase(os.path.realpath(inp))
            if not same and os.path.exists(out) and os.path.exists(inp):
                try:
                    same = os.path.samefile(out, inp)
                except OSError:
                    same = False
            if same:
                raise UserError(f"{clip(out)} is one of your input files; choose a different --out folder so nothing is overwritten")


def do_compare(a):
    del WARNINGS[:]
    pairs, unpaired = pairs_from_args(a)
    if not pairs:
        raise UserError("no pairs to compare")
    strict = tuple(x for x in (a.strict or "").split(",") if x)
    for k in strict:
        if k not in COSMETIC + REVIEW:
            raise UserError(f'--strict: unknown kind "{clip(k, 40)}". Kinds: {", ".join(REVIEW + COSMETIC)}')
    check_outputs(a, [os.path.join(a.out, n) for n in ("report.csv", "summary.md", "report.html")])
    os.makedirs(a.out, exist_ok=True)
    results, rows_out, truncated, skipped, stopped = [], [], False, [], False
    run_start = time.monotonic()
    for i, (name, ta, tb) in enumerate(pairs):
        if time.monotonic() - run_start > RUN_DEADLINE_S:
            skipped.extend(n for n, _, _ in pairs[i:])
            stopped = True
            break
        try:
            diffs, ia, ib = compare(ta, tb, strict)
        except TooComplex:
            skipped.append(name)
            continue
        real = sum(1 for d in diffs if d["severity"] == "real")
        rev = sum(1 for d in diffs if d["severity"] == "review")
        results.append({"pair": name, "real": real, "review": rev, "cosmetic": len(diffs) - real - rev, "diffs": diffs, "invisible": ia + ib})
        for d in diffs:
            if len(rows_out) >= MAX_DIFFS_TOTAL:
                truncated = True
                break
            rows_out.append({"pair": name, **d})
    cols = ["pair", "severity", "kind", "a_line", "b_line", "a_text", "b_text", "context"]
    write_csv(os.path.join(a.out, "report.csv"), cols, [{k: clip(r[k], 500) if isinstance(r[k], str) else r[k] for k in cols} for r in rows_out])
    results.sort(key=lambda r: (-r["real"], -r["review"], -r["cosmetic"], r["pair"]))
    tot_real, tot_cos = sum(r["real"] for r in results), sum(r["cosmetic"] for r in results)
    tot_rev = sum(r["review"] for r in results)
    lines = ["# Comparison summary", "",
             f"Pairs compared: {len(results)}. Pairs with real differences: {sum(1 for r in results if r['real'])}. "
             f"Real differences: {tot_real}. To review (letters that can change a word, such as ي/ى or ه/ة): {tot_rev}. Cosmetic differences: {tot_cos}.", ""]
    if strict:
        lines += [f"Treated as real because of --strict: {', '.join(strict)}.", ""]
    kinds = {}
    for r in results:
        for d in r["diffs"]:
            kinds[(d["severity"], d["kind"])] = kinds.get((d["severity"], d["kind"]), 0) + 1
    if kinds:
        lines += ["| severity | kind | count |", "|---|---|---|"]
        lines += [f"| {s} | {k} | {n} |" for (s, k), n in sorted(kinds.items(), key=lambda x: (SEV_ORDER[x[0][0]], ORDER.get(x[0][1], 99)))]
        lines += [""]
    lines += ["| pair | real | review | cosmetic |", "|---|---|---|---|"]
    lines += [f"| {md(r['pair'])} | {r['real']} | {r['review']} | {r['cosmetic']} |" for r in results[:200]]
    if len(results) > 200:
        lines += ["", f"Showing the first 200 of {len(results)} pairs; report.csv has every difference."]
    if truncated:
        lines += ["", f"report.csv stops at {MAX_DIFFS_TOTAL} rows; the counts above are complete."]
    if skipped:
        more = f" (+{len(skipped) - 50} more, all listed in report.html)" if len(skipped) > 50 else ""
        lines += ["", f"Skipped as too complex to compare safely ({len(skipped)}): "
                      + ", ".join(md(clip(u, 80)) for u in skipped[:50]) + f".{more}"]
        if stopped:
            lines += [f"Stopped early: the run took longer than {RUN_DEADLINE_S} seconds; "
                      "the pairs above were not compared."]
    if unpaired:
        lines += ["", "Not compared (no partner file): " + ", ".join(md(clip(u, 80)) for u in unpaired[:50])]
    for w in WARNINGS:
        lines += ["", "Warning: " + w]
        print("warning:", w, file=sys.stderr)
    inv = sum(r["invisible"] for r in results)
    if inv:
        lines += ["", f"{inv} invisible direction or zero-width characters were ignored in the texts."]
    lines += ["", "A = original, B = copy. Line numbers are the lines where the word starts. Your files are not changed.", ""]
    with _open_out(os.path.join(a.out, "summary.md")) as f:
        f.write("\n".join(lines))
    write_html(os.path.join(a.out, "report.html"), results, tot_real, tot_cos, skipped, tot_rev)
    print(f"{len(results)} pairs compared ({len(skipped)} skipped as too complex): {tot_real} real differences, "
          f"{tot_rev} to review, {tot_cos} cosmetic. Wrote {a.out}/report.csv, report.html, summary.md")
    if a.fail_on_real and (tot_real or tot_rev or skipped):
        return 1  # a skipped pair is unverified: never report success
    return 0


def md(s):
    return str(s).replace("|", "\\|").replace("\n", " ")


_CSS = ("body{font:15px sans-serif;margin:2em;max-width:1100px}table{border-collapse:collapse;width:100%;margin-bottom:2em}"
        "td,th{border:1px solid #ccc;padding:4px 8px;vertical-align:top}.real{background:#fde8e8}.review{background:#fff3cd}.cosmetic{color:#666}"
        "td.t{direction:rtl;text-align:right;unicode-bidi:plaintext}h2{margin-top:1.5em}")


def write_html(path, results, tot_real, tot_cos, skipped=(), tot_rev=0):
    e = html.escape
    parts = [f"<!doctype html><meta charset=utf-8><title>arabdiff report</title><style>{_CSS}</style>",
             f"<h1>Comparison report</h1><p>{tot_real} real differences, {tot_rev} to review, {tot_cos} cosmetic. A = original, B = copy.</p>"]
    for r in results:
        if not r["diffs"]:
            continue
        parts.append(f"<h2>{e(r['pair'])}: {r['real']} real, {r['review']} to review, {r['cosmetic']} cosmetic</h2><table><tr><th>Severity<th>Kind<th>A line"
                     f"<th>B line<th>Original (A)<th>Copy (B)<th>Before it (A)</tr>")
        for d in r["diffs"][:HTML_PER_PAIR]:
            parts.append(f"<tr class='{d['severity']}'><td>{d['severity']}<td>{e(d['kind'])}<td>{d['a_line']}<td>{d['b_line']}"
                         f"<td class=t>{e(clip(d['a_text'], 300))}<td class=t>{e(clip(d['b_text'], 300))}<td class=t>{e(clip(d['context'], 200))}</tr>")
        if len(r["diffs"]) > HTML_PER_PAIR:
            parts.append(f"<tr><td colspan=7>{len(r['diffs']) - HTML_PER_PAIR} more in report.csv</tr>")
        parts.append("</table>")
    if skipped:
        parts.append(f"<h2>Skipped as too complex to compare safely ({len(skipped)})</h2>"
                     "<p>These pairs were not compared. Split them and run again.<table><tr><th>Pair</tr>")
        for name in skipped:
            parts.append(f"<tr><td class=t>{e(name)}</tr>")
        parts.append("</table>")
    with _open_out(path) as f:
        f.write("".join(parts))


def main(argv=None):
    p = argparse.ArgumentParser(prog="arabdiff", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=__version__)
    sp = p.add_subparsers(dest="cmd", required=True)
    c = sp.add_parser("compare")
    c.add_argument("--out", required=True)
    c.add_argument("--a", help="original .txt")
    c.add_argument("--b", help="copy .txt")
    c.add_argument("--a-dir")
    c.add_argument("--b-dir")
    c.add_argument("--csv", help=".csv or .xlsx with both texts in columns")
    c.add_argument("--a-col")
    c.add_argument("--b-col")
    c.add_argument("--id-col", help="column that names each row in the report")
    c.add_argument("--strict", metavar="KINDS", help="comma-separated cosmetic kinds to treat as real, e.g. letter_forms,diacritics")
    c.add_argument("--fail-on-real", action="store_true", help="exit 1 when any real difference, any item to review, or any skipped pair is found")
    c.add_argument("--raw", action="store_true", help="do not prefix formula-like cells with an apostrophe")
    a = p.parse_args(argv)
    global SAFE_CELLS
    SAFE_CELLS = not a.raw
    try:
        return do_compare(a)
    except (KeyError, TypeError, AttributeError, ValueError, OSError, RecursionError) as e:
        print(f"error: unexpected problem with the input ({type(e).__name__}: {clip(e, 200)})", file=sys.stderr)
        return 2
    except UserError as e:
        print("error:", e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
