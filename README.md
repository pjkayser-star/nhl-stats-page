# NHL Stats Feed

A GitHub Pages data explorer plus a single generated `nhl-stats.json` file for DataLinq or another JSON client. No package install, web server, or account token is needed for the collector's documented public API endpoints. Confirm that your organization's intended automated retrieval and redistribution are authorized before enabling the workflow. NHL terms: https://www.nhl.com/info/terms-of-service

## 1. Create your GitHub repository

1. In GitHub, create a repository named `nhl-stats` with a README and default branch `main`. Use a repository and Pages visibility appropriate for your authorized data distribution. GitHub Pages is normally public, even with a private repository; do not publish credentials or restricted data.
2. In GitHub Desktop, choose **File > Clone repository** and select `nhl-stats`. Alternatively, clone with `git clone https://github.com/YOUR-USERNAME/nhl-stats.git`.
3. Extract this package and copy its **contents**, including the `.github` folder and `.gitignore`, into the cloned repo folder. On Windows, ensure hidden/dot-prefixed files are copied. Do not create an extra nested `nhl-stats` folder. Replace the starter README if prompted.
4. In GitHub Desktop, enter `Add stats feed` in Summary and **Commit to main** then **Push origin**. Or `git add . && git commit -m "Add stats feed" && git push`.
5. On github.com, open the repo **Settings > Pages > Build and deployment > Source**, choose **GitHub Actions**. If the first push triggered a failed build because Pages was not enabled, simply run it again after this step.
6. Open **Actions > Refresh NHL stats and publish > Run workflow**, choose main, and run.
7. Once build and deploy both succeed, **Settings > Pages** gives the published URL. If the build fails, click its run, expand the Generate JSON and website step, and inspect the endpoint and error. No new site is deployed if a required summary report fails.

## 2. Use the feed

Site: `https://YOUR-USERNAME.github.io/nhl-stats/`

JSON: `https://YOUR-USERNAME.github.io/nhl-stats/nhl-stats.json`

Replace YOUR-USERNAME with your actual user or organization name (and replace the repo path if you changed the repository name). The site's **Copy URL** button provides the exact endpoint. In XPression DataLinq Server, add a JSON data source with the URL and inspect the arrays. No website scraping or browser headers are required in DataLinq itself.

The page shows the last generated timestamp, identifies unsuccessful reports, and lets you search, filter, sort and page through the original fields. The page reads the same file as DataLinq.

## 3. JSON schema

- `schemaVersion`, `source`, `seasonId`, `gameTypeId`, `generatedAtUtc`, `complete`: metadata; `complete` is false when any optional report failed.
- `skaters`, `goalies`, `teams`: objects keyed by report name. Each report contains the original array of NHL data rows. Every returned field is preserved, including player or team identifiers when provided. No rows are intentionally limited to top leaders.
- `reportStatus`: status and row counts for each report. A successfully fetched empty report is `[]`. A report that failed to fetch is `null`, not an empty array, and `reportStatus` includes the error.

Illustrative structure only (not current player stats):

```json
{
  "seasonId": 20262027,
  "gameTypeId": 2,
  "complete": true,
  "skaters": {"summary": [{"skaterFullName": "Example Player", "playerId": 123, "teamAbbrevs": "MIN", "points": 10}], "powerplay": []},
  "goalies": {"summary": []},
  "teams": {"summary": []}
}
```

Suggested DataLinq report paths (exact syntax depends on your DataLinq version): `skaters/summary`, `skaters/powerplay`, `goalies/summary`, `teams/summary`, and `teams/penaltykill`. Keep the raw `playerId` or `teamId` instead of the row number as a stable lookup key when available. NHL data is not sorted in any guaranteed order. For display rank sort the desired report field, or add a specific ranking feed later.

Percentages and time values retain NHL's original numeric units. Check report field semantics before displaying values on air.

## 4. Customize

Edit `config.json` and commit to main:

- `season`: `"auto"` changes to a new season on July 1 (UTC). Specify `"20262027"` to pin a season if needed.
- `gameTypeId`: `2` regular season; `3` playoffs; `1` preseason. One game type at a time in this starter project.
- `reports`: configurable list of 47 known core season-stat report endpoints across the three categories. Additional NHL reports may exist, or be added/changed in the future. All-time aggregates, individual games, NHL EDGE tracking data and leader/milestone endpoints are not included in this starter config.
- `strictReports`: `false` publishes a clearly flagged partial feed if optional reports fail. If you require a complete feed for broadcast, set this to `true` so any report failure prevents the new deployment and the previous successful site remains in place. Failure of any category's summary always prevents deployment.

Update frequency is specified in `.github/workflows/update.yml`. The provided `17 * * * *` cron runs approximately hourly (minute 17 UTC), plus manually or on pushes to main. GitHub Actions scheduled jobs can be delayed, and GitHub may disable schedules for inactive public repos after 60 days. This is not a guaranteed real-time feed. Always check `generatedAtUtc` and `complete` before use.

## 5. Local testing (optional)

Requires Python 3.10+.

```sh
python -m unittest discover -s tests -v
python build.py
python -m http.server 8000 --directory dist
```

Open `http://localhost:8000/` after a successful build.

The included automated tests use simulated API responses to validate pagination, filtering parameters, and report failure behavior. The site logic was tested against a simulated DOM and a test fixture; browser rendering was not verified in this environment. Live requests from the development environment returned HTTP 400 (Unsupported request), so the first GitHub run must verify the upstream endpoints, report availability, and any network restrictions. No live stats are included in this package.

## Sources

- NHL stats: https://www.nhl.com/stats/
- NHL stats REST endpoints (community reference): https://github.com/Zmalski/NHL-API-Reference
- Report endpoint list: https://github.com/kendalga23/NHL_GIT_LAB/blob/master/new-api.md
- GitHub Pages custom workflows: https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages
