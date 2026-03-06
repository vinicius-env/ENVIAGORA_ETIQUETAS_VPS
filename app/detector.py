from __future__ import annotations

import io
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Optional, Dict, List, Tuple

import pdfplumber

try:
    import pypdfium2 as pdfium  # type: ignore
except Exception:  # pragma: no cover
    pdfium = None

try:
    import cv2  # type: ignore
except Exception:  # pragma: no cover
    cv2 = None

try:
    from pyzbar.pyzbar import decode as zbar_decode  # type: ignore
except Exception:  # pragma: no cover
    zbar_decode = None

RE_NF_KEY_44 = re.compile(r"\b\d{44}\b")
RE_NF_CURTA = re.compile(r"\bNF:\s*0?\d{3,6}\b", re.IGNORECASE)

RE_TRACKING: Dict[str, re.Pattern] = {
    "iMile": re.compile(r"\b33200\d{8}\b"),
    "Jadlog": re.compile(r"\b139099\d{8}\b"),
    "J&T": re.compile(r"\b(?:999880\d{9}|888030\d{9})\b"),
    "Correios": re.compile(r"\b[A-Z]{2}\s?\d{3}\s?\d{3}\s?\d{3}\s?BR\b"),
    "Shopee": re.compile(r"\bBR\d{12,20}[A-Z]?\b"),
    "Shein_ref": re.compile(r"\bGC\d{16,}\b"),
    "Shein_num": re.compile(r"\b\d{13,14}\b"),
    "ML_11": re.compile(r"\b\d{11}\b"),
    "Amazon_TBR": re.compile(r"\bTBR\d{6,}\b"),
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

FAKE_CORE = ["pedido:", "contrato:", "volume: 1/1"]
FAKE_MARKERS = ["recebedor:", "assinatura:", "documento:", "nº loja virtual", "loja virtual:", "destinatário", "destinatario"]


@dataclass
class DetectionPayload:
    transportadora: str
    codigo_rastreio: Optional[str]
    num_nf: Optional[str]
    chave_acesso_nf: Optional[str]
    score: int
    is_fake: bool
    error_message: Optional[str] = None


def _normalize(text: str) -> str:
    text = text.replace("\r", "\n")
    return re.sub(r"[ \t]+", " ", text)


def _compact(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def _match(regex: re.Pattern, text: str) -> Optional[str]:
    m = regex.search(text)
    return _compact(m.group(0)) if m else None


def find_nf_key_44(text: str) -> Optional[str]:
    m = RE_NF_KEY_44.search(text)
    return m.group(0) if m else None


def fast_extract_text(pdf_bytes: bytes, max_pages: int = 2) -> str:
    text_chunks: list[str] = []
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            pages = pdf.pages[:max_pages]
            for page in pages:
                text_chunks.append(page.extract_text() or "")
    except Exception:
        text_chunks = []
    text = _normalize("\n".join(text_chunks))
    if len(text.strip()) >= 20:
        return text
    if pdfium is not None:
        try:
            doc = pdfium.PdfDocument(io.BytesIO(pdf_bytes))
            page = doc[0]
            bitmap = page.render(scale=2).to_pil()
            return _decode_barcodes(bitmap)
        except Exception:
            return text
    return text


def _decode_barcodes(pil_img) -> str:
    decoded_parts: list[str] = []
    try:
        if cv2 is not None:
            import numpy as np
            img_np = np.array(pil_img.convert("RGB"))
            detector = cv2.QRCodeDetector()
            if hasattr(detector, "detectAndDecodeMulti"):
                ok, decoded, _points, _ = detector.detectAndDecodeMulti(img_np)
                if ok and decoded:
                    decoded_parts.extend([s for s in decoded if s])
            else:
                s, _points, _ = detector.detectAndDecode(img_np)
                if s:
                    decoded_parts.append(s)
        if zbar_decode is not None:
            for obj in zbar_decode(pil_img):
                try:
                    decoded_parts.append(obj.data.decode("utf-8", errors="ignore"))
                except Exception:
                    continue
    except Exception:
        return ""
    return _normalize("\n".join([x for x in decoded_parts if x]))


def _has_real_markers(text: str) -> bool:
    t = (text or "").lower()
    if RE_TRACKING["Correios"].search(text or "") and ("sedex" in t or re.search(r"\bpac\b", t) or "correios" in t):
        return True
    if RE_TRACKING["J&T"].search(text or "") and "jet" in t:
        return True
    if re.search(r"danfe\s+simplificad", t) or "soc" in t:
        return True
    if "shein" in t or "pudo" in t or "pgk" in t:
        return True
    if "imile" in t or "www.imile.com" in t or "d2d" in t:
        return True
    if re.search(r"\bssp\d+\b", t) or re.search(r"\bxsp\d+\b", t) or "mercado livre" in t or "venda:" in t or "despachar:" in t:
        return True
    if "amzl" in t or "order id" in t:
        return True
    return False


def is_fake_label(text: str) -> tuple[bool, int]:
    t = (text or "").lower()
    if "powered by tcpdf" in t:
        if _has_real_markers(text):
            return False, 0
        return True, 100
    core_ok = all(tok in t for tok in FAKE_CORE)
    if not core_ok:
        return False, 0
    hits = sum(1 for tok in FAKE_MARKERS if tok in t)
    nf_curta = bool(RE_NF_CURTA.search(text or ""))
    score_fake = hits * 2 + (3 if nf_curta else 0)
    if _has_real_markers(text):
        return False, score_fake
    if hits >= 2 and score_fake >= 4:
        return True, min(99, score_fake)
    return False, score_fake


def detect_transportadora_and_fields(text: str) -> tuple[str, Optional[str], Optional[str], int]:
    fake, fake_score = is_fake_label(text)
    if fake:
        return "Etiqueta Fake", None, None, fake_score

    score: dict[str, int] = {k: 0 for k in KEYWORDS.keys()}
    tracking_hits: dict[str, Optional[str]] = {k: None for k in KEYWORDS.keys()}

    for carrier, patterns in KEYWORDS.items():
        for pat in patterns:
            if re.search(pat, text, flags=re.IGNORECASE):
                score[carrier] += 2

    for carrier, regex_key, boost in [
        ("iMile", "iMile", 7),
        ("Jadlog", "Jadlog", 7),
        ("J&T", "J&T", 7),
        ("Correios", "Correios", 7),
        ("Shopee", "Shopee", 6),
        ("Amazon", "Amazon_TBR", 7),
    ]:
        hit = _match(RE_TRACKING[regex_key], text)
        if hit:
            score[carrier] += boost
            tracking_hits[carrier] = hit

    if re.search(r"danfe\s+simplificad", text or "", flags=re.IGNORECASE):
        score["Shopee"] += 3
    if RE_NF_KEY_44.search(text or "") or re.search(r"chave\s+de\s+acesso", text or "", flags=re.IGNORECASE):
        score["Shopee"] += 2
    if re.search(r"\bSOC\b", text or "", flags=re.IGNORECASE):
        score["Shopee"] += 2

    gc = _match(RE_TRACKING["Shein_ref"], text)
    if gc and re.search(r"\bPUDO\b|\bSHEIN\b|\bPGK\b", text, flags=re.IGNORECASE):
        score["Shein"] += 7
        tracking_hits["Shein"] = gc

    if not tracking_hits["Shein"]:
        sn = _match(RE_TRACKING["Shein_num"], text)
        if sn and re.search(r"\bPUDO\b|\bSHEIN\b|\bPGK\b", text, flags=re.IGNORECASE):
            score["Shein"] += 5
            tracking_hits["Shein"] = sn

    ml = _match(RE_TRACKING["ML_11"], text)
    if ml and re.search(r"\bSSP\d+\b|\bXSP\d+\b|\bVenda:\b|\bDespachar:\b|\bMEL\d+\b", text, flags=re.IGNORECASE):
        score["Mercado Livre"] += 6
        tracking_hits["Mercado Livre"] = ml

    nf44 = find_nf_key_44(text)
    fm = _match(RE_TRACKING["FM_alnum"], text)
    if fm and fm != nf44 and re.search(r"\bFM\s+TRANSPORTES\b", text, flags=re.IGNORECASE):
        score["FM"] += 7
        tracking_hits["FM"] = fm

    best_carrier = max(score.items(), key=lambda kv: kv[1])[0]
    best_score = score[best_carrier]
    if best_score < 4:
        return "Desconhecida", None, None, best_score
    return best_carrier, tracking_hits.get(best_carrier), None, best_score


def process_pdf_bytes(pdf_bytes: bytes) -> DetectionPayload:
    try:
        text = fast_extract_text(pdf_bytes)
        nf_key_44 = find_nf_key_44(text)
        carrier, tracking, num_nf, score = detect_transportadora_and_fields(text)
        if nf_key_44 and len(nf_key_44) == 44:
            num_nf = nf_key_44[25:34]
        return DetectionPayload(
            transportadora=carrier,
            codigo_rastreio=tracking,
            num_nf=num_nf,
            chave_acesso_nf=nf_key_44,
            score=score,
            is_fake=carrier == "Etiqueta Fake",
        )
    except Exception as exc:
        return DetectionPayload(
            transportadora="Erro",
            codigo_rastreio=None,
            num_nf=None,
            chave_acesso_nf=None,
            score=0,
            is_fake=False,
            error_message=str(exc),
        )


def process_batch(items: list[tuple[str, bytes]], max_workers: int = 8) -> list[tuple[str, DetectionPayload]]:
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        results = list(executor.map(lambda item: (item[0], process_pdf_bytes(item[1])), items))
    return results
