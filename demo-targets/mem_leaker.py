"""Intentionally leaky workload bounded by Docker container memory limits."""

import os
import time

CHUNK_MB = int(os.getenv("LEAK_CHUNK_MB", "4"))
INTERVAL_SEC = float(os.getenv("LEAK_INTERVAL_SEC", "3.0"))
MAX_CHUNKS = int(os.getenv("LEAK_MAX_CHUNKS", "28"))


def main() -> None:
    retained: list[bytearray] = []
    print(f"Starting bounded memory leaker: {CHUNK_MB} MiB every {INTERVAL_SEC}s", flush=True)
    while True:
        if len(retained) < MAX_CHUNKS:
            retained.append(bytearray(CHUNK_MB * 1024 * 1024))
            print(f"Allocated {len(retained) * CHUNK_MB} MiB", flush=True)
        time.sleep(INTERVAL_SEC)


if __name__ == "__main__":
    main()

