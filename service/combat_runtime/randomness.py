"""Existing engine random producers, with explicit deterministic test injection.

The executor records complete outcomes under stable fact IDs. A restored fact
returns its recorded value; this module never substitutes a new roll on recovery.
"""
import json
from pathlib import Path
import re
import subprocess
import sys

from .common import require


class EngineRandom:
    def die(self, sides):
        import dice
        return dice.roll("1d" + str(sides))["rolls"][0]

    def cup(self):
        script = Path(__file__).absolute().parents[2] / "symbols/jiaobei.py"
        cp = subprocess.run([sys.executable, "-B", str(script), "--json"], capture_output=True, text=True, encoding="utf-8")
        require(cp.returncode == 0, "RANDOM_PRODUCER_FAILED", "Existing cup producer failed; no invented fallback cup")
        code = json.loads(cp.stdout)["draws"][0]["code"]
        require(code in ("HOLY_CUP", "LAUGHING_CUP", "YIN_CUP"), "RANDOM_PRODUCER_FAILED", "Invalid cup producer output")
        return code


class FixedRandom:
    """Explicit isolated-test input. Never selected by installation or requests."""
    def __init__(self, faces=(), cups=()):
        self.faces, self.cups, self.calls = list(faces), list(cups), []

    def die(self, sides):
        require(bool(self.faces), "TEST_RANDOM_EXHAUSTED", "Supply all expected isolated die faces")
        face = self.faces.pop(0)
        require(type(face) is int and 1 <= face <= sides, "TEST_RANDOM_FACE", "Isolated die face is outside its sides")
        self.calls.append(("die", sides, face))
        return face

    def cup(self):
        require(bool(self.cups), "TEST_RANDOM_EXHAUSTED", "Supply an explicit isolated cup result")
        code = self.cups.pop(0)
        require(code in ("HOLY_CUP", "LAUGHING_CUP", "YIN_CUP"), "TEST_RANDOM_FACE", "Unknown cup result")
        self.calls.append(("cup", code))
        return code


def dice_spec(notation):
    m = re.fullmatch(r"(\d*)[dD](\d+)([+-]\d+)?", notation.replace(" ", ""))
    require(m is not None, "DICE_RECIPE", "Only pinned bounded dice notation is executable")
    count, sides, mod = int(m[1] or "1"), int(m[2]), int(m[3] or "0")
    require(1 <= count <= 100 and 1 <= sides <= 1000, "DICE_RECIPE", "Dice recipe exceeds engine bounds")
    return count, sides, mod


def outcome(provider, request):
    method = request["method"]
    if method == "d20":
        selection = request.get("selection", "single")
        faces = [provider.die(20) for _ in range(1 if selection == "single" else 2)]
        selected = max(faces) if selection == "higher" else min(faces)
        return {"method": method, "faces": faces, "selection": selection, "kept_index": faces.index(selected),
                "modifier": request["modifier"], "total": selected + request["modifier"]}
    if method == "dice":
        groups = []
        for notation in request["notations"]:
            count, sides, mod = dice_spec(notation)
            # The installed source has a flat "1" for unarmed/blowgun damage.
            # RollOutcome has no one-sided die, so carry that fixed 1 as one
            # deterministic face on the minimum legal die (d2) and never ask
            # the external producer.  The recorded total stays exactly 1.
            if sides == 1:
                groups.append({"sides": 2, "faces": [1] * count, "modifier": mod})
            else:
                groups.append({"sides": sides, "faces": [provider.die(sides) for _ in range(count)], "modifier": mod})
        return {"method": method, "groups": groups, "total": sum(sum(g["faces"]) + g["modifier"] for g in groups)}
    if method == "jiaobei":
        code = provider.cup()
        scale = {"HOLY_CUP": {"numerator": 1, "denominator": 1}, "LAUGHING_CUP": {"numerator": 1, "denominator": 2},
                 "YIN_CUP": {"numerator": 0, "denominator": 1}}[code]
        return {"method": method, "code": code, "purpose": request["purpose"], "success": code != "YIN_CUP",
                "damage_scale": scale if request["purpose"] == "attack_hit" else None}
    require(method == "deterministic", "RANDOM_METHOD", "Unknown roll method")
    return {"method": method, "value": request["value"], "rule_ref": request["rule_ref"]}
