"""Print-only engines. Never search the case folder or PATH for executables."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys


def installation():
    if sys.platform == "win32":
        home = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))/"Tesseract-OCR"
        if not home.is_absolute() or len(home.drive) != 2:
            raise ValueError("invalid Program Files location")
        return home/"tesseract.exe", [home/"tessdata"]
    return Path("/usr/bin/tesseract"), [Path("/usr/share")/name for name in
            ("tesseract-ocr/5/tessdata", "tesseract-ocr/4.00/tessdata", "tessdata")]


def models(folder):
    return [folder/(lang+".traineddata") for lang in ("rus", "eng")]


def probe():
    if sys.platform == "darwin":
        ready = all(Path("/usr/bin", key).is_file() for key in ("swift", "sandbox-exec"))
        return {"engine":"apple-vision", "status":"probe-on-use" if ready else "unavailable",
                "languages":["ru-RU", "en-US"]}
    binary, folders = installation()
    data = any(all(p.is_file() for p in models(folder)) for folder in folders)
    return {"engine":"tesseract", "status":"probe-on-use" if binary.is_file() and data else "unavailable",
            "languages":["rus", "eng"]}


def setup():
    binary, folders = installation()
    folder = next((p for p in folders if all(m.is_file() for m in models(p))), None)
    if folder is None or not binary.is_file():
        raise ValueError("missing local Tesseract or rus/eng models")
    digest = hashlib.sha256(b"tesseract-tsv-v1-rus+eng")
    for item in (binary, *models(folder)):
        # Fingerprint the actual program and language files, not their names.
        with item.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return binary, folder, digest.hexdigest()


def parse(raw):
    rows = raw.decode("utf-8-sig").splitlines()
    header = "level page_num block_num par_num line_num word_num left top width height conf text"
    if not rows or rows[0].split("\t") != header.split():
        raise ValueError("invalid Tesseract header")
    size = None
    lines = {}
    for row in rows[1:]:
        cells = row.split("\t", 11)
        if len(cells) != 12:
            raise ValueError("truncated OCR output")
        level, page, block, para, line, word, x, y, w, h = map(int, cells[:10])
        if page != 1 or not 1 <= level <= 5 or w <= 0 or h <= 0 or min(x, y) < 0:
            raise ValueError("unexpected page or dimensions")
        if level == 1:
            if size or x or y:
                raise ValueError("expected one complete image")
            size = w, h
        if not size or x+w > size[0] or y+h > size[1]:
            raise ValueError("invalid OCR bounds")
        if level != 5:
            continue
        confidence = float(cells[10])/100
        if not 0 <= confidence <= 1 or not cells[11].strip():
            raise ValueError("invalid OCR word")
        lines.setdefault((block,para,line), []).append((x,y,x+w,y+h,confidence,cells[11]))
    if size is None:
        raise ValueError("missing OCR page")
    width, height = size
    result = []
    for words in lines.values():
        left, top, right, bottom, scores, text = zip(*words)
        result.append(dict(text=" ".join(text), confidence=min(scores),
                           box=[min(left)/width, (height-max(bottom))/height,
                                (max(right)-min(left))/width, (max(bottom)-min(top))/height]))
    return dict(revision=1, lines=result)


def recognize(data, engine):
    binary, folder, _ = engine
    # Use stdin, never an image filename, and do not load a config from the case.
    command = [str(binary), "stdin", "stdout", "--tessdata-dir", str(folder),
               "-l", "rus+eng", "-c", "tessedit_create_tsv=1"]
    env = {name: os.environ[name] for name in ("SystemRoot", "WINDIR") if name in os.environ}
    proc = subprocess.run(command, cwd=binary.parent, input=data, capture_output=True, env=env)
    if proc.returncode or b"Failed loading language" in proc.stderr or b"Error opening data" in proc.stderr:
        raise ValueError("incomplete Tesseract run")
    return parse(proc.stdout)
