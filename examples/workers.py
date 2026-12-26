"""Two spawned workers; the parent owns the display and output files."""
import argparse
import hashlib
import multiprocessing as mp

from progresskit import Progress, SummaryRow, TaskRow, TaskSpec


def work(reporter, task_id):
    with reporter:
        task = reporter.task(task_id)
        with task.scope():
            for index in range(1000):
                hashlib.pbkdf2_hmac("sha256", str(index).encode(), b"example", 100)
                task.advance()
            task.complete()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output")
    args = parser.parse_args()
    context = mp.get_context("spawn")
    names = ("first", "second")
    with Progress(tasks=[TaskSpec(name, total=1000) for name in names],
                  rows=[SummaryRow(), *[TaskRow(name) for name in names]],
                  output=args.output) as view:
        children = []
        try:
            for name in names:
                reporter = view.sender(name, task_ids=[name])
                child = context.Process(target=work, args=(reporter, name))
                child.start()
                children.append(child)
            for child in children:
                child.join()
                if child.exitcode != 0:
                    raise RuntimeError(f"worker exited with status {child.exitcode}")
            view.flush()
        finally:
            for child in children:
                if child.is_alive():
                    child.terminate()
                    child.join()
                child.close()


if __name__ == "__main__":
    main()
