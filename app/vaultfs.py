"""Read publications straight out of the vault zips, without extracting.

PDF and EPUB entries are stored uncompressed, so they are served by byte range
directly from the zip file. MD entries are deflated and small, so they are read whole.
"""
import io
import os
import struct
import threading
import zipfile
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from . import config

_lock = threading.Lock()
_zips: "OrderedDict[str, zipfile.ZipFile]" = OrderedDict()
_MAX_OPEN = 32


@dataclass
class Entry:
    zip_path: Path
    name: str
    size: int            # uncompressed size
    stored: bool
    data_offset: int     # offset of raw data in the zip (valid when stored)


def split_path(p: str):
    """'PDF/Doctrine & Field Manuals/Aviation.zip/FM 1 (2020-01) X.pdf' -> (zip rel path, inner name)."""
    z, sep, inner = p.partition(".zip/")
    if not sep:
        raise FileNotFoundError(p)
    return z + ".zip", inner


def _zip(rel: str) -> zipfile.ZipFile:
    with _lock:
        zf = _zips.get(rel)
        if zf is not None:
            _zips.move_to_end(rel)
            return zf
        path = config.VAULT_DIR / rel
        if not path.exists():
            raise FileNotFoundError(str(path))
        zf = zipfile.ZipFile(path)
        _zips[rel] = zf
        while len(_zips) > _MAX_OPEN:
            _, old = _zips.popitem(last=False)
            old.close()
        return zf


def zip_exists(p: str) -> bool:
    try:
        rel, _ = split_path(p)
    except FileNotFoundError:
        return False
    return (config.VAULT_DIR / rel).exists()


def entry(p: str) -> Entry:
    rel, inner = split_path(p)
    zf = _zip(rel)
    info = zf.getinfo(inner)
    zpath = config.VAULT_DIR / rel
    offset = 0
    stored = info.compress_type == zipfile.ZIP_STORED
    if stored:
        with open(zpath, "rb") as f:
            f.seek(info.header_offset)
            hdr = f.read(30)
            if hdr[:4] != b"PK\x03\x04":
                raise IOError("bad local header")
            n, m = struct.unpack("<HH", hdr[26:30])
            offset = info.header_offset + 30 + n + m
    return Entry(zpath, inner, info.file_size, stored, offset)


def read_all(p: str) -> bytes:
    e = entry(p)
    if e.stored:
        with open(e.zip_path, "rb") as f:
            return os.pread(f.fileno(), e.size, e.data_offset)
    rel, inner = split_path(p)
    # A fresh ZipFile per call keeps deflate reads thread-safe.
    with zipfile.ZipFile(config.VAULT_DIR / rel) as zf:
        return zf.read(inner)


def iter_range(e: Entry, start: int, end: int, chunk: int = 256 * 1024):
    """Yield bytes [start, end] (inclusive) of a stored entry."""
    with open(e.zip_path, "rb") as f:
        fd = f.fileno()
        pos = start
        while pos <= end:
            n = min(chunk, end - pos + 1)
            data = os.pread(fd, n, e.data_offset + pos)
            if not data:
                break
            yield data
            pos += len(data)


class EntryReader(io.RawIOBase):
    """Seekable read-only view of one stored zip entry, so a PDF can be parsed without loading it whole."""

    def __init__(self, e: Entry):
        self._f = open(e.zip_path, "rb")
        self._base, self._size, self._pos = e.data_offset, e.size, 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self._pos

    def seek(self, offset, whence=io.SEEK_SET):
        if whence == io.SEEK_SET:
            self._pos = offset
        elif whence == io.SEEK_CUR:
            self._pos += offset
        else:
            self._pos = self._size + offset
        self._pos = max(0, min(self._pos, self._size))
        return self._pos

    def readinto(self, b):
        n = min(len(b), self._size - self._pos)
        if n <= 0:
            return 0
        data = os.pread(self._f.fileno(), n, self._base + self._pos)
        b[: len(data)] = data
        self._pos += len(data)
        return len(data)

    def close(self):
        if not self.closed:
            self._f.close()
        super().close()


def open_pdf(p: str):
    """A pypdfium2 document for a publication's PDF: streamed when stored, from memory otherwise."""
    import pypdfium2 as pdfium
    e = entry(p)
    if e.stored:
        return pdfium.PdfDocument(EntryReader(e), autoclose=True)
    return pdfium.PdfDocument(read_all(p))
