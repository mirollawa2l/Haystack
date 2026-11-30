"""Generate a short real workload for monitoring; creates/deletes its own photo only."""
import argparse
import struct
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import httpx


def png():
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data +
                struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff))
    w = h = 512
    rows = b"".join(b"\0" + bytes(v for x in range(w) for v in
        ((x * 3 + y) % 256, (x + y * 2) % 256, (x * y) % 256)) for y in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w,h,8,2,0,0,0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--base", default="http://localhost:8080")
    p.add_argument("--seconds", type=float, default=60)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--keep", action="store_true", help="Keep the new photo for a failure demo")
    args = p.parse_args()
    if args.seconds <= 0 or not 1 <= args.workers <= 16:
        p.error("positive duration and 1-16 workers required")
    with httpx.Client(base_url=args.base, timeout=30, trust_env=False) as c:
        r = c.post("/photos", content=png(), headers={"Content-Type":"image/png"})
        r.raise_for_status()
        path = "/photos/" + r.json()["id"]
        print("Demo photo:", path, flush=True)
        end = time.monotonic() + args.seconds
        def worker():
            counts = Counter()
            i = 0
            while time.monotonic() < end:
                try:
                    r = c.get(path, params={"size":"full" if i % 2 == 0 else "thumb"})
                    counts[f"HTTP {r.status_code}"] += 1
                    if r.status_code == 200:
                        counts[r.headers.get("X-Cache", "UNKNOWN")] += 1
                except httpx.HTTPError:
                    counts["transport error"] += 1
                i += 1
                time.sleep(.1)
            return counts
        try:
            with ThreadPoolExecutor(max_workers=args.workers) as pool:
                result = sum(pool.map(lambda _: worker(), range(args.workers)), Counter())
            print(dict(result), flush=True)
        finally:
            if not args.keep:
                r = c.delete(path)
                print("Cleanup:", r.status_code, flush=True)
                r.raise_for_status()
        if result["transport error"] or any(k.startswith("HTTP ") and k != "HTTP 200" and v for k,v in result.items()):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
