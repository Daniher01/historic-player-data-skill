---
name: historic-player-data
description: >-
  Fetches historical club season statistics and heatmaps for a football player
  from Sofascore, enriched with ClubElo team/league ratings and Transfermarkt
  injury history per season, and exports them into a dedicated player folder
  containing a raw sample JSON, a merged heatmaps JSON, a competition-level CSV,
  and a final season-club aggregated CSV with weighted ratings, recalculated
  percentages, per-90 metrics, physical tracking stats, pitch-zone heatmap
  summaries, Elo context, and injury records.
  Use this skill whenever the user asks to extract, download, or build
  historical player stats from Sofascore by player name or ID.
---

# Historic Player Data

Extract a football player's complete official club career statistics and spatial heatmaps from Sofascore into a clean, reproducible per-player folder.

## Output Structure

Running the helper script creates `<out-dir>/<player-slug>/` with four files:

1. `<player-slug>_by_season.csv` — **Primary output**. One row per unique `player_season_club` (`season_club_id`), containing:
   - Profile metadata (`position`, `age`, `preferred_foot`, `height_cm`, `player_image_url`, `club_id`, `club_image_url`).
   - Summed totals (attacking, passing, defending, discipline, plus physical `kilometersCovered` & `numberOfSprints` where available).
   - `rating_weighted` (minute-weighted average) and `topSpeed_max` (season maximum).
   - Recalculated season percentages (`accuratePassesPercentage`, `goalConversionPercentage`, `shotsOnTargetPercentage`, `successfulDribblesPercentage`, `totalDuelsWonPercentage`).
   - Coverage-aware `*_p90` metrics (denominator includes only competitions where both metric and minutes exist).
   - Heatmap spatial summary (`heatmap_actions_total`, `heatmap_avg_x`, `heatmap_avg_y`, vertical thirds, opponent box, and horizontal lanes).
   - ClubElo competitive context (`club_elo`, `league_elo_avg`, `club_elo_vs_league`), fetched from `api.clubelo.com` with automatic local caching and GitHub ClubElo archive fallback when the live endpoint is unreachable.
   - Transfermarkt injury history per season (`injury_count`, `injury_days_missed`, `injury_games_missed`, `major_injury_flag`, `injury_types`), left empty (`NaN`) when no injury record exists for that season/club.
2. `<player-slug>_by_competition.csv` — Atomic layer. One row per `player_season_club_competition` (`record_id`).
3. `<player-slug>_heatmaps.json` — Raw `(x, y, count)` heatmap points merged across competitions per `season_club_id` (Sofascore 0–100 coordinates: `x: 0→100` own goal to opponent goal, `y: 0→100` right touchline to left touchline).
4. `<player-slug>_sample_raw.json` — One representative raw Sofascore `/statistics/overall` JSON payload for schema inspection.

## Procedure

### 1. (Optional) Disambiguate Common Names

If the player's name is ambiguous (e.g., "Rodri", "Gabriel", "Vitinha"), run search-only mode first to confirm the exact Sofascore `player_id`:

```bash
uv run --with curl_cffi --with pandas --with beautifulsoup4 \
  <skill-dir>/scripts/fetch_player_history.py \
  --player "<Player Name>" --search-only
```

If multiple notable football players match, ask the user which one they want before fetching.

### 2. Fetch and Export Player History

Run [fetch_player_history.py](./scripts/fetch_player_history.py) (replacing `<skill-dir>` with the directory containing this `SKILL.md`) with `--player` (or `--player-id` if disambiguated) and `--out-dir` pointing to the target output directory (defaults to `player-stats`):

```bash
uv run --with curl_cffi --with pandas --with beautifulsoup4 \
  <skill-dir>/scripts/fetch_player_history.py \
  --player "<Player Name>" \
  --out-dir "player-stats"
```

Optional flags: `--tm-id <id>` (explicit Transfermarkt player ID), `--skip-elo`, `--skip-injuries`.

If the workspace already has `.venv` with `curl_cffi`, `pandas`, and `beautifulsoup4` installed, you can run it directly with `.venv/bin/python` instead of `uv run`.

### 3. Validate and Report

After the script exits with code `0`:
1. Confirm the four output files exist in `<out-dir>/<player-slug>/` and are non-empty.
2. Present clickable file links (highlighting `<player-slug>_by_season.csv` and `<player-slug>_heatmaps.json`) and a compact summary table of seasons extracted.
3. Call out any notable coverage gaps (e.g., older seasons lacking `xG`, physical tracking, or heatmaps).

## Notes & Safeguards

- National team competitions (`team.national == True`) and club friendlies (`uniqueTournament.id == 853`) are excluded automatically.
- Heatmap aggregation sums action `count` per `(x, y)` coordinate across competitions, naturally weighting by volume.
- Keep `--delay` at `>= 0.25` seconds to avoid triggering Sofascore rate limits.
