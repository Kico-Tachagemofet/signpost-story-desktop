# BP-A shared contract 1.2.0

Status: candidate for independent review. This is an isolated contract, not a playable combat engine.

## Authority and module ownership

The sole state authority remains the existing `engine_state` under Host, currently outer
schema 7. These DTOs are versioned subobjects of that same authority. This package neither
loads nor writes a save. Its `EventTransaction` is a commit proposal/binding, not a second
event log, database, or independently persisted store. Contract 2 event envelopes and
Contract 5 Host sequencing remain unchanged; K3 must wrap the closed `CombatEvent` payload
with the existing envelope and commit the bound subobjects and events atomically.

| Owner | Produces / owns | Consumes |
|---|---|---|
| BP-A | Serialized schemas, strict validator, contract/demo metadata, content identity protocol | Frozen combat design v1 |
| BP-B | Definitions, grants, budget derivation, availability | ActionDefinition, Intent, Preview, TurnBudget |
| BQ | Geometry compilation and the five spatial queries | SceneState, SceneQuery/Result, NavigationPath |
| K3 | Executor, CAS, pending root, ledger, effect/damage pipeline, persisted recovery | Receipt, ReactionWindow/Response, EffectLifetime, EventTransaction |
| K4 | Content-family effect adapters and map authoring | Definitions, lifetimes, BQ spatial contracts |
| K5 | Player interface and observer projections | Preview and observer QueryResult; never raw SceneState/Receipt |
| K6 | Autonomous intent, tactical requests and free input | Same Intent, Preview and executor contracts |
| K7 | Combat lifecycle and round narrative | Same contracts, read gate, clock and event families |
| Host | Sole persistence, lock and envelope sequencing | K3 commit proposal; remains schema 7 until separately changed |

## Version and content pinning

Every document carries `kind` and exact `contract_version=1.2.0`. Rules-bearing documents
carry the full `RulesPin`: ruleset ID, semantic version, normal variant, canonical content
SHA-256, interpreter version and spatial contract version. BP-A supports the normal
BG3-style variant only. Honour is a future separately versioned ruleset, never a toggle
that silently changes a pinned game. Unknown and future versions fail closed.

Versions are independent: contract1.2.0 and spatial DTO1.2.0; ruleset, definition and
general interpreter semantics remain1.0.0. The bounded cost interpreter and BP-B package
advance to1.1.0 to pin their exact new path-cost dependency. This minor wire change adds
explicit rational segment-cost spans. Coordinates, precision, geometry mathematics,
connection authorization, Jump fixed payment and zero-seam identities are unchanged.

The historically approved 1.0.0 baseline is
`sha256:3590a642b3d42952914d7807f13c1535db71be0d4ac69c790ffe78d9f2b65863`.
Its exact 18 files and original lock remain independently runnable under
`evidence/approved_1_0_0/service/combat_rules/`; `snapshot.json` names its approval record.
The old schema also remains byte-for-byte at `contracts/v1/schema.json`; new runtime uses
`contracts/v1_2/schema.json`. The1.0 snapshot passed its own check and49 tests. Separately,
approved1.1/1dad23 files plus BP-Bf91e36 files/4d2b full pack and ten original libraries are
preserved under `evidence/approved_1_1_0_f91e`, with an independently verified74-file
manifest and ZIP. Its own check,101 shared tests and47 BP-B tests passed before any1.2 edit.
The old `contracts/v1_1/schema.json` remains unchanged. Neither historical approval approves1.2.
Current APIs reject old DTO versions rather
than editing saved intents/receipts; K3 must select the retained exact adapter for them.

Canonical JSON uses UTF-8, lexicographically sorted keys, no spaces, no NaN/Infinity,
and no floats. Hashes include a `sha256:` prefix. The fingerprint returned by
`rules_pin()` hashes `data/ruleset-v1.json` and is **contract/demo metadata only**. It
does not pin the future mechanical definitions and cannot be a formal new-game default.
A path fingerprint hashes its complete object except the
`path_fingerprint` field. An intent/response fingerprint hashes the complete corresponding
request, including its version, scope, revision and ID. Duplicate JSON keys are errors.

`baseline.lock.json` pins the **explicit BP-A domain**: exact runtime/specification/core-rule
and test files listed by `baseline.EXACT`, and all files under `contracts/` and
`fixtures/bp_a/`. `fingerprint` checks changed/missing files and new files within those
frozen domains. BP-B adds `budgets.py`, `data/bp_b/`, separate tests/reports or other
nonfrozen files without invalidating BQ. It may not edit a frozen file. Evidence and
implementation notes are excluded to avoid a self-referential review log. The baseline
fingerprint is not an authentication signature.
Consumers pin the approved baseline separately and pass it to
`verify_baseline(expected_fingerprint=approved)` (or CLI `fingerprint --expected-baseline`);
a self-consistent but differently resealed package then fails `BASELINE_APPROVAL_MISMATCH`.

Legacy schema-7 saves without these subobjects continue through their existing engine /
spatial adapters; this package does not migrate or reinterpret them. A new-format save
must find an exact matching rules/interpreter/spatial adapter before continuing. Retain
old adapter versions with old games; read-only replay is not a substitute for continuation.
`require_compatible_pin` checks exact identity against an explicitly supplied installed
pin and refuses a newer substitute. No runtime adapter is installed by BP-A itself.

### Full mechanical content and installed context

`ContentManifest` is an immutable content artifact, not another game-state authority.
It pins the approved metadata fingerprint, every definition ID/version/body digest,
effect-resolver identities/versions/implementation digests, and rule-data/interpreter
dependencies. Its `content_fingerprint` hashes the whole manifest except that field.
Definition body digests use `definition_content_fingerprint`: the complete closed
ActionDefinition except its `rules` pack back-reference, which avoids a hash cycle.
Changing costs, targets, checks, effects, prerequisites, status or any other body field
changes the digest. Changing a referenced implementation/data artifact changes the full
manifest fingerprint even when definition IDs and semantic versions stay the same.

`ContentInstallation` closes the installed context: immutable `base`, immutable `active`
manifest and optional authoritative extension-approval event. The base case has identical
base/active manifests and no approval. Production callers obtain this from the trusted
BP-B/K3 registry, call `require_mechanical_content(installation)`, derive the full RulesPin
from `pin_from_content_manifest(installation['active'])`, and explicitly pass
`installed_content=installation` to validate_document, validate_bundle, replay_decision
and validate_shared_selection. Without this context validators only accept the marked
fixture/demo identity; `require_mechanical_content(None)` fails. Merely supplying a
self-signed manifest is not proof its artifact files exist or that a player approved it.

BP-B owns the loader and immutable pack manifest at
`data/bp_b/packs/<version>/<64-hex-content-digest>/manifest.json` (directory omits the
`sha256:` prefix for Windows). Before installation it must read the actual normalized
definition bodies, resolver/interpreter/rule-data artifacts, compare every digest and
reject missing/replaced content. Validation with an installed context rejects a changed
definition body under the same ID/version/pin. BP-B additions do not alter BP-A's source
lock; they alter the full mechanical RulesPin's content fingerprint. New games pin that
full identity; old games retain the exact old pack and matching runtime/spatial adapters.
Updates cannot silently reinterpret a saved pin. This gate defines and tests the
protocol; it does not implement the BP-B loader or install a mechanical pack.

### Approved temporary adjudication without changing the base pack

Frozen design §8.3 remains expressible. K6 may propose a reviewed ActionDefinition that
composes only white-listed existing mechanical effects. A player-confirmed overlay is
another immutable ContentManifest: its extension names preserved base fingerprint,
game/branch/scene scope, approval event, added definition IDs and allowed effect IDs.
It must retain every base definition digest, effect registry and implementation dependency
unchanged. It cannot replace base definitions or introduce another resolver. The complete
overlay gets a different content fingerprint; base and previous overlay records remain
available under their original pins. A later overlay can roll up approved additions over
the same immutable base, retaining its separate approval and identity.

The ContentInstallation approval_event is a typed CombatEvent from the base's authority:
`content_extension_approved` binds exact base/extension fingerprints, added IDs, allowed
effects, `approved_by=player` and explicit request ID, in the same scope. The installer
must fetch and exact-match that already committed event from the trusted Host log, not
accept a client-invented event object as authorization. Added definitions are hashed and
checked against the whitelist; intents still cannot carry effects, numeric outcomes or
state patches. No installation is allowed across a pending root/read decision or by
silently re-pinning an in-flight action. K6/K3 implement review, installation and atomic
state routing at an approved boundary; this contract only represents and validates it.
Old receipt replay selects its own preserved ContentInstallation, not today's active pin.

Compatible schema additions still require a new version and consumer revalidation: v1
rejects unknown keys at every depth. Breaking meaning or removing a field requires a
major version and an explicit migration/old-runtime routing step. Never edit a sealed
baseline in place while BQ consumes it. A change request names changed DTOs, fixtures,
compatibility impact and every affected consumer; the commander approves a replacement.

## Intent, preview, receipt and replay

`ActionIntent` accepts selections only: actor, turn token, target IDs or world location,
weapon/item/slot, resource-source choice, sequencing and request identity. It cannot carry
HP, damage, rolled outcomes, balances, arbitrary effects, or state patches. Revisions and
identity are rechecked under K3's lock at execution; preview never reserves a resource.

`ActionPreview` is observer-only. It reports costs, legal targets, known risk, selected
area/path and missing choices against a pinned scene/revision/knowledge identity. All
three side-effect counters are exactly zero. A legal preview has no refusal reasons or
missing choices. An illegal preview has at least a reason or missing choice. A missing
resolver can be catalogued/defined but cannot produce an executable entry.
Selected entity IDs and selected object IDs in the original intent are checked against
that same observer's knowledge, and a legal preview must include those exact selections
in legal_target_ids or legal_object_ids. Rehashing a hidden-target intent cannot disguise
it behind other visible candidates. Legal point/area/path blind selection need not name
an entity; it only names public world coordinates and an already-known surface.

`ActionReceipt` is an **internal authority DTO**, not a public response serializer. It
contains the original intent, its fingerprint, paid costs, recorded roll references,
executed stages, event range and either pending continuation/windows or a final outcome.
K5 must project this through known-world rules; sending the complete receipt/path/trigger
list to a player is prohibited. Public replay projection is a later K3/K5 deliverable.

A recorded roll is not an ID placeholder. The same authoritative `CombatEvent` stores
the immutable typed engine result: d20 faces/selection/modifier/total, every damage-die
group and total, or the existing cup code/purpose/success/scaling. Its result fingerprint
is bound by `RollRef` and the containing transaction; reconstructing a pending action
reads that event instead of invoking RNG. K3 adapts the result once from the existing
`dice.roll` / dnd5e cup producer. It must not create a parallel random ledger. Contract-2
event envelopes wrap these payloads in the same Host log; BP-A does not change envelope
versions or persist events. Cup codes are the existing HOLY_CUP / LAUGHING_CUP / YIN_CUP.
Existing ability checks also retain their cup replacement (holy/laughing success, yin
failure); saving throws remain d20. A laughing attack's half-damage scaling is separate
from ability-check success and never adds a covering d20 or probability conversion.

`replay_decision` is a pure identity check, not a transaction manager. Same root request ID
and same payload return the recorded pending/completed receipt unchanged. Same ID with
different payload returns `conflict`. A different ID returns `new_request`; K3 must still
reject a new mechanical action while a pending root owns continuation. Responses use
their independent `response_id` and `ReactionResponseReceipt`; they never reuse the root
request ID as a reply ID. Replaying either type must not re-execute, reroll or repay.

Preflight refusal is represented by Preview/Reason, not an executed Receipt. A receipt
begins only after execution starts; costs have an explicit debit stage and interruption
policy. A countered or interrupted completed receipt keeps already-paid costs unless an
explicit refund rule applies. There is no catch-all error refund. Free actions may have
no cost, but still obey actor, timing, pending-root and read-gate constraints.

## Actual cost templates, binding and quotes

The existing fixed `Cost` shape and positive amount semantics are unchanged. Definitions
add `cost_templates` (empty for fixed-only definitions); fixed and templated cost IDs are
jointly unique. No template replaces or edits a fixed cost. `CostTemplate` permits only
fixed positive amounts or the following pinned interpreter rules. It contains no code,
arithmetic expression, caller-supplied computed amount or arbitrary resource lookup.

| rule_ref | Actual amount | Allowed resource selection |
|---|---|---|
| cost.fixed.v1 | Declared positive amount | fixed ResourceRef, actor resource, indexed explicitly selected grant |
| cost.path_movement.v1 | Immutable path.movement_cost_u, which differs from distance | movement fixed/actor/selected grant |
| cost.stand_half_speed.v1 | ceil(current movement_speed_u / 2), not half remaining movement | movement fixed/actor/selected grant |
| cost.selected_slot.v1 | One slot | exact selected resource and level in projected slot inventory |
| cost.selected_item.v1 | One item | exact selected owned instance, permitted definition and resource |
| cost.attack_sequence.v1 | One remaining attack | selected eligible AttackSequence, not another main action |

Selectors are closed alternatives. `actor` binds source_scope=actor and the exact intent
actor; `selected_grant.choice_index` indexes intent.choices.resource_grant_ids; selected
slot/item/sequence use their existing explicit choices. Resource namespaces, class/effect/
item instances and stacking keys remain distinct. Sequence bindings name both the quota
and its original main-action grant for provenance; their debit target is the quota. A
`cost_paid.grant_id` reference alone must never cause the main action to be paid again.
Multiple costs on one grant/quota are totalled before checking remaining balance.

`BudgetContext` is a closed, serializable **input projection**, not a new state authority.
It contains the exact personal TurnBudget, scene/knowledge identity, revision, optional
immutable path/profile, current speed and normalized slot/item bindings. BP-B derives it
from the same authoritative engine state. K3 supplies it from the locked revision or a
preserved authoritative pre-debit snapshot for recovery. Never obtain trusted context
from the action client's request body or trust a context merely because its hash matches.
Speed and inventory facts do not become authoritative by being copied into this DTO.

Every planned path also requires `path_request`, a closed original-request binding:
type=navigation or selected_jump, complete original ActionIntent, trusted full origin
Position, and nullable navigation_query. BP-B/K3 obtains origin and original selection
from the same authoritative projection; it must not infer origin from a caller's path.
The current intent equals that preserved original request. A navigation binding requires
its original SceneQuery: actor, origin/start, destination, waypoints, movement profile,
identity and path.input_fingerprint=fingerprint(query.input) agree. Nonempty paths start
at that origin and end at the original destination; original waypoints occur as ordered
segment vertices. An empty path requires original origin=destination as a full Position
and no waypoints. Re-signing cannot repurpose it for another actor, origin or itinerary.

A selected_jump binding has navigation_query=null and hashes its exact preserved intent
as path.input_fingerprint. Formal Jump uses target.type=path with waypoints=[]. BQ's real
plan_selected_jump output is consumed directly, not disguised as a SceneQuery result.
It is nonempty and binds that trusted origin and selected destination. These checks bind
original inputs; BQ proves trajectory/obstacle/landing geometry and K3 proves the trusted
projection actually came from the authoritative engine revision.

`BudgetQuote` binds complete original intent hash, definition body hash and version,
RulesPin, actor/token/revision, budget hash, exact scene identity, path hash (or null),
context hash and the running cost interpreter identity. Its ordered `CostBinding` list
names the original fixed cost/template fingerprint, actual resource/grant/quota, amount,
debit phase and interruption policy. `quote_fingerprint` hashes the whole quote except
itself; quote ID is deterministically derived before adding that final fingerprint.
These hashes establish identity, not correctness of arithmetic or source authority.

`costs.make_budget_quote(definition,intent,context,installed_content=...)` actually executes
the bounded whitelist and rejects missing/ambiguous/wrong sources, stale actor/token/
revision identities, missing path, invalid slot level/item instance/attack tags and
insufficient combined resources. It never rolls, debits, reserves or writes. The formal
ContentManifest must contain dependency `combat.cost_interpreter`, kind=interpreter,
version=1.0.0 and the SHA-256 of the actual running `costs.py` bytes; mismatch is refused.
BP-B's loader still must physically verify all pack artifacts, not self-sign a context.

`validate_document` validates local quote shape/hash only. Full `validate_bundle` needs
explicit `cost_contexts=[trusted_projection,...]`, the original intent and definition,
and actually reruns the pinned interpreter with those inputs. A BudgetContext included
inside the bundle does not opt itself into that trusted parameter. Missing context fails
`COST_CONTEXT_REQUIRED`; unsupported/missing interpreter or context cannot fall back to
nominal costs. Re-signing a forged amount/grant/phase/policy still fails recomputation.
This proves the calculation on the supplied authoritative projection, not where that
projection came from or geometric path correctness. Those remain K3 and BQ responsibilities.

Legal previews with templates require `budget_quote`; displayed `costs` must exactly
equal its positive actual bindings. Fixed-only previews with no quote retain strict
equality to definition.costs; if quoted, fixed costs are also recomputed unchanged.
Preview quote/path/intent/scene/revision must agree, and a supplied current CombatState
must contain the same personal budget. ActionIntent gets no quote reference, avoiding
an intent-to-quote hash cycle. Intent remains selections only.

ActionReceipt preserves the original quote (nullable for old fixed-only contracts), and
its paid root entries use the quoted grant, declared phase and matching executed-stage
event, bounded by quoted totals. Only original root request_id payments count; independent
child/reaction costs with the same ID cannot fill a missing root payment. Succeeded
receipts pay every binding's complete gross amount; fixed-only succeeded receipts also
pay every declared fixed cost. Initial cost_commit costs are full for every executed
receipt, including pending/countered/interrupted, and precede later root stages.
Fixed and quoted declarations share this exact payment/stage/order validation; omitting
an optional fixed-only quote does not waive initial payment or its sequence. Truly zero
cost actions can still succeed without a quote or payment. Other
reached non-movement debit stages pay in full. Pending/interrupted paths may retain only
their paid movement-boundary prefix; unreached later stages are not automatically due.
K3 still validates actual prefix movement and atomic debit against authoritative facts.

Refunds are separate from gross payment: retain_paid refuses them; refund_if_unapplied
requires explicit matching events and K3's applicable rule. Totals are isolated by
request/cost/grant; child refunds cannot substitute, and no refund exists without its
recorded original payment. K3 preserves the trusted original pre-debit projection with
the same Host history/snapshots and fetches it for recovery; it must not recompute an old
quote from today's already-spent budget or rerun pathfinding. Quote/context may be bound
as normal same-authority EventTransaction subobjects; no extra save/log is created.

ReactionOption adds nullable action_intent/budget_quote, both present together for
templated costs. This is the complete offered reaction selection, not another pending
root. It binds the offered responder and same root scope/rules; the accepting response
still has its independent response_id. Option costs show its real quote; response paid
costs bind that exact grant/phase. An open quoted option matches the current responder
budget when CombatState is supplied. Historical closed options retain their pre-debit
projection. Static options retain their former exact-cost behavior.

Ordinary same-Position navigation is segments=[], zero distance and cost. Its quote
retains a zero movement binding but displays costs=[]; payment_plan returns [] and no
payment event or mechanical Receipt/transaction is created. This is different from a
zero-length explicit surface seam: full Position changes even when xyz and movement
cost do not, so normal movement state/boundary events may still commit. A zero price
alone is never a general instruction to suppress state changes.

This batch changes ActionDefinition, Preview, Receipt, ReactionOption and transaction
binding alternatives; adds BudgetContext/BudgetQuote and CostTemplate/CostBinding helpers;
and extends validate_bundle with explicit trusted inputs. BP-B consumes the interpreter
and produces projections/quotes; BQ consumes the spatial fields below; K3 stores/rechecks
the quote and debits its exact target atomically; K5 displays actual bound costs. It does
not install the BP-B pack loader, derive class budgets or implement K3 transactions.

## Stages and reactions

Phases distinguish before/after attack roll, before/after save, before/after damage roll,
before HP commit, movement boundary, effect application and finalization. A rolled attack
does not imply committed HP. Cutting Words retains the frozen old attack/check/damage
behavior; its damage reduction occurs after damage is known and before HP commit.
It does not gain a save-reduction option. Uncanny Dodge uses the pre-HP damage window.
Counterspell opens before the countered spell's effects commit. A post-hit prompt such
as Sneak Attack can cost no reaction: window opportunity and resource are separate fields.

A `ReactionWindow` belongs to one root and one continuation frame. Its options declare
real costs and ask/auto/off policy; auto requires a rule ID, ask/off cannot carry one.
An open window has no response/close event; a closed window has both. Accepted replies
select one offered option; decline selects none and pays nothing. An option claiming
`uses_reaction_resource=true` must include a reaction cost, and vice versa.

`closed_event_id` must identify an actual `reaction_responded` event, never an opening,
damage, or arbitrary later event. It binds that exact window ID, selected response ID and
decision under the response's independent request ID (which cannot reuse the root request
ID), in the same scope/rules/root. Its sequence is strictly after opening and within the
root's recorded event range. Closing the choice is separate from finishing its mechanical
reaction: a closed parent may have an open descendant window while the same root remains
pending. In that case the parent's response event precedes the descendant's opening;
the child can retain its own d20 while a designated root hit retains cup adjudication.

There is one `pending_root_action_id` per combat. A pending root has a nonempty ordered
continuation stack and pending windows; each frame references its immediate parent.
Nested reaction actions are frames under that root, never a second root. A combat in
`awaiting_reaction` must reference its pending receipt. Completion empties the stack and
window list. While pending, only legal response writes or explicit branch restore may
advance mechanics; viewing, talking and saving are permitted. K3 implements enforcement.

Movement continuation retains the immutable `NavigationPath`: path and input fingerprints,
scene/knowledge/rule identity, ordered segments and stable boundary/event IDs. Cursor
stores segment plus offset, actual distance/cost paid, and processed boundary IDs. It
must bind the original path and cannot claim boundaries beyond its cursor. A stale world
may interrupt/discover and stop, but recovery cannot replan a replacement route and call
it the original action. Any later replan is a new explicit intent. No geometry is run here.
The canonical completed cursor is segment_index=len(segments), offset_u=0, with exact
full distance/cost and every processed boundary in original traversal order, also recorded
by its frame. Larger indices fail. Completing a zero seam advances to the next segment
index at offset 0; the one-past-last index resolves its terminal position from the last
segment's end, even if all path distances are zero and there were no boundaries. Never
infer start/end from total distance alone. An empty ordinary no-op has no action receipt.

## Resources and personal turns

A grant has a namespaced resource identity, source scope/instance, separate stacking key,
capacity/remaining, eligibility, refresh boundary and lifetime. Cleric and Paladin
`channel_divinity` pools do not collide; item-instance grants do not overwrite each other.
Within one actor, `(kind, stacking_key)` is unique. Base bonus and Fast Hands are two
distinct grants; BG3 Fast Hands and the equivalent legacy grant share one stacking key
and cannot be added twice. `rages=99` is not a new rules grant.

Main action, bonus, reaction, movement and simple interaction are independent grants.
Extra Attack creates `AttackSequence` capacity after spending a main-action grant: its
eligible tags are attacks/extensions, never arbitrary spellcasting. Action Surge and
normal-mode Haste provide distinct additional main-action grants, with explicit sources;
neither is an attack count. Haste ordinary mode permits the normal Extra Attack pattern.
Resource amounts for movement use precision units; other amounts count uses/items/slots.

Each participant gets one persisted turn token per round. Start/end hook IDs and the
budget phase prevent selection from being mistaken for turn start. Switching inside an
adjacent same-faction shared group changes selection only: it neither grants another
token nor refreshes any budget/hook. Autonomously controlled player seats use the same
budgets and can never be taken over by shared group selection; Leon retains that seat.
`selection_authority` distinguishes internal engine selection from player control;
`validate_shared_selection(before, after)` rejects any budget, token or hook change during
a selection-only transition. Normal budget derivation/execution is BP-B/K3 work.
When a pending receipt is checked with CombatState, its actor must exist in the personal
budgets and its turn token must exactly match that budget. This establishes identity;
K3 still checks current timing, control authority, actual balances and atomic debit when
accepting a live action. A locally valid standalone intent does not grant execution rights.

`awaiting_round_read` occurs after all personal turns end and before next round starts.
It has no selected actor or pending root and binds completed round plus settled event
range. The gate can persist generating, narrative_ready, narrative_failed or
combat_log_selected presentation. Generating needs no invented narrative event; failure
binds its failure event. Narrative reading retains the successful narrative event.
After failure, log-only continuation needs an explicit player choice request and a
separate/persisted acknowledgement; it never auto-acknowledges failure. Round >1 requires
either successful-narrative acknowledgement or this explicit failed-narrative/log-only
acknowledgement. Both remain bound to the exact settled facts. Retry does not reroll,
repay or advance mechanics. Within a turn each mechanical action returns immediately;
the read gate adds no model call to ordinary action buttons.

## Free world geometry and observer boundaries

Coordinates are integers in 1/1000 ft (`*_u`), bounded to ±1,000,000 ft. Rounding is half
away from zero; comparison tolerance is 1u, curve approximation maximum error is 1u,
and intersecting boundaries count as included. These are independent settings. There is
no tactical position grid, and no multiples-of-5ft constraint. UI pixels never enter DTOs.

Position stores x/y, actual z, layer and nullable surface (null permits flight). A cylinder
stores radius and height. Surface slope is the rational plane
`z_u=(a_num*x_u+b_num*y_u+c_num)/denominator`, generated with one half-away-from-zero
rounding. Grounded validation uses normal distance to the exact rational plane, not
vertical z error: residual² <= tolerance_u²*(a_num²+b_num²+denominator²), with
residual=a_num*x_u+b_num*y_u+c_num-denominator*z_u and tolerance_u=1. The integer-squared
test avoids float roots. On z=10x, (5000,20000,50002) is about 0.199u from the plane and
valid even with 2u vertical error; z=50011 is over 1u normal and fails. This changes no
path distance, fee or coordinate quantum. Obstacles carry z_min/z_max; floor, door and area height
rules remain explicit. Surfaces have an exterior `polygon` and explicit `holes` inner
rings. BP-A checks serialization, distinct vertices and references; BQ validates ring
orientation, self-intersection, hole containment, obstacle topology and all geometric
predicates. A 2D library ignoring Z cannot be used as a complete spatial answer.

Surface material is explicit: traversal_modes contains walk/swim/climb (possibly empty),
and floor_blocks independently lists movement/vision/effect channels (possibly empty).
walkable is retained only as a strict equivalent of membership of walk in traversal_modes.
There is no missing-field land default in the new schema. Normal land uses walk plus all
three floor channels; water uses swim and no opaque-floor channels; transparent solid
floor can use walk and movement only; an impassable plane can have no traversal modes.
K4 authors explicit values from the actual layer/material. BQ enforces surface modes
with actor capabilities and uses the relevant floor channel in collision/visibility/
effect queries. Water is not automatically a sight-blocking solid floor, and walkable
cannot be set true just to let a swimmer pass. This is bounded 2D-plus-height material
metadata, not fluid dynamics, drowning, buoyancy or an extra state authority.

### Exact segment cost spans (wire1.2)

Every PathSegment has a required closed `cost_spans` array. Each span has strict integer
`start_offset_u`, `end_offset_u`, `cost_numerator`, `cost_denominator`. Offsets use the
original segment's distance coordinate, not x/y interpolation or an independently
rounded piece length. Positive-distance segments have positive-length consecutive
spans covering exactly[0,distance_u], in traversal order. Intervals are half-open for
ownership except the final endpoint; the integral at a shared endpoint is unambiguous.
Numerators are nonnegative and denominators strictly positive. Missing fields, floats,
NaN, negative/zero denominators, overlaps, gaps, reversed/zero-length spans are rejected.

For a reached offset d, integrate each span's intersected integer distance multiplied by
its exact rational rate, sum those Fractions, and then round half away from zero once.
`movement_cost_u` equals that segment integral at full distance. A path prefix sums the
already-quantized full costs of prior original geometric segments plus the current
segment prefix. The canonical terminal cursor still uses index=len(segments),offset0.
This retains the established1u quantization between original geometric segments.
Splitting/merging equal-rate spans within one segment or splitting payments across many
cursors cannot lose precision; arbitrarily changing actual geometric segment partition
is not promised invariant. Do not round every span separately or average full cost over
full distance.

Example: a20000u connection has [0,7000) at1/1, [7000,13000) at2/1,
[13000,20000] at1/1. Its full cost is26000u; offsets5000,7000,10000,13000 cost
5000,7000,13000,19000u. A stop at5000 cannot be charged6500. A zero seam has
cost_spans=[] and cost0; a nonzero Jump arc explicitly covers its whole distance at0/1.
Its separate fixed10000u+bonus action payment remains unchanged. Cost changes never
split or reuse a connection authorization.

`path_costs.validate_spans`, `segment_prefix_cost`, `path_prefix_cost` and `cursor_cost`
are the single pure implementation used by BP validation, quotes and BP-B cursor-bound
payments; BQ imports these helpers for path construction/prefix/resumption. Cursor cost
must equal the exact reached integral. Root movement events charge the incremental
difference, and root path payments equal the reached cumulative prefix; initial fixed
and independent child costs are excluded. The original whole path/hash is retained.

Derived prefix/tail drawing views are not new executable PathSegments or NavigationPaths.
For2u at rate1/2, prefix1u costs1 and the original remaining increment costs0, even
though independently rounding a new1u segment would cost1. Continue the original path
with its original cursor and subtract the already paid cumulative amount. A renderer
may expose view-only source offset metadata; it must not remove that provenance and
re-quote a clipped remainder as a new path or invent a compensating rate.

The new `combat.path_costs` physical interpreter dependency is mandatory alongside the
actual cost interpreter. A quote checks both current byte digests; BP-B loader checks
those files as well as the immutable definitions/data. Context and hashes are not
authentication: trusted K3 obtains BQ's actual original geometry/relationship policy
facts. Amount-only BP-B calls remain a trusted accounting primitive; actual navigation
consumers pass `path_cursor` for this shared numeric proof. The helper does not establish
physical reachability, authority, or correctness of a rate chosen by an untrusted caller.

Query types are distinct: navigation length/cost, range measurement, visibility, effect
line and area coverage. Path distance and movement cost are separate; every segment has
movement mode, capabilities and action requirements. Navigation cannot silently spend
another action. BQ chooses/validates geometry algorithms and quantized curve construction.
Its input gets a K1-derived movement profile with budget, available capability IDs and
jump/fall limits; space does not read class cards or assume missing abilities. A same-point
route with exactly equal full Positions is valid with zero segments, distance, cost and boundary events. It is not a made-up
positive-length path and is not a mechanical commit transaction. Visibility receives an
explicit sense/illumination/obscurement context; absent context returns `unknown`, never
all-visible. Lights, opacity and height are distinct. Coverage input includes propagation
origin, effect-line requirement, penetration rule and floor policy: geometric overlap
alone cannot stand in for the final affected-target list.

Connection declares `required_action_ids`, separately from capabilities. A Jump capability
does not pay the bonus action. MovementProfile carries `selected_movement_actions` with
authorization_id, definition_id, action_request_id, exact action_intent_fingerprint and
connection_id. Each entry authorizes only that connection use; authorization IDs and
request/intent identities are unique. PathSegment names connection_id (nullable) and
movement_authorization_ids. Each required definition has its own matching authorization;
no authorization can appear in another segment. Normal interior walking has neither a
connection nor an authorization; a free stairs connection can have connection_id and no
action requirement. Missing selection yields needs_choice and required_action_ids, never
a free successful route. Navigation's allow_extra_action_costs=false prohibits inventing
an unselected cost, not a route supported by an explicitly selected paid-action intent.

The ordering is select the exact action intent, ask BQ for a path with its one-use planning
authorization, then compute a quote on that path. The authorization references the intent
hash, not the quote hash, avoiding a path/quote cycle. It is planning input, not proof of
payment; K3 must bind the same quoted intent and actual debit before traversal. The cost
interpreter supports at most one action-requiring connection per current action intent.
Two jumps need two distinct actions/quotes in a step plan; renaming authorization IDs or
selecting one definition once cannot buy unlimited jumps. BQ never invents resource grants.

Frozen §3.4 Jump pays one bonus and fixed 10000u movement at cost_commit, both retain_paid.
Jump segments preserve actual 3D/polyline distance but have zero distance-based
movement_cost_u: no second arc-length fee or proportional fixed-fee refund after an
interruption. A 20ft landing may pass with 10ft movement; a 5ft jump still costs 10ft;
less than 10ft fails the quote. Landing reach/rise and arc distance are separate from
payment. BQ currently limits 3D origin-to-landing distance plus landing rise, not full
arc length; authored jump connections currently use straight endpoint segments. A Jump
quote contains only its jump traversal; approach/departure walking uses separate intents.

A zero-distance segment is legal only for an explicit connection whose start/end xyz are
identical but surface or layer identity changes, with movement_cost_u=0. Ordinary zero
nonconnection segments, identical full-Position loops and nonzero seam movement fees are
refused. Action requirements still apply independently. Such a seam can have boundary/
position events and is not the empty-path no-op. BQ/K3 advance its persisted cursor by
segment_index with offset=0 and processed boundary/event IDs; zero-connection chains must
not loop forever or replay enter/exit on resume. This contract checks representation,
unique segment/boundary IDs and reference consistency; BQ must test actual graph search,
partial prefixes and resumption behavior.

Authority queries use full geometry fingerprints and no observer. Observer queries use
an observer ID, knowledge revision and fingerprint of its **known projection**. That
fingerprint hashes known surfaces/obstacles/objects/doors/regions plus stored observations;
hidden changes cannot become a scanning oracle through a public fingerprint. Knowledge
contains its own `geometry_snapshot` plus current/remembered entity, object, door, region
and light observations. Projecting never rereads hidden present-day truth through a
"known ID". Current observations match authority; remembered snapshots may remain after
an object/region disappears or a distant door changes. Discovery updates the stored
snapshot and knowledge revision explicitly; unchanged knowledge keeps the same projected
geometry fingerprint. This does not hide a deliberately published global CAS revision.

Observer validation with SceneState checks entity/region/object/surface references against
known sets and requires exact projected identity. Hidden objects cannot appear in reasons,
risk, path boundary subjects or target results. Executing against authority may encounter
unknown obstacles: a discovery event and partial interruption reveal only what was met.
This contract validation is not proof of a future query algorithm's noninterference; BQ
must test hidden-world variants with identical observations for identical public results.

## Clock, effects and atomic binding

`ClockState` advances only by explicit game slices: round, residual round, action, travel
or rest. Real waiting is not a reason. A combat round is 6000ms; its full/residual slice is
accounted once, keyed by combat+round, even when combat ends halfway. Durations sum to
elapsed game time. Effect expiry distinguishes game time, owner/target turn boundary,
combat end, source end and permanent world effects.

Concentration declares both concentration-broken and combat-end termination. At combat
end the K3 pipeline/K4 content adapters execute normal effect-end chains for every concentration and dependent effect /
region. It does not reset doors, world position or unrelated non-concentration effects.
Dependencies cannot cycle; ended parent effects cannot leave active dependents.

EventTransaction binds one revision increment, one game/branch/scene/rules/root, contiguous
event sequence, original request, receipt-after, and content hashes of same-authority
subobjects. Recorded cost/roll/event references must agree. Damage modification events
precede HP commit; a finalized receipt has an action-completed event. A transaction with
no state change, missing receipt binding, inconsistent event identity or sequence fails.
K3 still must prove crash recovery, concurrency, lock release and atomic persistence in
the real Host. Receipt event ranges cover cumulative root history; a later response
transaction's events cover only its newly committed contiguous batch. Bundle validation
therefore needs prior roll/cost events when checking a continued receipt.

Typed payload families cover cost/refund/grant, immutable rolls, reactions, damage/HP,
healing/temp HP, effect/condition changes, movement/discovery, door/object/scene changes,
initiative/participant/turn/combat lifecycle, round-read acknowledgement and clock advance.
Every pending receipt requires its current CombatState in a bundle; every open window
requires its owned receipt/frame and committed opening event/sequence. Incoming replies
must bind that root/window, offered responder/option and current pending revision.
One scope/request cannot create another pending root. Receipt roll/cost/stage events and
bound transaction subobjects must share game/branch/scene/rules/root identity; valid hashes
cannot substitute foreign-branch state. Response costs are unique before comparisons.
They are closed alternatives, not a free-form JSON escape hatch. Existing noncombat
Contract-2 events retain their current payloads and remain outside this combat payload
family. BP-A fixtures prove serialization and invariants only.
