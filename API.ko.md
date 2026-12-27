# API 참조

[English](API.md) | **한국어**

```python
import progresskit as pgk
```

- [반복문 하나 보기](#반복문-하나-보기)
- [Progress](#progress)
- [Task](#task)
- [행](#행)
- [모양과 시간 추정](#모양과-시간-추정)
- [스냅샷](#스냅샷)
- [병렬 작업](#병렬-작업)
- [출력 파일과 이어 하기](#출력-파일과-이어-하기)
- [명령줄](#명령줄)
- [오류](#오류)

## 반복문 하나 보기

#### `track(iterable, *, label='', total=None, initial=0, unit='item', output=None, stream=None, backend='auto', style=None, estimation=None, interval=2.0)`

반복하는 동안 진행을 한 줄로 보여줍니다. 결과는 반복자이면서 `with`에도 쓸 수 있습니다.

```python
with pgk.track(files, label="변환", unit="file") as items:
    for path in items:
        convert(path)
```

![반복문 하나의 진행](images/convert.gif)

| 인자 | 뜻 |
|---|---|
| `iterable` | 아직 처리하지 않은 항목들입니다. |
| `label` | 줄 맨 앞에 적을 글입니다. |
| `total` | 전체 항목 수입니다. 생략하면 `initial + len(iterable)`이고, `len()`이 없으면 모르는 것으로 둡니다. generator를 미리 읽지 않습니다. |
| `initial` | 이번 실행 전에 끝난 항목 수입니다. 세기만 하고 건너뛰지 않으므로, 남은 항목만 넘깁니다. |
| `unit` | 항목 하나를 부르는 이름입니다. `"B"`는 크기로 보여줍니다. |
| `output`, `stream`, `backend`, `style`, `estimation`, `interval` | [`Progress`](#progress)와 같습니다. |

항목은 다음 항목을 요청할 때 셉니다. 반복 중에 `break`나 예외가 있을 수 있으면 `with`로 쓰세요. 일찍 나가면
중단으로, 예외가 나면 실패로 기록합니다.

## Progress

#### `Progress(*, tasks=None, rows=None, output=None, stream=None, backend='auto', mode='auto', style=None, estimation=None, interval=2.0, run_id=None, resume=False, log_events=True, log_format='standard', wrap_logs=True)`

실행 하나입니다. 작업, 화면, 파일을 맡습니다. `start()`나 `with` 전에는 아무것도 열지 않습니다.

```python
with pgk.Progress(tasks=[pgk.TaskSpec("load", total=10)]) as view:
    task = view.task("load")
    task.advance(10)
    task.complete()
```

| 인자 | 뜻 |
|---|---|
| `tasks` | [`TaskSpec`](#taskspec)의 목록입니다. 생략하면 `add_task()`로 더한 뒤 `seal_plan()`을 부릅니다. |
| `rows` | 보여줄 [행](#행)입니다. 기본은 `tasks`에 작업이 하나면 `TaskRow`, 그 밖에는 `SummaryRow`입니다. |
| `output` | [출력 파일](#출력-파일과-이어-하기)을 둘 폴더입니다. |
| `stream` | 화면을 그릴 곳입니다. 기본은 표준 오류입니다. `output`과 함께 주면 파일에 더해 여기에도 그립니다. |
| `backend` | `"terminal"`은 제자리에서 다시 그리고, `"plain"`은 제어 문자 없이 줄을 찍고, `"file"`은 `output`에 쓰고, `"null"`은 아무것도 보여주지 않습니다. `"auto"`는 `output`이 있으면 `"file"`, 터미널이면 `"terminal"`, 아니면 `"plain"`입니다. |
| `mode` | 한 줄은 `"line"`, 여러 줄은 `"panel"`입니다. `"auto"`는 행의 수로 정합니다. |
| `style` | [`Style`](#style)이나, 그 항목 일부를 담은 dict입니다. |
| `estimation` | [`Estimation`](#estimation)입니다. |
| `interval` | 평소에 다시 그리는 간격(초)입니다. `complete()` 같은 상태 변화는 바로 그립니다. |
| `run_id` | 실행의 이름입니다. 생략하면 만들어 줍니다. |
| `resume` | `output`에 저장된 실행을 이어서 합니다. |
| `log_events` | 시작, 구간, 완료 같은 작업의 사건을 저절로 기록합니다. |
| `log_format` | `"standard"`는 `log()` 메시지 앞에 시각과 수준을 붙입니다. `"compact"`는 INFO면 둘 다 빼고, 나머지는 수준만 남깁니다. |
| `wrap_logs` | 긴 메시지를 화면 폭에서 나눕니다. |

`with`를 벗어나면 실행을 닫습니다. 예외는 실패로 기록하고 다시 냅니다. 그때까지 실행 중인 작업은 완료가 아니라
중단이 됩니다.

### 작업과 화면

#### `Progress.task(task_id)`

이 ID의 [`Task`](#task)를 돌려줍니다.

#### `Progress.add_task(task_id, *, label=None, total=None, unit='item', current=0, total_kind='exact', producer=None)`

작업을 더하고 돌려줍니다. `tasks` 없이 만든 `Progress`에서 `seal_plan()` 전에만 쓸 수 있습니다.

#### `Progress.seal_plan()`

작업을 더 더하지 않겠다고 알립니다. 그전에는 전체 작업 수를 모르는 것으로 보여주고, 실행이 완료로 끝날 수 없습니다.

#### `Progress.set_text(row_id, **fields)`

[`TextRow`](#textrow)의 값을 바꿉니다. 넘기지 않은 값은 그대로입니다.

#### `Progress.refresh()`

지금 다시 그립니다.

#### `Progress.flush(timeout=5.0)`

자식 프로세스의 보고를 기다린 뒤 다시 그리고 파일에 씁니다.

#### `Progress.snapshot()`

[`ProgressSnapshot`](#스냅샷)을 돌려줍니다.

### 기록

#### `Progress.log(message, *, level='INFO', task_id=None)`

진행 행 위에 메시지를 찍습니다. `output`이 있으면 `run.log`에도 씁니다.

#### `Progress.logging_handler(*, level=logging.NOTSET)`

기록을 `log()`로 보내는 표준 `logging` 핸들러를 돌려줍니다. 원하는 logger에 직접 붙입니다. progresskit은 `print`를
가로채거나 루트 logger를 바꾸지 않습니다.

### 시작과 끝

#### `Progress.start()`

화면과 파일을 열고 자신을 돌려줍니다. `with`를 쓰면 저절로 부릅니다.

#### `Progress.close(timeout=5.0)`

실행을 닫고 작업들의 상태로 결과를 정합니다. 다시 불러도 아무 일도 하지 않습니다.

#### `Progress.finish(*, status=None, reason=None, timeout=5.0)`

상태를 정해서 닫습니다. `"completed"`, `"failed"`, `"interrupted"`, `"incomplete"` 중 하나입니다. 완료되지 않은 작업이
있는데 `"completed"`를 주면 오류입니다.

#### `Progress.fail(error)`

실행 전체의 실패를 traceback과 함께 기록합니다. `error`는 예외나 글자입니다.

#### `Progress.interrupt(*, reason='interrupted')`

실행 전체가 중단됐다고 기록합니다.

## Task

### TaskSpec

#### `TaskSpec(id, label=None, total=None, unit='item', total_kind='exact', producer=None)`

실행 전에 작업을 정의합니다.

| 항목 | 뜻 |
|---|---|
| `id` | 겹치지 않는 이름입니다. |
| `label` | 보여줄 글입니다. 기본은 `id`입니다. |
| `total` | 전체 작업량입니다. 모르면 `None`입니다. |
| `unit` | 한 단위를 부르는 이름입니다. `"B"`는 크기로 보여줍니다. |
| `total_kind` | `"exact"`는 전체를 채워야 끝납니다. `"limit"`는 전체가 최대치라서 `complete(reason="early_stop")`로 그 전에 끝낼 수 있습니다. |
| `producer` | 이 작업을 보고할 작업자나 명령입니다. [`create_shared()`](#따로-실행한-명령)에는 꼭 필요합니다. |

### 상태

작업은 `pending`, `running`, `completed`, `failed`, `interrupted`, `deferred` 중 하나입니다. 뒤의 넷은 끝난 상태이고
`restore()`로만 다시 시작합니다. 전체 작업량에 닿아도 저절로 완료되지 않습니다.

`Task`는 `Progress.task()`나 `Progress.add_task()`로 얻습니다. 여러 스레드에서 함께 써도 됩니다.

### 진행 알리기

#### `Task.start()`

실행 중으로 바꿉니다. 첫 `update()`, `advance()`, `phase()`도 같은 일을 합니다.

#### `Task.advance(amount=1, *, fields=..., metrics=...)`

지금까지 센 수에 더합니다.

#### `Task.update(*, current=..., total=..., fields=..., metrics=..., eta_seconds=...)`

값을 직접 정합니다. 생략한 것은 그대로 둡니다.

| 인자 | 뜻 |
|---|---|
| `current` | 새 값입니다. 줄어들거나 전체를 넘을 수 없습니다. |
| `total` | 모르던 전체 작업량을 정합니다. 이미 아는 값은 `phase()`나 `restore()`로만 바꿉니다. |
| `fields` | 함께 보여줄 값의 dict입니다. 글자, 숫자, 참/거짓, `None`을 담습니다. |
| `metrics` | loss 같은 숫자나 `None`의 dict입니다. |
| `eta_seconds` | 직접 계산한 남은 시간입니다. 다음 구간까지 저절로 계산한 값 대신 씁니다. |

#### `Task.phase(name, *, total=None, current=0, unit=None, total_kind='exact', fields=None)`

학습 다음의 저장처럼, 작업 안에서 새 구간을 시작합니다. 센 수, 속도, metrics를 처음부터 다시 잽니다. `unit=None`이면
단위를 그대로 둡니다.

#### `Task.track(iterable, *, total=None)`

반복하면서 작업을 진행시킵니다. [`track()`](#반복문-하나-보기)과 달리 끝나도 작업을 완료하지 않습니다. 뒤에 다른 일이
있을 수 있기 때문입니다.

#### `Task.scope()`

작업을 시작하고, 예외를 실패로(Ctrl+C는 중단으로) 기록하는 `with`입니다. 작업을 완료하지는 않습니다.

```python
with task.scope():
    task.phase("학습", total=len(batches), unit="batch")
    for batch in task.track(batches):
        train(batch)
    task.phase("저장")
    save_model()
    task.complete()
```

#### `Task.snapshot()`

[`TaskSnapshot`](#스냅샷)을 돌려줍니다.

### 작업 끝내기

#### `Task.complete(*, reason=None)`

작업을 완료합니다. 전체 작업량을 채우지 못했으면 오류입니다. `total_kind="limit"`이고 `reason="early_stop"`이면 괜찮습니다.

#### `Task.reuse(*, reason='saved_result')`

결과가 이미 있어서 완료로 합니다. 완료와 재사용에 모두 셉니다.

#### `Task.fail(error)`

실패로 끝냅니다. `error`는 예외나 글자입니다.

#### `Task.interrupt(*, reason='interrupted')`

중단으로 끝냅니다.

#### `Task.defer(*, reason)`

나중으로 미룹니다.

#### `Task.restore(*, current, phase=None, total=..., unit=..., total_kind=..., fields=..., status='running', reused=False)`

프로그램이 실제로 저장해 둔 위치에서 이어 합니다. 처음 보고하기 전이나 끝난 상태에서만 부를 수 있습니다. `total`,
`unit`, `total_kind`를 생략하면 `TaskSpec`의 값을 씁니다. `status`는 `"running"`이나 `"completed"`입니다.

### TaskHandle

위의 메서드를 가진 `typing.Protocol`입니다. `Task`와 자식 프로세스의 작업을 모두 받는 함수의 자료형으로 씁니다.

## 행

행은 `Progress`를 만들 때 정하고, 수와 순서는 바뀌지 않습니다.

#### `TaskRow(task_id, *, columns=None)`

작업 하나입니다. `columns`로 보여줄 것과 순서를 정합니다. `label`, `ordinal`, `phase`, `count`, `bar`, `percent`, `rate`,
`elapsed`, `eta`, `fields`, `metrics`, `status`가 있고, 기본은 `rate`와 `elapsed`를 뺀 전부입니다.

#### `BarRow(task_id, *, language='en')`

작업 하나를 tqdm 모양의 막대로 보여줍니다. `language`는 `"en"`이나 `"ko"`입니다. 크기는 1000 단위입니다.

```text
읽기:  60%|████████████        | 1.20G/2.00G [3초 지남, 2초 남음, 400MB/s]
```

![BarRow 세 줄](images/pipeline.gif)

#### `SummaryRow(*, columns=None)`

실행 전체의 작업 수입니다. `completed`, `active`, `failed`, `interrupted`, `deferred`, `reused`, `status`가 있습니다.

#### `ActiveRow(row_id, *, producer, columns=None)`

한 작업자가 지금 하는 작업입니다. 작업자마다 하나씩 둡니다. `columns`는 `TaskRow`와 같습니다.

### TextRow

#### `TextRow(row_id, *, template)`

`Progress.set_text()`의 값을 넣은 글입니다. 이름과 숫자 형식만 쓸 수 있습니다. 아직 없는 값은 `--`로 보여줍니다.

```python
row = pgk.TextRow("queue", template="대기 {chunks:d}개, {used:.1f} GB")
view.set_text("queue", chunks=3, used=1.5)
```

행이 폭보다 길면 덜 중요한 것부터 빼고 `…`를 보여줍니다. 뺀 값도 스냅샷에는 남습니다.

## 모양과 시간 추정

### Style

#### `Style(width=80, bar_width=16, color=False, number_precision=1)`

모양만 정합니다. `width`는 터미널의 칸 수이고 20 이상입니다.

#### `Style.from_file(path)`

JSON 파일에서 `Style`을 읽습니다. 설정 파일을 저절로 찾지는 않습니다.

#### `progresskit.style.context(mapping)`

`with` 안에서 기본 모양을 바꿉니다.

```python
from progresskit.style import context

with context({"width": 100}):
    with pgk.Progress(tasks=[pgk.TaskSpec("load")]) as view:
        view.task("load").complete()
```

### Estimation

#### `Estimation(rate_window=60.0, max_samples=256, stale_after=60.0)`

속도와 남은 시간을 계산하는 방법입니다.

| 항목 | 뜻 |
|---|---|
| `rate_window` | 속도를 잴 때 보는 최근의 시간(초)입니다. |
| `max_samples` | 작업마다 기억하는 표본의 최대 수입니다. 3 이상입니다. |
| `stale_after` | 이 시간(초) 동안 진행이 없으면 구간 전체의 평균을 대신 씁니다. |

알 수 있는 것이 모자라면 남은 시간을 `--`로 보여줍니다.

## 스냅샷

`Progress.snapshot()`은 `ProgressSnapshot`을, `Task.snapshot()`은 `TaskSnapshot`을 돌려줍니다. 둘 다 읽기만 하는 사본입니다.
속성이나 키로 읽고, `to_dict()`는 평범한 dict를 돌려줍니다. 여기 없는 키는 내부에서 쓰는 것입니다.

```python
snap = view.snapshot()
snap.summary.completed
snap.tasks["load"].current
```

| `ProgressSnapshot` | 뜻 |
|---|---|
| `run` | `status`, `closed`, `successful`, `reason`, `error`, `attempt` |
| `summary` | 상태마다의 작업 수와 `total`, `registered`, `reused`, `all_settled`, `successful` |
| `tasks` | 작업 ID마다의 `TaskSnapshot` |
| `producers`, `text` | 작업자마다의 상태와 글 행의 값 |
| `run_id`, `revision`, `updated_at`, `plan_sealed`, `interval`, `schema` | 실행의 정보 |

| `TaskSnapshot` | 뜻 |
|---|---|
| `id`, `label`, `ordinal`, `producer`, `owner` | 어떤 작업이고 누가 보고하는지 |
| `status`, `reason`, `error`, `reused`, `attempt` | 상태 |
| `phase`, `current`, `total`, `total_kind`, `unit` | 지금 구간의 진행 |
| `fields`, `metrics` | 함께 보여주는 값 |
| `rate`, `eta_seconds`, `eta_source` | 초당 처리량과 남은 시간(초). 모르면 `None` |
| `elapsed_seconds`, `phase_elapsed_seconds` | 실행한 시간 |
| `started_at`, `last_progress_at` | UTC 시각 |

## 병렬 작업

### 자식 프로세스

#### `Progress.sender(producer_id, *, task_ids=None)`

자식 프로세스에 넘길 `Reporter`를 돌려줍니다. `Progress`를 시작한 뒤에 부릅니다. `task_ids`로 자식이 보고할 수 있는 작업을
정합니다. 생략하면 이 작업자에게 맡겼거나 아무에게도 맡기지 않은 작업입니다.

```python
def work(reporter):
    with reporter:
        task = reporter.task("first")
        with task.scope():
            for _ in range(100):
                task.advance()
            task.complete()

# 부모의 "with pgk.Progress(...) as view:" 안에서
child = multiprocessing.get_context("spawn").Process(
    target=work, args=(view.sender("first", task_ids=["first"]),))
```

![자식 프로세스 셋을 한 화면에](images/workers.gif)

| `Reporter`의 메서드 | 뜻 |
|---|---|
| `task(task_id)` | [`Task`](#task)와 같은 메서드를 가진 작업 |
| `flush(timeout=5.0)` | 부모가 보고를 반영하고 그릴 때까지 기다립니다 |
| `close()` | 보고를 끝냅니다. 실행 중이던 작업은 중단이 됩니다. `with`를 쓰면 저절로 부릅니다. |

프로세스마다 `Reporter`를 따로 줍니다. 화면과 파일은 부모만 다룹니다.

### 따로 실행한 명령

POSIX 파일 잠금을 쓰므로, 한 컴퓨터의 로컬 파일 시스템이 필요합니다.

#### `Progress.create_shared(output, *, tasks, rows=None, run_id, style=None, estimation=None, interval=2.0, log_events=True, log_format='standard', wrap_logs=True)`

명령들을 시작하기 전에 계획을 한 번 적어 둡니다. 모든 `TaskSpec`에 `producer`가 있어야 합니다.

#### `Progress.join(output, *, producer, run_id, resume=False)`

계획에 있는 작업자 하나의 `Progress`를 돌려줍니다. 모든 작업자가 끝나면 실행이 닫힙니다.

```python
pgk.Progress.create_shared("outputs/run", run_id="compare", tasks=[
    pgk.TaskSpec("cpu", total=1000, producer="cpu"),
    pgk.TaskSpec("gpu", total=1000, producer="gpu"),
])

# 각 명령에서
with pgk.Progress.join("outputs/run", producer="cpu", run_id="compare") as view:
    ...
```

## 출력 파일과 이어 하기

`output`을 주면 다음 파일을 씁니다.

| 파일 | 내용 |
|---|---|
| `plan.json` | 작업, 행, 화면 설정 |
| `live_status.json` | 마지막 상태. `ProgressSnapshot`과 같은 모양 |
| `progress.log` | 화면 그대로. `tail -F`로 볼 수 있음 |
| `run.log` | 메시지, 사건, traceback |
| `.progress.lock` | 잠금 파일 |

새 실행은 이전 실행의 파일을 덮어쓰지 않습니다. 이어 하려면 `resume=True`와 함께 같은 작업과 행을 넘기거나 생략합니다.
끝나지 않은 작업은 `restore()`나 `reuse()`를 기다립니다.

```python
with pgk.Progress(tasks=plan, output="outputs/run", resume=True) as view:
    task = view.task("rows")
    task.restore(current=saved_rows)   # 직접 저장해 둔 위치
```

화면의 숫자는 체크포인트가 아닙니다. 화면보다 작더라도 프로그램이 저장한 위치로 되돌립니다.

## 명령줄

| 명령 | 뜻 |
|---|---|
| `progresskit watch PATH [--interval SECONDS] [--width CELLS] [--stay]` | 실행이 닫힐 때까지 지켜봅니다. `--stay`면 그 뒤에도 계속 봅니다. 간격의 기본은 0.5초입니다. |
| `progresskit status PATH [--json]` | 지금 상태를 한 번 보여줍니다 |
| `progresskit --version` | 버전을 보여줍니다 |

`PATH`는 `output` 폴더입니다. 두 명령은 읽기만 하므로 꺼도 실행에 영향이 없습니다. 종료 코드는 평소 0, Ctrl+C는 130,
실행을 읽을 수 없으면 2입니다. `python -m progresskit`으로도 쓸 수 있습니다.

## 오류

모든 오류는 `ProgressError`를 물려받습니다.

| 오류 | 언제 |
|---|---|
| `InvalidProgressError` | 값이 잘못됐거나 허용되지 않는 상태 변화. `ValueError`이기도 합니다. |
| `PlanMismatchError` | 작업, 행, 실행 이름이 저장된 실행과 다름 |
| `OwnershipError` | 작업이나 작업자가 다른 쪽의 것이거나 아직 실행 중 |
| `ClosedProgressError` | `Progress`나 `Reporter`가 이미 닫힘 |
| `ProgressIOError` | 화면이나 파일에 쓰지 못함. `OSError`이기도 합니다. |
| `ProgressUnavailableError` | 자식 프로세스가 부모와 연결되지 않음 |
