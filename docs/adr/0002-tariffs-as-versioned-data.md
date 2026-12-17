# ADR 0002: Tariffs are versioned data with a source for every value

- Status: Accepted
- Date: 2026-12-17

## Context
Pakistani electricity tariffs change several times a year:
- uniform tariff resets
- monthly fuel price adjustment (FPA) and quarterly adjustments
- fixed charges introduced in 2025
- the planned end of the protected category
- the 2026 switch from net metering to net billing

A bill has to be priced with the tariff that was in force during its reading period.

## Decision
- Each notification is a YAML file in `apps/api/app/tariffs/data/`, with `effective_from`, `effective_to`, `source_url` and `verified`.
- `TariffRegistry.for_date(d)` picks the version in force on a given date. A period that spans two versions is split by days.
- A rate that hasn't been verified is stored as `null`. The engine then reports that component as `unverified` instead of guessing.
- The slab method (`telescopic` or `single_slab`) is set per category in the data.

## Consequences
- Updating for a policy change is a data pull request, reviewed against the official notification.
- Test fixtures use a synthetic tariff, so the tests never depend on real rates.
