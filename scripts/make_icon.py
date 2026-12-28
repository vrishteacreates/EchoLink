"""Draw the EchoLink app icon (assets/icon.png + assets/icon.ico).

Run from the project folder::

    python scripts/make_icon.py

It only needs Pillow (already installed with Kivy).
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
SIZE = 512
SCALE = 4  # draw large, then shrink for smooth edges


def main() -> None:
    s = SIZE * SCALE
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # Rounded navy background.
    d.rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.22), fill=(7, 11, 23, 255))
    d.rounded_rectangle(
        (int(s * 0.02), int(s * 0.02), int(s * 0.98), int(s * 0.98)),
        radius=int(s * 0.20), outline=(29, 47, 85, 255), width=int(s * 0.012),
    )

    # Sound waves: arcs on the right and left of a centre dot.
    cx, cy = s // 2, s // 2
    width = int(s * 0.055)
    colors = [(34, 211, 238, 255), (59, 130, 246, 255), (168, 85, 247, 255)]
    for i, color in enumerate(colors):
        r = int(s * (0.15 + 0.115 * i))
        box = (cx - r, cy - r, cx + r, cy + r)
        start = 135 if i % 2 == 0 else 150
        d.arc(box, start=-48, end=48, fill=color, width=width)
        d.arc(box, start=132, end=228, fill=color, width=width)

    # Centre dot.
    r = int(s * 0.065)
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(125, 243, 255, 255))

    icon = img.resize((SIZE, SIZE), Image.LANCZOS)
    png = ROOT / "assets" / "icon.png"
    ico = ROOT / "assets" / "icon.ico"
    icon.save(png)
    icon.save(ico, sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
    print("Wrote", png, "and", ico)


if __name__ == "__main__":
    main()
