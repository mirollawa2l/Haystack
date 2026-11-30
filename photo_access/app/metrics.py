from prometheus_client import Counter, Gauge, Histogram


# Names required by the submission contract (section 7). The "cache" label
# separates this photo cache from the directory cache; the checker sums labels.
CACHE_HITS = Counter(
    "haystack_cache_hits_total",
    "Photo cache hits",
    ["cache"]
)

CACHE_MISSES = Counter(
    "haystack_cache_misses_total",
    "Photo cache misses",
    ["cache"]
)

CACHE_HITS.labels("photo")
CACHE_MISSES.labels("photo")

CACHE_ERRORS = Counter(
    "haystack_photo_cache_errors_total",
    "Photo cache operations that failed (cache down or partitioned)",
    ["op"]
)

READ_LATENCY = Histogram(
    "haystack_read_latency_seconds",
    "Photo read latency inside photo_access",
    ["source"],
    buckets=(0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)
)

STORE_DISK_OPS = Counter(
    "haystack_photo_disk_ops_total",
    "Store disk reads caused by photo reads (0 on a cache hit, 1 per store read)"
)

PHOTO_READS = Counter(
    "haystack_photo_reads_total",
    "Photo reads answered with 200"
)

REPLICA_FAILURES = Counter(
    "haystack_replica_failures_total",
    "Requests to a store replica that failed (timeout, refused, 5xx)",
    ["store", "op"]
)

UPLOADS = Counter(
    "haystack_photo_uploads_total",
    "Photo uploads by outcome",
    ["result"]
)

DELETES = Counter(
    "haystack_photo_deletes_total",
    "Photo deletes handled"
)

PENDING_DELETES = Gauge(
    "haystack_pending_delete_targets",
    "Delete/invalidation targets waiting to be retried"
)
