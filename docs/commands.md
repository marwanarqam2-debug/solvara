# Command reference

Global options come before the command: `--db PATH` (or `SOLVARA_DB`),
`--actor NAME` (or `SOLVARA_ACTOR`, required for mutations), `--json`,
`--request-id ID`, `--error-report-dir PATH`, `--version`.

Exit codes: `0` answered, `1` negative or partial answer, `2` unusable
input or environment. Errors carry a stable `error` code in JSON mode.

## Core

- `init` — create or migrate the database.
- `status` — version, schema version, and row counts per table.
- `audit [--entity E] [--code C] [--limit N]` — audit trail, oldest first.
- `audit summary [--from TIMESTAMP --to TIMESTAMP | --days N
  [--as-of DATE]] [--entity E] [--code C] [--watch-actor ACTOR]
  [--watch-action ACTION]` — read-only audit rollup over a window:
  total, distinct actors/actions/entities/codes, first and last
  entry, busiest day, and counts with share (basis points) by
  actor, action, entity and UTC day. `--from`/`--to` form the
  half-open window `[from, to)`; `--days N` (default 30, 1..3660)
  is `N` whole UTC calendar days ending on `--as-of` (default
  today UTC). The two window shapes cannot be combined. `--entity`
  and `--code` scope the population exactly as in the `audit`
  listing. `--watch-actor` and `--watch-action` are repeatable
  alerting rules: an entry trips the watch when its actor exactly
  matches any watched actor **or** its action exactly matches any
  watched action (either red flag, not only their intersection),
  evaluated over
  the scoped window; the command exits `1` when at least one entry
  trips, `0` otherwise (an empty window is a clean `0`).
- `errors list [--code C] [--kind error|crash] [--command PATH] [--limit N]`
  — persistent error log entries, oldest first (`--limit 0` = all).
- `errors show ID` — one entry by report id, unique id prefix or
  request id, with its full report while that file still exists.
- `errors summary` — error totals by code/kind/command; exits `1`
  while crashes are on record.
- `errors trend [--days N] [--as-of DATE]` — errors bucketed by UTC
  day, code and kind over the `N` calendar days ending on `DATE`
  (default 30 days ending today UTC), with crash share, busiest
  day, quiet streaks and the previous equal-length window for
  comparison; undated entries and corrupt lines are counted, not
  bucketed. Exits `1` when crashes fall inside the window.

## Sites

- `site add CODE --name NAME --kind solar|wind|hybrid|storage --grid-limit-kw KW [--timezone TZ] [--commissioned-on DATE]`
- `site list [--status S] [--kind K] [--search TEXT]`
- `site show CODE`
- `site status CODE planned|commissioning|operating|suspended|decommissioned`
  — lifecycle transitions are enforced; entering `operating` requires
  at least one operating asset.
- `site capacity CODE` — rated capacity by asset kind/status against the
  grid export limit; exits `1` when operating capacity exceeds the limit.
- `site headroom [--site CODE] [--warn-bp BP]` — read-only fleet grid
  headroom against each site's static grid limit (not the effective
  agreement ceiling `grid headroom` judges at an instant): per site
  operating/installed/planned rated kW, headroom kW and bp, utilisation
  bp, and the planned pipeline (planned plus installed, maintenance,
  faulted and curtailed assets) with its projected headroom if every
  non-decommissioned asset ran at once. Sites list tightest first;
  over-limit, near-limit, pipeline-over-limit and no-recorded-limit
  sites are named, and the fleet rollup nets headroom over limited
  sites only with gross excess beside it. A zero limit means none is
  recorded: headroom is undefined and never fails alone. Exits `1`
  when any site is over its limit or its headroom is strictly below
  `--warn-bp` (default 1000 bp, i.e. 10%; exactly at the band passes);
  a pipeline that would exceed the limit is listed but exits `0`.
  An unknown `--site` is an error, never an empty report.
- `site balance --from DATE --to DATE [--site CODE]
  [--max-residual-bp BP] [--top N]` — read-only energy-balance closure
  per site over meter intervals ending in `(from, to]` (dates are
  midnight UTC; full instants with offsets also work), so readings
  taken exactly on both bounds measure exactly the window. Per site:
  generated, exported, imported, battery charge and discharge Wh/kWh
  summed over every meter of each kind (multipliers applied; retired
  meters' history still counts), sources (generated + imported +
  discharge), metered sinks (exported + charge), and the closure
  residual `sources - sinks` in Wh and bp of sources. The residual is
  the energy no meter accounts for — auxiliary consumption plus
  losses combined. No auxiliary meter kind exists in the schema, so
  the two are never split or invented: `auxiliary_wh` and `losses_wh`
  are always `null` and the residual is reported whole as
  `unaccounted_wh`. Curtailed energy never entered the site, so it is
  a memo estimate only (the `curtailment loss` upper bound, overlaps
  swept at the binding ceiling) beside `potential_wh` (generated +
  curtailed) and its bp share; it never enters the closure. A site
  with no generation or no export interval in the window, or with a
  negative non-reset interval (excluded, never netted), has no honest
  residual: it is `complete: false` with `residual_wh: null`, listed
  in `incomplete_sites`, and excluded from the rollup residual (flow
  totals still include it). Estimated, reset or window-spanning
  intervals count whole and mark the site `partial`. Sites rank by
  absolute residual bp, worst first (`--top` of them in
  `worst_sites`, default 5), incomplete sites last; the rollup nets
  the residual over complete sites only, with per-kind fleet totals
  in `by_kind`. Exits `1` when any complete site's absolute residual
  bp is strictly above `--max-residual-bp` (default 500, i.e. 5%;
  exactly at the threshold passes; a nonzero residual on zero sources
  has no bp and always breaches). Incomplete and partial sites warn
  at `0`. An unknown `--site` is an error, never an empty report.

  Example: a hybrid site generating 1000 kWh in February, exporting
  900, importing 50, charging 100 and discharging 80 has sources of
  1130 kWh and sinks of 1000 kWh, so
  `solvara --db fleet.db site balance --from 2026-02-01 --to 2026-03-01 --site SITE-01`
  reports `residual_wh: 130000` (`residual_bp: 1150`, 11.50% of
  sources — auxiliary consumption and losses together) and exits `1`
  at the default threshold; `--max-residual-bp 1150` passes exactly.

## Assets

- `asset add CODE --site SITE --kind solar_array|wind_turbine|battery|inverter --name NAME --rated-kw KW [--capacity-kwh KWH] [--installed-on DATE]`
  — capacity is required for batteries and refused for other kinds;
  asset kinds are checked against the site kind.
- `asset list [--site SITE] [--kind K] [--status S]`
- `asset show CODE`
- `asset status CODE planned|installed|operating|maintenance|faulted|curtailed|decommissioned`
- `asset age --as-of DATE [--site SITE] [--stale-days N]` — read-only
  asset age/lifecycle snapshot in current status. Age is
  `as-of - installed_on` in whole days: `installed_on` is the only
  lifecycle date stored on an asset (there is no asset
  commissioning date, and the site's `commissioned_on` is never
  attributed to its assets). Assets are banded `future`,
  `under_1y`, `1_to_3y`, `3_to_5y`, `5_to_10y`, `10y_plus` (a band
  year is exactly 365 days) or `unknown` when no install date is
  stored; unknown/future assets are counted and included in rated
  capacity (kW, plus battery kWh) by band/kind/status/site, but
  excluded from mean/median/max age rather than aged zero.
  Per-kind, per-status and per-site rollups (empty sites included),
  the ten oldest dated assets, and unknown/future chase lists are
  reported. A `planned` or `installed` asset that entered its
  status more than `--stale-days` (default `180`; exactly that many
  days passes) before the as-of day is a stale transition: entry
  is read from `created_at` for `planned` (no inbound transition)
  and from `updated_at` otherwise (every asset write is a status
  change), since no status history is stored; a status entered
  after the as-of day is flagged, never stale, and history is not
  reconstructed. Exits `1` only when a stale transition exists;
  unknown/future install dates warn at `0`. An unknown `--site`
  is an error, not an empty report.
- `asset degradation --from DATE --to DATE [--site SITE]
  [--kind solar_array|wind_turbine]
  [--max-decline-bp-per-month N] [--min-months N] [--worst N]` —
  read-only monthly capacity-factor trend. The `[from, to)` date
  window is split into calendar-month buckets (clipped at the
  edges); each generation asset (`solar_array`/`wind_turbine` in
  an installed status) gets a monthly capacity factor in basis
  points, `generation_wh * 3600 / (rated_w * bucket_seconds)`
  half-up, from its generation-meter intervals. An interval is
  attributed to the month of its end reading, and one ending
  exactly on a month boundary closes the earlier month, so
  readings taken on the first score the month just ended. A month
  only enters a slope when it is clean — a full unclipped month
  whose intervals cover it end to end with no gap and none
  estimated, reset-spanning or spanning in from before the month;
  partial months are reported flagged
  with their reasons, never averaged in. The slope is exact least
  squares over the clean months' capacity-factor bp against
  calendar-month offset: `slope_bp_per_month` is that fraction
  rounded half-up, the exact reduced numerator/denominator are
  reported beside it, and the breach judgement compares the exact
  fraction with `--max-decline-bp-per-month` (default `25`;
  exactly at the threshold passes). An asset is judged only with
  at least `--min-months` clean months (default `3`); the worst
  decliners (default `--worst 10`) rank judged assets by exact
  slope. Per-kind and fleet series aggregate clean asset-months
  only, and a kind/fleet month enters its slope only when every
  asset in the group was clean that month, so a changing clean set
  cannot fake a trend. Battery/inverter assets have no generation
  capacity factor and planned/decommissioned assets are not in
  service; both are counted as excluded, never scored zero.
  Rated power and status are the current snapshot (no rating or
  status history is stored), and the trend is not
  weather-normalised — seasonality and curtailment move it.
  Exits `1` only when a judged asset, kind or fleet slope declines
  beyond the threshold; partial or insufficient data warns at
  `0`. An unknown `--site` is an error, not an empty report.

  Example: a 100 kW array metered at capacity factors of 2000,
  1900, 1800 and 1700 bp across January–April 2026 (14880, 12768,
  13392 and 12240 kWh) has an exact slope of -100 bp/month, so
  `solvara --db fleet.db asset degradation --from 2026-01-01 --to 2026-05-01`
  reports it as the worst decliner and exits `1` at the default
  threshold; `--max-decline-bp-per-month 100` passes exactly.

## Inverter efficiency

- `inverter efficiency --from DATE --to DATE [--site SITE]
  [--min-efficiency-bp N] [--clip-threshold-bp N] [--worst N]` —
  read-only DC/AC efficiency report. No DC/AC meter kind is
  stored, so DC input is the generation-meter energy of the
  solar arrays wired directly under each inverter
  (`string_of`/`combiner_of` topology links, link-valid intervals
  only) and AC output is the generation-meter energy of the
  inverter asset itself. Intervals attribute by end reading,
  `(from, to]`, so a reading on the `--to` date closes the
  window. Efficiency is `ac_output_wh * 10000 / dc_input_wh`
  basis points half-up and unclamped — above 100% is flagged as
  a metering/topology inconsistency, never trimmed — with
  losses, DC/AC rated ratio and AC capacity factor beside it.
  An inverter is judged only when both sides are metered, DC
  input is positive and neither side is partial: no estimated
  or reset-spanning interval, none spanning in from before the
  window, no coverage gap on any contributing asset, no input
  array shared with another inverter, and the wiring links
  cover the whole window. Partial or unmetered inverters are
  listed as insufficient with their reasons and warn at `0`;
  planned/decommissioned inverters are excluded and named.
  Exits `1` only when a judged inverter's exact efficiency
  fraction is below `--min-efficiency-bp` (default `9500`;
  exactly at the threshold passes). Per-site and fleet rollups
  report metered totals beside clean totals over judged
  inverters only, mean/median/worst judged efficiency, and
  export capture (`export_wh / ac_output_wh`) with import
  energy as context — capture is not pure efficiency, since
  self-consumption, battery charging and non-inverter
  generation move it. Clipping loss is not observable (no DC
  potential or irradiance series is stored, and clipped energy
  never reaches the input meter), so the report states
  exposure instead: clean output windows averaging at or above
  `--clip-threshold-bp` (default `9900`) of rated AC power are
  clipping-suspect, and clean DC energy above the AC nameplate
  capacity of its window is an upper bound on what could have
  been clipped, never a claimed loss (`clipping_loss_wh` is
  `null`). Rated power and status are the current snapshot;
  an unknown `--site` is an error, not an empty report.

  Example: a 120 kW array wired under a 100 kW inverter,
  metered over January 2026 at 10000 kWh DC in and 9400 kWh AC
  out with 9000 kWh exported, has efficiency `9400` bp, losses
  600 kWh, DC/AC ratio `12000` bp and export capture `9574`
  bp, so
  `solvara --db fleet.db inverter efficiency --from 2026-01-01 --to 2026-02-01`
  exits `1` at the default threshold;
  `--min-efficiency-bp 9400` passes exactly. A clean one-hour
  window at 120 kWh DC and 100 kWh AC is clipping-suspect with
  20 kWh of DC above AC capacity.

## Battery dispatch

- `battery plan CODE --asset BATTERY --direction charge|discharge --starts-at TIMESTAMP --ends-at TIMESTAMP --power-kw KW --initial-soc-percent PCT [--efficiency-percent PCT] [--min-soc-percent PCT] [--max-soc-percent PCT] [--soc-reset --note TEXT]`
  — schedules a fixed-power window on an operating battery. Power must
  not exceed the battery rating, windows for one battery must not
  overlap, and the projected state of charge (after efficiency) must
  stay inside the allowed band. The initial state of charge must match
  what the previous plan left behind, unless `--soc-reset` with a note
  records a recalibration. A window whose energy is not a whole number
  of watt-hours is refused rather than rounded.
- `battery list [--asset BATTERY] [--status scheduled|completed|cancelled] [--direction charge|discharge]`
- `battery show CODE`
- `battery complete CODE --final-soc-percent PCT` — records the measured
  final state of charge; the variance against projection is reported.
- `battery cancel CODE` — only scheduled plans can be cancelled; a
  cancelled plan frees its window.
- `battery soc BATTERY` — last measured state of charge, scheduled
  stored-energy movement, lifetime charged/discharged watt-hours and
  equivalent full cycles. Exits `1` while no plan has completed yet,
  because the state of charge is then unknown rather than zero.
- `battery health --as-of DATE [--site CODE] [--min-soh-bp BP]
  [--idle-days N] [--deep-discharge-bp BP]` — read-only fleet health
  report. No measured capacity or state of health (SoH) is stored, so
  SoH is *estimated* from completed dispatch plans ending on or
  before the as-of day: per plan, implied capacity is
  `|stored Wh| / |final − initial SoC|` and implied SoH that over
  nameplate; the headline is the median of usable plans (SoC swing at
  least 500bp in the stored-energy direction; smaller or wrong-signed
  swings are counted unusable, never averaged). The estimate inherits
  each plan's efficiency assumption and SoC reporting error and is
  reported unclamped — above 100% is flagged, not trimmed. Per
  battery: nameplate/rated capacity, estimated SoH with sample count
  and min/max/latest, charged/discharged watt-hours, equivalent
  cycles (discharged over nameplate, as in `battery soc`), last known
  SoC, days since last dispatch, and flags; rollups by SoH band and
  by site (empty sites included). Defaults: `--min-soh-bp 8000`,
  `--idle-days 90` (operating/curtailed battery with no completed
  dispatch ending within that many days; exactly at the allowance
  passes, never dispatched is its own flag), `--deep-discharge-bp
  1000` (completed discharge ending at or below that SoC). Exits `1`
  only when a known estimated SoH is below `--min-soh-bp` (exactly at
  the floor passes); unknown SoH (no usable plan), idle and
  deep-discharge flags warn at `0`. An unknown `--site` is an error,
  not an empty report.
- `battery adherence --from DATE --to DATE [--site CODE]
  [--min-adherence-bp BP] [--tolerance-bp BP]` — read-only
  dispatch-plan adherence report over the inclusive date window (a
  plan counts in the window its scheduled start falls in, whatever
  its end; status is the current snapshot). Where `battery health`
  estimates SoH, this asks whether plans landed where scheduled:
  per plan, planned stored Wh and projected SoC against actual
  stored Wh *inferred* from the SoC endpoints over nameplate
  capacity (`(final − initial) × capacity / 10000`, half-up per
  plan — not metered, and inheriting SoC reporting error and
  nameplate fade) and the measured final SoC. Variance Wh is actual
  minus planned (sums reconcile); variance bp is final minus
  projected SoC, differing by the projection's rounding. Headline
  adherence is energy-weighted over completed plans,
  `10000 − Σ|variance Wh| / Σ|planned stored Wh|` bp, floored at 0
  with the unclamped `error_bp` beside it; the on-target rate counts
  completed plans ending within `--tolerance-bp` (default `200`) of
  projection, beyond which direction decides under- versus
  over-delivery (ending high over-delivers a charge but
  under-delivers a discharge), and wrong-signed or zero actual
  delivery is flagged. Completion is completed over due (completed
  plus still-scheduled; cancelled plans were withdrawn, are rated
  separately, and never count as due — run it over an elapsed
  period, as scheduled plans count uncompleted). Rollups per
  battery (plan-less batteries included), per site (empty sites
  included) and by direction, with off-target, uncompleted,
  cancelled, wrong-signed, below-threshold and no-due-plan chase
  lists. Exits `1` when a battery's known adherence or completion
  is below `--min-adherence-bp` (default `9000`; exactly at it
  passes, and the fleet aggregate cannot dilute a failing
  battery); no due plan is unknown and warns at `0`. An unknown
  `--site` is an error, not an empty report.

- `battery arbitrage --from DATE --to DATE [--site CODE]` — read-only
  arbitrage-value report over the inclusive date window (a plan
  counts in the window its scheduled start falls in and is priced
  over its whole window; status is the current snapshot). Where
  `battery health` estimates SoH and `battery adherence` compares
  planned against inferred actual stored energy, this asks what the
  dispatch was worth: a completed charge plan buys its planned grid
  energy at the site import tariff and a completed discharge plan
  sells it at the export tariff (no metered dispatch energy is
  stored, so this is tariff value of the dispatch, not a settlement
  figure). Each plan window is cut at tariff-validity boundaries
  and priced at fixed power, exact watt-seconds × micro-cents/kWh
  summed unrounded and rounded half-up to whole cents once per
  plan, so battery/site/fleet cents are sums of plan cents. A
  segment no tariff covers, or overlapping tariffs cover, is
  unpriced energy counted and named, never valued at a guessed
  rate. Per battery (plan-less batteries included), per site (empty
  sites included) and by direction: charge/discharge grid and
  stored Wh, charge cost, discharge revenue, net and margin,
  average charge/discharge prices, spread and breakeven discharge
  price, round-trip efficiency (window discharge grid Wh over
  charge grid Wh, null unless both directions completed — a true
  cycle efficiency only near zero net stored Wh, so inventory
  build/draw is flagged beside it), equivalent cycles (discharged
  stored Wh over nameplate, as in `battery soc`) and net cents per
  cycle. Scheduled plans are priced as a separate pipeline and
  never enter the realised net; cancelled plans are counted, not
  priced. Exits `1` when a battery's fully priced completed net is
  negative (exactly zero passes, and the fleet aggregate cannot
  dilute a losing battery); unpriced completed energy makes the
  net unknown and warns at `0`, as does no completed plan. An
  unknown `--site` is an error, not an empty report.

## Meters and readings

- `meter add CODE --site SITE --kind generation|export|import|charge|discharge [--asset ASSET] [--multiplier N] [--installed-on DATE]`
  — generation/charge/discharge meters attach to an asset (charge and
  discharge require a battery); export/import meters are site-level.
- `meter list [--site SITE] [--kind K] [--status active|retired]`
- `meter show CODE`
- `meter retire CODE` — retired meters refuse new readings.
- `meter quality --from DATE --to DATE [--site CODE]
  [--include-retired] [--expected-interval-hours N]` — read-only
  meter data-quality report over the half-open window (bounds accept
  a DATE at midnight UTC or a full TIMESTAMP): per meter, reading
  count split actual/estimated, expected vs actual cadence, longest
  gap (leading, internal, trailing or full-window) in hours, reset
  and rollback events, and stale meters with no reading in the
  window, plus fleet and per-site rollups. Meters declare
  no reading interval, so expected cadence is the declared
  `--expected-interval-hours` or inferred as the median gap between
  the meter's most recent pre-window readings (up to 32, at least
  two gaps, else unknown and completeness is not judged); expected
  readings are whole intervals in the effective window (clipped at
  the installed date, and a meter installed after the window is
  excluded, not stale). A rollback is a counter below its
  predecessor's without the reset flag — `reading add` refuses
  those, so one on record arrived by import or direct edit. Retired
  meters are excluded unless `--include-retired`. Exits `1` when any
  in-scope meter is stale or has a rollback; flagged resets,
  estimated readings and overdue gaps are reported, not failures.
- `reading add METER --at TIMESTAMP --cumulative-kwh KWH [--quality actual|estimated] [--reset --note TEXT]`
  — cumulative counters must not go backwards; a reset (replacement or
  rollover) requires a note and its delta is reported partial.
- `reading list METER [--since TIMESTAMP] [--until TIMESTAMP]` — readings
  with per-interval deltas (multiplier applied).
- `energy --site SITE --kind KIND --from TIMESTAMP --to TIMESTAMP` —
  energy over the half-open window, intervals attributed to their end
  reading; exits `1` when the answer is partial (estimated, reset, or
  an interval starting before the window).

## Telemetry and data quality

- `channel add CODE --asset ASSET --kind power|energy|voltage|current|temperature|irradiance|wind_speed|soc|frequency [--interval-seconds N] [--unit UNIT] [--group LABEL] [--min VALUE] [--max VALUE]`
  — one measured quantity on one asset. Kinds are checked against
  the asset (irradiance on solar arrays, wind speed on turbines,
  state of charge on batteries); plausible bounds default per kind.
- `channel list [--asset ASSET] [--kind K] [--status active|retired]`,
  `channel show CODE`, `channel retire CODE`
- `sample add CHANNEL --at TIMESTAMP --value VALUE [--quality good|suspect|bad] [--source TEXT]`
  — values are exact milli-units; an out-of-bounds value is recorded
  as suspect, never upgraded to good or dropped.
- `sample list CHANNEL [--since TIMESTAMP] [--until TIMESTAMP] [--quality Q]`
- `telemetry summary --channel CHANNEL --from TIMESTAMP --to TIMESTAMP [--bucket hour|day]`
  — bucketed averages with completeness against the declared sample
  interval; power channels also estimate window energy. Exits `1`
  when incomplete.
- `telemetry gaps --channel CHANNEL --from TIMESTAMP --to TIMESTAMP`
  — missing slots on the expected grid, coalesced into ranges.
- `telemetry quality --channel CHANNEL --from TIMESTAMP --to TIMESTAMP [--stuck-minimum N] [--spike-threshold VALUE]`
  — good/suspect/bad counts, stuck runs, spikes, out-of-range
  samples; exits `1` unless the channel is healthy.
- `telemetry imbalance --asset ASSET --kind KIND --from TIMESTAMP --to TIMESTAMP [--threshold-bp N]`
  — sibling channels against their mean; a failing string flags
  before it faults. Channels without samples are unassessed.

## Price indexation, disputes, adjustments

- `index add CODE NAME [--publisher TEXT]` — a published price index
  series (CPI, PPI, a tariff escalator).
- `index list` — indices with value counts and period range.
- `index value-add CODE YYYY-MM VALUE` — one monthly value, exact
  milli-units; a recorded value is never revised in place.
- `index values CODE` — values with month-on-month change in bp.
- `clause add CODE --contract CONTRACT --index INDEX --base-period YYYY-MM [--applies-to fixed_fee|tariff_price] [--cap-bp N] [--floor-bp=-N]`
  — bind a contract to an index; one active clause per contract and
  target. Cap/floor bound the total movement from the base period.
- `clause list [--contract CONTRACT] [--status active|ended]`,
  `clause show CODE`, `clause end CODE`
- `clause evaluate CODE --period YYYY-MM [--base-amount-usd USD] [--base-price-usd-per-kwh USD]`
  — raw and applied movement, whether cap/floor bound, and the
  escalated fee or price. Tariff clauses require the base price.
- `clause schedule CODE [--periods N]` — month-by-month evaluation
  from the base period; months without an index value are reported
  missing, never interpolated.
- `clause fee --contract CONTRACT --period-start DATE` — the fixed
  fee a billing period starting then carries. Billing generation
  applies the same rule, so generated periods carry escalated fees.
- `dispute raise CODE --settlement SETTLEMENT --reason TEXT --disputed-usd USD`
  — contest part of a finalized settlement (one open dispute each).
- `dispute list [--settlement SETTLEMENT] [--status S]`,
  `dispute show CODE`, `dispute summary` — open exposure in cents.
- `dispute review CODE` — start review; the raiser cannot review.
- `dispute accept CODE --resolution TEXT`,
  `dispute reject CODE --resolution TEXT`
- `dispute resolve CODE --adjustment-usd USD` — close with the amount
  actually granted (zero for a rejected dispute).
- `adjustment add CODE --billing-period PERIOD --kind credit|debit --amount-usd USD --reason TEXT [--dispute DISPUTE]`
  — draft a credit/debit note against an invoiced period, optionally
  following an accepted dispute.
- `adjustment list [--billing-period PERIOD] [--status S]`,
  `adjustment show CODE`
- `adjustment approve CODE` — not the creator (segregation of duties).
- `adjustment reject CODE`
- `adjustment apply CODE` — move the period amount; a credit that
  settles the period closes it as paid, a debit above what was paid
  reopens it as invoiced. The ledger entry is kept either way.

## Preventive maintenance planning

- `plan add CODE --asset ASSET --title TITLE --starts-on DATE (--interval-days N | --interval-months N) [--ends-on DATE] [--lead-days N] [--priority P] [--requires-permit] [--estimated-hours H] [--assigned-to NAME]`
  — a recurring preventive obligation on one asset. Month intervals
  anchor on the start day, so a monthly plan never drifts.
- `plan list [--asset ASSET] [--site SITE] [--status active|paused|ended]`,
  `plan show CODE` (with occurrence counts and next due date),
  `plan status CODE active|paused|ended`
- `plan generate CODE --horizon-end DATE` — materialise occurrences
  as preventive work orders scheduled to finish by their due date
  (start pulled earlier by the lead days); idempotent, so the
  horizon can roll forward and only missing occurrences are
  created. Active plans only; a work-order code already taken
  outside the plan blocks generation and rolls the whole run
  back. Month intervals anchor on the start day (Jan 31, Feb 28,
  Mar 31), the plan end and the horizon both cap the series
  inclusively, and a horizon generating over 366 occurrences is
  refused rather than truncated.
- `plan due --as-of DATE [--within-days N] [--site SITE]` — open
  occurrences due in the window, most overdue first. Takes an
  `--actor`, like `plan compliance`.
- `plan compliance --as-of DATE [--site SITE]` — due occurrences
  completed on time/late/open-overdue with compliance in bp;
  cancelled occurrences are reported separately, outside the rate.

Worked example: a quarterly plan anchored on Jan 31 falls due
Jan 31, Apr 30, Jul 31 and Oct 31.

```console
$ solvara --db fleet.db --actor ops.lead plan add PM-01 --asset PV-01 --title QuarterlyInspection --starts-on 2026-01-31 --interval-months 3 --lead-days 14 --estimated-hours 4.5 --assigned-to tech.a
$ solvara --db fleet.db --actor ops.lead plan generate PM-01 --horizon-end 2026-12-31
$ solvara --db fleet.db --actor ops.lead plan due --as-of 2026-01-15 --within-days 30
$ solvara --db fleet.db --actor ops.lead plan compliance --as-of 2026-01-15
```
- `plan workload --from-month YYYY-MM [--months N] [--site SITE]` —
  estimated preventive hours by due month, open hours split out.
- `plan skip WORK_ORDER` — skip one open occurrence by cancelling
  its work order; the skip stays visible in compliance.

## Safety incidents and site access

- `incident report CODE --site SITE --kind injury|near_miss|equipment|environmental|security --severity minor|major|critical --occurred-at TIMESTAMP --description TEXT [--asset ASSET] [--fault FAULT]`
- `incident list [--site SITE] [--kind K] [--severity S] [--status S]`,
  `incident show CODE` (with corrective actions),
  `incident summary [--site SITE]` — open load by severity.
- `incident trend --from DATE --to DATE [--site SITE]` — read-only
  trend of incidents that occurred in the inclusive window (at most
  3660 days): totals with near misses and injuries split out, counts
  by kind/severity/status, zero-filled months, and per-site slices.
  Rates are per 100,000 worked hours from completed shifts clipped
  to the window (overlaps merged per crew member and site; scheduled
  and cancelled shifts never count), as exact decimal strings, and
  are null where no completed shift time exists rather than using an
  invented denominator. Corrective actions raised by in-window
  incidents are tallied by status with a settled share, and every
  still-open action (whatever incident raised it) is aged at `--to`
  into current/1–7/8–30/31–90/over-90-day buckets with overdue
  actions named; due on `--to` itself is not overdue. Exit 1 when
  any open action is overdue at `--to`.
- `incident investigate CODE` — major/critical incidents cannot be
  investigated by their reporter.
- `incident root-cause CODE --root-cause TEXT`
- `incident close CODE` — only with a root cause and no open
  corrective actions.
- `action add CODE --incident INCIDENT --title TITLE --owner NAME --due-on DATE`
- `action list [--incident INCIDENT] [--status S] [--owner NAME]`,
  `action complete CODE`, `action verify CODE` (not the completer),
  `action cancel CODE`, `action overdue --as-of DATE`
- `access request CODE --site SITE --visitor NAME --kind visitor|contractor|delivery --host NAME --valid-from TIMESTAMP --valid-to TIMESTAMP [--company TEXT] [--escort NAME] [--induction-completed]`
- `access list [--site SITE] [--kind K] [--status S]`,
  `access show CODE`
- `access approve CODE` — not the requester; contractors need
  completed induction, uninducted visitors need a named escort.
- `access deny CODE`, `access cancel CODE`
- `access check-in CODE --at TIMESTAMP` — inside the validity
  window; one live visit per person per site.
- `access check-out CODE --at TIMESTAMP`
- `access on-site [--site SITE]` — the muster list.
- `access unused --as-of TIMESTAMP` — approved permits whose window
  ended without a check-in.

## Warranties, environment, bulk import

- `warranty add CODE --asset ASSET --provider NAME --kind parts|labour|full|performance --starts-on DATE --ends-on DATE [--claim-limit-usd USD]`
- `warranty list --as-of DATE [--asset ASSET] [--site SITE]` — with
  committed/remaining cover and in-force state at the date.
- `warranty show CODE --as-of DATE`, `warranty void CODE`
- `warranty expiring --as-of DATE [--within-days N]` — active cover
  ending in the window with its unused limit.
- `warranty exposure --as-of DATE [--site CODE] [--supplier NAME]
  [--family asset|second_life|blade] [--within-days N]
  [--stale-days N]` — read-only portfolio exposure across all three
  warranty registers (asset, second-life `slwarranty` and blade
  `bladewarranty`), which keep their own narrow reports. Each
  warranty is classified at the date (`in_force` inside the half-open
  `[starts_on, ends_on)` window, `expired`, `not_started`, `draft`,
  `suspended`, `closed` for void/terminated) and flagged when
  expiring within the horizon (default 90 days), expired with open
  claims, unlimited, or over-committed. Claims are normalised to a
  stage (`draft`, `undecided`, `approved`, `recovered`, `rejected`,
  `withdrawn`, `closed`; a second-life claim closed after payment is
  `recovered`) with native status kept alongside, and split by stage,
  family/status and open-claim age bucket (`future`, `0-30`, `31-60`,
  `61-90`, `91+`). Age runs from `claimed_on`/`reported_on`, or the
  creation date for asset claims, the only date that register
  records; an asset claim still in `draft` is not yet lodged, so it
  is neither open nor stale. Money is integer cents: claimed,
  approved, committed (approved-unrecovered plus recovered),
  recovered (settled/paid) and pending recovery, with approval and
  recovery shares in basis points. In-force known limit, unlimited
  in-force count, remaining limit and limit-used bp are stated for
  in-force cover; remaining may go negative where approved claims
  over-commit a register that only deducts paid claims. Totals roll
  up by family, supplier (the warranty provider, grouped by exact
  text) and site and reconcile with each other. Exits `1` when any
  lodged claim has been open longer than `--stale-days` (default
  30); expiring cover alone does not fail the report.
- `claim add CODE --warranty WARRANTY --title TITLE --claimed-usd USD [--fault FAULT]`
- `claim list [--warranty WARRANTY] [--asset ASSET] [--status S]`,
  `claim show CODE`
- `claim submit CODE --on DATE` — inside the cover window and within
  remaining cover.
- `claim approve CODE [--approved-usd USD] [--note TEXT]` — not the
  submitter; approval commits cover. `claim reject CODE [--note TEXT]`
- `claim settle CODE`, `claim withdraw CODE`
- `environment factor-add CODE --region REGION --kg-per-mwh KG --valid-from DATE [--source TEXT]`
  — regional grid emission factor in exact milli-units.
- `environment factor-list [--region REGION]`
- `environment avoided --site SITE --region REGION --from TIMESTAMP --to TIMESTAMP [--kind export|generation|import]`
  — avoided CO2e from metered energy at the factor in force, whole
  certificates (1 per MWh) with the remainder stated; partial
  metering is flagged.
- `environment fleet --region REGION --from TIMESTAMP --to TIMESTAMP [--kind K]`
- `bulk-import readings|samples|weather|leases|sitepermits|policies PATH` — CSV import in one
  transaction with a savepoint per row. Readings columns:
  `meter,at,cumulative_kwh[,quality,is_reset,note]`; samples:
  `channel,at,value[,quality,source]`; weather:
  `code,station,at` plus optional `irradiance_wm2,wind_speed_ms,`
  `wind_dir_deg,ambient_temp_c,module_temp_c,rainfall_mm,quality,`
  `source,note` metric columns; leases:
  `code,site,landlord,parcel,area_m2,starts_on,ends_on,annual_rent_usd`
  plus optional escalation/frequency/notice/renewal columns;
  sitepermits: `code,site,kind,authority,reference` plus optional
  issued/expires/conditions; policies:
  `code,insurer,kind,starts_on,ends_on,premium_usd,cover_limit_usd`
  plus optional site/asset/deductible. Good rows land, bad rows are
  reported by line with their error code, exit `1` when partial.

## Weather and performance analytics

- `weather station-add CODE --site SITE --kind met_mast|pyranometer|anemometer|combined [--name NAME] [--interval-seconds N] [--installed-on DATE] [--note TEXT]`
  — one instrument cluster at a site, sampling on a declared
  interval (default hourly) that completeness is measured against.
- `weather station-list [--site SITE] [--kind K] [--status active|retired]`,
  `weather station-show CODE`, `weather station-status CODE active|retired`
  — retired stations refuse new observations.
- `weather observe CODE --station STATION --at TIMESTAMP [--irradiance-wm2 V] [--wind-speed-ms V] [--wind-dir-deg N] [--ambient-temp-c V] [--module-temp-c V] [--rainfall-mm V] [--quality actual|estimated|suspect] [--source TEXT] [--note TEXT]`
  — one coded observation in exact milli-units. At least one metric
  is required, metrics are checked against what the station kind
  measures (a pyranometer has no wind speed) and against physical
  ranges (irradiance 0..1500 W/m2, wind 0..75 m/s, direction
  0..359, ambient -60..60 C, module -40..110 C, rainfall
  0..500 mm); out-of-range values are refused, never clamped. One
  observation per station per instant; duplicates conflict.
- `weather observations [--station STATION] [--site SITE] [--since TIMESTAMP] [--until TIMESTAMP] [--quality Q]`,
  `weather show CODE`
- `weather daily --station STATION --from TIMESTAMP --to TIMESTAMP` and
  `weather monthly --station STATION --from TIMESTAMP --to TIMESTAMP`
  — bucketed aggregates: completeness against the sample interval,
  mean and daylight-mean irradiance (daylight is at least
  10 W/m2), daylight hours, irradiation, wind mean/max, ambient
  mean/min/max, module mean, rainfall total, and heating/cooling
  degree-days against 18 C, all in exact milli-units. Suspect
  observations are counted but excluded from metric aggregates;
  estimated ones are included and make the bucket partial. Exits
  `1` when any bucket is partial.
- `weather completeness [--station STATION | --site SITE] --from TIMESTAMP --to TIMESTAMP [--threshold-percent PCT]`
  — present over expected slots (window seconds over the sample
  interval) for one station or every active station at a site, with
  missing count and longest gap. Exits `1` below the threshold
  (default 95%).
- `weather suspects --site SITE --from TIMESTAMP --to TIMESTAMP [--threshold-percent PCT]`
  — observations deviating from the median of at least two other
  stations at the same site and instant: irradiance/wind on
  relative deviation (default over 20%, with dawn/calm floors),
  ambient temperature on absolute deviation of at least 5 C.
  Observations without two neighbours are unassessed. Exits `1`
  when anything flags.
- `weather flag-suspects --site SITE --from TIMESTAMP --to TIMESTAMP [--threshold-percent PCT]`
  — marks the flagged observations `suspect`, audited per row;
  values stay recorded and re-running flags nothing new. Exits `1`
  when observations were flagged.
- `weather impact --from DATE --to DATE [--site SITE] [--min-band-ratio-percent PCT] [--worst-days N]`
  — read-only generation against weather over whole UTC days, both
  dates inclusive, one row per site-day. Generation sums
  generation-meter intervals wholly inside the day (an interval ending
  at midnight closes that day); spanning intervals are counted and
  partial, never prorated. Weather means pool non-suspect observations
  from active stations (suspect excluded and counted, estimated
  included and partial); completeness is measured against the declared
  sample intervals. Capacity factor divides by the current rated watts
  of assets holding generation meters, with unmetered solar/wind
  capacity reported and partial. Site-days are grouped into fixed
  irradiance (`<100`, `100-300`, `300-500`, `500-700`, `>=700` W/m2),
  wind-speed (`<3`, `3-6`, `6-9`, `9-12`, `12-25`, `>=25` m/s) and
  ambient-temperature (`<-10`, `-10-0`, `0-10`, `10-20`, `20-30`,
  `>=30` degC) bands carrying observed generation and capacity factor,
  with Pearson correlation of capacity factor against each covariate
  over assessable (non-partial) days and a per-site rollup. No physical
  model is fitted: an assessable day is underperforming when its
  capacity factor is below `--min-band-ratio-percent` (default 80) of
  the leave-one-out median capacity factor of at least three peer
  assessable days in the same primary-covariate band (irradiance or
  wind, whichever metered capacity dominates). Exits `1` when partial
  or any day underperforms.
- `performance ratio --site SITE --from TIMESTAMP --to TIMESTAMP [--station STATION] [--min-pr-percent PCT]`
  — performance ratio: metered generation against the energy the
  recorded irradiance implies for installed solar capacity. Mean
  irradiance pools non-suspect samples from the named station or
  every active irradiance station at the site; expected Wh is
  `mean_irradiance_milli * rated_w * window_seconds / 3.6e9`,
  half-up, and the ratio is basis points of actual over expected.
  Also specific yield (Wh/kWp), capacity factor and reference
  yield hours. Generation intervals are attributed to their end
  reading, with the interval ending at `--to` counted. Exits `1`
  when partial (estimated/missing weather or partial metering) or
  below `--min-pr-percent`; a site with no installed solar
  capacity is a conflict.
- `performance yield --site SITE --from TIMESTAMP --to TIMESTAMP`
  — specific yield and capacity factor per solar array (its own
  generation meters) and for the site; unmetered arrays are
  partial. Exits `1` when partial.
- `performance wind-curve --asset TURBINE --station STATION --from TIMESTAMP --to TIMESTAMP [--threshold-percent PCT]`
  — turbine generation against the declared power curve (cut-in
  3 m/s, rated 12 m/s, cut-out 25 m/s, cubic between), expected
  energy integrated over the station interval, with per-band
  observation counts and expected energy. Exits `1` when the
  actual/expected ratio is below the threshold (default 80%) or
  the answer is partial.
- `performance baseline --site SITE --from TIMESTAMP --to TIMESTAMP [--min-ratio-percent PCT]`
  — actual generation against active forecasts fully inside the
  window, ratio in basis points. Exits `1` when partial (no
  forecast matched or partial metering) or below the minimum.
- `performance summary --site SITE --from TIMESTAMP --to TIMESTAMP [--station STATION] [--min-pr-percent PCT]`
  — ratio, site weather completeness and forecast baseline in one
  answer; exits `1` when any part is partial or below the minimum
  performance ratio.
- `turbine performance --from DATE --to DATE [--site SITE] [--min-peer-ratio-percent PCT] [--min-peers N] [--worst-bands N]`
  — read-only per-turbine performance over whole UTC days, both
  dates inclusive, deepening `weather impact` (site-days) and
  `performance wind-curve` (one turbine against a declared curve) by
  judging each wind turbine against the other turbines in scope that
  saw the same wind. Generation sums each turbine's own
  generation-meter intervals wholly inside the day (an interval
  ending at midnight closes that day); spanning intervals are counted
  and partial, never prorated. Site wind pools non-suspect
  wind-bearing observations from active met-mast/anemometer/combined
  stations (suspect excluded and counted, estimated included and
  partial); completeness is measured against the declared sample
  intervals. A turbine-day is assessable only when metering covers
  at least 95% of the day with no estimated/reset intervals and the
  wind record is at least 95% complete with no suspect or estimated
  samples; unmetered turbines are partial, never silently zero.
  Assessable days fall into the fixed wind-speed bands (`<3`, `3-6`,
  `6-9`, `9-12`, `12-25`, `>=25` m/s) with capacity factor per
  turbine per band, a fleet band rollup and per-site and per-turbine
  rollups. Peer comparison is leave-one-out within the band: a
  turbine-band below `--min-peer-ratio-percent` (default 80) of the
  median band capacity factor of at least `--min-peers` (default 3)
  peer turbines is an underperformer, with expected generation and
  shortfall in Wh against that peer median and the worst judged
  turbine-bands ranked. Exits `1` when partial or any turbine-band
  underperforms its peers.

## Forecasts

- `forecast add CODE --site SITE --source NAME --issued-at TIMESTAMP --valid-from TIMESTAMP --valid-to TIMESTAMP --expected-kwh KWH [--expected-peak-kw KW] [--confidence-percent PCT] [--availability-percent PCT] [--note TEXT]`
  — records a generation expectation with its inputs. A forecast must
  be issued no later than its window starts, expected energy must fit
  under the installed-capacity ceiling at the assumed availability,
  and expected peak must not exceed installed power. Re-issuing the
  same site/source/window supersedes the previous revision; partially
  overlapping windows from one source are refused as ambiguous, while
  different sources may forecast the same window.
- `forecast list [--site SITE] [--source NAME] [--status active|superseded]`
- `forecast show CODE`
- `forecast accuracy --site SITE --from TIMESTAMP --to TIMESTAMP [--source NAME] [--include-superseded]`
  — scores forecasts whose windows fall in the period against metered
  generation (the interval ending at `valid_to` counts): mean absolute
  error and bias in Wh, mean absolute percentage error in basis
  points. Exits `1` when metering is partial or no forecast matched.
- `forecast accuracy-report --from DATE --to DATE [--site SITE] [--source NAME] [--include-superseded] [--max-error-bp BP] [--min-coverage-bp BP] [--worst-days N]`
  — read-only fleet report over whole UTC days, both dates inclusive.
  Forecasts fully inside the period score against generation intervals
  ending in `(valid_from, valid_to]`, as `forecast accuracy` does;
  estimated, reset or window-spanning intervals and unmetered windows
  are partial. The rollup and the per-site, per-asset-kind and
  worst-day (by window-start date, default 5) rows carry expected and
  actual Wh, MAE and bias in Wh, bias bp, mean absolute error bp and
  energy-weighted absolute error bp, all exact. Site-level expected
  energy is allocated across asset kinds holding generation meters at
  the site pro-rata to rated watts (`unmetered` when none), against
  that kind's metered actual. Coverage is the union of forecast
  windows per site over the period in bp, with horizon-length buckets
  and mean lead/horizon seconds. Every site in scope is listed, even
  with no forecast. Exits `1` when partial (including no forecast
  matched), when weighted error bp exceeds `--max-error-bp`, or when
  coverage bp is below `--min-coverage-bp`.

## Grid agreements, instructions, compliance

- `agreement add CODE --site SITE --operator NAME --export-limit-kw KW --starts-on DATE --ends-on DATE [--import-limit-kw KW] [--ramp-kw-per-min KW] [--voltage-v V] [--note TEXT]`
  — a draft connection agreement. Activating refuses overlap with
  another active or suspended agreement at the site; expiry requires
  the end date to have passed; termination is refused while an
  instruction is unanswered.
- `agreement list [--site SITE] [--status S]`, `agreement show CODE`,
  `agreement outlook --as-of DATE [--within-days N]` — agreements
  expiring inside the horizon and whether a successor covers each
  site; exits `1` while any expiring agreement is uncovered.
  `agreement status CODE draft|active|suspended|expired|terminated`
- `schedule add CODE --agreement AGR --starts-at TIMESTAMP --ends-at TIMESTAMP --limit-kw KW [--label TEXT]`
  — tightens the agreement ceiling for one window; a schedule cannot
  raise the ceiling, sit outside the agreement dates, or overlap
  another schedule of the same agreement.
- `schedule list [--agreement AGR] [--site SITE]`
- `instruction issue CODE --site SITE --kind curtailment|limit_change|disconnect|reconnect --issued-at TIMESTAMP --starts-at TIMESTAMP --ends-at TIMESTAMP [--limit-kw KW] [--reason TEXT]`
  — limited kinds require a ceiling at or below the governing
  agreement; disconnect is a zero ceiling; reconnect carries none.
- `instruction ack CODE --at TIMESTAMP`, `instruction comply CODE --at TIMESTAMP`
  — complying creates the enforcing curtailment window (`CODE-C`).
- `instruction verify CODE --at TIMESTAMP --measured-peak-kw KW` — a
  second person verifies after the window ends, recording the
  measured peak beside the ordered ceiling.
- `instruction reject CODE --reason TEXT`, `instruction cancel CODE`,
  `instruction list [--site SITE] [--status S] [--kind K]`,
  `instruction show CODE`
- `instruction compliance --from DATE --to DATE [--site CODE]
  [--top N]` — read-only operator-instruction compliance over the
  half-open window `[from, to)` (dates are midnight UTC, full
  timestamps also parse), fleet-wide or for one site. Where
  `compliance` replays one site against the effective ceiling from
  every source, this attributes metered export to the instructions
  themselves: binding orders (issued, acknowledged, complied or
  verified, including a disconnect's zero ceiling) are clipped to the
  window and swept segment by segment against the summed average
  power of the site's export-meter intervals, so a limit tightening
  or an interval boundary mid-window is never averaged away.
  Rejected/cancelled orders are excluded and reconnect orders are
  not applicable; both are counted, never assessed. Each instruction
  reports assessed/unassessed/violation seconds, contiguous violation
  episodes, attributed excess Wh/kWh against its own ceiling, metered
  and allowed energy, peak average power and headroom, time-weighted
  `compliance_bp`, concurrent instructions, response latencies, and
  whether a recorded verification peak disagrees with the metered
  verdict. Per-site and fleet rollups carry the physical excess
  (binding at the tightest concurrent ceiling, so overlapping orders
  never double-count) beside the attributed sum, violation counts,
  worst instruction and sites with violations; `--top` (default 10)
  caps the worst-episodes list only. Binding time with no covering
  export interval is unassessed, and estimated/reset intervals or a
  silent export meter make the answer partial. Exits `1` on any
  violation, unassessed binding time, partial metering, or an
  instruction still unanswered after its window started, or a
  verification peak that disagrees with the metered verdict; an unknown
  `--site` is an error.
- `limit --site SITE --at TIMESTAMP` — effective export ceiling: the
  minimum of the site grid limit, the active agreement, covering
  schedules and active curtailments, with every source listed.
- `headroom --site SITE --at TIMESTAMP` — operating rated power
  against the effective ceiling; exits `1` when over the limit.
- `compliance --site SITE --from TIMESTAMP --to TIMESTAMP` — export
  meter intervals replayed against the effective limit; breaches are
  quantified as excess energy, intervals with no recorded ceiling
  are unassessed (partial, exit `1`), never silently compliant.
- `grid queue --as-of DATE [--site CODE] [--stale-days N] [--top N]`
  — read-only grid connection queue snapshot over the interconnection
  requests: applications by stage (draft, submitted, in study,
  agreement, connected, withdrawn, rejected) and by age band, with
  capacity/export, export share and mean/median/max age per stage,
  band and technology (live applications only for technology). Age is `as-of - submitted_on` in whole days; no
  stage-entry history is stored, so stage age is never invented.
  Live stages are draft plus the queued stages (submitted, in
  study, agreement); only queued export counts against headroom,
  because a draft holds no queue position and a terminal request
  no longer claims one. Per site (empty sites included, tightest
  shortfall first): static grid limit, operating rated power,
  headroom, queued/draft/live export, queued share of headroom in
  bp, headroom after the queue, shortfall and whether the queue
  fits. Headroom is the static `grid_limit_w` minus operating
  rated power, as `site headroom` defines it — not the effective
  agreement ceiling `headroom` judges at an instant. A zero limit
  means none recorded: headroom and the fits judgement are `null`,
  never zero, and such a site never fails alone. A live application
  submitted after the as-of day is future-dated: counted, named,
  excluded from age statistics and never stale. Stale means a live
  application older than `--stale-days` (default 365; exactly that
  many days passes) or past its target commercial-operation date
  while still live (target on the as-of day has not passed);
  `--top` (default 10) caps the oldest-live list only. Exits `1`
  only when a stale application exists — a queue exceeding headroom
  is reported, not failing. An unknown `--site` is an error, never
  an empty report. Where `ixrequest report` derives per-cluster
  positions and overdue items, this judges pipeline age and queued
  capacity against headroom.

  Example: a site with a 10000 kW grid limit and 6000 kW operating
  has 4000 kW of headroom; one submitted application asking
  4500 kW export submitted 2025-01-05 makes
  `solvara --db fleet.db grid queue --as-of 2026-03-01` report
  `shortfall_w: 500000` and, at 420 days old, the application stale
  beyond the default 365 days, so it exits `1`;
  `--stale-days 420` passes exactly and exits `0`.

## Tariffs, curtailment, settlements

- `tariff add CODE --site SITE --kind export|import --price-usd-per-kwh PRICE --valid-from TIMESTAMP [--valid-to TIMESTAMP]`
  — validity windows for one site/kind must not overlap.
- `tariff list [--site SITE]`
- `tariff coverage --from DATE --to DATE [--site SITE]
  [--kind export|import] [--include-retired]` — read-only coverage of
  the half-open window `[from, to)` (dates are midnight UTC, full
  timestamps also parse) for the meters settlement pricing actually
  prices: active export/import meters demand a tariff of their kind
  at their site, from the later of the window start and their
  installed date; retired meters demand nothing unless
  `--include-retired`, and generation/charge/discharge meters never
  demand one. Reports per-meter and per-site/kind covered and
  uncovered seconds with time-weighted `coverage_bp` (the rollup is
  covered over demanded meter-seconds), every gap segment with the
  meters it leaves uncovered, the nearest tariff before and after
  the window, sites without priced meters, and tariffs with no
  priced meter. Overlapping validity — refused by `tariff add`, so
  only import or direct edits produce it — is swept and named with
  its tariff codes rather than assumed away, and a tariff whose
  validity ends before it starts counts as invalid, not coverage.
  Exits `1` while any meter is uncovered or any overlap exists.
- `curtailment add CODE --site SITE --starts-at TIMESTAMP --ends-at TIMESTAMP --limit-kw KW [--reason TEXT]`
  — refused above the governing agreement ceiling, where it could
  never bind.
- `curtailment list [--site SITE]`, `curtailment cancel CODE`
- `curtailment estimate CODE` — upper-bound curtailed energy
  (operating rated power above the limit, times duration), labelled
  as an estimate.
- `curtailment loss --from DATE --to DATE [--site CODE]
  [--max-loss-bp N] [--top N]` — read-only loss over the half-open
  window `[from, to)` (dates are midnight UTC, full timestamps also
  parse). Active windows are clipped to it and swept per site, each
  segment binding at the lowest active limit so overlaps never
  double-count; curtailed energy is the `estimate` upper bound
  (operating rated above the binding limit, current snapshot) and is
  attributed to the binding event, grouped by site, by cause (the
  reason normalised for case/whitespace, blank as `unspecified`) and
  by site/cause. Cancelled windows are only counted. Reports
  curtailed Wh/kWh, estimated value cents priced segment-by-segment
  at the export tariff valid on the segment (no tariff, or several
  overlapping, leaves that energy unpriced rather than guessed;
  invalid tariff validity is named), potential generation (operating
  rated over the whole window) with `loss_bp` as the curtailed share
  of it plus `window_loss_bp` against potential during loss segments
  only, and the longest clipped events (`--top`, default 10) with
  their attributed loss. Sites with no loss still appear; an unknown
  `--site` is an error. Exits `1` when the overall `loss_bp` is
  strictly above `--max-loss-bp` (sites over the same bar are named);
  without the flag it always exits `0`.
- `settlement create CODE --site SITE --from TIMESTAMP --to TIMESTAMP`
  — interval-level pricing at the tariff valid at each interval end,
  lines per tariff, half-up cents per line; overlapping non-void
  periods are refused; exits `1` when based on partial metering.
- `settlement list [--site SITE]`, `settlement show CODE`
- `settlement finalize CODE [--accept-partial]` — the creator cannot
  finalize (segregation of duties); partial settlements require
  explicit acceptance.
- `settlement void CODE --reason TEXT`
- `settlement reconcile CODE` — header totals checked against tariff
  lines (each line recomputed), plus billing periods overlapping the
  settlement and whether its net cents reached an invoice; exits `1`
  on any discrepancy or a finalized-but-unbilled settlement.
- `settlement variance --from DATE --to DATE [--site CODE]
  [--max-variance-bp N] [--top N]` — read-only settled vs metered vs
  invoiced depth over the half-open window `[from, to)` (dates are
  midnight UTC, full timestamps also parse). Every non-void settlement
  overlapping the window is a period: its stored net is compared with
  metering recomputed from today's readings and tariffs over its exact
  period (interval deltas priced at the tariff valid at each interval
  end, grouped per tariff, half-up per line, as at creation) and with
  the invoiced/paid billing periods containing it. Draft money,
  finalized-but-unbilled money and metered energy no settlement covers
  are explained timing/coverage components; the unexplained residual
  is settled amounts metering no longer supports plus invoiced
  settlement cents disagreeing with the finalized settlements a
  billing period contains, reported in cents and signed bp of gross
  metered cents per period, per site and overall, with export/import
  Wh and cents variance, header/line discrepancies, billing amount
  mismatches and orphan invoiced periods, double billing (with the
  invoiced bridge residual), unresolved disputes, applied adjustments,
  partial/reset/negative/unpriced intervals (no tariff or overlapping
  tariffs leaves energy unpriced, invalid tariff validity is named),
  rounding difference against per-interval pricing, and tariff/meter
  rollups. Sites with nothing still appear; an unknown `--site` is an
  error. Exits `1` when unexplained variance at rollup, site, period
  or billing-period level is strictly above `--max-variance-bp`
  (default 100; a nonzero residual on a zero gross base always counts);
  explained timing money never triggers it. `--top` (default 10) sizes
  the largest-variances list.
- `settlement aging --as-of DATE [--site SITE] [--disputed-threshold-days N]`
  — read-only aging of money that has not reached an invoice plus
  contested money: draft and finalized-but-unbilled settlements aged
  from period end, and unresolved disputes (open, under review,
  accepted) on billed settlements aged from when raised, bucketed
  0-30 / 31-60 / 61-90 / over 90 days with exact signed cents,
  counts, per-site rollup and the oldest item. A dispute on a
  finalized-but-unbilled settlement annotates that item instead of
  double-counting its cents; billed settlements move to
  `billing aging`, and a dispute item on one is the contested
  subset of that invoiced money, not additive exposure. Exits `1`
  when any nonzero amount is over 90 days old or a dispute is
  unresolved beyond the threshold (default 30 days).
- `revenue quality --from DATE --to DATE [--site CODE]
  [--kind export|import] [--include-draft] [--min-capture-bp N]
  [--top N]` — read-only realised-price depth over settlements wholly
  contained in the half-open window `[from, to)` (dates are midnight
  UTC, full timestamps also parse), so adjacent windows never
  double-count a period. Finalized settlements only unless
  `--include-draft`; void settlements are excluded and counted, and
  excluded drafts are counted with their net cents. Per site/kind it
  reports energy, cents, the realised price in exact cents/kWh (plus
  micro-cents/kWh), and capture against the time-weighted tariff
  benchmark over the window — exporting only in cheap hours captures
  less than the tariff average. Benchmark seconds covered by no
  tariff or by several overlapping tariffs are excluded and reported
  rather than guessed, and invalid tariff validity is named. The
  energy-weighted applied tariff price, expected cents and per-line
  recomputation sit alongside, so an edited line amount is a named
  mismatch rather than poor capture. Tariffs cannot be negative, but
  settlement lines carry no such check, so negative-price and
  zero-price line exposure (energy, cents, share of kind energy) is
  reported per site/kind with the worst negative-price lines named
  (`--top`, default 10, caps that list only), beside partial
  settlement counts and a per-site rollup (sites with nothing still
  appear; an unknown `--site` is an error). Exits `1` when any
  site/kind capture is strictly below `--min-capture-bp` (default
  8000; exactly at it passes, and a kind with no energy or no
  positive benchmark has no capture to judge).

## Contracts and billing

- `contract add CODE --site SITE --counterparty NAME --kind ppa|offtake|lease|service --starts-on DATE --ends-on DATE [--billing-cycle monthly|quarterly|annual] [--payment-terms-days N] [--fixed-fee-usd USD] [--note TEXT]`
  — creates a draft contract. Activating refuses overlap with another
  active contract of the same kind at the site.
- `contract list [--site SITE] [--status S] [--kind K]`, `contract show CODE`
- `contract status CODE draft|active|suspended|expired|terminated`
  — expiry requires the end date to have passed; termination is
  refused while an invoiced period is unpaid.
- `contract horizon --as-of DATE [--within-days N] [--warn-days N]
  [--site SITE] [--kind K]` — read-only expiry horizon snapshot in
  current status (half-open `[starts_on, ends_on)`, so ending on the
  as-of day has lapsed): live (active/suspended) contracts banded
  expired, 1–30, 31–90, 91–180, 181–365 and over 365 days to expiry,
  with cumulative 30/90/180/365 totals, expired-but-active and
  expired-but-suspended lists, and per-site (including empty sites)
  and per-counterparty rollups. Value exposure is exact cents on the
  base fixed fee only — annualised by billing cycle and totalled
  over billing windows still to run; escalation, settlements and
  tariff revenue are excluded and a zero fee counts as unpriced.
  Renewal evidence is the earliest draft/active/suspended successor
  at the same site and kind ending later, covering only when it
  starts on or before the current end (a later start is a gap, not
  cover). Exits `1` on an expired-but-active contract or one
  expiring within `--warn-days` (default 90) without covering
  evidence; `--within-days` (default 365) bounds the expiring list.
  An unknown `--site` is an error, not an empty report.
- `contract sla --from DATE --to DATE [--site SITE]` — read-only SLA
  attainment over the half-open window `[from, to)`. Contracts carry
  no SLA terms, so the report joins the commitments at each
  contract's site: availability guarantees (guaranteed percent with
  LD rate/cap) and complaint response deadlines (acknowledge in 2
  days, resolve in 7/14/30 days by severity). In scope are contracts
  overlapping the window that are active, suspended or expired;
  overlapping drafts and terminated contracts are counted as
  excluded. Availability is measured guarantee-grade
  (capacity-weighted, overlapping unplanned outages unioned, planned
  outages reported but never charged) over guarantee period ∩ window
  ∩ contract overlap, so a window slicing a guarantee period measures
  that slice and flags it partial; a site with no installed capacity
  is unmeasurable, not a breach. Credits exposure is the LD formula
  (shortfall bp × rate, capped) on the measured slice — for a settled
  guarantee measured over its full period it reproduces the settled
  LD. Response is judged as of the window end: action on/after `--to`
  had not happened in the window, so a deadline before `--to` with no
  in-window action breaches, while a deadline on/after `--to` is
  pending; rejected complaints are counted but excluded from response
  denominators. A guarantee or complaint at a site with several
  in-scope contracts is attributed to each (flagged shared); site and
  fleet rollups deduplicate — a shared guarantee is measured once
  over the union of its contract overlaps — so rollup credits never
  double-count. Per-contract rows carry overlap days, worst
  shortfall, attributed credit exposure and its share of the
  annualised fixed fee, plus ack/resolve attainment; breaches list
  availability first (by credit), then response (by days late).
  Exits `1` on any breach. An unknown `--site` is an error.
- `billing generate CONTRACT [--prefix PREFIX]` — creates missing
  billing periods anchored on the contract start day (Jan 31 monthly
  gives Feb 28, then Mar 31); idempotent, existing periods are kept.
- `billing list [--contract CONTRACT] [--status open|invoiced|paid|void]`
- `billing show CODE`
- `billing invoice CODE [--accept-partial]` — amount is the fixed fee
  plus net cents of finalized settlements fully inside the period.
  Partial settlement coverage (draft or partially overlapping
  settlements, or no settlement and no fixed fee) is refused unless
  `--accept-partial` is given; a zero/credit amount closes as paid.
- `billing pay CODE --amount-usd USD` — payments accumulate exactly;
  overpayment is refused.
- `billing void CODE` — only open periods can be voided.
- `billing aging --as-of DATE` — receivables aging: outstanding
  invoiced cents by days-overdue bucket (current, 1-30, 31-60,
  61-90, over 90) and by counterparty; exits `1` when any is overdue.
- `billing overdue --as-of DATE` — invoiced periods past due with
  outstanding cents and days overdue; exits `1` when any exist.

## Maintenance and safety

- `work add CODE --asset ASSET --title TITLE [--kind preventive|corrective|upgrade] [--priority low|normal|high|critical] [--requires-permit] [--scheduled-start TIMESTAMP] [--scheduled-end TIMESTAMP] [--assigned-to NAME]`
- `work list [--asset ASSET] [--status S]`, `work show CODE`
- `work status CODE open|in_progress|on_hold|completed|cancelled [--note TEXT]`
  — permit-gated work cannot start without an active permit and cannot
  complete until its permits are released; completion requires a note.
- `work backlog --as-of DATE [--site SITE] [--max-age-days N]
  [--oldest N]` — read-only backlog aging for open work orders
  (`open`, `in_progress`, `on_hold`; completed/cancelled excluded):
  age in whole days from the scheduled start when set, else from
  creation (the basis is named per item; future-dated work clamps
  to age 0 and is flagged), bucketed 0-7, 8-30, 31-60, 61-90 and
  over 90 days with status/priority cross-counts per band, plus
  by-status, by-priority, by-kind, per-site and per-asset rollups,
  mean/median/oldest age, overdue counts against scheduled ends,
  and the oldest items (default 10). Cost exposure is estimated
  plus actual (actual includes approved; void excluded) in exact
  cents, with orders carrying no cost entry counted unpriced.
  Exits `1` when any open order is older than `--max-age-days`
  (default `90`).
- `permit request CODE --work-order WO`
- `permit issue CODE --lock-holder NAME --expires-at TIMESTAMP` — the
  requester cannot issue their own permit.
- `permit activate CODE` — apply the lock; one active permit per asset.
  An asset with an active permit cannot return to `operating`.
- `permit release CODE`, `permit cancel CODE`, `permit list [--asset ASSET]`
- `permit aging --as-of DATE [--site SITE] [--stale-days N]` —
  read-only aging/compliance snapshot of safety permits in their
  current status, evaluated at the end of the as-of day (UTC):
  counts, age buckets (0–1, 2–7, 8–30, over 30 days in status),
  mean/max age and the oldest permit per status; active permits
  past their planned end (`expires_at`, the only end issue records)
  as overdue releases; requested-but-not-issued aging with stale
  requests past `--stale-days` (default 7); issued permits that
  expired before activation; and a per-site rollup including sites
  holding no permits. Age runs from the stamp the lifecycle writes
  for the current status (`created_at` requested, `issued_at`
  issued, `updated_at` active/cancelled, `released_at` released);
  status history is not reconstructed. Exits `1` only when an
  active permit is overdue; stale/expired-unactivated warn at `0`.
  An unknown `--site` is an error, not an empty report.
- `inspection add CODE --asset ASSET --at TIMESTAMP --inspector NAME --result pass|conditional|fail [--score-percent PCT] [--findings TEXT]`
  — a failed inspection requires findings.
- `inspection list [--asset ASSET]`
- `inspection aging --as-of DATE [--site SITE] [--interval-days N]
  [--grace-days N] [--due-within-days N]` — read-only inspection
  compliance/aging snapshot evaluated at the end of the as-of day
  (UTC). No interval or next-due date is stored on an asset or an
  inspection, so `--interval-days` (default `365`) is explicit
  caller policy: an in-service asset (`installed`, `operating`,
  `maintenance`, `faulted`, `curtailed`) is due at its last
  inspection on or before the as-of day plus the interval, or —
  never inspected by then — at `installed_on` plus the interval;
  with neither, the due date is unknown and flagged, never read
  as current or overdue. Inspections after the as-of day are
  future evidence, not the last inspection, and no shorter
  re-inspection interval is invented for a conditional or failed
  result (the last result is reported and counted). Assets are
  classified overdue (banded 1–30, 31–90, 91–180, 181–365 and
  over 365 days, with per-kind counts), due soon (within
  `--due-within-days`, default `30`, due that day included),
  current, never inspected, or excluded (`planned` and
  `decommissioned`, listed but never failing the report), with
  overdue/due-soon/never-inspected chase lists, a per-site rollup
  including sites holding no assets, and fleet mean/median/max
  overdue days. Exits `1` only when a subject asset is overdue
  by more than `--grace-days` (default `0`); due-soon and
  unknown-basis assets warn at `0`. An unknown `--site` is an
  error, not an empty report.
- `fault add CODE --asset ASSET --detected-at TIMESTAMP --severity minor|major|critical --description TEXT`
  — an operating asset moves to `faulted`.
- `fault list [--asset ASSET] [--status S]`
- `fault status CODE acknowledged|resolved [--resolution TEXT]`
- `fault aging --as-of DATE [--site SITE] [--max-age-days N]
  [--window-days N] [--repeat-min N] [--oldest N]` — read-only
  fleet fault aging snapshot in current status, evaluated at the
  end of the as-of day (UTC); distinct from the EV charger
  `ev fault-aging`. Open faults (`open`, `acknowledged`) age from
  `detected_at` in whole days, bucketed 0–7, 8–30, 31–60, 61–90
  and over 90 with severity/status cross-counts per band, plus
  by-severity, by-status and per-site rollups (empty sites
  included), mean/median/oldest age and the oldest items (default
  10); future-dated faults clamp to age 0 and are flagged. The
  trailing `--window-days` window (default `90`, half-open ending
  at the as-of bound) gives mean/median/min/max time to close for
  faults resolved in it, overall and by severity/site, and
  repeat-fault assets with at least `--repeat-min` faults detected
  in it (default `2`). Resolved rows with a missing or
  before-detection `resolved_at` are flagged inconsistent and
  excluded from close times; status history is not reconstructed.
  Exits `1` when a critical fault is older than `--max-age-days`
  (default `30`; exactly at the allowance passes). An unknown
  `--site` is an error, not an empty report.
- `outage add CODE --asset ASSET --starts-at TIMESTAMP [--ends-at TIMESTAMP] [--cause fault|maintenance|grid|weather|curtailment|other] [--planned] [--note TEXT]`
  — one open outage per asset.
- `outage close CODE --ends-at TIMESTAMP`, `outage list [--asset ASSET]`
- `outage reliability --from DATE --to DATE [--site SITE]
  [--min-availability-bp N]` — read-only reliability indices over
  the half-open window (bounds accept a DATE at midnight UTC or a
  full TIMESTAMP): per-site and fleet outage counts, total/mean/
  median/p90/longest unplanned duration in exact whole minutes
  clipped to the window (planned outages counted and their minutes
  reported separately, never charged), rated-weighted availability
  in basis points with per-asset interval union over the installed
  base (assets neither planned nor decommissioned; outages on other
  assets are excluded), open outages aged at the window end, and
  repeat-outage assets (2+ unplanned outages). Exits `1` when the
  fleet or any in-scope site's availability is below
  `--min-availability-bp` (default `9900`, i.e. 99.00%); a scope
  with no rated capacity has undefined availability and is not
  judged.
- `availability loss --from DATE --to DATE [--site CODE]
  [--max-loss-bp N] [--top N]` — read-only lost-energy attribution
  over the half-open window `[from, to)` (dates are midnight UTC,
  full timestamps also parse). Potential is the installed base
  (assets neither planned nor decommissioned) rated watts over the
  window; lost Wh is the labelled `estimate` upper bound. Every
  outage maps to one cause — `fault`, `unplanned_outage`
  (grid/weather/other), `maintenance`, `curtailment` or
  `planned_outage` (maintenance/curtailment causes keep their name
  whatever the planned flag) — and active site curtailments join
  `curtailment` (cancelled ones are only counted). Attribution is
  overlap-safe: per asset, overlapping outages charge rated watts
  once to the highest-precedence cause present
  (fault > unplanned > maintenance > curtailment > planned), and a
  binding curtailment limit is charged only capacity outages have
  not already taken. Reports lost/gross/overlap-removed Wh and
  loss share by cause, per site, per asset kind (curtailment
  allocated pro-rata to available rated watts) and per site/kind,
  planned vs unplanned split, fault and maintenance-work context
  counts (never charged — the outage record is the charging
  source), and the largest attributed events (`--top`, default
  10). Sites with no loss still appear; an unknown `--site` is an
  error. Exits `1` when the fleet or any in-scope site's
  `loss_bp` is strictly above `--max-loss-bp`; without the flag it
  always exits `0`, and a scope with no installed capacity has
  undefined loss share and is not judged.

- `maintenance effectiveness --from DATE --to DATE [--site SITE]
  [--max-repeat-rate-bp N] [--repeat-window-days N] [--top N]` —
  read-only maintenance effectiveness over the half-open window
  (bounds accept a DATE at midnight UTC or a full TIMESTAMP), by
  asset kind (all four kinds always listed) and fleet, over the
  installed base (assets neither planned nor decommissioned;
  records on other assets are excluded). A failure is a fault
  detected in the window: MTBF is operating seconds per failure,
  where operating seconds are assets x window seconds minus the
  per-asset union of unplanned outage seconds clipped to the
  window (planned outage union reported separately, never
  charged), and is undefined (`null`) with no failures. MTTR is
  the mean/median `resolved_at - detected_at` of the detected
  cohort validly resolved, whenever the resolution falls;
  unresolved and stamp-inconsistent faults are counted and
  flagged, never averaged. A repeat failure is a cohort fault
  detected within `--repeat-window-days` (default `30`) after the
  latest prior repair on the same asset — a validly resolved
  fault or a completed corrective work order, which may precede
  the window — listed up to `--top` (default `10`) with the prior
  repair named. Planned vs unplanned share is the completed-work
  cohort (`completed_at` in the window): preventive planned,
  corrective unplanned, upgrade neither. Exits `1` when the fleet
  or any asset kind's repeat rate (repeats per cohort fault) is
  strictly above `--max-repeat-rate-bp` (default `2000`, i.e.
  20.00%), judged on the exact fraction; exactly at the ceiling
  passes and a scope with no faults is not judged. An unknown
  `--site` is an error, not an empty report.

## Decommissioning and site restoration

Asset-level plans retire one asset; restoration programs carry the
plant-level obligation that remains — dismantling, waste, land
restoration to a declared target use, and survey proof.

- `decommission start CODE --asset ASSET --reason TEXT` — starts a
  plan and takes an operating asset out of service. Refused while the
  asset has an active safety permit, open work, an unresolved fault,
  an open outage, or a scheduled battery dispatch.
- `decommission step CODE isolate|make_safe|remove|dispose_or_recycle|restore_site [--note TEXT]`
  — steps complete strictly in order, once each.
- `decommission approve CODE` — a second person approves once every
  step is complete; the asset becomes decommissioned and its active
  meters are retired in the same transaction.
- `decommission cancel CODE`, `decommission show CODE`,
  `decommission list [--asset ASSET] [--status in_progress|completed|cancelled]`
- A site can enter `decommissioned` only when every asset at the site
  is decommissioned.
- `decomprog add CODE --site SITE --name NAME
  --target-land-use agriculture|grazing|habitat|wetland|solar_repower|industrial|other
  --planned-start-on DATE --planned-end-on DATE --area-m2 N
  --budget-usd USD` — restoration program for a site, planned while
  it operates or opened after it is decommissioned; one open program
  per site.
- `decomprog list [--site SITE] [--status STATUS]
  [--target-land-use USE]`, `decomprog show CODE` — show derives
  task counts, actual spend against budget, received waste and
  recycling share, active assurance and coverage, passed surveys
  and live assets.
- `decomprog status CODE draft|active|suspended|completed|cancelled
  [--on DATE]` — activation needs a task on file and active
  assurance covering the budget through the planned end; completion
  is second-person and needs every task closed, no unsettled waste,
  every site asset decommissioned and a verified passing final
  survey; cancellation is refused with waste in transit.
- `decomprog report [--site SITE] [--as-of DATE]` — portfolio of
  restoration obligations; exits `1` when an open program is past
  its planned end, under-assured, has overdue tasks, stale shipped
  waste (over thirty days) or a verified failing survey.
- `decomtask add CODE --program PROGRAM --kind KIND --title TITLE
  --planned-start-on DATE --due-on DATE --area-m2 N
  --estimated-usd USD [--contractor NAME]` — work package
  (disconnect, dismantle, foundation/cable/road removal, soil
  remediation, regrading, revegetation, fencing) inside the program
  window and area.
- `decomtask list [--program PROGRAM] [--status STATUS]
  [--kind KIND]`, `decomtask show CODE`.
- `decomtask status CODE planned|in_progress|blocked|completed|cancelled
  [--on DATE] [--actual-usd USD]` — starting and completing need an
  active program; the actual cost is required on completion and
  refused before it.
- `decomwaste add CODE --program PROGRAM --material MATERIAL
  --destination NAME --carrier NAME --mass-kg KG` — waste/recycling
  manifest for a load leaving site.
- `decomwaste list [--program PROGRAM] [--status STATUS]
  [--material MATERIAL]`, `decomwaste show CODE`.
- `decomwaste status CODE planned|shipped|received|closed|rejected|cancelled
  [--on DATE] [--recycled-kg KG]` — shipping needs an active
  program; the recycled share is stated at receipt, capped at the
  manifest mass; rejected loads re-dispatch or cancel.
- `decombond add CODE --program PROGRAM
  --kind surety_bond|letter_of_credit|escrow|parent_guarantee|insurance
  --issuer NAME --amount-usd USD --issued-on DATE --expires-on DATE`
  — financial assurance registered against the program.
- `decombond list [--program PROGRAM] [--status STATUS]
  [--kind KIND]`, `decombond show CODE`.
- `decombond status CODE draft|active|released|expired|called|cancelled`
  — release waits until the program completes or cancels; a bond
  cannot expire before its expiry date; calling is terminal.
- `decomsurvey add CODE --program PROGRAM
  --kind soil|water|vegetation|erosion|biodiversity|contamination|final
  --surveyed-on DATE --score-percent PCT --threshold-percent PCT` —
  measured restoration survey; pass/fail derives from score against
  threshold, and surveys may continue after program completion for
  post-restoration monitoring.
- `decomsurvey list [--program PROGRAM] [--status STATUS]
  [--kind KIND]`, `decomsurvey show CODE`.
- `decomsurvey status CODE recorded|verified|void [--on DATE]` —
  verification is second-person and may not precede the survey.

## Dynamic line rating / transmission capacity

- `dlrline add CODE --site SITE --name NAME --from-node NODE
  --to-node NODE --voltage-kv KV --conductor acsr|accc|htls|aaac|copper
  --length-m M --static-rating-kw KW --emergency-rating-kw KW
  --max-conductor-temp-c C [--commissioned-on DATE]` — registers a
  transmission corridor and the envelope dynamic ratings move
  inside; the emergency rating may not fall below the static one.
- `dlrline list [--site SITE] [--status STATUS] [--conductor KIND]`,
  `dlrline show CODE`.
- `dlrline status CODE draft|active|suspended|retired` — activation
  needs a commissioned date; retiring is refused while capacity
  bookings are still confirmed.
- `dlrline report [--site SITE] [--as-of DATE]` — per-line ceiling,
  uplift against static, booked capacity and headroom; exits `1`
  when an active line's verified rating is stale (over thirty
  days), derated below static, over-booked, or uninstrumented.
- `dlrsensor add CODE --line LINE --kind KIND --span-ref REF
  --installed-on DATE --calibration-due-on DATE
  --accuracy-percent PCT` — weather, conductor-temperature,
  sag/tension, current, vibration or ice sensor on one span.
- `dlrsensor list [--line LINE] [--status STATUS] [--kind KIND]`,
  `dlrsensor show CODE`.
- `dlrsensor status CODE planned|active|maintenance|retired` —
  activation is refused once calibration has expired.
- `dlrassess add CODE --line LINE --assessed-on DATE
  --ambient-temp-c C --wind-speed-m-s V --solar-w-m2 W
  --conductor-temp-c C` — the dynamic rating and limiting factor
  derive from the measured weather (wind cooling lifts it, heat,
  solar gain and an overheated conductor pull it down), clamped
  between half the static rating and the emergency rating; the
  line must be active.
- `dlrassess list [--line LINE] [--status STATUS]
  [--limiting-factor FACTOR]`, `dlrassess show CODE` — show derives
  uplift against static and the conductor-overtemp flag.
- `dlrassess status CODE recorded|verified|void [--on DATE]` —
  verification is second-person and may not precede the assessment;
  only a verified assessment sets the booking ceiling.
- `dlrbook add CODE --line LINE --counterparty NAME
  --starts-on DATE --ends-on DATE --capacity-kw KW
  --price-per-kw-usd USD` — capacity above the emergency rating is
  refused at drafting.
- `dlrbook list [--line LINE] [--status STATUS]`, `dlrbook show CODE`
  — show derives the booking amount from capacity and price.
- `dlrbook status CODE draft|confirmed|completed|cancelled
  [--on DATE]` — confirmation is second-person, on or after the
  window start, and overlapping confirmed bookings must fit inside
  the latest verified dynamic rating (the static rating until one
  is verified).

## Demand-response aggregator settlement

- `draagg add CODE --site SITE --name NAME
  --market capacity|energy|ancillary|emergency --grid-operator NAME
  --license-ref REF --max-capacity-kw KW
  --participant-share-percent PCT [--registered-on DATE]` — registers
  an aggregator and the envelope its programs may commit inside;
  the participant share splits a positive settlement, and a
  negative net stays with the aggregator whole.
- `draagg list [--site SITE] [--status STATUS] [--market MARKET]`,
  `draagg show CODE`.
- `draagg status CODE draft|active|suspended|retired` — activation
  needs a registered date; retiring is refused while a program is
  still active.
- `draagg report [--site SITE] [--as-of DATE]` — per-aggregator
  committed capacity and envelope utilization, verified-event
  performance, confirmed money due and settled totals; exits `1`
  when an active aggregator has no active program, a confirmed
  settlement is past due, or verified performance falls below 80%
  of dispatched energy.
- `draprog add CODE --aggregator AGG --name NAME
  --kind peak_shaving|load_shifting|emergency_curtailment|frequency_response|voltage_support
  --starts-on DATE --ends-on DATE --committed-capacity-kw KW
  --availability-usd-per-kw-month USD --performance-usd-per-mwh USD
  --penalty-usd-per-mwh USD` — commitment above the aggregator
  maximum is refused at drafting.
- `draprog list [--aggregator AGG] [--status STATUS] [--kind KIND]`,
  `draprog show CODE`.
- `draprog status CODE draft|active|completed|cancelled [--on DATE]`
  — activation is second-person, needs an active aggregator, and
  overlapping active commitments must fit the aggregator maximum;
  completion is refused while events are unverified or settlements
  are open.
- `draevent add CODE --program PRG --event-on DATE
  --duration-minutes N --dispatched-capacity-kw KW
  --baseline-kwh KWH --actual-kwh KWH` — curtailed energy, delivered
  capacity and performance derive from baseline against actual
  (actual above baseline curtails nothing); the program and its
  aggregator must be active and the dispatch inside the commitment.
- `draevent list [--program PRG] [--status STATUS]`,
  `draevent show CODE` — show derives performance, shortfall and
  the over-delivered flag.
- `draevent status CODE recorded|verified|void [--on DATE]` —
  verification is second-person and may not precede the event; only
  a verified event earns performance money or draws a penalty.
- `drasettle add CODE --program PRG --period-start DATE
  --period-end DATE --due-on DATE` — prices the period from stored
  records: availability pro-rates the monthly kilowatt rate over
  the period days, performance pays verified curtailment capped at
  dispatched energy, and the penalty charges verified shortfall;
  the net may go negative and splits at the participant share.
  Periods may not overlap another live settlement for the program.
- `drasettle list [--program PRG] [--status STATUS]`,
  `drasettle show CODE` — show derives the participant/aggregator
  split and period performance.
- `drasettle status CODE draft|confirmed|settled|void [--on DATE]`
  — confirmation is second-person, on or after the period end, and
  refused while an event in the period is still unverified.
## Long-duration thermal storage dispatch

- `ldtsstore add CODE --site SITE --name NAME --medium
  molten_salt|crushed_rock|sand|ceramic|concrete|phase_change|hot_water_pit
  --capacity-kwh KWH --charge-power-kw KW --discharge-power-kw KW
  --min-temp-c C --max-temp-c C --standing-loss-percent-per-day PCT
  --reserve-floor-percent PCT [--commissioned-on DATE]` — registers a
  thermal store; capacity must cover at least 24 hours at discharge
  power to count as long-duration. Show derives usable heat above
  the reserve floor and charge/discharge duration.
- `ldtsstore list [--site SITE] [--status STATUS] [--medium MEDIUM]`,
  `ldtsstore show CODE`.
- `ldtsstore status CODE draft|active|maintenance|retired` —
  activation needs a commissioned date; retiring is refused while a
  dispatch is confirmed or a campaign is active.
- `ldtsstore report [--site SITE] [--as-of DATE]` — per-store held
  heat, state of charge, headroom and confirmed dispatch power;
  exits `1` when an active store's verified inventory is missing or
  stale (over forty-five days), below its reserve floor, or
  over-committed by confirmed discharge.
- `ldtsdispatch add CODE --store STORE --direction charge|discharge
  --source-sink SOURCE --starts-on DATE --ends-on DATE --power-kw KW
  --energy-kwh KWH --start-temp-c C --end-temp-c C` — multi-day heat
  movement; power, energy-over-window and temperatures must fit the
  store envelope and move the way the direction says.
- `ldtsdispatch list [--store STORE] [--status STATUS]
  [--direction DIRECTION]`, `ldtsdispatch show CODE`.
- `ldtsdispatch status CODE planned|confirmed|completed|cancelled
  [--on DATE]` — confirmation is second-person, needs an active
  store, refuses opposite-direction overlaps and same-direction
  power over the limit, and checks the latest verified inventory
  leaves room to charge or heat above reserve to discharge.
- `ldtsreading add CODE --store STORE --recorded-on DATE
  --stored-kwh KWH --mean-temp-c C --stratification-percent PCT
  --standing-loss-kwh KWH` — thermal inventory snapshot; show derives
  state of charge and hours of discharge above reserve.
- `ldtsreading list [--store STORE] [--status STATUS]`,
  `ldtsreading show CODE`.
- `ldtsreading status CODE recorded|verified|void [--on DATE]` —
  verification is second-person; only verified readings feed
  dispatch confirmation, campaign completion and the report.
- `ldtscampaign add CODE --store STORE --kind
  summer_charge|winter_discharge|shoulder_hold|peak_shave|maintenance_drawdown
  --starts-on DATE --ends-on DATE --target-stored-kwh KWH
  --reserve-floor-kwh KWH --max-dispatch-power-kw KW` — seasonal
  steering intent for one store and window.
- `ldtscampaign list [--store STORE] [--status STATUS] [--kind KIND]`,
  `ldtscampaign show CODE`.
- `ldtscampaign status CODE draft|active|completed|cancelled
  [--on DATE]` — activation is second-person with no overlapping
  active campaign; completion needs verified inventory inside the
  window meeting the charge or drawdown target.


## Agrivoltaic water-energy nexus

- `avnxsystem add CODE --site SITE --name NAME
  --water-source borehole|canal|river|recycled|rainwater_harvest|municipal
  --irrigation-method drip|sprinkler|pivot|flood|subsurface
  --irrigated-area-ha HA --pump-power-kw KW
  --storage-capacity-litres L --daily-budget-litres L
  --target-solar-share-percent PCT --max-energy-wh-per-m3 WH
  [--commissioned-on DATE]` — the promise register: daily water
  budget, solar-share target and specific-energy ceiling that
  later records are judged against; starts as a draft.
- `avnxsystem list [--site SITE] [--status STATUS]
  [--water-source SOURCE]`, `avnxsystem show CODE` — storage
  autonomy in days and budget per hectare derived.
- `avnxsystem status CODE draft|active|suspended|retired` —
  activation needs a commissioned date; retiring is refused
  while a pumping run is confirmed or an allocation is active.
- `avnxsystem report [--site SITE] [--as-of DATE]` — per-system
  latest verified balance, trailing thirty-day water/energy and
  solar share, confirmed pumping and active allocation; exits
  `1` on stale, over-budget, solar-missed, low-storage or
  allocation-exceeded active systems.
- `avnxrun add CODE --system SYSTEM --run-on DATE
  --energy-source solar_direct|battery|grid|diesel_backup|mixed
  --duration-minutes N --water-litres L --energy-kwh KWH
  --solar-kwh KWH` — energy inside pump power over the duration,
  solar share matching the source, specific energy (Wh/m3,
  derived) inside the system ceiling; starts planned.
- `avnxrun list [--system SYSTEM] [--status STATUS]
  [--energy-source SOURCE]`, `avnxrun show CODE`.
- `avnxrun status CODE planned|confirmed|completed|cancelled
  [--on DATE]` — confirmation is second-person and keeps the
  day's confirmed plus completed pumping inside the daily
  water budget.
- `avnxbalance add CODE --system SYSTEM --recorded-on DATE
  --storage-litres L --inflow-litres L --irrigation-litres L
  --rainfall-litres L --evaporation-litres L --energy-kwh KWH
  --solar-kwh KWH` — one live balance per system per day;
  starts recorded.
- `avnxbalance list [--system SYSTEM] [--status STATUS]`,
  `avnxbalance show CODE` — net flow, storage fill, solar share
  and irrigation depth derived.
- `avnxbalance status CODE recorded|verified|void [--on DATE]`
  — verification is second-person; verified balances are
  terminal and are the only ones reporting counts.
- `avnxalloc add CODE --system SYSTEM
  --kind dry_season|wet_season|shoulder|drought_response
  --starts-on DATE --ends-on DATE --water-budget-litres L
  --energy-budget-kwh KWH --min-solar-share-percent PCT` —
  joint water/energy budget coherent with the daily budget and
  specific-energy ceiling; starts as a draft.
- `avnxalloc list [--system SYSTEM] [--status STATUS]
  [--kind KIND]`, `avnxalloc show CODE`.
- `avnxalloc status CODE draft|active|completed|cancelled
  [--on DATE]` — activation is second-person with no
  overlapping active allocation; completion is refused while a
  balance inside the window is unverified.

## Offshore wind O&M logistics

- `oflbase add CODE --site SITE --name NAME --port-name PORT
  --distance-nm NM --berth-count N --warehouse-area-m2 M2
  --laydown-area-m2 M2 --crane-capacity-kg KG --max-draft-m M
  [--commissioned-on DATE]` — the port promise register: distance
  to the field, berths, shore area, crane capacity and maximum
  draft that later logistics records are judged against; starts
  as a draft.
- `oflbase list [--site SITE] [--status STATUS]`,
  `oflbase show CODE` — distance in kilometres, total shore area
  and crane tonnes derived.
- `oflbase status CODE draft|active|suspended|retired` —
  activation needs a commissioned date; retiring is refused
  while a mobilisation is active or a heavy lift is approved.
- `oflbase report [--site SITE] [--as-of DATE]` — per-base staged
  critical stock, below-minimum lots, approved and trailing
  ninety-day completed lifts, heaviest approved load against the
  crane and active mobilisation budget; exits `1` on active
  bases with no staged critical stock, a below-minimum lot, an
  approved lift past ninety percent of crane capacity or an
  overrun mobilisation.
- `oflstage add CODE --base BASE
  --component-kind blade|gearbox|generator|converter|transformer|yaw_drive|pitch_bearing|cable_joint|main_shaft|hub
  --quantity N --reserved-quantity N --unit-mass-kg KG
  --criticality critical|major|minor --min-stock N` — a unit
  heavier than the base crane is refused; starts planned.
- `oflstage list [--base BASE] [--status STATUS]
  [--component-kind KIND] [--criticality LEVEL]`,
  `oflstage show CODE` — available quantity and mass, reserved
  share and below-minimum-stock flag derived.
- `oflstage status CODE planned|staged|depleted|cancelled
  [--on DATE]` — staging needs the base active and stamps the
  staged date.
- `ofllift add CODE --base BASE --asset ASSET
  --component-kind KIND --lift-on DATE --mass-kg KG
  --rigging-kg KG --wind-limit-ms MS --forecast-wind-ms MS` —
  gross load (component plus rigging) inside the base crane
  capacity and the asset at the site the base serves; starts
  planned.
- `ofllift list [--base BASE] [--asset ASSET] [--status STATUS]
  [--component-kind KIND]`, `ofllift show CODE` — gross mass,
  crane utilisation and headroom, wind margin derived.
- `ofllift status CODE planned|approved|completed|cancelled
  [--on DATE]` — approval is second-person, on or before the
  lift date, with the forecast inside the wind limit.
- `oflmob add CODE --base BASE
  --kind annual_service|major_component|cable_repair|blade_campaign|substation|inspection
  --starts-on DATE --ends-on DATE --planned-turbines N
  --technician-count N --vessel-days N --helicopter-hours H
  --budget AMOUNT` — a package with neither vessel days nor
  helicopter hours is refused; starts as a draft.
- `oflmob list [--base BASE] [--status STATUS] [--kind KIND]`,
  `oflmob show CODE` — duration, technician-days and budget per
  turbine and per technician-day derived.
- `oflmob status CODE draft|active|completed|cancelled
  [--on DATE]` — activation is second-person with no overlapping
  active mobilisation of the same kind from the same base.
## Battery recycling traceability

- `brecpassport add CODE --site SITE --serial SERIAL
  --chemistry lfp|nmc|nca|lmo|lto|lead_acid|sodium_ion
  --manufacturer NAME --model NAME --manufactured-on DATE
  --nominal-kwh KWH --mass-kg KG --soh-percent PCT
  [--retired-on DATE]` — one physical battery by unique serial;
  residual energy and specific energy derived; starts registered.
- `brecpassport list [--site SITE] [--status STATUS]
  [--chemistry CHEMISTRY]`, `brecpassport show CODE`.
- `brecpassport status CODE
  registered|retired|collected|processing|recycled|quarantined|closed`
  — moves past registered need a retired-on date, recycled needs
  a verified lot, and closing is refused under a dispatched
  transfer, unverified lots or assays, or no verified assay.
- `brecpassport report [--site SITE] [--as-of DATE]` — per-passport
  custody, lots and verified metal recovery; exits `1` on
  quarantine, a transfer dispatched over thirty days, collected
  or processing without a received transfer, processing without
  a lot, or recycled/closed without a verified assay.
- `brectransfer add CODE --passport PASSPORT --from-party NAME
  --to-party NAME --shipped-on DATE --mass-kg KG
  --document-ref REF` — the sender must be the party that
  received the previous transfer, only one transfer may be
  dispatched at a time, and shipped mass stays inside the
  passport mass; starts dispatched.
- `brectransfer list [--passport PASSPORT] [--status STATUS]`,
  `brectransfer show CODE`.
- `brectransfer status CODE dispatched|received|rejected|void
  [--on DATE]` — receipt is second-person and dated no earlier
  than dispatch.
- `breclot add CODE --passport PASSPORT --facility NAME
  --process discharge|dismantle|shred|hydromet|pyromet|direct_recycling
  --processed-on DATE --input-kg KG --output-kg KG` — stages run
  in order, input stays inside the previous stage output, a
  terminal stage ends the sequence, and no lot starts while a
  transfer is dispatched; starts recorded.
- `breclot list [--passport PASSPORT] [--status STATUS]
  [--process PROCESS]`, `breclot show CODE` — yield and loss
  derived.
- `breclot status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `brecassay add CODE --lot LOT --element ELEMENT
  --theoretical-kg KG --recovered-kg KG --purity-percent PCT
  --method icp_ms|icp_oes|xrf|titration|gravimetric
  --sampled-on DATE` — the element must suit the passport
  chemistry, recovered stays inside theoretical content and lot
  output, one live assay per element per lot; starts recorded.
- `brecassay list [--lot LOT] [--status STATUS]
  [--element ELEMENT]`, `brecassay show CODE` — recovery rate
  and purity-adjusted recovered mass derived.
- `brecassay status CODE recorded|verified|void [--on DATE]` —
  verification is second-person; only verified assays count in
  the trace report.

## Geothermal brine lithium extraction

- `glithfield add CODE --site SITE --reservoir NAME
  --technology dle_adsorption|dle_ion_exchange|dle_membrane|evaporation|precipitation
  --design-flow-litres-day N --feed-grade-mg-l N
  --recovery-target-percent PCT [--commissioned-on DATE]` — one
  reservoir and extraction plant; feed lithium and nameplate
  output derived from flow, grade and target; starts planned.
- `glithfield list [--site SITE] [--status STATUS]
  [--technology TECHNOLOGY]`, `glithfield show CODE`.
- `glithfield status CODE
  planned|commissioning|operating|suspended|decommissioned` —
  operating needs a commissioned-on date, and decommissioning is
  refused under unverified batches or assays or stored product.
- `glithfield report [--site SITE] [--as-of DATE]` — per-field
  verified yield, reinjection, latest chemistry and product
  balance; exits `1` on no recent verified batch, recovery below
  target, poor direct-extraction reinjection, stale or difficult
  chemistry, or long-stored product.
- `glithbatch add CODE --field FIELD --run-on DATE
  --brine-litres N --feed-grade-mg-l N --recovered-kg KG
  --spent-litres N` — recovered lithium may not exceed the feed
  content derived from volume and grade, spent brine may not
  exceed brine processed, and the field must be operating or
  suspended; starts recorded.
- `glithbatch list [--field FIELD] [--status STATUS]`,
  `glithbatch show CODE` — theoretical content, recovery rate
  against target and reinjection ratio derived.
- `glithbatch status CODE recorded|verified|void [--on DATE]` —
  verification is second-person; only verified batches make
  product or count in the report.
- `glithassay add CODE --field FIELD --sampled-on DATE
  --lithium-mg-l N --magnesium-mg-l N --calcium-mg-l N
  --silica-mg-l N --boron-mg-l N
  --method icp_ms|icp_oes|aas|titration` — brine chemistry from
  commissioning onward; starts recorded.
- `glithassay list [--field FIELD] [--status STATUS]
  [--method METHOD]`, `glithassay show CODE` — magnesium- and
  calcium-to-lithium ratios and grade class derived.
- `glithassay status CODE recorded|verified|void [--on DATE]` —
  verification is second-person; only verified assays count as
  current chemistry.
- `glithproduct add CODE --batch BATCH
  --compound carbonate|hydroxide|chloride|metal --mass-kg KG
  --purity-percent PCT` — contained lithium derives from the
  compound factor, and lots on one batch may never together
  contain more lithium than it recovered; starts stored.
- `glithproduct list [--batch BATCH] [--field FIELD]
  [--status STATUS] [--compound COMPOUND]`,
  `glithproduct show CODE` — contained lithium, lithium
  carbonate equivalent and batch share derived.
- `glithproduct status CODE stored|shipped|delivered|void
  [--on DATE] [--buyer NAME]` — shipping needs a named buyer and
  a date no earlier than the batch run; voiding a stored lot
  returns its lithium to the batch balance.
## Pumped-hydro cavern operations

- `phccavern add CODE --site SITE --name NAME
  --geology granite|basalt|salt|limestone|sandstone|shale
  --head-m M --usable-volume-m3 M3 [--dead-volume-m3 M3]
  --initial-volume-m3 M3 --min-level-percent PCT
  --max-level-percent PCT --max-flow-m3s M3S --depth-m M
  --seepage-limit-m3-day M3 [--commissioned-on DATE]` — the
  initial inventory starts inside the operating level band,
  seepage limit inside one percent of usable volume per day;
  current inventory, fill, potential energy and hydrostatic
  pressure derived; starts draft.
- `phccavern list [--site SITE] [--status STATUS]
  [--geology GEOLOGY]`, `phccavern show CODE`.
- `phccavern status CODE draft|active|suspended|retired` —
  activation needs a commissioned date; retirement is refused
  under an active unit, a planned movement or an unverified
  inspection.
- `phccavern report [--site SITE] [--as-of DATE]` — per-cavern
  inventory, realised round-trip efficiency and latest verified
  inspection; exits `1` on an active cavern with no active unit,
  inventory outside the band, a missing, overdue or failed
  inspection, seepage over the limit, a stale planned movement
  or realised round-trip efficiency below sixty percent.
- `phcunit add CODE --cavern CAVERN --name NAME
  --kind reversible_francis|ternary_set|separate_pump_turbine
  --rated-power-kw KW --pump-power-kw KW --max-flow-m3s M3S
  --pump-efficiency-percent PCT
  --turbine-efficiency-percent PCT [--commissioned-on DATE]` —
  rated power inside the turbine power the cavern head and flow
  deliver, pump power covering the lift against that head;
  starts draft.
- `phcunit list [--cavern CAVERN] [--status STATUS]
  [--kind KIND]`, `phcunit show CODE` — hydraulic, turbine and
  pump-input power, round-trip efficiency and flow share derived.
- `phcunit status CODE draft|active|maintenance|suspended|retired`
  — activation needs a commissioned date, an active cavern and
  room under the cavern maximum flow for all active units.
- `phcmove add CODE --unit UNIT
  --kind pump|generate|makeup|drain --occurred-on DATE
  --duration-hours H --volume-m3 M3 [--energy-kwh KWH]` —
  average flow inside the unit maximum, volume inside the
  operating band, implied efficiency inside the declared
  efficiency and above half; makeup and drain carry no energy;
  starts planned.
- `phcmove list [--unit UNIT] [--cavern CAVERN]
  [--status STATUS] [--kind KIND]`, `phcmove show CODE` —
  signed volume, potential energy, average flow and implied
  efficiency derived.
- `phcmove status CODE planned|confirmed|void [--on DATE]` —
  confirmation is second-person and leaves the cavern inventory
  inside its operating band; confirmed movements never void.
- `phcinsp add CODE --cavern CAVERN
  --kind liner|rock_mass|penstock|gate_valve|surge_shaft|seepage
  --method visual|sonar|pressure_test|rov|diver|geophysics
  --result pass|conditional|fail --inspected-on DATE
  --next-due-on DATE --seepage-m3-day M3 --pressure-kpa KPA` —
  a pass cannot carry seepage above the cavern limit, a fail
  brings the next inspection inside ninety days; starts recorded.
- `phcinsp list [--cavern CAVERN] [--status STATUS]
  [--kind KIND] [--result RESULT]`, `phcinsp show CODE` —
  seepage share of the limit and interval derived.
- `phcinsp status CODE recorded|verified|void [--on DATE]` —
  verification is second-person; only verified inspections
  clear the cavern report.

## Solar canopy parking operations

- `scpcanopy add CODE --site SITE --name NAME
  --structure single_post|double_post|long_span|pergola
  --bay-capacity N --canopy-area-m2 M2 --capacity-kw KW
  --clearance-m M --tilt-deg DEG --azimuth-deg DEG
  --snow-load-pa PA --wind-load-pa PA
  --drainage gutter|soakaway|rain_garden|direct
  [--commissioned-on DATE]` — capacity density and covered area
  per bay inside their bands, clearance and tilt bounded; bay
  counts, charger capacity and solar share derived; starts draft.
- `scpcanopy list [--site SITE] [--status STATUS]
  [--structure STRUCTURE] [--drainage DRAINAGE]`,
  `scpcanopy show CODE`.
- `scpcanopy status CODE draft|active|suspended|retired` —
  activation needs a commissioned date; retirement is refused
  under an available bay, an unconfirmed session or an
  unverified inspection.
- `scpcanopy report [--site SITE] [--as-of DATE]` — per-canopy
  bays, thirty-day occupancy, solar share and latest verified
  inspection; exits `1` on an active canopy with no available
  bay, a missing, overdue or failed inspection, a stale recorded
  session or chargers outrating the canopy beyond grid assist.
- `scpbay add CODE --canopy CANOPY --bay-number N
  --kind standard|accessible|ev|family|loading --width-m M
  --length-m M [--charger-power-kw KW]` — dimensions fit the
  kind, only EV bays carry a standard-rating charger, live bays
  never outnumber the canopy capacity; starts available.
- `scpbay list [--canopy CANOPY] [--status STATUS] [--kind KIND]`,
  `scpbay show CODE` — confirmed sessions, parked hours, energy,
  solar share and fees derived.
- `scpbay status CODE available|maintenance|closed|retired` —
  retirement is refused under an unconfirmed session.
- `scpsession add CODE --bay BAY
  --vehicle-kind car|van|truck|motorcycle|bicycle
  --occurred-on DATE --duration-hours H [--energy-kwh KWH]
  [--solar-kwh KWH] [--fee-usd USD]` — the vehicle fits the bay
  kind, charged energy inside charger rating over the stay,
  solar share inside the energy and the canopy nameplate;
  starts recorded.
- `scpsession list [--bay BAY] [--canopy CANOPY]
  [--status STATUS] [--vehicle-kind KIND]`,
  `scpsession show CODE` — solar share, grid energy, average
  charge power and fee per hour derived.
- `scpsession status CODE recorded|confirmed|void [--on DATE]` —
  confirmation is second-person; confirmed sessions never void.
- `scpinsp add CODE --canopy CANOPY
  --kind structure|drainage|lighting|corrosion|electrical|snow_load
  --method visual|torque_test|thermal|load_test|ultrasonic|drone
  --result pass|conditional|fail --inspected-on DATE
  --next-due-on DATE --deflection-mm MM --ponding-m M` — a pass
  cannot carry deflection beyond span/250 or roof-loading
  ponding, a fail brings the next inspection inside ninety days;
  starts recorded.
- `scpinsp list [--canopy CANOPY] [--status STATUS] [--kind KIND]
  [--result RESULT]`, `scpinsp show CODE` — deflection limit and
  interval derived.
- `scpinsp status CODE recorded|verified|void [--on DATE]` —
  verification is second-person; only verified inspections
  clear the canopy report.
## Wind repowering operations

- `wrpproj add CODE --site SITE --name NAME
  --grid-export-cap-kw KW --baseline-annual-kwh KWH
  --target-annual-kwh KWH --starts-on DATE --target-cod-on DATE
  [--permit-ref REF]` — target energy beats the baseline and
  fits what the export cap could carry in a year; layout
  capacity, count reduction and capacity factors derived;
  starts draft.
- `wrpproj list [--site SITE] [--status STATUS]`,
  `wrpproj show CODE`.
- `wrpproj status CODE draft|approved|in_progress|completed|cancelled
  [--on DATE]` — approval is second-person and needs a permit
  reference plus new capacity beating old; completion needs
  every old turbine removed, every new one commissioned, no
  open work and no unverified assessment.
- `wrpproj report [--site SITE] [--as-of DATE]` — per-project
  layout uplift, works and consent state; exits `1` on no
  capacity uplift, count not reduced, overdue work, unverified
  or failed assessment, no verified noise assessment while
  building, or target COD passed uncompleted.
- `wrpturb add CODE --project PROJECT --role old|new --model MODEL
  --rated-kw KW --rotor-m M --hub-m M
  --foundation existing|reused|extended|new` — blade-tip
  clearance and specific power inside real rotor bands, new
  layout together inside the grid export cap, layout locked at
  approval; tip height and specific power derived.
- `wrpturb list [--project PROJECT] [--role ROLE]
  [--status STATUS] [--foundation FOUNDATION]`,
  `wrpturb show CODE`.
- `wrpturb status CODE planned|removed|installed|commissioned|void`
  — only voiding a planned position is direct, and only while
  draft; removal, installation and commissioning arrive by
  completing the matching work.
- `wrpwork add CODE --project PROJECT [--turbine TURBINE]
  --kind dismantle|foundation|crane_lift|cable|grid_outage|commissioning|restoration
  --contractor NAME --planned-start-on DATE --planned-end-on DATE
  --estimated-usd USD` — window inside the project, turbine role
  matching the kind, no overlap or duplicate open event work on
  one turbine; starts planned.
- `wrpwork list [--project PROJECT] [--turbine TURBINE]
  [--kind KIND] [--status STATUS]`, `wrpwork show CODE` —
  planned days and cost variance derived.
- `wrpwork status CODE planned|in_progress|completed|cancelled
  [--on DATE] [--actual-usd USD]` — completion is second-person
  with the actual cost, and completing a dismantle, crane lift
  or commissioning moves its turbine in the same transaction.
- `wrpassess add CODE --project PROJECT
  --kind noise|shadow_flicker|wake|bird_bat|grid_compliance
  --method modelled|measured --limit N --measured N
  --result pass|conditional|fail --assessed-on DATE
  --next-due-on DATE` — the result must agree with the permit
  limit; headroom and share of limit derived; starts recorded.
- `wrpassess list [--project PROJECT] [--kind KIND]
  [--method METHOD] [--result RESULT] [--status STATUS]`,
  `wrpassess show CODE`.
- `wrpassess status CODE recorded|verified|void [--on DATE]` —
  verification is second-person, dated no earlier than the
  assessment.

## Tidal lagoon operations

- `tlaglagoon add CODE --site SITE --name NAME
  --basin-area-km2 KM2 --wall-length-m M --mean-range-m M
  --min-level-m M --max-level-m M --grid-export-cap-kw KW
  --design-annual-kwh KWH --target-operating-on DATE
  [--consent-ref REF]` — the level band spans at least the mean
  range, design energy fits both the export cap and the basin
  physics over 705 semidiurnal cycles; prism volume, theoretical
  cycle energy and exchange time derived; starts draft.
- `tlaglagoon list [--site SITE] [--status STATUS]`,
  `tlaglagoon show CODE`.
- `tlaglagoon status CODE
  draft|approved|operating|decommissioned|cancelled [--on DATE]`
  — approval is second-person and needs a consent reference,
  turbines and sluice discharge that exchanges the prism inside
  half a tidal cycle; operating needs a commissioned turbine.
- `tlaglagoon report [--site SITE] [--as-of DATE]` — per-lagoon
  consent, exchange and generation state; exits `1` on a passed
  target date, no commissioned turbine, slow prism exchange, a
  sluice in maintenance, stale cycles, or low realisation.
- `tlagturbine add CODE --lagoon LAGOON
  --kind bulb|rim|straflo --rated-kw KW --runner-m M
  --min-head-m M --rated-head-m M --max-head-m M` — the head
  band sits inside the lagoon level span, the fleet inside the
  grid export cap, and the layout locks at approval.
- `tlagturbine list [--lagoon LAGOON] [--kind KIND]
  [--status STATUS]`, `tlagturbine show CODE`.
- `tlagturbine status CODE planned|installed|commissioned|void
  [--on DATE]` — installation and commissioning are dated and
  second-person; commissioning needs the lagoon approved.
- `tlagsluice add CODE --lagoon LAGOON
  --kind sluice|fish_pass|navigation_lock --width-m M
  --sill-level-m M --discharge-m3s M3S` — only sluices claim
  discharge, and every sill sits inside the level band.
- `tlagsluice list [--lagoon LAGOON] [--kind KIND]
  [--status STATUS]`, `tlagsluice show CODE`.
- `tlagsluice status CODE planned|active|maintenance|retired`
  — the last active sluice of an operating lagoon cannot leave
  service.
- `tlagcycle add CODE --lagoon LAGOON --mode ebb|flood
  --starts-at TIMESTAMP --ends-at TIMESTAMP --start-level-m M
  --end-level-m M --predicted-kwh KWH` — levels move the way the
  mode says, inside the band, without overlapping a live cycle;
  predicted energy is capped by basin physics and by the
  commissioned nameplate over the window.
- `tlagcycle list [--lagoon LAGOON] [--mode MODE]
  [--status STATUS]`, `tlagcycle show CODE` — theoretical
  energy, efficiency cap and forecast error derived.
- `tlagcycle status CODE open|closed|void [--on DATE]
  [--actual-kwh KWH]` — closing is second-person with the
  actual, capped the same way as the prediction.
## Solar thermal district operations

- `sdtplant add CODE --site SITE --name NAME
  --design-supply-c C --design-return-c C --peak-demand-kw KW
  --annual-demand-kwh KWH --target-solar-percent PCT
  --storage-medium pit|tank|borehole|phase_change
  --storage-capacity-kwh KWH --backup-capacity-kw KW
  --starts-on DATE [--network-ref REF]` — supply at least 10 C
  above return, annual demand inside what peak could carry in a
  year, target solar fraction at most 95%; field totals, target
  solar heat and achieved fraction derived; starts draft.
- `sdtplant list [--site SITE] [--status STATUS]
  [--storage-medium MEDIUM]`, `sdtplant show CODE`.
- `sdtplant status CODE draft|approved|operating|suspended|retired
  [--on DATE]` — approval is second-person and needs a network
  reference, a live collector field whose rating plus backup
  covers peak demand, and seasonal storage holding at least a
  twentieth of the targeted annual solar heat; operating needs
  an operating collector; retiring needs every collector stood
  down and no unverified day or check.
- `sdtplant report [--site SITE] [--as-of DATE]` — per-plant
  solar fraction, field and check state; exits `1` on an
  operating plant below its target fraction, unverified or
  failed or overdue checks, unverified days, a maintenance-heavy
  field, or stale day records.
- `sdtcoll add CODE --plant PLANT
  --kind flat_plate|evacuated_tube|parabolic_trough|linear_fresnel
  --aperture-m2 M2 --rated-kw KW --tilt-deg DEG
  --azimuth-deg DEG --efficiency-percent PCT` — specific power
  inside the 100-900 W/m2 band a thermal collector can claim,
  live field rating at most twice peak demand; specific power
  and peak cover derived; starts planned.
- `sdtcoll list [--plant PLANT] [--kind KIND] [--status STATUS]`,
  `sdtcoll show CODE`.
- `sdtcoll status CODE
  planned|installed|operating|maintenance|retired|void
  [--on DATE]` — commissioning into operating is second-person;
  a collector with an unverified check may not retire.
- `sdtday add CODE --plant PLANT --recorded-on DATE
  --irradiation-wh-m2 WH --solar-heat-kwh KWH
  --backup-heat-kwh KWH --delivered-kwh KWH
  --storage-start-kwh KWH --storage-end-kwh KWH
  --supply-c C --return-c C` — the heat balance must close with
  losses at most thirty percent of heat in, solar heat inside
  the live field ceiling under the day's irradiation, storage
  levels inside the store; solar fraction and losses derived;
  starts recorded, one live record per plant per day.
- `sdtday list [--plant PLANT] [--status STATUS]`,
  `sdtday show CODE`.
- `sdtday status CODE recorded|verified|void [--on DATE]` —
  verification is second-person, dated no earlier than the day.
- `sdtcheck add CODE --plant PLANT [--collector COLLECTOR]
  --kind stagnation|freeze_protection|glycol|pressure|leakage|insulation
  --limit N --measured N --result pass|conditional|fail
  --checked-on DATE --next-due-on DATE` — the result must agree
  with the limit; headroom and share of limit derived; starts
  recorded.
- `sdtcheck list [--plant PLANT] [--collector COLLECTOR]
  [--kind KIND] [--result RESULT] [--status STATUS]`,
  `sdtcheck show CODE`.
- `sdtcheck status CODE recorded|verified|void [--on DATE]` —
  verification is second-person, dated no earlier than the
  check.

## Floating wind mooring integrity operations

- `fwmunit add CODE --site SITE --name NAME
  --platform-kind semi_submersible|spar|tension_leg|barge
  --anchor-kind drag_embedment|suction_pile|driven_pile|gravity|plate
  --water-depth-m M --rated-kw KW --rotor-diameter-m M
  --hub-height-m M --design-tension-kn KN --watch-circle-m M
  --planned-lines N --starts-on DATE [--array-ref REF]` — blade
  tip clears the sea by ten metres, watch circle no wider than
  the water is deep, three to twenty-four planned lines; tip
  clearance, line cover and weakest safety factor derived;
  starts draft.
- `fwmunit list [--site SITE] [--status STATUS]
  [--platform-kind KIND] [--anchor-kind KIND]`,
  `fwmunit show CODE`.
- `fwmunit status CODE draft|approved|operating|suspended|retired
  [--on DATE]` — approval is second-person and needs an array
  reference, the full planned spread of live lines, and a weakest
  line holding at least twice design tension; operating needs
  every planned line operating; retiring needs every line stood
  down and no unverified survey or check.
- `fwmunit report [--site SITE] [--as-of DATE]` — per-unit
  spread, tension and check state; exits `1` on an operating
  unit with a short spread, peak tension above eighty percent
  of design, offset outside the watch circle, unverified,
  failed or overdue checks, unverified surveys, a
  maintenance-heavy spread, or stale surveys.
- `fwmline add CODE --unit UNIT
  --kind chain|wire_rope|synthetic_fibre --length-m M
  --diameter-mm MM --min-breaking-kn KN --pretension-kn KN
  --azimuth-deg DEG` — length between the water depth and twelve
  times it, pretension inside design tension, breaking load at
  least twice pretension, no two live lines on one azimuth, live
  spread inside the planned count; scope and safety factor
  derived; starts planned.
- `fwmline list [--unit UNIT] [--kind KIND] [--status STATUS]`,
  `fwmline show CODE`.
- `fwmline status CODE
  planned|installed|operating|maintenance|retired|void
  [--on DATE]` — commissioning into operating is second-person;
  a line with an unverified check may not retire.
- `fwmsurvey add CODE --unit UNIT --recorded-on DATE
  --mean-tension-kn KN --max-tension-kn KN --offset-m M
  --heading-deg DEG --wave-height-m M --wind-ms MS` — peak at or
  above mean and inside the weakest operating line's breaking
  load, offset inside twice the watch circle; tension above
  design and offset outside the watch circle are stored as
  evidence; utilisation and dynamic amplification derived;
  starts recorded, one live survey per unit per day.
- `fwmsurvey list [--unit UNIT] [--status STATUS]`,
  `fwmsurvey show CODE`.
- `fwmsurvey status CODE recorded|verified|void [--on DATE]` —
  verification is second-person, dated no earlier than the
  survey.
- `fwmcheck add CODE --unit UNIT [--line LINE]
  --kind corrosion|fatigue|abrasion|marine_growth|anchor_drag|tension_sensor
  --limit N --measured N --result pass|conditional|fail
  --checked-on DATE --next-due-on DATE` — the result must agree
  with the limit and the next due date falls within five years;
  headroom and share of limit derived; starts recorded.
- `fwmcheck list [--unit UNIT] [--line LINE] [--kind KIND]
  [--result RESULT] [--status STATUS]`, `fwmcheck show CODE`.
- `fwmcheck status CODE recorded|verified|void [--on DATE]` —
  verification is second-person, dated no earlier than the
  check.

## Offshore substation and subsea export cable operations

- `osssub add CODE --site SITE --name NAME
  --platform-kind jacket|monopile|gravity|floating
  --array-voltage-kv KV --export-voltage-kv KV --rated-mva MVA
  --water-depth-m M --distance-km KM --planned-circuits N
  --starts-on DATE [--grid-ref REF]` — export voltage steps up
  from array voltage, one to six planned circuits; step-up,
  circuit cover and capacity cover derived; starts draft.
- `osssub list [--site SITE] [--status STATUS]
  [--platform-kind KIND]`, `osssub show CODE`.
- `osssub status CODE draft|approved|operating|suspended|retired
  [--on DATE]` — approval is second-person and needs a grid
  reference, the full planned live circuits and circuit rating
  covering the substation rating; operating needs every planned
  circuit energised; retiring needs every circuit stood down,
  no unverified survey or check and no open fault.
- `osssub report [--site SITE] [--as-of DATE]` — per-substation
  circuit, burial, thermal and fault state; exits `1` on an
  operating substation with short or under-capacity circuits,
  open faults, exposed, unverified or stale surveys,
  unverified, failed or overdue checks, or a maintenance-heavy
  spread.
- `osscircuit add CODE --substation SUB
  --kind export|interconnector --route-km KM --voltage-kv KV
  --conductor-mm2 MM2 --continuous-a A --rated-mva MVA
  --burial-target-m M [--landing-ref REF]` — route between the
  distance to shore and three times it, voltage matching export
  voltage, live circuits inside the planned count, one live
  circuit per landing reference; route slack and rating share
  derived; starts planned.
- `osscircuit list [--substation SUB] [--kind KIND]
  [--status STATUS]`, `osscircuit show CODE`.
- `osscircuit status CODE
  planned|installed|energised|maintenance|retired|void
  [--on DATE]` — energising is second-person; a circuit with an
  open fault or unverified survey may not retire.
- `ossjoint add CODE --circuit CIRCUIT
  --kind factory|field|repair_splice|transition
  --chainage-km KM --water-depth-m M --installed-on DATE` —
  chainage on the route, depth inside twice the substation
  depth, one live joint per chainage; starts planned.
- `ossjoint list [--circuit CIRCUIT] [--kind KIND]
  [--status STATUS]`, `ossjoint show CODE`.
- `ossjoint status CODE planned|installed|tested|failed|retired|void
  [--on DATE]` — testing is second-person, dated no earlier
  than installation.
- `osssurvey add CODE --circuit CIRCUIT --recorded-on DATE
  --surveyed-km KM --min-burial-m M --mean-burial-m M
  --exposed-m M --free-spans N --max-span-m M
  --protection-kind none|rock_dump|mattress|trenching` —
  surveyed length inside the route, mean burial at or above
  the minimum; exposed or below-target burial stored as
  evidence; coverage derived; starts recorded, one live survey
  per circuit per day.
- `osssurvey list [--circuit CIRCUIT] [--protection-kind KIND]
  [--status STATUS]`, `osssurvey show CODE`.
- `osssurvey status CODE recorded|verified|void [--on DATE]` —
  verification is second-person, dated no earlier than the
  survey.
- `osscheck add CODE --circuit CIRCUIT
  --kind continuous|emergency|cyclic --limit-temp-c C
  --measured-temp-c C --load-a A --assessed-a A
  --result pass|conditional|fail --checked-on DATE
  --next-due-on DATE` — the result must agree with temperature
  limit and assessed rating, assessed inside twice continuous
  rating, next due within five years; headroom derived; starts
  recorded.
- `osscheck list [--circuit CIRCUIT] [--kind KIND]
  [--result RESULT] [--status STATUS]`, `osscheck show CODE`.
- `osscheck status CODE recorded|verified|void [--on DATE]` —
  verification is second-person, dated no earlier than the
  check.
- `ossfault add CODE --circuit CIRCUIT
  --kind insulation|phase|earth|sheath|armour|joint_failure|third_party
  --occurred-on DATE --chainage-km KM --lost-mva MVA` —
  chainage on the route, lost capacity inside the circuit
  rating; starts open.
- `ossfault list [--circuit CIRCUIT] [--kind KIND]
  [--status STATUS]`, `ossfault show CODE`.
- `ossfault status CODE open|investigating|repaired|closed|void
  [--on DATE]` — marking repaired is second-person and needs a
  tested repair splice installed since the fault.
## PV module end-of-life recycling operations

- `pvreplant add CODE --site SITE --name NAME
  --design-intake-tonnes-day T --storage-capacity-tonnes T
  --recovery-target-percent PCT --hazardous-cap-percent PCT
  --starts-on DATE [--permit-ref REF]` — storage holds at
  least a day of design intake, recovery target inside
  50-99%, hazardous cap inside 0.1-10%; line cover, storage
  days, verified recovery and hazardous share derived; starts
  draft.
- `pvreplant list [--site SITE] [--status STATUS]`,
  `pvreplant show CODE`.
- `pvreplant status CODE draft|approved|operating|suspended|retired
  [--on DATE]` — approval is second-person and needs a permit
  reference and operating dismantling capacity covering design
  intake; operating needs an operating line; retiring needs
  every line stood down and no open batch, unverified run or
  unconfirmed certificate.
- `pvreplant report [--site SITE] [--as-of DATE]` — per-plant
  intake, yield and certificate state; exits `1` on an
  operating plant with a quarantined batch, unverified runs,
  unconfirmed certificates, recovery below target, hazardous
  share above cap, a maintenance-heavy line fleet, or stale
  verified runs.
- `pvreline add CODE --plant PLANT
  --kind manual_dismantling|mechanical|thermal_delamination|chemical_etching
  --capacity-tonnes-day T --max-module-kg KG` — live line
  fleet at most twice design intake, max module mass inside
  5-100 kg; capacity share of design derived; starts planned.
- `pvreline list [--plant PLANT] [--kind KIND] [--status STATUS]`,
  `pvreline show CODE`.
- `pvreline status CODE
  planned|installed|operating|maintenance|retired|void
  [--on DATE]` — commissioning into operating is second-person;
  a line with an unverified run may not retire.
- `pvrebatch add CODE --plant PLANT --source-ref REF
  --module-kind mono_crystalline|poly_crystalline|thin_film_cdte|thin_film_cigs|perovskite
  --received-on DATE --module-count N --intake-tonnes T
  --hazardous-declared-tonnes T` — operating plant only,
  average module mass inside 5-60 kg, declared hazardous
  fraction at most fifteen percent, batch inside the storage
  envelope, one live batch per source per day; starts received.
- `pvrebatch list [--plant PLANT] [--module-kind KIND]
  [--status STATUS]`, `pvrebatch show CODE`.
- `pvrebatch status CODE
  received|quarantined|accepted|processed|rejected [--on DATE]`
  — acceptance is second-person, dated no earlier than
  receipt; processed needs verified runs covering at least
  ninety-five percent of intake.
- `pvrerun add CODE --batch BATCH --line LINE --run-on DATE
  --input-tonnes T --glass-tonnes T --silicon-tonnes T
  --silver-kg KG --copper-tonnes T --hazardous-tonnes T
  --residue-tonnes T` — the mass balance must close with
  unexplained mass at most two percent of input, each yield
  banded against module composition, hazardous share inside
  the plant cap, input inside line capacity and what remains
  of the batch; recovery and yield shares derived; starts
  recorded, one live run per batch, line and day.
- `pvrerun list [--batch BATCH] [--line LINE] [--status STATUS]`,
  `pvrerun show CODE`.
- `pvrerun status CODE recorded|verified|void [--on DATE]` —
  verification is second-person, dated no earlier than the run.
- `pvrecert add CODE --plant PLANT
  --material glass|silicon|silver|copper --buyer-ref REF
  --issued-on DATE --mass-kg KG` — live certificates per
  material never exceed verified recovered mass of that
  material; headroom derived; starts issued.
- `pvrecert list [--plant PLANT] [--material MATERIAL]
  [--status STATUS]`, `pvrecert show CODE`.
- `pvrecert status CODE issued|confirmed|void [--on DATE]` —
  confirmation is second-person, dated no earlier than issue.

## Grid thermal energy storage operations

- `gtesunit add CODE --site SITE --name NAME
  --medium molten_nitrate_salt|molten_chloride_salt|rock_bed|concrete_block|ceramic_brick
  --capacity-kwh KWH --charge-rate-kw KW --discharge-rate-kw KW
  --hot-temp-c C --cold-temp-c C
  --heat-loss-cap-percent-day PCT --roundtrip-target-percent PCT
  --starts-on DATE [--permit-ref REF]` — nameplate duration at
  either rate inside 2-200 hours, temperature swing at least
  50 C, heat-loss cap inside 0.01-5% per day, round-trip
  target inside 50-99%; durations, verified round trip,
  latest heat loss and tested capacity derived; starts draft.
  Distinct from LDES contracts, district-heat stores and CSP
  salt loops: the grid-scale thermal unit itself is the asset.
- `gtesunit list [--site SITE] [--medium MEDIUM]
  [--status STATUS]`, `gtesunit show CODE`.
- `gtesunit status CODE draft|approved|operating|suspended|retired
  [--on DATE]` — approval is second-person and needs a permit
  reference; operating needs the latest decided insulation
  check passed; retiring is second-person and needs no
  unverified cycle, audit or capacity test and no undecided
  insulation check.
- `gtesunit report [--site SITE] [--as-of DATE]` — per-unit
  cycle, heat-loss, insulation and capacity-test state; exits
  `1` on an operating unit with unverified or undecided
  records, a failed latest insulation check, round trip below
  target, heat loss above cap, tested capacity under ninety
  percent of nameplate, stale verified cycles or stale
  verified heat-loss audits.
- `gtescycle add CODE --unit UNIT --cycle-on DATE
  --charged-kwh KWH --discharged-kwh KWH --charge-hours H
  --discharge-hours H --start-soc-percent PCT
  --end-soc-percent PCT --peak-temp-c C` — operating unit
  only, charged and discharged heat inside nameplate
  capacity, discharge at most charge, implied average leg
  power inside the unit rates, peak temperature inside the
  hot envelope plus overshoot; round trip, loss and average
  leg powers derived; starts recorded, one live cycle per
  unit and day.
- `gtescycle list [--unit UNIT] [--status STATUS]`,
  `gtescycle show CODE`.
- `gtescycle status CODE recorded|verified|void [--on DATE]`
  — verification is second-person, dated no earlier than the
  cycle.
- `gtesaudit add CODE --unit UNIT --audit-on DATE
  --hold-hours H --start-kwh KWH --end-kwh KWH
  --ambient-temp-c C --surface-temp-c C` — standing heat-loss
  hold test: stored heat inside nameplate capacity, remaining
  heat at most the starting heat, shell no colder than
  ambient and no hotter than the medium envelope; loss, loss
  share, loss per day and within-cap derived; starts
  recorded, one live audit per unit and day.
- `gtesaudit list [--unit UNIT] [--status STATUS]`,
  `gtesaudit show CODE`.
- `gtesaudit status CODE recorded|verified|void [--on DATE]`
  — verification is second-person, dated no earlier than the
  audit.
- `gtescheck add CODE --unit UNIT --checked-on DATE
  --method thermography|surface_survey|core_sample|ultrasonic
  --coverage-percent PCT --defects-found N
  --max-surface-temp-c C --insulation-thickness-mm MM` —
  coverage inside 10-100%, thickness inside 10-2000 mm,
  hottest spot inside the medium envelope; passable derived;
  starts recorded, one live check per unit, day and method.
- `gtescheck list [--unit UNIT] [--method METHOD]
  [--status STATUS]`, `gtescheck show CODE`.
- `gtescheck status CODE recorded|passed|failed|void
  [--on DATE]` — the decision is second-person, dated no
  earlier than the check; a pass needs at least eighty
  percent coverage, at most two defects and no surface spot
  above eighty degrees.
- `gtescap add CODE --unit UNIT --tested-on DATE
  --charged-kwh KWH --discharged-kwh KWH --hold-hours H
  --peak-temp-c C` — capacity proof on an approved, operating
  or suspended unit: charged heat inside nameplate capacity,
  discharge at most charge, peak temperature inside the hot
  envelope plus overshoot; tested capacity and round trip
  derived; starts recorded, one live test per unit and day.
- `gtescap list [--unit UNIT] [--status STATUS]`,
  `gtescap show CODE`.
- `gtescap status CODE recorded|verified|void [--on DATE]` —
  verification is second-person, dated no earlier than the
  test.
## Guarantees-of-origin registry and carbon accounting

- `goaccount add CODE --holder-ref REF
  --scheme eu_go|uk_rego|us_rec|irec|other --opened-on DATE
  --expiry-months N --grid-factor-g-kwh N
  --residual-factor-g-kwh N [--registry-ref REF]` — expiry
  window inside 6-36 months, residual factor never below the
  grid factor, one live account per holder and scheme; issued,
  transferred, cancelled, residual and avoided/residual
  emissions derived; starts draft.
- `goaccount list [--scheme SCHEME] [--status STATUS]
  [--holder-ref REF]`, `goaccount show CODE`.
- `goaccount status CODE draft|active|suspended|closed
  [--on DATE]` — approval and closing are second-person;
  approval needs a registry reference, closing needs no live
  balance, unverified issuance, unconfirmed movement or draft
  statement.
- `goaccount report [--scheme SCHEME] [--as-of DATE]` — per
  account certificate state; exits `1` on an active account
  with expired or soon-expiring live balance, unverified
  issuances, unconfirmed movements, or no issued statement
  covering the last twelve months.
- `goissue add CODE --account ACCOUNT --site SITE
  --technology solar|wind|hydro|geothermal|biomass|marine
  --meter-ref REF --vintage-start DATE --vintage-end DATE
  --issued-on DATE --quantity-mwh N --serial-start N` — active
  account only, vintage at most twelve months, issued after the
  vintage and within twelve months of it, serial block never
  overlapping a live block in the scheme, meter and vintage
  never issued twice; expiry and remaining balance derived;
  starts issued.
- `goissue list [--account ACCOUNT] [--site SITE]
  [--technology KIND] [--status STATUS]`, `goissue show CODE`.
- `goissue status CODE issued|verified|void [--on DATE]` —
  verification is second-person; voiding needs no live
  transfers or cancellations.
- `gotransfer add CODE --issuance ISSUANCE --from-holder REF
  --to-holder REF --quantity-mwh N --transferred-on DATE
  [--price-usd-mwh USD]` — verified issuance only, distinct
  holders, dated inside issuance-to-expiry, quantity inside the
  remaining balance after live transfers and cancellations;
  starts recorded.
- `gotransfer list [--issuance ISSUANCE] [--status STATUS]
  [--to-holder REF]`, `gotransfer show CODE`.
- `gotransfer status CODE recorded|confirmed|void [--on DATE]`
  — confirmation is second-person, dated no earlier than the
  transfer.
- `gocancel add CODE --issuance ISSUANCE --beneficiary-ref REF
  --purpose scope2_market|disclosure|compliance|voluntary
  --quantity-mwh N --cancelled-on DATE --reporting-year YYYY` —
  verified issuance only, reporting year inside the
  vintage-to-expiry window, quantity inside the shared
  remaining balance; avoided emissions derived; starts
  recorded.
- `gocancel list [--issuance ISSUANCE] [--purpose PURPOSE]
  [--status STATUS] [--beneficiary-ref REF]`,
  `gocancel show CODE`.
- `gocancel status CODE recorded|confirmed|void [--on DATE]` —
  confirmation is second-person, dated no earlier than the
  cancellation.
- `gostmt add CODE --account ACCOUNT --period-start DATE
  --period-end DATE --scope annual|quarterly|audit|disclosure
  [--auditor-ref REF]` — one live statement per account, scope
  and period; period quantities and emissions derived; starts
  draft.
- `gostmt list [--account ACCOUNT] [--scope SCOPE]
  [--status STATUS]`, `gostmt show CODE`.
- `gostmt status CODE draft|issued|void [--on DATE]` — issue is
  second-person, dated no earlier than the period end, and
  audit scope needs an auditor reference.

## Wave-energy converter arrays

- `wecdevice add CODE --site SITE
  --device-type point_absorber|oscillating_water_column|overtopping|attenuator|oscillating_surge
  --array-ref REF --position-ref REF --rated-kw N
  --capture-width-tenths-m N --water-depth-m N
  --operating-hs-tenths N --survival-hs-tenths N
  --commissioned-on DATE` — survival Hs above operating Hs, one
  live device per site position; mooring, PTO, test and survival
  figures derived; starts draft.
- `wecdevice list [--site SITE] [--device-type KIND]
  [--status STATUS] [--array-ref REF]`, `wecdevice show CODE`.
- `wecdevice status CODE draft|active|maintenance|retired
  [--on DATE]` — approval and retirement are second-person;
  approval needs an installed mooring line, no failed line and
  an active PTO system; retirement needs no open survival
  event, live PTO system or unresolved mooring.
- `wecdevice report [--device-type KIND] [--as-of DATE]` — per
  device array state; exits `1` on a working device with no
  installed mooring, a failed or inspection-overdue line, no
  active PTO, an unverified or stale or failed latest PTO
  test, or a survival event open over a fortnight.
- `wecmooring add CODE --device DEVICE --line-ref REF
  --line-type chain|wire|synthetic|hybrid
  --anchor-type drag|embedment|suction|gravity|pile
  --design-load-kn N --pretension-kn N --planned-on DATE
  --inspection-due-on DATE` — pretension below design load,
  inspection inside five years, one live line per reference per
  device; margin and interval derived; starts planned.
- `wecmooring list [--device DEVICE] [--line-type KIND]
  [--anchor-type KIND] [--status STATUS]`,
  `wecmooring show CODE`.
- `wecmooring status CODE planned|installed|failed|retired
  [--on DATE]` — installation is confirmed second-person,
  inside the planned-to-inspection window; the last installed
  line cannot retire under a generating device.
- `wecpto add CODE --device DEVICE
  --pto-type hydraulic|pneumatic|direct_drive|mechanical
  --rated-pressure-bar N --relief-pressure-bar N
  --commissioned-on DATE [--fluid-ref REF]
  [--accumulator-litres N]` — relief above rated by at most
  half, hydraulic plant needs fluid and accumulator; starts
  draft.
- `wecpto list [--device DEVICE] [--pto-type KIND]
  [--status STATUS]`, `wecpto show CODE`.
- `wecpto status CODE draft|active|isolated|retired
  [--on DATE]` — activation is second-person and one system is
  active per device; retirement needs no unverified test.
- `wecptest add CODE --pto PTO --tested-on DATE --hs-tenths N
  --period-tenths N --absorbed-kw N --electrical-kw N
  --peak-pressure-bar N` — active PTO only, sea state inside
  the operating envelope, electrical inside absorbed and the
  device rating, peak inside relief; efficiency and outcome
  derived; starts recorded, one live test per system, day and
  sea state.
- `wecptest list [--pto PTO] [--status STATUS]`,
  `wecptest show CODE`.
- `wecptest status CODE recorded|verified|void [--on DATE]` —
  verification is second-person, dated no earlier than the test.
- `wecsurvival add CODE --device DEVICE
  --trigger-kind forecast|observed|drill --started-on DATE
  --peak-hs-tenths N [--peak-wind-kmh N]` — working device
  only, forecast/observed peaks reach the survival threshold
  (only a drill may rehearse below it), one open event per
  device; starts entered.
- `wecsurvival list [--device DEVICE] [--trigger-kind KIND]
  [--status STATUS]`, `wecsurvival show CODE`.
- `wecsurvival status CODE entered|exited|void [--on DATE]` —
  exit is second-person, dated no earlier than entry; duration
  derived.

## Crew, certifications, shifts, spare parts

- `crew add CODE --name NAME --role operator|electrician|technician|supervisor [--home-site SITE]`
- `crew list [--status active|inactive]`, `crew status CODE active|inactive`
- `crew compliance --as-of DATE [--warn-days N] [--crew CREW]
  [--include-inactive]` — read-only compliance snapshot (default
  warn window 30 days, active crew only unless `--include-inactive`
  or a specific `--crew` is named). Every certification kind is
  judged per member: `valid`, `expiring` (expires on/before
  `--as-of` + `--warn-days`; expiry on the as-of day itself still
  counts as expiring, not expired), `expired`, or `missing` (never
  held, or not yet issued — the schema has no required-kind-per-role
  mapping, so missing warns rather than fails). Scheduled-shift
  load is clipped to the trailing 7 and 28 calendar days ending on
  `--as-of` (cancelled shifts excluded), flagging over 60 hours in
  the 7-day window. Rest violations — a scheduled shift starting
  under 11 hours after the binding previous shift ends, overlaps
  included — are reported when the later shift starts inside the
  28-day window; `shift add` refuses such pairs, so one here
  arrived by import, restore or direct edit. Fleet rollup counts
  cells/members by band, total and peak load, and violations.
  Exits `1` when any certification is expired or any rest
  violation is found; expiring/missing alone exit `0`.
- `crew utilisation --from DATE --to DATE [--site SITE] [--crew CREW]
  [--include-inactive] [--standard-hours-per-week H]
  [--min-utilisation-pct P] [--max-utilisation-pct P]` — read-only
  utilisation report over the inclusive window (defaults: 40-hour
  standard week, 50-110% band, active crew only unless
  `--include-inactive` or a specific `--crew` is named; with
  `--site`, crew homed there plus anyone rostered there, counting
  only that site's shifts against the member's whole prorated
  capacity). The schema has no timesheet actuals or travel legs, so
  the proxies are explicit: rostered is scheduled plus completed
  shift time clipped to the window with overlaps merged, worked is
  the completed part, travel is rostered time away from the home
  site (unknown with no home site) plus site switches between
  consecutive shifts. Capacity is the standard week prorated over
  the window; utilisation is rostered over capacity, judged per
  member against the band. Overtime is rostered time beyond a
  standard day (a fifth of the standard week) in each UTC calendar
  day, with worked-only overtime alongside; idle gaps are spaces
  between consecutive rostered shifts net of the 11-hour minimum
  rest, with rostered/idle day streaks. Cancelled shifts are lost
  roster, never rostered. Per-crew, per-site and per-duty rollups
  plus a fleet rollup (site/duty seconds are raw, fleet seconds
  merged, so double-booking shows as overlap). Exits `1` when any
  assessed member's utilisation is outside the band.
- `cert add CODE --crew CREW --kind electrical|working_at_height|lockout_tagout|battery|wind_turbine|solar_array --issued-on DATE --expires-on DATE`
- `cert list [--crew CREW]`
- `cert expiring --within-days N --as-of DATE`
- `shift add CODE --crew CREW --site SITE --duty operations|electrical|height_work|battery_work --starts-at TIMESTAMP --ends-at TIMESTAMP`
  — no overlaps, at least 11 hours rest between shifts, at most 12
  hours per shift, at most 60 scheduled hours in any rolling seven
  days, and electrical/height/battery duties require a certification
  valid on the shift start date. Certifications of one kind for one
  person must not overlap in validity.
- `shift cancel CODE`, `shift list [--crew CREW] [--site SITE]`
- `shift eligible --site SITE --duty DUTY --starts-at TIMESTAMP --ends-at TIMESTAMP`
  — every crew member assessed with the same rules `shift add`
  enforces, eligible first with reasons for the rest; exits `1` when
  nobody is eligible.
- `shift roster --from TIMESTAMP --to TIMESTAMP [--site SITE]` —
  scheduled hours per crew, duty and site, flagging certifications
  that expire during a shift that needs them (exit `1`).
- `part add CODE --name NAME [--unit UNIT] [--reorder-point N]`, `part list`
- `part consume --work-order WO --part PART --quantity N [--note TEXT]`
  — consumption is recorded against the work order's asset and draws
  down site stock when the part is tracked there; over-issue is
  refused and rolls the consumption back.
- `part receive CODE --part PART --site SITE --quantity N [--note TEXT]`
- `part return CODE --work-order WO --part PART --quantity N [--note TEXT]`
  — returns unused parts to the asset's site; more than net consumed
  is refused.
- `part adjust CODE --part PART --site SITE --quantity-delta N --reason TEXT`
  — signed correction; the balance may not go negative.
- `part reorder --part PART --reorder-point N`
- `part stock [--site SITE] [--part PART] [--low]` — balances derived
  from the movement ledger, flagged at or below the reorder point.
- `part stock-health --as-of DATE [--site SITE] [--dead-days N]
  [--window-days N]` — read-only stock health per tracked part/site
  line (defaults: dead after 180 days, demand window 90 days). The
  balance is rebuilt from movements stamped on or before `--as-of`
  (later movements are counted in `movements_after_as_of`, never
  included) and judged against the reorder point: `stockout` (zero
  with a reorder point), `critical` (below it), `low` (exactly on
  it), `empty` (zero, no reorder point) or `healthy`, with deficit,
  surplus and cover in basis points. Demand is net outflow (issues
  minus returns) over the trailing window `(as-of - window-days,
  as-of]`; `cover_milli_days` is how long the balance lasts at that
  rate, and `stockout_risk` is `stockout`/`high` (critical, or cover
  within the replenishment lead — 14 days when no active supplier
  catalogues the part)/`medium` (low, or cover within 45 days)/`low`.
  Dead stock is a positive balance whose last movement is at least
  `--dead-days` old. Value tied up (`value_cents`, plus dead and
  excess-over-reorder shares) prices the balance at the cheapest
  active catalogue row, the same basis as `purchase reorder`;
  unpriced lines report `value_cents: null`, are counted in
  `unpriced_count` and make `value_complete` false rather than
  valuing at zero. Open orders (placed or partially received,
  ordered on or before `--as-of`) add `on_order_quantity`,
  `projected_balance` and `covered_by_open_order`. Lines sort
  worst-first; `dead_stock` repeats the dead lines by dead value;
  `sites` rolls lines up per site (a filtered site appears even when
  empty, and an unknown `--site` is refused); `untracked_parts`
  lists parts that existed by `--as-of` with no movement in scope.
  Catalogue prices and order states are current records — only the
  movement ledger is rewound. Exits `1` when any line is critical
  (strictly below its reorder point, stockouts included); low, empty
  or dead lines alone exit `0`.
- `part movements [--site SITE] [--part PART] [--kind K]` — the ledger.
- `part report [--work-order WO]` — net consumption (consumed minus
  returned) per work order and part.

## Alarms

- `alarm-rule add CODE --site SITE --name NAME --metric power|temperature|soc|voltage|frequency|status --comparator above|below --threshold VALUE --severity info|warning|major|critical [--asset ASSET] [--deadband VALUE] [--delay-seconds N]`
  — values are decimal milli-units (stored exactly as integers);
  an asset-scoped rule's asset must belong to the site.
- `alarm-rule list [--site SITE] [--asset ASSET] [--status active|disabled|retired] [--severity S] [--metric M]`,
  `alarm-rule show CODE`
- `alarm-rule disable CODE`, `alarm-rule enable CODE`,
  `alarm-rule retire CODE` — disabled and retired rules raise
  nothing; retiring is final.
- `alarm raise CODE --rule RULE --value VALUE --at TIMESTAMP [--asset ASSET] [--message TEXT]`
  — manual raise, bypassing threshold and delay; if an alarm is
  already open for the rule and asset it counts as a re-raise on
  that alarm (peak and raise count updated) instead of duplicating.
- `alarm evaluate --rule RULE --value VALUE --at TIMESTAMP [--asset ASSET] [--code CODE] [--message TEXT]`
  — one reading against a rule. Breach is strictly beyond
  threshold plus deadband; back at or inside the threshold
  auto-clears an active or acknowledged alarm; in between is the
  hysteresis hold zone where nothing changes. With a delay, the
  breach must persist for `--delay-seconds` before raising, and a
  non-breaching reading resets that clock. Shelved alarms are
  never auto-cleared.
- `alarm list [--site SITE] [--asset ASSET] [--rule RULE] [--status active|acknowledged|shelved|cleared] [--severity S]`,
  `alarm show CODE` — show includes the full event ledger.
- `alarm ack CODE [--at TIMESTAMP]` — active alarms only.
- `alarm shelve CODE --until TIMESTAMP --reason TEXT [--at TIMESTAMP]`
  — park an active or acknowledged alarm; the reason is required
  and `--until` must be after the shelving instant.
- `alarm unshelve CODE [--at TIMESTAMP]` — back to active, or to
  acknowledged if it had been acked before shelving.
- `alarm clear CODE --note TEXT [--at TIMESTAMP]` — clear an open
  alarm; the note is required.
- `alarm-report kpis --site SITE --from TIMESTAMP --to TIMESTAMP`
  — raised/cleared counts, MTTA/MTTR with exact totals,
  ack-within-target percentage (target is the escalation limit),
  severity/status breakdowns, top rules by raises, stale actives.
- `alarm-report escalations --at TIMESTAMP [--site SITE]` — active
  alarms unacknowledged beyond their severity limit (critical
  15m, major 60m, warning 240m, info never); newly escalated
  alarms are stamped once with an event, so re-running is safe.
  Exits `1` when any alarm is escalated.
- `alarm-report flood --site SITE --from TIMESTAMP --to TIMESTAMP [--threshold N]`
  — raises plus re-raises in the window versus the threshold
  (default 10); exits `1` when flooding.
- `alarm-report stale --at TIMESTAMP [--site SITE] [--min-age-seconds N]`
  — open alarms at least that old (default one day); exits `1`
  when any are stale.
## Land leases, site permits, insurance

- `lease add CODE --site SITE --landlord NAME --parcel REF --area-m2 N --starts-on DATE --ends-on DATE --annual-rent-usd USD [--escalation-percent PCT] [--frequency monthly|quarterly|annual] [--notice-days N] [--renewal-option] [--note TEXT]`
  — a draft lease; rent escalates by the fixed percentage on each
  anniversary, compounded exactly and rounded half-up to cents.
- `lease list --as-of DATE [--site SITE] [--status S] [--landlord NAME]`,
  `lease show CODE --as-of DATE` — notice deadline, current escalated
  annual rent, outstanding rent and next due date are derived as-of.
- `lease status CODE draft|active|suspended|expired|terminated [--on DATE]`
  — activation refuses an overlapping active/suspended lease of the
  same parcel at the same site; expiry needs `--on` on or after the
  end date; termination needs `--on`, refuses unpaid rent due by
  then, and waives rent due after it.
- `lease renew CODE NEWCODE --starts-on DATE --ends-on DATE [--annual-rent-usd USD]`
  — exercise the renewal option: draft a successor lease on the same
  parcel and terms, starting no earlier than the old lease ends and
  defaulting rent to the escalated rent reached at expiry.
- `lease preview CODE` — the full rent schedule without writing:
  periods charged in advance on their first day, a truncated final
  period pro-rated by days.
- `lease schedule CODE [--prefix PREFIX]` — generate missing rent
  payments for an active/suspended lease; idempotent per due date.
- `lease payments --as-of DATE [--lease LEASE] [--site SITE] [--status scheduled|paid|waived|overdue]`,
  `lease payment CODE --as-of DATE` — overdue is derived as-of, never
  stored.
- `lease pay CODE --amount-usd USD --on DATE [--reference TEXT]` —
  partial payments accumulate; overpayment is refused.
- `lease waive CODE --reason TEXT` — forgive the outstanding balance;
  whoever generated the schedule cannot waive its payments.
- `lease rent-report --as-of DATE [--site SITE]` — open rent split
  into due (due on or before `--as-of`), overdue (due before it)
  and upcoming, totalled by site; exits `1` when rent is overdue.
  Rent due today is due but not overdue, a part payment reports
  only its outstanding remainder, and paid or waived periods leave
  every bucket.
- `lease expiry-report --as-of DATE [--within-days N]` — active or
  suspended leases whose notice deadline (end minus notice days)
  or end falls inside the horizon, horizon day included, ordered
  by end date; exits `1` when a notice deadline has passed or a
  lease has lapsed still active. `current_annual_rent_cents` is
  the escalated rent at the earlier of `--as-of` and the end date.
  Draft leases never appear.
- `lease obligations --as-of DATE [--site SITE] [--landlord NAME]
  [--within-days N]` — the unified land/lease obligation report:
  every active, suspended or expired lease (draft and terminated
  leases are not obligations) with its phase (`not_started`,
  `current`, `notice_window`, `lapsed`, `expired`), notice deadline
  and days to it and to the end, base/current/final annual rent
  under compound escalation, the next escalation date and increase,
  rent per square metre, and whether a successor lease (the draft
  `lease renew` creates, or any draft/active/suspended lease of the
  same parcel at the same site starting no earlier than this lease
  ends) already covers renewal, with the gap in days. Rent is
  bucketed into arrears (scheduled, outstanding, due before
  `--as-of`; part payments report only the remainder, and the
  oldest arrears date and maximum days overdue are named), due on
  the day itself (due, not yet arrears) and upcoming, beside paid
  and waived totals. Schedule periods that were never generated
  are surfaced as `schedule_gap_*`, split into already-due and
  total, so ungenerated rent cannot hide from the arrears buckets.
  Totals roll up by site and by landlord (annual rent and area
  count live leases only; arrears count in full), with the earliest
  uncovered notice deadline, earliest expiry and next escalation.
  `--within-days` (default 365) sets the horizon for
  `expires_within_horizon` and `notice_deadline_within_horizon`,
  horizon day included. Leases sort worst-first: expired without
  renewal, then arrears, then renewal needed, then by end date.
  Exits `1` when any lease has expired or lapsed with no successor
  lease, or has rent in arrears; a lease merely inside its notice
  window without a successor reports `renewal_needed` but does not
  exit `1` until it actually expires. Read-only: nothing is
  generated, paid or renewed by reporting.

Worked example: a 12000/year lease from 2026-01-01, scheduled and
paid monthly through March, reports no overdue rent at mid-March
and no notice deadline inside 180 days.

```console
$ solvara --db fleet.db --actor ops.lead lease add LSE-01 --site SITE-01 --landlord AcmeFarms --parcel P-9 --area-m2 50000 --starts-on 2026-01-01 --ends-on 2029-01-01 --annual-rent-usd 12000 --escalation-percent 2.5 --notice-days 180 --renewal-option
$ solvara --db fleet.db --actor ops.lead lease status LSE-01 active
$ solvara --db fleet.db --actor ops.lead lease schedule LSE-01
$ solvara --db fleet.db --actor ops.lead lease pay LSE-01-260101 --amount-usd 1000 --on 2026-01-01
$ solvara --db fleet.db --actor ops.lead lease pay LSE-01-260201 --amount-usd 1000 --on 2026-02-01
$ solvara --db fleet.db --actor ops.lead lease pay LSE-01-260301 --amount-usd 1000 --on 2026-03-01
$ solvara --db fleet.db lease rent-report --as-of 2026-03-15
$ solvara --db fleet.db lease expiry-report --as-of 2026-03-15 --within-days 180
```
- `sitepermit add CODE --site SITE --kind planning|environmental|grid_connection|building|operating|other --authority NAME --reference REF [--issued-on DATE] [--expires-on DATE] [--conditions TEXT]`
  — starts `applied`, or `granted` when an issue date is given; the
  same kind and reference cannot be recorded twice live at a site.
- `sitepermit list --as-of DATE [--site SITE] [--kind K] [--status S]`,
  `sitepermit show CODE --as-of DATE`
- `sitepermit status CODE applied|granted|refused|expired|revoked [--issued-on DATE] [--expires-on DATE] [--conditions TEXT] [--on DATE]`
  — granting requires an issue date; expiring requires `--on` on or
  after the expiry date.
- `sitepermit expiring --as-of DATE [--within-days N]` — granted
  permits lapsing soon, already-lapsed ones flagged; exits `1` when
  any granted permit has lapsed.
- `sitepermit compliance --as-of DATE` — operating sites without a
  granted, unexpired operating permit, distinguishing lapsed from
  never granted; exits `1` on any violation.
- `policy add CODE [--site SITE] [--asset ASSET] --insurer NAME --kind property|business_interruption|liability|cyber --starts-on DATE --ends-on DATE --premium-usd USD [--deductible-usd USD] --cover-limit-usd USD`
  — at least one of site/asset is required, and a named asset must
  belong to a named site; the deductible cannot exceed the limit.
- `policy list --as-of DATE [--site SITE] [--asset ASSET] [--kind K] [--status active|void|expired]`,
  `policy show CODE --as-of DATE` — remaining cover is the limit less
  net payable committed to approved/settled claims.
- `policy status CODE active|void|expired [--on DATE]` — voiding is
  refused while claims are submitted or approved; expiry needs
  `--on` on or after the end date.
- `policy expiring --as-of DATE [--within-days N]` — active policies
  ending in the horizon with premium at risk; exits `1` when an
  active policy has already lapsed.
- `policy coverage --as-of DATE` — operating assets with no live
  property cover (asset-named or site-wide) and operating sites with
  no live site-wide liability cover; exits `1` on either gap.
- `insclaim add CODE --policy POLICY --title TITLE --claimed-usd USD [--incident-ref TEXT]`
  — a draft claim; the incident reference is free text.
- `insclaim list [--policy POLICY] [--status S]`, `insclaim show CODE`
- `insclaim submit CODE --on DATE` — inside the policy window, with
  claimed-minus-deductible exposure inside the remaining limit.
- `insclaim approve CODE --on DATE [--approved-usd USD] [--note TEXT]`
  — a second person decides; approval defaults to the claimed
  amount, the deductible is applied to it, and the net payable must
  fit the remaining cover limit.
- `insclaim reject CODE --on DATE [--note TEXT]`,
  `insclaim settle CODE [--on DATE]`, `insclaim withdraw CODE`
- `insclaim ageing --as-of DATE` — submitted and approved claims in
  0-30/31-60/61-90/91+ day buckets; exits `1` when a submitted claim
  has waited over ninety days.
## Contractors, assignments, costing, budgets

- `contractor add CODE --name NAME --kind oem|epc|om_provider|specialist|general [--contact-email EMAIL] [--day-rate-usd USD] [--hourly-rate-usd USD] [--insurance-expiry-on DATE] [--rating-percent PCT]`
  — rates are USD; the rating is stored in basis points.
- `contractor list [--kind K] [--status active|suspended|terminated]`,
  `contractor show CODE` — with open assignments and approved cost.
- `contractor status CODE active|suspended|terminated` — termination
  is refused while assignments are open and is final.
- `contractor update CODE [--contact-email EMAIL] [--day-rate-usd USD] [--hourly-rate-usd USD] [--insurance-expiry-on DATE] [--rating-percent PCT] [--clear-insurance] [--clear-rating]`
  — at least one field; terminated contractors are frozen.
- `contractor performance CODE --as-of DATE` — assignments, completed
  work orders, on-time share against scheduled ends, and attributed
  estimated versus actual/approved cost variance.
- `contractor expiring --as-of DATE [--within-days N]` — insurance
  expiring in the window or already expired; exits `1` when any live
  contractor's insurance has expired.
- `assignment add CODE --work-order WO --contractor CON [--role lead|support|specialist|supervisor] --starts-on DATE [--ends-on DATE]`
  — active contractors only, insurance must cover the start, closed
  work orders refuse, and a contractor cannot overlap themselves on
  one work order.
- `assignment list [--contractor CON] [--work-order WO] [--status active|completed|cancelled]`,
  `assignment show CODE`
- `assignment status CODE completed|cancelled`
- `cost add CODE --work-order WO --kind labour|parts|equipment|travel|other --description TEXT --quantity QTY --unit-rate-usd USD --incurred-on DATE [--contractor CON] [--status estimated|actual]`
  — quantity is decimal milli-units; quantity times rate must be a
  whole number of cents exactly or the entry is refused. Suspended
  contractors cannot incur actuals; terminated contractors take no
  new entries; cancelled work orders refuse costs.
- `cost list [--work-order WO] [--contractor CON] [--status estimated|actual|approved|void] [--kind K]`,
  `cost show CODE`
- `cost actualize CODE [--quantity QTY] [--unit-rate-usd USD] [--incurred-on DATE]`
  — estimate to actual, optionally repriced exactly.
- `cost approve CODE` — actuals only, and the creator cannot approve
  their own entry. Approved entries are immutable.
- `cost void CODE` — estimated or actual entries only.
- `cost summary WO` — estimated versus actual (actual plus approved)
  versus approved, variance cents/basis points, contractor share and
  per-kind totals for one work order.
- `cost report --from DATE --to DATE [--site SITE]` — entries incurred
  in the window (both end days included) by status, kind and
  contractor. Only actual/approved money reaches the per-kind and
  per-contractor splits; estimated and void entries appear in their
  own totals (`estimated_cents`, `void_cents`) and nowhere else.
  Contractor shares order by spend, then code; entries with no
  contractor are `internal_cents`. A reversed window is refused
  with `bad_period` (exit `2`), an unknown site with
  `site_not_found` (exit `1`).
- `cost variance --from DATE --to DATE [--site SITE] [--threshold-percent PCT] [--top N]`
  — estimated versus actual (actual plus approved) for entries
  incurred in the window, split by kind (all five kinds, in kind
  order), contractor (unattributed entries under a `null` contractor,
  also totalled as `internal_estimated_cents`/`internal_actual_cents`)
  and site; contractor and site rows order by variance descending,
  then code. Every row carries estimated/actual/approved/unapproved
  cents, entry counts, `variance_cents` (actual minus estimated),
  `variance_bp` (basis points of estimate, `null` when there was no
  estimate), estimated/actual/approved shares and its own
  `over_threshold` flag. Void entries enter no split and appear only
  in `void_cents`/`void_entries`. `top_overruns` lists the `--top`
  (default `5`, `1`–`100`) work orders with the largest positive
  variance, ties by work-order code, alongside counts of overrun,
  underrun, on-estimate, unestimated (spent, never estimated) and
  estimate-only work orders. A row breaches when its variance
  exceeds `--threshold-percent` (default `10`) of its estimate —
  exactly at the threshold does not breach — or when it spent with
  no estimate at all; `breaches` names every breaching kind,
  contractor and site row. The command exits `1` when the overall
  variance breaches or any of those rows does, so an overrun masked
  by an underrun elsewhere is still bad news, and `0` otherwise.
  `--threshold-percent 0` therefore flags any overrun. A reversed
  window is `bad_period`, a negative threshold `negative_value` and
  an out-of-range `--top` `cost_top_out_of_range` (all exit `2`); an
  unknown site is `site_not_found` (exit `1`). Read-only.

Worked example, with `WO-01` on `PV-01` at `SITE-01` and `CON-01`
registered: an estimate of ten crew-days at $50 and an actual of
eight.

```console
$ solvara --db fleet.db --actor ops.lead cost add CST-01 --work-order WO-01 --kind labour --description CrewDay --quantity 10 --unit-rate-usd 50 --incurred-on 2026-02-01 --contractor CON-01
$ solvara --db fleet.db --actor ops.lead cost add CST-02 --work-order WO-01 --kind labour --description CrewDay --quantity 8 --unit-rate-usd 50 --incurred-on 2026-02-10 --contractor CON-01 --status actual
$ solvara --db fleet.db cost report --from 2026-02-01 --to 2026-02-28 --site SITE-01
$ solvara --db fleet.db cost variance --from 2026-02-01 --to 2026-02-28 --site SITE-01
$ solvara --db fleet.db contractor performance CON-01 --as-of 2026-07-01
```

The report reads `estimated_cents: 50000`, `actual_cents: 40000`
(all of it `labour`, all of it `CON-01` at `share_bp: 10000`), and
performance reports the same pair as `cost_variance_cents: -10000`
(`cost_variance_bp: -2000`): the job came in under estimate. The
variance report reads the same pair overall and on its `labour`,
`CON-01` and `SITE-01` rows (`variance_bp: -2000`, no breaches,
`top_overruns` empty) and exits `0`.
Insurance expiring on the `--as-of` day itself is not yet expired.
- `budget add CODE --year YYYY --amount-usd USD [--site SITE]` — a
  draft annual O&M budget; no site means fleet-wide. One budget per
  site (or fleet) per year.
- `budget list [--site SITE] [--status draft|approved|locked] [--year YYYY]`,
  `budget show CODE` — with allocations and category totals.
- `budget allocate CODE --category labour|parts|contractors|insurance|land|other --month M --amount-usd USD`
  — set one category/month cell of a draft, replacing any previous
  figure.
- `budget phase CODE --category C --amount-usd USD` — phase a category
  total evenly over twelve months; remainder cents go to the earliest
  months so the twelve cells sum exactly.
- `budget approve CODE` — allocations must sum to the budget amount
  exactly (the difference is reported otherwise) and the creator
  cannot approve their own budget.
- `budget lock CODE` — freeze an approved budget's phasing;
  allocations cannot change once approved or locked.
- `budget variance CODE --as-of DATE` — allocated to date (whole
  months through the as-of month; zero before the budget year,
  everything after it) versus actuals (actual/approved cost
  entries incurred in the year up to the as-of day; estimates and
  voided entries excluded) by category and month, with variance,
  remaining, year-end forecast (actuals plus allocations still to
  come) and overspent flags; exits `1` when any category is over
  its allocated-to-date. Contractor-attributed entries count
  under `contractors`; equipment/travel fold into `other`;
  insurance and land have no cost-entry source yet and read zero
  actuals. A category with no allocation to date reports a null
  `variance_bp`, and any spend against it is overspent.
- `budget overspend --year YYYY --as-of DATE` — approved/locked
  budgets with an overspent category, with only the overspent
  category rows attached; exits `1` when any exist. Draft budgets
  are not a baseline and are not counted in `budgets_checked`.

Worked example: approval needs allocations summing to the amount
exactly, by a second person; January variance phases only the
January labour cell.

```console
$ solvara --db fleet.db --actor ops.lead budget add BUD-01 --year 2026 --amount-usd 1200 --site SITE-01
$ solvara --db fleet.db --actor ops.lead budget allocate BUD-01 --category labour --month 1 --amount-usd 600
$ solvara --db fleet.db --actor ops.lead budget allocate BUD-01 --category parts --month 2 --amount-usd 600
$ solvara --db fleet.db --actor finance.lead budget approve BUD-01
$ solvara --db fleet.db budget variance BUD-01 --as-of 2026-01-31
$ solvara --db fleet.db budget overspend --year 2026 --as-of 2026-01-31
```

## Asset topology

- `topology link CODE --parent ASSET --child ASSET --kind string_of|inverter_of|combiner_of|transformer_of|aux_of --valid-from DATE [--note TEXT]`
  — record that the child feeds or hangs off the parent at the same
  site. Kinds are checked against both asset kinds (`string_of`:
  solar array under inverter or solar array; `inverter_of`: inverter
  under inverter or battery; `combiner_of`: solar array or inverter
  under inverter; `transformer_of`: inverter or wind turbine under
  inverter; `aux_of`: any asset under any host). Self-links, cycles,
  cross-site links, decommissioned assets, a second active parent of
  the same kind, and validity overlapping an ended link of the same
  kind are all refused.
- `topology unlink CODE --valid-to DATE` — end an active link from
  that date (after its `valid_from`); the child may then be
  re-linked, from no earlier than the end date.
- `topology list [--site SITE] [--parent ASSET] [--child ASSET] [--kind K] [--status active|ended] [--as-of DATE]`
  — `--as-of` keeps only links whose validity window covered that
  date, active or since ended: the wiring as it stood that day.
  `topology show CODE` adds the child's subtree rollup and the
  parent's child count.
- `topology tree --site SITE` — the site hierarchy: roots, depth,
  per-node subtree asset counts and rated-watt rollups (shared
  children counted once per subtree), totals; exits `1` while orphan
  operating assets exist.
- `topology path ASSET` — the asset's chain to its root following
  primary parents (electrical kinds before `aux_of`), with depth and
  all immediate parents; exits `1` when the asset is an orphan.
- `topology orphans [--site SITE]` — operating assets with no active
  link in either direction, at one site or fleet-wide; exits `1`
  when any exist.

## Availability guarantees

- `guarantee add CODE --site SITE --contractor CON --period-start DATE --period-end DATE --guaranteed-percent PCT --ld-rate-usd-per-bp USD [--ld-cap-usd USD] [--note TEXT]`
  — draft a guarantee that the contractor holds the site at or above
  the guaranteed availability over the half-open period. Liquidated
  damages (LDs) are the shortfall in basis points times the
  per-basis-point rate, capped when a cap is given. Terminated
  contractors and decommissioned sites are refused.
- `guarantee list [--site SITE] [--contractor CON] [--status draft|active|settled|void]`,
  `guarantee show CODE [--as-of DATE]` — with measured/shortfall/LD
  figures once measured, capped and met flags, who created, measured
  and settled it, and elapsed/remaining period days as of a date.
- `guarantee activate CODE` — activation refuses an overlapping
  active guarantee for the same site and contractor.
- `guarantee measure CODE --as-of DATE` — measure a finished period
  (`--as-of` on or after the period end; re-measurement while active
  overwrites and is audited). Method: scope is the site's installed
  base (assets neither planned nor decommissioned) weighted by rated
  watts; only unplanned outages count, clipped to the period with
  open outages clipped at its end; overlapping outages on one asset
  are unioned so simultaneous records never double-charge; measured
  basis points are `1 - sum(rated_w * union_seconds) / (total_rated_w * period_seconds)`,
  rounded half-up once. Planned outage seconds are reported per
  asset but never charged, and the measurement breaks availability
  down per asset and per asset kind. Shortfall is
  `max(0, guaranteed - measured)` and LDs follow the rate and cap.
- `guarantee settle CODE --on DATE` — settle a measured guarantee;
  neither its creator nor its measurer may settle it, and the date
  must not precede the measurement. Settlement is final.
- `guarantee void CODE` — void a draft or active guarantee; settled
  guarantees cannot be voided.
- `guarantee report --as-of DATE [--site SITE] [--contractor CON]` — every active
  guarantee measured over the elapsed slice of its period
  (`[period_start, min(as_of, period_end))`) with the same method,
  shortfall so far, LD exposure at today's figures (rate and cap
  applied), and settled LD totals; exits `1` while any active
  guarantee is below its guaranteed availability to date. Before
  the period starts `elapsed_days` is 0, the measured figures are
  null and nothing is at risk; draft, void and settled guarantees
  are counted (`draft_count` and friends) but never listed. An
  active guarantee whose site has no installed capacity reports
  `capacity_missing: true` instead of failing the whole report.

Worked example, continuing the fleet above (`PV-01` operating at
`SITE-01`, `CON-01` the O&M contractor). The creator, measurer and
settler are three different people:

```console
$ solvara --db fleet.db --actor creator guarantee add GUA-01 --site SITE-01 --contractor CON-01 --period-start 2026-02-01 --period-end 2026-02-11 --guaranteed-percent 95 --ld-rate-usd-per-bp 2 --ld-cap-usd 100
$ solvara --db fleet.db --actor creator guarantee activate GUA-01
$ solvara --db fleet.db --actor ops.lead outage add OUT-01 --asset PV-01 --starts-at 2026-02-02T00:00:00Z --ends-at 2026-02-03T00:00:00Z
$ solvara --db fleet.db guarantee report --as-of 2026-02-06
$ solvara --db fleet.db --actor measurer guarantee measure GUA-01 --as-of 2026-02-11
$ solvara --db fleet.db --actor settler guarantee settle GUA-01 --on 2026-02-11
```

The mid-period report exits `1` with `at_risk: true` — exposure is
what would be owed if the period ended today, not a forecast.
Measuring before 2026-02-11 is refused with `period_not_ended`;
settling as `creator` or `measurer` is refused with
`segregation_of_duties`; settling before measuring with
`not_measured`. Re-measuring while active is allowed and audited,
because outage records get corrected.
## Suppliers and procurement

- `supplier add CODE --name NAME --kind oem|distributor|manufacturer --lead-time-days N [--rating-percent PCT] [--contact-email EMAIL] [--note TEXT]`
  — register a spare-part supplier with a default lead time.
- `supplier status CODE active|suspended|terminated` — terminated is
  final and refused while placed orders are still open.
- `supplier catalog-add CODE --part PART --unit-price-usd USD [--lead-time-days N] [--min-order-quantity N]`
  — catalogue a part (or reprice it); a per-part lead time overrides
  the supplier default. Suspended/terminated suppliers refuse.
- `supplier catalog-list [--supplier SUP] [--part PART]`,
  `supplier catalog-remove CODE --part PART`
- `supplier list [--status active|suspended|terminated] [--kind K]`,
  `supplier show CODE` — with catalogue and open-order counts.

- `supplier performance --as-of DATE [--supplier SUP]` — promised
  versus actual lead time (milli-days), on-time basis points,
  lateness and open overdue orders per supplier.
- `purchase add CODE --supplier SUP --site SITE --ordered-on DATE [--note TEXT]`
  — draft an order for delivery to a site; the supplier must be active.
- `purchase line-add CODE --part PART --quantity N [--unit-price-usd USD]`
  — draft only; price and lead time snapshot from the supplier
  catalogue (minimum order quantity enforced), or pass a price to
  order off-catalogue at the supplier's default lead time. Adding a
  part already on the order tops its quantity up at the same price.
- `purchase line-remove CODE --part PART` — draft only.
- `purchase approve CODE` — second person, non-empty draft, active
  supplier; the creator cannot approve their own order, and a
  refused approval leaves the draft untouched.
  `purchase place CODE [--placed-on DATE]` — approved only, active
  supplier, placed on the order date by default and never before
  it. `purchase show CODE` takes an `--actor`.
- `purchase cancel CODE [--reason TEXT]` — from draft, approved or
  placed, refused once anything has been received (one unit is
  enough; the message names the received count). A reason is kept
  as a second audit entry; a blank reason writes none. Cancelling
  twice reports `already_in_status`.

Worked example:

```console
$ solvara --db fleet.db --actor ops.lead supplier add SUP-01 --name AcmeParts --kind distributor --lead-time-days 14
$ solvara --db fleet.db --actor ops.lead part add FUSE-01 --name Fuse --reorder-point 10
$ solvara --db fleet.db --actor ops.lead supplier catalog-add SUP-01 --part FUSE-01 --unit-price-usd 12.50 --lead-time-days 5 --min-order-quantity 4
$ solvara --db fleet.db --actor ops.lead purchase add PO-01 --supplier SUP-01 --site SITE-01 --ordered-on 2026-03-01
$ solvara --db fleet.db --actor ops.lead purchase line-add PO-01 --part FUSE-01 --quantity 10
$ solvara --db fleet.db --actor finance.lead purchase approve PO-01
$ solvara --db fleet.db --actor ops.lead purchase place PO-01 --placed-on 2026-03-02
$ solvara --db fleet.db --actor ops.lead purchase show PO-01
```
- `purchase list [--status S] [--supplier SUP] [--site SITE]`,
  `purchase show CODE` — totals and the expected date (ordered date
  plus the longest line lead time) are computed from the lines.

- `purchase overdue --as-of DATE [--supplier SUP]` — placed orders
  past their computed expected date, most overdue first; exits `1`
  when any exist.
- `purchase reorder --as-of DATE [--site SITE]` — tracked stock at
  or below its reorder point with a suggested supplier (cheapest
  active catalogue row) and quantity covering the deficit plus
  lead-time demand (reorder point treated as thirty days of cover),
  net of open orders and rounded to the minimum order quantity;
  exits `1` when any suggestion is actionable.
- `purchase spend --from DATE --to DATE [--supplier SUP] [--site SITE]`
  — committed (approved or later) versus received value, by status
  and supplier.
- `purchase cycle --from DATE --to DATE [--site SITE] [--supplier SUP] [--part PART] [--max-late-percent PCT]`
  — requisition-to-receipt cycle times for placed-or-later orders
  ordered in the window (draft, approved and cancelled orders never
  enter the cohort). Unlike `supplier performance`, which judges a
  whole order as of a date, this report works per order line: a line
  completes on the recorded receipt that first brings its cumulative
  received quantity to the ordered quantity (void receipts never
  count), and is late when that date passes the ordered date plus
  the line's own snapshotted lead time. Each completed line splits
  its cycle into placement lag (ordered to placed) and fulfilment
  (placed to completing receipt), alongside first-receipt lag,
  promised lead, signed variance and receipt count. Rollups by
  supplier and by supplier/part give completed/open/late lines,
  late share in basis points, quantities, completed and late value,
  and average/median/min/max cycle in milli-days plus average
  placement, fulfilment, first-receipt, promised, variance and
  lateness. Open lines count toward the cohort, outstanding
  quantity and completion shares, but never toward lead-time
  averages or the late share, whose denominator is completed lines
  only. `deliveries` lists every completed line (supplier, part,
  order order); `late_deliveries` lists the late ones, worst first.
  Exits `1` when the late share is strictly above
  `--max-late-percent` (exact decimal, default `20`; exactly at the
  threshold passes, and no completed lines never exits `1`).
- `receipt record CODE --purchase PO --received-on DATE --lines PART:QTY[,PART:QTY] [--note TEXT]`
  — receive against a placed/partially-received order; each line
  posts a stock receipt at the order's site and cumulative received
  quantity may not exceed the ordered quantity.
- `receipt void CODE --reason TEXT` — second person; reverses the
  stock movements and received counts, refused when the stock has
  already been consumed.
- `receipt list [--purchase PO] [--status recorded|void] [--site SITE]`,
  `receipt show CODE`

## Document control

- `document add CODE --revision N --kind manual|drawing|certificate|report|procedure|other --title TITLE --review-due-on DATE [--site SITE] [--asset ASSET] [--supersedes CODE@REV] [--note TEXT]`
  — register a draft revision; a family (code) is pinned to one kind
  and site/asset scope, and (code, revision) is unique.
- `document list [--status draft|approved|superseded|withdrawn] [--kind K] [--site SITE] [--asset ASSET]`
- `document approve CODE [--revision N] --effective-on DATE` — second
  person (the creator approving their own draft is
  `segregation_of_duties`); atomically supersedes the previously
  approved revision, so exactly one revision is current, and the
  new revision records `supersedes_code`. Older-than-approved
  revisions are refused as `stale_revision`, non-drafts as
  `bad_transition`, and a review date on or before the effective
  date as `bad_period` — the review must outlive the approval.
- `document withdraw CODE [--revision N] --reason TEXT` — a reason
  is required (`note_required` without one). Refused for the
  approved manual of an operating asset (`document_in_use`:
  supersede it instead), for superseded history
  (`bad_transition`) and for an already-withdrawn revision
  (`already_in_status`).
- `document show CODE [--revision N]` — the approved revision by
  default, else the highest; `document history CODE` — every revision.

- `document review --as-of DATE [--within-days N]` — approved
  documents split into overdue (review date before `--as-of`,
  most overdue first, exits `1`) and due soon (review date on or
  before the horizon day; due today is due soon, not overdue).
  Draft, superseded and withdrawn revisions never flag, and
  `approved_count` is the denominator the two lists draw from.
- `document coverage --as-of DATE` — operating assets with no
  approved manual; exits `1` when any asset is uncovered. An
  asset manual, a manual for the asset's site and a fleet-wide
  manual (neither site nor asset) all cover, and stack in
  document-code order in the `manuals` list; a manual scoped to
  another site, a draft manual, or an approved drawing covers
  nothing. Non-operating assets are outside the question.

Worked example, with `PV-01` operating at `SITE-01`:

```console
$ solvara --db fleet.db --actor ops.lead document add DOC-PV-MANUAL --revision 1 --kind manual --title "PV manual" --review-due-on 2027-01-01 --asset PV-01
$ solvara --db fleet.db --actor doc.controller document approve DOC-PV-MANUAL --revision 1 --effective-on 2026-03-01
$ solvara --db fleet.db document review --as-of 2026-03-15 --within-days 90
$ solvara --db fleet.db document coverage --as-of 2026-03-15
```

Both reports answer clean here: nothing is overdue or due within
ninety days, and `PV-01` is covered by `DOC-PV-MANUAL@1`. Run
`document review --as-of 2027-01-02` and the same manual is one
day overdue and the command exits `1`.

The refusals around that example, each leaving the register
unchanged:

```console
$ solvara --db fleet.db --actor ops.lead document approve DOC-PV-MANUAL --revision 1 --effective-on 2026-03-01
$ solvara --db fleet.db --actor ops.lead document withdraw DOC-PV-MANUAL --revision 1 --reason Obsolete
```

The first is `segregation_of_duties` (exit `1`): `ops.lead`
created the draft, so `doc.controller` must approve it. After
that approval the second is `document_in_use` (exit `1`):
`PV-01` is operating and this is its approved manual, so the way
out is approving a newer revision, which supersedes `@1`
atomically — after which withdrawing `@1` is refused as
superseded history.

## Training and competency

- `training course-add CODE --title TEXT --provider TEXT --kind KIND [--level 1-5] --duration-hours HOURS [--validity-months N] [--note TEXT]`
  — a course teaches one competency kind (a certification kind or a
  shift duty: `electrical`, `working_at_height`, `lockout_tagout`,
  `battery`, `wind_turbine`, `solar_array`, `operations`,
  `height_work`, `battery_work`) at a level from 1 to 5. Duration is
  exact milli-hours; validity 0 months means passes never expire.
- `training course-list [--kind KIND] [--status active|retired]`,
  `training course-show CODE` (with record/pass counts),
  `training course-status CODE active|retired` — retired courses
  take no new records but their history stays readable.
- `training record-add CODE --crew CREW --course COURSE --completed-on DATE --assessor NAME --result pass|fail [--score-percent PCT] [--note TEXT]`
  — one assessed attempt. The assessor cannot be the recording
  actor, a scored pass needs at least 50%, one record per crew,
  course and day, and `expires_on` is the completion date plus the
  course validity in calendar months (month-end clamped), valid
  through that day.
- `training record-list [--crew CREW] [--course COURSE] [--result pass|fail]`,
  `training record-show CODE`.
- `training expiring --as-of DATE [--within-days N]` — the latest
  pass per crew/course already expired or expiring inside the
  horizon; exits `1` when any are flagged. A renewal supersedes
  the older pass, a later fail does not erase a pass still in its
  validity window, and a pass completed after `--as-of` is not
  evidence yet. A pass is valid through its expiry day, so
  expiring today reports `days_left: 0`, not expired; validity
  `0` months never flags.
- `training stats --as-of DATE` — per-course attempts, passes,
  pass rate, mean score over scored attempts, distinct crew,
  valid/expired passes split at `--as-of`, and exact training
  milli-hours (course duration times attempts, and times passes);
  exits `1` while expired passes exist. Empty courses report a
  null pass rate and mean score, never a divide-by-zero.

Worked example:

```console
$ solvara --db fleet.db --actor ops.lead crew add CR-01 --name "Tech One" --role electrician --home-site SITE-01
$ solvara --db fleet.db --actor ops.lead training course-add CRS-HV --title HighVoltageSafety --provider AcmeTraining --kind electrical --level 4 --duration-hours 7.5 --validity-months 24
$ solvara --db fleet.db --actor ops.lead training record-add REC-01 --crew CR-01 --course CRS-HV --completed-on 2026-03-10 --assessor assessor.a --result pass --score-percent 87.5
$ solvara --db fleet.db training expiring --as-of 2026-03-15 --within-days 90
$ solvara --db fleet.db training stats --as-of 2026-03-15
```

The pass expires 2028-03-10, so nothing flags; stats show one
attempt, one valid pass and 7500 training milli-hours.
- `competency requirement-add CODE --role ROLE --kind KIND [--level 1-5] [--site SITE] [--note TEXT]`
  — crew of the role (based at the site, when given) must hold the
  kind at the level. `competency requirement-list [--role ROLE]
  [--kind KIND] [--status active|retired] [--site SITE]`,
  `competency requirement-show CODE`,
  `competency requirement-status CODE active|retired`.
- `competency matrix --as-of DATE [--site SITE] [--role ROLE] [--crew CREW] [--include-inactive]`
  — every applicable crew-by-requirement cell judged from evidence:
  an external certification of the mapped kind counts as level 3, a
  passed training record at its course level; a duty requirement
  (`height_work`) accepts its certification kind
  (`working_at_height`). Cells are `satisfied`, `expired` (qualifying
  evidence lapsed) or `missing` (no evidence, a failed attempt, or
  evidence below the level — the reason names which), with coverage
  basis points; exits `1` while gaps exist.
- `competency gaps` — the same filters and totals, only the
  unsatisfied cells. `competency crew CODE --as-of DATE` — one
  person's cells and coverage; exits `1` while they have gaps.

## Report packs and portfolio

- `pack add CODE --title TEXT --period-start DATE --period-end DATE [--note TEXT]`
  — draft a pack over the half-open period. `pack list [--status
  draft|generated|approved]`, `pack show CODE` (frozen lines).
- `pack generate CODE` — compute portfolio KPIs live and freeze
  them as snapshot lines: capacity by asset kind, generation/export/
  import watt-hours with rated-weighted capacity factor and
  availability, finalized settlements, open work/faults/alarms/
  orphans, overdue rent, budget allocated/actual/variance totals,
  safety incidents, crew competency coverage and gaps, training
  validity, and audit counts. Regenerating replaces the snapshot;
  an approved pack is immutable.
- `pack approve CODE` — a second person approves: neither the
  creator nor the generator may approve their own pack.
- `pack compare BASE OTHER` — exact per-metric delta between two
  snapshots (a metric missing on one side reports a null delta);
  exits `1` when a negative-direction metric (open items, overdue
  rent, incidents, gaps) worsened.
- `pack audit CODE` — audit-trail counts by actor, action and
  entity over the pack period.
- `portfolio rollup --as-of DATE` — per site and fleet: installed
  and operating watts by asset kind, operating percent, storage,
  open work/faults/alarms/incidents, overdue rent, topology-orphan
  operating assets and competency gaps; exits `1` when any site
  carries a negative flag (overdue rent, orphans, gaps, operating
  capacity over the grid limit).
- `portfolio flags --as-of DATE` — only the flagged sites; exits
  `1` when any exist.
- `portfolio audit --from TIMESTAMP --to TIMESTAMP` — audit-trail
  slice counts by actor, action and entity over the window.

## Market prices, trading and PPA settlement

Prices are USD per kWh parsed exactly into micro-cents; volumes are
kWh parsed exactly into watt-hours (negative volume is a short
position). Market periods align to the hour and span whole hours.
Money is exact USD cents: a P&L, imbalance charge or PPA amount
that is not a whole number of cents is refused, never rounded.

- `market price-add CODE --region REGION --kind day_ahead|intraday|balancing --period-start TIMESTAMP --period-end TIMESTAMP --price-usd-per-kwh USD --source TEXT [--note TEXT]`
  — one hourly price slot in an uppercase region code (`GB`,
  `DE-LU`); prices may be negative, overlapping slots in the same
  series are refused. `market price-list [--region REGION]
  [--kind KIND] [--from TIMESTAMP] [--to TIMESTAMP]`,
  `market price-show CODE`.
- `market completeness --region REGION --kind KIND --from TIMESTAMP --to TIMESTAMP`
  — expected/present/missing hourly slots with the missing slot
  starts listed; exits `1` while any slot is missing.
- `market average --region REGION --kind KIND --from TIMESTAMP --to TIMESTAMP`
  — exact price sum over slots, whole micro-cent average when it
  divides exactly (null when fractional), min/max, and the same
  completeness fields; exits `1` while incomplete.
- `trade add CODE --site SITE --region REGION --kind KIND --from TIMESTAMP --to TIMESTAMP --volume-kwh KWH --price-usd-per-kwh USD --counterparty TEXT [--note TEXT]`
  — open a signed position (positive long, negative short, zero
  refused). Absolute open volume overlapping the period must stay
  within the site's rated capacity hours (installed rated watts
  times period hours); breaching the limit is refused.
  `trade list [--site SITE] [--status open|closed|settled]
  [--region REGION] [--kind KIND]`, `trade show CODE`.
- `trade close CODE --close-price-usd-per-kwh USD` — close an open
  position, realizing exact P&L (signed volume times close-minus-
  trade price). `trade settle CODE` — a second person settles a
  closed position; the closer cannot settle their own.
- `trade pnl CODE` — realized P&L for closed/settled positions;
  mark-to-market against the complete hourly series for open ones
  (a missing slot is a conflict, not an estimate).
- `trade limits --site SITE --from TIMESTAMP --to TIMESTAMP` —
  rated watts, capacity-hour limit, absolute open volume,
  headroom and utilization bp; exits `1` when over the limit.
- `trade hedge --site SITE --from TIMESTAMP --to TIMESTAMP [--source TEXT]`
  — net/gross open volume of positions inside the window against
  active forecast generation in the window, hedge ratio in bp;
  exits `1` when over-hedged (net long above forecast) or when no
  forecast covers the window (partial).
- `trade imbalance --site SITE --region REGION --from TIMESTAMP --to TIMESTAMP [--forecast-kwh KWH] [--actual-kwh KWH] [--source TEXT]`
  — deviation (actual minus forecast) priced at the complete
  balancing series: a shortfall is a positive charge, a surplus a
  credit. Forecast defaults to active forecasts in the window,
  actual to metered generation (partial metering exits `1`).
- `trade report --from TIMESTAMP --to TIMESTAMP [--site SITE]` —
  per-site and total position counts, long/short/net open volume,
  realized and settled P&L, mark-to-market of priceable open
  positions (unpriced ones counted), and finalized PPA settlement
  counts/amounts; exits `1` while any open position is unpriced.
- `ppa add CODE --contract CONTRACT --region REGION [--price-kind KIND] --floor-usd-per-kwh USD --cap-usd-per-kwh USD [--share-percent PCT] [--settlement-kind physical|financial] [--note TEXT]`
  — attach floor/cap/share terms to a contract of kind `ppa`, once
  per contract; cap must not be below floor, share in (0, 100].
  `ppa list [--site SITE] [--contract CONTRACT] [--region REGION]
  [--settlement-kind KIND]`, `ppa show CODE`.
- `ppa settle CODE --ppa PPA --from TIMESTAMP --to TIMESTAMP` —
  draft settlement for a period inside the active contract:
  metered export priced at the clamped average of the complete
  hourly series, floor/cap binding flagged. Physical terms pay
  the shared export at the clamped price; financial terms settle
  only the clamped-minus-market gap on the shared export
  (positive at the floor, negative at the cap). Overlapping
  non-void settlements are refused; partial metering is flagged.
- `ppa settlements [--ppa PPA] [--status draft|finalized|void]`,
  `ppa settlement-show CODE`.
- `ppa finalize CODE [--accept-partial]` — a second person
  finalizes; partial metering needs `--accept-partial`.
  `ppa void CODE --reason TEXT` — void with a reason, freeing the
  period for a corrected settlement.

## Ancillary grid services

Products are purchasable grid services in a region; sites enrol
capacity against a product at an availability price (per kW-hour
enrolled) and a utilisation price (per kW-hour delivered during an
instructed event), both USD parsed exactly into micro-cents. A
shortfall against an instruction incurs a penalty share of the
shortfall valued at the availability price. Revenue is exact USD
cents or refused, never rounded.

- `ancillary add CODE --kind frequency_response|reserve|reactive_power|black_start --region REGION --name NAME [--note TEXT]`
  — register a product, active on creation. `ancillary list
  [--region REGION] [--kind KIND] [--status active|retired]`,
  `ancillary show CODE`, `ancillary status CODE active|retired` —
  retirement is refused while live enrollments remain.
- `enrollment add CODE --site SITE --product PRODUCT --capacity-kw KW --availability-usd-per-kw-h USD --utilisation-usd-per-kw-h USD [--penalty-percent PCT] --starts-on DATE --ends-on DATE [--note TEXT]`
  — draft enrollment; capacity may not exceed the site's operating
  rated power, the product must be active, and no other live
  enrollment for the same site and product may overlap the window.
  `enrollment list [--site SITE] [--product PRODUCT] [--status STATUS]`,
  `enrollment show CODE`.
- `enrollment status CODE draft|active|suspended|expired|terminated`
  — activation re-checks product, capacity and overlap; expiry
  refuses before the window ends; termination refuses while
  unverified service events are outstanding.
- `serviceevent add CODE --enrollment ENROLLMENT --starts-at TIMESTAMP --ends-at TIMESTAMP --instructed-kw KW [--note TEXT]`
  — instruct an active enrollment for a window inside its dates;
  instructed power may not exceed enrolled capacity and events on
  one enrollment may not overlap. `serviceevent list
  [--enrollment ENROLLMENT] [--site SITE] [--status STATUS]
  [--from TIMESTAMP] [--to TIMESTAMP]`,
  `serviceevent show CODE`.
- `serviceevent deliver CODE --delivered-kw KW` — record positive
  delivery (at most enrolled capacity; over-delivery against the
  instruction is allowed). `serviceevent fail CODE` — record zero
  delivery. `serviceevent verify CODE` — a second person verifies;
  neither instructor nor recorder may verify their own event.
- `ancillary report --month YYYY-MM [--site SITE] [--product PRODUCT] [--kind KIND]`
  — monthly revenue by site and product: availability for enrolled
  capacity over the month overlap (draft/terminated earn nothing),
  utilisation and penalties from verified events starting in the
  month, performance bp, and net cents; exits `1` while events in
  the month are unverified (partial, never priced).
- `ancillary capacity [--site SITE]` — live enrolled capacity by
  site and product against operating rated power, with headroom and
  utilization bp; exits `1` when a product is over-committed (plant
  left service after enrollment).
- `enrollment performance CODE` — verified instructed/delivered
  totals, performance bp, utilisation, penalty and event net;
  exits `1` while events are pending or performance is under 100%.
- `enrollment expiring --as-of DATE [--within-days N]` — live
  enrollments ending by the horizon, overdue first; exits `1` when
  any are listed.
## Asset valuations, repowering and lifecycle

Money is USD cents. A valuation ages the asset in whole calendar
months from `installed_on` to `--as-of` and spreads
`cost - residual` over the useful life in exact monthly cents
(largest-remainder allocation, so the schedule sums to the
depreciable amount and ends exactly at the residual).
`straight_line` charges equally (remainder cents earliest),
`declining_balance` weights months by remaining life
(life, life-1, ..., 1), and `replacement_cost` depreciates today's
replacement cost straight-line by age. An asset with an open fault
at least 90 days old at `--as-of` is impaired by 10% of its
pre-impairment book value, never below the residual; the fault age
behind the decision is stored.

- `valuation add CODE --asset ASSET --as-of DATE --method straight_line|declining_balance|replacement_cost --cost-usd USD [--residual-usd USD] --useful-life-months N [--note TEXT]`
  — one valuation per asset/date/method; the asset must have an
  `installed_on` date on or before `--as-of`.
  `valuation list [--asset ASSET] [--site SITE] [--method METHOD]`,
  `valuation show CODE`.
- `valuation schedule CODE` — the full monthly charge, accumulated
  depreciation and book value behind one valuation.
- `repower add CODE --site SITE --title TEXT --capex-usd USD --expected-uplift-percent PCT [--note TEXT]`
  — draft a repowering project (uplift up to 500%).
  `repower list [--site SITE] [--status STATUS]`,
  `repower show CODE` (asset lines, capacity delta in watts and bp).
- `repower asset-add CODE --asset ASSET --action replace|refurbish|retire [--new-rated-kw KW] [--note TEXT]`
  — draft only; replace requires the new rating, refurbish defaults
  to the current rating, retire takes none. An asset may be in only
  one non-terminal project. `repower asset-remove CODE --asset ASSET`.
- `repower approve CODE` — a second person approves a non-empty
  draft. `repower start CODE`. `repower complete CODE [--on DATE]`
  — not the approver; applies every line in one transaction:
  replace/refurbish set the new rating, move the asset to
  `maintenance` for recommissioning and restart `installed_on`;
  retire decommissions the asset and retires its active meters.
  `repower cancel CODE`.
- `repower payback CODE --as-of DATE` — monthly uplift is the
  site's finalized export revenue for settlements ending in
  `(as_of - 12 months, as_of]` times the expected uplift over
  twelve months; payback months is the ceiling of capex over that
  monthly uplift on the exact rational. No revenue or no uplift is
  partial (null payback) and exits `1`.
- `lifecycle show ASSET --as-of DATE` — age, useful life (latest
  valuation, else the per-kind default: solar 300, wind 240,
  battery 120, inverter 180 months; the source is named),
  remaining months, end-of-life date, book value, open faults and
  last inspection.
- `lifecycle events ASSET` — merged timeline reusing inspections,
  faults, valuations and completed repowering lines.
- `lifecycle report --as-of DATE [--site SITE]` — portfolio book
  value by site and kind from each asset's latest valuation;
  unvalued assets are counted, not silently zeroed; exits `1`
  while any asset is unvalued or past end of life.
- `lifecycle end-of-life --as-of DATE [--site SITE] [--within-months N]`
  — assets past useful life (or due within the horizon); exits `1`
  while any are due. Assets without `installed_on` are counted as
  unaged, never guessed.

## OT cyber security, firmware and patching

Versions are exact numeric segments (`1.10` is newer than `1.9`,
`1.2` equals `1.2.0`); CVSS is basis points of 10.0 (`9800` is 9.8)
and the severity band is derived from it. Patch SLA from disclosure:
critical 7 days, high 30, medium 90, low 180, none 365.

- `otdevice add CODE --asset ASSET --kind inverter_controller|rtu|scada_server|network_switch --firmware-version VERSION --zone field|control|operations|dmz [--ip-ref REF] [--note TEXT]`
  — an inverter controller belongs on an inverter asset; `ip_ref`
  is unique across the register. `otdevice list [--asset ASSET]
  [--site SITE] [--kind KIND] [--status STATUS] [--zone ZONE]`,
  `otdevice show CODE`, `otdevice status CODE active|isolated|retired`.
- `otdevice behind [--device-kind KIND]` — live devices behind the
  latest available firmware for their kind; exits `1` while any.
- `otdevice zones` — device counts by segmentation zone, kinds
  sitting in a zone policy forbids (controllers/RTUs field/control,
  SCADA control/operations, switches anywhere), and assets whose
  devices span zones; exits `1` on any violation.
- `firmware add CODE --device-kind KIND --version VERSION --released-on DATE [--critical] [--note TEXT]`
  — one release per kind/version. `firmware list [--device-kind KIND]
  [--status STATUS]`, `firmware show CODE`,
  `firmware status CODE available|withdrawn` (withdrawn releases stop
  counting as latest and cannot be campaign targets).
- `firmware rollout` — versions in use per device kind, share on
  the latest release in bp, and behind counts; exits `1` while any
  live device is behind.
- `vuln add CODE --device-kind KIND --title TEXT --affected-versions LIST --cvss-bp N --disclosed-on DATE [--note TEXT]`
  — `LIST` entries are exact versions or `<VERSION` / `<=VERSION`
  ceilings, comma-separated. `vuln list [--device-kind KIND]
  [--status STATUS] [--severity SEVERITY]`, `vuln show CODE`.
- `vuln accept CODE` — risk acceptance by a second person.
  `vuln mitigate CODE`. `vuln patched CODE` — refused while a live
  device still runs an affected version. `vuln reopen CODE`.
- `vuln summary --as-of DATE` — counts by severity/status, live
  exposure and overdue totals; exits `1` on an open critical.
- `vuln vulnerable --as-of DATE` — affected live devices per
  open/mitigated vulnerability with SLA due date and overdue days;
  exits `1` while a critical vulnerability is unpatched.
- `vuln overdue --as-of DATE` — only exposures past their severity
  SLA; exits `1` while any.
- `patch add CODE --title TEXT --device-kind KIND --target-version VERSION [--note TEXT]`
  — the target must be a catalogued, available firmware release.
  `patch list [--device-kind KIND] [--status STATUS]` and
  `patch show CODE` carry device lines and coverage in bp.
- `patch device-add CODE --device DEVICE [--note TEXT]` — draft
  only; the device must match the kind, be live, run older firmware
  than the target, and sit in no other open campaign.
  `patch device-remove CODE --device DEVICE` — draft only.
- `patch approve CODE` — second person, non-empty draft.
  `patch start CODE`.
- `patch device-patch CODE --device DEVICE` — marks the line patched
  and advances the device's registered firmware in one transaction.
  `patch device-fail CODE --device DEVICE [--note TEXT]` — a failed
  line may be retried. `patch device-skip CODE --device DEVICE --note TEXT`
  — skipping needs a reason and stays out of coverage.
- `patch complete CODE` — no pending/failed lines, and not the
  approver. `patch cancel CODE`.
## Carbon credits and emissions

- `carbon project-add CODE --site SITE --standard vcs|gold_standard|article_6|other
  --project-type renewable_energy|avoidance|removal --vintage-start YEAR
  --vintage-end YEAR --expected-annual-tco2e N [--validator NAME]` —
  register a project (status `registered`).
- `carbon project-list [--site SITE] [--status STATUS] [--standard STANDARD]`,
  `carbon project-show CODE` — projects with issued/available/
  transferred/retired totals.
- `carbon project-status CODE registered|validated|verified|suspended|closed`
  — validation requires a named validator; closing is refused while
  live batches hold credits.
- `credit issue CODE --project PROJECT --vintage-year YEAR
  --quantity-tco2e N --serial-start N --serial-end N --issued-on DATE`
  — only verified projects receive batches; the serial range length
  must equal the quantity and may not overlap any existing batch.
- `credit list [--project PROJECT] [--site SITE] [--status STATUS]
  [--vintage-year YEAR]`, `credit show CODE` — batches with
  available/reserved/transferred/retired totals; status is derived
  from movements (`issued` → `available` → `partially_retired` →
  `retired`, or `transferred_out` when every credit left).
- `credit activate CODE` — make an issued batch movable.
- `credit serial N` — which batch holds one serial, its status and
  offset in the batch.
- `transfer add CODE --batch BATCH --quantity-tco2e N --counterparty NAME
  --transfer-on DATE` — request a transfer out (pending).
- `transfer approve CODE [--on DATE]` — second person; reserves the
  quantity so approved transfers cannot over-commit the batch.
- `transfer reject CODE [--on DATE]` — second person, from pending or
  approved; releases any reservation.
- `transfer complete CODE [--on DATE]` — credits leave the batch;
  availability is re-checked.
- `transfer list [--batch BATCH] [--project PROJECT] [--status STATUS]`,
  `transfer show CODE`.
- `retire add CODE --batch BATCH --quantity-tco2e N --beneficiary NAME
  --purpose offset|compliance|voluntary --retired-on DATE
  [--certificate-ref REF]` — retire credits; batch status follows.
- `retire cancel CODE [--on DATE]` — second person; credits return
  to the batch, certificate reference stays on record.
- `retire list [--batch BATCH] [--project PROJECT] [--status STATUS]
  [--purpose PURPOSE]`, `retire show CODE`.
- `emissions add CODE --site SITE --period YYYY-MM --scope 1|2|3
  --category NAME --tco2e N [--methodology TEXT]` — one row per
  site/period/scope/category, stored exactly in milli-tCO2e.
- `emissions list [--site SITE] [--period YYYY-MM] [--scope N]
  [--status STATUS]`, `emissions show CODE`.
- `emissions status CODE draft|verified|locked [--on DATE]` —
  verification is second-person; verified may reopen to draft,
  locked is terminal.
- `carbon summary [--project PROJECT] [--site SITE]` — issued/
  available/transferred/retired per project and per vintage, with
  vintages issued above the expected annual quantity flagged.
- `carbon net-position --period YYYY-MM [--site SITE]` — verified/
  locked emissions vs retirements recorded that month; draft
  emissions are excluded and flagged partial; exits `1` while
  uncovered or partial.
- `carbon aging --as-of DATE [--min-age-years N]` — live batches by
  vintage age with availability buckets; exits `1` while credits
  older than three years remain.
- `carbon ledger [--project PROJECT] [--from DATE] [--to DATE]` —
  chronological transfer/retirement ledger export with totals.
- `carbon avoided --from DATE --to DATE --factor-kg-per-mwh KG
  [--site SITE] [--kind export|generation|both] [--factor-source TEXT]`
  — read-only avoided-emissions report at a caller-supplied emission
  factor. The factor is caller policy: exact decimal kg CO2e per MWh
  (at most three decimals), required, never defaulted or invented,
  and echoed with `factor_basis: caller_supplied` plus the optional
  source note; use `environment avoided` instead for the stored
  regional factor in force. The date window is inclusive; meter
  intervals ending in `(from 00:00, to+1day 00:00]` count, so
  readings on both bounds measure exactly the window. Rows roll up
  per site and kind (export and generation are never summed together
  — exported energy was generated first, so a combined total would
  double count; each kind also rolls up across sites, and each site
  across its kinds). Avoided CO2e is Wh × factor, rounded half-up
  once per row and once per kind total from the kind's total Wh.
  Certificates are whole MWh with the remainder stated, pooled per
  kind and summed per site so remainder pooling is visible. A row is
  partial when the site has no meter of the kind, an active meter
  reported no interval in the window, or a contributing interval is
  estimated, spans a reset, starts before the window, or is negative
  (excluded); the command exits `1` only on partial metering. Zero
  energy on a reporting meter and a zero factor exit `0`.

## Green hydrogen production, storage and offtake

- `electrolyser add CODE --site SITE --technology pem|alkaline|soec
  --rated-mw MW --stack-count N --efficiency-percent PCT
  [--commissioned-on DATE]` — efficiency 30–95%; starts in
  commissioning.
- `electrolyser list [--site SITE] [--status STATUS]
  [--technology TECH]`, `electrolyser show CODE` — confirmed
  production totals and lifetime specific consumption included.
- `electrolyser status CODE
  commissioning|operational|maintenance|decommissioned` — operation
  needs a commissioning date; decommissioning is refused while draft
  production is open.
- `hydrogen production-add CODE --electrolyser CODE --period-on DATE
  --operating-hours H --electricity-mwh MWH --hydrogen-kg KG
  --water-litres L` — one record per electrolyser per day, operational
  units only; specific consumption (kWh/kg) is derived and must sit
  in the physical 33.33–100 band, electricity within rated capacity
  over the hours run, water at least 7 litres per kg.
- `hydrogen production-list [--electrolyser CODE] [--site SITE]
  [--status STATUS] [--period-on DATE]`,
  `hydrogen production-show CODE`.
- `hydrogen production-status CODE draft|confirmed|locked [--on DATE]`
  — confirmation is second-person; locked is terminal.
- `hydrogen summary [--site SITE] [--electrolyser CODE]` — confirmed
  production totals, monthly specific-consumption trend, inventory
  by site (drafts counted separately).
- `hydrogen outliers [--threshold-percent PCT] [--site SITE]
  [--electrolyser CODE]` — production deviating from the
  nameplate-efficiency expectation; exits `1` when any are found.
- `h2storage add CODE --site SITE
  --storage-type compressed|liquid|metal_hydride --capacity-kg KG
  --pressure-bar BAR` — starts in service, empty.
- `h2storage list [--site SITE] [--status STATUS]
  [--storage-type TYPE]`, `h2storage show CODE` — inventory,
  headroom and fill included.
- `h2storage status CODE in_service|inspection|out_of_service` —
  out of service needs an empty vessel with no scheduled deliveries.
- `h2storage movement-add CODE --storage CODE --direction in|out
  --quantity-kg KG --movement-on DATE [--reference TEXT]` — inventory
  updates atomically and never leaves the 0..capacity band; only
  in-service vessels move stock.
- `h2storage movement-list [--storage CODE] [--site SITE]
  [--direction in|out] [--status STATUS]`,
  `h2storage movement-show CODE`.
- `h2storage movement-cancel CODE [--on DATE]` — second-person;
  inventory reverses under the same bounds guards.
- `h2storage transfer CODE --from CODE --to CODE --quantity-kg KG
  --movement-on DATE [--reference TEXT]` — paired out/in movements
  (`CODE-OUT`/`CODE-IN`) and both inventories update atomically.
- `h2storage inventory --as-of DATE [--site SITE] [--stale-days N]`
  — headroom, fill and stock age per vessel; exits `1` while any
  vessel is stale or nearly full.
- `offtake contract-add CODE --counterparty NAME --site SITE
  --contracted-kg KG --price-usd-per-kg USD --starts-on DATE
  --ends-on DATE --take-or-pay-percent PCT` — contracted quantity is
  per month; starts as draft.
- `offtake contract-list [--site SITE] [--status STATUS]
  [--counterparty NAME]`, `offtake contract-show CODE`.
- `offtake contract-status CODE
  draft|active|suspended|expired|terminated` — activation refuses an
  overlapping live contract for the same counterparty/site;
  termination refuses while deliveries are scheduled.
- `offtake delivery-add CODE --contract CODE --storage CODE
  --delivery-on DATE --quantity-kg KG` — active contract, date inside
  the term, storage at the contract site; starts scheduled.
- `offtake delivery-list [--contract CODE] [--storage CODE]
  [--status STATUS]`, `offtake delivery-show CODE`.
- `offtake delivery-deliver CODE` — draws storage inventory
  atomically. `offtake delivery-invoice CODE` — invoices quantity ×
  contract price. `offtake delivery-cancel CODE` — scheduled or
  delivered (delivered is second-person and returns stock); invoiced
  is final.
- `offtake fulfilment --contract CODE --period YYYY-MM` — delivered
  vs contracted and the take-or-pay floor, shortfall liability at
  the contract price; exits `1` while short.
- `offtake history --contract CODE [--through YYYY-MM]` —
  month-by-month take-or-pay history with accumulated liability;
  exits `1` while any month is short.
- `offtake ledger [--contract CODE] [--from DATE] [--to DATE]` —
  chronological delivery ledger export with quantity/money totals.
- `h2quality add CODE (--storage CODE | --production CODE)
  --test-on DATE --purity-percent PCT --result pass|fail
  --tester NAME [--contaminants TEXT]` — exactly one source; a pass
  needs at least 99.0% purity, fuel-cell grade (>= 99.9%) is flagged.
- `h2quality list [--storage CODE] [--production CODE]
  [--result pass|fail]`, `h2quality show CODE`.
- `h2quality summary [--storage CODE] [--site SITE]` — pass and
  fuel-cell rates with the latest result per source; exits `1` while
  any latest test failed.

## Land, biodiversity net gain and community benefit

- `parcel add CODE --site SITE --area-ha HA
  --use array|grazing|habitat|access|other
  --land-grade 1|2|3a|3b|4|5 --acquired-on DATE` — area is exact
  milli-hectares; starts acquired.
- `parcel list [--site SITE] [--status STATUS] [--use USE]
  [--land-grade GRADE]`, `parcel show CODE` — habitat/survey/works
  rollups and derived net gain included.
- `parcel status CODE acquired|managed|restoration|returned` —
  returning is refused while grazing is active or land works are
  open; returned is terminal and takes no new obligations.
- `parcel register [--site SITE] [--status STATUS] [--use USE]` —
  parcel register with area breakdown by use, status and grade.
- `habitat add CODE --parcel CODE
  --habitat-type grassland|woodland|wetland|hedgerow|other
  --baseline-units UNITS --target-units UNITS
  [--current-units UNITS] [--condition poor|moderate|good]` —
  target may not sit below baseline; current defaults to baseline.
- `habitat list [--parcel CODE] [--site SITE] [--status STATUS]
  [--habitat-type TYPE]`, `habitat show CODE` — net-gain and
  progress basis points derived from the unit scores.
- `habitat status CODE baseline|managed|achieved|failed
  [--current-units UNITS] [--condition CONDITION]` — rescoring
  rides with the move; achieved needs current at or above target.
- `habitat net-gain [--site SITE] [--required-gain-percent PCT]` —
  baseline vs current vs target per site (10% required by default);
  exits `1` while any site is below the required gain.
- `survey add CODE --parcel CODE --survey-on DATE --surveyor NAME
  --species-count N
  --method transect|quadrat|point_count|camera_trap|other
  [--notable-species TEXT]` — starts as a draft.
- `survey list [--parcel CODE] [--site SITE] [--status STATUS]
  [--method METHOD]`, `survey show CODE`.
- `survey status CODE draft|verified|locked [--on DATE]` —
  verification is second-person; locked is terminal.
- `survey recency --as-of DATE [--months N] [--site SITE]` —
  parcels without verified survey evidence inside N months (12 by
  default; drafts do not count); exits `1` while any are stale.
- `landwork add CODE --parcel CODE
  --work-type seeding|planting|fencing|drainage|grazing_rotation|other
  --planned-on DATE --contractor NAME --cost AMOUNT` — exact cents;
  starts planned.
- `landwork list [--parcel CODE] [--site SITE] [--status STATUS]
  [--work-type TYPE]`, `landwork show CODE`.
- `landwork status CODE planned|in_progress|completed|cancelled
  [--on DATE]` — completion is second-person and records the date.
- `landwork ledger [--parcel CODE] [--site SITE] [--status STATUS]
  [--from DATE] [--to DATE]` — chronological works ledger export
  with completed/open cost totals by status and type.
- `community fund-add CODE --site SITE --annual-amount AMOUNT
  --start-year YYYY [--currency CCC]` — starts active.
- `community fund-list [--site SITE] [--status STATUS]`,
  `community fund-show CODE` — committed/paid grant totals included.
- `community fund-status CODE active|paused|closed` — closing is
  refused while grants are applied or approved.
- `community grant-add CODE --fund CODE --beneficiary NAME
  --purpose TEXT --amount AMOUNT --application-on DATE` — active
  fund only, application year from the fund start year, amount no
  more than the whole annual fund.
- `community grant-list [--fund CODE] [--site SITE]
  [--status STATUS] [--beneficiary NAME]`,
  `community grant-show CODE`.
- `community grant-status CODE applied|approved|rejected|paid
  [--on DATE]` — approval/rejection is second-person; approval
  enforces that approved plus paid grants for the application year
  never exceed the annual amount.
- `community utilisation --year YYYY [--site SITE] [--fund CODE]` —
  committed, paid, pending and remaining per fund for the year.
- `grazing add CODE --parcel CODE --grazier NAME
  --livestock-type sheep|cattle|goats|horses|pigs|other
  --head-count N --starts-on DATE --ends-on DATE --rent AMOUNT` —
  grazing/habitat parcels only; starts as a draft.
- `grazing list [--parcel CODE] [--site SITE] [--status STATUS]
  [--livestock-type TYPE]`, `grazing show CODE` — stocking density
  and rent per head derived.
- `grazing status CODE draft|active|expired|terminated` —
  activation refuses overlap with an active agreement on the
  parcel; expiry only once the term has ended.
- `grazing summary [--site SITE] [--as-of DATE]` — active grazing
  pressure and rent by site.
## EV fleet, charging, V2G and depot energy

- `evcharger add CODE --site SITE --connector ccs|chademo|type2
  --max-power-kw KW [--bidirectional] [--installed-on DATE]` — starts
  commissioning. `evcharger list [--site SITE] [--status STATUS]
  [--connector TYPE]`, `evcharger show CODE`.
- `evcharger status CODE
  commissioning|available|faulted|maintenance|decommissioned` —
  available needs an installation date and no open faults;
  maintenance/decommissioning refuse live sessions or dispatches.
- `evcharger fault-add CODE --charger CODE --reported-on DATE
  --severity minor|major|critical --description TEXT` — the charger
  leaves service (faulted) and cannot start sessions.
  `evcharger fault-list [--charger CODE] [--site SITE]
  [--status STATUS] [--severity SEVERITY]`,
  `evcharger fault-show CODE`.
- `evcharger fault-status CODE open|in_repair|resolved [--on DATE]`
  — resolving the last open fault returns the charger to available;
  downtime is derived from reported/resolved dates.
- `evcharger fault-aging --as-of DATE [--site SITE]
  [--max-age-days N]` — open fault age; exits `1` while a critical
  fault is older than the allowance.
- `evcharger utilisation --from DATE --to DATE [--site SITE]` —
  busy seconds, utilisation, fault downtime and availability per
  charger over the inclusive window.
- `evvehicle add CODE --fleet NAME --battery-kwh KWH
  --max-charge-kw KW [--max-discharge-kw KW --v2g]
  [--odometer-km KM]` — discharge power exists exactly for
  v2g-capable vehicles. `evvehicle list [--fleet NAME]
  [--status STATUS]`, `evvehicle show CODE`.
- `evvehicle status CODE active|maintenance|retired` — maintenance
  and retirement refuse live sessions or dispatches.
- `evvehicle odometer CODE --odometer-km KM` — readings never run
  backwards and stop at retirement.
- `charge start CODE --charger CODE --vehicle CODE --starts-at TS
  --soc-start-percent PCT (--tariff CODE | --price-usd-per-kwh USD)
  [--export-price-usd-per-kwh USD]` — available charger, active
  vehicle, one live commitment each; an import tariff valid at the
  charger site is snapshotted as the price.
- `charge list [--charger CODE] [--vehicle CODE] [--site SITE]
  [--status STATUS]`, `charge show CODE`.
- `charge complete CODE --ends-at TS --delivered-kwh KWH
  [--exported-kwh KWH] --soc-end-percent PCT` — export needs a
  bidirectional charger and v2g vehicle; energy is capped by the
  weaker power rating, SoC movement must agree with net energy, and
  cost is exact milli-cents (delivered at charge price minus
  exported at export price). `charge interrupt CODE ...` records a
  partial session the same way.
- `charge cancel CODE [--at TS]` — active sessions only, no energy.
- `charge summary [--site SITE] [--charger CODE] [--vehicle CODE]
  [--from DATE] [--to DATE]` — counted sessions, energy and cost
  overall and per vehicle, charger and month.
- `charge ledger [--site SITE] [--charger CODE] [--vehicle CODE]
  [--from DATE] [--to DATE]` — chronological session ledger export
  with energy and money totals.
- `charge session-quality --from DATE --to DATE [--site SITE]
  [--max-failure-percent PCT] [--idle-allowance-minutes N]` —
  read-only session outcome quality for sessions starting in the
  inclusive window: attempts (completed + interrupted + cancelled;
  active sessions counted separately, never in a rate), success,
  interruption, cancellation and failure (interrupted + cancelled)
  rates in bp, delivered/exported/net energy with mean, median,
  min and max delivered Wh per counted session, mean/median
  plugged duration and mean power, zero/low-energy (<1 kWh gross)
  and short (<15 min) counted sessions, mean SoC gain and end SoC,
  and idle-after-charge per charger and per site (chargers/sites
  ranked worst failure rate first). There is no plug-out timestamp
  distinct from the session end, so idle-after-charge is an
  estimate: plugged seconds of a completed session beyond the time
  its net energy needed at the weaker of charger, connector and
  vehicle ratings — an upper bound on true idle dwell (taper counts
  towards it), with total/mean/max seconds, idle share of completed
  plugged time, and sessions idling beyond `--idle-allowance-minutes`
  (default 15). Exits `1` while the overall failure rate is
  strictly above `--max-failure-percent` (default 10); an unknown
  `--site`, a reversed window or an out-of-range threshold is an
  error, and an empty window reports null rates and exits `0`.
- `v2g add CODE --vehicle CODE --charger CODE --starts-at TS
  --ends-at TS --committed-kw KW --price-usd-per-kwh USD` —
  bidirectional pair, commitment within the weaker discharge rating,
  no overlapping live dispatch. `v2g list [--vehicle CODE]
  [--charger CODE] [--site SITE] [--status STATUS]`,
  `v2g show CODE`.
- `v2g dispatch CODE [--at TS]` — second-person approval; charger
  and vehicle are rechecked. `v2g complete CODE --delivered-kwh KWH`
  — delivered never exceeds the commitment; revenue is exact
  milli-cents. `v2g fail CODE`, `v2g cancel CODE`.
- `v2g report [--site SITE] [--charger CODE] [--vehicle CODE]
  [--from DATE] [--to DATE]` — committed vs delivered, fulfilment
  and revenue per vehicle/charger; exits `1` while any dispatch
  failed.
- `depot add CODE --site SITE --period-on DATE --solar-kwh KWH
  --grid-import-kwh KWH --grid-export-kwh KWH --fleet-kwh KWH` — one
  day per site; fleet consumption cannot exceed solar
  self-consumption plus grid import. Starts draft.
  `depot list [--site SITE] [--status STATUS]`, `depot show CODE`.
- `depot status CODE draft|confirmed|locked [--on DATE]` —
  confirmation is second-person.
- `depot report [--site SITE] [--from DATE] [--to DATE]` —
  self-sufficiency (solar share of supply) over confirmed/locked
  days, per site and month.

### EV charging network: hubs, connectors, tariffs, roaming, drivers

- `evhub add CODE --site SITE --name NAME --grid-connection-kw KW
  [--opened-on DATE]` — starts planned. `evhub list [--site SITE]
  [--status STATUS]`, `evhub show CODE` — assigned rating, live load
  and headroom included.
- `evhub status CODE planned|active|suspended|closed` — activation
  needs an opening date; suspension/closing refuse live sessions,
  closing also refuses assigned chargers.
- `evcharger add ... [--hub CODE]`, `evcharger assign-hub CODE
  [--hub CODE]` — assignment needs the same site and rating
  headroom under the hub connection; omit `--hub` to unassign.
  `evcharger list [--hub CODE]` filters by hub.
- `evconnector add CODE --charger CODE
  --type ccs|chademo|type2|type1|nacs --max-power-kw KW
  [--bidirectional]` — rating capped by the charger, bidirectional
  only on a bidirectional charger. Starts planned.
  `evconnector list [--charger CODE] [--site SITE] [--hub CODE]
  [--status STATUS] [--type TYPE]`, `evconnector show CODE`.
- `evconnector status CODE
  planned|available|faulted|maintenance|retired` — leaving service
  refuses a live session on the connector.
- `evtariff add CODE --site SITE --kind retail|fleet|roaming
  --price-usd-per-kwh USD [--export-price-usd-per-kwh USD]
  [--session-fee AMOUNT] --valid-from DATE [--valid-to DATE]` —
  starts draft. `evtariff list [--site SITE] [--kind KIND]
  [--status STATUS]`, `evtariff show CODE`.
- `evtariff status CODE draft|active|suspended|retired` — two
  active tariffs of one kind at one site may not overlap.
- `evtariff band-add CODE --tariff CODE --from-time HH:MM
  --to-time HH:MM --price-usd-per-kwh USD` — time-of-use band
  (UTC); active bands on one tariff may not overlap.
  `evtariff band-list [--tariff CODE] [--site SITE]
  [--status STATUS]`, `evtariff band-show CODE`,
  `evtariff band-status CODE active|retired`.
- `evloadcap add CODE --hub CODE --cap-kw KW --starts-at TS
  --ends-at TS --reason TEXT` — starts draft; a cap above the hub
  connection is refused. `evloadcap list [--hub CODE]
  [--site SITE] [--status STATUS]`, `evloadcap show CODE`.
- `evloadcap status CODE draft|active|cancelled [--at TS]` —
  activation is second-person approval.
- `charge start CODE ... [--connector CODE] [--ev-tariff CODE]
  [--reservation CODE]` — exactly one price source (`--tariff`,
  `--ev-tariff` or `--price-usd-per-kwh`); an EV tariff snapshots
  energy/export prices (band-resolved) and the session fee, which
  lands in the closing cost. A named connector must be available
  and inlet-matched and caps session energy; on a hub charger the
  committed live load may not breach the connection or an active
  load cap. A reservation checks in inside its booked window.
  `charge list [--connector CODE] [--hub CODE]` filters likewise.
- `evreservation add CODE --connector CODE --vehicle CODE
  --starts-at TS --ends-at TS [--driver CODE]` — overlapping live
  bookings on one connector or vehicle are refused.
  `evreservation list [--connector CODE] [--vehicle CODE]
  [--driver CODE] [--site SITE] [--status STATUS]`,
  `evreservation show CODE`.
- `evreservation status CODE
  reserved|checked_in|completed|cancelled|no_show [--at TS]` —
  check-in only inside the booked window.
- `roaming partner-add CODE --name NAME --country CC
  --commission-percent PCT --starts-on DATE [--ends-on DATE]` —
  starts draft. `roaming partner-list [--status STATUS]
  [--country CC]`, `roaming partner-show CODE`,
  `roaming partner-status CODE draft|active|suspended|terminated`
  — termination refuses unsettled usage.
- `roaming usage-add CODE --partner CODE --external-ref REF
  --starts-at TS --ends-at TS --energy-kwh KWH --amount AMOUNT
  [--vehicle CODE]` — commission snapshotted exact half-up; the
  external reference is unique per partner while live.
  `roaming usage-list [--partner CODE] [--vehicle CODE]
  [--status STATUS]`, `roaming usage-show CODE`.
- `roaming usage-status CODE recorded|verified|settled|void
  [--on DATE]` — verification is second-person.
- `roaming settlement-add CODE --partner CODE --period-start DATE
  --period-end DATE` — gathers verified unsettled usage starting in
  the period, snapshots gross/commission/net, moves records to
  settled. `roaming settlement-list [--partner CODE]
  [--status STATUS]`, `roaming settlement-show CODE`.
- `roaming settlement-status CODE draft|confirmed|paid|void
  [--on DATE]` — confirmation second-person and not before period
  end; voiding a draft returns its records to verified.
- `roaming report [--partner CODE] [--from DATE] [--to DATE]` —
  usage and settlement money per partner; exits `1` while any
  usage is unverified.
- `evhub report [--site SITE] [--hub CODE] [--from DATE]
  [--to DATE]` — counted energy, cost and live load per hub;
  exits `1` on faulted connectors.
- `evdriver add CODE --name NAME --licence-ref REF
  --licence-expires-on DATE --fleet NAME`.
  `evdriver list [--fleet NAME] [--status STATUS]`,
  `evdriver show CODE`,
  `evdriver status CODE active|suspended|retired` — leaving active
  refuses a live assignment.
- `evdriver assign CODE --driver CODE --vehicle CODE
  --starts-on DATE [--ends-on DATE]` — licence must cover the
  window; overlapping live assignments on either side are refused.
  `evdriver assignment-list [--driver CODE] [--vehicle CODE]
  [--status STATUS]`, `evdriver assignment-show CODE`,
  `evdriver assignment-status CODE assigned|completed|cancelled
  [--on DATE]`.
- `evdriver card-add CODE --driver CODE --token-ref REF
  --issued-on DATE [--expires-on DATE]` — token unique while live.
  `evdriver card-list [--driver CODE] [--status STATUS]`,
  `evdriver card-show CODE`,
  `evdriver card-status CODE active|suspended|revoked|expired`.
- `evdriver report [--fleet NAME] --as-of DATE [--within-days N]`
  — licence expiry and assignments; exits `1` on licence risk.
- `evvehicle add ... [--connector ccs|chademo|type2|type1|nacs]` —
  the vehicle inlet standard, matched against connectors.
  `evvehicle list [--connector TYPE]` filters by inlet.
- `evvehicle health-add CODE --vehicle CODE --measured-on DATE
  --capacity-kwh KWH [--cycles N]` — measured capacity may not
  exceed nameplate; cycles never run backwards.
  `evvehicle health-list [--vehicle CODE] [--status STATUS]`,
  `evvehicle health-show CODE`,
  `evvehicle health-status CODE recorded|verified|void [--on DATE]`
  — verification second-person.
- `evvehicle health-report [--fleet NAME] [--vehicle CODE]
  [--min-soh-percent PCT]` — latest verified state of health per
  vehicle; exits `1` below the floor (default 80%).

## Panel and turbine circularity and recycling

Mass is exact integer grams everywhere; `--*-kg` inputs parse
kilograms to grams exactly and fractional grams are refused.
Recovery rate counts verified reused/recycled mass over batch
input; landfill and energy recovery never count as recovered.

- `recycler add CODE --recycler NAME --facility NAME
  --permit-ref REF --scope panel|turbine|both --starts-on DATE
  --ends-on DATE --target-recovery-percent PCT
  [--gate-fee-per-tonne AMOUNT] [--hazardous-licensed]` — starts
  draft. `recycler list [--status STATUS] [--scope SCOPE]
  [--recycler NAME]`, `recycler show CODE`.
- `recycler status CODE draft|active|suspended|expired|terminated
  [--on DATE]` — first activation is second-person approval;
  termination is refused while batches are in transit, at the
  recycler or processing; expiry only once the term has ended.
- `recycler performance [--contract CODE]` — recovery against each
  contract's own target with gate fees and net value; exits `1`
  while a judged contract is below target.
- `eolbatch add CODE --site SITE [--asset ASSET]
  --source-kind panel|turbine_blade|turbine_nacelle|inverter|battery|mounting|other
  --origin end_of_life|repowering|damage|decommissioning
  --unit-count N --unit-mass-kg KG --retired-on DATE` — input mass
  is units times unit mass; the asset kind must match the source.
  `eolbatch list [--site SITE] [--contract CODE] [--status STATUS]
  [--source-kind KIND] [--origin ORIGIN]`, `eolbatch show CODE` —
  mass-balance, recovery-rate and open-obligation rollups included.
- `eolbatch assign CODE --contract CODE [--on DATE]` — active,
  in-term contract whose scope covers the source kind, and
  hazardous-licensed when the batch carries hazardous lots; only
  before dispatch.
- `eolbatch status CODE
  collected|stored|in_transit|at_recycler|processing|processed|quarantined|closed|cancelled
  [--on DATE]` — in_transit/at_recycler are reached only through
  custody transfers; closing is second-person and needs the mass
  balance accounted to within 2%, no unverified recovery and no
  open custody or hazardous lot.
- `eolbatch mass-balance [--site SITE] [--contract CODE]` —
  per-batch accounted share; exits `1` while a processed or closed
  batch is incomplete.
- `composition add CODE --batch CODE --material MATERIAL
  --expected-mass-kg KG` — one line per material; declared
  composition may not exceed batch input. `composition list
  [--batch CODE] [--site SITE] [--material MATERIAL]
  [--status STATUS]`, `composition show CODE`.
- `composition status CODE declared|verified [--on DATE]` —
  verification is second-person.
- `recovery add CODE --batch CODE --material
  glass|silicon|silver|copper|steel|blade_composite|aluminium|plastic|hazardous|residue|other
  --disposition reused|recycled|energy_recovery|landfill|hazardous_treatment
  --mass-kg KG --recovered-on DATE [--purity-percent PCT]
  [--price-per-tonne AMOUNT | --value AMOUNT]` — batch at the
  recycler or processing; recorded plus verified mass may not
  exceed batch input, nor the material's declared composition;
  hazardous material must go to hazardous treatment.
  `recovery list [--batch CODE] [--site SITE] [--contract CODE]
  [--material MATERIAL] [--disposition D] [--status STATUS]`,
  `recovery show CODE`.
- `recovery status CODE recorded|verified|rejected [--on DATE]` —
  both decisions are second-person; rejection frees the mass.
- `recovery rate [--site SITE] [--contract CODE]
  [--source-kind KIND] [--target-percent PCT]` — recovery and
  diversion by site, source kind, material and disposition; exits
  `1` while judged (processing onward) batches sit below target
  (85% by default).
- `custody add CODE --batch CODE [--contract CODE]
  --from-party NAME --to-party NAME --dispatched-mass-kg KG
  [--vehicle-ref REF] [--seal-ref REF]` — one open transfer per
  batch, dispatched mass no more than batch input.
  `custody list [--batch CODE] [--site SITE] [--contract CODE]
  [--status STATUS]`, `custody show CODE`.
- `custody status CODE prepared|dispatched|received|rejected|cancelled
  [--on DATE] [--received-mass-kg KG] [--accept-discrepancy]` —
  dispatch and receipt move the batch in the same transaction;
  receipt is second-person, needs the received mass, and refuses a
  discrepancy beyond 2% unless explicitly accepted; rejection
  quarantines the batch.
- `custody aging --as-of DATE [--max-days N] [--site SITE]` — open
  transfers by age; exits `1` past the allowance (30 days default).
- `hazlot add CODE --batch CODE --hazard-class
  lead|cadmium|selenium|oil|resin_dust|battery_electrolyte|other
  --mass-kg KG --containment
  sealed_container|drum|ibc|bunded_area|other
  --storage-location NAME --identified-on DATE` — cumulative lot
  mass may not exceed batch input. `hazlot list [--batch CODE]
  [--site SITE] [--hazard-class CLASS] [--status STATUS]`,
  `hazlot show CODE`.
- `hazlot status CODE
  identified|contained|in_transit|treated|disposed|quarantined
  [--on DATE] [--disposal-ref REF]` — transit needs a
  hazardous-licensed contract; treatment/disposal are
  second-person and disposal needs a certificate reference.
- `hazlot summary --as-of DATE [--max-storage-days N]
  [--site SITE]` — open lots by class; exits `1` on storage past
  the allowance (180 days default).
- `recyclecert add CODE --batch CODE --issuer NAME
  --issued-on DATE` — processed or closed batch, complete mass
  balance, no unverified recovery, one live certificate per batch;
  masses and rates are frozen from verified recovery at issuance.
  `recyclecert list [--batch CODE] [--site SITE]
  [--contract CODE] [--status STATUS]`, `recyclecert show CODE`.
- `recyclecert status CODE issued|verified|revoked [--on DATE]
  [--reason TEXT]` — verification and revocation are
  second-person; revocation needs a reason.
- `recyclecert summary [--site SITE] [--from DATE] [--to DATE]` —
  fleet circularity: batches, units, mass, recovery, diversion,
  value, open custody/hazardous obligations and certificates.
## Noise and shadow-flicker compliance

Sound levels and bearings are exact tenths (dB(A), degrees); a second
decimal is refused, never rounded. Noise periods derive from the
reading instant (UTC): day 07:00-19:00, evening 19:00-23:00, night
23:00-07:00.

- `receptor add CODE --site SITE --turbine ASSET --kind
  dwelling|school|hospital|office|other --name NAME --distance-m N
  --bearing-deg DEG [--households N]` — the turbine must be a wind
  turbine at the site. `receptor list [--site SITE] [--turbine ASSET]
  [--status STATUS] [--kind KIND]` (nearest first),
  `receptor show CODE`.
- `receptor status CODE active|unoccupied|retired` — retirement
  refuses open exceedances, open complaints or an active flicker
  calendar.
- `receptor compliance [--site SITE] [--receptor CODE] [--as-of DATE]
  [--year YYYY]` — per-receptor exceedances, flicker budget use,
  complaints and mitigations; exits `1` while any receptor is
  non-compliant.
- `noise limit-add CODE --receptor CODE --period day|evening|night
  --limit-dba DB --effective-from DATE [--effective-to DATE]
  [--background-dba DB] [--tonal-penalty-dba DB]` — starts draft;
  background may not exceed the limit. `noise limit-list
  [--receptor CODE] [--site SITE] [--status STATUS] [--period P]`,
  `noise limit-show CODE`.
- `noise limit-status CODE draft|active|superseded|expired
  [--on DATE]` — activation is second-person and refuses overlap
  with another active limit for the receptor and period; expiry
  needs the effective end to have passed.
- `noise reading-add CODE --receptor CODE --measured-at TIMESTAMP
  [--measured-dba DB] [--modelled-dba DB] [--wind-speed-ms MS]
  [--wind-bearing-deg DEG]` — at least one level; the active limit
  covering the period and day is snapshotted with its tonal penalty,
  and the assessed level (measured beats modelled, plus penalty)
  opens an exceedance when it beats the limit. No active limit, or a
  duplicate instant, is refused. `noise reading-list
  [--receptor CODE] [--site SITE] [--status STATUS] [--period P]
  [--exceedance-status S]`, `noise reading-show CODE`.
- `noise reading-status CODE recorded|validated|invalidated
  [--on DATE]` — second-person; an exceedance already in progress
  cannot be invalidated away.
- `noise exceedance CODE acknowledge|mitigate|close|waive [--on DATE]`
  — the reading must be validated; mitigation needs a completed
  mitigation action linked to the reading, closing is second-person
  to the mitigator, waiving second-person to the recorder.
- `noise summary [--site SITE] [--receptor CODE] [--period P]
  [--from DATE] [--to DATE]` — validated exceedance rate, worst and
  mean margin, and mean measured-minus-modelled bias overall, per
  period and per site; exits `1` while an exceedance is open.
- `noise exceedances [--site SITE] [--receptor CODE]
  [--exceedance-status S] [--from DATE] [--to DATE]` — chronological
  exceedance register; exits `1` while any is open.
- `flicker calendar-add CODE --receptor CODE --year YYYY
  --annual-budget-minutes N --daily-cap-minutes N` — starts draft.
  `flicker calendar-list [--receptor CODE] [--site SITE]
  [--status STATUS]`, `flicker calendar-show CODE`.
- `flicker calendar-status CODE draft|active|superseded|closed
  [--on DATE]` — activation is second-person, one active calendar
  per receptor and year, and only once effective minutes fit the
  annual budget and every day fits the daily cap.
- `flicker event-add CODE --calendar CODE --turbine ASSET
  --starts-at TIMESTAMP --ends-at TIMESTAMP` — whole minutes, at
  most 720, inside the calendar year, never overlapping another
  event at the receptor. `flicker event-list [--calendar CODE]
  [--receptor CODE] [--site SITE] [--turbine ASSET]
  [--status STATUS]`, `flicker event-show CODE`.
- `flicker event-status CODE predicted|confirmed|occurred|cancelled
  [--actual-minutes N]` — occurred needs actual minutes and a
  second-person sign-off; cancelling refuses live curtailments.
- `flicker curtail-add CODE --event CODE --starts-at TIMESTAMP
  --ends-at TIMESTAMP [--turbine ASSET]` — the window must overlap
  the event and stop the event's own turbine.
  `flicker curtail-list [--event CODE] [--calendar CODE]
  [--receptor CODE] [--site SITE] [--turbine ASSET]
  [--status STATUS]`, `flicker curtail-show CODE`.
- `flicker curtail-status CODE scheduled|approved|executed|cancelled
  [--on DATE]` — approval is second-person and refuses overlap with
  another approved curtailment on the event; only approved/executed
  curtailments reduce effective minutes.
- `flicker budget [--site SITE] [--receptor CODE] [--year YYYY]
  [--status STATUS]` — budget consumption per calendar; exits `1`
  over budget or daily cap.
- `complaint add CODE --receptor CODE --received-on DATE
  --complainant NAME --channel phone|email|letter|portal|in_person
  --category noise|flicker|both|other --severity minor|major|critical
  --description TEXT` — acknowledgement due in 2 days, resolution in
  7/14/30 days by severity, fixed at intake. `complaint list
  [--receptor CODE] [--site SITE] [--status STATUS]
  [--category C] [--severity S]`, `complaint show CODE`.
- `complaint status CODE
  received|acknowledged|investigating|resolved|closed|rejected
  [--on DATE] [--findings TEXT]` — resolution and rejection need
  findings; resolution is second-person to the investigator, closure
  second-person to the resolver and refuses open mitigations.
- `complaint sla --as-of DATE [--site SITE] [--receptor CODE]` —
  open complaints against their deadlines; exits `1` while any is
  overdue.
- `mitigation add CODE --receptor CODE --action-type
  noise_curtailment|night_shutdown|barrier|insulation|maintenance|
  vegetation|flicker_curtailment|other --description TEXT
  --planned-on DATE --due-on DATE [--complaint CODE]
  [--reading CODE] [--cost USD]` — linked complaint/reading must be
  at the same receptor. `mitigation list [--receptor CODE]
  [--site SITE] [--complaint CODE] [--reading CODE]
  [--status STATUS] [--action-type T]`, `mitigation show CODE`.
- `mitigation status CODE
  planned|in_progress|completed|verified|cancelled [--on DATE]` —
  verification is second-person to whoever completed the work.
## Black-start, islanding and resilience

- `blackstart add CODE --site SITE --asset ASSET
  --source-kind battery|grid_forming_inverter|diesel_genset|gas_turbine|hydro_turbine|other
  --cranking-kw KW --cranking-kwh KWH --start-seconds N
  --fuel-kind none|diesel|gas|hydrogen|battery_charge
  [--min-reserve-percent PCT]` — one unit per asset; cranking power
  and energy may not exceed the asset rating/capacity, and the fuel
  kind must match the source kind. Starts registered.
  `blackstart list [--site SITE] [--asset ASSET] [--status STATUS]
  [--source-kind KIND] [--fuel-kind KIND]`, `blackstart show CODE` —
  path/check rollups, sustained cranking minutes and rating share
  included.
- `blackstart status CODE
  registered|available|unavailable|maintenance|retired` — available
  requires an approved cranking path; retiring is refused while an
  approved path or open restoration step references the unit.
- `blackstart report --as-of DATE [--site SITE] [--within-days N]` —
  latest verified readiness check per unit; exits `1` while any
  available unit is stale, failing or unchecked.
- `crankpath add CODE --unit UNIT
  --path-kind aux_supply|station_service|feeder_energisation|transformer_energisation|other
  --voltage-kv KV --max-load-kw KW [--losses-percent PCT]
  [--switching-steps N] [--target-asset ASSET]` — starts draft;
  delivered power after losses is derived. `crankpath list
  [--unit UNIT] [--site SITE] [--status STATUS] [--path-kind KIND]`,
  `crankpath show CODE`.
- `crankpath status CODE draft|approved|suspended|retired [--on DATE]`
  — approval is second-person and refused while the path cannot
  carry the unit's full cranking power after losses.
- `islandzone add CODE --site SITE --name NAME
  --zone-kind microgrid|campus|industrial|community|other
  --voltage-kv KV [--frequency-hz HZ] --max-load-kw KW
  [--min-generation-kw KW]` — starts planned. `islandzone list
  [--site SITE] [--status STATUS] [--zone-kind KIND]`,
  `islandzone show CODE` — tier demand, headroom and cranking cover
  included.
- `islandzone status CODE
  planned|islandable|islanded|grid_connected|retired` — islandable
  requires active tier-1 load covered by available cranking power;
  islanded requires an open islanding event; retired is refused
  while islanded or referenced by an approved sequence.
- `islandzone balance [--site SITE] [--status STATUS]` — tier demand
  against available cranking power per zone; exits `1` while an
  islandable zone cannot cover tier 1.
- `critload add CODE --zone ZONE --tier 1|2|3 --load-name NAME
  --demand-kw KW --shed-priority N` — shed priority is unique in the
  zone (tier 1 last, 900-999; tier 3 first, 1-499) and active demand
  may never exceed the zone ceiling. `critload list [--zone ZONE]
  [--site SITE] [--status STATUS]`, `critload show CODE`.
- `critload status CODE active|suspended|retired` — tier-1 load
  cannot be suspended; reactivation rechecks the zone ceiling.
- `sequence add CODE --site SITE [--zone ZONE] --name NAME
  --trigger-kind total_blackout|partial_blackout|islanding|planned_test|other
  --target-minutes N` — starts draft. `sequence list [--site SITE]
  [--zone ZONE] [--status STATUS] [--trigger-kind KIND]`,
  `sequence show CODE` — step counts, estimate and critical path
  included.
- `sequence status CODE
  draft|approved|active|completed|aborted|superseded [--on DATE]
  [--at TIMESTAMP]` — approval is second-person and gated on
  contiguous steps, a unit start before load pickup, and the
  estimate fitting the target; completion requires every step
  settled.
- `sequence plan CODE` — ordered steps, critical path and referenced
  plant state; exits `1` while over target or non-contiguous.
- `seqstep add CODE --sequence SEQUENCE --order N
  --action-kind start_unit|energise_feeder|pickup_load|synchronise|switching|verify|other
  --estimated-minutes N [--unit UNIT] [--zone ZONE] [--load-tier 1|2|3]
  [--depends-on N]` — draft sequences only; order is unique in the
  sequence. `seqstep list [--sequence SEQUENCE] [--unit UNIT]
  [--zone ZONE] [--status STATUS] [--action-kind KIND]`,
  `seqstep show CODE`.
- `seqstep status CODE pending|in_progress|done|skipped|failed
  [--at TIMESTAMP]` — steps execute only in an active sequence, in
  order, with dependencies done; unit starts and tier-1 pickups
  cannot be skipped; failed steps retry via pending.
- `drill add CODE --site SITE [--zone ZONE] [--sequence SEQUENCE]
  --drill-kind black_start|islanding|load_shed|restoration|tabletop
  --scheduled-on DATE` — islanding/load-shed drills name a zone,
  restoration drills a sequence. `drill list [--site SITE]
  [--zone ZONE] [--sequence SEQUENCE] [--status STATUS]
  [--drill-kind KIND] [--result RESULT]`, `drill show CODE`.
- `drill status CODE scheduled|conducted|signed_off|cancelled
  [--on DATE] [--result pass|fail|partial] [--duration-minutes N]` —
  conducting records result and duration; sign-off is second-person
  (neither creator nor conductor) and a failed/partial drill needs a
  remediation first.
- `drill summary --as-of DATE [--site SITE] [--from DATE] [--to DATE]`
  — pass rate by kind, unremediated failures and overdue
  remediations; exits `1` while either needs attention.
- `remediation add CODE --drill DRILL --title TITLE --owner OWNER
  --due-on DATE [--severity minor|major|critical]` — only against a
  conducted fail/partial drill. `remediation list [--drill DRILL]
  [--site SITE] [--status STATUS] [--severity SEVERITY]`,
  `remediation show CODE`.
- `remediation status CODE open|in_progress|completed|waived
  [--on DATE]` — closing is second-person; critical actions cannot
  be waived.
- `readiness add CODE --unit UNIT --checked-on DATE --checker NAME
  --stored-kwh KWH [--fuel-percent PCT] [--charge-percent PCT]
  [--runtime-minutes N]` — the level reported must match the unit's
  fuel kind; pass/fail against reserve and cranking energy is
  derived. `readiness list [--unit UNIT] [--site SITE]
  [--status STATUS]`, `readiness show CODE`.
- `readiness status CODE recorded|verified|void [--on DATE]` —
  verification is second-person and only verified checks count as
  evidence; voiding clears the verification stamps.
- `islandevent add CODE --zone ZONE
  --cause grid_fault|planned|drill|storm|other --started-at TIMESTAMP
  --peak-load-kw KW [--load-shed-kw KW] [--tiers-shed 0|2|3]` —
  islands the zone in the same transaction; shed watts must match
  the tier order (tier 3 first, tier 1 never) and cover any peak
  above the zone ceiling. `islandevent list [--zone ZONE]
  [--site SITE] [--status STATUS] [--cause CAUSE]`,
  `islandevent show CODE`.
- `islandevent status CODE islanded|resynchronised|failed
  [--at TIMESTAMP] [--served-kwh KWH] [--unserved-kwh KWH]
  [--load-shed-kw KW] [--tiers-shed 0|2|3]` — closing returns the
  zone to grid-connected and balances served/unserved energy.
- `islandevent ledger [--site SITE] [--zone ZONE] [--from DATE]
  [--to DATE]` — islanding history with served share and shed
  totals; exits `1` while open or failed events exist.
- `resilience coverage --as-of DATE [--within-days N]` — per site,
  whether an available unit, an approved sequence and a recent
  passed drill all exist; exits `1` while any site is uncovered.

## Demand flexibility and aggregation

- `flexportfolio add CODE --site SITE --name NAME --aggregator NAME
  [--region TEXT] [--baseline-method rolling_average|x_of_y|meter_before_after]
  [--baseline-days N] [--baseline-x-days N]
  [--adjustment-cap-percent PCT] [--min-notice-minutes N]
  [--max-event-minutes N]` — a portfolio declares its baseline
  methodology up front; `x_of_y` requires X, other methods refuse
  it. `flexportfolio list [--site SITE] [--status STATUS]
  [--baseline-method METHOD] [--aggregator NAME]`,
  `flexportfolio show CODE` — capacity rollups count active loads
  only, by direction.
- `flexportfolio status CODE draft|active|suspended|retired` —
  activation needs active load capacity; suspending or retiring is
  refused while an event is dispatched, retiring also while a
  contract is live.
- `flexportfolio report CODE [--from DATE] [--to DATE]` — capacity
  by kind/direction, event performance, availability, utilisation,
  penalties and net settlement; exits `1` while a confirmed
  settlement underperformed its contract threshold.
- `flexload add CODE --portfolio PORTFOLIO --load-name NAME
  --load-kind KIND --direction reduce|increase|shift
  --enrolled-kw KW --baseline-kw KW --enrolled-on DATE
  [--customer-ref REF] [--ramp-minutes N] [--max-duration-minutes N]
  [--recovery-minutes N] [--window-start-minute N]
  [--window-end-minute N]` — a reduce/shift load cannot enrol more
  than its baseline demand; the availability window is minutes of
  day and overnight windows are refused. `flexload list
  [--portfolio PORTFOLIO] [--site SITE] [--status STATUS]
  [--direction DIRECTION] [--load-kind KIND]`, `flexload show CODE`.
- `flexload status CODE enrolled|active|suspended|withdrawn` — a
  load under live dispatch cannot suspend or withdraw.
- `flexcontract add CODE --portfolio PORTFOLIO --counterparty NAME
  --market capacity|balancing|wholesale|distribution|ancillary
  --starts-on DATE --ends-on DATE --committed-kw KW
  --availability-usd-per-kw-hour PRICE --utilisation-usd-per-kwh PRICE
  [--penalty-percent PCT] [--threshold-percent PCT]
  [--penalty-cap-usd USD]` — prices are exact micro-cents.
  `flexcontract list [--portfolio PORTFOLIO] [--site SITE]
  [--status STATUS] [--market MARKET] [--counterparty NAME]`,
  `flexcontract show CODE`.
- `flexcontract status CODE draft|active|suspended|expired|terminated
  [--on DATE]` — activation is second-person, needs an active
  portfolio, committed watts within active capacity, and no
  overlapping live contract for the same portfolio and market;
  open events block suspend/expire/terminate.
- `flexsample add CODE --load LOAD --sample-on DATE --avg-kw KW
  [--excluded --exclusion-reason TEXT]` — one sample per load per
  day; exclusion needs a reason. `flexsample list [--load LOAD]
  [--portfolio PORTFOLIO] [--excluded yes|no]`, `flexsample show CODE`.
- `flexevent add CODE --contract CONTRACT
  --direction reduce|increase|shift --starts-at TIMESTAMP
  --ends-at TIMESTAMP --target-kw KW` — target within commitment
  and active direction capacity, window inside contract dates and
  the portfolio duration cap, no overlap with a live event for the
  portfolio. `flexevent list [--contract CONTRACT]
  [--portfolio PORTFOLIO] [--site SITE] [--status STATUS]
  [--direction DIRECTION]`, `flexevent show CODE`.
- `flexevent status CODE
  scheduled|dispatched|completed|measured|cancelled [--at TIMESTAMP]`
  — dispatch needs `--at` at least the portfolio notice before the
  start and allocates greedily by ramp over eligible loads
  (window, duration, ramp, recovery), rolling back whole if
  eligible capacity is short; completion cannot precede the end;
  measured needs every non-opted-out dispatch measured; cancelling
  a dispatched event fails its live dispatches. Settling is only
  by confirming the settlement.
- `flexevent baseline CODE [--adjustment-percent PCT]` — freezes
  per-load baselines by the declared methodology (rolling mean, or
  the X highest of Y sample days); insufficient samples and
  adjustments beyond the cap are refused, never clamped or
  averaged around. Meter-before/after baselines are recorded at
  measurement instead.
- `flexdispatch list [--event EVENT] [--load LOAD] [--status STATUS]`,
  `flexdispatch show CODE`.
- `flexdispatch status CODE acknowledged|opted_out|failed
  [--at TIMESTAMP]` — acknowledgement needs `--at` no later than
  the event start, while the event is dispatched.
- `flexbaseline list [--event EVENT] [--load LOAD]`,
  `flexbaseline show CODE` — frozen baselines, read-only.
- `flexmeasure add CODE --event EVENT --load LOAD --actual-kw KW
  [--before-kw KW --after-kw KW]` — only an acknowledged dispatch
  on a completed event, against its frozen baseline; delivery is
  direction-aware and may be negative. `flexmeasure list
  [--event EVENT] [--load LOAD]`, `flexmeasure show CODE`.
- `flexsettle add CODE --event EVENT` — drafts the settlement for a
  measured event: availability on committed kW-hours, utilisation
  on delivered energy capped at the instruction, and a shortfall
  penalty below the contract threshold. `flexsettle list
  [--event EVENT] [--contract CONTRACT] [--portfolio PORTFOLIO]
  [--status STATUS]`, `flexsettle show CODE`.
- `flexsettle status CODE confirmed|paid|void [--on DATE]
  [--reason TEXT]` — confirmation is second-person (neither the
  settlement creator nor the event dispatcher) and settles the
  event; voiding needs a reason and reopens a confirmed event to
  measured; paid is final.
- `flexreport summary [--site SITE] [--from DATE] [--to DATE]` —
  per-portfolio capacity, performance and settlement totals; exits
  `1` while any confirmed settlement underperformed.
## Long-duration energy storage

- `ldes add CODE --site SITE --name NAME
  --kind thermal|compressed_air|gravity|liquid_air|pumped_hydro|other
  --medium molten_salt|steam|rock|compressed_air|liquid_air|water|raised_mass|other
  --charge-kw KW --discharge-kw KW --nameplate-kwh KWH
  [--current-kwh KWH] [--stored-kwh KWH] [--min-soc-percent PCT]
  [--max-soc-percent PCT] --charge-efficiency-percent PCT
  --discharge-efficiency-percent PCT [--commissioned-on DATE]` —
  medium must fit the plant kind; stored energy starts inside the
  usable SoC band, never clamped. Starts planned.
  `ldes list [--site SITE] [--status STATUS] [--kind KIND]
  [--medium MEDIUM]`, `ldes show CODE` — SoC, degradation,
  round-trip efficiency, duration and contract cover included.
- `ldes status CODE
  planned|commissioning|operating|maintenance|suspended|retired
  [--commissioned-on DATE]` — operating needs a commissioned date;
  leaving service is refused mid-cycle, retiring with live
  contracts or dispatches.
- `ldes report [--site SITE] [--status STATUS] [--kind KIND]` —
  fleet inventory, degradation and augmentation pipeline; exits
  `1` while an operating unit is heavily degraded or near its
  minimum SoC.
- `ldescycle add CODE --unit UNIT --direction charge|discharge
  --starts-at TS --ends-at TS --power-kw KW
  [--soc-before-percent PCT]` — power within the direction rating,
  whole watt-hours, SoC continuous with the previous cycle, no
  overlapping live cycle. `ldescycle list [--unit UNIT]
  [--site SITE] [--status STATUS] [--direction DIR]`,
  `ldescycle show CODE`.
- `ldescycle status CODE scheduled|active|completed|cancelled|failed
  [--realised-kwh KWH] [--note TEXT]` — completion applies the
  direction efficiency and moves unit inventory in the same
  transaction, refusing any result outside the SoC band; failure
  needs a note.
- `ldescycle report [--unit UNIT] [--from DATE] [--to DATE]` —
  realised round-trip efficiency, losses and equivalent cycles;
  exits `1` below the efficiency floor.
- `ldesdispatch add CODE --unit UNIT --direction charge|discharge
  --starts-at TS --ends-at TS --power-kw KW
  [--price-usd-per-kwh USD] [--contract CONTRACT]` — against a
  contract, power, energy and window stay inside its terms.
  `ldesdispatch list [--unit UNIT] [--site SITE]
  [--contract CONTRACT] [--status STATUS] [--direction DIR]`,
  `ldesdispatch show CODE`.
- `ldesdispatch status CODE
  scheduled|dispatched|completed|cancelled|failed
  [--realised-kwh KWH] [--cycle CYCLE] [--deviation-note TEXT]` —
  dispatching is second-person; completion settles exact
  milli-cents, a variance beyond 5% needs a deviation note, and a
  linked cycle must agree on realised energy.
- `ldesdispatch report [--unit UNIT] [--site SITE] [--from DATE]
  [--to DATE]` — scheduled versus realised, fulfilment and
  settlement; exits `1` on failures or under-delivery.
- `ldescontract add CODE --unit UNIT --counterparty NAME
  --power-kw KW --capacity-kwh KWH --starts-on DATE --ends-on DATE
  [--monthly-fee USD] [--availability-percent PCT]` — starts draft.
  `ldescontract list [--unit UNIT] [--site SITE] [--status STATUS]`,
  `ldescontract show CODE`.
- `ldescontract status CODE
  draft|active|suspended|expired|terminated [--on DATE]` —
  activation is second-person and never overcommits the unit's
  discharge rating or current capacity.
- `ldescontract report --as-of DATE [--within-days N] [--site SITE]`
  — contract cover per unit and near-term expiries; exits `1`
  while contracts expire inside the window.
- `ldesaugment add CODE --unit UNIT
  --kind augmentation|refurbishment|capacity_test|degradation_assessment
  --scheduled-on DATE [--cost USD]` — one open work per unit.
  `ldesaugment list [--unit UNIT] [--site SITE] [--status STATUS]
  [--kind KIND]`, `ldesaugment show CODE`.
- `ldesaugment status CODE
  planned|approved|in_progress|completed|cancelled [--on DATE]
  [--capacity-after-kwh KWH]` — approval is second-person, work
  starts out of service (capacity tests excepted), completion by
  someone other than the approver rewrites current capacity.
- `ldesreading add CODE --unit UNIT --read-at TS --measured-kwh KWH`
  — measured against book inventory; a variance beyond 2% of
  capacity needs a note. `ldesreading list [--unit UNIT]
  [--site SITE] [--status STATUS]`, `ldesreading show CODE`.
- `ldesreading status CODE recorded|verified|void` — verification
  is second-person and reconciles book inventory to the
  measurement, refusing mid-cycle or backwards reconciliation.
## Agrivoltaics and dual land use

- `dualplot add CODE --parcel CODE --kind crop|livestock|mixed
  --area-ha HA --array-coverage-percent PCT --panel-height-m M
  --min-light-percent PCT --target-moisture-percent PCT
  --min-yield-ratio-percent PCT --landowner NAME
  --revenue-share-percent PCT [--asset CODE]` — area is exact
  milli-hectares and may not exceed the parcel; a crop plot must
  promise light, a livestock plot carries no yield promise; the
  asset, when named, must be a solar array at the parcel's site.
  Starts as a draft.
- `dualplot list [--parcel CODE] [--site SITE] [--status STATUS]
  [--kind KIND]`, `dualplot show CODE` — live cycles, rotations,
  light schedules and landowner due/settled/outstanding included.
- `dualplot status CODE draft|active|suspended|retired` — activation
  keeps active plots inside the parcel area; retiring is refused
  while cycles, rotations or revenue shares are still open.
- `dualplot compliance --as-of DATE [--site SITE] [--plot CODE]` —
  each active plot judged against its own promises (active light
  schedule at or above the minimum light, latest verified soil
  moisture at or above target, latest harvest at or above the
  minimum yield ratio, no confirmed-but-unsettled revenue); exits
  `1` while any violation stands.
- `cropcycle add CODE --plot CODE --crop NAME --season-year YYYY
  --sown-on DATE --expected-harvest-on DATE
  --reference-yield-t-ha T` — active crop/mixed plots only; live
  cycles on one plot may not overlap; starts planned.
- `cropcycle list [--plot CODE] [--site SITE] [--status STATUS]
  [--crop NAME]`, `cropcycle show CODE` — yield ratio and variance
  against the reference, and total harvest, derived in bp and
  milli-tonnes.
- `cropcycle status CODE
  planned|sown|growing|harvested|failed|cancelled [--on DATE]
  [--actual-yield-t-ha T]` — harvest is second-person, needs the
  actual yield, and defaults `--on` to the expected harvest date.
- `cropcycle yield-report [--site SITE] [--plot CODE]
  [--season-year YYYY]` — harvested yield versus reference by plot
  and crop; exits `1` while any harvest is below its plot promise.
- `lightsched add CODE --plot CODE --starts-on DATE --ends-on DATE
  --tracker-mode fixed|single_axis|dual_axis|stow
  --shade-percent PCT --light-share-percent PCT` — light share plus
  shade may not exceed 100%; starts as a draft.
- `lightsched list [--plot CODE] [--site SITE] [--status STATUS]
  [--tracker-mode MODE]`, `lightsched show CODE`.
- `lightsched status CODE draft|active|superseded|cancelled
  [--on DATE]` — activation is second-person approval, must honour
  the plot's minimum-light promise, and may not overlap another
  active schedule on the plot.
- `soilrec add CODE --plot CODE --recorded-on DATE
  --moisture-percent PCT --irrigation-mm MM --rainfall-mm MM
  --soil-temp-c C --method probe|manual|satellite` — one live record
  per plot/date/method; starts recorded.
- `soilrec list [--plot CODE] [--site SITE] [--status STATUS]
  [--method METHOD]`, `soilrec show CODE` — margin against the
  plot moisture target included.
- `soilrec status CODE recorded|verified|void [--on DATE]` —
  verification is second-person; verified records are terminal.
- `soilrec water-report [--site SITE] [--plot CODE] [--from DATE]
  [--to DATE]` — verified moisture and irrigation/rainfall totals
  per plot; exits `1` while any verified record is below target.
- `grazerot add CODE --plot CODE --paddock NAME
  --livestock-type sheep|cattle|goats|horses|pigs|other
  --head-count N --starts-on DATE --ends-on DATE` — livestock/mixed
  plots only, under a per-type stocking-density cap; live rotations
  on one plot may not overlap; starts planned.
- `grazerot list [--plot CODE] [--site SITE] [--status STATUS]
  [--livestock-type TYPE]`, `grazerot show CODE` — stocking density,
  cap and head-days derived.
- `grazerot status CODE planned|active|completed|cancelled
  [--on DATE]` — completion defaults `--on` to the rotation end.
- `revshare add CODE --plot CODE --period-start DATE
  --period-end DATE --gross-revenue AMOUNT --crop-revenue AMOUNT` —
  exact cents; the landowner share is snapshotted from the plot and
  the due amount derived half-up; periods on one plot may not
  overlap; starts as a draft.
- `revshare list [--plot CODE] [--site SITE] [--status STATUS]
  [--landowner NAME]`, `revshare show CODE`.
- `revshare status CODE draft|confirmed|settled|void [--on DATE]` —
  confirmation is second-person after the period ends; settlement
  needs a third hand (neither creator nor confirmer).
- `revshare ledger [--site SITE] [--plot CODE] [--status STATUS]` —
  chronological ledger with draft/confirmed/settled totals; exits
  `1` while confirmed money is outstanding.

## Offshore marine operations

- `vessel add CODE --site SITE --name NAME
  --kind ctv|sov|jackup|guard|supply --operator NAME
  --pob-capacity N --max-wave-m M --max-wind-ms MS
  --fuel-capacity-l L [--deck-area-m2 M2] [--crane-capacity-kg KG]
  [--min-visibility-km KM]` — POB capacity and sea-state limits are
  exact integers (milli-metres, tenths of m/s); a CTV carries at
  most 60 persons, an SOV at least 12, jackup/supply need a crane.
  Starts as a draft.
- `vessel list [--site SITE] [--status STATUS] [--kind KIND]
  [--operator NAME]`, `vessel show CODE` — derived POB, live
  charters/transfers/port calls, open incidents and settled hire
  included.
- `vessel status CODE draft|active|maintenance|suspended|retired`
  — standing down is refused with persons aboard; retiring is
  refused while charters, transfers or incidents are still open.
- `charter add CODE --vessel CODE --charterer NAME
  --kind time|voyage|bareboat --starts-on DATE --ends-on DATE
  --day-rate AMOUNT [--offhire-rate AMOUNT]` — exact cents; the
  off-hire rate may not exceed the day rate; starts as a draft.
- `charter list [--vessel CODE] [--site SITE] [--status STATUS]
  [--kind KIND] [--charterer NAME]`, `charter show CODE` — term
  days, gross hire and derived amount due included.
- `charter status CODE
  draft|active|suspended|completed|settled|terminated [--on DATE]
  [--offhire-days N]` — activation is second-person, needs an
  active vessel and never overlaps a live charter on it;
  completion records off-hire days inside the term; settlement
  needs a third hand (neither creator nor approver) and freezes
  billable days at the day rate plus off-hire at its rate.
- `charter ledger [--site SITE] [--vessel CODE] [--status STATUS]`
  — chronological ledger with settled and completed-unsettled
  totals; exits `1` while completed hire is unsettled.
- `wxwindow add CODE --site SITE [--vessel CODE] --starts-at TS
  --ends-at TS --forecast-wave-m M --forecast-wind-ms MS
  --forecast-visibility-km KM [--limit-wave-m M]
  [--limit-wind-ms MS] [--limit-visibility-km KM]` — limits are
  snapshotted from the vessel and may be tightened, never relaxed;
  a vessel-less site window needs explicit limits; at most 7 days.
- `wxwindow list [--site SITE] [--vessel CODE] [--status STATUS]`,
  `wxwindow show CODE` — forecast margins and breaches derived.
- `wxwindow status CODE proposed|go|no_go|cancelled [--on DATE]
  [--reason TEXT]` — the go/no-go decision is second-person and
  before the window starts; a go is refused on any limit breach or
  overlapping go window for the vessel; a no-go needs `--reason`.
- `wxwindow report --as-of DATE [--site SITE] [--vessel CODE]` —
  go/no-go counts, go rate and mean wave margin; exits `1` while a
  proposed window's start has passed undecided.
- `marinetransfer add CODE --vessel CODE --person NAME
  --role technician|supervisor|medic|visitor|crew
  --direction embark|disembark
  --method boat_landing|gangway|helicopter|crane
  --scheduled-at TS [--asset CODE] [--window CODE]` — method must
  suit the vessel kind, the asset must be a wind turbine at the
  vessel's site, and a named window must be confirmed `go` and
  cover the scheduled time; nobody embarks twice, disembarks from
  ashore, or holds two live transfers.
- `marinetransfer list [--vessel CODE] [--site SITE]
  [--asset CODE] [--status STATUS] [--direction DIR]
  [--person NAME]`, `marinetransfer show CODE` — vessel POB and
  the person's on-board state derived from completed transfers.
- `marinetransfer status CODE
  planned|boarded|completed|cancelled|aborted [--at TS]` —
  boarding and completion re-check POB capacity and on-board
  state, so a stale manifest cannot complete into an impossible
  muster.
- `marinetransfer pob [--site SITE] [--vessel CODE]` — persons on
  board per vessel against capacity, with the muster by name.
- `portcall add CODE --vessel CODE --port NAME --berth NAME
  --purpose crew_change|fuel|cargo|maintenance|shelter|inspection
  --eta-at TS --etd-at TS [--cargo-on-kg KG] [--cargo-off-kg KG]
  [--fuel-bunkered-l L] [--waste-off-kg KG]` — live calls never
  overlap for one vessel and a berth is never promised twice; a
  fuel call bunkers fuel within tank capacity, a cargo call moves
  cargo.
- `portcall list [--vessel CODE] [--site SITE] [--status STATUS]
  [--purpose PURPOSE] [--port NAME]`, `portcall show CODE` —
  planned stay, cargo net/total, arrival delay and turnaround
  derived.
- `portcall status CODE scheduled|berthed|departed|cancelled
  [--at TS]` — berthing/departure stamps checked against the
  ETA/ETD plan.
- `marinepermit add CODE --site SITE [--vessel CODE]
  --kind marine_operations|diving|lifting|cable_work|
  exclusion_zone|helicopter_ops --authority NAME
  --reference REF --valid-from DATE --valid-to DATE` — diving,
  lifting and helicopter permits must name their vessel; starts
  as a draft.
- `marinepermit list [--site SITE] [--vessel CODE]
  [--status STATUS] [--kind KIND]`, `marinepermit show CODE`.
- `marinepermit status CODE draft|active|suspended|expired|revoked
  [--on DATE]` — activation is second-person and never overlaps an
  active permit for the same activity and scope (site-wide blocks
  vessel-scoped and vice versa); expiry only after validity ends.
- `marinepermit report --as-of DATE [--within-days N]
  [--site SITE]` — active permits expiring inside the window or
  already lapsed; exits `1` while either stands.
- `marineincident add CODE --vessel CODE
  --kind collision|grounding|person_overboard|medical|fire|
  pollution|near_miss|equipment_failure
  --severity minor|major|critical --occurred-at TS
  --description TEXT [--persons-involved N]
  [--lost-time-hours H]` — a near miss carries no lost time and is
  never critical; a person overboard involves at least one person.
- `marineincident list [--vessel CODE] [--site SITE]
  [--status STATUS] [--kind KIND] [--severity SEVERITY]`,
  `marineincident show CODE`.
- `marineincident status CODE
  reported|investigating|root_cause|closed [--on DATE]
  [--root-cause TEXT] [--corrective-action TEXT]` — critical
  incidents must be investigated before closing; closure is
  second-person with root cause and corrective action.
- `marineincident report [--site SITE] [--vessel CODE]
  [--from DATE] [--to DATE]` — counts by kind, near-miss share,
  persons involved and lost time; exits `1` while a critical
  incident is open.
- `fuellog add CODE --vessel CODE --recorded-on DATE
  --fuel-kind marine_diesel|hvo|methanol|lng --quantity-l L
  --distance-nm NM --operating-hours H` — one live log per
  vessel/day/fuel; a day's burn may not exceed tank capacity or
  24 operating hours.
- `fuellog list [--vessel CODE] [--site SITE] [--status STATUS]
  [--fuel-kind KIND]`, `fuellog show CODE` — CO2 derived in exact
  grams from the stated per-fuel factor, with per-nm and
  per-operating-hour intensity.
- `fuellog status CODE recorded|verified|void [--on DATE]` —
  verification is second-person; only verified logs count toward
  emissions.
- `fuellog emissions [--site SITE] [--vessel CODE] [--from DATE]
  [--to DATE]` — verified burn and CO2 by vessel and fuel; exits
  `1` while recorded logs are unverified.
- `marineops report --as-of DATE [--site SITE]` — fleet by status,
  POB, charter money, go/no-go record, open incidents, permit
  expiry and verified emissions in one picture; exits `1` while
  any named issue stands.
## Geothermal plants

- `geoplant add CODE --site SITE --name NAME --kind KIND --rated-kw KW
  --thermal-capacity-kw KW --design-flow-kg-s FLOW
  --reinjection-target-percent PCT --min-pressure-bar BAR
  --max-silica-mg-l MG --scaling-limit INDEX` — rated power must be
  below thermal capacity; starts as a draft.
- `geoplant list [--site SITE] [--status STATUS] [--kind KIND]`,
  `geoplant show CODE` — well counts, active flow shares, open
  workovers and outstanding heat money derived.
- `geoplant status CODE draft|active|suspended|retired` — activation
  needs a completed production and injection well; retirement is
  refused while wells are active or heat/reinjection is unsettled.
- `geowell add CODE --plant PLANT --kind production|injection|monitoring
  --depth-m M --max-flow-kg-s FLOW --design-temp-c C` — monitoring
  wells do not flow; max flow may not exceed plant design flow.
- `geowell list [--plant PLANT] [--site SITE] [--status STATUS]
  [--kind KIND]`, `geowell show CODE` — latest verified reading and
  flow utilisation derived.
- `geowell status CODE planned|drilling|completed|active|shut_in|abandoned
  [--on DATE]` — completion is second-person; active flow capacity
  per kind is capped by plant design flow; workover state is
  reachable only through a workover.
- `georeading add CODE --well WELL --read-at TIMESTAMP --pressure-bar BAR
  --temp-c C --flow-kg-s FLOW --enthalpy-kj-kg KJ` — one reading per
  well per instant; flow may not exceed the well maximum.
- `georeading list [--well WELL] [--plant PLANT] [--status STATUS]`,
  `georeading show CODE` — below-minimum-pressure and margins derived.
- `georeading status CODE verified|void [--at TIMESTAMP]` —
  verification is second-person.
- `geobrine add CODE --well WELL --sampled-on DATE --ph PH
  --silica-mg-l MG --chloride-mg-l MG --tds-mg-l MG
  --scaling-index INDEX` — TDS must cover its components; brine is
  sampled from flowing wells only.
- `geobrine list [--well WELL] [--plant PLANT] [--status STATUS]`,
  `geobrine show CODE` — scaling-risk band against plant limits.
- `geobrine status CODE verified|void [--on DATE]` — second-person.
- `georeinject add CODE --plant PLANT --period-start DATE
  --period-end DATE --produced-kg KG --reinjected-kg KG
  [--vented-kg KG]` — exact mass balance; periods may not overlap.
- `georeinject list [--plant PLANT] [--site SITE] [--status STATUS]`,
  `georeinject show CODE` — compliance and shortfall derived.
- `georeinject status CODE confirmed|void [--on DATE]
  [--waiver-reason TEXT]` — confirmation is second-person; a
  shortfall against target needs a waiver reason.
- `geoworkover add CODE --well WELL --kind KIND --scheduled-on DATE
  --cost-usd AMOUNT` — one open workover per well.
- `geoworkover list [--well WELL] [--plant PLANT] [--status STATUS]
  [--kind KIND]`, `geoworkover show CODE`.
- `geoworkover status CODE approved|in_progress|completed|cancelled
  [--on DATE]` — approval second-person, sign-off third-hand;
  starting requires a shut-in well and moves it to workover,
  closing returns it to shut_in, in the same transaction.
- `geooutput add CODE --plant PLANT --period-start DATE
  --period-end DATE --electric-kwh KWH --heat-kwh KWH` — output may
  not exceed nameplate over the period; periods may not overlap.
- `geooutput list [--plant PLANT] [--site SITE] [--status STATUS]`,
  `geooutput show CODE` — capacity factor and unsold heat derived.
- `geooutput status CODE confirmed|void [--on DATE]` — second-person.
- `geoheatsale add CODE --output OUTPUT --buyer NAME --heat-kwh KWH
  --price-usd-per-kwh PRICE` — only against confirmed output;
  cumulative sales may not exceed confirmed heat.
- `geoheatsale list [--plant PLANT] [--output OUTPUT] [--status STATUS]
  [--buyer NAME]`, `geoheatsale show CODE`.
- `geoheatsale status CODE confirmed|settled|void [--on DATE]` —
  confirmation second-person, settlement third-hand.
- `georeport decline [--site SITE] [--plant PLANT]
  [--decline-threshold-percent PCT]` — annualised pressure decline
  from verified readings; exits `1` on concern.
- `georeport compliance [--site SITE] [--plant PLANT]` — reinjection
  against target and high-risk brine; exits `1` on violation.
- `georeport summary [--site SITE] [--as-of DATE]` — confirmed
  output, heat money, open/overdue workovers; exits `1` when a
  workover is overdue.
- `georeport performance --from DATE --to DATE [--site SITE]
  [--plant PLANT] [--min-capacity-factor-percent PCT]
  [--decline-threshold-percent PCT]` — read-only performance depth
  over confirmed output in the half-open window: electric capacity
  factor and thermal factor against each plant's nameplate,
  coverage, peer median/delta/rank among judged plants of the same
  kind, and output decline between the window's halves. Confirmed
  periods straddling an edge are prorated uniformly by overlapping
  days; draft/void output never counts (overlapping drafts are
  counted). Only active plants are judged; exits `1` when a judged
  plant has no confirmed output, falls below the minimum capacity
  factor (default 70%), or declines past the threshold (default
  10%).
## Soiling, cleaning and tracker operations

- `soilstation add CODE --site SITE --kind
  reference_cell|paired_module|dust_sensor|optical --tilt-deg DEG
  --trigger-loss-percent PCT --reference-capacity-kw KW
  [--asset CODE]` — the asset, when named, must be a solar array at
  the site; the trigger is the loss that should prompt cleaning.
  Starts as a draft.
- `soilstation list [--site SITE] [--status STATUS] [--kind KIND]`,
  `soilstation show CODE` — latest verified loss and cleaning-due
  flag included.
- `soilstation status CODE draft|active|suspended|retired` —
  retiring is refused while measurements are unverified or
  campaigns are open.
- `soilstation cleaning-due --as-of DATE [--site SITE]
  [--station CODE]` — active stations whose latest verified loss
  is at/above trigger with no completed cleaning since; exits `1`
  while any station is due.
- `soilmeasure add CODE --station CODE --recorded-on DATE
  --clean-yield-kwh KWH --soiled-yield-kwh KWH
  --dust-density-g-m2 G --rainfall-mm MM --method
  paired_reference|iv_curve|optical|manual` — active stations
  only; soiled yield may not exceed clean; one live record per
  station/date/method. Loss and ratio are derived in bp.
- `soilmeasure list [--station CODE] [--site SITE]
  [--status STATUS] [--method METHOD]`, `soilmeasure show CODE`.
- `soilmeasure status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `soilmeasure loss-report [--site SITE] [--station CODE]
  [--from DATE] [--to DATE]` — verified loss by station with
  trigger exceedances; exits `1` while any exceedance stands.
- `solar soiling --from DATE --to DATE [--site SITE]` —
  read-only panel-soiling report joining verified paired-reference
  measurements to completed/settled cleaning campaigns, per active
  or suspended station (draft/retired excluded; suspended never
  overdue). The ratio is soiled over clean-reference yield — a
  performance proxy relative to a clean reference, not the
  irradiance-normalised site performance ratio. Each station row
  carries the ratio/loss trend since its last applicable cleaning
  (points in the window strictly after that cleaning; direction,
  change and exact milli-bp-per-day rate), the latest verified
  loss against the station's own trigger, and cleaning overdue:
  latest loss at/above trigger with no applicable cleaning since,
  dated from the start of the trailing exceedance episode with
  days overdue as of `--to`. A campaign applies when it is at the
  station's site, is not linked to a different station, and does
  not name a different array than the station watches; a
  measurement on the cleaning day itself is excluded from trend,
  exceedance and recovery points (before/after is unrecorded).
  Recovery judges the latest applicable cleaning completed in the
  window: last verified point before it against first after it,
  recovered ratio in bp and measured recovered yield at reference
  scale (ratio gain applied to the post-cleaning clean yield),
  reported beside — never added to — the campaign's claimed
  recovered energy; `recovery_status` names a missing pre/post
  point or no cleaning in the window. Totals and a by-site rollup
  reconcile with the station rows; campaign totals count each
  completed/settled campaign at a reported site once. Exits `1`
  while any station is overdue for cleaning.
- `cleanrobot add CODE --site SITE --kind
  dry_brush|wet_wash|hybrid|tractor_mounted --coverage-ha-day HA
  --water-tank-l L --energy-per-ha-kwh KWH` — dry-brush robots
  carry no tank; wet/hybrid robots must.
- `cleanrobot list [--site SITE] [--status STATUS] [--kind KIND]`,
  `cleanrobot show CODE` — open/completed campaigns, cleaned area
  and water totals included.
- `cleanrobot status CODE planned|active|maintenance|retired` —
  retiring is refused while campaigns are open.
- `cleancampaign add CODE --site SITE --method
  robot_dry|robot_wet|manual_wet|manual_dry|tractor
  --planned-area-ha HA --starts-on DATE --ends-on DATE
  --energy-price-usd-per-kwh PRICE [--robot CODE] [--asset CODE]
  [--station CODE]` — robot methods need a matching robot at the
  site, manual methods take none; the energy price is snapshotted.
- `cleancampaign list [--site SITE] [--robot CODE]
  [--station CODE] [--status STATUS] [--method METHOD]`,
  `cleancampaign show CODE` — recovered value, net benefit, cost
  and water per hectare and payback derived from the actuals.
- `cleancampaign status CODE
  draft|approved|in_progress|completed|settled|cancelled
  [--on DATE] [--cleaned-area-ha HA] [--water-used-l L]
  [--cost-usd AMOUNT] [--recovered-energy-kwh KWH]` — approval is
  second-person and refuses a double-booked robot; completion
  records every actual (cleaned area within plan, dry methods use
  no water, wet methods record theirs); settlement is a
  second-person confirmation — neither creator nor completer.
- `cleancampaign economics [--site SITE] [--method METHOD]
  [--from DATE] [--to DATE]` — cost versus recovered value by
  method; exits `1` while any campaign is uneconomic.
- `trackerfleet add CODE --site SITE --axis-kind
  single_axis|dual_axis --tracker-count N --rated-kw KW
  --stow-wind-ms MS --stow-angle-deg DEG --min-angle-deg DEG
  --max-angle-deg DEG [--asset CODE]` — stow angle inside the
  travel limits; fleet rating within its array's rating.
- `trackerfleet list [--site SITE] [--status STATUS]
  [--axis-kind KIND]`, `trackerfleet show CODE` — stow counts and
  lost energy included.
- `trackerfleet status CODE planned|active|maintenance|retired` —
  retiring is refused while a stow event is open.
- `stowevent add CODE --fleet CODE --reason
  wind|hail|snow|maintenance|grid --starts-at TIMESTAMP
  --peak-wind-ms MS --angle-deg DEG` — active fleets only; a wind
  stow needs measured peak wind at/above the fleet threshold;
  events on one fleet may not overlap.
- `stowevent list [--fleet CODE] [--site SITE] [--status STATUS]
  [--reason REASON]`, `stowevent show CODE` — duration, expected
  energy and loss share derived.
- `stowevent status CODE active|completed|cancelled
  [--ends-at TIMESTAMP] [--lost-energy-kwh KWH]` — completion is
  second-person and records end and lost energy.
- `stowevent report [--site SITE] [--fleet CODE]
  [--reason REASON]` — stow duration and lost energy by fleet and
  reason; exits `1` while any stow is still open.

## Wave and tidal energy

- `tidaldevice add CODE --site SITE --kind
  tidal_turbine|wave_point_absorber|wave_oscillating_column|wave_attenuator
  --rated-kw KW --dimension-m M --depth-m M --min-resource R
  --rated-resource R --max-resource R
  --availability-target-percent PCT --cleaning-trigger-percent PCT
  [--asset CODE]` — the resource is current speed (m/s) for a
  turbine and wave height (m) for a wave device; the envelope must
  satisfy cut-in < rated <= cut-out, and a named asset at the site
  must carry at least the device rating. Starts planned.
- `tidaldevice list [--site SITE] [--status STATUS] [--kind KIND]`,
  `tidaldevice show CODE` — faulted cables, open windows, scheduled
  inspections and verified net energy included.
- `tidaldevice status CODE planned|active|maintenance|retired` —
  retiring is refused while windows are open, inspections are
  scheduled, cleanings are unfinished or a cable is faulted.
- `tidaldevice availability [--site SITE] [--device CODE]
  [--from DATE] [--to DATE]` — verified output only, availability
  against each device's own target and capture against nameplate
  over resource minutes; exits `1` while a device is below target.
- `tidaldevice resource [--site SITE] [--device CODE]
  [--phase PHASE] [--regime REGIME]` — closed-window forecast
  accuracy by phase, regime and device; exits `1` while a window
  delivered under 90% of forecast.
- `tidaldevice summary --as-of DATE [--site SITE]` — fleet
  capacity, faulted cables, overdue inspections, due cleanings and
  verified energy; exits `1` while any of that bad news stands.
- `tidalcable add CODE --device CODE --kind
  export_cable|array_cable|mooring_line|umbilical --length-m M
  --voltage-kv KV --burial-m M` — mooring lines carry no voltage
  and are not buried; cables must state a voltage.
- `tidalcable list [--device CODE] [--site SITE] [--status STATUS]
  [--kind KIND]`, `tidalcable show CODE`.
- `tidalcable status CODE planned|active|faulted|retired` —
  retiring is refused while an inspection is scheduled.
- `tidalwindow add CODE --device CODE --phase
  flood|ebb|high_slack|low_slack --regime spring|neap|mean
  --starts-at TIMESTAMP --ends-at TIMESTAMP --predicted-resource R
  --predicted-energy-kwh KWH` — active devices only, windows on one
  device may not overlap, predicted energy is zero outside the
  envelope and capped by nameplate over the window.
- `tidalwindow list [--device CODE] [--site SITE] [--status STATUS]
  [--phase PHASE] [--regime REGIME]`, `tidalwindow show CODE` —
  resource band, capacity factor and forecast ratio derived.
- `tidalwindow status CODE open|closed|cancelled [--on DATE]
  [--actual-resource R] [--actual-energy-kwh KWH]` — closing is
  second-person and records the actuals under the same envelope
  and nameplate rules.
- `tidaloutput add CODE --device CODE --period-start TIMESTAMP
  --period-end TIMESTAMP --gross-energy-kwh KWH
  --parasitic-energy-kwh KWH --available-minutes N
  --resource-minutes N [--window CODE]` — parasitic energy may not
  exceed gross, minutes may not exceed the period, gross energy is
  capped by nameplate over the resource minutes and is zero when
  the resource never entered the envelope; a named window must be
  closed, on the device, and contain the period.
- `tidaloutput list [--device CODE] [--site SITE] [--window CODE]
  [--status STATUS]`, `tidaloutput show CODE` — net energy, time
  availability, resource share and capture derived.
- `tidaloutput status CODE recorded|verified|void [--on DATE]` —
  verification is second-person, dated no earlier than period end.
- `subseainspect add CODE --device CODE --kind
  mooring|cable|connector|foundation|scour|device --method
  rov|diver|sonar|visual --scheduled-on DATE [--cable CODE]` —
  mooring and cable inspections must name a matching mooring line
  or cable on the device.
- `subseainspect list [--device CODE] [--site SITE] [--cable CODE]
  [--status STATUS] [--kind KIND] [--result RESULT]`,
  `subseainspect show CODE` — growth against the device cleaning
  trigger flagged.
- `subseainspect status CODE scheduled|completed|cancelled
  [--on DATE] [--result pass|attention|fail]
  [--marine-growth-percent PCT] [--exposure-m M]
  [--next-due-on DATE] [--finding TEXT]` — completion is
  second-person; a non-pass result must state its finding, and
  exposure belongs to mooring/cable inspections.
- `subseainspect report --as-of DATE [--site SITE] [--device CODE]
  [--within-days N]` — overdue scheduled inspections, failures and
  next-due dates; exits `1` while any is overdue or failed.
- `marineclean add CODE --device CODE --method
  rov_brush|diver_manual|water_jet --planned-on DATE` — deployed
  (active or maintenance) devices only.
- `marineclean list [--device CODE] [--site SITE] [--status STATUS]
  [--method METHOD]`, `marineclean show CODE` — growth reduction
  and whether the cleaning was due derived.
- `marineclean status CODE planned|approved|completed|cancelled
  [--on DATE] [--growth-before-percent PCT]
  [--growth-after-percent PCT] [--removed-mass-kg KG]
  [--cost-usd AMOUNT] [--downtime-minutes N]` — approval is
  second-person, completion a third hand recording every actual;
  growth after may not exceed growth before.
- `marineclean report --as-of DATE [--site SITE] [--device CODE]` —
  completed cleaning economics and devices whose latest inspection
  growth is at/above trigger with no cleaning since; exits `1`
  while a device is due.
## Concentrated solar thermal

- `cspplant add CODE --site SITE --name NAME
  --technology tower|trough|fresnel|dish --rated-kw KW
  --thermal-capacity-kw KW --aperture-m2 M2 --design-dni-w-m2 W
  --cold-temp-c C --hot-temp-c C --min-load-percent PCT` — thermal
  capacity must exceed the electric rating and the hot loop the cold.
- `cspplant list [--site SITE] [--status STATUS]
  [--technology KIND]`, `cspplant show CODE` — field aperture share,
  storage fill and open dispatches included.
- `cspplant status CODE
  planned|commissioning|operating|maintenance|decommissioned` —
  operating needs an active field and receiver; decommissioning is
  refused while children are live or a dispatch is open.
- `heliofield add CODE --plant CODE --mirror-count N
  --mirror-area-m2 M2 --reflectivity-target-percent PCT
  --wash-interval-days DAYS` — combined field aperture may not
  exceed the plant aperture.
- `heliofield list [--plant CODE] [--site SITE] [--status STATUS]`,
  `heliofield show CODE` — latest verified reflectivity and last
  wash included.
- `heliofield status CODE draft|active|maintenance|retired` —
  retiring is refused while a wash is open or a reading unverified.
- `heliofield mirror-report --as-of DATE [--site SITE]
  [--plant CODE] [--field CODE]` — active fields vs reflectivity
  target and wash interval; exits `1` while any field is due.
- `cspreceiver add CODE --plant CODE
  --kind external|tubular|volumetric --rated-thermal-kw KW
  --max-temp-c C --efficiency-percent PCT` — rating capped by plant
  thermal capacity, max temperature at/above the hot loop.
- `cspreceiver list [--plant CODE] [--site SITE] [--status STATUS]
  [--kind KIND]`, `cspreceiver show CODE`.
- `cspreceiver status CODE draft|active|maintenance|retired`.
- `thermalstorage add CODE --plant CODE
  --medium molten_salt|thermal_oil|concrete|phase_change|
  steam_accumulator --capacity-kwh KWH --charge-rate-kw KW
  --discharge-rate-kw KW [--hot-tank-kg KG] [--cold-tank-kg KG]` —
  molten salt records both tank capacities, other media neither.
- `thermalstorage list [--plant CODE] [--site SITE]
  [--status STATUS] [--medium MEDIUM]`,
  `thermalstorage show CODE` — fill, headroom and charged/discharged
  totals derived.
- `thermalstorage status CODE draft|active|maintenance|retired` —
  retirement needs the unit drained and dispatch-free.
- `thermalstorage storage-report [--site SITE] [--plant CODE]
  [--reserve-percent PCT]` — fill vs reserve and fluid below
  minimum; exits `1` on concern.
- `cspfluidstock add CODE --plant CODE
  --fluid-kind nitrate_salt|synthetic_oil|silicone_oil|steam_water
  --capacity-kg KG --min-level-kg KG --unit-cost-usd-per-kg USD
  [--inventory-kg KG]` — one live stock per fluid kind per plant.
- `cspfluidstock list [--plant CODE] [--site SITE]
  [--status STATUS] [--fluid-kind KIND]`,
  `cspfluidstock show CODE` — fill, value and losses included.
- `cspfluidstock status CODE draft|active|suspended|retired` —
  retirement needs an empty stock with no unverified movements.
- `cspfluidmove add CODE --stock CODE
  --kind receipt|issue|return|loss --quantity-kg KG
  --occurred-on DATE`.
- `cspfluidmove list [--stock CODE] [--plant CODE] [--site SITE]
  [--status STATUS] [--kind KIND]`, `cspfluidmove show CODE`.
- `cspfluidmove status CODE recorded|verified|void [--on DATE]` —
  verification is second-person and applies the signed quantity;
  overfill/underflow is refused whole, never clamped.
- `thermaldispatch add CODE --plant CODE --storage CODE
  --mode charge|discharge --starts-at TIMESTAMP --ends-at TIMESTAMP
  --thermal-kwh KWH [--electric-kwh KWH] [--receiver CODE]` —
  rate, receiver and plant-rating caps checked exactly; a charge
  names its receiver.
- `thermaldispatch list [--plant CODE] [--storage CODE]
  [--site SITE] [--status STATUS] [--mode MODE]`,
  `thermaldispatch show CODE`.
- `thermaldispatch status CODE
  draft|approved|executed|cancelled [--on DATE]` — approval is
  second-person with overlap refused; execution is third-hand and
  moves stored energy in the same transaction.
- `thermaldispatch dispatch-report [--site SITE] [--plant CODE]
  [--from DATE] [--to DATE]` — executed charge/discharge and
  round-trip conversion; exits `1` while a dispatch is open.
- `mirrorwash add CODE --field CODE
  --method wet|dry|robotic_wet|robotic_dry|manual
  --planned-mirrors N --starts-on DATE --ends-on DATE`.
- `mirrorwash list [--field CODE] [--plant CODE] [--site SITE]
  [--status STATUS] [--method METHOD]`, `mirrorwash show CODE`.
- `mirrorwash status CODE
  draft|approved|in_progress|completed|cancelled [--on DATE]
  [--washed-mirrors N] [--water-l L] [--cost-usd USD]
  [--reflectivity-before-percent PCT]
  [--reflectivity-after-percent PCT]` — approval is second-person
  with field overlap refused; completion records exact actuals.
- `reflectivity add CODE --field CODE --recorded-on DATE
  --measured-percent PCT --sample-count N
  --method portable_reflectometer|lab_sample|visual_estimate`.
- `reflectivity list [--field CODE] [--plant CODE] [--site SITE]
  [--status STATUS] [--method METHOD]`, `reflectivity show CODE`.
- `reflectivity status CODE recorded|verified|void [--on DATE]` —
  verification is second-person and dated.
- `cspoutput add CODE --plant CODE --period-on DATE
  --solar-thermal-kwh KWH --electric-kwh KWH --auxiliary-kwh KWH
  --operating-minutes MIN` — electric capped by rating and thermal
  input, thermal by aperture at design DNI; one record per day.
- `cspoutput list [--plant CODE] [--site SITE] [--status STATUS]`,
  `cspoutput show CODE` — conversion and capacity factor derived.
- `cspoutput status CODE draft|confirmed|locked|void [--on DATE]` —
  confirmation is second-person and dated.
- `cspoutput output-report [--site SITE] [--plant CODE]
  [--from DATE] [--to DATE]` — confirmed/locked output by plant.
- `cspoutput summary-report --as-of DATE [--site SITE]
  [--plant CODE]` — composed output/storage/mirror/dispatch
  position; exits `1` on concern.
## Community solar subscriptions

- `csgarden add CODE --site SITE --name NAME --capacity-kw KW
  --share-unit-kw KW --low-income-carveout-percent PCT
  --max-subscriber-percent PCT --credit-rate-usd-per-kwh PRICE
  --fee-usd-per-share-month AMOUNT` — capacity must divide into
  whole shares; the carve-out reserves that share of shares
  (rounded up) for low-income subscribers. Starts as a draft.
- `csgarden list [--site SITE] [--status STATUS]`,
  `csgarden show CODE` — reserved/available shares, carve-out
  position and outstanding credit included.
- `csgarden status CODE draft|open|suspended|closed|retired
  [--on DATE]` — retiring is refused while subscriptions, waitlist
  entries or unsettled periods are live.
- `csgarden report [--site SITE] [--as-of DATE]` — carve-out
  position by garden; exits `1` while a garden's carve-out is unmet
  with its general pool full or low-income subscribers waiting.
- `cssubscriber add CODE --name NAME --kind
  residential|commercial|low_income|nonprofit|municipal
  --utility-account ACCT --email EMAIL --service-address TEXT
  [--income-verified]` — one subscriber per utility account.
- `cssubscriber list [--status STATUS] [--kind KIND]`,
  `cssubscriber show CODE`.
- `cssubscriber status CODE pending|verified|suspended|closed
  [--on DATE] [--income-verified]` — verification is second-person.
- `cssubscription add CODE --garden CODE --subscriber CODE
  --shares N --starts-on DATE [--ends-on DATE]` — verified
  subscribers only (low-income needs verified income); pending
  shares already reserve against capacity and the carve-out, and
  the per-subscriber cap is enforced. Terms are snapshotted.
- `cssubscription list [--garden CODE] [--subscriber CODE]
  [--status STATUS]`, `cssubscription show CODE`.
- `cssubscription status CODE
  pending|active|suspended|churned|cancelled [--on DATE]
  [--reason TEXT]` — activation is second-person; churn and
  cancellation need a dated reason inside the term.
- `cssubscription transfer CODE --new-code CODE
  --to-subscriber CODE [--on DATE] [--reason TEXT]` — moves an
  active subscription to another verified subscriber on the same
  terms, second-person, in one transaction.
- `cssubscription report [--garden CODE] [--as-of DATE]` — mix,
  churn rate and waitlist ageing; exits `1` on expired offers.
- `cswaitlist add CODE --garden CODE --subscriber CODE
  --requested-shares N --joined-on DATE`.
- `cswaitlist list [--garden CODE] [--subscriber CODE]
  [--status STATUS]`, `cswaitlist show CODE` — service order is
  low-income first, then joining date.
- `cswaitlist status CODE waiting|offered|declined|expired|withdrawn
  [--on DATE] [--offer-expires-on DATE]` — an offer may not jump an
  earlier entry that fits the shares available to its class.
- `cswaitlist accept CODE --subscription CODE --starts-on DATE
  [--on DATE]` — accepts an unexpired offer, creating the pending
  subscription.
- `csperiod add CODE --garden CODE --period-start DATE
  --period-end DATE --generated-kwh KWH` — generation is capped by
  nameplate over the period; live periods may not overlap.
- `csperiod list [--garden CODE] [--status STATUS]`,
  `csperiod show CODE` — allocated/unallocated watt-hours and
  credit totals included.
- `csperiod status CODE draft|confirmed|allocated|settled|void
  [--on DATE]` — confirmation, allocation and settlement are
  segregated hands; allocation splits the subscriber pool by
  share-day weight with largest-remainder exactness.
- `cscredit list [--garden CODE] [--subscriber CODE] [--period CODE]
  [--subscription CODE] [--status STATUS]`,
  `cscredit show PERIOD SUBSCRIPTION`.
- `cscredit apply PERIOD SUBSCRIPTION --amount-usd AMOUNT
  [--on DATE]` — settled credit only, never beyond the remaining
  net credit; partial application is tracked.
- `cscredit void PERIOD SUBSCRIPTION` — voids a pending credit
  before settlement, second-person.
- `cscredit ledger [--garden CODE] [--from DATE] [--to DATE]` —
  credit money by status and garden; exits `1` while any net
  credit is negative (fee above credit value).

## District heating and thermal networks

- `dhnetwork add CODE --site SITE --name NAME --generation 2g|3g|4g|5g
  --capacity-kw KW --design-supply-c C --design-return-c C
  --max-pressure-bar BAR --loss-target-percent PCT
  --heat-price-usd-per-kwh PRICE` — design supply must clear return
  by at least 10 C; the loss target and heat price are the promises
  daily losses and meter readings are judged against.
- `dhnetwork list [--site SITE] [--status STATUS]
  [--generation GEN]`, `dhnetwork show CODE` — contracted load,
  active source cover, waste-heat share and storage fill included.
- `dhnetwork status CODE draft|active|suspended|retired [--on DATE]`
  — retirement is refused while substations, sources, tanks, active
  regimes, isolations or peak shaves are live.
- `dhnetwork report [--site SITE] [--as-of DATE]` — contracted load
  and source cover by network; exits `1` while an active network's
  sources cannot cover its contracted substations.
- `dhsubstation add CODE --network CODE --name NAME
  --kind customer|booster|pumping --contracted-kw KW
  --design-supply-c C --design-return-c C` — temperatures must sit
  inside the network design regime.
- `dhsubstation list [--network CODE] [--status STATUS]
  [--kind KIND]`, `dhsubstation show CODE` — exchanger cover and
  isolation state included.
- `dhsubstation status CODE planned|active|maintenance|retired` —
  activation refuses active contracts summing beyond network
  capacity and substations under active isolation.
- `dhexchanger add CODE --substation CODE
  --kind plate|shell_tube|brazed_plate --rated-kw KW --approach-c C
  --efficiency-percent PCT`.
- `dhexchanger list [--substation CODE] [--network CODE]
  [--status STATUS] [--kind KIND]`, `dhexchanger show CODE`.
- `dhexchanger status CODE planned|active|maintenance|retired` —
  active ratings may not sum beyond the substation contract.
- `dhsource add CODE --network CODE --name NAME
  --kind waste_heat|geothermal|biomass|heat_pump|boiler|solar_thermal|electric_boiler
  --capacity-kw KW --supply-c C --min-output-percent PCT` — supply
  may not exceed the network design supply; below-design sources
  (low-temperature waste heat) are flagged, not refused.
- `dhsource list [--network CODE] [--status STATUS] [--kind KIND]`,
  `dhsource show CODE`.
- `dhsource status CODE planned|active|maintenance|retired`.
- `dhtank add CODE --network CODE --name NAME --volume-m3 M3
  --capacity-kwh KWH --max-charge-kw KW --max-discharge-kw KW`.
- `dhtank list [--network CODE] [--status STATUS]`,
  `dhtank show CODE` — fill, headroom and confirmed charge/discharge
  totals included.
- `dhtank status CODE planned|active|maintenance|retired` — a tank
  holding heat, with draft moves or open peak shaves, cannot retire.
- `dhtankmove add CODE --tank CODE --kind charge|discharge
  --energy-kwh KWH --occurred-on DATE` — one dated move may not
  exceed a day at the tank rate cap.
- `dhtankmove list [--tank CODE] [--network CODE] [--status STATUS]
  [--kind KIND]`, `dhtankmove show CODE`.
- `dhtankmove status CODE draft|confirmed|void [--on DATE]` —
  confirmation is second-person and moves stored heat exactly;
  overfill and underflow are refused whole.
- `dhmeter add CODE --substation CODE --serial SERIAL
  --kind ultrasonic|electromagnetic|mechanical --multiplier N
  --installed-on DATE` — a serial belongs to one meter only.
- `dhmeter list [--substation CODE] [--network CODE]
  [--status STATUS] [--kind KIND]`, `dhmeter show CODE`.
- `dhmeter status CODE active|faulty|retired [--on DATE]` —
  retirement is refused while readings are unverified.
- `dhmeter report [--network CODE]` — meter health and verified
  delivered heat valued at the network heat price; exits `1` on
  faulty meters or unverified readings.
- `dhreading add CODE --meter CODE --read-on DATE
  --cumulative-kwh KWH --supply-c C --return-c C --flow-m3 M3` —
  cumulative readings may not go backwards, duplicate a live day,
  sit outside the design regime, or fall inside an active isolation.
- `dhreading list [--meter CODE] [--substation CODE]
  [--network CODE] [--status STATUS]`, `dhreading show CODE` —
  delta against the previous live reading and its value derived.
- `dhreading status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `dhregime add CODE --network CODE --name NAME
  --season heating|shoulder|summer --supply-c C --return-c C
  --effective-from DATE --effective-to DATE`.
- `dhregime list [--network CODE] [--status STATUS]
  [--season SEASON]`, `dhregime show CODE`.
- `dhregime status CODE draft|active|retired` — active regimes for
  one network and season may not overlap.
- `dhdaily add CODE --network CODE --period-on DATE
  --supplied-kwh KWH --delivered-kwh KWH --peak-kw KW
  --avg-supply-c C --avg-return-c C` — delivered may not exceed
  supplied and the peak may not exceed network capacity, so the
  derived loss is exact.
- `dhdaily list [--network CODE] [--status STATUS]`,
  `dhdaily show CODE` — loss, loss share against target and load
  factor derived.
- `dhdaily status CODE draft|confirmed|locked [--on DATE]` —
  confirmation is second-person.
- `dhdaily report [--network CODE] [--from DATE] [--to DATE]` —
  confirmed losses against target by network; exits `1` while a
  network's blended loss is above its target.
- `dhpeakshave add CODE --network CODE --tank CODE --starts-on DATE
  --ends-on DATE --target-reduction-kw KW --planned-kwh KWH` — the
  reduction may not exceed the tank discharge rate or network
  capacity, and open peak shaves on one tank may not overlap.
- `dhpeakshave list [--network CODE] [--tank CODE]
  [--status STATUS]`, `dhpeakshave show CODE`.
- `dhpeakshave status CODE planned|approved|executed|cancelled
  [--on DATE] [--actual-kwh KWH]` — approval is second-person,
  execution is a third hand recording actual discharged heat, which
  leaves the tank exactly.
- `dhpeakshave report [--network CODE]` — source mix, waste-heat
  share, storage fill and peak-shave position; exits `1` on
  unservable seasonal plans.
- `dhisolation add CODE --network CODE [--substation CODE]
  --reason TEXT --starts-on DATE --ends-on DATE` — without a
  substation the whole network is isolated; overlapping open
  isolations on one scope are refused.
- `dhisolation list [--network CODE] [--substation CODE]
  [--status STATUS]`, `dhisolation show CODE`.
- `dhisolation status CODE planned|active|completed|cancelled` — an
  active isolation blocks substation activation and meter readings
  inside its window.
- `dhseasonplan add CODE --network CODE
  --season heating|shoulder|summer --year YYYY
  --forecast-demand-kwh KWH --forecast-peak-kw KW
  --planned-supply-c C` — one plan per network, season and year.
- `dhseasonplan list [--network CODE] [--status STATUS]
  [--season SEASON]`, `dhseasonplan show CODE` — servable peak
  (capacity plus active storage discharge) derived.
- `dhseasonplan status CODE draft|approved|locked [--on DATE]` —
  approval is second-person and refuses a forecast peak beyond the
  servable peak.
## PV module manufacturing quality and warranty

- `pvline add CODE --site SITE --name NAME --technology TECH
  --capacity-modules-per-day N --target-yield-percent PCT` — TECH is
  mono_perc, topcon, hjt, backcontact or thin_film.
- `pvline list [--site SITE] [--status STATUS] [--technology TECH]`,
  `pvline show CODE` — verified yield against target included.
- `pvline status CODE draft|active|suspended|retired [--on DATE]` —
  retirement is refused while a batch is in production or on QC hold.
- `pvline report [--site SITE] [--as-of DATE]` — line yield, batch
  quality and open defects by class; exits `1` on a line below its
  yield target, open critical defects or scrap above 5% of plan.
- `pvstation add CODE --line CODE --name NAME --kind KIND
  --sequence N --throughput-per-hour N` — KIND is cell_sorting,
  stringer, layup, laminator, framing, junction_box, flash_test,
  el_inspection or packing; sequence is unique among live stations
  and hourly throughput may not exceed line capacity over 24 hours.
- `pvstation list [--line CODE] [--kind KIND] [--status STATUS]`,
  `pvstation show CODE`.
- `pvstation status CODE planned|active|maintenance|retired` —
  retirement is refused with open defects at the station.
- `pvbatch add CODE --line CODE --model MODEL --module-power-w W
  --planned-modules N --warranty-years N
  --degradation-percent-per-year PCT`.
- `pvbatch list [--line CODE] [--status STATUS] [--model MODEL]`,
  `pvbatch show CODE` — tested/passed, yield, rework, scrap,
  shipped and available modules included.
- `pvbatch status CODE
  planned|in_production|qc_hold|completed|shipped|closed|cancelled
  [--on DATE]` — starting needs an active line; completing needs
  verified flash coverage of the full plan and no open critical
  defect.
- `pvflash add CODE --batch CODE --station CODE --tested-on DATE
  --sample-modules N --passed-modules N --failed-modules N
  --mean-power-w W --min-power-w W --max-power-w W` — passed plus
  failed equals the sample exactly and mean power sits inside the
  measured range.
- `pvflash list [--batch CODE] [--station CODE] [--status STATUS]`,
  `pvflash show CODE`.
- `pvflash status CODE recorded|verified|void [--on DATE]` —
  verification is second-person; only verified tests count toward
  yield, completion and shipment availability.
- `pvdefect add CODE --batch CODE [--station CODE]
  --defect-class CLASS --severity minor|major|critical
  --quantity N --disposition rework|scrap|use_as_is|return_to_supplier
  --detected-on DATE` — a critical defect places a running batch on
  QC hold.
- `pvdefect list [--batch CODE] [--station CODE]
  [--defect-class CLASS] [--severity SEVERITY] [--status STATUS]`,
  `pvdefect show CODE`.
- `pvdefect status CODE open|contained|resolved|closed [--on DATE]`
  — resolution is second-person; rework and scrap totals derive
  from resolved defects.
- `pvcert add CODE --batch CODE --standard STANDARD --cert-body NAME
  --certificate-no NO --issued-on DATE --expires-on DATE` —
  STANDARD is iec_61215, iec_61730, ul_61730, iec_61701, iec_62716,
  iec_62804 or iec_61215_2.
- `pvcert list [--batch CODE] [--standard STANDARD]
  [--status STATUS]`, `pvcert show CODE`.
- `pvcert status CODE draft|active|suspended|expired|withdrawn
  [--on DATE]` — approval is second-person and refused after expiry.
- `pvcert report [--as-of DATE] [--within-days N]` — live
  certifications expired or expiring within the horizon; exits `1`
  when any are.
- `pvshipment add CODE --batch CODE --site SITE --modules N
  --carrier NAME [--on DATE]` — needs a completed batch with an
  active certification and enough verified-passed modules not
  already promised.
- `pvshipment list [--batch CODE] [--site SITE] [--status STATUS]`,
  `pvshipment show CODE`.
- `pvshipment status CODE
  planned|dispatched|in_transit|delivered|rejected|cancelled
  [--on DATE]` — dispatch marks the batch shipped; rejected modules
  return to the available pool.
- `pvclaim add CODE --batch CODE --site SITE [--shipment CODE]
  --claim-type TYPE --modules-affected N --reported-on DATE
  [--measured-loss-percent PCT] --claim-amount-usd AMOUNT` — TYPE is
  product_warranty, performance_degradation, shipping_damage,
  connector, fire_safety or other; affected modules may not exceed
  those shipped to the site and the warranty term is enforced.
- `pvclaim list [--batch CODE] [--site SITE] [--claim-type TYPE]
  [--status STATUS]`, `pvclaim show CODE` — warranty expiry,
  warranted degradation and excess loss included.
- `pvclaim status CODE
  submitted|under_review|approved|rejected|rma_issued|replaced|closed
  [--on DATE] [--approved-amount-usd AMOUNT] [--remedy REMEDY]
  [--rma-code CODE]` — approval is second-person, amount-capped and
  fixes the remedy; degradation inside the warranted rate cannot be
  approved; RMA needs a replace or repair remedy.
- `pvclaim report [--site SITE] [--as-of DATE]` — claim ageing,
  approval money and degradation breaches; exits `1` on undecided
  claims older than 30 days or open breaches.
- `pvscorecard add CODE --supplier CODE --period YYYY-MM
  --lots-received N --lots-rejected N --defect-ppm N
  --on-time-percent PCT` — one card per supplier per month, grade
  A-D derived from reject rate, ppm and on-time delivery.
- `pvscorecard list [--supplier CODE] [--period YYYY-MM]
  [--status STATUS]`, `pvscorecard show CODE`.
- `pvscorecard status CODE draft|confirmed|locked [--on DATE]` —
  confirmation is second-person.
- `pvscorecard report [--supplier CODE] [--as-of DATE]` — latest
  confirmed grade per supplier; exits `1` while any supplier is
  graded C or D.

## Green ammonia and e-fuels operations

- `efplant add CODE --site SITE --name NAME --product PRODUCT
  --route ROUTE --capacity-tonnes-per-day N
  --design-specific-energy-kwh-per-tonne N --carbon-limit-g-per-mj X`
  — PRODUCT is green_ammonia, e_methanol, e_methane or e_kerosene
  and ROUTE must be its synthesis route (haber_bosch,
  methanol_synthesis, methanation, fischer_tropsch).
- `efplant list [--site SITE] [--status STATUS] [--product PRODUCT]`,
  `efplant show CODE` — inventory, contracts and shipments included.
- `efplant status CODE draft|active|suspended|retired [--on DATE]` —
  retirement is refused with an active contract, open shipment or
  running loop.
- `efplant report [--site SITE] [--as-of DATE]` — inventory, safety
  and latest verified carbon position; exits `1` on an active plant
  with no live safety case, no verified intensity, or carbon above
  its limit.
- `efloop add CODE --plant CODE --name NAME --kind KIND
  --sequence N --capacity-tonnes-per-day N --design-pressure-bar X
  --design-temp-c N` — KIND is synthesis, air_separation,
  refrigeration, compression, purification or cracking; sequence is
  unique among live loops and capacity may not exceed the plant
  nameplate.
- `efloop list [--plant CODE] [--kind KIND] [--status STATUS]`,
  `efloop show CODE`.
- `efloop status CODE planned|active|maintenance|retired` — running
  needs an active plant; retirement is refused with a live catalyst.
- `efcatalyst add CODE --loop CODE --kind KIND --supplier NAME
  --installed-on DATE --design-life-days N
  --initial-activity-percent PCT` — KIND is iron, ruthenium,
  copper_zinc, nickel, cobalt or zeolite.
- `efcatalyst list [--loop CODE] [--plant CODE] [--kind KIND]
  [--status STATUS]`, `efcatalyst show CODE` — replacement-due date
  and remaining life included.
- `efcatalyst status CODE
  installed|active|degraded|spent|removed [--on DATE]` — activation
  is second-person, needs a running loop, and only one charge may
  be active per loop.
- `eftank add CODE --plant CODE --name NAME --kind KIND
  --capacity-tonnes N --heel-tonnes N` — KIND is refrigerated,
  pressurised, cryogenic or ambient; the heel is unusable inventory.
- `eftank list [--plant CODE] [--kind KIND] [--status STATUS]`,
  `eftank show CODE` — fill, available and promised tonnes included.
- `eftank status CODE planned|active|maintenance|retired` —
  retirement is refused above the heel or with open shipments.
- `eftankmove add CODE --tank CODE --kind fill|draw
  --quantity-tonnes N --occurred-on DATE`.
- `eftankmove list [--tank CODE] [--kind KIND] [--status STATUS]`,
  `eftankmove show CODE`.
- `eftankmove status CODE recorded|verified|void [--on DATE]` —
  verification is second-person and moves inventory exactly;
  overfill and below-heel draws are refused whole.
- `efterminal add CODE --site SITE --name NAME --mode MODE
  --berths N --max-loading-tonnes-per-day N` — MODE is marine, rail,
  road or pipeline.
- `efterminal list [--site SITE] [--mode MODE] [--status STATUS]`,
  `efterminal show CODE`.
- `efterminal status CODE draft|active|suspended|retired [--on DATE]`
  — retirement is refused with an open shipment.
- `efcontract add CODE --plant CODE --buyer NAME --starts-on DATE
  --ends-on DATE --total-tonnes N --price-usd-per-tonne AMOUNT
  --take-or-pay-percent PCT --max-carbon-g-per-mj X` — the carbon
  cap may not be looser than the plant limit.
- `efcontract list [--plant CODE] [--buyer NAME] [--status STATUS]`,
  `efcontract show CODE` — delivered, remaining and take-or-pay
  shortfall tonnes included.
- `efcontract status CODE draft|active|suspended|expired|terminated`
  — activation refuses an overlapping live contract for the same
  plant and buyer.
- `efcontract report [--plant CODE] [--as-of DATE]
  [--within-days N]` — fulfilment and shortfall exposure; exits `1`
  on a contract ending inside the horizon with a shortfall.
- `efshipment add CODE --contract CODE --terminal CODE --tank CODE
  --quantity-tonnes N --carrier NAME [--on DATE]` — tonnes may not
  exceed the contract remainder or the tank's unpromised inventory
  above the heel.
- `efshipment list [--contract CODE] [--terminal CODE]
  [--tank CODE] [--status STATUS]`, `efshipment show CODE`.
- `efshipment status CODE
  planned|loading|loaded|in_transit|delivered|rejected|cancelled
  [--on DATE]` — loading needs an active safety case; completing
  the load snapshots the latest verified carbon intensity, enforces
  the contract cap and draws the tank in one transaction.
- `efsafety add CODE --plant CODE --title TITLE --kind KIND
  --issued-on DATE --expires-on DATE` — KIND is process_safety,
  marine_loading, storage, transport or environmental.
- `efsafety list [--plant CODE] [--kind KIND] [--status STATUS]`,
  `efsafety show CODE`.
- `efsafety status CODE draft|active|suspended|expired|withdrawn
  [--on DATE]` — approval is second-person and refused after expiry.
- `efsafety report [--as-of DATE] [--within-days N]` — safety cases
  expired or expiring and catalysts past replacement due; exits `1`
  when any stand.
- `efintensity add CODE --plant CODE --period YYYY-MM
  --production-tonnes N --renewable-energy-mwh N
  --grid-energy-mwh N --hydrogen-tonnes N --co2-captured-tonnes N
  --co2-emitted-tonnes N` — one live record per plant-month;
  production may not exceed nameplate over the month.
- `efintensity list [--plant CODE] [--period YYYY-MM]
  [--status STATUS]`, `efintensity show CODE` — specific energy,
  renewable share and carbon intensity derived exactly.
- `efintensity status CODE recorded|verified|void [--on DATE]` —
  verification is second-person and only after the month closes;
  only verified records snapshot onto shipments.
- `efintensity report [--plant CODE] [--as-of DATE]` — verified
  production and production-weighted carbon; exits `1` on a
  verified record above the plant limit or design energy.
## Building retrofit and energy efficiency

- `rbbuilding add CODE --site SITE --name NAME --kind KIND
  --floor-area-m2 N --year-built YYYY --baseline-energy-kwh KWH
  --baseline-year YYYY --heating-fuel FUEL` — KIND is office,
  retail, warehouse, school, hospital, residential, industrial,
  mixed_use or other; FUEL is gas, electric, oil, district_heat,
  heat_pump, biomass or other.
- `rbbuilding list [--site SITE] [--status STATUS] [--kind KIND]`,
  `rbbuilding show CODE` — baseline intensity, verified audits,
  committed/verified saving and net invested money included.
- `rbbuilding status CODE draft|active|suspended|retired [--on DATE]`
  — retirement is refused while a package is open.
- `rbbuilding report [--site SITE] [--as-of DATE]` — portfolio
  baseline, verified saving, net investment and comfort load;
  exits `1` on an unaudited active building, negative verified
  saving or severe complaints open past two weeks.
- `rbaudit add CODE --building CODE --audit-level LEVEL --auditor NAME
  --audited-on DATE --baseline-kwh KWH
  --recommended-saving-percent PCT --cost-usd AMOUNT` — LEVEL is
  walkthrough, detailed or investment_grade.
- `rbaudit list [--building CODE] [--status STATUS]
  [--audit-level LEVEL]`, `rbaudit show CODE`.
- `rbaudit status CODE recorded|verified|void [--on DATE]` —
  verification is second-person; only verified audits anchor
  measures.
- `rbmeasure add CODE --building CODE [--audit CODE] --kind KIND
  --name NAME --est-cost-usd AMOUNT --est-annual-saving-kwh KWH
  --lifetime-years N` — KIND is insulation, glazing, lighting,
  hvac, heat_pump, controls, roof, solar_pv, battery, ventilation,
  hot_water or other; estimated saving may not exceed the building
  baseline and a cited audit must be verified for that building.
- `rbmeasure list [--building CODE] [--status STATUS] [--kind KIND]`,
  `rbmeasure show CODE` — saving share and cost per annual kWh
  saved included.
- `rbmeasure status CODE
  proposed|approved|rejected|installed|superseded [--on DATE]` —
  approval/rejection is second-person; `installed` is refused by
  hand and earned only through a verified installation.
- `rbpackage add CODE --building CODE --name NAME
  --target-saving-percent PCT --budget-usd AMOUNT`.
- `rbpackage list [--building CODE] [--status STATUS]`,
  `rbpackage show CODE` — bundled measures, estimated cost/saving,
  budget headroom and target position included.
- `rbpackage measure-add CODE --measure CODE --sequence N`,
  `rbpackage measure-remove CODE --measure CODE` — draft packages
  only; measures must be approved and belong to the building.
- `rbpackage status CODE
  draft|approved|in_progress|completed|cancelled [--on DATE]` —
  approval is second-person and refused when estimates exceed the
  budget or fall short of the target; completion only through a
  verified installation.
- `rbinstall add CODE --package CODE --contractor CODE
  --starts-on DATE --ends-on DATE` — contractor must be active with
  insurance covering the start; one live installation per package.
- `rbinstall list [--package CODE] [--contractor CODE]
  [--status STATUS]`, `rbinstall show CODE`.
- `rbinstall progress CODE --measures-completed N` — in-progress
  only, never beyond the bundle, never backwards.
- `rbinstall status CODE
  planned|in_progress|completed|verified|cancelled [--on DATE]
  [--actual-cost-usd AMOUNT]` — completion needs every measure and
  the actual cost; verification is second-person and completes the
  package and installs its measures in the same transaction.
- `rbmv add CODE --building CODE [--package CODE] --method METHOD
  --period-start DATE --period-end DATE --baseline-kwh KWH
  --actual-kwh KWH [--adjustment-kwh KWH]` — METHOD is
  ipmvp_option_a, ipmvp_option_b, ipmvp_option_c, ipmvp_option_d,
  deemed or metered; a cited package must be completed.
- `rbmv list [--building CODE] [--package CODE] [--status STATUS]
  [--method METHOD]`, `rbmv show CODE` — derived saving (negative
  stays negative), annualised saving and realisation against the
  package estimate included.
- `rbmv status CODE recorded|verified|void [--on DATE]` —
  verification is second-person, dated no earlier than period end.
- `rbmv report [--building CODE] [--as-of DATE]` — verified saving
  and realisation; exits `1` on negative saving or realisation
  below 80% of estimate.
- `rbincentive add CODE --building CODE [--package CODE]
  --programme NAME --kind KIND --applied-usd AMOUNT
  --applied-on DATE` — KIND is grant, rebate, tax_credit, loan or
  subsidy.
- `rbincentive list [--building CODE] [--status STATUS]
  [--kind KIND]`, `rbincentive show CODE`.
- `rbincentive status CODE applied|approved|paid|rejected|expired
  [--on DATE] [--approved-usd AMOUNT] [--paid-usd AMOUNT]` —
  approval is second-person and capped at the amount applied for;
  payment is capped at the amount approved.
- `rbepc add CODE --building CODE --contractor CODE
  --guaranteed-annual-saving-kwh KWH --annual-fee-usd AMOUNT
  --starts-on DATE --ends-on DATE` — the guarantee may not exceed
  the building baseline.
- `rbepc list [--building CODE] [--contractor CODE] [--status STATUS]`,
  `rbepc show CODE` — verified saving inside the term included.
- `rbepc status CODE draft|active|suspended|expired|terminated` —
  activation is refused while another active EPC overlaps the
  building.
- `rbepc report [--as-of DATE]` — guarantees prorated to date
  against verified saving; exits `1` while any contract is behind.
- `rbcomfort add CODE --building CODE --category CATEGORY
  --severity low|medium|high|critical --reported-on DATE
  --description TEXT` — CATEGORY is too_hot, too_cold, draught,
  humidity, noise, air_quality or other.
- `rbcomfort list [--building CODE] [--status STATUS]
  [--category CATEGORY] [--severity SEVERITY]`,
  `rbcomfort show CODE`.
- `rbcomfort status CODE open|investigating|resolved|closed
  [--on DATE] [--resolution TEXT]` — resolution is second-person
  and requires the resolution text.
- `rbcomfort report [--building CODE] [--as-of DATE]` — open
  complaints by category/severity with ageing; exits `1` while any
  is stale past thirty days.
## Carbon capture, transport and storage (CCUS)

- `ccusunit add CODE --site SITE --name NAME
  --technology amine|membrane|calcium_looping|oxy_fuel|direct_air|solid_sorbent
  --capacity-tonnes-per-day T --capture-target-percent PCT
  --min-load-percent PCT` — masses are exact grams behind the
  tonne flags; nothing is clamped.
- `ccusunit list [--site SITE] [--status STATUS]
  [--technology TECH]`, `ccusunit show CODE` — confirmed captured
  CO2, capture rate against target and solvent reorder count.
- `ccusunit status CODE draft|active|suspended|retired [--on DATE]`
  — retirement is refused while solvent stocks, draft records or
  transport routes are live.
- `ccusunit report [--site SITE] [--as-of DATE]` — capture rate
  against target by unit; exits `1` on a below-target active unit
  or a stock at/below reorder.
- `ccussolvent add CODE --unit CODE --name NAME
  --kind amine_solvent|solid_sorbent|activated_carbon|membrane_module|catalyst
  --capacity-tonnes T --reorder-tonnes T --cost-usd-per-tonne USD`.
- `ccussolvent list [--unit CODE] [--status STATUS] [--kind KIND]`,
  `ccussolvent show CODE` — fill, reorder flag and exact value.
- `ccussolvent status CODE planned|active|maintenance|retired` — a
  stock holding solvent or with draft moves cannot retire.
- `ccussolventmove add CODE --stock CODE
  --kind receipt|consume|reclaim|dispose --quantity-tonnes T
  --occurred-on DATE`.
- `ccussolventmove list [--stock CODE] [--unit CODE]
  [--status STATUS] [--kind KIND]`, `ccussolventmove show CODE`.
- `ccussolventmove status CODE draft|confirmed|void [--on DATE]` —
  confirmation is second-person and moves on-hand grams exactly;
  overfill and underflow are refused whole.
- `ccuscapture add CODE --unit CODE --period-on DATE
  --flue-tonnes T --captured-tonnes T --energy-kwh KWH
  --solvent-tonnes T` — captured may not exceed flue-gas CO2 or the
  unit's daily design capacity; one record per unit per day.
- `ccuscapture list [--unit CODE] [--status STATUS]`,
  `ccuscapture show CODE` — capture rate, utilisation and energy
  per tonne derived.
- `ccuscapture status CODE draft|confirmed|locked [--on DATE]` —
  confirmation is second-person.
- `ccusstorage add CODE --site SITE --name NAME
  --geology saline_aquifer|depleted_gas|depleted_oil|basalt|coal_seam
  --capacity-tonnes T --max-injection-tonnes-per-day T
  --max-pressure-bar BAR --permit-expires-on DATE`.
- `ccusstorage list [--site SITE] [--status STATUS]
  [--geology GEO]`, `ccusstorage show CODE` — stored CO2 derived
  from confirmed injections minus leakage estimates, fill and
  headroom included.
- `ccusstorage status CODE draft|active|suspended|retired
  [--on DATE]` — activation past permit expiry is refused;
  retirement is refused while wells, monitors, routes or open
  leakage events are live.
- `ccusstorage report [--site SITE] [--as-of DATE]` — exits `1` on
  open major/critical leaks, pressure exceedances or overdue
  monitoring wells.
- `ccuswell add CODE --storage CODE --name NAME
  --max-rate-tonnes-per-day T --max-pressure-bar BAR --depth-m M` —
  rate and pressure may not exceed the storage caps.
- `ccuswell list [--storage CODE] [--status STATUS]`,
  `ccuswell show CODE`.
- `ccuswell status CODE planned|active|maintenance|retired` —
  active well rates may not sum beyond the storage injection cap.
- `ccusmonwell add CODE --storage CODE --name NAME
  --kind pressure|groundwater|soil_gas|temperature --depth-m M
  --sampling-interval-days N`.
- `ccusmonwell list [--storage CODE] [--status STATUS]
  [--kind KIND]`, `ccusmonwell show CODE` — last reading, next due
  date, overdue and pressure-exceedance flags.
- `ccusmonwell status CODE planned|active|maintenance|retired`.
- `ccusmonreading add CODE --well CODE --read-on DATE
  --pressure-bar BAR --co2-percent PCT --temperature-c C` — a
  reading above the storage pressure limit is flagged as
  evidence, not refused; one live reading per well per day.
- `ccusmonreading list [--well CODE] [--storage CODE]
  [--status STATUS]`, `ccusmonreading show CODE`.
- `ccusmonreading status CODE recorded|verified|void [--on DATE]`
  — verification is second-person.
- `ccusroute add CODE [--unit CODE] --storage CODE --name NAME
  --kind pipeline|ship|rail|truck --max-consignment-tonnes T
  --length-km KM --tariff-usd-per-tonne USD
  --loss-target-percent PCT`.
- `ccusroute list [--unit CODE] [--storage CODE] [--status STATUS]
  [--kind KIND]`, `ccusroute show CODE` — delivered CO2, loss
  against target and tariff value derived.
- `ccusroute status CODE planned|active|maintenance|retired`.
- `ccusroute report [--as-of DATE]` — exits `1` on above-target
  transport loss or rejected shipments.
- `ccusshipment add CODE --route CODE --quantity-tonnes T` — the
  consignment may not exceed the route maximum.
- `ccusshipment list [--route CODE] [--storage CODE]
  [--status STATUS]`, `ccusshipment show CODE`.
- `ccusshipment status CODE
  planned|dispatched|in_transit|delivered|rejected|cancelled
  [--on DATE] [--delivered-tonnes T]` — delivery records the exact
  delivered quantity, so loss is derived and never clamped.
- `ccusinjection add CODE --well CODE --injected-on DATE
  --quantity-tonnes T --pressure-bar BAR` — rate, well/storage
  pressure, permit window and remaining capacity are all checked;
  one injection per well per day.
- `ccusinjection list [--well CODE] [--storage CODE]
  [--status STATUS]`, `ccusinjection show CODE`.
- `ccusinjection status CODE draft|confirmed|locked [--on DATE]`
  — confirmation is second-person and re-checks every guard.
- `ccusleak add CODE --storage CODE
  --source injection_well|monitoring_well|caprock|pipeline|unknown
  --detected-on DATE --estimated-tonnes T
  --severity minor|major|critical` — the estimate may not exceed
  stored CO2 and deducts from it immediately.
- `ccusleak list [--storage CODE] [--status STATUS]
  [--severity SEV]`, `ccusleak show CODE`.
- `ccusleak status CODE
  reported|investigating|contained|remediated|closed [--on DATE]`
  — closing is second-person.
- `ccuscredit add CODE --kind credit|allowance --vintage-year YYYY
  --quantity-tonnes T --price-usd-per-tonne USD --issued-on DATE
  --expires-on DATE`.
- `ccuscredit list [--status STATUS] [--kind KIND]`,
  `ccuscredit show CODE` — available balance derived from
  confirmed surrender/sale moves, with exact value.
- `ccuscredit status CODE issued|active|suspended|cancelled` — a
  lot with confirmed or draft moves cannot cancel.
- `ccuscreditmove add CODE --credit CODE --kind surrender|sale
  --quantity-tonnes T --occurred-on DATE [--counterparty NAME]` —
  a sale needs a counterparty; moves stay inside the lot window.
- `ccuscreditmove list [--credit CODE] [--status STATUS]
  [--kind KIND]`, `ccuscreditmove show CODE`.
- `ccuscreditmove status CODE draft|confirmed|void [--on DATE]` —
  confirmation is second-person and balance-checked.
- `ccusmrv add CODE --storage CODE --period YYYY-MM
  --reported-injected-tonnes T --reported-leaked-tonnes T
  --tolerance-percent PCT [--verifier NAME]` — one live report per
  storage site and month; ledger figures and variance derived.
- `ccusmrv list [--storage CODE] [--status STATUS]`,
  `ccusmrv show CODE`.
- `ccusmrv status CODE draft|submitted|verified|rejected
  [--on DATE]` — verification is second-person, after period end,
  and refused while variance sits beyond tolerance.
- `ccuscredit report [--as-of DATE]` — credit balances, expiry and
  MRV variance; exits `1` on expired available balances or
  out-of-tolerance MRV reports.

## Battery second-life and repurposing

- `slpack add CODE --site SITE --source ev_fleet|stationary_storage|warranty_return|decommissioned_asset
  --chemistry lfp|nmc|nca|lmo|lead_acid --manufacturer NAME
  --original-capacity-kwh KWH --module-count N --received-on DATE
  --acquisition-cost-usd USD` — retired pack intake; health is
  never assumed from nameplate.
- `slpack list [--site SITE] [--status STATUS] [--chemistry CHEM]
  [--source SOURCE]`, `slpack show CODE` — latest verified grade,
  state of health and usable module capacity.
- `slpack status CODE received|quarantine|testing|graded|repurposing|repurposed|rejected|recycled`
  — grading, repurposing and recycling are gated on verified
  grades, placed modules and confirmed dispositions.
- `slpack report [--site SITE] [--as-of DATE]` — intake and
  grading position; exits `1` on ungraded packs or open critical
  incidents.
- `slgrade add CODE --pack CODE --assessed-on DATE
  --measured-capacity-kwh KWH --resistance-milliohm N
  --cycle-count N` — state of health and grade band (A at 80%,
  then 70/60/50, below that reject) are derived exactly; measured
  capacity may not exceed the pack original.
- `slgrade list [--pack CODE] [--status STATUS] [--grade GRADE]`,
  `slgrade show CODE`.
- `slgrade status CODE draft|verified|void [--on DATE]` —
  verification is second-person and moves the pack to graded, or
  rejected on a reject band.
- `slmodule add CODE --pack CODE --position N --nominal-kwh KWH` —
  modules harvest only from graded packs, bounded by module count
  and original capacity.
- `slmodule list [--pack CODE] [--status STATUS]`,
  `slmodule show CODE` — usable capacity and state of health from
  verified capacity tests only.
- `slmodule status CODE harvested|testing|passed|failed|allocated|installed|recycled`
  — passed and failed need verified test evidence; allocation and
  installation move through batches and deployments.
- `sltest add CODE --module CODE
  --kind capacity|impedance|insulation|self_discharge
  --tested-on DATE --measured VALUE --limit VALUE` — capacity is
  measured in kWh (milli-units are whole watt-hours); the pass/fail
  result is derived against the limit, one draft per kind.
- `sltest list [--module CODE] [--pack CODE] [--status STATUS]
  [--kind KIND]`, `sltest show CODE`.
- `sltest status CODE draft|verified|void [--on DATE]` —
  verification is second-person and settles the module; a capacity
  result fixes usable watt-hours.
- `slline add CODE --site SITE --name NAME
  --process disassembly|testing|reassembly|full
  --daily-capacity-modules N --min-grade A|B|C|D`.
- `slline list [--site SITE] [--status STATUS] [--process PROCESS]`,
  `slline show CODE`.
- `slline status CODE planned|active|maintenance|retired` — a line
  with open batches cannot retire.
- `slline report [--as-of DATE]` — line and batch production
  position; exits `1` on in-progress batches below target or open
  batches on a line in maintenance.
- `slbatch add CODE --line CODE --name NAME
  --application stationary_storage|backup_power|microgrid|ev_charging_buffer|telecom
  --target-capacity-kwh KWH --min-soh-percent PCT` — batches need
  an active line.
- `slbatch list [--line CODE] [--status STATUS]
  [--application APP]`, `slbatch show CODE` — allocated modules,
  usable capacity and target position.
- `slbatch module-add CODE --module CODE [--allocated-on DATE]` —
  only passed modules at or above the batch minimum state of
  health, from packs at or above the line minimum grade.
- `slbatch module-remove CODE --module CODE` — releases the
  module back to passed.
- `slbatch status CODE planned|in_progress|completed|certified|cancelled [--on DATE]`
  — completion needs allocated usable capacity at target,
  certification is second-person, cancelling releases modules.
- `sldeployment add CODE --batch CODE --site SITE --customer NAME
  --contracted-capacity-kwh KWH [--installed-on DATE]` — only
  certified batches deploy, contracted capacity within verified
  usable capacity, one live deployment per batch.
- `sldeployment list [--batch CODE] [--site SITE]
  [--status STATUS]`, `sldeployment show CODE`.
- `sldeployment status CODE planned|active|suspended|decommissioned|returned [--on DATE]`
  — activation installs the modules and is refused while a
  critical incident is open.
- `sldeployment report [--as-of DATE]` — deployment, contract and
  warranty position; exits `1` on expired-but-live cover, open
  claims or open critical incidents.
- `slcontract add CODE --deployment CODE --kind sale|lease
  --counterparty NAME --starts-on DATE --ends-on DATE
  --price-usd USD [--deposit-usd USD]` — lease price is monthly
  and value is price times whole months; live contracts may not
  overlap on one deployment.
- `slcontract list [--deployment CODE] [--status STATUS]
  [--kind KIND]`, `slcontract show CODE`.
- `slcontract status CODE draft|active|suspended|expired|terminated`.
- `slwarranty add CODE --deployment CODE --provider NAME
  --starts-on DATE --ends-on DATE --coverage-percent PCT
  --capacity-floor-percent PCT --claim-limit-usd USD` — live
  warranties may not overlap on one deployment.
- `slwarranty list [--deployment CODE] [--status STATUS]`,
  `slwarranty show CODE` — paid and remaining claim limit.
- `slwarranty status CODE draft|active|suspended|expired|terminated`.
- `slclaim add CODE --warranty CODE
  --kind capacity_shortfall|defect|safety --claimed-on DATE
  --measured-soh-percent PCT --claimed-usd USD` — capacity claims
  must measure below the warranted floor; claims stay inside the
  warranty window and remaining limit.
- `slclaim list [--warranty CODE] [--deployment CODE]
  [--status STATUS] [--kind KIND]`, `slclaim show CODE`.
- `slclaim status CODE reported|under_review|approved|rejected|paid|closed [--on DATE]`
  — decisions are second-person; payment consumes the limit.
- `slincident add CODE [--pack CODE] [--deployment CODE]
  --kind thermal|swelling|leak|short_circuit|fire|mechanical
  --severity minor|major|critical --detected-on DATE` — exactly
  one of pack or deployment.
- `slincident list [--pack CODE] [--deployment CODE]
  [--status STATUS] [--severity SEVERITY] [--kind KIND]`,
  `slincident show CODE`.
- `slincident status CODE reported|investigating|contained|resolved|closed [--on DATE]`
  — closing is second-person.
- `sldisposition add CODE --pack CODE
  --method recycling|energy_recovery|hazardous_disposal
  --occurred-on DATE --mass-kg KG --recovered-percent PCT
  --proceeds-usd USD --cost-usd USD` — only recycling recovers
  material.
- `sldisposition list [--pack CODE] [--status STATUS]
  [--method METHOD]`, `sldisposition show CODE` — recovered mass
  and net proceeds derived.
- `sldisposition status CODE draft|confirmed|void [--on DATE]` —
  confirmation is second-person and recycles the pack and its
  unplaced modules.
## Small modular reactors (SMR)

- `smrmodule add CODE --site SITE --name NAME
  --technology pwr|bwr|msr|htgr|sfr|lfr --thermal-kw KW
  --electric-kw KW --design-life-years N --refuel-interval-days N` —
  electric power may not exceed thermal; efficiency is derived.
- `smrmodule list [--site SITE] [--status STATUS]
  [--technology TECH]`, `smrmodule show CODE` — live cores, fuel,
  licences, open outages, overdue safety tests and confirmed
  generation with capacity factor.
- `smrmodule status CODE
  planned|commissioning|operating|shutdown|retired [--on DATE]` —
  operation needs an active operating licence covering the day;
  retirement is refused while cores, fuel, outages or licences live.
- `smrmodule report [--site SITE] [--as-of DATE]` — generation and
  capacity factor by module; exits `1` on an operating module
  without a covering licence or confirmed generation, or overdue
  safety tests.
- `smrlicence add CODE --module CODE
  --kind operating|fuel_handling|waste_storage|decommissioning
  --regulator NAME --issued-on DATE --expires-on DATE`.
- `smrlicence list [--module CODE] [--status STATUS] [--kind KIND]`,
  `smrlicence show CODE` — validity and days to expiry derived.
- `smrlicence status CODE draft|active|suspended|expired|revoked
  [--on DATE]` — activation is second-person, inside the licence
  window, and may not overlap another active licence of the kind;
  expiry only once the window has run out.
- `smrcore add CODE --module CODE --cycle-number N
  --target-burnup-mwd-per-tonne N` — one core per module and cycle.
- `smrcore list [--module CODE] [--status STATUS]`,
  `smrcore show CODE` — in-core assemblies, heavy metal and mean
  burnup against target.
- `smrcore status CODE planned|loaded|operating|discharged
  [--on DATE]` — one loaded/operating core per module; discharge
  needs every assembly out of the core.
- `smrfuel add CODE --module CODE --enrichment-percent PCT
  --heavy-metal-kg KG [--decay-heat-kw KW]` — enrichment is capped
  at 20% (HALEU), never clamped.
- `smrfuel list [--module CODE] [--core CODE] [--cask CODE]
  [--status STATUS]`, `smrfuel show CODE`.
- `smrfuel status CODE fresh|in_core|spent|in_cask|disposed
  [--core CODE] [--cask CODE] [--position POS]
  [--burnup-mwd-per-tonne N]` — loading needs a loaded/operating
  core of the same module at a free position; discharge records a
  burnup that may not go backwards; casking re-checks cask capacity
  and decay-heat limit whole.
- `smrfuel report [--as-of DATE]` — assemblies by state, live cores
  and cask fill; exits `1` on a full or heat-limited loading cask,
  or spent fuel with no loading cask.
- `smroutage add CODE --module CODE
  --kind refuelling|maintenance|forced|regulatory
  --starts-on DATE --ends-on DATE` — live outages on one module may
  not overlap; touching windows are fine.
- `smroutage list [--module CODE] [--status STATUS] [--kind KIND]`,
  `smroutage show CODE`.
- `smroutage status CODE
  planned|approved|in_progress|completed|cancelled [--on DATE]` —
  approval is second-person; completion records the actual end.
- `smrsafety add CODE --module CODE
  --system reactor_trip|containment|emergency_cooling|diesel_generator|ventilation|fire_protection
  --criterion TEXT --interval-days N --due-on DATE` — one scheduled
  test per module and system.
- `smrsafety list [--module CODE] [--status STATUS]
  [--system SYSTEM]`, `smrsafety show CODE` — overdue days and next
  due date derived.
- `smrsafety status CODE scheduled|passed|failed|cancelled
  [--on DATE]` — the result is recorded second-person.
- `smrsafety report [--as-of DATE]` — overdue/failed tests,
  radiation exceedances and licences expiring within ninety days;
  exits `1` on any of them.
- `smrradmon add CODE --module CODE --name NAME
  --kind area|stack|liquid_effluent|groundwater
  --limit-micro-sv-per-hour N --sampling-interval-days N`.
- `smrradmon list [--module CODE] [--status STATUS] [--kind KIND]`,
  `smrradmon show CODE` — last reading, next due, overdue flag and
  exceedance count.
- `smrradmon status CODE planned|active|maintenance|retired` — a
  monitor with unverified readings cannot retire.
- `smrrad add CODE --monitor CODE --read-on DATE
  --dose-rate-micro-sv-per-hour N` — one live reading per monitor
  per day; above the limit is flagged, not refused.
- `smrrad list [--monitor CODE] [--module CODE] [--status STATUS]`,
  `smrrad show CODE`.
- `smrrad status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `smrcask add CODE --module CODE --name NAME
  --kind dry_storage|transport --capacity-assemblies N
  --heat-limit-kw KW`.
- `smrcask list [--module CODE] [--status STATUS] [--kind KIND]`,
  `smrcask show CODE` — loaded assemblies, decay heat and fill
  derived from the fuel register.
- `smrcask status CODE
  planned|loading|sealed|stored|shipped|disposed [--on DATE]
  [--destination NAME]` — sealing is second-person and needs an
  assembly; shipping needs a destination.
- `smrshift add CODE --module CODE --operator NAME
  --role senior_operator|reactor_operator|shift_technical_advisor
  --starts-at TIMESTAMP --ends-at TIMESTAMP
  --licence-expires-on DATE` — at most sixteen hours, the operator
  licence must cover the shift, and live shifts may not overlap
  for one operator.
- `smrshift list [--module CODE] [--operator NAME]
  [--status STATUS] [--role ROLE]`, `smrshift show CODE`.
- `smrshift status CODE planned|completed|cancelled [--on DATE]` —
  completion only once the shift has ended.
- `smrgen add CODE --module CODE --period-on DATE
  --generated-kwh KWH --exported-kwh KWH` — exported may not exceed
  generated, and generated may not exceed one day at electric
  power; one record per module per day.
- `smrgen list [--module CODE] [--status STATUS]`,
  `smrgen show CODE` — house load, export share and capacity
  factor derived.
- `smrgen status CODE draft|confirmed|locked [--on DATE]` —
  confirmation is second-person.
## Hydrogen pipeline and salt-cavern network

- `h2pipeline add CODE --site SITE --name NAME
  --design-pressure-bar BAR --max-flow-kg-per-day KG --length-km KM
  --linepack-capacity-kg KG --linepack-min-kg KG
  --linepack-max-kg KG --min-purity-percent PCT --max-oxygen-ppm PPM`
  — design envelope, linepack band and gas-quality specification.
- `h2pipeline list [--site SITE] [--status STATUS]`,
  `h2pipeline show CODE` — segment cover, firm-booked share, latest
  verified linepack band and purity specification position.
- `h2pipeline status CODE draft|active|suspended|retired
  [--on DATE]` — retirement refused while segments, compressors,
  caverns or bookings are live.
- `h2pipeline report [--site SITE] [--as-of DATE]` — exits `1` on
  out-of-band linepack, off-spec purity or serious open leaks.
- `h2segment add CODE --pipeline CODE --name NAME --from-node NODE
  --to-node NODE --length-km KM --diameter-mm MM
  --max-pressure-bar BAR --max-flow-kg-per-day KG --material KIND`
  — pressure and flow bounded by the pipeline design envelope.
- `h2segment list [--pipeline CODE] [--status STATUS]
  [--material KIND]`, `h2segment show CODE`.
- `h2segment status CODE planned|active|maintenance|retired` —
  activation needs an active pipeline; retirement refused while
  leaks are open or compressors live on the segment.
- `h2compressor add CODE --pipeline CODE [--segment CODE]
  --name NAME --rated-power-kw KW --max-discharge-bar BAR
  --max-flow-kg-per-day KG --efficiency-percent PCT` — discharge
  bounded by design pressure; segment must sit on the pipeline.
- `h2compressor list [--pipeline CODE] [--segment CODE]
  [--status STATUS]`, `h2compressor show CODE`.
- `h2compressor status CODE planned|active|maintenance|retired`.
- `h2cavern add CODE --site SITE [--pipeline CODE] --name NAME
  --working-capacity-kg KG --cushion-kg KG
  --max-injection-kg-per-day KG --max-withdrawal-kg-per-day KG
  --min-pressure-bar BAR --max-pressure-bar BAR --depth-m M`.
- `h2cavern list [--site SITE] [--pipeline CODE] [--status STATUS]`,
  `h2cavern show CODE` — inventory derived from confirmed moves
  minus leakage, working inventory above cushion, fill.
- `h2cavern status CODE draft|active|suspended|retired [--on DATE]`
  — retirement refused with draft moves, open leaks or working
  inventory remaining.
- `h2cavern report [--site SITE] [--as-of DATE]` — exits `1` on an
  active cavern below cushion or serious open leaks.
- `h2cavernmove add CODE --cavern CODE
  --kind injection|withdrawal --quantity-kg KG --occurred-on DATE
  --pressure-bar BAR` — rate cap, pressure window, cushion and
  capacity checked at add and again at confirmation.
- `h2cavernmove list [--cavern CODE] [--status STATUS]
  [--kind KIND]`, `h2cavernmove show CODE`.
- `h2cavernmove status CODE draft|confirmed|locked [--on DATE]` —
  confirmation is second-person.
- `h2linepack add CODE --pipeline CODE --recorded-on DATE
  --quantity-kg KG --avg-pressure-bar BAR --temperature-c C` — one
  live record per pipeline per day; above capacity refused, outside
  the operating band flagged.
- `h2linepack list [--pipeline CODE] [--status STATUS]`,
  `h2linepack show CODE`.
- `h2linepack status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `h2purity add CODE --pipeline CODE [--segment CODE]
  --sampled-on DATE --purity-percent PCT --oxygen-ppm PPM
  --water-ppm PPM` — judged against the pipeline specification;
  off-spec samples are flagged, never clamped.
- `h2purity list [--pipeline CODE] [--segment CODE]
  [--status STATUS]`, `h2purity show CODE`.
- `h2purity status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `h2booking add CODE --pipeline CODE --shipper NAME
  --kind firm|interruptible --capacity-kg-per-day KG
  --starts-on DATE --ends-on DATE --tariff-usd-per-tonne USD` —
  contract value derived from capacity, days and tariff.
- `h2booking list [--pipeline CODE] [--shipper NAME]
  [--status STATUS] [--kind KIND]`, `h2booking show CODE`.
- `h2booking status CODE draft|active|suspended|expired|terminated`
  — firm activation refused while overlapping firm capacity would
  oversell the pipeline cap; expiry only after the end date.
- `h2booking report [--as-of DATE]` — booking value, nomination
  cover and expiry; exits `1` on a booking expiring within 30 days
  with nominations still open.
- `h2nomination add CODE --booking CODE --gas-day DATE
  --quantity-kg KG --entry-point NODE --exit-point NODE` — gas day
  inside the booking period, quantity inside booked capacity.
- `h2nomination list [--booking CODE] [--pipeline CODE]
  [--status STATUS]`, `h2nomination show CODE`.
- `h2nomination status CODE
  draft|submitted|confirmed|rejected|cancelled [--on DATE]` —
  decision is second-person, not after the gas day; confirmation
  re-checks booking-day and pipeline-day confirmed totals.
- `h2leak add CODE [--segment CODE] [--cavern CODE] --source KIND
  --detected-on DATE --estimated-kg KG --severity KIND` — exactly
  one target; estimate bounded by linepack capacity or cavern
  inventory, and subtracted from cavern inventory from report.
- `h2leak list [--segment CODE] [--cavern CODE] [--status STATUS]
  [--severity KIND]`, `h2leak show CODE`.
- `h2leak status CODE
  reported|investigating|contained|remediated|closed [--on DATE]`
  — closing is second-person.

## Virtual power plant aggregation

- `vppportfolio add CODE --site SITE --name NAME --market-zone ZONE
  --kind residential|commercial|industrial|mixed
  --target-capacity-kw KW --max-capacity-kw KW
  --response-time-seconds SECONDS --availability-target-percent PCT`
  — aggregation envelope; maximum may not sit below target.
- `vppportfolio list [--site SITE] [--status STATUS] [--kind KIND]
  [--market-zone ZONE]`, `vppportfolio show CODE` — active enrolled
  capacity and energy, target and maximum cover, open and failed
  dispatch signals, dispatch success, latest verified baseline.
- `vppportfolio status CODE draft|active|suspended|retired
  [--on DATE]` — retirement refused while enrollments, dispatch
  signals, market bids or settlements are still open.
- `vppportfolio report [--site SITE] [--as-of DATE]` — exits `1`
  when an active portfolio is below target capacity or has a
  failed dispatch signal.
- `vppenrollment add CODE --portfolio CODE --asset CODE
  --contracted-power-kw KW [--contracted-energy-kwh KWH]
  --starts-on DATE --ends-on DATE` — contracted power bounded by
  the asset rating and the portfolio maximum; contracted energy
  applies to batteries only and is bounded by their capacity;
  one live enrollment per asset per portfolio over a window.
- `vppenrollment list [--portfolio CODE] [--asset CODE]
  [--status STATUS]`, `vppenrollment show CODE` — asset and
  portfolio shares and contracted duration derived.
- `vppenrollment status CODE
  pending|active|suspended|withdrawn|expired` — activation needs
  an active portfolio and an operating asset, and neither the
  asset's active contracted total nor the portfolio maximum may
  be oversold; expiry only after the end date.
- `vppdispatch add CODE --portfolio CODE
  --kind discharge|charge|curtail|load_increase|load_decrease|frequency_response
  --dispatch-on DATE --start-minute MINUTE --duration-minutes MINUTES
  --requested-power-kw KW` — requested power, with overlapping
  open signals, bounded by active enrolled capacity on the day.
- `vppdispatch list [--portfolio CODE] [--status STATUS]
  [--kind KIND]`, `vppdispatch show CODE` — requested share,
  performance, shortfall and response against the latest verified
  baseline derived; over-delivery reports above 100%.
- `vppdispatch status CODE
  issued|acknowledged|completed|failed|cancelled [--on DATE]
  [--delivered-power-kw KW] [--delivered-energy-kwh KWH]` —
  completion is second-person, needs delivered power and energy,
  and delivered energy may not exceed delivered power over the
  window exactly.
- `vppdispatch report [--as-of DATE]` — exits `1` on performance
  below a portfolio availability target, failed signals, or open
  signals past their dispatch day.
- `vppbid add CODE --portfolio CODE
  --market day_ahead|intraday|balancing|capacity|ancillary
  --delivery-on DATE --start-minute MINUTE --duration-minutes MINUTES
  --offered-power-kw KW --price-usd-per-kwh USD` — offered power
  bounded by active enrolled capacity on the delivery day.
- `vppbid list [--portfolio CODE] [--status STATUS]
  [--market KIND]`, `vppbid show CODE` — offered and accepted
  energy and exact value, acceptance share derived.
- `vppbid status CODE draft|submitted|accepted|rejected|cancelled
  [--on DATE] [--accepted-power-kw KW]` — submission needs an
  active portfolio and may not oversell the window with other
  submitted or accepted bids; acceptance and rejection are
  second-person, dated no later than delivery, and accepted
  power may not exceed the offer.
- `vppbid report [--as-of DATE]` — exits `1` on accepted bids
  past delivery with no settled settlement, or settlements still
  open past their period end.
- `vppbaseline add CODE --portfolio CODE --baseline-on DATE
  --method average_10_day|weather_adjusted|meter_before_after|control_group
  --baseline-power-kw KW --sample-count COUNT
  --confidence-percent PCT` — one live baseline per portfolio per
  day, bounded by the portfolio maximum; the 10-day method needs
  at least ten samples; low confidence is flagged, not refused.
- `vppbaseline list [--portfolio CODE] [--status STATUS]
  [--method KIND]`, `vppbaseline show CODE` — completed signals
  and response against baseline on the day derived.
- `vppbaseline status CODE recorded|verified|void [--on DATE]` —
  verification is second-person, not before the baseline day.
- `vppavailability add CODE --enrollment CODE --declared-on DATE
  --available-power-kw KW [--available-energy-kwh KWH]` — one live
  declaration per enrollment per day, inside the enrollment
  window, never above contracted power or energy; derating is
  recorded exactly.
- `vppavailability list [--enrollment CODE] [--portfolio CODE]
  [--status STATUS]`, `vppavailability show CODE` — availability
  share and derated watts derived.
- `vppavailability status CODE recorded|verified|void
  [--on DATE]` — verification is second-person.
- `vppavailability report [--as-of DATE]` — exits `1` on verified
  availability below a portfolio target, or declarations still
  unverified past their declared day.
- `vppsettlement add CODE --portfolio CODE --period-start DATE
  --period-end DATE --delivered-energy-kwh KWH
  --energy-price-usd-per-kwh USD --capacity-payment-usd USD
  [--penalty-usd USD]` — delivered energy may not exceed
  completed dispatch energy in the period, and the penalty may
  not exceed the gross.
- `vppsettlement list [--portfolio CODE] [--status STATUS]`,
  `vppsettlement show CODE` — energy, gross and net cents derived
  exactly, half-up once, against dispatched energy in period.
- `vppsettlement status CODE draft|confirmed|settled|void
  [--on DATE]` — confirmation is second-person, no earlier than
  period end, with no overlapping live settlement; settling is a
  further second-person step against the confirmer.
## Peer-to-peer energy trading communities

- `p2pcommunity add CODE --site SITE --name NAME
  --pricing-model midpoint|seller|buyer
  --floor-price-usd-per-kwh USD --ceiling-price-usd-per-kwh USD
  --platform-fee-percent PCT --max-members N` — the market
  boundary: clearing model, price band, fee (at most 20%) and
  member cap.
- `p2pcommunity list [--site SITE] [--status STATUS]
  [--pricing-model MODEL]`, `p2pcommunity show CODE` — derived
  member, order, trade, unpaid and dispute totals.
- `p2pcommunity status CODE draft|active|suspended|retired
  [--on DATE]` — retirement refused while members, live orders,
  unpaid settlements or open disputes remain.
- `p2pcommunity report [--community CODE] [--as-of DATE]` —
  traded volume at volume-weighted price, paid/fee/unpaid/overdue
  money and open disputes; exits `1` on concern.
- `p2pmember add CODE --community CODE --name NAME
  --kind household|business|community
  --role prosumer|consumer|producer --credit-limit-usd USD` —
  producer-only members carry no buying credit; names are unique
  per community while live and the member cap is enforced.
- `p2pmember list [--community CODE] [--status STATUS]
  [--role ROLE] [--kind KIND]`, `p2pmember show CODE`.
- `p2pmember status CODE invited|active|suspended|left [--on DATE]`
  — activation needs an active community; leaving is refused
  while orders, unpaid settlements or disputes are live.
- `p2pmember statement [--community CODE] [--as-of DATE]` —
  bought/sold energy, paid/received/unpaid/overdue money and
  credit exposure; exits `1` on concern.
- `p2pmeter add CODE --member CODE --name NAME
  --direction import|export|bidirectional --capacity-kw KW` —
  direction must fit the member role.
- `p2pmeter list [--member CODE] [--community CODE]
  [--status STATUS] [--direction DIR]`, `p2pmeter show CODE`.
- `p2pmeter status CODE planned|active|maintenance|retired
  [--on DATE]` — one active meter per covered direction
  (bidirectional covers both); a meter backing open orders may
  not leave service.
- `p2pprice add CODE --community CODE --effective-on DATE
  --reference-price-usd-per-kwh USD --source NAME` — the
  reference must sit inside the community band.
- `p2pprice list [--community CODE] [--status STATUS]`,
  `p2pprice show CODE` — band position derived.
- `p2pprice status CODE draft|confirmed|locked [--on DATE]` —
  confirmation is second-person, one confirmed reference per
  community per day.
- `p2poffer add CODE --member CODE --delivery-on DATE
  --start-hour H --end-hour H --quantity-kwh KWH
  --min-quantity-kwh KWH --price-usd-per-kwh USD` and
  `p2pbid add CODE --member CODE --delivery-on DATE
  --start-hour H --end-hour H --quantity-kwh KWH
  --min-quantity-kwh KWH --price-usd-per-kwh USD` — price inside
  the band, role allows the side; deviation from the latest
  confirmed reference is derived on show.
- `p2poffer list [--member CODE] [--community CODE]
  [--status STATUS]`, `p2poffer show CODE`, and the same for
  `p2pbid list [--member CODE] [--community CODE]
  [--status STATUS]`, `p2pbid show CODE` — filled and remaining
  quantity derived from matched trades.
- `p2poffer status CODE draft|open|cancelled|expired [--on DATE]`
  and `p2pbid status CODE draft|open|cancelled|expired
  [--on DATE]` — opening re-checks active member/community,
  covering meter capacity in the window and, for bids, credit
  exposure; `filled` is reached only through matching.
- `p2ptrade match PREFIX --community CODE --delivery-on DATE` —
  one atomic run: bids in price order take the cheapest
  compatible offers (different member, overlapping window, bid at
  or above offer, both minimums respected) at the community
  pricing model, creating `PREFIX-001` trades.
- `p2ptrade list [--community CODE] [--seller CODE]
  [--buyer CODE] [--status STATUS]`, `p2ptrade show CODE`.
- `p2ptrade status CODE matched|delivered|cancelled [--on DATE]
  [--delivered-kwh KWH]` — delivery is metered, never above the
  matched quantity, shortfall derived; cancellation is
  second-person and reopens filled orders.
- `p2psettlement add CODE --trade CODE --due-on DATE` — amount
  and platform fee derived exactly from delivered energy; one
  live settlement per trade.
- `p2psettlement list [--trade CODE] [--community CODE]
  [--buyer CODE] [--seller CODE] [--status STATUS]`,
  `p2psettlement show CODE`.
- `p2psettlement status CODE draft|issued|paid|void [--on DATE]`
  — issuing and paying are second-person and blocked by an open
  dispute.
- `p2pdispute add CODE --trade CODE
  --kind shortfall|price|metering|other --claimed-usd USD` —
  the claim may not exceed the trade value.
- `p2pdispute list [--trade CODE] [--community CODE]
  [--status STATUS] [--kind KIND]`, `p2pdispute show CODE`.
- `p2pdispute status CODE open|investigating|resolved|rejected
  [--on DATE] [--resolution-usd USD]` — deciding is
  second-person; resolution may not exceed the claim and a
  rejection resolves at zero.
## Floating solar (FPV)

- `fpvreservoir add CODE --site SITE --name NAME --kind KIND
  --surface-area-m2 M2 --max-coverage-percent PCT --min-level-m M
  --max-level-m M --max-depth-m M` — coverage cap and the
  water-level band moorings are designed for.
- `fpvreservoir list [--site SITE] [--status STATUS] [--kind KIND]`,
  `fpvreservoir show CODE` — footprint cover against the cap,
  active rated power, latest verified level band position.
- `fpvreservoir status CODE draft|active|suspended|retired
  [--on DATE]` — retirement refused while arrays or boats are live.
- `fpvreservoir report [--site SITE] [--as-of DATE]` — exits `1` on
  a verified level outside its band or serious open biofouling.
- `fpvarray add CODE --reservoir CODE --name NAME
  --module-count N --module-rated-w W --float-count N
  --footprint-m2 M2 --tilt-deg DEG --azimuth-deg DEG` — rated
  power derived from modules; footprint refused whole past the
  reservoir coverage cap.
- `fpvarray list [--reservoir CODE] [--status STATUS]`,
  `fpvarray show CODE` — inverter cover, active moorings and load,
  confirmed generation.
- `fpvarray status CODE planned|active|maintenance|retired` —
  activation needs an active reservoir and an active mooring;
  retirement refused with live moorings/inverters, open
  biofouling or planned trips.
- `fpvarray report [--reservoir CODE] [--as-of DATE]` — exits `1`
  on an active array unmoored, without inverter cover, or with
  serious open biofouling.
- `fpvmooring add CODE --array CODE --kind KIND --anchor-type KIND
  --rated-load-kn KN --line-length-m M` — anchor/elastic lines
  shorter than the maximum depth are refused.
- `fpvmooring list [--array CODE] [--status STATUS] [--kind KIND]`,
  `fpvmooring show CODE` — latest verified inspection result,
  tension share and wear.
- `fpvmooring status CODE planned|active|maintenance|retired`.
- `fpvinverter add CODE --array CODE --name NAME
  --rated-power-kw KW --max-dc-voltage-v V
  --efficiency-percent PCT --platform KIND` — total inverter
  capacity may not exceed the array DC rating.
- `fpvinverter list [--array CODE] [--status STATUS]
  [--platform KIND]`, `fpvinverter show CODE`.
- `fpvinverter status CODE planned|active|maintenance|retired` —
  activation needs an active array.
- `fpvlevel add CODE --reservoir CODE --recorded-on DATE
  --level-m M --temperature-c C` — one live record per reservoir
  per day; outside the band is flagged, never clamped.
- `fpvlevel list [--reservoir CODE] [--status STATUS]`,
  `fpvlevel show CODE` — band position and change against the
  previous verified level.
- `fpvlevel status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `fpvfouling add CODE --array CODE --observed-on DATE --kind KIND
  --coverage-percent PCT --severity KIND` — algae/biofouling case
  with derived fouled area.
- `fpvfouling list [--array CODE] [--reservoir CODE]
  [--status STATUS] [--severity KIND]`, `fpvfouling show CODE`.
- `fpvfouling status CODE
  reported|investigating|cleaning|cleared|closed [--on DATE]` —
  closing is second-person; a completed cleaning trip clears a
  case in cleaning.
- `fpvinspect add CODE --mooring CODE --inspected-on DATE
  --tension-kn KN --wear-percent PCT --result pass|fail` — tension
  past the rated load is flagged, never refused.
- `fpvinspect list [--mooring CODE] [--array CODE]
  [--status STATUS] [--result RESULT]`, `fpvinspect show CODE`.
- `fpvinspect status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `fpvboat add CODE --reservoir CODE --name NAME --kind KIND
  --crew-capacity N --max-wave-m M` — maintenance boat with crew
  and wave-height limits.
- `fpvboat list [--reservoir CODE] [--status STATUS] [--kind KIND]`,
  `fpvboat show CODE`.
- `fpvboat status CODE planned|active|maintenance|retired` —
  activation needs an active reservoir; retirement refused with
  planned trips.
- `fpvtrip add CODE --boat CODE [--array CODE]
  [--biofouling CODE] --purpose KIND --trip-on DATE
  --crew-count N --wave-m M` — crew/wave limits refused whole;
  one live trip per boat per day; only a cleaning trip names a
  biofouling case, which must be in cleaning.
- `fpvtrip list [--boat CODE] [--array CODE] [--status STATUS]
  [--purpose KIND]`, `fpvtrip show CODE`.
- `fpvtrip status CODE planned|completed|cancelled [--on DATE]` —
  completion is second-person and clears its biofouling case in
  the same transaction.
- `fpvgen add CODE --array CODE --period-on DATE
  --generated-kwh KWH --exported-kwh KWH --irradiation-wh-m2 WH` —
  exported may not exceed generated, generated may not exceed one
  day at array rating; one record per array per day.
- `fpvgen list [--array CODE] [--reservoir CODE] [--status STATUS]`,
  `fpvgen show CODE` — capacity factor, specific yield and
  performance ratio derived.
- `fpvgen status CODE draft|confirmed|locked [--on DATE]` —
  confirmation is second-person.
- `fpvgen report [--array CODE] [--from DATE] [--to DATE]` —
  confirmed generation and capacity factor; exits `1` while
  drafts are unconfirmed.

## Solar desalination and water-energy

- `desplant add CODE --site SITE --name NAME --kind KIND
  --feed-source SOURCE --design-capacity-m3-day M3
  --recovery-target-percent PCT --sec-target-kwh-m3 KWH
  --max-brine-salinity-mg-l MG` — feed source must suit the
  technology; recovery target capped at 95%.
- `desplant list [--site SITE] [--status STATUS] [--kind KIND]`,
  `desplant show CODE` — train cover, intake/outfall capacity,
  storage fill, contracted share, verified quality failures.
- `desplant status CODE draft|active|suspended|retired [--on DATE]`
  — retirement refused while gear or offtakes are live.
- `desplant report [--site SITE] [--as-of DATE]` — exits `1` on
  verified product-quality failures or an active plant with no
  active train.
- `destrain add CODE --plant CODE --name NAME --kind KIND
  --capacity-m3-day M3 --vessel-count N --max-pressure-bar BAR` —
  live train capacity may not exceed plant design capacity.
- `destrain list|show`, `destrain status
  planned|active|maintenance|retired` — activation needs an active
  plant; retirement refused with live membrane sets.
- `desmembrane add CODE --train CODE --kind KIND --element-count N
  --area-m2 M2 --installed-on DATE --design-life-months N
  --max-pressure-bar BAR` — pressure rating may not exceed the
  train's; replacement date derives from design life.
- `desmembrane list|show`, `desmembrane status
  planned|active|maintenance|retired` — activation needs an active
  train; retirement refused with open cleanings.
- `desclean add CODE --membrane CODE --kind KIND --planned-on DATE
  [--chemical NAME]` — CIP/chemical cleanings name the chemical.
- `desclean list|show`, `desclean status
  planned|in_progress|completed|cancelled [--on DATE]
  [--flux-recovery-percent PCT]` — completion is second-person
  with measured flux recovery.
- `desintake add CODE --plant CODE --name NAME --kind KIND
  --max-flow-m3-day M3 --screen-mm MM --depth-m M` — live intake
  flow bounded at four times design capacity.
- `desintake list|show`, `desintake status
  planned|active|maintenance|retired`.
- `desoutfall add CODE --plant CODE --name NAME --kind KIND
  --max-brine-m3-day M3 --diffuser-ports N --min-dilution X` —
  only diffusers carry ports; live brine capacity bounded at
  twice design capacity.
- `desoutfall list|show`, `desoutfall status
  planned|active|maintenance|retired`.
- `desbrine add CODE --plant CODE --outfall CODE --disposed-on DATE
  --volume-m3 M3 --salinity-mg-l MG --temperature-c C` — the day
  total per outfall is refused whole past its rating; salinity
  past the plant cap is flagged, never clamped.
- `desbrine list|show`, `desbrine status recorded|verified|void
  [--on DATE]` — verification is second-person.
- `destank add CODE --plant CODE --name NAME --kind KIND
  --capacity-m3 M3`, `destank list|show`, `destank status
  planned|active|maintenance|retired` — a tank holding water or
  draft moves cannot retire.
- `destankmove add CODE --tank CODE --kind fill|draw
  --quantity-m3 M3 --occurred-on DATE`, `destankmove list|show`,
  `destankmove status draft|confirmed|void [--on DATE]` — the
  level changes only on second-person confirmation, refused
  whole past capacity or below empty.
- `deslink add CODE --plant CODE --name NAME --source SOURCE
  --contracted-power-kw KW --max-daily-energy-kwh KWH` — the daily
  cap may not exceed one day at contracted power.
- `deslink list|show`, `deslink status
  planned|active|maintenance|retired`.
- `desprod add CODE --plant CODE [--train CODE]
  [--energy-link CODE] --period-on DATE --feed-m3 M3
  --permeate-m3 M3 --brine-m3 M3 --energy-kwh KWH
  --renewable-kwh KWH` — permeate plus brine may not exceed feed,
  permeate is bounded by train/plant capacity and energy by the
  link cap; one record per plant/train per day.
- `desprod list|show` — recovery, specific energy and renewable
  share derived against plant targets.
- `desprod status draft|confirmed|locked [--on DATE]` —
  confirmation is second-person.
- `desprod report [--plant CODE] [--from DATE] [--to DATE]` —
  exits `1` on drafts, days over the SEC target or under the
  recovery target.
- `desquality add CODE --plant CODE --point POINT --sampled-on DATE
  --tds-mg-l MG --ph PH --turbidity-ntu NTU --chlorine-mg-l MG` —
  product-water limits are a derived flag; feed/brine carry none.
- `desquality list|show`, `desquality status recorded|verified|void
  [--on DATE]` — verification is second-person.
- `desofftake add CODE --plant CODE --buyer NAME --kind KIND
  --contracted-m3-day M3 --price-usd-per-m3 USD --starts-on DATE
  --ends-on DATE` — no overlapping contract for one buyer and no
  contracting past design capacity in a window.
- `desofftake list|show`, `desofftake status
  draft|active|suspended|expired|terminated`.
- `desofftake report [--plant CODE] [--as-of DATE]` — exits `1`
  on an active offtake with no confirmed delivery.
- `desdelivery add CODE --offtake CODE --delivered-on DATE
  --volume-m3 M3` — inside the contract window, the day total
  refused whole past the contracted rate; amount derives from
  volume and price.
- `desdelivery list|show`, `desdelivery status
  draft|confirmed|void [--on DATE]` — confirmation is
  second-person.
## Geothermal direct-use heat

- `ghwell add CODE --site SITE --name NAME --kind production|reinjection|observation
  --depth-m M --wellhead-temp-c C --design-return-c C --max-flow-kg-s KG` —
  thermal capacity derives from flow, specific heat and design drop;
  production wellheads below 30 C are refused.
- `ghwell list [--site SITE] [--status STATUS] [--kind KIND]`, `ghwell show CODE`.
- `ghwell status CODE planned|active|maintenance|retired` — retirement
  refused with live exchangers.
- `ghwell report [--site SITE] [--as-of DATE]` — capacity, exchanger
  cover and serious scaling; exits `1` on concern.
- `ghexchanger add CODE --well CODE --name NAME --kind KIND
  --rated-thermal-kw KW --primary-in-c C --primary-out-c C
  --secondary-in-c C --secondary-out-c C --approach-c C
  --efficiency-percent PCT` — approach must hold at both ends and
  total rating may not exceed derived well capacity.
- `ghexchanger list [--well CODE] [--site SITE] [--status STATUS]
  [--kind KIND]`, `ghexchanger show CODE`.
- `ghexchanger status CODE planned|active|maintenance|retired` —
  activation needs an active production well.
- `ghload add CODE --exchanger CODE --name NAME
  --kind greenhouse|aquaculture|bathing|district_heating|process|snow_melting
  --cascade-order N --design-supply-c C --design-return-c C
  --min-supply-c C --peak-thermal-kw KW` — one live load per cascade
  order, temperatures falling down the chain.
- `ghload list [--exchanger CODE] [--well CODE] [--site SITE]
  [--status STATUS] [--kind KIND]`, `ghload show CODE`.
- `ghload status CODE draft|active|suspended|retired` — activation
  needs an active exchanger; retirement refused with live contracts
  or cascade links.
- `ghload report [--exchanger CODE] [--as-of DATE]` — cascade chain
  and confirmed heat by kind; exits `1` on a broken chain.
- `ghcascade add CODE --upstream CODE --downstream CODE
  --transfer-temp-c C --max-flow-kg-s KG` — same exchanger, order
  rising, transfer temperature between return and supply.
- `ghcascade list [--upstream CODE] [--downstream CODE]
  [--exchanger CODE] [--status STATUS]`, `ghcascade show CODE`.
- `ghcascade status CODE planned|active|maintenance|retired` —
  activation needs both loads active.
- `ghcontract add CODE --load CODE --customer NAME --starts-on DATE
  --ends-on DATE --contracted-thermal-kw KW --price-usd-per-kwh USD
  --min-take-percent PCT` — overlapping reservations may not exceed
  the load peak; minimum take derives from power, term and share.
- `ghcontract list [--load CODE] [--exchanger CODE] [--status STATUS]
  [--customer NAME]`, `ghcontract show CODE`.
- `ghcontract status CODE draft|active|suspended|expired|terminated`.
- `ghcontract report [--load CODE] [--as-of DATE]` — confirmed heat,
  value and minimum-take position; exits `1` on drafts or shortfall.
- `ghdelivery add CODE --contract CODE --period-on DATE --heat-kwh KWH
  --supply-c C --return-c C --flow-kg-s KG` — one record per contract
  per day, bounded by one day at contracted power; below-minimum
  supply is flagged, never clamped.
- `ghdelivery list [--contract CODE] [--load CODE] [--status STATUS]`,
  `ghdelivery show CODE`.
- `ghdelivery status CODE draft|confirmed|locked [--on DATE]` —
  confirmation is second-person.
- `ghreinject add CODE --well CODE --source-well CODE
  --recorded-on DATE --volume-m3 M3 --temp-c C --pressure-bar BAR` —
  reinjection well and production source on one site, one live
  record per well per day.
- `ghreinject list [--well CODE] [--source-well CODE] [--site SITE]
  [--status STATUS]`, `ghreinject show CODE`.
- `ghreinject status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `ghscaling add CODE --well CODE [--exchanger CODE] --sampled-on DATE
  --silica-mg-l MG --calcium-mg-l MG --alkalinity-mg-l MG --ph PH
  --scaling-index INDEX --inhibitor-dose-mg-l MG` — risk band and
  recommended action derive from the saturation index.
- `ghscaling list [--well CODE] [--exchanger CODE] [--site SITE]
  [--status STATUS]`, `ghscaling show CODE`.
- `ghscaling status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `ghscaling report [--site SITE] [--as-of DATE]` — scaling
  surveillance and verified reinjection; exits `1` on high risk or
  stale samples.
## Wind turbine blade repair and life extension

- `blade add CODE --asset ASSET --position 1|2|3 --serial SERIAL
  --model MODEL --length-m M --root-diameter-m M --mass-kg KG
  --design-life-years N --installed-on DATE` — one live blade per
  rotor position on a wind-turbine asset; design end derives from
  installation plus design life.
- `blade list [--asset CODE] [--site SITE] [--status STATUS]`,
  `blade show CODE` — open/serious damage, latest verified
  inspection, live LEP, latest life recommendation, extended end,
  repair spend.
- `blade status CODE planned|active|maintenance|retired` —
  retirement refused with open damage, open repair jobs or an
  active warranty.
- `blade report [--site SITE] [--as-of DATE]` — exits `1` on
  serious or overdue open damage, an active blade never inspected
  or past its extended end.
- `bladeinspect add CODE --blade CODE --method
  drone|rope|platform|ground|internal --inspected-on DATE
  --inspector NAME --coverage-percent PCT --findings-count N
  --wind-ms MS --crew-count N` — drone flights above 15 m/s and
  lone rope workers are refused; coverage is never clamped.
- `bladeinspect list [--blade CODE] [--method KIND]
  [--status STATUS]`, `bladeinspect show CODE`.
- `bladeinspect status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `bladedamage add CODE --blade CODE [--inspection CODE]
  --damage-class KIND --severity minor|moderate|major|critical
  --radial-m M --length-m M --width-m M --reported-on DATE
  --due-on DATE` — classes from leading-edge erosion to root
  inserts; damage past the blade tip is refused, and damage raised
  from an inspection needs that inspection verified on the blade.
- `bladedamage list [--blade CODE] [--damage-class KIND]
  [--severity KIND] [--status STATUS]`, `bladedamage show CODE` —
  radial share, area, jobs and repair spend.
- `bladedamage status CODE
  reported|assessed|planned|repaired|deferred|closed [--on DATE]`
  — repaired only by completing a repair job; closing is
  second-person behind a completed job.
- `repaircampaign add CODE --site SITE --name NAME --kind
  repair|leading_edge|life_extension|mixed --contractor NAME
  --starts-on DATE --ends-on DATE --budget-usd USD`.
- `repaircampaign list [--site SITE] [--kind KIND]
  [--status STATUS]`, `repaircampaign show CODE` — spend, headroom
  and over-budget derive from completed jobs.
- `repaircampaign status CODE
  planned|approved|in_progress|completed|cancelled [--on DATE]` —
  approval is second-person; completion needs no open jobs.
- `repaircampaign report [--site SITE] [--as-of DATE]` — exits `1`
  on an over-budget or late-open campaign.
- `repairjob add CODE --campaign CODE --damage CODE --technique
  KIND --planned-start-on DATE --planned-end-on DATE
  --estimated-usd USD` — inside the campaign window and site, one
  open job per damage case; joining moves assessed damage to
  planned.
- `repairjob list [--campaign CODE] [--damage CODE] [--blade CODE]
  [--status STATUS]`, `repairjob show CODE`.
- `repairjob status CODE planned|in_progress|completed|cancelled
  [--on DATE] [--actual-usd USD] [--downtime-h H]` — completion
  needs the actual cost and moves its damage to repaired in the
  same transaction; cancelling defers the damage.
- `bladelep add CODE --blade CODE --product
  tape|coating|shell|paint|film --applied-on DATE --coverage-m M
  --thickness-mm MM --warranty-months N` — leading-edge protection
  coverage past the tip refused; one live LEP per blade.
- `bladelep list [--blade CODE] [--product KIND] [--status STATUS]`,
  `bladelep show CODE` — coverage share and warranty end.
- `bladelep status CODE applied|verified|removed|void [--on DATE]`
  — verification is second-person.
- `bladelife add CODE --blade CODE --assessed-on DATE --method KIND
  --remaining-years Y --extension-years Y --confidence-percent PCT
  --recommendation extend|monitor|repair|retire|repower` — only an
  extend recommendation carries extension years, never past the
  remaining life assessed, and never over open critical damage.
- `bladelife list [--blade CODE] [--recommendation KIND]
  [--status STATUS]`, `bladelife show CODE` — design and extended
  end dates.
- `bladelife status CODE draft|confirmed|locked|void [--on DATE]` —
  confirmation is second-person and moves the blade's extended end.
- `bladelife report [--site SITE] [--as-of DATE]` — five-year
  design-life horizon; exits `1` past extended end or ending
  inside the horizon unassessed.
- `bladewarranty add CODE --blade CODE --provider NAME --kind
  blade|leading_edge|repair|full_service --starts-on DATE
  --ends-on DATE --limit-usd USD --deductible-usd USD` — live
  windows of one kind on one blade may not overlap.
- `bladewarranty list [--blade CODE] [--kind KIND]
  [--status STATUS]`, `bladewarranty show CODE` — settled total,
  remaining limit, open claims.
- `bladewarranty status CODE
  draft|active|suspended|expired|terminated` — ending refused
  with open claims.
- `bladewarranty report [--as-of DATE]` — exits `1` on cover
  expiring within a year with claims still open.
- `bladeclaim add CODE --warranty CODE [--damage CODE]
  --claimed-usd USD --reported-on DATE` — inside the warranty
  window and remaining limit, refused whole past either.
- `bladeclaim list [--warranty CODE] [--blade CODE]
  [--status STATUS]`, `bladeclaim show CODE`.
- `bladeclaim status CODE
  reported|submitted|approved|rejected|settled|withdrawn
  [--on DATE] [--amount-usd USD]` — approval and settlement are
  second-person; approved never exceeds claimed, settled never
  exceeds approved or the warranty limit.

## BESS fire safety

- `bfenclosure add CODE --asset ASSET --name NAME
  --chemistry lfp|nmc|nca|lto|sodium_ion --rack-count N
  --capacity-kwh KWH --separation-m M --fire-rating-minutes N
  --commissioned-on DATE` — one containerised battery unit on a
  battery asset; capacity past the asset refused, not clamped.
- `bfenclosure list [--asset CODE] [--site SITE]
  [--chemistry CHEMISTRY] [--status STATUS]`,
  `bfenclosure show CODE` — active suppression, unverified and
  critical thermal events, gas exceedances, open incidents,
  latest insurance and drill.
- `bfenclosure status CODE planned|active|maintenance|retired` —
  retiring refused under live suppression, open incidents or
  unverified thermal events.
- `bfenclosure report [--site SITE] [--as-of DATE]` — exits `1`
  on an active enclosure unprotected, suppression test overdue,
  open incidents, verified gas exceedances, insurance overdue or
  no completed drill inside a year.
- `bfsuppression add CODE --enclosure CODE
  --kind clean_agent|aerosol|water_mist|co2|dry_chemical
  --agent-kg KG --coverage-percent PCT --discharge-seconds N
  --installed-on DATE --last-test-on DATE` — coverage past 100%
  refused; one live system of a kind per enclosure; next test
  derives twelve months from the last.
- `bfsuppression list [--enclosure CODE] [--kind KIND]
  [--status STATUS]`, `bfsuppression show CODE`.
- `bfsuppression status CODE draft|active|suspended|retired`.
- `bfthermal add CODE --enclosure CODE
  --source cell_sensor|bms|thermal_camera|gas_sensor|manual
  --detected-on DATE --rack-ref REF --peak-temp-c C
  --rise-c-min C --severity minor|major|critical` —
  classification (watch/alarm/runaway) derives from peak and
  rise; severity below the derived floor refused.
- `bfthermal list [--enclosure CODE] [--source SOURCE]
  [--severity SEVERITY] [--status STATUS]`, `bfthermal show CODE`.
- `bfthermal status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `bfgas add CODE --enclosure CODE
  --gas hydrogen|carbon_monoxide|hydrogen_fluoride|voc|methane
  --sensor SENSOR --sampled-on DATE --concentration-ppm N
  --threshold-ppm N` — exceedance and threshold ratio derive;
  one live reading per sensor, gas and day.
- `bfgas list [--enclosure CODE] [--gas GAS] [--status STATUS]`,
  `bfgas show CODE`.
- `bfgas status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `bfdrill add CODE --enclosure CODE
  --kind evacuation|suppression|isolation|thermal
  --scheduled-on DATE --participants N --duration-minutes N
  --evacuation-seconds N --outcome pass|partial|fail` — an
  evacuation drill records its evacuation time, never past the
  drill duration.
- `bfdrill list [--enclosure CODE] [--kind KIND]
  [--status STATUS]`, `bfdrill show CODE`.
- `bfdrill status CODE planned|completed|cancelled [--on DATE]` —
  completion is second-person.
- `bfincident add CODE --enclosure CODE [--thermal-event CODE]
  --occurred-on DATE
  --cause cell_failure|cooling_failure|electrical|external|maintenance|unknown
  --severity minor|major|critical --damage-usd USD
  --downtime-h H` — the thermal event must belong to the same
  enclosure and predate the incident.
- `bfincident list [--enclosure CODE] [--cause CAUSE]
  [--severity SEVERITY] [--status STATUS]`,
  `bfincident show CODE`.
- `bfincident status CODE reported|investigating|closed
  [--on DATE]` — closing is second-person.
- `bfincident report [--as-of DATE]` — exits `1` while any
  incident is open; stale past ninety days, by cause.
- `bfinsurance add CODE --enclosure CODE --insurer NAME
  --inspected-on DATE --score-percent PCT --findings-count N
  --critical-count N --premium-usd USD` — critical findings never
  past total; score below the insurable floor flagged; next due
  derives twelve months out.
- `bfinsurance list [--enclosure CODE] [--status STATUS]`,
  `bfinsurance show CODE`.
- `bfinsurance status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.

## Grid interconnection queue

- `ixrequest add CODE --site SITE --applicant NAME
  --technology solar|wind|storage|hybrid|hydro|geothermal|other
  --capacity-kw KW --export-kw KW --voltage-kv KV --poi NAME
  --cluster NAME --submitted-on DATE --target-cod-on DATE` — export
  above nameplate refused, never clamped; one live request per
  site/cluster/point of interconnection.
- `ixrequest list [--site SITE] [--cluster NAME] [--status STATUS]
  [--technology KIND]`, `ixrequest show CODE` — derived queue
  position and export queued ahead within the cluster, study,
  deposit, upgrade and milestone totals.
- `ixrequest status CODE
  draft|submitted|in_study|agreement|connected|withdrawn|rejected`
  — submitted needs a paid application deposit, in_study a
  feasibility study, agreement an executed agreement, connected no
  open milestones or upgrades; withdrawn only via `ixwithdrawal`.
- `ixrequest report [--site SITE] [--cluster NAME] [--as-of DATE]`
  — queued requests (submitted, in study, agreement) with derived
  positions, overdue deposits/milestones, stale studies and
  withdrawn requests still holding paid deposits; exits `1` on any
  concern. Queue position and `export_ahead_w` are per cluster:
  both restart when the cluster changes, and export ahead counts
  only the export queued in front within that cluster. An item due
  on the `--as-of` day is not yet overdue. `--site` resolves and an
  unknown site is `site_not_found` (exit `1`); `--cluster` is a
  free-form label, so an unmatched cluster is an empty queue, not
  an error. Both filters also scope the withdrawn-deposits-held
  concern (`withdrawn_holding_deposits`, `withdrawn_held_cents`).

Worked example:

```console
$ solvara --db fleet.db --actor ops.lead site add SOL-01 --name Field --kind solar --grid-limit-kw 10000
$ solvara --db fleet.db --actor ops.lead ixrequest add IX-01 --site SOL-01 --applicant Acme --technology solar --capacity-kw 5000 --export-kw 4500 --voltage-kv 33 --poi NorthGate --cluster C1 --submitted-on 2026-01-05 --target-cod-on 2027-06-01
$ solvara --db fleet.db --actor ops.lead ixdeposit add DEP-01 --request IX-01 --kind application --amount-usd 10000 --due-on 2026-01-20
$ solvara --db fleet.db --actor ops.lead ixdeposit status DEP-01 paid --on 2026-01-15
$ solvara --db fleet.db --actor ops.lead ixrequest status IX-01 submitted
$ solvara --db fleet.db ixrequest report --cluster C1 --as-of 2026-02-01
```

The report answers clean (exit `0`): `IX-01` is position 1 in `C1`
with `export_ahead_w: 0` and `queued_export_w: 4500000`. Add a
second submitted request in `C1` and it takes position 2 with
4500000 W ahead of it; the same request in a new cluster `C2`
starts again at position 1.
- `ixstudy add CODE --request CODE
  --kind feasibility|system_impact|facilities --started-on DATE
  --due-on DATE --cost-usd USD [--estimated-upgrade-usd USD]
  [--max-export-kw KW]` — studies open in order: system-impact
  after feasibility, facilities after system-impact, each
  completed or waived; max export never above the request.
- `ixstudy list [--request CODE] [--kind KIND] [--status STATUS]`,
  `ixstudy show CODE`.
- `ixstudy status CODE planned|in_progress|completed|waived|cancelled
  [--on DATE]` — completion is second-person and dated.
- `ixdeposit add CODE --request CODE
  --kind application|study|security --amount-usd USD --due-on DATE`.
- `ixdeposit list [--request CODE] [--kind KIND] [--status STATUS]`,
  `ixdeposit show CODE`.
- `ixdeposit status CODE due|paid|refunded|forfeited|waived
  [--on DATE]` — waive, refund and forfeit are second-person.
- `ixupgrade add CODE --request CODE
  --kind network|distribution|protection|metering|communications
  --name NAME --estimated-usd USD --share-percent PCT
  --responsible applicant|utility|shared` — share and responsible
  party must agree (100/0/between).
- `ixupgrade list [--request CODE] [--kind KIND] [--status STATUS]`,
  `ixupgrade show CODE` — applicant share of estimate and actual.
- `ixupgrade status CODE planned|in_progress|completed|cancelled
  [--on DATE] [--actual-usd USD]` — completion records the actual.
- `ixagreement add CODE --request CODE
  --kind interconnection|facilities_service|engineering_procurement
  --signed-on DATE --effective-on DATE --expires-on DATE
  --export-limit-kw KW` — limit never above the requested export.
- `ixagreement list [--request CODE] [--kind KIND]
  [--status STATUS]`, `ixagreement show CODE`.
- `ixagreement status CODE draft|executed|suspended|expired|terminated`
  — execution needs a completed facilities study, no open studies,
  no due deposits, and moves the request to agreement atomically.
- `ixmilestone add CODE --request CODE
  --kind site_control|permits|equipment|construction|commissioning|commercial_operation
  --due-on DATE` — one live milestone per kind per request.
- `ixmilestone list [--request CODE] [--kind KIND]
  [--status STATUS]`, `ixmilestone show CODE`.
- `ixmilestone status CODE pending|completed|missed|waived
  [--on DATE]` — completion is second-person; early is allowed.
- `ixwithdrawal add CODE --request CODE --requested-on DATE
  --reason TEXT --refund-usd USD` — refund never above paid
  deposits still held.
- `ixwithdrawal list [--request CODE] [--status STATUS]`,
  `ixwithdrawal show CODE`.
- `ixwithdrawal status CODE requested|approved|rejected|processed
  [--on DATE]` — decision is second-person; approval withdraws the
  request and frees its queue position in the same transaction.

## Reports, transfer, health, users

- `report site --site SITE --from TIMESTAMP --to TIMESTAMP` — generation,
  export, import, capacity factor, rated-weighted availability
  (unplanned outages), specific yield, open faults/work; exits `1`
  when metering is partial.
- `report fleet --from TIMESTAMP --to TIMESTAMP`
- `report asset --asset ASSET --from TIMESTAMP --to TIMESTAMP` —
  availability, downtime, MTBF/MTTR, estimated lost energy, faults
  and open work for one asset; exits `1` while an outage is open.
- `report outages --from TIMESTAMP --to TIMESTAMP [--site SITE]` —
  outage Pareto by cause and asset with clipped overlap seconds and
  estimated lost energy (planned outages excluded from loss).
- `report reconciliation [--site SITE]` — settlement totals by status
  and every settlement with line discrepancies or finalized-but-
  unbilled money; exits `1` when problems exist.
- `export PATH` — JSON export of every table (0600) with a SHA-256
  checksum of the tables payload.
- `verify PATH` — validate an export without importing: schema,
  checksum, unknown/missing/mistyped fields, duplicate ids/codes;
  exits `1` when invalid.
- `import PATH [--dry-run]` — checksum verified when present; row
  types validated against the schema; one transaction, savepoint per
  row; row failures are reported by table/row and the answer is
  partial (exit `1`); unknown tables/fields, schema and checksum
  mismatches are refused (exit `2`). `--dry-run` performs the import
  and rolls it back.
- `backup PATH` — SQLite backup file (0600).
- `backup-drill PATH [--checksum SHA256] [--expect-schema N]
  [--allow-drift] [--strict]` — prove a backup restores without
  restoring it: the file is copied byte for byte into a scratch
  database in a temporary directory (the copy `restore` would
  make), then checked — integrity, foreign keys, schema version,
  registered table set, migration of an older backup to the
  current schema in scratch — and compared with the live database
  manifest (table set, per-table row counts in `counts` /
  `live_counts` / `mismatched_tables`, canonical contents checksum
  in `manifest_checksum` / `live_manifest_checksum`, schema
  objects). The payload names every check with its scope:
  `backup`-scope failures (corrupt, foreign-key violations,
  unsupported schema, dropped/extra registered tables, a
  `--checksum` or `--expect-schema` mismatch) always exit `1`;
  `live`-scope differences (schema, table set, counts, checksum,
  objects versus the live database as it stands now) exit `1` by
  default and are reported as `drift` without failing under
  `--allow-drift`, which is how a scheduled drill of last night's
  backup against today's fleet should run. Warnings (backup file
  permissions looser than 0600, a non-empty `-wal`/`-journal`
  sidecar the backup file does not include) exit `1` only with
  `--strict`, as in `health`. A missing file, a non-SQLite file,
  the live database itself, or a malformed `--checksum` /
  `--expect-schema` is a typed error (exit `2`:
  `backup_not_found`, `backup_unreadable`,
  `backup_is_live_database`, `bad_checksum`,
  `invalid_expected_schema`). The live database and the backup
  file are never written; the scratch directory is always removed
  (`scratch_removed`). A read, like `verify` and `health` — not
  admin-only like `restore` and `import`. Record the file SHA-256
  when a backup is taken (`file_sha256` in the payload, or
  `sha256sum`) and pass it back as `--checksum` to prove the file
  drilled is the file that was written.
- `restore PATH --to TARGET [--force]` — integrity- and schema-checked.
- `health [--strict]` — named checks (integrity, foreign keys,
  schema, journal, freelist, audit trail, disk headroom, database
  file, WAL, pragma state, tracked error reports) plus row counts;
  exit `1` when degraded, or on warnings too with `--strict`.
- `metrics` — operating sites/assets, rated watts, open faults/work,
  active permits, readings, finalized settlements, audit entries.
- `user add CODE --name NAME --role admin|operator|viewer` — the first
  user must be an admin; afterwards only admins manage users, viewers
  are read-only, and mutation actors must be active users.
- `user list`, `user status CODE active|disabled` — the last active
  admin cannot be disabled.

Set `SOLVARA_LOG=json` for structured JSON lifecycle records per
command on stderr (`command_started` + finished `command` sharing a
`command_id`, with outcome, status and duration); failures also
write a tracked error report beside the database (`<db>.errors/`,
named as `error_report` in the error payload). See
[observability](observability.md).

## Corporate renewable PPA procurement

- `cppabuyer add CODE --name NAME --sector SECTOR --region REGION
  --annual-load-kwh KWH --target-cfe-percent PCT --target-year YEAR`
  — corporate buyer with a 24/7 carbon-free-energy target.
- `cppabuyer list [--status STATUS] [--sector SECTOR]`,
  `cppabuyer show CODE`.
- `cppabuyer status CODE draft|active|suspended|retired` — retirement
  is refused under live contracts.
- `cppabuyer report [--as-of DATE]` — portfolio CFE against targets;
  exits `1` when an active buyer is below target or uncovered. The
  two flags are distinct: an active buyer with no active contract
  is `uncovered` with a null `cfe_bp` (there is nothing to score),
  while a covered buyer whose verified hours land under target is
  `below_target` with `cfe_gap_bp` saying by how much. Draft buyers
  flag neither.
- `cppacontract add CODE --buyer BUYER --seller NAME
  --kind physical|virtual --technology TECH --region REGION
  --signed-on DATE --starts-on DATE --ends-on DATE --capacity-kw KW
  --annual-volume-kwh KWH --price-usd-per-kwh PRICE
  --escalation-percent PCT [--rec-included]
  [--additionality-required]` — physical delivery must land in the
  buyer's region; annual volume may not exceed a year at capacity.
- `cppacontract list [--buyer BUYER] [--status STATUS] [--kind KIND]
  [--technology TECH]`, `cppacontract show CODE`.
- `cppacontract status CODE draft|active|suspended|expired|terminated`
  — activation needs an active buyer and, when promised, verified
  additionality evidence.
- `cppacontract report [--buyer BUYER] [--as-of DATE]` — CFE, REC and
  settlement position; exits `1` on draft settlements awaiting
  confirmation (`draft_pending`) or silent active contracts
  (`silent`: active with no verified hours yet). A draft contract
  is never silent. `--buyer` resolves: an unknown buyer is
  `corporate_buyer_not_found` (exit `1`), while a known buyer with
  no contracts is an empty, clean report.

Worked example — a buyer activated before any contract is signed:

```console
$ solvara --db fleet.db --actor ops.lead cppabuyer add BUY-01 --name Acme --sector technology --region ERCOT --annual-load-kwh 100000 --target-cfe-percent 90 --target-year 2030
$ solvara --db fleet.db --actor ops.lead cppabuyer status BUY-01 active
$ solvara --db fleet.db cppabuyer report --as-of 2027-01-01
```

The report exits `1` with `uncovered_count: 1`,
`below_target_count: 0` and `cfe_bp: null` for `BUY-01`. Once a
contract is active but no hour has verified, the portfolio report
clears and `cppacontract report` exits `1` on `silent: true`
instead; verified hours matched at 2500 of 3000 kWh of load read
`cfe_bp: 8333`, below the 9000 target, and the portfolio concern
returns as `below_target`.
- `cppahour add CODE --contract CONTRACT --hour-start TIMESTAMP
  --load-kwh KWH --generation-kwh KWH` — one clock hour of load and
  contracted generation; matched energy derives as the lesser.
- `cppahour list [--contract CONTRACT] [--status STATUS]`,
  `cppahour show CODE`.
- `cppahour status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `cppaevidence add CODE --contract CONTRACT --kind KIND
  --project-cod-on DATE --reference REF` — additionality evidence;
  new-build/repowering/financial-close dates may not precede signing.
- `cppaevidence list [--contract CONTRACT] [--status STATUS]
  [--kind KIND]`, `cppaevidence show CODE`.
- `cppaevidence status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `cpparec add CODE --contract CONTRACT --registry REGISTRY
  --serial-start N --serial-end N --vintage-year YEAR
  --issued-on DATE` — REC serial block, one certificate per MWh;
  serials may not overlap a live block in the registry.
- `cpparec list [--contract CONTRACT] [--status STATUS]
  [--registry REGISTRY]`, `cpparec show CODE`.
- `cpparec status CODE issued|held|retired|cancelled|expired
  [--on DATE]` — retirement is second-person and capped at verified
  generation.
- `cppasettle add CODE --contract CONTRACT --period-start DATE
  --period-end DATE --market-price-usd-per-kwh PRICE --due-on DATE`
  — physical settles at strike, virtual settles strike less market
  (signed) over verified hours; periods may not overlap.
- `cppasettle list [--contract CONTRACT] [--status STATUS]`,
  `cppasettle show CODE`.
- `cppasettle status CODE draft|confirmed|settled|void [--on DATE]` —
  confirmation is second-person.

## Solar/wind hybrid co-location

- `hybplant add CODE --site SITE --name NAME --poi-name POI
  --interconnection-limit-kw KW --allocation-method METHOD` —
  co-located plant behind one point of interconnection on a hybrid
  site; the limit may not exceed the site grid limit, and one live
  plant stands per site. Methods: `pro_rata`, `priority_solar`,
  `priority_wind`, `equal`.
- `hybplant list [--site SITE] [--status STATUS]
  [--allocation-method METHOD]`, `hybplant show CODE` — nameplate
  by technology, oversizing and verified clipping derive from
  active components and verified intervals.
- `hybplant status CODE draft|active|suspended|retired` —
  activation needs an operating site, active solar and wind
  components, and a limit no larger than active nameplate;
  retirement is refused under live components.
- `hybplant report [--as-of DATE]` — co-location position; exits
  `1` on an active plant with no verified forecast, verified
  clipping past a fifth of generation, or unverified curtailments.
- `hybcomponent add CODE --plant PLANT --asset ASSET` — enrol a
  solar array or wind turbine from the plant's site, snapshotting
  its nameplate; an asset enrols once while live.
- `hybcomponent list [--plant PLANT] [--status STATUS]
  [--technology TECH]`, `hybcomponent show CODE`.
- `hybcomponent status CODE draft|active|suspended|retired` — the
  only active component of a technology cannot leave an active
  plant.
- `hybforecast add CODE --plant PLANT --period-start TIMESTAMP
  --horizon-hours N --solar-forecast-kwh KWH
  --wind-forecast-kwh KWH --confidence-percent PCT` — combined
  forecast; each technology is capped at nameplate over the
  horizon and expected curtailment derives against the shared
  limit.
- `hybforecast list [--plant PLANT] [--status STATUS]`,
  `hybforecast show CODE`.
- `hybforecast status CODE recorded|verified|void [--on DATE]` —
  verification is second-person and not before the period.
- `hybcurtail add CODE --plant PLANT --starts-at TIMESTAMP
  --ends-at TIMESTAMP --instructed-limit-kw KW --reason REASON
  --solar-available-kwh KWH --wind-available-kwh KWH` — instructed
  limit at or below the interconnection limit, available energy
  capped at nameplate over the window, no overlapping
  instructions; the allowance split derives by the plant's
  allocation method.
- `hybcurtail list [--plant PLANT] [--status STATUS]
  [--reason REASON]`, `hybcurtail show CODE`.
- `hybcurtail status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `hybcurtail report [--plant PLANT] [--as-of DATE]` — curtailed
  totals split between solar and wind; exits `1` on unverified
  instructions.
- `hybinterval add CODE --plant PLANT --interval-start TIMESTAMP
  --solar-output-kwh KWH --wind-output-kwh KWH
  --exported-kwh KWH` — one metered hour; export may not exceed
  generation or the interconnection limit, clipping derives.
- `hybinterval list [--plant PLANT] [--status STATUS]`,
  `hybinterval show CODE`.
- `hybinterval status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
## Grid-forming inverters and synthetic inertia

- `gfunit add CODE --site SITE --name NAME --control-mode MODE
  --rated-kw KW --operating-kw KW --inertia-s S --droop-percent PCT
  --nominal-freq-hz HZ --fault-current-pu PU` — grid-forming unit
  (droop, virtual synchronous machine, virtual oscillator or
  matching control); headroom, kinetic-energy equivalent and droop
  response derive from the tuning, never stored.
- `gfunit list [--site SITE] [--status STATUS]
  [--control-mode MODE]`, `gfunit show CODE`.
- `gfunit status CODE draft|active|suspended|retired` — activation
  needs a verified tuning test within 10% of the declared inertia
  and droop; retirement is refused under live contracts.
- `gfunit report [--site SITE] [--as-of DATE]` — fleet inertia
  position; exits `1` on unproven, unsold or suspended active units.
- `gftest add CODE --unit UNIT --kind KIND --tested-on DATE
  --measured-inertia-s S --measured-droop-percent PCT
  --response-ms MS` — tuning test; variance against the declared
  settings and the 500 ms response ceiling derive at presentation.
- `gftest list [--unit UNIT] [--status STATUS] [--kind KIND]`,
  `gftest show CODE`.
- `gftest status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `gfcontract add CODE --unit UNIT --buyer NAME --service SERVICE
  --starts-on DATE --ends-on DATE --committed-kw KW
  --min-inertia-s S --rate-usd-per-kw-month USD
  --response-deadline-ms MS` — one named service (synthetic inertia,
  fast frequency response, voltage support, fault current or
  islanding support) sold from headroom; committed watts across
  live contracts may not exceed headroom and the same service may
  not overlap.
- `gfcontract list [--unit UNIT] [--status STATUS]
  [--service SERVICE]`, `gfcontract show CODE`.
- `gfcontract status CODE draft|active|suspended|expired|terminated`
  — activation needs an active unit; termination is refused under
  draft settlements.
- `gfcontract report [--unit UNIT] [--as-of DATE]` — delivery and
  settlement position; exits `1` on silent or expiring contracts,
  non-compliant verified events or draft settlements.
- `gfevent add CODE --unit UNIT [--contract CONTRACT] --kind KIND
  --occurred-on DATE --rocof-hz-per-s HZ --freq-deviation-hz HZ
  --response-kw KW --response-ms MS --duration-s S --energy-kwh KWH`
  — response event; expected inertial power derives from the swing
  equation, upward response is capped at headroom and downward at
  the operating point.
- `gfevent list [--unit UNIT] [--contract CONTRACT]
  [--status STATUS] [--kind KIND]`, `gfevent show CODE`.
- `gfevent status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `gfsettle add CODE --contract CONTRACT --period-start DATE
  --period-end DATE --available-minutes N --delivered-kwh KWH
  --due-on DATE` — availability settlement; pay derives from the
  committed kilowatts, the monthly rate and the minutes actually
  available, and periods may not overlap.
- `gfsettle list [--contract CONTRACT] [--status STATUS]`,
  `gfsettle show CODE`.
- `gfsettle status CODE draft|confirmed|settled|void [--on DATE]` —
  confirmation is second-person and follows the period end.

## Vehicle-to-grid aggregator settlement

The money layer above per-vehicle `v2g` dispatch: an aggregator
pools many vehicles, trades them as one market participant, and
splits each settlement period back down to the members.

- `v2gaggpool add CODE --site SITE --name NAME --market
  balancing|capacity|frequency_response|wholesale_arbitrage|local_flexibility
  --operator-name NAME --fee-percent PCT
  --degradation-usd-per-kwh USD --min-members N [--opened-on DATE]`
  — aggregator pool; the fee comes off settlement gross and the
  degradation rate is charged back per exported kWh. Starts draft.
- `v2gaggpool list [--site SITE] [--status STATUS] [--market MARKET]`,
  `v2gaggpool show CODE` — show derives active members, active
  export limit and the shortfall against the minimum membership.
- `v2gaggpool status CODE draft|active|suspended|closed` —
  activation needs an opened date and at least the minimum active
  members; closing is refused under draft or confirmed settlements.
- `v2gaggpool report [--site SITE] [--as-of DATE]` — membership,
  exported energy, net distributable versus allocated cents and
  unpaid/held allocations per pool; exits `1` when an active pool
  is below its minimum membership or any allocation is held.
- `v2gaggmember add CODE --pool POOL --vehicle VEHICLE
  --enrolled-on DATE --export-limit-kw KW --soc-floor-percent PCT
  --availability-target-percent PCT` — enrol a V2G-capable active
  vehicle; the export limit may not exceed its discharge rating,
  the SoC floor is the range kept for the driver, and a vehicle
  may belong to only one pool at a time. Show derives tradable
  watt-hours above the floor.
- `v2gaggmember list [--pool POOL] [--vehicle VEHICLE]
  [--status STATUS]`, `v2gaggmember show CODE`.
- `v2gaggmember status CODE enrolled|active|suspended|withdrawn
  [--on DATE]` — activation is second-person and cannot predate
  enrolment; withdrawal is refused under unpaid allocations.
- `v2gaggsettle add CODE --pool POOL --starts-on DATE --ends-on DATE
  --exported-kwh KWH --imported-kwh KWH --energy-revenue-usd USD
  --availability-usd USD --imbalance-penalty-usd USD` — one
  settlement period for an active pool; periods may not overlap
  and the penalty may not exceed revenue after the fee. Show
  derives gross, fee, net distributable, allocated and
  unallocated cents and allocation coverage.
- `v2gaggsettle list [--pool POOL] [--status STATUS]`,
  `v2gaggsettle show CODE`.
- `v2gaggsettle status CODE draft|confirmed|paid|void [--on DATE]`
  — confirmation is second-person and cannot predate the period
  end; paid requires allocations covering the net exactly with
  every allocation paid; void is refused once allocations exist.
- `v2gaggalloc add CODE --settlement SETTLEMENT --member MEMBER
  --exported-kwh KWH --availability-minutes N --gross-share-usd USD
  [--degradation-usd USD]` — one member's share of a confirmed
  settlement; degradation defaults to the pool rate times exported
  energy. Cumulative allocated energy and net cents may not
  exceed the settlement, and availability may not exceed the
  minutes in the period.
- `v2gaggalloc list [--settlement SETTLEMENT] [--member MEMBER]
  [--status STATUS]`, `v2gaggalloc show CODE` — show derives net
  cents, availability against the period and the member target.
- `v2gaggalloc status CODE pending|approved|paid|held|void
  [--on DATE]` — approval is second-person; held parks a disputed
  share without voiding it.

## End-to-end scenario walkthroughs

The registers above compose into operator workflows; each chain
below is exercised end to end by a scenario test file, so the
hand-offs (not just the individual commands) are pinned behaviour.

- **Month close** (`tests/test_scenario_month_close.py`): `meter
  add` and `tariff add` per leg, `reading add` at the window
  bounds, `settlement create`, a second person runs `settlement
  finalize`, then `contract add`, `billing generate`, `billing
  invoice`, `billing pay` in parts, `billing overdue --as-of`
  until the balance lands, and only then `contract status
  terminated`. Export minus import is the settlement net;
  settlement plus fixed fee is the invoice; paid plus outstanding
  always re-adds to the invoice. An estimated reading makes the
  settlement partial (exit `1` on create) and finalization needs
  `--accept-partial`; voiding a settlement frees its window for a
  corrected replacement.
- **Fault repair** (`tests/test_scenario_fault_repair.py`): `fault
  add` faults the asset, `outage add` bounds the downtime, `crew
  add` plus `cert add` gate an electrical `shift add`, `work add
  --requires-permit` with `permit request`/`issue`/`activate`
  gates the repair, `part consume` books spares, and completion
  waits for `permit release`. `inspection add`, `fault status
  resolved --resolution`, return to `operating`, and `report
  asset` prices the outage hours.
- **Curtailment day** (`tests/test_scenario_battery_curtailment.py`):
  `curtailment add` drops the `limit --at` answer inside its
  window, `curtailment estimate` bounds the spill, and `battery
  plan`/`complete` charge through the window and discharge after
  it. State of charge is a chain: each plan's `--initial-soc-percent`
  must match the last measured value, or carry `--soc-reset` with a
  `--note`. `battery soc` reports the accumulated legs.
- **Community solar month** (`tests/test_scenario_community_solar.py`):
  `csgarden add`/`status open`, `cssubscriber add`/`status
  verified`, `cssubscription add`/`status active`, then
  `csperiod add` with segregated `confirmed`, `allocated` and
  `settled` steps by three different actors. `cscredit list`,
  `cscredit apply` and `cscredit ledger` conserve energy and
  money: allocated watt-hours sum to the subscribed share of
  generation, and applied plus outstanding re-adds to net.
- **Storm recovery** (`tests/test_scenario_storm_recovery.py`):
  `policy add`, `fault add`, `outage add`, `incident report
  --fault`, segregated `incident investigate`, `action add`,
  `incident root-cause`, and `insclaim add`/`submit`/`approve`/
  `settle` against the policy limit. The incident closes only
  after its actions verify; settled claim money stays committed
  against the cover limit.
- **Commissioning** (`tests/test_scenario_commissioning.py`):
  `init`, `site add`, `lease add`/`status active`, `sitepermit
  add`/`status granted`, `policy add`, asset and site lifecycles
  to `operating`, then `sitepermit compliance`, `health`,
  `metrics`, `status`, `export`, `backup` and `restore` prove the
  register sound. Named `user add` roles take over from there:
  viewers read, operators mutate, only admins manage users.

## Scale and robustness checks

The same commands behave identically at feed scale and under
hostile input; the suites in `tests/test_scale_*.py` and
`tests/test_robustness_*.py` pin the operator-visible contract:

- `bulk-import readings|samples|weather <file>` lands hundreds to
  thousands of rows in one transaction with a savepoint per row.
  Re-importing the same file refuses every row as a duplicate and
  writes nothing; a file over 10,000 rows refuses whole with
  `too_many_rows` before any row lands. CRLF endings, padded
  headers, quoted commas and blank lines are tolerated.
- `site list --search <text>` matches the text literally: `%`,
  `_` and `\` in the search are data, not LIKE pattern, and a
  search matching nothing is an empty list, not an error.
- `energy`, `telemetry summary|gaps|quality`, `weather
  daily|monthly` and `performance ratio` aggregate a month of
  feed data exactly: bucket counts sum to report totals and
  completeness is reported in basis points, never rounded away.
- `export`, `verify`, `import`, `backup` and `restore` refuse
  truncated, binary or wrong-schema files with a typed error and
  write nothing; `restore` refuses an existing target without
  `--force`. `backup-drill` answers a truncated or tampered
  backup with a `valid: false` payload (exit `1`) naming the
  failed checks, and writes nothing outside its scratch directory.
- Absurd values (`1e100000`, `NaN`, fractional watt-hours) fail
  as validation errors with exit 2, never as crashes, and a
  refused command writes nothing.

## Solar forecasting and irradiance sensor network

- `solstation add CODE --site SITE
  --sensor-kind pyranometer|pyrheliometer|reference_cell|sky_imager
  --installed-on DATE --calibration-interval-days N
  --accuracy-class secondary|first_class|reference
  --latitude-mdeg N --longitude-mdeg N [--tilt-deg N]
  [--azimuth-deg N] [--sample-interval-s N]` — one live station
  per site, sensor kind and orientation; interval 30-730 days,
  geometry and sampling inside physical envelopes; starts draft.
- `solstation list [--site SITE] [--sensor-kind KIND]
  [--status STATUS] [--accuracy-class CLASS]`,
  `solstation show CODE`.
- `solstation status CODE draft|active|suspended|retired
  [--on DATE]` — approval and retiring are second-person;
  activation and return from suspension need a verified passing
  or conditional calibration covering the date; retiring needs
  no open nowcast alert or unverified calibration.
- `solstation report [--sensor-kind KIND] [--as-of DATE]` — per
  station calibration, scoring and alert state; exits `1` on an
  active station with lost or expiring (30 days) calibration
  cover, an unverified calibration, an unscored published run,
  an open critical alert, or mean verified MAPE above 2500bp.
- `solcalib add CODE --station STATION
  --method laboratory|field|transfer --calibrated-on DATE
  --reference-ref REF --drift-bp N --uncertainty-bp N
  --result pass|conditional|fail` — result agrees with the
  numbers (pass: drift within 500bp, uncertainty within 300bp;
  conditional: drift within 1000bp), one live calibration per
  station per day, expiry derived one station interval out;
  starts recorded.
- `solcalib list [--station STATION] [--method METHOD]
  [--result RESULT] [--status STATUS]`, `solcalib show CODE`.
- `solcalib status CODE recorded|verified|void [--on DATE]` —
  verification is second-person, dated no earlier than the
  calibration; voiding a verified calibration is second-person
  against the verifier.
- `solrun add CODE --station STATION --model-ref REF
  --model-version REF --issued-at INSTANT --valid-from INSTANT
  --valid-to INSTANT --step-minutes 5|15|30|60|180|360|1440
  --peak-ghi-milli N --mean-ghi-milli N
  --clear-sky-index-bp N` — active station only, window a whole
  number of steps and at most seven days, issued inside the
  48 hours before the window through its close, mean never
  above peak; starts draft.
- `solrun list [--station STATION] [--model-ref REF]
  [--status STATUS]`, `solrun show CODE`.
- `solrun status CODE draft|published|superseded|void
  [--on DATE]` — publishing is second-person and never overlaps
  a published run of the same model for the station; voiding
  needs no live accuracy score.
- `solscore add CODE --run RUN --scored-on DATE
  --sample-count N --mae-milli N --rmse-milli N --bias-milli N
  --mape-bp N --skill-bp N --coverage-bp N` — published or
  superseded run only, scored no earlier than the window end,
  RMSE at least MAE, bias inside MAE, samples inside steps,
  coverage inside samples, one live score per run, letter grade
  derived from MAPE and skill; starts recorded.
- `solscore list [--run RUN] [--station STATION]
  [--status STATUS]`, `solscore show CODE`.
- `solscore status CODE recorded|verified|void [--on DATE]` —
  verification is second-person, dated no earlier than scoring.
- `solalert add CODE --station STATION
  --kind ramp_down|ramp_up|cloud_front|soiling_suspect|sensor_drift
  --severity minor|major|critical --starts-at INSTANT
  --ends-at INSTANT --expected-change-bp N
  --threshold-ghi-milli N` — active station only, sign agrees
  with kind, critical needs at least 3000bp, window at most
  48 hours, one open alert per station and kind over a window;
  starts raised.
- `solalert list [--station STATION] [--kind KIND]
  [--severity SEVERITY] [--status STATUS]`, `solalert show CODE`.
- `solalert status CODE raised|acknowledged|cleared|void
  [--on DATE]` — acknowledgement records who picked it up;
  clearing is second-person against the raiser.

## CSP tower receiver operations

- `csptower add CODE --plant PLANT --field FIELD --receiver RECEIVER
  --commissioned-on DATE --height-m N --receiver-elevation-m N
  --aim-point-count N --design-flux-kw-m2 N --max-flux-kw-m2 N
  [--calibration-interval-days N] [--stress-interval-days N]` —
  tower-technology plant only, field and receiver at that plant,
  one live tower per receiver, receiver no higher than the tower,
  flux limit at least design flux; starts draft.
- `csptower list [--plant PLANT] [--field FIELD]
  [--receiver RECEIVER] [--status STATUS]`, `csptower show CODE`.
- `csptower status CODE draft|active|suspended|retired [--on DATE]`
  — approval and retiring are second-person; activation and return
  from suspension need a verified passing flux map and a verified
  passing or conditional stress check covering the date; retiring
  needs no unverified child record.
- `csptower report [--status STATUS] [--as-of DATE]` — per tower
  calibration, stress and flux state; exits `1` on an active tower
  with lost or expiring (30 days) flux or stress cover, an
  unverified record, a verified failure, or under half the field
  calibrated.
- `csptcalib add CODE --tower TOWER --heliostat-ref REF
  --method beam_target|camera|encoder|inclinometer
  --calibrated-on DATE --azimuth-error-mdeg N
  --elevation-error-mdeg N --correction-bp N
  --result pass|conditional|fail` — result agrees with the numbers
  (pass: error within 250mdeg, correction at least 9000bp;
  conditional: error within 750mdeg), one live calibration per
  heliostat per day, expiry derived one tower interval out.
- `csptcalib list [--tower TOWER] [--method METHOD]
  [--result RESULT] [--status STATUS]`, `csptcalib show CODE`.
- `csptcalib status CODE recorded|verified|void [--on DATE]` —
  verification is second-person; voiding a verified calibration is
  second-person against the verifier.
- `csptstress add CODE --tower TOWER --panel-ref REF
  --method thermography|strain_gauge|ultrasonic|visual
  --checked-on DATE --peak-temp-tenths-c N
  --delta-temp-tenths-c N --strain-micro N
  --allowable-strain-micro N [--cycle-count N]
  --result pass|conditional|fail` — pass needs strain within
  8000bp of the allowable, conditional within the allowable, one
  live check per panel per day, next due derived one tower stress
  interval out.
- `csptstress list [--tower TOWER] [--method METHOD]
  [--result RESULT] [--status STATUS]`, `csptstress show CODE`.
- `csptstress status CODE recorded|verified|void [--on DATE]` —
  verification and voiding a verified check are second-person.
- `csptflux add CODE --tower TOWER --mapped-on DATE --dni-w-m2 N
  --peak-flux-kw-m2 N --mean-flux-kw-m2 N --uniformity-bp N
  --spillage-bp N --aim-points-used N
  --result pass|conditional|fail` — mean never above peak, aim
  points inside the tower count, a pass needs peak at or under the
  tower limit, uniformity at least 7000bp and spillage at most
  1000bp; expiry derived one calibration interval out.
- `csptflux list [--tower TOWER] [--result RESULT]
  [--status STATUS]`, `csptflux show CODE`.
- `csptflux status CODE recorded|verified|void [--on DATE]` —
  verification and voiding a verified map are second-person.
## Enhanced geothermal stimulation

- `egswell add CODE --site SITE --role injector|producer|monitor
  --pad-ref REF --wellbore-ref REF --drilled-on DATE
  --depth-milli-m N --reservoir-top-milli-m N
  --reservoir-bottom-milli-m N --target-temp-milli-c N
  --max-pressure-milli-bar N --max-rate-milli-l-s N` — reservoir
  interval inside drilled depth, monitor wells flow exactly zero,
  one live wellbore reference per site; starts draft.
- `egswell list [--site SITE] [--role ROLE] [--status STATUS]
  [--pad-ref REF]`, `egswell show CODE`.
- `egswell status CODE draft|active|suspended|retired
  [--on DATE]` — approval and retiring are second-person;
  retiring needs no pumping stage and no unverified seismic
  event or flow test.
- `egswell report [--role ROLE] [--as-of DATE]` — per well stage,
  seismicity and flow-test state; exits `1` on an active
  injector/producer with an unverified red event, unverified
  events or flow tests, a stage pumping over 14 days, completed
  stages with no verified flow test, no active monitor array at
  the site, or a red magnitude reached.
- `egsstage add CODE --well WELL --stage-no N --scheduled-on DATE
  --planned-fluid-milli-m3 N --planned-proppant-kg N
  --design-pressure-milli-bar N --design-rate-milli-l-s N` —
  active injector/producer only, design inside the well
  envelope, proppant concentration pumpable, one live stage
  number per well; starts planned.
- `egsstage list [--well WELL] [--site SITE] [--status STATUS]`,
  `egsstage show CODE`.
- `egsstage status CODE planned|pumping|completed|aborted|void
  [--on DATE]` — one pumping stage per well; closure is
  second-person.
- `egsmonitor add CODE --site SITE --array-ref REF
  --kind borehole_geophone|surface_array|shallow_borehole
  --installed-on DATE --sensor-count N --depth-milli-m N
  --sample-rate-hz N --detection-threshold-milli-mag N` — kind
  and depth agree (surface arrays at zero), one live array
  reference per site; starts draft.
- `egsmonitor list [--site SITE] [--kind KIND]
  [--status STATUS]`, `egsmonitor show CODE`.
- `egsmonitor status CODE draft|active|suspended|retired
  [--on DATE]` — approval and retiring are second-person;
  retiring needs no unverified event.
- `egsseis add CODE --monitor MONITOR --well WELL [--stage STAGE]
  --detected-at INSTANT --magnitude-milli N --depth-milli-m N
  --distance-milli-m N --uncertainty-milli-m N
  --quality good|fair|poor` — active array at the well's site,
  magnitude at or above the detection threshold, quality agrees
  with location uncertainty, stage attribution on the same
  well; traffic light derived (green below M1.0, amber to M2.0,
  red at or above); starts recorded.
- `egsseis list [--monitor MONITOR] [--well WELL]
  [--stage STAGE] [--quality QUALITY] [--status STATUS]`,
  `egsseis show CODE`.
- `egsseis status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `egsflow add CODE --well WELL
  --kind injectivity|productivity|step_rate|falloff
  --tested-on DATE --duration-minutes N --rate-milli-l-s N
  --wellhead-pressure-milli-bar N --bottomhole-temp-milli-c N
  --recovery-bp N` — kind agrees with well role, rate and
  pressure inside the envelope, temperature inside target,
  index and grade derived, one live test per well, kind and
  day; starts recorded.
- `egsflow list [--well WELL] [--site SITE] [--kind KIND]
  [--status STATUS]`, `egsflow show CODE`.
- `egsflow status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.

## Offshore foundation scour protection operations

Fixed-bottom seabed erosion around offshore wind foundations:
the design scour allowance, the surveys that measure the pit,
the rock that refills it and the guards where array cables
meet the foundation. Distinct from floating mooring integrity
(`fwm*`, anchored platforms with no fixed foundation) and
offshore logistics (`ofl*`, port bases, mobilisations and
lifts).

- `ofsfdn add CODE --site SITE --turbine-ref REF
  --kind monopile|jacket|tripod|gravity --installed-on DATE
  --water-depth-milli-m N --pile-diameter-milli-m N
  --embedment-milli-m N --design-scour-milli-m N
  --protection-radius-milli-m N` — gravity bases carry zero
  pile diameter and embedment, other kinds positive values;
  protection radius at least twice the design scour depth;
  one live turbine reference per site; starts draft.
- `ofsfdn list [--site SITE] [--kind KIND] [--status STATUS]
  [--turbine-ref REF]`, `ofsfdn show CODE`.
- `ofsfdn status CODE draft|active|suspended|retired
  [--on DATE]` — approval and retiring are second-person;
  retiring needs no placement under way and no unverified
  survey or cable protection.
- `ofsfdn report [--kind KIND] [--as-of DATE]` — latest
  verified pit and severity, coverage grade, survey age,
  rock placed and cable guards per foundation; exits `1`
  when an active foundation has action/critical scour,
  patchy/failed coverage, no current verified survey,
  unverified records, a stale placement or no verified
  cable protection.
- `ofssurvey add CODE --foundation FOUNDATION
  --kind multibeam|rov|diver|sonar --surveyed-on DATE
  --max-scour-milli-m N --scour-extent-milli-m N
  --exposed-milli-m N --coverage-bp N` — pit depth and extent
  agree on zero, exposed pile never exceeds the pit, gravity
  bases expose nothing, one live visit per foundation, kind
  and day; severity and coverage grades derived; starts
  recorded.
- `ofssurvey list [--foundation FOUNDATION] [--site SITE]
  [--kind KIND] [--status STATUS]`, `ofssurvey show CODE`.
- `ofssurvey status CODE recorded|verified|void [--on DATE]`
  — verification is second-person.
- `ofsrock add CODE --foundation FOUNDATION
  --scheduled-on DATE --vessel-ref REF --d50-milli-m N
  --mass-kg N --area-milli-m2 N --layer-milli-m N
  --current-milli-m-s N` — active foundation only; implied
  placed density inside the dumped-rock band, layer at least
  two median stones, stone stable in the current; starts
  planned.
- `ofsrock list [--foundation FOUNDATION] [--site SITE]
  [--status STATUS] [--vessel-ref REF]`, `ofsrock show CODE`.
- `ofsrock status CODE planned|placing|completed|aborted|void
  [--on DATE]` — one placement under way per foundation;
  closure is second-person.
- `ofscable add CODE --foundation FOUNDATION
  --cable-ref REF --kind mattress|rock_berm|split_pipe|shells
  --length-milli-m N --burial-milli-m N` — split pipes bury
  nothing, rock berms bury something, one live guard of a
  kind per cable per foundation; starts planned.
- `ofscable list [--foundation FOUNDATION] [--site SITE]
  [--kind KIND] [--status STATUS] [--cable-ref REF]`,
  `ofscable show CODE`.
- `ofscable status CODE planned|installed|verified|removed|void
  [--on DATE]` — verification is second-person.

### Green-steel hydrogen DRI plant

Reduction shafts reduce iron-ore feed with hydrogen-rich gas;
supply trains feed them, quality lots assay the reduced iron
and safety checks proof the shaft and its gas train. Distinct
from hydrogen production/storage (`hydrogen*`, hydrogen as a
product), the hydrogen network (`h2net*`, moving hydrogen
between sites) and e-fuels (`efuels*`, synthesising liquid
fuels): here hydrogen is consumed as the reductant and the
product is iron.

- `drishaft add CODE --site SITE --line-ref REF
  --shaft-ref REF --feed-kind pellet|lump|fines|blend
  --commissioned-on DATE --capacity-kg-day N
  --max-temp-milli-c N --max-pressure-milli-bar N
  --min-h2-fraction-bp N --max-h2-fraction-bp N` — temperature
  ceiling agrees with the feed kind, hydrogen window floor at
  least 5000 bp and below its ceiling; one live shaft
  reference per line per site; starts draft.
- `drishaft list [--site SITE] [--feed-kind KIND]
  [--status STATUS] [--line-ref REF]`, `drishaft show CODE`.
- `drishaft status CODE draft|active|suspended|retired
  [--on DATE]` — approval and retiring are second-person;
  retiring needs no unverified lot or safety check.
- `drishaft report [--feed-kind KIND] [--as-of DATE]` — lots,
  verified/prime/reject output, specific hydrogen, failed and
  stale checks and active supply cover per shaft; exits `1`
  when an active shaft has a failed check, unverified records,
  no or stale safety check, high reject share, low prime
  share, high specific hydrogen or no active supply.
- `drisupply add CODE --site SITE --supply-ref REF
  --source-kind electrolyser|pipeline|storage|blend
  --commissioned-on DATE --capacity-nm3-day N --purity-bp N
  --min-delivery-pressure-milli-bar N --min-reserve-hours N`
  — purity meets the source kind's floor; one live supply
  reference per site; starts draft.
- `drisupply list [--site SITE] [--source-kind KIND]
  [--status STATUS]`, `drisupply show CODE`.
- `drisupply status CODE draft|active|suspended|retired
  [--on DATE]` — approval and retiring are second-person;
  retiring needs no unverified lot or safety check.
- `drilot add CODE --shaft SHAFT --supply SUPPLY
  --lot-ref REF --produced-on DATE --assayed-on DATE
  --output-kg N --h2-consumed-nm3 N --metallization-bp N
  --carbon-bp N --gangue-bp N --fines-bp N` — active shaft
  and supply of one site; output and hydrogen fit daily
  capacities; metallization and specific hydrogen plausible;
  prime/standard/offspec/reject grade derived from the assay;
  one live lot reference per shaft; starts recorded.
- `drilot list [--shaft SHAFT] [--supply SUPPLY]
  [--site SITE] [--grade GRADE] [--status STATUS]`,
  `drilot show CODE`.
- `drilot status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `drisafe add CODE --shaft SHAFT [--supply SUPPLY]
  --kind h2_leak|co_leak|oxygen_ingress|refractory_temp|
  pressure_relief|inert_purge|e_stop --checked-on DATE
  --measured-milli N --limit-milli N` — pass/fail and margin
  derived in the kind's direction; one live check per shaft,
  kind and day; starts recorded.
- `drisafe list [--shaft SHAFT] [--supply SUPPLY]
  [--site SITE] [--kind KIND] [--result RESULT]
  [--status STATUS]`, `drisafe show CODE`.
- `drisafe status CODE recorded|verified|void [--on DATE]` —
## Direct air capture sorbent plant operations

Solid-sorbent direct air capture: contactors breathing ambient
air, the regeneration cycles that release the captured carbon
dioxide, product purity assays and sorbent ageing assays.
Distinct from CCUS point-source capture, transport and storage
(`ccus*`).

- `daccontactor add CODE --site SITE --train-ref REF
  --contactor-ref REF
  --sorbent-kind amine_silica|zeolite|mof|carbonate
  --regen-mode tvsa|tsa|vsa|steam --commissioned-on DATE
  --sorbent-mass-kg N --frontal-area-milli-m2 N
  --air-flow-milli-m3-s N --nominal-co2-kg-day N
  --max-regen-temp-milli-c N --min-purity-bp N
  --design-cycles N` — temperature ceiling agrees with the
  sorbent kind, face velocity and nominal capture capped, one
  live contactor reference per train per site; starts draft.
- `daccontactor list [--site SITE] [--sorbent-kind KIND]
  [--regen-mode MODE] [--status STATUS] [--train-ref REF]`,
  `daccontactor show CODE`.
- `daccontactor status CODE draft|active|suspended|retired
  [--on DATE]` — approval and retiring are second-person;
  retiring needs no unverified cycle, purity or ageing record.
- `daccontactor report [--sorbent-kind KIND] [--as-of DATE]` —
  cycles, verified CO2 released, mean recovery and specific
  energy, latest purity grade and sorbent health per contactor;
  exits `1` when an active contactor has failed or stale
  regeneration, purity or ageing evidence, unverified records,
  low mean recovery or sorbent watch/replace.
- `dacregen add CODE --contactor CONTACTOR --cycle-ref REF
  --regenerated-on DATE --mode tvsa|tsa|vsa|steam
  --duration-minutes N --peak-temp-milli-c N
  --pressure-milli-bar N --steam-kg-milli N --energy-kwh-milli N
  --adsorbed-co2-kg-milli N --released-co2-kg-milli N` — active
  contactor only; mode agrees with the bed, vacuum/thermal
  pressure, steam and temperature-band agreement, adsorbed mass
  inside working capacity; recovery, specific energy and result
  derived; starts recorded.
- `dacregen list [--contactor CONTACTOR] [--site SITE]
  [--mode MODE] [--result RESULT] [--status STATUS]`,
  `dacregen show CODE`.
- `dacregen status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `dacpurity add CODE --contactor CONTACTOR
  [--regeneration CYCLE] --sampled-on DATE --co2-bp N
  --oxygen-bp N --nitrogen-bp N --moisture-bp N` — composition
  remainder, storage/industrial/reject grade and result against
  the contactor purity floor derived; one live assay per cycle,
  or per contactor per day standalone; starts recorded.
- `dacpurity list [--contactor CONTACTOR]
  [--regeneration CYCLE] [--site SITE] [--grade GRADE]
  [--result RESULT] [--status STATUS]`, `dacpurity show CODE`.
- `dacpurity status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `dacageing add CODE --contactor CONTACTOR --sampled-on DATE
  --cycles-completed N --fresh-capacity-milli-mmol-g N
  --capacity-milli-mmol-g N --attrition-bp N --oxidation-bp N
  --pressure-drop-milli-bar N` — capacity never above fresh,
  retention and healthy/watch/replace health derived, past
  design cycle life grades replace; one live assay per
  contactor per day; starts recorded.
- `dacageing list [--contactor CONTACTOR] [--site SITE]
  [--health HEALTH] [--status STATUS]`, `dacageing show CODE`.
- `dacageing status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.

## Sustainable aviation fuel e-kerosene plant operations

SAF e-kerosene synthesis: feedstock lots, synthesis trains,
fuel batches with derived grade and blend eligibility, and
quality assays. Distinct from e-fuels (`ef*`), green hydrogen
and direct air capture (`dac*`).

- `saftrain add CODE --site SITE --train-ref REF
  --route fischer_tropsch|methanol_to_jet|alcohol_to_jet
  --catalyst-kind cobalt|iron|zeolite --commissioned-on DATE
  --capacity-kg-day N --max-temp-milli-c N
  --pressure-milli-bar N --min-yield-bp N` — catalyst agrees
  with the route, temperature ceiling agrees with the route,
  one live train reference per site; starts draft.
- `saftrain list [--site SITE] [--route ROUTE]
  [--catalyst-kind KIND] [--status STATUS] [--train-ref REF]`,
  `saftrain show CODE`.
- `saftrain status CODE draft|active|suspended|retired
  [--on DATE]` — approval and retiring are second-person;
  retiring needs no unverified batch or assay record.
- `saftrain report [--route ROUTE] [--as-of DATE]` — batches,
  verified e-kerosene output, mean yield and specific energy,
  latest assay grade and blend eligibility per train; exits
  `1` when an active train has failed or stale batch or assay
  evidence, unverified records, low mean yield or an off-spec
  latest assay.
- `saflot add CODE --site SITE --lot-ref REF
  --kind electrolytic_hydrogen|captured_co2|biogenic_co2|recycled_carbon
  --received-on DATE --quantity-kg-milli N --purity-bp N
  --carbon-intensity-milli-g-mj N` — purity floor and carbon
  cap agree with the kind, usable quantity and fossil saving
  derived, one live lot reference per site; starts received.
- `saflot list [--site SITE] [--kind KIND] [--status STATUS]
  [--lot-ref REF]`, `saflot show CODE`.
- `saflot status CODE received|approved|consumed|rejected
  [--on DATE]` — every move is second-person.
- `safbatch add CODE --train TRAIN --lot LOT --batch-ref REF
  --produced-on DATE --input-kg-milli N --output-kg-milli N
  --energy-kwh-milli N --aromatics-bp N --sulphur-milli-ppm N
  --freeze-milli-c N --flash-milli-c N --density-milli-kg-m3 N
  --water-bp N --carbon-intensity-milli-g-mj N` — active train
  and approved lot at the same site only; yield, specific
  energy, certified/blend-only/off-spec grade, blend
  eligibility and result derived; starts recorded.
- `safbatch list [--train TRAIN] [--lot LOT] [--site SITE]
  [--grade GRADE] [--result RESULT] [--status STATUS]`,
  `safbatch show CODE`.
- `safbatch status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `safassay add CODE --batch BATCH --sampled-on DATE
  --aromatics-bp N --sulphur-milli-ppm N --freeze-milli-c N
  --flash-milli-c N --density-milli-kg-m3 N --water-bp N
  --carbon-intensity-milli-g-mj N` — grade, blend eligibility,
  grade drift and result re-derived from stored-fuel evidence;
  one live assay per batch; starts recorded.
- `safassay list [--batch BATCH] [--train TRAIN] [--site SITE]
  [--grade GRADE] [--result RESULT] [--status STATUS]`,
  `safassay show CODE`.
- `safassay status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
## Industrial heat-pump fleet operations

Industrial heat pumps lifting low-grade heat to a process or
building sink: units with COP envelopes, source and sink
loops, performance runs and refrigerant checks. Distinct from
district heating (`dh*`), geoheat, long-duration thermal
storage and building retrofit.

- `ihpunit add CODE --site SITE --plant-ref REF --unit-ref REF
  --source-kind waste_heat|river|seawater|ground|air|sewage
  --refrigerant r717_ammonia|r744_co2|r1234ze|r290_propane
  --compressor-kind screw|centrifugal|reciprocating|scroll
  --commissioned-on DATE --rated-heat-kw N --rated-power-kw N
  --source-temp-min-milli-c N --source-temp-max-milli-c N
  --sink-temp-min-milli-c N --sink-temp-max-milli-c N
  --min-cop-milli N --design-life-years N` — sink ceiling
  agrees with the refrigerant, envelope lift and rated COP
  capped, minimum COP never above rated, one live unit
  reference per plant per site; starts draft.
- `ihpunit list [--site SITE] [--source-kind KIND]
  [--refrigerant KIND] [--status STATUS] [--plant-ref REF]`,
  `ihpunit show CODE`.
- `ihpunit status CODE draft|active|suspended|retired
  [--on DATE]` — approval and retiring are second-person;
  retiring needs no active loop and no unverified run or
  refrigerant check.
- `ihpunit report [--source-kind KIND] [--as-of DATE]` —
  loops, runs, verified heat, seasonal COP and grade, latest
  refrigerant health per unit; exits `1` when an active unit
  has a failed or stale run, a missing loop, failed or stale
  refrigerant evidence, unverified records, seasonal COP
  below its promised minimum or refrigerant watch/repair.
- `ihploop add CODE --unit UNIT --loop-kind source|sink
  --medium water|glycol|brine|steam|oil --commissioned-on DATE
  --design-flow-milli-l-s N --supply-temp-milli-c N
  --return-temp-milli-c N --max-pressure-milli-bar N
  --pipe-dn-mm N` — medium agrees with the side, supply inside
  the unit envelope, capacity against rated heat and velocity
  capped; delta-T, capacity and velocity derived; one live
  loop per side per unit; starts draft.
- `ihploop list [--unit UNIT] [--site SITE]
  [--loop-kind KIND] [--medium MEDIUM] [--status STATUS]`,
  `ihploop show CODE`.
- `ihploop status CODE draft|active|retired [--on DATE]` —
  approval and retiring are second-person.
- `ihprun add CODE --unit UNIT --run-ref REF --run-on DATE
  --duration-minutes N --source-temp-milli-c N
  --sink-temp-milli-c N --heat-kwh-milli N
  --electricity-kwh-milli N --aux-kwh-milli N` — active unit
  only; temperatures inside the envelope, heat and input
  capped against nameplate; COP, lift, efficiency grade and
  result against the promised minimum derived; starts
  recorded.
- `ihprun list [--unit UNIT] [--site SITE] [--grade GRADE]
  [--result RESULT] [--status STATUS]`, `ihprun show CODE`.
- `ihprun status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `ihprefrigerant add CODE --unit UNIT --checked-on DATE
  --charge-kg-milli N --leaked-kg-milli N --topup-kg-milli N
  --suction-pressure-milli-bar N
  --discharge-pressure-milli-bar N --superheat-milli-c N
  --subcooling-milli-c N --moisture-ppm N` — leak share and
  tight/watch/repair health derived, repair fails; one live
  check per unit per day; starts recorded.
- `ihprefrigerant list [--unit UNIT] [--site SITE]
  [--health HEALTH] [--result RESULT] [--status STATUS]`,
  `ihprefrigerant show CODE`.
- `ihprefrigerant status CODE recorded|verified|void
  [--on DATE]` — verification is second-person.

## Green cement kiln electrification operations

Electrified cement kiln lines (plasma, induction, resistive or
microwave heating) with alternative-fuel lots, clinker batches
judged on carbon intensity per tonne, and stack emissions
checks. Distinct from carbon capture (`ccus*`), green-steel
direct reduction (`dri*`) and building retrofit.

- `gckline add CODE --site SITE --plant-ref REF --line-ref REF
  --kiln-kind rotary|shaft|fluidised_bed
  --heating-kind plasma|induction|resistive|microwave
  --commissioned-on DATE --rated-clinker-tpd N
  --rated-power-kw N --max-burning-temp-milli-c N
  --min-electric-share-bp N --max-carbon-milli-kg-t N
  --design-life-years N` — burning ceiling agrees with the
  heating kind, clinkering floor and specific-energy cap
  enforced, one live line reference per plant per site; starts
  draft.
- `gckline list [--site SITE] [--kiln-kind KIND]
  [--heating-kind KIND] [--status STATUS] [--plant-ref REF]`,
  `gckline show CODE`.
- `gckline status CODE draft|active|suspended|retired
  [--on DATE]` — approval and retiring are second-person;
  retiring needs no active fuel lot and no unverified batch or
  emissions check.
- `gckline report [--heating-kind KIND] [--as-of DATE]` —
  fuel lots, batches, verified clinker, mean carbon intensity
  and grade, electric share and latest stack health per line;
  exits `1` when an active line has a failed or stale batch, a
  missing fuel lot, failed or stale emissions evidence,
  unverified records, mean intensity above its promised
  maximum, electric share below its promised minimum or latest
  watch/breach.
- `gckfuel add CODE --line LINE --lot-ref REF
  --fuel-kind biomass|refuse_derived|waste_oil|sewage_sludge|tyre_chips
  --received-on DATE --quantity-kg-milli N
  --calorific-milli-mj-kg N --moisture-bp N --ash-bp N
  --chlorine-milli-ppm N --biogenic-bp N` — moisture, chlorine
  and calorific envelopes per fuel kind, biomass must be
  biogenic; usable quantity, usable energy and fossil share
  derived; one live lot reference per line; starts draft.
- `gckfuel list [--line LINE] [--site SITE]
  [--fuel-kind KIND] [--status STATUS]`, `gckfuel show CODE`.
- `gckfuel status CODE draft|active|retired [--on DATE]` —
  approval and retiring are second-person.
- `gckbatch add CODE --line LINE --fuel-lot LOT
  --batch-ref REF --produced-on DATE --clinker-kg-milli N
  --raw-meal-kg-milli N --electricity-kwh-milli N
  --thermal-kwh-milli N --alt-fuel-kg-milli N
  --process-co2-kg-milli N --fuel-co2-kg-milli N
  --electricity-co2-kg-milli N --free-lime-bp N --c3s-bp N
  --burning-temp-milli-c N` — active line and approved lot of
  the same line only; yield, nameplate, lot-quantity and
  temperature caps; total carbon dioxide, intensity, grade,
  electric share and result against both promises derived;
  starts recorded.
- `gckbatch list [--line LINE] [--fuel-lot LOT] [--site SITE]
  [--grade GRADE] [--result RESULT] [--status STATUS]`,
  `gckbatch show CODE`.
- `gckbatch status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `gckcheck add CODE --line LINE --checked-on DATE
  --stack-temp-milli-c N --oxygen-bp N --flow-milli-m3-s N
  --nox-milli-mg-m3 N --so2-milli-mg-m3 N --dust-milli-mg-m3 N
  --co-milli-mg-m3 N --mercury-milli-ug-m3 N` — clean/watch/
  breach health derived from permit-style limits, breach
  fails; one live check per line per day; starts recorded.
- `gckcheck list [--line LINE] [--site SITE]
  [--health HEALTH] [--result RESULT] [--status STATUS]`,
  `gckcheck show CODE`.
- `gckcheck status CODE recorded|verified|void [--on DATE]` —
## Maritime green-corridor bunkering operations

Green methanol and ammonia bunkering for corridor vessels:
terminals, fuel parcels, vessel calls and safety checks.
Distinct from offshore marine operations, the hydrogen network
(`h2net*`) and SAF e-kerosene (`saf*`).

- `gcbterminal add CODE --site SITE --port-ref REF
  --terminal-ref REF --fuel-kind methanol|ammonia
  --delivery-mode shore_tank|bunkering_barge|truck_to_ship
  --commissioned-on DATE --storage-capacity-kg-milli N
  --max-rate-kg-min-milli N --max-carbon-milli-g-mj N
  --min-purity-bp N --max-draft-milli-m N` — delivery-mode
  storage and rate caps, fuel carbon-ceiling and purity
  floors, one live terminal reference per port per site;
  starts draft.
- `gcbterminal list [--site SITE] [--fuel-kind KIND]
  [--delivery-mode MODE] [--status STATUS] [--port-ref REF]`,
  `gcbterminal show CODE`.
- `gcbterminal status CODE draft|active|suspended|retired
  [--on DATE]` — approval and retiring are second-person;
  retiring needs no approved parcel and no unverified call or
  safety check.
- `gcbterminal report [--fuel-kind KIND] [--as-of DATE]` —
  approved parcels, calls, verified delivered energy, latest
  carbon grade and safety health per terminal; exits `1` when
  an active terminal has a failed or stale call, no approved
  parcel, failed or stale safety evidence, unverified records
  or watch/stop latest safety.
- `gcbparcel add CODE --terminal TERMINAL --parcel-ref REF
  --fuel-kind methanol|ammonia --received-on DATE
  --quantity-kg-milli N --purity-bp N --water-bp N
  --carbon-milli-g-mj N` — fuel agrees with the terminal,
  quantity fits storage, green/transition/off-spec grade and
  result against the terminal's promises derived; one live
  parcel reference per terminal; starts received.
- `gcbparcel list [--terminal TERMINAL] [--site SITE]
  [--fuel-kind KIND] [--grade GRADE] [--result RESULT]
  [--status STATUS]`, `gcbparcel show CODE`.
- `gcbparcel status CODE received|approved|consumed|rejected
  [--on DATE]` — approval is second-person and refused for
  off-spec or failed parcels; consumed needs the parcel fully
  drawn, rejected needs it undrawn.
- `gcbcall add CODE --terminal TERMINAL --parcel PARCEL
  --vessel-ref REF --call-ref REF --called-on DATE
  --delivered-kg-milli N --vessel-capacity-kg-milli N
  --duration-minutes N --draft-milli-m N` — active terminal
  and approved parcel of that terminal only; rate, draft, tank
  capacity and parcel-remaining gates exact; delivered energy,
  carbon grade, fill, rate and result derived; starts recorded.
- `gcbcall list [--terminal TERMINAL] [--parcel PARCEL]
  [--site SITE] [--carbon-grade GRADE] [--result RESULT]
  [--status STATUS]`, `gcbcall show CODE`.
- `gcbcall status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `gcbsafety add CODE --terminal TERMINAL --checked-on DATE
  --leak-ppm N --detector-coverage-bp N
  --esd-response-seconds N --hose-pressure-milli-bar N` —
  sound/watch/stop health derived, stop fails, bands tightened
  for ammonia; one live check per terminal per day; starts
  recorded.
- `gcbsafety list [--terminal TERMINAL] [--site SITE]
  [--health HEALTH] [--result RESULT] [--status STATUS]`,
  `gcbsafety show CODE`.
- `gcbsafety status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.

## Data-centre waste-heat recovery operations

Waste heat captured at the hall boundary for a sink: recovery
plants, heat exchangers, delivery runs and water-quality
checks. Distinct from district heating (`dh*`), industrial
heat pumps (`ihp*`) and building retrofit (`rb*`).

- `dcwplant add CODE --site SITE --hall-ref REF
  --plant-ref REF --source-kind crac_air|liquid_loop|immersion
  --sink-kind greenhouse|aquaculture|process_preheat|absorption_cooling
  --commissioned-on DATE --rated-recovery-kw-milli N
  --max-flow-l-s-milli N --min-supply-temp-milli-c N
  --max-return-temp-milli-c N --min-efficiency-bp N` — source
  rated, flow and supply-promise caps, efficiency-promise
  floor, return below supply, one live plant reference per
  hall per site; starts draft.
- `dcwplant list [--site SITE] [--source-kind KIND]
  [--sink-kind KIND] [--status STATUS] [--hall-ref REF]`,
  `dcwplant show CODE`.
- `dcwplant status CODE draft|active|suspended|retired
  [--on DATE]` — approval and retiring are second-person;
  retiring needs no approved exchanger and no unverified run
  or water check.
- `dcwplant report [--source-kind KIND] [--as-of DATE]` —
  approved exchangers, runs, verified recovered energy,
  latest efficiency grade and water health per plant; exits
  `1` when an active plant has a failed or stale run, no
  approved exchanger, failed or stale water evidence,
  unverified records or watch/stop latest water.
- `dcwexchanger add CODE --plant PLANT --exchanger-ref REF
  --exchanger-kind plate|shell_tube|air_coil
  --installed-on DATE --rated-kw-milli N
  --effectiveness-bp N --approach-temp-milli-c N
  --pressure-drop-milli-bar N` — rating fits the plant,
  prime/standard/degraded grade and service result derived;
  one live exchanger reference per plant; starts registered.
- `dcwexchanger list [--plant PLANT] [--site SITE]
  [--exchanger-kind KIND] [--grade GRADE] [--result RESULT]
  [--status STATUS]`, `dcwexchanger show CODE`.
- `dcwexchanger status CODE
  registered|approved|decommissioned|rejected [--on DATE]` —
  approval is second-person and refused for degraded or
  failed units; decommissioning needs no unverified run.
- `dcwrun add CODE --plant PLANT --exchanger EXCHANGER
  --sink-ref REF --run-ref REF --ran-on DATE
  --duration-minutes N --flow-l-s-milli N
  --supply-temp-milli-c N --return-temp-milli-c N
  --it-load-kw-milli N` — active plant and approved exchanger
  of that plant only; flow, temperature, rating and IT-load
  gates exact; recovered power and energy, efficiency share,
  A-D grade and result derived; starts recorded.
- `dcwrun list [--plant PLANT] [--exchanger EXCHANGER]
  [--site SITE] [--efficiency-grade GRADE] [--result RESULT]
  [--status STATUS]`, `dcwrun show CODE`.
- `dcwrun status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `dcwwater add CODE --plant PLANT --checked-on DATE
  --ph-milli N --conductivity-us-cm N
  --hardness-mg-l-milli N --legionella-cfu-l N` —
  sound/watch/stop health derived, stop fails, bands
  tightened for immersion; one live check per plant per day;
  starts recorded.
- `dcwwater list [--plant PLANT] [--site SITE]
  [--health HEALTH] [--result RESULT] [--status STATUS]`,
  `dcwwater show CODE`.
- `dcwwater status CODE recorded|verified|void [--on DATE]` —
## CO2-cured concrete plant operations

Precast, masonry-block and paver concrete cured in a CO2
atmosphere: curing chambers, CO2 supply lots, concrete batches
and chamber checks. Distinct from green cement kiln
electrification (`gck*`) and CCUS (`ccus*`).

- `cconchamber add CODE --site SITE --plant-ref REF
  --chamber-ref REF --product-kind precast|masonry_block|paver
  --chamber-mode sealed|tunnel|drum --commissioned-on DATE
  --capacity-m3-milli N --max-co2-conc-bp N --min-purity-bp N
  --min-uptake-kg-m3-milli N --min-strength-mpa-milli N` —
  chamber-mode capacity and concentration caps, product purity
  floors, credible uptake/strength promise ceilings, one live
  chamber reference per plant per site; starts draft.
- `cconchamber list [--site SITE] [--product-kind KIND]
  [--chamber-mode MODE] [--status STATUS] [--plant-ref REF]`,
  `cconchamber show CODE`.
- `cconchamber status CODE draft|active|suspended|retired
  [--on DATE]` — approval and retiring are second-person;
  retiring needs no approved lot and no unverified batch or
  check.
- `cconchamber report [--product-kind KIND] [--as-of DATE]` —
  approved lots, batches, verified mineralised uptake, latest
  strength grade and check health per chamber; exits `1` when
  an active chamber has a failed or stale batch, no approved
  lot, failed or stale check evidence, unverified records or
  watch/stop latest check.
- `cconlot add CODE --chamber CHAMBER --lot-ref REF
  --source-kind industrial_capture|biogenic|dac
  --received-on DATE --quantity-kg-milli N --purity-bp N
  --moisture-bp N` — premium/standard/off-spec grade and
  result against the chamber's purity floor derived; one live
  lot reference per chamber; starts received.
- `cconlot list [--chamber CHAMBER] [--site SITE]
  [--source-kind KIND] [--grade GRADE] [--result RESULT]
  [--status STATUS]`, `cconlot show CODE`.
- `cconlot status CODE received|approved|consumed|rejected
  [--on DATE]` — approval is second-person and refused for
  off-spec or failed lots; consumed needs the lot fully drawn,
  rejected needs it undrawn.
- `cconbatch add CODE --chamber CHAMBER --lot LOT
  --batch-ref REF --cured-on DATE --concrete-m3-milli N
  --cement-kg-milli N --co2-injected-kg-milli N
  --co2-vented-kg-milli N --cure-hours N
  --chamber-co2-conc-bp N --strength-mpa-milli N` — active
  chamber and approved lot of that chamber only; capacity,
  concentration and lot-remaining gates exact; mineralised
  uptake, uptake per cubic metre, efficiency, strength grade
  and result derived; starts recorded.
- `cconbatch list [--chamber CHAMBER] [--lot LOT]
  [--site SITE] [--strength-grade GRADE] [--result RESULT]
  [--status STATUS]`, `cconbatch show CODE`.
- `cconbatch status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `cconcheck add CODE --chamber CHAMBER --checked-on DATE
  --seal-leak-bp N --sensor-coverage-bp N
  --pressure-milli-bar N --humidity-bp N` — sound/watch/stop
  health derived, stop fails, bands tightened for sealed
  chambers; one live check per chamber per day; starts
  recorded.
- `cconcheck list [--chamber CHAMBER] [--site SITE]
  [--health HEALTH] [--result RESULT] [--status STATUS]`,
  `cconcheck show CODE`.
- `cconcheck status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.

## Offshore hydrogen production platform operations

Hydrogen made at sea: platforms, electrolyser stacks, production
runs and marine safety checks. Distinct from onshore hydrogen
production (`hydrogen*`), the hydrogen network (`h2net*`), marine
operations (`marine*`) and offshore substations (`oss*`).

- `ohpplatform add CODE --site SITE --field-ref REF
  --platform-ref REF
  --platform-kind fixed_jacket|semi_submersible|spar|tension_leg
  --power-source offshore_wind|wind_wave|grid_cable
  --commissioned-on DATE --water-depth-m-milli N
  --deck-power-mw-milli N --max-h2-rate-kg-day-milli N
  --max-export-pressure-bar-milli N --min-efficiency-bp N
  --min-purity-bp N` — platform-kind depth, deck-power and
  export-pressure caps, hydrogen rate against deck power,
  power-source efficiency floor and credible promise bounds, one
  live platform reference per field per site; starts draft.
- `ohpplatform list [--site SITE] [--platform-kind KIND]
  [--power-source SOURCE] [--status STATUS] [--field-ref REF]`,
  `ohpplatform show CODE`.
- `ohpplatform status CODE draft|active|suspended|retired
  [--on DATE]` — approval and retiring are second-person;
  retiring needs no approved stack and no unverified run or
  marine check.
- `ohpplatform report [--platform-kind KIND] [--as-of DATE]` —
  approved stacks, runs, verified hydrogen produced and exported,
  latest efficiency grade and marine health per platform; exits
  `1` when an active platform has a failed or stale run, no
  approved stack, failed or stale marine evidence, unverified
  records or watch/stop latest check.
- `ohpstack add CODE --platform PLATFORM --stack-ref REF
  --technology pem|alkaline|soec|aem --installed-on DATE
  --rated-power-mw-milli N --cell-count N
  --nominal-efficiency-bp N --degradation-bp-1000h N` —
  prime/standard/degraded grade and result against the platform's
  efficiency promise derived, technology efficiency ceiling and
  deck-power gate exact; one live stack reference per platform;
  starts received.
- `ohpstack list [--platform PLATFORM] [--site SITE]
  [--technology TECHNOLOGY] [--grade GRADE] [--result RESULT]
  [--status STATUS]`, `ohpstack show CODE`.
- `ohpstack status CODE received|approved|decommissioned|rejected
  [--on DATE]` — approval is second-person and refused for
  degraded or failed stacks; decommissioning needs no unverified
  run, rejection needs no produced hydrogen.
- `ohprun add CODE --platform PLATFORM --stack STACK
  --run-ref REF --produced-on DATE --duration-hours N
  --energy-input-mwh-milli N --seawater-intake-m3-milli N
  --h2-produced-kg-milli N --h2-exported-kg-milli N
  --purity-bp N --export-pressure-bar-milli N` — active platform
  and approved stack of that platform only; rated-power, rate,
  pressure, unity-efficiency and stoichiometric intake gates
  exact; LHV efficiency, specific energy, export share, intake
  per kilogram, efficiency grade and result derived; starts
  recorded.
- `ohprun list [--platform PLATFORM] [--stack STACK]
  [--site SITE] [--efficiency-grade GRADE] [--result RESULT]
  [--status STATUS]`, `ohprun show CODE`.
- `ohprun status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `ohpmarine add CODE --platform PLATFORM --checked-on DATE
  --wave-height-m-milli N --wind-speed-m-s-milli N
  --visibility-m N --gas-detector-coverage-bp N
  --lifeboat-capacity-bp N` — sound/watch/stop health derived,
  stop fails, bands tightened for floating platforms; one live
  check per platform per day; starts recorded.
- `ohpmarine list [--platform PLATFORM] [--site SITE]
  [--health HEALTH] [--result RESULT] [--status STATUS]`,
  `ohpmarine show CODE`.
- `ohpmarine status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
## EV battery-swap station network operations

Passenger-car, van and truck packs exchanged for charged
ones: swap stations, pack inventory lots, swap transactions
and safety checks. Distinct from EV charging/V2G (`ev*`),
second-life packs (`sl*`) and the gigafactory (`giga*`).

- `bswapstation add CODE --site SITE --network-ref REF
  --station-ref REF --vehicle-kind passenger_car|van|truck
  --swap-mode robotic|drive_through|manual_assist
  --commissioned-on DATE --bay-count N --pack-slots N
  --max-turnaround-seconds N --min-ready-soc-bp N
  --min-pack-health-bp N` — swap-mode bay and pack-slot caps,
  turnaround floors, vehicle ready-charge and health floors,
  one live station reference per network per site; starts
  draft.
- `bswapstation list [--site SITE] [--vehicle-kind KIND]
  [--swap-mode MODE] [--status STATUS] [--network-ref REF]`,
  `bswapstation show CODE`.
- `bswapstation status CODE draft|active|suspended|retired
  [--on DATE]` — approval and retirement are second-person;
  retirement needs no approved lot or unverified record.
- `bswapstation report [--vehicle-kind KIND] [--as-of DATE]`
  — exits 1 on failed or stale swaps or check evidence,
  unverified records, no approved lot or watch/stop checks.
- `bswaplot add CODE --station STATION --lot-ref REF
  --chemistry lfp|nmc|nca --received-on DATE --pack-count N
  --nominal-kwh-milli N --soh-bp N
  --resistance-mohm-milli N` — premium/standard/off-spec
  grade and result against the station's health floor
  derived; starts received.
- `bswaplot list [--station STATION] [--site SITE]
  [--chemistry CHEMISTRY] [--grade GRADE] [--result RESULT]
  [--status STATUS]`, `bswaplot show CODE`.
- `bswaplot status CODE received|approved|depleted|rejected
  [--on DATE]` — approval is second-person and refused for
  off-spec or failed lots; depleted needs every pack drawn,
  rejected needs none drawn.
- `bswapswap add CODE --station STATION --lot LOT
  --swap-ref REF --swapped-on DATE --duration-seconds N
  --incoming-soc-bp N --outgoing-soc-bp N --pack-soh-bp N` —
  active station and approved lot of that station only;
  lot-remaining, lot-health and already-ready gates exact;
  charge gain, energy handed over, turnaround grade and
  result derived; starts recorded.
- `bswapswap list [--station STATION] [--lot LOT]
  [--site SITE] [--turnaround-grade GRADE]
  [--result RESULT] [--status STATUS]`, `bswapswap show CODE`.
- `bswapswap status CODE recorded|verified|void [--on DATE]`
  — verification is second-person.
- `bswapcheck add CODE --station STATION --checked-on DATE
  --connector-wear-bp N --thermal-coverage-bp N
  --coolant-leak-bp N --insulation-mohm N` — sound/watch/stop
  health derived, stop fails, bands tightened for robotic
  stations; one live check per station per day; starts
  recorded.
- `bswapcheck list [--station STATION] [--site SITE]
  [--health HEALTH] [--result RESULT] [--status STATUS]`,
  `bswapcheck show CODE`.
- `bswapcheck status CODE recorded|verified|void [--on DATE]`
  — verification is second-person.

## Perovskite tandem pilot-line operations

A perovskite top cell coated onto a silicon or CIGS bottom
cell and proven before scale-up: pilot lines, coating runs,
tandem batches and stability checks. Distinct from PV
manufacturing (`pvm*`) and PV recycling (`pvre*`).

- `ptanline add CODE --site SITE --programme-ref REF
  --line-ref REF
  --bottom-cell silicon_heterojunction|silicon_topcon|cigs
  --coating-method slot_die|blade|vapour|hybrid
  --commissioned-on DATE --substrate-width-mm N
  --throughput-wafers-day N --target-efficiency-bp N
  --min-yield-bp N --max-uniformity-bp N
  --min-thickness-nm N --max-thickness-nm N` — coating-method
  width, throughput and uniformity caps, yield floors,
  bottom-cell efficiency target floors, one live line
  reference per programme per site; starts draft.
- `ptanline list [--site SITE] [--bottom-cell CELL]
  [--coating-method METHOD] [--status STATUS]
  [--programme-ref REF]`, `ptanline show CODE`.
- `ptanline status CODE draft|active|suspended|retired
  [--on DATE]` — approval and retirement are second-person;
  retirement needs no approved batch or unverified record.
- `ptanline report [--bottom-cell CELL] [--as-of DATE]` —
  exits 1 on failed or stale coating or stability evidence,
  unverified records, no approved batch or watch/stop checks.
- `ptanrun add CODE --line LINE --run-ref REF
  --coated-on DATE --substrate-count N --good-count N
  --thickness-nm N --uniformity-bp N` — active line only,
  throughput gate exact; yield, A-D grade and result against
  the line's promises derived; starts recorded.
- `ptanrun list [--line LINE] [--site SITE] [--grade GRADE]
  [--result RESULT] [--status STATUS]`, `ptanrun show CODE`.
- `ptanrun status CODE recorded|verified|void [--on DATE]` —
  verification is second-person.
- `ptanbatch add CODE --line LINE --run RUN --batch-ref REF
  --measured-on DATE --cell-count N --good-cells N
  --voc-mv N --jsc-ma-cm2-milli N --fill-factor-bp N` —
  verified run of that line only; run-yield gate exact;
  efficiency, A-D grade and result derived; starts received.
- `ptanbatch list [--line LINE] [--run RUN] [--site SITE]
  [--grade GRADE] [--result RESULT] [--status STATUS]`,
  `ptanbatch show CODE`.
- `ptanbatch status CODE received|approved|rejected
  [--on DATE]` — approval is second-person and refused for
  failed or D-grade batches; an aged batch cannot be
  rejected.
- `ptancheck add CODE --batch BATCH --checked-on DATE
  --stress-kind light_soak|damp_heat|thermal_cycle|mppt_tracking
  --aged-hours N --retained-bp N` — approved batch only;
  degradation and sound/watch/stop health derived, stop
  fails, bands tightened per stress; one live check per
  batch, stress and day; starts recorded.
- `ptancheck list [--line LINE] [--batch BATCH] [--site SITE]
  [--stress-kind KIND] [--health HEALTH] [--result RESULT]
  [--status STATUS]`, `ptancheck show CODE`.
- `ptancheck status CODE recorded|verified|void [--on DATE]`
## Green ammonia shipping corridor terminal operations

Export and import cargo terminals for green ammonia shipped
along a corridor: terminals, storage spheres, loading calls
and safety checks. Distinct from e-fuels production (`ef*`),
green-corridor bunkering (`gcb*`) and the hydrogen terminal
(`hxt*`).

- `nh3terminal add CODE --site SITE --corridor-ref REF
  --terminal-ref REF --role export|import
  --transfer-mode marine_arm|flexible_hose
  --commissioned-on DATE --berth-count N
  --storage-capacity-tonnes N --max-loading-rate-tph N
  --max-turnaround-hours N --min-purity-bp N
  --max-water-ppm N` — transfer-mode berth and rate caps,
  storage per berth, role purity floor and water ceiling,
  one live terminal reference per corridor per site; starts
  draft.
- `nh3terminal list [--site SITE] [--role ROLE]
  [--transfer-mode MODE] [--status STATUS]
  [--corridor-ref REF]`, `nh3terminal show CODE`.
- `nh3terminal status CODE draft|active|suspended|retired
  [--on DATE]` — approval and retirement are second-person;
  retirement needs no approved sphere or unverified record.
- `nh3terminal report [--role ROLE] [--as-of DATE]` — exits
  1 on failed or stale calls or check evidence, unverified
  records, no approved sphere or watch/stop checks.
- `nh3sphere add CODE --terminal TERMINAL --sphere-ref REF
  --filled-on DATE --capacity-tonnes N
  --inventory-tonnes N --purity-bp N --water-ppm N` —
  premium/standard/off-spec grade and result against the
  terminal's promises derived; starts registered.
- `nh3sphere list [--terminal TERMINAL] [--site SITE]
  [--grade GRADE] [--result RESULT] [--status STATUS]`,
  `nh3sphere show CODE`.
- `nh3sphere status CODE
  registered|approved|emptied|quarantined [--on DATE]` —
  approval is second-person and refused for off-spec or
  failed spheres; emptied needs every tonne drawn,
  quarantined needs none drawn.
- `nh3call add CODE --terminal TERMINAL --sphere SPHERE
  --call-ref REF --loaded-on DATE --loaded-tonnes N
  --duration-hours-milli N --purity-bp N --water-ppm N` —
  active terminal and approved sphere of that terminal
  only; remaining-inventory and sphere-purity gates exact;
  loading rate, A-D loading grade and result derived;
  starts recorded.
- `nh3call list [--terminal TERMINAL] [--sphere SPHERE]
  [--site SITE] [--loading-grade GRADE] [--result RESULT]
  [--status STATUS]`, `nh3call show CODE`.
- `nh3call status CODE recorded|verified|void [--on DATE]`
  — verification is second-person.
- `nh3check add CODE --terminal TERMINAL --checked-on DATE
  --detector-coverage-bp N --max-nh3-ppm N
  --relief-coverage-bp N --exclusion-breaches N` —
  sound/watch/stop health derived, stop fails, bands
  tightened for marine-arm terminals; one live check per
  terminal per day; starts recorded.
- `nh3check list [--terminal TERMINAL] [--site SITE]
  [--health HEALTH] [--result RESULT] [--status STATUS]`,
  `nh3check show CODE`.
- `nh3check status CODE recorded|verified|void [--on DATE]`
  — verification is second-person.
