"""Record a demo in a terminal and draw it as a GIF.

    pip install -e . pyte pillow
    python images/record.py images/convert.py      # writes images/convert.gif

The demo runs with the installed progresskit, so a modified version records its own display.
Only the text is recorded, not the screen: the prompt shows the file name and never a path.
Needs a pseudo-terminal, so it runs on Linux, macOS and WSL.
"""
import argparse
import fcntl
import os
import pty
import struct
import subprocess
import sys
import termios
import time
from operator import sub
from pathlib import Path

import pyte
from PIL import Image, ImageDraw, ImageFont

COLUMNS, LINES = 100, 24
FRAME_SECONDS = 0.1
FIRST_SECONDS, LAST_SECONDS = 1, 4  # time to read the command and the result

FONTS = "DejaVuSansMono.ttf", "Menlo.ttc", "LiberationMono-Regular.ttf"
FONT_SIZE, LINE_HEIGHT, MARGIN = 15, 20, 14
BACKGROUND, TEXT, CODE, PROMPT = "#14161a", "#e6edf3", "#8b949e", "#7ee787"
# Names used by pyte. It calls dark yellow "brown".
COLORS = {"black": "#484f58", "red": "#ff7b72", "green": "#7ee787", "brown": "#ffd866",
          "blue": "#79c0ff", "magenta": "#d2a8ff", "cyan": "#76e3ea", "white": TEXT}


def record(demo, folder):
    """Run the demo and return [(seconds since start, output), ...]."""
    ours, theirs = pty.openpty()
    fcntl.ioctl(theirs, termios.TIOCSWINSZ, struct.pack("HHHH", LINES, COLUMNS, 0, 0))
    began = time.monotonic()
    process = subprocess.Popen([sys.executable, demo], cwd=folder, stdin=theirs, stdout=theirs,
                               stderr=theirs, env=os.environ | {"TERM": "xterm-256color"})
    os.close(theirs)
    output = []
    while True:
        try:
            data = os.read(ours, 65536)
        except OSError:  # Linux raises an error when the program closes the terminal.
            break
        if not data:
            break
        output.append((time.monotonic() - began, data))
    os.close(ours)
    if process.wait():
        text = b"".join(data for _, data in output).decode("utf-8", "replace")
        sys.exit(f"{text}\n{demo.name} failed, so no GIF was written.")
    return output


def replay(output):
    """Turn the output into [(seconds, rows), ...], one entry each time the screen changes.

    A row is a list of (column, character, color).
    """
    screen = pyte.Screen(COLUMNS, LINES)
    stream = pyte.ByteStream(screen)
    shots = [(0, [])]
    for number, (seconds, data) in enumerate(output):
        stream.feed(data)
        frame = int(seconds / FRAME_SECONDS)
        if number + 1 < len(output) and int(output[number + 1][0] / FRAME_SECONDS) == frame:
            continue
        rows = [[(column, cell.data, COLORS.get(cell.fg.removeprefix("bright"), TEXT))
                 for column, cell in sorted(screen.buffer[line].items()) if cell.data.strip()]
                for line in range(LINES)]
        while rows and not rows[-1]:
            rows.pop()
        if rows != shots[-1][1]:
            shots.append((seconds, rows))
    return shots


def draw(shots, above, font, target):
    """Draw the lines above the output, then every shot under them."""
    width = font.getlength("M")
    above = [[(column, character, color) for column, character in enumerate(line)]
             for line, color in above]
    longest = max(row[-1][0] + 1 for row in above + [row for _, rows in shots for row in rows]
                  if row)
    size = (int(longest * width) + 2 * MARGIN,
            (len(above) + max(len(rows) for _, rows in shots)) * LINE_HEIGHT + 2 * MARGIN)
    images = []
    for _, rows in shots:
        image = Image.new("RGB", size, BACKGROUND)
        pen = ImageDraw.Draw(image)
        for line, row in enumerate(above + rows):
            for column, character, color in row:
                pen.text((MARGIN + column * width, MARGIN + line * LINE_HEIGHT), character,
                         font=font, fill=color)
        images.append(image)
    changed = [seconds for seconds, _ in shots]
    times = [*map(sub, changed[1:], changed), LAST_SECONDS]
    times[0] += FIRST_SECONDS
    # One palette for all frames keeps the file small.
    palette = images[-1].quantize(32)
    frames = [image.quantize(palette=palette, dither=Image.Dither.NONE) for image in images]
    frames[0].save(target, save_all=True, append_images=frames[1:], loop=0, optimize=True,
                   duration=[round(seconds * 1000) for seconds in times])


def find_font(chosen):
    for name in [chosen] if chosen else FONTS:
        try:
            return ImageFont.truetype(name, FONT_SIZE)
        except OSError:
            pass
    sys.exit("Font not found. Pass a monospace font file with --font.")


def main():
    parser = argparse.ArgumentParser(description="Record a demo in a terminal and draw it as a GIF.")
    parser.add_argument("demo", type=Path)
    parser.add_argument("gif", type=Path, nargs="?", help="default: next to the demo")
    parser.add_argument("--folder", type=Path, help="run the demo in this folder")
    parser.add_argument("--code", action="store_true", help="show the code of the demo first")
    parser.add_argument("--font", help="monospace font file")
    args = parser.parse_args()
    font = find_font(args.font)
    above = [(f"$ python {args.demo.name}", PROMPT)]
    if args.code:
        code = args.demo.read_text(encoding="utf-8").rstrip().split("\n")
        above = [(f"$ cat {args.demo.name}", PROMPT), *((line, CODE) for line in code),
                 ("", CODE), *above]
    target = args.gif or args.demo.with_suffix(".gif")
    draw(replay(record(args.demo.resolve(), args.folder)), above, font, target)
    print(f"{target}: {target.stat().st_size / 1000:.0f}KB")


if __name__ == "__main__":
    main()
