from typing import Any, Dict


def format_boss_summary_whatsapp(triagem: Dict[str, Any]) -> str:
    """Gera uma cópia legível do resumo para mensagens e e-mail."""
    identification = triagem.get("identificacao") or {}
    lines = [str(identification.get("numero_pregao") or "Resumo do pregão")]

    def section(title, rows):
        entries = [f"{label}: {value}" for label, value in rows
                   if value is not None and str(value).strip()]
        if entries:
            lines.extend(["", title, *entries])

    if identification.get("orgao"):
        lines.append(str(identification["orgao"]))
    section("Dados principais", [
        ("Valor de referência", triagem.get("valor_referencia")),
        ("Abertura", identification.get("data_abertura")),
        ("Prazo de impugnação", identification.get("prazo_impugnacao")),
        ("Objeto", triagem.get("objeto")),
    ])

    rules = [r for r in triagem.get("avaliacao_regras") or [] if isinstance(r, dict)]
    labels = {"VIAVEL": "Viável segundo a triagem.", "ATENCAO": "Pontos de atenção.",
              "BLOQUEIO": "Bloqueio identificado."}
    verdict = str(triagem.get("veredito_regras") or "").upper()
    statuses = {str(r.get("status") or "").upper() for r in rules}
    if verdict == "BLOQUEIO" or "BLOQUEIO" in statuses:
        verdict = "BLOQUEIO"
    elif "ALERTA" in statuses:
        verdict = "ATENCAO"
    lines.extend(["", "Regras", labels.get(verdict, "Regras a revisar.")])
    for rule in rules:
        parts = [str(rule[k]) for k in ("status", "regra", "evidencia") if rule.get(k)]
        if parts:
            lines.append(" · ".join(parts))

    section("Dados do processo", [
        ("Pregoeiro ou responsável", identification.get("pregoeiro")),
        ("Modo de disputa", triagem.get("modo_disputa")),
        ("Critério de julgamento", triagem.get("criterio_julgamento")),
        ("Modalidade de contratação", triagem.get("locacao_ou_aquisicao")),
        ("Vigência", triagem.get("vigencia_contrato")),
        ("Prorrogação", triagem.get("preve_prorrogacao")),
        ("Prazo de entrega ou instalação", triagem.get("prazo_entrega")),
        ("Local de entrega ou instalação", triagem.get("local_entrega_resumo")),
    ])
    section("Habilitação e requisitos técnicos", [
        ("Qualificação técnica e atestados", triagem.get("qualificacao_tecnica")),
        ("CREA ou conselho", triagem.get("exige_crea_conselho")),
        ("Vistoria obrigatória", triagem.get("vistoria_obrigatoria")),
        ("Documentação específica", triagem.get("documentacao_especifica_pf")),
        ("Amostra ou prova de conceito", triagem.get("amostra_ou_poc")),
        ("Garantia", triagem.get("garantia_resumo")),
        ("Carta de garantia do fabricante", triagem.get("carta_garantia_fabricante")),
        ("Vigilante armado ou apoio tático", triagem.get("vigilante_armado_apoio_tatico")),
        ("Sistema legado", triagem.get("sistema_legado")),
        ("Software solicitado", triagem.get("software_solicitado")),
        ("Descritivos no edital", triagem.get("localizacao_descritivos")),
    ])
    if triagem.get("eh_monitoramento_eletronico"):
        mon = triagem.get("bloco_monitoramento") or {}
        section("Monitoramento eletrônico", [
            ("Ronda ou pronta resposta", mon.get("ronda_pronta_resposta")),
            ("Responsabilidade pela internet", mon.get("responsabilidade_internet")),
            ("Sede local", mon.get("exige_sede_local")),
            ("Licença ambiental", mon.get("licenca_ambiental")),
        ])
    items = [i for i in triagem.get("tabela_itens_resumo") or [] if isinstance(i, dict)]
    if items:
        lines.extend(["", "Itens e materiais"])
        for item in items:
            quantity = item.get("quantidade")
            parts = [item.get("item"), "" if quantity is None else str(quantity), item.get("unidade")]
            lines.append(" ".join(str(v) for v in parts if v))
    section("Locais", [(loc.get("lote_ou_unidade") or "Local", loc.get("endereco"))
                       for loc in triagem.get("locais_detalhados") or [] if isinstance(loc, dict)])
    return "\n".join(lines)

