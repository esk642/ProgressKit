# progresskit

**English** | [한국어](https://github.com/esk642/ProgressKit/blob/main/README.ko.md)

[![PyPI](https://img.shields.io/pypi/v/progresskit.svg)](https://pypi.org/project/progresskit/)
[![Python](https://img.shields.io/pypi/pyversions/progresskit.svg)](https://pypi.org/project/progresskit/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](https://github.com/esk642/ProgressKit/blob/main/LICENSE)

progresskit (PGK) is a Python library that shows the progress of loops, multi-stage pipelines and
parallel workers, in a terminal or in files.

```python
import progresskit as pgk

with pgk.track(files, label="convert", unit="file") as items:
    for path in items:
        convert(path)
```

![One line of progress for a loop](https://raw.githubusercontent.com/esk642/ProgressKit/main/images/convert.gif)

## Features

- One-line progress for any iterable. Generators of unknown length are not read ahead.
- Several rows for pipelines, with a separate counter for each stage.
- Tasks that change phase, for example training, evaluation and saving.
- Reports from child processes, or from commands started separately, on one display.
- Progress written to files, and `progresskit watch` / `progresskit status` to read them.
- Failed, interrupted, deferred and reused tasks are kept apart from completed ones.

## Installation

```bash
pip install progresskit
```

Requires Python 3.10 or newer. The only dependency is `wcwidth`. It is developed on Linux and
WSL; native Windows and macOS have not been tested. Sharing one display between separately
started commands uses POSIX file locks.

## Usage

`pgk` is the suggested short name for the module.

### Stages of a pipeline

```python
rows = [pgk.BarRow(name) for name in ("read", "convert", "write")]
with pgk.Progress(tasks=[pgk.TaskSpec(row.task_id, total=size, unit="B") for row in rows],
                 rows=rows) as view:
    view.task("read").update(current=read_bytes)
    view.task("convert").update(current=converted_bytes)
    view.task("write").update(current=written_bytes)
    # call view.task(name).complete() where each stage really ends
```

![Three stages of a pipeline](https://raw.githubusercontent.com/esk642/ProgressKit/main/images/pipeline.gif)

`BarRow(name, language="ko")` writes the times in Korean.

### A task with phases

```python
with pgk.Progress(tasks=[pgk.TaskSpec("model")], output="outputs/run") as view:
    task = view.task("model")
    with task.scope():
        task.phase("train", total=len(batches), unit="batch")
        for batch in task.track(batches):
            train(batch)
        task.phase("save")
        save_model()
        task.complete()
```

Reaching the total does not complete a task. Call `complete()` after the work is really done.

### Watching from another terminal

```bash
progresskit watch outputs/run
```

```bash
progresskit status outputs/run --json
```

## Examples and documentation

- [examples/](https://github.com/esk642/ProgressKit/tree/main/examples/): a single loop, a three-stage pipeline, spawned workers, separate
  commands, resuming from a checkpoint
- [API reference](https://github.com/esk642/ProgressKit/blob/main/API.md): every public class, method and command

## Development

```bash
pip install -e ".[dev]"
python -m pytest
```

The GIFs are recordings of the demos in [images/](https://github.com/esk642/ProgressKit/tree/main/images/). If you change the display,
record them again with your version. This writes `images/pipeline.gif`:

```bash
pip install -e . pyte pillow
python images/record.py images/pipeline.py
```

## License

[Apache-2.0](https://github.com/esk642/ProgressKit/blob/main/LICENSE). See [NOTICE](https://github.com/esk642/ProgressKit/blob/main/NOTICE).
