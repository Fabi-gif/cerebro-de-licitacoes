"""Produtos documentados para consulta local. A escolha depende da análise do edital."""
from core.aderencia import chave


# Marca, modelo, ficha do fabricante e pontos a verificar.
PRODUTOS = {
    "camera_externa": [
        ("Dahua", "IPC-HFW2449TL-S-PV · 3,6 mm",
         "https://www.dahuasecurity.com/br/products/All-Products/Network-Cameras/2-Series/Active-Deterrence/IPC-HFW2449TL-S-PV",
         "Lente de 3,6 mm e abertura f/1,0. Conferir a versão na cotação."),
        ("Hikvision", "DS-2CD2023G2-IU (D) · 4 mm",
         "https://assets.hikvision.com/prd/normal/all/doc/sm000058896/DS-2CD2023G2-IU-D_Datasheet_20260105.pdf#page=2",
         "Abertura f/1,6. Conferir exigência de luminosidade e abertura."),
    ],
    "camera_interna": [
        ("Dahua", "DH-IPC-HDW2449T-S-PRO · 3,6 mm",
         "https://materialfile.dahuasecurity.com/uploads/soft/20250220/DH-IPC-HDW2449T-S-PRO_S0_datasheet_202502131.pdf",
         "Lente de 3,6 mm e abertura f/1,0. Confirmar o acabamento."),
        ("Dahua", "DH-IPC-HDW2241T-S · 3,6 mm",
         "https://materialfile.dahuasecurity.com/uploads/cpq/prm-os-srv-res/smart/datasheetzipfiles/IPC-HDW2241T-S_S0_datasheet_20250218.pdf#page=2",
         "Lente de 3,6 mm e abertura f/1,6. Conferir o mínimo exigido."),
    ],
    "sensor": [
        ("Intelbras", "IVP 3000 EX",
         "https://backend.intelbras.com/sites/default/files/integration/ficha_tecnica_-_sensor_infravermelho_externo_ivp_3000.pdf",
         "Cobertura de 12 m e 110°. Confirmar dimensões e disponibilidade."),
        ("Intelbras", "IVP 5002 PET",
         "https://backend.intelbras.com/sites/default/files/2020-08/datasheet_IVP_5002_PET_v3.pdf#page=1",
         "Uso interno, 12 m e 110°. Verificar ajustes e ambiente de instalação."),
    ],
    "gravador": [
        ("Dahua", "DHI-NVR5832-EI",
         "https://material.dahuasecurity.com/uploads/cpq/prm-os-srv-res/smart/datasheetzipfiles/NVR5832-EI_S0_datasheet_20230710.pdf",
         "32 canais IP e RAID 1. Dimensionar a retenção de vídeo."),
        ("Dahua", "DHI-NVR5864-EI",
         "https://material.dahuasecurity.com/uploads/cpq/prm-os-srv-res/smart/datasheetzipfiles/NVR5864-EI_S0_datasheet_20230710.pdf#page=3",
         "64 canais IP e RAID 1. Conferir discos, banda e retenção."),
    ],
    "central": [
        ("Intelbras", "AMT 4010 Smart Net",
         "https://backend.intelbras.com/sites/default/files/2026-02/Manual_AMT_4010_Smart_SmartNet_01-26_site.pdf",
         "Buffer de 256 eventos. Verificar expansão, autonomia e módulos."),
        ("Intelbras", "AMT 8000 PRO",
         "https://backend.intelbras.com/sites/default/files/2026-05/Manual_AMT_8000_Lite_PRO_02-26_site.pdf#page=14",
         "Central sem fio. Conferir log, sensores, teclado e acessórios compatíveis."),
    ],
    "disco": [
        ("Western Digital", "WD Purple WD85PURZ · 8 TB",
         "https://documents.westerndigital.com/content/dam/doc-library/pt_br/assets/public/western-digital/product/internal-drives/wd-purple-hdd/data-sheet-wd-purple-hdd.pdf",
         "Disco para vigilância. Confirmar homologação no gravador."),
        ("Seagate", "SkyHawk ST8000VX010 · 8 TB",
         "https://www.seagate.com/content/dam/seagate/pt_br/content-fragments/products/datasheets/skyhawk-ai-hm/skyhawk-3-5-hdd-DS1902-17-2107US-July-2021-pt_BR.pdf#page=2",
         "Disco para vigilância. Verificar capacidade útil em RAID 1."),
    ],
    "nobreak": [
        ("Intelbras", "SNB 1500 BI",
         "https://backend.intelbras.com/sites/default/files/2022-07/SNB%201500%20VA%20BI%20-%20Datasheet.pdf",
         "1.500 VA. Dimensionar carga e autonomia."),
        ("Intelbras", "SNB 2000 BI",
         "https://backend.intelbras.com/sites/default/files/2021-07/SNB%202000%20VA%20BI%20-%20Datasheet.pdf#page=1",
         "2.000 VA. Conferir tensões e duração das baterias."),
    ],
    "switch": [
        ("TP-Link", "TL-SG2428P V1",
         "https://www.tp-link.com/br/business-networking/omada-switch-poe/tl-sg2428p/v1/",
         "24 portas PoE+ e orçamento de 250 W. Somar as cargas."),
        ("TP-Link", "SG3428MP",
         "https://www.tp-link.com/br/business-networking/poe-switch/sg3428mp/",
         "24 portas PoE+ e orçamento de 384 W. Conferir os uplinks."),
    ],
    "rack": [
        ("Intelbras", "RPD 2467",
         "https://backend.intelbras.com/sites/default/files/2026-03/Manual_RPD_670_01-26_site.pdf",
         "24U e profundidade de 670 mm. Verificar folga interna."),
        ("Intelbras", "RPD 2067",
         "https://backend.intelbras.com/sites/default/files/2024-08/Datasheet%20RPD%202067.pdf#page=1",
         "20U e profundidade de 670 mm. Conferir espaço e ventilação."),
    ],
    "teclado": [
        ("Intelbras", "XAT 4000 LCD",
         "https://backend.intelbras.com/sites/default/files/2026-02/Manual_AMT_4010_Smart_SmartNet_01-26_site.pdf",
         "Validar barramento e firmware da central escolhida."),
        ("Intelbras", "XAT 2000 LCD",
         "https://backend.intelbras.com/sites/default/files/2026-02/Manual_AMT_4010_Smart_SmartNet_01-26_site.pdf#page=37",
         "Verificar versão do teclado e compatibilidade com a central."),
    ],
    "sirene": [
        ("Intelbras", "SIR 1000",
         "https://backend.intelbras.com/sites/default/files/2024-02/Guia_SIR_1000_2000_3000_01-24_site_3.pdf",
         "Sirene piezoelétrica de 105 dB. Confirmar a carga da saída."),
        ("Intelbras", "SIR 2000",
         "https://backend.intelbras.com/sites/default/files/2024-02/Guia_SIR_1000_2000_3000_01-24_site_3.pdf#page=1",
         "Sirene magnética de 115 dB. Conferir consumo e tecnologia exigida."),
    ],
    "bateria": [
        ("Intelbras", "XB 1270",
         "https://backend.intelbras.com/sites/default/files/2023-11/XB%201270%20-%20Datasheet.REV%201.0.pdf",
         "12 V e 7 Ah. Confirmar a autonomia com a carga real."),
    ],
    "roteador": [
        ("TP-Link", "Archer MR600 V5",
         "https://static.tp-link.com/upload/product-overview/2024/202406/20240618/Archer%20MR600%28EU%295.0_datasheet.pdf",
         "Roteador 4G de apoio. Cotar o serviço de conexão à parte e confirmar as bandas locais."),
        ("TP-Link", "Archer MR400 V7",
         "https://www.tp-link.com/uk/document/131801/",
         "Roteador 4G de apoio. Confirmar versão, operadora e banda de envio."),
    ],
    "plataforma": [
        ("Dahua", "DSS Professional V8.5",
         "https://materialfile.dahuasecurity.com/uploads/soft/20241101/DSS-Professional_Datasheet_V8.5_20240825_PTBR1.pdf",
         "Conferir licenças, integração com a central e perfis ONVIF."),
        ("Hikvision", "HikCentral Professional V3.1.0",
         "https://enpinfo.hikvision.com/hkwsen/unzip/20260306104221_20348_doc/HikCentral%20Professional%20V3.1.0%20Web%20Client_User%20Manual_V3.1.0_20260306.pdf#page=24",
         "Validar integração com o gravador e os protocolos de terceiros."),
    ],
}


def familia(item):
    categoria = chave(item.get("categoria"))
    descricao = chave(item.get("equipamento"))
    contexto = set((categoria + " " + descricao).split())
    for campo in (categoria, descricao):
        palavras = set(campo.split())
        if not palavras:
            continue
        inicio = campo.split()[0]
        if inicio in ("camera", "cameras") and "ip" in contexto:
            if contexto.intersection({"externa", "externas", "bullet", "intemperies", "outdoor"}):
                return "camera_externa"
            if contexto.intersection({"interna", "internas", "dome", "indoor"}):
                return "camera_interna"
        if inicio in ("sensor", "sensores") and contexto.intersection({"pir", "movimento", "intrusao", "presenca"}):
            return "sensor"
        if inicio in ("nvr", "gravador", "gravadores") and contexto.intersection({"nvr", "ip", "cftv"}):
            return "gravador"
        if inicio == "central" and "alarme" in contexto:
            return "central"
        if inicio in ("disco", "discos", "hd", "hds", "armazenamento") and contexto.intersection({"cftv", "vigilancia", "nvr"}):
            return "disco"
        if inicio in ("nobreak", "nobreaks", "ups") or campo.startswith("no break"):
            return "nobreak"
        if inicio in ("switch", "switches") and "poe" in contexto:
            return "switch"
        if inicio == "rack" and contexto.intersection({"dedicado", "piso", "19", "rede", "fechado"}):
            return "rack"
        if inicio == "teclado" and "alarme" in contexto:
            return "teclado"
        if inicio in ("sirene", "sirenes") and contexto.intersection({"alarme", "digital", "piezoeletrica"}):
            return "sirene"
        if inicio == "bateria" and "12v" in contexto and contexto.intersection({"selada", "vrla", "agm"}):
            return "bateria"
        if inicio in ("roteador", "modem", "link") and contexto.intersection({"4g", "lte", "movel"}):
            return "roteador"
        if inicio in ("plataforma", "software", "licenca", "vms") and contexto.intersection({"vms", "imagens", "cftv", "video"}):
            return "plataforma"
    return None


def sugestoes_fabricantes(item):
    return [dict(marca=marca, modelo=modelo, datasheet_url=url, nota=nota,
                 origem_escolha="Sugestão local com ficha do fabricante")
            for marca, modelo, url, nota in PRODUTOS.get(familia(item), ())]

