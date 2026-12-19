from pathlib import Path
import streamlit as st
from packager import build_marcalyc_zip

st.set_page_config(page_title="Marcalyc Packager", layout="centered")
st.title("Empacotador para Marcalyc 4.0 (.docx → .ZIP)")
st.caption("Gera index.html em UTF-8 e imagens normalizadas sem reter arquivos no servidor.")

uploaded = st.file_uploader("Envie o artigo em .docx", type=["docx"])

if uploaded is not None:
    stem = Path(uploaded.name).stem
    with st.spinner("Processando artigo e imagens..."):
        zip_bytes, report = build_marcalyc_zip(uploaded.getvalue(), title_hint=stem)

    st.subheader("Resumo da auditoria")
    col1, col2, col3 = st.columns(3)
    col1.metric("Imagens", len(report["images"]))
    col2.metric("Tabelas HTML", report["tables_count"])
    col3.metric("Tamanho do ZIP", f"{report['zip_size_mb']} MB")

    if report["warnings"]:
        st.warning("\n".join(f"• {w}" for w in report["warnings"]))
    else:
        st.success("Nenhum alerta crítico encontrado no pré-empacotamento.")

    if report["images"]:
        st.dataframe(report["images"], use_container_width=True)

    st.download_button(
        label="Baixar pacote .ZIP para o Marcalyc",
        data=zip_bytes,
        file_name=f"{stem}_marcalyc.zip",
        mime="application/zip",
    )
