from PIL import Image, ImageDraw
from pathlib import Path


def lerp(a, b, t):
    return int(a + (b - a) * t)


def build_gradient(size, start, end):
    img = Image.new("RGBA", (size, size))
    px = img.load()
    for y in range(size):
        t = y / max(1, size - 1)
        color = (
            lerp(start[0], end[0], t),
            lerp(start[1], end[1], t),
            lerp(start[2], end[2], t),
            255,
        )
        for x in range(size):
            px[x, y] = color
    return img


def rounded_background(size):
    grad = build_gradient(size, (29, 78, 216), (14, 116, 144))
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    radius = max(4, int(size * 0.24))
    draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    bg = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    bg.paste(grad, (0, 0), mask)
    return bg


def draw_mark(img):
    size = img.size[0]
    draw = ImageDraw.Draw(img)

    # Speech bubble
    bubble_w = int(size * 0.56)
    bubble_h = int(size * 0.42)
    left = int(size * 0.22)
    top = int(size * 0.20)
    right = left + bubble_w
    bottom = top + bubble_h
    corner = max(3, int(size * 0.10))

    draw.rounded_rectangle(
        (left, top, right, bottom),
        radius=corner,
        fill=(255, 255, 255, 245),
    )

    tail = [
        (int(size * 0.47), bottom - 1),
        (int(size * 0.41), int(size * 0.76)),
        (int(size * 0.56), bottom - 1),
    ]
    draw.polygon(tail, fill=(255, 255, 255, 245))

    # Spark/star inside bubble
    cx = int(size * 0.50)
    cy = int(size * 0.38)
    arm = max(2, int(size * 0.10))
    thick = max(1, int(size * 0.03))
    draw.rectangle((cx - thick, cy - arm, cx + thick, cy + arm), fill=(29, 78, 216, 255))
    draw.rectangle((cx - arm, cy - thick, cx + arm, cy + thick), fill=(29, 78, 216, 255))
    draw.polygon(
        [(cx, cy - arm), (cx + arm, cy), (cx, cy + arm), (cx - arm, cy)],
        fill=(59, 130, 246, 255),
    )


def create_icon(size, out_path):
    icon = rounded_background(size)
    draw_mark(icon)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    icon.save(out_path, format="PNG")


def main():
    root = Path(__file__).resolve().parents[1]
    icon_dir = root / "public" / "icons"
    sizes = [16, 32, 48, 128]
    for size in sizes:
        create_icon(size, icon_dir / f"icon-{size}.png")
    print(f"Generated icons in {icon_dir}")


if __name__ == "__main__":
    main()
