"""Draw a game's title as an icon: make_icon.py NAME OUT.{icns,ico,png}"""
import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT = Path(__file__).resolve().parent.parent / "games" / "t7g" / "fixes" / "font.ttf"
SIZE = 1024
WIDTH = 880  # of the text
BACKGROUND, EDGE, TEXT = (28, 33, 48), (196, 160, 84), (240, 236, 224)


def line_height(font):
    return sum(font.getmetrics())


def fit(name):
    """The largest font with which the name, broken between words, fits, and its lines."""
    for size in range(400, 10, -4):
        font = ImageFont.truetype(str(FONT), size)
        lines = []
        for word in name.split():
            if lines and font.getlength(f"{lines[-1]} {word}") <= WIDTH:
                lines[-1] += f" {word}"
            else:
                lines.append(word)
        if max(map(font.getlength, lines)) <= WIDTH and len(lines) * line_height(font) <= WIDTH:
            return font, lines
    raise ValueError(f"too long for an icon: {name}")


def draw(name):
    image = Image.new("RGBA", (SIZE, SIZE))
    canvas = ImageDraw.Draw(image)
    canvas.rounded_rectangle((16, 16, SIZE - 17, SIZE - 17), radius=160, fill=BACKGROUND, outline=EDGE, width=24)
    font, lines = fit(name)
    top = (SIZE - len(lines) * line_height(font)) / 2
    for i, line in enumerate(lines):
        canvas.text((SIZE / 2, top + i * line_height(font)), line, font=font, fill=TEXT, anchor="ma")
    return image


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("out", type=Path)
    args = parser.parse_args(argv)
    draw(args.name).save(args.out)


if __name__ == "__main__":
    main()
