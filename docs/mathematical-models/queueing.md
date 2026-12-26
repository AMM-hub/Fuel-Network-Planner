# M/M/c Queueing Model (`queue-1.0.0`)

## Scope
Deterministic stationary M/M/c (Erlang-C) queueing approximation for fuel-station forecourt congestion diagnostics (AD-006, AD-009).

## Shared Gasoline Pool vs. Dedicated Diesel Pool (AD-006)
- `GASOLINE_SHARED` (`SHARED_MULTI_GRADE`): combines Gasoline `91` and `95` arrival rates into one arrival stream served by one physical bay count `c`. Bay counts are never duplicated across grades.
- `DIESEL_DEDICATED` (`DEDICATED_GRADE`): evaluates Diesel independently on its dedicated bays.

## Equations
- Service rate per server: `μ = 60 / mean_service_minutes` (vehicles/hour/server)
- Utilization: `ρ = λ / (c · μ)`
- Offered load: `a = λ / μ`
- Probability of zero vehicles: `P0 = [Σ(n=0..c-1) a^n / n! + (a^c / (c! · (1 - ρ)))]^-1` (computed via iterative recurrence to prevent factorial overflow)
- Waiting probability (Erlang-C): `P_wait = (a^c / (c! · (1 - ρ))) · P0`
- Mean queue wait: `W_q = 60 · P_wait / (c · μ - λ)` minutes
- Mean system time: `W = W_q + 60 / μ` minutes
- Mean queue length: `L_q = λ · W_q / 60` vehicles

## Guardrails & Bands
- `c == 0`: `queue_state = "UNAVAILABLE"`, `status = "UNAVAILABLE"`, `wait_time_minutes = null`
- `λ == 0`: `queue_state = "IDLE"`, `status = "GREEN"`, `wait_time_minutes = 0.0`
- `ρ >= 1.0`: `queue_state = "UNSTABLE"`, `status = "RED"`, `wait_time_minutes = null` (never fabricates a finite steady-state wait)
- Status bands: `GREEN` (`ρ < 0.70`), `AMBER` (`0.70 ≤ ρ ≤ 0.85`), `RED` (`ρ > 0.85`).

## Key Limitation
Station arrivals vary across the day. Phase 1 computes piecewise hourly weekday/weekend cohort means (Friday/Saturday Bahrain weekend) across the 90-day synthetic dataset. All outputs carry `estimate: true` and `baseline: "SYNTHETIC"`.
