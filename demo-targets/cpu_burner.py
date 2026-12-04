"""Intentionally CPU-intensive workload bounded by Docker CPU limits."""

import math
import os
import time


def main() -> None:
    print("Starting bounded CPU burner", flush=True)
    duty_sleep = float(os.getenv("CPU_DUTY_SLEEP", "0.0"))
    val = 1.0001
    while True:
        for _ in range(200_000):
            val = math.sqrt(val * val + 1.0001)
        if duty_sleep > 0:
            time.sleep(duty_sleep)


if __name__ == "__main__":
    main()

