"""Resource-bounded PDF reader. OCR is opt-in and never needs a network service."""

import base64
import json
import os
import re
import shutil
import subprocess
import sys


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


def _layout(page, cells_on_page=None) -> str:
    """Group horizontal cells, then read parallel party blocks down their own columns."""
    rows = []
    if cells_on_page is None:
        cells_on_page = page.get_text("words")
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
                if x - words[0][0] < page.rect.width * 0.25 or not PARTY.match(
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


def _ocr(page) -> tuple[str, list]:
    binary = shutil.which("tesseract")
    if not binary or os.getenv("ENABLE_OCR") != "1":
        raise InvoicePDFError(GUIDANCE)
    import pymupdf

    scale = min(2.5, 2200 / max(page.rect.width, page.rect.height, 1))
    image = page.get_pixmap(
        matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY, alpha=False
    )
    try:
        result = subprocess.run(
            [binary, "stdin", "stdout", "-l", "eng", "--psm", "6", "tsv"],
            input=image.tobytes("png"),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
            timeout=4,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise InvoicePDFError(GUIDANCE) from exc
    words = []
    for row in result.stdout.decode("utf-8", errors="replace").splitlines()[1:]:
        cols = row.split("\t", 11)
        if len(cols) != 12 or cols[0] != "5" or not cols[-1].strip():
            continue
        x, y, w, h = map(int, cols[6:10])
        words.append(
            [
                x / image.width,
                y / image.height,
                (x + w) / image.width,
                (y + h) / image.height,
                cols[-1],
                max(0, float(cols[10]) / 100),
            ]
        )
    # OCR line strings can splice the billed buyer into the supplier's name.
    cells = [
        (x * page.rect.width, y * page.rect.height, r, b, word) for x, y, r, b, word, _ in words
    ]
    return _layout(page, cells), words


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
                text = _layout(page)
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
