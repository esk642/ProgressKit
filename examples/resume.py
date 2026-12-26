"""Resume from an explicit committed position, not the last display counter."""
import argparse

from progresskit import Progress, TaskSpec


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output")
    args = parser.parse_args()
    plan = [TaskSpec("rows", total=100, unit="row")]
    with Progress(tasks=plan, output=args.output) as view:
        view.task("rows").advance(90)
        view.task("rows").interrupt(reason="demonstrate resume")
    committed = 60  # The caller's checkpoint, deliberately less than displayed 90.
    with Progress(tasks=plan, output=args.output, resume=True) as view:
        task = view.task("rows")
        task.restore(current=committed, total=100, unit="row")
        for _ in task.track(range(committed, 100)):
            pass
        task.complete()


if __name__ == "__main__":
    main()
