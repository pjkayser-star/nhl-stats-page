        for row in skaters.get(report) or []:
            if row.get('playerId') is not None and row.get('positionCode'):
                out[row['playerId']] = row['positionCode']
    return out


def eligible_rows(rows, group, positions, skater_summary):
    for row in rows or []:
        if group == 'defensemen' and not is_defense(position_of(row, positions)):
            continue
        if not name_of(row) and row.get('playerId') in skater_summary:
            # Keep original report fields; supply missing descriptive fields.
            metadata = {k: v for k, v in skater_summary[row['playerId']].items() if k in ('skaterFullName', 'teamAbbrevs', 'teamAbbrev', 'positionCode', 'gamesPlayed')}
            row = {**metadata, **row}
        yield row


def rank_rows(rows, key, positions):
    candidates = [row for row in rows if numeric(row.get(key)) and name_of(row)]
    ascending = key in LOWEST_FIRST
    candidates.sort(key=lambda row:(row[key] if ascending else -row[key],
                                    name_of(row).casefold(), str(row.get('playerId') or row.get('teamId') or '')))
    leaders = []
    rank = 0
    previous = None
    for i, row in enumerate(candidates[:7]):
        value = row[key]
        if i == 0 or value != previous:
            rank = i+1
        previous = value
        item = {'rank': rank, 'name': name_of(row), 'value': value, key: value}
        for field in ('playerId', 'teamId', 'skaterFullName', 'goalieFullName',
                      'teamFullName', 'teamAbbrevs', 'teamAbbrev', 'gamesPlayed'):
            if field in row:
                item[field] = row[field]
        position = position_of(row, positions)
        if position:
            item['positionCode'] = position
        leaders.append(item)
    return leaders


def raw_rankings(output):
    positions = build_positions(output['skaters'])
    skater_summary = {row['playerId']: row for row in output['skaters'].get('summary') or [] if 'playerId' in row}
    result = {}
    for group in ('skaters', 'defensemen', 'goalies', 'teams'):
        source = output['skaters'] if group == 'defensemen' else output[group]
        by_report = {}
        for report, raw in source.items():
            if raw is None:
                by_report[report] = None
                continue
            # Bios contain descriptions, not season-stat leaderboards.
            if report == 'bios':
                by_report[report] = {}
                continue
            rows = list(eligible_rows(raw, group, positions, skater_summary))
            # Discover numeric performance fields from original report rows.
