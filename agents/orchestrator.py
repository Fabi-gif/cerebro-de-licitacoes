import json
import os
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional

from agents.prompts import (
    build_auditoria_prompt,
    build_kit_prompt,
    build_learning_compare_prompt,
    build_learning_legacy_prompt,
    build_spec_judge_prompt,
    build_spec_search_prompt,
    build_triagem_prompt,
)
from core.erros import Aviso, mensagem
from core.privacidade import SomenteLocal
from core.aderencia import chave, dados_edital, item_para_revisao, lista_textos, verificar_fabricacao
from core.candidatos import escolher_candidato, identidade, opcoes_locais, preencher_opcao_local
from core.database import (
    PREGOES_DIR,
    get_pregao,
    get_setting,
    list_catalog,
    list_lessons,
    list_rules,
    update_pregao,
)
from core.gemini_rest import GeminiEmEspera, GeminiRestClient
from core.xlsx_stdlib import generate_pricing_workbook, read_xlsx_to_text
from core.valores import numero



def _validar_lista(resultado, campo):
    elementos = resultado.get(campo, [])
    if not isinstance(elementos, list) or any(not isinstance(v, dict) for v in elementos):
        raise Aviso(f"O Gemini devolveu o campo {campo} em formato inválido. Tente novamente.")


def _validar_aprendizado(resultado):
    if not isinstance(resultado, dict) or not {"licoes_sugeridas", "catalogo_sugerido"}.intersection(resultado):
        raise Aviso("O Gemini não devolveu as sugestões de aprendizado no formato esperado.")
    for campo in ("licoes_sugeridas", "catalogo_sugerido"):
        _validar_lista(resultado, campo)
    return resultado


def _clean_extracted(val: Any) -> str:
    txt = str(val or "").strip()
    low = txt.lower()
    if not txt or any(low.startswith(p) for p in ("não informado", "nao informado", "não mencionado", "nao mencionado", "não consta", "nao consta", "n/a", "nenhum")):
        return ""
    return txt


def compose_auto_title(identificacao: Dict[str, Any], fallback_title: str = "", pattern: Optional[str] = None) -> str:
    """Monta automaticamente o nome do pregão a partir dos dados lidos do edital."""
    pat = (pattern or get_setting("auto_title_pattern", "pregao_orgao_pregoeiro") or "pregao_orgao_pregoeiro").strip()
    num = _clean_extracted(identificacao.get("numero_pregao"))
    sigla = _clean_extracted(identificacao.get("orgao_sigla"))
    orgao = _clean_extracted(identificacao.get("orgao"))
    pregoeiro = _clean_extracted(identificacao.get("pregoeiro"))

    org_short = sigla or (orgao[:42].strip() if orgao else "")
    base_edital = ""
    if num and org_short:
        base_edital = num if org_short.lower() in num.lower() else f"{num} - {org_short}"
    else:
        base_edital = num or org_short or fallback_title or "Edital sem identificação"

    if pat == "pregao_orgao":
        return base_edital

    if pat == "pregoeiro_pregao":
        if pregoeiro:
            return f"{pregoeiro} — {base_edital}"
        return base_edital

    # Padrão default: pregao_orgao_pregoeiro
    if pregoeiro:
        return f"{base_edital} | Pregoeiro: {pregoeiro}"
    return base_edital


def _get_pregao_files(pregao: Dict[str, Any]) -> List[str]:
    files_info = json.loads(pregao.get("files_json") or "[]")
    paths = [f.get("path", "") for f in files_info]
    missing = [f.get("name", "Anexo") for f in files_info if not os.path.isfile(f.get("path", ""))]
    if missing:
        raise Aviso("Há anexos ausentes na pasta do pregão. Confira os arquivos cadastrados.")
    if not paths:
        raise Aviso("Este pregão não tem anexos disponíveis.")
    return paths


class BrainOrchestrator:
    def __init__(self, api_key: Optional[str] = None):
        self.gemini = GeminiRestClient(api_key=api_key)

    def run_agent1_triagem(
        self,
        pregao_id: int,
        status_cb: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        pregao = get_pregao(pregao_id)
        if not pregao:
            raise Aviso("Pregão não encontrado.")
        file_paths = _get_pregao_files(pregao)
        if not file_paths:
            raise Aviso("Nenhum arquivo encontrado neste pregão.")

        rules = list_rules(fase="Triagem", only_active=True)
        lessons = list_lessons(status="ativa")
        result = self.gemini.generate_json(
            prompt=build_triagem_prompt(rules, lessons),
            file_paths=file_paths,
            temperature=0.1,
            status_cb=status_cb,
        )

        if not isinstance(result, dict) or not isinstance(result.get("identificacao"), dict):
            raise Aviso("A triagem voltou sem identificação estruturada. Tente novamente.")
        for campo in ("avaliacao_regras", "tabela_itens_resumo", "locais_detalhados"):
            _validar_lista(result, campo)
        id_blk = result["identificacao"]
        pregoeiro_nome = _clean_extracted(id_blk.get("pregoeiro"))
        upd_fields: Dict[str, Any] = {
            "orgao": id_blk.get("orgao", ""),
            "numero_pregao": id_blk.get("numero_pregao", pregao["titulo"]),
            "pregoeiro": pregoeiro_nome,
            "valor_estimado": str(result.get("valor_referencia", "")),
            "data_abertura": id_blk.get("data_abertura", ""),
            "prazo_impugnacao": id_blk.get("prazo_impugnacao", ""),
            "triagem_json": json.dumps(result, ensure_ascii=False),
        }
        if pregao.get("boss_decision") in (None, "", "Pendente"):
            upd_fields["status"] = "Aguardando decisão"

        # Automação de nome: renomeia automaticamente se criado sem título (auto_named=1)
        if pregao.get("auto_named") or str(pregao.get("titulo", "")).startswith("Lendo edital:"):
            upd_fields["titulo"] = compose_auto_title(id_blk, fallback_title=pregao.get("titulo", ""))

        update_pregao(pregao_id, **upd_fields)
        return result

    @staticmethod
    def apply_auto_title(pregao_id: int, pattern: Optional[str] = None) -> str:
        pregao = get_pregao(pregao_id)
        if not pregao:
            raise Aviso("Pregão não encontrado.")
        triagem = json.loads(pregao["triagem_json"]) if pregao.get("triagem_json") else None
        if not triagem:
            raise Aviso("Rode primeiro o Agente 1 (Triagem) para ler os dados do edital.")
        id_blk = triagem.get("identificacao", {})
        new_title = compose_auto_title(id_blk, fallback_title=pregao.get("titulo", ""), pattern=pattern)
        update_pregao(pregao_id, titulo=new_title, auto_named=1)
        return new_title

    def run_agent2_auditoria(
        self,
        pregao_id: int,
        status_cb: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        pregao = get_pregao(pregao_id)
        if not pregao:
            raise Aviso("Pregão não encontrado.")
        file_paths = _get_pregao_files(pregao)
        rules = list_rules(fase="Auditoria", only_active=True)
        lessons = list_lessons(status="ativa")
        result = self.gemini.generate_json(
            prompt=build_auditoria_prompt(rules, lessons),
            file_paths=file_paths,
            temperature=0.15,
            status_cb=status_cb,
        )
        if not isinstance(result, dict) or "achados" not in result:
            raise Aviso("A auditoria voltou sem a lista de achados. Tente novamente.")
        _validar_lista(result, "achados")
        update_pregao(pregao_id, auditoria_json=json.dumps(result, ensure_ascii=False), status="Em Análise (Fase 2)")
        return result

    def run_agent3_kit(
        self,
        pregao_id: int,
        status_cb: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        pregao = get_pregao(pregao_id)
        if not pregao:
            raise Aviso("Pregão não encontrado.")
        file_paths = _get_pregao_files(pregao)
        rules = list_rules(fase="Engenharia", only_active=True)
        lessons = list_lessons(status="ativa")
        result = self.gemini.generate_json(
            prompt=build_kit_prompt(rules, lessons),
            file_paths=file_paths,
            temperature=0.15,
            status_cb=status_cb,
        )

        if not isinstance(result, dict):
            raise Aviso("O mapeamento retornou em formato inválido. Tente novamente.")
        for campo in ("itens_diretos", "itens_indiretos", "lotes"):
            _validar_lista(result, campo)
        combined: List[Dict[str, Any]] = []
        for it in result.get("itens_diretos", []):
            it["tipo"] = "Direto"
            reqs = it.get("requisitos_obrigatorios") or []
            if "tem_descritivo_edital" not in it:
                it["tem_descritivo_edital"] = len(reqs) >= 2
            it.setdefault("precisa_busca_mercado", True)
            it.setdefault("marca", "")
            it.setdefault("modelo", "")
            it.setdefault("preco_unitario", None)
            it.setdefault("status_aderencia", "Pendente Cotação")
            it.setdefault("datasheet_url", "")
            combined.append(it)
        for it in result.get("itens_indiretos", []):
            it["tipo"] = "Indireto"
            if "tem_descritivo_edital" not in it:
                it["tem_descritivo_edital"] = False
            it.setdefault("precisa_busca_mercado", True)
            it.setdefault("marca", "")
            it.setdefault("modelo", "")
            it.setdefault("preco_unitario", None)
            it.setdefault("status_aderencia", "Pendente Cotação")
            it.setdefault("datasheet_url", "")
            combined.append(it)

        if not combined:
            raise Aviso("A leitura não identificou itens. Revise os anexos ou adicione itens manualmente.")
        # Um novo mapeamento pode ser seguido de uma pausa de cota. Conservar o
        # modelo anterior apenas como opção para o mesmo item, sem reutilizar o laudo.
        anteriores = {}
        for antigo in json.loads(pregao.get("spec_json") or "[]"):
            if all(identidade(antigo)):
                chave_item = (antigo.get("codigo"), chave(antigo.get("equipamento")))
                anteriores[chave_item] = {k: antigo.get(k) for k in ("marca", "modelo", "datasheet_url")}
        catalogo = list_catalog()
        for item in combined:
            item.update(dados_edital(item))
            anterior = anteriores.get((item.get("codigo"), chave(item.get("equipamento"))))
            if anterior and item.get("equipamento") and item.get("precisa_busca_mercado"):
                item["alternativas"] = [anterior]
            item.update(preencher_opcao_local(item, catalogo))
        update_pregao(
            pregao_id,
            especificacao_anterior=pregao.get("spec_json"),
            kit_json=json.dumps(result, ensure_ascii=False),
            spec_json=json.dumps(combined, ensure_ascii=False),
            status="Em Análise (Fase 2)",
        )
        return result

    @staticmethod
    def _unwrap_dict(obj: Any) -> Dict[str, Any]:
        if isinstance(obj, list):
            for el in obj:
                if isinstance(el, dict):
                    obj = el
                    break
        if not isinstance(obj, dict):
            return {}
        for nested_k in ("produto", "produto_sugerido", "equipamento_sugerido", "resultado", "item"):
            if isinstance(obj.get(nested_k), dict) and not obj.get("marca"):
                merged = dict(obj)
                merged.update(obj[nested_k])
                return merged
        return obj

    @staticmethod
    def _pick_str(d: Dict[str, Any], *keys: str) -> str:
        lower_map = {str(k).lower(): v for k, v in d.items()}
        for k in keys:
            val = d.get(k)
            if val is None:
                val = lower_map.get(k.lower())
            if val is not None and str(val).strip():
                return str(val).strip()
        return ""

    @staticmethod
    def _collect_anchor_context(items: List[Dict[str, Any]], exclude_idx: int = -1) -> List[Dict[str, Any]]:
        """Coleta itens já especificados (priorizando os que têm descritivo no edital) para guiar a compatibilidade."""
        anchors: List[Dict[str, Any]] = []
        others: List[Dict[str, Any]] = []
        for i, it in enumerate(items):
            if i == exclude_idx:
                continue
            if not all(identidade(it)) or it.get("pesquisa_local"):
                continue
            if it.get("tem_descritivo_edital"):
                anchors.append(it)
            else:
                others.append(it)
        return anchors + others

    def specify_single_item(
        self,
        item: Dict[str, Any],
        extra_instruction: str = "",
        status_cb: Optional[Callable[[str], None]] = None,
        anchor_items: Optional[List[Dict[str, Any]]] = None,
        arch_notes: str = "",
        retomar: bool = False,
    ) -> Dict[str, Any]:
        if not item.get("precisa_busca_mercado", True):
            return item
        catalogo = list_catalog()
        item = dict(preencher_opcao_local(item, catalogo))
        salvo = item.pop("candidato_para_revisao", None)
        item.pop("pesquisa_pausada", None)
        item.pop("erro_busca", None)
        if str(item.get("observacao_tecnica") or "").startswith("Erro na busca automática:"):
            item.pop("observacao_tecnica")
        if retomar and isinstance(salvo, dict) and all(identidade(salvo)):
            candidate = salvo
            used_web_search = bool(item.get("pesquisa_com_fontes"))
        else:
            prompt = build_spec_search_prompt(item, catalogo, list_lessons(status="ativa"),
                                              extra_instruction=extra_instruction,
                                              anchor_items=anchor_items, arch_notes=arch_notes)
            for tentativa in range(2):
                if tentativa:
                    if status_cb:
                        status_cb("Buscando o modelo mais próximo da mesma categoria…")
                    prompt += ("\nA busca anterior voltou sem identificação. Pesquise pela função principal. "
                               "Informe uma marca e um modelo reais mesmo com atendimento parcial. "
                               "Liste as divergências sem omitir a identificação.")
                resposta = self.gemini.generate_json(prompt=prompt, temperature=0.1, use_search=True,
                                                      status_cb=status_cb)
                used_web_search = bool(self.gemini.last_used_web_search)
                produtos = []
                for registro in resposta if isinstance(resposta, list) else [resposta]:
                    principal = self._unwrap_dict(registro)
                    produtos.append(principal)
                    for campo in ("alternativas", "candidatos"):
                        if isinstance(principal.get(campo), list):
                            produtos.extend(principal[campo])
                candidate = escolher_candidato(item, produtos, used_web_search, catalogo)
                if candidate:
                    break
                if all(identidade(item)):
                    item["erro_busca"] = "A pesquisa não encontrou outro modelo identificado. A indicação anterior foi mantida."
                    return item_para_revisao(item)
            if not candidate:
                item["erro_busca"] = "Nenhum modelo identificado após ampliar a busca. Confira a descrição do equipamento."
                item["status_aderencia"] = "Revisão Manual"
                return item_para_revisao(item)

        pausa_revisao = None
        try:
            raw_verdict = self.gemini.generate_json(
                prompt=build_spec_judge_prompt(item, candidate, anchor_items=anchor_items),
                temperature=0.05,
                use_search=False,
                status_cb=status_cb,
            )
            verdict = self._unwrap_dict(raw_verdict)
        except GeminiEmEspera as exc:
            pausa_revisao = exc
            verdict = {"status_aderencia": "Revisão Manual", "parecer_juiz": "Modelo localizado. Revisão técnica pendente."}
        except Exception:
            verdict = {
                "status_aderencia": "Revisão Manual",
                "risco_desclassificacao": "Médio",
                "parecer_juiz": "Modelo sugerido encontrado. A avaliação técnica falhou e exige revisão manual.",
            }

        updated = dict(item)
        updated.pop("pesquisa_local", None)
        updated.pop("edicao_manual", None)
        marca = self._pick_str(candidate, "marca", "brand", "fabricante")
        modelo = self._pick_str(candidate, "modelo", "model", "part_number", "codigo_modelo")
        datasheet_url = self._pick_str(candidate, "datasheet_url", "link", "url", "site_oficial", "link_oficial")

        updated["marca"] = marca
        updated["modelo"] = modelo
        updated["datasheet_url"] = datasheet_url

        est_price = (
            candidate.get("preco_medio_estimado_brl")
            or candidate.get("preco_unitario")
            or candidate.get("preco_estimado")
            or 0
        )
        if est_price and not updated.get("preco_unitario"):
            try:
                val_f = numero(est_price)
                if val_f > 0:
                    updated["preco_unitario"] = val_f
            except Exception:
                pass

        used_web = used_web_search
        updated["origem_escolha"] = candidate.get("origem_escolha") or (
            "Pesquisa Web Oficial" if used_web else "Conhecimento do Modelo (confirmar datasheet)"
        )
        updated["pesquisa_com_fontes"] = used_web_search
        matriz = [r for r in candidate.get("matriz_requisitos") or [] if isinstance(r, dict)]
        correcoes = {r["requisito"]: r for r in verdict.get("correcoes_matriz") or []
                     if isinstance(r, dict) and isinstance(r.get("requisito"), str)}
        updated["matriz_requisitos"] = [r for r in matriz if r.get("requisito") not in correcoes] + list(correcoes.values())
        verificar_fabricacao(updated, candidate)
        updated["alternativas"] = candidate.get("alternativas") if isinstance(candidate.get("alternativas"), list) else []
        updated["status_aderencia"] = verdict.get("status_aderencia") or "Revisão Manual"
        updated["risco_desclassificacao"] = verdict.get("risco_desclassificacao", "Médio")
        updated["requisitos_atendidos"] = verdict.get("requisitos_atendidos") or []
        updated["pontos_revisao"] = lista_textos(verdict.get("pontos_revisao")) + lista_textos(candidate.get("pontos_nao_confirmados"))
        if not matriz and not correcoes:
            updated["pontos_revisao"].append("A pesquisa não comparou as características do equipamento.")
        if not used_web:
            updated["pontos_revisao"].append("Busca web automática indisponível nessa chave — confirmar ficha técnica no site oficial do fabricante.")
        updated["observacao_tecnica"] = verdict.get("parecer_juiz") or candidate.get("observacao_tecnica") or candidate.get("nota", "")
        updated["erro_busca"] = ""
        if pausa_revisao:
            updated["candidato_para_revisao"] = candidate
            updated["pesquisa_pausada"] = pausa_revisao.aviso()
        return item_para_revisao(updated)

    def run_agent4_specify_all(
        self,
        pregao_id: int,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
        somente_pendentes: bool = False,
    ) -> Dict[str, Any]:
        """
        Especifica TODOS os equipamentos do kit (citados e não citados) em 2 ondas inteligentes:
          - Onda 1 (Âncoras): primeiro todos os itens QUE TÊM descritivo técnico no edital.
          - Onda 2 (Kit Compatível): em seguida todos os itens SEM descritivo e indiretos,
            usando as marcas e modelos já encontrados para conferir a compatibilidade.
        """
        pregao = get_pregao(pregao_id)
        if not pregao or not pregao.get("spec_json"):
            raise Aviso("Mapeie primeiro os itens do kit antes de especificar os modelos.")

        anterior = pregao["spec_json"]
        items: List[Dict[str, Any]] = json.loads(anterior)
        kit_obj = json.loads(pregao["kit_json"]) if pregao.get("kit_json") else {}
        arch_notes = str(kit_obj.get("observacoes_arquitetura", "") or "")

        # Seleciona todos os itens de equipamento (exclui apenas serviços puramente humanos marcados como precisa_busca_mercado=False)
        searchable = [idx for idx, it in enumerate(items) if it.get("precisa_busca_mercado", True)]
        if somente_pendentes:
            searchable = [i for i in searchable if items[i].get("pesquisa_pausada") or items[i].get("erro_busca")
                          or items[i].get("pesquisa_local") or not all(identidade(items[i]))]

        catalogo = list_catalog()
        for idx in searchable:
            items[idx] = preencher_opcao_local(items[idx], catalogo)

        wave1_anchors = [idx for idx in searchable if items[idx].get("tem_descritivo_edital")]
        wave2_compat = [idx for idx in searchable if not items[idx].get("tem_descritivo_edital")]
        ordered_targets = [(idx, "Onda 1 • Com Descritivo (Âncora)") for idx in wave1_anchors] + [
            (idx, "Onda 2 • Kit Compatível") for idx in wave2_compat
        ]

        total = len(ordered_targets)
        err_list: List[str] = []
        pausa = None

        for step, (idx, wave_label) in enumerate(ordered_targets, start=1):
            it = items[idx]
            espera_salva = it.get("pesquisa_pausada") or {}
            if somente_pendentes and (espera_salva.get("retomar_apos") or 0) > time.time():
                pausa = espera_salva
                novo = json.dumps(items, ensure_ascii=False)
                if novo != anterior:
                    update_pregao(pregao_id, especificacao_anterior=anterior, spec_json=novo)
                break
            prefix = f"[{step}/{total} | {wave_label}] {str(it.get('equipamento') or '')[:34]}"
            if progress_cb:
                progress_cb(step, total, f"{prefix} — buscando marca e modelo...")
            try:
                anchors_now = self._collect_anchor_context(items, exclude_idx=idx)

                def _sub_cb(msg: str) -> None:
                    if progress_cb:
                        progress_cb(step, total, f"{prefix} — {msg}")

                items[idx] = self.specify_single_item(
                    it,
                    status_cb=_sub_cb,
                    anchor_items=anchors_now,
                    arch_notes=arch_notes,
                    retomar=somente_pendentes,
                )
                pausa = items[idx].get("pesquisa_pausada")
                if items[idx].get("erro_busca"):
                    err_list.append(f"{it.get('codigo')}: {items[idx].get('erro_busca')}")
            except GeminiEmEspera as exc:
                pausa = exc.aviso()
                items[idx]["pesquisa_pausada"] = pausa
            except SomenteLocal:
                raise
            except Exception as exc:
                msg_e = mensagem(exc)
                if not all(identidade(it)):
                    items[idx]["status_aderencia"] = "Revisão Manual"
                items[idx]["erro_busca"] = msg_e
                err_list.append(f"{it.get('codigo')}: {msg_e[:180]}")

            novo = json.dumps(items, ensure_ascii=False)
            update_pregao(pregao_id, especificacao_anterior=anterior, spec_json=novo)
            anterior = novo
            if pausa:
                break

        ok_count = sum(all(identidade(items[i])) for i in searchable)
        return {
            "total": total,
            "ok_count": ok_count,
            "wave1_count": len(wave1_anchors),
            "wave2_count": len(wave2_compat),
            "errors": err_list,
            "pausa": pausa,
            "items": items,
        }

    def run_full_kit_pipeline(
        self,
        pregao_id: int,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
    ) -> Dict[str, Any]:
        """Fluxo unificado em 1 clique: Mapeia Kit 100% (Agente 3) + Especifica Onda 1 Âncoras e Onda 2 Compatíveis (Agente 4)."""
        if progress_cb:
            progress_cb(0, 1, "Etapa 1/2: Lendo o edital e mapeando todos os equipamentos (com e sem descritivo + indiretos)...")
        self.run_agent3_kit(
            pregao_id,
            status_cb=(lambda m: progress_cb(0, 1, f"Etapa 1/2 (Mapeamento do Kit): {m}")) if progress_cb else None,
        )
        return self.run_agent4_specify_all(pregao_id, progress_cb=progress_cb)

    @staticmethod
    def run_agent5_build_excel(pregao_id: int, margin_pct: float = 0.0) -> Dict[str, Any]:
        pregao = get_pregao(pregao_id)
        if not pregao:
            raise Aviso("Pregão não encontrado.")
        triagem = json.loads(pregao["triagem_json"]) if pregao.get("triagem_json") else {}
        auditoria_obj = json.loads(pregao["auditoria_json"]) if pregao.get("auditoria_json") else {}
        kit_obj = json.loads(pregao["kit_json"]) if pregao.get("kit_json") else {}
        items = json.loads(pregao["spec_json"]) if pregao.get("spec_json") else []

        # Se spec_json estiver vazio, aproveita automaticamente kit_json ou tabela_itens_resumo da Triagem!
        if not pregao.get("spec_json") and not items and isinstance(kit_obj, dict):
            for it in kit_obj.get("itens_diretos", []):
                c = dict(it); c["tipo"] = "Direto"; items.append(c)
            for it in kit_obj.get("itens_indiretos", []):
                c = dict(it); c["tipo"] = "Indireto"; items.append(c)
        if not pregao.get("spec_json") and not items and isinstance(triagem, dict) and triagem.get("tabela_itens_resumo"):
            for i_t, it in enumerate(triagem["tabela_itens_resumo"], start=1):
                items.append({
                    "codigo": f"D-{i_t:02d}",
                    "tipo": "Direto",
                    "equipamento": it.get("item", ""),
                    **dados_edital(it),
                    "quantidade": it.get("quantidade", 1),
                    "marca": "",
                    "modelo": "",
                    "preco_unitario": None,
                    "status_aderencia": "Pendente Cotação",
                })
        if not items:
            raise Aviso(
                "Este pregão ainda não tem itens mapeados. Rode o Agente 3 (Mapear Kit 100%) na Aba 3 antes de gerar a planilha."
            )

        catalogo = list_catalog()
        for idx, item in enumerate(items):
            sugestao = preencher_opcao_local(item, catalogo)
            items[idx] = dict(sugestao, opcoes_modelos=opcoes_locais(sugestao, catalogo))
        meta = {
            "titulo": pregao.get("titulo", ""),
            "numero_pregao": pregao.get("numero_pregao", ""),
            "orgao": pregao.get("orgao", ""),
            "objeto": triagem.get("objeto", ""),
            "valor_estimado": pregao.get("valor_estimado", ""),
            "vigencia_meses": triagem.get("vigencia_meses", 12),
        }

        folder_path = pregao.get("folder_path") or ""
        if not folder_path or not os.path.isdir(folder_path):
            folder_path = os.path.join(PREGOES_DIR, f"pregao_{pregao_id}")
            os.makedirs(folder_path, exist_ok=True)
            update_pregao(pregao_id, folder_path=folder_path)

        # Nome de arquivo estritamente ASCII seguro para download em qualquer navegador Windows
        raw_slug = pregao.get("numero_pregao") or pregao.get("titulo") or f"pregao_{pregao_id}"
        ascii_slug = "".join(c if (c.isascii() and (c.isalnum() or c in "-_")) else "_" for c in str(raw_slug))
        ascii_slug = "_".join(filter(None, ascii_slug.split("_")))[:42] or f"pregao_{pregao_id}"
        out_path = os.path.join(folder_path, f"Planilha_IA_{ascii_slug}.xlsx")

        with tempfile.NamedTemporaryFile(dir=folder_path, suffix=".xlsx", delete=False) as tmp:
            staged = tmp.name
        try:
            generate_pricing_workbook(
                output_path=staged,
                pregao_meta=meta,
                items=items,
                lotes=kit_obj.get("lotes", []),
                auditoria=auditoria_obj.get("achados", []),
                margin_pct=margin_pct,
            )
            os.replace(staged, out_path)
        finally:
            if os.path.exists(staged):
                os.remove(staged)
        update_pregao(pregao_id, ai_excel_path=out_path, status="Planilha Pronta")
        return {
            "path": out_path,
            "filename": os.path.basename(out_path),
            "items_count": len(items),
        }

    def run_agent6_learn_from_boss(
        self,
        pregao_id: int,
        boss_excel_path: str,
        status_cb: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        pregao = get_pregao(pregao_id)
        if not pregao:
            raise Aviso("Pregão não encontrado.")
        ai_txt = read_xlsx_to_text(pregao.get("ai_excel_path", "")) if pregao.get("ai_excel_path") else "(Planilha IA não gerada)"
        boss_txt = read_xlsx_to_text(boss_excel_path)
        if not boss_txt:
            raise Aviso("Não foi possível ler dados da planilha final.")
        res = self.gemini.generate_json(
            prompt=build_learning_compare_prompt(ai_txt, boss_txt, pregao.get("outcome", ""), pregao.get("outcome_notes", "")),
            temperature=0.2,
            status_cb=status_cb,
        )
        _validar_aprendizado(res)
        update_pregao(pregao_id, boss_excel_path=boss_excel_path)
        return res

    def run_agent6_learn_legacy(
        self,
        excel_path: str,
        status_cb: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        txt = read_xlsx_to_text(excel_path)
        if not txt:
            raise Aviso("A planilha enviada parece estar vazia.")
        res = self.gemini.generate_json(
            prompt=build_learning_legacy_prompt(txt, os.path.basename(excel_path)),
            temperature=0.2,
            status_cb=status_cb,
        )
        return _validar_aprendizado(res)
