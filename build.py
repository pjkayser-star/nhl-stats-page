#!/usr/bin/env python3
"""Collect NHL season statistical reports into one static JSON file."""

import argparse
from datetime import datetime, timezone
import json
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
        [
            {
                'property': row_id,
                'direction': 'ASC'
            }
        ],
        separators=(',', ':')
    )

    # Updated NHL API requirements:
    # Season range, JSON sorting and 100-row pagination.

    for start in range(0, 10000, page_size):

        params = {
            'isAggregate': 'false',
            'isGame': 'false',
            'sort': sort,
            'start': start,
            'limit': page_size,
            'cayenneExp': (
                f'gameTypeId={game_type} '
                f'and seasonId<={season} '
                f'and seasonId>={season}'
            )
        }

        url = (
            f'{BASE}/{GROUPS[group]}/{name}?'
            f'{urlencode(params, quote_via=quote)}'
        )

        pause(0.4)

        result = get(url)

        if not isinstance(result, dict) or not isinstance(result.get('data'), list):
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

        if len(page) != min(page_size, total - start):
            raise ValueError(
                f'Unexpected page length at offset {start}: '
                f'got {len(page)}, expected {min(page_size, total - start)}'
            )

        if start and page and page == rows[-len(page):]:
            raise ValueError('Pagination repeated the preceding rows')

        rows.extend(page)

        if len(rows) == total:
            return rows

    raise ValueError('Too many pages')


def collect(config, get=fetch, pause=time.sleep):

    season = season_id(config['season'])
    game_type = int(config['gameTypeId'])

    if game_type not in (2, 3):
        raise ValueError(
            'NHL season-stat reports accept gameTypeId 2 '
            '(regular season) or 3 (playoffs)'
        )

    requested = config['reports']

    for group in GROUPS:

        if group not in requested or 'summary' not in requested[group]:
            raise ValueError(f'{group} must include summary')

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

                if name == 'summary' or config.get('strictReports', False):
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

    output['generatedAtUtc'] = now_iso()

    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)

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
        args.config.read_text(encoding='utf-8')
    )

    data = collect(config)

    args.output.mkdir(parents=True, exist_ok=True)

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

    # Find index.html in either location.
    html_source = ROOT / 'site' / 'index.html'

    if not html_source.exists():
        html_source = ROOT / 'index.html'

    if not html_source.exists():
        raise FileNotFoundError('Cannot locate index.html')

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


if __name__ == '__main__':
    main()
