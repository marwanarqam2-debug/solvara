# Solvara

Solvara is a production-quality command-line tool for operating a
renewable-energy generation fleet: generation sites, solar arrays, wind
turbines, battery storage and inverters, metering and settlements in
USD cents, maintenance and safety, crew, contracts, forecasting,
grid operations, and a full audit trail. Solar and wind can also be
operated as one co-located hybrid plant behind a shared
interconnection, with combined forecasting and curtailment allocated
between the technologies by a declared rule.

It is a single-file-database tool (SQLite) with no runtime dependencies,
built for a small operations team that needs exact arithmetic and honest
state machines rather than a spreadsheet.

## Install and run

Three supported ways in, all from this checkout:

| Way | Command | State lives in |
| --- | --- | --- |
| Local (uv) | `make setup`, then `make run ARGS="--help"` | a SQLite file you name |
| Docker Compose | `docker compose run --rm solvara --actor ops.lead init` | the `solvara-data` volume |
| Devcontainer | open the folder in VS Code, "Reopen in Container" | the same `solvara-data` volume |

The local path needs Python 3.10+ and
[uv](https://docs.astral.sh/uv/); there are no runtime dependencies
beyond the standard library. The Compose runtime is read-only
apart from its data volume and already supplies
`--db /data/solvara.db`, so arguments after the service name are
plain solvara arguments. Set `SOLVARA_ACTOR` and mutations need no
`--actor` flag; `docker compose down -v` deletes the fleet
database. See [Contributing](CONTRIBUTING.md) for the three
contributor setups.

## Quick start

```console
$ solvara --db fleet.db --actor ops.lead init
$ solvara --db fleet.db --actor ops.lead site add SITE-01 --name "North Field" --kind hybrid --grid-limit-kw 1000
$ solvara --db fleet.db --actor ops.lead asset add PV-01 --site SITE-01 --kind solar_array --name "Array 1" --rated-kw 500
$ solvara --db fleet.db --actor ops.lead asset status PV-01 installed
$ solvara --db fleet.db --actor ops.lead asset status PV-01 operating
$ solvara --db fleet.db site capacity SITE-01
```

Every command accepts `--json` for machine-readable output. Mutations
require `--actor` (or `SOLVARA_ACTOR`) and are written to the audit
trail in the same transaction as the change.

## Conventions

- Money is USD cents (integers); energy is watt-hours; power is watts.
  Decimal input is parsed exactly and fractional units are refused.
- All timestamps are ISO-8601 with a timezone offset, stored in UTC.
- Exit codes: `0` answered, `1` negative or partial answer (not found,
  conflict, over a limit), `2` unusable input or environment.
- Entity codes are uppercase (`SITE-01`, `PV-01`) and stable in exports.

## What it covers

- Sites and assets (solar arrays, wind turbines, batteries, inverters)
  with lifecycle state machines and grid-limit capacity checks, plus
  telemetry channels, meters and cumulative readings with exact
  milli-unit values, monotonicity, resets and data-quality reporting.
- Grid connection agreements and interconnection queue operations
  (studies, deposits, upgrades, milestones, withdrawals) with a
  per-cluster queue report, operator instructions and curtailment
  windows with effective-limit lookup and export compliance
  replayed against the ceiling.
- Solar/wind hybrid co-location: plants behind one point of
  interconnection, enrolled components with snapshotted nameplate,
  combined forecasts with derived expected curtailment, curtailment
  allowances split pro-rata, by priority or equally, and metered
  output intervals with derived clipping.
- Tariffs, interval-priced settlements, price indices and escalation
  clauses, settlement disputes and billing adjustments; contracts
  (PPA/offtake/lease/service) with billing cycles anchored on the
  contract start day, invoicing from fixed fees plus finalized
  settlements, exact payment accumulation, and overdue reporting.
- Corporate renewable PPA procurement: buyers with 24/7
  carbon-free-energy targets, physical and virtual contracts, hourly
  matching, additionality evidence, REC serial blocks, settlement,
  and portfolio/contract reports that separate uncovered buyers
  from below-target ones and silent contracts from draft ones.
- Contractors, assignments and cost entries with period cost and
  performance reporting (only actual/approved money reaches the
  kind and contractor splits), availability guarantees measured
  capacity-weighted over the elapsed slice with capped LD
  exposure, and document control where approving a revision
  supersedes the last and an operating asset's manual cannot be
  withdrawn.
- Work orders gated by lockout/tagout safety permits, inspections,
  faults and outages; battery dispatch with state-of-charge
  projection and measured completion variance, and BESS fire-safety
  operations.
- Generation forecasts with recorded inputs (source, confidence,
  availability assumption), capacity-ceiling validation, revision
  supersession and accuracy scoring against metered generation;
  virtual power plant aggregation with dispatch, market bids, baselines and
  settlements; performance reporting, JSON export/import,
  backup/restore, health, metrics, user roles and audit trail.
- Preventive maintenance plans with anchored day/month intervals,
  idempotent occurrence generation over a horizon, due/overdue and
  compliance reporting, and estimated-hours workload forecasts.
- Safety incident investigations with root-cause recording and
  corrective actions verified by a second person; site access
  permits with induction/escort rules and a live muster list.
- Crew certifications and shift scheduling with overlap, rest, length,
  and duty-certification rules; spare-part consumption per work order.
- Asset warranties with claim limits as a real budget, second-person
  claim decisions, and expiring-cover reporting; environmental
  reporting (avoided CO2e at regional emission factors,
  renewable-energy certificates with remainders, bulk CSV import
  with per-row typed failures).
- Asset decommissioning plans with ordered safety steps, blocker
  checks (permits, work, faults, outages, dispatch), second-person
  approval, and meter retirement; sites decommission only when every
  asset is done. Plant-level restoration programs then carry the
  remaining obligation: work packages with actuals on completion,
  waste manifests with gate-stated recycling, financial-assurance
  bonds that gate activation and release, and second-person
  verified surveys — completion needs every asset decommissioned
  and a passing final survey, and the portfolio report exits `1`
  on drifting restoration.
- Dynamic line rating for transmission corridors: lines declare a
  static/emergency rating envelope, span sensors activate only with
  calibration in date, weather assessments derive the dynamic
  rating and its limiting factor (never typed), and capacity
  bookings confirm second-person only inside the latest verified
  rating — headroom reporting exits `1` on stale, derated,
  over-booked or uninstrumented lines.
- Demand-response aggregator settlement: aggregators declare a
  capacity envelope and participant share, programs commit inside
  it at availability/performance/penalty prices (activation
  second-person, overlapping commitments bounded by the envelope),
  dispatch events derive curtailment from baseline against actual,
  and settlements price a non-overlapping period from verified
  events — performance capped at dispatched energy, shortfall
  penalised, negative nets kept by the aggregator — with portfolio
  reporting that exits `1` on idle, overdue or underperforming
  aggregators.
- Vehicle-to-grid aggregator settlement: pools bid many vehicles as
  one market participant under an aggregator fee and a per-kWh
  battery-degradation rate, members enrol with export limits and
  state-of-charge floors that keep driver range, settlement periods
  split energy revenue and availability payments net of fee and
  imbalance penalty, and member allocations are capped cumulatively
  at the exported energy and net distributable cents — approval is
  second-person, held shares flag in the pool report, and a period
  only closes paid once allocations cover the net exactly.
- Agrivoltaic water-energy nexus operations: systems promise a
  daily water budget, solar-share target and specific-energy
  ceiling (Wh per m3 pumped); pumping runs derive specific
  energy and confirm second-person inside the daily budget,
  daily balances verify second-person, and seasonal allocations
  cap water and energy together — with portfolio reporting that
  exits `1` on stale, over-budget, solar-missed, low-storage or
  allocation-exceeded systems.
- Offshore wind O&M logistics: port bases promise distance,
  berths, shore area, crane capacity and draft; staging lots park
  major components inside that crane capacity with reservations
  and minimum-stock promises, heavy lifts approve second-person
  inside crane and wind limits, and campaign mobilisations
  package technicians, vessel days, helicopter hours and budget
  without overlapping the same kind from the same base — with
  shore-readiness reporting that exits `1` on missing critical
  stock, below-minimum lots, near-limit approved lifts or
  overrun mobilisations.
- Battery recycling traceability: passports follow one battery by
  unique serial and chemistry from retirement, custody transfers
  chain named parties continuously with second-person receipt,
  processing lots decay mass stage by stage into a terminal
  hydromet, pyromet or direct-recycling step, and element assays
  cap recovered metal by theoretical content and chemistry —
  with trace reporting that exits `1` on quarantine, stale
  dispatch, missing arrival or unproven recovery.
- Geothermal brine lithium extraction: fields fix reservoir,
  technology, design flow, feed grade and recovery target with
  nameplate output derived; extraction batches cap recovered
  lithium by feed content and track spent-brine reinjection,
  brine assays derive the magnesium-to-lithium ratio, and
  product lots cap contained lithium by what their verified
  batch recovered — with brine reporting that exits `1` on
  below-target recovery, poor reinjection, stale or difficult
  chemistry, or long-stored product.
- Pumped-hydro cavern operations: caverns promise head, usable
  volume, an operating level band, maximum flow and a seepage
  limit, with inventory and potential energy derived from
  confirmed water movements; pump-turbine units are checked
  against the hydraulic power the head delivers, movements cap
  implied efficiency by the declared efficiency, and inspections
  judge seepage against the limit — with cavern reporting that
  exits `1` on missing units, overdue or failed inspections,
  stale planned movements or weak realised round-trip efficiency.
- Solar canopy parking operations: canopies promise bay
  capacity, covered area, generating capacity, clearance and
  snow/wind loads, with density and area per bay banded; bays
  fit their kind and only EV bays carry standard-rating
  chargers, sessions cap charged energy by the charger and
  solar share by the canopy nameplate, and inspections judge
  deflection and ponding — with canopy reporting that exits
  `1` on missing bays, overdue or failed inspections, stale
  sessions or chargers outrating the canopy.
- Wind repowering operations: projects fix the grid export cap,
  baseline and target annual energy and permit reference, with
  approval gated on new capacity beating the old; turbine
  positions check clearance and specific power inside the cap,
  works drive turbine events in the same transaction, and
  assessments judge noise, flicker, wake, bird/bat and grid
  compliance against permit limits — reporting exits `1` on no
  uplift, overdue works, unverified assessments or passed COD.
- Tidal lagoon operations: lagoons fix basin area, wall, mean
  range, operating level band, export cap and consent, with
  approval gated on sluice discharge that exchanges the tidal
  prism inside half a tidal cycle; bulb turbines state a head
  band inside the level span, and ebb/flood generation cycles
  cap predicted and actual energy by basin physics and by the
  commissioned nameplate — reporting exits `1` on slow exchange,
  sluice maintenance, stale cycles or low realisation.
  approval gated on a layout whose new capacity beats the old;
  turbine positions check blade-tip clearance and specific power
  inside the export cap, works sequence dismantling, crane lifts
  and commissioning driving turbine events in the same
  transaction, and noise, shadow-flicker, wake, bird/bat and
  grid-compliance assessments judge figures against permit
  limits — with project reporting that exits `1` on no uplift,
  overdue works, unverified or failed assessments, or a passed
  target COD.
- Solar thermal district operations: plants fix the design
  supply/return regime, peak and annual demand, target solar
  fraction, seasonal pit/tank/borehole storage and backup
  capacity, with approval gated on a collector field covering
  peak with backup; collector arrays band specific power and
  cap the field at twice peak, day records close the heat
  balance against the irradiation ceiling, and stagnation,
  freeze, glycol, pressure, leakage and insulation checks judge
  figures against their limits — with plant reporting that
  exits `1` on a below-target solar fraction, unverified,
  failed or overdue checks, or stale day records.
- Floating wind mooring integrity operations: units fix the
  platform and anchor kinds, water depth, rotor and hub geometry,
  per-line design tension, watch circle and planned line count,
  with approval gated on the full spread whose weakest line holds
  twice design tension; mooring lines band scope against depth
  and cap pretension at design, surveys record tension and
  offset evidence against physical ceilings, and corrosion,
  fatigue, abrasion, marine-growth, anchor-drag and
  tension-sensor checks judge figures against their limits —
  with unit reporting that exits `1` on a short spread,
  high tension, offset outside the watch circle, unverified,
  failed or overdue checks, or stale surveys.
- Offshore substation and subsea export cable operations:
  substations fix platform kind, array-to-export voltage step-up,
  rating, water depth, distance to shore and planned circuits,
  with approval gated on live circuit rating covering the
  substation rating; circuits band route length against the
  distance to shore and match export voltage, joints and repair
  splices pin chainage along the route, burial surveys record
  exposed cable as evidence, thermal checks judge conductor
  temperature and load against their limits, and faults need a
  tested repair splice before they can close — with substation
  reporting that exits `1` on short or under-capacity circuits,
  open faults, exposed or stale surveys, or unverified, failed
  or overdue thermal checks.
- PV module end-of-life recycling operations: plants fix design
  intake, storage, recovery target and hazardous cap, with
  approval gated on operating dismantling capacity covering
  design intake; intake batches band average module mass and
  declared hazardous fraction, recovery runs close the mass
  balance into glass, silicon, silver and copper yields beside
  the hazardous fraction and residue, and offtake certificates
  never exceed verified recovered mass — with plant reporting
  that exits `1` on quarantined batches, unverified runs,
  unconfirmed certificates, below-target recovery, or stale runs.
- Guarantees-of-origin registry and portfolio carbon accounting:
  accounts per holder and scheme (EU GO, UK REGO, US REC, I-REC)
  fix the expiry window and grid/residual emission factors;
  issuance certifies one serial per MWh of a metered vintage with
  serial-overlap and meter/vintage double-count guards; transfers
  and cancellations share one issued balance so a MWh cannot be
  claimed twice, and audit statements derive issued, transferred,
  cancelled, expired and residual quantities with avoided and
  residual emissions, with account reporting that exits `1` on
  expired or expiring balance, unverified issuances, unconfirmed
  movements, or stale statements.
- Wave-energy converter arrays: devices (point absorber,
  oscillating water column, overtopping, attenuator, surge flap)
  fix rated power, capture width, depth and operating versus
  survival significant wave height at one array position each;
  mooring lines carry anchor, design load, pretension and
  inspection dates, installed second-person; power take-off
  systems fix the hydraulic pressure envelope (rated, relief,
  fluid, accumulator) with one active per device; PTO tests
  measure absorbed against electrical power in a stated sea
  state with derived efficiency and outcome; survival-mode
  events record storm entries at the survival threshold and
  second-person exits, with array reporting that exits `1` on
  missing or failed or overdue moorings, no active PTO,
  unverified, stale or failed tests, or stale survival entries.
  Distinct from tidal stream turbines and tidal lagoons.
- Solar forecasting and irradiance sensor network: stations fix
  one forecasting-grade sensor (pyranometer, pyrheliometer,
  reference cell, sky imager) per site and orientation with its
  calibration cadence, operating only under a verified passing
  calibration; calibrations record drift and uncertainty against a
  named reference with result-consistent pass bands and derived
  expiry; forecast runs are one model issue over one valid window,
  published second-person without overlapping a live issue of the
  same model; accuracy scores close a run with mutually consistent
  MAE/RMSE/bias/MAPE/skill/coverage and a derived letter grade;
  nowcast alerts raise a signed irradiance change, acknowledged
  then cleared second-person, with station reporting that exits
  `1` on lost or expiring calibration cover, unverified
  calibrations, unscored published runs, open critical alerts, or
  mean MAPE above threshold. Distinct from weather observations
  and asset telemetry.
- CSP tower receiver operations: towers bind a tower plant to its
  heliostat field and receiver with height, aim-point and flux
  envelopes, operating only under a verified passing flux map and
  thermal-stress check; per-heliostat pointing calibrations,
  receiver panel stress checks and measured flux maps carry
  result-consistent pass bands and derived expiry, verified
  second-person, with tower reporting that exits `1` on lost or
  expiring cover, unverified records, verified failures or an
  under-calibrated field. Distinct from mirror washing, thermal
  dispatch and plant output.
- Enhanced geothermal stimulation: injector, producer and monitor
  wells fix a drilled depth, reservoir interval, target temperature
  and pressure/rate envelope; stimulation stages pump a planned
  fluid/proppant programme inside that envelope, one stage at a
  time, closed second-person; microseismic monitor arrays fix the
  detection threshold every located event is judged against, with
  a magnitude-derived green/amber/red traffic light; flow tests
  (injectivity, productivity, step-rate, falloff) prove
  connectivity with a derived index and grade; well reporting
  exits `1` on unverified red events, stale pumping, completed
  stages with no verified flow test, or no active monitor cover.
  Distinct from hydrothermal geothermal plants, shallow geoheat
  boreholes and desalination brine.
- Offshore foundation scour protection: monopile, jacket, tripod
  and gravity foundations fix a design scour allowance and
  protection radius (gravity bases carry no pile); multibeam, ROV,
  diver and sonar surveys record pit depth, extent, exposed pile
  and remaining coverage with derived severity and coverage
  grades, verified second-person; rock placements agree mass,
  footprint and layer thickness on a placed density, keep two
  stones of layer and stone stable in the tidal current, one
  vessel per pit, closed second-person; cable protections guard
  the array-cable approach with kind/burial agreement; foundation
  reporting exits `1` on action/critical scour, patchy coverage,
  stale or missing surveys, unverified records, stale placements
  or no verified cable guard. Distinct from floating mooring
  integrity and offshore logistics.
- Green-steel hydrogen DRI plant: reduction shafts fix a feed
  kind, daily capacity, temperature ceiling and hydrogen-fraction
  window; electrolyser, pipeline, storage and blend supply
  trains fix delivery capacity, purity floor and reserve hours;
  quality lots assay metallization, carbon, gangue and fines
  with the prime/standard/offspec/reject grade and specific
  hydrogen consumption derived, verified second-person; safety
  checks cover hydrogen and CO leaks, oxygen ingress, refractory
  temperature, pressure relief, inert purge and e-stop, pass/fail
  derived in each kind's direction; shaft reporting exits `1`
  on failed or stale checks, unverified records, reject or
  prime share, specific hydrogen or no active supply cover.
  Distinct from hydrogen production/storage, the hydrogen
  network and e-fuels: hydrogen is the reductant, iron the
  product.
- Direct air capture sorbent plant: solid-sorbent contactors fix
  sorbent kind, regeneration mode, bed mass, frontal area and air
  flow (face velocity derived and capped), nominal daily capture
  capped against sorbent mass, a sorbent temperature ceiling and
  a product purity floor; regeneration cycles agree mode,
  pressure, steam and peak temperature with the bed and derive
  recovery, specific energy and pass/fail; product purity assays
  derive the composition remainder, a storage/industrial/reject
  grade and a result against the contactor floor; sorbent ageing
  assays derive capacity retention and a healthy/watch/replace
  health grade; contactor reporting exits `1` on failed or stale
  cycles, purity or ageing evidence, unverified records, low
  mean recovery or sorbent watch/replace. Distinct from CCUS
  point-source capture, transport and storage: the feed is
  ambient air and the sorbent is cycled in place.
- Sustainable aviation fuel (SAF) e-kerosene plant: synthesis
  trains fix route (Fischer-Tropsch, methanol-to-jet,
  alcohol-to-jet), catalyst pairing, temperature ceiling and
  yield floor; feedstock lots of electrolytic hydrogen and
  captured or biogenic CO2 fix purity floors and carbon caps
  per kind, with usable quantity and fossil saving derived;
  fuel batches derive yield, specific energy, a
  certified/blend-only/off-spec SAF grade from aromatics,
  sulphur, freeze and flash points, density, water and carbon
  intensity, blend eligibility as the lesser of grade and route
  caps, and result against the train yield floor; quality
  assays re-derive grade and blend from stored-fuel evidence;
  train reporting exits `1` on failed or stale batches or
  assays, unverified records, low mean yield or an off-spec
  latest assay. Distinct from e-fuels ammonia/methanol, green
  hydrogen and direct air capture: the product is a jet-range
  liquid judged on fuel specification.
- Industrial heat-pump fleet: units fix source kind, refrigerant
  and compressor with rated heat and power (rated COP derived), a
  source/sink temperature envelope whose sink ceiling agrees with
  the refrigerant and a promised minimum COP; source and sink
  loops agree medium with side and derive delta-T, capacity and
  velocity; performance runs derive COP, lift, efficiency grade
  and pass/fail against the promise, with seasonal COP
  energy-weighted over verified runs; refrigerant checks derive
  leak share and tight/watch/repair health; unit reporting exits
  `1` on failed or stale runs or refrigerant evidence, missing
  loops, unverified records, low seasonal COP or refrigerant
  watch/repair. Distinct from district heating, geoheat,
  long-duration thermal storage and building retrofit.
- Green cement kiln electrification: kiln lines fix kiln and
  heating kind (plasma, induction, resistive, microwave) with
  rated clinker output and electric power (specific electric
  energy derived), a burning-temperature ceiling that agrees
  with the heating kind, and two promises -- minimum electric
  share and maximum carbon intensity per tonne of clinker;
  alternative-fuel lots carry per-kind moisture, chlorine and
  calorific envelopes with usable quantity, usable energy and
  fossil share derived; clinker batches count process, fuel and
  electricity carbon dioxide, deriving total emissions, carbon
  intensity and a low-carbon/transitional/conventional/off-spec
  grade (the free-lime/alite quality window overrides) and
  pass/fail against both promises compared exactly; emissions
  checks derive clean/watch/breach stack health; line reporting
  exits `1` on failed or stale batches or emissions evidence,
  missing fuel lots, unverified records, mean intensity above
  the promise, electric share below it or latest watch/breach.
  Distinct from carbon capture, green-steel direct reduction
  and building retrofit.
- Maritime green-corridor bunkering: terminals fix one fuel
  (green methanol or ammonia), delivery mode with storage and
  rate caps, a carbon ceiling, purity floor and berth draft
  limit; fuel parcels derive green/transition/off-spec grade
  and result against the terminal's promises; vessel calls
  derive delivered energy, A-D carbon grade, tank fill and mean
  rate under exact rate, draft and parcel-remaining gates;
  safety checks derive sound/watch/stop health with
  ammonia-tightened bands; terminal reporting exits `1` on
  failed or stale calls or safety evidence, unverified
  records, no approved parcel or watch/stop safety. Distinct
  from offshore marine operations, the hydrogen network and
  SAF e-kerosene.
- Data-centre waste-heat recovery: plants capture hall heat
  from CRAC air, a liquid loop or immersion for a greenhouse,
  aquaculture, process-preheat or absorption-cooling sink,
  with source envelope caps and supply/efficiency promises;
  exchangers derive prime/standard/degraded grade; delivery
  runs derive recovered power and energy from flow and lift,
  recovered share of IT load and A-D efficiency grade under
  exact gates; water checks derive sound/watch/stop health
  with immersion-tightened bands; plant reporting exits `1`
  on failed or stale runs or water evidence, unverified
  records, no approved exchanger or watch/stop water.
  Distinct from district heating, industrial heat pumps and
  building retrofit.
- CO2-cured concrete plant: curing chambers fix one product
  (precast, masonry block or paver) and chamber mode (sealed,
  tunnel or drum) with capacity and CO2 concentration caps, a
  supply purity floor, and minimum mineralised uptake and
  strength promises; CO2 supply lots derive premium/standard/
  off-spec grade and result against the chamber's floor;
  concrete batches derive mineralised uptake (injected minus
  vented), uptake per cubic metre, uptake efficiency and A-D
  strength grade under exact capacity, concentration and
  lot-remaining gates; chamber checks derive sound/watch/stop
  health with sealed-tightened bands; chamber reporting exits
  `1` on failed or stale batches or check evidence, unverified
  records, no approved lot or watch/stop checks. Distinct from
  green cement kiln electrification and CCUS.
- Offshore hydrogen production: platforms (fixed jacket,
  semi-submersible, spar or tension-leg) fix one power source
  (offshore wind, wind-wave or grid cable) with kind depth,
  deck-power and export-pressure caps, a credible hydrogen rate
  ceiling, and minimum efficiency and purity promises;
  electrolyser stacks derive prime/standard/degraded grade and
  result against the platform's promise; production runs derive
  LHV efficiency, specific energy, export share, seawater intake
  per kilogram and A-D efficiency grade under exact rated-power,
  rate, pressure, unity and stoichiometric gates; marine safety
  checks derive sound/watch/stop health with floating-tightened
  bands; platform reporting exits `1` on failed or stale runs or
  marine evidence, unverified records, no approved stack or
  watch/stop checks. Distinct from onshore hydrogen production,
  the hydrogen network, marine operations and offshore
  substations.
- EV battery-swap station network: swap stations fix one
  vehicle kind (passenger car, van or truck) and swap mode
  (robotic, drive-through or manual-assist) with bay and
  pack-slot caps, turnaround floors, and ready-charge and
  pack-health promises; pack inventory lots derive premium/
  standard/off-spec grade and result against the station's
  floor; swap transactions derive charge gain, energy handed
  over and A-D turnaround grade under exact lot-remaining,
  lot-health and already-ready gates; safety checks derive
  sound/watch/stop health with robotic-tightened bands;
  station reporting exits `1` on failed or stale swaps or
  check evidence, unverified records, no approved lot or
  watch/stop checks. Distinct from EV charging/V2G,
  second-life packs and the gigafactory.
- Perovskite tandem pilot lines: lines fix one bottom cell
  (silicon heterojunction, silicon TOPCon or CIGS) and coating
  method (slot-die, blade, vapour or hybrid) with width,
  throughput and uniformity caps, yield floors and efficiency
  target floors; coating runs derive yield, A-D grade and
  result against the line's promises; tandem batches derive
  efficiency from Voc, Jsc and fill factor and its A-D grade
  against target under exact run-yield gates; stability
  checks derive degradation and sound/watch/stop health with
  stress-tightened bands; line reporting exits `1` on failed
  or stale coating or stability evidence, unverified records,
  no approved batch or watch/stop checks. Distinct from PV
  manufacturing and PV recycling.
- Green ammonia shipping corridor terminals: export and
  import cargo terminals fix transfer mode (marine loading
  arm or flexible hose) with berth and loading-rate caps,
  storage per berth, and purity/water promises; storage
  spheres derive premium/standard/off-spec grade and result
  against the terminal's promises, remaining inventory
  derived from calls; loading calls derive loading rate and
  A-D loading grade under exact remaining-inventory and
  sphere-purity gates; safety checks derive sound/watch/stop
  health with marine-arm-tightened bands; terminal reporting
  exits `1` on failed or stale calls or check evidence,
  unverified records, no approved sphere or watch/stop
  checks. Distinct from e-fuels production, green-corridor
  bunkering and the hydrogen terminal.
- Battery dispatch plans: fixed-power charge/discharge windows with
  efficiency-aware state-of-charge projection, continuity checks
  between plans, measured completion variance, and throughput /
  equivalent-cycle reporting.
- Performance reporting (capacity factor, availability, specific
  yield), JSON export/import, backup/restore with a scratch-restore
  drill (`backup-drill`) that proves a backup restores and matches
  the live manifest, health, metrics, user roles, and a full audit
  trail.
- Virtual power plant aggregation: portfolios under one market
  zone, enrolled assets contracted inside their ratings, dispatch
  signals and market bids bounded by active enrolled capacity,
  performance baselines and availability declarations verified
  second-person, and settlements priced from completed dispatch
  energy, with portfolio, dispatch, market and availability
  reporting that exits `1` on concern.
- Grid-forming inverters and synthetic inertia: units declare
  control law, inertia constant, droop and fault-current capability,
  activation gated on a second-person verified tuning test within
  tolerance, service contracts sold only from real headroom,
  response events scored against the swing equation, and
  availability settlements paid pro-rata to minutes available.

## Battery dispatch example

```console
$ solvara --db fleet.db --actor ops.lead asset add BAT-01 --site SITE-01 --kind battery --name "Battery 1" --rated-kw 250 --capacity-kwh 1000
$ solvara --db fleet.db --actor ops.lead asset status BAT-01 installed
$ solvara --db fleet.db --actor ops.lead asset status BAT-01 operating
$ solvara --db fleet.db --actor ops.lead battery plan DP-01 --asset BAT-01 --direction charge --starts-at 2026-01-01T00:00:00Z --ends-at 2026-01-01T02:00:00Z --power-kw 100 --initial-soc-percent 40 --efficiency-percent 92.5
$ solvara --db fleet.db --actor ops.lead battery complete DP-01 --final-soc-percent 57
$ solvara --db fleet.db battery soc BAT-01
```

The plan projects 58.50% state of charge (200 kWh in, 185 kWh stored
after efficiency); completion records the measured 57% and reports the
-150 bp variance instead of hiding it. A following plan must start from
57% unless a state-of-charge reset is recorded with a note.

## Operator reports example

The same database answers the weekly questions -- is every
operating asset covered by an approved manual, is anything
overdue for review, and is the O&M budget inside its phase?
Reports exit `1` on the negative answer, so they drop straight
into a cron wrapper:

```console
$ solvara --db fleet.db --actor ops.lead document add DOC-FLEET-MANUAL --revision 1 --kind manual --title "Fleet manual" --review-due-on 2027-01-01
$ solvara --db fleet.db --actor doc.controller document approve DOC-FLEET-MANUAL --revision 1 --effective-on 2026-03-01
$ solvara --db fleet.db document coverage --as-of 2026-03-15
$ solvara --db fleet.db document review --as-of 2026-03-15 --within-days 90
$ solvara --db fleet.db --actor ops.lead budget add BUD-01 --year 2026 --amount-usd 1200 --site SITE-01
$ solvara --db fleet.db --actor ops.lead budget allocate BUD-01 --category labour --month 1 --amount-usd 600
$ solvara --db fleet.db --actor ops.lead budget allocate BUD-01 --category parts --month 2 --amount-usd 600
$ solvara --db fleet.db --actor finance.lead budget approve BUD-01
$ solvara --db fleet.db budget variance BUD-01 --as-of 2026-01-31
$ solvara --db fleet.db budget overspend --year 2026 --as-of 2026-01-31
```

One fleet-wide manual (no site, no asset) covers both operating
assets; only the approved revision counts, and its review date
flags in `document review` once it passes. Budget approval needs
allocations summing to the amount exactly, by a second person,
and January variance phases only the January labour cell -- the
forecast is actuals plus allocations still to come. The
[getting-started tour](docs/getting-started.md) walks the lease,
training and preventive-plan reports the same way, and the
[runbook](docs/runbook.md) sets the daily, weekly and monthly
cadence.

## Data and safety

- One SQLite file; created `0600`, as are exports and backups.
- Every mutation requires a named actor and writes an audit entry in
  the same transaction as the change. Once users are registered,
  viewers are read-only and only admins manage users, import, or
  restore. This is attribution-grade control over a local file, not
  authentication; see [SECURITY.md](SECURITY.md).
- Partial answers (estimated readings, unknown battery state of
  charge, partial settlements) exit `1` and say so in JSON; they are
  never reported as clean success.
- Nothing is pushed or published by the tool; export, backup, and
  restore are explicit local file operations.

## Development

```console
$ make setup     # locked dev toolchain from uv.lock
$ make check     # lint, format check, strict mypy, duplication, tests
$ make test TEST=tests/test_weather.py
$ make coverage  # full suite with the coverage gate
$ make ci        # check + coverage + dependency audit, as in CI
```

The Makefile wraps the locked uv toolchain and CI runs the same
targets, so local and CI commands cannot drift; without make, run
the uv commands in the [development guide](docs/development.md)
directly. Coverage is gated at the measured level in
`pyproject.toml`; duplication ceilings only ratchet down. The
[getting-started tour](docs/getting-started.md) doubles as an
executable specification: the test suite runs every documented
command in it and in this README against a fresh database.

## End-to-end scenarios

Beyond per-register tests, six scenario suites walk whole operator
workflows through the CLI and check that money, energy and cover
are conserved across registers: month close from metering to a
paid invoice, fault repair from detection to return to service, a
battery soaking a curtailment day, a community-solar month from
enrollment to applied credits, storm recovery from damage to a
settled claim, and greenfield commissioning from an empty database
to a restored backup. The command reference maps each workflow to
its command chain; the runbook gives the operator checks.

## Scale and robustness

Six further suites prove the register at operator scale and
under hostile input: bulk hourly readings and a sixty-site fleet,
a month of telemetry and weather aggregation, SQL-shaped and
unicode names stored literally, corrupt exchange files refused
whole, and concurrent writers serialising without lost updates
or doubled audit rows. Timing bounds in the scale suites are
generous regression guards, and every robustness refusal asserts
that nothing was written.

## Documentation

- [Getting started](docs/getting-started.md)
- [Command reference](docs/commands.md)
- [Architecture](docs/architecture.md)
- [Operations runbook](docs/runbook.md)
- [Observability](docs/observability.md)
- [Security](SECURITY.md)
- [Development guide](docs/development.md)
- [Contributing](CONTRIBUTING.md)
- [Changelog](CHANGELOG.md)

## Licence

MIT. See [LICENSE](LICENSE).
