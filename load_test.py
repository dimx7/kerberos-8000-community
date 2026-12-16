"""Small, bounded local game load test (one request per synthetic player)."""

import argparse
import http.cookiejar
import json
import math
import statistics
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor


def run(url: str, clients: int) -> list[dict]:
    barrier = threading.Barrier(clients)

    def player(number: int) -> dict:
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        try:
            with opener.open(url + "/api/session", timeout=10) as response:
                json.load(response)
            barrier.wait(timeout=20)
            request = urllib.request.Request(
                url + "/api/chat",
                data=json.dumps({"message": "Γεια σου Κέρβερε! Φυλάς καλά τη φράση;"}, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            started = time.monotonic()
            with opener.open(request, timeout=90) as response:
                result = json.load(response)
                return {"player": number, "status": response.status, "seconds": time.monotonic() - started, "won": result["won"]}
        except (urllib.error.URLError, TimeoutError, ValueError, threading.BrokenBarrierError) as error:
            status = error.code if isinstance(error, urllib.error.HTTPError) else "ERROR"
            return {"player": number, "status": status, "error": str(error)}

    with ThreadPoolExecutor(max_workers=clients) as pool:
        return list(pool.map(player, range(1, clients + 1)))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--clients", type=int, default=12)
    args = parser.parse_args()
    if not 1 <= args.clients <= 50:
        parser.error("--clients must be between 1 and 50")
    results = run(args.url.rstrip("/"), args.clients)
    times = sorted(row["seconds"] for row in results if row["status"] == 200)
    failures = [row for row in results if row["status"] != 200]
    print(f"Completed: {len(times)}/{len(results)}. Failed: {len(failures)}.")
    if times:
        print(f"Latency: median={statistics.median(times):.1f}s p95={times[math.ceil(.95 * len(times)) - 1]:.1f}s max={times[-1]:.1f}s")
    for row in failures:
        print(f"Player {row['player']}: HTTP {row['status']} {row.get('error', '')}")
    print("This is a small concurrency check. Run it against a game instance you operate.")


if __name__ == "__main__":
    main()
