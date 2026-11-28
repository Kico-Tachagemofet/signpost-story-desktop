"""Unpublished Stormwreck map candidates; no formal pack or save writes.

All mechanical shapes consume the approved combat_rules and combat_space packages.
The only writable output root for this stage is this directory.
"""
from pathlib import Path

ROOT=Path(__file__).resolve().parent
REPO=ROOT.parents[3]
AUTHOR=REPO/'authoring'/'stormwreck'/'combat_v1'
APPROVED_RULES='sha256:7687cc1cec85c19b337dec38af10e027263008a7723825fcb9e30d958906ddfa'
# C5 candidate consumption pin; independent commander verdict is recorded in
# evidence/c5-ship-handoff.md before runtime publication by its separate owner.
APPROVED_SPACE='sha256:107f20a409a9ac04c7f6d70d4da88180d398800880573f0869fcaa47e7bab6f1'
MAP_IDS=('compass_rose','seagrow','observatory','dragons_rest')
