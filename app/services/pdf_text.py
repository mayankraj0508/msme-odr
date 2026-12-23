"""Resource-bounded PDF reader. OCR is opt-in and never needs a network service."""

import base64
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from itertools import islice


class InvoicePDFError(ValueError):
    """Safe, actionable message for the upload form."""


GUIDANCE = (
    "No reliable invoice amount in the text layer. Export the original invoice as a "
    "searchable PDF or run OCR on a straight, legible 300 dpi scan. Check that the "
    "total and dates can be selected and copied, then upload again."
)
PARTY = re.compile(r"(?i)^(supplier|seller|vendor|buyer|bill(?:ed)? to|customer)(?: name)?\b")
TOTAL = re.compile(
    r"(?i)^(?:grand total|invoice (?:total|amount)|net payable|total|principal amount)\s*[:\-]?$"
)


def _layout(width, cells_on_page) -> str:
    """Group horizontal cells, then read parallel party blocks down their own columns."""
    rows = []
    for x, y, _, _, value, *_ in sorted(cells_on_page, key=lambda w: w[1]):
        if not rows or y - rows[-1][0] > 4:
            rows.append((y, []))
        rows[-1][1].append((x, value))
    output = []
    i = 0
    while i < len(rows):
        y, words = rows[i]
        words.sort()
        line = " ".join(w for _, w in words)
        if PARTY.match(line):
            for j, (x, _) in enumerate(words[1:], 1):
                if x - words[0][0] < width * 0.25 or not PARTY.match(
                    " ".join(v for _, v in words[j : j + 3])
                ):
                    continue
                split = x - 12
                columns = [[], []]
                while i < len(rows) and rows[i][0] - y < 130:
                    cells = sorted(rows[i][1])
                    left, right = (
                        " ".join(v for pos, v in cells if (pos >= split) == side)
                        for side in (False, True)
                    )
                    if rows[i][0] != y and (
                        not left
                        or not right
                        or re.match(
                            r"(?i)^(invoice|date|due|total|grand|hsn|description|item|net )", left
                        )
                    ):
                        break
                    columns[0].append(left)
                    columns[1].append(right)
                    i += 1
                output.extend(columns[0] + columns[1])
                break
            else:
                output.append(line)
                i += 1
            continue
        # For quantity/rate/amount rows the invoice value is the final cell.
        for n in (2, 1):
            label = " ".join(w for _, w in words[:n])
            cells = words[n:]
            if (
                len(cells) >= 2
                and TOTAL.fullmatch(label)
                and all(re.fullmatch(r"[₹\d,.]+", v) for _, v in cells)
                and cells[-1][0] - cells[-2][0] > 50
            ):
                line = label + " " + cells[-1][1]
                break
        output.append(line)
        i += 1
    return "\n".join(output)


def _alignment(page) -> float:
    """Find the correction that concentrates ink into horizontal lines, modulo 180°."""
    import pymupdf

    scale = min(2, 1024 / max(page.rect.width, page.rect.height, 1))
    preview = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY)
    mask = preview.samples.translate(bytes(int(c < 160) for c in range(256)))
    # Bound the projection search even on a full-page photograph.
    stride = max(1, math.ceil(mask.count(1) / 8000))
    ink = islice(re.finditer(b"\x01", mask), 0, None, stride)
    points = [divmod(m.start(), preview.width) for m in ink]
    if not points:
        raise InvoicePDFError(GUIDANCE)
    radius = math.ceil(math.hypot(preview.width, preview.height))

    def energy(angle):
        radians = math.radians(angle)
        c, s = math.cos(radians), math.sin(radians)
        rows = [0] * (2 * radius + 1)
        for y, x in points:
            rows[round(y * c + x * s) + radius] += 1
        return sum(n * n for n in rows)

    coarse = max((axis + d for axis in (0, 90) for d in range(-6, 7)), key=energy)
    fine = max((coarse + d / 5 for d in range(-4, 5)), key=energy)
    # Ignore small apparent gains from resampling an already level page.
    axis = 90 if coarse > 45 else 0
    return fine if energy(fine) > 1.03 * energy(axis) else axis


def _ocr(page) -> tuple[str, list]:
    binary = shutil.which("tesseract")
    if not binary or os.getenv("ENABLE_OCR") != "1":
        raise InvoicePDFError(GUIDANCE)
    import pymupdf

    deadline = time.monotonic() + 4

    def tesseract(png, *args, optional=False):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise InvoicePDFError(GUIDANCE)
        try:
            result = subprocess.run(
                [binary, "stdin", "stdout", *args],
                input=png,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env={**os.environ, "OMP_THREAD_LIMIT": "1"},
                timeout=min(1, remaining) if optional else remaining,
                check=True,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            if optional:
                return ""
            raise InvoicePDFError(GUIDANCE) from exc
        return result.stdout.decode("utf-8", errors="replace")

    angle = _alignment(page)
    bounds = page.rect * pymupdf.Matrix(angle)
    scale = min(2.5, 2198 / max(bounds.width, bounds.height, 1))

    def render(degrees):
        matrix = pymupdf.Matrix(scale, scale).prerotate(degrees)
        image = page.get_pixmap(matrix=matrix, colorspace=pymupdf.csGRAY, alpha=False)
        return matrix, image, image.tobytes("png")

    matrix, image, png = render(angle)
    # Projection cannot distinguish upright from upside down. Orientation/script
    # data is optional. Sparse pages can also leave Tesseract's OSD undecided.
    osd = tesseract(png, "--psm", "0", "-l", "osd", "-c", "min_characters_to_try=20", optional=True)
    if re.search(r"(?m)^Rotate: 180$", osd):
        angle += 180
        matrix, image, png = render(angle)

    for attempt in range(2):
        if attempt:
            matrix, image, png = render(angle + 180)
        tsv = tesseract(png, "-l", "eng", "--psm", "6", "tsv")
        cells, words = [], []
        inverse = ~matrix
        for row in tsv.splitlines()[1:]:
            cols = row.split("\t", 11)
            if len(cols) != 12 or cols[0] != "5" or not cols[-1].strip():
                continue
            x, y, w, h = map(int, cols[6:10])
            cells.append((x / scale, y / scale, w, h, cols[-1]))
            # Read in upright coordinates but report evidence on the original page.
            left, top = x + image.x, y + image.y
            box = pymupdf.Rect(left, top, left + w, top + h) * inverse & page.rect
            if not box.is_empty:
                words.append(
                    [
                        box.x0 / page.rect.width,
                        box.y0 / page.rect.height,
                        box.x1 / page.rect.width,
                        box.y1 / page.rect.height,
                        cols[-1],
                        max(0, float(cols[10]) / 100),
                    ]
                )
        # Retry the opposite orientation only when recognition is weak. Never
        # use an extracted amount to choose between orientations.
        if words and sum(w[5] for w in words) >= 0.5 * len(words):
            return _layout(image.width / scale, cells), words
    raise InvoicePDFError(GUIDANCE)


def read_pages() -> dict:
    if sys.platform.startswith("linux"):
        import resource

        memory = 320 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    with pymupdf.open(stream=sys.stdin.buffer.read(), filetype="pdf") as document:
        if not document.is_pdf:
            raise InvoicePDFError("Upload a valid PDF.")
        if document.needs_pass:
            raise InvoicePDFError("Remove the PDF password and try again.")
        if not 1 <= document.page_count <= 20:
            raise InvoicePDFError("Upload one invoice containing 1 to 20 pages.")
        pages = []
        layout, images = [], []
        vision = "--vision" in sys.argv
        unreadable = False
        size = scans = 0
        for page in document:
            if vision and page.number < 2:
                scale = min(2, 1440 / max(page.rect.width, page.rect.height, 1))
                pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
                images.append(base64.b64encode(pix.tobytes("jpeg", jpg_quality=80)).decode("ascii"))
                del pix
            width, height = max(page.rect.width, 1), max(page.rect.height, 1)
            words = [
                [x / width, y / height, r / width, b / height, w, 1.0]
                for x, y, r, b, w, *_ in page.get_text("words")[:3000]
            ]
            text = page.get_text("text")
            if size + len(text) > 100_000:
                raise InvoicePDFError("Too much text. Upload a single shorter invoice.")
            if re.search(
                r"(?im)^(?:supplier|seller|vendor|buyer|bill(?:ed)? to|customer|grand total|total|invoice total)\b",
                text,
            ):
                text = _layout(page.rect.width, page.get_text("words"))
            # A logo or signature is not evidence that the invoice itself is a scan.
            image_area = sum(pymupdf.Rect(i["bbox"]).get_area() for i in page.get_image_info())
            if image_area > page.rect.get_area() * 0.25 and (
                not text.strip()
                or not re.search(
                    r"(?i)(?:amount|total|payable|balance due|₹|INR|Rs\.)[^\d]{0,20}\d", text
                )
            ):
                scans += 1
                if scans > 2:
                    raise InvoicePDFError(GUIDANCE)
                try:
                    text, words = _ocr(page)
                    if not text:
                        raise InvoicePDFError(GUIDANCE)
                except InvoicePDFError:
                    if not vision or page.number >= 2:
                        raise
                    unreadable = True
            layout.append(words[:3000])
            size += len(text)
            if size > 100_000:
                raise InvoicePDFError("Too much text. Upload a single shorter invoice.")
            pages.append(text)
        if not any(p.strip() for p in pages) and not unreadable:
            raise InvoicePDFError(GUIDANCE)
        return {
            "layout": layout,
            "images": images,
            "unreadable": unreadable,
            "text": "\n".join(pages),
            "method": "text" if not scans else "ocr" if scans == len(pages) else "mixed",
        }


if __name__ == "__main__":
    try:
        result = read_pages()
    except InvoicePDFError as exc:
        result = {"error": str(exc)}
    print(json.dumps(result))
