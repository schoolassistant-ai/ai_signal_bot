"""tools/migrate_predictions_csv.py: one-off repair for predictions.csv rows written before
cycle_id was added to research.PREDICTIONS_HEADER (which shifted every subsequent row by one
column under the never-updated old header). Must back up the original, convert old 11-column
rows (inserting an empty cycle_id), keep already-correct 12-column rows as-is, report counts,
and be idempotent."""
import csv
import glob
import os
import sys

import research

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))
import migrate_predictions_csv as migrate_mod  # noqa: E402

OLD_HEADER = migrate_mod.OLD_HEADER
NEW_HEADER = migrate_mod.NEW_HEADER


def _read_csv(path):
    with open(path, newline='') as f:
        return list(csv.reader(f))


def _write_csv(path, header, rows):
    with open(path, 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def _old_row(symbol='AUSDT'):
    return [symbol, '0.1', '-0.1', '0.05', '0.06', '0.04', 'LONG', 'no', '0.01', '0.0']


def _new_row(symbol='BUSDT', cycle_id='2026010100'):
    return [cycle_id, symbol, '0.2', '-0.2', '0.05', '0.06', '0.14', 'LONG', 'yes', '0.02', '1.0']


def test_migrates_old_11_column_rows_inserting_empty_cycle_id(tmp_path):
    path = str(tmp_path / 'predictions.csv')
    _write_csv(path, OLD_HEADER, [['2026-01-01T00:00:00'] + _old_row()])

    rc = migrate_mod.migrate(path)

    assert rc == 0
    rows = _read_csv(path)
    assert rows[0] == NEW_HEADER
    assert rows[1] == ['2026-01-01T00:00:00', '', 'AUSDT', '0.1', '-0.1', '0.05', '0.06', '0.04',
                       'LONG', 'no', '0.01', '0.0']


def test_keeps_already_correct_12_column_rows_as_is(tmp_path):
    path = str(tmp_path / 'predictions.csv')
    row = ['2026-01-01T00:00:00'] + _new_row()
    _write_csv(path, OLD_HEADER, [row])  # header is stale/irrelevant - migrate() looks at row length

    migrate_mod.migrate(path)

    rows = _read_csv(path)
    assert rows[0] == NEW_HEADER
    assert rows[1] == row


def test_mixed_file_migrates_old_and_keeps_new_rows(tmp_path):
    path = str(tmp_path / 'predictions.csv')
    old = ['2026-01-01T00:00:00'] + _old_row('AUSDT')
    new = ['2026-01-01T01:00:00'] + _new_row('BUSDT')
    _write_csv(path, OLD_HEADER, [old, new])

    migrate_mod.migrate(path)

    rows = _read_csv(path)
    assert rows[0] == NEW_HEADER
    assert rows[1] == ['2026-01-01T00:00:00', '', 'AUSDT', '0.1', '-0.1', '0.05', '0.06', '0.04',
                       'LONG', 'no', '0.01', '0.0']
    assert rows[2] == new


def test_reports_and_skips_malformed_rows(tmp_path, capsys):
    path = str(tmp_path / 'predictions.csv')
    old = ['2026-01-01T00:00:00'] + _old_row('AUSDT')
    garbage = ['only', 'three', 'fields']
    _write_csv(path, OLD_HEADER, [old, garbage])

    migrate_mod.migrate(path)

    rows = _read_csv(path)
    assert len(rows) == 2  # header + the one valid migrated row - garbage was dropped
    out = capsys.readouterr().out
    assert 'skipping malformed row' in out
    assert 'skipped 1 malformed row' in out


def test_backs_up_the_original_before_rewriting(tmp_path):
    path = str(tmp_path / 'predictions.csv')
    old = ['2026-01-01T00:00:00'] + _old_row('AUSDT')
    _write_csv(path, OLD_HEADER, [old])

    migrate_mod.migrate(path)

    backups = glob.glob(str(tmp_path / 'predictions.csv.pre-migration-*.bak'))
    assert len(backups) == 1
    assert _read_csv(backups[0]) == [OLD_HEADER, old]  # exact original content preserved


def test_is_idempotent_second_run_is_a_noop(tmp_path, capsys):
    path = str(tmp_path / 'predictions.csv')
    old = ['2026-01-01T00:00:00'] + _old_row('AUSDT')
    _write_csv(path, OLD_HEADER, [old])

    migrate_mod.migrate(path)
    rows_after_first = _read_csv(path)
    backups_after_first = glob.glob(str(tmp_path / 'predictions.csv.pre-migration-*.bak'))

    capsys.readouterr()  # drain the first run's output
    rc = migrate_mod.migrate(path)
    rows_after_second = _read_csv(path)
    backups_after_second = glob.glob(str(tmp_path / 'predictions.csv.pre-migration-*.bak'))

    assert rc == 0
    assert rows_after_second == rows_after_first  # file unchanged
    assert backups_after_second == backups_after_first  # no new backup was made
    assert 'already migrated' in capsys.readouterr().out


def test_missing_file_is_a_noop(tmp_path, capsys):
    path = str(tmp_path / 'does_not_exist.csv')
    rc = migrate_mod.migrate(path)
    assert rc == 0
    assert not os.path.exists(path)
    assert 'does not exist' in capsys.readouterr().out


def test_empty_file_is_a_noop(tmp_path, capsys):
    path = str(tmp_path / 'predictions.csv')
    open(path, 'w').close()
    rc = migrate_mod.migrate(path)
    assert rc == 0
    assert os.path.getsize(path) == 0
    assert 'empty file' in capsys.readouterr().out


def test_defaults_to_the_real_predictions_csv_path_when_no_arg_given(monkeypatch, tmp_path, capsys):
    path = str(tmp_path / 'predictions.csv')
    monkeypatch.setattr(research, 'PREDICTIONS_CSV', path)
    monkeypatch.setattr(migrate_mod.research, 'PREDICTIONS_CSV', path)
    monkeypatch.setattr(migrate_mod.sys, 'argv', ['migrate_predictions_csv.py'])

    rc = migrate_mod.main()

    assert rc == 0
    assert path in capsys.readouterr().out
