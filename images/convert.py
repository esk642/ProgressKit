"""One line of progress for a loop."""
import lzma
from pathlib import Path

import progresskit as pgk

files = sorted(Path(pgk.__file__).parent.glob("*.py")) * 60


def convert(path):
    lzma.compress(path.read_bytes(), preset=9)


with pgk.track(files, label="convert", unit="file", interval=0.1) as items:
    for path in items:
        convert(path)
