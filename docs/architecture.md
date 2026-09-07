# Architecture

Solvara is layered so derivations live in one place:

- **Declarations** (`schema.py`, `migrations_mid.py`,
  `migrations_late.py`, `migrations_later.py`,
  `migrations_final.py`, and the `migrations_recent_*` /
  `migrations_latest_*` range modules behind their aggregators):
  append-only, contiguity-checked SQLite migrations, split by
  version range (early in `schema.py`, then 8-13, 14-21, 22-29,
  30-50 and 51-76), no module over 500 lines. A shipped
  migration is never edited; new versions append to the last
  `migrations_latest_*` range module.
- **Store** (`store.py`): connection, `BEGIN IMMEDIATE` transaction
  boundary (nested blocks join the outer transaction), bound-parameter
  queries, and the audit write that must happen inside the same
  transaction as the mutation it records.
- **Domain** (`sites.py`, `assets.py`, `battery.py`, `contracts.py`, `decommissioning.py`, `decom_*.py`, …): validation,
  state machines, cross-entity rules, and aggregation. Domain
  functions return JSON-ready payloads and raise typed errors with
  stable codes. Shared entity presentation, lookup, duplicate-code
  and lifecycle-transition checks live in `entity.py`,
  `entity_present.py`, `entity_lifecycle.py` and
  `entity_decisions.py` so every entity
  reports those failures identically.
- **CLI** (`cli.py`, `cli_*.py`): parse, call one domain function,
  format. Handlers return `(payload, text lines, exit status)`; the
  0/1/2 exit-code contract is applied centrally.
- **Render** (`render.py`): text tables and JSON emission only; no
  derivation lives in a renderer.

Units are exact integers everywhere: USD cents, watt-hours, watts, and
micro-cents per kWh for prices. Decimal input is parsed exactly and
fractional units are refused. Ratios are basis points.

SQL discipline: values are always bound parameters, optional filters are
nullable bound parameters or fixed clause fragments chosen by validated
input, and identifiers come only from closed allowlists (the table-name
list in `status` comes from `sqlite_master`, never from user input).
`sqlident.py` is the one chokepoint for dynamic SQL: every statement
whose table, column, placeholder list or pragma name is not a plain
literal is built there, where the identifier is checked against the
table registry or a caller-supplied allowlist before it reaches
SQLite. A source-scan test (`tests/test_dynamic_sql_guard.py`) keeps
it that way: an SQL f-string outside `sqlident.py` may only prefix a
module-constant SELECT fragment, and S608 suppressions live only in
the chokepoint itself (plus two constant-fragment false positives).

Report-row aggregation (grouping, totals, flag counts, pass/
active/prime shares, inclusive day windows) lives once in
`report_rows.py` -- a register declares its share in one line
(`pass_share_bp = share_checker("result", "pass")`) instead of
restating the count-over-listing, grade ranks declare
through `validate.choice_ranker` the same way, and a report's
kind/status filter declares `validate.choice_filter` rather than
restating the optional-choice check. Latest-record
ages are `timeutil.age_days` (re-exported by `report_rows` for
its existing importers), positive-int environment knobs parse
through `observability.env_positive_int`, and structured log
lines are strict JSON by construction: the formatter degrades
non-finite floats, cycles, sets and lone surrogates instead of
emitting a line a strict parser rejects or raising inside the
logging call, and the shared lifecycle maps are pure
declarations in `lifecycle_maps.py` re-exported by
`entity_lifecycle.py`; the decommissioned-site guard is
`sites.check_site_open`, not a copy per register guard, and the
blank external-reference approval check is
`entity_decisions.require_reference`, imported from its defining
module so the `entity` re-export wall does not grow.
In-memory child grouping is `report_rows.grouped_by_id` (bound
per parent column by `report_rows.grouper`); report child
lookups are batched through `batchfetch.py`
(`grouped`/`latest`/`totals`/`rows_by_id`, identifiers via
`sqlident`), so
report query counts stay flat as registers grow;
`tests/test_report_batching.py` counts SELECTs and pins output.
Entity helpers are imported from their defining modules
(`entity_present.py`, `entity_lifecycle.py`,
`entity_decisions.py`), not through `entity.py`, which keeps only
lookup, uniqueness, insertion, listing and a shrinking set of
legacy re-exports (32 names at 1.26.0, bound pinned by
`tests/test_entity_imports.py`). New code must not add to
that wall; range checks likewise live once in
`validate.require_range`, not as per-register copies.

Thin report and lifecycle modules sit on top of the registers and
own one derivation each, with a dedicated test file pinning its
boundary arithmetic directly against the module (seeded through
the CLI, asserted on exact payloads):

| Module | Derivation it owns | Boundary that matters |
| --- | --- | --- |
| `document_reports.py` | Review overdue/due-soon split; manual coverage by asset, site or fleet scope | Due today is due soon, not overdue; the horizon day is included; only the approved revision flags |
| `purchase_lifecycle.py` | Approve, place and cancel guards for purchase orders | Second-person approval of a non-empty draft; placing defaults to the order date; one received unit blocks cancellation |
| `lease_reports.py` | Rent due/overdue/upcoming by site; notice-deadline and lapsed leases | Rent due today is not overdue; part payments report the remainder; suspended leases report, drafts do not |
| `training_reports.py` | Latest pass per crew/course; expiry horizon; per-course attempt statistics | A renewal supersedes, a later fail does not erase; valid through the expiry day; empty courses report null ratios |
| `planning_occurrences.py` | Due-date series, occurrence generation, skipping | Month intervals anchor on the start day and never drift; generation is idempotent; over 366 occurrences is refused |
| `budget_reports.py` | Allocated-to-date versus actuals, forecast, overspend roll-up | Phasing is whole months through the as-of month; forecast is actuals plus allocations still to come; drafts are not judged |
| `cppa_reports.py` | Buyer portfolio CFE position; contract CFE/REC/settlement position | Uncovered (no active contract, null CFE) is not below-target; a silent active contract has no verified hours; drafts flag neither |
| `interconnect_reports.py` | Queue positions and export ahead per cluster; overdue/stale/withdrawn-held counts | Positions restart per cluster; due today is not overdue; site filter resolves, cluster label does not |
| `guarantee_reports.py` | Active guarantees measured over the elapsed slice; LD exposure; settled totals | Before period start nothing is measured or at risk; exposure is capped as agreed; missing installed capacity flags, never fails the report |
| `guarantee_measurement.py` | Measuring a finished period; settling it | Re-measurement while active overwrites and audits; creator and measurer are both barred from settling; settlement is final |
| `cost_reports.py` | Period cost by status/kind/contractor; contractor performance and variance | Window includes both end days; only actual/approved reach kind/contractor splits; insurance expiring on the as-of day is still covered |
| `document_ops.py` | Revision approval chain and withdrawal | Approving supersedes atomically; older-than-approved is stale; the approved manual of an operating asset cannot be withdrawn |

These modules never store what they derive: overdue, expired,
lapsed, overspent, uncovered, silent and at-risk are computed
as-of a date from the register rows, so re-running a report for a
past date reproduces the answer that date would have given. The
CLI layer only maps the negative answer to exit `1`; it does not
recompute the derivation to decide the exit code. The two
lifecycle modules in the table (`guarantee_measurement.py`,
`document_ops.py`) are the exception that proves the rule: they
own state transitions, so they write — inside one transaction,
with the audit entry — and their refusals are typed errors with
stable codes (`period_not_ended`, `not_measured`,
`stale_revision`, `document_in_use`, `segregation_of_duties`)
that leave the register unchanged.

Battery dispatch (`battery.py`) keeps state of charge continuous across
plans for one battery: a plan's initial charge must equal the previous
plan's projected or measured final charge unless an explicit reset with
a note is recorded. Grid-side window energy must be a whole number of
watt-hours; efficiency and state-of-charge projections round half-up
through the single `half_up_div` helper in `units.py`, and completion
variance against projection is stored and reported.

Maintenance is split at its real seams: work orders
(`maintenance.py`), safety permits and inspections (`safety.py`), and
faults and outages (`incidents.py`), sharing the asset-owned row
lookup in `entity.py`. Entity listings are declared as data and built
by the `lister` factory in `entity.py`, so filter validation and the
nullable-parameter query shape exist exactly once.

Grid limits have one enforcement path (`grid.py`, `grid_ops.py`): the
effective ceiling at an instant is the minimum of the site limit, the
active connection agreement, covering limit schedules and active
curtailments. Operator instructions do not add a second path —
complying with an instruction creates the curtailment window that
enforces it — and compliance replays export meter intervals against
that same effective-limit function, so the limit a site was held to
and the limit it is judged against cannot drift apart.

Telemetry (`telemetry.py`, `telemetry_agg.py`) stores integer
milli-units with per-kind physical envelopes: out-of-bounds samples
are forced suspect rather than dropped or accepted as good, and
aggregation reports completeness against each channel's declared
sample interval so a sparse bucket never masquerades as a full one.

Indexation (`indexation.py`) keeps money exact the same way: index
values are integer milli-units, movement is integer basis points with
cap/floor applied to the movement and stated in every evaluation, and
billing-period generation evaluates the active fixed-fee clause at
each window's start month. A missing index value leaves the fee
unescalated and is reported as missing — the schedule and the fee
lookup never interpolate a published series. Disputes
(`disputes.py`) never edit a finalized settlement: the contested
amount is reviewed under segregation of duties and settled through a
credit/debit adjustment ledger against the billing period, so the
original invoice stays reconstructable from the applied adjustments.

Preventive planning (`planning.py`) separates the obligation from
its instances: a plan holds the interval (anchored month arithmetic,
never drifting), and generation materialises dated occurrences as
ordinary preventive work orders linked back to the plan. Compliance
and workload read only that link plus work-order state, so a skipped
occurrence is a visible cancellation rather than a deleted row, and
re-generating a horizon is always safe.

Safety incidents (`safety_incidents.py`) are deliberately separate
from equipment faults: investigation and corrective-action
verification both enforce a second person, and closure is gated on
root cause plus no open actions. Access permits
(`access_permits.py`) treat presence on site as safety state —
induction for contractors, escorts for uninducted visitors, check-in
only inside the validity window — so the on-site report is a
trustworthy muster list.

Warranties (`warranties.py`) treat the claim limit as a budget:
approved and settled claims commit cover, submission and approval
both check what remains, and expiring cover is reported with its
unused limit. Environmental reporting (`environment.py`) multiplies
the same metered intervals settlements price by the regional factor
in force, in integer milli-units, and states certificate remainders
instead of rounding them away. Bulk import (`bulk.py`) is one
transaction with a savepoint per row, so a bad spreadsheet row is
itemised by line and error code while its neighbours land.

Market trading (`market.py`, `trading.py`, `trading_reports.py`,
`ppa.py`, `ppa_settlements.py`) prices energy in micro-cents per
kWh over hourly slots. A price series is complete only when every
slot in the period is present, and money calculations refuse to
price over a gap rather than estimating one. Position P&L,
imbalance charges and PPA amounts are exact cents or refused: the
clamped PPA average is carried as a price sum over slots so the
only division is the final exact-cents one. Open position volume
is limited by rated capacity hours, hedge ratios compare net open
volume with forecast generation in basis points, and PPA terms
attach floor/cap/share to an existing `ppa` contract instead of
duplicating its lifecycle. CLI commands increasingly declare their
fields once in `cli_fields.py`, driving both argparse and the
domain call from the same declaration.

Asset lifecycle (`valuations.py`, `repowering.py`,
`repowering_ops.py`, `lifecycle.py`) keeps book value
as dated, method-stated snapshots rather than a mutable asset
field: depreciation schedules allocate `cost - residual` in exact
monthly cents by largest remainder, impairment is a stated rule
(open fault at least 90 days, 10% of book, floored at residual)
with its evidence stored, and portfolio value reads each asset's
latest valuation while counting the unvalued. Repowering is a
project with asset lines, second-person approval and a completer
who is not the approver; completion is the one place ratings,
status, installed-on age and meter retirement change together.
Payback divides capex by uplift on trailing finalized export
revenue and says partial instead of inventing a horizon. The
lifecycle timeline reuses inspections, faults, valuations and
completed repowering lines instead of a parallel events table, so
it cannot disagree with the registers it summarises.

OT cyber security (`cyber.py`, `cyber_firmware.py`, `cyber_vuln.py`,
`cyber_patch.py`, `cyber_patch_ops.py`, schema v29) registers
controllers, RTUs, SCADA servers and switches against assets with
firmware version, network reference and segmentation zone. Versions
compare as exact numeric segments in one place, so behind-latest,
affected-version matching and campaign targeting cannot disagree.
Severity is derived from CVSS basis points, patch SLA runs from
disclosure by band, risk acceptance and campaign approval are
second-person decisions, and patching a device advances its
registered firmware in the same transaction as the campaign line.

Circularity (`recycling.py`, `recycling_batches.py`,
`recycling_composition.py`, `recycling_ops.py`,
`recycling_custody.py`, `recycling_haz.py`, `recycling_certs.py`,
`recycling_reports.py`, schema v33) keeps mass in exact integer
grams and derives batch input from counted units, so the mass
balance is judged against a figure no later record can edit.
Recorded plus verified recovery is capped by input and by declared
per-material composition at record time; only verified
reused/recycled mass counts toward the recovery rate. Custody
transfers move the batch state in the same transaction as dispatch
and receipt, with a stated discrepancy tolerance, and certificates
freeze verified masses at issuance instead of reading live totals,
so a certificate a customer holds cannot be rewritten by later
records. Hazardous lots block batch closing and travel only under
hazardous-licensed contracts.
Noise and shadow-flicker compliance (`noise.py`, `noise_limits.py`,
`noise_readings.py`, `flicker.py`, `flicker_events.py`,
`flicker_curtail.py`, `complaints.py`, `mitigations.py`,
`noise_reports.py`, schema v34) attaches sensitive receptors to
their nearest turbine with exact metre distances and tenth-degree
bearings. Sound levels are integer tenths of a dB(A) end to end
(`units.parse_tenths`), the time-of-day period is derived from the
reading instant, and each reading snapshots the active limit and
tonal penalty it was judged against, so superseding a limit never
rewrites history. Exceedances, flicker calendars, curtailments,
complaints and mitigations are state machines with second-person
sign-off at the compliance decisions (limit and calendar approval,
reading validation, exceedance closure/waiver, curtailment approval,
complaint resolution/closure, mitigation verification). Flicker
effective minutes are derived in one place from events minus
approved curtailment overlap, and a calendar only goes live once
that derivation fits its annual budget and daily cap. Complaint SLA
deadlines are stored at intake, not recomputed. Biodiversity
surveys were split out of `land.py` into `land_surveys.py` and the
community-benefit commands out of `cli_land.py` into
`cli_land_community.py`, and charger faults out of `ev_fleet.py` into
`ev_faults.py`, at their existing seams, and the optional
site-filter check shared by the report modules now lives once in
`sites.check_site_filter`.
Black-start and islanding resilience (`blackstart.py`,
`cranking_paths.py`, `islanding.py`, `island_events.py`,
`restoration.py`, `restoration_steps.py`, `drills.py`,
`readiness.py`, `resilience_reports.py`, schema v35) registers the
plant that can start without the grid and the zones that can run
without it. A unit's cranking promise is bounded by its asset
rating and capacity, a cranking path is approved (second person)
only when it carries full cranking power after losses, and a zone
is islandable only when available cranking covers its tier-1 load.
Load tiers shed in order — tier 3, then tier 2, never tier 1 — and
event accounting enforces that order in exact watts. Restoration
sequences are approved against contiguous steps, a unit start
before load pickup and their target duration, then executed under
ordering guards; drills sign off second-person with remediation
owned before closure, and readiness is derived from the latest
verified fuel/charge check rather than stored as a flag.

Demand flexibility and aggregation (`flexibility.py`, `flex_loads.py`,
`flex_contracts.py`, `flex_events.py`, `flex_dispatch.py`,
`flex_baseline.py`, `flex_measurements.py`, `flex_settlements.py`,
`flex_reports.py`, schema v36) sells enrolled flexible demand
through aggregator contracts. A portfolio fixes its baseline
methodology (rolling average, X-of-Y, meter-before/after) before any
event exists, and baselines are frozen per load before measurement,
so settlement cannot shop for a friendlier counterfactual. Dispatch
allocates by ramp over loads eligible by window, duration, ramp and
recovery, and rolls back whole when eligible capacity is short.
Delivery is signed and direction-aware against the frozen baseline;
settlement pays availability on committed kW-hours, utilisation on
delivered energy capped at the instruction, and charges a
threshold-shortfall penalty, confirmed second-person before the
event counts as settled. Schema migrations now split by version
range across `migrations_mid.py` (8-13), `migrations_late.py`
(14-21), `migrations_final.py` (22-29) and `migrations_recent.py`
(30+), assembled in `schema.py` with contiguity checked on apply.
Long-duration storage (`ldes.py`, `ldes_readings.py`,
`ldes_cycles.py`, `ldes_dispatch.py`, `ldes_contracts.py`,
`ldes_reports.py`, schema v37) registers thermal, compressed-air,
gravity, liquid-air and pumped-hydro plant whose energy inventory
is exact watt-hours against a degrading current capacity; state of
charge is derived, never stored, and the usable SoC band is a hard
bound nothing is clamped into. Cycles apply direction efficiency
and move inventory transactionally with SoC continuity across the
unit's schedule; dispatches are the commercial schedule, second
person dispatched, settled in exact milli-cents against realised
delivery and optionally linked to the physical cycle. Capacity
contracts activate second-person without overcommitting discharge
rating or capacity, augmentation works approve, execute out of
service and complete under segregation of duties rewriting current
capacity, and verified inventory readings reconcile the book
figure to the measured plant.
Agrivoltaics and dual land use (`agrivoltaics.py`, `agri_cycles.py`,
`agri_ops.py`, `agri_grazing.py`, `agri_revenue.py`,
`agri_reports.py`, schema v38) puts the agricultural half of a solar
parcel on the same ledger as the array. A dual-use plot stores the
promises it is judged against — minimum light, target soil moisture,
minimum yield ratio against open-field reference, and the landowner
revenue share — and compliance reporting reads those promises back
rather than restating thresholds. Crop harvest, light-schedule
approval and soil verification are second-person decisions; revenue
settlement passes three hands (creator, confirmer, settler).
Activation keeps active plots inside their parcel, live cycles,
rotations, light schedules and revenue periods never overlap on one
plot, and stocking density is capped per livestock type. Yields,
light shares and moisture are exact milli-units and basis points;
only harvested cycles and verified soil records count toward yield
and water reporting.

Offshore marine operations (`marine.py`, `marine_charters.py`,
`marine_weather.py`, `marine_transfers.py`, `marine_ops.py`,
`marine_safety.py`, `marine_reports.py`, schema v39) runs the
vessels that service offshore wind. A vessel stores the promises
later decisions are judged against — POB capacity and wave/wind/
visibility limits — and weather windows snapshot those limits,
tightening but never relaxing them, with second-person go/no-go
confirmation refused on any forecast breach. Personnel transfers
derive the muster from completed movements, so POB, double
embarkation and capacity are checked against the manifest itself
at boarding and completion. Charters settle third-hand from the
same hire derivation the ledger reports; port calls never promise
a berth twice; marine permits overlap by activity and scope;
incidents and near misses close second-person after investigation;
and fuel emissions derive in exact grams from stated per-fuel
factors over verified logs only.
Geothermal plants (`geothermal.py`, `geo_monitoring.py`,
`geo_ops.py`, `geo_output.py`, `geo_reports.py`, schema v40) put
the reservoir on the same ledger as the surface plant. The plant
register carries the promises — design flow, reinjection target,
minimum pressure, silica and scaling limits — and every derived
figure reads them back: active well flow is capped by design
flow, reinjection compliance is exact kilograms against the
target (a shortfall confirms only with a recorded waiver), brine
scaling risk is judged against the plant limits, and decline is
annualised from first to latest verified reading per well.
Workovers are the only route into a well's workover state and
move the well transactionally; output cannot exceed nameplate
over its period, and heat is sold only against confirmed output.
Well completion, reading/sample verification, reinjection and
output confirmation are second-person decisions; workover
sign-off and heat settlement pass three hands.
Soiling, cleaning and tracker operations (`soiling.py`,
`cleaning.py`, `cleaning_campaigns.py`, `trackers.py`,
`soiling_reports.py`, schema v41) close the loop from measured
loss to paid-for recovery. A station's trigger is the promise;
paired clean/soiled yields derive loss in basis points, never
stored, and only verified measurements count toward loss and
cleaning-due reporting. Campaigns snapshot the energy price at
drafting, record exact actuals at completion (area, water, cost,
recovered watt-hours), and derive value, net benefit and payback
from those actuals; approval and settlement confirmation are
second-person, with the creator and completer both barred from
settling. Tracker fleets carry their stow threshold and travel
limits, wind stows must be justified by measured peak wind, and
stow loss share is derived against rated power over the stowed
duration. The same round split the near-limit `planning`,
`grid_ops`, `offtake`, `islanding` and `cli_carbon` modules at
their reporting/occurrence/delivery/load/operations seams,
re-exported from the originals, and shared the headline-plus-table
report renderer (`cli_fields.headline_lines`) across the carbon,
agrivoltaic and soiling report commands.

Wave and tidal energy (`tidal.py`, `tidal_windows.py`,
`tidal_output.py`, `tidal_ops.py`, `tidal_reports.py`,
`tidal_summary.py`, schema v42) treats the operating envelope as
the device's promise: cut-in, rated and cut-out resource in exact
milli-units, read back by every derived figure. Generation windows
state the tidal cycle (phase and spring/neap regime) with a
forecast that a second person closes against actuals, energy zero
outside the envelope and capped by nameplate; metered output
separates available minutes from resource minutes so availability
is judged against the tide, capture against nameplate over
resource minutes only, and only second-person-verified output
counts. Subsea inspections of mooring lines and cables record
marine growth against the device's cleaning trigger, and cleaning
passes three hands (plan, approve, complete) with exact actuals.
The same round consolidated repeated CLI/report boilerplate:
declarative `cli_fields.report_lines` renderers, shared field
specs, shared lifecycle transition maps in `entity`, and shared
report total/count and site-filter helpers, with no
command-surface change.
Concentrated solar thermal (`csp.py`, `csp_fields.py`,
`csp_thermal.py`, `csp_storage_units.py`, `csp_fluid.py`, `csp_dispatch.py`,
`csp_output.py`, `csp_mirrors.py`, `csp_reports.py`, schema v43)
runs the thermal half of the fleet on the same ledger. The plant
register carries aperture, design DNI and loop temperatures;
combined heliostat aperture may not exceed the plant aperture, a
receiver may not out-rate the plant thermal capacity or under-rate
its hot loop, and daily thermal input is capped by aperture at
design DNI. Stored heat and heat-transfer fluid inventory only
move through verified/executed records in the same transaction as
the status change — dispatch execution is third-hand, fluid
verification second-person — and an overfill or underflow is
refused whole, never clamped. Mirror washes record exact actuals
with reflectivity gain derived, and only verified reflectivity
readings and confirmed output records feed reporting. The same
round consolidated the repeated register patterns behind that
surface: lifecycle setters and live/active guards are now declared
through `entity.status_setter`/`entity.status_guard`, report site
filters through `sites.site_filter_params`, and the near-limit
`geothermal`, `land`, `soiling`, `hydrogen`, `marine_ops`,
`marine_reports` and `flex_events` modules split at their well,
habitat, measurement, production, permit, compliance-report and
event-dispatch seams, re-exported from the originals; `grid_ops.py` and `islanding.py` were already split in
round 48.
Community solar (`community_solar.py`, `cs_subscriptions.py`,
`cs_waitlist.py`, `cs_billing.py`, `cs_credits.py`,
`cs_reports.py`, schema v44) sells a garden's capacity in whole
shares. The garden carries the promises — low-income carve-out
(rounded up so the reserve never falls short), concentration cap,
credit rate and fee — and subscriptions snapshot the terms and
reserve shares from pending, so capacity and the carve-out are
never promised twice. The waitlist is served low-income first and
an offer may not jump an earlier entry that fits its class pool.
Generation periods are confirmed, allocated and settled by
segregated hands; allocation weights shares by active days inside
the period and splits the subscriber pool by largest remainder, so
allocated watt-hours sum exactly and the unsubscribed remainder is
reported. Bill credits apply to utility bills only once settled,
in part or in full, and a negative net credit is reported as an
amount due, never clamped. The same round moved geothermal wells,
land habitat units and flexibility dispatch allocation into their
own modules (re-exported) and put the remaining CLI report
renderers on the shared `headline_lines` helper.

District heating (`district_heat.py`, `dh_supply.py`, `dh_meters.py`,
`dh_ops.py`, `dh_reports.py`, schema v45) runs thermal networks on
the same ledger. A network carries its design supply/return regime,
loss target and heat price; substation contracts and exchanger
ratings are capped in aggregate by network capacity and the
substation contract, and every temperature recorded against the
network must sit inside the design regime. Stored heat only moves
through second-person confirmed tank moves or third-hand peak-shave
execution, with overfill and underflow refused whole. Customer
readings are monotonic, isolation-aware and valued at the network
heat price once verified; daily supplied/delivered records derive
exact network losses against target, active seasonal regimes may
not overlap, and a seasonal plan is approved only when its forecast
peak is servable from capacity plus active storage discharge. The
same round split the mutating-command registry, community-solar
subscribers, CSP reflectivity readings and tidal cleaning into
their own modules (re-exported), and put the remaining community
solar and CSP report renderers on the shared declarative
`report_lines` helper.
EV charging network (`ev_hubs.py`, `ev_connectors.py`,
`ev_tariffs.py`, `ev_roaming.py`, `ev_roaming_settlements.py`,
`ev_drivers.py`, `ev_reservations.py`, `ev_admission.py`,
`ev_network_reports.py`, schema v46) layers hubs, connectors,
tariffs, load management, roaming and drivers over the charger and
vehicle registers. A hub's assigned charger rating and committed
live-session load are both judged against its grid connection, and
an approved load cap tightens that bound over its window; sessions
are refused rather than throttled on paper. Connectors cap session
energy and must match the vehicle inlet; EV tariffs snapshot
band-resolved prices and the session fee at start. Roaming usage is
keyed by the partner's external reference, verified second-person,
and gathered into period settlements whose void returns records to
verified. Driver assignments cannot overlap on either side and the
licence must cover the window. The same round split vehicles out of
`ev_fleet.py`, charging sessions out of `cli_ev.py` and session
admission out of `ev_charging.py`, and put the remaining hand-rolled
CLI report renderers on the shared `report_lines` helper with a
shared `ref_fields` pair for entity reference flags.
PV module manufacturing (`pvm_lines.py`, `pvm_batches.py`,
`pvm_quality.py`, `pvm_shipments.py`, `pvm_claims.py`,
`pvm_scorecards.py`, `pvm_reports.py`, schema v47) runs the factory
side of the fleet on the same ledger. A production line carries its
yield target and its stations hold unique sequence positions, so
process order is unambiguous and no station promises more than the
line's daily capacity. A batch completes only on verified flash-test
coverage of the full plan with no open critical defect — recording
and verification are segregated, and only verified passes count
toward yield or shipment availability, so untested or unverified
modules can never ship. Critical defects force a running batch onto
QC hold in the same transaction that records them; rework and scrap
derive from resolved defects. Shipments need a completed batch with
an active, unexpired certification and promise against the
verified-passed pool, rejected modules returning to availability.
Warranty claims are capped by modules shipped to the site, refused
after the warranty term counted from batch completion, and
degradation claims are judged against the warranted rate times
whole years of age, approval second-person and amount-capped, with
RMA issuance tied to a replace or repair remedy. Supplier
scorecards grade A-D from exact reject, ppm and on-time inputs.
The same round consolidated the day-or-today and optional-day idiom
into `timeutil` helpers, the standard second-person decision guard
into `entity.second_person`, and split community-solar subscribers
and CSP reflectivity readings into their own modules, re-exported
from the originals.

Green ammonia and e-fuels (`ef_plants.py`, `ef_catalysts.py`,
`ef_storage.py`, `ef_offtake.py`, `ef_shipments.py`,
`ef_safety.py`, `ef_intensity.py`, `ef_reports.py`, schema v48)
run the molecule side of the fleet on the same ledger. A plant's
route must match its product, loops hold unique sequence positions
capped by the plant nameplate, and only one catalyst charge may be
active in a loop, activated second-person. Tank inventory moves
only through verified fill/draw movements or a shipment loading
draw, overfill and below-heel draws refused whole, and shipment
tonnes promise against both the contract remainder and the tank's
unpromised inventory above the heel. Loading is gated on an
active, unexpired safety case; completing the load snapshots the
latest verified monthly carbon intensity — derived exactly from
emitted CO2, production and the product heating value — enforces
the contract cap (itself never looser than the plant limit), and
draws the tank in the same transaction. Intensity records are one
live record per plant-month, production capped by nameplate over
the month, verified second-person after the month closes. The
same round split PV certification/shipment/claim/scorecard
commands into `cli_pvm_ops.py`, district-heating storage into
`dh_storage.py` and tidal health reporting into
`tidal_health_reports.py`, all re-exported or registered as
before, and put presenter totals copies on the shared
`entity.int_totals` helper.
Building retrofit (`retrofit_buildings.py`, `retrofit_measures.py`,
`retrofit_delivery.py`, `retrofit_mv.py`, `retrofit_comfort.py`,
`retrofit_reports.py`, schema v48-v49) runs energy-efficiency
programmes on the same ledger. A building carries one recorded
baseline denominator; only a second-person verified audit may
anchor measures, a measure cannot save more than the building
uses, and a package is approved second-person only when its
bundled estimates fit the budget and meet the target. Installation
is one insured active contractor per package, progress bounded by
the bundle, and verification completes the package and installs
its measures in the same transaction. M&V saving is derived —
baseline plus adjustment minus actual, negative staying negative —
with realisation judged against the package estimate prorated
over the period; incentive money can only shrink from applied to
approved to paid; an EPC guarantee may not exceed the baseline
nor overlap another active guarantee on the building; and comfort
complaints keep their reported severity until a second person
resolves them. The same round split PV certification/shipment/
claim/scorecard CLI groups into `cli_pvm_ops.py`, district-heat
storage moves and peak shaves into `dh_storage.py`, substations
and exchangers into `dh_substations.py`, and the shared lifecycle
constants into `entity_lifecycle.py`, deleting the duplicated CLI
field constants in favour of the shared `cli_fields` declarations.
Carbon capture, transport and storage (`ccus_capture.py`,
`ccus_storage.py`, `ccus_transport.py`, `ccus_credits.py`,
`ccus_reports.py`, schema v50) runs the CCUS chain on the same
ledger, in exact integer grams behind tonne flags. A capture unit
carries design capacity, capture-rate target and minimum load;
solvent and sorbent on-hand grams move only through second-person
confirmed moves with overfill and underflow refused whole, and a
daily capture record may not capture more than the flue gas or the
unit's daily capacity. Stored CO2 is derived — confirmed
injections minus leakage estimates — never a counter, so the
headline and the ledger cannot disagree; injections re-check
rate, well and storage pressure, permit window and remaining
capacity at confirmation, active injection-well rates may not sum
beyond the storage cap, and monitoring readings above the
pressure limit are flagged as evidence rather than refused.
Transport loss is derived from exact delivered grams against the
route loss target. Credit balances derive from confirmed
surrender/sale moves inside the lot window, and an MRV report
verifies second-person only while its variance against the
injection/leakage ledger sits inside tolerance. The same round
split PV outbound CLI groups into `cli_pvm_ops.py`, district-heat
peak shaves into `dh_peak.py`, isolations and seasonal plans into
`dh_plans.py`, heat-meter readings into `dh_readings.py` and the
matching CLI groups into `cli_dh_plans.py`, all re-exported from
the originals, and added exact tonnes parsing/formatting to the
shared unit helpers.
Battery second-life and repurposing (`secondlife_packs.py`,
`secondlife_ops.py`, `secondlife_commercial.py`,
`secondlife_reports.py`, schema v52) runs retired packs from
intake to a second deployment on the same ledger, in exact integer
watt-hours. A grade assessment derives state of health and a band
from measured capacity, and only second-person verification grades
or rejects the pack; modules harvest only from graded packs within
the pack's module count and original capacity, and usable capacity
comes only from a verified capacity test. A repurposing line
declares a minimum pack grade, a batch a target capacity and
minimum module state of health; allocation enforces both, completion
needs allocated usable watt-hours at target, and certification is
second-person. Only certified batches deploy, contracted capacity
within verified usable capacity and one live deployment per batch;
sale and lease contracts and warranties may not overlap another
live window on the deployment, lease value is monthly price times
whole months, and warranty claims are bounded by the remaining
claim limit with capacity claims measured below the warranted
floor. Open critical incidents block repurposing, allocation and
deployment activation; a confirmed disposition recycles the pack.
The same round deleted the duplicated district-heat isolation/plan,
meter-reading and peak-shave copies in favour of `dh_plans.py`,
`dh_readings.py` and `dh_peak.py` (re-exported from the originals)
and split retrofit EPC/comfort CLI groups into
`cli_retrofit_ops.py`.
Small modular reactors (`smr_modules.py`, `smr_fuel.py`,
`smr_safety.py`, `smr_waste.py`, `smr_ops.py`, `smr_reports.py`,
schema v53) run reactor-module fleets on the same ledger, in exact
integer watts, grams and watt-hours behind kW/kg/kWh flags. A
module may operate only while an active operating licence —
approved second-person inside its window, never overlapping another
active licence of its kind — covers the day, and electric power may
not exceed thermal, so efficiency is derived. One core per module
may be loaded or operating; assemblies move fresh to in-core to
spent to cask, with core position, discharge burnup, cask capacity
and decay-heat limit all re-checked whole, so cask fill and heat
derive from the fuel register and cannot disagree with it. Safety
tests are one scheduled per module and system with second-person
results, radiation readings above a monitor limit are flagged as
evidence rather than refused, operator shifts are licence-covered
and overlap-free, and daily generation may not exceed one day at
electric power, so capacity factor is derived from confirmed
records. The same round moved the register-group CLI shape into
shared `cli_fields.register_group` and declared the CCUS, e-fuel
and retrofit groups through it, deleting their per-module group
scaffolding.
Hydrogen pipeline and salt-cavern network (`h2net_pipeline.py`,
`h2net_cavern.py`, `h2net_ops.py`, `h2net_capacity.py`,
`h2net_reports.py`, schema v54) runs the transport-and-storage
chain on the same ledger, in exact integer grams behind kilogram
flags. A pipeline carries its design pressure, flow cap, linepack
band and purity specification; segments and compressors are
bounded by that envelope at registration and activate only on an
active pipeline. Cavern inventory is derived — confirmed
injections minus withdrawals minus leakage estimates — never a
counter, and moves confirm second-person only inside the rate
caps, pressure window, cushion and total capacity, every bound
refused whole. Linepack readings above physical capacity are
refused while out-of-band readings and off-spec purity samples
are flagged as evidence. Firm capacity bookings activate only
while overlapping firm capacity fits the pipeline cap, and
nominations confirm second-person against both the booking-day
and pipeline-day confirmed totals. The same round split CCUS
injections and leakage into `ccus_injections.py`, e-fuel offtake
CLI groups into `cli_efuels_ops.py` and retrofit delivery CLI
groups into `cli_retrofit_ops.py`, and put the coded-register
add/list/show/status group shape on the shared
`cli_fields.register_group` helper.
Virtual power plant aggregation (`vpp_portfolios.py`,
`vpp_enrollments.py`, `vpp_dispatch.py`, `vpp_market.py`,
`vpp_baselines.py`, `vpp_availability.py`, `vpp_settlements.py`,
`vpp_reports.py`, schema v55) aggregates enrolled assets under one
market zone on the same ledger, in exact integer watts and
watt-hours behind kW/kWh flags. A portfolio carries target and
maximum capacity, a response-time promise and an availability
target; enrollments contract part of an asset's rating (and battery
energy) over an exact window, and neither the asset's active
contracted total nor the portfolio maximum may be oversold.
Dispatch signals and market bids are bounded by the active
enrolled capacity covering their day, overlapping open signals and
submitted bids included, so the same flexibility cannot be
instructed or sold twice; completion and bid decisions are
second-person, delivered energy is bounded by delivered power over
the window exactly, and over-delivery reports above 100% instead of
being clamped. One live performance baseline per portfolio-day and
one live availability declaration per enrollment-day keep the
counterfactual and the derating honest, both verified
second-person. Settlements price delivered energy no higher than
completed dispatch energy in the period, penalty no higher than
gross, confirmed and settled as separate second-person steps, and availability
reporting judges verified declarations against the target. The
same round split migrations 51+ into `migrations_latest.py`
(assembled tuple verified identical), second-life incidents and
dispositions into `secondlife_outcomes.py` and module tests into
`secondlife_tests.py`, all re-exported from the originals.
Peer-to-peer energy trading communities (`p2p_communities.py`,
`p2p_members.py`, `p2p_meters.py`, `p2p_pricing.py`,
`p2p_orders.py`, `p2p_trades.py`, `p2p_settlement.py`,
`p2p_reports.py`, schema v56) run a local market on the same
ledger, in exact watt-hours and micro-cent prices. A community
fixes the clearing model (midpoint, seller or buyer price), the
floor/ceiling band no order or reference price may leave, the
platform fee and the member cap; members carry a role bounding
which side of the book they may post and a credit limit their
open bids plus unpaid settlements may not exceed, and directional
meters bound the energy an order may promise in its window.
Matching is one atomic run over the open book — price-ordered
bids take the cheapest compatible offers at the community model,
respecting both minimums — and filled quantity is derived from
trades, never a counter. Delivery is metered with shortfall
derived, settlement prices delivered energy exactly with the fee
taken from the amount, issuing and paying are second-person and
blocked by open disputes, and disputes resolve second-person at
no more than the claim. The same round split CCUS monitoring
wells/readings, solvent stocks/moves, injection wells and
capture records into `ccus_monitoring.py`, `ccus_solvent.py`,
`ccus_wells.py` and `ccus_records.py`, re-exported from their
originals, and the CCUS transport/credit and p2p trade CLI
groups into `cli_ccus_ops.py` and `cli_p2p_ops.py`.
Floating solar (`fpv_reservoirs.py`, `fpv_arrays.py`, `fpv_ops.py`,
`fpv_boats.py`, `fpv_generation.py`, `fpv_reports.py`, schema v57)
runs reservoirs, floating arrays, moorings/anchors, float
inverters, water-level monitoring, algae/biofouling, maintenance
boats and generation on the same ledger. A reservoir caps the
share of its surface a plant may cover and carries the level band
moorings are designed for; array footprints sum against that cap
and are refused whole past it, rated power derives from module
count and rating, and an array activates only on an active
reservoir held by an active mooring. Anchor lines shorter than
the water is deep and inverter capacity past the DC rating are
refused; verified levels outside the band and mooring tension
past rating are flagged as evidence. A cleaning boat trip clears
its biofouling case in the completion transaction, and daily
generation confirms second-person bounded by one day at rating,
so capacity factor and performance ratio derive from the
register. The same round split the hydrogen pipeline register
into `h2net_backbone.py`, retrofit packages into
`retrofit_packages.py`, retrofit delivery CLI groups into
`cli_retrofit_delivery.py` and e-fuel offtake CLI groups into
`cli_efuels_offtake.py`, each re-exported from its original.

Solar desalination (`desal_plants.py`, `desal_trains.py`,
`desal_water.py`, `desal_energy.py`, `desal_reports.py`, schema
v58) runs plants, RO trains/membranes, intake/outfall, brine
disposal, water storage, energy coupling, water quality and
offtake on the same ledger. Live train capacity, intake flow,
outfall brine capacity and contracted offtake are refused whole
past the plant design bounds; membrane pressure may not exceed
its train's and replacement dates derive from design life.
Brine day totals sum per outfall against its rating while
salinity past the plant cap is flagged as evidence; tank levels
change only when a fill/draw confirms second-person in the same
transaction. A production day enforces feed mass balance and
derives recovery, specific energy and renewable share against
plant targets, bounded by train capacity and the energy link's
daily cap. The same round split second-life contracts/warranties/
claims into `secondlife_contracts.py`, grade assessments/modules
into `secondlife_grades.py` and floating moorings/inverters into
`fpv_gear.py`, each re-exported from its original.
Geothermal direct-use heat (`geoheat_wells.py`,
`geoheat_exchangers.py`, `geoheat_loads.py`, `geoheat_contracts.py`,
`geoheat_ops.py`, `geoheat_reports.py`,
schema v59) runs production/reinjection/observation wells whose
thermal capacity derives from flow, specific heat and design
temperature drop, exchangers bounded by that capacity with the
approach temperature holding at both ends, greenhouse, aquaculture,
bathing and other loads in cascade order with temperatures falling
down the chain and explicit hand-off links, heat contracts whose
overlapping reservations may not exceed load peak with derived
minimum take, daily deliveries priced from the contract rate and
confirmed second-person, reinjection records verified
second-person, and scaling samples whose risk band derives from
the saturation index. The same round split second-life warranties
into `secondlife_warranty.py`, second-life modules into
`secondlife_modules.py` and FPV moorings/inverters into
`fpv_equipment.py`, each re-exported from its original.
Wind blade repair and life extension (`windrec_blades.py`, `windrec_blade_inspections.py`,
`windrec_damage.py`, `windrec_campaigns.py`, `windrec_jobs.py`,
`windrec_life.py`,
`windrec_warranty.py`, `windrec_reports.py`, schema v60) registers
blades at rotor positions on wind-turbine assets, drone/rope and
other inspections (drone wind limit and rope crew minimum refused
whole, verification second-person), classed and severitised damage
located radially within the blade's own length, budgeted repair
campaigns whose jobs sit inside the campaign window and site and
move damage to repaired on completion in the same transaction,
leading-edge protection with derived warranty end, life-extension
assessments whose extension never exceeds assessed remaining life
or rides over open critical damage, and blade warranties whose
claims are bounded by window, approval and remaining limit.
Reports exit 1 on serious/overdue damage, uninspected or
past-extended-end blades, over-budget or late campaigns,
horizon-ending unassessed blades, and expiring cover with open
claims. The same round split second-life contracts/warranties/
claims into `secondlife_contracts.py`, grading/modules into
`secondlife_grading.py`, and FPV moorings/inverters into
`fpv_moorings.py`, each re-exported from its original.

BESS fire safety (`bessfire_enclosures.py`,
`bessfire_detection.py`, `bessfire_response.py`,
`bessfire_reports.py`, schema v61) registers containerised
battery enclosures on battery assets (capacity bounded by the
asset, retiring refused under live suppression, open incidents
or unverified thermal events) and suppression systems (coverage
refused past 100%, one live kind per enclosure, proof-test date
derived). Thermal-runaway detection events derive their
watch/alarm/runaway classification from peak temperature and
rate of rise and refuse a severity below that floor; off-gas
readings derive exceedance against threshold; both verify
second-person. Fire drills complete second-person with
evacuation times bounded by drill duration, incident
investigations anchor to a same-enclosure thermal event and
close second-person, and insurance inspections flag scores
below the insurable floor with the next due date derived.
Reports exit 1 on unprotected or overdue enclosures and on open
incidents. The same round removed production assert guards
behind a shared typed actuals check and split desalination
offtake into `desal_offtake.py`, storage tanks/moves into
`desal_storage.py` and retrofit incentives into
`retrofit_incentives.py`, each re-exported from its original.
Grid interconnection queue (`interconnect_requests.py`,
`interconnect_studies.py`, `interconnect_agreements.py`,
`interconnect_milestones.py`, `interconnect_reports.py`,
schema v62) registers applicant requests per site, cluster and
point of interconnection with derived queue positions (submission
order within a cluster, never a stored counter), feasibility /
system-impact / facilities studies that open only in order and
complete second-person, application/study/security deposits,
network upgrades whose applicant share must agree with the
responsible party, agreements that execute only past a completed
facilities study with no open studies or due deposits and move
the request atomically, dated milestones gating connection, and
withdrawals whose second-person approval withdraws the request
and frees its position in the same transaction. The queue report
batches its overdue/stale counts in SQL and exits 1 on concern.
The same round routed dynamic SQL in entity, transfer,
contractors, portfolio and CSP through one validated identifier
chokepoint (`sqlident.py`), batched the CCUS storage report's
per-site monitor queries into one scan, and split desalination
quality samples out of desal_water, SMR outages out of
smr_fuel, membrane cleanings out of desal_trains and CCUS MRV
reports out of ccus_credits, each re-exported from its original.
Corporate renewable PPA procurement (`cppa.py`, `cppa_matching.py`,
`cppa_settlement.py`, `cppa_reports.py`, schema v63) is the buyer
side: buyers declare load and a 24/7 CFE target, physical contracts
deliver in the buyer's region while virtual contracts settle as a
signed contract for difference, hourly matched energy derives as
the lesser of load and generation so surplus never covers another
hour's shortfall, additionality evidence must verify before a
promising contract activates, REC serial blocks retire
second-person capped at verified generation, and settlements
aggregate verified hours without overlapping. The same round
grouped the entity re-export wall by defining module, grouped late
re-export imports (top-level where acyclic), and split desalination
offtake/quality and retrofit incentives out of their >500-line
parents, pointing callers at the defining modules.
Solar/wind hybrid co-location (`hybrid.py`, `hybrid_forecast.py`,
`hybrid_curtail.py`, `hybrid_reports.py`, schema v64) registers a
plant behind one point of interconnection on a hybrid site, enrols
existing solar and wind assets as components with nameplate
snapshotted at enrolment, and derives oversizing from active
components against the shared limit. Combined forecasts cap each
technology at nameplate over the horizon and derive expected
curtailment against the limit; curtailment instructions record
available energy per technology and derive the allowance split by
the plant's declared method (pro-rata, priority or equal) in exact
watt-hours, never stored; metered output intervals derive clipping
as generation less export. Forecasts, curtailments and intervals
verify second-person, and reports exit 1 on silent active plants,
clipping past a fifth of verified generation, or unverified
curtailment instructions.
Grid-forming inverters and synthetic inertia (`gridforming.py`,
`gridforming_services.py`, `gridforming_delivery.py`,
`gridforming_reports.py`, schema v64-v65) treat headroom as the
honest currency: a unit declares its control law, rating, operating
point, inertia constant, droop and fault-current capability, and
headroom, kinetic-energy equivalent (`H` times rating) and droop
response derive at presentation. Activation requires a tuning test
verified second-person whose measured inertia and droop sit within
10% of the declared settings inside a 500 ms response ceiling, so a
unit cannot sell a constant it does not hold. Service contracts
sell one named service from that headroom -- committed watts across
active contracts may not exceed it, the promised inertia may not
exceed the tuning, and the same service may not overlap -- while
response events score what the unit actually did against the swing
equation (`2 * H * S / f0 * RoCoF`), upward response capped at
headroom and downward at the operating point. Availability
settlements pay the monthly rate pro-rata to minutes actually
available and confirm second-person after period end; the fleet and
contract reports exit 1 on unproven, unsold or suspended units and
on silent, expiring or draft-settled contracts.
Plant decommissioning and site restoration (`decom_programs.py`,
`decom_tasks.py`, `decom_waste.py`, `decom_bonds.py`,
`decom_surveys.py`, `decom_reports.py`, schema v64-v66) sits above
the asset-level decommissioning plans: a program is the site-level
obligation to dismantle, manifest waste, restore land to a declared
target use and prove it. It may be planned while the site operates
or opened after the site is decommissioned, one open program per
site. Activation is gated on a task on file and active financial
assurance (surety, letter of credit, escrow, parent guarantee,
insurance) covering the budget through the planned end; tasks live
inside the program window and area and record actual cost only on
completion; waste manifests ship only under an active program and
state their recycled share at receipt; surveys derive pass/fail
from score against threshold and verify second-person, and may
continue after completion as post-restoration monitoring.
Completion is second-person and refuses while tasks are open,
waste is unsettled, any site asset is still live, or no verified
passing final survey exists, so sign-off can never paper over a
live plant. The portfolio report batches its aggregates in one
scan and exits 1 on past-end, under-assured or overdue programs,
stale in-transit waste, or verified failing surveys.
Dynamic line rating (`dlr_lines.py`, `dlr_sensors.py`,
`dlr_assessments.py`, `dlr_bookings.py`, `dlr_reports.py`, schema
v67) treats corridor capacity as weather, not nameplate: a line
declares its static and emergency ratings and conductor temperature
limit, span sensors feed it only while calibration is in date, and
each assessment derives the dynamic rating from measured ambient
temperature, wind, solar gain and conductor temperature in integer
basis points, clamped between half the static rating and the
emergency cap, with the limiting factor named. Verification is
second-person (through the shared dated-decision helper, which
restoration surveys now use too), and only a verified assessment
moves the ceiling that capacity bookings confirm against — so a
cool windy day sells more corridor than the static rating allows,
and a hot still day refuses bookings the nameplate would have
accepted. The capacity report batches ceiling, uplift, booked
capacity, headroom and live-sensor counts in one scan and exits 1
on stale, derated, over-booked or uninstrumented active lines.
Demand-response aggregator settlement (`dra_aggregators.py`,
`dra_programs.py`, `dra_events.py`, `dra_settlements.py`,
`dra_reports.py`, schema v69) prices flexible load from records,
never from typed amounts. An aggregator register fixes the
capacity envelope and the participant share of a positive
settlement; a program commits part of that envelope for a dated
window at three stated prices (availability per kilowatt-month,
performance and shortfall penalty per megawatt-hour), activating
second-person only while overlapping commitments fit the envelope,
so the same load is never sold twice. Dispatch events record
dispatched capacity, baseline and actual energy, and curtailment,
delivered capacity and performance derive in integer arithmetic —
actual above baseline curtails nothing, and over-delivery is
visible but capped at dispatched energy when paid. A settlement
snapshots one non-overlapping program period: availability
pro-rates the monthly rate over the period days, performance pays
verified curtailment, the penalty charges verified shortfall, and
the net — which may go negative, staying with the aggregator
whole — splits at the participant share. Confirmation is
second-person after the period end and refuses over unverified
events; program completion likewise refuses with open items. The
portfolio report batches commitment, utilization, verified
performance and money due in one scan and exits 1 on idle active
aggregators, overdue confirmed settlements, or performance below
80% of dispatched energy.

Long-duration thermal storage (`ldts_stores.py`,
`ldts_dispatches.py`, `ldts_readings.py`, `ldts_campaigns.py`,
`ldts_reports.py`, schema v70) is dispatch operations for heat held
for days to months -- distinct from LDES contracts, which sell
long-duration electrical capacity, and from CSP thermal storage,
which buffers one solar field's steam cycle. A store declares its
medium, thermal capacity, separate charge/discharge power limits,
temperature envelope, standing loss and reserve floor, and must
hold at least twenty-four hours at full discharge to register.
Dispatches move stated heat over multi-day windows and confirm
second-person only while overlapping confirmed power fits the
direction limit, no opposite-direction dispatch is confirmed, and
the latest verified inventory leaves room to charge or heat above
reserve to discharge. Inventory readings verify second-person and
derive state of charge; seasonal campaigns steer one store across
a summer charge or winter discharge and complete only on verified
inventory meeting target. The inventory report batches held heat,
headroom, confirmed dispatch power and active campaigns in one scan
and exits 1 on missing, stale, below-reserve or over-committed
active stores.

Agrivoltaic water-energy nexus operations (`avnx_systems.py`,
`avnx_runs.py`, `avnx_balances.py`, `avnx_allocations.py`,
`avnx_reports.py`, schema v72) pair a dual-use site's irrigation
water with the energy that moves it -- distinct from the
dual-use plot ledger (schema v38), which tracks crops, light,
soil moisture and revenue but never pumping energy. A system
declares its water source, irrigation method, daily water
budget, storage, pump power, solar-share target and a
specific-energy ceiling in watt-hours per cubic metre. Pumping
runs derive specific energy and solar share from stated litres
and watt-hours, refuse energy past pump power over the
duration, and confirm second-person only while the day's
committed pumping fits the daily budget. Daily balances
snapshot storage, inflow, irrigation, rainfall and evaporation
against energy spent, verify second-person, and are the only
days reporting counts. Seasonal allocations cap water and
energy together with a minimum solar share, activate
second-person without overlap, and complete only once no
balance inside the window is unverified. The portfolio report
batches latest verified balance, trailing thirty-day totals,
confirmed pumping and the active allocation in one scan and
exits 1 on stale, over-budget, solar-missed, low-storage or
allocation-exceeded active systems.

Offshore wind O&M logistics (`ofl_bases.py`, `ofl_staging.py`,
`ofl_lifts.py`, `ofl_mobilisations.py`, `ofl_reports.py`, schema
v73) cover the shore side of offshore operations -- distinct from
the marine register, which tracks vessels, charters, transfers and
weather windows at sea, and from generic spare-part stock, which
knows nothing of ports or crane capacity. A base declares its
port, distance to the field, berths, warehouse and laydown area,
crane capacity and maximum draft, activates only with a
commissioned date and refuses retirement under an active
mobilisation or approved lift. Staging lots park major components
at the base with quantities, reservations, criticality and a
minimum available stock, refusing a unit the crane cannot lift.
Heavy lifts move one component onto one turbine at the served
site, gross load including rigging inside crane capacity, and
approve second-person on or before the lift date with the
forecast inside the stated wind limit. Mobilisations package a
campaign's technicians, vessel days, helicopter hours and budget,
refusing a package with no means of reaching the field and
overlapping active campaigns of the same kind from the same base.
The logistics report batches staged critical stock,
below-minimum lots, approved and trailing ninety-day completed
lifts, heaviest approved load and active mobilisation budget in
one scan and exits 1 on missing critical stock, below-minimum
lots, near-limit approved lifts or overrun mobilisations at
active bases.
Battery recycling traceability (`brec_passports.py`,
`brec_transfers.py`, `brec_lots.py`, `brec_assays.py`,
`brec_reports.py`, schema v74) follows one physical battery by
serial from retirement to recovered metal -- distinct from the
generic end-of-life batch ledger (schema v30), which weighs mixed
hardware lots and never follows one battery or its metal yields.
A passport fixes chemistry, nominal energy, mass and state of
health under a fleet-unique serial. Custody transfers chain named
parties continuously -- the sender must be the previous receiver,
only one transfer may be dispatched at a time, and receipt is
second-person. Processing lots run discharge, dismantle and
shred into a terminal hydromet, pyromet or direct-recycling stage
with mass only decaying between stages and no lot starting while
a transfer is dispatched. Element assays cap recovered metal by
theoretical content, lot output and the elements the chemistry
can yield, one live assay per element per lot, verifying
second-person. The trace report batches custody, lots and
verified recovery in one scan and exits 1 on quarantine, stale
dispatch, missing arrival or lot, or unproven recovery.
Geothermal brine lithium extraction (`glith_fields.py`,
`glith_batches.py`, `glith_assays.py`, `glith_products.py`,
`glith_reports.py`, schema v75) follows lithium from reservoir
brine to saleable compound -- distinct from the geothermal power
register, which follows wells and generation and never meters
brine chemistry, lithium yield or product mass. A field fixes
reservoir, technology, design flow, feed grade and recovery
target, with nameplate output derived rather than claimed.
Extraction batches cap recovered lithium by the feed content
derived from volume and grade and track spent brine returned
for reinjection; assays derive the magnesium-to-lithium ratio
that decides selective-extraction economics; product lots cap
contained lithium, via each compound's stoichiometric factor,
by what their verified batch recovered. The brine report
batches verified yield, reinjection, latest chemistry and
product balance in one scan and exits 1 on stale or missing
records, below-target recovery, poor reinjection, difficult
chemistry or long-stored product.
Pumped-hydro cavern operations (`phc_caverns.py`, `phc_units.py`,
`phc_movements.py`, `phc_inspections.py`, `phc_reports.py`,
schema v76) follow the water itself -- distinct from the generic
long-duration storage ledger, which tracks watt-hours in and out
of a unit but knows nothing of head, flow, cavern volume or
seepage, and from the hydrogen salt-cavern register, which stores
gas under pressure rather than water under head. A cavern fixes
geology, gross head, usable and dead volume, the operating level
band, maximum flow, depth and a seepage limit; current inventory
derives from the initial volume plus signed confirmed movements,
and potential energy from volume and head, so neither can be
typed into existence. Pump-turbine units declare rated and pump
power, maximum flow and both efficiencies, checked against the
hydraulic power the head and flow deliver, and active units
together stay inside the cavern maximum flow. Movements record
one pump, generate, makeup or drain run whose average flow,
volume, energy and implied efficiency must agree with the unit
and the band, confirming second-person only while the inventory
left behind stays inside that band. Inspections judge liner,
rock mass, penstock, gate, surge shaft and seepage against the
seepage limit and hydrostatic pressure, a fail shortening the
next due date. The cavern report batches inventory, realised
round-trip efficiency and the latest verified inspection in one
scan and exits 1 on a missing unit, out-of-band inventory,
overdue or failed inspection, seepage over the limit, stale
planned movements or weak realised efficiency.
Solar canopy parking operations (`scp_canopies.py`, `scp_bays.py`,
`scp_sessions.py`, `scp_inspections.py`, `scp_reports.py`,
schema v77) follow the generating roof over a car park --
distinct from the ground-mounted solar array register, which has
no bays beneath it, from the EV charging network, which has no
structure overhead, and from agrivoltaics, which shades crops
rather than vehicles. A canopy fixes structure, bay capacity,
covered area, generating capacity, clearance, tilt, azimuth,
snow and wind loads and drainage, with capacity density and area
per bay held in their physical bands. Bays are the numbered
spaces under it, dimensions fitted to their kind and only EV
bays carrying a standard-rating charger, never outnumbering the
canopy. Sessions record one stay whose vehicle fits the bay,
whose charged energy stays inside the charger rating and whose
solar share stays inside both the energy and the canopy
nameplate, confirming second-person. Inspections judge
structure, drainage, lighting, corrosion, electrical and snow
findings against a span/250 deflection limit and a ponding
limit, a fail shortening the next due date. The canopy report
batches bays, thirty-day occupancy, solar share and the latest
verified inspection in one scan and exits 1 on a missing bay,
overdue or failed inspection, stale recorded sessions or
chargers outrating the canopy.
Wind repowering operations (`wrp_projects.py`, `wrp_turbines.py`,
`wrp_works.py`, `wrp_assessments.py`, `wrp_reports.py`, schema
v78) follow the physical swap itself -- distinct from the generic
repowering ledger, which re-rates existing assets and prices
payback. A project fixes the site, grid export cap, baseline and
target energy, permit reference and target COD; approval is
second-person, needs new capacity beating old, and locks the
layout. Turbine rows check geometry and specific power inside
the cap, works drive turbine events in the same transaction,
and assessments judge noise, flicker, wake, bird/bat and grid
compliance against permit limits, verified second-person. The
report exits 1 on no uplift, overdue works, unverified or failed
assessments, missing verified noise, or a passed target COD.
Tidal lagoon operations (`tlag_lagoons.py`, `tlag_turbines.py`,
`tlag_sluices.py`, `tlag_cycles.py`, `tlag_reports.py`, schema
v79) impound rather than ride the current -- distinct from the
tidal-stream register. A lagoon fixes basin area, wall, mean
range, operating level band, export cap, design energy and
consent; approval is second-person and needs turbine capacity
plus sluice discharge that exchanges the tidal prism inside
half a tidal cycle. Turbines state a head band inside the level
span and lock at approval; only sluices claim discharge, fish
passes and locks claim none. Ebb and flood cycles move levels
the way their mode says and cap predicted and actual energy by
both the basin physics between the levels and the commissioned
nameplate over the window, closing second-person. The report
exits 1 on a passed target date, slow exchange, sluice
maintenance, stale cycles or low realisation.
payback but knows nothing of turbine positions, rotor geometry,
crane lifts or noise limits. A project fixes the site, grid
export cap, baseline and target annual energy, permit reference
and target commercial-operation date; approval is second-person
and needs a layout whose new capacity already beats the old, and
the layout then locks. Turbine rows state old machines on
existing foundations and new machines reusing, extending or
replacing one, with blade-tip clearance and specific power
checked and the new layout capped by the export limit. Works
sequence dismantling, foundations, crane lifts, cabling, grid
outage, commissioning and restoration inside the project window,
and completing a dismantle, lift or commissioning work moves its
turbine in the same transaction. Assessments judge noise, shadow
flicker, wake, bird/bat and grid compliance against permit
limits, the result agreeing with the figures, verified
second-person. The project report batches layout uplift, works
and consent state in one scan and exits 1 on no uplift, count
not reduced, overdue work, unverified or failed assessments,
missing verified noise, or a passed target COD.
Solar thermal district operations (`sdt_plants.py`,
`sdt_collectors.py`, `sdt_days.py`, `sdt_checks.py`,
`sdt_reports.py`, schema v80) follow the solar side of a
district-heating scheme -- distinct from the generic
district-heat register, which models networks, substations and
customer meters but knows nothing of collector aperture,
irradiation, stagnation or solar fraction. A plant fixes the
site, network reference, design supply/return regime, peak and
annual demand, target solar fraction, seasonal storage and
backup capacity; approval is second-person and needs a field
whose rating plus backup covers peak and storage holding a
twentieth of the targeted annual solar heat. Collector arrays
state aperture, rating, tilt, azimuth and efficiency, with
specific power banded and the live field capped at twice peak.
Day records close the heat balance -- solar plus backup plus
storage draw covering delivery with losses bounded -- with
solar heat ceiling-checked against aperture, irradiation and
efficiency. Checks judge stagnation, freeze protection,
glycol, pressure, leakage and insulation against their limits,
verified second-person. The plant report batches fraction,
field and check state in one scan and exits 1 on a below-target
fraction, unverified or failed or overdue checks, unverified
or stale days, or a maintenance-heavy field.
Floating wind mooring integrity operations (`fwm_units.py`,
`fwm_lines.py`, `fwm_surveys.py`, `fwm_checks.py`,
`fwm_reports.py`, schema v82) follow the station-keeping side of
a floating turbine -- distinct from the generic wind register,
which models turbines and production but knows nothing of
pretension, breaking load, scope or anchor drag. A unit fixes
the site, array reference, platform and anchor kinds, water
depth, rating, rotor and hub geometry, per-line design tension,
watch circle and planned line count; approval is second-person
and needs the full spread whose weakest line holds twice design
tension. Lines state kind, length, diameter, breaking load,
pretension and azimuth, with scope banded against depth and the
live spread capped at the planned count. Surveys close one date
with mean and peak tension, offset, heading, wave height and
wind, ceiling-checked against the weakest operating line, with
exceedances stored as evidence. Checks judge corrosion, fatigue,
abrasion, marine growth, anchor drag and tension-sensor drift
against their limits, verified second-person. The unit report
batches spread, tension and check state in one scan and exits 1
on a short spread, high tension, offset outside the watch
circle, unverified, failed or overdue checks, unverified or
stale surveys, or a maintenance-heavy spread.
Offshore substation and subsea export cable operations
(`oss_substations.py`, `oss_circuits.py`, `oss_joints.py`,
`oss_surveys.py`, `oss_checks.py`, `oss_faults.py`,
`oss_reports.py`, schema v83) follow the power ashore --
distinct from the tidal subsea-inspection register (device
cables) and the floating-wind mooring register
(station-keeping). A substation fixes platform kind, array and
export voltage, rating, water depth, distance to shore and
planned circuit count; approval is second-person and needs a
grid reference, the full planned live circuits and circuit
rating covering the substation rating. Circuits band route
length between the distance to shore and three times it and
match export voltage, energising second-person. Joints pin
chainage and depth, testing second-person. Burial surveys
ceiling-check surveyed length against the route, with exposed
or below-target burial stored as evidence. Thermal checks
judge conductor temperature and load against limit and
assessed rating, verified second-person. Faults cap lost
capacity at the circuit rating and need a tested repair splice
installed since the fault before repair can be marked. The
substation report batches circuit, survey, check and fault
state in one scan and exits 1 on short or under-capacity
circuits, open faults, exposed, unverified or stale surveys,
unverified, failed or overdue checks, or a maintenance-heavy
spread.
PV module end-of-life recycling operations (`pvre_plants.py`,
`pvre_lines.py`, `pvre_batches.py`, `pvre_runs.py`,
`pvre_certs.py`, `pvre_reports.py`, schema v84; v83 reserved by
the parallel round) follow retired modules through a
material-recovery plant -- distinct from battery recycling,
second-life reuse and PV manufacturing. A plant fixes the site,
permit, design intake, storage envelope, recovery target and
hazardous cap; approval is second-person and needs operating
dismantling capacity covering design intake. Lines state kind,
daily capacity and heaviest accepted module, with the live
fleet capped at twice design intake. Intake batches state
source, module chemistry, count, mass and declared hazardous
fraction, accepted second-person and closed as processed only
once verified runs cover ninety-five percent of intake. Runs
close the mass balance into glass, silicon, silver and copper
yields beside hazardous fraction and residue, each yield
banded against module composition and the hazardous share
capped by the plant. Certificates certify one material to one
buyer and never exceed verified recovered mass of that
material. The plant report batches line, batch, yield and
certificate state in one scan and exits 1 on quarantined
batches, unverified runs, unconfirmed certificates,
below-target recovery, above-cap hazardous share, a
maintenance-heavy fleet, or stale verified runs.
Grid thermal energy storage operations (`gtes_units.py`,
`gtes_cycles.py`, `gtes_audits.py`, `gtes_checks.py`,
`gtes_tests.py`, `gtes_reports.py`, schema v85) follow
molten-salt and sensible-heat stores charged from surplus
generation and discharged back to the grid -- distinct from
LDES contracts, district-heat stores and CSP salt loops. A
unit fixes medium, nameplate capacity, charge and discharge
rates, the hot/cold envelope, the daily heat-loss cap and the
round-trip target, with nameplate duration at either rate
inside two to two hundred hours; approval is second-person
and operating needs the latest decided insulation check
passed. Cycles cap charged and discharged heat at nameplate,
discharge at charge, and implied average leg power at the
unit rates. Heat-loss audits derive standing loss per day
from a hold test against the unit cap. Insulation checks
decide pass or fail second-person, a pass only on sufficient
coverage, few defects and a cool shell. Capacity tests prove
discharged heat against nameplate. The unit report batches
cycle, audit, check and test state in one scan and exits 1
on unverified or undecided records, a failed latest check,
below-target round trip, above-cap heat loss, low tested
capacity, or stale verified cycles or audits.
Guarantees-of-origin registry and portfolio carbon accounting
(`go_accounts.py`, `go_issuances.py`, `go_movements.py`,
`go_statements.py`, schema v86; v85 reserved by the parallel
round) track one certificate per MWh from issuance to transfer
or cancellation -- distinct from the carbon credit registry
(tCO2e serials), corporate PPA contracting (the energy
contract) and community solar (subscriber allocations). An
account fixes holder, scheme, expiry window and grid/residual
emission factors, one live account per holder and scheme.
Issuance certifies a metered vintage at one site under a
contiguous serial block that never overlaps a live block in the
scheme, with the meter/vintage pair issued at most once and
expiry derived from the account window. Transfers and
cancellations draw on the same issued balance, recorded
movements reserving balance like confirmed ones, so no MWh is
transferred and cancelled or claimed twice; cancellations name
beneficiary, purpose and a reporting year inside the
vintage-to-expiry window. Audit statements derive period
quantities and avoided/residual emissions from the same rows.
The account report batches expiry, verification, movement and
statement state in one scan and exits 1 on expired or
soon-expiring live balance, unverified issuances, unconfirmed
movements, or a stale statement.
Wave-energy converter arrays (`wec_devices.py`,
`wec_moorings.py`, `wec_pto.py`, `wec_pto_tests.py`,
`wec_survival.py`, schema v87) register moored generation
devices -- distinct from tidal stream (rotor in a current, no
survival sea state), tidal lagoons (impoundment and sluices)
and offshore substations (export plant). A device fixes site,
array position, conversion principle, rating, capture width,
depth and the operating/survival Hs envelope, one live hull per
position; approval is second-person and needs an installed
mooring line, no failed line and an active PTO system.
Moorings carry line and anchor type, design load, pretension
below it and an inspection date inside five years, installed
second-person; a failed line blocks approval and return from
maintenance until retired, and the last installed line cannot
retire under a generating device. PTO systems fix the pressure
envelope -- relief above rated by at most half, hydraulic
plant naming fluid and accumulator -- one active per device.
PTO tests measure an active system inside the operating
envelope, electrical inside absorbed and rating, peak inside
relief, with efficiency and outcome derived and verification
second-person. Survival events enter at the survival
threshold (only drills rehearse below it), one open per
device, exit second-person with duration derived. The array
report batches mooring, PTO, test and survival state in one
scan and exits 1 on a working device missing station-keeping
or conversion, overdue inspection, unverified, stale or
failed latest test, or a survival entry open over a fortnight.
Solar forecasting and the irradiance sensor network
(`solcast_stations.py`, `solcast_calibrations.py`,
`solcast_runs.py`, `solcast_scores.py`, `solcast_alerts.py`,
`solcast_reports.py`, schema v88; v87 reserved by the parallel
round) run the forecasting-grade sensor fleet -- distinct from
weather observations (the measured resource record), asset
telemetry, plant-output forecasting and soiling campaigns. A
station fixes one sensor at one site and orientation with its
geometry, sampling interval, accuracy class and calibration
cadence, one live station per site, kind and orientation;
approval is second-person and needs a verified passing or
conditional calibration covering the date, and returning from
suspension re-checks that cover. Calibrations record signed drift
and uncertainty against a named reference, the result agreeing
with the numbers (pass inside five percent drift and three
percent uncertainty), expiry derived one station interval out,
verified second-person. Forecast runs are one model issue over
one stepped valid window of at most seven days with a coherent
peak/mean/clear-sky summary, published second-person and never
overlapping a published run of the same model. Accuracy scores
close a published run with error statistics checked against each
other (RMSE at least MAE, bias inside MAE, samples inside steps,
coverage inside samples), one live score per run, grade derived
from MAPE and persistence skill. Nowcast alerts raise a signed
irradiance change whose sign agrees with its kind over at most
forty-eight hours, one open alert per station and kind,
acknowledged then cleared second-person. The station report is
one batched grouped scan and exits 1 on an active station with
lost or expiring calibration cover, an unverified calibration,
an unscored published run, an open critical alert, or mean
verified MAPE above twenty-five percent.
The scenario layer (`tests/test_scenario_*.py`) sits above the
register modules and below no production code at all: it drives
the CLI exactly as an operator does and asserts that value is
conserved across register boundaries. Money crosses from metering
through settlements into billing periods without appearing or
vanishing; energy crosses from generation periods into bill
credits and from dispatch plans into the state-of-charge report;
cover crosses from policies into claims and stays committed after
settlement. Segregation of duties is likewise a cross-register
property -- creator, confirmer, allocator, settler, investigator
and claim decider are distinct hands -- and the scenarios pin it
at each hand-off, including that a refused step writes nothing.
Because scenarios seed only through public commands, they also
guard the composition of the CLI surface itself: a renamed flag
or a changed payload shape breaks a workflow, not just a unit.

## Scale and robustness layer

Above the scenario layer sit the scale and robustness suites
(`tests/test_scale_*.py`, `tests/test_robustness_*.py`), which pin
behaviour the one-row-at-a-time register tests cannot see. The
scale suites seed operator-sized data -- hundreds of bulk meter
readings, a sixty-site fleet, a month of quarter-hour telemetry
and hourly weather -- and assert that listing, search, capacity
roll-up and report aggregation stay exact (bucket sums conserve
against report totals, energy conserves across intervals) inside
generous timing bounds that exist to catch pathological
regressions, not to benchmark. The robustness suites attack the
input seams every value crosses: hostile and unicode names stored
literally, LIKE wildcards that must not widen a search, absurd
magnitudes refused as validation instead of crashing conversion,
corrupt exchange files refused whole, and concurrent writers on
separate connections serialising through SQLite's busy timeout
with exactly one winner per code and whole-transaction rollback,
audit rows included. No production code or schema changes ride
along: the layer only proves properties the existing design
already claims.

## Module-layout layer

Round 96 is a layout-only quality pass with no schema change
(still v76) and no behaviour change. Eleven migration range
modules had grown past 500 lines; each now keeps its first
versions in place and moves the rest verbatim into smaller range
modules (`migrations_final_26_29.py`, `migrations_recent_35.py`,
`migrations_latest_60_61.py` and their siblings), concatenating
them back under the existing export name. The registry
fingerprint captured at v0.93.0 proves the statement sequence is
byte-for-byte unchanged, and no module in the package now
exceeds 500 lines.

The same pass deleted seven unreachable duplicate modules left
behind by parallel splits -- `secondlife_grades.py`,
`secondlife_grading.py`, `secondlife_contracts.py`,
`secondlife_claims.py`, `fpv_gear.py`, `fpv_moorings.py` and
`cli_vpp_market.py` (2,252 lines). Each duplicated a canonical
implementation (`secondlife_packs.py` / `secondlife_modules.py`,
`secondlife_commercial.py`, `secondlife_warranty.py`,
`fpv_equipment.py`, and the `cli_vpp.py` / `cli_vpp_ops.py`
registrars) and nothing imported the copy, so it could only
diverge. Three guards keep the layout honest:
`tests/test_module_layout.py` (500-line cap, every module
reachable from the CLI, package init or tests, no exact
duplicate function bodies beyond allowlisted thin status
wrappers), `tests/test_canonical_surfaces.py` (re-exports are
the identical objects, command surface pinned at 440 groups
and 2,062 leaves) and `tests/test_migration_submodules.py`
(moved chunks are exact slices of their aggregators). When a
parallel split produces two copies of one seam, the merge keeps
the reachable one and deletes the other in the same change.

Enhanced geothermal stimulation (`egs_wells.py`, `egs_stages.py`,
`egs_monitors.py`, `egs_seismic.py`, `egs_flow_tests.py`,
`egs_reports.py`, schema v90; v89 reserved by the parallel
round) is the reservoir-creation register for hot dry rock --
distinct from geothermal plants (`geo_*`, a producing
hydrothermal field), geoheat (`geoheat_*`, shallow ground-source
heat-pump boreholes) and desalination brine (`des_brine`). A
well fixes one injector, producer or monitor borehole with its
reservoir interval inside drilled depth and a pressure/rate
envelope (exactly zero rate for monitors); approval and
retirement are second-person. Stimulation stages are the planned
pumping programme judged against that envelope, one pumping at a
time, closed second-person. Monitor arrays fix a detection
threshold; seismic events cannot be claimed below it, quality
agrees with location uncertainty, and the green/amber/red
traffic light is derived from magnitude alone. Flow tests agree
in kind with the well role and derive their
injectivity/productivity index and grade from rate and pressure.
The well report batches stage, seismicity, flow-test and monitor
cover in grouped queries and exits 1 on the concern set.

Offshore foundation scour protection (`ofs_foundations.py`,
`ofs_surveys.py`, `ofs_rock.py`, `ofs_cables.py`,
`ofs_reports.py`, schema v91) is the fixed-bottom seabed
register -- distinct from floating mooring integrity (`fwm_*`,
anchored platforms with no foundation to undermine) and
offshore logistics (`ofl_*`, port capacity and campaigns). A
foundation fixes one turbine position with its water depth,
pile diameter and embedment (exactly zero for gravity bases),
design scour allowance and protection radius; approval and
retirement are second-person. Surveys measure pit depth,
extent, exposed pile and remaining coverage, with severity
derived against the allowance and verification second-person.
Rock placements must agree on placed density, two-stone layer
thickness and stone stability in the tidal current before a
vessel sails, one placement under way per foundation, closed
second-person. Cable protections guard the cable approach
with kind/burial agreement. The foundation report batches
survey, rock and cable aggregates in grouped queries and
exits 1 on the concern set.

Green-steel hydrogen DRI (`dri_shafts.py`, `dri_supplies.py`,
`dri_lots.py`, `dri_safety.py`, `dri_reports.py`, schema v93)
is the direct-reduced-iron register -- distinct from hydrogen
production and storage (`hydrogen_*`, hydrogen made and sold
as a product), the hydrogen network (`h2net_*`, pipelines and
caverns moving hydrogen between sites) and e-fuels
(`efuels_*`, liquid fuels synthesised from hydrogen and
captured carbon): here hydrogen is consumed inside the shaft
as the reductant and the product is iron. A shaft fixes one
reduction shaft with its feed kind, daily capacity, the
temperature ceiling that feed tolerates and the
hydrogen-fraction window of the reducing gas; approval and
retirement are second-person. A supply train fixes one
electrolyser, pipeline, storage or blend header with its
delivery capacity, source purity floor, delivery-pressure
floor and reserve hours. A quality lot assays one lot of
reduced iron from one shaft fed by one supply train of the
same site, with the prime/standard/offspec/reject grade
derived from metallization, carbon, gangue and fines and
specific hydrogen consumption checked for plausibility;
verification is second-person. Safety checks measure leak,
ingress, refractory, relief, purge and e-stop readings
against limits in each kind's direction. The shaft report
batches lot, safety and supply-cover aggregates in grouped
queries and exits 1 on the concern set.
Direct air capture sorbent plant (`dac_contactors.py`,
`dac_regenerations.py`, `dac_purity.py`, `dac_ageing.py`,
`dac_reports.py`, schema v94; v93 reserved by the parallel
round) is the ambient-air capture register -- distinct from CCUS
(`ccus_*`, point-source capture on a concentrated stream with
solvent stocks, transport, injection and storage monitoring).
A contactor fixes one solid-sorbent bed with its regeneration
mode, mass, frontal area and air flow (face velocity derived),
nominal capture capped against sorbent mass, a temperature
ceiling agreeing with the sorbent kind and a purity floor;
approval and retirement are second-person. Regeneration cycles
must agree with the bed's mode and with the pressure, steam and
temperature envelope that mode implies, and derive recovery,
specific energy and pass/fail. Purity assays derive the
composition remainder, grade and floor result; ageing assays
derive retention and health, with samples past design cycle
life grading replace. The contactor report batches cycle,
purity and ageing scans grouped by contactor and exits 1 on
the concern set.

Sustainable aviation fuel e-kerosene plant (`saf_trains.py`,
`saf_feedstock.py`, `saf_batches.py`, `saf_assays.py`,
`saf_reports.py`, schema v95) is the jet-fuel synthesis
register -- distinct from e-fuels ammonia/methanol, green
hydrogen production and direct air capture. A train fixes one
synthesis route with its catalyst pairing, temperature ceiling
and yield floor, and the route caps blend share; approval and
retirement are second-person. Feedstock lots carry per-kind
purity floors and carbon caps with usable quantity and fossil
saving derived. Batches must draw on an active train and an
approved lot at the same site, and derive yield, specific
energy, the certified/blend-only/off-spec grade from the
measured fuel specification, blend eligibility as the lesser
of grade and route caps, and result against the train floor.
Assays re-derive grade and blend from stored-fuel evidence,
one live assay per batch. The train report batches batch and
assay scans grouped by train and exits 1 on the concern set.
Industrial heat-pump fleet (`ihp_units.py`, `ihp_loops.py`,
`ihp_runs.py`, `ihp_refrigerant.py`, `ihp_reports.py`, schema
v96; v95 reserved by the parallel round) is the machine
register -- distinct from district heating (network delivery),
geoheat (borehole fields), long-duration thermal storage and
building retrofit. A unit fixes source kind, refrigerant and
compressor with rated heat and power (rated COP derived), a
source/sink temperature envelope whose sink ceiling agrees
with the refrigerant, and a promised minimum COP; approval
and retirement are second-person. Loops are the one live
source and sink circuit per unit, medium agreeing with the
side, supply inside the envelope, capacity and velocity
derived and gated. Performance runs measure heat against
electricity plus auxiliaries inside the envelope and under
nameplate caps, deriving COP, lift, efficiency grade and an
exact pass/fail against the promise; seasonal COP is
energy-weighted over verified runs. Refrigerant checks
derive leak share and tight/watch/repair health. The unit
report batches loop, run and check scans grouped by unit and
exits 1 on the concern set.

Green cement kiln electrification (`gck_lines.py`,
`gck_fuel.py`, `gck_batches.py`, `gck_checks.py`,
`gck_reports.py`, schema v97) is the kiln register -- distinct
from carbon capture (captured carbon dioxide handling),
green-steel direct reduction (hydrogen shaft furnaces) and
building retrofit. A line fixes kiln and heating kind, rated
clinker output and electric power (specific electric energy
derived), a burning-temperature ceiling agreeing with the
heating kind, and minimum-electric-share and
maximum-carbon-intensity promises; approval and retirement are
second-person. Alternative-fuel lots carry per-kind moisture,
chlorine and calorific envelopes with usable quantity, usable
energy and fossil share derived. Clinker batches must draw on
an active line and an approved lot of the same line, count
process, fuel and electricity carbon dioxide, and derive total
emissions, intensity, the low-carbon/transitional/
conventional/off-spec grade (quality window overriding),
electric share and an exact pass/fail against both promises.
Emissions checks derive clean/watch/breach stack health. The
line report batches lot, batch and check scans grouped by line
and exits 1 on the concern set. The same round consolidates
eleven hand-written recorded/verified/void setters onto
`entity_setters.verified_status_setter`, five private
`require_range` copies onto `validate.range_checker`, eight
open/active parent guard pairs onto `entity.status_guard`, and
the
DAC/SAF/heat-pump report grouping and age helpers onto
`batchfetch.grouper` and `timeutil.age_checker`; stable error
codes and messages are unchanged.
Maritime green-corridor bunkering (`gcb_terminals.py`,
`gcb_parcels.py`, `gcb_calls.py`, `gcb_safety.py`,
`gcb_reports.py`, schema v98; v97 reserved by the parallel
round) is the fuel point on the quay -- distinct from offshore
marine port calls, the hydrogen pipeline network and SAF
synthesis. A terminal fixes one fuel, its delivery mode with
storage and rate caps, a carbon ceiling and purity floor per
fuel, and a berth draft limit; approval and retirement are
second-person. Parcels derive green/transition/off-spec grade
and result against the terminal's promises, remaining quantity
derived from calls. Vessel calls draw on one approved parcel
under exact rate, draft, capacity and remaining gates, deriving
delivered energy, carbon grade, fill and rate. Safety checks
derive sound/watch/stop health with ammonia-tightened bands.
The terminal report batches parcel, call and check scans
grouped by terminal and exits 1 on the concern set.
Data-centre waste-heat recovery (`dcw_plants.py`,
`dcw_exchangers.py`, `dcw_runs.py`, `dcw_water.py`,
`dcw_reports.py`, schema v99) is the capture point inside the
hall -- distinct from district heating beyond the hall wall,
industrial heat pumps lifting heat with a refrigerant cycle
and building retrofit at the receiving end. A plant fixes its
heat source and sink, rated recovery, loop flow cap and
supply/return/efficiency promises, with envelope caps per
source; approval and retirement are second-person. Exchangers
derive prime/standard/degraded grade and service result.
Delivery runs draw on one approved exchanger under exact
flow, temperature, rating and IT-load gates, deriving
recovered power and energy from flow and lift, recovered
share of IT load and A-D efficiency grade. Water checks
derive sound/watch/stop health with immersion-tightened
bands. The plant report batches exchanger, run and check
scans grouped by plant and exits 1 on the concern set.
CO2-cured concrete plant (`ccon_chambers.py`, `ccon_lots.py`,
`ccon_batches.py`, `ccon_checks.py`, `ccon_reports.py`, schema
v100; v99 reserved by the parallel round) is the cure itself --
distinct from green cement kiln electrification (making the
clinker) and CCUS (storing captured CO2 in a reservoir). A
chamber fixes one product and chamber mode with capacity and
concentration caps, a supply purity floor and minimum uptake
and strength promises; approval and retirement are
second-person. Supply lots derive premium/standard/off-spec
grade and result against the chamber's floor, remaining
quantity derived from batches. Batches draw on one approved
lot under exact capacity, concentration and remaining gates,
deriving mineralised uptake, uptake per cubic metre,
efficiency and strength grade, with pass/fail on the exact
uptake ratio. Chamber checks derive sound/watch/stop health
with sealed-tightened bands. The chamber report batches lot,
batch and check scans grouped by chamber and exits 1 on the
concern set.
Offshore hydrogen production (`ohp_platforms.py`,
`ohp_stacks.py`, `ohp_runs.py`, `ohp_marine_checks.py`,
`ohp_reports.py`, schema v101) is electrolysis at sea --
distinct from onshore hydrogen production, the hydrogen network
(moving hydrogen made elsewhere), marine operations (vessels and
charters) and offshore substations (exporting electricity, not
molecules). A platform fixes one kind and power source with
depth, deck-power and export-pressure caps, a rate ceiling its
deck power could credibly make and minimum efficiency and purity
promises; approval and retirement are second-person. Stacks
derive prime/standard/degraded grade and result against the
platform's promise. Runs draw on one approved stack under exact
rated-power, rate, pressure, unity and stoichiometric gates,
deriving LHV efficiency, specific energy, export share, intake
per kilogram and A-D grade, with pass/fail on the exact
efficiency ratio. Marine checks derive sound/watch/stop health
with floating-tightened bands. The platform report batches
stack, run and check scans grouped by platform and exits 1 on
the concern set.
EV battery-swap station network (`bswap_stations.py`,
`bswap_lots.py`, `bswap_swaps.py`, `bswap_checks.py`,
`bswap_reports.py`, schema v102; v101 reserved by the
parallel round) is the exchange itself -- distinct from EV
charging/V2G (the vehicle waits on a cable), second-life
packs (retired packs reused stationary) and the gigafactory
(making new cells). A station fixes one vehicle kind and swap
mode with bay and pack-slot caps, turnaround floors and
ready-charge/health promises; approval and retirement are
second-person. Pack lots derive premium/standard/off-spec
grade and result against the station's floor, remaining
packs derived from swaps. Swaps draw one pack from one
approved lot under exact remaining, lot-health and
already-ready gates, deriving charge gain, energy handed
over and turnaround grade. Safety checks derive
sound/watch/stop health with robotic-tightened bands. The
station report batches lot, swap and check scans grouped by
station and exits 1 on the concern set.
Perovskite tandem pilot-line operations (`ptan_lines.py`,
`ptan_runs.py`, `ptan_batches.py`, `ptan_checks.py`,
`ptan_reports.py`, schema v103) is the pilot proof of a
tandem stack -- distinct from PV manufacturing (`pvm_*`:
conventional modules at factory scale) and PV recycling
(`pvre_*`: material recovery from retired modules). A line
fixes one bottom cell and coating method with width,
throughput and uniformity caps, yield floors and efficiency
target floors; approval and retirement are second-person.
Coating runs derive yield, grade and result against the
line's promises. Batches draw on one verified run under
exact run-yield gates, deriving efficiency from Voc, Jsc and
fill factor and its A-D grade against target. Stability
checks derive degradation and sound/watch/stop health with
stress-tightened bands. The line report batches run, batch
and check scans grouped by line and exits 1 on the concern
set.
Green ammonia shipping corridor terminals
(`nh3_terminals.py`, `nh3_spheres.py`, `nh3_calls.py`,
`nh3_checks.py`, `nh3_reports.py`, schema v104; v103
reserved by the parallel round) are the cargo ends of the
corridor -- distinct from e-fuels production (synthesising
the ammonia), green-corridor bunkering (fuelling the ship
itself) and the hydrogen terminal (liquid hydrogen). A
terminal fixes one corridor role and transfer mode with
berth/rate caps, storage per berth and purity/water
promises; approval and retirement are second-person.
Storage spheres derive premium/standard/off-spec grade and
result against the terminal's promises, remaining inventory
derived from calls. Loading calls draw on one approved
sphere under exact remaining and purity gates, deriving
loading rate, A-D grade and result. Safety checks derive
sound/watch/stop health with marine-arm-tightened bands.
The terminal report batches sphere, call and check scans
grouped by terminal and exits 1 on the concern set.
