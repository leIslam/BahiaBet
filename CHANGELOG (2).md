# BahiaBet V4.0 Stage 1 (base: V3.5)

## Fixed
- Prediction Tracker crashed once any prediction was saved (also in V3.4 and V3.5).
- Partial team names could mix up clubs (e.g. Paris FC and PSG). Matching now uses team ID or an exact full name, short name or code.
- Live predictions could use results from on or after the match date.
- Extra time and penalty shootout goals are excluded; matches with no usable 90-minute score are skipped.

## Added
- Neutral-venue option (on by default for International).
- Backtesting: BTTS, Over/Under 1.5/2.5/3.5, calibration tables, league-frequency baseline, CSV export.
- Tracker: separate prospective, retrospective and unverified statistics.
- Duplicate protection: identical forecasts are refused, changed ones need confirmation, and each fixture counts once per group (first record saved).
- Database backup button.

## Changed
- Three nullable columns in `predictions`: `kickoff_utc`, `created_utc`, `fixture_id`. A `.bak` copy is written first if the database holds data.
- New predictions are labelled `V4.0-S1-Poisson`. Saving makes one extra API call.
- The Poisson formulas are unchanged. On clean, non-neutral, 90-minute data the output equals V3.4.

## Known limitations
- Accuracy on real data is not measured.
- No opponent-strength adjustment or calibration correction (Stage 2 and later).
- A nickname without a fixture ID (e.g. "Man City") is not matched as a duplicate.
- Old records are not rewritten; earlier cup results may include extra time or penalties.
- Old records without a kickoff time stay outside prospective statistics unless a refresh can confirm them.
