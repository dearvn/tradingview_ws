"""Draws desktop/icon.png (1024x1024) - run once, then `npx tauri icon icon.png`. Needs Pillow."""
from PIL import Image, ImageDraw

S = 1024
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle([40, 40, S - 40, S - 40], radius=210, fill=(19, 23, 34, 255))
d.rounded_rectangle([40, 40, S - 40, S - 40], radius=210, outline=(42, 46, 57, 255), width=10)
UP, DOWN, LINE = (38, 166, 154, 255), (239, 83, 80, 255), (41, 98, 255, 255)
# (x, wick_top, wick_bottom, body_top, body_bottom, colour)
candles = [(250, 560, 800, 600, 740, DOWN), (400, 470, 740, 500, 680, UP), (550, 380, 640, 420, 560, UP),
           (700, 300, 560, 330, 470, DOWN), (850, 210, 470, 240, 400, UP)]
for x, wt, wb, bt, bb, c in candles:
    d.rectangle([x - 9, wt, x + 9, wb], fill=c)
    d.rounded_rectangle([x - 48, bt, x + 48, bb], radius=12, fill=c)
pts = [(170, 760), (330, 640), (480, 590), (630, 480), (780, 410), (900, 300)]
d.line(pts, fill=LINE, width=26, joint="curve")
for x, y in (pts[0], pts[-1]):
    d.ellipse([x - 20, y - 20, x + 20, y + 20], fill=LINE)
img.save(__file__.replace("icon.py", "icon.png"))
