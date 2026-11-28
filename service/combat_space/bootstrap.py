"""Offline wheel reconstruction confined to this package. No global installation.

Download missing wheels in a normal terminal with pip download --require-hashes
--only-binary=:all: -r service/combat_space/requirements.lock.txt -d service/combat_space/wheels.
This script checks hashes and unpacks package bytes; console entry points are unused.
"""
import argparse
import hashlib
import json
from pathlib import Path,PurePosixPath
import sys
import zipfile

ROOT=Path(__file__).resolve().parent


def main(argv=None):
    parser=argparse.ArgumentParser(description='Verify and reconstruct pinned local packages from wheels; never installs globally or downloads.')
    parser.add_argument('--target',choices=('.deps','.deps-rebuild'),default='.deps')
    parser.add_argument('--verify-only',action='store_true',help='Check wheel hashes without writing anything.')
    args=parser.parse_args(argv)
    if sys.version_info[:2]!=(3,13) or sys.platform!='win32':
        parser.error('This lock contains CPython 3.13 Windows x64 wheels; another platform needs a separately reviewed lock.')
    lock=json.loads((ROOT/'wheels.lock.json').read_text(encoding='utf-8'))
    files=[]
    for entry in lock['wheels']:
        path=ROOT/'wheels'/entry['file']
        if not path.is_file():parser.error(f"Missing wheel: {entry['file']}; run the documented hash-checked download first.")
        if hashlib.sha256(path.read_bytes()).hexdigest()!=entry['sha256']:parser.error('Wheel hash mismatch: '+entry['file'])
        files.append(path)
    if not args.verify_only:
        target=(ROOT/args.target).resolve()
        if target.parent!=ROOT:parser.error('Target must be a named dependency directory inside combat_space.')
        target.mkdir(exist_ok=True)
        for wheel in files:
            with zipfile.ZipFile(wheel) as archive:
                for entry in archive.infolist():
                    parts=PurePosixPath(entry.filename)
                    destination=(target/Path(*parts.parts)).resolve()
                    if parts.is_absolute() or '..' in parts.parts or not destination.is_relative_to(target):
                        parser.error('Unsafe wheel path')
                    if entry.is_dir():destination.mkdir(parents=True,exist_ok=True)
                    else:
                        destination.parent.mkdir(parents=True,exist_ok=True)
                        destination.write_bytes(archive.read(entry))
    print(json.dumps({'ok':True,'wheels_verified':len(files),'target':None if args.verify_only else str(target),'global_install':False}))
    return 0


if __name__=='__main__':raise SystemExit(main())
