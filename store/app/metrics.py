from prometheus_client import Counter, Gauge, Histogram


LOOKUPS = Counter(
    "haystack_store_lookups_total",
    "Needle read requests received (found or not)"
)

READS = Counter(
    "haystack_store_reads_total",
    "Needle reads served from disk"
)

DISK_READS = Counter(
    "haystack_store_disk_reads_total",
    "Disk read operations (pread calls) issued for needle reads"
)

DISK_WRITES = Counter(
    "haystack_store_disk_writes_total",
    "Disk append operations (needles and tombstones)"
)

READ_LATENCY = Histogram(
    "haystack_store_read_latency_seconds",
    "Store-local needle read latency",
    buckets=(0.0005, 0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0)
)

COMPACTIONS = Counter(
    "haystack_store_compactions_total",
    "Completed compaction passes"
)

RECLAIMED_BYTES = Counter(
    "haystack_store_reclaimed_bytes_total",
    "Bytes reclaimed by compaction"
)

NEEDLES = Gauge("haystack_store_needles", "Live needles in the in-memory index")
VOLUMES = Gauge("haystack_store_volumes", "Volume files on disk")
LIVE_BYTES = Gauge("haystack_store_live_bytes", "Bytes held by live needles")
DEAD_BYTES = Gauge("haystack_store_dead_bytes", "Bytes held by deleted/superseded needles")
REBUILD_SECONDS = Gauge("haystack_store_rebuild_seconds", "Time the last startup index rebuild took")
REBUILD_BYTES = Gauge("haystack_store_rebuild_bytes_scanned", "Bytes scanned by the last startup rebuild")


def refresh(stats: dict) -> None:
    NEEDLES.set(stats["needles"])
    VOLUMES.set(stats["volumes"])
    LIVE_BYTES.set(stats["live_bytes"])
    DEAD_BYTES.set(stats["dead_bytes"])
    REBUILD_SECONDS.set(stats["rebuild_seconds"])
    REBUILD_BYTES.set(stats["rebuild_bytes_scanned"])
