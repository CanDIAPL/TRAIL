# TRAIL brand assets

**TRAIL — Task Routing, Automation, and Integration Layer**

The emblem connects a telescope and an image-detector aperture with a winding
route that flows into a spiral galaxy. The same forms are retained in the icon,
wordmarks, full-name layouts, and favicon. There are no apple or star motifs.

## Choose an asset

| Use | File or folder |
| --- | --- |
| Browser favicon | `favicon.ico` — 16, 32, 48, and 64 px in one file |
| Square icon | `icons/trail-icon-<size>.png` |
| Icon and TRAIL name, light surface | `wordmarks/trail-wordmark-light-<width>.png` |
| Icon and TRAIL name, dark surface | `wordmarks/trail-wordmark-dark-<width>.png` |
| Icon, name, and full expansion, light surface | `full-name/trail-full-light-<width>.png` |
| Icon, name, and full expansion, dark surface | `full-name/trail-full-dark-<width>.png` |
| Original generated artwork | `masters/` |
| Light/dark and actual-size comparison | Open `preview.html` in a browser |
| Exact dimensions and file checksums | `asset-manifest.json` |

Square exports: **16, 24, 32, 48, 64, 96, 128, 180, 192, 256, 512, and 1024 px**.
Wordmark widths: **400, 800, and 1600 px**. Full-name widths: **640, 1280, and
1920 px**. The original square master is 1254 × 1254 px; the rectangular
masters are 2172 × 724 px.

All PNG files have a real alpha channel. The approved wordmark carves a winding
path through the TRAIL letters. Its indigo-and-teal colors work across both
themes, so the two wordmark variants deliberately use the same master. Full-name
layouts use navy expansion text on light surfaces and teal on dark surfaces.
Preserve the existing proportions and clear space. Use the
icon alone in very small spaces, and use the full-name layout where its expansion
can remain readable. Do not shrink the entire full-name layout into a favicon.

These are raster assets, not SVG files. Size exports were downsampled from the
generated masters; no export is enlarged beyond its master. The built-in image
generation tool created the artwork and lettering. `prompts.md` records the final
design instructions; the source-generation and export record is included in the
manifest.

## Web integration

Use the served application asset prefix when adding these links:

```html
<link rel="icon" href="/launch/trail/assets/favicon.ico" sizes="any">
<link rel="icon" type="image/png" sizes="32x32"
      href="/launch/trail/assets/trail-icon-32.png">
<link rel="apple-touch-icon" sizes="180x180"
      href="/launch/trail/assets/trail-icon-180.png">
```

The application header uses the 800 px dark wordmark inside its `h1`, with
`alt="TRAIL"` as the accessible heading name and the full expansion in visible text
below it. An image beside an already visible TRAIL heading can instead use
`alt=""` to avoid repeating the name. A standalone linked emblem should have an
accessible name such as `TRAIL home`.

## Rebuild the size exports

With Pillow installed, run `python branding/export.py` from the repository root.
This also updates the application wordmark, icon, and favicon copies in
`src/trail/static`. The five PNG masters are the source artwork; the generated
size exports can be reproduced from them.
