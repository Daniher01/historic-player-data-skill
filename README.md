# Historic Player Data (Agent Skill)

An agent skill and Python CLI tool to extract a football player's complete official club career statistics and spatial heatmaps from **Sofascore**, enriched with **ClubElo** team/league ratings and **Transfermarkt** injury history per season.

## What It Generates

For each player, the script creates `<out-dir>/<player-slug>/` with four files:

| File | Description |
| --- | --- |
| `<player-slug>_by_season.csv` | **Primary output.** One row per `player_season_club` with summed totals, minute-weighted ratings, recalculated percentages, coverage-aware per-90 metrics, physical tracking stats, pitch-zone heatmap summaries, ClubElo context, and Transfermarkt injury metrics. |
| `<player-slug>_by_competition.csv` | Atomic layer with one row per `player_season_club_competition`. |
| `<player-slug>_heatmaps.json` | Merged `(x, y, count)` spatial heatmap coordinates per season-club. |
| `<player-slug>_sample_raw.json` | One representative raw Sofascore `/statistics/overall` payload for schema inspection. |

## Installation

### Via Skills CLI (recommended)

```bash
npx skills add Daniher01/historic-player-data-skill
```

### Manual Clone

Clone this repository into your agent's skills directory:

- **Antigravity (global):** `~/.gemini/config/skills/historic-player-data`
- **Project-scoped:** `.agents/skills/historic-player-data`
- **Claude Code (global):** `~/.claude/skills/historic-player-data`

```bash
git clone https://github.com/Daniher01/historic-player-data-skill.git ~/.gemini/config/skills/historic-player-data
```

## Requirements

- Python 3.10+
- [`uv`](https://docs.astral.sh/uv/) (recommended, runs the script with isolated dependencies automatically) or a Python environment with:
  - `curl_cffi`
  - `pandas`
  - `beautifulsoup4`

## Standalone CLI Usage

```bash
# Search and disambiguate a player name
uv run --with curl_cffi --with pandas --with beautifulsoup4 \
  scripts/fetch_player_history.py \
  --player "Rodri" --search-only

# Extract full career history into ./player-stats/<player-slug>/
uv run --with curl_cffi --with pandas --with beautifulsoup4 \
  scripts/fetch_player_history.py \
  --player "Pedri" \
  --out-dir "player-stats"
```

### Useful Flags

- `--player-id <id>` — Explicit Sofascore player ID (skips search).
- `--tm-id <id>` — Explicit Transfermarkt player ID (bypasses automatic matching).
- `--skip-elo` — Skip ClubElo enrichment.
- `--skip-injuries` — Skip Transfermarkt injury scraping.
- `--delay <seconds>` — Delay between Sofascore requests (default `0.25`; keep `>= 0.25` to avoid rate limits).

## Notes

- National team matches and club friendlies are excluded automatically.
- ClubElo snapshots are cached locally in `~/.cache/historic-player-data/clubelo/` with automatic GitHub archive fallback if `api.clubelo.com` is unreachable.

## License

MIT
