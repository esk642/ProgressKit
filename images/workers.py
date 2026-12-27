"""Three child processes reporting to one display."""
import hashlib
import multiprocessing as mp

import progresskit as pgk

ROUNDS = {"small": 60_000, "medium": 90_000, "large": 140_000}


def work(reporter, name):
    with reporter:
        task = reporter.task(name)
        with task.scope():
            for _ in range(200):
                hashlib.pbkdf2_hmac("sha256", b"password", b"salt", ROUNDS[name])
                task.advance()
            task.complete()


if __name__ == "__main__":
    context = mp.get_context("spawn")
    with pgk.Progress(tasks=[pgk.TaskSpec(name, total=200) for name in ROUNDS],
                      rows=[pgk.SummaryRow(), *(pgk.TaskRow(name) for name in ROUNDS)],
                      interval=0.1, log_events=False) as view:
        children = [context.Process(target=work, args=(view.sender(name, task_ids=[name]), name))
                    for name in ROUNDS]
        for child in children:
            child.start()
        for child in children:
            child.join()
        view.flush()
