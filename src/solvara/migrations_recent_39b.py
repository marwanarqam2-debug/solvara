"""Schema migration version 39, second half.

Split verbatim from ``migrations_recent_39`` so each module stays
small; the aggregator concatenates the statement halves
in original order and the registry sequence is unchanged.
"""

from __future__ import annotations

RECENT_39_B_STATEMENTS: tuple[str, ...] = (
    "CREATE INDEX marine_transfers_vessel_idx"
    " ON marine_transfers(vessel_id, status, scheduled_at)",
    "CREATE INDEX marine_transfers_person_idx" " ON marine_transfers(person_name, status)",
    """
            CREATE TABLE marine_port_calls (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                vessel_id INTEGER NOT NULL REFERENCES marine_vessels(id),
                port_name TEXT NOT NULL,
                berth TEXT NOT NULL,
                purpose TEXT NOT NULL CHECK (purpose IN
                    ('crew_change','fuel','cargo','maintenance',
                     'shelter','inspection')),
                eta_at TEXT NOT NULL,
                etd_at TEXT NOT NULL,
                cargo_on_kg INTEGER NOT NULL CHECK (cargo_on_kg >= 0),
                cargo_off_kg INTEGER NOT NULL CHECK (cargo_off_kg >= 0),
                fuel_bunkered_milli_l INTEGER NOT NULL
                    CHECK (fuel_bunkered_milli_l >= 0),
                waste_off_kg INTEGER NOT NULL CHECK (waste_off_kg >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','berthed','departed','cancelled')),
                created_by TEXT NOT NULL,
                berthed_at TEXT,
                departed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (etd_at > eta_at),
                CHECK (status NOT IN ('berthed','departed')
                    OR berthed_at IS NOT NULL),
                CHECK (status NOT IN ('scheduled','cancelled')
                    OR berthed_at IS NULL),
                CHECK ((status = 'departed')
                    = (departed_at IS NOT NULL)),
                CHECK (berthed_at IS NULL OR berthed_at >= eta_at),
                CHECK (departed_at IS NULL
                    OR departed_at >= berthed_at),
                CHECK (purpose != 'fuel'
                    OR fuel_bunkered_milli_l > 0),
                CHECK (purpose != 'cargo'
                    OR cargo_on_kg + cargo_off_kg > 0)
            )
            """,
    "CREATE INDEX marine_port_calls_vessel_idx" " ON marine_port_calls(vessel_id, status, eta_at)",
    """
            CREATE TABLE marine_permits (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                vessel_id INTEGER REFERENCES marine_vessels(id),
                permit_kind TEXT NOT NULL CHECK (permit_kind IN
                    ('marine_operations','diving','lifting',
                     'cable_work','exclusion_zone','helicopter_ops')),
                authority TEXT NOT NULL,
                reference TEXT NOT NULL,
                valid_from TEXT NOT NULL,
                valid_to TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','revoked')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (valid_to > valid_from),
                CHECK (permit_kind NOT IN
                        ('diving','lifting','helicopter_ops')
                    OR vessel_id IS NOT NULL),
                CHECK (status != 'draft' OR approved_by IS NULL),
                CHECK (status NOT IN ('active','suspended','expired')
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (approved_on IS NULL
                    OR approved_on <= valid_to)
            )
            """,
    "CREATE INDEX marine_permits_site_idx" " ON marine_permits(site_id, status, valid_from)",
    """
            CREATE TABLE marine_incidents (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                vessel_id INTEGER NOT NULL REFERENCES marine_vessels(id),
                site_id INTEGER NOT NULL REFERENCES sites(id),
                incident_kind TEXT NOT NULL CHECK (incident_kind IN
                    ('collision','grounding','person_overboard',
                     'medical','fire','pollution','near_miss',
                     'equipment_failure')),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                occurred_at TEXT NOT NULL,
                description TEXT NOT NULL,
                persons_involved INTEGER NOT NULL
                    CHECK (persons_involved >= 0),
                lost_time_milli_hours INTEGER NOT NULL
                    CHECK (lost_time_milli_hours >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('reported','investigating','root_cause','closed')),
                root_cause TEXT NOT NULL DEFAULT '',
                corrective_action TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (incident_kind != 'person_overboard'
                    OR persons_involved >= 1),
                CHECK (incident_kind != 'near_miss'
                    OR lost_time_milli_hours = 0),
                CHECK (status NOT IN ('root_cause','closed')
                    OR root_cause != ''),
                CHECK (status != 'closed'
                    OR corrective_action != ''),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL))
            )
            """,
    "CREATE INDEX marine_incidents_vessel_idx"
    " ON marine_incidents(vessel_id, status, occurred_at)",
    """
            CREATE TABLE marine_fuel_logs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                vessel_id INTEGER NOT NULL REFERENCES marine_vessels(id),
                recorded_on TEXT NOT NULL,
                fuel_kind TEXT NOT NULL CHECK (fuel_kind IN
                    ('marine_diesel','hvo','methanol','lng')),
                quantity_milli_l INTEGER NOT NULL
                    CHECK (quantity_milli_l > 0),
                distance_milli_nm INTEGER NOT NULL
                    CHECK (distance_milli_nm >= 0),
                operating_milli_hours INTEGER NOT NULL
                    CHECK (operating_milli_hours > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK (verified_on IS NULL
                    OR verified_on >= recorded_on)
            )
            """,
    "CREATE INDEX marine_fuel_logs_vessel_idx"
    " ON marine_fuel_logs(vessel_id, status, recorded_on)",
)
