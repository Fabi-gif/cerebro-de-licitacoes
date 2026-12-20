"""Verificações de privacidade sem arquivos ou credenciais reais."""
import io
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from testes.test_projeto import PainelBase
from core import chaves, database as db, privacidade
from core.erros import Aviso, FalhaGemini
from core.gemini_rest import GeminiRestClient, reset_model_health


class Privacidade(PainelBase):
    def setUp(self):
        self.enterContext(patch.object(db, "DB_PATH", str(self.root / (self._testMethodName + ".db"))))
        db.init_db()
        privacidade.cancelar_pendentes()
        reset_model_health()
        self.segredo = secrets.token_hex(26)
        super().setUp()

    def autorizar(self, rota):
        return self.api("/api/confirmar-envio", {"destino": rota, "confirmado": True})["autorizacao"]

    def aguardar(self, job):
        for _ in range(300):
            estado = self.api("/api/jobs/" + job["job_id"])
            if estado["status"] != "running":
                return estado
            time.sleep(.01)
        self.fail("Tarefa não terminou.")

    def gravar_legado(self):
        with closing(sqlite3.connect(db.DB_PATH)) as conn, conn:
            conn.execute("INSERT INTO settings VALUES ('gemini_api_key', ?)", (self.segredo,))

    def test_chave_nao_aparece_em_configuracoes_ou_no_disco(self):
        resposta = self.api("/api/settings", {"gemini_api_key": self.segredo})
        self.assertTrue(resposta["settings"]["has_gemini_key"])
        self.assertEqual(db.get_setting("gemini_api_key"), self.segredo)
        self.assertNotIn(self.segredo, json.dumps(resposta))
        self.assertNotIn(self.segredo, json.dumps(self.api("/api/state")))
        self.assertNotIn(self.segredo.encode(), Path(db.DB_PATH).read_bytes())
        db.init_db()
        self.assertEqual(GeminiRestClient().api_key, self.segredo)
        self.api("/api/settings", {"default_margin_pct": "12"})
        self.assertEqual(db.get_setting("gemini_api_key"), self.segredo)
        self.api("/api/settings", {"gemini_api_key": ""})
        self.assertFalse(self.api("/api/state")["settings"]["has_gemini_key"])

    def test_ambiente_nao_vira_registro_do_banco(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": self.segredo}):
            db.init_db()
            self.assertEqual(db.credencial_gemini(), (self.segredo, "ambiente"))
            self.assertNotIn(self.segredo, json.dumps(self.api("/api/state")))
        self.assertEqual(db.credencial_gemini(), ("", "vazia"))
        self.assertNotIn(self.segredo.encode(), Path(db.DB_PATH).read_bytes())

    @unittest.skipUnless(chaves.WINDOWS, "Teste nativo da DPAPI do Windows")
    def test_migracao_windows_preserva_historico_e_reabre(self):
        antes = db.get_pregao(self.pid)
        self.gravar_legado()
        db.init_db()
        db.init_db()
        self.assertEqual(db.get_pregao(self.pid), antes)
        self.assertEqual(db.credencial_gemini(), (self.segredo, "windows"))
        with closing(sqlite3.connect(db.DB_PATH)) as conn:
            self.assertIsNone(conn.execute("SELECT * FROM settings WHERE key='gemini_api_key'").fetchone())
            self.assertIsInstance(conn.execute("SELECT dpapi FROM credencial").fetchone()[0], bytes)
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertNotIn(self.segredo.encode(), Path(db.DB_PATH).read_bytes())

    def test_falha_da_protecao_preserva_legado_sem_divulgar(self):
        self.gravar_legado()
        with patch.object(chaves, "WINDOWS", True), patch.object(chaves, "_dpapi", side_effect=OSError(self.segredo)):
            db.init_db()
            self.assertEqual(db.credencial_gemini(), ("", "pendente"))
            resp = self.api("/api/settings", {"gemini_api_key": "outra"}, 400)
            self.assertNotIn(self.segredo, json.dumps(resp))
            self.assertNotIn(self.segredo, json.dumps(self.api("/api/state")))
            with closing(sqlite3.connect(db.DB_PATH)) as conn:
                self.assertEqual(chaves._antiga(conn), self.segredo)
            self.assertTrue(self.api(self.rota.rstrip("/"))["files"])

    def test_sem_windows_chave_dura_apenas_na_sessao(self):
        with patch.object(chaves, "WINDOWS", False):
            db.set_setting("gemini_api_key", self.segredo)
            self.assertEqual(db.credencial_gemini(), (self.segredo, "sessao"))
            self.assertNotIn(self.segredo.encode(), Path(db.DB_PATH).read_bytes())
            with patch.object(chaves, "_SESSAO", {}):
                self.assertEqual(db.credencial_gemini(), ("", "vazia"))
            db.set_setting("gemini_api_key", "")

    def test_cofre_inacessivel_mantem_edicao_local(self):
        with closing(sqlite3.connect(db.DB_PATH)) as conn, conn:
            conn.execute("INSERT INTO credencial VALUES(1, ?)", (b"teste",))
        self.assertEqual(db.credencial_gemini(), ("", "bloqueada"))
        self.api(self.rota+"save-spec", {"items":[{"equipamento":"Monitor"}]})
        self.assertTrue(self.api(self.rota+"agent5", {})["pregao"]["has_excel"])

    def test_resultados_e_arquivos_sem_diretorios(self):
        self.api(self.rota+"save-spec", {"items":[{"equipamento":"Teste"}]})
        detalhe = self.api(self.rota+"agent5", {})["pregao"]
        self.assertEqual(detalhe["files"], [{"name":"Edital.txt"}])
        self.assertTrue(detalhe["has_excel"])
        for resp in [detalhe, self.api(self.rota.rstrip("/")), self.api("/api/state")]:
            for restrito in ("folder_path", "files_json", "ai_excel_path", "boss_excel_path", self.root.name):
                self.assertNotIn(restrito, json.dumps(resp))
        self.assertIn("Teste", self.texto_da_planilha())

    def test_erros_de_servidor_nao_revelam_excecoes(self):
        with patch("iniciar.list_pregoes", side_effect=OSError(self.segredo)):
            resposta = self.api("/api/state", esperado=500)
        with patch("iniciar._save_b64_files", side_effect=ValueError(self.segredo)):
            falha = self.api("/api/pregoes", {"files":[self.anexo]}, 400)
        for resp in [resposta, falha]:
            self.assertEqual(set(resp), {"error"})
            self.assertNotIn(self.segredo, resp["error"])

    def test_erro_em_tarefa_sem_detalhes_internos(self):
        destino = self.rota+"agent1"
        with patch("iniciar.BrainOrchestrator", side_effect=RuntimeError(self.segredo)):
            resultado = self.aguardar(self.api(destino, {"autorizacao":self.autorizar(destino)}))
        self.assertEqual(resultado["status"], "error")
        self.assertNotIn(self.segredo, json.dumps(resultado))

    def test_rotas_de_dados_recusam_envio_sem_confirmacao(self):
        with patch("iniciar.BrainOrchestrator") as agente, patch("iniciar._receber_planilha") as planilha:
            for rota in [self.rota+a for a in privacidade.ACOES] + ["/api/learn-legacy"]:
                self.assertIn("Confirme", self.api(rota, {}, 400)["error"])
            agente.assert_not_called()
            planilha.assert_not_called()

    def test_autorizacao_expira_e_tem_destino_unico(self):
        alvo = self.rota+"agent1"
        token = self.autorizar(alvo)
        self.api(self.rota+"agent2", {"autorizacao": token}, 400)
        token = self.autorizar(alvo)
        with patch("core.privacidade.time.monotonic", return_value=time.monotonic()+301):
            self.api(alvo, {"autorizacao":token}, 400)
        self.api("/api/confirmar-envio", {"destino":alvo,"confirmado":False}, 400)

    def test_triagem_confirmada_com_gemini_simulado_nao_repete(self):
        db.set_setting("gemini_api_key", self.segredo)
        rota = self.rota+"agent1"
        corpo = {"autorizacao": self.autorizar(rota)}
        dados = {"identificacao": {"orgao":"Órgão de teste"}}
        resposta = {"candidates":[{"content":{"parts":[{"text":json.dumps(dados)}]}}]}
        with patch("core.gemini_rest.urlopen", return_value=io.BytesIO(json.dumps(resposta).encode())) as rede:
            job = self.aguardar(self.api(rota, corpo))
            self.assertEqual(job["status"], "done", job["error"])
            self.assertEqual(job["result"]["orgao"], "Órgão de teste")
            self.api(rota, corpo, 400)
            rede.assert_called_once()
            req = rede.call_args.args[0]
            self.assertIn("Edital de teste", req.data.decode())
            self.assertNotIn(self.root.name, req.data.decode())
            self.assertNotIn(self.segredo, json.dumps(job))

    def test_somente_local_impede_rede_sem_bloquear_excel(self):
        rota = self.rota+"agent1"
        token = self.autorizar(rota)
        self.api("/api/privacidade", {"somente_local":True})
        db.init_db()
        self.assertEqual(self.api("/api/state")["settings"]["somente_local"], "1")
        with patch("core.gemini_rest.urlopen") as rede:
            self.api("/api/test-connection", {}, 400)
            self.api("/api/models/discover", {}, 400)
            self.api(rota, {"autorizacao":token}, 400)
            client = GeminiRestClient(api_key=self.segredo)
            with self.assertRaises(Aviso):
                client._post_raw("gemini-test", {}, False)
            with self.assertRaises(Aviso):
                client._fetch_live_models(True)
            self.api(self.rota+"save-spec", {"items":[{"equipamento":"Teste local"}]})
            self.api(self.rota+"agent5", {})
            self.assertIn("Teste local", self.texto_da_planilha())
            rede.assert_not_called()
        self.api("/api/privacidade", {"somente_local":False})
        self.api(rota, {"autorizacao":token}, 400)

    def test_chave_apenas_em_cabecalho_nos_dois_servicos(self):
        cli = GeminiRestClient(api_key=self.segredo)
        for vertex in (False, True):
            with patch("core.gemini_rest.urlopen", side_effect=lambda *a, **kw: io.BytesIO(b"{}")) as rede:
                cli._post_raw("gemini-test", {}, vertex)
                cli._fetch_live_models(vertex)
                self.assertEqual(rede.call_count, 3 if vertex else 2)
                for chamada in rede.call_args_list:
                    req = chamada.args[0]
                    self.assertNotIn(self.segredo, req.full_url)
                    self.assertEqual(req.get_header("X-goog-api-key"), self.segredo)

    def test_erro_externo_nao_repassa_corpo(self):
        cli = GeminiRestClient(api_key=self.segredo)
        exc = HTTPError("https://example.test", 400, "", {}, io.BytesIO(self.segredo.encode()))
        with patch.object(cli, "_get_candidate_queue", return_value=["gemini-teste"]), \
                patch.object(cli, "_post_raw", side_effect=exc):
            with self.assertRaises(FalhaGemini) as falha:
                cli.generate_json("Exemplo")
            self.assertNotIn(self.segredo, str(falha.exception))
            self.assertIn("400", str(falha.exception))

    @unittest.skipUnless(shutil.which("git"), "Git não instalado")
    def test_git_ignora_documentos_fora_de_data(self):
        pasta = self.root / "git"
        pasta.mkdir()
        (pasta/".gitignore").write_bytes((Path(__file__).resolve().parents[1]/".gitignore").read_bytes())
        ambiente = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        ambiente.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

        def git(*args):
            return subprocess.check_output(["git", "-C", str(pasta), *args],
                                           text=True, env=ambiente).splitlines()
        git("init", "-q")
        ocultos = ["orcamento.xlsx", "anexos/a.PDF", "lote.ZIP", "planilha.XLSM", "resumo.csv",
                   "anexo.docx", "comprovante.txt", ".env", "copia.db", "atalho.lnk", "data/anexo.bin"]
        self.assertEqual(git("check-ignore", "--", *ocultos, "LEIA-ME.txt", "iniciar.py", "web/index.html"), ocultos)
