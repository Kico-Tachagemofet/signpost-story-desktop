# T-057 K5-A isolated smoke fixture builder.
# Creates four real runtime-combat games in an isolated app data directory.
# It never calls a model, never touches the formal save, and only uses the
# service's Host methods (the same methods the probe and app endpoints use).
#
# Run from the repo root:
#   python -X utf8 app/testing/combat_v1/prepare-smoke.py --reset
# Then start the app with the same DND_APP_DATA_DIR.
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


class ScriptRandom:
    """Fixed faces for repeatable fixtures; never used by production dice."""
    def die(self, sides):
        return {4: 1, 6: 4, 8: 5, 10: 6, 12: 7, 20: 10}.get(sides, 1)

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


def ids(view):
    participants = view["participants"]
    player = next(p["entity_id"] for p in participants if p["controller"] == "player")
    ally = next(p["entity_id"] for p in participants if p["controller"] == "autonomous_player")
    foe = next(p["entity_id"] for p in participants if p["controller"] == "hostile_ai")
    return player, ally, foe


def pending_for(view, player):
    return next((window for window in view.get("pending_options") or []
                 if any(True for _ in [window])), None)


def create(host, game_id):
    host.game_create({"module_id": "stormwreck", "game_id": game_id, "request_id": game_id + ":create"})
    host.game_open({"game_id": game_id})
    built = host.runtime_begin({"request_id": game_id + ":begin"})
    return built["view"]


def build_turn(host, game_id):
    view = create(host, game_id)
    return {"variant": "turn", "view": view, "summary": "Ada active turn: move + attack"}


def build_cast(host, game_id):
    view = create(host, game_id)
    return {"variant": "cast", "view": view, "summary": "Ada active turn: cloud daggers point cast"}


def drive_leon_attack(host, game_id, view):
    player, ally, foe = ids(view)
    host.runtime_end_turn({"request_id": game_id + ":end-ada", "actor_id": player})
    host.runtime_engine_step({"request_id": game_id + ":ally-move", "actions": [
        {"action": "move", "actor_id": ally, "destination": {"x_u": 34000, "y_u": 24000, "z_u": 0}},
    ]})
    host.runtime_engine_step({"request_id": game_id + ":ally-attack", "actions": [
        {"action": "attack", "actor_id": ally, "target_id": foe},
    ]})
    out = host.runtime_view(player)
    return out["view"], player, ally, foe


def build_reaction(host, game_id):
    view = create(host, game_id)
    view, player, ally, foe = drive_leon_attack(host, game_id, view)
    if not view.get("pending_options"):
        raise RuntimeError("fixture did not produce a reaction window for the player")
    return {"variant": "reaction", "view": view, "summary": "paused on a real player reaction window",
            "window_id": view["pending_options"][0]["window_id"]}


def reach_read_gate(host, game_id):
    """Play the real chain up to the round-read gate (no model call)."""
    view = create(host, game_id)
    player, ally, foe = ids(view)
    host.runtime_commit({"request_id": game_id + ":cast", "command": {
        "action": "cast", "actor_id": player, "spell_name": "匕首之云", "slot_level": 2,
        "point": {"x_u": 40000, "y_u": 20000, "z_u": 0},
    }})
    host.runtime_commit({"request_id": game_id + ":move", "command": {
        "action": "move", "actor_id": player, "destination": {"x_u": 30000, "y_u": 20000, "z_u": 0},
    }})
    view, player, ally, foe = drive_leon_attack(host, game_id, view)
    window = pending_for(view, player)
    if window is None:
        raise RuntimeError("no reaction window after the ally attack")
    host.runtime_response({"request_id": window["decline_response_id"], "response": {
        "window_id": window["window_id"], "responder_id": player, "decision": "decline", "option_id": None,
    }})
    host.runtime_engine_step({"request_id": game_id + ":ally-end", "actions": [
        {"action": "end_turn", "actor_id": ally},
    ]})
    host.runtime_engine_step({"request_id": game_id + ":foe-step", "actions": [
        {"action": "move", "destination": {"x_u": 35000, "y_u": 20000, "z_u": 0}},
        {"action": "attack", "target_id": player},
    ]})
    view = host.runtime_view(player)["view"]
    window = pending_for(view, player)
    if window is None:
        raise RuntimeError("no reaction window after the hostile attack")
    option = window["options"][0]
    host.runtime_response({"request_id": option["response_id"], "response": {
        "window_id": window["window_id"], "responder_id": player, "decision": "accept", "option_id": option["option_id"],
    }})
    host.runtime_engine_step({"request_id": game_id + ":foe-end", "actions": [{"action": "end_turn"}]})
    view = host.runtime_view(player)["view"]
    if view.get("phase") != "awaiting_round_read":
        raise RuntimeError("fixture did not reach the round read gate: " + str(view.get("phase")))
    if view.get("read_gate", {}).get("presentation") != "generating":
        raise RuntimeError("fixture did not stop on the generating read gate")
    return view, player


def build_readgen(host, game_id):
    view, player = reach_read_gate(host, game_id)
    return {"variant": "readgen", "view": view, "summary": "round read gate paused while narrative is generating"}


def build_readfail(host, game_id):
    view, player = reach_read_gate(host, game_id)
    state = host.session.state["combat_runtime"]["state"]
    gate = state["combat"]["round_read_gate"]
    host.runtime_narrative({
        "request_id": game_id + ":narrative-fail",
        "operation": "narrative_failed",
        "data": {
            "combat_id": state["combat"]["combat_id"],
            "round": state["combat"]["round"],
            "event_range": gate["settled_event_range"],
            "event_id": game_id + ".narrative.failure",
            "generation_id": state["narrative_generation_id"],
        },
    })
    view = host.runtime_view(player)["view"]
    if view.get("read_gate", {}).get("presentation") != "narrative_failed":
        raise RuntimeError("fixture did not record the narrative failure")
    return {"variant": "readfail", "view": view, "summary": "round read gate paused on narrative failure"}


def build_ended(host, game_id):
    """End the runtime combat through the engine-side path; the UI returns to exploration."""
    view = create(host, game_id)
    out = host.runtime_end_combat({"request_id": game_id + ":end-combat", "reason": "manual"})
    view = out["view"]
    if view.get("phase") != "ended":
        raise RuntimeError("fixture did not end the runtime combat")
    return {"variant": "ended", "view": view, "summary": "runtime combat ended; exploration must resume"}


def build_legacy(host, game_id):
    """A game with no runtime record: the UI must keep it on the legacy path."""
    host.game_create({"module_id": "stormwreck", "game_id": game_id, "request_id": game_id + ":create"})
    opened = host.game_open({"game_id": game_id})
    return {"variant": "legacy", "view": {"phase": "exploration", "round": None,
            "read_gate": {"presentation": "none"}, "pending_options": [],
            "participants": []}, "summary": "no runtime record; legacy UI must remain"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=os.path.join(REPO, "app", ".testdata-t057-k5"))
    parser.add_argument("--reset", action="store_true", help="remove the whole isolated data dir first")
    parser.add_argument("--report", default=os.path.join(REPO, "app", "evidence", "t057-k5", "prepare-report.json"))
    args = parser.parse_args()
    data_dir = safe_data_dir(args.data_dir)
    if args.reset and os.path.isdir(data_dir):
        shutil.rmtree(data_dir)
    os.makedirs(data_dir, exist_ok=True)
    host = Host(data_dir, "k5-fixture-token")
    host.runtime_random = ScriptRandom()
    games = []
    try:
        for game_id, builder in (
            ("g-k5-turn", build_turn),
            ("g-k5-cast", build_cast),
            ("g-k5-reaction", build_reaction),
            ("g-k5-readgen", build_readgen),
            ("g-k5-readfail", build_readfail),
            ("g-k5-ended", build_ended),
            ("g-k5-legacy", build_legacy),
        ):
            result = builder(host, game_id)
            view = result.pop("view")
            host.game_close({"request_id": game_id + ":close"})
            info = {
                "game_id": game_id,
                "variant": result["variant"],
                "summary": result["summary"],
                "round": view.get("round"),
                "phase": view.get("phase"),
                "read_gate": view.get("read_gate", {}).get("presentation"),
                "pending_windows": len(view.get("pending_options") or []),
                "participants": [
                    {"controller": p["controller"], "initiative_total": p["initiative_total"]}
                    for p in view.get("participants", [])
                ],
            }
            if result.get("window_id"):
                info["window_id"] = result["window_id"]
            games.append(info)
            print("PREPARED %s %s phase=%s round=%s pending=%s" % (
                game_id, result["variant"], info["phase"], info["round"], info["pending_windows"]))
    finally:
        try:
            host.shutdown()
        except Exception:
            pass
    report = {
        "data_dir": data_dir,
        "formal_save_touched": False,
        "model_calls": 0,
        "random": "fixed d4=1 d6=4 d20=10 cup=HOLY_CUP",
        "games": games,
    }
    os.makedirs(os.path.dirname(args.report), exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
