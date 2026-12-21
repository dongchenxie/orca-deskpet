#!/usr/bin/env python3
"""Build, inspect and switch Orca Deskpet PNG skins. Requires Pillow."""

import argparse
import os
import re
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 192, 208
ROWS = (
    ("idle", 6),
    ("running-right", 8),
    ("running-left", 8),
    ("waving", 4),
    ("jumping", 5),
    ("failed", 8),
    ("waiting", 6),
    ("running", 6),
    ("review", 6),
    ("look-row-9", 8),
    ("look-row-10", 8),
)
SIZE = (8 * W, len(ROWS) * H)
SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")


def read_png(path, atlas=False):
    with Image.open(path) as im:
        if im.format != "PNG" or getattr(im, "is_animated", False):
            raise ValueError(f"{path} 需要静态 PNG")
        if atlas and im.size != SIZE:
            raise ValueError(f"{path} 尺寸应为 {SIZE[0]} × {SIZE[1]}，实际为 {im.size}")
        if "A" not in im.getbands() and "transparency" not in im.info:
            raise ValueError(f"{path} 缺少透明通道")
        rgba = im.convert("RGBA")
    if rgba.getchannel("A").getextrema()[0] != 0:
        raise ValueError(f"{path} 缺少全透明背景")
    rgba.info.clear()
    return rgba


def cell(im, row, col):
    return im.crop((col * W, row * H, (col + 1) * W, (row + 1) * H))


def validate(im):
    for r, (name, n) in enumerate(ROWS):
        for c in range(8):
            alpha = cell(im, r, c).getchannel("A")
            box = alpha.getbbox()
            label = f"{name} [{r}, {c}]"
            if c >= n + (r == 0):
                if box:
                    raise ValueError(f"{label} 保留格必须全透明")
            elif not box or alpha.getextrema()[1] < 32:
                raise ValueError(f"{label} 缺少可见角色")
            elif box[0] == 0 or box[1] == 0 or box[2] == W or box[3] == H:
                raise ValueError(f"{label} 角色触边，请检查透明留白与裁切")
    if cell(im, 0, 0).tobytes() != cell(im, 0, 6).tobytes():
        raise ValueError("idle 第 6 列须为第 0 列的副本（从 0 计）")
    return im


def components(alpha):
    """Label 8-connected horizontal runs. Overlapping bounding boxes are OK."""
    pixels = alpha.point(lambda a: int(a >= 8)).tobytes()
    parent = []
    runs = []

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    previous = []
    for y in range(alpha.height):
        start = y * alpha.width
        current = []
        first = 0
        for m in re.finditer(b"\x01+", pixels[start : start + alpha.width]):
            x, end = m.span()
            index = len(parent)
            parent.append(index)
            runs.append((y, x, end))
            current.append((x, end, index))
            while first < len(previous) and previous[first][1] < x:
                first += 1
            j = first
            while j < len(previous) and previous[j][0] <= end:
                parent[root(previous[j][2])] = index
                j += 1
        previous = current
    found = {}
    for i, run in enumerate(runs):
        found.setdefault(root(i), []).append(run)
    return list(found.values())


def bounds(group):
    return (
        min(x for _, x, _ in group),
        min(y for y, _, _ in group),
        max(end for _, _, end in group),
        max(y for y, _, _ in group) + 1,
    )


def extract(strip, count, name):
    regions = components(strip.getchannel("A"))

    def area(group):
        return sum(end - x for _, x, end in group)

    largest = max(map(area, regions), default=0)
    bodies = [g for g in regions if area(g) >= largest / 4]
    if len(bodies) != count:
        raise ValueError(
            f"{name} 需要 {count} 个独立角色，识别到 {len(bodies)} 个。"
            "请检查角色粘连、遗漏或额外图案"
        )
    bodies.sort(key=lambda g: sum(bounds(g)[::2]))
    boxes = [bounds(g) for g in bodies]
    for piece in regions:
        if not max(2, largest / 5000) <= area(piece) < largest / 4:
            continue
        x, y, u, v = bounds(piece)

        def distance(i):
            a, b, c, d = boxes[i]
            return max(a - u, x - c, 0) ** 2 + max(b - v, y - d, 0) ** 2

        nearest = min(range(count), key=distance)
        bodies[nearest].extend(piece)

    result = []
    for group in bodies:
        box = bounds(group)
        x0, y0, _, bottom = box
        pose = strip.crop(box)
        mask = Image.new("L", pose.size)
        draw = ImageDraw.Draw(mask)
        for y, x, end in group:
            draw.line((x - x0, y - y0, end - x0 - 1, y - y0), fill=255)
        isolated = Image.new("RGBA", pose.size)
        isolated.paste(pose, mask=mask)
        result.append((isolated, y0, bottom))
    return result


def build(source):
    atlas = Image.new("RGBA", SIZE)
    for r, (name, count) in enumerate(ROWS):
        poses = extract(read_png(source / (name + ".png")), count, name)
        floor = max(bottom for _, _, bottom in poses)
        span = floor - min(top for _, top, _ in poses)
        # A shared scale and floor preserve the jump arc and running bounce.
        height = 198 if name == "jumping" else 180
        scale = min(height / span, (W - 10) / max(im.width for im, _, _ in poses))
        for c, (im, _, bottom) in enumerate(poses):
            size = tuple(max(1, round(length * scale)) for length in im.size)
            pose = im.resize(size, Image.Resampling.LANCZOS)
            x = c * W + (W - pose.width) // 2
            y = (r + 1) * H - 5 - round((floor - bottom) * scale) - pose.height
            atlas.paste(pose, (x, y))
    atlas.paste(cell(atlas, 0, 0), (6 * W, 0))
    return validate(atlas)


def preview(atlas, directory):
    directory.mkdir(parents=True, exist_ok=True)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 15)
    except OSError:
        font = ImageFont.load_default()
    dark, light, accent = "#17243a", "#eff4fb", "#71e0cc"
    sheet = Image.new("RGB", (160 + SIZE[0], 36 + SIZE[1]), dark)
    draw = ImageDraw.Draw(sheet)
    frames, delays = [], []
    for c in range(8):
        draw.text((160 + W * c + 90, 9), str(c), accent, font)
    for r, (name, n) in enumerate(ROWS):
        y = 36 + r * H
        draw.text((10, y + H // 2 - 8), f"{r:02}  {name}", light, font)
        for c in range(8):
            sprite = cell(atlas, r, c)
            x = 160 + c * W
            bg = light if (r + c) % 2 == 0 else "#34455c"
            draw.rectangle((x, y, x + W - 1, y + H - 1), bg)
            sheet.paste(sprite, (x, y), sprite)
            if c >= n:
                continue
            card = Image.new("RGB", (256, 270), dark)
            card.paste(sprite, (32, 10), sprite)
            painter = ImageDraw.Draw(card)
            detail = f"{c + 1} / {n}" if r < 9 else f"{((r - 9) * 8 + c) * 22.5:g} deg"
            painter.text((16, 233), name, light, font)
            painter.text((162, 233), detail, accent, font)
            frames.append(card)
            delays.append(280 if c == n - 1 and r < 9 else 150)
    sheet.save(directory / "contact.png")
    frames[0].save(
        directory / "preview.gif",
        save_all=True,
        append_images=frames[1:],
        loop=0,
        duration=delays,
        disposal=2,
    )


def xdg(key, fallback):
    path = Path(os.environ.get(key, ""))
    return path if path.is_absolute() else Path.home() / fallback


def publish(path, writer, replace=True):
    """Publish a finished file atomically, optionally refusing name conflicts."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temp = Path(tmp.name)
        try:
            writer(tmp)
            tmp.close()
            if replace:
                temp.replace(path)
            else:
                os.link(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    make = commands.add_parser("build", help="从透明动作条合成图集")
    make.add_argument("strips", type=Path)
    make.add_argument("output", type=Path)
    commands.add_parser("validate", help="校验图集").add_argument("png", type=Path)
    show = commands.add_parser("preview", help="生成 contact.png 和 preview.gif")
    show.add_argument("png", type=Path)
    show.add_argument("directory", type=Path)
    add = commands.add_parser("install", help="安装本地图集")
    add.add_argument("png", type=Path)
    add.add_argument("slug")
    add.add_argument("--select", action="store_true", help="安装后立即启用")
    add.add_argument("--replace", action="store_true", help="允许覆盖同名皮肤")
    commands.add_parser("select", help="切换皮肤").add_argument("slug")
    commands.add_parser("reset", help="切回内置皮肤")
    commands.add_parser("list", help="列出本地皮肤，星号标记当前配置")
    args = parser.parse_args()
    skins = xdg("XDG_DATA_HOME", ".local/share") / "orca-deskpet/skins"
    config = xdg("XDG_CONFIG_HOME", ".config") / "orca-gpt-pet/skin.txt"
    try:
        if args.action == "build":
            atlas = build(args.strips)
            publish(args.output, lambda f: atlas.save(f, format="PNG"))
            print(args.output)
            return
        if args.action == "list":
            active = config.read_text(encoding="utf-8").strip() if config.exists() else "default"
            names = [
                p.stem
                for p in sorted(skins.glob("*.png"))
                if p.is_file() and SLUG.fullmatch(p.stem) and p.stem != "default"
            ]
            for name in ["default"] + names:
                print("*" if name == active else " ", name)
            return
        if args.action in {"validate", "install", "preview"}:
            atlas = validate(read_png(args.png, atlas=True))
            if args.action == "validate":
                print("OK  1536 × 2288   74 / 88")
                return
            if args.action == "preview":
                preview(atlas, args.directory)
                print(args.directory / "contact.png", args.directory / "preview.gif", sep="\n")
                return
        slug = getattr(args, "slug", "default")
        if not SLUG.fullmatch(slug):
            raise ValueError("名称应匹配 [a-z0-9][a-z0-9_-]{0,63}")
        target = skins / (slug + ".png")
        if args.action == "install":
            if slug == "default":
                raise ValueError("default 为内置皮肤保留")
            publish(target, lambda f: atlas.save(f, format="PNG"), args.replace)
            print(target)
            if not args.select:
                return
        elif slug != "default":
            validate(read_png(target, atlas=True))
        publish(config, lambda f: f.write((slug + "\n").encode("ascii")))
        print(f"* {slug}")
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
