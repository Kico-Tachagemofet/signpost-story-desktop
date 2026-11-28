"""T-057 K3-B4 isolated one-game fixture.

Creates exactly one runtime combat game in an isolated app data directory and
closes it. The Electron smoke then drives that same game from Ada's turn to
victory without switching games or calling test-only advance helpers.
"""
import argparse
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from service.host import Host  # noqa: E402

GAME_ID = "g-k3b4-advance"


class ScriptRandom:
    def die(self, sides):
        return {4: 1, 6: 4, 8: 8, 20: 20}.get(sides, 1)

    def cup(self):
        return "HOLY_CUP"


def safe_data_dir(value):
    path = os.path.abspath(value)
    app_root = os.path.join(REPO, "app")
    if not path.startswith(app_root + os.sep):
        raise SystemExit("refusing a data directory outside app/")
    if not os.path.basename(path).startswith(".testdata"):
        raise SystemExit("refusing a data directory whose name does not start with .testdata")
    return path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=os.path.join(REPO, "app", ".testdata-t057-k3b4"))
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--report", default=os.path.join(REPO, "app", "evidence", "t057-k5", "advance-prepare-report.json"))
    args = parser.parse_args()
    data_dir = safe_data_dir(args.data_dir)
    if args.reset and os.path.isdir(data_dir):
        shutil.rmtree(data_dir)
    os.makedirs(data_dir, exist_ok=True)
    host = Host(data_dir, "k3b4-fixture-token")
    host.runtime_random = ScriptRandom()
    try:
        host.game_create({"module_id": "stormwreck", "game_id": GAME_ID, "request_id": GAME_ID + ":create"})
        host.game_open({"game_id": GAME_ID})
        built = host.runtime_begin({"request_id": GAME_ID + ":begin"})
        view = built["view"]
        status = {
            "game_id": GAME_ID,
            "phase": view["phase"],
            "round": view["round"],
            "selected_actor_id": view["selected_actor_id"],
            "observer_id": view["observer_id"],
            "participants": [{k: p[k] for k in ("entity_id", "controller", "name", "hp", "max_hp", "ac")}
                             for p in view["participants"]],
        }
        host.game_close({"request_id": GAME_ID + ":close"})
    finally:
        try:
            host.shutdown()
        except Exception:
            pass
    report = {"data_dir": data_dir, "formal_save_touched": False, "model_calls": 0,
              "random": "fixed d4=1 d6=4 d8=8 d20=20 cup=HOLY_CUP", "game": status}
    os.makedirs(os.path.dirname(args.report), exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
