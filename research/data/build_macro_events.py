"""Builds research/data/macro_events.csv from the ACTUAL release dates read from the public pages on 2026-11-18 (one-off network use by a person; the study itself reads only the CSV).
Sources: federalreserve.gov/monetarypolicy/fomccalendars.htm (decision day = last meeting day), bls.gov/bls/news-release/cpi.htm and /empsit.htm (the archive file name
carries the actual release date), bls.gov/bls/2025-lapse-revised-release-dates.htm (the autumn-2025 lapse). Times: FOMC statement 14:00 and CPI/NFP 08:30 US Eastern, converted
to UTC with the DST rules (zoneinfo America/New_York). Run: python research/data/build_macro_events.py"""
import csv
import os
from datetime import datetime
from zoneinfo import ZoneInfo

FOMC = ['2023-02-01', '2023-03-22', '2023-05-03', '2023-06-14', '2023-07-26', '2023-09-20', '2023-11-01', '2023-12-13',
        '2024-01-31', '2024-03-20', '2024-05-01', '2024-06-12', '2024-07-31', '2024-09-18', '2024-11-07', '2024-12-18',
        '2025-01-29', '2025-03-19', '2025-05-07', '2025-06-18', '2025-07-30', '2025-09-17', '2025-10-29', '2025-12-10',
        '2026-01-28', '2026-03-18', '2026-04-29', '2026-06-17', '2026-07-29', '2026-09-16', '2026-10-28']        # 2026-12-09 is in the future
CPI = ['2023-02-14', '2023-03-14', '2023-04-12', '2023-05-10', '2023-06-13', '2023-07-12', '2023-08-10', '2023-09-13', '2023-10-12', '2023-11-14', '2023-12-12', '2024-01-11',
       '2024-02-13', '2024-03-12', '2024-04-10', '2024-05-15', '2024-06-12', '2024-07-11', '2024-08-14', '2024-09-11', '2024-10-10', '2024-11-13', '2024-12-11', '2025-01-15',
       '2025-02-12', '2025-03-12', '2025-04-10', '2025-05-13', '2025-06-11', '2025-07-15', '2025-08-12', '2025-09-11', '2025-10-24', '2025-12-18', '2026-01-13',
       '2026-02-13', '2026-03-11', '2026-04-10', '2026-05-12', '2026-06-10', '2026-07-14', '2026-08-12', '2026-09-11', '2026-10-14', '2026-11-10']        # Oct-2025 CPI: never published
NFP = ['2023-02-03', '2023-03-10', '2023-04-07', '2023-05-05', '2023-06-02', '2023-07-07', '2023-08-04', '2023-09-01', '2023-10-06', '2023-11-03', '2023-12-08', '2024-01-05',
       '2024-02-02', '2024-03-08', '2024-04-05', '2024-05-03', '2024-06-07', '2024-07-05', '2024-08-02', '2024-09-06', '2024-10-04', '2024-11-01', '2024-12-06', '2025-01-10',
       '2025-02-07', '2025-03-07', '2025-04-04', '2025-05-02', '2025-06-06', '2025-07-03', '2025-08-01', '2025-09-05', '2025-11-20', '2025-12-16', '2026-01-09',
       '2026-02-11', '2026-03-06', '2026-04-03', '2026-05-08', '2026-06-05', '2026-07-02', '2026-08-07', '2026-09-04', '2026-10-02', '2026-11-06']        # Oct-2025 NFP: never published
ET, UTC = ZoneInfo('America/New_York'), ZoneInfo('UTC')
FED_URL = 'https://www.federalreserve.gov/newsevents/pressreleases/monetary{d}a.htm'
BLS_URL = {'CPI': 'https://www.bls.gov/news.release/archives/cpi_{m}{d}{y}.htm', 'NFP': 'https://www.bls.gov/news.release/archives/empsit_{m}{d}{y}.htm'}
NOTES = {('CPI', '2025-10-24'): 'Sep-2025 CPI, delayed from the original date by the 2025 lapse in appropriations (revised-dates page: bls.gov/bls/2025-lapse-revised-release-dates.htm)',
         ('CPI', '2025-12-18'): 'Nov-2025 CPI, delayed from 2025-12-10 by the 2025 lapse; the Oct-2025 CPI was never published',
         ('NFP', '2025-11-20'): 'Sep-2025 Employment Situation, delayed from 2025-10-03 by the 2025 lapse',
         ('NFP', '2025-12-16'): 'Nov-2025 Employment Situation, delayed from 2025-12-05 by the 2025 lapse; the Oct-2025 report was never published',
         ('CPI', '2026-01-13'): 'Dec-2025 CPI, kept its original date', ('NFP', '2026-01-09'): 'Dec-2025 Employment Situation, kept its original date'}
rows = []
for typ, dates, hh, mm in (('FOMC', FOMC, 14, 0), ('CPI', CPI, 8, 30), ('NFP', NFP, 8, 30)):
    for d in dates:
        dt = datetime.strptime(d, '%Y-%m-%d').replace(hour=hh, minute=mm, tzinfo=ET).astimezone(UTC)
        url = FED_URL.format(d=d.replace('-', '')) if typ == 'FOMC' else BLS_URL[typ].format(y=d[:4], m=d[5:7], d=d[8:])
        rows.append((dt.strftime('%Y-%m-%d'), dt.strftime('%H:%M'), typ, url, NOTES.get((typ, d), 'rate decision (statement 14:00 ET)' if typ == 'FOMC' else ''), 1))
# unscheduled item on the FOMC page: NOT a rate decision, flagged and EXCLUDED from the study (study=0) until Ahmed decides
rows.append(('2025-08-22', '14:00', 'FOMC', 'https://www.federalreserve.gov/newsevents/pressreleases/monetary20250822a.htm',
             'unscheduled NOTATION VOTE (Statement on Longer-Run Goals and Monetary Policy Strategy), not a rate decision; press release states 10:00 a.m. EDT (= 14:00 UTC); study=0', 0))
assert all(datetime.strptime(r[0], '%Y-%m-%d').weekday() < 5 for r in rows), 'a release on a weekend'
assert len({(r[0], r[1], r[2]) for r in rows}) == len(rows), 'duplicate row'
rows.sort(key=lambda r: (r[0], r[1]))
out = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'macro_events.csv')
with open(out, 'w', encoding='utf-8', newline='') as f:
    w = csv.writer(f, lineterminator='\n')
    w.writerow(['date', 'time_utc', 'type', 'source_url', 'note', 'study'])
    w.writerows(rows)
print(out, len(rows), 'rows')
