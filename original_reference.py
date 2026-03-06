"""
ETIQUETAS DETECTOR - Enviagora
==================================================================
Servidor web local com drag & drop + export XLSX.

Como rodar (Python 3.12 recomendado):
  pip install fastapi uvicorn python-multipart pdfplumber pandas openpyxl
  uvicorn etiquetas_detector_v3_enviagora_com_fake:app --host 127.0.0.1 --port 8000

Abra:
  http://127.0.0.1:8000/
"""

from __future__ import annotations

import io
import re
import uuid
from dataclasses import dataclass, asdict
from datetime import datetime
from typing import List, Optional, Tuple, Dict

import pdfplumber
from PIL import Image

# Decoder de QR/Barcode (sem OCR)
try:
    import cv2  # type: ignore
except Exception:
    cv2 = None

try:
    from pyzbar.pyzbar import decode as zbar_decode  # type: ignore
except Exception:
    zbar_decode = None

import asyncio
import pandas as pd
from fastapi import FastAPI, UploadFile, File
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse


# =========================
# Modelos / Resultado
# =========================

@dataclass
class DetectionResult:
    arquivo: str
    transportadora: str
    codigo_rastreio: Optional[str]
    num_nf: Optional[str]
    chave_acesso_nf: Optional[str]
    score: int


# =========================
# Padrões / Regex
# =========================

RE_NF_KEY_44 = re.compile(r"\b\d{44}\b")  # chave NF-e
RE_NF_CURTA = re.compile(r"\bNF:\s*0?\d{3,6}\b", re.IGNORECASE)

RE_TRACKING: Dict[str, re.Pattern] = {
    # iMile: 33200 + 8 dígitos = 13
    "iMile": re.compile(r"\b33200\d{8}\b"),
    # Jadlog: exemplo (ajuste se necessário)
    "Jadlog": re.compile(r"\b139099\d{8}\b"),
    # J&T: 15 dígitos (2 padrões)
    "J&T": re.compile(r"\b(?:999880\d{9}|888030\d{9})\b"),
    # Correios: AA000000000BR (com ou sem espaços)
    "Correios": re.compile(r"\b[A-Z]{2}\s?\d{3}\s?\d{3}\s?\d{3}\s?BR\b"),
    # Shopee: BR...
    "Shopee": re.compile(r"\bBR\d{12,20}[A-Z]?\b"),
    # Shein
    "Shein_ref": re.compile(r"\bGC\d{16,}\b"),
    "Shein_num": re.compile(r"\b\d{13,14}\b"),
    # Mercado Livre: 11 dígitos (só usar com keywords fortes)
    "ML_11": re.compile(r"\b\d{11}\b"),
    # Amazon
    "Amazon_TBR": re.compile(r"\bTBR\d{6,}\b"),
    # FM: alfanumérico grande
    "FM_alnum": re.compile(r"\b[A-Z0-9]{15,}\b"),
}

KEYWORDS: Dict[str, List[str]] = {
    "iMile": [r"www\.imile\.com", r"\bD2D\b", r"\bPICK\s*UP\b", r"\bN[°o]\s*de\s*Ref\b"],
    "Jadlog": [r"\bJADLOG\b", r"\bJADLOG-DPD\b", r"\bDPD\b"],
    "J&T": [r"\bJET\b", r"\bREMETENTE\b", r"\bDESTINAT[ÁA]RIO\b"],
    "Correios": [r"\bSEDEX\b", r"\bPAC\b", r"\bCorreios\b", r"\bContrato:\b"],
    "Mercado Livre": [r"\bDespachar:\b", r"\bVenda:\b", r"\bSSP\d+\b", r"\bXSP\d+\b", r"\bMEL\d+\b"],
    "Shopee": [r"\bDANFE\s+SIMPLIFICAD[OA]\b", r"\bETIQUETA\b", r"\bSOC\b", r"\bSPX\b", r"SHOPEE\s+XPRESS"],
    "Shein": [r"\bPUDO\b", r"\bRef\.No\b", r"\bPGK\b", r"\bSHEIN\b"],
    "FM": [r"\bFM\s+TRANSPORTES\b", r"\bPowered by TCPDF\b", r"\bProtocolo\b", r"\bCNPJ\b"],
    "Amazon": [r"\bAMZL\b", r"\bPickup ID:\s*AMZL\b", r"\bOrder ID:\b", r"\bAmazon\b"],
}

# Tokens típicos dos PDFs fake enviados (layout genérico / campos de formulário)
FAKE_CORE = [
    "pedido:",
    "contrato:",
    "volume: 1/1",
]
FAKE_MARKERS = [
    "recebedor:",
    "assinatura:",
    "documento:",
    "nº loja virtual",
    "loja virtual:",
    "destinatário",
    "destinatario",
]

def _normalize(text: str) -> str:
    text = text.replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    return text


def extract_text_from_pdf_bytes(pdf_bytes: bytes, max_pages: int = 2) -> str:
    """
    Extrai texto via pdfplumber. Se vier vazio (PDF imagem), tenta extrair dados SEM OCR
    decodificando QR Code / códigos de barras a partir de uma renderização da página.
    """
    # 1) Texto normal
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            pages = pdf.pages[:max_pages]
            chunks = []
            for p in pages:
                chunks.append(p.extract_text() or "")
            text = _normalize("\n".join(chunks))
    except Exception:
        text = ""

    # Se já tem texto suficiente, retorna
    if len((text or "").strip()) >= 20:
        return text

    # 2) Fallback: PDF imagem -> decodificar QR / barcode (sem OCR)
    decoded_parts: List[str] = []
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            if not pdf.pages:
                return text or ""
            page = pdf.pages[0]

            # Renderiza página como imagem (melhor resolução ajuda a decodificar)
            pil_img = page.to_image(resolution=220).original
            if getattr(pil_img, "mode", None) != "RGB":
                pil_img = pil_img.convert("RGB")

            # 2.1) OpenCV: QR Code
            if cv2 is not None:
                import numpy as np
                img_np = np.array(pil_img)
                detector = cv2.QRCodeDetector()

                if hasattr(detector, "detectAndDecodeMulti"):
                    ok, decoded, _points, _ = detector.detectAndDecodeMulti(img_np)
                    if ok and decoded:
                        for s in decoded:
                            if s:
                                decoded_parts.append(s)
                else:
                    s, _points, _ = detector.detectAndDecode(img_np)
                    if s:
                        decoded_parts.append(s)

            # 2.2) pyzbar: barcode 1D + QR (opcional, se instalado)
            if zbar_decode is not None:
                for obj in zbar_decode(pil_img):
                    try:
                        s = obj.data.decode("utf-8", errors="ignore")
                    except Exception:
                        s = ""
                    if s:
                        decoded_parts.append(s)
    except Exception:
        pass

    decoded_parts = [p.strip() for p in decoded_parts if p and p.strip()]
    if decoded_parts:
        joined = "\n".join(decoded_parts)
        combined = (text or "").strip()
        if combined:
            return _normalize(combined + "\n" + joined)
        return _normalize(joined)

    return text or ""


def find_nf_key_44(text: str) -> Optional[str]:
    m = RE_NF_KEY_44.search(text)
    return m.group(0) if m else None


def _compact(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def _match(regex: re.Pattern, text: str) -> Optional[str]:
    m = regex.search(text)
    return _compact(m.group(0)) if m else None


# =========================
# Detecção de etiqueta fake
# =========================

def _has_real_markers(text: str) -> bool:
    """
    Exceções: se existirem marcadores fortes de etiqueta oficial, não classificar como fake.
    (Isso reduz falsos positivos em etiquetas reais que também possuem campos "Pedido/Contrato/Volume".)
    """
    t = (text or "").lower()

    # Correios oficial: rastreio AA...BR + SEDEX/PAC
    cor = bool(RE_TRACKING["Correios"].search(text or ""))
    if cor and ("sedex" in t or re.search(r"\bpac\b", t) or "correios" in t):
        return True

    # J&T oficial: costuma ter "JET" junto do rastreio 999880...
    jt = bool(RE_TRACKING["J&T"].search(text or ""))
    if jt and "jet" in t:
        return True

    # Shopee oficial: "DANFE SIMPLIFICADA" ou "SOC"
    if re.search(r"danfe\s+simplificad", t) or "soc" in t:
        return True

    # Shein oficial
    if "shein" in t or "pudo" in t or "pgk" in t:
        return True

    # iMile oficial
    if "imile" in t or "www.imile.com" in t or "d2d" in t:
        return True

    # Mercado Livre oficial
    if re.search(r"\bssp\d+\b", t) or re.search(r"\bxsp\d+\b", t) or "mercado livre" in t or "venda:" in t or "despachar:" in t or re.search(r"\bmel\d+\b", t):
        return True

    # Amazon oficial
    if "amzl" in t or "order id" in t:
        return True

    return False


def is_fake_label(text: str) -> Tuple[bool, str, int]:
    """
    Retorna (is_fake, metodo, score_fake).

    Regras baseadas nos PDFs fake enviados:
      - "Powered by TCPDF" => fake forte (gerado)
      - Layout genérico com núcleo (Pedido/Contrato/Volume) + marcadores (Loja Virtual/Recebedor/Assinatura/Documento/Destinatário)
      - Possui exceções para não marcar como fake se houver marcador forte de etiqueta oficial.
    """
    t = (text or "").lower()

    # 1) Assinatura TCPDF (forte)
    if "powered by tcpdf" in t:
        # ainda assim, se tiver marcadores muito fortes de oficial, preferimos oficial
        if _has_real_markers(text):
            return False, "not-fake:tcpdf+real", 0
        return True, "fake:tcpdf", 100

    # 2) Núcleo
    core_ok = all(tok in t for tok in FAKE_CORE)
    if not core_ok:
        return False, "not-fake", 0

    # 3) Marcadores extras
    hits = sum(1 for tok in FAKE_MARKERS if tok in t)

    # NF curta aumenta confiança de fake
    nf_curta = bool(RE_NF_CURTA.search(text or ""))

    score_fake = hits * 2 + (3 if nf_curta else 0)

    # Se houver evidência forte de etiqueta oficial, não marcar como fake
    if _has_real_markers(text):
        return False, f"not-fake:real-markers(hits={hits})", score_fake

    # Limiar: esse bloco pega o template mesmo quando há números que parecem rastreio
    if hits >= 2 and score_fake >= 4:
        return True, f"fake:template(hits={hits})", min(99, score_fake)

    return False, "not-fake", score_fake


# =========================
# Detecção principal
# =========================

def detect_transportadora_and_fields(text: str) -> Tuple[str, Optional[str], Optional[str], int]:
    # 0) Anti-fake (prioridade máxima)
    fake, fake_method, _fake_score = is_fake_label(text)
    if fake:
        return ("Etiqueta Fake", None, None, 100)

    score: Dict[str, int] = {k: 0 for k in KEYWORDS.keys()}
    method_bits: Dict[str, List[str]] = {k: [] for k in KEYWORDS.keys()}
    tracking_hits: Dict[str, Optional[str]] = {k: None for k in KEYWORDS.keys()}

    # 1) Keywords
    for carrier, patterns in KEYWORDS.items():
        for pat in patterns:
            if re.search(pat, text, flags=re.IGNORECASE):
                score[carrier] += 2
                method_bits[carrier].append(f"kw:{pat}")

    # 2) Tracking patterns (forte)
    im = _match(RE_TRACKING["iMile"], text)
    if im:
        score["iMile"] += 7
        tracking_hits["iMile"] = im
        method_bits["iMile"].append("re:33200")

    jad = _match(RE_TRACKING["Jadlog"], text)
    if jad:
        score["Jadlog"] += 7
        tracking_hits["Jadlog"] = jad
        method_bits["Jadlog"].append("re:139099")

    jt = _match(RE_TRACKING["J&T"], text)
    if jt:
        score["J&T"] += 7
        tracking_hits["J&T"] = jt
        method_bits["J&T"].append("re:999880/888030")

    cor = _match(RE_TRACKING["Correios"], text)
    if cor:
        score["Correios"] += 7
        tracking_hits["Correios"] = cor
        method_bits["Correios"].append("re:AA...BR")

    sh = _match(RE_TRACKING["Shopee"], text)
    if sh:
        score["Shopee"] += 6
        tracking_hits["Shopee"] = sh
        method_bits["Shopee"].append("re:BR...")

    # Boost estrutural Shopee (DANFE + chave 44 + SOC)
    if re.search(r"danfe\s+simplificad", (text or ""), flags=re.IGNORECASE):
        score["Shopee"] += 3
        method_bits["Shopee"].append("struct:danfe")
    if re.search(r"\b\d{44}\b", (text or "")) or re.search(r"chave\s+de\s+acesso", (text or ""), flags=re.IGNORECASE):
        score["Shopee"] += 2
        method_bits["Shopee"].append("struct:nf44")
    if re.search(r"\bSOC\b", (text or ""), flags=re.IGNORECASE):
        score["Shopee"] += 2
        method_bits["Shopee"].append("struct:soc")

    # Shein GC...
    gc = _match(RE_TRACKING["Shein_ref"], text)
    if gc and re.search(r"\bPUDO\b|\bSHEIN\b|\bPGK\b", text, flags=re.IGNORECASE):
        score["Shein"] += 7
        tracking_hits["Shein"] = gc
        method_bits["Shein"].append("re:GC...")

    # Shein fallback num (somente se keywords de Shein presentes)
    if not tracking_hits["Shein"]:
        sn = _match(RE_TRACKING["Shein_num"], text)
        if sn and re.search(r"\bPUDO\b|\bSHEIN\b|\bPGK\b", text, flags=re.IGNORECASE):
            score["Shein"] += 5
            tracking_hits["Shein"] = sn
            method_bits["Shein"].append("re:13/14d")

    # Amazon
    tbr = _match(RE_TRACKING["Amazon_TBR"], text)
    if tbr:
        score["Amazon"] += 7
        tracking_hits["Amazon"] = tbr
        method_bits["Amazon"].append("re:TBR...")

    # ML: 11 dígitos somente com sinais fortes de ML
    ml = _match(RE_TRACKING["ML_11"], text)
    if ml and re.search(r"\bSSP\d+\b|\bXSP\d+\b|\bVenda:\b|\bDespachar:\b|\bMEL\d+\b", text, flags=re.IGNORECASE):
        score["Mercado Livre"] += 6
        tracking_hits["Mercado Livre"] = ml
        method_bits["Mercado Livre"].append("re:11d+ML")

    # FM: alfanumérico + keyword FM TRANSPORTES (evita pegar chave NF como rastreio)
    nf44 = find_nf_key_44(text)
    fm = _match(RE_TRACKING["FM_alnum"], text)
    if fm and fm != nf44 and re.search(r"\bFM\s+TRANSPORTES\b", text, flags=re.IGNORECASE):
        score["FM"] += 7
        tracking_hits["FM"] = fm
        method_bits["FM"].append("re:alnum15+FM")

    # 3) Decide
    best_carrier = max(score.items(), key=lambda kv: kv[1])[0]
    best_score = score[best_carrier]

    if best_score < 4:
        return ("Desconhecida", None, None, best_score)

    tracking = tracking_hits.get(best_carrier)

    # 4) Pedido / Ref
    # (desativado: mantemos a coluna, mas não extraímos mais nada)
    num_nf = None
    return (best_carrier, tracking, num_nf, best_score)


# =========================
# FastAPI app + UI
# =========================

app = FastAPI(title="Detector de Etiquetas - Enviagora)")
SESSION_ID = str(uuid.uuid4())
ROWS: List[DetectionResult] = []

# =========================
# Progresso de processamento
# =========================
TOTAL_FILES = 0
PROCESSED_FILES = 0


INDEX_HTML = """
<!doctype html>
<html lang="pt-br">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>Detector de Etiquetas</title>
  <style>
    body { font-family: Arial, sans-serif; margin: 24px; }
    .box {
      border: 2px dashed #4A5452;
      border-radius: 10px;
      padding: 28px;
      text-align: center;
      cursor: pointer;
      user-select: none;
    }
    .box.dragover { border-color: #C4FF57; background: #EEF6F2; }
    .row { display: flex; gap: 10px; flex-wrap: wrap; margin-top: 16px; align-items: center; }
    button {
      padding: 10px 14px;
      border: 1px solid #4A5452;
      border-radius: 8px;
      background: #4A5452;
      color: #C4FF57;
      cursor: pointer;
    }
    button.secondary { background: #EEF6F2; color: #4A5452; }
    table { border-collapse: collapse; width: 100%; margin-top: 16px; }
    th, td { border: 1px solid #d9e2df; padding: 8px; font-size: 14px; }
    th { background: #4A5452; color: #C4FF57; text-align: left; }
    .muted { color: #4A5452; font-size: 13px; }
    .status { margin-top: 12px; }
    .pill { display: inline-block; padding: 3px 8px; border-radius: 999px; background:#C4FF57; color:#4A5452; font-size:12px; }
  </style>
</head>
<body>
  <h2 style="text-align:center;">Detector de Etiquetas de Transporte (PDF) - Enviagora</h2>
  <div class="muted">
    Exporta XLSX com: transportadora + rastreio + Número da NF + chave de acesso da NF (44 dígitos).
    <br/>⚠️ Se detectar padrão de etiqueta inválida, a linha será marcada como <b>Etiqueta Fake</b>.
  </div>

  <div id="drop" class="box" style="margin-top: 14px;">
    <strong>Arraste os PDFs aqui</strong><br/>
    <span class="muted">ou clique para selecionar</span>
    <input id="file" type="file" accept="application/pdf" multiple style="display:none"/>
  </div>

  <div class="row">
    <button onclick="downloadXlsx()">Baixar XLSX</button>
    <button class="secondary" onclick="clearAll()">Limpar sessão</button>
    <span class="pill" id="count">0 arquivos processados</span>
  </div>

  <div class="status" id="status"></div>

  <div style="margin-top:14px;">
    <div style="background:#d9e2df; border-radius:8px; height:18px; width:100%;">
      <div id="bar" style="height:18px; width:0%; background:#C4FF57; border-radius:8px; transition: width 0.3s ease;"></div>
    </div>
    <div id="barText" class="muted" style="margin-top:4px;">0%</div>
  </div>


  <table id="tbl" style="display:none">
    <thead>
      <tr>
        <th>Arquivo</th>
        <th>Transportadora</th>
        <th>Código rastreio</th>
        <th>Num_NF</th>
        <th>Chave NF (44)</th>
        <th>Score</th>
        
      </tr>
    </thead>
    <tbody id="tbody"></tbody>
  </table>

<script>
const drop = document.getElementById('drop');
const fileInput = document.getElementById('file');
const statusEl = document.getElementById('status');
const tbody = document.getElementById('tbody');
const tbl = document.getElementById('tbl');
const countEl = document.getElementById('count');

drop.addEventListener('click', () => fileInput.click());

drop.addEventListener('dragover', (e) => {
  e.preventDefault();
  drop.classList.add('dragover');
});
drop.addEventListener('dragleave', () => drop.classList.remove('dragover'));
drop.addEventListener('drop', async (e) => {
  e.preventDefault();
  drop.classList.remove('dragover');
  const files = [...e.dataTransfer.files].filter(f => f.type === 'application/pdf' || f.name.toLowerCase().endsWith('.pdf'));
  if (!files.length) return;
  await upload(files);
});

fileInput.addEventListener('change', async (e) => {
  const files = [...e.target.files];
  if (!files.length) return;
  await upload(files);
  fileInput.value = "";
});

function setStatus(html) { statusEl.innerHTML = html; }

function esc(s) {
  return (s ?? '').toString().replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
}

function renderRows(rows) {
  if (!rows.length) { tbl.style.display = 'none'; tbody.innerHTML = ''; return; }
  tbl.style.display = '';
  tbody.innerHTML = rows.map(r => `
    <tr>
      <td>${esc(r.arquivo)}</td>
      <td>${esc(r.transportadora)}</td>
      <td>${esc(r.codigo_rastreio || '')}</td>
      <td>${esc(r.num_nf || '')}</td>
      <td>${esc(r.chave_acesso_nf || '')}</td>
      <td>${esc(r.score)}</td>
      
    </tr>
  `).join('');
}

async function refresh() {
  const res = await fetch('/status');
  const data = await res.json();
  renderRows(data.rows);
  countEl.textContent = `${data.rows.length} arquivos processados`;
}


async function pollProgress() {
  const res = await fetch('/progress');
  const data = await res.json();
  const bar = document.getElementById('bar');
  const barText = document.getElementById('barText');
  bar.style.width = data.percent + '%';
  barText.textContent = `${data.percent}% (${data.processed} / ${data.total})`;
  if (data.percent < 100) {
    setTimeout(pollProgress, 300);
  }
}

async function upload(files) {
  setStatus(`<div class="muted">Enviando ${files.length} arquivo(s)...</div>`);
  const form = new FormData();
  files.forEach(f => form.append('files', f));
  pollProgress();
  const res = await fetch('/upload', { method: 'POST', body: form });
  const data = await res.json();
  if (!res.ok) {
    setStatus(`<div style="color:#8B0000"><b>Erro:</b> ${esc(data.detail || 'falha')}</div>`);
    return;
  }
  setStatus(`<div>Processado: <b>${data.processed}</b> arquivo(s).</div>`);
  await refresh();
  
}

function downloadXlsx() { window.location.href = '/export.xlsx'; }

async function clearAll() {
  await fetch('/clear', { method: 'POST' });
  setStatus(`<div class="muted">Sessão limpa.</div>`);
  await refresh();
  
}

refresh();
</script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def index():
    return HTMLResponse(INDEX_HTML)


@app.get("/status")
def status():
    return JSONResponse({
        "session_id": SESSION_ID,
        "rows": [asdict(r) for r in ROWS],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    })


@app.post("/clear")
def clear():
    global TOTAL_FILES, PROCESSED_FILES
    ROWS.clear()
    TOTAL_FILES = 0
    PROCESSED_FILES = 0
    return JSONResponse({"ok": True})



@app.get("/progress")
def progress():
    percent = 0
    if TOTAL_FILES > 0:
        percent = int((PROCESSED_FILES / TOTAL_FILES) * 100)
    return JSONResponse({
        "total": TOTAL_FILES,
        "processed": PROCESSED_FILES,
        "percent": percent
    })

@app.post("/upload")
async def upload(files: List[UploadFile] = File(...)):
    global TOTAL_FILES, PROCESSED_FILES
    TOTAL_FILES = len(files)
    PROCESSED_FILES = 0
    processed = 0
    for f in files:
        if not f.filename.lower().endswith(".pdf"):
            continue

        pdf_bytes = await f.read()
        text = extract_text_from_pdf_bytes(pdf_bytes)
        nf_key_44 = find_nf_key_44(text)

        carrier, tracking, num_nf, sc = detect_transportadora_and_fields(text)
        # Extrair número DANFE (nNF) da chave 44 dígitos
        if nf_key_44 and len(nf_key_44) == 44:
            num_nf = nf_key_44[25:34]

        ROWS.append(DetectionResult(
            arquivo=f.filename,
            transportadora=carrier,
            codigo_rastreio=tracking,
            num_nf=num_nf,
            chave_acesso_nf=nf_key_44,
            score=sc,
        ))
        processed += 1
        PROCESSED_FILES += 1
        await asyncio.sleep(0)

    return JSONResponse({"ok": True, "processed": processed})


@app.get("/export.xlsx")
def export_xlsx():
    df = pd.DataFrame([{
        "arquivo": r.arquivo,
        "transportadora": r.transportadora,
        "codigo_rastreio": r.codigo_rastreio,
        "num_nf": r.num_nf,
        "chave_acesso_nf": r.chave_acesso_nf,
        
        "score": r.score,
    } for r in ROWS])

    if df.empty:
        df = pd.DataFrame(columns=[
            "arquivo", "transportadora", "codigo_rastreio", "num_nf", "chave_acesso_nf", "score"
        ])

    out = io.BytesIO()
    with pd.ExcelWriter(out, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="etiquetas")
    out.seek(0)

    filename = f"etiquetas_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    return StreamingResponse(out, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers=headers)


if __name__ == "__main__":
    import threading
    import webbrowser
    import uvicorn

    def open_browser():
        webbrowser.open("http://127.0.0.1:8000")

    threading.Timer(1.5, open_browser).start()

    uvicorn.run(
        app,
        host="127.0.0.1",
        port=8000,
        log_config=None,
        access_log=False
    )
