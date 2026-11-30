"""Append-only Haystack volume engine.

On-disk layout
--------------
/data/volumes/volume_000001.dat, volume_000002.dat, ...  (append-only)

Each volume is a sequence of 8-byte aligned *needles*:

    +--------+-------+---------+----------+-----+------+-------+---------+
    | magic  | flags | key_len | data_len | key | data | crc32 | padding |
    |  u32   |  u8   |   u16   |   u32    |     |      |  u32  | to 8 B  |
    +--------+-------+---------+----------+-----+------+-------+---------+

flags = 0 -> normal needle, flags = 1 -> tombstone (delete marker, no data).

In memory
---------
index: key -> (volume_id, offset, needle_size)   (one small tuple per needle)

A read is one index lookup (RAM) plus exactly one pread() of the whole needle,
so a read costs a single disk operation. The CRC is verified on every read.

Restart
-------
The index is rebuilt by scanning every volume sequentially in volume-id order;
later needles (re-uploads, tombstones) override earlier ones. A torn write at
the tail of the newest volume (crash mid-append) is truncated away.

Compaction
----------
Copies only live needles of each volume into a temp file, fsyncs it and
atomically renames it over the old volume. Superseded needles and tombstones
are dropped. Volumes are compacted in ascending order inside one locked pass,
so a tombstone is only dropped once every older copy of its key is gone.
"""

import logging
import os
import re
import struct
import threading
import time
import zlib

from . import metrics


logger = logging.getLogger("haystack.store.volume")

MAGIC = 0x48535431  # "HST1"
HEADER = struct.Struct("<IBHI")  # magic, flags, key_len, data_len
FOOTER = struct.Struct("<I")     # crc32(key + data)
ALIGN = 8

FLAG_NONE = 0
FLAG_DELETED = 1

VOLUME_RE = re.compile(r"^volume_(\d{6})\.dat$")
TMP_SUFFIX = ".compact.tmp"


class CorruptNeedle(Exception):
    pass


def needle_size(key_len: int, data_len: int) -> int:
    raw = HEADER.size + key_len + data_len + FOOTER.size
    return (raw + ALIGN - 1) // ALIGN * ALIGN


def _crc(key: bytes, data: bytes) -> int:
    return zlib.crc32(data, zlib.crc32(key)) & 0xFFFFFFFF


def encode_needle(key: bytes, data: bytes, flags: int) -> bytes:
    body = (
        HEADER.pack(MAGIC, flags, len(key), len(data))
        + key
        + data
        + FOOTER.pack(_crc(key, data))
    )
    return body + b"\0" * (needle_size(len(key), len(data)) - len(body))


def _pwrite_all(fd: int, buf: bytes, offset: int) -> None:
    view = memoryview(buf)
    while view:
        written = os.pwrite(fd, view, offset)
        view = view[written:]
        offset += written


def _fsync_dir(path: str) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Volume:

    def __init__(self, volume_id: int, path: str):
        self.id = volume_id
        self.path = path
        self.fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
        self.size = os.fstat(self.fd).st_size

    def close(self) -> None:
        os.close(self.fd)


class NeedleStore:

    def __init__(self, data_dir: str, max_volume_bytes: int, fsync: bool = True):
        self.dir = os.path.join(data_dir, "volumes")
        os.makedirs(self.dir, exist_ok=True)

        self.max_volume_bytes = max_volume_bytes
        self.fsync = fsync

        # One lock guards the index, the volume table and appends.
        # Reads hold it only for the lookup + single pread.
        self.lock = threading.RLock()

        self.volumes: dict[int, Volume] = {}
        self.index: dict[str, tuple[int, int, int]] = {}
        self.active: Volume | None = None

        self.live_bytes = 0
        self.dead_bytes = 0

        self.rebuild_seconds = 0.0
        self.rebuild_bytes_scanned = 0
        self.rebuild_needles_scanned = 0

    # ------------------------------------------------------------------ paths

    def _path(self, volume_id: int) -> str:
        return os.path.join(self.dir, f"volume_{volume_id:06d}.dat")

    # ---------------------------------------------------------------- startup

    def load(self) -> None:
        """Rebuild the in-memory index from the volume files."""
        start = time.monotonic()

        with self.lock:
            for name in os.listdir(self.dir):
                if name.endswith(TMP_SUFFIX):
                    # Leftover of an interrupted compaction; the original
                    # volume is still intact because rename never happened.
                    os.remove(os.path.join(self.dir, name))

            volume_ids = sorted(
                int(m.group(1))
                for m in (VOLUME_RE.match(n) for n in os.listdir(self.dir))
                if m
            )

            for position, volume_id in enumerate(volume_ids):
                volume = Volume(volume_id, self._path(volume_id))
                self.volumes[volume_id] = volume
                self._scan(volume, is_last=position == len(volume_ids) - 1)

            if volume_ids:
                self.active = self.volumes[volume_ids[-1]]
            else:
                self._new_volume(1)

        self.rebuild_seconds = time.monotonic() - start

        logger.info(
            "index rebuilt: %d needles, %d volumes, %d bytes scanned in %.3fs",
            len(self.index),
            len(self.volumes),
            self.rebuild_bytes_scanned,
            self.rebuild_seconds,
        )

    def _scan(self, volume: Volume, is_last: bool) -> None:
        offset = 0

        with open(volume.path, "rb") as f:
            while True:
                header = f.read(HEADER.size)

                if not header:
                    break

                if len(header) < HEADER.size:
                    break

                magic, flags, key_len, data_len = HEADER.unpack(header)

                if magic != MAGIC:
                    break

                total = needle_size(key_len, data_len)
                rest = f.read(total - HEADER.size)

                if len(rest) < total - HEADER.size:
                    break

                key = rest[:key_len]
                data = rest[key_len:key_len + data_len]
                (crc,) = FOOTER.unpack_from(rest, key_len + data_len)

                if crc != _crc(key, data):
                    break

                self._apply(key.decode(), flags, volume.id, offset, total)

                offset += total
                self.rebuild_needles_scanned += 1

        self.rebuild_bytes_scanned += offset

        if offset < volume.size:
            if is_last:
                # Torn append from a crash: drop the incomplete tail.
                logger.warning(
                    "truncating %s from %d to %d bytes (incomplete tail)",
                    volume.path, volume.size, offset,
                )
                os.ftruncate(volume.fd, offset)
                volume.size = offset
            else:
                logger.error(
                    "%s: unreadable data after offset %d, ignoring the rest",
                    volume.path, offset,
                )

    def _new_volume(self, volume_id: int) -> Volume:
        volume = Volume(volume_id, self._path(volume_id))
        self.volumes[volume_id] = volume
        self.active = volume
        _fsync_dir(self.dir)
        return volume

    def _apply(self, key: str, flags: int, volume_id: int, offset: int, total: int) -> None:
        old = self.index.get(key)

        if old is not None:
            self.live_bytes -= old[2]
            self.dead_bytes += old[2]

        if flags & FLAG_DELETED:
            self.index.pop(key, None)
            self.dead_bytes += total
        else:
            self.index[key] = (volume_id, offset, total)
            self.live_bytes += total

    # ------------------------------------------------------------ operations

    def _append(self, key: str, data: bytes, flags: int) -> None:
        buf = encode_needle(key.encode(), data, flags)

        with self.lock:
            if (
                self.active.size > 0
                and self.active.size + len(buf) > self.max_volume_bytes
            ):
                self._new_volume(max(self.volumes) + 1)

            volume = self.active
            offset = volume.size

            _pwrite_all(volume.fd, buf, offset)

            if self.fsync:
                os.fdatasync(volume.fd)

            metrics.DISK_WRITES.inc()

            volume.size += len(buf)
            self._apply(key, flags, volume.id, offset, len(buf))

    def write(self, key: str, data: bytes) -> None:
        self._append(key, data, FLAG_NONE)

    def delete(self, key: str) -> bool:
        """Append a tombstone. Returns False if the key was not live."""
        with self.lock:
            if key not in self.index:
                return False
            self._append(key, b"", FLAG_DELETED)
            return True

    def read(self, key: str) -> bytes | None:
        with self.lock:
            entry = self.index.get(key)

            if entry is None:
                return None

            volume_id, offset, total = entry
            buf = os.pread(self.volumes[volume_id].fd, total, offset)

        metrics.DISK_READS.inc()

        if len(buf) < HEADER.size:
            raise CorruptNeedle(f"short read for {key}")

        magic, flags, key_len, data_len = HEADER.unpack_from(buf)

        if magic != MAGIC or flags & FLAG_DELETED or len(buf) < needle_size(key_len, data_len):
            raise CorruptNeedle(f"bad needle header for {key}")

        start = HEADER.size
        stored_key = buf[start:start + key_len]
        data = buf[start + key_len:start + key_len + data_len]
        (crc,) = FOOTER.unpack_from(buf, start + key_len + data_len)

        if stored_key != key.encode() or crc != _crc(stored_key, data):
            raise CorruptNeedle(f"checksum mismatch for {key}")

        return data

    # ------------------------------------------------------------ compaction

    def compact(self) -> dict:
        """Rewrite every volume that holds dead bytes. Blocks writes and reads
        for the duration of the pass (volumes are small; see DESIGN.md)."""
        start = time.monotonic()
        reclaimed = 0
        rewritten = 0

        with self.lock:
            live_by_volume: dict[int, list[tuple[int, int, str]]] = {
                volume_id: [] for volume_id in self.volumes
            }

            for key, (volume_id, offset, total) in self.index.items():
                live_by_volume[volume_id].append((offset, total, key))

            for volume_id in sorted(self.volumes):
                volume = self.volumes[volume_id]
                live = sorted(live_by_volume[volume_id])
                live_size = sum(total for _, total, _ in live)

                if live_size == volume.size:
                    continue

                tmp_path = volume.path + TMP_SUFFIX
                new_fd = os.open(tmp_path, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o644)
                new_offset = 0
                moves = {}

                try:
                    for offset, total, key in live:
                        buf = os.pread(volume.fd, total, offset)
                        _pwrite_all(new_fd, buf, new_offset)
                        moves[key] = (volume_id, new_offset, total)
                        new_offset += total

                    os.fsync(new_fd)
                    os.replace(tmp_path, volume.path)
                    _fsync_dir(self.dir)

                except Exception:
                    os.close(new_fd)
                    if os.path.exists(tmp_path):
                        os.remove(tmp_path)
                    raise

                os.close(volume.fd)
                volume.fd = new_fd

                reclaimed += volume.size - new_offset
                volume.size = new_offset
                self.index.update(moves)
                rewritten += 1

            # Every dead needle and tombstone is gone now.
            self.dead_bytes = 0

            for volume_id in sorted(self.volumes):
                volume = self.volumes[volume_id]
                if volume is not self.active and volume.size == 0:
                    volume.close()
                    os.remove(volume.path)
                    del self.volumes[volume_id]

        metrics.COMPACTIONS.inc()
        metrics.RECLAIMED_BYTES.inc(reclaimed)

        result = {
            "volumes_rewritten": rewritten,
            "reclaimed_bytes": reclaimed,
            "seconds": round(time.monotonic() - start, 3),
        }

        logger.info("compaction finished: %s", result)

        return result

    # ----------------------------------------------------------------- stats

    def stats(self) -> dict:
        with self.lock:
            return {
                "needles": len(self.index),
                "volumes": len(self.volumes),
                "active_volume": self.active.id if self.active else None,
                "live_bytes": self.live_bytes,
                "dead_bytes": self.dead_bytes,
                "volume_bytes": sum(v.size for v in self.volumes.values()),
                "rebuild_seconds": round(self.rebuild_seconds, 4),
                "rebuild_bytes_scanned": self.rebuild_bytes_scanned,
                "rebuild_needles_scanned": self.rebuild_needles_scanned,
            }

    def close(self) -> None:
        with self.lock:
            for volume in self.volumes.values():
                volume.close()
            self.volumes.clear()
