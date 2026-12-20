"""Write sample_overdue_invoice.pdf in the project root.

The invoice is a text PDF so the API parser can read it without OCR.
Seller: Sharma Precision Works
Buyer: Bharat Auto Components Pvt Ltd
Invoice No: INV-2026-0412
Invoice Date: 2026-08-01
Due Date: 2026-09-15
Amount: Rs. 2,50,000
Written Agreement: Yes
"""

from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "sample_overdue_invoice.pdf"


def main() -> None:
    pdf = canvas.Canvas(str(OUTPUT), pagesize=A4)
    width, height = A4
    left = 18 * mm
    y = height - 18 * mm

    pdf.setTitle("Tax Invoice INV-2026-0412")
    pdf.setAuthor("Sharma Precision Works")

    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawString(left, y, "TAX INVOICE")
    y -= 6 * mm
    pdf.setFont("Helvetica", 9)
    pdf.drawString(left, y, "Original for buyer  |  Micro enterprise supplier")
    y -= 4 * mm
    pdf.setStrokeColorRGB(0.15, 0.15, 0.15)
    pdf.line(left, y, width - left, y)
    y -= 8 * mm

    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(left, y, "Seller: Sharma Precision Works")
    y -= 5 * mm
    pdf.setFont("Helvetica", 10)
    for line in (
        "UDYAM: UDYAM-DL-00-0012345",
        "Seller Address: Plot 18, Okhla Industrial Area, Phase II, New Delhi 110020",
        "Seller GSTIN: 07AABCS1234F1Z5",
        "Seller Email: accounts@sharmaprecision.example",
    ):
        pdf.drawString(left, y, line)
        y -= 5 * mm

    y -= 3 * mm
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(left, y, "Buyer: Bharat Auto Components Pvt Ltd")
    y -= 5 * mm
    pdf.setFont("Helvetica", 10)
    for line in (
        "Buyer Address: Plot 42, Pimpri Industrial Estate, Pune 411018",
        "Buyer GSTIN: 27AABCB9876Q1ZV",
        "Buyer Email: procurement@bharatauto.example",
    ):
        pdf.drawString(left, y, line)
        y -= 5 * mm

    y -= 3 * mm
    pdf.line(left, y, width - left, y)
    y -= 7 * mm
    for line in (
        "Invoice Number: INV-2026-0412",
        "Invoice Date: 2026-08-01",
        "Due Date: 2026-09-15",
        "Purchase Order: PO-8841 dated 2026-07-20",
        "Place of Supply: Maharashtra",
    ):
        pdf.setFont("Helvetica", 10)
        pdf.drawString(left, y, line)
        y -= 5.5 * mm

    y -= 3 * mm
    pdf.setFont("Helvetica-Bold", 10)
    pdf.drawString(left, y, "Description")
    pdf.drawString(left + 95 * mm, y, "Qty")
    pdf.drawString(left + 115 * mm, y, "Amount")
    y -= 3 * mm
    pdf.line(left, y, width - left, y)
    y -= 6 * mm
    pdf.setFont("Helvetica", 10)
    pdf.drawString(left, y, "Precision turned components, HSN 8483")
    pdf.drawString(left + 95 * mm, y, "500")
    pdf.drawString(left + 115 * mm, y, "2,50,000")
    y -= 4 * mm
    pdf.line(left, y, width - left, y)
    y -= 8 * mm

    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(left, y, "Invoice Amount: Rs. 2,50,000")
    y -= 6 * mm
    pdf.setFont("Helvetica", 10)
    pdf.drawString(left, y, "Amount in words: Rupees Two Lakh Fifty Thousand only")
    y -= 6 * mm
    pdf.drawString(left, y, "Currency: INR")
    y -= 8 * mm

    pdf.setFont("Helvetica-Bold", 10)
    pdf.drawString(left, y, "Written Agreement: Yes")
    y -= 5 * mm
    pdf.setFont("Helvetica", 10)
    pdf.drawString(
        left,
        y,
        "Agreement Reference: Supply Agreement dated 2026-04-01, payment within 45 days of invoice.",
    )
    y -= 6 * mm
    pdf.drawString(
        left,
        y,
        "Goods delivered and accepted on the invoice date. Delivery challan DC-0412 enclosed.",
    )
    y -= 10 * mm
    pdf.setFont("Helvetica", 9)
    pdf.drawString(left, y, "Bank: HDFC Bank, Okhla Branch  |  A/C 50100123456789  |  IFSC HDFC0000123")
    y -= 5 * mm
    pdf.drawString(left, y, "This is a computer-generated sample invoice for the MSME ODR API test.")

    pdf.showPage()
    pdf.save()
    print(f"Wrote {OUTPUT}")


if __name__ == "__main__":
    main()
