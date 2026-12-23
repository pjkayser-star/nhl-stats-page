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
GROUPS = {'skaters': 'skater', 'goalies': 'goalie', 'teams': 'team'}


def season_id(value, now=None):
    if str(value).lower() == 'auto':
        now = now or datetime.now(timezone.utc)
        y = now.year - (now.month < 7)
        return int(f'{y}{y+1}')
    s = str(value)
    if not re.fullmatch(r'\d{8}', s) or int(s[4:]) != int(s[:4]) + 1:
        raise ValueError('season must be auto or an eight-digit season ID such as 20262027')
    return int(s)


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def fetch(url):
    """Retry temporary failures; never retry a permanent 4xx error."""
    for attempt in range(3):
        try:
            req = Request(url, headers={'Accept': 'application/json', 'User-Agent': 'NHLStatsFeed/1.0 (authorized stats integration)'})
            with urlopen(req, timeout=25) as response:
                payload = json.load(response)
            return payload
        except HTTPError as exc:
            if exc.code not in (408, 429, 500, 502, 503, 504) or attempt == 2:
                detail = exc.read(500).decode('utf-8', errors='replace').strip()
                raise ValueError(f'HTTP {exc.code}: {detail or exc.reason}') from exc
            retry_after = exc.headers.get('Retry-After', '')
            delay = min(60, int(retry_after)) if retry_after.isdigit() else 3 * (attempt + 1)
