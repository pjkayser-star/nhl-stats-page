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
    """Retry temporary failures; never retry a permanent 4xx error."""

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


def read_report(group, name, season, game_type, get=fetch, pause=time.sleep):
    if not re.fullmatch(r'[a-zA-Z0-9]+', name):
        raise ValueError(f'Invalid report name: {name}')

    class PaginationChanged(ValueError):
        pass

    def read_once():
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
                    f'gameTypeId={game_type} and '
                    f'seasonId<={season} and seasonId>={season}'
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
                raise PaginationChanged(
                    f'API total changed from {expected_total} '
                    f'to {total} at offset {start}'
                )

            expected_length = min(page_size, total - start)

            if len(page) != expected_length:
                raise PaginationChanged(
                    f'Unexpected page length at offset {start}: '
                    f'got {len(page)}, expected {expected_length}'
                )

            if start and page and page == rows[-len(page):]:
                raise PaginationChanged(
                    'Pagination repeated the preceding rows'
                )

            rows.extend(page)

            if len(rows) == total:
                return rows

        raise ValueError('Too many pages')

    # Retry the entire report if the NHL API changes during pagination.

    for attempt in range(4):
        try:
            return read_once()

        except PaginationChanged as exc:
            if attempt == 3:
                raise ValueError(
                    f'{group}/{name}: pagination remained inconsistent '
                    f'after 4 attempts: {exc}'
                ) from exc

            delay = 5 * (2 ** attempt)

            print(
                f'WARNING {group}/{name}: {exc}. '
                f'Retrying report in {delay}s ({attempt + 2}/4).',
                flush=True
            )

            pause(delay)


# Statistics where a lower value is better.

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


# Metadata fields that should not become leaderboards.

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
        ('realtime', 'hits'),
        ('realtime', 'blockedShots'),
        ('realtime', 'takeaways'),
        ('realtime', 'giveaways'),
        ('summary', 'timeOnIcePerGame'),
        ('summary', 'gameWinningGoals')
    ],

    'goalies': [
        ('summary', 'wins'),
        ('summary', 'savePct'),
        ('summary', 'goalsAgainstAverage'),
        ('summary', 'shutouts'),
        ('summary', 'saves'),
        ('summary', 'shotsAgainst'),
        ('summary', 'gamesStarted'),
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
    return type(value) in (int, float) and math.isfinite(value)


def stat_key(key):
    return (
        key not in META_FIELDS
        and not key.lower().endswith('id')
        and not key.lower().startswith(
            ('draft', 'birth', 'height', 'weight', 'isrookie', 'isactive')
        )
    )


# Reports that are never requested.

SKIP_REPORTS = {
    'faceoffpercentages',
    'faceoffwins',
    'shootout',
    'shottype'
}


# Excluded statistics.

EXCLUDED_KEYS = {
    'shootingpct',
    'shootingpercentage',
    'shootingpercent',
    'shotpct',

    'penaltyminutes',
    'totalpenaltyminutes',
    'penaltyminutespergame',
    'penaltyminutespergameplayed',
    'pim',
    'pimpergame',
    'pimpg',

    'gamesplayed',
    'totalgamesplayed',
    'gp',

    'evgoalsagainst',
    'goalsagainstev',
    'evenstrengthgoalsagainst',
    'goalsagainstevenstrength',

    'shotspergame',
    'shotsonnetpergame',
    'shotsongoalpergame',
    'shotspergameplayed',
    'shotspergp',

    'timeonice',
    'totaltimeonice',
    'timeonicetotal',
    'toi',
    'totaltoi',
}


SHOT_TYPES = (
    'wrist',
    'slap',
    'snap',
    'backhand',
    'tipin',
    'deflect',
    'wraparound',
    'cradle',
    'betweenlegs',
    'lacrosse',
    'batin',
    'poke'
)


# Equivalent statistic names used to remove duplicates.

STAT_ALIASES = {
    'ppgoals': 'ppgoals',
    'powerplaygoals': 'ppgoals',

    'ppassists': 'ppassists',
    'powerplayassists': 'ppassists',

    'pppoints': 'pppoints',
    'powerplaypoints': 'pppoints',

    'shgoals': 'shgoals',
    'shorthandedgoals': 'shgoals',

    'shassists': 'shassists',
    'shorthandedassists': 'shassists',

    'shpoints': 'shpoints',
    'shorthandedpoints': 'shpoints',

    'evgoals': 'evgoals',
    'evenstrengthgoals': 'evgoals',

    'evassists': 'evassists',
    'evenstrengthassists': 'evassists',

    'evpoints': 'evpoints',
    'evenstrengthpoints': 'evpoints',

    'goalsagainstavg': 'goalsagainstaverage',

    'savepercentage': 'savepct',
    'powerplaypercentage': 'powerplaypct',
    'penaltykillpercentage': 'penaltykillpct',
    'pointpercentage': 'pointpct',

    'timeonicepergame': 'timeonicepergame',
    'avgtimeonice': 'timeonicepergame',
    'averagetimeonice': 'timeonicepergame',
    'toipergame': 'timeonicepergame',
    'avgtoi': 'timeonicepergame',
}


def normalized_key(key):
    return re.sub(
        r'[^a-z0-9]',
        '',
        key.lower().replace('%', 'pct')
    )


def stat_identity(key, group):
    k = normalized_key(key)

    if group == 'skaters' and k in {
        'shots',
        'shotsonnet',
        'shotsongoal'
    }:
        return 'shots'

    return STAT_ALIASES.get(k, k)


def config_names(config, name):
    values = config.get(name, [])

    if not isinstance(values, list) or any(
        not isinstance(v, str) or not normalized_key(v)
        for v in values
    ):
        raise ValueError(
            f'{name} must be a list of nonempty names'
        )

    return {normalized_key(v) for v in values}


def excluded_stat(key, group, additional):
    k = normalized_key(key)

    if (
        k in EXCLUDED_KEYS
        or k in additional
        or stat_identity(key, group) in additional
    ):
        return True

    if 'faceoff' in k:
        return True

    if 'shootout' in k and 'outshootoutshot' not in k:
        return True

    if 'primaryassist' in k or 'secondaryassist' in k:
        return True

    if any(kind in k for kind in SHOT_TYPES) and any(
        word in k for word in (
            'shot',
            'goal',
            'save',
            'shoot',
            'attempt',
            'pct'
        )
    ):
        return True

    return False


def clean_reports(reports, group, additional):
    """Remove unwanted and duplicate statistics."""

    additional = additional | {
        stat_identity(k, group)
        for k in additional
    }

    for report, rows in reports.items():
        if rows is not None:
            reports[report] = [
                {
                    k: v
                    for k, v in row.items()
                    if not excluded_stat(k, group, additional)
                }
                for row in rows
            ]

    order = sorted(
        reports,
        key=lambda r: (
            0 if r == 'summary'
            else 1 if r == 'realtime'
            else 2
        )
    )

    owners = {}

    for report in order:
        rows = reports[report]

        if rows is None or report == 'bios':
            continue

        keys = {
            k
            for row in rows
            for k, v in row.items()
            if stat_key(k) and numeric(v)
        }

        for key in sorted(
            keys,
            key=lambda k: (
                normalized_key(k) != stat_identity(k, group),
                k
            )
        ):
            owners.setdefault(
                stat_identity(key, group),
                (report, key)
            )

    for report in order:
        rows = reports[report]

        if rows is None or report == 'bios':
            continue

        reports[report] = [
            {
                k: v
                for k, v in row.items()
                if not stat_key(k)
                or stat_identity(k, group) not in owners
                or owners[stat_identity(k, group)] == (report, k)
            }
            for row in rows
        ]

        if (
            report != 'summary'
            and rows
            and not any(
                owner[0] == report
                for owner in owners.values()
            )
        ):
            del reports[report]

            print(
                f'PRUNED {group}/{report}: no unique retained statistics',
                flush=True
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


# Read individual name components from NHL data.

def name_component(value):
    """Read a plain or localized NHL player name component."""

    if isinstance(value, dict):
        value = value.get('default')

    return value.strip() if isinstance(value, str) else ''


# Separate first and last names.
# Preserve compound and hyphenated last names whenever possible.

def player_name_parts(row):
    """Prefer supplied name components; otherwise preserve compound surnames."""

    first = name_component(
        row.get('firstName')
    )

    last = name_component(
        row.get('lastName')
    )

    if first and last:
        return first, last

    full = name_of(row).strip()

    parts = full.split(maxsplit=1)

    fallback_first = (
        parts[0]
        if parts
        else ''
    )

    fallback_last = (
        parts[1]
        if len(parts) > 1
        else ''
    )

    if first and full.startswith(first + ' '):
        return first, full[len(first):].strip()

    if last and full.endswith(' ' + last):
        return full[:-len(last)].strip(), last

    return (
        first or fallback_first,
        last or fallback_last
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


def eligible_rows(rows, group, positions, summary):
    id_key = (
        'teamId'
        if group == 'teams'
        else 'playerId'
    )

    identity_fields = (
        'skaterFullName',
        'goalieFullName',
        'teamFullName',
        'playerName',
        'teamAbbrevs',
        'teamAbbrev',
        'positionCode',
        'firstName',
        'lastName'
    )

    for row in rows or []:
        fallback = summary.get(
            row.get(id_key),
            {}
        )

        row = {
            **{
                k: fallback[k]
                for k in identity_fields
                if k in fallback
            },
            **row
        }

        for key in identity_fields:
            if not row.get(key) and fallback.get(key):
                row[key] = fallback[key]

        if group == 'defensemen' and not is_defense(
            position_of(row, positions)
        ):
            continue

        yield row


# Identify Minnesota Wild players and team entries.

def is_wild(row):
    for field in ('teamAbbrevs', 'teamAbbrev'):
        if re.search(
            r'\bMIN\b',
            str(row.get(field) or ''),
            re.IGNORECASE
        ):
            return True

    return str(
        row.get('teamFullName')
        or row.get('teamName')
        or ''
    ).strip().casefold() in {
        'minnesota wild',
        'wild'
    }


# Create the top-seven leaderboard for each statistic.
# Minnesota Wild players are placed first when statistics are tied.

def rank_rows(rows, key, positions, group=None):
    candidates = [
        row
        for row in rows
        if numeric(row.get(key)) and name_of(row)
    ]

    ascending = key in LOWEST_FIRST

    candidates.sort(
        key=lambda row: (
            row[key] if ascending else -row[key],
            not is_wild(row),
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
            key: value,
            'isWild': is_wild(row)
        }

        # Format time on ice as minutes and seconds.
        #
        # Example:
        # 10110 seconds becomes 168:30.

        if value >= 0 and re.fullmatch(
            r'(?:[a-z]*timeonice|[a-z]*toi)'
            r'(?:ev|pp|sh|ot)?'
            r'(?:pergame|pershift)?',
            key.lower()
        ):
            seconds = math.floor(value + 0.5)

            minutes, remaining = divmod(seconds, 60)

            item['formattedValue'] = (
                f'{minutes:02d}:{remaining:02d}'
            )

        # Format percentage statistics.

        elif normalized_key(key) in {
            'savepct',
            'savepercentage',
            'powerplaypct',
            'powerplaypercentage',
            'penaltykillpct',
            'penaltykillpercentage',
            'pointpct',
            'pointpercentage',
            'winpct',
            'winpercentage'
        }:
            item['formattedValue'] = f'{value * 100:.2f}%'

        # Format decimal statistics with two decimal places.

        elif isinstance(value, float):
            item['value'] = item[key] = round(value, 2)

            item['formattedValue'] = f'{value:.2f}'

        # Make value display-ready for DataLinq.
        # Preserve the corresponding numeric value.

        item['numericValue'] = item['value']

        item['value'] = item.get(
            'formattedValue',
            item['numericValue']
        )

        # Add separate first and last names to all player trees.
        # Team entries do not receive player name fields.

        if group != 'teams' and (
            group is not None
            or row.get('playerId') is not None
        ):
            first_name, last_name = player_name_parts(row)

            item['firstName'] = first_name
            item['lastName'] = last_name

        # Preserve existing NHL identity fields.

        for field in (
            'playerId',
            'teamId',
            'skaterFullName',
            'goalieFullName',
            'teamFullName',
            'teamAbbrevs',
            'teamAbbrev'
        ):
            if field in row:
                item[field] = row[field]

        # NEW:
        # Skaters and Defensemen use skaterFullName
        # instead of the duplicate generic name field.
        #
        # This also ensures skaterFullName exists when
        # an NHL report only supplies playerName.

        if group in ('skaters', 'defensemen'):
            item['skaterFullName'] = item.pop('name')

        position = position_of(row, positions)

        if position:
            item['positionCode'] = position

        leaders.append(item)

    return leaders


def raw_rankings(output):
    positions = build_positions(
        output['skaters']
    )

    result = {}
    sources = {}

    for group in (
        'skaters',
        'defensemen',
        'goalies',
        'teams'
    ):
        source_group = (
            'skaters'
            if group == 'defensemen'
            else group
        )

        source = output[source_group]

        id_key = (
            'teamId'
            if group == 'teams'
            else 'playerId'
        )

        summary = {
            row[id_key]: dict(row)
            for row in source.get('summary') or []
            if id_key in row
        }

        # Reuse name components from the existing BIOS report.
        # No additional API requests are needed.
        # Keep rawData unchanged.

        if group != 'teams':
            for bio in source.get('bios') or []:

                if bio.get('playerId') is None:
                    continue

                fallback = summary.setdefault(
                    bio['playerId'],
                    {}
                )

                for field in (
                    'firstName',
                    'lastName'
                ):
                    if not name_component(
                        fallback.get(field)
                    ):
                        component = name_component(
                            bio.get(field)
                        )

                        if component:
                            fallback[field] = component

        by_report = {}
        owner = {}

        for report, raw in source.items():
            if raw is None:
                by_report[report] = None
                continue

            if report == 'bios':
                continue

            rows = list(
                eligible_rows(
                    raw,
                    group,
                    positions,
                    summary
                )
            )

            keys = sorted({
                k
                for r in raw
                for k, v in r.items()
                if stat_key(k) and numeric(v)
            })

            by_report[report] = {}

            for key in keys:
                identity = stat_identity(
                    key,
                    source_group
                )

                if identity in owner:
                    continue

                owner[identity] = (
                    report,
                    key
                )

                by_report[report][key] = rank_rows(
                    rows,
                    key,
                    positions,
                    group
                )

        overview = {}

        stat_sources = {
            key: report
            for report, key in owner.values()
        }

        for _, requested_key in OVERVIEW[source_group]:
            location = owner.get(
                stat_identity(
                    requested_key,
                    source_group
                )
            )

            if location is None:
                continue

            report, key = location

            if key in by_report[report]:
                overview[key] = by_report[report].pop(key)

        result[group] = {
            'overview': overview
        }

        result[group].update({
            r: v
            for r, v in by_report.items()
            if v is None or v
        })

        sources[group] = stat_sources

    return result, sources


def collect(config, get=fetch, pause=time.sleep):
    season = season_id(
        config['season']
    )

    game_type = int(
        config['gameTypeId']
    )

    if game_type not in (2, 3):
        raise ValueError(
            'NHL season-stat reports accept gameTypeId 2 '
            '(regular season) or 3 (playoffs)'
        )

    requested = config['reports']

    skip = SKIP_REPORTS | config_names(
        config,
        'excludeReports'
    )

    additional = config_names(
        config,
        'excludeStats'
    )

    if 'summary' in skip:
        raise ValueError(
            'The summary report is required and cannot be excluded'
        )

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

        for name in dict.fromkeys(requested[group]):
            key = f'{group}/{name}'

            if normalized_key(name) in skip:
                print(
                    f'SKIP {key}: excluded report',
                    flush=True
                )

                continue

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
                        f'Required report {key} failed; refusing deployment'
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

    for group in GROUPS:
        clean_reports(
            output[group],
            group,
            additional
        )

    output['rankings'], output['statSources'] = raw_rankings(
        output
    )

    output['rankingMeta'] = {
        'limit': 7,
        'scope': 'league',
        'lowerIsBetter': sorted(LOWEST_FIRST),
        'ties': (
            'shared rank; Minnesota Wild first, '
            'then alphabetical name and ID at cutoff'
        ),
        'minimumGames': None
    }

    output['generatedAtUtc'] = now_iso()

    return output


# Public JSON categories.

CATEGORY_TITLES = {
    'skaters': 'Skaters',
    'defensemen': 'Defensemen',
    'goalies': 'Goalies',
    'teams': 'Teams',
}


# Website statistic titles.

STAT_TITLES = {
    'points': 'Points',
    'goals': 'Goals',
    'assists': 'Assists',
    'plusMinus': 'Plus / minus',
    'pointsPerGame': 'Points per game',

    'ppGoals': 'Power-play goals',
    'ppPoints': 'Power-play points',
    'powerPlayGoals': 'Power-play goals',
    'powerPlayPoints': 'Power-play points',

    'shGoals': 'Short-handed goals',
    'shPoints': 'Short-handed points',

    'evGoals': 'Even-strength goals',
    'evPoints': 'Even-strength points',

    'shots': 'Shots on goal',
    'shotsOnNet': 'Shots on goal',
    'shotsOnGoal': 'Shots on goal',

    'shootingPct': 'Shooting %',
    'hits': 'Hits',
    'blockedShots': 'Blocked shots',

    'timeOnIcePerGame': 'Time on ice / game',

    'faceoffWinPct': 'Faceoff win %',
    'penaltyMinutes': 'Penalty minutes',
    'gameWinningGoals': 'Game-winning goals',
    'gamesPlayed': 'Games played',

    'savePct': 'Save %',
    'goalsAgainstAverage': 'Goals-against average',
    'goalsAgainstAvg': 'Goals-against average',

    'powerPlayPct': 'Power play %',
    'penaltyKillPct': 'Penalty kill %',
    'pointPct': 'Points %',

    'losses': 'Losses (most)',
    'otLosses': 'Overtime losses (most)',
    'giveaways': 'Giveaways (most)'
}


REPORT_TITLES = {
    'overview': 'Overview — key stats',
    'summary': 'Summary',
    'bios': 'Bios',
    'faceoffpercentages': 'Faceoff percentages',
    'faceoffwins': 'Faceoff wins',
    'goalsForAgainst': 'Goals for / against',
    'realtime': 'Real-time stats',
    'penalties': 'Penalties',
    'penaltykill': 'Penalty kill',
    'penaltyShots': 'Penalty shots',
    'powerplay': 'Power play',
    'puckPossessions': 'Puck possession',
    'summaryshooting': 'Shooting summary',
    'percentages': 'Percentages',
    'scoringRates': 'Scoring rates',
    'scoringpergame': 'Scoring per game',
    'shootout': 'Shootout',
    'shottype': 'Shot type',
    'timeonice': 'Time on ice',
    'advanced': 'Advanced',
    'daysrest': 'Days of rest',
    'savesByStrength': 'Saves by strength',
    'startedVsRelieved': 'Started vs. relieved',
    'daysbetweengames': 'Days between games',
    'goalsagainstbystrength': 'Goals against by strength',
    'goalsbyperiod': 'Goals by period',
    'goalsforbystrength': 'Goals for by strength',
    'leadingtrailing': 'Leading / trailing',
    'outshootoutshotby': 'Outshooting / outshot by',
    'penaltykilltime': 'Penalty kill time',
    'powerplaytime': 'Power play time',
    'scoretrailfirst': 'Scored / trailed first',
    'goalgames': 'Goal games'
}


def stat_title(key):
    if key in STAT_TITLES:
        return STAT_TITLES[key]

    title = re.sub(
        r'([a-z0-9])([A-Z])',
        r'\1 \2',
        key
    )

    title = re.sub(
        r'\bPct\b',
        '%',
        title
    )

    return title[:1].upper() + title[1:]


def unique_title(title, key, used, separator=" "):
    """Prevent duplicate titles from overwriting statistics."""

    candidate = title

    if candidate in used:
        candidate = f'{title}{separator}({key})'

    suffix = 2

    while candidate in used:
        candidate = (
            f'{title}{separator}({key})'
            f'{separator}{suffix}'
        )

        suffix += 1

    used.add(candidate)

    return candidate


# Build the final DataLinq JSON hierarchy.
#
# Skaters
#   POINTS
#     Player 1
#       skaterFullName
#       firstName
#       lastName
#       value
#     Player 2
#     ...
#
# Defensemen
#   POINTS
#     Player 1
#     ...
#
# Goalies
#   WINS
#     Player 1
#     ...
#
# Teams
#   POINTS
#     Team 1
#     ...


def public_feed(data):
    output = {}

    entry_labels = {
        'skaters': 'Player',
        'defensemen': 'Player',
        'goalies': 'Player',
        'teams': 'Team',
    }

    tree_names = {
        'categories': dict(CATEGORY_TITLES),
        'reports': {},
        'statistics': {},
        'statisticLabels': {},
        'reportStats': {},
        'entryLabels': entry_labels,
    }

    for group, category_title in CATEGORY_TITLES.items():
        ranks = data['rankings'][group]

        category = output[category_title] = {}

        report_map = {}
        stat_map = {}
        stat_labels = {}
        report_stats = {}

        used_reports = set()
        used_stats = set()
        used_json_stats = set()

        # Publish every statistic once directly under its category.

        for report, stats in ranks.items():
            report_map[report] = unique_title(
                REPORT_TITLES.get(
                    report,
                    stat_title(report)
                ),
                report,
                used_reports
            )

            if stats is None:
                report_stats[report] = None
                continue

            report_stats[report] = list(stats)

            for key, leaders in stats.items():

                # Website titles use uppercase letters and spaces.

                title = unique_title(
                    stat_title(key).upper(),
                    key.upper(),
                    used_stats
                )

                # JSON titles use uppercase letters and underscores.

                json_title = unique_title(
                    re.sub(r'\s+', '_', title),
                    re.sub(r'\s+', '_', key.upper()),
                    used_json_stats,
                    separator='_'
                )

                stat_map[key] = json_title

                stat_labels[key] = title

                # Preserve the existing DataLinq tree ordering.
                # Number by slot instead of shared rank.

                category[json_title] = {
                    f'{entry_labels[group]} {i}': row
                    for i, row in reversed(
                        list(
                            enumerate(
                                leaders[:7],
                                start=1
                            )
                        )
                    )
                }

        tree_names['reports'][group] = report_map

        tree_names['statistics'][group] = stat_map

        tree_names['statisticLabels'][group] = stat_labels

        tree_names['reportStats'][group] = report_stats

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

    output['schemaVersion'] = 7

    output['treeNames'] = tree_names

    # Preserve source data for website filtering and sorting.

    output['rawData'] = {
        group: data[group]
        for group in (
            'skaters',
            'goalies',
            'teams'
        )
    }

    return output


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

    html_source = ROOT / 'site' / 'index.html'

    if not html_source.exists():
        html_source = ROOT / 'index.html'

    if not html_source.exists():
        raise FileNotFoundError(
            'Cannot locate index.html in site/ or repository root'
        )

    shutil.copy2(
        html_source,
        args.output / 'index.html'
    )

    print(
        f'Published build: {target} '
        f'({target.stat().st_size:,} bytes)'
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
