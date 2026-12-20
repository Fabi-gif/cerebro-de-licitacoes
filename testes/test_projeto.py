"""Testes offline da distribuição. Rode: python -m unittest discover -s testes -v"""
import base64
import io
import json
import os
import sqlite3
import threading
import sys
import tempfile
import unittest
import zipfile
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler
from contextlib import closing
from http.client import HTTPResponse
from pathlib import Path
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import database as db
from core.export_utils import format_boss_summary_whatsapp
from core.gemini_rest import GeminiRestClient
from core.valores import numero
from core.xlsx_stdlib import generate_pricing_workbook, read_xlsx_to_text
from agents.prompts import build_learning_compare_prompt, build_learning_legacy_prompt


class ConexaoDeTeste:
    def __init__(self, raw):
        self.entrada = io.BytesIO(raw)
        self.saida = io.BytesIO()

    def makefile(self, *args):
        return self.entrada

    def sendall(self, dados):
        self.saida.write(dados)

    def settimeout(self, valor):
        pass


class PainelBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.enterClassContext(patch.dict(os.environ, {"GEMINI_API_KEY": ""}))
        for key, path in {"DATA_DIR": cls.root, "PREGOES_DIR": cls.root / "pregoes", "DB_PATH": cls.root / "teste.db"}.items():
            cls.enterClassContext(patch.object(db, key, str(path)))
        import iniciar
        cls.app = iniciar
        cls.enterClassContext(patch.object(iniciar, "PREGOES_DIR", db.PREGOES_DIR))
        cls.enterClassContext(patch("agents.orchestrator.PREGOES_DIR", db.PREGOES_DIR))
        db.init_db()
        cls.enterClassContext(patch("core.gemini_rest.urlopen", side_effect=AssertionError("Teste offline")))

    def setUp(self):
        self.anexo = {"name": "Edital.txt", "data_b64": base64.b64encode(b"Edital de teste").decode()}
        self.pid = self.api("/api/pregoes", {"titulo": "Teste isolado", "files": [self.anexo]})["id"]
        self.rota = f"/api/pregoes/{self.pid}/"

    def api(self, path, body=None, esperado=200, bruto=False):
        conteudo = json.dumps(body).encode() if body is not None else b""
        verbo = "POST" if body is not None else "GET"
        hdr = f"{verbo} {path} HTTP/1.0\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: {len(conteudo)}\r\n\r\n"
        conn = ConexaoDeTeste(hdr.encode() + conteudo)
        self.app.AppHandler(conn, ("127.0.0.1", 12345), None)
        resp = HTTPResponse(ConexaoDeTeste(conn.saida.getvalue()))
        resp.begin()
        dados = resp.read()
        self.assertEqual(resp.status, esperado, dados[:200])
        return dados if bruto else json.loads(dados)

    def texto_da_planilha(self):
        # Testa o mesmo download usado no navegador sem depender de caminhos internos.
        arquivo = self.root / f"download_{self.pid}.xlsx"
        arquivo.write_bytes(self.api(self.rota + "excel", bruto=True))
        return read_xlsx_to_text(arquivo)


class Projeto(PainelBase):
    def test_precos_e_bdi(self):
        self.api(self.rota+"save-spec", {"items": [{"equipamento":"Monitor", "quantidade":1, "preco_unitario":100}]})
        ns = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        for pct, total in [(0,100), (0.5,100.50), (1,101), (10,110), (200,300)]:
            with self.subTest(pct=pct):
                self.api(self.rota+"agent5", {"margin_pct":pct})
                with zipfile.ZipFile(io.BytesIO(self.api(self.rota+"excel", bruto=True))) as z:
                    self.assertIsNone(z.testzip())
                    s = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
                    self.assertEqual(float(s.find(".//x:c[@r='I6']/x:v", ns).text), pct/100)
                    celula = next(c for c in s.findall(".//x:c[x:f]",ns) if "*(1+I6)" in c.find("x:f",ns).text)
                    self.assertIn("ROUND(",celula.find("x:f",ns).text)
                    self.assertEqual(float(celula.find("x:v",ns).text),total)

    def test_moeda_e_arredondamento_do_excel(self):
        for s in ["R$ 1.234,56","1,234.56",1234.56]:
            self.assertEqual(numero(s),1234.56)
        path = self.root/"centavos.xlsx"
        generate_pricing_workbook(path,{},[{"equipamento":"Item", "quantidade":1, "preco_unitario":"1,005"}])
        with zipfile.ZipFile(path) as z:
            s = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
            self.assertEqual(s.find(".//{*}c[@r='H10']/{*}v").text,"1.01")

    def test_anexos_longos_e_texto_windows(self):
        client = GeminiRestClient.__new__(GeminiRestClient)
        path = self.root/"anexo.xlsx"
        itens = [dict(equipamento="Linha "+str(n), quantidade=1) for n in range(310)]
        itens[-1]["equipamento"] = "REFERENCIA_NA_ULTIMA_LINHA"
        generate_pricing_workbook(path,{},itens)
        conteudo = client._build_file_parts([str(path)])[0]["text"]
        self.assertIn("REFERENCIA_NA_ULTIMA_LINHA",conteudo)
        longo = "a"*31000+"FIM_DO_ANEXO"
        self.assertEqual(build_learning_compare_prompt(longo,longo).count("FIM_DO_ANEXO"),2)
        self.assertIn("FIM_DO_ANEXO",build_learning_legacy_prompt(longo,"anexo.xlsx"))
        for codec in ("utf-8-sig","utf-16","cp1252"):
            csv = self.root/"dados.csv"
            csv.write_bytes("Pregão;Câmera".encode(codec))
            self.assertIn("Pregão;Câmera",client._build_file_parts([str(csv)])[0]["text"])

    def test_edicao_concorrente(self):
        p = self.api(self.rota.rstrip("/"))
        item = {"equipamento":"Edição da primeira aba", "preco_unitario":"1.234,56"}
        novo = self.api(self.rota+"save-spec",{"items":[item], "versao_kit":p["versao_kit"]})["pregao"]
        self.assertEqual(novo["spec"][0]["preco_unitario"], 1234.56)
        self.api(self.rota+"save-spec",{"items":[], "versao_kit":p["versao_kit"]},409)
        with self.assertRaises(db.KitAlterado):
            db.update_pregao(self.pid, especificacao_anterior=p["spec_json"], spec_json="[]")
        self.assertEqual(self.api(self.rota.rstrip("/"))["versao_kit"], novo["versao_kit"])

    def test_salvamento_invalido_preserva_o_kit(self):
        self.api(self.rota+"save-spec", {"items":[{"equipamento":"Item a preservar"}]})
        for invalido in ({}, {"items":"texto"}, {"items":[None]}, {"items":[{"quantidade":-3}]}, {"items":[{"preco_unitario":"indefinido"}]}):
            self.api(self.rota+"save-spec",invalido,400)
        self.assertEqual(self.api(self.rota.rstrip("/"))["spec"][0]["equipamento"],"Item a preservar")
        self.api("/api/pregoes/999999/decision",{"boss_decision":"Aprovado"},404)

    def test_persistencia_e_decisao(self):
        self.api(self.rota+"decision",{"boss_decision":"Descartado","boss_notes":"Motivo de teste"})
        db.init_db()
        with closing(sqlite3.connect(db.DB_PATH)) as conn:
            self.assertEqual(conn.execute("SELECT boss_decision,boss_notes FROM pregoes WHERE id=?",(self.pid,)).fetchone(),
                             ("Descartado","Motivo de teste"))
        self.assertEqual(self.api(self.rota.rstrip("/"))["status"],"Descartado")

    def test_pausa_persiste_ao_reabrir(self):
        import time
        from agents.orchestrator import BrainOrchestrator
        pausa = {"motivo":"Teste de limite", "retomar_apos":time.time()+120}
        self.api(self.rota+"save-spec",{"items":[{"equipamento":"Pendente","pesquisa_pausada":pausa}]})
        orch = BrainOrchestrator.__new__(BrainOrchestrator)
        orch.gemini = Mock()
        res = orch.run_agent4_specify_all(self.pid,somente_pendentes=True)
        self.assertEqual(res["pausa"],pausa)
        orch.gemini.generate_json.assert_not_called()

    def test_kit_antigo_sem_modelos_abre_e_exporta_sem_gemini(self):
        nomes = ["Câmera IP externa", "Câmera IP interna", "Sensores de movimento PIR",
                 "Gravador digital NVR", "Central de alarme", "Discos rígidos para vigilância",
                 "Rack dedicado", "Nobreak", "Switch PoE", "Teclado de alarme",
                 "Sirene digital", "Link de banda larga fixa ou móvel", "Plataforma VMS"]
        itens = [dict(equipamento=nome, codigo=str(i), marca="", modelo="", quantidade=i+1,
                      tipo="Direto" if i<5 else "Indireto") for i,nome in enumerate(nomes)]
        itens[0]["pesquisa_pausada"] = {"motivo":"Cota", "retomar_apos":None}
        db.update_pregao(self.pid,spec_json=json.dumps(itens))
        with patch("iniciar.list_catalog", return_value=[]), patch("agents.orchestrator.list_catalog",return_value=[]):
            kit = self.api(self.rota.rstrip("/"))["spec"]
            self.assertTrue(all(i["marca"] and i["modelo"] and len(i["opcoes_modelos"])==2 for i in kit))
            self.assertTrue(all(i["status_aderencia"]=="Revisão Manual" for i in kit))
            self.assertIn("serviço de conexão",kit[11]["observacao_tecnica"].lower())
            self.api(self.rota+"agent5", {"margin_pct":0})
            planilha = self.texto_da_planilha()
            for item in kit:
                for opcao in item["opcoes_modelos"]:
                    self.assertIn(opcao["modelo"],planilha)

    def test_opcoes_respeitam_catalogo_modelo_manual_e_servicos(self):
        from core.candidatos import preencher_opcao_local
        item = dict(equipamento="Switch PoE",marca="",modelo="")
        veto = dict(status="evitar",marca="TP-Link",modelo="TL-SG2428P V1")
        self.assertEqual(preencher_opcao_local(item,[veto])["modelo"],"SG3428MP")
        for par in [dict(marca="Outra",modelo="X"),dict(edicao_manual=True),
                    dict(precisa_busca_mercado=False),dict(equipamento="Instalação de switch PoE")]:
            original = {**item, **par}
            self.assertEqual(preencher_opcao_local(original,[]), original)

    def pesquisar(self, item, respostas):
        from agents.orchestrator import BrainOrchestrator
        orch = BrainOrchestrator.__new__(BrainOrchestrator)
        orch.gemini = Mock(last_used_web_search=True)
        orch.gemini.generate_json.side_effect = respostas
        self.api(self.rota+"save-spec", {"items":[item]})
        orch.run_agent4_specify_all(self.pid)
        return self.api(self.rota.rstrip("/"))["spec"][0], orch.gemini.generate_json.call_count

    def test_escolhe_modelo_parcial_e_exporta_divergencia(self):
        reqs = ["8 portas", "2 discos", "10 usuários"]
        def modelo(nome, situacoes):
            return dict(marca="Marca QA", modelo=nome, datasheet_url="https://example.org/"+nome,
                        matriz_requisitos=[dict(requisito=req, valor_produto=v, status=s, evidencia="p. 2")
                                          for req,v,s in zip(reqs,["16 portas","2 discos","5 usuários"],situacoes)])
        a = modelo("A", ["Atende"])
        a["alternativas"] = [modelo("B", ["Superior","Atende","Não atende"])]
        it, chamadas = self.pesquisar(dict(equipamento="Gravador", requisitos_obrigatorios=reqs),
                                      [a, {"status_aderencia":"100% Aderente"}])
        self.assertEqual(chamadas,2)
        self.assertEqual((it["modelo"],it["status_aderencia"]),("B","Não atende"))
        self.assertIn("2 de 3",it["indicacao"])
        self.assertTrue(it["datasheet_url"].endswith("/B"))
        self.api(self.rota+"agent5", {"margin_pct":0})
        conteudo = self.texto_da_planilha()
        for trecho in ["Marca QA B","2 de 3","Não atende","5 usuários"]:
            self.assertIn(trecho,conteudo)

    def test_recupera_alternativa_sem_herdar_provas(self):
        resposta = dict(marca="N/A", modelo="Não encontrado", datasheet_url="https://example.org/errado",
                        alternativas=[dict(brand="QA",model="R2")])
        it, chamadas = self.pesquisar(dict(equipamento="Roteador"),[resposta,{"status_aderencia":"100% Aderente"}])
        self.assertEqual(chamadas,2)
        self.assertEqual((it["marca"],it["modelo"],it["datasheet_url"]),("QA","R2",""))
        self.assertEqual(it["status_aderencia"],"Revisão Manual")

    def test_amplia_busca_uma_vez_e_preserva_modelo_anterior(self):
        it, chamadas = self.pesquisar(dict(equipamento="Monitor"),[{},dict(marca="QA",modelo="V3"),{}])
        self.assertEqual(chamadas,3)
        mantido, chamadas = self.pesquisar(it,[{}])
        self.assertEqual(chamadas,1)
        self.assertEqual(mantido["modelo"],"V3")
        self.assertTrue(mantido["erro_busca"])
        vazio, chamadas = self.pesquisar(dict(equipamento="Outro"),[{},{}])
        self.assertEqual(chamadas,2)
        self.assertTrue(vazio["erro_busca"])

    def test_opcoes_locais_na_pausa_sem_falsa_aprovacao(self):
        from core.gemini_rest import GeminiEmEspera
        from agents.orchestrator import BrainOrchestrator
        ref = dict(marca="Fabricante",modelo="X2",fonte="TR p.2",trecho="Fabricante X2")
        itens = [dict(equipamento="Monitor",referencias_edital=[ref]),
                 dict(equipamento="Cabo",categoria="Cabo de rede"),
                 dict(equipamento="Serviço",precisa_busca_mercado=False)]
        self.api(self.rota+"save-spec", {"items":itens})
        orch = BrainOrchestrator.__new__(BrainOrchestrator)
        orch.gemini = Mock()
        orch.gemini.generate_json.side_effect = GeminiEmEspera(60, "Limite de teste")
        catalogo = [dict(categoria="Cabo de rede",marca="QA",modelo="CAB1",status="homologado",
                         especificacoes_resumo="",datasheet_url="")]
        with patch("agents.orchestrator.list_catalog",return_value=catalogo):
            res = orch.run_agent4_specify_all(self.pid)
        self.assertTrue(res["pausa"])
        self.assertEqual(orch.gemini.generate_json.call_count,1)
        novo = self.api(self.rota.rstrip("/"))["spec"]
        self.assertEqual([x.get("modelo") for x in novo],["X2","CAB1",None])
        self.assertTrue(all(x["pesquisa_local"] and x["status_aderencia"]=="Revisão Manual" for x in novo[:2]))

    def test_auditoria_incompleta_preserva_resultado(self):
        from agents.orchestrator import BrainOrchestrator
        original = json.dumps({"resumo_auditoria":"Anterior", "achados":[]})
        db.update_pregao(self.pid, auditoria_json=original)
        orch = BrainOrchestrator.__new__(BrainOrchestrator)
        orch.gemini = Mock()
        for invalido in ({}, [], {"achados":"texto"}):
            orch.gemini.generate_json.return_value=invalido
            with self.assertRaises(ValueError):
                orch.run_agent2_auditoria(self.pid)
        self.assertEqual(db.get_pregao(self.pid)["auditoria_json"],original)

    def test_resumo_contem_bloqueio_e_alerta(self):
        resumo = format_boss_summary_whatsapp({"identificacao":None,"avaliacao_regras":[
            {"status":"BLOQUEIO","regra":"Regra vermelha"},{"status":"ALERTA","regra":"Regra amarela"}]})
        self.assertIn("Regra vermelha",resumo)
        self.assertIn("Regra amarela",resumo)

    def test_importacao_invalida_e_base_integra(self):
        antes = db.list_pregoes()
        self.api("/api/pregoes",{"files":[self.anexo,self.anexo]},400)
        self.assertEqual(len(db.list_pregoes()),len(antes))
        token = self.api("/api/confirmar-envio", {"destino":self.rota+"agent6","confirmado":True})["autorizacao"]
        falha = self.api(self.rota+"agent6", {"filename":"teste.xlsx","data_b64":"","autorizacao":token},400)
        self.assertIn("Gere a planilha", falha["error"])
        with closing(sqlite3.connect(db.DB_PATH)) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0],"ok")

    def test_navegacao_e_importacao_da_planilha(self):
        self.assertIn(b"/painel.css",self.api("/",bruto=True))
        self.assertIn(b".tab-btn.active",self.api("/painel.css",bruto=True))
        self.assertNotIn("gemini_api_key",self.api("/api/state")["settings"])
        self.api(self.rota+"save-spec",{"items":[{"equipamento":"Item da primeira planilha","quantidade":2}]})
        res = self.api(self.rota+"agent5",{"margin_pct":0})
        self.assertTrue(res["pregao"]["has_excel"])
        self.assertIn("Item da primeira planilha",self.texto_da_planilha())

    def test_modelo_indisponivel_utiliza_o_seguinte(self):
        client = GeminiRestClient(api_key="teste-local",api_mode="ai_studio")
        resposta = {"candidates":[{"content":{"parts":[{"text":'{"resultado":"ok"}'}]}}]}
        indisponivel = HTTPError("https://example.test",404,"modelo indisponível",{},io.BytesIO(b"{}"))
        with patch.object(client,"_get_candidate_queue",return_value=["gemini-qa-1","gemini-qa-2"]), \
             patch.object(client,"_post_raw",side_effect=[indisponivel,resposta]) as rede:
            self.assertEqual(client.generate_json("Exemplo"),{"resultado":"ok"})
            self.assertEqual([c.args[0] for c in rede.call_args_list],["gemini-qa-1","gemini-qa-2"])

    def test_busca_nao_suportada_exige_revisao(self):
        client = GeminiRestClient(api_key="teste-local",api_mode="ai_studio")
        recusa = HTTPError("https://example.test",400,"busca indisponível",{},io.BytesIO(b"{}"))
        resposta = {"candidates":[{"content":{"parts":[{"text":'{"modelo":"Teste"}'}]}}]}
        with patch.object(client,"_get_candidate_queue",return_value=["gemini-qa-3"]), \
             patch.object(client,"_post_raw",side_effect=[recusa,resposta]) as rede:
            dados = client.generate_json("Exemplo",use_search=True)
            self.assertFalse(dados["_used_web_search"])
            self.assertIn("tools",rede.call_args_list[0].args[1])
            self.assertNotIn("tools",rede.call_args_list[1].args[1])

    def test_deteccao_offline_preserva_a_ordem(self):
        client = GeminiRestClient(api_key="teste-local",api_mode="ai_studio")
        antes = db.get_model_priority_list()
        with patch.object(client,"_fetch_live_models",return_value=[]):
            self.assertEqual(client.discover_and_rank_models()["live_count"],0)
        self.assertEqual(db.get_model_priority_list(),antes)

    def test_teste_de_conexao_recusa_resposta_vazia(self):
        client = GeminiRestClient(api_key="teste-local",api_mode="ai_studio")
        with patch.object(client,"discover_and_rank_models",return_value={"live_count":1}), \
             patch.object(client,"_get_candidate_queue",return_value=["gemini-qa-3"]), \
             patch.object(client,"_post_raw",return_value={"candidates":[{"content":{"parts":[]}}]}):
            with self.assertRaisesRegex(RuntimeError,"sem texto"):
                client.test_connection()

    def test_servidor_http_em_porta_local(self):
        from http.server import ThreadingHTTPServer
        with ThreadingHTTPServer(("127.0.0.1",0),self.app.AppHandler) as servidor:
            thread = threading.Thread(target=servidor.serve_forever, daemon=True)
            thread.start()
            try:
                url = f"http://127.0.0.1:{servidor.server_port}/api/state"
                opener = build_opener(ProxyHandler({}))
                try:
                    with opener.open(url, timeout=3) as resposta:
                        self.assertEqual(resposta.status,200)
                        self.assertIn("pregoes",json.load(resposta))
                except OSError as exc:
                    if getattr(getattr(exc,"reason",exc),"winerror",None) == 10013:
                        self.skipTest("O ambiente restringe conexões TCP de saída para localhost (Windows 10013).")
                    raise
            finally:
                servidor.shutdown()
                thread.join(3)
