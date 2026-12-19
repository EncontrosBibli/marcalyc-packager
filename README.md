# Marcalyc Packager (Streamlit)

Ferramenta gratuita em Streamlit para empacotar artigos em `.docx` no formato esperado pelo Marcalyc 4.0 (`index.html` em UTF-8 + imagens normalizadas dentro de um `.zip`).

## Estrutura

- `app.py`: Interface web para upload, auditoria e download do `.zip`.
- `packager.py`: Conversão do `.docx`, normalização de imagens e validações de tamanho.
- `requirements.txt`: Dependências Python.

## Como executar localmente

```bash
pip install -r requirements.txt
streamlit run app.py
```

## Deploy gratuito

Envie esta pasta para um repositório no GitHub e conecte no Streamlit Community Cloud apontando para `app.py`.
