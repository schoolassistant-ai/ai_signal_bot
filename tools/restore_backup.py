"""Offline restore of a Smart Bot backup archive (T0.3).

    python tools/restore_backup.py ARCHIVE.tar.gz --dest DIR            # dry check + restore into DIR
    python tools/restore_backup.py ARCHIVE.tar.gz --dest DIR --check    # validate only, write nothing

Use it on a COPY of the data directory first (restore is tested that way), or on the stopped bot's
volume. The same validation as the Telegram /restore is applied: safe member names only, allowlisted
files only, every sha256 must match the manifest. Everything that is about to be replaced is first
copied to DIR/pre_restore_<UTC time>/.

The tool does NOT check whether a bot is running on DIR: stop the bot first when restoring a live volume.
Never prints any secret (an archive cannot contain one - see backup.py).
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import backup  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('archive')
    ap.add_argument('--dest', required=True, help='data directory to restore into (a COPY first!)')
    ap.add_argument('--check', action='store_true', help='validate the archive and exit without writing')
    args = ap.parse_args(argv)
    try:
        manifest, files = backup.read_archive(args.archive)
    except backup.BackupError as e:
        print(f'REFUSED: {e}')
        return 2
    print('archive OK:', backup.describe(manifest, files))
    if args.check:
        return 0
    if not os.path.isdir(args.dest):
        print(f'REFUSED: {args.dest} is not an existing directory')
        return 2
    pre = backup.apply_restore(manifest, files, args.dest)
    print(f'restored {len(files)} file(s) into {args.dest}; previous files saved in {pre}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
