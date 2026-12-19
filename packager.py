from io import BytesIO
from pathlib import Path
import re
import tempfile
import zipfile
from bs4 import BeautifulSoup
import mammoth
from PIL import Image

MAX_IMG_BYTES = 1 * 1024 * 1024
MAX_ZIP_BYTES = 4 * 1024 * 1024
MAX_SIDE_PX = 750


def _normalize_image(img_bytes: bytes, idx: int, out_dir: Path) -> tuple[str, dict]:
    info = {"original": f"img_{idx}", "final": None, "status": "ok"}
    try:
        im = Image.open(BytesIO(img_bytes))
    except Exception as exc:
        info["status"] = f"erro ao abrir imagem: {exc}"
        return "", info

    if im.format == "GIF":
        ext = "gif"
        out_name = f"fig_{idx}.{ext}"
        out_path = out_dir / out_name
        out_path.write_bytes(img_bytes)
    else:
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
            im = Image.alpha_composite(bg, im).convert("RGB")
        elif im.mode != "RGB":
            im = im.convert("RGB")

        w, h = im.size
        if max(w, h) > MAX_SIDE_PX:
            scale = MAX_SIDE_PX / max(w, h)
            im = im.resize(
                (max(1, int(w * scale)), max(1, int(h * scale))),
                Image.Resampling.LANCZOS,
            )

        out_name = f"fig_{idx}.jpg"
        out_path = out_dir / out_name
        quality = 88
        im.save(out_path, format="JPEG", quality=quality, optimize=True)
        while out_path.stat().st_size > MAX_IMG_BYTES and quality > 45:
            quality -= 8
            im.save(out_path, format="JPEG", quality=quality, optimize=True)

    size_kb = out_path.stat().st_size / 1024
    info["final"] = out_name
    info["size_kb"] = round(size_kb, 1)
    if out_path.stat().st_size > MAX_IMG_BYTES:
        info["status"] = "alerta: acima de 1 MB"
    return out_name, info


def build_marcalyc_zip(docx_bytes: bytes, title_hint: str = "artigo") -> tuple[bytes, dict]:
    report = {
        "images": [],
        "warnings": [],
        "zip_size_mb": 0.0,
        "tables_count": 0,
    }

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        media_items: list[tuple[str, bytes]] = []
        counter = {"n": 0}

        def convert_image(image):
            counter["n"] += 1
            idx = counter["n"]
            with image.open() as image_bytes:
                raw = image_bytes.read()
            filename, img_report = _normalize_image(raw, idx, tmp_dir)
            report["images"].append(img_report)
            if filename:
                media_items.append((filename, (tmp_dir / filename).read_bytes()))
                return {"src": filename}
            return {"src": ""}

        result = mammoth.convert_to_html(
            BytesIO(docx_bytes),
            convert_image=mammoth.images.img_element(convert_image),
        )
        for msg in result.messages:
            report["warnings"].append(f"Mammoth: {msg.message}")

        soup = BeautifulSoup(result.value, "html.parser")
        report["tables_count"] = len(soup.find_all("table"))

        body_html = soup.prettify()
        text_only = soup.get_text(" ")
        if re.search(r"[<>]", text_only):
            report["warnings"].append("Caracteres '<' ou '>' detectados no texto.")

        html_doc = (
            '<!DOCTYPE html>\n<html lang="pt">\n<head>\n'
            '<meta charset="utf-8">\n'
            f"<title>{title_hint}</title>\n"
            "</head>\n<body>\n"
            f"{body_html}\n"
            "</body>\n</html>\n"
        ).encode("utf-8")

        zip_buf = BytesIO()
        with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("index.html", html_doc)
            for fname, fbytes in media_items:
                zf.writestr(fname, fbytes)

        zip_bytes = zip_buf.getvalue()
        zip_mb = len(zip_bytes) / (1024 * 1024)
        report["zip_size_mb"] = round(zip_mb, 2)
        if zip_mb > (MAX_ZIP_BYTES / (1024 * 1024)):
            report["warnings"].append(f"ZIP excede 4 MB ({zip_mb:.2f} MB).")

        return zip_bytes, report
