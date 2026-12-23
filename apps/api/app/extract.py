"""Bounded local document extraction. Never execute document content."""

import csv
import io
import os
from pathlib import Path
import shutil
import subprocess  # nosec B404
import sys
import tempfile

from app.content_policy import validate_document

TYPES = {
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".csv": "text/csv",
    ".pdf": "application/pdf",
}
MAX_TEXT = 2 * 1024 * 1024


def pdf_command():
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    exe = os.path.realpath(exe)
    args = [exe, "-enc", "UTF-8", "-layout", "-", "-"]
    if sys.platform == "darwin" and os.path.isfile("/usr/bin/sandbox-exec"):
        policy = """(version 1)(deny default)
        (allow process-exec)(allow sysctl-read)(allow file-read* (literal "/"))(allow file-read-metadata)
        (allow file-read* (subpath "/usr") (subpath "/System") (subpath "/Library/Fonts")
          (subpath "/opt/homebrew/Cellar") (subpath "/opt/homebrew/opt")
          (subpath "/opt/homebrew/lib") (subpath "/opt/homebrew/share") (literal "/dev/null"))"""
        return ["/usr/bin/sandbox-exec", "-p", policy, *args]
    if sys.platform == "linux" and shutil.which("bwrap") and exe.startswith("/usr/"):
        cmd = [
            shutil.which("bwrap"),
            "--unshare-all",
            "--die-with-parent",
            "--ro-bind",
            "/usr",
            "/usr",
            "--dev",
            "/dev",
        ]
        for path in ("/lib", "/lib64", "/etc/fonts"):
            if os.path.exists(path):
                cmd.extend(["--ro-bind", path, path])
        return [*cmd, "--", *args]
    return None


def pdf_text(raw):
    cmd = pdf_command()
    if not cmd:
        raise ValueError("No isolated PDF parser")
    # A separate interpreter sets limits before exec, avoiding preexec_fn in API threads.
    launcher = """import os,resource,sys
for key,n in [(resource.RLIMIT_CPU,6),(resource.RLIMIT_FSIZE,2097153),(resource.RLIMIT_CORE,0)]:
    resource.setrlimit(key,(n,n))
os.execv(sys.argv[1],sys.argv[1:])"""
    try:
        with tempfile.TemporaryFile() as out:
            # Fixed interpreter and sandbox arguments. Document bytes only enter via stdin.
            subprocess.run(  # nosec B603
                [sys.executable, "-I", "-c", launcher, *cmd],
                input=raw,
                stdout=out,
                cwd="/",
                stderr=subprocess.DEVNULL,
                env={"LANG": "C", "HOME": "/nonexistent"},
                timeout=10,
                check=True,
            )
            out.seek(0)
            data = out.read(MAX_TEXT + 1)
            if len(data) > MAX_TEXT:
                raise ValueError
            return data.decode("utf-8").removesuffix("\f")
    except (subprocess.SubprocessError, OSError):
        raise ValueError("PDF extraction unavailable") from None


def extract(name, mime, raw, maximum):
    kind = Path(name).suffix.lower()
    if not name.isprintable() or len(name) > 240 or TYPES.get(kind) != mime:
        raise ValueError
    if kind == ".pdf":
        validate_document(name, mime, raw, byte_limit=maximum)
        return pdf_text(raw)
    validate_document(name + ".txt", "text/plain", raw, byte_limit=maximum)
    text = raw.decode("utf-8-sig")
    if kind != ".csv":
        return text
    if "\f" in text:
        raise ValueError
    try:
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        header = next(reader, [])
        if (
            not 1 <= len(header) <= 64
            or not all(h.strip() for h in header)
            or len(set(header)) != len(header)
        ):
            raise ValueError
        records = []
        size = 0
        for row in reader:
            if len(row) != len(header) or len(records) >= 1024:
                raise ValueError
            line = " | ".join(f"{key}: {value}" for key, value in zip(header, row))
            size += len(line.encode())
            if size > MAX_TEXT:
                raise ValueError
            records.append(line)
        return "\f".join(records)
    except csv.Error:
        raise ValueError from None
