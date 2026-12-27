# progresskit

[English](README.md) | **한국어**

[![PyPI](https://img.shields.io/pypi/v/progresskit.svg)](https://pypi.org/project/progresskit/)
[![Python](https://img.shields.io/pypi/pyversions/progresskit.svg)](https://pypi.org/project/progresskit/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

progresskit(PGK)은 반복문, 여러 단계의 파이프라인, 병렬 작업의 진행 상태를 터미널이나 파일에 보여주는 파이썬 라이브러리입니다.

```python
import progresskit as pgk

with pgk.track(files, label="convert", unit="file") as items:
    for path in items:
        convert(path)
```

![반복문 하나의 진행](images/convert.gif)

## 기능

- 어떤 반복이든 한 줄로 진행을 보여줍니다. 길이를 모르는 generator를 미리 읽지 않습니다.
- 파이프라인은 여러 줄로 보여주고, 단계마다 따로 셉니다.
- 학습, 평가, 저장처럼 구간이 바뀌는 작업을 다룹니다.
- 자식 프로세스나 따로 실행한 명령의 진행을 한 화면에 모읍니다.
- 진행을 파일로 남기고 `progresskit watch`, `progresskit status`로 읽습니다.
- 실패, 중단, 보류, 재사용을 완료와 구분합니다.

## 설치

```bash
pip install progresskit
```

Python 3.10 이상이 필요하고 의존성은 `wcwidth` 하나입니다. Linux와 WSL에서 개발했으며 Windows와 macOS에서는
확인하지 않았습니다. 따로 실행한 명령이 화면을 함께 쓰는 기능은 POSIX 파일 잠금을 씁니다.

## 사용법

모듈의 약칭은 `pgk`를 씁니다.

### 파이프라인의 단계

```python
rows = [pgk.BarRow(name) for name in ("read", "convert", "write")]
with pgk.Progress(tasks=[pgk.TaskSpec(row.task_id, total=size, unit="B") for row in rows],
                 rows=rows) as view:
    view.task("read").update(current=read_bytes)
    view.task("convert").update(current=converted_bytes)
    view.task("write").update(current=written_bytes)
    # 각 단계가 실제로 끝나는 곳에서 view.task(name).complete()를 부릅니다
```

![파이프라인의 세 단계](images/pipeline.gif)

`BarRow(name, language="ko")`는 시간을 한국어로 적습니다.

### 구간이 바뀌는 작업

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

총량에 닿아도 작업이 저절로 완료되지는 않습니다. 일이 실제로 끝난 뒤 `complete()`를 부릅니다.

### 다른 터미널에서 보기

```bash
progresskit watch outputs/run
```

```bash
progresskit status outputs/run --json
```

## 예제와 문서

- [examples/](examples/): 반복문 하나, 세 단계 파이프라인, 자식 프로세스, 따로 실행한 명령, 체크포인트에서 재개
- [API 참조](API.ko.md): 공개된 클래스, 메서드, 명령 전부

## 개발

```bash
pip install -e ".[dev]"
python -m pytest
```

문서의 GIF는 [images/](images/)의 예제를 실행해 기록한 것입니다. 화면을 고쳤으면 고친 버전으로 다시 만들 수 있습니다. 아래는
`images/pipeline.gif`를 만듭니다.

```bash
pip install -e . pyte pillow
python images/record.py images/pipeline.py
```

## 라이선스

[Apache-2.0](LICENSE). [NOTICE](NOTICE)를 함께 보세요.
