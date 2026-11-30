# Photo store and photo cache — design notes (Member 3)

Containers: `photo_access` (coordinator), `cache1` (Redis), `store1`, `store2`.
Code: `store/app/volume.py` (volume engine), `store/app/server.py`,
`photo_access/app/*`.

## How many copies of each photo exist, and on which hosts?

Two: one on `store1` and one on `store2`, each with its own Docker volume.
Each copy holds two needles, `{id}/full` and `{id}/thumb` (WebP). An upload
returns 201 only when `MIN_WRITE_REPLICAS` (default 2 = all) stores
acknowledged both needles after `fdatasync`, like Haystack's synchronous
replicated write. The directory records `store_locations`. `cache1` may hold a
third, volatile copy (LRU, 1 h TTL).

## What does a store host keep in memory, and how many disk ops per read?

Only the needle index: `key -> (volume_id, offset, needle_size)` — one dict
entry per needle (roughly 150–200 B in CPython), plus one open file descriptor
per volume. Photo bytes are never held in memory. A read is one dict lookup
and **exactly one `pread`** of the whole needle (header, key, data, CRC), then
the CRC is checked. Metrics: `haystack_store_disk_reads_total /
haystack_store_reads_total` = 1.0; at the photo_access level a cache hit costs
0 disk ops (`haystack_photo_disk_ops_total / haystack_photo_reads_total`).

## What happens to the caches when a photo is deleted or replaced?

Delete: the directory marks the photo deleted first (so reads 404 immediately),
then photo_access deletes `photo:{id}:full|thumb` from cache1, appends
tombstones on both stores, and deletes the cache keys again to close the race
with a concurrent miss that refills the cache. If cache1 or a store is
unreachable, the target is written to a durable retry queue
(`/data/pending_deletes.json`) and retried every 5 s.
Replace: a new `PUT` appends a newer needle; the later needle wins in the index
and the old one becomes dead bytes. The gateway must call `DELETE` (or the
cache invalidation) on replace so cache1 does not serve old bytes; ids are
UUIDs, so in practice a replace is a new id.

## How does a restarted store host rebuild its state?

On start-up, before serving `/healthz`, it scans every volume file in id order,
validates each needle's magic and CRC and replays it into the index (later
needles and tombstones override earlier ones). A torn write at the tail of the
newest volume is truncated. Cost is one sequential read of all volume bytes:
O(total data), reported as `haystack_store_rebuild_seconds` and
`haystack_store_rebuild_bytes_scanned`. Haystack avoids the full scan with an
index checkpoint file; we skip it because a few thousand small photos scan in
well under a second.

## How do you reclaim space from deleted photos?

Compaction (`POST /admin/compact`, or automatically every 60 s when dead bytes
≥ 50 % and ≥ 1 MiB). For each volume holding dead bytes, the live needles are
copied to `volume_N.dat.compact.tmp`, fsynced, and atomically renamed over the
original; the index is repointed. Tombstones are dropped because volumes are
compacted oldest-first in one pass, so older copies of the key are already gone.
A crash mid-compaction leaves the original volume intact (the temp file is
deleted at start-up). Trade-off: the pass holds the store lock, so reads and
writes on that store pause while it runs; reads keep flowing from the other
replica.

## Failure behaviour

- Store killed: photo_access gets a connection error, marks the store down for
  3 s, and reads the other replica in the same request. On restart the store
  rebuilds its index and is used again.
- Cache killed: every Redis error becomes a miss (0.3 s connect timeout), so
  reads fall through to the stores without errors.
- Partitioned store: same as killed (2 s read timeout bounds the stall);
  pending tombstones are retried when the store is reachable again.
- Limitation: an upload while a store is down fails (503) by default; with
  `MIN_WRITE_REPLICAS=1` it succeeds with one copy and there is no automatic
  re-replication yet.
