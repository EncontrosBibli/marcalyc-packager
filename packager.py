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

STYLE_MAP = "\n".join([
    "p[style-name='Ttulo'] => h1:fresh",
    "p[style-name='Title'] => h1:fresh",
    "p[style-name='TtuloResumo'] => h2:fresh",
    "p[style-name='Ttulo1'] => h2:fresh",
    "p[style-name='Heading 1'] => h2:fresh",
    "p[style-name='Ttulo2'] => h3:fresh",
    "p[style-name='Heading 2'] => h3:fresh",
    "p[style-name='TtuloSecundri'] => h3:fresh",
    "p[style-name='Legenda'] => p.legenda:fresh",
    "b => strong",
])

KNOWN_SECTIONS = {
    "resumo",
    "abstract",
    "introdução",
    "introducao",
    "referencial teórico",
    "referencial teorico",
    "revisão de literatura",
    "revisao de literatura",
    "metodologia",
    "métodos",
    "metodos",
    "procedimentos metodológicos",
    "procedimentos metodologicos",
    "resultados",
    "discussão",
    "discussao",
    "resultados e discussão",
    "resultados e discussao",
    "análise e discussão",
    "analise e discussao",
    "considerações finais",
    "consideracoes finais",
    "conclusões",
    "conclusoes",
    "referências",
    "referencias",
    "notas",
    "agradecimentos",
    "apêndice",
    "apendice",
    "anexo",
}

CAPTION_PREFIX_RE = re.compile(
    r"^(figura|quadro|tabela|gráfico|grafico|foto|imagem|fonte|apêndice|apendice|anexo)\s*\d*",
    re.IGNORECASE,
)
NUM_LEVEL_1_RE = re.compile(r"^(\d+|[IVX]+)[.)]\s+\S+")
NUM_LEVEL_2_RE = re.compile(r"^\d+\.\d+\s+\S+")
NUM_LEVEL_3_RE = re.compile(r"^\d+\.\d+\.\d+\s+\S+")


def _wrap_in_strong(soup: BeautifulSoup, tag) -> None:
    if tag.find("strong"):
        return
    strong = soup.new_tag("strong")
    for child in list(tag.contents):
        strong.append(child.extract())
    tag.append(strong)


def _detect_heading_tag(text: str, has_strong_only: bool) -> str | None:
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned or len(cleaned) > 120:
        return None
    if CAPTION_PREFIX_RE.match(cleaned):
        return None

    lower_no_num = re.sub(r"^(\d+(\.\d+)*|[IVX]+)[.)-]?\s*", "", cleaned).lower()
    if lower_no_num in KNOWN_SECTIONS:
        return "h2"

    if NUM_LEVEL_3_RE.match(cleaned):
        return "h4"
    if NUM_LEVEL_2_RE.match(cleaned):
        return "h3"
    if NUM_LEVEL_1_RE.match(cleaned) and not cleaned.endswith("."):
        return "h2"

    # Texto curto em CAIXA ALTA sem ponto final (comum em seções escritas como texto corrido)
    letters = [c for c in cleaned if c.isalpha()]
    if letters and not cleaned.endswith(".") and len(cleaned) <= 85:
        upper_ratio = sum(1 for c in letters if c.isupper()) / len(letters)
        if upper_ratio >= 0.85 and len(cleaned.split()) <= 10:
            return "h2"

    # Parágrafo curto inteiramente em negrito sem ponto final
    if has_strong_only and not cleaned.endswith((".", ":", ";")) and len(cleaned.split()) <= 12:
        return "h3"

    return None


def _normalize_image(img_bytes: bytes, idx: int, out_dir: Path) -> tuple[str, dict]:
    info = {"original": f"img_{idx}", "final": None, "status": "ok"}
    try:
        im = Image.open(BytesIO(img_bytes))
    except Exception as exc:
        info["status"] = f"erro ao abrir imagem: {exc}"
        return "", info

    if im.format == "GIF":
        out_name = f"fig_{idx}.gif"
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

    info["final"] = out_name
    info["size_kb"] = round(out_path.stat().st_size / 1024, 1)
    if out_path.stat().st_size > MAX_IMG_BYTES:
        info["status"] = "alerta: acima de 1 MB"
    return out_name, info


def build_marcalyc_zip(docx_bytes: bytes, title_hint: str = "artigo") -> tuple[bytes, dict]:
    report = {
        "images": [],
        "warnings": [],
        "zip_size_mb": 0.0,
        "tables_count": 0,
        "sections_count": 0,
        "auto_promoted_sections": 0,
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
            style_map=STYLE_MAP,
            convert_image=mammoth.images.img_element(convert_image),
        )
        for msg in result.messages:
            report["warnings"].append(f"Mammoth: {msg.message}")

        soup = BeautifulSoup(result.value, "html.parser")

        # Promove automaticamente parágrafos que seguem padrões de seção
        for p in soup.find_all("p"):
            if p.find_parent(["table", "blockquote"]):
                continue
            txt = p.get_text(" ", strip=True)
            if not txt:
                continue
            strong_text = "".join(s.get_text(" ", strip=True) for s in p.find_all("strong"))
            has_strong_only = bool(strong_text) and len(strong_text) >= 0.85 * len(txt)
            target_tag = _detect_heading_tag(txt, has_strong_only)
            if target_tag:
                p.name = target_tag
                _wrap_in_strong(soup, p)
                report["auto_promoted_sections"] += 1

        headings = soup.find_all(["h1", "h2", "h3", "h4"])
        report["sections_count"] = len(headings)

        numbered_headings = 0
        for h in headings:
            text = h.get_text(" ", strip=True)
            if re.match(r"^(\d+(\.\d+)*|[IVX]+)[.)-]?\s+", text):
                numbered_headings += 1
            _wrap_in_strong(soup, h)

        if headings and numbered_headings == 0:
            report["warnings"].append(
                "As seções foram reconhecidas, mas não há numeração explícita no texto original."
            )

        report["tables_count"] = len(soup.find_all("table"))
        text_only = soup.get_text(" ")
        if re.search(r"[<>]", text_only):
            report["warnings"].append("Caracteres '<' ou '>' detectados no texto.")

        body_html = soup.prettify()
        html_doc = (
            '<!DOCTYPE html>\n<html lang="pt">\n<head>\n'
            '<meta charset="utf-8">\n'
            f"<title>{title_hint}</title>\n"
            "<style>h1,h2,h3,h4{font-weight:700;margin-top:1.2em;}</style>\n"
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
