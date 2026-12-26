"""Read, uppercase and durably write UTF-8 batches with three progress rows."""
import argparse
import os
from pathlib import Path

from progresskit import Progress, TaskRow, TaskSpec


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--progress", required=True, type=Path)
    args = parser.parse_args()
    source_size = args.input.stat().st_size
    with Progress(tasks=[TaskSpec(name, total=source_size, unit="B")
                         for name in ("read", "convert", "commit")],
                  rows=[TaskRow(name) for name in ("read", "convert", "commit")],
                  output=args.progress) as view:
        read, convert, commit = [view.task(name) for name in ("read", "convert", "commit")]
        # Each row counts source bytes at a different processing boundary.
        with args.input.open("rb") as source, args.output.open("xb") as dest:
            # Whole lines retain UTF-8 boundaries; commit batches, not each line.
            while lines := source.readlines(64 * 1024):
                raw = b"".join(lines)
                read.advance(len(raw))
                upper = raw.decode("utf-8").upper().encode("utf-8")
                convert.advance(len(raw))
                dest.write(upper)
                dest.flush()
                os.fsync(dest.fileno())
                commit.advance(len(raw))
        for task in (read, convert, commit):
            task.complete()


if __name__ == "__main__":
    main()
