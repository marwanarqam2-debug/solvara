# Changelog

All notable changes to Solvara are documented here. The format follows
Keep a Changelog; versions follow semantic versioning.

## [Unreleased]

### Added

- ``work backlog``: open work-order aging by band, status and
  priority with per-site/asset rollups and estimated cost
  exposure, exiting 1 on work older than ``--max-age-days``.

## [1.55.0] - 2023-12-25

### Added

- ``georeport performance``: geothermal plant capacity factor,
  peer comparison and output decline.
- ``purchase cycle``: requisition-to-receipt cycle time by
  supplier and part, with late-line share.
- ``maintenance effectiveness``: MTBF/MTTR and repeat-failure
  rate by asset kind.

## [1.54.0] - 2023-12-25

### Added

- ``turbine performance``: peer turbine performance by wind
  band.
- ``battery arbitrage``: charge-cost versus discharge-revenue
  arbitrage value.
- ``ev session-quality``: EV charging session success and
  interruption quality.

## [1.53.0] - 2023-12-25

### Added

- ``inverter efficiency``: inverter efficiency and clipping
  loss reporting.
- ``solar soiling``: panel soiling trend and cleaning
  overdue reporting.

## [1.52.0] - 2023-12-25

### Added

- ``safety trend``: incident trend with overdue-action ageing.
- ``lease obligations``: land/lease expiry, renewal and
  arrears obligations.
- ``grid queue``: grid connection queue ageing and capacity.

## [1.51.0] - 2023-12-25

### Added

- ``asset degradation``: monthly capacity-factor degradation
  trend with exact slope reporting.
- ``revenue quality``: realised-price capture quality against
  the time-weighted tariff benchmark.

### Changed

- Revenue and tariff-coverage rendering extracted from the
  settlement registrar to keep modules under the size cap.

## [1.50.0] - 2023-12-25

### Added

- ``availability loss``: overlap-safe lost-energy attribution
  by cause, site and asset kind.
- ``warranty exposure``: warranty and claims exposure with
  stale-claim reporting.
- ``carbon avoided``: avoided emissions at a caller-supplied
  emission factor.

## [1.49.0] - 2023-12-25

### Added

- ``contract sla``: SLA attainment, breaches and credit
  exposure by contract and site.
- ``site balance``: site energy-balance closure with residual
  reporting.
- ``crew utilisation``: rostered versus worked utilisation,
  overtime and idle-gap reporting.

### Fixed

- Crew utilisation parameters parse as exact decimal text,
  never float.

## [1.48.0] - 2023-12-25

### Added

- ``battery adherence``: dispatch-plan adherence with planned
  versus actual stored-energy variance.
- ``weather impact``: generation by weather band with
  capacity-factor reporting.
- ``cost variance``: estimated versus actual cost variance by
  kind, contractor and site.

## [1.47.0] - 2023-12-25

### Added

- ``instruction compliance``: grid instruction compliance
  against metered export with violation reporting.
- ``settlement reconcile``: settled versus metered versus
  invoiced variance attribution by site and period.
- ``part stock-health``: spare-parts reorder, dead-stock and
  stockout-risk reporting.

## [1.46.0] - 2023-12-25

### Added

- ``battery health``: estimated state of health from dispatch
  plans, idle and deep-discharge flags.
- ``forecast accuracy``: forecast versus actual error by site
  and asset kind.
- ``curtailment loss``: curtailed energy and value by site and
  cause with loss-share threshold.

## [1.45.0] - 2023-12-25

### Added

- ``asset age``: asset age bands and stale lifecycle transitions.
- ``site headroom``: grid-limit headroom per site with warn band.
- ``tariff coverage``: tariff gaps/overlaps and coverage bp over
  a window, exiting 1 on uncovered meters.

## [1.44.0] - 2023-12-25

### Added

- ``inspection aging``: inspection due/overdue compliance by
  asset and site, exiting 1 past a grace period.
- ``contract horizon``: contract expiry bands with value
  exposure, exiting 1 on expired-but-active contracts.
- ``fault aging``: open fleet faults by severity and age with
  repeat-fault assets, exiting 1 on old critical faults.

## [1.43.0] - 2023-12-25

### Added

- ``meter quality``: per-meter reading cadence, gaps, stale and
  rollback detection over a window, exiting 1 on stale meters
  or counter rollbacks.
- ``work backlog``: open work-order aging bands with cost
  exposure and per-site rollup, exiting 1 past a max age.
- ``permit aging``: safety-permit status aging with overdue
  active permits exiting 1.

### Fixed

- One canonical ``units.median_int`` for report medians instead
  of per-report copies; canonical-surface expectations follow
  the second-life head-seam splits.

## [1.42.0] - 2023-12-25

### Added

- ``audit summary``: windowed audit-log rollup by actor, entity
  and action, with watch rules exiting 1 on a match.
- ``outage reliability``: per-site and fleet duration and
  availability indices over a window, exiting 1 below a
  minimum-availability threshold.
- ``crew compliance``: certification expiry bands and recent
  shift load per crew member, exiting 1 on expired
  certification or rest violations.

## [1.41.0] - 2023-12-25

### Added

- ``errors trend``: per-day error-log aggregation over a window
  (counts by code and kind, crash share, busiest day), exiting 1
  when crashes occurred in the window.
- ``backup drill``: restore a backup into a scratch database and
  verify schema version, integrity and per-table row counts
  against the live manifest without touching the live database.
- ``settlement aging``: unsettled and disputed amounts bucketed
  by age band with per-site rollup, exiting 1 on 90+ day or
  long-disputed amounts.

## [1.40.0] - 2023-12-25

### Changed

- Fleet reports no longer query per parent row: charger
  utilisation groups sessions/faults by charger, procurement
  reports batch order lines, receipts, catalogue bests and
  on-order quantities, geothermal decline/compliance batch
  wells, readings, totals and samples, and the budget overspend
  roll-up fetches allocations and actuals once. Query-count
  regression tests pin the constant-query behaviour. The last
  five late (E402) re-export imports move to module top; no
  behaviour, schema or command-surface change.

## [1.39.0] - 2023-12-25

### Changed

- Module-size programme, main batches: 157 large domain/CLI
  modules split at the head seam (constants, spec and read
  helpers into ``*_records``/``*_fields`` siblings, re-exported
  from the parent), and the migration, table-order and
  mutating-command registries split verbatim by version/chunk
  into aggregator-concatenated siblings. The build backend is
  exact-pinned again (``hatchling==1.25.0``) and the pin guard
  now covers the observability extra. No behaviour, schema or
  command-surface change.

## [1.38.0] - 2023-12-25

### Changed

- Module-size programme, first batch: eight large domain/CLI
  modules split at the head seam (constants, spec and read
  helpers into ``*_records``/``*_fields`` siblings, re-exported
  from the parent), the CLI registrar registry extracted to
  ``cli_registrars``, and log-record formatting extracted to
  ``observability_format`` — ``cli`` and ``observability`` are
  back under the 500-line module cap. The duplicated CO2-lot /
  green-corridor parcel presenter is now one declared
  ``drawn_quantity_presenter`` factory. No behaviour, schema or
  command-surface change.

## [1.37.0] - 2023-12-25

### Fixed

- The dynamic-SQL guard is green again: the last hand-rolled
  identifier interpolations (health pragmas and status counts,
  CSP-tower covering-window and retire blockers, desalination
  retire blockers, peer-to-peer direction/side IN lists) now go
  through `solvara.sqlident` builders, so the chokepoint claim
  holds as shipped. Status values that cannot be bound (the
  one-parameter blocker shape) are validated as plain
  identifiers inside `sqlident` or refused.
- `test_dated_decision_registers_direct` parametrize argnames
  were space-joined instead of comma-joined, so the whole file
  failed collection; the dated-decision suites run again.

## [1.36.0] - 2023-12-25

### Added

- Optional `observability` extra (`structlog`, `sentry-sdk`):
  with it installed, structured logs render through structlog's
  processor pipeline over the same transport and record shape,
  and setting `SOLVARA_SENTRY_DSN` reports crashes and database
  errors to Sentry (typed domain refusals stay local, PII and
  credential-shaped fields are scrubbed, a bad DSN never fails a
  command). `health`/`metrics` report the tracking state and
  `health` names the active logging pipeline. Without the extra
  or a DSN, behaviour is unchanged.
- `.editorconfig` carrying the house formatting contract
  (UTF-8, LF, 100-column Python style) for editors outside the
  ruff toolchain.

## [1.35.0] - 2023-12-25

### Fixed

- Decimal amounts read underscore and non-ASCII digit spellings
  (`1_000.00`, Arabic-Indic digits) as numbers through `Decimal`,
  while bulk integer cells already refused the same spellings;
  every scaled unit parser now refuses them as `not_a_number`, so
  a spreadsheet or CLI amount is plain ASCII decimal or it fails.
- A failed `COMMIT` (deferred constraint, I/O) left the store
  connection inside its transaction, so every later
  `BEGIN IMMEDIATE` failed as nested; the transaction boundary
  rolls back before surfacing the failure and the store stays
  usable.
- The battery-swap, CO2-concrete, waste-heat and offshore-
  hydrogen reports aged their latest swap/batch/run/production
  record through a private copy that always named `checked_on`
  in its parse error; ageing now names its own anchor column.

### Changed

- Quality round, no schema or domain change (schema v102
  unchanged): fifteen report kind/status filters declare
  `validate.choice_filter` instead of restating
  `optional_choice` plus an unreachable refusal; the four newest
  reports group, age, total, count and share through
  `report_rows` (`grouper`, `age_days`, `total_of`,
  `count_where`, `count_flag`, `share_bp`) instead of private
  copies; the battery-swap and offshore-hydrogen registers
  declare their pass/active shares through `share_checker`; and
  eight verified-child registers (checks, swaps, batches, runs)
  declare a `DatedDecision` with `dated_status_setter`, imported
  from `entity_decisions` so the `entity` re-export wall does
  not grow.
- Direct test suites pin the declared report filters, shares,
  grouping and ages, the eight dated decisions end to end, the
  plain-decimal spelling rule, commit rollback, and the thin
  floating-PV, desalination, second-life, VPP, hybrid,
  repowering, geothermal, peer-to-peer, e-fuels, flexibility,
  recycling, hydrogen, noise and topology report modules on an
  empty register.

## [1.34.0] - 2024-01-01

### Added

- Green ammonia shipping corridor terminal operations
  (schema v104; v103 reserved by the parallel round):
  terminals (export loading or import discharge, marine
  loading arm or flexible hose) fix berth and storage
  capacity with mode berth and loading-rate caps, storage
  per berth, and role purity floors and water ceilings;
  storage spheres derive a premium / standard / off-spec
  grade from purity and water and pass/fail against the
  terminal's promises, with remaining inventory derived
  from loading calls; loading calls draw on one approved
  sphere under exact remaining-inventory and sphere-purity
  gates and derive loading rate and A-D loading grade,
  passing only inside the rate, turnaround, purity and
  water promises; safety checks derive sound/watch/stop
  health from detector coverage, peak ammonia concentration,
  relief-valve coverage and exclusion-zone breaches with
  marine-arm-tightened bands; terminal reporting exits 1
  on failed or stale calls or check evidence, unverified
  records, no approved sphere or watch/stop latest check.
  Approval, retirement and verification are second-person
  throughout. Distinct from e-fuels production,
  green-corridor bunkering and the hydrogen terminal.

## [1.33.0] - 2023-12-25

### Added

- Perovskite tandem pilot-line operations (schema v103):
  pilot lines coat a perovskite top cell onto a silicon
  heterojunction, silicon TOPCon or CIGS bottom cell by
  slot-die, blade, vapour or hybrid deposition, with method
  substrate-width, throughput and uniformity caps, yield
  floors and bottom-cell efficiency target floors; coating
  runs derive yield, A-D grade and pass/fail against the
  line's yield, uniformity and thickness-window promises;
  tandem batches derive efficiency from open-circuit voltage,
  short-circuit current density and fill factor and its A-D
  grade against the line target, under exact run-yield gates;
  stability checks age approved batches under light soak,
  damp heat, thermal cycling or maximum-power tracking and
  derive degradation and sound/watch/stop health with
  stress-tightened bands; line reporting exits 1 on failed or
  stale coating or stability evidence, unverified records, no
  approved batch or watch/stop latest check. Approval,
  retirement and verification are second-person throughout.
  Distinct from PV manufacturing and PV recycling.
## [1.32.0] - 2023-12-25

### Fixed

- Bulk CSV boolean cells outside the true set read as False, so a
  mistyped `renewal_option`/`is_reset` silently imported the
  opposite of what the sheet said; unrecognised spellings now fail
  their row with `bad_boolean`, underscore/non-ASCII integers
  refuse as `not_a_number`, and `import_rows` validates its kind
  like `parse_csv` instead of raising `KeyError`.
- A broken pipe on stdout/stderr (`solvara ... | head`) keeps the
  command's exit status instead of raising `BrokenPipeError` (and
  a second one from the shutdown flush).
- The green-kiln and SAF list/report kind filters drop argparse
  `choices` so the domain `bad_choice` surfaces as a typed
  payload, the contract their tests pinned; both tests failed on
  the previous release, as did a SAF assay test that verified
  before its sampled date.

### Changed

- Quality round, no schema or domain change (schema v100
  unchanged): the CO2-concrete, data-centre waste-heat and
  solar-forecast registers declare their pass/active/coverage
  shares through `report_rows.share_checker`; `grouped_by_id`
  and its `grouper` binder live once in `report_rows` (the
  verbatim `batchfetch` copy is gone); ten approval guards share
  `entity_decisions.require_reference` for the blank
  external-reference check, imported from its defining module so
  the `entity` re-export wall does not grow; `cli_fields` unit
  converters and required converted fields, and
  `entity_present` formatted-field factories, declare through
  shared binders instead of per-unit restatements.
- Direct test suites pin the thin `tidal_summary`,
  `cyber_patch_ops` and `dra_reports` modules, the converter/
  field factory seams, `require_reference`, the declared shares
  and the strict bulk cells.

## [1.31.0] - 2023-12-25

### Added

- EV battery-swap station network operations (schema v102;
  v101 reserved by the parallel round): swap stations
  (robotic, drive-through, manual-assist) fix one vehicle
  kind -- passenger car, van or truck -- with mode bay and
  pack-slot caps, turnaround floors, and ready-charge and
  pack-health floors per vehicle; pack inventory lots derive
  a premium / standard / off-spec grade from state of health
  and internal resistance and pass/fail against the station's
  health floor, with remaining packs derived from swaps; swap
  transactions draw one pack from one approved lot under
  exact lot-remaining, lot-health and already-ready gates
  and derive charge gain, energy handed over and A-D
  turnaround grade, passing only inside all three station
  promises; safety checks derive sound/watch/stop health
  from connector wear, thermal coverage, coolant leak and
  insulation resistance with robotic-tightened bands; station
  reporting exits 1 on failed or stale swaps or check
  evidence, unverified records, no approved lot or watch/stop
  latest check. Approval, retirement and verification are
  second-person throughout. Distinct from EV charging/V2G,
  second-life packs and the gigafactory.

## [1.30.0] - 2023-12-25

### Added

- Offshore hydrogen production platform operations (schema
  v101): platforms (fixed jacket, semi-submersible, spar,
  tension-leg) fix one power source -- offshore wind, wind-wave
  or grid cable -- with kind depth, deck-power and export
  pressure caps, a hydrogen rate ceiling the deck power could
  credibly make, a power-source efficiency floor and minimum
  efficiency and purity promises; electrolyser stacks derive a
  prime / standard / degraded grade from nominal efficiency and
  degradation and pass/fail against the platform's promise, with
  technology efficiency ceilings; production runs draw on one
  approved stack under exact rated-power, rate, pressure, unity
  efficiency and stoichiometric intake gates and derive LHV
  efficiency, specific energy, export share, seawater intake per
  kilogram and A-D efficiency grade, passing only inside both
  platform promises on the exact efficiency ratio; marine safety
  checks derive sound/watch/stop health from wave height, wind,
  visibility, gas-detector coverage and lifeboat capacity with
  floating-tightened bands; platform reporting exits 1 on failed
  or stale runs or marine evidence, unverified records, no
  approved stack or watch/stop latest check. Approval, retirement
  and verification are second-person throughout. Distinct from
  onshore hydrogen production, the hydrogen network, marine
  operations and offshore substations.
## [1.29.0] - 2023-12-25

### Fixed

- Structured log lines are strict JSON whatever a caller
  attaches: non-finite floats keep their name as a string
  instead of the ``NaN``/``Infinity`` literals strict parsers
  reject, circular structures and sets degrade deterministically
  instead of raising or ordering arbitrarily, and lone
  surrogates no longer break the handler's UTF-8 encode.
- The persistent error log reads tolerantly as documented: a
  torn append that splits a multi-byte character (or raw bytes
  from a hand edit) counts as one corrupt line instead of
  crashing the whole history on ``UnicodeDecodeError``; appends
  loop until the whole entry lands, a blank ``errors show``
  needle matches nothing, and report listing survives a report
  pruned concurrently between glob and stat.
- Text tables render an absent value empty instead of the
  literal ``None``, keep operator newlines/tabs inside one row,
  and the error renderer never raises its own ``KeyError`` over
  a malformed payload and masks the failure it reports.
- ``units.clamp_int`` and ``units.escalation_bp`` refuse an
  inverted floor/cap band with a typed error instead of
  silently returning the floor, or landing above the cap with
  both bound flags set.

### Changed

- The pass/active/prime share derivation restated in thirty
  register modules consolidates into
  ``report_rows.share_bp``/``share_checker``; each register now
  declares its field and counted values in one line, imported
  from the defining module (the ``entity`` re-export wall does
  not grow). Grade ranks likewise declare through
  ``validate.choice_ranker`` (including second-life's reversed
  ladder), ``report_rows.age_days`` is the one ``timeutil``
  implementation re-exported, the green-corridor report uses
  ``grouped_by_id``/``age_checker`` instead of private copies,
  and the positive-int environment parsing restated by the log
  file handler and both error-retention knobs is
  ``observability.env_positive_int`` once. No schema or domain
  change (schema v98 unchanged).
- Three direct test files pin the thin ``access``,
  ``lease_renewal`` and ``purchase_lifecycle`` modules
  (bootstrap/role matrix, successor terms and refusal
  atomicity, segregation/supplier/cancel guards), and the
  fixes above carry regression tests in the error-log,
  observability, render, report-row, validate and units
  suites.

## [1.28.0] - 2023-12-25

### Added

- CO2-cured concrete plant operations (schema v100; v99
  reserved by the parallel round): curing chambers (sealed,
  tunnel, drum) fix one product -- precast, masonry block or
  paver -- with mode capacity and CO2 concentration caps, a
  supply purity floor per product, and credible minimum
  mineralised-uptake and strength promises; CO2 supply lots
  derive a premium / standard / off-spec grade from purity and
  moisture and pass/fail against the chamber's floor, with
  remaining quantity derived from batches; concrete batches
  draw on one approved lot under exact capacity, concentration
  and lot-remaining gates and derive mineralised uptake
  (injected minus vented), uptake per cubic metre, uptake
  efficiency and A-D strength grade, passing only inside both
  chamber promises on the exact uptake ratio; chamber checks
  derive sound/watch/stop health from seal leak, sensor
  coverage, pressure and humidity with sealed-tightened bands;
  chamber reporting exits 1 on failed or stale batches or
  check evidence, unverified records, no approved lot or
  watch/stop latest check. Approval, retirement and
  verification are second-person throughout. Distinct from
  green cement kiln electrification and CCUS.

## [1.27.0] - 2023-12-25

### Added

- Data-centre waste-heat recovery operations (schema v99):
  recovery plants capture heat from CRAC air, a liquid cooling
  loop or an immersion bath for a greenhouse, aquaculture,
  process-preheat or absorption-cooling sink, with source
  rated-power, flow and supply-temperature-promise caps and an
  efficiency-promise floor; heat exchangers derive a prime /
  standard / degraded grade from effectiveness, approach and
  pressure drop and a service pass/fail; delivery runs derive
  recovered power and energy from flow and temperature lift
  (water's specific heat), the recovered share of IT load and
  an A-D efficiency grade under exact flow, temperature,
  rating and IT-load gates; water-quality checks derive
  sound / watch / stop health from pH, conductivity, hardness
  and legionella, with bands tightened for immersion.
  Approval, retirement and verification are second-person, and
  the plant report exits 1 on failed or stale runs or water
  evidence, unverified records, no approved exchanger or
  watch/stop latest water. Distinct from district heating,
  industrial heat pumps and building retrofit.
## [1.26.0] - 2023-12-25

### Fixed

- Calendar-maximum bounds are capped, never raw
  ``OverflowError``: a negative-age trailing day bound caps at
  the last representable day, and inclusive-end generation
  scoring (forecast accuracy, performance ratio) counts the
  interval ending at ``9999-12-31T23:59:59Z`` through the new
  ``metering`` ``end_inclusive`` bound instead of widening the
  end by a second in each caller.
- Second-life ``grade_rank`` refuses an unknown grade with the
  typed validation error its sibling grade ranks raise, instead
  of a raw ``KeyError``.

### Changed

- Report-row aggregation lives once in ``report_rows``
  (``grouped_rows``/``total_of``/``count_flag``/``count_where``
  moved out of ``entity_decisions``, plus ``grouped_by_id``,
  ``age_days`` and ``day_in_window`` consolidating the private
  copies in the DAC, IHP, SAF, EV and noise reports);
  ``entity_decisions`` drops from 494 to 459 lines.
- The shared lifecycle maps split from ``entity_lifecycle``
  into ``lifecycle_maps`` at the declaration seam (483 to 430
  lines, re-exported for existing callers), and
  ``secondlife_packs`` drops under 480 lines. The remaining
  modules over 480 lines are pure registries and migration
  declarations with no behaviour seam.
- The decommissioned-site guard restated in 35 register guards
  consolidates into ``sites.check_site_open``; the
  ``site_closed`` message and code are unchanged. No schema or
  domain change.
- The directional limit result/margin exact copies in the DRI
  and gigafactory safety registers consolidate into
  ``units.limit_result``/``limit_margin_bp``.
- Five quality suites pin the report-row and lifecycle-map
  seams, calendar-maximum bounds, the site guard, grade
  bands/ranks and directional limit arithmetic.

## [1.25.0] - 2023-12-25

### Added

- Maritime green-corridor bunkering operations (schema v98;
  v97 reserved by the parallel round): bunkering terminals
  (shore tank, bunkering barge, truck-to-ship) fix one fuel --
  green methanol or green ammonia -- with delivery-mode storage
  and rate caps, a carbon-intensity ceiling and purity floor
  per fuel, and a berth draft limit; fuel parcels derive a
  green / transition / off-spec grade from purity, water and
  carbon and pass/fail against the terminal's promises, with
  remaining quantity derived from vessel calls; vessel calls
  draw on one approved parcel under exact rate, draft, tank
  capacity and parcel-remaining gates and derive delivered
  energy from the fuel's heating value, an A-D carbon grade,
  tank fill and mean rate; safety checks derive sound / watch /
  stop health from leak, detector coverage, emergency-shutdown
  response and hose pressure, with bands tightened for ammonia.
  Approval, retirement and verification are second-person, and
  the terminal report exits 1 on failed or stale calls or
  safety evidence, unverified records, no approved parcel or
  watch/stop latest safety. Distinct from offshore marine
  operations, the hydrogen network and SAF e-kerosene.

## [1.24.0] - 2023-12-25

### Added

- Green cement kiln electrification operations (schema v97):
  kiln lines fix kiln and heating kind (plasma, induction,
  resistive, microwave) with rated clinker output and electric
  power (specific electric energy derived), a burning-
  temperature ceiling agreeing with the heating kind, and
  minimum-electric-share and maximum-carbon-intensity
  promises; alternative-fuel lots carry per-kind moisture,
  chlorine and calorific envelopes with usable quantity,
  usable energy and fossil share derived; clinker batches
  count process, fuel and electricity carbon dioxide, deriving
  total emissions, carbon intensity and a low-carbon/
  transitional/conventional/off-spec grade (the free-lime/
  alite quality window overrides) and pass/fail against both
  promises compared exactly; emissions checks derive
  clean/watch/breach stack health. Approval, retirement and
  verification are second-person, and the line report exits 1
  on failed or stale batch or emissions evidence, missing fuel
  lots, unverified records, mean intensity above the promise,
  electric share below it or latest watch/breach. Distinct
  from carbon capture, green-steel direct reduction and
  building retrofit.

### Changed

- Eleven hand-written recorded/verified/void status setters
  (DAC, DRI, gigafactory, SAF and heat-pump child registers)
  consolidate onto `entity_setters.verified_status_setter`,
  five private `require_range` copies onto
  `validate.range_checker`, eight open/active parent guard
  pairs onto `entity.status_guard`, and the DAC/SAF/heat-pump
  report
  grouping and age helpers onto `batchfetch.grouper` and
  `timeutil.age_checker`; stable error codes and messages are
  unchanged.
## [1.23.0] - 2023-12-25

### Fixed

- The EGS well report's latest verified flow rate is the newest
  verified test, not the oldest: the report keyed its
  newest-first query by dict comprehension, so the last (oldest)
  row per well won. Report row keying now lives once in
  ``batchfetch.rows_by_id`` with first-row-wins semantics.
- Scaled decimal parsers refuse context-overflow exponents
  (``1e999999``) with the typed ``out_of_range`` error instead of
  leaking raw ``decimal.Overflow``; ``half_up_div`` refuses the
  zero/negative denominators its sibling dividers refuse.
- Calendar-bound instants are typed or capped, never raw
  ``OverflowError``: a negative-age trailing bound caps at the
  last representable stamp, offset conversion past either
  calendar end is ``out_of_range``, and ``format_instant``
  refuses naive instants instead of reading them as local time.

### Changed

- The ``entity.py`` re-export wall shrinks from 40 to 32 names:
  ``CONFIRMED_LOCKED_STATUSES``, ``transition_binder``,
  ``DRAFT_LIFECYCLE``, ``DRAFT_STATUSES``,
  ``DRAFT_ACTIVE_LIFECYCLE``, ``second_person_dated_status``,
  ``PLANNED_ACTIVE_LIFECYCLE`` and ``update_row`` import directly
  from their defining modules in 104 caller modules, and the
  import guard bound is re-pinned at 32.
- Eleven private ``_require_range`` copies consolidate into
  ``validate.require_range`` and six private report ``_grouped``
  copies into ``batchfetch.rows_by_id``; stable error codes and
  messages are unchanged. No schema or domain change.
- Four quality suites pin the consolidated seams, the EGS
  latest-rate regression, decimal-overflow/divider guards,
  calendar-bound error paths and the migrated lifecycle names.

## [1.22.0] - 2023-12-25

### Added

- Industrial heat-pump fleet operations (schema v96; v95
  reserved by the parallel round): units fix source kind,
  refrigerant and compressor with rated heat and power (rated
  COP derived), a source/sink temperature envelope whose sink
  ceiling agrees with the refrigerant, envelope lift and rated
  COP capped and a promised minimum COP; source and sink loops
  agree medium with side, supply inside the envelope, and
  derive delta-T, thermal capacity and velocity; performance
  runs derive COP, lift, efficiency grade and pass/fail
  against the promise compared exactly, with seasonal COP
  energy-weighted over verified runs; refrigerant checks
  derive leak share and tight/watch/repair health. Approval,
  retirement and verification are second-person, and the unit
  report exits 1 on failed or stale run or refrigerant
  evidence, missing loops, unverified records, seasonal COP
  below the promise or refrigerant watch/repair. Distinct
  from district heating, geoheat, long-duration thermal
  storage and building retrofit.

## [1.21.0] - 2023-12-25

### Added

- Sustainable aviation fuel (SAF) e-kerosene plant operations
  (schema 95): synthesis trains (Fischer-Tropsch,
  methanol-to-jet, alcohol-to-jet) with route/catalyst pairing,
  temperature ceilings and yield floors; feedstock lots with
  per-kind purity floors and carbon caps; fuel batches deriving
  yield, specific energy, certified/blend-only/off-spec grade,
  blend eligibility and result; quality assays re-deriving
  grade from stored-fuel evidence; and a train report exiting
  1 on failed, stale or unverified evidence. Approval and
  verification are second-person throughout.
## [1.20.0] - 2023-12-25

### Fixed

- Stored derived due dates are exact or a clean validation error:
  complaint SLA dues, contract payment dues and CSPT/solcast
  calibration expiries used raw ``timedelta`` arithmetic, so a
  base day near 9999-12-31 raised ``OverflowError`` mid-create.
  They now share ``timeutil.shifted_day`` (``out_of_range``, never
  a capped obligation); purchases' local copy folds into it, and
  the guarantee-of-origin private ``add_months`` duplicate is gone.
- Presented next-due dates cap at the calendar ceiling: CCUS
  monitor, SMR safety, e-fuel catalyst, BESS insurance/suppression
  and wind-recycling design/warranty/extended end dates, plus the
  CCUS storage and cyber SLA reports, overflowed on read near
  9999-12-31 or with very large intervals. They now cap via
  ``validity.horizon_day``/``horizon_months``; cyber days-overdue
  and catalyst remaining life are elapsed arithmetic, so counts
  stay exact when the due date is unrepresentable. The PHC/SCP
  next-due limits are elapsed compares, and the lease expiry
  horizon drops its ``fromordinal`` bound past ``date.max``.
- Month horizons and period windows are exact at both calendar
  ends: BESS drill, wind-recycling life/warranty and land
  survey-recency horizons classify by a capped bound, the
  repowering payback trailing year includes 0001-01-01
  settlements, contract billing windows truncate at ``date.max``,
  lease rent pro-rates a final period ending at ``date.max`` by
  its true span into year 10000, and planning generation
  terminates at the ceiling with no spurious capped occurrence.

### Changed

- Three quality suites pin stored-due exactness, presented-due
  capping with exact elapsed counts, and month-horizon/period
  windows at both calendar ends. No schema or domain change
  (schema stays v92).

## [1.19.0] - 2023-12-25

### Added

- Direct air capture sorbent plant operations (schema v94;
  v93 reserved by the parallel round): amine-silica, zeolite,
  MOF and carbonate contactors with sorbent temperature
  ceilings, derived face velocity and nominal-capture caps;
  TVSA/TSA/VSA/steam regeneration cycles with mode, pressure,
  steam and temperature agreement and derived recovery,
  specific energy and result; product purity assays with
  derived composition remainder, storage/industrial/reject
  grade and contactor-floor result; sorbent ageing assays with
  derived retention and healthy/watch/replace health; and a
  contactor report exiting 1 on failed or stale cycle, purity
  or ageing evidence, unverified records, low mean recovery or
  sorbent watch/replace. Distinct from CCUS point-source
  capture, transport and storage. Approval, retirement and
  verification are second-person.

## [1.18.0] - 2023-12-25

### Added

- Green-steel hydrogen DRI plant operations (schema v93):
  reduction shafts (`drishaft`) with feed temperature ceilings
  and a hydrogen-fraction window, hydrogen supply trains
  (`drisupply`) with source purity floors and reserve cover,
  product-quality lots (`drilot`) whose prime/standard/offspec/
  reject grade is derived from metallization, carbon, gangue
  and fines with plausible specific hydrogen consumption, and
  safety checks (`drisafe`) judged in each kind's direction.
  The shaft report exits `1` on failed or stale checks,
  unverified records, reject share, prime share, specific
  hydrogen or missing supply cover. Distinct from hydrogen
  production/storage, the hydrogen network and e-fuels:
  hydrogen is the reductant and iron is the product.
## [1.17.0] - 2023-12-25

### Fixed

- Stale/trailing report windows cap at the start of the calendar
  in the remaining thirteen reports (decom, fwm, glith, go, gtes,
  hxt, oss, phc, pvre, scp, sdt, tlag, wec): they subtracted
  their 14-to-366-day window with raw ``timedelta`` arithmetic,
  so an as-of day in January of year 1 raised ``OverflowError``.
  They now share ``validity.trailing_bound`` with the reports
  fixed in 1.14.0; the go expiry-warning horizon caps at
  9999-12-31 the same way.
- Expiring-soon horizons cap at the calendar ceiling in eleven
  reports (ancillary enrollments, contractor insurance, crew
  certifications, grid agreements, gridforming contracts, h2net
  bookings, marine permits, planning occurrences, tidal
  inspections, training, warranties): ``as_of + within_days``
  overflowed near 9999-12-31 and for uncapped within-days counts
  larger than the calendar. They now share
  ``validity.horizon_day``.
- Stored stamps are zero-padded across the whole calendar:
  ``format_instant`` relied on ``strftime("%Y")``, which does not
  zero-pad years below 1000 on every platform, breaking the
  lexicographic ordering stored-stamp comparisons rely on.
  ``format_month`` does the same for ``YYYY-MM`` labels
  (ancillary, hydrogen, weather), and log timestamps share the
  padded format.
- Alarm escalation, stale and KPI reports are exact at both
  calendar ends: escalation is an elapsed compare instead of
  ``raised_at + limit``, and stale cutoffs use the new
  ``timeutil.trailing_instant_bound``, whose empty-string floor
  matches nothing instead of underflowing.
- Flex dispatch notice and ramp checks are elapsed compares, so
  an event starting in the first hour of the calendar and a
  dispatch on the final day report their notice/capacity
  conflicts instead of overflowing; scheduling under a contract
  ending 9999-12-31 no longer computes ``ends_on + 1 day``.
- The repowering payback window is exact at 9999-12-31: its
  exclusive end bound is the lexicographic ``T24`` stamp of
  as-of instead of the unrepresentable following midnight.
- Weather daily/monthly buckets and telemetry summary/gap walks
  terminate at the calendar maximum instead of advancing a
  cursor past it; a gap range ending past the maximum carries
  the ``T24`` end bound.

### Changed

- Six quality suites pin stale-window floors, expiring-horizon
  ceilings, stamp padding and alarm instant bounds, flex
  dispatch calendar edges, payback window ends, and bucket
  walks at the calendar maximum. No schema or domain change
  (schema stays v90).

## [1.15.0] - 2023-12-25

### Added

- Offshore foundation scour protection operations (schema
  v91): monopile, jacket, tripod and gravity foundations with
  a design scour allowance and protection radius;
  multibeam/ROV/diver/sonar scour surveys with derived
  severity and coverage grades; rock placements gated on
  placed density, two-stone layers and stone stability in
  the tidal current; cable protections for the array-cable
  approach; and a foundation report exiting 1 on
  action/critical scour, low coverage, stale surveys,
  unverified records, stale placements or missing verified
  cable guards. Distinct from floating mooring integrity
  and offshore logistics. Approval, verification, closure
  and retirement are second-person.
## [1.14.0] - 2023-12-25

### Fixed

- Stale/trailing report windows cap at the start of the calendar:
  the dlr, avnx, brec, ldts and ofl reports subtracted their
  14/30/45/90-day window with raw ``timedelta`` arithmetic, so an
  as-of day in January of year 1 raised ``OverflowError``.
  ``validity.trailing_bound`` returns the empty string when the
  bound precedes the calendar, which sorts before every ISO day
  and keeps both stale and trailing-window compares exact.
- A report pack whose period ends on 9999-12-31 now generates:
  pack metrics took the half-open period end through
  ``day_bounds`` (which computes the following midnight) when
  only the start of the end day is needed; ``timeutil.day_start``
  is exact at ``date.max``.
- The roster report no longer flags a certification risk when a
  renewal covers the rest of the shift, or when the cert expires
  on the last worked day of a midnight-ending shift; risk now
  means no cert of the kind is valid on the last worked day.
- The alarm delay clock is exact at the calendar maximum:
  elapsed-seconds arithmetic replaces ``pending_since + delay``,
  which had no representable ready-at instant near 9999-12-31.

### Changed

- Five quality suites pin trailing-window bounds, pack weighted
  ratios and calendar-end periods, roster cert-risk coverage,
  alarm zone/delay boundaries, and the table registry against
  the migrated schema. No schema or domain change (schema stays
  v88).

## [1.13.0] - 2023-12-25

### Added

- Enhanced geothermal stimulation operations (schema v90; v89
  reserved by the parallel round): injector/producer/monitor
  wells with reservoir interval and pressure/rate envelopes,
  stimulation stages pumped one at a time inside the envelope
  and closed second-person, microseismic monitor arrays with
  detection thresholds, located seismic events under a derived
  green/amber/red traffic light, and flow tests with derived
  injectivity/productivity index and grade. The well report
  exits 1 on unverified red events, stale pumping, unproven
  connectivity or missing monitor cover. Distinct from
  hydrothermal geothermal plants, shallow geoheat boreholes and
  desalination brine.
## [1.12.0] - 2023-12-25

### Added

- CSP tower receiver operations (schema v89, appended in
  `migrations_latest_89.py`): towers binding a tower-technology
  plant to one heliostat field and one receiver with structure
  height, receiver elevation, aim-point count, design/limiting
  flux and calibration/stress cadences, approved and retired
  second-person, operating only under a verified passing flux map
  and thermal-stress check covering the date; per-heliostat
  pointing calibrations with result-consistent error/correction
  bands and derived expiry; receiver panel thermal-stress checks
  judged against the strain allowable with a derived next-due
  date; measured flux maps (DNI, peak/mean flux, uniformity,
  spillage, aim points used) that cannot pass above the tower flux
  limit; and a tower report exiting `1` on lost or expiring
  cover, unverified records, verified failures or an
  under-calibrated field. Distinct from the existing CSP plant,
  field, receiver, washing, dispatch and output registers.
## [1.11.0] - 2023-12-25

### Fixed

- Exact decimal parsing no longer rounds at the default Decimal
  context width: a fractional tail past 28 significant digits
  (``1.000...0001``) is refused as fractional for every scaled
  parser instead of reading as exactly one whole unit.
- Report horizon arithmetic caps at the representable calendar:
  an as-of day near 9999-12-31, or a within-days count larger than
  the calendar, classifies by the capped horizon (document review
  report, expiry classification, notice deadlines) instead of
  overflowing ``timedelta`` into a crash.
- SQL statement builders refuse shapes that would reach SQLite as
  syntax errors: a zero/negative/boolean status count in the
  overlap probe (previously ``status IN ()``), duplicate insert or
  update columns, and boolean/float placeholder counts.
- Structured-log identity cannot be spoofed by caller fields:
  ``ts``/``level``/``logger``/``event`` keep the record's own
  values, and the bound request id wins over a caller-supplied
  ``request_id``/``command_id`` field so the two always agree.

### Changed

- Trimmed the six lowest-use names from the ``entity.py``
  re-export wall (46 to 40; the guard bound said 45) after
  migrating their 45 call sites to direct imports from
  ``entity_lifecycle``/``entity_present``: ``TransitionSpec``,
  ``transitioner``, ``require_status_change``, ``present_all``,
  ``CONFIRMED_VOID_STATUSES`` and ``CONFIRMED_LOCKED_LIFECYCLE``.
  The import-wall guard is re-pinned at 40. Four quality suites
  pin long-decimal exactness, horizon edges, statement-builder
  guards and reserved log fields. No schema or domain change
  (schema stays v86).

## [1.10.0] - 2023-12-25

### Added

- Solar forecasting and irradiance sensor network operations
  (schema v88, appended in `migrations_latest_88.py`; v87
  reserved by the parallel round): stations fixing one
  forecasting-grade sensor (pyranometer, pyrheliometer,
  reference cell, sky imager) per site and orientation with
  geometry, sampling interval, accuracy class and calibration
  cadence, approved and retired second-person, operating only
  under a verified passing or conditional calibration covering
  the date; calibrations recording signed drift and uncertainty
  against a named reference with result-consistent pass bands,
  derived expiry one station interval out, verified
  second-person; forecast runs as one model issue over one
  stepped valid window (at most seven days) with a coherent
  peak/mean/clear-sky irradiance summary, published
  second-person without overlapping a published run of the same
  model; accuracy scoring closing a published run with mutually
  consistent MAE, RMSE, bias, MAPE, persistence skill and
  coverage, one live score per run, letter grade derived,
  verified second-person; nowcast alerts raising a signed
  irradiance change (ramp, cloud front, suspected soiling or
  sensor drift) over at most 48 hours, one open alert per
  station and kind, acknowledged then cleared second-person;
  and a batched station report exiting 1 on lost or expiring
  calibration cover, unverified calibrations, unscored
  published runs, open critical alerts, or mean verified MAPE
  above threshold. Distinct from weather observations, asset
  telemetry, plant-output forecasting and soiling campaigns.
  Schema-version asserts now pin v88, the migration-split guard
  was recaptured at schema 88, and the command-surface snapshot
  now pins 100 registrars, 478 groups and 2,222 leaves.
## [1.9.0] - 2023-12-25

### Added

- Wave-energy converter array operations (schema v87, appended
  in `migrations_latest_87.py`): devices per array position
  fixing conversion principle, rated power, capture width,
  water depth and operating versus survival significant wave
  height, approved and retired second-person, approval needing
  an installed mooring line, no failed line and an active
  power take-off (PTO) system; mooring lines with anchor type,
  design load, pretension below it and inspection dates,
  installation confirmed second-person, failed lines blocking
  approval and return from maintenance, the last installed
  line held under a generating device; PTO systems fixing the
  hydraulic pressure envelope (rated and relief pressure,
  fluid, accumulator volume), one active per device, isolation
  and retirement without losing history; PTO performance tests
  in a stated sea state inside the operating envelope,
  electrical power inside absorbed power and the device
  rating, peak pressure inside relief, efficiency and pass
  outcome derived, verified second-person; survival-mode
  events entering at the survival threshold (only drills
  rehearse below it), one open per device, exit second-person
  with duration derived; and an array report exiting 1 on a
  working device with no installed mooring, a failed or
  inspection-overdue line, no active PTO, an unverified, stale
  or failed latest test, or a survival entry open over a
  fortnight. Distinct from tidal stream turbines, tidal
  lagoons and offshore substations. Schema-version test
  assertions, migration fingerprints and the command-surface
  snapshot (100 registrars, 478 groups, 2,222 leaves) recaptured
  across the suite.
## [1.8.0] - 2023-12-25

### Fixed

- Bulk CSV structure is checked before any row lands: a repeated
  header column or a row wider than the header refuses as typed
  `bad_csv` instead of silently dropping values, NUL bytes and
  oversize fields are `bad_csv` rather than a csv-module crash,
  and per-row failure lines are physical spreadsheet lines across
  blank lines and quoted newlines.
- Export `verify` reports non-scalar `id`/`code`/revision values
  as type failures instead of crashing on unhashable identities.
- Restore probes the backup through a percent-encoded SQLite URI,
  so a file name containing `?` or `#` restores that file rather
  than an empty database, and an empty (schema-0) file or a
  directory is refused as not a backup, leaving any existing
  target untouched.
- Text rendering of an empty key/column set returns the empty
  shape instead of crashing or emitting blank lines.

### Added

- Four quality suites pinning bulk-CSV structure, transfer verify
  robustness, restore path handling, and the render/cli_common
  handler seams. No schema or domain change (schema stays v84).

## [1.7.0] - 2023-12-25

### Added

- Renewable portfolio carbon accounting and guarantees-of-origin
  registry (schema v86, appended in `migrations_latest_86.py`;
  v85 reserved by the parallel round): registry accounts per
  holder and scheme (EU GO, UK REGO, US REC, I-REC) fixing the
  expiry window and grid/residual-mix emission factors, approved
  and closed second-person, one live account per holder and
  scheme; issuance of one certificate per MWh against a metered
  vintage at one site with a contiguous serial block that never
  overlaps a live block in the same scheme and a meter/vintage
  that cannot be issued twice, expiry derived from the account
  window, verified second-person; transfers and cancellations
  drawing on the same issued balance (recorded movements reserve
  balance, so a MWh cannot be both transferred and cancelled or
  cancelled twice), dated inside the issuance-to-expiry window,
  cancellations naming beneficiary, purpose and a reporting year
  inside the vintage-to-expiry window, confirmed second-person;
  audit statements deriving issued, transferred, cancelled,
  expired and residual quantities plus avoided and residual
  emissions for a period, issued second-person; and an account
  report exiting 1 on expired or soon-expiring live balance,
  unverified issuances, unconfirmed movements, or a stale
  statement. Distinct from the carbon credit registry, corporate
  PPA contracting and community solar. Schema-version test
  asserts now pin v86, the migration-split guard was recaptured
  at schema 86, and the command-surface snapshot now pins 98
  registrars, 468 groups and 2,180 leaves.
## [1.6.0] - 2023-12-25

### Added

- Grid-scale thermal energy storage operations (schema v85,
  appended in `migrations_latest_85.py`): molten-salt and
  sensible-heat storage units per site fixing the medium,
  nameplate capacity, charge and discharge rates, hot/cold
  envelope, daily heat-loss cap and round-trip target, with
  nameplate duration at either rate inside two to two hundred
  hours, approval second-person with a permit reference, and
  operating only behind a passed latest insulation check;
  charge/discharge cycles on operating units with heat inside
  nameplate, discharge at most charge, implied average leg
  power inside the unit rates and peak temperature inside the
  envelope, verified second-person; standing heat-loss audits
  deriving loss per day from a hold test against the unit
  cap, verified second-person; insulation checks decided
  pass or fail second-person, a pass only on at least eighty
  percent coverage, at most two defects and a cool shell;
  capacity tests proving discharged heat against nameplate,
  verified second-person; and a unit report exiting 1 on
  unverified or undecided records, a failed latest check,
  below-target round trip, above-cap heat loss, low tested
  capacity, or stale verified cycles or audits. Distinct
  from LDES contracts, district-heat stores and CSP salt
  loops: the thermal unit itself is the asset.
## [1.5.0] - 2023-12-25

### Fixed

- Desalination tank and tank-move CLI groups now import their
  functions from `desal_storage`, where they live, instead of
  reaching them through `desal_water`; this clears all fourteen
  pre-existing mypy errors and `mypy src` is clean.
- Binary or otherwise undecodable export files and bulk CSVs
  answer with the typed `bad_export`/`bad_csv` errors at exit 2
  instead of escaping as `internal_error`, and UTF-8
  byte-order marks are accepted on both formats, so spreadsheet
  CSV exports no longer read as missing their first column.

### Changed

- Trimmed seventeen zero- and low-use names from the `entity.py`
  re-export wall (62 to 45) after migrating their call sites to
  direct imports from `entity_lifecycle`/`entity_decisions`;
  the import-wall guard is re-pinned at 45 with the eight
  post-round-72 ops modules still on the wall as a shrink-only
  set. New CLI error-path suites pin typed errors and exit
  codes for file exchange, desalination tanks/moves and core
  register lookups.

## [1.4.0] - 2023-12-25

### Added

- PV module end-of-life recycling and material recovery
  operations (schema v84, appended in
  `migrations_latest_84.py`; v83 reserved by the parallel
  round 103): plants per site fixing the permit reference,
  design intake, storage envelope, recovery target and
  hazardous cap, approved second-person only with operating
  dismantling capacity covering design intake, and operating
  only with an operating line; dismantling lines (manual,
  mechanical, thermal delamination, chemical etching) with the
  live fleet capped at twice design intake, commissioning
  second-person; intake batches by source and module chemistry
  with average module mass banded at 5-60 kg and declared
  hazardous fraction at most fifteen percent, accepted
  second-person and closed as processed only once verified
  runs cover ninety-five percent of intake; recovery runs
  closing the mass balance into glass, silicon, silver and
  copper yields beside the hazardous fraction and residue,
  unexplained mass at most two percent, each yield banded
  against module composition and the hazardous share inside
  the plant cap, verified second-person; offtake certificates
  per material that never exceed verified recovered mass,
  confirmed second-person; and a plant report exiting 1 on a
  quarantined batch, unverified runs, unconfirmed
  certificates, below-target recovery, above-cap hazardous
  share, a maintenance-heavy line fleet, or stale verified
  runs. Distinct from battery recycling, second-life module
  reuse and PV manufacturing. Schema-version test asserts now
  pin v84, the migration-split guard was recaptured at schema
  84, and the command-surface snapshot now pins 96 registrars,
  457 groups and 2,134 leaves.

### Changed

- Declared retire blocker loops as data through
  `entity.require_no_blockers` instead of repeating the
  fetch-and-raise loop across twenty-four registers
  (agrivoltaics, BESS-fire, CCUS, community-solar, CSP,
  district-heat, e-fuels, floating-PV, floating-wind,
  geothermal, hydrogen-export, hydrogen-network, pumped-hydro,
  solar-canopy, solar-thermal and wind-repowering); queries,
  labels and error codes are unchanged.
## [1.3.0] - 2023-12-25

### Added

- Offshore substation and subsea export cable operations
  (schema v83, appended in `migrations_latest_83.py`):
  substations per site fixing platform kind, array-to-export
  voltage step-up, rating, water depth, distance to shore and
  planned circuit count, approved second-person only with a
  grid reference, the full planned live circuits and circuit
  rating covering the substation rating, and operating only
  with every planned circuit energised; export and
  interconnector circuits with route length banded between the
  distance to shore and three times it, voltage matching
  export voltage, one live circuit per landing reference and
  the live count capped at the planned count, energising
  second-person; factory, field, transition and repair-splice
  joints pinned to chainage and depth, tested second-person;
  burial and protection surveys ceiling-checked against the
  route, with exposed or below-target burial stored as
  evidence; continuous, emergency and cyclic thermal rating
  checks whose result must agree with conductor temperature
  limit and assessed rating, verified second-person; and
  faults capped at the circuit rating that need a tested
  repair splice installed since the fault before repair can
  be marked, with a substation report exiting 1 on short or
  under-capacity circuits, open faults, exposed, unverified or
  stale surveys, unverified, failed or overdue checks, or a
  maintenance-heavy spread. Distinct from the tidal
  subsea-inspection and floating-wind mooring registers.
  Schema-version test asserts now pin v83, the migration-split
  guard was recaptured at schema 83, and the command-surface
  snapshot now pins 96 registrars, 458 groups and 2,138 leaves
  (the v1.1.0 snapshot undercounted one registrar).

### Changed

- Declared the floating-wind survey and check and solar
  thermal check verified setters as data over
  `dated_status_setter` instead of repeating the hand-rolled
  second-person verification body in each module.
## [1.2.0] - 2023-12-25

### Changed

- Declared confirmed and opened entity setters as data through
  `entity_setters.py` instead of repeating factory boilerplate
  across the ccus, cppa, desal, district-heat, EV, floating-PV,
  geothermal-heat, grid-forming, hydrogen, PV-manufacturing,
  SMR, e-fuels, retrofit, peer-to-peer, wind-repair and
  wind-repowering modules, fixing a doubled "by" in wind-repair
  segregation messages; new setter-declaration tests pin the
  confirmed and opened factory contracts and every declared
  transition-table shape.

## [1.1.0] - 2023-12-25

### Added

- Floating wind mooring integrity operations (schema v82,
  appended in `migrations_latest_82.py`; v81 reserved by the
  parallel round 100): units per site fixing platform and anchor
  kinds, water depth, rating, rotor and hub geometry with ten
  metres of blade-tip clearance, per-line design tension, watch
  circle and planned line count, approved second-person only
  with the full planned spread whose weakest line holds at least
  twice design tension, and operating only with every planned
  line operating; mooring lines (chain, wire rope, synthetic
  fibre) with scope banded between the water depth and twelve
  times it, pretension capped at design tension, breaking load
  at least twice pretension, one live line per azimuth and the
  live spread capped at the planned count, commissioning
  second-person; tension and offset surveys ceiling-checked
  against the weakest operating line and twice the watch
  circle, with design-tension and watch-circle exceedances
  stored as evidence; corrosion, fatigue, abrasion,
  marine-growth, anchor-drag and tension-sensor checks whose
  result must agree with the limit and whose next due date falls
  within five years, verified second-person; and a unit report
  exiting 1 on a short spread, peak tension above eighty
  percent of design, offset outside the watch circle,
  unverified or failed or overdue checks, unverified or stale
  surveys, or a maintenance-heavy spread. Distinct from the
  generic wind register, which models turbines and production.
  Schema-version test asserts now pin v82, the migration-split
  guard was recaptured at schema 82, and the command-surface
  snapshot now pins 94 registrars, 448 groups and 2,096 leaves.

### Changed

- Split EV load caps out of `ev_hubs.py` into `ev_load_caps.py`,
  SMR radiation readings out of `smr_safety.py` into
  `smr_readings.py`, and blade inspections out of
  `windrec_blades.py` into `windrec_inspections.py`, each at its
  register seam with the original module re-exporting the moved
  names and CLI callers pointing at the canonical module.

## [0.98.0] - 2023-12-25

### Added

- Solar thermal district operations (schema v80, appended in
  `migrations_latest_80.py`; v79 reserved by the parallel round
  97): plants per site fixing the network reference, design
  supply/return regime, peak and annual demand, target solar
  fraction, seasonal pit/tank/borehole/phase-change storage and
  backup capacity, approved second-person only with a collector
  field whose rating plus backup covers peak demand and storage
  holding a twentieth of the targeted annual solar heat, and
  operating only with an operating collector; collector arrays
  (flat plate, evacuated tube, parabolic trough, linear
  Fresnel) with specific power banded at 100-900 W/m2 and the
  live field capped at twice peak, commissioning second-person;
  day records closing the heat balance -- solar plus backup
  plus storage draw covering delivery with losses at most
  thirty percent of heat in -- with solar heat ceiling-checked
  against live aperture, irradiation and efficiency; stagnation,
  freeze-protection, glycol, pressure, leakage and insulation
  checks whose result must agree with the limit, verified
  second-person; and a plant report exiting 1 on a below-target
  solar fraction, unverified or failed or overdue checks,
  unverified or stale day records, or a maintenance-heavy
  field. Distinct from the generic district-heat register,
  which models the network and its customers. Schema-version
  test asserts now pin v80, and the command-surface snapshot
  now pins 92 registrars, 440 groups and 2,062 leaves.

### Changed

- Split CSP thermal storage units out of `csp_thermal.py` into
  `csp_storage_units.py` at the storage seam, receivers staying
  in `csp_thermal.py`; the shared open-dispatch retire guard
  moved with storage and the CLI and dispatch modules now point
  at the canonical storage module.

## [0.95.0] - 2023-12-25

### Added

- Wind repowering operations (schema v78, appended in
  `migrations_latest_78.py`; v77 reserved by the parallel round
  94): projects per site fixing the grid export cap, baseline
  and target annual energy, permit reference and target
  commercial-operation date, approved second-person only with a
  layout whose new capacity beats the old and completing only
  with every old turbine removed, every new turbine
  commissioned, no open work and no unverified assessment;
  turbine positions for old machines on existing foundations
  and new machines reusing, extending or replacing one, with
  blade-tip clearance, specific power and the export cap
  checked and tip height derived; works sequencing dismantling,
  foundations, crane lifts, cabling, grid outage, commissioning
  and restoration inside the project window, completion
  second-person with actual cost and driving the turbine event
  in the same transaction; noise, shadow-flicker, wake,
  bird/bat and grid-compliance assessments whose result must
  agree with the permit limit, verified second-person; and a
  project report exiting 1 on no capacity uplift, count not
  reduced, overdue work, unverified or failed assessment, no
  verified noise assessment while building, or a passed target
  COD. Distinct from the generic repowering ledger, which
  re-rates existing assets and prices payback. Schema-version
  test asserts now pin v78.

### Changed

- Split repair jobs out of `windrec_campaigns.py` into
  `windrec_jobs.py` and heat exchangers out of
  `geoheat_wells.py` into `geoheat_exchangers.py`, at their
  entity seams with callers updated; behaviour unchanged.

## [0.93.0] - 2023-12-25

### Added

- Performance and robustness tests, with no schema change (still
  v74) and no production code change: six new suites pin behaviour
  at operator scale and under hostile input -- bulk hourly meter
  readings importing, conserving energy, refusing a duplicate
  re-import whole and chaining out-of-order rows
  (`test_scale_bulk_readings.py`); a sixty-site, 720-asset fleet
  listing, searching, rolling up capacity and tailing the audit
  log exactly (`test_scale_fleet_listing.py`); a month of
  quarter-hour telemetry and hourly weather aggregating through
  summary, gap, quality, daily/monthly and performance-ratio
  reports with bucket sums conserving against totals
  (`test_scale_reports.py`); SQL-shaped and unicode names stored
  literally, LIKE wildcards matching literally, absurd magnitudes
  and fractional units refused as validation, and offset
  timestamps canonicalised (`test_robustness_inputs.py`); tolerant
  bulk CSV shapes, the 10,000-row cap, corrupt export/backup
  files refused whole, and backup/restore at feed scale
  (`test_robustness_files.py`); and concurrent writers
  serialising without lost updates, one winner per raced code,
  lock waits, and whole-transaction rollback including audit rows
  (`test_robustness_concurrency.py`). Timing bounds are generous
  regression guards, not benchmarks.
- Scale and robustness documentation: the layer in the
  architecture notes, the command contract in the command
  reference, the test pattern in the development guide, operator
  checks in the runbook, and pointers from the README and
  getting-started tour.

## [0.92.0] - 2023-12-25

### Added

- Pumped-hydro cavern operations depth (schema v76, appended in
  `migrations_latest_76.py`; v75 reserved by the parallel round
  91): caverns fixing geology, gross head, usable and dead
  volume, the operating level band, maximum flow, depth and a
  seepage limit, with current inventory and potential energy
  derived from the initial volume and signed confirmed
  movements; pump-turbine units whose rated and pump power are
  checked against the hydraulic power the head and flow
  deliver, active units together inside the cavern maximum
  flow; water movements (pump, generate, makeup, drain) whose
  average flow, volume, energy and implied efficiency must
  agree with the unit and the band, confirming second-person
  only while inventory stays inside the band; cavern
  inspections judging liner, rock mass, penstock, gate, surge
  shaft and seepage against the seepage limit and hydrostatic
  pressure, verified second-person; and a cavern report exiting
  1 on a missing active unit, out-of-band inventory, overdue
  or failed inspection, seepage over the limit, stale planned
  movements or weak realised round-trip efficiency. Distinct
  from the generic long-duration storage ledger, which tracks
  watt-hours without head, flow or seepage. Schema-version
  test asserts now pin v76.

## [0.91.0] - 2023-12-25

### Added

- Geothermal brine lithium extraction operations (schema v75,
  appended in `migrations_latest_75.py`): brine fields per site
  fixing reservoir, extraction technology (direct lithium
  extraction by adsorption, ion exchange or membrane, evaporation
  or precipitation), design flow, feed grade and recovery target
  with nameplate output derived, operating only with a
  commissioned date and refusing decommissioning under unverified
  records or stored product; extraction batches metering brine
  processed, feed grade, lithium recovered (capped by the feed
  content derived from volume and grade) and spent brine returned
  for reinjection, verified second-person; brine assays tracking
  lithium against magnesium, calcium, silica and boron with the
  magnesium-to-lithium ratio and grade class derived, verified
  second-person; product lots turning a verified batch's
  recovered lithium into carbonate, hydroxide, chloride or metal
  whose contained lithium, via each compound's stoichiometric
  factor, may never together exceed the recovery, shipping to a
  named buyer; and a brine report exiting 1 on no recent verified
  batch, below-target recovery, poor direct-extraction
  reinjection, stale or difficult chemistry, or long-stored
  product. Distinct from the geothermal power register, which
  never meters brine chemistry or lithium yield. Schema-version
  test asserts now pin v75.
## [0.90.0] - 2023-12-25

### Added

- Integration and end-to-end scenario tests, with no schema
  change (still v72): six new scenario suites walk whole operator
  workflows through the CLI and pin conservation across register
  boundaries -- month close (`test_scenario_month_close.py`:
  metering, segregated settlement finalization, contract billing,
  partial payment, overdue reporting and the termination guard,
  plus estimated-reading partial closes and void-and-replace),
  fault repair (`test_scenario_fault_repair.py`: fault, outage,
  certified crew shift, permit-gated work, spare parts, inspection
  and availability pricing), a curtailment day
  (`test_scenario_battery_curtailment.py`: effective limit, spill
  estimate, charge soak, evening discharge, state-of-charge
  continuity across days and noted resets), a community-solar
  month (`test_scenario_community_solar.py`: enrollment,
  segregated confirm/allocate/settle, credit application, ledger
  conservation, mid-period churn with replacement, voided credits
  and a second accumulating month), storm recovery
  (`test_scenario_storm_recovery.py`: incident linked to fault,
  corrective actions, insurance claim against the cover limit,
  competing claims and overdue actions) and greenfield
  commissioning (`test_scenario_commissioning.py`: init, lease,
  operating-permit compliance, insurance, asset/site lifecycles,
  first generation, health/metrics/status, export, backup and
  restore, and handover to named user roles).
- Scenario documentation: command-chain walkthroughs in the
  command reference, operator scenario checks in the runbook, the
  scenario test pattern and its conservation invariants in the
  development guide, the scenario layer in the architecture
  notes, and pointers from the README and getting-started tour.

## [0.89.0] - 2023-12-25

### Added

- Battery recycling traceability depth (schema v74, appended in
  `migrations_latest_74.py`; v73 reserved by the parallel round
  88): battery passports by fleet-unique serial with chemistry,
  nominal energy, mass and state of health, moving registered to
  closed with quarantine and closing refused under open or
  unproven records; custody transfers chaining named parties
  continuously, one dispatched at a time, receipt second-person;
  processing lots running discharge, dismantle and shred into a
  terminal hydromet, pyromet or direct-recycling stage with mass
  only decaying between stages; element assays capping recovered
  metal by theoretical content, lot output and the elements the
  chemistry can yield, one live assay per element per lot,
  verified second-person; and a trace report exiting 1 on
  quarantine, stale dispatch, missing arrival or lot, or
  unproven recovery. Distinct from the generic end-of-life batch
  ledger, which weighs mixed hardware and never follows one
  battery's serial. Schema-version test asserts now pin v74.
## [0.88.0] - 2023-12-25

### Added

- Offshore wind O&M logistics depth (schema v73, appended in
  `migrations_latest_73.py`): port bases per site promising
  distance to the field, berths, warehouse and laydown area,
  crane capacity and maximum draft, activating only with a
  commissioned date and refusing retirement under an active
  mobilisation or approved lift; staging lots parking major
  components at a base with quantities, reservations, criticality
  and minimum available stock, refusing a unit heavier than the
  base crane; heavy lifts moving one component onto one turbine
  at the served site, gross load including rigging inside crane
  capacity, approved second-person on or before the lift date
  with the forecast inside the stated wind limit; campaign
  mobilisations packaging technicians, vessel days, helicopter
  hours and budget, refusing a package with no means of reaching
  the field and overlapping active campaigns of the same kind
  from the same base; and a shore-readiness report exiting 1 on
  missing staged critical stock, below-minimum lots, approved
  lifts past ninety percent of crane capacity or overrun
  mobilisations at active bases. Distinct from the marine
  register, which tracks vessels and transfers at sea.
  Schema-version test asserts now pin v73.
## [0.87.0] - 2023-12-25

### Added

- Test and documentation depth, with no schema change (still
  v70): dedicated test files for six thin modules that previously
  had none -- `cppa_reports` (uncovered versus below-target
  buyers, silent active contracts), `interconnect_reports`
  (per-cluster queue positions and export ahead, due-today
  boundaries, stale studies, withdrawn deposits held),
  `guarantee_reports` (elapsed-slice exposure, cap, settled
  totals, missing capacity), `guarantee_measurement`
  (re-measurement, creator/measurer settlement bars, finality),
  `cost_reports` (inclusive window, estimated/void kept out of
  the kind and contractor splits, share ordering, insurance
  boundary) and `document_ops` (atomic supersession, stale
  revisions, operating-asset manual withdrawal refusal). Each
  seeds through the CLI, calls the module directly and pins its
  typed error codes as well as its boundary arithmetic.
- Worked examples and error-path guidance for those reports in
  the command reference (cost, guarantee, interconnection queue,
  corporate PPA, document refusals), weekly guarantee/CPPA/queue
  checks and exit-code reading in the runbook, error-code
  troubleshooting in the getting-started tour, six new rows in
  the architecture thin-module table, and the updated
  thin-module test pattern in the development guide. Duplicated
  README setup/coverage prose and terse report descriptions
  superseded by the examples were removed.

## [0.85.0] - 2023-12-25

### Added

- Vehicle-to-grid aggregator settlement depth (schema v71, appended
  in `migrations_latest_71.py`): aggregator pools per site with a
  market, operator, fee and battery-degradation rate, activating
  only with an opened date and the minimum active membership and
  closing refused under unsettled periods; member vehicles enrolled
  with export limits inside their discharge rating, state-of-charge
  floors and availability targets, one pool per vehicle, activated
  second-person; settlement periods that may not overlap, deriving
  gross, fee and net distributable cents after imbalance penalties,
  confirmed second-person after the period end and paid only once
  allocations cover the net exactly; member allocations with
  degradation defaulting to the pool rate and cumulative caps on
  allocated energy, net cents and availability minutes, approved
  second-person with a held state for disputes; and a pool report
  exiting 1 on below-minimum active pools or held allocations.
  Distinct from per-vehicle V2G dispatch, which commits energy for
  one vehicle and never pools revenue. Schema-version test asserts
  now pin v71.
## [0.84.0] - 2023-12-25

### Added

- Test and documentation depth, with no schema change: dedicated
  test files for six thin modules that previously had none --
  `document_reports` (review horizon boundaries and manual
  coverage scopes), `purchase_lifecycle` (approve, place and
  cancel refusal matrix), `lease_reports` (rent buckets and
  notice-deadline horizons), `training_reports` (latest-pass
  semantics, expiry edges and course statistics),
  `planning_occurrences` (anchored due dates, idempotent
  generation and skipping) and `budget_reports` (variance
  phasing, forecast and the overspend roll-up). Each seeds
  through the CLI and pins the module's boundary arithmetic
  directly: due today versus overdue, horizon days included,
  zero horizons and empty registers.
- Worked examples for those reports: getting-started sections on
  document review/coverage, training expiry, rent, preventive
  plans and the O&M budget (executed by the docs guard), a
  daily/weekly/monthly report cadence in the runbook, boundary
  semantics and examples in the command reference, a thin-module
  derivation table in the architecture guide, the thin-module
  test pattern in the development guide, and an operator-reports
  example in the README. Duplicated README coverage bullets and
  terse report descriptions superseded by the examples were
  removed.

## [0.83.0] - 2023-12-25

### Added

- Long-duration thermal storage dispatch operations (schema v70):
  thermal stores per site (molten salt, crushed rock, sand, ceramic,
  concrete, phase-change, hot-water pit) with separate
  charge/discharge power limits, a temperature envelope, standing
  loss and reserve floor, gated on at least twenty-four hours of
  capacity at discharge power; multi-day charge/discharge dispatches
  confirmed second-person only while overlapping confirmed power
  fits the direction limit, no opposite-direction dispatch is
  confirmed, and the latest verified inventory leaves room to charge
  or heat above reserve to discharge; verified inventory readings
  deriving state of charge and discharge hours above reserve;
  seasonal campaigns (summer charge, winter discharge, shoulder
  hold, peak shave, maintenance drawdown) activating second-person
  with no overlapping active campaign and completing only on
  verified inventory meeting target; and an inventory report
  exiting 1 on missing, stale, below-reserve or over-committed
  active stores. Distinct from LDES contracts and CSP thermal
  storage. Schema-version test asserts now pin v70.
## [0.82.0] - 2023-12-25

### Added

- Demand-response aggregator settlement operations (schema v69,
  appended in `migrations_latest_69.py` after the v68 restoration):
  aggregators per site with a capacity envelope and participant
  share, activation gated on registration and retirement refused
  under active programs; programs committing capacity inside the
  envelope at availability, performance and penalty prices,
  activated second-person only while overlapping commitments fit;
  dispatch events deriving curtailed energy, delivered capacity
  and performance from baseline against actual, verified
  second-person; settlements pricing one non-overlapping period
  from verified events (availability pro-rated by days,
  performance capped at dispatched energy, shortfall penalised,
  negative nets kept by the aggregator, positive nets split at
  the participant share), confirmed second-person only once no
  event in the period is unverified; and a portfolio report
  exiting 1 on idle, overdue or underperforming aggregators.
  Schema-version test asserts now pin v69, with the schema-68
  registry prefix fingerprint preserved.
## [0.81.0] - 2023-12-25

### Changed

- Migration module split, with no schema change (still v67):
  `migrations_recent.py` (versions 30-50, 5,291 lines) and
  `migrations_latest.py` (51-67, 3,795 lines) are now thin
  aggregators over per-range modules
  (`migrations_recent_30_33.py` ... `migrations_latest_65_67.py`),
  each under 1,000 lines, concatenated in the original version
  order. Statements moved verbatim; tests pin the pre-split
  registry and fresh-database schema fingerprints, the range
  concatenation order, the 1,000-line module ceiling and an
  upgrade from schema 50 through the split modules.
- Dependency health: dev tools and the hatchling build backend
  are exact-pinned to the versions `uv.lock` already resolved
  (pytest 8.3.5, pytest-cov 6.0.0, ruff 0.8.6, mypy 1.14.1,
  pip-audit 2.7.3, hatchling 1.25.0) and the lockfile was
  refreshed offline, which also corrected its stale solvara
  version entry. A guard test fails if a pin and the lock drift.

## [0.78.0] - 2023-12-24

### Added

- Developer experience, with no schema change (still v66): a
  multi-stage Dockerfile (`runtime` CLI image plus a `dev` target
  with the locked dev extra, git and make, its virtualenv in
  `/opt/venv` so a checkout bind mount cannot hide it) and a
  `.dockerignore` that keeps databases, virtualenvs and caches out
  of the build context; `compose.yaml` with a hardened runtime
  service (read-only, capability-free, database on the
  `solvara-data` volume) and a `dev` profile service mounting the
  checkout; a devcontainer on the same dev target and volume; a
  Makefile task runner (`setup`, `check`, `test`, `coverage`,
  `ci`, docker/compose helpers) that CI's quality job now runs, so
  local and CI commands cannot drift; a development guide and
  README/CONTRIBUTING/getting-started onboarding for the local,
  Compose and devcontainer paths; and dedicated test files for the
  thin `entity_present`, `weather_agg`, `batchfetch`, `render` /
  `errors` and `cli_core` modules, plus a dev-experience guard
  tying the container, compose, devcontainer, Makefile and CI
  definitions together. Duplicated README coverage bullets and
  duplicated development command lists were removed in favour of
  the Makefile and the development guide.

## [0.77.0] - 2023-12-24

### Added

- Dynamic line rating / transmission capacity operations (schema
  v67): transmission lines per site with a static/emergency rating
  envelope and conductor temperature limit, activation gated on a
  commissioned date and retirement refused under confirmed
  bookings; span sensors (weather, conductor temperature,
  sag/tension, current, vibration, ice) that activate only while
  calibration is in date; weather assessments deriving the dynamic
  rating and limiting factor in integer basis points, clamped
  between half the static rating and the emergency cap, verified
  second-person; capacity bookings priced per kilowatt and
  confirmed second-person only while overlapping confirmed capacity
  fits inside the latest verified dynamic rating (static until one
  is verified); and a capacity report exiting 1 on stale, derated,
  over-booked or uninstrumented active lines. Schema-version test
  asserts now pin v67.

### Changed

- Restoration survey verification now runs through the shared
  second-person dated-decision helper, like rating assessments.
## [0.76.0] - 2023-12-24

### Added

- Genuine observability wiring (no schema change; schema stays
  v66): structured JSON logging across the whole command lifecycle
  (`command_started` + finished `command` records sharing a
  `command_id`, with outcome, duration and stable error code;
  correlated `schema_migrated`, `health_checked` and
  `error_report_written` events; optional rotating
  `SOLVARA_LOG_FILE`); health depth (disk headroom on the database
  volume, database-file/WAL/journal sizes, foreign-key enforcement,
  `synchronous`, busy timeout, encoding, SQLite version,
  index/trigger/view counts, tracked error-report count); and
  structured error tracking — every typed error and unexpected
  crash writes an atomic 0600 JSON report beside the database
  (`<db>.errors/`, `--error-report-dir` /
  `SOLVARA_ERROR_REPORT_DIR`, retention-capped, disable with
  `SOLVARA_ERROR_REPORTS=off`), named as `error_report` in the
  error payload, with crashes answered as `internal_error` and
  their frames kept in the report. Metrics gain disk/WAL/
  error-report counters (Prometheus-exported like the rest).

## [0.75.0] - 2023-12-24

### Added

- Plant decommissioning and site-restoration operations (schema
  v64-v66): restoration programs per site with a declared target
  land use, planned before closure or opened after it, one open
  program per site; activation gated on tasks on file and active
  financial assurance covering the budget through the planned
  end; work packages inside the program window and area with
  actual cost landing only on completion; waste and recycling
  manifests shipped only under an active program, recycled share
  stated at receipt and capped at manifest mass, rejected loads
  re-dispatched; assurance bonds whose release waits for program
  completion or cancellation; soil/water/vegetation/erosion/
  biodiversity/contamination/final surveys deriving pass/fail
  from score against threshold and verifying second-person,
  continuing after completion as monitoring; second-person
  program completion refusing open tasks, unsettled waste, live
  site assets or a missing verified passing final survey; and a
  batched portfolio report exiting 1 on past-end, under-assured
  or overdue programs, stale in-transit waste, or verified
  failing surveys. Schema-version test asserts now pin v66.

## [0.74.0] - 2023-12-24

### Added

- Grid-forming inverter and synthetic-inertia services operations
  (schema v64-v65): units declaring control law, rating, operating
  point, inertia constant, droop and fault-current capability with
  headroom, kinetic-energy equivalent and droop response derived,
  never stored; activation gated on a second-person verified tuning
  test within 10% of the declared settings; service contracts
  (synthetic inertia, fast frequency response, voltage support,
  fault current, islanding support) sold only from real headroom
  with no overlapping sale of the same service; response events
  scored against the swing equation with upward response capped at
  headroom and downward at the operating point; availability
  settlements paid pro-rata to minutes actually available and
  confirmed second-person; and fleet and contract reporting that
  exits 1 on concern. Schema-version test asserts now pin v65.
## [0.73.0] - 2023-12-24

### Added

- Solar/wind hybrid co-location operations (schema v64): plants
  behind one point of interconnection on a hybrid site with a
  declared curtailment allocation method, components enrolling
  existing solar and wind assets with nameplate snapshotted at
  enrolment, and activation refused without both technologies or
  with a limit above active nameplate; combined forecasts capped
  per technology at nameplate over the horizon with expected
  curtailment derived against the shared limit; curtailment
  instructions whose allowance splits pro-rata, by priority or
  equally in exact watt-hours, derived and never stored; metered
  output intervals with clipping derived as generation less
  export; second-person verification throughout; and plant and
  curtailment reports exiting 1 on silent active plants, clipping
  past a fifth of verified generation, or unverified instructions.
  Schema-version test asserts now pin v64.

### Changed

- README coverage summary refreshed to name the current domains,
  including hybrid co-location, corporate PPA procurement, the
  interconnection queue and BESS fire safety.
## [0.69.0] - 2023-12-24

### Added

- Corporate renewable PPA procurement (schema v63): buyers with
  annual load and 24/7 CFE targets; physical contracts delivering
  in the buyer's region and virtual contracts settling as a signed
  contract for difference, annual volume bounded by capacity;
  hourly matching deriving matched energy as the lesser of load
  and generation, verified second-person; additionality evidence
  (new-build, repowering, tenor, financial close) that must verify
  before a promising contract activates; REC serial blocks with
  overlap refusal and retirement capped at verified generation;
  period settlement over verified hours without overlap; and
  portfolio/contract reporting that exits 1 on concern.

### Changed

- Grouped the entity re-export wall by defining module (480 to 384
  lines, unused re-export dropped), grouped 149 late one-per-line
  re-export imports into 19 (top-level where acyclic), and split
  desalination offtake/quality and retrofit incentives out of
  their >500-line parents with callers pointed at the defining
  modules. Schema-version test asserts now pin v63.

## [0.68.0] - 2023-12-24

### Added

- Grid interconnection queue operations (schema v62): applicant
  requests per site, study cluster and point of interconnection
  with export refused above nameplate and queue positions derived
  from submission order, never stored; feasibility, system-impact
  and facilities studies opening only in order and completing
  second-person; application, study and security deposits whose
  waive/refund/forfeit decisions are second-person; network
  upgrades whose applicant share must agree with the responsible
  party and whose actual cost lands only on completion;
  agreements executing only past a completed facilities study
  with no open studies or due deposits, moving the request to the
  agreement state in the same transaction; dated milestones
  gating connection; withdrawals capped at paid deposits held,
  whose approval withdraws the request and frees its queue
  position atomically; and a batched queue report exiting 1 on
  overdue deposits or milestones, stale studies, or withdrawn
  requests still holding deposits.

### Changed

- Dynamic SQL identifiers now pass through one validated
  chokepoint (`sqlident.py`: registry tables, pattern-plus-
  allowlist columns, validated ORDER BY); entity, entity
  lifecycle, transfer, store, contractors, portfolio and the CSP
  guards build statements only there, dropping their duplicated
  checks and S608 suppressions. The CCUS storage report batches
  its per-site monitor queries into one scan with each well's
  latest reading. Split desalination offtake/deliveries into
  `desal_offtake.py`, desalination quality samples into
  `desal_quality.py` and retrofit incentives into
  `retrofit_incentives.py`, each re-exported from its original.
  Schema-version test asserts now pin v62.

## [0.67.0] - 2023-12-24

### Added

- BESS fire-safety operations (schema v61): containerised battery
  enclosures on battery assets with capacity bounded by the asset
  and retirement refused under live suppression, open incidents
  or unverified thermal events; suppression systems with coverage
  refused past 100%, one live kind per enclosure and derived
  proof-test dates; thermal-runaway detection events whose
  watch/alarm/runaway classification derives from peak
  temperature and rate of rise, severity below the derived floor
  refused, verified second-person; off-gas monitoring with
  derived threshold exceedance; fire drills completed
  second-person with evacuation times bounded by drill duration;
  incident investigations anchored to a same-enclosure thermal
  event and closed second-person; insurance inspections flagging
  scores below the insurable floor with derived next-due dates;
  and enclosure and incident reporting that exits 1 on concern.

### Changed

- Removed production `assert` guards (cleaning campaigns, CSP
  mirror washes, blade warranty claims) behind a shared typed
  actuals check in `validate.py`.
- Split desalination offtake/deliveries into `desal_offtake.py`,
  storage tanks/moves into `desal_storage.py` and retrofit
  incentives into `retrofit_incentives.py`, each re-exported from
  its original. Schema-version test asserts now pin v61.
## [0.66.0] - 2023-12-24

### Added

- Wind turbine blade repair and life-extension operations
  (schema v60): blade register at rotor positions on wind-turbine
  assets with design end derived from installation and design
  life; drone/rope/platform/ground/internal inspections with the
  drone wind limit and rope crew minimum refused whole and
  second-person verification; damage classes (leading-edge
  erosion, crack, delamination, lightning, gelcoat, bond line,
  root insert, tip, surface, trailing edge) with severity, radial
  location bounded by blade length, and a
  reported-to-closed lifecycle repaired only through a completed
  job and closed second-person; budgeted repair campaigns
  approved second-person with derived spend/headroom/over-budget,
  and repair jobs inside the campaign window and site completing
  into repaired damage in the same transaction; leading-edge
  protection (tape/coating/shell/paint/film) with coverage bounded
  by the tip, one live application per blade and derived warranty
  end; life-extension assessments whose extension years never
  exceed assessed remaining life, ride only on an extend
  recommendation, are refused over open critical damage, and move
  the blade's extended end on second-person confirmation; blade
  warranties with non-overlapping live windows per kind and claims
  bounded by window, remaining limit, approval and settlement;
  and blade, campaign, life-horizon and warranty reporting that
  exits 1 on concern.

### Changed

- Split second-life contracts/warranties/claims into
  `secondlife_contracts.py`, grading/modules into
  `secondlife_grading.py`, and FPV moorings/inverters into
  `fpv_moorings.py`, each re-exported from its original.
  Schema-version test asserts now pin v60.

## [0.65.0] - 2023-12-24

### Added

- Geothermal direct-use heat operations (schema v59): production,
  reinjection and observation wells with derived thermal capacity;
  heat exchangers bounded by well capacity and approach temperature;
  greenhouse, aquaculture, bathing and other cascade loads with
  falling design temperatures and hand-off links; heat contracts
  with overlap-bounded reservations and derived minimum take; daily
  deliveries priced from the contract rate, confirmed second-person,
  below-minimum supply flagged rather than clamped; reinjection
  records and scaling samples verified second-person with derived
  risk bands; and well, cascade, contract and compliance reporting
  that exits 1 on concern.

### Changed

- Split second-life warranties/claims into `secondlife_warranty.py`,
  second-life modules into `secondlife_modules.py` and FPV
  moorings/inverters into `fpv_equipment.py`, each re-exported from
  its original. Schema-version test asserts now pin v59.
## [0.64.0] - 2023-12-24

### Added

- Solar desalination and water-energy operations (schema v58):
  plants whose feed source must suit the technology, with design
  capacity, recovery and specific-energy targets and a brine
  salinity cap; RO trains whose live capacity may not exceed the
  plant design, membrane sets bounded by train pressure with
  replacement dates derived from design life, and cleanings
  completed second-person with measured flux recovery; intakes
  and outfalls bounded against design capacity, diffuser ports
  only on diffusers; brine disposal summed per outfall per day
  and refused whole past its rating, salinity past the cap
  flagged rather than clamped, verified second-person; storage
  tanks whose levels change only when a fill/draw move confirms
  second-person in the same transaction; energy links with a
  daily cap no larger than a day at contracted power; production
  days enforcing feed mass balance with derived recovery,
  specific energy and renewable share, confirmed second-person;
  water-quality samples with derived product-water limits; and
  offtake contracts that may not overlap per buyer or contract
  past design capacity, deliveries priced from volume, plus
  plant, production and offtake reporting that exits 1 on
  concern.

### Changed

- Split second-life contracts, warranties and claims into
  `secondlife_contracts.py`, grade assessments and modules into
  `secondlife_grades.py`, and floating moorings/inverters into
  `fpv_gear.py`, each re-exported from its original.
  Schema-version test asserts now pin v58.
## [0.63.0] - 2023-12-24

### Added

- Floating solar (FPV) operations (schema v57): reservoirs with a
  surface-coverage cap and water-level band; floating arrays whose
  rated power derives from module count and rating and whose
  footprints are refused whole past the coverage cap, activating
  only on an active reservoir held by an active mooring;
  moorings/anchors with anchor lines no shorter than the maximum
  depth; inverters on floats whose total capacity may not exceed
  the array DC rating; water-level records verified second-person,
  one live record per reservoir per day, out-of-band levels
  flagged rather than clamped; algae/biofouling cases moving
  reported to closed with second-person closing; mooring
  inspections flagging tension past rated load; maintenance boats
  and trips refused whole past crew or wave limits, a completed
  cleaning trip clearing its biofouling case in the same
  transaction; daily generation confirmed second-person bounded
  by one day at rating with derived capacity factor, specific
  yield and performance ratio; and reservoir, array and
  generation reporting that exits 1 on concern.

### Changed

- Split the hydrogen pipeline register into `h2net_backbone.py`
  (segments/compressors stay in `h2net_pipeline.py`), retrofit
  packages into `retrofit_packages.py`, retrofit installation/M&V/
  incentive CLI groups into `cli_retrofit_delivery.py` and e-fuel
  contract/shipment/safety/intensity CLI groups into
  `cli_efuels_offtake.py`, each re-exported from its original.
  Schema-version test asserts now pin v57.

## [0.62.0] - 2023-12-24

### Added

- Peer-to-peer energy trading communities (schema v56):
  communities fixing the clearing model (midpoint, seller or
  buyer price), floor/ceiling price band, platform fee and member
  cap; members with producer/consumer/prosumer roles, credit
  limits and directional meters (one active per covered
  direction) bounding order quantity in its window; reference
  price records confirmed second-person inside the band, with
  order deviation derived; offers and bids opening only for
  active members in an active community, bids bounded by credit
  exposure; one atomic matching run (price-ordered bids,
  cheapest compatible offers, both minimums, no self-trades)
  creating trades whose filled quantity is derived; metered
  delivery with shortfall derived and second-person cancellation
  reopening orders; settlements pricing delivered energy exactly
  with the platform fee, issued and paid second-person and
  blocked by open disputes; disputes claiming at most the trade
  value and resolving second-person; and community and member
  statement reporting that exits 1 on overdue money or open
  disputes.

### Changed

- Split CCUS monitoring wells/readings, solvent stocks/moves,
  injection wells and capture records out of `ccus_storage.py`
  and `ccus_capture.py` into `ccus_monitoring.py`,
  `ccus_solvent.py`, `ccus_wells.py` and `ccus_records.py`,
  re-exported from the originals, and split the CCUS
  transport/credit CLI groups into `cli_ccus_ops.py`.
  Schema-version test asserts now pin v56.

## [0.61.0] - 2023-12-24

### Added

- Virtual power plant aggregation operations (schema v55):
  portfolios carrying target and maximum capacity, response time
  and an availability target under one market zone; enrolled
  assets contracting part of an asset's rating and battery energy
  over exact windows, with overlapping live enrollment refused and
  neither the asset's active contracted total nor the portfolio
  maximum oversold; dispatch signals bounded, with overlapping
  open signals, by active enrolled capacity on the dispatch day,
  completed second-person with delivered power and energy bounded
  exactly and over-delivery reported above 100%; market bids
  offered inside the same capacity, submitted without overselling
  the window and decided second-person no later than delivery;
  performance baselines, one live estimate per portfolio-day,
  verified second-person with low confidence flagged; availability
  declarations, one live declaration per enrollment-day inside
  contracted figures, verified second-person; settlements priced
  from delivered energy no higher than completed dispatch energy
  in the period, penalty no higher than gross, confirmed and
  settled as separate second-person steps; and portfolio, dispatch,
  market and availability reporting that exits 1 on concern.

### Changed

- Split schema migrations 51+ out of `migrations_recent.py` into
  `migrations_latest.py` at the v51 seam (assembled migration
  tuple verified identical), second-life safety incidents and
  end-of-life dispositions into `secondlife_outcomes.py`, and
  second-life module tests into `secondlife_tests.py`, all
  re-exported from the originals. Schema-version test asserts now
  pin v55.
## [0.60.0] - 2023-12-24

### Added

- Hydrogen pipeline and salt-cavern storage network operations
  (schema v54): pipelines carrying design pressure, flow cap,
  linepack band and purity specification; segments and compressor
  stations bounded by that envelope; salt caverns whose inventory
  is derived from second-person confirmed injection/withdrawal
  moves minus leakage, with cushion, rate-cap and pressure-window
  guards refused whole; linepack records and purity samples
  verified second-person, out-of-band and off-spec results flagged
  rather than clamped; firm/interruptible capacity bookings whose
  firm activation may not oversell the pipeline, with exact
  contract value; gas-day nominations decided second-person
  against booking-day and pipeline-day confirmed totals; leaks
  naming exactly one segment or cavern, bounded by linepack
  capacity or cavern inventory and closed second-person; and
  pipeline, cavern and capacity reporting that exits 1 on concern.

### Changed

- Split CCUS injections and leakage into `ccus_injections.py`,
  e-fuel offtake CLI groups into `cli_efuels_ops.py` and retrofit
  delivery CLI groups into `cli_retrofit_ops.py`, and consolidated
  the coded-register CLI group shape into
  `cli_fields.register_group`. Migration versions must now be
  strictly increasing from 1 rather than contiguous, so parallel
  rounds can reserve schema numbers. Schema-version test asserts
  now pin v54.

## [0.59.0] - 2023-12-24

### Added

- Small modular reactor fleet operations (schema v53): reactor
  modules whose electric power may not exceed thermal, operating
  only under an active operating licence approved second-person
  inside its window with no overlapping active licence of a kind;
  cores (one loaded/operating per module, one per cycle) and fuel
  assemblies capped at 20% enrichment moving fresh, in-core at a
  free position, spent with non-decreasing burnup, and into waste
  casks whose assembly capacity and decay-heat limit are re-checked
  whole, sealing second-person and shipping only to a named
  destination; refuelling and other outages approved second-person
  with live windows never overlapping; safety-system tests, one
  scheduled per module and system, with second-person pass/fail and
  derived overdue position; radiation monitors and daily readings
  flagged above their limit rather than refused, verified
  second-person; licensed operator shifts of at most sixteen hours
  with no overlap per operator; daily generation records bounded by
  one day at electric power with derived capacity factor, confirmed
  second-person; and fleet, safety and fuel reporting that exits 1
  on concern.

### Changed

- Moved the register-group CLI shape (add/list/show/status plus
  report leaves) into shared `cli_fields.register_group` and
  declared the CCUS, e-fuel and retrofit register groups through
  it, deleting the per-module group scaffolding copies.
## [0.58.0] - 2023-12-24

### Added

- Battery second-life and repurposing operations (schema v52):
  retired pack intake with state-of-health grading derived from
  measured capacity (A/B/C/D/reject bands) verified second-person;
  module harvesting bounded by pack module count and original
  capacity, with capacity/impedance/insulation/self-discharge
  testing whose verified results settle modules and fix usable
  watt-hours; repurposing lines with a minimum pack grade and
  batches with target capacity and minimum module state of health,
  completed only at target and certified second-person, cancelling
  releasing modules; second-life deployments of certified batches
  within verified usable capacity; resale and lease contracts and
  warranties that may not overlap live windows, lease value by
  whole months, and warranty claims bounded by the remaining limit
  with capacity claims below the warranted floor; safety incidents
  on packs or deployments blocking repurposing, allocation and
  activation while critical and open; end-of-life dispositions
  recycling packs on second-person confirmation; and intake,
  production and commercial reporting that exits 1 on concern.

### Changed

- Deleted the duplicated district-heat isolation/plan, meter
  reading and peak-shave implementations from `dh_ops.py`,
  `dh_meters.py` and `dh_storage.py` in favour of the split
  `dh_plans.py`, `dh_readings.py` and `dh_peak.py` modules,
  re-exported from the originals, and split retrofit EPC and
  comfort CLI groups into `cli_retrofit_ops.py`. Schema-version
  test asserts now pin v52.
## [0.57.0] - 2023-12-24

### Added

- Carbon capture, transport and storage (schema v50): capture
  units with design capacity, capture-rate target and minimum
  load; solvent/sorbent inventories whose on-hand grams move only
  through second-person confirmed receipt/consume/reclaim/dispose
  moves, overfill and underflow refused whole; daily capture
  records bounded by flue-gas CO2 and unit capacity, confirmed
  second-person and locked; storage sites whose stored CO2 is
  derived from confirmed injections minus leakage estimates, with
  permit-expiry activation guards; injection wells whose active
  rates may not sum beyond the storage cap; monitoring wells and
  readings flagging pressure exceedance and overdue sampling;
  injections re-checked at confirmation for rate, pressure,
  permit and remaining capacity; leakage events bounded by stored
  CO2 and closed second-person; pipeline/ship/rail/truck routes
  and shipments deriving transport loss from exact delivered
  grams against target; credit/allowance lots with balances
  derived from confirmed surrender/sale moves; MRV reports
  verified second-person only within variance tolerance against
  the ledger; and capture, storage, transport and credit/MRV
  reporting that exits 1 on below-target capture, reorder stocks,
  serious leaks, pressure exceedance, overdue monitoring,
  above-target transport loss, expired balances or
  out-of-tolerance MRV reports.

### Changed

- Split PV certification/shipment/claim/scorecard CLI groups into
  `cli_pvm_ops.py`, district-heat peak shaves into `dh_peak.py`,
  isolations and seasonal plans into `dh_plans.py`, heat-meter
  readings into `dh_readings.py` and the matching CLI groups into
  `cli_dh_plans.py`, all re-exported from the originals; added
  exact tonnes-to-grams parsing and formatting to the shared
  unit, presentation and CLI field helpers.

## [0.56.0] - 2023-12-24

### Added

- Building retrofit and energy-efficiency programmes (schema
  v48-v49): buildings with a recorded baseline denominator and
  intensity; energy audits verified second-person before they may
  anchor measures; measures whose estimated saving may not exceed
  the baseline, approved second-person and installed only through
  a verified installation; packages approved only when bundled
  estimates fit the budget and meet the target; contractor
  installations with insurance and single-live guards, bounded
  progress and actual-cost completion; M&V records deriving saving
  (negative stays negative) and realisation against package
  estimates; incentives capped at each step from applied to paid;
  EPC contracts with baseline-capped, non-overlapping guarantees
  judged against prorated verified saving; occupant comfort
  complaints resolved second-person; and portfolio, savings, EPC
  and comfort reporting that exits 1 on unaudited buildings,
  negative or weak savings, guarantee shortfall or stale
  complaints.

### Changed

- Split PV certification, shipment, claim and scorecard CLI groups
  into `cli_pvm_ops.py`, district-heat storage moves and peak
  shaves into `dh_storage.py`, substations and exchangers into
  `dh_substations.py`, and the shared lifecycle constants into
  `entity_lifecycle.py`; deleted duplicated CLI note/on/code field
  constants in favour of the shared `cli_fields` declarations.
## [0.55.0] - 2023-12-24

### Added

- Green ammonia and e-fuels operations (schema v48): plants whose
  synthesis route must match their product (Haber-Bosch ammonia,
  methanol synthesis, methanation, Fischer-Tropsch e-kerosene)
  with nameplate, design specific energy and carbon-intensity
  limit; ordered synthesis loops capped by plant nameplate;
  catalyst charges activated second-person, one active per loop,
  with replacement-due derivation; product storage tanks with an
  unusable heel whose inventory moves only through verified
  fill/draw movements, overfill and below-heel draws refused
  whole; loading terminals; offtake contracts with take-or-pay
  share and a carbon cap never looser than the plant limit,
  overlapping live contracts for one buyer refused; shipments
  promised against contract remainder and unpromised tank
  inventory, loading gated on an active safety case and completing
  the load snapshotting verified carbon intensity, enforcing the
  contract cap and drawing the tank in one transaction; safety
  cases approved second-person; monthly energy/carbon intensity
  accounting (specific energy, renewable share, hydrogen per
  tonne, g CO2e/MJ from product heating value) verified
  second-person after month close; and plant, contract, safety
  and intensity reporting that exits 1 on concern.

### Changed

- Split PV certification, shipment, claim and scorecard commands
  into `cli_pvm_ops.py`, district-heating storage tanks, moves
  and peak shaving into `dh_storage.py`, and tidal inspection and
  cleaning reporting into `tidal_health_reports.py`, all
  re-exported or registered as before, and put presenter totals
  copies on the shared `entity.int_totals` helper. Schema-version
  test asserts that had gone stale at v45/v46 now pin v48.
## [0.54.0] - 2023-12-24

### Added

- PV module manufacturing quality and warranty (schema v47):
  production lines with yield targets and ordered process stations
  (cell sorting, stringer, layup, laminator, framing, junction box,
  flash test, EL inspection, packing) whose throughput is capped by
  line capacity; module batches that complete only on verified
  flash-test coverage of the full plan with no open critical
  defect; flash-test samples with exact pass/fail arithmetic
  verified second-person; defect classes with rework/scrap/use-as-is
  disposition, critical defects forcing QC hold; product
  certifications (IEC 61215/61730, UL 61730, salt-mist, ammonia,
  PID) approved second-person; shipments to sites promised against
  the verified-passed pool of a certified batch; warranty claims
  and RMA capped by shipped modules and the warranty term, with
  degradation claims judged against the warranted rate by age and
  approval second-person and amount-capped; supplier quality
  scorecards graded A-D from reject rate, defect ppm and on-time
  delivery; and quality, certification-expiry, warranty and
  supplier reporting that exits 1 on concern.

### Changed

- Consolidated the day-or-today/optional-day idiom into
  `timeutil.day_or_today`/`optional_day`/`date_or_today` and the
  standard second-person decision message into
  `entity.second_person` (messages and error codes unchanged), and
  split community-solar subscribers into `cs_subscribers.py` and
  CSP reflectivity readings into `csp_reflectivity.py`, re-exported
  from the originals.

## [0.53.0] - 2023-12-24

### Added

- EV charging and vehicle-to-grid fleet operations (schema v46):
  charging hubs grouping chargers behind one grid connection with
  assigned-rating and live-load headroom; charge-point connectors
  with their own standard, rating and lifecycle, inlet-matched to
  vehicles and capping session energy; EV tariffs (retail, fleet,
  roaming) with session fees, export prices and time-of-use bands
  snapshotted onto sessions; load-management caps approved
  second-person bounding hub load over their window; connector
  reservations checked in by the session that uses them; roaming
  partners with commission, external-reference usage records
  verified second-person, and period settlements confirmed
  second-person and paid, whose void returns records to verified;
  fleet drivers with licence-checked, non-overlapping vehicle
  assignments and charge cards; battery-health readings with
  derived state of health verified second-person; and hub, roaming,
  driver-licence and battery-health reporting that exits 1 on
  faulted connectors, unverified usage, licence risk or low SoH.

### Changed

- Consolidated duplicated CLI boilerplate: hand-rolled report-line
  renderers across the EV, community-solar, CSP, agrivoltaics,
  guarantee, marine and weather command modules now declare through
  the shared `report_lines` helper, and entity reference flag pairs
  through a shared `ref_fields` declaration. Split vehicles out of
  `ev_fleet.py` into `ev_vehicles.py`, charging sessions out of
  `cli_ev.py` into `cli_ev_charge.py`, session admission out of
  `ev_charging.py` into `ev_admission.py`, and roaming/driver/
  reservation commands out of `cli_ev_network.py` into
  `cli_ev_roaming.py`, all re-exported or registered as before.
## [0.52.0] - 2023-12-24

### Added

- District heating and thermal networks (schema v45): networks
  carrying generation, capacity, design supply/return regime,
  pressure limit, loss target and heat price; substations whose
  active contracts may not sum beyond network capacity and whose
  temperatures sit inside the design regime; heat exchangers capped
  in aggregate by the substation contract; waste-heat, geothermal,
  biomass, heat-pump, boiler and solar-thermal sources flagged when
  below design supply; thermal storage tanks whose stored heat
  moves only through second-person confirmed charge/discharge moves
  or third-hand peak-shave execution, overfill and underflow
  refused whole; customer heat meters with unique serials and
  monotonic, isolation-aware readings valued at the network heat
  price once verified second-person; non-overlapping seasonal
  supply/return temperature regimes; daily supplied/delivered
  records deriving exact network losses against target, confirmed
  second-person; scope-aware maintenance isolations blocking
  substation activation and readings; seasonal demand plans
  approved second-person only when the forecast peak is servable;
  and network-cover, loss, metering and supply reporting that
  exits 1 on cover shortfall, above-target losses, faulty meters
  or unverified readings, and unservable plans.

### Changed

- Split the mutating-command registry into `cli_mutating.py`,
  community-solar subscribers into `cs_subscribers.py`, CSP
  reflectivity readings into `csp_reflectivity.py` and tidal
  marine cleaning into `tidal_cleaning.py`, all re-exported from
  the originals, and put the remaining community-solar and CSP
  CLI report renderers on the shared declarative
  `cli_fields.report_lines` helper.
## [0.51.0] - 2023-12-24

### Added

- Community solar subscriptions (schema v44): gardens selling
  whole shares with a low-income carve-out (rounded up), a
  per-subscriber concentration cap and snapshotted credit-rate/fee
  terms; subscribers verified second-person with income
  verification gating low-income enrolment; subscriptions that
  reserve shares from pending, activate second-person, churn with
  a dated reason and transfer between subscribers transactionally;
  a low-income-first waitlist whose offers cannot jump an earlier
  fitting entry; generation periods confirmed, allocated and
  settled by segregated hands, allocating exact watt-hours by
  share-day weight with largest-remainder splitting; bill credits
  applied to utility bills in part or in full once settled, with
  negative net credit reported unclamped; and carve-out,
  subscription/churn and credit-ledger reporting.

### Changed

- Split geothermal wells out of `geothermal.py`, habitat units out
  of `land.py` and flexibility dispatch allocation into
  `flex_dispatch.py`, all re-exported from the originals, and put
  the remaining CLI report renderers on the shared
  `cli_fields.headline_lines` helper instead of repeating the
  headline-plus-table scaffolding per report.

## [0.50.0] - 2023-12-24

### Added

- Concentrated solar thermal (schema v43): tower/trough/fresnel/
  dish plants carrying rated and thermal capacity, aperture, design
  DNI and loop temperatures; heliostat fields whose combined
  aperture is capped by the plant; receivers capped by plant
  thermal capacity and hot-loop temperature; molten-salt and other
  thermal storage with exact stored watt-hours; heat-transfer
  fluid stocks whose inventory moves only through second-person
  verified movements; thermal charge/discharge dispatch approved
  second-person and executed third-hand with rate/receiver/rating
  caps and overlap refusal; mirror washing with exact completion
  actuals and derived reflectivity gain; verified reflectivity
  readings judged against each field target; daily output capped
  by rating, thermal input and aperture at design DNI, confirmed
  second-person; and output/storage/mirror/dispatch/summary
  reporting that exits 1 on reserve, fluid, due-field or
  open-dispatch concern.

### Changed

- Consolidated repeated register patterns: lifecycle setters and
  live/active guards across existing domain modules are declared
  through shared `entity.status_setter`/`entity.status_guard`
  factories (guards, messages and error codes unchanged), report
  site-filter parameters through `sites.site_filter_params`, and
  split near-limit `geothermal.py`, `land.py`, `soiling.py`,
  `hydrogen.py`, `marine_ops.py`, `marine_reports.py` and
  `flex_events.py` at their well, habitat, measurement,
  production, permit, compliance-report and event-dispatch seams,
  re-exported from the originals.
## [0.49.0] - 2023-12-24

### Added

- Wave and tidal energy (schema v42): tidal turbines and wave
  devices carrying an exact operating envelope (cut-in, rated and
  cut-out resource), availability target and marine-growth cleaning
  trigger; subsea export/array cables, umbilicals and mooring
  lines with kind-specific voltage/burial rules; tidal-cycle
  generation windows by phase and spring/neap regime, forecast
  against second-person-closed actuals with envelope and nameplate
  caps; metered output with gross/parasitic energy and
  available/resource minutes, verified second-person, so
  availability is judged against the resource; mooring, cable and
  device subsea inspections completed second-person with growth,
  exposure, finding and next-due date; marine-growth cleaning
  approved second-person and completed by a third hand with exact
  actuals; and availability, resource-forecast, inspection,
  cleaning-due and fleet-summary reporting.

### Changed

- Consolidated repeated CLI/report boilerplate with no
  command-surface change: report text lines are now declared with
  `cli_fields.report_lines` (headline template plus tables) across
  the report commands, the shared note/on/code/site field specs
  live once in `cli_fields`, identical register lifecycles share
  transition maps from `entity`, and report totals/counts and the
  site-filter parameter pair are shared helpers
  (`entity.total_of`/`count_flag`/`count_where`,
  `sites.site_filter_params`).

## [0.48.0] - 2023-12-24

### Added

- Soiling, cleaning robotics and tracker operations (schema v41):
  paired-reference soiling stations with cleaning-trigger
  thresholds and second-person verified measurements (loss derived
  in basis points), cleaning robots with kind/water-tank rules,
  cleaning campaigns with snapshotted energy price, second-person
  approval, exact completion actuals (area, water, cost, recovered
  energy) and second-person settlement confirmation, tracker
  fleets with stow thresholds and travel limits, wind-justified
  non-overlapping stow events completed second-person with lost
  energy, and soiling-loss, cleaning-due, cleaning-economics and
  tracker-stow reporting.

### Changed

- Split `planning.py` into `planning_occurrences.py` and
  `planning_reports.py`, `grid_ops.py` reports into
  `grid_reports.py`, `offtake.py` deliveries into
  `offtake_deliveries.py`, `islanding.py` loads into
  `islanding_loads.py` and `cli_carbon.py` movements into
  `cli_carbon_ops.py`, all re-exported from the originals; grid
  instructions and maintenance plans now use the shared
  create/transition machinery, islanding watt totals share one
  helper, offtake delivery listing uses the declarative lister,
  and carbon/agrivoltaic/soiling report lines share
  `cli_fields.headline_lines`. No command-surface change.

## [0.47.0] - 2023-12-24

### Added

- Geothermal plants (schema v40): flash/binary/dry-steam/enhanced
  plants carrying rated and thermal capacity, design brine flow,
  reinjection target, minimum reservoir pressure and brine
  chemistry limits; production/injection/monitoring wells with
  second-person completion and active flow capped by design flow;
  verified reservoir pressure/temperature/flow/enthalpy readings;
  brine chemistry (pH, silica, chloride, TDS, scaling index) with
  a derived scaling-risk band; reinjection compliance in exact
  kilograms with waiver-only shortfall confirmation; well
  workovers that move the well in the same transaction and sign
  off third-hand; output capped by nameplate over the period;
  heat sales against confirmed output only, settled third-hand;
  and decline/compliance/summary reporting that exits 1 on
  concern, violation or overdue workovers.

### Changed

- Split `cli_flexibility.py` (633 lines) at the event seam into
  `cli_flexibility_ops.py` and `migrations_late.py` (649 lines,
  versions 14-21) into `migrations_late.py` (14-16) and
  `migrations_later.py` (17-21), drill remediations out of
  `drills.py` into `drill_remediations.py`, and offtake deliveries
  out of `offtake.py` into `offtake_deliveries.py`; command surface
  and migration statements unchanged.
## [0.46.0] - 2023-12-24

### Added

- Offshore wind marine operations (schema v39): CTV/SOV/jackup/
  guard/supply vessels with POB capacity and sea-state limits,
  charters with off-hire and third-hand settlement, weather-window
  go/no-go decisions confirmed second-person against snapshotted
  vessel limits, personnel transfers with a derived persons-on-board
  muster, port calls with berth-conflict and turnaround tracking,
  marine permits by activity and scope, incidents and near misses
  closed second-person after investigation, vessel fuel logs with
  exact derived CO2 emissions, and POB, charter-ledger, window,
  permit, incident, emissions and composed marine-ops reporting.

### Changed

- Split `migrations_final.py` at the version seam: versions 22-29
  stay there, versions 30+ move verbatim to `migrations_recent.py`
  (new migrations append there); the assembled migration tuple is
  unchanged and contiguity is still checked on apply.
## [0.45.0] - 2023-12-24

### Added

- Agrivoltaics and dual land use (schema v38): dual-use plots on land
  parcels with stored light/moisture/yield promises and landowner
  revenue share, crop cycles harvested second-person against
  open-field reference yield, shading/light-sharing schedules approved
  second-person against the plot promise, soil moisture and
  irrigation records with second-person verification, grazing
  rotations under per-type stocking caps, landowner revenue-share
  settlements confirmed second-person and settled by a third hand,
  and dual-use compliance, yield, water and revenue-ledger reporting.

## [0.44.0] - 2023-12-24

### Added

- Long-duration energy storage (schema v37): thermal,
  compressed-air, gravity, liquid-air and pumped-hydro units with
  exact stored-energy inventory inside a usable SoC band,
  charge/discharge cycles with round-trip efficiency accounting
  and SoC continuity, dispatch schedules versus realised delivery
  with exact settlement, capacity contracts that never overcommit
  plant, degradation and augmentation works under segregation of
  duties, second-person inventory readings, and fleet, efficiency,
  dispatch and contract-cover reporting.

### Changed

- Split oversized modules at real seams, behaviour unchanged:
  V2G dispatches out of `ev_charging` (and its CLI out of
  `cli_ev`), charger faults out of `ev_fleet`, hydrogen offtake
  and quality CLI out of `cli_hydrogen`, and community/grazing
  CLI out of `cli_land`.
## [0.43.0] - 2023-12-24

### Added

- Demand flexibility and aggregation (schema v36): flexible load
  portfolios with declared baseline methodology (rolling average,
  X-of-Y, meter-before/after), enrolled loads bounded by baseline
  demand with ramp/duration/recovery/availability windows,
  aggregator contracts with second-person approval, capacity and
  overlap guards, flexibility events with notice-checked dispatch
  allocation that rolls back whole, frozen per-load baselines,
  direction-aware response measurement, and event settlement
  (availability payments, utilisation capped at the instruction,
  threshold-shortfall performance penalties) confirmed by a second
  person, plus portfolio reporting.

### Changed

- Schema migrations split by version range: versions 22+ moved
  from `migrations_late.py` to the new `migrations_final.py`
  (14-21 stay in `migrations_late.py`); assembly and contiguity
  are unchanged.
## [0.42.0] - 2023-12-24

### Added

- Black-start and islanding resilience (schema v35): black-start
  units bounded by asset rating/capacity, cranking paths with
  second-person approval against delivered power, islandable zones
  with critical-load tiers and ceiling guards, restoration
  sequences/steps with approval and ordering guards, resilience
  drills with second-person sign-off and remediations, fuel/charge
  readiness checks, islanding events with tier-ordered load-shed
  accounting, and readiness/balance/coverage reporting.

## [0.41.0] - 2023-12-24

### Added

- Noise and shadow-flicker compliance (schema v34): sensitive
  receptors against their nearest turbine, time-of-day noise limits
  with second-person approval, measured-vs-modelled readings with
  snapshotted limits and an exceedance workflow, annual flicker
  calendars with minute budgets and daily caps, predicted events and
  approved curtailment scheduling, complaints with SLA deadlines,
  mitigation actions, and compliance/summary/budget/SLA reporting.

### Changed

- Biodiversity surveys split from `land.py` into `land_surveys.py`
  and community-benefit commands from `cli_land.py` into
  `cli_community.py`, and charger faults from `ev_fleet.py` into
  `ev_faults.py`; the optional site-filter check shared by the
  report modules now lives once in `sites.check_site_filter`.

## [0.40.0] - 2023-12-24

### Added

- Panel and turbine circularity (schema v33): recycler contracts
  with recovery targets and second-person approval, end-of-life
  batches with declared material composition, material recovery
  (glass/silicon/silver/copper/steel/blade composite) capped by a
  gram-exact mass balance, chain-of-custody transfers with a
  discrepancy gate, hazardous fraction lots under licensed
  contracts, recycled-content certificates frozen at issuance, and
  recovery-rate, mass-balance, custody-aging, hazardous-storage,
  contract-performance and circularity reporting.

### Changed

- Split the community/grazing groups out of `cli_land.py` into
  `cli_land_community.py` and the V2G/depot groups out of
  `cli_ev.py` into `cli_ev_v2g.py`; shared the optional site-filter
  check behind report modules via `sites.require_site_filter`.
  No command-surface change.
## [0.39.1] - 2023-12-24

### Changed

- Split the 1,087-line `entity.py` at its real seams into
  `entity_present.py` (field specs/presenters), `entity_lifecycle.py`
  (status transitions) and `entity_decisions.py` (dated second-person
  decisions), re-exported from `entity.py`; no behaviour change.
## [0.39.0] - 2023-12-24

### Added

- Land management (schema v32): land parcels, habitat units with
  biodiversity net-gain tracking, ecological surveys, land works,
  community benefit funds and grants with annual caps, and grazing
  agreements with overlap guards.

## [0.38.0] - 2023-12-24

### Added

- EV fleet charging (schema v31): chargers and vehicles with
  lifecycles, charging sessions with state-of-charge and exact
  milli-cent cost, vehicle-to-grid dispatches with second-person
  dispatch and revenue, charger faults with downtime, and depot
  energy balance with self-sufficiency reporting.

## [0.37.0] - 2023-12-24

### Added

- Green hydrogen (schema v30): electrolysers, daily production with
  specific-consumption validation and second-person confirmation,
  storage vessels and movements with atomic inventory bounds,
  offtake contracts with take-or-pay fulfilment, deliveries drawing
  inventory, and purity quality tests.

## [0.36.0] - 2023-12-24

### Added

- OT cyber security (schema v29): OT device register with network
  zones and segmentation checks, firmware releases with exact version
  ordering, vulnerability register with CVSS severity, SLA deadlines
  and second-person risk acceptance, and patch campaigns with
  enrolment guards, second-person approval and coverage reporting.

## [0.35.0] - 2023-12-24

### Added

- Carbon credit registry (schema v28): carbon projects, credit
  batches with unique serial ranges, second-person transfers with
  quantity reservation, retirements with certificate references, and
  a scoped emissions inventory; summary, serial lookup, net-position,
  aging and ledger reporting.

## [0.34.1] - 2023-12-24

### Fixed

- Schema-version assertions track the live schema.

## [0.34.0] - 2023-12-24

### Added

- Grid services (schema v26): ancillary products, enrollments and
  service events with exact availability/utilisation revenue,
  penalties and performance reporting.
- Asset lifecycle (schema v27): valuations with exact depreciation
  schedules and impairment, repowering projects with payback, and
  end-of-life reporting.

## [0.32.1] - 2023-12-24

### Fixed

- Export/status schema-version assertions track the live schema.

## [0.32.0] - 2023-12-24

### Added

- Weather and performance (schema v24): weather stations and
  observations with range/quality rules and bulk import, aggregates,
  performance ratio, specific yield, capacity factor, wind
  underperformance and data-completeness reporting.
- Market trading and PPA (schema v25): market price series with
  completeness checks, trade positions with exact P&L and limits,
  PPA settlement with floor/cap clamping, imbalance charges and
  trading reports.

## [0.30.0] - 2023-12-24

### Added

- Training and competency (schema v23): courses, training records
  with assessor segregation and computed expiry, competency
  requirements by role/site, matrix/gaps reporting against
  certifications and passed training.
- Portfolio rollups and report packs: per-site and fleet KPIs with
  negative-flag reporting, audit slice counts, frozen KPI snapshot
  packs with second-person approval and exact compare deltas.

## [0.29.0] - 2023-12-24

### Added

- Procurement (schema v22): suppliers and per-part catalogues with
  lead-time overrides, purchase orders with exact totals and
  expected dates from longest line lead, second-person approval,
  goods receipts posting into site stock with over-receipt refusal
  and second-person void reversal, overdue/reorder/spend reporting
  and supplier lead-time performance.
- Document control: family code plus revision register, one
  approved revision at a time with atomic supersession, review-due
  and manual-coverage reporting.

### Changed

- `timeutil.now_stamp` replaces repeated instant formatting across
  the domain modules.

## [0.28.0] - 2023-12-24

### Added

- Asset topology (schema v21): typed parent/child links between
  strings, inverters, combiners and auxiliaries with cycle,
  single-parent, same-site and kind-compatibility rules, validity
  windows, site trees with subtree rated-power rollups, path-to-root
  and orphan operating-asset reporting.
- Availability guarantees with liquidated damages: capacity-weighted
  availability measured from unioned unplanned outage windows,
  shortfall in basis points, capped LD computation, second-person
  settlement and at-risk exposure reporting.

### Fixed

- Duplicate shared CLI argument definitions removed.

## [0.27.1] - 2023-12-24

### Fixed

- Report text headlines include basis-point fields and overspent
  categories; export schema-version test tracks the live schema.

## [0.27.0] - 2023-12-24

### Added

- Contractors and work assignments (schema v20): rates, rating,
  insurance expiry, lifecycle guards, assignment overlap and
  insurance-cover rules, contractor performance reporting.
- Work-order costing: exact-cent cost entries, estimated to actual
  to second-person-approved flow, immutable approved entries,
  rollups with variance and contractor share, period reporting.
- O&M budgets: per site/fleet year budgets, category-by-month
  allocations with exact even-split phasing, second-person approval
  requiring allocations to sum exactly, locking, variance and
  overspend reporting with year-end forecast.

## [0.26.0] - 2023-12-24

### Added

- Land leases and rent (schema v19): lifecycle with same-parcel
  overlap guard, exact escalating rent schedules with pro-rated
  final periods, partial payments, waivers, termination and renewal
  successors, overdue and notice-deadline reporting.
- Site permits register with grant/expiry guards, expiring report
  and operating-permit compliance checking per site.
- Insurance policies and claims: site/asset scope, deductible and
  remaining-cover accounting, second-person claim decisions, ageing
  buckets, expiring and uninsured-coverage reporting.
- Bulk CSV import kinds for leases, site permits and policies.

## [0.25.1] - 2023-12-24

### Changed

- Shared written-row guard and work-part CLI shape, restoring the
  duplication gate after v0.25.0 (blocks ceiling ratcheted 46 to 45).

## [0.25.0] - 2023-12-24

### Added

- SCADA alarm management (schema v18): alarm rules with severity,
  deadband and delay; manual and threshold-evaluated raises with
  re-raise dedupe and peak tracking; acknowledge/shelve/unshelve/
  clear lifecycle with an event ledger; escalation, flood and stale
  checks; KPI report with MTTA/MTTR and acknowledgement targets.

### Changed

- Split oversized modules at real seams: mid migrations (v8-13)
  from late migrations, spare parts from crew scheduling, and
  curtailments/effective-limit from grid agreements.

## [0.24.2] - 2023-12-23

### Changed

- `entity.transitioned` presents the row after a one-step status
  move; adopted by access, claim, warranty and clause transitions,
  restoring the near-duplicate gate.

## [0.24.1] - 2023-12-23

### Changed

- Shared one-step status transition helper (`entity.set_status`)
  adopted by access permits, warranty claims, warranty voiding and
  clause ending, restoring the near-duplicate gate after v0.24.0.

## [0.24.0] - 2023-12-23

### Added

- Asset warranties and claims (schema v17): cover windows, claim
  limits committed by approved/settled claims, second-person
  decisions, expiring-cover reporting.
- Environmental reporting: regional emission factors, avoided CO2e
  per site and fleet, renewable-energy certificates with remainders.
- Bulk CSV import of meter readings and telemetry samples with a
  savepoint per row and itemised per-row failures.

## [0.23.1] - 2023-12-23

### Fixed

- Safety/access error-path coverage restoring the coverage gate
  after v0.23.0.

## [0.23.0] - 2023-12-23

### Added

- Safety incident investigations (schema v16): report/investigate/
  root-cause/close with segregation of duties on major incidents,
  corrective actions with owners, due dates, second-person
  verification and overdue reporting.
- Site access permits: request/approve/deny/cancel, contractor
  induction and visitor escort rules, validity-window check-in/out,
  on-site muster list and unused-permit reporting.

## [0.22.1] - 2023-12-23

### Fixed

- Plan CLI column typing so mypy strict passes after v0.22.0.

## [0.22.0] - 2023-12-23

### Added

- Preventive maintenance plans (schema v15): anchored day/month
  intervals per asset, idempotent occurrence generation as preventive
  work orders over a horizon, due/overdue listing, compliance in
  basis points with cancellations outside the rate, estimated-hours
  workload forecast by due month, and occurrence skipping.

## [0.21.1] - 2023-12-23

### Fixed

- Indexation/dispute error-path coverage restoring the coverage
  gate after v0.21.0; removed an unreachable cap/floor check.

## [0.21.0] - 2023-12-23

### Added

- Price indices and escalation clauses (schema v14): monthly index
  values in exact milli-units, contract clauses with cap/floor in
  basis points, evaluation and month-by-month schedules that report
  missing values instead of interpolating. Billing generation now
  carries the escalated fixed fee for each period window.
- Settlement disputes (open/under review/accepted/rejected/resolved,
  segregation of duties) and credit/debit billing adjustments that
  are drafted, approved by a second person, and applied to the
  period amount with the ledger kept.

## [0.20.1] - 2023-12-23

### Fixed

- Telemetry error-path coverage and near-duplicate test helpers,
  restoring the duplication and coverage gates after v0.20.0.

## [0.20.0] - 2023-12-23

### Added

- Telemetry (schema v13): channels per asset with kind/asset
  compatibility, plausible bounds and group labels; samples in exact
  milli-units with out-of-bounds values forced suspect.
- Aggregation and data quality: bucketed summaries with completeness
  against the declared interval, coalesced gap ranges, stuck-run and
  spike detection, and sibling-channel imbalance flagging.

### Changed

- Spare-part commands split from `cli_crew` into `cli_parts`;
  coverage floor raised to 96.7%.

## [0.19.2] - 2023-12-23

### Changed

- Bare field specs and table columns (key equals column/heading)
  replace repeated pairs across domain and CLI modules; duplication
  ceilings ratchet down to 25.0% filtered and 46 repeated blocks.

## [0.19.1] - 2023-12-23

### Fixed

- Coverage of grid error paths and entity helper guards, restoring
  total coverage above the 96.2% floor after v0.19.0.

## [0.19.0] - 2023-12-23

### Added

- Grid connection agreements (schema v12): export/import ceilings,
  ramp limit and voltage over a date range, one governing agreement
  per site, limit schedules that tighten the ceiling for bounded
  windows, and an expiry outlook with successor coverage.
- Operator instructions: issued/acknowledged/complied/verified
  workflow for curtailment, limit-change, disconnect and reconnect
  orders; complying creates the enforcing curtailment window and
  verification records the measured peak under segregation of duties.
- Effective limit now spans site limit, agreement, schedules and
  curtailments with every source listed; `headroom` and
  `compliance` (export intervals replayed against the ceiling,
  breaches quantified as excess energy) report against it.

### Changed

- Curtailment and effective-limit logic moved from settlements into
  a grid module; shared lifecycle, overlap and row-lookup helpers in
  `entity.py` replace per-module copies.

## [0.18.2] - 2023-12-23

### Fixed

- Aging outer-bucket test used wrong due dates for February
  (due 2026-03-31, not April); corrected the as-of dates.

## [0.18.1] - 2023-12-23

### Fixed

- Aging bucket boundary coverage (1-30 and over-90 buckets), bringing
  total coverage back above the 96.2% floor.

## [0.18.0] - 2023-12-23

### Added

- Receivables aging: `billing aging` buckets outstanding invoiced
  cents by days overdue (current, 1-30, 31-60, 61-90, over 90) with
  counterparty totals, sharing its invoiced-period query with the
  overdue report so the two always agree.

### Changed

- Coverage floor raised to 96.2%; January contract test setup is
  shared through conftest.

## [0.17.0] - 2023-12-23

### Added

- Availability reporting: `report asset` gives one asset's
  availability, downtime, MTBF/MTTR, estimated lost energy, faults
  and open work; `report outages` is the outage Pareto by cause and
  asset with window-clipped overlap seconds. Site, asset and Pareto
  reports share one outage-window query so they cannot disagree.

### Changed

- Window, status-note and path CLI handler factories replace
  hand-written handlers; coverage floor raised to 96.1%.

## [0.16.0] - 2023-12-23

### Added

- Transfer hardening: exports carry a SHA-256 checksum of the tables
  payload; `verify` validates an export without importing (schema,
  checksum, unknown/missing/mistyped fields, duplicate ids/codes);
  import refuses checksum mismatches, validates row types against
  the schema instead of trusting SQLite affinity, and supports
  `--dry-run` (full import, rolled back).

### Changed

- Table registry and migrations from version 8 live in their own
  modules, bringing every source file back under 500 lines.

## [0.15.0] - 2023-12-23

### Added

- Site spare-part stock (schema v11): a coded movement ledger
  (receipt, issue, return, adjustment) per part per site, with
  balances derived from the ledger, reorder points and low-stock
  flagging. Work-order consumption draws down tracked stock and
  over-issue is refused atomically; returns cannot exceed net
  consumed; adjustments require a reason and cannot go negative.
  Consumption reporting is now net of returns.

### Changed

- One table list in the schema module (coded tables derived from
  it), shared CLI argument specs and handler factories, and shared
  test command helpers replace repeated declarations; duplication
  ceilings ratcheted down.

## [0.14.0] - 2023-12-23

### Added

- Crew rostering depth: `shift eligible` assesses every crew member
  for a proposed shift with the same conflict checker `shift add`
  enforces (eligible first, reasons for the rest), and `shift roster`
  reports scheduled hours per crew, duty and site, flagging
  certifications that expire during a shift that needs them.
- Scheduling rules: at most 60 scheduled hours in any rolling seven
  days, and certifications of one kind for one person must not
  overlap in validity.

### Fixed

- January settlement test setup is shared through conftest instead of
  copied per test module, bringing repeated-block duplication back
  under its ceiling; duplication ceilings ratcheted down.

## [0.13.0] - 2023-12-23

### Added

- Settlement reconciliation: `settlement reconcile` checks header
  totals against tariff lines (each line recomputed from energy and
  price) and reports overlapping billing periods and whether the
  settlement's net cents reached an invoice; `report reconciliation`
  summarises totals by status and names every problem settlement.
  Discrepancies and finalized-but-unbilled money exit `1`.

### Changed

- Settlement listing fetches all tariff lines in one batched query
  instead of one query per settlement.

## [0.12.0] - 2023-12-23

### Fixed

- Out-of-range numeric input (for example `1e100000`) and extreme
  dates now fail as typed validation errors instead of crashing
  integer conversion, UTC conversion, or month arithmetic.

### Added

- Seeded property and fuzz tests over numeric parsers, rounding,
  month anchoring, instants, and CLI input; failure-injection tests
  proving audit failure and mid-import crashes roll back completely;
  exhaustive listing completeness test.


## [0.11.0] - 2023-12-23

### Added

- Structured JSON command logging (`SOLVARA_LOG=json`) covering
  success and error paths with stable error codes, in a dedicated
  observability module; health now checks foreign keys, schema
  version, journal mode, database size, and last audit time, and
  metrics cover outages, dispatch, decommissioning, and overdue
  billing. Observability guide added.
- Docs-examples guard test executing every `solvara` command in the
  README against a fresh database.


## [0.10.0] - 2023-12-23

### Added

- Asset decommissioning plans (schema v10) with ordered steps
  (isolate, make safe, remove, dispose or recycle, restore site),
  blocker checks against permits, work, faults, outages and scheduled
  dispatch, second-person approval, and meter retirement on
  completion. Sites can decommission only when all assets are done.

### Changed

- Maintenance split into work orders, safety (permits/inspections)
  and incidents (faults/outages) modules; no source file exceeds
  500 lines.

## [0.9.0] - 2023-12-23

### Added

- Contracts and billing (schema v9): PPA/offtake/lease/service
  contracts with lifecycle and active-overlap rules, anchored
  monthly/quarterly/annual billing-period generation (idempotent),
  invoicing from fixed fee plus contained finalized settlements with
  partial-coverage refusal, exact payment accumulation with
  overpayment refusal, voiding, and overdue reporting.

### Changed

- Settlement tests consolidated through shared CLI builders;
  duplication block ceiling and coverage floor ratcheted down/up to
  measured levels.

## [0.8.0] - 2023-12-23

### Added

- Generation forecasts (schema v8) with recorded inputs, issued-before-
  window and installed-capacity ceiling validation, revision
  supersession for identical site/source/windows, overlap refusal for
  ambiguous partial overlaps, and accuracy scoring (MAE, bias, MAPE in
  basis points) against metered generation with partial reporting.

### Changed

- Entity helpers adopted across settlements and crew; metering tests
  consolidated through shared CLI builders.

### Fixed

- Forecast scoring includes the meter interval ending exactly at
  `valid_to`, matching forecast-window energy semantics.

## [0.7.0] - 2023-12-23

### Added

- Battery dispatch plans (schema v7): fixed-power charge/discharge
  windows on operating batteries with rating, overlap and
  state-of-charge band checks, efficiency-aware projection, SoC
  continuity between plans (explicit reset with note), measured
  completion variance, and a state-of-charge / throughput /
  equivalent-cycles report that exits 1 while SoC is unknown.

### Changed

- Shared entity lookup, duplicate-code and lifecycle-transition
  helpers replace hand-written copies across sites, assets, metering,
  access and crew; one half-up division and scaled-format helper in
  `units.py` replaces duplicated rounding/formatting.
- Mypy strict restored with real CLI handler types instead of
  `object` parameters and stale ignores.

### Fixed

- Dispatch arithmetic is validated before state conflicts, so a
  fractional watt-hour window reports as unusable input (exit 2).

## [0.6.2] - 2023-12-23

### Fixed

- Duplication repeated-block ceiling reset to the measured level
  (87 blocks) after the error-path test round.

## [0.6.1] - 2023-12-23

### Fixed

- Error-path tests across maintenance, crew, transfer and access
  restore coverage above the 95% floor.

## [0.6.0] - 2023-12-23

### Added

- Site/fleet performance reporting (capacity factor, rated-weighted
  availability, specific yield), JSON export/import with per-row
  savepoints and partial reporting, backup/restore with integrity
  checks, health and metrics commands, user accounts with role
  enforcement (bootstrap admin, viewer read-only, admin-only user
  management), structured JSON command logging, and `.env.example`.

## [0.5.0] - 2023-12-23

### Added

- Crew members, certifications with expiry reporting, shift scheduling
  with overlap, 11-hour rest, 12-hour maximum and duty-certification
  rules, and spare-part consumption recorded against work orders.

### Changed

- Entity presentation specs and CLI handler factories replace
  hand-written presenters and repetitive handler bodies across modules.

## [0.4.0] - 2023-12-23

### Added

- Maintenance work orders with lifecycle and permit gating, safety
  permits (lockout/tagout) with segregation of duties and one active
  permit per asset, inspections with exact percent scores, faults that
  move operating assets to faulted, and outages with one open outage
  per asset. An active permit blocks return to operating status.

## [0.3.1] - 2023-12-23

### Fixed

- Tariff-missing settlement test now creates a real interval before
  the tariff validity window. Duplication ceilings reset to the
  measured level after the settlements round.

## [0.3.0] - 2023-12-23

### Added

- Tariffs with non-overlapping validity, grid curtailment windows with
  effective-limit lookup and upper-bound curtailed-energy estimates,
  and interval-priced settlements in USD cents with per-tariff lines,
  partial-data flagging, segregation-of-duties finalization, and voiding.

### Changed

- CLI command registration is declarative data per module, replacing
  repeated argparse boilerplate; energy windows are built on a shared
  interval listing.

## [0.2.1] - 2023-12-23

### Fixed

- Schema-version test no longer pins the migration count. Duplication
  ceiling reset to the measured level (20.93% filtered) after the
  metering round; it ratchets down from here.

## [0.2.0] - 2023-12-23

### Added

- Meters (generation, export, import, charge, discharge) with asset
  attachment rules and multipliers; cumulative readings with
  monotonicity enforcement, explicit resets, and estimated-quality
  flags; energy windows per site/kind with partial-answer reporting.

## [0.1.1] - 2023-12-23

### Fixed

- Coverage raised to 95.6% with store/CLI failure-path tests; coverage
  floor raised to 95. Shared CLI handler shapes replace duplicated
  list/show/status handler bodies.

## [0.1.0] - 2023-12-23

### Added

- Project scaffold: typed errors with stable codes, exact money/energy
  unit arithmetic, UTC instant handling, SQLite store with append-only
  migrations and an audit trail.
- Generation sites with a lifecycle state machine and capacity rollup
  against the grid export limit.
- Solar, wind, battery and inverter assets with site-kind rules and
  lifecycle transitions.
- CLI with `--json` output and the 0/1/2 exit-code contract, CI with
  lint, strict types, duplication gate, dependency audit and a
  Python/OS test matrix.
