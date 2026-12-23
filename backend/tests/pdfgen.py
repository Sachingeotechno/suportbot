"""Minimal PDF writer (Helvetica, one text block per page) for tests and the sample brochure."""


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(pages: list[list[str]]) -> bytes:
    objs: list[bytes] = []
    n_pages = len(pages)
    # 1 catalog, 2 pages, 3 font, then (page, content) pairs
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n_pages))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>".encode())
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for i, lines in enumerate(pages):
        ops = ["BT", "/F1 11 Tf", "14 TL", "50 760 Td"] + [f"({_esc(l)}) Tj T*" for l in lines] + ["ET"]
        stream = "\n".join(ops).encode("latin-1")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>".encode())
        objs.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


HEADER = "City Care Hospital - Patient Brochure"

BROCHURE_PAGES = [
    [
        HEADER,
        "Welcome to City Care Hospital, Sector 12, Patna.",
        "Departments: OPD (General Medicine), Cardiology, Orthopaedics, General Surgery,",
        "Paediatrics and a 24x7 Emergency.",
        "",
        "OPD timings are 9:00 AM to 2:00 PM, Monday to Saturday. The OPD is on the ground floor, counter 3.",
        "The OPD consultation fee is Rs. 100. Please bring a photo ID to every visit.",
        "Page 1",
    ],
    [
        HEADER,
        "Surgery process: every planned operation starts with a consultation in the General Surgery OPD.",
        "The surgeon then advises tests and fixes the operation date.",
        "The admission desk is on the ground floor next to the pharmacy.",
        "Visiting hours for admitted patients are 4:00 PM to 7:00 PM daily. Only two visitors per patient.",
        "Page 2",
    ],
    [
        HEADER,
        "Insurance: we accept Ayushman Bharat (PM-JAY) cards and most private insurers. Visit the TPA desk.",
        "Emergency: the emergency ward is open 24x7. For an ambulance call 108.",
        "Pharmacy is open 24x7 on the ground floor.",
        "Page 3",
    ],
]


def brochure_pdf() -> bytes:
    return make_pdf(BROCHURE_PAGES)
