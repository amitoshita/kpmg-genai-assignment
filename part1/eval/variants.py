"""Synthetic robustness variants of a sample form: scanned-like JPGs at other DPIs, slightly rotated.

Generated deterministically at eval time from the source PDF, so nothing binary is committed
and the eval always tests the same inputs.
"""

import io
from dataclasses import dataclass

import pymupdf
from PIL import Image


@dataclass(frozen=True)
class Variant:
    name: str
    description: str
    dpi: int
    rotate_deg: float = 0.0
    jpeg_quality: int = 85


VARIANTS = (
    Variant("jpg150", "page 1 rendered to JPG at 150 DPI", dpi=150),
    Variant("jpg200_rot2", "page 1 at 200 DPI, rotated 2° counter-clockwise (skewed scan)", dpi=200, rotate_deg=2.0),
)


def render_page_image(pdf_bytes: bytes, dpi: int, page: int = 0) -> Image.Image:
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        pix = doc[page].get_pixmap(dpi=dpi)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def make_variant(pdf_bytes: bytes, variant: Variant) -> bytes:
    image = render_page_image(pdf_bytes, variant.dpi)
    if variant.rotate_deg:
        image = image.rotate(variant.rotate_deg, resample=Image.Resampling.BICUBIC, expand=True,
                             fillcolor=(255, 255, 255))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=variant.jpeg_quality)
    return buffer.getvalue()
