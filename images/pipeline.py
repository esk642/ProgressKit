"""Three stages of a pipeline, one bar each."""
import io
import zlib
from pathlib import Path

import progresskit as pgk

text = Path(pgk.__file__).with_name("api.py").read_bytes()
source = io.BytesIO(text * (500_000_000 // len(text)))
size = len(source.getbuffer())
target = io.BytesIO()

names = ("read", "convert", "write")
with pgk.Progress(tasks=[pgk.TaskSpec(name, total=size, unit="B") for name in names],
                  rows=[pgk.BarRow(name) for name in names],
                  interval=0.1, log_events=False) as view:
    read, convert, write = (view.task(name) for name in names)
    while data := source.read(4_000_000):
        read.advance(len(data))
        packed = zlib.compress(data, 9)
        convert.advance(len(data))
        target.write(packed)
        write.advance(len(data))
    for task in (read, convert, write):
        task.complete()
