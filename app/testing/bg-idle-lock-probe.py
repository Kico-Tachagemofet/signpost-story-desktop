"""Check whether Host.stream keeps its RLock across an idle heartbeat yield.

Before the proposed fix:
    python -X utf8 app/testing/bg-idle-lock-probe.py --expect held
After the proposed fix:
    python -X utf8 app/testing/bg-idle-lock-probe.py --expect released

Uses the real Host with one temporary directory inside app/.testdata. It does
not attach a narrator, create/open a game, start HTTP, or call a model.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import tempfile


REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from service.host import Host  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--expect", choices=("held", "released"), default="released",
                        help="held reproduces the current defect; released verifies the proposed fix (default)")
    args = parser.parse_args(argv)
    test_root = REPO / "app" / ".testdata"
    test_root.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="bg-idle-lock-", dir=test_root) as data_dir:
        host = Host(data_dir, "isolated-idle-lock-probe", scripts_dir=str(REPO / "symbols"))
        assert host.narrator is None, "probe must not attach a narrator"
        stream = host.stream(idle_frame_s=0.001, poll_s=0.001)
        with ThreadPoolExecutor(max_workers=1) as producer, ThreadPoolExecutor(max_workers=1) as closer:
            def lock_available():
                acquired = host.lock.acquire(blocking=False)
                if acquired:
                    host.lock.release()
                return acquired

            def close_elsewhere():
                try:
                    stream.close()
                    return None
                except Exception as error:
                    return f"{type(error).__name__}: {error}"

            def release_probe_lock():
                # Only this probe's producer can own the lock. Cleanup runs
                # there so the defective generator cannot leave it acquired.
                while host.lock._is_owned():
                    host.lock.release()

            try:
                first = producer.submit(next, stream).result(timeout=2)
                before = lock_available()
                idle = producer.submit(next, stream).result(timeout=2)
                during = lock_available()
                close_error = closer.submit(close_elsewhere).result(timeout=2)
                after = lock_available()
            finally:
                producer.submit(release_probe_lock).result(timeout=2)

        released = during and after and close_error is None
        held = not during and not after and close_error == "RuntimeError: cannot release un-acquired lock"
        matched = first["frame"] == "engine.status" and idle["frame"] == "engine.status" and before
        matched = bool(matched and (released if args.expect == "released" else held))
        print(json.dumps({
            "expected": args.expect,
            "first_frame": first["frame"],
            "lock_available_before_idle": before,
            "idle_frame": idle["frame"],
            "lock_available_while_idle_yielded": during,
            "cross_thread_close_error": close_error,
            "lock_available_after_cross_thread_close": after,
            "narrator_attached": host.narrator is not None,
            "model_calls": 0,
            "matched": matched,
        }, ensure_ascii=False))
        return 0 if matched else 1


if __name__ == "__main__":
    raise SystemExit(main())
