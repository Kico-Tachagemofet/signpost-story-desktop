# K3 isolated combat runtime

This package executes versioned actions over an engine-owned JSON state and returns a replacement plus ordered events. It never owns a save file, starts a live bridge or calls a model.

K3-B (2026-10-21) connects the same boundary to Host/HTTP: the runtime state is stored as `state["combat_runtime"]` and persisted through the host's normal `_commit` path, while games without that record keep the legacy engine. Service endpoints are `POST /combat/runtime/begin|preview|commit|end-turn|response|control` and `GET /combat/runtime/view`; `bridge.py` builds intents from closed client descriptors and never accepts client costs or rolls. A runnable service-level chain lives in `probes/runtime_chain_smoke.py`.

K3-B2 (2026-10-21) imports the live party's remaining slots/bardic/reaction into that ledger at combat start and writes the spend back once at engine-side combat settlement; short/long rest stays with the old engine. All 41 installed `equipment5e.json` weapons are executable from their source dice/type/properties: melee/finesse, offhand, versatile grip, reach, thrown, ammunition, loading and heavy rules, with `probes/weapons_coverage.py` covering every weapon plus a rejection case.

Implementation and measured entry points are being built in small reviewable batches. The explicit checklist and boundaries are in implementation-notes.md. Source libraries, budget primitives, spatial queries and shared DTOs are consumed from their independently approved versions.
