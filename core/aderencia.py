"""Interpretação comum ao painel e ao Excel para os dados de cada equipamento."""
import re
import unicodedata
from urllib.parse import urlsplit
from core.valores import numero


def chave(valor):
    texto = unicodedata.normalize("NFKD", str(valor or "").casefold())
    return " ".join(re.findall(r"[a-z0-9]+", "".join(c for c in texto if not unicodedata.combining(c))))


def texto(valor):
    return valor.strip() if isinstance(valor, str) else ""


def lista_textos(valor):
    campos = valor if isinstance(valor, list) else [valor]
    return [campo.strip() for campo in campos if texto(campo)]


def url_fonte(valor):
    try:
        url = urlsplit(texto(valor))
        return texto(valor) if url.scheme in ("https", "http") and url.hostname else ""
    except ValueError:
        return ""


def clausula(dados):
    dados = dados if isinstance(dados, dict) else {}
    fonte, trecho = texto(dados.get("fonte")), texto(dados.get("trecho"))
    opcoes = {"sim": "Sim", "nao": "Não", "condicional": "Condicional"}
    resposta = opcoes.get(chave(dados.get("resposta"))) if fonte and trecho else None
    return {"resposta": resposta or "Não esclarecido", "fonte": fonte, "trecho": trecho}


def dados_edital(item):
    refs = []
    for ref in item.get("referencias_edital") or []:
        if isinstance(ref, dict) and (texto(ref.get("marca")) or texto(ref.get("modelo"))):
            refs.append({**{k: texto(ref.get(k)) for k in ("marca", "modelo", "fonte", "trecho")},
                         "confirmacao": clausula(ref.get("confirmacao"))})
    return {"referencias_edital": refs, "fora_de_linha": clausula(item.get("fora_de_linha"))}


def matriz_tecnica(item):
    """Mantém a ordem do edital e torna visíveis exigências omitidas pela pesquisa."""
    linhas = {}
    for requisito in lista_textos(item.get("requisitos_obrigatorios")):
        linhas[requisito] = []
    # A chave preserva números e sinais de comparação, inclusive < e >.
    def identidade(s):
        return " ".join(s.casefold().split())
    nomes = {identidade(r): r for r in linhas}
    situacoes = {"atende": "Atende", "superior": "Superior", "nao atende": "Não atende"}
    for row in item.get("matriz_requisitos") or []:
        if not isinstance(row, dict) or not texto(row.get("requisito")):
            continue
        req = texto(row["requisito"])
        nome = nomes.setdefault(identidade(req), req)
        status = situacoes.get(chave(row.get("status")), "Inconclusivo")
        valor = texto(row.get("valor_produto"))
        fonte = url_fonte(row.get("fonte"))
        if not fonte and valor:
            fonte = url_fonte(item.get("datasheet_url"))
        evidencia = texto(row.get("evidencia"))
        if not (item.get("pesquisa_com_fontes") and item.get("marca") and item.get("modelo")
                and valor and fonte and evidencia):
            status = "Inconclusivo"
        linhas.setdefault(nome, []).append(dict(requisito=nome, valor_produto=valor, status=status,
                                                fonte=fonte, evidencia=evidencia))
    resultado = []
    for nome, rows in linhas.items():
        if not rows:
            resultado.append(dict(requisito=nome, valor_produto="", status="Inconclusivo",
                                  fonte="", evidencia="Requisito sem comprovação na pesquisa."))
        elif len({r["status"] for r in rows} - {"Superior", "Atende"}) and len({r["status"] for r in rows}) > 1:
            resultado.append(dict(requisito=nome, valor_produto=" / ".join(r["valor_produto"] for r in rows),
                                  status="Inconclusivo", fonte="", evidencia="A pesquisa trouxe conclusões divergentes."))
        else:
            resultado.append(rows[0])
    return resultado


def item_para_revisao(item):
    item = {**item, **dados_edital(item)}
    for campo in ("quantidade", "preco_unitario"):
        if campo in item and item[campo] is not None:
            try:
                item[campo] = numero(item[campo])
            except ValueError:
                item[campo] = None
    matriz = matriz_tecnica(item)
    item["matriz_requisitos"] = matriz
    if item.get("status_aderencia") == "Aprovado Chefe":
        item["status_aderencia"] = "Aprovado"
    status = item.get("status_aderencia")
    notas = lista_textos(item.get("pontos_revisao"))
    item["pontos_revisao"] = notas
    if any(r["status"] == "Não atende" for r in matriz):
        item["status_aderencia"] = "Não atende"
    elif status == "Não atende":
        item["status_aderencia"] = "Revisão Manual"
    elif status == "100% Aderente" and not (
        matriz and all(r["status"] in ("Atende", "Superior") for r in matriz)
        and texto(item.get("marca")) and texto(item.get("modelo"))
        and item.get("pesquisa_com_fontes") and not notas
    ):
        item["status_aderencia"] = "Revisão Manual"
    item.pop("indicacao", None)
    if (item.get("marca") and item.get("modelo") and item.get("origem_escolha")
            and item.get("status_aderencia") not in ("100% Aderente", "Aprovado")):
        ok = sum(r["status"] in ("Atende", "Superior") for r in matriz)
        item["indicacao"] = (f"Opção para revisão · {ok} de {len(matriz)} atendidos"
                             if matriz else "Opção para revisão")
    return item


def verificar_fabricacao(item, candidato):
    fonte = url_fonte(candidato.get("fonte_linha"))
    evidencia = texto(candidato.get("evidencia_linha"))
    situacoes = {"em linha": "Em linha", "fora de linha": "Fora de linha", "descontinuado": "Fora de linha"}
    situacao = situacoes.get(chave(candidato.get("situacao_linha")), "Inconclusivo")
    if not (item["pesquisa_com_fontes"] and fonte and evidencia):
        situacao = "Inconclusivo"
    item.update(situacao_linha=situacao, fonte_linha=fonte, evidencia_linha=evidencia)
    regra = dados_edital(item)["fora_de_linha"]
    aceita = regra["resposta"]
    if aceita == "Sim" or (situacao != "Fora de linha" and aceita == "Não esclarecido"):
        return
    status = "Inconclusivo"
    if situacao == "Em linha":
        status = "Atende"
    elif situacao == "Fora de linha" and aceita == "Não":
        status = "Não atende"
    detalhes = [evidencia, regra["fonte"], regra["trecho"]]
    if status == "Inconclusivo":
        detalhes.append("Conferir a situação do modelo e as condições do edital.")
    item["matriz_requisitos"].append(dict(requisito="Condição de fornecimento de equipamento fora de linha",
                                         valor_produto=situacao, status=status, fonte=fonte,
                                         evidencia=" · ".join(filter(None, detalhes))))
