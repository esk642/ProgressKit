# API reference

**English** | [한국어](API.ko.md)

```python
import progresskit as pgk
```

- [Tracking a loop](#tracking-a-loop)
- [Progress](#progress)
- [Task](#task)
- [Rows](#rows)
- [Style and estimation](#style-and-estimation)
- [Snapshots](#snapshots)
- [Parallel work](#parallel-work)
- [Output files and resuming](#output-files-and-resuming)
- [Command line](#command-line)
- [Errors](#errors)

## Tracking a loop

#### `track(iterable, *, label='', total=None, initial=0, unit='item', output=None, stream=None, backend='auto', style=None, estimation=None, interval=2.0)`

Shows one line of progress while you iterate. The result is an iterator and a context manager.

```python
with pgk.track(files, label="convert", unit="file") as items:
    for path in items:
        convert(path)
```

![One line of progress for a loop](images/convert.gif)

| Parameter | Meaning |
|---|---|
| `iterable` | The items still to be processed. |
| `label` | Text at the start of the line. |
| `total` | Number of all items. If omitted, `initial + len(iterable)`; unknown if there is no `len()`. A generator is never read ahead. |
| `initial` | Items finished before this run. They are counted, not skipped, so pass only the remaining items. |
| `unit` | Name of one item. `"B"` is shown as a size. |
| `output`, `stream`, `backend`, `style`, `estimation`, `interval` | Same as in [`Progress`](#progress). |

An item is counted when the next one is requested. Use the `with` form if the loop may `break` or
raise: leaving early is recorded as interrupted, and an exception as failed.

## Progress

#### `Progress(*, tasks=None, rows=None, output=None, stream=None, backend='auto', mode='auto', style=None, estimation=None, interval=2.0, run_id=None, resume=False, log_events=True, log_format='standard', wrap_logs=True)`

One run: its tasks, its display and its files. Nothing is opened until `start()` or `with`.

```python
with pgk.Progress(tasks=[pgk.TaskSpec("load", total=10)]) as view:
    task = view.task("load")
    task.advance(10)
    task.complete()
```

| Parameter | Meaning |
|---|---|
| `tasks` | List of [`TaskSpec`](#taskspec). If omitted, add tasks with `add_task()` and then call `seal_plan()`. |
| `rows` | [Rows](#rows) to show. Default: a `TaskRow` when `tasks` has exactly one task, otherwise a `SummaryRow`. |
| `output` | Directory for the [output files](#output-files-and-resuming). |
| `stream` | Where to draw. Default: standard error. With `output`, it is drawn to in addition to the files. |
| `backend` | `"terminal"` redraws in place, `"plain"` prints lines without control codes, `"file"` writes to `output`, `"null"` shows nothing. `"auto"` picks `"file"` when `output` is given, `"terminal"` on a terminal, otherwise `"plain"`. |
| `mode` | `"line"` for one row, `"panel"` for several. `"auto"` decides from the number of rows. |
| `style` | A [`Style`](#style), or a dict with some of its fields. |
| `estimation` | An [`Estimation`](#estimation). |
| `interval` | Seconds between ordinary redraws. State changes such as `complete()` are drawn at once. |
| `run_id` | Name of the run. Generated if omitted. |
| `resume` | Continue the run stored in `output`. |
| `log_events` | Log task events such as start, phase and complete automatically. |
| `log_format` | `"standard"` puts the time and level before `log()` messages. `"compact"` omits both for INFO, and keeps the level for the others. |
| `wrap_logs` | Break long log messages at the display width. |

Leaving the `with` block closes the run. An exception is recorded as a failure and raised again.
Tasks still running at that point become interrupted, not completed.

### Tasks and display

#### `Progress.task(task_id)`

Returns the [`Task`](#task) with this ID.

#### `Progress.add_task(task_id, *, label=None, total=None, unit='item', current=0, total_kind='exact', producer=None)`

Adds a task and returns it. Only for a `Progress` created without `tasks`, before `seal_plan()`.

#### `Progress.seal_plan()`

Declares that no more tasks will be added. Until then the number of tasks is shown as unknown, and the
run cannot finish as completed.

#### `Progress.set_text(row_id, **fields)`

Sets values of a [`TextRow`](#textrow). Fields you do not pass keep their value.

#### `Progress.refresh()`

Redraws now.

#### `Progress.flush(timeout=5.0)`

Waits for reports from child processes, then redraws and writes the files.

#### `Progress.snapshot()`

Returns a [`ProgressSnapshot`](#snapshots).

### Logging

#### `Progress.log(message, *, level='INFO', task_id=None)`

Prints a message above the progress rows. With `output`, it is also written to `run.log`.

#### `Progress.logging_handler(*, level=logging.NOTSET)`

Returns a standard `logging` handler that sends records to `log()`. Add it to a logger yourself.
progresskit does not capture `print` or change the root logger.

### Starting and ending

#### `Progress.start()`

Opens the display and files, and returns the same object. `with` calls it for you.

#### `Progress.close(timeout=5.0)`

Closes the run and decides its result from its tasks. Calling it again does nothing.

#### `Progress.finish(*, status=None, reason=None, timeout=5.0)`

Closes the run with a given status: `"completed"`, `"failed"`, `"interrupted"` or `"incomplete"`.
`"completed"` raises an error unless every task is completed.

#### `Progress.fail(error)`

Records a failure of the whole run, with its traceback. `error` is an exception or a string.

#### `Progress.interrupt(*, reason='interrupted')`

Records that the whole run was interrupted.

## Task

### TaskSpec

#### `TaskSpec(id, label=None, total=None, unit='item', total_kind='exact', producer=None)`

Defines a task before the run starts.

| Field | Meaning |
|---|---|
| `id` | Unique name. |
| `label` | Text to show. Default: `id`. |
| `total` | Amount of work, or `None` if unknown. |
| `unit` | Name of one unit. `"B"` is shown as a size. |
| `total_kind` | `"exact"`: the total must be reached. `"limit"`: the total is a maximum, and `complete(reason="early_stop")` may end below it. |
| `producer` | Which worker or command reports this task. Required for [`create_shared()`](#separately-started-commands). |

### States

A task is `pending`, `running`, `completed`, `failed`, `interrupted` or `deferred`. The last four are
final; only `restore()` starts the task again. Reaching the total does not complete a task.

Get a `Task` from `Progress.task()` or `Progress.add_task()`. It can be used from several threads.

### Reporting progress

#### `Task.start()`

Marks the task as running. The first `update()`, `advance()` or `phase()` does this too.

#### `Task.advance(amount=1, *, fields=..., metrics=...)`

Adds to the current count.

#### `Task.update(*, current=..., total=..., fields=..., metrics=..., eta_seconds=...)`

Sets values directly. Anything omitted stays as it is.

| Parameter | Meaning |
|---|---|
| `current` | The new count. It cannot decrease or exceed the total. |
| `total` | Sets a total that was unknown. A known total can only change through `phase()` or `restore()`. |
| `fields` | Dict of extra values to show: strings, numbers, booleans or `None`. |
| `metrics` | Dict of numbers or `None`, such as a loss. |
| `eta_seconds` | Your own estimate of the remaining time, used instead of the calculated one until the next phase. |

#### `Task.phase(name, *, total=None, current=0, unit=None, total_kind='exact', fields=None)`

Starts a new stage inside the task, such as training and then saving. The count, speed and metrics start
again. `unit=None` keeps the current unit.

#### `Task.track(iterable, *, total=None)`

Iterates and advances the task. Unlike [`track()`](#tracking-a-loop), it does not complete the task at
the end, because other work may follow.

#### `Task.scope()`

A context manager that starts the task and records an exception as failed, or as interrupted for
Ctrl+C. It does not complete the task.

```python
with task.scope():
    task.phase("train", total=len(batches), unit="batch")
    for batch in task.track(batches):
        train(batch)
    task.phase("save")
    save_model()
    task.complete()
```

#### `Task.snapshot()`

Returns a [`TaskSnapshot`](#snapshots).

### Ending a task

#### `Task.complete(*, reason=None)`

Completes the task. Raises an error if the count is below the total, except for `total_kind="limit"` with
`reason="early_stop"`.

#### `Task.reuse(*, reason='saved_result')`

Completes the task because its result already existed. It is counted as completed and as reused.

#### `Task.fail(error)`

Marks the task as failed. `error` is an exception or a string.

#### `Task.interrupt(*, reason='interrupted')`

Marks the task as interrupted.

#### `Task.defer(*, reason)`

Marks the task as put off until later.

#### `Task.restore(*, current, phase=None, total=..., unit=..., total_kind=..., fields=..., status='running', reused=False)`

Continues from a position your program really saved. Allowed before the first report, or after a final
state. `total`, `unit` and `total_kind` default to the `TaskSpec`. `status` is `"running"` or
`"completed"`.

### TaskHandle

`TaskHandle` is a `typing.Protocol` with the methods above. Use it as the type of a function that accepts
both a `Task` and the task of a child process.

## Rows

Rows are chosen when the `Progress` is created, and their number and order stay fixed.

#### `TaskRow(task_id, *, columns=None)`

One task. `columns` selects and orders the parts: `label`, `ordinal`, `phase`, `count`, `bar`, `percent`,
`rate`, `elapsed`, `eta`, `fields`, `metrics`, `status`. All but `rate` and `elapsed` are shown by default.

#### `BarRow(task_id, *, language='en')`

One task as a bar shaped like tqdm's. `language` is `"en"` or `"ko"`. Sizes use steps of 1000.

![Three BarRow lines](images/pipeline.gif)

#### `SummaryRow(*, columns=None)`

Counts of tasks in the whole run: `completed`, `active`, `failed`, `interrupted`, `deferred`, `reused`,
`status`.

#### `ActiveRow(row_id, *, producer, columns=None)`

The task that one producer is working on now. Use one per worker. Columns are the same as in `TaskRow`.

### TextRow

#### `TextRow(row_id, *, template)`

Free text with values from `Progress.set_text()`. The template accepts names and number formats only.
A value that is not set is shown as `--`.

```python
row = pgk.TextRow("queue", template="waiting {chunks:d}, {used:.1f} GB")
view.set_text("queue", chunks=3, used=1.5)
```

When a row is too wide, less important parts are left out and `…` is shown. The snapshot keeps all of them.

## Style and estimation

### Style

#### `Style(width=80, bar_width=16, color=False, number_precision=1)`

Appearance only. `width` is in terminal cells, at least 20.

#### `Style.from_file(path)`

Reads a `Style` from a JSON file. No file is looked for automatically.

#### `progresskit.style.context(mapping)`

Changes the default style inside a `with` block.

```python
from progresskit.style import context

with context({"width": 100}):
    with pgk.Progress(tasks=[pgk.TaskSpec("load")]) as view:
        view.task("load").complete()
```

### Estimation

#### `Estimation(rate_window=60.0, max_samples=256, stale_after=60.0)`

How speed and remaining time are calculated.

| Field | Meaning |
|---|---|
| `rate_window` | Seconds of recent progress used for the speed. |
| `max_samples` | Most samples kept for each task, at least 3. |
| `stale_after` | After this many seconds without progress, the average of the whole phase is used instead. |

The remaining time is shown as `--` when there is not enough information.

## Snapshots

`Progress.snapshot()` returns a `ProgressSnapshot` and `Task.snapshot()` a `TaskSnapshot`. Both are read-only
copies. Values are read as attributes or keys, and `to_dict()` returns a plain dict. Keys not listed here are
internal.

```python
snap = view.snapshot()
snap.summary.completed
snap.tasks["load"].current
```

| `ProgressSnapshot` | Meaning |
|---|---|
| `run` | `status`, `closed`, `successful`, `reason`, `error`, `attempt` |
| `summary` | Number of tasks in each state, with `total`, `registered`, `reused`, `all_settled`, `successful` |
| `tasks` | `TaskSnapshot` values by task ID |
| `producers`, `text` | State of each producer, and the values of text rows |
| `run_id`, `revision`, `updated_at`, `plan_sealed`, `interval`, `schema` | Information about the run |

| `TaskSnapshot` | Meaning |
|---|---|
| `id`, `label`, `ordinal`, `producer`, `owner` | Which task it is and who reports it |
| `status`, `reason`, `error`, `reused`, `attempt` | State |
| `phase`, `current`, `total`, `total_kind`, `unit` | Progress in the current phase |
| `fields`, `metrics` | Extra values |
| `rate`, `eta_seconds`, `eta_source` | Units per second and remaining seconds, or `None` |
| `elapsed_seconds`, `phase_elapsed_seconds` | Running time |
| `started_at`, `last_progress_at` | UTC times |

## Parallel work

### Child processes

#### `Progress.sender(producer_id, *, task_ids=None)`

Returns a `Reporter` to pass to a child process. Call it after the `Progress` has started. `task_ids` limits
which tasks the child may report; if omitted, the tasks assigned to this producer or to no one.

```python
def work(reporter):
    with reporter:
        task = reporter.task("first")
        with task.scope():
            for _ in range(100):
                task.advance()
            task.complete()

# in the parent, inside "with pgk.Progress(...) as view:"
child = multiprocessing.get_context("spawn").Process(
    target=work, args=(view.sender("first", task_ids=["first"]),))
```

![Three child processes on one display](images/workers.gif)

| `Reporter` method | Meaning |
|---|---|
| `task(task_id)` | A task with the same methods as [`Task`](#task) |
| `flush(timeout=5.0)` | Waits until the parent has applied and drawn the reports |
| `close()` | Ends reporting. Tasks still running become interrupted. `with` calls it for you. |

Give each process its own `Reporter`. Only the parent draws and writes files.

### Separately started commands

These use POSIX file locks and need a local file system on one machine.

#### `Progress.create_shared(output, *, tasks, rows=None, run_id, style=None, estimation=None, interval=2.0, log_events=True, log_format='standard', wrap_logs=True)`

Writes the plan once, before the commands start. Every `TaskSpec` needs a `producer`.

#### `Progress.join(output, *, producer, run_id, resume=False)`

Returns a `Progress` for one of the producers in the plan. The run closes when every producer has finished.

```python
pgk.Progress.create_shared("outputs/run", run_id="compare", tasks=[
    pgk.TaskSpec("cpu", total=1000, producer="cpu"),
    pgk.TaskSpec("gpu", total=1000, producer="gpu"),
])

# in each command
with pgk.Progress.join("outputs/run", producer="cpu", run_id="compare") as view:
    ...
```

## Output files and resuming

With `output`, these files are written:

| File | Contents |
|---|---|
| `plan.json` | Tasks, rows and display settings |
| `live_status.json` | Latest state, in the form of `ProgressSnapshot` |
| `progress.log` | The display itself, for `tail -F` |
| `run.log` | Messages, events and tracebacks |
| `.progress.lock` | Lock file |

A new run does not overwrite the files of an earlier one. To continue it, pass `resume=True` with the same
tasks and rows, or omit them. Unfinished tasks wait for `restore()` or `reuse()`.

```python
with pgk.Progress(tasks=plan, output="outputs/run", resume=True) as view:
    task = view.task("rows")
    task.restore(current=saved_rows)   # from your own checkpoint
```

The displayed count is not a checkpoint. Restore the position your program saved, even if it is lower.

## Command line

| Command | Meaning |
|---|---|
| `progresskit watch PATH [--interval SECONDS] [--width CELLS] [--stay]` | Follows a run until it closes. `--stay` keeps watching after that. Default interval: 0.5 seconds. |
| `progresskit status PATH [--json]` | Shows the current state once |
| `progresskit --version` | Shows the version |

`PATH` is the `output` directory. Both commands only read, so stopping them does not affect the run. The exit
code is 0 normally, 130 after Ctrl+C and 2 when the run cannot be read. `python -m progresskit` works too.

## Errors

All errors inherit from `ProgressError`.

| Error | When |
|---|---|
| `InvalidProgressError` | A wrong value or a state change that is not allowed. Also a `ValueError`. |
| `PlanMismatchError` | The tasks, rows or run ID differ from the stored run |
| `OwnershipError` | The task or producer belongs to someone else, or is still running |
| `ClosedProgressError` | The `Progress` or `Reporter` is already closed |
| `ProgressIOError` | The display or files could not be written. Also an `OSError`. |
| `ProgressUnavailableError` | A child process cannot reach its parent |
