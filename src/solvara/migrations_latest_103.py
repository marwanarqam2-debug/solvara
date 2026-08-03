"""Schema migration (version 103): perovskite tandem pilot lines.

This register is the operations ledger for a pilot line that
coats a perovskite top cell onto a silicon or CIGS bottom cell
and proves the tandem stack before it scales. A pilot line
fixes its bottom cell, coating method, substrate width and
throughput, and the promises its output is judged against: the
target tandem efficiency, the coating yield floor, the
thickness-uniformity ceiling and the absorber thickness window.
A coating run records substrates in, good substrates out,
measured thickness and uniformity, deriving yield, grade and
pass/fail against the line's promises, never typed. A tandem
batch is one measured quantity of finished cells from one
verified coating run: open-circuit voltage, short-circuit
current density and fill factor derive the tandem efficiency
and its A/B/C/D grade against the line target. A stability
check ages one approved batch under one stress -- light soak,
damp heat, thermal cycling or maximum-power tracking -- and
the retained efficiency derives degradation and a sound /
watch / stop health.

Distinct from PV manufacturing (``pvm_*``: making conventional
modules at factory scale) and PV recycling (``pvre_*``:
recovering material from retired modules): nothing here ships
a product module or dismantles one. The questions are whether
the coating held its window, whether the tandem efficiency met
the pilot target, and whether the stack kept that efficiency
under stress. Approval and verification are second-person
throughout.
"""

from __future__ import annotations

LATEST_103_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        103,
        (
            """
            CREATE TABLE ptan_lines (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                programme_ref TEXT NOT NULL,
                line_ref TEXT NOT NULL,
                bottom_cell TEXT NOT NULL CHECK (bottom_cell IN
                    ('silicon_heterojunction','silicon_topcon','cigs')),
                coating_method TEXT NOT NULL
                    CHECK (coating_method IN
                    ('slot_die','blade','vapour','hybrid')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT NOT NULL,
                substrate_width_mm INTEGER NOT NULL
                    CHECK (substrate_width_mm BETWEEN 50 AND 2000),
                throughput_wafers_day INTEGER NOT NULL
                    CHECK (throughput_wafers_day BETWEEN 1 AND 10000),
                target_efficiency_bp INTEGER NOT NULL
                    CHECK (target_efficiency_bp BETWEEN 1500 AND 4000),
                min_yield_bp INTEGER NOT NULL
                    CHECK (min_yield_bp BETWEEN 5000 AND 10000),
                max_uniformity_bp INTEGER NOT NULL
                    CHECK (max_uniformity_bp BETWEEN 10 AND 2000),
                min_thickness_nm INTEGER NOT NULL
                    CHECK (min_thickness_nm BETWEEN 100 AND 2000),
                max_thickness_nm INTEGER NOT NULL
                    CHECK (max_thickness_nm BETWEEN 100 AND 3000),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (max_thickness_nm > min_thickness_nm),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('active','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired')
                    = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX ptan_lines_idx"
            " ON ptan_lines(site_id, bottom_cell, status)",
            "CREATE UNIQUE INDEX ptan_lines_live_idx"
            " ON ptan_lines(site_id, programme_ref, line_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE ptan_coating_runs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                line_id INTEGER NOT NULL REFERENCES ptan_lines(id),
                run_ref TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                coated_on TEXT NOT NULL,
                substrate_count INTEGER NOT NULL
                    CHECK (substrate_count BETWEEN 1 AND 10000),
                good_count INTEGER NOT NULL
                    CHECK (good_count BETWEEN 0 AND 10000),
                thickness_nm INTEGER NOT NULL
                    CHECK (thickness_nm BETWEEN 50 AND 3000),
                uniformity_bp INTEGER NOT NULL
                    CHECK (uniformity_bp BETWEEN 0 AND 5000),
                yield_bp INTEGER NOT NULL
                    CHECK (yield_bp BETWEEN 0 AND 10000),
                grade TEXT NOT NULL CHECK (grade IN
                    ('A','B','C','D')),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (good_count <= substrate_count),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX ptan_coating_runs_idx"
            " ON ptan_coating_runs(line_id, status, coated_on)",
            "CREATE UNIQUE INDEX ptan_coating_runs_live_idx"
            " ON ptan_coating_runs(line_id, run_ref)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE ptan_batches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                line_id INTEGER NOT NULL REFERENCES ptan_lines(id),
                run_id INTEGER NOT NULL
                    REFERENCES ptan_coating_runs(id),
                batch_ref TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('received','approved','rejected')),
                measured_on TEXT NOT NULL,
                cell_count INTEGER NOT NULL
                    CHECK (cell_count BETWEEN 1 AND 10000),
                good_cells INTEGER NOT NULL
                    CHECK (good_cells BETWEEN 0 AND 10000),
                voc_mv INTEGER NOT NULL
                    CHECK (voc_mv BETWEEN 500 AND 3000),
                jsc_ma_cm2_milli INTEGER NOT NULL
                    CHECK (jsc_ma_cm2_milli BETWEEN 1000 AND 40000),
                fill_factor_bp INTEGER NOT NULL
                    CHECK (fill_factor_bp BETWEEN 1000 AND 10000),
                efficiency_bp INTEGER NOT NULL
                    CHECK (efficiency_bp BETWEEN 0 AND 5000),
                grade TEXT NOT NULL CHECK (grade IN
                    ('A','B','C','D')),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (good_cells <= cell_count),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status <> 'approved'
                    OR approved_by IS NOT NULL)
            )
            """,
            "CREATE INDEX ptan_batches_idx"
            " ON ptan_batches(line_id, status, measured_on)",
            "CREATE UNIQUE INDEX ptan_batches_live_idx"
            " ON ptan_batches(line_id, batch_ref)"
            " WHERE status <> 'rejected'",
            """
            CREATE TABLE ptan_stability_checks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                line_id INTEGER NOT NULL REFERENCES ptan_lines(id),
                batch_id INTEGER NOT NULL REFERENCES ptan_batches(id),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                checked_on TEXT NOT NULL,
                stress_kind TEXT NOT NULL CHECK (stress_kind IN
                    ('light_soak','damp_heat','thermal_cycle',
                     'mppt_tracking')),
                aged_hours INTEGER NOT NULL
                    CHECK (aged_hours BETWEEN 1 AND 10000),
                retained_bp INTEGER NOT NULL
                    CHECK (retained_bp BETWEEN 0 AND 10000),
                degradation_bp INTEGER NOT NULL
                    CHECK (degradation_bp BETWEEN 0 AND 10000),
                health TEXT NOT NULL CHECK (health IN
                    ('sound','watch','stop')),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX ptan_stability_checks_idx"
            " ON ptan_stability_checks(line_id, status, checked_on)",
            "CREATE UNIQUE INDEX ptan_stability_checks_live_idx"
            " ON ptan_stability_checks(batch_id, stress_kind, checked_on)"
            " WHERE status <> 'void'",
        ),
    ),
)
