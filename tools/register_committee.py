"""A65: registers the seed committee (ONE challenger slot, 3 members) in the model registry.

  python tools/register_committee.py --for-trained-at "2026-10-30 17:00:00" --member 11=research/committee/g1/seed11 --member 13=research/committee/g1/seed13
  (dry run: prints what it would register)         add --write to register.

The champion member is the live model; the extra members' meta.json must carry the same trained_at (the champion they were fitted beside), finite thr_L / thr_S and
the 65 feature names. Files are copied to <DATA_DIR>/registry/<id>/m<seed>/ and their sha256 recorded in the entry.

AFTER --write: RESTART THE BOT SERVICE. The running bot keeps the registry in memory and would write its own copy back (without this entry) at its next registry save.
Registering does nothing by itself: the books run only with SHADOW_COMMITTEE=true (and SHADOW_ENABLED), the live filter only with LIVE_COMMITTEE_C1=true."""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import registry as R  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--id', default='committee-g1')
    ap.add_argument('--for-trained-at', required=True, help="the live champion's meta trained_at, exactly")
    ap.add_argument('--member', action='append', default=[], metavar='SEED=DIR', help='an extra member (repeat), e.g. 11=research/committee/g1/seed11')
    ap.add_argument('--champion-seed', type=int, default=7)
    ap.add_argument('--root', default=None, help='registry directory (default: DATA_DIR/registry)')
    ap.add_argument('--write', action='store_true')
    a = ap.parse_args(argv)
    dirs = {}
    for m in a.member:
        seed, _, d = m.partition('=')
        dirs[int(seed)] = d
    reg = R.Registry(a.root) if a.root else R.Registry()
    print(f'committee {a.id}: champion seed {a.champion_seed} (the live model, trained_at {a.for_trained_at!r}) + extra members {sorted(dirs)}')
    print(f'registry {reg.root}: {len(reg.challengers())} of {R.MAX_CHALLENGERS} challenger slot(s) used now')
    if not a.write:
        print('DRY RUN - nothing written. Add --write to register.')
        return 0
    rid = reg.register_committee(a.id, a.for_trained_at, dirs, champion_seed=a.champion_seed)
    e = reg.get(rid)
    for m in e['members']:
        print(' member', m.get('seed'), m.get('role') or m['dir'], {k: v[:12] for k, v in (m.get('sha') or {}).items()})
    print('REGISTERED. Restart the bot service now (see the file header).')
    return 0


if __name__ == '__main__':
    sys.exit(main())
