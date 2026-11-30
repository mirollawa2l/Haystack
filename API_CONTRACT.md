# Internal API contract

## photo_access (`http://photo_access:8000`) — Member 3

Called by the frontend gateway. Forward `X-Request-ID` on every call.

| Request | Behavior |
|---|---|
| `PUT /photos/{id}` body = PNG bytes | Encodes WebP `full` (≤2048 px) and `thumb` (≤128 px), writes both to every store. `201` → `{"photo_id", "store_locations": ["store1","store2"], "failed_locations": [], "content_type": "image/webp", "sizes": {"full": {"bytes","width","height"}, "thumb": {...}}}`. `400` invalid image, `503` fewer than `MIN_WRITE_REPLICAS` replicas written. |
| `GET /photos/{id}?size=full\|thumb[&locations=store1,store2]` | cache1 hit → bytes; miss → first reachable replica, then fills cache1. `200 image/webp` (headers `X-Cache: HIT\|MISS`, `X-Served-By`), `404` not on any reachable replica, `503` no replica reachable, `400` bad size. |
| `DELETE /photos/{id}` | Invalidates cache1 (both sizes), tombstones on every store, invalidates again. Always `204`; unreachable targets are retried in the background (`X-Pending-Targets` header lists them). |
| `POST /admin/compact` | Runs compaction on every store, returns per-store result. |
| `GET /stores` | Per-store stats (needles, live/dead bytes, rebuild time) and pending deletes. |
| `GET /healthz` | `200` when at least one store replica is up (cache is optional). |
| `GET /metrics` | `haystack_cache_hits_total{cache="photo"}`, `haystack_cache_misses_total{cache="photo"}`, `haystack_read_latency_seconds{source="cache\|store"}` (histogram → p50/p99), `haystack_photo_disk_ops_total` / `haystack_photo_reads_total` (= disk ops per read), `haystack_replica_failures_total`, `haystack_pending_delete_targets`. |

Expected gateway flow (from the agreed workflows):

- **Upload**: gateway generates UUID → `PUT /photos/{id}` → registers `store_locations`, `content_type` and `sizes` (as `metadata`) in the directory → `201 {"id"}`.
- **Read**: gateway gets directory metadata → `404` unless `status == active` → `GET /photos/{id}?size=…&locations=<store_locations joined by ,>` → stream bytes and `Content-Type`.
- **Delete**: gateway marks deleted in the directory → `DELETE /photos/{id}` → `204`.

## store1 / store2 (`http://storeN:8000`) — Member 3

Called only by photo_access.

| Request | Behavior |
|---|---|
| `PUT /needles/{id}/{size}` | Appends a needle to the active volume (fdatasync). `201`. |
| `GET /needles/{id}/{size}` | One in-memory lookup + one `pread`. `200 application/octet-stream`, `404`, `500` on checksum failure. |
| `DELETE /needles/{id}` | Appends tombstones for every size. Idempotent `204`. |
| `POST /admin/compact` | Rewrites volumes that hold dead bytes. |
| `GET /stats`, `/healthz`, `/livez`, `/metrics` | `haystack_store_reads_total`, `haystack_store_disk_reads_total`, `haystack_store_read_latency_seconds`, `haystack_store_live_bytes`, `haystack_store_dead_bytes`, `haystack_store_rebuild_seconds`, `haystack_store_compactions_total`, `haystack_store_reclaimed_bytes_total`. |
