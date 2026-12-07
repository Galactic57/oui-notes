"""Regenerate the PWA icons in app/static/icons (run from the repo root: python scripts/make_icons.py)."""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "icons"
ACCENT = (88, 101, 242, 255)
WHITE = (255, 255, 255, 255)
SCALE = 4


def hash_glyph(draw: ImageDraw.ImageDraw, size: int, span: float) -> None:
  """A '#' glyph drawn with round caps, scaled to `span` of the canvas."""
  unit = size * span / 512
  offset = size * (1 - span) / 2

  def point(x: float, y: float) -> tuple[float, float]:
    return offset + x * unit, offset + y * unit

  width = int(40 * unit)
  strokes = [((200, 130), (168, 382)), ((344, 130), (312, 382)), ((120, 220), (400, 220)), ((112, 292), (392, 292))]
  for start, end in strokes:
    a, b = point(*start), point(*end)
    draw.line([a, b], fill=WHITE, width=width)
    for cx, cy in (a, b):
      draw.ellipse([cx - width / 2, cy - width / 2, cx + width / 2, cy + width / 2], fill=WHITE)


def render(size: int, *, rounded: bool, span: float) -> Image.Image:
  big = size * SCALE
  image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
  draw = ImageDraw.Draw(image)
  if rounded:
    draw.rounded_rectangle([0, 0, big - 1, big - 1], radius=int(big * 0.22), fill=ACCENT)
  else:
    draw.rectangle([0, 0, big, big], fill=ACCENT)
  hash_glyph(draw, big, span)
  return image.resize((size, size), Image.LANCZOS)


def main() -> None:
  OUT.mkdir(parents=True, exist_ok=True)
  render(192, rounded=True, span=0.9).save(OUT / "icon-192.png", optimize=True)
  render(512, rounded=True, span=0.9).save(OUT / "icon-512.png", optimize=True)
  # Maskable icons must be full-bleed with the artwork inside the central safe zone (80%).
  render(512, rounded=False, span=0.62).save(OUT / "icon-maskable-512.png", optimize=True)
  print("icons written to", OUT)


if __name__ == "__main__":
  main()
