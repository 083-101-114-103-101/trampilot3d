"""Read single files out of a large ZIP on a web server without downloading the whole archive.

The Stadt Zürich open-data server supports HTTP range requests, so `zipfile` can work on a
file-like object that fetches only the byte ranges it needs (the directory at the end of the
archive, then the entries that are asked for).
"""
import io
import os
import pickle
import struct
import time
import urllib.request
import zipfile
import zlib

USER_AGENT = "trampilot-data-pipeline/0.1"


class HttpRangeFile(io.RawIOBase):
    """Seekable read-only view of a remote file, fetched in cached blocks."""

    def __init__(self, url, block_size=4 * 1024 * 1024, max_blocks=24):
        self.url = url
        self.block_size = block_size
        self.max_blocks = max_blocks
        self.position = 0
        self.blocks = {}
        self.bytes_fetched = 0
        request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=60) as response:
            self.size = int(response.headers["Content-Length"])

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=io.SEEK_SET):
        if whence == io.SEEK_SET:
            self.position = offset
        elif whence == io.SEEK_CUR:
            self.position += offset
        elif whence == io.SEEK_END:
            self.position = self.size + offset
        return self.position

    def _block(self, index):
        if index not in self.blocks:
            start = index * self.block_size
            end = min(start + self.block_size, self.size) - 1
            request = urllib.request.Request(self.url, headers={"User-Agent": USER_AGENT, "Range": f"bytes={start}-{end}"})
            for attempt in range(4):
                try:
                    with urllib.request.urlopen(request, timeout=120) as response:
                        data = response.read()
                    break
                except Exception:
                    if attempt == 3:
                        raise
            self.bytes_fetched += len(data)
            if len(self.blocks) >= self.max_blocks:
                self.blocks.pop(next(iter(self.blocks)))
            self.blocks[index] = data
        return self.blocks[index]

    def read(self, size=-1):
        if size is None or size < 0:
            size = self.size - self.position
        size = max(0, min(size, self.size - self.position))
        chunks = []
        remaining = size
        while remaining > 0:
            index, offset = divmod(self.position, self.block_size)
            piece = self._block(index)[offset:offset + remaining]
            if not piece:
                break
            chunks.append(piece)
            self.position += len(piece)
            remaining -= len(piece)
        return b"".join(chunks)

    def readinto(self, buffer):
        data = self.read(len(buffer))
        buffer[:len(data)] = data
        return len(data)


def open_remote_zip(url):
    """Returns (ZipFile, HttpRangeFile). Opening reads only the archive's directory."""
    remote = HttpRangeFile(url)
    return zipfile.ZipFile(io.BufferedReader(remote, buffer_size=1024 * 1024)), remote


class RemoteZipIndex:
    """Directory of a remote ZIP, cached on disk, with exact-range reads of single entries.

    Reading through `zipfile` fetches whole cache blocks; for thousands of small scattered files it
    is far cheaper to request exactly the bytes of each entry.
    """

    def __init__(self, url, cache_file):
        self.url = url
        if os.path.isfile(cache_file):
            with open(cache_file, "rb") as handle:
                self.entries = pickle.load(handle)
        else:
            archive, _ = open_remote_zip(url)
            self.entries = {info.filename: (info.header_offset, info.compress_size, info.file_size, info.compress_type)
                            for info in archive.infolist()}
            os.makedirs(os.path.dirname(cache_file), exist_ok=True)
            with open(cache_file, "wb") as handle:
                pickle.dump(self.entries, handle)

    def size(self, name):
        return self.entries[name][2]

    def read(self, name):
        header_offset, compressed_size, _, method = self.entries[name]
        # local header: 30 bytes + file name + extra field (length unknown until read, so over-read a little)
        length = 30 + 1024 + compressed_size
        request = urllib.request.Request(self.url, headers={
            "User-Agent": USER_AGENT, "Range": f"bytes={header_offset}-{header_offset + length - 1}"})
        for attempt in range(5):
            try:
                with urllib.request.urlopen(request, timeout=120) as response:
                    buffer = response.read()
                break
            except Exception:
                if attempt == 4:
                    raise
                time.sleep(1.0 + attempt)
        signature, _, _, _, _, _, _, _, _, name_length, extra_length = struct.unpack("<IHHHHHIIIHH", buffer[:30])
        if signature != 0x04034B50:
            raise RuntimeError(f"Bad local header for {name}")
        start = 30 + name_length + extra_length
        data = buffer[start:start + compressed_size]
        if len(data) != compressed_size:
            raise RuntimeError(f"Short read for {name}")
        if method == zipfile.ZIP_STORED:
            return data
        if method == zipfile.ZIP_DEFLATED:
            return zlib.decompress(data, -15)
        raise RuntimeError(f"Unsupported compression {method} for {name}")
