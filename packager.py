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
    "p[style-name='Ttulo'] => h1.doc-title:fresh",
    "p[style-name='Title'] => h1.doc-title:fresh",
    "p[style-name='TtuloResumo'] => h2.sec-h2:fresh",
    "p[style-name='Ttulo1'] => h2.sec-h2:fresh",
    "p[style-name='Heading 1'] => h2.sec-h2:fresh",
    "p[style-name='Ttulo2'] => h3.sec-h3:fresh",
    "p[style-name='Heading 2'] => h3.sec-h3:fresh",
    "p[style-name='TtuloSecundri'] => h3.sec-h3:fresh",
    "p[style-name='Heading 3'] => h4.sec-h4:fresh",
    "p[style-name='Legenda'] => p.legenda:fresh",
    "b => strong",
])

# Seções principais reconhecidas automaticamente (com ou sem numeração)
MAIN_SECTION_NAMES = {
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
    "seção metodológica",
    "secao metodologica",
    "procedimentos metodológicos",
    "procedimentos metodologicos",
    "resultados",
    "análise dos resultados",
    "analise dos resultados",
    "resultados e discussão",
    "resultados e discussao",
    "discussão",
    "discussao",
    "considerações finais",
    "consideracoes finais",
    "conclusões",
    "conclusoes",
    "referências",
    "referencias",
    "notas",
    "agradecimentos",
}

CAPTION_PREFIX_RE = re.compile(
    r"^(figura|quadro|tabela|gráfico|grafico|foto|imagem|fonte|apêndice|apendice|anexo)\s*\d*",
    re.IGNORECASE,
)
NUM_H4_RE = re.compile(r"^(\d+\.\d+\.\d+)(?:[.)\s-]+|\s+)(.+)$")
NUM_H3_RE = re.compile(r"^(\d+\.\d+)(?:[.)\s-]+|\s+)(.+)$")
NUM_H2_RE = re.compile(r"^(\d+|[IVX]+)[.)](?:\s+)(.+)$")


def _wrap_in_strong(soup: BeautifulSoup, tag) -> None:
    if tag.find("strong"):
        return
    strong = soup.new_tag("strong")
    for child in list(tag.contents):
        strong.append(child.extract())
    tag.append(strong)


def _strip_leading_number_text(tag, prefix_len: int) -> None:
    """Mantém o texto sem duplicar numeração ao renumerar."""
    full = tag.get_text()
    if prefix_len <= 0 or prefix_len >= len(full):
        return
    remainder = full[prefix_len:].lstrip(" .)-–")
    tag.clear()
    tag.append(remainder)


def _normalize_section_key(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip().lower()
    cleaned = re.sub(r"^(\d+(?:\.\d+)*|[IVX]+)[.)\s-]+", "", cleaned)
    return cleaned.strip(" :.-")


def _detect_section_level(text: str, has_strong_only: bool) -> tuple[str | None, str | None]:
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned or len(cleaned) > 140:
        return None, None
    if CAPTION_PREFIX_RE.match(cleaned):
        return None, None

    # 1. Numeração explícita no texto: 1.1.1 / 1.1 / 1.
    m4 = NUM_H4_RE.match(cleaned)
    if m4:
        return "h4", m4.group(1)

    m3 = NUM_H3_RE.match(cleaned)
    if m3:
        return "h3", m3.group(1)

    m2 = NUM_H2_RE.match(cleaned)
    if m2 and not cleaned.endswith("."):
        return "h2", m2.group(1)

    # 2. Nomes canônicos de seções / subseções
    key = _normalize_section_key(cleaned)
    if key in MAIN_SECTION_NAMES:
        return "h2", None

    # 3. Caixa alta curta sem ponto final
    letters = [c for c in cleaned if c.isalpha()]
    if letters and not cleaned.endswith(".") and len(cleaned) <= 95:
        upper_ratio = sum(1 for c in letters if c.isupper()) / len(letters)
        if upper_ratio >= 0.85 and len(cleaned.split()) <= 12:
            return "h2", None

    # 4. Parágrafo curto inteiramente em negrito sem ponto final
    if has_strong_only and not cleaned.endswith((".", ":", ";")) and len(cleaned.split()) <= 14:
        return "h3", None

    return None, None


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
        "sections_outline": [],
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

        # Promove parágrafos soltos que seguem padrões de seção/subseção
        for p in soup.find_all("p"):
            if p.find_parent(["table", "blockquote"]) or "legenda" in (p.get("class") or []):
                continue
            txt = p.get_text(" ", strip=True)
            if not txt:
                continue
            strong_text = "".join(s.get_text(" ", strip=True) for s in p.find_all("strong"))
            has_strong_only = bool(strong_text) and len(strong_text) >= 0.85 * len(txt)
            target_tag, _ = _detect_section_level(txt, has_strong_only)
            if target_tag:
                p.name = target_tag
                p["class"] = [f"sec-{target_tag}"]
                _wrap_in_strong(soup, p)
                report["auto_promoted_sections"] += 1

        # Numeração e hierarquia consistente (h2 -> h3 -> h4) para seções numeradas ou de estilo Word
        h2_num = 0
        h3_num = 0
        h4_num = 0
        headings = soup.find_all(["h2", "h3", "h4"])
        report["sections_count"] = len(headings)

        for h in headings:
            raw_text = re.sub(r"\s+", " ", h.get_text(" ", strip=True)).strip()
            key = _normalize_section_key(raw_text)
            is_fixed_non_numbered = key in {
                "resumo",
                "abstract",
                "referências",
                "referencias",
                "notas",
                "agradecimentos",
            }

            m4 = NUM_H4_RE.match(raw_text)
            m3 = NUM_H3_RE.match(raw_text)
            m2 = NUM_H2_RE.match(raw_text)

            if h.name == "h2":
                if m2 and m2.group(1).isdigit():
                    h2_num = int(m2.group(1))
                    h3_num = 0
                    h4_num = 0
                    label = raw_text
                elif is_fixed_non_numbered:
                    label = raw_text
                else:
                    h2_num += 1
                    h3_num = 0
                    h4_num = 0
                    clean_title = re.sub(r"^(\d+|[IVX]+)[.)\s-]+", "", raw_text).strip()
                    label = f"{h2_num}. {clean_title}"
                    h.clear()
                    h.append(label)
            elif h.name == "h3":
                if m3:
                    parts = [int(x) for x in m3.group(1).split(".")]
                    if len(parts) >= 2:
                        h2_num, h3_num = parts[0], parts[1]
                        h4_num = 0
                    label = raw_text
                else:
                    base = h2_num if h2_num > 0 else 1
                    h3_num += 1
                    h4_num = 0
                    clean_title = re.sub(r"^\d+(?:\.\d+)+[.)\s-]+", "", raw_text).strip()
                    label = f"{base}.{h3_num} {clean_title}"
                    h.clear()
                    h.append(label)
            else:  # h4
                if m4:
                    parts = [int(x) for x in m4.group(1).split(".")]
                    if len(parts) >= 3:
                        h2_num, h3_num, h4_num = parts[0], parts[1], parts[2]
                    label = raw_text
                else:
                    base2 = h2_num if h2_num > 0 else 1
                    base3 = h3_num if h3_num > 0 else 1
                    h4_num += 1
                    clean_title = re.sub(r"^\d+(?:\.\d+)+[.)\s-]+", "", raw_text).strip()
                    label = f"{base2}.{base3}.{h4_num} {clean_title}"
                    h.clear()
                    h.append(label)

            _wrap_in_strong(soup, h)
            report["sections_outline"].append({"tag": h.name, "titulo": h.get_text(" ", strip=True)})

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
