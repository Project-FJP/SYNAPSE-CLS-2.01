# Predicates, Trust Buckets & Role Presets

## Canonical Predicates

Use concise `snake_case` verbs consistently so functional contradiction detection stays accurate:

- `uses_port` (functional — e.g. Gateway -> 8443)
- `uses_store` / `uses_db`
- `runs_on` / `deployed_in`
- `depends_on`
- `replaces` (role-sensitive when Phasor binding is enabled)
- `causes` / `triggers`
- `owned_by`
- `configured_with`
- `has_status`

## Trust Buckets (Monotonic Hierarchy)

1. `UNVERIFIED_CHAT` (rank 1, CA3 weight 0.40) — untrusted chat inputs.
2. `VERIFIED_AGENT` (rank 2, CA3 weight 0.75) — standard verified coding agents.
3. `SYSTEM_UI` (rank 3, CA3 weight 0.85) — operator UI actions.
4. `TRUSTED_INTERNAL` (rank 4, CA3 weight 1.00) — authoritative system/admin facts.

Lower-trust agents cannot silently overwrite higher-trust facts; contradictions create `OPEN` conflict links instead.

## Role Presets (`role_preset`)

- `untrusted_reader` — maps to `UNVERIFIED_CHAT`, quarantine-by-default.
- `worker` — maps to `VERIFIED_AGENT`.
- `supervisor` — maps to `TRUSTED_INTERNAL`.
