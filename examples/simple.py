"""Hash this source file repeatedly; use --output to retain a progress log."""
import argparse
import hashlib
from pathlib import Path

from progresskit import track


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output")
    args = parser.parse_args()
    data = Path(__file__).read_bytes()
    digest = None
    with track(range(1000), label="SHA256", unit="item", output=args.output) as items:
        for _ in items:
            digest = hashlib.sha256(data).hexdigest()
    print(digest)


if __name__ == "__main__":
    main()
