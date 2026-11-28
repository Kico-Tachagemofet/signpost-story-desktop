"""One installed real Fire Bolt preview for frontend binding; isolated memory only."""
from pathlib import Path
import json
import sys
REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))
from service.combat_runtime import bridge, fixtures as f
from service.combat_runtime.installation import load_installation
from service.combat_rules.bp_b.examples import profile
from service.combat_rules.validator import fingerprint

PIN = "sha256:df98e9f602048456a04d49307c3747f9290c3230093587adb8cd0b5b48a122ee"
pack = load_installation(REPO / "service/combat_runtime/data/packs/1.1.0" / PIN[7:], expected_content_fingerprint=PIN)
spell = f.spell_id(pack, "火焰箭")
state = f.combat(pack, profiles=[profile(("Wizard", 1, "Abjuration"), actor_id="hero", known_spells=[spell]),
                               profile(("Fighter", 1, "Champion"), actor_id="foe")])
before = fingerprint(state)
command = {"action": "cast", "spell_name": "火焰箭", "actor_id": "hero", "target_id": "foe"}
preview, feedback = bridge.preview_with_feedback(state, pack, command, "c7-ui-real-fire-bolt", "hero")
assert preview["legal"] and feedback["line"]["purpose"] == "spell_aim"
assert fingerprint(state) == before
output = {"runtime_pin": PIN, "view": bridge.view(state, "hero", pack), "command": command,
          "request_id": "c7-ui-real-fire-bolt", "response": {"preview": preview, "preview_feedback": feedback},
          "state_unchanged": True, "external_model_calls": 0}
destination = REPO / "app/evidence/t057-c7-ui/real-entity-spell.json"
destination.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps({"legal": preview["legal"], "line": feedback["line"], "state_unchanged": True}, ensure_ascii=False))
