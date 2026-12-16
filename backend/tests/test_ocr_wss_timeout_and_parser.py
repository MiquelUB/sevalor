"""Tests de regressió per a OCR via túnel WSS (Qwen3 no_think, model carregat, redimensionat imatge i parser PDF)."""

from __future__ import annotations

import base64
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List

import httpx
import pymupdf
import pytest

from app.services import llm_utils, ocr_service
from app.services.sovereign_storage import SovereignStorageGateway
from app.services.vault_tunnel import VaultTunnelRemoteError

REPO_ROOT = Path(__file__).resolve().parents[2]
DEMO_MAGATZEM_DIR = (
    REPO_ROOT
    / "demo_docs"
    / "Banc_Documents_Sevalor_Complet"
    / "demo_docs"
    / "03_magatzem_compres"
)


def test_apply_qwen3_no_think_supports_multimodal_list_messages():
    """`apply_qwen3_no_think_payload` injecta `enable_thinking=False` i `/no_think` també en missatges multimodals."""
    payload = {
        "model": "qwen3-vl-4b-instruct",
        "messages": [
            {"role": "system", "content": "Extreu JSON."},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Extreu les línies de l'albarà"},
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAAA"}},
                ],
            },
        ],
    }
    out = llm_utils.apply_qwen3_no_think_payload("qwen3-vl-4b-instruct", payload)
    assert out["chat_template_kwargs"]["enable_thinking"] is False
    user_parts = out["messages"][1]["content"]
    assert isinstance(user_parts, list)
    assert user_parts[0]["text"].endswith("/no_think")


def test_preparar_imatge_ocr_b64_resizes_large_image_to_compact_jpeg():
    """Una foto gran (3000x2000 PNG) es redimensiona a <=1280px i es converteix a JPEG compacte."""
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 3000, 2000), False)
    pix.clear_with(240)
    raw_png = pix.tobytes("png")

    b64 = ocr_service._preparar_imatge_ocr_b64(raw_png, max_side=1280, jpg_quality=75)
    assert b64 is not None
    decoded = base64.b64decode(b64)
    assert decoded.startswith(b"\xff\xd8\xff")  # JPEG real

    out_doc = pymupdf.open(stream=decoded, filetype="jpeg")
    try:
        rect = out_doc[0].rect
        assert max(rect.width, rect.height) <= 1280.5
    finally:
        out_doc.close()


@pytest.mark.asyncio
async def test_ocr_vision_prefers_loaded_text_model_and_disables_qwen3_thinking(monkeypatch):
    """Per a PDF digital (sense imatge), usa el model text ja carregat a LM Studio i aplica Qwen3 no_think."""
    emp_id = uuid.uuid4()
    captured: List[Dict[str, Any]] = []

    async def fake_is_online(target_key: str) -> bool:
        return True

    async def fake_get_status(target_key: str) -> Dict[str, Any]:
        return {
            "online": True,
            "health": {"models": ["text-embedding-nomic", "qwen3-4b", "qwen2.5-vl-7b-instruct"]},
        }

    async def fake_llegir_copilot_index(empresa_id, *, timeout: float = 8.0):
        return {
            "harness_md": (
                "---\n"
                "version: 4\n"
                "llm_chat_model: qwen3-4b\n"
                "llm_vision_model: qwen2.5-vl-7b-instruct\n"
                "---\n"
                "# Harness\n"
            ),
            "skills_index": [],
            "has_legacy_profile": False,
        }

    async def fake_call_llm_chat(target_key: str, payload: Dict[str, Any], *, timeout: float = 110.0):
        captured.append(dict(payload))
        return {"choices": [{"message": {"content": '{"proveidor_nif": "B12345678", "linies": []}'}}]}

    monkeypatch.setattr(ocr_service.vault_tunnel_broker, "is_online", fake_is_online)
    monkeypatch.setattr(ocr_service.vault_tunnel_broker, "get_status", fake_get_status)
    monkeypatch.setattr(
        SovereignStorageGateway,
        "llegir_copilot_index",
        classmethod(lambda cls, empresa_id, timeout=8.0: fake_llegir_copilot_index(empresa_id, timeout=timeout)),
    )
    monkeypatch.setattr(ocr_service.vault_tunnel_broker, "call_llm_chat", fake_call_llm_chat)

    res = await ocr_service._cridar_ia_vision(
        prompt_sistema="Extreu albarà",
        text_contingut="Albarà text digital",
        imatge_b64=None,
        empresa_id=emp_id,
    )
    assert res == {"proveidor_nif": "B12345678", "linies": []}
    assert len(captured) == 1
    assert captured[0]["model"] == "qwen3-4b"
    assert captured[0]["chat_template_kwargs"]["enable_thinking"] is False
    assert "/no_think" in captured[0]["messages"][1]["content"]


@pytest.mark.asyncio
async def test_ocr_vision_retries_on_400_without_chat_template_kwargs(monkeypatch):
    """Si LM Studio rebutja `chat_template_kwargs` o model amb HTTP 400, reintenta netament amb el model viu."""
    emp_id = uuid.uuid4()
    calls: List[Dict[str, Any]] = []

    async def fake_is_online(target_key: str) -> bool:
        return True

    async def fake_get_status(target_key: str) -> Dict[str, Any]:
        return {"online": True, "health": {"models": ["qwen3-4b"]}}

    async def fake_llegir_copilot_index(empresa_id, *, timeout: float = 8.0):
        return {"harness_md": None, "skills_index": [], "has_legacy_profile": False}

    async def fake_call_llm_models(target_key: str, *, timeout: float = 4.0) -> Dict[str, Any]:
        return {"data": [{"id": "qwen2.5-7b-instruct"}]}

    async def fake_call_llm_chat(target_key: str, payload: Dict[str, Any], *, timeout: float = 110.0):
        calls.append(dict(payload))
        if len(calls) == 1:
            raise VaultTunnelRemoteError("Unsupported chat_template_kwargs", code="LLM_HTTP_ERROR", status_code=400)
        return {"choices": [{"message": {"content": '{"proveidor_nif": "B99999999"}'}}]}

    monkeypatch.setattr(ocr_service.vault_tunnel_broker, "is_online", fake_is_online)
    monkeypatch.setattr(ocr_service.vault_tunnel_broker, "get_status", fake_get_status)
    monkeypatch.setattr(ocr_service.vault_tunnel_broker, "call_llm_models", fake_call_llm_models)
    monkeypatch.setattr(ocr_service.vault_tunnel_broker, "call_llm_chat", fake_call_llm_chat)
    monkeypatch.setattr(
        SovereignStorageGateway,
        "llegir_copilot_index",
        classmethod(lambda cls, empresa_id, timeout=8.0: fake_llegir_copilot_index(empresa_id, timeout=timeout)),
    )

    res = await ocr_service._cridar_ia_vision(
        prompt_sistema="Extreu albarà",
        text_contingut="Albarà prova",
        empresa_id=emp_id,
    )
    assert res == {"proveidor_nif": "B99999999"}
    assert len(calls) == 2
    assert "chat_template_kwargs" in calls[0]
    assert "chat_template_kwargs" not in calls[1]
    assert calls[1]["model"] == "qwen2.5-7b-instruct"


@pytest.mark.asyncio
async def test_processar_albara_ocr_demo_pdfs_clean_numbers_and_no_iban_line():
    """Els PDFs reals d'albarà/factura extreuen el número real i no confonen totals ni IBAN amb línies."""
    albara_pdf = DEMO_MAGATZEM_DIR / "albara_proveidor.pdf"
    if albara_pdf.is_file():
        res_alb = await ocr_service.processar_albara_ocr(albara_pdf.read_bytes(), node_ia_url=None)
        assert res_alb["numero_albara"] == "ALB-2026-991"
        assert len(res_alb["linies"]) == 2
        assert res_alb["linies"][0]["descompte_percent"] == 0.0
        assert res_alb["linies"][1]["descompte_percent"] == 0.0

    factura_pdf = DEMO_MAGATZEM_DIR / "factura_proveidor.pdf"
    if factura_pdf.is_file():
        res_fac = await ocr_service.processar_albara_ocr(factura_pdf.read_bytes(), node_ia_url=None)
        assert res_fac["numero_albara"] == "FAC-26-881"
        assert not any(ln.get("referencia") == "IBAN" for ln in (res_fac.get("linies") or []))

    solar_pdf = DEMO_MAGATZEM_DIR / "Albarans de Material Solar - Prova OCR.pdf"
    if solar_pdf.is_file():
        res_sol = await ocr_service.processar_albara_ocr(solar_pdf.read_bytes(), node_ia_url=None)
        assert res_sol["numero_albara"] == "ALB-2026-0841"
        assert len(res_sol["linies"]) >= 4


@pytest.mark.asyncio
async def test_client_vault_agent_reports_llm_timeout_distinct_from_offline(tmp_path, monkeypatch):
    """`client_vault_agent.action_llm_chat` retorna `LLM_TIMEOUT` (504) quan LM Studio supera el timeout."""
    scripts_dir = str(REPO_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import client_vault_agent as agent_mod

    cfg = agent_mod.AgentConfig(
        server_url="https://example.test",
        role="EMPRESA",
        empresa_id=str(uuid.uuid4()),
        vault_token="svlt_test_token",
        disk_a=tmp_path / "disk_a",
        disk_b=tmp_path / "disk_b",
        local_llm_url="http://127.0.0.1:1234",
    )
    agent = agent_mod.SovereignWssAgent(cfg)

    class FakeTimeoutClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(agent_mod.httpx, "AsyncClient", FakeTimeoutClient)

    with pytest.raises(agent_mod.AgentActionError) as exc_info:
        await agent.action_llm_chat({"model": "qwen3-4b", "messages": []}, timeout_s=30.0)

    assert exc_info.value.code == "LLM_TIMEOUT"
    assert exc_info.value.status_code == 504


def test_reparar_json_truncat_rescata_linies_completes_del_log_real():
    """Si LM Studio queda truncat a mitja línia, `_reparar_json_truncat` salva capçalera i totes les línies completes."""
    truncated_dict_json = (
        '```json\n{\n'
        '  "proveidor_nom": "EINES PROFESSIONALS MONTSEC",\n'
        '  "proveidor_nif": "B00000003",\n'
        '  "numero_albara": "M-7720",\n'
        '  "linies": [\n'
        '    {"referencia": "DF-22", "nom": "Detector de fuites de refrigerant", "quantitat": 1.0, "preu": 229.00, "descompte_percent": 0.0, "tipus": "MATERIAL"},\n'
        '    {"referencia": "BC-100", "nom": "Bàscula de càrrega refrigerant 100 kg", "quantitat": 1.0, "preu": 158.00, "descompte_percent": 5.0, "tipus": "MATERIAL"},\n'
        '    {"referencia": "SO-KIT", "nom": "Equip de soldadura ox'
    )
    salvaged = ocr_service._reparar_json_truncat(truncated_dict_json)
    assert salvaged is not None
    assert salvaged["proveidor_nom"] == "EINES PROFESSIONALS MONTSEC"
    assert salvaged["numero_albara"] == "M-7720"
    assert len(salvaged["linies"]) == 2
    assert salvaged["linies"][0]["referencia"] == "DF-22"
    assert salvaged["linies"][1]["referencia"] == "BC-100"

    truncated_compact = (
        '{"p_nom":"EINES PROFESSIONALS MONTSEC","p_nif":"B00000003","num":"M-7720",'
        '"linies":[["DF-22","Detector de fuites",1,229,0,"E"],["BC-100","Bàscula 100 kg",1,158,5,"E"],["SO-KIT","Equip de soldad'
    )
    salvaged_compact = ocr_service._reparar_json_truncat(truncated_compact)
    assert salvaged_compact is not None
    assert len(salvaged_compact["linies"]) == 2


@pytest.mark.asyncio
async def test_processar_albara_ocr_compact_json_montsec_all_8_tools_and_clean_vinc(monkeypatch):
    """El format compacte d'albarà escanejat extreu les 8 línies d'eines, classifica EINA i neteja vinc en ALBARA."""
    emp_id = uuid.uuid4()

    async def fake_cridar_ia_vision(
        prompt_sistema: str,
        text_contingut: str = "",
        imatge_b64=None,
        max_tokens: int = 1600,
        node_ia_url=None,
        vault_token=None,
        empresa_id=None,
    ):
        assert imatge_b64 is not None
        return {
            "p_nom": "EINES PROFESSIONALS MONTSEC",
            "p_nif": "B00000003",
            "p_adr": "Ctra. Fictícia km 3, 25620 Tremp",
            "p_tel": "900 000 003",
            "p_email": None,
            "p_iban": None,
            "r_nom": "Sevalormante Manteniment de fred i calor",
            "r_nif": "B00000000",
            "r_adr": "Polígon Industrial de Prova, nau 7 25000 Lleida",
            "tipus": "ALBARA",
            "num": "M-7720",
            "data": "14/12/2026",
            "vinc": ["M-7720"],
            "linies": [
                ["DF-22", "Detector de fuites de refrigerant", 1, "229,00", 0, "M"],
                ["BC-100", "Bàscula de càrrega refrigerant 100 kg", 1, 158, 5, "M"],
                ["CT-35", "Tallatubs de coure 3-35 mm", 2, 21.5, 0, "M"],
                ["DB-12", 'Doblegadora de tub 1/4"-7/8"', 1, 96.8, 0, "M"],
                ["SO-KIT", "Equip de soldadura oxigas portàtil", 1, 345, 10, "E"],
                ["PA-05", "Pinça amperimètrica TRMS", 2, 87.4, 0, "E"],
                ["TI-160", "Càmera termogràfica 160x120", 1, 412, 8, "E"],
                ["NI-REG", "Manoreductor de nitrogen 0-60 bar", 1, 74.9, 0, "M"],
            ],
        }

    monkeypatch.setattr(ocr_service, "_cridar_ia_vision", fake_cridar_ia_vision)

    # Crear un PDF escanejat (només imatge, zero text seleccionable)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 800, 1200), False)
    pix.clear_with(255)
    img_bytes = pix.tobytes("jpeg")
    pdf_doc = pymupdf.open()
    page = pdf_doc.new_page(width=595, height=842)
    page.insert_image(page.rect, stream=img_bytes)
    scanned_pdf = pdf_doc.tobytes()
    pdf_doc.close()

    res = await ocr_service.processar_albara_ocr(
        scanned_pdf,
        node_ia_url=f"wss-tunnel://{emp_id}",
        empresa_context={
            "nom": "Sevalormante",
            "rao_social_fiscal": "Sevalormante Manteniment de fred i calor",
            "nif": "B00000000",
            "adreca": "Polígon Industrial de Prova, nau 7, 25000 Lleida",
        },
    )

    assert res["status"] == "EXTRET_AUTOMATIC"
    assert res["proveidor_nom"] == "EINES PROFESSIONALS MONTSEC"
    assert res["proveidor_nif"] == "B00000003"
    assert res["numero_albara"] == "M-7720"
    assert res["data_albara"] == "2026-12-14"
    assert res["tipus_document"] == "ALBARA"
    assert res["numero_albarans_vinculats"] == []
    assert res["validacio_empresa"]["estat"] == "OK"
    assert len(res["linies"]) == 8
    assert res["linies"][0]["preu"] == 229.0
    assert res["linies"][4]["descompte_percent"] == 10.0
    # Tots 8 articles d'aquest albarà són eines/instruments tècnics
    assert all(ln["tipus"] == "EINA" for ln in res["linies"])


def test_preparar_imatge_ocr_b64_crops_blank_bottom_whitespace():
    """Una pàgina escanejada amb la meitat inferior en blanc es retalla automàticament per reduir tokens de visió."""
    pdf_doc = pymupdf.open()
    page = pdf_doc.new_page(width=600, height=1000)
    # Dibuixar contingut fosc només a la meitat superior (y=60..420)
    page.draw_rect(pymupdf.Rect(50, 60, 540, 420), color=(0, 0, 0), fill=(0.1, 0.1, 0.1))
    pdf_bytes = pdf_doc.tobytes()
    pdf_doc.close()

    b64 = ocr_service._preparar_imatge_ocr_b64(pdf_bytes, max_side=1008, jpg_quality=76)
    assert b64 is not None
    out_doc = pymupdf.open(stream=base64.b64decode(b64), filetype="jpeg")
    try:
        rect = out_doc[0].rect
        # Si ha retallat el 50% inferior blanc, l'alçada ha de ser significativament inferior a l'amplada
        assert rect.height < rect.width
        assert max(rect.width, rect.height) <= 1008.5
    finally:
        out_doc.close()
