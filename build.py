def rank_rows(rows, key, positions):
    candidates = [
        row for row in rows
        if numeric(row.get(key)) and name_of(row)
    ]

    ascending = key in LOWEST_FIRST

    candidates.sort(
        key=lambda row: (
            row[key] if ascending else -row[key],
            name_of(row).casefold(),
            str(row.get('playerId') or row.get('teamId') or '')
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

        # Format time on ice as MM:SS
        if value >= 0 and re.fullmatch(
            r'(?:[a-z]*timeonice|[a-z]*toi)(?:ev|pp|sh|ot)?(?:pergame|pershift)?',
            key.lower()
        ):
            seconds = math.floor(value + 0.5)
            minutes, remaining = divmod(seconds, 60)

            item['formattedValue'] = f'{minutes:02d}:{remaining:02d}'

        for field in (
            'playerId', 'teamId', 'skaterFullName',
            'goalieFullName', 'teamFullName',
            'teamAbbrevs', 'teamAbbrev', 'gamesPlayed'
        ):
            if field in row:
                item[field] = row[field]

        position = position_of(row, positions)

        if position:
            item['positionCode'] = position

        leaders.append(item)

    return leaders
