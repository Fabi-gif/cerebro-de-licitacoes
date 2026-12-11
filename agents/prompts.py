from typing import Any, Dict, List, Optional


REGRAS_REFERENCIAS = """Para cada item, procure marcas e modelos no texto corrido, tabelas,
memoriais, TR e anexos. Copie cada referência vinculada ao equipamento a fornecer, mesmo
se houver várias ou se só a marca ou o modelo estiver indicado. Registre a citação literal
e sua localização (documento, cláusula/item ou página). Exclua marcas de equipamentos
existentes citados apenas para integração. Nunca complete uma marca ou modelo por inferência.
Para cada referência, informe se o edital DECLARA que ela atende ao solicitado. A simples
menção, inclusive como exemplo, não comprova atendimento. Em separado, informe se o edital
aceita equipamento descontinuado, fora de linha ou fora de fabricação para esse item.
Considere cláusulas gerais e exceções por lote/item. Para ambas as perguntas use Sim, Não,
Condicional ou Não esclarecido. Registre condições no trecho. Quando os textos se contradizem
sem resolução, use Não esclarecido e cite o conflito. Fundamente cada resposta no edital,
sem deduzir autorização ou proibição do silêncio. Exigência de produto novo por si só não
responde se é permitido fornecer equipamento fora de linha."""

FORMATO_REFERENCIAS = '''"referencias_edital": [
        {"marca": "", "modelo": "", "fonte": "", "trecho": "",
         "confirmacao": {"resposta": "Não esclarecido", "fonte": "", "trecho": ""}}
      ],
      "fora_de_linha": {"resposta": "Não esclarecido", "fonte": "", "trecho": ""}'''


def format_rules_block(rules: List[Dict[str, Any]]) -> str:
    if not rules:
        return "Nenhuma regra específica cadastrada para esta fase."
    return "\n".join(f"- [{r['severidade'].upper()}] {r['titulo']}: {r['descricao']}" for r in rules)


def format_lessons_block(lessons: List[Dict[str, Any]]) -> str:
    if not lessons:
        return "Nenhuma lição aprendida cadastrada ainda."
    return "\n".join(f"- ({ls['categoria']}) {ls['titulo']}: {ls['descricao']}" for ls in lessons)


def format_catalog_block(catalog: List[Dict[str, Any]]) -> str:
    if not catalog:
        return "Catálogo interno ainda vazio."
    hom = [c for c in catalog if c.get("status") == "homologado"]
    ev = [c for c in catalog if c.get("status") == "evitar"]
    parts = []
    if hom:
        parts.append("EQUIPAMENTOS HOMOLOGADOS (PREFERIR SE ATENDEREM 100%):")
        for c in hom:
            parts.append(
                f"  * [{c['categoria']}] {c['marca']} {c['modelo']} | Specs: {c['especificacoes_resumo']} | Link: {c['datasheet_url']} | Preço ref: R$ {c.get('preco_referencia', 0)}"
            )
    if ev:
        parts.append("EQUIPAMENTOS A EVITAR (NUNCA INDICAR):")
        for c in ev:
            parts.append(f"  * [{c['categoria']}] {c['marca']} {c['modelo']} | Motivo: {c['motivo']}")
    return "\n".join(parts)


def build_triagem_prompt(rules: List[Dict[str, Any]], lessons: List[Dict[str, Any]]) -> str:
    return f"""Você é o AGENTE 1 (Triagem Executiva de Licitações) de uma equipe de Pré-Vendas especialista em segurança eletrônica, CFTV, alarme, redes e tecnologia.
Leia INTEGRALMENTE os documentos anexados (Edital, Termo de Referência, ETP e Anexos) e extraia com rigor absoluto todas as informações abaixo, SEM inventar nada. Quando algo não constar no edital, escreva "Não mencionado no edital".

=== REGRAS (PLAYBOOK PARA GO/NO-GO) ===
{format_rules_block(rules)}

=== LIÇÕES APRENDIDAS RECENTES ===
{format_lessons_block(lessons)}

=== INSTRUÇÕES OBRIGATÓRIAS DE EXTRAÇÃO ===
Responda TODOS os pontos a seguir em JSON estruturado:
1. Identificação: número/nome exato do pregão ou edital (ex: PE 25/2026), nome completo do órgão, sigla curta do órgão (ex: DPE-RO), nome do Pregoeiro / Agente de Contratação / Responsável pela licitação (procure no cabeçalho, preâmbulo, portaria de designação e assinaturas eletrônicas do edital; se não houver nome explícito do pregoeiro, informe o nome de quem assina o edital seguido de ' (Assinante)', ou 'Não informado'), data de abertura e prazo final de impugnação/esclarecimentos.
2. MODO DE DISPUTA (aberto, fechado ou aberto e fechado), CRITÉRIO DE JULGAMENTO, VALOR DE REFERÊNCIA e VIGÊNCIA DO CONTRATO (e número inteiro estimado de meses).
3. Se trata de locação, comodato, serviço continuado ou aquisição? Prevê prorrogação da vigência?
4. Objeto completo, prazo de entrega/instalação e local de entrega/instalação.
5. Exige amostra ou prova de conceito (PoC)?
6. Principais itens e resumo da tabela de itens/materiais com quantidades.
7. Garantia: tempo de garantia pedido, se é pela fabricante e se pede carta de garantia do fabricante.
8. Qualificações técnicas ou atestados necessários (incluindo percentuais/quantidades), se exige registro do atestado ou da empresa/RT no CREA, CRT ou conselho competente.
9. Exige vistoria obrigatória ou facultativa?
10. Documentações específicas: registro/autorização na Polícia Federal, empresa de vigilância ou outro registro?
11. Pede vigilante armado ou apoio tático?
12. Menciona algum sistema legado ou já existente?
13. BLOCO CONDICIONAL: defina "eh_monitoramento_eletronico": true SOMENTE se o objeto tratar de monitoramento ou vigilância eletrônica. Se true, preencha ronda/pronta resposta, internet (contratada ou contratante), sede local e licença ambiental. Se false, deixe bloco_monitoramento com campos vazios.
14. Locais detalhados de instalação (ou entrega, se aquisição sem instalação).
15. Solicitação de software (nuvem, VMS, app, monitoramento/armazenamento de câmeras/alarme).
16. Localização exata dos descritivos de equipamentos no edital (qual anexo e quais páginas).
17. AVALIAÇÃO DAS REGRAS: avalie CADA regra listada no Playbook acima contra o edital e marque status como "BLOQUEIO", "ALERTA" ou "OK", citando a página/item do edital como evidência.
18. Na tabela de itens: {REGRAS_REFERENCIAS}

RETORNE APENAS ESTE JSON EXATO:
{{
  "identificacao": {{
    "numero_pregao": "",
    "orgao": "",
    "orgao_sigla": "",
    "pregoeiro": "",
    "data_abertura": "",
    "prazo_impugnacao": "",
    "sistema_eletronico": ""
  }},
  "veredito_regras": "VIAVEL | ATENCAO | BLOQUEIO",
  "avaliacao_regras": [
    {{
      "regra": "",
      "status": "OK | ALERTA | BLOQUEIO",
      "evidencia": ""
    }}
  ],
  "modo_disputa": "",
  "criterio_julgamento": "",
  "valor_referencia": "",
  "vigencia_contrato": "",
  "vigencia_meses": 12,
  "locacao_ou_aquisicao": "",
  "preve_prorrogacao": "",
  "objeto": "",
  "prazo_entrega": "",
  "local_entrega_resumo": "",
  "locais_detalhados": [
    {{
      "lote_ou_unidade": "",
      "endereco": ""
    }}
  ],
  "amostra_ou_poc": "",
  "tabela_itens_resumo": [
    {{
      "item": "",
      "quantidade": "",
      {FORMATO_REFERENCIAS},
      "unidade": ""
    }}
  ],
  "garantia_resumo": "",
  "carta_garantia_fabricante": "",
  "qualificacao_tecnica": "",
  "exige_crea_conselho": "",
  "vistoria_obrigatoria": "",
  "documentacao_especifica_pf": "",
  "vigilante_armado_apoio_tatico": "",
  "sistema_legado": "",
  "eh_monitoramento_eletronico": false,
  "bloco_monitoramento": {{
    "ronda_pronta_resposta": "",
    "responsabilidade_internet": "",
    "exige_sede_local": "",
    "licenca_ambiental": ""
  }},
  "software_solicitado": "",
  "localizacao_descritivos": "",
  "pontos_criticos": [""]
}}
"""


def build_auditoria_prompt(rules: List[Dict[str, Any]], lessons: List[Dict[str, Any]]) -> str:
    return f"""Você é o AGENTE 2 (Auditor Jurídico-Técnico de Licitações, especialista na Lei nº 14.133/2021 e em projetos de segurança eletrônica/TI).
Faça um pente-fino minucioso cruzando EDITAL × TERMO DE REFERÊNCIA × ANEXOS × PLANILHAS × MINUTA DE CONTRATO para encontrar inconsistências REAIS, concretas e acionáveis que fundamentem pedidos de ESCLARECIMENTO ou IMPUGNAÇÃO válidos.

=== REGRAS DE AUDITORIA DA EMPRESA ===
{format_rules_block(rules)}

=== LIÇÕES APRENDIDAS ===
{format_lessons_block(lessons)}

=== O QUE PROCURAR ATIVAMENTE ===
1. Contradições de prazos (ex.: prazo contado da OS no TR vs assinatura do contrato na Proposta; validade da proposta diferente entre anexos).
2. Contradições técnicas (ex.: armazenamento "máximo 30 dias" vs "mínimo 30 dias"; exigências incompatíveis entre equipamentos).
3. Cláusulas abusivas ou inexequíveis (ex.: transferência de propriedade intelectual/código-fonte de softwares comerciais/VMS de prateleira).
4. Direcionamento velado ou especificação excessivamente restritiva (ex.: abertura f/1.2 rara em câmera padrão, log de 10.000 eventos em central local, certificações sem amparo legal).
5. Erros aritméticos, divergência de quantitativos entre anexos ou omissões que impeçam precificar.
6. Exigências de habilitação restritivas ou ilegais frente à Lei 14.133/2021.

IMPORTANTE: Só reporte achados REAIS encontrados nos documentos, citando item/cláusula/anexo e página exata. Para cada achado, redija uma minuta formal pronta para protocolar.

RETORNE APENAS ESTE JSON EXATO:
{{
  "resumo_auditoria": "",
  "achados": [
    {{
      "tipo": "Impugnação | Esclarecimento",
      "gravidade": "Alta | Média | Baixa",
      "categoria": "Técnica | Jurídica | Prazo | Financeira/Planilha",
      "referencia": "Ex: TR item 7.2.1 (pg. 34) vs Anexo III (pg. 118)",
      "problema": "",
      "impacto_pratico": "",
      "fundamentacao": "",
      "minuta_pronta": ""
    }}
  ]
}}
"""


def format_anchor_context(anchor_items: List[Dict[str, Any]]) -> str:
    if not anchor_items:
        return "Nenhum equipamento âncora definido ainda (este é um dos primeiros itens do kit)."
    lines = []
    for a in anchor_items:
        tag = "COM DESCRITIVO NO EDITAL (ÂNCORA)" if a.get("tem_descritivo_edital") else "JÁ DEFINIDO NO KIT"
        mm = f"{a.get('marca', '')} {a.get('modelo', '')}".strip() or "Em definição"
        reqs = "; ".join(str(r) for r in (a.get("requisitos_obrigatorios") or [])[:6])
        lines.append(
            f"- [{tag}] {a.get('codigo', '')} | {a.get('equipamento', '')} (Qtd: {a.get('quantidade', 1)}) "
            f"=> ESCOLHIDO: {mm} | Specs-chave: {reqs}"
        )
    return "\n".join(lines)


def build_kit_prompt(rules: List[Dict[str, Any]], lessons: List[Dict[str, Any]]) -> str:
    return f"""Você é o AGENTE 3 (Engenheiro Sênior de Pré-Vendas em Segurança Eletrônica, CFTV, Alarme, Redes e TI).
Leia o Termo de Referência e TODOS os Anexos de Especificações/Quantitativos e mapeie 100% dos equipamentos necessários para o projeto funcionar perfeitamente, tanto os citados no edital (com ou sem descritivo técnico) quanto os equipamentos indiretos/complementares não citados em linha própria.

=== REGRAS DE ENGENHARIA DA EMPRESA ===
{format_rules_block(rules)}

=== LIÇÕES APRENDIDAS ===
{format_lessons_block(lessons)}

=== TAREFA ===
1. ITENS DIRETOS (citados na planilha/anexo do edital):
   - Extraia TODOS os equipamentos listados na tabela/anexo do edital, com quantidade TOTAL exata.
   - Defina "tem_descritivo_edital": true quando o edital trouxer especificações técnicas detalhadas para aquele item (resolução, lente, PoE, ONVIF, canais, zonas, etc.), listando TODOS os requisitos em "requisitos_obrigatorios".
   - Defina "tem_descritivo_edital": false quando o item for citado no edital SEM especificação técnica detalhada (nesse caso, na etapa seguinte ele será especificado para ser 100% compatível com os equipamentos âncora que possuem descritivo).
2. ITENS INDIRETOS / COMPLEMENTARES (obrigatórios para o kit funcionar 100%):
   - Varra todo o texto do TR procurando equipamentos/componentes exigidos ou tecnicamente indispensáveis para o kit operar 100% (ex.: rack dedicado, nobreaks, switches PoE, HDs próprios para CFTV em par para RAID 1, teclados de alarme, sirenes digitais, baterias de backup 24h, módulos 4G/Wi-Fi, fontes, conectores/cabeamento, licenças/software VMS).
- Para equipamentos físicos ou softwares, marque "precisa_busca_mercado": true, inclusive se não houver modelo com aderência integral. Use false apenas para serviços sem equipamento ou software a especificar.
   - Defina "tem_descritivo_edital": true SOMENTE se o edital especificar detalhes técnicos para aquele componente indireto; caso contrário, false.
3. LOTES (se houver divisão por lotes): extraia a lista de lotes com nome, endereço, resumo de itens e valor estimado.
4. REFERÊNCIAS E CONDIÇÕES DE FORNECIMENTO: {REGRAS_REFERENCIAS}
   Quando não identificar referência, retorne referencias_edital como lista vazia.
   Preserve valores, unidades, limites e sentido de cada requisito obrigatório em linhas separadas.

RETORNE APENAS ESTE JSON EXATO:
{{
  "observacoes_arquitetura": "",
  "itens_diretos": [
    {{
      "codigo": "D-01",
      "tipo": "Direto",
      "categoria": "Ex: Câmera IP Externa",
      "equipamento": "Descrição clara resumida",
      "quantidade": 1,
      "unidade": "Unidade",
      "referencia_edital": "Anexo A item 01 (pg. 56)",
      {FORMATO_REFERENCIAS},
      "tem_descritivo_edital": true,
      "requisitos_obrigatorios": ["Requisito 1", "Requisito 2"],
      "precisa_busca_mercado": true
    }}
  ],
  "itens_indiretos": [
    {{
      "codigo": "I-01",
      "tipo": "Indireto",
      "categoria": "Ex: Switch PoE / HD CFTV / Nobreak / Teclado / Sirene",
      "equipamento": "Descrição clara do componente complementar",
      "quantidade": 1,
      "unidade": "Unidade",
      "justificativa_inclusao": "Exigido no TR item X / necessário para compatibilidade com o kit",
      {FORMATO_REFERENCIAS},
      "tem_descritivo_edital": false,
      "requisitos_obrigatorios": ["Especificação ou compatibilidade necessária"],
      "precisa_busca_mercado": true
    }}
  ],
  "lotes": [
    {{
      "lote": "1",
      "nome": "",
      "endereco": "",
      "resumo_itens": "",
      "valor_estimado": 0.0
    }}
  ]
}}
"""


def build_spec_search_prompt(
    item: Dict[str, Any],
    catalog: List[Dict[str, Any]],
    lessons: List[Dict[str, Any]],
    extra_instruction: str = "",
    anchor_items: Optional[List[Dict[str, Any]]] = None,
    arch_notes: str = "",
) -> str:
    reqs_list = item.get("requisitos_obrigatorios") or []
    reqs_txt = "\n".join(f"  - {r}" for r in reqs_list) if reqs_list else "  - Avalie a compatibilidade com os itens já especificados."
    extra_blk = f"\n=== INSTRUÇÃO EXTRA DA PRÉ-VENDAS ===\n{extra_instruction}\n" if extra_instruction else ""
    has_spec = bool(item.get("tem_descritivo_edital", bool(reqs_list)))

    if has_spec:
        mode_guidance = """=== MODO DE ESPECIFICAÇÃO: ITEM ÂNCORA (COM DESCRITIVO NO EDITAL) ===
1. Priorize atendimento integral aos requisitos, inclusive por características superiores.
2. Se nenhum produto atender integralmente, indique o modelo real mais próximo e detalhe as divergências.
3. Mantenha coerência de ecossistema com os demais equipamentos âncora já escolhidos (ex.: câmeras + NVR + VMS do mesmo ecossistema quando o edital exigir plataforma única integrada; sensores compatíveis com a central de alarme)."""
    else:
        mode_guidance = """=== MODO DE ESPECIFICAÇÃO: ITEM SEM DESCRITIVO / COMPLEMENTAR DO KIT ===
1. Este item NÃO possui descritivo detalhado próprio no edital (ou é item indireto/complementar necessário para o kit funcionar 100%).
2. Sua decisão DEVE se basear diretamente nos EQUIPAMENTOS ÂNCORA JÁ ESCOLHIDOS abaixo para montar um kit 100% coerente e funcional:
   - Se for Switch PoE: padrão PoE (802.3af/at), número de portas e potência compatíveis com as câmeras escolhidas.
   - Se for HD: linha própria para CFTV (WD Purple / Seagate SkyHawk) compatível com as baias/RAID e dias de gravação do NVR escolhido.
   - Se for Teclado, Sirene, Bateria ou Módulo 4G/Wi-Fi: obrigatoriamente compatível (mesma linha/fabricante/protocolo) com a Central de Alarme escolhida.
   - Se for Nobreak ou Rack: potência (VA/W) e espaço físico (U) adequados para sustentar e alojar o NVR, Switch e equipamentos escolhidos.
   - Se for Software/VMS: plataforma oficial compatível com o NVR/câmeras escolhidos.
3. Procure marca e modelo reais, disponíveis para fornecimento e compatíveis com o kit."""

    return f"""Você é o AGENTE 4A (Engenheiro Especialista de Produtos e Integração de Kits para Licitações).
Encontre um equipamento real para fornecimento no Brasil, com marca e modelo exatos.
Para todo equipamento ou software, procure primeiro o atendimento integral. Se faltar comprovação
ou houver divergências, preencha marca e modelo com a opção real mais próxima da mesma função.
Compare até três candidatos. Priorize a compatibilidade essencial com o kit e os requisitos
comprovadamente atendidos. Em empate, prefira menos divergências e depois a melhor documentação.
Uma incompatibilidade deve constar da matriz mesmo quando for a melhor opção disponível.
Nunca preencha com "N/A", "a definir", famílias genéricas ou modelos inventados.
Se a combinação exata não existir, amplie a busca por função e fabricante antes de desistir.
Ordene as alternativas por proximidade e use somente dados do respectivo modelo em cada matriz.

{mode_guidance}

=== ARQUITETURA GERAL DO PROJETO ===
{arch_notes or "Solução integrada conforme Termo de Referência."}

=== EQUIPAMENTOS ÂNCORA E ITENS JÁ ESCOLHIDOS NESTE KIT (BASE OBRIGATÓRIA DE COMPATIBILIDADE) ===
{format_anchor_context(anchor_items or [])}

=== CATÁLOGO INTERNO DA EMPRESA (CONSULTE PRIMEIRO) ===
{format_catalog_block(catalog)}

=== LIÇÕES E PREFERÊNCIAS ===
{format_lessons_block(lessons)}

=== ITEM A ESPECIFICAR AGORA ===
Código: {item.get('codigo')} | Tipo: {item.get('tipo')} | Possui descritivo no edital: {"Sim" if has_spec else "Não (compatibilizar com o kit)"}
Equipamento: {item.get('equipamento')}
Categoria: {item.get('categoria')}
Quantidade do projeto: {item.get('quantidade')}
Justificativa / Referência: {item.get('referencia_edital') or item.get('justificativa_inclusao') or ''}
Referências transcritas do edital: {item.get('referencias_edital') or []}
O edital permite equipamento fora de linha? {item.get('fora_de_linha') or 'Não esclarecido'}
Avalie primeiro o modelo citado. Se ele divergir ou se houver alternativa mais adequada,
identifique o produto efetivamente proposto e explique a escolha. A citação não comprova
nenhuma característica. Prefira produto em linha. Apure a situação comercial do modelo
exato em fonte oficial do fabricante. Estoque de revenda não comprova fabricação atual.
Requisitos / Critérios:
{reqs_txt}
{extra_blk}
=== REGRAS DA PESQUISA OFICIAL ===
1. Pesquise em sites oficiais de fabricantes (Intelbras, Hikvision, Dahua, Axis, Bosch, JFL, Paradox, DSC, TP-Link, Ubiquiti, Furukawa, APC, SMS, NHS, Ragtech, Seagate, Western Digital, etc.).
2. Verifique ponto a ponto no datasheet oficial. Forneça o link oficial real encontrado na pesquisa. NUNCA invente URLs.
3. Se algum requisito raro do edital não estiver explícito no datasheet, NÃO minta: sinalize em "pontos_nao_confirmados".
4. Copie literalmente cada requisito fornecido em "requisito", uma linha por requisito.
Inclua também critérios necessários de compatibilidade. Registre valor do modelo, URL oficial
e trecho ou indicação precisa na ficha. Classifique como Atende, Superior, Inconclusivo ou Não atende.
Superior é atendimento integral quando melhora um mínimo ou máximo no sentido favorável e
preserva compatibilidade. Respeite limites exatos, faixas e interfaces obrigatórias. Uma
vantagem em outro aspecto não compensa requisito descumprido. Sem comprovação, use Inconclusivo.

RETORNE EXCLUSIVAMENTE ESTE JSON:
{{
  "marca": "",
  "modelo": "",
  "origem_escolha": "Catalogo Interno | Pesquisa Web Oficial",
  "datasheet_url": "",
  "situacao_linha": "Em linha | Fora de linha | Inconclusivo",
  "fonte_linha": "",
  "evidencia_linha": "",
  "preco_medio_estimado_brl": 0.0,
  "matriz_requisitos": [
    {{
      "requisito": "",
      "valor_produto": "",
      "status": "Atende | Superior | Inconclusivo | Não atende",
      "fonte": "URL oficial do modelo",
      "evidencia": "Trecho, página ou seção da ficha"
    }}
  ],
  "pontos_nao_confirmados": [],
  "observacao_tecnica": "",
  "alternativas": [
    {{
      "marca": "",
      "modelo": "",
      "datasheet_url": "",
      "nota": "Diferenças e motivo da indicação",
      "matriz_requisitos": []
    }}
  ]
}}
"""


def build_spec_judge_prompt(
    item: Dict[str, Any],
    candidate: Dict[str, Any],
    anchor_items: Optional[List[Dict[str, Any]]] = None,
) -> str:
    return f"""Você é o AGENTE 4B (Juiz Técnico Cético / Auditor de Compatibilidade e Anti-Desclassificação).
Avalie o produto sugerido mesmo quando houver incompatibilidade ou comprovação parcial.
Preserve a identificação da opção mais próxima e detalhe o que atende, o que diverge e o que falta conferir.

EQUIPAMENTOS ÂNCORA JÁ ESCOLHIDOS NO KIT:
{format_anchor_context(anchor_items or [])}

ITEM ANALISADO:
{item}

PRODUTO SUGERIDO:
{candidate}

VERIFIQUE RIGOROSAMENTE:
1. Se o item tem descritivo no edital: algum requisito está como "Nao Atende" ou "Nao Confirmado"? Existe pegadinha técnica (ex.: f/1.2 vs f/1.6, log 10.000 eventos, certificação Inmetro)?
2. Se o item não tem descritivo (ou é complementar): ele é REALMENTE compatível (marca/protocolo/potência/capacidade física) com os equipamentos âncora já escolhidos acima?
3. O produto realmente fecha o kit 100% sem risco de desclassificação ou precisa de "Revisão Manual" no datasheet?
4. Característica comprovadamente superior no sentido permitido atende integralmente.
Não gere ressalva só pela melhoria. Para cada classificação incorreta, devolva a linha
corrigida em correcoes_matriz com o MESMO texto do requisito, valor, fonte e evidência.
Use Inconclusivo para falta de prova e Não atende para divergência comprovada.

RETORNE EXCLUSIVAMENTE ESTE JSON:
{{
  "status_aderencia": "100% Aderente | Revisão Manual | Não atende",
  "correcoes_matriz": [],
  "risco_desclassificacao": "Baixo | Médio | Alto",
  "requisitos_atendidos": ["resumo curto dos pontos validados e compatibilidade com o kit"],
  "pontos_revisao": ["o que conferir manualmente no datasheet, se houver"],
  "parecer_juiz": ""
}}
"""


def build_learning_compare_prompt(ai_excel_txt: str, boss_excel_txt: str, outcome: str = "", outcome_notes: str = "") -> str:
    return f"""Você é o AGENTE 6 (Agente Aprendiz de Pré-Vendas).
Compare a planilha inicialmente gerada pela IA com a PLANILHA FINAL para identificar alterações de marca, modelo, itens indiretos, preços e margens.

DESFECHO DO PREGÃO: {outcome}
ANOTAÇÕES DA ANALISTA: {outcome_notes}

=== PLANILHA GERADA PELA IA ===
{ai_excel_txt}

=== PLANILHA FINAL ===
{boss_excel_txt}

RETORNE EXCLUSIVAMENTE ESTE JSON:
{{
  "resumo_mudancas": "",
  "licoes_sugeridas": [
    {{
      "categoria": "Engenharia | Precificação | Marca/Modelo | Estrutura | Triagem",
      "titulo": "",
      "descricao": ""
    }}
  ],
  "catalogo_sugerido": [
    {{
      "categoria": "",
      "marca": "",
      "modelo": "",
      "especificacoes_resumo": "",
      "preco_referencia": 0.0,
      "status": "homologado | evitar",
      "motivo": ""
    }}
  ]
}}
"""


def build_learning_legacy_prompt(excel_txt: str, filename: str) -> str:
    return f"""Você é o AGENTE 6 (Agente Aprendiz de Pré-Vendas).
A usuária subiu uma PLANILHA FINAL ANTERIOR ({filename}) para treinar o sistema com o estilo da empresa.

=== CONTEÚDO DA PLANILHA ===
{excel_txt}

Extraia os padrões de precificação e composição em LIÇÕES APRENDIDAS e todos os equipamentos reais (marca, modelo e preço de referência) para o CATÁLOGO HOMOLOGADO.

RETORNE EXCLUSIVAMENTE ESTE JSON:
{{
  "resumo_analise": "",
  "licoes_sugeridas": [
    {{
      "categoria": "Engenharia | Precificação | Marca/Modelo | Estrutura",
      "titulo": "",
      "descricao": ""
    }}
  ],
  "catalogo_sugerido": [
    {{
      "categoria": "",
      "marca": "",
      "modelo": "",
      "especificacoes_resumo": "",
      "preco_referencia": 0.0,
      "status": "homologado",
      "motivo": "Extraído de planilha final"
    }}
  ]
}}
"""
