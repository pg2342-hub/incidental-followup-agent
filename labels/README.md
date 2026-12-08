# Hand-checked sample

84 reports, labeled by the builder from the report text alone, before any model run, using the routing rules in `followup/rules.py`:

- 60 drawn at random in three strata (36 reports with nodule, mass or recommendation words; 16 other reports the code filter sends to the model; 8 reports the code filter closes). Seed 20261208.
- 24 more drawn from reports that mention a recommendation, CT, nodule or mass, so the routine and hold routes have enough cases. Seed 7.

Labels: `close` (no finding needs follow-up), `routine` (follow-up recommended, no risk flag), `hold` (a nurse should look).
