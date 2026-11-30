"""Durable queue of delete targets that could not be reached.

A target is a store name ("store1") or "cache". If a replica is down or
partitioned during DELETE, its tombstone is retried here until it succeeds,
so the deletion eventually reaches every copy and the space can be reclaimed
by compaction. The directory's 'deleted' status already makes reads 404.
"""

import json
import logging
import os

from .metrics import PENDING_DELETES


logger = logging.getLogger("haystack.photo_access")


class PendingDeletes:

    def __init__(self, data_dir: str):
        os.makedirs(data_dir, exist_ok=True)
        self.path = os.path.join(data_dir, "pending_deletes.json")
        self.items: dict[str, set[str]] = {}
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                self.items = {k: set(v) for k, v in json.load(f).items()}
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            logger.exception("could not read %s, starting empty", self.path)

        self._update_gauge()

    def _save(self) -> None:
        tmp = self.path + ".tmp"

        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({k: sorted(v) for k, v in self.items.items()}, f)
            f.flush()
            os.fsync(f.fileno())

        os.replace(tmp, self.path)
        self._update_gauge()

    def _update_gauge(self) -> None:
        PENDING_DELETES.set(sum(len(v) for v in self.items.values()))

    def add(self, photo_id: str, targets: list[str]) -> None:
        if not targets:
            return
        self.items.setdefault(photo_id, set()).update(targets)
        self._save()

    def done(self, photo_id: str, target: str) -> None:
        targets = self.items.get(photo_id)
        if not targets or target not in targets:
            return
        targets.discard(target)
        if not targets:
            del self.items[photo_id]
        self._save()

    def snapshot(self) -> dict[str, set[str]]:
        return {k: set(v) for k, v in self.items.items()}
