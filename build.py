#!/usr/bin/env python3
"""Collect NHL season statistical reports into one static JSON file."""

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import shutil
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
BASE = 'https://api.nhle.com/stats/rest/en'

GROUPS = {
    'skaters': 'skater',
    'goalies': 'goalie',
    'teams': 'team'
}


def season_id(value, now=None):
    if str(value).lower() == 'auto':
        now = now or datetime.now(timezone.utc)
        y = now.year - (now.month < 7)
        return int(f'{y}{y+1}')

    s = str(value)

    if not re.fullmatch(r'\d{8}', s) or int(s[4:]) != int(s[:4]) + 1:
        raise ValueError(
            'season must be auto or an eight-digit season ID such as 20262027'
        )

    return int(s)


def now_iso():
    return datetime.now(timezone.utc).isoformat(
        timespec='seconds'
    ).replace('+00:00', 'Z')


def fetch(url):
    for attempt in range(3):
        try:
            req = Request(
                url,
                headers={
                    'Accept': 'application/json',
                    'User-Agent': 'NHLStatsFeed/1.0 (authorized stats integration)'
                }
            )

            with urlopen(req, timeout=25) as response:
                payload = json.load(response)

            return payload

        except HTTPError as exc:
            if exc.code not in (408, 429, 500, 502, 503, 504) or attempt == 2:
                detail = exc.read(500).decode(
                    'utf-8',
                    errors='replace'
                ).strip()

                raise ValueError(
                    f'HTTP {exc.code}: {detail or exc.reason}'
                ) from exc

            retry_after = exc.headers.get('Retry-After', '')

            delay = (
                min(60, int(retry_after))
                if retry_after.isdigit()
                else 3 * (attempt + 1)
            )

        except (URLError, TimeoutError, json.JSONDecodeError):
            if attempt == 2:
                raise

            delay = 3 * (attempt + 1)

        time.sleep(delay)


def read_report(
    group,
    name,
    season,
    game_type,
    get=fetch,
    pause=time.sleep
):
    if not re.fullmatch(r'[a-zA-Z0-9]+', name):
        raise ValueError(f'Invalid report name: {name}')

    rows = []
    page_size = 100
    expected_total = None

    row_id = 'teamId' if group == 'teams' else 'playerId'

    sort = json.dumps(
        [{'property': row_id, 'direction': 'ASC'}],
        separators=(',', ':')
    )

    for start in range(0, 10000, page_size):
        params = dict(
            isAggregate='false',
            isGame='false',
            sort=sort,
            start=start,
            limit=page_size,
            cayenneExp=(
                f'gameTypeId={game_type} '
                f'and seasonId<={season} '
                f'and seasonId>={season}'
            )
        )

        url = (
            f'{BASE}/{GROUPS[group]}/{name}?'
            f'{urlencode(params, quote_via=quote)}'
        )

        pause(0.4)

        result = get(url)

        if not isinstance(result, dict) or not isinstance(
            result.get('data'), list
        ):
            raise ValueError(
                'Unexpected response: expected an object with a data array'
            )

        page = result['data']

        if any(not isinstance(row, dict) for row in page):
            raise ValueError('Unexpected non-object row')

        total = result.get('total')

        if isinstance(total, bool) or not isinstance(total, int) or total < 0:
            raise ValueError('Missing or invalid total row count')

        if total >= 10000:
            raise ValueError(
                'Report reached the NHL 10,000-row cap; use a narrower range'
            )

        if expected_total is None:
            expected_total = total

        if total != expected_total:
            raise ValueError(
                'API total changed during pagination; retry the workflow'
            )

        expected_length = min(page_size, total - start)

        if len(page) != expected_length:
            raise ValueError(
                f'Unexpected page length at offset {start}: '
                f'got {len(page)}, expected {expected_length}'
            )

        if start and page and page == rows[-len(page):]:
            raise ValueError(
                'Pagination repeated the preceding rows'
            )

        rows.extend(page)

        if len(rows) == total:
            return rows

    raise ValueError('Too many pages')


# Statistics where the lowest number ranks first.

LOWEST_FIRST = {
    'goalsAgainstAverage',
    'goalsAgainstAvg',
    'goalsAgainstPerGame',
    'goalsAgainstPer60',
    'goalsAgainstPer60Minutes',
    'shotsAgainstPerGame',
    'shotsAgainstPer60',
    'shotsAgainstPer60Minutes'
}


# Fields that should not be ranked as statistics.

META_FIELDS = {
    'age',
    'height',
    'heightInInches',
    'heightInCentimeters',
    'weight',
    'weightInPounds',
    'weightInKilograms',
    'draftYear',
    'draftRound',
    'draftOverall',
    'draftOverallPick',
    'sweaterNumber',
    'jerseyNumber',
    'birthDate',
    'birthYear',
    'birthMonth',
    'birthDay',
    'rank',
    'season',
    'isRookie',
    'isActive',
    'seasonId',
    'gameTypeId',
    'gameDate'
}


# Main overview statistics for each category.

OVERVIEW = {
    'skaters': [
        ('summary', 'points'),
        ('summary', 'goals'),
        ('summary', 'assists'),
        ('summary', 'plusMinus'),
        ('summary', 'pointsPerGame'),
        ('summary', 'ppGoals'),
        ('summary', 'ppPoints'),
        ('summary', 'powerPlayGoals'),
        ('summary', 'powerPlayPoints'),
        ('summary', 'shots'),
        ('summary', 'shootingPct'),
        ('realtime', 'hits'),
        ('realtime', 'blockedShots'),
        ('realtime', 'takeaways'),
        ('realtime', 'giveaways'),
        ('summary', 'timeOnIcePerGame'),
        ('summary', 'faceoffWinPct'),
        ('summary', 'penaltyMinutes'),
        ('summary', 'gameWinningGoals'),
        ('summary', 'gamesPlayed')
    ],

    'goalies': [
        ('summary', 'wins'),
        ('summary', 'savePct'),
        ('summary', 'goalsAgainstAverage'),
        ('summary', 'shutouts'),
        ('summary', 'saves'),
        ('summary', 'shotsAgainst'),
        ('summary', 'gamesPlayed'),
        ('summary', 'gamesStarted'),
        ('summary', 'timeOnIce'),
        ('summary', 'losses')
    ],

    'teams': [
        ('summary', 'points'),
        ('summary', 'wins'),
        ('summary', 'pointPct'),
        ('summary', 'goalsFor'),
        ('summary', 'goalsForPerGame'),
        ('summary', 'goalsAgainstPerGame'),
        ('summary', 'powerPlayPct'),
        ('summary', 'penaltyKillPct'),
        ('summary', 'shotsForPerGame'),
        ('summary', 'shotsAgainstPerGame'),
        ('summary', 'faceoffWinPct')
    ]
}


def numeric(value):
    return (
        type(value) in (int, float)
        and math.isfinite(value)
    )


def stat_key(key):
    return (
        key not in META_FIELDS
        and not key.lower().endswith('id')
        and not key.lower().startswith(
            (
                'draft',
                'birth',
                'height',
                'weight',
                'isrookie',
                'isactive'
            )
        )
    )


def is_defense(position):
    return str(position or '').strip().upper() in {
        'D',
        'LD',
        'RD',
        'DEF',
        'DEFENSE',
        'DEFENCE',
        'DEFENSEMAN',
        'DEFENCEMAN'
    }


def name_of(row):
    return str(
        row.get('skaterFullName')
        or row.get('goalieFullName')
        or row.get('teamFullName')
        or row.get('playerName')
        or ''
    )


def position_of(row, positions):
    return (
        row.get('positionCode')
        or positions.get(row.get('playerId'))
        or ''
    )


def build_positions(skaters):
    out = {}

    for report in ('bios', 'summary'):
        for row in skaters.get(report) or []:
            if (
                row.get('playerId') is not None
                and row.get('positionCode')
            ):
                out[row['playerId']] = row['positionCode']

    return out


def eligible_rows(
    rows,
    group,
    positions,
    skater_summary
):
    for row in rows or []:

        if (
            group == 'defensemen'
            and not is_defense(position_of(row, positions))
        ):
            continue

        if (
            not name_of(row)
            and row.get('playerId') in skater_summary
        ):
            metadata = {
                k: v
                for k, v in skater_summary[
                    row['playerId']
                ].items()
                if k in (
                    'skaterFullName',
                    'teamAbbrevs',
                    'teamAbbrev',
                    'positionCode',
                    'gamesPlayed'
                )
            }

            row = {**metadata, **row}

        yield row


# Rank the top seven players or teams.

def rank_rows(rows, key, positions):

    candidates = [
        row
        for row in rows
        if numeric(row.get(key))
        and name_of(row)
    ]

    ascending = key in LOWEST_FIRST

    candidates.sort(
        key=lambda row: (
            row[key] if ascending else -row[key],
            name_of(row).casefold(),
            str(
                row.get('playerId')
                or row.get('teamId')
                or ''
            )
        )
    )

    leaders = []
    rank = 0
    previous = None

    for i, row in enumerate(candidates[:7]):

        value = row[key]

        if i == 0 or value != previous:
            rank = i + 1

        previous = value

        item = {
            'rank': rank,
            'name': name_of(row),
            'value': value,
            key: value
        }

        # Convert time on ice from seconds to MM:SS.
        # Keep the original numeric value for sorting.

        if value >= 0 and re.fullmatch(
            r'(?:[a-z]*timeonice|[a-z]*toi)(?:ev|pp|sh|ot)?(?:pergame|pershift)?',
            key.lower()
        ):
            seconds = math.floor(value + 0.5)

            minutes, remaining = divmod(
                seconds,
                60
            )

            item['formattedValue'] = (
                f'{minutes:02d}:{remaining:02d}'
            )

        for field in (
            'playerId',
            'teamId',
            'skaterFullName',
            'goalieFullName',
            'teamFullName',
            'teamAbbrevs',
            'teamAbbrev',
            'gamesPlayed'
        ):
            if field in row:
                item[field] = row[field]

        position = position_of(
            row,
            positions
        )

        if position:
            item['positionCode'] = position

        leaders.append(item)

    return leaders


# Create rankings for the four categories.

def raw_rankings(output):

    positions = build_positions(
        output['skaters']
    )

    skater_summary = {
        row['playerId']: row
        for row in output['skaters'].get('summary') or []
        if 'playerId' in row
    }

    result = {}

    for group in (
        'skaters',
        'defensemen',
        'goalies',
        'teams'
    ):

        source = (
            output['skaters']
            if group == 'defensemen'
            else output[group]
        )

        by_report = {}

        for report, raw in source.items():

            if raw is None:
                by_report[report] = None
                continue

            if report == 'bios':
                by_report[report] = {}
                continue

            rows = list(
                eligible_rows(
                    raw,
                    group,
                    positions,
                    skater_summary
                )
            )

            keys = sorted({
                k
                for r in raw
                for k, v in r.items()
                if stat_key(k)
                and numeric(v)
            })

            by_report[report] = {
                key: rank_rows(
                    rows,
                    key,
                    positions
                )
                for key in keys
            }

        overview = {}

        overview_group = (
            'skaters'
            if group == 'defensemen'
            else group
        )

        for report, key in OVERVIEW[overview_group]:

            leaders = (
                by_report.get(report) or {}
            ).get(key)

            if leaders is not None:
                overview[key] = leaders

        by_report['overview'] = overview

        result[group] = by_report

    return result


# Collect data from the NHL API.

def collect(config, get=fetch, pause=time.sleep):

    season = season_id(
        config['season']
    )

    game_type = int(
        config['gameTypeId']
    )

    if game_type not in (2, 3):
        raise ValueError(
            'NHL season-stat reports accept '
            'gameTypeId 2 (regular season) or 3 (playoffs)'
        )

    requested = config['reports']

    for group in GROUPS:
        if (
            group not in requested
            or 'summary' not in requested[group]
        ):
            raise ValueError(
                f'{group} must include summary'
            )

    output = {
        'schemaVersion': 1,
        'source': BASE,
        'seasonId': season,
        'gameTypeId': game_type,
        'generatedAtUtc': None,
        'complete': True,
        'reportStatus': {},
        'skaters': {},
        'goalies': {},
        'teams': {}
    }

    for group in GROUPS:

        output['reportStatus'][group] = {}

        for name in dict.fromkeys(
            requested[group]
        ):

            key = f'{group}/{name}'

            try:
                rows = read_report(
                    group,
                    name,
                    season,
                    game_type,
                    get,
                    pause
                )

            except (
                HTTPError,
                URLError,
                TimeoutError,
                ValueError,
                OSError
            ) as exc:

                print(
                    f'ERROR {key}: {exc}',
                    file=sys.stderr,
                    flush=True
                )

                if (
                    name == 'summary'
                    or config.get('strictReports', False)
                ):
                    raise RuntimeError(
                        f'Required report {key} failed; '
                        f'refusing deployment'
                    ) from exc

                output[group][name] = None
                output['complete'] = False

                output['reportStatus'][group][name] = {
                    'ok': False,
                    'rows': None,
                    'error': str(exc)
                }

            else:

                output[group][name] = rows

                output['reportStatus'][group][name] = {
                    'ok': True,
                    'rows': len(rows),
                    'fetchedAtUtc': now_iso()
                }

                print(
                    f'OK {key}: {len(rows)} rows',
                    flush=True
                )

    output['rankings'] = raw_rankings(output)

    output['rankingMeta'] = {
        'limit': 7,
        'scope': 'league',
        'lowerIsBetter': sorted(LOWEST_FIRST),
        'ties': 'shared rank, alphabetical name then ID at cutoff',
        'minimumGames': None
    }

    output['generatedAtUtc'] = now_iso()

    return output


# Organize the public JSON file for DataLinq.

def public_feed(data):

    output = {}

    for group in (
        'skaters',
        'defensemen',
        'goalies',
        'teams'
    ):

        ranks = data['rankings'][group]

        output[group] = {
            'overview': ranks.get('overview', {})
        }

        output[group].update({
            k: v
            for k, v in ranks.items()
            if k != 'overview'
        })

    output.update({
        k: v
        for k, v in data.items()
        if k not in (
            'skaters',
            'goalies',
            'teams',
            'rankings',
            'schemaVersion'
        )
    })

    output['schemaVersion'] = 2

    # Preserve the complete original NHL data.

    output['rawData'] = {
        group: data[group]
        for group in (
            'skaters',
            'goalies',
            'teams'
        )
    }

    return output


# Main build process.

def main():

    parser = argparse.ArgumentParser(
        description=__doc__
    )

    parser.add_argument(
        '--config',
        type=Path,
        default=ROOT / 'config.json'
    )

    parser.add_argument(
        '--output',
        type=Path,
        default=ROOT / 'dist'
    )

    args = parser.parse_args()

    config = json.loads(
        args.config.read_text(
            encoding='utf-8'
        )
    )

    print(
        'Starting NHL stats build...',
        flush=True
    )

    data = public_feed(
        collect(config)
    )

    # Create the GitHub Pages output directory.

    args.output.mkdir(
        parents=True,
        exist_ok=True
    )

    target = args.output / 'nhl-stats.json'

    temp = target.with_suffix('.tmp')

    temp.write_text(
        json.dumps(
            data,
            ensure_ascii=False,
            allow_nan=False,
            separators=(',', ':')
        ),
        encoding='utf-8'
    )

    temp.replace(target)

    # Locate the existing website HTML.

    html_source = ROOT / 'site' / 'index.html'

    if not html_source.exists():
        html_source = ROOT / 'index.html'

    if not html_source.exists():
        raise FileNotFoundError(
            'Cannot locate index.html in site/ '
            'or repository root'
        )

    # Copy the website into the deployment directory.

    shutil.copy2(
        html_source,
        args.output / 'index.html'
    )

    print(
        f'Published build: {target} '
        f'({target.stat().st_size:,} bytes)',
        flush=True
    )

    if not data['complete']:
        print(
            '::warning::Some optional reports failed; '
            'see reportStatus in the feed.'
        )

    print(
        'NHL stats build complete.',
        flush=True
    )


if __name__ == '__main__':
    main()
