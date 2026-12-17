"""Local FP08 composition trials. Coordinates are fixture choices, not defaults."""

import numpy as np
from PIL import Image, ImageDraw
from run import ENC, encode, font


def markers():
    """Place targets on the source plane before any reframing or caption overlay."""
    layer = Image.new("RGBA", (320, 180))
    masks = {}

    def target(name, paint):
        ink = Image.new("L", layer.size)
        paint(ImageDraw.Draw(ink))
        layer.paste("white" if name == "key" else "#36efdf", mask=ink)
        masks[name] = np.asarray(ink) > 180

    def avatar(d):
        d.ellipse((264, 31, 285, 52), fill=255)
        d.rounded_rectangle((258, 56, 291, 74), radius=8, fill=255)

    target("subject", avatar)
    for x in (246, 298):
        for y in (24, 76):
            target(
                f"corner-{x}-{y}",
                lambda d, x=x, y=y: d.rectangle((x, y, x + 7, y + 7), fill=255),
            )
    target(
        "key",
        lambda d: d.text((186, 45), "文件 PDF", font=font(19), anchor="mm", fill=255),
    )
    ImageDraw.Draw(layer).text(
        (186, 71), "模拟词时", font=font(13), anchor="mm", fill="#92c2d1"
    )
    return layer, masks


def card(lines, width):
    """Rasterize the FP04 line breaks at output resolution."""
    image = Image.new("RGB", (width, 82), "#080c15")
    draw = ImageDraw.Draw(image)
    face = font(24)
    for text, y in zip(lines, [25, 56] if len(lines) == 2 else [41], strict=True):
        x = width // 2
        l, t, r, b = draw.textbbox((x, y), text, font=face, anchor="mm")
        if l < 20 or r > width - 20 or t < 8 or b > 74:
            raise ValueError("TEXT_OVERFLOW")
        draw.text((x, y), text, fill="white", font=face, anchor="mm")
    return image


def mark_source(base, out):
    # Bake in the targets so proxy scaling can damage them, just like source text.
    mark = out / "targets.png"
    markers()[0].save(mark)
    path = out / "marked.mp4"
    encode(
        str(path),
        [
            "-i",
            base,
            "-i",
            mark,
            "-filter_complex",
            "[0:v][1:v]overlay[v]",
            "-map",
            "[v]",
            "-map",
            "0:a:0",
            *ENC,
            "-crf",
            "0",
            "-c:a",
            "copy",
        ],
    )
    return path


def make_proxy(base, out, width, height):
    proxy = out / f"proxy-{width}.mp4"
    encode(
        str(proxy),
        [
            "-i",
            base,
            "-vf",
            f"scale={width}:{height}",
            *ENC,
            "-crf",
            "24",
            "-c:a",
            "copy",
        ],
    )
    return proxy


def render(source, out, view, profile, plan):
    fit = "pad=360:640:20:168:color=0x080c15"
    transform, width, top = {
        "landscape": ("scale=640:360", 640, 278),
        "portrait": (fit, 360, 378),
        "fill": ("scale=1152:648,crop=360:640:396:4", 360, 378),
        "collision": (fit, 360, 192),
    }[view]
    args = ["-i", source]
    filters = [f"[0:v]scale=320:180,{transform},setsar=1[v0]"]
    for i, cue in enumerate(plan["visible"], 1):
        path = out / f"{width}-{cue['id']}.png"
        card(cue["lines"], width).save(path)
        args.extend(["-i", path])
        a, b = cue["frames"]
        filters.append(
            f"[v{i - 1}][{i}:v]overlay=y={top}:enable='gte(n,{a})*lt(n,{b})'[v{i}]"
        )
    path = out / f"{view}-{profile}.mp4"
    encode(
        str(path),
        args
        + [
            "-filter_complex",
            ";".join(filters),
            "-map",
            f"[v{len(plan['visible'])}]",
            "-map",
            "0:a:0",
            *ENC,
            "-crf",
            "16" if profile == "export" else "20",
            "-c:a",
            "copy",
        ],
    )
    return path
