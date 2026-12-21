"""Short-lived PDF reader. Keep native parsing off the API event loop."""

import json
import sys


class InvoicePDFError(ValueError):
    """Safe, actionable message for the upload form."""


def read_pages() -> str:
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
        size = 0
        for page in document:
            text = page.get_text("text")
            size += len(text)
            if size > 100_000:
                raise InvoicePDFError("Too much text. Upload a single shorter invoice.")
            pages.append(text)
        return "\n".join(pages)


if __name__ == "__main__":
    try:
        result = {"text": read_pages()}
    except InvoicePDFError as exc:
        result = {"error": str(exc)}
    print(json.dumps(result))
