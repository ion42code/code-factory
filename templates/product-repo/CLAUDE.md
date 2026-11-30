# Product Architecture Map

> Keep this file <= 60 lines. Architecture facts only — zero process rules (process rules live in `docs/RULEBOOK.md`).

## Modules
- `shared/`: Cross-module contracts, DTOs, and shared clients. Only shared packages may be imported across module boundaries.
- `modules/<domain>/`: Isolated domain modules. Cross-imports between sibling modules are forbidden by `gates/imports.py`.

## Data Stores & Ports
- Primary store: `<fill in database / storage>`
- Local dev port: `<fill in port>`

## Canonical Identifiers
- Treat external/database IDs as opaque strings unless explicitly typed; never coerce `*_id` values blindly with `int(...)`.

## Generated Maps
- `docs/FEATURE_MAP.md`: Auto-generated list of all HTTP routes and CLI commands (verified by `gates/feature_map.py`).
