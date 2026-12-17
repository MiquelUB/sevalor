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


@pytest.mark.asyncio
async def test_processar_albara_ocr_rescata_tuples_dte_tipus_invertits_i_classificacio_real(monkeypatch):
    """Cas real Frigorífics del Segre: si qwen2.5-vl inverteix ["M", 10] i confon Aïllament/Filtre/Aveixocadora,
    preserva tots els descomptes (10%, 5%, 15%, 12%) i classifica exactament 6 MATERIAL i 3 EINA."""
    emp_id = uuid.uuid4()

    async def fake_cridar_ia_vision(
        prompt_sistema: str,
        text_contingut: str = "",
        imatge_b64=None,
        max_tokens: int = 1400,
        node_ia_url=None,
        vault_token=None,
        empresa_id=None,
    ):
        # Resposta real literal del log de LM Studio (qwen2.5-vl-7b-instruct)
        return {
            "p_nom": "Frigorífics del Segre, S.L.",
            "p_nif": "B00000001",
            "p_adr": None,
            "p_tel": "900 000 001",
            "p_email": None,
            "p_iban": None,
            "r_nom": "Sevalormante",
            "r_nif": "B00000000",
            "r_adr": "Manteniment de fred i calor, Polígon Industrial de Prova, nau 7, 25000 Lleida",
            "tipus": "ALBARA",
            "num": "ALB-2026/04871",
            "data": "2026-12-02",
            "vinc": [],
            "linies": [
                ["RF-CU14", 'Tub de coure frigorífic 1/4" (rotlle 25 m)', 2, 48.9, "M", 10],
                ["RF-CU38", 'Tub de coure frigorífic 3/8" (rotlle 25 m)', 2, 76.4, "M", 10],
                ["RF-AIS10", "Aïllament elastòmèric 10 mm (barra 2 m)", 40, 1.85, "E", 0],
                ["GAS-R32", "Gas refrigerant R32, ampolla 9 kg", 1, 189, "M", 0],
                ["GAS-R410", "Gas refrigerant R410A, ampolla 10 kg", 1, 245, "M", 0],
                ["FD-163", 'Filtre deshidratador 3/8"', 6, 8.75, "E", 5],
                ["EIN-MAN4", "Manòmetre digital 4 vies amb sondes", 1, 312, "E", 15],
                ["EIN-BV70", "Bomba de buit doble etapa 70 l/min", 1, 268.5, "E", 12],
                ["EIN-AV45", 'Aveixocadora excèntrica 1/4"-3/4"', 1, 134, "M", 0],
            ],
        }

    monkeypatch.setattr(ocr_service, "_extreure_ocr_pymupdf_local", lambda fb: ("", []))
    monkeypatch.setattr(ocr_service, "_cridar_ia_vision", fake_cridar_ia_vision)

    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 800, 1100), False)
    pix.clear_with(255)
    scanned_jpg = pix.tobytes("jpeg")

    res = await ocr_service.processar_albara_ocr(
        scanned_jpg,
        node_ia_url=f"wss-tunnel://{emp_id}",
        empresa_context={
            "nom": "Sevalormante",
            "nif": "B00000000",
            "adreca": "Polígon Industrial de Prova, nau 7, 25000 Lleida",
        },
    )
    assert res["status"] == "EXTRET_AUTOMATIC"
    assert res["proveidor_nif"] == "B00000001"
    assert res["numero_albara"] == "ALB-2026/04871"
    by_ref = {ln["referencia"]: ln for ln in res["linies"]}
    assert len(by_ref) == 9
    # Tots els descomptes rescatats malgrat l'ordre invertit ["M", 10]
    assert by_ref["RF-CU14"]["descompte_percent"] == 10.0
    assert by_ref["RF-CU38"]["descompte_percent"] == 10.0
    assert by_ref["FD-163"]["descompte_percent"] == 5.0
    assert by_ref["EIN-MAN4"]["descompte_percent"] == 15.0
    assert by_ref["EIN-BV70"]["descompte_percent"] == 12.0
    # Classificació determinista exacta: consumibles -> MATERIAL, eines -> EINA
    assert by_ref["RF-AIS10"]["tipus"] == "MATERIAL"
    assert by_ref["FD-163"]["tipus"] == "MATERIAL"
    assert by_ref["EIN-MAN4"]["tipus"] == "EINA"
    assert by_ref["EIN-BV70"]["tipus"] == "EINA"
    assert by_ref["EIN-AV45"]["tipus"] == "EINA"


@pytest.mark.asyncio
async def test_processar_albara_ocr_scanned_via_pymupdf_local_ocr_skips_slow_llm(monkeypatch):
    """Quan PyMuPDF+Tesseract local extreu text i paraules d'un escaneig, l'extracció acaba sense cridar el VLM lent."""
    emp_id = uuid.uuid4()
    llm_called = False

    async def fail_if_llm_called(*args, **kwargs):
        nonlocal llm_called
        llm_called = True
        return None

    # Construir un PDF sintètic per obtenir caixes de paraules reals i injectar-les com a sortida de Tesseract local
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    header_items = [
        (40, 50, "Frigorífics del Segre, S.L."),
        (40, 68, "NIF: B00000001   Tel: 900 000 001"),
        (360, 50, "ALBARÀ D'ENTREGA"),
        (360, 68, "Núm: ALB-2026/04871"),
        (360, 84, "Data: 02/12/2026"),
        (40, 115, "CLIENT: Sevalormante"),
        (40, 130, "NIF: B00000000"),
        (40, 145, "Polígon Industrial de Prova, nau 7, 25000 Lleida"),
        (40, 185, "REF."), (110, 185, "DESCRIPCIÓ"), (350, 185, "QTAT"), (400, 185, "PREU"), (465, 185, "DTE"), (515, 185, "IMPORT"),
    ]
    rows = [
        ("RF-CU14", 'Tub de coure frigorífic 1/4" (rotlle 25 m)', "2", "48,90 €", "10%", "88,02 €"),
        ("RF-AIS10", "Aïllament elastòmèric 10 mm (barra 2 m)", "40", "1,85 €", "0%", "74,00 €"),
        ("FD-163", 'Filtre deshidratador 3/8"', "6", "8,75 €", "5%", "49,88 €"),
        ("EIN-MAN4", "Manòmetre digital 4 vies amb sondes", "1", "312,00 €", "15%", "265,20 €"),
        ("EIN-AV45", 'Aveixocadora excèntrica 1/4"-3/4"', "1", "134,00 €", "0%", "134,00 €"),
    ]
    for x, y, txt in header_items:
        page.insert_text((x, y), txt, fontsize=10)
    y_pos = 210
    for ref, desc, q, p, d, tot in rows:
        page.insert_text((40, y_pos), ref, fontsize=9)
        page.insert_text((110, y_pos), desc, fontsize=9)
        page.insert_text((350, y_pos), q, fontsize=9)
        page.insert_text((400, y_pos), p, fontsize=9)
        page.insert_text((465, y_pos), d, fontsize=9)
        page.insert_text((515, y_pos), tot, fontsize=9)
        y_pos += 22
    page.insert_text((360, y_pos + 20), "TOTAL: 611,10 €", fontsize=11)
    ocr_text = page.get_text("text")
    ocr_words = [(float(page.rect.height), list(page.get_text("words")))]
    doc.close()

    monkeypatch.setattr(ocr_service, "_extreure_ocr_pymupdf_local", lambda fb: (ocr_text, ocr_words))
    monkeypatch.setattr(ocr_service, "_cridar_ia_vision", fail_if_llm_called)

    # Enviar una imatge JPEG pura (zero text embegut)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 800, 1100), False)
    pix.clear_with(255)
    scanned_jpg = pix.tobytes("jpeg")

    res = await ocr_service.processar_albara_ocr(
        scanned_jpg,
        node_ia_url=f"wss-tunnel://{emp_id}",
        empresa_context={
            "nom": "Sevalormante",
            "nif": "B00000000",
            "adreca": "Polígon Industrial de Prova, nau 7, 25000 Lleida",
        },
    )
    assert llm_called is False
    assert res["status"] == "EXTRET_AUTOMATIC"
    assert res["proveidor_nif"] == "B00000001"
    assert res["numero_albara"] == "ALB-2026/04871"
    by_ref = {ln["referencia"]: ln for ln in res["linies"]}
    assert len(by_ref) == 5
    assert by_ref["RF-CU14"]["preu"] == 48.9
    assert by_ref["RF-CU14"]["descompte_percent"] == 10.0
    assert by_ref["RF-CU14"]["tipus"] == "MATERIAL"
    assert by_ref["FD-163"]["descompte_percent"] == 5.0
    assert by_ref["FD-163"]["tipus"] == "MATERIAL"
    assert by_ref["EIN-MAN4"]["descompte_percent"] == 15.0
    assert by_ref["EIN-MAN4"]["tipus"] == "EINA"
    assert by_ref["EIN-AV45"]["tipus"] == "EINA"
    assert res["ocr_meta"]["source"] == "TESSERACT_RAM"
    assert res["ocr_meta"]["llm_usat"] is False


@pytest.mark.asyncio
async def test_ocr_pipeline_unificat_exif_garbage_still_uses_vision_and_escalates_noisy_tesseract(monkeypatch):
    """Verifica dos casos estructurals clau del pipeline unificat:
    1) Una imatge JPEG amb metadades EXIF curtes NO enganya l'extractor com si fos text seleccionable: envia imatge Vision.
    2) Si Tesseract retorna text sorollós on text-only LLM no troba línies, escala automàticament a LLM_VISION.
    """
    emp_id = uuid.uuid4()
    vision_calls: List[Dict[str, Any]] = []

    async def fake_cridar_ia_vision(
        prompt_sistema: str,
        text_contingut: str = "",
        imatge_b64=None,
        max_tokens: int = 1400,
        node_ia_url=None,
        vault_token=None,
        empresa_id=None,
    ):
        vision_calls.append({"has_image": bool(imatge_b64), "text_len": len(text_contingut or "")})
        if imatge_b64 is None:
            # Simular que text-only sobre OCR sorollós no troba línies
            return {"p_nom": "Soroll"}
        return {
            "p_nom": "Subministres Pirineu S.L.",
            "p_nif": "B11223344",
            "tipus": "ALBARA",
            "num": "ALB-900",
            "data": "2026-12-10",
            "linies": [["TUB-10", "Tub coure 10mm", 5, 12.5, 10]],
        }

    # Cas 1: JPEG amb cadena EXIF ("vendor: canon") sense Tesseract -> ha d'enviar imatge Vision directament
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 400, 400), False)
    pix.clear_with(245)
    jpg_with_exif = pix.tobytes("jpeg") + b" vendor: Canon EOS 90D "
    monkeypatch.setattr(ocr_service, "_extreure_ocr_pymupdf_local", lambda fb: ("", []))
    monkeypatch.setattr(ocr_service, "_cridar_ia_vision", fake_cridar_ia_vision)

    res1 = await ocr_service.processar_albara_ocr(jpg_with_exif, node_ia_url=f"wss-tunnel://{emp_id}")
    assert len(vision_calls) == 1
    assert vision_calls[0]["has_image"] is True
    assert res1["ocr_meta"]["motor"] == "LLM_VISION"
    assert res1["linies"][0]["descompte_percent"] == 10.0

    # Cas 2: Tesseract retorna text sorollós (>=40 chars alfanumèrics) -> prova LLM_TEXT i escala a LLM_VISION
    vision_calls.clear()
    noisy_ocr = "ALBARA 2026 text molt borros sense nif ni columnes llegibles 1234567890 abcdefghij"
    monkeypatch.setattr(ocr_service, "_extreure_ocr_pymupdf_local", lambda fb: (noisy_ocr, []))

    res2 = await ocr_service.processar_albara_ocr(jpg_with_exif, node_ia_url=f"wss-tunnel://{emp_id}")
    assert len(vision_calls) == 2
    assert vision_calls[0]["has_image"] is False  # 1r intent: TEXT-ONLY ràpid
    assert vision_calls[1]["has_image"] is True   # 2n intent: escalat automàtic a VISION
    assert res2["ocr_meta"]["motor"] == "LLM_VISION"
    assert res2["proveidor_nif"] == "B11223344"


@pytest.mark.asyncio
async def test_ocr_albara_text_pla_intent_c_sense_pipes_ni_pdf():
    """Intent C: Un document de text pla / DOCX amb taula sense pipes extreu totes les línies deterministament."""
    txt_albara = (
        "Frigorífics del Segre, S.L.\n"
        "NIF: B00000001\n"
        "ALBARÀ Núm: ALB-2026/04871\n"
        "Data: 02/12/2026\n"
        "REF DESCRIPCIÓ QTAT PREU DTE IMPORT\n"
        "RF-CU14 Tub coure 1/4 2 48,90 € 10% 88,02 €\n"
        "EIN-AV45 Aveixocadora excèntrica 1 134,00 € 0% 134,00 €\n"
        "TOTAL: 222,02 €\n"
    ).encode("utf-8")

    res = await ocr_service.processar_albara_ocr(txt_albara, node_ia_url=None)
    assert res["status"] == "EXTRET_AUTOMATIC"
    assert res["ocr_meta"]["source"] == "NATIVE_TEXT"
    assert res["ocr_meta"]["llm_usat"] is False
    assert len(res["linies"]) == 2
    assert res["linies"][0]["descompte_percent"] == 10.0
    assert res["linies"][0]["tipus"] == "MATERIAL"
    assert res["linies"][1]["tipus"] == "EINA"
