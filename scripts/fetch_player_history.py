#!/usr/bin/env python3
"""Fetch historical official club season statistics, heatmaps, ClubElo ratings,
and Transfermarkt injury history for a football player.

Creates <out-dir>/<player-slug>/ containing:
  - <player-slug>_sample_raw.json       (one raw /statistics/overall payload)
  - <player-slug>_heatmaps.json         (merged (x, y, count) points per season_club_id)
  - <player-slug>_by_competition.csv    (atomic player-season-club-competition layer)
  - <player-slug>_by_season.csv         (aggregated player-season-club layer + ClubElo + injuries)
"""

from __future__ import annotations

import argparse
import difflib
import io
import json
import re
import sys
import time
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import quote_plus

import pandas as pd
from bs4 import BeautifulSoup
from curl_cffi import requests

BASE_URL = "https://www.sofascore.com/api/v1"
HEADERS = {
    "Referer": "https://www.sofascore.com/",
    "Origin": "https://www.sofascore.com",
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
}

TM_BASE_URL = "https://www.transfermarkt.com"
TM_HEADERS = {
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.transfermarkt.com/",
}

CACHE_DIR = Path.home() / ".cache" / "historic-player-data"
CLUBELO_LIVE_URL = "http://api.clubelo.com/{date_str}"
CLUBELO_FALLBACK_HIST_URL = (
    "https://raw.githubusercontent.com/xgabora/Club-Football-Match-Data/main/data/EloRatings.csv"
)
CLUBELO_FALLBACK_LEVELS_URL = (
    "https://github.com/tonyelhabr/club-rankings/releases/download/club-rankings/clubelo-club-rankings.csv"
)

# Typical top-division team counts per country code (used when fallback CSV lacks Level)
TOP_TIER_SIZES = {
    "ENG": 20,
    "ESP": 20,
    "ITA": 20,
    "FRA": 18,
    "GER": 18,
    "NED": 18,
    "POR": 18,
    "BEL": 16,
    "TUR": 19,
    "RUS": 16,
    "SCO": 12,
    "AUT": 12,
    "SUI": 12,
    "DEN": 12,
    "GRE": 14,
    "CZE": 16,
    "POL": 18,
    "UKR": 16,
    "NOR": 16,
    "SWE": 16,
    "CRO": 10,
    "SRB": 16,
    "ROU": 16,
    "HUN": 12,
    "ISR": 14,
}

# Known Sofascore -> ClubElo club name aliases (normalized lowercase keys)
CLUB_NAME_ALIASES = {
    "manchester united": "Man United",
    "manchester city": "Man City",
    "paris saint germain": "Paris SG",
    "paris saint-germain": "Paris SG",
    "real betis": "Betis",
    "real betis balompie": "Betis",
    "atletico madrid": "Atletico",
    "club atletico de madrid": "Atletico",
    "athletic club": "Bilbao",
    "athletic bilbao": "Bilbao",
    "real sociedad": "Sociedad",
    "celta vigo": "Celta",
    "rc celta": "Celta",
    "rayo vallecano": "Rayo Vallecano",
    "deportivo alaves": "Alaves",
    "espanyol": "Espanyol",
    "rcd espanyol": "Espanyol",
    "rcd mallorca": "Mallorca",
    "bayern munchen": "Bayern",
    "fc bayern munchen": "Bayern",
    "bayern munich": "Bayern",
    "borussia dortmund": "Dortmund",
    "bayer 04 leverkusen": "Leverkusen",
    "bayer leverkusen": "Leverkusen",
    "borussia monchengladbach": "Gladbach",
    "eintracht frankfurt": "Frankfurt",
    "rb leipzig": "RB Leipzig",
    "vfb stuttgart": "Stuttgart",
    "vfl wolfsburg": "Wolfsburg",
    "tsg hoffenheim": "Hoffenheim",
    "sc freiburg": "Freiburg",
    "1 fsv mainz 05": "Mainz",
    "fc augsburg": "Augsburg",
    "1 fc union berlin": "Union Berlin",
    "sv werder bremen": "Werder",
    "tottenham hotspur": "Tottenham",
    "newcastle united": "Newcastle",
    "west ham united": "West Ham",
    "wolverhampton": "Wolves",
    "wolverhampton wanderers": "Wolves",
    "nottingham forest": "Forest",
    "brighton hove albion": "Brighton",
    "brighton & hove albion": "Brighton",
    "leicester city": "Leicester",
    "leeds united": "Leeds",
    "sheffield united": "Sheffield United",
    "crystal palace": "Crystal Palace",
    "aston villa": "Aston Villa",
    "afc bournemouth": "Bournemouth",
    "ipswich town": "Ipswich",
    "ac milan": "Milan",
    "inter": "Inter",
    "inter milan": "Inter",
    "as roma": "Roma",
    "ss lazio": "Lazio",
    "ssc napoli": "Napoli",
    "hellas verona": "Verona",
    "olympique de marseille": "Marseille",
    "olympique lyonnais": "Lyon",
    "as monaco": "Monaco",
    "losc lille": "Lille",
    "ogc nice": "Nice",
    "stade rennais": "Rennes",
    "rc lens": "Lens",
    "rc strasbourg": "Strasbourg",
    "stade brestois": "Brest",
    "stade de reims": "Reims",
    "psv eindhoven": "PSV",
    "az alkmaar": "AZ",
    "fc twente": "Twente",
    "fc utrecht": "Utrecht",
    "sporting cp": "Sporting",
    "sporting": "Sporting",
    "fc porto": "Porto",
    "sl benfica": "Benfica",
    "sc braga": "Braga",
    "club brugge kv": "Brugge",
    "royale union saint gilloise": "Union SG",
    "rsc anderlecht": "Anderlecht",
    "krc genk": "Genk",
    "fenerbahce": "Fenerbahce",
    "galatasaray": "Galatasaray",
    "besiktas": "Besiktas",
    "trabzonspor": "Trabzonspor",
    "celtic": "Celtic",
    "rangers": "Rangers",
    "red bull salzburg": "Salzburg",
    "shakhtar donetsk": "Shakhtar",
    "dynamo kyiv": "Dynamo Kyiv",
    "olympiacos fc": "Olympiakos",
    "dinamo zagreb": "Dinamo Zagreb",
    "crvena zvezda": "Crvena Zvezda",
}

# Exclude club friendlies from official club stats
EXCLUDED_TOURNAMENT_IDS = {853}

SUM_METRICS = [
    "appearances",
    "matchesStarted",
    "minutesPlayed",
    "goals",
    "expectedGoals",
    "assists",
    "expectedAssists",
    "bigChancesCreated",
    "bigChancesMissed",
    "totalShots",
    "shotsOnTarget",
    "shotsOffTarget",
    "blockedShots",
    "shotsFromInsideTheBox",
    "shotsFromOutsideTheBox",
    "goalsFromInsideTheBox",
    "goalsFromOutsideTheBox",
    "headedGoals",
    "leftFootGoals",
    "rightFootGoals",
    "penaltiesTaken",
    "penaltyGoals",
    "penaltyWon",
    "keyPasses",
    "accuratePasses",
    "inaccuratePasses",
    "totalPasses",
    "accurateOwnHalfPasses",
    "accurateOppositionHalfPasses",
    "accurateFinalThirdPasses",
    "accurateLongBalls",
    "accurateCrosses",
    "successfulDribbles",
    "touches",
    "dispossessed",
    "possessionLost",
    "possessionWonAttThird",
    "tackles",
    "interceptions",
    "clearances",
    "dribbledPast",
    "groundDuelsWon",
    "aerialDuelsWon",
    "totalDuelsWon",
    "fouls",
    "wasFouled",
    "offsides",
    "yellowCards",
    "redCards",
    # Physical tracking metrics (available in recent seasons/leagues)
    "kilometersCovered",
    "numberOfSprints",
]

FLOAT_SUM_METRICS = {"expectedGoals", "expectedAssists", "kilometersCovered"}

P90_METRICS = [
    "goals",
    "expectedGoals",
    "assists",
    "expectedAssists",
    "totalShots",
    "shotsOnTarget",
    "keyPasses",
    "bigChancesCreated",
    "successfulDribbles",
    "touches",
    "tackles",
    "interceptions",
    "kilometersCovered",
    "numberOfSprints",
]

HEATMAP_COLS = [
    "heatmap_actions_total",
    "heatmap_avg_x",
    "heatmap_avg_y",
    "zone_defensive_third_pct",
    "zone_middle_third_pct",
    "zone_final_third_pct",
    "zone_opp_box_pct",
    "lane_right_pct",
    "lane_center_pct",
    "lane_left_pct",
]


def normalize_text(value: str) -> str:
    """Lowercase ASCII normalization for robust club/player matching."""
    nfkd = unicodedata.normalize("NFKD", value or "")
    ascii_str = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^a-zA-Z0-9]+", " ", ascii_str).strip().lower()
    return cleaned


def strip_club_affixes(norm_name: str) -> str:
    tokens = norm_name.split()
    affixes = {
        "fc",
        "cf",
        "sc",
        "ac",
        "as",
        "afc",
        "sv",
        "rc",
        "rcd",
        "cd",
        "ud",
        "sd",
        "ss",
        "ssc",
        "us",
        "fk",
        "sk",
        "kv",
        "bk",
        "if",
        "nk",
        "gnk",
        "tsg",
        "vfb",
        "vfl",
        "rb",
        "ogc",
        "losc",
        "sl",
        "cp",
        "club",
        "de",
        "balompie",
        "04",
        "05",
        "1",
    }
    filtered = [t for t in tokens if t not in affixes]
    return " ".join(filtered) if filtered else norm_name


def season_to_snapshot_date(season_label: str) -> date | None:
    """Convert a season label (e.g. '23/24' or '2023') to a representative date."""
    today = date.today()
    s = str(season_label).strip()
    if "/" in s:
        parts = s.split("/")
        if len(parts) == 2 and parts[1].isdigit():
            end_yy = int(parts[1])
            end_year = 1900 + end_yy if end_yy >= 70 else 2000 + end_yy
            target = date(end_year, 5, 15)
            return min(target, today)
    elif s.isdigit() and len(s) == 4:
        target = date(int(s), 11, 15)
        return min(target, today)
    return None


class ClubEloClient:
    """Fetches ClubElo team and league average Elo ratings with local caching
    and automatic GitHub CSV fallback when api.clubelo.com is unreachable.
    """

    def __init__(self, cache_dir: Path = CACHE_DIR) -> None:
        self.cache_dir = cache_dir / "clubelo"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._live_available = True
        self._date_cache: dict[str, pd.DataFrame] = {}
        self._fallback_hist_df: pd.DataFrame | None = None
        self._fallback_levels_df: pd.DataFrame | None = None

    def _fetch_live_snapshot(self, date_str: str) -> pd.DataFrame | None:
        cache_file = self.cache_dir / f"live_{date_str}.csv"
        if cache_file.exists() and cache_file.stat().st_size > 100:
            try:
                return pd.read_csv(cache_file)
            except Exception:
                pass

        if not self._live_available:
            return None

        try:
            url = CLUBELO_LIVE_URL.format(date_str=date_str)
            resp = requests.get(
                url,
                headers={"User-Agent": "historic-player-data/1.0"},
                timeout=5,
            )
            if resp.status_code == 200 and "Club,Country" in resp.text[:120]:
                cache_file.write_text(resp.text, encoding="utf-8")
                return pd.read_csv(io.StringIO(resp.text))
        except Exception:
            self._live_available = False
            print(
                "Note: api.clubelo.com unreachable; using cached GitHub ClubElo archive fallback."
            )
        return None

    def _load_fallback_levels(self) -> pd.DataFrame | None:
        if self._fallback_levels_df is not None:
            return self._fallback_levels_df
        cache_file = self.cache_dir / "fallback_clubelo_levels.csv"
        if not cache_file.exists() or cache_file.stat().st_size < 1000:
            try:
                resp = requests.get(
                    CLUBELO_FALLBACK_LEVELS_URL,
                    headers={"User-Agent": "historic-player-data/1.0"},
                    timeout=30,
                )
                if resp.status_code == 200 and "Club,Country,Level" in resp.text[:120]:
                    cache_file.write_text(resp.text, encoding="utf-8")
            except Exception:
                return None
        if cache_file.exists():
            df = pd.read_csv(
                cache_file, usecols=["Club", "Country", "Level", "Elo", "date"]
            )
            df["date"] = pd.to_datetime(df["date"], errors="coerce")
            self._fallback_levels_df = df
            return df
        return None

    def _load_fallback_hist(self) -> pd.DataFrame | None:
        if self._fallback_hist_df is not None:
            return self._fallback_hist_df
        cache_file = self.cache_dir / "fallback_elo_ratings.csv"
        if not cache_file.exists() or cache_file.stat().st_size < 1000:
            try:
                resp = requests.get(
                    CLUBELO_FALLBACK_HIST_URL,
                    headers={"User-Agent": "historic-player-data/1.0"},
                    timeout=30,
                )
                if resp.status_code == 200 and "date,club,country,elo" in resp.text[:120].replace('"', ""):
                    cache_file.write_text(resp.text, encoding="utf-8")
            except Exception:
                return None
        if cache_file.exists():
            df = pd.read_csv(cache_file)
            df["date"] = pd.to_datetime(df["date"], errors="coerce")
            df = df.rename(
                columns={"club": "Club", "country": "Country", "elo": "Elo"}
            )
            self._fallback_hist_df = df
            return df
        return None

    def _get_snapshot_df(self, snap_date: date) -> tuple[pd.DataFrame | None, bool]:
        """Return (df, has_level_column) for the closest date to snap_date."""
        date_str = snap_date.isoformat()
        if date_str in self._date_cache:
            df = self._date_cache[date_str]
            return df, ("Level" in df.columns)

        # Tier 1: live ClubElo API (has exact Level)
        live_df = self._fetch_live_snapshot(date_str)
        if live_df is not None and not live_df.empty:
            self._date_cache[date_str] = live_df
            return live_df, ("Level" in live_df.columns)

        target_ts = pd.Timestamp(snap_date)

        # Tier 2a: tonyelhabr ClubElo archive (has exact Level, 2023-2026)
        lvl_df = self._load_fallback_levels()
        if lvl_df is not None and not lvl_df.empty:
            dates = lvl_df["date"].dropna().unique()
            if len(dates) > 0:
                nearest = min(dates, key=lambda d: abs(d - target_ts))
                if abs((nearest - target_ts).days) <= 45:
                    sub = lvl_df[lvl_df["date"] == nearest].copy()
                    self._date_cache[date_str] = sub
                    return sub, True

        # Tier 2b: xgabora ClubElo archive (2000-2026, no Level column)
        hist_df = self._load_fallback_hist()
        if hist_df is not None and not hist_df.empty:
            dates = hist_df["date"].dropna().unique()
            if len(dates) > 0:
                nearest = min(dates, key=lambda d: abs(d - target_ts))
                if abs((nearest - target_ts).days) <= 120:
                    sub = hist_df[hist_df["date"] == nearest].copy()
                    self._date_cache[date_str] = sub
                    return sub, False

        return None, False

    def _match_club_row(self, df: pd.DataFrame, club_name: str) -> pd.Series | None:
        norm_input = normalize_text(club_name)
        alias_target = CLUB_NAME_ALIASES.get(norm_input)

        # Build lookup maps once per dataframe
        clubs = df["Club"].astype(str).tolist()
        norm_to_idx: dict[str, int] = {}
        stripped_to_idx: dict[str, int] = {}
        for idx, c in enumerate(clubs):
            nc = normalize_text(c)
            norm_to_idx.setdefault(nc, idx)
            stripped_to_idx.setdefault(strip_club_affixes(nc), idx)

        if alias_target:
            alias_norm = normalize_text(alias_target)
            if alias_norm in norm_to_idx:
                return df.iloc[norm_to_idx[alias_norm]]

        if norm_input in norm_to_idx:
            return df.iloc[norm_to_idx[norm_input]]

        stripped_input = strip_club_affixes(norm_input)
        if stripped_input in norm_to_idx:
            return df.iloc[norm_to_idx[stripped_input]]
        if stripped_input in stripped_to_idx:
            return df.iloc[stripped_to_idx[stripped_input]]

        # Strict fuzzy fallback
        close = difflib.get_close_matches(
            stripped_input, list(stripped_to_idx.keys()), n=1, cutoff=0.84
        )
        if close:
            return df.iloc[stripped_to_idx[close[0]]]
        return None

    def lookup(self, season_label: str, club_name: str) -> dict[str, float | None]:
        empty = {
            "club_elo": None,
            "league_elo_avg": None,
            "club_elo_vs_league": None,
        }
        snap_date = season_to_snapshot_date(season_label)
        if not snap_date:
            return empty

        df, has_level = self._get_snapshot_df(snap_date)
        if df is None or df.empty:
            return empty

        row = self._match_club_row(df, club_name)
        if row is None or pd.isna(row["Elo"]):
            return empty

        club_elo = float(row["Elo"])
        country = row["Country"]

        if has_level and pd.notna(row.get("Level")):
            level = row["Level"]
            league_peers = df[(df["Country"] == country) & (df["Level"] == level)]["Elo"].dropna()
        else:
            # Estimate top-division league average using top-N clubs of that country
            tier_n = TOP_TIER_SIZES.get(str(country), 16)
            country_elos = (
                df[df["Country"] == country]["Elo"]
                .dropna()
                .sort_values(ascending=False)
            )
            # If club itself is outside top-N (e.g., 2nd division), use the next tier slice
            club_rank_in_country = int((country_elos > club_elo).sum())
            if club_rank_in_country < tier_n:
                league_peers = country_elos.iloc[:tier_n]
            else:
                league_peers = country_elos.iloc[tier_n : tier_n * 2]
                if league_peers.empty:
                    league_peers = country_elos

        if league_peers.empty:
            return {
                "club_elo": round(club_elo, 2),
                "league_elo_avg": None,
                "club_elo_vs_league": None,
            }

        league_avg = float(league_peers.mean())
        return {
            "club_elo": round(club_elo, 2),
            "league_elo_avg": round(league_avg, 2),
            "club_elo_vs_league": round(club_elo - league_avg, 2),
        }


def parse_tm_int(text: str) -> int | None:
    m = re.search(r"\d+", text or "")
    return int(m.group(0)) if m else None


def parse_tm_date(text: str) -> date | None:
    text = (text or "").strip()
    for fmt in ("%d/%m/%Y", "%b %d, %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def search_transfermarkt_player(
    player_name: str,
    dob_ts: int | None,
    current_club: str | None = None,
    country: str | None = None,
) -> tuple[str, str] | None:
    """Find (tm_slug, tm_player_id) on Transfermarkt using name + age/club/country scoring."""
    url = f"{TM_BASE_URL}/schnellsuche/ergebnis/schnellsuche?query={quote_plus(player_name)}"
    try:
        resp = requests.get(url, headers=TM_HEADERS, impersonate="chrome", timeout=20)
    except Exception:
        return None
    if resp.status_code != 200:
        return None

    target_age: int | None = None
    if dob_ts is not None:
        dob = datetime.fromtimestamp(dob_ts, tz=timezone.utc).date()
        today = date.today()
        target_age = today.year - dob.year - (
            (today.month, today.day) < (dob.month, dob.day)
        )

    norm_target_name = normalize_text(player_name)
    norm_target_club = strip_club_affixes(normalize_text(current_club or ""))
    norm_target_country = normalize_text(country or "")

    soup = BeautifulSoup(resp.text, "html.parser")
    best_match: tuple[int, str, str] | None = None

    for tr in soup.select("table.items tbody tr"):
        link = tr.select_one('td.hauptlink a[href*="/profil/spieler/"]')
        if not link:
            continue
        href = link.get("href", "")
        m = re.match(r"^/([^/]+)/profil/spieler/(\d+)", href)
        if not m:
            continue
        tm_slug, tm_id = m.group(1), m.group(2)
        cand_name = normalize_text(link.get_text(" ", strip=True))

        score = 0
        if cand_name == norm_target_name:
            score += 50
        elif norm_target_name in cand_name or cand_name in norm_target_name:
            score += 25
        else:
            ratio = difflib.SequenceMatcher(None, norm_target_name, cand_name).ratio()
            score += int(ratio * 30)

        tds = [td.get_text(" ", strip=True) for td in tr.select("td")]
        imgs = [
            normalize_text(img.get("title") or img.get("alt") or "")
            for img in tr.select("img")
        ]

        # Age cell is typically a standalone 2-digit integer in the row
        if target_age is not None:
            for cell in tds:
                if cell.isdigit() and 15 <= int(cell) <= 55:
                    diff = abs(int(cell) - target_age)
                    if diff == 0:
                        score += 35
                    elif diff == 1:
                        score += 20
                    elif diff >= 4:
                        score -= 30
                    break

        if norm_target_club:
            row_text = normalize_text(" ".join(tds + imgs))
            if norm_target_club in row_text:
                score += 25

        if norm_target_country:
            if any(norm_target_country in img for img in imgs):
                score += 15

        if best_match is None or score > best_match[0]:
            best_match = (score, tm_slug, tm_id)

    if best_match and best_match[0] >= 40:
        return best_match[1], best_match[2]
    return None


def fetch_transfermarkt_injuries(
    tm_slug: str, tm_id: str, delay: float = 0.5
) -> list[dict]:
    """Fetch all paginated injury rows for a Transfermarkt player."""
    records: list[dict] = []
    page = 1
    while page <= 10:
        url = (
            f"{TM_BASE_URL}/{tm_slug}/verletzungen/spieler/{tm_id}/plus/1"
            if page == 1
            else f"{TM_BASE_URL}/{tm_slug}/verletzungen/spieler/{tm_id}/plus/1/page/{page}"
        )
        try:
            resp = requests.get(
                url, headers=TM_HEADERS, impersonate="chrome", timeout=20
            )
        except Exception:
            break
        if resp.status_code != 200:
            break

        soup = BeautifulSoup(resp.text, "html.parser")
        table = soup.select_one("table.items")
        if not table:
            break

        page_rows = 0
        for tr in table.select("tbody tr"):
            tds = tr.select("td")
            if len(tds) < 6:
                continue
            season = tds[0].get_text(" ", strip=True)
            if not season or ("/" not in season and not season.isdigit()):
                continue
            injury_type = tds[1].get_text(" ", strip=True)
            start_date = parse_tm_date(tds[2].get_text(" ", strip=True))
            end_date = parse_tm_date(tds[3].get_text(" ", strip=True))
            days_missed = parse_tm_int(tds[4].get_text(" ", strip=True))
            games_missed = parse_tm_int(tds[5].get_text(" ", strip=True))
            club_titles = [
                (img.get("title") or img.get("alt") or "").strip()
                for img in tds[5].select("img")
                if (img.get("title") or img.get("alt") or "").strip()
            ]
            records.append(
                {
                    "season": season,
                    "injury_type": injury_type,
                    "start_date": start_date,
                    "end_date": end_date,
                    "days_missed": days_missed,
                    "games_missed": games_missed,
                    "clubs": club_titles,
                }
            )
            page_rows += 1

        next_link = soup.select_one("li.tm-pagination__list-item--icon-next-page a")
        if not next_link or page_rows == 0:
            break
        page += 1
        time.sleep(delay)

    return records


def summarize_season_injuries(
    injuries: list[dict],
    season_label: str,
    club_name: str,
    clubs_in_season: list[str],
) -> dict[str, int | str | None]:
    """Aggregate Transfermarkt injuries for a (season, club) row.

    Leaves all fields empty (None) when no injury record exists for that season/club.
    """
    empty: dict[str, int | str | None] = {
        "injury_count": None,
        "injury_days_missed": None,
        "injury_games_missed": None,
        "major_injury_flag": None,
        "injury_types": None,
    }
    if not injuries:
        return empty

    season_injuries = [inj for inj in injuries if inj["season"] == season_label]
    if not season_injuries:
        return empty

    # If the player played for multiple clubs in the same season, try club-specific match
    if len(clubs_in_season) > 1:
        norm_club = strip_club_affixes(normalize_text(club_name))
        matched = []
        for inj in season_injuries:
            inj_clubs_norm = [
                strip_club_affixes(normalize_text(c)) for c in inj["clubs"]
            ]
            if any(
                norm_club in ic or ic in norm_club
                for ic in inj_clubs_norm
                if ic
            ):
                matched.append(inj)
        # Only narrow when at least one row explicitly carried club icons
        any_club_info = any(
            any(strip_club_affixes(normalize_text(c)) for c in inj["clubs"])
            for inj in season_injuries
        )
        if any_club_info:
            season_injuries = matched

    if not season_injuries:
        return empty

    days_list = [i["days_missed"] for i in season_injuries if i["days_missed"] is not None]
    games_list = [
        i["games_missed"] for i in season_injuries if i["games_missed"] is not None
    ]
    total_days = sum(days_list) if days_list else None
    total_games = sum(games_list) if games_list else None
    max_single_days = max(days_list) if days_list else 0

    unique_types: list[str] = []
    for i in season_injuries:
        t = i.get("injury_type", "").strip()
        if t and t not in unique_types:
            unique_types.append(t)

    major_flag = (
        1
        if (max_single_days >= 60 or (total_days is not None and total_days >= 60))
        else 0
    )

    return {
        "injury_count": len(season_injuries),
        "injury_days_missed": total_days,
        "injury_games_missed": total_games,
        "major_injury_flag": major_flag,
        "injury_types": " | ".join(unique_types) if unique_types else None,
    }


def fetch_json(url: str) -> dict | None:
    response = requests.get(url, headers=HEADERS, impersonate="chrome", timeout=20)
    if response.status_code == 200:
        return response.json()
    return None


def search_football_players(query: str, limit: int = 5) -> list[dict]:
    url = f"{BASE_URL}/search/players?q={quote_plus(query)}&page=0"
    payload = fetch_json(url)
    if not payload:
        return []
    matches = []
    for item in payload.get("results", []):
        entity = item.get("entity", {})
        sport = entity.get("team", {}).get("sport", {}).get("slug") or entity.get(
            "sport", {}
        ).get("slug")
        if sport and sport != "football":
            continue
        matches.append(
            {
                "id": entity.get("id"),
                "name": entity.get("name"),
                "slug": entity.get("slug"),
                "team": entity.get("team", {}).get("name", "Unknown"),
                "country": entity.get("country", {}).get("name", "Unknown"),
                "position": entity.get("position", ""),
            }
        )
        if len(matches) >= limit:
            break
    return matches


def normalize_season_label(season_year: str, tournament_name: str) -> str:
    """Map single-year calendar cup labels (e.g. Supercopa 2026) to YY/YY."""
    year_str = str(season_year).strip()
    if "/" in year_str:
        return year_str
    if year_str.isdigit() and len(year_str) == 4:
        yr = int(year_str)
        lower_name = tournament_name.lower()
        if any(
            kw in lower_name
            for kw in ("supercopa", "supercup", "super cup", "club world cup")
        ):
            return f"{str(yr - 1)[-2:]}/{str(yr)[-2:]}"
    return year_str


def compute_age_for_season(dob_ts: int | None, season_label: str) -> int | None:
    """Compute player's age at the start of the season (Aug 1 of start year)."""
    if dob_ts is None:
        return None
    try:
        dob = datetime.fromtimestamp(dob_ts, tz=timezone.utc).date()
        if "/" in season_label:
            start_yy = int(season_label.split("/")[0])
            start_year = 1900 + start_yy if start_yy >= 70 else 2000 + start_yy
        elif season_label.isdigit() and len(season_label) == 4:
            start_year = int(season_label)
        else:
            return None
        ref = date(start_year, 8, 1)
        return ref.year - dob.year - ((ref.month, ref.day) < (dob.month, dob.day))
    except (ValueError, OverflowError):
        return None


def reconstruct_attempts(success: float | None, pct: float | None) -> int | None:
    """Reconstruct total attempts from successes and percentage."""
    if success is None or pct is None or pct <= 0:
        return None
    return int(round(success / (pct / 100.0)))


def summarize_heatmap(points: list[dict]) -> dict[str, float | int | None]:
    """Compute weighted average coordinates and pitch-zone percentages.

    Sofascore coordinate system (0..100):
      - x: 0 = own goal line, 100 = opponent goal line
      - y: 0 = right touchline, 100 = left touchline
    """
    if not points:
        return {col: None for col in HEATMAP_COLS}

    total = sum(int(p.get("count", 0)) for p in points)
    if total <= 0:
        return {col: None for col in HEATMAP_COLS}

    sum_x = 0.0
    sum_y = 0.0
    def_third = 0
    mid_third = 0
    fin_third = 0
    opp_box = 0
    lane_right = 0
    lane_center = 0
    lane_left = 0

    for p in points:
        x = float(p["x"])
        y = float(p["y"])
        c = int(p.get("count", 0))
        if c <= 0:
            continue
        sum_x += x * c
        sum_y += y * c

        if x < 33.333:
            def_third += c
        elif x < 66.667:
            mid_third += c
        else:
            fin_third += c

        if x >= 83.0 and 21.0 <= y <= 79.0:
            opp_box += c

        if y < 33.333:
            lane_right += c
        elif y <= 66.667:
            lane_center += c
        else:
            lane_left += c

    return {
        "heatmap_actions_total": total,
        "heatmap_avg_x": round(sum_x / total, 2),
        "heatmap_avg_y": round(sum_y / total, 2),
        "zone_defensive_third_pct": round(def_third / total * 100, 2),
        "zone_middle_third_pct": round(mid_third / total * 100, 2),
        "zone_final_third_pct": round(fin_third / total * 100, 2),
        "zone_opp_box_pct": round(opp_box / total * 100, 2),
        "lane_right_pct": round(lane_right / total * 100, 2),
        "lane_center_pct": round(lane_center / total * 100, 2),
        "lane_left_pct": round(lane_left / total * 100, 2),
    }


def merge_heatmap_points(point_lists: list[list[dict]]) -> list[dict]:
    """Sum action counts across competitions for matching (x, y) coordinates."""
    acc: dict[tuple[int, int], int] = defaultdict(int)
    for pts in point_lists:
        for p in pts:
            c = int(p.get("count", 0))
            if c > 0:
                acc[(int(p["x"]), int(p["y"]))] += c
    return [{"x": x, "y": y, "count": c} for (x, y), c in sorted(acc.items())]


def weighted_avg(series: pd.Series, weights: pd.Series) -> float | None:
    valid = series.notna() & weights.notna() & (weights > 0)
    if not valid.any():
        return None
    return round(float((series[valid] * weights[valid]).sum() / weights[valid].sum()), 3)


def safe_pct(numerator: float | None, denominator: float | None) -> float | None:
    if pd.isna(numerator) or pd.isna(denominator) or not denominator:
        return None
    return round(float(numerator / denominator * 100), 2)


def safe_p90(series: pd.Series, minutes: pd.Series) -> float | None:
    """Compute per-90 using only minutes from competitions where the metric exists."""
    valid = series.notna() & minutes.notna() & (minutes > 0)
    total_min = minutes[valid].sum()
    if total_min <= 0:
        return None
    return round(float(series[valid].sum() / total_min * 90), 3)


def export_player_history(
    player_id: int,
    out_root: Path,
    delay: float,
    tm_id: str | None = None,
    skip_elo: bool = False,
    skip_injuries: bool = False,
) -> None:
    player_payload = fetch_json(f"{BASE_URL}/player/{player_id}")
    if not player_payload or "player" not in player_payload:
        raise RuntimeError(f"Failed to fetch player profile for id={player_id}.")

    player = player_payload["player"]
    player_name = player["name"]
    player_slug = player["slug"]
    dob_ts = player.get("dateOfBirthTimestamp")
    preferred_foot = player.get("preferredFoot")
    height_cm = player.get("height")
    position = player.get("position")
    current_club = player.get("team", {}).get("name")
    country_name = player.get("country", {}).get("name")

    player_dir = out_root / player_slug
    player_dir.mkdir(parents=True, exist_ok=True)
    print(f"Player: {player_name} (id={player_id}, slug={player_slug}, pos={position})")

    seasons_payload = fetch_json(f"{BASE_URL}/player/{player_id}/statistics/seasons")
    if not seasons_payload:
        raise RuntimeError(f"Failed to fetch seasons for player id={player_id}.")

    rows: list[dict] = []
    season_heatmaps_raw: dict[str, list[list[dict]]] = defaultdict(list)
    sample_saved = False

    for item in seasons_payload.get("uniqueTournamentSeasons", []):
        ut = item["uniqueTournament"]
        ut_id = ut["id"]
        ut_name = ut["name"]
        ut_slug = ut["slug"]

        if ut_id in EXCLUDED_TOURNAMENT_IDS:
            continue

        for season in item.get("seasons", []):
            season_id = season["id"]
            season_year_raw = season.get("year", "")
            stats_url = (
                f"{BASE_URL}/player/{player_id}"
                f"/unique-tournament/{ut_id}/season/{season_id}/statistics/overall"
            )
            payload = fetch_json(stats_url)
            time.sleep(delay)

            if not payload or "statistics" not in payload:
                continue

            team = payload.get("team", {})
            if team.get("national", False):
                continue

            if not sample_saved:
                sample_path = player_dir / f"{player_slug}_sample_raw.json"
                sample_path.write_text(
                    json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
                )
                print(f"Saved sample JSON: {sample_path}")
                sample_saved = True

            # Fetch overall heatmap for this competition-season
            hm_url = (
                f"{BASE_URL}/player/{player_id}"
                f"/unique-tournament/{ut_id}/season/{season_id}/heatmap/overall"
            )
            hm_payload = fetch_json(hm_url)
            time.sleep(delay)
            hm_points = hm_payload.get("points", []) if hm_payload else []

            stats = payload["statistics"]
            club_name = team.get("name", "Unknown")
            club_slug = team.get("slug", "unknown")
            season_label = normalize_season_label(season_year_raw, ut_name)
            season_key = season_label.replace("/", "-")
            season_club_id = f"{player_slug}_{season_key}_{club_slug}"

            if hm_points:
                season_heatmaps_raw[season_club_id].append(hm_points)

            club_id = team.get("id")
            player_image_url = f"https://img.sofascore.com/api/v1/player/{player_id}/image"
            club_image_url = (
                f"https://img.sofascore.com/api/v1/team/{club_id}/image"
                if club_id is not None
                else None
            )

            row = {
                "record_id": f"{season_club_id}_{ut_slug}",
                "season_club_id": season_club_id,
                "player_id": player_id,
                "player_name": player_name,
                "player_image_url": player_image_url,
                "position": position,
                "season": season_label,
                "club": club_name,
                "club_id": club_id,
                "club_image_url": club_image_url,
                "age": compute_age_for_season(dob_ts, season_label),
                "preferred_foot": preferred_foot,
                "height_cm": height_cm,
                "competition": ut_name,
                "competition_id": ut_id,
                "rating": round(float(stats["rating"]), 3)
                if stats.get("rating") is not None
                else None,
                "topSpeed": round(float(stats["topSpeed"]), 2)
                if stats.get("topSpeed") is not None
                else None,
                "attemptedDribbles": reconstruct_attempts(
                    stats.get("successfulDribbles"),
                    stats.get("successfulDribblesPercentage"),
                ),
                "totalDuels": reconstruct_attempts(
                    stats.get("totalDuelsWon"),
                    stats.get("totalDuelsWonPercentage"),
                ),
            }
            for metric in SUM_METRICS:
                val = stats.get(metric)
                row[metric] = round(float(val), 3) if isinstance(val, float) else val

            row.update(summarize_heatmap(hm_points))
            rows.append(row)

    if not rows:
        raise RuntimeError(f"No official club statistics found for {player_name}.")

    df_comp = (
        pd.DataFrame(rows)
        .sort_values(by=["season", "club", "minutesPlayed"], ascending=[False, True, False])
        .reset_index(drop=True)
    )

    comp_csv = player_dir / f"{player_slug}_by_competition.csv"
    df_comp.to_csv(comp_csv, index=False)
    print(f"Saved competition CSV: {comp_csv} ({len(df_comp)} rows)")

    # External enrichment: ClubElo + Transfermarkt injuries
    elo_client = None if skip_elo else ClubEloClient()
    tm_injuries: list[dict] = []
    if not skip_injuries:
        if tm_id:
            tm_slug_res, tm_id_res = player_slug, str(tm_id)
            print(f"Transfermarkt (explicit): id={tm_id_res}")
            tm_injuries = fetch_transfermarkt_injuries(tm_slug_res, tm_id_res)
        else:
            tm_match = search_transfermarkt_player(
                player_name=player_name,
                dob_ts=dob_ts,
                current_club=current_club,
                country=country_name,
            )
            if tm_match:
                tm_slug_res, tm_id_res = tm_match
                print(f"Transfermarkt matched: {tm_slug_res} (id={tm_id_res})")
                tm_injuries = fetch_transfermarkt_injuries(tm_slug_res, tm_id_res)
                print(f"Transfermarkt injuries fetched: {len(tm_injuries)} spells")
            else:
                print(f"Transfermarkt: no confident match found for '{player_name}'.")

    # Track clubs per season to disambiguate mid-season transfers in injury attribution
    clubs_per_season: dict[str, list[str]] = defaultdict(list)
    for season_val, club_val in df_comp[["season", "club"]].drop_duplicates().itertuples(
        index=False
    ):
        clubs_per_season[str(season_val)].append(str(club_val))

    # Build merged heatmaps JSON + Layer 2 season-club CSV
    merged_heatmaps_export: dict[str, dict] = {}
    agg_rows: list[dict] = []

    for (season_club_id, season, club), group in df_comp.groupby(
        ["season_club_id", "season", "club"], sort=False
    ):
        merged_pts = merge_heatmap_points(season_heatmaps_raw.get(season_club_id, []))
        hm_summary = summarize_heatmap(merged_pts)

        if merged_pts:
            merged_heatmaps_export[season_club_id] = {
                "player_id": player_id,
                "player_name": player_name,
                "season": season,
                "club": club,
                "summary": hm_summary,
                "points": merged_pts,
            }

        club_id_series = group["club_id"].dropna()
        club_id_val = int(club_id_series.iloc[0]) if not club_id_series.empty else None
        club_img_val = (
            f"https://img.sofascore.com/api/v1/team/{club_id_val}/image"
            if club_id_val is not None
            else None
        )

        agg = {
            "season_club_id": season_club_id,
            "player_id": player_id,
            "player_name": player_name,
            "player_image_url": f"https://img.sofascore.com/api/v1/player/{player_id}/image",
            "position": position,
            "season": season,
            "club": club,
            "club_id": club_id_val,
            "club_image_url": club_img_val,
            "age": compute_age_for_season(dob_ts, season),
            "preferred_foot": preferred_foot,
            "height_cm": height_cm,
            "competitions_count": len(group),
            "competitions": " | ".join(group["competition"].tolist()),
            "rating_weighted": weighted_avg(group["rating"], group["minutesPlayed"]),
            "topSpeed_max": round(float(group["topSpeed"].max()), 2)
            if group["topSpeed"].notna().any()
            else None,
        }

        for metric in SUM_METRICS:
            if group[metric].notna().any():
                total = group[metric].sum(min_count=1)
                agg[metric] = (
                    round(float(total), 3)
                    if metric in FLOAT_SUM_METRICS
                    else int(total)
                )
            else:
                agg[metric] = None

        # Reconstructed denominators for true season percentages
        att_dribbles = (
            int(group["attemptedDribbles"].sum(min_count=1))
            if group["attemptedDribbles"].notna().any()
            else None
        )
        tot_duels = (
            int(group["totalDuels"].sum(min_count=1))
            if group["totalDuels"].notna().any()
            else None
        )
        agg["attemptedDribbles"] = att_dribbles
        agg["totalDuels"] = tot_duels

        agg["accuratePassesPercentage"] = safe_pct(
            agg.get("accuratePasses"), agg.get("totalPasses")
        )
        agg["goalConversionPercentage"] = safe_pct(
            agg.get("goals"), agg.get("totalShots")
        )
        agg["shotsOnTargetPercentage"] = safe_pct(
            agg.get("shotsOnTarget"), agg.get("totalShots")
        )
        agg["successfulDribblesPercentage"] = safe_pct(
            agg.get("successfulDribbles"), att_dribbles
        )
        agg["totalDuelsWonPercentage"] = safe_pct(
            agg.get("totalDuelsWon"), tot_duels
        )

        for metric in P90_METRICS:
            agg[f"{metric}_p90"] = safe_p90(group[metric], group["minutesPlayed"])

        agg.update(hm_summary)

        # ClubElo context
        if elo_client is not None:
            agg.update(elo_client.lookup(str(season), str(club)))
        else:
            agg.update(
                {
                    "club_elo": None,
                    "league_elo_avg": None,
                    "club_elo_vs_league": None,
                }
            )

        # Transfermarkt injury context (empty/None when no injury exists)
        agg.update(
            summarize_season_injuries(
                injuries=tm_injuries,
                season_label=str(season),
                club_name=str(club),
                clubs_in_season=clubs_per_season.get(str(season), [str(club)]),
            )
        )

        agg_rows.append(agg)

    heatmaps_json_path = player_dir / f"{player_slug}_heatmaps.json"
    heatmaps_json_path.write_text(
        json.dumps(merged_heatmaps_export, ensure_ascii=False), encoding="utf-8"
    )
    print(
        f"Saved heatmaps JSON: {heatmaps_json_path} "
        f"({len(merged_heatmaps_export)} seasons with heatmap)"
    )

    df_season = (
        pd.DataFrame(agg_rows)
        .sort_values(by=["season", "minutesPlayed"], ascending=[False, False])
        .reset_index(drop=True)
    )

    season_csv = player_dir / f"{player_slug}_by_season.csv"
    df_season.to_csv(season_csv, index=False)
    print(f"Saved season CSV: {season_csv} ({len(df_season)} rows)")

    preview_cols = [
        "season_club_id",
        "minutesPlayed",
        "goals",
        "rating_weighted",
        "club_elo",
        "league_elo_avg",
        "club_elo_vs_league",
        "injury_count",
        "injury_days_missed",
        "injury_games_missed",
        "major_injury_flag",
    ]
    print(f"\n--- Preview (Context, Elo & Injuries): {season_csv.name} ---")
    print(df_season[preview_cols].to_string(index=False))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fetch historical club season stats, heatmaps, ClubElo, and Transfermarkt injuries."
    )
    parser.add_argument("--player", type=str, help="Player name to search on Sofascore.")
    parser.add_argument("--player-id", type=int, help="Explicit Sofascore player ID.")
    parser.add_argument(
        "--tm-id",
        type=str,
        default=None,
        help="Optional explicit Transfermarkt player ID (bypasses TM search).",
    )
    parser.add_argument(
        "--skip-elo",
        action="store_true",
        help="Skip ClubElo lookup (leaves Elo columns empty).",
    )
    parser.add_argument(
        "--skip-injuries",
        action="store_true",
        help="Skip Transfermarkt injury lookup (leaves injury columns empty).",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("player-stats"),
        help="Root output directory (creates <out-dir>/<player-slug>/).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.25,
        help="Delay in seconds between Sofascore API requests (default: 0.25).",
    )
    parser.add_argument(
        "--search-only",
        action="store_true",
        help="List matching players and exit without downloading stats.",
    )
    args = parser.parse_args()

    if not args.player and not args.player_id:
        parser.error("Provide either --player or --player-id.")

    player_id = args.player_id
    if not player_id:
        matches = search_football_players(args.player)
        if not matches:
            print(f"No football players found for query: {args.player}", file=sys.stderr)
            sys.exit(1)
        if args.search_only:
            print(json.dumps(matches, indent=2, ensure_ascii=False))
            return
        top = matches[0]
        print(
            f"Resolved '{args.player}' -> {top['name']} "
            f"(id={top['id']}, team={top['team']}, country={top['country']})"
        )
        player_id = top["id"]

    export_player_history(
        player_id=player_id,
        out_root=args.out_dir,
        delay=args.delay,
        tm_id=args.tm_id,
        skip_elo=args.skip_elo,
        skip_injuries=args.skip_injuries,
    )


if __name__ == "__main__":
    main()
