# BP-B pure rules, content and budgets

The historical approved BP-A1.1/1dad and BP-Bf91e/4d2b are preserved in the independently runnable `evidence/approved_1_1_0_f91e` snapshot. This is the authorized1.2 cost-span migration candidate, not a transfer of that approval. Runtime/rule/actor resource behavior is retained; the new loader/content pin must pass independent review.

## Entry and discovery

Run from the repository root. No server, model, save or old engine is imported.

```text
python -B -m service.combat_rules.bp_b --help
python -B -m service.combat_rules.bp_b build-pack
python -B -m service.combat_rules.bp_b catalogue --write
python -B -m service.combat_rules.bp_b check --pack <returned-directory> --content-pin <external-sha256>
python -B -m service.combat_rules.bp_b inspect --pack <directory> --content-pin <sha256>
python -B -m service.combat_rules.bp_b coverage --pack <directory> --content-pin <sha256> --write
python -B -m service.combat_rules.bp_b review --pack <directory> --content-pin <sha256> --write
python -B -m service.combat_rules.bp_b selftest
```

`build-pack` is development packaging, never automatic new-game selection or independent approval. The selected/saved content pin must be supplied to `load_pack`. A wrong pin, missing artifact, changed code/data bytes, future version, malformed definition or unapproved extension fails closed. Existing content directories are never overwritten. The high-level BP-A demo pin is never a real pack default.

## Consumer API

`loader.load_pack(directory, expected_content_fingerprint=...)` physically verifies the approved BP-A baseline, all actual definition/policy/rule-data bytes, ten byte-for-byte source snapshots, whitelist interpreter and actual local implementations. The returned `LoadedPack` exposes copies of definitions, installation, pin and rule tables. A spell prose/dice change changes the content pin even when that spell has no resolver. Paths are fixed allowlisted filenames; JSON cannot choose code/imports or expressions. Windows containment rejects symlinks, junctions and reparse ancestors.

Definitions on disk omit only their top `rules` backlink, preventing a self-hash cycle; loader injects the final pin and checks each normalized body against the manifest. Pin-neutral local DTO validation is only an O(N²) avoidance: actual body/version/backlink and effect bindings are checked separately against the already-validated manifest.

`resources.create_actor(profile, pack, scope=..., combat_id=..., turn_token=...)` initializes a **new actor**, not a new encounter for an existing actor. Closed profile fields are in `schema.PROFILE`; subclasses use exact source labels (`Open Hand` includes a space). Root-race base speed, supported class budget features and explicit Haste are derived. Other race/subrace/feat effects remain in the source coverage ledger for K4/K3; `derivation_scope` makes this limitation explicit. K3 must not claim all passive effects were applied.

`start_turn` takes an authoritative hook ID/token/round and refreshes only personal turn grants. Same-token retry returns the current projection without refilling. `end_turn` spends the remaining expiring turn grants and retains reaction/class/slot/item pools. `enter_combat` permits round1 for a new combat identity while preserving persistent pools. `refresh_rest` needs a distinct rest request and refreshes only the appropriate pools; short-rest pools also refresh on long rest. Ordinary and pact slots, Cleric and Paladin channel divinity remain separate resources. Barbarian20 has an explicit unlimited marker, never capacity99. Thief+legacy uses one `thief.fast_hands` source.

Any new personal-turn refresh rejects `PENDING_ROOT` while this actor has a pending budget, including a reaction before the first turn, after the ended turn or before an authorized extra turn. A same-active-token/same-hook read-only replay remains unchanged even while pending. Settle the reaction first; then normal first/next/extra-turn refresh may proceed.

For supported full/half multiclass Spellcasting, add all fractional caster levels before a single floor, using integer half-level units. Paladin3+Ranger3 therefore has ESL3 and slots `{1:4,2:2}`. One Spellcasting class retains its native table even alongside Pact Magic; Warlock levels/pact slots remain independent. Adopted source: [BG3 Spells fixed revision433193, Spellcasting](https://bg3.wiki/w/index.php?title=Spells&oldid=433193#Spellcasting). No unsupported one-third subclass is inferred.

`authorize_thief_reflexes` takes trusted K3 combat-start, surprise and initiative facts. It qualifies the selected Thief17 source occurrence, one completed normal first-round turn and one extra use per combat. `start_turn(... extra_turn_authorization=...)` consumes it once, with a fresh token. Its scheduling result is normal initiative minus10; K3 owns actually inserting that turn. Default same-round restart still fails. This is an explicit 5e high-level extension.

`select_actor(combat_state, ..., selection_authority=...)` only changes selection; autonomous seats require engine authority. It never calls `start_turn`. All current participant budgets/tokens/hooks remain unchanged.

`budget.make_intent` only packages explicit choices. `make_context` accepts K3's **trusted current** actor/scene/BQ facts at one revision; it does not authenticate client dictionaries. For navigation, supply the original SceneQuery, original full intent and authoritative origin in `path_request`; for explicit BQ Jump use `{type: selected_jump, intent: original_intent, origin: trusted_origin, navigation_query: null}`. Target is `path` with `waypoints=[]`. Path identity/endpoints/selection are checked by the approved cost interpreter. An empty same-Position path is a zero-cost/no-record no-op; a zero-distance surface seam is still a state-changing path. Jump arc segments cost0 by distance, and the Jump definition pays fixed10000 movement units+1 bonus at cost_commit, retain_paid. Walk before/after Jump is a separate action.

`prepare_budget` / `preview_budget` recompute the actual shared `BudgetQuote`. Inputs never change. The result distinguishes `budget_feasible` from `can_execute_whole_action`; no missing resolver becomes legal. Only main/bonus Dash and Action Surge have implemented full pure-budget effects. The same guards reject autonomous actors with no budget. Cup attack variants replace only the declared attack check; no d20 override or invented buff-to-cup conversion exists.

`available_actions(pack, projection, selections)` is a bounded K5 projection from exact selected intents/contexts. Missing resolver/choice/resource entries stay disabled. It accepts no fake resolver registry. This pack's loader intentionally supports only the actual built-in budget resolvers; future K3/K4 effect deployments require a new real implementation registry/loader version, physical manifest and explicit new content selection, not silently changing definition_version or adding a string to an availability list.

## Payment, nested reactions and recovery

`commit_budget` is a **K3 internal budget-stage primitive**, not permission to execute missing mechanics. It returns replacement engine-owned JSON, ordered debit instructions and a request record, never an ActionReceipt, dice result or HP/scene patch. K3 checks actual resolver/capability/spatial/condition legality first and persists this returned projection with its events in the same Host transaction. These projections are versioned subobjects of the same authority; no second save/resource authority exists here.

Supported stages are cost_commit, movement_boundary, effect_apply, finalize. Initial costs pay first. Movement is cumulative, bounded and monotone; success pays the whole quoted route, interruption pays its actual prefix. Fixed Jump pays its entire fixed fee before traversal and never proportionally refunds. This pack has retain-paid policies only. Countered/interrupted actions retain those costs. BPA's typed refund policy/event checks remain available for future legitimate refund definitions; this pack does not invent them.

Every record stores the exact original intent, trusted context, historical cost basis, quote, paid amounts and phase. Historical basis is replay evidence, not current resource state. `resume_budget(pack, serialized_projection, request_id, ...)` recomputes that original quote and advances without a new search/die roll. Completed replay has zero new debits. K3 still owns actual crash persistence, RNG facts, the pending root/window stack and PathCursor/boundary state. No restart claim is made from these pure tests.

For a same-actor nested reaction, K3 passes `nested_reaction={parent_request_id, window, response, continuation_stack}` to the child's first `commit_budget`. The accepted closed window must offer the exact child intent/quote, independent response request, same root, responder and descendant frame. K3 must already have validated its authoritative BP-A receipt/window/events bundle. BP-B recomputes the child cost and only its own successful debit advances ancestor checkpoints, recording a child payment chain. Unbound insertions, foreign/cyclic frames, repeated windows, changed budgets and pending child resumes are rejected. The parent resumes its original quote; child slots/reaction cannot fill parent paid amounts. External self-signed dictionaries/hashes are not authorization.

`execution_binding={root_action_id, action_id, frame_id}` lets K3 bind its allocated IDs before first payment; otherwise isolated deterministic synthetic IDs are used. Callers must preserve those IDs and use the original request on retries.

## Sole coverage catalogue and K4 join

`data/bp_b/catalogue/source-occurrences-v1.json` is the sole source inventory. ID is `occ.` plus all64 SHA256 hex of canonical `{source_id: repo-relative logical filename, pointer: exact RFC6901}`. File digest and value digest are separate freshness checks; name/content equality never deduplicates different pointers. Array indices preserve repeated level/source occurrences. `class_level_matrix` is coverage of **all subclass branches**, not selected-character grants. Actual budget derivation uses the selected profile subclass only.

Legacy decimal prices/coordinates use Decimal, sorted UTF8 JSON plain normalized numbers, stripped decimal trailing zeroes and negative0. Contract DTOs remain integer-only. K4 must call `read_source`/`value_fingerprint`/`resolve_pointer`/`match_recipe` rather than inventing another hash or catalogue. Recipe key is source_path+pointer+value_fingerprint; stale values reject. `data-issues-v1.json` preserves the gear header, untyped spells, Bard rest conflict, rage sentinel, namespace collision and Fighter stale text.

`coverage-v1.json` is the only support ledger. Every occurrence has family grouping (provisional until K4), target/rule/cost dependencies, four support axes, actual evidence and next owner. Unknown recipes are explicit; empty effect evidence never means verified. Basic matrix and spell ActionDefinitions are separate from source inventory status. K3 effects/transaction, K4 source/map adapters, K5 full UI/live, K6 approved adjudication and K7 AI remain distinct work.

## Versions, migration and stage acceptance

Rule/definition/general interpreter semantics1.0.0, normal variant; contract/spatial1.2.0, cost interpreter/BP-B package1.1.0. Exact saved content pin is mandatory; an old pin cannot use changed runtime files or silently read new root libraries. Unsupported restoration returns a reason and requires an archived matching implementation or explicit migration. Production old saves remain on the old engine; a branch upgrade/migration is later K3 work. The independently recoverable BP-A1.0 and1.1 snapshots remain untouched.

For1.2 movement consumers, pass the actual original `path_cursor=` to `commit_budget` / `resume_budget`. The shared `path_costs.cursor_cost` verifies the original path including cost_spans and recomputes its exact cumulative reached cost; supplied movement_spent_u must match. Supplied cursors are checked before terminal/no-op returns. The same ledger's request record retains that supplied cursor as replay evidence; a completed cursor-bound request must replay its exact original cursor, including zero-cost distance/boundaries. This evidence is not a second spatial/save authority. Existing amount-only calls remain the explicitly trusted accounting interface, not proof of geometry/progress; no-cursor compatibility replays retain their behavior. K3/BQ must use the cursor-bound path for actual navigation.

Pending cursor evidence is monotonic in original `(segment_index, offset_u)`, cumulative distance and the ordered prefix of consumed boundary IDs. Equal price is not equal position: zero-rate forward movement and zero-length surface seams still advance that evidence. A backward cursor or removed boundary rejects `PATH_CURSOR_REGRESSION` before returning any replacement state. Once a request has a cursor, omitting it only retains its saved position/payment; a different explicit amount rejects `PATH_CURSOR_REQUIRED`. This permits read-only retries or interruption at the saved checkpoint, never erasing the cursor or inferring completion from a fully paid zero-cost tail. Legacy requests which never supplied a cursor retain the trusted amount-only interface; a first validated cursor binds their subsequent continuations.

The manifest now physically pins `combat.path_costs` in addition to `combat.cost_interpreter`; quote computation checks both exact running implementation dependencies. One20ft connection can contain1/2/1 rate spans and retain a single authorization, with prefix5ft=5ft/full26ft. Repeated same cursor pays0; prefix5→10ft pays8ft more. A clipped remainder is a derived view, never a new executable path or new quote.

The open source libraries retain class levels1..20. Levels13..20, including Fighter20/Thief17, are explicitly 5e extensions beyond native BG3's level cap; this is not a claim that every high-level effect is already implemented.

The readable report is `evidence/bp_b/coverage.md`, backed by matrix-results/scenario-cards and raw validation output. Ada's stage checklist is in that report: coverage counts, move/attack/bonus/move balances, two bonuses/three main sources, fixed Jump, Cutting Words ordering and clearly separated pure serialization versus unverified live recovery. No app entry, deployment or live gate is claimed.
