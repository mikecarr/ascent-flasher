#!/usr/bin/env python3
"""Import photos from an SD card and convert Olympus/OM System ORF files to DNG.

A stopgap for LightCraft, which reads DNG but not compressed ORF sensor data.
Needs dnglab (macOS: brew install dnglab). The card is only ever read.

    orf-import.py                      find the card, import to ~/Pictures/ORF Import
    orf-import.py /Volumes/CARD        name the card (or any folder) yourself
    orf-import.py --dry-run            show what would happen

Result:
    <dest>/Originals/2026-12-25/PC250001.ORF    verified copies of the card's files
    <dest>/DNG/2026-12-25/PC250001.dng          open this folder in LightCraft

Safe to run again: files already copied or converted are skipped.
"""
import argparse
import filecmp
import hashlib
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path


def find_card():
    cards = [p.parent for p in sorted(Path("/Volumes").glob("*/DCIM")) if p.is_dir()]
    if len(cards) == 1:
        return cards[0]
    if not cards:
        sys.exit("No SD card found in /Volumes. Insert it, or pass its path.")
    names = "\n".join(f"  {c}" for c in cards)
    sys.exit(f"More than one card found, pass the one you want:\n{names}")


def card_files(source, raw_only):
    root = source / "DCIM" if (source / "DCIM").is_dir() else source
    for folder, dirs, names in os.walk(root, onerror=raise_error):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(names):
            path = Path(folder, name)
            if not name.startswith(".") and (is_orf(path) or not raw_only):
                yield path


def raise_error(err):
    raise err


def is_orf(path):
    return path.suffix.lower() == ".orf"


def same_file(a, b):
    sa, sb = a.stat(), b.stat()
    if sa.st_size != sb.st_size:
        return False
    # Copies keep the card's timestamp (FAT rounds to 2 s). If it differs,
    # compare contents: uncompressed ORFs can all have the same size.
    return abs(sa.st_mtime - sb.st_mtime) <= 2 or filecmp.cmp(a, b, shallow=False)


def pick_target(src, folder):
    """Return (path, already_copied); add _1, _2... if the name is taken by another photo."""
    n = 0
    while True:
        target = folder / (f"{src.stem}_{n}{src.suffix}" if n else src.name)
        if not target.exists():
            return target, False
        if same_file(src, target):
            return target, True
        n += 1


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.digest()


def copy_verified(src, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(f".{target.name}.part")
    try:
        shutil.copyfile(src, part)
        if sha256(src) != sha256(part):
            raise OSError("copy does not match the card")
        st = src.stat()
        os.utime(part, (st.st_atime, st.st_mtime))
        os.replace(part, target)
    finally:
        if part.exists():
            part.unlink()


def convert(dnglab, orf, dng, compression):
    dng.parent.mkdir(parents=True, exist_ok=True)
    part = dng.with_name(f".{dng.stem}.part.dng")
    cmd = [dnglab, "convert", "-f", "-c", compression,
           "--embed-raw", "false",  # the ORF is kept in Originals
           str(orf), str(part)]
    try:
        run = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             universal_newlines=True, errors="replace")
        if run.returncode or not part.exists() or not part.stat().st_size:
            raise RuntimeError(f"dnglab failed (exit {run.returncode}): {run.stdout.strip()}")
        os.replace(part, dng)
    finally:
        if part.exists():
            part.unlink()


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", nargs="?", type=Path, help="card or folder (default: find the card)")
    ap.add_argument("--dest", type=Path, default=Path.home() / "Pictures" / "ORF Import")
    ap.add_argument("--raw-only", action="store_true", help="ignore JPEGs, videos and other files")
    ap.add_argument("--uncompressed", action="store_true",
                    help="write uncompressed DNGs (bigger; try it if LightCraft can't open the default)")
    ap.add_argument("--dry-run", action="store_true", help="change nothing, only list the work")
    args = ap.parse_args()

    source = args.source or find_card()
    if not source.is_dir():
        sys.exit(f"Not a folder: {source}")
    dnglab = shutil.which("dnglab")
    if not dnglab and not args.dry_run:
        sys.exit("dnglab is not installed. Run: brew install dnglab")

    dest = args.dest.expanduser()
    compression = "uncompressed" if args.uncompressed else "lossless"
    copied = converted = skipped = 0
    failures = []
    files = list(card_files(source, args.raw_only))
    print(f"{len(files)} files on {source}")

    for i, src in enumerate(files, 1):
        try:
            day = datetime.fromtimestamp(src.stat().st_mtime).strftime("%Y-%m-%d")
            original, have_copy = pick_target(src, dest / "Originals" / day)
            dng = dest / "DNG" / day / f"{original.stem}.dng"
            need_dng = is_orf(src) and not dng.exists()
            if have_copy and not need_dng:
                skipped += 1
                continue
            steps = ([] if have_copy else ["copy"]) + (["convert"] if need_dng else [])
            print(f"[{i}/{len(files)}] {day}/{original.name}: {' + '.join(steps)}", flush=True)
            if args.dry_run:
                continue
            if not have_copy:
                copy_verified(src, original)
                copied += 1
            if need_dng:
                convert(dnglab, original, dng, compression)
                converted += 1
        except (OSError, RuntimeError) as err:
            failures.append(src)
            print(f"  FAILED {src}: {err}", file=sys.stderr)

    if args.dry_run:
        print("Dry run: nothing was changed.")
    else:
        print(f"Copied {copied}, converted {converted}, already done {skipped}, failed {len(failures)}.")
        print(f"Open in LightCraft: {dest / 'DNG'}")
    if failures:
        sys.exit("Do not erase the card yet. Failed:\n" + "\n".join(f"  {f}" for f in failures))


if __name__ == "__main__":
    main()
