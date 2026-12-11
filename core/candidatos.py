"""Seleção de produtos, independente da aprovação técnica do equipamento."""
from core.aderencia import chave, dados_edital, lista_textos, matriz_tecnica, texto, url_fonte
from core.catalogo_base import sugestoes_fabricantes


def identidade(produto):
    def campo(*nomes):
        for nome in nomes:
            valor = texto(produto.get(nome))
            k = chave(valor)
            if k and k not in {"n a", "na", "n d", "nd", "a definir", "a confirmar",
                               "desconhecido", "indefinido", "generico", "sem modelo", "sem marca",
                               "modelo", "marca", "null", "none", "diversos"} and not k.startswith(
                                   ("nao ", "nenhum", "sem inform", "a pesquisar")):
                return valor
        return ""
    return campo("marca", "brand", "fabricante"), campo("modelo", "model", "part_number", "codigo_modelo")


def escolher_candidato(item, produtos, com_fontes, catalogo):
    proibidos = {(chave(c["marca"]), chave(c["modelo"])) for c in catalogo if c.get("status") == "evitar"}
    obrigatorios = {" ".join(r.casefold().split()) for r in lista_textos(item.get("requisitos_obrigatorios"))}
    escolhas = []
    for produto in produtos:
        if not isinstance(produto, dict):
            continue
        marca, modelo = identidade(produto)
        if not marca or not modelo or (chave(marca), chave(modelo)) in proibidos:
            continue
        candidato = dict(produto, marca=marca, modelo=modelo)
        if not isinstance(candidato.get("matriz_requisitos"), list):
            candidato["matriz_requisitos"] = []
        matriz = matriz_tecnica({**candidato, "pesquisa_com_fontes": com_fontes,
                                 "requisitos_obrigatorios": item.get("requisitos_obrigatorios")})
        linhas = [r for r in matriz if not obrigatorios or " ".join(r["requisito"].casefold().split()) in obrigatorios]
        atendidos = sum(r["status"] in ("Atende", "Superior") for r in linhas)
        desvios = sum(r["status"] == "Não atende" for r in linhas)
        # Com evidência comparável, preferir mais atendimentos e menos divergências.
        # Sem qualquer evidência, conservar a ordem de preferência da pesquisa.
        escolhas.append(((atendidos, -desvios), candidato))
    return max(escolhas, key=lambda par: par[0])[1] if escolhas else {}


def opcoes_locais(item, catalogo):
    """Lista pares completos, com as referências do próprio item em primeiro lugar."""
    if not item.get("precisa_busca_mercado", True):
        return []
    opcoes = [dict(r, origem_escolha="Referência do edital") for r in dados_edital(item)["referencias_edital"]
              if r["fonte"] and r["trecho"] and r["confirmacao"]["resposta"] != "Não"]
    opcoes.extend(dict(r, origem_escolha="Alternativa de pesquisa anterior")
                  for r in item.get("alternativas") or [] if isinstance(r, dict))
    categoria = chave(item.get("categoria"))
    if categoria and categoria not in {"outros", "equipamento", "equipamentos", "geral", "cftv", "seguranca", "ti", "infraestrutura"}:
        compativeis = [c for c in catalogo if c.get("status") == "homologado" and chave(c.get("categoria")) == categoria]
        opcoes.extend(dict(c, origem_escolha="Catálogo interno") for c in compativeis)
    opcoes.extend(sugestoes_fabricantes(item))
    vistos = {(chave(c["marca"]), chave(c["modelo"])) for c in catalogo if c.get("status") == "evitar"}
    saida = []
    for opcao in opcoes:
        marca, modelo = identidade(opcao)
        par = (chave(marca), chave(modelo))
        if not marca or not modelo or par in vistos:
            continue
        vistos.add(par)
        saida.append(dict(marca=marca, modelo=modelo, datasheet_url=url_fonte(opcao.get("datasheet_url")),
                          origem_escolha=opcao["origem_escolha"], nota=texto(opcao.get("nota"))))
    return saida


def preencher_opcao_local(item, catalogo):
    if not item.get("precisa_busca_mercado", True) or all(identidade(item)) or item.get("edicao_manual"):
        return item
    marca, modelo = identidade(item)
    candidato = next((c for c in opcoes_locais(item, catalogo)
                      if (not marca or chave(c["marca"]) == chave(marca))
                      and (not modelo or chave(c["modelo"]) == chave(modelo))), None)
    if not candidato:
        return item
    return dict(item, marca=candidato["marca"], modelo=candidato["modelo"],
                datasheet_url=url_fonte(candidato.get("datasheet_url")),
                origem_escolha=candidato["origem_escolha"], pesquisa_com_fontes=False,
                matriz_requisitos=[], situacao_linha="Inconclusivo", fonte_linha="", evidencia_linha="",
                status_aderencia="Revisão Manual", requisitos_atendidos=[], pontos_revisao=[],
                observacao_tecnica=candidato["nota"] or "Sugestão preliminar. Confira a ficha e a compatibilidade com o kit.",
                pesquisa_local=True)
