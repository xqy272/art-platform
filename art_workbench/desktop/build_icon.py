"""Render the workbench's own simple picture-frame mark as a Windows icon."""
from pathlib import Path
import sys

from PIL import Image, ImageDraw


def main(path):
    image = Image.new('RGBA', (256, 256))
    painter = ImageDraw.Draw(image)
    painter.rounded_rectangle((13, 13, 243, 243), radius=54, fill='#272A2D')
    painter.rounded_rectangle((55, 62, 201, 194), radius=26, outline='#EDEEF0', width=11)
    painter.line([(66, 172), (105, 123), (137, 153), (158, 132), (191, 163)], fill='#EDEEF0', width=11, joint='curve')
    painter.ellipse((147, 90, 164, 107), fill='#EDEEF0')
    image.save(Path(path), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


if __name__ == '__main__':
    main(sys.argv[1])
