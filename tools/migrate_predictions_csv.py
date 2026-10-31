"""One-off migration for predictions.csv rows written before the cycle_id column was added to
research.PREDICTIONS_HEADER. The file's header was never rewritten when that column was added
(research._append_csv only ever writes a header for a brand-new file), so every row logged since
has 12 columns sitting under an 11-column header - shifted by one (symbol strings landing in the
pL column, etc). research._append_csv now refuses to append to a file whose header doesn't match
instead of corrupting it further; this script repairs data already on disk.

Backs up the original (timestamped, never overwritten) and rewrites every row under the CURRENT
PREDICTIONS_HEADER: an old 11-column row gets an empty cycle_id inserted as its 2nd column; an
already-correct 12-column row is kept as-is; anything else is reported and left out. Idempotent -
run it again on an already-migrated file and it does nothing (no new backup, no rewrite).

Usage: python tools/migrate_predictions_csv.py [path/to/predictions.csv]
(defaults to research.PREDICTIONS_CSV, i.e. DATA_DIR/research/predictions.csv)
"""
import csv
import os
import shutil
import sys
import time

sys.path.insert(0, __file__.rsplit('tools', 1)[0] or '.')
import research  # noqa: E402

OLD_HEADER = ['time', 'symbol', 'pL', 'pS', 'thrL', 'thrS', 'edge', 'side', 'sent', 'atrp', 'ret24']
NEW_HEADER = research.PREDICTIONS_HEADER  # time, cycle_id, symbol, pL, pS, thrL, thrS, edge, side, sent, atrp, ret24


def migrate(path):
    if not os.path.exists(path):
        print(f'{path}: does not exist - nothing to migrate')
        return 0
    with open(path, newline='') as f:
        rows = list(csv.reader(f))
    if not rows:
        print(f'{path}: empty file - nothing to migrate')
        return 0

    header, data_rows = rows[0], rows[1:]
    n_old = sum(1 for r in data_rows if len(r) == len(OLD_HEADER))
    n_new = sum(1 for r in data_rows if len(r) == len(NEW_HEADER))
    n_other = len(data_rows) - n_old - n_new

    if n_old == 0 and header == NEW_HEADER:
        print(f'{path}: already migrated ({n_new} row(s), header matches) - nothing to do')
        if n_other:
            print(f'  note: {n_other} row(s) have neither {len(OLD_HEADER)} nor {len(NEW_HEADER)} '
                  f'columns and were left exactly as they are - inspect manually')
        return 0

    backup = f'{path}.pre-migration-{time.strftime("%Y%m%dT%H%M%S")}.bak'
    shutil.copy2(path, backup)
    print(f'backed up original to {backup}')

    out_rows = []
    for r in data_rows:
        if len(r) == len(OLD_HEADER):
            t, sym, pL, pS, thrL, thrS, edge, side, sent, atrp, ret24 = r
            out_rows.append([t, '', sym, pL, pS, thrL, thrS, edge, side, sent, atrp, ret24])
        elif len(r) == len(NEW_HEADER):
            out_rows.append(r)
        else:
            print(f'  skipping malformed row ({len(r)} columns, expected {len(OLD_HEADER)} or '
                  f'{len(NEW_HEADER)}): {r}')

    tmp = path + '.tmp'
    with open(tmp, 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(NEW_HEADER)
        w.writerows(out_rows)
    os.replace(tmp, path)

    print(f'{path}: migrated {n_old} old 11-column row(s) (cycle_id set to empty), kept {n_new} '
          f'already-correct 12-column row(s), skipped {n_other} malformed row(s)')
    return 0


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else research.PREDICTIONS_CSV
    return migrate(path)


if __name__ == '__main__':
    sys.exit(main())
