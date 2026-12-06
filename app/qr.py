import base64
import io

import qrcode
from qrcode.constants import ERROR_CORRECT_M


def ticket_qr_data_uri(ticket_code: str) -> str:
    """PNG QR code that contains exactly the ticket code, as an inline data URI.

    Inline means there is no public QR URL that anyone could guess.
    """
    qr = qrcode.QRCode(error_correction=ERROR_CORRECT_M, box_size=10, border=3)
    qr.add_data(ticket_code)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
