"""Two independent commands share one display: prepare, then lane cpu/gpu."""
import argparse
import hashlib

from progresskit import ActiveRow, Progress, SummaryRow, TaskSpec


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output")
    parser.add_argument("mode", choices=("prepare", "cpu", "gpu"))
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    run_id = "parallel-example"
    if args.mode == "prepare":
        Progress.create_shared(args.output, run_id=run_id,
            tasks=[TaskSpec(lane, total=1000, producer=lane) for lane in ("cpu", "gpu")],
            rows=[SummaryRow(), ActiveRow("cpu", producer="cpu"), ActiveRow("gpu", producer="gpu")])
        return
    # Names label independent producers; this example has no CUDA dependency.
    with Progress.join(args.output, producer=args.mode, run_id=run_id, resume=args.resume) as view:
        task = view.task(args.mode)
        if args.resume:
            task.restore(current=0, total=1000)
        with task.scope():
            for _ in range(1000):
                hashlib.pbkdf2_hmac("sha256", b"progresskit", b"example", 1000)
                task.advance()
            task.complete()


if __name__ == "__main__":
    main()
