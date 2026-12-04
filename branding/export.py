"""Export requested sizes and ICO encoding from the generated RGBA masters.

This performs only format/size exports. Geometry, palette, lettering and alpha
come from the generated masters; it does not repaint or composite the artwork.
"""
from pathlib import Path
from PIL import Image
import hashlib
import json
import shutil

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "masters"
OUT = ROOT
MASTERS = {
    "trail-icon": "trail-icon.png",
    "trail-wordmark-light": "trail-wordmark-light.png",
    "trail-wordmark-dark": "trail-wordmark-dark.png",
    "trail-full-light": "trail-full-light.png",
    "trail-full-dark": "trail-full-dark.png",
}


def export() -> None:
    for folder in ("masters", "icons", "wordmarks", "full-name"):
        (OUT / folder).mkdir(parents=True, exist_ok=True)
    for name, filename in MASTERS.items():
        source = SOURCE / filename
        image = Image.open(source)
        assert image.mode == "RGBA" and image.getchannel("A").getextrema()[0] == 0
        # The original master is already in its canonical source directory.
        if name == "trail-icon":
            assert image.width == image.height
            for size in (16, 24, 32, 48, 64, 96, 128, 180, 192, 256, 512, 1024):
                image.resize((size, size), Image.Resampling.LANCZOS).save(
                    OUT / "icons" / f"trail-icon-{size}.png", optimize=True)
            image.resize((256, 256), Image.Resampling.LANCZOS).save(
                OUT / "favicon.ico", format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
            ico = Image.open(OUT / "favicon.ico")
            assert ico.ico.sizes() == {(16, 16), (32, 32), (48, 48), (64, 64)}
        else:
            is_full = name.startswith("trail-full-")
            folder = "full-name" if is_full else "wordmarks"
            widths = (640, 1280, 1920) if is_full else (400, 800, 1600)
            for width in widths:
                assert width <= image.width
                height = round(image.height * width / image.width)
                image.resize((width, height), Image.Resampling.LANCZOS).save(
                    OUT / folder / f"{name}-{width}.png", optimize=True)

    runtime = ROOT.parent / "src" / "trail" / "static"
    runtime.mkdir(parents=True, exist_ok=True)
    for size in (16, 32, 180, 512):
        shutil.copyfile(OUT / "icons" / f"trail-icon-{size}.png", runtime / f"trail-icon-{size}.png")
    shutil.copyfile(OUT / "favicon.ico", runtime / "favicon.ico")
    shutil.copyfile(OUT / "wordmarks" / "trail-wordmark-dark-800.png",
                    runtime / "trail-wordmark-dark-800.png")

    records = []
    for path in sorted(OUT.rglob("*.png")):
        with Image.open(path) as image:
            assert image.mode == "RGBA"
            records.append({"path": str(path.relative_to(OUT)), "width": image.width,
                            "height": image.height, "mode": image.mode,
                            "transparent": image.getchannel("A").getextrema()[0] == 0,
                            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    (OUT / "asset-manifest.json").write_text(json.dumps({
        "name": "TRAIL", "expansion": "Task Routing, Automation, and Integration Layer",
        "icon": "Telescope and image detector connected by a winding path into a spiral galaxy",
        "wordmark": "User-selected carved path through the TRAIL letterforms",
        "source": "Built-in image generation; PNG masters with alpha preserved",
        "favicon_sizes": [16, 32, 48, 64], "images": records,
    }, indent=2) + "\n")
    print(json.dumps({"png_count": len(records), "favicon_sizes": [16, 32, 48, 64],
                      "all_pngs_transparent": all(item["transparent"] for item in records)}))


if __name__ == "__main__":
    export()
